"""엔진을 돌릴 장치 고르기와, 그래픽카드에 문제가 생겼을 때 CPU로 잇기 (가짜 그래픽카드와 가짜 엔진)."""

import json
import os
import subprocess
import threading
from dataclasses import asdict, replace
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402

from conftest import requires_engine  # noqa: E402
from noseout import devices, engine, services  # noqa: E402
from noseout.devices import Card, Choice, Chooser, Seen  # noqa: E402
from noseout.engine import InputRejected  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_engine_loss import pictures  # noqa: E402
from test_index_isolation import states  # noqa: E402
from test_review_fixes import LONG, folder_with  # noqa: E402

RIGHT = {name: np.asarray(vector, np.float32) for name, vector in json.loads(devices.CHECK.read_text(encoding="utf-8")).items()}
LOST = requests.ConnectionError("connection reset")
REFUSED = InputRejected("engine rejected this input (HTTP 500)")
NVIDIA = Card("CUDA0", "GeForce RTX 9999", 11000)
RADEON = Card("Vulkan0", "AMD Radeon RX 9999", 15000)
ARC = Card("Vulkan1", "Intel(R) Arc(TM) A999", 7000)
INSIDE = Card("Vulkan0", "Intel(R) Iris(R) Xe Graphics", 8000, shared=True)


class PC:
    """가짜 PC. `cards`: 꽂힌 그래픽카드, `speed`: 장치마다 요청 하나에 걸리는 시간(초), `broken`: 켜지지 않는 장치, `wrong`: 틀린 답을 내는 장치,
    `fails(device, kind, content)`: 오류를 돌려주면 그 요청에서 낸다(연결 오류면 엔진도 죽는다). 장치 ""는 지금까지의 명령 그대로다."""

    def __init__(self):
        self.cards, self.speed, self.broken, self.wrong = [], {}, {}, set()
        self.fails = lambda device, kind, content: None
        self.on_start = lambda device: None
        self.engines, self.now, self.mark, self.memory, self.lists = [], 1000.0, "pc", 16000, 0

    def started(self):
        """띄운 엔진들의 (장치, 그림까지인가)."""
        return [(e.device, e.pictures) for e in self.engines]

    def open(self):
        return [e.device for e in self.engines if not e.closed]

    def embedder(self, config=None, startup_timeout=600, should_stop=None):
        return Engine(self, config or engine.ServerConfig(), should_stop)

    def list(self, should_stop=None):
        self.lists += 1
        return list(self.cards)


class Engine:
    cancelled = staticmethod(lambda: False)

    def __init__(self, pc, config, should_stop):
        self.pc, self.device, self.pictures = pc, config.device, config.media_model is not None
        self.closed = self.dead = False
        pc.engines.append(self)
        pc.on_start(self.device)
        error = RuntimeError("llama-server startup stopped") if should_stop and should_stop() else pc.broken.get(self.device)
        if error:
            self.closed = True
            raise error

    process = property(lambda self: self)

    def poll(self):
        return 1 if self.dead or self.closed else None

    def _answer(self, kind, content, vector):
        if self.closed or self.cancelled():
            raise requests.ConnectionError("the engine was closed")
        self.pc.now += self.pc.speed.get(self.device, 0.01)
        error = LOST if self.dead else self.pc.fails(self.device, kind, content)
        if error:
            self.dead = self.dead or not isinstance(error, InputRejected)
            raise type(error)(*error.args)
        return -vector if self.device in self.pc.wrong else vector

    def tokens(self, text):
        return [len(text)]

    def embed_texts(self, texts):
        return np.stack([self._answer("text", text, RIGHT["text"]) for text in texts])

    def embed_image(self, source, budget=280):
        return self._answer("image", source, RIGHT["picture"])

    def embed_audio(self, path):
        return self._answer("audio", path, RIGHT["sound"])

    def _media(self, data, probe):
        return self._answer("audio", data, RIGHT["sound"])

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def pc(monkeypatch):
    pc = PC()
    monkeypatch.setattr(engine, "Embedder", pc.embedder)
    monkeypatch.setattr(devices, "cards", pc.list)
    monkeypatch.setattr(devices, "fingerprint", lambda: pc.mark)
    monkeypatch.setattr(devices, "nvidia_driver", lambda: any(c.cuda for c in pc.cards))
    monkeypatch.setattr(devices, "_free_memory", lambda: pc.memory)
    monkeypatch.setattr(devices, "time", SimpleNamespace(monotonic=lambda: pc.now, perf_counter=lambda: pc.now))
    return pc


def settled(folder, **options):
    chooser = Chooser(folder, **options)
    chooser.settle()
    return chooser


def saved(folder):
    return json.loads((folder / devices.FILE).read_text(encoding="utf-8"))


# 그래픽카드 목록


LISTED = """\
ggml_vulkan: Found 2 Vulkan devices:
ggml_vulkan: 0 = AMD Radeon(TM) Graphics (AMD proprietary driver) | uma: 1 | fp16: 1 | bf16: 0 | warp size: 64 | matrix cores: none
ggml_vulkan: 1 = NVIDIA GeForce RTX 4070 SUPER (NVIDIA) | uma: 0 | fp16: 1 | bf16: 1 | warp size: 32 | matrix cores: NV_coopmat2v
load_backend: loaded Vulkan backend from somewhere
Available devices:
  CUDA0: NVIDIA GeForce RTX 4070 SUPER (11997 MiB, 11229 MiB free)
  Vulkan0: AMD Radeon(TM) Graphics (32000 MiB, 30100 MiB free)
  Vulkan1: NVIDIA GeForce RTX 4070 SUPER (11997 MiB, 11000 MiB free)
"""


