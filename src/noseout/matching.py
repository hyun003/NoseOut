"""두 그림이 같은 장면인지 직접 견준다: 화면 캡처와, 그것이 나온 것으로 보이는 원본(영상의 장면, PDF의 쪽, 사진).

그림 벡터는 틀이 같은 슬라이드를 거의 구별하지 못한다(results/captures.json). 캡처는 회전하지 않고 크기와 자리만 다르므로:
1. 모서리 점마다 주변 밝기 무늬를 뽑아 서로 짝짓고, 짝들이 함께 가리키는 배율과 자리를 찾는다.
2. 그 자리에 겹쳐 놓고 16픽셀 칸마다 견줘, 무늬가 있는 칸 가운데 같은 칸의 비율을 낸다. 잘린 캡처, 창 테두리, 재생 단추와 자막,
   밝기 차이가 있어도 나머지 칸은 같다.
numpy와 Pillow만 쓴다. 그림은 메모리에서만 다룬다."""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

SIDE = 800                # 원본을 견주는 긴 변
# 캡처를 여러 크기로 만들어 견준다: 원본의 일부만 자른 것(작게)부터 창 안에 원본이 작게 보이는 것(크게)까지. 무늬는 배율이 12%까지 달라도 맞는다.
LEVELS = [round(250 * 1.26 ** n) for n in range(10)]
POINTS = 600
CELL = 40                 # 점을 고루 뽑는 칸
REACH = 14                # 무늬를 뽑는 범위(점에서 ±픽셀)
ALIKE = 0.80              # 짝으로 볼 무늬의 상관
NEAR = 4.0                # 배율과 자리에 맞는 짝으로 볼 거리
MIN_PAIRS = 6
TRIES = 1500              # 짝 두 개씩 골라 자리를 어림잡아 보는 횟수
COVER = 0.30              # 캡처의 이만큼은 원본과 겹쳐야 한다. 창 테두리나 바탕만 우연히 맞은 자리를 버린다
BLOCK = 16
SAME_BLOCK = 0.70         # 같은 칸으로 볼 상관


@contextmanager
def one_thread():
    """안에서 하는 행렬 곱셈을 한 스레드로 한다. 여러 일꾼이 작은 곱셈을 함께 부르면 numpy의 OpenBLAS가 저마다 코어 수만큼 스레드를
    깨워 서로 기다리느라, 논리 코어 4개에서는 두 배 느렸다. numpy에는 이것을 바꾸는 함수가 없어 이미 올라온 DLL을 부른다."""
    folder = Path(np.__file__).parent.with_name("numpy.libs")
    library = next((ctypes.CDLL(str(path)) for path in folder.glob("libscipy_openblas64_*.dll")), None)
    change = getattr(library, "scipy_openblas_set_num_threads64_", None)
    before = library.scipy_openblas_get_num_threads64_() if change else 0
    if change:
        change(1)
    try:
        yield
    finally:
        if change:
            change(before)


@dataclass(frozen=True)
class Match:
    same: float = 0.0     # 겹친 자리의 무늬 있는 칸 가운데 같은 칸의 비율
    blocks: int = 0       # 같은 칸 수
    cover: float = 0.0    # 캡처에서 원본과 겹친 넓이의 비율

    @property
    def score(self) -> float:
        """겹친 곳이 좁으면 우연히도 같을 수 있다: 같은 칸이 적을수록 낮춘다."""
        return self.same * self.blocks / (self.blocks + 12)


@dataclass
class _Level:
    gray: np.ndarray
    points: np.ndarray    # (n, 2) x, y
    marks: np.ndarray     # (n, 64)


def gray(image: Image.Image, side: int) -> np.ndarray:
    """긴 변이 `side`인 회색 그림."""
    image = image.convert("L")
    scale = side / max(image.size)
    size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
    return np.asarray(image.resize(size, Image.Resampling.BILINEAR if scale > 1 else Image.Resampling.BOX if scale < .5
                                   else Image.Resampling.HAMMING), np.float32)


def changed(a: np.ndarray, b: np.ndarray) -> bool:
    """이어진 두 장면이 다른지. 압축 때문에 흔들린 픽셀은 같은 것으로 보고, 글 한 줄이 더해진 것은 다른 것으로 본다."""
    if a.shape != b.shape:
        return True
    rows, columns = a.shape[0] // BLOCK, a.shape[1] // BLOCK
    off = np.abs(a[:rows * BLOCK, :columns * BLOCK].astype(np.int16) - b[:rows * BLOCK, :columns * BLOCK])
    return bool(off.reshape(rows, BLOCK, columns, BLOCK).mean((1, 3)).max(initial=0) > 8)


