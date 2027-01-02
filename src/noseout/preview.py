"""검색 창 오른쪽의 미리보기: 영상·녹음 재생과 시간 막대, PDF 한 쪽, 사진, 문서·코드의 찾은 부분. 여러 키워드를 따로 찾았으면 시간 막대가 키워드마다
한 줄씩이고(KeywordBar. 자리가 모자라면 줄을 넘겨 본다: Lines), 사진과 문서에서는 키워드마다 어디에서 찾았는지 아래에 적는다(Places).

- 사진과 PDF는 loading.Loader가 자기 스레드에서 읽는다. 여기서는 받은 그림만 그린다.
- 재생은 QtMultimedia(FFmpeg)다. 장면은 직접 그린다: QVideoWidget은 숨었다가 다시 보이면 Windows에서 검게 남는다(Qt 6.12).
  다른 결과를 고르거나 창을 닫으면 멈추고 원본을 놓는다: 그 뒤에는 이름을 바꾸거나 지울 수 있다.
- 재생기를 불러오지 못하거나 이 PC가 풀지 못하는 영상이면 이유를 알리고 기본 프로그램으로 열게 한다.
"""

from __future__ import annotations

import atexit
import logging
import re
import sys
import time
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QAccessible, QAccessibleAnnouncementEvent, QColor, QFont, QFontMetrics, QImage, QPainter, QPixmap, QPolygon,
                           QTextCharFormat, QTextCursor, QTextLayout, QTextOption)
from PySide6.QtWidgets import (QAbstractButton, QAbstractScrollArea, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea,
                               QSizePolicy, QStackedWidget, QTextEdit, QVBoxLayout, QWidget)

from . import keywords, look, office, office_view, pathkey, rules, stats
from .controls import Button, Words, say_changed
from .loading import Answer, FrameReader, Job, Loader
from .results import Written, clock, held_enter, paint_strip, pressed, some_of, spans, whole_letters
from .searcher import TIMED, Moment, Part, Spot, look_at, shown_at, terms
from .sentences import SentenceList, utf16
from .when_line import OneLine

log = logging.getLogger("noseout")

DRAG_MS = 80              # 막대를 끄는 동안 재생 위치를 옮기는 사이. 움직일 때마다 옮기면 장면을 푸는 일이 밀려 화면이 늦게 따라온다
MAX_MARKS = 500           # 본문과 코드에서 칠하는 곳. 넘으면 단어마다 나눠 쓴다
_LINE_BREAKS = re.compile("[\r\u2028\u2029\ufdd0\ufdd1]")        # Qt가 "\n"과 함께 줄을 바꾸는 글자
SETTLE_MS = 90            # 화살표를 누르고 있는 동안에는 파일을 열지 않는다
PICTURE_MS, PICTURE_MS_AV1 = 6000, 2500      # 영상을 열고 이 안에 그림이 하나도 나오지 않으면 풀지 못하는 것으로 본다 (나중에 나오면 다시 보여 준다)
AUTOMATIC = "자동으로 받아쓴 글이라 틀린 곳이 있을 수 있습니다."
NO_PLAYER = "재생에 필요한 파일을 불러오지 못해 여기서 재생할 수 없습니다."
BROKEN = "이 파일을 재생할 수 없습니다. 손상됐거나 지원하지 않는 형식일 수 있습니다."
NO_PICTURE = "이 PC에서는 이 영상의 화면을 보여 줄 수 없습니다."
NO_PICTURE_AV1 = "AV1 형식의 영상입니다. 여기서는 그래픽카드가 AV1을 지원해야 볼 수 있습니다."


def moment_label(moment: Moment, duration: float) -> str:
    """장면과 문장은 시각 하나로, 소리는 30초 창이라 구간으로 적는다."""
    if moment.kind == "audio":
        return f"{clock(moment.start)}~{clock(min(moment.end, duration) if duration else moment.end)}"
    return clock(shown_at(moment, duration))


# 읽기 스레드. 위젯보다 먼저 지워지면 Qt가 프로세스를 끝내므로 여기서 끝까지 들고 있다가 위젯이 지워지거나 앱이 끝날 때 멈춘다.
_threads: list[tuple[QThread, Loader | FrameReader]] = []


def start_thread(owner: QWidget, loader: Loader | FrameReader) -> QThread:
    thread = QThread()
    loader.moveToThread(thread)
    owner.destroyed.connect(thread.quit)
    _threads.append((thread, loader))
    thread.start()
    return thread


def end_thread(thread: QThread, until: float) -> bool:
    """스레드에 끝내라고 하고 `until`(time.monotonic)까지만 기다린다. 그때까지 끝나지 않으면 False."""
    thread.quit()
    return thread.wait(max(0, int((until - time.monotonic()) * 1000)))


@atexit.register
def _stop_threads() -> None:
    for thread, loader in _threads:
        loader.latest = sys.maxsize
        thread.quit()
    until = time.monotonic() + 3
    for thread, _ in _threads:
        end_thread(thread, until)


def _next(times: list[float], position: float, direction: int) -> float | None:
    if direction > 0:
        return next((t for t in times if t > position + 0.3), None)
    return next((t for t in reversed(times) if t < position - 1.0), times[0] if times else None)