def test_list_is_read():
    assert devices.parse_cards(LISTED.replace("\n", "\r\n")) == devices.parse_cards(LISTED) == [
        Card("CUDA0", "NVIDIA GeForce RTX 4070 SUPER", 11229), Card("Vulkan0", "AMD Radeon(TM) Graphics", 30100, True),
        Card("Vulkan1", "NVIDIA GeForce RTX 4070 SUPER", 11000)]


@pytest.mark.parametrize("text", ["", "Available devices:\n  (none)\n", "error: unknown argument", "\0\ufffd" * 50,
                                  "  Vulkan0: no memory written\n"])
def test_list_without_cards(text):
    assert devices.parse_cards(text) == []


@pytest.mark.parametrize("title, driver", [("Microsoft Direct3D12 (AMD Radeon)", "Dozen"), ("llvmpipe (LLVM 19, 256 bits)", "llvmpipe"),
                                           ("SwiftShader Device (Subzero)", "SwiftShader"), ("Microsoft Basic Render Driver", "Dozen")])
def test_pretended_cards_are_not_cards(title, driver):
    assert devices.parse_cards(f"ggml_vulkan: 0 = {title} ({driver}) | uma: 0 | fp16: 1\n  Vulkan0: {title} (9000 MiB, 9000 MiB free)\n") == []


def test_engine_that_cannot_list(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "SERVER_EXE", tmp_path / "missing.exe")
    assert devices.cards() == []


@pytest.mark.skipif(os.name != "nt", reason="Windows 실행 파일")
def test_listing_that_hangs_is_given_up(monkeypatch):
    started, real = [], subprocess.Popen

    def hangs(args, **options):
        import sys

        started.append(real([sys.executable, "-c", "import time; time.sleep(60)"], **{**options, "cwd": None}))
        return started[-1]

    monkeypatch.setattr(devices.subprocess, "Popen", hangs)
    monkeypatch.setattr(devices, "LIST_SECONDS", 0.3)
    assert devices.cards() == [] and started[0].poll() is not None
    monkeypatch.setattr(devices, "LIST_SECONDS", 60)
    assert devices.cards(lambda: True) == [] and started[1].poll() is not None      # 앱을 끄는 중


# 정하기


def test_cuda_is_used_as_before(pc, tmp_path):
    """NVIDIA에서는 Vulkan이 더 빠르게 나와도 재지 않는다. 띄우는 명령과 환경도 전과 같다."""
    pc.cards = [NVIDIA, replace(RADEON, title=NVIDIA.title)]
    chooser = settled(tmp_path)
    assert pc.started() == [("", True)] and not pc.open()
    assert chooser.choice.way == "cuda" and chooser.said() == "그래픽카드(GeForce RTX 9999)로 읽습니다."
    with chooser.launch(True) as running, chooser.launch(False) as searching:
        assert pc.started()[1:] == [("", True), ("", False)]
        assert running.on_card and searching.on_card and pc.lists == 1


def test_command_of_the_cuda_engine_is_unchanged(monkeypatch):
    """devices를 거쳐도 argv와 환경 변수는 장치 고르기가 없을 때와 같다."""
    seen = []

    class Stop(Exception):
        pass

    def popen(args, **options):
        seen.append((args, options["env"]))
        raise Stop

    monkeypatch.setattr(engine, "_free_port", lambda: 1)
    monkeypatch.setattr(engine.secrets, "token_hex", lambda size: "k" * size * 2)       # 띄울 때마다 새로 만드는 것
    monkeypatch.setattr(engine.Path, "exists", lambda self: True)
    monkeypatch.setattr(engine.subprocess, "Popen", popen)
    for config in (devices._config(True), engine.ServerConfig(), devices._config(False), engine.ServerConfig(media_model=None)):
        with pytest.raises(Stop):
            engine.Embedder(config)
    assert seen[0] == seen[1] and seen[2] == seen[3] and "--device" not in seen[0][0]
    assert "GGML_BACKEND_PATH" not in seen[0][1] or "GGML_BACKEND_PATH" in os.environ
    with pytest.raises(Stop):
        engine.Embedder(devices._config(True, "Vulkan1"))
    args, env = seen[-1]
    at = args.index("--device")
    assert args[:at] + args[at + 2:] == seen[0][0] and args[at + 1] == "Vulkan1"
    assert env["CUDA_VISIBLE_DEVICES"] == "-1" and env["GGML_BACKEND_PATH"] == str(engine.VULKAN_DLL)
    with pytest.raises(Stop):
        engine.Embedder(devices._config(True, "none"))
    assert seen[-1][1]["CUDA_VISIBLE_DEVICES"] == "-1" and "GGML_BACKEND_PATH" not in set(seen[-1][1]) - set(os.environ)


def test_radeon_reads_and_the_cpu_searches(pc, tmp_path):
    pc.cards, pc.speed = [RADEON], {"none": 3.0}
    chooser = settled(tmp_path)
    assert pc.started() == [("Vulkan0", True)]                    # 외장 하나뿐이고 충분히 빠르면 CPU와 견주지 않는다
    assert (chooser.choice.way, chooser.choice.title) == ("vulkan", RADEON.title) and chooser.text_seconds > 0
    with chooser.launch(True) as running, chooser.launch(False) as searching:
        assert running.on_card and not searching.on_card and pc.started()[1:] == [("Vulkan0", True), ("none", False)]


@pytest.mark.parametrize("card, cpu, spent, way", [
    (RADEON, 1.0, 0.9, "vulkan"), (RADEON, 1.0, 1.1, "cpu"),
    (INSIDE, 1.0, 0.6, "vulkan"), (INSIDE, 1.0, 0.7, "cpu")])
