"""쉼표로 나눠 찾은 것을 화면에서 쓰기: 검색 칸 아래의 줄, 결과 줄의 글, 키워드마다의 시간 막대, 문서와 사진에서 찾은 곳."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QAccessible  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from noseout import app, keywords, look, preview  # noqa: E402
from noseout.keywords import Find  # noqa: E402
from noseout.searcher import Hit, Moment, joined, look_at  # noqa: E402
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
    when = window.when
    return [widget.text() if widget in (when.label, when.split) else widget.word for widget in (when.label, when.button, when.split, when.join) if widget.isVisible()]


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


@pytest.mark.parametrize("text", ["바다", "바다 강아지", "1,000원", "foo(a, b)", "바다,", ""])
def test_without_a_list_the_line_is_empty(window, text):
    type_in(window, text)
    assert line(window) == [] and not window.when.isVisible() and window.when.find is None and window.when.meant is None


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
    photo = joined(WORDS, [hit(r"C:\d\사진.jpg", "image", "image"), None, hit(r"C:\d\사진.jpg", "image", "ocr", excerpt="«생일» «케이크»")])
    note = joined(WORDS, [None, hit(r"C:\d\글.pdf", "pdf", "page", 3), None])
    answer(window, film(), photo, note)
    assert [item.data(app.ROW).side for item in window.items] == ["세 가지 모두 나옴", "바다, 생일 케이크", "강아지"]
    read = [item.data(Qt.ItemDataRole.AccessibleTextRole) for item in window.items]
    assert "세 가지 모두 나옴" in read[0] and "바다, 생일 케이크" in read[1]
    assert not any("없" in text or "못" in text for text in [*read, *(item.toolTip() for item in window.items)])
    assert [moment.start for moment in window.items[0].data(app.ROW).moments] == [10, 14, 18, 60, 90]      # 줄의 막대는 하나에 모두


def test_only_the_words_of_found_keywords_are_marked(window):
    type_in(window, THREE)
    note = joined(WORDS, [hit(r"C:\d\글.txt", "doc", "chunk", 1, excerpt="«바다»에 간 생일"), None, None])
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


def bar_of(found, width: int = 420):
    bar = preview.KeywordBar()
    bar.resize(width, 10)
    bar.show_parts(found.parts, found.spots, found.moments, 120)
    bar.grab()
    bar.went = []
    bar.seek.connect(bar.went.append)
    return bar


def test_each_keyword_has_a_line_with_its_count(qt):  # noqa: F811
    bar = bar_of(film(places=((10, 90), (14,), ())))
    assert [bar._side(part) for part in bar.parts] == ["2번", "1번", "못 찾음"]
    strips = [bar.strip(row) for row in range(3)]
    assert len({(strip.x(), strip.width()) for strip in strips}) == 1 and strips[0].bottom() < strips[1].top() < strips[2].top()
    assert bar.accessibleDescription() == "바다 2번: 0:11, 1:31. 강아지 1번: 0:15. 생일 케이크 못 찾음. 두 가지가 함께 나오는 곳 0:11"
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
    press(bar, Qt.Key.Key_Down)
    assert bar.row == 0 and bar.next_from(1) == 41.5 and bar.accessibleDescription().startswith("바다 3번")
    for _ in range(5):
        press(bar, Qt.Key.Key_Down)
    assert bar.row == 2 and bar.next_from(1) == 61.5
    for _ in range(5):
        press(bar, Qt.Key.Key_Up)
    assert bar.row == -1 and bar.next_from(1) == 91.5
    steps = []
    bar.step.connect(steps.append)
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
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    bar.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, QPointF(5, 5), QPointF(5, 5), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
    assert bar.toolTip() == words[0]


# 미리보기


def test_a_recording_starts_where_most_keywords_are_and_moves_between(window, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer
    path = tone(tmp_path / "녹음.wav", 60)
    found = film(path, ((2, 30), (40,), (44,)), kind="audio", duration=60)
    type_in(window, THREE)
    answer(window, found)
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 30) < .2, 10)         # 세 가지가 이어져 나오는 곳의 처음
    assert view.bar is view.each and view.each.isVisible() and not view.single.isVisible() and "함께 나오는 곳" in view.hint.text()
    assert view.player.playbackState() == QMediaPlayer.PlaybackState.PausedState
    view.bar.seek.emit(44.0)
    assert wait_for(lambda: abs(position(window) - 44) < .2, 5)
    assert window.target(window.current_hit()) == (None, pytest.approx(44, abs=.2))         # Enter와 메뉴도 옮긴 시각에서
    QTest.keyClick(window, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
    assert wait_for(lambda: abs(position(window) - 30) < .2, 5) and not view.play_button.playing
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
