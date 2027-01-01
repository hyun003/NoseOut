"""무시하는지 확실하지 않으면 새로 읽지도, 이미 읽은 것을 지우지도 않는다. 확실할 때만 색인에서 뺀다 (모델 없이)."""

import contextlib
import ctypes
import os
import random
import subprocess
from pathlib import Path

import pytest

from noseout import crawler, indexer
from noseout.store import IndexStore
from noseout.watcher import WatchService
from test_git_ignored_documents import alone, git, needs_git, put
from test_review_fixes import FakeEmbedder
from test_without_git import NAMES, random_case, random_rules

windows = pytest.mark.skipif(os.name != "nt", reason="Windows file locks")
ALL = {"문서.md", "a.md", "tmpmemo.md", "지울 것.md"}


@contextlib.contextmanager
def locked(file: Path):
    """다른 프로그램이 `file`을 혼자 열어 두어 아무도 읽지 못한다."""
    kernel = ctypes.windll.kernel32
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateFileW(str(file), 0x80000000, 0, None, 3, 128, None))
    assert handle.value != ctypes.c_void_p(-1).value
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


@pytest.fixture(params=["whole", "changed files", "watch"])
def place(request, tmp_path, monkeypatch):
    """저장소의 일부인 `docs` 폴더를 색인해 두었다. `sync()`는 전체 색인, 바뀐 파일의 반영, 감시가 알려 준 규칙의 반영 가운데 하나로 다시 살피고
    색인에 남은 이름들을 돌려준다."""
    alone(monkeypatch, tmp_path)
    repo = put(tmp_path / "저장소", {"docs/.gitignore": "*.log\n", **{f"docs/{name}": name for name in ALL}})
    if crawler.GIT:
        git(repo, "init", "-q")
    else:
        put(repo, {".git/HEAD": ""})
    root = repo / "docs"
    with IndexStore(tmp_path / "index.sqlite") as store:
        watch = WatchService([str(root)], [], index=tmp_path / "index.sqlite")

        def sync() -> set[str]:
            work = indexer.Indexer(store, FakeEmbedder())
            if request.param == "whole":
                work.sync([root])
            elif request.param == "changed files":
                work.sync_paths([root], [root / name for name in (*ALL, "new.md")])
            else:
                target = watch._relevant("modified", str(root / ".gitignore"))
                assert target is not None and watch.ai_allows(target)
                work.sync_paths([root], [target])
            return {Path(path).name for path in store.files_under(str(root.resolve()))}

        assert sync() == ALL
        put(root, {"new.md": "새것"})
        (root / "지울 것.md").unlink()              # 진짜로 지운 것은 언제나 빠진다
        yield repo, sync
        watch.shutdown()


KEPT = ALL - {"지울 것.md"}


@pytest.mark.parametrize("rules, names", [
    ("[[:digit:]].log\n", KEPT), ("[!b].md\n", KEPT | {"new.md"}), ("tmp**/memo.md\n", KEPT | {"new.md"}), ("[]na]*.md\n", KEPT), ("*.MD\n", KEPT),
    ("*.md\n!a.md\n", {"a.md"}), ("*.md\n![[:alpha:]]*\n", KEPT),
    # 확실한 것은 전처럼 바로 빠진다
    ("*.md\n", set()), ("문서.md\n[a-c].md\n", {"tmpmemo.md", "new.md"}), ("/문서.*\n**/?.md\n", {"tmpmemo.md", "new.md"}), ("[Tt]mp*\n", KEPT - {"tmpmemo.md"} | {"new.md"})])
def test_only_a_clear_rule_removes_documents_without_git(place, monkeypatch, rules, names):
    """앱이 규칙을 넉넉하게 읽어 걸릴 수도 있다고 본 문서는 남는다."""
    repo, sync = place
    monkeypatch.setattr(crawler, "GIT", None)
    put(repo, {"docs/.gitignore": rules})
    assert sync() == names


