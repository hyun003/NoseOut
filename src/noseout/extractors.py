"""파일에서 색인할 내용을 꺼낸다: 문서 텍스트 청크, PDF 페이지(텍스트 또는 렌더링한 그림), 이미지 정보.
원본 Extractors.swift, PDF+Portable.swift, Images+Portable.swift의 동작을 따른다. 파일은 읽기만 한다.
아래 함수의 `source`는 경로이거나 이미 연 파일이다. 색인은 열어서 확인한 파일을 준다(original.py)."""

from __future__ import annotations

import os
import re
import sys
import threading
import zipfile
from bisect import bisect_left
from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from itertools import groupby, islice
from pathlib import Path
from typing import BinaryIO, Callable, Iterator
from xml.parsers import expat

from PIL import ExifTags, Image, ImageOps

from . import rules, search_text, when_what

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except ImportError:  # HEIC 없이도 나머지는 동작
    pass

CHUNK_SIZE = 1800
CHUNK_OVERLAP = 200
MAX_CHUNKS = 5000
MAX_PAGES = 5000
MIN_PAGE_TEXT = 200       # 이보다 글자가 적은 페이지는 그림으로 렌더링해 이미지 벡터를 만든다
SHORT_PAGE_WORDS = 5      # 그런 쪽도 단어가 이만큼 있으면 글 벡터를 함께 만든다. 머리글과 바닥글의 단어는 세지 않는다
EDGE = 0.15               # 머리글과 바닥글은 쪽의 맨 위나 맨 아래 이만큼(높이의 비율) 안에 있고
NEARBY = 4                # 앞뒤 이만큼의 쪽에서 같은 자리에 되풀이된다 (홀수 쪽과 짝수 쪽이 따로인 책도 든다)
REPEATED = 3              # 그 쪽까지 이만큼의 쪽에 있어야 되풀이다
_DIGITS = re.compile(r"\d+")
PAGE_TEXT_LIMIT = 4000    # 페이지 텍스트 임베딩에 쓰는 앞부분
RENDER_PIXELS = 1400      # 렌더링한 페이지의 긴 변
# 텍스트 파일은 앞부분만 읽는다. MAX_CHUNKS × CHUNK_SIZE(900만 자)를 덮는 크기라 결과는 같고, 수 GB짜리 덤프가
# 메모리를 다 쓰지 않는다.
MAX_TEXT_BYTES = 32 * 1024 * 1024
# docx는 압축을 풀어 통째로 메모리에 올린다(python-docx). 작은 파일이 수 GB로 풀리면 앱이 메모리를 다 쓰므로 풀기 전에 크기를 본다.
# - 전체: Word가 여는 문서의 상한이 512MB다(Microsoft의 Word 사양). 정상 문서는 이를 넘지 않는다.
# - 글(XML): 색인하는 양(900만 자)을 서식이 아주 잘게 나뉜 문서로 만들어도 99MB였고 읽을 때 메모리를 1.2GB 썼다(2026-12-31 측정).
MAX_DOCX_BYTES = 512 * 1024 * 1024
MAX_DOCX_XML_BYTES = 128 * 1024 * 1024
# docx와 한글 문서의 크기 제한. 열은 Word의 한도인 63개, 표에서 읽는 글은 MAX_TEXT_BYTES와 같은 수까지다(색인하는 양인 900만 자를 덮는다).
MAX_TABLE_COLUMNS = 63
MAX_TABLE_CHARS = 32 * 1024 * 1024
BLOCK = 1 << 16           # 긴 글은 이만큼씩 나눠 다룬다
# 문서가 아무리 커도 이보다 작다. 한글로 저장한 HWPX 3,491개에서 목록은 길어야 31KB, 태그 하나는 1.2KB, 서로 다른 이름은 321개였다
MAX_LISTING = 1 << 20     # ZIP에 든 항목의 목록. 이름만 적힌 항목이 2만 개쯤 들어간다
MAX_TAG = 1 << 23         # XML의 태그나 주석 하나. 해석기는 하나가 다 올 때까지 모은다
NAME = 16                 # XML에서 처음 보는 이름 하나의 일. 해석기가 끝까지 들고 있다
MAX_REPEATED_CELL = 20    # 가로로 합친 칸은 이보다 길면 열마다 되풀이하지 않는다


class ExtractError(Exception):
    pass


class Stopped(Exception):
    """사용자가 멈춰서 읽다 만 파일. 실패가 아니다: 되돌리고 다음 색인에서 처음부터 다시 읽는다."""


class LeftOut(ExtractError):
    """읽을 수는 있지만 색인하지 않기로 한 파일(코드 색인: 바이너리, 생성·압축된 코드, 개인 키). failed가 아니라 skipped."""


