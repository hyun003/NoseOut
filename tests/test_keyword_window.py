"""쉼표로 나눠 찾은 것을 화면에서 쓰기: 검색 칸 아래의 줄, 결과 줄의 글, 키워드마다의 시간 막대, 문서와 사진에서 찾은 곳."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QAccessible, QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, keywords, look, preview  # noqa: E402
from noseout.keywords import Find  # noqa: E402
from noseout.searcher import Hit, Moment, joined, look_at  # noqa: E402
from excerpts import told  # noqa: E402
from test_names_app import name_hit, rows  # noqa: E402
from test_preview import picture, position, tone  # noqa: E402
from test_ui import press, qt, wait_for  # noqa: E402, F401
from test_when_line import type_in  # noqa: E402

THREE = "바다, 강아지, 생일 케이크"
WORDS = ["바다", "강아지", "생일 케이크"]


@pytest.fixture
def window(qt):  # noqa: F811
    made = app.SearchWindow()
    made.sent = []
    made.query.connect(lambda r, t: made.sent.append((t, made.when.find)))
    made.engine_is_ready("준비됨")
    made.setGeometry(20, 60, 560, 460)
    made.show()
    yield made
    made.close()
    made.shutdown()


def media_hit(path: str, *starts, kind: str = "video", duration: float = 120, score: float = 1.0) -> Hit | None:
    """한 키워드로 찾은 영상이나 녹음."""
    if not starts:
        return None
    segment = "frame" if kind == "video" else "audio"
    return hit(path, kind, segment, starts[0], score, moments=[Moment(at, at + 3, segment) for at in starts], info={"duration": str(duration)})


def hit(path: str, kind: str, segment: str, loc=None, score: float = 1.0, **more):
    return Hit(path=path, kind=kind, segment=segment, loc=loc, score=score, **{"z": None, "cosine": None, "keyword_rank": None, "segment_id": 1, "excerpt": None, "info": {}, **more})


def film(name: str = r"C:\d\여행.mp4", places=((10, 90), (14, 60), (18,)), words=WORDS, **more):
    return joined(words, [media_hit(name, *starts, **more) for starts in places])


def answer(window, *hits, names=()) -> None:
    window.show_name_results(window.request, window.text, list(names))
    window.show_results(window.request, window.text, list(hits))


def line(window) -> list[str]:
    """화면에 보이는 것, 왼쪽부터. 날짜와 종류를 둘 다 알아들었으면 단추가 하나씩이지만 여기서는 한 글로 잇는다."""
    when = window.when
    heard = " · ".join(part.word for part in when.parts.values() if part.isVisible()) or (when.label.text() if when.label.isVisible() else "")
    rest = [widget.text() if widget is when.split else widget.word for widget in (when.button, when.split, when.join) if widget.isVisible()]
    return [*([heard] if heard else []), *rest]


# 검색 칸 아래의 줄


def test_the_line_says_it_was_divided_and_one_press_joins_and_divides_again(window):
    type_in(window, THREE)
    assert line(window) == ["세 가지를 따로 찾았습니다", "한 문장으로 찾기"] and window.when.join.accessibleName() == "한 문장으로 찾기"
    assert window.sent[-1] == (THREE, Find(tuple(WORDS)))
    QTest.mouseClick(window.when.join, Qt.MouseButton.LeftButton)
    assert line(window) == ["한 문장으로 찾았습니다", "따로 찾기"] and window.box.text() == THREE
    assert window.sent[-1] == (THREE, Find((), (), "바다 강아지 생일 케이크"))
    window.when.join.setFocus()
    QTest.keyClick(window.when.join, Qt.Key.Key_Space)
    assert line(window) == ["세 가지를 따로 찾았습니다", "한 문장으로 찾기"] and window.sent[-1] == (THREE, Find(tuple(WORDS))) and len(window.sent) == 3


def test_one_sentence_stays_for_the_same_words_and_ends_with_new_ones(window):
    type_in(window, THREE)
    window.when.switch_join()
    window.engine_is_ready("준비됨")                                     # 분석이 끝나 저절로 다시 찾는다
    assert window.sent[-1][1].sentence and line(window)[-1] == "따로 찾기"
    type_in(window, "바다, 강아지")
    assert window.sent[-1] == ("바다, 강아지", Find(("바다", "강아지"))) and line(window)[0] == "두 가지를 따로 찾았습니다"
    type_in(window, THREE)
    assert line(window)[0] == "세 가지를 따로 찾았습니다"


@pytest.mark.parametrize("text", ["바다", "바다 강아지", "1,000원", "foo(a, b)", ""])
def test_without_a_list_the_line_is_empty(window, text):
    type_in(window, text)
    assert line(window) == [] and not window.when.isVisible() and window.when.find is None and window.when.meant is None


@pytest.mark.parametrize("text, same, label", [("바다,", "바다", []), ("고양이, 고양이", "고양이", []), ("올해 영상, 바다", "바다 올해 영상", ["끄기"])])
def test_one_thing_to_find_looks_and_searches_as_without_commas(window, text, same, label):
    """나눌 것이 하나뿐이면 나눴다는 줄도 단추도 없고, 엔진과 이름에 보내는 말도 쉼표 없이 쓴 것이다."""
    type_in(window, text)
    find = window.sent[-1][1]
    assert line(window)[1:] == label and (find.sentence, find.plain, find.words) == (same, (), ())
    window.when.switch_join()                                            # 이을 것이 없다
    assert window.when.joined is None and len(window.sent) == 1


def test_names_are_searched_without_the_commas_when_one_thing_is_left(window):
    asked = []

    class App:                                                            # App._name_query가 쓰는 것만
        erasing, window, name_search = False, None, type("Service", (), {"latest": 0})()
        name_request = type("Signal", (), {"emit": staticmethod(lambda *a: asked.append((a[1], a[4])))})()

    App.window = window
    for text in ("고양이, 고양이", "바다, 강아지", "바다"):
        type_in(window, text)
        app.App._name_query(App, window.request, text)
    assert asked == [("고양이, 고양이", "고양이"), ("바다, 강아지", ""), ("바다", "")]


def test_more_than_five_says_only_the_first_five_were_searched(window):
    type_in(window, "하나, 둘째, 셋째, 넷째, 다섯째, 여섯째")
    assert line(window)[0] == "처음 다섯 가지만 따로 찾았습니다"


def test_dates_and_kinds_are_turned_off_as_before(window):
    type_in(window, "지난달 바다, 강아지 영상")
    window.resize(960, 460)
    label, off, split, join = line(window)
    assert "영상" in label and off == "끄기" and (split, join) == ("두 가지를 따로 찾았습니다", "한 문장으로 찾기")
    assert window.sent[-1][1] == Find(("지난달 바다", "강아지 영상"), ("바다", "강아지"))
    window.when.switch()
    assert window.sent[-1][1] == Find(("지난달 바다", "강아지 영상")) and window.when.reading is None and line(window)[1] == "켜기"


def test_the_date_or_the_kind_is_left_out_of_every_keyword(window):
    """조건을 하나 빼면 그 낱말은 그것을 쓴 키워드로 돌아가고, 다른 조건은 모든 키워드에 그대로 걸린다."""
    type_in(window, "지난달 바다, 강아지 영상")
    plain = ("지난달 바다", "강아지 영상")
    QTest.mouseClick(window.when.parts["date"], Qt.MouseButton.LeftButton)
    assert window.sent[-1][1] == Find(plain, ("지난달 바다", "강아지")) and window.when.reading.rest == "지난달 바다 강아지"
    assert not window.when.reading.dated and window.when.reading.kind.label == "영상"
    QTest.mouseClick(window.when.parts["date"], Qt.MouseButton.LeftButton)
    QTest.mouseClick(window.when.parts["kind"], Qt.MouseButton.LeftButton)
    assert window.sent[-1][1] == Find(plain, ("바다", "강아지 영상")) and window.when.reading.dated and window.when.reading.kind is None
    window.when.switch_join()                                            # 뺀 채로 한 문장으로
    assert window.sent[-1][1] == Find((), (), "지난달 바다 강아지 영상") and window.when.reading.rest == "바다 강아지 영상"
    window.when.switch_join()
    window.when.drop("date")                                             # 둘 다 뺀 것은 끈 것과 같다
    assert window.sent[-1][1] == Find(plain) and window.when.reading is None and line(window)[1] == "켜기"
    window.when.switch()
    assert window.sent[-1][1] == Find(plain, ("바다", "강아지")) and not window.when.dropped


def test_the_rows_mark_the_words_used_after_leaving_one_out(window):
    type_in(window, "지난달 바다, 강아지 영상")
    window.when.drop("date")
    answer(window, film(words=["지난달 바다", "강아지"], places=((10,), (14,))))
    assert window.narrow_words == app.search_words("지난달 바다 강아지") and app.keywords._MARK not in "".join(window.narrow_words)


def test_enter_does_not_open_what_was_found_before_one_was_left_out(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, *_: opened.append(path))
    type_in(window, "지난달 바다, 강아지 영상")
    answer(window, film(words=["바다", "강아지"], places=((10,), (14,))))
    window.when.drop("kind")
    window.open_selected()
    assert opened == []
    answer(window, film(r"C:\d\뺀 것.mp4", words=["바다", "강아지 영상"], places=((10,), (14,))))
    window.open_selected()
    assert opened == [r"C:\d\뺀 것.mp4"]


def test_a_condition_written_alone_is_not_said_to_become_a_word(window):
    """"작년 영상, 바다, 강아지"에서 "작년"을 빼도 찾을 말은 둘 그대로다. 도구 설명이 보통 검색어로 찾는다고 하지 않는다."""
    for text, returns in (("작년 영상, 바다, 강아지", False), ("작년 바다, 강아지 영상", True), ("작년 영상, 바다", True), ("작년 바다 영상", True)):
        type_in(window, text)
        assert all(part.isVisible() and ("보통 검색어로" in part.toolTip()) == returns for part in window.when.parts.values()), text


@pytest.mark.parametrize("change", ["off", "date", "joined"])
def test_typing_the_same_words_anew_starts_over(window, change):
    """모두 골라 같은 말을 다시 붙여 넣었다: 끄거나 뺀 것과 한 문장으로 찾기로 한 것을 잊고, 화면도 그대로 따른다."""
    text = "지난달 바다, 강아지 영상"
    type_in(window, text)
    first = window.sent[-1]
    {"off": window.when.switch, "date": lambda: window.when.drop("date"), "joined": window.when.switch_join}[change]()
    assert window.sent[-1] != first or window.when.reading.rest != "바다 강아지"
    window.box.selectAll()
    window.box.insert(text)
    window.debounce.stop()
    window._send_typed()
    assert window.sent[-1] == first and window.when.reading is window.when.heard and line(window)[-1] in ("한 문장으로 찾기", "한 문장")
    count = len(window.sent)
    window._send_typed()                                                 # 그 뒤에는 그대로다
    assert len(window.sent) == count


@pytest.mark.parametrize("width", [395, 430, 560, 960])
def test_a_narrow_line_keeps_the_dates_and_both_buttons(window, qt, width):  # noqa: F811
    window.resize(width, 460)
    for text in ("지난달 바다, 강아지 영상", "2025년 12월 3일 바다, 강아지 한글 문서", THREE):
        for _ in range(2):
            type_in(window, text)
            window.when.switch_join()
            qt.processEvents()
            when = window.when
            for widget in (when.join, when.button):
                assert not widget.isVisible() or (widget.geometry().right() <= when.width() and widget.width() >= widget.sizeHint().width())
            assert when.join.isVisible() and when.join.accessibleName() == ("따로 찾기" if when.find.sentence else "한 문장으로 찾기")
            assert when.split.isVisible() or "찾았습니다" in when.join.toolTip()
            for part in when.parts.values():                         # 날짜와 종류는 줄더라도 무엇인지 알 수 있다
                assert not part.isVisible() or part.shown()[:2] == part.word[:2] and when.rect().contains(part.geometry())


def test_enter_waits_for_the_answer_after_the_press(window, monkeypatch):
    """한 문장으로 바꾼 뒤 답이 오기 전에는 앞의 목록에 있던 파일이 열리지 않고, 늦게 온 앞의 답도 쓰지 않는다."""
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, *_: opened.append(path))
    type_in(window, THREE)
    answer(window, film(r"C:\d\나눈 것.mp4"))
    before = window.request
    window.when.switch_join()
    window.open_selected()
    window.show_results(before, THREE, [film(r"C:\d\나눈 것.mp4")])
    window.open_selected()
    assert opened == []
    answer(window, media_hit(r"C:\d\한 문장.mp4", 5))
    window.open_selected()
    assert opened == [r"C:\d\한 문장.mp4"]


# 결과 목록


def test_rows_say_which_keywords_were_found_and_never_which_were_not(window):
    type_in(window, THREE)
    photo = joined(WORDS, [hit(r"C:\d\사진.jpg", "image", "image"), None, hit(r"C:\d\사진.jpg", "image", "ocr", excerpt=told("«생일» «케이크»"))])
    note = joined(WORDS, [None, hit(r"C:\d\글.pdf", "pdf", "page", 3), None])
    answer(window, film(), photo, note)
    assert [item.data(app.ROW).side for item in window.items] == ["세 가지 모두 나옴", "바다, 생일 케이크", "강아지"]
    read = [item.data(Qt.ItemDataRole.AccessibleTextRole) for item in window.items]
    assert "세 가지 모두 나옴" in read[0] and "바다, 생일 케이크" in read[1]
    assert not any("없" in text or "못" in text for text in [*read, *(item.toolTip() for item in window.items)])
    assert [moment.start for moment in window.items[0].data(app.ROW).moments] == [10, 14, 18, 60, 90]      # 줄의 막대는 하나에 모두


def test_only_the_words_of_found_keywords_are_marked(window):
    type_in(window, THREE)
    note = joined(WORDS, [hit(r"C:\d\글.txt", "doc", "chunk", 1, excerpt=told("«바다»에 간 생일")), None, None])
    answer(window, note)
    assert window._words_for(note) == ["바다"]


def test_enter_opens_where_most_keywords_are(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda *a, **k: opened.append(a))
    type_in(window, THREE)
    found = film(places=((10, 90), (14, 92), (95,)))
    assert [spot.words for spot in found.spots] == [(0, 1), (0, 1, 2)]
    assert app.open_target(found) == (None, 91.5) and app.thumb_key(found) == (found.path, 91.5)
    alone = film(places=((10,), (60,), ()))
    assert app.open_target(alone) == app.open_target(media_hit(alone.path, 10)) and app.thumb_key(alone) == (alone.path, 11.5)


def named(path: str) -> Hit:
    return hit(path, "video", "name", None, 9.0, info={"duration": "120"})


@pytest.mark.parametrize("found", [
    film(), film(places=((10, 90), (14, 92), (95,))), film(places=((60,), (10,), ())),
    joined(WORDS, [named(r"C:\d\바다.mp4"), media_hit(r"C:\d\바다.mp4", 40), None]),                     # 가장 잘 맞은 것은 이름이다
    joined(WORDS, [named(r"C:\d\바다.mp4"), None, None])], ids=["together", "later", "apart", "name first", "name only"])
def test_the_list_the_preview_enter_and_the_menu_show_the_same_moment(window, monkeypatch, found):
    monkeypatch.setattr(app.uses.opener, "starts_at", lambda *_: True)
    monkeypatch.setattr(app.uses, "condition", lambda path: "")
    type_in(window, THREE)
    answer(window, found)
    first = look_at(found, 120) if found.moments else None             # 미리보기가 처음 보일 시각 (Preview._play)
    assert window.target(window.hits[0]) == (None, first) and window.uses.moment(window.hits[0]) == first
    assert app.thumb_key(found) == ((found.path, first) if found.moments else None)


def test_enter_opens_the_page_being_looked_at(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, page=None, seconds=None: opened.append((page, seconds)))
    path = r"C:\d\글.pdf"
    note = joined(WORDS, [hit(path, "pdf", "page", 3, 2.0), hit(path, "pdf", "page", 8), None])
    type_in(window, THREE)
    answer(window, note)
    window.move_selection(1)
    window.open_selected()
    QTest.mouseClick(window.preview.places.rows[1], Qt.MouseButton.LeftButton)
    window.open_selected()
    window.escape()
    window.open_selected()
    assert opened == [(3, None), (8, None), (3, None)]


def test_copying_and_the_menu_wait_for_the_answer_to_the_way_being_searched(window, monkeypatch, no_real_clipboard):
    """말이 같아도 한 문장으로 바꾸면 다른 검색이다. 답이 오기 전에는 앞의 결과를 복사하거나 메뉴를 열지 않고, 되돌리면 다시 기다린다."""
    monkeypatch.setattr(app.uses, "condition", lambda path: "")
    type_in(window, THREE)
    parts, sentence = film(r"C:\d\나눈 것.mp4"), media_hit(r"C:\d\한 문장.mp4", 5)

    def usable() -> bool:
        return window.means(window._found_for.get(0))

    answer(window, parts)
    window.move_selection(1)
    window.uses.copy_chosen()
    assert usable() and len(no_real_clipboard) == 1
    for found in (sentence, parts):
        window.when.switch_join()
        window.uses.copy_chosen()
        assert not usable() and len(no_real_clipboard) == 1
        answer(window, found)
        assert usable()
    window.box.setText("바다, 강아지")                                  # 더 치는 동안
    window.uses.copy_chosen()
    assert not usable() and len(no_real_clipboard) == 1


def test_what_was_chosen_stays_while_the_same_list_is_searched_again(window):
    type_in(window, THREE)
    found = [film(rf"C:\d\{i}.mp4") for i in range(4)]
    answer(window, *found)
    for _ in range(3):
        window.move_selection(1)
    chosen = window.current_hit().path
    window.engine_is_ready("준비됨")
    window.show_name_results(window.request, THREE, [])
    assert window.current_hit().path == chosen
    window.show_results(window.request, THREE, found[::-1])
    assert window.current_hit().path == chosen
    window.when.switch_join()                                         # 다른 검색이다
    answer(window, media_hit(r"C:\d\다른 것.mp4", 5))
    assert window.picked is None and window.preview.hit is None


def test_a_file_whose_name_has_the_comma_is_found_by_name_as_before(window):
    type_in(window, "바다, 강아지")
    answer(window, film(words=WORDS[:2], places=((10,), (14,))), names=[name_hit(r"C:\d\바다, 강아지.txt")])
    assert [row[0] for row in rows(window)] == ["바다, 강아지.txt", "여행.mp4"]


# 키워드마다의 시간 막대


def bar_of(found, width: int = 420, duration: float = 120):
    bar = preview.KeywordBar()
    bar.resize(width, 10)
    bar.show_parts(found.parts, found.spots, found.moments, duration)
    bar.grab()
    bar.went = []
    bar.seek.connect(bar.went.append)
    return bar


def test_each_keyword_has_a_line_with_its_count(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 90), (14,), ())))
    assert [bar._side(part) for part in bar.parts] == ["2번", "1번", "못 찾음"]
    strips = [bar.strip(row) for row in range(3)]
    assert len({(strip.x(), strip.width()) for strip in strips}) == 1 and strips[0].bottom() < strips[1].top() < strips[2].top()
    assert bar.accessibleDescription() == "바다 2번. 강아지 1번. 생일 케이크 못 찾음. 함께 나오는 곳 1곳"
    named = preview.Part("바다", hit(r"C:\d\바다.mp4", "video", "name"))
    assert bar._side(named) == "이름에서 찾음"


def test_marks_are_yellow_only_where_found_and_the_position_crosses_every_line(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 90), (14,), ())))
    bar.set_position(60)
    image, strips = bar.grab().toImage(), [bar.strip(row) for row in range(3)]
    scale = image.devicePixelRatio()

    def color(x: int, row: int) -> str:
        return image.pixelColor(round(x * scale), round(strips[row].center().y() * scale)).name()

    def has(row: int) -> bool:
        return any(color(x, row) == look.LIGHT.found.lower() for x in range(strips[row].left(), strips[row].right()))

    assert [has(row) for row in range(3)] == [True, True, False]
    middle = strips[0].x() + round(strips[0].width() / 2)
    assert {color(middle, row) for row in range(3)} == {look.LIGHT.ink.lower()}


def test_pressing_a_mark_or_a_time_goes_there(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 90), (14,), (60,))))
    strip = bar.strip(2)
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(strip.x() + round(strip.width() * 61.5 / 120), strip.center().y()))
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar._times[0][0].center())
    strip = bar.strip(1)                                               # 표시가 없는 자리는 그 시각으로
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(strip.x() + strip.width() // 2, strip.center().y()))
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(4, strip.center().y()))       # 키워드의 글자는 누르는 것이 아니다
    assert bar.went[:2] == [61.5, 11.5] and bar.went[2] == pytest.approx(60, abs=.5) and len(bar.went) == 3


def test_moving_goes_between_places_together_then_one_keyword(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 40, 90), (14, 92), (60,))))
    assert [spot.at for spot in bar.spots] == [11.5, 91.5]
    assert bar.next_from(1) == 11.5
    bar.set_position(11.5)
    assert bar.next_from(1) == 91.5
    steps = []
    bar.step.connect(steps.append)
    press(bar, Qt.Key.Key_Down)
    press(bar, Qt.Key.Key_Right)
    assert bar.row == 0 and bar.went == [41.5] and bar.accessibleDescription() == "바다 3번"
    assert bar.next_from(1) == 91.5                                   # Alt+→는 줄을 골랐어도 함께 나오는 곳으로
    for _ in range(5):
        press(bar, Qt.Key.Key_Down)
    press(bar, Qt.Key.Key_Right)
    assert bar.row == 2 and bar.went == [41.5, 61.5] and not steps
    for _ in range(5):
        press(bar, Qt.Key.Key_Up)
    assert bar.row == -1 and bar.next_from(1) == 91.5
    press(bar, Qt.Key.Key_Right)
    press(bar, Qt.Key.Key_Left)
    assert steps == [1, -1]
    apart = bar_of(film(places=((10,), (60,), ())))
    apart.set_position(11.5)
    assert not apart.spots and apart.next_from(1) == 61.5            # 함께 나오는 곳이 없으면 모든 순간 사이


@pytest.mark.parametrize("width", [170, 240, 420, 900])
def test_long_keywords_and_narrow_windows_keep_the_strip(qt, width):  # noqa: F811
    words = ["아주 길게 적은 키워드라서 한 줄에 다 들어가지 않는 말" * 2, "강아지"]
    found = film(words=words, places=(tuple(range(0, 110, 20)), tuple(range(4, 114, 20))))
    bar = bar_of(found, width)
    strip = bar.strip()
    assert strip.width() >= 20 and strip.right() < width and strip.x() <= width * .3 + look.GAP
    assert bar._times and all(rect.right() <= width for rect, _ in bar._times[1:])
    QTest.mouseMove(bar, QPoint(5, 5))
    bar.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(5, 5), QPointF(5, 5), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert bar.toolTip() == words[0]


def mouse(bar, what: str, x: float, y: float, held: bool = True) -> None:
    """누르기, 누른 채 움직이기, 놓기. 진짜 마우스는 쓰지 않는다."""
    kind = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove, "release": QEvent.Type.MouseButtonRelease}[what]
    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    QApplication.sendEvent(bar, QMouseEvent(kind, QPointF(x, y), QPointF(x, y), none if what == "move" else left,
                                            left if held and what != "release" else none, Qt.KeyboardModifier.NoModifier))


def single(moments, duration: float, width: int = 420):
    bar = preview.TimeBar()
    bar.resize(width, 40)
    bar.show_moments(moments, duration)
    bar.grab()
    bar.went = []
    bar.seek.connect(bar.went.append)
    return bar


def crowded(width: int = 300) -> list[Moment]:
    """한 시간짜리에서 30초마다 1초씩: 그린 표시가 서로 겹친다."""
    return [Moment(at, at + 1, "audio") for at in range(0, 3600, 20)]


def test_pressing_crowded_marks_goes_to_the_nearest_moment(qt):  # noqa: F811
    """표시가 겹쳐도 누른 자리의 시각에 가장 가까운 순간이다. 처음 것이 아니다. 한 줄짜리 막대도 같다."""
    moments = crowded()
    alone = single(moments, 3600, 300)
    each = bar_of(joined(WORDS, [hit(r"C:\d\긴 것.mp4", "video", "audio", 0, moments=moments, info={"duration": "3600"}), None, None]), 420, 3600)
    for bar in (alone, each):
        strip = bar.strip()
        for x in range(2, strip.width() - 2, 7):
            bar.went.clear()
            mouse(bar, "press", strip.x() + x, strip.center().y())
            mouse(bar, "release", strip.x() + x, strip.center().y())
            time = x / strip.width() * 3600
            assert bar.went == [min((m.start for m in moments), key=lambda start: max(start - time, time - start - 1, 0))], x


def test_a_long_moment_is_not_lost_to_a_short_one_beside_it(qt):  # noqa: F811
    bar = single([Moment(0, 80, "audio"), Moment(82, 83, "audio")], 100, 300)
    mouse(bar, "press", 237, 8)                                           # 79초: 긴 것의 끝이지만 그 안이다
    assert bar.went == [0]


def test_without_a_known_length_marks_are_pressed_where_they_are_drawn(qt):  # noqa: F811
    moments = [Moment(10, 13, "audio"), Moment(50, 53, "audio"), Moment(97, 100, "audio")]
    alone = single(moments, 0)
    each = bar_of(joined(WORDS, [hit(r"C:\d\a.mp4", "video", "audio", 10, moments=moments[:2]), hit(r"C:\d\a.mp4", "video", "audio", 97, moments=moments[2:]), None]), 420, 0)
    for bar, rows in ((alone, (0, 0, 0)), (each, (0, 0, 1))):
        image, scale = bar.grab().toImage(), bar.devicePixelRatioF()
        for moment, row in zip(moments, rows):
            strip = bar.strip(row) if bar is each else bar.strip()
            x = strip.x() + round((moment.start + 1.5) / 100 * strip.width())
            assert image.pixelColor(round(x * scale), round(strip.center().y() * scale)).name() == look.LIGHT.found.lower()
            bar.went.clear()
            mouse(bar, "press", x, strip.center().y())
            assert bar.went == [moment.start]
        bar.set_position(50)                                              # 재생 위치도 같은 눈금이다
        middle = strip.x() + round(strip.width() / 2)
        image = bar.grab().toImage()
        assert image.pixelColor(round(middle * scale), round(strip.center().y() * scale)).name() == look.LIGHT.ink.lower()


@pytest.mark.parametrize("many", [False, True])
def test_dragging_follows_and_ends_where_it_is_let_go(qt, many):  # noqa: F811
    bar = bar_of(film(places=((10,), (60,), ()))) if many else single([Moment(10, 13, "frame")], 120)
    strip, followed = bar.strip(), []
    bar.dragged.connect(followed.append)
    y = strip.center().y()
    mouse(bar, "press", strip.x() + strip.width() * .3, y)
    mouse(bar, "move", strip.x() + strip.width() * .3 + 2, y)             # 손이 조금 떨린 것은 누른 것이다
    assert bar.went == [pytest.approx(36, abs=.5)] and not followed
    for part in (.4, .5, .6):
        mouse(bar, "move", strip.x() + strip.width() * part, y + 200)     # 막대 밖으로 나가도 따라간다
    assert followed == [pytest.approx(120 * part, abs=.5) for part in (.4, .5, .6)] and len(bar.went) == 1
    mouse(bar, "release", strip.x() + strip.width() * 3, y)
    assert bar.went[1:] == [120]
    mouse(bar, "move", strip.x() + 30, y, held=False)
    mouse(bar, "release", strip.x() + 30, y)
    assert len(followed) == 3 and len(bar.went) == 2


def test_the_chosen_keyword_is_kept_by_its_word(qt):  # noqa: F811
    """새 결과가 와도 고른 키워드가 그대로다. 줄의 차례가 바뀌면 그 줄로 따라가고, 없어지면 고르지 않은 것이 된다."""
    bar = bar_of(film())
    press(bar, Qt.Key.Key_Down)
    press(bar, Qt.Key.Key_Down)
    assert bar.parts[bar.row].word == "강아지"
    again = film(places=((20,), (24, 70), (28,)))
    bar.show_parts(again.parts, again.spots, again.moments, 120)
    assert bar.row == 1 and bar.accessibleDescription() == "강아지 2번"
    turned = film(words=["고양이", "새", "강아지"])
    bar.show_parts(turned.parts, turned.spots, turned.moments, 120)
    assert bar.row == 2
    bar.show_parts(film(words=["고양이", "새", "말"]).parts, [], [], 120)
    assert bar.row == -1


def test_where_it_is_now_is_said_shortly(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 40, 90), (14, 92), (60,))))
    said = []
    for at in (11.5, 91.5, 41.5, 30):
        bar.set_position(at)
        said.append(bar.here())
    assert said == ["0:11, 바다, 강아지, 함께 나오는 곳 2곳 가운데 1번째", "1:31, 바다, 강아지, 함께 나오는 곳 2곳 가운데 2번째", "0:41, 바다", "0:30"]
    press(bar, Qt.Key.Key_Down)
    bar.set_position(41.5)
    assert bar.here() == "0:41, 바다, 3번 가운데 2번째"
    alone = single([Moment(10, 13, "frame"), Moment(50, 53, "frame")], 120)
    alone.set_position(51.5)
    assert alone.here() == "0:51, 나온 순간 2곳 가운데 2번째" and alone.accessibleDescription() == "나온 순간 2곳"
    many = [Moment(at, at + 1, "audio") for at in range(0, 2000, 2)]
    long = bar_of(joined(WORDS, [hit(r"C:\d\a.mp4", "video", "audio", 0, moments=many, info={"duration": "2000"}) for _ in range(2)] + [None]), 420, 2000)
    assert len(long.accessibleDescription()) < 100 and len(single(many, 2000).accessibleDescription()) < 100


def test_a_thousand_places_are_counted_once(qt, monkeypatch):  # noqa: F811
    """줄을 옮길 때마다 함께 나오는 곳을 모두 다시 세지 않는다: 천 곳에서 86ms가 걸렸다."""
    words = WORDS[:2]
    found = joined(words, [hit(r"C:\d\a.mp4", "video", "audio", 0, moments=[Moment(at + shift, at + shift + 1, "audio") for at in range(0, 30_000, 30)], info={"duration": "30000"})
                           for shift in (0, 4)])
    assert len(found.spots) == 1000
    counted = []

    class Counted(tuple):
        def __len__(self):
            counted.append(1)
            return super().__len__()

    for spot in found.spots:
        spot.words = Counted(spot.words)
    bar = bar_of(found, 420, 30_000)
    counted.clear()
    for key in (Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Up):
        press(bar, key)
        bar.grab()
    assert len(counted) < 100
    took = []
    for _ in range(9):
        began = time.perf_counter()
        press(bar, Qt.Key.Key_Down if len(took) % 2 else Qt.Key.Key_Up)
        bar.grab()
        took.append(time.perf_counter() - began)
    assert sorted(took)[4] < .05                                          # 이 PC에서 재면 2ms쯤. 느린 시험 컴퓨터의 여유를 둔다


# 미리보기


def test_a_recording_starts_where_most_keywords_are_and_moves_between(window, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer
    path = tone(tmp_path / "녹음.wav", 60)
    found = film(path, ((2, 37), (40,), (44,)), kind="audio", duration=60)
    type_in(window, THREE)
    answer(window, found)
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 39) < .2, 10)         # 세 가지가 이어져 나오는 곳: 마지막 것의 5초 앞
    assert view.bar is view.each and view.each.isVisible() and not view.single.isVisible() and "함께 나오는 곳" in view.hint.text()
    assert view.player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    view.bar.seek.emit(44.0)
    assert wait_for(lambda: abs(position(window) - 44) < .2, 5)
    assert window.target(window.current_hit()) == (None, pytest.approx(44, abs=.2))         # Enter와 메뉴도 옮긴 시각에서
    QTest.keyClick(window, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert wait_for(lambda: abs(position(window) - 39) < .2, 5) and not view.play_button.playing
    # 한 문장으로 찾으면 막대가 하나인 지금의 미리보기로, 되돌리면 다시 키워드마다
    window.when.switch_join()
    answer(window, media_hit(path, 50, kind="audio", duration=60))
    window.move_selection(1)
    assert wait_for(lambda: view.bar is view.single and view.single.isVisible() and not view.each.isVisible(), 10)
    window.when.switch_join()
    answer(window, found)
    window.move_selection(1)
    assert wait_for(lambda: view.bar is view.each and view.each.isVisible(), 10)
    window.escape()
    assert view.player.source().isEmpty()


def test_dragging_moves_the_player_at_intervals_and_stops_where_let_go(window, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer
    path = tone(tmp_path / "녹음.wav", 60)
    type_in(window, THREE)
    answer(window, film(path, ((2, 37), (40,), (44,)), kind="audio", duration=60))
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 39) < .2, 10)
    view.sound.setMuted(True)
    view.toggle()
    assert wait_for(lambda: view.play_button.playing, 5)
    moved, real = [], view.player.setPosition
    view.player.setPosition = lambda at: (moved.append(at), real(at))
    for i in range(200):
        view.bar.dragged.emit(5 + i * .1)
    assert len(moved) == 1 and view.bar.position == pytest.approx(24.9) and view.time.text().startswith("0:24")      # 시각과 선은 바로, 재생 위치는 모아서
    assert wait_for(lambda: moved[-1] == 24900, 5) and view.player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    view.bar.seek.emit(30.0)
    assert moved[-1] == 30000 and not view.following.isActive() and wait_for(lambda: view.play_button.playing, 5)       # 듣던 중이었으면 이어서 듣는다
    view.toggle()
    assert wait_for(lambda: not view.play_button.playing, 5) and 29.9 < position(window) < 33
    view.bar.dragged.emit(10.0)
    window.escape()                                                       # 끄는 도중에 닫아도 남는 것이 없다
    assert not view.following.isActive() and view._dragged is None


def test_a_bar_changed_while_dragging_ends_the_drag_there(window, tmp_path):
    """끄는 사이 새 결과가 와 막대가 키워드마다의 것에서 하나로 바뀌었다. 숨은 막대에는 놓았다는 것이 오지 않는다: 시각이 손에 묶인 채 남지 않는다."""
    path = tone(tmp_path / "녹음.wav", 60)
    type_in(window, THREE)
    answer(window, film(path, ((2, 37), (40,), (44,)), kind="audio", duration=60))
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 39) < .2, 10)
    strip = view.each.strip()
    mouse(view.each, "press", strip.x() + 20, strip.center().y())
    mouse(view.each, "move", strip.x() + strip.width() / 2, strip.center().y())
    assert view.following.isActive()
    view.refresh([Moment(50, 53, "audio")], [], [], None)
    assert view.bar is view.single and not view.following.isActive() and view._dragged is None and view.bar.position == pytest.approx(30, abs=.5)
    mouse(view.each, "release", strip.x() + 20, strip.center().y())
    assert view.bar.position == pytest.approx(30, abs=.5)
    view.single.seek.emit(50.0)
    assert wait_for(lambda: abs(position(window) - 50) < .2 and abs(view.bar.position - 50) < .2, 5)


def test_a_file_found_only_by_name_opens_where_it_was_moved_to(window, tmp_path, monkeypatch):
    monkeypatch.setattr(app.uses.opener, "starts_at", lambda *_: True)           # 시각부터 여는 프로그램이 이 PC에 있든 없든
    path = tone(tmp_path / "바다.wav", 30)
    type_in(window, "바다")
    for found in (name_hit(path, "audio"), hit(path, "audio", "name", info={"duration": "30"})):
        window.preview.clear()
        answer(window, *([] if found.__class__ is not Hit else [found]), names=[found] if found.__class__ is not Hit else ())
        window.move_selection(1)
        view = window.preview.media
        assert wait_for(lambda: view._ready, 10)
        assert window.target(window.current_hit()) == (None, None)            # 옮기지 않았으면 처음부터
        view.bar.seek.emit(12.0)
        assert window.target(window.current_hit()) == (None, 12.0) and window.uses.moment(window.current_hit()) == 12.0


def test_choosing_a_keyword_survives_a_new_answer_while_in_the_bar(window, tmp_path):
    """재생하지 않고 막대에서 키워드만 고른 동안 색인이 바뀌어 새 답이 와도, 막대와 고른 키워드가 그대로다."""
    path = tone(tmp_path / "녹음.wav", 60)
    type_in(window, THREE)
    answer(window, film(path, ((2, 37), (40,), (44,)), kind="audio", duration=60))
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready, 10)
    view.each.setFocus()
    press(view.each, Qt.Key.Key_Down)
    press(view.each, Qt.Key.Key_Down)
    window.engine_is_ready("준비됨")
    answer(window, film(path, ((2, 37), (40, 50), (44,)), kind="audio", duration=60))
    assert wait_for(lambda: len(view.each.parts[1].moments) == 2, 10)
    assert view.each.hasFocus() and view.each.row == 1 and view.path == path
    assert window.target(window.current_hit()) == (None, pytest.approx(position(window), abs=.05))


def test_a_changed_document_is_drawn_again_where_it_was_being_read(window):
    path = r"C:\d\글.txt"

    def note(first: str, fourth: str) -> Hit:
        return joined(WORDS, [hit(path, "doc", "chunk", 1, 2.0, body=first), hit(path, "doc", "chunk", 4, body=fourth), None])

    type_in(window, THREE)
    answer(window, note("옛 바다", "옛 강아지"))
    window.move_selection(1)
    QTest.mouseClick(window.preview.places.rows[1], Qt.MouseButton.LeftButton)
    window.engine_is_ready("준비됨")
    answer(window, note("새 바다", "새 강아지"))
    assert window.preview.text.toPlainText() == "새 강아지" and window.target(window.current_hit()) == (None, None)
    assert [row.shown for row in window.preview.places.rows] == [False, True, False]
    type_in(window, "바다")                                                # 키워드가 하나여도 같다
    for body in ("옛 본문", "새 본문"):
        window.engine_is_ready("준비됨")
        answer(window, hit(path, "doc", "chunk", 1, body=body))
        if window.preview.hit is None:
            window.move_selection(1)
        assert window.preview.text.toPlainText() == body


@pytest.mark.parametrize("scale, tall", [(2.0, 640), (1.0, 640)])
def test_five_keywords_do_not_push_the_window_off_a_small_screen(window, qt, monkeypatch, scale, tall):  # noqa: F811
    """1366×768에서 글자 크기 200%: 줄이 늘어도 창은 그대로이고, 남는 줄은 넘겨 본다. 영상은 120px를 지킨다."""
    monkeypatch.setattr(look, "_scale", scale)
    window.restyle()
    window.setGeometry(0, 0, 900, tall)
    words, view = ["바다", "강아지", "생일 케이크", "불꽃놀이", "눈사람"], window.preview.media
    heights = []
    type_in(window, ", ".join(words))
    answer(window, film())
    window.move_selection(1)
    window.preview.settle.stop()
    window.preview.stack.setCurrentWidget(view)
    view.screen.show()
    for count in (2, 5):
        found = film(words=words[:count], places=tuple((10 + 3 * i, 60 + 3 * i) for i in range(count)))
        view._show_moments(found.moments, 120, found.parts, found.spots)
        for _ in range(5):
            qt.processEvents()
        heights.append(window.height())
    assert heights == [tall, tall] and view.screen.height() >= 120
    lines = view.lines
    assert lines.height() >= 2 * view.each._pitch() and (scale == 2.0) == (lines.verticalScrollBar().maximum() > 0)
    view.each.setFocus()
    for row in range(5):
        press(view.each, Qt.Key.Key_Down)
        top = view.each.mapTo(lines.viewport(), QPoint(0, row * view.each._pitch())).y()
        assert 0 <= top and top + view.each._pitch() <= lines.viewport().height()          # 고른 줄은 언제나 보인다


@pytest.mark.parametrize("found", [
    joined(WORDS[:2], [hit(r"C:\d\말.mp4", "video", "speech", 90, 9.0, excerpt=told("«바다» 바다"), moments=[Moment(38, 39.5, "speech", "바다가 보여"), Moment(90, 91, "speech", "바다 바다")]),
                       hit(r"C:\d\말.mp4", "video", "frame", 40, moments=[Moment(40, 43, "frame")])]),
    hit(r"C:\d\장면.mp4", "video", "frame", 70, moments=[Moment(10, 13, "frame"), Moment(70, 73, "frame")], info={"duration": "100"}),
    hit(r"C:\d\말.mp4", "video", "speech", 70, excerpt=told("«바다» 바다"), moments=[Moment(10, 13, "frame"), Moment(70, 73, "speech", "바다 바다")], info={"duration": "100"}),
    hit(r"C:\d\바다.mp4", "video", "name", None, moments=[Moment(10, 13, "frame")], info={"duration": "100"}),
], ids=["keywords", "scene", "sentence", "name"])
def test_everything_in_the_list_points_at_one_moment(window, monkeypatch, found):
    """목록의 시각, 그림, 글, 도구 설명, 격자, 미리보기의 처음 자리, Enter, 메뉴."""
    monkeypatch.setattr(app.uses.opener, "starts_at", lambda *_: True)
    monkeypatch.setattr(app.uses, "condition", lambda path: "")
    type_in(window, "바다, 강아지" if found.parts else "바다")
    answer(window, found)
    at = look_at(found, app.duration_of(found))
    assert app.thumb_key(found) == (found.path, at) and window.target(window.hits[0]) == (None, at) == app.open_target(found) and window.uses.moment(window.hits[0]) == at
    row, shown = window.items[0].data(app.ROW), preview.clock(at)
    for item in (window.items[0], window.grid.item(0)):
        assert item.data(app.ROW).at in ("", shown) and (found.segment == "name" or shown in item.toolTip())
    if found.segment == "speech":
        assert row.at == shown and row.detail == next(moment.text for moment in found.moments if moment.kind == "speech" and moment.start == at)


def test_a_document_turns_to_where_each_keyword_is(window):
    path = r"C:\d\글.txt"
    note = joined(WORDS, [hit(path, "doc", "chunk", 1, 2.0, body="첫 부분의 바다"), hit(path, "doc", "chunk", 4, body="넷째 부분의 강아지"), None])
    type_in(window, THREE)
    answer(window, note)
    window.move_selection(1)
    places = window.preview.places
    assert places.isVisible() and [row.accessibleName() for row in places.rows] == ["바다 첫 부분", "강아지 4번째 부분", "생일 케이크 못 찾음"]
    assert [row.isEnabled() for row in places.rows] == [True, True, False] and [row.shown for row in places.rows] == [True, False, False]
    assert window.preview.text.toPlainText() == "첫 부분의 바다"
    places.rows[1].setFocus()
    QTest.keyClick(places.rows[1], Qt.Key.Key_Space)
    assert window.preview.text.toPlainText() == "넷째 부분의 강아지" and window.preview.place.text() == "4번째 부분"
    assert [row.shown for row in places.rows] == [False, True, False] and places.rows[1].accessibleDescription() == "지금 보이는 곳"
    type_in(window, "바다")
    answer(window, hit(path, "doc", "chunk", 1, body="첫 부분의 바다"))
    window.move_selection(1)
    assert not places.isVisible() and not places.rows


def test_a_photo_says_where_each_keyword_was_found(window, tmp_path):
    path = picture(tmp_path / "사진.png", "red")
    type_in(window, THREE)
    answer(window, joined(WORDS, [hit(path, "image", "image"), None, hit(path, "image", "ocr")]))
    window.move_selection(1)
    places = window.preview.places
    assert [row.accessibleName() for row in places.rows] == ["바다 그림에서 찾음", "강아지 못 찾음", "생일 케이크 글자에서 찾음"]
    assert not any(row.isEnabled() for row in places.rows)            # 한 장뿐이라 옮겨 갈 곳이 없다


def test_screen_readers_get_names_for_everything_new(window, qt):  # noqa: F811
    type_in(window, THREE)
    for widget in (window.when.join, window.when.split):
        assert QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name)
    assert preview.KeywordBar().accessibleName() and keywords.count(3) == "세 가지"
