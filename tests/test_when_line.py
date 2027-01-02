"""검색 창: 알아들은 날짜와 종류를 보이고 끄는 줄, 해당하는 파일의 목록."""

from datetime import datetime, timedelta

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from noseout import app, captures, when_line, when_what
from noseout.names import NameHit
from noseout.results import HEAD, INDEX, MORE_LISTED, ROW
from test_names_app import groups, name_hit, rows
from test_ui import FakeHit, qt  # noqa: F401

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


def to_front(window) -> None:
    """단축키와 초점은 활성 창에만 닿는다. 다른 시험이 보이는 채로 남긴 창이 이 창 앞에 있으면 키가 그리로 간다(전체 시험에서 가끔 실패하던 까닭):
    남은 창을 감추고, 정말 활성 창이 된 것을 확인한다. 앱을 시작만 하고 끝난 시험은 창을 앞으로 부르는 예약(App.start)도 남기므로 밀린 일을 먼저 비운다."""
    for _ in range(3):
        QApplication.processEvents()
    for other in QApplication.topLevelWidgets():
        if other is not window and other.isVisible():
            other.hide()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window) and window.isActiveWindow()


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
    to_front(window)
    QTest.keyClick(window.box, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert window.sent[-1][1:] == ("지난달 계약서 PDF", None) and window.asked[-1][2] is None
    assert window.when.isVisible() and "좁히지 않고" in window.when.label.accessibleName() and window.when.button.word == "켜기"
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
    to_front(window)
    window.box.setFocus()
    for _ in range(6):
        if window.focusWidget() is window.when.button:
            break
        QTest.keyClick(window.focusWidget(), Qt.Key.Key_Tab)
    assert window.focusWidget() is window.when.button
    QTest.keyClick(window.when.button, Qt.Key.Key_Space)
    assert window.when.reading is None and "지난달" in window.when.button.accessibleName()


def test_the_date_or_the_kind_alone_is_left_out_and_put_back(window):
    type_in(window, "작년 바다 영상")
    line, (date, kind) = window.when, window.when.parts.values()
    assert date.isVisible() and kind.isVisible() and not line.label.isVisible()
    assert (date.word, kind.word) == ("작년(2026년)", "영상") and "빼기" in date.accessibleName()
    date.click()
    assert window.sent[-1][2].rest == "작년 바다" and window.sent[-1][2].kind.label == "영상" and not window.sent[-1][2].dated
    assert window.asked[-1][1:] == window.sent[-1][1:] and window.sent[-1][1] == "작년 바다 영상"
    assert date.dropped and not kind.dropped and "다시 넣기" in date.accessibleName() and line.button.word == "끄기"
    date.click()
    kind.click()
    assert window.sent[-1][2].rest == "바다 영상" and window.sent[-1][2].kind is None and window.sent[-1][2].dated
    date.click()                                      # 둘 다 뺐다: 쓴 말 그대로 찾는다
    assert window.sent[-1][2] is None and line.button.word == "켜기" and date.isVisible()
    line.switch()                                     # 모두 켠다
    assert window.sent[-1][2].rest == "바다" and not date.dropped and not kind.dropped


def test_one_key_still_turns_everything_off(window):
    type_in(window, "작년 영상")
    window.when.drop("kind")
    window.when.switch()
    assert window.when.reading is None and window.when.label.isVisible() and "좁히지 않고" in window.when.label.text()
    assert not any(part.isVisible() for part in window.when.parts.values())
    window.when.switch()
    assert window.when.reading is window.when.heard


def test_what_was_left_out_comes_back_when_something_else_is_typed(window):
    type_in(window, "작년 영상")
    window.when.drop("date")
    window._send(asked=False)                         # 같은 말로 저절로 다시 찾을 때는 그대로다
    assert not window.when.reading.dated
    type_in(window, "작년 바다 영상")
    assert window.when.reading.dated and window.when.reading.kind is not None and not window.when.dropped
    window.when.drop("date")
    type_in(window, "")
    type_in(window, "작년 바다 영상")
    assert window.when.reading.dated


def test_one_condition_keeps_the_line_it_had(window):
    type_in(window, "작년 계약서")
    assert window.when.label.isVisible() and not any(part.isVisible() for part in window.when.parts.values())
    window.when.drop("date")                          # 뺄 것이 하나뿐이면 Ctrl+D와 같아 따로 두지 않는다
    assert window.when.reading is not None


def test_the_keyboard_leaves_out_one_and_stays_there(window):
    type_in(window, "작년 영상")
    to_front(window)
    window.box.setFocus()
    seen = []
    for _ in range(6):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        seen.append(QApplication.focusWidget())
    date, kind = window.when.parts.values()
    assert [one for one in seen if one in (date, kind, window.when.button)] == [date, kind, window.when.button]
    kind.setFocus()
    QTest.keyClick(kind, Qt.Key.Key_Return)
    assert kind.dropped and window.when.reading.kind is None and QApplication.focusWidget() is kind
    QTest.keyClick(kind, Qt.Key.Key_Space)
    assert not kind.dropped and QApplication.focusWidget() is kind
    window.when.switch()
    assert QApplication.focusWidget() is window.when.button          # 사라진 단추에 초점이 남지 않는다


def test_enter_does_not_open_a_file_found_before_one_was_left_out(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda *a, **k: opened.append(a), raising=False)
    monkeypatch.setattr(app.opener, "open_file", lambda *a, **k: opened.append(a), raising=False)
    type_in(window, "작년 영상")
    window.show_name_results(window.request, "작년 영상", [listed_hit(r"C:\d\a.mp4", "2026-08-03")])
    assert window._usable_row() == 0
    window.when.dropped = frozenset({"date"})         # 뺐지만 아직 다시 찾지 않은 사이
    sent = len(window.sent)
    window.open_selected()
    assert not opened and len(window.sent) == sent + 1 and window.sent[-1][2].rest == "작년"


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
    assert groups(window) == ["이름 일치 · 1개", "날짜와 종류가 맞음 · 2개"]
    assert [row[2] for row in rows(window)] == ["", when_line.day(window.hits[1].date), "2025년 12월 3일"]
    assert window.narrow_words == []


def content_hit(name: str, listed: bool = False) -> FakeHit:
    hit = FakeHit(rf"C:\d\{name}", "doc", "chunk", 1.0, f"{name}의 글")
    hit.listed = listed
    return hit


def shown(window) -> list[list[str]]:
    """묶음마다 [제목, 파일들…, 더 보기]."""
    out = [[""]]
    for item in (window.list.item(i) for i in range(window.list.count())):
        title, number = item.data(ROW).title, item.data(INDEX)
        out.append([title]) if number == HEAD else out[-1].append(title if number >= 0 else "+")
    return [group for group in out if group != [""]]


def test_a_file_named_as_typed_stays_on_top_of_the_list_of_dates(window):
    """"오늘 PDF.pdf"는 날짜와 종류도 맞지만 150번째 자리로 밀리지 않는다."""
    type_in(window, "오늘 PDF")
    listed = [listed_hit(rf"C:\d\{i}.pdf", "2027-01-20") for i in range(149)] + [listed_hit(r"C:\d\오늘 PDF.pdf", "2027-01-20")]
    window.show_name_results(window.request, "오늘 PDF", [name_hit(r"C:\d\오늘 PDF.pdf"), *listed])
    top, rest = shown(window)
    assert top == ["이름 일치 · 1개", "오늘 PDF.pdf"] and rest[0] == "날짜와 종류가 맞음 · 149개"
    assert len(rest) == 150 and "오늘 PDF.pdf" not in rest and window.count.text() == "파일 150개"


def test_what_was_found_without_the_date_is_still_in_sight(window):
    """"3월 회의록"이라고 적힌 다른 달의 문서: 날짜가 맞는 것이 많아도 그 아래 바로 보이고, 차례는 전과 같다."""
    type_in(window, "3월 회의록")
    window.show_name_results(window.request, "3월 회의록", [listed_hit(rf"C:\d\회의록 {i}.txt", "2026-03-05") for i in range(6)])
    found = [content_hit("회의록 5.txt", True), content_hit("적어 둔 것.txt", True)]
    plain = [content_hit("정답.txt"), content_hit("회의록 5.txt"), content_hit("회의록 0.txt"), content_hit("다른 것.txt")]
    window.show_results(window.request, "3월 회의록", found + plain)
    assert shown(window) == [["날짜가 맞음 · 7개", "회의록 0.txt", "회의록 1.txt", "회의록 2.txt", "+"],
                             ["날짜와 상관없이 · 3개", "정답.txt", "회의록 5.txt", "다른 것.txt"]]
    window.list.setCurrentItem(next(item for item in window.nav if item.data(INDEX) == MORE_LISTED))
    window.open_selected()
    assert shown(window) == [["날짜가 맞음 · 7개", *(f"회의록 {i}.txt" for i in range(6)), "적어 둔 것.txt"],
                             ["날짜와 상관없이 · 2개", "정답.txt", "다른 것.txt"]]
    assert window.count.text() == "파일 9개"


def test_the_picked_row_stays_while_the_same_words_are_searched_again(window):
    """분석이 끝나 저절로 다시 찾을 때: 답이 하나씩 와도, 고른 줄이 든 묶음이 접히게 되어도 고른 줄이 남는다."""
    type_in(window, "3월 회의록")
    names = [listed_hit(rf"C:\d\회의록 {i}.txt", "2026-03-05") for i in range(6)]
    window.show_name_results(window.request, "3월 회의록", names)
    window.show_results(window.request, "3월 회의록", [])
    assert shown(window) == [["", *(f"회의록 {i}.txt" for i in range(6))]]
    for _ in range(6):
        QTest.keyClick(window.box, Qt.Key.Key_Down)
    picked = r"C:\d\회의록 5.txt"
    assert window.current_hit().path == window.preview.hit.path == picked
    window.engine_is_ready("준비됨")
    window.show_name_results(window.request, "3월 회의록", [])                     # 내용의 답에 있을 수 있다
    assert window.current_hit().path == window.preview.hit.path == picked
    window.show_name_results(window.request, "3월 회의록", [name_hit(r"C:\d\3월 회의록.txt"), *names])
    window.show_results(window.request, "3월 회의록", [content_hit("정답.txt")])
    assert groups(window) == ["이름 일치 · 1개", "날짜가 맞음 · 6개", "날짜와 상관없이 · 1개"] and len(window.hits) == 8
    assert window.current_hit().path == window.preview.hit.path == picked
    window.show_name_results(window.request, "3월 회의록", names[:5])
    assert window.picked is None and window.preview.hit is None                   # 두 답이 다 왔는데 없다


def test_the_row_for_more_stays_when_the_list_is_drawn_again(window):
    type_in(window, "3월 회의록")
    names = [name_hit(r"C:\d\3월 회의록.txt"), *(listed_hit(rf"C:\d\회의록 {i}.txt", "2026-03-05") for i in range(6))]
    window.show_name_results(window.request, "3월 회의록", names)
    window.show_results(window.request, "3월 회의록", [content_hit("정답.txt")])
    for _ in range(5):
        QTest.keyClick(window.box, Qt.Key.Key_Down)
    assert window.list.currentItem().data(INDEX) == MORE_LISTED
    window.refresh_names()
    window.show_name_results(window.request, "3월 회의록", names)
    assert window.list.currentItem().data(INDEX) == MORE_LISTED and len(window.hits) == 5


def test_nothing_in_the_range_says_so_above_what_was_found_before(window):
    type_in(window, "3월 회의록")
    window.show_name_results(window.request, "3월 회의록", [])
    window.show_results(window.request, "3월 회의록", [content_hit("정답.txt")])
    assert shown(window) == [["날짜가 맞는 파일 없음 · 날짜와 상관없이 · 1개", "정답.txt"]]
    type_in(window, "지난달 계약서 PDF")
    window.show_results(window.request, "지난달 계약서 PDF", [content_hit("정답.txt")])
    assert groups(window) == ["날짜와 종류가 맞는 파일 없음 · 날짜·종류와 상관없이 · 1개"]
    type_in(window, "예산 엑셀")                       # 종류만 알아들었다
    window.show_results(window.request, "예산 엑셀", [content_hit("예산.xlsx", True), content_hit("정답.txt")])
    assert groups(window) == ["종류가 맞음 · 1개", "종류와 상관없이 · 1개"]


def test_a_file_found_by_name_and_content_is_shown_once_with_what_was_found(window):
    """이름이 그대로 맞은 파일은 내용도 맞았다고 아래 묶음으로 내려가지 않는다."""
    type_in(window, "3월 회의록")
    window.show_name_results(window.request, "3월 회의록", [name_hit(r"C:\d\3월 회의록.txt"), listed_hit(r"C:\d\3월 회의록.txt", "2026-03-05")])
    window.show_results(window.request, "3월 회의록", [content_hit("3월 회의록.txt", True), content_hit("정답.txt"), content_hit("3월 회의록.txt")])
    assert shown(window) == [["이름 일치 · 1개", "3월 회의록.txt"], ["날짜와 상관없이 · 1개", "정답.txt"]]
    assert rows(window)[0][2].startswith("이름·내용") and rows(window)[0][3] == "3월 회의록.txt의 글"


def test_the_grid_has_no_titles_so_each_tile_says_it_is_out_of_the_range(window):
    type_in(window, "지난달 바다 사진")
    window.show_name_results(window.request, window.text, [listed_hit(rf"C:\d\바다 {i}.jpg", "2026-12-05") for i in range(9)])
    window.show_results(window.request, window.text, [content_hit("옛 바다.jpg")])
    assert len(window.hits) == 4
    window.set_view("grid")
    assert len(window.hits) == 10 and window.grid.item(9).data(ROW).right == "날짜·종류와 상관없이"
    window.set_view("list")
    assert len(window.hits) == 4


def test_nothing_found_says_how_to_turn_it_off(window):
    type_in(window, "지난달 PDF")
    window.set_dating(True)
    window.show_name_results(window.request, "지난달 PDF", [])
    assert window.status.text().startswith("맞는 파일이 없습니다.") and "끄기" in window.status.text()
    assert "아직 일부" in window.status.text()          # 이름 목록의 날짜를 채우는 중
    window.set_dating(False)
    window._render()
    assert "아직 일부" not in window.status.text()


@pytest.mark.parametrize("comes_back", [True, False])
def test_what_was_found_for_yesterday_is_not_opened_after_midnight(window, monkeypatch, comes_back):
    """말은 "오늘 파일" 그대로지만 어제의 오늘로 찾은 파일이다."""
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, *_: opened.append(path))
    type_in(window, "오늘 파일")
    window.show_name_results(window.request, "오늘 파일", [listed_hit(r"C:\d\어제 것.pdf", "2027-01-20")])
    window.open_selected()
    assert opened == [r"C:\d\어제 것.pdf"]
    count = len(window.sent)
    monkeypatch.setattr("test_when_line.NOW", NOW.replace(day=21, hour=0, minute=0))
    if comes_back:
        window.hide()
        window.summon()
    window.open_selected()
    window.open_selected()
    assert len(opened) == 1 and len(window.sent) == count + 1 and "1월 21일" in window.when.label.text()
    window.show_name_results(window.request, "오늘 파일", [listed_hit(r"C:\d\오늘 것.pdf", "2027-01-21")])
    window.open_selected()
    assert opened[1:] == [r"C:\d\오늘 것.pdf"]


