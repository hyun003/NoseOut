"""git·ffmpeg·ffprobe를 PATH의 절대 경로에서만 찾아 실행하는지."""

import ast
import os
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest

from noseout import crawler, engine, media, opener, programs

ROOT = Path(__file__).resolve().parents[1]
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


def test_windows_programs_are_started_by_their_full_path(tmp_path, monkeypatch):
    """탐색기·메모장은 이름이 아니라 Windows 폴더의 절대 경로로 실행한다. 현재 폴더에 무엇이 있든 같다."""
    for name in ("explorer", "notepad"):
        program(tmp_path, name)
    monkeypatch.chdir(tmp_path)
    started = []
    monkeypatch.setattr(opener.subprocess, "Popen", lambda argv, **_: started.append(argv))
    opener.open_folder(str(tmp_path))
    opener.reveal(str(tmp_path / f"explorer{SUFFIX}"))
    for exe in (started[0][0], started[1][0], programs.powershell(), programs.windows("System32", "notepad.exe")):
        assert PureWindowsPath(exe).is_absolute()
        assert not os.path.normcase(exe).startswith(os.path.normcase(str(tmp_path)))
        if os.name == "nt":
            assert os.path.isfile(exe)
    assert started[0][0].lower().endswith("\\explorer.exe") and started[1][0] == started[0][0]


def test_no_program_is_started_by_its_name_alone():
    """src와 scripts의 실행 명령은 첫 항목이 이름만 적힌 문자열이면 안 된다."""
    bare = []
    for file in sorted([*(ROOT / "src").rglob("*.py"), *(ROOT / "scripts").glob("*.py")]):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args
                    and node.func.attr in ("Popen", "run", "call", "check_call", "check_output", "system")):
                continue
            first = node.args[0]
            if isinstance(first, (ast.List, ast.Tuple)) and first.elts:
                first = first.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str) and not PureWindowsPath(first.value).is_absolute():
                bare.append(f"{file.name}:{node.lineno} {first.value}")
    assert bare == []
