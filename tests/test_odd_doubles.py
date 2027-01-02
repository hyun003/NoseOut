"""두 번 든 파일을 하나로 합칠 때의 잘못된 벡터(store.ODD), 잘못된 문장과 비운 구간이 함께 있는 받아쓰기."""

import os
import sqlite3
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from noseout import engine, services, transcripts  # noqa: E402
from noseout.devices import NotNow  # noqa: E402
from noseout.indexer import Indexer, check_versions  # noqa: E402
from noseout.store import ODD, SPEECH_GAPS, IndexStore  # noqa: E402
from speech_lab import Voices, lab, said  # noqa: E402,F401
from test_bad_vectors import Raw  # noqa: E402
from test_index_isolation import states  # noqa: E402
from test_odd_rows import ODDS  # noqa: E402
from test_retry_rules import LONG  # noqa: E402
from test_same_path import as_before, joined, of_kind, video  # noqa: E402
from test_transcripts import SPOKEN, later  # noqa: E402


@pytest.fixture
def twice(tmp_path):
    """`twice(한쪽, 다른 쪽)`: 한 영상을 두 표기로 읽은 색인. 저마다 (장면, 소리, {종류: 잘못된 행의 수}, 상태)."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    store = IndexStore(tmp_path / "index.sqlite")
    check_versions(store)
    store.ensure_path_index()
    store.ensure_odd_index()

    def make(*sides, value=b"\0" * 1536, spoken=(None, None)):
        ids = []
        for at, ((scenes, sound, odd, state), spelled, text) in enumerate(zip(sides, (root / "École.mp4", file), spoken)):
            ids.append(video(store, file, state, scenes, sound, spelled=spelled, indexed=100.0 + at, spoken=text))
            for kind, count in odd.items():
                store.db.execute("""UPDATE segments SET vec = ? WHERE id IN (SELECT id FROM segments WHERE file = ? AND kind = ? ORDER BY id LIMIT ?)""",
                                 (value, ids[-1], kind, count))
        store.commit()
        return ids

    make.store, make.file = store, file
    yield make
    store.close()


def state(store) -> str:
    return store.db.execute("SELECT state FROM files").fetchone()[0]


def odd(store) -> int:
    return store.db.execute(f"SELECT COUNT(*) FROM segments WHERE {ODD}").fetchone()[0]


@pytest.mark.parametrize("value", ODDS.values(), ids=ODDS)
@pytest.mark.parametrize("bad_first", [True, False])
@pytest.mark.parametrize("bad", [(4, 3, {"frame": 1}, "done"), (4, 3, {"frame": 4, "audio": 3}, "done"), (5, 3, {"frame": 3}, "done"),
                                 (4, 3, {"audio": 1}, "partial")])
def test_a_side_with_odd_vectors_does_not_beat_a_whole_one(twice, value, bad_first, bad):
    """줄의 수가 같거나 많아도, 나중에 읽었어도. 온전한 쪽의 것만 남으므로 다시 읽지 않는다."""
    whole = (4, 3, {}, "done")
    ids = twice(*[bad, whole][::1 if bad_first else -1], value=value)
    want = {kind: of_kind(twice.store, ids[1 if bad_first else 0], kind) for kind in bad[2]}        # 둘 다 온전한 종류는 어느 쪽이든 같다
    left = joined(twice.store)
    assert {kind: of_kind(twice.store, left, kind) for kind in want} == want and not odd(twice.store) and state(twice.store) == "done"
    assert [len(of_kind(twice.store, left, kind)) for kind in ("frame", "audio")] == [4, 3]


@pytest.mark.parametrize("bad_first", [True, False])
def test_rows_already_waiting_to_be_read_again_do_not_beat_a_whole_one(twice, bad_first):
    """잘못된 벡터를 비우고 다시 읽을 것으로 둔 행(reread_odd)도 같다."""
    sides = [(5, 3, {"frame": 2}, "done"), (4, 3, {}, "done")][::1 if bad_first else -1]
    ids = twice(*sides)
    assert twice.store.reread_odd() == 1
    want = of_kind(twice.store, ids[1 if bad_first else 0], "frame")
    assert of_kind(twice.store, joined(twice.store), "frame") == want and state(twice.store) == "done"


@pytest.mark.parametrize("swap", [True, False])
def test_each_kind_comes_from_its_whole_side(twice, swap):
    ids = twice(*[(4, 3, {"frame": 1}, "done"), (4, 3, {"audio": 1}, "done")][::-1 if swap else 1])
    want = of_kind(twice.store, ids[1 - swap], "frame"), of_kind(twice.store, ids[int(swap)], "audio")
    left = joined(twice.store)
    assert (of_kind(twice.store, left, "frame"), of_kind(twice.store, left, "audio")) == want and state(twice.store) == "done"


@pytest.mark.parametrize("already", [True, False])
@pytest.mark.parametrize("sides, kept", [([(4, 3, {"frame": 1}, "done"), (4, 3, {"frame": 2}, "done")], 0),
                                         ([(4, 3, {"frame": 4}, "done"), (4, 3, {"frame": 4}, "done")], 0),
                                         ([(4, 3, {"frame": 1}, "done"), (2, 3, {}, "partial")], 0),
                                         ([(4, 3, {"frame": 3}, "done"), (2, 3, {}, "partial")], 1)])
def test_when_no_side_is_whole_the_file_is_read_again(twice, sides, kept, already):
    """쓸 수 있는 것이 많은 쪽을 두고 다시 읽을 것으로 남긴다. 잘못된 벡터를 이미 비워 두었어도 같다."""
    ids = twice(*sides)
    if already:
        twice.store.reread_odd()
    had = [len([row for row in of_kind(twice.store, id_, "frame")]) for id_ in ids]
    left = joined(twice.store)
    unread = {"pending", "partial"} if already else {"pending"}           # 읽다 만 행은 읽던 자리부터 이어 읽는다
    assert state(twice.store) in unread
    if len(set(had)) > 1:
        assert len(of_kind(twice.store, left, "frame")) == had[kept]
    twice.store.reread_odd()
    assert not odd(twice.store) and state(twice.store) in unread


def test_heard_text_prefers_whole_vectors_but_never_loses_words(twice):
    """문장의 벡터는 글로 다시 만들 수 있다: 더 많이 받아쓴 쪽이 먼저고, 같으면 벡터가 온전한 쪽이다."""
    store, lines = twice.store, ["얼룩말 이야기입니다.", "두 번째 문장입니다."]
    store.ensure_transcripts()
    store.db.execute(SPEECH_GAPS)
    first, second = twice((1, 1, {}, "done"), (1, 1, {}, "done"), spoken=(lines, lines))
    store.db.execute("UPDATE lines SET vec = x'' WHERE file = ?", (first,))
    want = store.db.execute("SELECT id, text, vec FROM lines WHERE file = ?", (second,)).fetchall()
    joined(store)
    assert store.db.execute("SELECT id, text, vec FROM lines").fetchall() == want and not store.odd_lines()


def test_heard_text_that_is_longer_is_kept_with_its_odd_vectors(twice):
    store = twice.store
    store.ensure_transcripts()
    store.db.execute(SPEECH_GAPS)
    first, second = twice((1, 1, {}, "done"), (1, 1, {}, "done"), spoken=(["얼룩말 이야기입니다."], ["얼룩말 이야기입니다."]))
    store.db.execute("UPDATE lines SET vec = x'' WHERE file = ?", (first,))
    store.set_transcript(second, "partial", 25.0)
    left = joined(store)
    assert store.transcript(left)[:2] == ("done", 60.0) and len(store.odd_lines()) == 1 and len(store.gaps(left)) == 1


@pytest.mark.parametrize("both", [True, False])
def test_an_old_index_with_both_is_put_right_in_one_go(tmp_path, both):
    """접은 경로의 열도 잘못된 행의 인덱스도 없는 색인을 처음 연다: 먼저 합치고, 남은 것이 잘못됐을 때만 다시 읽는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    (root / "école.txt").write_text("lighthouse " + LONG, encoding="utf-8")
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        Indexer(store, Raw()).sync([root])
        old, = store.db.execute("SELECT * FROM files").fetchall()
        file = store.upsert_file(str(root / "École.txt"), old[2], *store.file_at(str(root / "école.txt"))[1][1:3],
                                 *store.db.execute("SELECT inode, device FROM files").fetchone(), old=None)
        for kind, modality, loc, excerpt, vec in store.db.execute("SELECT kind, modality, loc, excerpt, vec FROM segments WHERE file = ? AND kind != 'name'",
                                                                  (old[0],)).fetchall():
            made = store.add_segment(file, kind, modality, loc=loc, excerpt=excerpt, text="lighthouse")
            store.db.execute("UPDATE segments SET modality = ?, vec = ? WHERE id = ?", (modality, vec, made))
        store.finish(file, "done")
        store.db.execute(f"UPDATE segments SET vec = x'00' WHERE vec IS NOT NULL {'' if both else f'AND file = {file}'}")
        store.db.execute("DROP INDEX segments_odd")
        as_before(store.db, "files")
    reader = Raw()
    with IndexStore(db) as store:
        report = Indexer(store, lambda: reader).sync([root])
        assert list(states(store).values()) == ["done"] and not odd(store) and bool(reader.asked) == both == bool(report.planned)
        assert store.db.execute("SELECT COUNT(*) FROM segments WHERE vec IS NULL AND kind != 'name'").fetchone() == (0,)
        reader.asked.clear()
        assert Indexer(store, lambda: reader).sync([root]).planned == 0 and not reader.asked


