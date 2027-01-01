"""검색 창: 알아들은 날짜와 종류를 보이고 끄는 줄, 해당하는 파일의 목록."""

from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from noseout import app, when_line, when_what
from noseout.names import NameHit
from test_names_app import groups, name_hit, rows
from test_ui import qt  # noqa: F401

NOW = datetime(2027, 1, 20, 14, 30)


@pytest.fixture
def window(qt, monkeypatch):  # noqa: F811
    real = when_what.read
    monkeypatch.setattr(when_line.when_what, "read", lambda text, now=None: real(text, now or NOW))
    made = app.SearchWindow()
    made.sent, made.asked = [], []
    made.name_query.connect(lambda r, t: made.sent.append((r, t, made.when.reading)))
    made.query.connect(lambda r, t: made.asked.append((r, t, made.when.reading)))
    made.engine_is_ready("준비됨")
    made.show()
    yield made
    made.close()


def type_in(window, text: str) -> None:
    window.box.setText(text)
    window._send()


def listed_hit(path: str, when: str) -> NameHit:
    hit = name_hit(path)
    hit.listed, hit.date = True, datetime.strptime(when, "%Y-%m-%d").timestamp()
    return hit


def test_the_reading_is_shown_and_one_press_turns_it_off_and_on(window):
    type_in(window, "지난달 계약서 PDF")
    assert window.when.isVisible() and window.when.label.text() == "지난달(12월 1~31일) · PDF"
    assert window.sent[-1][2].rest == "계약서" and window.asked[-1][1:] == window.sent[-1][1:]
    window.activateWindow()
    QTest.qWaitForWindowActive(window)
    QTest.keyClick(window.box, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert window.sent[-1][1:] == ("지난달 계약서 PDF", None) and window.asked[-1][2] is None
    assert window.when.isVisible() and "좁히지 않고" in window.when.label.text() and window.when.button.word == "켜기"
    window.when.button.click()
    assert window.sent[-1][2] is not None and window.when.button.word == "끄기"
    type_in(window, "계약서")
    assert not window.when.isVisible() and window.sent[-1][2] is None


def test_it_stays_off_while_the_same_words_are_being_typed(window):
    type_in(window, "지난달 PDF")
    window.when.switch()
    type_in(window, "지난달 계약서 PDF")              # 같은 날짜와 종류
    assert window.when.reading is None
    type_in(window, "지난주 PDF")                     # 다른 날짜
    assert window.when.reading is not None
    window.when.switch()
    type_in(window, "")
    type_in(window, "지난주 PDF")                     # 지우고 새로 찾는다
    assert window.when.reading is not None


def test_the_button_is_reached_and_pressed_with_the_keyboard(window):
    type_in(window, "지난달 PDF")
    window.activateWindow()
    window.box.setFocus()
    for _ in range(6):
        if window.focusWidget() is window.when.button:
            break
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_Tab)
    assert window.focusWidget() is window.when.button
    QTest.keyClick(window.when.button, Qt.Key.Key_Space)
    assert window.when.reading is None and "지난달" in window.when.button.accessibleName()


def test_enter_does_not_open_a_file_from_the_list_before_the_switch(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, *_: opened.append(path))
    type_in(window, "지난달 PDF")
    window.show_name_results(window.request, "지난달 PDF", [listed_hit(r"C:\d\새것.pdf", "2026-12-30")])
    before = window.request
    window.when.switch()
    window.open_selected()
    assert opened == []
    window.show_name_results(before, "지난달 PDF", [listed_hit(r"C:\d\새것.pdf", "2026-12-30")])      # 늦게 온 옛 결과
    window.open_selected()
    assert opened == []
    window.show_name_results(window.request, "지난달 PDF", [name_hit(r"C:\d\지난달 PDF 목록.txt")])
    window.show_results(window.request, "지난달 PDF", [])
    window.open_selected()
    assert opened == [r"C:\d\지난달 PDF 목록.txt"]


def test_only_a_date_and_a_kind_lists_the_files_without_the_engine(window):
    window.engine_ready = False
    type_in(window, "지난달 PDF")
    assert window.sent and not window.asked and window.status.text() == "찾는 중…"
    window.show_name_results(window.request, "지난달 PDF", [name_hit(r"C:\d\지난달 pdf.txt"), listed_hit(r"C:\d\나.pdf", "2026-12-30"),
                                                         listed_hit(r"C:\d\가.pdf", "2025-12-03")])
    assert groups(window) == ["이름 일치 · 1개", "지난달(12월 1~31일) · PDF · 새것부터 2개"]
    assert [row[2] for row in rows(window)] == ["", when_line.day(window.hits[1].date), "2025년 12월 3일"]
    assert "해당하는 파일 2개" in window.status.text() and window.words == []


def test_nothing_found_says_how_to_turn_it_off(window):
    type_in(window, "지난달 PDF")
    window.set_dating(True)
    window.show_name_results(window.request, "지난달 PDF", [])
    assert "지난달(12월 1~31일) · PDF" in window.status.text() and "끄기" in window.status.text()
    assert "아직 일부" in window.status.text()          # 이름 목록의 날짜를 채우는 중
    window.set_dating(False)
    window._render(window.text)
    assert "아직 일부" not in window.status.text()


def test_yesterday_is_read_again_when_the_window_comes_back_the_next_day(window, monkeypatch):
    type_in(window, "어제 PDF")
    count = len(window.sent)
    window.summon()
    assert len(window.sent) == count
    monkeypatch.setattr("test_when_line.NOW", NOW + timedelta(1))
    window.summon()
    assert len(window.sent) == count + 1 and "1월 20일" in window.when.label.text()


def test_code_search_is_never_narrowed(window):
    type_in(window, "code: 지난달 PDF")
    assert not window.when.isVisible()


def test_day():
    assert when_line.day(datetime(2027, 1, 3, 9).timestamp(), NOW) == "1월 3일"
    assert when_line.day(datetime(2025, 12, 3).timestamp(), NOW) == "2025년 12월 3일"
    assert when_line.day(1e30, NOW) == ""
