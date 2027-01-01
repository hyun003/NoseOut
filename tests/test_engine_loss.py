"""색인하던 엔진이나 앱이 죽었을 때: 파일 탓이면 그 파일만 실패하고, 엔진 탓이면 아무 파일도 실패로 적지 않고 멈춘다 (가짜 엔진)."""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
import requests

from noseout import indexer, reading, retries, services
from noseout.extractors import name_of
from noseout.indexer import DOC_STEP, ENGINE_DOUBT, EngineUnstable, Indexer
from noseout.store import IndexStore
from test_index_isolation import states
from test_review_fixes import LONG, FakeEmbedder, folder_with

LOST = requests.ConnectionError("connection reset")


class Lab:
    """엔진을 띄우는 함수. `kills(part, content)`가 참인 입력을 받으면 그 엔진이 죽는다. content는 글이면 본문, 그림이면 파일 이름."""

    def __init__(self, kills=lambda part, content: False, error=LOST):
        self.kills, self.error, self.engines, self.start_errors = kills, error, [], []

    def __call__(self):
        assert all(e.closed for e in self.engines), "앞 엔진을 닫지 않고 새로 띄웠다"
        if self.start_errors and len(self.engines) >= 1:
            raise self.start_errors.pop(0)
        self.engines.append(LabEngine(self))
        return self.engines[-1]


class LabEngine(FakeEmbedder):
    def __init__(self, lab):
        super().__init__()
        self.lab, self.dead, self.closed = lab, False, False

    def _take(self, part, content):
        assert not self.closed
        if self.dead or self.lab.kills(part, content):
            self.dead = True
            raise type(self.lab.error)(*self.lab.error.args)       # 같은 오류 객체를 다시 던지면 호출 기록이 쌓여 로그가 점점 느려진다

    def embed_texts(self, texts):
        self._take("text", "\n".join(texts))
        return super().embed_texts(texts)

    def embed_image(self, path, budget=280):
        self._take("image", Path(name_of(path)).name)
        return super().embed_image(path, budget)

    def close(self):
        self.closed = True


def pictures(root, names):
    from PIL import Image

    root.mkdir(exist_ok=True)
    for name in names:
        Image.effect_noise((300, 200), 80).convert("RGB").save(root / name)
    return root


def index(tmp_path, root, lab, **options):
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, lab, **options).sync([root])
        return report, states(store)


def automatic(tmp_path, root, lab):
    """자동 갱신 한 번(앱을 켤 때 놓친 변경 확인)."""
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    service.run_changes([str(root)], [], [str(root)])
    service.release_engine()
    with IndexStore(tmp_path / "index.sqlite") as store:
        return states(store)


def failed_reason(report, name):
    return next(r for path, r in report.results.items() if path.endswith(name))


# 파일 탓


def test_file_that_kills_the_engine_fails_alone(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG * 2, "c.txt": LONG * 3})
    lab = Lab(lambda part, content: "KILL" in content)
    report, found = index(tmp_path, root, lab)
    assert found == {"a.txt": "failed", "b.txt": "done", "c.txt": "done"}
    assert failed_reason(report, "a.txt") == "failed: the engine stopped while reading this file, twice"
    assert len(lab.engines) == 3                      # 제 차례에 한 번, 다른 파일을 읽은 뒤 맨 끝에서 한 번 더 끊긴다
    assert not list(tmp_path.glob("noseout-check-*"))


@pytest.mark.skipif(os.name != "nt", reason="경로 조회가 Windows 경로를 전제로 한다")
def test_failed_file_costs_one_launch_each_time_the_user_asks(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG})
    launches = []
    for _ in range(5):
        lab = Lab(lambda part, content: "KILL" in content)
        assert index(tmp_path, root, lab)[1] == {"a.txt": "failed", "b.txt": "done"}
        launches.append(len(lab.engines))
    assert launches == [3, 1, 1, 1, 1]                # 맨 끝에 한 번 다시 읽어 볼 뿐이다
    lab = Lab()
    assert automatic(tmp_path, root, lab)["a.txt"] == "failed" and not lab.engines      # 자동 갱신은 하루를 쉰다
    (root / "a.txt").write_text("repaired " + LONG, encoding="utf-8")
    assert index(tmp_path, root, Lab())[1] == {"a.txt": "done", "b.txt": "done"}


