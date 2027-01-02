"""버려진 Qt 객체를 제 스레드에서만 지우는가, 버려진 것이 제때 치워지는가 (sweep.py, fetch.py, updates.py, docs/architecture.md 2.4.22)."""

import gc
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest

from noseout import app, erase, fetch, firstrun, parts, parts_panel, sweep, updates
from parts_shop import qt, shop, status  # noqa: F401
from test_erase_app import home  # noqa: F401
from test_ui import wait_for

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


@pytest.mark.parametrize("how", ["refused", "cancelled", "done"])
def test_each_request_is_deleted_before_the_next_step(shop, monkeypatch, how):  # noqa: F811
    """요청 하나가 끝나면 응답도 그 자리에서 지운다. 통신 객체가 지워질 때까지 미루면, 이어 받는 동안 응답이 쌓인다."""
    left, real = [], fetch._Transfer.run

    def run(self):
        gone = []
        self.reply.destroyed.connect(lambda: gone.append(threading.get_ident()), Qt.ConnectionType.DirectConnection)
        try:
            return real(self)
        finally:
            left.append(gone == [threading.get_ident()])

    from PySide6.QtCore import Qt
    monkeypatch.setattr(fetch._Transfer, "run", run)
    shop.acts = {"refused": [status(404)], "cancelled": [shop.stall(200_000)], "done": [status(302, Location=f"{shop.url}/ffmpeg")]}[how]
    size, until = parts.PARTS["ffmpeg"].size, time.monotonic() + 20
    stop = (lambda: parts.part_received(parts.PARTS["ffmpeg"], shop.root) >= 200_000 or time.monotonic() > until) if how == "cancelled" else lambda: False
    try:
        shop.get(stop=stop)
        assert how == "done" and size
    except (parts.Trouble, parts.Stopped):
        assert how != "done"
    finally:
        shop.hold.set()
    assert left == [True] * (2 if how == "done" else 1)


@pytest.mark.parametrize("when", ["asking", "answered"])
def test_an_update_check_that_breaks_leaves_nothing_of_its_thread(qt, shop, monkeypatch, when):  # noqa: F811
    """새 버전을 묻다가 파이썬 오류가 나도, 그 스레드가 만든 것은 오류를 알리기 전에 거기서 지운다."""
    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtNetwork import QNetworkAccessManager

    gone, kept, held, real = [], [], [], updates._Attribute

    def watched(kind):
        def make():
            one = kind()
            one.destroyed.connect(lambda: gone.append((kind.__name__, threading.get_ident())), Qt.ConnectionType.DirectConnection)
            kept.append(one)                     # 누가 쥐고 있어도 Qt의 것은 끝나 있어야 한다
            return one
        return make

    class Broken:
        def __getattr__(self, name):
            if name == ("RedirectPolicyAttribute" if when == "asking" else "RedirectionTargetAttribute"):
                raise RuntimeError("broken")
            return getattr(real, name)

    for kind in (QEventLoop, QTimer, QNetworkAccessManager):
        monkeypatch.setattr(updates, kind.__name__, watched(kind))
    monkeypatch.setattr(updates, "_Attribute", Broken())

    def work():
        try:
            updates.ask(shop.url + "/ffmpeg", threading.Event(), allowed=lambda url: url.host() == "127.0.0.1")
        except RuntimeError as error:
            held.append((error, sorted(gone), threading.get_ident()))

    thread = threading.Thread(target=work)
    thread.start()
    while thread.is_alive():
        qt_events()
    (_error, seen, where), = held
    assert seen == [(name, where) for name in ("QEventLoop", "QNetworkAccessManager", "QTimer")]


def test_trouble_in_a_thread_is_told_on_the_screen_thread(qt, tmp_path, monkeypatch):  # noqa: F811
    """뒤쪽 스레드에서 예상하지 못한 오류가 나도 알리는 창은 화면 스레드가 만든다."""
    import logging

    told, logger, before = [], logging.getLogger("noseout"), list(logging.getLogger("noseout").handlers)
    level = logger.level
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(app.QMessageBox, "critical", lambda *_: (told.append(threading.get_ident()), qt_events(), qt_events()))
    try:
        app.setup_logging(tmp_path)

        def fail():
            for _ in range(3):
                sys.excepthook(ValueError, ValueError("x"), None)        # Qt가 부른 함수의 오류는 그 스레드에서 이리로 온다

        thread = threading.Thread(target=fail)
        thread.start()
        thread.join(10)
        assert told == []
        qt_events()
        assert told == [threading.get_ident()]                           # 창 하나가 떠 있는 동안 온 것은 쌓이지 않는다
        fail()
        assert told == [threading.get_ident()] * 4
    finally:
        for handler in [h for h in logger.handlers if h not in before]:
            logger.removeHandler(handler)
            handler.close()
        logger.setLevel(level)