def test_everything_is_searched_again_when_the_dates_are_filled(window):
    """만든 날을 다 채우면 이름만이 아니라 내용도 다시 찾는다. 그때까지는 결과가 있어도 일부라고 적는다."""
    window.set_dating(True)
    type_in(window, "오늘 받은 계약서")
    window.show_name_results(window.request, window.text, [])
    window.show_results(window.request, window.text, [content_hit("하나.txt", True), content_hit("전처럼.txt")])
    assert groups(window) == ["날짜가 맞음 · 1개 · 아직 일부(날짜 확인 중)", "날짜와 상관없이 · 1개"]
    window.show_results(window.request, window.text, [content_hit("전처럼.txt")])
    assert groups(window)[0] == "날짜가 맞음 · 아직 일부(날짜 확인 중)"
    QTest.keyClick(window.box, Qt.Key.Key_Down)
    count = len(window.asked)
    window.set_dating(False)
    assert len(window.asked) == count + 1 and window.asked[-1][1] == "오늘 받은 계약서"
    assert window.current_hit().path.endswith("전처럼.txt") and window.touched          # 새 답이 올 때까지 고른 줄을 지킨다
    window.show_name_results(window.request, window.text, [])
    window.show_results(window.request, window.text, [content_hit("abc.txt", True), content_hit("전처럼.txt")])
    assert groups(window) == ["날짜가 맞음 · 1개", "날짜와 상관없이 · 1개"] and window.current_hit().path.endswith("전처럼.txt")
    window.set_dating(False)
    type_in(window, "계약서")
    count = len(window.asked)
    window.set_dating(True)
    window.set_dating(False)
    assert len(window.asked) == count                   # 날짜로 찾은 것이 아니면 그대로다