def test_slow_card_is_compared_with_the_cpu(pc, tmp_path, card, cpu, spent, way):
    """외장은 CPU보다 빠르면, 내장은 1.5배 넘게 빠르면 쓴다."""
    pc.cards, pc.speed = [card], {"Vulkan0": spent, "none": cpu}
    chooser = settled(tmp_path)
    assert chooser.choice.way == way and pc.started() == [("Vulkan0", True), ("none", True)] and not pc.open()
    if way == "cpu":
        assert "낫습니다" in chooser.said() and ("내장 그래픽(" in chooser.said()) == card.shared and chooser.text_seconds == 0


def test_card_that_was_busy_is_measured_again(pc, tmp_path):
    """처음 잴 때 게임이 그래픽카드를 다 쓰고 있었다. 세 번 느렸을 때만 느린 카드로 기억한다."""
    pc.cards, pc.speed = [RADEON], {"Vulkan0": 3.0, "none": 1.0}
    assert [settled(tmp_path).choice.lasting for _ in range(3)] == [False, False, True]
    engines = len(pc.engines)
    assert settled(tmp_path).choice.why == "slow" and len(pc.engines) == engines
    pc.mark, pc.speed = "new driver", {"Vulkan0": 3.0, "none": 1.0}
    assert settled(tmp_path).choice.tries == 1
    pc.speed["Vulkan0"] = 0.01
    assert settled(tmp_path).choice.way == "vulkan"


def test_faster_of_two_cards(pc, tmp_path):
    pc.cards, pc.speed = [replace(INSIDE, device="Vulkan0"), replace(RADEON, device="Vulkan2"), ARC], {"Vulkan2": 0.9, "Vulkan1": 0.5, "Vulkan0": 0.7, "none": 5}
    chooser = settled(tmp_path)
    assert chooser.choice.title == ARC.title
    assert [device for device, _ in pc.started()] == ["Vulkan2", "Vulkan1", "Vulkan0", "none"]      # 외장, 메모리가 많은 것부터


def test_old_nvidia_card_goes_by_vulkan(pc, tmp_path):
    """드라이버는 있지만 이 CUDA로는 돌지 않는 카드."""
    pc.cards, pc.broken = [NVIDIA, replace(RADEON, title=NVIDIA.title)], {"": RuntimeError("llama-server exited with 1")}
    chooser = settled(tmp_path)
    assert chooser.choice.way == "vulkan" and not chooser.choice.lasting       # 그때만의 일일 수 있다: 다음에 CUDA를 다시 해 본다
    for _ in range(2):
        chooser = settled(tmp_path)
    assert chooser.choice.lasting and chooser.choice.tries == 3
    before = len(pc.engines)
    assert settled(tmp_path).choice.way == "vulkan" and len(pc.engines) == before


def test_wrong_answers_are_never_used(pc, tmp_path):
    pc.cards, pc.wrong, pc.speed = [RADEON, ARC], {"Vulkan0"}, {"none": 1.0}
    assert settled(tmp_path).choice.title == ARC.title
    pc.wrong, pc.mark = {"Vulkan0", "Vulkan1"}, "new"
    chooser = settled(tmp_path)
    assert (chooser.choice.way, chooser.choice.why, chooser.choice.lasting) == ("cpu", "wrong", True) and "계산이 맞지 않습니다" in chooser.said()


@pytest.mark.parametrize("change", [lambda v: v * np.nan, lambda v: v + 0.01 * np.arange(768) / 768, lambda v: np.roll(v, 1)])
def test_check_sees_wrong_numbers(pc, change):
    running = pc.embedder()
    running.embed_image = lambda source, budget=280: change(RIGHT["picture"])
    with pytest.raises(devices.WrongAnswers):
        devices.check(running)


def test_no_card(pc, tmp_path):
    chooser = settled(tmp_path)
    assert chooser.choice.why == "none" and not pc.engines
    chooser.settle()
    assert pc.lists == 1
    with chooser.launch(True) as running:
        assert not running.on_card and pc.started() == [("none", True)]
    pc.cards = [RADEON]                                    # 원격 데스크톱에서는 보이지 않던 카드
    assert settled(tmp_path).choice.way == "vulkan"


def test_little_memory_is_looked_at_again_later(pc, tmp_path):
    pc.cards = [replace(RADEON, free=900)]
    chooser = settled(tmp_path)
    assert chooser.choice.why == "room" and not pc.engines and "메모리가 모자랍니다" in chooser.said()
    pc.cards = [RADEON]
    chooser.settle()
    assert not pc.engines                                  # 작업마다 재지는 않는다
    pc.now += devices.LONGEST_REST + 1
    chooser.settle()
    assert chooser.choice.way == "vulkan"
    pc.cards, pc.memory, pc.mark = [INSIDE], 1000, "new"   # 내장 그래픽은 PC의 메모리를 쓴다
    chooser = settled(tmp_path)
    assert chooser.choice.why == "memory" and chooser.said() == f"CPU로 읽습니다. PC의 메모리가 모자라 내장 그래픽({INSIDE.title})을 쓰지 않습니다."


def test_cuda_without_memory_is_not_given_up(pc, tmp_path):
    """게임이 그래픽 메모리를 다 쓰고 있을 때 앱을 켰다: 세 번이어도 그 카드를 포기하지 않는다."""
    pc.cards, pc.broken = [replace(NVIDIA, free=300)], {"": RuntimeError("out of memory")}
    for _ in range(4):
        chooser = settled(tmp_path)
        assert chooser.choice.why == "room" and not chooser.choice.lasting
    pc.cards, pc.broken = [NVIDIA], {}
    assert settled(tmp_path).choice.way == "cuda"