def test_tidying_at_the_start_marks_what_is_odd_on_both_sides(twice, qt):
    """앱을 켤 때의 정리(IndexService.tidy)는 합치기만 한다. 그때 남은 것도 다음 읽기가 다시 읽는다."""
    twice((4, 3, {"frame": 2}, "done"), (4, 3, {"frame": 1}, "done"))
    as_before(twice.store.db, "files")
    service = services.IndexService(twice.store.path)
    service.tidy()
    with sqlite3.connect(twice.store.path) as db:
        assert db.execute("SELECT state FROM files").fetchall() == [("pending",)]
    db.close()


@pytest.fixture
def qt():
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# 받아쓰기: 잘못된 문장과 비운 구간


def spoil(lab, text="둘째"):  # noqa: F811
    lab.store.db.execute("UPDATE lines SET vec = x'' WHERE text LIKE ?", (f"%{text}%",))
    lab.store.commit()


@pytest.fixture
def both(lab):  # noqa: F811
    """20초부터 한 구간을 비웠고, 다른 문장 하나의 벡터가 잘못됐다."""
    voices = Voices(SPOKEN, kills=lambda s: s == 20)
    check_versions(lab.store)
    file = lab.record(content="100")
    lab.run(voices)
    spoil(lab, "셋째")
    assert len(lab.store.gaps(file)) == 1 == len(lab.store.odd_lines())
    voices.kills = lambda s: False
    voices.asked.clear(), voices.launched.clear()
    return lab, voices, file


