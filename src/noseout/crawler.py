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
from typing import Callable, Iterator, NamedTuple

from . import pathkey, programs, rules, scope, spelling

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
    roots: set[str] = field(default_factory=set)             # 사용자가 고른 폴더들 (pathkey.key)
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
    path = Path(pathkey.plain(os.path.abspath(path)))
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
        path = Path(spelling.real(pathkey.plain(os.path.abspath(raw))))
        problem = file_problem(path)
        if problem == "missing":
            if not os.path.exists(path.anchor):          # 드라이브가 끊겼다: 파일이 없어진 것이 아니다
                result.unreadable.add(str(path))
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
        root = Path(pathkey.plain(root))
        problem = root_problem(root)
        if problem:
            raise ValueError(problem)
        _walk(root.resolve(), root.resolve(), Place(), result=result, exclusions=exclusions, code=code)
    if not code:
        _drop_datasets(result, {pathkey.plain(Path(r).resolve()) for r in roots})
    _leave_out_ignored(result, code)
    return result


def _keys(folders: list[str | Path]) -> set[str]:
    return {pathkey.key(Path(folder).resolve()) for folder in folders}


def _listed(folder: Path, result: CrawlResult):
    """폴더의 항목들. 항목이 아주 많거나 드라이브가 느려 여기서 오래 걸릴 수 있다."""
    with os.scandir(folder) as entries:
        for at, entry in enumerate(entries):
            if at % (LOOK_EVERY * 16) == 0:
                result.look()
            yield entry


def _walk(folder: Path, root: Path, above: Place, result: CrawlResult, exclusions: list[str | Path],
          recursive: bool = True, code: bool = False) -> None:
    """폴더와 그 아래를 이름 차례로, 깊은 곳부터 걷는다. 들어간 폴더를 쌓아 두고 걸으므로 아무리 깊어도 재귀 한도에 걸리지 않는다."""
    open_folders = [_enter(folder, root, above, result, exclusions, recursive, code)]
    while open_folders:
        inner = next(open_folders[-1], None)
        if inner is None:
            open_folders.pop()
        else:
            open_folders.append(_enter(*inner, result, exclusions, True, code))


def _enter(folder: Path, root: Path, above: Place, result: CrawlResult, exclusions: list[str | Path], recursive: bool,
           code: bool) -> Iterator[tuple[Path, Path, Place]]:
    """폴더 하나의 항목을 본다. 안쪽 폴더를 만나면 그 자리에서 (폴더, 고른 폴더, 상위 폴더의 자리)를 내고, 다 걸은 뒤 이어 간다."""
    if scope.excluded(folder, exclusions):
        result.skipped[str(folder)] = "excluded by user"
        return
    if pathkey.key(folder) in result.roots:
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
        path = Path(entry.path)
        if _visit(path, st, root, place, result, code) and recursive:
            yield path, root, place


def _visit(path: Path, st: os.stat_result, root: Path, place: Place, result: CrawlResult, code: bool = False) -> bool:
    """폴더 항목 하나의 판정. 전체 걷기와 감시(바뀐 경로만 살피기)가 같은 규칙을 쓰도록 나눴다. 들어가서 걸을 폴더이면 True."""
    if rules.is_link(st):
        result.skipped[str(path)] = "link"
        return False
    if rules.is_hidden(path.name, st):
        return False  # 원본처럼 숨김은 보고하지 않고 지나간다
    if stat.S_ISDIR(st.st_mode):
        # 고른 폴더 안에 시스템·앱 데이터 폴더가 있어도 들어가지 않는다
        reason = rules.folder_skip_reason(path) or rules.forbidden_root_reason(path) \
            or (rules.code_skip_reason(path) if code else None)
        if reason:
            result.skipped[str(path)] = reason
        return not reason
    verdict, detail = rules.classify_code(path.name) if code else rules.classify(path.name)
    if verdict == "skip":
        result.skipped[str(path)] = detail
        return False
    if verdict != "index":
        return False
    if code and rules.extension(path.name) in ("ts", "mts") and not rules.is_placeholder(st) and rules.is_mpeg_ts(path):
        return False  # 영상(MPEG-TS)이지 TypeScript가 아니다
    if not code and place.kind and detail != "screenshot" and (place.kind == BUILT or rules.is_project_file(path.name)):
        result.skipped[str(path)] = "built or vendored file" if place.kind == BUILT else "project file"
        return False
    if rules.is_placeholder(st):
        result.skipped[str(path)] = "cloud-only file"
        return False
    # Windows에서 DirEntry.stat()은 st_ino·st_dev를 0으로 준다: 색인할 파일만 os.stat으로 실제 file ID를 읽는다
    try:
        full = os.stat(path, follow_symlinks=False)
    except OSError:
        result.unreadable.add(str(path))
        return False
    limit = rules.MAX_NOTEBOOK_BYTES if rules.extension(path.name) == "ipynb" else rules.MAX_CODE_BYTES
    if code and full.st_size > limit:
        result.skipped[str(path)] = "too big to be written by hand"
        return False
    result.files.append(Found(str(path), detail, full.st_size, full.st_mtime, full.st_ino, full.st_dev,
                              str(root), place.project))
    return False


