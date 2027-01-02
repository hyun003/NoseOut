"""파워포인트 문서(PresentationML)에서 발표 순서대로 슬라이드마다 글을 꺼낸다 (office.py가 부른다).

읽는 것: 슬라이드의 글과 표, 차트의 제목과 항목 이름, SmartArt의 글, 발표자 메모. "제목을 입력하십시오." 같은 안내 글은 바탕과 레이아웃에만 있고
비어 있는 자리에는 적히지 않는다. 그 둘을 열지 않으므로 안내 글은 들어오지 않고, 슬라이드에 적힌 글은 안내 글과 같아도 누가 쓴 것이다. 쪽 번호, 날짜,
바닥글 자리와 그림 속 글자, 수식(워드 문서와 같다)은 읽지 않는다."""

from __future__ import annotations

import math

from . import formats, office
from .extractors import MAX_CHUNKS, ExtractError, Full, tidy_lines
from .office import Line, Package, Place, Said, WrongPart, local

MAX_CHARS = MAX_CHUNKS * office.TEXT_SIZE
TITLES = {"title", "ctrTitle"}
FURNITURE = {"sldNum", "dt", "ftr", "hdr"}
# 읽지 않는 태그: 자리를 차지할 뿐인 서식, 수식
SKIPPED = {"extLst", "pPr", "rPr", "endParaRPr", "oMath", "oMathPara"}


def read(package: Package, main: str) -> tuple[list[Place], list[str]]:
    relations = package.relations(main)
    order: list[str | None] = []               # 발표 순서. 찾지 못한 슬라이드는 None: 번호를 지켜 뒤의 슬라이드가 당겨지지 않는다
    seen: set[str] = set()
    path: list[str] = []

    def start(tag: str, attributes: dict[str, str]) -> None:
        package.budget.spend()
        path.append(local(tag))
        if path[-2:] == ["sldIdLst", "sldId"] and "extLst" not in path:         # extLst에는 구역마다 같은 번호가 한 번 더 있다
            kind, part = relations.get(office.reference(attributes), ("", ""))
            order.append(part if kind == "slide" and part not in seen else None)
            seen.add(part)

    if not package.xml(main, start, lambda tag: path.pop()):
        package.damaged = True
        if not order:
            raise ExtractError(office.BROKEN)
    places: list[Place] = []
    left = MAX_CHARS
    package.cut = package.cut or len(order) > MAX_CHUNKS
    for number, part in enumerate(order[:MAX_CHUNKS], 1):
        if part is None:
            package.damaged = True
            continue
        reader = _Slide(package, left)
        try:
            reader.slide(part)
        except Full:                           # 이 슬라이드에서 읽은 데까지는 남긴다
            package.cut = True
        places += reader.places(number)
        left -= reader.size
        if reader.full:
            break
    return places, package.notes(office.CUT)


class _Shape:
    """도형 하나: 글상자, 표, 차트."""

    def __init__(self, kind: str = ""):
        self.role = kind            # 자리의 종류: title, body, sldNum …
        self.lines: list[str] = []


class _Slide:
    """슬라이드 하나와 거기 딸린 차트, SmartArt, 메모."""

    def __init__(self, package: Package, room: int):
        self.package, self.room = package, room
        self.size = 0
        self.full = False
        self.hidden = False
        self.shapes: list[_Shape] = []
        self.notes: list[str] = []

    def slide(self, part: str) -> None:
        self.full = True                            # 끝까지 읽으면 아래에서 거짓이 된다
        relations = self.package.relations(part)
        found = _Text(self, relations)
        try:
            found.read(part, "sld")
        finally:
            self.shapes, self.hidden = found.shapes, found.hidden
        for kind, notes in relations.values():
            if kind == "notesSlide":
                said = _Text(self, {})
                try:
                    said.read(notes, "notes")
                finally:
                    self.notes = [line for shape in said.shapes if shape.role == "body" for line in shape.lines]
                break
        self.full = False

    def add(self, count: int) -> None:
        self.size += count
        if self.size > self.room:
            raise Full

    def places(self, number: int) -> list[Place]:
        # 제목을 먼저 적는다: 파일에는 그린 차례로 들어 있다
        shapes = sorted((shape for shape in self.shapes if shape.role not in FURNITURE and shape.lines), key=lambda shape: shape.role not in TITLES)
        lines = [line for shape in shapes for line in shape.lines]
        found = [Place(office.named("슬라이드", str(number), self.hidden), [Line(line) for line in lines])] if lines else []
        if self.notes:
            found.append(Place(office.named("슬라이드", str(number), self.hidden, notes=True), [Line(line) for line in self.notes]))
        return found


