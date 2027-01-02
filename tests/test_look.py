"""색과 글자 크기(look.py): 쓰는 짝마다 대비를 셈하고, 켠 채로 밝기와 텍스트 크기가 바뀌면 열려 있는 창이 모두 함께 바뀐다."""

import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics, QPalette  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QToolButton  # noqa: E402

from noseout import app, controls, look, start, updates  # noqa: E402
from test_settings import make_app, qt, wait_for  # noqa: E402,F401

SOURCE = Path(look.__file__).parent


def light(color: str) -> float:
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(one: str, other: str) -> float:
    a, b = sorted((light(one), light(other)), reverse=True)
    return (a + 0.05) / (b + 0.05)


WRITTEN = [("ink", "ground"), ("sub", "ground"), ("ink", "hover"), ("sub", "hover"), ("ink", "press"), ("chosen_ink", "chosen"),
           ("chosen_ink", "chosen_hover"), ("found_ink", "found")]
SEEN = [("edge", "ground"), ("ink", "ground"), ("edge", "hover"), ("off", "ground"), ("found", "strip"), ("found", "chosen_strip"),
        ("chosen_line", "chosen"), ("grip", "ground")]


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
def test_contrast(colors):
    for ink, ground in WRITTEN:
        assert contrast(getattr(colors, ink), getattr(colors, ground)) >= 4.5, (ink, ground)
    for line, ground in SEEN:                        # 단추와 체크 상자의 테두리, 초점, 시간 막대의 찾은 곳
        assert contrast(getattr(colors, line), getattr(colors, ground)) >= 3, (line, ground)
    # 켠 단추와 시간 막대는 바탕과 가까우면 테두리로 가린다
    assert contrast(colors.strip, colors.ground) >= 3 or contrast(colors.strip_edge, colors.ground) >= 3


def test_the_decided_colors():
    light_, dark = look.LIGHT, look.DARK
    assert [c.upper() for c in (light_.ground, light_.ink, light_.sub, light_.line, light_.edge, light_.chosen, light_.chosen_ink, light_.found,
                                light_.found_ink)] == \
        ["#F8F9FA", "#222831", "#5A626D", "#D6DADE", "#5A626D", "#393E46", "#F8F9FA", "#FFCE45", "#222831"]
    assert [c.upper() for c in (dark.ground, dark.ink, dark.sub, dark.line, dark.edge, dark.chosen, dark.chosen_ink, dark.found, dark.found_ink)] == \
        ["#222831", "#E6E8EA", "#AEB5BF", "#3A414B", "#AEB5BF", "#4A515C", "#FFFFFF", "#FFD369", "#222831"]


def test_colors_are_written_in_one_place_only():
    for path in SOURCE.glob("*.py"):
        if path.name != "look.py":
            assert not re.search(r"[\"'#]#[0-9a-fA-F]{6}\b", path.read_text(encoding="utf-8")), path.name


def test_high_contrast_uses_the_system_colors_only(qt):  # noqa: F811
    palette = qt.palette()
    allowed = {palette.color(group, role).name() for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Disabled) for role in
               (QPalette.ColorRole.Window, QPalette.ColorRole.WindowText, QPalette.ColorRole.Highlight, QPalette.ColorRole.HighlightedText)}
    made = look.system(palette)
    assert {getattr(made, name) for name in made.__dataclass_fields__} <= allowed


@pytest.fixture
def opened(make_app, tmp_path, monkeypatch):  # noqa: F811
    """검색 창, 설정, 라이선스, 첫 실행 창을 모두 연다."""
    folder = tmp_path / "문서"
    folder.mkdir()
    monkeypatch.setattr(app, "setup_candidates", lambda: [("문서", str(folder))])
    application, _ = make_app(app.Settings())
    application.setup = application._new_setup()
    application.window.show()
    application.show_settings("general")
    application.preferences.show_licenses()
    application.setup.show()
    yield application
    application.setup.counting.close()


def test_light_and_dark_change_every_window_together(opened, monkeypatch):
    windows = (opened.window.page, opened.preferences, opened.preferences.licenses, opened.setup)
    for colors in (look.DARK, look.LIGHT):
        monkeypatch.setattr(look, "current", lambda colors=colors: colors)
        opened.restyle()
        for window in windows:
            assert f"QWidget {{ background: {colors.ground};" in window.styleSheet()
        assert opened.window.preview.media.bar.colors is colors and opened.window.list.colors is colors
        # 그려진 것도 그 색이다
        for window in windows:
            image = window.grab().toImage()
            assert image.pixelColor(2, image.height() - 3).name().upper() == colors.ground


