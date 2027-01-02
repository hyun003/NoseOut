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
import math
import os
import re
import subprocess
import threading
import time
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from queue import SimpleQueue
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
# 소리의 빈 곳: 시각이 이보다 어긋나면 그만큼 비우거나 겹친 것을 버린다(_Told.placed). 그보다 작은 것은 적힌 시각이 거친 것이다(ffmpeg의 aresample=async=1과 같은 값)
OFF, OFF_AT_FIRST = int(0.1 * SAMPLE_RATE), int(0.001 * SAMPLE_RATE)
MOST_EMPTY = 24 * 3600 * SAMPLE_RATE      # 이보다 긴 빈 곳과 1초 넘게 뒤로 간 시각은 잘못 적힌 것이다: 앞의 소리에 그대로 잇는다
EARLY = 0.5      # 그림이나 소리가 적힌 길이보다 이만큼 일찍 그치면 정말 거기까지인지 본다 (_last_at). 파일은 그대로인데 다시 읽는 것이면 늘 본다
JOINED = 10.0    # 그대로 이어 붙일 수 있는 형식(MPEG)에서 시각이 이보다 크게 뛰면 ffmpeg는 이어진 것으로 본다
GUESSED = {"avi", "ogv"}      # 그림마다의 시각이 적혀 있지 않은 형식: ffmpeg와 ffprobe가 짐작한 것이 한 그림까지 다르다
# 깨진 파일이 아니라 디스크나 네트워크에서 읽지 못했다는 말. ffmpeg는 이러고도 0으로 끝난다. Windows는 읽기 오류를 거의 모두 뒤의 둘로 알린다
UNREAD = re.compile(rb"Input/output error|demuxing: (?:Permission denied|Invalid argument)")
_TICK = 0.2      # 중지와 진행을 확인하는 간격
# 내용의 머리가 깨져 알아볼 수 없을 때 ffmpeg는 확장자를 보고 형식을 정한다. 연 파일을 넘기면 이름을 모르므로 그때만 우리가 알려 준다.
DEMUXERS = {"mp3": "mp3", "aac": "aac", "flac": "flac", "ogg": "ogg", "oga": "ogg", "opus": "ogg", "amr": "amr",
            "mpg": "mpeg", "mpeg": "mpeg"}


@dataclass
class Piece:
    path: str
    start: float
    end: float
    canvas: str | None = None      # 중간에 가로세로가 바뀌는 영상의 장면이면 모든 장면을 맞춰 넣은 크기("1024x576")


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
    `source`가 Original이면 지금 열어 확인한 그 파일을 표준 입력으로 물려준다. 프로세스가 뜨면 이쪽은 바로 닫는다.
    `hear`: 표준 오류로 나오는 줄을 받는 함수. 따로 도는 스레드가 부른다: 읽지 않고 두면 그쪽이 차서 프로그램이 멈춘다. 끝나면 빈 것을 한 번 준다."""

    def __init__(self, args: list[str], limit: float, should_stop: Callable[[], bool],
                 progress: Callable[[], object] = lambda: None, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                 source: str | Original | None = None, hear: Callable[[bytes], None] | None = None):
        self.name = Path(args[0]).stem
        stderr = subprocess.PIPE if hear else stderr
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
        self._ears = threading.Thread(target=self._listen, args=(hear,), daemon=True) if hear else None
        if self._ears:
            self._ears.start()

    def _listen(self, hear: Callable[[bytes], None]) -> None:
        try:
            for line in iter(lambda: self.process.stderr.readline(1 << 16), b""):
                hear(line)
        finally:
            hear(b"")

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
        if self._ears:
            self._ears.join()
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
        ears = getattr(self, "_ears", None)
        if ears:
            ears.join()                 # 프로그램이 끝났으므로 곧 파일 끝을 만난다
        for stream in (self.process.stdout, self.process.stderr):
            if stream:
                stream.close()
        self.process.wait()


def _never() -> bool:
    return False


def unwritten(path: str) -> list[str]:
    """여는 인자. AVI에는 그림이 나올 때가 적혀 있지 않아 B 프레임이 들면 ffmpeg가 옮겨 간 자리에서마다 다르게 짐작한다(5fps에서 2초까지 어긋났다): 적힌 차례에서
    채우게 하면 어디서 열든 처음부터 푼 것과 같다. 처음부터 푸는 색인은 이것 없이도 같다."""
    return ["-fflags", "+genpts"] if rules.extension(os.path.basename(path)) == "avi" else []


def one_behind(path: str, should_stop: Callable[[], bool] = _never) -> bool:
    """그림마다 시각이 한 그림씩 늦게 적히는 영상인가: B 프레임이 든 AVI. 어떤 때에 보이는 그림은 그때까지의 마지막 것이 아니라 그다음 것이다."""
    if not unwritten(path):
        return False
    with _Tool([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=has_b_frames", "-of", "csv=p=0", "-i", path],
               PROBE_SECONDS, should_stop) as tool:
        said = tool.process.stdout.read(100)
        tool.finish()
    return said.strip() not in (b"", b"0")


def _input(source: str | Original) -> list[str]:
    """읽을 것을 가리키는 인자. Original이면 이름 대신 표준 입력으로 물려준 파일이다."""
    if isinstance(source, str):
        return ["-i", source]
    return [*(["-f", source.demuxer] if source.demuxer else []), "-i", "fd:"]


@dataclass
class _Shape:
    """파일에 무엇이 들었는가 (ffprobe)."""
    duration: float = 0.0          # 적혀 있지 않으면 0
    audio: bool = False
    pictures: list[tuple[int, float]] = field(default_factory=list)    # 표지가 아닌 영상 트랙마다 (번호, ffmpeg가 고르는 순서)

    @property
    def track(self) -> int | None:
        """읽을 영상 트랙의 번호. ffmpeg가 스스로 고르는 것과 같다: 기본으로 표시된 것, 그다음 큰 것, 그다음 먼저 나온 것."""
        return max(self.pictures, key=lambda one: one[1], default=(None,))[0]

def _number(text: str | bytes) -> float | None:
    """ffprobe가 적은 수. 모르는 것("N/A")과 수가 아닌 것은 None."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def probe(source: str | Original, should_stop: Callable[[], bool] = _never) -> tuple[float, bool, bool]:
    """(길이 초, 소리 있음, 영상 있음). 표지 그림은 영상으로 치지 않는다. 표지와 진짜 영상이 함께 든 파일은 영상이다(ffmpeg도 표지가 아닌 것을 고른다)."""
    found = _shape(source, should_stop)
    return found.duration, found.audio, bool(found.pictures)


