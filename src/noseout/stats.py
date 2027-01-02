"""색인 현황(설정 > 상태, 검색 창 아래 줄): 이름 목록·AI 색인·코드 색인을 읽기만 해서 센다(2026-10-14).

- 색인 파일을 만들거나 바꾸지 않는다: 파일이 없으면 '아직 없음'(exists False). 읽는 연결은 query_only이고 저널 모드를 건드리지
  않는다(names.NameIndex의 읽는 쪽과 같은 이유).
- 개수는 지금 검색 범위 기준이다: 폴더를 빼거나 제외해도 색인은 보존되지만(검색에서만 숨김) 여기서는 세지 않는다.
- 화면 스레드에서 부르지 않는다(StatsService 스레드). 10만 파일이면 범위 판정에 수백 ms가 걸릴 수 있다.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from . import parts

FAILURE_LIMIT = 200


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path)).rstrip("\\/")


def _under(folder_key: str, path_key: str) -> bool:
    return path_key == folder_key or path_key.startswith(folder_key + os.sep)


def _wal_ready(path: Path) -> bool:
    """쓰는 쪽이 WAL로 바꾼 뒤에만 연다: 그 전(파일을 막 만드는 중)에 읽으면 읽기 잠금이 쓰는 쪽의 커밋을 막는다.
    SQLite 머리의 18번째 바이트가 2면 WAL이다. 파일 머리만 읽고 잠그지 않는다."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(100)
    except OSError:
        return False
    return len(head) == 100 and head.startswith(b"SQLite format 3\x00") and head[18] == 2


def _connect(path: Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, timeout=1)
    db.execute("PRAGMA query_only = ON")
    return db


NO_TEXT = "이 문서에는 글이 없습니다. 문서 안의 그림에 든 글은 읽지 않습니다."


def unread_reason(index: Path | None, path: str) -> str | None:
    """이름으로만 찾은 한글 문서의 내용을 읽지 못했거나 일부만 읽은 까닭. 아직 읽지 않았으면 None."""
    if index is None or not _wal_ready(index):
        return None
    try:
        with closing(_connect(index)) as db:
            row = db.execute("SELECT state, detail, info FROM files WHERE path = ? COLLATE NOCASE", (path,)).fetchone()
    except sqlite3.Error:
        return None
    if row is None or row[0] == "pending":
        return None
    state, detail, info = row
    if state in ("done", "partial"):
        return json.loads(info or "{}").get("note")
    return NO_TEXT if detail == "no text" else detail


def _size(path: Path) -> int:
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += os.stat(f"{path}{suffix}").st_size
        except OSError:
            pass
    return total


def _names(path: Path, scope: tuple[list[str], list[str]] | None = None) -> dict:
    """`scope`: (폴더, 제외). 뺐지만 아직 되돌릴 수 있는 곳의 이름이 목록에 남아 있을 때만 준다: 그 이름은 세지 않는다."""
    if not path.exists():
        return {"exists": False}
    if not _wal_ready(path):
        return {"exists": True, "busy": True}
    with closing(_connect(path)) as db:
        try:
            checked = db.execute("SELECT MAX(checked_at) FROM roots").fetchone()[0]
            where, params = "", []
            if scope is None:
                files, folders = db.execute("SELECT COALESCE(SUM(is_dir = 0), 0), COALESCE(SUM(is_dir = 1), 0) "
                                            "FROM entries").fetchone()
                trouble = db.execute("SELECT COUNT(*) FROM trouble").fetchone()[0]
            else:
                from . import names

                files, folders, trouble = names.count_inside(db, *scope)
                clauses, params = names.inside(*scope)
                where = f" AND {' AND '.join(clauses)}"
            kinds = dict(db.execute(f"SELECT kind, MAX(mtime) FROM entries e WHERE is_dir = 0 AND mtime IS NOT NULL{where} GROUP BY kind", params))
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):      # 등록 스레드가 막 만드는 중
                return {"exists": False}
            raise
    return {"exists": True, "files": files, "folders": folders, "checked_at": checked, "trouble": trouble, "kinds": kinds}


def _speech(db: sqlite3.Connection, roots: list[str], exclusions: list[str], extra: set[str]) -> dict:
    """영상·녹음의 받아쓰기: 끝난 파일, 남은 파일, 받아쓰지 못한 파일."""
    from . import transcripts

    def allowed(path: str) -> bool:
        key = os.path.normcase(path)
        return key in extra or any(_under(r, key) for r in roots) and not any(_under(e, key) for e in exclusions)

    found = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'transcripts'").fetchone()
    return transcripts.counts(SimpleNamespace(db=db, has_transcripts=lambda: found is not None), allowed)


def _left(db: sqlite3.Connection, roots: list[str], exclusions: list[str], extra: list[str]) -> list:
    """다 읽지 못하고 남은 파일. 색인 작업이 끝나며 알리는 것과 같은 함수로 센다."""
    from . import indexer, retries

    return retries.left(SimpleNamespace(db=db), indexer.Chosen(roots, exclusions, extra).allows)