@pytest.mark.parametrize("rules", ["*\n", "/docs/\n*.md\n", "[!b]*\n"])
def test_a_repository_that_may_ignore_the_chosen_folder(place, monkeypatch, rules):
    """고른 폴더까지 무시하는 저장소는 git이 있으면 듣지 않는다. git이 없을 때 그 줄에 걸린다고 지우면 안 된다."""
    repo, sync = place
    put(repo, {".gitignore": rules})
    with monkeypatch.context() as without:
        without.setattr(crawler, "GIT", None)
        assert sync() == KEPT
    if crawler.GIT:
        assert sync() == KEPT | {"new.md"}


def test_a_home_folder_kept_in_git_that_may_ignore_ordinary_documents(place, monkeypatch):
    """사용자 폴더의 저장소가 평범한 문서까지 무시하면 git이 있을 때 듣지 않는다. 그럴 수도 있는 저장소의 줄로 지우면 안 된다."""
    repo, sync = place
    monkeypatch.setattr(Path, "home", lambda: repo)
    put(repo, {".gitignore": "*.[!x]*\n문서.md\n"})
    with monkeypatch.context() as without:
        without.setattr(crawler, "GIT", None)
        assert sync() == KEPT
    if crawler.GIT:
        assert sync() == KEPT | {"new.md"}


@pytest.mark.parametrize("settings", ["[core]\n\texcludesFile = other\n", "[core]\n\tbare = false\n[includeIf \"gitdir:x\"]\n\tpath = other\n"])
@pytest.mark.parametrize("where", ["config", "config.worktree"])
def test_a_repository_whose_rules_are_not_all_known(place, monkeypatch, settings, where):
    repo, sync = place
    monkeypatch.setattr(crawler, "GIT", None)
    (repo / ".git" / where).write_text(settings, encoding="utf-8")
    assert sync() == KEPT
    put(repo, {"docs/.gitignore": "*.md\n"})
    assert sync() == KEPT
    (repo / ".git" / where).write_text("[core]\n\tbare = false\n[remote \"origin\"]\n\turl = include\n", encoding="utf-8")
    put(repo, {"docs/.gitignore": "문서.md\n"})
    assert sync() == KEPT - {"문서.md"} | {"new.md"}


@windows
@pytest.mark.parametrize("git_is_there", [pytest.param(True, marks=needs_git), False])
def test_a_rule_file_that_is_locked(place, monkeypatch, git_is_there):
    """규칙 파일 하나를 읽지 못하면, 읽은 규칙에 걸리는 것도 그 범위에서는 지우지 않는다."""
    repo, sync = place
    if not git_is_there:
        monkeypatch.setattr(crawler, "GIT", None)
    rules = put(repo, {"docs/.gitignore": "*.md\n"}) / "docs" / ".gitignore"
    with locked(rules):
        assert sync() == KEPT
        put(repo, {".gitignore": "문서.md\n"})
        assert sync() == KEPT
    put(repo, {"docs/.gitignore": "*.log\n"})
    assert sync() == KEPT - {"문서.md"} | {"new.md"}


@needs_git
def test_a_repository_git_cannot_open_for_a_while(place):
    """저장소 설정이 깨져 있는 동안 다른 방법으로 얻은 답으로는 지우지 않는다. 규칙에 걸리지 않는 것은 읽는다."""
    repo, sync = place
    git(repo, "add", "docs/a.md")
    settings = (repo / ".git" / "config").read_bytes()
    put(repo, {"docs/.gitignore": "*.md\n", "docs/새것.txt": "새것"})
    (repo / ".git" / "config").write_bytes(b"[core\n")
    assert sync() - {"새것.txt"} == KEPT
    put(repo, {"docs/.gitignore": "문서.md\n"})
    assert sync() - {"새것.txt"} == KEPT | {"new.md"}
    (repo / ".git" / "config").write_bytes(b"[core\n\texcludesFile = other\n")
    put(repo, {"docs/a.md": "바뀐 글", "docs/new.md": "바뀐 글"})
    assert sync() - {"새것.txt"} == KEPT | {"new.md"}
    (repo / ".git" / "config").write_bytes(settings)
    put(repo, {"docs/.gitignore": "*.md\n"})
    assert sync() - {"새것.txt"} == {"a.md"}


