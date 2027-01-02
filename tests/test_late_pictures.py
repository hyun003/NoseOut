"""화면 처리가 늦어 앞 영상의 마지막 그림이 새 영상을 연 뒤에 도착해도, 새 영상이 나오는데 "재생할 수 없습니다"라고 하지 않는다.

진짜 재생 없이 재생기의 신호를 정한 차례로 준다. 그림은 재생기의 스레드에서 화면 스레드로 줄을 서서 오므로, 닫은 영상의 그림이 늦게 올 수 있다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtMultimedia", exc_type=ImportError)
from PySide6.QtCore import QEvent, QObject, QSize, Qt, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer, QVideoFrame  # noqa: E402

from noseout import preview  # noqa: E402
from noseout.searcher import Moment  # noqa: E402
from test_keyword_window import film, mouse  # noqa: E402
from test_ui import press, qt  # noqa: E402,F401

LOADED = QMediaPlayer.MediaStatus.LoadedMedia


class Player:
    """소리도 그림도 내지 않는 재생기."""

    def __init__(self):
        self.url = QUrl()

    def setSource(self, url):  # noqa: N802
        self.url = url

    def source(self):
        return self.url

    def hasVideo(self):  # noqa: N802
        return True

    def metaData(self):  # noqa: N802
        return QMediaMetaData()

    def pause(self):
        pass

    def position(self):
        return -1

    def setPosition(self, _milliseconds):  # noqa: N802
        pass


class Reader:
    latest = 0

    def __init__(self):
        self.put_ = []

    def put(self, number, frame, _size):
        self.put_.append((number, frame))


class Sink(QObject):
    """그림을 진짜처럼 화면 스레드의 줄에 세운다: 보낸 차례로, 화면이 한가해졌을 때 도착한다."""

    videoFrameChanged = Signal(QVideoFrame)

    def videoSize(self):  # noqa: N802
        return QSize(64, 36)


@pytest.fixture
def view(qt, monkeypatch):  # noqa: F811
    made = preview.MediaView()

    def make_player():
        if made.player is None:
            made.player, made.reader, made.sink = Player(), Reader(), Sink()
            made.sink.videoFrameChanged.connect(made._picture, Qt.ConnectionType.QueuedConnection)
        return True

    monkeypatch.setattr(made, "_make_player", make_player)
    made.said = []
    made.trouble.connect(made.said.append)
    yield made
    made.player = made.reader = None
    made.deleteLater()
    qt.sendPostedEvents(made, QEvent.Type.DeferredDelete)


def picture() -> QVideoFrame:
    image = QImage(64, 36, QImage.Format.Format_RGB32)
    image.fill(0)
    return QVideoFrame(image)


def send(view, count: int = 1) -> None:
    """재생기의 스레드가 그림을 보냈다. 화면은 아직 받지 않았다."""
    for _ in range(count):
        view.sink.videoFrameChanged.emit(picture())


def play_one(qt, view, name: str) -> None:  # noqa: F811
    view.open(name, True, [], 10.0, 0.0)
    view._status(LOADED)
    send(view)
    qt.processEvents()
    assert view._pictures == 1 and not view.waiting.isActive() and not any(view.said)


def test_a_late_picture_before_the_new_video_is_loaded(qt, view):  # noqa: F811
    play_one(qt, view, "앞.mp4")
    send(view)                                   # 앞 영상의 마지막 그림. 화면이 바빠 아직 도착하지 않았다
    view.open("뒤.mp4", True, [], 10.0, 0.0)
    shown = len(view.reader.put_)
    qt.processEvents()
    assert len(view.reader.put_) == shown        # 새 영상의 자리에 그리지 않는다
    view._status(LOADED)
    assert view.waiting.isActive()
    send(view, 3)
    qt.processEvents()
    assert view._pictures == 3 and not view.waiting.isActive() and not any(view.said)


def test_a_late_picture_after_the_new_video_is_loaded(qt, view):  # noqa: F811
    """새 영상을 읽어 들인 뒤에 도착한 앞 영상의 그림이 새 영상에서 그림이 나온 것으로 세어지지 않는다. 새 영상이 그림을 내지 못하면 그렇다고 말한다."""
    play_one(qt, view, "앞.mp4")
    send(view, 2)
    view.open("그림이 안 나오는.mp4", True, [], 10.0, 0.0)
    view._status(LOADED)                         # 화면이 앞 영상의 그림을 받기 전이다
    qt.processEvents()
    assert view._pictures == 0 and view.waiting.isActive()
    view._no_picture()
    assert view.said == [preview.NO_PICTURE]


def test_switching_quickly_keeps_each_video_apart(qt, view):  # noqa: F811
    """화면이 바쁜 동안 여러 번 바꿨다: 마지막 영상의 그림만 센다."""
    play_one(qt, view, "1.mp4")
    for name in ("2.mp4", "3.mp4", "4.mp4"):
        send(view, 2)
        view.open(name, True, [], 10.0, 0.0)
    view._status(LOADED)
    qt.processEvents()
    assert view._pictures == 0 and view.waiting.isActive()
    send(view)
    qt.processEvents()
    assert view._pictures == 1 and not view.waiting.isActive() and not any(view.said)


def test_the_note_goes_away_when_pictures_come_after_all(qt, view):  # noqa: F811
    """그림이 아주 늦게 왔다. 그 전에 앞 영상의 그림이 몇 장 왔더라도 안내를 거둔다."""
    play_one(qt, view, "앞.mp4")
    send(view)
    view.open("뒤.mp4", True, [], 10.0, 0.0)
    view._status(LOADED)
    view.waiting.stop()
    view._no_picture()                           # 기다리다 지쳤다
    qt.processEvents()
    assert view.said == [preview.NO_PICTURE]     # 앞 영상의 그림이 거두지 않는다
    send(view, 2)
    qt.processEvents()
    assert view.said == [preview.NO_PICTURE, ""]       # 한 번만 거둔다


def test_a_broken_file_is_told_once(qt, view):  # noqa: F811
    """재생기는 깨진 파일을 상태와 오류로 두 번 알린다."""
    for name in ("깨짐.mp4", "또 깨짐.mp4"):
        view.open(name, True, [], 10.0, 0.0)
        view._status(QMediaPlayer.MediaStatus.InvalidMedia)
        view._error(QMediaPlayer.Error.FormatError, "")
        view._status(QMediaPlayer.MediaStatus.InvalidMedia)
    assert view.said == [preview.BROKEN] * 2


@pytest.mark.parametrize("many", [False, True], ids=["one", "keywords"])
def test_another_video_opened_while_dragging_starts_where_it_should(qt, view, many):  # noqa: F811
    """막대를 끄는 사이 다른 영상이 열렸다. 앞 영상의 늦은 그림을 세지 않고, 손을 놓아도 새 영상의 자리가 바뀌지 않는다."""
    parts = film(places=((2,), (4,), ()), duration=10).parts if many else []
    view.resize(400, 300)
    view.open("앞.mp4", True, [Moment(2, 3, "frame")], 10.0, 2.0, parts)
    view._status(LOADED)
    bar = view.bar
    strip = bar.strip()
    mouse(bar, "press", strip.x() + 30, strip.center().y())
    mouse(bar, "move", strip.x() + strip.width() / 2, strip.center().y())
    assert view.following.isActive() and view._dragged == pytest.approx(5, abs=.1)
    send(view, 2)
    view.open("뒤.mp4", True, [Moment(7, 8, "frame")], 10.0, 7.0, parts)
    view._status(LOADED)
    qt.processEvents()
    assert view._pictures == 0 and view.waiting.isActive() and not view.following.isActive() and view._dragged is None
    mouse(bar, "move", strip.x() + 10, strip.center().y())
    mouse(bar, "release", strip.x() + 10, strip.center().y())
    assert view.bar.position == 7.0 and not view.used
    send(view)
    qt.processEvents()
    assert view._pictures == 1 and not any(view.said)
    if many:                                                  # 줄을 골라 옮기는 것도 새 영상의 것이다
        press(bar, Qt.Key.Key_Down)
        press(bar, Qt.Key.Key_Left)
        qt.processEvents()
        assert bar.row == 0 and bar.position == preview.shown_at(bar.parts[0].moments[0], 10) != 7.0 and view.used and not any(view.said)
