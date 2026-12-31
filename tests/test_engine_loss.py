"""색인하던 엔진이나 앱이 죽었을 때: 파일 탓이면 그 파일만 실패하고, 엔진 탓이면 아무 파일도 실패로 적지 않고 멈춘다 (가짜 엔진)."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import requests

from noseout import indexer, media, reading, services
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
            raise self.lab.error

    def embed_texts(self, texts):
        self._take("text", "\n".join(texts))
        return super().embed_texts(texts)

    def embed_image(self, path, budget=280):
        self._take("image", Path(path).name)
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


def failed_reason(report, name):
    return next(r for path, r in report.results.items() if path.endswith(name))


# 파일 탓


def test_file_that_kills_the_engine_fails_alone(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG * 2, "c.txt": LONG * 3})
    lab = Lab(lambda part, content: "KILL" in content)
    report, found = index(tmp_path, root, lab)
    assert found == {"a.txt": "failed", "b.txt": "done", "c.txt": "done"}
    assert failed_reason(report, "a.txt") == "failed: the engine stopped while reading this file, twice"
    assert len(lab.engines) == 5                      # 처음에 두 번, 다른 파일을 읽은 뒤 그 내용과 번갈아 두 번 더 끊긴다
    assert not list(tmp_path.glob("noseout-check-*"))


@pytest.mark.skipif(os.name != "nt", reason="경로 조회가 Windows 경로를 전제로 한다")
def test_failed_file_is_not_read_again_until_it_changes(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "KILL " + LONG, "b.txt": LONG})
    lab = Lab(lambda part, content: "KILL" in content)
    index(tmp_path, root, lab)
    again = Lab(lambda part, content: "KILL" in content)
    report, found = index(tmp_path, root, again)
    assert report.results == {} and not again.engines and found["a.txt"] == "failed"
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


def test_many_bad_files_do_not_stop_an_engine_that_has_worked(tmp_path):
    """같은 종류를 이미 읽어 낸 엔진이면, 나쁜 파일이 여럿 이어져도 멈추지 않는다."""
    bad = {f"bad{n}.txt": "KILL " + LONG * 5 for n in range(ENGINE_DOUBT + 2)}
    root = folder_with(tmp_path, {"a.txt": "short but real words here", **bad, "z.txt": LONG * 9})
    found = index(tmp_path, root, Lab(lambda part, content: "KILL" in content))[1]
    assert found == {"a.txt": "done", "z.txt": "done", **{name: "failed" for name in bad}}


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
    assert len(lab.engines) == 1 + 2 * ENGINE_DOUBT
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
        with pytest.raises(requests.ConnectionError):
            Indexer(store, lab).sync([root], should_stop=lambda: bool(stop))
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
def test_good_files_are_read_again_after_repeated_outages(tmp_path, monkeypatch, count, outages):
    root = folder_with(tmp_path, {f"{n}.txt": LONG for n in range(count)})
    for _ in range(outages):
        found = run_out(tmp_path, root, Lab(REAL_FILES_KILL))
        if count >= ENGINE_DOUBT:
            assert set(found.values()) == {"pending"}
    real = indexer.time.time
    monkeypatch.setattr(indexer.time, "time", lambda: real() + indexer.DOUBT_REST * (outages > indexer.DOUBT_TRIES))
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


def test_real_culprits_are_settled_against_content_read_before(tmp_path):
    """다른 새 파일이 없어도, 전에 읽은 내용을 엔진이 읽으면 파일 탓이다: 셋이 이어져도 멈추지 않고 다시 읽지도 않는다."""
    root = folder_with(tmp_path, {"good.txt": LONG})
    index(tmp_path, root, Lab())
    folder_with(tmp_path, {f"bad{n}.txt": "KILL" for n in range(ENGINE_DOUBT + 1)})
    kills = lambda part, content: "KILL" in content                       # noqa: E731
    assert set(index(tmp_path, root, Lab(kills))[1].values()) == {"done", "failed"}
    again = Lab(kills)
    assert index(tmp_path, root, again)[0].results == {} and not again.engines


def test_lone_culprit_does_not_come_back_every_time(tmp_path, monkeypatch):
    """견줄 내용이 없는 색인에 나쁜 파일 하나뿐이다: 몇 번만 다시 보고, 그 뒤로는 하루에 한 번. 다른 파일을 읽어 내면 바로 확정한다."""
    root = folder_with(tmp_path, {"bad.txt": "KILL"})
    kills = lambda part, content: "KILL" in content                       # noqa: E731
    for launches in (3, 2, 2):                        # 두 번째부터는 한 번만 읽어 본다(엔진을 새로 띄우는 것은 멀쩡한지 보려고)
        lab = Lab(kills)
        assert index(tmp_path, root, lab)[1] == {"bad.txt": "failed"} and len(lab.engines) == launches
    rested = Lab(kills)
    assert index(tmp_path, root, rested)[1] == {"bad.txt": "failed"} and not rested.engines
    real, days = indexer.time.time, [1]
    monkeypatch.setattr(indexer.time, "time", lambda: real() + days[0] * (indexer.DOUBT_REST + 60))
    tried = Lab(kills)
    assert index(tmp_path, root, tried)[1] == {"bad.txt": "failed"} and tried.engines
    days[0] = 2
    folder_with(tmp_path, {"good.txt": LONG})
    assert index(tmp_path, root, Lab(kills))[1] == {"bad.txt": "failed", "good.txt": "done"}
    days[0] = 4
    settled = Lab(kills)
    assert index(tmp_path, root, settled)[0].results == {} and not settled.engines


def test_file_blamed_early_is_read_once_more_when_the_engine_works(tmp_path):
    """맨 앞의 정상 파일이 잠깐의 장애에 두 번 걸렸다: 같은 색인 안에서 엔진이 돌아오면 그 파일도 읽는다."""
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": LONG * 5})
    lab = Lab()
    lab.kills = lambda part, content: len(lab.engines) <= 2 and "technician" in content
    assert index(tmp_path, root, lab)[1] == {"a.txt": "done", "b.txt": "done"}


def test_outage_after_another_file_was_read_blames_no_file(tmp_path):
    """a가 두 번 끊긴 뒤 b는 읽혔고, 그 직후 진짜 파일마다 끊긴다: 앞서 b를 읽었다는 것만으로 a를 탓하지 않는다."""
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": "OTHER words here " * 60})
    read = []
    lab = Lab(lambda part, content: "technician" in content or bool(read) and "OTHER" in content)
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(EngineUnstable):
            Indexer(store, lab).sync([root], progress=lambda d, t, path, r: read.append(path) if path.endswith("b.txt") else None)
        assert states(store) == {"a.txt": "pending", "b.txt": "done"}
    assert index(tmp_path, root, Lab())[1] == {"a.txt": "done", "b.txt": "done"}


@pytest.mark.parametrize("lost", [1, 2, 3])
def test_brief_losses_while_reading_a_good_file(tmp_path, lost):
    """정상 파일을 읽을 때 몇 번 끊겼지만 엔진은 곧 돌아온다. 견줄 내용이 없을 때 두 번, 다른 파일을 읽은 뒤 한 번까지는 그 자리에서 읽어 낸다."""
    root = folder_with(tmp_path, {"a.txt": LONG, "b.txt": "OTHER words here " * 60})
    left = [lost]

    def kills(part, content):
        if "technician" not in content or not left[0]:
            return False
        left[0] -= 1
        return True

    assert index(tmp_path, root, Lab(kills))[1] == {"a.txt": "done", "b.txt": "done"}


def test_culprit_is_not_compared_with_its_own_old_content(tmp_path):
    """버전이 바뀌어 다시 읽는 파일이 이제 엔진을 끊는다. 남아 있는 자기 옛 내용으로 견주면 늘 엔진 탓이 되어 색인이 그 파일에서 되풀이해 멈춘다."""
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
            with pytest.raises(EngineUnstable):
                Indexer(store, Lab(kills)).sync([root], progress=lambda *a: read.append(a[3]))
            assert states(store) == {"long.txt": "partial"}
        Indexer(store, Lab()).sync([root])
        assert store.db.execute("SELECT state, detail FROM files").fetchall() == [("done", None)]
        chunks = [int(n) for (n,) in store.db.execute("SELECT loc FROM segments WHERE kind = 'chunk' ORDER BY loc")]
        assert chunks == list(range(1, len(chunks) + 1)) and len(chunks) > DOC_STEP


def test_pictures_are_compared_with_a_picture_read_before(tmp_path):
    root = pictures(tmp_path / "chosen", ["good.png"])
    index(tmp_path, root, Lab())
    pictures(root, [f"new{n}.png" for n in range(4)])
    outage = Lab(lambda part, content: content.endswith(".png") and content != "control.png")
    assert set(run_out(tmp_path, root, outage).values()) == {"done", "pending"}
    found = index(tmp_path, root, Lab(lambda part, content: content == "new1.png"))[1]
    assert found == {"good.png": "done", "new0.png": "done", "new1.png": "failed", "new2.png": "done", "new3.png": "done"}
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("noseout-")]


def test_recordings_are_compared_with_a_recording_read_before(tmp_path, monkeypatch):
    root = tmp_path / "chosen"
    root.mkdir()
    (root / "good.wav").write_bytes(b"good")

    def windows(path, folder, duration, should_stop=None):
        out = folder / f"{Path(path).stem}.wav"
        out.write_bytes(b"x")
        yield media.Piece(str(out), 0.0, 30.0)

    monkeypatch.setattr(media, "probe", lambda path, should_stop=None: (30.0, True, False))
    monkeypatch.setattr(media, "audio_windows", windows)
    monkeypatch.setattr(LabEngine, "embed_audio", lambda self, path: self._take("audio", Path(path).name)
                        or FakeEmbedder.embed_texts(self, ["x"])[0], raising=False)
    assert index(tmp_path, root, Lab())[1] == {"good.wav": "done"}
    (root / "new.wav").write_bytes(b"new one")
    assert run_out(tmp_path, root, Lab(lambda part, content: content != "control.wav"))["new.wav"] == "pending"
    assert index(tmp_path, root, Lab(lambda part, content: content == "new.wav"))[1]["new.wav"] == "failed"
    settled = Lab()
    index(tmp_path, root, settled)
    assert not settled.engines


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
        assert Indexer(store, settled).sync([root]).results == {} and not settled.engines


def test_older_lone_culprit_is_read_once_and_then_rests(tmp_path, monkeypatch):
    """이전 버전이 실패로 적은 파일 하나뿐이라 견줄 내용이 없다: 한 번만 다시 읽고, 또 끊기면 하루에 한 번만 읽는다."""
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
        assert index(tmp_path, root, lab)[1] == {"bad.txt": "failed"}
        launches.append(len(lab.engines))
    assert launches == [2, 0, 0, 2, 0]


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
        extractors.read_text = lambda path: os._exit(9) if path.endswith({name!r}) else real(path)
        Indexer(IndexStore({str(tmp_path / "index.sqlite")!r}), FakeEmbedder()).sync([{str(root)!r}])
    """
    assert subprocess.run([sys.executable, "-c", textwrap.dedent(code)], timeout=60).returncode == 9


