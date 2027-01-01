"""같은 드라이브 문자에 다른 디스크를 꽂았거나 걷는 사이에 뽑았을 때의 이름 목록 (names.NameIndex._disks).
진짜 디스크를 바꾸는 대신, 고른 폴더를 통째로 바꾸고 디스크의 번호를 흉내 낸다."""

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import names, services  # noqa: E402


class Slot:
    """USB 자리 하나: 디스크마다 폴더를 두고, 꽂으면 그 폴더가 고른 경로에 온다."""

    def __init__(self, tmp_path, monkeypatch):
        self.home, self.path, self.number = tmp_path, tmp_path / "usb" / "사진", None
        self.path.parent.mkdir()
        for number, name in ((1, "여름"), (2, "겨울")):
            folder = tmp_path / str(number)
            (folder / "안").mkdir(parents=True)
            (folder / f"{name}.txt").write_text("x", encoding="utf-8")
            (folder / "안" / f"{name} 안.txt").write_text("x", encoding="utf-8")
        real = names._disk
        monkeypatch.setattr(names, "_disk", lambda path: self.number if Path(path).is_relative_to(tmp_path / "usb") and os.path.exists(path)
                            else real(path))
        self.plug(1)

    def plug(self, number: int | None) -> None:
        if self.number is not None:
            os.rename(self.path, self.home / str(self.number))
        self.number = number
        if number is not None:
            os.rename(self.home / str(number), self.path)


@pytest.fixture
def slot(tmp_path, monkeypatch):
    return Slot(tmp_path, monkeypatch)


@pytest.fixture
def index(tmp_path):
    with names.NameIndex(tmp_path / "names.sqlite") as made:
        yield made


def files(index) -> set[str]:
    return {name for (name,) in index.db.execute("SELECT name FROM entries WHERE is_dir = 0")}


def status(index, word: str) -> list:
    return [hit.status for hit in index.search(word)]


SUMMER, WINTER = {"여름.txt", "여름 안.txt"}, {"겨울.txt", "겨울 안.txt"}


def test_another_disk_on_the_same_letter_keeps_the_names(slot, index):
    root = str(slot.path)
    index.scan([root], [])
    assert files(index) == SUMMER and not index.unsure
    slot.plug(2)
    report = index.scan([root], [])
    assert files(index) == SUMMER and report.removed == 0 and report.swapped == report.unavailable == [root]
    assert set(status(index, "여름")) == {"unavailable"} and index.unsure
    # 감시, 변경 기록, 날짜 채우기, 전체 다시 확인도 지우지 않는다
    index.apply([str(slot.path / "여름.txt"), str(slot.path / "안" / "여름 안.txt")], [root, str(slot.path / "안")])
    index.refresh_folders([root, str(slot.path / "안")], names.ScanReport(), whole=[root])
    index.fill_dates([root, str(slot.path / "안")])
    assert files(index) == SUMMER and not index.look_again()
    slot.plug(None)                                        # 다른 디스크를 뽑고 원래 것을 꽂는다
    assert not index.look_again() and index.unsure
    slot.plug(1)
    (slot.path / "여름.txt").unlink()
    assert index.look_again() and not index.unsure
    index.scan([root], [])
    assert files(index) == {"여름 안.txt"} and status(index, "여름") == [None]


def test_size_of_the_same_name_on_another_disk_is_not_taken(slot, index):
    root = str(slot.path)
    index.scan([root], [])
    slot.plug(2)
    (slot.path / "여름.txt").write_text("다른 디스크의 긴 글", encoding="utf-8")
    index.scan([root], [])
    index.refresh_written([str(slot.path / "여름.txt")])
    assert index.db.execute("SELECT size FROM entries WHERE name = '여름.txt'").fetchone() == (1,)


@pytest.mark.parametrize("first, then", [("", "안"), ("안", "")])
def test_choosing_a_wider_or_narrower_folder_still_knows_the_disk(slot, index, first, then):
    index.scan([str(slot.path / first)], [])
    kept = files(index) & {"여름 안.txt"}
    slot.plug(2)
    index.scan([str(slot.path / then)], [])
    assert files(index) == kept == {"여름 안.txt"}
    slot.plug(1)
    index.scan([str(slot.path / then)], [])
    assert files(index) == (SUMMER if first else {"여름 안.txt"})


def test_wider_folder_when_the_other_disk_lacks_the_inner_one(slot, index):
    index.scan([str(slot.path / "안")], [])
    slot.plug(2)
    (slot.path / "안" / "겨울 안.txt").unlink()
    (slot.path / "안").rmdir()
    index.scan([str(slot.path)], [])
    assert files(index) == {"여름 안.txt"}


def test_removing_and_adding_again_takes_the_new_disk(slot, index):
    root = str(slot.path)
    index.scan([root], [])
    slot.plug(2)
    index.scan([root], [])
    index.scan([], [])
    assert files(index) == set() and root.lower() not in "".join(v for (v,) in index.db.execute("SELECT value FROM meta")).lower()
    index.scan([root], [])
    assert files(index) == WINTER


def test_excluded_folder_is_not_left_in_the_remembered_disks(slot, index):
    index.scan([str(slot.path / "안")], [])
    slot.plug(2)
    index.scan([str(slot.path)], [str(slot.path / "안")])
    assert files(index).isdisjoint(SUMMER) and os.path.normcase(slot.path / "안") not in index._disks()


