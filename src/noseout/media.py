"""음성·영상: ffmpeg로 디코딩하고 ffprobe로 잰다. 원본 Platform/Portable/Media+Portable.swift와 MediaExtractors.swift를 옮겼다.

- 음성: 16 kHz mono로 풀어 30초 창을 25초 간격으로 WAV로 쓴다(모델은 한 입력에서 30초 넘는 소리를 버린다). 거의 무음인
  창(RMS ≤ 0.003, 약 −50 dBFS)은 건너뛰고, 마지막 꼬리는 2초 이상 새 소리가 있을 때만. 한 번에 한 창만 메모리에 둔다.
- 영상: 3초마다 프레임 하나(긴 영상은 최대 1,200장이 되게 간격을 늘림), 긴 변 1024px. 앞 프레임과 8×8 평균 해시가
  4비트 이내로 같으면 같은 장면으로 보고 버린다. 남은 프레임은 다음 프레임까지의 구간을 대표한다.
ffmpeg는 vendor/ffmpeg/*/bin(프로젝트 안), $NOSEOUT_FFMPEG, PATH 순으로 찾는다. 사용자 파일은 읽기만 한다.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from . import programs
from .extractors import ExtractError, Stopped

ROOT = Path(__file__).resolve().parents[2]
SAMPLE_RATE = 16_000
AUDIO_WINDOW = 30.0
AUDIO_HOP = 25.0
MIN_TAIL = 2.0
SILENCE_RMS = 0.003
FRAME_INTERVAL = 3.0
FRAME_PIXELS = 1024
MAX_FRAMES = 1200
HASH_BITS_SAME = 4
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
# 시간 제한. 전체 시간으로 자르면 긴 정상 영상이 실패하므로 "새 결과가 나오지 않는 시간"으로 자른다: 길어도 나아가고 있으면 끝까지 읽는다.
# - ffprobe는 파일 앞부분과 목차만 읽어 보통 1초 안에 끝난다. 2분은 잠든 디스크와 느린 네트워크 폴더까지 본 값이다.
# - ffmpeg 소리는 2초 분량마다 결과가 나온다. 5분은 소리가 드문드문 든 큰 파일을 읽어 넘기는 시간까지 본 값이다.
# - ffmpeg 장면은 영상 `step`초마다 한 장이라, 디코딩이 느린 만큼 간격이 벌어진다. 가장 무거운 축인 AV1 4K 60fps를 x64 변환으로
#   도는 4코어 가상머신에서 풀 때 실시간보다 23배 느렸다(2026-12-31 측정). 그 다섯 배인 120배까지 정상으로 본다.
PROBE_SECONDS = 120.0
STALL_SECONDS = 300.0
SLOWEST_DECODING = 120.0
_TICK = 0.2      # 중지와 진행을 확인하는 간격


@dataclass
class Piece:
    path: str
    start: float
    end: float


def find(tool: str) -> str | None:
    # 옛 이름 DIGUPWIN_FFMPEG도 받는다(2026-10-15 NoseOut 이름 통일 전 설정 호환)
    chosen = os.environ.get("NOSEOUT_FFMPEG") or os.environ.get("DIGUPWIN_FFMPEG")
    folders = [Path(chosen)] if chosen else []
    folders += sorted((ROOT / "vendor" / "ffmpeg").glob("*/bin"))
    for folder in folders:
        candidate = folder / f"{tool}.exe"
        if candidate.exists():
            return str(candidate)
    return programs.find(tool)


def _tool(name: str) -> str:
    path = find(name)
    if not path:
        raise ExtractError(f"{name} isn't installed (audio and video need it)")
    return path


class _Tool:
    """ffmpeg·ffprobe 하나. 지켜보는 스레드가 '중지'를 눌렀거나 `limit`초 동안 `progress()`가 그대로면 강제로 끝낸다(출력을 읽던 쪽은
    파일 끝을 만나 풀려난다). with를 벗어나면 어떤 경우에도 프로세스가 남지 않는다."""

    def __init__(self, args: list[str], limit: float, should_stop: Callable[[], bool],
                 progress: Callable[[], object] = lambda: None, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL):
        self.name = Path(args[0]).stem
        self.limit, self.should_stop, self.progress = limit, should_stop, progress
        self.ended_by: str | None = None         # None | "stop" | "stall"
        self._done = threading.Event()
        self.process = subprocess.Popen(args, stdout=stdout, stderr=stderr, stdin=subprocess.DEVNULL,
                                        creationflags=_NO_WINDOW)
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
        if self.process.poll() is None:
            self.process.kill()
        for stream in (self.process.stdout, self.process.stderr):
            if stream:
                stream.close()
        self.process.wait()
        self._thread.join()


def _never() -> bool:
    return False


def probe(path: str, should_stop: Callable[[], bool] = _never) -> tuple[float, bool, bool]:
    """(길이 초, 소리 있음, 영상 있음). 그림 한 장짜리 '영상'(앨범 표지)은 영상으로 치지 않는다."""
    with _Tool([_tool("ffprobe"), "-v", "error", "-show_entries",
                "format=duration:stream=codec_type:stream_disposition=attached_pic",
                "-of", "default=noprint_wrappers=1", path],
               PROBE_SECONDS, should_stop, stderr=subprocess.PIPE) as tool:
        # ffprobe는 경로를 UTF-8로 쓴다. 한국어 Windows의 기본 인코딩(cp949)으로 읽으면 한글 경로의 오류 문구를 잃는다.
        output, problem = (data.decode("utf-8", "replace") for data in tool.process.communicate())
        code = tool.finish()
    if code != 0:
        raise ExtractError(f"unreadable media: {problem.strip()[:200]}")
    duration, audio, video, attached = 0.0, False, False, False
    for line in output.splitlines():
        key, _, value = line.partition("=")
        if key == "duration":
            try:
                duration = float(value)
            except ValueError:
                pass
        elif key == "codec_type":
            audio |= value == "audio"
            video |= value == "video"
        elif key == "DISPOSITION:attached_pic" and value == "1":
            attached = True
    return (duration if np.isfinite(duration) and duration > 0 else 0.0), audio, video and not attached


def audio_windows(path: str, folder: Path, window: float = AUDIO_WINDOW, hop: float = AUDIO_HOP,
                  should_stop: Callable[[], bool] = _never) -> tuple[list[Piece], float]:
    """(WAV 조각들, 길이 초). 소리가 없으면 빈 목록."""
    duration, has_audio, _ = probe(path, should_stop)
    if not has_audio:
        return [], duration
    window_n, hop_n = int(window * SAMPLE_RATE), int(hop * SAMPLE_RATE)
    pieces: list[Piece] = []
    buffer = np.zeros(0, np.int16)
    offset = 0
    leftover = b""

    def emit(samples: np.ndarray) -> None:
        if rms(samples) <= SILENCE_RMS:
            return
        out = folder / f"{uuid.uuid4().hex}.wav"
        write_wav(samples, out)
        pieces.append(Piece(str(out), offset / SAMPLE_RATE, (offset + len(samples)) / SAMPLE_RATE))

    received = 0
    with _Tool([_tool("ffmpeg"), "-v", "error", "-nostdin", "-i", path, "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                "-f", "s16le", "-"], STALL_SECONDS, should_stop, progress=lambda: received) as tool:
        while chunk := tool.process.stdout.read(1 << 16):
            received += len(chunk)
            data = leftover + chunk
            usable = len(data) // 2 * 2
            leftover = data[usable:]
            buffer = np.concatenate([buffer, np.frombuffer(data[:usable], "<i2")])
            while len(buffer) >= window_n:
                emit(buffer[:window_n])
                buffer = buffer[hop_n:]
                offset += hop_n
        code = tool.finish()
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on audio")
    covered = 0 if offset == 0 else window_n - hop_n   # 앞 창과 겹치는 부분
    if len(buffer) - covered >= int(MIN_TAIL * SAMPLE_RATE):
        emit(buffer)
    return pieces, duration or (offset + len(buffer)) / SAMPLE_RATE


def keyframes(path: str, folder: Path, interval: float = FRAME_INTERVAL,
              should_stop: Callable[[], bool] = _never) -> tuple[list[Piece], float, bool]:
    """(프레임 JPEG 조각들, 길이 초, 소리 있음)."""
    duration, has_audio, has_video = probe(path, should_stop)
    if duration <= 0 or not has_video:
        return [], duration, has_audio
    step = max(interval, duration / MAX_FRAMES)
    first = min(0.5, duration / 2)
    prefix = f"frame-{uuid.uuid4().hex}-"
    scale = f"fps={1 / step},scale={FRAME_PIXELS}:{FRAME_PIXELS}:force_original_aspect_ratio=decrease"
    written = 0

    def progress() -> int:
        """지금까지 나온 장면 수. 번호가 이어지므로 다음 번호가 있는지만 본다."""
        nonlocal written
        while (folder / f"{prefix}{written + 1:06d}.jpg").exists():
            written += 1
        return written

    # 출력 쪽 -threads 1: 여러 스레드로 JPEG을 만들면 스레드 수만큼 모은 뒤에야 첫 장이 나와 진행이 보이지 않는다. 그림은 같다.
    with _Tool([_tool("ffmpeg"), "-v", "error", "-nostdin", "-ss", str(first), "-i", path, "-an", "-vf", scale,
                "-q:v", "3", "-threads", "1", "-f", "image2", str(folder / f"{prefix}%06d.jpg")],
               max(STALL_SECONDS, step * SLOWEST_DECODING), should_stop, progress, stdout=subprocess.DEVNULL) as tool:
        code = tool.finish()
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on video frames")
    frames: list[Piece] = []
    last_hash = None
    for index, name in enumerate(sorted(p.name for p in folder.glob(f"{prefix}*.jpg"))):
        if should_stop():
            raise Stopped
        frame = folder / name
        current = average_hash(frame)
        if last_hash is not None and bin(current ^ last_hash).count("1") <= HASH_BITS_SAME:
            frame.unlink()
            continue
        last_hash = current
        frames.append(Piece(str(frame), first + index * step, duration))
    for a, b in zip(frames, frames[1:]):
        a.end = b.start
    return frames, duration, has_audio


def average_hash(path: Path) -> int:
    """8×8 평균 해시: 칸의 회색값이 전체 평균보다 밝으면 1 (원본 RGBImage.averageHash)."""
    with Image.open(path) as image:
        gray = np.asarray(image.convert("L").resize((8, 8), Image.Resampling.BOX), np.float64)
    bits = (gray > gray.mean()).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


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