def test_yesterday_is_read_again_when_the_window_comes_back_the_next_day(window, monkeypatch):
    type_in(window, "어제 PDF")
    count = len(window.sent)
    window.summon()
    assert len(window.sent) == count
    monkeypatch.setattr("test_when_line.NOW", NOW + timedelta(1))
    window.summon()
    assert len(window.sent) == count + 1 and "1월 20일" in window.when.label.text()


@pytest.mark.parametrize("width", [395, 560, 960])
def test_the_list_starts_at_the_same_place_while_typing(window, qt, width):  # noqa: F811
    """알아들은 것과 안내가 나타났다 사라져도, 길어 줄이 바뀌어도 목록은 움직이지 않는다."""
    window.index_info = {"searchable": 1234, "remaining": 5678}
    window.resize(width, 460)
    places, inside = set(), set()

    def look() -> None:
        qt.processEvents()
        places.add(window.list.mapTo(window, QPoint()).y())
        button = window.when.button
        inside.add(not button.isVisible() or window.rect().contains(QRect(button.mapTo(window, QPoint()), button.size()))
                   and button.geometry().right() <= window.when.width())

    look()
    for text in ("지", "지난", "지난달", "지난달 계", "지난달 계약서", "지난달 계약서 P", "지난달 계약서 PDF", "이번 주에 다운로드한 한글 문서", "지난달에 찍은 사진", ""):
        for names, content in (([], []), ([name_hit(r"C:\d\가.txt")], []), ([listed_hit(r"C:\d\나.pdf", "2026-12-03")], [content_hit("다.txt")])):
            window.set_dating(bool(content))
            type_in(window, text)
            look()
            window.show_name_results(window.request, text, names)
            look()
            window.show_results(window.request, text, content)
            look()
    window.show_error(-1, "검색 엔진을 시작하지 못했습니다. " * 4)
    look()
    window.set_capture(QImage(8, 8, QImage.Format.Format_RGB32))
    look()
    found = content_hit("가.txt")
    found.sure = True
    for hits in ([], [found]):
        window.show_capture_results(window.request, hits, captures.NO_FFMPEG, True)
        look()
        assert window.parts_button.isVisible()
        assert window.rect().contains(QRect(window.parts_button.mapTo(window, QPoint()), window.parts_button.size()))
    assert len(places) == 1 and inside == {True}


