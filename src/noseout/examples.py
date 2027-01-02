"""빈 검색 칸의 예시: 눌렀을 때 결과가 나오는 것만 보인다.

무엇을 권할지는 start.examples가 정하고, 여기서는 하나씩 실제 검색과 같은 길로 찾아 보게 한 뒤(SearchService.probe, NameSearchService.probe)
결과가 있는 것만 내놓는다. 읽은 종류만 보고 권하면 "맞는 파일이 없습니다"로 끝나는 예시가 섞인다.

찾기가 먼저다: 사람이 검색 칸에 쓰기 시작하면 확인을 그만두고, 칸이 다시 비면 이어서 한다. 한 번에 하나만 물어 그사이의 검색이 끼어들 수 있다."""

from __future__ import annotations

import time
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

SHOWN = 3
REST = 10         # 모두 확인하는 데 걸린 시간의 이만큼은 쉬었다 다시 확인한다: 목록이 아주 커도 읽는 동안 찾는 스레드를 붙들지 않는다


class Examples(QObject):
    changed = Signal(list)           # 보일 예시
    ask = Signal(int, str)           # 번호, 예시: 결과가 나오는지 찾아 본다. 번호 -1은 하던 확인을 그만두라는 뜻이다

    def __init__(self, free: Callable[[], bool]):
        """free: 지금 확인해도 되는가 (검색 칸이 비었고 창이 보인다)."""
        super().__init__()
        self._free = free
        self.wanted: list[str] = []
        self.shown: list[str] = []
        self._known: dict[str, bool] = {}
        self._asked = ""             # 답을 기다리는 예시
        self._number = 0
        self._spent = 0.0            # 이번에 확인하느라 걸린 시간 (초)
        self._since = 0.0
        self._rest_until = 0.0
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self.forget)

    def want(self, wanted: list[str], afresh: bool = False) -> None:
        """권할 것의 차례. 파일을 새로 센 뒤에 부르므로 모두 다시 확인한다. `afresh`: 보이던 것도 새 차례대로 다시 고른다(파일을 읽기 시작해 권할
        것이 달라졌다)."""
        self.wanted = list(wanted)
        if afresh or any(text not in wanted for text in self.shown):
            self._show([text for text in self.shown if text in wanted and not afresh])
        self.forget()

    def forget(self, hide: bool = False, only_shown: bool = False) -> None:
        """찾을 것이 바뀌었다: 다시 확인한다. `hide`: 범위가 바뀌어 보이던 것도 믿을 수 없다. `only_shown`: 읽은 파일이 늘었을 뿐이다. 보이는 것만 다시
        보고, 결과가 없던 것은 다음에 셀 때 본다(읽는 내내 모두를 다시 찾지 않는다)."""
        rest = self._rest_until - time.monotonic()
        if rest > 0.05 and not hide:
            if not self._later.isActive():
                self._later.start(int(rest * 1000) + 1)
            self.go_on()
            return
        self._later.stop()
        self._spent = 0.0
        self._known = {text: found for text, found in self._known.items() if only_shown and not found}
        self.hold()
        if hide:
            self._show([])
        self.go_on()

    def hold(self) -> None:
        """하던 확인을 그만둔다. 늦게 온 답은 버린다."""
        if self._asked:
            self._asked = ""
            self._number += 1
            self.ask.emit(-1, "")

    def go_on(self) -> None:
        if self._asked:
            if self._asked in self.wanted and self._free():
                return
            self.hold()
        if not self._free():
            return
        for text in self._order():
            if text not in self._known:
                self._asked = text
                self._since = time.monotonic()
                self._number += 1
                self.ask.emit(self._number, text)
                return
            if sum(self._known.get(text, False) for text in self.wanted) >= SHOWN:
                break
        if self._spent:
            self._rest_until, self._spent = time.monotonic() + REST * self._spent, 0.0
        self._show(self._good()[:SHOWN])

    def answer(self, number: int, found: bool) -> None:
        """확인이 끝났다. 알 수 없으면(엔진이 아직 켜지지 않았다 등) found는 거짓이다."""
        if number != self._number or not self._asked:
            return
        self._known[self._asked] = found
        self._spent += time.monotonic() - self._since
        text, self._asked = self._asked, ""
        if not found and text in self.shown:
            self._show([one for one in self.shown if one != text])
        self.go_on()

    def _order(self) -> list[str]:
        """보이는 것을 먼저: 보는 동안 까닭 없이 바뀌지 않는다."""
        return [*self.shown, *(text for text in self.wanted if text not in self.shown)]

    def _good(self) -> list[str]:
        return [text for text in self._order() if self._known.get(text)]

    def _show(self, texts: list[str]) -> None:
        if texts != self.shown:
            self.shown = texts
            self.changed.emit(list(texts))
