"""고른 줄은 답이 이어서 와도 목록에도 화면에도 그 자리에 있다. 글자로 먼저 찾은 답(show_early) 뒤에 뜻까지 찾은 답이 오고, 분석이 끝나면 저절로
다시 찾는다. Enter는 그동안 보고 있던 파일을 연다."""

import os

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from noseout import app, stats
from noseout.results import INDEX, MORE
from noseout.searcher import Moment
from noseout.store import IndexStore
from test_engine_rest import LATER, clock, home, lab  # noqa: F401
from test_preview import Found, answer, choose, found_name, texts, window  # noqa: F401
from test_ui import qt, wait_for  # noqa: F401

QUERY = "얼룩말"


@pytest.fixture
def opened(monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda path, *_: opened.append(path))
    return opened


def ask(window, hits: list, names: list = (), text: str = QUERY) -> None:  # noqa: F811
    """꺼 둔 엔진을 켜는 동안 글자로 먼저 찾은 답까지 왔다."""
    window.box.setText(text)
    window._send()
    window.show_name_results(window.request, text, list(names))
    window.show_early(window.request, text, hits)


def view_of(window):  # noqa: F811
    return window.views.currentWidget()


def top(window) -> int:  # noqa: F811
    view = view_of(window)
    return view.visualItemRect(view.currentItem()).top()


def see(window, path: str) -> int:  # noqa: F811
    """고르고, 목록 가운데쯤에 오게 굴린다. 그 줄의 화면에서의 높이."""
    choose(window, path)
    view = view_of(window)
    view.scrollToItem(view.currentItem(), view.ScrollHint.PositionAtCenter)
    wait_for(lambda: False, 0.05)
    return top(window)


def others(count: int, **more) -> list[Found]:
    hits = [Found(os.path.join("뜻", f"{i}.txt"), "doc", "chunk", 1.0, f"뜻 {i}") for i in range(count)]
    for hit in hits:
        for key, value in more.items():
            setattr(hit, key, value)
    return hits


@pytest.mark.parametrize("view", ["list", "grid"])
@pytest.mark.parametrize("picked, full", [(12, 30), (0, 30), (37, 30), (12, 14), (12, 3), (12, 0), (3, 1)])
def test_a_row_the_full_answer_leaves_out_stays_where_it_was(window, opened, view, picked, full):  # noqa: F811
    window.set_view(view)
    hits = texts(38)
    ask(window, hits)
    at = see(window, hits[picked].path)
    window.show_results(window.request, QUERY, others(full))
    for _ in range(2):                                            # 그 자리에서 배치가 다시 계산돼도
        assert window.current_hit() is hits[picked] and window.preview.hit is hits[picked] and window.touched
        assert top(window) == at and len(window.hits) == full + 1 and window.hits.index(hits[picked]) == min(picked, full)
        view_of(window).doItemsLayout()
    assert [hit.path for hit in window.hits if hit is not hits[picked]] == [hit.path for hit in others(full)]
    QTest.keyClick(window.box, Qt.Key.Key_Return)
    assert opened == [hits[picked].path]


@pytest.mark.parametrize("rank", [0, 11, 13, 29])
def test_a_row_ranked_elsewhere_by_the_full_answer_stays_where_it_was(window, rank):  # noqa: F811
    hits = texts(38)
    ask(window, hits)
    at = see(window, hits[12].path)
    full = others(30)
    full.insert(rank, Found(hits[12].path, "doc", "chunk", 2.0, "뜻까지 찾은 것"))
    window.show_results(window.request, QUERY, full)
    assert window.current_hit() is full[rank] and top(window) == at and window.hits.index(full[rank]) == 12      # 새로 찾은 자리와 문장으로


def test_rows_of_another_height_above_do_not_move_it(window):  # noqa: F811
    """받아쓴 문장이 있는 줄은 높다. 맨 위의 몇 줄에서 골랐으면 위로 더 굴릴 곳이 없다."""
    tall = [Found(os.path.join("말", f"{i}.mp4"), "video", "speech", 5.0, "말한 문장", moments=[Moment(5.0, 7.0, "speech", "말한 문장")])
            for i in range(2)]
    hits = texts(20)
    for early, late in ((hits, tall + others(18)), (tall + hits, others(22))):
        ask(window, early)
        at = see(window, hits[2].path)
        window.show_results(window.request, QUERY, late)
        assert window.current_hit() is hits[2] and top(window) == at
        heights = {window.list.visualItemRect(item).height() for item in window.items}
        assert len(heights) == (2 if late[0] in tall else 1)
        ask(window, [], text="다른 말")


def test_names_that_come_late_do_not_push_it(window):  # noqa: F811
    hits = texts(20)
    ask(window, hits)
    at = see(window, hits[1].path)
    window.show_name_results(window.request, QUERY, [found_name(os.path.join("d", f"얼룩말 {i}.zip")) for i in range(4)])
    assert window.current_hit() is hits[1] and top(window) == at