def test_file_that_ended_the_app_is_skipped_next_time(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG * 5, "c.txt": LONG * 9})
    die_while_reading(tmp_path, root, "a.txt")
    note = reading.location(tmp_path / "index.sqlite")
    assert note.exists()
    lab = Lab(lambda part, content: pytest.fail("다시 읽으면 안 된다") if "short" in content else False)
    report, found = index(tmp_path, root, lab)
    assert found == {"a.txt": "failed", "b.txt": "done", "c.txt": "done"} and not note.exists()
    assert failed_reason(report, "a.txt") == "failed: the app closed while reading this file"


def test_file_that_ended_the_app_is_read_again_after_it_changes(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG})
    die_while_reading(tmp_path, root, "a.txt")
    (root / "a.txt").write_text("repaired text", encoding="utf-8")
    assert index(tmp_path, root, Lab())[1] == {"a.txt": "done", "b.txt": "done"}


def test_power_cut_gives_the_file_one_more_try_at_the_end(tmp_path, monkeypatch):
    root = folder_with(tmp_path, {"a.txt": "short", "b.txt": LONG * 5})
    die_while_reading(tmp_path, root, "a.txt")
    note = reading.location(tmp_path / "index.sqlite")
    left = note.read_text(encoding="utf-8")
    monkeypatch.setattr(reading, "_started_at", lambda: 1e6)               # 그 뒤 Windows가 다시 켜졌다
    order = []
    with IndexStore(tmp_path / "index.sqlite") as store:
        stop = lambda: len(order) == 1                                     # noqa: E731
        Indexer(store, FakeEmbedder()).sync([root], should_stop=stop,
                                            progress=lambda d, t, path, r: order.append(Path(path).name))
        assert order == ["b.txt"] and states(store) == {"a.txt": "pending", "b.txt": "done"}
        note.write_text(left, encoding="utf-8")                            # 다시 읽다가 또 죽었다
        Indexer(store, FakeEmbedder()).sync([root])
        assert states(store)["a.txt"] == "failed"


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
    assert reading.take(tmp_path / "index.sqlite") == {"path": "x", "size": 1, "mtime": 2.0, "restarted": False}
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
