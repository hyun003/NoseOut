"""SQLite 색인 하나: 파일, 구간(벡터 768×float16), FTS5 키워드 색인. 원본 IndexStore.swift의 스키마를 따른다.
Windows에서는 inode/device 자리에 NTFS file ID와 볼륨 번호(os.stat의 st_ino, st_dev)를 넣는다."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np

from . import erase, pathkey, scope, search_text, spelling

SCHEMA_VERSION = 1
DIM = 768
TOKENIZER = "porter unicode61 remove_diacritics 2 categories 'L* N* Co M*'"
# 경로 조회는 pathkey.same·under로 한다(거의 모두 COLLATE NOCASE). files.path의 UNIQUE 인덱스는 대소문자를 구분해 이 조회에 쓰이지 못하고 전체를 훑는다.
PATH_INDEX = "CREATE INDEX IF NOT EXISTS files_path_nocase ON files(path COLLATE NOCASE)"
# 영상·녹음에서 말한 문장 (transcripts.py). 받아쓰기를 처음 할 때 더한다: 받아쓰기 부품이 없으면 색인은 전과 똑같다.
# segments·fts와 다른 표에 둔다. 같은 표에 넣으면 단어의 희귀한 정도(bm25)와 뜻 점수의 평균이 달라져 다른 파일의 순위가 바뀐다.
# - transcripts: 파일마다 어디까지 받아썼는지. size·mtime·inode는 받아쓴 그 파일의 것이다. 이 표를 모르는 이전 버전의 앱이 바뀐 파일을
#   다시 읽으면 옛 문장이 남는데, files의 값과 달라지므로 쓰지 않는다(CURRENT_TRANSCRIPTS).
# - 방아쇠: 이전 버전이 파일을 지워 문장이 함께 지워질 때(CASCADE)도 단어 색인에 남지 않게 한다.
TRANSCRIPT_TABLES = (
    """CREATE TABLE IF NOT EXISTS transcripts(
        file INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE,
        state TEXT NOT NULL,                      -- partial | done | skipped | failed
        read_to REAL NOT NULL DEFAULT 0,          -- 여기(초)까지 받아썼다
        duration REAL NOT NULL DEFAULT 0,
        detail TEXT,                              -- failed·done: 까닭. partial: 마지막 문장이 이어질 수 있는가 (open | closed)
        model TEXT NOT NULL,
        size INTEGER NOT NULL,
        mtime REAL NOT NULL,
        inode INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS lines(
        id INTEGER PRIMARY KEY,
        file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
        start REAL NOT NULL,
        stop REAL NOT NULL,
        text TEXT NOT NULL,
        vec BLOB)""",
    "CREATE INDEX IF NOT EXISTS lines_file ON lines(file, start)",
    f'CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts USING fts5(body, tokenize = "{TOKENIZER}")',
    """CREATE TRIGGER IF NOT EXISTS lines_gone AFTER DELETE ON lines
       BEGIN DELETE FROM lines_fts WHERE rowid = old.id; END""",
)
# 받아쓰지 못하고 비운 구간. 나중에 그 구간만 다시 한다(transcripts.py). tries: 몇 번 해 보았는지, after: 이때가 지나면 다시 해 본다(1970년부터 센 초)
SPEECH_GAPS = """CREATE TABLE IF NOT EXISTS speech_gaps(
    file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    start REAL NOT NULL, stop REAL NOT NULL, tries INTEGER NOT NULL, after REAL NOT NULL, PRIMARY KEY(file, start))"""
# 벡터가 아닌 행: 길이가 다르거나, 잘못 셈해 0이나 NaN이 적혔다. 지금은 적기 전에 거르지만(engine.Embedder._embed) 전의 색인에 있을 수 있다.
# 불러오는 쪽은 이런 행만 빼고(하나 때문에 뜻으로 찾기가 모두 안 되면 안 된다), 쓰는 쪽은 그 파일을 다시 읽는다. 이런 행만 담는 인덱스라
# 늘 비어 있다시피 하고, 색인할 때마다 찾아도 시간이 들지 않는다.
ODD = f"""vec IS NOT NULL AND (typeof(vec) != 'blob' OR length(vec) != {DIM * 2} OR vec = zeroblob({DIM * 2})
          OR substr(vec, 1, 2) IN (x'007E', x'00FE'))"""
CURRENT_TRANSCRIPTS = """transcripts t JOIN files f ON f.id = t.file AND f.size = t.size AND f.mtime = t.mtime
                         AND f.inode = t.inode"""
FINE = 20        # 1분 동안 낱말까지 바로 지울 파일 수
FTS_COLUMNS = f"name, body, original UNINDEXED, tokenize = \"{TOKENIZER}\""


def signed64(value: int) -> int:
    """SQLite INTEGER(부호 있는 64비트)에 들어가게. NTFS 볼륨 번호는 2^63을 넘고, ReFS file ID는 128비트일 수 있다.
    같은 값은 늘 같은 결과가 되므로 변경 감지에는 충분하다."""
    value &= (1 << 64) - 1
    return value - (1 << 64) if value >= 1 << 63 else value


class IndexStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._transcripts = self._gaps = False
        self._keyed = pathkey.NONE
        self.erased = False       # 지운 것이 아직 -wal에 남아 있을 수 있다
        self.bulk = False         # 한꺼번에 많이 지우는 중: 낱말은 뒤이은 erase.wipe가 지운다
        self._fine = [0.0, 0]     # 낱말까지 바로 지운 것을 세기 시작한 때와 그 수
        self.db = sqlite3.connect(self.path)
        try:
            self.db.execute("PRAGMA foreign_keys = ON")
            self.db.execute("PRAGMA journal_mode = WAL")
            self.db.execute("PRAGMA secure_delete = ON")       # 지운 행의 자리를 0으로 덮는다 (erase.py)
            if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
                self._create()
        except BaseException:
            self.db.close()           # 열린 채 두면 깨진 색인을 지울 수 없다
            raise

    def close(self) -> None:
        self.db.close()

    def __enter__(self) -> "IndexStore":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _create(self) -> None:
        self.db.executescript(f"""
            CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE files(
                id INTEGER PRIMARY KEY,
                path TEXT NOT NULL UNIQUE,
                kind TEXT NOT NULL,
                size INTEGER NOT NULL,
                mtime REAL NOT NULL,
                inode INTEGER NOT NULL,
                device INTEGER NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending',   -- pending | partial | done | skipped | failed
                detail TEXT,
                info TEXT,                                -- JSON: width, height, shot(촬영한 때), pages, chunks
                indexed_at REAL
            );
            CREATE INDEX files_inode ON files(device, inode);
            CREATE INDEX files_state ON files(state, kind);
            {PATH_INDEX};
            CREATE TABLE segments(
                id INTEGER PRIMARY KEY,
                file INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
                kind TEXT NOT NULL,       -- name | image | ocr | page | page_image | chunk | around(짧은 조각들의 묶음, 글 없이 벡터만) | audio | frame
                modality TEXT NOT NULL,   -- none | text | image | audio
                loc REAL,                 -- PDF 페이지 번호, 문서 청크 번호, 음성·영상의 시작 초
                loc_end REAL,
                excerpt TEXT,
                vec BLOB                  -- 768 × float16, L2 정규화
            );
            CREATE INDEX segments_file ON segments(file);
            CREATE VIRTUAL TABLE fts USING fts5({FTS_COLUMNS});
            PRAGMA user_version = {SCHEMA_VERSION};
        """)
        pathkey.ensure(self.db, "files")
        erase.watch(self.db, fresh=True)
        self.db.commit()

    def ensure_path_index(self) -> None:
        """이 인덱스와 접은 경로(pathkey.py)가 생기기 전에 만든 색인에도 더한다(파일을 다시 읽지 않는다). 이미 있으면 아무것도 쓰지 않는다.
        여는 것만으로 색인을 바꾸지 않도록 생성자가 아니라 쓰는 쪽(Indexer)이 버전을 확인한 뒤에 부른다."""
        try:
            self.db.execute(PATH_INDEX)
            if pathkey.ensure(self.db, "files"):
                self._join_doubles()
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _join_doubles(self) -> None:
        """표기만 다른 경로로 두 번 든 파일은 하나로 합친다. 다른 파일이거나(대소문자를 구별하는 폴더) 지금 확인할 수 없으면 그대로 둔다:
        나중에 그 파일을 찾았을 때 Indexer가 다시 본다."""
        odd = [(id_, path) for id_, path in self.db.execute("SELECT id, path FROM files WHERE path LIKE '%/%' OR path LIKE '\\\\?\\%'")
               if pathkey.plain(path) != path]
        for id_, path in odd:                # 정리하지 않고 적은 경로. 정리한 경로가 따로 들어 있으면 그것과 합친다
            there = self.db.execute("SELECT id FROM files WHERE path = ?", (pathkey.plain(path),)).fetchone()
            if there:
                self.join([there[0], id_], pathkey.plain(path))
            else:
                self.respell(id_, path)
        disk = spelling.Spelling()
        for ids in pathkey.twice(self.db, "files"):
            at = {path: id_ for id_, path in self.db.execute(f"SELECT id, path FROM files WHERE id IN ({','.join('?' * len(ids))})", ids)}
            for paths in spelling.groups(list(at), disk):
                if len(paths) > 1:
                    self.join([at[path] for path in paths], spelling.living(paths))

    # 내용 구간을 한 번에 읽는 단위와, files.info에서 그것을 말하는 것. 두 번 든 파일을 합칠 때 이 단위로 온전한 쪽을 통째로 남긴다
    _READ_TOGETHER = {("page", "page_image"): ("pages", "scanned_pages", "ocr"), ("chunk", "around"): ("chunks", "chars", "note", "places"), ("image",): (),
                      ("ocr",): ("ocr", "ocr_chars"), ("frame",): ("frames",), ("audio",): ("sound_windows",), ("lines", "cells"): ("lines", "cells")}

    def join(self, ids: list[int], path: str) -> int:
        """한 파일을 적은 여러 행을 하나로 합치고 그 번호를 준다(커밋은 부르는 쪽의 몫이다). 글, 장면, 소리, 글자 인식, 받아쓴 글마다 더 많이 읽은
        쪽을 통째로 남긴다. 벡터가 잘못됐거나(ODD) 그래서 비워 둔 자리는 읽은 것으로 세지 않는다. 읽은 내용은 그것을 읽은 때의 파일(크기, 고친 때, 번호)이 같은 행끼리만 섞고, 그때가 다른데 지금 파일을 볼 수 없으면
        합치지 않는다. 다 읽지 않은 행의 것이 더 많으면 어느 쪽이 온전한지 알 수 없으므로, 많은 쪽을 두고 지금 파일로 다시 읽게 한다.
        옮기기만 하므로 벡터와 단어 색인은 바이트까지 그대로다."""
        rows = self.db.execute(f"""SELECT id, size, mtime, inode, state, info, COALESCE(indexed_at, 0), path,
                                   (SELECT COUNT(*) FROM segments WHERE file = files.id AND kind != 'name') AS content, detail
                                   FROM files WHERE id IN ({','.join('?' * len(ids))})""", ids).fetchall()
        try:
            now = os.stat(scope.long_path(path), follow_symlinks=False)
            now = now.st_size, now.st_mtime, signed64(now.st_ino)
        except OSError:
            now = None
        versions = {row[1:4] for row in rows}
        if now is None and len(versions) > 1:
            return next((row[0] for row in rows if row[7] == pathkey.plain(path)), ids[0])
        version = now if now in versions else max(versions, key=lambda v: max((row[8] > 0, row[6]) for row in rows if row[1:4] == v))

        def worth(row) -> tuple:
            """읽은 것이 많은 순서: 다 읽음, 읽는 중, 다시 읽으려고 둔 것, 실패·건너뜀, 아직."""
            state, content = row[4], row[8]
            order = {"done": 4, "partial": 3}.get(state, 2 if content else 0 if state == "pending" else 1)
            return order, int(json.loads(row[5] or "{}").get("read_to", 0)), content, row[6], row[0]

        same = sorted((row for row in rows if row[1:4] == version), key=worth, reverse=True)
        keep, info, again = same[0][0], json.loads(same[0][5] or "{}"), False

        def amount(row, kinds: tuple[str, ...]) -> tuple:
            """그 종류를 얼마나 읽었나: 쓸 수 있는 벡터, 읽은 자리, 글자를 인식했는가(글자가 없던 그림도 인식한 것이다), 구간. 글자뿐이거나 낱말이
            없는 자리는 온전해도 벡터가 없으므로, 벡터의 수가 같으면 자리를 본다."""
            good, at, count = self.db.execute(
                f"SELECT COUNT(CASE WHEN vec IS NOT NULL AND NOT ({ODD}) THEN 1 END), COUNT(DISTINCT CASE WHEN NOT ({ODD}) THEN loc END), COUNT(*) "
                f"FROM segments WHERE file = ? AND kind IN ({','.join('?' * len(kinds))})", (row[0], *kinds)).fetchone()
            told = json.loads(row[5] or "{}")
            return good, at, "ocr" in self._READ_TOGETHER[kinds] and ("ocr_chars" in told or count > 0 and "ocr" not in told), count

        for kinds, told in self._READ_TOGETHER.items():
            best = max(same, key=lambda row: amount(row, kinds))          # 같으면 앞의 것
            if best is same[0]:
                continue
            marks, theirs = ",".join("?" * len(kinds)), json.loads(best[5] or "{}")
            self._erasing()
            self.db.execute(f"DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE file = ? AND kind IN ({marks}))", (keep, *kinds))
            self.db.execute(f"DELETE FROM segments WHERE file = ? AND kind IN ({marks})", (keep, *kinds))
            self.db.execute(f"UPDATE segments SET file = ? WHERE file = ? AND kind IN ({marks})", (keep, best[0], *kinds))
            info = {name: value for name, value in info.items() if name not in told} | \
                   {name: theirs[name] for name in (*told, "duration") if name in theirs}
            again = again or not all(row[4] == "done" and row[9] is None for row in (same[0], best))       # detail: 읽다 그만둔 까닭
        for other in same[1:]:
            self._take_transcript(keep, other[0])
        if info != json.loads(same[0][5] or "{}"):
            self.db.execute("UPDATE files SET info = ? WHERE id = ?", (json.dumps(info, ensure_ascii=False), keep))
        if again or self.db.execute(f"SELECT 1 FROM segments WHERE file = ? AND {ODD} LIMIT 1", (keep,)).fetchone():      # 어느 쪽도 온전하지 않았다
            self.db.execute("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", (keep,))
        for row in rows:
            if row[0] != keep:
                self.remove_file(row[0])
        self.respell(keep, path)
        return keep

    def _take_transcript(self, keep: int, other: int) -> None:
        """`other`의 받아쓴 글이 더 온전하면 `keep`으로 옮긴다."""
        if not self.has_transcripts():
            return

        def worth(file: int) -> tuple:
            """받아쓴 만큼(초, 비운 구간은 빼고)이 먼저다. 벡터가 잘못된 문장은 글로 다시 만들 수 있어 맨 나중에 본다."""
            row = self.transcript(file)
            if row is None:
                return ()
            odd, = self.db.execute(f"SELECT COUNT(*) FROM lines WHERE file = ? AND {ODD}", (file,)).fetchone()
            left_out = sum(stop - start for start, stop, *_ in self.gaps(file)) if self.has_gaps() else 0
            return row[1] - left_out, {"done": 3, "partial": 2, "failed": 1}.get(row[0], 0), len(self.lines(file)), -odd

        if worth(other) > worth(keep):
            self._erasing()
            self.drop_transcript(keep)
            for table in ("transcripts", "lines", *(["speech_gaps"] if self.has_gaps() else [])):
                self.db.execute(f"UPDATE {table} SET file = ? WHERE file = ?", (keep, other))

    def _filled(self) -> int:
        """접은 경로를 적는 열이 채워졌는가(pathkey.filled). 다른 연결이 채울 수 있어, 다 채워졌다고 나올 때까지는 그때마다 다시 본다."""
        if self._keyed != pathkey.ALL:
            self._keyed = pathkey.filled(self.db, "files")
        return self._keyed

    def ensure_odd_index(self) -> None:
        """벡터가 잘못된 행을 찾는 인덱스를 더한다. ensure_path_index와 같은 때에 부른다."""
        for table in ("segments", *(("lines",) if self.has_transcripts() else ())):
            self.db.execute(f"CREATE INDEX IF NOT EXISTS {table}_odd ON {table}(file) WHERE {ODD}")
        self.db.commit()

    def reread_odd(self) -> int:
        """벡터가 잘못된 파일을 다시 읽을 것으로 남긴다. 그 행의 단어로는 다시 읽기 전에도 찾는다."""
        files = self.db.execute(f"SELECT DISTINCT file FROM segments WHERE {ODD}").fetchall()
        if files:
            self.db.executemany("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", files)
            self.db.execute(f"UPDATE segments SET vec = NULL, modality = 'none' WHERE {ODD}")
            self.commit()
        return len(files)

    def files_with(self, vector: bytes) -> list[int]:
        """이 벡터를 적은 파일들. 믿을 수 없게 된 벡터를 찾을 때만 쓴다(전체를 훑는다)."""
        return [file for (file,) in self.db.execute("SELECT DISTINCT file FROM segments WHERE vec = ?", (vector,))]

    def forget_vector(self, file_id: int, vector: bytes) -> None:
        self.db.execute("UPDATE segments SET vec = NULL, modality = 'none' WHERE file = ? AND vec = ?", (file_id, vector))
        self.db.execute("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", (file_id,))

    def odd_lines(self) -> list[tuple[int, str, str]]:
        """벡터를 다시 만들 문장 (번호, 글, 파일의 경로). 받아쓴 글은 그대로 쓴다."""
        if not self.has_transcripts():
            return []
        # 차례는 여기서 맞춘다: SQL에 ORDER BY id를 쓰면 그런 행만 담은 인덱스(lines_odd)를 두고 모든 문장을 훑는다
        return sorted(self.db.execute(f"SELECT lines.id, text, path FROM lines JOIN files ON files.id = lines.file WHERE {ODD}").fetchall())

    def set_line_vector(self, line: int, vector: np.ndarray | None) -> None:
        self.db.execute("UPDATE lines SET vec = ? WHERE id = ?", (None if vector is None else np.asarray(vector, np.float16).tobytes(), line))

    def doubt_lines(self, vector: bytes) -> bool:
        """이 벡터를 적은 문장들을 다시 만들 것으로 남긴다. 그런 문장이 있었으면 참."""
        return self.db.execute("UPDATE lines SET vec = x'' WHERE vec = ?", (vector,)).rowcount > 0

    def ensure_erasing(self) -> None:
        """지우면 표시가 남게 한다(erase.watch). 이 버전 전에 만든 색인에도 더하고, ensure_path_index처럼 쓰는 쪽이 부른다."""
        erase.watch(self.db)
        self.db.commit()

    def ensure_transcripts(self) -> None:
        """받아쓴 문장을 담을 표를 더한다. 이미 있는 것은 그대로다. 한 트랜잭션이라 도중에 앱이 꺼져도 반쯤 생긴 표가 남지 않는다."""
        if self.has_transcripts():
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for statement in TRANSCRIPT_TABLES:
                self.db.execute(statement)
            erase.watch(self.db)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def has_transcripts(self) -> bool:
        """받아쓴 문장의 표가 있는가. 다른 연결이 더할 수 있어 없으면 그때마다 다시 본다."""
        if not self._transcripts:
            self._transcripts = self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'lines_fts'").fetchone() is not None
        return self._transcripts

    # meta

    def meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))
        self.db.commit()

    # files

    def files_under(self, root: str) -> dict[str, tuple[int, int, float, int]]:
        """root 아래 파일: path → (id, size, mtime, inode). 대소문자가 다르게 적힌 것도 모두 준다: 폴더 이름의 대소문자만 바뀌었을 수 있다.
        대소문자를 구별하는 폴더에서는 다른 폴더의 것도 섞이므로, 지우기 전에 확인한다(spelling.py)."""
        where, which = pathkey.under(root, keyed=self._filled())
        rows = self.db.execute(f"SELECT id, path, size, mtime, inode FROM files WHERE {where}", which)
        return {path: (id_, size, mtime, inode) for id_, path, size, mtime, inode in rows}

    def files_at(self, path: str) -> dict[str, tuple[int, int, float, int]]:
        """그 경로의 행들: path → (id, size, mtime, inode). 보통 하나이거나 없고, 준 그대로 적힌 것이 먼저다."""
        where, which = pathkey.same(path, keyed=self._filled())
        rows = self.db.execute(f"SELECT id, path, size, mtime, inode FROM files WHERE {where}", which).fetchall()
        if len(rows) > 1:
            rows.sort(key=lambda row: row[1] != pathkey.plain(path))
        return {at: (id_, size, mtime, inode) for id_, at, size, mtime, inode in rows}

    def file_at(self, path: str) -> tuple[str, tuple[int, int, float, int]] | None:
        """경로 하나의 행: (저장된 경로, (id, size, mtime, inode)). 감시가 바뀐 파일 하나만 맞출 때 쓴다."""
        return next(iter(self.files_at(path).items()), None)

    def upsert_file(self, path: str, kind: str, size: int, mtime: float, inode: int, device: int, old: int | None = -1) -> int:
        """새 파일이거나 바뀐 파일: 대기 상태로 두고 이름 구간만 남긴다. `old`: 그 파일의 행. 새 파일이면 None, 주지 않으면 경로로 찾는다."""
        path, inode, device = pathkey.plain(path), signed64(inode), signed64(device)
        if old == -1:
            there = self.file_at(path)
            old = there[1][0] if there and (there[0] == path or spelling.Spelling().apart(there[0], path) is not True) else None
        row = {"path": path, "kind": kind, "size": size, "mtime": mtime, "inode": inode, "device": device}
        if self._filled():
            row["path_key"] = pathkey.stored(path)
        if old is not None:
            self._delete_segments(old)
            self.db.execute(f"""UPDATE files SET {', '.join(f'{name} = ?' for name in row)}, state = 'pending', detail = NULL,
                                info = NULL, indexed_at = NULL WHERE id = ?""", (*row.values(), old))
            file_id = old
        else:
            # OR FAIL: 이 표에는 방아쇠가 있어(pathkey.ensure), 그냥 INSERT면 행마다 되돌릴 자리를 만드느라 세 배 느리다. 한 행이라 결과는 같다
            file_id = self.db.execute(f"INSERT OR FAIL INTO files({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
                                      list(row.values())).lastrowid
        self._add_name_row(file_id, path)
        return file_id

    def respell(self, file_id: int, path: str) -> None:
        """이름의 대소문자만 바뀐 파일: 적힌 경로와 이름만 지금 표기로 고친다. 읽은 내용은 그대로 둔다. 바로 그 표기의 행이 따로 있으면(대소문자를
        구별하는 폴더의 다른 파일) 아무것도 바꾸지 않는다."""
        path, names = pathkey.plain(path), "file = ? AND kind = 'name'"
        old = self.db.execute("SELECT path FROM files WHERE id = ?", (file_id,)).fetchone()[0]
        if old == path or self.db.execute("SELECT 1 FROM files WHERE path = ?", (path,)).fetchone():
            return
        keyed = ", path_key = ?" if self._filled() else ""
        self._erasing()
        self.db.execute(f"UPDATE files SET path = ?{keyed} WHERE id = ?", (path, *([pathkey.stored(path)] if keyed else []), file_id))
        self.db.execute(f"DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE {names})", (file_id,))
        self.db.execute(f"DELETE FROM segments WHERE {names}", (file_id,))
        self._add_name_row(file_id, path)

    def remove_file(self, file_id: int) -> None:
        self._delete_segments(file_id)
        self.db.execute("DELETE FROM files WHERE id = ?", (file_id,))

    def partial(self) -> list[tuple[int, str, str]]:
        """첫 단계만 읽은 긴 파일들 (원본 IndexStore.unfinished)."""
        order = "CASE kind WHEN 'pdf' THEN 0 ELSE 1 END"
        return self.db.execute(f"SELECT id, path, kind FROM files WHERE state = 'partial' ORDER BY {order}, path") \
            .fetchall()

    def info(self, file_id: int) -> dict:
        row = self.db.execute("SELECT info FROM files WHERE id = ?", (file_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] else {}

    def finish(self, file_id: int, state: str, detail: str | None = None, info: dict | None = None) -> None:
        self.db.execute("UPDATE files SET state=?, detail=?, info=?, indexed_at=? WHERE id=?",
                        (state, detail, json.dumps(info, ensure_ascii=False) if info else None, time.time(), file_id))

    # segments

    def add_segment(self, file_id: int, kind: str, modality: str, loc: float | None = None,
                    excerpt: str | None = None, text: str | None = None, vector: np.ndarray | None = None,
                    loc_end: float | None = None) -> int:
        blob = None
        if vector is not None:
            blob = np.asarray(vector, dtype=np.float16).tobytes()
        segment = self.db.execute(
            "INSERT INTO segments(file, kind, modality, loc, loc_end, excerpt, vec) VALUES(?, ?, ?, ?, ?, ?, ?)",
            (file_id, kind, modality if vector is not None else "none", loc, loc_end, excerpt, blob)).lastrowid
        if text:
            normalized = search_text.normalized(text)
            self.db.execute("INSERT INTO fts(rowid, name, body, original) VALUES(?, '', ?, ?)",
                            (segment, normalized, None if normalized == text else text))
        return segment

    def _add_name_row(self, file_id: int, path: str) -> None:
        segment = self.db.execute("INSERT INTO segments(file, kind, modality) VALUES(?, 'name', 'none')",
                                  (file_id,)).lastrowid
        p = Path(path)
        # 파일 이름은 name 열(가중치 3), 폴더 이름은 body 열(가중치 1)
        self.db.execute("INSERT INTO fts(rowid, name, body) VALUES(?, ?, ?)",
                        (segment, search_text.normalized(p.name), search_text.normalized(" ".join(p.parent.parts[-3:]))))

    def clear_content(self, file_id: int, first: int = 0, last: int | None = None) -> None:
        """이름 구간만 남기고 내용 구간을 지운다(커밋하지 않음: 다시 읽기와 한 트랜잭션). `first`, `last`: 나눠 읽는 파일에서 이번에
        새로 읽은 자리(쪽·청크 번호, 둘 다 포함). `last`가 없으면 끝까지."""
        where = "file = ? AND kind != 'name' AND (loc IS NULL OR loc >= ?)" + ("" if last is None else " AND loc <= ?")
        which = (file_id, first) if last is None else (file_id, first, last)
        if not self.db.execute(f"SELECT 1 FROM segments WHERE {where} LIMIT 1", which).fetchone():
            return
        self._erasing()
        self.db.execute(f"DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE {where})", which)
        self.db.execute(f"DELETE FROM segments WHERE {where}", which)

    def _erasing(self) -> None:
        """지우기 바로 앞에 부른다. 낱말까지 바로 지우려면 큰 색인에서 파일마다 0.1초가 걸린다(구간 9만 개, 900MB에서 잰 것).
        그래서 1분에 FINE개까지만 그렇게 하고, 넘으면 글과 벡터만 바로 지운다: 남은 낱말은 차례 없이 흩어져 있고 erase.wipe가 지운다.
        되돌린 트랜잭션에서는 설정도 되돌아가므로 지울 때마다 적는다."""
        now = time.monotonic()
        if now - self._fine[0] > 60:
            self._fine = [now, 0]
        self._fine[1] += 1
        fine = int(not self.bulk and self._fine[1] <= FINE)
        for table in ("fts", "lines_fts") if self.has_transcripts() else ("fts",):
            self.db.execute(f"INSERT INTO {table}({table}, rank) VALUES('secure-delete', ?)", (fine,))
        self.erased = True

    def empty_log(self) -> bool:
        """지운 것이 커밋된 뒤 -wal에 남지 않게 한다. 다른 연결이 읽는 중이면 False: 나중에 다시 부른다."""
        if self.erased and erase.empty_log(self.db):
            self.erased = False
        return not self.erased

    def _delete_segments(self, file_id: int) -> None:
        self._erasing()
        self.db.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE file = ?)", (file_id,))
        self.db.execute("DELETE FROM segments WHERE file = ?", (file_id,))
        self.drop_transcript(file_id)      # 파일이 바뀌었거나 색인에서 빠진다: 말한 내용도 함께

    # 받아쓴 문장

    def drop_transcript(self, file_id: int) -> None:
        if self.has_transcripts():
            self.db.execute("DELETE FROM lines WHERE file = ?", (file_id,))      # lines_fts는 방아쇠가 지운다
            self.db.execute("DELETE FROM transcripts WHERE file = ?", (file_id,))
        if self.has_gaps():
            self.db.execute("DELETE FROM speech_gaps WHERE file = ?", (file_id,))

    def begin_transcript(self, file_id: int, model: str, duration: float) -> None:
        self.drop_transcript(file_id)
        self.db.execute("""INSERT INTO transcripts(file, state, duration, model, size, mtime, inode)
                           SELECT id, 'partial', ?, ?, size, mtime, inode FROM files WHERE id = ?""",
                        (duration, model, file_id))

    def transcript(self, file_id: int) -> tuple[str, float, float] | None:
        """지금 그 파일의 (상태, 어디까지, 길이). 받아쓴 뒤 파일이 바뀌었으면 None."""
        if not self.has_transcripts():
            return None
        return self.db.execute(f"SELECT t.state, t.read_to, t.duration FROM {CURRENT_TRANSCRIPTS} WHERE t.file = ?",
                               (file_id,)).fetchone()

    def set_transcript(self, file_id: int, state: str, read_to: float, detail: str | None = None) -> None:
        self.db.execute("UPDATE transcripts SET state = ?, read_to = ?, detail = ? WHERE file = ?",
                        (state, read_to, detail, file_id))

    def add_line(self, file_id: int, start: float, stop: float, text: str, vector: np.ndarray | None) -> int:
        blob = None if vector is None else np.asarray(vector, dtype=np.float16).tobytes()
        line = self.db.execute("INSERT INTO lines(file, start, stop, text, vec) VALUES(?, ?, ?, ?, ?)",
                               (file_id, start, stop, text, blob)).lastrowid
        self.db.execute("INSERT INTO lines_fts(rowid, body) VALUES(?, ?)", (line, search_text.normalized(text)))
        return line

    def last_line(self, file_id: int) -> tuple[int, float, float, str, bool] | None:
        """가장 뒤의 문장 (번호, 시작, 끝, 글, 다음 조각의 말이 이어질 수 있는가). 이것을 적지 않던 버전의 색인이면 이어질 수 있다고 본다."""
        return self.db.execute("""SELECT l.id, l.start, l.stop, l.text, t.detail IS NOT 'closed' FROM lines l
                                  JOIN transcripts t ON t.file = l.file WHERE l.file = ? ORDER BY l.start DESC, l.id DESC LIMIT 1""",
                               (file_id,)).fetchone()

    def remove_line(self, line: int, lost: bool = False) -> None:
        """다음 조각과 이어 붙여 다시 넣으려고 뺀다. `lost`: 이어 붙인 것에 그 글이 없다: 지우는 것이므로 흔적도 정리한다."""
        if lost:
            self._erasing()
            self.db.execute("DELETE FROM meta WHERE key = ?", (erase.WIPED,))
        self.db.execute("DELETE FROM lines WHERE id = ?", (line,))

    def lines(self, file_id: int) -> list[tuple[float, float, str]]:
        """지금 그 파일에서 말한 문장들 (시각 순)."""
        if not self.has_transcripts():
            return []
        return self.db.execute(f"""SELECT l.start, l.stop, l.text FROM {CURRENT_TRANSCRIPTS}
                                   JOIN lines l ON l.file = t.file WHERE t.file = ? ORDER BY l.start, l.id""", (file_id,)).fetchall()

    def has_gaps(self) -> bool:
        """비운 구간의 표가 있는가. 다른 연결이 더할 수 있어 없으면 그때마다 다시 본다."""
        if not self._gaps:
            self._gaps = self.db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'speech_gaps'").fetchone() is not None
        return self._gaps

    def gaps(self, file_id: int) -> list[tuple[float, float, int, float]]:
        """받아쓰지 못하고 비운 구간 (시작, 끝, 해 본 횟수, 다시 할 때)."""
        return self.db.execute("SELECT start, stop, tries, after FROM speech_gaps WHERE file = ? ORDER BY start", (file_id,)).fetchall()

    def set_gap(self, file_id: int, start: float, stop: float, tries: int, after: float) -> None:
        self.db.execute("INSERT OR REPLACE INTO speech_gaps(file, start, stop, tries, after) VALUES(?, ?, ?, ?, ?)",
                        (file_id, start, stop, tries, after))

    def drop_gap(self, file_id: int, start: float) -> None:
        self.db.execute("DELETE FROM speech_gaps WHERE file = ? AND start = ?", (file_id, start))

    def commit(self) -> None:
        self.db.commit()

    # 통계

    def counts(self) -> dict:
        by_kind: dict = {}
        for kind, state, n in self.db.execute("SELECT kind, state, COUNT(*) FROM files GROUP BY kind, state"):
            by_kind.setdefault(kind, {})[state] = n
        segments, vectors = self.db.execute(
            "SELECT COUNT(*), COUNT(vec) FROM segments WHERE kind NOT IN ('name', 'around')").fetchone()
        return {"files": by_kind, "segments": segments, "vectors": vectors}
