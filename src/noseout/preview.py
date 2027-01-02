"""검색 창 오른쪽의 미리보기: 영상·녹음 재생과 시간 막대, PDF 한 쪽, 사진, 문서·코드의 찾은 부분.

- 사진과 PDF는 loading.Loader가 자기 스레드에서 읽는다. 여기서는 받은 그림만 그린다.
- 재생은 QtMultimedia(FFmpeg)다. 장면은 직접 그린다: QVideoWidget은 숨었다가 다시 보이면 Windows에서 검게 남는다(Qt 6.12).
  다른 결과를 고르거나 창을 닫으면 멈추고 원본을 놓는다: 그 뒤에는 이름을 바꾸거나 지울 수 있다.
- 재생기를 불러오지 못하거나 이 PC가 풀지 못하는 영상이면 이유를 알리고 기본 프로그램으로 열게 한다.
"""

from __future__ import annotations

import atexit
import logging
import sys
import time

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPixmap, QPolygon, QTextCursor, QTextOption
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea,
                               QSizePolicy, QStackedWidget, QTextEdit, QVBoxLayout, QWidget)

from . import look, pathkey, rules, stats
from .controls import Button, Words
from .loading import Answer, FrameReader, Job, Loader
from .results import clock, find_words, held_enter, paint_strip, spans
from .searcher import Moment, look_at, shown_at
from .sentences import SentenceList, utf16

log = logging.getLogger("noseout")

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


class TimeBar(QWidget):
    """시간 막대. 노란 표시를 누르면 그 순간으로, 다른 곳을 누르면 그 자리로 간다. 초점이 있을 때 ←→는 순간 이동, Space는 재생·멈춤."""

    seek = Signal(float)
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

    def _fit(self) -> None:
        self.setFixedHeight(look.STRIP_WIDE + 10 + look.px(18))      # 막대 아래에 시각 한 줄

    def paint_with(self, colors: look.Look) -> None:
        self.colors = colors
        self._fit()
        self.update()

    def show_moments(self, moments: list[Moment], duration: float) -> None:
        self.moments, self.duration, self.position = list(moments), duration, 0.0
        self.setAccessibleDescription("나온 순간: " + ", ".join(moment_label(m, duration) for m in moments) if moments else "")
        self.update()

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
        times = sorted(shown_at(m, self.duration) for m in self.moments)
        if direction > 0:
            return next((t for t in times if t > self.position + 0.3), None)
        return next((t for t in reversed(times) if t < self.position - 1.0), times[0] if times else None)

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        strip = self.strip()
        paint_strip(painter, strip, self.moments, self.duration, self.colors)
        if self.duration > 0:
            x = min(strip.width() - 2, round(self.position / self.duration * strip.width()))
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
        bounds = spans(self.moments, self.duration, self.width())
        here = self.current()
        for index in sorted(range(len(self.moments)), key=lambda i: (i != here, i)):
            width = metrics.horizontalAdvance(moment_label(self.moments[index], self.duration)) + 4
            left, right = bounds[index]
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
        near = [(max(left - at.x(), at.x() - right, 0), i)
                for i, (left, right) in enumerate(spans(self.moments, self.duration, self.width()))]
        distance, index = min(near, default=(99, -1))
        return index if distance <= 6 else -1

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            return
        index = self._moment_at(event.position().toPoint())
        if index >= 0:
            self.seek.emit(shown_at(self.moments[index], self.duration))
        elif event.position().y() <= self.strip().bottom() + 3:
            self._seek_to(event.position().x())

    def mouseMoveEvent(self, event):  # noqa: N802
        over = self._moment_at(event.position().toPoint())
        self.setCursor(Qt.CursorShape.PointingHandCursor if over >= 0 else Qt.CursorShape.ArrowCursor)
        self.setToolTip("  ".join(t for t in (moment_label(self.moments[over], self.duration), self.moments[over].text) if t)
                        if over >= 0 else "")

    def _seek_to(self, x: float) -> None:
        self.seek.emit(min(max(x / max(1, self.width()), 0.0), 1.0) * self.duration)

    def keyPressEvent(self, event):  # noqa: N802
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.step.emit(1 if event.key() == Qt.Key.Key_Right else -1)
        elif event.key() == Qt.Key.Key_Space:
            self.toggle.emit()
        else:
            super().keyPressEvent(event)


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
        self.hint = QLabel("Ctrl+P 재생   Alt+← → 찾은 곳 이동")
        self.hint.setObjectName("sub")
        self.bar = TimeBar()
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
        inside.addWidget(self.bar)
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
        self.bar.seek.connect(self.go)
        self.bar.step.connect(self.step)
        self.bar.toggle.connect(self.toggle)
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

    def open(self, path: str, video: bool, moments: list[Moment], duration: float, start: float) -> None:
        """멈춘 채로 start를 보여 준다. 저절로 재생하지 않는다."""
        self.close_file()
        self.path, self.start, self.duration = path, start, duration
        self._show_moments(moments, duration)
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

    def _show_moments(self, moments: list[Moment], duration: float) -> None:
        self.bar.show_moments(moments, duration)
        self.hint.setText("Ctrl+P 재생   Alt+← → 찾은 곳 이동" if moments else "Ctrl+P 재생")

    def refresh(self, moments: list[Moment], lines: list, words: list[str], read_to: float | None) -> None:
        """열어 둔 파일의 순간과 문장만 바꾼다. 재생과 재생 위치는 그대로다."""
        at = self.bar.position
        self._show_moments(moments, self.duration)
        self.show_lines(lines, words, read_to, at)
        self._spare(not self.screen.isHidden())
        self.bar.set_position(at)

    def close_file(self) -> None:
        """재생을 멈추고 원본을 놓는다."""
        self.waiting.stop()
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
        if self.path and self._ready:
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

    def step(self, direction: int) -> None:
        to = self.bar.next_from(direction)
        if to is not None:
            self.go(to)

    def paint_with(self, colors: look.Look) -> None:
        self.play_button.colors = colors
        self.play_button.updateGeometry()
        self.bar.paint_with(colors)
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


