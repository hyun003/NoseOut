"""파워포인트 문서(PresentationML)에서 발표 순서대로 슬라이드마다 글을 꺼낸다 (office.py가 부른다).

읽는 것: 슬라이드의 글과 표, 차트의 제목과 항목 이름, SmartArt의 글, 발표자 메모. 바탕과 레이아웃은 열지 않으므로 거기에만 있는 안내 글은 들어오지
않는다. 쪽 번호, 날짜, 바닥글 자리와 그림 속 글자도 읽지 않는다."""

from __future__ import annotations

from . import office
from .extractors import MAX_CHUNKS, ExtractError, Full, tidy_lines
from .office import Line, Package, Place, Said, local

MAX_CHARS = MAX_CHUNKS * office.TEXT_SIZE
MAX_POINTS = 200                    # 차트 하나에서 읽는 항목 이름
TITLES = {"title", "ctrTitle"}
FURNITURE = {"sldNum", "dt", "ftr", "hdr"}
# 슬라이드로 바꾸며 글이 된 안내문. 서식 파일(potx)과 다른 프로그램이 만든 문서에 있다
GUIDES = {"제목을 입력하십시오", "제목을 입력하세요", "부제목을 입력하십시오", "텍스트를 입력하십시오", "텍스트를 입력하세요", "내용을 입력하십시오", "제목을 추가하려면 클릭하십시오",
          "부제목을 추가하려면 클릭하십시오", "텍스트를 추가하려면 클릭하십시오", "마스터 제목 스타일 편집", "마스터 텍스트 스타일을 편집합니다", "마스터 부제목 스타일 편집",
          "클릭하여 제목 추가", "클릭하여 부제목 추가", "클릭하여 텍스트 추가", "Click to add title", "Click to add subtitle", "Click to add text",
          "Click to edit Master title style", "Click to edit Master text styles", "Click to edit Master subtitle style"}


