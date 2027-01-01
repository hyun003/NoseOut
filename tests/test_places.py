"""드라이브 문자로 고른 폴더 (places.py). 색인에는 그 폴더가 실제로 가리키는 경로가 적힌다. 진짜 네트워크 드라이브 대신 정션 아래의 폴더를
고른다: 글자로는 `문자\\docs`이고 저장되는 경로는 `서버\\docs`다. 사용자가 뺀 것이 확실할 때만 지우고, 제외한 것은 그 경로로도 제외한다."""

import _winapi
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from erase_lab import Embedder, Words, touch_later, traces, write
from noseout import erase, names, places, services, stats
from noseout.indexer import Indexer
from noseout.store import IndexStore


class Drive:
    def __init__(self, tmp_path, monkeypatch):
        self.letter, self.data, self.words = tmp_path / "문자", tmp_path / "data", Words(41)
        self.servers = [tmp_path / "서버", tmp_path / "다른 서버"]
        self.chosen, self.local = str(self.letter / "docs"), str(tmp_path / "내 폴더")
        self.rare = {}
        for server in self.servers:
            self.fill(server / "docs" / "open")
            self.fill(server / "docs" / "secret")
        self.fill(Path(self.local))
        self.data.mkdir()
        self.db = self.data / "index.sqlite"
        # 끊긴 네트워크 드라이브: 고른 글자가 그대로 돌아온다
        monkeypatch.setattr(places, "_is_remote", lambda drive: not self.letter.exists())
        self.connect()

    def fill(self, folder: Path) -> None:
        folder.mkdir(parents=True)
        self.rare[folder] = [word for _ in range(3) for word in write(folder, "txt", self.words)[1]]

    def connect(self, server: int = 0) -> None:
        self.disconnect()
        _winapi.CreateJunction(str(self.servers[server]), str(self.letter))

    def disconnect(self) -> None:
        if os.path.lexists(self.letter):
            os.rmdir(self.letter)

    def secret(self, server: int = 0) -> Path:
        return self.servers[server] / "docs" / "secret"

    def open(self, server: int = 0) -> Path:
        return self.servers[server] / "docs" / "open"

    def service(self, folders=None, exclusions=(), files=()) -> services.IndexService:
        made = services.IndexService(self.db, Embedder)
        made.set_scope(list(folders if folders is not None else [self.chosen]), list(exclusions), [], list(files))
        made.reports, made.done = [], []
        made.erased.connect(made.reports.append)
        made.finished.connect(made.done.append)
        made.failed.connect(made.done.append)
        made.prepare()
        return made

    def narrow(self, folders=None, exclusions=()) -> dict:
        made = self.service(folders, exclusions)
        made.narrow()
        made.erase(False)
        return made.reports[-1]

    def stored(self) -> set[str]:
        with IndexStore(self.db) as store:
            return {path for (path,) in store.db.execute("SELECT path FROM files")}

    def names(self, folders=None, exclusions=()) -> set[str]:
        with names.NameIndex(self.data / "names.sqlite") as index:
            index.scan(folders if folders is not None else [self.chosen], exclusions)
            erase.wipe(index.db, index.path)
            return {path for (path,) in index.db.execute("SELECT path FROM entries WHERE is_dir = 0")}

    def found(self, word, folders=None, exclusions=()) -> list:
        """이름으로 찾은 것 (경로, 상태)."""
        made, out = services.NameSearchService(self.data / "names.sqlite", folders or [self.chosen], list(exclusions)), []
        made.results.connect(lambda request, text, hits: out.extend((hit.path, hit.status) for hit in hits))
        made.search(1, word)
        made.shutdown()
        return out


def files(folder: Path) -> set[str]:
    return {str(path) for path in folder.iterdir()}


@pytest.fixture
def drive(tmp_path, monkeypatch):
    made = Drive(tmp_path, monkeypatch)
    yield made
    made.disconnect()