def test_missing_files_decide_nothing(pc, tmp_path):
    """모델을 아직 받지 않았다: 그래픽카드 탓이 아니다."""
    pc.cards, pc.broken = [RADEON], {"Vulkan0": FileNotFoundError(2, "engine file not found", "model")}
    chooser = settled(tmp_path)
    assert not chooser.choice.way and not (tmp_path / devices.FILE).exists() and not chooser.settling


# 기억하기


def test_choice_is_remembered(pc, tmp_path):
    pc.cards = [RADEON]
    settled(tmp_path)
    lists, engines = pc.lists, len(pc.engines)
    assert settled(tmp_path).choice.way == "vulkan" and (pc.lists, len(pc.engines)) == (lists, engines)
    pc.mark = "new driver"
    pc.cards = []
    assert settled(tmp_path).choice.why == "none"
    assert saved(tmp_path)["mark"] == "new driver"


def damaged(**changes):
    """멀쩡한 device.json에서 몇 칸만 바꾼 것. None이면 그 칸을 뺀다."""
    def made(folder):
        whole = {**saved(folder), **changes}
        return json.dumps({name: value for name, value in whole.items() if value is not None}).encode()
    return made


def damaged_card(**changes):
    def made(folder):
        whole = saved(folder)
        whole["cards"] = {key: {name: value for name, value in {**one, **changes}.items() if value is not None} for key, one in whole["cards"].items()}
        return json.dumps(whole).encode()
    return made


@pytest.mark.parametrize("raw", [
    b"", b"[]", b"{}", b"\xff\xfe", b"null", lambda _: b"[" * 20_000 + b"]" * 20_000, lambda _: b" " * (1 << 21), b'{"mark": "pc", "way": "cuda"}',
    *(damaged(**{name: None}) for name in ("mark", "way", "title", "shared", "nth", "cpu_seconds", "cards")),
    damaged(way="warp"), damaged(way="", cards={}), damaged(title=""), damaged(title="other card"), damaged(shared=0), damaged(nth=True), damaged(nth=-1), damaged(nth=3),
    damaged(cpu_seconds="3"), damaged(cpu_seconds=float("nan")), damaged(cpu_seconds=float("inf")), damaged(cards=[]), damaged(cards={"x": 1}), damaged(unknown=1),
    damaged_card(result="warp"), damaged_card(result="wrong"), damaged_card(tries=None), damaged_card(seconds=-1), damaged_card(text_seconds=[])])
def test_damaged_memory_is_decided_again(pc, tmp_path, raw):
    pc.cards = [RADEON]
    settled(tmp_path)
    (tmp_path / devices.FILE).write_bytes(raw if isinstance(raw, bytes) else raw(tmp_path))
    chooser = Chooser(tmp_path)
    assert not chooser.choice.way and chooser.said()
    chooser.settle()
    assert chooser.choice.way == "vulkan" and saved(tmp_path)["way"] == "vulkan"


def test_memory_that_cannot_be_written(pc, tmp_path, monkeypatch):
    def denied(*_args):
        raise PermissionError("read only")

    monkeypatch.setattr(devices.prefs, "atomic_write", denied)
    pc.cards = [RADEON]
    assert settled(tmp_path).choice.way == "vulkan"


def test_mark_follows_the_pc(monkeypatch, tmp_path):
    """그래픽카드, 드라이버, 함께 쓰이는 엔진 파일, 모델, 환경 변수가 바뀌면 표시가 바뀐다."""
    files = ("llama-server.exe", "ggml-cuda.dll", "ggml.dll", "llama-server-impl.dll", "vulkan.dll", "text.gguf")
    for name in files:
        (tmp_path / name).write_bytes(b"1")
    monkeypatch.setattr(engine, "TEXT_MODEL", tmp_path / "text.gguf")
    monkeypatch.setattr(engine, "SERVER_EXE", tmp_path / "llama-server.exe")
    monkeypatch.setattr(engine, "VULKAN_DLL", tmp_path / "vulkan.dll")
    monkeypatch.setattr(devices, "adapters", lambda: ["card 1.0 0"])
    monkeypatch.delenv("CUDA_VISIBLE_DEVICES", raising=False)
    marks = [devices.fingerprint()]
    assert devices.fingerprint() == marks[0]
    monkeypatch.setattr(devices, "adapters", lambda: ["card 1.1 0"])
    marks.append(devices.fingerprint())
    for name in files:
        (tmp_path / name).write_bytes(b"22")
        marks.append(devices.fingerprint())
    (tmp_path / "ggml-cuda.dll").unlink()
    marks.append(devices.fingerprint())
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    marks.append(devices.fingerprint())
    assert len(set(marks)) == 4 + len(files)


@pytest.mark.skipif(os.name != "nt", reason="Windows의 장치 목록")
def test_adapters_of_this_pc():
    found = devices.adapters()
    assert found == devices.adapters() and all(name.upper().startswith("PCI\\") and len(name.split(" ")) >= 3 for name in found)
    assert devices._free_memory() > 0


# 멈추기


def test_quitting_while_deciding(pc, tmp_path):
    pc.cards, stop = [RADEON, ARC], threading.Event()
    pc.on_start = lambda device: stop.set()
    chooser = Chooser(tmp_path)
    chooser.settle(stop.is_set)
    assert len(pc.engines) == 1 and not pc.open() and not chooser.choice.way and not (tmp_path / devices.FILE).exists()


