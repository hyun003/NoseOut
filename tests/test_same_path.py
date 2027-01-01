"""대소문자만 다른 경로는 같은 파일이다: 영어 밖의 글자(É, 전각 영문, 키릴 문자)도 Windows와 같게 본다 (모델 없이)."""

import os
from pathlib import Path
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from noseout import names, ntfs, pathkey, scope, searcher, services, stats, transcripts, watcher  # noqa: E402
from noseout.indexer import Indexer  # noqa: E402
from noseout.narrowing import files as narrowed  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from noseout.when_what import TAKEN, Reading  # noqa: E402
from test_path_index import nocase_plans, uses_index  # noqa: E402

PAIRS = [("École", "école"), ("ＮＯＴＥ", "ｎｏｔｅ"), ("Папка", "папка"), ("ΣΟΦΙΑ", "σοφια")]


@pytest.fixture(scope="module")
def qt():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class CountingEmbedder:
    """몇 번 읽었는지 센다."""

    def __init__(self):
        self.asked = 0

    def embed_texts(self, texts):
        import numpy as np
        self.asked += len(texts)
        return np.ones((len(texts), 768), np.float32) / np.sqrt(768)


def rows(store) -> list[str]:
    return [path for (path,) in store.db.execute("SELECT path FROM files ORDER BY id")]


def listed(index) -> list[str]:
    return sorted(path for (path,) in index.db.execute("SELECT path FROM entries"))


def found(store, text: str) -> list[str]:
    return [hit.path for hit in searcher.Searcher(store).search(text, None)]


def as_before(db: sqlite3.Connection, table: str) -> None:
    """접은 경로를 적기 전 버전이 만든 표로 되돌린다."""
    for (sql,) in db.execute("SELECT 'DROP ' || type || ' ' || name FROM sqlite_master WHERE tbl_name = ? AND (name LIKE '%_key' OR name LIKE '%_unkeyed')",
                             (table,)).fetchall():
        db.execute(sql)
    for (_, column, *_rest) in db.execute(f"PRAGMA table_info({table})").fetchall():
        if column.endswith("_key"):
            db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
    db.commit()


# 무엇이 같은 이름인가

def test_same_names_as_windows(tmp_path):
    """실제로 만들어 본 파일과 같은 판단이어야 한다."""
    for upper, lower in [*PAIRS, ("ẞ", "ß"), ("ß", "ss"), ("İ", "i"), ("ſ", "s"), ("K", "k"), ("\U00010400", "\U00010428"), ("가", "각"), ("Ǆ", "ǆ")]:
        (tmp_path / f"{upper}.txt").write_text("x", encoding="utf-8")
        same = (tmp_path / f"{lower}.txt").exists()
        assert (pathkey.key(rf"C:\{upper}.txt") == pathkey.key(rf"C:\{lower}.txt")) is same, (upper, lower)
        assert scope.contains(rf"C:\{upper}", rf"C:\{lower}\a.txt") is same
        (tmp_path / f"{upper}.txt").unlink()


def test_only_such_paths_are_written_twice():
    """한글·한자·영어 경로는 적을 것이 없다: 색인이 커지지 않는다."""
    assert [pathkey.stored(path) for path in (r"C:\Data\A.txt", "C:\\자료\\보고서 (최종).hwp", r"D:\写真\東京.jpg", "C:\\음악\\😀.mp3")] == [""] * 4
    assert pathkey.stored(r"C:\École\A.TXT") == pathkey.stored(r"c:\école\a.txt") == r"c:\école\a.txt"


# 내용 색인

@pytest.mark.parametrize("before, after", PAIRS)
def test_renamed_and_edited_file_is_one_file(tmp_path, before, after):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    (root / f"{before}.txt").write_text("파란고래 옛 내용", encoding="utf-8")
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, CountingEmbedder())
        indexer.sync([root])
        (root / f"{before}.txt").rename(root / f"{after}.txt")
        (root / f"{after}.txt").write_text("검은산호 새 내용입니다", encoding="utf-8")
        report = indexer.sync([root])
        assert (report.added, report.changed, report.removed) == (0, 1, 0)
        assert rows(store) == [str(root / f"{after}.txt")]
        assert not found(store, "파란고래") and found(store, "검은산호") == [str(root / f"{after}.txt")]
        (root / f"{after}.txt").unlink()
        assert indexer.sync([root]).removed == 1 and not rows(store)


@pytest.mark.parametrize("before, after", [*PAIRS, ("Report", "REPORT")])
def test_renamed_folder_is_not_read_again(tmp_path, before, after):
    """폴더 이름의 대소문자만 바뀌면 경로만 고쳐 적는다."""
    root = (tmp_path / "data").resolve()
    (root / before).mkdir(parents=True)
    (root / before / "memo.txt").write_text("파란고래", encoding="utf-8")
    embedder = CountingEmbedder()
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, embedder)
        indexer.sync([root])
        read = embedder.asked
        (root / before).rename(root / after)
        report = indexer.sync_paths([root], [root / after])          # 자동 반영
        assert (report.added, report.changed, report.removed, report.unchanged) == (0, 0, 0, 1) and embedder.asked == read
        assert rows(store) == [str(root / after / "memo.txt")] == found(store, "파란고래") == found(store, "memo")
        (root / after / "memo.txt").unlink()
        indexer.sync_paths([root], [root / before / "memo.txt"])
        assert not rows(store)


