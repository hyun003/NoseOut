"""EmbeddingGemma 2 추론 엔진: llama.cpp의 llama-server를 127.0.0.1에만 띄우고 HTTP로 벡터를 받는다. 어느 장치로 띄울지는 devices.py가 정한다.

원본 DigUp은 llama.cpp를 라이브러리로 직접 링크하지만(LlamaEmbedder.swift), Windows용 Python 버전에서는 공식
릴리스의 CUDA 빌드를 그대로 쓰기 위해 서버 프로세스로 돌린다. 원본과 같은 점:
- 같은 llama.cpp 태그(b11461), 같은 GGUF(Q8_0, 같은 리비전), mean pooling, L2 정규화
- 한 입력이 한 micro-batch에 들어가도록 batch/ubatch를 크게 잡는다. 서버는 텍스트와 미디어를 한 ubatch에서
  처리하면서 이미지 토큰을 ubatch의 절반으로 제한하므로, 1120 토큰 이미지를 위해 4096으로 둔다.
- 이미지는 미리 기준 구현과 같은 크기로 줄이고(image_sizing), mtmd는 그대로 받게 한다
- 음성은 앞 30초만 쓴다
"""

from __future__ import annotations

import base64
import ctypes
import io
import errno
import os
import secrets
import socket
import subprocess
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
import requests

from . import image_sizing

ROOT = Path(__file__).resolve().parents[2]
SERVER_EXE = ROOT / "vendor" / "llama" / "llama-server.exe"
# 같은 폴더에 두면 엔진이 늘 불러와 NVIDIA PC에서도 그래픽카드가 둘로 보인다. 따로 두고 쓸 때만 알려 준다(GGML_BACKEND_PATH)
VULKAN_DLL = SERVER_EXE.parent / "vulkan" / "ggml-vulkan.dll"
TEXT_MODEL = ROOT / "models" / "embeddinggemma-2-Q8_0.gguf"
MEDIA_MODEL = ROOT / "models" / "mmproj-embeddinggemma-2-Q8_0.gguf"
MEDIA_MARKER = "<__media__>"  # mtmd_default_marker()
MAX_TOKENS = 2048  # 텍스트 한 입력의 상한 (원본과 같음)
UBATCH = 4096
AUDIO_SECONDS = 30
DIM = 768
# 느린 것과 멈춘 것. GPU 없는 4코어에서 다른 일을 하는 중에 재니 그림 한 장이 25초, 30초 소리가 63초 걸렸다. 더 느린 PC도 있으므로 시간만으로
# 끊지 않고, 엔진이 CPU를 쓰고 있는지를 함께 본다(_Patience).
IDLE_SECONDS = 300.0        # 이만큼 CPU를 쓰지 않으면 멈춘 것이다
SLOWEST_SECONDS = 1800.0    # CPU를 쓰고 있어도 요청 하나를 이보다 오래 기다리지 않는다 (제자리를 도는 엔진)
PATIENCE = 30.0             # 앞 요청들의 속도로 셈한 시간의 이 배까지 기다린다. IDLE_SECONDS보다 짧게, SLOWEST_SECONDS보다 길게 잡지는 않는다
MEDIA_WORK = 8000           # 그림 한 장·30초 소리를 글로 치면 몇 토큰만큼 걸리는가 (위 측정에서 가장 오래 걸린 소리를 넉넉히 덮는다)
STARTUP_IDLE_SECONDS = 120.0
RECENT = 32                 # 다른 입력에 똑같은 답이 오는지 견줄 앞 답의 수
# 엔진과 그래픽 드라이버의 설정은 앱이 정한 것만 넘긴다. 어느 그래픽카드를 보일지는 PC에 정해 둔 대로 둔다
NOT_PASSED = ("GGML_", "LLAMA_", "VK_", "OMP_TOOL", "CUDA_INJECTION", "NVTX_INJECTION")
PASSED = ("GGML_VK_VISIBLE_DEVICES",)


