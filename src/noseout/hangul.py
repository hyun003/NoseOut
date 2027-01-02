"""한글 문서(HWP 5.0, HWPX)에서 글을 읽는 순서대로 꺼낸다. 표준 라이브러리만 쓰고, 한글 프로그램이 없어도 된다.

본 제품은 한글과컴퓨터의 ᄒᆞᆫ글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.

  HWP 5.0 ─► _Storage(복합 파일) ─► _HwpSection(레코드) ─┐
  HWPX ────► zipfile ──────────────► _HwpxSection(XML) ──┴─► _Page(표, 글상자, 각주를 제자리에 놓는다) ─► 글

인터넷에서 받은 파일을 여는 코드다. 재귀를 쓰지 않고, 읽는 일 전체가 예산 하나(extractors.Budget)를 함께 쓴다. 되풀이하는 자리는 모두
예산을 쓰면서 한도와 중지를 보고, 글은 되풀이해 복사하지 않고 위치만 들고 다닌다. 푸는 크기, 글의 양, 겹친 깊이에도 한도가 있다. 한도에
걸리거나 파일이 중간에 깨졌으면 읽은 데까지 돌려주고 그 까닭을 함께 준다. 문서가 가리키는 바깥의 것은 열지 않는다.
암호가 걸린 문서와 배포용 문서는 풀지 않는다."""

from __future__ import annotations

import errno
import logging
import os
import re
import struct
import zipfile
import zlib
from array import array
from bisect import bisect_left, bisect_right
from itertools import groupby
from typing import BinaryIO, Callable
from xml.parsers import expat

from .extractors import (BLOCK, MAX_DOCX_XML_BYTES, MAX_TABLE_CHARS, Budget, ExtractError, Full, LeftOut, Metered, Stopped, Tidied, doubled, opened,
                         read_xml, table_lines, tidy_lines, tidy_pieces)

log = logging.getLogger(__name__)

NOTICE = "본 제품은 한글과컴퓨터의 ᄒᆞᆫ글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다."

MAX_BODY_BYTES = MAX_DOCX_XML_BYTES     # 압축을 푼 본문(HWP의 레코드, HWPX의 XML)
MAX_CHARS = MAX_TABLE_CHARS             # 꺼내는 글
# 읽는 일의 양(Budget). 레코드, 컨트롤 글자, XML 태그 하나가 1이고, 글은 64자, 읽은 섹터는 4개가 1이다. 그래서 어느 쪽으로 다 쓰든 걸리는
# 시간과 쥐는 메모리가 비슷하다. 글 백만 자에 백만쯤 쓰고, 한도까지 채운 보통 모양의 문서(글 2천 7백만 자, 칸 90만 개)가 430만과 565만을 쓴다
MAX_WORK = 6_000_000
FAR = 20                                # 떨어진 섹터로 옮겨 가는 일은 섹터 이만큼과 같다: 파일의 버퍼(128KB)를 새로 채운다
ERASED = 4                              # 변경 추적에서 지운 자리 하나를 들고 있는 일
MAX_FORM = 1 << 20                      # 단추나 입력 칸 하나의 속성
SECTION = 50                            # 구역 하나를 여는 일. 빈 구역만 수만 개여도 센다
MAX_DEPTH = 32                          # 표와 글상자가 겹친 깊이
MAX_XML_DEPTH = 1000
MAX_GRID = 1 << 18                      # 표 하나의 줄 × 열. 넘으면 빈 칸을 적지 않고 그렇다고 알린다
SPARE = 1 << 18                         # 예산을 다 쓴 뒤에도 마지막 표의 항목 이름은 줄마다 되풀이한다. 그 일의 한도
LABEL = 60                              # 이보다 짧은 칸은 항목 이름으로 본다: 한 줄로 쓰고, 세로로 합쳤으면 줄마다 되풀이한다

LOCKED = "암호가 걸린 한글 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
SECURED = "보안(DRM) 설정이 된 한글 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
DISTRIBUTED = "복사와 편집을 막은 배포용 한글 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
OLD = "한글 3.0 이전 형식의 오래된 문서라 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
UNKNOWN = "한글 문서(HWP 5.0, HWPX)가 아니거나 앞부분이 손상돼 내용을 읽지 못했습니다."
PREVIEW = {LOCKED: "암호가 걸린 문서라 문서에 함께 저장된 미리보기 글(앞부분)만 읽었습니다.",
           SECURED: "보안(DRM) 설정이 된 문서라 문서에 함께 저장된 미리보기 글(앞부분)만 읽었습니다.",
           DISTRIBUTED: "복사와 편집을 막은 배포용 문서라 문서에 함께 저장된 미리보기 글(앞부분)만 읽었습니다."}
CUT = "문서가 너무 커서 앞부분만 읽었습니다."
DEEP = "표나 글상자가 너무 여러 겹이라 가장 안쪽은 읽지 않았습니다."
WIDE = "표가 너무 커서 빈 칸을 표시하지 못했습니다. 값이 어느 열의 것인지는 원본에서 확인하세요."
DAMAGED = "문서가 손상돼 읽을 수 있는 부분만 읽었습니다."
BROKEN = "손상된 한글 문서라 읽지 못했습니다."
TOO_BIG = "문서가 너무 크거나 복잡해 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
NO_MEMORY = "메모리가 모자라 이 한글 문서의 내용을 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."
UNEXPECTED = "한글 문서에 예상하지 못한 내용이 있어 읽지 못했습니다. 파일 이름으로만 찾을 수 있습니다."


def read(source: str | BinaryIO, cancelled: Callable[[], bool] = lambda: False) -> tuple[str, str | None]:
    """(글, 다 읽지 못했으면 그 까닭). 읽을 수 없는 종류면 LeftOut. 확장자가 아니라 머리로 형식을 가린다: 확장자만 .hwp인 HWPX가 있다."""
    try:
        with opened(source) as file:
            head = file.read(32)
            if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
                return _hwp(file, cancelled)
            if head.startswith(b"PK"):
                return _hwpx(file, cancelled)
    except (struct.error, zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError, EOFError, UnicodeDecodeError,
            zlib.error) as error:
        raise ExtractError(f"{BROKEN} ({type(error).__name__})") from None
    except OSError as error:
        if error.errno != errno.EINVAL:         # 잠긴 파일이나 빠진 드라이브는 색인기가 나중에 다시 읽는다
            raise
        raise ExtractError(f"{BROKEN} (OSError)") from None      # 파일이 말하는 자리가 음수다
    except (ExtractError, Stopped):
        raise
    except Full:
        raise ExtractError(TOO_BIG) from None
    except MemoryError:
        raise ExtractError(NO_MEMORY) from None
    except Exception as error:  # noqa: BLE001 - 까닭은 미리보기에 그대로 보인다: 파이썬의 오류 문구를 내보내지 않는다
        log.exception("unexpected error in a hangul document")
        raise ExtractError(f"{UNEXPECTED} ({type(error).__name__})") from None
    if head.startswith(b"HWP Document File V"):
        raise LeftOut(OLD)
    raise ExtractError(UNKNOWN)