@pytest.fixture(params=["broken settings", "first answer"])
def refused(request, monkeypatch):
    """git이 저장소를 한동안 열어 주지 않는다: 설정이 깨져 있거나, 첫 물음만 거절한다."""
    @contextlib.contextmanager
    def during(repo: Path):
        settings, real, asked = repo / ".git" / "config", subprocess.run, []
        before = settings.read_bytes()

        def run(args, **more):
            asked.append(args)
            return subprocess.CompletedProcess(args, 128, b"", b"") if len(asked) == 1 else real(args, **more)

        with monkeypatch.context() as failing:
            if request.param == "first answer":
                failing.setattr(crawler.subprocess, "run", run)
            else:
                settings.write_bytes(before + b"\n[bad\n")
            yield
        settings.write_bytes(before)

    return during


@needs_git
def test_a_refused_repository_that_minds_case(place, refused):
    """대소문자를 가리는 저장소를 열 수 없는 동안, 대소문자만 다른 줄이 고른 폴더를 무시한다고 보아 위쪽 규칙을 잊지 않는다."""
    repo, sync = place
    git(repo, "config", "core.ignoreCase", "false")
    git(repo, "add", "docs/a.md")
    put(repo, {".gitignore": "DOCS/\nnew.md\n", "docs/package.json": "{}", "docs/.gitignore": "a.md\n"})
    with refused(repo):
        assert sync() == KEPT
    assert sync() == KEPT


@needs_git
def test_an_exception_of_a_refused_repository_that_minds_case(place, refused):
    repo, sync = place
    git(repo, "config", "core.ignoreCase", "false")
    put(repo, {"docs/.gitignore": "new.md\n!NEW.md\n"})
    with refused(repo):
        assert sync() == KEPT
    assert sync() == KEPT


@needs_git
def test_a_refused_repository_that_ignores_the_chosen_folder(place, refused):
    """고른 폴더를 무시하는 것이 어느 쪽이든 맞으면 평범한 문서는 읽는다. 안쪽 프로젝트의 규칙으로 지우는 것은 저장소가 열린 뒤다."""
    repo, sync = place
    put(repo, {".gitignore": "docs/\n", "docs/package.json": "{}", "docs/.gitignore": "a.md\n"})
    with refused(repo):
        assert sync() == KEPT | {"new.md"}
    assert sync() == KEPT - {"a.md"} | {"new.md"}


@needs_git
def test_a_refused_home_folder_kept_in_git(place, refused, monkeypatch):
    repo, sync = place
    monkeypatch.setattr(Path, "home", lambda: repo)
    put(repo, {".gitignore": "*\n!.gitconfig\n", "docs/package.json": "{}", "docs/.gitignore": "a.md\n"})
    with refused(repo):
        assert sync() == KEPT | {"new.md"}
    assert sync() == KEPT - {"a.md"} | {"new.md"}


@needs_git
@pytest.mark.parametrize("asked", ["check-ignore", "ls-files"])
@pytest.mark.parametrize("warning, in_range, out_of_range", [
    ("warning: unable to access '문서/.gitignore': Permission denied", False, True),
    ("warning: unable to access 'C:/Users/a/.config/git/ignore': Permission denied", False, False),
    ("warning: ignoring excessively large pattern file: 문서/.gitignore", False, True),
    ("warning: something else", True, True)])
def test_an_answer_with_a_warning_removes_nothing(tmp_path, monkeypatch, asked, warning, in_range, out_of_range):
    """git이 규칙을 읽지 못했다고 하면 그 규칙이 쓰이는 곳은 새로 읽지도 않는다. 다른 경고는 읽는 것을 막지 않는다."""
    alone(monkeypatch, tmp_path)
    repo = put(tmp_path / "저장소", {".gitignore": "*.local.md\n", "문서/a.md": "", "b.md": "", "c.local.md": "", "문서/d.local.md": ""})
    git(repo, "init", "-q")
    real = subprocess.run

    def run(args, **more):
        reply = real(args, **more)
        return subprocess.CompletedProcess(args, reply.returncode, reply.stdout, (warning + "\n").encode()) if asked in args else reply

    assert set(crawler.crawl([repo]).skipped.values()) == {"ignored by git"}
    monkeypatch.setattr(crawler.subprocess, "run", run)
    found = crawler.crawl([repo])
    read = {Path(file.path).name for file in found.files}
    asks_rules = asked == "check-ignore"          # 추적하는 파일을 묻다가 난 경고는 규칙에 걸린 파일에만 관계있다
    assert read == {name for name, wanted in (("a.md", in_range or not asks_rules), ("b.md", out_of_range or not asks_rules)) if wanted}
    assert {Path(path).name for path in found.unreadable} == {"a.md", "b.md", "c.local.md", "d.local.md"} - read and not found.skipped


