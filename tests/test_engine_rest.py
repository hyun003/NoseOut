"""한동안 쓰지 않은 검색 엔진을 끄고 다시 켜기 (모델 없이 가짜 엔진으로). 일부러 끈 것은 고장이 아니다: 세지 않고, 알리지 않고, 다시 찾으면 쓴 글자
그대로 찾은 것이 먼저 나온 뒤 같은 요청의 답이 이어진다."""

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
import requests  # noqa: E402

from noseout import app, captures, prefs, services, watcher, when_what  # noqa: E402
from noseout.indexer import check_versions  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_captures import Eyes  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_search_consistency import add  # noqa: E402
from test_search_engine_restart import EXITED, LOST, LabEngine, lab, service  # noqa: E402, F401
from test_settings import qt, wait_for  # noqa: E402, F401
from test_store_searcher import unit  # noqa: E402

LATER = services.REST_SECONDS + 1


@pytest.fixture
def clock(monkeypatch):
    """time.monotonic에 더하는 초. PC의 시계는 건드리지 않는다."""
    moved, real = [0.0], time.monotonic

    class Clock:
        monotonic = staticmethod(lambda: real() + moved[0])

        def __getattr__(self, name):
            return getattr(time, name)

    monkeypatch.setattr(services, "time", Clock())
    monkeypatch.setattr(app, "time", Clock())
    return lambda seconds: moved.__setitem__(0, moved[0] + seconds)


@pytest.fixture
def slept(qt, lab, service, clock):  # noqa: F811
    """한 번 찾고 오래 쉬어 엔진을 끈 서비스."""
    service.out["early"] = []
    service.early.connect(lambda request, _text, hits: service.out["early"].append((request, len(hits))))
    service.start()
    service.search(1, "lighthouse")
    clock(LATER)
    service.rest()
    assert service.resting and lab.engines[0].closed and lab.launches == 1
    service.out["results"].clear()
    return service


# 끄기


def test_only_an_engine_unused_for_ten_minutes_is_closed(lab, service, clock):  # noqa: F811
    assert services.REST_SECONDS == 600
    service.start()
    for wait, closed in ((300, False), (299, False), (2, True)):
        clock(wait)
        service.rest()
        assert lab.engines[0].closed == closed
    service.rest()
    assert lab.launches == 1 and not service.out["failed"]


def test_a_search_or_an_opened_window_starts_the_ten_minutes_again(lab, service, clock):  # noqa: F811
    service.start()
    clock(590)
    service.search(1, "lighthouse")
    clock(590)
    service.rest()
    service.wake()
    clock(590)
    service.rest()
    assert not service.resting
    clock(20)
    service.rest()
    assert service.resting


def test_a_search_that_arrives_first_keeps_the_engine(lab, service, clock):  # noqa: F811
    """10분이 되는 순간에 찾기가 들어왔다: 먼저 온 검색이 끝나고 나서 끄라는 말이 온다."""
    service.start()
    clock(LATER)
    service.search(1, "lighthouse")
    service.rest()
    assert not service.resting and not lab.engines[0].closed and service.out["results"] == [(1, 1)]


def test_an_engine_that_is_already_gone_is_not_called_resting(lab, service, clock):  # noqa: F811
    """끊긴 엔진은 끄는 것이 아니다: 되풀이해서 멈춘 횟수가 지워지면 끝없이 다시 띄우게 된다."""
    service.start()
    lab.embed = [LOST] * 100
    for request in range(1, 5):
        service.search(request, f"word{request}")
    launches = lab.launches
    clock(LATER)
    service.rest()
    service.wake()
    service.search(9, "other")
    assert not service.resting and lab.launches == launches == services.MAX_LAUNCHES
    assert "NoseOut을 다시 시작하세요" in service.out["failed"][-1][1]


def test_nothing_to_close_before_the_first_start(service, clock):
    clock(LATER)
    service.rest()
    service.wake()
    assert not service.resting


# 다시 찾기


def test_written_words_come_first_and_the_full_answer_follows(lab, slept):  # noqa: F811
    gate = threading.Event()
    lab.on_launch = lambda: gate.wait(10)
    slept.search(2, "harbour")
    assert slept.out["early"] == [(2, 1)] and not slept.out["results"]        # 엔진을 기다리지 않았다
    slept.search(3, "harbour light")                                          # 켜지는 동안 더 입력해도 바로 나온다
    assert slept.out["early"] == [(2, 1), (3, 1)] and lab.launches == 1 + 1
    slept.latest = 3
    gate.set()
    assert wait_for(lambda: slept.out["results"])
    assert slept.out["results"] == [(3, 1)] and not slept.resting and not slept.out["failed"]      # 마지막 것에만 답한다
    slept.search(4, "another")
    assert slept.out["results"][-1][0] == 4 and lab.launches == 2


