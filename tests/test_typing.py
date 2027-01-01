"""한글을 입력하는 동안의 검색: 조합 중인 글자까지 찾고, 확정될 때 같은 검색을 되풀이하지 않는다 (엔진 없이, 화면 없는 Qt).

Windows 한글 입력기가 보내는 것처럼 QInputMethodEvent로 조합 중인 글자(preedit)와 확정된 글자(commit)를 넣는다."""

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QInputMethodEvent, QKeyEvent, QShortcut  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app as app_module  # noqa: E402
from test_ui import FakeHit, press, qt, wait_for  # noqa: E402, F401

CAT = [("", "ㄱ"), ("", "고"), ("", "공"), ("고", "야"), ("", "양"), ("양", "ㅇ"), ("", "이")]     # 확정된 글자, 조합 중인 글자


def compose(window, commit: str, preedit: str) -> None:
    event = QInputMethodEvent(preedit, [])
    event.setCommitString(commit)
    QApplication.sendEvent(window.box, event)


@pytest.fixture
def window(qt):  # noqa: F811
    window = app_module.SearchWindow()
    window.debounce.setInterval(15)
    window.engine_is_ready("준비됨")
    window.sent, window.named = [], []
    window.query.connect(lambda request, text: window.sent.append(text))
    window.name_query.connect(lambda request, text: window.named.append(text))
    yield window
    window.shutdown()


def settle(window) -> None:
    """입력이 멎어 검색이 나갈 때까지."""
    assert wait_for(lambda: not window.debounce.isActive(), 5)


def files(*names):
    return [FakeHit(rf"C:\d\{name}", "doc", "chunk", 1.0) for name in names]


def shown(window) -> list[str]:
    return [hit.path.rsplit("\\", 1)[1] for hit in window.hits]


def test_the_syllable_being_typed_is_searched(window):
    """천천히 칠 때: 화면에 보이는 말로 찾고, 홀로 남은 자모("고양ㅇ")로는 새로 찾지 않는다."""
    for commit, preedit in CAT:
        compose(window, commit, preedit)
        settle(window)
    assert window.box.text() == "고양" and window.box.visible_text() == "고양이"
    assert window.sent == window.named == ["고", "공", "고야", "고양", "고양이"]


def test_fast_typing_searches_once(window):
    window.debounce.setInterval(300)
    for commit, preedit in CAT:
        compose(window, commit, preedit)
    settle(window)
    assert window.sent == ["고양이"]


@pytest.mark.parametrize("after", ["enter", "down", "escape", "focus"])
def test_finishing_the_syllable_does_not_search_again(window, monkeypatch, after):
    """Enter, 화살표, Esc, 다른 곳 누르기: 입력기가 글자를 먼저 확정한다. 결과와 고른 줄이 그대로여야 한다."""
    opened = []
    monkeypatch.setattr(app_module.opener, "open_result", lambda path, *_: opened.append(path))
    for commit, preedit in CAT:
        compose(window, commit, preedit)
    settle(window)
    window.show_results(window.request, "고양이", files("하나.txt", "둘.txt"))
    press(window.box, Qt.Key.Key_Down)
    press(window.box, Qt.Key.Key_Down)
    compose(window, "이", "")
    if after == "enter":
        press(window.box, Qt.Key.Key_Return)
        assert opened == [r"C:\d\둘.txt"]
    elif after == "down":
        press(window.box, Qt.Key.Key_Up)
    elif after == "focus":
        window.list.setFocus()
    settle(window)
    assert window.box.text() == "고양이" and window.sent == ["고양이"]
    assert window.current_hit().path == (r"C:\d\하나.txt" if after == "down" else r"C:\d\둘.txt") and window.touched


def test_a_syllable_typed_in_the_middle(window):
    window.box.setText("서울 시청")
    window.box.setCursorPosition(2)
    for preedit in ("ㅇ", "여", "역"):
        compose(window, "", preedit)
        settle(window)
    assert window.sent == ["서울 시청", "서울여 시청", "서울역 시청"]
    compose(window, "역", "")
    settle(window)
    assert window.box.text() == "서울역 시청" and len(window.sent) == 3


