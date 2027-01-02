"""장치를 재거나, 답을 확인하거나, CPU로 다시 하거나, 엔진을 바꾸는 중에 앱을 끈다 (가짜 그래픽카드와 가짜 엔진).
어느 단계든 곧 끝나고, 띄운 엔진이 남지 않고, 읽던 파일 탓으로 적히지 않아야 한다."""

import os
import subprocess
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
import requests  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)

from noseout import app, devices, engine, prefs, services  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_devices import LOST, NVIDIA, PC, RADEON, Engine, pc, settled  # noqa: E402,F401
from test_engine_private import ROADS, quit_as_the_app_does  # noqa: E402
from test_index_isolation import states  # noqa: E402
from test_review_fixes import LONG, folder_with  # noqa: E402
from test_settings import qt, wait_for  # noqa: E402,F401

SOON = 5.0             # 어느 단계도 이보다 오래 붙잡지 않는다(초). 엔진이 켜지거나 답하는 데는 몇 분이 걸려도


class Slow(Engine):
    """정해 둔 때에 켜지지도 답하지도 않는 엔진. 진짜처럼, 켜지는 동안은 should_stop을 보고 답을 기다리는 동안은 닫아야 풀린다."""

    def __init__(self, pc, config, should_stop):
        self.gone = threading.Event()
        held = pc.turn("start", config.device)
        super().__init__(pc, config, None if held else should_stop)
        if held:
            until = time.monotonic() + 20
            while not (should_stop and should_stop()):
                assert time.monotonic() < until, "켜지는 동안 끄는 것을 모른다"
                time.sleep(0.05)
            self.close()
            raise RuntimeError("llama-server startup stopped")

    def _answer(self, kind, content, vector):
        if self.pc.turn("answer", self.device):
            assert self.gone.wait(20), "답을 기다리는 동안 닫아 주지 않는다"
            raise requests.ConnectionError("connection reset")
        return super()._answer(kind, content, vector)

    def close(self):
        super().close()
        self.gone.set()


@pytest.fixture
def slow(pc, monkeypatch):  # noqa: F811
    """`slow.at(무엇, 장치, 몇째)`: 그때 멈춘다. `slow.held`: 멈췄다."""
    pc.held, plan = threading.Event(), []

    def turn(what, device):
        if plan and plan[0][:2] == [what, device]:
            plan[0][2] -= 1
            if plan[0][2] == 0:
                plan.clear()
                pc.held.set()
                return True
        return False

    def at(what, device, nth=1):
        plan[:] = [[what, device, nth]]

    pc.turn, pc.at = turn, at
    monkeypatch.setattr(engine, "Embedder", lambda config=None, startup_timeout=600, should_stop=None: Slow(pc, config or engine.ServerConfig(), should_stop))
    return pc


def ended(slow, work, stop) -> float:
    """`work`를 옆에서 하다가 멈춘 자리에서 끈다: 끝날 때까지 걸린 시간."""
    def run():
        try:
            work()
        except (RuntimeError, requests.RequestException) as error:       # 끄느라 그만둔 것이다
            problems.append(error)

    problems = []
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert slow.held.wait(10)
    started = time.monotonic()
    stop()
    thread.join(20)
    assert not thread.is_alive() and not slow.open()
    return time.monotonic() - started


# 멈추는 자리: 정해 두었는가, PC의 그래픽카드, (무엇을, 어느 장치에서, 몇째)
LAUNCHING = {
    "starting the card": (True, RADEON, ("start", "Vulkan0")), "checking the card": (True, RADEON, ("answer", "Vulkan0")),
    "starting cuda": (True, NVIDIA, ("start", "")), "checking cuda": (True, NVIDIA, ("answer", "")),
    "starting the cpu after a card that did not start": (True, RADEON, ("start", "none")),
    "asking the cpu after a wrong answer": (True, RADEON, ("answer", "none")),
}


@pytest.mark.parametrize("stage", LAUNCHING)
@pytest.mark.parametrize("name", ["index", "capture", "dictation", "search"])
def test_quitting_while_an_engine_is_being_made_ready(slow, qt, tmp_path, monkeypatch, name, stage):  # noqa: F811
    """글만 쓰는 엔진(찾기, 받아쓰기)은 Vulkan을 쓰지 않으므로 CUDA에서만 본다."""
    decided, card, where = LAUNCHING[stage]
    if name in ("dictation", "search") and card is RADEON:
        card, where = NVIDIA, (where[0], where[1].replace("Vulkan0", ""))
    slow.cards = [card]
    monkeypatch.setattr(engine, "chooser", settled(tmp_path) if decided else devices.Chooser(tmp_path))
    engine.chooser._confirmed = ""                     # 드라이버를 바꾼 뒤처럼 답을 다시 확인한다
    if "did not start" in stage:
        slow.broken = {card.device if card is RADEON else "": RuntimeError("llama-server exited with 1")}
    elif "wrong" in stage:
        slow.wrong = {card.device if card is RADEON else ""}
    slow.at(*where)
    kind, start = ROADS[name]
    made = kind(tmp_path / "index.sqlite")
    assert ended(slow, lambda: start(made), lambda: quit_as_the_app_does(made)) < SOON


MEASURING = {"starting the card": ("start", "Vulkan0"), "timing the card": ("answer", "Vulkan0", 5), "starting the cpu": ("start", "none"),
             "timing the cpu": ("answer", "none", 2)}


