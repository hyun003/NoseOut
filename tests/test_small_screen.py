"""작은 화면(800x600의 배율 100, 150, 200%)에서 글자를 225%까지 키워도 검색 창이 화면을 넘지 않고, 첫 결과 한 줄과 알아들은 조건을 읽을 수 있다.
자리가 모자라면 안내와 아래의 단추 줄을 접고, 접은 것은 단추와 메뉴로 볼 수 있다. 그리고 Enter 단추의 말이 실제로 하는 일과 같다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QMenu  # noqa: E402

from noseout import app, captures, look, start, tight  # noqa: E402
from test_keyword_window import answer, film  # noqa: E402
from test_preview import Found, show, window  # noqa: E402,F401
from test_ui import press, qt, wait_for  # noqa: E402,F401

# 쓸 수 있는 넓이(논리 픽셀)와 글자 크기: 800x600의 배율 100, 150, 200%. 작업 표시줄(48)이 있을 때와 없을 때
SCREENS = [(int(800 / dpi), int((600 - bar) / dpi), scale) for dpi in (1, 1.5, 2) for bar in (0, 48) for scale in (1.0, 2.0, 2.25)]
TIGHT = (400, 300, 2.25)
IDS = lambda s: f"{s[0]}x{s[1]}-{s[2] * 100:.0f}"  # noqa: E731


def rest(seconds: float = 0.05) -> None:
    wait_for(lambda: False, seconds)


def on_page(window, widget) -> QRect:  # noqa: F811
    return QRect(widget.mapTo(window, QPoint(0, 0)), widget.size()).translated(window.geometry().topLeft())


@pytest.fixture
def small(window, monkeypatch, request):  # noqa: F811
    """`request.param`: 화면의 넓이. 창은 저장해 둔 자리(화면의 맨 아래)에서 열린다."""
    *size, scale = request.param
    area = QRect(0, 0, *size)
    monkeypatch.setattr(app, "screen_rects", lambda: [area.getRect()])
    monkeypatch.setattr(look, "_scale", scale)
    window.hide()
    window.restyle()
    window.geometries["small"] = [0, area.height(), 560, 460]
    window.apply_geometry()
    window.show()
    show(window, [Found(rf"C:\d\회의 {i}.txt", "doc", "chunk", 1.0, "회의") for i in range(5)])
    rest()
    return window, area


def inside(window, area) -> None:  # noqa: F811
    """창이 화면 안에 있고, 보이는 단추는 모두 창 안에서 서로 겹치지 않고 글이 잘리지 않는다."""
    rest()
    place = window.geometry()
    assert place.width() <= area.width() and place.top() >= app.prefs.TITLE_BAR and place.bottom() <= area.bottom()
    buttons = [one for one in (*window.foot_buttons, window.more_button, window.note_button, window.kind_filter, window.view_mode, window.when.button,
                           window.when.join)
               if one.isVisible()]
    places = [on_page(window, one) for one in buttons]
    assert all(place.contains(one) for one in places)
    assert not any(a.intersects(b) for i, a in enumerate(places) for b in places[i + 1:])
    assert all(one.width() >= one.sizeHint().width() for one in buttons)


def first_row_is_whole(window) -> bool:  # noqa: F811
    view = window.list
    return view.isVisible() and view.viewport().rect().contains(view.visualItemRect(window.items[0]))


@pytest.mark.parametrize("small", SCREENS, indirect=True, ids=IDS)
def test_the_window_fits_and_shows_a_result_whatever_is_said(small):
    """단축키 경고, 부품 안내, 복사 알림, 조건, 최근 검색어, 예시, 미리보기가 겹쳐도 창은 화면 안에 있고 첫 결과 한 줄은 온전하다."""
    window, area = small  # noqa: F811
    window.resize(1, 1)
    rest()
    window._place([0, area.height() - window.height(), window.width(), window.height()])
    inside(window, area)
    assert first_row_is_whole(window)
    window.notice.say("hotkey", "단축키를 쓸 수 없습니다. 창은 작업 표시줄의 아이콘으로 여세요.", "hotkey")
    window.ask.show_ask(start.Ask("media", "영상이 24개 있습니다. 장면으로도 찾으려면 130MB를 받아야 합니다."))
    inside(window, area)
    assert first_row_is_whole(window)
    show(window, [Found(rf"C:\d\회의 {i}.mp4", "doc", "chunk", 1.0, "회의") for i in range(5)], "작년 회의 영상")
    inside(window, area)
    assert first_row_is_whole(window)
    assert [part.shown().split("(")[0] for part in window.when.parts.values()] == ["작년", "영상"]
    window.uses.tell("파일을 복사했습니다: {}", "회의 0.txt")
    inside(window, area)
    assert window.uses.told.isVisible() and on_page(window, window.uses.told).bottom() <= area.bottom()
    window.uses.told.hide()
    window.hide()
    window.summon()
    inside(window, area)
    window.move_selection(1)
    inside(window, area)
    assert window.expanded and window.preview.isVisible()
    window.escape()
    inside(window, area)
    assert first_row_is_whole(window)
    window.recent.add("회의록을 정리한 문서와 계약서를 함께 찾기")
    window.box.clear()
    window._send()
    window.open_recent()
    inside(window, area)
    row = window.recents.rows[0]
    assert window.recents.area.viewport().rect().contains(QRect(row.mapTo(window.recents.area.viewport(), QPoint(0, 0)), row.size()))
    window.close_recent()
    window.examples = ["바다에서 찍은 사진", "지난달 문서", "회의에서 정한 일정"]
    window.index_info = {"nothing": True}
    window._place_status()
    inside(window, area)
    assert window.empty.isVisible() and window.empty.button.isVisible()


@pytest.mark.parametrize("small", [(533, 400, 1.0), (400, 276, 1.0), TIGHT], indirect=True, ids=IDS)
def test_what_was_folded_can_be_read(small):
    """접은 안내는 "안내 2개"를 누르면 목록의 자리에 나오고, 단추는 그 자리에서 눌린다. Esc나 새로 치기로 닫는다."""
    window, area = small  # noqa: F811
    pressed = []
    window.notice.pressed.connect(pressed.append)
    window.notice.say("hotkey", "단축키를 쓸 수 없습니다.", "hotkey")
    window.notice.say("save", "설정을 저장하지 못했습니다.")
    window.ask.show_ask(start.Ask("media", "영상이 24개 있습니다. 장면으로도 찾으려면 130MB를 받아야 합니다."))
    rest()
    if area.width() == 533:                                          # 자리가 있으면 접지 않는다
        assert window.folding.level == tight.ALL and window.notice.isVisible() and window.ask.isVisible() and not window.note_button.isVisible()
        return
    assert not window.notice.isVisible() and not window.ask.isVisible() and not window.count.isVisible()
    assert window.note_button.word == "안내 3개" and window.note_button.accessibleName() == "안내 3개 보기"
    window.note_button.click()
    inside(window, area)
    assert window.notice.isVisible() and window.ask.isVisible() and not window.list.isVisible()
    assert window.note_button.accessibleName() == "안내 3개 닫기"
    window.notice.rows["hotkey"][2].click()
    assert pressed == ["hotkey"]
    window.escape()
    assert window.isVisible() and window.list.isVisible() and not window.notice.isVisible()
    window.note_button.click()
    window.box.setText("계약")
    assert not window.folding.reading
    window.note_button.click()
    window.notice.unsay("hotkey")
    window.notice.unsay("save")
    window.ask.show_ask(start.Ask())
    rest()
    assert not window.folding.reading and not window.note_button.isVisible() and window.count.isVisible()


@pytest.mark.parametrize("small", [TIGHT], indirect=True, ids=IDS)
def test_everything_folded_is_in_the_menu(small, monkeypatch):
    """아래의 단추 줄, 파일 종류, 보기를 접으면 그 일이 모두 '메뉴'에 있다."""
    window, _area = small  # noqa: F811
    opened = []
    monkeypatch.setattr(window, "open_hit", lambda hit, at=None: opened.append(hit.path))
    window.folding.app_menu = tray = QMenu()
    tray.addAction("설정…")
    assert not any(one.isVisible() for one in (*window.foot_buttons, window.kind_filter, window.view_mode)) and window.more_button.isVisible()
    menu = window.folding.menu
    window.folding.fill()
    words_ = [action.text().split("\t")[0] for action in menu.actions() if action.text()]
    assert words_ == ["열기", "폴더에서 보기", "파일 종류", "설정…"]
    next(action for action in menu.actions() if action.text().startswith("열기")).trigger()
    assert opened == [window.hits[0].path]
    kinds = window.folding._inside[0].actions()
    assert [action.text() for action in kinds] == [window.kind_filter.itemText(i) for i in range(window.kind_filter.count())]
    kinds[1].trigger()
    rest()
    assert window.kind_filter.currentIndex() == 1 and window.more_button.word == f"메뉴 · {window.kind_filter.currentText()}"
    window.set_view("grid")                                          # 격자 한 칸도 들어가지 않는다: 목록으로 보인다
    rest()
    assert window.views.currentWidget() is window.list
    tray.deleteLater()


def test_a_larger_screen_brings_everything_back(window, monkeypatch):  # noqa: F811
    """큰 글자를 되돌리거나 큰 화면으로 옮기면 접은 것이 제자리로 온다."""
    area = [0, 0, 400, 300]
    monkeypatch.setattr(app, "screen_rects", lambda: [tuple(area)])
    window.notice.say("hotkey", "단축키를 쓸 수 없습니다.", "hotkey")
    show(window, [Found(r"C:\d\회의.txt", "doc", "chunk", 1.0, "회의")])
    monkeypatch.setattr(look, "_scale", 2.25)
    window.restyle()
    rest()
    assert window.folding.level == tight.LEAST
    window.box.setFocus()
    monkeypatch.setattr(look, "_scale", 1.0)
    area[2:] = 1920, 1040
    window.restyle()
    rest()
    layout = window.page.layout()
    at = [layout.indexOf(one) for one in (window.notice, window.status, window.jobs, window.ask, window.update_line, window.open_button.parentWidget())]
    assert window.folding.level == tight.ALL and at == sorted(at) and at[0] == 1 and -1 not in at
    assert window.notice.isVisible() and window.open_button.isVisible() and window.kind_filter.isVisible()
    assert not window.more_button.isVisible() and not window.note_button.isVisible()
    assert window.box.font().pixelSize() == look.QUERY


def test_conditions_can_be_read_in_the_smallest_window(window):  # noqa: F811
    """보통 화면의 가장 작은 창. 단축키를 먼저 빼고, 그래도 모자라면 날짜의 설명을 뺀다."""
    for text, said in (("작년 영상", ["작년", "영상"]), ("작년 회의 영상", ["작년", "영상"]), ("지난주에 만든 발표자료", ["지난주", "발표자료"])):
        window.box.setText(text)
        window._send()
        window.resize(1, 1)
        rest()
        parts = list(window.when.parts.values())
        assert [part.shown().split("(")[0] for part in parts] == said
        assert window.when.button.width() >= window.when.button.sizeHint().width()
        assert all(part.word in part.toolTip() for part in parts)                     # 뺀 설명은 여기에 있다
        window.resize(900, 460)
        rest()
        assert [part.shown() for part in parts] == [part.word for part in parts] and not window.when.button.tight
    window.when.switch()
    window.resize(1, 1)
    rest()
    assert window.when.label.text() in (window.when._words) and window.when.label.accessibleName() == window.when._words[0]


@pytest.mark.parametrize("small", [(400, 300, 1.5)], indirect=True)
def test_the_room_is_settled_once(small, monkeypatch):
    """목록의 높이를 줄이는 것이 다시 자리를 잡게 해 끝없이 되풀이되지 않는다."""
    window, _ = small  # noqa: F811
    made, real = [], window.make_room
    monkeypatch.setattr(window, "make_room", lambda: (made.append(1), real()))
    window.page.layout().invalidate()
    window.page.updateGeometry()
    rest(0.2)
    assert len(made) < 6


@pytest.mark.parametrize("small", [(400, 300, 1.5)], indirect=True)
def test_the_notice_is_seen_when_the_window_hangs_below_the_screen(small):
    window, area = small  # noqa: F811
    window._place([0, area.height() - 150, window.width(), window.height()])
    window.uses.tell("파일을 복사했습니다: {}", "회의 0.txt")
    rest()
    told = on_page(window, window.uses.told)
    assert told.bottom() <= area.bottom() and told.top() > window.geometry().top()


def test_an_ordinary_window_keeps_one_row_with_the_keys(window):  # noqa: F811
    rest()
    left, right = window.open_button, window.menu_button
    assert left.y() == right.y() and not any(button.tight for button in window.foot_buttons)
    foot = left.parentWidget()
    assert left.x() == look.PAD - 4 and right.geometry().right() == foot.width() - (look.PAD - 4) - 1
    window.resize(1, 1)
    rest()
    assert left.y() == right.y() and not left.tight            # 가장 작게 줄여도 보통 화면에서는 전과 같다


def test_enter_says_what_it_does(window, monkeypatch):  # noqa: F811
    """프로그램과 바로 가기는 Enter로 실행하지 않고 폴더에서 보인다. Ctrl+Enter와 같은 일이라 단추는 하나만 둔다."""
    monkeypatch.setattr(app.opener, "reveal", lambda path: shown.append(path))
    shown: list[str] = []
    names = ("계산기.exe", "게임.lnk", "메모.txt")
    show(window, [Found(rf"C:\d\{name}", "doc", "chunk", 1.0, "글") for name in names])
    for row, name in enumerate(names):
        window.list.setCurrentRow(row)
        program = not name.endswith(".txt")
        assert window.open_button.word == window.open_button.accessibleName() == ("폴더에서 보기" if program else "열기")
        assert window.reveal_button.isHidden() == program
        window.reveal_selected()                               # 단추가 없어도 Ctrl+Enter는 그대로 된다
        assert shown[-1].endswith(name)
    window.list.setCurrentRow(0)
    window.open_selected()
    assert shown[-1].endswith("계산기.exe")


@pytest.mark.parametrize("small", SCREENS, indirect=True, ids=IDS)
def test_the_line_below_the_box_is_not_cut(small):
    """조건을 빼는 단추는 글을 줄이더라도 모두 보이고, 나머지 단추의 글은 잘리지 않는다."""
    window, _area = small  # noqa: F811

    def whole(*buttons) -> None:
        rest()
        every = [*buttons, *([window.more_button] if window.folding.level == tight.LEAST else [window.kind_filter, window.view_mode])]
        places = [on_page(window, button) for button in every]
        assert all(button.isVisible() and window.geometry().contains(place) for button, place in zip(every, places))
        assert not any(a.intersects(b) for i, a in enumerate(places) for b in places[i + 1:])
        assert all(button.width() >= button.sizeHint().width() for button in every)

    window.box.setText("작년 사진")
    window._send()
    whole(window.when.button)
    for part in window.when.parts.values():
        assert part.isVisible() and part.width() >= look.px(part.SIGN) + 14 and window.when.rect().contains(part.geometry())
    window.set_capture(QImage(8, 8, QImage.Format.Format_RGB32))
    window.show_capture_results(window.request, [], captures.NO_FFMPEG, True)
    whole(window.parts_button)
    assert "영상·녹음 읽기" in window.parts_button.accessibleName()


# 쉼표로 나눠 찾은 것

ORDINARY = [(1920, 1040, 1.0), (1366, 720, 1.0), (1366, 720, 2.0)]
FIVE = ["바다", "강아지", "생일 케이크", "불꽃놀이", "눈사람"]


def divided(window, text: str, *hits) -> None:  # noqa: F811
    window.box.setText(text)
    window._send()
    answer(window, *hits)
    rest()


@pytest.mark.parametrize("small", [*SCREENS, *ORDINARY], indirect=True, ids=IDS)
def test_conditions_and_keywords_share_the_line_below_the_box(small):
    """날짜, 종류, 끄는 단추, 나누고 잇는 단추가 한 줄에 있어도 무엇을 알아들었는지 읽을 수 있고 겹치지 않는다. 잇는 단추가 들어가지 않는 화면에서는 메뉴에 있다."""
    window, area = small  # noqa: F811
    when = window.when
    two = [film(rf"C:\d\여행 {i}.mp4", words=FIVE[:2], places=((10,), (14,))) for i in range(4)]
    divided(window, "작년 바다, 강아지 사진", *two)
    window.resize(1, 1)
    rest()
    window._place([0, area.height() - window.height(), window.width(), window.height()])

    def whole() -> None:
        inside(window, area)
        assert first_row_is_whole(window)
        shown = [one for one in (*when.parts.values(), when.label, when.button, when.split, when.join) if one.isVisible()]
        places = [one.geometry() for one in shown]
        assert all(when.rect().contains(place) for place in places)
        assert not any(a.intersects(b) for i, a in enumerate(places) for b in places[i + 1:])
        window.folding.fill()
        in_menu = when.join_words()[0] in [action.text() for action in window.folding.menu.actions()]
        assert when.join.isVisible() or window.folding.level == tight.LEAST and in_menu

    whole()
    assert [part.shown().split("(")[0] for part in when.parts.values() if part.isVisible()] == ["작년", "사진"]
    assert window.folding.level == tight.ALL or area.width() < 800       # 보통 화면에서는 아무것도 접지 않는다
    when.switch()                                            # 날짜와 종류를 쓰지 않는다
    whole()
    when.switch()
    when.switch_join()                                       # 한 문장으로
    whole()
    when.switch_join()
    when.drop("date")
    whole()
    assert [(part.shown().split("(")[0], part.dropped) for part in when.parts.values() if part.isVisible()] == [("작년", True), ("사진", False)]


@pytest.mark.parametrize("small", [(1366, 720, 1.0), (533, 400, 1.75), (533, 400, 2.0), (400, 300, 1.25)], indirect=True, ids=IDS)
def test_the_buttons_of_long_conditions_are_whole_in_the_narrowest_window(small):
    """창을 가장 좁게 줄여도 끄는 단추와 잇는 단추는 잘리지 않는다: 조건의 말을 줄이고, 그래도 모자라면 창이 그만큼 넓고, 화면이 좁으면 메뉴로 보낸다."""
    window, area = small  # noqa: F811
    when, levels, real = window.when, [], window.folding._go
    window.folding._go = lambda level: (levels.append(level), real(level))
    two = film(words=FIVE[:2], places=((10,), (14,)))
    divided(window, "지난달 바다, 강아지 발표자료", two)
    window.resize(1, 1)
    window._place([0, area.height() - window.height(), window.width(), window.height()])
    inside(window, area)
    assert when.join.isVisible() or window.folding.level == tight.LEAST
    assert all(part.isVisible() and part.width() >= part.minimumSizeHint().width() for part in when.parts.values())
    assert len(levels) <= 1                                  # 접었다 폈다를 되풀이하지 않는다
    when.switch()
    when.switch_join()
    rest()
    assert len(levels) <= 1                                  # 누른 단추가 옮겨 가지 않는다
    divided(window, "바다", two)
    inside(window, area)                                     # 접은 것을 다시 펴도 그렇다
    assert first_row_is_whole(window)


@pytest.mark.parametrize("small", [*SCREENS, *ORDINARY], indirect=True, ids=IDS)
def test_five_keywords_can_be_looked_at_on_a_small_screen(small):
    """키워드마다의 줄이 다섯이어도 미리보기를 편 창은 화면 안에 있고, ↑↓로 고른 줄이 보인다. 닫으면 첫 결과가 온전하다."""
    window, area = small  # noqa: F811
    divided(window, ", ".join(FIVE), film(words=FIVE, places=tuple((10 + 3 * i, 60 + 3 * i) for i in range(5))))
    inside(window, area)
    assert first_row_is_whole(window)
    window.move_selection(1)
    window.preview.settle.stop()                             # 진짜로 읽지 않고, 읽은 것처럼 보인다
    found, media = window.hits[0], window.preview.media
    window.preview.stack.setCurrentWidget(media)
    media.screen.show()
    media._show_moments(found.moments, 120, found.parts, found.spots)
    inside(window, area)
    assert window.expanded and window.width() <= area.width() and media.screen.height() >= 120
    view = window.preview_area.viewport()
    for row in range(len(FIVE)):
        press(media.each, Qt.Key.Key_Down)
        rest(0.01)
        line = QRect(media.each.mapTo(view, QPoint(0, row * media.each._pitch())), QPoint(0, 0))
        line.setSize(media.each.size())
        line.setHeight(media.each._pitch())
        assert media.each.row == row and view.rect().top() <= line.top() and line.bottom() <= view.rect().bottom()
    window.escape()
    inside(window, area)
    assert first_row_is_whole(window)
    if area.width() >= 800:
        assert window.folding.level == tight.ALL             # 자리가 있는 화면에서는 아무것도 접지 않는다


@pytest.mark.parametrize("small", [TIGHT], indirect=True, ids=IDS)
def test_keywords_are_joined_from_the_menu(small):
    """아래의 단추 줄까지 접은 화면에서는 나누고 잇는 것을 '메뉴'에서도 한다. 그 단추가 들어가지 않을 수 있다(글꼴에 따라 다르다)."""
    window, _area = small  # noqa: F811
    divided(window, "작년 바다, 강아지 사진")
    for word, other in (("한 문장으로 찾기", "따로 찾기"), ("따로 찾기", "한 문장으로 찾기")):
        window.folding.fill()
        next(action for action in window.folding.menu.actions() if action.text() == word).trigger()
        assert window.when.join_words()[0] == other and bool(window.when.find.sentence) == (other == "따로 찾기")
    divided(window, "바다")
    window.folding.fill()
    assert not any(action.text() in ("한 문장으로 찾기", "따로 찾기") for action in window.folding.menu.actions())
