"""엑셀과 파워포인트 문서에서 글을 꺼내, 시트와 슬라이드마다 색인할 조각으로 나눈다. 표준 라이브러리만 쓰고, Office가 없어도 된다.

  .xlsx .xlsm .xltx ─► Package(ZIP) ─► sheets.py ─┐
  .pptx .pptm .ppsx .potx ──────────► slides.py ─┴─► Place(시트, 슬라이드, 메모) ─► cut ─► Piece(색인할 조각)

인터넷에서 받은 파일을 여는 코드다. 한글 문서(hangul.py)와 같은 방어를 함께 쓴다: 읽는 일의 양(Budget), 푸는 크기, XML의 깊이와 이름, DOCTYPE.
매크로와 수식은 실행하지 않는다. 문서가 가리키는 바깥의 것은 열지 않고, 안의 것은 압축에 든 이름으로만 찾는다(파일 경로로 쓰지 않는다)."""

from __future__ import annotations

import errno
import io
import json
import logging
import os
import posixpath
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import BinaryIO, Callable, NamedTuple
from xml.parsers import expat

from . import hangul, search_text
from .extractors import MAX_CHUNKS, Budget, ExtractError, Full, LeftOut, Metered, Stopped, doubled, opened, read_xml

log = logging.getLogger(__name__)

# 읽는 일의 양(Budget): XML 태그 하나가 1이다. 칸이 다섯인 줄 50만 개가 1,150만을 쓴다
MAX_WORK = 24_000_000
MAX_XML_BYTES = 768 << 20       # 푸는 XML. 흘려 읽으므로 메모리는 쓰지 않는다
AMOUNT_WORK, EMPTY_SHEET = 1 << 14, 1200        # 목록만 볼 때 읽어도 되는 양(2KB가 1), 빈 시트를 푼 크기(바이트)
MAX_LISTING = 4 << 20           # 압축에 든 항목의 목록. 슬라이드마다 글, 관계, 메모, 그림이 따로 들어 있다
MAX_XML_DEPTH = 1000
SECTION = 50                    # 부분 하나를 여는 일
MAX_RELATIONS = 20_000          # 부분 하나가 가리키는 것
MAX_TARGET = 1000               # 그 이름의 길이
MAX_PIECE = 32_767              # 칸이나 문단 하나의 글자 수. Excel이 칸 하나에 받는 만큼이다
# 이보다 작은 파일은 통째로 메모리에 올리고 바로 닫는다. 열어 둔 동안에는 다른 파일로 통째로 바꾸는 저장(Excel의 방식)이 막힐 수 있다(original.py)
HELD = 64 << 20
TABLE_SIZE, TEXT_SIZE = 500, 900        # 시트의 조각과 슬라이드의 조각 하나의 글자 수 (docs/architecture.md 2.4.23에서 견주었다)
# 뜻으로도 찾는 조각의 수. 나머지는 낱말로만 찾는다. 이미 나온 글과 숫자뿐인 조각("서울지점, 정상, 31")은 새 뜻이 없어 AGAIN개까지고, 모두 더해도
# VECTORS개를 넘지 않는다
VECTORS, AGAIN = 1000, 40
# 짧은 조각은 말 한 마디만 비슷해도 점수가 높다. 이어진 조각을 이만큼씩 묶어 한 번 더 재고, 파일의 차례를 정할 때 그 점수도 함께 본다(searcher.AROUND).
# 다른 문서의 조각 하나(extractors.CHUNK_SIZE)만큼이다. 묶음의 벡터도 VECTORS에 든다
AROUND = 900
# 줄의 차례. 한도에 닿으면 뒤의 것부터 버린다: 처음 나온 글, 처음 나온 번호(글 형식으로 적은 학번이나 전화번호), 이미 나온 글만 든 줄, 숫자만 있는 줄
NEW, CODE, AGAIN_SAID, NUMBERS = range(4)
_LETTER = re.compile(r"[^\W\d_]")
MAX_LABEL = 40                  # 자리에 보이는 시트 이름의 길이. Excel은 31자까지다