def _ai(path: Path, roots: list[str], exclusions: list[str], extra: list[str], failures: bool) -> dict:
    """`left`: 다 읽지 못하고 남은 파일(retries.Left). 세지 못했으면 None. `kinds`: 내용까지 읽은 종류 → 가장 새 파일의 날짜. `media`: 영상과 녹음의 수."""
    out = {"exists": path.exists(), "done": 0, "partial": 0, "pending": 0, "failed": 0, "skipped": 0, "left": [],
           "last": None, "unchecked_roots": 0, "failures": [], "speech": {"done": 0, "waiting": 0, "failed": 0},
           "kinds": {}, "media": {"video": 0, "audio": 0}}
    if not out["exists"]:
        out["unchecked_roots"] = len(roots)
        return out
    if not _wal_ready(path):
        out.update(busy=True, left=None)
        return out
    extra_keys = {_key(f) for f in extra}
    root_keys = [_key(r) for r in roots]
    excluded_keys = [_key(e) for e in exclusions]
    seen_roots: set[int] = set()
    with closing(_connect(path)) as db:
        try:
            rows = db.execute("SELECT path, state, detail, indexed_at, kind, mtime FROM files").fetchall()
            out["speech"] = _speech(db, root_keys, excluded_keys, extra_keys)
            out["left"] = _left(db, roots, exclusions, extra)
        except sqlite3.OperationalError as error:
            if "no such table" in str(error):
                out["exists"] = False
                out["unchecked_roots"] = len(roots)
                return out
            raise
    for path_text, state, detail, indexed_at, kind, mtime in rows:
        key = os.path.normcase(path_text)      # 색인의 경로는 이미 절대 경로(scope.contains와 같은 판정)
        inside = [i for i, root in enumerate(root_keys) if _under(root, key)]
        seen_roots.update(inside)
        if not (inside and not any(_under(e, key) for e in excluded_keys)) and key not in extra_keys:
            continue
        if state in ("done", "partial", "pending", "failed", "skipped"):
            out[state] += 1
        if state in ("done", "partial"):
            out["kinds"][kind] = max(mtime, out["kinds"].get(kind, 0.0))
        if kind in out["media"]:
            out["media"][kind] += 1
        if indexed_at and (out["last"] is None or indexed_at > out["last"]):
            out["last"] = indexed_at
        if state == "failed" and failures and len(out["failures"]) < FAILURE_LIMIT:
            out["failures"].append((path_text, detail or ""))
    # 고른 폴더 중 색인에 파일이 하나도 없는 곳: 아직 목록을 확인하지 않았다(빈 폴더일 수도 있다). 숫자를 짐작하지 않는다.
    out["unchecked_roots"] = sum(1 for i in range(len(roots)) if i not in seen_roots)
    return out


def unread_media(index: Path) -> list[str]:
    """FFmpeg가 없어 읽지 못한 영상과 녹음의 경로. 다 받은 뒤 이어서 분석할 것을 고를 때 쓴다."""
    from . import indexer

    if not _wal_ready(index):
        return []
    try:
        with closing(_connect(index)) as db:
            return [path for _, path in indexer.unread_without_tool(db)]
    except sqlite3.Error:
        return []


def holds(index: Path, path: str) -> bool:
    """이 파일이 아직 색인에 있는가."""
    if not _wal_ready(index):
        return False
    try:
        with closing(_connect(index)) as db:
            return db.execute("SELECT 1 FROM files WHERE path = ? AND state NOT IN ('failed', 'skipped')", (path,)).fetchone() is not None
    except sqlite3.Error:
        return False


def _missed(index: Path, paths: list[str]) -> dict:
    """FFmpeg가 없어 빠졌던 영상·녹음이 어떻게 됐는가. 그 사이 색인에서 없어진 파일은 세지 않는다."""
    out = {"done": 0, "failed": 0, "left": 0}
    if paths and _wal_ready(index):
        with closing(_connect(index)) as db:
            for path in paths:
                if row := db.execute("SELECT state, detail FROM files WHERE path = ?", (path,)).fetchone():
                    left = row[0] in ("pending", "partial") or (row[1] or "").endswith(parts.NEEDED)
                    out["left" if left else "failed" if row[0] == "failed" else "done"] += 1
    return out


def collect(base: Path, folders: list[str], code_folders: list[str], extra_files: list[str],
            exclusions: list[str], failures: bool = True, missed: list[str] | None = None, named: list[str] | None = None) -> dict:
    """설정 폴더(base)의 index.sqlite·code.sqlite·names.sqlite를 읽기만 해서 센다. 읽지 못한 색인은 그 칸에 'error'.
    `missed`: 부품을 받은 뒤 이어서 분석하는 파일들. 어디까지 됐는지 센다. `named`: 이름 목록에 지금 범위 밖의 것이 남아 있을 때의 이름 범위."""
    started = time.perf_counter()
    base = Path(base)
    out: dict = {}
    for key, work in (("names", lambda: _names(base / "names.sqlite", None if named is None else (list(named), list(exclusions)))),
                      ("ai", lambda: _ai(base / "index.sqlite", list(folders), list(exclusions), list(extra_files),
                                         failures)),
                      ("code", lambda: _ai(base / "code.sqlite", list(code_folders), list(exclusions), [], False)),
                      ("missed", lambda: _missed(base / "index.sqlite", missed or []))):
        try:
            out[key] = work()
        except sqlite3.Error as error:
            out[key] = {"exists": True, "error": str(error)}
    left = [out[key].get("left") for key in ("ai", "code")]
    out["left"] = None if None in left else left[0] + left[1]        # 일반 색인과 코드 색인을 합쳐
    logs = sum(_size(p) for p in base.glob("app.log*")) if base.exists() else 0
    out["storage"] = {"index": _size(base / "index.sqlite"), "code": _size(base / "code.sqlite"),
                      "names": _size(base / "names.sqlite"), "logs": logs}
    out["storage"]["total"] = sum(out["storage"].values())
    out["seconds"] = time.perf_counter() - started
    return out


def size_text(size: int) -> str:
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB" if size else "0 KB"
    if size < 1024 ** 3:
        return f"{size / 1024 ** 2:.1f} MB"
    return f"{size / 1024 ** 3:.2f} GB"


def time_text(stamp: float | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(stamp)) if stamp else "아직 없음"
