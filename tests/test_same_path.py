"""대소문자만 다른 경로는 같은 파일이다: 영어 밖의 글자(É, 전각 영문, 키릴 문자)도 Windows와 같게 본다 (모델 없이)."""

import os
from pathlib import Path
import sqlite3

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from noseout import crawler, names, narrowing, ntfs, pathkey, scope, searcher, services, stats, transcripts, watcher  # noqa: E402
from noseout.indexer import Indexer  # noqa: E402
from noseout.narrowing import files as narrowed  # noqa: E402
from noseout.store import SPEECH_GAPS, IndexStore  # noqa: E402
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


def test_photo_dates_are_found_under_another_spelling(tmp_path):
    """내용 색인과 이름 목록에 표기가 다르게 적혀 있어도 찍은 날로 찾는다. 다른 파일의 날짜는 쓰지 않는다."""
    with IndexStore(tmp_path / "index.sqlite") as store, names.NameIndex(tmp_path / "names.sqlite") as index:
        for number, (name, shot) in enumerate([("École", "2026:01:05 10:00:00"), ("autre", "2026:07:05 10:00:00")], 1):
            store.finish(store.upsert_file(rf"C:\{name}.jpg", "image", 1, 1.0, number, 1), "done", info={"shot": shot})
        store.commit()
        for name in ("école", "autre"):
            index.db.execute("INSERT INTO entries(path, parent, name, is_dir, kind, mtime, created, name_fold, stem_fold, dir_fold, path_key) VALUES(?, 'C:\\', ?, 0, 'image', 1, 1, ?, ?, '', ?)",
                             (rf"C:\{name}.jpg", f"{name}.jpg", f"{name}.jpg", name, pathkey.stored(rf"C:\{name}.jpg")))
        index.db.commit()
        from datetime import datetime
        january = Reading("", "", "", datetime(2026, 1, 1).timestamp(), datetime(2026, 2, 1).timestamp(), by=TAKEN)
        for _ in range(2):
            assert [hit.name for hit in narrowing.find_names(index, january, content=tmp_path / "index.sqlite")] == ["école.jpg"]
            index._keyed = pathkey.NONE                              # 채워졌는지 모르는 목록
            index.db.execute("UPDATE entries SET path_key = '?'")
            index.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
            index.db.commit()


def test_results_of_different_files_are_not_merged(qt, tmp_path):
    """U+10400과 U+10428은 Windows에서 다른 이름이다."""
    from noseout import app
    from types import SimpleNamespace as Hit
    one, other = Hit(path="C:\\\U00010400.txt"), Hit(path="C:\\\U00010428.txt")
    assert app.merge([one, other], [other], True)[::2] == ([one], {app._key(other)})
    assert app.merge([Hit(path="C:\\École.txt")], [Hit(path="C:\\école.txt")], True)[0] == []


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
        store._keyed = pathkey.NONE
        now = store.file_at(str(file))[1]
        old = store.upsert_file(str(root / "École.txt"), "doc", 5, 1.0, now[3], 1, old=None)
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


def content(store, file=None) -> list:
    """읽어 둔 것 모두(이름 구간은 빼고): 종류, 자리, 글, 벡터의 바이트, 단어 색인의 글."""
    only = "" if file is None else f"AND s.file = {file}"
    out = list(store.db.execute(f"""SELECT s.kind, s.modality, s.loc, s.loc_end, s.excerpt, s.vec, f.body FROM segments s LEFT JOIN fts f ON f.rowid = s.id
                                    WHERE s.kind != 'name' {only} ORDER BY 1, 3, 4, 5"""))
    if store.has_transcripts():
        only = "" if file is None else f"AND l.file = {file}"
        out += store.db.execute(f"SELECT l.start, l.stop, l.text, l.vec, f.body FROM lines l JOIN lines_fts f ON f.rowid = l.id WHERE 1 {only} ORDER BY 1")
        out += store.db.execute(f"SELECT state, read_to, detail, model FROM transcripts {'' if file is None else f'WHERE file = {file}'}")
    if store.has_gaps():
        out += store.db.execute(f"SELECT start, stop, tries, after FROM speech_gaps {'' if file is None else f'WHERE file = {file}'} ORDER BY 1")
    return out


