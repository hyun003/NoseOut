"""최근 검색어: 빈 칸에서 ↓. 메모리에만 있고, 치다 만 글자는 남지 않는다."""

import logging

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QInputMethodEvent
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


def test_words_divided_by_commas_come_back_and_are_searched_the_same_way(window):  # noqa: F811
    """쉼표까지 친 그대로 담긴다. 고르면 처음 찾았을 때와 똑같이 나눠 찾는다: 그 사이 한 문장으로 바꾸거나 조건을 뺐어도 처음부터다."""
    to_front(window)
    text = "작년 바다, 강아지, 1,000원 영상"
    find(window, text)
    first = window.when.meant
    assert window.recent.texts() == [text] and first[1].words == ("바다", "강아지", "1,000원")
    window.when.switch_join()
    window.when.drop("date")
    answer(window, text, "a.txt")
    window.move_selection(1)
    assert window.recent.texts() == [text]
    type_in(window, "")
    down(window)
    assert window.recents.rows[0].accessibleName() == text
    down(window, Qt.Key.Key_Return)
    assert window.box.text() == text and window.sent[-1][1] == text and window.when.meant == first == window.when.means(text)


def test_typing_on_after_a_comma_replaces_where_it_paused(window):  # noqa: F811
    for text in ("바다", "바다, 강", "바다, 강아지"):
        find(window, text)
    assert window.recent.texts() == ["바다, 강아지"]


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


# 치는 중인 글자, 창을 숨긴 시간, 이어 친 말, 긴 글


def compose(window, preedit: str, commit: str = "") -> None:  # noqa: F811
    """한글 입력기가 보내는 것: 조합 중인 글자와 확정된 글자."""
    event = QInputMethodEvent(preedit, [])
    event.setCommitString(commit)
    QApplication.sendEvent(window.box, event)


def test_a_letter_still_being_composed_is_not_remembered(window):  # noqa: F811
    compose(window, "가")
    window._send()
    answer(window, "가", "a.txt")
    window._dwell.timeout.emit()
    assert window.box.query() == "가" and window.box.text() == "" and not window.recent.texts()
    compose(window, "간")                                       # 받침을 마저 쳤다
    compose(window, "", "간")
    compose(window, "식")
    compose(window, "", "식")
    window._send()
    answer(window, "간식", "a.txt")
    window._dwell.timeout.emit()
    assert window.recent.texts() == ["간식"]


@pytest.mark.parametrize("used", [False, True], ids=["looked", "chosen"])
def test_it_is_remembered_when_the_letter_is_finished(window, used):  # noqa: F811
    """마지막 글자를 확정하지 않은 채 결과를 보거나 골랐다. 그대로 확정되면 그 말이 찾은 말이다."""
    compose(window, "바", "")
    compose(window, "", "바")
    compose(window, "다")
    window._send()
    answer(window, "바다", "a.txt")
    window.move_selection(1) if used else window._dwell.timeout.emit()
    assert not window.recent.texts()
    compose(window, "", "다")
    assert window.recent.texts() == ["바다"]


def test_only_the_time_the_window_is_seen_counts(window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(recent, "SECONDS", 0.4)
    type_in(window, "회의")
    answer(window, "회의", "a.txt")
    QTest.qWait(100)
    window.hide()
    QTest.qWait(600)
    window.show()
    assert not window.recent.texts() and window._dwell.isActive() and 100 < window._dwell.remainingTime() <= 320
    QTest.qWait(450)
    assert window.recent.texts() == ["회의"]


def test_results_that_came_while_hidden_wait_for_the_window(window, monkeypatch):  # noqa: F811
    monkeypatch.setattr(recent, "SECONDS", 0.2)
    type_in(window, "회의")
    window.hide()
    answer(window, "회의", "a.txt")
    QTest.qWait(350)
    assert not window.recent.texts() and not window._dwell.isActive()
    window.show()
    QTest.qWait(350)
    assert window.recent.texts() == ["회의"]


def test_a_word_typed_anew_does_not_replace_the_one_before(window):  # noqa: F811
    find(window, "문서")
    type_in(window, "")
    find(window, "문서함")                                       # 지우고 다른 말을 쳤다
    assert window.recent.texts() == ["문서함", "문서"]
    find(window, "문서함 정리")                                  # 이어서 쳤다
    assert window.recent.texts() == ["문서함 정리", "문서"]
    window.box.selectAll()
    QTest.keyClicks(window.box, "a")                            # 모두 골라 놓고 쳤다
    assert window.recent.texts() == ["문서함 정리", "문서"]
    find(window, "문서함 정리 표")
    assert window.recent.texts() == ["문서함 정리 표", "문서함 정리", "문서"]


def test_going_back_and_typing_another_word_keeps_both(window):  # noqa: F811
    find(window, "바다 사진")
    window.box.setText("바다")                                  # 뒤를 지웠다가
    find(window, "바다 사진첩")
    assert window.recent.texts() == ["바다 사진첩", "바다 사진"]


def test_a_pasted_text_is_not_remembered(window):  # noqa: F811
    find(window, "가" * recent.LONGEST)
    type_in(window, "")
    find(window, "나" * (recent.LONGEST + 1))
    assert window.recent.texts() == ["가" * recent.LONGEST]
    window.recent.add("회의록 " * 200)
    assert len(window.recent) == 1


# 지운 말은 실행 취소로도 돌아오지 않는다


def test_undo_does_not_bring_back_what_was_erased(window):  # noqa: F811
    to_front(window)
    find(window, "계약서")
    window.box.selectAll()
    QTest.keyClick(window.box, Qt.Key.Key_Delete)
    assert window.box.isUndoAvailable()                         # 지우기 전에는 평소처럼 되돌릴 수 있다
    window._send()
    down(window)
    window.recents.rows[-1].click()
    assert not window.recent.texts() and not window.box.isUndoAvailable() and not window.box.isRedoAvailable()
    window.box.undo()
    assert window.box.text() == ""


def test_undo_does_not_bring_back_a_word_after_erasing_everything(window):  # noqa: F811
    QTest.keyClicks(window.box, "invoice")
    window.forget()
    window.box.undo()
    assert window.box.text() == "" and not window.box.isUndoAvailable()
    QTest.keyClicks(window.box, "new")                          # 그 뒤로는 평소처럼 된다
    window.box.undo()
    assert window.box.text() == "" and window.box.isRedoAvailable()


def test_undo_forgets_only_the_past_when_a_folder_is_removed(window):  # noqa: F811
    QTest.keyClicks(window.box, "abc")
    window.box.setCursorPosition(1)
    window.forget_recent()
    assert window.box.text() == "abc" and window.box.cursorPosition() == 1 and not window.box.isUndoAvailable()
