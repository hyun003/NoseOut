"""최근 검색어: 빈 칸에서 ↓. 메모리에만 있고, 치다 만 글자는 남지 않는다."""

import logging

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from noseout import app, controls, look, recent
from test_settings import make_app, qt  # noqa: F401
from test_ui import FakeHit
from test_when_line import to_front, type_in, window  # noqa: F401


def answer(window, text: str, *names: str) -> None:  # noqa: F811
    window.show_name_results(window.request, text, [])
    window.show_results(window.request, text, [FakeHit(rf"C:\d\{name}", "doc", "chunk", 1.0, "글") for name in names])


def find(window, text: str) -> None:  # noqa: F811
    """찾고, 결과를 한동안 본다."""
    type_in(window, text)
    answer(window, text, "a.txt")
    assert window._dwell.isActive() or window._dwelling == text
    window._dwell.timeout.emit()


def down(window, key=Qt.Key.Key_Down) -> None:  # noqa: F811
    QTest.keyClick(window.box, key)


# 무엇이 찾은 말인가


def test_the_newest_five_are_kept_once_each():
    kept = recent.Recent()
    for text in ("하나", "둘", "셋", "넷", "다섯", "여섯", "셋", " 넷  "):
        kept.add(text)
    assert kept.texts() == ["넷", "셋", "여섯", "다섯", "둘"]
    kept.add("")
    kept.clear()
    assert kept.texts() == [] and len(kept) == 0


def test_a_word_typed_on_replaces_where_it_paused():
    kept = recent.Recent()
    for text in ("바", "바다", "바다 사진"):
        kept.add(text, used=False)
    assert kept.texts() == ["바다 사진"]
    kept.add("바다 사진")                              # 이제 결과를 열었다
    kept.add("바다 사진 작년", used=False)
    assert kept.texts() == ["바다 사진 작년", "바다 사진"]


def test_only_what_was_looked_at_is_remembered(window):  # noqa: F811
    assert window._dwell.interval() == 3000 and window._dwell.isSingleShot()
    type_in(window, "계")
    answer(window, "계", "a.txt")
    assert window._dwell.isActive() and not window.recent.texts()            # 아직 모른다
    type_in(window, "계약서")
    window._dwell.timeout.emit()                                             # 답이 오기 전
    assert not window.recent.texts()
    answer(window, "계약서", "a.txt")
    window._dwell.timeout.emit()
    assert window.recent.texts() == ["계약서"]


def test_nothing_found_is_not_remembered(window):  # noqa: F811
    type_in(window, "없는말")
    answer(window, "없는말")
    assert not window._dwell.isActive()
    window._dwell.timeout.emit()
    assert not window.recent.texts()


def test_what_searches_itself_again_is_not_remembered(window):  # noqa: F811
    type_in(window, "계약서")
    window._send(asked=False)
    window.by_user = False
    answer(window, "계약서", "a.txt")
    assert not window._dwell.isActive()


@pytest.mark.parametrize("act", ["pick", "open", "reveal"])
def test_using_a_result_remembers_it_at_once(window, monkeypatch, act):  # noqa: F811
    for name in ("open_folder", "reveal", "open_file", "open_at"):
        monkeypatch.setattr(app.opener, name, lambda *a, **k: None, raising=False)
    type_in(window, "계약서")
    window.show_name_results(window.request, "계약서", [FakeHit(r"C:\d", "folder", "name", 1.0, "", )])
    answer(window, "계약서", "a.exe")
    {"pick": lambda: window.move_selection(1), "open": window.open_selected, "reveal": window.reveal_selected}[act]()
    assert window.recent.texts() == ["계약서"]


# 여는 것과 고르는 것


def test_down_in_the_empty_box_shows_them_and_enter_searches_again(window):  # noqa: F811
    to_front(window)
    window.offer_examples(["작년 사진"])
    down(window)
    assert window.empty.isVisible() and not window.recents.area.isVisible()          # 찾은 말이 없으면 처음 화면 그대로다
    find(window, "계약서")
    find(window, "R&D 회의록")
    type_in(window, "")
    assert window.empty.isVisible()
    down(window)
    rows = window.recents.rows
    assert window.recents.area.isVisible() and not window.empty.isVisible() and not window.views.isVisible()
    assert [row.accessibleName() for row in rows] == ["R&D 회의록", "계약서", "최근 검색어 지우기"] and rows[0].isChecked()
    assert rows[0].text() == "R&&D 회의록" and window.box.hasFocus()
    down(window)
    assert rows[1].isChecked() and not rows[0].isChecked()
    sent = len(window.sent)
    down(window, Qt.Key.Key_Return)
    assert window.box.text() == "계약서" and len(window.sent) == sent + 1 and window.sent[-1][1] == "계약서"
    assert not window.recents.area.isVisible() and not window.recents.rows


