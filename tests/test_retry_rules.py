"""읽다가 끊긴 파일을 다루는 규칙(retries.py, docs/architecture.md 2.4.5): 무엇이 잘못됐든 같은 규칙으로 나중에 다시 읽고, 엔진을 띄우는 횟수는
파일이 몇 개든 정해진 만큼이며, 멈추거나 끄는 중에는 아무것도 보내지 않는다 (가짜 엔진)."""

import random
import threading

import pytest
import requests

from noseout import engine, media, parts, retries, services
from noseout.indexer import ENGINE_DOUBT, EngineUnstable, Indexer, unread_without_tool
from noseout.store import IndexStore
from test_engine_loss import LOST, REAL_FILES_KILL, Lab, LabEngine, index, pictures, run_out
from test_index_isolation import states
from test_review_fixes import LONG, folder_with

GOOD = lambda part, content: False                                         # noqa: E731
LATE = "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(30))             # 첫 요청은 되고 둘째 요청에서 끊기게 할 문서
LATE_KILLS = lambda part, content: "Part 20." in content                   # noqa: E731


def runs(tmp_path, root, *kills):
    """색인을 차례로 돌린다. 색인마다 (엔진을 띄운 횟수, 아직 끝나지 않은 파일 수)."""
    out = []
    for kill in kills:
        lab = Lab(kill)
        found = run_out(tmp_path, root, lab)
        out.append((len(lab.engines), sum(state != "done" for state in found.values())))
    return out


# 엔진을 띄우는 횟수


@pytest.mark.parametrize("count", [8, 20, 50])
def test_outage_in_the_middle_of_long_files_costs_the_same_for_any_number_of_files(tmp_path, count):
    """문서마다 앞부분은 읽히고 뒷부분에서만 끊긴다: 앞부분이 읽혔다고 이어서 끊긴 것을 잊지 않는다. 엔진이 돌아오면 바로 모두 읽는다.
    (하나 더 띄우는 것은 맨 끝 차례에서 엔진이 멀쩡한지 보려고)"""
    root = folder_with(tmp_path, {f"{n}.txt": f"{n} " + LATE for n in range(count)})
    found = runs(tmp_path, root, *[LATE_KILLS] * 3, GOOD)
    assert max(launched for launched, _ in found) <= ENGINE_DOUBT + 1 and found[3] == (1, 0)


@pytest.mark.parametrize("count", [8, 50])
def test_engine_back_after_a_long_outage_reads_everything_at_once(tmp_path, count):
    root = folder_with(tmp_path, {f"{n}.txt": f"{n} " + LONG for n in range(count)})
    found = runs(tmp_path, root, *[REAL_FILES_KILL] * 4, GOOD)
    assert max(launched for launched, _ in found) <= ENGINE_DOUBT + 1 and found[-1] == (1, 0)


