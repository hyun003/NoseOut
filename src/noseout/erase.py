"""지운 것이 저장된 파일에도 남지 않게 한다. 무엇을 어디에 저장하고 언제 지우는지는 docs/storage.md의 표.

SQLite는 행을 지워도 그 자리의 바이트를 그대로 둔다. 그래서 두 번에 나눠 지운다.
1. 바로: 지우는 그 트랜잭션에서 글·이름·벡터의 자리를 0으로 덮고(secure_delete), 낱말도 낱말 색인에서 뺀다(FTS5 secure-delete).
   커밋한 뒤 -wal 파일을 비운다. 앱이 그 전에 꺼졌으면 다음에 켤 때 비운다.
2. 마저: 1로는 드물게 조각이 남는다. SQLite가 페이지를 나누고 합칠 때 빈자리에 남긴 행의 복사본, 낱말 색인이 구분하려고 적어 둔 낱말의
   앞부분이다. 낱말 색인을 한 덩이로 다시 쓰고 VACUUM으로 파일 전체를 다시 쓰면 모두 없어진다(wipe). 큰 색인에서는 몇 초에서 1분이 걸리고
   디스크에 많이 쓰므로 한가할 때 한다.
2가 필요한지는 색인 안에 적는다(meta의 wiped). 방아쇠가 지우는 그 트랜잭션에서 표시를 없애므로, 앱이 언제 꺼져도 다음에 이어서 한다.
표시가 없는 색인은 이 버전 전에 만든 것이다: 같은 방법으로 한 번 정리한다. 파일을 다시 읽지 않는다."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path

from . import paths, rules, workdir

log = logging.getLogger("noseout")

WIPED = "wiped"              # 마지막으로 다시 쓴 뒤 지운 것이 없다
WIPED_AT = "wiped_at"        # 마지막으로 다시 쓴 때
SOON = "wipe_now"            # 사용자가 폴더를 빼거나 제외해서 지웠다: 쉬는 간격을 지키지 않고 바로 한다
ROOTS = "roots"              # 고른 폴더가 실제로 가리키는 곳 (네트워크 드라이브는 끊기면 알 수 없다)
TABLES = ("files", "segments", "transcripts", "entries", "roots", "trouble")
WORDS = ("fts", "lines_fts")
SPARE = 300 << 20            # 다시 쓸 때 디스크에 남겨 둘 여유
GAP_PER_BYTE = 3600 / (100 << 20)      # 100MB마다 한 시간. 한 번에 색인 크기의 서너 배를 쓰므로 하루 8~10GB를 넘지 않는다
GAP = (300.0, 24 * 3600.0)
BATCH = 50


# 색인 하나의 흔적


def watch(db: sqlite3.Connection, fresh: bool = False) -> None:
    """지우는 일이 생기면 표시가 없어지게 한다. 이미 있으면 아무것도 쓰지 않는다. 커밋은 부른 쪽이. `fresh`: 방금 만든 빈 색인."""
    have = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    drop = f"BEGIN DELETE FROM meta WHERE key = '{WIPED}'; END"
    for table in TABLES:
        if table in have:
            db.execute(f"CREATE TRIGGER IF NOT EXISTS {table}_left AFTER DELETE ON {table} {drop}")
    if "entries" in have:        # 이름의 대소문자만 바뀌면 같은 행을 고쳐 쓴다
        db.execute("CREATE TRIGGER IF NOT EXISTS entries_renamed AFTER UPDATE OF path ON entries "
                   f"WHEN old.path COLLATE BINARY <> new.path {drop}")
    if fresh:
        db.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", [(WIPED, "1"), (WIPED_AT, str(time.time()))])


def _meta(db: sqlite3.Connection, key: str) -> str | None:
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def mark_soon(db: sqlite3.Connection) -> None:
    """지우는 것과 같은 트랜잭션에서 부른다."""
    db.execute("DELETE FROM meta WHERE key = ?", (WIPED,))
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, '1')", (SOON,))


def _bytes(db: sqlite3.Connection) -> int:
    pages, free, size = (db.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "freelist_count", "page_size"))
    return (pages - free) * size


def due(db: sqlite3.Connection, first: bool = False) -> float | None:
    """몇 초 뒤에 다시 쓸까. 0이면 지금, 지운 것이 없으면 None. `first`: 앱을 막 켰다(쉬는 간격이 한 시간을 넘지 않는다)."""
    if _meta(db, WIPED):
        return None
    last = float(_meta(db, WIPED_AT) or 0)
    if not last or _meta(db, SOON):
        return 0.0
    gap = min(max(_bytes(db) * GAP_PER_BYTE, GAP[0]), 3600.0 if first else GAP[1])
    return min(max(last + gap - time.time(), 0.0), gap)


def empty_log(db: sqlite3.Connection, wait: float = 0.1) -> bool:
    """-wal의 내용을 색인 파일로 옮기고 0바이트로 줄인다. 다른 연결이 읽는 중이라 지금 못 하면 False."""
    if db.in_transaction:
        return False
    before = db.execute("PRAGMA busy_timeout").fetchone()[0]
    try:
        db.execute(f"PRAGMA busy_timeout = {int(wait * 1000)}")
        return db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    except sqlite3.OperationalError:
        return False
    finally:
        db.execute(f"PRAGMA busy_timeout = {before}")


def _room(folder: Path) -> int:
    return shutil.disk_usage(folder).free


def _merge_words(db: sqlite3.Connection, table: str) -> None:
    """낱말 색인을 한 덩이로 다시 쓴다. 이미 한 덩이면 optimize가 아무것도 하지 않으므로 빈 행을 하나 넣어 덩이를 늘린다."""
    extra = (1 << 62) + 1
    db.execute(f"INSERT INTO {table}({table}, rank) VALUES('secure-delete', 1)")
    db.execute(f"INSERT INTO {table}(rowid, body) VALUES(?, 'x')", (extra,))
    db.execute(f"INSERT INTO {table}({table}) VALUES('optimize')")
    db.execute(f"DELETE FROM {table} WHERE rowid = ?", (extra,))


def wipe(db: sqlite3.Connection, path: Path, stop: Callable[[], bool] = lambda: False, wait: float = 10.0) -> str:
    """색인을 다시 써서 지운 것의 조각까지 없앤다. 찾기는 그동안에도 된다. 끝났으면 "", 아니면 까닭: "stopped" | "busy"(다른 연결이 읽는
    중) | "space"(디스크가 모자람). 끝나기 전에 꺼지거나 그만두면 SQLite가 되돌리고, 표시가 없으므로 다음에 다시 한다."""
    size, started = _bytes(db), time.perf_counter()
    try:
        # 낱말부터: 자리가 모자라 VACUUM을 미루더라도 지운 낱말은 여기서 없어진다
        for need, work in ((size + SPARE, lambda: _merge(db)), (2 * size + SPARE, lambda: db.execute("VACUUM"))):
            if stop():
                return "stopped"
            if _room(path.parent) < need:
                return "space"
            work()
            empty_log(db)
        until = time.monotonic() + wait
        while not empty_log(db, 0.5):          # 파일에는 아직 옛 페이지가 있다: 옮겨야 끝난 것이다
            if stop():
                return "stopped"
            if time.monotonic() > until:
                return "busy"
    except sqlite3.OperationalError as error:
        if db.in_transaction:
            db.rollback()
        code = error.sqlite_errorcode & 0xFF
        if code == sqlite3.SQLITE_INTERRUPT:
            return "stopped"
        if code == sqlite3.SQLITE_FULL:
            return "space"
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return "busy"
        raise
    db.execute("DELETE FROM meta WHERE key = ?", (SOON,))
    db.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", [(WIPED, "1"), (WIPED_AT, str(time.time()))])
    db.commit()
    empty_log(db)
    log.info("rewrote %s in %.1f s (%d MB)", path.name, time.perf_counter() - started, size >> 20)
    return ""


def _merge(db: sqlite3.Connection) -> None:
    for table in WORDS:
        if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
            _merge_words(db, table)
    db.commit()


# 고르지 않은 파일


def kept(store, folders: list[str], exclusions: list[str], files: list[str]) -> Callable[[str], bool]:
    """색인에 남길 파일인가. 찾기가 보여 주는 것(scope.allows와 하나씩 고른 파일)은 늘 남긴다. 나머지는 지운다.

    색인에는 고른 폴더가 실제로 가리키는 경로가 들어 있다. 네트워크 드라이브가 끊기면 그곳을 알 수 없으므로 이어져 있을 때 적어 둔다.
    적어 둔 것도 없으면 어느 파일이 그 폴더의 것인지 알 수 없다: 그때는 제외한 폴더의 파일만 지우고 나머지는 다음으로 미룬다."""
    from .indexer import Chosen

    known, seen, places, unsure = json.loads(store.meta(ROOTS) or "{}"), {}, [], False
    for folder in folders:
        key = os.path.normcase(os.path.abspath(folder))
        place = str(Path(folder).resolve())
        if os.path.normcase(place) != key:
            seen[key] = place
        elif not os.path.exists(os.path.splitdrive(key)[0] + "\\"):
            if key in known:
                seen[key] = place = known[key]
            elif not store.files_under(folder):
                unsure = True
        places += [folder, place]
    if seen != known:
        store.set_meta(ROOTS, json.dumps(seen, ensure_ascii=False))
    chosen, left_out = Chosen(places, exclusions, files), Chosen(exclusions)
    if not unsure:
        return chosen.allows
    log.info("a chosen folder cannot be reached; only files in excluded folders are erased for now")
    return lambda path: chosen.allows(path) or not left_out.allows(path)


def drop(store, allows: Callable[[str], bool], stop: Callable[[], bool] = lambda: False) -> tuple[int, bool]:
    """남길 것이 아닌 파일을 색인에서 지운다. 조금씩 커밋하므로 도중에 꺼져도 다음에 나머지를 지운다. (지운 수, 다 했는가)"""
    gone = [file for file, path in store.db.execute("SELECT id, path FROM files").fetchall() if not allows(path)]
    store.bulk = len(gone) > BATCH          # 많으면 낱말은 바로 이어지는 wipe가 한꺼번에 지운다
    try:
        for at in range(0, len(gone), BATCH):
            if stop():
                return at, False
            for file in gone[at:at + BATCH]:
                store.remove_file(file)
            mark_soon(store.db)
            store.commit()
    finally:
        store.bulk = False
    return len(gone), True


# 모두 지우기

MARK = "erase-all.json"      # 있으면 모두 지우는 중이다. 가장 먼저 쓰고 가장 나중에 지운다
DATABASES = ("index.sqlite", "code.sqlite", "names.sqlite")
_BASES = "|".join(re.escape(name) for name in DATABASES)
_STORED = re.compile(rf"(?:{_BASES})(?:-wal|-shm|-journal)?|(?:index|code)\.sqlite\.reading|app\.log(?:\.\d+)?|startup-error\.log"
                     r"|settings\.json\.bad(?:-\d+)?|settings\.json\.[a-z0-9_]{8}\.tmp|etilqs_[A-Za-z0-9]{15}")
_LITTER = re.compile(r"settings\.json\.[a-z0-9_]{8}\.tmp|erase-all\.json\.[a-z0-9_]{8}\.tmp|etilqs_[A-Za-z0-9]{15}")
SCOPE = ("folders", "exclusions", "code_folders", "name_folders", "extra_files")       # 설정 가운데 사용자의 폴더와 파일이 적힌 것


def _plain_files(folder: Path, shape: re.Pattern) -> list[Path]:
    """앱이 만드는 이름의 보통 파일만. 링크는 따라가지도 지우지도 않는다."""
    try:
        with os.scandir(folder) as entries:
            return [Path(entry.path) for entry in entries if shape.fullmatch(entry.name) and entry.is_file(follow_symlinks=False)
                    and not rules.is_link(entry.stat(follow_symlinks=False))]
    except OSError:
        return []


def _delete(files: list[Path], tries: int, wait: float) -> list[Path]:
    """지우지 못하고 남은 것. 백신처럼 잠깐 잡고 있는 프로그램을 기다린다."""
    for attempt in range(tries):
        left = []
        for file in files:
            try:
                file.unlink(missing_ok=True)
            except OSError:
                left.append(file)
        files = left
        if not files or attempt == tries - 1:
            break
        time.sleep(wait)
    return files


def begin(base: Path, old: bool) -> None:
    """모두 지우기를 시작했다고 적는다. 여기까지 되면 앱이 꺼져도 다음에 켤 때 끝까지 지운다. 적지 못하면 OSError."""
    from . import prefs

    prefs.atomic_write(base / "erase-all.json", json.dumps({"old": old}))


def asked(base: Path) -> dict | None:
    """모두 지우는 중이면 그 내용."""
    try:
        return {"old": json.loads((base / MARK).read_text(encoding="utf-8")).get("old") is True}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):       # 읽지 못해도 지우라는 표시다. 옛 폴더는 그대로 둔다
        return {"old": False}


def cancel(base: Path) -> bool:
    """시작했다고 적은 것을 되돌린다. 표시를 지우지 못하면 False: 그러면 다음에 켤 때 지우게 되므로 그만둔 것이 아니다."""
    return not _delete([base / MARK], 5, 0.1)


def close_logs() -> None:
    """app.log를 놓는다. 다음에 적을 때 새로 연다."""
    for handler in log.handlers:
        if isinstance(handler, logging.FileHandler):
            handler.acquire()
            try:
                handler.close()
            finally:
                handler.release()


def erase_all(base: Path, tries: int = 50, wait: float = 0.2) -> list[str]:
    """저장된 내용을 지운다. 이미 지운 것이 있어도 되므로 몇 번이든 다시 부를 수 있다. 지우지 못하고 남은 파일의 이름을 준다.
    설정은 여기서 건드리지 않는다. 표시(MARK)는 부른 쪽이 마지막에 finish로 지운다."""
    workdir.sweep(base)
    close_logs()
    return sorted(file.name for file in _delete(_plain_files(base, _STORED), tries, wait))


def clear_scope(base: Path) -> None:
    """설정 파일에서 사용자의 폴더와 파일만 뺀다. 내용이 깨져 있으면 무엇이 적혔는지 알 수 없으므로 지운다. 열 수 없으면 OSError."""
    from . import prefs

    path = base / "settings.json"
    try:
        data = json.loads(prefs.read_settings(path).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return
    except ValueError:
        path.unlink()
        return
    if any(data.get(key) for key in SCOPE):
        prefs.atomic_write(path, json.dumps({**data, **{key: [] for key in SCOPE}}, ensure_ascii=False, indent=2))


def finish(base: Path) -> bool:
    """표시를 지운다: 모두 지우기가 끝났다."""
    return not _delete([base / MARK], 50, 0.2)


def resume(base: Path) -> tuple[list[str], str] | None:
    """앱을 켤 때, 색인과 설정을 열기 전에 부른다. 지난번에 모두 지우다가 꺼졌으면 마저 지운다.
    할 일이 없었으면 None, 아니면 (지우지 못한 파일, 옛 폴더에 대한 안내). 지우지 못한 것이 있으면 앱을 띄우지 않는다."""
    mark = asked(base)
    if mark is None:
        _delete(_plain_files(base, _LITTER), 1, 0)
        return None
    try:
        clear_scope(base)
    except OSError:
        return ["settings.json"], ""
    left = erase_all(base)
    if left:
        return left, ""
    note = erase_old(base) if mark["old"] else ""
    return ([], note) if finish(base) else ([MARK], note)


# 예전 이름(DigUpWin)의 폴더


def old_folder(base: Path) -> Path | None:
    """이 폴더로 옮겨 온 옛 폴더가 아직 있으면 그 경로. 옮긴 기록이 바로 옆의 그 폴더를 가리킬 때만이다."""
    old = base.with_name(paths.LEGACY_DIR)
    try:
        source = json.loads((base / paths.MARKER).read_text(encoding="utf-8"))["from"]
        same = os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(old))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return old if same and os.path.isdir(old) else None


OLD_NAME = "예전 이름(DigUpWin)으로 쓰던 색인"
_OLD = re.compile(_STORED.pattern + r"|settings\.json|app\.lock")


def erase_old(base: Path) -> str:
    """옛 폴더에서 앱이 만든 이름의 파일만 지우고, 비었으면 폴더도 없앤다. 쓸 말이 있으면(지우지 않은 까닭, 남은 것) 돌려준다."""
    from PySide6.QtCore import QLockFile

    old = old_folder(base)
    if old is None:
        return ""
    try:
        linked = rules.is_link(os.lstat(old))
    except OSError:
        linked = True
    if linked:
        return f"{OLD_NAME}은 폴더가 다른 곳에 연결되어 있어 지우지 않았습니다."
    lock = QLockFile(str(old / paths.LOCK))       # 지우는 사이 옛 앱이 켜지지 않게 잠근다
    if not lock.tryLock(200):
        return f"{OLD_NAME}은 옛 앱이 쓰는 중이라 지우지 않았습니다. 그 앱을 끄고 다시 해 보세요."
    try:
        workdir.sweep(old)
        left = _delete([file for file in _plain_files(old, _OLD) if file.name != paths.LOCK], 25, 0.2)
    finally:
        lock.unlock()                             # app.lock도 함께 지워진다
    if left:
        return f"{OLD_NAME} 가운데 {len(left)}개 파일은 다른 프로그램이 쓰고 있어 지우지 못했습니다."
    try:
        old.rmdir()
    except OSError:
        return ""                                 # 앱이 만들지 않은 것이 들어 있다: 그대로 둔다
    _delete([base / paths.MARKER], 5, 0.1)        # 이제 옛 폴더가 없다
    return ""


def temp_files_here(base: Path) -> None:
    """SQLite가 색인을 다시 쓸 때 만드는 임시 파일을 설정 폴더에 두게 한다(기본은 %TEMP%). 그래야 전원이 나가 남더라도 앱이 알아보고 지운다.
    프로세스 전체의 설정이라 다른 연결을 열기 전에 한 번만 부른다."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA temp_store_directory = '{}'".format(str(base).replace("'", "''")))
    finally:
        db.close()