def test_engine_that_does_not_answer_is_reported_as_such(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG * 2})
    report, found = index(tmp_path, root, Lab(lambda part, content: "KILL" in content, requests.ReadTimeout("300 s")))
    assert found == {"a.txt": "failed", "b.txt": "done"} and "in time" in failed_reason(report, "a.txt")


def test_long_file_keeps_what_was_read_before_the_bad_part(tmp_path):
    text = "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(DOC_STEP + 20))
    root = folder_with(tmp_path, {"long.txt": text, "short.txt": LONG})
    report, found = index(tmp_path, root, Lab(lambda part, content: f"Part {DOC_STEP + 10}." in content))
    assert found == {"long.txt": "done", "short.txt": "done"}
    assert failed_reason(report, "long.txt").startswith(f"done: stopped at {DOC_STEP}")


def test_one_bad_picture_among_good_texts(tmp_path):
    root = pictures(folder_with(tmp_path, {"b.txt": LONG, "c.txt": LONG}), ["bad.png", "good.png"])
    found = index(tmp_path, root, Lab(lambda part, content: content == "bad.png"))[1]
    assert found == {"bad.png": "failed", "good.png": "done", "b.txt": "done", "c.txt": "done"}


def test_many_bad_files_do_not_keep_the_others_from_being_read(tmp_path):
    """나쁜 파일이 이어지면 엔진을 의심해 멈추지만, 색인을 되풀이하면 나머지를 모두 읽는다."""
    bad = {f"bad{n}.txt": "KILL " + LONG * 5 for n in range(ENGINE_DOUBT + 2)}
    root = folder_with(tmp_path, {"a.txt": "short but real words here", **bad, "z.txt": LONG * 9})
    launches = []
    for _ in range(7):
        lab = Lab(lambda part, content: "KILL" in content)
        found = run_out(tmp_path, root, lab)
        launches.append(len(lab.engines))
        assert found["a.txt"] == "done" and (len(launches) == 1 or found["z.txt"] == "done")
    assert set(found.values()) == {"done", "failed"} and max(launches) <= retries.LAUNCHES


# 잠깐의 장애


def test_engine_that_died_once_is_launched_again_and_the_file_is_read(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "ONCE " + LONG, "b.txt": LONG * 2})
    lab = Lab()
    lab.kills = lambda part, content: "ONCE" in content and len(lab.engines) == 1
    report, found = index(tmp_path, root, lab)
    assert found == {"a.txt": "done", "b.txt": "done"} and len(lab.engines) == 2


# 엔진 탓: 어떤 파일도 실패로 적지 않는다


def test_broken_engine_stops_everything_and_blames_no_file(tmp_path):
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(6)})
    lab = Lab(lambda part, content: True)
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(requests.ConnectionError):
            Indexer(store, lab).sync([root])
        assert set(states(store).values()) == {"pending"}
    assert len(lab.engines) == 2                      # 파일마다 되풀이하지 않는다
    assert set(index(tmp_path, root, Lab())[1].values()) == {"done"}        # 엔진이 돌아오면 모두 이어서


def test_engine_with_a_broken_picture_part(tmp_path):
    """글은 되지만 그림은 무엇을 보내도 죽는다."""
    root = pictures(folder_with(tmp_path, {"b.txt": LONG}), ["1.png", "2.png", "3.png"])
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(requests.ConnectionError):
            Indexer(store, Lab(lambda part, content: part == "image")).sync([root])
        assert {s for name, s in states(store).items() if name.endswith(".png")} == {"pending"}


