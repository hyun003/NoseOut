"""나눠 찾은 결과를 놓는 순서 네 가지를 견준다 (7단계). 질문은 evals/keywords.json(고르는 값을 정할 때만)과 evals/keywords-order.json(판단).

- 가: 나온 키워드의 수 → 가까이 함께 나온 수 → 점수의 합
- 나: 쉼표만 뺀 한 문장으로 찾은 순서 그대로. 거기 없고 키워드로만 찾은 파일은 그 뒤에 가의 차례로
- 다: 가와 나의 순위를 합친다 (1/(K+순위)의 합, reciprocal rank fusion)
- 라: 가와 같되 긴 파일(구간과 받아쓴 문장이 N개 넘거나 10분 이상)은 가까이 함께 나온 수를 나온 수로 본다
제품의 검색 코드는 바꾸지 않는다. 순서를 정하는 셈은 여기에만 있다.

`--look`는 까닭을 살피는 것이다: 가에서 뜻으로 나온 것으로 세는 기준(z)만 높여 본다. 두 질문 묶음을 모두 본 뒤에 해 본 것이라 판단에는 쓰지 않는다.

usage: .venv\\Scripts\\python scripts\\eval_keywords_order.py --tune | --judge | --speed | --look  [--out results\\keywords-order.json]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from eval_keywords import check, grow  # noqa: E402
from eval_korean import LIMIT, ROOT, build, make  # noqa: E402

from noseout import engine, prompts, searcher  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

WAYS = ("가", "나", "다", "라")
LONG = 30                       # 긴 파일: 구간과 받아쓴 문장을 더해 이만큼 이상이거나 LONG_SECONDS 이상 (채점에 쓰는 정의. 라의 N과 다를 수 있다)
LONG_SECONDS = 600.0
TRY_N, TRY_K = (12, 20, 30, 40), (10, 60)
GATES = (2.0, 2.5, 3.0, 3.5, 4.0)
NEAR = 20.0                     # 정답에서 함께 나온 것으로 보는 사이 (초)


def ranked(find: searcher.Searcher, words: list[str], vectors: list[np.ndarray], gate: float = searcher.Z_GATE) -> tuple[dict, dict, dict]:
    """파일마다 (나온 수, 가까이 함께 나온 수, 점수의 합). Searcher.search_each와 같은 셈이다."""
    scores = find._scores(np.stack(vectors, axis=1))
    each = [find._rank(word, vectors[i], None, gate, False, None, scores[:, i], {}) for i, word in enumerate(words)]
    count = Counter(file for found in each for file in found.scored)
    near = {**dict.fromkeys(count, 1), **{file: found[0] for file, found in find._together([file for file, n in count.items() if n > 1], each).items()}}
    return count, near, {file: sum(found.scored.get(file, 0.0) for found in each) for file in count}


def orders(find, words: list[str], vectors: list[np.ndarray], joined: list, size: dict, n: int, k: int) -> dict[str, list[int]]:
    count, near, score = ranked(find, words, vectors)
    first = sorted(count, key=lambda f: (-count[f], -near[f], -score[f], f))
    place = {file: i + 1 for i, file in enumerate(first)}
    whole = {file: i + 1 for i, file in enumerate(joined)}
    both = sorted({*place, *whole}, key=lambda f: (-(1 / (k + place[f]) if f in place else 0) - (1 / (k + whole[f]) if f in whole else 0), place.get(f, 1e9), f))

    def held(file: int) -> int:
        return near[file] if size.get(file, 0) > n else count[file]

    return {"가": first, "나": [*joined[:LIMIT], *(f for f in first if f not in whole or whole[f] > LIMIT)], "다": both,
            "라": sorted(count, key=lambda f: (-held(f), -near[f], -score[f], f))}


def together(held: dict, words: list[str]) -> bool:
    """정답에서 모든 키워드가 NEAR초 안의 사이로 이어져 나오는 곳이 있는가."""
    group, end = set(), float("-inf")
    for start, stop, word in sorted((start, stop, word) for word in words for start, stop in held[word]):
        group, end = (group | {word}, max(end, stop)) if start <= end + NEAR else ({word}, stop)
        if group == set(words):
            return True
    return False


def ahead(place: dict[int, int], full: list[int], single: list[int]) -> int:
    """모두 나온 파일이 하나만 나온 파일보다 위에 놓인 짝의 수. `place`: 보이는 결과의 순위. 모두 나온 파일이 결과에 없으면 진 것이다: 둘 다 없는 것도."""
    return sum(a in place and place[a] < place.get(b, float("inf")) for a in full for b in single)


def measure(db: Path, sets: list[tuple[dict, dict, Path]], ns: tuple, ks: tuple, gates: tuple = ()) -> dict:
    out: dict = {"rows": []}
    with IndexStore(db) as store, engine.Embedder(engine.ServerConfig(media_model=None)) as embedder:
        find = searcher.Searcher(store)
        size = Counter(find.row_file.tolist())
        size.update(find.spoken.file.tolist())
        for (file,) in store.db.execute("SELECT id FROM files WHERE CAST(json_extract(info, '$.duration') AS REAL) >= ?", (LONG_SECONDS,)):
            size[file] = max(size[file], 1000)
        asked = [(q, times, base) for evals, times, base in sets for q in evals["queries"]]
        texts = sorted({text for q, _, _ in asked for text in [*q["words"], " ".join(q["words"])]})
        vectors = dict(zip(texts, embedder.embed_texts([prompts.query(text) for text in texts])))
        path = dict(store.db.execute("SELECT id, path FROM files"))
        for q, times, base in asked:
            number = {name: file for file, full in path.items() if Path(full).is_relative_to(base) for name in [Path(full).relative_to(base).as_posix()]}
            words, text = q["words"], " ".join(q["words"])
            hits = find.search(text, vectors[text], limit=10_000)
            byname = {find_path: file for file, find_path in path.items()}
            joined = [byname[hit.path] for hit in hits]
            expect = {number[name] for name in q["expect"]}
            real = [word for word in words if word not in q.get("missing", [])]
            clips = {name: held for name, held in times.items() if name.startswith(("영상/", "녹음/"))}
            full = [number[name] for name, held in clips.items() if all(word in held for word in real) and together(held, real)]
            single = [number[name] for name, held in clips.items() if sum(word in held or word + "?" in held for word in real) == 1]
            row = {"q": ", ".join(words), "tag": q["tag"], "ways": {}}
            found = {f"라{n}" if way == "라" else f"다{k}" if way == "다" else way: order for n in ns for k in ks
                     for way, order in orders(find, words, [vectors[word] for word in words], joined, size, n, k).items()}
            for gate in gates:
                count, near, score = ranked(find, words, [vectors[word] for word in words], gate)
                found[f"z{gate}"] = sorted(count, key=lambda f: (-count[f], -near[f], -score[f], f))
            for label, order in found.items():
                place = {file: i + 1 for i, file in enumerate(order[:LIMIT])}
                rank = min((place[file] for file in expect if file in place), default=None)
                above = [file for file in order[:(rank or LIMIT + 1) - 1] if size[file] >= LONG and file not in expect]
                row["ways"][label] = {"rank": rank, "long_above": len(above), "pairs": [
                    ahead(place, full, single), len(full) * len(single)],
                    "top": [Path(path[file]).name for file in order[:3]]}
            out["rows"].append(row)
    out["ways"] = {label: total(out["rows"], label) for label in out["rows"][0]["ways"]}
    out["by_tag"] = {tag: {label: total([r for r in out["rows"] if tag in r["tag"]], label, short=True) for label in out["ways"]}
                     for tag in sorted({tag for r in out["rows"] for tag in r["tag"]})}
    return out


def total(rows: list[dict], label: str, short: bool = False) -> dict:
    found = [r["ways"][label] for r in rows]
    missing = [r["ways"][label]["rank"] for r in rows if "one-missing" in r["tag"]]
    pairs = [sum(f["pairs"][i] for f in found) for i in (0, 1)]
    out = {"n": len(rows), "top1": sum(f["rank"] == 1 for f in found), "top3": sum(f["rank"] is not None and f["rank"] <= 3 for f in found)}
    return out if short else {**out, "missing_top1": f"{sum(rank == 1 for rank in missing)}/{len(missing)}", "long_above": sum(f["long_above"] > 0 for f in found),
                              "pairs": f"{pairs[0]}/{pairs[1]}", "pair_rate": round(pairs[0] / max(pairs[1], 1), 3)}


def speed(source: Path, rows: int, queries: list[dict], n: int, k: int) -> dict:
    """합성 색인에서 순서까지 정하는 시간. 결과 줄을 만드는 시간은 네 가지가 같아 넣지 않는다."""
    out = ROOT / ".tmp" / f"keywords-{rows}.sqlite"
    if not out.exists():
        grow(source, out, rows)
    with IndexStore(out) as store:
        find, rng = searcher.Searcher(store), np.random.default_rng(3)
        size = Counter(find.row_file.tolist())
        took: dict[str, list[float]] = {}
        for _ in range(3):
            for words in [q["words"] for q in queries if len(q["words"]) == 3][:8]:
                vectors = [find.matrix[rng.integers(len(find.matrix))].astype(np.float32) for _ in range(4)]
                started = time.perf_counter()
                ranked(find, words, vectors[:3])
                split = time.perf_counter()
                find._rank(" ".join(words), vectors[3], None, searcher.Z_GATE, False, None)
                whole = time.perf_counter()
                orders_only = ranked_orders(size, n, k)
                took.setdefault("가·라", []).append((split - started + orders_only) * 1000)
                took.setdefault("나·다", []).append((whole - started + orders_only) * 1000)
        return {"segments": len(find.matrix), **{way: round(statistics.median(each), 1) for way, each in took.items()}}


def ranked_orders(size: dict, n: int, k: int) -> float:
    """몇천 개를 차례로 놓는 시간(초)."""
    started = time.perf_counter()
    sorted(size, key=lambda f: (-(size[f] if size[f] > n else 1), 1 / (k + f)))
    return time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tune", action="store_true")
    parser.add_argument("--judge", action="store_true")
    parser.add_argument("--speed", action="store_true")
    parser.add_argument("--look", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "keywords-order.json")
    args = parser.parse_args()

    def load(name: str) -> tuple[dict, dict, Path]:
        evals = json.loads((ROOT / "evals" / name).read_text(encoding="utf-8"))
        times = json.loads((ROOT / "evals" / evals["times"]).read_text(encoding="utf-8"))
        # `far`: 모두 나오지만 멀리 떨어져 나오는 긴 파일. 정답이 아니라 정답보다 아래에 있어야 하는 것이다
        check({**evals, "queries": [{**q, "expect": [*q["expect"], *q.get("far", [])]} for q in evals["queries"]]}, times, (ROOT / evals["base"]).resolve())
        return evals, times, (ROOT / evals["base"]).resolve()

    old = ROOT / ".index" / "keywords.sqlite"
    if args.tune:
        label, result = "tune", measure(old, [load("keywords.json")], TRY_N, TRY_K)
    else:
        evals, times, base = load("keywords-order.json")
        n, k, db = evals["chosen"]["N"], evals["chosen"]["K"], ROOT / ".index" / "keywords-order.sqlite"
        if args.look:
            label = "look"
            result = {"ways": {f"{name}: {way}": each for name, one in (("39개", load("keywords.json")), ("46개", (evals, times, base)))
                               for way, each in measure(db, [one], (), (), GATES)["ways"].items()}}
        elif args.speed:
            label, result = "speed-100k", speed(old, 100_000, evals["queries"], n, k)
        else:
            if not db.exists():
                with sqlite3.connect(old) as source, sqlite3.connect(db) as new:
                    source.backup(new)
            built = build(db, [base, *(make(folder).resolve() for folder in evals["with"])])
            label, result = "judge", {"index": built, **measure(db, [(evals, times, base)], (n,), (k,))}
    for way, each in result.get("ways", result).items():
        print(way, each)
    for tag, each in result.get("by_tag", {}).items():
        print("  ", tag, {way: f"{v['top1']}/{v['top3']}/{v['n']}" for way, v in each.items()})
    for row in result.get("rows", []):
        print("    ", row["q"], {way: (v["rank"], v["long_above"]) for way, v in row["ways"].items()})
    kept = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
    args.out.write_text(json.dumps({**kept, label: result}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
