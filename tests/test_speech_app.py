"""앱에서 받아쓰기: 다른 분석 뒤에 시작하고, 물러났다 잇고, 멈추고, 끄고 다시 켠다 (가짜 엔진)."""

import json
import logging
import sqlite3
import subprocess
import sys
import threading
import time

import pytest
import requests

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, engine, media, parts, prefs, services, speech, stats, transcripts  # noqa: E402
from noseout.extractors import ExtractError  # noqa: E402
from noseout.indexer import _write_versions  # noqa: E402
from speech_lab import Voices, lab, said  # noqa: E402,F401
from test_transcripts import StopDuringLookup  # noqa: E402

SAID = said((3, "얼룩말은 아프리카에 산다."), (41, "다음 달 예산을 정합니다."), (70, "마지막 말입니다 여러분."))


def wait_for(condition, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class FakeEmbedder:
    def embed_texts(self, texts):
        from speech_lab import meaning_of
        import numpy as np
        return np.stack([meaning_of(text) for text in texts])

    def close(self):
        pass


class Home:
    """앱을 켜고 끄는 곳. 색인에는 이미 분석을 마친 녹음이 있다(받아쓰기 전 버전이 만든 색인과 같다)."""

    def __init__(self, qt, lab, base, monkeypatch):
        self.qt, self.lab, self.base, self.db = qt, lab, base, base / "index.sqlite"
        self.voices, self.apps = Voices(SAID), []
        monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("준비됨"))
        monkeypatch.setattr(app.App, "speech_missing", staticmethod(lambda: []))
        monkeypatch.setattr(app, "check_folder", lambda path: None)
        _write_versions(lab.store)

    def start(self, **settings):
        self.base.mkdir(exist_ok=True)
        if not (self.base / "settings.json").exists() or settings:
            (self.base / "settings.json").write_text(json.dumps(
                {"folders": [str(self.lab.folder)], "watch": False, **settings}), encoding="utf-8")
        made = app.App(self.qt, self.base, index_factory=FakeEmbedder, register_hotkey=False, setup=False,
                       startup=prefs.Startup(prefs.MemoryRun(), exe=""),
                       speech_factory=(lambda: self.voices.recognizer(), self.voices.embedder))
        self.apps.append(made)
        made.start()
        return made

    def ask(self, sql):
        db = sqlite3.connect(self.db)
        try:
            return db.execute(sql).fetchall()
        except sqlite3.OperationalError:        # 아직 표가 없다
            return []
        finally:
            db.close()

    def texts(self):
        return [row[0] for row in self.ask("SELECT text FROM lines ORDER BY start")]

    def done(self):
        return self.ask("SELECT count(*) FROM transcripts WHERE state = 'done'") or [(0,)]


@pytest.fixture
def home(lab, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app, "usable_ffmpeg", lambda: True)          # 없으면 부품을 묻는 줄이 먼저 나와 받아쓰기의 안내를 가린다
    made = Home(QApplication.instance() or QApplication([]), lab, tmp_path, monkeypatch)
    yield made
    if made.voices.hold:
        made.voices.hold.set()
    for application in made.apps:
        application.quit()


def test_an_older_index_gets_its_sentences_after_the_app_starts(home):
    home.lab.record()
    home.lab.record("silent.m4a", "20 silent")
    before = home.ask("SELECT * FROM files") + home.ask("SELECT * FROM segments")
    application = home.start()
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert home.texts() == ["얼룩말은 아프리카에 산다.", "다음 달 예산을 정합니다.", "마지막 말입니다 여러분."]
    assert home.ask("SELECT * FROM files") + home.ask("SELECT * FROM segments") == before
    assert home.voices.open == 0 and application.speech_job["state"] == "idle"
    assert application.folders.state.text() == "받아쓰기를 마쳤습니다." and not application.folders.pause_button.isEnabled()
    assert wait_for(lambda: "받아씀 1개, 기다림 0개" in _stats(application))


def _stats(application):
    application.preferences.show_stats(application.last_stats, application._job_texts())
    return application.preferences.stats_labels["speech"].text()


def test_engine_is_not_launched_twice_at_start(home):
    """켜자마자 하는 '놓친 변경 확인'이 끝난 뒤에 시작한다. 먼저 시작하면 물러났다가 엔진을 다시 켠다."""
    home.lab.record()
    application = home.start(watch=True)
    assert not application.speech_active
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert home.voices.launched == ["speech", "text"]