# 글 짜기


class _Frame:
    """문단들이 담기는 곳 하나: 본문, 표의 칸, 글상자, 캡션, 각주, 머리말. object는 표나 그림 자체이고 그 안에 칸과 글상자가 온다."""

    __slots__ = ("kind", "lines", "text", "number", "wrote", "after", "inline", "cells", "at", "tabled", "rough", "top", "bottom")

    def __init__(self, kind: str, inline: bool = True):
        self.kind = kind
        self.lines: list[str] = []
        self.text: list[str] | None = None        # 지금 문단의 글
        self.number = 0                           # 지금 문단의 번호
        self.wrote = False                        # 지금 문단에 글자가 있는가
        self.after: list[str] = []                # 지금 문단 뒤에 놓을 것
        self.inline = inline                      # 글자처럼 취급하는 개체
        self.cells: list[tuple[int, int, int, int, str]] = []     # 표의 칸: 줄, 열, 합친 줄 수, 합친 열 수, 글
        self.at = (0, 0, 1, 1)                    # 칸의 줄, 열, 합친 줄 수, 합친 열 수
        self.tabled = False                       # 안에 여러 줄인 표가 들었다
        self.rough = False                        # lines에 아직 다듬지 않은 글이 있다: 문단 밖에 적힌 것
        self.top = True                           # 캡션이 위에 있는가
        self.bottom: list[str] = []


