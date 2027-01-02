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
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import (QAction, QColor, QContextMenuEvent, QDragEnterEvent, QDropEvent, QFontMetrics, QInputMethodEvent, QKeyEvent, QKeySequence,
                           QMouseEvent, QShortcut, QTextCursor)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidgetAction

from noseout import app, look, opener, rules, uses
from noseout.results import HEAD, INDEX, MORE
from noseout.searcher import Moment, look_at
from excerpts import told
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
    with pytest.raises(uses.NotCopied):
        uses.put(uses.clipboard_text("x"))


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
    """답이 없는 것은 괜찮은 것이 아니다. 거듭 물어도 기다리는 스레드는 드라이브마다 하나뿐이고, 다른 드라이브는 그대로 답한다."""
    let_go = threading.Event()
    monkeypatch.setattr(uses, "_condition", lambda path: let_go.wait(20) and "" if path.startswith("\\\\") else "")
    try:
        began, before = time.monotonic(), threading.active_count()
        assert [uses.condition(rf"\\끊긴 서버\s\{i}.txt", 0.02) for i in range(8)] == [uses.SILENT] * 8
        assert time.monotonic() - began < 10 and threading.active_count() == before + 1
        assert uses.condition(r"X:\a.txt", 10) == ""
    finally:
        let_go.set()
    assert uses.condition(r"\\끊긴 서버\s\a.txt", 10) == ""            # 답하기 시작하면 다시 안다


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
        hits.append(Found(str(path), "doc", "chunk", 1.0, told(f"«얼룩말» {i}"), body=f"초원의 얼룩말 {i}"))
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
    (uses.GONE, ["경로 복사"]), (uses.AWAY, ["경로 복사"]), (uses.SILENT, ["경로 복사"]), (uses.ODD, ["폴더에서 보기", "경로 복사"]),
    (uses.LONG, ["파일 복사", "경로 복사"]),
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
    assert words_in(menu) == ["이 순간부터 열기 (2:09)\tEnter", "처음부터 열기", *PLAIN[1:]]
    item(menu, "이 순간부터 열기 (2:09)").trigger()
    film.open_selected()                                           # Enter와 같은 것이라고 적었다
    item(menu, "처음부터 열기").trigger()
    path = film.hits[0].path
    assert used == [("open", path, None, 129.5), ("open", path, None, 129.5), ("open", path, None, None)]


def test_this_moment_is_the_one_being_looked_at(film, used, monkeypatch):
    """Enter도 메뉴와 같은 시각에서 연다."""
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: True)
    hit, media = film.hits[0], film.preview.media
    film.preview.hit = hit
    media.bar.show_moments(hit.moments, 600.0)
    media.bar.set_position(305.0)
    assert film.uses.moment(hit) == 129.5                          # 사용자가 옮긴 것이 아니다
    film.open_selected()
    media.used = True
    media.bar.set_position(media.bar.next_from(-1))                # 301.5: 막대가 둘째 순간에서 가리키는 시각
    assert film.uses.moment(hit) == media.bar.position == 301.5
    assert words_in(film.uses.menu_for(hit))[0] == "이 순간부터 열기 (5:01)\tEnter"
    film.open_selected()
    media.bar.set_position(200.0)                                  # 찾은 순간이 아닌 곳으로 옮겼어도 막대가 가리키는 곳이다
    assert film.uses.moment(hit) == 200.0
    film.open_selected()
    film.preview.clear()                                           # 미리보기를 닫았다: 다시 열면 처음 보일 시각이다
    film.open_selected()
    assert [seconds for *_, seconds in used] == [129.5, 301.5, 200.0, 129.5]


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


@pytest.mark.parametrize("state", list(uses.BECAUSE))
def test_a_file_that_is_not_there_leaves_the_clipboard_alone(found, copied, monkeypatch, state):
    monkeypatch.setattr(uses, "condition", lambda path: state)
    ctrl_c(found.box)
    assert copied == [] and uses.BECAUSE[state] in found.uses.told.text()


def test_a_cloud_file_is_copied_without_downloading(found, copied, monkeypatch):
    monkeypatch.setattr(uses, "condition", lambda path: uses.CLOUD)
    ctrl_c(found.box)
    assert files_in(copied[0]) == [found.hits[0].path] and "붙여 넣으면 내려받음" in found.uses.told.text()


