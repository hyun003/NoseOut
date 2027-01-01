"""캡처로 찾을 때 색을 가르는지 잰다: 글자와 틀은 같고 색만 다른 그림 두 장(상태판, 그래프, 지도, 표, 사진)을 만들어, 한쪽을 찍은 것처럼 바꾼
캡처를 두 장과 견준다.

- 원본: 캡처의 진짜 원본은 확정이어야 한다(어둡게, 밝게, 따뜻하게, 차갑게, 옅게, 압축, 일부만, 재생기나 문서 보기 창째로).
- 다른 색: 색이 다른 쪽만 있으면 '비슷한'이어야 한다.
- 고르기: 둘 다 있으면 진짜 원본을 골라야 한다. 연한 색끼리만 다른 짝('연한')은 이것만 잰다.

문턱은 조정용(tune)으로만 정했다. 확인용(confirm)은 그리는 양식, 색 묶음, 난수, 바꾸는 정도, 사진이 모두 다르고, 방법을 정하기 전에 이 파일로 고정했다.
사진은 저장소에 넣지 않는다: eval_captures.py의 --work 폴더에 있는 photos를 쓴다(picsum.photos, Unsplash 사용 조건). 없으면 사진은 뺀다.

    python scripts/eval_colors.py pairs --split tune --photos 폴더 --sheet 그림.png          만든 짝을 한 장에 모아 보기
    python scripts/eval_colors.py measure --split tune --photos 폴더 --out 결과.json         견주기만
    python scripts/eval_colors.py measure --split tune --lines --out 결과.json              선 색만 다른 꺾은선 그래프 24쌍(위의 다섯 종류와 따로 센다)
    python scripts/eval_colors.py files --split tune --photos 폴더 --work 폴더 --out 결과.json    PDF, 영상, 사진 파일로 만들어 앱과 같은 순서로 찾기 (ffmpeg 필요)
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import os
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from eval_captures import _crop, _player, _resize, _viewer  # noqa: E402
from noseout import captures, matching, media  # noqa: E402

PAIRS = 10                     # 종류마다. 그린 것의 마지막 둘과, 바뀐 곳의 차이가 25보다 작은 사진은 연한 색끼리다
CLEAR, PALE = 30.0, (10.0, 22.0)        # Lab에서의 색 차이
COLORS = {
    "tune": ["#D32F2F", "#388E3C", "#1976D2", "#FBC02D", "#F57C00", "#7B1FA2", "#455A64", "#00897B", "#C2185B", "#5D4037", "#9E9D24", "#EF9A9A",
             "#A5D6A7", "#90CAF9", "#FFF59D", "#1B5E20", "#0D47A1", "#B71C1C"],
    "confirm": ["#E15759", "#59A14F", "#4E79A7", "#F28E2B", "#EDC948", "#B07AA1", "#76B7B2", "#9C755F", "#BAB0AC", "#08519C", "#A50F15", "#006D2C",
                "#54278F", "#FDAE6B", "#C6DBEF", "#C7E9C0", "#FC9272", "#252525"]}
PALES = {"tune": ["#FFEBEE", "#E8F5E9", "#E3F2FD", "#FFFDE7", "#F3E5F5", "#FFE0B2", "#ECEFF1"],
         "confirm": ["#FEE0D2", "#E5F5E0", "#DEEBF7", "#FFFFE5", "#EFEDF5", "#FDD0A2", "#F0F0F0"]}
WORDS = ("압력 온도 유량 전압 회전 습도 진동 농도 수위 부하 정상 점검 대기 운전 정지 서울 부산 대구 인천 광주 대전 울산 세종 매출 비용 이익 재고 주문 반품 "
         "Pressure Flow Voltage Speed Level Load North South East West Central Alpha Beta Gamma Delta Total").split()


def rgb(color) -> np.ndarray:
    return np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], np.float64) if isinstance(color, str) else np.asarray(color, np.float64)


def lab(color: np.ndarray) -> np.ndarray:
    c = np.asarray(color, np.float64) / 255
    c = np.where(c > .04045, ((c + .055) / 1.055) ** 2.4, c / 12.92) @ np.array([[.4124, .2126, .0193], [.3576, .7152, .1192], [.1805, .0722, .9505]])
    c = c / np.array([.9505, 1, 1.089])
    c = np.where(c > .008856, np.cbrt(c), 7.787 * c + 16 / 116)
    return np.stack([116 * c[..., 1] - 16, 500 * (c[..., 0] - c[..., 1]), 200 * (c[..., 1] - c[..., 2])], -1)


def gray(color) -> float:
    return float(rgb(color) @ [.299, .587, .114])


def as_gray(color, level: float) -> tuple[int, int, int]:
    """색상은 그대로 두고 회색으로 봤을 때의 밝기를 `level`로."""
    c = rgb(color)
    for _ in range(20):
        c = np.clip(c + (level - c @ [.299, .587, .114]), 0, 255)
    return tuple(int(round(v)) for v in c)


def two_colors(rng: random.Random, split: str, pale: bool) -> tuple[tuple, tuple]:
    """(원래 색, 바뀐 색). 셋 중 하나는 회색으로 보면 같은 밝기다."""
    low, high = PALE if pale else (CLEAR, 999)
    while True:
        a, b = (tuple(int(v) for v in rgb(c)) for c in rng.sample((PALES if pale else COLORS)[split], 2))
        if rng.random() < 1 / 3:
            b = as_gray(b, gray(a))
        if low <= np.linalg.norm(lab(a) - lab(b)) <= high:
            return a, b


def font(size: int, bold: bool = False):
    return ImageFont.truetype("C:/Windows/Fonts/malgunbd.ttf" if bold else "C:/Windows/Fonts/malgun.ttf", size)


# 그리기. 같은 난수로 두 번 그리고 `mark`(뜻이 있는 색)만 다르다. `first`는 두 장에 같다(첫 장의 색)


def board(draw, rng, size, ink, ground, mark, split, first):
    w, h = size
    if split == "tune":            # 왼쪽에 계기, 오른쪽에 색으로 상태를 알리는 판 하나
        share = rng.choice([.03, .08, .2, .34, .45])
        pw, ph = int(w * min(.55, share ** .5 * 1.1)), int(h * min(.86, share ** .5 * .95))
        x, y = w - pw - rng.randint(30, 60), (h - ph) // 2
        frame = rng.choice([(int(gray(first)),) * 3, (76, 76, 76), (230, 230, 230), (20, 24, 30), None])
        if frame:
            draw.rectangle((x - 22, y - 22, x + pw + 22, y + ph + 22), fill=frame)
        (draw.rectangle if rng.random() < .6 else draw.ellipse)((x, y, x + pw, y + ph), fill=mark)
        for i in range(9):
            draw.text((40, 40 + i * h // 11), f"{rng.choice(WORDS)} {rng.uniform(1, 900):.1f}", ink, font(30))
        if rng.random() < .4:
            draw.text((x + 20, y + 20), rng.choice(WORDS), "white", font(34, True))
        return
    rows, columns = rng.choice([(3, 4), (4, 5), (2, 3)])      # 타일을 늘어놓은 상황판. 몇 칸의 색이 다르다
    changed, others = set(rng.sample(range(rows * columns), rng.randint(1, 3))), [(96, 110, 120), (140, 150, 150), (60, 70, 84)]
    draw.text((36, 20), f"{rng.choice(WORDS)} {rng.choice(WORDS)}", ink, font(34, True))
    for i in range(rows * columns):
        tw, th = (w - 60) // columns, (h - 110) // rows
        x, y = 30 + i % columns * tw, 85 + i // columns * th
        base = rng.choice(others)
        draw.rounded_rectangle((x + 8, y + 8, x + tw - 8, y + th - 8), 14, fill=mark if i in changed else base)
        draw.text((x + 24, y + 18), rng.choice(WORDS), "white", font(24))
        draw.text((x + 24, y + 54), f"{rng.uniform(1, 99):.1f}", "white", font(36, True))


def chart(draw, rng, size, ink, ground, mark, split, first):
    w, h = size
    draw.text((40, 18), f"{rng.choice(WORDS)} {rng.choice(WORDS)} {rng.randint(2001, 2030)}", ink, font(32, True))
    if split == "tune":            # 막대 두 묶음 가운데 하나
        count, other = rng.randint(4, 9), rng.choice([(120, 130, 140), (200, 200, 205), (70, 90, 120)])
        step = (w - 160) // count
        for i in range(count):
            for k, color in enumerate((mark, other)):
                top = h - 90 - int((h - 200) * rng.uniform(.1, 1))
                x = 100 + i * step + k * step * .38
                draw.rectangle((x, top, x + step * .36, h - 90), fill=color)
            draw.text((100 + i * step, h - 80), rng.choice(WORDS), ink, font(20))
        draw.line((90, 90, 90, h - 90, w - 40, h - 90), ink, 2)
        for i in range(5):
            draw.text((30, 90 + i * (h - 200) // 5), str(rng.randint(10, 99)), ink, font(18))
        return
    if rng.random() < .5:          # 원그래프의 한 조각
        start, r = rng.uniform(0, 360), h * .38
        shares = [rng.uniform(.4, 1.5) for _ in range(5)]
        rest = [(110, 120, 135), (165, 172, 180), (205, 208, 212), (80, 88, 100)]
        for i, part in enumerate(shares):
            end = start + 360 * part / sum(shares)
            draw.pieslice((w * .36 - r, h * .54 - r, w * .36 + r, h * .54 + r), start, end, fill=mark if i == 2 else rest[i % 4], outline=ground, width=3)
            draw.rectangle((w * .68, 140 + i * 70, w * .68 + 34, 174 + i * 70), fill=mark if i == 2 else rest[i % 4])
            draw.text((w * .68 + 50, 138 + i * 70), f"{rng.choice(WORDS)} {part * 20:.0f}%", ink, font(25))
            start = end
        return
    xs = np.linspace(90, w - 50, 30)                 # 쌓은 영역 그래프의 아래 영역
    ys = h - 90 - (h - 260) * (.25 + .5 * np.abs(np.interp(np.arange(30), np.linspace(0, 29, 6), [rng.random() for _ in range(6)])))
    draw.polygon([(90, h - 90), *zip(xs, ys - (h - 260) * .22), (w - 50, h - 90)], fill=(170, 176, 184))
    draw.polygon([(90, h - 90), *zip(xs, ys), (w - 50, h - 90)], fill=mark)
    for i in range(6):
        draw.text((90 + i * (w - 160) // 6, h - 80), str(rng.randint(2001, 2030)), ink, font(20))


def country(draw, rng, size, ink, ground, mark, split, first):
    w, h = size
    if split == "tune":            # 구역마다 색을 칠한 지도
        count = rng.randint(9, 22)
        points = np.array([(rng.uniform(0, w), rng.uniform(0, h)) for _ in range(count)])
        yy, xx = np.mgrid[0:h, 0:w]
        wave = 12 * np.sin(yy / 23) + 9 * np.sin(xx / 31)
        near = ((xx[..., None] + wave[..., None] - points[:, 0]) ** 2 + (yy[..., None] + wave[..., None] - points[:, 1]) ** 2).argmin(2)
        base = [(214, 222, 208), (226, 214, 196), (205, 214, 226), (236, 230, 200), (220, 206, 220)]
        colors = np.array([rng.choice(base) for _ in range(count)], np.uint8)
        colors[rng.sample(range(count), rng.randint(1, 3))] = mark
        edge = np.zeros((h, w), bool)
        edge[:, 1:] |= near[:, 1:] != near[:, :-1]
        edge[1:] |= near[1:] != near[:-1]
        picture = Image.fromarray(np.where(edge[..., None], np.uint8(90), colors[near]))
        draw._image.paste(picture, (0, 0))
        for x, y in points:
            draw.text((x - 20, y - 12), rng.choice(WORDS), (40, 40, 40), font(20))
        return
    draw.rectangle((0, 0, w, h), fill=(242, 239, 230))         # 길 지도: 강이나 공원, 또는 굵은 경로의 색
    path = [(rng.uniform(0, w), rng.uniform(0, h)) for _ in range(5)]
    route = rng.random() < .5
    water = [(-50, h * rng.uniform(.3, .6)), (w * .4, h * rng.uniform(.2, .7)), (w + 50, h * rng.uniform(.3, .6))]
    draw.line(water, (170, 211, 223) if route else mark, rng.randint(70, 150), "curve")
    for _ in range(14):
        a, b = (rng.uniform(0, w), rng.uniform(0, h)), (rng.uniform(0, w), rng.uniform(0, h))
        draw.line((a, b), (255, 255, 255), rng.choice([6, 10]))
    if route:
        draw.line(path, mark, rng.choice([12, 18, 26]), "curve")
    for _ in range(16):
        draw.text((rng.uniform(20, w - 100), rng.uniform(20, h - 40)), rng.choice(WORDS), (70, 70, 70), font(19))


def table(draw, rng, size, ink, ground, mark, split, first):
    w, h = size
    rows, columns = rng.randint(6, 10), rng.randint(4, 7)
    cw, ch = (w - 80) // columns, (h - 110) // rows
    draw.text((40, 18), f"{rng.choice(WORDS)} {rng.choice(WORDS)}", ink, font(32, True))
    if split == "tune":            # 강조한 줄이나 머리글
        marked = {(row, column) for row in rng.sample(range(rows), rng.randint(1, 2)) for column in range(columns)}
    else:                          # 색으로 값을 나타낸 칸
        marked = set(rng.sample([(row, column) for row in range(rows) for column in range(1, columns)], rng.randint(2, rows)))
    for row in range(rows):
        for column in range(columns):
            box = (40 + column * cw, 80 + row * ch, 40 + (column + 1) * cw, 80 + (row + 1) * ch)
            plain = (232, 236, 240) if row % 2 else None
            if split == "confirm" and column and rng.random() < .3:
                plain = rng.choice([(190, 200, 210), (214, 220, 226), (150, 162, 176)])
            fill = mark if (row, column) in marked else plain
            draw.rectangle(box, fill=fill, outline=(160, 160, 160) if rng.random() < 2 else None)
            light = gray(fill if fill is not None and (row, column) not in marked else ground) < 128
            draw.text((box[0] + 12, box[1] + ch / 2 - 14), rng.choice(WORDS) if column == 0 else f"{rng.uniform(0, 1000):.1f}",
                      "white" if light else (30, 30, 30), font(22))


def photo(image: Image.Image, rng: random.Random) -> tuple[Image.Image, Image.Image] | None:
    """사진과, 한 가지 색의 물건만 다른 색으로 바꾼 사진. 밝기는 그대로다. 그럴 만한 색이 없으면 None."""
    image = image.convert("RGB")
    image.thumbnail((1280, 1280))
    hsv = np.asarray(image.convert("HSV")).astype(int)
    strong = (hsv[..., 1] > 90) & (hsv[..., 2] > 60)
    if strong.mean() < .03:
        return None
    counts = np.bincount(hsv[..., 0][strong], minlength=256)
    hue = int(np.convolve(np.r_[counts, counts, counts], np.ones(25), "same")[256:512].argmax())
    mask = strong & (np.abs((hsv[..., 0] - hue + 128) % 256 - 128) < 20)
    soft = np.asarray(Image.fromarray((mask * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(2)), np.float64)[..., None] / 255
    other = hsv.copy()
    other[..., 0] = (other[..., 0] + rng.choice([64, 96, 128, 160])) % 256
    old, new = np.asarray(image, np.float64), np.asarray(Image.fromarray(other.astype(np.uint8), "HSV").convert("RGB"), np.float64)
    weights = np.array([.299, .587, .114])
    new = np.clip(new + ((old - new) @ weights)[..., None], 0, 255)
    return image, Image.fromarray((old * (1 - soft) + new * soft).round().astype(np.uint8))


def pairs(split: str, photos: Path | None) -> list[dict]:
    out = []
    for kind, paint in (("상태판", board), ("그래프", chart), ("지도", country), ("표", table)):
        for number in range(PAIRS):
            rng, pale = random.Random(f"colors-{split}-{kind}-{number}"), number >= PAIRS - 2
            size = rng.choice([(1280, 720), (1000, 640), (1024, 768), (1400, 900)])
            dark = rng.random() < .3 and not pale
            ground, ink = rng.choice([((32, 36, 44), (225, 228, 232)), ((14, 17, 23), (210, 214, 220))] if dark else [((255, 255, 255), (34, 34, 34)), ((250, 247, 240), (40, 40, 48))])
            seed, two, marks = rng.random(), [], two_colors(rng, split, pale)
            for mark in marks:
                image = Image.new("RGB", size, ground)
                paint(ImageDraw.Draw(image), random.Random(seed), size, ink, ground, mark, split, marks[0])
                two.append(image)
            out.append(dict(name=f"{kind} {number}", kind=kind, pale=pale, images=two))
    if photos is not None:         # eval_captures.py와 같은 순서로 섞어, 조정용과 확인용에 번갈아 나눈다
        files = sorted(photos.glob("p*.jpg"), key=lambda path: int(path.stem[1:]))
        random.Random("colors-photos").shuffle(files)
        for path in files[("tune", "confirm").index(split)::2]:
            with Image.open(path) as image:
                two = photo(image, random.Random(f"colors-{split}-{path.stem}"))
            if two is not None and sum(pair["kind"] == "사진" for pair in out) < PAIRS:
                out.append(dict(name=f"사진 {path.stem}", kind="사진", pale=False, images=list(two)))
    return _measured(out)


def _measured(out: list[dict]) -> list[dict]:
    for pair in out:
        a, b = (np.asarray(image, np.float64) for image in pair["images"])
        differs = np.abs(a - b).max(2) > 8
        pair["share"] = float(differs.mean())
        pair["difference"] = float(np.linalg.norm(lab(a[differs]) - lab(b[differs]), axis=1).mean()) if differs.any() else 0.0
        if pair["kind"] == "사진":
            pair["pale"] = pair["difference"] < 25
    return out


def lines(split: str, count: int = 24) -> list[dict]:
    """꺾은선 그래프에서 선 하나의 색만 다른 짝. 셋 가운데 둘은 선이 바탕과 회색으로 같은 밝기라, 회색의 무늬만 보면 선이 보이지 않는다."""
    out = []
    for number in range(count):
        rng = random.Random(f"lines-{split}-{number}")
        size, same = rng.choice([(1000, 640), (1280, 720), (1400, 900)]), number % 3 > 0
        w, h = size
        width = ((2, 3, 4, 6, 9, 12, 16, 22) if split == "tune" else (3, 5, 7, 10, 14, 18, 24, 8))[number % 8]
        grounds = {"tune": [(76, 76, 76), (48, 52, 60), (120, 124, 130), (160, 164, 170)], "confirm": [(64, 70, 66), (92, 92, 100), (135, 130, 124), (150, 156, 150)]}[split]
        ground = rng.choice(grounds + ([] if same else [(255, 255, 255), (20, 24, 30), (200, 204, 208)]))      # 아주 밝거나 어두우면 밝기가 같은 다른 색이 없다
        while True:
            marks = [tuple(int(v) for v in rgb(color)) for color in rng.sample(COLORS[split], 2)]
            if same:
                marks = [as_gray(color, gray(ground)) for color in marks]
            if np.linalg.norm(lab(marks[0]) - lab(marks[1])) > CLEAR:
                break
        seed, two = rng.random(), []
        for mark in marks:
            image = Image.new("RGB", size, (250, 251, 255) if split == "tune" else ground)
            (_beside if split == "tune" else _across)(ImageDraw.Draw(image), random.Random(seed), w, h, ground, mark, width)
            two.append(image)
        out.append(dict(name=f"선 {number} {width}px{' 같은 밝기' if same else ''}", kind="선 (바탕과 같은 밝기)" if same else "선", pale=False, images=two))
    return _measured(out)


def _beside(draw, rng, w, h, ground, mark, width):
    """왼쪽에 이름과 막대, 오른쪽에 바탕색을 칠한 칸과 꺾은선 하나."""
    ink = (24, 44, 80)
    draw.text((40, 24), f"{rng.choice(WORDS)} {rng.choice(WORDS)} {rng.randint(2001, 2030)}", ink, font(36, True))
    for i in range(8):
        y = 110 + i * (h - 150) // 8
        draw.text((40, y), f"{rng.choice(WORDS)} {rng.randint(1, 99)}", ink, font(20))
        draw.text((w * .19, y), f"{rng.randint(1, 99)}%", ink, font(20))
        draw.rectangle((w * .27, y + 2, w * .27 + rng.random() * w * .24, y + 22), fill=(106, 122, 172))
        draw.line((40, y + 36, w * .51, y + 36), (130, 155, 184), 2)
    x0, y0, x1, y1 = w * .54, 80, w * .96, h * .92
    draw.rectangle((x0, y0, x1, y1), fill=ground)
    count = rng.randint(5, 12)
    draw.line([(x0 + 25 + (x1 - x0 - 50) * i / (count - 1), rng.uniform(y0 + 40, y1 - 40)) for i in range(count)], fill=mark, width=width, joint="curve")


def _across(draw, rng, w, h, ground, mark, width):
    """바탕 전체에 눈금과 매끄러운 선 셋. 가운데 하나의 색이 뜻이고, 반은 범례에도 그 색이 있다."""
    ink = (236, 238, 240) if gray(ground) < 128 else (26, 28, 32)
    faint = tuple(int(g + (i - g) * .22) for g, i in zip(ground, ink))
    draw.text((50, 20), f"{rng.choice(WORDS)} / {rng.choice(WORDS)} {rng.randint(1, 12)}", ink, font(30, True))
    for i in range(7):
        y = 90 + i * (h - 170) // 6
        draw.line((90, y, w - 40, y), faint, 1)
        draw.text((36, y - 12), str(rng.randint(10, 990)), ink, font(17))
    for i in range(9):
        draw.text((90 + i * (w - 180) // 8, h - 62), f"{rng.choice(WORDS)}", ink, font(17))
    xs = np.linspace(95, w - 50, 160)
    for color, thick in ((faint, 4), (mark, width), (tuple(int(g + (i - g) * .6) for g, i in zip(ground, ink)), 3)):
        wave = sum(rng.uniform(.2, 1) * np.sin(xs / w * rng.uniform(3, 17) + rng.uniform(0, 6)) for _ in range(3))
        draw.line(list(zip(xs, h * rng.uniform(.4, .6) - wave * h * .11)), fill=color, width=thick, joint="curve")
    if rng.random() < .5:
        draw.rectangle((w - 210, 30, w - 186, 54), fill=mark)
        draw.text((w - 176, 28), rng.choice(WORDS), ink, font(20))


# 찍은 것처럼 바꾸기


def scaled(image: Image.Image, by, add: float = 0) -> Image.Image:
    return Image.fromarray(np.clip(np.asarray(image, np.float64) * by + add, 0, 255).round().astype(np.uint8))


def jpeg(image: Image.Image, quality: int) -> Image.Image:
    data = io.BytesIO()
    image.save(data, "JPEG", quality=quality)
    return Image.open(io.BytesIO(data.getvalue())).convert("RGB")


def _pale(image, rng):
    white = rng.uniform(.12, .28)
    return scaled(image, 1 - white, 255 * white)


CHANGES = {
    "그대로": lambda image, rng: _resize(image, rng),
    "어둡게": lambda image, rng: scaled(_resize(image, rng), rng.uniform(.4, .8)),
    "밝게": lambda image, rng: scaled(_resize(image, rng), rng.uniform(1.05, 1.18)),
    "따뜻하게": lambda image, rng: scaled(_resize(image, rng), (1, rng.uniform(.9, .97), rng.uniform(.74, .88))),
    "차갑게": lambda image, rng: scaled(_resize(image, rng), (rng.uniform(.82, .92), rng.uniform(.95, 1), 1)),
    "옅게": lambda image, rng: _pale(_resize(image, rng), rng),
    "대비 낮게": lambda image, rng: ImageEnhance.Contrast(_resize(image, rng)).enhance(rng.uniform(.65, .85)),
    "압축": lambda image, rng: jpeg(_resize(image, rng), rng.randint(30, 60)),
    "일부만": lambda image, rng: _resize(_crop(image, rng), rng, 500, 1100),
    "재생기": lambda image, rng: _player(image, rng, False),
    "어두운 재생기": lambda image, rng: scaled(_player(image, rng, True), rng.uniform(.6, .95)),
    "문서 보기 창": lambda image, rng: _viewer(image, rng, False),
    "작고 어둡고 압축": lambda image, rng: jpeg(scaled(_resize(image, rng, 480, 720), rng.uniform(.55, .8)), rng.randint(40, 65))}


def compare_pair(pair: dict) -> list[dict]:
    """두 장을 저마다 찍어 두 장과 견준다."""
    sources, rows = [matching.Picture.of(image) for image in pair["images"]], []
    with matching.one_thread():
        for change, make in CHANGES.items():
            for own in (0, 1):
                capture = matching.Capture(make(pair["images"][own], random.Random(f"{pair['name']}-{change}-{own}")))
                matches = [capture.compare(source)[0] for source in sources]
                best = matching.closest([matches[1 - own], matches[own]])
                rows.append(dict(pair=pair["name"], kind=pair["kind"], pale=pair["pale"], share=round(pair["share"], 4),
                                 difference=round(pair["difference"], 1), change=change, own=own, score=round(matches[own].score, 4),
                                 other_score=round(matches[1 - own].score, 4), original=bool(matches[own].sure), other=bool(matches[1 - own].sure),
                                 chosen=best is matches[own]))
    return rows


def summary(rows: list[dict]) -> dict:
    """모양이 확실하게 맞은(0.80 이상) 캡처에서 센다. 많이 잘려 모양이 덜 맞은 것은 색을 견주지 않는다."""
    table = {}
    for kind in (*dict.fromkeys(row["kind"] for row in rows), *CHANGES, "모두"):
        some = [row for row in rows if kind in (row["kind"], row["change"], "모두")]
        shaped = [row for row in some if row["score"] >= matching.SURE]
        clear, pale = ([row for row in shaped if row["pale"] == wanted] for wanted in (False, True))
        both = [row for row in clear if row["other_score"] >= matching.SURE]
        if some:
            table[kind] = {"캡처": len(some), "모양이 맞은 것": len(shaped), "원본을 확정": sum(row["original"] for row in shaped),
                           "색이 다른 짝과 모양이 맞은 것": len(both), "색이 다른 것을 확정(잘못)": sum(row["other"] for row in both),
                           "둘 가운데 원본을 고름": f"{sum(row['chosen'] for row in clear)}/{len(clear)}",
                           "연한 짝에서 원본을 고름": f"{sum(row['chosen'] for row in pale)}/{len(pale)}"}
    return table


# 파일로 만들어 앱과 같은 순서로 찾기


def search_files(job: tuple[dict, str]) -> list[dict]:
    """한 장만 든 PDF·영상·사진과 두 장이 모두 든 것에서 찾는다. 벡터는 모두 같게 두어 견주기만으로 정하게 한다."""
    from noseout.indexer import _write_versions
    from noseout.store import DIM, IndexStore

    pair, base = job
    vector, rows = np.eye(1, DIM, dtype=np.float32)[0], []
    with tempfile.TemporaryDirectory(dir=base) as folder:
        folder = Path(folder)
        for i, image in enumerate(pair["images"]):
            image = image.crop((0, 0, image.width // 2 * 2, image.height // 2 * 2))
            image.save(folder / f"{i}.png")
        blank = Image.new("RGB", image.size, "white")
        ImageDraw.Draw(blank).text((80, 80), "Contents 1 2 3 4 5 6 7 8 9", "black", font(40))
        blank.save(folder / "2.png")
        for name, order in (("둘 다", (2, 0, 1)), ("0만", (2, 0)), ("1만", (2, 1))):
            store = IndexStore(folder / f"{name}.sqlite")
            _write_versions(store)

            def add(path: Path, kind: str, info: dict, *segments):
                status = path.stat()
                file = store.upsert_file(str(path), kind, status.st_size, status.st_mtime, 1, 1)
                store.finish(file, "done", info=info)
                for segment, at, end in segments:
                    store.add_segment(file, segment, "image", at, vector=vector, loc_end=end)

            pages = [Image.open(folder / f"{i}.png").convert("RGB") for i in order]
            pages[0].save(folder / f"{name}.pdf", save_all=True, append_images=pages[1:], quality=92)
            add(folder / f"{name}.pdf", "pdf", {"pages": len(pages)}, *(("page_image", n + 1, None) for n in range(len(pages))))
            shots = [part for i in order for part in ("-loop", "1", "-framerate", "10", "-t", "8", "-i", str(folder / f"{i}.png"))]
            subprocess.run([media.find("ffmpeg"), "-v", "error", "-y", *shots, "-filter_complex", f"concat=n={len(order)}", "-g", "25", "-threads", "2",
                            "-c:v", "mpeg4", "-q:v", "4", "-pix_fmt", "yuv420p", str(folder / f"{name}.mp4")], check=True)
            add(folder / f"{name}.mp4", "video", {"duration": 8.0 * len(order)}, ("frame", 0.0, 8.0 * len(order)))
            for i in order[1:]:
                add(folder / f"{i}.png", "image", {}, ("image", None, None))
            store.commit()
            for own in (0, 1):
                for change in ("그대로", "재생기", "작고 어둡고 압축"):
                    capture = CHANGES[change](pair["images"][own], random.Random(f"{pair['name']}-files-{change}-{own}"))
                    for kind in ("pdf", "video", "image"):       # 따로 찾는다: 사진을 찾으면 틀도 다른 영상은 훑지 않는다
                        finder = captures.Finder(store, capture, lambda: "", lambda: vector, kinds={kind})
                        for _ in finder.find():
                            pass
                        found = finder.ordered()
                        row = dict(pair=pair["name"], kind=pair["kind"], pale=pair["pale"], files=name, own=own, change=change, source=kind)
                        if own not in order:                     # 색이 다른 것만 있다: '비슷한'이거나 나오지 않아야 한다
                            row["right"] = not any(hit.sure for hit in found)
                        elif not found:
                            row["right"] = False
                        else:
                            place, top = order.index(own), found[0]
                            row["sure"] = bool(top.sure)
                            if kind == "pdf":
                                row["right"] = top.loc == place + 1
                            elif kind == "image":
                                row["right"] = Path(top.path).name == f"{own}.png"
                            else:                                # 색이 바뀐 시각부터만 표시한다
                                row["right"] = len(top.moments) == 1 and abs(top.moments[0].start - 8 * place) <= 1 and abs(top.moments[0].end - 8 * (place + 1)) <= 1
                                row["moments"] = [[moment.start, moment.end] for moment in top.moments]
                        rows.append(row)
            store.close()
    return rows


def files_summary(rows: list[dict]) -> dict:
    table: dict = {}
    for pale in (False, True):
        for source, name in (("pdf", "PDF의 쪽"), ("video", "영상의 시각"), ("image", "사진")):
            some = [row for row in rows if row["source"] == source and row["pale"] == pale]
            has = [row for row in some if row["files"] == "둘 다" or row["files"][0] == str(row["own"])]
            lacks = [row for row in some if row not in has]
            table[name + (" (연한 짝)" if pale else "")] = {
                "원본이 있을 때 맞는 자리": f"{sum(row['right'] for row in has)}/{len(has)}", "그중 확정": sum(row["right"] and row["sure"] for row in has),
                "색이 다른 것만 있을 때 확정하지 않음": f"{sum(row['right'] for row in lacks)}/{len(lacks)}"}
    return table


def sheet(made: list[dict], out: Path) -> None:
    wide, columns = 230, 5
    page = Image.new("RGB", (columns * (2 * wide + 20), (len(made) + columns - 1) // columns * 200), "gray")
    for i, pair in enumerate(made):
        x, y = i % columns * (2 * wide + 20), i // columns * 200
        for k, image in enumerate(pair["images"]):
            small = image.copy()
            small.thumbnail((wide, 170))
            page.paste(small, (x + k * (wide + 4), y + 22))
        ImageDraw.Draw(page).text((x + 4, y + 2), f"{pair['name']} {pair['share']:.1%} 차이 {pair['difference']:.0f}", "white", font(14))
    page.save(out)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["pairs", "measure", "files"])
    parser.add_argument("--split", choices=["tune", "confirm"], default="tune")
    parser.add_argument("--photos", type=Path)
    parser.add_argument("--lines", action="store_true", help="다섯 종류 대신 선 색만 다른 꺾은선 그래프로")
    parser.add_argument("--work", type=Path, help="files: 시험용 파일을 잠깐 만들 폴더")
    parser.add_argument("--sheet", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 4) // 2 - 1))
    options = parser.parse_args()
    made = lines(options.split) if options.lines else pairs(options.split, options.photos)
    if options.what == "pairs":
        print(collections.Counter(pair["kind"] for pair in made))
        return sheet(made, options.sheet)
    with ProcessPoolExecutor(options.workers) as pool:
        if options.what == "measure":
            rows = [row for part in pool.map(compare_pair, made) for row in part]
            table = summary(rows)
        else:
            rows = [row for part in pool.map(search_files, [(pair, str(options.work)) for pair in made]) for row in part]
            table = files_summary(rows)
    if options.out:
        options.out.write_text(json.dumps({"table": table, "rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(table, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