class TimeBar(QWidget):
    """시간 막대. 노란 표시를 누르면 그 순간으로, 다른 곳을 누르면 그 자리로 간다. 누른 채 끌면 따라간다. 초점이 있을 때 ←→는 순간 이동, Space는
    재생·멈춤."""

    seek = Signal(float)
    dragged = Signal(float)       # 누른 채 끄는 동안의 시각. 놓으면 그 자리로 seek이 온다
    step = Signal(int)
    toggle = Signal()

    def __init__(self):
        super().__init__()
        self.colors = look.LIGHT
        self.moments: list[Moment] = []
        self.duration = 0.0
        self.position = 0.0
        self._fit()
        self.setMinimumWidth(120)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName("시간 막대")
        self.setMouseTracking(True)
        self._labels: list[tuple[QRect, int]] = []
        self._held: float | None = None       # 막대를 누른 자리 (x). 놓거나 누를 것이 아닌 곳을 눌렀으면 None
        self._dragging = False

    def _fit(self) -> None:
        self.setFixedHeight(look.STRIP_WIDE + 10 + look.px(18))      # 막대 아래에 시각 한 줄

    def paint_with(self, colors: look.Look) -> None:
        self.colors = colors
        self._fit()
        self.update()

    def show_moments(self, moments: list[Moment], duration: float) -> None:
        self.moments, self.duration, self.position = list(moments), duration, 0.0
        self._describe()
        self.update()

    # 화면 읽기 프로그램에는 짧게 말한다: 몇 번 나왔는지만 적고, 시각은 옮길 때마다 지금 것만 알린다.

    def _describe(self) -> None:
        self.setAccessibleDescription(f"나온 순간 {len(self.moments)}곳" if self.moments else "")

    def say_here(self) -> None:
        """사용자가 옮겼다: 지금 어디인지 알린다. 재생하는 동안 지나가는 것은 알리지 않는다."""
        if QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self, self.here()))

    def here(self) -> str:
        index = self.current()
        if index < 0:
            return clock(self.position)
        return f"{moment_label(self.moments[index], self.duration)}, 나온 순간 {len(self.moments)}곳 가운데 {index + 1}번째"

    def _length(self) -> float:
        """막대의 눈금. 길이를 아직 모르면 마지막 순간까지로 본다. 그리기, 누르기, 끌기가 모두 이것을 쓴다."""
        return max([self.duration, *(moment.end for moment in self.moments)])

    def set_position(self, seconds: float) -> None:
        self.position = seconds
        self.update()

    def strip(self) -> QRect:
        return QRect(0, 3, self.width(), look.STRIP_WIDE)

    def current(self) -> int:
        """지금 재생 위치가 든 순간의 번호, 없으면 -1."""
        inside = [i for i, m in enumerate(self.moments) if shown_at(m, self.duration) <= self.position + 0.3
                  and self.position <= max(m.end, shown_at(m, self.duration) + 1.5)]
        return inside[-1] if inside else -1

    def next_from(self, direction: int) -> float | None:
        """지금 위치의 다음(1)·이전(-1) 순간의 시각. 순간이 시작하고 1초 안에 '이전'을 누르면 그 앞의 순간으로 간다."""
        return _next(sorted(shown_at(m, self.duration) for m in self.moments), self.position, direction)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        strip = self.strip()
        length = self._length()
        paint_strip(painter, strip, self.moments, length, self.colors)
        if length > 0:
            x = min(strip.width() - 2, round(self.position / length * strip.width()))
            painter.fillRect(QRect(x, 0, 2, strip.height() + 6), QColor(self.colors.ink))
        if self.hasFocus():
            painter.setPen(QColor(self.colors.ink))
            painter.drawRect(QRect(0, strip.bottom() + 5, self.width() - 1, 0))
        self._labels = self._place_labels()
        here = self.current()
        for rect, index in self._labels:
            painter.setFont(look.font(bold=index == here))
            painter.setPen(QColor(self.colors.ink if index == here else self.colors.sub))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, moment_label(self.moments[index], self.duration))

    def _place_labels(self) -> list[tuple[QRect, int]]:
        """표시 아래의 시각. 겹치면 지금 순간의 것을 먼저, 나머지는 왼쪽부터 자리가 있는 것만 적는다."""
        placed: list[tuple[QRect, int]] = []
        metrics = QFontMetrics(look.font(bold=True))
        bounds = spans(self.moments, self._length(), self.width())
        here = self.current()
        for index in sorted(range(len(self.moments)), key=lambda i: (i != here, i)):
            left, right = bounds[index]
            if any(other.left() - 6 <= (left + right) // 2 <= other.right() + 6 for other, _ in placed):
                continue                      # 순간이 천 개면 글의 폭을 재는 것만으로 오래 걸린다: 이미 적은 글에 가린 것은 재지 않는다
            width = metrics.horizontalAdvance(moment_label(self.moments[index], self.duration)) + 4
            x = min(max(0, (left + right - width) // 2), max(0, self.width() - width))
            rect = QRect(x, self.strip().bottom() + 6, width, look.px(18))
            if not any(rect.adjusted(-6, 0, 6, 0).intersects(other) for other, _ in placed):
                placed.append((rect, index))
        return placed

    def _moment_at(self, at: QPoint) -> int:
        for rect, index in self._labels:
            if rect.contains(at):
                return index
        if at.y() > self.strip().bottom() + 3:
            return -1
        return pressed(self.moments, self._length(), self.width(), at.x())

    def _target(self, at: QPoint) -> float | None:
        """여기를 누르면 갈 시각. 표시나 적힌 시각이면 그 순간, 막대의 빈 곳이면 그 자리."""
        index = self._moment_at(at)
        return shown_at(self.moments[index], self.duration) if index >= 0 else self._time_at(at.x()) if self._on_strip(at) else None

    def _on_strip(self, at: QPoint) -> bool:
        return at.y() <= self.strip().bottom() + 3

    def _time_at(self, x: float) -> float:
        strip = self.strip()
        time = min(max((x - strip.x()) / max(1, strip.width()), 0.0), 1.0) * self._length()
        return min(time, self.duration) if self.duration > 0 else time

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._length() <= 0:
            return
        at = event.position().toPoint()
        self._held, self._dragging = event.position().x() if self._on_strip(at) else None, False
        if (to := self._target(at)) is not None:
            self.seek.emit(to)

    def _drag(self, event) -> bool:
        """누른 채 움직였으면 따라간다. 손이 조금 떨린 것은 누른 것이다."""
        if self._held is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return False
        self._dragging = self._dragging or abs(event.position().x() - self._held) > 4
        if self._dragging:
            self.dragged.emit(self._time_at(event.position().x()))
        return True

    def mouseReleaseEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        dragging, self._held, self._dragging = self._dragging, None, False
        if dragging:
            self.seek.emit(self._time_at(event.position().x()))

    def let_go(self) -> None:
        """다른 파일을 열었거나 다른 막대로 바뀌었다: 누르고 있던 손은 앞의 것을 누른 것이다. 놓을 때 새 파일이 그 자리로 가지 않게 한다."""
        self._held, self._dragging = None, False

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag(event):
            return
        over = self._moment_at(event.position().toPoint())
        self.setCursor(Qt.CursorShape.PointingHandCursor if over >= 0 else Qt.CursorShape.ArrowCursor)
        self.setToolTip("  ".join(t for t in (moment_label(self.moments[over], self.duration), self.moments[over].text) if t)
                        if over >= 0 else "")

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.step.emit(1 if event.key() == Qt.Key.Key_Right else -1)
        elif event.key() == Qt.Key.Key_Space:
            self.toggle.emit()
        else:
            super().keyPressEvent(event)


NOT_FOUND = "못 찾음"      # "없음"이 아니다: 있는 것을 찾지 못했을 수도 있다


def found_in(part: Part) -> str:
    """이 키워드를 파일의 어디에서 찾았는가."""
    hit = part.hit
    if hit is None:
        return NOT_FOUND
    if hit.segment in ("page", "page_image") and hit.loc is not None:
        return f"{int(hit.loc)}쪽"
    if hit.segment == "chunk":
        return office.place(hit) or (f"{int(hit.loc)}번째 부분" if hit.loc and hit.loc > 1 else "첫 부분")
    return {"image": "그림에서 찾음", "ocr": "글자에서 찾음"}.get(hit.segment, "이름에서 찾음")


class KeywordBar(TimeBar):
    """키워드마다 시간 막대 한 줄. 왼쪽에 키워드, 오른쪽에 나온 횟수를 적고, 재생 위치는 모든 줄을 지나는 선 하나다. 아래에는 함께 나오는 곳.
    Alt+←→는 언제나 함께 나오는 곳(없으면 모든 순간) 사이를 옮긴다. 초점이 있을 때 ←→도 그렇고, ↑↓로 키워드를 고르면 그 키워드의 순간 사이다."""

    row_chosen = Signal(QRect)    # 고른 줄의 자리 (Lines가 보이게 한다)

    parts: list[Part] = []
    spots: list[Spot] = []

    def __init__(self):
        super().__init__()
        self.row = -1                 # ↑↓로 고른 키워드
        self._times: list[tuple[QRect, int]] = []      # 아래에 적은 시각의 자리와 함께 나오는 곳의 번호
        self.setAccessibleName("키워드마다의 시간 막대")

    def show_parts(self, parts: list[Part], spots: list[Spot], moments: list[Moment], duration: float) -> None:
        # 고른 줄은 키워드로 지킨다: 새 결과에서는 줄의 차례가 달라지거나 없어질 수 있다
        word = self.parts[self.row].word if 0 <= self.row < len(self.parts) else None
        self.parts, self.spots, self._times = list(parts), list(spots), []
        self.row = next((row for row, part in enumerate(self.parts) if part.word == word), -1)
        self._last = max((moment.end for part in self.parts for moment in part.moments), default=0.0)
        self._order = sorted(range(len(self.spots)), key=lambda i: (-len(self.spots[i].words), self.spots[i].at))      # 많은 키워드가 모인 곳부터
        self._fit()
        self.show_moments(moments, duration)

    def _describe(self) -> None:
        said = [f"{part.word} {self._side(part)}" for part in self.parts]
        self.setAccessibleDescription(said[self.row] if self.row >= 0 else ". ".join([*said, *([f"함께 나오는 곳 {len(self.spots)}곳"] if self.spots else [])]))

    def here(self) -> str:
        """지금 순간: 시각, 어느 키워드, 몇 곳 가운데 몇 번째."""
        if self.row >= 0:
            part = self.parts[self.row]
            index = self._inside([(shown_at(m, self.duration), m.end) for m in part.moments])
            return f"{moment_label(part.moments[index], self.duration)}, {part.word}, {len(part.moments)}번 가운데 {index + 1}번째" if index >= 0 else clock(self.position)
        index = self._inside([(spot.at, spot.end) for spot in self.spots])
        if index >= 0:
            spot = self.spots[index]
            return f"{clock(spot.at)}, {', '.join(self.parts[number].word for number in spot.words)}, 함께 나오는 곳 {len(self.spots)}곳 가운데 {index + 1}번째"
        held = [part.word for part in self.parts if self._inside([(shown_at(m, self.duration), m.end) for m in part.moments]) >= 0]
        return ", ".join([clock(self.position), *held])

    def _inside(self, times: list[tuple[float, float]]) -> int:
        """지금 위치가 든 것의 번호. 여럿이면 가장 가까이에서 시작한 것."""
        inside = [(self.position - at, i) for i, (at, end) in enumerate(times) if at <= self.position + 0.3 and self.position <= max(end, at + 1.5)]
        return min(inside, default=(0, -1), key=lambda one: abs(one[0]))[1]

    @staticmethod
    def _side(part: Part) -> str:
        return f"{len(part.moments)}번" if part.moments else found_in(part)

    @staticmethod
    def _together(count: int) -> str:
        return f"{keywords.count(count)}가 함께 나오는 곳"

    # 자리

    def _pitch(self) -> int:
        return look.px(18) + 5

    def _fit(self) -> None:
        self.setFixedHeight(len(self.parts) * self._pitch() + 2 + (look.px(18) + 4 if self.spots else 0))

    def _columns(self) -> tuple[int, int, int]:
        """(막대의 왼쪽, 막대의 폭, 횟수의 폭)."""
        bold, plain = QFontMetrics(look.font(bold=True)), QFontMetrics(look.font())
        left = min(max((bold.horizontalAdvance(part.word) for part in self.parts), default=0) + 2, round(self.width() * 0.3)) + look.GAP
        side = max((plain.horizontalAdvance(self._side(part)) for part in self.parts), default=0) + 2
        return left, max(20, self.width() - left - side - look.GAP), side

    def strip(self, row: int = 0) -> QRect:
        left, width, _ = self._columns()
        return QRect(left, row * self._pitch() + (self._pitch() - look.STRIP) // 2, width, look.STRIP)

    def _row_at(self, at: QPoint) -> int:
        row = at.y() // self._pitch()
        return row if 0 <= row < len(self.parts) else -1

    def _mark_at(self, at: QPoint) -> Moment | None:
        row = self._row_at(at)
        if row < 0 or not self.parts[row].moments:
            return None
        strip, moments = self.strip(row), self.parts[row].moments
        index = pressed(moments, self._length(), strip.width(), at.x() - strip.x())
        return moments[index] if index >= 0 else None

    def _spot_at(self, at: QPoint) -> Spot | None:
        return next((self.spots[index] for rect, index in self._times if rect.contains(at)), None)

    # 그리기

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        left, width, side = self._columns()
        for row, part in enumerate(self.parts):
            line = QRect(0, row * self._pitch(), self.width(), self._pitch())
            strip, chosen = self.strip(row), self.hasFocus() and row == self.row
            font = look.font(bold=chosen)
            painter.setFont(font)
            painter.setPen(QColor(self.colors.ink if part.hit is not None else self.colors.sub))
            painter.drawText(QRect(0, line.y(), left - look.GAP, line.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             QFontMetrics(font).elidedText(part.word, Qt.TextElideMode.ElideRight, left - look.GAP))
            paint_strip(painter, strip, part.moments, self._length(), self.colors)
            painter.setFont(look.font())
            painter.setPen(QColor(self.colors.sub))
            painter.drawText(QRect(self.width() - side, line.y(), side, line.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, self._side(part))
            if chosen:
                painter.fillRect(QRect(strip.x(), strip.bottom() + 3, strip.width(), 1), QColor(self.colors.ink))
        if (length := self._length()) > 0:
            x = left + min(width - 2, round(self.position / length * width))
            painter.fillRect(QRect(x, 0, 2, len(self.parts) * self._pitch()), QColor(self.colors.ink))
        if self.hasFocus() and self.row < 0:
            painter.fillRect(QRect(0, len(self.parts) * self._pitch(), self.width(), 1), QColor(self.colors.ink))
        self._paint_spots(painter)

    def _length(self) -> float:
        """줄마다 같은 눈금 (TimeBar._length)."""
        return max(self.duration, self._last)

    def _paint_spots(self, painter: QPainter) -> None:
        """많은 키워드가 모인 곳부터 적는다. 자리가 모자라면 남은 수만 적는다."""
        self._times = []
        if not self.spots:
            return
        plain, bold = look.font(), look.font(bold=True)
        metrics, wide = QFontMetrics(plain), QFontMetrics(bold)
        top, height, x = self.height() - look.px(18), look.px(18), 0
        order, before = self._order, 0
        for number, index in enumerate(order):
            spot, count = self.spots[index], len(self.spots[index].words)
            left = len(order) - number
            rest = f"외 {left - 1}곳" if left > 1 else ""
            time = clock(spot.at)
            need = wide.horizontalAdvance(time) + 4 + (metrics.horizontalAdvance(rest) + 10 if rest else 0)
            title = ""
            if count != before:
                titles = [self._together(count), "함께 나오는 곳", "함께"] if not before else [keywords.count(count)]
                title = next((t for t in titles if x + metrics.horizontalAdvance(t) + 8 + need <= self.width()), titles[-1])
            room = (metrics.horizontalAdvance(title) + 8 if title else 0) + need
            if number and x + room > self.width():
                painter.setFont(plain)
                painter.setPen(QColor(self.colors.sub))
                painter.drawText(QRect(x, top, self.width() - x, height), Qt.AlignmentFlag.AlignVCenter, f"외 {left}곳")
                return
            if title:
                painter.setFont(plain)
                painter.setPen(QColor(self.colors.sub))
                painter.drawText(QRect(x, top, self.width() - x, height), Qt.AlignmentFlag.AlignVCenter, title)
                x += metrics.horizontalAdvance(title) + 8
            here = spot.at <= self.position + 0.3 and self.position <= max(spot.end, spot.at + 1.5)
            rect = QRect(x, top, wide.horizontalAdvance(time) + 4, height)
            painter.setFont(bold if here else plain)
            painter.setPen(QColor(self.colors.ink))
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, time)
            self._times.append((rect, index))
            x, before = rect.right() + 10, count

    # 누르기와 옮기기

    def next_from(self, direction: int) -> float | None:
        """함께 나오는 곳 사이. 줄을 골랐어도 같다: 화면의 안내(Alt+← →)가 말하는 것이 바뀌지 않는다."""
        return _next(sorted([spot.at for spot in self.spots] or [shown_at(moment, self.duration) for moment in self.moments]), self.position, direction)

    def next_in_row(self, direction: int) -> float | None:
        return _next(sorted(shown_at(moment, self.duration) for moment in self.parts[self.row].moments), self.position, direction)

    def _target(self, at: QPoint) -> float | None:
        if (spot := self._spot_at(at)) is not None:
            return spot.at
        if (mark := self._mark_at(at)) is not None:
            return shown_at(mark, self.duration)
        return self._time_at(at.x()) if self._on_strip(at) else None

    def _on_strip(self, at: QPoint) -> bool:
        return self._row_at(at) >= 0 and self.strip().left() - 6 <= at.x() <= self.strip().right() + 6

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._drag(event):
            return
        at = event.position().toPoint()
        row, spot, mark = self._row_at(at), self._spot_at(at), self._mark_at(at)
        self.setCursor(Qt.CursorShape.PointingHandCursor if spot or mark else Qt.CursorShape.ArrowCursor)
        if spot is not None:
            tip = ", ".join(self.parts[number].word for number in spot.words)
        elif mark is not None:
            tip = "  ".join(t for t in (self.parts[row].word, moment_label(mark, self.duration), mark.text) if t)
        else:
            tip = self.parts[row].word if row >= 0 and at.x() < self.strip().x() else ""
        self.setToolTip(tip)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right) and self.row >= 0:
            if (to := self.next_in_row(1 if event.key() == Qt.Key.Key_Right else -1)) is not None:
                self.seek.emit(to)
            return
        if event.key() not in (Qt.Key.Key_Up, Qt.Key.Key_Down) or event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier:
            super().keyPressEvent(event)
            return
        self.row = min(max(self.row + (1 if event.key() == Qt.Key.Key_Down else -1), -1), len(self.parts) - 1)
        self._describe()
        say_changed(self)
        self.update()
        self.row_chosen.emit(QRect(0, max(self.row, 0) * self._pitch(), 1, self._pitch()))

    def focusOutEvent(self, event):  # noqa: N802
        super().focusOutEvent(event)
        if self.row >= 0:
            self.row = -1
            self._describe()


class Lines(QScrollArea):
    """키워드마다의 줄이 든 자리. 글자가 크고 화면이 낮으면 다섯 줄이 창을 화면 밖으로 밀어낸다. 그때는 영상이 아니라 이 줄들을 줄이고 세로로 넘겨 보게
    한다: 영상은 120px보다 낮으면 무엇인지 알아볼 수 없지만, 줄은 둘만 보여도 쓸 수 있고 ↑↓로 고르면 그 줄이 보인다."""

    def __init__(self, bar: KeywordBar):
        super().__init__()
        self.bar = bar
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setObjectName("lines")
        self.viewport().setAutoFillBackground(False)
        self.setWidget(bar)
        bar.setAutoFillBackground(False)
        bar.row_chosen.connect(lambda line: self.ensureVisible(0, line.center().y(), 0, line.height()))
        bar.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.bar and event.type() == QEvent.Type.Resize:
            self.updateGeometry()
        return super().eventFilter(watched, event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.bar.minimumWidth(), self.bar.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.bar.minimumWidth(), min(self.bar.height(), 2 * self.bar._pitch() + 2))


class Place(QAbstractButton):
    """키워드 하나와 그것을 찾은 곳. 누르면 그곳을 보인다."""

    def __init__(self, part: Part, goes: bool):
        super().__init__()
        self.colors = look.LIGHT
        self.part, self.shown = part, False
        self.setText(part.word)
        self.setAccessibleName(f"{part.word} {found_in(part)}")
        self.setToolTip(part.word)
        self.setEnabled(goes)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if goes else Qt.FocusPolicy.NoFocus)
        if goes:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, look.px(18) + 5)

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        text, side = self.rect().adjusted(look.PAD, 0, -look.PAD, 0), found_in(self.part)
        painter.setFont(look.font())
        width = QFontMetrics(look.font()).horizontalAdvance(side) + 2
        painter.setPen(QColor(self.colors.ink if self.underMouse() and self.isEnabled() else self.colors.sub))
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, side)
        font = look.font(bold=self.shown)
        painter.setFont(font)
        painter.setPen(QColor(self.colors.ink if self.part.hit is not None else self.colors.sub))
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetrics(font).elidedText(self.part.word, Qt.TextElideMode.ElideRight, text.width() - width - look.GAP))
        if self.hasFocus():
            painter.setPen(QColor(self.colors.ink))
            look.frame(painter, self.rect().adjusted(look.PAD - 4, 0, 4 - look.PAD, 0))


