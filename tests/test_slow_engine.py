"""느린 엔진과 멈춘 엔진: 한 요청에 보내는 양을 제한하고, CPU를 쓰며 일하는 엔진은 기다리고, 멈춘 엔진은 끝낸다 (작은 가짜 서버로)."""

import os
import subprocess
import sys
import time

import numpy as np
import pytest
import requests

from noseout import engine
from noseout.indexer import TEXT_BATCH
from test_index_isolation import fake_server  # noqa: F401

SERVER = """
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def do_POST(self):
        content = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["content"]
        if self.path == "/tokenize":
            answer = {"tokens": [2] * len(content)}
        else:
            end = time.time() + float(sys.argv[2])
            while time.time() < end:
                if sys.argv[1] == "sleeps": time.sleep(0.1)
            answer = [{"index": i, "embedding": [[float(n == len(tokens) % 768) for n in range(768)]]} for i, tokens in enumerate(content)]
        data = json.dumps(answer).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
    def log_message(self, *args): pass
server = HTTPServer(("127.0.0.1", 0), Handler)
print(server.server_port, flush=True)
server.serve_forever()
"""


@pytest.fixture
def slow_engine(monkeypatch):
    """요청마다 정한 시간이 걸리는 서버 프로세스. 그동안 CPU를 쓰거나(works) 가만히 있는다(sleeps)."""
    made = []
    monkeypatch.setattr(engine, "_pc_seconds", lambda: None, raising=False)       # 시험하는 PC가 얼마나 바쁜지에 흔들리지 않게

    def start(how: str, seconds: float) -> engine.Embedder:
        python = getattr(sys, "_base_executable", sys.executable)      # 가상 환경의 python.exe는 진짜 python을 띄우고 기다리기만 한다
        process = subprocess.Popen([python, "-c", SERVER, how, str(seconds)], stdout=subprocess.PIPE)
        embedder = engine.Embedder.__new__(engine.Embedder)
        embedder.process, embedder.http, embedder.eos = process, requests.Session(), 1
        embedder.http.trust_env = False
        embedder.url = f"http://127.0.0.1:{int(process.stdout.readline())}"
        made.append(embedder)
        return embedder

    yield start
    for embedder in made:
        embedder.http.close()
        embedder.process.kill()
        embedder.process.wait()
        embedder.process.stdout.close()


def test_a_request_never_carries_more_than_one_long_text(fake_server):  # noqa: F811
    """한 요청에 보내는 글은 모두 합쳐 글 하나의 상한까지다. 짧은 글은 그 안에서 묶어 보낸다."""
    embedder, rule = fake_server
    sizes = []

    def note(payload):
        if isinstance(payload["content"], list):
            sizes.append([len(text) for text in payload["content"]])

    def tokens(text):
        return [1] * min(len(text), engine.MAX_TOKENS)

    rule["refuse"], embedder.tokens = note, tokens
    assert embedder.embed_texts(["x" * 1900] * TEXT_BATCH).shape == (TEXT_BATCH, engine.DIM)
    assert sizes == [[1900]] * TEXT_BATCH
    del sizes[:]
    assert len(embedder.embed_texts(["x" * 100] * TEXT_BATCH + ["y" * 9000])) == TEXT_BATCH + 1
    assert sizes == [[100] * TEXT_BATCH, [engine.MAX_TOKENS]]


def test_split_requests_keep_the_order(fake_server):  # noqa: F811
    embedder, _ = fake_server
    embedder.tokens = lambda text: [int(text)] * 900
    embedder._embed = lambda part: np.array([[row[0]] for row in part], np.float32)
    assert embedder.embed_texts([str(n) for n in range(7)])[:, 0].tolist() == list(range(7))


@pytest.mark.skipif(os.name != "nt", reason="프로세스의 CPU 시간을 Windows에 묻는다")
def test_engine_that_is_working_is_waited_for(slow_engine, monkeypatch):
    monkeypatch.setattr(engine, "IDLE_SECONDS", 2.5)
    embedder = slow_engine("works", 6)
    started = time.monotonic()
    assert embedder.embed_texts(["hello"]).shape == (1, engine.DIM) and time.monotonic() - started > 5


