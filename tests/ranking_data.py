"""순위가 바뀌지 않았는지 볼 때 쓰는 합성 색인과 검색들 (모델 없이, 정해진 난수의 벡터로)."""

import numpy as np

from excerpts import seen
from noseout.searcher import Searcher
from noseout.store import DIM, IndexStore

QUERIES = [("zebra", 1, None), ("zebra 영상", 1, None), ("회의 녹음", 2, None), ("얼룩말 줄무늬", 1, None),
           ("회의", 2, {"audio", "video"}), ("clip_07", 3, None), ("줄무늬", None, None), ("비용", 3, {"doc", "pdf"})]


def vector(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=DIM).astype(np.float32)
    return v / np.linalg.norm(v)


def near(target: np.ndarray, seed: int, share: float) -> np.ndarray:
    v = share * target + (1 - share) * vector(seed)
    return (v / np.linalg.norm(v)).astype(np.float32)


def build(path) -> IndexStore:
    store, rng, seed = IndexStore(path), np.random.default_rng(7), 1000
    targets = {n: vector(n) for n in (1, 2, 3)}

    def closeness() -> float:
        return float(rng.choice([0.0, 0.1, 0.3, 0.5, 0.7], p=[0.6, 0.15, 0.1, 0.1, 0.05]))

    for number in range(60):
        kind = ("video", "audio", "image", "pdf", "doc")[number % 5]
        folder = "회의" if number % 7 == 0 else "etc"
        file = store.upsert_file(f"data/{folder}/clip_{number:02d}.{kind}", kind, 1, 1.0, number + 1, 1)
        for piece in range({"video": 40, "audio": 12, "image": 1, "pdf": 6, "doc": 4}[kind]):
            seed += 1
            vec = near(targets[int(rng.integers(1, 4))], seed, closeness())
            if kind == "video":
                store.add_segment(file, "frame", "image", loc=0.5 + 3 * piece, loc_end=3.5 + 3 * piece, vector=vec)
            elif kind == "audio":
                store.add_segment(file, "audio", "audio", loc=25.0 * piece, loc_end=25.0 * piece + 30, vector=vec)
            elif kind == "image":
                store.add_segment(file, "image", "image", vector=vec)
            else:
                text = ("얼룩말 줄무늬 관찰 기록 " if rng.random() < 0.2 else "비용 정산 안내 ") + f"{number} {piece}"
                store.add_segment(file, "page" if kind == "pdf" else "chunk", "text", loc=piece + 1, text=text, vector=vec)
        store.finish(file, "done", info={"duration": "120.0"} if kind in ("video", "audio") else {})
    store.commit()
    return store


def run(store: IndexStore) -> list:
    searcher = Searcher(store)
    return [[[h.path, h.kind, round(h.score, 3), None if h.z is None else round(h.z, 3), h.keyword_rank, h.segment,
              h.segment_id, h.loc, seen(h.excerpt)] for h in searcher.search(text, None if seed is None else vector(seed), kinds=kinds)]
            for text, seed, kinds in QUERIES]