# 창이 없는 프로그램


WORKING = r"""
import gc, io, json, os, struct, sys, types
from pathlib import Path
seen = {"collected": 0}
def collected(phase, info):
    seen["collected"] += phase == "start"
def work(*_):
    gc.callbacks.append(collected)
    for _ in range(30_000):
        one = []
        one.append(one)
    gc.callbacks.remove(collected)
    seen.update(on=gc.isenabled())
which, base = sys.argv[1], Path(sys.argv[2])
if which == "index":
    from noseout import __main__ as cli, devices, engine
    sys.path.insert(0, sys.argv[3])
    from test_review_fixes import FakeEmbedder
    class Busy(FakeEmbedder):
        def embed_texts(self, texts):
            work()
            return super().embed_texts(texts)
        def close(self): pass
    devices.Chooser, engine.launch = lambda *a, **k: None, lambda **k: Busy()
    (base / "docs").mkdir(); (base / "docs" / "a.txt").write_text("words to read", encoding="utf-8")
    seen["code"] = cli.main(["--db", str(base / "index.sqlite"), "index", str(base / "docs")])
elif which == "speech":
    from noseout import transcribe_helper as helper
    helper.check_parts = lambda *a: None
    helper.Engine = lambda *a: types.SimpleNamespace(run=lambda pcm: (work(), {"text": "x"})[1])
    there, here = os.pipe()
    os.write(here, struct.pack("<I", 4) + b"1234"); os.close(here); os.dup2(there, 0)
    shown = os.dup(1)
    seen["code"] = helper.main(["--engine", str(base), "--model", str(base / "m"), "--threads", "1"])
    os.dup2(shown, 1)
else:
    import secrets, threading
    from multiprocessing.connection import Listener
    from noseout import ntfs_helper as helper
    helper.local_ntfs, helper.enumerate_volume = lambda volume: True, lambda volume, send: (work(), send(b""))
    pipe, key = "\\\\.\\pipe\\NoseOut-" + secrets.token_hex(16), secrets.token_hex(32)
    listener = Listener(pipe, family="AF_PIPE", authkey=bytes.fromhex(key))
    threading.Thread(target=lambda: listener.accept().recv_bytes(), daemon=True).start()
    seen["code"] = helper.main(["--volume", "C", "--pipe", pipe, "--key", key])
seen["screen"] = "noseout.sweep" in sys.modules
print("SEEN" + json.dumps(seen), flush=True)
"""


@pytest.mark.parametrize("which", ["index", "speech", "ntfs"])
def test_programs_without_a_screen_collect_by_themselves(tmp_path, which):
    """명령줄과 도우미에는 화면 스레드도 Qt 객체도 없다: 일하는 동안에도 파이썬이 하던 대로 치운다."""
    done = child(WORKING, which, tmp_path, ROOT / "tests")
    line = [one for one in done.stdout.splitlines() if "SEEN" in one]
    assert done.returncode == 0 and line, done.stderr[-2000:]
    seen = json.loads(line[-1].split("SEEN")[1])
    assert seen["code"] == 0 and seen["on"] and not seen["screen"]
    assert seen["collected"] >= 2, seen


# 언제 치우는가


class Knot:
    """서로 가리켜, 버리면 치워질 때까지 남는 것."""

    def __init__(self, *held):
        self.me, self.held = self, held


def leave(count: int) -> None:
    for _ in range(count):
        one = []
        one.append(one)


def in_a_thread(count: int) -> None:
    thread = threading.Thread(target=leave, args=(count,))
    thread.start()
    thread.join()


@pytest.fixture
def sweeper(qt, monkeypatch):  # noqa: F811
    """시계와 쉬는 때를 시험이 정한다. `seen`: 치운 것 (0: 새것만, 2: 모두)."""
    from PySide6.QtCore import QObject

    owner, seen = QObject(), []
    now, still = [1000.0], [False]
    gc.collect()
    made = sweep.Sweeper(owner, lambda: still[0], lambda: now[0])
    made.timer.stop()
    made.now, made.still, made.seen, made.slow = now, still, seen, 0.0

    def watch(phase, info):
        if phase == "start":
            seen.append(info["generation"])
            now[0] += made.slow
    gc.callbacks.append(watch)
    made.everything()
    seen.clear()
    yield made
    gc.callbacks.remove(watch)
    made.stop()


