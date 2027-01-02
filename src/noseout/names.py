"""빠른 이름 검색: 고른 폴더 안 파일·폴더의 이름과 경로만 따로 등록해 AI 분석 전부터 찾는다.

원본 DigUp에는 없는 기능이다(Everything처럼 이름으로 바로 찾기를 원하는 사용자 요청, 2026-10-14). 볼륨 전체(MFT·USN)를 읽지
않고 고른 폴더만 os.scandir로 걷는다: 관리자 권한·서비스가 필요 없고 "시스템 전체를 색인하지 않는다"는 규칙과 맞는다.

- 저장: 색인 옆 names.sqlite (index.sqlite와 다른 파일). AI 색인의 스키마·버전 검사와 무관하게 열리고, 엔진이 다르거나 없어도
  쓸 수 있다. 파일 시스템에서 언제든 다시 만들 수 있는 파생 데이터라서 형식이 다르면 지우고 다시 만든다.
- 대상: 고른 폴더 안 모든 확장자의 파일과 폴더 이름. AI 색인과 같은 안전 규칙(금지·숨김·시스템·링크·정션·개발 폴더·비밀 파일)
  은 그대로 지키지만, 내용 분석 규칙(코드 프로젝트 안의 빌드 결과 폴더와 HTML, 데이터셋 폴더 등)은 이름 목록에 쓰지 않는다.
- 갱신: 폴더 단위로 맞춘다(그 폴더의 직접 하위 항목 목록 ↔ 저장된 행). 이름이 바뀐 폴더는 옛 경로 아래를 지우고 새 폴더를 다시
  걷는다(경로 문자열을 고쳐 쓰지 않는다: 파일 시스템에서 다시 읽은 것만 남는다). 대소문자만 바뀐 경우도 같다.
- 열 수 없는 폴더·항목은 삭제로 보지 않는다: 기존 행을 남기고 trouble에 적어 결과에 "확인하지 못함"으로 표시한다. 고른 폴더
  자체가 사라지거나 열리지 않으면 roots.state를 unavailable로 두고 결과에 "열 수 없음"으로 표시한다.
- 검색: NFKC + casefold로 접은 이름(search_text.normalized)에서 부분 문자열(instr)로 찾는다. 검색어의 단어는 모두 이름이나
  고른 폴더 아래 상대 폴더 경로에 있어야 한다(AND). 2글자 한국어도 찾는다(FTS5 trigram은 3글자 미만을 찾지 못한다).

사용자 파일은 읽지 않는다(이름·크기·수정 시각만). 쓰는 곳은 names.sqlite뿐이다.

2026-10-15: 로컬 NTFS는 MFT 목록·USN 변경 기록으로도 맞출 수 있다(ntfs.py). 볼륨 상태(volumes 표)는 기존 이름 목록에 표만 더하므로
형식(FORMAT)을 올리지 않는다: 옛 목록은 그대로 검색되고, 볼륨 상태가 없으면 처음 한 번 다시 맞춘다.
"""

from __future__ import annotations

import json
import os
import sqlite3
from array import array
import stat
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import erase, pathkey, places, rules, scope, search_text, spelling

FORMAT = "2"              # 2: 검색 표에 stem (2026-10-14, 개발 중 측정 파일만 있었음)
KINDS = "hwp, office, locks"      # kind_of가 아는 종류가 바뀌면 바꾼다 (_update_kinds)
FOLD = "nfkc-casefold-1"     # fold()를 바꾸면 올린다: 저장된 접힌 이름을 다시 만든다
COMMIT_ROWS = 2000           # 처음 등록 중에도 앞부분부터 검색되도록 자주 커밋한다
COMMIT_SECONDS = 0.5
DEFAULT_LIMIT = 50
CANDIDATES = 4               # 좁은 표에서 먼저 고르는 후보 수 = 결과 수 × 이것


def fold(text: str) -> str:
    """비교용 이름: NFKC(전각·호환 문자, macOS의 NFD 한글을 조합형으로), 보이지 않는 문자 제거, 대소문자 접기."""
    return search_text.normalized(text).casefold()


def kind_of(name: str, is_dir: bool) -> str:
    """결과 화면의 종류. AI 색인과 같은 이름(doc, pdf, image…)을 쓰고, 그 밖은 code·folder·other."""
    if is_dir:
        return "folder"
    verdict, detail = rules.classify(name)
    if verdict == "index":
        return detail
    if rules.classify_code(name)[0] == "index" or rules.extension(name) in rules.CODE_EXTENSIONS:
        return "code"
    return "other"


def created_at(st: os.stat_result) -> float:
    """만들어진 날. 내려받거나 복사하면 그때가 된다."""
    return getattr(st, "st_birthtime", st.st_ctime)


def inside(roots: list[str], exclusions: list[str], keyed: int = pathkey.ALL, own: bool = False) -> tuple[list[str], list[str]]:
    """entries e가 범위 안인지 보는 (조건들, 값들). 경로 범위 비교로 SQL 안에서 건다. 행마다 Python 함수를 부르면 흔한 글자 하나("a")로
    찾을 때 1만 개에서 28ms였다(2026-10-14 측정). 폴더는 저장된 꼴로 준다(places.Range). `keyed`: 접은 경로를 적은 열이 채워졌는가
    (NameIndex.keyed). `own`: 고른 폴더 자신도."""
    within, params = _either([part for root in _outer(map(os.path.abspath, roots)) for part in _whole(root, "e.path", keyed)[0 if own else 1:]])
    clauses = [within]
    for excluded in exclusions:
        out, which = _either(_whole(os.path.abspath(excluded), "e.path", keyed))
        clauses.append(f"NOT {out}")
        params += which
    return clauses, params


def _whole(folder: str, column: str = "path", keyed: int = pathkey.ALL) -> list[tuple[str, list[str]]]:
    """그 폴더와 그 아래."""
    return [pathkey.same(folder, column, keyed), pathkey.under(folder, column, keyed)]


def _either(conditions: list[tuple[str, list[str]]]) -> tuple[str, list[str]]:
    return f"({' OR '.join(sql for sql, _ in conditions) or '0'})", [value for _, values in conditions for value in values]


def _counted(db: sqlite3.Connection, table: str, roots: list[str], exclusions: list[str]) -> tuple[str, list[str]]:
    """`table` e에서 범위 안의 줄만 (FROM 절, 값들). trouble에는 고른 폴더 자신도 있을 수 있다."""
    clauses, params = inside(roots, exclusions, pathkey.filled(db, table), own=table == "trouble")
    return f"FROM {table} e WHERE {' AND '.join(clauses)}", params


def count_inside(db: sqlite3.Connection, roots: list[str], exclusions: list[str]) -> tuple[int, int, int]:
    """범위 안의 (파일, 폴더, 열지 못한 곳)의 수."""
    source, params = _counted(db, "entries", roots, exclusions)
    files, folders = db.execute(f"SELECT COALESCE(SUM(is_dir = 0), 0), COALESCE(SUM(is_dir = 1), 0) {source}", params).fetchone()
    source, params = _counted(db, "trouble", roots, exclusions)
    return files, folders, db.execute(f"SELECT COUNT(*) {source}", params).fetchone()[0]


def _outer(roots) -> list[str]:
    """겹치는 고른 폴더(A와 A\\B)는 바깥 것만 걷는다. 같은 파일을 두 번 등록하지 않는다. 폴더는 저장된 꼴로 준다(places): 디스크를 보지 않는다."""
    out: list[str] = []
    for root in sorted({pathkey.key(r): r for r in roots}.values(), key=len):
        if not any(scope.contains(o, root) for o in out):
            out.append(root)
    return out


def _disk(path: str) -> int | None:
    """드라이브 문자로 적힌 폴더가 지금 든 디스크의 번호. 네트워크에서는 주소가 바뀌므로 보지 않는다(places). 알 수 없으면 None."""
    drive = os.path.splitdrive(path)[0]
    if len(drive) != 2 or places._is_remote(drive):
        return None
    try:
        return os.stat(scope.long_path(path)).st_dev & 0xFFFFFFFF or None      # 위쪽 자리는 Windows와 Python의 판에 따라 없을 수 있다
    except OSError:
        return None


OTHER_DISK = "another disk"
UNSTORABLE = "name cannot be stored"     # 짝 없는 서로게이트가 든 이름(scope.storable): 그 항목만 빼고 trouble로 센다


@dataclass
class NameHit:
    """이름 일치 결과. 결과 화면이 AI 결과(searcher.Hit)와 같은 열을 쓰도록 같은 이름의 속성을 둔다."""
    path: str
    name: str
    is_dir: bool
    kind: str
    size: int | None
    mtime: float | None
    tier: int                       # 0 이름 완전 일치, 1 이름 앞부분, 2 이름 안, 3 폴더 경로에서만
    status: str | None = None       # None | "unavailable"(고른 폴더 접근 불가) | "unknown"(그 폴더를 읽지 못해 상태 미확인)
    segment: str = "name"
    loc: float | None = None
    excerpt: str | None = None
    context: list | None = None
    focus: int | None = None
    source: str = "name"
    date: float | None = None       # 날짜나 종류로 좁혀 찾았을 때 그 날짜 (narrowing.py)
    listed: bool = False            # 알아들은 날짜와 종류에 맞아 찾은 것 (narrowing.py). 쓴 말이 그대로 이름에 든 것과 따로 묶는다


@dataclass
class ScanReport:
    added: int = 0
    changed: int = 0
    removed: int = 0
    folders: int = 0
    unavailable: list[str] = field(default_factory=list)
    swapped: list[str] = field(default_factory=list)        # 그 가운데 전과 다른 디스크가 꽂힌 것
    trouble: int = 0
    stopped: bool = False
    seconds: float = 0.0
    respelled: list[str] = field(default_factory=list)      # 고른 폴더 자체의 표기가 바뀌었다 (지금의 표기)


