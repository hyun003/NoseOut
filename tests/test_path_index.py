"""대소문자를 가리지 않는 경로 조회가 DB 인덱스를 쓰는지: 실행 계획과, 이전 버전이 만든 색인에 더하기 (모델 없이)."""

import os
import sqlite3
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from noseout import watcher  # noqa: E402
from noseout.indexer import IncompatibleIndex, Indexer  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_review_fixes import LONG, FakeEmbedder, folder_with  # noqa: E402


def nocase_plans(db, run) -> list[str]:
    """`run`이 실제로 보낸 NOCASE 조회들의 실행 계획."""
    sent = []
    db.set_trace_callback(lambda sql: sent.append(sql) if "NOCASE" in sql and "FROM files" in sql else None)
    run()
    db.set_trace_callback(None)
    assert sent
    return [step for sql in sent for (*_, step) in db.execute("EXPLAIN QUERY PLAN " + sql)]


def uses_index(plans: list[str]) -> bool:
    steps = [p for p in plans if "files" in p]
    return bool(steps) and all(p.startswith("SEARCH") and "files_path_nocase" in p for p in steps)


def test_path_lookups_use_the_index(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.upsert_file(r"C:\Data\A.txt", "doc", 1, 1.0, 1, 1)
        store.commit()
        assert uses_index(nocase_plans(store.db, lambda: store.file_at(r"c:\data\a.TXT")))
        assert uses_index(nocase_plans(store.db, lambda: store.files_under(r"c:\data")))
        assert uses_index(nocase_plans(store.db, lambda: store.upsert_file(r"c:\DATA\a.txt", "doc", 1, 1.0, 1, 1)))
        assert store.file_at(r"C:\data\A.TXT") and len(store.files_under(r"C:\DATA")) == 1
        assert store.db.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1


def without_path_index(db: Path) -> None:
    """0.1.0이 만든 색인과 같은 모양으로 되돌린다."""
    with sqlite3.connect(db) as old:
        old.execute("DROP INDEX IF EXISTS files_path_nocase")
    old.close()


def path_index_exists(db: Path) -> bool:
    with sqlite3.connect(db) as check:
        found = check.execute("SELECT 1 FROM sqlite_master WHERE name = 'files_path_nocase'").fetchone()
    check.close()
    return found is not None


def test_existing_index_gets_the_path_index_without_reindexing(tmp_path):
    root = folder_with(tmp_path, {"one.txt": LONG, "two.txt": LONG})
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        Indexer(store, FakeEmbedder()).sync([root])
    without_path_index(db)
    with IndexStore(db) as store:
        before = store.db.execute("SELECT id, file, vec FROM segments ORDER BY id").fetchall()
        assert not path_index_exists(db)                     # 여는 것만으로는(검색 쪽) 바꾸지 않는다
        report = Indexer(store, FakeEmbedder()).sync([root])
        assert path_index_exists(db)
        assert report.unchanged == 2 and not report.results  # 다시 읽은 파일이 없다
        assert store.db.execute("SELECT id, file, vec FROM segments ORDER BY id").fetchall() == before
        assert uses_index(nocase_plans(store.db, lambda: store.file_at(str(root / "one.txt"))))


def test_incompatible_index_is_left_without_the_path_index(tmp_path):
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        Indexer(store, FakeEmbedder())
        store.set_meta("engine", "other-model")
    without_path_index(db)
    with IndexStore(db) as store, pytest.raises(IncompatibleIndex):
        Indexer(store, FakeEmbedder())
    assert not path_index_exists(db)


def test_watcher_lookup_uses_the_path_index(tmp_path):
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        store.upsert_file(r"C:\Data\A.txt", "doc", 1, 1.0, 1, 1)
        store.commit()
    watch = watcher.WatchService([], [], index=db)
    try:
        assert watch._known(r"c:\data\a.TXT") and watch._known(r"c:\DATA") and not watch._known(r"C:\dat")
        assert uses_index(nocase_plans(watch._readers[db], lambda: watch._known(r"C:\data\b.txt")))
    finally:
        for reader in watch._readers.values():
            reader.close()
