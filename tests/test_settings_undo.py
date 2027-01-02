"""설정 창에서 뺀 것 되돌리기, 저장하지 못했을 때, 뺀 범위의 이름. 가짜 폴더와 가짜 엔진만 쓴다."""

import contextlib
import errno
import os
import threading
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, hotkey, names, prefs, start  # noqa: E402
from test_first_run import fill, home, wait_for  # noqa: E402,F401
from test_settings import FakeKeys, make_app, press, saved  # noqa: E402,F401
from test_ui import qt  # noqa: E402,F401

LISTS = [("included", "folders"), ("coding", "code_folders"), ("naming", "name_folders"), ("excluded", "exclusions"), ("picked", "extra_files")]


@contextlib.contextmanager
def full_disk():
    """저장할 자리가 없다."""
    real = prefs.atomic_write

    def write(path, text):
        raise OSError(errno.ENOSPC, "디스크 공간이 부족합니다")
    prefs.atomic_write = write
    try:
        yield
    finally:
        prefs.atomic_write = real


@pytest.fixture
def five(home):  # noqa: F811
    """다섯 목록에 셋씩 든 앱."""
    docs = home.places["문서"]
    made = {}
    for part, field in LISTS:
        made[field] = []
        for name in "가나다":
            place = docs / f"{part} {name}"
            if field == "extra_files":
                place.write_text("글", encoding="utf-8")
            else:
                place.mkdir()
            made[field].append(str(place))
    app.Settings(**{**made, "folders": [str(docs), *made["folders"]]}, update_check="off").save(home.settings)
    one = home(setup=False)
    one.show_settings("code")
    return one


def remove(section, path) -> None:
    section.list.setCurrentRow(section.paths().index(path))
    section.remove_button.click()


def text(section) -> str:
    return section.undo.text.text()


@pytest.mark.parametrize("part, field", LISTS)
def test_each_removal_comes_back_from_the_last_one(five, part, field):
    """빼고, 더하고, 더한 것을 빼도 모두 되돌릴 수 있고, 안내에는 지금 누르면 돌아올 것의 이름이 나온다."""
    section = getattr(five.folders, part)
    first, *rest = section.paths()
    added = first + " 더한 것"
    Path(added).write_text("글", encoding="utf-8") if field == "extra_files" else Path(added).mkdir()
    remove(section, rest[0])
    assert section.put(added) and section.undo.isVisible()
    remove(section, added)
    remove(section, first)
    assert section.paths() == rest[1:] and Path(first).name in text(section)
    section.undo.button.click()
    assert section.paths() == [first, *rest[1:]] and Path(added).name in text(section)
    section.undo.button.click()
    assert section.paths() == [first, *rest[1:], added] and Path(rest[0]).name in text(section)       # 더한 것이 돌아와 그대로 남는다
    section.undo.button.click()
    assert section.paths() == getattr(five.settings, field) == [first, *rest, added] and section.undo.isHidden()


def test_a_folder_put_back_by_hand_does_not_hide_the_next_undo(five):
    section = five.folders.coding
    first, second, third = section.paths()
    remove(section, first)
    assert section.put(first) and section.undo.isHidden()               # 되돌릴 것이 없다
    remove(section, second)
    assert section.undo.isVisible() and Path(second).name in text(section)
    section.undo.button.click()
    assert section.paths() == [second, third, first]


@pytest.mark.parametrize("part, field", LISTS)
def test_an_undo_that_cannot_be_saved_can_be_pressed_again(five, part, field):
    section = getattr(five.folders, part)
    before = section.paths()
    remove(section, before[1])
    now = section.paths()
    with full_disk():
        section.undo.button.click()
        assert section.paths() == getattr(five.settings, field) == now
        assert section.undo.isVisible() and section.undo.button.isVisible() and Path(before[1]).name in text(section)
        assert "디스크 공간이 부족합니다" in section.problem.text() and section.problem.isVisible()
    section.undo.button.click()
    assert section.paths() == getattr(five.settings, field) == before and section.undo.isHidden() and section.problem.isHidden()


