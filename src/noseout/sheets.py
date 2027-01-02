"""엑셀 문서(SpreadsheetML)에서 시트마다 줄을 꺼낸다 (office.py가 부른다).

읽는 것: 시트 이름, 칸의 글과 숫자(수식은 저장된 결과), 메모와 댓글. 수식을 계산하지 않고, 다른 통합 문서, 피벗의 저장분, 그림, 차트는 읽지 않는다.

줄은 파일이 아무리 커도 정해진 만큼(MAX_CHARS)만 들고 있는다. 넘으면 뒤의 차례부터, 나중에 읽은 것부터 버린다 (office.NEW …):
  1. 이 문서에서 처음 나오는 글이 든 줄
  2. 글 형식으로 적은 번호가 처음 나오는 줄: 학번, 전화번호 ("01012345678")
  3. 이미 나온 글만 든 줄 ("서울지점 | 정상 | 31")
  4. 숫자만 있는 줄"""

from __future__ import annotations

import math
import re
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from typing import NamedTuple

from . import formats, office
from .extractors import MAX_CHUNKS, MAX_TABLE_CHARS, Budget, ExtractError, Full
from .office import AGAIN_SAID, CODE, MAX_PIECE, MAX_XML_DEPTH, NEW, NUMBERS, Line, Package, Place, Said, WrongPart, local

MAX_CHARS = MAX_CHUNKS * office.TABLE_SIZE        # 한 파일에서 들고 있을 글. 색인하는 조각의 수(다른 문서와 같은 5,000)를 채우는 만큼이다
MAX_NUMBERS = 100                           # 한 줄에서 읽는 숫자 칸. 글이 든 칸과 글 형식의 번호는 모두 읽는다
MAX_COLUMNS = 200                           # 글이 있는 열이 이보다 많으면 빈 칸을 적지 않는다
MAX_ROW = 16_384                            # 한 줄의 칸. Excel의 열은 이만큼까지다
MAX_RAW = MAX_PIECE * 8                     # 칸 하나에서 모으는 글. 글자 하나를 _x000D_처럼 일곱으로 적기도 한다
MAX_ROW_CHARS = 1 << 20                     # 줄 하나에서 모으는 글
MAX_STYLES = 1 << 16                        # 칸의 서식. Excel은 65,490개까지다
MAX_FILLED = 1 << 18                        # 세로로 합친 이름을 되풀이하는 칸의 수
MAX_HEAD = 300                              # 이보다 긴 머리글은 조각마다 되풀이하지 않는다
LABEL = 60                                  # 이보다 짧은 칸만 항목 이름으로 본다 (hangul.LABEL)
HEAD_ROWS = 20                              # 머리글은 시트의 앞 이만큼이나, 빈 줄 바로 뒤에서 찾는다

MANY_NUMBERS = f"숫자가 많아 일부만 읽었습니다. 글이 든 줄을 먼저 읽고, 한 줄의 숫자는 {MAX_NUMBERS}칸까지 읽습니다."
CUT = "표가 너무 커서 일부만 읽었습니다. 새로운 글이 든 줄을 먼저 읽었습니다."
WIDE = "표가 너무 넓어 빈 칸을 표시하지 못했습니다. 값이 어느 열의 것인지는 원본에서 확인하세요."

_ESCAPED = re.compile(r"_x(D[89AB][0-9A-F]{2})__x(D[C-F][0-9A-F]{2})_|_x([0-9A-F]{4})_", re.IGNORECASE)
_PLAIN_NAME = re.compile(r"(sheet|시트|chart|차트|macro|dialog) ?\d*", re.IGNORECASE)          # 프로그램이 지은 이름
_LETTER = re.compile(r"[^\W\d_]")
_DIGIT = re.compile(r"\d")
# 글 하나의 상태 → 그 글이 든 줄의 차례. 0: 아직 보지 않았다, 1: 기호뿐이다, 2: 글, 3: 번호. 앞은 처음 나왔을 때, 뒤는 다시 나왔을 때
_FIRST, _LATER = (NUMBERS, NUMBERS, NEW, CODE), (NUMBERS, NUMBERS, AGAIN_SAID, AGAIN_SAID)
_COPIED = "[Threaded comment]"              # 댓글을 모르는 옛 Excel에 보일 사본


