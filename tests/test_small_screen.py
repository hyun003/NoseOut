"""아주 작은 화면(800x600의 150%와 200%)에서 글자를 크게 해도 검색 창이 화면을 넘지 않고, 아래의 단추와 알림이 보인다.
그리고 Enter 단추의 말이 실제로 하는 일과 같다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402

from noseout import app, look  # noqa: E402
from noseout import captures  # noqa: E402
from test_preview import Found, show, window  # noqa: E402,F401
from test_ui import qt, wait_for  # noqa: E402,F401

# 작업 표시줄을 뺀 넓이(논리 픽셀)와 글자 크기. 시험의 글꼴은 Windows의 것보다 넓어, 더 좁은 화면은 글자를 조금 덜 키워서 본다
SCREENS = [(533, 360, 2.0), (400, 300, 1.5)]


def rest(seconds: float = 0.05) -> None:
    wait_for(lambda: False, seconds)


def on_page(window, widget) -> QRect:  # noqa: F811
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size()).translated(window.geometry().topLeft())


@pytest.fixture
def small(window, monkeypatch, request):  # noqa: F811
    """`request.param`: 화면의 넓이. 창은 저장해 둔 자리(화면의 맨 아래)에서 열린다."""
    *size, scale = request.param
    area = QRect(0, 0, *size)
    monkeypatch.setattr(app, "screen_rects", lambda: [area.getRect()])
    monkeypatch.setattr(look, "_scale", scale)
    window.hide()
    window.restyle()
    window.geometries["small"] = [0, area.height(), 560, 460]
    window.apply_geometry()
    window.show()
    show(window, [Found(rf"C:\d\회의 {i}.txt", "doc", "chunk", 1.0, "회의") for i in range(5)])
    rest()
    return window, area


@pytest.mark.parametrize("small", SCREENS, indirect=True, ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_window_is_not_larger_than_the_screen(small):
    window, area = small  # noqa: F811
    assert window.width() <= area.width() and window.height() <= area.height() - app.prefs.TITLE_BAR
    window._place([0, area.height() - window.height(), window.width(), window.height()])
    window.hide()
    window.summon()
    rest()
    buttons = [button for button in window.foot_buttons if button.isVisible()]
    places = [on_page(window, button) for button in buttons]
    assert len(buttons) == 4 and all(area.contains(place) for place in places)
    assert not any(a.intersects(b) for i, a in enumerate(places) for b in places[i + 1:])
    assert all(button.width() >= button.sizeHint().width() for button in buttons)          # 글은 잘리지 않는다
    window.uses.tell("파일을 복사했습니다: {}", "회의 0.txt")
    rest()
    assert window.uses.told.isVisible() and on_page(window, window.uses.told).bottom() <= area.bottom()


@pytest.mark.parametrize("small", SCREENS[1:2], indirect=True)
def test_the_room_is_settled_once(small, monkeypatch):
    """목록의 높이를 줄이는 것이 다시 자리를 잡게 해 끝없이 되풀이되지 않는다."""
    window, _ = small  # noqa: F811
    made, real = [], window._make_room
    monkeypatch.setattr(window, "_make_room", lambda: (made.append(1), real()))
    window.page.layout().invalidate()
    window.page.updateGeometry()
    rest(0.2)
    assert len(made) < 6


@pytest.mark.parametrize("small", SCREENS[1:2], indirect=True)
def test_the_notice_is_seen_when_the_window_hangs_below_the_screen(small):
    window, area = small  # noqa: F811
    window._place([0, area.height() - 150, window.width(), window.height()])
    window.uses.tell("파일을 복사했습니다: {}", "회의 0.txt")
    rest()
    told = on_page(window, window.uses.told)
    assert told.bottom() <= area.bottom() and told.top() > window.geometry().top()


def test_an_ordinary_window_keeps_one_row_with_the_keys(window):  # noqa: F811
    rest()
    left, right = window.open_button, window.menu_button
    assert left.y() == right.y() and not any(button.tight for button in window.foot_buttons)
    foot = left.parentWidget()
    assert left.x() == look.PAD - 4 and right.geometry().right() == foot.width() - (look.PAD - 4) - 1
    window.resize(1, 1)
    rest()
    assert left.y() == right.y() and not left.tight            # 가장 작게 줄여도 보통 화면에서는 전과 같다


def test_enter_says_what_it_does(window, monkeypatch):  # noqa: F811
    """프로그램과 바로 가기는 Enter로 실행하지 않고 폴더에서 보인다. Ctrl+Enter와 같은 일이라 단추는 하나만 둔다."""
    monkeypatch.setattr(app.opener, "reveal", lambda path: shown.append(path))
    shown: list[str] = []
    names = ("계산기.exe", "게임.lnk", "메모.txt")
    show(window, [Found(rf"C:\d\{name}", "doc", "chunk", 1.0, "글") for name in names])
    for row, name in enumerate(names):
        window.list.setCurrentRow(row)
        program = not name.endswith(".txt")
        assert window.open_button.word == window.open_button.accessibleName() == ("폴더에서 보기" if program else "열기")
        assert window.reveal_button.isHidden() == program
        window.reveal_selected()                               # 단추가 없어도 Ctrl+Enter는 그대로 된다
        assert shown[-1].endswith(name)
    window.list.setCurrentRow(0)
    window.open_selected()
    assert shown[-1].endswith("계산기.exe")


@pytest.mark.parametrize("small", SCREENS, indirect=True, ids=lambda s: f"{s[0]}x{s[1]}")
def test_the_line_below_the_box_is_not_cut(small):
    """조건을 빼는 단추는 글을 줄이더라도 모두 보이고, 나머지 단추의 글은 잘리지 않는다."""
    window, _area = small  # noqa: F811

    def whole(*buttons) -> None:
        rest()
        every = [*buttons, window.kind_filter, window.view_mode]
        places = [on_page(window, button) for button in every]
        assert all(button.isVisible() and window.geometry().contains(place) for button, place in zip(every, places))
        assert not any(a.intersects(b) for i, a in enumerate(places) for b in places[i + 1:])
        assert all(button.width() >= button.sizeHint().width() for button in every)

    window.box.setText("작년 사진")
    window._send()
    whole(window.when.button)
    for part in window.when.parts.values():
        assert part.isVisible() and part.width() >= look.px(part.SIGN) + 14 and window.when.rect().contains(part.geometry())
    window.set_capture(QImage(8, 8, QImage.Format.Format_RGB32))
    window.show_capture_results(window.request, [], captures.NO_FFMPEG, True)
    whole(window.parts_button)
    assert "영상·녹음 읽기" in window.parts_button.accessibleName()