class Full(Exception):
    """한도에 걸렸다: 지금까지 읽은 것으로 끝낸다."""


class Budget:
    """파일 하나를 읽는 일의 양. 되풀이하는 자리는 모두 여기를 지나고, 한도와 중지는 여기서만 본다.
    시간이 아니라 양으로 센다: 긴 문서는 나눠 색인하느라 여러 번 읽는데, PC가 바쁘다고 읽을 때마다 다른 자리에서 잘리면 조각이 어긋난다."""

    LOOK = 4096          # 이만큼 일할 때마다(10ms쯤) 중지를 본다

    def __init__(self, work: int, cancelled: Callable[[], bool] = lambda: False):
        self.left = work
        self.cancelled = cancelled
        self.next_look = work - self.LOOK

    def spend(self, amount: int = 1) -> None:
        """새로 읽는 일. 다 썼으면 Full."""
        self.left -= amount
        if self.left < self.next_look:
            self._look()
            if self.left <= 0:
                raise Full

    def owe(self, amount: int = 0) -> None:
        """이미 읽은 것을 짜는 일. 읽은 것을 잃지 않게 다 썼어도 끝내고, 그다음 읽기가 멈춘다."""
        self.left -= amount
        if self.left < self.next_look:
            self._look()

    def _look(self) -> None:
        self.next_look = max(0, self.left - self.LOOK)
        if self.cancelled():
            raise Stopped


class Metered:
    """zipfile에 넘기는 파일. zipfile이 안에서 읽는 것도 예산에 들고(2KB가 1) 그 사이에도 중지를 본다. 한 번에 크게 읽는 것은 항목의
    목록뿐이다. 너무 긴 목록은 읽기 전에 그만둔다."""

    def __init__(self, file: BinaryIO, budget: Budget, listing: int | None = None):
        self.file, self.budget, self.listing = file, budget, MAX_LISTING if listing is None else listing
        self.seek, self.tell, self.seekable = file.seek, file.tell, file.seekable

    def read(self, size: int = -1) -> bytes:
        if not 0 <= size <= self.listing:
            raise Full
        self.budget.spend(1 + (size >> 11))
        return self.file.read(size)


def doubled(parts: list[zipfile.ZipInfo]) -> bool:
    """ZIP에 이름이 같고 내용이 다른 항목이 있는가. 뒤의 것만 읽게 되므로, 정상적인 프로그램이 만든 문서가 아니다."""
    seen: dict[str, tuple[int, int]] = {}
    return any(seen.setdefault(part.filename.replace("\\", "/").lstrip("/").lower(), (part.CRC, part.file_size)) != (part.CRC, part.file_size) for part in parts)


def read_xml(part: BinaryIO, budget: Budget, left: list[int], start: Callable, end: Callable, text: Callable) -> None:
    """XML을 흘려 읽으며 태그(`start`, `end`)와 글(`text`)을 넘긴다. 나무를 만들지 않으므로 큰 문서도 메모리를 쓰지 않는다.
    이름은 적힌 그대로(`hp:p`) 온다. 이름공간의 주소를 이름마다 붙이지 않아야 일과 메모리가 파일의 크기에 비례한다. 해석기가 안에 쥐고
    있는 것도 예산과 한도를 지난다: 처음 보는 이름, 아직 끝나지 않은 태그.
    `left`: 더 풀어도 되는 바이트 수. 한 문서의 여러 부분이 함께 쓴다."""
    names: dict[str, str] = {}
    parser = expat.ParserCreate(intern=names)
    parser.buffer_text = True
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, text
    parser.StartDoctypeDeclHandler = _doctype
    known = given = done = 0
    while data := part.read(BLOCK):
        left[0] -= len(data)
        if left[0] < 0:
            raise Full
        budget.spend(1 + (len(data) >> 8))
        parser.Parse(data)
        given += len(data)
        done = max(done, parser.CurrentByteIndex)         # 끝난 태그까지. 아직 보지 않았으면 -1
        if given - done > MAX_TAG:
            raise Full
        if len(names) > known:
            budget.spend(sum(NAME + (len(name) >> 3) for name in islice(reversed(names), len(names) - known)))
            known = len(names)
    parser.Parse(b"", True)


def _doctype(*_args) -> None:
    raise ExtractError("정상적인 문서에 없는 내용(DOCTYPE)이 들어 있어 읽지 않았습니다.")


@contextmanager
def opened(source: str | BinaryIO) -> Iterator[BinaryIO]:
    """경로면 열고, 이미 연 파일이면 그 파일을 처음부터."""
    if isinstance(source, (str, os.PathLike)):
        with open(source, "rb") as file:
            yield file
    else:
        source.seek(0)
        yield source


def name_of(source: str | BinaryIO) -> str:
    return str(getattr(source, "name", source))