class _Text:
    """슬라이드나 메모의 XML을 흘려 읽는다."""

    def __init__(self, slide: _Slide, relations: dict[str, tuple[str, str]]):
        self.slide, self.relations = slide, relations
        self.shapes: list[_Shape] = []
        self.hidden = False
        self.depth = 0
        self.skip = 0                       # 이 깊이 안은 버린다
        self.open: list[tuple[int, _Shape]] = []
        self.words: Said | None = None             # 지금 문단
        self.take = False
        self.cells: list[str] | None = None        # 지금 표의 줄
        self.cell: list[str] | None = None         # 지금 칸의 문단들
        self.seen: set[str] = set()                # 읽은 차트와 SmartArt
        self.root = ""
        self.heard = 0                             # 읽은 문단의 수
        self.choices: list[list[int]] = []         # 지금 AlternateContent마다 [Choice의 수, 글이 나오기 전의 heard]

    def read(self, part: str, root: str) -> None:
        """`root`: 이 부분의 첫 태그. 다른 것이면 잘못 가리킨 것이다. 한도에 닿아도(Full) 읽은 데까지는 shapes에 남는다."""
        self.root = root
        package = self.slide.package
        try:
            package.damaged = not package.xml(part, self._start, self._end, self._said, counted=True) or package.damaged
        except Full:
            self._end_cell()
            self._end_row()
            raise

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        self.slide.package.budget.spend()
        self.depth += 1
        if self.depth > office.MAX_XML_DEPTH:
            raise Full
        if self.skip:
            return
        name = local(tag)
        if self.depth == 1 and name != self.root:
            raise WrongPart
        if name == "t":
            self.take = self.words is not None
        elif name == "p":
            self.words = Said()
        elif name in ("br", "tab"):
            if self.words is not None:
                self.words.add(" ")
        elif name in ("sp", "graphicFrame", "cxnSp", "pic"):
            shape = _Shape()
            self.shapes.append(shape)
            self.open.append((self.depth, shape))
        elif name == "ph" and self.open:
            self.open[-1][1].role = attributes.get("type", "body" if "idx" in attributes else "")
        elif name == "sld":
            self.hidden = attributes.get("show", "1").lower() in ("0", "false")
        elif name == "tr":
            self.cells = []
        elif name == "tc":
            if attributes.get("hMerge") in ("1", "true") or attributes.get("vMerge") in ("1", "true"):
                self.cell = None
                if self.cells is not None:
                    self.cells.append("")
                self.skip = self.depth
            else:
                self.cell = []
        elif name == "fld" and attributes.get("type", "").startswith(("slidenum", "datetime")) or name in SKIPPED:
            self.skip = self.depth
        elif name == "AlternateContent":            # 같은 것을 여러 방식으로 적은 것이다. 글이 나온 첫 Choice만 읽는다
            self.choices.append([0, self.heard])
        elif name == "Choice" and self.choices:
            if self.heard > self.choices[-1][1]:
                self.skip = self.depth
            self.choices[-1][0] += 1
        elif name == "Fallback" and self.choices and self.choices[-1][0]:
            self.skip = self.depth
        elif name == "chart":
            self._chart(office.reference(attributes))
        elif name == "relIds":
            self._diagram(next((value for key, value in attributes.items() if key.endswith(":dm")), ""))

    def _end(self, tag: str) -> None:
        depth, self.depth = self.depth, self.depth - 1
        if self.skip:
            if depth == self.skip:
                self.skip = 0
            return
        name = local(tag)
        if name == "t":
            self.take = False
        elif name == "p" and self.words is not None:
            self.slide.package.long = self.slide.package.long or self.words.left < 0
            line, self.words = " ".join(self.words.take().split()), None
            if line:
                self._line(line)
        elif name == "tc":
            self._end_cell()
        elif name == "tr":
            self._end_row()
        elif name == "AlternateContent" and self.choices:
            self.choices.pop()
        elif self.open and self.open[-1][0] == depth:
            shape = self.open.pop()[1]
            if not shape.lines and self.shapes and self.shapes[-1] is shape:       # 글이 없는 도형이 수백만 개일 수 있다
                self.shapes.pop()

    def _end_cell(self) -> None:
        if self.cells is not None and self.cell is not None:
            self.cells.append(" ".join(self.cell))
        self.cell = None

    def _end_row(self) -> None:
        cells, self.cells = self.cells or [], None
        while cells and not cells[-1]:
            cells.pop()
        if cells and self.open:
            self.open[-1][1].lines.append("\t".join(cells))

    def _said(self, data: str) -> None:
        if self.take and not self.skip:
            self.words.add(data)

    def _line(self, line: str) -> None:
        self.heard += 1
        if self.cell is not None:
            self.cell.append(line)
        elif self.open:
            self.open[-1][1].lines.append(line)
        self.slide.add(len(line) + 1)

    def _beside(self, reference: str, *kinds: str) -> str | None:
        """따로 든 부분(차트, SmartArt)의 이름. 이미 읽었으면 None."""
        if not reference or not self.open:          # 차트를 움직이는 효과도 chart라는 태그를 쓴다: 가리키는 것이 없다
            return None
        kind, part = self.relations.get(reference, ("", ""))
        if kind not in kinds:
            self.slide.package.damaged = True
            return None
        if part in self.seen:
            return None
        self.seen.add(part)
        return part

    def _chart(self, reference: str) -> None:
        if part := self._beside(reference, "chart", "chartEx"):
            lines = self.open[-1][1].lines
            before = len(lines)
            try:
                _chart(self.slide, part, lines)
            finally:
                self.heard += len(lines) - before

    def _diagram(self, reference: str) -> None:
        if part := self._beside(reference, "diagramData"):
            inner = _Text(self.slide, {})
            shape = _Shape()
            inner.open.append((0, shape))
            try:
                inner.read(part, "dataModel")
            finally:
                self.open[-1][1].lines += shape.lines
                self.heard += len(shape.lines)