@pytest.mark.parametrize("text, at, shown", [("😀AB", 3, "😀A역B"), ("😀AB", 2, "😀역AB"), ("👨‍👩‍👧 사진", 8, "👨‍👩‍👧역 사진"), ("A12B", 3, "A12역B")])
def test_a_syllable_typed_in_the_middle_after_an_emoji(window, text, at, shown):
    """Qt의 커서 자리는 UTF-16이라 그림 문자를 두 자리로 센다."""
    window.box.setText(text)
    window.box.setCursorPosition(at)
    compose(window, "", "역")
    assert window.box.visible_text() == window.box.query() == shown
    compose(window, "역", "")
    assert window.box.text() == shown


def test_erasing_while_composing(window):
    """조합 중에 지우면 입력기가 글자를 한 획씩 되돌린다."""
    for commit, preedit in [*CAT, ("", "ㅇ"), ("", "")]:
        compose(window, commit, preedit)
        settle(window)
    assert window.box.visible_text() == "고양" and window.sent[-2:] == ["고양이", "고양"]
    window.box.clear()
    settle(window)
    assert window.content_state == "idle" and not window.hits


@pytest.mark.parametrize("text, query", [
    ("고양ㅇ", "고양"), ("고양이 ㅅ", "고양이"), ("ㅅ 고양이", "고양이"), ("고양ㅇ 사진", "고양 사진"), (" 고양이 ", "고양이"),
    ("ㄱ", "ㄱ"), ("ㅋㅋㅋ", "ㅋㅋㅋ"), ("웃음ㅋㅋ", "웃음ㅋㅋ"), ("보기 ㄱ반", "보기 ㄱ반"), ("", ""), ("  ", ""), ("code: ㅇ", "code:"),
])
def test_what_is_searched(window, text, query):
    window.box.setText(text)
    assert window.box.query() == query


def test_other_input_methods_wait_for_the_word(window):
    """병음이나 가나를 고르는 동안에는 전처럼 찾지 않는다."""
    for preedit in ("m", "mao", "ねk"):
        compose(window, "", preedit)
        settle(window)
    assert window.sent == []
    compose(window, "猫", "")
    settle(window)
    assert window.sent == ["猫"]


def test_results_change_at_once(window):
    """새 결과를 기다리는 동안 목록이 비지 않는다. 내용 결과가 늦으면 먼저 온 이름 결과를 보인다."""
    window._hold.setInterval(5000)
    compose(window, "", "고")
    settle(window)
    window.show_results(window.request, "고", files("하나.txt"))
    compose(window, "", "공")
    settle(window)
    status = window.status.text()
    window.show_name_results(window.request, "공", [])
    assert shown(window) == ["하나.txt"] and window.status.text() == status
    window.show_results(window.request, "공", files("둘.txt"))
    assert shown(window) == ["둘.txt"]
    window._hold.setInterval(10)
    compose(window, "고", "야")
    settle(window)
    window.show_name_results(window.request, "고야", files("이름.txt"))
    assert wait_for(lambda: shown(window) == ["이름.txt"], 5) and "찾는 중" in window.status.text()
    compose(window, "", "양")
    settle(window)
    assert wait_for(lambda: not window.hits, 5) and window.status.text() == "찾는 중…"


def test_the_same_words_are_searched_again_when_something_else_changed(window):
    window.box.setText("고양이")
    settle(window)
    window.invalidate_results()                 # 종류나 범위가 바뀌었다
    window._send()
    assert window.sent == ["고양이"] * 2
    window.show_error(window.request, "엔진이 멈췄습니다")
    window.box.setText("고양이 ")
    settle(window)
    assert window.sent == ["고양이"] * 3