def test_lookups_ignore_case_and_use_the_index(tmp_path):
    path = r"C:\École\Été\A.txt"
    with IndexStore(tmp_path / "index.sqlite") as store:
        file = store.upsert_file(path, "doc", 1, 1.0, 1, 1)
        store.finish(file, "done", info={"note": "일부만"})
        store.upsert_file(r"C:\École2\b.txt", "doc", 1, 1.0, 2, 1)
        store.commit()
        assert list(store.files_under(r"c:\école")) == [path] and len(store.files_under("c:\\")) == 2
        assert store.file_at(r"c:\ÉCOLE\été\a.TXT")[0] == path
        sent = []
        store.db.set_trace_callback(sent.append)
        store.file_at(r"c:\école\été\a.txt"), store.files_under(r"c:\école")
        store.db.set_trace_callback(None)
        plans = [step for sql in sent for (*_, step) in store.db.execute("EXPLAIN QUERY PLAN " + sql)]
        assert len(plans) == 2 and all(step.startswith("SEARCH") and "files_path_key" in step for step in plans), plans
        assert uses_index(nocase_plans(store.db, lambda: store.file_at("c:\\자료\\a.txt")))
        store.ensure_transcripts()
        store.begin_transcript(file, "m", 10)
        store.add_line(file, 0, 1, "말", None)
        store.commit()
    assert stats.unread_reason(tmp_path / "index.sqlite", r"C:\école\été\a.txt") == "일부만"
    assert transcripts.read(tmp_path / "index.sqlite", r"C:\école\été\a.txt")[0] == [(0, 1, "말")]


