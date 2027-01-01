"""검색 엔진에는 이 앱만 접속한다. 앞의 시험은 엔진 없이, 뒤의 시험은 실제 엔진으로 한다."""

import subprocess
from types import SimpleNamespace

import pytest
import requests

from conftest import requires_engine
from noseout import engine


@pytest.fixture
def launched(monkeypatch, tmp_path):
    """엔진을 띄우는 자리에서 무엇을 넘기는지 모은다."""
    calls = []
    for name in ("llama-server.exe", "text.gguf", "media.gguf"):
        (tmp_path / name).write_bytes(b"x")
    monkeypatch.setattr(engine.subprocess, "Popen", lambda args, **options: calls.append((args, options["env"])) or
                        SimpleNamespace(poll=lambda: 0, pid=0))
    monkeypatch.setattr(engine, "_ServerJob", lambda: SimpleNamespace(assign=lambda process: None, close=lambda: None))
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