class Places(QWidget):
    """사진과 문서에서 키워드마다 찾은 곳. 한 줄에 하나."""

    chosen = Signal(int)

    def __init__(self):
        super().__init__()
        self.colors = look.LIGHT
        self.rows: list[Place] = []
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, look.GAP, 0, 6)
        self.layout_.setSpacing(0)
        self.hide()

    def show_parts(self, parts: list[Part], goes: bool) -> None:
        """`goes`: 곳마다 보여 줄 것이 다르다(쪽, 부분). 사진은 한 장뿐이라 누를 것이 없다."""
        for row in self.rows:
            self.layout_.removeWidget(row)
            row.hide()
            row.deleteLater()
        self.rows = [Place(part, goes and part.hit is not None and part.hit.segment != "name") for part in parts]
        for number, row in enumerate(self.rows):
            row.colors = self.colors
            row.clicked.connect(lambda _=False, number=number: self.chosen.emit(number))
            self.layout_.addWidget(row)
        self.setVisible(bool(self.rows))

    def mark(self, hit) -> None:
        """지금 보이는 곳."""
        for row in self.rows:
            found = row.part.hit
            row.shown = row.isEnabled() and (found.segment, found.loc) == (hit.segment, hit.loc)
            row.setAccessibleDescription("지금 보이는 곳" if row.shown else "")
            row.update()

    def paint_with(self, colors: look.Look) -> None:
        self.colors = colors
        for row in self.rows:
            row.colors = colors
            row.updateGeometry()
            row.update()