# 문서


def chunks(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP, limit: int = MAX_CHUNKS) -> list[str]:
    """~size자 조각, 조금씩 겹치고 공백에서 끊는다 (원본 Extractors.chunks와 같은 규칙)."""
    clean = _one_space(text)
    clean = re.sub(r"\n\s*\n\s*\n+", "\n\n", clean).strip()
    out: list[str] = []
    start = 0
    n = len(clean)
    while start < n and len(out) < limit:
        end = min(start + size, n)
        if end < n:
            space = max((i for i in range(start, end) if clean[i].isspace()), default=-1)
            if space - start > size // 2:
                end = space
        piece = clean[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        nxt = max(end - overlap, start)
        if nxt <= start:
            nxt = end
        while nxt < end and not clean[nxt].isspace():
            nxt += 1
        start = nxt if nxt < end else end
    return out


def _one_space(text: str) -> str:
    """이어진 공백을 하나로. 공백이 수천만 개여도 그만큼의 글자 객체를 한꺼번에 만들지 않게, 공백이 아닌 글자 앞에서 나눠 한다."""
    out, at = [], 0
    while at < len(text):
        cut = _NO_SPACE.search(text, at + BLOCK)
        end = cut.start() if cut else len(text)
        out.append(_SPACES.sub(" ", text[at:end]))
        at = end
    return "".join(out)


_SPACES = re.compile(r"[ \t ]+")
_NO_SPACE = re.compile(r"[^ \t ]")


def table_lines(rows: list[list[str | None]], owe: Callable[[int], None] = lambda amount: None) -> list[str]:
    """표의 줄마다 한 줄. 빈 칸이 있는 표는 칸 사이에 |를 넣어, 글만 보고도 값이 어느 열인지 알게 한다: 탭은 chunks에서 이어진 공백
    하나가 되어 빈 칸이 사라진다. 빈 칸이 없는 표는 탭으로만 잇는다.

        항목 | 전월 | 금월
        교통비 | | 삼만원

    칸은 글, ""(빈 칸), None(왼쪽 칸과 합친 칸), " "(윗줄의 긴 글과 합친 칸)이다. 글이 없는 줄은 빼고, 줄 끝의 이어진 빈 칸은 하나만
    적는다. 가로로 합친 칸은 |를 넣는 표에서만, 짧은 것만 열마다 되풀이한다: 머리줄과 값은 짧고, 서식의 제목과 주소는 길다.

    칸의 수에 비례해 일한다: 한 줄에만 칸이 많은 표에서도 줄 수 × 열 수만큼 돌지 않는다. `owe`: 한 일을 적는 곳(Budget.owe)."""
    rows = [row for row in rows if any(map(_filled, row))]
    if any("" in row for row in rows):
        rows = _columns(rows, owe)              # 빈 칸이 없으면 합칠 열도 없다
    if not any("" in row for row in rows):
        return [tidy_pieces([piece for cell in row if _filled(cell) for piece in ("\t", cell)], owe) for row in _counted(rows, owe)]
    out = []
    for row in _counted(rows, owe):
        end = len(row)
        while row[end - 1] is not None and not _filled(row[end - 1]):
            end -= 1
        if end == len(row):                     # 끝까지 합친 칸은 한 번만
            while end > 1 and row[end - 1] is None:
                end -= 1
            row = row[:end]
        lines: list[str] = []
        line: list[str] = []                    # 지금 줄
        said, last = False, ""                  # 지금 줄에 글이 있는가, 왼쪽 칸
        for number, cell in enumerate(row[:end]):
            if cell is None and number and len(last) <= MAX_REPEATED_CELL:
                cell = last
            last = cell if _filled(cell) else ""
            if number:
                line.append("|")
            if last.startswith("\n"):           # 안쪽 표의 줄은 따로 둔다. 그 앞뒤에 |만 남으면 뺀다: 칸에 든 |는 글이므로 남긴다
                if said:
                    lines.append("".join(line))
                lines.append(last)
                line, said = [], False
            else:
                line.append(f" {last} " if last else " ")
                said = said or bool(last)
        if said:
            lines.append("".join(line) + ("|" if "" in row[end:] else ""))
        out.append(tidy_pieces([piece for line in lines for piece in ("\n", line)], owe))
    return out


def _counted(rows: list[list[str | None]], owe: Callable[[int], None]) -> Iterator[list[str | None]]:
    for row in rows:
        owe(1 + (len(row) >> 3))
        yield row


def _filled(cell: str | None) -> bool:
    return bool(cell) and not cell.isspace()


def _columns(rows: list[list[str | None]], owe: Callable[[int], None]) -> list[list[str | None]]:
    """나눌 까닭이 없는 이웃한 열을 하나로 합친다: 글이 없는 열, 다른 줄의 칸 너비 때문에만 갈라진 열. 어느 줄에서든 둘 다 글이 있거나,
    줄에 따라 글이 왼쪽에도 오른쪽에도 있으면 다른 열이다. 이렇게 해야 모양을 내려고 나눈 칸이 빈 칸으로 보이지 않는다."""
    width = max(map(len, rows), default=0)
    texts: list[set[int]] = [set() for _ in range(width)]         # 열 → 글이 있는 줄, 빈 칸이 있는 줄
    blanks: list[set[int]] = [set() for _ in range(width)]
    for number, row in enumerate(_counted(rows, owe)):
        for i, cell in enumerate(row):
            if cell:
                texts[i].add(number)
            elif cell == "":
                blanks[i].add(number)
    starts: list[int] = []
    text: set[int] = set()
    blank: set[int] = set()
    for i in range(width):
        if not starts or not text.isdisjoint(texts[i]) or not text.isdisjoint(blanks[i]) and not blank.isdisjoint(texts[i]):
            starts.append(i)
            text, blank = texts[i], blanks[i]
        else:
            text |= texts[i]
            blank -= texts[i]
            blank |= blanks[i] - text
    stops = [*starts[1:], width]
    out = []
    for row in _counted(rows, owe):
        parts = [row[start:stop] for start, stop in zip(starts[:bisect_left(starts, len(row))], stops)]
        out.append([next(filter(_filled, part), "" if "" in part and part[0] is not None else part[0]) for part in parts])
    return out


class Tidied(str):
    """앞뒤의 줄바꿈 말고는 이미 다듬은 줄들: 칸이나 글상자 안에 놓인 표의 글. 표시해 두지 않으면 바깥의 표와 글상자를 닫을 때마다 처음부터
    다시 훑어, 겹친 만큼 느려진다."""

    __slots__ = ()


def tidy_pieces(pieces: list[str], owe: Callable[[int], None] = lambda amount: None) -> str:
    """조각을 이어 다듬은 글. tidy_lines("".join(pieces))와 같고, 이미 다듬은 조각은 훑지 않고 그 자리에 둔다."""
    if Tidied not in map(type, pieces):
        return tidy_lines("".join(pieces), owe)
    out = []
    for done, some in groupby(pieces, lambda piece: type(piece) is Tidied):
        out += [piece.strip("\n") for piece in some] if done else [tidy_lines("".join(some), owe)]
    return "\n".join(filter(None, out))


_LOOSE = re.compile(r"(?:\A|\n)\s|\s(?:\n|\Z)")      # 앞뒤에 공백이 있는 줄, 빈 줄


def tidy_lines(text: str, owe: Callable[[int], None] = lambda amount: None) -> str:
    """줄마다 앞뒤 공백을 떼고 빈 줄은 뺀다. 아주 짧은 줄이 수천만 개여도 그만큼의 글자 객체를
    한꺼번에 만들지 않게 BLOCK글자쯤씩 나눠 하고, 이미 다듬은 글(안쪽 표의 줄)은 나누지 않는다."""
    text = text.strip()
    if "\n" not in text:
        return text
    out, at = [], 0
    while at < len(text):
        end = text.find("\n", at + BLOCK)
        end = len(text) if end < 0 else end
        owe(1 + (end - at >> 6))
        part = text[at:end]
        if _LOOSE.search(part):
            part = "\n".join(line for line in map(str.strip, part.split("\n")) if line)
        if part:
            out.append(part)
        at = end + 1
    return "\n".join(out)


def read_text(source: str | BinaryIO) -> str:
    """txt/md/html/docx의 본문."""
    ext = rules.extension(name_of(source))
    with opened(source) as file:
        if ext == "docx":
            return docx_text(file)[0]
        raw = file.read(MAX_TEXT_BYTES)
    text = _decode(raw, cut=len(raw) == MAX_TEXT_BYTES)
    if ext in ("html", "htm"):
        text = _html_text(text)
    return text


def _decode(raw: bytes, cut: bool = False) -> str:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw[: len(raw) // 2 * 2].decode("utf-16", errors="replace")
    # 앞부분만 읽었으면 끝에서 UTF-8 글자가 잘렸을 수 있다: 최대 3바이트까지 떼고 다시 해 본다
    for drop in range(4 if cut else 1):
        try:
            return raw[: len(raw) - drop].decode("utf-8")
        except UnicodeDecodeError:
            continue
    return raw.decode("cp949", errors="replace")  # 한국어 Windows의 옛 메모장 파일


class _HTMLText(HTMLParser):
    """본문 글자만 모은다. script·style·template·head 안은 건너뛴다. 앞에서부터 한 번 훑으므로 닫는 태그가 없는 큰 파일도
    선형 시간이다 (전에 쓰던 정규식 `<script>.*?</script>`는 닫는 태그가 없으면 이차 시간이 걸렸다).
    </head>는 생략할 수 있다(HTML 표준): 브라우저처럼 head에 올 수 없는 태그나 글자가 나오면 거기부터 본문이다."""

    SKIP = {"script", "style"}
    IN_HEAD = {"title", "noscript", "template", *SKIP}                   # head 안에서 내용을 갖는 것. 그 내용은 보이지 않는다
    HEAD = {"html", "head", "base", "link", "meta", *IN_HEAD}
    BREAK = {"p", "div", "li", "br", "tr", "h1", "h2", "h3", "h4", "h5", "h6"}
    DRAWING = {"svg", "math"}                                            # 이 안에서만 `<style/>`가 정말 닫힌 태그다

    def __init__(self, source: str):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.head = False
        self.hidden: str | None = None         # 내용을 버리는 태그 안
        # 열린 template마다 (그 앞까지의 parts 수, hidden): 닫힐 때 여기로 되돌린다. 닫지 않은 것이 나머지 본문을 모두 가리지는 않는다
        self.templates: list[tuple[int, str | None]] = []
        self.drawing = 0
        last = {m[1].lower(): m.start() for m in _CLOSE.finditer(source)}
        # 태그마다 마지막으로 닫는 자리 (getpos와 같은 줄 번호와 칸)
        self.closes = {tag: (source.count("\n", 0, at) + 1, at - source.rfind("\n", 0, at) - 1) for tag, at in last.items()}
        self.feed(source)
        self.close()
        if self.head:                          # 본문이 없다
            self._end_head()

    def handle_startendtag(self, tag, attrs):
        """`<script/>`는 브라우저에서 닫힌 태그가 아니라 여는 태그다: 닫는 태그까지가 코드다. 뒤에 닫는 태그가 없으면 닫힌 것으로 본다
        (브라우저와 달리 나머지 본문을 모두 버리지 않는다)."""
        if tag in self.IN_HEAD and not self.drawing and self.getpos() < self.closes.get(tag, (0, 0)):
            self.handle_starttag(tag, attrs)
            if tag in self.SKIP:
                self.set_cdata_mode(tag)
        else:
            super().handle_startendtag(tag, attrs)

    def handle_starttag(self, tag, attrs):
        if self.head and not self._in_template() and (tag == "body" or tag not in self.HEAD and not self.hidden):
            self._end_head()
        self.drawing += tag in self.DRAWING
        if tag == "head":
            self.head = True
        elif tag == "template":
            # shadowrootmode가 있으면 그 자리에 보이는 내용이다
            self.templates.append((sys.maxsize if "shadowrootmode" in dict(attrs) else len(self.parts), self.hidden))
        elif tag in (self.IN_HEAD if self.head else self.SKIP):
            self.hidden = self.hidden or tag
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.DRAWING:
            self.drawing = max(0, self.drawing - 1)
        if tag == self.hidden:
            self.hidden = None
        elif tag == "template":
            if self.templates:
                start, self.hidden = self.templates.pop()
                del self.parts[start:]
        elif tag == "head" and not self._in_template():
            self._end_head()
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.hidden:
            return
        if self.head and data.strip() and not self.templates:
            self.head = False
        if not self.head or self.templates:
            self.parts.append(data)

    def _in_template(self) -> bool:
        """뒤에서 닫히는 template 안인가."""
        return bool(self.templates) and self.getpos() < self.closes.get("template", (0, 0))

    def _end_head(self) -> None:
        self.head, self.hidden = False, None
        if self.templates:             # head 안에서 닫지 않은 것
            del self.parts[self.templates[0][0]:]
            self.templates.clear()


_CLOSE = re.compile(r"</(script|style|title|noscript|template)\b", re.IGNORECASE)


def _html_text(source: str) -> str:
    return " ".join(_HTMLText(source).parts)


def _check_docx_size(file: BinaryIO) -> bool:
    """머리에 적힌 크기를 믿어도 된다: zipfile은 거기 적힌 만큼만 풀고, 실제가 더 길면 CRC 오류를 낸다. 같은 이름의 항목이 둘이면 True."""
    with zipfile.ZipFile(file) as archive:
        parts = archive.infolist()
    total = sum(part.file_size for part in parts)
    # 그림·글꼴·첨부 폴더가 아니면 XML로 해석된다고 본다
    xml = sum(part.file_size for part in parts if part.filename.lower().endswith((".xml", ".rels"))
              or not re.search(r"/(media|fonts|embeddings)/", part.filename))
    for size, limit, what in ((total, MAX_DOCX_BYTES, "docx"), (xml, MAX_DOCX_XML_BYTES, "docx text")):
        if size > limit:
            raise ExtractError(f"{what} is too big when unpacked ({size >> 20} MB, limit {limit >> 20} MB)")
    return doubled(parts)


def docx_text(file: BinaryIO, cancelled: Callable[[], bool] = lambda: False) -> tuple[str, str | None]:
    """DOCX의 (글, 다 읽지 못한 까닭)."""
    import docx  # python-docx

    try:
        twice = _check_docx_size(file)
        document = docx.Document(file)
    except ExtractError:
        raise
    except Exception as error:  # 암호가 걸렸거나 깨진 파일
        raise ExtractError(f"unreadable docx: {error}") from None
    from . import docx_text as word, hangul

    text, note = word.read(document, cancelled)
    return text, note or (hangul.DAMAGED if twice else None)


# PDF

# PDFium은 여러 스레드가 함께 부를 수 없다(문서가 달라도). 색인과 미리보기가 함께 쓰므로 부르는 동안 잡는다. 긴 PDF를 색인하는
# 동안에도 미리보기가 오래 기다리지 않게 쪽마다 놓는다.
PDFIUM = threading.RLock()


@dataclass
class Page:
    number: int              # 1부터
    text: str
    image_path: str | None   # 글자가 적어 렌더링했을 때
    parts: tuple[list[str], list[str], list[str]] = ((), (), ())     # 맨 위, 가운데, 맨 아래의 줄 (_parts)
    # 렌더링한 쪽만:
    pictured: bool = False   # 그림이 쪽의 절반을 넘는다: 글자가 있어도 그림 속 글자를 함께 읽는다
    own: str = ""            # 글로도 찾을 글 (_own_text)


def pdf_pages(source: str | BinaryIO, render_to: Path, start: int = 0, stop: int = MAX_PAGES,
              cancelled: Callable[[], bool] = lambda: False) -> tuple[list[Page], int, str | None]:
    """페이지 `start`..`stop`(0부터, stop 미포함)의 (페이지들, 전체 페이지 수, 문서 제목). 긴 PDF는 나눠 읽는다. 어떻게 나누어도
    같은 결과가 되게, 머리글을 가릴 때는 앞뒤의 쪽도 본다. `cancelled`가 참이면 다음 쪽 앞에서 Stopped."""
    with _open_pdf(source) as pdf:
        with PDFIUM:
            total = len(pdf)
            title = (pdf.get_metadata_dict().get("Title") or "").strip() or None
        stop = min(total, stop, MAX_PAGES)
        pages = []
        for index in range(start, stop):
            if cancelled():
                raise Stopped
            with PDFIUM, _page(pdf, index) as page:
                pages.append(_read_page(page, index, render_to))
        short = [page for page in pages if page.image_path is not None and page.text]
        if short:
            parts = {page.number: page.parts for page in pages}
            for index in (*range(max(0, start - NEARBY), start), *range(stop, min(total, stop + NEARBY))):
                parts[index + 1] = _parts_at(pdf, index)
            for page in short:
                page.own = _own_text(page, parts)
        return pages, total, title


@contextmanager
def _open_pdf(source: str | BinaryIO) -> Iterator:
    import pypdfium2 as pdfium

    try:
        with PDFIUM:
            pdf = pdfium.PdfDocument(source)
    except pdfium.PdfiumError as error:
        raise ExtractError(f"unreadable pdf: {error}") from None
    try:
        yield pdf
    except pdfium.PdfiumError as error:
        # 문서는 열렸지만 페이지가 깨진 경우: 이 파일만 실패로 두고 나머지 파일은 계속 (sync 전체를 멈추지 않게)
        raise ExtractError(f"unreadable pdf page: {error}") from None
    finally:
        with PDFIUM:
            pdf.close()


@contextmanager
def _page(pdf, index: int) -> Iterator:
    page = pdf[index]
    try:
        yield page
    finally:
        page.close()


def _read_page(page, index: int, render_to: Path) -> Page:
    with _letters(page) as letters:
        found = Page(index + 1, letters.get_text_bounded().replace("\r\n", "\n").strip(), None, _parts(page, letters))
    if len(found.text) < MIN_PAGE_TEXT:
        width, height = page.get_size()
        bitmap = page.render(scale=RENDER_PIXELS / max(width, height))
        render_to.mkdir(parents=True, exist_ok=True)
        found.image_path = str(render_to / f"page-{index + 1}.png")
        bitmap.to_pil().convert("RGB").save(found.image_path)
        bitmap.close()
        found.pictured = _pictured(page)
    return found


@contextmanager
def _letters(page) -> Iterator:
    textpage = page.get_textpage()
    try:
        yield textpage
    finally:
        textpage.close()


def _parts(page, letters) -> tuple[list[str], list[str], list[str]]:
    """쪽의 맨 위 EDGE 안, 가운데, 맨 아래 EDGE 안의 줄들. 쪽을 돌려서 보이는 PDF는 보이는 대로의 위아래다."""
    left, bottom, right, top = page.get_bbox()
    turned = page.get_rotation() % 180 != 0
    low, high = (left, right) if turned else (bottom, top)
    edge = EDGE * (high - low)
    lines = [(box[0], box[2]) if turned else (box[1], box[3]) for box in map(letters.get_rect, range(letters.count_rects()))]

    def between(at: float) -> float:
        """`at`에서 가장 가까운, 줄을 자르지 않는 자리. 걸친 줄은 가운데가 있는 쪽의 것이다."""
        across = [line for line in lines if line[0] < at < line[1] and line[1] - line[0] < edge]
        start, end = min((line[0] for line in across), default=at), max((line[1] for line in across), default=at)
        return start if at < (start + end) / 2 else end

    places = low, between(low + edge), between(high - edge), high
    found = []
    for start, end in zip(places, places[1:]):
        text = letters.get_text_bounded(*((start, bottom, end, top) if turned else (left, start, right, end)))
        found.append([" ".join(line.split()) for line in text.splitlines() if line.strip()])
    return tuple(found if page.get_rotation() in (90, 180) else found[::-1])


def _parts_at(pdf, index: int) -> tuple[list[str], list[str], list[str]]:
    """앞뒤 쪽의 _parts. 그 쪽이 깨졌어도 읽는 쪽은 그대로 읽는다."""
    import pypdfium2 as pdfium

    try:
        with PDFIUM, _page(pdf, index) as page, _letters(page) as letters:
            return _parts(page, letters)
    except pdfium.PdfiumError:
        return [], [], []


def _own_text(page: Page, parts: dict[int, tuple[list[str], list[str], list[str]]]) -> str:
    """글자가 적어 그림으로 읽는 쪽에서 뜻으로도 찾을 글. 머리글과 바닥글을 빼고도 단어가 SHORT_PAGE_WORDS개는 있어야 한다: 쪽 번호나
    머리글만인 쪽의 벡터는 아무 질문에나 걸린다."""
    near = [number for number in range(page.number - NEARBY, page.number + NEARBY + 1) if number in parts]

    def repeated(line: str, place: int) -> bool:
        return sum(any(_same_line(line, other, number - page.number) for other in parts[number][place]) for number in near) >= REPEATED

    text = "\n".join(line for place in range(3) for line in page.parts[place] if place == 1 or not repeated(line, place))
    return text if sum(any(ch.isalpha() for ch in word) for word in search_text.words(text)) >= SHORT_PAGE_WORDS else ""


def _same_line(line: str, other: str, ahead: int) -> bool:
    """`ahead`쪽 뒤의 줄과 같은가. 숫자는 쪽 번호처럼 그만큼 커진 것만 달라도 된다: 금액이나 수량이 다른 줄은 다른 줄이다."""
    return line == other or _DIGITS.split(line) == _DIGITS.split(other) and all(
        a == b or len(a) < 7 and len(b) < 7 and int(b) - int(a) == ahead
        for a, b in zip(_DIGITS.findall(line), _DIGITS.findall(other)))


def _pictured(page) -> bool:
    """그림이 쪽의 절반을 넘는가. 스캔은 조각으로 나뉘기도 해서 넓이를 더한다."""
    import pypdfium2 as pdfium

    left, bottom, right, top = page.get_bbox()
    covered = 0.0
    try:
        for part in page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]):
            size = 1.0
            while part is not None:         # 묶음(Form XObject) 안의 그림은 묶음의 크기까지 곱한다
                shape = part.get_matrix()
                size *= abs(shape.a * shape.d - shape.b * shape.c)
                part = part.container
            covered += size
    except pdfium.PdfiumError:
        return False                        # 그림의 자리를 읽지 못해도 쪽은 읽는다
    return covered > (right - left) * (top - bottom) / 2


