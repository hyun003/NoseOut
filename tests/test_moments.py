"""영상·녹음에서 나온 순간을 모두 돌려주고, 순위와 최고 결과는 그대로인지 (모델 없이, 만든 벡터로)."""

import json
from pathlib import Path

import numpy as np
import pytest

from noseout.searcher import Z_GATE, Moment, Searcher, join_moments
from noseout.store import IndexStore
from ranking_data import build, near, run, vector


@pytest.fixture
def store(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as s:
        yield s


def media(store, name, kind, pieces, duration=120.0):
    """pieces: (구간 종류, 시작, 끝, 벡터)"""
    file = store.upsert_file(rf"C:\t\{name}", kind, 1, 1.0, abs(hash(name)) & 0xFFFF, 1)
    for segment, start, end, vec in pieces:
        store.add_segment(file, segment, "image" if segment == "frame" else "audio", loc=start, loc_end=end, vector=vec)
    store.finish(file, "done", info={"duration": str(duration)})
    store.commit()
    return file


def fill(store, count=40):
    for i in range(count):
        media(store, f"other{i}.mp4", "video", [("frame", 0.5, 60, vector(500 + i)), ("audio", 0, 30, vector(700 + i))])


def test_order_scores_and_best_place_match_the_previous_version(tmp_path):
    """tests/reference/ranking.json은 이 기능이 들어가기 전 코드(fc19b21)로 같은 색인을 검색한 결과다."""
    before = json.loads((Path(__file__).parent / "reference" / "ranking.json").read_text(encoding="utf-8"))
    before = [[[h[0].replace("/", "\\"), *h[1:]] for h in hits] for hits in before]      # 이제 경로는 늘 \\로 적는다
    with build(tmp_path / "index.sqlite") as store:
        after = run(store)
    assert sum(len(hits) for hits in before) > 80
    for old, new in zip(before, after, strict=True):
        assert [h[:2] + h[4:] for h in new] == [h[:2] + h[4:] for h in old]
        for a, b in zip(old, new):
            assert b[2] == pytest.approx(a[2], abs=2e-3) and (a[3] is None) == (b[3] is None)


def test_every_piece_over_the_gate_is_returned_with_its_time(store):
    target = vector(1)
    fill(store)
    media(store, "zebra.mp4", "video", [
        ("frame", 0.5, 9.5, vector(20)), ("frame", 9.5, 12.5, near(target, 21, .5)), ("frame", 12.5, 15.5, near(target, 22, .6)),
        ("frame", 15.5, 84.5, vector(23)), ("frame", 84.5, 87.5, near(target, 24, .8)), ("frame", 87.5, 120, vector(25))])
    searcher = Searcher(store)
    hit = searcher.search("zebra", target)[0]
    assert hit.path.endswith("zebra.mp4") and hit.loc == 84.5            # 최고 결과는 그대로 가장 비슷한 장면
    assert hit.moments == [Moment(9.5, 15.5, "frame"), Moment(84.5, 87.5, "frame")]
    assert all(m.start <= hit.loc <= m.end for m in hit.moments[1:])


def test_recording_windows_become_ranges(store):
    target = vector(1)
    fill(store)
    media(store, "lecture.m4a", "audio", [
        ("audio", 0, 30, vector(30)), ("audio", 25, 55, near(target, 31, .6)), ("audio", 50, 80, near(target, 32, .7)),
        ("audio", 75, 105, vector(33)), ("audio", 100, 130, near(target, 34, .6))], 130.0)
    hit = Searcher(store).search("zebra", target)[0]
    assert hit.moments == [Moment(25, 80, "audio"), Moment(100, 130, "audio")] and hit.loc == 50


def test_picture_and_sound_of_a_video_stay_separate():
    joined = join_moments([("audio", 25, 55), ("frame", 30.5, 33.5), ("frame", 33.5, 36.5), ("audio", 50, 80), ("frame", 60, 63)])
    assert joined == [Moment(25, 80, "audio"), Moment(30.5, 36.5, "frame"), Moment(60, 63, "frame")]
    assert join_moments([]) == []


def test_other_kinds_and_name_only_matches_have_no_moments(store):
    target = vector(1)
    fill(store)
    file = store.upsert_file(r"C:\t\note.txt", "doc", 1, 1.0, 9, 1)
    store.add_segment(file, "chunk", "text", loc=1, text="얼룩말 관찰\n둘째 줄", vector=near(target, 40, .8))
    store.finish(file, "done")
    media(store, "얼룩말.mp4", "video", [("frame", 0.5, 3.5, vector(41))])
    hits = {Path(h.path.replace("\\", "/")).name: h for h in Searcher(store).search("얼룩말", target)}
    assert hits["note.txt"].moments == [] and hits["note.txt"].body == "얼룩말 관찰\n둘째 줄"
    assert hits["얼룩말.mp4"].moments == [] and hits["얼룩말.mp4"].loc is None


def test_pieces_indexed_again_since_loading_are_left_out(store):
    """색인은 다른 연결이 바꾼다. 번호가 같아도 벡터가 달라진 조각의 시각은 보여 주지 않는다."""
    target = vector(1)
    fill(store)
    file = media(store, "zebra.mp4", "video", [("frame", 0.5, 3.5, near(target, 50, .8)), ("frame", 30.5, 33.5, near(target, 51, .6))])
    searcher = Searcher(store)
    assert len(searcher.search("zebra", target)[0].moments) == 2
    store.db.execute("UPDATE segments SET vec = ? WHERE file = ? AND loc = 30.5",
                     (vector(52).astype(np.float16).tobytes(), file))
    store.commit()
    assert searcher.search("zebra", target)[0].moments == [Moment(0.5, 3.5, "frame")]
    assert Z_GATE == 2.0