def _box(a: np.ndarray, radius: int) -> np.ndarray:
    """가로세로 `2*radius+1` 평균. 크기는 그대로다. 견주는 시간의 절반이 여기라 새 배열을 되도록 만들지 않는다."""
    n = 2 * radius + 1
    for axis in (0, 1):
        first, last = (a[:1], a[-1:]) if axis == 0 else (a[:, :1], a[:, -1:])
        padded, size = np.concatenate([first] * radius + [a] + [last] * radius, axis), a.shape[axis]
        parts = [padded[i:i + size] if axis == 0 else padded[:, i:i + size] for i in range(n)]
        a = parts[0] + parts[1]
        for part in parts[2:]:
            np.add(a, part, a)
        a *= np.float32(1 / n)
    return a


def _level(image: np.ndarray) -> _Level:
    height, width = image.shape
    empty = _Level(image, np.zeros((0, 2), np.float32), np.zeros((0, 64), np.float32))
    if min(height, width) < 2 * REACH + 4:
        return empty
    smooth = _box(image, 1)
    dx, dy = np.zeros_like(smooth), np.zeros_like(smooth)
    np.subtract(smooth[:, 2:], smooth[:, :-2], dx[:, 1:-1])
    np.subtract(smooth[2:], smooth[:-2], dy[1:-1])
    xx, yy, xy = _box(dx * dx, 2), _box(dy * dy, 2), _box(dx * dy, 2)
    corner = (xx * yy - xy * xy) / (xx + yy + 1)      # 두 방향 모두로 밝기가 변하는 자리
    edge = REACH + 1
    corner[:edge], corner[-edge:], corner[:, :edge], corner[:, -edge:] = 0, 0, 0, 0
    middle = corner[1:-1, 1:-1]
    peak = middle > 1.0
    for y in (0, 1, 2):
        for x in (0, 1, 2):
            if (x, y) != (1, 1):
                peak &= middle >= corner[y:y + height - 2, x:x + width - 2]
    ys, xs = np.nonzero(peak)
    if not len(ys):
        return empty
    ys, xs = ys + 1, xs + 1
    order = np.argsort(-corner[ys, xs], kind="stable")
    ys, xs = ys[order], xs[order]
    # 칸마다 센 점부터 돌아가며: 글이 빽빽한 곳에 모두 몰리지 않게
    cells = (ys // CELL) * (width // CELL + 1) + xs // CELL
    by_cell = np.argsort(cells, kind="stable")
    sorted_cells = cells[by_cell]
    starts = np.r_[0, np.flatnonzero(np.diff(sorted_cells)) + 1]
    turn = np.arange(len(cells)) - np.repeat(starts, np.diff(np.r_[starts, len(cells)]))
    keep = by_cell[np.argsort(turn, kind="stable")][:POINTS]
    ys, xs = ys[keep], xs[keep]
    offsets = np.arange(8) * 4 - REACH
    soft = _box(smooth, 1)
    marks = soft[ys[:, None, None] + offsets[None, :, None], xs[:, None, None] + offsets[None, None, :]].reshape(len(ys), 64)
    marks = marks - marks.mean(axis=1, keepdims=True)
    size = np.linalg.norm(marks, axis=1, keepdims=True)
    return _Level(image, np.stack([xs, ys], 1).astype(np.float32), marks / np.maximum(size, 1e-3))


class Capture:
    """캡처 하나. 여러 원본과 견주는 동안 뽑아 둔 점을 다시 쓴다. 여러 스레드가 함께 불러도 된다."""

    def __init__(self, image: Image.Image, pool=None):
        self.levels = list((pool.map if pool else map)(lambda side: _level(gray(image, side)), LEVELS))

    def compare(self, theirs: np.ndarray) -> tuple[Match, "Place | None"]:
        """`theirs`: 긴 변이 SIDE인 회색 원본. 맞는 자리도 함께 준다: 같은 파일의 다른 장면·쪽은 그 자리에서 바로 견줄 수 있다."""
        source = _level(theirs.astype(np.float32))
        if len(source.points) < MIN_PAIRS:
            return Match(), None
        found = []
        for level in self.levels:
            if len(level.points) < MIN_PAIRS:
                continue
            alike = level.marks @ source.marks.T
            rows = np.flatnonzero(alike.max(1) > ALIKE)
            if len(rows) < MIN_PAIRS:
                continue
            best = alike[rows].argmax(1)
            both = alike[:, best].argmax(0) == rows            # 서로에게 가장 닮은 짝만
            rows, best = rows[both], best[both]
            if len(rows) >= MIN_PAIRS:
                found.append((len(rows), level.gray, level.points[rows], source.points[best]))
        best_match, best_place, sheet = Match(), None, None
        for _, mine, points, others in sorted(found, key=lambda f: -f[0])[:3]:
            fit = _fit(points, others)
            if fit is not None:
                place = Place(mine, *fit, source.gray.shape)
                sheet = sheet or Sheet(source.gray)
                match = place.compare(sheet)
                if match.score > best_match.score:
                    best_match, best_place = match, place
        return best_match, best_place


def _fit(mine: np.ndarray, theirs: np.ndarray) -> tuple[float, np.ndarray] | None:
    """theirs ≈ scale × mine + shift. 짝 두 개씩 골라 배율과 자리를 어림잡고, 가장 많은 짝이 맞는 것을 고른다."""
    count = len(mine)
    first, second = np.triu_indices(count, 1)
    if len(first) > TRIES:
        pick = np.random.default_rng(0).integers(0, len(first), TRIES)
        first, second = first[pick], second[pick]
    a, b = mine[second] - mine[first], theirs[second] - theirs[first]
    length = (a * a).sum(1)
    scale = (a * b).sum(1) / np.maximum(length, 1)
    off = np.abs(b - scale[:, None] * a).max(1)
    good = (length > 30 ** 2) & (scale > .82) & (scale < 1.22) & (off < 2 * NEAR)
    if not good.any():
        return None
    scale, first = scale[good], first[good]
    shift = theirs[first] - scale[:, None] * mine[first]
    error = np.abs(scale[:, None, None] * mine[None] + shift[:, None] - theirs[None]).max(2)
    votes = (error < NEAR).sum(1)
    top = int(votes.argmax())
    if votes[top] < MIN_PAIRS:
        return None
    s, t = float(scale[top]), shift[top]
    for limit in (NEAR, NEAR, NEAR / 2):
        inside = np.abs(s * mine + t - theirs).max(1) < limit
        if inside.sum() < MIN_PAIRS - 2:
            break
        x, y = mine[inside], theirs[inside]
        centre, target = x.mean(0), y.mean(0)
        spread = float(((x - centre) ** 2).sum())
        if spread < 1:
            return None
        s = float(((x - centre) * (y - target)).sum()) / spread
        t = target - s * centre
    return s, t


def _blocks(a: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(칸마다 평균을 뺀 픽셀, 그 크기). 가장자리 두 픽셀은 뺀다."""
    rows, columns = (a.shape[0] - 4) // BLOCK, (a.shape[1] - 4) // BLOCK
    cut = a[2:2 + rows * BLOCK, 2:2 + columns * BLOCK].reshape(rows, BLOCK, columns, BLOCK).transpose(0, 2, 1, 3).reshape(rows, columns, -1)
    cut = cut - cut.mean(2, keepdims=True)
    return cut, np.sqrt(np.einsum("rcp,rcp->rc", cut, cut))


class Place:
    """캡처를 원본의 자리에 맞춰 놓은 것. 원본 픽셀 = scale × 캡처 픽셀 + shift."""

    def __init__(self, mine: np.ndarray, scale: float, shift: np.ndarray, shape: tuple[int, int]):
        self.shape = shape
        height, width = shape
        moved = np.asarray(Image.fromarray(mine).transform(
            (width, height), Image.Transform.AFFINE, (1 / scale, 0, -shift[0] / scale, 0, 1 / scale, -shift[1] / scale),
            Image.Resampling.BILINEAR, fillcolor=-1000.0), np.float32)
        rows, columns = (height - 4) // BLOCK, (width - 4) // BLOCK
        self.inside = moved[2:2 + rows * BLOCK, 2:2 + columns * BLOCK].reshape(rows, BLOCK, columns, BLOCK).min((1, 3)) > -1
        self.pixels, self.size = _blocks(_box(np.maximum(moved, 0), 1))
        self.cover = float(self.inside.sum() * BLOCK * BLOCK / max(mine.shape[0] * mine.shape[1] * scale * scale, 1))

    def compare(self, sheet: "Sheet") -> Match:
        if sheet.shape != self.shape or self.cover < COVER:
            return Match()
        alike = np.einsum("rcp,rcp->rc", sheet.pixels, self.pixels) / np.maximum(sheet.size * self.size, 1e-3)
        # 어두운 캡처는 무늬도 옅다: 같은 칸들의 세기 비율로 맞춘 뒤 무늬가 있는 칸을 고른다
        both = self.inside & (alike > SAME_BLOCK) & (sheet.size > 3 * BLOCK)
        gain = float(np.median(self.size[both] / sheet.size[both])) if both.any() else 1.0
        drawn = self.inside & (np.maximum(sheet.size, self.size / max(gain, .1)) > 5 * BLOCK)
        ratio = self.size / np.maximum(gain * sheet.size, 1e-3)          # 한쪽에만 글자가 있는 칸은 세기가 다르다
        same = drawn & (alike > SAME_BLOCK) & (ratio > .4) & (ratio < 2.5)
        return Match(float(same.sum() / max(drawn.sum(), 1)), int(same.sum()), self.cover)


class Sheet:
    """원본 한 장을 칸으로 나눠 둔 것. 여러 자리와 견줄 때 다시 쓴다."""

    def __init__(self, theirs: np.ndarray):
        self.shape = theirs.shape
        self.pixels, self.size = _blocks(_box(theirs.astype(np.float32), 1))
