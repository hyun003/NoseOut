"""찾은 파일을 다른 곳에서 쓰기: 오른쪽 클릭 메뉴, 끌어다 놓기, Ctrl+C. 화면 바깥에서 돌고, 진짜 클립보드와 마우스는 쓰지 않는다
(진짜로 붙여 넣는 것은 test_real_clipboard.py)."""

import os
import stat
import struct
import threading
import time
import unicodedata
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QAction, QColor, QContextMenuEvent, QDragEnterEvent, QDropEvent, QKeySequence, QMouseEvent, QShortcut, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from noseout import app, look, opener, rules, uses
from noseout.results import HEAD, INDEX, MORE
from noseout.searcher import Moment
from test_preview import Found, answer, choose, found_name, show, window  # noqa: F401
from test_ui import qt, wait_for  # noqa: F401

CTRL, NONE = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.NoModifier
LEFT, NO_BUTTON = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
LONG = "C:\\" + "\\".join(["아주 긴 폴더 이름 " + "가" * 40] * 8) + "\\끝.txt"
PATHS = [r"C:\문서\보고서 최종.hwp", r"C:\a b\100% #1 [x] ;,+&'.txt", r"C:\사진\바다 😀🏖️.jpg", "C:\\" + unicodedata.normalize("NFD", "한글 폴더\\각.txt"),
         LONG, r"D:\%41%20.txt", r"\\Server\공유 폴더\a#b%20.txt", r"\\서버\공유\가.txt", r"\\ＮＡＳ\s\a.txt", r"\\my_nas\s\a.txt", r"\\wsl$\Ubuntu\a",
         r"\\192.168.0.3\c$\a.txt", "C:\\", r"C:\폴더"]


def files_in(contents) -> list[str]:
    """CF_HDROP을 Windows가 읽는 대로 읽는다."""
    data = dict(contents)[uses.CF_HDROP]
    start, _, _, _, wide = struct.unpack_from("<IiiII", data)
    assert wide and data.endswith(b"\0\0\0\0")
    return data[start:].decode("utf-16-le").rstrip("\0").split("\0")


def text_in(contents) -> str:
    data = dict(contents)[uses.CF_UNICODETEXT].decode("utf-16-le")
    assert data.endswith("\0")
    return data[:-1]


# 넘길 내용


@pytest.mark.parametrize("path", PATHS)
def test_a_copied_file_is_a_file_first_and_its_path_as_text(path):
    contents = uses.clipboard_file(path)
    assert [kind for kind, _ in contents] == [uses.CF_HDROP, "Preferred DropEffect", uses.CF_UNICODETEXT]
    assert files_in(contents) == [path] and text_in(contents) == path
    assert struct.unpack("<I", dict(contents)["Preferred DropEffect"]) == (1,)            # 복사만: 잘라내기(2)가 아니다
    assert [kind for kind, _ in uses.clipboard_text(path)] == [uses.CF_UNICODETEXT] and text_in(uses.clipboard_text(path)) == path


@pytest.mark.parametrize("path", PATHS)
def test_a_dragged_file_is_only_a_file_and_keeps_its_path(path):
    """Qt는 놓는 쪽에 toNativeSeparators(toLocalFile())을 파일 목록으로 준다. 형식이 하나뿐일 때만 file:// 주소를 글로 함께 주지 않는다."""
    mime = uses.dragged(path)
    assert mime.formats() == ["text/uri-list"] and len(mime.urls()) == 1
    assert mime.urls()[0].isLocalFile() and mime.urls()[0].toLocalFile().replace("/", "\\") == path


def test_paths_with_mixed_separators_are_given_as_windows_writes_them():
    assert files_in(uses.clipboard_file("C:/가/나.txt")) == [r"C:\가\나.txt"] and text_in(uses.clipboard_text("C:/가/나.txt")) == r"C:\가\나.txt"


