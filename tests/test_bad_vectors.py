"""엔진이 준 잘못된 벡터를 색인에 적지 않기, 이미 적힌 잘못된 벡터가 다른 것을 찾는 일을 막지 않고 다시 만들어지기."""

import os
import sqlite3
from types import SimpleNamespace

import numpy as np
import pytest
import requests

from noseout import captures, engine, services, transcripts
from noseout.devices import Chooser
from noseout.indexer import Indexer
from noseout.retries import EngineUnstable
from noseout.searcher import Searcher, Spoken
from noseout.store import DIM, ODD, IndexStore
from speech_lab import Voices, lab, said  # noqa: F401
from test_devices import RADEON, Engine, indexed, library, pc  # noqa: F401
from test_index_isolation import states, unit
from test_retry_rules import LONG, folder_with


class Raw(engine.Embedder):
    """진짜 임베더에서 서버만 뺀 것. 벡터를 부탁할 때마다 `change(몇 번째인가, 답, 부탁한 것)`가 답을 바꾼다."""

    def __init__(self, change=lambda number, rows, content: rows, tokens=None):
        self.eos, self.change, self.asked, self.given, self.closed = 1, change, [], tokens, False

    def close(self):
        self.closed = True

    def _post(self, path, body, limit):
        if path == "/tokenize":
            return self.given if self.given is not None else {"tokens": [2, *body["content"].encode()[:4000], 1]}
        content = body["content"]
        self.asked.append(content)
        rows = [{"index": i, "embedding": [unit(one)]} for i, one in enumerate(content if isinstance(content, list) else [content])]
        return self.change(len(self.asked), rows, content)


def spoiled(how):
    """마지막 줄만 망가뜨린다."""
    def change(number, rows, content):
        vector = rows[-1]["embedding"][0]
        rows[-1]["embedding"] = [how(vector)]
        return rows
    return change


def answer(value):
    return lambda number, rows, content: value(rows) if callable(value) else value


WRONG = {
    "767개": spoiled(lambda v: v[:767]), "769개": spoiled(lambda v: v + [0.1]), "없음": spoiled(lambda v: []), "두 벌": spoiled(lambda v: v + v),
    "상수": spoiled(lambda v: [1 / DIM ** 0.5] * DIM), "모두 1": spoiled(lambda v: [1.0] * DIM), "0.2": spoiled(lambda v: [0.2] * DIM),
    "0": spoiled(lambda v: [0.0] * DIM), "너무 큼": spoiled(lambda v: [1e30 * x for x in v]), "저장하면 0": spoiled(lambda v: [1e-9 * x for x in v]),
    "조금 큼": spoiled(lambda v: [1.1 * x for x in v]), "NaN": spoiled(lambda v: [float("nan")] + v[1:]), "무한대": spoiled(lambda v: [float("inf")] + v[1:]),
    "아주 큰 정수": spoiled(lambda v: [10 ** 500] + v[1:]), "글": spoiled(lambda v: ["x"] + v[1:]), "null": spoiled(lambda v: [None] + v[1:]),
    "모자람": answer(lambda rows: rows[:-1]), "더 많음": answer(lambda rows: rows + [{"index": len(rows), "embedding": rows[0]["embedding"]}]),
    "같은 번호": answer(lambda rows: [{**row, "index": 0} for row in rows]), "번호 없음": answer(lambda rows: [{"embedding": row["embedding"]} for row in rows]),
    "이상한 번호": answer(lambda rows: [{**row, "index": {}} for row in rows]),
    "벡터 없음": answer(lambda rows: [{"index": row["index"]} for row in rows]),
    **{f"{value!r}": answer(value) for value in (None, [], {}, 3, "x", [None], [[]], {"error": "x"})}}


@pytest.mark.parametrize("name", WRONG)
def test_every_odd_answer_is_the_same_error(name):
    with pytest.raises(engine.BadAnswer):
        Raw(WRONG[name]).embed_texts(["one", "two", "three"])


@pytest.mark.parametrize("tokens", [{"tokens": []}, {}, [], None or "x", {"tokens": None}, {"tokens": "abc"}, {"tokens": [1, "2"]}, {"tokens": [1.5]}, {"tokens": [True]},
                                    {"tokens": [-1]}, {"tokens": [10 ** 30]}, {"tokens": {"1": 1}}, 7])
def test_every_odd_token_answer_is_the_same_error(tokens):
    with pytest.raises(engine.BadAnswer):
        Raw(tokens=tokens).embed_texts(["one"])


def test_answer_that_is_too_deep(monkeypatch):
    raw = engine.Embedder.__new__(engine.Embedder)
    reply = requests.Response()
    reply.status_code, reply._content = 200, b"[" * 100_000
    raw.http = type("Http", (), {"post": lambda *args, **options: reply})()
    raw.url = ""
    with pytest.raises(engine.BadAnswer):
        raw._post("/embedding", {}, 1)


