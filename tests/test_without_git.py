"""git을 실행할 수 없거나 git이 답하지 않을 때: 무시 규칙에 걸리지 않는 것이 분명한 문서는 읽고, 걸릴 수 있는 것은 읽지 않는다 (모델 없이)."""

import os
import random
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from noseout import crawler, indexer
from noseout.store import IndexStore
from noseout.watcher import WatchService
from test_git_ignored_documents import alone, git, needs_git, put, read
from test_review_fixes import FakeEmbedder

TREE = ["평범한.md", "사진.jpg", "초안.md", "#메모.md", "private/일기.md", "private/안/a.md", "문서/계획.md", "문서/초안.md", "문서/깊은/초안.md",
        "문서/깊은/private/b.md", "문서/Tmx/c.md", "문서/atmx/d.md"]
DRAFTS, PRIVATE = {"초안.md", "문서/초안.md", "문서/깊은/초안.md"}, {"private/일기.md", "private/안/a.md", "문서/깊은/private/b.md"}
DOCUMENTS = {name for name in TREE if name.startswith("문서/")}


@pytest.fixture
def no_git(tmp_path, monkeypatch):
    alone(monkeypatch, tmp_path)
    monkeypatch.setattr(crawler, "GIT", None)


@pytest.mark.parametrize("rules, hidden", [
    ("", set()), ("# 설명뿐\n\n   \n#private/\n", set()), ("*.log\n", set()), ("\n/\n", set()), ("!평범한.md\n", set()), ("[초안.md\n", set()),
    ("private/\n", PRIVATE), ("private\n", PRIVATE), ("/private/\n", {"private/일기.md", "private/안/a.md"}), ("*.md/\n", set()),
    ("초안.md\n", DRAFTS), ("/초안.md\n", {"초안.md"}), ("문서/초안.md\n", {"문서/초안.md"}), ("문서/*.md\n", {"문서/계획.md", "문서/초안.md"}),
    ("문서/**/초안.md\n", DRAFTS - {"초안.md"}), ("**/초안.md\n", DRAFTS), ("문서/**\n", DOCUMENTS), ("문서/*\n", DOCUMENTS), ("**/깊은/**/b.md\n", {"문서/깊은/private/b.md"}),
    ("*\n", set(TREE)), ("**\n", set(TREE)), ("/*\n", set(TREE)), ("*/\n", {name for name in TREE if "/" in name}),
    ("PRIVATE/\n*.JPG\n", PRIVATE | {"사진.jpg"}), ("*.md\n!평범한.md\n!문서/\n", set(TREE) - {"사진.jpg"}), ("private/\n!private/일기.md\n", PRIVATE),
    ("[Tt]mx/\n[._]*.sw[a-p]\n*.py[cod]\n~$*\n", {"문서/Tmx/c.md"}), ("??????.md\n", DRAFTS | {"private/일기.md", "문서/계획.md"}), ("[!x]mx/\n", {"문서/Tmx/c.md"}),
    ("\\#메모.md\n", {"#메모.md"}), ("\ufeffprivate/  \r\n초안.md\r\n", PRIVATE | DRAFTS), ("*초*안*\n", DRAFTS)])
def test_only_what_a_rule_may_ignore_is_left_out(tmp_path, no_git, rules, hidden):
    """저장소를 품은 폴더, 저장소, 저장소의 일부 가운데 무엇을 골라도 같다. 전체 걷기와 바뀐 것만 살피기도 같다(read)."""
    root = put(tmp_path / "작업", {"앱/.git/HEAD": "", **{f"앱/{name}": "" for name in TREE}})
    (root / "앱" / ".gitignore").write_bytes(rules.encode("utf-8"))
    wanted = set(TREE) - hidden
    assert read(root / "앱") == wanted and read(root) == {f"앱/{name}" for name in wanted}
    # 고른 폴더 자체에 걸리는 줄은 듣지 않는다: 사용자가 고른 것이 먼저다
    inside = {"/*\n": DOCUMENTS, "*/\n": {"문서/계획.md", "문서/초안.md"}}.get(rules, wanted & DOCUMENTS)
    assert read(root / "앱" / "문서") == {name.removeprefix("문서/") for name in inside}