LOCKED = "암호가 걸린 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
OLD = "옛 형식(xls, ppt)이나 바이너리 형식(xlsb)의 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
EMPTY = "내용이 없는(0바이트) 파일입니다."
UNKNOWN = "엑셀이나 파워포인트 문서가 아니거나 앞부분이 손상돼 내용을 읽지 못했습니다."
BROKEN = "손상된 문서라 읽지 못했습니다."
DAMAGED = "문서가 손상돼 읽을 수 있는 부분만 읽었습니다."
CUT = "문서가 너무 커서 일부만 읽었습니다."
LONG = "아주 긴 글이 든 칸이나 문단은 앞부분만 읽었습니다."
TOO_BIG = "문서가 너무 크거나 복잡해 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
NO_MEMORY = "메모리가 모자라 이 문서의 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
UNEXPECTED = "문서에 예상하지 못한 내용이 있어 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."


class Line(NamedTuple):
    """글 한 줄이나 표의 줄 하나(칸 사이는 탭)."""
    text: str
    head: str = ""              # 조각이 이 줄에서 시작하면 앞에 되풀이할 글: 표의 머리글
    rank: int = NEW


@dataclass
class Place:
    """결과에 보일 자리 하나: 슬라이드, 시트, 그 메모."""
    label: str
    lines: list[Line] = field(default_factory=list)
    head: str = ""              # 조각마다 맨 앞에 되풀이할 글: 시트 이름
    size: int = TEXT_SIZE       # 조각 하나의 글자 수


class Piece(NamedTuple):
    text: str                   # 색인에 담고 미리보기에 보이는 글
    spoken: str | None          # 엔진에 보낼 글. 없으면 낱말로만 찾는다
    rank: int = NEW             # 든 줄 가운데 가장 앞선 것


@dataclass
class Reading:
    pieces: list[Piece]
    places: list[tuple[int, str]]        # (첫 조각의 번호, 1부터, 자리)
    note: str | None                     # 다 읽지 못했으면 그 까닭
    chars: int
    around: list[tuple[int, int, str]] = field(default_factory=list)         # 묶음: (첫 조각, 마지막 조각, 엔진에 보낼 글)


def hold(file: BinaryIO) -> BinaryIO | None:
    """파일을 메모리에 옮긴 것. 너무 크면 None: 열어 둔 채로 읽는다."""
    file.seek(0)
    size = os.fstat(file.fileno()).st_size
    return io.BytesIO(file.read()) if size <= HELD else None


def read(source: str | BinaryIO, cancelled: Callable[[], bool] = lambda: False) -> Reading:
    """읽을 수 없는 종류면 LeftOut, 깨졌으면 ExtractError. 확장자가 아니라 내용으로 형식을 가린다."""
    try:
        with opened(source) as file:
            head = file.read(8)
            if not head:
                raise ExtractError(EMPTY)
            budget = Budget(MAX_WORK, cancelled)
            if head == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                raise LeftOut(LOCKED if "EncryptedPackage" in _names(file, budget) else OLD)
            if not head.startswith(b"PK"):
                raise ExtractError(UNKNOWN)
            return _read(Package(file, budget))
    except (ExtractError, Stopped):
        raise
    except (struct.error, zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError, UnicodeDecodeError, zlib.error,
            expat.ExpatError) as error:
        raise ExtractError(f"{BROKEN} ({type(error).__name__})") from None
    except OSError as error:
        if error.errno != errno.EINVAL:         # 잠긴 파일이나 빠진 드라이브는 색인기가 나중에 다시 읽는다
            raise
        raise ExtractError(f"{BROKEN} (OSError)") from None
    except Full:
        raise ExtractError(TOO_BIG) from None
    except MemoryError:
        raise ExtractError(NO_MEMORY) from None
    except Exception as error:  # noqa: BLE001 - 까닭은 미리보기에 그대로 보인다: 파이썬의 오류 문구를 내보내지 않는다
        log.exception("unexpected error in an office document")
        raise ExtractError(f"{UNEXPECTED} ({type(error).__name__})") from None


