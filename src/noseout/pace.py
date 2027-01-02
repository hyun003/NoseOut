"""읽는 데 얼마나 걸리는지: 시작하기 전의 어림과, 읽는 동안의 진행과 남은 시간.

같은 파일도 PC에 따라 수십 배 차이가 난다(GPU가 있는가). 그래서 엔진에 정해 둔 글 하나를 보내 걸린 시간(probe)으로 이 PC의 빠르기를 어림하고,
읽기 시작하면 실제로 걸린 시간으로 고쳐 간다. 어느 쪽도 없으면 숫자를 지어내지 않는다.

남은 시간은 보이는 말이 널뛰지 않게 천천히 바꾼다(Left). 진행은 파일을 한 번씩만 센다: 여러 번 나눠 읽거나 끝에서 다시 읽어도 되돌아가지 않는다."""

from __future__ import annotations

import math
import os
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from . import parts, pathkey, rules

# 드는 시간(초): (파일마다, 덩이마다). 덩이는 UNITS가 크기에서 어림한다. scripts/measure_pace.py로 잰 값이다: 글 하나(PROBE)에 걸린 시간이 FAST인
# PC(GPU)와 SLOW인 PC(CPU만. GPU를 숨기고 쟀다)에서. 그 사이와 더 느린 PC는 글 하나에 걸린 시간에 비례한다고 본다.
FAST, SLOW = 0.024, 0.40
COSTS: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
    "image": ((0.22, 0.0), (1.2, 0.0)),
    "screenshot": ((0.72, 0.0), (3.1, 0.0)),
    "pdf": ((0.0, 0.31), (0.3, 3.3)),            # 덩이: 쪽
    "doc": ((0.03, 0.052), (0.03, 0.56)),        # 덩이: 글 한 토막
    "audio": ((0.5, 0.34), (0.55, 4.2)),         # 덩이: 1MB
    "video": ((0.4, 0.06), (3.0, 0.45)),
}
COSTS["code"] = COSTS["sheet"] = COSTS["slides"] = COSTS["doc"]
# 크기에서 어림하는 덩이의 수: 작을 때는 MB마다 이만큼이지만, 큰 파일은 대개 그림이 커서 큰 것이다 (MB마다, 여기서부터는, MB마다 이만큼만)
UNITS = {"pdf": (65.0, 18.0, 2.0), "doc": (300.0, 25.0, 15.0), "code": (300.0, 25.0, 15.0)}
# 엑셀과 파워포인트는 Weigh가 덩이의 수를 바로 준다(1_000_000이 한 덩이). 압축의 목록을 볼 수 없을 때만 크기에서 어림한다
BY_SIZE = {"sheet": (500.0, 100.0, 15.0), "slides": (50.0, 10.0, 2.0)}
# 목록에서 어림할 때. 조각 하나를 엔진이 재는 데 드는 덩이(표의 조각은 이름이 붙어 길고 슬라이드는 짧다), 조각 하나에 드는 글의 크기(푼 바이트),
# 되풀이되거나 숫자뿐이라 뜻을 재지 않는 조각이 더하는 몫의 끝, 1MB를 푸는 데 드는 덩이. 재는 법과 값은 docs/architecture.md 2.4.23
ROWS, SLIDE, WORDS_EACH, CELLS_EACH, UNFOLD = 0.6, 0.4, 730, 3600, 2.0
LOOK_SECONDS = 1.5                          # 작업 하나에서 목록을 보는 데 쓰는 시간. 넘으면 나머지는 크기로, 본 것과의 비율만큼 고쳐 어림한다
MEDIA = ("audio", "video")
ENOUGH_SECONDS, ENOUGH_FILES = 45.0, 8      # 어림이 없을 때, 이만큼 읽어 봐야 남은 시간을 말한다
TRUST = 60.0                                # 어림을 이만큼(초) 읽어 본 것과 같은 무게로 친다
SETTLE = 40.0                               # 보이는 남은 시간이 새로 셈한 값으로 옮겨 가는 데 걸리는 시간(초)


PROBE = ("지난 분기의 매출과 이번 분기의 계획을 견주어 보고, 담당하는 사람과 마칠 날을 정했다. "
         "The quarterly report compares the budget with the actual spending of each team. ") * 12