def test_quitting_cuts_an_answer_that_is_slow(pc, tmp_path):
    """처음 쓰는 그래픽카드의 첫 답을 기다리는 사이에 앱을 끈다: 엔진을 끊어 바로 풀려난다."""
    pc.cards, stop, waited = [RADEON], threading.Event(), []

    def slow(device, kind, content):
        stop.set()
        waited.append(next(True for _ in range(100) if pc.engines[-1].closed or threading.Event().wait(0.05)))
        return LOST

    pc.fails = slow
    Chooser(tmp_path).settle(stop.is_set)
    assert waited == [True] and not pc.open()


def test_waiting_for_another_decision_can_be_given_up(pc, tmp_path):
    chooser = Chooser(tmp_path)
    with chooser._lock:
        chooser.settle(lambda: True)
    assert not chooser.choice.way


# 문제가 생겼을 때


@pytest.fixture
def radeon(pc, tmp_path):
    pc.cards = [RADEON]
    chooser = settled(tmp_path)
    pc.engines.clear()
    return chooser


def on_card(error, kinds=("text", "image", "audio")):
    """시험 입력이 아닌 것에서 그래픽카드가 낸다."""
    return lambda device, kind, content: error if device not in ("none",) and kind in kinds and content == "file" else None


@pytest.mark.parametrize("error", [LOST, REFUSED, engine.BadAnswer("not numbers")])
def test_request_goes_on_by_the_cpu(pc, radeon, error):
    pc.fails = on_card(error)
    with radeon.launch(True) as running:
        assert (running.embed_texts(["file"])[0] == RIGHT["text"]).all()
        assert pc.started() == [("Vulkan0", True), ("none", True)] and pc.open() == ["none"] and not running.on_card
        running.embed_texts(["other"])                                          # 한 번은 바로 다시 쓴다
        assert pc.open() == ["Vulkan0"] and running.on_card
        running.embed_texts(["file"])
        running.embed_texts(["other"])
        assert pc.open() == ["none"] and "문제가 있어" in radeon.said()          # 되풀이되면 쉬게 한다
        pc.now += devices.REST + 1
        running.embed_texts(["other"])
        assert pc.open() == ["Vulkan0"] and radeon.said() == "그래픽카드(AMD Radeon RX 9999)로 읽습니다."
    assert not pc.open()


def test_card_that_hangs_rests_at_once(pc, radeon):
    """답이 없는 것을 알아채는 데만 몇 분이 걸린다: 바로 다시 쓰지 않는다."""
    pc.fails = on_card(requests.ReadTimeout("the engine made no progress"))
    with radeon.launch(True) as running:
        running.embed_texts(["file"])
        running.embed_texts(["other"])
        assert pc.open() == ["none"] and len(pc.engines) == 2


def test_search_stays_on_the_cpu_after_trouble(pc, tmp_path):
    """찾는 사람을 기다리게 하며 그래픽카드로 돌아가지 않는다. 다음에 켤 때 돌아간다."""
    pc.cards = [NVIDIA]
    chooser = settled(tmp_path)
    pc.fails = on_card(LOST)
    with chooser.launch(False) as searching:
        searching.embed_texts(["file"])
        searching.embed_texts(["other"])
        assert pc.open() == ["none"]
    with chooser.launch(False) as searching:
        assert searching.on_card


def rest(chooser):
    """정한 그래픽카드의 (문제의 수, 언제까지 쉬는가)."""
    found = chooser._rests.get(chooser.target(True))
    return (found.troubles, found.until) if found else (0, 0.0)


def test_rest_grows_and_is_forgotten(pc, radeon):
    """쉬거나 놀고 있던 시간이 아니라 문제없이 일한 시간이 한 시간을 넘어야 처음으로 돌아간다."""
    rests = []
    for _ in range(7):
        radeon.trouble(radeon.target(True))
        rests.append(max(0, rest(radeon)[1] - pc.now))
        pc.now = max(pc.now, rest(radeon)[1]) + devices.LONGEST_REST * 3          # 쉬고, 놀았다
        radeon.worked(radeon.target(True), 60)
    assert rests == pytest.approx([0, 600, 1200, 2400, 3600, 3600, 3600])
    for _ in range(61):
        radeon.worked(radeon.target(True), 60)
    radeon.trouble(radeon.target(True))
    assert rest(radeon)[1] <= pc.now


@pytest.mark.parametrize("error", [LOST, REFUSED])
def test_bad_input_is_not_the_cards_fault(pc, radeon, error):
    """CPU로도 안 되면 전과 같은 오류를 낸다. 그래픽카드를 쉬게 하지 않는다."""
    pc.fails = lambda device, kind, content: error if content == "file" else None
    with radeon.launch(True) as running:
        with pytest.raises(type(error)):
            running.embed_texts(["file"])
        assert rest(radeon) == (0, 0)
        if error is REFUSED:                    # 입력만 거절한 엔진은 살아 있다: 그대로 쓴다
            assert running.on_card and pc.open() == ["Vulkan0"]
            running.embed_texts(["other"])
            assert len(pc.engines) == 2


def test_cpu_engine_that_does_not_start_either(pc, radeon):
    pc.fails, pc.broken = on_card(requests.ReadTimeout("slow")), {"none": RuntimeError("llama-server exited with 1")}
    with radeon.launch(True) as running, pytest.raises(requests.ReadTimeout):
        running.embed_texts(["file"])