def test_the_clipboard_is_never_touched_without_a_real_screen(qt, monkeypatch):  # noqa: F811
    """시험이 쓰는 사람의 클립보드를 바꾸지 않게: 화면 없는 Qt에서는 Windows를 부르지 않는다."""
    monkeypatch.undo()
    monkeypatch.setattr(uses.ctypes, "WinDLL", lambda *_: pytest.fail("Windows를 불렀다"))
    assert uses.put(uses.clipboard_text("x")) is False


# 파일의 상태


def test_condition_tells_gone_away_and_cloud_without_opening(tmp_path, monkeypatch):
    here = tmp_path / "가 #1.txt"
    here.write_text("x")
    monkeypatch.setattr("builtins.open", lambda *a, **k: pytest.fail("파일을 열었다"))
    assert uses.condition(str(here)) == "" and uses.condition(str(tmp_path)) == ""
    assert uses.condition(str(tmp_path / "없음.txt")) == uses.GONE
    free = next(f"{letter}:\\" for letter in "QWXYZJKLMNOP" if not os.path.exists(f"{letter}:\\"))
    assert uses.condition(free + "a.txt") == uses.AWAY
    monkeypatch.setattr(uses.os, "stat", lambda *a, **k: SimpleNamespace(st_file_attributes=0x400000, st_mode=stat.S_IFREG))
    assert uses.condition(str(here)) == uses.CLOUD


def test_a_drive_that_does_not_answer_does_not_freeze_the_window(monkeypatch):
    let_go = threading.Event()
    monkeypatch.setattr(uses, "_condition", lambda path: let_go.wait(5) and "" or "")
    began = time.monotonic()
    assert uses.condition(r"\\끊긴 서버\s\a.txt") == ""
    assert time.monotonic() - began < 1
    let_go.set()


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_a_long_path_is_not_called_gone(tmp_path, monkeypatch):
    monkeypatch.setattr(uses.scope, "too_long", lambda path: True)
    assert uses.condition(str(tmp_path / "없음.txt")) == uses.LONG


# 창


@pytest.fixture
def copied(no_real_clipboard):
    return no_real_clipboard


@pytest.fixture
def used(monkeypatch):
    """연 것과 탐색기로 본 것."""
    used = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, page=None, seconds=None: used.append(("open", path, page, seconds)))
    monkeypatch.setattr(app.opener, "reveal", lambda path: used.append(("reveal", path)))
    monkeypatch.setattr(app.opener, "open_folder", lambda path: used.append(("folder", path)))
    return used


def activate(window) -> None:  # noqa: F811
    """단축키는 활성 창에서만 듣는다."""
    window.activateWindow()
    assert wait_for(window.isActiveWindow, 5)


@pytest.fixture
def found(window, tmp_path):  # noqa: F811
    """진짜로 있는 글 파일 5개를 찾은 창."""
    hits = []
    for i in range(5):
        path = tmp_path / f"얼룩말 {i}.txt"
        path.write_text("얼룩말", encoding="utf-8")
        hits.append(Found(str(path), "doc", "chunk", 1.0, f"«얼룩말» {i}", body=f"초원의 얼룩말 {i}"))
    show(window, hits)
    activate(window)
    return window


def view_of(window):  # noqa: F811
    return window.views.currentWidget()


def place_of(window, row: int) -> QPoint:  # noqa: F811
    view = view_of(window)
    return view.visualItemRect(window.items[row] if view is window.list else view.item(row)).center()


def right_click(window, row: int):  # noqa: F811
    """Windows가 보내는 차례대로: 누름, 놓음, 메뉴."""
    view, at = view_of(window), place_of(window, row)
    QTest.mouseClick(view.viewport(), Qt.MouseButton.RightButton, NONE, at)
    ask_menu(view.viewport(), at)
    return window.uses.menu


def ask_menu(widget, at: QPoint = QPoint(), reason=QContextMenuEvent.Reason.Mouse) -> bool:
    event = QContextMenuEvent(reason, at, widget.mapToGlobal(at))
    return QApplication.sendEvent(widget, event)


