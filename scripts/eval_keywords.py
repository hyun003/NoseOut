"""여러 가지를 쉼표로 나눠 찾기와 한 문장으로 찾기를 견준다 (evals/keywords.json). 자료는 scripts/make_keywords_data.py가 만든다.

제품의 색인기, 받아쓰기, 검색기와 실제 엔진을 그대로 쓴다. 채점 방법과 판단 기준은 evals/keywords.json에 결과를 보기 전에 적어 두었다.
앞의 평가 세트를 이미 읽어 둔 색인(.index/korean.sqlite)이 있으면 그 사본에 새 자료만 더 읽힌다: 나눠 찾기는 색인을 다시 만들지 않아도 된다.

usage: .venv\\Scripts\\python scripts\\eval_keywords.py [--out results\\keywords.json] [--db .index\\keywords.sqlite]
       .venv\\Scripts\\python scripts\\eval_keywords.py --speed [--rows 100000]      (엔진 없이: 합성 색인에서 찾는 시간)
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import statistics
import sys
import time
from contextlib import closing
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from eval_korean import LIMIT, ROOT, build, make  # noqa: E402

from noseout import engine, prompts, searcher  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

GAPS = (3, 6, 9, 12, 15, 20, 25, 30)
WIDER = {"frame": 1.5, "capture": 1.5, "speech": .5, "audio": 0.0}      # 정답 구간을 앞뒤로 넓히는 초
Spans = list[list[float]]
_RUN = r"  .venv\Scripts\python scripts" + "\\"
# 평가에 필요한 것과 그것을 만드는 명령. 앞의 것이 있어야 뒤의 것을 만든다
_SOUNDS = "(폴더는 scripts/eval_transcripts.py sounds로 만든 소리 폴더. 받을 것은 그 파일의 첫머리에)"
HOW = {
    "test_data_keywords": f"{_RUN}make_keywords_data.py --sounds <폴더>   {_SOUNDS}",
    "test_data_keywords_order": f"{_RUN}make_keywords_order_data.py --sounds <폴더>   {_SOUNDS}",
    "test_data_keywords_ways": f"{_RUN}make_keywords_ways_data.py --sounds <폴더>   {_SOUNDS}",
    "keywords.sqlite": f"{_RUN}eval_keywords.py   (실제 엔진으로 자료를 읽는다)",
    "keywords-order.sqlite": f"{_RUN}eval_keywords_order.py --judge   (실제 엔진으로 자료를 읽는다)",
}


def need(path: Path) -> Path:
    """있어야 하는 폴더나 색인. 없으면 무엇을 어떤 명령으로 만드는지 알리고 끝낸다 (sqlite3.connect는 없는 색인을 빈 것으로 만들어 버린다)."""
    if not path.exists():
        raise SystemExit(f"{'색인이' if path.suffix else '자료 폴더가'} 없습니다: {path.name}\n먼저 이것으로 만드세요:\n{HOW.get(path.name, '  (직접 준 파일입니다. 경로를 확인하세요)')}")
    return path


def need_engine() -> None:
    """실제 엔진으로 재기 전에: 없으면 몇 분을 읽다가가 아니라 처음에 알린다."""
    for path in (engine.SERVER_EXE, engine.TEXT_MODEL):
        if not Path(path).is_file():
            raise SystemExit(f"엔진 파일이 없습니다: {Path(path).name}\nvendor 폴더는 scripts\\prepare_runtime.ps1로 준비하고, 모델은 README의 '모델'을 보고 models 폴더에 둡니다")


def copied(source: Path, out: Path) -> None:
    """앞의 평가가 읽어 둔 색인의 사본."""
    out.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(need(source))) as old, closing(sqlite3.connect(out)) as new:
        old.backup(new)


def touches(moment, spans: Spans | None) -> bool:
    wide = WIDER[moment.kind]
    return any(moment.start < end + wide and moment.end > start - wide for start, end in spans or [])


def check(evals: dict, times: dict, base: Path) -> None:
    """정답이 자료와 맞는지, 키워드가 파일 이름에 나오지 않는지."""
    need(base)
    for name in times:
        if not (base / name).is_file():
            raise SystemExit(f"자료에 파일이 없습니다: {name}\n자료를 다시 만드세요:\n{HOW.get(base.name, '')}")
    for q in evals["queries"]:
        wanted = [word for word in q["words"] if word not in q.get("missing", [])]
        full = {name for name, held in times.items() if all(word in held for word in wanted)}
        if full != set(q["expect"]):
            raise SystemExit(f"정답이 자료와 다릅니다: {q['words']} {full}")
        named = [(word, name) for word in q["words"] for name in times if word.replace(" ", "") in Path(name).stem.replace(" ", "")]
        if named:
            raise SystemExit(f"키워드가 파일 이름에 있습니다: {named}")
    for word in evals["nowhere"]:
        if any(word in held for held in times.values()):
            raise SystemExit(f"어디에도 없어야 하는 말이 있습니다: {word}")


def best(spots: list[searcher.Spot]) -> searcher.Spot | None:
    return min(spots, key=lambda spot: (-len(spot.words), spot.at), default=None)


def first_place(hit, split: bool) -> float:
    spot = best(hit.spots) if split else None
    return spot.at if spot is not None else searcher.look_at(hit, float(hit.info.get("duration") or 0))


def right_place(hit, at: float, span: list[float]) -> bool:
    return span[0] - 3 <= at <= span[1] + 3 or any(m.kind == "audio" and abs(m.start - at) < .01 and m.end > span[0] and m.start < span[1]
                                                   for m in hit.moments)


def judge(q: dict, hits: list, name, times: dict, split: bool) -> dict:
    names = [name(hit.path) for hit in hits]
    rank = min((names.index(file) + 1 for file in q["expect"] if file in names), default=None)
    timed = [file for file in q["expect"] if file.startswith(("영상/", "녹음/"))][:1]
    row = {"rank": rank, "hits": len(hits), "top": names[:3], "asked": 0, "pointed": 0, "shown": 0, "wrong": 0}
    for file in timed:
        held, hit = times[file], hits[names.index(file)] if file in names else None
        here = [word for word in q["words"] if word in held]
        row["asked"] = len(here)
        if hit is None:
            continue
        parts = {part.word: part.moments for part in hit.parts} if split else dict.fromkeys(q["words"], hit.moments)
        row["missed"] = [word for word in here if not any(touches(m, held[word]) for m in parts[word])]
        row["pointed"] = len(here) - len(row["missed"])
        pairs = [(m, [word]) for word, moments in parts.items() for m in moments] if split else [(m, q["words"]) for m in hit.moments]
        for moment, words in pairs:
            if any(touches(moment, held.get(word)) for word in words):
                row["shown"] += 1
            elif not any(touches(moment, held.get(word + "?")) for word in words):
                row["shown"] += 1
                row["wrong"] += 1
        if "together" in q:
            row["at"] = round(first_place(hit, split), 1)
            row["first"] = right_place(hit, row["at"], q["together"])
        if split:
            row["forced"] = [word for word in q.get("missing", []) if any(p.word == word and p.hit is not None for p in hit.parts)]
    if split and not timed and rank:
        row["forced"] = [word for word in q.get("missing", []) if any(p.word == word and p.hit is not None for p in hits[rank - 1].parts)]
    return row


def total(rows: list[dict]) -> dict:
    asked, shown = sum(r["asked"] for r in rows), sum(r["shown"] for r in rows)
    firsts = [r.get("first", False) for r in rows if r["has_together"]]
    return {"n": len(rows), "top1": sum(r["rank"] == 1 for r in rows), "top3": sum(r["rank"] is not None and r["rank"] <= 3 for r in rows),
            "pointed": f"{sum(r['pointed'] for r in rows)}/{asked}", "pointed_rate": round(sum(r["pointed"] for r in rows) / max(asked, 1), 3),
            "wrong": f"{sum(r['wrong'] for r in rows)}/{shown}", "wrong_rate": round(sum(r["wrong"] for r in rows) / max(shown, 1), 3),
            "first": f"{sum(firsts)}/{len(firsts)}", "hits": round(statistics.mean(r["hits"] for r in rows), 1)}


def measure(db: Path, evals: dict, times: dict, base: Path) -> dict:
    with IndexStore(db) as store, engine.Embedder(engine.ServerConfig(media_model=None)) as embedder:
        find = searcher.Searcher(store)
        asked = [*evals["queries"], *evals["nothing"]]
        words = sorted({word for q in asked for word in q["words"]} | set(evals["nowhere"]))
        texts = [*words, *(q["sentence"] for q in asked), *(" ".join(q["words"]) for q in asked)]
        made = embedder.embed_texts([prompts.query(text) for text in texts])
        vectors = dict(zip(texts, made))

        def name(path: str) -> str:
            path = Path(path)
            return path.relative_to(base).as_posix() if path.is_relative_to(base) else path.relative_to(ROOT).as_posix()

        def split(q: dict) -> list:
            return find.search_each(q["words"], [vectors[word] for word in q["words"]], limit=LIMIT)

        def whole(text: str) -> list:
            return find.search(text, vectors[text], limit=LIMIT)

        out: dict = {"questions": {}}
        found = {"sentence": [whole(q["sentence"]) for q in evals["queries"]], "joined": [whole(" ".join(q["words"])) for q in evals["queries"]],
                 "split": [split(q) for q in evals["queries"]]}
        main = [i for i, q in enumerate(evals["queries"]) if "missing" not in q]
        for way, each in found.items():
            rows = [{"q": ", ".join(q["words"]), "has_together": "together" in q, **judge(q, hits, name, times, way == "split")}
                    for q, hits in zip(evals["queries"], each)]
            tags = sorted({tag for q in evals["queries"] for tag in q["tag"]})
            out[way] = total([rows[i] for i in main])
            out[way]["by_tag"] = {tag: total([rows[i] for i, q in enumerate(evals["queries"]) if tag in q["tag"]]) for tag in tags}
            out["questions"][way] = rows
        out["forced"] = forced(find, vectors, words, evals, times, name, out["questions"]["split"])
        out["nothing"] = {"n": len(evals["nothing"]), "sentence": [len(whole(q["sentence"])) for q in evals["nothing"]],
                          "joined": [len(whole(" ".join(q["words"]))) for q in evals["nothing"]], "split": [len(split(q)) for q in evals["nothing"]]}
        out["gaps"], kept = {}, searcher.TOGETHER
        for gap in GAPS:
            searcher.TOGETHER = float(gap)
            rows = [(q, judge(q, hits, name, times, True), hits) for q in evals["queries"] if "gap" in q for hits in [split(q)]]
            far = [(q, hit) for q, row, hits in rows if q["gap"] >= 40 for hit in hits if name(hit.path) in q["expect"]]
            out["gaps"][str(gap)] = {"first": sum(row.get("first", False) for q, row, _ in rows if "together" in q),
                                     "of": sum("together" in q for q, _, _ in rows),
                                     "far_joined": sum(any(len(spot.words) == len(q["words"]) for spot in hit.spots) for q, hit in far), "far": len(far),
                                     "top3": sum(row["rank"] is not None and row["rank"] <= 3 for _, row, _ in rows)}
        searcher.TOGETHER = kept
        out["seconds"] = pace(find, embedder, evals["queries"], vectors)
    return out


def forced(find, vectors: dict, words: list[str], evals: dict, times: dict, name, rows: list[dict]) -> dict:
    """키워드 × 파일마다, 거기 없는 키워드를 나왔다고 한 비율."""
    pairs, wrong, held, right, by_kind = 0, 0, 0, 0, {}
    nowhere = {}
    for word in words:
        out = {name(hit.path): hit for hit in find.search_each([word], [vectors[word]], limit=10_000)}
        if word in evals["nowhere"]:
            nowhere[word] = [len(out), *list(out)[:3]]
        for file, inside in times.items():
            kind = by_kind.setdefault(Path(file).suffix, [0, 0])
            if word in inside:
                held, right = held + 1, right + (file in out)
            elif word + "?" not in inside:
                pairs, wrong = pairs + 1, wrong + (file in out)
                kind[0], kind[1] = kind[0] + (file in out), kind[1] + 1
    missing = [(q, row) for q, row in zip(evals["queries"], rows) if "missing" in q and row["rank"]]
    return {"pairs": f"{wrong}/{pairs}", "rate": round(wrong / pairs, 3), "found": f"{right}/{held}", "by_kind": {k: f"{a}/{b}" for k, (a, b) in by_kind.items()},
            "nowhere_files_of_all": len(find.file_kind), "nowhere": nowhere,
            "in_expected": f"{sum(bool(row.get('forced')) for _, row in missing)}/{len(missing)}"}


def pace(find, embedder, queries: list[dict], vectors: dict) -> dict:
    """벡터 만들기와 찾기에 걸리는 시간(중앙값, 밀리초). 번갈아 다섯 번."""
    took: dict[str, list[float]] = {}

    def timed(label: str, run) -> None:
        started = time.perf_counter()
        run()
        took.setdefault(label, []).append((time.perf_counter() - started) * 1000)

    three = [q for q in queries if len(q["words"]) == 3]
    five = [[*a["words"], *b["words"]][:5] for a, b in zip(three, three[1:])]
    for _ in range(5):
        for q, more in zip(three, five):
            timed("embed_sentence", lambda: embedder.embed_texts([prompts.query(q["sentence"])]))
            timed("embed_3_together", lambda: embedder.embed_texts([prompts.query(word) for word in q["words"]]))
            timed("embed_3_one_by_one", lambda: [embedder.embed_texts([prompts.query(word)]) for word in q["words"]])
            timed("embed_5_together", lambda: embedder.embed_texts([prompts.query(word) for word in more]))
            timed("search_sentence", lambda: find.search(q["sentence"], vectors[q["sentence"]], limit=LIMIT))
            timed("search_3", lambda: find.search_each(q["words"], [vectors[word] for word in q["words"]], limit=LIMIT))
            timed("search_5", lambda: find.search_each(more, [vectors[word] for word in more], limit=LIMIT))
    return {label: round(statistics.median(each), 1) for label, each in took.items()}


def grow(source: Path, out: Path, rows: int) -> None:
    """실제 색인의 파일을 벡터만 조금씩 흔들어 여러 번 복사한 색인."""
    out.parent.mkdir(exist_ok=True)
    half = out.with_name(out.name + ".part")                  # 만들다 멈춘 것을 다 된 색인으로 쓰지 않게
    shutil.copyfile(need(source), half)
    db = sqlite3.connect(half)
    db.execute("PRAGMA synchronous = OFF")
    rng, have = np.random.default_rng(7), db.execute("SELECT count(*) FROM segments WHERE vec IS NOT NULL").fetchone()[0]
    columns = [row[1] for row in db.execute("PRAGMA table_info(files)")]
    files, segments = db.execute("SELECT * FROM files").fetchall(), db.execute("SELECT * FROM segments").fetchall()
    written = {rowid: rest for rowid, *rest in db.execute("SELECT rowid, name, body, original FROM fts")}
    step_file, step_row = max(f[0] for f in files), max(s[0] for s in segments)
    path_at, key_at = columns.index("path"), columns.index("path_key")
    for n in range(1, -(-rows // have)):
        db.executemany(f"INSERT INTO files VALUES ({','.join('?' * len(columns))})", [
            tuple(value + n * step_file if i == 0 else f"{value}~{n}" if i in (path_at, key_at) else value for i, value in enumerate(row)) for row in files])
        grown = []
        for row in segments:
            vec = row[7]
            if vec is not None:
                moved = np.frombuffer(vec, np.float16).astype(np.float32) + rng.normal(0, .02, len(vec) // 2).astype(np.float32)
                vec = (moved / np.linalg.norm(moved)).astype(np.float16).tobytes()
            grown.append((row[0] + n * step_row, row[1] + n * step_file, *row[2:7], vec))
        db.executemany("INSERT INTO segments VALUES (?,?,?,?,?,?,?,?)", grown)
        db.executemany("INSERT INTO fts(rowid, name, body, original) VALUES (?,?,?,?)", [(rowid + n * step_row, *rest) for rowid, rest in written.items()])
    db.commit()
    db.close()
    half.replace(out)


def speed(source: Path, rows: int, evals: dict) -> dict:
    """합성 색인에서 찾는 시간. 벡터는 실제 색인의 구간에서 고른 것이라 아무 데나 맞지 않는다."""
    out = ROOT / ".tmp" / f"keywords-{rows}.sqlite"
    if not out.exists():
        grow(source, out, rows)
    with IndexStore(out) as store:
        find = searcher.Searcher(store)
        rng = np.random.default_rng(3)
        picked = {word: find.matrix[rng.integers(len(find.matrix))].astype(np.float32) for q in evals["queries"] for word in [*q["words"], q["sentence"]]}
        took: dict[str, list[float]] = {}
        three = [q for q in evals["queries"] if len(q["words"]) == 3]
        for _ in range(3):
            for a, b in zip(three[:8], three[1:9]):
                five = [*a["words"], *b["words"]][:5]
                for label, run in (("search_sentence", lambda: find.search(a["sentence"], picked[a["sentence"]], limit=LIMIT)),
                                   ("search_1_word", lambda: find.search(a["words"][0], picked[a["words"][0]], limit=LIMIT)),
                                   ("search_3", lambda: find.search_each(a["words"], [picked[w] for w in a["words"]], limit=LIMIT)),
                                   ("search_5", lambda: find.search_each(five, [picked[w] for w in five], limit=LIMIT))):
                    started = time.perf_counter()
                    run()
                    took.setdefault(label, []).append((time.perf_counter() - started) * 1000)
        return {"segments": len(find.matrix), "files": len(find.file_kind),
                **{label: {"median": round(statistics.median(each), 1), "max": round(max(each), 1)} for label, each in took.items()}}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=ROOT / ".index" / "keywords.sqlite")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--speed", action="store_true")
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--label", default="result")
    args = parser.parse_args()
    evals = json.loads((ROOT / "evals" / "keywords.json").read_text(encoding="utf-8"))
    times = json.loads((ROOT / "evals" / evals["times"]).read_text(encoding="utf-8"))
    base = (ROOT / evals["base"]).resolve()
    if args.speed:
        result = speed(args.db, args.rows, evals)
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        check(evals, times, base)
        need_engine()
        if not args.db.exists() and (ROOT / ".index" / "korean.sqlite").exists():
            copied(ROOT / ".index" / "korean.sqlite", args.db)
        built = build(args.db, [base, *(make(folder).resolve() for folder in evals["with"])])
        print({key: value for key, value in built.items() if key != "problems"}, built["problems"])
        result = {"index": built, **measure(args.db, evals, times, base)}
        for way in ("sentence", "joined", "split"):
            print(way, {key: value for key, value in result[way].items() if key != "by_tag"})
            for tag, each in result[way]["by_tag"].items():
                print("   ", tag, each)
        for key in ("forced", "nothing", "gaps", "seconds"):
            print(key, json.dumps(result[key], ensure_ascii=False))
        for row in result["questions"]["split"]:
            print("  ", row["rank"], row["q"], {k: row.get(k) for k in ("missed", "wrong", "shown", "at", "first", "forced")}, row["top"] if row["rank"] != 1 else "")
    if args.out:
        kept = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
        args.out.write_text(json.dumps({**kept, args.label: result}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