def test_what_the_first_answer_holds(lab, slept, monkeypatch):  # noqa: F811
    with IndexStore(slept.db) as store:
        add(store, r"C:\d\far.txt", "nothing in common", unit(1))           # 뜻만 가깝다
        add(store, r"C:\d\near.txt", "harbour and boats", unit(5))
        store.commit()
    slept.reload()
    seen = {"early": [], "full": []}
    slept.early.connect(lambda _r, _t, hits: seen["early"].append([os.path.basename(hit.path) for hit in hits]))
    slept.results.connect(lambda _r, _t, hits: seen["full"].append([os.path.basename(hit.path) for hit in hits]))
    slept.search(2, "harbour")
    assert wait_for(lambda: seen["full"])
    assert sorted(seen["early"][0]) == ["lighthouse.txt", "near.txt"] and set(seen["early"][0]) <= set(seen["full"][0])


def test_searches_by_date_and_in_code_wait_the_same_way(lab, slept, tmp_path):  # noqa: F811
    import shutil

    shutil.copyfile(slept.db, slept.code_db)
    slept.reload()
    slept.search(2, "code: lighthouse")
    assert slept.out["early"] == [(2, 1)] and wait_for(lambda: slept.out["results"] == [(2, 1)])
    slept.embedder.close()
    slept.resting = True
    reading = when_what.read("지난달 harbour 파일")
    assert reading.rest == "harbour"
    slept.search(3, "지난달 harbour 파일", None, reading)
    assert slept.out["early"][-1][0] == 3 and wait_for(lambda: slept.out["results"][-1][0] == 3)


def test_opening_the_window_starts_it_beforehand(lab, slept):  # noqa: F811
    slept.wake()
    slept.wake()
    assert wait_for(lambda: not slept.resting) and lab.launches == 2
    slept.search(2, "harbour")
    assert slept.out["results"] == [(2, 1)] and not slept.out["early"]


def test_the_same_words_again_do_not_wake_it(lab, slept):  # noqa: F811
    """색인이 바뀌면 창에 남아 있는 말로 다시 찾는다(App: search_reload → ready). 조금씩 이어지는 자동 반영이 그때마다 엔진을 깨우면 안 된다."""
    for request in range(2, 8):
        with IndexStore(slept.db) as store:
            add(store, rf"C:\d\{request}.txt", "lighthouse again", unit(1))
            store.commit()
        slept.reload()
        slept.search(request, "lighthouse")
        assert slept.out["results"][-1] == (request, request)
    assert slept.resting and lab.launches == 1 and not slept.out["early"]


def test_the_index_is_followed_while_resting(lab, slept):  # noqa: F811
    with IndexStore(slept.db) as store:
        add(store, r"C:\d\second.txt", "second harbour", unit(1))
        store.commit()
    slept.refresh()
    slept.search(2, "harbour")
    assert slept.out["early"] == [(2, 2)]
    assert wait_for(lambda: slept.out["results"] == [(2, 2)])


def test_resting_many_times_is_not_counted_as_failing(lab, slept, clock):  # noqa: F811
    """창만 열고 찾지 않은 때도, 찾은 때도. 전처럼 세면 세 번째에 '다시 시작하세요'가 된다."""
    for turn in range(50):
        slept.wake() if turn % 2 else slept.search(10 + turn, f"harbour {turn}")
        assert wait_for(lambda: not slept.resting)
        clock(LATER)
        slept.rest()
        assert slept.resting and all(engine.closed for engine in lab.engines)
    assert lab.launches == 51 and not slept.out["failed"]
    assert len([thread for thread in threading.enumerate() if thread.name.startswith("wake")]) == 1


# 켜지지 않을 때


def test_a_start_that_fails_once_is_tried_again(lab, slept):  # noqa: F811
    lab.launch = [EXITED]
    slept.search(2, "harbour")
    assert wait_for(lambda: slept.out["results"] == [(2, 1)])
    assert lab.launches == 3 and [request for request, _ in slept.out["failed"]] == [-1]