def _shape(source: str | Original, should_stop: Callable[[], bool] = _never) -> _Shape:
    with _Tool([_tool("ffprobe"), "-v", "error", "-show_entries",
                "format=duration:stream=index,codec_type,width,height:stream_disposition=default,attached_pic",
                "-of", "default=noprint_wrappers=1", *_input(source)],
               PROBE_SECONDS, should_stop, stderr=subprocess.PIPE, source=source) as tool:
        # ffprobe는 경로를 UTF-8로 쓴다. 한국어 Windows의 기본 인코딩(cp949)으로 읽으면 한글 경로의 오류 문구를 잃는다.
        output, problem = (data.decode("utf-8", "replace") for data in tool.process.communicate())
        code = tool.finish()
    if code != 0 and isinstance(source, Original):
        name = os.path.basename(source.path)
        if source.demuxer is None and rules.extension(name) in DEMUXERS:
            source.demuxer = DEMUXERS[rules.extension(name)]
            return _shape(source, should_stop)
        problem = problem.replace("fd::", f"{name}:")
    if code != 0:
        raise ExtractError(f"unreadable media: {problem.strip()[:200]}")
    lines = [line.partition("=")[::2] for line in output.splitlines()]
    # 길이는 맨 끝에 적는다. 그 줄이 없거나 수도 "N/A"도 아니면 다 적지 못한 것이다: 소리나 영상이 없다고 보지 않는다
    length = next((value for key, value in reversed(lines) if key == "duration"), None)
    if length is None or length != "N/A" and _number(length) is None:
        raise ExtractError("ffprobe gave no usable answer")
    found, tracks = _Shape(max(_number(length) or 0.0, 0.0)), []
    for key, value in lines:
        if key == "index" or key == "codec_type" and (not tracks or "codec_type" in tracks[-1]):
            tracks.append({})
        if tracks:
            tracks[-1][key] = value
    for number, track in enumerate(tracks):
        found.audio |= track.get("codec_type") == "audio"
        if track.get("codec_type") == "video" and track.get("DISPOSITION:attached_pic") != "1":
            size = (_number(track.get("width", "")) or 0.0) * (_number(track.get("height", "")) or 0.0)
            found.pictures.append((int(_number(track.get("index", "")) or number), size + 5_000_000 * (track.get("DISPOSITION:default") == "1")))
    return found