class PictureArea(QScrollArea):
    def __init__(self):
        super().__init__()
        self.picture = Picture()
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWidget(self.picture)

    def show_image(self, image: QImage, fill_width: bool, at: float | None = None) -> None:
        self.picture.show_image(image, fill_width)
        self._fit()
        self.verticalScrollBar().setValue(round((at or 0) * self.picture.height()) - self.viewport().height() // 3)

    def _fit(self) -> None:
        width = self.viewport().width()
        height = self.picture.height_for(width) if self.picture.fill_width else self.viewport().height()
        self.picture.resize(width, height)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()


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
        self.words: list[str] = []
        self.number = 0               # 마지막으로 고른 결과의 번호: 늦게 온 답은 버린다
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
        self.text = QTextEdit()
        self.text.setAccessibleName("미리보기 글")
        self.text.setReadOnly(True)
        self.text.setTabChangesFocus(True)
        self.text.document().setDocumentMargin(24)
        self.code = QPlainTextEdit()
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
        self.path = PathLine()
        self.place = Words()              # 파일의 어디인지와, 일부만 읽었으면 그 까닭. 경로에 붙이면 긴 경로에서 가려진다
        self.place.setObjectName("sub")
        self.place.setContentsMargins(look.PAD, 0, look.PAD, 9)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack, 1)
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
        self.path.setFont(look.font())
        self.place.setFont(look.font(look.SMALL))
        self.message.setFont(look.font())
        self.path._fit()
        self.code.setFont(look.code_font())
        self.text.setFont(look.font())
        if self.hit is not None and self.stack.currentWidget() in (self.text, self.code):
            self._mark(self.stack.currentWidget())

    # 보여 주기

    def clear(self, message: str = "결과를 고르면 여기에 보입니다.") -> None:
        """재생을 멈추고 파일을 놓는다. 늦게 오는 답도 받지 않는다."""
        self.settle.stop()
        self.number += 1
        if self.loader is not None:
            self.loader.latest = self.number
        self.hit = self._playable = None
        self.media.close_file()
        self.media.show_lines([], [])
        self.area.picture.clear()
        self.path.setPlainText("")
        self.path.hide()
        self.place.hide()
        self._say(message)

    def show_hit(self, hit, words: list[str]) -> None:
        """같은 결과를 다시 고르면(이름 결과가 다시 그려질 때) 재생하던 것을 그대로 둔다."""
        if self.hit is not None and self.hit is hit and self.words == words:
            return
        same = self.hit is not None and (self.hit.path, self.hit.segment, self.hit.loc, self.words) == \
            (hit.path, hit.segment, hit.loc, words) and _moments(self.hit) == _moments(hit)
        if same:
            self.hit = hit
            return
        if self._using(hit):
            # 재생하던 영상·녹음을 이번에는 다르게 찾았다(분석이 끝나 내용으로도 찾음): 끊지 않고 순간과 문장만 바꾼다
            self.number += 1
            if self.loader is not None:
                self.loader.latest = self.number
            self.hit, self.words = hit, words
            self.settle.start()
            return
        self.clear("")
        self.hit, self.words = hit, words
        self.path.setPlainText(hit.path)
        self.path.show()
        self._show_place()
        body = getattr(hit, "body", None)
        if getattr(hit, "status", None) == "unavailable":
            self._say("이 파일이 있는 폴더를 지금 열 수 없습니다. 드라이브를 뺐거나 이름이 바뀌었을 수 있습니다.")
        elif hit.kind == "code" and body:
            self._show_code(hit, body)
        elif hit.kind == "doc" and body:
            self._show_text(body)
        elif hit.kind in ("image", "screenshot", "pdf", "audio", "video") and not getattr(hit, "is_dir", False):
            self.settle.start()
        else:
            self._say(self._about(hit))
            if rules.extension(hit.path) in rules.HANGUL_EXTENSIONS and not getattr(hit, "is_dir", False):
                self.settle.start()

    def _using(self, hit) -> bool:
        """사용자가 재생하거나 자리를 옮긴 파일이다."""
        return self.media.used and pathkey.key(self.media.path) == pathkey.key(hit.path) \
            and getattr(hit, "status", None) != "unavailable"

    def _show_place(self, pages: int = 0) -> None:
        hit = self.hit
        where = ""
        if hit.kind == "pdf" and hit.loc is not None and hit.segment in ("page", "page_image"):
            total = pages or int(float((getattr(hit, "info", None) or {}).get("pages") or 0))
            where = f"{total}쪽 중 {int(hit.loc)}쪽" if total else f"{int(hit.loc)}쪽"
        elif hit.kind == "pdf" and pages:
            where = f"{pages}쪽 중 1쪽"
        elif hit.segment == "chunk" and hit.loc and hit.loc > 1:
            where = f"{int(hit.loc)}번째 부분"
        elif hit.segment == "cells" and hit.loc:
            where = f"{int(hit.loc)}번째 셀"
        note = (getattr(hit, "info", None) or {}).get("note") if getattr(hit, "body", None) else None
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
        if rules.extension(hit.path) in rules.HANGUL_EXTENSIONS:
            what = "why"
        if what == "pdf":
            size.setWidth(min(2400, round(size.width() * 1.25)))
        page = int(hit.loc) if hit.loc is not None and hit.segment in ("page", "page_image") else 1
        self._jobs.emit(Job(self.number, what, hit.path, size, page, words=self.words, found=look.on_paper(self.colors),
                            lined=bool(self.colors.found_line), index=self.index))

    def _loaded(self, answer: Answer) -> None:
        if answer.job.number != self.number or self.hit is None:
            return
        if answer.job.what == "why":
            if answer.why:
                self._say(f"{self._about(self.hit)}\n\n{answer.why}")
        elif answer.problem:
            self.media.close_file()
            self._say(answer.problem, offer_open=True)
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
            self.media.refresh(moments, answer.lines, self.words, answer.read_to)
            return
        duration = duration_of(hit)
        start = look_at(hit, duration)
        self.media.show_lines(answer.lines, self.words, answer.read_to, start)
        self.stack.setCurrentWidget(self.media)
        self.media.open(hit.path, hit.kind == "video", moments, duration, start)

    def _show_text(self, body: str) -> None:
        self.text.setPlainText(body)
        cursor = QTextCursor(self.text.document())
        cursor.select(QTextCursor.SelectionType.Document)
        block = cursor.blockFormat()
        block.setLineHeight(150, block.LineHeightTypes.ProportionalHeight.value)
        cursor.setBlockFormat(block)
        self._mark(self.text)
        self.stack.setCurrentWidget(self.text)
        self._reveal(self.text, find_words(body, self.words))

    def _show_code(self, hit, body: str) -> None:
        numbered = hit.segment == "lines" and hit.loc is not None
        lines = body.split("\n")
        focus = getattr(hit, "focus", None)
        first = int(hit.loc) if numbered else 0
        at = int(focus if focus is not None else first) if numbered else 0
        self.code.setPlainText("\n".join(f"{'>' if first + i == at else ' '}{first + i:>5}  {line}" for i, line in enumerate(lines))
                               if numbered else body)
        self._mark(self.code)
        self.stack.setCurrentWidget(self.code)
        if numbered:
            block = self.code.document().findBlockByNumber(max(0, at - first))
            self.code.setTextCursor(QTextCursor(block))
            self.code.centerCursor()
        else:
            self._reveal(self.code, find_words(body, self.words))

    def _mark(self, view) -> None:
        """일치한 단어에 노란색. 줄 번호는 빼고 찾는다."""
        text = view.toPlainText()
        out = []
        prefix = 8 if view is self.code and self.hit.segment == "lines" else 0
        found = [f for f in find_words(text, self.words)[:500]
                 if not prefix or f[0] - (text.rfind("\n", 0, f[0]) + 1) >= prefix]
        for start, size in utf16(text, found):
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(view.document())
            selection.cursor.setPosition(start)
            selection.cursor.setPosition(start + size, QTextCursor.MoveMode.KeepAnchor)
            selection.format.setBackground(QColor(self.colors.found))
            selection.format.setForeground(QColor(self.colors.found_ink))
            selection.format.setFontUnderline(bool(self.colors.found_line))
            out.append(selection)
        view.setExtraSelections(out)

    @staticmethod
    def _reveal(view, found: list[tuple[int, int]]) -> None:
        cursor = QTextCursor(view.document())
        cursor.setPosition(utf16(view.toPlainText(), found[:1])[0][0] if found else 0)
        view.setTextCursor(cursor)
        view.ensureCursorVisible()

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


def _moments(hit) -> list[Moment]:
    return list(getattr(hit, "moments", None) or [])


def duration_of(hit) -> float:
    try:
        return float((getattr(hit, "info", None) or {}).get("duration") or 0)
    except ValueError:
        return 0.0


