"""검색 엔진에는 이 앱만 접속한다. 앞의 시험은 엔진 없이, 뒤의 시험은 실제 엔진으로 한다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import requests

from conftest import requires_engine
from noseout import devices, engine, services
from test_devices import RIGHT
from test_settings import qt  # noqa: F401


class Job:
    PAUSED = engine._ServerJob.PAUSED

    def __init__(self):
        self.tied, self.closed = [], False
        jobs.append(self)

    def assign(self, process, must=True):
        self.tied.append(process)
        return True

    def close(self):
        self.closed = True


jobs: list[Job] = []


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """엔진을 띄우는 자리에서 무엇을 넘기는지 모은다."""
    calls = []
    for name in ("llama-server.exe", "text.gguf", "media.gguf"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(engine.subprocess, "Popen", lambda args, **options: calls.append((args, options["env"])) or
                        SimpleNamespace(poll=lambda: 0, pid=0))
    monkeypatch.setattr(engine, "_ServerJob", Job)
    monkeypatch.setattr(engine.Embedder, "_wait_ready", lambda self, timeout: 0.0)
    monkeypatch.setattr(engine.Embedder, "_tokenize", lambda self, text: [1, 2])

    def launch(media: bool = True):
        config = engine.ServerConfig(exe=tmp_path / "llama-server.exe", text_model=tmp_path / "text.gguf",
                                     media_model=tmp_path / "media.gguf" if media else None, log=tmp_path / "engine.log")
        return engine.Embedder(config), *calls[-1]

    return launch


def test_every_launch_makes_its_own_key(launched, tmp_path):
    keys = set()
    for media in (True, False, True):
        embedder, args, env = launched(media)
        key = env["LLAMA_API_KEY"]
        keys.add(key)
        assert len(key) >= 32 and embedder.http.headers["Authorization"] == f"Bearer {key}"
        assert not any(key in str(arg) for arg in args)        # 명령줄은 다른 프로그램도 볼 수 있다
        assert "--no-slots" in args and args[args.index("--cors-origins") + 1] == "" and "--metrics" not in args and "--props" not in args
        assert args[args.index("--alias") + 1] == "embeddinggemma-2"
        embedder.close()
        assert key not in (tmp_path / "engine.log").read_text()
    assert len(keys) == 3


def test_settings_left_on_the_pc_do_not_undo_it(launched, monkeypatch):
    monkeypatch.setenv("LLAMA_ARG_ENDPOINT_SLOTS", "1")
    monkeypatch.setenv("LLAMA_API_KEY", "known")
    embedder, _, env = launched()
    embedder.close()
    assert env["LLAMA_API_KEY"] != "known" and not [name for name in env if name.startswith("LLAMA_ARG_")]
    assert env["LLAMA_MEDIA_MARKER"] == engine.MEDIA_MARKER


# 엔진을 켜는 길마다. 앱이 엔진을 켜는 곳이 늘면 여기에도 더한다


def waking(made):
    """쉬었다 다시 켜기: 옆 스레드에서 켠다."""
    made.resting = True
    made.wake()
    made._launcher.shutdown(wait=True)
    made._launcher = None
    return made.embedder


def searching(made):
    made._launch()
    return made.embedder


ROADS = {"search": (services.SearchService, searching), "search after resting": (services.SearchService, waking),
         "index": (services.IndexService, lambda made: made._engine()),
         "capture": (services.CaptureService, lambda made: made._factory(made._stop.is_set)),
         "dictation": (services.IndexService, lambda made: made._speech_factory[1]())}


def quit_as_the_app_does(made):
    for name in ("begin_quit", "stop_transcripts") if isinstance(made, services.IndexService) else ("request_stop",):
        getattr(made, name)()


@pytest.fixture
def road(monkeypatch, tmp_path, launched, qt):  # noqa: F811
    """한 길로 엔진을 켤 준비: (서비스, 켜는 함수, 프로그램에 준 것들). 모델이 없는 곳에서도 되게 빈 파일을 준다."""
    real, popen, calls = engine.ServerConfig, engine.subprocess.Popen, []
    monkeypatch.setattr(engine, "ServerConfig", lambda media_model=None: real(
        exe=tmp_path / "llama-server.exe", text_model=tmp_path / "text.gguf", media_model=media_model and tmp_path / "media.gguf"))
    monkeypatch.setattr(engine.subprocess, "Popen", lambda args, **options: calls.append((args, options)) or popen(args, **options))
    jobs.clear()

    def choose(name):
        kind, start = ROADS[name]
        made = kind(tmp_path / "index.sqlite")
        return made, lambda: start(made), calls

    return choose


@pytest.mark.parametrize("name", ROADS)
def test_every_road_to_an_engine_keeps_others_out(road, name):
    _, start, calls = road(name)
    embedder = start()
    (args, options), = calls
    key = options["env"]["LLAMA_API_KEY"]
    assert len(key) >= 32 and embedder.http.headers["Authorization"] == f"Bearer {key}" and not any(key in str(arg) for arg in args)
    assert "--no-slots" in args and args[args.index("--cors-origins") + 1] == "" and args[args.index("--host") + 1] == "127.0.0.1"
    # 멈춘 채로 띄워 묶은 다음에야 돌게 한다: 앱이 죽어도 남지 않는다
    assert options["creationflags"] & Job.PAUSED and jobs[-1].tied == [embedder.process] and not jobs[-1].closed
    embedder.close()
    assert jobs[-1].closed


@pytest.mark.parametrize("name", ROADS)
def test_quitting_ends_an_engine_that_is_still_starting(road, monkeypatch, name):
    """켜지는 도중에 앱을 끄면 다 켜지기를 기다리지 않고, 켜지던 것도 남기지 않는다."""
    made, start, calls = road(name)

    def starting(self, _timeout):
        assert not self._should_stop()
        quit_as_the_app_does(made)
        assert self._should_stop()
        raise RuntimeError("llama-server startup stopped")

    monkeypatch.setattr(engine.Embedder, "_wait_ready", starting)
    try:
        assert start() is None
    except RuntimeError as error:
        assert "stopped" in str(error)
    assert len(calls) == 1 and len(jobs) == 1 and jobs[0].closed


class Process:
    """가짜 엔진 프로그램. 목록을 물으면 그래픽카드 하나를 답한다."""
    pid, returncode, _handle, stdout = 0, 0, 0, None

    def __init__(self, args, env):
        self.args, self.env, self.listing = args, env, "--list-devices" in args

    def communicate(self, timeout=None):
        return b"Available devices:\n  Vulkan0: AMD Radeon RX 9999 (16000 MiB, 15000 MiB free)\n", None

    def poll(self):
        return 0


@pytest.fixture
def card(launched, monkeypatch, tmp_path, qt):  # noqa: F811
    """Vulkan 그래픽카드 하나가 있는 PC. 띄운 프로그램들과, 엔진에 보낸 요청마다의 (프로그램, 종류)를 모은다. 요청에는 늘 그 엔진의 것이 붙어야 한다."""
    real, started, sent = engine.ServerConfig, [], []

    def popen(args, **options):
        started.append(Process(args, options["env"]))
        return started[-1]

    def post(self, path, body, limit):
        assert self.http.headers["Authorization"] == f"Bearer {self.process.env['LLAMA_API_KEY']}"
        content = body["content"]
        kind = "text" if isinstance(content, list) else "picture" if content["multimodal_data"][0].startswith("iVBOR") else "sound"
        sent.append((self.process, kind))
        time.sleep(0.02 if self.config.device == "none" else 0.0)          # CPU가 느리다
        if fails and not self.config.device == "none" and len(sent) > fails[0]:
            raise requests.ConnectionError("the engine died")
        vectors = RIGHT[kind] + [np.random.default_rng(abs(hash(str(one)))).normal(0, 1e-4, 768)
                                 for one in (content if kind == "text" else [content])]
        return [{"index": at, "embedding": vector.tolist()} for at, vector in enumerate(vectors)]

    fails = []
    for name, value in {"ServerConfig": lambda media_model=None, device="": real(
            exe=tmp_path / "llama-server.exe", text_model=tmp_path / "text.gguf", media_model=media_model and tmp_path / "media.gguf", device=device),
            "SERVER_EXE": tmp_path / "llama-server.exe"}.items():
        monkeypatch.setattr(engine, name, value)
    monkeypatch.setattr(engine.subprocess, "Popen", popen)
    monkeypatch.setattr(engine.Embedder, "_post", post)
    for name, value in {"fingerprint": lambda: "pc", "_free_memory": lambda: 16000, "nvidia_driver": lambda: False, "QUICK": 0.0}.items():
        monkeypatch.setattr(devices, name, value)
    monkeypatch.setattr(engine, "chooser", devices.Chooser(tmp_path))
    jobs.clear()
    return SimpleNamespace(started=started, sent=sent, fails=fails)


def private(process) -> bool:
    key = process.env["LLAMA_API_KEY"]
    return len(key) >= 32 and not any(key in str(arg) for arg in process.args) and "--no-slots" in process.args \
        and process.args[process.args.index("--cors-origins") + 1] == "" and process.args[process.args.index("--host") + 1] == "127.0.0.1"


def test_measuring_checking_and_going_on_by_the_cpu_keep_others_out(card, tmp_path, caplog):
    """장치를 재고, 답을 확인하고, 그래픽카드가 죽어 CPU로 잇는 동안에 잠깐 뜨는 엔진도 모두 같다."""
    with caplog.at_level("INFO"):
        running = services.IndexService(tmp_path / "index.sqlite")._engine()
        used = [process.args[process.args.index("--device") + 1] for process in card.started if not process.listing]
        assert engine.chooser.choice.way == "vulkan" and used == ["Vulkan0", "none", "Vulkan0"]        # 재기 둘, 그다음이 쓸 것
        assert {kind for process, kind in card.sent if process is card.started[-1]} == {"text", "picture", "sound"}       # 쓰기 전에 확인했다
        card.fails.append(len(card.sent))
        assert len(running.embed_texts(["글"])) == 1 and not running.on_card
        running.close()
    engines = [process for process in card.started if not process.listing]
    assert len(engines) == 4 and all(map(private, engines)) and len({process.env["LLAMA_API_KEY"] for process in engines}) == 4
    lists = [process for process in card.started if process.listing]
    assert lists and not any("LLAMA_API_KEY" in process.env or "--port" in process.args for process in lists)       # 접속을 받지 않는다
    assert all(job.closed for job in jobs) and len(jobs) == len(card.started)
    assert not any(process.env["LLAMA_API_KEY"] in caplog.text + (tmp_path / devices.FILE).read_text() for process in engines)


@pytest.mark.parametrize("name", ROADS)
def test_every_road_through_the_device_choice_keeps_others_out(card, tmp_path, name):
    kind, start = ROADS[name]
    running = start(kind(tmp_path / "index.sqlite"))
    running.embed_texts(["글"])
    running.close()
    engines = [process for process in card.started if not process.listing]
    assert engines and all(map(private, engines)) and all(job.closed for job in jobs)


def test_the_app_starts_engines_only_in_one_place():
    """위의 길은 모두 engine.launch를 지난다. 그 안에서 장치를 고르는 것(devices.py)도 같은 Embedder를 쓴다."""
    folder = Path(engine.__file__).parent
    found = {path.name for path in folder.glob("*.py") if re.search(r"\bEmbedder\((?!RuntimeError)", path.read_text(encoding="utf-8"))}
    assert found == {"engine.py", "devices.py"}


@requires_engine
def test_real_engine_answers_only_this_app(embedder):
    other = requests.Session()
    other.trust_env = False
    for path in ("/embedding", "/v1/embeddings", "/tokenize", "/detokenize", "/completion"):
        assert other.post(embedder.url + path, json={"content": "x"}, timeout=10).status_code == 401, path
    for path in ("/props", "/slots", "/metrics", "/models", "/v1/models", "/health", "/v1/health", "/"):
        reply = other.get(embedder.url + path, headers={"Origin": "https://example.com"}, timeout=10)
        assert reply.status_code in ((200,) if "health" in path else (401, 404)), path
        assert not reply.headers.get("Access-Control-Allow-Origin") and "Access-Control-Allow-Credentials" not in reply.headers
        assert ".gguf" not in reply.text and str(engine.ROOT).casefold() not in reply.text.casefold()
    wrong = other.post(embedder.url + "/tokenize", json={"content": "x"}, headers={"Authorization": "Bearer x"}, timeout=10)
    assert wrong.status_code == 401
    shown = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={embedder.process.pid}').CommandLine"],
                           capture_output=True, text=True, timeout=60).stdout
    assert "llama-server" in shown and embedder.http.headers["Authorization"].split()[1] not in shown
    assert embedder._tokenize("hello")
