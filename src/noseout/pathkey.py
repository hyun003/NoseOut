"""같은 경로인지 글만 보고 판단하는 한 곳. 대소문자, / 와 \\, 앞에 붙은 \\\\?\\ 만 다룬다: 파일을 열지 않고, 드라이브 문자와 네트워크 주소를
풀지 않는다. 대소문자를 구별하게 해 둔 폴더에서는 키가 같아도 다른 파일일 수 있다. 그것은 디스크를 봐야 알 수 있다(spelling.py).

Windows(NTFS)는 École과 école, ＡＢＣ와 ａｂｃ, Папка와 папка를 같은 이름으로 본다. SQLite의 NOCASE는 영어 글자의 대소문자만 접으므로,
SQL에서 그대로 견주면 이런 경로가 서로 다른 파일이 된다(옛 내용이 계속 검색되고 두 번 들어간다). 그래서

- 파이썬에서는 `key`로 견준다. 색인에 적을 경로는 먼저 `plain`으로 정리한다.
- SQL에서는 `same`(그 경로)과 `under`(그 폴더 아래)로 견준다. 대소문자가 있는 영어 밖의 글자가 든 경로만 접은 것을 따로 적어 둔다
  (`<열>_key`). 나머지(한글·한자·영어·숫자)는 전처럼 NOCASE로 찾으므로 적을 것도, 느려질 것도 없다.

접은 것을 적는 열은 이미 있는 색인에도 더한다(`ensure`). 이전 버전의 앱은 이 열을 모른 채 그대로 읽고 쓴다. 그때 들어온 행은 방아쇠가
표시(meta)를 지워 알리고, 다음에 이 버전이 열 때 다시 채운다. 표시가 없는 동안(채우기 전, 채우다 멈춤, 공간 부족)에는 적히지 않은 행도
하나씩 접어서 견준다(`filled`).
"""

from __future__ import annotations

from functools import lru_cache
import os
import re
import sqlite3

UNKNOWN = "?"        # 아직 살피지 않은 행(열을 더하기 전이나 이전 버전이 넣은 것). 적힌 키는 모두 이보다 뒤에 온다: 드라이브 문자나 \\ 로 시작한다
MARK = "2"           # 표시의 값. 정리할 것이 늘면 올린다: 표시가 다르면 모두 다시 살핀다
NONE, SOME, ALL = range(3)       # 접은 것을 적은 열: 없다 | 있지만 다 채웠는지 확실하지 않다 | 다 채웠다
_VERBATIM = "\\\\?\\"
_BEYOND = re.compile("([\U00010000-\U0010ffff]+)")


def plain(path: str | os.PathLike) -> str:
    """같은 곳을 가리키는 보통 표기: / 는 \\ 로, 앞의 \\\\?\\ 는 뗀다. 떼면 다른 곳을 가리키는 이름(끝이 점이나 빈칸인 것 등)은 그대로 둔다."""
    path = os.fspath(path)
    if "/" in path:
        path = path.replace("/", "\\")
    if path.startswith(_VERBATIM):
        bare = path[4:]
        if bare[:4].upper() == "UNC\\":
            bare = "\\\\" + bare[4:]
        elif bare[1:3] != ":\\":
            return path                     # \\?\Volume{…}: 보통 표기가 없다
        if os.path.abspath(bare).rstrip("\\") == bare.rstrip("\\"):
            return bare
    return path


def misread(path: str | os.PathLike) -> bool:
    """Windows가 이 경로를 다른 경로로 바꿔 읽는가. 그러면 이 경로를 받은 프로그램은 다른 파일을 열거나 없다고 한다. 이름 끝의 점과 빈칸은 떼고
    ("보고서." → "보고서"), 장치 이름(NUL)은 장치로 본다. 어떤 이름이 그런지는 적어 두지 않고 이 Windows에 묻는다: Windows 11은 "con.txt"나
    "aux.c"를 보통 파일로 읽는다."""
    path = plain(path)
    if path.startswith(_VERBATIM):
        return path[5:7] == ":\\" or path[4:8].upper() == "UNC\\"        # 떼면 달라지는 이름이라 plain이 그대로 두었다
    path = os.path.normpath(path)
    return os.path.isabs(path) and os.path.abspath(path).rstrip("\\") != path.rstrip("\\")


def key(path: str | os.PathLike) -> str:
    """같은 파일을 가리키는 두 표기는 같은 키가 된다."""
    path = plain(path)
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


