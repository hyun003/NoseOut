"""빌드할 때 받는 파일과 만드는 파일을 다룬다. 이미 있는 파일은 덮어쓰거나 지우지 않는다.

임시 파일은 늘 없던 이름으로 새로 만들고, 끝나거나 멈출 때 그 파일만 지운다.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import os
from pathlib import Path
import stat
import tempfile
from typing import BinaryIO, Iterator
import urllib.request


def sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def put(source: Path, target: Path) -> None:
    """source의 이름을 target으로 바꾼다. 그 이름이 이미 있으면 FileExistsError."""
    if os.name == "nt":
        os.rename(source, target)           # Windows에서는 있는 파일을 덮어쓰지 않는다
    else:
        os.link(source, target)
        os.unlink(source)


@contextlib.contextmanager
def fresh(target: Path) -> Iterator[tuple[Path, BinaryIO]]:
    """target 옆에 새 임시 파일을 만든다. 다 쓴 뒤 put으로 옮기지 않았으면 지운다."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f"{target.name}.", suffix=".part", dir=target.parent)
    path, made = Path(name), os.fstat(handle)
    try:
        with open(handle, "wb") as out:
            yield path, out
    finally:
        with contextlib.suppress(OSError):
            if os.path.samestat(os.lstat(path), made):
                path.unlink()


def fetch(url: str, target: Path, size: int, digest: str) -> Path:
    """크기와 SHA-256이 맞는 파일만 target에 둔다. 받아 둔 것이 맞으면 다시 받지 않고, 다르면 바꾸지 않고 멈춘다."""
    def right(path: Path) -> bool:
        return stat.S_ISREG(path.lstat().st_mode) and path.stat().st_size == size and sha256(path) == digest

    if os.path.lexists(target):
        if right(target):
            return target
        raise SystemExit(f"받아 둘 자리에 내용이 다른 파일이 있습니다. 바꾸지 않고 멈췄습니다. 확인한 뒤 옮기거나 지우고 다시 실행하세요: {target}")
    print(f"받는 중: {url}", flush=True)
    with fresh(target) as (partial, out):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "noseout-build"}), timeout=60) as response:
                got = 0
                while block := response.read(1 << 20):
                    got += len(block)
                    if got > size:
                        raise SystemExit(f"받는 파일이 정해진 크기({size:,}바이트)보다 커서 멈추고 지웠습니다: {target.name}")
                    out.write(block)
        except (OSError, http.client.HTTPException) as error:
            raise SystemExit(f"받다가 끊겼습니다. 받다 만 파일은 지웠습니다. 인터넷 연결을 확인하고 다시 실행하세요: {target.name} ({error})") from error
        out.close()
        if not right(partial):
            raise SystemExit(f"받은 파일의 크기나 해시가 정해진 것과 다릅니다. 쓰지 않고 지웠습니다: {target.name}")
        try:
            put(partial, target)
        except FileExistsError:
            raise SystemExit(f"받는 동안 같은 이름의 파일이 생겼습니다. 바꾸지 않고 멈췄습니다: {target}") from None
    return target