def words_in(menu) -> list[str]:
    return [action.text() for action in menu.actions() if not action.isSeparator()]


def item(menu, text: str) -> QAction:
    return next(action for action in menu.actions() if action.text().split("\t")[0] == text)


def usable(menu) -> list[str]:
    return [action.text().split("\t")[0] for action in menu.actions() if action.isEnabled() and not action.isSeparator()]


PLAIN = ["열기\tEnter", "폴더에서 보기\tCtrl+Enter", "파일 복사\tCtrl+C", "경로 복사"]


@pytest.mark.parametrize("view", ["list", "grid"])
def test_right_click_chooses_the_row_and_opens_its_menu(found, used, copied, view):
    found.set_view(view)
    menu = right_click(found, 3)
    assert words_in(menu) == PLAIN and menu.isVisible() and found.touched and found.current_hit() is found.hits[3]
    assert not found.expanded and not used and not copied           # 미리보기를 열어 창을 넓히지 않는다
    item(menu, "열기").trigger()
    item(menu, "폴더에서 보기").trigger()
    path = found.hits[3].path
    assert used == [("open", path, None, None), ("reveal", path)]
    item(menu, "파일 복사").trigger()
    item(menu, "경로 복사").trigger()
    assert files_in(copied[0]) == [path] and [kind for kind, _ in copied[1]] == [uses.CF_UNICODETEXT] and text_in(copied[1]) == path
    menu.close()


def test_right_click_changes_an_open_preview_with_the_row(found):
    choose(found, found.hits[0].path)
    right_click(found, 2).close()
    assert found.preview.hit is found.hits[2] and found.picked == app._key(found.hits[2])


def test_the_menu_works_on_the_file_it_was_opened_for(found, used, copied):
    """메뉴가 열린 동안 결과가 새로 와도, 말이 바뀌어도, 목록이 비어도 창은 남고 그때의 파일에 대해 한다."""
    path = found.hits[1].path
    menu = right_click(found, 1)
    show(found, [Found(r"d\다른 것.txt", "doc", "chunk", 1.0, "다른")], "사자")
    answer(found, "이름", [])
    found.invalidate_results()
    wait_for(lambda: False, 0.05)
    assert found.isVisible() and menu.isVisible()
    item(menu, "열기").trigger()
    item(menu, "파일 복사").trigger()
    assert used == [("open", path, None, None)] and files_in(copied[0]) == [path]


def test_no_menu_for_a_row_found_with_other_words(found, used):
    found.debounce.setInterval(10**6)
    found.box.setText("사자")
    assert right_click(found, 1) is None
    assert found.text == "사자"                                   # Enter와 같다: 기다리던 검색을 바로 보낸다


def test_no_menu_where_there_is_no_file(window):  # noqa: F811
    show(window, [Found(r"d\1.txt", "doc", "chunk", 1.0, "얼룩말")])
    answer(window, "이름", [found_name(rf"d\얼룩말 {i:02}.zip") for i in range(12)])
    for kind in (HEAD, MORE):
        row = next(window.list.item(i) for i in range(window.list.count()) if window.list.item(i).data(INDEX) == kind)
        window.list.scrollToItem(row)
        ask_menu(window.list.viewport(), window.list.visualItemRect(row).center())
        assert window.uses.menu is None
    window.list.setCurrentItem(next(i for i in window.nav if i.data(INDEX) == MORE))
    window.pick()
    ask_menu(window.list, reason=QContextMenuEvent.Reason.Keyboard)
    assert window.uses.menu is None


@pytest.mark.parametrize("view", ["list", "grid"])
def test_menu_key_opens_the_menu_of_the_chosen_row_inside_the_window(found, view):
    found.set_view(view)
    choose(found, found.hits[2].path)
    for widget in (view_of(found), found.box):
        ask_menu(widget, reason=QContextMenuEvent.Reason.Keyboard)
        menu = found.uses.menu
        assert menu is not None and item(menu, "열기") and view_of(found).viewport().rect().contains(
            view_of(found).viewport().mapFromGlobal(menu.pos()) - QPoint(0, 1))
        menu.close()