def _names(file: BinaryIO, budget: Budget) -> set[str]:
    try:
        return hangul.storage_names(file, budget)
    except (ExtractError, struct.error, IndexError, OSError):
        raise ExtractError(UNKNOWN) from None


class Amount(NamedTuple):
    """압축의 목록만 보고 아는 것: 글을 읽기 전에 걸릴 시간을 어림할 때 쓴다(pace.Weigh)."""
    sheets: int = 0              # 시트의 수. 빈 시트(엑셀이 새 파일에 세 장씩 넣던 것)는 세지 않는다
    slides: int = 0              # 슬라이드와 발표자 메모의 수
    cells: int = 0               # 시트를 푼 크기
    words: int = 0               # 여러 칸이 함께 쓰는 글(sharedStrings)을 푼 크기
    drawn: int = 0               # 슬라이드와 메모를 푼 크기


def amount(file: BinaryIO) -> Amount | None:
    """`file`에 든 것의 양. 오피스 문서가 아니거나 깨졌으면 None. 내용은 풀지 않는다."""
    try:
        parts = Package(file, Budget(AMOUNT_WORK)).parts
    except (ExtractError, Full, OSError, ValueError, struct.error, zipfile.BadZipFile, NotImplementedError, EOFError, RuntimeError):
        return None
    sheets, slides = ([part.file_size for name, part in parts.items() if name.startswith(folders) and name.endswith(".xml")]
                      for folders in (("xl/worksheets/",), ("ppt/slides/", "ppt/notesslides/")))
    words = parts.get("xl/sharedstrings.xml")
    return Amount(sum(size > EMPTY_SHEET for size in sheets), len(slides), sum(sheets), words.file_size if words else 0, sum(slides)) if sheets or slides else None


def _read(package: Package) -> Reading:
    from . import sheets, slides           # 둘 다 이 모듈을 쓴다

    main = next((target for kind, target in package.relations("").values() if kind == "officeDocument"), None)
    if main is None:
        raise ExtractError(UNKNOWN)
    if main.endswith(".bin"):
        raise LeftOut(OLD)
    what = package.root(main)
    reader = {"workbook": sheets, "presentation": slides}.get(what)
    if reader is None:
        raise ExtractError(UNKNOWN)
    places, notes = reader.read(package, main)
    found = cut(places)
    if notes and not found.pieces:                   # 한 줄도 읽지 못했다
        raise ExtractError(BROKEN if package.damaged else TOO_BIG)
    if found.note and not any("일부만" in note for note in notes):
        notes.insert(0, found.note)
    found.note = "\n".join(notes) or None
    return found