class PlayButton(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.colors = look.LIGHT
        self.playing = False
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.show_playing(False)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(look.px(look.BUTTON), look.px(look.BUTTON))

    def show_playing(self, playing: bool) -> None:
        self.playing = playing
        self.setAccessibleName("멈춤" if playing else "재생")
        self.setToolTip(("멈춤" if playing else "재생") + " (Ctrl+P)")
        self.update()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        ink = QColor(self.colors.ink)
        if self.hasFocus():
            painter.setPen(ink)
            look.frame(painter, self.rect())
        # 그림은 단추 가운데에 글자 크기만큼
        painter.translate(self.rect().center() + QPoint(1, 1))
        painter.scale(look.text_scale(), look.text_scale())
        if self.playing:
            painter.fillRect(QRect(-5, -6, 4, 12), ink)
            painter.fillRect(QRect(1, -6, 4, 12), ink)
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawPolygon(QPolygon([QPoint(-5, -6), QPoint(6, 0), QPoint(-5, 6)]))


class Screen(QWidget):
    """영상의 지금 장면. 비율을 지켜 가운데에 그린다."""

    resized = Signal()

    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.setMinimumHeight(120)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setAccessibleName("영상 화면")

    def show_image(self, image: QImage) -> None:
        self.image = image
        self.update()

    def pixels(self) -> QSize:
        return self.size() * self.devicePixelRatioF()

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), Qt.GlobalColor.black)
        if not self.image.isNull():
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRect(QPoint((self.width() - size.width()) // 2, (self.height() - size.height()) // 2), size), self.image)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.resized.emit()


class MediaView(QWidget):
    """재생 화면(영상), 재생·멈춤, 시각, 시간 막대, 받아쓴 문장. 재생기는 처음 쓸 때 만든다."""

    trouble = Signal(str)     # 재생할 수 없는 이유, ""이면 풀렸다
    _emptied = Signal(int)    # 앞 영상을 닫았다 (_clear_way)

    def __init__(self):
        super().__init__()
        self.player = None
        self.thread_: QThread | None = None
        self.reader: FrameReader | None = None
        self.screen = Screen()
        self.screen.resized.connect(self._draw)
        self.start = 0.0
        self.path = ""
        self._ready = False           # 첫 순간으로 옮겼다
        self.used = False             # 연 뒤에 사용자가 재생하거나 자리를 옮겼다
        self._number = 0              # 연 영상의 번호: 닫은 영상의 늦은 장면은 버린다
        self._pictures = 0
        self._tired = False           # 그림을 기다리다 나오지 않는다고 알렸다: 나오면 거둔다
        self._frame = None            # 마지막 장면: 창 크기가 바뀌면 다시 그린다
        self._mine = False            # 지금 오는 그림은 연 영상의 것이다
        self._broken = False          # 재생할 수 없다고 이미 말했다
        self._emptied.connect(self._clear_way, Qt.ConnectionType.QueuedConnection)
        self.duration = 0.0
        self.play_button = PlayButton()
        self.time = QLabel()
        self.time.setAccessibleName("현재 시각과 전체 길이")
        self.hint = OneLine()
        self.hint.setText("Ctrl+P 재생   Alt+← → 찾은 곳 이동")
        self.hint.setObjectName("sub")
        self.single, self.each = TimeBar(), KeywordBar()
        self.lines = Lines(self.each)
        self.lines.hide()
        self.bar: TimeBar = self.single       # 지금 보이는 것: 여러 키워드를 따로 찾았으면 each
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(0, 0, 0, 0)
        self.layout_.setSpacing(0)
        below = QWidget()
        inside = QVBoxLayout(below)
        inside.setContentsMargins(look.PAD, look.GAP - 3, look.PAD, look.GAP)
        inside.setSpacing(3)               # 재생 단추의 빈 곳까지 더하면 시간 막대는 전과 같은 자리다
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.play_button)
        row.addWidget(self.time)
        row.addStretch(1)
        row.addWidget(self.hint)
        inside.addLayout(row)
        inside.addWidget(self.single)
        inside.addWidget(self.lines)
        self.sentences = SentenceList()
        self.sentences.chosen.connect(self.go)
        self.note = Words()
        self.note.setObjectName("sub")
        self.note.setContentsMargins(look.PAD, 0, look.PAD, look.GAP)
        self.layout_.addWidget(self.screen, 1)
        self.layout_.addWidget(below)
        self.layout_.addWidget(self.note)
        self.layout_.addWidget(self.sentences, 1)
        self.layout_.addStretch(0)
        self.show_lines([], [])
        self.play_button.clicked.connect(self.toggle)
        for bar in (self.single, self.each):
            bar.seek.connect(self._put)
            bar.dragged.connect(self._drag)
            bar.step.connect(self.step)
            bar.toggle.connect(self.toggle)
        self._resume = False          # 끌기 전에 재생하고 있었다: 놓으면 이어서 재생한다
        self._dragged: float | None = None        # 끄는 중인 시각
        self.following = QTimer(self)             # 끄는 동안 재생 위치를 옮긴다
        self.following.setInterval(DRAG_MS)
        self.following.timeout.connect(self._follow)
        self.waiting = QTimer(self)
        self.waiting.setSingleShot(True)
        self.waiting.setInterval(PICTURE_MS)
        self.waiting.timeout.connect(self._no_picture)

    def _make_player(self) -> bool:
        if self.player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
        except ImportError:
            log.exception("media player is not available")
            return False
        player = QMediaPlayer(self)
        if not player.isAvailable():
            log.warning("media player has no backend")
            return False
        self.player = player
        self.sound = QAudioOutput(self)
        player.setAudioOutput(self.sound)
        self.sink = QVideoSink(self)
        self.sink.videoFrameChanged.connect(self._picture)
        player.setVideoSink(self.sink)
        self.reader = FrameReader()
        self.reader.latest = self._number
        self.reader.ready.connect(self._drawn)
        self.thread_ = start_thread(self, self.reader)
        player.mediaStatusChanged.connect(self._status)
        player.positionChanged.connect(self._moved)
        player.durationChanged.connect(self._length)
        player.playbackStateChanged.connect(
            lambda state: self.play_button.show_playing(state == QMediaPlayer.PlaybackState.PlayingState))
        player.errorOccurred.connect(self._error)
        return True

    def show_lines(self, lines: list, words: list[str], read_to: float | None = None, at: float = 0.0) -> None:
        """받아쓴 문장이 없으면 자리도 차지하지 않는다."""
        self.sentences.setVisible(bool(lines))
        self.note.setVisible(bool(lines))
        self.note.setText(AUTOMATIC + (f" 아직 받아쓰는 중이라 {clock(read_to)}까지만 있습니다." if read_to is not None else ""))
        self.sentences.show_lines(lines, words, at)

    def _spare(self, video: bool) -> None:
        """남는 자리: 문장이 있으면 문장이, 없는 녹음에서는 빈칸이 가져간다."""
        self.layout_.setStretch(self.layout_.count() - 1, 0 if video or self.sentences.lines else 1)

    def open(self, path: str, video: bool, moments: list[Moment], duration: float, start: float, parts: list[Part] = (), spots: list[Spot] = ()) -> None:
        """멈춘 채로 start를 보여 준다. 저절로 재생하지 않는다. `parts`, `spots`: 여러 키워드를 따로 찾은 것 (searcher.Hit)."""
        self.close_file()
        self.path, self.start, self.duration = path, start, duration
        self._show_moments(moments, duration, parts, spots)
        self._show_time(start)
        if not self._make_player():
            self.trouble.emit(NO_PLAYER)
            return
        self.screen.setVisible(video)
        self._fit()
        self._spare(video)
        self._emptied.emit(self._number)
        self.player.setSource(QUrl.fromLocalFile(path))

    def _clear_way(self, number: int) -> None:
        """앞 영상의 그림은 모두 지나갔다. 그림은 재생기의 스레드에서 줄을 서서 오고 앞 영상은 이 신호를 보내기 전에 닫았으므로, 그 줄에 남아 있던 앞 영상의
        그림은 모두 이 신호보다 먼저 온다."""
        self._mine = number == self._number

    def _show_moments(self, moments: list[Moment], duration: float, parts: list[Part] = (), spots: list[Spot] = ()) -> None:
        bar = self.each if parts else self.single
        if bar is not self.bar:
            self.bar.let_go()
            if self._dragged is not None:       # 숨긴 막대에는 놓았다는 것이 오지 않는다: 지금 자리에서 끌기를 마친다
                self._put(self._dragged)
            focused, self.bar = self.bar.hasFocus(), bar
            shown, hidden = (self.lines, self.single) if parts else (self.single, self.lines)
            shown.show()
            if focused:
                bar.setFocus()
            hidden.hide()
        if parts:
            self.each.show_parts(parts, spots, moments, duration)
        else:
            self.single.show_moments(moments, duration)
        self.hint.setText("Ctrl+P 재생" + ("   Alt+← → 함께 나오는 곳" if spots else "   Alt+← → 찾은 곳 이동" if moments else ""))

    def refresh(self, moments: list[Moment], lines: list, words: list[str], read_to: float | None, parts: list[Part] = (), spots: list[Spot] = ()) -> None:
        """열어 둔 파일의 순간과 문장만 바꾼다. 재생과 재생 위치는 그대로다."""
        at = self.bar.position
        self._show_moments(moments, self.duration, parts, spots)
        self.show_lines(lines, words, read_to, at)
        self._spare(not self.screen.isHidden())
        self.bar.set_position(at)

    def close_file(self) -> None:
        """재생을 멈추고 원본을 놓는다."""
        self.waiting.stop()
        self.following.stop()
        self.bar.let_go()
        self._dragged, self._resume = None, False
        self.path, self._ready, self.used, self._pictures, self._tired, self._frame = "", False, False, 0, False, None
        self._mine = self._broken = False
        self._number += 1
        if self.reader is not None:
            self.reader.latest = self._number
        self.screen.show_image(QImage())
        if self.player is not None and not self.player.source().isEmpty():
            # stop()을 따로 부르지 않는다: setSource가 먼저 멈춘다. PySide 6.12.0의 stop()은 GIL을 쥔 채 Qt의 연결 잠금을 기다리는데,
            # 끝나는 소리 스레드는 그 잠금을 쥔 채 GIL을 기다려 화면이 영영 멈춘다(6.12.1에서 고침). setSource는 GIL을 놓는다.
            self.player.setSource(QUrl())

    # 재생기가 알려 주는 것

    def _status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData, QMediaPlayer

        if not self.path:
            return
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia) and not self._ready:
            self._ready = True
            if not self.player.hasVideo():
                self.screen.hide()
                self._spare(False)
            else:
                codec = self.player.metaData().value(QMediaMetaData.Key.VideoCodec)
                self.waiting.start(PICTURE_MS_AV1 if codec == QMediaFormat.VideoCodec.AV1 else PICTURE_MS)
            self.player.pause()
            self.go(self.start)
            self.used = False
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._cannot()

    def _picture(self, frame) -> None:
        """화면 처리가 늦으면 앞 영상의 마지막 그림이 새 영상을 연 뒤에 도착한다. 그것은 버린다(_clear_way): 새 영상에서 그림이 나온 것으로 치면 나오지 않는
        영상이 아무 말 없이 빈칸으로 남는다. 그림이 오면 기다리기를 멈추고, 이미 알렸으면 거둔다."""
        if not self._mine or not self._ready or not frame.isValid():
            return
        self._pictures += 1
        self._frame = frame
        self._draw()
        if self._pictures == 1:
            self._fit()
        self.waiting.stop()
        if self._tired:
            self._tired = False
            self.trouble.emit("")

    def _draw(self) -> None:
        if self._frame is not None:
            self.reader.put(self._number, self._frame, self.screen.pixels())

    def _drawn(self, number: int, image: QImage) -> None:
        if number == self._number and self.path:
            if image.isNull():
                self._no_picture()
            else:
                self.screen.show_image(image)

    def _fit(self) -> None:
        """화면의 높이를 영상의 비율에 맞춘다: 넓은 영상의 위아래에 검은 띠가 남지 않게."""
        shape = self.sink.videoSize() if self._pictures else QSize()
        ratio = shape.height() / shape.width() if shape.isValid() and not shape.isEmpty() else 9 / 16
        self.screen.setMaximumHeight(max(self.screen.minimumHeight(), round(self.width() * ratio)))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _no_picture(self) -> None:
        from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData

        codec = self.player.metaData().value(QMediaMetaData.Key.VideoCodec)
        log.warning("no picture from the video decoder (%s)", codec)
        self._tired = True
        self.player.pause()
        self.trouble.emit(NO_PICTURE_AV1 if codec == QMediaFormat.VideoCodec.AV1 else NO_PICTURE)

    def _error(self, error, text: str) -> None:
        if self.path:
            log.warning("media player: %s", error)       # text에는 파일 경로가 들 수 있다
            self._cannot()

    def _cannot(self) -> None:
        """깨진 파일은 재생기가 상태와 오류로 두 번 알린다. 사용자에게는 한 번만 말한다."""
        self.waiting.stop()
        if not self._broken:
            self._broken = True
            self.trouble.emit(BROKEN)

    def _length(self, milliseconds: int) -> None:
        if self.path and milliseconds > 0:
            self.duration = self.bar.duration = milliseconds / 1000
            self._show_time(self.bar.position)
            self.bar.update()

    def _moved(self, milliseconds: int) -> None:
        if self.path and self._ready and self._dragged is None:       # 끄는 동안은 손이 가리키는 시각이 먼저다
            self._show_time(milliseconds / 1000)

    def _show_time(self, seconds: float, jump: bool = False) -> None:
        self.bar.set_position(seconds)
        self.sentences.set_position(seconds, jump)
        self.time.setText(f"{clock(seconds)} / {clock(self.duration)}" if self.duration else clock(seconds))

    # 사용자가 하는 것

    def toggle(self) -> None:
        if self.player is None or not self._ready:
            return
        from PySide6.QtMultimedia import QMediaPlayer

        self.used = True
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def go(self, seconds: float) -> None:
        if self.player is not None and self._ready:
            self.used = True
            self.player.setPosition(round(seconds * 1000))
            self._show_time(seconds, jump=True)

    def _put(self, seconds: float) -> None:
        """막대에서 골랐거나, 끌다가 놓았다."""
        self.following.stop()
        resume, self._dragged, self._resume = self._resume, None, False
        self.go(seconds)
        self.bar.say_here()
        if resume:
            self.player.play()

    def _drag(self, seconds: float) -> None:
        """끄는 동안. 시각과 선은 바로 따라가고, 재생 위치는 DRAG_MS마다 한 번 옮긴다. 소리가 토막토막 나지 않게 재생은 멈춰 둔다."""
        if self.player is None or not self._ready:
            return
        if self._dragged is None and self.play_button.playing:
            self._resume = True
            self.player.pause()
        self._dragged, self.used = seconds, True
        self._show_time(seconds, jump=True)
        if not self.following.isActive():
            self._follow()
            self.following.start()

    def _follow(self) -> None:
        if self._dragged is not None and self.player.position() != round(self._dragged * 1000):
            self.player.setPosition(round(self._dragged * 1000))

    def step(self, direction: int) -> None:
        to = self.bar.next_from(direction)
        if to is not None:
            self.go(to)
            self.bar.say_here()

    def paint_with(self, colors: look.Look) -> None:
        self.play_button.colors = colors
        self.play_button.updateGeometry()
        self.single.paint_with(colors)
        self.each.paint_with(colors)
        self.sentences.paint_with(colors)
        self.play_button.update()