def test_what_threads_leave_does_not_pile_up(sweeper):
    """뒤쪽 스레드가 남기는 순환도 화면 스레드가 치운다."""
    in_a_thread(50_000)
    assert gc.get_count()[0] >= 50_000 and sweeper.seen == []               # 저절로 치우지 않는다
    sweeper.look()
    assert sweeper.seen == [0] and gc.get_count()[0] < sweep.ENOUGH
    assert sweeper.timer.isActive() and sweeper.timer.interval() == sweep.EVERY_MS        # 아직 일하는 중일 수 있다


def test_it_rests_after_a_long_one(sweeper):
    """한 번이 오래 걸렸으면 그 100배를 쉰다. 쉬고 나면 다시 치운다."""
    sweeper.slow = 0.05
    for _ in range(3):
        sweeper.seen.clear()
        in_a_thread(5000)
        sweeper.look()
        assert sweeper.seen == [0]
        in_a_thread(5000)
        sweeper.look()
        sweeper.now[0] += 4.9
        sweeper.look()
        assert sweeper.seen == [0] and sweeper.timer.isActive() and sweeper.timer.interval() <= 200       # 남은 만큼만 더 기다린다
        sweeper.now[0] += 0.2


def test_while_in_use_only_what_is_new_is_looked_at(sweeper):
    """쓰는 동안에는 짧게 끝나는 것만 한다. 한 번 살아남은 뒤에 버린 것은 쉬는 때가 되면 치운다."""
    old = Knot()
    alive = weakref.ref(old)
    sweeper.look()
    del old
    for _ in range(10):
        sweeper.now[0] += sweep.FULL_S
        sweeper.look()
    assert set(sweeper.seen) == {0} and alive() is not None
    sweeper.still[0] = True
    sweeper.look()
    assert alive() is None and sweeper.seen[-1] == 2
    for _ in range(3):                                                      # 쉬는 때에도 자주 하지 않는다
        sweeper.now[0] += sweep.FULL_S / 4
        sweeper.look()
    assert 2 not in sweeper.seen[-3:]


def test_what_was_alive_at_the_first_one_is_not_kept_forever(sweeper):
    """켤 때 살아 있던 것도 나중에 버려지면 돌려받는다."""
    first = Knot()
    alive = weakref.ref(first)
    sweeper.everything()
    sweeper.everything()
    del first
    sweeper.now[0] += sweep.FULL_S
    sweeper.still[0] = True
    sweeper.look()
    assert alive() is None and gc.get_freeze_count() == 0


def run_loop(ms: int) -> None:
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def test_a_little_is_swept_in_time_and_then_it_sleeps(sweeper, monkeypatch):
    """조금만 쌓여도 정한 시간 안에 치우고, 아무 일도 없으면 타이머를 세운다. 다시 무슨 일이 있으면 또 치운다."""
    monkeypatch.setattr(sweep, "LATEST_MS", 150)
    sweeper.still[0] = True
    sweeper.now[0] += sweep.FULL_S
    for _ in range(2):
        one = Knot()
        gone = weakref.ref(one)
        del one
        for _ in range(3):                                                  # 무슨 일이 있었다
            qt_events()
        assert gone() is not None and sweeper.timer.isActive()
        until = time.monotonic() + 10
        while gone() is not None and time.monotonic() < until:
            run_loop(50)
        assert gone() is None
        sweeper.now[0] += sweep.FULL_S
        until = time.monotonic() + 10
        while sweeper.timer.isActive() and time.monotonic() < until:
            run_loop(400)
            sweeper.now[0] += sweep.FULL_S


def test_it_does_not_wake_the_loop_when_nothing_happens(sweeper, monkeypatch):
    monkeypatch.setattr(sweep, "LATEST_MS", 40)
    monkeypatch.setattr(sweep, "EVERY_MS", 40)
    monkeypatch.setattr(sweep, "FULL_S", 0.0)
    sweeper.still[0] = True
    sweeper.now[0] += 1000
    run_loop(1000)
    assert 1 <= len(sweeper.seen) <= 3, sweeper.seen                        # 시작할 때의 일로 한 번 치우고 잠든다. 40밀리초마다 보았으면 25번이다


# 앱에서


