"""미리보기의 시간 막대 아래에 받아쓴 문장을 한 줄씩 보인다. 왼쪽 좁은 칸에 시각, 오른쪽에 문장, 사이에 얇은 선 하나.

문장이 수천 개여도 멈추지 않게, 보이는 줄만 정확히 재고 나머지는 어림잡아 두었다가 조금씩 잰다(5,000문장을 한 번에 재면 빠른 PC에서도
0.2초쯤 걸린다. 찾은 말이 든 문장은 굵은 글꼴까지 재어 더 걸린다). 다 재는 동안에도 지금 보고 있는 줄은 제자리에 있다.
"""

from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextCharFormat, QTextLayout, QTextOption
from PySide6.QtWidgets import QAbstractScrollArea, QFrame, QSizePolicy

from . import look
from .results import clock, find_written, whole_letters

ABOVE, BELOW = 7, 8       # 줄의 위아래 여백 (아래는 선 1px 포함)
SLICE = 0.007             # 한 번에 재는 시간 (초). 찾은 말이 든 줄은 오래 걸려 줄 수로는 나눌 수 없다
TOGETHER = 64             # 한 번에 찾는 문장 수
NOTHING = ([], [])
AFTER = 1.5               # 문장이 끝나고 이만큼은 아직 그 문장으로 본다