def probe(embedder) -> float:
    """이 PC의 빠르기: 정해 둔 글 하나를 엔진이 읽는 시간(초). 쉬던 GPU는 처음 몇 번이 여러 배 느리다. 그래서 1초쯤, 많아야 열두 번 재서
    가장 짧은 것을 쓴다. 느린 PC에서도 두 번은 잰다."""
    times: list[float] = []
    while len(times) < 2 or len(times) < 12 and sum(times) < 1.0:
        started = time.perf_counter()
        embedder.embed_texts([PROBE])
        times.append(time.perf_counter() - started)
    return min(times)


def sort(path: str, kind: str) -> str:
    """셈할 때의 종류. 엑셀과 파워포인트는 같은 크기의 다른 문서와 글의 양이 아주 다르다: 표는 잘 눌리고, 발표 자료는 대개 그림이다."""
    extension = rules.extension(path)
    return kind if extension not in rules.OFFICE_EXTENSIONS else "sheet" if extension.startswith("xl") else "slides"


def _units(rule: tuple[float, float, float], size: int) -> float:
    steep, knee, flat = rule
    return min(steep * size / 1_000_000, knee + flat * size / 1_000_000)


class Weigh:
    """어림에 쓸 크기. 엑셀과 파워포인트는 파일의 크기로는 글의 양을 알 수 없어(같은 2MB가 7초이기도 35초이기도 하다) 압축의 목록에 적힌 푼 크기를
    본다. 내용은 풀지 않는다. 다른 종류는 파일의 크기 그대로다."""

    def __init__(self, seconds: float = LOOK_SECONDS, clock: Callable[[], float] = time.monotonic):
        self._left, self._clock = seconds, clock
        self._looked = [0.0, 0.0]            # 본 파일들의 덩이: 목록으로, 크기로

    def __call__(self, path: str, kind: str, size: int) -> int:
        """`kind`: sort()가 준 것."""
        if kind not in BY_SIZE:
            return size
        plain = _units(BY_SIZE[kind], size)
        seen = self._look(path) if self._left > 0 else None
        if seen is None:
            return round(1_000_000 * plain * (self._looked[0] / self._looked[1] if self._looked[1] else 1.0))
        self._looked = [self._looked[0] + seen, self._looked[1] + plain]
        return round(1_000_000 * seen)

    def _look(self, path: str) -> float | None:
        from . import office, original

        started = self._clock()
        try:
            with original.glance(path) as file:
                found = office.amount(file)
        except (OSError, ValueError):
            found = None
        self._left -= max(0.0, self._clock() - started)
        if found is None:
            return None
        # 되풀이되는 글의 몫. 함께 쓰는 글이 거의 없으면 숫자뿐인 표고, 아예 없으면 글을 칸마다 적은 표일 수도 있다
        again = min(found.cells / CELLS_EACH, *((office.AGAIN, found.words / 60) if found.words else (1.5 * office.AGAIN,)))
        rows, slides = found.sheets + found.words / WORDS_EACH + again, found.slides * 1.25          # 네 조각마다 묶음 하나 (office.AROUND)
        return (ROWS * min(rows, office.VECTORS) + SLIDE * min(slides, office.VECTORS)
                + UNFOLD * min(found.cells + found.words + found.drawn, office.MAX_XML_BYTES) / 1_000_000)


def cost(kind: str, size: int, probe: float) -> float:
    """파일 하나를 읽는 데 걸릴 시간(초). `size`: 엑셀과 파워포인트는 Weigh가 준 것."""
    units = _units(UNITS.get(kind, (1.0, math.inf, 1.0)), size)
    quick, late = (each + per * units for each, per in COSTS.get(kind, COSTS["doc"]))
    return quick + (late - quick) * max(0.0, (probe - FAST) / (SLOW - FAST))


def about(seconds: float) -> str:
    """"약 3분". 1분보다 짧으면 "1분 안쪽", 한 시간을 넘으면 10분 단위."""
    minutes = round(seconds / 60)
    if seconds < 50:
        return "1분 안쪽"
    if minutes < 60:
        return f"약 {max(1, minutes)}분"
    tens = round(seconds / 600) * 10
    hours, rest = divmod(tens, 60)
    if hours >= 24:
        return f"약 {round(seconds / 86400 * 2) / 2:g}일" if hours >= 36 else "약 하루"
    return f"약 {hours}시간" + (f" {rest}분" if rest else "")


@dataclass(frozen=True)
class Standing:
    """지금 어디까지 읽었는가."""
    done: int
    total: int
    seconds: float | None        # 남은 시간. 아직 모르면 None
    kinds: frozenset[str] = frozenset()