class _Page:
    """읽는 순서대로 받은 글을 짠다.
    - 글자처럼 취급하는 표와 그림은 그 자리에, 떠 있는 것은 문단 앞(앞에 글자가 없을 때)이나 뒤에 놓는다. 문장을 가르지 않는다.
    - 각주는 그 문단(표 안이면 표) 바로 뒤, 머리말은 그 문단 앞, 꼬리말과 미주는 구역 끝에 놓는다. 구역마다 되풀이되는 머리말과
      꼬리말은 한 번만 넣는다.
    - 표는 줄마다 한 줄이다(extractors.table_lines). 칸 안에 든 여러 줄짜리 표는 그 줄들을 따로 둔다."""

    def __init__(self, budget: Budget | None = None):
        self.budget = budget or Budget(MAX_WORK)
        self.size = 0                   # 꺼낸 글자 수. 글 없이 메모리를 쓰는 것(칸)도 글자로 친다
        self.unpaid = 0                 # 아직 예산에 적지 않은 글자
        self.cut = False                # 한도 때문에 빠진 것이 있다
        self.wide = False               # 표가 너무 커서 빈 칸을 적지 않았다
        self.paragraphs = 0
        self.stack = [_Frame("body")]
        self.hidden = 0                 # 버리는 곳(메모, 숨은 설명, 너무 깊은 곳) 안으로 몇 겹
        self.gone = False               # 변경 추적에서 지운 곳
        self.deep = False
        self.heads: list[str] = []
        self.notes: list[str] = []
        self.tail: list[str] = []
        self.seen: set[str] = set()
        self.fields: list[tuple[int, int, str] | None] = []       # 열린 필드: 문단의 번호, 그 안의 자리, 안내문. 안내문이 없으면 None

    @property
    def silent(self) -> bool:
        """지금 받는 글은 버린다: 만들 것도 없다."""
        return self.hidden > 0 or self.gone

    def write(self, text: str) -> None:
        if self.hidden or self.gone or not text:
            return
        room = MAX_CHARS - self.size
        full = len(text) > room
        if full:
            text = text[:max(0, room)]
        self.size += len(text)
        frame = self.stack[-1]
        pieces = frame.text
        if pieces is None:
            pieces, frame.rough = frame.lines, True
        else:
            frame.wrote = frame.wrote or not text.isspace()
        pieces.append(text)
        if full:
            raise Full
        if not len(pieces) & 0xFF:          # 한 문단을 수백만 조각으로 나눈 글: 조각마다 글자 객체가 하나다
            self.budget.spend(0x100)
        # 표와 글상자를 닫을 때마다 안의 글을 다시 짜므로 겹친 만큼 미리 센다. 그래서 예산을 다 쓴 뒤의 마무리도 길지 않다
        self.unpaid += len(text) * len(self.stack)
        if self.unpaid >= BLOCK:
            amount, self.unpaid = self.unpaid >> 6, 0
            self.budget.spend(amount)

    def describe(self, text: str) -> None:
        """개체 설명문."""
        if text and not self.silent:
            self.write(_described(text, self.budget))

    def equation(self, script: str) -> None:
        if script and not self.silent:
            self.budget.spend(min(len(script), BLOCK) >> 3)
            self.cut = self.cut or len(script) > BLOCK        # HWP의 식은 길이를 두 바이트로 적는다: 더 긴 식은 없다
            self.write(_equation(script[:BLOCK]))

    def start_paragraph(self) -> None:
        if self.hidden:
            return
        self.end_paragraph()
        frame = self.stack[-1]
        self.paragraphs += 1
        frame.text, frame.number, frame.wrote = [], self.paragraphs, False

    def end_paragraph(self) -> None:
        frame = self.stack[-1]
        if self.hidden or frame.text is None:
            return
        line, frame.text = tidy_pieces(frame.text, self.budget.owe), None
        if len(self.stack) == 1:
            frame.lines += self.heads
            self.heads = []
        if line or frame.kind == "body":
            frame.lines.append(line)
        frame.lines += frame.after
        frame.after = []
        if len(self.stack) == 1 and self.notes:
            frame.lines += self.notes
            self.notes = []

    def start_field(self, guide: str) -> None:
        if not self.hidden:
            frame, guide = self.stack[-1], guide.strip()
            self.fields.append((frame.number, len(frame.text), guide) if guide and frame.text is not None else None)

    def end_field(self) -> None:
        """채우지 않은 누름틀에는 안내문("이름을 입력하세요")이 본문의 글로 들어 있다. 사람이 쓴 글이 아니므로 뺀다."""
        if self.hidden or not self.fields or (field := self.fields.pop()) is None:
            return
        number, at, guide = field
        frame = self.stack[-1]
        if frame.text is not None and frame.number == number and self._says(frame.text, at, guide):
            del frame.text[at:]

    def _says(self, pieces: list[str], at: int, guide: str) -> bool:
        """`at`부터의 글이 앞뒤 공백을 떼면 `guide`와 같은가. 글을 잇지 않고 앞에서부터 견줘, 다르면 거기서 그만둔다."""
        said = 0                            # guide에서 여기까지 나왔다
        for i in range(at, len(pieces)):
            piece = pieces[i]
            start = 0 if said else _BLANK.match(piece).end()
            count = min(len(guide) - said, len(piece) - start)
            self.budget.spend(1 + (start + count >> 6))
            if not guide.startswith(piece[start:start + count], said):
                return False
            said += count
            if start + count < len(piece):
                end = _BLANK.match(piece, start + count).end()
                self.budget.spend(end - start - count >> 6)
                if end < len(piece):
                    return False
        return said == len(guide)

    def open(self, kind: str, inline: bool = True) -> _Frame | None:
        if self.hidden or kind == "hidden" or len(self.stack) >= MAX_DEPTH * 2:     # 표 하나가 개체와 칸의 두 겹이다
            self.deep = self.deep or not self.hidden and kind != "hidden"
            self.hidden += 1
            return None
        self.stack.append(_Frame(kind, inline))
        return self.stack[-1]

    def close(self) -> None:
        if self.hidden:
            self.hidden -= 1
            return
        self.end_paragraph()
        frame = self.stack.pop()
        parent = self.stack[-1]
        if frame.kind == "object":
            lines = [line for line in frame.lines + self._rows(frame.cells) + frame.bottom if line and not line.isspace()]
            if lines:
                line = lines[0] if len(lines) == 1 and not frame.cells and frame.inline and parent.text is not None else ""
                if line and "\n" not in line:
                    parent.text.append(f" {line} ")      # 수식처럼 문장 안에 놓인 짧은 것
                else:
                    block = "\n".join(lines)
                    self._place(parent, block, frame.inline, frame.rough)
                    parent.tabled = parent.tabled or frame.tabled or bool(frame.cells) and ("\n" in block or "|" in block)
            return
        text = "\n".join(line for line in frame.lines if line and not line.isspace())
        if frame.kind == "cell":
            if text or self.size <= MAX_CHARS:
                self.size += 16          # 빈 칸만 많은 표도 센다
                self.budget.owe(1)
                parent.cells.append((*frame.at, _apart(text, frame.rough) if frame.tabled else text))
        elif not text:
            return
        elif frame.kind == "caption":
            (parent.lines if frame.top else parent.bottom).append(text)
            parent.rough = parent.rough or frame.rough
        elif frame.kind == "note":
            self.notes.append(text)
        elif frame.kind == "end":
            self.tail.append(text)
        elif frame.kind in ("head", "foot"):
            if text not in self.seen:
                self.seen.add(text)
                (self.heads if frame.kind == "head" else self.tail).append(text)
        else:
            self._place(parent, text, True, frame.rough)
            parent.tabled = parent.tabled or frame.tabled

    @staticmethod
    def _place(parent: _Frame, block: str, inline: bool, rough: bool) -> None:
        if parent.text is not None and (inline or not parent.wrote):
            parent.text.append(_apart(block, rough))
        else:
            (parent.lines if parent.text is None else parent.after).append(block)
            parent.rough = parent.rough or rough

    def _rows(self, cells: list[tuple[int, int, int, int, str]]) -> list[str]:
        """칸을 줄과 열의 자리에 놓는다. 세로로 합친 항목 이름은 걸친 줄마다 되풀이해 값과 떨어지지 않게 한다."""
        numbers = sorted({cell[0] for cell in cells if cell[4]})          # 글이 있는 줄
        rows: list[list[tuple[int, int, str]]] = [[] for _ in numbers]
        for number, (row, column, down, across, text) in enumerate(cells):
            if not number & 0xFFF:
                self.budget.owe(0xFFF >> 2)
            at = bisect_left(numbers, row)
            if at < len(numbers) and numbers[at] == row:
                if _is_label(text):
                    text = text.replace("\n", " ")
                rows[at].append((column, across, text))
                at += 1
            # 합친 칸을 부풀린 표가 메모리를 다 쓰지 않게 되풀이한 것도 센다. 겹친 표 안이면 write처럼 겹친 만큼이다
            while _is_label(text) and at < len(numbers) and numbers[at] < row + down:
                if self.size > MAX_CHARS or self.budget.left < -SPARE:
                    self.cut = True
                    break
                self.size += len(text) + 16
                self.budget.owe(1 + (len(text) * len(self.stack) >> 6))
                rows[at].append((column, across, text))
                at += 1
        columns = sorted({cell[1] for cell in cells})
        area = len(rows) * len(columns)
        if area > MAX_GRID or self.size + area > MAX_CHARS:
            used = {column for row in rows for column, _, text in row if text}            # 글이 없는 열의 빈 칸은 작은 표에서도 적지 않는다
            self.wide = self.wide or any(not text and column in used for row in rows for column, _, text in row)
            return table_lines([[text for _, _, text in sorted(row, key=lambda cell: cell[0]) if text] for row in rows], self.budget.owe)
        self.size += area
        self.budget.owe(area >> 5)
        place = {column: i for i, column in enumerate(columns)}
        grid = []
        for row in rows:
            line: list[str | None] = [" "] * len(columns)
            at, spans = 0, []                    # 여기까지 채웠다, 아직 끝나지 않은 합친 칸(끝, 나머지 자리에 둘 것)
            for column, same in groupby(sorted(row, key=lambda cell: cell[0]), lambda cell: cell[0]):
                found = list(same)               # 망가진 표에서는 한 자리에 여러 칸이 온다
                across, text = found[0][1], found[0][2] if len(found) == 1 else "\t".join(text for _, _, text in found if text)
                self._spread(line, spans, at, place[column])
                at = place[column] + 1
                line[at - 1] = text
                if across > 1:
                    spans.append((bisect_left(columns, column + across), None if text else ""))
            self._spread(line, spans, at, len(line))
            grid.append(line)
        lines = table_lines(grid, self.budget.owe)
        more = sum(map(len, lines)) - sum(len(text) for row in rows for _, _, text in row)       # |와, 열마다 되풀이한 글
        if more > 0:
            self.size += more
            self.budget.owe(more * len(self.stack) >> 6)
        return lines

    def _spread(self, line: list[str | None], spans: list[tuple[int, str | None]], at: int, stop: int) -> None:
        """`at`부터 `stop` 앞까지의 자리를 합친 칸으로 채운다. 망가진 표에서 서로 겹치면 뒤에 시작한 칸이 앞선다. 자리마다 한 번만 채운다."""
        while spans and at < stop:
            end, what = spans[-1]
            if end > at:
                count = min(end, stop) - at
                self.size += 16 * count
                line[at:at + count] = [what] * count
                at += count
            if end > stop:
                break
            spans.pop()

    def end_section(self) -> None:
        self.hidden, self.gone, self.fields = 0, False, []
        while len(self.stack) > 1:
            self.close()
        self.end_paragraph()
        self.stack[0].lines += self.heads + self.notes + self.tail
        self.heads, self.notes, self.tail = [], [], []

    def finish(self) -> str:
        self.end_section()
        return "\n".join(self.stack[0].lines)