def test_the_first_and_longest_one_is_done_before_the_window(home, monkeypatch):  # noqa: F811
    """켜며 만든 것을 처음 보는 일은 창이 뜨기 전에 끝나 있다."""
    knot, seen = Knot(), []
    gone = weakref.ref(knot)
    del knot
    real = app.SearchWindow.summon
    monkeypatch.setattr(app.SearchWindow, "summon", lambda self, *a: (seen.append(gone() is None), real(self, *a))[1])
    made = home.start(start_in_tray=False)
    assert gone() is None and (not seen or all(seen))
    assert gc.get_count()[0] < 50_000 and made.sweeper._full_from > time.monotonic() + sweep.FULL_S - 60


def test_when_the_screen_may_pause(home, monkeypatch):  # noqa: F811
    """재생하는 동안, 그리고 창이 보이고 방금까지 손댔으면 쉬는 때가 아니다."""
    made, away = home.start(), [0.0]
    monkeypatch.setattr(app, "untouched", lambda: away[0])
    made.qt = type("Screen", (), {"topLevelWidgets": staticmethod(lambda: [made.window, made.preferences])})()
    try:
        made.window.show()
        assert not made._at_rest()
        away[0] = app.STILL
        assert made._at_rest()
        made.window.preview.media.play_button.show_playing(True)
        assert not made._at_rest()
        made.window.preview.media.play_button.show_playing(False)
        away[0] = 0.0
        made.window.hide()
        assert made._at_rest()
        made.preferences.show()
        assert not made._at_rest()
        made.preferences.hide()
    finally:
        made.qt = home.qt
    assert sweep.untouched() >= 0


def holding(base: Path):
    """다른 스레드에서 연 색인과 파일을 쥔 채 버려진 것. 한 번 살아남아 새것도 아니다."""
    made = []

    def work():
        db = sqlite3.connect(base / "index.sqlite", check_same_thread=False)
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM files").fetchone()
        made.append(Knot(db, open(base / "names.sqlite", "rb")))

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    gc.collect()
    return weakref.ref(made.pop())


def test_what_was_thrown_away_does_not_stop_erasing_everything(home, monkeypatch):  # noqa: F811
    made = home.start(("keep", "go"))
    home.index(made)
    alive, tries, real = holding(home.base), [], erase.carry_out
    monkeypatch.setattr(erase, "carry_out", lambda base: (tries.append(alive() is None), real(base, tries=10))[1])
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 20)
    assert tries == [True]                                                  # 한 번에 다 지웠다
    assert set(home.files()) <= {"app.log", "settings.json"}


def test_what_a_thread_let_go_late_is_swept_before_trying_again(home, monkeypatch):  # noqa: F811
    made = home.start(("keep", "go"))
    home.index(made)
    seen, late, real = [], [], erase.carry_out

    def carry_out(base):
        if not seen:
            seen.append("left")
            late.append(holding(base))
            return erase.Outcome([erase.Left("index.sqlite", erase.BUSY)])
        seen.append(late[0]() is None)
        return real(base, tries=10)

    monkeypatch.setattr(erase, "carry_out", carry_out)
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 20)
    assert seen == ["left", True]


@pytest.mark.parametrize("how", ["closed", "window"])
def test_what_was_thrown_away_is_swept_before_a_folder_is_erased(home, monkeypatch, how):  # noqa: F811
    """폴더를 뺄 때. 설정 창에서 뺐으면 그 창을 닫을 때 지운다."""
    made = home.start(("keep", "go"))
    home.index(made)
    alive, seen, real = holding(home.base), [], made.indexing.narrow
    monkeypatch.setattr(made.indexing, "narrow", lambda: (seen.append(alive() is None), real())[1])
    if how == "window":
        made.preferences.show()
    made._save_folders([str(home.root / "keep")])
    if how == "window":
        assert seen == []
        made.preferences.hide()
    assert seen and all(seen)
    assert wait_for(lambda: home.gone(home.rare["go"]), 25)


def test_quitting_stops_everything_first_and_then_sweeps(home, monkeypatch):  # noqa: F811
    """치우는 동안 엔진에 더 보내지 않게 멈추라는 신호가 먼저이고, 스레드들이 끝나며 파일을 지우기 전에 치운다."""
    made = home.start(("keep", "go"))
    home.index(made)
    alive, seen = holding(home.base), []

    def note(name, real):
        return lambda *a: (seen.append((name, alive() is None)), real(*a))[1]

    monkeypatch.setattr(made.indexing, "begin_quit", note("stop", made.indexing.begin_quit))
    monkeypatch.setattr(made.names, "request_stop", note("stop", made.names.request_stop))
    monkeypatch.setattr(made.window, "shutdown", note("wait", made.window.shutdown))
    made.quit()
    assert seen[:3] == [("stop", False), ("stop", False), ("wait", True)] and not made.sweeper.timer.isActive()
    for _ in range(5):
        qt_events()
    assert not made.sweeper.timer.isActive()                                # 끄는 동안 다시 켜지지 않는다


