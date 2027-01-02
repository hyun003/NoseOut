"""지금 읽는 파일을 색인 옆에 적어 두는 쪽지(<색인 이름>.reading). 앱이 파일을 읽다가 통째로 죽으면(PDF·그림 해석 라이브러리의 오류, 메모리
부족, 강제 종료) 쪽지가 남고, 다음 색인은 그 파일을 맨 끝으로 미룬다(Indexer._take_note, retries.py).

원본 DigUp의 Watchdog.swift(StoppedFile)에서 가져온 방식이다(MIT, THIRD_PARTY_NOTICES.md). 원본은 감시 스레드가 도우미 프로세스를 끝내며
적지만, 여기서는 읽기가 앱 프로세스 안에서 돌아 스스로 끝낼 수 없으므로 읽기 전에 적고 끝나면 지운다.
디스크까지 밀어 넣지는 않는다(fsync 없음): 앱만 죽었을 때는 남고, 전원이 나가면 없어져도 된다(파일 탓이 아니다). 고쳐 쓸 때는 옆에 다 쓴 다음
이름을 바꿔 넣는다: 미리 읽는 사진들 때문에 읽는 도중에도 자주 고쳐 쓰는데, 그 순간에 앱이 죽어도 앞에 적은 것이 남는다."""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Callable

from . import pathkey
from .store import signed64

log = logging.getLogger("noseout")


def location(index: Path) -> Path:
    return index.with_name(index.name + ".reading")


def _draft(file: Path) -> Path:
    return file.with_name(file.name + ".new")


def _body(path: str, size: int, mtime: float, inode: int | None) -> dict:
    """`inode`가 있어야 같은 경로에 나중에 온 다른 파일을 가린다: 크기와 고친 시각은 복사해 온 파일도 같을 수 있다."""
    return {"path": path, "size": size, "mtime": mtime} | ({} if inode is None else {"inode": inode})


def _inode_at(path: str) -> int | None:
    try:
        return signed64(os.stat(path).st_ino)
    except (OSError, ValueError):
        return None


def _same(one: dict, other: dict) -> bool:
    """쪽지의 두 줄이 같은 파일인가. 표기만 다르면 같다. 대소문자를 구별하는 폴더에 나란히 있는 두 파일은 `inode`가 가린다."""
    inodes = one.get("inode"), other.get("inode")
    return pathkey.key(one["path"]) == pathkey.key(other["path"]) and (None in inodes or inodes[0] == inodes[1])