def _apart(text: str, rough: bool) -> str:
    """제 줄에 따로 놓는 글: 표, 글상자, 안쪽 표의 줄. 안의 문단을 닫을 때 이미 다듬었으면 그렇다고 표시한다."""
    return f"\n{text}\n" if rough else Tidied(f"\n{text}\n")


def _is_label(text: str) -> bool:
    """항목 이름처럼 짧은 칸. 여러 줄짜리 표가 든 칸은 아니다(_Page.close가 앞뒤에 줄바꿈을 붙인다)."""
    return len(text) <= LABEL and not text.startswith("\n")


_BLANK = re.compile(r"\s*")

# 한글이 개체 설명문에 저절로 넣는 줄. 한글로 저장한 문서 900개의 설명문에서 본 것만 적었다. 모르는 줄은 사람이 쓴 것으로 본다
_MADE = re.compile(
    r"(그림|수식|사각형|묶음 개체|선|타원|호|곡선|다각형|개체 연결선|글맵시|동영상|OLE 개체) ?입니다\."
    r"|This is Picture\."
    r"|개체 형식은 .+(Image|문서)입니다\."
    r"|원본 그림의 이름: .*|원본 그림의 크기: 가로 \d+pixel, 세로 \d+pixel"
    r"|Original Picture Name: .*|Original Picture Size: \d+ \(W\) by \d+ \(H\) pixels"
    r"|사진 찍은 날짜:( \d+년 \d+월 \d+일,? 오[전후] \d+:\d+)?"
    r"|(카메라 제조 업체|카메라 모델|프로그램 이름|Software|F-스톱|노출 시간|IOS 감도|ISO 감도|색 대표|노출 모드|프로그램 노출|측광 모드|플래시 모드"
    r"|35mm 초점 거리|EXIF 버전|대비|채도|선명도|화이트 밸런스) : .*")


def _described(text: str, budget: Budget) -> str:
    """개체 설명문에서 사람이 쓴 줄만. 한글이 저절로 넣는 줄은 문서마다 똑같고, 원본의 이름에는 만든 사람의 폴더가 들어 있기도 하다."""
    out, at, count, text = [], 0, 0, tidy_lines(text.replace("\r", "\n"), budget.owe)
    while at < len(text):
        end = text.find("\n", at)
        end = len(text) if end < 0 else end
        count += 1
        if not count & 0xFF:
            budget.spend(0xFF)
        if not _MADE.fullmatch(text, at, end):
            out.append(text[at:end])
        at = end + 1
    return "\n".join(out)


_HANGUL = re.compile(r"[가-힣]")


def _equation(script: str) -> str:
    """수식은 글로 읽히는 것만: 한글 낱말이 든 식("이익 = 매출 - 비용")은 명령어를 뺀 글로, 한글이 없으면 명령어 없는 짧은 식("E=mc^2")만."""
    plain = re.sub(r"[{}~`\"&#]+|\\", " ", script)
    if _HANGUL.search(plain):
        plain = re.sub(r"(?<![A-Za-z])[A-Za-z]{3,}(?![A-Za-z])", " ", plain)
    elif len(plain) > LABEL or re.search(r"[A-Za-z]{3}", plain):
        return ""
    return " ".join(plain.split())


# HWP 5.0: 복합 파일


