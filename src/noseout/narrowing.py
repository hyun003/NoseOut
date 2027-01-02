"""알아들은 날짜와 종류(when_what.Reading)에 맞는 파일만 찾는다. 이름 목록(names.sqlite)과 내용 색인(index.sqlite)이 함께 쓴다.

여기서는 고르기만 한다. 쓴 말 그대로 찾은 것과 어떻게 묶어 보일지는 app.arranged가 정한다.

- 이름: 남은 말이 있으면 지금처럼 이름으로 찾되 범위 안에서, 없으면 해당하는 파일을 새것부터.
- 내용: 범위에 드는 파일의 번호만 골라 검색기의 allowed_files로 준다. 점수의 평균과 표준편차는 전체에서 구한 그대로라, 좁은 범위 안에서
  그나마 나은 것이 잘 맞는 것처럼 올라오지 않는다.
- 만들어진 날은 이름 목록에만, 촬영 날짜는 내용 색인에만 있어 서로의 파일을 읽기만 한다. 촬영 날짜를 모르는 사진과 영상은 고친 날로 본다."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from . import names, pathkey
from .store import IndexStore
from .when_what import CREATED, TAKEN, Reading, taken_at

LISTED = 200            # 날짜와 종류만 말했을 때 보일 수
# 이름의 확장자 (names.fold를 거친 소문자)
_EXTENSION = "replace(e.name_fold, rtrim(e.name_fold, replace(e.name_fold, '.', '')), '')"


def _taken(db: sqlite3.Connection) -> dict[str, float]:
    """촬영 날짜를 아는 사진: 경로 → 시각. "taken"은 전의 색인이 적은 것이다: 카메라가 적은 날이 대부분이라, 색인이 사진의 머리를 다시
    읽어 "shot"으로 옮겨 적기(Indexer._check_photo_dates) 전까지는 그것을 쓴다."""
    rows = db.execute("""SELECT path, coalesce(json_extract(info, '$.shot'), json_extract(info, '$.taken')) FROM files
                         WHERE kind IN ('image', 'screenshot') AND (info LIKE '%"shot"%' OR info LIKE '%"taken"%')""")
    now = time.time()
    return {path: when for path, text in rows if (when := taken_at(text, now)) is not None}


def find_names(index: names.NameIndex, reading: Reading, kinds: set[str] | None = None, roots: list[str] | None = None,
               exclusions: list[str] | None = None, content: Path | None = None, limit: int = names.DEFAULT_LIMIT) -> list[names.NameHit]:
    """`content`: 촬영 날짜를 읽을 내용 색인의 경로. 아직 없으면 고친 날로 찾는다."""
    if index.db is None and not index.ready() or not index.dated():
        return []
    words = list(dict.fromkeys(names.fold(reading.rest).split()))
    date = "e.created" if reading.by == CREATED else "e.mtime"
    if reading.by == TAKEN and content is not None and content.exists():
        with closing(sqlite3.connect(f"{content.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as db:
            taken = _taken(db)
        if taken:
            folded = {pathkey.key(path): when for path, when in taken.items()}
            index.db.create_function("noseout_taken", 2, lambda path, mtime: taken.get(path) or folded.get(pathkey.key(path), mtime))
            date = "noseout_taken(e.path, e.mtime)"
    where, params = ["e.is_dir = 0"], []
    if kinds is not None:
        where.append(f"e.kind IN ({','.join('?' * len(kinds))})")
        params += sorted(kinds)
    if reading.kind is not None:
        extensions = sorted(reading.kind.extensions)
        right = f"{_EXTENSION} IN ({','.join('?' * len(extensions))})"
        params += extensions
        if reading.kind.named:
            right = f"({right} OR instr(replace(replace(e.name_fold, ' ', ''), '_', ''), ?) > 0)"
            params.append(reading.kind.named)
        where.append(right)
        if reading.kind.shots is not None:
            where.append(f"e.kind {'=' if reading.kind.shots else '!='} 'screenshot'")
    if reading.dated:
        # SQLite는 적은 차례로 본다. 날짜의 비교는 종류보다 싸다. 촬영 날짜는 행마다 파이썬 함수를 불러 비싸므로, 그 사이에 고쳤거나
        # 찍은 것만 먼저 고른 뒤에 본다
        when, at = f"{date} BETWEEN ? AND ?", [reading.start, math.nextafter(reading.end, 0)]
        if date.startswith("noseout_taken"):
            # 경로는 적힌 그대로 준다: SQLite는 ASCII 밖의 대소문자를 접지 않는다
            there = [path for path, moment in taken.items() if reading.within(moment)]
            named, which = "e.path IN (SELECT value FROM json_each(?))", [json.dumps(there)]
            if other := [pathkey.key(path) for path in there if pathkey.stored(path)]:
                # 이름 목록에는 영어 밖의 글자가 다른 표기로 적혀 있을 수 있다. NOCASE는 그것을 접지 않는다
                named, which = f"{named} OR (e.path_key > '{pathkey.UNKNOWN}' AND e.path_key IN (SELECT value FROM json_each(?)))" if index.keyed() == pathkey.ALL \
                    else f"{named} OR noseout_key(e.path) IN (SELECT value FROM json_each(?))", [*which, json.dumps(other)]
            where = [f"(e.mtime BETWEEN ? AND ? OR {named})", *where, when]
            params = [*at, *which, *params, *at]
        else:
            where, params = [when, *where], at + params
    where += ["instr(s.f, ?) > 0"] * len(words)
    params += words
    if roots is not None:
        clauses, more = names.inside(roots, exclusions or [], index.keyed())
        where += clauses
        params += more
    if words:
        name = "substr(s.f, 1, instr(s.f, char(1)) - 1)"
        tier = f"CASE WHEN {' AND '.join([f'instr({name}, ?) > 0'] * len(words))} THEN 2 ELSE 3 END"
        order, head = "tier, instr(s.f, char(1)), e.id", words
    else:
        tier, order, head, limit = "2", f"{date} DESC, e.id", [], LISTED
    # CROSS JOIN: 단어가 있으면 좁은 표를 먼저 훑는다 (names.NameIndex.search와 같다)
    tables = "search s CROSS JOIN entries e ON e.id = s.id" if words else "entries e"
    rows = index.db.execute(f"""SELECT e.path, e.name, e.is_dir, e.kind, e.size, e.mtime, {tier} AS tier, {date}
                                FROM {tables} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT ?""", [*head, *params, limit]).fetchall()
    hits = index.hits(row[:7] for row in rows)
    for hit, row in zip(hits, rows):
        hit.listed, hit.date = True, row[7]
    return hits


def files(store: IndexStore, reading: Reading, allowed: set[int] | None, names_db: Path | None) -> set[int]:
    """내용 색인에서 날짜와 종류에 맞는 파일의 번호."""
    created = _created(names_db, reading) if reading.by == CREATED else set()
    taken = _taken(store.db) if reading.by == TAKEN else {}
    out = set()
    for file, path, mtime in store.db.execute("SELECT id, path, mtime FROM files"):
        if (allowed is not None and file not in allowed) or not reading.holds(os.path.basename(path)):
            continue
        if pathkey.key(path) in created if reading.by == CREATED else reading.within(taken.get(path, mtime)):
            out.add(file)
    return out


def _created(names_db: Path | None, reading: Reading) -> set[str]:
    """그 사이에 만들어진 파일의 경로(pathkey.key)."""
    if names_db is None or not names_db.exists():
        return set()
    with closing(names.NameIndex(names_db, readonly=True)) as index:
        if not index.ready() or not index.dated():
            return set()
        return {pathkey.key(path) for (path,) in index.db.execute(
            "SELECT path FROM entries WHERE is_dir = 0 AND created >= ? AND created < ?", (reading.start, reading.end))}

