"""검색 창의 빈자리와 아래 줄: 찾을 것이 없을 때의 안내와 예시, 지금 읽는 진행, 부품을 받을지 묻는 한 줄.

보이는 글은 여기서 정하고(위젯이 없어도 시험할 수 있다), 누르면 하는 일은 App이 잇는다. 아래 줄에는 한 번에 하나만 보인다."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from . import look, pace, when_what
from .controls import GoLine, Page, on_press, words

EXAMPLES_UNTIL = 3        # 이만큼 찾아 보고 나면 예시를 보이지 않는다
SMALL_JOB = 20            # 저절로 반영하는 작업은 이보다 많이 읽을 때만 알린다
DATED = {"pdf": "PDF", "doc": "문서", "image": "사진", "screenshot": "스크린샷", "video": "영상"}
PERIODS = ("어제", "지난주", "이번 달", "지난달", "올해", "작년")

# 안내 옆의 단추: 무엇을 누르면 어디로 가는가 (SearchWindow.go)
GO = {"folders": "폴더 고르기", "code": "코드 폴더 고르기", "media": "부품 받기", "status": "까닭 보기", "hotkey": "단축키 바꾸기",
      "read": "이어서 읽기", "pause": "잠시 멈춤", "resume": "이어서 읽기", "pause_speech": "잠시 멈춤", "resume_speech": "이어서 하기",
      "resume_names": "이어서 모으기"}


def examples(kinds: dict[str, float], named: dict[str, float], media: bool = True) -> list[str]:
    """권할 만한 예시를 좋은 차례대로. 눌렀을 때 결과가 나오는지는 examples.Examples가 확인해 세 개까지만 보인다. `kinds`: 내용까지 읽은
    종류 → 그 가운데 가장 새 파일의 날짜. `named`: 이름 목록에 있는 종류(같은 꼴). `media`: 영상과 녹음을 읽을 수 있다."""
    def dated(kind: str, newest: float, but: str = "") -> str | None:
        for period in PERIODS:
            text = f"{period} {DATED[kind]}"
            reading = when_what.read(text)
            if period != but and reading is not None and reading.dated and reading.within(newest):
                return text
        return None

    everywhere = {kind: max(kinds.get(kind, 0.0), named.get(kind, 0.0)) for kind in DATED if kind in kinds or kind in named}
    days = [text for kind, newest in everywhere.items() if (text := dated(kind, newest))]
    out = ["바다에서 찍은 사진"] if "image" in kinds else []
    out += days[:1]
    for kind, text in (("doc", "회의에서 정한 일정"), ("pdf", "회의에서 정한 일정"), ("screenshot", "오류 메시지가 나온 화면"),
                       ("video", "사람들이 웃고 떠드는 영상"), ("audio", "음악이 나오는 녹음"), ("image", "음식이 놓인 식탁")):
        if kind in kinds and (media or kind not in pace.MEDIA):
            out.append(text)
    return list(dict.fromkeys(out + days))


@dataclass(frozen=True)
class Doing:
    """아래 줄에 보일 것."""
    text: str = ""
    go: str = ""              # 단추 (GO의 열쇠). 비었으면 두지 않는다

    @property
    def going(self) -> bool:
        """하고 있는(또는 잠시 멈춘) 일이다. 아니면 일이 끝난 뒤에 남은 안내다."""
        return bool(self.text) and self.go not in ("status", "read")


def reading(standing: pace.Standing | None, state: str, left: pace.Left, auto: bool = False) -> Doing:
    """지금 읽는 작업. `state`: running | paused."""
    if standing is not None and standing.looking[1]:
        number, total = standing.looking
        count = f"전에 읽은 영상 {total:,}개 중 {number:,}번째를 살피"
        if state == "paused":
            return Doing(f"{count}다가 멈췄습니다", "resume")
        again = standing.total - standing.done
        if not auto or total >= SMALL_JOB:
            return Doing(f"{count}는 중입니다" + (f" · 다시 읽을 것 {again:,}개" if again else ""), "pause")
    if standing is None or not standing.total:
        if state == "paused":
            return Doing("읽기를 멈췄습니다", "resume")
        return Doing() if auto else Doing("읽을 파일을 살피는 중입니다", "pause")
    count = f"{standing.total:,}개 중 {standing.done:,}개를 읽"
    if state == "paused":
        return Doing(f"{count}고 멈췄습니다", "resume")
    if auto and standing.total < SMALL_JOB:
        return Doing()
    rest = left.text(standing.seconds)
    return Doing(f"{count}었습니다" + (f" · {rest} 남음" if rest else " · 남은 시간은 몇 분 뒤에 알려 드립니다"), "pause")


class JobsLine(GoLine):
    """지금 하는 일 한 줄과 단추 하나."""

    pressed = Signal(str)

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self.setObjectName("jobs")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.button, self.doing = button, Doing()
        on_press(button, lambda: self.doing.go, self.pressed.emit)
        self.hide()

    def show_doing(self, doing: Doing) -> None:
        if doing == self.doing:
            return
        self.doing = doing
        with self.changing():
            self.text.setText(doing.text)
            self.button.say(GO.get(doing.go, ""))
            self.button.setVisible(bool(doing.go))
            self.setVisible(bool(doing.text))


GET_MORE = "이어서 받기"


@dataclass(frozen=True)
class Ask:
    """부품을 받을지 묻는 한 줄. 받기를 누른 뒤에는 같은 자리에 진행을 보인다."""
    key: str = ""             # 부품 묶음 (parts_panel.BUNDLES). 비었으면 보이지 않는다
    text: str = ""
    get: str = "받기"         # 받기 단추의 글. 비었으면 두지 않는다
    later: str = "나중에"


def media_words(counts: dict[str, int], particle: str = "") -> str:
    """영상(video)과 녹음(audio)의 수: "영상 2개, 녹음 1개". `particle`은 이름 뒤에 붙인다("영상이 2개, 녹음이 1개")."""
    return ", ".join(f"{name}{particle} {counts[kind]:,}개" for kind, name in (("video", "영상"), ("audio", "녹음")) if counts.get(kind))


def parts_question(counts: dict[str, int], media: bool, speech: bool, later: Iterable[str], sizes: dict[str, str],
                   begun: Iterable[str] = ()) -> Ask:
    """`counts`: 내용으로 찾는 폴더의 영상(video)과 녹음(audio)의 수. `media`, `speech`: 그 부품이 있다. `later`: [나중에]를 누른 묶음.
    `sizes`: 이제 받을 크기. `begun`: 받다가 멈춘 묶음. 남은 것만 이어 받는다."""
    what = media_words(counts, "이")
    if not what:
        return Ask()
    key = "media" if not media else "speech"
    if media and speech or key in later:
        return Ask()
    how = "말한 내용으로도" if media else "장면으로도" if counts["video"] else "소리로도"
    return Ask(key, f"{what} 있습니다. {how} 찾으려면 {'남은 ' if key in begun else ''}{sizes[key]}를 받아야 합니다.", GET_MORE if key in begun else "받기")


class AskLine(GoLine):
    """답을 기다리는 한 줄: 영상과 녹음의 부품을 받을지. [나중에]를 누르면 다시 묻지 않는다."""

    wanted = Signal(str)          # [받기]를 눌렀다 (부품 묶음)
    put_off = Signal(str)         # [나중에]를 눌렀다

    def __init__(self, source: QPushButton, later: QPushButton, get: QPushButton):
        super().__init__(source, later, get)
        self.setObjectName("ask")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.later, self.source, self.get = later, source, get
        self.now = Ask()
        on_press(get, lambda: self.now.key, self.wanted.emit)
        on_press(later, lambda: self.now.key, self.put_off.emit)
        self._allowed = True
        self.hide()

    def allow(self, ok: bool) -> None:
        """먼저 보일 것이 있으면 False."""
        self._allowed = ok
        if (ok and bool(self.now.key)) == self.isHidden():
            with self.changing():
                self.setVisible(self.isHidden())

    def show_ask(self, ask: Ask) -> None:
        if ask == self.now:
            return
        self.now = ask
        with self.changing():
            self.text.setText(ask.text)
            for button, word in ((self.get, ask.get), (self.later, ask.later)):
                button.say(word)
                button.setVisible(bool(word))
        self.allow(self._allowed)


class EmptyView(Page):
    """결과가 없는 자리의 안내와 단추, 예시."""

    chosen = Signal(str)          # 예시
    pressed = Signal(str)         # 단추 (GO)

    def __init__(self, link: Callable[[str], QPushButton]):
        """link: 글자뿐인 단추를 만드는 함수."""
        super().__init__()
        self._link = link
        self.text = words()
        self.text.setObjectName("plain")         # 크기를 look.sheet에서 정한다: 색이 바뀔 때 Qt가 처음 글꼴로 돌려놓는다
        self.button = QPushButton()
        self.button.setObjectName("plain")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.setAutoDefault(True)
        on_press(self.button, lambda: self.go, self.pressed.emit)
        self.head = words("이렇게 찾아 보세요", sub=True)
        self.go = ""
        self.shown: list[str] = []
        self.links: list[QPushButton] = []
        layout = self._layout = QVBoxLayout(self)
        layout.setContentsMargins(look.PAD, 14, look.PAD, 12)
        layout.setSpacing(8)
        layout.addWidget(self.text)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.head)
        layout.addStretch(1)

    def say(self, text: str, go: str = "", examples: list[str] = ()) -> None:
        self.text.setText(text)
        self.text.setVisible(bool(text))
        self.setAccessibleDescription(text)
        self.go = go
        self.button.setText(GO.get(go, ""))
        self.button.setVisible(bool(go))
        self.head.setVisible(bool(examples))
        if list(examples) != self.shown:
            self.shown = list(examples)
            for link in self.links:
                link.hide()
                link.deleteLater()
            self.links = [self._link(example) for example in examples]
            for at, link in enumerate(self.links):
                link.clicked.connect(lambda _=False, text=link.text(): self.chosen.emit(text))
                self._layout.insertWidget(3 + at, link, 0, Qt.AlignmentFlag.AlignLeft)
