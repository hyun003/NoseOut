"""영상·녹음에서 말한 것을 글로 바꾸는 데 필요한 것: 부품 찾기, 도우미 프로세스(transcribe_helper.py), 소리 자르기, 문장으로 묶기,
지어낸 문장 거르기. 색인에 넣는 순서와 진행은 transcripts.py가 맡는다.

말한 내용은 로그에 남기지 않는다.
"""

from __future__ import annotations

import ctypes
import json
import logging
import os
import queue
import re
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from . import parts
from . import transcribe_helper as helper
from .engine import ROOT, _pc_seconds, _ServerJob
from .extractors import Stopped
from .media import SAMPLE_RATE, find

log = logging.getLogger("noseout")

ENGINE_FOLDER = parts.PARTS["engine"].home(ROOT)
MODEL_FILE = ROOT / "models" / helper.MODEL[0]
MODEL_NAME = "koasr-nano-450m-v5.1.3 q8_0 transcribe.cpp-0.6.0"      # 색인에 적어 두는 이름
THREADS = 4
# 도우미는 우선순위가 가장 낮아 PC가 바쁘면 한참 차례를 얻지 못한다. 그래서 지난 시간이 아니라 한 일로 멈춤을 가린다(_Patience).
START_SECONDS = 120.0      # 켜질 때 이만큼 아무 일도 하지 않으면 멈춘 것이다. 해시 확인(약 0.6 GB 읽기)과 모델 열기가 있다
ANSWER_SECONDS = 120.0     # 조각 하나를 받아쓰는 동안
WORK_SECONDS = 2400.0      # CPU를 이만큼 쓰고도 답이 없으면 헛돌고 있는 것이다. 30초 조각 하나에 물리 코어 2개짜리 서버에서 약 10초를 썼다
TURN_SECONDS = 1800.0      # PC가 계속 꽉 차 있어도 이만큼 한 일이 전혀 없으면 멈춘 것이다. 차례가 아무리 뜸해도 그동안 1초는 쓴다

LONGEST = 30.0             # 한 번에 받아쓰는 길이
SEARCH = 10.0              # 자를 곳을 찾는 마지막 구간
PAUSE = 1.0                # 이보다 오래 쉬면 다른 문장
SENTENCE = 20.0            # 마침표 없이 이어지는 말은 여기서 끊는다
# 이보다 작은 소리만 있는 조각은 받아쓰지 않는다. 30초 창의 기준(media.SILENCE_RMS)보다 훨씬 낮다: 아주 작게 녹음된 말도 받아쓰고,
# 조용한 조각에서 문장을 지어내지 않는 것을 확인했다(evals/transcripts.json의 녹음, 2027-01-01).
QUIET = 0.0005


class SpeechError(RuntimeError):
    """받아쓰기 엔진의 문제. 파일 탓인지 엔진 탓인지는 부른 쪽이 가린다."""


class BadParts(SpeechError):
    """부품이 고정한 것과 다르거나 열 수 없다."""


@dataclass
class Line:
    start: float
    end: float
    text: str


def missing() -> list[str]:
    """없는 부품의 이름. 비어 있으면 받아쓸 수 있다. 내용은 도우미가 켜질 때마다 해시로 확인한다."""
    out = []
    if os.name != "nt" or not all((ENGINE_FOLDER / name).is_file() for name in helper.LIBRARIES):
        out.append("받아쓰기 엔진")
    try:
        if MODEL_FILE.stat().st_size != helper.MODEL[1]:
            out.append("받아쓰기 모델")
    except OSError:
        out.append("받아쓰기 모델")
    if find("ffmpeg") is None or find("ffprobe") is None:
        out.append("FFmpeg")
    return out