class ReadingNote:
    """색인 스레드가 적고 지운다. 정상 종료를 시작하면(hold) 화면 스레드가 지우고 더 적지 않게 한다."""

    def __init__(self):
        self._lock = threading.Lock()
        self._now: tuple[Path, dict] | None = None
        self._ahead: dict[str, tuple[Path, dict]] = {}       # 차례가 오기 전에 미리 푸는 사진들 (ahead.py). 받은 경로 그대로 적는다: 표기만 다른 두 파일일 수 있다
        self._held = False

    def begin(self, index: Path, path: str, size: int, mtime: float, inode: int | None = None) -> None:
        with self._lock:
            self._now = (location(index), _body(path, size, mtime, _inode_at(path) if inode is None else inode))
            self._save()

    def end(self) -> None:
        with self._lock:
            now, self._now = self._now, None
            if now:
                self._save(now[0])

    def begin_ahead(self, index: Path, path: str, size: int, mtime: float, inode: int | None = None) -> None:
        """미리 읽는 스레드가 부른다. 여기서 앱이 죽으면 지금 차례인 파일만 탓하지 않게 함께 적는다: 다음 작업은 적힌 것을 모두 맨 끝에 하나씩
        읽으므로 어느 것이 앱을 죽이는지 가려진다."""
        with self._lock:
            self._ahead[path] = (location(index), _body(path, size, mtime, _inode_at(path) if inode is None else inode))
            self._save()

    def end_ahead(self, path: str) -> None:
        with self._lock:
            file, _ = self._ahead.pop(path)
            self._save(file)

    def _save(self, file: Path | None = None) -> None:
        """적을 것이 있으면 적고, 없으면 `file`을 지운다."""
        if not self._reading():
            if file:
                self._remove(file)
        elif not self._held:
            self._write()

    def hold(self) -> None:
        """앱을 끄는 중(사용자의 종료, Windows 종료·로그오프): 여기서 프로세스가 끊겨도 파일 탓이 아니다."""
        with self._lock:
            self._held = True
            for file in {file for file, _ in self._reading()}:
                self._remove(file)

    def unfinished(self) -> None:
        """끄려고 충분히 기다렸는데도 그 파일에서 돌아오지 않았다: 다음에 같은 자리에서 멈추지 않게 남긴다."""
        with self._lock:
            if self._reading():
                self._write()

    def _reading(self) -> list[tuple[Path, dict]]:
        """지금 읽는 파일마다 한 번. 미리 풀던 사진의 차례가 왔으면 두 곳에 있다: 두 번 적으면 한 번 죽은 것이 두 번으로 세어진다."""
        now = [self._now] if self._now else []
        return now + [one for one in self._ahead.values() if not now or not _same(one[1], now[0][1])]

    def _write(self) -> None:
        (file, body), *others = self._reading()
        if others:
            body = {**body, "ahead": [other for _, other in others]}
        text = json.dumps(body)
        try:
            _draft(file).write_text(text, encoding="utf-8")
            try:
                os.replace(_draft(file), file)
            except PermissionError:          # 백신 등이 앞 쪽지를 잡고 있다: 바꿔 넣지 못해도 지금 읽는 파일은 적는다
                file.write_text(text, encoding="utf-8")
                self._remove(_draft(file))
        except OSError:
            log.warning("could not note the file being read", exc_info=True)

    @staticmethod
    def _remove(file: Path) -> None:
        try:
            file.unlink(missing_ok=True)
        except OSError:       # 백신 등이 잡고 있음: 읽기가 끝난 파일이면 다음 색인이 쪽지를 무시한다
            log.warning("could not remove the reading note", exc_info=True)


def forget(index: Path, gone: Callable[[str], bool]) -> None:
    """앞 실행이 남긴 쪽지에서 `gone`인 파일을 뺀다. 미리 풀던 사진도 본다. 남는 것이 없으면 쪽지를 지운다."""
    file = location(index)
    ReadingNote._remove(_draft(file))
    try:
        body = json.loads(file.read_text(encoding="utf-8"))
        ones = [body, *body.pop("ahead", ())]
        kept = [one for one in ones if not gone(str(one["path"]))]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):      # 없거나 반쯤 적혔다: 다음 색인이 치운다
        return
    if not kept:
        file.unlink(missing_ok=True)
    elif len(kept) < len(ones):
        file.write_text(json.dumps(kept[0] | ({"ahead": kept[1:]} if kept[1:] else {})), encoding="utf-8")


def take(index: Path) -> dict | None:
    """앞 실행이 남긴 쪽지. 읽으면서 지운다. 미리 풀던 사진이 있었으면 "ahead"에 같은 모양으로 들어 있다."""
    file = location(index)
    ReadingNote._remove(_draft(file))      # 쓰다가 죽었다: 바꿔 넣기 전이므로 앞 쪽지가 옳다
    try:
        body = json.loads(file.read_text(encoding="utf-8"))
        note, *others = [_body(str(one["path"]), int(one["size"]), float(one["mtime"]), int(one["inode"]) if "inode" in one else None)
                         for one in (body, *body.get("ahead", ()))]
        if others:
            note["ahead"] = others
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):      # 전원이 나가 반쯤 적힌 쪽지
        note = None
    ReadingNote._remove(file)
    return note
