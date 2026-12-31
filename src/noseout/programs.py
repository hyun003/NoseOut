"""다른 프로그램(git, ffmpeg, ffprobe)을 PATH에서 찾는다.

Windows의 기본 찾기(shutil.which, 이름만 넘긴 CreateProcess)는 PATH보다 현재 폴더를 먼저 본다. 사용자가 설치하지 않은 프로그램이
실행되지 않게, PATH에 적힌 절대 경로의 폴더에서만 찾고 결과도 절대 경로로 준다. 실행은 늘 이 경로로 한다.
"""

from __future__ import annotations

import os
import shutil


def find(name: str) -> str | None:
    """PATH의 폴더에 있는 프로그램의 절대 경로. 없으면 None. name은 확장자 없는 이름이다."""
    if os.name != "nt":
        found = shutil.which(name, path=os.pathsep.join(_folders()))
        return os.path.abspath(found) if found else None
    for folder in _folders():
        candidate = os.path.join(folder, f"{name}.exe")     # .bat·.cmd는 명령줄 해석이 달라 쓰지 않는다
        if os.path.isfile(candidate):
            return candidate
    return None


def _folders() -> list[str]:
    """빈 항목과 상대 경로("", ".", "tools")는 현재 폴더를 뜻하므로 뺀다. Windows에서는 따옴표로 감싼 항목도 있다."""
    entries = [entry.strip().strip('"') for entry in os.environ.get("PATH", "").split(os.pathsep)]
    return [entry for entry in entries if os.path.isabs(entry)]