def crawl_targets(roots: list[str | Path], targets: list[str | Path],
                  exclusions: list[str | Path] | None = None, code: bool = False,
                  watching: Callable[[CrawlResult], None] | None = None) -> tuple[CrawlResult, set[str]]:
    """감시가 알려 준 경로만 살핀다(6단계). 결과와 함께 '살핀 범위'(경로들)를 준다: 그 경로(폴더면 그 아래)의
    기존 색인만 찾은 결과와 맞춘다. 전체 걷기와 같은 판정을 쓰려고 고른 폴더에서 대상까지의 상위 폴더도 다시 확인한다.
    - 없어진 경로(FileNotFoundError)만 살핀 범위에 넣는다: 지워진 것으로 맞춘다.
    - 접근이 안 되는 경로·고른 폴더 자체의 문제는 unreadable로 두어 기존 색인을 지우지 않는다.
    - 상위 폴더가 링크·정션·숨김·건너뛸 폴더가 되었으면 전체 걷기처럼 그 아래 파일을 색인 대상에서 뺀다.
    `watching`: crawl과 같다."""
    exclusions = exclusions or []
    result = CrawlResult(roots=_keys(roots), watching=watching)
    covered: set[str] = set()
    whole: list[Path] = []   # 하위까지 다 걸은 폴더 (데이터셋 판정에 폴더 전체가 들어 있다)
    resolved_roots = [Path(pathkey.plain(r)).resolve() for r in roots]
    targets = [Path(t) for t in dict.fromkeys(spelling.real(pathkey.plain(os.path.abspath(t))) for t in targets)]
    # 같은 묶음에 상위 폴더가 있으면 그 폴더를 걸을 때 함께 본다 (예: 복사해 넣은 폴더와 그 안의 파일 이벤트)
    # 표기가 다르면 대소문자를 구별하는 폴더의 다른 폴더일 수 있으므로 따로 본다
    targets = [t for t in targets if not any(o != t and str(t).startswith(str(o)) and scope.contains(o, t) for o in targets)]
    for target in targets:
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
            covered.add(str(target))
            _walk(target, root, Place(), result, exclusions, code=code)
            whole.append(target)
            continue
        covered.add(str(target))
        if gone or blocked:
            continue
        try:
            st = os.lstat(target)
        except FileNotFoundError:
            continue
        except OSError:
            covered.discard(str(target))
            result.unreadable.add(str(target))
            continue
        if stat.S_ISDIR(st.st_mode) and not rules.is_link(st):
            whole.append(target)
        if _visit(target, st, root, place, result, code):
            _walk(target, root, place, result, exclusions, code=code)
    for root in {owner for owner in resolved_roots if any(scope.contains(owner, path) for path in covered)}:
        if root_problem(root):          # 살피는 사이 드라이브가 끊겼다: 없어 보인 것은 지워진 것이 아니다
            lost = {path for path in covered if scope.contains(root, path)}
            covered -= lost
            result.unreadable |= lost
    if not code:
        _drop_datasets(result, {str(r) for r in resolved_roots}, whole, exclusions)
    _leave_out_ignored(result, code)
    return result, covered


def looks_like_dataset(paths: list[str]) -> bool:
    """한 폴더에 바로 든 그림들이 기계가 만든 이름의 묶음인가."""
    return len(paths) >= DATASET_MINIMUM and sum(rules.looks_machine_named(Path(path).stem) for path in paths) / len(paths) >= 0.7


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
        if looks_like_dataset([f.path for f in everything]):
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