def utf16(text: str, found: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Qt의 글자 위치는 UTF-16 기준이다: 그림 문자가 있으면 파이썬의 위치와 어긋난다."""
    if not found or len(text.encode("utf-16-le", "surrogatepass")) == 2 * len(text):
        return found
    out, before, seen = [], 0, 0          # 차례대로이므로 앞에서 센 것에 이어 센다
    for start, size in found:
        before += len(text[seen:start].encode("utf-16-le", "surrogatepass")) // 2
        long = len(text[start:start + size].encode("utf-16-le", "surrogatepass")) // 2
        out.append((before, long))
        before, seen = before + long, start + size
    return out


class SentenceList(QAbstractScrollArea):
    chosen = Signal(float)        # 누른 문장의 시작 (초)

    def __init__(self):
        super().__init__()
        self.colors = look.LIGHT
        self.lines: list[tuple[float, float, str]] = []
        self.words: list[str] = []
        self.current = -1         # 지금 말하는 문장
        self.cursor = -1          # 키보드로 고른 문장
        self._found: dict[int, tuple[list[tuple[int, int]], list[str]]] = {}        # 문장마다 찾은 말의 자리(UTF-16)와 글. 폭을 바꿔도 그대로다
        self._wider: dict[str, float] = {}                        # 찾은 말이 굵어지면 늘어나는 폭
        self._starts = np.zeros(0)
        self._heights = np.zeros(0, np.int64)
        self._known = np.zeros(0, bool)
        self._tops = np.zeros(1, np.int64)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(110)
        self.setAccessibleName("말한 내용")
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self._later = QTimer(self)
        self._later.setInterval(0)
        self._later.timeout.connect(self._measure_some)

    # 내용

    def show_lines(self, lines: list[tuple[float, float, str]], words: list[str], at: float) -> None:
        if lines and list(lines) == self.lines:       # 같은 글: 읽던 자리를 그대로 둔다
            if self.words != list(words):             # 찾은 말은 굵어 폭이 다르다
                self.words = list(words)
                self._found.clear()
                self._forget_sizes()
            self.set_position(at)
            self.viewport().update()
            return
        self.lines, self.words = list(lines), list(words)
        self._found.clear()
        self._starts = np.array([line[0] for line in self.lines])
        self.current = self.cursor = -1
        self._forget_sizes()
        self.verticalScrollBar().setValue(0)
        self.set_position(at)
        if self.current >= 0:
            self._reveal(self.current)
        self.viewport().update()

    def clear(self) -> None:
        if self.lines:
            self.show_lines([], [], 0.0)

    def line_at(self, seconds: float) -> int:
        """그때 말하고 있는 문장의 번호, 쉬는 동안이면 -1. 재생기가 문장의 조금 앞에서 멈출 수 있어 0.3초는 봐준다."""
        row = int(np.searchsorted(self._starts, seconds + 0.3, "right")) - 1
        return row if row >= 0 and seconds <= self.lines[row][1] + AFTER else -1

    def set_position(self, seconds: float, jump: bool = False) -> None:
        """jump: 사용자가 그 순간으로 옮겼다. 어디를 보고 있었든 그 문장을 보인다."""
        row = self.line_at(seconds)
        if row == self.current:
            if jump and row >= 0:
                self._reveal(row, only_if_hidden=True)
            return
        before, self.current = self.current, row
        # 재생을 따라간다. 사용자가 넘겨서 다른 곳을 읽고 있으면(바로 앞 문장이 화면 밖) 그대로 둔다.
        if row >= 0 and (jump or self._visible(before if before >= 0 else max(0, row - 1))):
            self._reveal(row, only_if_hidden=True)
        self.setAccessibleDescription(f"{clock(self.lines[row][0])} {self.lines[row][2]}" if row >= 0 else "")
        self.viewport().update()

    def paint_with(self, colors: look.Look) -> None:
        self.colors = colors
        self._forget_sizes()
        self.viewport().update()

    # 재기

    def _time_width(self) -> int:
        longest = clock(self.lines[-1][0]) if self.lines else "0:00"
        return max(38, QFontMetrics(look.font(look.SMALL, bold=True)).horizontalAdvance(longest) + 2)

    def _text_width(self) -> int:
        return max(60, self.viewport().width() - 2 * look.PAD - self._time_width() - look.GAP)

    def _marks(self, row: int) -> tuple[list[tuple[int, int]], list[str]]:
        if row not in self._found:           # 이웃한 문장과 함께 찾는다: 하나씩 찾으면 여는 시간이 10%쯤 는다
            rows = range(row - row % TOGETHER, min(len(self.lines), row - row % TOGETHER + TOGETHER))
            texts = [self.lines[one][2] for one in rows]
            whole = "\n".join(texts)
            found, at, begin = whole_letters(whole, find_written(whole, self.words)), 0, 0
            for one, text in zip(rows, texts):
                mine = []
                while at < len(found) and found[at][0] < begin + len(text):
                    mine.append((found[at][0] - begin, found[at][1]))
                    at += 1
                self._found[one] = (utf16(text, mine), [text[start:start + size] for start, size in mine]) if mine else NOTHING
                begin += len(text) + 1
        return self._found[row]

    def _layout(self, row: int, chosen: bool = False) -> QTextLayout:
        """그릴 문장. 찾은 말은 굵어 줄이 바뀌기도 한다."""
        ranges = []
        if found := self._marks(row)[0]:
            ground, ink = self.colors.found, self.colors.found_ink
            if chosen and ground == self.colors.chosen:        # 고대비: 고른 줄의 배경과 같은 색이라 뒤집는다
                ground, ink = self.colors.chosen_ink, self.colors.chosen
            style = QTextCharFormat()
            style.setBackground(QColor(ground))
            style.setForeground(QColor(ink))
            style.setFontWeight(QFont.Weight.Bold)
            style.setFontUnderline(bool(self.colors.found_line))
            for start, size in found:
                part = QTextLayout.FormatRange()
                part.start, part.length, part.format = start, size, style
                ranges.append(part)
        return self._laid(self.lines[row][2], self._text_width(), ranges)

    @staticmethod
    def _laid(text: str, width: float, ranges: list[QTextLayout.FormatRange]) -> QTextLayout:
        layout = QTextLayout(text, look.font())
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(option)
        if ranges:
            layout.setFormats(ranges)
        layout.beginLayout()
        y = 0.0
        while (line := layout.createLine()).isValid():
            line.setLineWidth(width)
            line.setPosition(QPointF(0, y))
            y += line.height() + 2
        layout.endLayout()
        return layout

    def _height(self, row: int) -> int:
        """그릴 때의 높이. 찾은 말이 든 문장도 보통 글꼴로 먼저 놓아 본다(굵게 놓는 것의 반이 걸린다): 줄마다 남은 자리가 굵어져 늘어나는 폭보다 넓으면
        줄이 바뀌는 곳도 높이도 같다."""
        layout, (found, words) = self._laid(self.lines[row][2], self._text_width(), []), self._marks(row)
        if found and not self._same_lines(layout, found, [self._widening(word) for word in words]):
            layout = self._layout(row)
        return self._height_of(layout)

    @staticmethod
    def _same_lines(layout: QTextLayout, found: list[tuple[int, int]], wider: list[float]) -> bool:
        every = sum(wider) + 2          # 2: 굵은 글과 보통 글이 만나는 곳의 자간
        for number in range(layout.lineCount()):
            line = layout.lineAt(number)
            if line.naturalTextWidth() + every <= line.width():
                continue
            start = line.textStart()
            end = start + line.textLength()
            more = sum(extra for (at, size), extra in zip(found, wider) if at < end and start < at + size)
            if more and line.naturalTextWidth() + more + 2 > line.width():
                return False
        return True

    def _widening(self, word: str) -> float:
        """이 말이 굵어지면 늘어나는 폭. 좁아지거나 줄의 높이가 달라지는 글꼴이면 무한대: 굵게 놓아 보아야 안다."""
        if word not in self._wider:
            style, part = QTextCharFormat(), QTextLayout.FormatRange()
            style.setFontWeight(QFont.Weight.Bold)
            part.start, part.length, part.format = 0, len(word.encode("utf-16-le", "surrogatepass")) // 2, style
            layouts = [self._laid(word, 1e6, ranges) for ranges in ([], [part])]          # 줄은 배치가 살아 있는 동안만 읽을 수 있다
            plain, bold = (layout.lineAt(0) for layout in layouts)
            more = bold.naturalTextWidth() - plain.naturalTextWidth()
            self._wider[word] = more if more >= 0 and bold.ascent() == plain.ascent() and bold.descent() == plain.descent() else float("inf")
        return self._wider[word]

    @staticmethod
    def _height_of(layout: QTextLayout) -> int:
        last = layout.lineAt(layout.lineCount() - 1)
        return round(last.y() + last.height()) + ABOVE + BELOW if layout.lineCount() else 30

    def _forget_sizes(self) -> None:
        """폭이나 글꼴이 바뀌었다: 글자 수로 어림잡고 다시 잰다."""
        self._wider.clear()
        metrics = QFontMetrics(look.font())
        each = max(1, metrics.horizontalAdvance("가나다라 마바사 ") / 9)
        per_line = max(4.0, self._text_width() / each)
        letters = np.array([len(line[2]) for line in self.lines], np.float64)
        rows = np.maximum(1, np.ceil(letters / per_line))
        self._heights = (rows * (metrics.height() + 2) + ABOVE + BELOW).astype(np.int64)
        self._known = np.zeros(len(self.lines), bool)
        self._retop()
        if self.lines:
            self._later.start()

    def _retop(self) -> None:
        """높이가 바뀐 뒤 자리를 다시 매긴다. 맨 위에 보이던 줄은 그 자리에 둔다."""
        bar = self.verticalScrollBar()
        top = self._row_at(bar.value()) if len(self._tops) == len(self._heights) + 1 else -1
        inside = bar.value() - int(self._tops[top]) if top >= 0 else 0
        self._tops = np.concatenate([[0], np.cumsum(self._heights)]).astype(np.int64)
        page = self.viewport().height()
        bar.setPageStep(page)
        bar.setSingleStep(40)
        bar.setRange(0, max(0, int(self._tops[-1]) - page))
        if top >= 0:
            bar.setValue(int(self._tops[top]) + min(inside, int(self._heights[top]) - 1))

    def _measure(self, rows, until: float = float("inf")) -> bool:
        """`until`(time.perf_counter)이 되면 나머지는 두고 멈춘다. 적어도 한 줄은 잰다."""
        changed = False
        for row in rows:
            if not self._known[row]:
                height = self._height(row)
                changed |= height != self._heights[row]
                self._heights[row], self._known[row] = height, True
                if time.perf_counter() >= until:
                    break
        return changed

    def _measure_some(self) -> None:
        rows = np.flatnonzero(~self._known)
        if not len(rows):
            self._later.stop()
        elif self.isVisible() and self._measure(rows, time.perf_counter() + SLICE):
            self._retop()
            self.viewport().update()

    # 자리

    def _row_at(self, y: int) -> int:
        """내용의 위에서 y px에 있는 줄. 없으면 -1."""
        if not len(self._heights) or y < 0 or y >= self._tops[-1]:
            return -1
        return int(np.searchsorted(self._tops, y, "right")) - 1

    def _shown(self) -> range:
        """지금 화면에 걸친 줄들. 아직 재지 않은 줄은 여기서 잰다."""
        for _ in range(4):
            top = self.verticalScrollBar().value()
            first = max(0, self._row_at(top))
            last = self._row_at(top + self.viewport().height() - 1)
            rows = range(first, (last if last >= 0 else len(self.lines) - 1) + 1)
            if not self._measure(rows):
                break
            self._retop()
        return rows

    def _visible(self, row: int) -> bool:
        top = self.verticalScrollBar().value()
        return self._tops[row + 1] > top and self._tops[row] < top + self.viewport().height()

    def _reveal(self, row: int, only_if_hidden: bool = False) -> None:
        """그 줄을 위에서 삼분의 일쯤에. 다 보이면 움직이지 않을 수 있다."""
        self._measure(range(max(0, row - 30), min(len(self.lines), row + 30)))
        self._retop()
        bar, page = self.verticalScrollBar(), self.viewport().height()
        if only_if_hidden and bar.value() <= self._tops[row] and self._tops[row + 1] <= bar.value() + page:
            return
        bar.setValue(int(self._tops[row]) - page // 3)

    # 그리기

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self.viewport())
        colors, width = self.colors, self.viewport().width()
        painter.fillRect(self.viewport().rect(), QColor(colors.ground))
        if not self.lines:
            return
        rows, top, times = self._shown(), self.verticalScrollBar().value(), self._time_width()
        line_height = QFontMetrics(look.font()).height()
        for row in rows:
            rect = QRect(0, int(self._tops[row]) - top, width, int(self._heights[row]))
            now = row == self.current
            if now:
                painter.fillRect(rect, QColor(colors.chosen))
            else:
                painter.fillRect(QRect(0, rect.bottom(), width, 1), QColor(colors.line))
            if row == self.cursor and self.hasFocus():
                painter.setPen(QColor(colors.chosen_ink if now else colors.ink))
                painter.drawRect(rect.adjusted(1, 1, -2, -3))
            painter.setFont(look.font(look.SMALL, bold=now))
            painter.setPen(QColor(colors.chosen_ink if now else colors.sub))
            painter.drawText(QRect(look.PAD, rect.y() + ABOVE, times, line_height),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, clock(self.lines[row][0]))
            painter.setPen(QColor(colors.chosen_ink if now else colors.ink))
            self._layout(row, chosen=now).draw(
                painter, QPointF(look.PAD + times + look.GAP, rect.y() + ABOVE), [], QRectF())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._forget_sizes()
        else:
            self._retop()

    def scrollContentsBy(self, _dx: int, _dy: int) -> None:  # noqa: N802
        self.viewport().update()

    # 사용자가 하는 것

    def _go(self, row: int) -> None:
        self.cursor = row
        self.chosen.emit(self.lines[row][0])
        self.viewport().update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.viewport().rect().contains(event.position().toPoint()):
            row = self._row_at(round(event.position().y()) + self.verticalScrollBar().value())
            if row >= 0:
                self._go(row)

    def keyPressEvent(self, event):  # noqa: N802
        """↑↓로 문장을 고르고 Enter나 Space로 그 순간으로 간다."""
        key, last = event.key(), len(self.lines) - 1
        at = self.cursor if self.cursor >= 0 else self.current
        moves = {Qt.Key.Key_Down: at + 1, Qt.Key.Key_Up: at - 1, Qt.Key.Key_Home: 0, Qt.Key.Key_End: last}
        if last >= 0 and key in moves and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            self.cursor = max(0, min(last, moves[key]))
            self.setAccessibleDescription(f"{clock(self.lines[self.cursor][0])} {self.lines[self.cursor][2]}")
            self._reveal(self.cursor, only_if_hidden=True)
            self.viewport().update()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.cursor >= 0:
            self._go(self.cursor)
        else:
            super().keyPressEvent(event)

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        self.viewport().update()
