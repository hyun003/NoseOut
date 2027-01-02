"""검색 창의 결과 목록과 그림 격자. 한 줄에 작은 그림, 이름, 위치를 두고 영상·녹음은 나온 순간을 시간 막대로 보여 준다."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path
from typing import Iterator

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QStyledItemDelegate

from . import look, search_text
from .office import ASIDE
from .search_text import CLOSE, OPEN
from .searcher import Moment

INDEX = Qt.ItemDataRole.UserRole           # 결과 번호(0부터), '더 보기' -1과 -3, 묶음 제목 -2
ROW = Qt.ItemDataRole.UserRole + 1         # Row
MORE, HEAD, MORE_LISTED = -1, -2, -3       # 이름 일치 더 보기, 묶음 제목, 날짜와 종류가 맞는 것 더 보기
BESIDE_FOUND = 2                           # 찾은 말의 바탕이 글자 양옆으로 더 나가는 px


@dataclass
class Row:
    """목록 한 줄에 보일 것. 묶음 제목과 '더 보기'는 title만 쓴다."""
    title: str
    badge: str = ""                                # 그림이 없을 때 작은 칸에 쓰는 글자 (M4A, PDF, 폴더)
    right: str = ""                                # 위치: 3곳, 7쪽, 6번째 줄, 접근 불가
    detail: str = ""                               # 둘째 줄: 찾은 문장이나 폴더
    detail_is_path: bool = False
    marks: list[tuple[int, int]] | None = None     # detail에서 일치한 글자 (시작, 길이)
    moments: list[Moment] | None = None            # 있으면 둘째 줄 대신 시간 막대 (at이 있으면 셋째 줄)
    duration: float = 0.0
    thumb: QPixmap | None = None
    at: str = ""                                   # 받아쓴 문장의 시각. 있으면 detail과 시간 막대를 함께 보인다
    held: str = ""                                 # 여러 키워드를 따로 찾았을 때 나온 것: "세 가지 모두 나옴", "바다, 강아지"
    place: str = ""                                # right 가운데 문서 안의 자리: "시트 급여 (숨김)"
    lead: int | None = None                        # 좁은 줄에서 보일 곳: 검색이 찾은 말의 시작. 없으면 marks의 처음

    @property
    def side(self) -> str:
        """오른쪽에 쓸 것 모두."""
        return " · ".join(t for t in (self.right, self.held) if t)


def clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds >= 3600:
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
    return f"{seconds // 60}:{seconds % 60:02d}"


def find_words(text: str, words: list[str]) -> list[tuple[int, int]]:
    """text에서 검색어 단어가 있는 자리 (시작, 길이). 서로 겹치면 하나로 잇는다. 영문은 단어의 앞부분만 맞춘다("art"가 "start"에 걸리지 않게).
    한글은 조사와 붙어 쓰므로 어디든 맞춘다. "2.10"은 "2.101"의 앞부분이 아니고, 그 조각인 "10"은 다른 수("12.10")의 안에서 찾지 않는다."""
    return _scan(_patterns(tuple(words)), text)


@dataclass(frozen=True)
class _Patterns:
    """단어들을 글에서 찾는 식."""
    every: re.Pattern | None             # 아무 단어나
    each: tuple[re.Pattern, ...]         # 단어마다, 받은 차례대로
    crossing: bool                       # 한 단어의 끝과 다른 단어의 처음이 겹칠 수 있다


def _scan(patterns: _Patterns, text: str) -> list[tuple[int, int]]:
    """맞는 자리 모두. 앞의 것과 겹쳐 시작하는 것("가나다라"의 "가나"와 "나다라")도 찾아 잇는다."""
    if patterns.every is None:
        return []
    if not patterns.crossing:            # 거의 모두 이쪽이고 두 배 빠르다
        return [(start, end - start) for start, end in map(re.Match.span, patterns.every.finditer(text))]
    out: list[tuple[int, int]] = []
    match = patterns.every.search(text)
    while match:
        start, end = match.span()
        if out and start < sum(out[-1]):
            out[-1] = out[-1][0], max(end, sum(out[-1])) - out[-1][0]
        else:
            out.append((start, end - start))
        match = patterns.every.search(text, start + 1)
    return out


@lru_cache(maxsize=64)
def _patterns(words: tuple[str, ...]) -> _Patterns:
    """같은 단어로 문장 수천 개에서 찾으므로 담아 둔다."""
    pieces = _pieces(words)

    def pattern(word: str) -> str:
        if word in pieces:
            return rf"(?<!\d)(?<!\d[.,]){word}(?![.,]?\d)"
        begin = r"(?<![^\W_])" if word.isascii() and word[0].isalnum() else ""
        return begin + re.escape(word) + (r"(?=0*(?!\d))" if _NUMBER.fullmatch(word) else "")

    each = {word: pattern(word) for word in words if word}
    longest = "|".join(each[word] for word in sorted(each, key=len, reverse=True))        # 같은 자리에서는 긴 것
    low = [word.lower() for word in each]
    crossing = any(a[-size:] == b[:size] for a in low for b in low for size in range(1, min(len(a), len(b))))
    return _Patterns(re.compile(longest, re.IGNORECASE) if each else None, tuple(re.compile(one, re.IGNORECASE) for one in each.values()), crossing)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)+")


def _pieces(words) -> set[str]:
    return {piece for word in words if _NUMBER.fullmatch(word) for piece in re.split("[.,]", word)}


def numbers(text: str) -> list[str]:
    """점이나 쉼표가 든 수("218.7"). 단어 색인은 이것을 나눠 담지만("218", "7") 화면에서는 한 덩어리로 표시한다."""
    return _NUMBER.findall(text)


def whole_numbers(text: str, marks: list[tuple[int, int]], words: list[str]) -> list[tuple[int, int]]:
    """FTS가 표시한 자리에, 찾은 수의 나머지("218" 뒤의 ".7")까지 넣는다."""
    found = find_words(text, [word for word in words if _NUMBER.fullmatch(word)])
    pieces = _pieces(words)

    def other(at: int, end: int) -> bool:
        """찾은 수의 조각이 다른 수 안에 있는 것이다."""
        return text[at:end] in pieces and (re.search(r"\d[.,]$", text[max(0, at - 2):at]) or re.match(r"[.,]\d", text[end:end + 2])) is not None

    return sorted(found + [(at, size) for at, size in marks
                           if not other(at, at + size) and not any(at < start + length and start < at + size for start, length in found)])


def marked(excerpt: str) -> tuple[str, list[tuple[int, int]]]:
    """FTS 발췌를 글과 표시할 자리로 나눈다. 찾은 단어는 search_text의 OPEN, CLOSE로 감싸여 있다."""
    text, marks = "", []
    for part in re.split(f"({OPEN}[^{CLOSE}]*{CLOSE})", re.sub(r"\s+", " ", excerpt).strip()):
        if part.startswith(OPEN) and part.endswith(CLOSE):
            marks.append((len(text), len(part) - 2))
            part = part[1:-1]
        text += part
    return text, marks


def joined_marks(marks: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """겹친 것을 하나로 이어, 시작하는 차례로."""
    out: list[tuple[int, int]] = []
    for start, size in sorted(marks):
        if out and start < sum(out[-1]):
            size = max(sum(out[-1]), start + size) - out[-1][0]
            start = out.pop()[0]
        out.append((start, size))
    return out


def _clings(text: str, at: int) -> bool:
    """`at`의 글자가 앞의 글자와 한 글자로 그려진다: 조합형의 중성과 받침, 악센트, 이어 붙인 이모지, 국기. 이 앞에서 끊으면 글자가 깨진다."""
    if not 0 < at < len(text):
        return False
    letter = text[at]
    if letter <= "\u02ff":
        return text[at - 1] == "\u200d"
    if _flag(letter):           # 국기는 글자 둘씩이다
        before = at
        while before and _flag(text[before - 1]):
            before -= 1
        return (at - before) % 2 == 1
    return unicodedata.category(letter)[0] == "M" or "\u1160" <= letter <= "\u11ff" or "\U0001f3fb" <= letter <= "\U0001f3ff" \
        or letter == "\u200d" or text[at - 1] == "\u200d" or "\U000e0020" <= letter <= "\U000e007f"


def _flag(letter: str) -> bool:
    return "\U0001f1e6" <= letter <= "\U0001f1ff"


def whole_letters(text: str, marks: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """그릴 자리: 표시가 글자의 가운데에서 끝나면 그 글자까지 넣는다."""
    out = []
    for start, size in marks:
        while _clings(text, start + size):
            size += 1
        out.append((start, size))
    return joined_marks(out)


@lru_cache(maxsize=4096)
def _joins(letter: str) -> bool:
    """정규화하면 앞의 글자와 합쳐질 수 있다: 결합 기호, 조합형의 중성과 받침, 그것으로 풀리는 글자(호환 자모 "ㅏ", 반각 탁점 "ﾞ")."""
    first = unicodedata.normalize("NFKD", letter)[0]
    return unicodedata.category(first)[0] == "M" or "\u1160" <= first <= "\u11ff" or first == "\U00016d67"       # 키라트 라이의 모음은 글자(Lo)다


class Written:
    """원문에서 find_words와 같은 규칙으로 찾는다. 색인은 글을 정규화해 담으므로(search_text.normalized) 원문이 조합형이거나 전각이면 정규화한 글에서만
    찾고, 그 글자가 나온 원문의 자리로 되돌린다. 원문에서 따로 또 찾지 않는다: 숨은 글자로 이어진 "st\u00adart"에서 "art"가 따로 나온다."""

    def __init__(self, text: str):
        self.text = text
        self._begins: list[int] | None = None
        if not search_text.is_normalized(text):
            self.text, self._begins, self._ends = _spread(text)

    def find(self, words: list[str]) -> list[tuple[int, int]]:
        return self._back(_scan(_patterns(_asked(tuple(words))), self.text))

    def each(self, words: list[str], found: list[tuple[int, int]]) -> list[Iterator[int]]:
        """단어마다, 그것이 든 자리가 `found`(차례대로)의 몇 번째인지. 한도까지만 쓰므로 그때그때 찾는다."""
        starts = [start for start, _ in found]

        def places(pattern: re.Pattern) -> Iterator[int]:
            for match in pattern.finditer(self.text):
                at = match.start() if self._begins is None else self._begins[match.start()]
                number = bisect_right(starts, at) - 1
                if number >= 0 and at < sum(found[number]):
                    yield number

        return [places(pattern) for pattern in _patterns(_asked(tuple(words))).each]

    def _back(self, found: list[tuple[int, int]]) -> list[tuple[int, int]]:
        if self._begins is None:
            return found
        begins, ends = self._begins, self._ends
        return joined_marks([(begins[start], ends[start + size - 1] - begins[start]) for start, size in found])


@lru_cache(maxsize=64)
def _asked(words: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(word for word in (search_text.normalized(word).strip() for word in words) if word)


def _spread(text: str) -> tuple[str, list[int], list[int]]:
    """(정규화한 글, 그 글자마다 나온 원문의 시작, 끝). 글자 하나씩이 아니라 서로 합쳐질 수 있는 덩어리로 정규화한다: "ㄱㅏ"는 둘이 모여 "가"다."""
    out, begins, ends, seen = [], [], [], {}
    at = 0
    for word in re.split("([ \n]+)", text):         # 빈칸 너머와는 합쳐지지 않는다. 바뀔 것이 없는 낱말은 통째로 넘어간다
        if search_text.is_normalized(word):
            out.append(word)
            begins += range(at, at + len(word))
            ends += range(at + 1, at + len(word) + 1)
            at += len(word)
            continue
        stop = at + len(word)
        while at < stop:
            end = at + 1
            while end < stop and text[end] > "\u02ff" and _joins(text[end]):
                end += 1
            piece = text[at:end]
            if piece not in seen:
                seen[piece] = search_text.normalized(piece)
            out.append(seen[piece])
            begins += [at] * len(seen[piece])
            ends += [end] * len(seen[piece])
            at = end
    return "".join(out), begins, ends


def find_written(text: str, words: list[str]) -> list[tuple[int, int]]:
    return Written(text).find(words)


def in_turn(each: list[Iterator[int]]) -> Iterator[int]:
    """한도까지만 칠할 때의 차례: 단어마다 하나씩 돌아가며. 흔한 단어 하나가 한도를 다 써서 다른 단어가 통째로 빠지지 않는다."""
    seen: set[int] = set()
    while each:
        left = []
        for queue in each:
            if (number := next((n for n in queue if n not in seen), None)) is not None:
                seen.add(number)
                left.append(queue)
                yield number
        each = left


def some_of(written: Written, words: list[str], found: list[tuple[int, int]], limit: int) -> list[tuple[int, int]]:
    """`found`에서 많아야 limit개, 글의 차례대로. 단어가 여럿이면 나눠 쓴다."""
    if len(found) <= limit:
        return found
    return [found[number] for number in sorted(islice(in_turn(written.each(words, found)), limit))]


def paint_strip(painter: QPainter, rect: QRect, moments: list[Moment], duration: float, colors: look.Look,
                chosen: bool = False) -> None:
    """시간 막대: 나온 구간을 실제 길이로 칠하고, 짧은 구간도 보이게 최소 폭을 둔다."""
    painter.fillRect(rect, QColor(colors.chosen_strip if chosen else colors.strip))
    if colors.strip_edge:
        painter.setPen(QColor(colors.chosen_line if chosen else colors.strip_edge))
        look.frame(painter, rect)
    for start, end in spans(moments, duration, rect.width()):
        painter.fillRect(QRect(rect.x() + start, rect.y(), end - start, rect.height()), QColor(colors.found))


def spans(moments: list[Moment], duration: float, width: int) -> list[tuple[int, int]]:
    """막대 안에서 각 구간의 (왼쪽, 오른쪽) px. 표시가 막대 밖으로 나가지 않는다."""
    length = max(duration, max((m.end for m in moments), default=0.0), 0.001)
    out = []
    for moment in moments:
        left = min(round(moment.start / length * width), max(0, width - look.MARK))
        out.append((left, min(width, max(left + look.MARK, round(moment.end / length * width)))))
    return out


def pressed(moments: list[Moment], duration: float, width: int, x: int) -> int:
    """막대의 `x`를 누르면 갈 순간의 번호, 없으면 -1. 표시는 짧아도 보이게 넓혀 그리므로(spans) 촘촘하면 서로 겹친다: 누른 자리의 시각이 든 순간이
    먼저이고, 없으면 그 시각에 가장 가까운 것이다. 그리는 것과 같은 눈금을 쓴다."""
    length = max(duration, max((m.end for m in moments), default=0.0), 0.001)
    time = x / max(1, width) * length
    near = [(max(m.start - time, time - m.end, 0.0), abs(m.start - time), i) for i, (m, (left, right)) in enumerate(zip(moments, spans(moments, duration, width)))
            if left - 6 <= x <= right + 6]
    return min(near)[2] if near else -1


def cover(pixmap: QPixmap, size: QSize, ratio: float) -> QPixmap:
    """칸을 채우게 줄이고 넘치는 쪽을 자른다."""
    want = QSize(round(size.width() * ratio), round(size.height() * ratio))
    scaled = pixmap.scaled(want, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    out = scaled.copy((scaled.width() - want.width()) // 2, (scaled.height() - want.height()) // 2, want.width(), want.height())
    out.setDevicePixelRatio(ratio)
    return out


def fit(text: str, marks: list[tuple[int, int]], plain: QFontMetrics, bold: QFontMetrics, width: int, lead: int | None = None) -> list[tuple[str, bool, int]]:
    """width에 들어가게 줄여 그릴 조각들 (글, 찾은 말인가, 폭). 찾은 말은 굵어 폭이 다르므로 조각마다 그릴 글꼴로 잰다. 폭의 합은 width를 넘지 않는다.

    다 들어가면 줄이지 않는다. 넘치면 `lead`(글의 자리, 없으면 첫 일치)에 있는 찾은 말이 보이게 앞을 줄이고, 그다음 뒤를 줄인다. 줄임표는 찾은 말이 아니다."""
    marks = whole_letters(text, marks)

    def measured(piece: str, found: bool) -> tuple[str, bool, int]:
        return piece, found, bold.horizontalAdvance(piece) + 2 * BESIDE_FOUND if found else plain.horizontalAdvance(piece)

    def pieces(begin: int, end: int) -> list[tuple[str, bool, int]]:
        out, at = [], begin
        for start, size in [*marks, (len(text), 0)]:
            start, stop = min(max(start, begin), end), min(max(start + size, begin), end)
            out += [(text[at:start], False), (text[start:stop], True)]
            at = max(at, stop)
        return [measured(piece, found) for piece, found in out if piece]

    def wide(some: list[tuple[str, bool, int]]) -> int:
        return sum(size for _, _, size in some)

    out = pieces(0, len(text))
    if wide(out) <= width:
        return out
    dots = measured("…", False)
    if dots[2] > width:
        return []
    start, end = next(((at, at + size) for at, size in marks if lead is None or lead < at + size), (0, 0))
    room = width - (dots[2] if end < len(text) else 0)           # 뒤가 남으면 그 줄임표까지
    if wide(pieces(0, end)) > room:
        cut = start
        for before in (12, 6, 3, 0):
            cut = max(0, start - before)
            while cut < start and _clings(text, cut):
                cut += 1
            if cut and dots[2] + wide(pieces(cut, end)) <= room:
                break
        out = [dots, *pieces(cut, len(text))] if cut else out
        if wide(out) <= width:
            return out
    x = 0
    for number, (piece, found, size) in enumerate(out):
        if x + size + dots[2] > width:            # 여기서 끊는다
            count = _letters_in(piece, bold if found else plain, width - x - dots[2] - (2 * BESIDE_FOUND if found else 0))
            kept = [*out[:number], *([measured(piece[:count], found)] if count else [])]
            return [dots] if kept in ([], [dots]) else [*kept, dots]
        x += size
    return out


def _letters_in(piece: str, metrics: QFontMetrics, room: int) -> int:
    """room에 들어가는 앞부분의 글자 수. 글자의 가운데에서 끊지 않는다."""
    low, high = 0, len(piece)
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if metrics.horizontalAdvance(piece[:middle]) <= room else (low, middle - 1)
    while low and (_clings(piece, low) or metrics.horizontalAdvance(piece[:low]) > room):
        low -= 1
    return low


def badge_font(text: str, width: int) -> QFont:
    """작은 그림의 칸에 쓰는 글자(DOCX, HWPX). 칸은 그림에 맞춘 크기라, 글자가 커져 넘치면 들어갈 만큼만 줄인다."""
    font = look.font(look.SMALL)
    while font.pixelSize() > 8 and QFontMetrics(font).horizontalAdvance(text) > width:
        font.setPixelSize(font.pixelSize() - 1)
    return font


def _marked_line(painter: QPainter, rect: QRect, row: Row, color: str, colors: look.Look, chosen: bool) -> None:
    found_ground, found_ink = colors.found, colors.found_ink
    if chosen and found_ground == colors.chosen:       # 고대비: 고른 줄의 배경과 같은 색이라 뒤집는다
        found_ground, found_ink = colors.chosen_ink, colors.chosen
    plain = painter.font()
    metrics = QFontMetrics(plain)
    if row.detail_is_path or not row.marks:
        painter.setPen(QColor(color))
        mode = Qt.TextElideMode.ElideMiddle if row.detail_is_path else Qt.TextElideMode.ElideRight
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(row.detail, mode, rect.width()))
        return
    painter.save()
    painter.setClipRect(rect)
    bold = QFont(plain)
    bold.setBold(True)
    x, base = rect.x(), rect.center().y() + (metrics.ascent() - metrics.descent()) // 2 + 1
    for piece, found, width in fit(row.detail, row.marks, metrics, QFontMetrics(bold), rect.width(), row.lead):
        if found:
            box = QRect(x, rect.center().y() - metrics.height() // 2, width, metrics.height() + 1)
            painter.fillRect(box, QColor(found_ground))
            if colors.found_line:       # 고대비에서는 밑줄도. 글꼴의 밑줄은 바탕 밖으로 나가 고른 줄의 색에 묻히기도 해, 바탕 안에 직접 긋는다
                thick = look.px(1)
                painter.fillRect(QRect(x + BESIDE_FOUND, min(base + 2, box.bottom() + 1 - thick), width - 2 * BESIDE_FOUND, thick), QColor(found_ink))
        painter.setFont(bold if found else plain)
        painter.setPen(QColor(found_ink if found else color))
        painter.drawText(x + (BESIDE_FOUND if found else 0), base, piece)
        x += width
    painter.restore()


class _Delegate(QStyledItemDelegate):
    """고른 줄은 배경으로, 고르기 전에 Enter로 열릴 줄은 왼쪽의 짧은 선으로 보인다."""

    def __init__(self, view: "ResultList"):
        super().__init__(view)
        self.view = view

    def _box(self, painter: QPainter, rect: QRect, row: Row, colors: look.Look, chosen: bool) -> None:
        if row.thumb is not None:
            ratio = painter.device().devicePixelRatioF()
            painter.drawPixmap(rect.topLeft(), cover(row.thumb, rect.size(), ratio))
            return
        painter.setPen(QColor(colors.chosen_line if chosen else colors.line))
        look.frame(painter, rect)
        painter.setPen(QColor(colors.chosen_ink if chosen else colors.sub))
        font = badge_font(row.badge, rect.width() - 6)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, QFontMetrics(font).elidedText(row.badge, Qt.TextElideMode.ElideRight, rect.width() - 6))


def short_place(metrics: QFontMetrics, place: str, width: int) -> str:
    """좁은 칸에 적을 자리. 시트와 슬라이드의 이름이 길면 이름만 줄이고 "(숨김)"과 "(메모)"는 남긴다: 파일을 열어도 바로 보이지 않는 곳이다."""
    marks = ASIDE.search(place)
    if marks is None or metrics.horizontalAdvance(place) <= width:
        return metrics.elidedText(place, Qt.TextElideMode.ElideRight, width)
    name, end = place[:marks.start()], marks.group()
    left = width - metrics.horizontalAdvance(end)
    shown = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, left)
    return shown + end if left > 0 and shown not in ("", "…") else metrics.elidedText(end.strip(), Qt.TextElideMode.ElideRight, width)


class _ListDelegate(_Delegate):
    def sizeHint(self, _option, index):  # noqa: N802
        row = index.data(ROW)
        return QSize(100, look.row_height(look.HEAD if index.data(INDEX) < 0 else look.ROW_SAID if row is not None and row.at else look.ROW))

    def paint(self, painter, option, index):
        row, number, colors = index.data(ROW), index.data(INDEX), self.view.colors
        if row is None:
            return
        rect = option.rect
        current = index.row() == self.view.currentRow()
        chosen = current and self.view.touched and number != HEAD
        painter.save()
        ink = colors.chosen_ink if chosen else colors.ink
        sub = colors.chosen_ink if chosen else colors.sub
        if chosen:
            painter.fillRect(rect, QColor(colors.chosen))
        elif current and number != HEAD:
            painter.fillRect(QRect(rect.x(), rect.y() + 10, 2, rect.height() - 21), QColor(colors.ink))
        if not chosen:
            painter.fillRect(QRect(rect.x(), rect.bottom(), rect.width(), 1), QColor(colors.line))
        inside = rect.adjusted(look.PAD, 0, -look.PAD, -1)
        if number < 0:
            painter.setFont(look.font(look.SMALL))
            painter.setPen(QColor(sub if number == HEAD else ink))
            painter.drawText(inside, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row.title)
            painter.restore()
            return
        width, height = look.THUMB
        self._box(painter, QRect(inside.x(), inside.y() + (inside.height() - height) // 2, width, height), row, colors, chosen)
        text = inside.adjusted(width + look.GAP, 9, 0, -9)
        top = QRect(text.x(), text.y(), text.width(), text.height() // (3 if row.at else 2))
        painter.setFont(look.font())
        metrics = QFontMetrics(look.font())
        place = row.side
        if metrics.horizontalAdvance(place) > top.width() * 0.4:      # 좁으면 위치만: 파일 이름이 먼저다
            place = row.held or (row.place if ASIDE.search(row.place) else place.rsplit(" · ", 1)[-1])
        right = min(metrics.horizontalAdvance(place) + 1, top.width() // 2) if place else 0
        if right:
            painter.setPen(QColor(sub))
            painter.drawText(top, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, short_place(metrics, place, right))
        bold = look.font(bold=True)
        painter.setFont(bold)
        painter.setPen(QColor(ink))
        painter.drawText(top, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, QFontMetrics(bold).elidedText(
            row.title, Qt.TextElideMode.ElideMiddle, top.width() - (right + 10 if right else 0)))
        painter.setFont(look.font())
        if row.at:
            said = top.translated(0, top.height())
            painter.setPen(QColor(sub))
            painter.drawText(said, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, row.at)
            _marked_line(painter, said.adjusted(metrics.horizontalAdvance(row.at) + 8, 0, 0, 0), row, ink, colors, chosen)
            top = said
        bottom = QRect(text.x(), top.bottom() + 1, text.width(), text.bottom() - top.bottom())
        if row.moments:
            paint_strip(painter, QRect(bottom.x(), bottom.y() + (bottom.height() - look.STRIP) // 2 + 1, bottom.width(), look.STRIP),
                        row.moments, row.duration, colors, chosen)
        else:
            _marked_line(painter, bottom, row, sub, colors, chosen)
        painter.restore()


class _TileDelegate(_Delegate):
    def sizeHint(self, _option, _index):  # noqa: N802
        return QSize(*look.tile())

    def paint(self, painter, option, index):
        row, colors = index.data(ROW), self.view.colors
        if row is None:
            return
        chosen = index.row() == self.view.currentRow() and self.view.touched
        painter.save()
        cell = option.rect.adjusted(4, 4, -4, -4)
        if chosen:
            painter.fillRect(cell, QColor(colors.chosen))
        elif index.row() == self.view.currentRow():
            painter.fillRect(QRect(cell.x(), cell.y() + 8, 2, look.TILE_PICTURE[1]), QColor(colors.ink))
        width, height = look.TILE_PICTURE
        picture = QRect(cell.x() + (cell.width() - width) // 2, cell.y() + 8, width, height)
        self._box(painter, picture, row, colors, chosen)
        if row.moments:
            paint_strip(painter, QRect(picture.x(), picture.bottom() - look.STRIP // 2 + 1, width, look.STRIP // 2),
                        row.moments, row.duration, colors, chosen)
        name, line = look.font(bold=True), look.font(look.SMALL)
        first = QRect(picture.x(), picture.bottom() + 5, width, look.tile_line())
        painter.setFont(name)
        painter.setPen(QColor(colors.chosen_ink if chosen else colors.ink))
        painter.drawText(first, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(name).elidedText(row.title, Qt.TextElideMode.ElideMiddle, width))
        painter.setFont(line)
        painter.setPen(QColor(colors.chosen_ink if chosen else colors.sub))
        painter.drawText(first.translated(0, look.tile_line()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         short_place(QFontMetrics(line), row.side or row.badge, width))
        painter.restore()


def held_enter(event) -> bool:
    """Enter를 누르고 있어 되풀이되는 입력. 누르는 사이 새 결과가 오면 보지도 않은 파일이 열리므로 버린다."""
    return event.isAutoRepeat() and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)


class ResultList(QListWidget):
    """touched: 사용자가 이 결과에서 줄을 고른 적이 있다. 검색 결과가 저절로 뜬 것만으로는 고른 것이 아니다."""

    picked = Signal()         # 사용자가 눌렀거나 키로 옮겼다
    stepped = Signal(int)     # 목록에서 ↑↓: 검색 칸의 ↑↓와 같은 길로 보낸다

    def __init__(self, tiles: bool = False):
        super().__init__()
        self.colors = look.LIGHT
        self.touched = False
        self._scale = look.text_scale()
        self.note = ""            # 비었을 때 그 자리에 보일 안내
        self._room = (0, 0)       # 고른 줄을 그 자리에 두려고 목록의 위아래에 더 둔 빈 곳(px) (keep_at)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(False)
        if tiles:
            self.setViewMode(QListWidget.ViewMode.IconMode)
            self.setResizeMode(QListWidget.ResizeMode.Adjust)
            self.setMovement(QListWidget.Movement.Static)
            self.setGridSize(QSize(*look.tile()))
        self.setItemDelegate(_TileDelegate(self) if tiles else _ListDelegate(self))
        self.itemClicked.connect(lambda item: item.data(INDEX) != HEAD and self.picked.emit())

    def add(self, row: Row, index: int, tip: str = "") -> QListWidgetItem:
        item = QListWidgetItem()
        item.setData(INDEX, index)
        item.setData(ROW, row)
        # 화면 읽기 프로그램에 읽어 줄 글
        item.setData(Qt.ItemDataRole.AccessibleTextRole,
                     ", ".join(t for t in (row.title, row.badge, row.side, f"{row.at} {row.detail}".strip()) if t))
        if tip:
            item.setToolTip(tip)
        if index == HEAD:
            item.setFlags(Qt.ItemFlag.NoItemFlags)      # 고를 수 없는 줄
        self.addItem(item)
        return item

    def keep_at(self, item: QListWidgetItem, top: int) -> None:
        """다시 그린 목록에서 이 줄을 화면의 `top`(px)에 둔다. 목록이 짧아져 거기까지 옮길 수 없으면 모자란 만큼 빈 곳을 둔다."""
        self.doItemsLayout()
        bar = self.verticalScrollBar()
        value = bar.value() + self.visualItemRect(item).top() - top
        self._room = (max(0, -value), max(0, value - bar.maximum()))
        self.updateGeometries()
        bar.setValue(value)

    def updateGeometries(self):  # noqa: N802
        bar = self.verticalScrollBar()
        value = bar.value()
        super().updateGeometries()
        if any(self._room):
            bar.setRange(-self._room[0], bar.maximum() + self._room[1])
            bar.setValue(value)

    def clear(self) -> None:
        self._room = (0, 0)
        super().clear()

    def scrollToTop(self) -> None:  # noqa: N802
        self._room = (0, 0)
        self.updateGeometries()
        super().scrollToTop()

    def say(self, note: str) -> None:
        if note != self.note:
            self.note = note
            self.setAccessibleDescription(note)
            self.viewport().update()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.note and not self.count():
            painter = QPainter(self.viewport())
            painter.setFont(look.font())
            painter.setPen(QColor(self.colors.sub))
            painter.drawText(self.viewport().rect().adjusted(look.PAD, 12, -look.PAD, -12), Qt.TextFlag.TextWordWrap, self.note)

    def paint_with(self, colors: look.Look, touched: bool) -> None:
        self.colors, self.touched = colors, touched
        if self._scale != look.text_scale():         # Windows의 텍스트 크기가 바뀌었다: 줄의 높이를 다시 잰다
            self._scale = look.text_scale()
            if self.viewMode() == QListWidget.ViewMode.IconMode:
                self.setGridSize(QSize(*look.tile()))
            self.scheduleDelayedItemsLayout()
        self.viewport().update()

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        if held_enter(event):
            return
        if self.viewMode() == QListWidget.ViewMode.ListMode and key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.stepped.emit(1 if key == Qt.Key.Key_Down else -1)
            return
        moves = key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home,
                        Qt.Key.Key_End, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown)
        before = self.currentRow()
        super().keyPressEvent(event)
        if moves and self.currentRow() != before:
            self.picked.emit()


def badge(path: str, kind: str) -> str:
    if kind == "folder":
        return "폴더"
    ext = Path(path).suffix.lstrip(".").upper()
    return ext if 0 < len(ext) <= 5 else "파일"


