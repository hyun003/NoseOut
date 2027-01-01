"""화면 배율이 높아 작업 영역이 낮을 때도 창이 화면 안에 들어가고 아래 단추가 늘 보인다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea  # noqa: E402

from noseout import app, prefs  # noqa: E402
from test_ui import qt  # noqa: E402,F401

# 1920×1080의 150%와 200%, 1366×768의 125%, 아주 낮은 화면, 넓은 화면 (작업 표시줄 제외, 논리 픽셀)
AREAS = [(0, 0, 1280, 688), (0, 0, 960, 508), (0, 0, 1093, 582), (1280, 40, 800, 400), (0, 0, 2560, 1392)]


@pytest.fixture(params=AREAS, ids=lambda a: f"{a[2]}x{a[3]}")
def area(request, monkeypatch) -> QRect:
    area = QRect(*request.param)

    class Screen:
        def availableGeometry(self):
            return area

    for window in (app.SettingsDialog, app.SetupDialog):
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


def settings_dialog():
    folders = app.FoldersDialog([])
    return folders, app.SettingsDialog(folders, app.Settings, lambda values: None,
                                       prefs.Startup(prefs.MemoryRun(), exe=""))


def test_settings_fit_and_keep_their_buttons(qt, area):  # noqa: F811
    folders, dialog = settings_dialog()
    dialog.show()
    try:
        for tab in dialog.TABS:
            dialog.show_tab(tab)
            for inner in range(folders.tabs.count() if tab == "scope" else 1):
                folders.tabs.setCurrentIndex(inner)
                settle(qt)
                check(dialog, area, (dialog.ok_button, dialog.cancel_button, dialog.apply_button))
                for label in dialog.findChildren(QLabel):        # 줄여 넣느라 안내가 잘리지 않는다
                    if label.isVisible() and label.wordWrap() and label.text():
                        assert label.height() >= label.heightForWidth(label.width()), label.text()[:30]
        # 아래쪽에 있는 것도 스크롤해서 닿는다
        dialog.show_tab("scope")
        settle(qt)
        scroll = folders.findChild(QScrollArea)
        scroll.ensureWidgetVisible(folders.log)
        settle(qt)
        view = QRect(QPoint(0, 0), scroll.viewport().size())
        assert view.intersects(QRect(folders.log.mapTo(scroll.viewport(), QPoint(0, 0)), folders.log.size()))
        if area.height() > 1100:
            assert scroll.verticalScrollBar().maximum() == 0     # 넓은 화면에서는 전처럼 한눈에 보인다
    finally:
        dialog.close()
        dialog.parts.close_down()      # '영상·녹음' 탭을 열면 켜지는 스레드. 앱에서는 App.quit이 끈다


def test_first_setup_fits_with_many_folders(qt, area, tmp_path):  # noqa: F811
    dialog = app.SetupDialog([(f"폴더 {i}", f"D:\\{i}") for i in range(12)], "C:\\")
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
        assert dialog.chosen()[-1] == str(long) and len(dialog.chosen()) == 15
        assert [dialog.choices.itemAt(1 + i).widget() for i in range(15)] == [box for box, _ in dialog.boxes]
    finally:
        dialog.close()


def test_scrolling_over_a_choice_does_not_change_it(qt):  # noqa: F811
    folders, dialog = settings_dialog()
    changed = []
    folders.name_method_changed.connect(changed.append)
    dialog.resize(820, 400)
    dialog.show()
    try:
        dialog.show_tab("scope")
        folders.tabs.setCurrentIndex(3)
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
        dialog.close()
