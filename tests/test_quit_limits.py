"""앱 끄기: 다른 스레드가 돌아오지 않아도 정해 둔 시간까지만 기다린다 (엔진 없이)."""

import json
import threading
import time

import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, prefs, services  # noqa: E402
from test_speech_app import wait_for  # noqa: E402

THREADS = {"search": "search", "capture": "captures", "names": "names", "name search": "name_search", "stats": "stats_service", "index": "indexing"}


@pytest.fixture
def made(tmp_path, monkeypatch):
    monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("준비됨"))
    monkeypatch.setattr(app, "check_folder", lambda path: None)
    (tmp_path / "chosen").mkdir()
    (tmp_path / "chosen" / "메모.txt").write_text("메모", encoding="utf-8")
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "settings.json").write_text(json.dumps({"folders": [str(tmp_path / "chosen")], "watch": False}), encoding="utf-8")
    application = app.App(QApplication.instance() or QApplication([]), tmp_path / "home", register_hotkey=False, setup=False,
                          startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    application.start()
    yield application
    application.quit()


def hold(service, release: threading.Event) -> None:
    """서비스의 스레드가 돌아오지 않는 일을 하게 한다."""
    started = threading.Event()

    def work():
        started.set()
        release.wait(20)
    QTimer.singleShot(0, service, work)          # 서비스의 스레드에서 부른다
    assert wait_for(started.is_set)


@pytest.mark.parametrize("name", THREADS)
def test_quitting_does_not_wait_forever_for_a_busy_thread(made, monkeypatch, name):
    monkeypatch.setattr(app, "QUIT_SECONDS", 1.0, raising=False)
    release = threading.Event()
    hold(getattr(made, THREADS[name]), release)
    made.window.show()
    hidden = []
    real = made.window.shutdown
    monkeypatch.setattr(made.window, "shutdown", lambda *a: (hidden.append(not made.window.isVisible() and not made.preferences.isVisible()), real(*a))[1])
    started = time.monotonic()
    try:
        made.quit()
        assert time.monotonic() - started < 8
        assert made.left == [name] and hidden == [True]
    finally:
        release.set()
    threads = (made.search_thread, made.capture_thread, made.name_thread, made.name_search_thread, made.stats_thread, made.index_thread)
    assert wait_for(lambda: not any(thread.isRunning() for thread in threads))


def test_everything_is_closed_in_its_own_thread_when_quitting(made, monkeypatch):
    closed = {}
    assert wait_for(lambda: made.names.index is not None)
    for service in (made.search, made.captures, made.names, made.name_search):
        for what in ("store", "index"):
            held = getattr(service, what, None)
            if held is not None:
                real = held.close
                monkeypatch.setattr(held, "close", lambda real=real, service=service: (closed.update({service: threading.get_ident()}), real()))
    made.quit()
    assert made.left == [] and made.names.index is None and made.name_search.index is None and made.search.store is None
    assert made.names in closed and threading.get_ident() not in closed.values()


class Stuck:
    """닫는 잠금을 다른 스레드가 쥐고 놓지 않는 엔진."""

    def __init__(self, release: threading.Event):
        self._release, self._close_lock = release, threading.Lock()
        self._close_lock.acquire()

    def close(self) -> None:
        self._release.wait(20)


@pytest.mark.parametrize("where", ["search", "capture", "speech", "index", "note", "all"])
def test_the_limit_counts_from_the_moment_of_quitting_whatever_is_stuck(made, monkeypatch, where):
    """엔진을 닫는 잠금과 프로세스를 기다리는 것도 그 시간 안이다. 화면 스레드에서 기다리면 한도를 재기도 전에 멈춘다."""
    monkeypatch.setattr(app, "QUIT_SECONDS", 2.0)
    release = threading.Event()
    stuck = Stuck(release)
    everything = where == "all"
    if where == "search" or everything:
        made.search.embedder = stuck
    if where == "capture" or everything:
        made.captures._engine = stuck
    if where == "speech" or everything:
        monkeypatch.setattr(made.indexing, "_transcriber", type("Busy", (), {"interrupt": stuck.close})())
    if where == "note" or everything:
        monkeypatch.setattr(made.indexing.note, "hold", stuck.close)
    if where == "index" or everything:
        hold(made.indexing, release)
        made.indexing._embedder = stuck
        monkeypatch.setattr(type(made.indexing), "running", property(lambda self: not release.is_set()), raising=False)
    if everything:
        for name in ("search", "captures", "names", "name_search", "stats_service"):
            hold(getattr(made, name), release)
        made.preferences.parts.thread_.start()
        hold(made.preferences.parts.receiver, release)
    made.window.show()
    started = time.monotonic()
    try:
        made.quit()
        assert time.monotonic() - started < 2.4
        assert made.left and not made.window.isVisible()
    finally:
        release.set()
        made.search.embedder = made.indexing._embedder = None
    threads = (made.search_thread, made.capture_thread, made.name_thread, made.name_search_thread, made.stats_thread, made.index_thread,
               made.preferences.parts.thread_)
    assert wait_for(lambda: not any(thread.isRunning() for thread in threads))


def test_the_process_is_ended_when_quitting_itself_is_stuck(made, monkeypatch):
    """끄는 일이나 파이썬이 끝나는 일이 화면 스레드에서 멈춰 있어도 정해 둔 시간에 끝난다."""
    monkeypatch.setattr(app, "QUIT_SECONDS", 0.5)
    ended, started = [], time.monotonic()
    made.end_process = lambda: ended.append(time.monotonic() - started)
    monkeypatch.setattr(made.watch, "shutdown", lambda *a: time.sleep(1.2))
    made.quit()
    assert len(ended) == 1 and 0.4 < ended[0] < 1.0


@pytest.mark.parametrize("left", [[], ["search"]])
def test_the_process_ends_even_if_a_thread_does_not(monkeypatch, tmp_path, left):
    """파이썬은 끝날 때 남은 스레드를 기다린다. 돌아오지 않는 것이 있으면 바로 끝낸다."""
    ended = []

    class Fake:
        def __init__(self, *a, **_options):
            self.left = []

        def start(self):
            assert self.end_process is app._end_process

        def quit(self):
            self.left = left

    class Qt_:
        def __init__(self, *a):
            pass

        def __getattr__(self, name):
            return lambda *a: 0
    monkeypatch.setattr(app, "App", Fake)
    monkeypatch.setattr(app, "QApplication", Qt_)
    monkeypatch.setattr(app, "home", lambda: tmp_path)
    monkeypatch.setattr(app, "setup_logging", lambda base: None)
    monkeypatch.setattr(app, "install_korean", lambda qt: True)
    monkeypatch.setattr(app.logging, "shutdown", lambda: None)
    monkeypatch.setattr(app.os, "_exit", ended.append)
    assert app.main() == 0
    assert ended == ([0] if left else [])
    assert not (tmp_path / "app.lock").exists()


def test_an_engine_being_woken_does_not_hold_the_app(made, monkeypatch):
    """쉬던 검색 엔진을 켜는 도중에 끈다. 켜는 일이 돌아오지 않아도 정해 둔 시간이 지나면 끝낸다."""
    monkeypatch.setattr(app, "QUIT_SECONDS", 1.0)
    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(services.engine, "launch", lambda *_: (started.set(), release.wait(20), 1 / 0))
    made.search.resting = True
    made.search_wake.emit()
    assert wait_for(started.is_set)
    began = time.monotonic()
    try:
        made.quit()
        assert time.monotonic() - began < 8 and made.left == ["search"]
    finally:
        release.set()
    assert wait_for(lambda: not made.search_thread.isRunning())


def test_nothing_keeps_ticking_after_quitting(made):
    def ticking():
        return [timer for timer in made.findChildren(QTimer) if timer.isActive() and not timer.isSingleShot()]

    made._rest_timer.start()
    assert ticking()
    made.quit()
    assert ticking() == []