def video(store, path, state, scenes=0, sound=0, spoken=None, indexed=100.0, **about) -> int:
    """`path`의 영상을 읽은 행 하나. 벡터는 구간마다 다르다."""
    import numpy as np
    now = os.stat(path)
    file = store.upsert_file(str(about.pop("spelled", path)), "video", now.st_size, now.st_mtime, now.st_ino, now.st_dev, old=None)
    chance = np.random.default_rng(scenes)          # 같은 만큼 읽었으면 벡터도 같다
    for at in range(scenes):
        store.add_segment(file, "frame", "image", loc=at * 3.0, loc_end=at * 3.0 + 3, vector=chance.random(768))
    for at in range(sound):
        store.add_segment(file, "audio", "audio", loc=at * 25.0, loc_end=at * 25.0 + 30, vector=chance.random(768))
    store.finish(file, state, info={"duration": "60.0", "frames": str(scenes), "sound_windows": str(sound), **about})
    if state == "pending":
        store.db.execute("UPDATE files SET info = NULL WHERE id = ?", (file,))
    store.db.execute("UPDATE files SET indexed_at = ? WHERE id = ?", (indexed, file))
    if spoken:
        store.begin_transcript(file, "m", 60.0)
        for at, text in enumerate(spoken):
            store.add_line(file, at * 5.0, at * 5.0 + 4, text, chance.random(768))
        store.set_transcript(file, "done", 60.0, "left out 1 parts")
        store.db.execute(SPEECH_GAPS)
        store.set_gap(file, 20.0, 40.0, 1, 5.0)
    return file


SPOKEN = ["얼룩말 이야기입니다.", "두 번째 문장입니다."]
WHOLE = dict(state="done", scenes=4, sound=3, spoken=SPOKEN)
OTHERS = {
    "no transcript": dict(state="done", scenes=4, sound=3),
    "reading": dict(state="partial", scenes=1),
    "not read": dict(state="pending"),
    "failed": dict(state="failed"),
    "to be read again": dict(state="pending", scenes=4, sound=3),
}