class Picture(QWidget):
    """그림 한 장. 사진은 칸 안에 다 보이게, PDF 쪽은 글자를 읽을 수 있게 폭에 맞춘다(세로로 넘긴다)."""

    def __init__(self):
        super().__init__()
        self.image = QPixmap()
        self.fill_width = False

    def show_image(self, image: QImage, fill_width: bool) -> None:
        self.image, self.fill_width = QPixmap.fromImage(image), fill_width
        self.updateGeometry()
        self.update()

    def clear(self) -> None:
        self.image = QPixmap()
        self.update()

    def height_for(self, width: int) -> int:
        return round(width * self.image.height() / max(1, self.image.width()))

    def paintEvent(self, _event):  # noqa: N802
        if self.image.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self.fill_width:
            painter.drawPixmap(QRect(0, 0, self.width(), self.height_for(self.width())), self.image)
            return
        ratio = self.devicePixelRatioF()
        size = QSize(round(self.image.width() / ratio), round(self.image.height() / ratio))
        if size.width() > self.width() or size.height() > self.height():
            size = size.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        painter.drawPixmap(QRect(QPoint((self.width() - size.width()) // 2, 0), size), self.image)


class Held(QObject):
    """보여 준 곳(찾은 말)을 창의 크기가 바뀐 뒤에도 보이게 한다. 사용자가 직접 넘기거나 누른 뒤에는 옮기지 않는다."""

    def __init__(self, view: QAbstractScrollArea):
        super().__init__(view)
        self.bring: Callable[[], None] | None = None
        self._busy = False
        view.viewport().installEventFilter(self)
        for bar in (view.verticalScrollBar(), view.horizontalScrollBar()):
            bar.actionTriggered.connect(self.let_go)           # 막대, 휠, 글쇠로 넘김. 코드가 옮길 때(setValue)는 오지 않는다

    def show(self, bring: Callable[[], None] | None) -> None:
        self.bring = bring
        self.again()

    def let_go(self, *_) -> None:
        self.bring = None

    def again(self) -> None:
        if self.bring is not None and not self._busy:          # 옮기면 막대가 생기거나 없어져 크기가 또 바뀐다
            self._busy = True
            try:
                self.bring()
            finally:
                self._busy = False

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() in (QEvent.Type.Wheel, QEvent.Type.MouseButtonPress, QEvent.Type.TouchBegin):
            self.let_go()
        return False


class TextArea(QTextEdit):
    def __init__(self):
        super().__init__()
        self.held = Held(self)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.held.again()


class CodeArea(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.held = Held(self)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.held.again()


class PictureArea(QScrollArea):
    def __init__(self):
        super().__init__()
        self.picture = Picture()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(self.picture)
        self.held = Held(self)

    def show_image(self, image: QImage, fill_width: bool, at: float | None = None) -> None:
        self.picture.show_image(image, fill_width)
        self._fit()
        self.held.show(lambda: self.verticalScrollBar().setValue(round((at or 0) * self.picture.height()) - self.viewport().height() // 3))

    def _fit(self) -> None:
        width = self.viewport().width()
        height = self.picture.height_for(width) if self.picture.fill_width else self.viewport().height()
        self.picture.resize(width, height)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()
        self.held.again()


class PathLine(QPlainTextEdit):
    """파일 경로. 길면 어느 글자에서나 줄을 바꿔 네 줄까지 보인다. 골라서 복사할 수 있다."""

    def __init__(self):
        super().__init__()
        self.setObjectName("path")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAnywhere)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)
        self.document().setDocumentMargin(0)
        self.setAccessibleName("파일 경로")

    def setPlainText(self, text: str) -> None:  # noqa: N802
        super().setPlainText(text)
        self._fit()

    def _fit(self) -> None:
        lines = max(1, round(self.document().size().height()))
        self.setFixedHeight(min(lines, 4) * QFontMetrics(self.font()).lineSpacing() + 21)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class Preview(QWidget):
    open_requested = Signal()     # '기본 프로그램으로 열기', 미리보기에서 Enter

    def __init__(self):
        super().__init__()
        self.setObjectName("preview")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.colors = look.LIGHT
        self.hit = None
        self.spot = None              # 쪽이나 부분을 보여 줄 것: 결과 자신, 또는 키워드의 줄을 눌렀으면 그 키워드로 찾은 것
        self.words: list[str] = []
        self.number = 0               # 마지막으로 고른 결과의 번호: 늦게 온 답은 버린다
        self._drawn: tuple[office_view.Shown, int] | None = None      # 지금 그려 둔 시트와 슬라이드, 찾은 조각
        self._playable = None         # 확인이 끝나면 재생기를 열 결과
        self.message = Words()
        self.message.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.open_button = Button("기본 프로그램으로 열기")
        self.open_button.setObjectName("plain")
        self.open_button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.open_button.clicked.connect(self.open_requested)
        says = QWidget()
        says_layout = QVBoxLayout(says)
        says_layout.setContentsMargins(24, 24, 24, 24)
        says_layout.setSpacing(look.PAD)
        says_layout.addWidget(self.message)
        says_layout.addWidget(self.open_button)
        says_layout.addStretch(1)
        self.says = says
        self.area = PictureArea()
        self.text = TextArea()
        self.text.setAccessibleName("미리보기 글")
        self.text.setReadOnly(True)
        self.text.setTabChangesFocus(True)
        self.text.document().setDocumentMargin(24)
        self.code = CodeArea()
        self.code.setAccessibleName("미리보기 코드")
        self.code.setReadOnly(True)
        self.code.setTabChangesFocus(True)
        self.code.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.code.document().setDocumentMargin(look.PAD)
        self.media = MediaView()
        self.media.trouble.connect(self._trouble)
        self.stack = QStackedWidget()
        for page in (self.says, self.area, self.text, self.code, self.media):
            self.stack.addWidget(page)
        self.places = Places()
        self.places.chosen.connect(self._turn_to)
        self.path = PathLine()
        self.place = Words()              # 파일의 어디인지와, 일부만 읽었으면 그 까닭. 경로에 붙이면 긴 경로에서 가려진다
        self.place.setObjectName("sub")
        self.place.setContentsMargins(look.PAD, 0, look.PAD, 9)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.places)
        layout.addWidget(self.path)
        layout.addWidget(self.place)
        self.settle = QTimer(self)
        self.settle.setSingleShot(True)
        self.settle.setInterval(SETTLE_MS)
        self.settle.timeout.connect(self._load)
        self.index = None                        # 받아쓴 문장이 든 색인 (App이 정한다)
        self.thread_: QThread | None = None      # 처음 읽을 때 만든다
        self.loader: Loader | None = None
        self.clear()

    _jobs = Signal(object)

    def paint_with(self, colors: look.Look) -> None:
        self.colors = colors
        self.media.paint_with(colors)
        self.places.paint_with(colors)
        self.path.setFont(look.font())
        self.place.setFont(look.font(look.SMALL))
        self.message.setFont(look.font())
        self.path._fit()
        self.code.setFont(look.code_font())
        self.text.setFont(look.font())
        if self.hit is not None and self._drawn is not None:       # 표의 선과 이름의 색은 글에 들어 있다
            at, held = self.text.verticalScrollBar().value(), self.text.held.bring is not None
            self._show_office(*self._drawn)
            if not held:
                self.text.held.let_go()
                self.text.verticalScrollBar().setValue(at)
        elif self.hit is not None and self.stack.currentWidget() in (self.text, self.code):
            view = self.stack.currentWidget()
            self._mark(view, Written(view.toPlainText()))
            view.held.again()

    # 보여 주기

    def clear(self, message: str = "결과를 고르면 여기에 보입니다.") -> None:
        """재생을 멈추고 파일을 놓는다. 늦게 오는 답도 받지 않는다."""
        self.settle.stop()
        self.number += 1
        if self.loader is not None:
            self.loader.latest = self.number
        self.hit = self.spot = self._playable = self._drawn = None
        self.media.close_file()
        self.media.show_lines([], [])
        self.area.picture.clear()
        self.path.setPlainText("")
        self.path.hide()
        self.place.hide()
        self.places.show_parts([], False)
        self._say(message)

    def show_hit(self, hit, words: list[str]) -> None:
        """같은 결과를 다시 고르면(이름 결과가 다시 그려질 때) 재생하던 것을 그대로 둔다."""
        if self.hit is not None and self.hit is hit and self.words == words:
            return
        same = self.hit is not None and self.words == words and _shown(self.hit) == _shown(hit)
        if same:
            self.hit = hit
            return
        if self._using(hit):
            # 재생하던 영상·녹음을 이번에는 다르게 찾았다(분석이 끝나 내용으로도 찾음): 끊지 않고 순간과 문장만 바꾼다
            self.number += 1
            if self.loader is not None:
                self.loader.latest = self.number
            self.hit, self.spot, self.words = hit, hit, words
            self.settle.start()
            return
        turned = self._turned(hit)
        self.clear("")
        self.hit, self.spot, self.words = hit, hit, words
        self.path.setPlainText(hit.path)
        self.path.show()
        self._show_place()
        if hit.kind not in TIMED and _together(hit)[0]:
            self.places.show_parts(hit.parts, hit.kind in ("pdf", "doc"))
            self.places.mark(hit)
        body = getattr(hit, "body", None)
        if getattr(hit, "status", None) == "unavailable":
            self._say("이 파일이 있는 폴더를 지금 열 수 없습니다. 드라이브를 뺐거나 이름이 바뀌었을 수 있습니다.")
        elif hit.kind == "code" and body:
            self._show_code(hit, body)
        elif hit.kind == "doc" and body and rules.extension(hit.path) in rules.OFFICE_EXTENSIONS:
            self.settle.start()
        elif hit.kind == "doc" and body:
            self._show_text(body)
        elif hit.kind in ("image", "screenshot", "pdf", "audio", "video") and not getattr(hit, "is_dir", False):
            self.settle.start()
        else:
            self._say(self._about(hit))
            if rules.extension(hit.path) in rules.HANGUL_EXTENSIONS | rules.OFFICE_EXTENSIONS and not getattr(hit, "is_dir", False):
                self.settle.start()
        if turned is not None:
            self._turn_to(turned)

    def _turned(self, hit) -> int | None:
        """같은 문서를 다시 그리는데, 키워드의 줄을 눌러 다른 곳을 보고 있었으면 새 결과에서 그 키워드의 번호."""
        if self.hit is None or self.spot is self.hit or self.hit.path != hit.path or not hasattr(hit, "parts"):
            return None
        word = next((part.word for part in _together(self.hit)[0] if part.hit is self.spot), None)
        return next((i for i, part in enumerate(hit.parts) if part.word == word and part.hit is not None and part.hit.segment != "name"), None)

    def _turn_to(self, number: int) -> None:
        """문서에서 이 키워드를 찾은 쪽이나 부분을 보인다."""
        self.spot = self.hit.parts[number].hit
        self.places.mark(self.spot)
        self._show_place()
        if self.hit.kind == "doc" and self.spot.body and rules.extension(self.hit.path) in rules.OFFICE_EXTENSIONS:
            self.number += 1
            if self.loader is not None:
                self.loader.latest = self.number
            self._load()
        elif self.hit.kind == "doc" and self.spot.body:
            self._show_text(self.spot.body, terms(self.hit.parts[number].word))
        elif self.hit.kind == "pdf":
            self.number += 1
            if self.loader is not None:
                self.loader.latest = self.number
            self._load()

    def _using(self, hit) -> bool:
        """사용자가 재생하거나 자리를 옮긴 파일이다. 시간 막대에서 키워드를 고르고 있는 것도 같다."""
        return (self.media.used or self.media.bar.hasFocus()) and pathkey.key(self.media.path) == pathkey.key(hit.path) \
            and getattr(hit, "status", None) != "unavailable"

    def _show_place(self, pages: int = 0) -> None:
        hit = self.spot
        where = ""
        if hit.kind == "pdf" and hit.loc is not None and hit.segment in ("page", "page_image"):
            total = pages or int(float((getattr(hit, "info", None) or {}).get("pages") or 0))
            where = f"{total}쪽 중 {int(hit.loc)}쪽" if total else f"{int(hit.loc)}쪽"
        elif hit.kind == "pdf" and pages:
            where = f"{pages}쪽 중 1쪽"
        elif hit.segment == "chunk" and hit.loc:
            where = office.place(hit) or (f"{int(hit.loc)}번째 부분" if hit.loc > 1 else "")
        elif hit.segment == "cells" and hit.loc:
            where = f"{int(hit.loc)}번째 셀"
        note = (getattr(hit, "info", None) or {}).get("note") if getattr(hit, "body", None) or hit.loc is not None else None
        self.place.setText("\n".join(filter(None, (where, note))))
        self.place.setVisible(bool(where or note))

    def _about(self, hit) -> str:
        """내용으로 찾은 것이 아닌 결과(이름 일치, 폴더, 다른 종류의 파일)."""
        size, changed = getattr(hit, "size", None), getattr(hit, "mtime", None)
        lines = ["폴더 이름이 일치합니다." if getattr(hit, "is_dir", False) else "파일 이름이 일치합니다."]
        if size and not getattr(hit, "is_dir", False):
            lines.append(f"크기  {stats.size_text(size)}")
        if changed:
            lines.append(f"수정한 때  {time.strftime('%Y-%m-%d %H:%M', time.localtime(changed))}")
        return "\n".join(lines)

    def _say(self, text: str, offer_open: bool = False) -> None:
        self.message.setText(text)
        self.open_button.setVisible(offer_open)
        self.stack.setCurrentWidget(self.says)

    def _trouble(self, reason: str) -> None:
        if self.hit is None:
            return
        if reason:
            self._say(reason, offer_open=True)
        elif self.stack.currentWidget() is self.says:
            self.stack.setCurrentWidget(self.media)

    def _load(self) -> None:
        hit = self.hit
        if hit is None:
            return
        if self.loader is None:
            self.loader = Loader()
            self.thread_ = start_thread(self, self.loader)
            self._jobs.connect(self.loader.load)
            self.loader.ready.connect(self._loaded)
        ratio = self.devicePixelRatioF()
        size = QSize(max(320, round(self.stack.width() * ratio)), max(320, round(self.stack.height() * ratio)))
        what = {"pdf": "pdf", "audio": "check", "video": "check"}.get(hit.kind, "picture")
        if rules.extension(hit.path) in rules.HANGUL_EXTENSIONS | rules.OFFICE_EXTENSIONS:
            what = "office" if getattr(hit, "body", None) else "why"
        if what == "pdf":
            size.setWidth(min(2400, round(size.width() * 1.25)))
        at = self.spot
        page = int(at.loc) if at.loc is not None and at.segment in ("page", "page_image", "chunk") else 1
        self._jobs.emit(Job(self.number, what, hit.path, size, page, words=self.words, found=look.on_paper(self.colors),
                            lined=bool(self.colors.found_line), several=bool(getattr(hit, "parts", None)), index=self.index))

    def _loaded(self, answer: Answer) -> None:
        if answer.job.number != self.number or self.hit is None:
            return
        if answer.job.what == "why":
            if answer.why:
                self._say(f"{self._about(self.hit)}\n\n{answer.why}")
        elif answer.problem:
            self.media.close_file()
            self._say(answer.problem, offer_open=True)
        elif answer.job.what == "office":
            self._show_office(answer.shown, answer.job.page)
        elif answer.job.what == "check":
            self._play(self.hit, answer)
        else:
            if answer.job.what == "pdf":
                self._show_place(answer.pages)
            self.stack.setCurrentWidget(self.area)
            self.area.show_image(answer.image, answer.job.what == "pdf", answer.at)

    def _play(self, hit, answer: Answer) -> None:
        moments = _moments(hit)
        if self._using(hit):
            self.media.refresh(moments, answer.lines, self.words, answer.read_to, *_together(hit))
            self.media.used = self.media.used or self.media.bar.position > 0       # 새 결과의 처음 자리가 달라도, 여는 곳은 지금 보이는 시각이다
            return
        duration = duration_of(hit)
        start = look_at(hit, duration)
        self.media.show_lines(answer.lines, self.words, answer.read_to, start)
        self.stack.setCurrentWidget(self.media)
        self.media.open(hit.path, hit.kind == "video", moments, duration, start, *_together(hit))

    def _show_text(self, body: str, first: list[str] = ()) -> None:
        """`first`: 이 단어가 있는 곳을 먼저 보인다."""
        self.text.setPlainText(body)
        cursor = QTextCursor(self.text.document())
        cursor.select(QTextCursor.SelectionType.Document)
        block = cursor.blockFormat()
        block.setLineHeight(150, block.LineHeightTypes.ProportionalHeight.value)
        cursor.setBlockFormat(block)
        written = Written(self.text.toPlainText())         # 줄 끝 CRLF는 Qt가 한 글자로 바꾼다: 자리는 보이는 글에서 센다
        found = self._mark(self.text, written)
        self.stack.setCurrentWidget(self.text)
        self._reveal(self.text, written.find(list(first)) or found)

    def _show_office(self, shown: office_view.Shown, chunk: int) -> None:
        """시트와 슬라이드. 찾은 자리의 이름이 맨 위에 오게 하고, 찾은 말이 그 아래 보이지 않는 곳에 있으면 거기까지 내린다."""
        hit = self.spot
        if not any(number == chunk for sheet in shown.sheets for number, _ in sheet.lines):       # 그 사이 색인이 바뀌었다
            shown = office_view.arrange([(chunk, hit.body or "")], (hit.info or {}).get("places") or [])
        self._drawn = shown, chunk
        places = office_view.draw(self.text.document(), shown, self.colors)
        text = self.text.toPlainText()
        written = Written(text)
        found = self._mark(self.text, written)
        self.stack.setCurrentWidget(self.text)
        start, end = places.get(chunk, (0, 0))
        first = next((part.word for part in self.hit.parts if part.hit is hit), None) if hit is not self.hit else None
        found = (written.find(terms(first)) if first else []) or found
        marks = [mark for mark, (at, _) in zip(found, utf16(text, found)) if start <= at < end]
        marks = utf16(text, marks[:1])

        def bring() -> None:
            _stand(self.text, start, start)
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.value() + self.text.cursorRect().top() - look.PAD)
            for at, size in marks:
                _stand(self.text, at, at + size)

        self.text.held.show(bring)

    def _show_code(self, hit, body: str) -> None:
        numbered = hit.segment == "lines" and hit.loc is not None
        lines = body.split("\n")
        if _LINE_BREAKS.search(body):            # 줄 안의 다른 줄바꿈 글자를 Qt가 줄로 나누면 번호가 어긋난다
            lines = [_LINE_BREAKS.sub(" ", line.removesuffix("\r")) for line in lines]
        focus = getattr(hit, "focus", None)
        first = int(hit.loc) if numbered else 0
        at = int(focus if focus is not None else first) if numbered else 0
        self.code.setPlainText("\n".join(f"{'>' if first + i == at else ' '}{first + i:>5}  {line}" for i, line in enumerate(lines))
                               if numbered else body)
        found = self._mark(self.code, Written(self.code.toPlainText()))
        self.stack.setCurrentWidget(self.code)
        if numbered:
            def bring() -> None:
                self.code.setTextCursor(QTextCursor(self.code.document().findBlockByNumber(max(0, at - first))))
                self.code.centerCursor()

            self.code.held.show(bring)
        else:
            self._reveal(self.code, found)

    def _mark(self, view, written: Written) -> list[tuple[int, int]]:
        """일치한 단어를 노란색으로 굵게, MAX_MARKS개까지. 줄 번호는 빼고 찾는다. 찾은 자리 모두를 돌려준다."""
        text = view.toPlainText()
        out = []
        prefix = 8 if view is self.code and self.hit.segment == "lines" else 0
        found = written.find(self.words)
        if prefix and any(word[:1] == ">" or word[:1].isdigit() for word in self.words):
            found = [(start, size) for start, size in found if start - text.rfind("\n", 0, start) > prefix]
        bold = QTextCharFormat()
        bold.setFontWeight(QFont.Weight.Bold)
        ranges: dict[int, list[QTextLayout.FormatRange]] = {}
        for start, size in utf16(text, whole_letters(text, some_of(written, self.words, found, MAX_MARKS))):
            block = view.document().findBlock(start)
            while block.isValid() and (at := block.position()) < start + size:          # 여러 줄에 걸친 것은 줄마다
                part, begin = QTextLayout.FormatRange(), max(start, at)
                part.start, part.length, part.format = begin - at, min(start + size - begin, at + block.length() - 1 - begin), bold
                if part.length:
                    ranges.setdefault(block.blockNumber(), []).append(part)
                block = block.next()
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(view.document())
            selection.cursor.setPosition(start)
            selection.cursor.setPosition(start + size, QTextCursor.MoveMode.KeepAnchor)
            selection.format.setBackground(QColor(self.colors.found))
            selection.format.setForeground(QColor(self.colors.found_ink))
            selection.format.setFontUnderline(bool(self.colors.found_line))
            out.append(selection)
        view.setExtraSelections(out)
        # 겹쳐 칠하는 것(ExtraSelection)은 글의 자리를 다시 잡지 않아 굵은 글이 뒤의 글을 덮는다. 글의 서식을 바꾸면 복사한 글까지 굵어지므로 줄의 배치에만 넣는다
        changed = []
        for number, parts in ranges.items():
            block = view.document().findBlockByNumber(number)
            if block.layout().formats() != parts:
                block.layout().setFormats(parts)
                changed.append(block)
        if changed:          # 줄마다 부르면 그때마다 뒤를 모두 다시 놓는다: 처음부터 끝까지 한 번에
            view.document().markContentsDirty(changed[0].position(), changed[-1].position() + changed[-1].length() - changed[0].position())
        return found

    @staticmethod
    def _reveal(view, found: list[tuple[int, int]]) -> None:
        start, size = utf16(view.toPlainText(), found[:1])[0] if found else (0, 0)
        view.held.show(lambda: _stand(view, start, start + size))

    # 키보드

    def keyPressEvent(self, event):  # noqa: N802
        if held_enter(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and event.modifiers() in (
                Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier):
            self.open_requested.emit()
        else:
            super().keyPressEvent(event)

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.path._fit()

    def shutdown(self, until: float | None = None) -> bool:
        """앱을 끝낼 때: 읽던 것을 버리고 스레드를 끝낸다. `until`(time.monotonic, 없으면 5초 뒤)까지 모두 끝나면 True."""
        self.clear("")
        threads = [thread for thread in (self.thread_, self.media.thread_) if thread is not None]
        for thread in threads:
            thread.quit()
        until = time.monotonic() + 5 if until is None else until
        return all([end_thread(thread, until) for thread in threads])


def _stand(view, start: int, end: int) -> None:
    """커서를 start에 놓고 거기서 end까지 보이게 한다. 다 들어가지 않으면 앞쪽을 보인다."""
    for at in (end, start):
        cursor = QTextCursor(view.document())
        cursor.setPosition(at)
        view.setTextCursor(cursor)
        view.ensureCursorVisible()


def _moments(hit) -> list[Moment]:
    return list(getattr(hit, "moments", None) or [])


def _together(hit) -> tuple[list[Part], list[Spot]]:
    return list(getattr(hit, "parts", None) or []), list(getattr(hit, "spots", None) or [])


def _shown(hit) -> tuple:
    """미리보기에 보일 것 모두. 이것이 다르면 다시 그린다: 같은 자리라도 파일이 바뀌어 본문이 달라졌을 수 있고, 사진과 PDF는 다시 분석했으면 구간의 번호가
    다르다."""
    def one(found) -> tuple | None:
        return found and (found.segment, found.loc, getattr(found, "body", None), getattr(found, "focus", None), None if found.kind in TIMED else getattr(found, "segment_id", None))

    return hit.path, one(hit), _moments(hit), [(part.word, part.moments, one(part.hit)) for part in _together(hit)[0]], _together(hit)[1]


def duration_of(hit) -> float:
    try:
        return float((getattr(hit, "info", None) or {}).get("duration") or 0)
    except ValueError:
        return 0.0


