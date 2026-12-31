"""선택·제외 폴더의 경계 판정. 파일을 열거나 링크를 따라가지 않고 UI·검색·색인에서 같은 규칙을 쓴다."""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import rules


def contains(folder: str | Path, path: str | Path) -> bool:
    folder = os.path.normcase(os.path.abspath(folder)).rstrip("\\/")
    path = os.path.normcase(os.path.abspath(path))
    return path == folder or path.startswith(folder + os.sep)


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


def readable_file(path: str | Path) -> bool:
    """색인 뒤 링크·정션으로 바뀐 파일/상위 폴더의 미리 보기는 따라가지 않는다."""
    try:
        target = Path(path)
        return not any(rules.is_link(os.lstat(part)) for part in (target, *target.parents)) and target.is_file()
    except OSError:
        return False