@dataclass
class ServerConfig:
    exe: Path = SERVER_EXE
    text_model: Path = TEXT_MODEL
    media_model: Path | None = MEDIA_MODEL
    gpu_layers: int = 999  # 0이어도 CUDA가 보이면 큰 계산은 그래픽카드가 한다. CPU만 쓰려면 device="none"
    device: str = ""       # 비었으면 CUDA가 되면 CUDA, 아니면 CPU. "none"은 CPU만, "Vulkan0" 등은 그 그래픽카드
    threads: int = min(os.cpu_count() or 4, 8)
    log: Path | None = None


class BadAnswer(requests.RequestException):
    """엔진이 답은 했지만 쓸 수 없다: 벡터가 아니거나, 잘못 셈한 것이다."""


class InputRejected(RuntimeError):
    """엔진은 정상인데 이 입력만 거절했다. 엔진 장애(requests.RequestException)와 달리 다른 입력은 계속 처리할 수 있다."""


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _ServerJob:
    """Windows가 부모의 비정상 종료에도 이 엔진만 정리하게 한다. 이름·PID로 다른 서버를 찾아 끄지 않는다.
    프로그램은 PAUSED로 띄워 묶은 다음에야 돌게 한다: 그 사이에 앱이 죽으면 묶이지 않은 것이 남지만, 한 줄도 돌지 않아 모델도 그래픽 메모리도
    포트도 잡지 않는다."""
    PAUSED = 0x4                   # CREATE_SUSPENDED

    def __init__(self):
        from ctypes import wintypes

        class Limits(ctypes.Structure):
            _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
                        ("flags", wintypes.DWORD), ("min_working", ctypes.c_size_t),
                        ("max_working", ctypes.c_size_t), ("active", wintypes.DWORD),
                        ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                        ("scheduling", wintypes.DWORD)]

        class ExtendedLimits(ctypes.Structure):
            _fields_ = [("basic", Limits), ("io", ctypes.c_uint64 * 6),
                        ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
                        ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.SetInformationJobObject.restype = wintypes.BOOL
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.AssignProcessToJobObject.restype = wintypes.BOOL
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.CloseHandle.restype = wintypes.BOOL
        self.handle = self.api.CreateJobObjectW(None, None)  # 상속하지 않는 무명 핸들: 앱이 죽으면 마지막 핸들이 닫힌다
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (Microsoft Job Objects)
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            error = ctypes.WinError(ctypes.get_last_error())
            self.close()
            raise error

    def assign(self, process, must: bool = True) -> bool:
        """PAUSED로 띄운 것을 묶고 돌게 한다. 묶지 못했을 때 `must`이면 돌리지 않고 오류를 낸다(부른 쪽이 끝낸다). 묶었는지를 준다."""
        tied = bool(self.api.AssignProcessToJobObject(self.handle, int(process._handle)))
        if must and not tied:
            raise ctypes.WinError(ctypes.get_last_error())
        status = ctypes.WinDLL("ntdll").NtResumeProcess(ctypes.c_void_p(int(process._handle)))
        if status < 0:
            raise OSError(f"could not let a program run (0x{status & 0xFFFFFFFF:08X})")
        return tied

    def close(self) -> None:
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None


def _cpu_seconds(process) -> float | None:
    """프로세스가 지금까지 쓴 CPU 시간. 알 수 없으면 None."""
    if os.name != "nt":
        return None
    times = [ctypes.c_uint64() for _ in range(4)]          # 만든 시각, 끝난 시각, 커널, 사용자 (100ns)
    if not ctypes.windll.kernel32.GetProcessTimes(ctypes.c_void_p(int(process._handle)), *map(ctypes.byref, times)):
        return None
    return (times[2].value + times[3].value) / 1e7


def _pc_seconds() -> tuple[float, float] | None:
    """켜진 뒤로 PC의 모든 CPU가 (논 시간, 모두 합친 시간). 알 수 없으면 None."""
    if os.name != "nt":
        return None
    idle, kernel, user = (ctypes.c_uint64() for _ in range(3))       # kernel에는 논 시간이 들어 있다
    if not ctypes.windll.kernel32.GetSystemTimes(*map(ctypes.byref, (idle, kernel, user))):
        return None
    return idle.value / 1e7, (kernel.value + user.value) / 1e7


class _Patience:
    """엔진이 느린 것인지 멈춘 것인지. over()를 1초쯤마다 부른다. CPU를 쓰지 않은 채 `idle`초가 지났거나, 쓰고 있어도 `limit`초가 지났으면 참.
    PC의 CPU가 거의 다 차 있으면 엔진이 차례를 얻지 못하는 것일 수 있어 쓰지 않은 시간으로 세지 않는다(다른 작업으로 CPU가 꽉 찬 PC에서 엔진이
    2분 넘게 거의 돌지 못하는 것을 보았다). 절전에서 깨어나면 시계가 몇 시간을 건너뛰므로 한 번에 2초까지만 센다."""

    def __init__(self, process, limit: float, idle: float):
        self.process, self.limit, self.idle = process, limit, idle
        self.waited = self.still = 0.0
        self._at, self._cpu, self._pc = time.monotonic(), _cpu_seconds(process), _pc_seconds()

    def over(self) -> bool:
        now, cpu, pc = time.monotonic(), _cpu_seconds(self.process), _pc_seconds()
        passed = min(now - self._at, 2.0)
        busy = cpu is not None and self._cpu is not None and cpu - self._cpu > 0.05 * passed
        self.waited += passed
        full = pc is not None and self._pc is not None and pc[0] - self._pc[0] < 0.1 * (pc[1] - self._pc[1])
        self.still = 0.0 if busy else self.still if full else self.still + passed
        self._at, self._cpu, self._pc = now, cpu, pc
        return self.still > self.idle or self.waited > self.limit


def start(args: list[str], own: dict[str, str], stdout, stderr) -> tuple[subprocess.Popen, _ServerJob | None]:
    """엔진 프로그램을 실행하는 곳은 여기뿐이다: (프로세스, 작업 개체). 앱이 정한 환경(environment와 `own`)만 넘기고, 멈춘 채로 띄워 작업 개체에 묶은
    뒤에 돌게 한다. 묶지 못하면 돌리지 않고 끝낸 뒤 오류를 낸다."""
    job = _ServerJob() if os.name == "nt" else None
    process = None
    try:
        process = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, cwd=Path(args[0]).parent, env={**environment(), **own},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | (_ServerJob.PAUSED if job else 0))
        if job:
            job.assign(process)
        return process, job
    except BaseException:
        if process is not None:
            process.kill()
            process.wait(10)
            if process.stdout:
                process.stdout.close()
        if job:
            job.close()
        raise