class Cell(NamedTuple):
    column: int
    text: str
    number: bool


@dataclass
class Sheet:
    name: str
    hidden: bool
    part: str                               # 빈 글이면 이름만 안다: 차트만 있는 시트, 파일에 없는 시트
    rows: list[Row] = field(default_factory=list)
    frozen: int = 0                         # 화면에 늘 보이게 고정한 줄의 수
    notes: list[str] = field(default_factory=list)


@dataclass
class Row:
    sheet: Sheet
    number: int
    cells: list[Cell]
    rank: int
    size: int


def read(package: Package, main: str) -> tuple[list[Place], list[str]]:
    book = _Book(package, main)
    # 작은 시트부터 읽는다: 수십만 줄짜리 시트 하나 때문에 나머지를 못 읽는 일이 없다. 보이는 차례는 문서의 것이다
    for sheet in sorted(book.sheets, key=lambda sheet: package.size(sheet.part)):
        if not sheet.part:
            continue
        try:
            package.budget.spend(office.SECTION)
            _Reader(book, sheet).read()
            _notes(book, sheet)
        except Full:
            package.cut = True
            break
    for rows in book.kept:
        for row in rows:
            row.sheet.rows.append(row)
    places = []
    for sheet in book.sheets:
        sheet.rows.sort(key=lambda row: row.number)
        places += _places(book, sheet)
    notes = package.notes(CUT)
    if book.many and not package.cut:
        notes.append(MANY_NUMBERS)
    if book.wide:
        notes.append(WIDE)
    return places, notes


