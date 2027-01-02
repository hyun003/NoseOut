"""app.log. 문제를 찾는 데 필요한 것만 적는다: 찾은 말, 파일의 글, 파일과 폴더의 이름은 적지 않는다.

예외의 글에는 그런 것이 섞인다(OSError는 파일 경로, SQLite의 문법 오류는 찾은 말, 해석 오류는 파일의 글). 그래서 예외는 어느 코드에서 무슨
종류가 났는지와 오류 번호만 적는다. 앱이 직접 쓴 정해진 글만 그대로 적는다(SAFE).
크기는 파일마다 1MB, 지난 파일 둘까지. 30일이 지난 줄은 지운다. 이 규칙 전에 적은 파일은 첫 줄의 표지가 없으므로 통째로 지운다."""

from __future__ import annotations

import logging
import os
import re
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

NAME = "app.log"
HEADER = "NoseOut log 2"
SIZE, BACKUPS = 1_000_000, 2
DAYS = 30
# 글에 사용자의 것이 들어가지 않는, 앱이 만든 예외
SAFE = {"EngineUnstable", "EngineGaveUp", "EngineTrouble", "IncompatibleIndex", "InputRejected", "SpeechError", "BadParts",
        "EnoughLaunches", "JournalGap", "HelperDenied", "HelperFailed", "BadAnswer", "WrongAnswers", "NotNow"}
_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]|\\\\|\bfile:/).*", re.S)        # http://는 경로가 아니다
_DATE = re.compile(r"\d{4}-\d\d-\d\d ")


def without_paths(text: str) -> str:
    """글에서 경로를 뺀다. 경로에는 빈칸이 들 수 있어 그 뒤를 모두 버린다."""
    return _PATH.sub("…", text)


def describe(error: BaseException) -> str:
    """예외 하나를 사용자의 것을 뺀 한 줄로."""
    name, details = type(error).__name__, []
    for key in ("errno", "winerror", "sqlite_errorname"):
        value = getattr(error, key, None)
        if value is not None:
            details.append(f"{key} {value}")
    status = getattr(getattr(error, "response", None), "status_code", None)
    if status is not None:
        details.append(f"HTTP {status}")
    if name in SAFE or type(error) in (RuntimeError, TimeoutError) and str(error).startswith("llama-server"):
        details.append(str(error))
    return name + (f" ({', '.join(details)})" if details else "")


def _chain(error: BaseException) -> list[BaseException]:
    """그 예외를 부른 것부터 차례로."""
    out, seen = [], set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        out.append(error)
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return out[::-1]


class SafeFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        """적는 쪽이 놓쳐도 경로는 남지 않게, 나가는 곳에서 줄마다 한 번 더 뺀다."""
        return "\n".join(map(without_paths, super().format(record).split("\n")))

    def formatException(self, ei) -> str:
        lines = []
        for error in _chain(ei[1]):
            if lines:
                lines.append("then:")
            lines += [f"  {os.path.basename(frame.filename)}:{frame.lineno} {frame.name}: {(frame.line or '').strip()}"
                      for frame in traceback.extract_tb(error.__traceback__)]
            lines.append(describe(error))
        return "\n".join(lines)


def failed_to_start(home: Path, error: BaseException | str) -> None:
    """앱을 켜지 못한 까닭 하나를 적는다. 기록을 열기 전이라 파일이 따로다. 규칙은 같다."""
    text = error if isinstance(error, str) else SafeFormatter().formatException((type(error), error, error.__traceback__))
    home.mkdir(parents=True, exist_ok=True)
    (home / "startup-error.log").write_text("\n".join([HEADER, *map(without_paths, text.split("\n")), ""]), encoding="utf-8")


class LogFile(RotatingFileHandler):
    def __init__(self, folder: Path):
        self._day = ""
        super().__init__(folder / NAME, maxBytes=SIZE, backupCount=BACKUPS, encoding="utf-8", delay=True)
        self.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(message)s"))
        prune(Path(folder))                # 기록을 한 줄도 쓰지 않는 날에도 기한을 지킨다
        self._day = time.strftime("%Y-%m-%d")

    def _open(self):
        stream = super()._open()
        if stream.tell() == 0:
            stream.write(HEADER + "\n")
        return stream

    def emit(self, record: logging.LogRecord) -> None:
        today = time.strftime("%Y-%m-%d")
        if today != self._day:             # 앱을 여러 날 켜 두어도 기한을 지킨다
            self._day = today
            if self.stream is not None:
                self.stream.close()
                self.stream = None
            prune(Path(self.baseFilename).parent)
        super().emit(record)


def prune(folder: Path, now: float | None = None) -> None:
    """기한이 지난 줄과, 표지가 없는 옛 기록을 지운다."""
    limit = (now or time.time()) - DAYS * 86400
    oldest = time.strftime("%Y-%m-%d ", time.localtime(limit))
    try:
        started = folder / "startup-error.log"
        if started.stat().st_mtime < limit or not started.read_text(encoding="utf-8", errors="replace").startswith(HEADER):
            started.unlink()
    except OSError:
        pass                               # 없거나, 다른 프로그램이 잡고 있다
    for file in [folder / NAME, *(folder / f"{NAME}.{n}" for n in range(1, 10))]:
        try:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            # 날짜로 시작하지 않는 줄은 바로 앞 기록의 뒷부분이다. 첫 기록부터 차례로 오래된 것이다
            start = next((i for i, line in enumerate(lines) if _DATE.match(line) and line >= oldest), len(lines))
            if not lines or lines[0].rstrip() != HEADER or start == len(lines):
                file.unlink()
            elif start > 1:
                file.write_text("".join([lines[0], *lines[start:]]), encoding="utf-8")
        except FileNotFoundError:
            continue
        except OSError:                    # 다른 프로그램이 잡고 있다: 내일 다시 본다
            continue