@pytest.mark.parametrize("whole_first", [True, False])
@pytest.mark.parametrize("other", OTHERS)
def test_the_more_complete_side_of_a_double_is_kept(tmp_path, other, whole_first):
    """한 파일이 두 번 들었으면, 나중 것이 덜 읽은 것이어도 읽어 둔 것은 하나도 없어지지 않는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    sides = [(WHOLE, root / "École.mp4"), (OTHERS[other], file)][::1 if whole_first else -1]
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, CountingEmbedder())
        store.ensure_transcripts()
        made = [video(store, file, **side, spelled=spelled, indexed=100.0 + at) for at, (side, spelled) in enumerate(sides)]
        before = content(store, made[sides.index((WHOLE, root / "École.mp4"))])
        as_before(store.db, "files")
        store.commit()
    embedder = CountingEmbedder()
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, embedder)
        assert content(store) == before and rows(store) == [str(file)]       # 지금의 표기로 남는다
        assert found(store, "얼룩말") or store.db.execute("SELECT 1 FROM lines_fts WHERE lines_fts MATCH '얼룩말'").fetchone()
        report = indexer.sync([root])
        assert (report.unchanged, report.planned) == (1, 0) and rows(store) == [str(file)]
        assert store.db.execute("SELECT state FROM files").fetchone() == ("done",) and content(store) == before
        assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_each_kind_of_content_is_taken_from_the_side_that_has_it(tmp_path):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        store.ensure_transcripts()
        video(store, file, "done", sound=3, spoken=SPOKEN, spelled=root / "École.mp4", frames="0")
        video(store, file, "done", scenes=4, indexed=200.0)
        before = content(store)
        assert len(before) == 4 + 3 + 2 + 1 + 1
        store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
        store.ensure_path_index()
        assert content(store) == before and len(rows(store)) == 1
        about = store.info(store.file_at(str(file))[1][0])
        assert (about["frames"], about["sound_windows"]) == ("4", "3")


def joined(store) -> int:
    """두 번 든 것을 정리한 뒤의 그 행. 지운 것의 낱말과 문장이 남지 않았는지도 본다."""
    store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
    store.ensure_path_index()
    (file,), = store.db.execute("SELECT id FROM files").fetchall()
    for table, rows_of in (("fts", "segments"), ("lines_fts", "lines")):
        if rows_of == "segments" or store.has_transcripts():
            assert store.db.execute(f"SELECT COUNT(*) FROM {table} WHERE rowid NOT IN (SELECT id FROM {rows_of})").fetchone() == (0,)
    assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []
    return file


def of_kind(store, file: int, *kinds: str) -> list:
    """그 종류의 구간 모두: 번호, 자리, 글, 벡터의 바이트, 단어 색인의 글."""
    return store.db.execute(f"""SELECT s.id, s.kind, s.loc, s.loc_end, s.excerpt, s.vec, f.body FROM segments s LEFT JOIN fts f ON f.rowid = s.id
                                WHERE s.file = ? AND s.kind IN ({','.join('?' * len(kinds))}) ORDER BY s.id""", (file, *kinds)).fetchall()


@pytest.mark.parametrize("other", ["done", "partial", "failed", "pending"])
@pytest.mark.parametrize("state", ["done", "partial", "failed"])
def test_scenes_and_sound_are_compared_one_by_one(tmp_path, state, other):
    """장면은 한쪽이, 소리는 다른 쪽이 더 많다. 종류마다 많은 쪽을 통째로 남기고 섞지 않는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    for at, (one, two) in enumerate([((4, 1), (1, 5)), ((1, 5), (4, 1)), ((4, 5), (1, 1)), ((1, 1), (4, 5)), ((4, 2), (3, 2)), ((0, 2), (3, 0))]):
        for first in (0, 1):
            with IndexStore(tmp_path / f"{at}{first}.sqlite") as store:
                store.ensure_path_index()
                sides = [(one, state, root / "École.mp4"), (two, other, file)][::1 if first else -1]
                ids = [video(store, file, now, *counts, spelled=spelled, indexed=100.0 + n) for n, (counts, now, spelled) in enumerate(sides)]
                had = [[of_kind(store, id_, kind) for id_ in ids] for kind in ("frame", "audio")]
                left, unsure = joined(store), False
                for kind, both in zip(("frame", "audio"), had):
                    most = max(map(len, both))
                    assert of_kind(store, left, kind) in [one for one in both if len(one) == most], (one, two, first, kind)
                    unsure = unsure or all(now != "done" for one, (_, now, _) in zip(both, sides) if len(one) == most)
                if "done" in (state, other):          # 다 읽지 않은 쪽의 것이 더 많았으면 어느 쪽이 온전한지 모른다: 지금 파일로 다시 읽는다
                    assert store.db.execute("SELECT state FROM files").fetchone() == ("pending" if unsure else "done",), (one, two, first)
                if state == other == "done":
                    assert [store.info(left)[name] for name in ("frames", "sound_windows")] == [str(max(map(len, both))) for both in had]