def test_composing_replaces_a_pasted_capture(window):
    captures = []
    window.capture_query.connect(lambda request, source: captures.append(source))
    picture = QImage(400, 300, QImage.Format.Format_RGB32)
    picture.fill(QColor("white"))
    window.box.picture.emit(picture)
    settle(window)
    compose(window, "", "ㄱ")
    assert window.capture is None
    compose(window, "", "고")
    settle(window)
    assert window.sent == ["고"] and len(captures) == 1
    # 조합하다가 캡처를 붙여 넣으면 글자는 지워지고 캡처만 남는다. 뒤늦은 입력기 신호로 다시 찾지 않는다
    window.box.picture.emit(picture)
    compose(window, "", "")
    settle(window)
    assert window.capture is not None and window.box.visible_text() == "" and len(captures) == 2 and window.sent == ["고"]


WAYS = {
    "enter": lambda w: press(w.box, Qt.Key.Key_Return),
    "enter in the list": lambda w: press(w.list, Qt.Key.Key_Return),
    "double click": lambda w: w.list.itemActivated.emit(w.list.currentItem()),
    "tile": lambda w: w.grid.itemActivated.emit(w.grid.currentItem()),
    "button": lambda w: w.open_button.click(),
    "preview": lambda w: w.preview.open_requested.emit(),
    "show in folder": lambda w: w.reveal_button.click(),
    "ctrl+enter": lambda w: next(s for s in w.findChildren(QShortcut) if s.key().toString() == "Ctrl+Return").activated.emit(),
    "analyze": lambda w: w._analyze_clicked(),
}


@pytest.fixture
def used(window, monkeypatch):
    """무엇으로든 쓰인 파일의 이름. 시간에 기대지 않게 기다리는 시계는 저절로 울리지 않는다."""
    used = []
    note = lambda path, *_: used.append(path.rsplit("\\", 1)[1])  # noqa: E731
    monkeypatch.setattr(app_module.opener, "open_result", note)
    monkeypatch.setattr(app_module.opener, "reveal", note)
    window.analyzable = lambda hit: True
    window.analyze.connect(note)
    window.debounce.setInterval(10**6)
    window._hold.setInterval(10**6)
    window.box.setText("새벽")
    window._send()
    window.show_results(window.request, "새벽", files("옛것.txt", "옛것2.txt"))
    window.sent.clear()
    return used


def wait_is_over(window) -> None:
    """이전 목록을 두는 시간(app.HOLD_MS)이 지났다."""
    window._hold.stop()
    window._show_waiting()


@pytest.mark.parametrize("way", WAYS)
def test_only_files_found_for_the_words_on_screen_are_used(window, used, way):
    """입력한 직후와 새 결과를 기다리는 동안: 이전 목록의 파일도, 왔지만 아직 보이지 않은 파일도 열리지 않는다."""
    use = WAYS[way]
    use(window)
    assert used == ["옛것.txt"]                      # 지금 글로 찾은 것이면 연다
    used.clear()
    window.box.setText("늘푸른")
    assert window.debounce.isActive() and shown(window) == ["옛것.txt", "옛것2.txt"]
    use(window)                                      # 아직 보내지 않은 검색: 바로 보낸다
    assert (window.sent, window.debounce.isActive(), used) == (["늘푸른"], False, [])
    use(window)
    window.show_name_results(window.request, "늘푸른", files("이름.txt"))
    assert window._hold.isActive() and shown(window) == ["옛것.txt", "옛것2.txt"]       # 깜빡이지 않게 둔 이전 목록
    use(window)
    assert window.sent == ["늘푸른"] and not used
    window.show_results(window.request, "늘푸른", files("새것.txt"))
    assert not used                                  # 결과가 왔다고 저절로 열리지 않는다
    use(window)
    assert used == ["이름.txt"] and window.sent == ["늘푸른"]


