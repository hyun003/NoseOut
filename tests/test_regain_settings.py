"""켤 때 읽지 못한 settings.json이 나중에 읽힐 때. 읽지 못한 채로는 어느 순간에도 덮어쓰지 않고, 되살릴 때는 그 사이 사용자가 바꾼 것이
저장돼 있던 것보다 우선이며, 바꾸지 않은 것은 저장돼 있던 값이다. 잠금은 실제 Windows 잠금이고, 풀리거나 잠기는 순간을 고정한다."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from noseout import app, prefs, updates  # noqa: E402
from parts_shop import Shop  # noqa: E402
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


ENTRIES = ["add-folder", "add-exclusion", "add-code", "add-name", "add-file", "theme", "watch", "editor", "rescan", "index", "save"]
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


@pytest.mark.parametrize("change", ["add-folder", "theme"])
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


# 사용자가 바꾼 것과 바꾸지 않은 것


def test_input_that_is_not_applied_yet_survives(lost):
    """설정 창에서 고르고 적용하기 전에 폴더를 추가한다: 손댄 입력은 남고, 손대지 않은 입력은 저장돼 있던 값이 된다."""
    dialog = lost.app.preferences
    dialog.theme_box.setCurrentIndex(dialog.theme_box.findData("light"))
    dialog.start_mode.setCurrentIndex(1)
    dialog.start_mode.setCurrentIndex(0)
    dialog.speech_box.setChecked(False)
    dialog.speech_box.setChecked(True)              # 기본값으로 되돌렸어도 사용자가 고른 것이다(저장돼 있던 값은 끔)
    lost.unlock()
    act(lost, "add-folder")
    values = dialog.values()
    assert (values["theme"], values["transcribe"], values["result_view"]) == ("light", True, "grid")
    assert dialog.pending() and dialog.apply_button.isEnabled()
    assert app.Settings.read(lost.settings_path).theme == "dark"            # 아직 적용하지 않았다
    dialog.apply_button.click()
    now = app.Settings.read(lost.settings_path)
    assert (now.theme, now.transcribe, now.result_view, now.start_in_tray) == ("light", True, "grid", False)
    assert now.folders == [*lost.saved.folders, lost.dirs["fresh"]] and not dialog.pending()


def test_apply_itself_brings_the_settings_back(lost):
    dialog = lost.app.preferences
    dialog.speech_box.setChecked(False)
    dialog.speech_box.setChecked(True)
    dialog.view_box.setCurrentIndex(dialog.view_box.findData("grid"))
    dialog.theme_box.setCurrentIndex(dialog.theme_box.findData("light"))
    assert dialog.apply_button.isEnabled()
    dialog.warn = lambda title, text: None
    dialog.apply_button.click()                      # 아직 잠겨 있다: 입력은 그대로 남는다
    assert dialog.values()["theme"] == "light" and dialog.pending()
    lost.unlock()
    dialog.apply_button.click()
    now = app.Settings.read(lost.settings_path)
    assert (now.theme, now.result_view, now.transcribe, now.watch) == ("light", "grid", True, False)
    assert now.folders == lost.saved.folders


def test_cancelled_input_does_not_come_back(lost):
    dialog = lost.app.preferences
    dialog.theme_box.setCurrentIndex(dialog.theme_box.findData("light"))
    dialog.cancel_button.click()
    lost.unlock()
    act(lost, "add-folder")
    assert dialog.values()["theme"] == "dark" and not dialog.pending()


@pytest.mark.parametrize("stored, chosen", [(True, [False]), (False, [False, True])])
@pytest.mark.parametrize("then", ["add-folder", "theme", "rescan"])
def test_automatic_updates_switched_while_locked(lost, stored, chosen, then):
    lost.unlock()
    lost.saved.watch = stored
    lost.saved.save(lost.settings_path)
    with locked(lost.settings_path):
        for on in chosen:
            lost.app.folders.watch_box.setChecked(on)
        assert lost.app.settings.watch == chosen[-1] and lost.app.settings_lost
        assert "다음에 설정을 저장할 때" in lost.app.window.notice.text()
    act(lost, then)
    assert lost.app.folders.watch_box.isChecked() == lost.app.settings.watch == lost.app.watch.enabled == chosen[-1]
    assert app.Settings.read(lost.settings_path).watch == chosen[-1]


@pytest.mark.parametrize("shown", ["small", "large", "hidden"])
def test_window_that_was_not_moved_goes_back_to_the_stored_place(lost, monkeypatch, shown):
    """창을 띄우기만 했다: 되살린 뒤 테마를 적용하고, 숨기고, 꺼도 저장돼 있던 자리가 남는다."""
    window = lost.app.window
    monkeypatch.setattr(app, "SETTLE_SECONDS", 0.0, raising=False)
    window._settled_at = 0.0
    if shown == "large":
        window.open_preview()
    elif shown == "hidden":
        window.hide()
    lost.unlock()
    act(lost, "theme")
    want = (lost.saved.window_small, lost.saved.window_large)

    def stored():
        now = app.Settings.read(lost.settings_path)
        return now.window_small, now.window_large

    assert stored() == want
    window.summon()
    if shown == "large":
        window.close_preview()
    x, y, w, h = prefs.fit_rect(want[0], app.screen_rects(), app.SMALL_SIZE)
    assert window.geometry().getRect() == (x, y, w, h)
    window.hide()
    assert stored() == want
    lost.close()
    assert stored() == want


def test_window_the_user_moved_wins(lost):
    window = lost.app.window
    window._settled_at = 0.0
    window.setGeometry(30, 60, 640, 520)             # 옮기고 크기를 바꿨다. 미리보기는 열지 않았다
    lost.unlock()
    act(lost, "add-folder")
    assert window.geometry().getRect() == (30, 60, 640, 520)
    window.hide()
    now = app.Settings.read(lost.settings_path)
    assert now.window_small == [30, 60, 640, 520] and now.window_large == lost.saved.window_large
    window.summon()
    window._settled_at = 0.0
    window.setGeometry(44, 66, 640, 520)                              # 되살린 뒤에 옮긴 것도 남는다
    window.hide()
    assert app.Settings.read(lost.settings_path).window_small == [44, 66, 640, 520]


# 새 버전 알림(updates.py)의 값


@pytest.fixture
def github(monkeypatch):
    """컴퓨터 안의 서버. 앱은 아주 자주 살핀다."""
    shop = Shop()
    shop.goods["/latest"] = b'{"tag_name": "v9.9.9", "draft": false, "prerelease": false}'
    monkeypatch.setattr(updates, "ADDRESS", shop.url + "/latest")
    monkeypatch.setattr(updates, "EVERY_MS", 10)
    monkeypatch.setattr(updates.ask, "__defaults__", (lambda url: url.host() == "127.0.0.1",))
    yield shop
    shop.close()


def store_again(lab, **values):  # noqa: F811
    """잠긴 채 켜졌던 파일의 값을 바꾸고 다시 잠글 수 있게 준다."""
    lab.unlock()
    for name, value in values.items():
        setattr(lab.saved, name, value)
    lab.saved.save(lab.settings_path)
    lab.app.updates._timer.setInterval(10)
    return locked(lab.settings_path)


@pytest.mark.parametrize("then", ["add-folder", "theme", "watch", "rescan"])
@pytest.mark.parametrize("state", ["ask", "off", "on"])
def test_no_connection_unless_the_stored_settings_allow_it(lost, github, state, then):
    stored = {"update_check": state, "update_asks": updates.ASKS, "first_day": "2026-12-01"}
    with store_again(lost, **stored):
        wait_for(lambda: False, 0.3)
        assert lost.app.updates.state() == "ask" and not github.asked
    act(lost, then)
    assert lost.app.updates.state() == state
    wait_for(lambda: github.asked, 10 if state == "on" else 0.3)
    wait_for(lambda: not lost.app.updates._busy, 10)
    wait_for(lambda: False, 0.1)
    assert len(github.asked) == (state == "on")
    act(lost, "theme")
    now = app.Settings.read(lost.settings_path)
    assert {name: getattr(now, name) for name in stored} == stored and now.update_latest == ("v9.9.9" if state == "on" else "")


@pytest.mark.parametrize("stored, chosen, want", [("off", [True, False], "off"), ("on", [True, False], "off"), ("ask", [True, False], "ask"),
                                                  ("off", [True], "on")])
def test_update_box_touched_while_locked(lost, github, stored, chosen, want):
    """켰다가 다시 끈 것은 끈 것이다: 저장돼 있던 '켬'으로 접속하지도, '끔'을 지우고 다시 묻지도 않는다."""
    dialog = lost.app.preferences
    with store_again(lost, update_check=stored):
        for on in chosen:
            dialog.update_row.box.setChecked(on)
        dialog.theme_box.setCurrentIndex(dialog.theme_box.findData("light"))
    assert dialog.apply_now()
    now = app.Settings.read(lost.settings_path)
    assert (now.update_check, now.theme) == (want, "light") and not dialog.pending()
    assert dialog.update_row.box.isChecked() == (want == "on")
    if want == "on":
        assert wait_for(lambda: github.asked, 10) and wait_for(lambda: not lost.app.updates._busy, 10)
    wait_for(lambda: False, 0.3)
    assert len(github.asked) == (want == "on")


def test_the_search_window_follows_the_stored_settings(lost, github):
    """되살리는 바로 그때, 열려 있던 창에 저장돼 있던 대로 묻거나 알린다."""
    line = lost.app.window.update_line
    with store_again(lost, update_check="on", update_latest="v9.9.9", update_tried=time.time(), update_asks=0):
        wait_for(lambda: False, 0.1)
        assert line.isHidden()
    lost.app._regain_settings()
    assert line.isVisible() and line.go.isVisible() and "9.9.9" in line.text.text()
    wait_for(lambda: False, 0.2)
    assert line.isVisible() and not github.asked


@pytest.mark.parametrize("then", ["add-folder", "theme", "watch"])
def test_people_who_used_it_before_are_asked_after_the_settings_come_back(lost, github, then):
    """이 기능이 생기기 전의 설정이다: 고른 폴더가 있고 처음 쓴 날이 없다. 하던 저장을 마친 뒤에 묻는다."""
    line = lost.app.window.update_line
    with store_again(lost, update_check="ask", update_asks=0, first_day=""):
        wait_for(lambda: False, 0.1)
        assert line.isHidden()
    act(lost, then)
    assert wait_for(line.isVisible, 5) and line.yes.isVisible()
    now = app.Settings.read(lost.settings_path)
    assert (now.update_asks, now.first_day, now.update_check) == (1, "", "ask") and not github.asked
    assert now.folders[:len(lost.saved.folders)] == lost.saved.folders


def test_check_now_while_locked_is_remembered(lost, github):
    """누른 [지금 확인]은 잠긴 채로도 되고, 확인한 때는 되살린 설정에 남아 하루 한 번의 확인이 바로 뒤따르지 않는다."""
    with store_again(lost, update_check="on"):
        lost.app.updates.check_now()
        assert wait_for(lambda: not lost.app.updates.checking())
        checked = lost.app.settings.update_checked
        assert checked and len(github.asked) == 1
    act(lost, "add-folder")
    now = app.Settings.read(lost.settings_path)
    assert (now.update_check, now.update_checked, now.update_latest) == ("on", checked, "v9.9.9") and 0 < now.update_tried <= checked
    wait_for(lambda: False, 0.3)
    assert len(github.asked) == 1