def test_excluding_inside_a_mapped_folder_erases_contents_and_names(drive):
    drive.service().run([drive.chosen])
    assert drive.stored() == drive.names() == files(drive.open()) | files(drive.secret())
    hidden = str(drive.letter / "docs" / "secret")
    assert traces(drive.data, drive.rare[drive.secret()])
    report = drive.narrow(exclusions=[hidden])
    assert report["removed"] == 3 and report["next"] is None
    assert drive.stored() == drive.names(exclusions=[hidden]) == files(drive.open())
    assert traces(drive.data, drive.rare[drive.secret()]) == {}
    # 다시 색인하거나 놓친 변경을 확인해도 들어오지 않는다
    made = drive.service(exclusions=[hidden])
    made.run([drive.chosen])
    made.run_changes([drive.chosen], list(files(drive.secret())), [str(drive.secret()), str(drive.servers[0] / "docs")])
    assert drive.stored() == files(drive.open())


def test_every_place_shows_what_was_not_excluded(drive):
    """찾기, 이름 찾기, 현황, 캡처로 찾기가 같은 범위를 쓴다. 제외한 것만 숨긴다."""
    drive.service().run([drive.chosen])
    drive.names()
    hidden = str(drive.letter / "docs" / "secret")
    search = services.SearchService(drive.db, roots=[drive.chosen], exclusions=[hidden])
    search._open()
    shown = {path for file, path in search.store.db.execute("SELECT id, path FROM files") if file in search.allowed_files}
    search.let_go()
    assert shown == files(drive.open())
    for folder, count in ((drive.open(), 1), (drive.secret(), 0)):
        for path in files(folder):
            assert len(drive.found(Path(path).stem.split()[0], exclusions=[hidden])) == count
    counted = stats.collect(drive.data, [drive.chosen], [], [], [hidden])["ai"]
    assert counted["done"] == 3 and counted["unchecked_roots"] == 0


def test_change_in_a_mapped_folder_is_read_without_asking(drive):
    made = drive.service()
    made.run([drive.chosen])
    path = Path(min(files(drive.open())))
    path.write_text("새로 쓴 글", encoding="utf-8")
    touch_later(path)
    gone = Path(max(files(drive.open())))
    gone.unlink()
    made.run_changes([drive.chosen], [str(path), str(gone)], [])       # 감시는 실제 경로로 알려 준다
    assert made.done[-1]["changed"] == made.done[-1]["removed"] == 1


def test_unplugged_drive_keeps_contents_and_names(drive):
    drive.service([drive.chosen, drive.local]).run([drive.chosen, drive.local])
    every = files(drive.open()) | files(drive.secret())
    drive.names([drive.chosen, drive.local])
    drive.disconnect()
    report = drive.narrow([drive.chosen])                     # 끊긴 동안 다른 폴더를 뺐다
    assert report["removed"] == 3 and drive.stored() == every
    assert drive.names() == every
    word = Path(min(every)).stem.split()[0]
    assert [status for _, status in drive.found(word)] == ["unavailable"]
    made = drive.service()                                    # 색인을 눌러도 잃지 않고, 같은 파일이 두 번 들어가지도 않는다
    made.run([drive.chosen])
    assert drive.stored() == every
    made.run_changes([drive.chosen], [str(Path(drive.chosen) / "open" / "x.txt")], [drive.chosen])
    assert drive.stored() == every and made.done[-1]["unavailable"] == [drive.chosen]
    drive.connect()
    assert drive.names() == every and [status for _, status in drive.found(word)] == [None]
    drive.disconnect()
    assert drive.narrow([])["removed"] == 6 and drive.names([]) == set()          # 끊긴 폴더라도 사용자가 빼면 지운다
    assert traces(drive.data, [word for words in drive.rare.values() for word in words]) == {}


def test_looking_again_at_an_unresolved_drive_does_not_walk_every_time(drive):
    """주소는 풀리지 않는데 적어 둔 곳은 열린다. 달라진 것이 없으면 모든 폴더를 10분마다 다시 걷지 않는다."""
    service, done = services.NameService(drive.data / "names.sqlite"), []
    service.finished.connect(done.append)
    scope = ([drive.chosen, drive.local], [], [], [], {"method": "walk"})
    service.scan_with(*scope)
    drive.disconnect()
    service.scan_with(*scope)
    assert done[-1]["unavailable"] == [str(drive.servers[0] / "docs")] and os.path.isdir(done[-1]["unavailable"][0])
    for _ in range(2):
        service._look_again()
    assert len(done) == 2 and service.index.unsure
    drive.connect()
    service._look_again()
    assert len(done) == 3 and done[-1]["unavailable"] == [] and not service.index.unsure
    service.shutdown()


