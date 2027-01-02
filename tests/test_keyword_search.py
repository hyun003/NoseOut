"""여러 키워드를 따로 찾아 한 결과로 모으기 (모델 없이, 만든 벡터로): 세는 기준, 차례, 함께 나오는 곳, 검색 서비스."""

import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from noseout import prompts, searcher, services, when_what  # noqa: E402
from noseout.keywords import Find  # noqa: E402
from noseout.searcher import EACH_GATE, EACH_GROWS, Z_GATE, Moment, Searcher, Spot, each_gate, spots, together_gap  # noqa: E402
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
    assert len(found.row_file) > EACH_GROWS[1]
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
    each = [found._rank(word, v, None, 3.0, False, None, every=True) for word, v in (("zsea", SEA), ("zdog", DOG), ("zcake ztall zwide", CAKE))]
    files = [file for file, path in store.db.execute("SELECT id, path FROM files") if path.endswith(".pdf")]
    assert not any(file in each[2].scored for file in files)
    assert set(found._near(files, each).values()) == {1}


def test_the_measure_grows_with_the_index_without_a_step():
    few, many = EACH_GROWS
    gates = [each_gate(rows) for rows in range(0, 300)]
    assert gates[0] == gates[few] == Z_GATE and gates[many] == gates[-1] == EACH_GATE
    steps = np.diff(gates)
    assert (steps >= 0).all() and steps.max() <= 1 / (many - few) + 1e-9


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
        if rows < 20 or i % 3 and not 90 <= rows <= 105 and rows not in range(EACH_GROWS[0] - 3, EACH_GROWS[0] + 3):
            found.reload()
            continue
        found.reload()
        hits = found.search_each(("zsea", "zdog"), [SEA, DOG])
        seen.append((names(hits)[0], held(hits[0]), names(hits)[1]))
        sizes.append(len(found.row_file))
    assert min(sizes) < EACH_GROWS[0] and max(sizes) > EACH_GROWS[1] and {99, 100, 101} & set(sizes)
    assert set(map(str, seen)) == {str(("clear.mp4", [True, True], "half.mp4"))}


# 함께 나오는 곳


def test_places_within_the_gap_are_together():
    assert [s.at for s in spots([[(10, 13)], [(20, 23)]], 12)] == [10] and not spots([[(10, 13)], [(26, 29)]], 12)
    assert spots([[(10, 20)], [(15, 30)]], 12) == [Spot(15, 15, 20, (0, 1))]                     # 겹치면 겹친 때부터
    three = spots([[(0, 3), (100, 103)], [(5, 8)], [(9, 12), (104, 107)]], 12)
    assert [(s.at, s.words) for s in three] == [(0, (0, 1, 2)), (100, (0, 2))]                    # 이어진 곳에서는 가장 많이 모인 자리 하나
    assert not spots([[(1, 2)], []], 12) and not spots([[(1, 2), (3, 4)]], 12)                   # 같은 키워드끼리는 아니다


def test_the_gap_widens_only_for_long_videos():
    assert together_gap(0) == together_gap(3600) == searcher.TOGETHER and together_gap(4 * 3600) == 24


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