def test_the_search_window_does_not_call_it_indexing(home):
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_active and not application.index_active)
    application._search_refreshed("찾을 수 있는 파일 1개")
    assert application.window.status.text() == "찾을 수 있는 파일 1개"
    application.index_active = True
    application._search_refreshed("찾을 수 있는 파일 1개")
    assert application.window.status.text() == "찾을 수 있는 파일 1개"
    application.index_active = False


def test_other_work_goes_first_and_the_recording_continues_where_it_was(home):
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)
    assert "1개 중 1번째의 말한 내용을 받아쓰는 중입니다" in application.window.jobs.text.text()
    order = []
    application.indexing.finished.connect(lambda summary: order.append(("index", list(home.voices.asked))))
    application.start_indexing([str(home.lab.folder)])
    home.voices.hold.set()
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    # 색인은 하던 조각 하나만 기다렸고, 받아쓰기는 그다음 조각부터 이어졌다
    assert len(order) == 1 and len(order[0][1]) == 1
    starts = [first for first, _ in home.voices.asked]
    assert starts == sorted(set(starts)) and len(home.texts()) == 3


def test_pause_and_resume(home):
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)
    application.folders.pause_button.click()
    home.voices.hold.set()
    assert wait_for(lambda: not application.speech_active)
    asked = len(home.voices.asked)
    assert application.folders.pause_button.text() == "이어서 하기" and home.voices.open == 0      # 쉬는 동안 메모리도 놓는다
    assert "받아쓰다가 멈췄습니다" in application.window.jobs.text.text()
    application.start_indexing([str(home.lab.folder)])       # 쉬는 동안의 색인이 받아쓰기를 깨우지 않는다
    assert wait_for(lambda: not application.index_active)
    assert not wait_for(lambda: len(home.voices.asked) > asked, 0.3)
    assert application.folders.pause_button.text() == "이어서 하기"
    application.folders.pause_button.click()
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert len(home.texts()) == 3


def test_stop_waits_for_the_next_index(home):
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)
    application.folders.stop_button.click()
    assert wait_for(lambda: not application.speech_active, 3)            # 조각이 끝나기를 기다리지 않는다
    assert "그만둠" in application.folders.state.text() and not application.watch.held
    home.voices.hold.set()
    application._start_speech()
    assert not application.speech_active
    application.start_indexing([str(home.lab.folder)])
    assert wait_for(lambda: home.done() == [(1,)])


def test_quit_and_start_again(home):
    home.lab.record()
    home.voices.kills = lambda second: second > 0 and home.voices.hold is None and home.voices.__setattr__("hold", threading.Event())
    application = home.start()
    assert wait_for(lambda: home.voices.hold is not None and home.ask("SELECT read_to FROM transcripts"))
    home.voices.kills = lambda second: False
    assert wait_for(lambda: len(home.voices.asked) >= 3)
    started = time.monotonic()
    application.quit()
    assert time.monotonic() - started < 5 and not application.index_thread.isRunning() and home.voices.open == 0
    state, read_to = home.ask("SELECT state, read_to FROM transcripts")[0]
    assert state == "partial" and 0 < read_to < 90
    home.voices.hold.set()
    home.voices.asked.clear()
    home.start()
    assert wait_for(lambda: home.done() == [(1,)])
    assert home.voices.asked[0][0] == int(read_to) and len(home.texts()) == 3       # 처음부터 다시 하지 않는다


SLOW_SERVER = """
import http.server, pathlib, sys, time
class Slow(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        pathlib.Path(sys.argv[1]).write_text("asked")
        time.sleep(20)
    def log_message(self, *args): pass
server = http.server.HTTPServer(("127.0.0.1", 0), Slow)
print(server.server_port, flush=True)
server.serve_forever()
"""


