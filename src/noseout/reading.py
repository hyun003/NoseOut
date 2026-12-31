"""지금 읽는 파일을 색인 옆에 적어 두는 쪽지(<색인 이름>.reading). 앱이 파일을 읽다가 통째로 죽으면(PDF·그림 해석 라이브러리의 오류, 메모리
부족) 쪽지가 남고, 다음 색인은 그 파일을 실패로 적고 나머지를 읽는다(Indexer._take_note).

원본 DigUp의 Watchdog.swift(StoppedFile)에서 가져온 방식이다(MIT, THIRD_PARTY_NOTICES.md). 원본은 감시 스레드가 도우미 프로세스를 끝내며
적지만, 여기서는 읽기가 앱 프로세스 안에서 돌아 스스로 끝낼 수 없으므로 읽기 전에 적고 끝나면 지운다.
디스크까지 밀어 넣지는 않는다(fsync 없음): 앱만 죽었을 때는 남고, 전원이 나가면 없어져도 된다(파일 탓이 아니다)."""

from __future__ import annotations

import json
import logging
import threading
import time
from pathlib import Path

log = logging.getLogger("noseout")
CLOCK_SLACK = 300.0      # 켜진 시각은 시계 맞추기로 조금씩 달라진다


def _started_at() -> float:
    """Windows가 켜진 시각(대략)."""
    return time.time() - time.monotonic()


def location(index: Path) -> Path:
    return index.with_name(index.name + ".reading")


class ReadingNote:
    """색인 스레드가 적고 지운다. 정상 종료를 시작하면(hold) 화면 스레드가 지우고 더 적지 않게 한다."""

    def __init__(self):
        self._lock = threading.Lock()
        self._now: tuple[Path, dict] | None = None
        self._held = False

    def begin(self, index: Path, path: str, size: int, mtime: float) -> None:
        with self._lock:
            self._now = (location(index), {"path": path, "size": size, "mtime": mtime, "started_at": _started_at()})
            if not self._held:
                self._write()

    def end(self) -> None:
        with self._lock:
            now, self._now = self._now, None
            if now:
                self._remove(now[0])

    def hold(self) -> None:
        """앱을 끄는 중(사용자의 종료, Windows 종료·로그오프): 여기서 프로세스가 끊겨도 파일 탓이 아니다."""
        with self._lock:
            self._held = True
            if self._now:
                self._remove(self._now[0])

    def unfinished(self) -> None:
        """끄려고 충분히 기다렸는데도 그 파일에서 돌아오지 않았다: 다음에 같은 자리에서 멈추지 않게 남긴다."""
        with self._lock:
            if self._now:
                self._write()

    def _write(self) -> None:
        file, body = self._now
        try:
            file.write_text(json.dumps(body), encoding="utf-8")
        except OSError:
            log.warning("could not note the file being read", exc_info=True)

    @staticmethod
    def _remove(file: Path) -> None:
        try:
            file.unlink(missing_ok=True)
        except OSError:       # 백신 등이 잡고 있음: 읽기가 끝난 파일이면 다음 색인이 쪽지를 무시한다
            log.warning("could not remove the reading note", exc_info=True)


def take(index: Path) -> dict | None:
    """앞 실행이 남긴 쪽지. 읽으면서 지운다. `restarted`: 그 뒤 Windows가 다시 켜졌다(정전 등, 파일 탓이 아닐 수 있다)."""
    file = location(index)
    try:
        body = json.loads(file.read_text(encoding="utf-8"))
        note = {"path": str(body["path"]), "size": int(body["size"]), "mtime": float(body["mtime"]),
                "restarted": abs(float(body["started_at"]) - _started_at()) > CLOCK_SLACK}
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):      # 전원이 나가 반쯤 적힌 쪽지
        note = None
    ReadingNote._remove(file)
    return note