# 파이썬이 저절로 치우게 둔 채로


def test_everyday_use(home, shop, monkeypatch):  # noqa: F811
    """읽기, 찾기, 미리보기, 메뉴, 설정, 받기 취소, 끄기. 아래 시험은 이것을 파이썬이 저절로 치우게 둔 프로세스에서 다시 돌린다: conftest가 저절로
    치우지 않게 해 두어, 다른 시험이 남긴 Qt 객체를 뒤쪽 스레드가 지우는 일이 여기서는 나지 않는다."""
    import shiboken6
    from PySide6.QtCore import QObject, QPoint

    how = os.environ.get("NOSEOUT_COLLECT", "")
    made = home.start(("keep", "go"))
    screen, where = threading.get_ident(), []

    def watch(phase, info):
        where.append(threading.get_ident() == screen)

    if how:
        gc.collect()
        gc.callbacks.append(watch)
        gc.set_threshold(300)
        gc.set_debug(gc.DEBUG_SAVEALL if how == "keep" else 0)
        gc.enable()
    try:
        home.index(made)
        for name in ("keep", "go"):
            made.window.show()
            made.window.box.setText(home.rare[name][0])
            assert wait_for(lambda: made.window.hits, 10)
            for _ in range(3):
                made.window.move_selection(1)
                run_loop(150)
            menu = made.window.uses.menu_for(made.window.hits[0])
            menu.popup(QPoint(5, 5))
            menu.close()
            made.window.box.clear()
            made.show_settings()
            run_loop(50)
            made.preferences.close()
            made.window.hide()
        panel = parts_panel.PartsPanel(shop.root, shop.fetch)
        for act in (shop.stall(200_000), status(404)):
            shop.acts = [act]
            panel.start("media")
            until = time.monotonic() + 20
            while panel.busy and time.monotonic() < until:
                qt_events()
                if parts.part_received(parts.PARTS["ffmpeg"], shop.root) >= 200_000:
                    panel.cancel("media")
            assert not panel.busy
            shop.hold.set()
        panel.close_down()
        panel.deleteLater()
        made.quit()
        assert made.left == []
        if how:
            assert not all(where)                # 정말 뒤쪽 스레드도 치웠다
        if how == "keep":                        # 치우지 않고 모아 둔 것에 살아 있는 Qt 객체가 없다: 어느 스레드가 치웠어도 괜찮았다
            gc.collect()
            assert sorted({type(one).__name__ for one in gc.garbage if isinstance(one, QObject) and shiboken6.isValid(one)}) == []
    finally:
        if how:
            gc.callbacks.remove(watch)
            gc.set_debug(0)
            gc.garbage.clear()
            gc.disable()


@pytest.mark.parametrize("how", ["collect", "keep"])
def test_everyday_use_while_python_collects_by_itself(tmp_path, how):
    done = subprocess.run([sys.executable, "-X", "faulthandler", "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'in'}",
                           "tests/test_sweep.py::test_everyday_use"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=170, env={**os.environ, "NOSEOUT_COLLECT": how, "PYTHONIOENCODING": "utf-8"})
    assert done.returncode == 0 and "1 passed" in done.stdout, done.stdout[-3000:] + done.stderr[-2000:]


def test_the_tests_do_not_run_when_something_cannot_be_loaded(tmp_path):
    """conftest의 보호(클립보드, 새 버전 확인, 시작 프로그램)를 걸지 못했으면 시험을 그냥 돌리지 않는다."""
    (tmp_path / "broken_one.py").write_text("import sys\nsys.modules['noseout.updates'] = None\n", encoding="utf-8")
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "broken_one", "-p", "no:cacheprovider", f"--basetemp={tmp_path / 'in'}",
                           "tests/test_image_sizing.py"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                          env={**os.environ, "PYTHONPATH": str(tmp_path), "PYTHONIOENCODING": "utf-8"})
    assert done.returncode != 0 and "noseout.updates" in done.stdout + done.stderr and " passed" not in done.stdout
