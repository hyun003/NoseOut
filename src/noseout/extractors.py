"""파일에서 색인할 내용을 꺼낸다: 문서 텍스트 청크, PDF 페이지(텍스트 또는 렌더링한 그림), 이미지 정보.
원본 Extractors.swift, PDF+Portable.swift, Images+Portable.swift의 동작을 따른다. 파일은 읽기만 한다.
아래 함수의 `source`는 경로이거나 이미 연 파일이다. 색인은 열어서 확인한 파일을 준다(original.py)."""

from __future__ import annotations

import os
import re
import threading
import zipfile
from bisect import bisect_left
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import BinaryIO, Callable, Iterable, Iterator

from PIL import Image, ImageOps

from . import rules, search_text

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
SHORT_PAGE_WORDS = 5      # 그런 쪽도 단어가 이만큼 있으면 글 벡터를 함께 만든다
REPEATED_LINE = 3         # 이만큼의 쪽에 되풀이되는 줄은 머리글·바닥글로 보고 그때 세지 않는다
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
# docx 표의 크기 제한. 열은 Word의 한도인 63개, 표에서 읽는 글은 MAX_TEXT_BYTES와 같은 수까지다(색인하는 양인 900만 자를 덮는다).
MAX_TABLE_COLUMNS = 63
MAX_TABLE_CHARS = 32 * 1024 * 1024
BLOCK = 1 << 16           # 긴 글은 이만큼씩 나눠 다룬다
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
        return [tidy_lines("\t".join(filter(_filled, row)), owe) for row in _counted(rows, owe)]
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
        out.append(tidy_lines("\n".join(lines), owe))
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
            return _docx_text(file)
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
    """본문 글자만 모은다. script·style·head 안은 건너뛴다. 앞에서부터 한 번 훑으므로 닫는 태그가 없는 큰 파일도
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
        self.nested = 0                        # 버리는 template 안에 겹친 template
        self.drawing = 0
        last = {m[1].lower(): m.start() for m in _CLOSE.finditer(source)}
        # 태그마다 마지막으로 닫는 자리 (getpos와 같은 줄 번호와 칸)
        self.closes = {tag: (source.count("\n", 0, at) + 1, at - source.rfind("\n", 0, at) - 1) for tag, at in last.items()}
        self.feed(source)
        self.close()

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
        if self.head and (tag == "body" or tag not in self.HEAD and not self.hidden):
            self._end_head()
        self.drawing += tag in self.DRAWING
        if tag == "head":
            self.head = True
        elif self.hidden == tag == "template":
            self.nested += 1
        elif tag in (self.IN_HEAD if self.head else self.SKIP):
            self.hidden = self.hidden or tag
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.DRAWING:
            self.drawing = max(0, self.drawing - 1)
        if tag == self.hidden:
            if self.nested:
                self.nested -= 1
            else:
                self.hidden = None
        elif tag == "head":
            self._end_head()
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.hidden:
            return
        if self.head and data.strip():
            self.head = False
        if not self.head:
            self.parts.append(data)

    def _end_head(self) -> None:
        self.head, self.hidden, self.nested = False, None, 0


_CLOSE = re.compile(r"</(script|style|title|noscript|template)\b", re.IGNORECASE)


def _html_text(source: str) -> str:
    return " ".join(_HTMLText(source).parts)


def _check_docx_size(file: BinaryIO) -> None:
    """머리에 적힌 크기를 믿어도 된다: zipfile은 거기 적힌 만큼만 풀고, 실제가 더 길면 CRC 오류를 낸다."""
    with zipfile.ZipFile(file) as archive:
        parts = archive.infolist()
    total = sum(part.file_size for part in parts)
    # 그림·글꼴·첨부 폴더가 아니면 XML로 해석된다고 본다
    xml = sum(part.file_size for part in parts if part.filename.lower().endswith((".xml", ".rels"))
              or not re.search(r"/(media|fonts|embeddings)/", part.filename))
    for size, limit, what in ((total, MAX_DOCX_BYTES, "docx"), (xml, MAX_DOCX_XML_BYTES, "docx text")):
        if size > limit:
            raise ExtractError(f"{what} is too big when unpacked ({size >> 20} MB, limit {limit >> 20} MB)")


def _docx_text(file: BinaryIO) -> str:
    import docx  # python-docx

    try:
        _check_docx_size(file)
        document = docx.Document(file)
    except ExtractError:
        raise
    except Exception as error:  # 암호가 걸렸거나 깨진 파일
        raise ExtractError(f"unreadable docx: {error}") from None
    parts = [p.text for p in document.paragraphs]
    left = MAX_TABLE_CHARS
    for table in document.tables:
        for line in _table_lines(table, lambda: left):
            parts.append(line)
            left -= len(line) + 1
            if left <= 0:
                return "\n".join(parts)
    return "\n".join(parts)


def _table_lines(table, left: Callable[[], int]) -> Iterator[str]:
    """표의 줄마다 칸의 글을 탭으로 잇는다. 줄 하나는 `left()`글자까지만 만든다(넘는 글은 만들지 않는다). 크기 제한 안에서는 python-docx의 `"\\t".join(cell.text for cell in row.cells)`과 같다: 가로로 합친
    칸은 열 수만큼, 세로로 합친 칸은 줄마다 되풀이한다."""
    from docx.table import _Cell

    above: dict[int, tuple[str, int]] = {}        # 윗줄에서 칸이 시작하는 열 → (글, 합친 열 수)
    for row in table._tbl.tr_lst:
        room = left()
        now: dict[int, tuple[str, int]] = {}
        cells, size, column = [], 0, row.grid_before
        for tc in row.tc_lst:
            if tc.vMerge == "continue":
                if column not in above:
                    raise ValueError(f"no `tc` element at grid_offset={column}")
                text, span = above[column]
            else:
                text, span = _Cell(tc, table).text, min(tc.grid_span, MAX_TABLE_COLUMNS)
            now.setdefault(column, (text, span))
            column += tc.grid_span
            for _ in range(span):
                if size >= room:
                    break
                cells.append(text[:room - size])
                size += len(cells[-1]) + 1
        above = now
        yield "\t".join(cells)[:room]


# PDF

# PDFium은 여러 스레드가 함께 부를 수 없다(문서가 달라도). 색인과 미리보기가 함께 쓰므로 부르는 동안 잡는다. 긴 PDF를 색인하는
# 동안에도 미리보기가 오래 기다리지 않게 쪽마다 놓는다.
PDFIUM = threading.RLock()


@dataclass
class Page:
    number: int              # 1부터
    text: str
    image_path: str | None   # 글자가 적어 렌더링했을 때


def pdf_pages(source: str | BinaryIO, render_to: Path, start: int = 0, stop: int = MAX_PAGES,
              cancelled: Callable[[], bool] = lambda: False) -> tuple[list[Page], int, str | None]:
    """페이지 `start`..`stop`(0부터, stop 미포함)의 (페이지들, 전체 페이지 수, 문서 제목). 긴 PDF는 나눠 읽는다.
    `cancelled`가 참이면 다음 쪽 앞에서 Stopped."""
    with _open_pdf(source) as pdf:
        with PDFIUM:
            total = len(pdf)
            title = (pdf.get_metadata_dict().get("Title") or "").strip() or None
        return list(_each_page(pdf, range(start, min(total, stop, MAX_PAGES)), cancelled,
                               lambda page, index: _read_page(page, index, render_to))), total, title


def pdf_repeated_lines(source: str | BinaryIO, cancelled: Callable[[], bool] = lambda: False) -> set[str]:
    """PDF 전체에서 되풀이되는 줄(repeated_lines). 글자만 읽고 그리지 않는다."""
    with _open_pdf(source) as pdf:
        with PDFIUM:
            total = len(pdf)
        return repeated_lines(_each_page(pdf, range(min(total, MAX_PAGES)), cancelled, lambda page, _: _page_text(page)))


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


def _each_page(pdf, numbers: range, cancelled: Callable[[], bool], read: Callable) -> Iterator:
    for index in numbers:
        if cancelled():
            raise Stopped
        with PDFIUM:
            page = pdf[index]
            try:
                found = read(page, index)
            finally:
                page.close()
        yield found


def _lines(text: str) -> list[str]:
    return [" ".join(line.split()) for line in text.splitlines()]


def repeated_lines(texts: Iterable[str]) -> set[str]:
    """PDF의 쪽마다의 글에서 머리글·바닥글로 볼 줄: REPEATED_LINE쪽 이상에 나온다. 숫자는 달라도 같은 줄로 보고 0으로 적는다.
    문서 전체를 보아야 한다: 나눠 읽는 묶음만 보면 마지막 몇 쪽의 머리글은 되풀이되지 않는 것처럼 보인다."""
    seen = Counter(key for text in texts for key in {_DIGITS.sub("0", line) for line in _lines(text)})
    return {line for line, count in seen.items() if count >= REPEATED_LINE}


def own_words(pages: list[Page], repeated: set[str]) -> dict[int, str]:
    """그림으로 읽는 쪽(MIN_PAGE_TEXT보다 글자가 적은 쪽) 가운데 뜻으로도 찾을 글이 있는 것: 쪽 번호 → 글. 머리글·바닥글(`repeated`)을
    빼고도 단어가 SHORT_PAGE_WORDS개는 있어야 한다: 쪽 번호나 머리글만인 쪽의 벡터는 아무 질문에나 걸린다."""
    out = {}
    for page in pages:
        if page.image_path is not None:
            text = "\n".join(line for line in _lines(page.text) if line and _DIGITS.sub("0", line) not in repeated)
            if sum(any(ch.isalpha() for ch in word) for word in search_text.words(text)) >= SHORT_PAGE_WORDS:
                out[page.number] = text
    return out


def _page_text(page) -> str:
    textpage = page.get_textpage()
    try:
        return textpage.get_text_bounded().replace("\r\n", "\n").strip()
    finally:
        textpage.close()


def _read_page(page, index: int, render_to: Path) -> Page:
    text = _page_text(page)
    image_path = None
    if len(text) < MIN_PAGE_TEXT:
        width, height = page.get_size()
        bitmap = page.render(scale=RENDER_PIXELS / max(width, height))
        render_to.mkdir(parents=True, exist_ok=True)
        image_path = str(render_to / f"page-{index + 1}.png")
        bitmap.to_pil().convert("RGB").save(image_path)
        bitmap.close()
    return Page(index + 1, text, image_path)


# 이미지


@dataclass
class ImageInfo:
    width: int
    height: int
    taken: str | None


def image_info(source: str | BinaryIO) -> ImageInfo:
    """보이는 방향(EXIF 회전 적용) 크기와 촬영 시각. 너무 작은 그림(아이콘)은 ExtractError."""
    try:
        with opened(source) as file, Image.open(file) as image:
            exif = image.getexif()
            taken = exif.get_ifd(0x8769).get(0x9003) or exif.get(0x0132)
            oriented = ImageOps.exif_transpose(image)
            width, height = oriented.size
    except Exception as error:
        raise ExtractError(f"unreadable image: {error}") from None
    if max(width, height) < rules.MIN_IMAGE_SIDE:
        raise ExtractError(f"small image {width}x{height}")
    return ImageInfo(width, height, str(taken) if taken else None)
