"""사용자가 고른 폴더만 걷는다. 원본 Crawler.swift처럼 숨김·개발 폴더·비밀 파일을 건너뛰고, 기계가 만든 이름의 미디어가 수백 개
모인 폴더(데이터셋)는 건너뛴다. 코드 프로젝트 안의 문서·사진·영상·녹음은 원본과 달리 색인하되, 빌드 결과·의존성 폴더에서는
원본처럼 스크린샷만 색인한다. Git이 무시하는 파일은 어디에 있든 스크린샷만 색인한다(_GitRules)."""

from __future__ import annotations

import codecs
import logging
import os
import re
import stat
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, NamedTuple

from . import programs, rules, scope

DATASET_MINIMUM = 300
LOOK_EVERY = 64           # 한 폴더에서 이만큼 볼 때마다 watching을 부른다
log = logging.getLogger("noseout")
clock = time.monotonic


class Stopped(Exception):
    """걷는 것을 그만두게 했다 (watching이 낸다)."""


OUTSIDE, PROJECT, BUILT = range(3)


class Place(NamedTuple):
    """폴더가 프로젝트의 어디인지."""
    kind: int = OUTSIDE
    project: str | None = None     # 고른 폴더 안에서 가장 바깥의 프로젝트 폴더


def _place(folder: Path, above: Place = Place()) -> Place:
    """`above`: 상위 폴더의 자리. 고른 폴더부터 차례로 내려가며 구한다."""
    if above.kind == OUTSIDE:
        return Place(PROJECT, str(folder)) if rules.is_project_root(folder) else above
    return Place(BUILT, above.project) if above.kind == BUILT or rules.is_built_folder(folder) else above


@dataclass
class Found:
    path: str
    kind: str
    size: int
    mtime: float
    file_id: int     # NTFS file ID (os.stat st_ino)
    device: int
    root: str | None = None       # 고른 폴더. 고른 폴더가 겹치면 안쪽 것
    project: str | None = None    # Place.project


@dataclass
class CrawlResult:
    files: list[Found] = field(default_factory=list)
    skipped: dict[str, str] = field(default_factory=dict)   # path → 이유 (보고용)
    unreadable: set[str] = field(default_factory=set)        # 열거·stat에 실패한 경로: 지워졌다고 보지 않는다
    roots: set[str] = field(default_factory=set)             # 사용자가 고른 폴더들 (normcase)
    watching: "Callable[[CrawlResult], None] | None" = field(default=None, repr=False)      # 걷는 동안 부른다 (crawl)

    def look(self) -> None:
        if self.watching is not None:
            self.watching(self)


def root_problem(root: str | Path) -> str | None:
    """고른 폴더를 색인할 수 없는 이유, 없으면 None. crawl과 UI(폴더 고를 때)가 같은 검사를 쓴다."""
    if not scope.storable(str(root)):
        return f"cannot store the name of {scope.printable(str(root))}"
    root = Path(root)
    # 고른 폴더 자체가 링크·정션이면 다른 곳을 가리킬 수 있다: 따라가지 않는다
    try:
        if rules.is_link(os.lstat(root)):
            return f"refusing to index {root}: it is a link or junction"
    except FileNotFoundError:
        return f"not a folder: {root}"
    reason = rules.forbidden_root_reason(root)
    if reason:
        return f"refusing to index {root}: {reason}"
    if not root.is_dir():
        return f"not a folder: {root}"
    return None


def file_problem(path: str | Path) -> str | None:
    """이름 결과에서 '내용 분석'으로 하나씩 고른 파일을 AI가 읽어도 되는지(2026-10-14). 그 파일만 승인하고 부모 폴더는 승인하지
    않는다. 폴더 색인과 같은 안전 규칙(링크·정션, 숨김, 비밀 파일, 시스템·개발 폴더, 클라우드 전용 파일, 지원 종류)을 쓴다.
    사용자 폴더 전체·드라이브 루트 바로 아래의 파일도 사용자가 그 파일을 직접 골랐으면 허용한다(폴더 전체 금지 규칙은 그대로).
    돌려주는 값: None | name | missing | link | folder | hidden | secret | unsupported | system | developer | cloud"""
    if not scope.storable(str(path)):
        return "name"
    path = Path(os.path.abspath(path))
    try:
        st = os.lstat(path)
    except OSError:
        return "long" if scope.too_long(path) else "missing"
    if stat.S_ISDIR(st.st_mode):
        return "folder"
    if not scope.readable_file(path):
        return "link"
    if rules.is_hidden(path.name, st):
        return "hidden"
    verdict, detail = rules.classify(path.name)
    if rules.is_secret(path.name):
        return "secret"
    if verdict != "index":
        return "unsupported"
    if rules.system_folder_reason(path.parent):
        return "system"
    for folder in path.parents:
        if rules.folder_skip_reason(folder):
            return "developer"
    if rules.is_placeholder(st):
        return "cloud"
    return None


