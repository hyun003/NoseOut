"""엔진을 어느 장치로 돌릴지 정하고, 그래픽카드에 문제가 생기면 CPU로 잇는다 (원본 DigUp에는 없음).

- NVIDIA에서 CUDA가 되면 늘 CUDA다. 아니면 Vulkan으로 쓸 수 있는 그래픽카드를 모두 재어 CPU보다 나은 것 가운데 가장 빠른 것, 없으면 CPU.
- Vulkan은 그림까지 읽는 엔진(색인, 캡처)에만 쓴다. 글로 찾기는 CPU로도 눈에 띄지 않게 빠르고, 그래픽 메모리를 계속 잡고 있거나 노트북의
  외장 그래픽카드를 깨워 두지 않는다.
- 정할 때는 정해 둔 글, 그림, 소리를 읽혀 답이 맞는지(CHECK) 보고 걸린 시간을 CPU와 견준다. 정한 것은 device.json에 적어 두고, 그래픽카드나
  드라이버나 앱이 바뀌었을 때만 다시 정한다. 잰 결과는 그래픽카드마다 따로 적는다: 메모리가 모자라 재지 못한 것만 나중에 다시 본다.
- 어느 길로 켜든(색인, 찾기, 캡처, 받아쓰기) 그래픽카드의 엔진은 답이 맞는지 보고 나서 쓴다(Chooser.confirm). Vulkan은 띄울 때마다, CUDA는 이
  그래픽카드와 드라이버에서 처음 한 번이다. 틀린 카드는 그래픽카드나 드라이버가 바뀔 때까지 쓰지 않는다.
- 그래픽카드에서 안 된 요청은 그 자리에서 CPU로 다시 한다(Carrier). 그래서 드라이버가 죽어도 찾기와 읽기가 이어지고, 파일 탓으로 적히지 않는다.
  CPU로도 안 되면 그때 오류를 낸다: 그다음은 전과 같다(retries.py, SearchService). 엔진을 바꿀 때는 쓰던 것을 먼저 닫는다: 둘이 함께 뜨면
  메모리 8GB인 노트북에서 모자란다.
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import wave
from contextlib import contextmanager
from ctypes import wintypes
from dataclasses import asdict, dataclass, field, fields, replace
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
import requests

from . import engine, image_sizing, pace, prefs, prompts

log = logging.getLogger("noseout")

MODES = {"auto": "자동 (빠른 쪽)", "cpu": "CPU만"}      # 설정에서 고르는 것
FILE = "device.json"
RULES = 2                      # 아래의 기준을 바꾸면 올린다: 모든 PC에서 다시 정한다
CHECK = Path(__file__).with_name("assets") / "device_check.json"      # 맞는 답 (scripts/make_device_check.py)
AGREEMENT = 0.999              # 답이 이만큼 같아야 한다(코사인). 기준 벡터 시험과 같은 값이다
QUICK = 0.5                    # 외장 그래픽카드 하나뿐이고 글, 그림, 소리를 하나씩 읽는 데 이보다 짧으면 CPU와 견주지 않는다: 8코어 데스크톱의 CPU가 2초쯤이다
SHARED_GAIN = 1.5              # 내장 그래픽은 CPU보다 이만큼은 빨라야 쓴다. 화면을 그리는 일과 PC의 메모리를 나눠 쓰고 열도 함께 난다
CARD_MEMORY = 2200             # 그림까지 읽는 엔진이 쓰는 그래픽 메모리(MB). Vulkan으로 재니 1,670~2,030MB였다
SHARED_MEMORY = 4096           # 내장 그래픽은 PC의 메모리를 쓴다. 이만큼(MB) 남아 있지 않으면 CPU로 한다
TRIES = 3                      # 켜지지 않거나 느렸던 그래픽카드를 다시 해 보는 횟수. 한 시간에 한 번까지다
LIST_SECONDS = 30.0
REST, LONGEST_REST = 600.0, 3600.0       # 문제가 생긴 그래픽카드를 쉬게 하는 시간. 되풀이되면 두 배씩 늘린다
SOFTWARE = ("direct3d12", "llvmpipe", "swiftshader", "basic render")      # 그래픽카드가 아니라 CPU나 다른 층으로 흉내 내는 것

TEXT = pace.PROBE              # 걸리는 시간을 어림할 때 재는 글과 같다: 정할 때 잰 값을 거기에도 쓴다 (Chooser.pace)


class WrongAnswers(RuntimeError):
    """그래픽카드가 틀린 답을 냈다."""


class NotNow(RuntimeError):
    """그래픽카드 탓이 아니지만 지금은 쓸 수 없다. 나중에는 될 수 있다. `why`는 Seen.result와 같다."""

    def __init__(self, why: str):
        super().__init__(why)
        self.why = why


@dataclass(frozen=True)
class Card:
    device: str                # 엔진이 부르는 이름: CUDA0, Vulkan0. 장치가 들고 나면 번호가 밀리므로 적어 두지 않는다
    title: str
    free: int                  # MB
    shared: bool = False       # 내장 그래픽

    @property
    def cuda(self) -> bool:
        return self.device.startswith("CUDA")

    @property
    def lack(self) -> str:
        """지금 모자란 것: room(그래픽카드의 메모리) | memory(PC의 메모리). 내장 그래픽은 PC의 메모리를 쓴다."""
        if self.shared:
            return "memory" if self.free < CARD_MEMORY or _free_memory() < SHARED_MEMORY else ""
        return "room" if self.free < CARD_MEMORY else ""


@dataclass(frozen=True)
class Seen:
    """그래픽카드 하나를 재어 본 결과."""
    title: str
    shared: bool
    result: str                # right(쓸 만하다) | slow | wrong(답이 틀렸다) | failed(켜지지 않았다) | 재지 못했다: room, memory (Card.lack),
    #                            gone(보이지 않는다), unsure(답이 맞는지 볼 수 없었다)
    tries: int = 0             # 느리거나 켜지지 않은 것이 되풀이된 횟수
    seconds: float = 0.0       # 시험 입력 셋에 걸린 시간
    text_seconds: float = 0.0  # 그 가운데 글(TEXT)

    @property
    def settled(self) -> bool:
        """그래픽카드나 드라이버나 앱이 바뀔 때까지 다시 재지 않을 것인가. 켜지지 않거나, 느리거나(게임 등이 함께 쓰는 중), 메모리가 모자라거나,
        보이지 않는 것(원격 데스크톱 등)은 그때만의 일일 수 있다."""
        return self.result in ("right", "wrong") or self.result in ("failed", "slow") and self.tries >= TRIES


RESULTS = ("failed", "wrong", "slow", "memory", "room", "unsure", "gone")      # 쓰지 못한 까닭. 앞의 것이 더 중요하다


@dataclass(frozen=True)
class Choice:
    """정한 것. way: cuda | vulkan | cpu, 아직 정하지 않았으면 비어 있다"""
    mark: str = ""
    way: str = ""
    title: str = ""
    shared: bool = False
    nth: int = 0               # 같은 모델이 여럿일 때 그 가운데 몇째인가
    cpu_seconds: float = 0.0   # 견주지 않았으면 0
    cards: dict[str, Seen] = field(default_factory=dict)      # 그래픽카드(_key)마다 잰 결과

    @property
    def seen(self) -> Seen | None:
        """고른 그래픽카드의 결과."""
        return self.cards.get(_key(self.way, self.title, self.shared, self.nth))

    @property
    def lasting(self) -> bool:
        return bool(self.cards or self.way != "cpu") and all(one.settled for one in self.cards.values())

    @property
    def why(self) -> str:
        """더 나은 것을 쓰지 못한 까닭. 그래픽카드가 없으면 none."""
        results = [one.result for one in self.cards.values()]
        return next((why for why in RESULTS if why in results), "" if results or self.way != "cpu" else "none")

    @property
    def tries(self) -> int:
        return max((one.tries for one in self.cards.values()), default=0)


def _key(way: str, title: str, shared: bool, nth: int) -> str:
    return f"{way}:{nth}:{'shared' if shared else 'own'}:{title}"


def _named(found: list[Card]) -> dict[str, Card]:
    """그래픽카드마다 번호가 밀려도 그대로인 이름을 붙인다. 엔진은 이름과 번호만 알려 주므로, 같은 모델이 여럿이면 그 가운데 몇째인지로 가른다."""
    named: dict[str, Card] = {}
    for card in found:
        nth = 0
        while (key := _key("cuda" if card.cuda else "vulkan", card.title, card.shared, nth)) in named:
            nth += 1
        named[key] = card
    return named


def _read(kind, data: dict):
    """적어 둔 것을 되살린다. 칸이 하나라도 없거나 다른 꼴이면 오류를 낸다."""
    found = kind(**data)
    if set(data) != {one.name for one in fields(kind)}:
        raise ValueError("some of it is missing")
    for one in fields(kind):
        value, wanted = data[one.name], {"str": str, "bool": bool, "int": int, "float": float}.get(one.type)
        if wanted and not (type(value) is wanted or wanted is float and type(value) is int) or \
                isinstance(value, (int, float)) and not 0 <= value < math.inf:
            raise ValueError(f"{one.name} is not right")
    return found


# 이 PC의 그래픽카드


def cards(should_stop: Callable[[], bool] | None = None) -> list[Card]:
    """엔진에게 묻는다(0.2초쯤). 그래픽 드라이버를 이 프로세스에 불러오지 않는다: 드라이버가 죽어도 앱은 그대로다."""
    ours = engine.device_env("Vulkan")
    del ours["CUDA_VISIBLE_DEVICES"]        # 여기서는 CUDA도 보여야 한다
    try:
        asking, job = engine.start([str(engine.SERVER_EXE), "-v", "--list-devices"], ours, subprocess.PIPE, subprocess.STDOUT)
    except OSError:
        log.warning("the graphics cards could not be listed", exc_info=True)
        return []
    until = time.monotonic() + LIST_SECONDS
    try:
        while True:
            try:
                return parse_cards(asking.communicate(timeout=0.25)[0].decode("utf-8", "replace"))
            except subprocess.TimeoutExpired:
                if time.monotonic() > until or should_stop and should_stop():
                    log.warning("listing the graphics cards was given up")
                    asking.kill()
                    asking.communicate()
                    return []
    finally:
        if job:
            job.close()


def parse_cards(text: str) -> list[Card]:
    about = {f"Vulkan{number}": (driver, shared == "1") for number, driver, shared in
             re.findall(r"ggml_vulkan: (\d+) = .*\((.*?)\) \| uma: (\d)", text)}
    found = []
    for device, title, free in re.findall(r"^\s+((?:CUDA|Vulkan)\d+): (.*) \(\d+ MiB, (\d+) MiB free\)\s*$", text, re.M):
        driver, shared = about.get(device, ("", False))
        if not any(name in f"{title} {driver}".lower() for name in SOFTWARE):
            found.append(Card(device, title.strip(), int(free), shared))
    return found


def adapters() -> list[str]:
    """PC에 꽂혀 있는 그래픽카드와 그 드라이버 버전. 드라이버를 부르지 않고 Windows에 적힌 것만 읽는다(몇 ms). 원격 데스크톱이 잠깐 만드는 가짜
    화면 장치는 세지 않는다."""
    if os.name != "nt":
        return []

    class Key(ctypes.Structure):
        _fields_ = [("group", ctypes.c_byte * 16), ("number", wintypes.ULONG)]

    api = ctypes.WinDLL("cfgmgr32")
    version = Key((ctypes.c_byte * 16).from_buffer_copy(uuid.UUID("a8b865dd-2e3d-4094-ad97-e593a70c75d6").bytes_le), 3)
    display, present = "{4d36e968-e325-11ce-bfc1-08002be10318}", 0x200 | 0x100       # CM_GETIDLIST_FILTER_CLASS | _PRESENT
    size = wintypes.ULONG()
    if api.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), display, present) or not size.value:
        return []
    names = ctypes.create_unicode_buffer(size.value)
    if api.CM_Get_Device_ID_ListW(display, names, size, present):
        return []
    found = []
    for name in names[:size.value].split("\0"):
        node, kind, length = wintypes.DWORD(), wintypes.ULONG(), wintypes.ULONG(256)
        status, problem, driver = wintypes.ULONG(), wintypes.ULONG(), ctypes.create_unicode_buffer(128)
        if not name.upper().startswith("PCI\\") or api.CM_Locate_DevNodeW(ctypes.byref(node), name, 0):
            continue
        api.CM_Get_DevNode_PropertyW(node, ctypes.byref(version), ctypes.byref(kind), driver, ctypes.byref(length), 0)
        api.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(problem), node, 0)
        found.append(f"{name} {driver.value} {problem.value}")
    return sorted(found)


def fingerprint() -> str:
    """이것이 그대로면 전에 정한 것을 쓴다. 파일은 크기와 시각만 본다(몇 ms)."""
    parts = [str(RULES), *adapters(), *(f"{name}={os.environ.get(name)}" for name in ("CUDA_VISIBLE_DEVICES", "GGML_VK_VISIBLE_DEVICES"))]
    try:                                                        # 엔진은 여러 파일로 되어 있다: ggml.dll, llama-server-impl.dll, ggml-cuda.dll …
        beside = sorted(path for path in engine.SERVER_EXE.parent.iterdir() if path.suffix.lower() in (".dll", ".exe"))
    except OSError:
        beside = []
    for path in (*beside, engine.VULKAN_DLL, engine.TEXT_MODEL, engine.MEDIA_MODEL, engine.ROOT / "VERSION", Path(sys.executable)):
        try:
            stat = path.stat()
            parts.append(f"{path.name} {stat.st_size} {stat.st_mtime_ns}")
        except OSError:
            parts.append(f"{path.name} -")
    return hashlib.sha256("\n".join(parts).encode("utf-8", "replace")).hexdigest()


def nvidia_driver() -> bool:
    """CUDA를 쓰고 있을 수 있는가. 아직 정하지 않은 동안만 본다."""
    return os.environ.get("CUDA_VISIBLE_DEVICES") != "-1" and \
        (Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvcuda.dll").exists()


def _free_memory() -> int:
    """PC에 남은 메모리(MB)."""
    class Status(ctypes.Structure):
        _fields_ = [("length", wintypes.DWORD), ("load", wintypes.DWORD), ("total", ctypes.c_uint64), ("free", ctypes.c_uint64),
                    ("rest", ctypes.c_uint64 * 5)]

    status = Status(length=ctypes.sizeof(Status))
    if os.name != "nt" or not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0
    return status.free >> 20


# 시험


def picture() -> io.BytesIO:
    """사진 한 장(140토큰)과 같은 크기의 정해 둔 그림. 정수로만 셈해 어느 PC에서나 같다."""
    from PIL import Image

    y, x = np.mgrid[0:480, 0:672]
    layers = ((x * 255) // 671, (y * 255) // 479, np.where((x - 240) ** 2 + (y - 220) ** 2 < 130 ** 2, 230, (x // 48 + y // 48) % 2 * 90 + 40))
    out = io.BytesIO()
    Image.fromarray(np.stack(layers, axis=-1).astype(np.uint8)).save(out, "PNG")
    out.seek(0)
    return out


def sound() -> bytes:
    """정해 둔 소리 5초: 낮은 음에서 높은 음으로 올라간다."""
    rate = 16_000
    time_axis = np.arange(rate * 5) / rate
    out = io.BytesIO()
    with wave.open(out, "wb") as target:
        target.setnchannels(1)
        target.setsampwidth(2)
        target.setframerate(rate)
        target.writeframes((8000 * np.sin(2 * np.pi * (200 * time_axis + 120 * time_axis ** 2))).astype("<i2").tobytes())
    return out.getvalue()


KINDS = ("text", "picture", "sound")


def answers(running, kinds: tuple[str, ...] = KINDS) -> dict[str, tuple[np.ndarray, float]]:
    """시험 입력마다 (답, 걸린 시간)."""
    asks = {"text": lambda: running.embed_texts([prompts.document(TEXT)])[0], "picture": lambda: running.embed_image(picture(), 140),
            "sound": lambda: running._media(sound(), engine._probe_audio)}
    found = {}
    for name in kinds:
        started = time.perf_counter()
        vector = asks[name]()
        found[name] = vector, time.perf_counter() - started
    return found


def right_answers() -> dict[str, np.ndarray]:
    """맞는 답. 파일이 없거나 깨졌으면 NotNow: 확인하지 못하는 그래픽카드는 쓰지 않는다."""
    try:
        found = {name: np.asarray(json.loads(CHECK.read_text(encoding="utf-8"))[name], np.float32).reshape(engine.DIM) for name in KINDS}
        if not all(abs(np.linalg.norm(vector) - 1) < 0.01 for vector in found.values()):
            raise ValueError("not unit vectors")
        return found
    except Exception as problem:
        log.warning("the right answers could not be read", exc_info=True)
        raise NotNow("unsure") from problem


@contextmanager
def _closing_on(stop: Callable[[], bool], running) -> Iterator[None]:
    """시험하는 사이에 멈추라고 하면 답을 기다리지 않고 그 엔진을 끊는다: 처음 쓰는 그래픽카드는 답이 수십 초 뒤에 오기도 한다."""
    done = threading.Event()

    def watch() -> None:
        while not done.wait(0.25):
            if stop():
                return running.close()

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield
    finally:
        done.set()


def check(running, kinds: tuple[str, ...] = KINDS) -> dict[str, float]:
    """답이 맞는지 보고 걸린 시간을 준다. 틀리면 WrongAnswers."""
    right, seconds = right_answers(), {}
    for name, (vector, spent) in answers(running, kinds).items():
        same = engine.cosine(vector, right[name]) if np.shape(vector) == (engine.DIM,) else np.nan
        if not same >= AGREEMENT:
            raise WrongAnswers(f"the {name} answer is off: cosine {same:.5f}")
        seconds[name] = spent
    return seconds


def _config(pictures: bool, device: str = "") -> engine.ServerConfig:
    return engine.ServerConfig(media_model=engine.MEDIA_MODEL if pictures else None, device=device)


class _Rest:
    """문제가 생긴 그래픽카드 하나를 쉬게 하는 일."""

    def __init__(self):
        self.troubles = 0
        self.until = 0.0
        self.worked = 0.0          # 마지막 문제 뒤로 문제없이 일한 시간(초). 쉬거나 놀고 있던 시간은 세지 않는다


class Chooser:
    """무엇으로 돌릴지 정하고 기억한다. 앱에 하나이고 여러 스레드가 함께 쓴다."""

    def __init__(self, folder: Path, only_cpu: bool = False):
        self.path = Path(folder) / FILE
        self._only_cpu = only_cpu
        self.turn = 0                        # 사용자가 바꾸거나 답이 틀린 카드를 뺄 때마다 는다: 열린 엔진들이 다음 요청에서 다시 본다
        self.choice = Choice()
        self.settling = False
        self.lacking = ""                    # 정한 그래픽카드를 마지막으로 띄울 때 쓸 수 없던 까닭 (NotNow.why)
        self.carriers: list[Carrier] = []    # 열려 있는 엔진들
        self.changed: Callable[[], None] = lambda: None      # 정했거나 쓰는 것이 바뀌었다 (App이 넣는다). 어느 스레드에서나 불린다
        self.looked = False                  # 켠 뒤로 정해 보았다. 정하지 못했어도 참이다
        self._lock = threading.Lock()        # 정하는 동안
        self._again_at = 0.0                 # 그때만의 일일 수 있는 것은 이때 다시 정한다
        self._unsure = False                 # CPU와 견주지 못했다: 이번에만 쓴다
        self._rests: dict[str, _Rest] = {}   # 그래픽카드(target)마다
        try:
            if self.path.stat().st_size > 1 << 20:
                raise ValueError("too long")
            saved = _read(Choice, json.loads(self.path.read_text(encoding="utf-8")))
            saved = replace(saved, cards={key: _read(Seen, one) for key, one in saved.cards.items()})
            if saved.way not in ("cuda", "vulkan", "cpu", "") or any(one.result not in ("right", *RESULTS) for one in saved.cards.values()) or \
                    saved.way in ("cuda", "vulkan") and not (saved.title and saved.seen and saved.seen.result == "right"):
                raise ValueError("it does not say what was chosen")
            if saved.mark == fingerprint():
                self.choice = saved
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001      (어떻게 망가져 있어도 앱은 켜진다: 다시 정한다)
            log.warning("the remembered device could not be read", exc_info=True)
        self._confirmed = self.choice.mark if self.choice.way == "cuda" else ""      # CUDA의 답이 맞는 것을 본 그래픽카드와 드라이버

    @property
    def only_cpu(self) -> bool:
        """사용자가 'CPU만'을 골랐다. 도는 중에 바꿔도 재던 것을 멈추고 다음 요청부터 통한다."""
        return self._only_cpu

    @only_cpu.setter
    def only_cpu(self, value: bool) -> None:
        if value != self._only_cpu:
            self._only_cpu = value
            self.turn += 1

    # 정하기

    def settle(self, should_stop: Callable[[], bool] | None = None) -> None:
        """아직 정하지 않았거나 그래픽카드, 드라이버, 앱이 바뀌었으면 정한다. 정하지 못해도 오류를 내지 않는다: CPU로 돈다."""
        turn = self.turn

        def stop() -> bool:
            return should_stop is not None and should_stop() or self.turn != turn

        while not self._lock.acquire(timeout=0.25):
            if stop():
                return
        try:
            mark, before = fingerprint(), self.choice
            if self.only_cpu or before.mark == mark and before.way and (
                    before.lasting and not self._unsure or time.monotonic() < self._again_at):
                return
            self.settling = True
            found, sure = self._decide(mark, before if before.mark == mark else Choice(mark), stop)
            if stop() or found is None:
                return
            if before.mark != mark:
                self._rests.clear()
            self.choice, self._again_at, self._unsure, self.lacking = found, time.monotonic() + LONGEST_REST, not sure, ""
            self._confirmed = mark if found.way == "cuda" else ""
            log.info("device: %s", {k: v for k, v in asdict(found).items() if k != "mark"})
            if sure:
                self._remember(found)
        except Exception:  # noqa: BLE001      (엔진이나 모델 파일이 없는 것도 여기로 온다: 띄울 때 사용자에게 알린다)
            log.warning("no device was chosen", exc_info=True)
        finally:
            self.settling, self.looked = False, True
            self._lock.release()
            self._tell()

    def _tell(self) -> None:
        """알리다 난 오류로, CPU가 이어받은 요청까지 실패하게 하지 않는다: 앱을 끄는 동안에는 받을 창이 이미 없을 수 있다."""
        try:
            self.changed()
        except Exception:  # noqa: BLE001
            log.warning("the device change could not be told", exc_info=True)

    def _remember(self, found: Choice) -> None:
        try:
            prefs.atomic_write(self.path, json.dumps(asdict(found), ensure_ascii=False, indent=1))
        except OSError:
            log.warning("the chosen device could not be saved", exc_info=True)      # 다음에 앱을 켰을 때 다시 정한다

    def _decide(self, mark: str, before: Choice, stop: Callable[[], bool]) -> tuple[Choice | None, bool]:
        """(정한 것, 기억할 것인가). `before`: 이 그래픽카드와 드라이버에서 전에 잰 것. 더 잴 까닭이 없는 카드는 그 결과를 그대로 쓴다."""
        found = _named(cards(stop))
        if stop():
            return None, False
        # 전에 잰 카드가 지금 보이지 않는다(원격 데스크톱 등). 틀린 것은 돌아와도 틀린 것이다
        seen = {key: one if one.result == "wrong" else replace(one, result="gone") for key, one in before.cards.items() if key not in found}
        try:
            right_answers()
        except NotNow:
            return Choice(mark, "cpu", cards={key: Seen(card.title, card.shared, "unsure") for key, card in found.items()}), False
        fresh: dict[str, Seen] = {}
        for key in [key for key, card in found.items() if card.cuda][:1]:
            was = before.cards.get(key)
            if was is not None and was.settled and was.result != "right":
                seen[key] = was
                continue
            seen[key] = fresh[key] = self._measure(found[key], was, stop)
            if seen[key].result == "right":      # CUDA는 다른 것과 견주지 않는다: 전과 같다
                return Choice(mark, "cuda", found[key].title, cards={key: seen[key]}), True
        ours = {key: card for key, card in found.items() if not card.cuda}
        for key in sorted(ours, key=lambda key: (ours[key].shared, -ours[key].free)):
            if stop():
                return None, False
            was = before.cards.get(key)
            if was is not None and was.settled:
                seen[key] = was
            elif why := ours[key].lack:
                seen[key] = Seen(ours[key].title, ours[key].shared, why, was.tries if was else 0)
            else:
                seen[key] = fresh[key] = self._measure(ours[key], was, stop)
        if stop():
            return None, False
        timed = {key: seen[key] for key in ours if seen[key].result in ("right", "slow") and seen[key].seconds}
        alone = len(ours) == 1 and all(not one.shared and one.seconds < QUICK for one in timed.values())
        cpu, sure = 0.0 if fresh else before.cpu_seconds, True
        # 답이 맞은 카드가 하나도 없으면, 틀린 것이 카드인지 맞는 답이나 모델인지도 CPU로 가린다
        if not cpu and (timed and not alone or not timed and any(one.result == "wrong" for one in fresh.values())):
            measured, _ = self._try(_config(True, "none"), "CPU", 1, stop)
            if stop():
                return None, False
            cpu, sure = sum(measured.values()) if measured else 0.0, measured is not None
        if not sure and not timed:
            seen.update((key, replace(one, result="unsure")) for key, one in fresh.items() if one.result == "wrong")
        good = {key for key, one in timed.items() if not cpu or one.seconds * (SHARED_GAIN if one.shared else 1.0) < cpu}
        for key, one in timed.items():
            # 더 나은 카드가 있으면 느린 내장 그래픽을 다시 재지 않는다
            slow = TRIES if good and one.shared else min(one.tries + 1, TRIES) if key in fresh or one.result == "right" else one.tries
            seen[key] = replace(one, result="right", tries=0) if key in good else replace(one, result="slow", tries=slow)
        return self._pick(mark, seen, cpu, {key: found[key] for key in good}), sure

    @staticmethod
    def _pick(mark: str, seen: dict[str, Seen], cpu: float, among) -> Choice:
        """CPU보다 나은 것들(`among`) 가운데 가장 빠른 것."""
        best = min(among, key=lambda key: seen[key].seconds, default=None)
        if best is None:
            return Choice(mark, "cpu", cpu_seconds=cpu, cards=seen)
        return Choice(mark, "vulkan", seen[best].title, seen[best].shared, int(best.split(":")[1]), cpu, seen)

    def _measure(self, card: Card, was: Seen | None, stop: Callable[[], bool]) -> Seen:
        tries = was.tries if was else 0
        seconds, why = self._try(_config(True, "" if card.cuda else card.device), card.title, 1 if card.cuda else 2, stop)
        if seconds:
            return Seen(card.title, card.shared, "right", tries, sum(seconds.values()), seconds["text"])
        if card.cuda and why == "failed" and card.lack:
            why = card.lack
        return Seen(card.title, card.shared, why, tries + (why == "failed"))

    def _try(self, config: engine.ServerConfig, title: str, rounds: int, stop: Callable[[], bool]) -> tuple[dict[str, float] | None, str]:
        """엔진을 띄워 시험한다: (종류마다 걸린 시간, 안 되면 까닭). Vulkan은 처음 한 번 셰이더를 만드느라 몇십 초 걸리므로 첫 번은 버린다."""
        try:
            with engine.Embedder(config, should_stop=stop) as running, _closing_on(stop, running):
                check(running)
                times = [check(running) for _ in range(rounds)]
        except (WrongAnswers, engine.BadAnswer) as problem:
            log.warning("%s (%s) is not used: %s", title, config.device or "CUDA", problem)
            return None, "wrong"
        except FileNotFoundError:                                      # 엔진이나 모델 파일이 없다: 그래픽카드 탓이 아니다
            raise
        except Exception as problem:  # noqa: BLE001      (무엇이 잘못되었든 그 카드만 쓰지 않는다)
            if not stop():
                log.warning("%s (%s) did not work", title, config.device or "CUDA", exc_info=problem)
            return None, "failed"
        return {name: min(one[name] for one in times) for name in times[0]}, ""

    # 띄우기

    def launch(self, pictures: bool, should_stop: Callable[[], bool] | None = None, decide: bool = False) -> "Carrier":
        """`decide`: 아직 정하지 않았으면 정한다. 색인만 그렇게 한다: 찾는 사람을 기다리게 하지 않는다."""
        turn = self.turn
        if decide:
            self.settle(should_stop)
        made = Carrier(self, pictures, should_stop, decide)
        made.turn = turn                     # 정하는 사이에 바뀌어 그만두었으면 첫 요청에서 다시 정한다
        return made

    def target(self, pictures: bool) -> str:
        """이 엔진을 돌릴 그래픽카드: cuda, Vulkan이면 그 카드의 이름(_key). CPU면 비어 있다."""
        choice = self.choice
        if self._only_cpu:
            return ""
        if choice.way == "vulkan":
            return _key("vulkan", choice.title, choice.shared, choice.nth) if pictures else ""
        if choice.way == "cuda" or not choice.way and nvidia_driver() and \
                not any(key.startswith("cuda:") and one.result == "wrong" for key, one in choice.cards.items()):
            return "cuda"
        return ""

    def resting(self, target: str) -> bool:
        return target in self._rests and time.monotonic() < self._rests[target].until

    def card_config(self, target: str, pictures: bool, should_stop: Callable[[], bool] | None = None) -> engine.ServerConfig:
        """그래픽카드로 띄울 설정. 지금 쓸 수 없으면 NotNow."""
        if target == "cuda":
            if self._confirmed != fingerprint():
                right_answers()
            return _config(pictures)
        right_answers()
        card = _named(cards(should_stop)).get(target)
        if card is None or card.lack:
            raise NotNow(card.lack if card else "gone")
        return _config(pictures, card.device)

    def confirm(self, running, target: str) -> None:
        """그래픽카드로 띄운 엔진은 모두 여기를 지나야 쓴다. 답이 틀리면 WrongAnswers나 BadAnswer. CUDA는 이 그래픽카드와 드라이버에서 처음 한 번,
        짧은 글 하나만 본다."""
        if target != "cuda":
            check(running)
        elif self._confirmed != (mark := fingerprint()):
            check(running, ("text",))
            self._confirmed = mark

    def exclude(self, target: str, should_stop: Callable[[], bool] | None = None) -> None:
        """답이 틀린 그래픽카드를 그래픽카드나 드라이버가 바뀔 때까지 뺀다. 전에 잰 다른 카드가 있으면 그것을 쓰고, 없으면 다음에 다시 정한다."""
        mark = fingerprint()
        choice = self.choice if self.choice.mark == mark else Choice(mark)
        if target == "cuda":
            target, title = next(((key, card.title) for key, card in _named(cards(should_stop)).items() if card.cuda), (_key("cuda", "", False, 0), ""))
            shared = False
        else:
            title, shared = self.choice.title, self.choice.shared
        seen = {**choice.cards, target: Seen(title, shared, "wrong")}
        found = self._pick(mark, seen, choice.cpu_seconds, [key for key, one in seen.items() if key.startswith("vulkan:") and one.result == "right"])
        self.choice = replace(found, way="") if found.way == "cpu" and target.startswith("cuda:") else found
        log.warning("%s gives wrong answers and is not used any more", title or "the graphics card")
        self._remember(self.choice)
        self.turn += 1
        self._tell()

    def trouble(self, target: str, at_once: bool = False, doubt: bool = False) -> None:
        """그래픽카드에서 안 된 것이 CPU로는 됐다. 처음 한 번은 바로 다시 쓰고(드라이버 업데이트 등) 되풀이되면 쉬게 한다. 켜지지 않거나 답이
        없어 오래 기다렸으면(`at_once`) 처음부터 쉬게 한다. `doubt`: 이상한 답을 냈다. CUDA도 다시 확인하고 쓴다."""
        rest = self._rests.setdefault(target, _Rest())
        if rest.worked > LONGEST_REST:
            rest.troubles = 0
        rest.troubles += 1
        rest.worked = 0.0
        times = rest.troubles - (0 if at_once else 1)
        rest.until = time.monotonic() + (min(REST * 2 ** min(times - 1, 9), LONGEST_REST) if times else 0.0)
        if doubt and target == "cuda":
            self._confirmed = ""
        self._tell()

    def worked(self, target: str, seconds: float) -> None:
        if target in self._rests:
            self._rests[target].worked += seconds

    # 알리기

    @property
    def text_seconds(self) -> float:
        """정한 그래픽카드가 글(TEXT) 하나를 읽는 시간(초). CPU로 정했거나 아직 모르면 0."""
        return self.choice.seen.text_seconds if self.choice.seen else 0.0

    @property
    def undecided(self) -> bool:
        """무엇으로 읽을지 곧 정해진다."""
        return not self._only_cpu and (self.settling or not self.choice.way and not self.looked)

    def pace(self, searching: float | None) -> float | None:
        """파일을 읽을 장치의 빠르기(pace.probe와 같은 글). `searching`은 글로 찾는 엔진으로 잰 값이다(아직 재지 않았으면 None). 둘이 같은
        장치를 쓰면 그것이고, 읽는 것만 그래픽카드거나 아직 재지 않았으면 정할 때 잰 값이다. 아직 정하지 않았으면 None: 숫자를 지어내지 않는다."""
        if self._only_cpu:
            return searching
        if self.settling or not self.choice.way:
            return None
        reading = self.target(True)
        if reading and (self.lacking or self.resting(reading)):          # 지금은 CPU로 읽는다
            return searching if not self.target(False) else None         # 찾는 엔진은 그래픽카드로 쟀을 수 있다
        return (searching if reading == self.target(False) else None) or self.text_seconds or None

    def said(self) -> str:
        """설정의 상태에 보일 한 줄: 파일을 지금 무엇으로 읽는가. 열린 엔진이 있으면 정한 것이 아니라 그 엔진이 실제로 쓰는 것을 적는다."""
        choice, reading = self.choice, sorted((one for one in list(self.carriers) if one.pictures), key=lambda one: not one.decides)
        now = reading[0].target if reading else None
        card = _name(choice.title, choice.shared, "로")
        if now:
            used = card if now == self.target(True) else _name(reading[0].title, reading[0].shared, "로")
            return f"지금은 {used} 읽습니다. 다음 파일부터 CPU로만 읽습니다." if self._only_cpu else f"{used} 읽습니다."
        if self._only_cpu:
            return "CPU로만 읽습니다."
        if self.settling:
            return "어느 쪽이 빠른지 재는 중입니다."
        if choice.way == "cpu":
            return " ".join(["CPU로 읽습니다.", *_reasons(choice.cards)])
        wanted = self.target(True)
        if not wanted or not choice.way:
            return "파일을 읽기 시작할 때 정합니다." if now is None else "지금은 CPU로 읽습니다. 다음에 파일을 읽기 시작할 때 다시 정합니다."
        if self.lacking:
            return " ".join(["지금은 CPU로 읽습니다.", *_reasons({"": Seen(choice.title, choice.shared, self.lacking)})])
        if self.resting(wanted) or reading and reading[0].troubled:
            return f"지금은 CPU로 읽습니다. {_name(choice.title, choice.shared, '에')} 문제가 있어 잠시 뒤 다시 써 봅니다."
        return f"지금은 CPU로 읽습니다. 다음 파일부터 {card} 읽습니다." if reading else f"{card} 읽습니다."


def _name(title: str, shared: bool, josa: str) -> str:
    """이름과 조사. '내장 그래픽'만 받침이 있다."""
    name = ("내장 그래픽" if shared else "그래픽카드") + (f"({title})" if title else "")
    return name + ({"로": "으로", "를": "을", "가": "이"}.get(josa, josa) if shared else josa)


def _reasons(cards: dict[str, Seen]) -> list[str]:
    """쓰지 못한 까닭을 그래픽카드마다 그 이름으로. CUDA와 Vulkan으로 두 번 보이는 카드는 나중 것만. 같은 모델이 여럿이면 저마다의 까닭을 말한다."""
    if not cards:
        return ["쓸 수 있는 그래픽카드가 없습니다."]
    updatable = ("wrong", "failed")          # 드라이버 이야기가 그 카드 바로 뒤에 오게 맨 나중에 말한다
    last = {key.partition(":")[2]: one for key, one in cards.items()}       # _key에서 길(CUDA, Vulkan)만 뺀 것
    said = [{"slow": "{로} 읽는 것보다 낫습니다.", "room": "{의} 메모리가 모자랍니다.", "memory": "PC의 메모리가 모자라 {를} 쓰지 않습니다.",
             "wrong": "{의} 계산이 맞지 않습니다.", "failed": "{를} 쓰지 못했습니다.", "gone": "{가} 연결되어 있지 않습니다.",
             "unsure": "{의} 계산이 맞는지 확인하지 못했습니다."}[one.result].format_map({josa: _name(one.title, one.shared, josa) for josa in "로의를가"})
            for one in sorted(last.values(), key=lambda one: one.result in updatable) if one.result != "right"]
    if any(one.result in updatable for one in last.values()):
        said.append("드라이버를 업데이트하면 쓸 수 있을지도 모릅니다.")
    return list(dict.fromkeys(said))


class Carrier:
    """엔진 하나처럼 쓴다. 그래픽카드에서 안 된 요청은 CPU로 다시 하고, 그래픽카드가 쉬는 때가 지나면 돌아간다."""

    cancelled: Callable[[], bool] = staticmethod(lambda: False)

    def __init__(self, chooser: Chooser, pictures: bool, should_stop: Callable[[], bool] | None = None, decides: bool = False):
        self._chooser, self.pictures, self._should_stop, self.decides = chooser, pictures, should_stop, decides
        self._engine, self.closed = None, False
        self.target = ""                    # 지금 쓰는 그래픽카드 (Chooser.target). CPU면 비어 있다
        self.title, self.shared, self.troubled = "", False, False
        self.doubted: tuple[bytes, ...] = ()       # engine.doubts
        self._recent: dict = {}             # 다시 띄운 엔진도 앞 엔진의 답과 견준다 (Embedder._recent)
        self.turn, self._not_before, self._suspect = chooser.turn, 0.0, ""
        wanted = chooser.target(pictures)
        if not wanted or chooser.resting(wanted) or not self._card(wanted):
            self._cpu()
        chooser.carriers.append(self)

    @property
    def on_card(self) -> bool:
        return bool(self.target)

    @property
    def process(self):
        return self._engine.process

    def _stopping(self) -> bool:
        """`should_stop`은 처음 띄울 때만 본다(engine.Embedder와 같다): 색인의 '중지'는 읽던 파일을 끝까지 읽는다."""
        return self.closed or self.cancelled() or self._engine is None and self._should_stop is not None and self._should_stop()

    def _start(self, config: engine.ServerConfig):
        started = engine.Embedder(config, should_stop=self._stopping)
        started.cancelled, started._recent = self._stopping, self._recent
        return started

    def _use(self, running, target: str) -> None:
        self._engine, self.target, self.troubled = running, target, False
        if self.closed:                     # 켜지는 사이에 닫았다: 닫은 쪽은 이 엔진을 보지 못했다
            running.close()

    def _leave(self) -> None:
        """쓰던 엔진을 닫는다."""
        if self._engine is not None:
            self._engine.close()

    def _cpu(self) -> None:
        first = self._should_stop if self._engine is None else None          # 처음 띄우는 것이면 확인하는 동안에도 본다 (_stopping)
        self._leave()
        self._use(self._start(_config(self.pictures, "none")), "")
        suspect, self._suspect = self._suspect, ""
        if suspect and not self._stopping():
            try:
                # CPU는 맞는 답을 낸다: 틀린 것은 모델이나 맞는 답의 파일이 아니라 그래픽카드다
                with _closing_on(lambda: self._stopping() or first is not None and first(), self._engine):
                    check(self._engine, ("text",))
            except Exception:  # noqa: BLE001      (CPU의 문제는 다음 요청이 알린다)
                log.warning("the CPU does not give the right answer either", exc_info=True)
            else:
                self._chooser.exclude(suspect, self._stopping)

    def _card(self, target: str) -> bool:
        """그래픽카드로 띄운다. 안 되면 까닭을 적고 False: 부른 쪽이 CPU로 잇는다. 쓰던 엔진은 쓸 수 있는 것을 본 뒤, 띄우기 전에 닫는다."""
        chooser, started = self._chooser, None
        try:
            choice, config = chooser.choice, chooser.card_config(target, self.pictures, self._stopping)
            self._leave()
            started = self._start(config)
            with _closing_on(self._stopping, started):
                chooser.confirm(started, target)
        except Exception as problem:  # noqa: BLE001      (무엇이 잘못되었든 그 엔진을 닫고 CPU로 잇는다)
            if started is not None:
                started.close()
            elif isinstance(problem, FileNotFoundError):
                raise                        # 엔진이나 모델 파일이 없다: CPU로도 같다
            if self._stopping():
                raise RuntimeError("llama-server startup stopped") from problem
            if isinstance(problem, NotNow):  # 그래픽카드 탓이 아니다: 이 엔진만 잠시 뒤 다시 본다
                log.info("using the CPU for now: %s", problem)
                chooser.lacking, self._not_before = problem.why, time.monotonic() + REST
                return False
            log.warning("the graphics card could not be used; using the CPU", exc_info=problem)
            chooser.trouble(target, at_once=True)
            self._suspect = target if isinstance(problem, (WrongAnswers, engine.BadAnswer)) else ""
            return False
        if self.pictures:
            chooser.lacking = ""
        self.title, self.shared = choice.title, choice.shared
        self._use(started, target)
        return True

    def _ready(self):
        """지금 쓸 엔진. 그사이 사용자가 바꾸었거나, 정한 그래픽카드가 달라졌거나, 쉬던 그래픽카드를 다시 쓸 때가 됐으면 바꾼다. 글만 쓰는 엔진은
        CPU로도 빠르므로 쉬던 그래픽카드로 찾는 사람을 기다리게 하며 돌아가지 않는다: 다음에 켤 때 그래픽카드로 켠다."""
        before, chooser = self._engine, self._chooser
        if before.closed or self._stopping():
            return before
        moved, self.turn = chooser.turn != self.turn, chooser.turn
        try:
            if moved and self.decides and not chooser.only_cpu and not chooser.choice.way:
                self._leave()               # 재는 동안 메모리를 함께 쓰지 않는다
                chooser.settle(lambda: self._stopping() or self._should_stop is not None and self._should_stop())
            wanted = chooser.target(self.pictures)
            if self.target:
                change = wanted != self.target
            else:
                change = wanted and not chooser.resting(wanted) and (moved or self.pictures and time.monotonic() >= self._not_before)
            if change or before.closed:
                if not (wanted and not chooser.resting(wanted) and self._card(wanted)) and (self.target or before.closed):
                    self._cpu()
        except (RuntimeError, OSError) as error:       # 요청을 받고 띄우는 것이다: 부른 쪽은 요청의 오류만 안다
            raise requests.ConnectionError("the engine could not be started again") from error
        return self._engine

    def _ask(self, ask: Callable[[object], object]):
        running, started = self._ready(), time.monotonic()
        try:
            answer = ask(running)
        except (requests.RequestException, engine.InputRejected) as error:
            self.doubted += engine.doubts(running)
            if not self.target or self._stopping():
                raise
            return self._again(ask, error)
        if self.target:
            self._chooser.worked(self.target, time.monotonic() - started)
        return answer

    def _again(self, ask: Callable[[object], object], error: Exception):
        """그래픽카드에서 안 된 요청을 CPU로 다시 한다. CPU로는 되면 그래픽카드 탓이고, CPU로도 안 되면 입력 탓이거나 엔진 파일 탓이다."""
        card, target, refused = self._engine, self.target, isinstance(error, engine.InputRejected)
        keep = refused and _free_memory() >= SHARED_MEMORY       # 입력만 거절한 엔진은 살아 있다. 메모리가 넉넉하면 두었다가 이어 쓴다
        log.warning("the graphics card failed on a request; trying the CPU", exc_info=error)
        if not keep:
            card.close()
        try:
            running = self._start(_config(self.pictures, "none"))
        except (RuntimeError, OSError):
            if not self._stopping():
                log.warning("the CPU engine did not start either", exc_info=True)
            raise error from None
        self._use(running, "")
        try:
            answer = ask(running)
        except BaseException:
            self.doubted += engine.doubts(running)
            if keep:
                running.close()
                self._use(card, target)
            raise
        if keep:
            card.close()
        self.troubled = True
        self._chooser.trouble(target, at_once=isinstance(error, requests.Timeout), doubt=isinstance(error, engine.BadAnswer))
        return answer

    def tokens(self, text: str) -> list[int]:
        return self._ask(lambda running: running.tokens(text))

    def embed_texts(self, texts: list[str]) -> np.ndarray:
        return self._ask(lambda running: running.embed_texts(texts))

    def embed_image(self, source, budget: int = 280) -> np.ndarray:
        small = image_sizing.prepare(source, budget)
        return self._ask(lambda running: running.embed_image(small, budget))

    def embed_audio(self, path: str) -> np.ndarray:
        return self._ask(lambda running: running.embed_audio(path))

    def close(self) -> None:
        self.closed = True
        if self in self._chooser.carriers:
            self._chooser.carriers.remove(self)
        self._engine.close()

    def __enter__(self) -> "Carrier":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
