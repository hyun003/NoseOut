"""여러 키워드를 따로 찾아 한 결과로 모으기 (모델 없이, 만든 벡터로): 세는 기준, 차례, 함께 나오는 곳, 검색 서비스."""

import os
import threading
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from noseout import prompts, searcher, services, when_what  # noqa: E402
from noseout.keywords import Find  # noqa: E402
from noseout.search_text import unmarked  # noqa: E402
from noseout.searcher import Moment, Searcher, Spot, each_gate, spots  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from ranking_data import near, vector  # noqa: E402
from test_engine_rest import clock, slept  # noqa: E402, F401
from test_moments import fill, media  # noqa: E402
from test_search_engine_restart import lab, service  # noqa: E402, F401
from test_settings import qt, wait_for  # noqa: E402, F401
from test_store_searcher import unit  # noqa: E402

SEA, DOG, CAKE = vector(1), vector(2), vector(3)


@pytest.fixture
def store(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as s:
        yield s


def doc(store, name, chunks, kind="doc", segment="chunk"):
    """chunks: (몇 번째, 글, 벡터)"""
    file = store.upsert_file(rf"C:\t\{name}", kind, 1, 1.0, abs(hash(name)) & 0xFFFF, 1)
    for loc, text, vec in chunks:
        store.add_segment(file, segment, "image" if segment == "image" else "text", loc=loc, excerpt=text, text=text, vector=vec)
    store.finish(file, "done")
    store.commit()
    return file


def both(seed: int, cos: float = .55) -> np.ndarray:
    """바다와 강아지가 한 장면에 있는 것."""
    v = cos * SEA + cos * DOG + (1 - 2 * cos ** 2) ** .5 * vector(seed)
    return v / np.linalg.norm(v)


def find(store, words=("zsea", "zdog"), vectors=(SEA, DOG), **more):
    return Searcher(store).search_each(words, list(vectors), **more)


def names(hits):
    return [hit.path.rsplit("\\", 1)[-1] for hit in hits]


def held(hit):
    return [part.hit is not None for part in hit.parts]


def at_z(store, query, z: float, seed: int) -> np.ndarray:
    """지금 색인에서 장면으로 더하면 z쯤 되는 벡터."""
    found = Searcher(store)
    scores, zs, (_, deviation) = found._meaning(query)
    row = int(np.flatnonzero(found.row_modality == "image")[0])
    cos = float(scores[row] + (z - zs[row]) * deviation)
    other = vector(seed) - float(vector(seed) @ query) * query
    return (cos * query + (1 - cos ** 2) ** .5 * other / np.linalg.norm(other)).astype(np.float32)


# 차례


def test_more_keywords_first_then_together_then_score(store):
    fill(store)
    media(store, "one.mp4", "video", [("frame", 0, 3, near(SEA, 20, .95)), ("frame", 3, 60, vector(21))])
    media(store, "apart.mp4", "video", [("frame", 0, 3, near(SEA, 22, .9)), ("frame", 3, 80, vector(23)), ("frame", 80, 83, near(DOG, 24, .9))])
    media(store, "close.mp4", "video", [("frame", 0, 3, near(SEA, 25, .6)), ("frame", 3, 8, vector(26)), ("frame", 8, 11, near(DOG, 27, .6))])
    hits = find(store)
    assert names(hits) == ["close.mp4", "apart.mp4", "one.mp4"]
    assert [held(hit) for hit in hits] == [[True, True], [True, True], [True, False]]
    assert hits[0].moments == [Moment(0, 3, "frame"), Moment(8, 11, "frame")] and [part.moments for part in hits[0].parts] == [[hits[0].moments[0]], [hits[0].moments[1]]]
    assert [spot.words for spot in hits[0].spots] == [(0, 1)] and not hits[1].spots and not hits[2].spots
    assert len(find(store, limit=2)) == 2


def test_photos_and_documents_count_the_same_way(store):
    fill(store)
    media(store, "sea.mp4", "video", [("frame", 0, 3, near(SEA, 20, .95))])
    doc(store, "both.jpg", [(None, "", both(30))], "image", "image")
    doc(store, "note.txt", [(1, "zsea", vector(31)), (4, "zdog", vector(32))])
    doc(store, "page.pdf", [(7, "zsea zdog", vector(33))], "pdf", "page")
    hits = find(store)
    assert set(names(hits)[:2]) == {"both.jpg", "page.pdf"} and names(hits)[2:] == ["note.txt", "sea.mp4"]      # 한 쪽에 함께 있는 것이 먼저다
    note = hits[2]
    assert [part.hit.loc for part in note.parts] == [1, 4] and [part.hit.body for part in note.parts] == ["zsea", "zdog"] and not note.spots


def test_a_document_opens_where_most_keywords_are(store):
    fill(store)
    doc(store, "book.pdf", [(2, "zsea zsea zsea", near(SEA, 40, .9)), (9, "zdog zcake", both(41))], "pdf", "page")
    hit = find(store, ("zsea", "zdog", "zcake"), (SEA, DOG, CAKE))[0]
    assert [part.hit.loc for part in hit.parts] == [2, 9, 9] and hit.loc == 9


def test_nothing_is_found_when_no_keyword_is(store):
    fill(store)
    assert find(store, ("zzz", "yyy"), (vector(900), vector(901))) == []


def test_kinds_and_allowed_files_apply_to_every_keyword(store):
    fill(store)
    film = media(store, "a.mp4", "video", [("frame", 0, 3, near(SEA, 20, .9)), ("frame", 3, 6, near(DOG, 21, .9))])
    doc(store, "a.jpg", [(None, "", both(30))], "image", "image")
    assert names(find(store, kinds={"video"})) == ["a.mp4"]
    assert names(find(store, allowed_files={film})) == ["a.mp4"]


def test_one_word_searched_alone_scores_the_same_as_before(store):
    """따로 찾은 것 하나하나의 점수는 그 말만 찾은 것과 같다."""
    fill(store)
    media(store, "a.mp4", "video", [("frame", 0, 3, near(SEA, 20, .9)), ("frame", 3, 6, near(DOG, 21, .9))])
    part = find(store)[0].parts[0].hit
    alone = Searcher(store).search("zsea", SEA)[0]
    assert (part.path, part.segment_id, part.moments) == (alone.path, alone.segment_id, alone.moments) and part.score == pytest.approx(alone.score, abs=1e-3)


# 나온 것으로 세는 기준


def test_what_is_only_a_little_alike_is_not_counted_and_not_shown(store):
    """줄에 보이는 순간과 센 것이 어긋나지 않는다."""
    fill(store, 100)
    media(store, "weak.mp4", "video", [("frame", 0, 3, near(SEA, 20, .2)), ("frame", 3, 6, at_z(store, DOG, 2.6, 50)), ("frame", 6, 9, at_z(store, SEA, 2.8, 51))])
    found = Searcher(store)
    assert len(found.row_file) > 150
    hit = found.search_each(("zsea", "zdog"), [SEA, DOG])[0]
    assert held(hit) == [True, False] and hit.parts[0].moments == [Moment(0, 3, "frame")] == hit.moments and not hit.spots
    alone = found.search("zdog", DOG, limit=200)
    assert "weak.mp4" in names(alone)                                    # 하나만 찾을 때의 기준은 그대로다
    assert found.search("zsea", SEA)[0].moments == [Moment(0, 3, "frame"), Moment(6, 9, "frame")]


def test_an_uncounted_keyword_does_not_bring_places_together(store):
    """세지 않은 키워드의 단어 하나나 비슷한 장면이 가까이 나온 수에 들지 않는다."""
    fill(store, 100)
    for name, third in (("plain.pdf", ""), ("half.pdf", "zcake")):        # "zcake ztall zwide"의 하나뿐: 나온 것으로 세지 않는다
        doc(store, name, [(1, f"zsea {third}", vector(60)), (5, "zdog", vector(61))], "pdf", "page")
    found = Searcher(store)
    each = [found._rank(word, v, None, 3.0, False, None, None, {}) for word, v in (("zsea", SEA), ("zdog", DOG), ("zcake ztall zwide", CAKE))]
    files = [file for file, path in store.db.execute("SELECT id, path FROM files") if path.endswith(".pdf")]
    assert not any(file in each[2].scored for file in files)
    assert {near for near, _, _ in found._together(files, each).values()} == {1}


def test_the_measure_grows_with_the_index_without_a_step():
    """구간이 30개까지는 2.0, 150개부터는 3.0이고 그 사이는 고르게 오른다. 평가로 정한 수라 여기에도 그대로 적어 둔다."""
    gates = [each_gate(rows) for rows in range(0, 300)]
    assert gates[0] == gates[30] == 2.0 and gates[150] == gates[-1] == 3.0
    assert 2.0 < gates[31] < 2.01 and 2.99 < gates[149] < 3.0 and gates[90] == pytest.approx(2.5)
    steps = np.diff(gates)
    assert (steps >= 0).all() and steps.max() <= 1 / 120 + 1e-9


def test_a_clear_match_stays_first_while_the_index_grows(store):
    """파일을 하나씩 더 읽어 구간이 늘어도, 뚜렷이 맞는 파일은 늘 1위이고 두 키워드가 모두 나온 것으로 남는다."""
    media(store, "clear.mp4", "video", [("frame", 0, 3, near(SEA, 20, .6)), ("frame", 3, 6, near(DOG, 21, .6)), ("frame", 6, 60, vector(22))])
    media(store, "half.mp4", "video", [("frame", 0, 3, near(SEA, 23, .6)), ("frame", 3, 60, vector(24))])
    seen, sizes = [], []
    found = Searcher(store)
    for i in range(170):
        if i % 2 == 0:
            doc(store, f"n{i}.txt", [(1, "zfill", vector(1000 + i)), (2, "zfill", vector(3000 + i))])
        else:
            media(store, f"n{i}.mp4", "video", [("frame", 0, 60, vector(1000 + i))])
        rows = len(found.row_file)
        if rows < 20 or i % 3 and not 90 <= rows <= 105 and rows not in range(27, 33):
            found.reload()
            continue
        found.reload()
        hits = found.search_each(("zsea", "zdog"), [SEA, DOG])
        seen.append((names(hits)[0], held(hits[0]), names(hits)[1]))
        sizes.append(len(found.row_file))
    assert min(sizes) < 30 and max(sizes) > 150 and {99, 100, 101} & set(sizes)
    assert set(map(str, seen)) == {str(("clear.mp4", [True, True], "half.mp4"))}


# 함께 나오는 곳


def scenes(*spans):
    return [Moment(start, end, "frame") for start, end in spans]


def sounds(*spans, kind="audio"):
    return [Moment(start, end, kind) for start, end in spans]


def test_places_within_twelve_seconds_are_together():
    assert [s.words for s in spots([sounds((10, 13)), sounds((25, 28))], 60)] == [(0, 1)] and not spots([sounds((10, 13)), sounds((25.5, 28))], 60)
    assert spots([sounds((10, 20)), sounds((15, 30))], 60) == [Spot(15, 15, 20, (0, 1))]                     # 겹치면 겹친 때부터
    three = spots([sounds((0, 3), (100, 103)), sounds((5, 8)), sounds((9, 12), (104, 107))], 120)
    assert [(s.at, s.words) for s in three] == [(5, (0, 1, 2)), (100, (0, 2))]                    # 이어진 곳에서는 가장 많이 모인 자리 하나
    assert not spots([sounds((1, 2)), []], 60) and not spots([sounds((1, 2), (3, 4))], 60)                   # 같은 키워드끼리는 아니다


def test_only_scenes_of_long_videos_are_together_from_further_away():
    hour = 3600
    assert searcher.scene_gap(0) == searcher.scene_gap(hour) == 12 and searcher.scene_gap(4 * hour) == 24
    far = ((100, 112), (135, 147))                                                                  # 23초 떨어졌다
    assert [s.words for s in spots([scenes(far[0]), scenes(far[1])], 4 * hour)] == [(0, 1)] and not spots([scenes(far[0]), scenes(far[1])], hour)
    for one, two in ((sounds, sounds), (scenes, sounds), (sounds, scenes)):
        assert not spots([one(far[0]), two(far[1])], 4 * hour)
        assert not spots([one(far[0], kind="speech") if one is sounds else one(far[0]), two(far[1])], 4 * hour)
    mixed = spots([scenes((100, 112)), scenes((135, 147)), sounds((150, 155)), sounds((140, 141))], 4 * hour)
    assert [s.words for s in mixed] == [(1, 2, 3)]                                                   # 이어진 곳이면 많이 모인 쪽 하나만


@pytest.mark.parametrize("found, at", [
    ([sounds((0, 30)), scenes((39, 42))], 40.5),                # 소리가 5초 전까지 이어지지 않는다: 뒤의 장면부터
    ([sounds((0, 37)), scenes((39, 42))], 34.0),
    ([scenes((0, 80)), scenes((84, 86))], 79.0),                # 5초 앞에서 멈춘다
    ([scenes((0, 80)), scenes((90, 92))], 91.0),
    ([scenes((0, 80)), sounds((90, 92))], 90.0),
    ([sounds((10, 13)), sounds((14, 17))], 10.0),
    ([sounds((60, 79), kind="speech"), scenes((80, 83))], 60.0),        # 말하는 도중이 아니라 그 문장의 처음부터
    ([sounds((10, 20), kind="speech"), scenes((15, 18))], 10.0),
    ([sounds((3, 7), kind="speech"), sounds((16, 20), kind="speech")], 16.0),
    ([sounds((3, 7), kind="speech"), sounds((9, 12), kind="speech")], 3.0),
])
def test_a_shared_place_starts_at_most_five_seconds_before_the_later_keyword(found, at):
    for order in (found, found[::-1]):
        spot, = spots(order, 100)
        assert spot.at == at


def clip(store, name, pieces, speech=(), duration=100, kind="video"):
    """`speech`: (시작, 끝, 글)"""
    file = media(store, name, kind, pieces)
    store.finish(file, "done", info={"duration": duration})
    if speech:
        store.commit()
        store.ensure_transcripts()
        store.begin_transcript(file, "t", duration)
        for start, end, text in speech:
            store.add_line(file, start, end, text, None)
        store.set_transcript(file, "done", duration)
    store.commit()
    return file


def standing(store, words=("zsea", "zdog"), vectors=(SEA, DOG)) -> dict:
    """순위가 쓰는 (함께 나온 키워드의 수, 그런 곳의 수)를 화면이 보이는 것 옆에."""
    found = Searcher(store)
    with found._one_moment():
        each = [found._rank(word, v, None, each_gate(len(found.row_file)), False, None, None, {}) for word, v in zip(words, vectors)]
        ranked = found._together(list(set().union(*(one.scored for one in each))), each)
    path = dict(store.db.execute("SELECT id, path FROM files"))
    shown = {hit.path: hit.spots for hit in find(store, words, vectors, limit=10_000)}
    return {path[file].rsplit("\\", 1)[-1]: ((near, times), (max((len(spot.words) for spot in shown[path[file]]), default=1), len(shown[path[file]])))
            for file, (near, times, _) in ranked.items() if path[file].endswith((".mp4", ".mp3"))}


def test_the_order_counts_what_the_screen_shows(store):
    """12초의 경계, 문장이 대신한 소리 창, 몇 시간짜리 녹음의 말: 순위와 화면이 다르게 보던 것들."""
    fill(store)
    clip(store, "at12.mp4", [("frame", 0, 3, near(SEA, 20, .9)), ("frame", 3, 15, vector(21)), ("frame", 15, 18, near(DOG, 22, .9))])
    clip(store, "past12.mp4", [("frame", 0, 3, near(SEA, 23, .9)), ("frame", 3, 15.5, vector(24)), ("frame", 15.5, 18, near(DOG, 25, .9))])
    clip(store, "replaced.mp4", [("audio", 0, 30, near(SEA, 26, .9))], [(1, 2, "zsea"), (41, 42, "zdog")])      # 소리 창은 30초까지지만 말은 2초에 끝났다
    clip(store, "hours.mp3", [], [(10, 11, "zsea"), (28, 30, "zdog"), (50, 51, "zsea"), (60, 61, "zdog")], 3 * 3600, "audio")
    clip(store, "scenes.mp4", [("frame", 100, 112, near(SEA, 27, .9)), ("frame", 112, 134, vector(28)), ("frame", 134, 146, near(DOG, 29, .9))], (), 4 * 3600)
    seen = standing(store)
    assert seen == {"at12.mp4": ((2, 1),) * 2, "past12.mp4": ((1, 0),) * 2, "replaced.mp4": ((1, 0),) * 2, "hours.mp3": ((2, 1),) * 2, "scenes.mp4": ((2, 1),) * 2}
    order = names(find(store))
    assert max(map(order.index, ("at12.mp4", "hours.mp3", "scenes.mp4"))) < min(map(order.index, ("past12.mp4", "replaced.mp4")))


def test_the_order_and_the_screen_agree_on_anything(store):
    """제멋대로 만든 영상 서른 개에서도."""
    fill(store)
    rng = np.random.default_rng(7)
    for i in range(30):
        cuts = np.cumsum(rng.integers(3, 15, 9)).tolist()
        pictures = [("frame", a, b, near(SEA, 100 + i, .9) if rng.random() < .3 else near(DOG, 200 + i, .9) if rng.random() < .3 else vector(300 + 10 * i + j))
                    for j, (a, b) in enumerate(zip(cuts, cuts[1:]))]
        windows = [("audio", t, t + 30, near(SEA if rng.random() < .5 else DOG, 700 + i, .9) if rng.random() < .3 else vector(800 + 10 * i + t)) for t in (0, 25, 50, 75)]
        lines = [(t, t + 2, str(rng.choice(["zsea", "zdog", "zother"]))) for t in np.cumsum(rng.integers(3, 30, 5)).tolist()]
        clip(store, f"v{i}.mp4", pictures + windows, lines, int(rng.choice([150, 4 * 3600])))
    seen = standing(store)
    assert len(seen) > 20 and {near for (near, _), _ in seen.values()} == {1, 2} and {times for (_, times), _ in seen.values()} >= {0, 1, 2}
    assert all(ranked == shown for ranked, shown in seen.values())


def test_equal_scores_are_told_apart_by_a_rule_not_by_when_they_were_read(store):
    """점수가 같으면 함께 나온 곳이 많은 것, 그다음 가까운 것이 먼저다. 어느 차례로 읽어도 같다."""
    fill(store)
    sea, dog, other = near(SEA, 20, .9), near(DOG, 21, .9), vector(22)
    def add(run, name):
        gap, twice = {"far": (9, False), "close": (4, False), "twice": (9, True)}[name]
        pieces = [("frame", 0, 3, sea), ("frame", 3, 3 + gap, other), ("frame", 3 + gap, 6 + gap, dog)]
        if twice:
            pieces += [("frame", 6 + gap, 60, other), ("frame", 60, 63, sea), ("frame", 63, 72, other), ("frame", 72, 75, dog)]
        else:
            pieces += [("frame", 6 + gap, 60, other)]
        clip(store, f"{run}-{name}.mp4", pieces)
    for name in ("far", "close", "twice"):
        add("a", name)
    for name in ("twice", "close", "far"):
        add("b", name)
    hits = find(store)
    assert len({round(hit.score, 3) for hit in hits[:6]}) == 1
    assert [name.split("-")[1] for name in names(hits)[:6]] == ["twice.mp4"] * 2 + ["close.mp4"] * 2 + ["far.mp4"] * 2


def test_a_row_says_the_moment_the_preview_starts_at(store):
    """가장 잘 맞은 말이 90초에 있어도, 줄의 시각과 글은 미리보기가 처음 보일 함께 나오는 곳의 것이다."""
    fill(store)
    clip(store, "talk.mp4", [("frame", 40, 43, near(DOG, 20, .7))], [(38, 39.5, "zsea here"), (90, 91, "zsea zsea")])
    hit = find(store)[0]
    assert searcher.look_at(hit, 100) == hit.spots[0].at == hit.loc == 38 and (hit.segment, unmarked(hit.excerpt)) == ("speech", "zsea here")
    clip(store, "seen.mp4", [("frame", 10, 13, near(SEA, 30, .95)), ("frame", 13, 50, vector(31)), ("frame", 50, 53, near(SEA, 32, .6)), ("frame", 53, 56, near(DOG, 33, .6))])
    hit = next(hit for hit in find(store) if hit.path.endswith("seen.mp4"))
    assert searcher.look_at(hit, 100) == hit.loc == 51.5 and hit.segment == "frame" and not hit.excerpt


def test_with_no_shared_place_it_starts_at_the_best_sentence_not_the_first():
    """하나를 찾을 때와 같다: 뜻이 조금 비슷한 앞의 말("여보세요")이 아니라 가장 잘 맞은 말에서 연다."""
    def said(score, loc, text, *starts):
        moments = [searcher.Moment(start, start + 2, "speech", "여보세요" if start != loc else text) for start in starts]
        return searcher.Hit("통화.m4a", "audio", score, None, None, None, "speech", 0, loc, text, {"duration": 100.0}, moments=moments)

    deposit, moving = said(1.0, 12.0, "보증금은 바로 드려요", 3.0, 12.0), said(2.0, 34.0, "이사 날짜는 14일", 34.0)
    hit = searcher.joined(["보증금", "이사 날짜"], [deposit, moving])
    assert not hit.spots and (searcher.look_at(hit, 100), hit.loc, hit.excerpt) == (34.0, 34.0, "이사 날짜는 14일")
    assert searcher.look_at(hit, 100) == searcher.look_at(moving, 100)
    hit = searcher.joined(["보증금", "이사 날짜"], [replace(deposit, score=3.0), moving])
    assert (searcher.look_at(hit, 100), hit.loc, hit.excerpt) == (12.0, 12.0, "보증금은 바로 드려요")


def test_common_words_are_read_from_the_index_once_each(store):
    """거의 모든 구간에 있는 말: 키워드마다 단어 색인을 한 번만 훑는다. 결과마다 다시 훑으면 10만 구간에서 십몇 초가 걸린다."""
    for i in range(12):
        doc(store, f"c{i}.txt", [(j, f"zsea zdog zcake n{i}", vector(1000 + 20 * i + j)) for j in range(1, 9)])
    found, asked = Searcher(store), []
    store.db.set_trace_callback(asked.append)
    try:
        hits = found.search_each(("zsea", "zdog", "zcake"), [SEA, DOG, CAKE], limit=10)
    finally:
        store.db.set_trace_callback(None)
    whole = [sql for sql in asked if "fts MATCH" in sql and "rowid =" not in sql and "LIMIT 1" not in sql]
    assert len(hits) == 10 and len(whole) == 3


def test_a_newer_search_stops_the_remaining_keywords(store):
    fill(store)
    found, ranked = Searcher(store), []
    real = found._rank
    found._rank = lambda *a, **k: (ranked.append(a[0]), real(*a, **k))[1]
    with pytest.raises(searcher.Superseded):
        found.search_each(("zsea", "zdog", "zcake"), [SEA, DOG, CAKE], over=lambda: len(ranked) == 1)
    assert ranked == ["zsea"] and not store.db.in_transaction


def test_the_preview_starts_where_most_keywords_are(store):
    fill(store)
    media(store, "a.mp4", "video", [("frame", 0, 3, near(SEA, 20, .9)), ("frame", 3, 50, vector(21)), ("frame", 50, 53, near(DOG, 22, .6)),
                                    ("frame", 53, 56, near(SEA, 23, .6)), ("frame", 56, 90, vector(24)), ("frame", 90, 93, near(SEA, 25, .6)),
                                    ("frame", 93, 96, near(DOG, 26, .6)), ("frame", 96, 99, near(CAKE, 27, .6))])
    hit = find(store, ("zsea", "zdog", "zcake"), (SEA, DOG, CAKE))[0]
    assert [(spot.words) for spot in hit.spots] == [(0, 1), (0, 1, 2)]
    assert searcher.look_at(hit, 120) == hit.spots[1].at == 91.5


# 검색 서비스


READING = when_what.read("지난달 zsea zdog 파일")


class Counting:
    """말마다 정해진 벡터를 주는 엔진. 한 번에 보낸 말을 적어 둔다."""
    doubted = ()

    def __init__(self, lab=None):
        self.asked = []
        self.known = {prompts.query("zsea"): SEA, prompts.query("zdog"): DOG, prompts.query("zcake"): CAKE}

    def embed_texts(self, texts):
        self.asked.append(list(texts))
        return np.stack([self.known.get(text, vector(sum(map(ord, text)))) for text in texts])

    def close(self):
        pass


@pytest.fixture
def ready(store, tmp_path, qt):  # noqa: F811
    fill(store)
    media(store, "both.mp4", "video", [("frame", 0, 3, near(SEA, 20, .9)), ("frame", 3, 6, near(DOG, 21, .9))])
    media(store, "sea.mp4", "video", [("frame", 0, 3, near(SEA, 22, .9))])
    made = services.SearchService(tmp_path / "index.sqlite")
    made.store = store
    made.searcher = Searcher(store)
    made.embedder = Counting()
    made.got = []
    made.results.connect(lambda request, text, hits: made.got.append((request, text, hits)))
    made.failed.connect(lambda *a: made.got.append(a))
    yield made
    made.embedder = None
    made.searcher = made.store = None


def test_only_unknown_words_are_sent_and_all_at_once(ready):
    ready.search(1, "zsea, zdog", find=Find(("zsea", "zdog")))
    assert ready.embedder.asked == [[prompts.query("zsea"), prompts.query("zdog")]]
    assert ready.got[0][1] == "zsea, zdog" and names(ready.got[0][2])[:2] == ["both.mp4", "sea.mp4"]
    ready.search(2, "zsea, zdog, zcake", find=Find(("zsea", "zdog", "zcake")))
    ready.search(3, "zdog, zsea", find=Find(("zdog", "zsea")))
    assert ready.embedder.asked[1:] == [[prompts.query("zcake")]] and len(ready.got) == 3


def test_without_a_comma_the_same_single_search_is_made(ready, monkeypatch):
    monkeypatch.setattr(ready.searcher, "search_each", lambda *a, **k: pytest.fail("나눠 찾았다"))
    ready.search(1, "zsea zdog")
    assert ready.embedder.asked == [[prompts.query("zsea zdog")]] and ready.got[0][0] == 1
    ready.search(2, "지난달 zsea zdog 파일", None, READING)
    assert ready.embedder.asked[1:] == [[prompts.query("지난달 zsea zdog 파일")]]      # 나머지 말은 위에서 만든 것과 같다


def test_one_sentence_is_searched_without_the_commas(ready):
    ready.search(1, "zsea, zdog", find=Find((), (), "zsea zdog"))
    direct = ready.searcher.search("zsea zdog", ready._vectors[prompts.query("zsea zdog")], limit=30)
    assert ready.embedder.asked == [[prompts.query("zsea zdog")]] and ready.got[0][1:] == ("zsea, zdog", direct)
    assert not any(hit.parts for hit in direct)


def test_a_newer_search_is_not_covered_by_an_older_one(ready):
    real = ready.embedder.embed_texts

    def slow(texts):
        ready.latest = 2                  # 벡터를 만드는 동안 더 입력했다
        return real(texts)

    ready.embedder.embed_texts = slow
    ready.search(1, "zsea, zdog", find=Find(("zsea", "zdog")))
    assert ready.got == []
    ready.search(2, "zsea, zdog", find=Find(("zsea", "zdog")))
    assert [got[0] for got in ready.got] == [2]


def test_a_search_given_up_half_way_sends_nothing(ready):
    """키워드를 하나 찾는 사이 새로 입력했다: 남은 키워드는 찾지 않고, 아무것도 보내지 않는다."""
    real, ranked = ready.searcher._rank, []

    def rank(*a, **k):
        ranked.append(a[0])
        ready.latest = 2
        return real(*a, **k)

    ready.searcher._rank = rank
    ready.search(1, "zsea, zdog", find=Find(("zsea", "zdog")))
    assert ranked == ["zsea"] and ready.got == []
    ready.latest = 3
    ready._waking = True
    ready._meanwhile(False, lambda: (_ for _ in ()).throw(searcher.Superseded()), 2, "zsea, zdog")
    assert ready.got == []


def test_dates_and_kinds_hold_for_every_keyword(ready, monkeypatch):
    film = next(file for file, path in ready.store.db.execute("SELECT id, path FROM files") if path.endswith("sea.mp4"))
    monkeypatch.setattr(services.narrowing, "files", lambda *a: {film})
    ready.search(1, "지난달 zsea, zdog 파일", None, READING, True, Find(("지난달 zsea", "zdog 파일"), ("zsea", "zdog")))
    hits = ready.got[0][2]
    listed = [hit for hit in hits if hit.listed]
    assert names(listed) == ["sea.mp4"] and [part.word for part in listed[0].parts] == ["zsea", "zdog"] and len(hits) > 1
    assert len(ready.embedder.asked) == 1 and len(ready.embedder.asked[0]) == 4


def test_a_stuck_engine_found_while_making_several_is_asked_again(ready):
    """엔진이 다른 말에도 같은 벡터를 준 것을 여러 키워드를 만들다 알았다: 알던 것도 버리고 모두 다시 만든다."""
    ready._vectors[prompts.query("zsea")] = vector(99)
    real, engine = ready.embedder.embed_texts, ready.embedder

    def once(texts):
        engine.embed_texts, engine.doubted = real, (b"x",)
        return real(texts)

    engine.embed_texts = once
    ready.search(1, "zsea, zdog", find=Find(("zsea", "zdog")))
    assert names(ready.got[0][2])[0] == "both.mp4" and engine.asked[-1] == [prompts.query("zsea")]


def test_while_the_engine_wakes_written_words_come_first_and_the_same_way(lab, slept):  # noqa: F811
    with IndexStore(slept.db) as store:
        doc(store, "two.txt", [(1, "harbour boats", unit(5))])
    slept.reload()
    gate, early, full = threading.Event(), [], []
    lab.on_launch = lambda: gate.wait(10)
    slept.early.connect(lambda _r, _t, hits: early.append(hits))
    slept.results.connect(lambda _r, _t, hits: full.append(hits))
    slept.search(2, "harbour, boats", find=Find(("harbour", "boats")))
    assert names(early[0]) == ["two.txt", "lighthouse.txt"] and [held(hit) for hit in early[0]] == [[True, True], [True, False]]
    gate.set()
    assert wait_for(lambda: full)
    assert all([part.word for part in hit.parts] == ["harbour", "boats"] for hit in full[0]) and full[0]      # 켜진 뒤에도 나눠 찾는다
