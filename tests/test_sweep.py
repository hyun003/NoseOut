"""버려진 Qt 객체를 제 스레드에서만 지우는가 (sweep.py, fetch.py, docs/architecture.md 2.4.22)."""

import gc
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from noseout import firstrun, parts, parts_panel, sweep
from parts_shop import qt, shop, status  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]

# 앱을 켜 둔 채로, 도는 타이머를 품은 객체를 순환에 묶어 버리고, 뒤쪽 스레드가 이름을 모을 때처럼 그릇을 만든다. 파이썬이 저절로 치우면 그 스레드가
# 타이머를 지워 프로세스가 죽거나, 죽지 않아도 아래에 다른 스레드가 적힌다. 죽을 수 있어 따로 띄운다.
CHILD = """
import ctypes, gc, json, os, sys, threading, time
ctypes.windll.kernel32.SetErrorMode(0x8003)          # 죽어도 오류 창을 띄우지 않는다
from pathlib import Path
from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication
from noseout import app, prefs, services

qt = QApplication([])
services.SearchService.start = lambda self: None
app.App.choose_device, app.App.speech_missing = False, staticmethod(lambda: ["x"])
home = Path(sys.argv[1])
app.Settings(folders=[], update_check="off", watch=False).save(home / "settings.json")
application = app.App(qt, home, index_factory=lambda: None, register_hotkey=False, setup=False,
                      startup=prefs.Startup(prefs.MemoryRun(), exe=""))
application.start()
screen, where, left = threading.get_ident(), [], []
gc.callbacks.append(lambda phase, info: phase == "start" and where.append(threading.get_ident() == screen))


class Dropped(QObject):
    def __init__(self):
        super().__init__()
        self.clock = QTimer(self)
        self.clock.start(1)
        self.me = self
        self.destroyed.connect(lambda: left.append(threading.get_ident() == screen))


stop = threading.Event()


def gather():
    while not stop.is_set():
        kept = [[] for _ in range(3000)]
        time.sleep(0.005)


thread = threading.Thread(target=gather)
thread.start()
made, until = 0, time.monotonic() + 60          # 느린 PC에서는 첫 정리가 오래 걸리고, 걸린 만큼 더 쉰다
while len(left) < 200 and time.monotonic() < until:
    if made < 200:
        made += 1
        Dropped()
    qt.processEvents()
    time.sleep(0.002)
stop.set()
thread.join()
print(json.dumps({"collected": where, "deleted": left, "made": made}), flush=True)
application.quit()
ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)
"""


def child(code: str, *args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-X", "faulthandler", "-c", code, *map(str, args)], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=120, env={**os.environ, "PYTHONPATH": str(ROOT / "src"), "QT_QPA_PLATFORM": "offscreen",
                                                              "PYTHONIOENCODING": "utf-8"})


def test_what_was_thrown_away_is_deleted_on_the_screen_thread(tmp_path):
    done = child(CHILD, tmp_path)
    assert done.returncode == 0, done.stderr[-3000:]
    told = json.loads(done.stdout.splitlines()[-1])
    assert told["collected"] and all(told["collected"])              # 뒤쪽 스레드는 한 번도 치우지 않는다
    assert len(told["deleted"]) == told["made"] == 200 and all(told["deleted"])      # 그래도 쌓이지 않는다


def living() -> list[str]:
    """순환에 묶여 버려졌는데 아직 살아 있는 Qt 객체. 누가 치우든 그 스레드에서 지워진다."""
    import shiboken6
    from PySide6.QtCore import QObject

    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        gc.collect()
        return sorted(type(one).__name__ for one in gc.garbage if isinstance(one, QObject) and shiboken6.isValid(one))
    finally:
        gc.set_debug(0)
        gc.garbage.clear()