def test_menu_key_while_typing_is_still_the_menu_of_the_search_box(found, monkeypatch):
    shown = []
    monkeypatch.setattr(found.box, "menu", lambda: shown.append(1) or SimpleNamespace(exec=lambda *_: None, deleteLater=lambda: None))
    ask_menu(found.box, reason=QContextMenuEvent.Reason.Keyboard)
    found.move_selection(1)
    found.box.selectAll()
    ask_menu(found.box, reason=QContextMenuEvent.Reason.Keyboard)
    ask_menu(found.box)                                            # 마우스로 누른 것은 늘 검색 칸의 것이다
    assert len(shown) == 3 and found.uses.menu is None


def test_menu_can_be_used_with_the_keyboard_alone(found, used):
    choose(found, found.hits[2].path)
    ask_menu(found.box, reason=QContextMenuEvent.Reason.Keyboard)
    menu = found.uses.menu
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Return):
        QTest.keyClick(menu, key)
    assert used == [("reveal", found.hits[2].path)] and not menu.isVisible()


def test_escape_closes_the_menu_but_not_the_window(found):
    menu = right_click(found, 1)
    QTest.keyClick(menu, Qt.Key.Key_Escape)
    assert not menu.isVisible() and found.isVisible() and found.uses.menu is None
    assert not next(s for s in found.findChildren(QShortcut) if s.key() == QKeySequence("Escape")).autoRepeat()      # 누르고 있어도 창까지 닫히지 않는다


def test_hiding_the_window_closes_the_menu(found):
    menu = right_click(found, 1)
    found.hide()
    assert not menu.isVisible() and found.uses.menu is None


@pytest.mark.parametrize("state, can", [
    (uses.GONE, ["경로 복사"]), (uses.AWAY, ["경로 복사"]), (uses.LONG, ["파일 복사", "경로 복사"]),
    (uses.CLOUD, ["열기", "폴더에서 보기", "파일 복사", "경로 복사"])])
def test_what_the_menu_offers_when_the_file_is_not_simply_there(found, monkeypatch, state, can):
    monkeypatch.setattr(uses, "condition", lambda path: state)
    menu = right_click(found, 0)
    assert words_in(menu) == [uses.NOTES[state], *PLAIN] and usable(menu) == can


def test_a_result_in_a_folder_that_cannot_be_reached(window):  # noqa: F811
    window.box.setText("얼룩말")
    window._send()
    window.show_name_results(window.request, "얼룩말", [found_name(r"E:\얼룩말", "folder", is_dir=True, status="unavailable")])
    window.show_results(window.request, "얼룩말", [])
    menu = right_click(window, 0)
    assert words_in(menu)[0] == uses.NOTES[uses.AWAY] and "폴더 복사\tCtrl+C" in words_in(menu) and usable(menu) == ["경로 복사"]


@pytest.fixture
def film(window, tmp_path):  # noqa: F811
    path = tmp_path / "강의.mp4"
    path.write_bytes(b"x")
    hit = Found(str(path), "video", "frame", 130.0, None, moments=[Moment(128.0, 140.0, "frame"), Moment(300.0, 310.0, "frame")],
                info={"duration": 600.0})
    show(window, [hit])
    return window


def test_open_from_this_moment_only_when_the_program_can(film, used, monkeypatch):
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: False)
    assert words_in(film.uses.menu_for(film.hits[0])) == PLAIN
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: True)
    menu = film.uses.menu_for(film.hits[0])
    assert words_in(menu) == ["이 순간부터 열기 (2:10)\tEnter", "처음부터 열기", *PLAIN[1:]]
    item(menu, "이 순간부터 열기 (2:10)").trigger()
    film.open_selected()                                           # Enter와 같은 것이라고 적었다
    item(menu, "처음부터 열기").trigger()
    path = film.hits[0].path
    assert used == [("open", path, None, 130.0), ("open", path, None, 130.0), ("open", path, None, None)]