UNSTORABLE = "name cannot be stored"     # 짝 없는 서로게이트가 든 이름(scope.storable): 그 항목만 건너뛴다


def crawl_files(paths: list[str | Path]) -> CrawlResult:
    """하나씩 고른 파일들(file_problem을 통과한 것만). 없어진 파일은 결과에 넣지 않아 색인에서 지워진다."""
    result = CrawlResult()
    for raw in paths:
        path = Path(os.path.abspath(raw))
        problem = file_problem(path)
        if problem == "missing":
            continue
        if problem:
            result.skipped[str(path)] = problem
            continue
        try:
            full = os.stat(path, follow_symlinks=False)
        except OSError:
            result.unreadable.add(str(path))
            continue
        result.files.append(Found(str(path), rules.classify(path.name)[1], full.st_size, full.st_mtime, full.st_ino,
                                  full.st_dev))
    return result


def crawl(roots: list[str | Path], exclusions: list[str | Path] | None = None, code: bool = False,
          chosen: list[str | Path] | None = None, watching: Callable[[CrawlResult], None] | None = None) -> CrawlResult:
    """`code`: 코드 색인용으로 걷는다(6단계, 원본 Crawler의 options.code): 코드 파일만(rules.classify_code), 남의 코드·
    빌드 폴더와 서브모듈 제외. 데이터셋·프로젝트 규칙은 일반 색인에만. git이 무시하는 파일은 둘 다 뺀다(일반 색인은 스크린샷만 남긴다).
    `chosen`: 사용자가 고른 폴더 전부. `roots`가 그 일부일 때 준다: 안쪽에 따로 고른 폴더는 거기서부터 다시 본다.
    `watching`: 걷는 동안 지금까지 찾은 것을 들고 자주 부른다. 첫 실행 창이 세는 데 쓴다. 여기서 Stopped를 내면 바로 그만둔다."""
    exclusions = exclusions or []
    result = CrawlResult(roots=_keys([*roots, *(chosen or [])]), watching=watching)
    for root in roots:
        root = Path(root)
        problem = root_problem(root)
        if problem:
            raise ValueError(problem)
        _walk(root.resolve(), root.resolve(), Place(), result=result, exclusions=exclusions, code=code)
    if not code:
        _drop_datasets(result, {str(Path(r).resolve()) for r in roots})
    _leave_out_ignored(result, code)
    return result


def _keys(folders: list[str | Path]) -> set[str]:
    return {os.path.normcase(Path(folder).resolve()) for folder in folders}


def _listed(folder: Path, result: CrawlResult):
    """폴더의 항목들. 항목이 아주 많거나 드라이브가 느려 여기서 오래 걸릴 수 있다."""
    with os.scandir(folder) as entries:
        for at, entry in enumerate(entries):
            if at % (LOOK_EVERY * 16) == 0:
                result.look()
            yield entry


def _walk(folder: Path, root: Path, above: Place, result: CrawlResult, exclusions: list[str | Path],
          recursive: bool = True, code: bool = False) -> None:
    if scope.excluded(folder, exclusions):
        result.skipped[str(folder)] = "excluded by user"
        return
    if os.path.normcase(folder) in result.roots:
        root, above = folder, Place()       # 고른 폴더 안에 따로 고른 폴더: 바깥에서 왔어도 그 폴더를 바로 걸은 것과 같다
    place = _place(folder, above)
    result.look()
    try:
        entries = list(_listed(folder, result))
    except OSError as error:
        result.skipped[str(folder)] = f"unreadable: {error.strerror}"
        result.unreadable.add(str(folder))
        return
    for at, entry in enumerate(sorted(entries, key=lambda e: e.name)):
        if at % LOOK_EVERY == 0:
            result.look()
        if not scope.storable(entry.name):
            result.skipped[scope.printable(entry.path)] = UNSTORABLE
            continue
        if scope.excluded(entry.path, exclusions):
            result.skipped[entry.path] = "excluded by user"
            continue
        try:
            st = entry.stat(follow_symlinks=False)
        except OSError:
            result.unreadable.add(entry.path)
            continue
        _visit(Path(entry.path), st, root, place, result, exclusions, recursive, code)


