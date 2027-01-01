"""지금 입력한 말로 찾은 파일만 열리는지: 입력, 이름과 내용의 답, 다시 찾기, 열기가 어떤 차례로 와도."""

import os
import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QShortcut
from PySide6.QtTest import QTest

from noseout import app
from noseout.results import INDEX, MORE
from test_preview import answer, choose, found_name, show, texts, window  # noqa: F401
from test_ui import qt, wait_for  # noqa: F401

WAYS = {
    "enter": lambda w: QTest.keyClick(w.box, Qt.Key.Key_Return),
    "enter in the list": lambda w: QTest.keyClick(w.list, Qt.Key.Key_Return),
    "double click": lambda w: w.list.itemActivated.emit(w.list.currentItem()),
    "tile": lambda w: w.grid.itemActivated.emit(w.grid.currentItem()),
    "button": lambda w: w.open_button.click(),
    "preview": lambda w: w.preview.open_requested.emit(),
    "show in folder": lambda w: w.reveal_button.click(),
    "ctrl+enter": lambda w: next(s for s in w.findChildren(QShortcut) if s.key().toString() == "Ctrl+Return").activated.emit(),
    "analyze": lambda w: w._analyze_clicked(),
}


@pytest.fixture
def used(window, monkeypatch):  # noqa: F811
    """무엇으로든 쓰인 파일의 이름. 입력이 멎기를 기다리는 시계는 저절로 울리지 않는다."""
    used = []

    def note(path, *_):
        used.append(os.path.basename(path))

    monkeypatch.setattr(app.opener, "open_result", note)
    monkeypatch.setattr(app.opener, "reveal", note)
    window.analyzable = lambda hit: True
    window.analyze.connect(note)
    window.debounce.setInterval(10**6)
    return used


@pytest.mark.parametrize("sent", [False, True], ids=["typed", "sent"])
@pytest.mark.parametrize("way", WAYS)
def test_the_previous_file_does_not_open_after_new_words(window, used, way, sent):  # noqa: F811
    """QA에서 나온 것: 분석이 끝나 같은 말을 다시 찾는 사이(이름의 답만 왔다) 다른 말을 입력하면 고른 이전 파일이 열렸다."""
    show(window, texts(15))
    answer(window, "이름", [])
    choose(window, os.path.join("d", "1.txt"))
    window.engine_is_ready("검색할 수 있는 파일 15개")
    answer(window, "이름", [])
    WAYS[way](window)
    assert used == ["1.txt"]                  # 같은 말로 다시 찾는 동안에는 들고 있는 결과가 열린다
    used.clear()
    window.box.setText("사자")
    if sent:
        window._send()
    WAYS[way](window)
    assert not used and window.text == "사자" and not window.debounce.isActive()       # 보내지 않은 검색이면 바로 보낸다
    window.show_name_results(window.request, "사자", [found_name(os.path.join("d", "사자.zip"))])
    assert wait_for(lambda: len(window.hits) == 1, 2)
    WAYS[way](window)
    assert used == ["사자.zip"]


def test_a_file_picked_from_the_previous_list_does_not_hide_the_new_names(window, used):  # noqa: F811
    """새 말의 답을 기다리는 동안 이전 목록에서 고른 것은, 새 목록에 없으면 놓는다. 들고 있으면 새로 온 이름이 보이지 않는다."""
    show(window, texts(3))
    window.box.setText("사자")
    window._send()
    QTest.keyClick(window.box, Qt.Key.Key_Down)
    assert window.preview.hit.path == os.path.join("d", "0.txt")
    window.show_name_results(window.request, "사자", [found_name(os.path.join("d", "사자.zip"))])
    assert wait_for(lambda: len(window.hits) == 1, 2)
    assert window.content_state == "waiting" and window.preview.hit is None and window.picked is None
    QTest.keyClick(window.box, Qt.Key.Key_Return)
    assert used == ["사자.zip"]


def test_more_names_follow_the_same_rule(window, used):  # noqa: F811
    """'더 보기' 줄도 이전 말의 것이면 펼치지 않는다. 다른 말을 보냈다가 되돌아와 누르면 그때 비운 이름을 다시 받아 펼친다."""
    names = [found_name(os.path.join("d", f"얼룩말 {i:02}.zip")) for i in range(12)]
    show(window, texts(3))
    answer(window, "이름", names)
    window.list.setCurrentItem(next(item for item in window.nav if item.data(INDEX) == MORE))
    window.box.setText("사자")
    QTest.keyClick(window.box, Qt.Key.Key_Return)
    assert window.text == "사자" and not window.names_expanded
    window.box.setText("얼룩말")
    QTest.keyClick(window.box, Qt.Key.Key_Return)
    answer(window, "이름", names)
    answer(window, "내용", texts(3))
    assert len(window.hits) == 15 and not used


