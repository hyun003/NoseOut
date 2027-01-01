"""파일을 1, 2, 3, 5, 10, 20개만 색인했을 때 뜻으로 찾는 검색을 잰다 (evals/small.json). 한국어 질문 30개(eval_korean.py)와 따로 본다.

파일 묶음을 바꿔 가며 정답이 결과 3위 안에 나오는 비율과, 정답이 없는 묶음에서 나온 결과 수를 센다. 자료는 한 번만 색인하고,
묶음마다 제품의 검색기에 그 파일의 벡터만 남긴다. `before`: 평범한 글로 눈금을 채우지 않던 때의 점수.

usage: .venv\\Scripts\\python scripts\\eval_small.py [--out results\\small-index.json] [--db .index\\small.sqlite]"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from eval_korean import make  # noqa: E402
from noseout import engine, indexer, prompts, searcher  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

SIZES = (1, 2, 3, 5, 10, 20)
ROUNDS = 20               # 질문마다 파일 묶음을 바꿔 보는 횟수
GROUPS = {"doc": "글", "pdf": "글", "image": "사진", "screenshot": "사진", "video": "영상", "audio": "녹음"}


def questions() -> tuple[list[tuple[str, str]], list[str]]:
    small = json.loads((ROOT / "evals" / "small.json").read_text(encoding="utf-8"))
    found = [(q["q"], q["expect"]) for q in small["media"]]
    for name, folder in (("test_data", "test_data"), ("holdout", "test_data_holdout")):
        for q in json.loads((ROOT / "evals" / f"{name}.json").read_text(encoding="utf-8"))["queries"]:
            if isinstance(q.get("expect"), str) and "/long/" not in q["expect"]:
                found.append((q["q"], f"{folder}/{q['expect']}"))
    return found, small["unrelated"]


class Few(searcher.Searcher):
    """고른 파일만 색인한 것처럼 찾는다."""

    def reload(self) -> None:
        super().reload()
        self.whole = self.row_segment, self.row_file, self.row_modality, self.row_sets_scale, self.matrix

    def choose(self, files: list[int]) -> None:
        keep = np.isin(self.whole[1], files)
        self.row_segment, self.row_file, self.row_modality, self.row_sets_scale, self.matrix = (a[keep] for a in self.whole)
        self.chosen = set(files)

    def found(self, text: str, vector: np.ndarray, enough: int) -> list[int]:
        searcher.ENOUGH, kept = enough, searcher.ENOUGH
        try:
            return [hit.path for hit in self.search(text, vector, limit=30, allowed_files=self.chosen)]
        finally:
            searcher.ENOUGH = kept


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--db", type=Path, default=ROOT / ".index" / "small.sqlite")
    args = parser.parse_args()
    asked, unrelated = questions()
    with IndexStore(args.db) as store:
        with engine.Embedder() as embedder:
            indexer.Indexer(store, embedder).sync([make("test_data"), make("test_data_holdout")])
            vectors = dict(zip([q for q, _ in asked] + unrelated,
                               embedder.embed_texts([prompts.query(q) for q in [q for q, _ in asked] + unrelated])))
        files = {Path(path).relative_to(ROOT).as_posix(): (number, kind) for number, path, kind in store.db.execute(
            "SELECT id, path, kind FROM files WHERE state = 'done'") if "/long/" not in Path(path).as_posix()}
        few, random, out = Few(store), np.random.default_rng(1), {}
        ways = {"before": 0, "after": searcher.ENOUGH}
        for size in SIZES:
            right, wrong, segments = defaultdict(list), defaultdict(list), []
            for question, expect in [*asked, *((q, None) for q in unrelated)]:
                others = [number for name, (number, _) in files.items() if name != expect]
                for _ in range(ROUNDS):
                    others_now = [int(n) for n in random.choice(others, size, replace=False)]
                    few.choose(others_now)                       # 정답이 없는 묶음
                    for way, enough in ways.items():
                        wrong[way].append(len(few.found(question, vectors[question], enough)))
                    if expect is None:
                        continue
                    number, kind = files[expect]
                    few.choose([number, *others_now[1:]])
                    segments.append(len(few.row_file))
                    for way, enough in ways.items():
                        hits = few.found(question, vectors[question], enough)[:3]
                        right[way, GROUPS[kind]].append(str(ROOT / expect) in hits)
            out[size] = {"segments": round(float(np.mean(segments)), 1), **{way: {
                "found": round(float(np.mean([x for (w, _), xs in right.items() if w == way for x in xs])), 3),
                **{group: round(float(np.mean(xs)), 3) for (w, group), xs in right.items() if w == way},
                "wrong_hits": round(float(np.mean(wrong[way])), 3),
                "wrong_any": round(float(np.mean(np.array(wrong[way]) > 0)), 3)} for way in ways}}
            print(f"파일 {size:2d}개 (구간 평균 {out[size]['segments']})")
            for way in ways:
                print(f"   {way:6s}", out[size][way])
    if args.out:
        args.out.write_text(json.dumps({"questions": len(asked), "unrelated": len(unrelated), "rounds": ROUNDS, "files": len(files),
                                        "sizes": out}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
