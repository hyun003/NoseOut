"""다음 사진을 미리 읽고 줄여 둔다. 사진 한 장은 읽고 줄이는 데 걸리는 시간이 엔진보다 길다(전후: docs/architecture.md 2.4.18). 엔진이 답하는 동안
다음 것을 준비하면 그만큼 기다리지 않는다.

여기서 하는 것은 파일을 열어 그림을 줄이는 계산뿐이다. 파일의 차례, 색인에 적기, 엔진에 보내기, 실패와 다시 읽기(retries.py)는 모두 전처럼 색인
스레드가 제 차례에 한다. 그래서 다음을 지킨다.
- 미리 준비한 것은 제 차례에 그 파일이 그대로일 때만 쓴다: 다 준비된 뒤에 지금 그 경로에 있는 파일을 다시 본다. 바뀌었거나 범위에서 빠졌으면
  버린다. 크기와 고친 시각을 되돌린 덮어쓰기까지 가릴 수 없는 드라이브(original._changed)에서는 미리 읽지 않는다.
- 미리 하다 난 오류는 어떤 것이든 버리고 제 차례에 처음부터 다시 읽는다. 그 사이 잠금이 풀린 파일은 읽히고, 깨진 사진은 전과 같은 까닭으로 실패한다.
- 한 번에 푸는 데 쓰는 메모리는 PIXELS까지다(돌리는 사본, RGB로 바꾸는 사본, 형식이 더 쓰는 것까지 센다: extractors._copies). 그보다 많이
  쓰는 사진은 혼자 푼다. 줄여 둔 그림은 AHEAD장까지만 쌓는다.
- 끊긴 적이 있는 파일(맨 끝 차례)은 미리 읽지 않는다: 하나씩 읽어야 무엇이 앱을 죽이는지 안다.
"""

from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import extractors, image_sizing, ocr, original
from .original import Original
from .reading import ReadingNote

WORKERS = 2                 # 한 장을 준비하는 시간이 엔진의 1.5~2배라, 둘이면 엔진이 쉬지 않는다
AHEAD = 3
PIXELS = 50_000_000         # 픽셀마다 4바이트: 200 MB


@dataclass
class Picture:
    """엔진과 글자 인식기에 보낼 모양으로 줄인 그림. 원본 파일은 이미 닫았다."""
    info: extractors.ImageInfo
    small: image_sizing.Prepared
    screen: bytes | None = None          # 스크린샷: 글자를 읽을 그림 (ocr.readable)


class Room:
    """한꺼번에 푸는 데 쓰는 메모리의 한도(4바이트짜리 픽셀로 센다). 한도보다 큰 사진은 다른 것이 없을 때 혼자 들어간다."""

    def __init__(self, pixels: int = PIXELS):
        self.limit, self.used = pixels, 0
        self._changed = threading.Condition()

    def enter(self, pixels: int, stopped: Callable[[], bool]) -> None:
        with self._changed:
            while self.used and self.used + pixels > self.limit:
                if stopped():
                    raise extractors.Stopped
                self._changed.wait(0.1)
            self.used += pixels

    def leave(self, pixels: int) -> None:
        with self._changed:
            self.used -= pixels
            self._changed.notify_all()


def read(source: Original, budget: int, screen: bool, room: Room, stopped: Callable[[], bool] = lambda: False) -> Picture:
    """원본을 열어 한 번만 풀고 줄인다. 제 차례에 읽을 때나 미리 읽을 때나 같은 길이다."""
    held = []

    def enter(pixels: int) -> None:
        room.enter(pixels, stopped)
        held.append(pixels)

    try:
        with source.open() as file:
            info, image = extractors.decoded(file, enter, 1.5 if screen else 1)      # 글자를 읽을 그림은 줄이지 않고 PNG로 만든다
        if stopped():
            raise extractors.Stopped
        image = image if image.mode == "RGB" else image.convert("RGB")
        left = min(held[0], round(image.width * image.height * (1.5 if screen else 1)))      # 세우고 바꾸던 사본은 이제 없다: 줄이는 동안 다음 것을 푼다
        if left < held[0]:
            room.leave(held[0] - left)
            held[0] = left
        return Picture(info, image_sizing.shrink(image, budget, source.path), ocr.drawn(image) if screen else None)
    finally:
        image = None
        for pixels in held:
            room.leave(pixels)


class Ahead:
    """색인 스레드가 만들고, 쓰고, 닫는다. 일꾼 스레드는 첫 사진이 있을 때 생긴다."""

    def __init__(self, prepare: Callable[[Original, str, Callable[[], bool]], Picture], allows: Callable[[str], bool],
                 stopped: Callable[[], bool], cancelled: Callable[[], bool], note: ReadingNote, index: Path):
        """`prepare(원본, 종류, 그만둘까)`는 read를 부른다. `allows`: 지금도 사용자가 고른 범위 안인가. `stopped`: 중지했다(새로 읽지 않는다).
        `cancelled`: 앱을 끄는 중이다(읽던 것도 그만둔다). 모두 일꾼 스레드에서도 불린다."""
        self._prepare, self._allows, self._stopped, self._note, self._index = prepare, allows, stopped, note, index
        self._closed = threading.Event()
        self._cancelled = cancelled
        self._pool: ThreadPoolExecutor | None = None
        self._ready: dict[int, Future] = {}

    def plan(self, now: int, following: list[tuple]) -> None:
        """지금 차례인 파일의 id와 그다음 파일들 (id, 경로, 종류, 크기, mtime). 차례가 지나갔는데 쓰지 않은 것은 버린다."""
        pictures = [file for file in following[:AHEAD] if file[2] in ("image", "screenshot")]
        for file_id in self._ready.keys() - {now, *(file[0] for file in pictures)}:
            self._ready.pop(file_id).cancel()
        for file in pictures:
            if file[0] not in self._ready:
                self._pool = self._pool or ThreadPoolExecutor(WORKERS, thread_name_prefix="ahead")
                self._ready[file[0]] = self._pool.submit(self._one, *file[1:5])

    def _one(self, path: str, kind: str, size: int, mtime: float) -> tuple[Original, Picture] | None:
        if self._give_up() or self._stopped() or not self._allows(path):
            return None
        source = original.look(path)
        if (source.size, source.mtime) != (size, mtime) or source.changed is None:
            return None
        self._note.begin_ahead(self._index, path, size, mtime, source.inode)
        try:
            return source, self._prepare(source, kind, self._give_up)
        finally:
            self._note.end_ahead(path)

    def _give_up(self) -> bool:
        return self._closed.is_set() or self._cancelled()

    def take(self, file_id: int, source: Original) -> Picture | None:
        """미리 준비한 그림. 없거나, 준비하지 못했거나, 그 사이 파일이 바뀌었으면 None: 부른 쪽이 지금 읽는다."""
        found = self._ready.pop(file_id, None)
        if found is None or found.cancel():        # 아직 시작하지 못했다
            return None
        while not wait([found], 0.1).done:
            if self._cancelled():
                raise extractors.Stopped
        made = None if found.exception() else found.result()
        if not made or made[0] != source:
            return None
        try:
            return made[1] if original.look(source.path) == source else None      # 기다리는 사이에도 바뀔 수 있다
        except OSError:
            return None

    def close(self) -> None:
        """남은 것을 버리고, 풀던 것이 끝나기를 기다린다(다음 단계로 넘어가지 않고 그만둔다)."""
        self._closed.set()
        self._ready.clear()
        if self._pool is not None:
            self._pool.shutdown(wait=True, cancel_futures=True)
