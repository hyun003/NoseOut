"""일반 색인은 프로젝트 안에서 Git이 무시하는 파일의 본문을 읽지 않는다 (진짜 git으로, 모델 없이).

임시 폴더는 이 저장소가 무시하는 .tmp 안에 있다: 바깥 저장소가 고른 폴더를 통째로 무시하는 배치도 늘 함께 시험된다."""

import os
import subprocess
from pathlib import Path

import pytest

from noseout import crawler, indexer
from noseout.store import IndexStore
from noseout.watcher import WatchService
from test_review_fixes import FakeEmbedder

needs_git = pytest.mark.skipif(crawler.GIT is None, reason="git not installed")


def put(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def git(folder: Path, *args: str) -> None:
    subprocess.run([crawler.GIT, "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "protocol.file.allow=always", *args], check=True, capture_output=True)


def names(root: Path, found) -> set[str]:
    return {Path(f.path).relative_to(root).as_posix() for f in found.files}


def read(root: Path) -> set[str]:
    """전체 걷기의 결과. 감시가 파일이나 폴더를 하나씩 살펴도 같아야 한다."""
    whole = names(root, crawler.crawl([root]))
    one_by_one = set()
    for path in root.rglob("*"):
        if ".git" not in path.parts:
            one_by_one |= names(root, crawler.crawl_targets([root], [path])[0])
    assert one_by_one == whole
    return whole


@needs_git
def test_what_git_ignores_is_not_read(tmp_path):
    root = put(tmp_path / "작업", {
        "앱/.gitignore": "private/\n비밀번호.txt\n*.local.md\n!공개.local.md\n", "앱/README.md": "", "앱/비밀번호.txt": "",
        "앱/private/토큰.txt": "", "앱/private/깊은/열쇠.pdf": "", "앱/메모.local.md": "", "앱/공개.local.md": "",
        "앱/문서/.gitignore": "초안*\n", "앱/문서/초안1.docx": "", "앱/문서/최종.docx": "", "앱/문서/비밀번호.txt": "",
        "앱/exclude로.txt": "", "앱/추적함.local.md": "", "앱/private/Screenshot 1.png": "", "밖/private/일기.txt": ""})
    git(root / "앱", "init", "-q")
    (root / "앱" / ".git" / "info" / "exclude").write_text("exclude로.txt\n", encoding="utf-8")
    git(root / "앱", "add", "-f", "추적함.local.md")      # 규칙에 걸려도 저장소에 넣은 파일은 Git이 무시하지 않는다
    assert read(root) == {"앱/README.md", "앱/공개.local.md", "앱/문서/최종.docx", "앱/추적함.local.md",
                          "앱/private/Screenshot 1.png",      # 프로젝트 안의 스크린샷은 전부터 읽었다
                          "밖/private/일기.txt"}              # 프로젝트 밖은 전과 같다
    assert crawler.crawl([root]).skipped[str(root / "앱" / "비밀번호.txt")] == "ignored by git"


@needs_git
def test_every_repository_around_the_file_is_asked(tmp_path):
    """하위 모듈과 저장소 안의 저장소: 자기 규칙과 바깥 저장소의 규칙을 모두 듣는다."""
    root = put(tmp_path / "작업", {
        "앱/.gitignore": "private/\n", "앱/private/실험/메모.txt": "", "앱/도구/.gitignore": "*.tmp.txt\n", "앱/도구/읽기.txt": "",
        "앱/도구/a.tmp.txt": "", "앱/문서.txt": ""})
    library = put(tmp_path / "라이브러리", {".gitignore": "local/\n", "안내.md": ""})
    for folder in (root / "앱", root / "앱" / "private" / "실험", root / "앱" / "도구", library):
        git(folder, "init", "-q")
    git(library, "add", ".")
    git(library, "commit", "-qm", "1")
    git(root / "앱", "submodule", "add", "-q", str(library), "모듈")
    assert (root / "앱" / "모듈" / ".git").is_file()
    put(root / "앱" / "모듈", {"local/내것.txt": ""})
    assert read(root) == {"앱/문서.txt", "앱/도구/읽기.txt", "앱/모듈/안내.md"}


@needs_git
def test_a_folder_inside_a_repository_follows_its_rules(tmp_path):
    """저장소의 하위 폴더를 골라도 위에 있는 규칙을 듣는다. 무시되는 폴더를 바로 골랐으면 사용자의 선택이 먼저다."""
    repo = put(tmp_path / "저장소", {
        ".gitignore": "private/\n", "앱/package.json": "{}", "앱/읽기.md": "", "앱/private/일기.txt": "",
        "private/package.json": "{}", "private/일기.txt": ""})
    git(repo, "init", "-q")
    assert read(repo / "앱") == {"읽기.md"}
    assert read(repo / "private") == {"일기.txt"}


@needs_git
def test_a_project_without_a_repository_still_has_its_rules(tmp_path):
    """git init을 하지 않았거나 .git 없이 복사한 프로젝트: .gitignore가 있으면 듣고, 없으면 모두 읽는다."""
    root = put(tmp_path / "작업", {
        "앱/package.json": "{}", "앱/.gitignore": "private/\n!private/공개.txt\n메모.TXT\n", "앱/private/일기.txt": "", "앱/메모.txt": "",
        "앱/읽기.md": "", "앱/packages/b/package.json": "{}", "앱/packages/b/.gitignore": "초안.md\n", "앱/packages/b/초안.md": "",
        "앱/packages/b/private/c.txt": "", "앱/packages/b/설계.md": "", "과제/requirements.txt": "", "과제/private/보고서.txt": ""})
    assert read(root) == {"앱/읽기.md", "앱/packages/b/설계.md", "과제/private/보고서.txt"}


def test_without_an_answer_from_git_rules_are_taken_as_a_no(tmp_path, monkeypatch):
    """git이 없거나 저장소가 깨져 알 수 없으면: 무시 규칙이 있는 곳의 문서는 읽지 않는다. 규칙이 없으면 읽는다."""
    root = put(tmp_path / "작업", {"앱/.git/info/exclude": "# 설명뿐\n", "앱/읽기.md": "", "앱/문서/.gitignore": "private/\n",
                                "앱/문서/a.md": "", "앱/문서/Screenshot 1.png": "", "둘/.git/info/exclude": "b.md\n", "둘/a.md": ""})
    monkeypatch.setattr(crawler, "_repo_of", lambda folder, cache, real=crawler._repo_of: next(
        (str(p) for p in (folder, *folder.parents) if p.is_relative_to(root) and (p / ".git").exists()), None))
    for path in (crawler.GIT, None):
        monkeypatch.setattr(crawler, "GIT", path)
        assert read(root) == {"앱/읽기.md", "앱/문서/Screenshot 1.png"}


@needs_git
def test_files_already_indexed_leave_the_index(tmp_path, monkeypatch):
    """무시하기 전에(또는 이 규칙이 없던 때) 읽은 것은 다음 색인에서 빠진다. git이 제때 답하지 못했을 때는 지우지도 새로 읽지도 않는다."""
    root = put(tmp_path / "앱", {"읽기.md": "가", "private/일기.txt": "나"})
    git(root, "init", "-q")
    with IndexStore(tmp_path / "index.sqlite") as store:
        embedder = FakeEmbedder()
        assert indexer.Indexer(store, embedder).sync([root]).added == 2
        put(root, {".gitignore": "private/\n", "새것.md": "다"})
        with monkeypatch.context() as slow:
            slow.setattr(crawler.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("git", 60)))
            report = indexer.Indexer(store, embedder).sync([root])
            assert (report.added, report.removed) == (0, 0)
        report = indexer.Indexer(store, embedder).sync([root])
        assert (report.added, report.removed) == (1, 1)
        assert {Path(p).name for p in store.files_under(str(root.resolve()))} == {"읽기.md", "새것.md"}


@needs_git
def test_changed_rules_are_followed_while_the_app_runs(tmp_path):
    """.gitignore나 .git/info/exclude가 바뀌면 그 폴더를 다시 살핀다."""
    root = put(tmp_path / "작업", {"앱/읽기.md": "가", "앱/private/일기.txt": "나", "앱/private/더/사진.txt": "다"})
    repo = root / "앱"
    git(repo, "init", "-q")
    watch = WatchService([str(root)], [], index=tmp_path / "index.sqlite")

    def changed(path: Path) -> set[str]:
        target = watch._relevant("modified", str(path))
        assert target is not None and watch.ai_allows(target)
        indexer.Indexer(store, FakeEmbedder()).sync_paths([root], [target])
        return {Path(p).name for p in store.files_under(str(root.resolve()))}

    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.Indexer(store, FakeEmbedder()).sync([root])
        put(repo, {".gitignore": "private/\n"})
        assert changed(repo / ".gitignore") == {"읽기.md"}
        put(repo, {".gitignore": "더/\n"})
        assert changed(repo / ".gitignore") == {"읽기.md", "일기.txt"}
        put(repo, {".git/info/exclude": "읽기.md\n"})
        assert changed(repo / ".git" / "info" / "exclude") == {"일기.txt"}
        os.remove(repo / ".gitignore")
        assert changed(repo / ".gitignore") == {"일기.txt", "사진.txt"}
    assert watch._relevant("modified", str(repo / ".git" / "index")) is None      # 저장소의 다른 파일에는 반응하지 않는다
    watch.shutdown()
