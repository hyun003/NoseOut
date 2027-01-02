"""최근 검색어: 이번에 앱을 켠 뒤 찾은 말. 빈 검색 칸에서 ↓를 누르면 보인다.

메모리에만 있다. 디스크, 설정, 로그, 오류 글 어디에도 적지 않고 앱을 끄면 사라진다. 그래서 여기서는 검색어를 넣은 글(로그, 예외, repr)을 만들지 않는다.

찾은 말로 치는 것: 사용자가 시킨 검색이고 결과가 있었으며, 결과를 고르거나 열었거나(`used`) 창이 보이는 채로 결과를 SECONDS초 둔 말. 조합 중인
글자가 든 말은 확정될 때까지 넣지 않는다. 오래 머뭇거려 남았어도 지우지 않고 이어서 치면 그 앞부분은 새 말로 바뀐다. 결과가 없던 말, 캡처,
LONGEST자가 넘는 글은 넣지 않는다.

비밀번호처럼 보이는 말을 가려내지는 않는다: 파일 이름과 가르지 못해 틀리기 쉽다. 그래서 어디에도 적지 않고 한 번에 지울 수 있게 한다."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout

from . import controls, look
from .controls import Button, Page, line, scrolling, words

MOST = 5
SECONDS = 3.0
LONGEST = 100                   # 긴 문장 하나쯤. 이보다 긴 것은 찾으려고 친 말이 아니라 붙여 넣은 글이다: 목록에서 알아볼 수 없고 읽어 주기에도 길다


class Recent:
    """찾은 말들, 새것부터."""

    def __init__(self):
        self._texts: list[str] = []
        self._passing = False           # 맨 앞의 것은 머문 것뿐이라, 이어서 친 말이 대신할 수 있다

    def __len__(self) -> int:
        return len(self._texts)

    def texts(self) -> list[str]:
        return list(self._texts)

    def add(self, text: str, used: bool = True) -> None:
        text = " ".join(text.split())
        if not text or len(text) > LONGEST:
            return
        first = self._texts[0] if self._texts else ""
        if first.casefold() == text.casefold():
            self._texts[0], self._passing = text, self._passing and not used
            return
        if self._passing and text.casefold().startswith(first.casefold()):
            del self._texts[0]
        self._texts = [text, *(one for one in self._texts if one.casefold() != text.casefold())][:MOST]
        self._passing = not used

    def typed(self, text: str) -> None:
        """검색 칸의 말이 바뀌었다. 앞의 말을 지우거나 고쳤으면 그 뒤는 이어 친 것이 아니다."""
        if self._passing and not " ".join(text.split()).casefold().startswith(self._texts[0].casefold()):
            self._passing = False

    def settle(self) -> None:
        """다른 말을 찾기 시작했다: 지금까지의 것은 따로 남는다."""
        self._passing = False

    def clear(self) -> None:
        self._texts.clear()
        self._passing = False


class RecentView(Page):
    """최근 검색어의 목록. 초점은 검색 칸에 두고 ↑↓로 고른다: 바로 다른 말을 쳐도 된다."""

    chosen = Signal(str)
    erase = Signal()

    def __init__(self):
        super().__init__()
        self.at, self.rows, self._texts = 0, [], []
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 14, 0, 12)
        self._layout.setSpacing(0)
        head = words("최근 검색어 · NoseOut을 끄면 사라집니다", sub=True)
        head.setContentsMargins(look.PAD, 0, look.PAD, 6)
        self._layout.addWidget(head)
        self._layout.addStretch(1)
        self.area = scrolling(self)
        self.area.setAccessibleName("최근 검색어")
        self.area.verticalScrollBar().rangeChanged.connect(self._keep)          # 자리가 정해지거나 줄어도 고른 줄은 보인다
        self.area.hide()

    def _row(self, text: str, press) -> Button:
        row = Button(text.replace("&", "&&"), text)          # &는 단추의 단축키 표시라 둘로 적어야 그대로 보인다
        row.setObjectName("recent")
        row.setCheckable(True)
        row.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)       # 긴 말은 뒤를 줄인다
        row.clicked.connect(press)
        self._layout.insertWidget(self._layout.count() - 1, row)
        return row

    def open(self, texts: list[str]) -> None:
        self.empty()
        self._texts = list(texts)
        self.rows = [self._row(text, lambda _=False, text=text: self.chosen.emit(text)) for text in texts]
        rule = line()
        self._layout.insertWidget(self._layout.count() - 1, rule)
        self.rows.append(self._row("최근 검색어 지우기", lambda *_: self.erase.emit()))
        self._rule = rule
        self.move(0)

    def least(self) -> int:
        """아주 작은 창에서도 고른 줄 하나는 온전히 보인다."""
        return self.rows[0].sizeHint().height() if self.rows else 0

    def empty(self) -> None:
        """닫거나 지웠다: 화면에 없는 동안 찾은 말을 들고 있지 않는다."""
        for row in self.rows:
            row.hide()
            row.deleteLater()
        if self.rows:
            self._rule.hide()
            self._rule.deleteLater()
        self.at, self.rows, self._texts = 0, [], []

    def move(self, at: int) -> None:
        self.at = max(0, min(len(self.rows) - 1, at))
        for number, row in enumerate(self.rows):
            row.setChecked(number == self.at)
        self._keep()
        controls.announce(self.rows[self.at], self.rows[self.at].accessibleName())

    def _keep(self, *_range) -> None:
        if self.rows:
            self.area.ensureWidgetVisible(self.rows[self.at], 0, 0)

    def press(self) -> None:
        self.chosen.emit(self._texts[self.at]) if self.at < len(self._texts) else self.erase.emit()