def helper_command() -> list[str]:
    """소스 실행이면 도우미 파일만 단독으로, 제작한 EXE면 같은 EXE를 도우미로 (ntfs.helper_command와 같은 방식)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--transcribe-helper"]
    return [sys.executable, "-I", str(Path(__file__).with_name("transcribe_helper.py"))]


def helper_environment() -> dict[str, str]:
    """엔진의 설정은 환경 변수가 아니라 이 앱만 정한다."""
    return {key: value for key, value in os.environ.items() if not key.upper().startswith(("TRANSCRIBE_", "GGML_"))}


def _work(job: _ServerJob | None) -> tuple[float, int] | None:
    """도우미가 지금까지 (쓴 CPU 시간, 읽고 쓴 바이트). 소스 실행에서는 도우미가 다시 파이썬을 띄우므로 작업 개체로 모두 센다. 알 수 없으면 None."""
    handle = job and job.handle
    if not handle:
        return None
    counted = (ctypes.c_uint64 * 12)()        # 처음 둘이 사용자·커널 시간(100ns), 뒤의 여섯이 읽고 쓴 횟수와 바이트다
    if not job.api.QueryInformationJobObject(ctypes.c_void_p(handle), 8, counted, ctypes.sizeof(counted), None):
        return None                            # 8 = JobObjectBasicAndIoAccountingInformation
    return (counted[0] + counted[1]) / 1e7, counted[9] + counted[10]


class _Patience:
    """도우미가 느린 것인지 멈춘 것인지. over()를 1초쯤마다 부른다. 아무 일도 하지 않은 채 `idle`초가 지났거나 CPU를 WORK_SECONDS 넘게 썼으면 참.
    PC의 CPU가 거의 다 차 있는 동안은 차례를 얻지 못하는 것일 수 있어 TURN_SECONDS까지 기다린다. 절전에서 깨어나면 시계가 몇 시간을 건너뛰므로 한 번에 2초까지만 센다."""

    def __init__(self, job: _ServerJob | None, idle: float):
        self._job, self._idle = job, idle
        self.still = self.used = self.waited = 0.0          # waited: 마지막으로 CPU 1초나 1MB를 쓴 뒤로 기다린 시간
        self._since = 0.0, 0
        self._at, self._work, self._pc = time.monotonic(), _work(job), _pc_seconds()

    def over(self) -> bool:
        now, work, pc = time.monotonic(), _work(self._job), _pc_seconds()
        passed = min(now - self._at, 2.0)
        used, moved = (work[0] - self._work[0], work[1] - self._work[1]) if work and self._work else (0.0, 0)
        full = pc is not None and self._pc is not None and pc[0] - self._pc[0] < 0.1 * (pc[1] - self._pc[1])
        self.used += used
        if used > 0.05 * passed or moved > 1e6 * passed:
            self.still = 0.0
        elif not full:
            self.still += passed
        self._since = self._since[0] + used, self._since[1] + moved
        self.waited += passed
        if self._since[0] >= 1.0 or self._since[1] >= 1e6:
            self._since, self.waited = (0.0, 0), 0.0
        self._at, self._work, self._pc = now, work, pc
        return self.still > self._idle or self.used > WORK_SECONDS or self.waited > max(TURN_SECONDS, self._idle)


class Recognizer:
    """도우미 하나. `with`를 벗어나거나 앱이 죽으면 도우미도 끝난다(작업 개체, 끊긴 표준 입력)."""

    def __init__(self, engine: Path | None = None, model: Path | None = None, threads: int | None = None,
                 should_stop: Callable[[], bool] = lambda: False, command: list[str] | None = None):
        self._answers: queue.Queue = queue.Queue()
        self._lock = threading.Lock()
        self._job = _ServerJob() if os.name == "nt" else None
        threads = threads or min(THREADS, os.cpu_count() or 1)
        args = [*(command or helper_command()), "--engine", str(engine or ENGINE_FOLDER), "--model",
                str(model or MODEL_FILE), "--threads", str(threads)]
        flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
                 | (_ServerJob.PAUSED if self._job else 0))
        try:
            self.process = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, creationflags=flags, env=helper_environment())
        except BaseException:
            if self._job:
                self._job.close()
            raise
        try:
            if self._job:
                self._job.assign(self.process)
            threading.Thread(target=self._read, daemon=True).start()
            hello = self._wait(START_SECONDS, should_stop)
            if hello.get("ready") is not True:
                raise (BadParts if hello.get("parts") else SpeechError)(str(hello.get("error", "no answer"))[:300])
        except BaseException:
            self.close()
            raise

    def _read(self) -> None:
        source = self.process.stdout
        try:
            while (head := helper.read_exactly(source, 4)) is not None:
                body = helper.read_exactly(source, struct.unpack("<I", head)[0])
                if body is None:
                    break
                self._answers.put(json.loads(body))
        except (OSError, ValueError):
            pass
        self._answers.put(None)

    def _send(self, data: bytes) -> None:
        try:
            self.process.stdin.write(data)
            self.process.stdin.flush()
        except (OSError, ValueError):
            self._answers.put(None)

    def _wait(self, idle: float, should_stop: Callable[[], bool]) -> dict:
        patience, looked = _Patience(self._job, idle), time.monotonic()
        while True:
            if should_stop():
                raise Stopped
            try:
                answer = self._answers.get(timeout=0.1)
            except queue.Empty:
                if time.monotonic() - looked >= 1:
                    looked = time.monotonic()
                    if patience.over():
                        raise SpeechError(f"the speech engine gave no answer (idle for {max(patience.still, patience.waited):.0f} s, "
                                          f"worked for {patience.used:.0f} s)") from None
                continue
            if answer is None:
                raise SpeechError(f"the speech engine ended ({self.process.poll()})")
            return answer

    def words(self, samples: np.ndarray, should_stop: Callable[[], bool] = lambda: False) -> list[tuple[float, float, str]]:
        """16 kHz 모노 int16 조각 하나 → (시작, 끝, 단어). 시각은 조각의 처음부터 센 초."""
        pcm = np.asarray(samples, "<i2").tobytes()
        # 도우미가 읽지 않으면 쓰는 쪽이 끝없이 기다린다: 따로 쓰고, 여기서는 중지와 멈춤을 본다. 도우미를 끝내면(close) 쓰기도 풀려난다
        threading.Thread(target=self._send, args=(struct.pack("<I", len(pcm)) + pcm,), daemon=True).start()
        answer = self._wait(ANSWER_SECONDS, should_stop)
        if answer.get("status") not in (helper.OK, helper.TRUNCATED, helper.REPETITION):
            raise SpeechError(f"the speech engine refused this sound ({answer.get('status')})")
        return [(float(a), float(b), str(text)) for a, b, text in answer["words"]]

    def close(self) -> None:
        with self._lock:
            if self._job:
                self._job.close()
                self._job = None
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(10)
            for stream in (self.process.stdin, self.process.stdout):
                try:
                    stream.close()
                except OSError:
                    pass

    def __enter__(self) -> "Recognizer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# 소리 자르기


def first_cut(samples: np.ndarray) -> int:
    """LONGEST초를 넘는 소리의 첫 조각이 끝날 자리: 그 앞 SEARCH초 안에서 가장 조용한 곳. 말 중간을 자르지 않게."""
    low, high = int((LONGEST - SEARCH) * SAMPLE_RATE), int(LONGEST * SAMPLE_RATE)
    step = SAMPLE_RATE // 50
    power = np.convolve((samples[low:high] / 32768.0) ** 2, np.ones(SAMPLE_RATE // 5), "same")[::step]
    return low + int(power.argmin()) * step


def is_silent(samples: np.ndarray) -> bool:
    """조각 전체의 평균으로 보면 30초 가운데 한 마디만 있는 조각을 버리게 된다. 0.5초씩 나눠 가장 큰 곳을 본다."""
    size = SAMPLE_RATE // 2
    if len(samples) < size:
        return True
    parts = (samples[: len(samples) // size * size].reshape(-1, size) / 32768.0) ** 2
    return bool(np.sqrt(parts.mean(axis=1)).max() <= QUIET)


# 문장


def sentences(words: list[tuple[float, float, str]]) -> list[list[tuple[float, float, str]]]:
    """단어를 문장으로 묶는다: 마침표에서, PAUSE초 넘게 쉬면, 너무 길면 끊는다."""
    out, line = [], []
    for n, word in enumerate(words):
        line.append(word)
        if n + 1 == len(words) or ends_here(line, words[n + 1][0]):
            out.append(line)
            line = []
    return out


def ends_here(line: list[tuple[float, float, str]], following: float) -> bool:
    _, end, text = line[-1]
    return bool(re.search(r"[.?!。？！]$", text.strip())) or following - end > PAUSE or end - line[0][0] > SENTENCE


def to_line(words: list[tuple[float, float, str]]) -> Line:
    text = " ".join(w[2].strip() for w in words if w[2].strip())
    return Line(words[0][0], max(words[-1][1], words[0][0]), re.sub(r"\s+", " ", text))


# 지어낸 문장 거르기. 말이 없거나 알아듣지 못한 소리에서 이런 모델은 같은 말을 끝없이 되풀이하거나, 말할 수 없는 속도로 글을 쏟아 낸다.
REPEATS = 5                # 같은 말이 이만큼 이어지면 되풀이로 본다 ("네 네 네"는 남긴다)
FASTEST = 30.0             # 1초에 말할 수 있는 글자 수의 상한 (빠른 한국어가 10자, 영어가 20자 안팎)


def letters(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def is_loop(text: str) -> bool:
    """글의 절반 넘게가 짧은 말 하나의 되풀이인가."""
    plain = letters(text)
    for match in re.finditer(r"(.{1,30}?)\1{%d,}" % (REPEATS - 1), plain):
        if len(match.group(0)) >= max(8, len(plain) * 0.5):
            return True
    return False


def believable(line: Line) -> bool:
    plain = letters(line.text)
    if not plain or is_loop(line.text):
        return False
    return len(plain) < 20 or len(plain) <= FASTEST * max(line.end - line.start, 0.1)


def trusted(lines: list[Line], before: list[str] = []) -> list[Line]:      # noqa: B006  (읽기만 한다)
    """믿을 만한 문장만. `before`: 바로 앞 문장들의 글. 같은 긴 문장이 잇달아 나오면 처음 것만 남긴다."""
    out, last = [], letters(before[-1]) if before else ""
    for line in lines:
        plain = letters(line.text)
        if believable(line) and not (len(plain) >= 8 and plain == last):
            out.append(line)
        last = plain
    return out
