"""엔진을 어느 장치로 돌릴지 정하고, 그래픽카드에 문제가 생기면 CPU로 잇는다 (원본 DigUp에는 없음).

- NVIDIA에서 CUDA가 되면 늘 CUDA다. 아니면 Vulkan으로 쓸 수 있는 그래픽카드 가운데 가장 빠른 것, 그것이 CPU보다 낫지 않으면 CPU.
- Vulkan은 그림까지 읽는 엔진(색인, 캡처)에만 쓴다. 글로 찾기는 CPU로도 눈에 띄지 않게 빠르고, 그래픽 메모리를 계속 잡고 있거나 노트북의
  외장 그래픽카드를 깨워 두지 않는다.
- 정할 때는 정해 둔 글, 그림, 소리를 읽혀 답이 맞는지(CHECK) 보고 걸린 시간을 CPU와 견준다. 정한 것은 device.json에 적어 두고, 그래픽카드나
  드라이버나 앱이 바뀌었을 때만 다시 정한다.
- 그래픽카드에서 안 된 요청은 그 자리에서 CPU로 다시 한다(Carrier). 그래서 드라이버가 죽어도 찾기와 읽기가 이어지고, 파일 탓으로 적히지 않는다.
  CPU로도 안 되면 그때 오류를 낸다: 그다음은 전과 같다(retries.py, SearchService).
"""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import logging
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
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Callable, Iterator

import numpy as np
import requests

from . import engine, image_sizing, prefs, prompts

log = logging.getLogger("noseout")

MODES = {"auto": "자동 (빠른 쪽)", "cpu": "CPU만"}      # 설정에서 고르는 것
FILE = "device.json"
RULES = 1                      # 아래의 기준을 바꾸면 올린다: 모든 PC에서 다시 정한다
CHECK = Path(__file__).with_name("assets") / "device_check.json"      # 맞는 답 (scripts/make_device_check.py)
AGREEMENT = 0.999              # 답이 이만큼 같아야 한다(코사인). 기준 벡터 시험과 같은 값이다
QUICK = 0.5                    # 글, 그림, 소리를 하나씩 읽는 데 이보다 짧으면 CPU와 견주지 않는다: 8코어 데스크톱의 CPU가 2초쯤이다
SHARED_GAIN = 1.5              # 내장 그래픽은 CPU보다 이만큼은 빨라야 쓴다. 화면을 그리는 일과 PC의 메모리를 나눠 쓰고 열도 함께 난다
CARD_MEMORY = 2200             # 그림까지 읽는 엔진이 쓰는 그래픽 메모리(MB). Vulkan으로 재니 1,670~2,030MB였다
SHARED_MEMORY = 4096           # 내장 그래픽은 PC의 메모리를 쓴다. 이만큼(MB) 남아 있지 않으면 CPU로 한다
TRIES = 3                      # 켜지지 않거나 느렸던 그래픽카드를 다시 해 보는 횟수. 한 시간에 한 번까지다
LIST_SECONDS = 30.0
REST, LONGEST_REST = 600.0, 3600.0       # 문제가 생긴 그래픽카드를 쉬게 하는 시간. 되풀이되면 두 배씩 늘린다
SOFTWARE = ("direct3d12", "llvmpipe", "swiftshader", "basic render")      # 그래픽카드가 아니라 CPU나 다른 층으로 흉내 내는 것

# 이 PC의 빠르기를 어림할 때도 쓸 수 있는 글 (Chooser.text_seconds)
TEXT = ("지난 분기의 매출과 이번 분기의 계획을 견주어 보고, 담당하는 사람과 마칠 날을 정했다. "
        "The quarterly report compares the budget with the actual spending of each team. ") * 12


class WrongAnswers(RuntimeError):
    """그래픽카드가 틀린 답을 냈다."""


class NoRoom(RuntimeError):
    """그래픽카드가 지금 없거나 메모리가 모자라다. 나중에는 될 수 있다."""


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
    def room(self) -> bool:
        return self.free >= CARD_MEMORY and (not self.shared or _free_memory() >= SHARED_MEMORY)