def _visit(path: Path, st: os.stat_result, root: Path, place: Place, result: CrawlResult,
           exclusions: list[str | Path], recursive: bool = True, code: bool = False) -> None:
    """폴더 항목 하나의 판정. 전체 걷기와 감시(바뀐 경로만 살피기)가 같은 규칙을 쓰도록 나눴다."""
    if rules.is_link(st):
        result.skipped[str(path)] = "link"
        return
    if rules.is_hidden(path.name, st):
        return  # 원본처럼 숨김은 보고하지 않고 지나간다
    if stat.S_ISDIR(st.st_mode):
        # 고른 폴더 안에 시스템·앱 데이터 폴더가 있어도 들어가지 않는다
        reason = rules.folder_skip_reason(path) or rules.forbidden_root_reason(path) \
            or (rules.code_skip_reason(path) if code else None)
        if reason:
            result.skipped[str(path)] = reason
        elif recursive:
            _walk(path, root, place, result, exclusions, code=code)
        return
    verdict, detail = rules.classify_code(path.name) if code else rules.classify(path.name)
    if verdict == "skip":
        result.skipped[str(path)] = detail
        return
    if verdict != "index":
        return
    if code and rules.extension(path.name) in ("ts", "mts") and not rules.is_placeholder(st) and rules.is_mpeg_ts(path):
        return  # 영상(MPEG-TS)이지 TypeScript가 아니다
    if not code and place.kind and detail != "screenshot" and (place.kind == BUILT or rules.is_project_file(path.name)):
        result.skipped[str(path)] = "built or vendored file" if place.kind == BUILT else "project file"
        return
    if rules.is_placeholder(st):
        result.skipped[str(path)] = "cloud-only file"
        return
    # Windows에서 DirEntry.stat()은 st_ino·st_dev를 0으로 준다: 색인할 파일만 os.stat으로 실제 file ID를 읽는다
    try:
        full = os.stat(path, follow_symlinks=False)
    except OSError:
        result.unreadable.add(str(path))
        return
    limit = rules.MAX_NOTEBOOK_BYTES if rules.extension(path.name) == "ipynb" else rules.MAX_CODE_BYTES
    if code and full.st_size > limit:
        result.skipped[str(path)] = "too big to be written by hand"
        return
    result.files.append(Found(str(path), detail, full.st_size, full.st_mtime, full.st_ino, full.st_dev,
                              str(root), place.project))


def crawl_targets(roots: list[str | Path], targets: list[str | Path],
                  exclusions: list[str | Path] | None = None, code: bool = False) -> tuple[CrawlResult, set[str]]:
    """감시가 알려 준 경로만 살핀다(6단계). 결과와 함께 '살핀 범위'(normcase 경로)를 준다: 그 경로(폴더면 그 아래)의
    기존 색인만 찾은 결과와 맞춘다. 전체 걷기와 같은 판정을 쓰려고 고른 폴더에서 대상까지의 상위 폴더도 다시 확인한다.
    - 없어진 경로(FileNotFoundError)만 살핀 범위에 넣는다: 지워진 것으로 맞춘다.
    - 접근이 안 되는 경로·고른 폴더 자체의 문제는 unreadable로 두어 기존 색인을 지우지 않는다.
    - 상위 폴더가 링크·정션·숨김·건너뛸 폴더가 되었으면 전체 걷기처럼 그 아래 파일을 색인 대상에서 뺀다."""
    exclusions = exclusions or []
    result = CrawlResult(roots=_keys(roots))
    covered: set[str] = set()
    whole: list[Path] = []   # 하위까지 다 걸은 폴더 (데이터셋 판정에 폴더 전체가 들어 있다)
    resolved_roots = [Path(r).resolve() for r in roots]
    targets = [Path(os.path.abspath(t)) for t in targets]
    # 같은 묶음에 상위 폴더가 있으면 그 폴더를 걸을 때 함께 본다 (예: 복사해 넣은 폴더와 그 안의 파일 이벤트)
    targets = [t for t in targets if not any(o != t and scope.contains(o, t) for o in targets)]
    for target in targets:
        target = Path(os.path.abspath(target))
        owners = [r for r in resolved_roots if scope.contains(r, target)]
        if not owners or scope.excluded(target, exclusions):
            continue
        root = max(owners, key=lambda r: len(str(r)))
        if root_problem(root):
            result.unreadable.add(str(target))   # 고른 폴더가 사라졌거나 열리지 않음: 삭제로 보지 않는다
            continue
        place, gone, blocked = _place(root), False, False
        folder = root
        try:
            for part in target.relative_to(root).parts[:-1]:
                folder = folder / part
                st = os.lstat(folder)
                if rules.is_link(st) or rules.is_hidden(part, st) or not stat.S_ISDIR(st.st_mode) \
                        or rules.folder_skip_reason(folder) or rules.forbidden_root_reason(folder) \
                        or (code and rules.code_skip_reason(folder)):
                    blocked = True
                    break
                place = _place(folder, place)
        except FileNotFoundError:
            gone = True
        except OSError:
            result.unreadable.add(str(target))
            continue
        if target == root:
            covered.add(os.path.normcase(str(target)))
            _walk(target, root, Place(), result, exclusions, code=code)
            whole.append(target)
            continue
        covered.add(os.path.normcase(str(target)))
        if gone or blocked:
            continue
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            continue
        except OSError:
            covered.discard(os.path.normcase(str(target)))
            result.unreadable.add(str(target))
            continue
        if stat.S_ISDIR(st.st_mode) and not rules.is_link(st):
            whole.append(target)
        _visit(target, st, root, place, result, exclusions, code=code)
    if not code:
        _drop_datasets(result, {str(r) for r in resolved_roots}, whole, exclusions)
    _leave_out_ignored(result, code)
    return result, covered