@pytest.mark.parametrize("trouble", ["gone", "room", "broken", "dies"])
def test_card_that_cannot_start_again(pc, radeon, trouble):
    """도킹을 빼거나, 게임이 메모리를 다 쓰거나, 드라이버가 죽어 있을 때. 켜지지 않으면 바로 쉬게 한다."""
    if trouble == "gone":
        pc.cards = []
    elif trouble == "room":
        pc.cards = [replace(RADEON, free=100)]
    elif trouble == "broken":
        pc.broken = {"Vulkan0": TimeoutError("llama-server did not become ready")}
    else:
        pc.fails = lambda device, kind, content: LOST if device == "Vulkan0" else None
    with radeon.launch(True) as running:
        assert not running.on_card and pc.open() == ["none"] and running.embed_texts(["file"]).shape == (1, 768)
        started = len(pc.engines)
        running.embed_texts(["file"])
        assert len(pc.engines) == started and radeon.said().startswith("지금은 CPU로 읽습니다.")
        if trouble in ("gone", "room"):         # 그래픽카드 탓이 아니다: 세지 않고, 돌아오면 쓴다
            assert rest(radeon) == (0, 0) and ("연결되어" in radeon.said()) == (trouble == "gone")
        pc.now += devices.REST + 1
        pc.cards, pc.broken, pc.wrong, pc.fails = [RADEON], {}, set(), lambda device, kind, content: None
        running.embed_texts(["file"])
        assert running.on_card and radeon.said().endswith("로 읽습니다.")
    assert radeon.choice.way == "vulkan"        # 정한 것은 그대로다


def test_card_is_found_by_its_name(pc, radeon):
    """다른 장치가 들고 나면 번호가 밀린다."""
    pc.cards = [replace(INSIDE, device="Vulkan0"), replace(RADEON, device="Vulkan1")]
    with radeon.launch(True):
        assert pc.started() == [("Vulkan1", True)]


def test_cuda_engine_dying_goes_on_by_the_cpu(pc, tmp_path):
    pc.cards = [NVIDIA]
    chooser = settled(tmp_path)
    pc.fails = on_card(LOST)
    with chooser.launch(False) as searching:
        searching.embed_texts(["file"])
        assert pc.open() == ["none"]


def test_missing_engine_file_is_told(pc, radeon):
    pc.broken = {device: FileNotFoundError(2, "engine file not found", "model") for device in ("Vulkan0", "none")}
    with pytest.raises(FileNotFoundError):
        radeon.launch(True)
    assert rest(radeon) == (0, 0)


def test_picture_in_memory_is_read_once(pc, radeon):
    """캡처로 찾기: 앞에서 끝까지 읽은 그림을 CPU에도 똑같이 보낸다."""
    sent = []

    def fails(device, kind, content):
        if kind == "image" and not hasattr(content, "seek"):
            sent.append(bytes(content))
            return LOST if device != "none" else None

    pc.fails = fails
    with radeon.launch(True) as running:
        running.embed_image(devices.picture(), 140)
    assert len(sent) == 2 and sent[0] == sent[1] and sent[0][:4] == b"\x89PNG"


# 사용자가 고르기


def test_only_cpu(pc, tmp_path):
    pc.cards = [NVIDIA]
    chooser = settled(tmp_path, only_cpu=True)
    assert not pc.engines and not pc.lists and chooser.said() == "CPU로만 읽습니다."
    with chooser.launch(True), chooser.launch(False):
        assert pc.started() == [("none", True), ("none", False)]


def test_choice_of_the_user_applies_while_reading(pc, radeon):
    with radeon.launch(True) as running:
        radeon.only_cpu = True
        running.embed_texts(["file"])
        assert pc.open() == ["none"] and not running.on_card
        radeon.only_cpu = False
        running.embed_texts(["file"])
        assert pc.open() == ["Vulkan0"] and running.on_card


def test_switch_that_fails_is_an_engine_failure(pc, radeon):
    """색인은 요청의 오류로 안다: 파일을 읽지 못한 것(OSError)으로 적으면 안 된다."""
    with radeon.launch(True) as running:
        radeon.only_cpu, pc.broken = True, {"none": FileNotFoundError(2, "engine file not found", "model")}
        with pytest.raises(requests.ConnectionError):
            running.embed_texts(["file"])


# 닫기


def test_closed_while_changing_engines(pc, radeon):
    """요청이 CPU로 넘어가는 사이 앱을 끈다: 새로 켠 엔진도 남지 않는다."""
    pc.fails = on_card(LOST)
    running = radeon.launch(True)
    pc.on_start = lambda device: running.close() if device == "none" else None
    with pytest.raises(requests.RequestException):
        running.embed_texts(["file"])
    assert not pc.open() and len(pc.engines) == 2


def test_nothing_starts_after_quitting(pc, radeon):
    pc.fails = on_card(LOST)
    with radeon.launch(True) as running:
        running.cancelled = lambda: True
        with pytest.raises(requests.RequestException):
            running.embed_texts(["file"])
    assert len(pc.engines) == 1


def test_stop_button_does_not_cut_the_file_being_read(pc, radeon):
    """'중지'는 띄우는 것만 멈춘다. 읽던 파일은 그래픽카드가 죽어도 끝까지 읽는다."""
    pc.fails, stop = on_card(LOST), threading.Event()
    with radeon.launch(True, stop.is_set) as running:
        stop.set()
        running.embed_texts(["file"])
        assert not running.on_card
    with pytest.raises(RuntimeError, match="startup stopped"):
        radeon.launch(True, stop.is_set)
    assert not pc.open()


# 색인, 찾기와 함께


def indexed(tmp_path, root):
    service = services.IndexService(tmp_path / "index.sqlite")
    service.settle_device()
    service.run([str(root)])
    service.release_engine()
    with IndexStore(tmp_path / "index.sqlite") as store:
        return states(store)


@pytest.fixture
def library(tmp_path):
    return pictures(folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG * 2, "c.txt": LONG * 3}), ["d.png", "e.png"])


