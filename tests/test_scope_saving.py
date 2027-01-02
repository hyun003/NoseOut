"""설정 파일을 저장하지 못한 범위 변경: 저장에 성공하기 전에는 설정·화면의 목록·이름 목록이 그대로다. 잠금은 실제 Windows 잠금이다."""

import contextlib
import ctypes
import os
from ctypes import wintypes

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from noseout import app, names, ntfs, prefs, services  # noqa: E402
from test_ntfs import FakeHelper, FakeJournal, FakeVolume  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401

LISTS = ("folders", "code_folders", "exclusions", "name_folders", "extra_files")


@contextlib.contextmanager
def locked(path: Path):
    """다른 프로그램이 공유를 허용하지 않고 연 파일: 읽지도 바꿔 넣지도 못한다."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)      # GENERIC_READ, 공유 없음, OPEN_EXISTING
    assert handle != wintypes.HANDLE(-1).value, ctypes.get_last_error()
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


class Lab:
    def __init__(self, qt_app, tmp_path: Path, method: str):
        self.base, self.settings_path = tmp_path / "home", tmp_path / "home" / "settings.json"
        self.dirs = {}
        journal = self.journal = FakeJournal()
        for number, name in enumerate(("docs", "docs/kept", "docs/hidden", "code", "drive", "fresh")):
            folder = tmp_path / name
            folder.mkdir()
            (folder / f"{folder.name}.txt").write_text("x", encoding="utf-8")
            journal.folder(10 + number, folder)
            self.dirs[folder.name] = str(folder)
        d = self.dirs
        self.extra = str(Path(d["drive"]) / "drive.txt")
        self.more = str(Path(d["fresh"]) / "fresh.txt")
        self.saved = app.Settings(folders=[d["docs"]], exclusions=[d["hidden"]], code_folders=[d["code"]],
                                  name_folders=[d["drive"]], extra_files=[self.extra], name_method=method,
                                  update_check="off")      # 켜면 새 버전 알림을 묻고 물은 횟수를 적는다: 여기서 견주는 설정이 달라진다
        self.saved.save(self.settings_path)
        volume = os.path.splitdrive(str(tmp_path))[0] + "\\"
        self.qt = qt_app
        self.backend = {"volume_factory": lambda r: FakeVolume(journal), "volume_of": lambda p: (volume, ""),
                        "helper": FakeHelper(error=ntfs.HelperDenied("거절"))}      # 관리자 권한을 거절한 PC: 폴더 순회로 등록
        self.app = None

    def start(self) -> None:
        self.app = app.App(self.qt, self.base, index_factory=FakeEmbedder, register_hotkey=False, setup=False,
                           startup=prefs.Startup(prefs.MemoryRun(), exe=""), name_backend=self.backend)
        self.scans = []
        self.app.name_scan_with.connect(lambda *args: self.scans.append(args))
        self.app.start()

    def close(self) -> None:
        if self.app is not None:
            self.app.quit()
            self.app = None

    def names(self) -> set[str]:
        if not (self.base / "names.sqlite").exists():
            return set()
        reader = names.NameIndex(self.base / "names.sqlite", readonly=True)
        try:
            files = reader.db.execute("SELECT path FROM entries WHERE path LIKE '%.txt'") if reader.ready() else []
            return {Path(p).name for (p,) in files}
        finally:
            reader.close()

    def shown(self) -> dict:
        f = self.app.folders
        return {"folders": f.folders(), "code_folders": f.code_folders(), "exclusions": f.exclusions(),
                "name_folders": f.name_folders(), "extra_files": f.extra_files(), "name_method": f.method_box.currentData()}


REGISTERED = {"docs.txt", "kept.txt", "code.txt", "drive.txt"}


def remove(widget, action) -> None:
    widget.item(0).setSelected(True)
    action()


# 이름 → (사용자가 하는 일, 저장에 성공하면 바뀌는 설정)
CHANGES = {
    "add-folder": (lambda f, lab: f.add_folder(lab.dirs["fresh"]), "folders"),
    "remove-folder": (lambda f, lab: remove(f.list, f.remove_folder), "folders"),
    "add-exclusion": (lambda f, lab: f.add_exclusion(lab.dirs["kept"]), "exclusions"),
    "remove-exclusion": (lambda f, lab: remove(f.excluded_list, f.remove_exclusion), "exclusions"),
    "add-code": (lambda f, lab: f.add_code_folder(lab.dirs["fresh"]), "code_folders"),
    "remove-code": (lambda f, lab: remove(f.code_list, f.remove_code_folder), "code_folders"),
    "add-name": (lambda f, lab: f.add_name_folder(lab.dirs["fresh"]), "name_folders"),
    "remove-name": (lambda f, lab: remove(f.name_list, f.remove_name_folder), "name_folders"),
    "remove-file": (lambda f, lab: remove(f.extra_list, f.remove_extra), "extra_files"),
    "add-file": (lambda f, lab: lab.app.analyze_file(lab.more), "extra_files"),
    "method": (lambda f, lab: f.method_box.setCurrentIndex(f.method_box.findData(
        "auto" if lab.saved.name_method == "walk" else "walk")), "name_method"),
}


@pytest.fixture
def lab(qt, tmp_path, monkeypatch, request):  # noqa: F811
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    monkeypatch.setattr(app.FoldersDialog, "warn_folder", lambda self, problem: pytest.fail(problem))
    lab = Lab(qt, tmp_path, getattr(request, "param", "walk"))
    yield lab
    lab.close()


@pytest.mark.parametrize("lab", ["walk", "auto", "ntfs"], indirect=True)
@pytest.mark.parametrize("change", CHANGES)
def test_an_unsaved_change_leaves_the_scope_and_the_names(lab, change):
    act, field = CHANGES[change]
    lab.start()
    assert wait_for(lambda: lab.names() == REGISTERED)
    before, disk = lab.shown(), lab.settings_path.read_bytes()
    scans = len(lab.scans)
    with locked(lab.settings_path):
        act(lab.app.folders, lab)
        assert len(lab.scans) == scans                       # 저장하지 못한 범위로 이름 목록을 맞추지 않는다
        assert lab.shown() == before and lab.app.settings == lab.saved
        assert "적용하지 않았습니다" in lab.app.window.notice.text() and not lab.app.window.notice.isHidden()
        wait_for(lambda: False, 0.3)
        assert lab.names() == REGISTERED
        lab.app._scan_names()                                # 뒤이은 '다시 등록'도 저장된 범위로 한다
        assert wait_for(lambda: lab.app.name_job["state"] not in ("checking", "running"))
        assert lab.names() == REGISTERED
    assert lab.settings_path.read_bytes() == disk
    act(lab.app.folders, lab)                                # 잠금이 풀리면 같은 일을 다시 할 수 있다
    now = app.Settings.read(lab.settings_path)
    assert getattr(now, field) != getattr(lab.saved, field) and now == lab.app.settings
    assert lab.shown()[field] == getattr(now, field)


@pytest.mark.parametrize("lab", ["walk", "auto", "ntfs"], indirect=True)
@pytest.mark.parametrize("change", ["add-folder", "add-code", "add-name", "add-file", "method", "rescan", "check", "index"])
def test_a_change_while_the_settings_cannot_be_read_keeps_the_names(lab, change):
    """앱을 켤 때부터 설정 파일이 잠겨 있으면 화면의 범위가 비어 있다. 여기에 폴더를 추가해도 등록해 둔 이름은 남는다."""
    lab.start()
    assert wait_for(lambda: lab.names() == REGISTERED)
    lab.close()
    disk = lab.settings_path.read_bytes()
    with locked(lab.settings_path):
        lab.start()
        assert lab.app.settings_lost and lab.app.settings.folders == []
        folders = lab.app.folders
        if change == "rescan":
            folders.name_rescan_button.click()
            assert "그대로" in folders.name_state.text()
        elif change == "check":
            folders.walk_check_button.click()
        elif change == "index":
            lab.app.start_indexing([lab.dirs["fresh"]])
        elif change == "method":
            folders.method_box.setCurrentIndex(folders.method_box.findData("ntfs"))
        else:
            CHANGES[change][0](folders, lab)
        wait_for(lambda: False, 0.4)
        assert lab.scans == [] and lab.names() == REGISTERED
        assert lab.app.settings == app.Settings() and lab.app.settings_lost
        lab.close()
    assert lab.settings_path.read_bytes() == disk
    lab.start()                                              # 잠금이 풀린 뒤 다시 켜면 모두 그대로다
    assert lab.shown() == {field: getattr(lab.saved, field) for field in (*LISTS, "name_method")}
    assert wait_for(lambda: lab.scans and lab.app.name_job["state"] not in ("checking", "running"))
    assert lab.names() == REGISTERED


def test_first_setup_that_cannot_be_saved_is_not_applied(qt, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    folder = tmp_path / "docs"
    folder.mkdir()
    monkeypatch.setattr(app, "setup_candidates", lambda: [("문서", str(folder))])
    application = app.App(qt, tmp_path / "home", index_factory=FakeEmbedder, register_hotkey=False, setup=True,
                          startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    try:
        started = []
        monkeypatch.setattr(application, "start_indexing", started.append)
        monkeypatch.setattr(application, "_scan_names", lambda **_: started.append("names"))
        application.setup.drive_box.setChecked(False)
        assert application.setup.chosen() == [] and not application.setup.ok_button.isEnabled()      # 미리 고른 것이 없다
        application.setup.rows[0].box.setChecked(True)
        real = app.Settings.save

        def full(self, path):
            raise OSError(28, "디스크 가득 참")

        monkeypatch.setattr(app.Settings, "save", full)
        application._setup_accepted()
        assert started == [] and application.settings.folders == [] and application.folders.folders() == []
        monkeypatch.setattr(app.Settings, "save", real)
        application._setup_accepted()
        assert started == ["names", [str(folder)]] and application.folders.folders() == [str(folder)]
    finally:
        application.quit()


@pytest.mark.parametrize("lab, change", [
    *((method, change) for method in ("walk", "auto", "ntfs")
      for change in ("add-folder", "add-code", "add-name", "add-file", "theme", "watch", "rescan")),
    ("auto", "method"), ("ntfs", "method")], indirect=["lab"])
def test_a_change_after_the_lock_is_gone_adds_to_the_saved_settings(lab, change):
    """켤 때 잠겨 있던 설정 파일이 그 사이 풀렸으면, 빈 범위가 아니라 저장된 설정에 이번 변경을 더한다."""
    lab.start()
    assert wait_for(lambda: lab.names() == REGISTERED)
    lab.close()
    with locked(lab.settings_path):
        lab.start()
        assert lab.app.settings_lost
    if change == "theme":
        assert lab.app.apply_preferences({**lab.app.preferences.values(), "theme": "dark"}) is None
    elif change == "watch":
        lab.app.folders.watch_box.setChecked(not lab.app.folders.watch_box.isChecked())
    else:
        CHANGES[change][0](lab.app.folders, lab) if change in CHANGES else lab.app.folders.name_rescan_button.click()
    now, field = app.Settings.read(lab.settings_path), CHANGES[change][1] if change in CHANGES else change
    for name in (*LISTS, "name_method", "watch", "hotkey", "theme"):
        old, new = getattr(lab.saved, name), getattr(now, name)
        if name == field:
            assert new != old and (not isinstance(old, list) or new[:len(old)] == old)
        else:
            assert new == old, name
    assert not lab.app.settings_lost
    assert lab.shown() == {name: getattr(now, name) for name in (*LISTS, "name_method")}
    lab.app._scan_names()
    fresh = {"fresh.txt"} if change in ("add-folder", "add-code", "add-name") else set()
    assert wait_for(lambda: lab.names() == REGISTERED | fresh)
    wait_for(lambda: False, 0.3)
    assert lab.names() == REGISTERED | fresh