class _Storage:
    """OLE 복합 파일(MS-CFB)에서 이름으로 스트림을 읽는다. 파일이 말하는 수를 믿지 않고 파일 크기로 나올 수 있는 만큼만 따라간다. 여러 이름이
    같은 자리를 가리킬 수 있으므로 읽은 섹터도 예산에 센다."""

    def __init__(self, file: BinaryIO, budget: Budget | None = None):
        self.file = file
        self.budget = budget or Budget(MAX_WORK)
        self.damaged = False
        file.seek(0, os.SEEK_END)
        self.length = file.tell()
        file.seek(0)
        head = file.read(512)
        shift, mini = struct.unpack_from("<HH", head, 30)
        if shift not in (9, 12) or mini != 6:
            raise ExtractError(UNKNOWN)
        self.sector = 1 << shift
        self.sectors = self.length // self.sector + 1           # 파일에 있을 수 있는 섹터의 수: 이보다 긴 사슬은 맴도는 것이다
        directory, _, self.cutoff, mini_fat, _, more = struct.unpack_from("<6I", head, 48)
        per = self.sector // 4
        tables = list(struct.unpack_from("<109I", head, 76))
        while more < self.sectors and len(tables) <= self.sectors // per:      # 큰 파일은 FAT의 자리가 섹터로 이어진다
            if len(part := self._words(more)) < per:
                break
            tables += part[:-1]
            more = part[-1]
        self.fat = array("I")
        for number in tables[:self.sectors // per + 1]:
            if number >= self.sectors:
                break
            self.fat += self._words(number)
        listing = self._join(directory, 1 << 24)
        self.budget.spend(len(listing) >> 7)
        self.entries = []
        for at in range(0, len(listing) - 127, 128):
            used, kind, _, left, right, child = struct.unpack_from("<HBB3I", listing, at + 64)
            start, size = struct.unpack_from("<II", listing, at + 116)
            name = listing[at:at + max(0, min(used, 64) - 2)].decode("utf-16-le", "replace")
            self.entries.append((name, kind, left, right, child, start, size))
        if not self.entries:
            raise ExtractError(UNKNOWN)
        mini = self._join(mini_fat, min(self.length, MAX_BODY_BYTES))
        self.mini_fat = array("I", mini[:min(len(mini), self.length // 64 * 4) // 4 * 4])
        self.mini: bytes | None = None
        self.root = self._under(0)

    def _words(self, number: int) -> array:
        self.budget.spend()
        data = self._read(number)
        return array("I", data[:len(data) // 4 * 4])

    def _read(self, number: int) -> bytes:
        self.file.seek((number + 1) * self.sector)
        return self.file.read(self.sector)

    def _chain(self, number: int, table: array, most: int) -> array:
        """`number`에서 이어지는 섹터의 번호, 앞의 `most`개. 사슬이 제대로 끝나는지는 끝까지 따라가 본다."""
        out, first, count = array("I"), number, 0
        while number < len(table) and count <= self.length // 64:
            if count < most:
                out.append(number)
            count += 1
            number = table[number]
            if number == first:
                break
            if not count & 0xFFF:
                self.budget.spend(0x1000 >> 2)
        self.budget.spend((count & 0xFFF) >> 2)
        if number != 0xFFFFFFFE and count:
            self.damaged = True
        return out

    def _join(self, number: int, most: int) -> bytes:
        """`number`에서 이어지는 섹터의 내용, `most`바이트가 넘을 때까지."""
        out, last, work = [], -1, 0
        for number in self._chain(number, self.fat, most // self.sector + 1):
            work += 1 if number == last + 1 else FAR
            last = number
            if work >= 0x400:
                self.budget.spend(work >> 2)
                work = 0
            out.append(self._read(number))
        self.budget.spend(work >> 2)
        return b"".join(out)

    def _under(self, number: int) -> dict[str, int]:
        """저장소 안의 이름 → 항목. 항목은 이진 트리로 이어져 있다. 서로를 가리켜도 한 번씩만 본다."""
        found, seen, todo = {}, set(), [self.entries[number][4]]
        while todo:
            at = todo.pop()
            if at >= len(self.entries) or at in seen:
                continue
            seen.add(at)
            name, _, left, right, *_ = self.entries[at]
            found.setdefault(name, at)
            todo += [left, right]
        return found

    def folder(self, name: str) -> dict[str, int]:
        at = self.root.get(name)
        return self._under(at) if at is not None and self.entries[at][1] == 1 else {}

    def stream(self, at: int, most: int) -> bytes:
        *_, start, size = self.entries[at]
        size = min(size, most, self.length)
        if self.entries[at][6] >= self.cutoff:
            data = self._join(start, size)
        else:
            if self.mini is None:
                self.mini = self._join(self.entries[0][5], min(self.length, MAX_BODY_BYTES))
            data = b"".join(self.mini[i * 64:i * 64 + 64] for i in self._chain(start, self.mini_fat, size // 64 + 1))
        self.damaged = self.damaged or len(data) < size
        return data[:size]


def storage_names(file: BinaryIO, budget: Budget) -> set[str]:
    """복합 파일의 맨 위에 있는 이름들. 암호가 걸린 엑셀과 파워포인트, 옛 형식을 가릴 때 쓴다(office.py)."""
    return set(_Storage(file, budget).root)


def _inflate(data: bytes, most: int, budget: Budget) -> tuple[bytes, bool]:
    """(푼 것, 끝까지 풀었는가). `most`보다 많이 풀지 않는다."""
    engine, out, size = zlib.decompressobj(-15), [], 0
    try:
        for at in range(0, len(data), BLOCK):
            budget.spend(BLOCK >> 9)
            piece = engine.decompress(data[at:at + BLOCK], most - size)
            out.append(piece)
            size += len(piece)
            if engine.eof or size >= most:
                break
    except zlib.error:
        return b"".join(out), False
    return b"".join(out), engine.eof


def _numbered(names, pattern: str) -> tuple[list[str], bool]:
    """(구역의 이름을 번호 순서로, 0번부터 빠진 번호가 없는가). 같은 번호가 여럿이면 처음 것만."""
    found: dict[int, str] = {}
    for name in names:
        if match := re.fullmatch(pattern, name):
            found.setdefault(int(match[1]), name)
    return [found[number] for number in sorted(found)], len(found) == max(found, default=-1) + 1


def _hwp(file: BinaryIO, cancelled: Callable[[], bool]) -> tuple[str, str | None]:
    budget = Budget(MAX_WORK, cancelled)
    storage = _Storage(file, budget)
    at = storage.root.get("FileHeader")
    header = storage.stream(at, 256) if at is not None else b""
    if not header.startswith(b"HWP Document File") or len(header) < 40:
        raise ExtractError(UNKNOWN)
    flags = struct.unpack_from("<I", header, 36)[0]
    blocked = LOCKED if flags & 2 else SECURED if flags & 0x510 else DISTRIBUTED if flags & 4 else None
    if blocked:
        at = storage.root.get("PrvText")
        return _preview(storage.stream(at, BLOCK) if at is not None else b"", blocked)
    page, note, left = _Page(budget), None, MAX_BODY_BYTES
    body = {name: at for name, at in storage.folder("BodyText").items() if storage.entries[at][1] != 1}      # 1은 저장소: 구역이 아니다
    sections, complete = _numbered(body, r"Section(\d{1,5})")
    storage.damaged = storage.damaged or not complete
    try:
        for name in sections:
            budget.spend(SECTION)
            data, whole = storage.stream(body[name], MAX_BODY_BYTES + 1), True
            if flags & 1:
                data, whole = _inflate(data, left + 1, budget)
            if len(data) > left:
                note, data = CUT, data[:left]
            elif not whole:
                storage.damaged = True
            left -= len(data)
            whole = _HwpSection(page, bool(flags & 0x4000)).read(data)
            page.end_section()
            storage.damaged = storage.damaged or not whole and note is None
            if note:
                break
    except Full:
        note = CUT
    return _result(page, note or (DAMAGED if storage.damaged or not sections else None))


def _result(page: _Page, note: str | None) -> tuple[str, str | None]:
    text = page.finish()
    note = CUT if page.cut else note
    if note in (CUT, DAMAGED) and (not text or text.isspace()):
        raise ExtractError(BROKEN if note == DAMAGED else TOO_BIG)
    return text, note or (DEEP if page.deep else WIDE if page.wide else None)


def _preview(data: bytes, blocked: str) -> tuple[str, str | None]:
    """막아 둔 문서는 풀지 않고, 문서가 평문으로 함께 저장한 미리보기 글만 쓴다. 그것도 없으면 까닭만 남긴다."""
    text = data[:len(data) // 2 * 2].decode("utf-16-le", "replace").strip("\0\ufeff \r\n")
    if "\ufffd" in text or not any(ch.isalnum() for ch in text):
        raise LeftOut(blocked)
    lines = []
    # 표의 줄은 <칸><칸>으로 적혀 있다
    for table, group in groupby(text.splitlines(), lambda line: line.startswith("<") and line.endswith(">")):
        lines += table_lines([line[1:-1].split("><") for line in group]) if table else group
    return "\n".join(lines), PREVIEW[blocked]


# HWP 5.0: 레코드 (공개 문서의 태그 번호)

PARA, PARA_TEXT, RANGE, CTRL, LIST = 66, 67, 70, 71, 72
SHAPE, TABLE, EQUATION, TEXT_ART, FORM, MEMO = 76, 77, 88, 90, 91, 93
_OBJECTS = {b"tbl ", b"gso ", b"eqed"}
_NOTES = {b"head": "head", b"foot": "foot", b"fn  ": "note", b"en  ": "end"}
# 1~8, 11, 12, 14~23번 글자는 뒤의 일곱 자리까지가 하나다. 그중 아래의 것에는 CTRL_HEADER가 딸린다
_CONTROL = re.compile(r"[\x01-\x09\x0b\x0c\x0e-\x17][\s\S]{0,7}|[\x00\x0a\x0d\x18-\x1f]")
_ERASED = re.compile(r"(?:[\x00\x0a\x18-\uffff]+|[\x01-\x09\x0b\x0c\x0e-\x17][\s\S]{0,7})*+")        # 문단의 끝(\x0d)만 남긴다
_EXTENDED = frozenset("\x01\x02\x03\x0b\x0c\x0e\x0f\x10\x11\x12\x15\x16\x17")
_SPACES = {"\x09": "\t", "\x0a": "\n", "\x18": "-", "\x1e": " ", "\x1f": " "}
DELETED = 0x11        # 영역 태그의 종류: 변경 추적에서 지운 곳. 공개 문서에 없어, 지운 글이 든 실제 문서와 그 PDF로 확인했다


class _Level:
    """레코드의 겹 하나: 문단, 컨트롤, 문단 리스트."""

    __slots__ = ("level", "kind", "id", "began", "units", "at", "gone", "opened", "owner")

    def __init__(self, level: int, kind: int, name: bytes = b""):
        self.level = level
        self.kind = kind
        self.id = name
        self.began = False            # 개체의 본체(TABLE, SHAPE)가 나왔다: 그 앞의 리스트는 캡션이다
        self.units = ""               # 문단의 글. 한 글자가 UTF-16 한 자리다
        self.at = 0
        self.gone: list[tuple[int, int]] = []     # 변경 추적에서 지운 자리
        self.opened = 0
        self.owner: _Level | None = None          # 저를 담은 가장 가까운 컨트롤(컨트롤이면 자기). 겹을 거슬러 찾으면 깊은 파일에서 느리다


class _HwpSection:
    def __init__(self, page: _Page, tracked: bool):
        self.page = page
        self.tracked = tracked
        self.spend = page.budget.spend
        self.levels: list[_Level] = []

    def read(self, data: bytes) -> bool:
        """구역 하나. 끝까지 온전했으면 True."""
        at, end, unpack = 0, len(data), struct.Struct("<I").unpack_from
        levels, memo = self.levels, None
        while at + 4 <= end:
            word = unpack(data, at)[0]
            tag, level, size = word & 0x3FF, word >> 10 & 0x3FF, word >> 20
            at += 4
            if size == 0xFFF:
                if at + 4 > end:
                    return False
                size = unpack(data, at)[0]
                at += 4
            self.spend(1 + (min(size, end - at) >> 8))
            if tag in _USED:
                # 구역 끝에 모여 있는 메모. 뒤에 오는 같은 깊이의 리스트와 문단이 메모의 글이다
                if memo is not None and level < memo:
                    memo = None
                if tag == MEMO:
                    memo = level if memo is None else memo
                elif memo is None:
                    # 리스트의 문단은 리스트와 같은 깊이에 이어진다
                    while levels and (levels[-1].level > level or levels[-1].level == level and not (levels[-1].kind == LIST and tag == PARA)):
                        self._leave()
                    self._record(tag, level, data[at:at + size])
            at += size
        while levels:
            self._leave()
        return at == end

    def _leave(self) -> None:
        last = self.levels.pop()
        if last.kind == PARA:
            self._advance(last, to_end=True)
            self.page.end_paragraph()
        for _ in range(last.opened):
            self.page.close()

    def _enter(self, entry: _Level, kind: str | None = None, inline: bool = True) -> _Frame | None:
        entry.owner = entry if entry.kind == CTRL else self.levels[-1].owner if self.levels else None
        self.levels.append(entry)
        if kind is None:
            return None
        entry.opened = 1
        return self.page.open(kind, inline)

    def _advance(self, para: _Level, to_end: bool = False) -> bool:
        """문단의 글을 다음 컨트롤 자리까지 쓴다. 그 컨트롤이 지운 곳에 있으면 True."""
        units, at, seen = para.units, para.at, para.at          # 여기까지 썼다, 여기까지 훑었다
        while seen < len(units):
            stop = min(seen + BLOCK, len(units))
            for match in _CONTROL.finditer(units, seen, stop):
                if match.end() == stop < len(units):            # 가운데에서 나뉜 컨트롤일 수 있다: 거기서부터 다시 훑는다
                    stop = match.start()
                    break
                self.spend()
                self._write(units, at, match.start())
                at = match.end()
                sign = units[match.start()]
                if sign in _SPACES:
                    self.page.write(_SPACES[sign])
                elif sign == "\x04":                         # 필드의 끝
                    self.page.end_field()
                elif sign in _EXTENDED and not to_end:
                    para.at = at
                    before = bisect_right(para.gone, (match.start(), 1 << 32)) - 1
                    return before >= 0 and match.start() < para.gone[before][1]
            self.spend(stop - seen >> 9)
            seen = stop
        self._write(units, at, len(units))
        para.at = len(units)
        return False

    def _units(self, data: bytes) -> str:
        """UTF-16을 한 자리에 한 글자씩인 글로."""
        size, out = len(data) // 2 * 2, []
        for at in range(0, size, BLOCK):
            self.spend(min(size - at, BLOCK) >> 9)
            out.append(array("I", array("H", data[at:min(at + BLOCK, size)])).tobytes().decode("utf-32-le", "surrogatepass"))
        return "".join(out)

    def _write(self, units: str, at: int, end: int) -> None:
        """긴 글은 나눠 쓴다: 한도를 넘는 글은 만들기 전에 멈춘다."""
        if self.page.silent:
            return
        while end - at > BLOCK:
            cut = at + BLOCK + ("\ud800" <= units[at + BLOCK - 1] < "\udc00")        # 두 자리로 나뉜 글자는 가르지 않는다
            self.page.write(_text(units[at:cut]))
            at = cut
        self.page.write(_text(units[at:end]))

    def _spans(self, data: bytes) -> list[tuple[int, int]]:
        """변경 추적에서 지운 자리. 바로 앞의 것과 겹치거나 이어지면 합친다: 같은 자리를 되풀이해 적어도 그만큼 들고 있지 않는다."""
        spans: list[tuple[int, int]] = []
        for at in range(0, len(data) // 12 * 12, 12 << 12):
            part, before = data[at:at + (12 << 12)], len(spans)
            self.spend(len(part) // 12)
            for start, end, what in struct.iter_unpack("<3I", part[:len(part) // 12 * 12]):
                if what >> 24 == DELETED and start < end:
                    if spans and spans[-1][0] <= start <= spans[-1][1]:
                        spans[-1] = (spans[-1][0], max(spans[-1][1], end))
                    else:
                        spans.append((start, end))
            self.spend((len(spans) - before) * ERASED)
        return spans

    def _erase(self, para: _Level, spans: list[tuple[int, int]]) -> None:
        """지운 자리의 글자를 아무것도 아닌 글자(0)로 바꾼다. 컨트롤은 딸린 CTRL_HEADER와 짝이 맞게 남긴다."""
        parts, at = [], 0
        for start, end in sorted(spans):
            if para.gone and start <= para.gone[-1][1]:
                start, end = para.gone[-1][1], max(end, para.gone[-1][1])
                para.gone[-1] = (para.gone[-1][0], end)
            else:
                para.gone.append((start, end))
            parts.append(para.units[at:start])
            at, end = max(at, start), min(end, len(para.units))
            while at < end:
                self.spend()
                stop = _ERASED.match(para.units, at, end).end()
                parts.append("\0" * (stop - at) + para.units[stop:min(stop + 1, end)])
                at = min(stop + 1, end)
            at = max(at, end)
        para.units = "".join(parts) + para.units[at:]

    def _record(self, tag: int, level: int, data: bytes) -> None:
        page, levels = self.page, self.levels
        top = levels[-1] if levels else None
        if tag == PARA:
            self._enter(_Level(level, PARA))
            page.start_paragraph()
        elif tag == PARA_TEXT:
            if top and top.kind == PARA and not top.units:
                top.units = self._units(data)
        elif tag == RANGE:
            if self.tracked and top and top.kind == PARA and not top.gone and (spans := self._spans(data)):
                self._erase(top, spans)
        elif tag == CTRL:
            gone = self._advance(top) if top and top.kind == PARA else False
            self._control(level, data[3::-1], data, gone)
        elif tag == LIST:
            self._list(level, data)
        elif tag in (SHAPE, TABLE):
            if top and top.owner:
                top.owner.began = True
        elif tag == EQUATION:
            if top:
                top.began = True
            page.equation(_counted(data, 4))
        elif tag == TEXT_ART:
            page.write(_counted(data, 32))
        elif tag == FORM:
            page.cut = page.cut or len(data) > MAX_FORM
            page.write(_strings(data[:MAX_FORM].decode("utf-16-le", "replace"), "Caption|Text"))      # 단추, 확인란, 입력 칸에 보이는 글

    def _control(self, level: int, name: bytes, data: bytes, gone: bool) -> None:
        entry = _Level(level, CTRL, name)
        if gone or name in (b"tcmt", b"secd"):           # 지운 것, 숨은 설명, 구역 정의에 딸린 바탕쪽
            self._enter(entry, "hidden")
        elif name in _OBJECTS:
            self._enter(entry, "object", bool(data[4] & 1) if len(data) > 4 else True)
            self.page.describe(_counted(data, 44))
        else:
            self._enter(entry)
            if name[:1] == b"%":                         # 필드. 시작한 자리는 지금 문단의 글이다
                self.page.start_field(_strings(_counted(data, 9), "Direction"))
            elif name == b"tcps":                          # 글자 겹침
                self.page.write(_counted(data, 4))
            elif name == b"tdut":                        # 덧말: 본말과 덧말
                main = _counted(data, 4)
                over = _counted(data, 6 + 2 * len(main))
                self.page.write(f"{main}({over})" if over.strip() else main)

    def _list(self, level: int, data: bytes) -> None:
        owner = self.levels[-1].owner if self.levels else None
        entry = _Level(level, LIST)
        if owner is None:
            self._enter(entry, "hidden")
        elif owner.id in _NOTES:
            self._enter(entry, _NOTES[owner.id])
        elif owner.id in _OBJECTS and not owner.began:
            if frame := self._enter(entry, "caption"):
                frame.top = len(data) < 12 or data[8] & 3 in (0, 2)
        elif owner.id == b"tbl ":
            if (frame := self._enter(entry, "cell")) and len(data) >= 16:
                column, row, across, down = struct.unpack_from("<4H", data, 8)
                frame.at = (row, column, down, across)
        else:
            self._enter(entry, "box")


_USED = frozenset((PARA, PARA_TEXT, RANGE, CTRL, LIST, SHAPE, TABLE, EQUATION, TEXT_ART, FORM, MEMO))


def _text(units: str) -> str:
    """UTF-16 한 자리씩인 글을 보통 글자로. 두 자리로 나뉜 글자(드문 한자, 그림 문자)를 합친다."""
    if units.isascii() or not re.search(r"[\ud800-\udfff]", units):
        return units
    return units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def _counted(data: bytes, at: int) -> str:
    """길이(2바이트)와 그만큼의 글자."""
    if len(data) < at + 2:
        return ""
    size = struct.unpack_from("<H", data, at)[0]
    return data[at + 2:at + 2 + size * 2].decode("utf-16-le", "replace").replace("\0", "")


def _strings(text: str, names: str) -> str:
    """`Caption:wstring:5:명령 단추`처럼 적힌 속성에서 그 이름의 글. 글 안에서는 다시 찾지 않는다: 길이를 부풀려도 `text`보다 길어지지 않는다."""
    mark, found, at = re.compile(rf"(?<!\w)(?:{names}):wstring:(\d{{1,5}}):"), [], 0
    while match := mark.search(text, at):
        at = match.end() + int(match[1])
        found.append(text[match.end():at])
    return " ".join(found)


# HWPX


def _hwpx(file: BinaryIO, cancelled: Callable[[], bool]) -> tuple[str, str | None]:
    budget = Budget(MAX_WORK, cancelled)
    with zipfile.ZipFile(Metered(file, budget)) as archive:
        names = archive.namelist()
        sections, complete = _numbered(names, r"Contents/section(\d{1,5})\.xml")
        if not sections:
            raise ExtractError(UNKNOWN)
        # 한글이 쓰는 두 방식만 푼다. 다른 방식(LZMA)은 머리에 적힌 만큼 메모리를 먼저 잡는다
        if any(part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for part in archive.infolist()):
            raise ExtractError(UNKNOWN)
        if "META-INF/manifest.xml" in names and b"encryption-data" in _part(archive, "META-INF/manifest.xml", 1 << 20):
            preview = _part(archive, "Preview/PrvText.txt", BLOCK) if "Preview/PrvText.txt" in names else b""
            try:
                return _preview(preview.decode("utf-8").encode("utf-16-le"), LOCKED)
            except UnicodeDecodeError:
                raise LeftOut(LOCKED) from None
        page, note, left = _Page(budget), None if complete and not doubled(archive.infolist()) else DAMAGED, [MAX_BODY_BYTES]
        try:
            for name in sections:
                budget.spend(SECTION)
                whole = _HwpxSection(page).read(archive, name, left)
                page.end_section()
                note = note or (None if whole else DAMAGED)
        except Full:
            note = CUT
    return _result(page, note)


def _part(archive: zipfile.ZipFile, name: str, most: int) -> bytes:
    with archive.open(name) as part:
        return part.read(most)


_SHAPES = {"tbl", "pic", "rect", "ellipse", "arc", "polygon", "curve", "line", "connectLine", "container", "ole", "equation", "textart",
           "video", "chart", "btn", "checkBtn", "radioBtn", "comboBox", "listBox", "edit", "scrollBar"}
_FRAMES = {"header": "head", "footer": "foot", "footNote": "note", "endNote": "end", "drawText": "box", "tc": "cell", "caption": "caption"}
# 메모는 fieldBegin 안에 있다. switch의 default는 case와 같은 것을 옛 방식으로 한 번 더 적은 것이다
_HIDDEN = {"hiddenComment", "fieldBegin", "masterPage", "default"}
_MARKS = {"tab": "\t", "lineBreak": "\n", "hyphen": "-", "nbSpace": " ", "fwSpace": " "}
_SAID = {"t", "script", "shapeComment", "mainText", "subText", "text"}


class _HwpxSection:
    """구역의 XML을 흘려 읽는다(extractors.read_xml)."""

    def __init__(self, page: _Page):
        self.page = page
        self.spend = page.budget.spend
        self.names: list[str] = []
        self.said: list[str] | None = None       # 모으는 중인 글 (수식, 설명, 덧말)
        self.main = ""
        self.guide = ""
        self.gone: set[str] = set()              # 변경 추적에서 지운 곳. 여러 문단에 걸치기도 한다

    def read(self, archive: zipfile.ZipFile, name: str, left: list[int]) -> bool:
        try:
            with archive.open(name) as part:
                read_xml(part, self.page.budget, left, self._start, self._end, self._said)
        except (expat.ExpatError, zipfile.BadZipFile, zlib.error, EOFError, LookupError, ValueError):   # 뒤의 둘은 모르는 인코딩
            return False
        return True

    def _start(self, name: str, attributes: dict[str, str]) -> None:
        name = name.rpartition(":")[2]           # 접두어는 문서마다 다를 수 있다
        self.names.append(name)
        self.spend()
        if len(self.names) > MAX_XML_DEPTH:
            raise Full
        page = self.page
        if name == "p":
            page.start_paragraph()
        elif name in _MARKS:
            page.write(_MARKS[name])
        elif name in _SAID and name != "t":
            self.said = []
        elif name in _SHAPES:
            page.open("object")
            page.write(attributes.get("text", "") if name == "textart" else attributes.get("caption", ""))
        elif name in _FRAMES:
            frame = page.open(_FRAMES[name])
            if frame and name == "caption":
                frame.top = attributes.get("side") in ("TOP", "LEFT")
        elif name in _HIDDEN:
            page.open("hidden")
            self.guide = ""
        elif name == "stringParam" and attributes.get("name") == "Direction":
            self.said = []
        elif name == "fieldEnd":
            page.end_field()
        elif name == "deleteBegin":
            self.gone.add(attributes.get("Id", ""))
            page.gone = True
        elif name == "deleteEnd":
            self.gone.discard(attributes.get("Id", ""))
            page.gone = bool(self.gone)
        elif name == "compose":
            page.write(attributes.get("composeText", ""))
        elif not page.hidden:
            frame = page.stack[-1]
            if name == "pos" and frame.kind == "object":
                frame.inline = attributes.get("treatAsChar") == "1"
            elif name == "cellAddr":
                frame.at = (_number(attributes.get("rowAddr")), _number(attributes.get("colAddr")), *frame.at[2:])
            elif name == "cellSpan":
                frame.at = (*frame.at[:2], _number(attributes.get("rowSpan"), 1), _number(attributes.get("colSpan"), 1))

    def _said(self, text: str) -> None:
        if self.said is not None:
            self.said.append(text)
        elif self.names[-1] == "t":
            self.page.write(text)

    def _end(self, name: str) -> None:
        name = self.names.pop()
        page = self.page
        if name == "p":
            page.end_paragraph()
        elif name in _SHAPES or name in _FRAMES or name in _HIDDEN:
            page.close()
            if name == "fieldBegin":
                page.start_field(self.guide)
        elif name == "stringParam" and self.said is not None:
            self.guide, self.said = "".join(self.said), None
        elif name in _SAID and name != "t":
            text, self.said = "".join(self.said or ()), None
            if name == "script":
                page.equation(text)
            elif name == "shapeComment":
                page.describe(text)
            elif name == "mainText":
                self.main = text
            elif name == "subText" and not page.silent:
                page.write(f"{self.main}({text})" if text.strip() else self.main)
            elif name != "subText":
                page.write(text)


def _number(text: str | None, least: int = 0) -> int:
    return max(least, int(text)) if text and text.isdecimal() and len(text) < 6 else least