@pytest.mark.parametrize("scale", [1.5, 2.25])
def test_text_size_of_windows_is_followed_while_running(opened, monkeypatch, scale):
    before = opened.window.list.fontMetrics().height(), opened.preferences.nav.width()
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    opened._came_back(Qt.ApplicationState.ApplicationActive)         # 다른 앱에서 돌아왔다
    assert look.text_scale() == scale and look.px(look.TEXT) == round(14 * scale)
    for _ in range(4):
        QApplication.processEvents()
    assert opened.preferences.nav.width() > before[1]
    for window in (opened.window.page, opened.preferences, opened.setup):
        assert f"font-size: {look.px(look.SMALL)}px" in window.styleSheet()
    for window in (opened.preferences, opened.setup, opened.window):
        for one in window.findChildren(QAbstractButton):
            if one.isVisible() and one.text():
                assert one.height() >= QFontMetrics(look.font(look.SMALL)).height(), one.text()


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_result_rows_hold_their_lines(opened, monkeypatch, scale):
    """결과 한 줄과 격자 한 칸에 글자 줄이 다 들어간다."""
    monkeypatch.setattr(look, "_scale", scale)
    text, small = (QFontMetrics(look.font(size)).height() for size in (look.TEXT, look.SMALL))
    assert look.row_height(look.ROW) >= text + small + 4 and look.row_height(look.ROW_SAID) >= text + 2 * small + 4
    assert look.tile()[1] >= look.TILE_PICTURE[1] + 2 * small
    assert look.row_height(look.HEAD) >= small


def test_switches_say_on_and_off(qt):  # noqa: F811
    switch = controls.Switch("바뀐 파일 저절로 읽기")
    for on, word in ((False, "끔"), (True, "켬"), (False, "끔")):
        switch.setChecked(on)
        assert switch.accessibleDescription() == word and switch.accessibleName() == "바뀐 파일 저절로 읽기"
    switch.click()
    assert switch.isChecked() and switch.isCheckable() and switch.accessibleDescription() == "켬"
    switch.blockSignals(True)                 # 저장된 값을 다시 보일 때는 신호를 막고 바꾼다
    switch.setChecked(False)
    assert switch.accessibleDescription() == "끔"


def test_every_control_has_a_name(opened):
    for window in (opened.window, opened.preferences, opened.setup):
        for one in window.findChildren(QAbstractButton):
            assert one.accessibleName() or one.text() or not one.isVisibleTo(window), (type(one).__name__, one.objectName())


def test_flow_puts_what_does_not_fit_on_the_next_line(qt):  # noqa: F811
    from PySide6.QtWidgets import QWidget

    box, items = QWidget(), [controls.button("가나다라마바사") for _ in range(3)]
    flow = controls.buttons(*items)
    box.setLayout(flow)
    wide, one = sum(item.sizeHint().width() for item in items) + 16, items[0].sizeHint()
    flow.setGeometry(QRect(0, 0, wide, 200))
    assert len({item.y() for item in items}) == 1 and flow.heightForWidth(wide) == one.height()
    flow.setGeometry(QRect(0, 0, one.width() + 5, 300))
    assert len({item.y() for item in items}) == 3 and all(item.x() == 0 for item in items)


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_a_line_that_asks_is_not_cut_when_narrow(opened, monkeypatch, scale):
    """검색 창을 가장 좁게 줄여도 묻는 줄의 글이 끝까지 보이고, 단추가 글을 덮거나 창 밖으로 나가지 않는다."""
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    opened._came_back(Qt.ApplicationState.ApplicationActive)
    window = opened.window
    window.update_line.text.setText(updates.QUESTION)
    window.update_line.yes.show()
    window.update_line.no.show()
    window.ask.show_ask(start.Ask("media", "영상이 1,024개, 녹음이 2,048개 있습니다. 장면으로도 찾으려면 163MB를 받아야 합니다."))
    for line, other in ((window.update_line, window.ask), (window.ask, window.update_line)):
        other.hide()
        line.show()
        window.resize(window.minimumWidth(), window.height())
        for _ in range(6):
            QApplication.processEvents()
        assert line.text.height() >= line.text.heightForWidth(line.text.width()), line.objectName()
        taken = [line.text.geometry()]
        for one in line.findChildren(QAbstractButton):
            if one.isVisible():
                assert line.rect().contains(one.geometry()) and one.width() >= one.sizeHint().width(), one.text()
                assert not any(one.geometry().intersects(place) for place in taken), one.text()
                taken.append(one.geometry())
        assert len(taken) >= 3