def test_good_vectors_are_given_as_before():
    """검사는 값을 바꾸지 않는다. 순서가 뒤바뀐 답도 바로잡는다."""
    texts = [f"text {n}" for n in range(5)]
    found = Raw(answer(lambda rows: rows[::-1])).embed_texts(texts)
    right = np.asarray([unit([2, *text.encode(), 1]) for text in texts], np.float32)
    assert found.tobytes() == (right / np.linalg.norm(right, axis=1, keepdims=True)).tobytes()


# 서로 다른 입력에 똑같은 벡터


def stuck(after=0):
    """`after`번째 뒤로는 무엇을 물어도 같은 벡터다. 멀쩡해 보이는 벡터라 하나만 보아서는 알 수 없다."""
    return lambda number, rows, content: [{**row, "embedding": unit("same")} for row in rows] if number > after else rows


def test_same_vector_for_different_inputs():
    with pytest.raises(engine.BadAnswer):
        Raw(stuck()).embed_texts(["one", "two"])
    raw = Raw(stuck())
    first = raw.embed_texts(["one"])[0]                      # 하나뿐일 때는 아직 모른다
    with pytest.raises(engine.BadAnswer):
        raw.embed_texts(["two"])
    assert engine.doubts(raw) == (first.astype(np.float16).tobytes(),) and engine.doubts(raw) == ()


def test_picture_and_text_get_the_same_vector(tmp_path):
    from PIL import Image

    picture = str(tmp_path / "p.png")
    Image.effect_noise((64, 64), 60).convert("RGB").save(picture)
    raw = Raw(stuck())
    raw.embed_texts(["one"])
    with pytest.raises(engine.BadAnswer):
        raw.embed_image(picture)


def test_same_inputs_may_have_the_same_vector():
    """되풀이되는 문단, 앞부분이 같은 긴 글, 이름만 다른 같은 사진: 정말 같은 입력이다. 더 물어보지도 않는다."""
    raw = Raw()
    vectors = raw.embed_texts(["같은 문단"] * 3 + ["다른 문단"])
    assert (vectors[0] == vectors[2]).all() and len(raw.asked) == 1
    raw.embed_texts(["같은 문단"])
    raw = Raw(tokens={"tokens": [2] * 3000})
    raw.embed_texts(["긴 글 하나", "앞이 같은 긴 글"])
    assert raw._media(b"picture", None).tobytes() == raw._media(b"picture", None).tobytes()


def test_different_inputs_that_really_mean_the_same():
    """소리 없는 녹음 둘처럼 입력은 다른데 답이 같을 수 있다: 다른 글에는 다른 답을 하고 이 입력에는 다시 같은 답을 하면 맞는 것이다."""
    def silent(number, rows, content):
        return [{**row, "embedding": unit("silence")} for row in rows] if isinstance(content, dict) else rows

    raw = Raw(silent)
    found = [raw._media(data, None).tobytes() for data in (b"quiet 1", b"quiet 2", b"quiet 1", b"quiet 2")]
    assert len(set(found)) == 1 and len(raw.asked) == 6 and engine.doubts(raw) == ()


def test_stuck_card_goes_on_by_the_cpu_and_earlier_files_are_read_again(pc, tmp_path, library, monkeypatch):
    """그래픽카드가 둘째 파일부터 첫 파일과 같은 벡터를 준다: 나머지를 CPU로 읽고, 앞서 적은 파일도 다시 읽는다."""
    real, made = Engine.embed_texts, {}

    def embed_texts(self, texts):
        if any("quarterly report" in text for text in texts):
            return real(self, texts)
        raw = made.setdefault(id(self), Raw(stuck() if self.device != "none" else lambda number, rows, content: rows))
        raw._recent = self._recent
        try:
            return raw.embed_texts(texts)
        finally:
            self.doubted = engine.doubts(raw)

    monkeypatch.setattr(Engine, "embed_texts", embed_texts)
    pc.cards = [RADEON]
    monkeypatch.setattr(engine, "chooser", Chooser(tmp_path))
    for name in ("a", "b", "c"):
        (library / f"{name}.txt").write_text(f"{name} {name * 3} " + LONG, encoding="utf-8")
    assert set(indexed(tmp_path, library).values()) == {"done"}
    with IndexStore(tmp_path / "index.sqlite") as store:
        vectors = [vector for (vector,) in store.db.execute("SELECT vec FROM segments WHERE kind = 'chunk'")]
        bad = np.asarray(unit("same"), np.float32)
        assert len(vectors) == len(set(vectors)) == 3
        assert not any(np.frombuffer(vector, np.float16) @ bad > 0.9 for vector in vectors)