def test_a_message_is_where_the_list_would_be_or_below_it(window):
    type_in(window, "지난달 PDF")
    window.show_name_results(window.request, "지난달 PDF", [])
    assert window.list.note == window.status.text() != "" and not window.status.isVisible()
    window.show_name_results(window.request, "지난달 PDF", [listed_hit(r"C:\d\나.pdf", "2026-12-03")])
    window.status.setText("열었습니다: 나.pdf")
    assert window.list.note == "" and window.status.isVisible()
    assert window.status.mapTo(window, QPoint()).y() > window.list.mapTo(window, QPoint()).y()


def test_code_search_is_never_narrowed(window):
    type_in(window, "code: 지난달 PDF")
    assert not window.when.isVisible()


def test_day():
    assert when_line.day(datetime(2027, 1, 3, 9).timestamp(), NOW) == "1월 3일"
    assert when_line.day(datetime(2025, 12, 3).timestamp(), NOW) == "2025년 12월 3일"
    assert when_line.day(1e30, NOW) == ""


@pytest.mark.parametrize("how", ["replaced", "chosen", "emptied"])
def test_turning_off_is_forgotten_when_the_words_are_replaced(window, how):
    type_in(window, "작년 영상")
    window.when.switch()
    type_in(window, "작년 회의 영상")
    assert window.when.reading is None                 # 이어 치는 동안은 꺼 둔다
    if how == "replaced":
        type_in(window, "일반 검색")
    elif how == "chosen":
        window.box.selectAll()
        window.box.insert("작년 계획")                 # 첫 글자가 같아도 모두 골라 놓고 쳤다
        window._send()
    else:
        window.box.clear()
    type_in(window, "작년 회의 영상")
    assert window.when.reading is window.when.heard is not None


def test_the_kind_left_out_is_not_said_twice(window):
    type_in(window, "작년 사진 중 고양이 사진")
    window.when.drop("kind")
    assert window.sent[-1][2].rest == "고양이 사진"
    type_in(window, "작년 고양이 사진")
    window.when.drop("kind")
    assert window.sent[-1][2].rest == "고양이 사진"