# 이미지


@dataclass
class ImageInfo:
    width: int
    height: int
    taken: str | None


def _shot_at(image: Image.Image) -> str | None:
    """촬영한 때: 원본을 찍은 때, 없으면 디지털로 만든 때. 고친 때(0x0132)는 촬영한 때가 아니다."""
    camera = image.getexif().get_ifd(0x8769)
    return next((text for tag in (0x9003, 0x9004)
                 if when_what.taken_at(text := str(camera.get(tag) or "").strip("\0 ")) is not None), None)


_formats = threading.Lock()


def _know_formats() -> None:
    """Pillow는 형식마다 읽는 코드를 처음 쓸 때 불러온다. 그 사이 다른 스레드가 그림을 열면 아직 반만 등록된 것을 보고 멀쩡한 그림을 모르는 형식이라
    한다. 사진은 여러 스레드가 함께 열므로 먼저 모두 불러 둔다(한 번, 0.05초)."""
    with _formats:
        Image.init()


def shot_at(source: str | BinaryIO) -> str | None:
    """촬영한 때만. 그림은 풀지 않는다(PNG만은 EXIF가 그림 뒤에 있을 수 있어, 앞에 없으면 Pillow가 풀며 찾는다)."""
    _know_formats()
    with opened(source) as file, Image.open(file) as image:
        return _shot_at(image)