def test_watcher_knows_the_other_spelling(qt, tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.upsert_file(r"C:\École\a.txt", "doc", 1, 1.0, 1, 1)
        store.commit()
    watch = watcher.WatchService([], [], index=tmp_path / "index.sqlite")
    assert watch._known(r"C:\école\a.txt") and watch._known(r"C:\école") and not watch._known(r"C:\ecole")
    watch.shutdown()


def test_photo_dates_do_not_mix_different_names(tmp_path):
    """casefold는 straße와 strasse를 같게 접지만 Windows에서는 다른 파일이다."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        for number, (name, shot) in enumerate([("straße", "2026:01:05 10:00:00"), ("strasse", "2026:07:05 10:00:00")], 1):
            store.finish(store.upsert_file(rf"C:\{name}.jpg", "image", 1, 1.0, number, 1), "done", info={"shot": shot})
        store.commit()
        from datetime import datetime
        january = Reading("", "", "", datetime(2026, 1, 1).timestamp(), datetime(2026, 2, 1).timestamp(), by=TAKEN)
        assert narrowed(store, january, None, None) == {1}


# 이미 두 번 든 색인

def doubled(tmp_path) -> tuple[Path, Path]:
    """전 버전이 École.txt를 읽고, école.txt로 바뀐 것을 새 파일로 또 읽은 색인."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file, db = root / "école.txt", tmp_path / "index.sqlite"
    file.write_text("검은산호 새 내용입니다", encoding="utf-8")
    (root / "plain.txt").write_text("보통 파일", encoding="utf-8")
    with IndexStore(db) as store:
        Indexer(store, CountingEmbedder()).sync([root])
        as_before(store.db, "files")
        store._keyed = False
        now = store.file_at(str(file))[1]
        old = store.upsert_file(str(root / "École.txt"), "doc", 5, 1.0, now[3], 1)
        store.add_segment(old, "chunk", "none", text="파란고래 옛 내용")
        store.finish(old, "done")
        store.commit()
        assert len(rows(store)) == 3 and found(store, "파란고래")
    return root, db


def test_doubled_index_is_tidied_without_reading(tmp_path, qt):
    root, db = doubled(tmp_path)
    service = services.IndexService(db)
    service.tidy()            # 앱을 켤 때
    embedder = CountingEmbedder()
    with IndexStore(db) as store:
        assert sorted(rows(store)) == [str(root / "plain.txt"), str(root / "école.txt")]
        assert not found(store, "파란고래") and found(store, "검은산호")
        report = Indexer(store, embedder).sync([root])
        assert (report.unchanged, report.added, report.changed, report.removed, embedder.asked) == (2, 0, 0, 0, 0)


def test_older_version_can_use_the_index_in_between(tmp_path):
    """새 열을 모르는 앱이 넣은 행도 다음에 정리된다."""
    root, db = doubled(tmp_path)
    with IndexStore(db) as store:
        Indexer(store, CountingEmbedder())
        now = store.db.execute("SELECT size, mtime, inode, device FROM files WHERE path = ?", (str(root / "plain.txt"),)).fetchone()
        store.db.execute("INSERT INTO files(path, kind, size, mtime, inode, device) VALUES(?, 'doc', ?, ?, ?, ?)", (str(root / "ÉCOLE.txt"), *now))
        store.db.execute("INSERT INTO files(path, kind, size, mtime, inode, device) VALUES(?, 'doc', ?, ?, ?, ?)", (str(root / "Été.txt"), *now))
        store.commit()
        store.ensure_path_index()
        assert sorted(rows(store)) == sorted(str(root / name) for name in ("plain.txt", "école.txt", "Été.txt"))
        assert store.file_at(str(root / "ÉTÉ.TXT"))
        assert not pathkey.ensure(store.db, "files")           # 다시 살피지 않는다


# 이름 목록

def test_excluded_folder_in_another_spelling_is_gone_from_names(tmp_path):
    root = (tmp_path / "data").resolve()
    (root / "École").mkdir(parents=True)
    (root / "École" / "diary.txt").write_text("x", encoding="utf-8")
    (root / "public.txt").write_text("x", encoding="utf-8")
    other = str(root / "école")
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        for kinds in (None, {"doc"}):
            assert index.search("diary", kinds=kinds, roots=[str(root)])
            assert index.search("diary", kinds=kinds, roots=[other])
            assert not index.search("diary", kinds=kinds, roots=[str(root)], exclusions=[other])
            assert index.search("public", kinds=kinds, roots=[str(root)], exclusions=[other])
        index.set_scope([root], [other])
        assert listed(index) == [str(root / "public.txt")]
        index.set_scope([root], [])
        index.reveal(names.ScanReport())
        assert listed(index) == [str(root / "public.txt"), str(root / "École"), str(root / "École" / "diary.txt")]


@pytest.mark.parametrize("before, after", PAIRS)
def test_renamed_folder_is_listed_once(tmp_path, before, after):
    root = (tmp_path / "data").resolve()
    (root / before / "sub").mkdir(parents=True)
    (root / before / "sub" / "memo.txt").write_text("x", encoding="utf-8")
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        (root / before).rename(root / after)
        index.refresh_folders([str(root)], names.ScanReport())
        assert listed(index) == [str(root / after), str(root / after / "sub"), str(root / after / "sub" / "memo.txt")]
        (root / after / "sub" / "memo.txt").write_text("더 긴 글", encoding="utf-8")
        index.refresh_written([str(root / before / "sub" / "memo.txt")])
        assert index.search("memo")[0].size == len("더 긴 글".encode())
        index.scan([root / after], [])                             # 고른 폴더 자체가 바뀐 표기로
        index.scan([root / before], [])
        assert len(index.counts()["roots"]) == 1 and len(listed(index)) == 2


def test_names_from_the_file_table_follow_the_new_spelling(tmp_path):
    volume, root = "C:\\", "C:\\data"
    top = ntfs.ROOT_RECORD | 1 << 48

    def records(folder: str, file: str) -> list:
        return [ntfs.Record(100, top, 0, 0, 0x10, "data"), ntfs.Record(101, 100, 0, 0, 0x10, folder), ntfs.Record(102, 101, 0, 0, 0x20, file)]

    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index._root_usable = lambda *_: True
        index.roots = index.name_roots = [root]
        index.import_mft(volume, [root], [records("École", "Été.txt")], names.ScanReport(), listable=lambda path: True)
        first = index.db.execute("SELECT id FROM entries ORDER BY id").fetchall()
        report = names.ScanReport()
        index.import_mft(volume, [root], [records("école", "été.txt")], report, listable=lambda path: True)
        assert listed(index) == ["C:\\data\\école", "C:\\data\\école\\été.txt"]
        assert (report.added, report.removed) == (0, 0) and index.db.execute("SELECT id FROM entries ORDER BY id").fetchall() == first


def test_doubled_names_are_tidied(tmp_path):
    root = (tmp_path / "data").resolve()
    (root / "école").mkdir(parents=True)
    (root / "école" / "a.txt").write_text("x", encoding="utf-8")
    db = tmp_path / "names.sqlite"
    with names.NameIndex(db) as index:
        index.scan([root], [])
        as_before(index.db, "entries")
        as_before(index.db, "trouble")
        for path, parent, name in [(root / "École", root, "École"), (root / "École" / "a.txt", root / "École", "a.txt")]:
            index.db.execute("INSERT INTO entries(id, path, parent, name, is_dir, kind, name_fold, stem_fold, dir_fold) VALUES(-(SELECT COUNT(*) FROM entries), ?, ?, ?, 0, 'doc', 'a', 'a', '')",
                             (str(path), str(parent), name))
        index.db.commit()
        assert len(listed(index)) == 4
    with names.NameIndex(db) as index:
        assert listed(index) == [str(root / "école"), str(root / "école" / "a.txt")]
        assert index.scan([root], []).added == 0