@pytest.mark.parametrize("error", [LOST, REFUSED, requests.ReadTimeout("slow"), engine.BadAnswer("zeros")])
def test_dying_card_fails_no_file(pc, tmp_path, library, monkeypatch, error):
    """그래픽카드가 모든 파일에서 실패해도 모두 CPU로 읽는다. 엔진을 띄우는 것은 작업 하나에 몇 번이다."""
    pc.cards = [RADEON]
    checks = []

    def fails(device, kind, content):
        testing = kind == "text" and devices.TEXT[:20] in content or kind == "image" and hasattr(content, "seek") or kind == "audio"
        checks.append(testing)
        return error if device != "none" and not testing else None

    pc.fails = fails
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    found = indexed(tmp_path, library)
    assert found == dict.fromkeys(("a.txt", "b.txt", "c.txt", "d.png", "e.png"), "done")
    assert not pc.open() and len(pc.engines) <= 6 and not all(checks)


def test_bad_file_still_fails_alone(pc, tmp_path, library, monkeypatch):
    pc.cards = [RADEON]
    (library / "bad.txt").write_text("KILL " + LONG, encoding="utf-8")
    pc.fails = lambda device, kind, content: LOST if kind == "text" and "KILL" in content else None
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    found = indexed(tmp_path, library)
    assert found.pop("bad.txt") == "failed" and set(found.values()) == {"done"} and not pc.open()


def test_start_decides_and_work_does_not_again(pc, tmp_path, library, monkeypatch):
    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    indexed(tmp_path, library)
    assert pc.started() == [("Vulkan0", True)] * 2


@pytest.mark.parametrize("card, device", [(NVIDIA, ""), (RADEON, "none"), (None, "none")])
def test_search_engine_rests_and_wakes(pc, tmp_path, monkeypatch, card, device):
    """쓰지 않아 끄고 다시 켜는 것(2.4.18)이 장치 고르기를 거쳐도 그대로다."""
    from PySide6.QtWidgets import QApplication

    from noseout.indexer import ENGINE, INDEX_FORMAT
    from test_search_consistency import add

    with IndexStore(tmp_path / "index.sqlite") as store:
        add(store, r"C:\d\lighthouse.txt", "harbour lighthouse", RIGHT["text"])
        store.commit()
        store.set_meta("index_format", INDEX_FORMAT)
        store.set_meta("engine", ENGINE)
    application = QApplication.instance() or QApplication([])
    pc.cards = [card] if card else []
    monkeypatch.setattr(engine, "chooser", settled(tmp_path))
    pc.engines.clear()
    service = services.SearchService(tmp_path / "index.sqlite")
    found = []
    service.results.connect(lambda request, _text, hits: found.append((request, len(hits))))
    service.start()
    service.search(1, "lighthouse")
    assert found == [(1, 1)] and pc.open() == [device]
    service.used_at -= services.REST_SECONDS + 1
    service.rest()
    assert service.resting and not pc.open()
    service.search(2, "harbour")
    service._launcher.shutdown(wait=True)
    application.processEvents()
    assert found == [(1, 1), (2, 1)] and pc.open() == [device] and not service.resting and pc.started() == [(device, False)] * 2
    service.shutdown()
    assert not pc.open()


def test_index_is_kept_when_the_device_changes(pc, tmp_path, library, monkeypatch):
    """그래픽카드를 바꾸거나 CPU로 돌아가도 색인은 그대로 쓴다: 다시 읽는 파일도, 엔진을 켤 일도 없다."""
    def contents():
        with IndexStore(tmp_path / "index.sqlite") as store:
            assert services.version_problem(store) is None
            return store.db.execute("SELECT * FROM files ORDER BY path").fetchall(), store.db.execute("SELECT * FROM segments").fetchall()

    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    assert set(indexed(tmp_path, library).values()) == {"done"}
    before, rows = contents()
    for mark, listed in (("another card", [replace(ARC, device="Vulkan0")]), ("nvidia", [NVIDIA]), ("none", [])):
        pc.mark, pc.cards = mark, listed
        engine.chooser.settle()
        pc.engines.clear()
        indexed(tmp_path, library)
        assert contents() == (before, rows) and not pc.engines
    for device_choice in (False, True):
        engine.chooser.only_cpu = device_choice
        indexed(tmp_path, library)
        assert contents() == (before, rows) and not pc.engines


def test_service_given_an_engine_does_not_decide(pc, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    services.IndexService(tmp_path / "index.sqlite", embedder_factory=lambda: None).settle_device()
    assert not pc.lists


def test_without_a_chooser_everything_is_as_before(pc):
    with engine.launch(False, decide=True), engine.launch():
        assert pc.started() == [("", False), ("", True)] and not pc.lists


def test_given_config_is_used_as_it_is(pc, tmp_path, monkeypatch):
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path, only_cpu=True))
    with engine.launch(config=engine.ServerConfig()):
        assert pc.started() == [("", True)]


# 화면


