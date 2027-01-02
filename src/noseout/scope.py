"""선택·제외 폴더의 경계 판정. 파일을 열거나 링크를 따라가지 않고 UI·검색·색인에서 같은 규칙을 쓴다."""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import pathkey, rules


def key(path: str | Path) -> str:
    """고른 폴더, 제외한 폴더, 하나씩 고른 파일을 견줄 때 쓰는 꼴. 끝에 구분자를 붙였는지와 대소문자는 가리지 않는다. 폴더의 판정은 모두 이
    함수를 거친다: 무엇을 같은 이름으로 볼지 바꾸려면 여기만 고친다."""
    return pathkey.key(os.path.abspath(path)).rstrip("\\/")


def contains(folder: str | Path, path: str | Path) -> bool:
    folder, path = key(folder), key(path)
    return path == folder or path.startswith(folder + os.sep)


def same(one: str | Path, other: str | Path) -> bool:
    """같은 자리인가."""
    return key(one) == key(other)


def reaches(folder: str | Path, path: str | Path) -> bool:
    """folder를 걸으면 그 안의 path까지 가는가. 건너뛰는 이름의 폴더(node_modules 등)가 사이에 있으면 path를 따로 골라야만 읽는다."""
    if not contains(folder, path):
        return False
    at, top = Path(os.path.abspath(path)), key(folder)
    while key(at) != top:
        if rules.folder_skip_reason(at):
            return False
        at = at.parent
    return True


def excluded(path: str | Path, folders: list[str | Path]) -> bool:
    return any(contains(folder, path) for folder in folders)


def allows(path: str | Path, roots: list[str | Path], exclusions: list[str | Path]) -> bool:
    return excluded(path, roots) and not excluded(path, exclusions)


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def storable(name: str) -> bool:
    """색인(SQLite, UTF-8)에 넣을 수 있는 이름인가. Windows는 짝 없는 서로게이트가 든 파일 이름을 허용한다(깨진 압축 해제 등)."""
    return _LONE_SURROGATE.search(name) is None


def printable(path: str) -> str:
    """저장·표시할 수 있게 바꾼 경로(안내에만 쓴다: 이 경로로는 파일을 열 수 없다)."""
    return _LONE_SURROGATE.sub("\ufffd", path)


def long_path(path: str) -> str:
    """260자 제한을 받지 않는 \\\\?\\ 경로. 파일 시스템을 부르기 직전에만 쓰고 저장·비교·표시에는 쓰지 않는다. 폴더는 248자부터
    제한에 걸려 조금 일찍 붙인다. path는 정리된 절대 경로여야 한다(\\\\?\\ 뒤에서는 Windows가 . · .. · / 를 풀지 않는다)."""
    if len(path) < 240 or path[1:3] != ":\\" and path[:2] != "\\\\" or path.startswith("\\\\?\\"):
        return path
    return verbatim(path)


def verbatim(path: str) -> str:
    """Windows가 이름을 고치지 않고 적힌 그대로 읽는 경로. path는 정리된 절대 경로여야 한다."""
    if path.startswith("\\\\?\\"):
        return path
    return "\\\\?\\UNC\\" + path[2:] if path[:2] == "\\\\" else "\\\\?\\" + path


def too_long(path: str | Path) -> bool:
    """있지만 경로가 길어 보통 방법으로는 열 수 없는가 (시스템의 긴 경로가 꺼져 있을 때)."""
    path = os.path.abspath(path)
    return long_path(path) != path and not os.path.lexists(path) and os.path.lexists(long_path(path))


def readable_file(path: str | Path) -> bool:
    """색인 뒤 링크·정션으로 바뀐 파일/상위 폴더의 미리 보기는 따라가지 않는다."""
    try:
        target = Path(path)
        return not any(rules.is_link(os.lstat(part)) for part in (target, *target.parents)) and target.is_file()
    except OSError:
        return False