@pytest.mark.parametrize("state, detail", [("partial", None), ("done", "kept previous index, re-reading failed: x")])
def test_what_cannot_be_told_complete_is_read_again(tmp_path, monkeypatch, state, detail):
    """다 읽은 행보다 읽다 만 행의 장면이 더 많다. 많은 쪽을 두고, 다음 색인이 지금 파일을 다시 읽는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, CountingEmbedder())
        store.ensure_transcripts()
        video(store, file, "done", 1, 5, spoken=SPOKEN, spelled=root / "École.mp4")
        other = video(store, file, state, 4, 1)
        store.db.execute("UPDATE files SET detail = ? WHERE id = ?", (detail, other))
        left = joined(store)
        said = store.lines(left), store.gaps(left)
        assert len(of_kind(store, left, "frame")) == 4 and len(of_kind(store, left, "audio")) == 5 and len(said[0]) == 2 and len(said[1]) == 1

        def read(self, file_id, source, *_):
            self.store.clear_content(file_id)
            for at in range(2):
                self.store.add_segment(file_id, "frame", "none", loc=at * 3.0)
            self.store.finish(file_id, "done", info={"frames": "2", "sound_windows": "1", "duration": "60.0"})
            return "done"

        monkeypatch.setattr(Indexer, "_content", read)
        assert indexer.sync([root]).planned == 1 and indexer.sync([root]).planned == 0
        assert len(of_kind(store, left, "frame")) == 2 and (store.lines(left), store.gaps(left)) == said


@pytest.mark.parametrize("more_first", [True, False])
@pytest.mark.parametrize("kind, block", [("pdf", "page"), ("doc", "chunk"), ("code", "lines")])
def test_the_side_with_more_text_is_kept_whole(tmp_path, kind, block, more_first):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.txt"
    file.write_text("x", encoding="utf-8")
    now = os.stat(file)
    sides = [("많은쪽", 5), ("적은쪽", 2)][::1 if more_first else -1]
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        ids = {}
        for (word, count), spelled in zip(sides, (root / "École.txt", file)):
            ids[word] = made = store.upsert_file(str(spelled), kind, now.st_size, now.st_mtime, now.st_ino, now.st_dev, old=None)
            for at in range(count):
                store.add_segment(made, block, "text", loc=at + 1, excerpt=word, text=f"{word} {at}", vector=[at + count] * 768)
            store.finish(made, "done")
        want = of_kind(store, ids["많은쪽"], block)
        assert of_kind(store, joined(store), block) == want
        assert found(store, "많은쪽") and not found(store, "적은쪽")


@pytest.mark.parametrize("read_first", [True, False])
@pytest.mark.parametrize("kind", ["screenshot", "pdf"])
def test_letters_read_from_a_picture_are_kept(tmp_path, kind, read_first):
    """한쪽은 글자 인식기가 준비되지 않아 그림만 읽었다. 글자를 읽은 쪽을 남기고, 다시 읽으라는 표시는 남기지 않는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.png"
    file.write_bytes(b"x")
    now = os.stat(file)
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        for at, (letters, spelled) in enumerate([(read_first, root / "École.png"), (not read_first, file)]):
            made = store.upsert_file(str(spelled), kind, now.st_size, now.st_mtime, now.st_ino, now.st_dev, old=None)
            for page in (1, 2) if kind == "pdf" else (None,):
                text = "파란고래" if letters else None
                store.add_segment(made, "page_image" if page else "image", "image", loc=page, text=text if page else None, vector=[1.0] * 768)
                if letters and not page:
                    store.add_segment(made, "ocr", "text", text=text)
            store.finish(made, "done", info=({"ocr_chars": "4"} if kind == "screenshot" else {"pages": "2"}) if letters else {"ocr": "not ready"})
            store.db.execute("UPDATE files SET indexed_at = ? WHERE id = ?", (100.0 + at, made))
        left = joined(store)
        assert found(store, "파란고래") == [str(file)] and "ocr" not in store.info(left)
        assert len(of_kind(store, left, "image", "page_image")) == (2 if kind == "pdf" else 1)
        assert store.db.execute("SELECT state FROM files").fetchone() == ("done",)


@pytest.mark.parametrize("more_first", [True, False])
@pytest.mark.parametrize("more, less", [
    (("done", 60.0, []), ("partial", 30.0, [])),
    (("done", 60.0, []), ("done", 60.0, [(20.0, 40.0)])),
    (("done", 60.0, [(0.0, 5.0), (20.0, 25.0)]), ("done", 60.0, [(20.0, 50.0)])),
    (("partial", 50.0, []), ("failed", 10.0, [(5.0, 10.0)])),
    (("failed", 50.0, [(45.0, 50.0)]), ("partial", 10.0, [])),
    (("done", 60.0, []), ("skipped", 0.0, []))])