class SlowEmbedder(engine.Embedder):
    """답이 아주 늦는 글 엔진. 프로세스와 연결은 진짜이고, 닫는 코드도 앱의 것이다."""

    def __init__(self, asked):
        self._close_lock, self._job, self._log = threading.Lock(), None, None
        self.http = requests.Session()
        self.http.trust_env = False
        self.process = subprocess.Popen([sys.executable, "-c", SLOW_SERVER, str(asked)], stdout=subprocess.PIPE,
                                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.url = f"http://127.0.0.1:{int(self.process.stdout.readline())}"

    def embed_texts(self, texts):
        return self._embed(texts)


@pytest.mark.parametrize("how", ["quit", "stop", "off"])
def test_waiting_for_sentence_vectors_does_not_hold_up_the_app(home, tmp_path, how):
    home.lab.record()
    asked, engines = tmp_path / "asked", []
    home.voices.embedder = lambda: engines.append(SlowEmbedder(asked)) or engines[-1]
    application = home.start()
    assert wait_for(asked.exists)
    started = time.monotonic()
    if how == "quit":
        application.quit()
        assert not application.index_thread.isRunning()
    elif how == "stop":
        application.folders.stop_button.click()
    else:
        application.apply_preferences({"transcribe": False})
    assert wait_for(lambda: not application.indexing.running, 25)
    assert time.monotonic() - started < 3
    assert engines[0].process.wait(5) is not None and len(engines) == 1          # 멈추는 중에 새로 띄우지 않는다
    assert home.ask("SELECT state, read_to FROM transcripts") == [("partial", 0.0)] and not home.texts()


def test_stop_that_meets_the_engine_being_picked_up_is_not_an_error(home, monkeypatch):
    """받아쓰는 스레드가 글 엔진을 찾은 바로 그때 화면 스레드가 멈춘다: 오류로 알리지 않는다."""
    home.lab.record()
    ended, real, listening = [], transcripts.Transcriber.__init__, threading.Event()

    def init(self, *args, **options):
        real(self, *args, **options)
        if not ended:
            assert listening.wait(10)                       # 받아쓰기가 home.start()가 돌아오기 전에 시작되기도 한다
            self._engines = StopDuringLookup(2, application.indexing.stop_transcripts, running=True)

    monkeypatch.setattr(transcripts.Transcriber, "__init__", init)
    application = home.start()
    application.indexing.transcribed.connect(lambda report, problem: ended.append((report is not None and report.stopped, problem)))
    listening.set()
    assert wait_for(lambda: ended)
    assert ended[0] == (True, "") and application.speech_job["state"] != "failed"
    assert wait_for(lambda: home.done() == [(1,)]) and len(home.texts()) == 3        # 다시 시작하면 끝까지 받아쓴다


def test_turned_off_or_without_parts_nothing_happens(home, monkeypatch):
    home.lab.record()
    application = home.start(transcribe=False)
    assert not wait_for(lambda: home.voices.launched, 0.5)
    assert "말한 내용" not in application.window.jobs.text.text() and not home.ask("SELECT * FROM transcripts")
    monkeypatch.setattr(app.App, "speech_missing", staticmethod(lambda: ["받아쓰기 엔진"]))
    assert application.apply_preferences({"transcribe": True}) is None
    assert not wait_for(lambda: home.voices.launched, 0.5) and "말한 내용" not in application.window.jobs.text.text()
    application.preferences.load(application.settings)
    assert "말한 내용 찾기" in application.preferences.speech_note.text() and "부품이 없어" in _stats(application)
    assert not home.ask("SELECT name FROM sqlite_master WHERE name = 'transcripts'")            # 색인도 그대로
    monkeypatch.setattr(app.App, "speech_missing", staticmethod(lambda: []))
    application.preferences.speech_box.setChecked(False)
    assert app.Settings.read(application.settings_path).transcribe is False
    application.preferences.speech_box.setChecked(True)
    assert wait_for(lambda: home.done() == [(1,)])


def test_turning_it_off_stops_the_current_recording(home):
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)
    application.apply_preferences({"transcribe": False})
    assert wait_for(lambda: not application.speech_active, 3) and home.voices.open == 0
    assert application.speech_job["state"] == "idle" and not application.folders.stop_button.isEnabled()
    application.apply_preferences({"transcribe": True})
    home.voices.hold.set()
    assert wait_for(lambda: home.done() == [(1,)])


def test_a_broken_engine_is_reported_once(home):
    home.lab.record()
    home.voices.dead = True
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "failed")
    launched = len(home.voices.launched)
    assert wait_for(lambda: application.window.jobs.text.text() == "말한 내용을 받아쓰지 못했습니다") and application.window.jobs.button.text() == "까닭 보기"
    assert wait_for(lambda: "받아쓰기가 멈췄습니다" in _stats(application))
    assert not wait_for(lambda: len(home.voices.launched) > launched, 0.5)
    home.voices.dead = False
    application.start_indexing([str(home.lab.folder)])
    assert wait_for(lambda: home.done() == [(1,)])


