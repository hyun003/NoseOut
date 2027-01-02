"""색인하다 앱이 죽어 남은 임시 폴더: 앱이 만든 것이 확실한 것만 지우고 나머지는 건드리지 않는다."""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from noseout import workdir
from noseout.workdir import MARK, MARK_TEXT, sweep, working_folder

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows file locks and junctions")
HEX = "0123456789abcdef" * 2
DAY = 24 * 3600


def leftover(base: Path, name="noseout-audio-ab12_xyz", files=(f"{HEX}.wav",), mark=MARK_TEXT, age=0.0) -> Path:
    folder = base / name
    folder.mkdir()
    for file in files:
        (folder / file).write_bytes(b"x")
    if mark is not None:
        (folder / MARK).write_bytes(mark)
    for path in (*folder.iterdir(), folder):
        os.utime(path, (time.time() - age,) * 2)
    return folder


def test_folder_is_gone_after_use(tmp_path):
    with working_folder("video", tmp_path) as folder:
        (folder / "x.jpg").write_bytes(b"x")
        assert folder.parent == tmp_path and workdir.NAME.fullmatch(folder.name)
    assert not list(tmp_path.iterdir())
    with pytest.raises(KeyError):
        with working_folder("pdf", tmp_path):
            raise KeyError
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("name, files", [
    ("noseout-audio-ab12_xyz", [f"{HEX}.wav"]),
    ("noseout-video-ab12_xyz", [f"{HEX}.wav", f"frame-{HEX}-000001.jpg"]),
    ("noseout-video-ab12_xyz", [f"{kind}-{HEX}-{mark}000001.jpg" for kind in ("frame", "end-frame") for mark in ("", "whole-")] + [f"late-frame-{HEX}-000001.jpg"]),
    ("noseout-pdf-ab12_xyz", ["page-1.png", "page-120.png"]),
    ("noseout-check-ab12_xyz", ["control.png", "control.wav"]),
    ("noseout-check-ab12_xyz", []),
])
def test_leftovers_are_removed(tmp_path, name, files):
    leftover(tmp_path, name, files)
    leftover(tmp_path, name[:-1] + "0", files, mark=None, age=2 * DAY)           # 표식이 없는 옛 버전의 것
    fresh = leftover(tmp_path, name[:-1] + "1", files, mark=None, age=DAY / 2)
    (tmp_path / "index.sqlite").write_bytes(b"index")
    assert sweep(tmp_path) == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == ["index.sqlite", fresh.name]


@pytest.mark.parametrize("name, files, mark", [
    ("noseout-audio-notes", ["memo.txt"], None),                         # 접두어만 같은 사용자의 폴더
    ("noseout-audio-ab12_xyz", [f"{HEX}.wav", "memo.txt"], MARK_TEXT),   # 모르는 파일이 함께 있다
    ("noseout-audio-ab12_xyz", ["song.wav"], MARK_TEXT),
    ("noseout-audio-ab12_xyz", ["page-1.png"], MARK_TEXT),
    *(("noseout-video-ab12_xyz", [f"frame-{HEX}-000001.jpg", name], MARK_TEXT) for name in (                       # 비슷하지만 앱이 짓지 않는 이름
        f"frame-{HEX}-whole-1.jpg", f"frame-{HEX}-whole-000001.png", f"frame-{HEX}-half-000001.jpg", f"frame-{HEX[1:]}-whole-000001.jpg",
        f"late-frame-{HEX}-whole-000001.jpg", f"my-frame-{HEX}-whole-000001.jpg", f"end-{HEX}-000001.jpg", "frame-whole-000001.jpg")),
    ("noseout-audio-ab12_xyz", [f"{HEX}.wav"], b"mine"),                 # 다른 프로그램의 표식
    ("noseout-backup-ab12_xyz", [], None),
    ("noseout-video-AB12-xyz", [], None),
    ("my-noseout-audio-ab12_xyz", [f"{HEX}.wav"], MARK_TEXT),
])
def test_other_folders_are_kept(tmp_path, name, files, mark):
    folder = leftover(tmp_path, name, files, mark, age=30 * DAY)
    before = sorted(p.name for p in folder.iterdir())
    assert sweep(tmp_path) == 0 and sorted(p.name for p in folder.iterdir()) == before


def test_folder_with_a_folder_inside_is_kept(tmp_path):
    folder = leftover(tmp_path)
    (folder / "sub").mkdir()
    (folder / "sub" / "kept.txt").write_text("x")
    file = tmp_path / "noseout-audio-ab12_abc"
    file.write_text("a file, not a folder")
    assert sweep(tmp_path) == 0 and (folder / f"{HEX}.wav").exists() and (folder / "sub" / "kept.txt").exists() and file.exists()


@windows_only
def test_links_are_not_followed(tmp_path):
    import _winapi

    base, outside = tmp_path / "base", tmp_path / "outside"
    base.mkdir()
    outside.mkdir()
    target = leftover(outside, age=30 * DAY)
    _winapi.CreateJunction(str(target), str(base / target.name))
    assert sweep(base) == 0 and (target / f"{HEX}.wav").exists() and (base / target.name).exists()


@windows_only
def test_folder_in_use_is_kept_and_a_killed_programs_folder_goes(tmp_path):
    with working_folder("audio", tmp_path) as mine:
        (mine / f"{HEX}.wav").write_bytes(b"x")
        code = textwrap.dedent(f"""
            import sys, time
            sys.path.insert(0, {str(Path(workdir.__file__).parents[1])!r})
            from pathlib import Path
            from noseout.workdir import working_folder
            with working_folder("audio", Path({str(tmp_path)!r})) as folder:
                (folder / "{HEX}.wav").write_bytes(b"x")
                print(folder.name, flush=True)
                time.sleep(600)
        """)
        other = subprocess.Popen([sys._base_executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            name = other.stdout.readline().strip()
            assert sweep(tmp_path) == 0                       # 둘 다 쓰는 중
            assert (tmp_path / name / f"{HEX}.wav").exists() and (mine / f"{HEX}.wav").exists()
        finally:
            other.kill()
            other.wait()
            other.stdout.close()
        assert sweep(tmp_path) == 1
        assert not (tmp_path / name).exists() and (mine / f"{HEX}.wav").exists()
    assert not list(tmp_path.iterdir())


def test_app_clears_leftovers_when_it_starts(tmp_path, monkeypatch):
    pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
    from PySide6.QtWidgets import QApplication

    from noseout import app, prefs, services

    monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("준비됨"))
    gone, kept = leftover(tmp_path), leftover(tmp_path, "noseout-audio-mine", ["memo.txt"], None, 30 * DAY)
    application = app.App(QApplication.instance() or QApplication([]), tmp_path, register_hotkey=False, setup=False,
                          startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    try:
        application.start()
        until = time.monotonic() + 10
        while gone.exists() and time.monotonic() < until:
            QApplication.processEvents()
            time.sleep(0.01)
        assert not gone.exists() and (kept / "memo.txt").exists()
    finally:
        application.quit()
