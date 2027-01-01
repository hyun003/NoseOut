"""같은 경로인지 판단하는 한 곳. 대소문자(와 / · \\)만 다룬다: 파일을 열지 않고, 드라이브 문자와 네트워크 주소를 풀지 않는다.

Windows(NTFS)는 École과 école, ＡＢＣ와 ａｂｃ, Папка와 папка를 같은 이름으로 본다. SQLite의 NOCASE는 영어 글자의 대소문자만 접으므로,
SQL에서 그대로 견주면 이런 경로가 서로 다른 파일이 된다(옛 내용이 계속 검색되고 두 번 들어간다). 그래서

- 파이썬에서는 `key`로 견준다.
- SQL에서는 `same`(그 경로)과 `under`(그 폴더 아래)로 견준다. 대소문자가 있는 영어 밖의 글자가 든 경로만 접은 것을 따로 적어 둔다
  (`<열>_key`). 나머지(한글·한자·영어·숫자)는 전처럼 NOCASE로 찾으므로 적을 것도, 느려질 것도 없다.

접은 것을 적는 열은 이미 있는 색인에도 더한다(`ensure`). 이전 버전의 앱은 이 열을 모른 채 그대로 읽고 쓴다. 그때 들어온 행은 방아쇠가
표시를 지워 알리고, 다음에 이 버전이 열 때 다시 채운다.
"""

from __future__ import annotations

from functools import lru_cache
import os
import re
import sqlite3

UNKNOWN = "?"        # 아직 살피지 않은 행(열을 더하기 전이나 이전 버전이 넣은 것). 적힌 키는 모두 이보다 뒤에 온다: 드라이브 문자나 \\ 로 시작한다
_BEYOND = re.compile("([\U00010000-\U0010ffff]+)")


def key(path: str | os.PathLike) -> str:
    """같은 파일을 가리키는 두 표기는 같은 키가 된다."""
    path = os.fspath(path)
    if path.isascii() or _BEYOND.search(path) is None:
        return os.path.normcase(path)
    # NTFS는 UTF-16의 한 칸씩 접으므로 두 칸짜리 글자(데저렛 문자 등)의 대소문자는 다른 이름이다. normcase는 이것도 접는다
    return "".join(piece if at % 2 else os.path.normcase(piece) for at, piece in enumerate(_BEYOND.split(path)))


@lru_cache(maxsize=1)
def _paired() -> re.Pattern:
    """영어 밖에서 대소문자가 있는 글자."""
    letters = "".join(map(chr, (*range(0x80, 0xD800), *range(0xE000, 0x10000))))
    pairs = [(a, b) for a, b in zip(letters, os.path.normcase(letters), strict=True) if a != b]
    return re.compile(f"[{re.escape(''.join(a + b for a, b in pairs))}]")


def stored(path: str) -> str:
    """`<열>_key`에 적을 값. NOCASE로 바르게 찾을 수 있는 경로면 빈 글."""
    return "" if path.isascii() or _paired().search(path) is None else key(path)


def same(path: str, column: str = "path", keyed: bool = True) -> tuple[str, list[str]]:
    """그 경로의 행을 고르는 (조건, 값들). `keyed`: 접은 것을 적은 열이 있는가(`has_keys`)."""
    folded = keyed and stored(path)
    if folded:
        return f"({column}_key > '{UNKNOWN}' AND {column}_key = ?)", [folded]      # 앞의 조건이 있어야 작은 인덱스를 쓴다
    return f"{column} = ? COLLATE NOCASE", [path]


def under(folder: str, column: str = "path", keyed: bool = True) -> tuple[str, list[str]]:
    """그 폴더 아래(폴더 자체는 빼고)의 행을 고르는 (조건, 값들). '\\' 다음 글자가 ']'라서 "C:\\a\\"는 "C:\\a2\\…"를 잡지 않는다."""
    prefix = folder.rstrip("\\/") + "\\"
    folded = keyed and stored(prefix)
    if folded:
        return (f"({column}_key > '{UNKNOWN}' AND {column}_key >= ? AND {column}_key < ?)", [folded, folded[:-1] + "]"])
    return f"({column} >= ? COLLATE NOCASE AND {column} < ? COLLATE NOCASE)", [prefix, prefix[:-1] + "]"]


def has_keys(db: sqlite3.Connection, table: str, column: str = "path") -> bool:
    return any(row[1] == f"{column}_key" for row in db.execute(f"PRAGMA table_info({table})"))


def ensure(db: sqlite3.Connection, table: str, columns: tuple[str, ...] = ("path",)) -> bool:
    """`table`에 접은 경로를 적는 열을 더하고, 적히지 않은 행이 있으면 모두 다시 적는다. 적었으면 True. 커밋은 부르는 쪽의 몫이다."""
    for column in columns:
        if not has_keys(db, table, column):
            # 기본값이 있어 이미 있는 행은 고쳐 쓰지 않는다
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column}_key TEXT NOT NULL DEFAULT '{UNKNOWN}'")
        db.execute(f"CREATE INDEX IF NOT EXISTS {table}_{column}_key ON {table}({column}_key) WHERE {column}_key > '{UNKNOWN}'")
    mark = f"path_keys.{table}"
    db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_unkeyed AFTER INSERT ON {table} WHEN new.{columns[0]}_key = '{UNKNOWN}'
                   BEGIN DELETE FROM meta WHERE key = '{mark}'; END""")
    if db.execute("SELECT 1 FROM meta WHERE key = ?", (mark,)).fetchone():
        return False
    names, keys = ", ".join(columns), ", ".join(f"{column}_key" for column in columns)
    update = f"UPDATE {table} SET {', '.join(f'{column}_key = ?' for column in columns)} WHERE rowid = ?"
    last = None
    while True:
        rows = db.execute(f"SELECT rowid, {names}, {keys} FROM {table} WHERE rowid > ? ORDER BY rowid LIMIT 20000",
                          (-1 << 63 if last is None else last,)).fetchall()
        if not rows:
            break
        last, wrong = rows[-1][0], []
        for id_, *row in rows:
            now, old = [stored(path) for path in row[:len(columns)]], row[len(columns):]
            # 보통 경로의 '?'는 그대로 둔다: 찾을 때 쓰지 않는 값이라, 목록 전체를 고쳐 쓸 까닭이 없다
            if any(new != (had if had != UNKNOWN else "") for new, had in zip(now, old)):
                wrong.append((*now, id_))
        db.executemany(update, wrong)
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, '1')", (mark,))
    return True


def twice(db: sqlite3.Connection, table: str) -> list[list[int]]:
    """같은 경로인데 표기가 달라 두 번 든 행들의 번호 묶음."""
    return [[int(id_) for id_ in ids.split(",")] for (ids,) in db.execute(
        f"SELECT group_concat(rowid) FROM {table} WHERE path_key > '{UNKNOWN}' GROUP BY path_key HAVING COUNT(*) > 1")]