def test_a_busy_clipboard_is_told(found, monkeypatch):
    def busy(*_):
        raise uses.NotCopied("까닭")

    monkeypatch.setattr(uses, "put", busy)
    ctrl_c(found.box)
    assert found.uses.told.text() == "까닭"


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
    for state, went in (*((state, 0) for state in uses.BECAUSE), (uses.CLOUD, 1)):
        monkeypatch.setattr(uses, "condition", lambda path, state=state: state)
        at = place_of(found, 1)
        press(found.list, at)
        move(found.list, at + QPoint(40, 0))
        release(found.list, at)
        assert len(drags) == went and (went or uses.BECAUSE[state] in found.uses.told.text())


def test_my_own_picture_dropped_on_this_window_is_not_a_search(found, tmp_path):
    """그림 결과를 끌다가 이 창에 놓치면 그 그림으로 찾지 않는다. 밖에서 온 그림은 전처럼 받는다."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "바다.png"))])
    for dragging in (True, False):
        found.uses.dragging = dragging
        for widget in (found, found.box):
            enter = QDragEnterEvent(QPointF(5, 5), Qt.DropAction.CopyAction, mime, LEFT, NONE)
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


# 누른 순간의 파일


def again(hits) -> list:
    """같은 파일을 다시 찾은 것: 서비스는 늘 새 결과를 만든다."""
    return [Found(**vars(hit)) for hit in hits]


@pytest.mark.parametrize("name", ["list", "grid"])
@pytest.mark.parametrize("anew", [False, True], ids=["same results", "found again"])
@pytest.mark.parametrize("kind", [QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick])
def test_the_menu_is_of_the_file_under_the_mouse_when_it_was_pressed(found, name, anew, kind):
    found.set_view(name)
    path, at, view = found.hits[1].path, place_of(found, 1), view_of(found)
    right = Qt.MouseButton.RightButton
    QApplication.sendEvent(view.viewport(), QMouseEvent(kind, QPointF(at), QPointF(view.viewport().mapToGlobal(at)), right, right, NONE))
    hits = list(reversed(found.hits))
    found.show_results(found.request, "얼룩말", again(hits) if anew else hits)
    assert found.hits[1].path != path
    QTest.mouseRelease(view.viewport(), right, NONE, at)
    ask_menu(view.viewport(), at)
    assert os.path.basename(path) in found.uses.menu.accessibleName() and found.current_hit().path == path and found.touched


def test_no_menu_when_the_pressed_row_is_gone_or_was_empty(found):
    at, right, view = place_of(found, 1), Qt.MouseButton.RightButton, found.list.viewport()
    QTest.mousePress(view, right, NONE, at)
    found.show_results(found.request, "얼룩말", [hit for i, hit in enumerate(found.hits) if i != 1])
    QTest.mouseRelease(view, right, NONE, at)
    ask_menu(view, at)
    assert found.uses.menu is None
    empty = QPoint(50, view.height() - 2)
    QTest.mousePress(view, right, NONE, empty)
    QTest.mouseRelease(view, right, NONE, at)
    ask_menu(view, at)
    assert found.uses.menu is None
    ask_menu(view, at)                                             # 누름 없이 온 것(터치)은 그 자리의 줄이다
    assert found.uses.menu is not None


@pytest.mark.parametrize("name", ["list", "grid"])
def test_the_menu_key_is_about_the_row_chosen_when_it_was_pressed(found, name):
    """Windows는 메뉴 키를 뗄 때 메뉴를 달라고 한다. 아직 고르지 않았으면 그 사이 첫 결과가 바뀔 수 있다."""
    found.set_view(name)
    view, path = view_of(found), found.hits[0].path
    view.setFocus()
    QTest.keyPress(view, Qt.Key.Key_Menu)
    found.show_results(found.request, "얼룩말", again(reversed(found.hits)))
    ask_menu(view, reason=QContextMenuEvent.Reason.Keyboard)
    assert os.path.basename(path) in found.uses.menu.accessibleName() and found.current_hit().path == path
    found.uses.close_menu()
    QTest.keyPress(view, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
    found.show_results(found.request, "얼룩말", [hit for hit in found.hits if hit.path != path])
    ask_menu(view, reason=QContextMenuEvent.Reason.Keyboard)
    assert found.uses.menu is None


def test_a_dragged_file_found_again_becomes_the_chosen_row(found, drags):
    path, at = found.hits[3].path, place_of(found, 3)
    press(found.list, at)
    found.show_results(found.request, "얼룩말", again(reversed(found.hits)))
    move(found.list, at + QPoint(0, 30))
    assert drags == [[path]] and found.current_hit().path == path and found.touched


# 다른 프로그램이 다른 파일로 읽는 이름


@pytest.fixture
def odd_files(tmp_path):
    """"보고서"와, 보통 방법으로는 만들 수 없는 "보고서."와 "보고서 ", 짝이 없는 "홀로.", 이름이 점으로 끝나는 폴더 안의 파일."""
    def whole(path: str) -> str:
        return "\\\\?\\" + str(tmp_path) + "\\" + path

    (tmp_path / "보고서").write_text("다른 파일", encoding="utf-8")
    os.mkdir(whole("폴더."))
    names = ["보고서.", "보고서 ", "홀로.", r"폴더.\안.txt"]
    for name in names:
        with open(whole(name), "w", encoding="utf-8") as file:
            file.write("이 파일")
    yield [str(tmp_path) + "\\" + name for name in names]
    for name in names:
        os.remove(whole(name))
    os.rmdir(whole("폴더."))


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_a_name_others_read_as_another_file_is_never_handed_over(window, odd_files, copied, drags, monkeypatch):  # noqa: F811
    started = []
    monkeypatch.setattr(opener.subprocess, "Popen", lambda argv, **_: started.append(argv))
    monkeypatch.setattr(opener.os, "startfile", lambda *a: started.append(a), raising=False)
    activate(window)
    for number, path in enumerate(odd_files):
        assert uses.condition(path) == uses.ODD == uses.condition("\\\\?\\" + path)     # 짝이 없는 이름도 없어진 것이 아니다
        show(window, [found_name(path)], f"찾은 말 {number}")
        ctrl_c(window.box)
        at = place_of(window, 0)
        press(window.list, at)
        move(window.list, at + QPoint(40, 0))
        release(window.list, at)
        assert copied == [] and drags == [] and uses.BECAUSE[uses.ODD] in window.uses.told.text()
        window.open_selected()
        assert started == [] and window.status.text() == uses.NOTES[uses.ODD]
        for act in (opener.open_result, lambda path: opener.open_code(path, 1)):
            with pytest.raises(opener.Misread):
                act(path)
        window.uses.copy_path(window.hits[0])
        assert text_in(copied.pop()) == path
    window.reveal_hit(found_name(odd_files[0]))                    # 탐색기는 "보고서"를 골라 보였을 것이다: 폴더만 연다
    assert started.pop()[1:] == [os.path.dirname(odd_files[0])] and "폴더만" in window.status.text()
    window.reveal_hit(found_name(odd_files[3]))                    # 그 폴더의 이름도 그렇다
    assert started == [] and window.status.text() == uses.NOTES[uses.ODD]
    assert uses.condition(odd_files[0] + ".") == uses.GONE         # 정말 없는 것은 없다고 한다


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_a_reserved_name_is_judged_by_what_windows_does_with_it(tmp_path):
    for name in ("con.txt", "aux.c", "CON", "com1.log", " 앞 빈칸.txt", "...숨김", "a..txt"):
        path = str(tmp_path / name)
        with open("\\\\?\\" + path, "w", encoding="utf-8") as file:
            file.write(name)
        try:
            with open(path, encoding="utf-8") as file:
                same = file.read() == name
        except OSError:
            same = False
        finally:
            assert uses.condition(path) == ("" if os.path.abspath(path) == path else uses.ODD)
            os.remove("\\\\?\\" + path)
        assert same or os.path.abspath(path) != path               # 넘긴다고 한 이름은 정말 그 파일로 읽힌다


# 순간의 시각


@pytest.mark.parametrize("kind, segment, loc, moments, there", [
    ("video", "frame", 300.0, [Moment(128.0, 140.0, "frame"), Moment(300.0, 310.0, "frame")], [129.5, 301.5]),
    ("audio", "audio", 60.0, [Moment(60.0, 90.0, "audio"), Moment(200.0, 230.0, "audio")], [60.0, 200.0]),
    ("video", "capture", 40.0, [Moment(40.0, 60.0, "capture"), Moment(90.0, 91.0, "capture")], [41.0, 90.5]),
    ("video", "speech", 12.5, [Moment(12.5, 15.0, "speech", "가"), Moment(77.25, 80.0, "speech", "나")], [12.5, 77.25])])
def test_the_menu_opens_exactly_where_the_bar_points(window, tmp_path, used, monkeypatch, kind, segment, loc, moments, there):  # noqa: F811
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: True)
    path = tmp_path / "강의.mp4"
    path.write_bytes(b"x")
    hit = Found(str(path), kind, segment, loc, None, moments=moments, info={"duration": 600.0})
    hit.sure = True
    show(window, [hit])
    media = window.preview.media
    monkeypatch.setattr(media, "_make_player", lambda: False)       # 재생기 없이 막대만
    window.preview.hit = hit
    media.open(hit.path, False, moments, 600.0, look_at(hit, 600.0))       # 미리보기가 여는 그대로 (Preview._play)
    assert media.bar.position == there[0] == window.uses.moment(hit) == app.open_target(hit)[1]
    window.uses.menu_for(hit).actions()[0].trigger()
    window.open_selected()
    media.used = True
    media.bar.set_position(media.bar.next_from(1))
    window.uses.menu_for(hit).actions()[0].trigger()
    window.open_selected()                                          # 옮긴 뒤에는 Enter도 메뉴와 같은 시각이다
    assert media.bar.position == there[1] and [one[3] for one in used] == [there[0], there[0], there[1], there[1]]


# 글이 먼저인가, 파일이 먼저인가


def test_the_words_come_first_again_when_the_window_is_called_again(found, copied, copied_text):
    """전에 고른 줄이 있어도, 창을 다시 불러 검색어 전체가 골라져 있으면 글이다."""
    QTest.keyClick(found.box, Qt.Key.Key_Down)
    found.escape()
    for _ in range(2):
        found.summon()
        assert found.touched and found.box.selectedText() == "얼룩말"
        ctrl_c(found.box)
        assert copied == [] and copied_text() == "얼룩말"
        shown = []
        found.box.menu = lambda: shown.append(1) or SimpleNamespace(exec=lambda *_: None, deleteLater=lambda: None)
        ask_menu(found.box, reason=QContextMenuEvent.Reason.Keyboard)
        assert shown == [1] and found.uses.menu is None              # 메뉴 키도 같다
        QTest.keyClick(found.box, Qt.Key.Key_Down)
        ctrl_c(found.box)
        assert files_in(copied.pop()) == [found.current_hit().path]
    QTest.keyClick(found.box, Qt.Key.Key_A, CTRL)                   # 이미 모두 골라져 있어도 사용자가 고른 것이다
    ctrl_c(found.box)
    assert copied == [] and copied_text() == "얼룩말"
    QTest.keyClick(found.box, Qt.Key.Key_Down)
    found.hide()                                                    # 숨겼다가 부른 것도 같다
    found.summon()
    assert found.touched and found.uses._text_chosen()


def test_ctrl_insert_is_the_same_key(found, copied, copied_text):
    QTest.keyClick(found.box, Qt.Key.Key_Insert, CTRL)
    assert files_in(copied[0]) == [found.hits[0].path]
    found.box.setSelection(0, 2)
    QTest.keyClick(found.box, Qt.Key.Key_Insert, CTRL)
    assert len(copied) == 1 and copied_text() == "얼룩"


@pytest.mark.parametrize("typed", ["ㄱ", "가", "ni"])
def test_nothing_is_copied_while_the_results_are_not_of_what_is_typed(found, copied, typed):
    """검색은 아직 글자가 되지 않은 자모와 한글이 아닌 입력기의 조합을 빼고 찾는다. 그래도 보이는 결과는 지금 친 말의 결과가 아니다."""
    found.debounce.setInterval(10**6)
    found.box.setFocus()
    QApplication.sendEvent(found.box, QInputMethodEvent(typed, []))
    found.uses.copy_chosen()
    assert copied == []
    done = QInputMethodEvent("", [])
    done.setCommitString(typed)
    QApplication.sendEvent(found.box, done)                         # 확정해도 같다
    found.uses.copy_chosen()
    assert copied == []
    found.box.setText("얼룩말 ")                                     # 끝의 빈칸은 다른 말이 아니다
    found.uses.copy_chosen()
    assert len(copied) == 1


# 열린 메뉴


@pytest.mark.parametrize("key, held, done", [(Qt.Key.Key_C, CTRL, "copy"), (Qt.Key.Key_Insert, CTRL, "copy"), (Qt.Key.Key_Return, CTRL, "reveal"),
                                             (Qt.Key.Key_Enter, CTRL | Qt.KeyboardModifier.KeypadModifier, "reveal"), (Qt.Key.Key_Return, NONE, "open")])
def test_the_keys_written_in_the_menu_work_while_it_is_open(found, used, copied, key, held, done):
    path = found.hits[2].path
    menu = right_click(found, 2)
    if done != "open":
        menu.setActiveAction(item(menu, "경로 복사"))                 # 적어 둔 키는 고른 항목과 상관없다
    show(found, [Found(r"d\다른 것.txt", "doc", "chunk", 1.0, "다른")], "사자")
    QTest.keyClick(menu, key, held)
    assert not menu.isVisible() and found.uses.menu is None and found.isVisible()
    assert [files_in(one) for one in copied] == ([[path]] if done == "copy" else [])
    assert [one[:2] for one in used] == ([] if done == "copy" else [(done, path)])


def test_enter_is_for_the_chosen_item_and_a_key_that_cannot_work_does_nothing(found, used, copied, monkeypatch):
    menu = right_click(found, 0)
    menu.setActiveAction(item(menu, "경로 복사"))
    QTest.keyClick(menu, Qt.Key.Key_Return)
    assert [kind for kind, _ in copied.pop()] == [uses.CF_UNICODETEXT] and used == []
    monkeypatch.setattr(uses, "condition", lambda path: uses.GONE)
    menu = right_click(found, 0)
    for key, held in ((Qt.Key.Key_C, CTRL), (Qt.Key.Key_Return, CTRL), (Qt.Key.Key_Return, NONE)):
        QTest.keyClick(menu, key, held)
    assert menu.isVisible() and copied == [] and used == []
    menu.close()


def test_calling_the_window_closes_the_menu(found):
    menu = right_click(found, 1)
    found.summon()
    assert not menu.isVisible() and found.uses.menu is None and found.isVisible() and found.box.selectedText() == "얼룩말"


@pytest.mark.parametrize("how", ["app", "window"])
def test_going_to_another_window_closes_the_menu(found, how):
    menu = right_click(found, 1)
    if how == "app":
        QApplication.instance().applicationStateChanged.emit(Qt.ApplicationState.ApplicationInactive)
    else:
        QApplication.sendEvent(found, QEvent(QEvent.Type.WindowDeactivate))
    assert not menu.isVisible() and found.uses.menu is None and found.isVisible()


@pytest.mark.parametrize("name", ["바로 가기.lnk", "설치.exe", "정리.bat"])
def test_a_program_or_shortcut_has_no_open(found, tmp_path, used, name):
    """열기도 위치를 보일 뿐이다. 이름이 .exe로 끝나는 폴더와, 편집기로 여는 코드 검색 결과에는 '열기'가 있다."""
    path = tmp_path / name
    path.write_text("x")
    show(found, [found_name(str(path))])
    menu = right_click(found, 0)
    assert words_in(menu) == PLAIN[1:]
    menu.close()
    found.open_selected()
    assert used == [("reveal", str(path))]
    for hit in (found_name(str(path), "folder", is_dir=True), Found(str(path), "code", "lines", 1.0, body="x")):
        assert words_in(found.uses.menu_for(hit))[0] == "열기\tEnter"


def test_a_program_on_a_slow_drive_does_not_hold_the_menu(film, monkeypatch):
    """연결된 프로그램의 실행 파일이 답이 없는 네트워크에 있다. 메뉴는 뜨고, 거듭 열어도 스레드는 하나이고, 답은 다음 메뉴가 쓴다."""
    let_go, program = threading.Event(), r"\\느린 서버\s\vlc.exe"
    exists = os.path.exists
    monkeypatch.setattr(opener, "handler_for", lambda path: opener.Handler(program, "VLC", ""))
    monkeypatch.setattr(opener.os.path, "exists", lambda path: (let_go.wait(20) or True) if path == program else exists(path))
    film.uses.menu_for(film.hits[0]).close()
    before = threading.active_count()
    try:
        began = time.monotonic()
        for _ in range(3):
            menu = film.uses.menu_for(film.hits[0])
            assert words_in(menu) == PLAIN and not let_go.is_set()
        assert threading.active_count() == before and time.monotonic() - began < 10
    finally:
        let_go.set()
    assert wait_for(lambda: words_in(film.uses.menu_for(film.hits[0]))[0].startswith("이 순간부터"), 5)


def test_a_silent_drive_is_told_and_nothing_is_replaced(found, copied, drags, monkeypatch):
    let_go, real = threading.Event(), uses._condition
    monkeypatch.setattr(uses, "_condition", lambda path: (let_go.wait(20), real(path))[1])
    monkeypatch.setattr(uses.condition, "__defaults__", (0.02,))
    try:
        ctrl_c(found.box)
        assert copied == [] and found.uses.told.text() == "드라이브가 아직 답하지 않아 복사하지 못했습니다."
        menu = right_click(found, 0)
        assert usable(menu) == ["경로 복사"]
        menu.close()
    finally:
        let_go.set()
    monkeypatch.setattr(uses.condition, "__defaults__", (10,))
    ctrl_c(found.box)
    assert files_in(copied[0]) == [found.hits[0].path]


# 작은 화면과 큰 글자


@pytest.mark.parametrize("room", [(400, 300), (533, 400), (640, 440), (1920, 1040)])      # 800×600의 200%·150%, 1280×880의 200%
@pytest.mark.parametrize("state", ["", *uses.NOTES])
@pytest.mark.parametrize("scale", [1.0, 2.0, 2.25])
def test_the_whole_menu_fits_the_screen(film, monkeypatch, room, state, scale):
    monkeypatch.setattr(look, "_scale", scale)
    monkeypatch.setattr(uses, "condition", lambda path: state)
    monkeypatch.setattr(uses.opener, "starts_at", lambda path, seconds: True)
    film.hits[0].moments = [Moment(13930.0, 13990.0, "frame")]
    menu = film.uses.menu_for(film.hits[0])
    uses.fit_menu(menu, QSize(*room))
    size, metrics = menu.sizeHint(), QFontMetrics(menu.font())
    assert size.width() <= room[0] and size.height() <= room[1]
    places = [menu.actionGeometry(action) for action in menu.actions()]
    assert len({place.x() for place in places}) == 1                # 여러 칸으로 나뉘지 않는다
    keys = max(metrics.horizontalAdvance(action.text().partition("\t")[2]) for action in menu.actions())
    for action, place in zip(menu.actions(), places):
        assert place.right() < size.width() and place.bottom() < size.height()
        if isinstance(action, QWidgetAction):
            label = action.defaultWidget()
            assert label.text() == uses.NOTES[state] and label.heightForWidth(place.width()) <= place.height() + 1
        elif not action.isSeparator():
            assert metrics.horizontalAdvance(action.text().partition("\t")[0]) + keys + 36 <= place.width()
    if room[0] > 1000:
        assert menu.font().pixelSize() == look.px(look.TEXT)        # 자리가 있으면 줄이지 않는다
    menu.close()


@pytest.mark.parametrize("scale, width", [(1.0, 400), (1.0, 560), (2.0, 560), (2.25, 560)])
def test_every_notice_is_one_line(window, monkeypatch, scale, width):  # noqa: F811
    monkeypatch.setattr(look, "_scale", scale)
    window.restyle()
    window.resize(width, 460)
    told, hit = window.uses.told, found_name("C:\\" + "아주 긴 이름 " * 12 + ".txt")
    said = []
    tell = window.uses.tell
    monkeypatch.setattr(window.uses, "tell", lambda *a, **k: (tell(*a, **k), said.append((told.text(), told.accessibleName()))))

    def one_line():
        text, whole = said.pop()
        assert told.height() < 2 * told.fontMetrics().height() + 14 and told.heightForWidth(told.width()) <= told.height(), text
        return text, whole

    for state in ("", *uses.NOTES):
        monkeypatch.setattr(uses, "condition", lambda path: state)
        window.uses.copy_file(hit)
        text, whole = one_line()
        assert state in uses.BECAUSE and "못했습니다" in text or "…" in text and "내용" not in text and hit.path[3:] in whole
    window.uses.copy_path(hit)
    one_line()
    for trouble in troubles():
        monkeypatch.setattr(uses, "put", lambda *_: (_ for _ in ()).throw(uses.NotCopied(trouble)))
        window.uses.copy_path(hit)
        assert one_line()[0] == trouble                            # 까닭은 줄이지 않는다
    for state in uses.BECAUSE:
        tell(f"{uses.BECAUSE[state]} 끌지 못했습니다.")
        assert told.height() < 2 * told.fontMetrics().height() + 14


# 클립보드에 넣다 실패할 때. 가짜 Windows를 쓴다


class FakeWindows:
    """user32와 kernel32의 대신. 부른 차례와 클립보드의 내용을 적는다."""

    def __init__(self, fails: str = "", error: int = 5):
        self.fails, self.error, self.calls, self.freed, self.held = fails, error, [], [], ["전에 있던 것"]

    def __getattr__(self, name):
        if not name[0].isupper():
            raise AttributeError(name)

        def call(*args):
            self.calls.append(name)
            if name == self.fails or f"{name}{self.calls.count(name)}" == self.fails:
                return 0
            if name == "EmptyClipboard":
                self.held = []
            elif name == "SetClipboardData":
                self.held.append(args[0])
            elif name == "GlobalFree":
                self.freed.append(args[0])
            return 100 + self.calls.count(name)

        return call


def given(fake) -> str:
    try:
        uses.give(fake, fake, lambda *_: None, lambda: fake.error, uses.clipboard_file(r"C:\a.txt"))
    except uses.NotCopied as error:
        return str(error)
    return ""


def troubles() -> list[str]:
    """복사하지 못한 까닭 모두."""
    said = [given(FakeWindows(fails)) for fails in ("GlobalAlloc", "RegisterClipboardFormatW", "OpenClipboard", "EmptyClipboard", "SetClipboardData")]
    return [*said, given(FakeWindows("OpenClipboard", error=1400))]


def test_everything_is_ready_before_the_clipboard_is_emptied():
    fake = FakeWindows()
    assert given(fake) == "" and fake.held == [uses.CF_HDROP, 101, uses.CF_UNICODETEXT] and fake.freed == []
    assert fake.calls.index("OpenClipboard") > max(i for i, name in enumerate(fake.calls) if name in ("GlobalAlloc", "GlobalLock", "RegisterClipboardFormatW"))
    assert fake.calls[-1] == "CloseClipboard"


@pytest.mark.parametrize("fails", ["GlobalAlloc", "GlobalAlloc3", "GlobalLock2", "RegisterClipboardFormatW", "OpenClipboard", "EmptyClipboard"])
def test_a_failure_before_emptying_keeps_what_was_there(monkeypatch, fails):
    monkeypatch.setattr(uses.time, "sleep", lambda _: None)
    fake = FakeWindows(fails)
    why = given(fake)
    assert why and fake.held == ["전에 있던 것"] and "비워졌" not in why
    assert ("다른 프로그램" in why) is (fails == "OpenClipboard")
    assert len(fake.freed) == fake.calls.count("GlobalAlloc") - fails.startswith("GlobalAlloc")      # 잡은 메모리는 모두 놓는다
    assert ("CloseClipboard" in fake.calls) is (fails == "EmptyClipboard")


def test_memory_is_blamed_only_when_it_ran_out():
    assert all("메모리" in given(FakeWindows(fails)) for fails in ("GlobalAlloc", "GlobalLock"))
    assert "메모리" not in given(FakeWindows("RegisterClipboardFormatW"))


def test_another_program_is_blamed_only_when_it_has_the_clipboard(monkeypatch):
    monkeypatch.setattr(uses.time, "sleep", lambda _: None)
    assert "다른 프로그램" not in given(FakeWindows("OpenClipboard", error=1400))
    fake = FakeWindows("SetClipboardData3")
    assert "비워졌" in given(fake) and fake.held == [] and len(fake.freed) == 1 and fake.calls[-2:] == ["CloseClipboard", "GlobalFree"]