def test_a_stopped_engine_is_tried_again_when_the_pc_is_idle(home, monkeypatch):
    """사용자가 손대지 않아도 이어 간다. PC가 바쁜 동안은 기다린다."""
    clock = [0.0, 0.0]                                       # 논 시간, 모두 합친 시간
    idle = [False]

    def seconds():
        clock[0] += 50 if idle[0] else 0
        clock[1] += 100
        return tuple(clock)
    monkeypatch.setattr(app, "_pc_seconds", seconds)
    monkeypatch.setattr(app, "SPEECH_AGAIN", (0.2,))
    monkeypatch.setattr(app, "SPEECH_LOOK_MS", 50)
    home.lab.record()
    home.voices.dead = True
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "failed")
    assert wait_for(lambda: "PC가 한가해지면 이어서" in _stats(application))
    home.voices.dead = False
    assert not wait_for(lambda: home.done() == [(1,)], 0.8)  # 바쁘다
    idle[0] = True
    assert wait_for(lambda: home.done() == [(1,)])
    assert wait_for(lambda: application.speech_job["state"] == "idle" and not application._speech_look.isActive())


def test_an_engine_that_never_works_is_given_up_after_three_times(home, monkeypatch):
    """시험용 소리도 받아쓰지 못하는 PC에서 한 시간마다 끝없이 띄우지 않는다. 앱을 다시 켜거나 부품을 받으면 다시 해 본다."""
    monkeypatch.setattr(app, "_pc_seconds", lambda: None)
    monkeypatch.setattr(app, "SPEECH_AGAIN", (0.05, 0.05))
    monkeypatch.setattr(app, "SPEECH_LOOK_MS", 30)
    home.lab.record()
    home.voices.dead = True
    application = home.start()
    ended = []
    application.indexing.transcribed.connect(lambda report, problem: ended.append(report.trouble))
    assert wait_for(lambda: len(ended) >= 3 or application._speech_troubles >= 3)
    assert wait_for(lambda: application.speech_job["error"] == app.SPEECH_GAVE_UP)
    assert not wait_for(lambda: application.speech_active, 0.5) and not application._speech_look.isActive()
    assert wait_for(lambda: "자꾸 멈춰" in _stats(application) and "앱을 다시 켜" in _stats(application))
    count = len(ended)
    home.voices.dead = False
    application._begin_job()                       # 새로 색인해도 그대로다
    application.index_active = False
    application._start_speech()
    assert not wait_for(lambda: application.speech_active, 0.3) and len(ended) == count and application.speech_job["state"] == "failed"
    application._part_ready("speech")              # 부품이 바뀌었다
    assert wait_for(lambda: home.done() == [(1,)]) and application._speech_troubles == 0


def test_a_part_left_out_is_heard_again_by_itself(home, monkeypatch):
    monkeypatch.setattr(app, "_pc_seconds", lambda: None)
    monkeypatch.setattr(app, "SPEECH_LOOK_MS", 50)
    monkeypatch.setattr(transcripts, "AGAIN", (1.0, 1.0, 1.0))
    home.lab.record()
    broken = [True]
    home.voices.kills = lambda second: second == 0 and broken[0]
    application = home.start()
    assert wait_for(lambda: home.done() == [(1,)])
    before = len(home.lab.store.lines(1))
    broken[0] = False
    assert wait_for(lambda: len(home.lab.store.lines(1)) > before)
    assert wait_for(lambda: not application.speech_active) and application.speech_job["state"] == "idle"


def test_parts_that_arrive_while_bad_ones_are_refused_are_used(home):
    """틀린 부품으로 시작하는 사이에 새로 받기가 끝난다. 먼저 시작한 쪽이 나중에 '부품이 틀렸다'고 알려도 새 부품으로 다시 한다."""
    home.lab.record()
    reached, arrived, real = threading.Event(), threading.Event(), home.voices.recognizer

    def refused():
        home.voices.recognizer = real
        reached.set()
        arrived.wait(20)
        raise speech.BadParts("unexpected file")
    home.voices.recognizer = refused
    application = home.start()
    assert wait_for(reached.is_set)
    application._part_ready("speech")
    arrived.set()
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert application.speech_job["state"] == "idle"


def test_an_unusable_ffmpeg_is_not_the_fault_of_the_recordings(home, monkeypatch):
    """받은 FFmpeg를 처음 쓸 때 바뀐 것이 드러났다. 녹음을 실패로 적으면 다시 받아도 받아쓰지 않는다."""
    home.lab.record()
    real = media.probe
    monkeypatch.setattr(media, "probe", lambda *a: (_ for _ in ()).throw(ExtractError(f"ffprobe {parts.NO_TOOL}")))
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "failed")
    assert wait_for(lambda: application.window.jobs.text.text() == "말한 내용을 받아쓰지 못했습니다") and wait_for(lambda: "다시 받아야 합니다" in _stats(application)) and not home.ask("SELECT * FROM transcripts")
    monkeypatch.setattr(media, "probe", real)
    application._part_ready("media")
    assert wait_for(lambda: home.done() == [(1,)])