def _drop_datasets(result: CrawlResult, roots: set[str], whole: list[Path] | None = None,
                   exclusions: list[str | Path] | None = None) -> None:
    groups: dict[tuple[str, str], list[Found]] = defaultdict(list)
    for f in result.files:
        folder = str(Path(f.path).parent)
        if f.kind in ("image", "screenshot") and folder not in roots:
            groups[(folder, f.kind)].append(f)
    drop = set()
    for (folder, kind), files in groups.items():
        if whole is not None and not any(scope.contains(w, folder) for w in whole):
            # 감시로 일부 파일만 살폈다: 전체 걷기와 같은 판정이 되도록 그 폴더의 파일 전체(하위 폴더 제외)로 센다
            try:
                many = len(os.listdir(folder)) >= DATASET_MINIMUM
            except OSError:
                many = False
            if not many:
                continue
            listing = CrawlResult()
            _walk(Path(folder), Path(folder), _place_above(Path(folder), roots), listing, exclusions or [],
                  recursive=False)
            everything = [f for f in listing.files if f.kind == kind]
        else:
            everything = files
        if len(everything) >= DATASET_MINIMUM:
            machine = sum(rules.looks_machine_named(Path(f.path).stem) for f in everything)
            if machine / len(everything) >= 0.7:
                drop.update(f.path for f in files)
                result.skipped[folder] = f"looks like a dataset ({len(everything)} files)"
    result.files = [f for f in result.files if f.path not in drop]


def _place_above(folder: Path, roots: set[str]) -> Place:
    """상위 폴더의 자리. 전체 걷기처럼 고른 폴더부터 본다(고른 폴더 위는 보지 않는다)."""
    chosen = [Path(r) for r in roots if scope.contains(r, folder)]
    place = Place()
    if not chosen:
        return place
    path = max(chosen, key=lambda r: len(str(r)))
    for part in folder.relative_to(path).parts:
        place = _place(path, place)
        path = path / part
    return place


# git이 무시하는 파일 (원본 GitRepos·GitFiles). 코드 색인은 빼고, 일반 색인은 스크린샷만 남긴다

GIT = programs.find("git")
# 받은 폴더의 저장소 설정(.git/config)이 프로그램을 실행하지 못하게 막는다. 명령줄 설정은 저장소 설정보다 우선한다.
# 원본 DigUp(Crawler.swift의 GitFiles)에서 옮겼다(MIT, THIRD_PARTY_NOTICES.md). 다만 원본처럼 사용자·시스템 설정까지 빼지는
# 않는다: 사용자의 전역 무시 규칙(core.excludesFile)과 safe.directory가 빠져 색인 대상이 달라지고, 그 설정은 받은 폴더가 아니라
# 사용자가 직접 정한 것이다.
GIT_SAFE = ("-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}")
# 읽기만 하는 일이라 저장소가 정한 원격에 연결하지 않는다. 앞의 변수는 새 git만 알아서, 옛 git에서도 통하는 "허용하는 전송 방식
# 없음"을 함께 둔다.
GIT_OFFLINE = {"GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": "none"}
# 저장소로 열 수 없는 폴더의 무시 규칙을 git으로 읽을 때 쓰는 빈 저장소
NO_REPOSITORY = Path(__file__).parent / "assets" / "no-repository"
# 색인하는 종류마다 하나씩, 사람이 쓸 법한 이름의 파일 (_GitRules._ask)
ORDINARY = [f"NoseOut.{ext}" for ext in sorted({"pdf"} | rules.DOC_EXTENSIONS | rules.IMAGE_EXTENSIONS | rules.AUDIO_EXTENSIONS
                                               | rules.VIDEO_EXTENSIONS)]