def test_it_stays_in_its_own_group_when_dates_are_understood(window):  # noqa: F811
    """날짜와 종류가 맞는 것(listed)과 아닌 것은 묶음이 다르다. 차례는 제 묶음 안에서 센다."""
    text = "지난달 얼룩말 문서"
    for listed in (True, False):
        early = others(4, listed=True) + texts(6)
        if listed:
            early[:4], early[4:] = texts(4), others(6)
            for hit in early[:4]:
                hit.listed = True
        mine = early[1] if listed else early[6]
        window.box.clear()
        window._send()
        ask(window, early, text=text)
        at = see(window, mine.path)
        late = [Found(os.path.join("새로", f"{i}.txt"), "doc", "chunk", 1.0, "뜻") for i in range(12)]
        for hit in late[:5]:
            hit.listed = True
        window.show_results(window.request, text, late)
        group = [hit for hit in window.hits if getattr(hit, "listed", False) == listed]
        assert window.current_hit() is mine and group.index(mine) == (1 if listed else 2) and top(window) == at


def test_the_row_for_more_names_stays_too(window):  # noqa: F811
    names = [found_name(os.path.join("d", f"얼룩말 {i:02}.zip")) for i in range(12)]
    ask(window, texts(20), names)
    window.list.setCurrentItem(next(item for item in window.nav if item.data(INDEX) == MORE))
    window.pick()
    at = top(window)
    window.show_results(window.request, QUERY, others(1))
    assert window.list.currentItem().data(INDEX) == MORE and top(window) == at


def test_a_picture_picked_while_a_capture_is_searched_stays(window):  # noqa: F811
    """캡처 찾기도 답이 여러 번 온다: 다 찾은 답에서 밀려난 것을 고르고 있을 수 있다."""
    hits = texts(10)
    for hit in hits:
        hit.sure = True
    window.set_capture("캡처")
    window.show_capture_results(window.request, hits, "영상에서 시각을 찾는 중", False)
    at = see(window, hits[6].path)
    for done in (False, True):
        late = others(8, sure=True)
        window.show_capture_results(window.request, late, "", done)
        assert window.current_hit() is hits[6] and window.preview.hit is hits[6] and top(window) == at


@pytest.mark.parametrize("still", [True, False])
@pytest.mark.parametrize("first", ["full", "early"])
def test_searching_again_lets_go_only_of_what_left_the_index(window, opened, first, still):  # noqa: F811
    """다른 파일의 분석이 끝나 저절로 다시 찾았다. 순위에서 밀려난 것은 남고, 지워진 것은 놓는다."""
    window.indexed = lambda hit: still
    hits = texts(30)
    ask(window, hits)
    window.show_results(window.request, QUERY, hits)
    at = see(window, hits[29].path)
    window.engine_is_ready("검색할 수 있는 파일 31개")
    answer(window, "이름", [])
    (window.show_early if first == "early" else window.show_results)(window.request, QUERY, others(30))
    if still:
        assert window.current_hit() is hits[29] and window.preview.hit is hits[29] and top(window) == at
        QTest.keyClick(window.box, Qt.Key.Key_Return)
        assert opened == [hits[29].path]
    else:
        window.show_results(window.request, QUERY, others(30))
        assert window.picked is None and window.preview.hit is None and hits[29] not in window.hits


def test_another_search_or_scope_does_not_keep_it(window):  # noqa: F811
    window.indexed = lambda hit: True
    hits = texts(10)
    ask(window, hits)
    see(window, hits[5].path)
    window.invalidate_results()
    assert not window.hits
    ask(window, others(3))
    assert window.picked is None and len(window.hits) == 3
    see(window, others(3)[2].path)
    ask(window, hits, text="사자")
    assert window.picked is None and window.hits == hits


def test_the_empty_room_goes_away(window):  # noqa: F811
    """자리를 지키려고 둔 빈 곳은 맨 위로 가거나 새로 찾으면 없어진다."""
    hits = texts(20)
    ask(window, hits)
    at = see(window, hits[12].path)
    window.show_results(window.request, QUERY, others(2))
    bar = window.list.verticalScrollBar()
    assert top(window) == at and (bar.minimum(), bar.maximum()) != (0, 0)
    for _ in range(3):
        QTest.keyClick(window.box, Qt.Key.Key_Up)
    assert (bar.minimum(), bar.maximum()) == (0, 0) and window.current_hit() is window.hits[0]
    ask(window, others(2), text="사자")
    assert (bar.minimum(), bar.maximum()) == (0, 0)


def test_what_the_index_holds(tmp_path):
    db = tmp_path / "index.sqlite"
    assert not stats.holds(db, "a")
    with IndexStore(db) as store:
        for path, state in (("a", "done"), ("b", "failed"), ("c", "pending")):
            store.db.execute("INSERT INTO files(path, kind, size, mtime, inode, device, state) VALUES (?, 'doc', 1, 1, 1, 1, ?)", (path, state))
        store.commit()
    assert [stats.holds(db, path) for path in "abcd"] == [True, False, True, False]


def test_the_app_knows_what_is_still_in_the_index(home):  # noqa: F811
    it = home()
    it.ask("harbour")
    assert wait_for(lambda: it.window.content_state == "done" and it.window.content_hits)
    hit = it.window.content_hits[0]
    assert it.window.indexed(hit)
    hit.path += "x"
    assert not it.window.indexed(hit)