def test_launches_are_limited_even_when_good_files_come_in_between(tmp_path):
    """나쁜 파일과 정상 파일이 번갈아 온다: 정상이 읽힐 때마다 이어서 끊긴 수는 비지만, 띄우는 것은 작업 하나에 정해진 만큼이다."""
    root = folder_with(tmp_path, {f"{n:02}.txt": ("KILL " if n % 2 else "GOOD ") + LONG * (n // 10 + 1) for n in range(60)})
    found = runs(tmp_path, root, *[lambda part, content: "KILL" in content] * 12)
    assert max(launched for launched, _ in found) <= retries.LAUNCHES
    assert [left for _, left in found][3:] == [30] * 9 and found[-1][0] <= ENGINE_DOUBT + 1


def test_one_job_shares_the_limit_between_its_indexes(tmp_path):
    """일반 색인, 코드 색인, 하나씩 고른 파일을 이어서 맞춰도 작업 하나다."""
    texts = folder_with(tmp_path, {f"{n:02}.txt": ("KILL " if n % 2 else "GOOD ") + LONG * (n // 10 + 1) for n in range(22)})
    for folder in ("code", "more"):
        (tmp_path / folder).mkdir()
    for n in range(12):
        (tmp_path / "code" / f"{n}.py").write_text(f"# {'KILL' if n % 2 else 'good'}\nx = {n}\n" * (n + 3), encoding="utf-8")
        (tmp_path / "more" / f"{n}.txt").write_text(("KILL " if n % 2 else "GOOD ") + LONG * (n + 1), encoding="utf-8")
    lab = Lab(lambda part, content: "KILL" in content)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    service.set_scope([str(texts)], [], [str(tmp_path / "code")], [str(f) for f in (tmp_path / "more").iterdir()])
    for _ in range(4):
        before = len(lab.engines)
        service.run([str(texts)])
        assert len(lab.engines) - before <= retries.LAUNCHES


@pytest.mark.parametrize("seed", range(6))
def test_random_losses_leave_nothing_behind(tmp_path, seed):
    """입력의 3분의 1에서 끊기는 엔진으로 세 번, 그 뒤 멀쩡한 엔진으로 한 번."""
    root, chance = folder_with(tmp_path, {f"{n:02}.txt": f"{n} " + LONG for n in range(20)}), random.Random(seed)
    found = runs(tmp_path, root, *[lambda part, content: "technician" in content and chance.random() < 1 / 3] * 3, GOOD)
    assert max(launched for launched, _ in found) <= retries.LAUNCHES and found[-1][1] == 0


# 무엇이 잘못됐든 같은 규칙


def bad_reply():
    reply = requests.Response()
    reply.status_code = 500
    return requests.HTTPError("500 Server Error", response=reply)


TROUBLES = {"connection": LOST, "timeout": requests.ReadTimeout("300 s"), "http": bad_reply(),
            "rejected": engine.InputRejected("engine rejected this input (HTTP 500)"), "garbage": requests.exceptions.InvalidJSONError("not json")}


class Picky(Lab):
    """정한 오류를 내는 엔진. 서버가 살아서 오류를 돌려준 것이면 다음 입력은 그대로 처리한다."""

    def __call__(self):
        made = super().__call__()
        made._take = lambda part, content, take=made._take: self._raise(made, part, content)
        return made

    def _raise(self, made, part, content):
        assert not made.closed
        if self.kills(part, content):
            raise self.error


@pytest.mark.parametrize("trouble", TROUBLES)
def test_every_kind_of_engine_trouble_is_forgiven_later(tmp_path, trouble):
    """몇 번을 끊겼든, 파일을 바꾸지 않아도, 정상 파일은 다시 읽힌다. 그동안 정상 입력까지 그만두지 않는다."""
    root = folder_with(tmp_path, {"a.txt": "HARD " + LONG, "b.txt": LONG * 2})
    for run in range(5):
        lab = Picky(lambda part, content: "HARD" in content, TROUBLES[trouble])
        assert index(tmp_path, root, lab)[1] == {"a.txt": "failed", "b.txt": "done"}
        assert len(lab.engines) <= 3
    assert index(tmp_path, root, Lab())[1] == {"a.txt": "done", "b.txt": "done"}


@pytest.mark.parametrize("trouble", TROUBLES)
def test_an_engine_that_fails_on_everything_blames_no_file(tmp_path, trouble):
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(6)})
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises((requests.RequestException, EngineUnstable)):
            Indexer(store, Picky(lambda part, content: True, TROUBLES[trouble])).sync([root])
        assert set(states(store).values()) == {"pending"}
    assert set(index(tmp_path, root, Lab())[1].values()) == {"done"}


@pytest.mark.parametrize("detail", ["engine rejected this input (HTTP 500)", "the app closed while reading this file"])
def test_files_an_older_version_gave_up_on_are_read_again(tmp_path, detail):
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG * 2})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync([root])
        for reason, file in ((detail, "a.txt"), ("unreadable docx", "b.txt")):
            file_id = store.file_at(str(root / file))[1][0]
            store.clear_content(file_id)
            store.finish(file_id, "failed", reason)
        store.commit()
        Indexer(store, Lab()).sync([root])
        assert states(store) == {"a.txt": "done", "b.txt": "failed"}       # 깨진 파일은 바뀔 때까지 다시 읽지 않는다


def test_a_bad_picture_does_not_hold_back_texts_and_the_other_way_round(tmp_path):
    """종류마다 따로 센다: 그림만 처리하지 못하는 엔진에서도 글은 모두 읽힌다."""
    root = pictures(folder_with(tmp_path, {f"{n}.txt": LONG for n in range(8)}), [f"{n}.png" for n in range(4)])
    kills = lambda part, content: part == "image" and not content.startswith("control")      # noqa: E731
    for _ in range(4):
        found = run_out(tmp_path, root, Lab(kills))
        assert {state for name, state in found.items() if name.endswith(".txt")} == {"done"}
    assert {state for name, state in found.items() if name.endswith(".png")} == {"failed"}


def test_videos_wait_for_the_missing_program_and_are_then_read(tmp_path, monkeypatch):
    """FFmpeg 없이 색인한 영상은 실패로 보이지만, FFmpeg가 생기면 다시 읽는다. 없는 동안 되풀이해서 열지 않는다."""
    root, asked = folder_with(tmp_path, {"talk.mp3": "sound", "b.txt": LONG}), []
    monkeypatch.setattr(media, "find", lambda tool: None)
    report, found = index(tmp_path, root, Lab())
    assert found == {"talk.mp3": "failed", "b.txt": "done"} and "isn't installed" in str(report.results)
    assert index(tmp_path, root, Lab())[0].results == {}
    monkeypatch.setattr(media, "usable", lambda: True)
    monkeypatch.setattr(media, "probe", lambda source, should_stop=None: asked.append(source) or (0.0, False, False))
    assert index(tmp_path, root, Lab())[1] == {"talk.mp3": "skipped", "b.txt": "done"} and len(asked) == 1


def test_a_recording_in_the_last_turn_is_not_left_out_when_the_program_arrives_just_then(tmp_path, monkeypatch):
    """전에 끊겨 맨 끝 차례가 된 녹음도, 그 차례에 읽는 사이에 FFmpeg를 받으면 같은 작업에서 읽는다. 제 차례에 읽은 녹음은 색인에 적힌 대로
    남는다: 받기가 끝난 뒤 앱이 찾아(stats.unread_media) 제 차례부터 읽는다."""
    root, asked, arrived = folder_with(tmp_path, {"early.mp3": "sound", "talk.mp3": "sound", "b.txt": LONG}), [], []

    def probe(source, should_stop=None):
        asked.append(source.path[-9:])
        if not arrived:
            if source.path.endswith("talk.mp3"):
                arrived.append(True)                                   # 없다고 안 바로 뒤에 받기가 끝난다
            raise media.ExtractError(f"ffprobe {parts.NO_TOOL}")
        return 0.0, False, False
    monkeypatch.setattr(media, "usable", lambda: bool(arrived))
    monkeypatch.setattr(media, "probe", probe)
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, Lab())
        indexer.sync([root], should_stop=lambda: True)
        retries.mark(store, store.file_at(str(root / "talk.mp3"))[1][0])
        report = indexer.sync([root])
        assert states(store) == {"early.mp3": "failed", "talk.mp3": "skipped", "b.txt": "done"} and not report.left
        assert asked == ["early.mp3", "\\talk.mp3", "\\talk.mp3"]
        assert [path for _, path in unread_without_tool(store.db)] == [str(root / "early.mp3")]


# 멈추거나 끄는 중에는 보내지 않는다


@pytest.mark.parametrize("moment", ["lost", "launching", "checking", "checked"])
@pytest.mark.parametrize("how", ["stop", "quit"])
def test_nothing_is_sent_after_stopping(tmp_path, how, moment):
    """엔진이 끊긴 때, 새로 뜨는 사이, 새 엔진을 확인하는 사이, 확인이 끝난 직후에 멈추거나 끈다: 읽던 파일을 다시 열지도 보내지도 않는다.
    끄는 중이면 확인도 하지 않는다."""
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG * 2})
    sent, done = [], []

    class Watched(LabEngine):
        def _take(self, part, content):
            assert not self.closed, "닫힌 엔진에 보냈다"
            ordinary = content.startswith("The quarterly report")
            sent.append("control" if ordinary else content[:12])
            if moment == ("checking" if ordinary else "lost") and ("KILL" in content or ordinary):
                end()
                if self.closed:
                    raise LOST                       # 기다리던 연결이 끊긴다
            super()._take(part, content)
            if ordinary and moment == "checked":
                end()

    class Launcher(Lab):
        def __call__(self):
            if self.engines and moment == "launching":
                end()
            self.engines.append(Watched(self))
            return self.engines[-1]

    def end():
        sent.append("END")
        (service.request_stop if how == "stop" else service.abort_engine)()

    lab = Launcher(lambda part, content: "KILL" in content)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    service.finished.connect(done.append)
    service.failed.connect(lambda message: pytest.fail(message))
    worker = threading.Thread(target=service.run, args=([str(root)],))
    worker.start()
    worker.join(30)
    assert not worker.is_alive() and "END" in sent
    after = sent[sent.index("END") + 1:]
    assert after in ([], ["control"]) and (how == "stop" or not after)
    assert all(made.closed for made in lab.engines)
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert set(states(store).values()) == {"pending"}
    lab.kills = GOOD
    moment = "never"
    service.prepare()
    service.run([str(root)])                         # 다음에 이어서 읽는다
    assert done[-1]["done"] == 2 and not done[-1]["failed"]