def git_ignored(folder: str, relative: list[str], trial: list[str] = ()) -> dict[str, str | None] | None:
    """`folder` 기준 상대 경로(normcase) 가운데 그 저장소가 무시하는 것 → 그 규칙이 적힌 파일. 저장소에 넣은(추적하는) 파일은 규칙에
    걸려도 무시하지 않는 것이다. 저장소가 아니거나 git이 저장소로 열어 주지 않으면(깨졌거나 소유자가 다른 폴더) 적힌 규칙만으로 답한다.
    `trial`: 함께 물을 이름들. 하나라도 규칙에 걸리면 부른 쪽이 나머지를 쓰지 않으므로 추적하는 파일을 묻지 않고 바로 답한다.
    규칙에는 걸리지만 추적하는지 알 수 없으면 값이 None이다. git이 없거나 답하지 않으면 None, 실행하지 못했거나 시간이 지났으면 예외.
    읽기만 한다."""
    if GIT is None:
        return None
    if not relative and not trial:
        return {}
    # --no-index: 안쪽 저장소의 파일도 묻는다(하위 모듈의 파일이 하나라도 있으면 git이 묶음 전체에 답하지 않는다). 추적하는 파일은
    # 따로 뺀다: check-ignore에 맡기면 물은 파일 수 × 추적하는 파일 수만큼 걸린다
    ask = ("check-ignore", "-z", "--verbose", "--no-index", "--stdin")
    paths = "\0".join(r.replace(os.sep, "/") for r in (*relative, *trial)) + "\0"

    def ruled(answer: list[str]) -> dict[str, str]:
        return {os.path.normcase(os.path.normpath(path)): source for source, _, pattern, path in zip(*[iter(answer)] * 4)
                if not pattern.startswith("!")}       # !로 시작하는 규칙: 무시하지 않는다

    answer = _git(folder, ask, paths) if os.path.exists(os.path.join(folder, ".git")) else None
    if answer is not None:
        found = ruled(answer)
        if not found or any(os.path.normcase(name) in found for name in trial):
            return found
        tracked = _git(folder, ("ls-files", "-z", "--cached", "--ignored", "--exclude-standard"))
        if tracked is None:
            return dict.fromkeys(found)
        for path in tracked:
            found.pop(os.path.normcase(os.path.normpath(path)), None)
        return found
    answer = _git(folder, ask, paths, as_repository=False)
    return None if answer is None else ruled(answer)


