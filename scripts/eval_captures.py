"""캡처로 원본 찾기를 잰다: 영상, PDF, 사진을 색인하고, 거기서 만든 캡처와 색인에 없는 것의 캡처로 찾아 정답과 견준다.

캡처와 정답은 결과를 보기 전에 정했다. 자료를 둘로 나눠 조정용(tune)으로 방법과 문턱을 정하고 확인용(confirm)은 한 번만 쟀다.
자료는 저장소에 넣지 않는다(--work 폴더). 받을 것은 아래 이름으로 둔다.
    talks/<번호>.mp4, <번호>.pdf   FOSDEM 2024 강연 1962, 2671(조정), 2848, 2231(확인)과 색인하지 않을 2523의 PDF (CC BY, fosdem.org)
    movies/bunny.m4v, sintel.mp4   Big Buck Bunny, 색인하지 않을 Sintel (CC BY, blender.org)
    photos/p<번호>.jpg             picsum.photos의 사진 56장 이상 (Unsplash 사용 조건)
강의 네 편은 이 스크립트가 그린다. 같은 틀의 슬라이드 36쪽씩이고, 한 줄씩 나타나는 것과 숫자 몇 개만 다른 표가 섞여 있다. 글꼴과 배경이
일정하고 손글씨나 레이저 포인터가 없어 실제 강의 녹화보다 쉽다. 8쪽은 영상과 PDF에 넣지 않고 "틀은 같지만 색인에 없는" 캡처로 쓴다.

    python scripts/eval_captures.py lectures --work 폴더     강의 영상과 PDF 그리기 (ffmpeg 필요)
    python scripts/eval_captures.py cases    --work 폴더     캡처와 정답 만들기
    python scripts/eval_captures.py index    --work 폴더     제품의 색인기로 색인하고, 캡처의 글자와 벡터를 구해 둔다 (엔진 필요)
    python scripts/eval_captures.py measure  --work 폴더 --split tune|confirm --out 결과.json [--no-words] [--no-engine] [--kinds video] [--part 0/5]
    python scripts/eval_captures.py vectors  --work 폴더 --split tune|confirm      그림 벡터만으로 찾았을 때
    python scripts/eval_captures.py score    --work 폴더 결과.json ...
measure는 여러 개를 --part로 나눠 함께 돌릴 수 있다. 그때의 시간은 한 장만 찾을 때보다 길다.
"""

from __future__ import annotations

import argparse
import collections
import io
import json
import os
import pickle
import random
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from noseout import captures, media, ocr  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

TALKS = {"1962": ("tune", 953), "2671": ("tune", 870), "2848": ("confirm", 737), "2231": ("confirm", 730)}     # 묶음, 길이(초)
OTHER_TALK = "2523"
W, H = 1280, 720
KINDS = ["plain", "window", "crop", "dim", "dark window", "crop small"]

