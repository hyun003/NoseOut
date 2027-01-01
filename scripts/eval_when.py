"""날짜와 종류로 찾기를 질문 50개로 잰다 (evals/when.json). 앱의 검색 서비스 둘(이름, 내용)과 실제 엔진을 그대로 부르고, 검색 창과
같은 순서로 합친 목록을 채점한다. 채점 규칙은 evals/when.json에 있다.

usage: .venv\\Scripts\\python scripts\\eval_when.py [--as before|after] [--out results\\when-50.json]
       [--src 다른 커밋의 src] [--folder .index\\when]      (--src: 고치기 전 코드를 잴 때)
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--as", dest="label", default="after")
    parser.add_argument("--src", type=Path, default=ROOT / "src")
    parser.add_argument("--folder", type=Path, default=ROOT / ".index" / "when")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.src))
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QCoreApplication

    from noseout import app, engine, indexer, names, services
    from noseout.store import IndexStore
    try:
        from noseout import when_what
    except ImportError:
        when_what = None             # 날짜와 종류를 모르던 때의 코드

    QCoreApplication.instance() or QCoreApplication([])
    evals = json.loads((ROOT / "evals" / "when.json").read_text(encoding="utf-8"))
    base = ROOT / evals["base"]
    if not base.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "make_when_data.py")], check=True)
    now = datetime.strptime(evals["now"], "%Y-%m-%d %H:%M")
    args.folder.mkdir(parents=True, exist_ok=True)
    db, names_db = args.folder / "index.sqlite", args.folder / "names.sqlite"
    with IndexStore(db) as store, engine.Embedder(engine_files(engine)) as embedder:
        report = indexer.Indexer(store, embedder).sync([base])
    with names.NameIndex(names_db) as index:
        index.scan([base], [])
        if when_what:
            index.fill_dates()
    name_service = services.NameSearchService(names_db, [str(base)], [])
    service = services.SearchService(db, engine_files(engine, media=False), roots=[str(base)], exclusions=[])
    got: dict[str, list] = {}
    name_service.results.connect(lambda _request, _text, hits: got.__setitem__("names", hits))
    service.results.connect(lambda _request, _text, hits: got.__setitem__("content", hits))
    service.failed.connect(lambda _request, message: sys.exit(message))
    service.start()

    def ask(text: str) -> tuple[list[str], str, int]:
        """(보이는 파일들, 알아들은 것, 그 가운데 "날짜와 상관없이" 묶음 앞까지의 수)."""
        got.update(names=[], content=[])
        reading = when_what.read(text, now) if when_what else None
        extra = (None, reading) if when_what else ()
        name_service.search(1, text, *extra)
        if reading is None or reading.rest:
            service.search(1, text, *extra)
        if reading is not None and hasattr(app, "arranged"):        # 화면에 처음 보이는 그대로 (접힌 줄은 넣지 않는다)
            groups = app.arranged(reading, got["names"], got["content"])
            hits, apart = [hit for group in groups for hit in group.hits], sum(len(group.hits) for group in groups if group.apart)
        else:
            shown, content, _, _ = app.merge(got["names"], got["content"], True)
            hits, apart = shown + content, 0
        paths = [Path(hit.path).relative_to(base.resolve()).as_posix() for hit in hits]
        return paths, reading.label if reading else "", len(paths) - apart

    started = time.perf_counter()
    earlier = {row["q"]: row["rank"] for row in kept(args.out).get("before", {}).get("content", [])}
    rows = []
    for q in evals["range"]:
        shown, label, matching = ask(q["q"])

        def judge(shown: list[str], q=q) -> bool:
            if q["how"] == "list":
                return shown == q["expect"]
            return set(q["expect"]) <= set(shown[:3]) and not set(q["never"]) & set(shown)

        rows.append({"q": q["q"], "right": judge(shown), "right_in_range": judge(shown[:matching]), "read_as": label, "n": len(shown),
                     "n_in_range": matching, "shown": shown[:6]})
    content = []
    for q in evals["content"]:
        shown, label, _ = ask(q["q"])
        rank = shown.index(q["expect"]) + 1 if q["expect"] in shown else None
        before = earlier.get(q["q"]) if args.label != "before" else rank
        right = rank is not None and rank <= 3 and not label and (before is None or rank <= before)
        content.append({"q": q["q"], "right": right, "rank": rank, "read_as": label, "n": len(shown)})
    seconds = time.perf_counter() - started
    service.shutdown()
    name_service.shutdown()
    result = {"range_right": f"{sum(r['right'] for r in rows)}/{len(rows)}",
              "range_right_in_range": f"{sum(r['right_in_range'] for r in rows)}/{len(rows)}",       # "날짜와 상관없이" 묶음을 빼고 본 것
              "content_right": f"{sum(r['right'] for r in content)}/{len(content)}",
              "indexed": len(report.results), "range": rows, "content": content}
    print(f"== {args.label}: 날짜·종류 {result['range_right']} (맞는 묶음까지만 {result['range_right_in_range']}), 내용 {result['content_right']} ({seconds:.0f}초)")
    for row in rows + content:
        if not row["right"]:
            print(f"   틀림: {row['q']}  알아들은 것: {row['read_as'] or '없음'}  {row.get('shown', row.get('rank'))}")
    if args.out:
        args.out.write_text(json.dumps({**kept(args.out), args.label: result}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


def engine_files(engine, media: bool = True):
    """--src가 다른 작업 폴더여도 엔진과 모델은 이 저장소의 것을 쓴다."""
    models = ROOT / "models"
    return engine.ServerConfig(exe=ROOT / "vendor" / "llama" / "llama-server.exe", text_model=models / engine.TEXT_MODEL.name,
                               media_model=models / engine.MEDIA_MODEL.name if media else None)


def kept(path: Path | None) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else {}


if __name__ == "__main__":
    sys.exit(main())