class Requests(engine.Embedder):
    """진짜 임베더에서 서버만 뺀 것: 글을 토큰으로 바꾸고 나누어 보내는 것은 그대로다. 요청마다 `seen(몇 번째인가)`를 부른다."""

    def __init__(self, seen=lambda number: None, short=0):
        self.eos, self.seen, self.short, self.sent = 1, seen, short, []

    def close(self):
        pass

    def _post(self, path, body, limit):
        self.sent.append(path)
        self.seen(len(self.sent))
        if path == "/tokenize":
            return {"tokens": [2] * 300}
        rows = [{"index": n, "embedding": [1.0] + [0.0] * 767} for n in range(len(body["content"]))]
        return rows[:len(rows) - self.short]


@pytest.mark.parametrize("at", [1, 5, 8, 9])            # 토큰으로 바꾸는 요청 8개, 벡터를 만드는 요청 2개 가운데 몇 번째인가
@pytest.mark.parametrize("how", ["stop", "quit"])
def test_no_request_goes_out_after_quitting(tmp_path, how, at):
    """글 하나를 토큰으로 바꾸고 나눠 보내느라 요청이 여럿이다. 끄기 시작하면 그 사이라도 다음 요청을 보내지 않고, 중지는 읽던 파일까지만 읽는다."""
    root = folder_with(tmp_path, {"a.txt": LONG * 26, "b.txt": LONG * 60})
    made, done = [], []

    def seen(number):
        if number == at:
            (service.request_stop if how == "stop" else service.abort_engine)()

    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lambda: made.append(Requests(seen)) or made[-1])
    service.finished.connect(done.append)
    service.run([str(root)])
    with IndexStore(tmp_path / "index.sqlite") as store:
        found = states(store)
    assert len(made) == 1 and done[0]["stopped"] and len(made[0].sent) <= 10
    if how == "quit":
        assert len(made[0].sent) == at and set(found.values()) == {"pending"}
    else:
        assert found == {"a.txt": "done", "b.txt": "pending"}


def test_an_answer_without_all_the_vectors_is_an_error(tmp_path):
    """엔진이 성공이라고 답했지만 벡터가 모자란다: 벡터 없는 글을 다 읽었다고 적지 않는다."""
    root = folder_with(tmp_path, {"a.txt": LONG * 26})
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises((requests.RequestException, EngineUnstable)):       # 시험 자료의 답도 모자라다: 엔진 탓이다
            Indexer(store, lambda: Requests(short=1)).sync([root])
        assert states(store) == {"a.txt": "pending"}
        Indexer(store, lambda: Requests()).sync([root])
        assert store.db.execute("SELECT count(*), count(vec) FROM segments WHERE kind = 'chunk'").fetchone() == (8, 8)