@pytest.mark.parametrize("way", WAYS)
def test_only_files_found_for_the_letters_on_screen_are_used_while_composing(window, used, way):
    """조합을 끝내지 않은 채 연다. 그동안 text()는 이전 말("새벽") 그대로라, 그것과 견주면 이전 말의 파일이 열린다."""
    use = WAYS[way]
    for preedit in ("비", "빛"):
        compose(window, "", preedit)
        use(window)
        query = f"새벽{preedit}"
        assert window.box.text() == "새벽" and window.sent[-1] == query and not window.debounce.isActive() and not used
        window.show_name_results(window.request, query, files(f"{query} 이름.txt"))
        use(window)                                  # 새 이름은 왔지만 아직 이전 목록이 보인다
        assert not used
        window.show_results(window.request, query, files(f"{query} 내용.txt"))
        use(window)
        assert used == [f"{query} 이름.txt"]
        used.clear()
    compose(window, "빛", "")                        # 글자가 확정되어도 같은 말이다
    use(window)
    assert used == ["새벽빛 이름.txt"] and window.sent == ["새벽비", "새벽빛"]


def test_late_results_for_the_previous_words_are_not_opened(window, used):
    """보낸 검색의 결과가 그다음 글자를 친 뒤에 왔다."""
    window.box.setText("늘")
    window._send()
    window.box.setText("늘푸")
    window.show_results(window.request, "늘", files("늘.txt"))
    press(window.box, Qt.Key.Key_Return)
    assert not used and window.sent == ["늘", "늘푸"]


def test_names_refreshed_while_typing_are_not_taken_for_the_new_words(window, used):
    """이름 목록이 저절로 갱신되는 순간에 입력이 겹친다: 갱신은 보낸 검색의 말로 묻고, 그 답으로 새 말의 파일을 열지 않는다."""
    window.named.clear()
    window.box.setText("늘푸른")
    window.refresh_names()
    assert window.named == ["새벽"]
    window.show_name_results(window.request, "새벽", files("새벽.txt"))
    press(window.box, Qt.Key.Key_Return)                                          # 여기서 "늘푸른"을 보낸다
    window.show_name_results(window.request, "새벽", files("새벽.txt"))           # 같은 번호로 온 다른 말의 답도 받지 않는다
    wait_is_over(window)
    press(window.box, Qt.Key.Key_Return)
    assert not used and not window.hits
    window.show_name_results(window.request, "늘푸른", files("늘푸른.txt"))
    press(window.box, Qt.Key.Key_Return)
    assert used == ["늘푸른.txt"]


def test_what_opens_is_what_the_preview_shows(window, used):
    """기다리는 동안 이전 목록에서 고른 파일이 새 목록에 없으면 미리보기에서도 내려간다. 남겨 두면 그 옆의 열기가 새 첫 줄을 연다."""
    window.box.setText("늘푸른")
    window._send()
    press(window.box, Qt.Key.Key_Down)
    assert window.preview.hit.path.endswith("옛것.txt")
    wait_is_over(window)
    window.show_name_results(window.request, "늘푸른", files("늘푸른.txt"))
    assert window.preview.hit is None and window.picked is None and window.content_state == "waiting"
    press(window.box, Qt.Key.Key_Return)
    assert used == ["늘푸른.txt"]


def test_the_picked_file_stays_when_the_engine_returns(window, used):
    """미리보기를 보는 동안 엔진이 다시 준비돼 같은 말을 다시 찾는다: 새 답이 올 때까지 목록과 고른 줄을 그대로 둔다."""
    press(window.box, Qt.Key.Key_Down)
    press(window.box, Qt.Key.Key_Down)
    window.engine_is_ready("준비됨")
    wait_is_over(window)
    window.show_name_results(window.request, "새벽", files("이름.txt"))
    assert window.sent == ["새벽"] and shown(window) == ["이름.txt", "옛것.txt", "옛것2.txt"]
    assert window.preview.hit.path.endswith("옛것2.txt") and window.current_hit().path.endswith("옛것2.txt")
    window.show_results(window.request, "새벽", files("옛것2.txt", "새것.txt"))
    press(window.box, Qt.Key.Key_Return)
    assert used == ["옛것2.txt"] and window.preview.hit.path.endswith("옛것2.txt")