def test_escape_and_up_close_only_the_list(window):  # noqa: F811
    to_front(window)
    find(window, "계약서")
    type_in(window, "")
    for key in (Qt.Key.Key_Escape, Qt.Key.Key_Up):
        down(window)
        assert window.recents.rows
        down(window, key)
        assert window.isVisible() and not window.recents.rows and not window.recents.area.isVisible()


def test_typing_closes_the_list(window):  # noqa: F811
    find(window, "계약서")
    type_in(window, "")
    down(window)
    QTest.keyClicks(window.box, "a")
    assert not window.recents.rows and not window.recents.area.isVisible() and window.box.text() == "a"
    window.box.clear()
    window._send()
    down(window)
    window.hide()
    assert not window.recents.rows


def test_they_are_erased_with_one_press(window):  # noqa: F811
    for text in ("계약서", "회의록"):
        find(window, text)
    type_in(window, "")
    down(window)
    window.recents.rows[-1].click()
    assert not window.recent.texts() and not window.recents.area.isVisible()
    down(window)
    assert not window.recents.rows


def test_a_mouse_press_searches(window):  # noqa: F811
    find(window, "계약서")
    type_in(window, "")
    down(window)
    window.recents.rows[0].click()
    assert window.box.text() == "계약서" and window.sent[-1][1] == "계약서"


def test_arrows_still_move_in_the_results(window):  # noqa: F811
    find(window, "계약서")
    down(window)
    assert window.touched and not window.recents.rows


@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_the_list_fits_in_the_smallest_window(window, monkeypatch, scale):  # noqa: F811
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    look.text_scale_changed()
    window.restyle()
    window.resize(window.minimumWidth(), window.minimumHeight())
    for number in range(5):
        find(window, f"아주 길게 적은 검색어이고 공백도 여러 번 들어 있는 것 {number}")
    type_in(window, "")
    before = window.size()
    down(window)
    for _ in range(6):
        QApplication.processEvents()
    area = window.recents.area
    assert window.width() == before.width() and window.height() - before.height() in range(0, 12) and area.horizontalScrollBar().maximum() == 0
    for _ in range(5):
        down(window)
    last = window.recents.rows[-1]
    assert last.isChecked() and last.height() >= look.px(28)
    assert area.viewport().rect().contains(QRect(last.mapTo(area.viewport(), QPoint()), last.size()))


def test_the_chosen_one_is_read_aloud(window, monkeypatch):  # noqa: F811
    find(window, "계약서")
    type_in(window, "")
    said = []
    monkeypatch.setattr(controls, "announce", lambda widget, text: said.append(text))
    down(window)
    down(window)
    assert said == ["계약서", "최근 검색어 지우기"]


# 남기지 않기


def test_nothing_is_written_anywhere(make_app, tmp_path, caplog):  # noqa: F811
    caplog.set_level(logging.DEBUG)
    application, _ = make_app(app.Settings())
    window = application.window  # noqa: F811
    window.engine_is_ready("준비됨")
    window.show()
    secret = "아무도모를낱말"
    find(window, secret)
    assert window.recent.texts() == [secret] and secret not in repr(window.recent) and secret not in repr(vars(window.recents))
    type_in(window, "")
    down(window)
    window.hide()
    application.save_settings() if hasattr(application, "save_settings") else application.settings.save(application.settings_path)
    assert secret not in caplog.text
    for path in tmp_path.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert all(secret.encode(code) not in data for code in ("utf-8", "utf-16-le", "cp949")), path.name


def test_erasing_everything_and_removing_a_folder_forget_them(make_app, tmp_path):  # noqa: F811
    application, _ = make_app(app.Settings())
    window = application.window  # noqa: F811
    window.recent.add("계약서")
    window.forget()
    assert not window.recent.texts()
    window.recent.add("계약서")
    application._undoable = True                       # 설정 창에서 폴더를 뺐다. 되돌릴 수 있는 동안은 그대로다
    assert window.recent.texts()
    application._settle_scope()
    assert not window.recent.texts()
