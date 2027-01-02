"""앱을 끄기 시작한 순간부터 엔진에 아무것도 보내지 않는다 (docs/architecture.md 2.4.5의 다섯째 약속). 화면의 '종료'처럼 App.quit()부터 지난다.
엔진은 진짜 임베더에서 서버만 뺀 것이라, 글을 토큰으로 바꾸고 나눠 보내는 요청이 하나씩 그대로 센다."""

import threading
import time

import pytest

from noseout import app, indexer, prefs, services
from noseout.store import IndexStore
from test_index_isolation import states
from test_retry_rules import Requests
from test_review_fixes import LONG, folder_with
from test_settings import qt, wait_for  # noqa: F401

WAITING = 0.3          # 끄는 동안 미리보기와 감시 스레드를 기다리는 데 걸린다고 볼 시간(초). 실제로는 5초까지 기다린다


class Engine(Requests):
    """`at`번째 요청의 답은 끄기 시작하고 조금 뒤에야 온다. 그 전의 요청은 바로 답한다."""

    def __init__(self, at, answer=True):
        super().__init__(self.hold)
        self.at, self.answer, self.held, self.began, self.gone = at, answer, threading.Event(), threading.Event(), threading.Event()

    def hold(self, number):
        if number == self.at:
            self.held.set()
            assert self.began.wait(20)
            time.sleep(0.1)
            if not self.answer:
                assert self.gone.wait(20)
                raise ConnectionResetError("closed")

    def close(self):
        self.closed = True
        self.gone.set()


@pytest.fixture
def opened(qt, tmp_path, monkeypatch):  # noqa: F811
    """켜 둔 앱. 끄는 함수는 미리보기와 감시 스레드가 늦게 끝나는 PC처럼 돈다."""
    made = []
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)

    def make(texts, engine, **options):
        root, home = folder_with(tmp_path, texts), tmp_path / "home"
        app.Settings(folders=[str(root)], watch=False).save(home / "settings.json")
        made.append(app.App(qt, home, index_factory=lambda: engine, register_hotkey=False, setup=False,
                            startup=prefs.Startup(prefs.MemoryRun(), exe=""), **options))
        made[-1].start()
        for part in (made[-1].window, made[-1].watch):
            monkeypatch.setattr(part, "shutdown", lambda *limit, stop=part.shutdown: (time.sleep(WAITING), stop(*limit)))
        return made[-1], str(root)

    yield make
    for application in made:
        application.quit()


def quit_during(application, engine) -> float:
    """그 요청의 답을 기다리는 동안 끈다. 걸린 시간을 준다."""
    assert wait_for(engine.held.is_set, 20)
    started = time.perf_counter()
    engine.began.set()
    application.quit()
    return time.perf_counter() - started


@pytest.mark.parametrize("at", [1, 5, 9, 10])           # a.txt: 토큰으로 바꾸는 요청 8개와 벡터를 만드는 요청 2개
@pytest.mark.parametrize("job", ["asked", "auto", "chosen"])
def test_nothing_is_sent_after_quitting_begins(opened, tmp_path, job, at):
    engine = Engine(at)
    application, root = opened({"a.txt": LONG * 26, "b.txt": LONG * 60}, engine)
    if job == "asked":
        application.start_indexing([root])
    elif job == "auto":                                  # 자동 갱신은 이미 만든 색인만 맞춘다
        IndexStore(tmp_path / "home" / "index.sqlite").close()
        application._auto_index([f"{root}\\a.txt", f"{root}\\b.txt"], [])
    else:
        application.analyze_file(f"{root}\\a.txt")
    took = quit_during(application, engine)
    assert len(engine.sent) == at, f"끄기 시작한 뒤에 {len(engine.sent) - at}번 더 보냈다"
    assert took < 2 * WAITING + 3 and engine.closed and not application.indexing.running
    late, application.index_active = [], False
    application.run_index.connect(late.append)
    application.start_indexing([root])                   # 끄는 사이 늦게 온 일이 새 작업을 만들지 않는다
    assert not late
    with IndexStore(tmp_path / "home" / "index.sqlite") as store:
        found = states(store)
        assert found["a.txt"] == ("done" if at == 10 else "pending")          # 마지막 요청의 답이 왔으면 다 읽은 것이다
        again = Requests()
        indexer.Indexer(store, lambda: again).sync([root])                     # 다음에 처음부터 다시 읽는다
        assert set(states(store).values()) == {"done"} and not store.db.execute("SELECT 1 FROM files WHERE info LIKE '%cut%'").fetchone()
    assert not (tmp_path / "home" / "index.sqlite.reading").exists()


def test_an_answer_that_never_comes_is_cut_after_a_moment(opened, tmp_path):
    engine = Engine(9, answer=False)
    application, root = opened({"a.txt": LONG * 26}, engine)
    application.start_indexing([root])
    took = quit_during(application, engine)
    assert len(engine.sent) == 9 and took < 8
    with IndexStore(tmp_path / "home" / "index.sqlite") as store:
        assert states(store) == {"a.txt": "pending"}


def test_a_search_does_not_send_either(opened):
    engine = Engine(1)
    application, _ = opened({"a.txt": LONG}, Requests())
    IndexStore(application.search.db).close()
    application.search.embedder = engine
    application.search_reload.emit()
    application._query(1, "budget")
    quit_during(application, engine)
    assert engine.sent == ["/tokenize"]


def test_a_capture_engine_that_comes_up_while_quitting_is_not_used(opened):
    from PySide6.QtGui import QImage

    engine, launching = Engine(0), []

    def factory(should_stop):
        launching.append(engine.held.set() or engine.began.wait(20) and time.sleep(0.1))
        return engine

    application, _ = opened({"a.txt": LONG}, Requests(), capture_factory=factory)
    with IndexStore(application.captures.db) as store:
        indexer.check_versions(store)
    picture = QImage(64, 64, QImage.Format.Format_RGB32)
    picture.fill(0x336699)
    application._capture_query(1, picture)
    quit_during(application, engine)
    assert launching and not engine.sent and engine.closed
