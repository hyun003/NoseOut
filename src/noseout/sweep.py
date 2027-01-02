"""파이썬의 순환 정리(gc)를 화면 스레드에서만 한다 (docs/architecture.md 2.4.22).

파이썬은 서로 가리키다 버려진 객체들을 저절로 치우는데, 그 일은 우연히 차례가 된 스레드가 한다. 이름을 모으거나 파일을 읽는 스레드가 거기 섞인 Qt 객체를
지우면 프로세스가 죽는다(access violation): 타이머나 그것을 품은 객체는 제 스레드에서만 지울 수 있다. 어느 스레드가 걸릴지는 때마다 달라 아주 드물게
난다. 그래서 앱이 도는 동안에는 저절로 치우지 않게 하고, 화면 스레드가 타이머로 치운다.

다른 스레드가 만든 Qt 객체는 여기서 치워도 남의 스레드에서 지워진다. 그런 것은 만든 스레드가 그 자리에서 지운다(`delete_here`).
창이 없는 명령줄과 도우미 프로세스에는 Qt 객체가 없으므로 파이썬이 하던 대로 둔다."""

from __future__ import annotations

import gc
import time

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer

EVERY_MS = 1000
ENOUGH = 2000            # 새로 생겨 남아 있는 그릇(목록, 사전, 객체)이 이만큼이면 치운다: 파이썬이 저절로 치우던 수와 같다
REST = 100               # 한 번 치우는 데 걸린 시간의 이만큼을 쉰다: 남아 있는 것이 아주 많아도 화면 스레드의 1%를 넘지 않는다

_frozen = False
_next = 0.0


def sweep() -> bool:
    """치울 만큼 쌓였으면 치운다. 화면 스레드에서만 부른다."""
    global _frozen, _next
    began = time.monotonic()
    if gc.get_count()[0] < ENOUGH or began < _next:
        return False
    gc.collect()
    if not _frozen:
        gc.freeze()          # 켤 때 만든 것(약 10만 개)은 끝까지 쓴다: 다음부터 훑지 않는다
        _frozen = True
    now = time.monotonic()
    _next = now + REST * (now - began)
    return True


class Sweeper(QObject):
    """만들 때부터 파이썬이 저절로 치우지 않게 하고, 화면 스레드의 이벤트 루프가 도는 동안 대신 치운다."""

    def __init__(self, parent: QObject):
        super().__init__(parent)
        gc.disable()
        self.timer = QTimer(self)
        self.timer.timeout.connect(sweep)
        self.timer.start(EVERY_MS)


def delete_here(*made: QObject) -> None:
    """이 스레드가 만든 Qt 객체를 지금 지운다. 뒤쪽 스레드에서 만든 것은 예외나 콜백의 순환에 묶여 남아도 여기서 끝나 있어야 한다.
    지우는 동안 화면 스레드도 기다리지만 통신 객체도 2밀리초 남짓이다."""
    for one in made:
        one.deleteLater()
        QCoreApplication.sendPostedEvents(one, QEvent.Type.DeferredDelete)