@dataclass(frozen=True)
class Choice:
    """정한 것. way: cuda | vulkan | cpu"""
    mark: str = ""
    way: str = ""
    title: str = ""
    shared: bool = False
    why: str = ""              # 더 나은 것을 쓰지 못한 까닭: none(그래픽카드 없음) | slow | wrong | failed | room
    seconds: float = 0.0       # 시험 입력 셋에 걸린 시간
    cpu_seconds: float = 0.0   # 견주지 않았으면 0
    text_seconds: float = 0.0  # 그 가운데 글(TEXT)
    tries: int = 0

    @property
    def lasting(self) -> bool:
        """그래픽카드나 드라이버나 앱이 바뀔 때까지 쓸 것인가. 그래픽카드가 켜지지 않거나, 느리거나(게임 등이 함께 쓰는 중), 메모리가 모자라거나,
        보이지 않는 것(원격 데스크톱 등)은 그때만의 일일 수 있다."""
        return self.why in ("", "wrong") or self.why in ("failed", "slow") and self.tries >= TRIES


# 이 PC의 그래픽카드


def cards(should_stop: Callable[[], bool] | None = None) -> list[Card]:
    """엔진에게 묻는다(0.2초쯤). 그래픽 드라이버를 이 프로세스에 불러오지 않는다: 드라이버가 죽어도 앱은 그대로다."""
    ours = engine.device_env("Vulkan")
    del ours["CUDA_VISIBLE_DEVICES"]        # 여기서는 CUDA도 보여야 한다
    env = {**os.environ, **ours}
    try:
        asking = subprocess.Popen([str(engine.SERVER_EXE), "-v", "--list-devices"], cwd=engine.SERVER_EXE.parent, env=env,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        log.warning("the graphics cards could not be listed", exc_info=True)
        return []
    until = time.monotonic() + LIST_SECONDS
    while True:
        try:
            return parse_cards(asking.communicate(timeout=0.25)[0].decode("utf-8", "replace"))
        except subprocess.TimeoutExpired:
            if time.monotonic() > until or should_stop and should_stop():
                log.warning("listing the graphics cards was given up")
                asking.kill()
                asking.communicate()
                return []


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
    """이것이 그대로면 전에 정한 것을 쓴다."""
    parts = [str(RULES), *adapters(), *(f"{name}={os.environ.get(name)}" for name in ("CUDA_VISIBLE_DEVICES", "GGML_VK_VISIBLE_DEVICES"))]
    for path in (engine.SERVER_EXE, engine.SERVER_EXE.with_name("ggml-cuda.dll"), engine.VULKAN_DLL, engine.ROOT / "VERSION", Path(sys.executable)):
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


def answers(running) -> dict[str, tuple[np.ndarray, float]]:
    """시험 입력마다 (답, 걸린 시간)."""
    found = {}
    for name, ask in (("text", lambda: running.embed_texts([prompts.document(TEXT)])[0]), ("picture", lambda: running.embed_image(picture(), 140)),
                      ("sound", lambda: running._media(sound(), engine._probe_audio))):
        started = time.perf_counter()
        vector = ask()
        found[name] = vector, time.perf_counter() - started
    return found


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


def check(running) -> dict[str, float]:
    """답이 맞는지 보고 걸린 시간을 준다. 틀리면 WrongAnswers."""
    right = json.loads(CHECK.read_text(encoding="utf-8"))
    seconds = {}
    for name, (vector, spent) in answers(running).items():
        same = engine.cosine(vector, np.asarray(right[name], np.float32))
        if not same >= AGREEMENT:
            raise WrongAnswers(f"the {name} answer is off: cosine {same:.5f}")
        seconds[name] = spent
    return seconds


def _config(pictures: bool, device: str = "") -> engine.ServerConfig:
    return engine.ServerConfig(media_model=engine.MEDIA_MODEL if pictures else None, device=device)


class Chooser:
    """무엇으로 돌릴지 정하고 기억한다. 앱에 하나이고 여러 스레드가 함께 쓴다."""

    def __init__(self, folder: Path, only_cpu: bool = False):
        self.path = Path(folder) / FILE
        self.only_cpu = only_cpu             # 사용자가 'CPU만'을 골랐다. 도는 중에 바꿔도 다음 요청부터 통한다
        self.choice = Choice()
        self.settling = False
        self._lock = threading.Lock()        # 정하는 동안
        self._again_at = 0.0                 # 그때만의 일일 수 있는 것은 이때 다시 정한다
        self._troubles, self._rest_until, self._trouble_at = 0, 0.0, 0.0
        self.lacking = False                 # 정한 그래픽카드가 마지막으로 띄울 때 없었거나 메모리가 모자랐다
        try:
            saved = Choice(**json.loads(self.path.read_text(encoding="utf-8")))
            if all(isinstance(value, (int, float) if isinstance(field.default, float) else type(field.default))
                   for field in fields(saved) for value in [getattr(saved, field.name)]) \
                    and saved.way in ("cuda", "vulkan", "cpu") and saved.mark == fingerprint():
                self.choice = saved
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.warning("the remembered device could not be read", exc_info=True)

    # 정하기

    def settle(self, should_stop: Callable[[], bool] | None = None) -> None:
        """아직 정하지 않았거나 그래픽카드, 드라이버, 앱이 바뀌었으면 정한다. 정하지 못해도 오류를 내지 않는다: CPU로 돈다."""
        stop = should_stop or (lambda: False)
        while not self._lock.acquire(timeout=0.25):
            if stop():
                return
        try:
            mark = fingerprint()
            before = self.choice
            if self.only_cpu or before.mark == mark and before.way and (before.lasting or time.monotonic() < self._again_at):
                return
            self.settling = True
            found = self._decide(mark, before.tries if before.mark == mark else 0, stop)
            if stop() or found is None:
                return
            self.choice, self._again_at = found, time.monotonic() + LONGEST_REST
            self._troubles, self._rest_until = 0, 0.0
            log.info("device: %s", {k: v for k, v in asdict(found).items() if k != "mark"})
            self._remember(found)
        except Exception:  # noqa: BLE001      (엔진이나 모델 파일이 없는 것도 여기로 온다: 띄울 때 사용자에게 알린다)
            log.warning("no device was chosen", exc_info=True)
        finally:
            self.settling = False
            self._lock.release()

    def _remember(self, found: Choice) -> None:
        try:
            prefs.atomic_write(self.path, json.dumps(asdict(found), ensure_ascii=False, indent=1))
        except OSError:
            log.warning("the chosen device could not be saved", exc_info=True)      # 다음에 앱을 켰을 때 다시 정한다

    def _decide(self, mark: str, tries: int, stop: Callable[[], bool]) -> Choice | None:
        found = cards(stop)
        if stop():
            return None
        why, best = "none", None
        for card in [c for c in found if c.cuda][:1]:
            seconds, why = self._try(_config(True), card.title, 1, stop)
            if seconds:                          # CUDA는 CPU와 견주지 않는다: 전과 같다
                return Choice(mark, "cuda", card.title, seconds=sum(seconds.values()), text_seconds=seconds["text"])
            why = "room" if why == "failed" and not card.room else why
        worst = {"none": 0, "room": 1, "wrong": 2, "failed": 3}
        for card in sorted((c for c in found if not c.cuda), key=lambda c: (c.shared, -c.free)):
            if stop():
                return None
            seconds, trouble = self._try(_config(True, card.device), card.title, 2, stop) if card.room else (None, "room")
            if seconds is None:
                why = max(why, trouble, key=worst.__getitem__)
            elif best is None or sum(seconds.values()) < sum(best[1].values()):
                best = card, seconds
            if best and sum(best[1].values()) < QUICK:
                break
        if stop():
            return None
        if best:
            (card, seconds), tries = best, tries + (why == "failed")
            spent, cpu = sum(seconds.values()), 0.0
            if spent >= QUICK:
                measured, _ = self._try(_config(True, "none"), "CPU", 1, stop)
                if stop():
                    return None
                cpu = sum(measured.values()) if measured else 0.0
            if not cpu or spent * (SHARED_GAIN if card.shared else 1.0) < cpu:
                return Choice(mark, "vulkan", card.title, card.shared, why if why != "none" else "", spent, cpu, seconds["text"], tries)
            return Choice(mark, "cpu", card.title, card.shared, "slow", spent, cpu, tries=tries + (why != "failed"))
        return Choice(mark, "cpu", next((c.title for c in found), ""), why=why, tries=tries + (why == "failed"))

    def _try(self, config: engine.ServerConfig, title: str, rounds: int, stop: Callable[[], bool]) -> tuple[dict[str, float] | None, str]:
        """엔진을 띄워 시험한다: (종류마다 걸린 시간, 안 되면 까닭). Vulkan은 처음 한 번 셰이더를 만드느라 몇십 초 걸리므로 첫 번은 버린다."""
        try:
            with engine.Embedder(config, should_stop=stop) as running, _closing_on(stop, running):
                check(running)
                times = [check(running) for _ in range(rounds)]
        except WrongAnswers as problem:
            log.warning("%s (%s) is not used: %s", title, config.device or "CUDA", problem)
            return None, "wrong"
        except FileNotFoundError:                                      # 엔진이나 모델 파일이 없다: 그래픽카드 탓이 아니다
            raise
        except (RuntimeError, TimeoutError, OSError) as problem:       # requests의 오류도 OSError다
            if not stop():
                log.warning("%s (%s) did not work", title, config.device or "CUDA", exc_info=problem)
            return None, "failed"
        return {name: min(one[name] for one in times) for name in times[0]}, ""

    # 띄우기

    def launch(self, pictures: bool, should_stop: Callable[[], bool] | None = None) -> "Carrier":
        return Carrier(self, pictures, should_stop)

    def wants_card(self, pictures: bool) -> bool:
        """지금 이 엔진을 그래픽카드로 돌릴 것인가."""
        return time.monotonic() >= self._rest_until and self.may_use_card(pictures)

    def may_use_card(self, pictures: bool) -> bool:
        way = self.choice.way
        return not self.only_cpu and (way == "cuda" or way == "vulkan" and pictures or not way and nvidia_driver())

    def card_config(self, pictures: bool, should_stop: Callable[[], bool] | None = None) -> engine.ServerConfig:
        """그래픽카드로 띄울 설정. 지금 쓸 수 없으면 NoRoom."""
        if self.choice.way != "vulkan":
            return _config(pictures)
        title, shared = self.choice.title, self.choice.shared
        same = [c for c in cards(should_stop) if not c.cuda and (c.title, c.shared) == (title, shared)]
        card = max(same, key=lambda c: c.free, default=None)
        if card is None or not card.room:
            raise NoRoom("the graphics card is not there" if card is None else f"the graphics card has {card.free} MB left")
        return _config(pictures, card.device)

    def trouble(self, at_once: bool = False) -> None:
        """그래픽카드에서 안 된 것이 CPU로는 됐다. 처음 한 번은 바로 다시 쓰고(드라이버 업데이트 등) 되풀이되면 쉬게 한다. 켜지지 않거나 답이
        없어 오래 기다렸으면(`at_once`) 처음부터 쉬게 한다."""
        now = time.monotonic()
        if now - self._trouble_at > LONGEST_REST:
            self._troubles = 0
        self._troubles += 1
        self._trouble_at = now
        times = self._troubles - (0 if at_once else 1)
        self._rest_until = now + (min(REST * 2 ** (times - 1), LONGEST_REST) if times else 0.0)

    # 알리기

    @property
    def text_seconds(self) -> float:
        """정한 그래픽카드가 글(TEXT) 하나를 읽는 시간(초). CPU로 정했거나 아직 모르면 0."""
        return self.choice.text_seconds

    def said(self) -> str:
        """설정의 상태에 보일 한 줄: 파일을 지금 무엇으로 읽는가."""
        way, title, why = self.choice.way, self.choice.title, self.choice.why
        card = f"내장 그래픽({title})으로" if self.choice.shared else f"그래픽카드({title})로"
        if self.only_cpu:
            return "CPU로만 읽습니다."
        if self.settling:
            return "어느 쪽이 빠른지 재는 중입니다."
        if not way:
            return "파일을 읽기 시작할 때 정합니다."
        if way == "cpu":
            return {"none": "CPU로 읽습니다. 쓸 수 있는 그래픽카드가 없습니다.",
                    "slow": f"CPU로 읽습니다. {card} 읽는 것보다 낫습니다.",
                    "room": "CPU로 읽습니다. 그래픽카드의 메모리가 모자랍니다.",
                    "wrong": f"CPU로 읽습니다. 그래픽카드({title})의 계산이 맞지 않습니다. 드라이버를 업데이트하면 쓸 수 있을지도 모릅니다."}.get(
                why, f"CPU로 읽습니다. 그래픽카드({title})를 쓰지 못했습니다. 드라이버를 업데이트하면 쓸 수 있을지도 모릅니다.")
        if time.monotonic() < self._rest_until:
            return f"지금은 CPU로 읽습니다. 그래픽카드({title})에 문제가 있어 잠시 뒤 다시 써 봅니다."
        if self.lacking:
            return f"지금은 CPU로 읽습니다. 그래픽카드({title})가 연결되어 있지 않거나 메모리가 모자랍니다."
        return f"{card} 읽습니다."


class Carrier:
    """엔진 하나처럼 쓴다. 그래픽카드에서 안 된 요청은 CPU로 다시 하고, 그래픽카드가 쉬는 때가 지나면 돌아간다."""

    cancelled: Callable[[], bool] = staticmethod(lambda: False)

    def __init__(self, chooser: Chooser, pictures: bool, should_stop: Callable[[], bool] | None = None):
        self._chooser, self._pictures, self._should_stop = chooser, pictures, should_stop
        self._engine, self.closed, self._not_before = None, False, 0.0
        self._engine = self._card() if chooser.wants_card(pictures) else None
        self.on_card = self._engine is not None
        if not self.on_card:
            self._engine = self._cpu()

    @property
    def process(self):
        return self._engine.process

    def _stopping(self) -> bool:
        """`should_stop`은 처음 띄울 때만 본다(engine.Embedder와 같다): 색인의 '중지'는 읽던 파일을 끝까지 읽는다."""
        return self.closed or self.cancelled() or self._engine is None and self._should_stop is not None and self._should_stop()

    def _start(self, config: engine.ServerConfig):
        started = engine.Embedder(config, should_stop=self._stopping)
        started.cancelled = self._stopping
        return started

    def _cpu(self):
        return self._start(_config(self._pictures, "none"))

    def _use(self, running, on_card: bool) -> None:
        self._engine, self.on_card = running, on_card
        if self.closed:                     # 켜지는 사이에 닫았다: 닫은 쪽은 이 엔진을 보지 못했다
            running.close()

    def _card(self):
        """그래픽카드로 띄운다. 안 되면 None."""
        started = None
        try:
            config = self._chooser.card_config(self._pictures, self._stopping)
            started = self._start(config)
            if config.device:                # CUDA는 정할 때만 확인한다
                with _closing_on(self._stopping, started):
                    check(started)
        except FileNotFoundError:
            raise                            # 엔진이나 모델 파일이 없다: CPU로도 같다
        except NoRoom as problem:            # 그래픽카드 탓이 아니다: 이 엔진만 잠시 뒤 다시 본다
            if self._stopping():
                raise RuntimeError("llama-server startup stopped") from problem
            log.info("using the CPU for now: %s", problem)
            self._chooser.lacking, self._not_before = True, time.monotonic() + REST
            return None
        except (RuntimeError, TimeoutError, OSError) as problem:
            if started is not None:
                started.close()
            if self._stopping():
                raise RuntimeError("llama-server startup stopped") from problem
            log.warning("the graphics card could not be used; using the CPU", exc_info=problem)
            self._chooser.trouble(at_once=True)
            return None
        self._chooser.lacking = False
        return started

    def _ready(self):
        """지금 쓸 엔진. 그사이 사용자가 'CPU만'을 골랐거나, 쉬던 그래픽카드를 다시 쓸 때가 됐으면 바꾼다. 글만 쓰는 엔진은 CPU로도 빠르므로
        찾는 사람을 기다리게 하며 돌아가지 않는다: 다음에 켤 때 그래픽카드로 켠다."""
        before = self._engine
        if before.closed or self._stopping():
            return before
        if self.on_card and not self._chooser.may_use_card(self._pictures):
            before.close()                  # 그래픽 메모리부터 비운다
            self._use(self._switch(self._cpu), on_card=False)
        elif not self.on_card and self._pictures and time.monotonic() >= self._not_before and self._chooser.wants_card(True):
            if (card := self._switch(self._card)) is not None:
                self._use(card, on_card=True)
                before.close()
        return self._engine

    @staticmethod
    def _switch(start):
        """요청을 받고 띄우는 것이다: 부른 쪽은 요청의 오류만 안다."""
        try:
            return start()
        except (RuntimeError, OSError) as error:
            raise requests.ConnectionError("the engine could not be started again") from error

    def _ask(self, ask: Callable[[object], object]):
        running = self._ready()
        try:
            return ask(running)
        except (requests.RequestException, engine.InputRejected) as error:
            if not self.on_card or self._stopping():
                raise
            return self._again(ask, error)

    def _again(self, ask: Callable[[object], object], error: Exception):
        """그래픽카드에서 안 된 요청을 CPU로 다시 한다. CPU로는 되면 그래픽카드 탓이고, CPU로도 안 되면 입력 탓이거나 엔진 파일 탓이다."""
        card, alive = self._engine, isinstance(error, engine.InputRejected)      # 입력만 거절한 엔진은 살아 있다
        log.warning("the graphics card failed on a request; trying the CPU", exc_info=error)
        if not alive:
            card.close()
        try:
            running = self._cpu()
        except (RuntimeError, OSError):
            if not self._stopping():
                log.warning("the CPU engine did not start either", exc_info=True)
            raise error from None
        self._use(running, on_card=False)
        try:
            answer = ask(running)
        except (requests.RequestException, engine.InputRejected):
            if alive:
                running.close()
                self._use(card, on_card=True)
            raise
        if alive:
            card.close()
        self._chooser.trouble(at_once=isinstance(error, requests.Timeout))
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
        self._engine.close()

    def __enter__(self) -> "Carrier":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