def test_rules_in_every_place_are_read(tmp_path, no_git):
    """하위 폴더의 .gitignore, .git/info/exclude, 저장소 안의 저장소, .git이 없는 프로젝트. 코드 색인은 전처럼 모두 읽는다."""
    root = put(tmp_path / "작업", {
        "앱/.git/info/exclude": "# 설명\n/열쇠.md\n", "앱/열쇠.md": "", "앱/읽기.md": "", "앱/문서/.gitignore": "private/\n/초안.md\n", "앱/문서/열쇠.md": "",
        "앱/문서/private/a.md": "", "앱/문서/private/Screenshot 1.png": "", "앱/문서/초안.md": "", "앱/문서/안/초안.md": "", "앱/private/b.md": "",
        "앱/도구/.git/info/exclude": "*.local.md\n", "앱/도구/a.local.md": "", "앱/도구/열쇠.md": "", "앱/a.local.md": "",
        "과제/package.json": "{}", "과제/.gitignore": "초안.md\n", "과제/초안.md": "", "과제/보고서.md": "", "글/.gitignore": "*\n", "글/c.md": ""})
    hidden = {"앱/열쇠.md", "앱/문서/private/a.md", "앱/문서/초안.md", "앱/도구/a.local.md", "과제/초안.md"}
    everything = {path.relative_to(root).as_posix() for path in root.rglob("*.md")}
    assert read(root) == everything - hidden | {"앱/문서/private/Screenshot 1.png"}
    assert read(root / "앱" / "문서" / "안") == {"초안.md"} and read(root / "앱" / "도구") == {"열쇠.md"}
    assert read(root, code=True) == everything


def test_a_folder_chosen_by_the_user_comes_first_without_git(tmp_path, no_git):
    """저장소가 통째로 무시하는 폴더를 바로 골랐으면, git이 있을 때처럼 읽는다. 그 안의 것을 집어 무시한 줄은 듣는다."""
    repo = put(tmp_path / "저장소", {".git/HEAD": "", ".gitignore": "private/\n*.key.md\n", "읽기.md": "", "private/일기.md": "", "private/a.key.md": "",
                                 "private/안/private/b.md": ""})
    assert read(repo / "private") == {"일기.md"} and read(repo) == {"읽기.md"} and read(repo / "private" / "안" / "private") == {"b.md"}


@pytest.mark.parametrize("rules, wanted", [
    ("*\n!.gitconfig\n", {"편지.txt", "비밀.txt"}), ("*.pdf\n", {"편지.txt", "비밀.txt"}), (".cache/\n/Documents/비밀.txt\n", {"편지.txt"}), ("/Documents/\n", {"편지.txt", "비밀.txt"})])
def test_a_home_folder_kept_in_git_without_git(tmp_path, monkeypatch, no_git, rules, wanted):
    """사용자 폴더가 저장소이면: 평범한 문서까지 모두 무시하는 규칙은 듣지 않고, 이름을 집어 무시한 것만 있으면 듣는다."""
    top = put(tmp_path / "위", {".git/HEAD": "", ".gitignore": rules, "Documents/편지.txt": "", "Documents/비밀.txt": "",
                                "Documents/과제/package.json": "{}", "Documents/과제/.gitignore": "초안.md\n", "Documents/과제/초안.md": ""})
    monkeypatch.setattr(Path, "home", lambda: top)
    assert read(top / "Documents") == wanted


@pytest.mark.skipif(os.name != "nt", reason="Windows paths")
@pytest.mark.parametrize("git_is_there", [pytest.param(True, marks=needs_git), False])
def test_a_changed_path_written_in_another_case(tmp_path, monkeypatch, git_is_there):
    """감시가 준 경로의 대소문자가 고른 폴더와 달라도 같은 답이다."""
    root = put(tmp_path / "work", {
        "앱/package.json": "{}", "앱/.gitignore": "*.key.md\n", "앱/문서/읽기.md": "", "앱/문서/a.key.md": "",
        "저장소/.git/HEAD": "", "저장소/.gitignore": "private/\n*.key.md\n", "저장소/private/읽기.md": "", "저장소/private/a.key.md": ""})
    alone(monkeypatch, tmp_path)
    if not git_is_there:
        monkeypatch.setattr(crawler, "GIT", None)
    for chosen, wanted in ((root / "앱", {"읽기.md"}), (root / "저장소" / "private", {"읽기.md", "a.key.md"} if git_is_there else {"읽기.md"})):
        targets = [Path(str(chosen).upper()) / path.relative_to(chosen) for path in chosen.rglob("*.md")]
        found = crawler.crawl_targets([chosen], targets)[0].files
        assert {Path(f.path).name for f in found} == {Path(f.path).name for f in crawler.crawl([chosen]).files} == wanted