def test_this_moment_is_the_one_being_looked_at(film, monkeypatch):
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: True)
    hit, media = film.hits[0], film.preview.media
    film.preview.hit = hit
    media.bar.show_moments(hit.moments, 600.0)
    media.bar.set_position(305.0)
    assert film.uses.moment(hit) == 130.0                          # 사용자가 옮긴 것이 아니다
    media.used = True
    assert film.uses.moment(hit) == 300.0 and words_in(film.uses.menu_for(hit))[0] == "이 순간부터 열기 (5:00)"      # Enter와 달라 적지 않는다
    media.bar.set_position(135.0)
    assert film.uses.moment(hit) == 130.0


def test_starts_at_asks_what_opening_really_does(tmp_path, monkeypatch):
    exe = tmp_path / "vlc.exe"
    for name, there, expected in (("vlc.exe", True, True), ("vlc.exe", False, False), ("wmplayer.exe", True, False)):
        exe.unlink(missing_ok=True)
        program = tmp_path / name
        if there:
            program.write_bytes(b"")
        monkeypatch.setattr(opener, "handler_for", lambda path: opener.Handler(str(program), "재생기", ""))
        assert opener.starts_at(r"d\a.mp4", 10.0) is expected


def test_menu_follows_the_colors_of_the_app(qt):  # noqa: F811
    for colors in (look.LIGHT, look.DARK):
        sheet = look.menu_sheet(colors)
        assert all(color in sheet for color in (colors.ground, colors.ink, colors.edge, colors.chosen, colors.off)) and colors.found not in sheet


def test_menu_has_no_shadow_and_is_named_for_screen_readers(found):
    menu = right_click(found, 1)
    assert menu.windowFlags() & Qt.WindowType.NoDropShadowWindowHint and not menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    assert "얼룩말 1.txt" in menu.accessibleName()


# Ctrl+C


def ctrl_c(widget) -> None:
    QTest.keyClick(widget, Qt.Key.Key_C, CTRL)


@pytest.fixture
def copied_text(monkeypatch):
    """글 칸이 스스로 복사하는지만 본다: 화면 없는 Qt의 클립보드는 이 프로세스 안에만 있다."""
    from PySide6.QtGui import QGuiApplication

    assert QGuiApplication.platformName() == "offscreen"
    QGuiApplication.clipboard().clear()
    yield lambda: QGuiApplication.clipboard().text()
    QGuiApplication.clipboard().clear()


def test_ctrl_c_copies_the_result_enter_would_open(found, copied, copied_text):
    found.box.setFocus()
    ctrl_c(found.box)
    assert files_in(copied[0]) == [found.hits[0].path] and text_in(copied[0]) == found.hits[0].path
    QTest.keyClick(found.box, Qt.Key.Key_Down)
    QTest.keyClick(found.box, Qt.Key.Key_Down)
    ctrl_c(found.box)
    found.list.setFocus()
    ctrl_c(found.list)
    assert [files_in(one) for one in copied[1:]] == [[found.hits[1].path]] * 2 and copied_text() == ""


def test_chosen_text_in_the_search_box_comes_first(found, copied, copied_text):
    found.move_selection(1)
    found.box.setFocus()
    found.box.setSelection(0, 2)
    ctrl_c(found.box)
    assert copied == [] and copied_text() == "얼룩"


def test_text_chosen_by_the_window_itself_does_not_hide_the_chosen_file(found, copied, copied_text):
    """단축키로 창을 부르면 검색 칸의 글이 저절로 골라진다. 그 뒤 ↓로 결과를 고르고 누르면 파일이다."""
    found.summon()
    ctrl_c(found.box)
    assert copied == [] and copied_text() == "얼룩말"
    QTest.keyClick(found.box, Qt.Key.Key_Down)
    ctrl_c(found.box)
    assert files_in(copied[0]) == [found.hits[0].path]
    found.box.setSelection(0, 1)
    ctrl_c(found.box)
    assert len(copied) == 1 and copied_text() == "얼"