def test_undo_button_pressed_while_another_removal_arrives(five):
    """누르고 있는 동안 되돌릴 것이 바뀌면 바뀐 것을 되돌리지 않는다."""
    section = five.folders.coding
    first, second, third = section.paths()
    remove(section, first)
    QApplication.processEvents()
    QTest.mousePress(section.undo.button, Qt.MouseButton.LeftButton)
    remove(section, second)
    QTest.mouseRelease(section.undo.button, Qt.MouseButton.LeftButton)
    assert section.paths() == [third]


def test_defaults_twice_keep_the_first_undo(make_app):  # noqa: F811
    one, base = make_app(app.Settings(theme="dark", hotkey="Ctrl+Alt+K", update_check="off", window_small=[10, 40, 700, 500]))
    dialog = one.preferences
    one.show_settings("general")
    dialog.general_fold.unfold()
    before = saved(base)
    dialog.defaults_button.click()
    dialog.defaults_button.click()
    told = dialog.general_undo.text.text()
    assert "이미 모두 처음 값입니다" in told and "밝기" in told and dialog.general_undo.button.isVisible()
    dialog.reset_window_button.click()                                 # 다른 일도 앞의 것을 밀어내지 않는다
    with full_disk():
        dialog.general_undo.button.click()
        assert "저장하지 못했습니다" in dialog.general_undo.text.text() and dialog.general_undo.button.isVisible()
        assert saved(base)["window_small"] == []
    dialog.general_undo.button.click()
    assert saved(base)["window_small"] == [10, 40, 700, 500] and saved(base)["theme"] == "system"
    dialog.general_undo.button.click()
    assert saved(base) == before and dialog.general_undo.isHidden()


# 저장하지 못했을 때


def changes(folders):
    docs = folders.folders()[0]
    new = str(Path(docs) / "새 폴더")
    Path(new).mkdir(exist_ok=True)
    return {
        "watch": (lambda: folders.watch_box.setChecked(False), folders.watch_row),
        "code_editor": (lambda: folders.editor_box.setCurrentIndex(folders.editor_box.findData("notepad")), folders.editor_row),
        "name_method": (lambda: folders.method_box.setCurrentIndex(folders.method_box.findData("walk")), folders.method_row),
        "folders": (lambda: folders.add_folder(new), folders.included), "name_folders": (lambda: folders.add_name_folder(new), folders.naming),
        "code_folders": (lambda: folders.add_code_folder(new), folders.coding), "exclusions": (lambda: folders.add_exclusion(new), folders.excluded),
        "extra_files": (lambda: remove(folders.picked, folders.picked.paths()[0]), folders.picked)}


@pytest.mark.parametrize("name", ["watch", "code_editor", "name_method", "folders", "name_folders", "code_folders", "exclusions", "extra_files"])
def test_what_cannot_be_saved_goes_back_and_says_why_in_place(five, name):
    """화면, 실제 동작, 파일이 모두 앞의 값이고, 까닭은 바꾼 자리에만 나온다. 저장할 수 있게 되면 같은 일을 다시 할 수 있고 까닭은 없어진다."""
    folders = five.folders
    act, place = changes(folders)[name]
    before = five.settings
    with full_disk():
        act()
        assert five.settings == before == app.Settings.read(five.settings_path)
        assert five.watch.enabled and five.window.code_editor == "" and folders.watch_box.isChecked() and folders.editor_box.currentData() == ""
        assert place.problem.isVisible() and "디스크 공간이 부족합니다" in place.problem.text() and "적용하지 않았습니다" in place.problem.text()
        assert not any(other.problem.isVisible() for other in folders.places.values() if other is not place)
        assert five.window.notice.isHidden()                           # 설정 창에서 바꾼 것이다: 검색 창에 적지 않는다
    act()
    assert getattr(five.settings, name) != getattr(before, name) and five.settings == app.Settings.read(five.settings_path)
    assert place.problem.isHidden()