@pytest.fixture
def application(pc, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    from noseout import app, prefs

    monkeypatch.setattr(app.App, "choose_device", True)
    made = app.App(QApplication.instance() or QApplication([]), tmp_path, register_hotkey=False, setup=False,
                   startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    yield made
    made.quit()


def test_settings_keep_the_choice(tmp_path):
    from noseout.app import Settings

    assert Settings().device == "auto" and Settings.parse(b"{}").device == "auto"
    for raw in ("gpu", "", None, 3, [], {}):
        assert Settings.parse(json.dumps({"device": raw}).encode()).device == "auto"
    Settings(device="cpu").save(tmp_path / "settings.json")
    assert Settings.read(tmp_path / "settings.json").device == "cpu"


def test_settings_window(application):
    """'일반'의 '고급' 안에 있고, 바꾸면 바로 저장된다. 처음 값으로 돌리거나 저장하지 못했을 때도 다른 설정과 같다."""
    from noseout import app, prefs

    def saved_device():
        return app.Settings.read(application.settings_path).device

    application.start()
    window, chooser = application.preferences, application.chooser
    fold = window.general_fold
    assert window.device_box.currentData() == "auto" and fold.inside.indexOf(window.device_row) == 0
    window.device_box.setCurrentIndex(window.device_box.findData("cpu"))
    assert application.settings.device == saved_device() == "cpu" and chooser.only_cpu
    assert window.restore_defaults() and window.device_box.currentData() == saved_device() == "auto" and not chooser.only_cpu
    assert window.general_undo.text.text() == "처음 값으로 바꿨습니다: 파일을 읽는 장치."
    window.general_undo.button.click()
    assert window.device_box.currentData() == saved_device() == "cpu" and chooser.only_cpu

    def full(path, text):
        raise OSError(28, "디스크 공간이 부족합니다")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(prefs, "atomic_write", full)
        window.device_box.setCurrentIndex(0)
    assert window.device_box.currentData() == application.settings.device == saved_device() == "cpu" and chooser.only_cpu
    assert "저장하지 못했습니다" in window.device_row.problem.text() and not window.hotkey_row.problem.text()
    assert window.device_box.focusPolicy() & app.Qt.FocusPolicy.TabFocus and window.device_box.accessibleName() == "파일을 읽는 장치"


def test_app_tells_what_it_runs_on(pc, application):
    pc.cards = [RADEON]
    assert application._job_texts()["device"] == "알 수 없음" and engine.chooser is None
    application.start()
    assert engine.chooser is application.chooser
    application.chooser.settle()
    assert application._job_texts()["device"] == "그래픽카드(AMD Radeon RX 9999)로 읽습니다."
    application.preferences.show_stats({"names": {}}, application._job_texts())
    assert application.preferences.stats_labels["device"].text() == "그래픽카드(AMD Radeon RX 9999)로 읽습니다."
    assert application.apply_preferences({**application.preferences.applied_values(), "device": "cpu"}) is None
    assert application.chooser.only_cpu and application._job_texts()["device"] == "CPU로만 읽습니다."
    application.quit()
    assert engine.chooser is None and not pc.open()


@pytest.mark.parametrize("choice", [Choice(), Choice("m", "cuda", "G"), Choice("m", "vulkan", "R"), Choice("m", "vulkan", "I", True),
                                    *(Choice("m", "cpu", cards={"vulkan:0:own:R": Seen("R", False, why), "vulkan:0:shared:": Seen("", True, why)}) for why in devices.RESULTS)])
def test_every_state_has_words(pc, tmp_path, choice):
    chooser = Chooser(tmp_path)
    chooser.choice = choice
    lines = [chooser.said()]
    chooser.settling = True
    lines.append(chooser.said())
    chooser.settling = False
    for why in ("room", "memory", "gone", "unsure"):
        chooser.lacking = why
        lines.append(chooser.said())
    chooser.lacking = ""
    chooser.trouble(chooser.target(True), at_once=True)
    lines.append(chooser.said())
    assert all(line.endswith(".") and not any(word in line for word in ("Vulkan", "CUDA", "None", "()", "{")) for line in lines)
    assert asdict(choice)["way"] in ("", "cuda", "vulkan", "cpu")


# 진짜 엔진


# requires_engine을 함수에 더 가까이 적는다: 둘 다 없으면 가까운 것의 까닭으로 건너뛴다(엔진이 없는 것이 먼저다)
requires_vulkan = pytest.mark.skipif(not engine.VULKAN_DLL.exists() or os.name != "nt", reason="missing ggml-vulkan.dll")


@requires_engine
def test_answers_of_this_pc_are_right():
    """맞는 답(device_check.json)이 지금 엔진, 모델과 맞는다."""
    for device in ("", "none"):
        with engine.Embedder(engine.ServerConfig(device=device)) as running:
            assert set(devices.check(running)) == {"text", "picture", "sound"}


@requires_vulkan
@requires_engine
def test_real_card_killed_while_working(tmp_path):
    """진짜 그래픽카드로 읽다가 엔진이 죽는다: 같은 요청을 CPU가 이어서 답하고, 벡터도 같다."""
    card = next((c for c in devices.cards() if not c.cuda), None)
    if card is None or card.lack:
        pytest.skip("Vulkan으로 쓸 수 있는 그래픽카드가 없다")
    chooser = Chooser(tmp_path)
    chooser.choice = Choice(devices.fingerprint(), "vulkan", card.title, card.shared)
    with chooser.launch(True) as running:
        assert running.on_card
        first = running.embed_texts(["the harbour lighthouse"])[0]
        running.process.kill()
        second = running.embed_texts(["the harbour lighthouse"])[0]
        assert not running.on_card and engine.cosine(first, second) > 0.999


@requires_vulkan
@requires_engine
def test_broken_library_falls_back(tmp_path, monkeypatch):
    """Vulkan 파일이 없거나 깨졌다: 그래픽카드가 없는 것과 같고, 읽기는 CPU로 된다."""
    broken = tmp_path / "ggml-vulkan.dll"
    monkeypatch.setattr(engine, "VULKAN_DLL", broken)
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    assert not devices.cards()
    broken.write_bytes(b"not a library" * 1000)
    assert not devices.cards()
    chooser = settled(tmp_path)
    assert chooser.choice.why == "none"
    with chooser.launch(False) as running:
        assert running.embed_texts(["the harbour lighthouse"]).shape == (1, 768)
