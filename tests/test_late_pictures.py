"""화면 처리가 늦어 앞 영상의 마지막 그림이 새 영상을 연 뒤에 도착해도, 새 영상이 나오는데 "재생할 수 없습니다"라고 하지 않는다.

진짜 재생 없이 재생기의 신호를 정한 차례로 준다. 그림은 재생기의 스레드에서 화면 스레드로 줄을 서서 오므로, 닫은 영상의 그림이 늦게 올 수 있다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtMultimedia", exc_type=ImportError)
from PySide6.QtCore import QSize, QUrl  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer, QVideoFrame  # noqa: E402

from noseout import preview  # noqa: E402
from test_ui import qt  # noqa: E402,F401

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

    def setPosition(self, _milliseconds):  # noqa: N802
        pass


class Reader:
    latest = 0

    def __init__(self):
        self.put_ = []

    def put(self, number, frame, _size):
        self.put_.append((number, frame))


class Sink:
    def videoSize(self):  # noqa: N802
        return QSize(64, 36)


@pytest.fixture
def view(qt, monkeypatch):  # noqa: F811
    made = preview.MediaView()

    def make_player():
        if made.player is None:
            made.player, made.reader, made.sink = Player(), Reader(), Sink()
        return True

    monkeypatch.setattr(made, "_make_player", make_player)
    made.said = []
    made.trouble.connect(made.said.append)
    yield made
    made.player = made.reader = None


def picture() -> QVideoFrame:
    image = QImage(64, 36, QImage.Format.Format_RGB32)
    image.fill(0)
    return QVideoFrame(image)


def play_one(view, name: str) -> None:
    view.open(name, True, [], 10.0, 0.0)
    view._status(LOADED)
    view._picture(picture())
    assert not view.waiting.isActive() and view.said == [] or view.said[-1] == ""


def test_a_late_picture_before_the_new_video_is_loaded(view):
    play_one(view, "앞.mp4")
    view.open("뒤.mp4", True, [], 10.0, 0.0)
    shown = len(view.reader.put_)
    view._picture(picture())                     # 앞 영상의 것이다
    assert len(view.reader.put_) == shown        # 새 영상의 자리에 그리지 않는다
    view._status(LOADED)
    assert view.waiting.isActive()
    for _ in range(3):
        view._picture(picture())
    assert not view.waiting.isActive() and not any(view.said)


def test_a_late_picture_after_the_new_video_is_loaded(view):
    play_one(view, "앞.mp4")
    view.open("뒤.mp4", True, [], 10.0, 0.0)
    view._status(LOADED)
    view._picture(picture())                     # 앞 영상의 것이지만 여기서는 가릴 수 없다
    for _ in range(3):
        view._picture(picture())
    assert not view.waiting.isActive() and not any(view.said)


def test_the_note_goes_away_when_pictures_come_after_all(view):
    """그림이 아주 늦게 왔다. 그 전에 앞 영상의 그림이 몇 장 왔더라도 안내를 거둔다."""
    play_one(view, "앞.mp4")
    view.open("뒤.mp4", True, [], 10.0, 0.0)
    view._picture(picture())
    view._status(LOADED)
    view.waiting.stop()
    view._no_picture()                           # 기다리다 지쳤다
    assert view.said[-1] == preview.NO_PICTURE
    view._picture(picture())
    assert view.said[-1] == ""
    count = len(view.said)
    view._picture(picture())
    assert len(view.said) == count               # 한 번만 거둔다


def test_a_video_without_pictures_still_says_so(view):
    play_one(view, "앞.mp4")
    view.open("소리만 나오는.mp4", True, [], 10.0, 0.0)
    view._picture(picture())                     # 앞 영상의 것은 새 영상의 그림으로 치지 않는다
    view._status(LOADED)
    assert view.waiting.isActive()
    view._no_picture()
    assert view.said[-1] == preview.NO_PICTURE
