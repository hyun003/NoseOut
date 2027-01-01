"""두 그림이 같은 장면인지 직접 견준다: 화면 캡처와, 그것이 나온 것으로 보이는 원본(영상의 장면, PDF의 쪽, 사진).

그림 벡터는 틀이 같은 슬라이드를 거의 구별하지 못한다(results/captures.json). 캡처는 회전하지 않고 크기와 자리만 다르므로:
1. 모서리 점마다 주변 밝기 무늬를 뽑아 서로 짝짓고, 짝들이 함께 가리키는 배율과 자리를 찾는다.
2. 그 자리에 겹쳐 놓고 16픽셀 칸마다 견줘, 무늬가 있는 칸 가운데 같은 칸의 비율을 낸다. 잘린 캡처, 창 테두리, 재생 단추와 자막,
   밝기 차이가 있어도 나머지 칸은 같다.
3. 여기까지는 밝기의 무늬만 본다. 거의 같다고 나온 그림은 같은 자리의 색도 견준다: 모양이 같고 색만 다른 도표나 상태 화면은 다른 그림이다.
   무늬가 있는 칸은 칸마다 보고(무늬도 색으로 찾는다: 바탕과 밝기가 같은 선이 있다), 무늬가 없는 넓은 면은
   면마다 본다. 넓은 면은 밝기가 비슷한 다른 색으로 바뀌어도 무늬에 나타나지 않는다.
numpy와 Pillow만 쓴다. 그림은 메모리에서만 다룬다."""

from __future__ import annotations

import ctypes
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Iterable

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
DRAWN = 5                 # 픽셀이 칸의 평균에서 이만큼(0~255 눈금) 벗어나면 무늬가 있는 칸
SURE = 0.80               # 이 이상 같고 색도 같으면 같은 그림
COLORED = 0.50            # 이 이상 같으면 색이 얼마나 가까운지도 잰다: 많이 가려진 캡처도 모양이 같은 것 가운데 색이 가까운 쪽을 골라야 한다
# 색. 화면이 어둡거나 옅거나 색온도가 조금 다른 것, 압축으로 번진 것은 같은 색으로 본다. 값은 조정용 캡처와 그것을 어둡게·밝게·따뜻하게·
# 차갑게·옅게 하거나 JPEG 15~60으로 압축한 것, 색상만 돌린 것으로 정했다.
SHRINK = 4                # 색은 이만큼 줄여 견준다
COLOR_BLOCK = 0.85        # 무늬가 이만큼 맞는 칸에서만 색을 본다. 반투명한 화면이나 얼굴 영상이 덮인 칸을 거른다
OTHER_COLOR = 30.0        # 색의 차이가 이보다 크면(0~255 눈금, 밝기를 맞춘 뒤) 다른 색
RECOLORED = 0.03          # 모양이 이만큼 안으로 비슷하게 맞으면 색이 가까운 쪽을 고른다
OTHER_BLOCKS = 4          # 다른 색인 칸이 이만큼 있고
OTHER_SHARE = 0.01        # 본 칸의 이 비율을 넘으면 색이 다른 그림. 움직이는 장면은 0.1초만 어긋나도 몇 칸의 색이 다르다
STARK = 70.0              # 한 칸이라도 이만큼 다르면 색이 다른 그림: 작은 표시등
WARMTH = 1.35             # 화면마다 다른 색온도로 볼 채널의 비율
VIVID = (0.6, 1.5)        # 색의 진하기가 이만큼 달라도 같은 색
NEUTRAL = 0.12            # 채널이 평균에서 이 비율 안에 있으면 회색: 색온도를 여기서 읽는다
# 무늬 없는 면. 원본에서 한 가지 색으로 이어진 면이 통째로 바뀌었으면 다른 그림이고, 단추·자막·창이 덮은 것은 면의 일부만 가리거나 원본에
# 없던 테두리를 만든다. 넓이가 아니라 이것으로 가른다. 값은 조정용으로 정했고, 크게 바꿔도 결과가 거의 같다(results/captures-colors.json).
FLAT = 24.0               # 둘레와의 차이가 이보다 작은 점은 평평하고, 크면 테두리다
LIGHT = 0.5               # 밝기의 차이는 색의 차이의 절반으로 친다
SURFACE = 50              # 바뀐 점이 이만큼은 있어야 면으로 본다(줄인 그림의 점: 원본에서 28×28픽셀). 더 작은 것은 무늬 있는 칸에서 본다
WHOLE = 0.8               # 면의 이만큼이 바뀌었으면 통째로 바뀐 것
OWN_EDGE = 0.7            # 바뀐 곳과 맞는 곳 사이의 테두리 가운데 원본에도 있던 것의 비율. 우연히 겹칠 만큼은 뺀다
BUSY = 0.9                # 그림이 거의 테두리뿐이면 우연히 겹친 것과 가를 수 없다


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
    colors: bool = True   # 색도 같은지. SURE보다 덜 같으면 견주지 않는다
    apart: float = 0.0    # 겹친 자리 전체에서 색과 밝기가 다른 정도(0~1). 모양이 같은 것끼리 어느 쪽에 가까운지 가른다. COLORED부터 잰다

    @property
    def score(self) -> float:
        """겹친 곳이 좁으면 우연히도 같을 수 있다: 같은 칸이 적을수록 낮춘다."""
        return self.same * self.blocks / (self.blocks + 12)

    @property
    def sure(self) -> bool:
        return self.score >= SURE and self.colors

    @property
    def near(self) -> float:
        return self.score - self.apart


