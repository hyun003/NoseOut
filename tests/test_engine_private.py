"""검색 엔진에는 이 앱만 접속한다. 앞의 시험은 엔진 없이, 뒤의 시험은 실제 엔진으로 한다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from conftest import requires_engine
from noseout import engine, services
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


def test_the_app_starts_engines_only_in_one_place():
    folder = Path(engine.__file__).parent
    found = {path.name for path in folder.glob("*.py") if re.search(r"\bEmbedder\((?!RuntimeError)", path.read_text(encoding="utf-8"))}
    assert found == {"engine.py", "__main__.py"}        # __main__은 명령줄에서 직접 부르는 도구다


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
