"""음성·영상: ffmpeg로 디코딩하고 ffprobe로 잰다. 원본 Platform/Portable/Media+Portable.swift와 MediaExtractors.swift를 옮겼다.

- 음성: 16 kHz mono로 풀어 30초 창을 25초 간격으로 WAV로 쓴다(모델은 한 입력에서 30초 넘는 소리를 버린다). 거의 무음인
  창(RMS ≤ 0.003, 약 −50 dBFS)은 건너뛰고, 마지막 꼬리는 2초 이상 새 소리가 있을 때만(첫 창은 짧아도 읽는다). 한 번에 한 창만 메모리에 둔다.
- 영상: 3초마다 프레임 하나(긴 영상은 최대 1,200장이 되게 간격을 늘림), 긴 변 1024px. 앞 프레임과 같은 장면이면 버린다(new_scene).
  남은 프레임은 다음 프레임까지의 구간을 대표한다.
- 시각: 그림을 세어 짐작하지 않고 그림마다 ffmpeg가 알려 준 것을 쓴다. 0은 파일의 시작(그림과 소리 가운데 먼저 나오는 것)이고 미리보기의 재생기도
  그렇게 센다. 영상 중간에 색 정보, 크기, 픽셀 형식이 바뀌면 ffmpeg는 필터를 처음부터 다시 시작해, 필터가 쥐고 있던 그림을 잃고 다른 그림을 더 내보낸다.
  그래서 다시 시작하지 않게 한다(STEADY, _fit).
ffmpeg는 $NOSEOUT_FFMPEG, 앱이 받은 것(parts.py), vendor/ffmpeg의 다른 버전, PATH 순으로 찾는다. 사용자 파일은 읽기만 한다.
아래 함수의 `source`는 경로이거나 `original.Original`이다. 색인과 받아쓰기는 Original을 주고, ffmpeg에는 이름이 아니라 연 파일이 넘어간다.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
from PIL import Image

from . import parts, programs, rules
from .engine import _ServerJob
from .extractors import ExtractError, Stopped
from .original import Original

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_RATE = 16_000
AUDIO_WINDOW = 30.0
AUDIO_HOP = 25.0
MIN_TAIL = 2.0
SILENCE_RMS = 0.003
SECTION = 600.0            # 긴 소리를 한 번에 푸는 길이(초)
FRAME_INTERVAL = 3.0
ENDING = 3.0               # 영상 끝의 이만큼은 초당 ENDING_RATE장씩 한 번 더 본다
ENDING_RATE = 2
FRAME_PIXELS = 1024
MAX_FRAMES = 1200
BLANK = 24                 # 가장 밝은 곳과 어두운 곳의 차이가 이보다 작으면 빈 화면이다
HASH_BITS_SAME = 4
GRID = (320, 180)          # 장면을 잘게 견줄 때의 크기. 8픽셀 칸이 40×22개다
SHARE_CHANGED = 0.04       # 같은 틀의 슬라이드: 칸이 이만큼 넘게 달라졌고,
SHARE_STILL = 0.01         # 1초 사이에 이보다 적게 달라졌으면 멈춰 있는 화면이다
SHARE_MOVING = 1.5         # 바로 앞뒤 장면 사이에서 늘 움직이는 칸(강사 얼굴, 자막)의 이 배를 넘으면 새 장면이다
log = logging.getLogger("noseout")
_job: _ServerJob | None = None      # 이 앱이 띄운 ffmpeg·ffprobe를 묶는 Windows 작업 개체
_job_lock = threading.Lock()
_recent_tools: set[str] = set()     # 연 파일을 받을 수 있다고 확인한 것
_old_tools: set[str] = set()        # 마지막으로 실행해 보니 그러지 못한 것
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# 시간 제한. 전체 시간으로 자르면 긴 정상 영상이 실패하므로 "새 결과가 나오지 않는 시간"으로 자른다: 길어도 나아가고 있으면 끝까지 읽는다.
# - ffprobe는 파일 앞부분과 목차만 읽어 보통 1초 안에 끝난다. 2분은 잠든 디스크와 느린 네트워크 폴더까지 본 값이다.
# - ffmpeg 소리는 2초 분량마다 결과가 나온다. 5분은 소리가 드문드문 든 큰 파일을 읽어 넘기는 시간까지 본 값이다.
# - ffmpeg 장면은 영상 `step`초마다 한 장이라, 디코딩이 느린 만큼 간격이 벌어진다. 가장 무거운 축인 AV1 4K 60fps를 x64 변환으로
#   도는 4코어 가상머신에서 풀 때 실시간보다 23배 느렸다(2026-12-31 측정). 그 다섯 배인 120배까지 정상으로 본다.
PROBE_SECONDS = 120.0
STALL_SECONDS = 300.0
SLOWEST_DECODING = 120.0
SCAN_STALL_SECONDS = 20.0      # 캡처와 견줄 장면: 사용자가 기다리는 중이라 이보다 오래 새 장면이 없으면 그 영상은 그만둔다
STEADY = ["-reinit_filter", "0"]      # 읽을 것의 앞에 둔다. 달라진 그림은 scale이 맞춰 받는다
MILLISECONDS = ["-enc_time_base", "1:1000"]     # 그림의 시각을 받는 단위. 주지 않으면 초당 프레임 수로 반올림한다
_TICK = 0.2      # 중지와 진행을 확인하는 간격
# 내용의 머리가 깨져 알아볼 수 없을 때 ffmpeg는 확장자를 보고 형식을 정한다. 연 파일을 넘기면 이름을 모르므로 그때만 우리가 알려 준다.
DEMUXERS = {"mp3": "mp3", "aac": "aac", "flac": "flac", "ogg": "ogg", "oga": "ogg", "opus": "ogg", "amr": "amr",
            "mpg": "mpeg", "mpeg": "mpeg"}


@dataclass
class Piece:
    path: str
    start: float
    end: float


def chosen() -> tuple[str, Path] | None:
    """사용자가 환경 변수로 정한 FFmpeg 폴더 (변수 이름, 폴더). 다른 것보다 먼저 쓴다."""
    # 옛 이름 DIGUPWIN_FFMPEG도 받는다(2026-10-15 NoseOut 이름 통일 전 설정 호환)
    return next(((name, Path(os.environ[name])) for name in ("NOSEOUT_FFMPEG", "DIGUPWIN_FFMPEG") if os.environ.get(name)), None)


def find(tool: str) -> str | None:
    own = chosen()
    folders = [own[1]] if own else []
    received = parts.PARTS["ffmpeg"].home(ROOT) / "bin"
    folders += [received, *sorted(f for f in (ROOT / "vendor" / "ffmpeg").glob("*/bin") if f != received)]
    for folder in folders:
        candidate = folder / f"{tool}.exe"
        if parts.program(tool, ROOT) is not None if folder == received else candidate.exists():
            return str(candidate)
    return programs.find(tool)


def ready(tool: str) -> str | None:
    """실행하기 바로 전에 찾는다. 앱이 받은 파일은 내용까지 확인한다(앱을 켠 뒤 처음 한 번, 0.1~0.4초). 화면 스레드에서는 find를 쓴다."""
    refused = None
    while (path := find(tool)) and path != refused:
        if parts.trusted(path, ROOT):
            return path
        log.warning("the received %s is not the expected file and was not started", tool)
        refused = path
    return None


def _tool(name: str) -> str:
    path = ready(name)
    if not path:
        raise ExtractError(f"{name} {parts.BUSY_TOOL if find(name) and parts.busy(parts.PARTS['ffmpeg'], ROOT) else parts.NO_TOOL}")
    return path


def _takes_open_files(tool: str) -> bool:
    """연 파일을 표준 입력으로 받아 앞뒤로 옮겨 다니며 읽을 수 있는가 (fd 프로토콜, FFmpeg 6.0부터)."""
    if tool not in _recent_tools:
        try:
            done = subprocess.run([tool, "-v", "error", "-protocols"], stdin=subprocess.DEVNULL, capture_output=True,
                                  timeout=60, creationflags=_NO_WINDOW)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if b"fd" in done.stdout.split():
            _recent_tools.add(tool)
            _old_tools.discard(tool)
        elif done.returncode == 0:
            _old_tools.add(tool)
    return tool in _recent_tools


def usable() -> bool:
    """영상과 녹음을 색인할 도구가 있는가. 앱이 받은 파일은 내용까지 확인한 뒤에만 실행해 본다."""
    return all(path and _takes_open_files(path) for path in map(ready, ("ffmpeg", "ffprobe")))


def too_old() -> bool:
    """지금 쓰게 될 도구가 오래되어 영상과 녹음을 읽지 못하는가. 프로그램을 띄우지 않고 앞서 확인한 것만 보므로 화면 스레드에서 불러도 된다."""
    return any(find(tool) in _old_tools for tool in ("ffmpeg", "ffprobe"))


def _own_job() -> _ServerJob | None:
    """앱이 비정상으로 끝나면 Windows가 ffmpeg·ffprobe도 끝내게 하는 작업 개체. 출력을 읽던 앱이 없어지면 ffmpeg는 다음 장면을 쓸 때 스스로
    끝나지만, 오래 쓸 것이 없거나(긴 구간을 푸는 중) 파일로 쓰는 중이면 끝까지 남아 돌았다. 프로그램을 띄우기 전에 만들어 둔다."""
    global _job
    with _job_lock:
        if _job is None and os.name == "nt":
            try:
                _job = _ServerJob()
            except OSError:
                log.warning("could not create a job for media tools", exc_info=True)
        return _job


class _Tool:
    """ffmpeg·ffprobe 하나. 지켜보는 스레드가 '중지'를 눌렀거나 `limit`초 동안 `progress()`가 그대로면 강제로 끝낸다(출력을 읽던 쪽은
    파일 끝을 만나 풀려난다). with를 벗어나면 어떤 경우에도 프로세스가 남지 않는다.
    `source`가 Original이면 지금 열어 확인한 그 파일을 표준 입력으로 물려준다. 프로세스가 뜨면 이쪽은 바로 닫는다."""

    def __init__(self, args: list[str], limit: float, should_stop: Callable[[], bool],
                 progress: Callable[[], object] = lambda: None, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                 source: str | Original | None = None):
        self.name = Path(args[0]).stem
        self.limit, self.should_stop, self.progress = limit, should_stop, progress
        self.ended_by: str | None = None         # None | "stop" | "stall"
        self._done = threading.Event()
        job = _own_job()
        flags = _NO_WINDOW | (job.PAUSED if job is not None else 0)
        if isinstance(source, Original):
            if not _takes_open_files(args[0]):
                raise ExtractError(f"{self.name} {parts.OLD_TOOL}")
            self.process = None
            try:
                with source.open() as file:
                    self.process = subprocess.Popen(args, stdout=stdout, stderr=stderr, stdin=file, creationflags=flags)
            except BaseException:            # 띄우는 사이에 파일이 바뀌었다: 돌기 전이라 두면 멈춘 채로 영영 남는다
                if self.process is not None:
                    self._end()
                raise
        else:
            self.process = subprocess.Popen(args, stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL,
                                            creationflags=flags)
        try:
            if job is not None and not job.assign(self.process, must=False):      # 묶을 수 없는 환경: 하던 일은 그대로 한다
                log.warning("could not tie a media tool to the app")
        except OSError:           # 돌게 하지 못했다: 멈춘 채로 기다리지 않는다
            log.warning("could not let a media tool run", exc_info=True)
            self.process.kill()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self._thread.start()

    def _watch(self) -> None:
        idle, before, seen = 0.0, time.monotonic(), self.progress()
        while not self._done.wait(_TICK):
            now, current = time.monotonic(), self.progress()
            # 절전에서 깨어나면 시계가 몇 시간을 건너뛴다. 한 번에 1초까지만 세어 그 시간을 멈춘 것으로 보지 않는다.
            idle = 0.0 if current != seen else idle + min(now - before, 1.0)
            before, seen = now, current
            if self.should_stop() or idle > self.limit:
                self.ended_by = "stop" if self.should_stop() else "stall"
                self.process.kill()
                return

    def finish(self) -> int:
        """끝나기를 기다려 종료 코드를 준다. 중지였으면 Stopped, 멈춰서 끝냈으면 ExtractError."""
        code = self.process.wait()
        self._done.set()
        self._thread.join()
        if self.ended_by == "stop":
            raise Stopped
        if self.ended_by == "stall":
            raise ExtractError(f"{self.name} made no progress for {self.limit:.0f} s")
        return code

    def __enter__(self) -> "_Tool":
        return self

    def __exit__(self, *exc) -> None:
        self._done.set()
        self._end()
        self._thread.join()

    def _end(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        for stream in (self.process.stdout, self.process.stderr):
            if stream:
                stream.close()
        self.process.wait()


def _never() -> bool:
    return False


def _input(source: str | Original) -> list[str]:
    """읽을 것을 가리키는 인자. Original이면 이름 대신 표준 입력으로 물려준 파일이다."""
    if isinstance(source, str):
        return ["-i", source]
    return [*(["-f", source.demuxer] if source.demuxer else []), "-i", "fd:"]


def probe(source: str | Original, should_stop: Callable[[], bool] = _never) -> tuple[float, bool, bool]:
    """(길이 초, 소리 있음, 영상 있음). 표지 그림은 영상으로 치지 않는다. 표지와 진짜 영상이 함께 든 파일은 영상이다(ffmpeg도 표지가 아닌 것을 고른다)."""
    with _Tool([_tool("ffprobe"), "-v", "error", "-show_entries",
                "format=duration:stream=codec_type:stream_disposition=attached_pic",
                "-of", "default=noprint_wrappers=1", *_input(source)],
               PROBE_SECONDS, should_stop, stderr=subprocess.PIPE, source=source) as tool:
        # ffprobe는 경로를 UTF-8로 쓴다. 한국어 Windows의 기본 인코딩(cp949)으로 읽으면 한글 경로의 오류 문구를 잃는다.
        output, problem = (data.decode("utf-8", "replace") for data in tool.process.communicate())
        code = tool.finish()
    if code != 0 and isinstance(source, Original):
        name = os.path.basename(source.path)
        if source.demuxer is None and rules.extension(name) in DEMUXERS:
            source.demuxer = DEMUXERS[rules.extension(name)]
            return probe(source, should_stop)
        problem = problem.replace("fd::", f"{name}:")
    if code != 0:
        raise ExtractError(f"unreadable media: {problem.strip()[:200]}")
    duration, audio, videos = 0.0, False, 0
    for line in output.splitlines():
        key, _, value = line.partition("=")
        if key == "duration":
            try:
                duration = float(value)
            except ValueError:
                pass
        elif key == "codec_type":
            audio |= value == "audio"
            videos += value == "video"
        elif key == "DISPOSITION:attached_pic" and value == "1":
            videos -= 1
    return (duration if np.isfinite(duration) and duration > 0 else 0.0), audio, videos > 0


def sound(source: str | Original, duration: float, start: float = 0.0,
          should_stop: Callable[[], bool] = _never) -> Iterator[np.ndarray]:
    """`start`초부터 끝까지의 소리(16 kHz 모노 int16)를 SECTION초씩 준다. `duration`은 probe가 알려 준 길이(모르면 0).

    받은 쪽이 한 덩어리를 처리하는 동안 ffmpeg는 이미 끝나 있다: 한 시간짜리 녹음을 몇 분 동안 받아쓰는 사이에도 그 파일을 옮기거나
    지울 수 있고, 메모리에는 한 덩어리(약 19 MB)만 있다. 덩어리마다 그 자리로 옮겨 가 푼다. MP3·M4A·OGG·WMA 등 18가지로 재어 보니
    옮겨 간 자리는 처음부터 푼 것과 0.1초 안에서 같았다(2027-01-01).

    옮겨 가지 못하는 파일(길이를 모름, 목차가 깨짐)과 앞 10초와 똑같은 소리가 되풀이되는 파일은 _stream으로 한 번에 이어서 푼다. 그때는 받은 쪽이
    처리하는 동안에도 ffmpeg가 끝까지 파일을 열어 두므로, 새 파일로 통째로 바꿔 넣는 저장이 그동안 막힌다."""
    if duration <= 0:
        yield from _stream(source, start, should_stop)    # 길이를 모르는 파일은 끝도 모른다: 한 번에 이어서 푼다
        return
    full = int(SECTION * SAMPLE_RATE)
    at, empty = start, 0
    head = _decode(source, 0.0, 10.0, should_stop) if start > 0 else None
    while True:
        samples = _decode(source, at, SECTION, should_stop)
        if head is None:
            head = samples[:10 * SAMPLE_RATE]
        elif rms(head) > SILENCE_RMS and np.array_equal(samples[:len(head)], head):
            # 옮겨 가지 못해 처음부터 다시 나왔다(목차가 깨진 파일): 이어서 풀며 앞부분을 버린다
            yield from _stream(source, at, should_stop)
            return
        if len(samples) < full:
            empty = 0 if len(samples) else empty + 1
            if at + SECTION >= duration or empty == 2:
                if len(samples):
                    yield samples
                return
            samples = np.concatenate([samples, np.zeros(full - len(samples), np.int16)])     # 소리가 비어 있는 자리
        yield samples
        at += SECTION


def _pcm(source: str | Original, seek: list[str], length: list[str]) -> list[str]:
    # aresample: 늦게 시작하는 소리의 앞과 소리가 없는 가운데를 그 길이만큼 조용하게 채운다. 없으면 뒤의 소리가 그만큼 당겨져 시각이 이르게 나온다.
    # 빈 곳이 없는 소리는 한 표본도 달라지지 않는다
    return [_tool("ffmpeg"), "-v", "error", "-nostdin", *seek, *_input(source), "-vn", "-af", "aresample=async=1:first_pts=0",
            "-ac", "1", "-ar", str(SAMPLE_RATE), *length, "-f", "s16le", "-"]


def _decode(source: str | Original, at: float, seconds: float, should_stop: Callable[[], bool]) -> np.ndarray:
    data = bytearray()
    with _Tool(_pcm(source, ["-ss", f"{at:.3f}"] if at > 0 else [], ["-t", f"{seconds:.3f}"]), STALL_SECONDS, should_stop,
               progress=lambda: len(data), source=source) as tool:
        while chunk := tool.process.stdout.read(1 << 16):
            data += chunk
        code = tool.finish()
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on audio")
    return np.frombuffer(bytes(data[: len(data) // 2 * 2]), "<i2")


def _stream(source: str | Original, start: float, should_stop: Callable[[], bool]) -> Iterator[np.ndarray]:
    size, skip = int(SECTION * SAMPLE_RATE) * 2, int(start * SAMPLE_RATE) * 2
    data, received, reading = bytearray(), 0, True
    # 받은 쪽이 앞 덩어리를 처리하는 동안은 ffmpeg가 기다리는 것이지 멈춘 것이 아니다
    with _Tool(_pcm(source, [], []), STALL_SECONDS, should_stop,
               progress=lambda: received if reading else time.monotonic(), source=source) as tool:
        while chunk := tool.process.stdout.read(1 << 16):
            received += len(chunk)
            data += chunk
            if skip:
                dropped = min(skip, len(data))
                del data[:dropped]
                skip -= dropped
            while len(data) >= size:
                reading = False
                yield np.frombuffer(bytes(data[:size]), "<i2")
                reading = True
                del data[:size]
        code = tool.finish()
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on audio")
    if len(data) >= 2:
        yield np.frombuffer(bytes(data[: len(data) // 2 * 2]), "<i2")


def audio_windows(source: str | Original, folder: Path, duration: float, window: float = AUDIO_WINDOW, hop: float = AUDIO_HOP,
                  should_stop: Callable[[], bool] = _never) -> Iterator[Piece]:
    """소리가 있는 창을 WAV로 하나씩 준다. 다음 창을 달라고 하면 앞 창의 WAV는 지운다: 긴 녹음의 소리를 한꺼번에 디스크에 쓰지 않는다
    (한 시간이면 약 140 MB였다)."""
    window_n, hop_n = int(window * SAMPLE_RATE), int(hop * SAMPLE_RATE)
    buffer = np.zeros(0, np.int16)
    offset = 0

    def pieces(samples: np.ndarray) -> Iterator[Piece]:
        if rms(samples) <= SILENCE_RMS:
            return
        out = folder / f"{uuid.uuid4().hex}.wav"
        try:
            write_wav(samples, out)
            yield Piece(str(out), offset / SAMPLE_RATE, (offset + len(samples)) / SAMPLE_RATE)
        finally:
            out.unlink(missing_ok=True)

    for section in sound(source, duration, should_stop=should_stop):
        buffer = np.concatenate([buffer, section])
        while len(buffer) >= window_n:
            yield from pieces(buffer[:window_n])
            buffer = buffer[hop_n:]
            offset += hop_n
    covered = 0 if offset == 0 else window_n - hop_n   # 앞 창과 겹치는 부분
    if len(buffer) - covered >= (int(MIN_TAIL * SAMPLE_RATE) if offset else 1):     # 통째로 짧은 소리는 꼬리가 아니다
        yield from pieces(buffer)


def video_length(source: str | Original, should_stop: Callable[[], bool] = _never) -> float:
    """길이가 적혀 있지 않은 영상(브라우저에서 녹화한 WebM 등)의 길이: 그림과 소리 가운데 늦게 끝나는 쪽까지. 풀지 않고 처음부터 끝까지 넘겨 보며 잰다."""
    received, first, last = 0, None, 0.0
    totals: dict[bytes, float] = {}       # 시각이 없는 것(압축한 그림만 이어 붙인 것)은 장마다의 길이를 더한다
    with _Tool([_tool("ffprobe"), "-v", "error", "-show_entries", "packet=codec_type,stream_index,pts_time,duration_time",
                "-of", "csv=p=0", *_input(source)], STALL_SECONDS, should_stop, progress=lambda: received, source=source) as tool:
        for line in tool.process.stdout:
            received += 1
            kind, stream, *times = (*line.strip().split(b","), b"", b"", b"")[:4]
            if kind not in (b"video", b"audio"):
                continue
            at, length = (float(value) if re.fullmatch(rb"-?[\d.]+", value) else None for value in times)
            if at is None:
                totals[stream] = totals.get(stream, 0.0) + (length or 0.0)
            else:
                first = at if first is None else min(first, at)
                last = max(last, at + (length or 0.0))
        tool.finish()
    return max(last - (first or 0.0), *totals.values(), 0.0)


def changes_midway(source: str | Original, should_stop: Callable[[], bool] = _never) -> bool:
    """영상 중간에 그림의 크기, 픽셀 형식, 색 정보가 바뀌는가. 전에는 그런 영상의 시각이 어긋났다. 키프레임만 풀어 보고, 바뀐 곳을 찾으면 바로 그친다:
    1080p 한 시간에 3초쯤이다(장면을 모두 뽑으면 25초. Ryzen 7 7800X3D)."""
    received, first = 0, None
    with _Tool([_tool("ffprobe"), "-v", "error", "-threads", "1", "-skip_frame", "nokey", "-select_streams", "V:0", "-show_entries",
                "frame=width,height,pix_fmt,color_range,color_space", "-of", "csv=p=0", *_input(source)],
               STALL_SECONDS, should_stop, progress=lambda: received, source=source) as tool:
        for line in tool.process.stdout:
            received += 1
            look = line.strip().rstrip(b",")          # 덧붙은 정보가 있는 그림은 쉼표가 하나 더 나온다
            first = first or look
            if look and look != first:
                return True
        tool.finish()
    return False


def _fit(side: int) -> str:
    """긴 변을 `side`로. 계산은 처음 한 번만 해서, 중간에 크기나 방향이 바뀐 그림도 첫 그림의 크기로 나온다(받는 쪽은 크기가 바뀌는 것을 받지 못한다)."""
    return f"scale=w=min({side}\\,round({side}*iw/ih)):h=min({side}\\,round({side}*ih/iw)):eval=init"


def keyframes(source: str | Original, folder: Path, interval: float = FRAME_INTERVAL,
              should_stop: Callable[[], bool] = _never) -> tuple[list[Piece], float, bool]:
    """(프레임 JPEG 조각들, 길이 초, 소리 있음)."""
    duration, has_audio, has_video = probe(source, should_stop)
    if not has_video:
        return [], duration, has_audio
    duration = duration or video_length(source, should_stop)
    if duration <= 0:
        return [], duration, has_audio
    step = max(interval, duration / MAX_FRAMES)
    first = min(0.5, duration / 2)
    prefix = f"frame-{uuid.uuid4().hex}-"
    ending = f"end-{prefix}"
    size = _fit(FRAME_PIXELS)

    def progress() -> int:
        """지금까지 나온 장면 수."""
        with os.scandir(folder) as entries:
            return sum(entry.name.startswith(prefix) for entry in entries)

    def extract(seek: list[str], whats: dict[str, list[str]]) -> int:
        # 출력 쪽 -threads 1: 여러 스레드로 JPEG을 만들면 스레드 수만큼 모은 뒤에야 첫 장이 나와 진행이 보이지 않는다. 그림은 같다.
        # -frame_pts: 파일 이름의 수가 몇 번째인지가 아니라 그 그림의 시각이다(칸의 번호, MILLISECONDS를 주면 밀리초). passthrough: 그 시각을 고치지 않는다
        outs = [[*what, "-q:v", "3", "-threads", "1", "-fps_mode", "passthrough", "-f", "image2", "-frame_pts", "1", str(folder / f"{name}%06d.jpg")]
                for name, what in whats.items()]
        with _Tool([_tool("ffmpeg"), "-v", "error", "-nostdin", *STEADY, *seek, *_input(source), *(part for out in outs for part in ("-an", *out))],
                   max(STALL_SECONDS, step * SLOWEST_DECODING), should_stop, progress, stdout=subprocess.DEVNULL, source=source) as tool:
            return tool.finish()

    def timed(name: str) -> list[tuple[int, Path]]:
        """(이름에 적힌 시각, 그림)을 시각 순으로."""
        return sorted((int(path.stem[len(name):]), path) for path in folder.glob(f"{name}*.jpg"))

    # fps 필터의 n번째 칸에는 (n + 0.5) * step에 보이던 그림이 나온다(searcher.shown_at). 그림이 소리보다 늦게 시작하면 그 앞의 칸은 없다.
    # -noaccurate_seek: `first`에 보이던 그림이 그보다 먼저 나온 것이어도(몇 초에 한 장인 영상) 그것을 받는다.
    # 마지막 ENDING초는 한 번 푸는 김에 촘촘히 따로 받는다(_last_scene)
    tail = duration - first - ENDING
    ends = {ending: ["-vf", f"fps={ENDING_RATE}:eof_action=pass,select=between(t\\,{tail:.3f}\\,{tail + ENDING + 1:.3f}),{size}"]} if tail > 0 else {}
    usual, begin = {prefix: ["-vf", f"fps={1 / step},{size}"]}, ["-noaccurate_seek", "-ss", str(first)]
    code = extract(begin, {**ends, **usual})
    if code != 0 and ends and progress() and not any(folder.glob(f"{ending}*.jpg")):
        code = extract(begin, usual)      # 소리보다 먼저 끝나는 그림: 마지막 몇 초에는 받을 것이 없어 ffmpeg가 오류로 끝난다
    taken = [(first + slot * step, path) for slot, path in timed(prefix)]
    if not taken:                # 간격의 반보다 짧은 영상에서는 한 장도 나오지 않는다: 그 자리의 한 장, 그것도 없으면(한 장짜리) 맨 처음 것
        for at in (first, 0.0):
            once = extract(["-ss", str(at)] if at else [], {prefix: ["-frames:v", "1", "-vf", size, *MILLISECONDS]})
            if once == 0 and (taken := [(at + milliseconds / 1000, path) for milliseconds, path in timed(prefix)]):
                code = 0
                break
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on video frames")
    longer = bool(taken) and taken[-1][0] > duration
    if longer:                   # 적힌 길이보다 뒤에도 그림이 있다(그대로 이어 붙인 TS 등). 끝이라고 보고 받은 것은 끝이 아니다
        duration = taken[-1][0] + step / 2
    frames: list[Piece] = []
    looks: list[tuple] = []          # 남긴 장면마다 견줄 것
    before = None
    after = look(taken[0][1]) if taken else None
    for index, (at, frame) in enumerate(taken):
        if should_stop():
            raise Stopped
        current, after = after, look(taken[index + 1][1]) if index + 1 < len(taken) else None
        if looks and not new_scene(current, looks[-1], [near for near in (before, after) if near is not None]):
            frame.unlink()
        else:
            looks.append(current)
            frames.append(Piece(str(frame), at, max(at, duration)))
        before = current
    ends = timed(ending)
    # 마지막 ENDING초에 걸친 장면들과 견준다: 끝이 검게 바뀌었으면 그 앞의 화면도 이미 장면으로 있다
    until = [piece.start for piece in frames[1:]] + [duration]
    lately = [seen for seen, end in zip(looks, until, strict=True) if end + step / 2 > first + tail]
    last = _last_scene(lately, [look(path) for _, path in ends]) if looks and not longer else None
    if last is not None:
        slot, path = ends[last]
        shown = first + (slot + 0.5) / ENDING_RATE        # 그 그림이 마지막으로 보인 때
        frames.append(Piece(str(path), min(max(shown, frames[-1].start + 0.1), duration - 0.1), duration))
    for number, (_, path) in enumerate(ends):
        if number != last:
            path.unlink()
    for a, b in zip(frames, frames[1:]):
        a.end = b.start
    return frames, duration, has_audio


def look(path: Path) -> tuple[int, np.ndarray]:
    """장면을 견줄 때 쓰는 것: 8×8 평균 해시와 작은 회색 그림."""
    with Image.open(path) as image:
        gray = image.convert("L")
    return _hash(gray), np.asarray(gray.resize(GRID, Image.Resampling.BOX), np.int16)


def new_scene(current: tuple, kept: tuple, near: list[tuple]) -> bool:
    """`kept`(마지막으로 남긴 장면)와 다른 장면인가. 전체의 밝고 어두운 모양이 다르면 그렇다. 모양이 같아도 글이나 그림이 바뀌어 그대로 머물면
    (같은 틀의 슬라이드) 새 장면이다. 늘 움직이는 것은 세지 않는다: 말하는 사람을 찍은 영상에서 3초마다 장면이 생기면 색인만 커진다."""
    if (current[0] ^ kept[0]).bit_count() > HASH_BITS_SAME:
        return True
    changed = _share_changed(current[1], kept[1])
    return changed >= SHARE_CHANGED and changed >= SHARE_MOVING * min((_share_changed(current[1], other[1]) for other in near), default=0.0)


def _last_scene(lately: list[tuple], ends: list[tuple]) -> int | None:
    """마지막 몇 초에만 나온 화면(끝 쪽, 연락처)이 `ends`(초당 ENDING_RATE장)에 있으면 그 번호. `lately`: 그 무렵에 이미 있는 장면들. 3초마다 보아서는 한 번만 걸리거나 아예 걸리지
    않아 늘 움직이는 것과 구별할 수 없다. 1초 동안 멈춰 있을 때만 장면으로 본다. 아무것도 없는 화면(검게 끝남)은 아니다."""
    for number, current in enumerate(ends):
        after = ends[number + 1:number + 1 + ENDING_RATE]
        # 한 장뿐이면 그 뒤로 그림이 오지 않는 영상(화면이 바뀔 때만 적는 녹화)이라 멈춰 있는 것이다
        still = len(ends) == 1 or len(after) == ENDING_RATE and not any(
            new_scene(other, current, []) or _share_changed(other[1], current[1]) >= SHARE_STILL for other in after)
        if still and int(current[1].max()) - int(current[1].min()) >= BLANK and all(new_scene(current, kept, []) for kept in lately):
            return number
    return None


def _share_changed(a: np.ndarray, b: np.ndarray) -> float:
    """달라진 칸의 비율. 압축 때문에 흔들린 밝기는 같은 것으로 본다."""
    columns, rows = GRID[0] // 8, GRID[1] // 8
    off = np.abs(a[:rows * 8] - b[:rows * 8]).reshape(rows, 8, columns, 8).mean((1, 3))
    return float((off > 8).mean())


def average_hash(path: Path) -> int:
    """8×8 평균 해시: 칸의 회색값이 전체 평균보다 밝으면 1 (원본 RGBImage.averageHash)."""
    with Image.open(path) as image:
        return _hash(image.convert("L"))


def _hash(gray: Image.Image) -> int:
    small = np.asarray(gray.resize((8, 8), Image.Resampling.BOX), np.float64)
    return int("".join("1" if bright else "0" for bright in (small > small.mean()).flatten()), 2)


def rms(samples: np.ndarray) -> float:
    if len(samples) == 0:
        return 0.0
    values = samples.astype(np.float64) / 32768
    return float(np.sqrt(np.mean(values * values)))


def write_wav(samples: np.ndarray, path: Path) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(samples.astype("<i2").tobytes())


def scan(path: str, start: float, length: float, step: float, side: int, keys_only: bool,
         should_stop: Callable[[], bool] = _never) -> Iterator[tuple[float, np.ndarray, np.ndarray]]:
    """`start`초부터 `length`초 동안 `step`초마다의 장면을 (시각, 긴 변이 `side`인 회색 그림, 가로세로를 4분의 1로 줄인 색 그림)으로 준다. 디스크에 쓰지 않는다.
    시각은 그 그림이 나온 때다. `step`초보다 오래 멈춘 화면은 한 번만 나온다.

    `keys_only`: 앞 장면을 풀지 않아도 되는 장면(키프레임)만 푼다. 훨씬 빠르지만 그 사이에만 나온 장면은 나오지 않는다."""
    # 회색 그림 아래에 높이만 줄인 색 그림을 붙여 한 장으로 받는다. -t 대신 trim: 앞의 키프레임부터 받으면 -t는 그만큼 일찍 끝난다
    # 간격의 가운데를 지날 때마다 하나씩 고른다(처음 것과 함께): 쪽이 정각에 바뀌는 영상에서 막 바뀐 그림은 압축이 거칠다
    slot = f"floor({{}}/{step:.3f}+0.5)".format
    picks = (f"trim=end={length:.3f},select=isnan(prev_selected_t)+gt({slot('t')}\\,{slot('prev_selected_t')}),split[a][b];"
             f"[a]{_fit(side)},format=gray,format=rgb24[gray];[b]{_fit(side)},pad=iw:ceil(ih/4)*4,scale=iw:ih/4:flags=area,format=rgb24[color];[gray][color]vstack")
    data, received = bytearray(), 0
    # -noaccurate_seek: `start`에 보이던 키프레임부터 받는다. 그 시각은 `start`보다 앞이다. 처음부터면 옮기지 않는다: 첫 그림에 시각이 없는 AVI는
    # 0으로 옮겨도 첫 키프레임을 지나친다
    # -stats_enc_pre: 그림마다 그 시각을 표준 오류로 먼저 내보낸다. 섞이지 않게 다른 말은 하지 않게 한다(-v quiet)
    args = [_tool("ffmpeg"), "-v", "quiet", "-nostdin", "-threads", "1" if keys_only else "2", *STEADY,
            *(["-skip_frame", "nokey", "-noaccurate_seek"] if keys_only else []), *(["-ss", f"{start:.3f}"] if start else []), "-i", path, "-an", "-vf", picks,
            "-fps_mode", "passthrough", *MILLISECONDS, "-stats_enc_pre", "pipe:2", "-stats_enc_pre_fmt", "{t}", "-f", "image2pipe", "-c:v", "ppm", "-"]
    with _Tool(args, SCAN_STALL_SECONDS, should_stop, progress=lambda: received, stderr=subprocess.PIPE) as tool:
        while chunk := tool.process.stdout.read(1 << 18):
            received += len(chunk)
            data += chunk
            while (picture := _ppm(data)) is not None:
                at = start + float(tool.process.stderr.readline())
                height = len(picture) * 4 // 5             # 전체 = 높이 + 높이/4(올림)
                yield max(at, 0.0), picture[:height, :, 0].copy(), np.asarray(Image.fromarray(picture[height:]).reduce((4, 1)))
        tool.finish()


def _ppm(data: bytearray) -> np.ndarray | None:
    """맨 앞의 PPM 한 장을 떼어 준다. 아직 다 오지 않았으면 None."""
    head = bytes(data[:40]).split(b"\n", 3)          # P6 / 너비 높이 / 255 / 픽셀
    if len(head) < 4 or head[0] != b"P6":
        return None
    width, height = map(int, head[1].split())
    begin = sum(len(line) + 1 for line in head[:3])
    end = begin + width * height * 3
    if len(data) < end:
        return None
    picture = np.frombuffer(bytes(memoryview(data)[begin:end]), np.uint8).reshape(height, width, 3)
    del data[:end]
    return picture