def test_mending_leaves_the_parts_waiting_for_their_time(both):
    lab, voices, file = both  # noqa: F811
    before = lab.store.gaps(file)
    report = lab.run(voices)
    assert lab.store.gaps(file) == before and not lab.store.odd_lines() and voices.launched == ["text"] and not voices.asked
    assert report == transcripts.Report(left=pytest.approx(transcripts.AGAIN[0], abs=5))


def test_both_are_done_when_the_time_comes(both, monkeypatch):
    lab, voices, file = both  # noqa: F811
    later(monkeypatch)
    assert lab.run(voices) == transcripts.Report(done=1)
    assert not lab.store.gaps(file) and not lab.store.odd_lines() and [line[0] for line in lab.store.lines(file)] == [3, 23, 33, 47, 70]


@pytest.mark.parametrize("how", ["should_stop", "should_yield"])
def test_giving_way_before_mending_keeps_both(both, monkeypatch, how):
    lab, voices, file = both  # noqa: F811
    later(monkeypatch)
    report = lab.run(voices, **{how: lambda: True})
    assert report.stopped and len(lab.store.gaps(file)) == 1 == len(lab.store.odd_lines()) and not voices.launched


class Picky(Voices):
    """글 엔진은 멀쩡한데 이 말이 든 문장에만 쓸 수 없는 답을 한다."""
    word = "셋째"

    def _embed(self, texts):
        if any(self.word in text for text in texts):
            raise engine.BadAnswer("odd")
        return super()._embed(texts)