def test_a_start_that_keeps_failing_says_so_and_is_tried_again_later(lab, slept, clock):  # noqa: F811
    """게임이 그래픽 메모리를 다 쓰고 있을 수 있다. 글자를 칠 때마다 세 번씩 띄우지 않고, 영영 포기하지도 않는다."""
    lab.launch = [EXITED] * 3
    slept.search(2, "harbour")
    assert wait_for(lambda: (2, services.friendly(EXITED)) in slept.out["failed"])
    for request in range(3, 9):
        slept.search(request, f"harbour {request}")
        assert slept.out["early"][-1] == (request, 1) and slept.out["failed"][-1][0] == request     # 글자로 찾은 것은 늘 나온다
    slept.wake()
    assert lab.launches == 4 and slept.resting
    clock(services.WAKE_AGAIN + 1)
    slept.search(20, "harbour")
    assert wait_for(lambda: slept.out["results"] == [(20, 1)])


def test_an_engine_that_dies_after_waking_is_started_again_as_before(lab, slept):  # noqa: F811
    lab.embed = [LOST]
    slept.search(2, "harbour")
    assert wait_for(lambda: slept.out["results"] == [(2, 1)]) and lab.launches == 3


# 앱을 끄기


def test_quitting_while_it_starts_leaves_no_engine(lab, slept):  # noqa: F811
    entered, gate = threading.Event(), threading.Event()
    lab.on_launch = lambda: (entered.set(), gate.wait(10))
    slept.search(2, "harbour")
    assert entered.wait(5)
    slept.request_stop()
    threading.Timer(0.2, gate.set).start()
    slept.shutdown()
    assert all(engine.closed for engine in lab.engines) and lab.launches == 2
    wait_for(lambda: False, 0.2)
    assert not slept.out["results"] and not slept.out["failed"] and not slept.resting
    slept.search(3, "harbour")
    slept.wake()
    slept.rest()
    assert lab.launches == 2 and [request for request, _ in slept.out["early"]] == [2]


def test_quitting_while_resting(lab, slept):  # noqa: F811
    slept.request_stop()
    slept.search(2, "harbour")
    slept.shutdown()
    assert lab.launches == 1 and not slept.out["early"]


# 앱: 창과 타이머