LECTURES = {
    "통계학_3주차": dict(font="Malgun Gothic", ground="#FFFFFF", bar="#1F4E79", ink="#222222", korean=True, split="tune", topics=[
        ("표본분포", ["모집단", "표본평균", "표준오차", "중심극한정리", "정규분포", "표본 크기"]),
        ("신뢰구간", ["모평균", "신뢰수준", "임곗값", "t 분포", "자유도", "구간의 너비"]),
        ("가설검정", ["귀무가설", "대립가설", "유의수준", "p값", "제1종 오류", "검정력"]),
        ("분산분석", ["집단 간 변동", "집단 내 변동", "F 통계량", "사후 검정", "등분산", "효과 크기"])]),
    "Biology_Week5": dict(font="Georgia", ground="#FDFBF5", bar="#2E6B4F", ink="#1C1C1C", korean=False, split="tune", topics=[
        ("Cell Membrane", ["phospholipid bilayer", "membrane protein", "cholesterol", "fluid mosaic model", "receptor", "ion channel"]),
        ("Active Transport", ["ATP hydrolysis", "sodium pump", "gradient", "symporter", "antiporter", "vesicle"]),
        ("Cell Signaling", ["ligand", "G protein", "second messenger", "kinase cascade", "phosphorylation", "feedback"])]),
    "경제학_7강": dict(font="Batang", ground="#FFFFFF", bar="#7A1F2B", ink="#202020", korean=True, split="confirm", topics=[
        ("수요와 공급", ["가격 탄력성", "균형 가격", "소비자 잉여", "생산자 잉여", "대체재", "보완재"]),
        ("시장 구조", ["완전경쟁", "독점", "과점", "진입 장벽", "한계비용", "가격 차별"]),
        ("통화 정책", ["기준금리", "공개시장 운영", "지급준비율", "물가 안정", "통화량", "기대 인플레이션"]),
        ("국제 무역", ["비교 우위", "관세", "환율", "무역 수지", "수입 할당", "교역 조건"])]),
    "Algorithms_Lecture9": dict(font="Segoe UI", ground="#1E2430", bar="#E0A030", ink="#ECECEC", korean=False, split="confirm", topics=[
        ("Shortest Paths", ["relaxation", "Dijkstra", "Bellman-Ford", "priority queue", "negative cycle", "predecessor"]),
        ("Dynamic Programming", ["overlapping subproblem", "memoization", "recurrence", "state", "transition", "tabulation"]),
        ("Network Flow", ["residual graph", "augmenting path", "min cut", "capacity", "Ford-Fulkerson", "bipartite matching"])]),
}
KOREAN = ["{a}은(는) {b}와(과) 함께 살펴보아야 한다", "{a}이(가) 커지면 {b}은(는) 대체로 작아진다", "{b}을(를) 먼저 구한 뒤 {a}을(를) 계산한다",
          "{a}의 정의에는 {b}이(가) 들어간다", "실제 자료에서는 {a}을(를) 정확히 알기 어렵다", "예외: {b}이(가) {n}보다 작을 때",
          "{a} = {n}.{m}, {b} = {m}.{n}", "지난 시간의 {b} 예제를 다시 풀어 본다", "과제 {m}번: {a}을(를) 설명하시오"]
ENGLISH = ["{a} depends on {b} in most cases", "When {a} increases, {b} tends to decrease", "Compute {b} first, then update {a}",
           "By definition, {a} includes {b}", "In practice {a} is hard to observe directly", "Exception: {b} is below {n}",
           "{a} = {n}.{m}, {b} = {m}.{n}", "Recall the {b} example from last week", "Exercise {m}: explain {a}"]


# 강의 그리기