def test_engine_that_only_handles_ordinary_input(tmp_path):
    """평범한 입력은 되는데 진짜 파일은 모두 죽는다: 몇 개만 겪고 멈추며, 실패로 적었던 것도 되돌린다."""
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(8)})
    lab = Lab(lambda part, content: "technician" in content)
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(EngineUnstable):
            Indexer(store, lab).sync([root])
        assert set(states(store).values()) == {"pending"}
    assert len(lab.engines) == ENGINE_DOUBT
    assert set(index(tmp_path, root, Lab())[1].values()) == {"done"}


def test_bad_files_at_the_front_block_only_the_first_run(tmp_path):
    """맨 앞의 파일들이 정말로 나쁜 경우: 처음 한 번은 엔진을 의심해 멈추지만, 다음에는 나머지를 먼저 읽고 끝까지 간다."""
    bad = {f"a{n}.txt": "KILL" for n in range(ENGINE_DOUBT)}
    root = folder_with(tmp_path, {**bad, "y.txt": LONG * 20, "z.txt": LONG * 20})
    kills = lambda part, content: "KILL" in content                       # noqa: E731
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(EngineUnstable):
            Indexer(store, Lab(kills)).sync([root])
        assert set(states(store).values()) == {"pending"}
        order = []
        Indexer(store, Lab(kills)).sync([root], progress=lambda d, t, path, r: order.append(Path(path).name))
        assert set(order[:2]) == {"y.txt", "z.txt"}
        assert states(store) == {"y.txt": "done", "z.txt": "done", **{name: "failed" for name in bad}}


def test_engine_that_cannot_be_launched_again(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL", "b.txt": LONG * 9})
    lab = Lab(lambda part, content: "KILL" in content)
    lab.start_errors = [RuntimeError("llama-server exited with 1")]
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(RuntimeError, match="llama-server exited"):
            Indexer(store, lab).sync([root])
        assert set(states(store).values()) == {"pending"}
        order = []                                    # 다음 색인은 같은 파일부터 다시 시작하지 않는다
        Indexer(store, Lab()).sync([root], progress=lambda d, t, path, r: order.append(Path(path).name))
        assert order == ["b.txt", "a.txt"] and set(states(store).values()) == {"done"}


def test_quitting_does_not_launch_the_engine_again(tmp_path):
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG})
    stop = []
    lab = Lab()
    lab.kills = lambda part, content: stop.append(True) or True
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert Indexer(store, lab).sync([root], should_stop=lambda: bool(stop)).stopped
        assert set(states(store).values()) == {"pending"} and len(lab.engines) == 1


def test_service_reports_an_unstable_engine_and_leaves_no_engine(tmp_path):
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(5)})
    lab = Lab(lambda part, content: "technician" in content)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    failed, finished = [], []
    service.failed.connect(failed.append)
    service.finished.connect(finished.append)
    service.run([str(root)])
    assert not finished and "실패로 적지 않았습니다" in failed[0] and all(e.closed for e in lab.engines)
    lab.kills = lambda part, content: "KILL" in content
    (root / "0.txt").write_text("KILL", encoding="utf-8")
    service.run([str(root)])
    assert finished[-1]["failed"] == 1 and finished[-1]["done"] == 4


# 같은 엔진 장애가 이어지다가 돌아왔을 때

REAL_FILES_KILL = lambda part, content: "technician" in content            # noqa: E731  평범한 입력만 되는 엔진