class Steps:
    """검색 창에 일어날 수 있는 일. 답은 보낸 차례대로, 아무 때나 온다. 서비스는 하던 것을 마치면 마지막 요청으로 건너뛰므로 기다리는 답은
    많아야 둘이다. 파일 이름에는 찾은 말과, 몇 번째 범위에서 찾았는지가 적혀 있다."""

    def __init__(self, window):  # noqa: F811
        self.window, self.scope, self.names, self.contents = window, 0, [], []
        for asked, waiting in ((window.name_query, self.names), (window.query, self.contents)):
            asked.connect(lambda request, text, waiting=waiting: waiting.__setitem__(slice(1, None), [(request, text, self.scope)]))

    def start(self) -> None:
        """"얼룩말"로 찾은 목록이 보인다."""
        self.window.close_preview()
        self.window.box.setText("얼룩말")
        self.names.clear()
        self.contents.clear()
        self.scope_changes()
        self.names_come()
        self.content_comes()

    def type(self) -> None:
        self.window.box.setText("사자" if self.window.box.text() == "얼룩말" else "얼룩말")

    def typing_stops(self) -> None:
        if self.window.debounce.isActive():
            self.window._send()

    def names_come(self) -> None:
        if self.names:
            request, text, scope = self.names.pop(0)
            self.window.show_name_results(request, text, [found_name(os.path.join("d", f"{text} {what} {scope}.txt")) for what in ("이름", "둘 다")])

    def content_comes(self) -> None:
        if self.contents:
            request, text, scope = self.contents.pop(0)
            hits = texts(3)
            for hit, what in zip(hits, ("내용", "둘 다", "내용 둘째")):
                hit.path = os.path.join("d", f"{text} {what} {scope}.txt")
            self.window.show_results(request, text, hits)

    def wait_is_over(self) -> None:
        """새 답을 기다리며 이전 목록을 두는 시간(app.HOLD_MS)이 지났다."""
        if self.window._hold.isActive():
            self.window._hold.stop()
            self.window._show_waiting()

    def analysis_ends(self) -> None:
        """분석이 끝나거나 엔진이 돌아오면 같은 말을 다시 보낸다."""
        self.window.engine_is_ready("준비됨")

    def names_refresh(self) -> None:
        self.window.refresh_names()

    def scope_changes(self) -> None:
        """종류나 폴더를 바꿨다."""
        self.scope += 1
        self.window.invalidate_results()
        self.window._send()

    def engine_fails(self) -> None:
        if self.contents:
            self.window.show_error(self.contents.pop(0)[0], "검색 엔진과 연결이 끊겼습니다.")

    def pick(self) -> None:
        QTest.keyClick(self.window.box, Qt.Key.Key_Down)

    def open(self) -> None:
        QTest.keyClick(self.window.box, Qt.Key.Key_Return)

    def state(self) -> str:
        """앞으로 일어날 일이 같으면 같은 글. 두 말은 서로 바꿔도 같고, 범위는 지금 것인지만 본다."""
        w = self.window
        state = repr((w.box.text(), w.text, w._asked, w.debounce.isActive(), w._hold.isActive(), w.content_state, w._names_due, w._drawn,
                      w.names_expanded,
                      [hit.path for hit in w.hits], w._found_for, w._current_row(), w.touched, w.picked,
                      w.expanded and w.preview.hit and w.preview.hit.path, [hit.path for hit in w.name_hits + w.content_hits],
                      *([(request == w.request, text, scope) for request, text, scope in waiting] for waiting in (self.names, self.contents))))
        state = re.sub(r"\b\d{3,}\b", lambda found: "지금" if int(found[0]) == self.scope else "지난", state)
        return state if w.box.text() == "얼룩말" else re.sub("얼룩말|사자", lambda found: "사자" if found[0] == "얼룩말" else "얼룩말", state)


def test_whatever_the_order_only_files_found_for_the_words_on_screen_open(window, used):  # noqa: F811
    """일어날 수 있는 일을 다섯 번까지 가능한 모든 차례로 섞는다. 이미 본 상태에서는 더 가지 않는다."""
    window._hold.setInterval(10**6)       # 이 시계도 저절로 울리지 않는다
    steps = Steps(window)
    steps.scope = 100        # 줄 번호와 헷갈리지 않는 수
    happenings = ["type", "typing_stops", "names_come", "content_comes", "analysis_ends", "names_refresh", "scope_changes", "engine_fails",
                  "wait_is_over", "pick", "open"]
    seen, paths, kept = set(), [[]], 0

    def do(name: str) -> None:
        nonlocal kept
        used.clear()
        shown = window.preview.hit.path if window.expanded and window.preview.hit else None
        # 지금 찾는 말의 목록에서 고른 것인가
        picked = window.picked if window._found_for.get(window._current_row()) == (None, window.text) else None
        getattr(steps, name)()
        assert not used or name == "open" and len(used) == 1, path
        for file in used:
            assert file.startswith(window.box.text()) and file.endswith(f" {steps.scope}.txt"), (path, name, file)
            assert shown is None or os.path.basename(shown) == file, (path, name, file, shown)      # 미리보기에 보이는 것이 열린다
        if picked and name in ("names_come", "content_comes", "analysis_ends", "names_refresh", "engine_fails", "wait_is_over", "open") \
                and picked.endswith(f" {steps.scope}.txt") and os.path.basename(picked).startswith(window.text) \
                and (window.content_state != "error" or window.content_hits or " 내용" not in picked):
            # 같은 말로 다시 찾는 동안에는 어느 답이 먼저 와도 고른 줄과 미리보기가 남는다. 내용 검색이 실패했고 가진 결과도 없을 때
            # (다른 말을 보냈다가 되돌아왔다) 내용으로만 찾은 파일은 남을 곳이 없다
            assert window.picked == picked and os.path.normcase(window.preview.hit.path) == picked, (path, name)
            kept += 1

    while paths:
        path = paths.pop(0)
        steps.start()
        for name in path:
            do(name)
        if (state := steps.state()) in seen:
            continue
        seen.add(state)
        if len(path) < 5:
            paths += [[*path, name] for name in happenings]
        # 여기서 입력을 멈추고 답을 모두 받으면 지금 말로 찾은 파일이 반드시 열린다
        for name in ("typing_stops", *["names_come", "content_comes"] * 2, "open"):
            do(name)
        assert used, path
    assert len(seen) > 300 and kept > 300
