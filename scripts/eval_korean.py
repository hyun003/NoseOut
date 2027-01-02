"""한국어 질문 30개로 검색 품질을 잰다 (evals/korean.json). 자료 만들기, 색인, 받아쓰기, 찾기를 한 번에 한다.

제품의 색인기, 받아쓰기, 검색기와 실제 엔진을 그대로 쓴다. 앱처럼 결과를 30개까지 받고, 정답이 1위, 3위, 5위 안에 든 수를 센다.
정답이 없는 질문은 따로 센다.

usage: .venv\\Scripts\\python scripts\\eval_korean.py [--as before|after] [--out results\\korean-30.json]
       [--db .index\\korean.sqlite] [--also 폴더 ...]      (--also: 함께 색인해 섞어 둘 폴더)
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

from noseout import engine, indexer, media, programs, prompts, search_text, speech, transcripts  # noqa: E402
from noseout.searcher import Searcher, terms  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

MAKERS = {"test_data_korean": "make_korean_data.py", "test_data": "make_test_data.py", "test_data_holdout": "make_holdout_data.py"}
LIMIT = 30          # services.SearchService와 같다
TOPS = (1, 3, 5)


def make(folder: str) -> Path:
    path = ROOT / folder
    if not path.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / MAKERS[folder])], check=True)
    return path


def check(evals: dict, base: Path) -> None:
    """정답 파일이 있고, 질문의 말이 그 파일의 이름이나 폴더에 나오지 않는지."""
    for q in evals["queries"]:
        if not (base / q["expect"]).is_file():
            raise SystemExit(f"정답 파일이 없습니다: {q['expect']}")
        shared = [word for word in terms(q["q"]) if word in search_text.normalized(q["expect"]).lower()]
        if shared:
            raise SystemExit(f"질문의 말이 파일 이름에 있습니다: {q['q']} {shared}")


def build(db: Path, folders: list[Path]) -> dict:
    """앱처럼 색인한 뒤 말한 내용을 받아쓴다. 이미 한 것은 다시 하지 않는다."""
    started = time.perf_counter()
    with IndexStore(db) as store:
        with engine.Embedder() as embedder:
            report = indexer.Indexer(store, embedder).sync(folders)
        seconds = time.perf_counter() - started
        bad = {Path(path).name: result for path, result in report.results.items() if not result.startswith(("done", "skipped"))}
        if transcripts.waiting(store, lambda path: True):
            said = transcripts.Transcriber(store, speech.Recognizer, lambda: engine.Embedder(engine.ServerConfig(media_model=None))).run()
            print(f"받아쓰기: {said}")
        counts = store.counts()
    return {"read": len(report.results), "index_seconds": round(seconds, 1), "problems": bad, **counts}


def measure(db: Path, evals: dict, base: Path) -> dict:
    with IndexStore(db) as store, engine.Embedder(engine.ServerConfig(media_model=None)) as embedder:
        searcher = Searcher(store)

        def ask(text: str) -> list:
            return searcher.search(text, embedder.embed_texts([prompts.query(text)])[0], limit=LIMIT)

        def name(path: str) -> str:
            path = Path(path)
            return path.relative_to(base).as_posix() if path.is_relative_to(base) else path.relative_to(ROOT).as_posix() \
                if path.is_relative_to(ROOT) else path.name

        rows = []
        for q in evals["queries"]:
            hits = ask(q["q"])
            names = [name(hit.path) for hit in hits]
            rank = names.index(q["expect"]) + 1 if q["expect"] in names else None
            hit = hits[rank - 1] if rank else None
            rows.append({"q": q["q"], "expect": q["expect"], "tag": q["tag"], "rank": rank, "hits": len(hits),
                         "page_ok": None if hit is None or "page" not in q else hit.loc == q["page"],
                         "score": round(hit.score, 2) if hit else None, "z": round(hit.z, 2) if hit and hit.z is not None else None,
                         "found_by": hit.segment if hit else None,
                         "top": [[n, round(h.score, 2), h.segment] for n, h in zip(names[:5], hits)]})
        nothing = []
        for text in evals["no_answer"]:
            hits = ask(text)
            nothing.append({"q": text, "hits": len(hits), "top": [[name(h.path), round(h.score, 2)] for h in hits[:3]]})
    return {"summary": summary(rows), "by_tag": {tag: summary([r for r in rows if tag in r["tag"]])
                                                 for tag in sorted({tag for r in rows for tag in r["tag"]})},
            "no_answer": {"n": len(nothing), "quiet": sum(not row["hits"] for row in nothing),
                          "hits_per_query": round(sum(row["hits"] for row in nothing) / max(1, len(nothing)), 1),
                          "best_score": [row["top"][0][1] if row["top"] else None for row in nothing]},
            "rows": rows, "no_answer_rows": nothing}


def summary(rows: list[dict]) -> dict:
    out = {"n": len(rows), **{f"top{n}": sum(r["rank"] is not None and r["rank"] <= n for r in rows) for n in TOPS}}
    paged = [r for r in rows if r["page_ok"] is not None]
    if paged:
        out["page_ok"] = f"{sum(r['page_ok'] for r in paged)}/{len(paged)}"
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--as", dest="label", default="after", help="결과 파일에 적을 이름 (before, after)")
    parser.add_argument("--db", type=Path, default=ROOT / ".index" / "korean.sqlite")
    parser.add_argument("--evals", type=Path, default=ROOT / "evals" / "korean.json")
    parser.add_argument("--also", type=Path, nargs="*", default=[])
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    evals = json.loads(args.evals.read_text(encoding="utf-8"))
    missing = [str(path) for path in speech.missing()] + [tool for tool in ("ffmpeg", "ffprobe") if not media.find(tool)]
    if missing:
        raise SystemExit(f"받아쓰기 부품이나 FFmpeg가 없습니다(README): {missing}")
    base = make(evals["base"]).resolve()
    check(evals, base)
    folders = [base, *(make(folder).resolve() for folder in evals["with"]), *args.also]
    built = build(args.db, folders)
    result = measure(args.db, evals, base)
    commit = subprocess.run([programs.find("git"), "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    result = {"commit": commit, "index": built, **result}
    print(f"== {args.label} ({commit}): {result['summary']}   색인 {built['index_seconds']}초, 읽은 파일 {built['read']}개")
    for tag, found in result["by_tag"].items():
        print(f"   {tag:11} {found}")
    for row in result["rows"]:
        if row["rank"] is None or row["rank"] > 1 or row["page_ok"] is False:
            print(f"   {row['rank'] or '없음'}위 page_ok={row['page_ok']}  {row['q']}  → {row['expect']}\n        " +
                  ", ".join(f"{n}({s}, {k})" for n, s, k in row["top"]))
    print(f"   정답 없는 질문: {result['no_answer']}")
    if args.out:
        kept = json.loads(args.out.read_text(encoding="utf-8")) if args.out.exists() else {}
        args.out.write_text(json.dumps({**kept, args.label: result}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
