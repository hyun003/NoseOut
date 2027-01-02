"""검색 엔진이 죽거나 뜨지 못할 때 다시 띄우기: 횟수 상한, 종료 중에는 띄우지 않기 (모델 없이 가짜 엔진으로)."""

import os
import shutil
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402

from noseout import services  # noqa: E402
from noseout.indexer import ENGINE, INDEX_FORMAT  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_search_consistency import add  # noqa: E402
from test_store_searcher import unit  # noqa: E402

EXITED = RuntimeError("llama-server exited with 1")
LIMIT = 3      # services.MAX_LAUNCHES
LOST = requests.ConnectionError("connection reset")


class Lab:
    """가짜 엔진의 대본. `launch`·`embed`는 앞에서부터 하나씩 쓰는 결과(예외면 내고 None이면 성공), 다 쓰면 성공한다."""

    def __init__(self):
        self.launch, self.embed, self.engines = [], [], []
        self.on_launch = self.on_embed = lambda: None

    @property
    def launches(self):
        return len(self.engines)

    def make(self, *args, **kwargs):
        return LabEngine(self)


class LabEngine:
    def __init__(self, lab):
        self.lab, self.closed = lab, False
        lab.engines.append(self)
        lab.on_launch()
        error = lab.launch.pop(0) if lab.launch else None
        if error:
            self.closed = True           # 진짜 엔진도 켜지 못하면 스스로 정리하고 오류를 낸다
            raise error

    def embed_texts(self, texts):
        assert not self.closed, "닫은 엔진에 보냈다"
        self.lab.on_embed()
        error = self.lab.embed.pop(0) if self.lab.embed else None
        if error:
            raise error
        return np.stack([unit(1) for _ in texts])

    def close(self):
        self.closed = True


@pytest.fixture
def lab(monkeypatch):
    lab = Lab()
    monkeypatch.setattr(services.engine, "Embedder", lab.make)
    monkeypatch.setattr(services, "LAUNCH_WAIT", (0.0, 0.0), raising=False)
    return lab


@pytest.fixture
def service(lab, tmp_path):
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        add(store, r"C:\d\lighthouse.txt", "harbour lighthouse", unit(1))
        store.commit()
        store.set_meta("index_format", INDEX_FORMAT)
        store.set_meta("engine", ENGINE)
    service = services.SearchService(db)
    service.out = {"ready": [], "results": [], "failed": []}
    service.ready.connect(service.out["ready"].append)
    service.results.connect(lambda request, _text, hits: service.out["results"].append((request, len(hits))))
    service.failed.connect(lambda request, message: service.out["failed"].append((request, message)))
    yield service
    service.shutdown()


def test_search_survives_an_engine_that_died(lab, service):
    service.start()
    lab.embed = [LOST]
    service.search(1, "lighthouse")
    assert service.out["results"] == [(1, 1)] and not service.out["failed"]
    assert lab.launches == 2 and lab.engines[0].closed and not lab.engines[1].closed


def test_code_search_survives_an_engine_that_died(lab, service):
    shutil.copyfile(service.db, service.code_db)
    service.start()
    assert service.code_searcher is not None
    lab.embed = [LOST]
    service.search(1, "code: lighthouse")
    assert [r for r, _ in service.out["results"]] == [1] and lab.launches == 2


def test_failed_start_is_tried_again(lab, service):
    lab.launch = [EXITED, TimeoutError("llama-server did not become ready")]
    service.start()
    assert lab.launches == 3 and len(service.out["ready"]) == 1
    assert [r for r, _ in service.out["failed"]] == [-1, -1]
    service.search(1, "lighthouse")
    assert service.out["results"] == [(1, 1)]


def test_start_gives_up_after_the_limit(lab, service):
    lab.launch = [EXITED] * 20
    service.start()
    assert lab.launches == LIMIT and not service.out["ready"]
    assert "시작하지 못했습니다" in service.out["failed"][-1][1] and service.embedder is None


def test_missing_engine_file_is_not_retried(lab, service):
    lab.launch = [FileNotFoundError(2, "engine file not found", "llama-server.exe")] * 5
    service.start()
    assert lab.launches == 1 and "내용으로 찾는 데 쓰는 파일이 없습니다" in service.out["failed"][-1][1]


def test_engine_that_keeps_dying_is_not_restarted_forever(lab, service):
    service.start()
    lab.embed = [LOST] * 100
    for request in range(1, 21):
        service.search(request, "lighthouse")
    assert lab.launches == LIMIT
    assert [r for r, _ in service.out["failed"]] == list(range(1, 21))      # 기다리기만 하는 검색이 없다
    assert "NoseOut을 다시 시작하세요" in service.out["failed"][-1][1]


def test_one_query_that_kills_the_engine_does_not_block_the_next(lab, service):
    service.start()
    lab.embed = [LOST, LOST]
    service.search(1, "bad")
    service.search(2, "lighthouse")
    assert [r for r, _ in service.out["failed"]] == [1] and service.out["results"] == [(2, 1)]


def test_a_working_search_resets_the_limit(lab, service):
    service.start()
    for request in range(1, 11):
        lab.embed = [LOST]
        service.search(request, f"lighthouse {request}")        # 같은 말이면 엔진에 다시 묻지 않는다
    assert [r for r, _ in service.out["results"]] == list(range(1, 11)) and not service.out["failed"] and lab.launches == 11


def test_refused_query_does_not_restart_the_engine(lab, service):
    service.start()
    lab.embed = [services.engine.InputRejected("engine rejected this input (HTTP 500)")]
    service.search(1, "lighthouse")
    service.search(2, "lighthouse")
    assert lab.launches == 1 and [r for r, _ in service.out["results"]] == [2]
    assert "이 검색어" in service.out["failed"][0][1]


def test_index_changes_are_seen_while_the_engine_is_down(lab, service):
    service.start()
    lab.embed = [LOST, LOST]
    service.search(1, "bad")
    with IndexStore(service.db) as store:
        add(store, r"C:\d\second.txt", "second lighthouse", unit(1))
        store.commit()
    service.refresh()
    service.search(2, "lighthouse")
    assert service.out["results"] == [(2, 2)]


def test_quitting_never_launches_an_engine(lab, service):
    service.start()
    lab.embed = [LOST] * 5
    lab.on_embed = service.request_stop                    # 검색 도중 앱을 끈다: request_stop이 엔진을 닫아 연결이 끊긴다
    service.search(1, "lighthouse")
    assert lab.launches == 1 and not service.out["failed"]
    service.search(2, "lighthouse")
    assert lab.launches == 1


def test_quitting_while_an_engine_is_starting(lab, service):
    lab.on_launch = service.request_stop                   # 뜨는 동안 앱을 끈다: 뜨기에 성공했어도 남기지 않는다
    service.start()
    assert lab.launches == 1 and lab.engines[0].closed and service.embedder is None
    assert not service.out["ready"] and not service.out["failed"]


def test_quitting_does_not_wait_for_the_next_try(lab, service, monkeypatch):
    monkeypatch.setattr(services, "LAUNCH_WAIT", (60.0, 60.0), raising=False)
    lab.launch = [EXITED] * 5
    timer = threading.Timer(0.3, service.request_stop)
    timer.start()
    started = time.monotonic()
    service.start()
    timer.join()
    assert time.monotonic() - started < 10 and lab.launches == 1