def test_saving_trouble_does_not_sit_next_to_the_hotkey_button(make_app, tmp_path):  # noqa: F811
    """검색 창의 알림은 까닭마다 한 줄이다: 저장하지 못했다는 글 옆에는 '단축키 바꾸기'가 없고, 저장되면 그 글만 없어진다."""
    one, _ = make_app(app.Settings(update_check="off"), keys=FakeKeys([hotkey.DEFAULT]))
    one.hotkey.register()
    one._hotkey_notice()
    notice = one.window.notice
    with full_disk():
        assert not one._change_settings(extra_files=[str(tmp_path / "a.txt")])      # 설정 창 밖에서 바꿨다
        _, said, button = notice.rows["save"]
        assert "저장하지 못했습니다" in said.text() and button.isHidden()
        _, said, button = notice.rows["hotkey"]
        assert said.text().startswith("단축키") and not button.isHidden() and button.text() == start.GO["hotkey"]
    assert one._change_settings(extra_files=[str(tmp_path / "a.txt")])
    assert notice.rows["save"][0].isHidden() and not notice.rows["hotkey"][0].isHidden() and "저장" not in notice.text()


# 단축키


@pytest.mark.parametrize("how", ["same", "default", "all"])
def test_the_same_hotkey_is_tried_again_when_it_is_not_registered(make_app, how):  # noqa: F811
    """켤 때 다른 프로그램이 쓰고 있었다. 그 프로그램이 놓은 뒤에는 같은 단축키를 다시 넣기만 해도 된다."""
    keys = FakeKeys([hotkey.DEFAULT])
    one, _ = make_app(app.Settings(update_check="off"), keys=keys)
    dialog = one.preferences
    one.show_settings("general")
    act = {"same": lambda: press(dialog, hotkey.DEFAULT), "default": dialog.hotkey_default.click, "all": dialog.restore_defaults}[how]
    assert not one.hotkey.registered and not one.window.notice.isHidden()
    act()
    assert dialog.hotkey_note.isVisible() and "쓸 수 없습니다" in dialog.hotkey_note.text()      # 아직 쓰고 있다
    keys.taken.clear()
    act()
    assert one.hotkey.registered and keys.combos() == {hotkey.parse(hotkey.DEFAULT)}
    assert dialog.hotkey_note.isHidden() and one.window.notice.isHidden()


# 뺀 범위의 이름


def entries(one) -> set[str]:
    with contextlib.closing(names.NameIndex(one.names_db, readonly=True)) as index:
        return {path for (path,) in index.db.execute("SELECT path FROM entries WHERE is_dir = 0")} if index.ready() else set()


def quiet(one) -> bool:
    return wait_for(lambda: not one.names.busy and one.name_job["state"] == "done" and not one._stats_busy and not one._stats_again)


@pytest.fixture
def named(home):  # noqa: F811
    """이름으로만 찾는 곳이 둘."""
    for place in ("사진", "문서"):
        fill(home.places[place], 2, place)
    app.Settings(name_folders=[str(home.places["사진"]), str(home.places["문서"])], update_check="off", name_method="walk").save(home.settings)
    one = home(setup=False)
    one.photos = home.places["사진"]
    assert quiet(one) and len(entries(one)) == 4
    one.show_settings("folders")
    return one


