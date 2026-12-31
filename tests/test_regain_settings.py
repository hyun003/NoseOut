"""켤 때 읽지 못한 settings.json이 나중에 읽힐 때. 읽지 못한 채로는 어느 순간에도 덮어쓰지 않고, 되살릴 때는 그 사이 사용자가 바꾼 것이
저장돼 있던 것보다 우선이며, 바꾸지 않은 것은 저장돼 있던 값이다. 잠금은 실제 Windows 잠금이고, 풀리거나 잠기는 순간을 고정한다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from noseout import app, prefs  # noqa: E402
from test_scope_saving import CHANGES, LISTS, REGISTERED, lab, locked  # noqa: E402,F401
from test_ui import qt, wait_for  # noqa: E402,F401

STORED = {"theme": "dark", "code_editor": "notepad", "watch": False, "transcribe": False, "result_view": "grid",
          "window_small": [140, 160, 600, 500], "window_large": [90, 90, 860, 700]}


@pytest.fixture
def lost(lab):  # noqa: F811
    """이름을 등록하고 설정을 저장해 둔 뒤, 설정 파일이 잠긴 채 앱을 켠다. unlock()으로 푼다."""
    lab.start()
    assert wait_for(lambda: lab.names() == REGISTERED)
    lab.close()
    for name, value in STORED.items():
        setattr(lab.saved, name, value)
    lab.saved.save(lab.settings_path)
    lab.disk = lab.settings_path.read_bytes()
    lock = locked(lab.settings_path)
    lock.__enter__()
    held = [lock]

    def unlock():
        if held:
            held.pop().__exit__(None, None, None)

    lab.unlock = unlock
    try:
        lab.start()
        assert lab.app.settings_lost
        yield lab
    finally:
        unlock()


def copies(lab):  # noqa: F811
    return [p.name for p in lab.base.glob("settings.json.*")]


def settle(lab):  # noqa: F811
    assert wait_for(lambda: lab.app.name_job["state"] not in ("checking", "running"))
    wait_for(lambda: False, 0.3)


def act(lab, change):  # noqa: F811
    folders = lab.app.folders
    if change == "add-exclusion":                     # 화면은 고른 범위가 비어 있는 동안 제외를 받지 않는다
        lab.app._save_exclusions([*lab.app.settings.exclusions, lab.dirs["kept"]])
    elif change in CHANGES:
        CHANGES[change][0](folders, lab)
    elif change == "theme":
        lab.app.apply_preferences({**lab.app.preferences.values(), "theme": "light"})
    elif change == "watch":
        folders.watch_box.setChecked(False)
        folders.watch_box.setChecked(True)
    elif change == "editor":
        folders.editor_box.setCurrentIndex(folders.editor_box.findData("notepad"))
        folders.editor_box.setCurrentIndex(folders.editor_box.findData(""))
    elif change == "rescan":
        folders.name_rescan_button.click()
    elif change == "index":
        lab.app.start_indexing([lab.dirs["fresh"]])
    else:
        lab.app._persist()


ENTRIES = ["add-folder", "add-exclusion", "add-code", "add-name", "add-file", "watch", "editor", "rescan", "index", "save"]
MADE = {"theme": ("theme", "light"), "watch": ("watch", True), "editor": ("code_editor", "")}


def check_merged(lab, change):  # noqa: F811
    """디스크에는 저장돼 있던 것에 이번 변경만 더해져 있다."""
    now = app.Settings.read(lab.settings_path)
    field, made = CHANGES[change][1] if change in CHANGES else None, MADE.get(change)
    for name in (*LISTS, *STORED, "hotkey", "name_method"):
        old, new = getattr(lab.saved, name), getattr(now, name)
        if made and name == made[0]:
            assert new == made[1], name
        elif name == field:
            assert new[:len(old)] == old and len(new) == len(old) + 1
        else:
            assert new == old, name


@pytest.mark.parametrize("change", ENTRIES)
def test_lock_that_ends_right_after_the_last_failed_read(lost, monkeypatch, change):
    """마지막으로 읽어 보고 실패한 바로 다음에 잠금이 풀린다: 사본을 남길 수 있고 쓸 수도 있지만, 읽은 적이 없으므로 덮어쓰지 않는다."""
    real, failed = prefs.read_settings, []

    def read(path, *args, **options):
        try:
            return real(path, *args, **options)
        except OSError:
            failed.append(1)
            lost.unlock()
            raise

    monkeypatch.setattr(prefs, "read_settings", read)
    act(lost, change)
    assert failed
    if change in ("watch", "editor"):               # 두 번 바꿨다: 둘째 때는 이미 읽힌다
        check_merged(lost, change)
    else:
        assert lost.settings_path.read_bytes() == lost.disk
    settle(lost)
    assert lost.names() == REGISTERED and not copies(lost)
    if change == "save":
        return
    act(lost, change)                                # 한 번 더 하면 저장돼 있던 설정에 더해진다
    check_merged(lost, change)
    settle(lost)
    fresh = {"fresh.txt"} if change in ("add-folder", "add-code", "add-name") else set()
    assert lost.names() == (REGISTERED - {"kept.txt"} if change == "add-exclusion" else REGISTERED | fresh)
    assert not lost.app.settings_lost and not copies(lost)


@pytest.mark.parametrize("change", ["add-folder", "add-name", "theme", "watch", "editor", "save"])
def test_lock_that_comes_back_right_after_the_settings_are_read(lost, monkeypatch, change):
    """되살린 직후 다시 잠겨 저장하지 못한다: 되살린 설정으로 이어 가고, 파일과 이름은 그대로다."""
    lost.unlock()
    real, again = prefs.read_settings, locked(lost.settings_path)

    def read(path, *args, **options):
        data = real(path, *args, **options)
        monkeypatch.setattr(prefs, "read_settings", real)
        again.__enter__()
        return data

    monkeypatch.setattr(prefs, "read_settings", read)
    try:
        act(lost, change)
        settle(lost)
        assert lost.names() == REGISTERED
        if change != "save":
            assert not lost.app.settings_lost and lost.app.settings.folders == lost.saved.folders
    finally:
        again.__exit__(None, None, None)
    assert lost.settings_path.read_bytes() == lost.disk and not copies(lost)


@pytest.mark.parametrize("change", ["add-folder"])
def test_damaged_file_that_is_repaired_just_before_saving(lost, monkeypatch, change):
    """깨진 줄 알고 저장하려는 순간 동기화 프로그램 등이 온전한 파일로 바꿔 놓는다: 덮어쓰지 않는다."""
    lost.unlock()
    lost.settings_path.write_bytes(lost.disk[:50])
    real, reads = prefs.read_settings, []

    def read(path, *args, **options):
        data = real(path, *args, **options)
        reads.append(data)
        if len(reads) == turn:
            path.write_bytes(lost.disk)
        return data

    for turn in (1, 2):                              # 되살려 보려고 읽은 뒤, 쓰기 직전에 읽은 뒤
        del reads[:]
        lost.app.settings_lost = "damaged"
        lost.settings_path.write_bytes(lost.disk[:50])
        monkeypatch.setattr(prefs, "read_settings", read)
        act(lost, change)
        monkeypatch.setattr(prefs, "read_settings", real)
        assert len(reads) >= turn and lost.settings_path.read_bytes() == lost.disk
    settle(lost)
    assert lost.names() == REGISTERED
    act(lost, change)
    check_merged(lost, change)


def test_damaged_file_is_replaced_after_exactly_its_content_is_kept(lost):
    lost.unlock()
    lost.settings_path.write_bytes(b"{broken")
    act(lost, "add-folder")
    assert app.Settings.read(lost.settings_path).folders == [lost.dirs["fresh"]]
    assert (lost.base / "settings.json.bad").read_bytes() == b"{broken" and copies(lost) == ["settings.json.bad"]
