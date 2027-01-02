"""대소문자를 구별하게 해 둔 폴더(WSL과 개발 도구가 만든다)에서는 이름의 대소문자만 다른 두 파일이 서로 다른 파일이다. 어느 것도 없어지지 않아야 한다.

실제로 그런 폴더를 만들어 본다. 임시 폴더 하나의 표시만 바꾸므로 관리자 권한이 필요 없다."""

import ctypes
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from noseout import names, ntfs, pathkey, spelling, watcher
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_same_path import CountingEmbedder, as_before, found, listed, rows

TWINS = {"É.txt": "bluefish", "é.txt": "pinkcloud", "A.txt": "redstone", "a.txt": "yellowstar"}


def case_sensitive(folder: Path) -> Path:
    """빈 폴더를 만들어 대소문자를 구별하게 한다."""
    folder.mkdir(parents=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateFileW(str(folder), 0x180, 7, None, 3, 0x02000000, None))      # 속성만 읽고 쓴다
    flag = ctypes.c_uint(1)
    done = kernel.SetFileInformationByHandle(handle, 23, ctypes.byref(flag), 4)                            # FileCaseSensitiveInfo
    error = ctypes.get_last_error()
    kernel.CloseHandle(handle)
    assert done, f"case-sensitive folders are not available here: {error}"
    return folder


@pytest.fixture
def twins(tmp_path):
    root = case_sensitive((tmp_path / "data").resolve())
    for name, text in TWINS.items():
        (root / name).write_text(text, encoding="utf-8")
    assert len(os.listdir(root)) == 4
    return root


def words(store) -> set[str]:
    return {word for word in TWINS.values() if found(store, word)}


@pytest.mark.parametrize("gone, left", [("É.txt", "é.txt"), ("é.txt", "É.txt")])
def test_the_file_that_is_left_keeps_what_was_read(tmp_path, twins, gone, left):
    """앱이 꺼진 동안 둘 가운데 하나가 지워졌다. 켤 때 정리하면서, 남은 파일의 것을 지워진 파일의 것으로 바꾸지 않는다."""
    embedder = CountingEmbedder()
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, embedder).sync([twins])
        row = store.db.execute("SELECT * FROM files WHERE path = ?", (str(twins / left),)).fetchone()
        content = store.db.execute("SELECT * FROM segments WHERE file = ? ORDER BY id", (row[0],)).fetchall()
        as_before(store.db, "files")
        store.commit()
    (twins / gone).unlink()
    read = embedder.asked
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, embedder)
        for _ in range(2):
            assert store.db.execute("SELECT * FROM files WHERE path = ?", (str(twins / left),)).fetchall() == [row]
            assert store.db.execute("SELECT * FROM segments WHERE file = ? ORDER BY id", (row[0],)).fetchall() == content
            assert words(store) == set(TWINS.values()) - {TWINS[gone]}
            indexer.sync([twins])
    assert embedder.asked == read


@pytest.mark.parametrize("gone, left", [("É.txt", "é.txt"), ("é.txt", "É.txt")])
def test_the_name_of_the_file_that_is_left_stays(tmp_path, twins, gone, left):
    db = tmp_path / "names.sqlite"
    with names.NameIndex(db) as index:
        index.scan([twins], [])
        as_before(index.db, "entries")
        as_before(index.db, "trouble")
    (twins / gone).unlink()
    with names.NameIndex(db) as index:
        assert str(twins / left) in listed(index) and str(twins / gone) not in listed(index)


def test_every_file_stays_found(tmp_path, twins):
    embedder = CountingEmbedder()
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, embedder)
        assert indexer.sync([twins]).added == 4 and words(store) == set(TWINS.values())
        before, read = list(store.db.execute("SELECT * FROM files ORDER BY id")), embedder.asked
        for _ in range(3):
            report = indexer.sync([twins])
            assert (report.unchanged, report.added, report.changed, report.removed) == (4, 0, 0, 0)
        for name in TWINS:                       # 자동 반영: 하나만 알려 와도 나머지는 그대로다
            report = indexer.sync_paths([twins], [twins / name])
            assert (report.unchanged, report.removed) == (1, 0)
            assert store.file_at(str(twins / name))[0] == str(twins / name)
        assert indexer.sync_files([twins / name for name in TWINS]).unchanged == 4
        assert list(store.db.execute("SELECT * FROM files ORDER BY id")) == before and embedder.asked == read
        (twins / "é.txt").unlink()
        indexer.sync_paths([twins], [twins / "é.txt"])
        assert words(store) == {"bluefish", "redstone", "yellowstar"}
        (twins / "a.txt").rename(twins / "é.txt")
        indexer.sync([twins])
        assert words(store) == {"bluefish", "redstone", "yellowstar"} and len(rows(store)) == 3