def test_a_line_that_cannot_be_mended_does_not_hold_the_rest_or_go_on_for_ever(both, monkeypatch):
    """고칠 수 없는 문장은 한 번 도는 동안 정해진 만큼만 해 보고, 그 때문에 또 돌라고 하지 않는다. 비운 구간은 제때 한다."""
    lab, _, file = both  # noqa: F811
    voices = Picky(SPOKEN)
    for _ in range(2):
        voices.launched.clear()
        report = lab.run(voices)
        assert report == transcripts.Report(left=pytest.approx(transcripts.AGAIN[0], abs=5)) and len(voices.launched) <= 3
    later(monkeypatch)
    report = lab.run(voices)
    assert (report.done, report.left, report.trouble) == (1, None, False) and not lab.store.gaps(file)
    assert [text for _, text, _ in lab.store.odd_lines()] == ["셋째 문장입니다."] and voices.launched.count("speech") == 1
    assert lab.run(voices) == transcripts.Report()                      # 남은 것은 문장뿐이다: 다음에 켜거나 읽을 때까지 쉰다


def test_a_sentence_of_a_part_heard_again_may_be_the_odd_one(both, monkeypatch):
    """다시 받아쓴 구간의 문장에 쓸 수 없는 답이 왔다: 구간은 끝난 것이고 문장의 벡터만 남는다."""
    lab, _, file = both  # noqa: F811
    voices = Picky(SPOKEN)
    voices.word = "얼룩말"
    later(monkeypatch)
    assert lab.run(voices) == transcripts.Report(done=1) and not lab.store.gaps(file)
    assert [text for _, text, _ in lab.store.odd_lines()] == ["얼룩말 이야기입니다."]
    voices.word = "없는 말"
    voices.asked.clear()
    assert lab.run(voices) == transcripts.Report() and not lab.store.odd_lines() and not voices.asked


def test_the_part_left_out_survives_reading_the_file_again(both):
    """영상의 장면 벡터가 잘못되어 다시 읽는 동안에도 받아쓴 글, 비운 구간, 고칠 문장은 그대로다."""
    lab, voices, file = both  # noqa: F811
    had = lab.store.gaps(file), lab.store.lines(file), lab.store.odd_lines()
    lab.store.db.execute("UPDATE segments SET vec = x'00' WHERE vec IS NOT NULL")
    assert lab.store.reread_odd() == 1
    assert transcripts.gaps(lab.store) == ([], None)                     # 다시 읽는 동안은 받아쓰지 않는다
    lab.store.clear_content(file)
    lab.store.finish(file, "done", info={"duration": "100"})
    assert (lab.store.gaps(file), lab.store.lines(file), lab.store.odd_lines()) == had and transcripts.gaps(lab.store)[1] is not None


def test_the_service_keeps_the_time_even_when_only_mending(both, qt):
    """할 일이 고칠 문장뿐이어도, 비운 구간을 다시 할 때를 앱에 알린다. 앱은 그때까지 다시 부르지 않는다."""
    lab, voices, _ = both  # noqa: F811
    service = services.IndexService(lab.store.path, embedder_factory=lambda: None, speech_factory=(voices.recognizer, voices.embedder))
    told = []
    service.transcribed.connect(lambda report, problem: told.append((report.left, report.stopped, report.trouble, problem)))
    service.transcribe([str(lab.folder)], [])
    service.transcribe([str(lab.folder)], [])
    assert told == [(pytest.approx(transcripts.AGAIN[0], abs=5), False, False, "")] * 2 and voices.launched == ["text"]


def test_a_card_that_cannot_be_used_now_is_no_trouble_of_the_transcription():
    """NotNow는 RuntimeError지만 장치 고르기 안에서 끝난다: 받아쓰기가 엔진 탓으로 세는 것은 CPU로도 안 될 때뿐이다."""
    assert not issubclass(NotNow, transcripts.EngineTrouble) and time.monotonic() > 0