def test_excluding_while_unplugged_erases_by_the_remembered_place(drive):
    drive.service().run([drive.chosen])
    drive.names()
    drive.disconnect()
    hidden = str(drive.letter / "docs" / "secret")
    assert drive.narrow(exclusions=[hidden])["removed"] == 3
    assert drive.stored() == drive.names(exclusions=[hidden]) == files(drive.open())


def test_drive_that_was_never_seen_connected_is_settled_when_it_returns(drive):
    """적어 둔 것이 없는 색인(이 버전 전에 만든 것)인데 드라이브가 끊겨 있다. 그 폴더의 것일 수 있는 파일은 지우지 않고 다시 본다."""
    every = [drive.chosen, drive.local]
    drive.service(every).run(every)
    drive.names(every)
    for db in (drive.db, drive.data / "names.sqlite"):
        with sqlite3.connect(db) as connection:
            connection.execute("DELETE FROM meta WHERE key = 'roots'")
        connection.close()
    drive.disconnect()
    made = drive.service()
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["removed"] == 3 and made.reports[-1]["next"] == services.RETRY_MS / 1000      # 내 폴더의 것은 분명하다
    kept = files(drive.open()) | files(drive.secret())
    assert drive.stored() == drive.names() == kept
    hidden = str(drive.letter / "docs" / "secret")
    made.set_scope([drive.chosen], [hidden], [], [])
    made.narrow()
    made.erase(False)
    assert drive.stored() == drive.names(exclusions=[hidden]) == kept        # 어디인지 몰라 아직 지우지 못한다
    drive.connect()
    made._ranges.clear()
    made.erase(False)                                          # 예약한 재시도뿐이다: 다시 빼지 않았다
    assert made.reports[-1]["removed"] == 3 and made.reports[-1]["next"] is None
    assert drive.stored() == drive.names(exclusions=[hidden]) == files(drive.open())


def test_same_letter_on_another_server_keeps_what_was_read(drive):
    drive.service().run([drive.chosen])
    drive.names()
    first = files(drive.open()) | files(drive.secret())
    drive.connect(1)
    second = files(drive.open(1)) | files(drive.secret(1))
    assert drive.narrow()["removed"] == 0
    drive.service().run([drive.chosen])
    assert drive.stored() == first | second and drive.names() == first | second
    word = Path(min(first)).stem.split()[0]
    assert [status for _, status in drive.found(word)] == ["unavailable"]
    drive.connect()
    assert drive.names() == first | second and [status for _, status in drive.found(word)] == [None]
    assert drive.narrow([drive.local])["removed"] == 12 and drive.names([drive.local]) == files(Path(drive.local))


def test_error_on_one_drive_does_not_forget_the_others(drive, monkeypatch):
    """한 드라이브를 묻다가 오류가 나도 다른 폴더는 지우고, 그 드라이브는 예약한 재시도만으로 마저 한다."""
    every = [drive.chosen, drive.local]
    drive.service(every).run(every)
    with IndexStore(drive.db) as store:
        store.db.execute("DELETE FROM meta WHERE key = 'roots'")
        store.commit()
    broken = {"now": True}
    real = type(Path()).resolve

    def resolve(self, strict=False):
        if broken["now"] and str(self).startswith(str(drive.letter)):
            raise RuntimeError("the drive answered with something strange")
        return real(self, strict)

    monkeypatch.setattr(type(Path()), "resolve", resolve)
    hidden = str(drive.letter / "docs" / "secret")
    made = drive.service([drive.chosen], [hidden])
    made.narrow()
    made.erase(False)
    assert drive.stored() == files(drive.open()) | files(drive.secret()) and made.reports[-1]["next"] is not None
    broken["now"] = False
    made._ranges.clear()
    made.erase(False)
    assert drive.stored() == files(drive.open())