@needs_git
@pytest.mark.parametrize("kind", ["worktree", "submodule"])
def test_rules_kept_outside_the_folder(tmp_path, monkeypatch, kind):
    """워크트리와 하위 모듈은 .git이 파일이다. 규칙이 없으면 모두 읽고, 본래 저장소에 적힌 규칙이 있으면 그것에 걸리는 것만 읽지 않는다."""
    main = put(tmp_path / "본래", {"읽기.md": "", "열쇠.md": ""})
    git(main, "init", "-q")
    git(main, "add", "읽기.md")
    git(main, "commit", "-qm", "1")
    if kind == "worktree":
        place, exclude = tmp_path / "작업", main / ".git" / "info" / "exclude"
        git(main, "worktree", "add", "-q", str(place))
    else:
        outer = put(tmp_path / "바깥", {"a.md": ""})
        place, exclude = outer / "모듈", outer / ".git" / "modules" / "모듈" / "info" / "exclude"
        git(outer, "init", "-q")
        git(outer, "submodule", "add", "-q", str(main), "모듈")
    put(place, {"열쇠.md": "", "문서/열쇠.md": "", "문서/b.md": ""})
    assert (place / ".git").is_file()
    alone(monkeypatch, tmp_path)
    everything = {"읽기.md", "열쇠.md", "문서/열쇠.md", "문서/b.md"}
    for rules, hidden in (("# 설명뿐\n", set()), ("/열쇠.md\n", {"열쇠.md"}), ("열쇠.md\n", {"열쇠.md", "문서/열쇠.md"})):
        exclude.write_text(rules, encoding="utf-8")
        with monkeypatch.context() as without:
            without.setattr(crawler, "GIT", None)
            assert read(place) == everything - hidden and read(place / "문서") == {"열쇠.md", "b.md"} - {Path(name).name for name in hidden if "/" in name}
        assert read(place) == everything - hidden
    monkeypatch.setattr(crawler, "GIT", None)
    (place / ".git").unlink()                      # git이 만든 것은 숨김 파일이라 덮어쓸 수 없다
    put(place, {".git": "gitdir: ../없는 곳"})
    assert read(place) == everything


@pytest.mark.parametrize("encoding", ["utf-16", "cp949"])
def test_rules_in_another_encoding_mean_what_was_written(tmp_path, no_git, encoding):
    repo = put(tmp_path / "저장소", {".git/HEAD": "", "비밀/a.md": "", "b.log.md": "", "읽기.md": ""})
    (repo / ".gitignore").write_bytes("# 설명\r\n비밀/\r\n*.log.md\r\n".encode(encoding))
    assert read(repo) == {"읽기.md"}


def found_in(store, root: Path) -> set[str]:
    return {Path(path).name for path in store.files_under(str(root.resolve()))}


@pytest.mark.parametrize("trouble", ["not text", "zeros", "denied", "too long", "unconnected share"])
def test_rules_that_cannot_be_read(tmp_path, monkeypatch, no_git, trouble):
    """규칙을 읽을 수 없으면 그 규칙이 쓰이는 곳에서만 새로 읽지도, 이미 읽은 것을 지우지도 않는다."""
    root = put(tmp_path / "작업", {"앱/.git/HEAD": "", "앱/문서/a.md": "가", "앱/b.md": "나"})
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.Indexer(store, FakeEmbedder()).sync([root])
        put(root, {"앱/문서/새것.md": "다", "앱/새글.md": "라", "앱/문서/.gitignore": "private/\n"})
        rules, wanted = root / "앱" / "문서" / ".gitignore", {"a.md", "b.md", "새글.md"}
        if trouble == "denied":
            real = crawler._small
            monkeypatch.setattr(crawler, "_small", lambda file: real(file) if file != str(rules) else (_ for _ in ()).throw(PermissionError(13, "denied")))
        elif trouble == "unconnected share":          # 본래 저장소가 지금 닿지 않는 공유 폴더에 있는 워크트리
            rules.unlink()
            put(root, {"앱/문서/.git": "gitdir: //없는-컴퓨터/공유/저장소/.git/worktrees/문서"})
        else:
            rules.write_bytes({"not text": b"private/\n\xff\xff\xff\xff\n", "zeros": bytes(50), "too long": b"a" * (crawler.MAX_RULES + 1)}[trouble])
        report = indexer.Indexer(store, FakeEmbedder()).sync([root])
        assert (report.added, report.removed) == (1, 0) and found_in(store, root) == wanted
        indexer.Indexer(store, FakeEmbedder()).sync_paths([root], [root / "앱" / "문서" / "a.md", root / "앱" / "문서" / "새것.md"])
        assert found_in(store, root) == wanted