@needs_git
def test_what_is_surely_ignored_without_git_is_ignored_by_git(tmp_path, monkeypatch):
    """git 없이 확실히 무시한다고 한 것은 git도 무시하고, 걸리지 않는다고 한 것은 git도 무시하지 않는다. 대소문자를 가리는 저장소에서도 같다."""
    for name, value in (("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", os.devnull), ("XDG_CONFIG_HOME", str(tmp_path))):
        monkeypatch.setenv(name, value)
    rng = random.Random(4)
    fixed = ["a/*\n!a/b.md\n", "a/**\n!a/b.md\n", "a/**/*\n!a/b.md\n", "*\n!*/\n!*.md\n", "a**/b.md\n", "[A-p]b.md\n", "[P]rivate/\n", "[Pp]rivate/\n", "PRIVATE/\n"]
    rules = [*(text.encode() for text in fixed), *(random_rules(rng) for _ in range(300))]
    inside = [f"{name}.md" for name in NAMES] + [f"{folder}/{name}.md" for folder in ("a", "private", "비밀/a", "ab/x y") for name in NAMES[:8]]
    for ignore_case in ("true", "false"):
        repo = tmp_path / ignore_case
        for number, text in enumerate(rules):
            (repo / str(number)).mkdir(parents=True)
            (repo / str(number) / ".gitignore").write_bytes(text)
        git(repo, "init", "-q")
        git(repo, "config", "core.ignoreCase", ignore_case)
        paths = [f"{number}/{name}" for number in range(len(rules)) for name in inside]
        asked = subprocess.run([crawler.GIT, "-C", str(repo), "check-ignore", "--no-index", "-z", "--stdin"], input="\0".join(paths).encode(),
                               capture_output=True, check=True)
        ignored, here = set(asked.stdout.decode().split("\0")), crawler._GitRules(False)
        answers = {path: here._caught(str(repo / path), str(repo), str(repo)) for path in paths}
        surely = {path for path, answer in answers.items() if answer == crawler.YES}
        assert surely <= ignored and len(surely) > len(ignored) / 2
        assert not ignored & {path for path, answer in answers.items() if answer == crawler.NO}


@needs_git
@pytest.mark.parametrize("home", [False, True])
def test_what_git_reads_is_not_surely_ignored_without_git(tmp_path, monkeypatch, home):
    """무작위 저장소에서 어느 폴더를 골라도, git이 있을 때 읽는 것을 git 없이 지우지 않는다. 추적하는 파일만은 git 없이 알 수 없다."""
    alone(monkeypatch, tmp_path)
    for name, value in (("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", os.devnull), ("XDG_CONFIG_HOME", str(tmp_path))):
        monkeypatch.setenv(name, value)
    sure = 0
    for seed in (5, 1026, 3029, 4014, 4023):
        chosen = random_case(tmp_path / str(seed), seed)
        if home:
            monkeypatch.setattr(Path, "home", lambda top=chosen[1]: top)
        tracked = {os.path.join(repo, name) for repo in {str(place.parent) for place in chosen[1].rglob(".git")} for name in subprocess.run(
            [crawler.GIT, "-C", repo, "ls-files", "-z"], capture_output=True, check=True).stdout.decode().replace("/", os.sep).split("\0")}
        for folder in chosen[2:] if home else chosen:       # 사용자 폴더와 그 위쪽은 고를 수 없다
            there = {found.path for found in crawler.crawl([folder]).files}
            with monkeypatch.context() as without:
                without.setattr(crawler, "GIT", None)
                left_out = crawler.crawl([folder]).skipped
            gone = {path for path, why in left_out.items() if why == "ignored by git"}
            assert not gone & there - tracked, (seed, str(folder))
            sure += len(gone)
    assert sure