def sound(source: str | Original, duration: float, start: float = 0.0,
          should_stop: Callable[[], bool] = _never, before: float | None = None) -> Iterator[np.ndarray]:
    """`start`초부터 끝까지의 소리(16 kHz 모노 int16)를 SECTION초씩 준다. `duration`은 probe가 알려 준 길이(모르면 0).

    받은 쪽이 한 덩어리를 처리하는 동안 ffmpeg는 이미 끝나 있다: 한 시간짜리 녹음을 몇 분 동안 받아쓰는 사이에도 그 파일을 옮기거나
    지울 수 있고, 메모리에는 한 덩어리(약 19 MB)만 있다. 덩어리마다 그 자리로 옮겨 가 푼다. MP3·M4A·OGG·WMA 등 18가지로 재어 보니
    옮겨 간 자리는 처음부터 푼 것과 0.1초 안에서 같았다(2027-01-01).

    옮겨 가지 못하는 파일(길이를 모름, 목차가 깨짐)과 앞 10초와 똑같은 소리가 되풀이되는 파일은 _stream으로 한 번에 이어서 푼다. 그때는 받은 쪽이
    처리하는 동안에도 ffmpeg가 끝까지 파일을 열어 두므로, 새 파일로 통째로 바꿔 넣는 저장이 그동안 막힌다.

    늦게 시작하는 소리의 앞과 소리가 없는 가운데는 그 길이만큼 조용하게 채워 준다: 없으면 뒤의 소리가 당겨져 시각이 이르게 나온다. 아무리 길어도
    SECTION씩 나눠 준다. ffmpeg에 채우게 하면(aresample=async) 빈 곳을 한꺼번에 만들어 한 시간에 3GB를 쓴다.

    `before`: 파일은 그대로인데 다시 읽는 것이면, 전에 소리를 얻은 데. 그러면 끝까지 읽었는지 늘 확인한다(_cut_short)."""
    if duration <= 0:
        yield from _stream(source, start, should_stop, before=before)    # 길이를 모르는 파일은 끝도 모른다: 한 번에 이어서 푼다
        return
    at, empty = start, 0
    head = _decode(source, 0.0, 10.0, should_stop) if start > 0 else None
    while True:
        part = _section(source, at, SECTION, should_stop)
        if head is None:
            head = part.samples[:10 * SAMPLE_RATE]
            again = False
        else:
            again = rms(head) > SILENCE_RMS and np.array_equal(part.samples[:len(head)], head)
        if again or part.told.jumped:
            # 옮겨 가지 못해 처음부터 다시 나왔거나(목차가 깨진 파일) 시각이 터무니없어 자리로 옮겨 갈 수 없다: 이어서 풀며 앞부분을 버린다
            yield from _stream(source, at, should_stop, duration, before)
            return
        samples = part.samples
        if part.following is None:             # 그 뒤로 소리가 없다고 한다
            empty = 0 if len(samples) else empty + 1
            if _cut_short(source, at + part.heard, min(duration, at + SECTION), part.told.trouble, before, should_stop):
                yield from _stream(source, at, should_stop, duration, before)      # 그런데 있다: 옮겨 가지 못했거나 도구가 일찍 그쳤다
                return
            if at + SECTION >= duration or empty == 2:
                if len(samples):
                    yield samples
                return
            samples = np.concatenate([samples, np.zeros(int(SECTION * SAMPLE_RATE) - len(samples), np.int16)])     # 깨진 자리: 그 뒤에서 이어 본다
        yield samples
        at += SECTION
        for _ in range(int(((part.following or 0.0) - SECTION) // SECTION)):        # 다음 소리가 나오는 구간까지
            yield np.zeros(int(SECTION * SAMPLE_RATE), np.int16)
            at += SECTION


def _pcm(source: str | Original, seek: list[str]) -> list[str]:
    # -stats_enc_pre: 소리 조각마다 그 자리(표본 번호)와 표본 수를 표준 오류로 먼저 내보낸다 (_Told)
    return [_tool("ffmpeg"), "-v", "error", "-nostdin", *seek, *_input(source), "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-stats_enc_pre", "pipe:2", "-stats_enc_pre_fmt", "@{pts} {samp}", "-f", "s16le", "-"]


class _Told:
    """ffmpeg가 알려 준, 소리 조각마다의 (자리, 표본 수)."""

    def __init__(self) -> None:
        self.trouble = False           # 그 밖의 말을 했다: 오류다
        self.unread = False            # 그 가운데 디스크에서 읽지 못했다는 말 (UNREAD)
        self.jumped = False            # 터무니없이 먼 시각이 적혀 있었다 (MOST_EMPTY)
        self._pieces: SimpleQueue = SimpleQueue()

    def __call__(self, line: bytes) -> None:
        told = re.search(rb"@(-?\d+) (\d+)", line)
        self.trouble |= line.strip() != (told[0] if told else b"")
        self.unread |= not told and bool(UNREAD.search(line))
        if told or not line:
            self._pieces.put(told and (int(told[1]), int(told[2])))

    def pieces(self, output) -> Iterator[tuple[int | None, bytes]]:
        """(자리, 소리)를 나오는 대로. 자리를 알려 주지 않은 소리는 앞의 것에 이어진 것이다."""
        while (told := self._pieces.get()) is not None:
            data = output.read(told[1] * 2)
            yield told[0] if told[0] > -1 << 62 else None, data
            if len(data) < told[1] * 2:
                return
        while data := output.read(1 << 16):
            yield None, data

    def placed(self, output) -> Iterator[tuple[int, np.ndarray]]:
        """소리 조각마다 (놓을 자리, 소리). 자리는 늘 앞의 것이 끝난 곳이거나 그 뒤다."""
        end, shift, first = 0, 0, True
        for at, data in self.pieces(output):
            samples = np.frombuffer(data, "<i2", len(data) // 2)
            if at is not None:
                off = at + shift - end
                if not -SAMPLE_RATE <= off <= MOST_EMPTY:
                    shift, off, self.jumped = shift - off, 0, True
                if off > (OFF_AT_FIRST if first else OFF):
                    end += off
                elif -off > (OFF_AT_FIRST if first else OFF):
                    samples = samples[-off:]
                first = False
            if len(samples):
                yield end, samples
                end += len(samples)


@dataclass
class _Section:
    samples: np.ndarray               # 마지막 소리까지. 그 뒤에도 소리가 있으면 구간 끝까지 채운 것
    heard: float                      # 마지막 소리가 구간이 시작하고 몇 초에 끝났는가
    following: float | None           # 구간의 뒤에 나오는 첫 소리가 구간이 시작하고 몇 초에 있는가. 더 없으면 None
    told: _Told


def _section(source: str | Original, at: float, seconds: float, should_stop: Callable[[], bool]) -> _Section:
    """`at`초부터 `seconds`초의 소리."""
    whole = np.zeros(int(seconds * SAMPLE_RATE), np.int16)
    received, end, told = 0, 0, _Told()
    with _Tool(_pcm(source, ["-ss", f"{at:.3f}"] if at > 0 else []), STALL_SECONDS, should_stop,
               progress=lambda: received, source=source, hear=told) as tool:
        for place, samples in told.placed(tool.process.stdout):
            received += len(samples)
            if place < len(whole):
                end = min(place + len(samples), len(whole))
                whole[place:end] = samples[:end - place]
            if place + len(samples) > len(whole):            # 다 받았다. ffmpeg는 여기서 끝낸다
                if should_stop():
                    raise Stopped
                return _Section(whole, end / SAMPLE_RATE, max(place, len(whole)) / SAMPLE_RATE, told)
        code = tool.finish()
    _whole_sound(code, told)
    return _Section(whole[:end], end / SAMPLE_RATE, None, told)


def _decode(source: str | Original, at: float, seconds: float, should_stop: Callable[[], bool]) -> np.ndarray:
    return _section(source, at, seconds, should_stop).samples


def _whole_sound(code: int, told: _Told) -> None:
    if code != 0:
        raise ExtractError(f"ffmpeg failed ({code}) on audio")
    if told.unread:
        raise ExtractError("ffmpeg could not read all of the audio")


def _stream(source: str | Original, start: float, should_stop: Callable[[], bool], duration: float = 0.0,
            before: float | None = None) -> Iterator[np.ndarray]:
    """처음부터 이어서 풀며 `start`초부터의 소리를 SECTION초씩. `duration`: 적힌 길이(모르면 0)."""
    size, begin = int(SECTION * SAMPLE_RATE), int(start * SAMPLE_RATE)
    section, filled, heard, reading, received, told = np.zeros(size, np.int16), 0, 0, True, 0, _Told()
    # 받은 쪽이 앞 덩어리를 처리하는 동안은 ffmpeg가 기다리는 것이지 멈춘 것이 아니다
    with _Tool(_pcm(source, []), STALL_SECONDS, should_stop,
               progress=lambda: received if reading else time.monotonic(), source=source, hear=told) as tool:
        for place, samples in told.placed(tool.process.stdout):
            received += len(samples)
            heard = place + len(samples)
            samples, place = samples[max(0, begin - place):], max(place - begin, 0)
            while len(samples):
                if place < size:
                    filled = min(place + len(samples), size)
                    section[place:filled] = samples[:filled - place]
                    samples = samples[filled - place:]
                if place >= size or filled == size:
                    reading = False
                    yield section
                    reading = True
                    section, filled, begin, place = np.zeros(size, np.int16), 0, begin + size, max(place - size, 0)
        code = tool.finish()
    _whole_sound(code, told)
    if not told.jumped and _cut_short(source, heard / SAMPLE_RATE, duration or math.inf, told.trouble, before, should_stop):
        raise ExtractError("ffmpeg ended before the end of the audio")
    if filled:
        yield section[:filled]


def _cut_short(source: str | Original, heard: float, end: float, trouble: bool, before: float | None, should_stop: Callable[[], bool]) -> bool:
    """소리가 `heard`초에서 그쳤는데 그 뒤에도 들어 있는가. `end`(끝이라고 적힌 데)까지 왔으면 보지 않는다. 깨진 곳이 있다고 했으면(`trouble`) 거기까지가
    전부다. 파일은 그대로인데 다시 읽는 것이면(`before`: 전에 얻은 데) 늘 보고, 깨졌더라도 전에는 더 뒤까지 읽었으면 본다."""
    if trouble and (before is None or before <= heard + EARLY) or before is None and heard + EARLY >= end:
        return False
    last = _last_at(source, "a", should_stop)          # 마지막 소리 조각이 시작하는 때: 끝까지 풀었으면 늘 그보다 뒤까지 나온다
    return last is not None and last > heard + 2 * OFF / SAMPLE_RATE         # 그보다 작은 차이는 적힌 시각이 거친 것이다 (OFF)


def audio_windows(source: str | Original, folder: Path, duration: float, window: float = AUDIO_WINDOW, hop: float = AUDIO_HOP,
                  should_stop: Callable[[], bool] = _never, before: float | None = None) -> Iterator[Piece]:
    """소리가 있는 창을 WAV로 하나씩 준다. 다음 창을 달라고 하면 앞 창의 WAV는 지운다: 긴 녹음의 소리를 한꺼번에 디스크에 쓰지 않는다
    (한 시간이면 약 140 MB였다). `before`: sound의 것."""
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

    for section in sound(source, duration, should_stop=should_stop, before=before):
        buffer = np.concatenate([buffer, section])
        while len(buffer) >= window_n:
            yield from pieces(buffer[:window_n])
            buffer = buffer[hop_n:]
            offset += hop_n
    covered = 0 if offset == 0 else window_n - hop_n   # 앞 창과 겹치는 부분
    if len(buffer) - covered >= (int(MIN_TAIL * SAMPLE_RATE) if offset else 1):     # 통째로 짧은 소리는 꼬리가 아니다
        yield from pieces(buffer)


def _rows(source: str | Original, entries: str, should_stop: Callable[[], bool], *more: str) -> Iterator[list[bytes]]:
    """ffprobe가 파일을 처음부터 끝까지 넘겨 보며 적는 줄의 칸들. 마지막 줄은 파일 전체의 것("format")이다. 거기까지 적지 못했으면 ExtractError:
    적은 데까지를 파일의 전부로 보지 않는다."""
    received, whole = 0, False
    with _Tool([_tool("ffprobe"), "-v", "error", *more, "-show_entries", f"{entries}:format=format_name,start_time", "-of", "csv",
                *unwritten(source if isinstance(source, str) else source.path), *_input(source)],
               STALL_SECONDS, should_stop, progress=lambda: received, source=source) as tool:
        while (line := tool.process.stdout.readline(1 << 16)).endswith(b"\n"):
            received += 1
            row = line.strip().split(b",")
            whole = row[0] == b"format"
            yield row
        code = tool.finish()
    if code != 0 or not whole:
        raise ExtractError(f"ffprobe ended ({code}) before the end of the file")


def video_length(source: str | Original, should_stop: Callable[[], bool] = _never) -> float:
    """길이가 적혀 있지 않은 영상(브라우저에서 녹화한 WebM 등)의 길이: 그림과 소리 가운데 늦게 끝나는 쪽까지. 풀지 않고 처음부터 끝까지 넘겨 보며 잰다."""
    first, last = None, 0.0
    totals: dict[bytes, float] = {}       # 시각이 없는 것(압축한 그림만 이어 붙인 것)은 장마다의 길이를 더한다
    for section, kind, stream, *times in _rows(source, "packet=codec_type,stream_index,pts_time,duration_time", should_stop):
        if section != b"packet" or kind not in (b"video", b"audio"):
            continue
        at, length = (_number(value) for value in (*times, b"", b"")[:2])
        if at is None:
            totals[stream] = totals.get(stream, 0.0) + (length or 0.0)
        else:
            first = at if first is None else min(first, at)
            last = max(last, at + (length or 0.0))
    return max(last - (first or 0.0), *totals.values(), 0.0)


def _last_at(source: str | Original, track: str, should_stop: Callable[[], bool]) -> float | None:
    """그 트랙의 마지막 그림이나 소리가 파일이 시작하고 몇 초에 있는가. 여럿이면 가장 먼저 끝나는 트랙의 것이고, 하나도 없으면 None. 풀지 않고 넘겨만 보아도
    파일을 다 읽으므로, 적힌 길이보다 일찍 그쳤을 때와 다시 읽을 때만 부른다: 화면이 바뀔 때만 적는 녹화와 길이가 틀리게 적힌 파일은 거기가 정말 끝이다."""
    last: dict[bytes, list[float]] = {}         # 트랙 → [적힌 그대로의 마지막, 크게 뛴 곳을 이은 것의 마지막, 바로 앞의 것, 이으려고 옮긴 만큼]
    begins, joins = 0.0, False
    for section, *row in _rows(source, "packet=stream_index,pts_time,dts_time,size,flags", should_stop, "-select_streams", track):
        if section == b"format":                # 이름에 쉼표가 들기도 한다
            begins, joins = _number(row[-1]) or 0.0, any(b"mpeg" in name for name in row)
        if section != b"packet" or len(row) < 5 or row[3] == b"0" or b"D" in row[4]:       # 빈 것과, 잘라 내어 보이지 않는 것은 세지 않는다
            continue
        shown, order = _number(row[1]), _number(row[2])
        shown, order = order if shown is None else shown, shown if order is None else order
        if shown is None:
            continue
        ends = last.setdefault(row[0], [shown, shown, order, 0.0])
        if abs(order - ends[2]) > JOINED:
            ends[3] -= order - ends[2]
        ends[:3] = max(ends[0], shown), max(ends[1], shown + ends[3]), order
    return min((ends[joins] - begins for ends in last.values()), default=None)


def changes_midway(source: str | Original, should_stop: Callable[[], bool] = _never) -> bool:
    """전에 장면의 시각이 어긋나게 적혔을 영상인가: 중간에 그림의 크기, 픽셀 형식, 색 정보가 바뀌거나, 그림이 늦게 시작해 첫 장면이 비어 있다. 키프레임만 풀어
    보고 바뀐 곳을 찾으면 바로 그친다: 1080p 한 시간에 3초쯤이다(장면을 모두 뽑으면 25초. Ryzen 7 7800X3D). 끝까지 볼 수 없었으면 ExtractError."""
    found = _shape(source, should_stop)
    if not found.pictures:
        raise ExtractError("no pictures to look at")
    step, first = steps(found.duration)
    track, before, begins, starts = ["-select_streams", str(found.track)], None, None, 0.0
    for section, *row in _rows(source, "frame=best_effort_timestamp_time,width,height,pix_fmt,color_range,color_space", should_stop,
                               "-threads", "1", "-skip_frame", "nokey", *track):
        if section == b"format":
            starts = _number(row[-1]) or 0.0
        if section != b"frame" or len(row) < 6:
            continue
        if before is None:
            begins = _number(row[0])
        elif row[1:6] != before:                  # 덧붙은 정보가 있는 그림은 그 뒤에 칸이 더 나온다
            return True
        before = row[1:6]
    if before is None:
        raise ExtractError("no keyframe to look at")
    if begins is None or begins - starts < first + step / 2:
        return False
    # 첫 키프레임이 늦다. 앞을 잘라 낸 영상이면 그 앞에도 그림이 있으므로 첫 그림을 본다
    shown = next((row[1] for row in _rows(source, "frame=best_effort_timestamp_time", should_stop, *track) if row[0] == b"frame" and len(row) > 1), b"")
    return (_number(shown) or 0.0) - starts >= first + step / 2


def steps(duration: float, interval: float = FRAME_INTERVAL) -> tuple[float, float]:
    """(장면을 보는 간격, 처음 볼 자리)."""
    return max(interval, duration / MAX_FRAMES), min(0.5, duration / 2) if duration else 0.5


def _fit(side: int, canvas: str | None = None) -> str:
    """긴 변을 `side`로. 계산은 처음 한 번만 해서, 중간에 크기나 방향이 바뀐 그림도 첫 그림의 크기로 나온다(받는 쪽은 크기가 바뀌는 것을 받지 못한다).
    `canvas`(Piece.canvas)를 주면 그 비율 안에 눌리지 않게 넣고 남는 곳은 검게 둔다."""
    if canvas:
        wide, high = map(int, canvas.split("x"))
        size = f"{max(1, round(wide * side / max(wide, high)))}:{max(1, round(high * side / max(wide, high)))}"
        return f"scale={size}:force_original_aspect_ratio=decrease:eval=frame,pad={size}:-1:-1:eval=frame"
    return f"scale=w=min({side}\\,round({side}*iw/ih)):h=min({side}\\,round({side}*ih/iw)):eval=init"


class _Words:
    """장면을 뽑는 동안 ffmpeg가 한 말에서 필요한 것만."""

    def __init__(self) -> None:
        self.trouble = False                    # 깨진 곳이 있다고 했다
        self.unread = False                     # 디스크에서 읽지 못했다
        self.sizes: set[tuple[int, int]] = set()     # 중간에 바뀐 그림의 크기
        self.seen: float | None = None          # 마지막으로 푼 그림의 시각(초). `gap`: 그 앞의 것과의 사이
        self.gap = 0.0

    def __call__(self, line: bytes) -> None:
        if told := re.match(rb"@(-?\d+)\s*$", line):
            at = int(told[1]) / 1000
            self.seen, self.gap = at, at - (at if self.seen is None else self.seen)
            return
        self.trouble |= b"[error]" in line or b"[fatal]" in line
        self.unread |= bool(UNREAD.search(line))
        size = re.search(rb"incoming frame - w: (\d+) h: (\d+)", line)
        if size and len(self.sizes) < 100:
            self.sizes.add((int(size[1]), int(size[2])))

    def turned(self, width: int, height: int) -> bool:
        """`width`×`height`와 비율이 다른 그림이 있었는가."""
        return any(abs(w * height - h * width) > 0.02 * w * height for w, h in self.sizes if w and h)


def keyframes(source: str | Original, folder: Path, interval: float = FRAME_INTERVAL, should_stop: Callable[[], bool] = _never,
              before: float | None = None, last_try: bool = False) -> tuple[list[Piece], float, bool]:
    """(프레임 JPEG 조각들, 길이 초, 소리 있음). 그림이 있는데 얻지 못했거나 중간에 그쳤으면 ExtractError: 얻은 데까지를 영상의 전부로 주지 않는다.
    `before`: 파일은 그대로인데 다시 읽는 것이면, 전에 마지막 장면을 얻은 자리. 그러면 마지막 그림까지 풀었는지 늘 확인한다."""
    found = _shape(source, should_stop)
    duration, has_audio = found.duration, found.audio
    if not found.pictures:
        return [], duration, has_audio
    duration = duration or video_length(source, should_stop)
    if duration <= 0:
        return [], duration, has_audio
    step, first = steps(duration, interval)
    prefix = f"frame-{uuid.uuid4().hex}-"
    ending = f"end-{prefix}"
    size = _fit(FRAME_PIXELS)
    track = ["-map", f"0:{found.track}"] if len(found.pictures) > 1 else []      # 하나뿐이면 ffmpeg가 고르는 것이 그것이다
    final = None if before is None else _last_at(source, str(found.track), should_stop)       # 마지막 그림이 있는 때. 처음 읽을 때는 일찍 그쳤을 때만 본다

    def progress() -> int:
        """지금까지 나온 장면 수."""
        with os.scandir(folder) as entries:
            return sum(entry.name.startswith(prefix) for entry in entries)

    def extract(seek: list[str], whats: dict[str, list[str]], *more: str) -> tuple[int, _Words]:
        # 출력 쪽 -threads 1: 여러 스레드로 JPEG을 만들면 스레드 수만큼 모은 뒤에야 첫 장이 나와 진행이 보이지 않는다. 그림은 같다.
        # -frame_pts: 파일 이름의 수가 몇 번째인지가 아니라 그 그림의 시각이다(칸의 번호, MILLISECONDS를 주면 밀리초). passthrough: 그 시각을 고치지 않는다
        outs = [[*track, *what, "-q:v", "3", "-threads", "1", "-fps_mode", "passthrough", "-f", "image2", "-frame_pts", "1", str(folder / f"{name}%06d.jpg")]
                for name, what in whats.items()]
        words = _Words()
        with _Tool([_tool("ffmpeg"), "-v", "level+warning", "-nostdin", *STEADY, *seek, *_input(source), *more, *(part for out in outs for part in ("-an", *out))],
                   max(STALL_SECONDS, step * SLOWEST_DECODING), should_stop, progress, stdout=subprocess.DEVNULL, source=source, hear=words) as tool:
            return tool.finish(), words

    def timed(name: str) -> list[tuple[int, Path]]:
        """(이름에 적힌 시각, 그림)을 시각 순으로."""
        return sorted((int(path.stem[len(name):]), path) for path in folder.glob(f"{name}*.jpg"))

    # fps 필터의 n번째 칸에는 (n + 0.5) * step에 보이던 그림이 나온다(searcher.shown_at). 그림이 소리보다 늦게 시작하면 그 앞의 칸은 없다.
    # -noaccurate_seek: `first`에 보이던 그림이 그보다 먼저 나온 것이어도(몇 초에 한 장인 영상) 그것을 받는다.
    # 마지막 ENDING초는 한 번 푸는 김에 촘촘히 따로 받는다(_last_scene)
    tail, begin = duration - first - ENDING, ["-noaccurate_seek", "-ss", str(first)]
    # 어디까지 풀었는지는 푼 그림의 시각으로 안다(_Words.seen): EARLY초에 하나씩, `near`초부터는 모두 받는다. 그림은 만들지 않는다
    near = tail if final is None else min(tail, final - first - 1)
    times = [*track, "-an", "-vf", f"select=isnan(prev_selected_t)+gte(t-prev_selected_t\\,{EARLY})+gte(t\\,{near:.3f})", "-fps_mode", "passthrough",
             *MILLISECONDS, "-stats_enc_pre", "pipe:2", "-stats_enc_pre_fmt", "@{pts}", "-f", "null", "-"]

    def read(size: str, mark: str = "") -> tuple[int, _Words]:
        ends = {ending + mark: ["-vf", f"fps={ENDING_RATE}:eof_action=pass,select=between(t\\,{tail:.3f}\\,{tail + ENDING + 1:.3f}),{size}"]} if tail > 0 else {}
        usual = {prefix + mark: ["-vf", f"fps={1 / step},{size}"]}
        more = [] if mark else times
        code, words = extract(begin, {**ends, **usual}, *more)
        if code != 0 and ends and progress() and not any(folder.glob(f"{ending}{mark}*.jpg")):
            code, words = extract(begin, usual, *more)      # 소리보다 먼저 끝나는 그림: 마지막 몇 초에는 받을 것이 없어 ffmpeg가 오류로 끝난다
        return code, words

    code, words = read(size)
    slots = timed(prefix)
    if slots and slots[0][0] > 0:
        # 맨 앞의 칸이 없다. 목차가 없는 MPG에서는 `first`로 옮겨 가다 첫 키프레임을 지나치기도 한다: 그 앞은 처음부터 풀어 받는다. 그림이 늦게 시작하는 것이면 거기에는 없다
        until = slots[0][0]
        extract([], {prefix: ["-vf", f"trim=end={first + (until - .5) * step:.3f},setpts=PTS-{first}/TB,fps={1 / step}:eof_action=pass,select=lt(pts\\,{until}),{size}"]})
        slots = timed(prefix)
    taken = [(first + slot * step, path) for slot, path in slots]
    if not taken:                # 간격의 반보다 짧은 영상에서는 한 장도 나오지 않는다: 그 자리의 한 장, 그것도 없으면(한 장짜리) 맨 처음 것
        for at in (first, 0.0):
            once, _ = extract(["-ss", str(at)] if at else [], {prefix: ["-frames:v", "1", "-vf", size, *MILLISECONDS]})
            if once == 0 and (taken := [(at + milliseconds / 1000, path) for milliseconds, path in timed(prefix)]):
                taken = [(first if abs(at - first) < step / 2 else at, path) for at, path in taken]      # 거의 그때면 다른 영상처럼 칸의 처음으로 적는다
                code = 0
                words.trouble &= before is not None      # 처음 것은 받을 칸이 없다고 낸 오류다. 처음 읽을 때는 아래에서 그 뒤의 그림을 풀어 본다
                break
    if code != 0 or not taken:
        raise ExtractError(f"ffmpeg failed ({code}) on video frames")
    if words.unread:
        raise ExtractError("ffmpeg could not read all of the video")
    # 도구가 0으로 끝나고도 일찍 그쳤는가. `reached`보다 뒤의 그림은 풀지 않았다
    if words.seen is None:
        reached = taken[-1][0] + 2 * step           # 위에서 한 장만 따로 받았다
    elif words.seen < near:
        reached = first + words.seen + EARLY
    else:
        reached = first + words.seen + (words.gap if rules.extension(source if isinstance(source, str) else source.path) in GUESSED else .01)
    # 처음 읽을 때는 적힌 길이까지 왔으면, 깨진 곳이 있다고 했으면(trouble) 거기까지가 전부다. 다시 읽을 때는 늘 보고, 깨졌더라도 전에는 더 뒤까지 읽었으면 본다
    if reached + EARLY < duration and not words.trouble if before is None else not words.trouble or reached < min(before, duration):
        # 마지막 그림이 오래 머물거나, 길이가 틀리게 적혔거나, 소리만 더 긴 것이면 거기가 끝이다(전에 적은 시각이 늦게 적힌 것일 수도 있다). 그 뒤에 그림이 더 있고
        # 풀 수 있으면 도구가 그친 것이다. 다시 읽다가 한 칸 넘게 모자라면 풀어 보지 않고도 그렇게 본다: 전의 것이 있다
        missing = ((_last_at(source, str(found.track), should_stop) if before is None else final) or 0.0) - reached
        late = f"late-{prefix}"
        if missing > 0 and (before is not None and missing > step or extract(
                ["-ss", f"{reached:.3f}"], {late: ["-frames:v", "1", "-vf", size, *MILLISECONDS]})[0] == 0 and timed(late)):
            if last_try:
                raise ExtractError("ffmpeg ended before the end of the video")
            for path in folder.glob(f"*{prefix}*.jpg"):
                path.unlink()
            return keyframes(source, folder, interval, should_stop, before, True)        # 그때만의 일일 수 있다: 한 번 더 뽑는다
    longer = taken[-1][0] > duration
    if longer:                   # 적힌 길이보다 뒤에도 그림이 있다(그대로 이어 붙인 TS 등). 끝이라고 보고 받은 것은 끝이 아니다
        duration = taken[-1][0] + step / 2
    frames: list[Piece] = []
    looks: list[tuple] = []          # 남긴 장면마다 견줄 것
    before = None
    after = look(taken[0][1])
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
    last = None if longer else _last_scene(lately, [look(path) for _, path in ends])
    if last is not None:
        slot, path = ends[last]
        shown = first + (slot + 0.5) / ENDING_RATE        # 그 그림이 마지막으로 보인 때
        frames.append(Piece(str(path), min(max(shown, frames[-1].start + 0.1), duration - 0.1), duration))
    for number, (_, path) in enumerate(ends):
        if number != last:
            path.unlink()
    for a, b in zip(frames, frames[1:]):
        a.end = b.start
    with Image.open(frames[0].path) as image:
        wide, high = image.size
    if words.turned(wide, high):
        # 첫 그림의 크기에 맞추느라 눌린 것이 있다. 중간에 그런 줄은 다 풀어 보아야 알므로 이런 영상만 한 번 더 뽑아, 고른 장면의 그림을 바꿔 넣는다.
        # 고르는 것은 눌린 그림으로 한다: 검은 곳이 넓으면 그 안에서 바뀐 것이 작아 보인다
        canvas, mark = f"{wide}x{high}", "whole-"
        if read(_fit(FRAME_PIXELS, canvas), mark)[0] == 0:
            for piece in frames:
                name = Path(piece.path).name
                whole = folder / name.replace(prefix, prefix + mark)
                if whole.exists():
                    os.replace(whole, piece.path)
                    piece.canvas = canvas
        for path in [*folder.glob(f"{prefix}{mark}*.jpg"), *folder.glob(f"{ending}{mark}*.jpg")]:
            path.unlink()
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
         should_stop: Callable[[], bool] = _never, canvas: str | None = None) -> Iterator[tuple[float, np.ndarray, np.ndarray]]:
    """`start`초부터 `length`초 동안 `step`초마다의 장면을 (시각, 긴 변이 `side`인 회색 그림, 가로세로를 4분의 1로 줄인 색 그림)으로 준다. 디스크에 쓰지 않는다.
    시각은 그 그림이 나온 때다. `step`초보다 오래 멈춘 화면은 한 번만 나온다. 그림과 시각이 맞지 않으면 ExtractError: 틀린 시각을 주지 않는다.

    `keys_only`: 앞 장면을 풀지 않아도 되는 장면(키프레임)만 푼다. 훨씬 빠르지만 그 사이에만 나온 장면은 나오지 않는다. `canvas`: Piece.canvas."""
    # 회색 그림 아래에 높이만 줄인 색 그림을 붙여 한 장으로 받는다. -t 대신 trim: 앞의 키프레임부터 받으면 -t는 그만큼 일찍 끝난다
    # 간격의 가운데를 지날 때마다 하나씩 고른다(처음 것과 함께): 쪽이 정각에 바뀌는 영상에서 막 바뀐 그림은 압축이 거칠다
    slot, fit = f"floor({{}}/{step:.3f}+0.5)".format, _fit(side, canvas)
    picks = (f"trim=end={length:.3f},select=isnan(prev_selected_t)+gt({slot('t')}\\,{slot('prev_selected_t')}),split[a][b];"
             f"[a]{fit},format=gray,format=rgb24[gray];[b]{fit},pad=iw:ceil(ih/4)*4,scale=iw:ih/4:flags=area,format=rgb24[color];[gray][color]vstack")
    data, received = bytearray(), 0
    # -noaccurate_seek: `start`에 보이던 키프레임부터 받는다. 그 시각은 `start`보다 앞이다. 처음부터면 옮기지 않는다: 첫 그림에 시각이 없는 AVI는
    # 0으로 옮겨도 첫 키프레임을 지나친다
    # -stats_enc_pre: 그림마다 그 시각을 표준 오류로 먼저 내보낸다. 섞이지 않게 다른 말은 하지 않게 한다(-v quiet)
    args = [_tool("ffmpeg"), "-v", "quiet", "-nostdin", "-threads", "1" if keys_only else "2", *STEADY,
            *(["-skip_frame", "nokey", "-noaccurate_seek"] if keys_only else []), *(["-ss", f"{start:.3f}"] if start else []), *unwritten(path),
            "-i", path, "-an", "-vf", picks,
            "-fps_mode", "passthrough", *MILLISECONDS, "-stats_enc_pre", "pipe:2", "-stats_enc_pre_fmt", "{t}", "-f", "image2pipe", "-c:v", "ppm", "-"]
    # 칸마다 하나, 그보다 앞의 것 하나. 끝없이 내보내면 여기서 그친다. 깨진 영상은 `start`보다 훨씬 앞에서부터 나오기도 한다(시각은 맞다)
    most = int((start + length) / step) + 3
    largest = 64 + side * (side + side // 4 + 2) * 3
    with _Tool(args, SCAN_STALL_SECONDS, should_stop, progress=lambda: received, stderr=subprocess.PIPE) as tool:
        number, before = 0, -math.inf
        while chunk := tool.process.stdout.read(1 << 18):
            received += len(chunk)
            data += chunk
            while (picture := _ppm(data)) is not None:
                at, number = _number(tool.process.stderr.readline(100)), number + 1
                if at is None or not before < at <= length + step or number > most:
                    raise ExtractError("ffmpeg gave pictures without usable times")
                before = at
                height = len(picture) * 4 // 5             # 전체 = 높이 + 높이/4(올림)
                yield max(start + at, 0.0), picture[:height, :, 0].copy(), np.asarray(Image.fromarray(picture[height:]).reduce((4, 1)))
            if len(data) > largest:
                raise ExtractError("ffmpeg gave something other than pictures")
        code = tool.finish()
        cut = bool(data or tool.process.stderr.read(100))               # 마지막 그림이 잘렸거나, 시각이 남는다
    # 그림이 하나도 들어 있지 않은 구간(소리가 먼저 시작하는 녹화의 앞)에서도 ffmpeg는 실패로 끝난다
    if cut or code != 0 and (number or _shows(path, start, length, keys_only, should_stop)):
        if cut or number or not start:
            raise ExtractError(f"ffmpeg failed ({code}) on pictures")
        # 첫 그림 바로 앞으로 옮겨 가다 그 그림을 지나쳤다: 처음부터 푼다
        yield from (found for found in scan(path, 0.0, start + length, step, side, keys_only, should_stop, canvas) if found[0] >= start)


def _shows(path: str, start: float, length: float, keys_only: bool, should_stop: Callable[[], bool]) -> bool:
    """`start`초부터 `length`초 사이에 그림(`keys_only`면 키프레임)이 들어 있는가. 시각을 모르는 그림은 있는 것으로 친다."""
    begins, shown = 0.0, []
    for section, *row in _rows(path, "packet=stream_index,pts_time,dts_time,size,flags", should_stop, "-select_streams", "v"):
        if section == b"format":
            begins = _number(row[-1]) or 0.0
        elif section == b"packet" and len(row) > 4 and row[3] != b"0" and b"D" not in row[4] and (b"K" in row[4] or not keys_only):
            at = _number(row[1])
            shown.append(_number(row[2]) if at is None else at)
    return any(at is None or start <= at - begins < start + length for at in shown)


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