def test_documents_stay_searchable_and_follow_changed_rules_without_git(tmp_path, no_git):
    """전에 읽은 문서는 그대로 남는다. 감시가 알려 준 규칙의 변화도 곧바로 따른다."""
    root = put(tmp_path / "작업", {"앱/.git/HEAD": "", "앱/읽기.md": "가", "앱/사진 설명.txt": "나", "앱/private/일기.txt": "다"})
    repo = root / "앱"
    watch = WatchService([str(root)], [], index=tmp_path / "index.sqlite")

    def changed(path: Path, text: str) -> set[str]:
        put(path.parent, {path.name: text})
        target = watch._relevant("modified", str(path))
        assert target is not None and watch.ai_allows(target)
        indexer.Indexer(store, FakeEmbedder()).sync_paths([root], [target])
        return found_in(store, root)

    everything = {"읽기.md", "사진 설명.txt", "일기.txt"}
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.Indexer(store, FakeEmbedder()).sync([root])
        for rules in ("", "# 설명뿐\n", "*.log\n"):
            put(repo, {".gitignore": rules})
            report = indexer.Indexer(store, FakeEmbedder()).sync([root])
            assert (report.added, report.removed, report.changed) == (0, 0, 0) and found_in(store, root) == everything
            assert changed(repo / "읽기.md", f"바뀐 글 {rules}") == everything
        assert changed(repo / ".gitignore", "private/\n") == everything - {"일기.txt"}
        assert changed(repo / ".git" / "info" / "exclude", "*.md\n") == {"사진 설명.txt"}
        assert changed(repo / ".gitignore", "") == {"사진 설명.txt", "일기.txt"}
        assert changed(repo / ".git" / "info" / "exclude", "") == everything      # 빠졌던 문서는 규칙이 풀리면 돌아온다
    watch.shutdown()


@needs_git
@pytest.mark.parametrize("code", [128, 0xC0000142])
@pytest.mark.parametrize("asked", ["check-ignore", "ls-files", ""])
def test_a_git_that_fails_for_a_while_removes_nothing(tmp_path, monkeypatch, code, asked):
    """git이 있는데 답하지 못했다(설정이 깨졌다, 색인 파일을 쓰는 중이다, PC를 끄는 중이라 실행되지 않는다): 이미 읽은 것은 그대로 두고, 규칙에
    걸릴 수 있는 것은 새로 읽지 않는다."""
    root = put(tmp_path / "앱", {"읽기.md": "가", "추적.local.md": "나", "문서/a.md": "다"})
    git(root, "init", "-q")
    git(root, "add", "-f", "추적.local.md")
    put(root, {".gitignore": "*.local.md\n"})
    everything, real = {"읽기.md", "추적.local.md", "a.md"}, subprocess.run
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.Indexer(store, FakeEmbedder()).sync([root])
        assert found_in(store, root) == everything
        put(root, {"새것.local.md": "라"})
        with monkeypatch.context() as failing:
            failing.setattr(crawler.subprocess, "run", lambda args, **more: SimpleNamespace(returncode=code, stdout=b"", stderr=b"")
                            if asked in args or not asked else real(args, **more))
            report = indexer.Indexer(store, FakeEmbedder()).sync([root])
            assert (report.added, report.removed) == (0, 0) and found_in(store, root) == everything
            indexer.Indexer(store, FakeEmbedder()).sync_paths([root], [root / "추적.local.md", root / "새것.local.md"])
            assert found_in(store, root) == everything
        report = indexer.Indexer(store, FakeEmbedder()).sync([root])
        assert (report.added, report.removed) == (0, 0) and found_in(store, root) == everything


def test_a_rule_with_many_stars_is_quick(tmp_path, no_git):
    """*가 많은 줄 하나 때문에 훑기가 멈추지 않는다."""
    repo = put(tmp_path / "저장소", {".git/HEAD": "", ".gitignore": "*a" * 60 + "b\n" + "**/a*" * 60 + "b\n", "a" * 100 + ".md": "", "a/" * 20 + "a.md": ""})
    assert len(read(repo)) == 2


NAMES = ["a", "b", "ab", "Ab", "private", "비밀", "메모", "x y", "[a]", "#a", "!a", "tmx", "a-b", "a.b", "^a", "é"]


