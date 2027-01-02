"""화면 배율이 높아 작업 영역이 낮을 때도 창이 화면 안에 들어가고 아래 단추가 늘 보인다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QScrollArea  # noqa: E402

from noseout import app, controls, firstrun, look, prefs  # noqa: E402
from test_ui import qt  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("swept")

# 1920×1080의 150%와 200%, 1366×768의 125%, 아주 낮은 화면, 넓은 화면 (작업 표시줄 제외, 논리 픽셀)
AREAS = [(0, 0, 1280, 688), (0, 0, 960, 508), (0, 0, 1093, 582), (1280, 40, 800, 400), (0, 0, 2560, 1392)]


@pytest.fixture(params=AREAS, ids=lambda a: f"{a[2]}x{a[3]}")
def area(request, monkeypatch) -> QRect:
    area = QRect(*request.param)

    class Screen:
        def availableGeometry(self):
            return area

    for window in (app.SettingsDialog, firstrun.SetupDialog, app.LicenseDialog):
        monkeypatch.setattr(window, "screen", lambda self: Screen(), raising=False)
    return area


def settle(application) -> None:
    for _ in range(5):
        application.processEvents()


def check(window, area: QRect, buttons) -> None:
    assert area.contains(window.frameGeometry()), (area, window.frameGeometry())
    inside = QRect(QPoint(0, 0), window.size())
    for button in buttons:
        assert button.isVisible() and inside.contains(QRect(button.mapTo(window, QPoint(0, 0)), button.size()))


def close(dialog) -> None:
    dialog.close()
    if isinstance(dialog, app.SettingsDialog):
        dialog.parts.close_down()


def settings_dialog():
    folders = app.FoldersDialog([])
    return folders, app.SettingsDialog(folders, app.Settings, lambda values: None,
                                       prefs.Startup(prefs.MemoryRun(), exe=""))


def uncut(window) -> None:
    """줄여 넣느라 안내와 단추의 글이 잘리지 않는다."""
    for label in window.findChildren(QLabel):
        if label.isVisible() and label.wordWrap() and label.text():
            assert label.height() >= label.heightForWidth(label.width()), label.text()[:30]
    for button in window.findChildren(QAbstractButton):
        if button.isVisible():
            assert button.width() >= button.minimumSizeHint().width() and button.height() >= button.minimumSizeHint().height(), button.text()


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_settings_fit_and_keep_their_buttons(qt, area, scale, monkeypatch):  # noqa: F811
    monkeypatch.setattr(look, "_scale", scale)
    folders, dialog = settings_dialog()
    for i in range(20):                                          # 폴더 스무 개, 긴 이름
        folders.included.list.add(f"D:\\{'긴 폴더 이름 ' * 8}{i}")
    dialog.show()
    try:
        for tab in dialog.TABS:
            dialog.show_tab(tab)
            for fold in dialog.pages.currentWidget().findChildren(controls.Fold):
                fold.unfold()
            settle(qt)
            check(dialog, area, (dialog.close_button,))
            uncut(dialog)
            page = dialog.pages.currentWidget()
            assert page.horizontalScrollBar().maximum() == 0     # 옆으로 밀지 않아도 된다
            last = page.widget().findChildren(QAbstractButton)[-1]
            page.ensureWidgetVisible(last)                       # 아래쪽에 있는 것도 스크롤해서 닿는다
            settle(qt)
            view = QRect(QPoint(0, 0), page.viewport().size())
            assert view.intersects(QRect(last.mapTo(page.viewport(), QPoint(0, 0)), last.size()))
    finally:
        close(dialog)


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.25])
def test_first_setup_fits_with_many_folders(qt, area, tmp_path, scale, monkeypatch):  # noqa: F811
    monkeypatch.setattr(look, "_scale", scale)
    dialog = firstrun.SetupDialog([(f"폴더 {i}", f"D:\\{i}") for i in range(17)], "C:\\", lambda *a: None, lambda path: None)
    dialog.show()
    try:
        long = tmp_path / ("긴 이름 " * 20).strip()
        long.mkdir()
        for name in ("a", "b"):
            (tmp_path / name).mkdir()
            assert dialog.add_folder(str(tmp_path / name))
        assert dialog.add_folder(str(long))
        settle(qt)
        check(dialog, area, (dialog.ok_button, dialog.later_button))
        uncut(dialog)
        assert dialog.chosen()[-1] == str(long) and len(dialog.chosen()) == 3 and len(dialog.rows) == 20
        assert all(row.width() <= dialog.width() for row in dialog.rows)
    finally:
        close(dialog)


def test_scrolling_over_a_choice_does_not_change_it(qt):  # noqa: F811
    folders, dialog = settings_dialog()
    changed = []
    folders.name_method_changed.connect(changed.append)
    dialog.resize(700, 400)
    dialog.show()
    try:
        dialog.show_tab("scope")
        folders.fold.unfold()
        settle(qt)
        box = folders.method_box
        at = QPointF(box.rect().center())
        event = QWheelEvent(at, QPointF(box.mapToGlobal(at.toPoint())), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(box, event)
        settle(qt)
        assert box.currentIndex() == 0 and changed == []
        assert not event.isAccepted()                            # 스크롤이 이어 받는다
    finally:
        close(dialog)


@pytest.mark.parametrize("size", [(640, 312), (512, 336)], ids=lambda size: f"{size[0]}x{size[1]}")
def test_nothing_needs_sideways_scrolling_on_a_tiny_screen_with_large_text(qt, monkeypatch, size):  # noqa: F811
    """아주 작은 화면에서 배율 200%에 글자 225%: 설정의 모든 묶음과 첫 실행 창이 가로로 밀리지 않고, 글과 단추가 겹치거나 잘리지 않는다."""
    monkeypatch.setattr(look, "_scale", 2.25)

    class Screen:
        def availableGeometry(self):
            return QRect(0, 0, *size)

    for window in (app.SettingsDialog, firstrun.SetupDialog):
        monkeypatch.setattr(window, "screen", lambda self: Screen(), raising=False)
    _folders, dialog = settings_dialog()
    dialog.show()
    for fold in dialog.findChildren(controls.Fold):
        fold.unfold()
    dialog.show_stats({"ai": {"exists": True, "done": 12345, "partial": 12, "pending": 56, "failed": 3, "skipped": 7, "last": 1.8e9},
                       "names": {"exists": True, "files": 1234567, "folders": 123456, "checked_at": 1.8e9}}, {})
    for tab in dialog.TABS:
        dialog.show_tab(tab)
        settle(qt)
        area = dialog.pages.currentWidget()
        assert area.horizontalScrollBar().maximum() == 0, tab
        uncut(area.widget())
    texts = [*dialog.stats_labels.values()]
    for above, below in zip(texts, texts[1:]):
        assert above.geometry().bottom() < below.geometry().top() and above.height() >= above.document().size().height()
    close(dialog)
    setup = firstrun.SetupDialog([("문서", r"C:\사용자\이름\OneDrive\문서")], "C:\\", lambda *_: "", lambda path: None)
    setup.show()
    settle(qt)
    for area in setup.findChildren(QScrollArea):
        assert area.horizontalScrollBar().maximum() == 0
    uncut(setup)
    setup.counting.close()
    setup.close()


def test_a_button_that_does_not_fit_says_so_with_dots(qt):  # noqa: F811
    button = controls.button("드라이브나 폴더 추가")
    button.resize(button.sizeHint())
    assert button.shown() == "드라이브나 폴더 추가"
    button.resize(button.minimumSizeHint().width() // 2, button.sizeHint().height())
    assert button.shown().endswith("…") and button.text() == "드라이브나 폴더 추가"
    assert not button.grab().isNull()
