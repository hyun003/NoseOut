"""SQLite 색인 하나: 파일, 구간(벡터 768×float16), FTS5 키워드 색인. 원본 IndexStore.swift의 스키마를 따른다.
Windows에서는 inode/device 자리에 NTFS file ID와 볼륨 번호(os.stat의 st_ino, st_dev)를 넣는다."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path

import numpy as np

from . import pathkey, scope, search_text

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
CURRENT_TRANSCRIPTS = """transcripts t JOIN files f ON f.id = t.file AND f.size = t.size AND f.mtime = t.mtime
                         AND f.inode = t.inode"""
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
        self.db = sqlite3.connect(self.path)
        self._transcripts = self._keyed = self._gaps = False
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
            self._create()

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
                kind TEXT NOT NULL,       -- name | image | ocr | page | page_image | chunk | audio | frame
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
        self.db.commit()

    def ensure_path_index(self) -> None:
        """이 인덱스와 접은 경로(pathkey.py)가 생기기 전에 만든 색인에도 더한다(파일을 다시 읽지 않는다). 이미 있으면 아무것도 쓰지 않는다.
        여는 것만으로 색인을 바꾸지 않도록 생성자가 아니라 쓰는 쪽(Indexer)이 버전을 확인한 뒤에 부른다."""
        try:
            self.db.execute(PATH_INDEX)
            if pathkey.ensure(self.db, "files"):
                self._drop_doubles()
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def _drop_doubles(self) -> None:
        """대소문자만 다른 경로로 두 번 든 파일은 하나만 남긴다. 지금 디스크의 파일과 같은 것, 없으면 읽은 것 가운데 나중에 읽은 것."""
        for ids in pathkey.twice(self.db, "files"):
            rows = self.db.execute(f"""SELECT id, path, size, mtime, inode, state IN ('done', 'partial'), COALESCE(indexed_at, 0)
                                       FROM files WHERE id IN ({','.join('?' * len(ids))})""", ids).fetchall()
            try:
                now = os.stat(scope.long_path(rows[0][1]))
                now = (now.st_size, now.st_mtime, signed64(now.st_ino))
            except OSError:
                now = None
            keep = max(rows, key=lambda row: (row[2:5] == now, *row[5:], row[0]))
            for row in rows:
                if row is not keep:
                    self.remove_file(row[0])

    def _has_keys(self) -> bool:
        """접은 경로를 적는 열이 있는가. 다른 연결이 더할 수 있어 없으면 그때마다 다시 본다."""
        self._keyed = self._keyed or pathkey.has_keys(self.db, "files")
        return self._keyed

    def ensure_transcripts(self) -> None:
        """받아쓴 문장을 담을 표를 더한다. 이미 있는 것은 그대로다. 한 트랜잭션이라 도중에 앱이 꺼져도 반쯤 생긴 표가 남지 않는다."""
        if self.has_transcripts():
            return
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for statement in TRANSCRIPT_TABLES:
                self.db.execute(statement)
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
        """root 아래 파일: path → (id, size, mtime, inode)."""
        # Windows 경로는 대소문자를 가리지 않는다: 폴더 이름의 대소문자만 바뀌어도 기존 행을 찾는다.
        where, which = pathkey.under(root, keyed=self._has_keys())
        rows = self.db.execute(f"SELECT id, path, size, mtime, inode FROM files WHERE {where}", which)
        return {path: (id_, size, mtime, inode) for id_, path, size, mtime, inode in rows}

    def file_at(self, path: str) -> tuple[str, tuple[int, int, float, int]] | None:
        """경로 하나의 행: (저장된 경로, (id, size, mtime, inode)). 감시가 바뀐 파일 하나만 맞출 때 쓴다."""
        where, which = pathkey.same(path, keyed=self._has_keys())
        row = self.db.execute(f"SELECT id, path, size, mtime, inode FROM files WHERE {where}", which).fetchone()
        return (row[1], (row[0], row[2], row[3], row[4])) if row else None

    def upsert_file(self, path: str, kind: str, size: int, mtime: float, inode: int, device: int) -> int:
        """새 파일이거나 바뀐 파일: 대기 상태로 두고 이름 구간만 남긴다."""
        inode, device = signed64(inode), signed64(device)
        old = self.file_at(path)
        if old:
            file_id = old[1][0]
            self._delete_segments(file_id)
            self.db.execute("""UPDATE files SET path=?, kind=?, size=?, mtime=?, inode=?, device=?, state='pending',
                               detail=NULL, info=NULL, indexed_at=NULL WHERE id=?""",
                            (path, kind, size, mtime, inode, device, file_id))
        else:
            row = {"path": path, "kind": kind, "size": size, "mtime": mtime, "inode": inode, "device": device}
            if self._has_keys():
                row["path_key"] = pathkey.stored(path)
            file_id = self.db.execute(f"INSERT INTO files({', '.join(row)}) VALUES({', '.join('?' * len(row))})",
                                      list(row.values())).lastrowid
        self._add_name_row(file_id, path)
        return file_id

    def respell(self, file_id: int, path: str) -> None:
        """이름의 대소문자만 바뀐 파일: 경로만 고쳐 적는다. 단어 색인은 대소문자를 가리지 않는다."""
        self.db.execute("UPDATE OR IGNORE files SET path = ? WHERE id = ?", (path, file_id))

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
        self.db.execute(f"DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE {where})", which)
        self.db.execute(f"DELETE FROM segments WHERE {where}", which)

    def _delete_segments(self, file_id: int) -> None:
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

    def remove_line(self, line: int) -> None:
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
            "SELECT COUNT(*), COUNT(vec) FROM segments WHERE kind != 'name'").fetchone()
        return {"files": by_kind, "segments": segments, "vectors": vectors}