def _git(folder: str, args: tuple[str, ...], text: str = "", as_repository: bool = True) -> list[str] | None:
    """git의 답(\\0으로 나뉜 것들). None은 거절한 것, 예외는 실행하다 죽은 것이다. 저장소 잠금을 잡지 않는다(GIT_OPTIONAL_LOCKS=0)."""
    env = {**os.environ, **GIT_OFFLINE, "GIT_OPTIONAL_LOCKS": "0",
           # 찾은 저장소 위로 올라가지 않게: .git이 깨진 폴더에서 바깥 저장소가 대신 답하면 물은 저장소의 답인 줄 안다
           "GIT_CEILING_DIRECTORIES": str(Path(folder).parent)}
    options = [*GIT_SAFE]
    if not as_repository:
        env.update(GIT_DIR=str(NO_REPOSITORY), GIT_WORK_TREE=".")
        # 사용자의 전역 무시 규칙은 저장소에만 쓴다. 대신 저장소의 info/exclude를 읽게 한다(없어도 된다)
        options += ["-c", f"core.excludesFile={Path(folder, '.git', 'info', 'exclude').as_posix()}",
                    "-c", f"core.ignoreCase={str(os.name == 'nt').lower()}"]
    reply = subprocess.run([GIT, *options, "-C", folder, *args], input=text.encode("utf-8"), capture_output=True, timeout=60,
                           env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if reply.returncode == 128:
        log.warning("git %s refused %s", args[0], folder)
        return None
    if reply.returncode not in (0, 1):       # 1: 무시하는 것이 없다
        raise subprocess.CalledProcessError(reply.returncode, f"git {args[0]}")
    return reply.stdout.decode("utf-8", "replace").split("\0")[:-1]


def _leave_out_ignored(result: CrawlResult, code: bool) -> None:
    """Git이 무시하는 파일은 읽지 않는다. 비공개로 두려고 무시한 메모와 열쇠가 많다. 일반 색인은 빌드 결과처럼 스크린샷만 남긴다."""
    by_root: dict[str, list[Found]] = defaultdict(list)
    for f in result.files:
        if f.kind != "screenshot":
            by_root[f.root].append(f)
    git = _GitRules(code, result.look)
    drop: set[str] = set()
    for root, files in by_root.items():
        ignored, unknown = git.ignored(root, files)
        result.skipped.update(dict.fromkeys(ignored, "ignored by git"))
        result.unreadable |= unknown       # 이번에 알 수 없다: 새로 읽지 않고, 이미 읽은 것은 지우지 않는다
        drop |= ignored | unknown
    result.files = [f for f in result.files if f.path not in drop]


NO, UNSURE, YES = range(3)     # 규칙에 걸릴 수 있는가 (_GitRules._caught)


class _GitRules:
    """찾은 파일을 Git이 무시하는가. 전체 걷기, 바뀐 경로만 살피기, 코드 색인이 모두 여기에 묻는다.

    규칙은 하나다: 파일에서 위로 올라가며 만나는 저장소 가운데 하나라도 무시하면 무시하는 파일이다. 고른 폴더가 저장소의 일부여도,
    저장소 안에 저장소가 있어도 같다. 고른 폴더의 위쪽에서는 .git이 있는지와 무시 규칙만 본다.
    사용자가 고른 것이 먼저인 때만 듣지 않는다: 고른 폴더를 통째로 무시하는 저장소와, 사용자 폴더 전체나 드라이브 맨 위가 저장소이고
    평범한 파일까지 무시할 때다(설정 파일만 담으려고 나머지를 모두 무시한다)."""

    def __init__(self, code: bool, look: Callable[[], None] = lambda: None):
        """`look`: git에 묻는 사이사이에 부른다(CrawlResult.look). Stopped를 내면 그만둔다."""
        self.code, self.look = code, look
        self._repos: dict[str, tuple[str, ...]] = {}
        self._files: dict[tuple[str, str], tuple[tuple[str, str | None], ...]] = {}
        self._written: dict[str | None, re.Pattern | None] = {None: None}
        self._folders: dict[tuple[str, str, str], int] = {}

    def repos(self, folder: str) -> tuple[str, ...]:
        """`folder`가 든 저장소들, 가까운 것부터. 하위 모듈과 워크트리는 .git이 파일이다."""
        if folder not in self._repos:
            parent = os.path.dirname(folder)
            above = self.repos(parent) if parent != folder else ()
            self._repos[folder] = (folder, *above) if os.path.exists(os.path.join(folder, ".git")) else above
        return self._repos[folder]

    def ignored(self, root: str, files: list[Found]) -> tuple[set[str], set[str]]:
        """고른 폴더 `root`에서 찾은 파일 가운데 (무시하는 것, git이 제때 답하지 못했거나 규칙을 읽지 못해 알 수 없는 것)."""
        out: set[str] = set()
        unknown: set[str] = set()
        unheard: set[str] = set()                 # 듣지 않는 저장소

        def ask(asked: dict[str, list[str]]) -> None:
            for top, paths in asked.items():
                self.look()
                try:
                    found = self._ask(top, paths, root)
                except (OSError, subprocess.SubprocessError):
                    log.warning("git failed in %s", top, exc_info=True)
                    unknown.update(paths)
                    continue
                if found is None:
                    unheard.add(top)
                else:
                    out.update(found[0])
                    unknown.update(found[1])

        by_repo: dict[str, list[str]] = defaultdict(list)
        for f in files:
            for repo in self.repos(os.path.dirname(f.path)):
                by_repo[repo].append(f.path)
        ask(by_repo)
        # 저장소가 아닌 프로젝트(git init을 하지 않았거나 .git 없이 복사했다)는 그 안의 .gitignore를 듣는다
        by_project: dict[str, list[str]] = defaultdict(list)
        for f in files:
            if f.project and not self.code:
                outermost = next((r for r in reversed(self.repos(os.path.dirname(f.path))) if r not in unheard), None)
                if outermost is None or len(outermost) > len(f.project):
                    by_project[f.project].append(f.path)
        ask(by_project)
        return out, unknown - out

    def _ask(self, top: str, paths: list[str], root: str) -> tuple[set[str], set[str]] | None:
        """(`top`이 무시하는 파일, 무시하는지 알 수 없는 파일). 이 저장소의 규칙을 듣지 않기로 했으면 None."""
        prefix = top.rstrip("\\/") + os.sep
        names = {os.path.normcase(p[len(prefix):]): p for p in paths}
        trial: list[str] = []                     # 이 가운데 무시하는 것이 있으면 듣지 않는다
        everything = False
        if len(top) < len(root):                  # 고른 폴더의 위쪽
            here = root[len(prefix):]
            everything = rules.forbidden_root_reason(Path(top)) is not None
            trial = [here, *(os.path.join(here, name) for name in ORDINARY if everything)]
        elif top not in self.repos(top) and not any(self._rule_files(os.path.dirname(p), top) for p in paths):
            return set(), set()                   # 규칙이 없는 프로젝트
        found = git_ignored(top, [p[len(prefix):] for p in paths], trial)
        if found is None:
            return self._guess(top, paths, root, everything)
        if any(os.path.normcase(name) in found for name in trial):
            return None
        if None in found.values():
            return set(), {names[name] for name in found if name in names}
        inner = {source for source in set(found.values()) if self._inner(top, source)}
        return {names[name] for name, source in found.items() if name in names and source not in inner}, set()

    def _guess(self, top: str, paths: list[str], root: str, everything: bool) -> tuple[set[str], set[str]] | None:
        """git에 물을 수 없을 때 `_ask`의 답. 적힌 규칙의 어느 줄에도 걸리지 않는 것이 분명한 파일만 읽는다. 추적하는지와 ! 예외는 알 수 없어
        걸리는 것으로 친다. git이 있는데 답하지 않은 것이면 걸리는 파일도 이미 읽은 것은 지우지 않는다."""
        if GIT is None and self.code:
            return set(), set()                   # 코드 색인은 전처럼 모두 읽는다
        if everything and any(self._caught(os.path.join(root, name), top, root) == YES for name in ORDINARY):
            return None
        caught: dict[int, set[str]] = {NO: set(), UNSURE: set(), YES: set()}
        for path in paths:
            caught[self._caught(path, top, root)].add(path)
        return (caught[YES], caught[UNSURE]) if GIT is None else (set(), caught[YES] | caught[UNSURE])

    def _caught(self, path: str, top: str, root: str) -> int:
        """`path`(폴더이면 구분자로 끝난다)나 그 위쪽 폴더에 걸릴 수 있는 규칙이 `top`에 있는가. 고른 폴더 `root`와 그 위쪽에 걸리는 것은
        세지 않는다: 사용자가 고른 것이 먼저다. 그 저장소가 고른 폴더를 무시하지 않는 것이라면 셀 것이 없으니 놓치는 파일도 없다."""
        folder = os.path.dirname(path.rstrip(os.sep))
        answer = NO
        for base, file in self._rule_files(folder, top):
            if file not in self._written:
                try:
                    self._written[file] = _written_rules(file)
                except (OSError, ValueError):
                    log.warning("cannot read ignore rules in %s", file, exc_info=True)
                    self._written[file] = None
            written = self._written[file]
            if written is None:
                answer = UNSURE
            elif written.match(path[len(base.rstrip(os.sep)) + 1:].replace(os.sep, "/").encode("utf-8")):
                return YES
        if len(folder) <= max(len(top), len(root)):       # 길이로 견준다: 감시가 준 경로는 고른 폴더와 대소문자가 다를 수 있다
            return answer
        key = folder, top, root
        if key not in self._folders:
            self._folders[key] = self._caught(folder + os.sep, top, root)
        return max(answer, self._folders[key])

    def _inner(self, top: str, source: str) -> bool:
        """안쪽 저장소의 규칙인가. 그 규칙은 안쪽 저장소에 따로 묻는다: 거기서는 추적하는 파일일 수 있다."""
        if os.path.basename(source) != ".gitignore":
            return False
        folder = os.path.normpath(os.path.join(top, os.path.dirname(source)))
        return scope.contains(top, folder) and any(len(repo) > len(top) for repo in self.repos(folder))

    def _rule_files(self, folder: str, top: str) -> tuple[tuple[str, str | None], ...]:
        """`folder`의 파일에 쓰이는 `top`의 무시 규칙들: (규칙의 기준 폴더, 규칙이 적힌 파일). 파일이 None이면 어디 있는지 알 수 없다."""
        key = folder, top
        if key not in self._files:
            above = _private_rules(top) if len(folder) <= len(top) else self._rule_files(os.path.dirname(folder), top)
            own = os.path.join(folder, ".gitignore")
            self._files[key] = (*above, (folder, own)) if os.path.isfile(own) else above
        return self._files[key]


def _private_rules(repo: str) -> tuple[tuple[str, str | None], ...]:
    """저장소의 .git 안에 적힌 무시 규칙. 하위 모듈과 워크트리는 .git이 그 자리를 적은 파일이고, 워크트리의 규칙은 본래 저장소에 있다."""
    place = os.path.join(repo, ".git")
    try:
        if os.path.isfile(place):
            place = _pointed(place, repo)
        if os.path.isfile(common := os.path.join(place, "commondir")):
            place = _pointed(common, place)
    except (OSError, ValueError):
        log.warning("cannot find ignore rules of %s", repo, exc_info=True)
        return ((repo, None),)
    rules_file = os.path.join(place, "info", "exclude")
    return ((repo, rules_file),) if os.path.isfile(rules_file) else ()


def _pointed(file: str, base: str) -> str:
    """.git이나 commondir 파일에 적힌 폴더. 이 PC의 드라이브나 저장소가 있는 공유 폴더에서만 찾고, 아니면 예외."""
    place = os.path.normpath(os.path.join(base, _small(file).decode("utf-8").removeprefix("gitdir:").strip()))
    drive = os.path.splitdrive(place)[0].lower()
    if drive.startswith("\\\\") and drive != os.path.splitdrive(base)[0].lower():
        raise ValueError(f"not on this PC: {file}")
    return place


def _small(file: str) -> bytes:
    with open(file, "rb") as opened:
        data = opened.read(MAX_RULES + 1)
    if len(data) > MAX_RULES:
        raise ValueError(f"too long: {file}")
    return data


# git 없이 읽는 무시 규칙. Git을 그대로 흉내 내지 않고, Git이 무시할 수 있는 것을 빠뜨리지 않게 넉넉히 잡는다

MAX_RULES, MAX_RULE = 1 << 18, 1 << 12       # 바이트. 이보다 긴 파일이나 줄은 사람이 적은 규칙이 아니다: 읽지 못한 것으로 친다
# 규칙의 조각. ?와 대괄호는 Git처럼 글자가 아니라 바이트 하나다. 영문자, 숫자, 그 범위만 든 대괄호는 그대로 쓰고 나머지는 아무 바이트나,
# 끝을 가리기 어려운 대괄호는 그 뒤 전부와 맞는 것으로 친다
_PIECE = re.compile(rb"(?P<listed>\[(?:\w-\w|[\w.])+\])|(?P<one>\?|\[[!^]?[^][\\!^][^][\\]*\])|(?P<rest>\*\*+\Z|\[.*\].*)"
                    rb"|(?P<deep>\*\*+\\?/)|(?P<star>\*+)|\\?(?P<plain>.)", re.DOTALL)


def _written_rules(file: str) -> re.Pattern:
    """규칙 파일의 어느 줄에든 걸릴 수 있는 상대 경로(UTF-8, 폴더는 /로 끝난다). ! 예외는 보지 않는다. 읽을 수 없으면 예외.
    Git은 규칙을 UTF-8로 본다. 다른 인코딩(PowerShell의 UTF-16, 옛 메모장의 CP949)으로 적은 것은 적은 사람의 뜻대로도 본다."""
    data = _small(file).removeprefix(codecs.BOM_UTF8)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        wide = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
        data += b"\n" + data.decode("utf-16" if wide else "cp949").encode("utf-8")
    else:
        if b"\0" in data:
            raise ValueError(f"not text: {file}")
    names, paths = [], []
    for line in data.split(b"\n"):
        if line.startswith((b"#", b"!")):
            continue
        if len(line) > MAX_RULE:
            raise ValueError(f"too long: {file}")
        line = line.removesuffix(b"\r")
        rule = line.rstrip(b" ")
        if rule != line and rule.endswith(b"\\"):
            rule += b" "                          # "\ "로 적은 끝의 공백은 이름의 일부다
        end = rb"/\Z" if rule.endswith(b"/") else rb"/?\Z"
        rule = rule.removesuffix(b"/")
        if rule:
            (paths if b"/" in rule else names).append(_shape(rule.removeprefix(b"/"), end))
    if names:                                     # /가 없는 규칙은 깊이와 관계없이 이름에 걸린다
        paths.append(rb"(?:.*/(?!\Z))?+(?:" + b"|".join(names) + b")")
    return re.compile(b"|".join(paths) or b"(?!)", re.DOTALL | re.IGNORECASE)


def _shape(rule: bytes, end: bytes) -> bytes:
    """규칙 한 줄의 정규식. 마지막 것이 아닌 *와 **/는 처음 맞은 자리에서 정하고 되돌아가지 않는다((?>)). 나머지는 뒤의 *가 받으므로 답이
    같고, *가 많은 줄에 오래 걸리지 않는다."""
    parts = [[b""]]                               # **/로 나누고 *로 다시 나눈 것
    for piece in _PIECE.finditer(rule):
        if piece["deep"]:
            parts.append([b""])
        elif piece["star"]:
            parts[-1].append(b"")
        elif piece["rest"]:
            parts[-1][-1] += b".*"
        elif piece["plain"]:
            parts[-1][-1] += re.escape(piece["plain"])
        elif piece["listed"] and all(a <= b for a, b in re.findall(rb"(\w)-(\w)", piece["listed"])):
            parts[-1][-1] += piece["listed"]
        else:
            parts[-1][-1] += b"[^/]"
    parts[-1][-1] += end
    shapes = []
    for first, *more in parts:
        last = b"[^/]*" + more.pop() if more else b""
        shapes.append((b"(?:.*?/)??" if shapes else b"") + first + b"".join(b"(?>[^/]*?%b)" % chunk for chunk in more) + last)
    return b"".join(b"(?>%b)" % shape for shape in shapes[:-1]) + shapes[-1]