class Home:
    def __init__(self, qt, tmp_path, **options):  # noqa: F811
        self.base = tmp_path / "home"
        self.root = tmp_path / "chosen"
        self.root.mkdir()
        app.Settings(folders=[str(self.root)], watch=options.pop("watch", False)).save(self.base / "settings.json")
        with IndexStore(self.base / "index.sqlite") as store:
            check_versions(store)
            st = self._file("harbour.txt", "harbour lighthouse")
            add(store, str((self.root / "harbour.txt").resolve()), "harbour lighthouse", unit(1))
            store.db.execute("UPDATE files SET size = ?, mtime = ?, inode = ?", (st.st_size, st.st_mtime, st.st_ino))
            store.commit()
        self.app = app.App(qt, self.base, index_factory=options.pop("index_factory", FakeEmbedder), register_hotkey=False, setup=False,
                           startup=prefs.Startup(prefs.MemoryRun(), exe=""), **options)
        self.app.start()
        self.window = self.app.window

    def _file(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        return os.stat(self.root / name)

    def ask(self, text):
        self.window.box.setText(text)
        self.window._send()


@pytest.fixture
def home(qt, lab, tmp_path, monkeypatch, clock):  # noqa: F811
    monkeypatch.setattr(app, "REST_CHECK_MS", 30)
    made = []

    def make(**options):
        made.append(Home(qt, tmp_path, **options))
        assert wait_for(lambda: made[-1].window.engine_ready)
        return made[-1]

    yield make
    for one in made:
        one.app.quit()
    assert all(engine.closed for engine in lab.engines)


def test_the_window_says_it_is_getting_ready(home, lab, clock):  # noqa: F811
    it = home()
    it.ask("lighthouse")
    assert wait_for(lambda: it.window.content_state == "done")
    it.window.hide()
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    gate = threading.Event()
    lab.on_launch = lambda: gate.wait(10)
    it.window.show()                                             # 창을 여는 순간 켜기 시작한다
    assert wait_for(lambda: lab.launches == 2)
    it.ask("harbour")
    assert wait_for(lambda: it.window.waking and it.window.content_hits)
    assert "준비하는 중" in it.window.status.text() and it.window.status.loud and it.window.content_state == "waiting"
    assert it.window.current_hit().path.endswith("harbour.txt")
    it.ask("nowhere at all")
    assert wait_for(lambda: it.window.waking and not it.window.hits)
    assert it.window.status.text() == "뜻으로 찾기를 준비하는 중…"
    it.ask("harbour")
    gate.set()
    assert wait_for(lambda: it.window.content_state == "done")
    assert not it.window.waking and "준비" not in it.window.status.text() and it.window.content_hits[0].z is not None


def test_a_row_picked_from_the_first_answer_stays_picked(home, lab, clock):  # noqa: F811
    it = home()
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    gate = threading.Event()
    lab.on_launch = lambda: gate.wait(10)
    it.ask("harbour")
    assert wait_for(lambda: it.window.waking and it.window.content_hits)
    it.window.pick()
    picked = it.window.picked
    assert picked
    gate.set()
    assert wait_for(lambda: it.window.content_state == "done")
    assert it.window.picked == picked and it.window.current_hit().path.lower() == picked


def test_getting_ready_is_not_said_after_it_is_ready(home, lab, clock):  # noqa: F811
    """켜지는 사이에 말을 지우거나 날짜만으로 찾으면 기다리던 답이 오지 않는다. 그 뒤의 검색에 '준비하는 중'이 남으면 안 된다."""
    it = home()
    for after in ("", "지난달 파일"):
        clock(LATER)
        assert wait_for(lambda: it.app.search.resting)
        gate = threading.Event()
        lab.on_launch = lambda: gate.wait(10)                    # noqa: B023
        it.ask(f"harbour {after or 'x'}x")
        assert wait_for(lambda: it.window.waking)
        it.ask(after)
        assert not it.window.waking and "준비" not in it.window.status.text()
        gate.set()
        assert wait_for(lambda: not it.app.search.resting)
        it.ask(f"lighthouse {after}")
        assert "준비" not in it.window.status.text() and not it.window.waking
        assert wait_for(lambda: it.window.content_state == "done")


@pytest.mark.parametrize("fails", [1, 3])
@pytest.mark.parametrize("asked", [True, False], ids=["searching", "only-opened"])
def test_nothing_about_a_failed_start_stays_once_it_is_on(home, lab, clock, fails, asked):  # noqa: F811
    """켜지 못했다는 안내는 켜지면 없어진다. 켜지지 않아 글자로만 답한 말은, 나중에 창을 다시 열어 켜졌을 때 뜻까지 이어서 찾는다."""
    it = home()
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    it.window.hide()
    lab.launch = [EXITED] * fails
    it.window.show()
    if asked:
        it.ask("harbour")
    if fails == 3:
        said = services.friendly(EXITED)
        assert wait_for(lambda: said in it.window.status.text())           # 다시 해 보는 중이라고만 하고 끝나지 않는다
        assert it.app.search.resting and bool(it.window.content_hits) == asked
        it.window.hide()
        clock(services.WAKE_AGAIN + 1)
        it.window.show()
    assert wait_for(lambda: not it.app.search.resting)
    assert wait_for(lambda: "못" not in it.window.status.text() and it.window.content_state == ("done" if asked else "idle"))
    assert not it.window.waking and not it.window.content_error and it.window.engine_problem is None
    assert not asked or it.window.content_hits[0].z is not None


def test_analysis_and_dictation_hold_it_on(home, lab, clock):  # noqa: F811
    it = home()
    for name in ("index_active", "speech_active"):
        setattr(it.app, name, True)
        wait_for(lambda: False, 0.1)                             # 그 전에 보낸 끄라는 말이 지나간 뒤에 시계를 돌린다
        clock(LATER)
        wait_for(lambda: False, 0.3)
        assert not it.app.search.resting
        setattr(it.app, name, False)
        assert wait_for(lambda: it.app.search.resting)          # 끝나면 그동안 찾지 않았으므로 끈다
        it.ask(name)
        assert wait_for(lambda: it.window.content_state == "done" and not it.app.search.resting)


def test_an_analysis_the_user_asked_for_starts_the_ten_minutes_again(home, lab, clock):  # noqa: F811
    it = home()
    clock(LATER - 60)
    it.app.start_indexing([str(it.root)])
    assert wait_for(lambda: not it.app.index_active)
    clock(120)
    wait_for(lambda: False, 0.3)
    assert not it.app.search.resting
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)


def test_small_automatic_updates_neither_hold_nor_wake_it(home, lab, clock):  # noqa: F811
    """창에는 찾던 말이 남아 있고, 폴더의 파일이 몇 분마다 바뀐다."""
    it = home(watch=True)
    it.ask("lighthouse")
    assert wait_for(lambda: it.window.content_state == "done" and not it.app.index_active)
    it.window.hide()
    for turn in range(4):
        clock(200)
        it._file(f"new{turn}.txt", "lighthouse keeper's notes about the harbour " * 3)
        it.app._auto_index([str(it.root / f"new{turn}.txt")], [])
        assert wait_for(lambda: not it.app.index_active and len(it.window.content_hits) == turn + 2)     # 새 파일도 결과에 나온다
    assert wait_for(lambda: it.app.search.resting) and lab.launches == 1
    it._file("last.txt", "lighthouse lamp")
    it.app._auto_index([str(it.root / "last.txt")], [])
    assert wait_for(lambda: len(it.window.content_hits) == 6)
    assert it.app.search.resting and lab.launches == 1