@pytest.mark.parametrize("swap", [None, 2])
@pytest.mark.parametrize("way", ["scan", "apply", "folders", "reveal"])
def test_unplugging_while_walking_keeps_the_names(slot, index, monkeypatch, way, swap):
    """뿌리의 목록은 읽었고, 그 아래를 보려는데 드라이브가 없다(또는 다른 디스크가 왔다)."""
    root, inner = str(slot.path), str(slot.path / "안")
    index.scan([root], [])
    real, pulled = os.scandir, []

    def scandir(path):
        if not pulled and (way != "scan" or os.path.normcase(path).endswith("안")):
            pulled.append(path)
            slot.plug(swap)
        return real(path)

    if way == "reveal":
        index._set_gaps([inner])
    monkeypatch.setattr(os, "scandir", scandir)
    report = names.ScanReport()
    if way == "scan":
        report = index.scan([root], [])
    elif way == "apply":
        report = index.apply([str(slot.path / "안" / "여름 안.txt")], [])
    elif way == "folders":
        index.refresh_folders([inner], report)
    else:
        index.reveal(report)
    assert pulled and files(index) == SUMMER and report.removed == 0
    assert report.unavailable == [root] and set(status(index, "여름")) == {"unavailable"} and index.unsure
    monkeypatch.undo()
    assert index._gaps() == ([inner] if way == "reveal" else [])


def test_unplugging_before_the_folder_above_is_checked_keeps_the_names(slot, index, monkeypatch):
    root = str(slot.path)
    index.scan([root], [])
    real = index._ancestors_ok

    def check(*args):
        if slot.number is not None:
            slot.plug(None)
        return real(*args)

    monkeypatch.setattr(index, "_ancestors_ok", check)
    index.apply([str(slot.path / "안" / "여름 안.txt")], [str(slot.path / "안")])
    assert files(index) == SUMMER
    slot.plug(1)
    index.scan([root], [])
    index.refresh_folders([str(slot.path / "안")], names.ScanReport())
    assert files(index) == SUMMER


def test_folder_that_came_back_is_walked_by_the_next_change(slot, index):
    root = str(slot.path)
    index.scan([root], [])
    slot.plug(None)
    index.scan([root], [])
    (slot.home / "1" / "새 파일.txt").write_text("x", encoding="utf-8")
    slot.plug(1)
    index.apply([str(slot.path / "여름.txt")], [])
    assert files(index) == SUMMER | {"새 파일.txt"} and set(status(index, "여름")) == {None}


def test_service_looks_again_and_says_which_disk(slot, tmp_path):
    qt = QApplication.instance() or QApplication([])  # noqa: F841 - 타이머가 돈다
    service = services.NameService(tmp_path / "names.sqlite")
    done = []
    service.finished.connect(done.append)
    options = {"method": "walk"}
    service.scan_with([str(slot.path)], [], [], [], options)
    slot.plug(2)
    service.scan_with([str(slot.path)], [], [], [], options)
    assert done[-1]["swapped"] == [str(slot.path)] and done[-1]["removed"] == 0 and service._again.isActive()
    service._look_again()
    assert len(done) == 2 and service._again.isActive()
    slot.plug(1)
    service._look_again()
    assert len(done) == 3 and done[-1]["unavailable"] == [] and not service._again.isActive()
    assert files(service.index) == SUMMER
    service.shutdown()


def test_change_elsewhere_does_not_ask_an_unplugged_drive_again(slot, index, monkeypatch):
    """꺼진 서버는 물을 때마다 몇 초씩 걸린다. 다른 폴더가 바뀔 때마다 묻지 않는다."""
    other = slot.home / "다른 폴더"
    other.mkdir()
    index.scan([str(slot.path), str(other)], [])
    slot.plug(None)
    index.scan([str(slot.path), str(other)], [])
    asked, real = [], names.rules.name_root_problem
    monkeypatch.setattr(names.rules, "name_root_problem", lambda root: asked.append(os.path.normcase(root)) or real(root))
    (other / "새 글.txt").write_text("x", encoding="utf-8")
    index.apply([str(other / "새 글.txt")], [])
    assert "새 글.txt" in files(index) and os.path.normcase(slot.path) not in asked and index.unsure


def test_changes_elsewhere_do_not_put_off_looking_again(slot, tmp_path):
    qt = QApplication.instance() or QApplication([])  # noqa: F841
    service = services.NameService(tmp_path / "names.sqlite")
    slot.plug(None)
    service.scan_with([str(slot.path)], [], [], [], {"method": "walk"})
    service._again.start(5_000)
    service.apply([str(tmp_path / "x.txt")], [])
    assert service._again.remainingTime() <= 5_000
    service.shutdown()


def test_disk_number_is_the_part_every_windows_call_agrees_on():
    import ctypes
    from ctypes import wintypes

    drive, serial = os.path.splitdrive(os.path.abspath(__file__))[0] + "\\", wintypes.DWORD()
    assert ctypes.windll.kernel32.GetVolumeInformationW(drive, None, 0, ctypes.byref(serial), None, None, None, 0)
    assert names._disk(drive) == serial.value and names._disk("\\\\server\\share\\docs") is None