def run_out(tmp_path, root, lab):
    """엔진이 고장 난 채 한 번 색인한다. 멈추든 끝까지 가든 상태를 돌려준다."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        try:
            Indexer(store, lab).sync([root])
        except EngineUnstable:
            pass
        return states(store)


@pytest.mark.parametrize("count, outages", [(1, 2), (2, 2), (4, 2), (7, 2), (2, 5), (4, 5)])
def test_good_files_are_read_again_after_repeated_outages(tmp_path, count, outages):
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(count)})
    for outage in range(outages):
        found = run_out(tmp_path, root, Lab(REAL_FILES_KILL))
        if count >= ENGINE_DOUBT and not outage:
            assert set(found.values()) == {"pending"}
    assert set(index(tmp_path, root, Lab())[1].values()) == {"done"}


def test_engine_that_breaks_after_reading_some_files(tmp_path):
    """앞의 파일은 읽었고 그 뒤로 진짜 파일마다 죽는다: 성공한 적이 있다고 뒤의 파일을 탓하지 않는다."""
    root = folder_with(tmp_path, {"a.txt": "short but real words here", **{f"b{n}.txt": LONG * 2 for n in range(5)}})
    lab = Lab()
    lab.kills = lambda part, content: bool(done) and ("technician" in content or "real words" in content)
    done = []
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(EngineUnstable):
            Indexer(store, lab).sync([root], progress=lambda *a: done.append(a[2]))
        assert states(store) == {"a.txt": "done", **{f"b{n}.txt": "pending" for n in range(5)}}
    assert set(index(tmp_path, root, Lab())[1].values()) == {"done"}


def test_lone_culprit_does_not_come_back_every_time(tmp_path, monkeypatch):
    """나쁜 파일 하나뿐이다: 자동 갱신은 하루에 한 번만 읽는다."""
    root = folder_with(tmp_path, {"bad.txt": "KILL"})
    real, launches = indexer.time.time, []
    for days in (0, 0, 0, 0, 0, 1, 1, 2, 2):
        later = days * (indexer.DOUBT_REST + 60)
        monkeypatch.setattr(indexer.time, "time", lambda later=later: real() + later)
        lab = Lab(lambda part, content: "KILL" in content)
        assert (automatic(tmp_path, root, lab) if launches else index(tmp_path, root, lab)[1]) == {"bad.txt": "failed"}
        launches.append(len(lab.engines))
    assert launches == [3, 0, 0, 0, 0, 1, 0, 1, 0]


@pytest.mark.parametrize("outages", [1, 2, 3, 5])
@pytest.mark.parametrize("bad", [(0, 1, 2), (3, 4, 5), (0, 1, 2, 3, 4)])
def test_good_files_get_their_turn_while_others_keep_killing_the_engine(tmp_path, outages, bad):
    """모든 파일에서 엔진이 끊기다가 일부만 정상으로 돌아온다. 먼저 읽히는 쪽이 계속 끊어도, 두 번째 색인까지는 정상인 파일의 차례가 온다."""
    root = folder_with(tmp_path, {f"{n}.txt": ("KILL " if n in bad else "GOOD ") + LONG for n in range(6)})
    for _ in range(outages):
        run_out(tmp_path, root, Lab(REAL_FILES_KILL))
    launches = []
    for run in range(6):                              # 색인기와 색인 파일을 매번 새로 연다(앱을 다시 켠 것과 같다)
        lab = Lab(lambda part, content: "KILL" in content)
        found = run_out(tmp_path, root, lab)
        launches.append(len(lab.engines))
        assert not run or {found[f"{n}.txt"] for n in range(6) if n not in bad} == {"done"}
    assert found == {f"{n}.txt": "failed" if n in bad else "done" for n in range(6)}
    assert max(launches) <= ENGINE_DOUBT + 1 and launches[-1] == len(bad)        # 실패로 적은 뒤로는 파일마다 한 번이다


def test_file_blamed_early_is_read_once_more_when_the_engine_works(tmp_path):
    """맨 앞의 정상 파일이 잠깐의 장애에 두 번 걸렸다: 같은 색인 안에서 엔진이 돌아오면 그 파일도 읽는다."""
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG * 5})
    lab = Lab()
    lab.kills = lambda part, content: len(lab.engines) <= 2 and "technician" in content
    assert index(tmp_path, root, lab)[1] == {"a.txt": "done", "b.txt": "done"}


@pytest.mark.parametrize("lost", [1, 2, 3])
def test_brief_losses_while_reading_a_good_file(tmp_path, lost):
    """정상 파일을 읽을 때 몇 번 끊겼지만 엔진은 곧 돌아온다. 한 번은 그 색인에서, 그보다 많으면 그 뒤 색인에서 읽어 낸다."""
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": "OTHER words here " * 60})
    left = [lost]

    def kills(part, content):
        if "technician" not in content or not left[0]:
            return False
        left[0] -= 1
        return True

    for run in (1, 2, 3):
        assert index(tmp_path, root, Lab(kills))[1] == {"a.txt": "done" if run >= lost else "failed", "b.txt": "done"}


def test_culprit_that_was_read_before_keeps_its_old_content(tmp_path):
    """버전이 바뀌어 다시 읽는 파일이 이제 엔진을 끊는다: 전에 읽은 내용은 계속 검색된다."""
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG * 5})
    index(tmp_path, root, Lab())
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.db.execute("UPDATE files SET state = 'pending'")
        store.commit()
    found = index(tmp_path, root, Lab(lambda part, content: "KILL" in content))
    assert found[1] == {"a.txt": "done", "b.txt": "done"} and "kept previous index" in failed_reason(found[0], "a.txt")


def test_rest_of_a_long_file_survives_an_outage(tmp_path):
    text = "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(DOC_STEP + 20))
    root = folder_with(tmp_path, {"long.txt": text})
    kills = lambda part, content: bool(read) and "technician" in content   # noqa: E731
    read = []
    with IndexStore(tmp_path / "index.sqlite") as store:
        for _ in range(2):
            Indexer(store, Lab(kills)).sync([root], progress=lambda *a: read.append(a[3]))
            assert store.db.execute("SELECT state, detail FROM files").fetchall() == [
                ("done", f"read to {DOC_STEP}, not after: {indexer.ENGINE_STOPPED}")]     # 앞부분은 그대로 검색된다
        Indexer(store, Lab()).sync([root])
        assert store.db.execute("SELECT state, detail FROM files").fetchall() == [("done", None)]
        chunks = [int(n) for (n,) in store.db.execute("SELECT loc FROM segments WHERE kind = 'chunk' ORDER BY loc")]
        assert chunks == list(range(1, len(chunks) + 1)) and len(chunks) > DOC_STEP


# 이전 버전이 장애 때 잘못 실패로 적은 색인


@pytest.mark.parametrize("reason", [indexer.ENGINE_STOPPED, indexer.ENGINE_SILENT])
def test_older_index_with_wrongly_failed_files_recovers_once(tmp_path, reason):
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG * 2, "bad.txt": "KILL", "ok.txt": LONG * 3, "other.txt": LONG})
    kills = lambda part, content: "KILL" in content                       # noqa: E731
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync([root])
        for name, why in (("a.txt", reason), ("b.txt", reason), ("bad.txt", reason), ("other.txt", "unreadable")):
            file = store.file_at(str(root / name))[1][0]
            store.clear_content(file)
            store.finish(file, "failed", why)
        store.commit()
        before = store.db.execute("SELECT * FROM files WHERE path LIKE '%ok.txt' OR path LIKE '%other.txt'").fetchall()
        report = Indexer(store, Lab(kills)).sync([root])
        assert states(store) == {"a.txt": "done", "b.txt": "done", "bad.txt": "failed", "ok.txt": "done", "other.txt": "failed"}
        assert {Path(p).name for p in report.results} == {"a.txt", "b.txt", "bad.txt"}
        assert store.db.execute("SELECT * FROM files WHERE path LIKE '%ok.txt' OR path LIKE '%other.txt'").fetchall() == before
    settled = Lab(kills)
    assert automatic(tmp_path, root, settled)["bad.txt"] == "failed" and not settled.engines


def test_older_lone_culprit_is_read_once_and_then_rests(tmp_path, monkeypatch):
    """이전 버전이 실패로 적은 파일 하나뿐이다: 자동 갱신이 한 번 다시 읽고, 또 끊기면 하루에 한 번만 읽는다."""
    root = folder_with(tmp_path, {"bad.txt": "KILL"})
    kills = lambda part, content: "KILL" in content                       # noqa: E731
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync([root])
        file = store.file_at(str(root / "bad.txt"))[1][0]
        store.clear_content(file)
        store.finish(file, "failed", indexer.ENGINE_STOPPED)
        store.commit()
    launches = []
    for days in (0, 0, 0, 2, 2):
        real = 1.8e9 + days * indexer.DOUBT_REST
        monkeypatch.setattr(indexer.time, "time", lambda: real)
        monkeypatch.setattr("noseout.store.time.time", lambda: real)
        lab = Lab(kills)
        assert automatic(tmp_path, root, lab) == {"bad.txt": "failed"}
        launches.append(len(lab.engines))
    assert launches == [1, 0, 0, 1, 0]


@pytest.mark.parametrize("marks", [{"suspect": "engine"}, {"suspect": "app"}, {"tries": 1}, {"tries": 3}, {"cut": 1.0, "lost": "text"}, {"new": 1}],
                         ids=lambda marks: " ".join(marks))
@pytest.mark.parametrize("auto", [False, True], ids=["asked", "auto"])
def test_long_file_cut_in_an_older_version_is_read_to_the_end(tmp_path, marks, auto):
    """이전 버전이 중간까지 읽다가 끊긴 긴 문서: 어떤 표시가 남아 있든 나머지를 읽는다. 앞부분만 검색되는 채로 남지 않는다."""
    root = folder_with(tmp_path, {"long.txt": "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(DOC_STEP + 20))})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync([root], finish_long=False)
        info = store.info(1)
        assert info["read_to"] == str(DOC_STEP) and int(info["chunks"]) > DOC_STEP
        store.finish(1, "partial", "read to 40 of 72", {**info, **marks})
        store.db.execute("UPDATE files SET indexed_at = indexed_at - 90000")
        store.commit()
    automatic(tmp_path, root, Lab()) if auto else index(tmp_path, root, Lab())
    with IndexStore(tmp_path / "index.sqlite") as store:
        read = [int(n) for (n,) in store.db.execute("SELECT loc FROM segments WHERE kind = 'chunk' ORDER BY loc")]
        assert read == list(range(1, int(info["chunks"]) + 1)) and states(store) == {"long.txt": "done"}


def test_older_index_with_a_cut_long_file_is_read_to_the_end(tmp_path):
    text = "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(DOC_STEP + 20))
    root = folder_with(tmp_path, {"long.txt": text})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync([root], finish_long=False)
        file, info = store.db.execute("SELECT id, info FROM files").fetchone()
        info = {k: v for k, v in store.info(file).items() if not k.startswith("read_")}
        store.finish(file, "done", f"read to {DOC_STEP}, not after: {indexer.ENGINE_STOPPED}", info)
        store.commit()
        Indexer(store, Lab()).sync([root])
        assert store.db.execute("SELECT state, detail FROM files").fetchall() == [("done", None)]
        assert store.db.execute("SELECT count(*) FROM segments WHERE kind = 'chunk'").fetchone()[0] == int(info["chunks"])


# 앱이 통째로 죽었을 때


def die_while_reading(tmp_path, root, name):
    """다른 프로세스에서 색인하다가 그 파일을 읽는 도중 프로세스가 사라진다."""
    code = f"""
        import os, sys
        sys.path[:0] = {[str(Path(__file__).parent), str(Path(__file__).resolve().parents[1] / "src")]!r}
        from noseout import extractors
        from noseout.indexer import Indexer
        from noseout.store import IndexStore
        from test_review_fixes import FakeEmbedder
        real = extractors.read_text
        extractors.read_text = lambda file: os._exit(9) if file.name.endswith({name!r}) else real(file)
        Indexer(IndexStore({str(tmp_path / "index.sqlite")!r}), FakeEmbedder()).sync([{str(root)!r}])
    """
    assert subprocess.run([sys.executable, "-c", textwrap.dedent(code)], timeout=60).returncode == 9


def test_file_that_keeps_ending_the_app_is_read_once_a_month(tmp_path, monkeypatch):
    """읽을 때마다 앱이 죽는 파일: 다음 색인은 나머지를 다 읽은 뒤 맨 끝에 한 번 더 읽는다. 또 죽으면 한 달을 쉰다."""
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG * 5, "c.txt": LONG * 9})
    note = reading.location(tmp_path / "index.sqlite")
    die_while_reading(tmp_path, root, "a.txt")
    assert note.exists()
    die_while_reading(tmp_path, root, "a.txt")
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert states(store) == {"a.txt": "pending", "b.txt": "done", "c.txt": "done"}
    lab = Lab(lambda part, content: pytest.fail("다시 읽으면 안 된다") if "short" in content else False)
    report, found = index(tmp_path, root, lab)
    assert found == {"a.txt": "failed", "b.txt": "done", "c.txt": "done"} and not note.exists()
    assert failed_reason(report, "a.txt") == "failed: the app closed while reading this file"
    real = time.time
    for days, state in ((29, "failed"), (31, "done")):
        monkeypatch.setattr(time, "time", lambda: real() + days * 24 * 3600)
        assert index(tmp_path, root, Lab())[1]["a.txt"] == state


def test_file_read_when_the_app_was_closed_by_force_is_read_next_time(tmp_path):
    """멀쩡한 파일을 읽던 순간에 앱이 꺼졌을 뿐이다: 다음 색인이 나머지를 읽은 뒤에 읽는다."""
    root, order = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG * 5}), []
    die_while_reading(tmp_path, root, "a.txt")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root], progress=lambda d, t, path, r: order.append(Path(path).name))
        assert order == ["b.txt", "a.txt"] and set(states(store).values()) == {"done"}
        assert store.db.execute("SELECT info FROM files WHERE path LIKE '%a.txt'").fetchone()[0] == '{"chunks": "1", "chars": "5"}'


def test_file_that_ended_the_app_is_read_again_after_it_changes(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG})
    die_while_reading(tmp_path, root, "a.txt")
    (root / "a.txt").write_text("repaired text", encoding="utf-8")
    assert index(tmp_path, root, Lab())[1] == {"a.txt": "done", "b.txt": "done"}


def test_index_of_a_version_that_gave_up_on_such_files(tmp_path):
    """이전 버전은 앱이 죽은 파일을 영영 실패로 두거나(실패) 정전이면 한 번 미뤘다(suspect). 둘 다 지금 규칙으로 잇는다."""
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": "brief"})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        for name, state, detail, info in (("a.txt", "failed", retries.APP_CLOSED, None), ("b.txt", "pending", None, {"tries": 1, "suspect": "app"})):
            file = store.file_at(str(root / name))[1][0]
            store.clear_content(file)
            store.finish(file, state, detail, info)
        store.commit()
        Indexer(store, FakeEmbedder()).sync([root])
        assert set(states(store).values()) == {"done"}


def test_note_is_gone_after_reading_and_when_quitting(tmp_path):
    file = reading.location(tmp_path / "index.sqlite")
    seen = []
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG})
    index(tmp_path, root, Lab(lambda part, content: seen.append(file.exists())))
    assert seen == [True, True] and not file.exists()
    note = reading.ReadingNote()
    note.begin(tmp_path / "index.sqlite", "x", 1, 2.0)
    note.hold()                                       # 정상 종료를 시작했다: 여기서 끊겨도 파일 탓이 아니다
    assert not file.exists()
    note.unfinished()                                 # 끝내 돌아오지 않았다
    assert reading.take(tmp_path / "index.sqlite") == {"path": "x", "size": 1, "mtime": 2.0}
    note.end()
    file.write_text('{"path": "x", "si', encoding="utf-8")                 # 반쯤 적힌 쪽지
    assert reading.take(tmp_path / "index.sqlite") is None and not file.exists()


def test_quitting_stops_between_pdf_pages(tmp_path, test_data):
    root = tmp_path / "chosen"
    root.mkdir()
    (root / "lease.pdf").write_bytes((test_data / "documents" / "lease_agreement.pdf").read_bytes())
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, FakeEmbedder(), cancelled=lambda: True).sync([root])
        assert report.stopped and states(store) == {"lease.pdf": "pending"}
