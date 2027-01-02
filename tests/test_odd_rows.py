"""색인에 이미 적힌 잘못된 벡터: 그 행만 빼고 찾고, 그 파일이나 문장만 다시 만든다."""

import os
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest

from noseout import captures, services, transcripts
from noseout.indexer import Indexer
from noseout.searcher import Searcher, Spoken
from noseout.store import DIM, ODD, IndexStore
from speech_lab import Voices, lab, said  # noqa: F401
from test_bad_vectors import Raw
from test_index_isolation import states, unit
from test_retry_rules import LONG, folder_with


NAN = np.full(DIM, np.nan, np.float16).tobytes()
ODDS = {"짧다": b"\0" * 1534, "길다": b"\1" * 1538, "비었다": b"", "0": b"\0" * 1536, "NaN": NAN, "음수 NaN": b"\x00\xfe" * DIM, "글": "x" * 1536}


@pytest.fixture
def odd_index(tmp_path):
    """파일 셋 가운데 하나의 벡터가 잘못된 색인."""
    root = folder_with(tmp_path, {"good.txt": "lighthouse " + LONG, "odd.txt": "harbour " + LONG, "other.txt": "kitchen " + LONG})
    path = tmp_path / "index.sqlite"
    with IndexStore(path) as store:
        Indexer(store, Raw()).sync([root])
        assert set(states(store).values()) == {"done"}

    def spoil(value):
        with sqlite3.connect(path) as db:
            db.execute("UPDATE segments SET vec = ? WHERE vec IS NOT NULL AND file = (SELECT id FROM files WHERE path LIKE '%odd.txt')", (value,))
        db.close()

    return root, path, spoil


@pytest.mark.parametrize("value", ODDS.values(), ids=ODDS)
def test_one_odd_row_does_not_stop_the_search(odd_index, value, monkeypatch):
    """그 행만 빼고 찾는다. 그 파일은 단어로 찾다가, 다음 색인에서 그것만 다시 읽는다."""
    root, path, spoil = odd_index
    spoil(value)
    with IndexStore(path) as store:
        searcher = Searcher(store)
        assert len(searcher.matrix) == 2 and np.isfinite(searcher.matrix).all()
        query = np.asarray(unit("question"), np.float32)
        assert {os.path.basename(hit.path) for hit in searcher.search("harbour", query)} >= {"odd.txt"}
        finder = object.__new__(captures.Finder)             # 캡처로 찾기도 색인의 벡터를 읽는다
        finder.store, finder.should_stop = store, lambda: False
        files = {file: SimpleNamespace(kind="image") for (file,) in store.db.execute("SELECT id FROM files")}
        monkeypatch.setattr(captures, "KINDS", ("chunk",))
        assert len(finder._by_vector(files, query)["chunk"]) == 2
        made = []
        report = Indexer(store, lambda: made.append(Raw()) or made[-1]).sync([root])
        assert report.planned == 1 and len(made[0].asked) == 1 and set(states(store).values()) == {"done"}
        searcher.reload()
        assert len(searcher.matrix) == 3
        assert Indexer(store, Raw()).sync([root]).planned == 0


def test_odd_row_that_cannot_be_read_again_is_not_read_for_ever(odd_index):
    root, path, spoil = odd_index
    spoil(b"")
    (root / "odd.txt").unlink()
    with IndexStore(path) as store:
        assert store.reread_odd() == 1 and store.reread_odd() == 0 and states(store)["odd.txt"] == "pending"


def test_odd_rows_are_found_without_reading_every_row(odd_index):
    _, path, _ = odd_index
    with IndexStore(path) as store:
        plan = str(store.db.execute(f"EXPLAIN QUERY PLAN SELECT DISTINCT file FROM segments WHERE {ODD}").fetchall())
        assert "segments_odd" in plan


def test_odd_lines_are_found_without_reading_every_line(lab):
    """받아쓰기를 시작할 때마다 묻는다."""
    lab.record()
    lab.run(Voices(said((3, "얼룩말은 아프리카에 산다."))))
    asked = []
    lab.store.db.set_trace_callback(asked.append)
    lab.store.odd_lines()
    lab.store.db.set_trace_callback(None)
    asked, = (one for one in asked if "typeof(vec)" in one)
    assert "lines_odd" in str(lab.store.db.execute(f"EXPLAIN QUERY PLAN {asked}").fetchall())


@pytest.mark.parametrize("value", ODDS.values(), ids=ODDS)
def test_odd_line_gets_its_vector_again(lab, value):
    """받아쓴 문장도 같다. 다시 받아쓰지 않고 글로 벡터만 만든다."""
    file = lab.record()
    voices = Voices(said((3, "얼룩말은 아프리카에 산다."), (8, "네."), (41, "다음 달 예산을 정합니다.")))
    lab.run(voices)
    before = lab.store.db.execute("SELECT * FROM lines ORDER BY id").fetchall()
    lab.store.db.execute("UPDATE lines SET vec = ? WHERE id = ?", (value, before[0][0]))
    lab.store.commit()
    spoken = Spoken(lab.store)
    assert spoken.voiced.tolist() == [False, False, True] and np.isfinite(spoken.matrix).all()
    voices.asked.clear(), voices.launched.clear()
    assert lab.run(voices).done == 0
    assert not voices.asked and voices.launched == ["text"]                 # 소리 엔진은 띄우지 않는다
    assert lab.store.db.execute("SELECT * FROM lines ORDER BY id").fetchall() == before and file
    lab.run(voices)
    assert voices.launched == ["text"]


def test_service_mends_lines_when_nothing_is_left_to_hear(lab, tmp_path):
    Indexer(lab.store, Raw())                                # 버전을 적는다
    lab.record()
    voices = Voices(said((3, "얼룩말은 아프리카에 산다.")))
    lab.run(voices)
    lab.store.db.execute("UPDATE lines SET vec = x'00'")
    lab.store.commit()
    service = services.IndexService(lab.store.path, embedder_factory=lambda: None, speech_factory=(voices.recognizer, voices.embedder))
    told = []
    service.transcribed.connect(lambda report, problem: told.append(problem))
    service.transcribe([str(lab.folder)], [])
    assert told == [""] and not lab.store.odd_lines()


@pytest.mark.parametrize("value", ["", "zz", "00", np.full(DIM, np.nan, "<f4").tobytes().hex(), np.zeros(DIM, "<f4").tobytes().hex(), "00" * 767 * 4])
def test_odd_background_is_made_again(lab, value):
    lab.record()
    voices = Voices(said((3, "얼룩말은 아프리카에 산다.")))
    lab.run(voices)
    right = transcripts.background(lab.store)
    lab.store.set_meta(transcripts.BACKGROUND_KEY, value)
    assert transcripts.background(lab.store) is None and Spoken(lab.store).background is None
    lab.record("둘째.m4a", "31")
    lab.run(voices)
    assert (transcripts.background(lab.store) == right).all()