@pytest.mark.parametrize("name", ["text", "path"])
def test_chosen_text_in_the_preview_comes_first(found, copied, copied_text, name):
    choose(found, found.hits[1].path)
    widget = getattr(found.preview, name)
    widget.setFocus()
    ctrl_c(widget)
    assert files_in(copied[0]) == [found.hits[1].path]
    cursor = widget.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(3, QTextCursor.MoveMode.KeepAnchor)
    widget.setTextCursor(cursor)
    ctrl_c(widget)
    assert len(copied) == 1 and copied_text() == widget.toPlainText()[:3]


def test_ctrl_c_follows_the_rule_of_enter(found, copied):
    """다른 말을 친 바로 뒤에는 이전 결과를 복사하지 않는다. 결과가 없어도 아무 일이 없다."""
    found.debounce.setInterval(10**6)
    found.box.setText("사자")
    ctrl_c(found.box)
    found.show_results(found.request, "사자", [])
    ctrl_c(found.box)
    assert copied == [] and found.uses.told.isHidden()


@pytest.mark.parametrize("state", [uses.GONE, uses.AWAY])
def test_a_file_that_is_not_there_leaves_the_clipboard_alone(found, copied, monkeypatch, state):
    monkeypatch.setattr(uses, "condition", lambda path: state)
    ctrl_c(found.box)
    assert copied == [] and uses.NOTES[state] in found.uses.told.text()


def test_a_cloud_file_is_copied_without_downloading(found, copied, monkeypatch):
    monkeypatch.setattr(uses, "condition", lambda path: uses.CLOUD)
    ctrl_c(found.box)
    assert files_in(copied[0]) == [found.hits[0].path] and "붙여 넣으면 내려받습니다" in found.uses.told.text()


def test_a_busy_clipboard_is_told(found, monkeypatch):
    monkeypatch.setattr(uses, "put", lambda *_: False)
    ctrl_c(found.box)
    assert "복사하지 못했습니다" in found.uses.told.text()


# 알림 한 줄


def test_the_notice_covers_the_lines_below_and_moves_nothing(found):
    before = found.list.geometry(), found.size()
    ctrl_c(found.box)
    told = found.uses.told
    assert told.isVisible() and told.text() == "파일을 복사했습니다: 얼룩말 0.txt" and (found.list.geometry(), found.size()) == before
    found.status.setText("다른 안내")
    found.jobs.show_doing(app.start.Doing("120개 가운데 3개를 읽었습니다.", "pause"))
    assert wait_for(lambda: told.geometry().contains(found.jobs.geometry()) and told.geometry().contains(found.status.geometry()), 2)
    foot = found.settings_button.parentWidget()
    assert told.geometry().bottom() == foot.geometry().top() - 1 and found.page.childAt(found.jobs.geometry().center()) is told
    told.clock.setInterval(1)
    told.clock.start()
    assert wait_for(lambda: told.isHidden(), 2) and found.status.isVisible() and found.jobs.isVisible()


def test_a_long_name_stays_on_one_line(window, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(look, "_scale", 2.0)
    window.restyle()
    path = tmp_path / ("아주 긴 이름 " * 12 + ".txt")
    path.write_text("x")
    activate(window)
    show(window, [Found(str(path), "doc", "chunk", 1.0, "얼룩말")])
    ctrl_c(window.box)
    told = window.uses.told
    lines = told.heightForWidth(window.page.width()) - 12
    assert lines < 1.5 * told.fontMetrics().height() and "…" in told.text() and path.name in told.accessibleName()


# 끌어다 놓기


@pytest.fixture
def drags(monkeypatch):
    """끌기가 시작되면 넘길 것을 적는다. 진짜 끌기는 하지 않는다."""
    drags = []
    monkeypatch.setattr(uses.Uses, "run_drag", staticmethod(lambda drag: drags.append([url.toLocalFile().replace("/", "\\") for url in drag.mimeData().urls()])))
    monkeypatch.setattr(uses, "drag_distance", lambda: (4, 4))
    return drags


def mouse(view, kind, at: QPoint, buttons=LEFT) -> None:
    widget = view.viewport()
    button = NO_BUTTON if kind == QEvent.Type.MouseMove else LEFT
    QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(at), QPointF(widget.mapToGlobal(at)), button, buttons, NONE))