class Embedder:
    """llama-server 하나를 소유하는 임베더. `with Embedder() as e:` 로 쓰면 끝날 때 서버를 종료한다."""

    process = None
    closed = False
    cancelled: Callable[[], bool] = staticmethod(lambda: False)     # 앱을 끄는 중인가. 부른 쪽이 넣는다
    doubted: tuple[bytes, ...] = ()      # 맞는 답으로 받았는데 뒤에 다른 입력에도 똑같이 온 벡터 (doubts)
    _recent: dict[bytes, set[int]] | None = None     # 최근의 답 → 그 답이 나온 입력들
    _pace = 0.0              # 지금까지 가장 느렸던 요청이 글 한 토큰에 쓴 시간(초). 아직 재지 못했으면 0

    def __init__(self, config: ServerConfig | None = None, startup_timeout: float = 600,
                 should_stop: Callable[[], bool] | None = None):
        self.config = config or ServerConfig()
        # 실행 파일·모델이 없으면 시작하기 전에 어느 파일인지 알린다. 폴더째 없으면 Popen은 파일 이름 없이 WinError 2를
        # 내서 화면이 "예상하지 못한 오류"만 보였다(6단계 최종 점검에서 재현).
        for required in (self.config.exe, self.config.text_model, self.config.media_model):
            if required is not None and not Path(required).exists():
                raise FileNotFoundError(errno.ENOENT, "engine file not found", str(required))
        self._should_stop = should_stop
        self._close_lock = threading.Lock()
        self._job = None
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        args = [
            str(self.config.exe),
            "-m", str(self.config.text_model),
            "--embeddings", "--pooling", "mean",
            "--host", "127.0.0.1", "--port", str(self.port),
            "-c", str(UBATCH), "-b", str(UBATCH), "-ub", str(UBATCH), "-np", "1",
            "-ngl", str(self.config.gpu_layers), "-t", str(self.config.threads),
            "--no-webui",
        ]
        if self.config.media_model:
            args += ["--mmproj", str(self.config.media_model),
                     "--image-min-tokens", "1", "--image-max-tokens", "1120"]
            if self.config.gpu_layers == 0:
                args.append("--no-mmproj-offload")
        if self.config.device:
            args += ["--device", self.config.device]
        # 환경변수의 프록시 설정(HTTP_PROXY 등)을 무시한다: 파일 내용이 127.0.0.1 밖으로 나가면 안 된다.
        self.http = requests.Session()
        self.http.trust_env = False
        self._log = open(self.config.log, "ab") if self.config.log else None
        # 서버는 실행마다 무작위 media marker를 쓴다: 프롬프트에 넣을 수 있게 고정한다.
        own = {"LLAMA_MEDIA_MARKER": MEDIA_MARKER, **(device_env(self.config.device) if self.config.device else {})}
        try:
            self._only_for_us(args, own)
            self.process, self._job = start(args, own, self._log or subprocess.DEVNULL, self._log or subprocess.DEVNULL)
            self.load_seconds = self._wait_ready(startup_timeout)
            self.eos = self._tokenize("")[-1]  # add_special=True면 <bos> … <eos>
        except BaseException:
            self.close()
            raise

    def _only_for_us(self, args: list[str], env: dict[str, str]) -> None:
        """이 엔진에는 이 앱만 접속하게 한다. 엔진을 어떻게 띄우든 여기를 지난다. 열쇠는 띄울 때마다 새로 만들고 환경 변수로만 준다:
        명령줄은 다른 프로그램도 볼 수 있다. 기록에도 적지 않는다.
        PC에 정해 둔 llama.cpp의 설정은 넘기지 않으므로(environment) 이것을 되돌리지 못한다."""
        env["LLAMA_API_KEY"] = secrets.token_hex(32)
        self.http.headers["Authorization"] = f"Bearer {env['LLAMA_API_KEY']}"
        args += ["--alias", "embeddinggemma-2", "--no-slots", "--cors-origins", "", "--no-cors-credentials"]

    def _wait_ready(self, timeout: float) -> float:
        """모델을 다 올릴 때까지 기다린다. 바쁘거나 느린 PC에서는 2분을 넘기도 한다: CPU를 쓰며 나아가는 동안은 `timeout`까지 기다린다."""
        started = time.perf_counter()
        patience = _Patience(self.process, timeout, min(timeout, STARTUP_IDLE_SECONDS))
        while not patience.over():
            if self._should_stop and self._should_stop():
                raise RuntimeError("llama-server startup stopped")
            if self.process.poll() is not None:
                raise RuntimeError(f"llama-server exited with {self.process.returncode}")
            try:
                if self.http.get(f"{self.url}/health", timeout=2).status_code == 200:
                    return time.perf_counter() - started
            except requests.RequestException:
                pass  # 아직 뜨는 중, 또는 응답이 늦음: 기한 안에서 다시 묻는다
            time.sleep(0.25)
        raise TimeoutError("llama-server did not become ready")

    def close(self) -> None:
        self.closed = True
        # 종료 버튼과 작업 스레드의 finally가 겹쳐도 같은 핸들을 두 번 닫지 않는다.
        with self._close_lock:
            if self._job:
                self._job.close()
                self._job = None
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(10)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(10)
            self.http.close()
            if self._log:
                self._log.close()
                self._log = None

    def __enter__(self) -> "Embedder":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # 임베딩

    def _ask(self, path: str, body: dict, limit: float) -> object:
        """요청 하나. 글 여러 개는 토큰으로 바꾸고 나눠 보내느라 요청이 여럿이다: 그 사이 앱을 끄기 시작했으면 다음 것을 보내지 않는다."""
        if self.closed or self.cancelled():
            raise requests.ConnectionError("the engine was closed")
        return self._post(path, body, limit)

    def _post(self, path: str, body: dict, limit: float) -> object:
        """서버에 요청 하나를 보내고 답을 받는다. `limit`초를 넘기거나 멈췄다고 보이면 서버를 끝내고 ReadTimeout을 낸다: 이 서버는 받던 쪽이
        끊어도 하던 일을 끝까지 하므로, 그대로 두면 다음 요청이 그만큼 더 기다린다."""
        done, stuck, process = threading.Event(), threading.Event(), self.process

        def watch() -> None:
            patience = _Patience(process, limit, IDLE_SECONDS)
            while not done.wait(1.0):
                if patience.over():
                    stuck.set()
                    process.kill()            # 답을 기다리던 쪽이 연결 오류로 풀려난다
                    return

        if process:
            threading.Thread(target=watch, daemon=True).start()
        try:
            reply = self.http.post(self.url + path, json=body, timeout=None if process else limit)
        except requests.RequestException as error:
            if stuck.is_set():
                raise requests.ReadTimeout("the engine made no progress") from error
            raise
        finally:
            done.set()
        reply.raise_for_status()
        try:
            return reply.json()
        except Exception as error:      # 끝없이 겹친 괄호는 RecursionError다
            raise BadAnswer("the engine sent something that is not JSON") from error

    def _embed(self, content) -> np.ndarray:
        """엔진의 답을 받는 한 곳. 여기서 돌려주는 벡터는 모두 그대로 색인에 적을 수 있다. 아니면 BadAnswer."""
        out, recent = self._vectors(content), self._recent if self._recent is not None else {}
        asked = [hash(one if isinstance(one, str) else tuple(one)) for one in (
            content if isinstance(content, list) else [content.get("multimodal_data", ())])]
        rows = list(zip([row.tobytes() for row in out], asked))
        now: dict[bytes, set[int]] = {}
        for vector, key in rows:
            now.setdefault(vector, set()).add(key)
        same = [vector for vector, keys in now.items() if len(keys | recent.get(vector, set())) > max(1, len(recent.get(vector, ())))]
        if same and not self._differs(content, same):
            self.doubted += tuple(np.frombuffer(vector, np.float32).astype(np.float16).tobytes() for vector in same if vector in recent)
            raise BadAnswer("the engine gives the same vector for different inputs")
        for vector, key in rows:
            recent[vector] = recent.pop(vector, set()) | {key}
        while len(recent) > RECENT:
            del recent[next(iter(recent))]
        self._recent = recent
        return out

    def _differs(self, content, same: list[bytes]) -> bool:
        """다른 입력에 바이트까지 같은 답이 왔다. 소리 없는 녹음 둘처럼 정말 같은 답일 수 있어 평범한 글과 이 입력을 한 번씩 더 보낸다:
        평범한 글에는 다른 답을, 이 입력에는 같은 답을 해야 맞다."""
        other = self._vectors(["ok" if content != ["ok"] else "no"])[0].tobytes()
        return other not in same and set(same) <= {row.tobytes() for row in self._vectors(content)}

    def _vectors(self, content) -> np.ndarray:
        # 일의 양(글은 토큰 수)과 앞 요청들의 속도로 얼마나 기다릴지 정한다. 짧은 요청은 오가는 시간이 대부분이라 속도를 알 수 없다
        work = max(sum(map(len, content)), MAX_TOKENS // 4) if isinstance(content, list) else MEDIA_WORK
        limit = min(max(PATIENCE * self._pace * work, IDLE_SECONDS), SLOWEST_SECONDS) if self._pace else SLOWEST_SECONDS
        started = time.perf_counter()
        rows = self._ask("/embedding", {"content": content, "embd_normalize": 2}, limit)
        self._pace = max(self._pace, (time.perf_counter() - started) / work)
        try:
            rows = sorted(rows, key=lambda row: row["index"])
            if [row["index"] for row in rows] != list(range(len(content) if isinstance(content, list) else 1)):
                raise BadAnswer("the engine sent the wrong number of vectors")
            with np.errstate(all="ignore"):
                out = np.stack([np.asarray(row["embedding"], dtype=np.float32).reshape(DIM) for row in rows])
                stored = out.astype(np.float16)         # 색인에 적는 꼴. 엔진은 길이를 1로 맞춰 보낸다: 여기서 1이 아니면 잘못 셈한 것이다
                right = np.abs(np.linalg.norm(stored.astype(np.float32), axis=1) - 1) <= 0.01
        except BadAnswer:
            raise
        except Exception as error:      # 어떤 모양의 답이 와도 이 오류 하나로 바꾼다
            raise BadAnswer("the engine sent something that is not a vector") from error
        if not right.all() or (stored == stored[:, :1]).all(axis=1).any():      # 이대로 적으면 그 파일은 영영 찾을 수 없다
            raise BadAnswer("the engine sent a vector that was not computed right")
        return out / np.linalg.norm(out, axis=1, keepdims=True)

    def _embed_or_reject(self, send: Callable[[], np.ndarray], probe: Callable[[], object]) -> np.ndarray:
        """HTTP 오류 응답이 입력 탓인지 엔진 탓인지 가른다. 상태 코드로는 알 수 없어(입력이 문제여도 500이 온다) 같은 종류의
        평범한 입력 `probe`를 보내 본다. 그것이 되면 InputRejected, 안 되면 원래 오류(엔진 장애)를 낸다. 연결 실패는 그대로 낸다."""
        try:
            return send()
        except requests.HTTPError as error:
            try:
                self._embed(probe())
            except requests.HTTPError:
                raise error from None
            raise InputRejected(f"engine rejected this input (HTTP {error.response.status_code})") from error

    def _tokenize(self, text: str) -> list[int]:
        answer = self._ask("/tokenize", {"content": text, "add_special": True, "parse_special": True}, SLOWEST_SECONDS)
        tokens = answer.get("tokens") if isinstance(answer, dict) else None
        if not isinstance(tokens, list) or not tokens or not all(type(token) is int and 0 <= token < 1 << 31 for token in tokens):
            raise BadAnswer("the engine sent something that is not tokens")
        return tokens

    def tokens(self, text: str) -> list[int]:
        """`<bos> text <eos>`, MAX_TOKENS를 넘으면 원본(transformers)처럼 앞부분 + `<eos>`로 자른다."""
        tokens = self._tokenize(text)
        if len(tokens) > MAX_TOKENS:
            tokens = tokens[: MAX_TOKENS - 1] + [self.eos]
        return tokens

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        """프롬프트가 이미 붙은 텍스트들 → (N, 768). 토큰 id로 보내므로 길이 상한이 여기서 정해진다."""
        return self._embed_or_reject(
            lambda: np.concatenate([self._embed(part) for part in _parts([self.tokens(text) for text in texts])]), lambda: ["ok"])

    def embed_image(self, source: "str | image_sizing.Prepared", budget: int = 280) -> np.ndarray:
        """그림 파일, 또는 이미 줄여 둔 그림(image_sizing.prepare)."""
        return self._media(image_sizing.prepare(source, budget), _probe_image)

    def embed_audio(self, path: str) -> np.ndarray:
        return self._media(_first_seconds(path, AUDIO_SECONDS), _probe_audio)

    def _media(self, data: bytes, probe: Callable[[], bytes]) -> np.ndarray:
        def payload(media: bytes) -> dict:
            return {"prompt_string": MEDIA_MARKER, "multimodal_data": [base64.b64encode(media).decode("ascii")]}

        return self._embed_or_reject(lambda: self._embed(payload(data)), lambda: payload(probe()))[0]


chooser = None      # 어느 장치로 띄울지 정하는 것(devices.Chooser). 앱이 켜질 때 넣는다. 없으면 CUDA가 되면 CUDA, 아니면 CPU


def launch(pictures: bool = True, should_stop: Callable[[], bool] | None = None, config: ServerConfig | None = None,
           decide: bool = False):
    """앱이 엔진을 띄우는 한 길. 글로 찾기와 받아쓴 문장은 글만(메모리를 덜 쓴다), 색인과 캡처로 찾기는 그림과 소리까지 쓴다(`pictures`).
    어느 장치로, 어떤 설정으로 띄울지를 고르는 일은 여기에만 둔다. `decide`: 아직 정하지 않았으면 재어 보고 정한다(1분쯤 걸리기도 한다)."""
    if config is None and chooser is not None:
        return chooser.launch(pictures, should_stop, decide)
    return Embedder(config or ServerConfig(media_model=MEDIA_MODEL if pictures else None), should_stop=should_stop)


def doubts(running) -> tuple[bytes, ...]:
    """앞서 맞는 답으로 받았지만 믿을 수 없게 된 벡터들, 색인에 적은 꼴로. 한 번만 준다: 받은 쪽은 그 벡터를 적은 곳을 다시 읽는다."""
    if found := getattr(running, "doubted", ()):
        running.doubted = ()
    return found


def environment() -> dict[str, str]:
    """엔진에 넘길 환경 변수."""
    return {name: value for name, value in os.environ.items() if name.upper() in PASSED or not name.upper().startswith(NOT_PASSED)}


def device_env(device: str) -> dict[str, str]:
    """장치를 정해 띄울 때의 환경 변수. CUDA는 숨긴다: 보이면 쓰지 않아도 그래픽 메모리를 잡고, 죽은 드라이버를 또 건드린다."""
    env = {"CUDA_VISIBLE_DEVICES": "-1"}
    if device != "none":         # 게임 화면에 겹쳐 그리는 프로그램들이 끼워 넣는 층(implicit layer)은 계산에 쓸모없고 가끔 죽는다
        env.update(GGML_BACKEND_PATH=str(VULKAN_DLL), VK_LOADER_LAYERS_DISABLE="~implicit~")
    return env


def _parts(texts: list[list[int]]) -> Iterator[list[list[int]]]:
    """글들을 요청으로 나눈다: 한 요청에 모두 합쳐 MAX_TOKENS까지(글 하나는 늘 이 안이다). 서버는 요청 안의 글을 하나씩 처리하므로 벡터도,
    빠른 PC에서 걸리는 시간도 나누기 전과 같다. 느린 PC에서는 요청 하나가 오래 걸리지 않아 멈춘 것과 가를 수 있다."""
    part: list[list[int]] = []
    for tokens in texts:
        if part and sum(map(len, part)) + len(tokens) > MAX_TOKENS:
            yield part
            part = []
        part.append(tokens)
    if part:
        yield part


def _probe_image() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    side = 6 * image_sizing.POOLING * image_sizing.PATCH
    Image.new("RGB", (side, side), (128, 128, 128)).save(out, "PNG")
    return out.getvalue()


def _probe_audio() -> bytes:
    rate, seconds = 16_000, 2
    tone = np.sin(np.arange(rate * seconds) * 2 * np.pi * 440 / rate) * 8000
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes(tone.astype("<i2").tobytes())
    return out.getvalue()


def control(embedder, part: str, folder: Path) -> None:
    """엔진이 이 종류의 입력을 처리하는지 앱이 가진 시험 자료로 확인한다(안 되면 embed_*의 오류가 그대로 난다). 사용자 파일은 쓰지 않는다.
    앱은 그림을 280토큰까지 줄이고, 소리는 30초, 글은 2048토큰에서 자른다. 시험 자료는 모두 그 상한과 같은 크기라 큰 입력에서만
    멈추는 엔진도 통과하지 못한다(작은 `_probe_*`를 쓰지 않는 이유다). `folder`: 그림·소리를 잠깐 둘 임시 폴더."""
    if part == "image":
        from PIL import Image

        noise = Image.effect_noise((960, 672), 60).convert("RGB")      # 48px 칸 20×14 = 280토큰(스크린샷·PDF 쪽과 같음)
        noise.save(folder / "control.png")
        embedder.embed_image(str(folder / "control.png"), 280)
    elif part == "audio":
        rate = 16_000
        sound = np.random.default_rng(0).normal(0, 3000, rate * AUDIO_SECONDS)
        with wave.open(str(folder / "control.wav"), "wb") as target:
            target.setnchannels(1)
            target.setsampwidth(2)
            target.setframerate(rate)
            target.writeframes(sound.astype("<i2").tobytes())
        embedder.embed_audio(str(folder / "control.wav"))
    else:
        embedder.embed_texts(["The quarterly report lists every pump and valve checked on site. " * 200])


def _first_seconds(path: str, seconds: int) -> bytes:
    """WAV의 앞 `seconds`초. WAV가 아닌 형식은 지금은 그대로 보낸다(30초 자르기는 이후 ffmpeg 단계에서)."""
    data = Path(path).read_bytes()
    try:
        with wave.open(io.BytesIO(data)) as source:
            limit = seconds * source.getframerate()
            if source.getnframes() <= limit:
                return data
            params = source.getparams()
            frames = source.readframes(limit)
    except wave.Error:
        return data
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setparams(params)
        target.writeframes(frames)
    return out.getvalue()


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))