def test_files_of_an_older_index_are_not_joined(tmp_path, twins):
    """예전 버전은 영어 밖의 이름이면 둘 다 담았다. 여는 것만으로 하나가 없어지면 안 된다."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, CountingEmbedder()).sync([twins])
        as_before(store.db, "files")
        store.commit()
    with IndexStore(tmp_path / "index.sqlite") as store:
        before = list(store.db.execute("SELECT id, path, state, indexed_at FROM files")), list(store.db.execute("SELECT * FROM segments"))
        indexer = Indexer(store, CountingEmbedder())
        assert (list(store.db.execute("SELECT id, path, state, indexed_at FROM files")), list(store.db.execute("SELECT * FROM segments"))) == before
        assert indexer.sync([twins]).unchanged == 4 and words(store) == set(TWINS.values())


def test_two_folders_with_such_names_keep_their_files(tmp_path):
    root = case_sensitive((tmp_path / "data").resolve())
    for folder, text in (("École", "bluefish"), ("école", "pinkcloud"), ("Data", "redstone"), ("data", "yellowstar")):
        (root / folder).mkdir()
        (root / folder / "memo.txt").write_text(text, encoding="utf-8")
    with IndexStore(tmp_path / "index.sqlite") as store, names.NameIndex(tmp_path / "names.sqlite") as index:
        indexer = Indexer(store, CountingEmbedder())
        indexer.sync([root])
        for target in ([root / "École"], [root / "école"], [root / "Data"], [root / "data"], [root / "École", root / "école"]):
            assert indexer.sync_paths([root], target).removed == 0
            assert indexer.sync(target).removed == 0                 # 그 폴더만 골라 맞춘다
        assert words(store) == set(TWINS.values())
        index.scan([root], [])
        both = [str(root / name) for name in ("École", "École\\memo.txt", "école", "école\\memo.txt")]
        for _ in range(2):
            assert [path for path in listed(index) if "cole" in path] == both
            index.apply([str(root / "École" / "memo.txt")])
            index.refresh_folders([str(root / "école"), str(root)], names.ScanReport())
            index.scan([root / "École"], [], name_roots=[root])
            assert index.scan([root], []).removed == 0
        (root / "école" / "memo.txt").unlink()
        (root / "école").rmdir()
        index.apply([str(root / "école")])
        indexer.sync_paths([root], [root / "école"])
        assert [path for path in listed(index) if "cole" in path] == both[:2]
        assert words(store) == {"bluefish", "redstone", "yellowstar"}


def test_names_are_not_taken_in_turns(tmp_path, twins):
    """영어 밖의 이름은 둘 다, 영어 이름은 늘 같은 하나를 담는다(표의 제약이고 예전에도 그랬다)."""
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([twins], [])
        first = list(index.db.execute("SELECT id, path, mtime FROM entries ORDER BY id"))
        assert {Path(path).name for _, path, _ in first} >= {"É.txt", "é.txt"} and len(first) == 3
        os.utime(twins / "é.txt", (1_700_000_000, 1_700_000_000))
        for _ in range(2):
            assert index.scan([twins], []).removed == 0
            index.apply([str(twins / name) for name in TWINS])
            index.refresh_written([str(twins / "é.txt")])
        now = {Path(path).name: (id_, mtime) for id_, path, mtime in index.db.execute("SELECT id, path, mtime FROM entries")}
        assert sorted(id_ for id_, _ in now.values()) == [id_ for id_, *_ in first]
        assert now["é.txt"][1] == 1_700_000_000 != now["É.txt"][1]


def test_names_of_an_older_list_are_kept(tmp_path, twins):
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([twins], [])
        before = list(index.db.execute("SELECT id, path FROM entries"))
        as_before(index.db, "entries")
        index.db.commit()
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        assert list(index.db.execute("SELECT id, path FROM entries")) == before


def test_names_from_the_file_table_keep_both(tmp_path, twins):
    top, volume = ntfs.ROOT_RECORD | 1 << 48, twins.drive + "\\"
    above = [*reversed(twins.parents)][1:]
    records = [ntfs.Record(100 + at, 99 + at if at else top, 0, 0, 0x10, folder.name) for at, folder in enumerate([*above, twins])]
    records += [ntfs.Record(900 + at, records[-1].frn, 0, 0, 0x20, name) for at, name in enumerate(os.listdir(twins))]
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([twins], [])
        before = {path: mtime for path, mtime in index.db.execute("SELECT path, mtime FROM entries")}
        index.import_mft(volume, [str(twins)], [records], names.ScanReport(), listable=lambda path: True)
        after = {path: mtime for path, mtime in index.db.execute("SELECT path, mtime FROM entries")}
        assert {path: after.get(path) for path in before if "." in path and not path.isascii()} == {path: when for path, when in before.items() if not path.isascii()}


def file_table(root: Path) -> tuple[str, list]:
    """`root` 아래를 모두 담은 가짜 파일 목록(MFT): (볼륨, 기록들)."""
    records, numbers, top = [], {root.drive + "\\": ntfs.ROOT_RECORD | 1 << 48}, root.drive + "\\"
    for path in [*[*reversed(root.parents)][1:], root, *sorted(root.rglob("*"), key=lambda path: len(path.parts))]:
        numbers[str(path)] = 100 + len(records)
        records.append(ntfs.Record(numbers[str(path)], numbers[str(path.parent)], 0, 0, 0x10 if path.is_dir() else 0x20, path.name))
    return top, records


@pytest.mark.parametrize("gone, left", [("É", "é"), ("é", "É"), ("A", "a"), ("a", "A")])
@pytest.mark.parametrize("below", ["", "sub"])
def test_names_of_a_twin_stay_when_the_other_is_excluded(tmp_path, gone, left, below):
    """제외한 바로 그 폴더의 이름만 지운다. 표기만 다른 폴더의 이름은 가려질 뿐이고, 그 뒤에 무엇으로 맞추어도 남는다."""
    root = case_sensitive((tmp_path / "data").resolve())
    for name in (gone, left):
        (root / name / "sub").mkdir(parents=True)
        (root / name / "sub" / "memo.txt").write_text("x", encoding="utf-8")
    (root / "other.txt").write_text("x", encoding="utf-8")
    hidden, twin = root / gone / below, root / left / below           # Path끼리는 대소문자를 가리지 않고 견준다. 아래에서는 글로 본다
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        whole = listed(index)
        keep = [path for path in whole if not (path + "\\").startswith(f"{hidden}\\")]
        assert len(whole) == (7 if not gone.isascii() else 4)           # 이름 목록에는 영어 대소문자만 다른 것 가운데 하나만 들어간다
        index.set_scope([root], [hidden])
        assert listed(index) == keep
        assert index.search("memo", roots=[str(root)], exclusions=[str(hidden)]) == []
        index.scan([root], [hidden])
        assert listed(index) == keep
        index.apply([str(twin / "memo.txt"), str(hidden / "memo.txt"), str(hidden), str(twin)], [str(root)])
        index.refresh_folders([str(twin), str(hidden), str(twin.parent), str(root)], names.ScanReport())
        index.fill_dates([str(twin), str(root)])
        assert listed(index) == keep
        volume, records = file_table(root)
        index.import_mft(volume, [str(root)], [records], names.ScanReport(), listable=lambda path: True)
        assert listed(index) == keep or gone.isascii() and below
        index.set_scope([root], [])
        index.reveal(names.ScanReport())
        assert listed(index) == whole or gone.isascii() and len(listed(index)) == 4


@pytest.mark.parametrize("gone, left", [("É", "é"), ("é", "É")])
def test_names_of_what_is_really_excluded_are_all_erased(tmp_path, gone, left):
    """둘 다 제외했거나, 표기만 다른 폴더가 디스크에서 없어졌으면 남기지 않는다."""
    root = case_sensitive((tmp_path / "data").resolve())
    for name in (gone, left):
        (root / name).mkdir()
        (root / name / f"{name}-memo.txt").write_text("x", encoding="utf-8")
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        for both in ([root / gone, root / left], [root / left, root / gone]):
            index.scan([root], [])
            assert len(listed(index)) == 4
            index.set_scope([root], both)
            assert listed(index) == []
        index.scan([root], [])
        index.scan([root], [root / gone])
        assert listed(index) == [str(root / left), str(root / left / f"{left}-memo.txt")]
        (root / left / f"{left}-memo.txt").unlink()
        (root / left).rmdir()
        index.scan([root], [root / gone])
        assert listed(index) == []


def test_excluding_a_folder_asks_the_disk_only_about_other_spellings(tmp_path, monkeypatch):
    """큰 폴더를 제외해도 파일마다 디스크를 보지 않는다."""
    root = (tmp_path / "data").resolve()
    (root / "École").mkdir(parents=True)
    for at in range(50):
        (root / "École" / f"{at}.txt").write_text("x", encoding="utf-8")
    asked = []
    monkeypatch.setattr(spelling.Spelling, "apart", lambda self, one, other, real=spelling.Spelling.apart: asked.append(one) or real(self, one, other))
    for excluded, most in (("École", 0), ("école", 2)):
        with names.NameIndex(tmp_path / f"{most}.sqlite") as index:
            index.scan([root], [])
            asked.clear()
            index.set_scope([root], [root / excluded])
            assert listed(index) == [] and len(asked) <= most


def test_changes_to_both_files_are_noticed(tmp_path, twins):
    """감시가 두 파일을 함께 알려 오거나, 한 이름이 다른 이름으로 바뀌었다. 나중 것을 앞의 것으로 여기지 않는다."""
    now = [0.0]
    batcher = watcher.ChangeBatcher(clock=lambda: now[0])
    for name in ("É.txt", "é.txt", "é.txt", "É.txt"):
        batcher.add(str(twins / name))
    now[0] += 60
    assert sorted(batcher.due().targets) == sorted(str(twins / name) for name in ("É.txt", "é.txt"))
    service = watcher.WatchService([str(twins)], [])
    service.watchers[pathkey.key(str(twins))] = None
    for name in ("É.txt", "é.txt"):
        service._sink("added", str(twins), str(twins / name), time.perf_counter() + 60)       # 모으기만 하고 아직 보내지 않는다
    service.tick()
    assert sorted(service.name_paths.values()) == sorted(str(twins / name) for name in ("É.txt", "é.txt"))
    service.watchers.clear()
    service.shutdown()


def test_both_files_are_shown(tmp_path, twins):
    """한쪽은 이름으로, 한쪽은 내용으로 찾았다. 표기만 같은 키라고 한 줄로 합치지 않는다."""
    from noseout import app
    Hit = SimpleNamespace
    one, other = Hit(path=str(twins / "É.txt")), Hit(path=str(twins / "é.txt"))
    assert app.merge([one], [other], True) == ([one], [other], set(), 0)
    assert app.merge([one, other], [other], True)[::2] == ([one], {str(twins / "é.txt")})


def test_what_the_disk_says(tmp_path, twins):
    disk = spelling.Spelling()
    assert disk.apart(str(twins / "É.txt"), str(twins / "é.txt")) is True and disk.apart(str(twins / "A.txt"), str(twins / "a.txt")) is True
    (twins / "a.txt").unlink()
    assert disk.apart(str(twins / "A.txt"), str(twins / "a.txt")) is False                          # 이름을 바꿨다
    os.link(twins / "A.txt", twins / "a.txt")                                                         # 한 파일의 두 이름
    assert spelling.Spelling().apart(str(twins / "A.txt"), str(twins / "a.txt")) is True
    plain = tmp_path / "plain"
    (plain / "École").mkdir(parents=True)
    (plain / "École" / "x.txt").write_text("x")
    assert disk.apart(str(plain / "École" / "x.txt"), str(plain / "école" / "X.txt")) is False
    assert disk.apart(r"Q:\none\É.txt", r"Q:\none\é.txt") is None                                   # 빠진 드라이브
    with sqlite3.connect(":memory:") as db:
        assert pathkey.filled(db, "files") == pathkey.NONE