def test_error_in_one_index_does_not_forget_the_other(drive, monkeypatch):
    drive.service([drive.local]).run([drive.local])
    shutil.copy2(drive.db, drive.data / "code.sqlite")
    real, failing = erase.drop, {"now": True}

    def drop(store, *args):
        if failing["now"] and store.path.name == "index.sqlite":
            raise OSError(1117, "device error")
        return real(store, *args)

    monkeypatch.setattr(erase, "drop", drop)
    made = drive.service([])
    made.narrow()
    made.erase(False)
    with IndexStore(drive.data / "code.sqlite") as store:
        assert not store.files_under(drive.local)
    assert drive.stored() and made.reports[-1]["next"] == services.RETRY_MS / 1000
    failing["now"] = False
    made.erase(False)
    assert drive.stored() == set() and made.reports[-1]["next"] is None


def test_another_disk_on_the_same_letter_does_not_erase(drive, monkeypatch):
    """USB 디스크를 다른 것으로 바꿔 꽂았다. 경로는 같은데 그 파일이 없다."""
    drive.service([drive.local]).run([drive.local])
    before = files(Path(drive.local))
    with IndexStore(drive.db) as store:
        store.db.execute("UPDATE files SET device = device + 1")           # 읽었을 때의 디스크가 지금 것과 다르다
        store.commit()
    for path in before:
        os.unlink(path)
    made = drive.service([drive.local])
    made.run([drive.local])
    made.run_changes([drive.local], list(before), [])
    assert drive.stored() == before
    with IndexStore(drive.db) as store:
        store.db.execute("UPDATE files SET device = device - 1")
        store.commit()
    drive.service([drive.local]).run([drive.local])
    assert drive.stored() == set()                            # 같은 디스크에서 없어졌으면 지워진 것이다


def test_picked_file_on_an_unplugged_drive_stays(tmp_path, monkeypatch):
    path = tmp_path / "고른 것.txt"
    path.write_text("얼룩말", encoding="utf-8")
    with IndexStore(tmp_path / "index.sqlite") as store:
        work = Indexer(store, Embedder())
        work.sync_files([path])
        path.unlink()
        real = os.path.exists
        monkeypatch.setattr(os.path, "exists", lambda p: False if str(p) == path.anchor else real(p))
        assert work.sync_files([path]).removed == 0 and store.file_at(str(path))
        monkeypatch.undo()
        assert work.sync_files([path]).removed == 1


def test_drive_that_goes_away_while_looking_erases_nothing(drive, monkeypatch):
    from noseout import crawler

    made = drive.service([drive.local])
    made.run([drive.local])
    before, real, asked = drive.stored(), crawler.root_problem, []
    gone = Path(drive.local).with_name("뽑은 디스크")

    def problem(root):
        found = real(root)
        if not asked:                     # 처음 볼 때는 있었고, 바로 다음에 뽑았다
            asked.append(1)
            os.rename(drive.local, gone)
        return found

    monkeypatch.setattr(crawler, "root_problem", problem)
    with IndexStore(drive.db) as store:
        Indexer(store, Embedder()).sync_paths([drive.local], list(before))
    assert drive.stored() == before


def test_case_of_a_name_follows_the_disk_without_reading_again(drive):
    """이름의 대소문자만 바뀌었다. 저장된 경로도 새 표기로 바꾸고, 옛 표기는 파일에 남기지 않는다."""
    folder = Path(drive.local)
    path = folder / "Report OLDCASEqx.txt"
    path.write_text("얼룩말", encoding="utf-8")
    drive.service([drive.local]).run([drive.local])
    renamed = path.with_name("Report oldcaseQX.txt")
    path.rename(renamed)
    made = drive.service([drive.local])
    made.run_changes([drive.local], [str(renamed)], [])
    assert str(renamed) in drive.stored() and str(path) not in drive.stored()
    assert made.done[-1]["unchanged"] == 1 and not made.done[-1]["results"]          # 다시 읽지 않는다
    made.narrow()
    made._first = True
    with IndexStore(drive.db) as store:
        assert erase.due(store.db) is not None and erase.wipe(store.db, drive.db) == ""
        store.db.execute("INSERT INTO fts(fts) VALUES('integrity-check')")
    assert b"OLDCASEqx" not in b"".join(file.read_bytes() for file in drive.data.iterdir())
    upper = folder.with_name(folder.name + " ABC")
    folder.rename(upper)
    drive.service([str(upper)]).run([str(upper)])
    lower = upper.with_name(folder.name + " abc")
    upper.rename(lower)
    made = drive.service([str(lower)])
    made.run([str(lower)])
    assert {path for path in drive.stored() if " abc" in path} == files(lower) and not made.done[-1]["results"]