class Ignored(NamedTuple):
    """한 파일을 두고 얻은 git의 답 (git_ignored)."""
    source: str | None      # 규칙이 적힌 파일. 규칙을 읽지 못해 무시하는지조차 알 수 없으면 None
    sure: bool              # git이 그 저장소를 열어 아무 문제 없이 답했다. 아니면 이미 읽은 것을 지우지 않는다


def git_ignored(folder: str, relative: list[str], trial: list[str] = ()) -> dict[str, Ignored] | None:
    """`folder` 기준 상대 경로(pathkey.key) 가운데 그 저장소가 무시하는 것과 무시하는지 알 수 없는 것. 저장소에 넣은(추적하는) 파일은 규칙에
    걸려도 무시하지 않는 것이다. 저장소가 아니거나 git이 저장소로 열어 주지 않으면(깨졌거나 소유자가 다른 폴더) 적힌 규칙만으로 답한다.
    `trial`: 함께 물을 이름들. 하나라도 규칙에 걸리면 부른 쪽이 나머지를 쓰지 않으므로 추적하는 파일을 묻지 않고 바로 답한다.
    git이 없거나 답하지 않으면 None, 실행하지 못했거나 시간이 지났으면 예외. 읽기만 한다."""
    if GIT is None:
        return None
    if not relative and not trial:
        return {}
    # --no-index: 안쪽 저장소의 파일도 묻는다(하위 모듈의 파일이 하나라도 있으면 git이 묶음 전체에 답하지 않는다). 추적하는 파일은
    # 따로 뺀다: check-ignore에 맡기면 물은 파일 수 × 추적하는 파일 수만큼 걸린다
    ask = ("check-ignore", "-z", "--verbose", "--no-index", "--stdin")
    paths = "\0".join(r.replace(os.sep, "/") for r in (*relative, *trial)) + "\0"

    def ruled(reply: _Reply, sure: bool) -> dict[str, Ignored]:
        found = {pathkey.key(os.path.normpath(path)): Ignored(source, sure and not reply.warned)
                 for source, _, pattern, path in zip(*[iter(reply.answers)] * 4)
                 if not pattern.startswith("!")}       # !로 시작하는 규칙: 무시하지 않는다
        if reply.unread:
            found.update((name, Ignored(None, False)) for name in map(pathkey.key, (*relative, *trial)) if name.startswith(reply.unread))
        return found

    is_repository = os.path.exists(os.path.join(folder, ".git"))
    reply = _git(folder, ask, paths) if is_repository else None
    if reply is not None:
        found = ruled(reply, sure=True)
        if not found or any(found.get(pathkey.key(name), Ignored(None, False)).source for name in trial):
            return found
        tracked = _git(folder, ("ls-files", "-z", "--cached", "--ignored", "--exclude-standard"))
        if tracked is None or tracked.warned:      # 추적하는 파일을 다 알 수 없다
            found = {name: ignored._replace(sure=False) for name, ignored in found.items()}
        for path in tracked.answers if tracked else ():
            found.pop(pathkey.key(os.path.normpath(path)), None)
        return found
    rules_file = os.path.join(folder, ".git", "info", "exclude")
    if not is_repository:
        reply = _git(folder, ask, paths, rules_file, ignore_case=os.name == "nt")
        return None if reply is None else ruled(reply, sure=True)
    # 저장소인데 열어 주지 않아 다른 방법으로 얻은 답은 확실하지 않다. 대소문자를 가리는 저장소인지도 모르므로 두 가지로 묻고, 하나라도
    # 걸리면 걸리는 것이다
    private = _private_rules(folder)
    if any(file is None for _, file in private):
        return {pathkey.key(name): Ignored(None, False) for name in (*relative, *trial)}
    answers = []
    for ignore_case in (True, False):
        reply = _git(folder, ask, paths, next((file for _, file in private), rules_file), ignore_case)
        if reply is None:
            return None
        answers.append(ruled(reply, sure=False))
    one, other = answers
    found = {name: one.get(name) or other[name] for name in one.keys() | other.keys()}
    unsure = {name for name in one.keys() & other.keys() if one[name].source != other[name].source}       # 어느 규칙인지 알 수 없다
    # 부른 쪽이 나머지를 쓰지 않는 것은 어느 쪽이든 그럴 때뿐이다
    tried = {pathkey.key(name) for name in trial} & found.keys()
    if all(any(name in answer and answer[name].source for name in tried) for answer in answers):
        unsure -= tried
    else:
        unsure |= tried
    found.update(dict.fromkeys(unsure, Ignored(None, False)))
    return found