class NameIndex:
    """names.sqlite 하나. 쓰는 쪽(NameService 스레드)과 읽는 쪽(검색 스레드)이 각자 연결을 갖는다(WAL)."""

    def __init__(self, path: str | Path, readonly: bool = False):
        self.path = Path(path)
        self.readonly = readonly
        self.db: sqlite3.Connection | None = None
        self.roots: list[str] = []
        self.hold = False                    # 뺀 것을 아직 되돌릴 수 있다: 있는 것의 이름은 지우지 않는다 (set_scope)
        self.exclusions: list[str] = []
        self._dirty = 0
        self._keyed = pathkey.NONE
        self._last_commit = time.perf_counter()
        self._forbidden = rules.forbidden_names()
        self.range = places.Range()                  # 고른 폴더와 제외한 폴더가 저장된 꼴로는 어디인가
        self._given: tuple = ([], [], [], [], False)        # set_scope에 준 것
        self._away: set[str] = set()                 # 드라이브가 끊겨 지금은 걷지 않는 폴더: 전에 가리킨 곳(places.key)
        self._undecided = False                      # 제외한 것과 표기가 다른 이름이 그것인지 지금은 알 수 없어 두었다: 나중에 다시 본다
        self._lost: set[str] = set()                 # 열 수 없거나 다른 디스크가 꽂힌 폴더(pathkey.key): 나중에 다시 본다
        self.search_roots: list[str] = []
        self.code_roots: list[str] = []
        self.name_roots: list[str] = []
        self._drive_roots: set[str] = set()
        self.on_commit: Callable[[], None] | None = None
        if not readonly:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                self._connect()
                self._create()
            except BaseException:
                self.close()          # 열린 채 두면 깨진 파일을 지울 수 없다
                raise

    def _connect(self) -> None:
        self.db = sqlite3.connect(self.path, timeout=5)
        if self.readonly:
            # 읽는 쪽은 저널 모드를 건드리지 않는다: 쓰는 쪽이 파일을 막 만드는 중이면 "database is locked"가 났다
            # (2026-10-14 드라이브 측정 중 발견). WAL로 바꾸는 것은 쓰는 쪽(_create 전 _connect)만 한다.
            self.db.execute("PRAGMA query_only = ON")
            return
        self.db.execute("PRAGMA journal_mode = WAL")
        # 파생 데이터라 전원이 꺼져 마지막 커밋을 잃어도 다시 걸으면 된다. WAL + NORMAL은 손상되지는 않는다.
        self.db.execute("PRAGMA synchronous = NORMAL")
        self.db.execute("PRAGMA secure_delete = ON")      # 지운 이름의 자리를 0으로 덮는다 (erase.py)

    def ready(self) -> bool:
        """읽는 쪽: 파일과 스키마가 생긴 뒤에 연다(쓰는 쪽보다 먼저 열어 빈 파일을 만들지 않게)."""
        if self.db is None:
            if not self.path.exists():
                return False
            self._connect()
        try:
            return self.db.execute("PRAGMA user_version").fetchone()[0] == 1 and self._meta("format") == FORMAT
        except sqlite3.Error:
            return False

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None

    def __enter__(self) -> "NameIndex":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _create(self) -> None:
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version == 1 and self._meta("format") == FORMAT and self._meta("fold") == FOLD:
            self._create_volumes()
            self._update_kinds()
            erase.watch(self.db)
            self.db.commit()
            return
        # 형식·접기 규칙이 다른 이름 목록: 사용자 데이터가 아니고 파일 시스템에서 다시 만들 수 있으므로 지우고 새로 만든다
        self.db.executescript("""
            DROP TABLE IF EXISTS meta; DROP TABLE IF EXISTS roots; DROP TABLE IF EXISTS entries;
            DROP TABLE IF EXISTS trouble; DROP TABLE IF EXISTS search; DROP TABLE IF EXISTS volumes;
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE roots(path TEXT PRIMARY KEY COLLATE NOCASE, state TEXT NOT NULL, detail TEXT,
                               checked_at REAL);
            CREATE TABLE entries(
                id INTEGER PRIMARY KEY,
                path TEXT NOT NULL UNIQUE COLLATE NOCASE,
                parent TEXT NOT NULL COLLATE NOCASE,
                name TEXT NOT NULL,
                is_dir INTEGER NOT NULL,
                size INTEGER,
                mtime REAL,
                kind TEXT NOT NULL,
                name_fold TEXT NOT NULL,
                stem_fold TEXT NOT NULL,
                dir_fold TEXT NOT NULL      -- 고른 폴더 아래 상대 폴더 경로 (접은 것)
            );
            CREATE INDEX entries_parent ON entries(parent);
            -- 검색이 훑는 좁은 표: 접은 이름 + char(1) + 접은 상대 폴더 경로. entries를 그대로 훑으면 행이 넓어(경로 두 번)
            -- 10만 개에서 3배 느렸다(33ms → 12ms, 2026-10-14 측정). 트리거로 entries와 늘 같게 둔다.
            CREATE TABLE search(id INTEGER PRIMARY KEY, f TEXT NOT NULL, stem TEXT NOT NULL);
            CREATE TRIGGER entries_ai AFTER INSERT ON entries BEGIN
                INSERT INTO search(id, f, stem) VALUES(new.id, new.name_fold || char(1) || new.dir_fold, new.stem_fold);
                END;
            CREATE TRIGGER entries_ad AFTER DELETE ON entries BEGIN DELETE FROM search WHERE id = old.id; END;
            CREATE TRIGGER entries_au AFTER UPDATE OF name_fold, dir_fold, stem_fold ON entries BEGIN
                UPDATE search SET f = new.name_fold || char(1) || new.dir_fold, stem = new.stem_fold WHERE id = new.id;
                END;
            CREATE TABLE trouble(path TEXT PRIMARY KEY COLLATE NOCASE, reason TEXT, since REAL);
        """)
        self.db.executemany("INSERT INTO meta(key, value) VALUES(?, ?)",
                            [("format", FORMAT), ("fold", FOLD), ("outer_roots", "[]"), ("kinds", KINDS)])
        self.db.execute("PRAGMA user_version = 1")
        self._create_volumes()
        erase.watch(self.db, fresh=version == 0)
        self.db.commit()

    def _update_kinds(self) -> None:
        """한글 문서나 엑셀, 파워포인트가 "other"이고, 잠금 파일(~$보고서.docx)이 "doc"이던 때의 목록. 목록은 다시 걷지 않으므로 종류만 한 번 바꾼다."""
        if self._meta("kinds") == KINDS:
            return
        endings = sorted(rules.HANGUL_EXTENSIONS | rules.OFFICE_EXTENSIONS)
        doubted = self.db.execute(f"""SELECT id, name, kind FROM entries WHERE is_dir = 0 AND (substr(name, 1, 2) = '~$' OR kind = 'other'
                                      AND ({' OR '.join(['name LIKE ?'] * len(endings))}))""", [f"%.{ending}" for ending in endings]).fetchall()
        self.db.executemany("UPDATE entries SET kind = ? WHERE id = ?", [(now, row) for row, name, kind in doubted if (now := kind_of(name, False)) != kind])
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('kinds', ?)", (KINDS,))
        self.db.commit()

    def _create_volumes(self) -> None:
        # USN으로 맞추는 볼륨: 볼륨 GUID·일련번호·저널 ID·처리한 USN·등록 완료 여부·등록한 범위(pathkey.key). complete가 1이 되는
        # 것은 등록과 등록 중 변경 반영이 모두 커밋된 뒤뿐이다(ntfs.NtfsNames.sync).
        self.db.execute("""CREATE TABLE IF NOT EXISTS volumes(root TEXT PRIMARY KEY COLLATE NOCASE, guid TEXT, serial INTEGER,
                           journal_id INTEGER, usn INTEGER NOT NULL, complete INTEGER NOT NULL, roots TEXT NOT NULL,
                           registered_by TEXT, detail TEXT, updated_at REAL)""")
        # 범위별 등록 방법·안내 (2026-10-15): 같은 드라이브에 MFT로 등록한 범위와 폴더 순회로 등록한 범위가 함께 있을 수 있다.
        # 이 열이 없던 상태는 지우지 않고 열만 더한다(비어 있으면 registered_by를 모든 범위에 쓴다).
        columns = {row[1] for row in self.db.execute("PRAGMA table_info(volumes)")}
        if "root_info" not in columns:
            self.db.execute("ALTER TABLE volumes ADD COLUMN root_info TEXT")
        # 만들어진 날("어제 받은 파일"). 이 열이 없던 목록도 지우지 않고 열만 더한다. 빈 값은 fill_dates가 채운다.
        if not self.dated():
            self.db.execute("ALTER TABLE entries ADD COLUMN created REAL")
        # 영어 밖의 글자가 든 경로의 대소문자 (pathkey.py)
        pathkey.ensure(self.db, "trouble")
        if pathkey.ensure(self.db, "entries", ("path", "parent")):
            # 대소문자만 다른 경로로 두 번 든 것은 지금 있는 이름만(모르면 나중에 넣은 것만) 남긴다. 다른 파일이거나 확인할 수 없는 것은 그대로 둔다: 다음에 그 폴더를 읽을 때 맞춘다
            disk = spelling.Spelling()
            for ids in pathkey.twice(self.db, "entries"):
                at = {path: id_ for id_, path in self.db.execute(f"SELECT id, path FROM entries WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id", ids)}
                for group in spelling.groups(list(at), disk):
                    keep = spelling.living(group) if len(group) > 1 else group[0]
                    self.db.executemany("DELETE FROM entries WHERE id = ?",
                                        [(at[path],) for path in group if path != (keep if keep in group else group[-1])])
        self.db.commit()

    def keyed(self) -> int:
        """접은 경로를 적은 열이 채워졌는가(pathkey.filled). 앱을 새로 고친 직후에는 읽는 쪽이 먼저 열 수 있다."""
        if self._keyed != pathkey.ALL:
            self._keyed = pathkey.filled(self.db, "entries")
        return self._keyed

    def _stored(self, table: str, path: str, column: str = "path") -> str:
        """작은 표(roots, volumes)에 적힌 그 경로의 표기. 없으면 준 그대로."""
        if not pathkey.stored(path):
            return path           # 표의 열이 NOCASE라 그대로 견주면 된다
        key = pathkey.key(path)
        alike = [p for (p,) in self.db.execute(f"SELECT {column} FROM {table}") if pathkey.key(p) == key]
        return path if path in alike or not alike else alike[0]

    def _meta(self, key: str) -> str | None:
        try:
            row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row else None

    # 범위

    def set_scope(self, roots: list[str | Path], exclusions: list[str | Path],
                  code_roots: list[str | Path] = (), name_roots: list[str | Path] = (), hold: bool = False) -> None:
        """고른 폴더·제외 폴더를 바꾼다. 범위 밖이 된 행은 지운다.
        사라진 폴더·열 수 없는 폴더는 범위 안이면 지우지 않는다. 드라이브가 끊겨 어디인지 알 수 없는 폴더의 이름도 남긴다(places.Range):
        전에 가리킨 곳의 이름이 "열 수 없음"으로 보인다. `code_roots`: 코드 폴더도 이름 목록에 넣는다(코드 프로젝트의
        안전한 이름). 검색 폴더 밖인 코드 폴더 부분에는 코드 색인의 폴더 제외(vendor·build·dist·서브모듈)도 지킨다.
        `name_roots`: 이름 검색만 하는 범위(드라이브 루트 가능, rules.name_root_problem). AI 분석 범위와 무관하다.
        `hold`: 설정 창이 열려 있어 뺀 것을 아직 되돌릴 수 있다. 모아 둔 이름은 하나도 지우지 않는다. 범위 밖이므로 더 모으지도 세지도 않는다.
        창을 닫거나 앱을 다시 켠 뒤 hold 없이 부르면 그때 지운다."""
        self._given, self.hold = (list(roots), list(exclusions), list(code_roots), list(name_roots), hold), hold
        chosen = [*roots, *code_roots, *name_roots]
        self.range = here = places.Range(chosen, exclusions, known=places.load(self.db))
        self.search_roots = [here.place(r) for r in roots]
        self.code_roots = [here.place(r) for r in code_roots]
        self.name_roots = [here.place(r) for r in name_roots]
        self.roots = self.search_roots + self.code_roots + self.name_roots
        self._away = {places.key(here.place(r)) for r in chosen if here.lost(r)} - \
                     {places.key(here.place(r)) for r in chosen if not here.lost(r)}
        self._drive_roots = {pathkey.key(r) for r in self.roots if rules.is_drive_root(r)}
        self.exclusions = here.excluded_forms
        outer = self.outer
        live, gone = {pathkey.key(o) for o in outer}, 0
        before, now = json.loads(self._meta("outer_roots") or "[]"), sorted(live)
        gaps = self._gaps()
        if not hold:
            gone += self._drop_outside(here)
            self._undecided = False
            for excluded in here.excluded_surely:
                say = {p: here.verdict(p) for p in self._spellings(excluded)}
                gone += self._delete_under(excluded, include_self=True, keep=[p for p in say if say[p] != places.ERASE])
                self._undecided = self._undecided or places.LATER in say.values()
            if gone or before != now:
                gone += sum(map(self._drop_twins, outer))
        # 제외해서 목록에 없는 폴더를 적어 둔다. 제외를 풀면 USN에는 그 폴더의 기록이 없으므로 이 목록을 보고 걷는다(reveal).
        # 제외한 폴더가 고른 폴더를 통째로 덮으면 고른 폴더를 적는다.
        # 뺐지만 다른 고른 폴더의 안인 폴더도 적는다: 그 폴더를 고른 덕에 모은 이름은 바깥 폴더의 규칙으로 다시 보아야 한다.
        covered = [root for root in outer if scope.excluded(root, self.exclusions)]
        self._set_gaps(gaps + self.exclusions + covered + ([] if hold else here.left_inside()))
        gone += len(set(gaps) - set(self._gaps()))
        if not hold:
            forms = {places.key(f) for f in here.folder_forms}
            for (root,) in self.db.execute("SELECT path FROM roots").fetchall():
                if pathkey.key(root) in live:
                    continue
                if places.key(root) in forms - {places.key(r) for r in self.roots} or here.may_hold(root):
                    self._set_root(root, "unavailable", "elsewhere")       # 드라이브 문자가 전에 가리킨 곳. 이름은 남아 있다
                else:
                    gone += self.db.execute("DELETE FROM roots WHERE path = ?", (root,)).rowcount
        for root in outer:
            if places.key(root) in self._away:
                self._set_root(root, "unavailable", "missing")
        if before != now:
            self._refold_dirs(outer)
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('outer_roots', ?)", (json.dumps(now),))
            gone += len(set(before) - live)
        gone += self._leave_volumes(live)
        self._lost &= live
        disks = self._disks()
        kept = {path: disk for path, disk in disks.items()
                if any(scope.contains(path, o) for o in outer) or (any(scope.contains(o, path) for o in outer) and
                                                                   not scope.excluded(path, self.exclusions))}
        if kept != disks and not hold:
            self._set_disks(kept)
            gone += 1
        places.remember(self.db, here.memory(), whole=not hold)
        if gone:
            erase.mark_soon(self.db)             # 목록에 이름이 없어도 폴더의 경로가 적혀 있었다
        self.db.commit()

    def _drop_outside(self, here: places.Range) -> int:
        """고르지 않은 폴더의 이름을 지운다."""
        whole = _outer(here.folder_forms)
        keep, params = _either([pathkey.under(root) for root in whole])
        with_self, every = _either([part for root in whole for part in _whole(root)])
        if not here.unsure:
            self.db.execute(f"DELETE FROM trouble WHERE NOT {with_self}", every)
            return self.db.execute(f"DELETE FROM entries WHERE NOT {keep}", params).rowcount
        gone = 0
        for (parent,) in self.db.execute(f"SELECT DISTINCT parent FROM entries WHERE NOT {keep}", params).fetchall():
            if not here.may_hold(parent):
                gone += self.db.execute(f"DELETE FROM entries WHERE parent = ? AND NOT {keep}", [parent, *params]).rowcount
        for (path,) in self.db.execute(f"SELECT path FROM trouble WHERE NOT {with_self}", every).fetchall():
            if not here.may_hold(path):
                self.db.execute("DELETE FROM trouble WHERE path = ?", (path,))
        return gone

    def _drop_twins(self, root: str) -> int:
        """고른 폴더와 대소문자만 다른 다른 폴더(대소문자를 구별하는 폴더)의 이름. 바깥 폴더를 골랐던 덕에 있던 것이면 이제 범위 밖이다."""
        gone, disk = 0, spelling.Spelling()
        where, which = pathkey.under(root)
        for (other,) in self.db.execute(f"SELECT DISTINCT substr(path, 1, {len(root)}) FROM entries WHERE {where}", which).fetchall():
            if other != root and disk.apart(other, root):
                gone += self.db.execute(f"DELETE FROM entries WHERE {where} AND substr(path, 1, {len(root)}) = ?", (*which, other)).rowcount
        return gone

    def _leave_volumes(self, live: set[str]) -> int:
        """뺀 폴더의 경로를 볼륨 상태에서도 뺀다. 다시 고르면 처음처럼 등록한다."""
        gone = 0
        for state in self.volume_states():
            kept = [root for root in state["roots"] if root in live]
            if len(kept) < len(state["roots"]):
                info = {root: about for root, about in state["root_info"].items() if root in kept}
                self.db.execute("UPDATE volumes SET roots = ?, root_info = ? WHERE root = ?",
                                (json.dumps(kept), json.dumps(info, ensure_ascii=False, sort_keys=True), state["root"]))
                gone += 1
        return gone

    def _unreached(self) -> set[str]:
        return self._away | {k for k, seen in self.range.places.items() if not seen}

    # 디스크: 같은 문자에 다른 디스크를 꽂으면 전 디스크의 이름을 둔다. 그 디스크가 돌아오면 이어서 맞춘다

    def _disks(self) -> dict[str, int]:
        """걸은 폴더(pathkey.key) → 그때의 디스크."""
        return json.loads(self._meta("disks") or "{}")

    def _set_disks(self, disks: dict[str, int]) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('disks', ?)", (json.dumps(disks, sort_keys=True),))

    def _other_disk(self, root: str) -> bool:
        now = _disk(root)
        return now is not None and any((_disk(path) or now) != disk for path, disk in self._disks().items()
                                       if scope.contains(path, root) or scope.contains(root, path))

    def _here(self, root: str) -> bool:
        """그 폴더가 지금 있고, 이름을 읽었던 디스크의 것인가. 아니면 거기서 보이지 않는 것을 지워진 것으로 보지 않는다."""
        return os.path.isdir(root) and not self._other_disk(root)

    def _still(self, root: str, report: ScanReport) -> bool:
        """지우기 직전에 다시 본다. 걷는 사이에 드라이브를 뽑거나 바꿨으면 접근 불가로 적는다."""
        if self._here(root):
            return True
        self._root_usable(root, report)
        self._lost.add(pathkey.key(root))
        return False

    def closed(self) -> set[str]:
        """마지막으로 보았을 때 열 수 없던 폴더(pathkey.key). 그 뒤에 무엇이 바뀌었는지 모르므로 돌아오면 끝까지 걸어야 한다."""
        return {pathkey.key(root) for (root,) in self.db.execute("SELECT path FROM roots WHERE state != 'ok'")}

    def look_again(self, near: list[str] | None = None) -> bool:
        """어디를 가리키는지 알 수 없던 폴더가 있으면 다시 본다. 달라진 것이 있으면 True: 그 폴더는 다시 걸어야 한다.
        `near`: 열 수 없던 폴더는 이 경로들이 든 것만 본다. 꺼진 서버는 물을 때마다 몇 초씩 걸린다."""
        before, lost, undecided = self._unreached(), set(self._lost), self._undecided
        if before or undecided and near is None:
            self.set_scope(*self._given)
        self._lost = {root for root in self._lost if near is not None and not any(scope.contains(root, path) for path in near) or
                      rules.name_root_problem(root) or not self._here(root)}
        return before != self._unreached() or lost != self._lost or undecided != self._undecided

    @property
    def unsure(self) -> bool:
        return bool(self._away or self._lost or self._undecided) or self.range.unsure

    @property
    def outer(self) -> list[str]:
        """걸을 폴더들: 겹치면 바깥 것만. 저장된 꼴이다."""
        return _outer(self.roots)

    def _owner(self, path: str) -> str | None:
        owners = [r for r in self.outer if scope.contains(r, path)]
        return owners[0] if owners else None

    def _dir_fold(self, parent: str, root: str) -> str:
        relative = os.path.relpath(parent, root)
        return "" if relative == "." else fold(relative)

    def _refold_dirs(self, outer: list[str]) -> None:
        """바깥 고른 폴더가 바뀌면(예: A를 빼고 A\\B만 남김) 상대 폴더 경로를 다시 계산한다."""
        rows = []
        for id_, parent in self.db.execute("SELECT id, parent FROM entries").fetchall():
            root = next((r for r in outer if scope.contains(r, parent)), None)
            if root is not None:
                rows.append((self._dir_fold(parent, root), id_))
        self.db.executemany("UPDATE entries SET dir_fold = ? WHERE id = ?", rows)

    def _code_only(self, path: str) -> bool:
        return any(scope.contains(c, path) for c in self.code_roots) and             not any(scope.contains(r, path) for r in self.search_roots)

    def allowed(self, path: str) -> bool:
        return scope.allows(path, self.roots, self.exclusions)

    # 제외해서 비어 있는 폴더 (USN으로 맞추는 볼륨은 바뀐 것만 읽어, 제외를 푼 폴더가 스스로 돌아오지 않는다)

    def _gaps(self) -> list[str]:
        return json.loads(self._meta("gaps") or "[]")

    def _set_gaps(self, folders: list[str]) -> None:
        kept = {pathkey.key(f): f for f in folders if self.hold or any(scope.contains(r, f) for r in self.roots)}
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('gaps', ?)",
                        (json.dumps(sorted(kept.values())),))

    def _filled(self, folder: str) -> None:
        """folder 아래를 끝까지 맞췄다. 지금도 제외인 폴더는 계속 비어 있다."""
        self._set_gaps([g for g in self._gaps()
                        if not scope.contains(folder, g) or scope.excluded(g, self.exclusions)])

    def reveal(self, report: ScanReport, should_stop: Callable[[], bool] | None = None,
               progress: Callable[[int, str], None] | None = None) -> None:
        """제외를 푼 폴더만 걸어 되살린다. 다 걸은 폴더만 목록에서 지우므로, 도중에 멈추거나 앱이 꺼져도 다음에 이어서 한다."""
        opened = [g for g in self._gaps() if self.allowed(g)]
        for folder in _outer(opened):
            if should_stop and should_stop():
                report.stopped = True
                break
            root = self._owner(folder)
            if root is None or not self._root_usable(root, report):
                continue
            whole = pathkey.key(folder) == pathkey.key(root)
            parent = root if whole or pathkey.key(os.path.dirname(folder)) == pathkey.key(root) \
                else os.path.dirname(folder)
            # 제외 목록에 적힌 대소문자가 실제와 다를 수 있다: 등록된 경로를 쓴다(다르면 형제 파일까지 새 이름으로 다시 넣는다)
            known = self._select("SELECT path FROM entries", parent)
            parent = known[0] if known else parent
            verdict = self._ancestors_ok(root, parent)
            if verdict == "unreadable":
                self._trouble(folder, "could not check the folder")
                continue
            if verdict == "ok":
                self._sync(parent, root, recursive=whole, report=report, recurse_into={pathkey.key(folder)},
                           should_stop=should_stop, progress=progress)
            else:
                self._drop(folder, root, report)       # 바깥 고른 폴더에서는 들어가지 않는 자리다
            if report.stopped:
                break
            if pathkey.key(root) in self._lost:
                continue
            if self._select("SELECT 1 FROM trouble", parent):
                continue     # 목록을 읽지 못했다: 다음에 다시 해 본다
            self._filled(folder)
        self._commit(force=True)
        report.trouble = self.counts()["trouble"]

    # 쓰기

    def scan(self, roots: list[str | Path], exclusions: list[str | Path],
             should_stop: Callable[[], bool] | None = None,
             progress: Callable[[int, str], None] | None = None,
             code_roots: list[str | Path] = (), name_roots: list[str | Path] = (),
             only: list[str] | None = None, report: ScanReport | None = None, hold: bool = False) -> ScanReport:
        """고른 폴더 전체를 걸어 맞춘다(처음 등록, 앱 시작 때 놓친 변경 확인, '색인 시작'). 검색·코드 폴더를 먼저 걷고
        이름만 검색하는 범위(드라이브 전체 등)를 나중에 걷는다: 드라이브를 걷는 동안에도 고른 폴더의 이름은 먼저 찾을 수 있다.
        이미 걸은 폴더는 드라이브를 걸을 때 다시 들어가지 않는다. `should_stop`이 막고 있으면(일시정지) 폴더 경계에서 기다린다."""
        started = time.perf_counter()
        report = report or ScanReport()
        self.set_scope(roots, exclusions, code_roots, name_roots, hold)
        walked: list[str] = []
        # only: 이 범위만 걷는다(나머지는 USN으로 맞췄다). 걷지 않는 범위도 '걸은 것'으로 두어 바깥 범위를 걸을 때 들어가지 않는다.
        wanted = None if only is None else {pathkey.key(self.range.stored(r)) for r in only}
        for root in _outer(self.search_roots + self.code_roots) + _outer(self.name_roots):
            if should_stop and should_stop():
                report.stopped = True
                break
            if wanted is not None and pathkey.key(root) not in wanted and \
                    not any(scope.contains(w, root) for w in wanted):
                walked.append(root)
                continue
            if any(scope.contains(w, root) for w in walked) or not self._root_usable(root, report):
                continue
            owner = self._owner(root) or root
            self._sync(root, owner, recursive=True, report=report, should_stop=should_stop,
                       progress=progress, skip={pathkey.key(w): w for w in walked})
            if report.stopped:
                break
            walked.append(root)
            if self._lost & {pathkey.key(root), pathkey.key(owner)}:
                continue
            self._set_root(root, "ok")
            # 걸으면서 들어가지 않는 자리(건너뛰는 폴더의 안)에 전에 따로 골라 모은 이름이 남았으면, 걸은 것만으로는 보이지 않는다
            if all(self._drop(gap, owner, report) for gap in self._gaps() if scope.contains(root, gap) and self.allowed(gap)
                   and self._ancestors_ok(owner, gap) in ("blocked", "gone")):
                self._filled(root)
        self._commit(force=True)
        report.trouble = self.counts()["trouble"]
        report.seconds = time.perf_counter() - started
        return report

    def apply(self, targets: list[str], rescans: list[str] | None = None,
              should_stop: Callable[[], bool] | None = None) -> ScanReport:
        """감시가 알려 준 경로만 맞춘다. 대상의 부모 폴더 목록을 다시 읽어(직접 하위만) 추가·삭제·이름 변경·대소문자 변경을
        알아낸다. 새로 생긴 폴더와 이름이 바뀐 폴더는 그 아래를 걷는다. 전체 다시 확인(rescans)은 그 폴더 아래 전체를 걷는다."""
        started = time.perf_counter()
        report = ScanReport()
        parents: dict[str, str] = {}      # key(부모) → 부모
        recurse: set[str] = set()
        whole: dict[str, str] = {}
        if self.look_again([self.range.stored(path) for path in [*targets, *(rescans or [])]] if self._lost else []):
            # 돌아온 폴더는 그사이 무엇이 바뀌었는지 모른다
            away = self.closed()
            whole = {k: root for root in self.outer if (k := pathkey.key(root)) in away}
        for folder in rescans or []:
            folder = self.range.stored(folder)
            if self.allowed(folder) or any(pathkey.key(folder) == pathkey.key(r) for r in self.roots):
                whole[pathkey.key(folder)] = folder
        for target in targets:
            target = self.range.stored(target)
            if not self.allowed(target) or any(scope.contains(w, target) for w in whole.values()):
                continue
            root = self._owner(target)
            if root is None or pathkey.key(target) == pathkey.key(root):
                if root is not None:
                    whole[pathkey.key(root)] = root
                continue
            parent = os.path.dirname(target)
            verdict = self._ancestors_ok(root, parent)
            if verdict == "unreadable":
                self._trouble(target, "could not check the folder")
                continue
            if verdict == "gone" or verdict == "blocked":
                # 상위 폴더가 없어졌거나 링크·숨김 등이 되었다: 전체 걷기에서도 나오지 않을 항목이다
                self._drop(target, root, report)
                continue
            parents[pathkey.key(parent)] = parent
            try:
                st = os.lstat(scope.long_path(target))
                if stat.S_ISDIR(st.st_mode) and not rules.is_link(st):
                    recurse.add(pathkey.key(target))
            except OSError:
                pass
        for key, folder in sorted(whole.items(), key=lambda kv: len(kv[1])):
            if should_stop and should_stop():
                report.stopped = True
                break
            root = self._owner(folder)
            if root is None or not self._root_usable(root, report):
                continue
            if pathkey.key(folder) == pathkey.key(root):
                self._sync(root, root, recursive=True, report=report, should_stop=should_stop)
                if pathkey.key(root) not in self._lost:
                    self._set_root(root, "ok")
                continue
            verdict = self._ancestors_ok(root, os.path.dirname(folder))
            if verdict in ("gone", "blocked"):
                self._drop(folder, root, report)
            elif verdict == "ok":
                parents[pathkey.key(os.path.dirname(folder))] = os.path.dirname(folder)
                recurse.add(key)
        for key, parent in sorted(parents.items(), key=lambda kv: len(kv[1])):
            if should_stop and should_stop():
                report.stopped = True
                break
            root = self._owner(parent)
            if root is None or not self._root_usable(root, report):
                continue
            self._sync(parent, root, recursive=False, report=report, recurse_into=recurse, should_stop=should_stop)
        self._commit(force=True)
        report.seconds = time.perf_counter() - started
        return report

    # USN (ntfs.NtfsNames): 바뀐 폴더만 다시 읽기, MFT 목록 가져오기, 볼륨 상태

    def refresh_folders(self, folders: list[str], report: ScanReport, whole: list[str] = ()) -> None:
        """USN이 알려 준 '안의 항목이 바뀐 폴더'의 직접 목록만 다시 읽는다(새로 생기거나 옮겨 온 폴더는 그 아래를 걷는다).
        규칙은 폴더 순회와 같다: 상위 폴더가 숨김·개발 폴더·제외·링크가 되었으면 지운다. whole: 고른 범위 자체가 옮겨지거나 지워졌을
        수 있는 범위(사라졌으면 '접근 불가', 다시 나타났으면 전체를 다시 걷는다)."""
        for root in whole:
            row = self.db.execute("SELECT state FROM roots WHERE path = ?", (self._stored("roots", root),)).fetchone()
            if self._root_usable(root, report) and row is not None:
                if row[0] != "ok":
                    self._sync(root, root, recursive=True, report=report)
                    if pathkey.key(root) not in self._lost:
                        self._set_root(root, "ok")
                elif spelling.real(root) != root:             # 이름의 대소문자만 바뀌었다: 아래의 경로를 지금의 표기로 고쳐 적는다
                    self._sync(root, root, recursive=False, report=report)
                    report.respelled.append(spelling.real(root))
        # 이름을 저장할 수 없는 폴더 안의 변경은 넘긴다. 여기서 실패하면 같은 변경을 끝없이 다시 읽는다.
        for folder in sorted({pathkey.key(f): f for f in folders if scope.storable(f)}.values(), key=len):
            root = self._owner(folder)
            if root is None:
                continue
            state = self.db.execute("SELECT state FROM roots WHERE path = ?", (self._stored("roots", root),)).fetchone()
            if state is not None and state[0] != "ok":
                continue
            if pathkey.key(folder) == pathkey.key(root):
                self._sync(root, root, recursive=False, report=report)
                continue
            verdict = self._ancestors_ok(root, folder)
            if verdict == "ok":
                self._sync(folder, root, recursive=False, report=report)
            elif verdict in ("gone", "blocked"):
                self._drop(folder, root, report)
            else:
                self._trouble(folder, "could not check the folder")
        self._commit(force=True)

    def import_mft(self, volume_root: str, roots: list[str], batches, report: ScanReport,
                   should_stop: Callable[[], bool] | None = None,
                   progress: Callable[[int, str], None] | None = None,
                   listable: Callable[[str], bool] | None = None) -> None:
        """관리자 도우미가 보낸 MFT 열거(ntfs.Record 묶음)로 roots(같은 볼륨)의 이름 목록을 한 번에 맞춘다. 파일·폴더를 열지 않는다.
        폴더 순회와 같은 결과가 되게: 같은 _eligible 규칙(속성은 레코드의 것), 사용자 권한으로 목록을 열 수 없는 폴더는 이름만 넣고
        그 안은 넣지 않는다(trouble, '상태 미확인'). 열 수 있는지는 보안 설명자 ID별로 한 번 확인한다(ID가 0이면 폴더마다).
        기존 행은 지우지 않고 고쳐 쓴 뒤 MFT에 없는 행만 지운다: 등록 중에도 저장된 목록이 검색된다. 크기·수정 시각은 MFT 열거에
        없어 새 행은 비워 둔다(화면에 쓰지 않음)."""
        from .ntfs import RECORD_MASK, ROOT_RECORD, fake_stat

        started = time.perf_counter()
        dirs: dict[int, tuple[int, str, int, int]] = {}
        file_parent, file_attrs, file_names = array("Q"), array("I"), []
        for batch in batches:
            if should_stop and should_stop():
                report.stopped = True
                return
            for r in batch:
                if r.is_dir:
                    dirs[r.frn] = (r.parent, r.name, r.attrs, r.security_id)
                elif r.name:
                    file_parent.append(r.parent)
                    file_attrs.append(r.attrs)
                    file_names.append(r.name)
        usable = [r for r in roots if self._root_usable(r, report)]
        targets = {pathkey.key(r): r for r in usable}
        ancestors = {pathkey.key(str(a)) for r in usable for a in Path(r).parents}
        volume_key = pathkey.key(volume_root)
        verdicts: dict[int, bool] = {}

        def can_list(path: str, security_id: int) -> bool:
            if listable is not None:
                return listable(path)
            if security_id and security_id in verdicts:
                return verdicts[security_id]
            try:
                with os.scandir(scope.long_path(path)):
                    ok = True
            except OSError:
                ok = False
            if security_id:
                verdicts[security_id] = ok
            return ok

        # 폴더 상태: out(넣지 않음) | anc(고른 범위의 상위) | root | in | locked(이름만, 안은 못 읽음)
        memo: dict[int, tuple[str, str | None]] = {}
        dir_rows: list[tuple] = []

        def state_of(frn: int) -> tuple[str, str | None]:
            chain = []
            cur = frn
            while cur not in memo:
                if cur & RECORD_MASK == ROOT_RECORD:
                    memo[cur] = ("root" if volume_key in targets else "anc" if volume_key in ancestors else "out",
                                 volume_root)
                    break
                info = dirs.get(cur)
                if info is None or len(chain) > 4096:
                    memo[cur] = ("out", None)
                    break
                chain.append(cur)
                cur = info[0]
            for f in reversed(chain):
                parent, name, attrs, security_id = dirs[f]
                pstate, ppath = memo.get(parent, ("out", None))
                if pstate in ("out", "locked") or not name:
                    memo[f] = ("out", None)
                    continue
                path = os.path.join(ppath, name)
                key = pathkey.key(path)
                if pstate == "anc":
                    memo[f] = ("root", path) if key in targets else ("anc", path) if key in ancestors else ("out", None)
                    continue
                if not self._eligible(path, name, fake_stat(attrs, True)):
                    memo[f] = ("out", None)
                    continue
                if not scope.storable(name):
                    self._trouble(path, UNSTORABLE)
                    memo[f] = ("out", None)
                    continue
                memo[f] = ("in", path) if can_list(path, security_id) else ("locked", path)
                dir_rows.append((path, ppath, name, True))
                if memo[f][0] == "locked":
                    self._trouble(path, "unreadable: access denied")
            return memo[frn]

        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS mft_seen(path TEXT PRIMARY KEY COLLATE NOCASE)")
        self.db.execute("DELETE FROM mft_seen")
        before = 0
        for root in usable:
            within, ends = pathkey.under(root)
            before += self.db.execute(f"SELECT COUNT(*) FROM entries WHERE {within}", ends).fetchone()[0]
            self.db.execute(f"DELETE FROM trouble WHERE {within}", ends)
        folds: dict[str, str] = {}
        twins: set[str] = set()
        disk = spelling.Spelling()
        written = 0

        def write(path: str, parent: str, name: str, is_dir: bool) -> None:
            nonlocal written
            owner = folds.get(parent)
            if owner is None:
                root = self._owner(parent) or parent
                owner = folds[parent] = self._dir_fold(parent, root)
            stem = name if is_dir else os.path.splitext(name)[0]
            path_key = pathkey.stored(path)
            if path_key and path_key not in twins:
                twins.add(path_key)          # 같은 키가 또 나오면 대소문자를 구별하는 폴더의 다른 파일이다
                # 아래의 ON CONFLICT는 영어 글자의 대소문자만 접는다: 다르게 적힌 행은 먼저 지금의 표기로 맞춘다
                there = self._select("SELECT id, path FROM entries", path)
                if there and there[1] != path and disk.apart(there[1], path) is not True:
                    self.db.execute("UPDATE entries SET path = ? WHERE id = ?", (path, there[0]))
            self.db.execute(
                """INSERT INTO entries(path, parent, name, is_dir, size, mtime, kind, name_fold, stem_fold, dir_fold, path_key,
                   parent_key) VALUES(?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET path = excluded.path, parent = excluded.parent, name = excluded.name,
                   is_dir = excluded.is_dir, kind = excluded.kind, name_fold = excluded.name_fold,
                   stem_fold = excluded.stem_fold, dir_fold = excluded.dir_fold, path_key = excluded.path_key,
                   parent_key = excluded.parent_key""",
                (path, parent, name, int(is_dir), kind_of(name, is_dir), fold(name), fold(stem), owner, path_key,
                 pathkey.stored(parent)))
            self.db.execute("INSERT OR IGNORE INTO mft_seen(path) VALUES(?)", (path,))
            written += 1
            self._dirty += 1
            if written % COMMIT_ROWS == 0:
                self._commit()
                if progress:
                    progress(written, parent)

        for i, frn in enumerate(list(dirs)):
            if should_stop and i % 20000 == 0 and should_stop():
                report.stopped = True
                break
            state_of(frn)
            while dir_rows:
                write(*dir_rows.pop())
        if not report.stopped:
            for i, (parent_frn, attrs, name) in enumerate(zip(file_parent, file_attrs, file_names)):
                if should_stop and i % 20000 == 0 and should_stop():
                    report.stopped = True
                    break
                pstate, ppath = state_of(parent_frn)
                if pstate not in ("root", "in"):
                    continue
                path = os.path.join(ppath, name)
                if self._eligible(path, name, fake_stat(attrs, False)):
                    if scope.storable(name):
                        write(path, ppath, name, False)
                    else:
                        self._trouble(path, UNSTORABLE)
        if report.stopped:
            self._commit(force=True)       # 넣은 것은 남기되(검색됨) 지우기는 하지 않는다: 완료로 보지 않는다
            return
        for twin in [p for excluded in self.exclusions for p in self._spellings(excluded) if self._twin(p)]:
            above = self._select("SELECT path FROM entries", os.path.dirname(twin))
            if above and above[0] != os.path.dirname(twin):
                continue                   # 영어 대소문자만 다른 것은 하나만 담는데, 그 위 폴더로 이제 다른 쪽이 들었다
            for where, which in _whole(twin):
                self.db.execute(f"INSERT OR IGNORE INTO mft_seen SELECT path FROM entries WHERE {where} AND substr(path, 1, {len(twin)}) = ?", (*which, twin))
        removed = 0
        for root in usable:
            if not self._root_usable(root, report):
                continue                   # 넣는 사이에 뽑았다: 열리지 않던 폴더의 이름을 지워진 것으로 보지 않는다
            within, ends = pathkey.under(root)
            if self.hold:                  # 있는 것은 두고 없어진 것만 지운다
                for id_, path in self.db.execute(f"SELECT id, path FROM entries WHERE {within} AND path NOT IN (SELECT path FROM mft_seen)",
                                                 ends).fetchall():
                    if not os.path.lexists(scope.long_path(path)):
                        removed += self.db.execute("DELETE FROM entries WHERE id = ?", (id_,)).rowcount
            else:
                removed += self.db.execute(f"DELETE FROM entries WHERE {within} AND path NOT IN (SELECT path FROM mft_seen)",
                                           ends).rowcount
            self._set_root(root, "ok")
            self._filled(root)
        after = sum(self.db.execute(f"SELECT COUNT(*) FROM entries WHERE {within}", ends).fetchone()[0]
                    for within, ends in map(pathkey.under, usable))
        self.db.execute("DELETE FROM mft_seen")
        report.removed += removed
        report.added += max(0, after - (before - removed))
        report.folders += sum(1 for state, _ in memo.values() if state in ("in", "root"))
        self._dirty += removed
        self._commit(force=True)
        report.seconds += time.perf_counter() - started

    def volume_state(self, root: str) -> dict | None:
        row = self.db.execute("""SELECT root, guid, serial, journal_id, usn, complete, roots, registered_by, detail,
                                 updated_at, root_info FROM volumes WHERE root = ?""", (self._stored("volumes", root, "root"),)).fetchone()
        return self._volume_dict(row) if row else None

    def volume_states(self) -> list[dict]:
        return [self._volume_dict(row) for row in self.db.execute(
            "SELECT root, guid, serial, journal_id, usn, complete, roots, registered_by, detail, updated_at, root_info "
            "FROM volumes")]

    @staticmethod
    def _volume_dict(row) -> dict:
        keys = ("root", "guid", "serial", "journal_id", "usn", "complete", "roots", "registered_by", "detail", "updated_at",
                "root_info")
        out = dict(zip(keys, row))
        out["roots"] = json.loads(out["roots"] or "[]")
        stored = json.loads(out["root_info"] or "{}")
        # 옛 상태(범위별 정보 없음): 볼륨 하나의 등록 방법을 각 범위에 쓴다
        out["root_info"] = {key: stored.get(key, {"by": out["registered_by"] or "", "note": ""}) for key in out["roots"]}
        out["complete"] = bool(out["complete"])
        return out

    def set_volume(self, root: str, guid: str, serial: int, journal_id: int, usn: int, complete: bool, roots: list[str],
                   registered_by: str = "", detail: str = "", root_info: dict | None = None) -> None:
        """root_info: pathkey.key(범위) → {"by": "mft"|"walk", "note": 안내}. roots에 있는 범위만 저장한다."""
        info = {key: value for key, value in (root_info or {}).items() if key in set(roots)}
        self.db.execute("DELETE FROM volumes WHERE root = ?", (self._stored("volumes", root, "root"),))
        self.db.execute("""INSERT OR REPLACE INTO volumes(root, guid, serial, journal_id, usn, complete, roots, registered_by,
                           detail, updated_at, root_info) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (root, guid, serial, journal_id, usn, int(complete), json.dumps(sorted(roots)), registered_by,
                         detail, time.time(), json.dumps(info, ensure_ascii=False, sort_keys=True)))
        self._commit(force=True)

    def set_checkpoint(self, root: str, usn: int) -> None:
        """반영한 변경과 같은 커밋으로 위치를 옮긴다(변경이 저장되기 전에 위치만 앞서가지 않게)."""
        self.db.execute("UPDATE volumes SET usn = ?, updated_at = ? WHERE root = ?", (usn, time.time(), self._stored("volumes", root, "root")))
        self._commit(force=True)

    def mark_incomplete(self, root: str, detail: str) -> None:
        self.db.execute("UPDATE volumes SET complete = 0, detail = ? WHERE root = ?", (detail, self._stored("volumes", root, "root")))
        self._commit(force=True)

    def forget_volume(self, root: str) -> None:
        self.db.execute("DELETE FROM volumes WHERE root = ?", (self._stored("volumes", root, "root"),))
        self._commit(force=True)

    def _root_usable(self, root: str, report: ScanReport) -> bool:
        away = places.key(root) in self._away
        problem = "missing" if away else rules.name_root_problem(root)
        if problem is None and self._other_disk(root):
            problem = OTHER_DISK
            if root not in report.swapped:
                report.swapped.append(root)
        if problem is None:
            self._reached(root)
            self._lost.discard(pathkey.key(root))
            return True
        if not away:                       # 주소가 안 풀리는 드라이브는 적어 둔 곳이 열려도 돌아온 것이 아니다. _away가 따로 센다
            self._lost.add(pathkey.key(root))
        # 고른 폴더가 사라졌거나(외장 드라이브 등) 열리지 않는다: 지우지 않고 결과에 "열 수 없음"으로 표시한다
        self._set_root(root, "unavailable", problem)
        if root not in report.unavailable:
            report.unavailable.append(root)
        return False

    def _drop(self, path: str, root: str, report: ScanReport) -> bool:
        """거기 없는 것의 이름을 지운다. 고른 폴더째 사라졌거나 디스크가 바뀌었으면 지우지 않는다."""
        if not self._still(root, report):
            return False
        if (self.hold or self._twin(path)) and not spelling.Spelling().gone(path):
            return True                    # 범위에서 뺐거나 함께 가려졌을 뿐 그대로 있다
        report.removed += self._remove(path)
        return True

    def _reached(self, root: str) -> None:
        """주소가 풀리지 않는 네트워크 드라이브인데 열린다: 고른 글자 그대로 걷고 그렇게 적힌다."""
        if self.range.places.get(places.key(root)) == []:
            known = {places.key(root): [root]}
            places.remember(self.db, known)
            self.range = places.Range(self.range.folders, self.range.exclusions, known={**self.range.known, **known})
        disk, disks = _disk(root), self._disks()
        if disk is not None and disks.get(pathkey.key(root)) != disk:
            # 안쪽 폴더를 따로 골랐던 때의 것은 이제 이 폴더의 것이다
            self._set_disks({p: d for p, d in disks.items() if not scope.contains(root, p)} | {pathkey.key(root): disk})

    def _set_root(self, root: str, state: str, detail: str | None = None) -> None:
        # 전 버전은 대소문자만 다른 두 표기를 함께 적어 두기도 했다
        key = pathkey.key(root)
        self.db.executemany("DELETE FROM roots WHERE path = ?",
                            [(path,) for (path,) in self.db.execute("SELECT path FROM roots").fetchall() if pathkey.key(path) == key])
        self.db.execute("INSERT OR REPLACE INTO roots(path, state, detail, checked_at) VALUES(?, ?, ?, ?)",
                        (root, state, detail, time.time()))
        if state == "ok":
            self._settled(root)

    def _ancestors_ok(self, root: str, folder: str) -> str:
        """고른 폴더부터 folder까지의 상위 폴더가 전체 걷기에서 들어가는 폴더인가: ok | gone | blocked | unreadable."""
        current = root
        try:
            relative = Path(folder).relative_to(root).parts if pathkey.key(folder) != pathkey.key(root) \
                else ()
        except ValueError:
            return "blocked"
        try:
            for part in relative:
                current = os.path.join(current, part)
                st = os.lstat(scope.long_path(current))
                if not self._eligible(current, part, st):
                    return "blocked"
        except FileNotFoundError:
            return "gone"
        except OSError:
            return "unreadable"
        return "ok"

    def _eligible(self, path: str, name: str, st: os.stat_result) -> bool:
        """전체 걷기와 감시가 같은 규칙을 쓴다. AI 색인의 안전 규칙은 지키고 내용 분석 규칙은 쓰지 않는다."""
        if rules.is_link(st) or rules.is_hidden(name, st) or (self.exclusions and scope.excluded(path, self.exclusions)):
            return False
        if stat.S_ISDIR(st.st_mode):
            if rules.folder_skip_reason(Path(path)):
                return False
            if self.code_roots and self._code_only(path) and rules.code_skip_reason(Path(scope.long_path(path))):
                return False     # 코드 폴더: 남의 코드·빌드 산출물·서브모듈 (코드 색인과 같은 폴더 제외)
            if name.casefold() in rules.DRIVE_SYSTEM_FOLDER_NAMES and                     pathkey.key(os.path.dirname(path)) in self._drive_roots:
                return False     # 드라이브 최상위의 Windows 관리 폴더(Recovery, PerfLogs, Windows.old 등)
            # 시스템 폴더 검사는 경로를 resolve해 폴더마다 비쌌다(1만 개 등록 시간의 65%). 이름이 시스템·사용자 폴더 이름과
            # 같을 때만 전체 검사를 한다: 링크를 따라가지 않고 위에서부터 걸으므로 결과는 같다(rules.forbidden_names).
            # 사용자 폴더 전체·드라이브 루트는 이름 검색에서 허용한다(AI 색인의 forbidden_root_reason과 다름).
            return not (name.casefold() in self._forbidden and rules.system_folder_reason(Path(path)))
        return not rules.is_secret(name)

    def _sync(self, folder: str, root: str, recursive: bool, report: ScanReport,
              recurse_into: set[str] | None = None, should_stop: Callable[[], bool] | None = None,
              progress: Callable[[int, str], None] | None = None, skip: dict[str, str] | None = None) -> None:
        """`skip`: 이번 전체 걷기에서 이미 걸은 고른 폴더(pathkey.key → 경로). 행은 그대로 두고 다시 들어가지 않는다."""
        disk = spelling.Spelling()
        stack: list[tuple[str, bool]] = [(spelling.real(folder), recursive)]

        def walked(key: str, path: str) -> bool:
            return bool(skip) and key in skip and disk.apart(skip[key], path) is False

        while stack:
            if should_stop and should_stop():
                report.stopped = True
                return
            current, deep = stack.pop()
            listing, unstatable, unstorable, passed = {}, set(), [], set()
            try:
                with os.scandir(scope.long_path(current)) as it:
                    for entry in it:
                        path = os.path.join(current, entry.name)     # entry.path에는 \\?\ 가 붙어 있을 수 있다
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except OSError:
                            unstatable.add(pathkey.key(path))
                            self._trouble(path, "could not read its details")
                            continue
                        if not self._eligible(path, entry.name, st):
                            passed.add(pathkey.key(path))
                            continue
                        if not scope.storable(entry.name):
                            unstorable.append(path)
                        else:
                            listing[path] = (entry.name, st)
            except FileNotFoundError:
                if pathkey.key(current) == pathkey.key(root):
                    self._still(root, report)
                elif not self._drop(current, root, report):
                    return                 # 걷는 사이에 드라이브를 뽑았다: 나머지도 지워진 것이 아니다
                continue
            except OSError as error:
                # 접근 거부 등: 그 폴더의 기존 행은 지우지 않는다(삭제가 아니다)
                self._trouble(current, f"unreadable: {error.strerror or error}")
                continue
            dir_fold, parent_key = self._dir_fold(current, root), pathkey.stored(current)
            where, which = pathkey.same(current, "parent")
            known = {row[1]: row[:6] for row in
                     self.db.execute(f"SELECT id, path, is_dir, size, mtime, created, parent FROM entries WHERE {where}", which)
                     if row[6] == current or disk.goes_with(row[6], current)}
            pairs = self._pair(listing, known)
            kept = unstatable | passed if self.hold else unstatable        # 있지만 읽지 못한 것, 아직 되돌릴 수 있는 것은 둔다
            left = [path for path in known if (key := pathkey.key(path)) not in kept and not (key in passed and self._twin(path))]
            if left and not self._still(root, report):
                return
            self._settled(current)
            within, ends = pathkey.under(current)
            for (path,) in self.db.execute(f"SELECT path FROM trouble WHERE reason = ? AND {within}", (UNSTORABLE, *ends)).fetchall():
                if pathkey.key(os.path.dirname(path)) == pathkey.key(current):
                    self._settled(path)     # 이름을 고쳤거나 지웠을 수 있다
            for path in unstorable:
                self._trouble(path, UNSTORABLE)
            report.folders += 1
            for path, old in pairs.items():
                name, st = listing[path]
                key, is_dir = pathkey.key(path), stat.S_ISDIR(st.st_mode)
                if old is not None and bool(old[2]) != is_dir:       # 파일↔폴더: 옛 행(폴더면 그 아래까지)을 지우고 새로 읽는다
                    report.removed += self._remove(old[1], disk)
                    old = None
                respelled = old is not None and old[1] != path
                if respelled:       # 대소문자만 바뀐 이름: 아래의 이름까지 고쳐 적는다. 지우고 다시 읽으면, 이미 걸은 폴더를 건너뛸 때 사라진다
                    self._respell(old[1], path, is_dir)
                    report.changed += 1
                size = None if is_dir else st.st_size
                if old is None:
                    stem = os.path.splitext(name)[0] if not is_dir else name
                    self.db.execute(
                        """INSERT OR FAIL INTO entries(path, parent, name, is_dir, size, mtime, kind, name_fold, stem_fold,
                           dir_fold, created, path_key, parent_key) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (path, current, name, int(is_dir), size, st.st_mtime, kind_of(name, is_dir), fold(name),
                         fold(stem), dir_fold, created_at(st), pathkey.stored(path), parent_key))
                    self._settled(path)
                    report.added += 1
                    self._dirty += 1
                    if is_dir and not walked(key, path):
                        stack.append((path, True))     # 새 폴더(새로 생겼거나 이름이 바뀜)는 아래를 모른다
                    continue
                if not is_dir and old[3:] != (size, st.st_mtime, created_at(st)):
                    self.db.execute("UPDATE entries SET size = ?, mtime = ?, created = ? WHERE id = ?",
                                    (size, st.st_mtime, created_at(st), old[0]))
                    report.changed += old[3:5] != (size, st.st_mtime)
                    self._dirty += 1
                self._settled(path)
                if is_dir and (deep or respelled or (recurse_into and key in recurse_into)) and not walked(key, path):
                    stack.append((path, True))
            for path in left:
                report.removed += self._remove(path, disk)
            self._commit()
            if progress:
                progress(report.added, current)

    def dated(self) -> bool:
        """만들어진 날을 담을 자리가 있는가. 앱을 새로 고친 직후에는 읽는 쪽이 먼저 열 수 있다."""
        return any(row[1] == "created" for row in self.db.execute("PRAGMA table_info(entries)"))

    def undated(self) -> list[str]:
        """날짜를 모르는 파일이 있는 폴더들. MFT로 등록한 목록은 이름만 있고, 이 기능이 없던 때의 목록에는 만들어진 날이 없다."""
        folders = [folder for (folder,) in self.db.execute(
            "SELECT DISTINCT parent FROM entries WHERE is_dir = 0 AND (mtime IS NULL OR created IS NULL)")]
        if not self.hold:
            return folders
        inside, excluded = places.Within(self.roots), places.Within(self.exclusions)        # 뺀 곳은 더 읽지 않는다
        return [folder for folder in folders if inside(places.key(folder)) and not excluded(places.key(folder))]

    def fill_dates(self, folders: list[str] | None = None) -> None:
        """그 폴더들의 직접 목록만 다시 읽어 날짜를 채운다. 파일은 열지 않는다."""
        report = ScanReport()
        for folder in self.undated() if folders is None else folders:
            root = self._owner(folder)
            if root is not None and self._root_usable(root, report):
                self._sync(folder, root, recursive=False, report=report)
        self._commit(force=True)

    def refresh_written(self, paths) -> None:
        """내용이 바뀐 파일의 크기와 날짜만 다시 읽는다. 목록에 없는 파일은 건드리지 않는다. 이름 결과는 그대로라 화면에 알리지 않는다:
        드라이브 전체에서는 늘 어떤 기록 파일이 쓰이고 있다. 커밋은 부르는 쪽의 몫이다."""
        away = self.closed()
        for path in paths:
            if any(scope.contains(root, path) for root in away):
                continue                # 다른 디스크의 같은 이름일 수 있다
            row = self._select("SELECT id FROM entries", path, "AND is_dir = 0") if scope.storable(path) else None
            if row is not None:
                try:
                    st = os.stat(path, follow_symlinks=False)
                except OSError:
                    continue        # 그 사이 지워졌거나 잠겼다
                self.db.execute("UPDATE entries SET size = ?, mtime = ?, created = ? WHERE id = ?",
                                (st.st_size, st.st_mtime, created_at(st), row[0]))

    @staticmethod
    def _pair(listing: dict[str, tuple], known: dict[str, tuple]) -> dict[str, tuple | None]:
        """폴더에 지금 있는 것과 적힌 행을 짝짓는다: 경로 → 행(없으면 None). 짝이 된 행은 `known`에서 뺀다. 그대로 적힌 것이 먼저다.
        대소문자를 구별하는 폴더에는 영어 대소문자만 다른 이름(A와 a)이 함께 있을 수 있는데, 이 표에는 하나만 들어간다(path가 NOCASE). 읽을
        때마다 바뀌지 않게 이미 적힌 것을, 없으면 이름 순서로 앞의 것을 남긴다."""
        def ascii_folded(path: str) -> bytes:
            return path.encode("utf-8", "surrogatepass").lower()

        paths = list(listing)
        if len(set(map(ascii_folded, paths))) < len(paths):
            first: dict[bytes, str] = {}
            for path in sorted(paths, key=lambda path: (path not in known, path)):
                first.setdefault(ascii_folded(path), path)
            paths = list(first.values())
        pairs = {path: known.pop(path, None) for path in paths}
        if known and None in pairs.values():
            left: dict[str, str] = {}
            for path in known:
                left.setdefault(pathkey.key(path), path)
            for path, old in pairs.items():
                if old is None and (other := left.pop(pathkey.key(path), None)):
                    pairs[path] = known.pop(other)
        return pairs

    def _respell(self, old: str, new: str, is_dir: bool) -> None:
        """대소문자만 바뀐 이름을, 폴더면 그 아래까지 지금의 표기로 고쳐 적는다."""
        name = os.path.basename(new)
        self.db.execute("UPDATE entries SET path = ?, parent = ?, name = ?, name_fold = ?, stem_fold = ? WHERE id = ?",
                        (new, os.path.dirname(new), name, fold(name), fold(name if is_dir else os.path.splitext(name)[0]),
                         self._select("SELECT id FROM entries", old)[0]))
        self._dirty += 1
        if not is_dir:
            return
        where, which = pathkey.under(old)
        rows = self.db.execute(f"SELECT id, path, parent FROM entries WHERE {where}", which).fetchall()
        before, now = old + "\\", new + "\\"
        there = {path.lower() for _, path, _ in rows if path.startswith(now)}        # 안쪽 폴더를 먼저 걸었으면 벌써 새 표기다
        below = [(id_, new + path[len(old):], new + parent[len(old):]) for id_, path, parent in rows if path.startswith(before)]
        self.db.executemany("DELETE FROM entries WHERE id = ?", [(id_,) for id_, path, _ in below if path.lower() in there])
        self.db.executemany("UPDATE OR IGNORE entries SET path = ?, parent = ? WHERE id = ?",
                            [(path, parent, id_) for id_, path, parent in below if path.lower() not in there])
        for (path,) in self.db.execute("SELECT path FROM trouble").fetchall():
            if path == old or path.startswith(before):
                self.db.execute("UPDATE OR IGNORE trouble SET path = ? WHERE path = ?", (new + path[len(old):], path))
        self._dirty += len(below)

    def _remove(self, path: str, disk: spelling.Spelling | None = None) -> int:
        """행 하나와(폴더면) 그 아래 전체를 지운다. 대소문자를 구별하는 폴더에 표기만 다른 것이 따로 있으면 그것은 남긴다."""
        disk = disk or spelling.Spelling()
        removed = self._delete_under(path, include_self=True, keep=[p for p in self._spellings(path) if not disk.goes_with(p, path)])
        self._dirty += removed
        return removed

    def _spellings(self, path: str) -> set[str]:
        """그 경로가 목록에 적힌 표기들. 거의 늘 하나뿐이라, 표기가 다른 것이 있을 때만 디스크를 보게 된다."""
        return {p for where, which in _whole(path) for (p,) in self.db.execute(f"SELECT DISTINCT substr(path, 1, {len(path)}) FROM entries WHERE {where}", which)}

    def _twin(self, path: str) -> bool:
        """제외한 폴더와 표기만 다른 폴더(대소문자를 구별하는 폴더)의 것이거나, 그런지 지금은 알 수 없는가. 함께 가려질 뿐 이름은 남긴다: 내용과 같은
        판정이다(places.Range.verdict)."""
        return scope.excluded(path, self.exclusions) and self.range.verdict(path) != places.ERASE

    def _delete_under(self, path: str, include_self: bool = False, keep: list[str] = ()) -> int:
        count, more = 0, "".join(f" AND substr(path, 1, {len(path)}) != ?" for _ in keep)
        for where, which in _whole(path) if include_self else [pathkey.under(path)]:
            count += self.db.execute(f"DELETE FROM entries WHERE {where}{more}", (*which, *keep)).rowcount
            self.db.execute(f"DELETE FROM trouble WHERE {where}{more}", (*which, *keep))
        return count

    def _select(self, what: str, path: str, more: str = "") -> tuple | None:
        """그 경로의 행 하나."""
        return pathkey.find(self.db, what, path, more=more)

    def _settled(self, path: str) -> None:
        """읽지 못했다고 적은 것을 지운다."""
        where, which = pathkey.same(path)
        self.db.execute(f"DELETE FROM trouble WHERE {where}", which)

    def _trouble(self, path: str, reason: str) -> None:
        path = scope.printable(path)
        if not self._select("SELECT 1 FROM trouble", path):
            self.db.execute("INSERT INTO trouble(path, reason, since, path_key) VALUES(?, ?, ?, ?)",
                            (path, reason, time.time(), pathkey.stored(path)))

    def _commit(self, force: bool = False) -> None:
        now = time.perf_counter()
        if force or self._dirty >= COMMIT_ROWS or now - self._last_commit >= COMMIT_SECONDS:
            self.db.commit()
            changed = self._dirty > 0
            self._dirty = 0
            self._last_commit = now
            if changed and self.on_commit:
                self.on_commit()

    # 읽기

    def counts(self) -> dict:
        if self.db is None and not self.ready():
            return {"files": 0, "folders": 0, "roots": {}, "trouble": 0}
        roots = {path: state for path, state in self.db.execute("SELECT path, state FROM roots")}
        if self.hold:            # 뺀 범위의 행이 아직 남아 있을 수 있다
            files, folders, trouble = count_inside(self.db, self.roots, self.exclusions)
            live = {pathkey.key(r) for r in self.roots}
            roots = {path: state for path, state in roots.items() if pathkey.key(path) in live}
        else:
            files, folders = self.db.execute("SELECT COALESCE(SUM(is_dir = 0), 0), COALESCE(SUM(is_dir = 1), 0) FROM entries").fetchone()
            trouble = self.db.execute("SELECT COUNT(*) FROM trouble").fetchone()[0]
        return {"files": files, "folders": folders, "roots": roots, "trouble": trouble}

    def search(self, text: str, kinds: set[str] | None = None, limit: int = DEFAULT_LIMIT,
               roots: list[str] | None = None, exclusions: list[str] | None = None) -> list[NameHit]:
        """이름·상대 폴더 경로의 부분 문자열 검색. `roots`/`exclusions`를 주면 그 범위만(화면의 폴더 목록과 같게)."""
        if self.db is None and not self.ready():
            return []
        # 제어 문자는 버린다: 저장된 검색 문자열의 구분자(char(1))와 겹치지 않게
        query = " ".join("".join(c for c in fold(text) if c.isprintable() or c.isspace()).split())
        terms = list(dict.fromkeys(query.split()))
        if not terms:
            return []
        matches = " AND ".join("instr(s.f, ?) > 0" for _ in terms)
        name = "substr(s.f, 1, instr(s.f, char(1)) - 1)"
        tier = f"""CASE WHEN s.stem = ? OR {name} = ? THEN 0 WHEN substr(s.f, 1, ?) = ? THEN 1
                       WHEN {' AND '.join(f"instr({name}, ?) > 0" for _ in terms)} THEN 2 ELSE 3 END"""
        tier_params = [query, query, len(query), query, *terms]
        # 순서: 단계(tier), 이름 길이, 등록 순서(id). 경로 순서로 정렬하면 맞은 행마다 넓은 표를 읽어야 해서 느렸다.
        order = "ORDER BY tier, instr(s.f, char(1)), s.id"
        rows = None
        if kinds is None:
            # 빠른 길: 좁은 표만으로 순위를 매겨 후보를 고른 뒤 그 행만 읽고 범위를 확인한다. 이름 목록은 NameService가
            # 범위에 맞춰 두므로 보통 후보가 모자라지 않는다. 모자라면(범위를 막 바꿈) 아래의 정확한 질의로 다시 찾는다.
            # 30만 개에서 흔한 단어 75→49ms, 'a' 153→103ms (2026-10-14 측정).
            wanted = limit * CANDIDATES
            picked = self.db.execute(f"SELECT s.id, {tier} AS tier FROM search s WHERE {matches} {order} LIMIT ?",
                                     [*tier_params, *terms, wanted]).fetchall()
            found = {}
            for start in range(0, len(picked), 500):
                chunk = [id_ for id_, _ in picked[start:start + 500]]
                for row in self.db.execute(f"""SELECT id, path, name, is_dir, kind, size, mtime FROM entries
                                               WHERE id IN ({','.join('?' * len(chunk))})""", chunk):
                    found[row[0]] = row[1:]
            rows = [(*found[id_], t) for id_, t in picked if id_ in found and
                    (roots is None or scope.allows(found[id_][0], roots, exclusions or []))][:limit]
            if len(rows) < limit and len(picked) == wanted:
                rows = None
        if rows is None:
            where, params = [matches], list(terms)
            if kinds is not None:
                where.append(f"e.kind IN ({','.join('?' * len(kinds))})")
                params += sorted(kinds)
            if roots is not None:
                clauses, more = inside(roots, exclusions or [], self.keyed())
                where += clauses
                params += more
            # CROSS JOIN: 좁은 표를 먼저 훑고 맞은 행만 entries에서 읽는다(경로 범위 색인부터 도는 계획을 막는다)
            rows = self.db.execute(
                f"""SELECT e.path, e.name, e.is_dir, e.kind, e.size, e.mtime, {tier} AS tier
                    FROM search s CROSS JOIN entries e ON e.id = s.id WHERE {' AND '.join(where)} {order} LIMIT ?""",
                [*tier_params, *params, limit]).fetchall()
        return self.hits(rows)

    def hits(self, rows) -> list[NameHit]:
        """(경로, 이름, 폴더인가, 종류, 크기, 고친 날, 단계) 행을 결과로. 지금 열 수 없는 폴더의 것은 상태를 적는다."""
        unavailable = [p for (p,) in self.db.execute("SELECT path FROM roots WHERE state != 'ok'")]
        trouble = [p for (p,) in self.db.execute("SELECT path FROM trouble")]
        hits = []
        for path, name, is_dir, kind, size, mtime, tier in rows:
            status = None
            if any(scope.contains(r, path) for r in unavailable):
                status = "unavailable"
            elif any(scope.contains(t, path) for t in trouble):
                status = "unknown"
            hits.append(NameHit(path, name, bool(is_dir), kind, size, mtime, tier, status))
        return hits