def press(view, at):  # noqa: F811
    mouse(view, QEvent.Type.MouseButtonPress, at)


def move(view, at):
    mouse(view, QEvent.Type.MouseMove, at)


def release(view, at):
    mouse(view, QEvent.Type.MouseButtonRelease, at, NO_BUTTON)


@pytest.mark.parametrize("name", ["list", "grid"])
def test_dragging_starts_past_the_distance_of_windows(found, drags, name):
    found.set_view(name)
    view, at = view_of(found), place_of(found, 2)
    press(view, at)
    move(view, at + QPoint(4, 4))
    assert drags == []
    move(view, at + QPoint(5, 0))
    move(view, at + QPoint(50, 40))                                # 한 번 누른 것으로 두 번 끌지 않는다
    release(view, at)
    assert drags == [[found.hits[2].path]] and found.current_hit() is found.hits[2] and found.touched
    assert not found.expanded and found.isVisible()                # 놓은 것이 누른 것이 되어 미리보기가 열리지 않는다


def test_distance_is_measured_in_pixels_of_the_screen(found, drags, monkeypatch):
    """화면 배율 200%에서는 Qt의 2칸이 화면의 4픽셀이다."""
    monkeypatch.setattr(found.list.viewport(), "devicePixelRatioF", lambda: 2.0)
    monkeypatch.setattr(found.list, "devicePixelRatioF", lambda: 2.0)
    at = place_of(found, 0)
    press(found.list, at)
    move(found.list, at + QPoint(2, 0))
    assert drags == []
    move(found.list, at + QPoint(3, 0))
    assert len(drags) == 1


def test_the_distance_is_the_one_windows_uses():
    import ctypes

    assert uses.drag_distance() == (ctypes.windll.user32.GetSystemMetrics(68), ctypes.windll.user32.GetSystemMetrics(69))


def test_a_shaky_click_is_still_a_click_and_a_double_click_still_opens(found, drags, used):
    at = place_of(found, 1)
    press(found.list, at)
    move(found.list, at + QPoint(2, 3))
    release(found.list, at + QPoint(2, 3))
    assert found.expanded and found.preview.hit is found.hits[1] and not drags
    QTest.mouseDClick(found.list.viewport(), LEFT, NONE, at)
    move(found.list, at + QPoint(30, 30))
    release(found.list, at)
    assert [one[0] for one in used] == ["open"] and not drags


def test_moving_without_a_button_or_from_an_empty_place_does_nothing(found, drags):
    at = place_of(found, 1)
    mouse(found.list, QEvent.Type.MouseMove, at, NO_BUTTON)
    press(found.list, QPoint(50, found.list.viewport().height() - 2))
    move(found.list, at)
    release(found.list, at)
    assert drags == []


def test_only_copying_is_allowed_and_the_file_stays_whatever_the_receiver_says(found, monkeypatch):
    asked = []

    class Drag(uses.QDrag):
        def exec(self, *actions):
            asked.append(actions)
            return Qt.DropAction.MoveAction                        # 받는 쪽이 옮겼다고 한다

    monkeypatch.setattr(uses, "QDrag", Drag)
    at = place_of(found, 1)
    press(found.list, at)
    move(found.list, at + QPoint(40, 0))
    release(found.list, at)
    assert asked == [(Qt.DropAction.CopyAction,)]                  # 허용하는 것도 기본도 복사뿐이다
    assert all(os.path.exists(hit.path) for hit in found.hits) and len(found.hits) == 5