class _Reply(NamedTuple):
    answers: list[str]           # \0으로 나뉜 것들
    unread: tuple[str, ...]      # git이 읽지 못한 규칙이 쓰이는 폴더들(pathkey.key, 구분자로 끝난다). ""이면 저장소 전체
    warned: bool                 # 경고가 있었다


# 규칙 파일을 읽지 못했다는 git의 경고. 경로는 물은 폴더 기준이다
_UNREAD = re.compile(r"^warning: (?:unable to access '(.*)': |ignoring excessively large pattern file: (.*)$)", re.MULTILINE)


def _git(folder: str, args: tuple[str, ...], text: str = "", rules_file: str | None = None, ignore_case: bool = True) -> _Reply | None:
    """git의 답. None은 거절한 것, 예외는 실행하다 죽은 것이다. 저장소 잠금을 잡지 않는다(GIT_OPTIONAL_LOCKS=0).
    `rules_file`을 주면 `folder`를 저장소로 열지 않고, 그 안의 .gitignore와 이 파일에 적힌 규칙만으로 답하게 한다.
    `ignore_case`는 그때만 쓴다."""
    env = {**os.environ, **GIT_OFFLINE, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",      # 경고를 영어로 받는다
           # 찾은 저장소 위로 올라가지 않게: .git이 깨진 폴더에서 바깥 저장소가 대신 답하면 물은 저장소의 답인 줄 안다
           "GIT_CEILING_DIRECTORIES": str(Path(folder).parent)}
    options = [*GIT_SAFE]
    if rules_file is not None:
        env.update(GIT_DIR=str(NO_REPOSITORY), GIT_WORK_TREE=".")
        # 사용자의 전역 무시 규칙은 저장소에만 쓴다. 그 자리에 `rules_file`을 읽게 한다(없어도 된다)
        options += ["-c", f"core.excludesFile={Path(rules_file).as_posix()}",
                    "-c", f"core.ignoreCase={str(ignore_case).lower()}"]
    reply = subprocess.run([GIT, *options, "-C", folder, *args], input=text.encode("utf-8"), capture_output=True, timeout=60,
                           env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if reply.returncode == 128:
        log.warning("git %s refused a folder", args[0])
        return None
    if reply.returncode not in (0, 1):       # 1: 무시하는 것이 없다
        raise subprocess.CalledProcessError(reply.returncode, f"git {args[0]}")
    unread = [found[1] or found[2] for found in _UNREAD.finditer(reply.stderr.decode("utf-8", "replace"))]
    if unread:
        log.warning("git %s could not read some ignore rules", args[0])
    return _Reply(reply.stdout.decode("utf-8", "replace").split("\0")[:-1],
                  tuple(pathkey.key(file[:-len(".gitignore")]) if re.fullmatch(r"(?:[^/:][^:]*/)?\.gitignore", file) else ""
                        for file in unread), bool(reply.stderr.strip()))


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
        result.unreadable |= unknown       # 새로 읽지 않고, 이미 읽은 것은 지우지 않는다
        drop |= ignored | unknown
    result.files = [f for f in result.files if f.path not in drop]


# 적힌 규칙에 걸리는가 (_GitRules._caught): 아니다, 걸릴 수도 있다, 걸린다, 규칙을 읽지 못해 알 수 없다. 뒤의 것이 앞의 것보다 먼저다
NO, MAYBE, YES, UNREAD = range(4)


class _Answer(NamedTuple):
    """저장소(나 프로젝트) 하나의 답 (_GitRules._ask)."""
    out: set[str]            # 확실히 무시하는 파일
    unknown: set[str]        # 확실하지 않은 파일
    heard: bool = True       # 이 저장소의 규칙을 듣는가
    sure: bool = True        # 듣지 않는다는 판단이 확실한가


def _outer_first(folder: str, known: Callable[[str], bool], least: int = 0) -> list[str]:
    """`folder`의 상위 폴더 가운데 `least`보다 길고 아직 모르는(`known`) 것, 바깥부터. 상위 폴더의 답에서 제 답을 구하는 함수들이 이 차례로
    먼저 답해 두면, 아주 깊은 폴더에서도 재귀 한도에 걸리지 않는다."""
    above = []
    while least < len(parent := os.path.dirname(folder)) < len(folder) and not known(parent):
        above.append(folder := parent)
    return above[::-1]


class _GitRules:
    """찾은 파일을 Git이 무시하는가. 전체 걷기, 바뀐 경로만 살피기, 코드 색인이 모두 여기에 묻는다.

    규칙은 하나다: 파일에서 위로 올라가며 만나는 저장소 가운데 하나라도 무시하면 무시하는 파일이다. 고른 폴더가 저장소의 일부여도,
    저장소 안에 저장소가 있어도 같다. 고른 폴더의 위쪽에서는 .git이 있는지와 무시 규칙만 본다.
    사용자가 고른 것이 먼저인 때만 듣지 않는다: 고른 폴더를 통째로 무시하는 저장소와, 사용자 폴더 전체나 드라이브 맨 위가 저장소이고
    평범한 파일까지 무시할 때다(설정 파일만 담으려고 나머지를 모두 무시한다).
    이미 읽은 문서는 무시한다는 답이 확실할 때만 색인에서 뺀다. 확실하지 않으면 새로 읽지도, 지우지도 않는다."""

    def __init__(self, code: bool, look: Callable[[], None] = lambda: None):
        """`look`: git에 묻는 사이사이에 부른다(CrawlResult.look). Stopped를 내면 그만둔다."""
        self.code, self.look = code, look
        self._repos: dict[str, tuple[str, ...]] = {}
        self._files: dict[tuple[str, str], tuple[tuple[str, str | None], ...]] = {}
        self._written: dict[str | None, _Rules | None] = {None: None}
        self._folders: dict[tuple[str, str, str], int] = {}

    def repos(self, folder: str) -> tuple[str, ...]:
        """`folder`가 든 저장소들, 가까운 것부터. 하위 모듈과 워크트리는 .git이 파일이다."""
        if folder not in self._repos:
            for outer in _outer_first(folder, self._repos.__contains__):
                self.repos(outer)
            parent = os.path.dirname(folder)
            above = self.repos(parent) if parent != folder else ()
            self._repos[folder] = (folder, *above) if os.path.exists(os.path.join(folder, ".git")) else above
        return self._repos[folder]

    def ignored(self, root: str, files: list[Found]) -> tuple[set[str], set[str]]:
        """고른 폴더 `root`에서 찾은 파일 가운데 (무시하는 것이 확실한 것, 확실하지 않은 것). 저장소 하나가 확실히 무시하면 다른 저장소의
        답과 관계없이 무시하는 파일이다."""
        out: set[str] = set()
        unknown: set[str] = set()
        unheard: set[str] = set()                 # 듣지 않는 저장소
        doubtful: set[str] = set()                # 그 가운데 확실하지 않은 것
        doubted: set[str] = set()                 # 확실하지 않은 저장소에 든 파일: 그 저장소를 듣지 않아서 물은 답으로는 빼지 않는다

        def ask(asked: dict[str, list[str]]) -> None:
            for top, paths in asked.items():
                self.look()
                try:
                    found = self._ask(top, paths, root)
                except (OSError, subprocess.SubprocessError):
                    log.warning("git failed", exc_info=True)
                    unknown.update(paths)
                    continue
                if not found.heard:
                    unheard.add(top)
                    if not found.sure:
                        doubtful.add(top)
                out.update(found.out - doubted)
                unknown.update(found.unknown, found.out & doubted)

        by_repo: dict[str, list[str]] = defaultdict(list)
        for f in files:
            for repo in self.repos(os.path.dirname(f.path)):
                by_repo[repo].append(f.path)
        ask(by_repo)
        # 저장소가 아닌 프로젝트(git init을 하지 않았거나 .git 없이 복사했다)는 그 안의 .gitignore를 듣는다
        doubted.update(f.path for f in files if not doubtful.isdisjoint(self.repos(os.path.dirname(f.path))))
        by_project: dict[str, list[str]] = defaultdict(list)
        for f in files:
            if f.project and not self.code:
                outermost = next((r for r in reversed(self.repos(os.path.dirname(f.path))) if r not in unheard), None)
                if outermost is None or len(outermost) > len(f.project):
                    by_project[f.project].append(f.path)
        ask(by_project)
        return out, unknown - out

    def _ask(self, top: str, paths: list[str], root: str) -> _Answer:
        """`top`이 `paths` 가운데 무시하는 것."""
        prefix = top.rstrip("\\/") + os.sep
        names = {pathkey.key(p[len(prefix):]): p for p in paths}
        trial: list[str] = []                     # 이 가운데 무시하는 것이 있으면 듣지 않는다
        everything = False
        if len(top) < len(root):                  # 고른 폴더의 위쪽
            here = root[len(prefix):]
            everything = rules.forbidden_root_reason(Path(top)) is not None
            trial = [here, *(os.path.join(here, name) for name in ORDINARY if everything)]
        elif top not in self.repos(top) and not any(self._rule_files(os.path.dirname(p), top) for p in paths):
            return _Answer(set(), set())          # 규칙이 없는 프로젝트
        found = git_ignored(top, [p[len(prefix):] for p in paths], trial)
        if found is None:
            return self._guess(top, paths, root, everything)
        hits = [found[name] for name in map(pathkey.key, trial) if name in found and found[name].source]
        if hits:
            return _Answer(set(), set(), heard=False, sure=all(hit.sure for hit in hits))
        inner = {source for source in {ignored.source for ignored in found.values()} if source and self._inner(top, source)}
        answer = _Answer(set(), set())
        for name, ignored in found.items():
            if name in names and ignored.source not in inner:
                (answer.out if ignored.sure else answer.unknown).add(names[name])
        return answer

    def _guess(self, top: str, paths: list[str], root: str, everything: bool) -> _Answer:
        """git에 물을 수 없을 때 `_ask`의 답. 적힌 규칙의 어느 줄에도 걸리지 않는 것이 분명한 파일만 읽는다. 추적하는지는 알 수 없어 걸리는
        것으로 친다. git이 있는데 답하지 않은 것이거나, git이 있다면 이 저장소를 듣지 않을 수도 있으면 걸리는 파일도 확실하지 않다."""
        if GIT is None and self.code:
            return _Answer(set(), set())          # 코드 색인은 전처럼 모두 읽는다
        trial = {self._caught(os.path.join(root, name), top, root) for name in ORDINARY if everything}
        if YES in trial:
            return _Answer(set(), set(), heard=False, sure=GIT is None)
        if len(top) < len(root):
            trial.add(self._caught(root + os.sep, top, top))
        caught: dict[int, set[str]] = {NO: set(), MAYBE: set(), YES: set(), UNREAD: set()}
        for path in paths:
            caught[self._caught(path, top, root)].add(path)
        del caught[NO]
        sure = caught.pop(YES) if GIT is None and trial <= {NO} else set()
        return _Answer(sure, set().union(*caught.values()))

    def _caught(self, path: str, top: str, root: str) -> int:
        """`path`(폴더이면 구분자로 끝난다)나 그 위쪽 폴더가 `top`에 적힌 규칙에 걸리는가. 고른 폴더 `root`와 그 위쪽에 걸리는 것은
        세지 않는다: 사용자가 고른 것이 먼저다. 그 저장소가 고른 폴더를 무시하지 않는 것이라면 셀 것이 없으니 놓치는 파일도 없다."""
        folder = os.path.dirname(path.rstrip(os.sep))
        certain = possible = excepted = False
        for base, file in self._rule_files(folder, top):
            if file not in self._written:
                try:
                    self._written[file] = _written_rules(file)
                except (OSError, ValueError):
                    log.warning("cannot read ignore rules", exc_info=True)
                    self._written[file] = None
            written = self._written[file]
            if written is None:
                return UNREAD
            name = path[len(base.rstrip(os.sep)) + 1:].replace(os.sep, "/").encode("utf-8")
            possible = possible or bool(written.possible.match(name))
            certain = certain or bool(written.certain.match(name))
            excepted = excepted or bool(written.excepted.match(name))
        answer = NO if not possible else YES if certain and not excepted else MAYBE
        if len(folder) <= max(len(top), len(root)):       # 길이로 견준다: 감시가 준 경로는 고른 폴더와 대소문자가 다를 수 있다
            return answer
        key = folder, top, root
        if key not in self._folders:
            for outer in _outer_first(folder, lambda one: (one, top, root) in self._folders, max(len(top), len(root))):
                self._folders[outer, top, root] = self._caught(outer + os.sep, top, root)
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
            for outer in _outer_first(folder, lambda one: (one, top) in self._files, len(top) - 1):
                self._rule_files(outer, top)
            above = _private_rules(top) if len(folder) <= len(top) else self._rule_files(os.path.dirname(folder), top)
            own = os.path.join(folder, ".gitignore")
            self._files[key] = (*above, (folder, own)) if os.path.isfile(own) else above
        return self._files[key]


def _private_rules(repo: str) -> tuple[tuple[str, str | None], ...]:
    """저장소의 .git 안에 적힌 무시 규칙. 하위 모듈과 워크트리는 .git이 그 자리를 적은 파일이고, 워크트리의 규칙은 본래 저장소에 있다.
    설정이 다른 규칙이나 다른 설정 파일을 가리키면 규칙을 다 알 수 없는 것이다. 그 파일을 찾아가지는 않는다."""
    place = os.path.join(repo, ".git")
    try:
        if os.path.isfile(place):
            place = _pointed(place, repo)
        settings = [os.path.join(place, "config.worktree")]
        if os.path.isfile(common := os.path.join(place, "commondir")):
            place = _pointed(common, place)
        settings.append(os.path.join(place, "config"))
        if any(re.search(rb"excludesfile|\[\s*include", _small(file), re.IGNORECASE) for file in settings if os.path.isfile(file)):
            return ((repo, None),)
    except (OSError, ValueError):
        log.warning("cannot find the ignore rules of a repository", exc_info=True)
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


class SureCount:
    """걷는 동안 지금까지의 수. 읽을 것이 확실한 것만 센다: 다 걸은 뒤에 빠질 수도 있는 것(Git이 무시하는 파일, 기계가 만든 그림 묶음)은 넣지 않아
    수가 줄지 않고, 마지막 수보다 크지도 않다."""

    def __init__(self, root: str, waiting: set[str]):
        """`root`: 고른 폴더(resolve한 것). `waiting`: 도구가 없어 지금은 읽지 않는 종류."""
        self.root, self.waiting = root, waiting
        self._git = _GitRules(code=False)
        self._seen = self._many = 0
        self._files: list[Found] | None = None
        self._pictures: dict[tuple[str, str], list[str]] = defaultdict(list)       # 아직 다 보지 않은 폴더의 그림

    def count(self, files: list[Found]) -> int:
        """`files`: 걷는 동안의 CrawlResult.files. 다 걷고 빼기 시작하면 목록이 새것으로 바뀐다: 그 뒤로는 그대로 둔다."""
        self._files = files if self._files is None else self._files
        if files is not self._files:
            return self._many
        folder = ""
        for file in files[self._seen:]:
            folder = os.path.dirname(file.path)
            if file.project or file.kind in self.waiting or self._git.repos(folder):
                continue
            if file.kind in ("image", "screenshot") and folder != self.root:
                self._pictures[folder, file.kind].append(file.path)
            else:
                self._many += 1
        self._seen = len(files)
        # 깊은 곳부터 차례로 걷는다: 마지막 파일이 그 폴더 밖에 있으면 그 폴더는 다 본 것이다
        for key in [key for key in self._pictures if folder and not scope.contains(key[0], folder)]:
            pictures = self._pictures.pop(key)
            self._many += 0 if looks_like_dataset(pictures) else len(pictures)
        return self._many


# git 없이 읽는 무시 규칙. Git을 그대로 흉내 내지 않고, Git이 무시할 수 있는 것을 빠뜨리지 않게 넉넉히 잡는다. 그 가운데 뜻이 분명한 줄에
# 걸린 것만 확실히 무시하는 것이다

MAX_RULES, MAX_RULE = 1 << 18, 1 << 12       # 바이트. 이보다 긴 파일이나 줄은 사람이 적은 규칙이 아니다: 읽지 못한 것으로 친다
# 규칙의 조각. ?와 대괄호는 Git처럼 글자가 아니라 바이트 하나다. 영문자, 숫자, 그 범위만 든 대괄호는 그대로 쓰고 나머지는 아무 바이트나,
# 끝을 가리기 어려운 대괄호는 그 뒤 전부와 맞는 것으로 친다
_PIECE = re.compile(rb"(?P<listed>\[(?:\w-\w|[\w.])+\])|(?P<one>\?|\[[!^]?[^][\\!^][^][\\]*\])|(?P<rest>\*\*+\Z|\[.*\].*)"
                    rb"|(?P<deep>\*\*+\\?/)|(?P<star>\*+)|\\?(?P<plain>.)", re.DOTALL)

# 뜻이 분명한 줄: 글자 그대로의 이름, *, ?, 구분자 사이에 혼자 있는 **, 영문자·숫자·범위만 든 대괄호로만 적었다
_CLEAR = re.compile(rb"(?:(?<![^/])\*\*(?![^/])|(?<!\*)\*(?!\*)|[^][*\\]|\[(?:\w-\w|[\w.])+\])+", re.DOTALL)


class _Rules(NamedTuple):
    """규칙 파일의 줄에 걸리는 상대 경로(UTF-8, 폴더는 /로 끝난다)."""
    possible: re.Pattern      # 걸릴 수 있다
    certain: re.Pattern       # 뜻이 분명한 줄에 걸린다. 대소문자를 가리는 저장소도 있어 적힌 그대로일 때만
    excepted: re.Pattern      # ! 예외에 걸릴 수 있다


def _written_rules(file: str) -> _Rules:
    """`file`에 적힌 규칙. 읽을 수 없으면 예외.
    Git은 규칙을 UTF-8로 본다. 다른 인코딩(PowerShell의 UTF-16, 옛 메모장의 CP949)으로 적은 것은 적은 사람의 뜻대로도 본다."""
    data, other = _small(file).removeprefix(codecs.BOM_UTF8), b""
    wide = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        other = data.decode("utf-16" if wide else "cp949").encode("utf-8")
    else:
        if b"\0" in data:
            raise ValueError(f"not text: {file}")
    possible, certain, excepted = [], [], []
    for line in (*data.split(b"\n"), *other.split(b"\n")):
        if line.startswith(b"#"):
            continue
        if len(line) > MAX_RULE:
            raise ValueError(f"too long: {file}")
        rule = _trimmed(line.removesuffix(b"\r"))
        if rule.startswith(b"!"):
            excepted.append(rule[1:])
            continue
        possible.append(rule)
        if _is_clear(rule) and (not other or line.isascii() and not wide):
            certain.append(rule)
    return _Rules(_any_of(possible, re.IGNORECASE), _any_of(certain), _any_of(excepted, re.IGNORECASE))


def _trimmed(line: bytes) -> bytes:
    """끝의 공백을 뺀 줄. "\\ "로 적은 것은 이름의 일부다."""
    rule = line.rstrip(b" ")
    return rule + b" " if rule != line and rule.endswith(b"\\") else rule


def _is_clear(rule: bytes) -> bool:
    """Git이 이 줄을 `_shape`와 똑같이 보는가."""
    if not _CLEAR.fullmatch(rule):
        return False
    for listed in re.findall(rb"\[[^]]*\]", rule):
        letters = re.sub(rb"\w-\w", b"", listed)
        # 대소문자를 가리지 않는 Git도 대괄호 안의 대문자 하나는 대문자로만 본다: [Tt]처럼 둘 다 적힌 것만 분명하다
        if not _in_order(listed) or any(letter not in letters for letter in re.sub(rb"[^A-Z]", b"", letters).lower()):
            return False
    return True


def _in_order(listed: bytes) -> bool:
    return all(a <= b for a, b in re.findall(rb"(\w)-(\w)", listed))


def _any_of(rules: list[bytes], flags: int = 0) -> re.Pattern:
    """`rules`의 어느 줄에든 걸리는 상대 경로."""
    names, paths = [], []
    for rule in rules:
        end = rb"/\Z" if rule.endswith(b"/") else rb"/?\Z"
        rule = rule.removesuffix(b"/")
        if rule:
            (paths if b"/" in rule else names).append(_shape(rule.removeprefix(b"/"), end))
    if names:                                     # /가 없는 규칙은 깊이와 관계없이 이름에 걸린다
        paths.append(rb"(?:.*/(?!\Z))?+(?:" + b"|".join(names) + b")")
    return re.compile(b"|".join(paths) or b"(?!)", re.DOTALL | flags)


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
        elif piece["plain"]:                     # a/*가 a 자신에 걸리지 않게: 구분자 뒤에는 이름이 있다
            parts[-1][-1] += rb"/(?!\Z)" if piece["plain"] == b"/" else re.escape(piece["plain"])
        elif piece["listed"] and _in_order(piece["listed"]):
            parts[-1][-1] += piece["listed"]
        else:
            parts[-1][-1] += b"[^/]"
    parts[-1][-1] += end
    shapes = []
    for first, *more in parts:
        last = b"[^/]*" + more.pop() if more else b""
        shapes.append((rb"(?:.*?/(?!\Z))??" if shapes else b"") + first + b"".join(b"(?>[^/]*?%b)" % chunk for chunk in more) + last)
    return b"".join(b"(?>%b)" % shape for shape in shapes[:-1]) + shapes[-1]