@pytest.mark.parametrize("stage", MEASURING)
def test_quitting_while_the_device_is_being_chosen(slow, qt, tmp_path, monkeypatch, stage):  # noqa: F811
    slow.cards, slow.speed = [RADEON], {"Vulkan0": 1.0, "none": 2.0}
    monkeypatch.setattr(engine, "chooser", devices.Chooser(tmp_path))
    slow.at(*MEASURING[stage])
    made = services.IndexService(tmp_path / "index.sqlite")
    assert ended(slow, made.settle_device, lambda: quit_as_the_app_does(made)) < SOON
    assert not engine.chooser.choice.way and not (tmp_path / devices.FILE).exists()       # 재다 만 것을 적지 않는다


def test_quitting_while_the_cards_are_being_listed(slow, qt, tmp_path, monkeypatch):  # noqa: F811
    """드라이버가 답하지 않는다. 물어보던 프로그램도 끝낸다."""
    class Asking:
        stdout, killed = None, False

        def communicate(self, timeout=None):
            slow.held.set()
            if not self.killed:
                time.sleep(timeout)
                raise subprocess.TimeoutExpired("list", timeout)
            return b"", None

        def kill(self):
            self.killed = True

    asking = Asking()
    monkeypatch.setattr(devices, "cards", LISTING)
    monkeypatch.setattr(devices, "time", time)
    monkeypatch.setattr(engine, "start", lambda *_: (asking, None))
    monkeypatch.setattr(engine, "chooser", devices.Chooser(tmp_path))
    made = services.IndexService(tmp_path / "index.sqlite")
    assert ended(slow, made.settle_device, lambda: quit_as_the_app_does(made)) < SOON and asking.killed


LISTING = devices.cards          # pc가 가짜로 바꾸기 전의 것


# 앱째로


@pytest.fixture
def opened(slow, qt, tmp_path, monkeypatch):  # noqa: F811
    made = []
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    monkeypatch.setattr(app, "check_folder", lambda path: None)
    monkeypatch.setattr(app.App, "choose_device", True)

    def make(texts):
        root, home = folder_with(tmp_path, texts), tmp_path / "home"
        app.Settings(folders=[str(root)], watch=False).save(home / "settings.json")
        made.append(app.App(qt, home, register_hotkey=False, setup=False, startup=prefs.Startup(prefs.MemoryRun(), exe="")))
        return made[-1], str(root)

    yield make
    for application in made:
        application.quit()


def unblamed(home) -> dict:
    """적힌 상태들. 읽던 파일 탓으로 적힌 것이 없는지도 본다."""
    assert not (home / "index.sqlite.reading").exists()
    with IndexStore(home / "index.sqlite") as store:
        assert not store.db.execute("SELECT 1 FROM files WHERE info LIKE '%cut%' OR state = 'failed'").fetchone()
        return states(store)


def quit_when_held(slow, application) -> float:
    assert wait_for(slow.held.is_set, 20)
    started = time.monotonic()
    application.quit()
    took = time.monotonic() - started
    assert application.left == [] and not slow.open() and not application.index_thread.isRunning() and engine.chooser is None
    return took


def test_closing_the_app_while_it_measures(slow, opened):
    """처음 켠 앱: 창이 뜨고 뒤에서 재는 중이다."""
    slow.cards = [RADEON]
    slow.at("answer", "Vulkan0", 2)
    application, _ = opened({"a.txt": LONG})
    application.start()
    assert quit_when_held(slow, application) < SOON


@pytest.mark.parametrize("stage", ["reading", "starting the cpu", "reading again", "choosing again", "changing to the cpu"])
def test_closing_the_app_while_a_file_is_read(slow, opened, tmp_path, stage):
    """읽는 중, 그래픽카드가 죽어 CPU를 띄우는 중, CPU로 다시 하는 중, 사용자가 장치를 바꿔 다시 재는 중."""
    slow.cards = [RADEON]
    application, root = opened({"a.txt": LONG, "b.txt": LONG * 2})
    application.start()
    assert wait_for(lambda: engine.chooser.choice.way == "vulkan" and not engine.chooser.settling, 20)
    asked = []

    def fails(device, kind, content):
        if device == "Vulkan0" and LONG[:20] in str(content):
            asked.append(content)
            if stage in ("starting the cpu", "reading again"):
                slow.at(*(("start", "none") if stage == "starting the cpu" else ("answer", "none")))
                return LOST
            if len(asked) == 1:
                if stage == "reading":
                    slow.at("answer", "Vulkan0")
                elif stage == "choosing again":
                    engine.chooser.choice = devices.Choice()
                    engine.chooser.turn += 1
                    slow.at("answer", "Vulkan0")
                else:
                    engine.chooser.only_cpu = True
                    slow.at("start", "none")
        return None

    slow.fails = fails
    application.start_indexing([root])
    assert quit_when_held(slow, application) < 3 + SOON            # 이미 보낸 것의 답은 3초까지 기다린다
    found = unblamed(tmp_path / "home")
    assert "pending" in found.values() and set(found.values()) <= {"pending", "done"}


def test_a_driver_that_never_lets_go_does_not_hold_the_app(slow, opened, monkeypatch):
    """닫아도 돌아오지 않는 드라이버. 정해 둔 시간에 끝내고, 재는 중이었을 뿐이므로 어느 파일의 탓도 아니다."""
    monkeypatch.setattr(app, "QUIT_SECONDS", 2.0)
    release = threading.Event()
    slow.cards = [RADEON]
    slow.at("answer", "Vulkan0", 2)
    monkeypatch.setattr(Slow, "close", lambda self: (Engine.close(self), release.wait(15), self.gone.set()))
    application, _ = opened({"a.txt": LONG})
    application.start()
    assert wait_for(slow.held.is_set, 20)
    started = time.monotonic()
    try:
        application.quit()
        assert time.monotonic() - started < 2.5 and application.left == ["index"]
    finally:
        release.set()
    assert wait_for(lambda: not application.index_thread.isRunning())
    assert not (application.base / "index.sqlite.reading").exists()