@pytest.mark.parametrize("how", ["refused", "cancelled", "cut"])
def test_a_failed_download_leaves_nothing_of_its_thread(shop, how):  # noqa: F811
    """받는 스레드가 만든 통신 객체와 타이머는 거기서 지운다. 실패를 알리는 예외가 받던 함수의 변수를 모두 붙들어, 나중에 다른 스레드가 지웠다."""
    panel = parts_panel.PartsPanel(shop.root, shop.fetch)
    try:
        living()
        size = parts.PARTS["ffmpeg"].size
        shop.acts = {"refused": [status(404)], "cancelled": [shop.stall(200_000)], "cut": [lambda h: h.serve(until=size // 2)] * 9}[how]
        panel.start("media")
        until = time.monotonic() + 20
        while panel.busy and time.monotonic() < until:
            qt_events()
            if how == "cancelled" and parts.part_received(parts.PARTS["ffmpeg"], shop.root) >= 200_000:
                panel.cancel("media")
        assert not panel.busy
        assert living() == []
    finally:
        shop.hold.set()
        panel.close_down()
        panel.deleteLater()


def qt_events() -> None:
    from PySide6.QtWidgets import QApplication

    QApplication.processEvents()
    time.sleep(0.002)


def test_counting_ends_with_its_window_even_if_a_thread_still_holds_it(qt, monkeypatch):  # noqa: F811
    """첫 실행 창을 닫아도 답이 없는 드라이브를 세던 스레드는 남는다. 그 스레드가 마지막으로 놓을 때 거기서 지워졌다."""
    from PySide6.QtCore import QCoreApplication, QEvent, Qt

    go, held, left = threading.Event(), threading.Event(), []
    monkeypatch.setattr(firstrun, "count", lambda *_: (held.set(), go.wait(20), firstrun.Count(done=True))[2])
    window = firstrun.SetupDialog([], "C:\\", pick=lambda *_: "", check=lambda _: "")
    window.counting.destroyed.connect(lambda: left.append(threading.get_ident()), Qt.ConnectionType.DirectConnection)
    window.counting.start("C:\\none")
    thread = window.counting._threads[0]
    assert held.wait(10)
    window.counting.close(0)
    window.deleteLater()
    QCoreApplication.sendPostedEvents(window, QEvent.Type.DeferredDelete)
    del window
    gc.collect()
    go.set()
    thread.join(10)
    assert left == [threading.get_ident()]


def test_programs_without_a_screen_collect_by_themselves(tmp_path):
    """명령줄과 도우미에는 화면 스레드도 Qt 객체도 없다: 파이썬이 하던 대로 둔다."""
    for name in ("__main__", "transcribe_helper", "ntfs_helper"):
        done = child(f"import gc, noseout.{name}; print(gc.isenabled())")
        assert done.stdout.split() == ["True"], (name, done.stderr[-500:])


def test_what_threads_leave_does_not_pile_up(qt, monkeypatch):  # noqa: F811
    """뒤쪽 스레드가 남기는 순환도 화면 스레드가 치운다. 쉬는 시간을 지키고, 쌓인 것이 적으면 하지 않는다."""
    gc.disable()
    gc.collect()
    monkeypatch.setattr(sweep, "_next", 0.0)
    assert not sweep.sweep()                                 # 치울 것이 적다

    def leave(count: int) -> None:
        for _ in range(count):
            one = []
            one.append(one)

    def in_a_thread(count: int) -> None:
        thread = threading.Thread(target=leave, args=(count,))
        thread.start()
        thread.join()

    in_a_thread(50_000)
    assert gc.get_count()[0] >= 50_000                       # 저절로 치우지 않는다
    assert sweep.sweep() and gc.get_count()[0] < sweep.ENOUGH
    in_a_thread(50_000)
    monkeypatch.setattr(sweep, "_next", time.monotonic() + 60)
    assert not sweep.sweep()                                 # 방금 오래 걸렸으면 쉰다
    monkeypatch.setattr(sweep, "_next", 0.0)
    assert sweep.sweep()
