"""파이썬의 순환 정리(gc)를 화면 스레드에서만 한다 (docs/architecture.md 2.4.22).

파이썬은 서로 가리키다 버려진 객체들을 저절로 치우는데, 그 일은 우연히 차례가 된 스레드가 한다. 이름을 모으거나 파일을 읽는 스레드가 거기 섞인 Qt 객체를
지우면 프로세스가 죽는다(access violation): 타이머나 그것을 품은 객체는 제 스레드에서만 지울 수 있다. 어느 스레드가 걸릴지는 때마다 달라 아주 드물게
난다. 그래서 앱이 도는 동안에는 저절로 치우지 않게 하고, 화면 스레드가 대신 치운다.

- 쓰는 동안: 새로 생긴 것만 본다(1밀리초 안팎). 많이 쌓였으면 1초, 적으면 1분 안에 한다.
- 쉬는 때: 모두 본다(10~20밀리초). 한 번 살아남은 뒤에 버려진 것은 여기서 치워진다.
- 저장된 것을 지우기 직전: 모두 본다. 버려진 것이 지울 파일을 열어 둔 채 남아 있지 않게 한다.

다른 스레드가 만든 Qt 객체는 여기서 치워도 남의 스레드에서 지워진다. 그런 것은 만든 스레드가 그 자리에서 지운다(`delete_here`).
창이 없는 명령줄과 도우미 프로세스에는 Qt 객체가 없으므로 파이썬이 하던 대로 둔다."""

from __future__ import annotations

import ctypes
import gc
import time
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractEventDispatcher, QCoreApplication, QEvent, QObject, QTimer
from shiboken6 import isValid

EVERY_MS = 1000
LATEST_MS = 60_000       # 쌓인 것이 적어도 무슨 일이 있은 뒤 이 안에는 치운다
FULL_S = 300.0           # 모두 보는 것은 쉬는 때에도 이 간격으로만
ENOUGH = 2000            # 새로 생겨 남아 있는 그릇(목록, 사전, 객체)이 이만큼이면 곧 치운다: 파이썬이 저절로 치우던 수와 같다
REST = 100               # 한 번 치우는 데 걸린 시간의 이만큼을 쉰다: 새로 생긴 것이 아주 많아도, 길게 보면 화면 스레드의 1%쯤이다


class Sweeper(QObject):
    """만들 때부터 파이썬이 저절로 치우지 않게 하고, 화면 스레드가 대신 치운다. `quiet`: 화면이 잠깐 멈춰도 되는 때인가."""

    def __init__(self, parent: QObject, quiet: Callable[[], bool] = lambda: True, clock: Callable[[], float] = time.monotonic):
        super().__init__(parent)
        gc.disable()
        self.quiet, self.clock = quiet, clock
        self._rest_until = self._full_from = clock()
        self._owed = True                    # 마지막으로 모두 본 뒤에 무슨 일이 있었다
        self._wakes = 0
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.look)
        self._loop = QAbstractEventDispatcher.instance()
        self._loop.awake.connect(self._woke)
        self.timer.start(EVERY_MS)

    def _woke(self) -> None:
        """이벤트 루프가 한 바퀴 돌았다. 아무 일이 없으면 타이머를 세워 두므로, 다시 무슨 일이 있으면 여기서 안다."""
        if self.timer.isActive() and self.timer.interval() <= EVERY_MS:
            return
        if gc.get_count()[0] >= ENOUGH:
            self.timer.start(EVERY_MS)
        elif not self._owed:
            self._wakes += 1
            if self._wakes > 1:              # 첫 번째는 방금 치운 그 타이머의 것이다
                self._owed = True
                self.timer.start(LATEST_MS)

    def look(self) -> None:
        now, many = self.clock(), gc.get_count()[0] >= ENOUGH
        if now < self._rest_until:
            self.timer.start(min(LATEST_MS, int((self._rest_until - now) * 1000) + 1))
            return
        if now >= self._full_from and self.quiet():
            self.everything()
        else:
            gc.collect(0)
            self._rest(now)
        self._wakes = 0
        if many:                             # 뒤쪽 스레드가 일하는 중일 수 있다. 일하는 동안 화면에 아무 말이 없기도 하다
            self.timer.start(EVERY_MS)
        elif self._owed:
            self.timer.start(LATEST_MS)

    def everything(self) -> None:
        """모두 본다. 화면 스레드에서만 부른다."""
        began = self.clock()
        gc.collect()
        self._rest(began)
        self._full_from = self.clock() + FULL_S
        self._owed, self._wakes = False, 0

    def _rest(self, began: float) -> None:
        now = self.clock()
        self._rest_until = now + REST * (now - began)

    def stop(self) -> None:
        """앱을 끄는 중이다: 더는 저절로 치우지 않는다."""
        self._loop.awake.disconnect(self._woke)
        self.timer.stop()


class _LastInput(ctypes.Structure):
    _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


def untouched() -> float:
    """이 PC의 키보드와 마우스를 손대지 않은 시간(초). 알 수 없으면 0(방금 손댔다)."""
    last = _LastInput(ctypes.sizeof(_LastInput), 0)
    if not ctypes.WinDLL("user32").GetLastInputInfo(ctypes.byref(last)):
        return 0.0
    return ((ctypes.WinDLL("kernel32").GetTickCount() - last.time) & 0xFFFFFFFF) / 1000


def delete_here(*made: QObject) -> None:
    """이 스레드가 만든 Qt 객체를 지금 지운다(이미 지워졌으면 그대로). 뒤쪽 스레드에서 만든 것은 예외나 콜백의 순환에 묶여 남아도 여기서 끝나 있어야
    한다. 지우는 동안 화면 스레드도 기다리지만 통신 객체도 2밀리초 남짓이다."""
    for one in made:
        if isValid(one):
            one.deleteLater()
            QCoreApplication.sendPostedEvents(one, QEvent.Type.DeferredDelete)
