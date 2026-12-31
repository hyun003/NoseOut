"""git·ffmpeg·ffprobe를 PATH의 절대 경로에서만 찾아 실행하는지."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from noseout import crawler, engine, media, programs

SUFFIX = ".exe" if os.name == "nt" else ""


def program(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}{SUFFIX}"
    path.write_bytes(b"")
    path.chmod(0o755)
    return path


@pytest.mark.parametrize("name", ["git", "ffmpeg", "ffprobe"])
def test_only_absolute_path_folders_are_searched(tmp_path, monkeypatch, name):
    here, installed = tmp_path / "received", tmp_path / "installed"
    program(here, name)
    program(here / "tools", name)
    monkeypatch.chdir(here)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "tools", str(tmp_path / "missing")]))
    assert programs.find(name) is None
    real = program(installed, name)
    monkeypatch.setenv("PATH", os.pathsep.join(["", ".", "tools", str(installed)]))
    assert programs.find(name) == str(real)


@pytest.mark.skipif(os.name != "nt", reason="Windows PATH syntax")
def test_quoted_entries_and_scripts_on_windows(tmp_path, monkeypatch):
    real = program(tmp_path / "with space", "git")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "git.cmd").write_text("@echo off\n", encoding="ascii")
    monkeypatch.setenv("PATH", f'{tmp_path / "scripts"};"{real.parent}"')
    assert programs.find("git") == str(real)


def test_ffmpeg_lookup_ignores_the_current_folder(tmp_path, monkeypatch):
    program(tmp_path, "ffmpeg")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(media, "ROOT", tmp_path / "app")
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "missing"))
    assert media.find("ffmpeg") is None


def test_app_started_in_a_received_folder_runs_only_installed_programs(tmp_path):
    """앱을 받은 폴더에서 시작한 것과 같은 상황: 새 프로세스의 현재 폴더에 같은 이름의 프로그램이 있다."""
    for name in ("git", "ffmpeg", "ffprobe"):
        program(tmp_path, name)
    code = ("from noseout import crawler, media; "
            "print([p for p in (crawler.GIT, media.find('ffmpeg'), media.find('ffprobe')) if p and not __import__('os').path.isabs(p)])")
    env = {**os.environ, "PYTHONPATH": str(Path(crawler.__file__).parents[1])}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and done.stdout.strip() == "[]", done.stderr


def test_engine_is_started_by_its_full_path():
    assert engine.ServerConfig().exe.is_absolute()