class Package:
    """OOXML의 압축 파일. 부분은 안에 든 이름으로만 찾는다."""

    def __init__(self, file: BinaryIO, budget: Budget):
        self.budget = budget
        self.archive = zipfile.ZipFile(Metered(file, budget, MAX_LISTING))
        self.left = [MAX_XML_BYTES]
        parts = self.archive.infolist()
        # Office가 쓰는 두 방식만 푼다. 다른 방식(LZMA)은 머리에 적힌 만큼 메모리를 먼저 잡는다
        if any(part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for part in parts):
            raise ExtractError(UNKNOWN)
        self.parts = {part.filename.replace("\\", "/").lstrip("/").lower(): part for part in parts}       # 이름은 대소문자를 가리지 않는다
        self.damaged = doubled(parts)                # 없거나 깨진 부분이 있었다
        self.cut = self.long = False                 # 한도에 닿았다, 아주 긴 글을 잘랐다

    def notes(self, cut: str) -> list[str]:
        """다 읽지 못한 까닭. 여럿이면 모두 알린다."""
        return [note for said, note in ((self.cut, cut), (self.damaged, DAMAGED), (self.long, LONG)) if said]

    def size(self, name: str) -> int:
        """푼 크기. 없는 부분이면 0."""
        part = self.parts.get(name)
        return part.file_size if part is not None else 0

    def xml(self, name: str, start: Callable, end: Callable = lambda name: None, text: Callable = lambda text: None,
            budget: Budget | None = None, root: tuple[str, ...] = (), counted: bool = False) -> bool:
        """부분 하나를 흘려 읽는다. 없거나, 첫 태그가 `root`가 아니거나(다른 부분을 가리켰다), 중간에 깨졌으면 False. 해석기는 닫히지 않은 태그를
        모두 쥐고 있으므로 깊이에 끝을 둔다. `counted`: 태그가 수천만 개일 수 있어 읽는 쪽이 깊이와 첫 태그를 직접 본다."""
        budget = budget or self.budget
        if not counted:
            start, end = _shallow(start, end, root)
        budget.spend(SECTION)
        if (found := self.parts.get(name)) is None:
            return False
        try:
            with self.archive.open(found) as part:
                read_xml(part, budget, self.left, start, end, text)
        except (WrongPart, expat.ExpatError, zipfile.BadZipFile, zlib.error, EOFError, LookupError, ValueError, RuntimeError, NotImplementedError):
            return False                    # 뒤의 것들은 모르는 인코딩, 암호가 걸린 항목, 모르는 압축
        return True

    def root(self, name: str) -> str:
        """부분의 첫 태그."""
        first: list[str] = []

        def start(tag: str, _attributes: dict[str, str]) -> None:
            first.append(local(tag))
            raise _Enough

        try:
            self.xml(name, start)
        except _Enough:
            pass
        return first[0] if first else ""

    def relations(self, name: str) -> dict[str, tuple[str, str]]:
        """`name`이 가리키는 것: 번호 → (종류, 압축 안의 이름). 바깥을 가리키는 것은 뺀다. 안을 벗어나는 경로는 압축에 없는 이름이 될 뿐이다."""
        folder, _, own = name.rpartition("/")
        found: dict[str, tuple[str, str]] = {}

        def start(tag: str, attributes: dict[str, str]) -> None:
            self.budget.spend(4)            # 경로를 맞추는 일
            target = attributes.get("Target", "").replace("\\", "/")
            if local(tag) != "Relationship" or attributes.get("TargetMode", "").lower() == "external":
                return
            if len(target) > MAX_TARGET:
                self.damaged = True
                return
            if len(found) >= MAX_RELATIONS:
                self.cut = True
                return
            path = posixpath.normpath(posixpath.join("/", folder, target)).lstrip("/").lower()
            found.setdefault(attributes.get("Id", "")[:MAX_TARGET], (attributes.get("Type", "").rpartition("/")[2][:MAX_TARGET], path))

        listing = f"{folder}/_rels/{own}.rels".lstrip("/")
        if listing in self.parts and not self.xml(listing, start):
            self.damaged = True
        return found


class _Enough(Exception):
    """볼 것을 다 보았다."""


class WrongPart(Exception):
    """시트라고 적힌 것이 시트가 아니다."""


def _shallow(start: Callable, end: Callable, root: tuple[str, ...]) -> tuple[Callable, Callable]:
    depth = 0

    def entered(tag: str, attributes: dict[str, str]) -> None:
        nonlocal depth
        depth += 1
        if depth > MAX_XML_DEPTH:
            raise Full
        if depth == 1 and root and local(tag) not in root:
            raise WrongPart
        start(tag, attributes)

    def closed(tag: str) -> None:
        nonlocal depth
        depth -= 1
        end(tag)

    return entered, closed


class Said:
    """태그 사이로 나뉘어 오는 글을 모은다. 한 칸이나 문단에 몇백 MB가 들어 있어도 앞부분만 든다. `left`가 0보다 작으면 잘린 것이다."""

    def __init__(self, most: int = MAX_PIECE):
        self.pieces: list[str] = []
        self.left = self.most = most

    def add(self, data: str) -> None:
        if self.left > 0:
            self.pieces.append(data[:self.left])
            self.left -= len(data)

    def take(self) -> str:
        """모은 글. 다시 처음부터 모은다."""
        text = "".join(self.pieces)
        self.__init__(self.most)
        return text