def same(path: str, column: str = "path", keyed: int = ALL) -> tuple[str, list]:
    """그 경로의 행을 고르는 (조건, 값들). `keyed`: 접은 것을 적은 열이 채워졌는가(`filled`)."""
    path = plain(path)
    folded = stored(path)
    if not folded:
        return f"{column} = ? COLLATE NOCASE", [path]
    written = f"({column}_key > '{UNKNOWN}' AND {column}_key = ?)"            # 앞의 조건이 있어야 작은 인덱스를 쓴다
    if keyed == ALL:
        return written, [folded]
    unread = f"(length({column}) = ? AND noseout_key({column}) = ?)"          # 길이는 접어도 그대로다
    if keyed == SOME:
        return f"({written} OR {column}_key = '{UNKNOWN}' AND {unread})", [folded, len(path), folded]
    return unread, [len(path), folded]


def under(folder: str, column: str = "path", keyed: int = ALL) -> tuple[str, list]:
    """그 폴더 아래(폴더 자체는 빼고)의 행을 고르는 (조건, 값들). '\\' 다음 글자가 ']'라서 "C:\\a\\"는 "C:\\a2\\…"를 잡지 않는다."""
    prefix = plain(folder).rstrip("\\") + "\\"
    folded = stored(prefix)
    if not folded:
        return f"({column} >= ? COLLATE NOCASE AND {column} < ? COLLATE NOCASE)", [prefix, prefix[:-1] + "]"]
    written = f"({column}_key > '{UNKNOWN}' AND {column}_key >= ? AND {column}_key < ?)"
    ends = [folded, folded[:-1] + "]"]
    if keyed == ALL:
        return written, ends
    unread = f"(length({column}) > ? AND noseout_key(substr({column}, 1, ?)) = ?)"
    if keyed == SOME:
        return f"({written} OR {column}_key = '{UNKNOWN}' AND {unread})", [*ends, len(prefix), len(prefix), folded]
    return unread, [len(prefix), len(prefix), folded]


def find(db: sqlite3.Connection, select: str, path: str, keyed: int = ALL, column: str = "path", more: str = "") -> tuple | None:
    """그 경로의 행 하나. 표기만 다른 행이 더 있으면(대소문자를 구별하는 폴더) 준 그대로 적힌 것."""
    where, which = same(path, column, keyed)
    return db.execute(f"{select} WHERE {where} {more} ORDER BY {column} = ? DESC LIMIT 1", (*which, plain(path))).fetchone()


def has_keys(db: sqlite3.Connection, table: str, column: str = "path") -> bool:
    return any(row[1] == f"{column}_key" for row in db.execute(f"PRAGMA table_info({table})"))


def filled(db: sqlite3.Connection, table: str, column: str = "path") -> int:
    """접은 것을 적은 열이 채워졌는가: NONE | SOME | ALL. 열이 있는 것만으로는 알 수 없다: 이전 버전이 그 뒤에 넣은 행은 비어 있다.
    ALL이 아니면 `same`과 `under`가 쓰는 함수를 이 연결에 더한다."""
    found = NONE
    if has_keys(db, table, column):
        found = ALL if db.execute("SELECT 1 FROM meta WHERE key = ? AND value = ?", (f"path_keys.{table}", MARK)).fetchone() else SOME
    if found != ALL:
        db.create_function("noseout_key", 1, lambda path: key(path), deterministic=True)
    return found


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
    if db.execute("SELECT 1 FROM meta WHERE key = ? AND value = ?", (mark, MARK)).fetchone():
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
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (mark, MARK))
    return True


def twice(db: sqlite3.Connection, table: str) -> list[list[int]]:
    """키가 같은데 표기가 다른 행들의 번호 묶음. 같은 파일이 두 번 든 것일 수도, 대소문자를 구별하는 폴더의 다른 파일들일 수도 있다."""
    return [[int(id_) for id_ in ids.split(",")] for query in (
        f"SELECT group_concat(rowid) FROM {table} WHERE path_key > '{UNKNOWN}' GROUP BY path_key HAVING COUNT(*) > 1",
        f"SELECT group_concat(rowid) FROM {table} GROUP BY path COLLATE NOCASE HAVING COUNT(*) > 1 AND MAX(path_key) <= '{UNKNOWN}'",
    ) for (ids,) in db.execute(query)]