@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_the_search_window_stays_on_the_screen_when_a_line_comes(opened, monkeypatch, scale):
    """가장 작은 창을 화면 맨 아래에 붙여 두었을 때 새 버전 줄이 나와도 아래가 화면 밖으로 나가지 않는다."""
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    monkeypatch.setattr(app, "screen_rects", lambda: [(0, 0, 1280, 688)])
    opened._came_back(Qt.ApplicationState.ApplicationActive)
    window, line = opened.window, opened.window.update_line
    for other in (window.ask, window.jobs, line):
        other.hide()

    def settle():
        for _ in range(6):
            QApplication.processEvents()

    settle()
    window.resize(window.minimumSizeHint())
    settle()
    window._settled_at = 0.0
    window.setGeometry(300, 688 - window.height(), window.width(), window.height())
    settle()
    small, before = window.geometry(), set(window.adjusted)
    assert small.y() + small.height() == 688
    with line.changing():
        line.text.setText(updates.QUESTION)
        for one in (line.yes, line.no):
            one.show()
        line.show()
    settle()
    now = window.geometry()
    assert now.height() > small.height() and now.y() + now.height() <= 688 and (now.x(), now.width()) == (small.x(), small.width())
    assert window.adjusted == before                 # 사용자가 옮긴 것이 아니다
    with line.changing():
        line.hide()
    settle()
    window.setGeometry(300, 688 - 100, window.width(), small.height())       # 일부러 화면 밖에 걸쳐 둔 창은 그대로 둔다
    settle()
    top = window.geometry().y()
    with line.changing():
        line.show()
    settle()
    assert window.geometry().y() == top


def test_windows_cannot_be_made_too_small_to_use(opened):
    for window, least in ((opened.preferences, (480, 380)), (opened.setup, (420, 360))):
        area = window.screen().availableGeometry()
        window.resize(1, 1)
        assert window.width() >= min(least[0], area.width() - 40) and window.height() >= min(least[1], area.height() - 60)


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_buttons_are_tall_enough_to_press(opened, monkeypatch, scale):
    """누르는 것은 모두 높이가 28px 이상이고 글자 크기를 따라 커진다. 아래의 줄과 도구 줄은 그래도 전처럼 낮다."""
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    opened._came_back(Qt.ApplicationState.ApplicationActive)
    window = opened.window
    window.show_name_results(window.request, "", [])
    for line in window.lines:
        line.show()
    for fold in opened.preferences.findChildren(controls.Fold):
        fold.unfold()
    for tab in opened.preferences.TABS:
        opened.preferences.show_tab(tab)
        for _ in range(6):
            QApplication.processEvents()
        for top in (window, opened.preferences, opened.preferences.licenses, opened.setup):
            for one in [*top.findChildren(QAbstractButton), *top.findChildren(QComboBox)]:
                if one.isVisible() and not isinstance(one, QToolButton) and one is not window.chip:       # ×는 Qt가 검색 칸 안에 그린다
                    assert one.height() >= look.px(28), (type(one).__name__, one.accessibleName(), one.height())
    assert window.preview.media.play_button.sizeHint().height() == look.px(28)
    assert window.open_button.parentWidget().height() == look.px(28) + 2 * look.BESIDE


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_the_search_window_holds_every_button_when_small(opened, monkeypatch, scale):
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    opened._came_back(Qt.ApplicationState.ApplicationActive)
    window = opened.window
    window.box.setText("지난달 PDF")
    window._send()
    window.close_button.show()
    window.analyze_button.show()
    window.resize(window.minimumSizeHint())
    for _ in range(6):
        QApplication.processEvents()
    for one in [*window.findChildren(app.FootButton), window.kind_filter, window.view_mode]:
        if one.isVisible():
            place = QRect(one.mapTo(window, QPoint()), one.size())
            assert window.rect().contains(place) and one.width() >= one.sizeHint().width(), one.accessibleName()
