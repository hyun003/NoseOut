"""'더 보기' 줄: 고른 사이에 내용의 답이 와도 그 줄에 남고, Enter로 엉뚱한 파일이 열리지 않는다."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from noseout import app
from noseout.results import INDEX, MORE, MORE_LISTED
from test_names_app import name_hit
from test_ui import FakeHit, qt  # noqa: F401
from test_when_line import content_hit as found, listed_hit, type_in, window  # noqa: F401


@pytest.fixture
def opened(monkeypatch):
    out = []
    for name in ("open_folder", "reveal", "open_file", "open_at"):
        monkeypatch.setattr(app.opener, name, lambda *a, **k: out.append(a), raising=False)
    return out


def choose_more(window, which: int) -> None:  # noqa: F811
    window.list.setCurrentItem(next(item for item in window.nav if item.data(INDEX) == which))
    window.pick()


def on_more(window) -> int | None:  # noqa: F811
    return window.list.currentItem().data(INDEX) if window.list.currentItem() is not None else None


@pytest.mark.parametrize("content", [0, 1, 4])
def test_it_stays_when_the_content_comes_while_dates_are_folded(window, opened, content):  # noqa: F811
    text = "작년 계약서"
    type_in(window, text)
    window.show_name_results(window.request, text, [listed_hit(rf"C:\d\계약서 {i}.txt", "2026-03-05") for i in range(9)])
    choose_more(window, MORE_LISTED)
    window.show_results(window.request, text, [found(f"{i}.txt", False) for i in range(content)])
    assert on_more(window) == MORE_LISTED and window.touched
    window.open_selected()
    assert not opened and window.listed_expanded and len(window.hits) == 9 + content


def test_it_stays_when_no_content_comes_for_the_names(window, opened):  # noqa: F811
    """글자로 먼저 찾은 내용 때문에 접힌 이름이, 뜻까지 찾은 답이 비어도 펼쳐지지 않는다."""
    text = "계약서"
    type_in(window, text)
    window.show_name_results(window.request, text, [name_hit(rf"C:\d\계약서 {i}.txt") for i in range(9)])
    window.show_early(window.request, text, [FakeHit(r"C:\d\x.txt", "doc", "chunk", 1.0, "글")])
    choose_more(window, MORE)
    window.show_results(window.request, text, [])
    assert on_more(window) == MORE
    window.open_selected()
    assert not opened and window.names_expanded and len(window.hits) == 9


def test_nothing_is_chosen_when_it_is_gone(window, opened):  # noqa: F811
    """접혀 있던 이름이 모두 내용에서도 나와 더 볼 것이 없다: 첫 파일로 옮겨 가지 않는다."""
    text = "계약서"
    type_in(window, text)
    names = [name_hit(rf"C:\d\계약서 {i}.txt") for i in range(app.NAME_PREVIEW + 2)]
    window.show_name_results(window.request, text, names)
    window.show_early(window.request, text, [FakeHit(r"C:\d\x.txt", "doc", "chunk", 1.0, "글")])
    choose_more(window, MORE)
    window.show_results(window.request, text, [FakeHit(hit.path, "doc", "chunk", 1.0, "글") for hit in names[-3:]])
    for _ in range(2):
        assert not any(item.data(INDEX) == MORE for item in window.nav) and on_more(window) is None
        window.open_selected()
        window.reveal_selected()
        assert not opened
        window._render()                              # 저절로 다시 그려도 그대로다
    QTest.keyClick(window.box, Qt.Key.Key_Down)
    assert window._current_row() == 0 and window.picked


def test_a_new_search_chooses_the_first_again(window, opened):  # noqa: F811
    window._let_go = True
    type_in(window, "회의록")
    window.show_name_results(window.request, "회의록", [name_hit(r"C:\d\회의록.exe")])
    window.open_selected()
    assert len(opened) == 1


def test_it_can_be_pressed_when_the_content_comes_first(window, opened):  # noqa: F811
    text = "작년 계약서"
    type_in(window, text)
    window.show_results(window.request, text, [*(found(f"{i}.txt", True) for i in range(9)), found("x.txt", False)])
    choose_more(window, MORE_LISTED)
    sent = len(window.sent)
    window.open_selected()
    assert window.listed_expanded and len(window.hits) == 10 and len(window.sent) == sent and not opened
