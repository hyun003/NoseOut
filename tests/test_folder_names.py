"""이름에 짝 없는 서로게이트가 든 폴더를 직접 고르면 쉬운 말로 거절하고, 다른 설정은 계속 저장된다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import QUrl  # noqa: E402

from noseout import app, firstrun, crawler, prefs, services  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt  # noqa: E402,F401


@pytest.fixture
def broken(tmp_path) -> str:
    folder = tmp_path / "docs" / "사진\ud800모음"
    (folder / "여름").mkdir(parents=True)
    (folder / "메모.txt").write_text("x", encoding="utf-8")
    return str(folder)


@pytest.fixture
def application(qt, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    made = app.App(qt, tmp_path / "home", index_factory=FakeEmbedder, register_hotkey=False, setup=False,
                   startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    yield made
    made.quit()


@pytest.mark.parametrize("inside", ["", "여름"])
def test_broken_names_are_refused_in_plain_words(broken, inside):
    folder = os.path.join(broken, inside) if inside else broken
    assert os.path.isdir(folder)
    for problem in (services.check_folder(folder), services.check_name_folder(folder)):
        assert "깨진 글자" in problem and "이름을 바꾼 뒤" in problem
    assert "깨진 글자" in services.check_file(os.path.join(broken, "메모.txt"))
    crawler.root_problem(folder).encode("utf-8")          # 로그에 적을 수 있는 글자만


def test_other_names_are_still_accepted(tmp_path):
    folder = tmp_path / "가족 😀 사진 %ED%A0%80"
    folder.mkdir()
    assert services.check_folder(str(folder)) is None and services.check_name_folder(str(folder)) is None


def test_every_list_refuses_and_later_changes_are_saved(application, tmp_path, broken, monkeypatch):
    told = []
    folders = application.folders
    monkeypatch.setattr(folders, "warn_folder", told.append)
    docs = str(tmp_path / "docs")
    assert folders.add_folder(docs)
    for add in (folders.add_folder, folders.add_code_folder, folders.add_name_folder, folders.add_exclusion):
        assert not add(broken)
    application.analyze_file(os.path.join(broken, "메모.txt"))
    assert len(told) == 4 and all("깨진 글자" in text for text in told)
    path = tmp_path / "home" / "settings.json"
    assert app.Settings.read(path) == app.Settings(folders=[docs]) == application.settings
    assert application.apply_preferences({"theme": "dark"}) is None      # 다른 설정은 그대로 저장된다
    assert app.Settings.read(path).theme == "dark"


def test_first_setup_refuses(qt, broken):  # noqa: F811
    dialog = firstrun.SetupDialog([], "C:\\", lambda *a: None, app.check_folder)
    assert not dialog.add_folder(broken) and dialog.chosen() == []
    assert "깨진 글자" in dialog.problem.text() and not dialog.problem.isHidden()      # 창을 따로 띄우지 않고 그 자리에


def test_text_that_cannot_be_stored_is_an_ordinary_save_failure(application, tmp_path):
    """검사를 거치지 않은 이름이 들어와도 저장만 실패한다: 앱이 받아 안내하는 OSError이고 원래 파일은 그대로다."""
    path = tmp_path / "home" / "settings.json"
    app.Settings(folders=["D:\\docs"]).save(path)
    before = path.read_bytes()
    with pytest.raises(OSError):
        app.Settings(folders=["D:\\\ud800"]).save(path)
    assert path.read_bytes() == before and [p.name for p in path.parent.glob("settings.json*")] == ["settings.json"]
    application._save_folders(["D:\\\ud800"])
    assert application.settings.folders == [] and "저장할 수 없는 글자" in application.window.notice.text()
    assert path.read_bytes() == before


def test_the_picker_does_not_hand_over_another_folder(qt, tmp_path, broken, monkeypatch):  # noqa: F811
    """Qt가 문자열로 넘기면 깨진 글자가 빠져 '사진모음'이 된다. 그런 이름의 폴더가 따로 있어도 그것을 고르지 않는다."""
    other = Path(broken).with_name("사진모음")
    other.mkdir()
    parent = QUrl.fromLocalFile(str(Path(broken).parent)).toEncoded().data()

    class Picked:                                         # Qt의 폴더 선택 창이 실제로 돌려준 값(Qt 6.12에서 확인)
        def toLocalFile(self):
            return str(other)

        def toEncoded(self):
            return parent + b"/%EC%82%AC%EC%A7%84%ED%A0%80%EB%AA%A8%EC%9D%8C"

    told = []
    folders = app.FoldersDialog([])
    monkeypatch.setattr(folders, "warn_folder", told.append)
    picked = [Picked()]
    monkeypatch.setattr(app.QFileDialog, "getExistingDirectoryUrl", lambda *args, **kwargs: picked[0])
    assert not folders.add_folder() and folders.folders() == [] and "깨진 글자" in told[0]
    picked[0] = QUrl.fromLocalFile(str(other))
    assert folders.add_folder() and folders.folders() == [str(other)]
    picked[0] = QUrl()                                    # 취소
    assert not folders.add_folder() and len(told) == 1