@dataclass
class _Kind:
    planned: float = 0.0         # 어림(초)의 합
    read: float = 0.0            # 그 가운데 읽은 것
    spent: float = 0.0           # 거기에 실제로 걸린 시간


@dataclass
class Tally:
    """작업 하나(색인 시작 한 번)의 진행. 폴더가 몇 개든, 몇 번에 나눠 읽든 하나로 센다. 색인 스레드에서만 부른다."""
    probe: float | None = None                       # 이 PC의 빠르기. 모르면 None
    clock: Callable[[], float] = time.monotonic
    _files: dict[str, tuple[str, float]] = field(default_factory=dict)      # 경로 → (종류, 어림)
    _read: dict[str, float] = field(default_factory=dict)                   # 경로 → 읽은 몫(0~1)
    _kinds: dict[str, _Kind] = field(default_factory=dict)
    _done: set[str] = field(default_factory=set)
    _weigh: Weigh = field(default_factory=Weigh)
    _last: float | None = None
    _shown: float | None = None
    _shown_at: float = 0.0

    def plan(self, files: Iterable[tuple[str, str, int]]) -> None:
        """읽을 파일이 정해졌다: (경로, 종류, 크기). 여러 번 불린다."""
        for path, kind, size in files:
            key = pathkey.key(path)
            if key in self._files:
                continue
            what = sort(path, kind)
            units = max(0.01, cost(what, self._weigh(path, what, size), FAST if self.probe is None else self.probe))
            self._files[key] = kind, units
            self._kinds.setdefault(kind, _Kind()).planned += units
        if self._last is None:
            self._last = self.clock()

    def skip(self, seconds: float) -> None:
        """파일을 읽은 것이 아닌 시간: 엔진을 띄우거나 멈춰 있었다."""
        if self._last is not None:
            self._last += seconds

    def step(self, path: str, result: str) -> Standing:
        """파일 하나를(긴 파일은 한 부분을) 읽었다."""
        key, now = pathkey.key(path), self.clock()
        spent, self._last = max(0.0, now - (now if self._last is None else self._last)), now
        if key not in self._files:                   # 세어 두지 않은 파일
            if result.endswith(parts.NEEDED):        # 부품이 없어 읽지 않았다
                return self.now()
            verdict, kind = rules.classify(os.path.basename(path))
            self.plan([(path, kind if verdict == "index" else "doc", 0)])
        kind, units = self._files[key]
        before = self._read.get(key, 0.0)
        share = before if result.startswith(("put off", "retry")) else 1.0
        part = re.search(r"(\d+) of (\d+)", result)
        if result.startswith("partial"):
            share = max(before, int(part[1]) / int(part[2]) if part and int(part[2]) else before)
        group = self._kinds[kind]
        group.spent += spent
        group.read += units * (share - before)
        self._read[key] = share
        if share >= 1.0 or result.startswith("retry"):
            self._done.add(key)
        return self.now()

    def now(self) -> Standing:
        return Standing(len(self._done), len(self._files), self._left(), frozenset(self._kinds))

    def _left(self) -> float | None:
        spent, read = (sum(getattr(one, name) for one in self._kinds.values()) for name in ("spent", "read"))
        if self.probe is None and (spent < ENOUGH_SECONDS or len(self._done) < ENOUGH_FILES):
            return None
        trust = TRUST if self.probe is not None else 0.0
        whole = (trust + spent) / (trust + read) if trust + read else 1.0
        raw = sum((TRUST * whole + one.spent) / (TRUST + one.read) * max(0.0, one.planned - one.read) for one in self._kinds.values())
        now = self.clock()
        if self._shown is None:
            self._shown = raw
        else:
            gone = max(0.0, now - self._shown_at)
            kept = max(0.0, self._shown - gone)
            self._shown = kept + (raw - kept) * min(1.0, gone / SETTLE)
        self._shown_at = now
        return self._shown


class Left:
    """보이는 남은 시간. 줄어드는 것은 그대로 보이고, 늘어나는 것은 뚜렷할 때만 보인다: "6분"과 "7분" 사이를 오가지 않는다."""

    def __init__(self) -> None:
        self._seconds: float | None = None

    def text(self, seconds: float | None) -> str:
        if seconds is None:
            return ""
        if self._seconds is None or seconds < self._seconds or seconds > self._seconds + max(75.0, self._seconds * 0.15):
            self._seconds = seconds
        return about(self._seconds)