def test_finding_a_capture_counts_as_searching(home, lab, clock, monkeypatch):  # noqa: F811
    from PySide6.QtGui import QImage

    monkeypatch.setattr(captures, "NO_FFMPEG", "")
    it = home(capture_factory=lambda should_stop: Eyes())
    clock(LATER - 5)
    picture = QImage(64, 64, QImage.Format.Format_RGB32)
    picture.fill(0x336699)
    it.window.set_capture(picture)
    clock(30)
    wait_for(lambda: False, 0.3)
    assert not it.app.search.resting


def test_after_the_pc_slept_for_a_night(home, lab, clock):  # noqa: F811
    """깨어나면 시계가 몇 시간을 건너뛴다. 끄는 것이 먼저든 찾기가 먼저든 답이 온다."""
    it = home()
    clock(8 * 3600)
    it.ask("harbour")
    assert wait_for(lambda: it.window.content_state == "done" and it.window.content_hits)
    clock(8 * 3600)
    assert wait_for(lambda: it.app.search.resting)
    it.ask("lighthouse")
    assert wait_for(lambda: it.window.content_state == "done" and it.window.content_hits) and not it.app.search.resting


def test_resting_marks_no_file(home, lab, clock):  # noqa: F811
    it = home()
    it._file("plain.txt", "an ordinary note about pumps and valves " * 4)
    for turn in range(3):
        it.app.start_indexing([str(it.root)])
        clock(LATER)
        assert wait_for(lambda: not it.app.index_active)
        clock(LATER)
        assert wait_for(lambda: it.app.search.resting)
        it.ask(f"pumps {turn}")
        assert wait_for(lambda: not it.app.search.resting)
    with IndexStore(it.base / "index.sqlite") as store:
        rows = store.db.execute("SELECT state, detail, info FROM files").fetchall()
    assert all(state == "done" and detail is None and "cut" not in (info or "") for state, detail, info in rows)


# 자동 반영의 색인 엔진 (watcher.py)


def run_changes(seconds, count):
    """`seconds`초마다 파일이 바뀔 때 색인 엔진을 몇 번 띄우는가."""
    now = [0.0]
    watch = watcher.WatchService([], [], enabled=False, clock=lambda: now[0])
    on, launches, off_at = False, 0, None
    for _ in range(count):
        if off_at is not None and off_at <= now[0]:
            at, now[0] = now[0], off_at
            watch._rest_engine()
            on, now[0] = False, at
        launches += not on
        on = True
        watch.idle.stop()
        watch.job_finished({"auto": True, "results": {"x": "done"}})
        off_at = now[0] + watch.idle.interval() / 1000
        now[0] += seconds
    watch.idle.stop()
    return launches


@pytest.mark.parametrize("seconds, most", [(20, 1), (90, 2), (120, 3), (290, 4)])
def test_changes_every_few_minutes_do_not_start_the_engine_each_time(qt, seconds, most):  # noqa: F811
    assert run_changes(seconds, 60) <= most


def test_rare_changes_do_not_keep_the_engine_on(qt):  # noqa: F811
    now = [0.0]
    watch = watcher.WatchService([], [], enabled=False, clock=lambda: now[0])
    for expected in (60, 120, 240, 300, 300):
        watch.job_finished({"auto": True, "results": {"x": "done"}})
        assert watch.idle.interval() == expected * 1000
        watch._rest_engine()
        now[0] += 100
        watch.job_finished({"auto": True, "results": {}})            # 읽은 것이 없는 확인: 엔진은 꺼진 그대로다
        now[0] += 100
    now[0] += watcher.ENGINE_IDLE_MOST
    watch.job_finished({"auto": True, "results": {"x": "done"}})
    assert watch.idle.interval() == 60_000                           # 뜸해졌다
    watch.idle.stop()


def test_lost_engine_is_still_a_loss(lab, service):  # noqa: F811
    """끈 것과 끊긴 것은 다르다: 끊긴 오류는 전처럼 나간다."""
    service.start()
    lab.embed = [requests.ConnectionError("x")] * 2
    service.search(1, "lighthouse")
    assert [request for request, _ in service.out["failed"]] == [1] and isinstance(lab.engines[0], LabEngine)
    assert np.isfinite(service.used_at)