def slides(lecture: dict, rng: random.Random, count: int) -> list[dict]:
    """틀이 같은 슬라이드: 글머리표(한 줄씩 나타나는 것 포함), 표, 막대그래프, 글이 거의 없는 그림."""
    out: list[dict] = []
    topics = lecture["topics"]
    while len(out) < count:
        title, words = topics[min(len(topics) - 1, len(out) * len(topics) // count)]
        kind = rng.choice(["points", "points", "build", "table", "table", "bars", "picture"])
        about, _ = rng.sample(words, 2)

        def line() -> str:
            x, y = rng.sample(words, 2)
            return rng.choice(KOREAN if lecture["korean"] else ENGLISH).format(a=x, b=y, n=rng.randint(1, 99), m=rng.randint(1, 9))

        base = dict(title=f"{title}: {about}", kind=kind, seed=rng.randint(0, 10 ** 9))
        if kind in ("points", "build"):
            lines = [line() for _ in range(rng.randint(4, 6))]
            if kind == "build":
                out += [dict(base, kind="points", lines=lines[:n]) for n in range(max(2, len(lines) - 2), len(lines) + 1)]
            else:
                out.append(dict(base, lines=lines))
        elif kind == "table":
            rows = [[rng.choice(words)] + [f"{rng.uniform(0, 100):.2f}" for _ in range(4)] for _ in range(5)]
            first = dict(base, rows=rows, lines=[line()])
            out.append(first)
            if rng.random() < .5:            # 숫자 세 개만 다른 표
                other = [row[:] for row in rows]
                for row in other[1:4]:
                    row[rng.randint(1, 4)] = f"{rng.uniform(0, 100):.2f}"
                out.append(dict(first, rows=other))
        elif kind == "bars":
            out.append(dict(base, bars=[rng.uniform(.1, 1) for _ in range(7)], names=[rng.choice(words) for _ in range(7)], lines=[line()]))
        else:
            out.append(dict(base, lines=[]))
    return out[:count]


def paint(painter, lecture: dict, slide: dict, page: int, name: str) -> None:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QPen

    ink, bar = QColor(lecture["ink"]), QColor(lecture["bar"])
    flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)

    def text(x, y, w, h, words, size, bold=False, color=None):
        font = QFont(lecture["font"])
        font.setPixelSize(size)
        font.setBold(bold)
        painter.setFont(font)
        painter.setPen(color or ink)
        painter.drawText(QRectF(x, y, w, h), flags, words)

    painter.fillRect(QRectF(0, 0, W, H), QColor(lecture["ground"]))
    painter.fillRect(QRectF(0, 0, W, 92), bar)
    text(48, 22, 1180, 60, slide["title"], 40, True, QColor("#FFFFFF"))
    painter.fillRect(QRectF(0, 684, W, 3), bar)
    text(48, 692, 700, 26, name.replace("_", " "), 16)
    text(1150, 692, 90, 26, str(page), 16)
    y = 130
    if slide["kind"] == "points":
        for line in slide["lines"]:
            painter.fillRect(QRectF(60, y + 14, 10, 10), bar)
            text(90, y, 1080, 80, line, 30)
            y += 84
    elif slide["kind"] == "table":
        painter.setPen(QPen(ink, 1.5))
        for i in range(len(slide["rows"]) + 1):
            painter.drawLine(60, y + i * 74, 1220, y + i * 74)
        for i, row in enumerate(slide["rows"]):
            for j, cell in enumerate(row):
                text(74 + (0 if j == 0 else 380 + (j - 1) * 200), y + i * 74 + 20, 370 if j == 0 else 190, 50, cell, 26)
        text(60, y + 400, 1160, 80, slide["lines"][0], 26)
    elif slide["kind"] == "bars":
        for i, value in enumerate(slide["bars"]):
            painter.fillRect(QRectF(90 + i * 160, 520 - 360 * value, 100, 360 * value), bar)
            text(70 + i * 160, 530, 150, 60, slide["names"][i], 17)
        text(60, 610, 1160, 60, slide["lines"][0], 26)
    else:
        rng = random.Random(slide["seed"])
        for _ in range(26):
            color = QColor.fromHsv(rng.randint(0, 359), rng.randint(60, 200), rng.randint(90, 230))
            painter.setPen(QPen(ink, 2))
            painter.setBrush(color)
            box = QRectF(rng.randint(60, 1050), rng.randint(120, 540), rng.randint(40, 200), rng.randint(40, 140))
            (painter.drawEllipse if rng.random() < .5 else painter.drawRect)(box)
            painter.setBrush(Qt.BrushStyle.NoBrush)


def draw_lectures(work: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QFontDatabase, QGuiApplication, QImage, QPageSize, QPainter, QPdfWriter

    QGuiApplication.instance() or QGuiApplication([])
    for font in ("malgun.ttf", "malgunbd.ttf", "consola.ttf", "georgia.ttf", "batang.ttc", "segoeui.ttf"):
        QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
    truth = {}
    (work / "files").mkdir(parents=True, exist_ok=True)
    for name, lecture in LECTURES.items():
        rng = random.Random(f"deck-{name}")
        every = slides(lecture, rng, 44)
        hidden = set(rng.sample(range(len(every)), 8))
        drawn = work / "slides" / name
        drawn.mkdir(parents=True, exist_ok=True)

        def save(slide, page, file, scale=1.0):
            image = QImage(int(W * scale), int(H * scale), QImage.Format.Format_RGB32)
            painter = QPainter(image)
            painter.scale(scale, scale)
            painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
            paint(painter, lecture, slide, page, name)
            painter.end()
            image.save(str(drawn / file))

        writer = QPdfWriter(str(work / "files" / f"{name}.pdf"))
        writer.setPageSize(QPageSize(QSizeF(338.67, 190.5), QPageSize.Unit.Millimeter))
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setResolution(144)
        painter, at, rows, order, page = QPainter(writer), 0.0, [], [], 0
        for i, slide in enumerate(every):
            if i in hidden:
                save(slide, i + 1, f"hidden{i:02d}.png", 1.5)
                continue
            if page:
                writer.newPage()
            page += 1
            painter.save()
            painter.scale(writer.width() / W, writer.width() / W)
            paint(painter, lecture, slide, page, name)
            painter.restore()
            save(slide, page, f"s{page:02d}.png")
            seconds = rng.choice([4, 7, 9, 12, 16, 22, 35])
            rows.append(dict(page=page, start=round(at, 2), end=round(at + seconds, 2)))
            at += seconds
            order += [f"file 's{page:02d}.png'", f"duration {seconds}"]
        painter.end()
        order.append(f"file 's{page:02d}.png'")
        (drawn / "list.txt").write_text("\n".join(order), encoding="utf-8")
        # 오른쪽 아래의 발표자 화면은 움직이는 색 무늬로 대신한다
        speaker = "gradients=s=230x150:r=25:c0=0x8a6a50:c1=0x304050:c2=0xd0b090:nb_colors=3:speed=0.02,noise=alls=12:allf=t"
        subprocess.run([media.find("ffmpeg"), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(drawn / "list.txt"),
                        "-f", "lavfi", "-i", speaker, "-filter_complex",
                        "[0:v]fps=25,format=yuv420p[a];[a][1:v]overlay=1036:540:shortest=1", "-t", f"{at:.2f}", "-c:v", "libopenh264",
                        "-b:v", "700k", "-g", "250", "-pix_fmt", "yuv420p", str(work / "files" / f"{name}.mp4")], check=True)
        truth[name] = dict(split=lecture["split"], slides=rows, hidden=sorted(f"hidden{i:02d}.png" for i in hidden))
        print(name, page, "쪽", at, "초")
    (work / "lectures.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")


# 캡처 만들기: 시드가 같으면 같은 그림이다


def _font(size: int):
    return ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", size)


def _resize(image: Image.Image, rng: random.Random, least: int = 700, most: int = 1500) -> Image.Image:
    width = rng.randint(least, most) * image.width // max(image.size)
    return image.resize((width, max(1, round(image.height * width / image.width))), Image.Resampling.BICUBIC)


def _crop(image: Image.Image, rng: random.Random) -> Image.Image:
    w, h = image.size
    a, b = rng.uniform(.5, .95), rng.uniform(.5, .95)
    cw, ch = int(w * a), int(h * b)
    x, y = rng.randint(0, w - cw), rng.randint(0, h - ch)
    return image.crop((x, y, x + cw, y + ch))


def _player(image: Image.Image, rng: random.Random, dark: bool) -> Image.Image:
    """재생기 창을 통째로 찍은 것: 재생 단추, 아래 막대, 자막, 창 제목."""
    image = _resize(image, rng, 800, 1400)
    w, h = image.size
    over = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(over)
    if rng.random() < .7:
        draw.ellipse((w / 2 - 44, h / 2 - 44, w / 2 + 44, h / 2 + 44), fill=(0, 0, 0, 140))
        draw.polygon([(w / 2 - 14, h / 2 - 22), (w / 2 - 14, h / 2 + 22), (w / 2 + 24, h / 2)], fill=(255, 255, 255, 240))
    draw.rectangle((0, h - 46, w, h), fill=(0, 0, 0, 170))
    draw.rectangle((14, h - 40, w - 14, h - 36), fill=(200, 200, 200, 220))
    draw.rectangle((14, h - 40, 14 + (w - 28) * rng.random(), h - 36), fill=(230, 40, 40, 255))
    draw.text((16, h - 30), "12:03 / 48:10", font=_font(15), fill="white")
    if rng.random() < .6:
        said, font = rng.choice(["그래서 이 부분을 다시 보면요", "so this is what we get in practice", "여기서 중요한 점은 두 가지입니다"]), _font(24)
        wide = draw.textlength(said, font=font)
        draw.rectangle(((w - wide) / 2 - 8, h - 96, (w + wide) / 2 + 8, h - 60), fill=(0, 0, 0, 190))
        draw.text(((w - wide) / 2, h - 95), said, font=font, fill="white")
    image = Image.alpha_composite(image.convert("RGBA"), over).convert("RGB")
    side, top = rng.choice([(1, 32), (1, 78), (60, 78)])
    out = Image.new("RGB", (w + 2 * side, h + top + rng.choice([1, 40])), (32, 33, 36) if dark else (238, 240, 243))
    draw = ImageDraw.Draw(out)
    draw.text((12, 6), "강의실 - 재생", font=_font(15), fill=(230, 230, 230) if dark else (40, 40, 40))
    draw.text((w + 2 * side - 70, 6), "—  ×", font=_font(15), fill=(150, 150, 150))
    out.paste(image, (side, top))
    return out


def _viewer(image: Image.Image, rng: random.Random, dark: bool) -> Image.Image:
    """문서 보기 창: 위 도구 줄, 왼쪽에 작은 쪽 그림 자리."""
    image = _resize(image, rng, 700, 1200)
    w, h = image.size
    left, top = rng.choice([0, 180]), 64
    out = Image.new("RGB", (w + left + 40, h + top + 40), (45, 45, 48) if dark else (225, 228, 232))
    draw = ImageDraw.Draw(out)
    draw.rectangle((0, 0, out.width, 44), fill=(30, 30, 32) if dark else (250, 250, 250))
    draw.text((14, 10), "문서 보기   - + 100%   쪽 찾기", font=_font(15), fill=(220, 220, 220) if dark else (50, 50, 50))
    for i in range(4 if left else 0):
        draw.rectangle((30, 80 + i * 110, 150, 165 + i * 110), fill=(250, 250, 250), outline=(120, 120, 120))
    out.paste(image, (left + 20, top))
    return out


def as_capture(image: Image.Image, kind: str, seed: str, pdf: bool) -> Image.Image:
    rng, image = random.Random(f"cap-{seed}"), image.convert("RGB")
    window = _viewer if pdf else _player
    if kind == "plain":
        out = _resize(image, rng)
    elif kind == "window":
        out = window(image, rng, False)
    elif kind == "dark window":
        out = ImageEnhance.Brightness(window(image, rng, True)).enhance(rng.uniform(.75, 1))
    elif kind == "crop":
        out = _resize(_crop(image, rng), rng, 500, 1100)
    elif kind == "crop small":
        out = _resize(_crop(image, rng), rng, 320, 520)
    else:
        out = ImageEnhance.Contrast(ImageEnhance.Brightness(_resize(image, rng)).enhance(rng.uniform(.5, .8))).enhance(rng.uniform(.8, 1.1))
    if rng.random() >= .8:
        return out
    data = io.BytesIO()
    out.save(data, "JPEG", quality=rng.randint(55, 88))
    return Image.open(io.BytesIO(data.getvalue())).convert("RGB")


def make_cases(work: Path) -> None:
    import pypdfium2 as pdfium

    files, lectures = work / "files", json.loads((work / "lectures.json").read_text(encoding="utf-8"))
    (files / "photos").mkdir(exist_ok=True)

    def link(source: Path, target: Path) -> None:
        if not target.exists():
            os.link(source, target)

    for talk in TALKS:
        for kind in ("mp4", "pdf"):
            link(work / "talks" / f"{talk}.{kind}", files / f"talk-{talk}.{kind}")
    link(work / "movies" / "bunny.m4v", files / "bunny.m4v")
    photos = sorted((work / "photos").glob("p*.jpg"), key=lambda p: int(p.stem[1:]))
    random.Random("photos").shuffle(photos)
    known, unknown = photos[:36], photos[36:56]
    for photo in known:
        link(photo, files / "photos" / photo.name)

    def frame(video: Path, at: float) -> Image.Image:
        data = subprocess.run([media.find("ffmpeg"), "-v", "error", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
                               "-f", "image2pipe", "-c:v", "png", "-"], capture_output=True, check=True).stdout
        return Image.open(io.BytesIO(data)).convert("RGB")

    def pages(path: Path) -> list[Image.Image]:
        return [page.render(scale=1500 / max(page.get_size())).to_pil().convert("RGB") for page in pdfium.PdfDocument(str(path))]

    cases, jobs = [], []

    def add(split: str, source: str, truth: dict, take, pdf: bool = False) -> None:
        number = f"{len(cases):03d}"
        cases.append(dict(id=number, split=split, source=source, kind=KINDS[len(cases) % len(KINDS)], truth=truth))
        jobs.append((number, cases[-1]["kind"], take, pdf))

    for name, lecture in lectures.items():
        rng, drawn = random.Random(f"cases-{name}"), pages(files / f"{name}.pdf")
        film = files / f"{name}.mp4"

        def both(slide: dict) -> dict:
            return {f"{name}.mp4": [slide["start"], slide["end"]], f"{name}.pdf": [slide["page"]]}

        for slide in rng.sample(lecture["slides"], 12):
            at = rng.uniform(slide["start"] + .3, slide["end"] - .3)
            add(lecture["split"], "lecture video", both(slide), lambda film=film, at=at: frame(film, at))
        for slide in rng.sample(lecture["slides"], 12):
            add(lecture["split"], "lecture pdf", both(slide), lambda drawn=drawn, slide=slide: drawn[slide["page"] - 1], True)
        for hidden in lecture["hidden"]:
            add(lecture["split"], "none: same layout", {}, lambda path=work / "slides" / name / hidden: Image.open(path), rng.random() < .5)
    for talk, (split, seconds) in TALKS.items():
        rng, drawn, film = random.Random(f"cases-{talk}"), pages(files / f"talk-{talk}.pdf"), files / f"talk-{talk}.mp4"
        for at in sorted(rng.uniform(40, seconds - 60) for _ in range(10)):
            add(split, "talk video", {film.name: round(at, 2)}, lambda film=film, at=at: frame(film, at))
        for page in rng.sample(range(len(drawn)), 8):
            add(split, "talk pdf", {f"talk-{talk}.pdf": [page + 1]}, lambda drawn=drawn, page=page: drawn[page], True)
    other, rng = pages(work / "talks" / f"{OTHER_TALK}.pdf"), random.Random("other")
    half = ("confirm", "tune")
    for i, page in enumerate(rng.sample(range(len(other)), min(12, len(other)))):
        add(half[i % 2], "none: other slides", {}, lambda page=page: other[page], True)
    for i, at in enumerate(sorted(rng.uniform(15, 540) for _ in range(20))):
        add(half[i % 2], "movie", {"bunny.m4v": [at - 5, at + 5]}, lambda at=at: frame(files / "bunny.m4v", at))
    for i, at in enumerate(sorted(rng.uniform(8, 45) for _ in range(12))):
        add(half[i % 2], "none: other movie", {}, lambda at=at: frame(work / "movies" / "sintel.mp4", at))
    for i, photo in enumerate(rng.sample(known, 20)):
        add(half[i % 2], "photo", {photo.name: True}, lambda photo=photo: Image.open(photo))
    for i, photo in enumerate(unknown):
        add(half[i % 2], "none: other photo", {}, lambda photo=photo: Image.open(photo))
    (work / "captures").mkdir(exist_ok=True)

    def make(job) -> None:
        number, kind, take, pdf = job
        as_capture(take(), kind, number, pdf).save(work / "captures" / f"{number}.png")

    with ThreadPoolExecutor(6) as pool:
        list(pool.map(make, jobs))
    (work / "cases.json").write_text(json.dumps(cases, ensure_ascii=False, indent=1), encoding="utf-8")
    print(collections.Counter((case["split"], case["source"]) for case in cases))


# 색인과 재기


def make_index(work: Path) -> None:
    from noseout.engine import Embedder
    from noseout.indexer import Indexer

    seen = {}
    with IndexStore(work / "index.sqlite") as store, Embedder() as embedder:
        folders = [work / "files", ROOT / "test_data", ROOT / "test_data_holdout"]      # 뒤의 둘은 섞여 있을 다른 파일
        print(Indexer(store, embedder).sync([str(folder) for folder in folders if folder.exists()]))
        for case in json.loads((work / "cases.json").read_text(encoding="utf-8")):
            path = str(work / "captures" / f"{case['id']}.png")
            seen[case["id"]] = embedder.embed_image(path, captures.BUDGET), ocr.text_or_nothing(path)
    (work / "seen.pickle").write_bytes(pickle.dumps(seen))


def chosen(work: Path, split: str) -> tuple[list[dict], dict]:
    cases = json.loads((work / "cases.json").read_text(encoding="utf-8"))
    return [case for case in cases if case["split"] == split], pickle.loads((work / "seen.pickle").read_bytes())


def measure(work: Path, split: str, out: Path, words: bool, engine: bool, kinds: set[str] | None, part: str) -> None:
    cases, seen = chosen(work, split)
    number, parts = map(int, part.split("/"))
    found = {}
    with IndexStore(work / "index.sqlite") as store:
        for case in cases[number::parts]:
            if kinds == {"video"} and not case["source"].startswith("lecture"):
                continue
            vector, text = seen[case["id"]]
            started = time.perf_counter()
            finder = captures.Finder(store, captures.open_picture(work / "captures" / f"{case['id']}.png"),
                                     lambda: text if words else "", lambda: vector if engine else None, kinds=kinds)
            for _ in finder.find():
                pass
            found[case["id"]] = dict(seconds=round(time.perf_counter() - started, 2), hits=[
                dict(name=Path(hit.path).name, kind=hit.kind, score=round(hit.score, 3), loc=hit.loc, sure=hit.sure,
                     moments=[[m.start, m.end] for m in hit.moments]) for hit in finder.ordered()])
    out.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")


def right(hit: dict, truth: dict) -> bool:
    """맞는 파일의 맞는 자리인가. 영상은 이동할 시각이 그 장면이 보이는 동안(앞뒤 0.5초)이면 맞다."""
    where = truth.get(hit["name"])
    if where is None:
        return False
    if hit["kind"] == "pdf":
        return hit["loc"] in where
    if isinstance(where, list):
        return where[0] - .5 <= hit["loc"] <= where[1] + .5
    if hit["kind"] == "video":           # 강연: 캡처한 시각이 결과의 구간 안(앞뒤 2초)이면 맞다
        return any(start - 2 <= where <= end + 2 for start, end in hit["moments"])
    return True


def tally(work: Path, answers: dict[str, list[dict]]) -> dict:
    cases = {case["id"]: case for case in json.loads((work / "cases.json").read_text(encoding="utf-8"))}
    table: dict = collections.defaultdict(collections.Counter)
    for number, hits in answers.items():
        case = cases[number]
        row, truth = table[case["source"]], case["truth"]
        row["캡처"] += 1
        if not truth:
            row["잘못 보임"] += bool(hits)
            row["확실하다고 잘못 보임"] += any(hit["sure"] for hit in hits)
            continue
        row["첫 결과가 맞는 파일"] += bool(hits) and hits[0]["name"] in truth
        row["첫 결과가 맞는 파일과 자리"] += bool(hits) and right(hits[0], truth)
        row["다섯 안에 맞는 파일과 자리"] += any(right(hit, truth) for hit in hits[:5])
        for name in truth:
            kind = "영상의 시각" if name.endswith((".mp4", ".m4v")) else "PDF의 쪽" if name.endswith(".pdf") else "사진"
            row[f"다섯 안에 맞는 {kind}"] += any(hit["name"] == name and right(hit, truth) for hit in hits[:5])
    return {source: dict(row) for source, row in table.items()}


def vectors(work: Path, split: str) -> dict:
    """그림 벡터만: 색인에서 가장 가까운 장면·쪽·그림 순서. 찾지 못했다고 말할 방법이 없어 색인에 없는 것도 늘 무언가를 보인다."""
    cases, seen = chosen(work, split)
    with IndexStore(work / "index.sqlite") as store:
        rows = store.db.execute("""SELECT f.path, f.kind, s.loc, s.loc_end, s.vec FROM segments s JOIN files f ON f.id = s.file
                                   WHERE s.vec IS NOT NULL AND s.kind IN ('frame', 'image', 'page', 'page_image')""").fetchall()
    matrix = np.stack([np.frombuffer(row[4], np.float16) for row in rows]).astype(np.float32)
    answers = {}
    for case in cases:
        hits: dict[str, dict] = {}
        for i in np.argsort(-(matrix @ np.asarray(seen[case["id"]][0], np.float32))):
            path, kind, start, end, _ = rows[i]
            name = Path(path).name
            if name not in hits and len(hits) < 5:
                at = start if kind != "video" else (start + end) / 2       # 합친 구간의 가운데로 간다
                hits[name] = dict(name=name, kind=kind, loc=at, sure=True, moments=[[at, at]])
        answers[case["id"]] = list(hits.values())
    return tally(work, answers)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["lectures", "cases", "index", "measure", "vectors", "score"])
    parser.add_argument("results", nargs="*", type=Path)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--split", choices=["tune", "confirm"], default="tune")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--no-words", action="store_true")
    parser.add_argument("--no-engine", action="store_true")
    parser.add_argument("--kinds")
    parser.add_argument("--part", default="0/1")
    options = parser.parse_args()
    if options.what == "lectures":
        draw_lectures(options.work)
    elif options.what == "cases":
        make_cases(options.work)
    elif options.what == "index":
        make_index(options.work)
    elif options.what == "measure":
        measure(options.work, options.split, options.out, not options.no_words, not options.no_engine,
                {options.kinds} if options.kinds else None, options.part)
    elif options.what == "vectors":
        print(json.dumps(vectors(options.work, options.split), ensure_ascii=False, indent=1))
    else:
        found = {number: answer["hits"] for path in options.results for number, answer in json.loads(path.read_text(encoding="utf-8")).items()}
        print(json.dumps(tally(options.work, found), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