def test_a_check_that_was_already_on_its_way_does_not_add_to_a_removed_range(named):
    """뺀 순간 이미 줄을 서 있던 확인(감시, 변경 기록, 날짜 채우기)이 옛 범위로 새 이름을 더하지 않는다."""
    photos, new = named.photos, named.photos / "뺀 뒤에 생긴 것.txt"
    gate, blocker = threading.Event(), threading.Event()
    named.names.changed.connect(lambda: (blocker.set(), gate.wait(5)), Qt.ConnectionType.DirectConnection)
    (photos / "사진 9.txt").write_text("글", encoding="utf-8")
    named.name_apply.emit([str(photos / "사진 9.txt")], [])        # 이름 스레드가 이것을 하는 동안
    assert blocker.wait(5)
    new.write_text("글", encoding="utf-8")
    named.name_apply.emit([str(new)], [])                         # 다음 확인이 줄을 섰고
    remove(named.folders.naming, str(photos))                     # 그 뒤에 뺐다
    seen = []
    named.names.changed.connect(lambda: seen.append(str(new) in entries(named)), Qt.ConnectionType.DirectConnection)
    gate.set()
    assert quiet(named)
    assert not any(seen) and str(new) not in entries(named) and str(photos / "사진 0.txt") in entries(named)


@pytest.mark.parametrize("method", ["walk", "auto"])
def test_a_removed_range_gets_no_new_names_and_is_not_counted(named, method):
    """뺀 뒤에 그 안에 생긴 파일은 모으지 않고, 현황의 수에서도 뺀다. 되돌리면 전에 모은 것이 그대로 나오고, 그 사이 생긴 것도 모은다."""
    folders, photos = named.folders, named.photos
    if method == "auto":
        folders.method_box.setCurrentIndex(folders.method_box.findData("auto"))
        assert quiet(named)
    remove(folders.naming, str(photos))
    (photos / "뺀 뒤에 생긴 것.txt").write_text("글", encoding="utf-8")
    assert quiet(named)
    folders.name_rescan_button.click()
    assert quiet(named)
    assert str(photos / "뺀 뒤에 생긴 것.txt") not in entries(named) and str(photos / "사진 0.txt") in entries(named)
    named.refresh_stats()
    assert quiet(named)
    assert named.last_stats["names"]["files"] == 2 and "파일 2개" in named.preferences.stats_labels["names"].text() and "파일 2개" in folders.name_state.text()
    hidden = []
    named.names.changed.connect(lambda: hidden.append(str(photos / "사진 0.txt") not in entries(named)))
    folders.naming.undo.button.click()
    assert quiet(named) and not any(hidden)
    assert str(photos / "뺀 뒤에 생긴 것.txt") in entries(named) and len(entries(named)) == 5
    named.refresh_stats()
    assert quiet(named) and named.last_stats["names"]["files"] == 5


@pytest.mark.parametrize("failed", [False, True])
def test_nothing_is_left_when_the_settings_are_closed(named, failed):
    """닫으면 뺀 곳의 이름을 지운다. 되돌리다가 저장하지 못했어도 같다."""
    remove(named.folders.naming, str(named.photos))
    assert quiet(named)
    if failed:
        with full_disk():
            named.folders.naming.undo.button.click()
    named.preferences.close_button.click()
    assert wait_for(lambda: len(entries(named)) == 2) and quiet(named)
    assert not any(str(named.photos) in path for path in entries(named))


def test_names_of_a_folder_removed_while_walking_it_are_not_collected(named, monkeypatch):
    """모으는 동안 그 폴더를 빼면 거기서 멈추고 남은 곳을 맞춘다."""
    folders, more = named.folders, named.photos / "더"
    more.mkdir()
    fill(more, 3)
    real, walked = names.NameIndex._sync, []

    def sync(self, folder, root, *args, **options):
        if folder == str(named.photos) and not walked:
            walked.append(folder)
            remove_now.set()
            assert go_on.wait(10)
        return real(self, folder, root, *args, **options)
    remove_now, go_on = threading.Event(), threading.Event()
    monkeypatch.setattr(names.NameIndex, "_sync", sync)
    folders.name_rescan_button.click()
    assert wait_for(remove_now.is_set)
    remove(folders.naming, str(named.photos))
    go_on.set()
    assert quiet(named)
    assert not any(str(more) in path for path in entries(named)) and "모두 모았습니다" in folders.name_state.text()