@dataclass
class _Level:
    gray: np.ndarray
    points: np.ndarray    # (n, 2) x, y
    marks: np.ndarray     # (n, 64)


def _sized(image: Image.Image, side: int) -> Image.Image:
    scale = side / max(image.size)
    size = max(1, round(image.width * scale)), max(1, round(image.height * scale))
    return image.resize(size, Image.Resampling.BILINEAR if scale > 1 else Image.Resampling.BOX if scale < .5 else Image.Resampling.HAMMING)


def gray(image: Image.Image, side: int) -> np.ndarray:
    """긴 변이 `side`인 회색 그림."""
    return np.asarray(_sized(image.convert("L"), side), np.float32)


@dataclass(frozen=True)
class Picture:
    """견줄 원본 한 장."""
    gray: np.ndarray      # 긴 변이 SIDE
    colors: np.ndarray    # (높이/SHRINK, 너비/SHRINK, RGB)

    @classmethod
    def of(cls, image: Image.Image) -> "Picture":
        return cls(gray(image, SIDE), np.asarray(_sized(image.convert("RGB"), SIDE).reduce(SHRINK)))


def changed(a: Picture, b: Picture) -> bool:
    """이어진 두 장면이 다른지. 압축 때문에 흔들린 픽셀은 같은 것으로 보고, 글 한 줄이 더해지거나 표시등의 색이 바뀐 것은 다른 것으로 본다."""
    return any(_differ(x, y, side) for x, y, side in ((a.gray, b.gray, BLOCK), (a.colors, b.colors, BLOCK // SHRINK)))


def _differ(a: np.ndarray, b: np.ndarray, side: int) -> bool:
    if a.shape != b.shape:
        return True
    rows, columns = a.shape[0] // side, a.shape[1] // side
    off = np.abs(a[:rows * side, :columns * side].astype(np.int16) - b[:rows * side, :columns * side])
    return bool(off.reshape(rows, side, columns, side, -1).mean((1, 3)).max(initial=0) > 8)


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
        self.image = image.convert("RGB")
        self.levels = list((pool.map if pool else map)(lambda side: _level(gray(image, side)), LEVELS))

    def compare(self, theirs: Picture) -> tuple[Match, "Place | None"]:
        """맞는 자리도 함께 준다: 같은 파일의 다른 장면·쪽은 그 자리에서 바로 견줄 수 있다."""
        source = _level(theirs.gray.astype(np.float32))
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
        places = []
        for _, mine, points, others in sorted(found, key=lambda f: -f[0])[:3]:
            fit = _fit(points, others)
            if fit is not None:
                places.append(Place(self.image, mine, *fit, source.gray.shape))
        return compare(places, theirs)


def compare(places: "list[Place]", theirs: Picture) -> tuple[Match, "Place | None"]:
    """자리들 가운데 가장 맞는 것."""
    best, best_place = Match(), None
    if places:
        sheet = Sheet(theirs)
        for place in places:
            match = place.compare(sheet)
            if match.score > best.score:
                best, best_place = match, place
        if best.score >= COLORED:
            same, apart = best_place.surfaces(sheet, best.score >= SURE)
            best = replace(best, colors=same and (best.score < SURE or best_place.same_colors(sheet)), apart=apart)
    return best, best_place


def closest(matches: Iterable[Match]) -> Match | None:
    """가장 맞는 것. 색까지 같은 것이 있으면 그 가운데서 고르고, 모양이 거의 같은 것이 여럿이면 색이 더 가까운 것을 고른다."""
    matches = list(matches)
    some = [match for match in matches if match.sure] or matches
    top = max(some, key=lambda match: match.score, default=None)
    if top is None or top.score < COLORED:
        return top
    return max((match for match in some if match.score >= max(top.score - RECOLORED, COLORED)), key=lambda match: match.near)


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


def _cells(colors: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """줄인 색 그림을 칸마다 (작은 칸 넷, RGB) 평균으로. 칸은 _blocks의 것과 두 픽셀 어긋나지만 색을 보는 데는 상관없다."""
    rows, columns, half = *shape, BLOCK // SHRINK // 2
    cut = colors[:rows * 2 * half, :columns * 2 * half].astype(np.float32).reshape(rows, 2, half, columns, 2, half, 3)
    return cut.mean((2, 5)).transpose(0, 2, 1, 3, 4).reshape(rows, columns, 4, 3)


def _patterns(colors: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
    """줄인 색 그림을 칸마다 (점, RGB)로 나눠 채널별 평균을 뺀 것."""
    rows, columns, side = *shape, BLOCK // SHRINK
    cut = colors[:rows * side, :columns * side].astype(np.float32).reshape(rows, side, columns, side, 3)
    cut = cut.transpose(0, 2, 1, 3, 4).reshape(rows, columns, side * side, 3)
    return cut - cut.mean(2, keepdims=True)


def _shared(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """칸마다 두 무늬가 함께 가진 정도. 채널끼리 모두 견주므로, 색이 달라도 같은 자리에 같은 모양이 있으면 크다."""
    return np.linalg.norm(np.swapaxes(a, 2, 3) @ b, axis=(2, 3))


def _shades(mine: np.ndarray, theirs: np.ndarray, gain: float, flat=slice(None)) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(색의 차이, 캡처의 밝기, 원본의 밝기). 화면 전체에서 달라진 색온도와 진하기는 맞춘 뒤에 잰다. 색온도는 `flat`에서 읽는다."""
    light, other = mine.mean(-1, keepdims=True), theirs.mean(-1, keepdims=True)
    a, b, dark, pale = mine[flat], theirs[flat], light[flat], other[flat]
    plain = (np.abs(b - pale).max(-1) < NEUTRAL * pale[..., 0]) & (pale[..., 0] > 40) & (dark[..., 0] > 20)
    if plain.sum() >= 20:
        tint = np.median(a[plain] / dark[plain] / (b[plain] / pale[plain]), axis=0)
        theirs = theirs * np.clip(tint, 1 / WARMTH, WARMTH)
        other = theirs.mean(-1, keepdims=True)
    # 캡처의 색 = 진하기 × 원본의 색. 진하기는 밝기나 무늬의 세기가 달라진 만큼과 VIVID 안에서 가장 잘 맞는 값
    a, b = mine - light, theirs - other
    bright = np.clip(light / np.maximum(other, 1), gain / 2.5, gain * 2.5)
    fit = (a * b).sum(-1, keepdims=True) / np.maximum((b * b).sum(-1, keepdims=True), 1e-3)
    fit = np.clip(fit, VIVID[0] * np.minimum(bright, gain), VIVID[1] * np.maximum(bright, gain))
    return np.linalg.norm(a - fit * b, axis=-1) / gain, light[..., 0], other[..., 0]


def _tones(other: np.ndarray, gain: float, dark: np.ndarray, pale: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """화면 전체의 밝기만 달라졌을 때 원본의 밝기 `other`가 캡처에서 가질 수 있는 (가장 어두운 값, 가장 밝은 값).

    무늬가 맞는 칸(캡처 `dark`, 원본 `pale`)에서 밝기를 읽지만, 글이 모두 흰 바탕에 있으면 어두운 곳이 어떻게 되는지는 알 수 없다:
    무늬의 세기로 이은 직선, 검정을 지나는 직선, 검정과 흰색을 지나는 곡선(감마) 사이면 밝기만 달라진 것으로 본다."""
    if len(pale) < 4:
        return gain * other, gain * other
    x, y = max(float(np.median(pale)), 1.0), max(float(np.median(dark)), 1.0)
    ways = [gain * other + float(np.median(dark - gain * pale)), other * (y / x)]
    if 5 < x < 250 and 5 < y < 250:
        ways.append(255 * np.power(np.clip(other, 0, 255) / 255, np.clip(np.log(y / 255) / np.log(x / 255), 1 / 2.5, 2.5)))
    return np.clip(np.min(ways, axis=0), 0, 255), np.clip(np.max(ways, axis=0), 0, 255)


def _rough(a: np.ndarray) -> np.ndarray:
    """점마다 3×3 안에서 가장 많이 달라지는 채널의 차이."""
    high = low = a
    for axis in (0, 1):
        one, two = [slice(None)] * 3, [slice(None)] * 3
        one[axis], two[axis] = slice(1, None), slice(None, -1)
        one, two = tuple(one), tuple(two)
        up, down = high.copy(), low.copy()
        np.maximum(up[one], high[two], out=up[one])
        np.maximum(up[two], high[one], out=up[two])
        np.minimum(down[one], low[two], out=down[one])
        np.minimum(down[two], low[one], out=down[two])
        high, low = up, down
    return (high - low).max(2)


def _grown(mask: np.ndarray, by: int) -> np.ndarray:
    for _ in range(by):
        out = mask.copy()
        out[1:] |= mask[:-1]
        out[:-1] |= mask[1:]
        out[:, 1:] |= mask[:, :-1]
        out[:, :-1] |= mask[:, 1:]
        mask = out
    return mask


def _parts(mask: np.ndarray) -> np.ndarray:
    """가로세로로 이어진 점끼리 같은 번호(1부터). 아닌 점은 0."""
    out, parent, above = np.zeros(mask.shape, np.int32), [0], []

    def root(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for y, row in enumerate(np.pad(mask, ((0, 0), (1, 1))).astype(np.int8)):
        ends, runs, skip = np.flatnonzero(np.diff(row)).tolist(), [], 0
        for start, end in zip(ends[::2], ends[1::2]):
            number = 0
            while skip < len(above) and above[skip][1] <= start:
                skip += 1
            for left, _, other in above[skip:]:
                if left >= end:
                    break
                other = root(other)
                if number and other != number:
                    parent[max(other, number)] = min(other, number)
                number = min(other, number) if number else other
            if not number:
                number = len(parent)
                parent.append(number)
            out[y, start:end] = number
            runs.append((start, end, number))
        above = runs
    return np.array([root(n) for n in range(len(parent))], np.int32)[out]


class Place:
    """캡처를 원본의 자리에 맞춰 놓은 것. 원본 픽셀 = scale × 캡처 픽셀 + shift."""

    def __init__(self, image: Image.Image, mine: np.ndarray, scale: float, shift: np.ndarray, shape: tuple[int, int]):
        self.shape = shape
        self._image, self._level, self._fit, self._laid = image, mine.shape, (scale, shift), None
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
        alike, gain, drawn = self._look(sheet)
        ratio = self.size / np.maximum(gain * sheet.size, 1e-3)          # 한쪽에만 글자가 있는 칸은 세기가 다르다
        same = drawn & (alike > SAME_BLOCK) & (ratio > .4) & (ratio < 2.5)
        return Match(float(same.sum() / max(drawn.sum(), 1)), int(same.sum()), self.cover)

    def _look(self, sheet: "Sheet") -> tuple[np.ndarray, float, np.ndarray]:
        """(칸마다 무늬의 상관, 캡처의 무늬가 원본보다 센 정도, 무늬가 있는 칸)"""
        alike = np.einsum("rcp,rcp->rc", sheet.pixels, self.pixels) / np.maximum(sheet.size * self.size, 1e-3)
        # 어두운 캡처는 무늬도 옅다: 같은 칸들의 세기 비율로 맞춘 뒤 무늬가 있는 칸을 고른다
        both = self.inside & (alike > SAME_BLOCK) & (sheet.size > 3 * BLOCK)
        gain = float(np.median(self.size[both] / sheet.size[both])) if both.any() else 1.0
        return alike, gain, self.inside & (np.maximum(sheet.size, self.size / max(gain, .1)) > DRAWN * BLOCK)

    def same_colors(self, sheet: "Sheet") -> bool:
        gaps = self.color_gaps(sheet)
        few = (gaps > OTHER_COLOR).sum() < max(OTHER_BLOCKS, OTHER_SHARE * len(gaps))
        return bool(few and gaps.max(initial=0) < STARK)

    def color_gaps(self, sheet: "Sheet") -> np.ndarray:
        """무늬가 맞는 칸마다 색이 다른 정도. 덮인 단추와 자막, 창 테두리는 무늬가 맞지 않아 보지 않는다.

        무늬는 색으로 본다: 회색으로 보면 바탕과 밝기가 같은 선이 보이지 않아, 그 선의 색이 바뀌어도 모른다."""
        gain = max(self._look(sheet)[1], .2)
        mine, theirs = (_patterns(colors, self.inside.shape) for colors in (self.colors, sheet.colors))
        alike = _shared(mine, theirs) / np.maximum(np.sqrt(_shared(mine, mine) * _shared(theirs, theirs)), 1e-3)      # 같은 무늬면 1
        size, other = (np.sqrt((part * part).mean((2, 3))) for part in (mine, theirs))
        look = self.inside & (np.maximum(other, size / gain) > DRAWN) & (alike > COLOR_BLOCK)
        mine, theirs = (_cells(colors, self.inside.shape)[look] for colors in (self.colors, sheet.colors))      # (칸, 작은 칸 넷, RGB)
        return _shades(mine, theirs, gain)[0].max(1, initial=0)

    @property
    def colors(self) -> np.ndarray:
        """캡처를 원본의 자리에 놓은 색. Picture.colors와 같은 크기다."""
        if self._laid is None:
            (height, width), (scale, shift) = self.shape, self._fit
            self._laid = np.asarray(self._image.resize(self._level[::-1], Image.Resampling.HAMMING).transform(
                (width, height), Image.Transform.AFFINE, (1 / scale, 0, -shift[0] / scale, 0, 1 / scale, -shift[1] / scale),
                Image.Resampling.BILINEAR).reduce(SHRINK))
        return self._laid

    def surfaces(self, sheet: "Sheet", judge: bool = True) -> tuple[bool, float]:
        """(무늬 없는 면의 색이 같은지, 겹친 자리 전체에서 색과 밝기가 다른 정도). `judge`가 거짓이면 뒤의 것만 점을 걸러 빨리 잰다."""
        every = 1 if judge else 2
        mine, theirs = (colors[::every, ::every].astype(np.float32) for colors in (self.colors, sheet.colors))
        (scale, shift), height, width = self._fit, *self._level
        y, x = ((np.arange(n) * every + .5) * SHRINK for n in mine.shape[:2])
        edge = 1.5 * SHRINK                                  # 캡처의 가장자리에 걸친 점은 뺀다
        inside = (((y > shift[1] + edge) & (y < shift[1] + scale * height - edge))[:, None]
                  & ((x > shift[0] + edge) & (x < shift[0] + scale * width - edge)))
        if not inside.any():
            return True, 0.0
        alike, gain, drawn = self._look(sheet)
        gain, sure = max(gain, .2), drawn & (alike > COLOR_BLOCK)
        rough = _rough(theirs) if judge else None
        smooth = inside & (rough < FLAT) if judge else inside
        flat = smooth & (_rough(mine) < FLAT * gain) if judge else inside
        gap, light, other = _shades(mine, theirs, gain, flat)
        dark, pale = (_cells(colors, self.inside.shape)[sure].mean((1, 2)) for colors in (self.colors, sheet.colors))
        low, high = _tones(other, gain, dark, pale)
        gap = np.hypot(gap, LIGHT * np.maximum(np.maximum(low - light, light - high), 0) / gain)
        apart = float(np.minimum(gap[inside], 2 * OTHER_COLOR).mean() / (2 * OTHER_COLOR))
        off, good = flat & (gap > OTHER_COLOR), flat & (gap <= OTHER_COLOR)
        if not judge or off.sum() < SURFACE:
            return True, apart
        parts = _parts(smooth)
        wrong, right = (np.bincount(parts[some], minlength=parts.max() + 1) for some in (off, good))
        whole = (wrong / np.maximum(wrong + right, 1))[parts]        # 점이 놓인 면 가운데 바뀐 비율
        old = _grown(rough >= FLAT, 1)
        chance = float(old[inside].mean())
        if chance >= BUSY:
            return True, apart
        parts, beside = _parts(_grown(off, 2)), _grown(good, 3) & inside & ~flat
        for number in np.flatnonzero(np.bincount(parts[off]) >= SURFACE):
            here = off & (parts == number)
            border = _grown(here, 3) & beside
            if whole[here].mean() >= WHOLE and (not border.any() or old[border].mean() - chance >= OWN_EDGE * (1 - chance)):
                return False, apart
        return True, apart


class Sheet:
    """원본 한 장을 칸으로 나눠 둔 것. 여러 자리와 견줄 때 다시 쓴다."""

    def __init__(self, theirs: Picture):
        self.shape, self.colors = theirs.gray.shape, theirs.colors
        self.pixels, self.size = _blocks(_box(theirs.gray.astype(np.float32), 1))