def test_forgotten_folder_is_not_even_in_the_settings_of_the_list(drive):
    """이름이 하나도 없던 폴더도 빼면 그 경로가 이름 목록에서 없어진다."""
    empty = drive.data.parent / "zqxj빈폴더"
    empty.mkdir()
    drive.names([str(empty), drive.local], [str(empty / "안쪽 zqxk")])
    assert b"zqxj" in (drive.data / "names.sqlite").read_bytes()
    drive.names([drive.local])
    assert b"zqxj" not in b"".join(file.read_bytes() for file in drive.data.iterdir())


@pytest.mark.parametrize("path, folder, place, expected", [
    (r"Z:\docs\x", r"Z:\docs", r"\\s\a\docs", r"\\s\a\docs\x"),
    (r"Z:\other", r"Z:\docs", r"\\s\a\docs", r"\\s\a\other"),              # 고른 폴더의 옆도 같은 드라이브다
    (r"Z:\x", "Z:\\", "\\\\s\\a\\", r"\\s\a\x"),
    (r"z:\DOCS\x", r"Z:\docs", r"\\s\a\docs", r"\\s\a\DOCS\x"),
    (r"Z:\docs2", r"Z:\docs\in", r"D:\other\in", None),
    (r"C:\docs", r"Z:\docs", r"\\s\a\docs", None),
])
def test_moved(path, folder, place, expected):
    assert places.moved(path, folder, place) == expected


def test_range_only_says_erase_when_it_is_sure(monkeypatch):
    monkeypatch.setattr(places, "look", lambda folder: None if str(folder).lower().startswith("z:") else os.path.abspath(folder))
    here = places.Range([r"Z:\docs", r"C:\mine"], [r"C:\mine\x"])
    assert here.verdict(r"C:\mine\a.txt") == places.KEEP and here.verdict(r"C:\mine\x\a.txt") == places.ERASE
    assert here.verdict(r"\\s\share\docs\a.txt") == places.LATER and here.verdict(r"D:\out\a.txt") == places.ERASE and here.unsure
    assert not here.allows(r"\\s\share\docs\a.txt")
    here = places.Range([r"Z:\docs"], [r"Z:\docs\in"], known={r"z:\docs": [r"\\old\a\docs", r"\\s\a\docs"]})
    assert not here.unsure and here.lost(r"Z:\docs") and here.stored(r"Z:\docs\b") == r"\\s\a\docs\b"
    assert [here.verdict(rf"\\{host}\a\docs\{rest}") for host in ("s", "old") for rest in ("a", r"in\a")] == \
        [places.KEEP, places.ERASE, places.KEEP, places.LATER]
    assert not here.allows(r"\\old\a\docs\in\a") and places.Range([], known={r"z:\docs": [r"\\s\a\docs"]}).verdict(r"\\s\a\docs\a") == places.ERASE


def test_watcher_follows_the_same_forms(drive):
    from noseout.watcher import WatchService

    made = WatchService([drive.chosen], [str(drive.letter / "docs" / "secret")], enabled=False)
    try:
        assert made.ai_allows(str(drive.open() / "a.txt")) and not made.ai_allows(str(drive.secret() / "a.txt"))
        assert made.allows(str(drive.open() / "a.txt")) and not made.allows(str(drive.secret() / "a.txt"))
        made.set_scope([drive.chosen], [])
        assert made.ai_allows(str(drive.secret() / "a.txt"))
    finally:
        made.shutdown()