def image_info(source: str | BinaryIO) -> ImageInfo:
    """보이는 방향(EXIF 회전 적용) 크기와 촬영 시각. 너무 작은 그림(아이콘)은 ExtractError."""
    return decoded(source)[0]


def _webp_pixels(file: BinaryIO) -> int | None:
    """WebP의 픽셀 수. Pillow는 이 형식만은 여는 순간 화면을 잡으므로(픽셀마다 8바이트) 열기 전에 머리에서 읽는다. WebP가 아니면 None."""
    head = file.read(30)
    file.seek(0)
    if len(head) < 30 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
        return None
    number = lambda start, size: int.from_bytes(head[start:start + size], "little")  # noqa: E731
    if head[12:16] == b"VP8X":
        return (number(24, 3) + 1) * (number(27, 3) + 1)
    if head[12:16] == b"VP8L":
        return ((number(21, 4) & 0x3FFF) + 1) * ((number(21, 4) >> 14 & 0x3FFF) + 1)
    return (number(26, 2) & 0x3FFF) * (number(28, 2) & 0x3FFF)


def _copies(image: Image.Image, least: float = 1) -> float:
    """연 그림을 풀어 세우고 RGB로 바꾸는 동안 가장 많이 쓰는 메모리가, 픽셀마다 4바이트인 RGB 그림 몇 장만큼인가. 형식마다 잰 값이다
    (docs/architecture.md 2.4.18)."""
    if image.format == "AVIF":
        return 2.8
    if image.format == "HEIF":                       # 방향은 푸는 쪽이 세워서 준다. 휴대폰 사진은 색을 줄여 담는다(4:2:0)
        return 2.4 if image.info.get("chroma") == 444 else 2.1 if image.mode != "RGB" or least > 1 else 1.9
    own = {"1": 1, "L": 1, "P": 1, "I;16": 2, "I;16L": 2, "I;16B": 2}.get(image.mode, 4) / 4
    # PNG의 EXIF는 그림 뒤에 올 수도 있다. 앞에 없을 때 물으면 Pillow가 그림을 풀어 버리므로 묻지 않고 돌릴 그림으로 센다
    unknown = image.format == "PNG" and not {"exif", "Raw profile type exif"} & image.info.keys()
    turned = unknown or image.getexif().get(ExifTags.Base.Orientation, 1) != 1
    return max(own * (2 if turned else 1), own + (image.mode != "RGB"),
               2.5 if image.info.get("progressive") else 0)          # 프로그레시브 JPEG는 다 읽을 때까지 계수를 들고 있다