def test_the_window_stays_while_dragging_and_after(found, monkeypatch):
    """끄는 동안 창이 포커스를 잃고 결과가 새로 와도 창은 그대로이고, 처음 누른 파일이 간다."""
    path, went = found.hits[2].path, []

    def dragging(drag):
        QApplication.sendEvent(found, QEvent(QEvent.Type.WindowDeactivate))
        show(found, [Found(r"d\다른 것.txt", "doc", "chunk", 1.0, "다른")], "사자")
        wait_for(lambda: False, 0.05)
        assert found.isVisible() and found.uses.dragging
        went.append(drag.mimeData().urls()[0].toLocalFile().replace("/", "\\"))

    monkeypatch.setattr(uses.Uses, "run_drag", staticmethod(dragging))
    at = place_of(found, 2)
    press(found.list, at)
    move(found.list, at + QPoint(40, 0))
    release(found.list, at)
    assert went == [path] and found.isVisible() and not found.uses.dragging and [hit.path for hit in found.hits] == [r"d\다른 것.txt"]


def test_results_that_change_between_press_and_drag_do_not_change_the_file(found, drags):
    path, at = found.hits[3].path, place_of(found, 3)
    press(found.list, at)
    found.show_results(found.request, "얼룩말", list(reversed(found.hits)))
    move(found.list, at + QPoint(0, 30))
    assert drags == [[path]] and found.current_hit().path == path


def test_a_row_found_with_other_words_cannot_be_dragged(found, drags):
    found.debounce.setInterval(10**6)
    found.box.setText("사자")
    at = place_of(found, 1)
    press(found.list, at)
    move(found.list, at + QPoint(40, 0))
    assert drags == []


def test_a_missing_file_cannot_be_dragged_and_a_cloud_file_can(found, drags, monkeypatch):
    for state, went in ((uses.GONE, 0), (uses.AWAY, 0), (uses.CLOUD, 1)):
        monkeypatch.setattr(uses, "condition", lambda path, state=state: state)
        at = place_of(found, 1)
        press(found.list, at)
        move(found.list, at + QPoint(40, 0))
        release(found.list, at)
        assert len(drags) == went and (went or uses.NOTES[state] in found.uses.told.text())


def test_my_own_picture_dropped_on_this_window_is_not_a_search(found, tmp_path):
    """그림 결과를 끌다가 이 창에 놓치면 그 그림으로 찾지 않는다. 밖에서 온 그림은 전처럼 받는다."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "바다.png"))])
    for dragging in (True, False):
        found.uses.dragging = dragging
        for widget in (found, found.box):
            enter = QDragEnterEvent(QPoint(5, 5), Qt.DropAction.CopyAction, mime, LEFT, NONE)
            QApplication.sendEvent(widget, enter)
            assert enter.isAccepted() is not dragging
        if dragging:
            for widget in (found, found.box):
                QApplication.sendEvent(widget, QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, LEFT, NONE))
    assert found.capture is None


@pytest.mark.parametrize("ratio", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
def test_the_picture_while_dragging_is_only_the_name(qt, ratio, colors):  # noqa: F811
    short, long = (uses.name_picture(name, colors, ratio) for name in ("a.txt", "긴 이름 " * 40))
    assert short.devicePixelRatio() == ratio and short.width() < long.width() <= (look.px(300) + 21) * ratio
    image = short.toImage()
    assert image.pixelColor(0, 0) == QColor(colors.edge) and image.pixelColor(round(3 * ratio), round(3 * ratio)) == QColor(colors.ground)
    assert not image.hasAlphaChannel() or image.pixelColor(0, 0).alpha() == 255


def test_nothing_here_can_change_a_file():
    """지우기, 이름 바꾸기, 옮기기는 없다."""
    source = open(uses.__file__, encoding="utf-8").read()
    assert not [word for word in ("os.remove", "unlink", "rename", "os.replace", "shutil", "rmtree", "MoveAction", "SHFileOperation") if word in source]
    assert rules.is_placeholder(SimpleNamespace(st_file_attributes=0x400000))
