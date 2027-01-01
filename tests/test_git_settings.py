"""색인할 폴더의 저장소 설정이 프로그램을 실행하지 못하고, 무시 규칙은 그대로 듣는지 (진짜 git으로)."""

import os
import subprocess

import pytest

from noseout import crawler

pytestmark = pytest.mark.skipif(crawler.GIT is None, reason="git not installed")


def git(folder, *args):
    subprocess.run([crawler.GIT, "-C", str(folder), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / ".gitignore").write_text("*.log\n", encoding="utf-8")
    for name in ("a.log", "b.py", "c.tmp"):
        (repo / name).write_text("x", encoding="utf-8")
    git(repo, "add", ".gitignore", "b.py")
    return repo


@pytest.mark.parametrize("where", ["config", "include", "worktree"])
def test_repository_settings_do_not_run_programs(repo, tmp_path, where):
    ran = tmp_path / "ran.txt"
    program = tmp_path / "program.sh"
    program.write_text(f"#!/bin/sh\necho x > '{ran.as_posix()}'\n", encoding="utf-8", newline="\n")
    program.chmod(0o755)
    target = repo / ".git" / {"config": "config", "include": "more", "worktree": "config.worktree"}[where]
    if where == "include":
        git(repo, "config", "include.path", "more")
    if where == "worktree":
        git(repo, "config", "extensions.worktreeConfig", "true")
    git(repo, "config", "--file", str(target), "core.fsmonitor", program.as_posix())
    subprocess.run([crawler.GIT, "-C", str(repo), "status"], capture_output=True)
    assert ran.exists()          # 이 설정은 진짜다: 막지 않으면 실행된다
    ran.unlink()
    assert set(crawler.git_ignored(str(repo), ["a.log", "b.py"])) == {"a.log"}
    assert not ran.exists()


def test_no_remote_is_contacted(repo, monkeypatch):
    seen = {}
    real = subprocess.run
    monkeypatch.setattr(crawler.subprocess, "run", lambda args, **k: seen.update(args=args, env=k["env"]) or real(args, **k))
    assert set(crawler.git_ignored(str(repo), ["a.log"])) == {"a.log"}
    assert seen["env"]["GIT_NO_LAZY_FETCH"] == "1" and seen["env"]["GIT_ALLOW_PROTOCOL"] == "none"
    assert seen["args"].index("core.fsmonitor=false") < seen["args"].index("-C")
    assert f"core.hooksPath={os.devnull}" in seen["args"]


def test_users_own_ignore_rules_still_apply(repo, tmp_path, monkeypatch):
    """받은 폴더가 아니라 사용자가 정한 전역 무시 규칙: 전부터 듣던 것이라 그대로 둔다."""
    (tmp_path / "ignore").write_text("*.tmp\n", encoding="utf-8")
    config = tmp_path / "gitconfig"
    config.write_text(f'[core]\n\texcludesFile = "{(tmp_path / "ignore").as_posix()}"\n', encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    assert set(crawler.git_ignored(str(repo), ["a.log", "b.py", "c.tmp"])) == {"a.log", "c.tmp"}
