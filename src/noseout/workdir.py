"""색인하는 동안 그림·소리 조각을 두는 임시 폴더. 색인 파일 옆에 만들고 쓰고 나면 지운다.

앱이 강제로 꺼지면 이 폴더가 남는다. 다음 시작 때 sweep이 앱이 만든 것이 확실한 폴더만 지운다:
- 이름이 mkdtemp가 만든 모양이고, 링크·정션이 아니고, 안에 앱이 만드는 파일만 있다. 모르는 것이 하나라도 있으면 통째로 둔다.
- 표식 파일이 있으면 앱의 것이다. 쓰는 동안 앱이 표식을 열어 두므로 Windows가 표식의 이름을 바꾸지 못하게 한다: 그러면 쓰는 중이다.
- 표식은 마지막에 지운다: 잠긴 파일이 있어 다 지우지 못해도 다음에 앱의 것임을 안다.
- 표식이 없는 옛 버전의 폴더는 하루 넘게 그대로일 때만 지운다.
저장된 내용을 모두 지울 때(clear)는 하루를 기다리지 않고, 모르는 것이 섞인 폴더에서도 앱이 만든 파일은 지운다.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

log = logging.getLogger("noseout")

MARK, MARK_TEXT = "noseout-working", b"NoseOut working folder\n"
_SOUND = r"[0-9a-f]{32}\.wav"
# 장면(media.keyframes): 3초마다의 것과 끝의 촘촘한 것(end-), 각각을 눌리지 않게 다시 뽑은 것(whole-), 그 뒤에도 그림이 있는지 본 것(late-)
_SCENE = r"(?:(?:end-)?frame-[0-9a-f]{32}-(?:whole-)?|late-frame-[0-9a-f]{32}-)\d{6,}\.jpg"
FILES = {"audio": _SOUND, "video": rf"{_SOUND}|{_SCENE}", "pdf": r"page-\d+\.png", "check": r"control\.(?:png|wav)"}
NAME = re.compile(rf"noseout-({'|'.join(FILES)})-[a-z0-9_]{{8}}")     # tempfile.mkdtemp의 이름
OLD = 24 * 3600.0
REPARSE = 0x400           # 링크, 정션, 클라우드 자리표시자


@contextmanager
def working_folder(kind: str, beside: Path) -> Iterator[Path]:
    """이번에 새로 만든 고유한 폴더만 쓰고 지운다(기존 폴더와 이름이 겹쳐 지우는 일이 없게)."""
    assert kind in FILES
    folder = Path(tempfile.mkdtemp(prefix=f"noseout-{kind}-", dir=beside))
    try:
        with open(folder / MARK, "wb") as mark:
            mark.write(MARK_TEXT)
            mark.flush()
            yield folder
    finally:
        _leave(folder)


def _leave(folder: Path) -> None:
    """쓰고 난 폴더를 지운다. 잠긴 파일이 있으면 표식과 함께 둔다: 다음에 켤 때 마저 지운다."""
    left = False
    try:
        for entry in list(os.scandir(folder)):
            if entry.name != MARK:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    remove(Path(entry.path))
                left = left or os.path.lexists(entry.path)
    except OSError:
        left = True
    if not left:
        shutil.rmtree(folder, ignore_errors=True)


def remove(file: Path) -> None:
    """앱이 만든 파일 하나를 지운다. 읽기 전용 표시가 있으면 풀고 지운다. 지우지 못하면 OSError."""
    try:
        file.unlink(missing_ok=True)
    except PermissionError:
        if not writable(file):
            raise
        file.unlink(missing_ok=True)


def writable(file: Path) -> bool:
    """앱이 만든 보통 파일의 읽기 전용 표시를 푼다. 풀 것이 없었으면 False."""
    try:
        info = os.lstat(file)
        if not stat.S_ISREG(info.st_mode) or not _plain(info) or not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
            return False
        os.chmod(file, stat.S_IWRITE)
        return True
    except OSError:
        return False


def _plain(info: os.stat_result) -> bool:
    return not getattr(info, "st_file_attributes", 0) & REPARSE


def _leftover(entry: os.DirEntry, now: float, everything: bool) -> tuple[list[str], bool] | None:
    """앱이 남긴 폴더면 (안에서 지울 파일들, 그것뿐인가), 아니면 None. 지우지는 않는다."""
    kind = NAME.fullmatch(entry.name)
    info = entry.stat(follow_symlinks=False)
    if not kind or not entry.is_dir(follow_symlinks=False) or not _plain(info):
        return None
    names, newest, strange = [], info.st_mtime, False
    with os.scandir(entry.path) as inside:
        for file in inside:
            about = file.stat(follow_symlinks=False)
            if not file.is_file(follow_symlinks=False) or not _plain(about) or \
                    file.name != MARK and not re.fullmatch(FILES[kind[1]], file.name):
                strange = True
                continue
            newest = max(newest, about.st_mtime)
            names.append(file.name)
    written = b""
    if MARK in names:
        with open(os.path.join(entry.path, MARK), "rb") as mark:
            written = mark.read(100)
        if written not in (b"", MARK_TEXT):
            return None
        # 비어 있으면 표식을 만들고 쓰기 전에 꺼졌다: 옛 버전의 폴더처럼 다룬다
    if strange and not (everything and written) or not (written or everything or now - newest > OLD):
        return None
    return sorted(names, key=lambda name: name == MARK), not strange


def _clear(beside: Path, everything: bool) -> tuple[int, list[tuple[str, OSError]]]:
    """(없앤 폴더 수, 지우지 못한 것과 까닭)."""
    removed, now, failed = 0, time.time(), []
    try:
        with os.scandir(beside) as inside:
            entries = [entry for entry in inside if entry.name.startswith("noseout-")]
    except FileNotFoundError:
        return 0, []
    except OSError as error:
        return 0, [("", error)]
    for entry in entries:
        try:
            found = _leftover(entry, now, everything)
            if found is None:
                continue
            names, whole = found
            if MARK in names:
                mark = os.path.join(entry.path, MARK)
                os.rename(mark, mark)         # 쓰는 중이면 여기서 거부된다. 바뀌는 것은 없다
            stuck = None
            for name in names:
                if name == MARK and stuck:
                    break                     # 표식이 있어야 다음에 앱의 것임을 안다
                try:
                    remove(Path(entry.path, name))
                except OSError as error:
                    stuck = error
            if stuck:
                raise stuck
            if whole:
                os.rmdir(entry.path)          # 그 사이 다른 것이 생겼으면 비어 있지 않아 지워지지 않는다
                removed += 1
        except FileNotFoundError:
            continue
        except OSError as error:              # 쓰는 중이거나 지금 지울 수 없다: 그대로 둔다
            if NAME.fullmatch(entry.name):
                failed.append((entry.name, error))
    if removed:
        log.info("removed %d working folders left by an earlier run", removed)
    return removed, failed


def sweep(beside: Path) -> int:
    """앱이 죽어 색인 옆에 남은 임시 폴더를 지운다. 지운 수를 돌려준다."""
    return _clear(beside, False)[0]


def clear(beside: Path) -> list[tuple[str, OSError]]:
    """저장된 내용을 모두 지울 때: 앱이 만든 임시 폴더를 모두 지운다. 지우지 못하고 남은 폴더의 이름과 까닭을 준다."""
    return _clear(beside, True)[1]
