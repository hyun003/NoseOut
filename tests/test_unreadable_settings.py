"""읽지 못한 settings.json: 기본값으로 덮어쓰기 전에 원본을 남기고 알린다. 정상 파일의 읽기·쓰기는 그대로다."""

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from noseout import app, names, prefs, services  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401

BROKEN = '{"folders": ["D:\\\\문서"], "exclusions": ["D:\\\\문서\\\\개인"], "hotkey": '.encode()


@pytest.fixture
def launch(qt, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services.SearchService, "start", lambda self: None)
    made = []

    def make(base: Path = tmp_path / "home"):
        application = app.App(qt, base, index_factory=FakeEmbedder, register_hotkey=False, setup=False)
        made.append(application)
        application.start()
        return application

    yield make
    for application in made:
        application.quit()


def broken(tmp_path, data: bytes = BROKEN) -> Path:
    path = tmp_path / "home" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return path


def move_window(application) -> None:
    application.window.geometries["small"] = [10, 20, 700, 500]
    application._save_window()


def copies(path: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in path.parent.glob("settings.json.bad*")}


@pytest.mark.parametrize("data", [BROKEN, b"", b"\0" * 300, b"[]", b'{"folders": null}', b'{"folders": "D:\\\\docs"}',
                                  "{\"folders\": [\"D:\\\\문서\"]}".encode("cp949")],
                         ids=["cut", "empty", "zeros", "list", "null", "text", "cp949"])
def test_unreadable_settings_are_kept_and_reported(launch, tmp_path, data):
    path = broken(tmp_path, data)
    application = launch()
    assert application.settings == app.Settings()
    assert copies(path) == {"settings.json.bad": data}
    notice = application.window.notice
    assert not notice.isHidden() and "설정 파일을 읽지 못해" in notice.text() and "settings.json.bad" in notice.text()
    assert "settings.json.bad" in application.folders.log.toPlainText()
    move_window(application)
    assert path.read_bytes() == data                     # 창 위치만으로 덮어쓰지 않는다
    application._save_folders([str(tmp_path)])           # 사용자가 설정을 바꾸면 저장한다. 사본은 남는다
    assert app.Settings.read(path).folders == [str(tmp_path)]
    assert copies(path) == {"settings.json.bad": data}


def test_restarting_does_not_pile_up_copies_and_other_damage_gets_its_own(launch, tmp_path):
    path = broken(tmp_path)
    launch().quit()
    assert "읽지 못해" in launch().window.notice.text()       # 저장한 적이 없으면 다시 알린다
    assert copies(path) == {"settings.json.bad": BROKEN}
    path.write_bytes(b"{")
    launch()
    assert copies(path) == {"settings.json.bad": BROKEN, "settings.json.bad-2": b"{"}


def test_locked_settings_are_not_overwritten_until_a_copy_exists(launch, tmp_path, monkeypatch):
    """다른 프로그램이 잡고 있어 열 수 없는 정상 파일: 그대로 두고, 저장할 때 사본부터 남긴다."""
    path = tmp_path / "home" / "settings.json"
    app.Settings(["D:\\docs"], exclusions=["D:\\docs\\me"]).save(path)
    good = path.read_bytes()
    locked, real_text, real_bytes = [True], Path.read_text, Path.read_bytes

    def guard(real):
        def read(self, *args, **kwargs):
            if locked[0] and self == path:
                raise PermissionError(13, "사용 중")
            return real(self, *args, **kwargs)
        return read

    monkeypatch.setattr(Path, "read_text", guard(real_text))
    monkeypatch.setattr(Path, "read_bytes", guard(real_bytes))
    application = launch()
    assert "다시 켜 보세요" in application.window.notice.text() and not copies(path)
    move_window(application)
    assert application._persist() is False                # 사본을 남기지 못하면 저장하지 않는다
    assert "저장하지 못했습니다" in application.window.notice.text()
    locked[0] = False
    assert path.read_bytes() == good
    assert application._persist() is True
    assert copies(path) == {"settings.json.bad": good}
    application.quit()


def test_short_lock_is_waited_out(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    app.Settings(["D:\\docs"]).save(path)
    real, failures = Path.read_text, [PermissionError(13, "사용 중")]

    def read(self, *args, **kwargs):
        if failures:
            raise failures.pop()
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    assert app.Settings.read(path).folders == ["D:\\docs"]


def test_failed_copy_leaves_nothing_behind(tmp_path, monkeypatch):
    path = broken(tmp_path)

    def full(_fd):
        raise OSError(28, "디스크 가득 참")

    monkeypatch.setattr(prefs.os, "fsync", full)
    with pytest.raises(OSError):
        prefs.keep_copy(path)
    assert not copies(path) and path.read_bytes() == BROKEN


def test_registered_names_survive_a_start_with_lost_settings(launch, tmp_path):
    """범위가 빈 것은 사용자가 고른 것이 아니다: 등록해 둔 이름 목록을 지우지 않는다."""
    root = tmp_path / "docs"
    root.mkdir()
    (root / "report.txt").write_text("x", encoding="utf-8")
    base = tmp_path / "home"
    base.mkdir()
    index = names.NameIndex(base / "names.sqlite")
    index.scan([str(root)], [])
    index.close()
    broken(tmp_path)
    launch()
    wait_for(lambda: False, 1.0)

    def count() -> int:
        reader = names.NameIndex(base / "names.sqlite", readonly=True)
        try:
            return reader.counts()["files"] if reader.ready() else 0
        finally:
            reader.close()

    assert count() == 1


def test_good_and_missing_settings_are_unchanged(launch, tmp_path):
    application = launch()                                # 없는 파일: 첫 실행이라 알리지 않는다
    assert application.window.notice.isHidden() and not application.settings_lost
    path = tmp_path / "home" / "settings.json"
    settings = app.Settings(["D:\\문서"], exclusions=["D:\\문서\\개인"])
    settings.save(path)
    assert app.Settings.read(path) == settings
    assert json.loads(path.read_text(encoding="utf-8"))["folders"] == ["D:\\문서"]
    assert not copies(path)