@pytest.mark.parametrize("name", ["767개", "상수", "너무 큼", "아주 큰 정수", "None"])
def test_bad_answers_of_the_cpu_leave_the_files_to_be_read_again(tmp_path, name):
    root = folder_with(tmp_path, {"a.txt": LONG})
    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises((requests.RequestException, EngineUnstable)):
            Indexer(store, lambda: Raw(WRONG[name])).sync([root])
        assert states(store) == {"a.txt": "pending"} and store.db.execute("SELECT count(vec) FROM segments").fetchone() == (0,)
        Indexer(store, lambda: Raw()).sync([root])
        assert states(store) == {"a.txt": "done"}


def test_bad_answer_for_one_file_leaves_only_that_file(tmp_path):
    root = folder_with(tmp_path, {"a.txt": LONG, "bad.txt": "KILL " + LONG, "c.txt": LONG * 2})

    def change(number, rows, content):
        return WRONG["767개"](number, rows, content) if isinstance(content, list) and any(b"KILL" in bytes(one[1:-1]) for one in content if isinstance(one, list)) else rows

    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, lambda: Raw(change)).sync([root])
        found = states(store)
        assert found.pop("bad.txt") in ("failed", "pending") and set(found.values()) == {"done"}
        Indexer(store, lambda: Raw()).sync([root])                 # 다음에 다시 읽는다
        assert set(states(store).values()) == {"done"}


# 받아쓴 문장과 검색어


def test_sentence_with_a_bad_answer_does_not_stop_the_rest(lab):
    """엔진은 멀쩡한데 한 문장에만 쓸 수 없는 답을 한다: 글은 남기고 벡터만 다음에 다시 만든다."""
    file = lab.record()
    script = said((3, "얼룩말은 아프리카에 산다."), (20, "이상한 문장입니다."), (41, "다음 달 예산을 정합니다."))

    class Picky(Voices):
        broken = True

        def _embed(self, texts):
            if self.broken and any("이상한" in text for text in texts):
                raise engine.BadAnswer("odd")
            return super()._embed(texts)

    voices = Picky(script)
    report = lab.run(voices)
    assert report.done == 1 and len(lab.store.lines(file)) == 3 and [text for _, text, _ in lab.store.odd_lines()] == ["이상한 문장입니다."]
    assert Spoken(lab.store).voiced.tolist() == [True, False, True]
    voices.broken = False
    lab.run(voices)
    assert not lab.store.odd_lines() and Spoken(lab.store).voiced.all()


def test_text_engine_that_only_gives_bad_answers_stops_the_transcription(lab):
    class Broken(Voices):
        def _embed(self, texts):
            raise engine.BadAnswer("odd")

    lab.record()
    with pytest.raises(transcripts.EngineTrouble):
        lab.run(Broken(said((3, "얼룩말은 아프리카에 산다."))))


def test_lines_with_a_doubted_vector_are_made_again(lab):
    """둘째 파일에서야 엔진이 늘 같은 벡터를 준 것을 알았다: 첫 파일의 문장도 다시 만든다."""
    lab.record("하나.m4a", "30"), lab.record("둘.m4a", "31")
    bad = np.asarray(unit("same"), np.float16).tobytes()

    class Late(Voices):
        stuck = True

        def embedder(self):
            made = super().embedder()
            real = made.embed_texts

            def embed_texts(texts):
                if len(texts) > 10 or not self.stuck:
                    return real(texts)
                if len(self.texts) > 60 and self.seen:
                    self.stuck, made.doubted = False, (bad,)
                    raise engine.BadAnswer("same")
                self.seen = True
                return np.frombuffer(bad, np.float16)[None].astype(np.float32).repeat(len(texts), 0)

            made.embed_texts = embed_texts
            return made

        seen = False

    voices = Late(said((3, "얼룩말은 아프리카에 산다.")))
    voices.texts = [""] * 61
    assert lab.run(voices).done == 2
    vectors = lab.store.db.execute("SELECT vec FROM lines").fetchall()
    assert len(vectors) == 2 and (bad,) not in vectors and not lab.store.odd_lines()


def test_remembered_query_vectors_are_dropped(tmp_path):
    """찾는 엔진이 늘 같은 벡터를 준 것을 둘째 검색에서 알았다: 첫 검색어의 벡터를 다시 쓰지 않는다."""
    service = services.SearchService(tmp_path / "index.sqlite")
    service.embedder = Raw(stuck())
    service._launch = lambda: setattr(service, "embedder", Raw()) or setattr(service, "_engine_down", False) or True
    bad = service._embed(1, "one")
    right = service._embed(2, "two")
    assert not (right == bad).all() and "one" not in service._vectors
    assert not (service._embed(3, "one") == bad).all()