def local(name: str) -> str:
    """이름공간의 접두어를 뗀 이름. 접두어는 문서마다 다를 수 있다."""
    return name.rpartition(":")[2]


def reference(attributes: dict[str, str]) -> str:
    """`r:id`. 접두어가 없는 id는 다른 번호다."""
    return next((value for name, value in attributes.items() if name.endswith(":id")), "")


def named(kind: str, name: str, hidden: bool, notes: bool = False) -> str:
    """결과와 미리보기에 보일 자리: "슬라이드 3", "시트 예산 (숨김)", "슬라이드 4 (메모)"."""
    marks = ", ".join(mark for mark, said in (("숨김", hidden), ("메모", notes)) if said)
    return f"{kind} {name}" + (f" ({marks})" if marks else "")


ASIDE = re.compile(r" \((?:숨김|메모|숨김, 메모)\)$")          # named()가 이름 뒤에 붙인 것. 칸이 좁아도 줄이지 않는다


def label(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_LABEL else text[:MAX_LABEL - 1] + "…"


def cut(places: list[Place]) -> Reading:
    """자리마다 조각으로. 조각은 자리를 넘지 않고, 표의 줄 가운데에서 끊지 않는다. 줄의 중간에서 표가 나뉘면 머리글을 되풀이한다. 되풀이한 글과
    조각의 글 사이에는 빈 줄을 둔다: 빈 줄은 거기에만 있으므로(글의 빈 줄은 읽을 때 뺀다) 미리보기가 되풀이한 글을 가려낸다(own_text).
    조각이 MAX_CHUNKS개를 넘으면 차례(rank)가 뒤인 것부터 버린다: 되풀이되는 줄 수천 개가 마지막의 새 글을 밀어내지 않는다."""
    found: list[tuple[int, int, Piece]] = []         # (자리의 번호, 자리 안의 번호, 조각)
    for at, place in enumerate(places):
        for inside, (head, lines) in enumerate(_split(place)):
            body = "\n".join(line.text for line in lines)
            # 숫자만 있는 줄은 글이 든 줄과 함께 보내지 않는다: 수천 줄 사이의 "정전으로 비상 발전기 가동" 한 줄이 묻힌다
            said = [line for line in lines if line.rank != NUMBERS] or lines
            spoken = "\n".join(filter(None, (place.head, *map(_spoken, said))))
            found.append((at, inside, Piece(f"{head}\n\n{body}" if head else body, spoken, min(line.rank for line in lines))))
    full = len(found) > MAX_CHUNKS
    if full:
        kept = sorted(range(len(found)), key=lambda number: (found[number][2].rank, number))[:MAX_CHUNKS]
        found = [found[number] for number in sorted(kept)]
    starts: list[tuple[int, str]] = []
    before = None
    for number, (at, _, _) in enumerate(found, 1):
        if at != before:
            starts.append((number, places[at].label))
            before = at
    # 자리마다 앞의 조각부터 고루 고른다: 큰 시트 하나가 나머지의 몫을 다 쓰지 않는다
    turn = sorted(range(len(found)), key=lambda number: (found[number][1], number))
    new = [number for number in turn if found[number][2].rank == NEW][:VECTORS]
    # 글 형식의 번호만 있는 조각은 뜻이 없다: 글자로만 찾는다
    rest = [number for number in turn if (piece := found[number][2]).rank > CODE or piece.rank == CODE and _LETTER.search(own_text(piece.text))]
    most, over = VECTORS, 1
    while over > 0:
        chosen = sorted((*new[:most], *rest[:max(0, min(AGAIN, most - len(new)))]))
        chosen = [number for number in chosen if search_text.has_words(found[number][2].spoken)]        # 나머지는 색인기도 벡터를 만들지 않는다
        around = _around([(number, found[number][2].spoken) for number in chosen])
        over = len(chosen) + len(around) - VECTORS
        most -= max(over, 0)
    kept = set(chosen)
    pieces = [piece if number in kept else piece._replace(spoken=None) for number, (_, _, piece) in enumerate(found)]
    return Reading(pieces, starts, CUT if full else None, sum(len(piece.text) for piece in pieces), around)


def _around(pieces: list[tuple[int, str]]) -> list[tuple[int, int, str]]:
    """이어진 조각의 묶음. 벡터가 없는 조각(번호와 숫자뿐)이 사이에 있으면 나눈다: 수천 줄 떨어진 것끼리는 앞뒤가 아니다. 조각 하나뿐인 묶음은 그
    조각과 같으므로 만들지 않는다."""
    groups: list[list[tuple[int, str]]] = []
    size = AROUND
    for number, spoken in pieces:
        if size + len(spoken) > AROUND or groups[-1][-1][0] != number - 1:
            groups.append([])
            size = 0
        groups[-1].append((number, spoken))
        size += len(spoken) + 1
    return [(group[0][0] + 1, group[-1][0] + 1, "\n".join(spoken for _, spoken in group)) for group in groups if len(group) > 1]


def _split(place: Place):
    """(되풀이할 글, 줄들)."""
    lines: list[Line] = []
    size = 0
    first = True
    for line in (part for whole in place.lines for part in _parts(whole, place.size)):
        if lines and size + len(line.text) > place.size:
            yield _head(place, lines[0], first), lines
            lines, size, first = [], 0, False
        lines.append(line)
        size += len(line.text) + 1
    if lines:
        yield _head(place, lines[0], first), lines


def _head(place: Place, line: Line, first: bool) -> str:
    return "\n".join(filter(None, (place.head, "" if first else line.head)))


def _parts(line: Line, size: int):
    """아주 긴 줄(긴 글이 든 칸)은 공백에서 나눈다."""
    text = line.text
    if len(text) <= size * 2:
        yield line
        return
    at = 0
    while at < len(text):
        end = at + size
        if end < len(text):
            space = max(text.rfind(" ", at + size // 2, end), text.rfind("\t", at + size // 2, end))
            end = space if space > 0 else end
        part = text[at:end].strip()
        if part:
            yield line._replace(text=part)
        at = end


def _spoken(line: Line) -> str:
    """엔진에 보낼 모양. 표의 줄은 칸마다 머리글의 이름을 붙인다("품명: 접착제, 현재 수량: 6"): 그래야 줄 하나의 뜻이 벡터에 남는다."""
    if "\t" not in line.text:
        return line.text
    cells, names = line.text.split("\t"), line.head.split("\t")
    if len(names) < 2:
        return " | ".join(cells)
    return ", ".join(f"{names[i]}: {cell}" if i < len(names) and names[i] else cell for i, cell in enumerate(cells) if cell)


def own_text(text: str) -> str:
    """조각에서 되풀이한 머리글을 뺀 글."""
    return text.partition("\n\n")[2] or text


def listed(places: str | None) -> list:
    """색인에서 읽은 자리의 목록."""
    try:
        found = json.loads(places or "[]")
    except ValueError:
        return []
    return found if isinstance(found, list) else []


def place(hit) -> str | None:
    """찾은 것의 자리. 이름으로만 찾았거나 다른 종류의 문서면 없다."""
    return place_of((getattr(hit, "info", None) or {}).get("places"), hit.loc)


def place_of(places: object, chunk: float | None) -> str | None:
    """`chunk`번째 조각의 자리. places는 색인에 적어 둔 Reading.places."""
    found = None
    if isinstance(places, list) and chunk is not None:
        for entry in places:
            if not (isinstance(entry, list) and len(entry) == 2 and isinstance(entry[0], int) and isinstance(entry[1], str)) or entry[0] > chunk:
                break
            found = entry[1]
    return found