def random_rules(rng: random.Random) -> bytes:
    """사람이 쓸 법한 줄과 이상한 줄을 섞은 무시 규칙."""
    def name() -> str:
        text = rng.choice(NAMES) if rng.random() < .8 else rng.choice(NAMES) + rng.choice([".md", ".txt"])
        for _ in range(rng.choice([0, 0, 0, 1, 1, 2])):
            at = rng.randrange(len(text) + 1)
            text = text[:at] + rng.choice(["*", "*", "*", "?", "??", "???", "**", "[ab]", "[a-p]", "[!a]", "[^b]", "[]a]", "[[:alpha:]]", "[B-a]", "[p-a]", "[",
                                           "]", "\\", "[\\]a]", "[+--]", "[.-9]", "[a-", "é", "*.md"]) + text[at + rng.randrange(2):]
        return rng.choice([text, text, text, text.upper(), text.upper(), "*", "**", "*.md", "*.TXT", "??", "??????", "????.md"])

    def line() -> str:
        text = "/".join(name() for _ in range(rng.choice([1, 1, 1, 1, 2, 3])))
        return (rng.choice(["", "", "", "", "!", "#", "\\#", "\\!", " "]) + rng.choice(["", "", "/", "**/"]) + text + rng.choice(["", "", "/", "/*", "/**"])
                + rng.choice(["", "", "", " ", "  ", "\\ ", "\t"]))

    text = rng.choice(["\n", "\n", "\r\n"]).join(line() for _ in range(rng.choice([1, 1, 1, 2, 4])))
    return rng.choice([b"", b"", b"\xef\xbb\xbf"]) + text.encode(rng.choice(["utf-8"] * 8 + ["cp949", "utf-16"]), "replace") + rng.choice([b"", b"\n"])


def random_case(folder: Path, seed: int) -> list[Path]:
    """무작위 저장소 하나. 돌려주는 것은 고를 폴더들: 저장소를 품은 폴더, 저장소, 그 하위 폴더들."""
    rng = random.Random(seed)
    top = folder / f"저장소{seed}"
    folders = [top]
    for _ in range(rng.randrange(2, 7)):
        folders.append(rng.choice(folders) / rng.choice(NAMES))
    for place in folders:
        put(place, {rng.choice(NAMES) + rng.choice([".md", ".txt", ".jpg", ".md.txt"]): "" for _ in range(3)})
    for place in rng.sample(folders, min(len(folders), rng.choice([1, 1, 2, 3]))):
        (place / ".gitignore").write_bytes(random_rules(rng))
    repos = [top] if rng.random() < .8 else []                       # 저장소가 아닌 프로젝트도 섞는다
    if rng.random() < .25:
        repos.append(rng.choice(folders[1:]))
    put(top, {"package.json": "{}"})
    for repo in repos:
        git(repo, "init", "-q")
        if rng.random() < .4:
            (repo / ".git" / "info" / "exclude").write_bytes(random_rules(rng))
        if rng.random() < .3:
            files = [path for path in repo.rglob("*.md") if ".git" not in path.parts]
            git(repo, "--literal-pathspecs", "add", "-f", *(str(path) for path in files[:2]))
    return [folder, top, *dict.fromkeys(folders[1:])]


def compare(folder: Path, seeds, monkeypatch) -> tuple[int, int, int]:
    """git이 있을 때 읽지 않는 것을 git 없이 읽는 일이 없는지 본다. (견준 횟수, git이 있을 때 읽은 수, git 없이 읽은 수)를 돌려준다."""
    asked = with_git = without_git = 0
    for seed in seeds:
        for chosen in random_case(folder / str(seed), seed):
            there = {found.path for found in crawler.crawl([chosen]).files}
            with monkeypatch.context() as without:
                without.setattr(crawler, "GIT", None)
                here = {found.path for found in crawler.crawl([chosen]).files}
            assert here <= there, (seed, str(chosen), here - there)
            asked, with_git, without_git = asked + 1, with_git + len(there), without_git + len(here)
    return asked, with_git, without_git


@needs_git
def test_nothing_git_ignores_is_read_without_git(tmp_path, monkeypatch):
    alone(monkeypatch, tmp_path)
    # 견줄 답이 이 PC의 전역 설정에 따라 달라지지 않게 한다
    for name, value in (("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", os.devnull), ("XDG_CONFIG_HOME", str(tmp_path))):
        monkeypatch.setenv(name, value)
    _, with_git, without_git = compare(tmp_path, range(20), monkeypatch)
    assert without_git > with_git / 3            # 아무것도 읽지 않아서 통과한 것이 아니다