def test_more_names_after_going_back(window, used):
    """다른 말을 보냈다가 되돌아와 '더 보기'를 누른다: 그때 비운 이름 결과를 다시 받아 모두 펼친다."""
    many = files(*(f"{i}.txt" for i in range(20)))
    window.show_name_results(window.request, "새벽", many)
    window.list.setCurrentItem(next(item for item in window.nav if item.data(app_module.INDEX) == app_module.MORE))
    window.box.setText("새벽빛")
    window._send()
    window.box.setText("새벽")
    press(window.box, Qt.Key.Key_Return)
    window.show_name_results(window.request, "새벽", many)
    window.show_results(window.request, "새벽", files("내용.txt"))
    assert window.sent == ["새벽빛", "새벽"] and len(window.hits) == 21 and not used


def test_going_back_to_the_words_on_screen_opens_at_once(window, used):
    window.box.setText("새벽빛")
    window._send()
    window.box.setText("새벽")
    press(window.box, Qt.Key.Key_Return)
    assert used == ["옛것.txt"] and window.sent == ["새벽빛"]


def test_arrows_still_move_while_waiting(window, used):
    window.box.setText("새벽빛")
    window._send()
    press(window.box, Qt.Key.Key_Down)
    press(window.box, Qt.Key.Key_Down)
    assert window.current_hit().path.endswith("옛것2.txt")
    press(window.box, Qt.Key.Key_Return)
    assert not used
    window.show_results(window.request, "새벽빛", files("새것.txt", "옛것2.txt"))      # 고른 파일이 새 결과에도 있다
    press(window.box, Qt.Key.Key_Return)
    assert used == ["옛것2.txt"]


def test_more_names_are_not_expanded_from_the_previous_list(window, used):
    window.show_name_results(window.request, "새벽", files(*(f"{i}.txt" for i in range(20))))
    window.list.setCurrentItem(next(item for item in window.nav if item.data(app_module.INDEX) == app_module.MORE))
    window.box.setText("늘푸른")
    press(window.box, Qt.Key.Key_Return)
    assert window.sent == ["늘푸른"] and not window.names_expanded


def test_holding_enter_does_not_open_what_just_arrived(window, used):
    def held(widget):
        QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "\r", True))

    window.box.setText("늘푸른")
    press(window.box, Qt.Key.Key_Return)
    window.show_results(window.request, "늘푸른", files("새것.txt"))
    for widget in (window.box, window.list, window.grid, window.preview):
        held(widget)
    assert not used
    assert not any(s.autoRepeat() for s in window.findChildren(QShortcut) if "Return" in s.key().toString() or "Enter" in s.key().toString())