class _Book:
    def __init__(self, package: Package, main: str):
        self.package = package
        self.many = self.wide = False
        self.kept: list[list[Row]] = [[], [], [], []]  # 차례(rank)마다 들고 있는 줄. 모든 시트의 것이다
        self.sizes = [0, 0, 0, 0]
        self.closed = [False] * 4                # 자리가 거의 없어 더 받지 않는 차례
        self.date1904 = False
        self.sheets: list[Sheet] = []
        relations = package.relations(main)
        taken: set[str] = set()

        def start(tag: str, attributes: dict[str, str]) -> None:
            package.budget.spend()
            tag = local(tag)
            if tag == "workbookPr":
                self.date1904 = attributes.get("date1904", "0").lower() in ("1", "true")
            elif tag == "sheet" and len(self.sheets) < MAX_CHUNKS:
                kind, part = relations.get(office.reference(attributes), ("", ""))
                if part not in package.parts or part in taken:      # 여러 이름이 한 시트를 가리키면 한 번만 읽는다
                    package.damaged, part = True, ""
                elif kind != "worksheet":                           # 차트나 매크로만 있는 시트
                    part = ""
                else:
                    taken.add(part)
                self.sheets.append(Sheet(office.label(_plain(attributes.get("name", ""))), attributes.get("state", "visible") != "visible", part))
            elif tag == "sheet":
                package.cut = True

        if not package.xml(main, start):
            package.damaged = True
            if not self.sheets:
                raise ExtractError(office.BROKEN)
        by_kind = {kind: part for kind, part in relations.values()}
        self.styles: list[int] = []                    # 칸의 서식 번호 → 표시 형식 번호
        self.codes: dict[int, str] = {}
        self._shown: dict[int, object] = {}
        self._dates: dict[int, bool] = {}
        if part := by_kind.get("styles"):
            self._read_styles(part)
        self.strings: list[str] = []
        self.partial = False                           # 글이 너무 많아 공유 문자열을 다 읽지 못했다
        self.known = bytearray()                       # 글마다의 상태 (_FIRST)
        if part := by_kind.get("sharedStrings"):
            self._read_strings(part)
        self.said: set[int] = set()                    # 공유하지 않은 글 가운데 이미 나온 것의 해시

    def _read_styles(self, part: str) -> None:
        inside = ""

        def start(tag: str, attributes: dict[str, str]) -> None:
            nonlocal inside
            self.package.budget.spend()
            tag = local(tag)
            if tag in ("numFmts", "cellXfs", "cellStyleXfs", "dxfs"):
                inside = tag
            elif tag == "numFmt" and inside == "numFmts" and len(self.codes) < MAX_STYLES:
                self.codes[_number(attributes.get("numFmtId"))] = attributes.get("formatCode", "")[:formats.MAX_CODE + 1]
            elif tag == "xf" and inside == "cellXfs" and len(self.styles) < MAX_STYLES:
                self.styles.append(_number(attributes.get("numFmtId")))

        self.package.damaged = not self.package.xml(part, start, root=("styleSheet",)) or self.package.damaged

    def _read_strings(self, part: str) -> None:
        """공유 문자열: 여러 칸이 함께 쓰는 글. 예산의 절반까지만 쓴다. 그래야 글이 아주 많은 문서에서도 칸을 읽을 몫이 남는다."""
        strings, said, budget = self.strings, Said(MAX_RAW), Budget(office.MAX_WORK // 2, self.package.budget.cancelled)
        inside, hidden, left, spend = False, False, MAX_TABLE_CHARS, budget.spend

        def start(tag: str, _attributes: dict[str, str]) -> None:
            nonlocal inside, hidden
            spend()
            tag = local(tag)
            if tag == "t":
                inside = not hidden
            elif tag == "rPh":                         # 일본어 읽는 법
                hidden = True

        def end(tag: str) -> None:
            nonlocal inside, hidden, left
            tag = local(tag)
            if tag == "t":
                inside = False
            elif tag == "rPh":
                hidden = False
            elif tag == "si":
                whole = self.plain(said.take())
                left -= len(whole) + 16
                if left < 0:
                    raise Full
                strings.append(whole)

        def text(data: str) -> None:
            if inside:
                said.add(data)

        try:
            self.package.damaged = not self.package.xml(part, start, end, text, budget, ("sst",)) or self.package.damaged
        except Full:
            self.package.cut = self.partial = True
        self.known = bytearray(len(strings))

    def shown(self, style: int, value: str) -> str:
        try:
            x = float(value)
        except ValueError:
            return value
        if not math.isfinite(x):
            return ""
        number = self.styles[style] if 0 <= style < len(self.styles) else 0
        show = self._shown.get(number)
        if show is None:
            show = self._shown[number] = formats.shower(self.codes.get(number) or formats.BUILT_IN.get(number, formats.GENERAL), self.date1904)
        return show(x)

    def plain(self, text: str) -> str:
        """칸 하나의 글. Excel이 받는 것보다 길면 앞부분만."""
        text = _plain(text)
        if len(text) > MAX_PIECE:
            self.package.long = True
        return text[:MAX_PIECE]

    def rank(self, text: str) -> int:
        """공유하지 않은 글이 든 줄의 차례."""
        state, key = _state(text), hash(text)
        if state == 1 or key in self.said:
            return _LATER[state]
        if len(self.said) < 1 << 20:
            self.said.add(key)
        return _FIRST[state]

    def room(self, rank: int) -> int:
        """이 차례의 줄이 쓸 수 있는 자리. 뒤의 차례가 쓰고 있는 자리도 쓸 수 있다."""
        return MAX_CHARS - sum(self.sizes[:rank + 1])

    def add(self, rank: int, size: int, row: Row | None = None) -> None:
        """자리를 쓴다. 모자라면 뒤의 차례부터 버린다. 처음 나온 글만으로 넘치면 Full."""
        if row is not None:
            self.kept[rank].append(row)
        self.sizes[rank] += size
        over = sum(self.sizes) - MAX_CHARS
        for worst in (NUMBERS, AGAIN_SAID, CODE):
            while over > 0 and worst > rank and self.kept[worst]:
                dropped = self.kept[worst].pop().size
                self.sizes[worst] -= dropped
                over -= dropped
                self.left_out(worst)
        if over > 0 and rank == NEW:
            raise Full

    def left_out(self, rank: int) -> None:
        """이 차례의 줄을 버렸다."""
        if rank == NUMBERS:
            self.many = True
        else:
            self.package.cut = True


class _Reader:
    """시트 하나의 XML을 흘려 읽는다. 칸마다 여러 번 불리는 코드라, 되도록 적게 한다."""

    def __init__(self, book: _Book, sheet: Sheet):
        self.book, self.sheet, self.package = book, sheet, book.package
        self.spend = book.package.budget.spend
        self.depth = self.row = self.column = 0
        self.left = MAX_ROW_CHARS
        self.cells: list[tuple[int, str, str, str]] = []      # 열, 종류, 서식, 글
        self.kind = self.style = ""
        self.value: list[str] | None = None
        self.take = False                                     # 지금 오는 글을 모은다
        self.phonetic = False
        self.merged: list[tuple[int, int, int]] = []          # 열, 첫 줄, 끝 줄
        self.names: dict[str, str] = {}

    def read(self) -> None:
        before = [len(rows) for rows in self.book.kept]
        self.package.damaged = not self.package.xml(self.sheet.part, self._start, self._end, self._text, counted=True) or self.package.damaged
        if self.merged:
            self._fill(sorted((row for rows, at in zip(self.book.kept, before) for row in rows[at:]), key=lambda row: row.number))

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        self.spend()
        self.depth += 1
        if self.depth > MAX_XML_DEPTH:
            raise Full
        name = self.names.get(tag)
        if name is None:
            name = self.names[tag] = local(tag)
            if self.depth == 1 and name != "worksheet":
                raise WrongPart
        if name == "c":
            at = attributes.get("r")
            self.column = _column(at) if at else self.column + 1
            self.kind, self.style, self.value = attributes.get("t", "n"), attributes.get("s", "0"), []
        elif name in ("v", "t"):
            self.take = self.value is not None and not self.phonetic
        elif name == "row":
            self.row = _number(attributes.get("r")) or self.row + 1
            self.column, self.cells, self.left = 0, [], MAX_ROW_CHARS
        elif name == "rPh":
            self.phonetic = True
        elif name == "mergeCell":
            self._merge(attributes.get("ref", ""))
        elif name == "pane" and attributes.get("state", "").startswith("frozen"):
            self.sheet.frozen = _number(attributes.get("ySplit", "").partition(".")[0])

    def _end(self, tag: str) -> None:
        self.depth -= 1
        name = self.names[tag]
        if name == "c":
            if self.value:
                if len(self.cells) < MAX_ROW:
                    value = "".join(self.value)
                    self.cells.append((self.column, self.kind, self.style, value.strip() if self.kind == "s" else value))
                else:
                    self.package.cut = True
            self.value = None
        elif name in ("v", "t"):
            self.take = False
        elif name == "row":
            if self.cells:
                self._keep()
                self.cells = []
        elif name == "rPh":
            self.phonetic = False

    def _text(self, data: str) -> None:
        if self.take:
            self.left -= len(data)
            if self.left > 0:
                self.value.append(data)
            else:
                self.package.cut = True

    def _keep(self) -> None:
        """줄 하나를 다 읽었다. 챙길 것인지 정한 다음에 숫자를 모양대로 바꾼다: 버릴 줄에는 일을 들이지 않는다."""
        book, rank = self.book, NUMBERS
        known, count = book.known, len(book.known)
        for _, kind, _, value in self.cells:
            if kind == "s":
                at = int(value) if value.isdecimal() and len(value) < 10 else count
                if at < count:
                    state = known[at]
                    if state:
                        own = _LATER[state]
                    else:
                        state = known[at] = _state(book.strings[at])
                        own = _FIRST[state]
                    if own < rank:
                        rank = own
                elif not book.partial:                # 파일에 없는 글을 가리킨다
                    self.package.damaged = True
            elif kind in ("str", "inlineStr"):
                rank = min(rank, book.rank(value))
        room = book.room(rank)
        if (room <= 0 or book.closed[rank]) and rank != NEW:
            book.left_out(rank)
            return
        row = self._row(rank, room)
        if row.size > room and rank != NEW:           # 줄의 중간에서 끊지 않는다. 새 글이 든 줄은 앞부분이라도 남긴다
            book.left_out(rank)
            book.closed[rank] = room < MAX_CHARS // 20        # 몇십 글자가 남았다고 나머지 수십만 줄을 모두 모양대로 바꿔 보지 않는다
        elif row.cells:
            book.add(rank, row.size, row)

    def _row(self, rank: int, room: int) -> Row:
        book, cells, numbers, size = self.book, [], 0, 8
        for column, kind, style, value in self.cells:
            number, counted = True, False
            if kind == "s":
                at = int(value) if value.isdecimal() and len(value) < 10 else -1
                text = " ".join(book.strings[at].split()) if 0 <= at < len(book.strings) else ""
                number = not _LETTER.search(text)
            elif kind in ("str", "inlineStr"):
                text = " ".join(book.plain(value).split())
                number = not _LETTER.search(text)
            elif kind == "b":
                counted = True
                text = "TRUE" if value.strip() == "1" else "FALSE"
            elif kind == "e":                         # #N/A, #REF!
                continue
            elif kind == "d":
                counted = True
                text = value.strip()[:40].replace("T00:00:00", "").replace("T", " ")
            else:
                counted = True
                text = book.shown(_number(style), value[:64])
            if not text:
                continue
            if counted:
                numbers += 1
                if numbers > MAX_NUMBERS:
                    book.many = True
                    continue
            cells.append(Cell(column, text, number))
            size += len(text) + 1
            if size > room:                           # 짧은 줄 하나가 아주 긴 글을 수천 번 가리킬 수 있다
                self.package.cut = self.package.cut or rank != NUMBERS
                break
        cells.sort(key=lambda cell: cell.column)
        return Row(self.sheet, self.row, cells, rank, size)

    def _merge(self, where: str) -> None:
        first, _, last = where.partition(":")
        top, bottom = _row_of(first), _row_of(last)
        if 0 < top < bottom and len(self.merged) < MAX_FILLED:
            self.merged.append((_column(first), top, bottom))

    def _fill(self, rows: list[Row]) -> None:
        """세로로 합친 항목 이름("영업부")은 걸친 줄마다 되풀이해, 조각이 나뉘어도 값과 떨어지지 않게 한다."""
        numbers, filled = [row.number for row in rows], 0
        cells: dict[int, dict[int, Cell]] = {}                   # 합친 칸이 걸친 줄: 열 → 칸

        def of(at: int) -> dict[int, Cell]:
            return cells.get(at) or cells.setdefault(at, {cell.column: cell for cell in rows[at].cells})

        for column, top, bottom in self.merged:
            at = bisect_left(numbers, top)
            cell = of(at).get(column) if at < len(rows) and numbers[at] == top else None
            if cell is None or cell.number or len(cell.text) > LABEL:
                continue
            for other in range(at + 1, bisect_right(numbers, bottom)):
                filled += 1
                if filled > MAX_FILLED:
                    break
                if column not in of(other):
                    of(other)[column] = cell
                    rows[other].size += len(cell.text) + 1
                    self.book.sizes[rows[other].rank] += len(cell.text) + 1
        for at, own in cells.items():
            if len(own) > len(rows[at].cells):
                rows[at].cells = [own[column] for column in sorted(own)]
        self.book.add(NEW, 0)                                    # 넘친 만큼 버린다


def _notes(book: _Book, sheet: Sheet) -> None:
    """칸에 붙인 메모와 댓글."""
    package = book.package
    relations = package.relations(sheet.part).values()
    threads = [part for kind, part in relations if kind == "threadedComment"]
    for part in [part for kind, part in relations if kind == "comments"] + threads:
        at, pieces, inside, hidden = "", Said(MAX_RAW), False, False

        def start(tag: str, attributes: dict[str, str]) -> None:
            nonlocal at, inside, hidden
            package.budget.spend()
            tag = local(tag)
            if tag in ("comment", "threadedComment"):
                at = attributes.get("ref", "")[:10]
            elif tag == "rPh":
                hidden = True
            inside = tag in ("t", "text") and not hidden

        def end(tag: str) -> None:
            nonlocal inside, hidden
            tag = local(tag)
            if tag in ("comment", "threadedComment"):
                said = " ".join(book.plain(pieces.take()).split())
                if said and not (threads and said.startswith(_COPIED)):
                    sheet.notes.append(f"{at}: {said}")
                    book.add(NEW, len(sheet.notes[-1]))
            elif tag == "rPh":
                hidden = False
            inside = False

        def text(data: str) -> None:
            if inside:
                pieces.add(data)

        package.damaged = not package.xml(part, start, end, text, root=("comments", "ThreadedComments")) or package.damaged


def _places(book: _Book, sheet: Sheet) -> list[Place]:
    named = bool(sheet.name) and not _PLAIN_NAME.fullmatch(sheet.name)
    label = office.named("시트", sheet.name, sheet.hidden)
    found = []
    if sheet.rows:
        found.append(Place(label, _lines(book, sheet), sheet.name if named else "", office.TABLE_SIZE))
    elif named:
        found.append(Place(label, [Line(sheet.name, rank=AGAIN_SAID)]))       # 빈 시트도 이름으로는 찾는다
    if sheet.notes:
        found.append(Place(office.named("시트", sheet.name, sheet.hidden, notes=True), [Line(note) for note in sheet.notes]))
    return found


def _lines(book: _Book, sheet: Sheet) -> list[Line]:
    columns = sorted({cell.column for row in sheet.rows for cell in row.cells})
    sparse = len(columns) > MAX_COLUMNS
    book.wide = book.wide or sparse and len(sheet.rows) > 1
    place = {column: i for i, column in enumerate(columns)}
    lines, head, before = [], "", 0
    for at, row in enumerate(sheet.rows):
        if sparse or len(row.cells) == 1 and row.cells[0].column == columns[0]:
            text = "\t".join(cell.text for cell in row.cells)
        else:
            filled = [""] * (place[row.cells[-1].column] + 1)
            for cell in row.cells:
                filled[place[cell.column]] = cell.text
            text = "\t".join(filled)
        # 머리글은 그 줄 자신에게는 되풀이하지 않는다
        lines.append(Line(text, head, row.rank))
        if _is_head(sheet, at, bool(head), row.number - before > 1) and len(text) <= MAX_HEAD:
            head = text
        before = row.number
    return lines


def _is_head(sheet: Sheet, at: int, found: bool, apart: bool) -> bool:
    """표의 머리글인가: 고정한 줄의 마지막이거나, 이름만 두 칸 넘게 있는 첫 줄. 한 시트에 표가 여럿이면 빈 줄 뒤에서 다시 찾는다."""
    row = sheet.rows[at]
    if row.number <= sheet.frozen:
        return len(row.cells) > 1
    if found and not apart or not found and at >= HEAD_ROWS:
        return False
    if len(row.cells) < 2 or any(cell.number or len(cell.text) > LABEL for cell in row.cells) or at + 1 >= len(sheet.rows):
        return False
    return not found or any(cell.number for cell in sheet.rows[at + 1].cells)


def _state(text: str) -> int:
    return 2 if _LETTER.search(text) else 3 if _DIGIT.search(text) else 1


def _plain(text: str) -> str:
    """Excel은 XML에 적을 수 없는 글자를 _x000D_처럼 적는다. 이모지처럼 둘로 나눠 적은 글자(_xD83D__xDE00_)는 하나로 합친다."""
    return _ESCAPED.sub(_unescaped, text) if "_x" in text else text


def _unescaped(found: re.Match) -> str:
    if found[1]:
        return chr(0x10000 + (int(found[1], 16) - 0xD800 << 10) + int(found[2], 16) - 0xDC00)
    code = int(found[3], 16)
    return chr(code) if code >= 32 and not 0xD800 <= code < 0xE000 else " "


def _number(text: str | None) -> int:
    return int(text) if text and text.isascii() and text.isdecimal() and len(text) < 10 else 0


def _column(at: str) -> int:
    """"AB12" → 28."""
    number = 0
    for ch in at[:3].upper():
        if not "A" <= ch <= "Z":
            break
        number = number * 26 + ord(ch) - 64
    return number


def _row_of(at: str) -> int:
    return _number(at.lstrip("$ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"))
