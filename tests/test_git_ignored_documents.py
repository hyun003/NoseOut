"""Git이 무시하는 파일의 본문은 읽지 않는다: 고른 폴더가 저장소이든, 그 일부이든, 저장소를 품었든 (진짜 git으로, 모델 없이).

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


def read(root: Path, *more: Path, code: bool = False) -> set[str]:
    """전체 걷기의 결과. 감시가 파일이나 폴더를 하나씩 살펴도 같아야 한다. `more`: `root` 안에 따로 고른 폴더."""
    whole = names(root, crawler.crawl([root, *more], code=code))
    one_by_one = names(root, crawler.crawl_targets([root, *more], [root], code=code)[0])
    assert one_by_one == whole == names(root, crawler.crawl([root], code=code, chosen=[root, *more]))
    inside = [path for path in root.rglob("*") if ".git" not in path.parts]
    folders = [path for path in inside if path.is_dir()]
    for targets in ([path for path in inside if path.is_file()], [path for path in folders if path.parent == root],
                    [path for path in folders if not any(other.is_relative_to(path) for other in folders if other != path)]):
        found = names(root, crawler.crawl_targets([root, *more], targets, code=code)[0])
        assert found == {name for name in whole if any((root / name).is_relative_to(path) for path in targets)}
    return whole


def alone(monkeypatch, root: Path) -> None:
    """임시 폴더를 품은 이 저장소는 없는 것으로 한다: git 없이는 그 위의 규칙 때문에 아무것도 읽지 않는다."""
    monkeypatch.setattr(crawler._GitRules, "repos", lambda self, folder, real=crawler._GitRules.repos: tuple(
        repo for repo in real(self, folder) if Path(repo).is_relative_to(root)))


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
def test_files_of_an_inner_repository_ignored_by_name(tmp_path):
    """바깥 저장소가 안쪽 저장소나 하위 모듈의 파일을 이름으로 무시했다. 안쪽이 자기 규칙에도 불구하고 추적하는 파일은 그대로 읽는다."""
    library = put(tmp_path / "라이브러리", {"안내.md": "", "열쇠.txt": ""})
    root = put(tmp_path / "작업", {
        "앱/.gitignore": "도구/열쇠.txt\n모듈/열쇠.txt\n*.key.md\n", "앱/도구/.gitignore": "*.local.md\n", "앱/도구/열쇠.txt": "", "앱/도구/읽기.txt": "",
        "앱/도구/숨김.local.md": "", "앱/도구/추적.local.md": "", "앱/도구/깊은/안쪽/a.key.md": "", "앱/도구/깊은/안쪽/b.md": ""})
    for folder in (library, root / "앱", root / "앱" / "도구", root / "앱" / "도구" / "깊은" / "안쪽"):
        git(folder, "init", "-q")
    git(root / "앱" / "도구", "add", "-f", "추적.local.md")
    git(library, "add", ".")
    git(library, "commit", "-qm", "1")
    git(root / "앱", "submodule", "add", "-q", str(library), "모듈")
    wanted = {"앱/도구/읽기.txt", "앱/도구/추적.local.md", "앱/도구/깊은/안쪽/b.md", "앱/모듈/안내.md"}
    assert read(root) == wanted
    inside = root / "앱" / "도구"                     # 안쪽 저장소만 골라도 바깥 저장소의 규칙을 듣는다
    assert read(inside) == {"읽기.txt", "추적.local.md", "깊은/안쪽/b.md"} and read(inside / "깊은") == {"안쪽/b.md"}
    assert read(root / "앱" / "모듈") == {"안내.md"}
    # 코드 색인도 같은 규칙이다 (하위 모듈은 전부터 들어가지 않는다)
    assert read(root, code=True) == wanted - {"앱/모듈/안내.md"}


@needs_git
def test_a_folder_inside_a_repository_follows_its_rules(tmp_path):
    """저장소의 하위 폴더만 골라도 위에 있는 규칙을 듣는다. 프로젝트의 표지가 있는 폴더가 아니어도 같다."""
    repo = put(tmp_path / "저장소", {
        ".gitignore": "private/\n/문서/월급.txt\n", "앱/package.json": "{}", "앱/읽기.md": "", "앱/private/일기.txt": "",
        "문서/.gitignore": "보안.txt\n", "문서/보안.txt": "", "문서/월급.txt": "", "문서/열쇠.txt": "", "문서/회의.md": "", "문서/안/private/a.md": "",
        "문서/안/b.md": "", "문서/추적.txt": "", "private/일기.txt": "", "private/안/메모.md": ""})
    git(repo, "init", "-q")
    (repo / ".git" / "info" / "exclude").write_text("열쇠.txt\n추적.txt\n", encoding="utf-8")
    git(repo, "add", "-f", "문서/추적.txt")
    assert read(repo / "앱") == {"읽기.md"}
    assert read(repo / "문서") == {"회의.md", "안/b.md", "추적.txt"} and read(repo / "문서" / "안") == {"b.md"}
    assert read(repo / "문서", code=True) == {"회의.md", "안/b.md", "추적.txt"}


@needs_git
def test_a_folder_chosen_by_the_user_comes_first(tmp_path, monkeypatch):
    """저장소가 통째로 무시하는 폴더를 바로 골랐으면 읽는다. 저장소도 함께 골랐을 때나, 저장소만 다시 살필 때도 그렇다."""
    repo = put(tmp_path / "저장소", {
        ".gitignore": "private/\n", "읽기.md": "", "private/일기.txt": "", "private/안/.gitignore": "숨김.md\n", "private/안/숨김.md": "",
        "private/안/메모.md": "", "다른/private/a.txt": ""})
    git(repo, "init", "-q")
    private = repo / "private"
    assert read(private) == {"일기.txt", "안/숨김.md", "안/메모.md"}          # 저장소가 아니면 .gitignore는 글일 뿐이다
    put(private, {"안/package.json": "{}"})
    assert read(private) == {"일기.txt", "안/메모.md"}
    assert read(repo) == {"읽기.md"} and read(repo, private) == {"읽기.md", "private/일기.txt", "private/안/메모.md"}
    with IndexStore(tmp_path / "index.sqlite") as store:
        scope = indexer.Chosen([repo, private])
        made = lambda: indexer.Indexer(store, FakeEmbedder(), chosen=lambda: scope)  # noqa: E731
        put(private, {"일기.txt": "가"})
        made().sync([repo, private])
        report = made().sync([repo])                 # 앱을 켤 때는 고른 폴더를 하나씩 확인한다
        assert (report.removed, report.results) == (0, {})


@needs_git
def test_a_chosen_submodule_inside_an_ignored_folder(tmp_path):
    """무시하는 폴더에 일부러 넣은 하위 모듈을 바로 골랐다. 저장소가 그 모듈을 추적한다고 해서 안의 파일을 모두 무시하면 안 된다."""
    repo = put(tmp_path / "저장소", {".gitignore": "vendor/\n", "읽기.md": "", "vendor/모듈/안내.md": "", "vendor/모듈/비밀.txt": "",
                                 "vendor/모듈/.gitignore": "비밀.txt\n"})
    module = repo / "vendor" / "모듈"
    for folder in (repo, module):
        git(folder, "init", "-q")
    git(module, "add", ".")
    git(module, "commit", "-qm", "1")
    git(repo, "add", "-f", "vendor/모듈")
    assert read(module) == {"안내.md"} and read(repo) == {"읽기.md"}


@needs_git
@pytest.mark.parametrize("rules, private", [
    ("*\n!.gitconfig\n", False), ("/*\n!/.config/\n", False), ("*\n!*/\n!.gitconfig\n", False), ("*.pdf\n*.jpg\n", False),
    ("/Documents/\n", False), (".cache/\n*.log\n/Documents/비밀.txt\n/Documents/열쇠/\n", True)])
@pytest.mark.parametrize("where", ["home", "above home", "drive"])
def test_a_home_folder_kept_in_git_does_not_hide_documents(tmp_path, monkeypatch, rules, private, where):
    """설정 파일을 Git으로 관리하려고 사용자 폴더나 드라이브 맨 위를 저장소로 만든 사람: 나머지를 모두 무시해 두었어도 고른 폴더의
    문서는 읽는다. 이름을 집어 무시한 것은 읽지 않고, 그 안의 저장소는 자기 규칙을 그대로 듣는다."""
    top = put(tmp_path / "위", {
        ".gitignore": rules, "Documents/편지.txt": "", "Documents/사진.jpg": "", "Documents/비밀.txt": "", "Documents/열쇠/a.md": "",
        "Documents/앱/.gitignore": "private/\n", "Documents/앱/읽기.md": "", "Documents/앱/private/b.txt": "",
        "Documents/과제/package.json": "{}", "Documents/과제/.gitignore": "초안.md\n", "Documents/과제/초안.md": "", "Documents/과제/보고서.md": ""})
    git(top, "init", "-q")
    git(top / "Documents" / "앱", "init", "-q")
    if where == "drive":
        real = crawler.rules.forbidden_root_reason
        monkeypatch.setattr(crawler.rules, "forbidden_root_reason", lambda path: "drive root" if path == top else real(path))
    else:
        monkeypatch.setattr(Path, "home", lambda: top if where == "home" else top / "사람")
    hidden = {"비밀.txt", "열쇠/a.md"} if private else set()
    assert read(top / "Documents") == {"편지.txt", "사진.jpg", "비밀.txt", "열쇠/a.md", "앱/읽기.md", "과제/보고서.md"} - hidden
    alone(monkeypatch, top)
    monkeypatch.setattr(crawler, "GIT", None)       # git이 없어도 사용자 폴더의 규칙 때문에 문서가 모두 사라지지는 않는다
    assert {"편지.txt", "사진.jpg"} <= names(top / "Documents", crawler.crawl([top / "Documents"]))


@needs_git
def test_a_project_without_a_repository_still_has_its_rules(tmp_path):
    """git init을 하지 않았거나 .git 없이 복사한 프로젝트: .gitignore가 있으면 듣고, 없으면 모두 읽는다."""
    root = put(tmp_path / "작업", {
        "앱/package.json": "{}", "앱/.gitignore": "private/\n!private/공개.txt\n메모.TXT\n", "앱/private/일기.txt": "", "앱/메모.txt": "",
        "앱/읽기.md": "", "앱/packages/b/package.json": "{}", "앱/packages/b/.gitignore": "초안.md\n", "앱/packages/b/초안.md": "",
        "앱/packages/b/private/c.txt": "", "앱/packages/b/설계.md": "", "과제/requirements.txt": "", "과제/private/보고서.txt": ""})
    assert read(root) == {"앱/읽기.md", "앱/packages/b/설계.md", "과제/private/보고서.txt"}


@needs_git
@pytest.mark.parametrize("trouble", ["broken", "moved", "other owner"])
def test_a_repository_git_does_not_open_still_has_its_rules(tmp_path, monkeypatch, trouble):
    """깨진 저장소, 복사해 온 하위 모듈, 소유자가 다른 폴더(공유 폴더, 외장 드라이브): git이 열어 주지 않아도 적힌 규칙은 듣고, 나머지
    문서는 읽는다."""
    root = put(tmp_path / "작업", {"앱/.gitignore": "private/\n", "앱/private/a.txt": "", "앱/읽기.md": "", "앱/문서/b.md": "", "앱/문서/열쇠.txt": ""})
    wanted = {"읽기.md", "문서/b.md", "문서/열쇠.txt"}
    if trouble == "moved":
        put(root, {"앱/.git": "gitdir: ../없는 곳"})
    else:
        put(root, {"앱/.git/info/exclude": "열쇠.txt\n"})
        wanted.remove("문서/열쇠.txt")
    if trouble == "other owner":
        git(root / "앱", "init", "-q")
        monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    assert read(root / "앱") == wanted and read(root) == {f"앱/{name}" for name in wanted}
    assert read(root / "앱" / "문서") == {"b.md", "열쇠.txt"} & {Path(name).name for name in wanted}


def test_without_git_rules_are_taken_as_a_no(tmp_path, monkeypatch):
    """git이 없으면: 무시 규칙이 있는 곳의 문서는 읽지 않는다. 규칙이 없으면 읽는다. 코드 색인은 전처럼 모두 읽는다."""
    root = put(tmp_path / "작업", {"앱/.git/info/exclude": "# 설명뿐\n", "앱/읽기.md": "", "앱/문서/.gitignore": "private/\n",
                                "앱/문서/a.md": "", "앱/문서/Screenshot 1.png": "", "둘/.git/info/exclude": "b.md\n", "둘/a.md": "", "셋/c.md": ""})
    alone(monkeypatch, root)
    monkeypatch.setattr(crawler, "GIT", None)
    assert read(root) == {"앱/읽기.md", "앱/문서/Screenshot 1.png", "셋/c.md"}
    assert read(root / "앱" / "문서") == {"Screenshot 1.png"} and read(root / "셋") == {"c.md"}
    assert read(root, code=True) == {"앱/읽기.md", "앱/문서/a.md", "둘/a.md", "셋/c.md"}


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


@needs_git
def test_rules_of_a_submodule_and_marks_of_a_build_are_followed_while_the_app_runs(tmp_path):
    """하위 모듈의 info/exclude는 바깥 저장소의 .git 안에 있다. 빌드 표지는 생기거나 없어질 때만 폴더를 다시 살핀다."""
    library = put(tmp_path / "라이브러리", {"안내.md": "가"})
    root = put(tmp_path / "작업", {"앱/읽기.md": "나", "앱/만든 것/기록.md": "다"})
    for folder in (library, root / "앱"):
        git(folder, "init", "-q")
    git(library, "add", ".")
    git(library, "commit", "-qm", "1")
    git(root / "앱", "submodule", "add", "-q", str(library), "모듈")
    watch = WatchService([str(root)], [], index=tmp_path / "index.sqlite")

    def after(action: str, path: Path) -> set[str]:
        target = watch._relevant(action, str(path))
        assert target is not None and watch.ai_allows(target)
        indexer.Indexer(store, FakeEmbedder()).sync_paths([root], [target])
        return {Path(p).name for p in store.files_under(str(root.resolve()))}

    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.Indexer(store, FakeEmbedder()).sync([root])
        rule = put(root / "앱" / ".git" / "modules" / "모듈", {"info/exclude": "새것.md\n"}) / "info" / "exclude"
        put(root, {"앱/모듈/새것.md": "라"})
        assert after("modified", rule) == {"안내.md", "읽기.md", "기록.md"}
        rule.write_text("", encoding="utf-8")
        assert after("modified", rule) == {"안내.md", "읽기.md", "기록.md", "새것.md"}
        for mark in crawler.rules.BUILT_MARKERS:
            path = put(root / "앱" / "만든 것", {mark: ""}) / mark
            assert after("added", path) == {"안내.md", "읽기.md", "새것.md"}
            assert watch._relevant("modified", str(path)) != str(path.parent)
            path.unlink()
            assert after("removed", path) == {"안내.md", "읽기.md", "기록.md", "새것.md"}
    watch.shutdown()