def read(package: Package, main: str) -> tuple[list[Place], str | None]:
    relations = package.relations(main)
    order: list[str] = []

    def start(tag: str, attributes: dict[str, str]) -> None:
        package.budget.spend()
        if local(tag) == "sldId":
            kind, part = relations.get(office.reference(attributes), ("", ""))
            if kind == "slide" and part not in seen:
                seen.add(part)
                order.append(part)

    seen: set[str] = set()
    damaged = not package.xml(main, start)
    if damaged and not order:
        raise ExtractError(office.BROKEN)
    places: list[Place] = []
    left, note = MAX_CHARS, office.CUT if len(order) > MAX_CHUNKS else None
    for number, part in enumerate(order[:MAX_CHUNKS], 1):
        reader = _Slide(package, left)
        try:
            damaged = not reader.slide(part) or damaged
        except Full:
            note = office.CUT
        places += reader.places(number)
        note = office.CUT if reader.cut else note
        left -= reader.size
        if note and (reader.full or left <= 0):
            break
    return places, note or (office.DAMAGED if damaged or package.damaged else None)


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
        self.full = self.cut = False
        self.hidden = False
        self.shapes: list[_Shape] = []
        self.notes: list[str] = []

    def slide(self, part: str) -> bool:
        self.full = True                            # 끝까지 읽으면 아래에서 거짓이 된다
        relations = self.package.relations(part)
        found = _Text(self, relations)
        whole = found.read(part)
        self.shapes, self.hidden = found.shapes, found.hidden
        for kind, notes in relations.values():
            if kind == "notesSlide":
                said = _Text(self, {})
                whole = said.read(notes) and whole
                self.notes = [line for shape in said.shapes if shape.role == "body" for line in shape.lines]
                break
        self.full = False
        return whole

    def add(self, count: int) -> None:
        self.size += count
        if self.size > self.room:
            raise Full

    def places(self, number: int) -> list[Place]:
        # 제목을 먼저 적는다: 파일에는 그린 차례로 들어 있다
        shapes = sorted((shape for shape in self.shapes if shape.role not in FURNITURE and shape.lines), key=lambda shape: shape.role not in TITLES)
        lines = [line for shape in shapes if not (len(shape.lines) == 1 and shape.lines[0].rstrip(".") in GUIDES) for line in shape.lines]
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

    def read(self, part: str) -> bool:
        return self.slide.package.xml(part, self._start, self._end, self._said, counted=True)

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        self.slide.package.budget.spend()
        self.depth += 1
        if self.depth > office.MAX_XML_DEPTH:
            raise Full
        if self.skip:
            return
        name = local(tag)
        if name == "t":
            self.take = self.words is not None
        elif name == "p" and not tag.startswith("p:"):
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
        elif name == "fld" and attributes.get("type", "").startswith(("slidenum", "datetime")) or name in ("Fallback", "extLst", "pPr", "rPr", "endParaRPr"):
            self.skip = self.depth              # Fallback은 같은 것을 옛 방식으로 한 번 더 적은 것이다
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
            self.slide.cut = self.slide.cut or self.words.left < 0
            line, self.words = " ".join(self.words.take().split()), None
            if line:
                self._line(line)
        elif name == "tc":
            if self.cells is not None and self.cell is not None:
                self.cells.append(" ".join(self.cell))
            self.cell = None
        elif name == "tr" and self.cells is not None:
            cells, self.cells = self.cells, None
            while cells and not cells[-1]:
                cells.pop()
            if cells and self.open:
                self.open[-1][1].lines.append("\t".join(cells))
        elif self.open and self.open[-1][0] == depth:
            shape = self.open.pop()[1]
            if not shape.lines and self.shapes and self.shapes[-1] is shape:       # 글이 없는 도형이 수백만 개일 수 있다
                self.shapes.pop()

    def _said(self, data: str) -> None:
        if self.take and not self.skip:
            self.words.add(data)

    def _line(self, line: str) -> None:
        self.slide.add(len(line) + 1)
        if self.cell is not None:
            self.cell.append(line)
        elif self.open:
            self.open[-1][1].lines.append(line)

    def _chart(self, reference: str) -> None:
        kind, part = self.relations.get(reference, ("", ""))
        if kind in ("chart", "chartEx") and part not in self.seen and self.open:
            self.seen.add(part)
            self.open[-1][1].lines += _chart(self.slide, part)

    def _diagram(self, reference: str) -> None:
        kind, part = self.relations.get(reference, ("", ""))
        if kind == "diagramData" and part not in self.seen and self.open:
            self.seen.add(part)
            inner = _Text(self.slide, {})
            shape = _Shape()
            inner.open.append((0, shape))
            inner.read(part)
            self.open[-1][1].lines += shape.lines


def _chart(slide: _Slide, part: str) -> list[str]:
    """차트의 제목과 축 제목, 계열과 항목의 이름. 값은 읽지 않는다. 이름은 차트에 저장된 사본에서 읽고, 안에 든 엑셀 문서는 열지 않는다."""
    titles: list[str] = []
    series: dict[str, None] = {}
    names: dict[str, None] = {}
    path: list[str] = []
    pieces = Said()

    def start(tag: str, _attributes: dict[str, str]) -> None:
        slide.package.budget.spend()
        path.append(local(tag))

    def end(tag: str) -> None:
        name = local(tag)
        path.pop()
        if name not in ("p", "v", "pt"):
            return
        said = tidy_lines(" ".join(pieces.take().split()))
        if not said:
            return
        if "title" in path:
            titles.append(said)
            slide.add(len(said) + 1)
            return
        found = names if "cat" in path or "strDim" in path else series if "tx" in path and ("ser" in path or "series" in path) else None
        if found is not None and said not in found and len(found) < MAX_POINTS:
            found[said] = None
            slide.add(len(said) + 1)

    def text(data: str) -> None:
        if path and path[-1] in ("t", "v", "pt"):
            pieces.add(data)

    slide.package.xml(part, start, end, text)
    return [*titles, *(", ".join(found) for found in (series, names) if found)]