def test_engine_that_does_nothing_is_ended(slow_engine, monkeypatch):
    monkeypatch.setattr(engine, "IDLE_SECONDS", 2.0)
    embedder = slow_engine("sleeps", 60)
    started = time.monotonic()
    with pytest.raises(requests.ReadTimeout):
        embedder.embed_texts(["hello"])
    assert time.monotonic() - started < 20 and embedder.process.wait(10) is not None      # 하던 일을 마저 하며 다음 요청을 막지 않는다


def test_engine_that_spins_forever_is_ended(slow_engine, monkeypatch):
    """CPU를 쓰고 있어도 끝없이 기다리지는 않는다. 앞 요청들이 빨랐으면 더 일찍 그만둔다."""
    monkeypatch.setattr(engine, "IDLE_SECONDS", 2.0)
    monkeypatch.setattr(engine, "SLOWEST_SECONDS", 4.0)
    with pytest.raises(requests.ReadTimeout):
        slow_engine("works", 60).embed_texts(["hello"])


@pytest.mark.parametrize("pace, tokens, limit", [(0.0, 100, 1800), (0.0001, 2048, 300), (0.007, 2048, 430), (0.007, None, 1680), (0.1, None, 1800)])
def test_waiting_time_follows_the_measured_speed(pace, tokens, limit, monkeypatch):
    """처음에는 넉넉히, 그 뒤로는 잰 속도의 몇 배까지 기다린다. 빠른 PC에서는 전과 같은 5분이다."""
    asked = []
    embedder = engine.Embedder.__new__(engine.Embedder)
    embedder._pace = pace
    monkeypatch.setattr(embedder, "_post", lambda path, body, limit: asked.append(limit) or [{"index": 0, "embedding": [1.0] + [0.0] * 767}])
    embedder._embed([[1] * tokens] if tokens else {"multimodal_data": []})      # None: 그림이나 소리
    assert asked == [pytest.approx(limit, rel=0.01)]


def test_waking_from_sleep_is_not_a_stuck_engine(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(engine, "_cpu_seconds", lambda process: 0.0)
    monkeypatch.setattr(engine, "_pc_seconds", lambda: None)
    patience = engine._Patience(None, limit=100, idle=50)
    clock[0] = 8 * 3600.0                            # 절전 동안 시계가 건너뛰었다
    assert not patience.over()
    for _ in range(60):
        clock[0] += 1.0
        found = patience.over()
    assert found


def test_engine_that_gets_no_turn_on_a_busy_pc_is_not_stuck(monkeypatch):
    """다른 작업이 CPU를 다 쓰는 동안 엔진은 CPU를 쓰지 못한다. 멈춘 것으로 세지 않되, 끝없이 기다리지도 않는다."""
    clock, spare = [0.0], [0.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(engine, "_cpu_seconds", lambda process: 0.0)
    monkeypatch.setattr(engine, "_pc_seconds", lambda: (spare[0], 16 * clock[0]))

    def wait(seconds, free):
        for _ in range(seconds):
            clock[0] += 1.0
            spare[0] += free * 16
            if patience.over():
                return True
        return False

    patience = engine._Patience(None, limit=1000, idle=50)
    assert not wait(200, free=0.02) and wait(60, free=0.5)           # 꽉 찬 동안은 세지 않고, CPU가 남는데도 쉬면 멈춘 것이다
    patience = engine._Patience(None, limit=1000, idle=50)
    assert not wait(900, free=0.02) and wait(200, free=0.02)


@pytest.mark.skipif(os.name != "nt", reason="Windows에 묻는다")
def test_windows_tells_how_busy_the_pc_is():
    started, before = time.monotonic(), engine._pc_seconds()
    time.sleep(0.5)
    idle, total = (now - then for now, then in zip(engine._pc_seconds(), before))
    assert 0 <= idle <= total and total == pytest.approx((time.monotonic() - started) * os.cpu_count(), rel=0.3)


@pytest.mark.parametrize("answer", [[{"index": 0}], {"error": "busy"}, [], [{"index": 0, "embedding": []}]])
def test_an_answer_that_is_not_a_vector_is_engine_trouble(answer, monkeypatch):
    """엔진이 낸 문제는 모두 RequestException이나 InputRejected다: 색인이 파일 탓으로 적지 않는다."""
    embedder = engine.Embedder.__new__(engine.Embedder)
    monkeypatch.setattr(embedder, "_post", lambda *args: answer)
    with pytest.raises(requests.RequestException):
        embedder._embed([[1]])
