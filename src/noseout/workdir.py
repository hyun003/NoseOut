"""색인하는 동안 그림·소리 조각을 두는 임시 폴더. 색인 파일 옆에 만들고 쓰고 나면 지운다.

앱이 강제로 꺼지면 이 폴더가 남는다. 다음 시작 때 sweep이 앱이 만든 것이 확실한 폴더만 지운다:
- 이름이 mkdtemp가 만든 모양이고, 링크·정션이 아니고, 안에 앱이 만드는 파일만 있다. 모르는 것이 하나라도 있으면 통째로 둔다.
- 표식 파일이 있으면 앱의 것이다. 쓰는 동안 앱이 표식을 열어 두므로 Windows가 지우기를 거부한다: 거부되면 쓰는 중이다.
- 표식이 없는 옛 버전의 폴더는 하루 넘게 그대로일 때만 지운다.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

log = logging.getLogger("noseout")

MARK, MARK_TEXT = "noseout-working", b"NoseOut working folder\n"
_SOUND = r"[0-9a-f]{32}\.wav"
FILES = {"audio": _SOUND, "video": rf"{_SOUND}|frame-[0-9a-f]{{32}}-\d{{6,}}\.jpg", "pdf": r"page-\d+\.png",
         "check": r"control\.(?:png|wav)"}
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
        shutil.rmtree(folder, ignore_errors=True)


def _plain(info: os.stat_result) -> bool:
    return not getattr(info, "st_file_attributes", 0) & REPARSE


def _leftover(entry: os.DirEntry, now: float) -> list[str] | None:
    """앱이 남긴 폴더면 안의 파일 이름들, 아니면 None. 지우지는 않는다."""
    kind = NAME.fullmatch(entry.name)
    info = entry.stat(follow_symlinks=False)
    if not kind or not entry.is_dir(follow_symlinks=False) or not _plain(info):
        return None
    names, newest = [], info.st_mtime
    with os.scandir(entry.path) as inside:
        for file in inside:
            about = file.stat(follow_symlinks=False)
            if not file.is_file(follow_symlinks=False) or not _plain(about):
                return None
            if file.name != MARK and not re.fullmatch(FILES[kind[1]], file.name):
                return None
            newest = max(newest, about.st_mtime)
            names.append(file.name)
    if MARK in names:
        with open(os.path.join(entry.path, MARK), "rb") as mark:
            written = mark.read(100)
        if written == MARK_TEXT:
            return sorted(names, key=lambda name: name != MARK)       # 표식부터: 쓰는 중이면 여기서 거부된다
        if written:
            return None
        # 표식을 만들고 쓰기 전에 꺼졌다: 옛 버전의 폴더처럼 다룬다
    return sorted(names, key=lambda name: name != MARK) if now - newest > OLD else None


def sweep(beside: Path) -> int:
    """앱이 죽어 색인 옆에 남은 임시 폴더를 지운다. 지운 수를 돌려준다."""
    removed, now = 0, time.time()
    try:
        entries = [entry for entry in os.scandir(beside) if entry.name.startswith("noseout-")]
    except OSError:
        return 0
    for entry in entries:
        try:
            names = _leftover(entry, now)
            if names is None:
                continue
            for name in names:
                os.unlink(os.path.join(entry.path, name))
            os.rmdir(entry.path)          # 그 사이 다른 것이 생겼으면 비어 있지 않아 지워지지 않는다
            removed += 1
        except OSError:                   # 쓰는 중이거나 지금 지울 수 없다: 그대로 둔다
            continue
    if removed:
        log.info("removed %d working folders left by an earlier run", removed)
    return removed
