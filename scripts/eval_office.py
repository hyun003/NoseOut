"""엑셀과 파워포인트의 내용으로 찾기를 잰다 (evals/office.json). 자료 만들기, 색인, 찾기를 한 번에 한다.

제품의 색인기와 검색기, 실제 엔진을 그대로 쓴다. 자료를 만들 때만 openpyxl과 python-pptx가 있어야 한다(scripts/make_office_data.py).

usage: .venv\\Scripts\\python scripts\\eval_office.py [--as 이름] [--out results\\office.json] [--db .index\\office.sqlite] [--evals 파일] [--also 폴더 ...]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from noseout import engine, indexer, office, programs, prompts, search_text  # noqa: E402
from noseout.searcher import Searcher, terms  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

MAKERS = {"test_data_office": "make_office_data.py", "test_data": "make_test_data.py", "test_data_holdout": "make_holdout_data.py"}
LIMIT = 30          # services.SearchService와 같다
TOPS = (1, 3, 5)


def make(folder: str) -> Path:
    path = ROOT / folder
    if not path.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / MAKERS[folder])], check=True)
    return path.resolve()


def check(evals: dict, base: Path) -> None:
    """정답 파일이 있고, 질문의 말이 그 파일의 이름이나 폴더에 나오지 않는지."""
    for q in evals["queries"]:
        if not (base / q["expect"]).is_file():
            raise SystemExit(f"정답 파일이 없습니다: {q['expect']}")
        if shared := [word for word in terms(q["q"]) if word in search_text.normalized(q["expect"]).lower()]:
            raise SystemExit(f"질문의 말이 파일 이름에 있습니다: {q['q']} {shared}")


def measure(db: Path, evals: dict, base: Path, folders: list[Path]) -> dict:
    started = time.perf_counter()
    with IndexStore(db) as store, engine.Embedder() as embedder:
        report = indexer.Indexer(store, embedder).sync(folders)
        seconds = time.perf_counter() - started
        bad = {Path(path).name: result for path, result in report.results.items() if not result.startswith(("done", "skipped"))}
        if bad:
            raise SystemExit(f"읽지 못한 파일이 있습니다: {bad}")
        searcher, rows = Searcher(store), []

        def ask(text: str) -> list:
            return searcher.search(text, embedder.embed_texts([prompts.query(text)])[0], limit=LIMIT)

        for q in evals["queries"]:
            hits = ask(q["q"])
            paths = [Path(hit.path) for hit in hits]
            rank = paths.index(base / q["expect"]) + 1 if base / q["expect"] in paths else None
            hit = hits[rank - 1] if rank else None
            place = office.place_of(hit.info.get("places"), hit.loc) if hit else None
            rows.append({"q": q["q"], "expect": q["expect"], "tag": q["tag"], "rank": rank, "place": place,
                         "place_ok": place == q["place"] if "place" in q else None,
                         "has_ok": bool(hit and q["has"] in (hit.body or "")) if "has" in q else None,
                         "score": round(hit.score, 2) if hit else None, "z": round(hit.z, 2) if hit and hit.z is not None else None,
                         "top": [[path.name, round(hit.score, 2)] for path, hit in zip(paths[:4], hits)]})
        nothing = [{"q": text, "hits": len(hits := ask(text)), "top": [[Path(h.path).name, round(h.score, 2)] for h in hits[:3]]} for text in evals["no_answer"]]
        counts = store.counts()
    return {"index_seconds": round(seconds, 1), "counts": counts, "summary": summary(rows),
            "by_tag": {tag: summary([r for r in rows if tag in r["tag"]]) for tag in sorted({tag for r in rows for tag in r["tag"]})},
            "rows": rows, "no_answer": nothing}


def summary(rows: list[dict]) -> dict:
    out = {"n": len(rows), **{f"top{n}": sum(r["rank"] is not None and r["rank"] <= n for r in rows) for n in TOPS}}
    for what in ("place_ok", "has_ok"):
        if asked := [r[what] for r in rows if r[what] is not None]:
            out[what] = f"{sum(asked)}/{len(asked)}"
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--as", dest="label", default="after", help="결과 파일에 적을 이름")
    parser.add_argument("--db", type=Path, default=ROOT / ".index" / "office.sqlite")
    parser.add_argument("--evals", type=Path, default=ROOT / "evals" / "office.json")
    parser.add_argument("--also", type=Path, nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    evals = json.loads(args.evals.read_text(encoding="utf-8"))
    base = make(evals["base"])
    check(evals, base)
    result = measure(args.db, evals, base, [base, *map(make, evals["with"]), *(folder.resolve() for folder in args.also)])
    commit = subprocess.run([programs.find("git"), "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    print(f"== {args.label} ({commit}): {result['summary']}   색인 {result['index_seconds']}초")
    for tag, found in result["by_tag"].items():
        print(f"   {tag:8} {found}")
    for row in result["rows"]:
        if row["rank"] != 1 or row["place_ok"] is False or row["has_ok"] is False:
            print(f"   {row['rank'] or '없음'}위 {row['place']} place={row['place_ok']} has={row['has_ok']}  {row['q']}  → {row['expect']}  {row['top']}")
    print(f"   정답 없는 질문: {[(row['q'], row['hits'], row['top'][:1]) for row in result['no_answer']]}")
    if args.out:
        kept = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
        args.out.write_text(json.dumps({**kept, args.label: {"commit": commit, **result}}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