def test_files_outside_the_scope_are_left_alone(home):
    home.lab.record("a.m4a")
    (home.lab.folder / "private").mkdir()
    home.lab.record("private/b.m4a")
    application = home.start(exclusions=[str(home.lab.folder / "private")])
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert len(home.ask("SELECT * FROM transcripts")) == 1
    counted = stats.collect(home.base, [str(home.lab.folder)], [], [], [])["ai"]
    assert counted["speech"] == {"done": 1, "waiting": 0, "failed": 0} and counted["done"] == 1      # 제외한 것은 색인에도 없다


def test_nothing_said_or_named_is_logged(home, caplog):
    home.lab.record()
    home.lab.record("비밀회의.m4a", "broken")
    with caplog.at_level(logging.DEBUG):
        home.voices.kills = lambda second: second > 0
        application = home.start()
        # 열지 못한 녹음은 다음에 다시 해 보려고 남는다
        assert wait_for(lambda: home.ask("SELECT state, detail FROM transcripts ORDER BY file")[1:] == [("partial", "open 1")]
                        and not application.speech_active)
    assert "speech engine stopped" in caplog.text
    assert not any(word in caplog.text for word in ("얼룩말", "예산", "비밀회의", "강의"))


def test_pending_counts_do_not_need_the_new_tables(home):
    home.lab.record()
    assert transcripts.counts(home.lab.store) == {"done": 0, "waiting": 1, "failed": 0}
    assert stats.collect(home.base, [str(home.lab.folder)], [], [], [])["ai"]["speech"]["waiting"] == 1


def test_speech_gives_way_to_cleaning_only_when_there_is_something_to_clean(home):
    """정리할 때를 알리는 시계는 정리할 것이 없어도 울린다. 그때마다 물러나면 엔진을 다시 켠다."""
    home.lab.record()
    home.voices.hold = threading.Event()
    application = home.start()
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)
    again, (listen, embed) = [], application.indexing._speech_factory
    application.indexing._speech_factory = (lambda: (again.append(1), listen())[1], embed)
    application._erase_timer.start(0)
    assert wait_for(lambda: not application._erase_timer.isActive())
    home.voices.hold.set()
    assert wait_for(lambda: home.done() == [(1,)] and not application.speech_active)
    assert not again


def test_a_recording_taken_out_while_it_is_transcribed_keeps_its_sentences_until_the_window_closes(home):
    """설정 창에서 폴더를 빼면 그 녹음은 더 받아쓰지 않되 받아쓴 글은 남긴다. 되돌리면 그 자리부터 잇고, 창을 닫으면 지운다 (App._settle_scope)."""
    for name in ("go", "keep"):
        (home.lab.folder / name).mkdir()
        home.lab.record(f"{name}/{name}.m4a")
    go, keep = (str(home.lab.folder / name) for name in ("go", "keep"))

    def told(name):
        return [row[0] for row in home.ask(f"SELECT l.text FROM lines l JOIN files f ON f.id = l.file WHERE f.path LIKE '%{name}.m4a' ORDER BY l.start")]

    def quiet():
        return not application.speech_active and not application.indexing.running

    home.voices.hold = threading.Event()
    application = home.start(folders=[go, keep])
    assert wait_for(lambda: application.speech_job["state"] == "running" and home.voices.asked)      # go의 첫 조각
    application.show_settings("scope")
    included = application.folders.included
    included.list.setCurrentRow(0)
    included.take()
    home.voices.hold.set()
    assert wait_for(lambda: home.done() == [(1,)] and quiet())
    assert len(told("keep")) == 3 and told("go") == told("keep")[:1]                                 # 하던 조각까지만 넣었다
    asked = len(home.voices.asked)
    included.undo.button.click()
    assert wait_for(lambda: home.done() == [(2,)] and quiet()) and told("go") == told("keep")
    assert len(home.voices.asked) < 2 * (asked - 1) + 1                                              # 처음부터 다시 받아쓰지 않았다
    included.list.setCurrentRow([*map(str, included.paths())].index(go))
    included.take()
    application.start_indexing([keep])
    assert wait_for(quiet) and told("go")
    application.preferences.close_button.click()
    assert wait_for(lambda: quiet() and not told("go") and home.done() == [(1,)]) and len(told("keep")) == 3
    assert home.ask("SELECT path FROM files WHERE path LIKE '%go.m4a'") == []