def test_what_was_said_is_taken_from_the_side_that_heard_more(tmp_path, more, less, more_first):
    """받아쓴 글은 문장, 단어 색인, 다시 받아쓸 구간까지 한쪽의 것이다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        store.ensure_transcripts()
        store.db.execute(SPEECH_GAPS)
        for side, spelled in zip([more, less][::1 if more_first else -1], (root / "École.mp4", file)):
            made, (state, read_to, gaps) = video(store, file, "done", 2, 2, spelled=spelled), side
            store.begin_transcript(made, "m", 60.0)
            for at in range(3):
                store.add_line(made, at * 3.0, at * 3.0 + 2, "많은쪽" if side is more else "적은쪽", [1.0] * 768)
            for start, stop in gaps:
                store.set_gap(made, start, stop, 1, 5.0)
            store.set_transcript(made, state, read_to)
        left = joined(store)
        assert store.transcript(left)[:2] == more[:2] and [gap[:2] for gap in store.gaps(left)] == more[2]
        assert [text for *_, text in store.lines(left)] == ["많은쪽"] * 3
        assert store.db.execute("SELECT COUNT(*) FROM lines").fetchone() == (3,) == store.db.execute("SELECT COUNT(*) FROM lines_fts").fetchone()
        assert store.db.execute("SELECT COUNT(*) FROM speech_gaps").fetchone() == (len(more[2]),)


def test_three_rows_of_one_file(tmp_path):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "éÉcole.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        ids = [video(store, file, "done", *counts, spelled=root / name) for counts, name in (((2, 9), "ÉÉcole.mp4"), ((7, 1), "ééCOLE.mp4"), ((3, 3), "éÉcole.mp4"))]
        want = of_kind(store, ids[1], "frame") + of_kind(store, ids[0], "audio")
        left = joined(store)
        assert of_kind(store, left, "frame") + of_kind(store, left, "audio") == want
        assert store.info(left)["frames"] == "7" and store.info(left)["sound_windows"] == "9"


def test_rows_of_different_times_are_not_joined_when_the_file_cannot_be_seen(tmp_path, monkeypatch):
    """어느 행이 지금 파일의 것인지 알 수 없으면 둘 다 둔다. 볼 수 있게 되면 그때 지금 것을 남긴다."""
    from noseout import store as stores
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        old = video(store, file, "done", 9, 3, spelled=root / "École.mp4", indexed=900.0)
        store.db.execute("UPDATE files SET size = 1 WHERE id = ?", (old,))
        now = video(store, file, "done", 2)
        before, real = content(store), os.stat
        with monkeypatch.context() as patch:
            patch.setattr(stores.os, "stat", lambda path, *args, **more: (_ for _ in ()).throw(PermissionError()) if "cole.mp4" in str(path) else real(path, *args, **more))
            assert store.join([old, now], str(file)) == now and len(rows(store)) == 2 and content(store) == before
        want = content(store, now)
        assert joined(store) == now and content(store) == want


def test_a_double_of_an_older_version_of_the_file_is_not_mixed_in(tmp_path):
    """파일이 바뀌기 전에 읽은 장면을 지금의 파일에 붙이지 않는다."""
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        old = video(store, file, "done", scenes=9, sound=3, spelled=root / "École.mp4", indexed=900.0)
        store.db.execute("UPDATE files SET size = 1 WHERE id = ?", (old,))
        now = video(store, file, "done", scenes=2)
        before = content(store, now)
        store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
        store.ensure_path_index()
        assert content(store) == before


def test_tidying_that_fails_midway_changes_nothing(tmp_path, monkeypatch):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        store.ensure_path_index()
        store.ensure_transcripts()
        video(store, file, **WHOLE, spelled=root / "École.mp4")
        video(store, file, "partial", scenes=1)
        store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
        store.commit()
        before = list(store.db.iterdump())
        monkeypatch.setattr(store, "remove_file", lambda file: (_ for _ in ()).throw(sqlite3.OperationalError("database or disk is full")))
        with pytest.raises(sqlite3.OperationalError):
            store.ensure_path_index()
        assert list(store.db.iterdump()) == before
        monkeypatch.undo()
        store.ensure_path_index()
        assert len(rows(store)) == 1 and len(content(store)) == 4 + 3 + 2 + 1 + 1


def test_doubles_on_a_missing_drive_wait_until_it_is_back(tmp_path):
    """지금 볼 수 없는 드라이브의 것은 합치지도 지우지도 않는다. 다시 보이면 그때 합친다."""
    root, away = (tmp_path / "data").resolve(), tmp_path / "away"
    root.mkdir()
    file = root / "école.mp4"
    file.write_bytes(b"video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, CountingEmbedder())
        store.ensure_transcripts()
        whole = video(store, file, **WHOLE, spelled=root / "École.mp4")
        before = content(store, whole)
        video(store, file, "partial", scenes=1)
        store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
        root.rename(away)
        store.ensure_path_index()
        assert len(rows(store)) == 2
        away.rename(root)
        embedder = CountingEmbedder()
        report = Indexer(store, embedder).sync([root])
        assert (report.unchanged, report.planned) == (1, 0) and rows(store) == [str(file)] and content(store) == before


# 여러 가지로 적은 한 경로

def spelled(path: Path) -> list[str]:
    return [str(path), str(path).replace("\\", "/"), "\\\\?\\" + str(path), "//?/" + str(path).replace("\\", "/"), str(path).swapcase()]


def test_plain_spelling():
    for odd, plain in [("C:/a/b.txt", r"C:\a\b.txt"), (r"\\?\C:\a\b.txt", r"C:\a\b.txt"), ("//?/C:/a", r"C:\a"), (r"\\?\UNC\pc\share\a", r"\\pc\share\a"),
                       (r"\\?\unc\pc\share", r"\\pc\share"), ("//pc/share/a", r"\\pc\share\a"), ("\\\\?\\C:\\", "C:\\")]:
        assert pathkey.plain(odd) == plain and pathkey.key(odd) == pathkey.key(plain)
    for other in (r"\\?\C:\a\b.", "\\\\?\\C:\\a\\b ", r"\\?\C:\a\..\b", r"\\?\Volume{0-1}\a"):           # 떼면 다른 곳이 된다
        assert pathkey.plain(other) == other


@pytest.mark.parametrize("name", ["Ab", "École", "자료"])
def test_every_spelling_of_a_folder_is_the_same_folder(tmp_path, name):
    """고른 폴더, 제외, 코드, 직접 부르는 SQL이 모두 같은 곳으로 본다. 이름이 비슷한 옆 폴더는 남는다."""
    root = (tmp_path / "data").resolve()
    for folder in (name, name + "c"):
        (root / folder).mkdir(parents=True)
        (root / folder / "memo.txt").write_text("파란고래", encoding="utf-8")
        (root / folder / "code.py").write_text("x = 1", encoding="utf-8")
    (root / "top.txt").write_text("위", encoding="utf-8")
    inside, beside = str(root / name / "memo.txt"), str(root / (name + "c") / "memo.txt")
    with IndexStore(tmp_path / "index.sqlite") as store, names.NameIndex(tmp_path / "names.sqlite") as index:
        indexer = Indexer(store, CountingEmbedder())
        for one in spelled(root)[:4]:
            report = indexer.sync([one])
            assert (report.added, report.removed) == ((3, 0) if one == str(root) else (0, 0)), one
            index.scan([one], [])
            assert {inside, beside} <= set(listed(index)) and len(listed(index)) == 7 and len(index.counts()["roots"]) == 1
        for one in spelled(root / name):
            assert list(store.files_under(one)) == [inside] and scope.contains(one, inside) and not scope.contains(one, beside)
            assert not any(name + "\\" in f.path for code in (False, True) for f in crawler.crawl([root], [one], code=code).files)
            for kinds in (None, {"doc"}):
                assert [hit.path for hit in index.search("memo", kinds=kinds, roots=[str(root)], exclusions=[one])] == [beside]
                assert [hit.path for hit in index.search("memo", kinds=kinds, roots=[one])] == [inside]
            before = len(rows(store))
            assert indexer.sync_paths([root], [one]).removed == 0 and len(rows(store)) == before
            index.set_scope([root], [one])
            assert inside not in listed(index) and beside in listed(index)
            index.scan([root], [])
        for one in spelled(Path(inside)):
            assert store.file_at(one)[0] == inside
            assert store.upsert_file(one, "doc", 1, 1.0, 1, 1) == store.file_at(inside)[1][0]
            assert len(rows(store)) == 3 and indexer.sync_files([one]).removed == 0
            store.respell(store.file_at(one)[1][0], inside)


def test_an_index_with_such_paths_is_tidied(tmp_path):
    root = (tmp_path / "data").resolve()
    root.mkdir()
    for name in ("one.txt", "two.txt"):
        (root / name).write_text("파란고래", encoding="utf-8")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, CountingEmbedder()).sync([root])
        store.db.execute("UPDATE files SET path = ? WHERE path = ?", ("\\\\?\\" + str(root / "one.txt"), str(root / "one.txt")))
        now = store.db.execute("SELECT size, mtime, inode, device FROM files WHERE path = ?", (str(root / "two.txt"),)).fetchone()
        store.db.execute("INSERT INTO files(path, kind, size, mtime, inode, device) VALUES(?, 'doc', ?, ?, ?, ?)", (str(root / "two.txt").replace("\\", "/"), *now))
        before = content(store)
        store.db.execute("DELETE FROM meta WHERE key LIKE 'path_keys.%'")
        store.ensure_path_index()
        assert sorted(rows(store)) == [str(root / "one.txt"), str(root / "two.txt")] and content(store) == before
        assert Indexer(store, CountingEmbedder()).sync([root]).unchanged == 2


# 아직 채우지 못한 행

@pytest.mark.parametrize("keys", ["none", "older version wrote"])
def test_rows_without_keys_are_compared_one_by_one(tmp_path, qt, keys):
    """예전 버전이 쓴 뒤, 채우다 멈춘 뒤, 디스크가 가득 차 채우지 못한 동안: 정리하기 전에 읽어도 답이 틀리지 않는다."""
    root = r"C:\data"
    inside, beside = root + r"\École\aB\private.txt", root + r"\École\aBc\public.txt"
    with IndexStore(tmp_path / "index.sqlite") as store, names.NameIndex(tmp_path / "names.sqlite") as index:
        store.ensure_path_index()
        store.ensure_transcripts()
        index.roots = index.name_roots = [root]
        if keys == "none":
            as_before(store.db, "files"), as_before(index.db, "entries")
        for path in (inside, beside):
            store.db.execute("INSERT INTO files(path, kind, size, mtime, inode, device, state, info) VALUES(?, 'doc', 1, 1, 1, 1, 'done', '{\"note\": \"일부만\"}')", (path,))
            store.begin_transcript(store.db.execute("SELECT MAX(id) FROM files").fetchone()[0], "m", 1)
            store.add_line(store.db.execute("SELECT MAX(id) FROM files").fetchone()[0], 0, 1, "말", None)
            index.db.execute("INSERT INTO entries(path, parent, name, is_dir, kind, name_fold, stem_fold, dir_fold) VALUES(?, ?, ?, 0, 'doc', ?, ?, '')",
                             (path, os.path.dirname(path), *[os.path.basename(path)] * 2, os.path.basename(path)[:-4]))
        store.commit(), index.db.commit()
        other = root + r"\école\AB"
        assert store.file_at(other + r"\PRIVATE.txt")[0] == inside and list(store.files_under(other)) == [inside]
        assert stats.unread_reason(tmp_path / "index.sqlite", other + r"\private.txt") == "일부만"
        assert transcripts.read(tmp_path / "index.sqlite", other + r"\private.txt")[0] == [(0, 1, "말")]
        watch = watcher.WatchService([], [], index=tmp_path / "index.sqlite")
        assert watch._known(other) and not watch._known(root + r"\école\zz")
        watch.shutdown()
        with names.NameIndex(tmp_path / "names.sqlite", readonly=True) as reader:
            assert reader.ready()
            for kinds in (None, {"doc"}):
                assert [hit.path for hit in reader.search("txt", kinds=kinds, roots=[root], exclusions=[other])] == [beside]
                assert [hit.path for hit in reader.search("txt", kinds=kinds, roots=[other])] == [inside]
            hits = narrowing.find_names(reader, Reading("", "", "", 0.0, 2.0), roots=[root], exclusions=[other])
            assert [hit.path for hit in hits] == []                                       # 날짜가 없는 행이다. 조건이 오류 없이 돌아간다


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


@pytest.mark.parametrize("before, after", [*PAIRS, ("Report", "REPORT")])
@pytest.mark.parametrize("inner", ["search", "code", "name"])
@pytest.mark.parametrize("outer_first", [True, False])
def test_a_folder_chosen_inside_another_keeps_its_names_when_respelled(tmp_path, monkeypatch, before, after, inner, outer_first):
    """이름만 보는 폴더 안에 따로 고른 폴더가 있고 그 표기가 바뀌었다. 어느 쪽을 먼저 걷든 한 번에 맞는다."""
    outer = (tmp_path / "outer").resolve()
    (outer / before / "sub").mkdir(parents=True)
    for folder in (outer, outer / before, outer / before / "sub"):
        (folder / "memo.txt").write_text("x", encoding="utf-8")
    options = {"code_roots": [outer / before]} if inner == "code" else {}
    roots, name_roots = [outer / before] if inner == "search" else [], [outer, *([outer / before] if inner == "name" else [])]
    if outer_first:
        real, chosen = names._outer, [scope.key(path) for path in roots + options.get("code_roots", [])]
        monkeypatch.setattr(names, "_outer", lambda paths: [str(outer)] if chosen and [scope.key(path) for path in paths] == chosen else real(paths))
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan(roots, [], name_roots=name_roots, **options)
        ids = {id_ for (id_,) in index.db.execute("SELECT id FROM entries")}
        (outer / before).rename(outer / after)
        report = index.scan(roots, [], name_roots=name_roots, **options)
        there = sorted(str(path) for path in outer.rglob("*"))
        assert listed(index) == there and report.removed == 0
        assert {id_ for (id_,) in index.db.execute("SELECT id FROM entries")} == ids
        assert len(index.search("memo")) == 3 and index.db.execute("SELECT COUNT(*) FROM search").fetchone()[0] == len(there)
        (outer / after).rename(outer / before)
        index.scan(roots, [], name_roots=name_roots, only=[str(outer)], **options)              # 안쪽은 변경 기록으로 맞춘다
        assert listed(index) == sorted(str(path) for path in outer.rglob("*"))


@pytest.mark.parametrize("before, after", [*PAIRS, ("Report", "REPORT")])
def test_a_chosen_folder_takes_its_new_spelling(tmp_path, before, after):
    """고른 폴더 자체의 이름이 바뀌었다는 알림만 와도 결과는 새 표기다."""
    root = (tmp_path / before).resolve()
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "memo.txt").write_text("x", encoding="utf-8")
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        root.rename(tmp_path / after)
        report = names.ScanReport()
        index.refresh_folders([], report, whole=[str(root)])
        now = str(tmp_path.resolve() / after)
        assert report.respelled == [now] and report.removed == 0
        assert [hit.path for hit in index.search("memo")] == [now + r"\sub\memo.txt"] and listed(index) == [now + r"\sub", now + r"\sub\memo.txt"]
        (root / "sub" / "new.txt").write_text("x", encoding="utf-8")
        index.apply([str(root / "sub" / "new.txt")])              # 감시는 아직 옛 표기로 알려 온다
        assert listed(index) == [now + r"\sub", now + r"\sub\memo.txt", now + r"\sub\new.txt"]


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


@pytest.mark.parametrize("written", ["École", "école"])
def test_a_chosen_folder_noted_in_two_spellings_becomes_one(tmp_path, written):
    """전 버전은 고른 폴더의 상태도 두 표기로 적어 두었다. 다시 훑으면 하나만 남는다."""
    root = (tmp_path / "école").resolve()
    root.mkdir()
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        index.db.execute("DELETE FROM roots")
        for path in ("École", "école"):
            index.db.execute("INSERT INTO roots(path, state, detail, checked_at) VALUES(?, 'unavailable', NULL, 1)", (str(root.with_name(path)),))
        index.scan([root.with_name(written)], [])
        assert list(index.counts()["roots"].items()) == [(str(root), "ok")]


TOGETHER = {("page", "page_image"): {"pages", "scanned_pages", "ocr"}, ("chunk", "around"): {"chunks", "chars", "note", "places"}, ("image",): set(),
            ("ocr",): {"ocr", "ocr_chars"}, ("frame",): {"frames"}, ("audio",): {"sound_windows"}, ("lines", "cells"): {"lines", "cells"}}


def test_every_kind_of_contents_is_checked():
    assert TOGETHER.keys() == IndexStore._READ_TOGETHER.keys()


@pytest.mark.parametrize("kinds, told", TOGETHER.items())
def test_a_file_listed_twice_keeps_what_goes_with_its_contents(tmp_path, kinds, told):
    """한 파일이 두 번 든 색인을 합칠 때, 내용과 그것을 말하는 정보(표와 발표의 자리 이름까지)가 함께 옮겨 간다."""
    import json
    import numpy as np

    path = tmp_path / "가.xlsx"
    path.write_bytes(b"1")
    now, vector = path.stat(), np.full(768, 768 ** -.5, np.float32)
    with IndexStore(tmp_path / "index.sqlite") as store:
        first, second = (store.upsert_file(name, "doc", now.st_size, now.st_mtime, now.st_ino, now.st_dev, old=None) for name in (str(path), str(tmp_path / "가 .xlsx")))
        store.finish(first, "done", info={"kept": "1"} | dict.fromkeys(told, "옛것"))
        for kind in kinds:
            store.add_segment(second, kind, "text", loc=1.0, text=None if kind == "around" else "얼룩말", vector=vector)
        store.finish(second, "partial", info=dict.fromkeys(told, "새것"))
        kept = store.join([first, second], str(path))
        info = json.loads(store.db.execute("SELECT info FROM files WHERE id = ?", (kept,)).fetchone()[0])
        assert kept == first and info == {"kept": "1"} | dict.fromkeys(told, "새것")
        assert {kind for (kind,) in store.db.execute("SELECT kind FROM segments WHERE file = ? AND kind != 'name'", (kept,))} == set(kinds)
