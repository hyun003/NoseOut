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
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from . import paths, places, rules, workdir

log = logging.getLogger("noseout")

WIPED = "wiped"              # "1": 마지막으로 다시 쓴 뒤 지운 것이 없다. 다시 쓰다 만 것이면 어디까지 했는가: "words" | "pages"
WIPED_AT = "wiped_at"        # 마지막으로 다시 쓴 때
SOON = "wipe_now"            # 사용자가 폴더를 빼거나 제외해서 지웠다: 쉬는 간격을 지키지 않고 바로 한다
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
    if "files" in have:
        db.execute("CREATE TRIGGER IF NOT EXISTS files_renamed AFTER UPDATE OF path ON files "
                   f"WHEN old.path COLLATE BINARY <> new.path {drop}")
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
    if _meta(db, WIPED) == "1":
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
    중) | "space"(디스크가 모자람). 끝나기 전에 꺼지거나 그만두면 SQLite가 되돌리고, 끝낸 데까지만 적혀 있으므로 다음에 이어서 한다."""
    size, started = _bytes(db), time.perf_counter()

    def rewrite() -> None:
        db.execute("VACUUM")
        _got_to(db, "pages")

    try:
        # 낱말부터: 자리가 모자라 VACUUM을 미루더라도 지운 낱말은 여기서 없어진다. 그 뒤로 지운 것이 없으면 다음에 또 하지 않는다
        at = _meta(db, WIPED)
        for need, work, done in ((size + SPARE, lambda: _merge(db), ("words", "pages")), (2 * size + SPARE, rewrite, ("pages",))):
            if at in done:
                continue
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
    _got_to(db, "words")


def _got_to(db: sqlite3.Connection, step: str) -> None:
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (WIPED, step))
    db.commit()


# 고르지 않은 파일


def drop(store, verdict: Callable[[str], str], stop: Callable[[], bool] = lambda: False) -> tuple[int, int, bool]:
    """사용자가 뺀 것이 확실한 파일을 색인에서 지운다(`verdict`: places.Range.verdict). 조금씩 커밋하므로 도중에 꺼져도 다음에 나머지를
    지운다. (지운 수, 지금은 알 수 없어 남긴 수, 다 했는가)"""
    found = [(file, verdict(path)) for file, path in store.db.execute("SELECT id, path FROM files").fetchall()]
    gone, later = [file for file, say in found if say == places.ERASE], sum(say == places.LATER for _, say in found)
    store.bulk = len(gone) > BATCH          # 많으면 낱말은 바로 이어지는 wipe가 한꺼번에 지운다
    try:
        for at in range(0, len(gone), BATCH):
            if stop():
                return at, later, False
            for file in gone[at:at + BATCH]:
                store.remove_file(file)
            mark_soon(store.db)
            store.commit()
    except BaseException:
        store.db.rollback()
        raise
    finally:
        store.bulk = False
    return len(gone), later, True


# 모두 지우기

MARK = "erase-all.json"      # 있으면 모두 지우는 중이다. 가장 먼저 쓰고 가장 나중에 지운다
# 표시의 내용: old(옛 폴더도 지우는가), only(있으면 색인과 이름 목록은 다 지웠고 이것들과 옛 폴더만 남았다. 앱을 다시 쓸 수 있고, 다음에 켤
# 때 남은 것만 지운다: 그 사이 새로 저장한 것은 건드리지 않는다)
DATABASES = ("index.sqlite", "code.sqlite", "names.sqlite")
_BASES = "|".join(re.escape(name) for name in DATABASES)
_STORED = re.compile(rf"(?:{_BASES})(?:-wal|-shm|-journal)?|(?:index|code)\.sqlite\.reading(?:\.new)?|app\.log(?:\.\d+)?|startup-error\.log"
                     r"|settings\.json\.bad(?:-\d+)?|settings\.json\.[a-z0-9_]{8}\.tmp|etilqs_[A-Za-z0-9]{15}")
_LITTER = re.compile(r"(?:settings|erase-all|device)\.json\.[a-z0-9_]{8}\.tmp|etilqs_[A-Za-z0-9]{15}")
SCOPE = ("folders", "exclusions", "code_folders", "name_folders", "extra_files")       # 설정 가운데 사용자의 폴더와 파일이 적힌 것
FRESH = {**{key: [] for key in SCOPE}, "searches": 0}       # 모두 지운 뒤의 값. 몇 번 찾아 보았는지도 처음으로 돌아가 예시가 다시 나온다
BUSY, DENIED, UNREAD, LINK = "busy", "denied", "unread", "link"


class Left(NamedTuple):
    """지우지 못하고 남은 것."""
    name: str
    why: str         # BUSY(다른 프로그램이 쓰는 중) | DENIED(권한이 없음) | UNREAD(폴더를 읽지 못해 무엇이 있는지 모름) | LINK(다른 곳을 가리킴)


class Outcome(NamedTuple):
    """모두 지우기를 한 번 해 본 결과."""
    left: list[Left]             # 비어 있지 않으면 색인을 새로 만들면 안 된다: 곧 다시 지운다
    notes: list[str] = []        # noqa: RUF012  (바꾸지 않는다) 알려야 하는 것

    @property
    def whole(self) -> bool:
        """모두 지웠는가."""
        return not self.left and not self.notes


def _why(error: OSError, file: Path | None = None) -> str:
    """바꿔 넣기는 다른 프로그램이 열어 둔 파일에서도 권한이 없다고 한다(5). 이름을 그대로 바꿔 보면 가려진다(32, 바뀌는 것은 없다)."""
    if not isinstance(error, PermissionError) or getattr(error, "winerror", None) not in (None, 5):
        return BUSY
    try:
        if file is not None:
            os.rename(file, file)
    except OSError as again:
        if getattr(again, "winerror", None) in (32, 33):
            return BUSY
    return DENIED


def said(left: list[Left]) -> str:
    """남은 것과 까닭, 사용자가 할 일."""
    out = []
    for why, what, do in ((BUSY, "다른 프로그램이 쓰고 있습니다", "그 프로그램을 끄면 지울 수 있습니다."),
                          (DENIED, "지울 권한이 없습니다", "파일 탐색기에서 그 파일의 [속성 > 보안]을 확인하거나 직접 지워 주세요."),
                          (UNREAD, "폴더를 읽지 못해 무엇이 남았는지 알 수 없습니다", "드라이브 연결과 폴더의 권한을 확인해 주세요.")):
        names = [one.name for one in left if one.why == why]
        if names:
            out.append(f"{what}: {', '.join(names[:5])}{f' 외 {len(names) - 5}개' if len(names) > 5 else ''}. {do}")
    return " ".join(out)


def _listing(folder: Path, shape: re.Pattern) -> tuple[list[Path], list[Left]]:
    """(앱이 만드는 이름의 보통 파일, 지우지 않을 것과 까닭). 링크는 따라가지도 지우지도 않는다. 폴더를 읽지 못한 것은 빈 것이 아니다."""
    files, left = [], []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not shape.fullmatch(entry.name):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                except OSError:
                    left.append(Left(entry.name, UNREAD))
                    continue
                if entry.is_symlink() or rules.is_link(info):
                    left.append(Left(entry.name, LINK))
                elif entry.is_file(follow_symlinks=False):
                    files.append(Path(entry.path))
    except FileNotFoundError:
        pass
    except OSError:
        left.append(Left(folder.name, UNREAD))
    return files, left


def _plain_files(folder: Path, shape: re.Pattern) -> list[Path]:
    return _listing(folder, shape)[0]


def _delete(files: list[Path], tries: int, wait: float) -> list[Left]:
    """지우지 못하고 남은 것. 백신처럼 잠깐 잡고 있는 프로그램을 기다린다. 권한이 없는 것은 기다려도 같으므로 오래 기다리지 않는다."""
    left: dict[Path, str] = {}
    for attempt in range(tries):
        for file in files if attempt == 0 else list(left):
            try:
                workdir.remove(file)
                left.pop(file, None)
            except OSError as error:
                left[file] = _why(error, file)
        if not left or attempt == tries - 1 or attempt >= 2 and BUSY not in left.values():
            break
        time.sleep(wait)
    for file in [file for file, why in left.items() if why == DENIED]:
        try:                       # 지울 권한은 없어도 쓸 권한은 있을 수 있다: 내용이라도 없앤다
            with open(file, "r+b") as content:
                content.truncate(0)
            del left[file]
        except OSError:
            pass
    return [Left(file.name, why) for file, why in left.items()]


def _clear(folder: Path, shape: re.Pattern, tries: int, wait: float) -> list[Left]:
    """폴더에서 앱이 만든 파일과 임시 폴더를 지운다. 지운 뒤 다시 보아 남은 것이 없는지 확인한다."""
    left = [Left(name or folder.name, UNREAD if not name else _why(error)) for name, error in workdir.clear(folder)]
    left += _delete(_listing(folder, shape)[0], tries, wait)
    files, others = _listing(folder, shape)
    known = {one.name for one in left}
    left += [Left(file.name, BUSY) for file in files if file.name not in known and _size(file)]
    return sorted({*left, *others})


def _size(file: Path) -> int:
    try:
        return os.lstat(file).st_size
    except OSError:
        return 0


def begin(base: Path, old: bool) -> None:
    """모두 지우기를 시작했다고 적는다. 여기까지 되면 앱이 꺼져도 다음에 켤 때 끝까지 지운다. 적지 못하면 OSError."""
    from . import prefs

    prefs.atomic_write(base / "erase-all.json", json.dumps({"old": old}))


def asked(base: Path) -> dict | None:
    """모두 지우는 중이면 그 내용."""
    try:
        data = json.loads((base / MARK).read_text(encoding="utf-8"))
        only = data.get("only")
        return {"old": data.get("old") is True, "only": [str(name) for name in only] if isinstance(only, list) else None}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, AttributeError):       # 읽지 못해도 지우라는 표시다. 옛 폴더는 그대로 둔다
        return {"old": False, "only": None}


def cancel(base: Path) -> bool:
    """시작했다고 적은 것을 되돌린다. 표시를 지우지 못하면 False: 그러면 다음에 켤 때 지우게 되므로 그만둔 것이 아니다."""
    return _unmark(base / MARK, 5, 0.1)


def _unmark(mark: Path, tries: int, wait: float) -> bool:
    for attempt in range(tries):
        try:
            workdir.remove(mark)
            return True
        except OSError:
            if attempt < tries - 1:
                time.sleep(wait)
    return False


def close_logs() -> None:
    """app.log를 놓는다. 다음에 적을 때 새로 연다."""
    for handler in log.handlers:
        if isinstance(handler, logging.FileHandler):
            handler.acquire()
            try:
                handler.close()
            finally:
                handler.release()


def erase_all(base: Path, tries: int = 50, wait: float = 0.2) -> list[Left]:
    """저장된 내용을 지운다. 이미 지운 것이 있어도 되므로 몇 번이든 다시 부를 수 있다. 지우지 못하고 남은 것을 준다.
    설정은 여기서 건드리지 않는다. 표시(MARK)는 carry_out이 마지막에 지운다."""
    close_logs()
    left = _clear(base, _STORED, tries, wait)
    for copy in _half_moved(base):
        left += [one for one in _clear(copy, _OLD, tries, wait) if one.why != LINK]
        _unmark(copy / paths.MARKER, 1, 0)
        try:
            copy.rmdir()
        except OSError:
            pass                     # 앱이 만들지 않은 것이 들어 있다
    return left


def _half_moved(base: Path) -> list[Path]:
    """옛 폴더에서 옮겨 오다가 꺼져 남은 복사본(paths.migrate)."""
    shape = re.compile(re.escape(base.name) + r"\.migrating-\d+-[0-9a-f]{8}")
    try:
        with os.scandir(base.parent) as entries:
            return [Path(entry.path) for entry in entries if shape.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)
                    and not rules.is_link(entry.stat(follow_symlinks=False))]
    except OSError:
        return []                    # 위 폴더는 앱의 것이 아니다


SETTINGS = threading.RLock()      # settings.json을 읽고 고쳐 쓰는 동안. 새 버전 알림(App._save_updates)과 서로 덮어쓰지 않게 한다


def clear_scope(base: Path) -> None:
    """설정 파일에서 사용자의 폴더와 파일만 뺀다. 내용이 깨져 있으면 무엇이 적혔는지 알 수 없으므로 지운다. 열 수 없으면 OSError."""
    with SETTINGS:
        _clear_scope(base)


def _clear_scope(base: Path) -> None:
    from . import prefs

    path = base / "settings.json"
    try:
        data = json.loads(prefs.read_settings(path).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return
    except ValueError:
        workdir.remove(path)
        return
    if any(data.get(key) for key in SCOPE):
        workdir.writable(path)
        prefs.atomic_write(path, json.dumps({**data, **FRESH}, ensure_ascii=False, indent=2))


def finish(base: Path) -> bool:
    """표시를 지운다: 모두 지우기가 끝났다. 지울 수 없으면 할 일이 없다고 고쳐 적는다."""
    return _unmark(base / MARK, 50, 0.2) or _remains(base, False, [])


def _remains(base: Path, old: bool, only: list[str]) -> bool:
    """색인과 이름 목록은 다 지웠고 이것만 남았다고 적는다."""
    from . import prefs

    text = json.dumps({"old": old, "only": only})
    workdir.writable(base / MARK)
    try:
        prefs.atomic_write(base / MARK, text)
    except OSError:
        try:
            (base / MARK).write_text(text, encoding="utf-8")
        except OSError:
            return False
    return True


def carry_out(base: Path, tries: int = 50, wait: float = 0.2) -> Outcome:
    """시작했다고 적은 모두 지우기를 한다. 몇 번이든 다시 부를 수 있다. 다 지운 것을 확인한 뒤에만 표시를 지운다. 남은 것이 있으면 표시도
    남으므로 앱이 꺼져도 다음에 켤 때 이어서 한다."""
    mark = asked(base)
    if mark is None:
        return Outcome([])
    if mark["only"] is not None:
        return _carry_on(base, mark, tries, wait)
    kept = []
    try:
        clear_scope(base)            # 시작할 때 저장하지 못했으면 여기서 비운다
    except OSError as error:         # 고른 폴더가 남았다: 앱을 쓰게 하면 다시 색인한다. 색인은 그래도 지운다
        kept = [Left("settings.json", _why(error, base / "settings.json"))]
    left = erase_all(base, tries, wait)
    if stored := kept + [one for one in left if one.why != LINK and (one.why == UNREAD or one.name.startswith(DATABASES))]:
        return Outcome(stored + [one for one in left if one.why != LINK and one not in stored])
    return _close(base, mark["old"], left)


def _carry_on(base: Path, mark: dict, tries: int, wait: float) -> Outcome:
    """지난번에 남은 것만 지운다."""
    left = [Left(name, _why(error)) for name, error in workdir.clear(base) if name in mark["only"]]
    left += _delete([file for file in _listing(base, _STORED)[0] if file.name in mark["only"] and not file.name.startswith(DATABASES)],
                    tries, wait)
    return _close(base, mark["old"], left)


def _close(base: Path, old: bool, left: list[Left]) -> Outcome:
    """색인과 이름 목록은 다 지웠다. 옛 폴더까지 지우고, 남은 것이 없을 때만 표시를 지운다."""
    links, left = [one.name for one in left if one.why == LINK], [one for one in left if one.why != LINK]
    notes = [f"{said(left)} 다음에 NoseOut을 켤 때 다시 지웁니다."] if left else []
    if links:
        notes.append(f"다른 곳을 가리키는 링크는 지우지 않았습니다: {', '.join(links)}.")
    if old:
        note, old_done = erase_old(base)
        notes += [note] if note else []
    else:
        old_done = True
    done = not left and old_done
    if not (finish(base) if done else _remains(base, not old_done, [one.name for one in left])):
        return Outcome([Left(MARK, DENIED)])
    return Outcome([], notes)


def resume(base: Path) -> Outcome | None:
    """앱을 켤 때, 색인과 설정을 열기 전에 부른다. 지난번에 모두 지우다가 꺼졌으면 마저 지운다. 할 일이 없었으면 None.
    남은 것이 있어도 앱은 켠다: 저장을 시작하지 않은 채로 계속 다시 지운다(App.erasing)."""
    mark = asked(base)
    _delete(_plain_files(base, _LITTER), 1, 0)
    if mark is None:
        return None
    outcome = carry_out(base, tries=10)
    if mark["only"] is not None and not outcome.whole and asked(base) is not None:
        log.info("something is still left from erasing everything")
        return None                  # 지울 때 이미 알렸다. 켤 때마다 되풀이하지 않는다
    return outcome if mark["only"] != [] or mark["old"] else None


# 예전 이름(DigUpWin)의 폴더


def old_folder(base: Path) -> Path | None:
    """이 폴더로 옮겨 온 옛 폴더에 지울 것이 아직 있으면 그 경로. 옮긴 기록이 바로 옆의 그 폴더를 가리킬 때만이다."""
    old = base.with_name(paths.LEGACY_DIR)
    try:
        source = json.loads((base / paths.MARKER).read_text(encoding="utf-8"))["from"]
        same = os.path.normcase(os.path.abspath(source)) == os.path.normcase(os.path.abspath(old))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not same or not os.path.isdir(old):
        return None
    files, others = _listing(old, _OLD)
    try:
        folders = any(workdir.NAME.fullmatch(name) for name in os.listdir(old))
    except OSError:
        folders = True                   # 읽지 못하면 비었다고 하지 않는다
    return old if folders or others or any(file.name != paths.LOCK and _size(file) for file in files) else None


OLD_NAME = "예전 이름(DigUpWin)으로 저장한 내용"
_OLD_STORED = re.compile(_STORED.pattern + r"|settings\.json")
_OLD = re.compile(_OLD_STORED.pattern + r"|app\.lock")


def erase_old(base: Path) -> tuple[str, bool]:
    """옛 폴더에서 앱이 만든 이름의 파일만 지우고, 비었으면 폴더도 없앤다. (알릴 말, 끝났는가). 끝나지 않았으면 다음에 켤 때 다시 한다."""
    from PySide6.QtCore import QLockFile

    old = old_folder(base)
    if old is None:
        return "", True
    later = " 다음에 NoseOut을 켤 때 다시 지웁니다."
    try:
        linked = rules.is_link(os.lstat(old))
    except OSError:
        return f"{OLD_NAME}은 폴더를 읽지 못해 지우지 못했습니다.{later}", False
    if linked:
        return f"{OLD_NAME}은 폴더가 다른 곳에 연결되어 있어 지우지 않았습니다. 필요 없으면 직접 지워 주세요.", True
    lock = QLockFile(str(old / paths.LOCK))       # 지우는 사이 옛 앱이 켜지지 않게 잠근다
    if not lock.tryLock(200):
        why = "폴더에 쓸 권한이 없어" if lock.error() == QLockFile.LockError.PermissionError and not paths.in_use(old) else "옛 앱이 쓰는 중이라"
        return f"{OLD_NAME}은 {why} 지우지 못했습니다.{later}", False
    try:
        left = [one for one in _clear(old, _OLD_STORED, 25, 0.2)]
    finally:
        lock.unlock()                             # app.lock도 함께 지워진다
    links, left = [one for one in left if one.why == LINK], [one for one in left if one.why != LINK]
    if left:
        return f"{OLD_NAME} 가운데 지우지 못한 것이 있습니다. {said(left)}{later}", False
    if links:
        return f"{OLD_NAME} 가운데 다른 곳을 가리키는 링크는 지우지 않았습니다: {', '.join(one.name for one in links)}.", True
    try:
        old.rmdir()
    except OSError:
        return "", True                           # 앱이 만들지 않은 것이 들어 있다: 그대로 둔다
    _unmark(base / paths.MARKER, 5, 0.1)          # 이제 옛 폴더가 없다
    return "", True


def temp_files_here(base: Path) -> None:
    """SQLite가 색인을 다시 쓸 때 만드는 임시 파일을 설정 폴더에 두게 한다(기본은 %TEMP%). 그래야 전원이 나가 남더라도 앱이 알아보고 지운다.
    프로세스 전체의 설정이라 다른 연결을 열기 전에 한 번만 부른다."""
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA temp_store_directory = '{}'".format(str(base).replace("'", "''")))
    finally:
        db.close()