def decoded(source: str | BinaryIO, before: Callable[[int], None] = lambda pixels: None, least: float = 1) -> tuple[ImageInfo, Image.Image]:
    """image_info와 함께, 푼 그림을 보이는 방향으로 세워 준다. 큰 사진은 푸는 것이 오래 걸려 한 번만 한다.
    `before(픽셀 수)`: 머리만 읽고 아직 풀지 않았을 때 불린다. 푸는 동안 쓸 메모리를 4바이트짜리 픽셀로 센 것이다(돌리거나 바꾸는 사본까지).
    `least`: 부른 쪽이 푼 그림으로 하는 일까지 쳐서 적어도 몇 장만큼인가."""
    _know_formats()
    try:
        with opened(source) as file:
            webp = _webp_pixels(file)
            if webp is not None:
                before(webp * 4)
            with Image.open(file) as image:
                if webp is None:
                    before(round(image.width * image.height * max(least, _copies(image, least))))
                taken = _shot_at(image)
                image.load()
                # 돌릴 것이 없으면 exif_transpose는 사본을 준다: 큰 사진의 메모리를 두 배로 쓴다
                upright = ImageOps.exif_transpose(image) if image.getexif().get(ExifTags.Base.Orientation, 1) != 1 else image
                width, height = upright.size
    except Stopped:
        raise
    except Exception as error:
        raise ExtractError(f"unreadable image: {error}") from None
    if max(width, height) < rules.MIN_IMAGE_SIDE:
        raise ExtractError(f"small image {width}x{height}")
    return ImageInfo(width, height, taken), upright