def _chart(slide: _Slide, part: str, lines: list[str]) -> None:
    """차트의 제목과 축 제목, 계열과 항목의 이름을 lines에 더한다. 값은 읽지 않는다. 이름은 차트에 저장된 사본에서 읽고, 안에 든 엑셀 문서는 열지
    않는다. 항목의 수에 따로 끝을 두지 않는다: 파일 전체의 끝(_Slide.add)이 함께 센다."""
    package = slide.package
    series: dict[str, None] = {}
    names: dict[str, None] = {}
    path: list[str] = []
    pieces = Said()
    code, date1904 = formats.GENERAL, False            # 날짜인 항목은 일련번호로 저장된다: 보이는 모양으로 바꾼다

    def start(tag: str, attributes: dict[str, str]) -> None:
        nonlocal date1904
        package.budget.spend()
        path.append(local(tag))
        if path[-1] == "date1904":
            date1904 = attributes.get("val", "1").lower() in ("1", "true")

    def end(tag: str) -> None:
        nonlocal code
        name = local(tag)
        path.pop()
        if name not in ("p", "v", "pt", "formatCode"):
            return
        package.long = package.long or pieces.left < 0
        said = tidy_lines(" ".join(pieces.take().split()))
        if name == "formatCode":
            code = said or formats.GENERAL
        elif not said:
            return
        elif "title" in path:
            lines.append(said)
            slide.add(len(said) + 1)
        elif (found := names if "cat" in path or "strDim" in path else series if "tx" in path and ("ser" in path or "series" in path) else None) is not None:
            if found is names and "numCache" in path:
                said = _shown(said, code, date1904)
            if said and said not in found:
                found[said] = None
                slide.add(len(said) + 16)

    def text(data: str) -> None:
        if path and path[-1] in ("t", "v", "pt", "formatCode"):
            pieces.add(data)

    try:
        package.damaged = not package.xml(part, start, end, text, root=("chartSpace",)) or package.damaged
    finally:
        lines += [", ".join(found) for found in (series, names) if found]


def _shown(value: str, code: str, date1904: bool) -> str:
    try:
        x = float(value)
    except ValueError:
        return value
    return formats.shower(code[:formats.MAX_CODE + 1], date1904)(x) if math.isfinite(x) else ""