class Steps:
    """검색 창에 일어날 수 있는 일. 서비스의 답은 보낸 차례대로, 아무 때나 온다. 답의 파일 이름에는 어떤 말로, 몇 번째 범위에서 찾았는지
    적혀 있다. 서비스는 하던 것을 마치면 마지막 요청으로 건너뛴다: 기다리는 답은 많아야 둘이다."""

    def __init__(self, window, composing: bool):
        """`composing`: 두 말을 조합 중인 글자로만 바꾼다. 확정된 글자는 늘 "새벽"이다."""
        self.window, self.scope, self.names, self.contents = window, 0, [], []
        self.composing, self.words = composing, ("새벽", "새벽빛" if composing else "늘푸른")
        for asked, waiting in ((window.name_query, self.names), (window.query, self.contents)):
            asked.connect(lambda request, text, waiting=waiting: waiting.__setitem__(slice(1, None), [(request, text, self.scope)]))

    def write(self, words: str) -> None:
        if self.composing:
            compose(self.window, "", words.removeprefix("새벽"))
        else:
            self.window.box.setText(words)

    def start(self) -> None:
        """"새벽"으로 찾은 목록이 보인다."""
        self.window.close_preview()
        self.write("새벽")
        self.names.clear()
        self.contents.clear()
        self.scope_changes()
        self.names_come()
        self.content_comes()

    def type(self) -> None:
        self.write(self.words[self.window.box.query() == "새벽"])

    def typing_stops(self) -> None:
        if self.window.debounce.isActive():
            self.window.debounce.stop()
            self.window._send_typed()

    def names_come(self) -> None:
        if self.names:
            request, text, scope = self.names.pop(0)
            self.window.show_name_results(request, text, files(f"{text} 이름 {scope}.txt", f"{text} 이름과 내용 {scope}.txt"))

    def content_comes(self) -> None:
        if self.contents:
            request, text, scope = self.contents.pop(0)
            self.window.show_results(request, text, files(f"{text} 내용 {scope}.txt", f"{text} 이름과 내용 {scope}.txt"))

    def names_refresh(self) -> None:
        self.window.refresh_names()

    def scope_changes(self) -> None:
        """종류나 폴더를 바꿨다."""
        self.scope += 1
        self.window.invalidate_results()
        self.window._send()

    def engine_returns(self) -> None:
        """엔진이 다시 준비되면 같은 말을 다시 보낸다."""
        self.window.engine_is_ready("준비됨")

    def wait_is_over(self) -> None:
        if self.window._hold.isActive():
            wait_is_over(self.window)

    def pick(self) -> None:
        press(self.window.box, Qt.Key.Key_Down)

    def open(self) -> None:
        press(self.window.box, Qt.Key.Key_Return)

    def state(self) -> str:
        """앞으로 일어날 일이 같으면 같은 글. 두 말은 서로 바꿔도 같고, 범위는 지금 것인지만 본다."""
        w = self.window
        state = repr((w.box.query(), w.text, w._asked, w.debounce.isActive(), w._hold.isActive(), w.content_state, shown(w),
                      w._names_due, w._drawn, w.names_expanded,
                      w._found_for, w.list.currentRow(), w.touched, w.picked, w.expanded and w.preview.hit and w.preview.hit.path,
                      [hit.path for hit in w.name_hits + w.content_hits],
                      *([(request == w.request, text, scope) for request, text, scope in waiting]
                        for waiting in (self.names, self.contents))))
        state = re.sub(r"\b\d+\b", lambda found: found[0] if int(found[0]) < 100 else str(int(found[0]) == self.scope), state)
        first, second = self.words
        return state if w.box.query() == first else re.sub(f"{second}|{first}", lambda found: second if found[0] == first else first, state)


@pytest.mark.parametrize("composing", [False, True])
def test_whatever_the_order_only_files_found_for_the_words_on_screen_open(window, used, composing):
    """입력, 검색 보내기, 이름과 내용의 도착, 자동 갱신, 범위 바꾸기, 엔진이 돌아옴, 기다림이 끝남, 고르기, 열기를 가능한 모든 차례로 섞는다.
    여기서는 다섯 번까지다. 새로운 상태가 더 나오지 않을 때까지 돌리면 몇 분 걸린다(longest를 크게)."""
    steps = Steps(window, composing)
    steps.scope = 100        # 줄 번호와 헷갈리지 않는 수
    happenings = ["type", "typing_stops", "names_come", "content_comes", "names_refresh", "scope_changes", "engine_returns",
                  "wait_is_over", "pick", "open"]
    longest = 5
    seen, paths = set(), [[]]

    def do(name: str) -> None:
        used.clear()
        previewed = window.preview.hit.path if window.expanded and window.preview.hit else None
        getattr(steps, name)()
        assert not used or name == "open" and len(used) == 1, path
        for file in used:
            assert file.startswith(window.box.query() + " ") and file.endswith(f" {steps.scope}.txt"), (path, file)
            assert previewed is None or previewed.endswith(file), (path, file, previewed)

    while paths:
        path = paths.pop(0)
        steps.start()
        for name in path:
            do(name)
        if (state := steps.state()) in seen:
            continue
        seen.add(state)
        if len(path) < longest:
            paths += [[*path, name] for name in happenings]
        # 여기서 입력을 멈추고 답을 모두 받으면 지금 말로 찾은 파일이 반드시 열린다
        for name in ("typing_stops", *["names_come", "content_comes"] * 2, "open"):
            do(name)
        assert used, path
    assert len(seen) > 200
