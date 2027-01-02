"""화면 캡처로 원본 찾기: 견주기(matching), 후보와 확인(captures), 서비스와 검색 창."""

import ctypes
import io
import logging
import os
import random
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageEnhance, ImageFont

from noseout import captures, engine, matching, media
from noseout.indexer import _write_versions
from noseout.store import IndexStore

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QGuiApplication, QImage  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from noseout import app, ocr, services  # noqa: E402
from noseout.searcher import Hit, Moment, look_at  # noqa: E402
from test_settings import qt, wait_for  # noqa: E402,F401

requires_ffmpeg = pytest.mark.skipif(not (media.find("ffmpeg") and media.find("ffprobe")), reason="ffmpeg not installed")
WORDS = ("표본 평균 분산 검정 가설 구간 추정 자유도 표준 오차 정규 분포 유의 수준 집단 비교 회귀 계수 잔차 상관 결정 "
         "sample mean variance test null interval degree error normal level group slope residual").split()


def slide(number: int, size=(1280, 720)) -> Image.Image:
    """틀은 같고 글은 다른 슬라이드."""
    rng = random.Random(number)
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    font, small = ImageFont.load_default(40), ImageFont.load_default(28)
    draw.rectangle((0, 0, size[0], 90), "#1F4E79")
    draw.text((48, 20), f"{rng.choice(WORDS[21:])} {rng.choice(WORDS[21:])} {number}", "white", font)
    for line in range(6):
        draw.text((90, 130 + 84 * line), " ".join(rng.choice(WORDS[21:]) for _ in range(7)) + f" {rng.randint(100, 999)}", "#222222", small)
    draw.rectangle((0, 684, size[0], 686), "#1F4E79")
    return image


def scene(number: int, size=(1200, 800)) -> Image.Image:
    """사진처럼 매끄러운 무늬에 물체 몇 개."""
    rng = np.random.default_rng(number)
    image = Image.fromarray(rng.integers(0, 255, (9, 13, 3), np.uint8)).resize(size, Image.Resampling.BICUBIC)
    draw = ImageDraw.Draw(image)
    for _ in range(40):
        x, y, r = rng.integers(0, size[0]), rng.integers(0, size[1]), rng.integers(8, 70)
        draw.ellipse((x - r, y - r, x + r, y + r), tuple(int(c) for c in rng.integers(0, 255, 3)))
    return image


def status(color: str, side: int = 70) -> Image.Image:
    """설비 상태 화면: 표시등 하나의 색만 뜻이 다르다."""
    image = slide(11)
    draw = ImageDraw.Draw(image)
    draw.ellipse((1080, 560, 1080 + side, 560 + side), color)
    draw.rectangle((900, 560, 1040, 630), "#1565C0")
    return image


def trend(color: str) -> Image.Image:
    """선 하나의 색만 다른 꺾은선 그래프."""
    image = slide(12)
    heights = np.random.default_rng(3).integers(200, 640, 11).tolist()
    ImageDraw.Draw(image).line([(700 + 50 * n, height) for n, height in enumerate(heights)], color, 3)
    return image


def recolored(image: Image.Image, turn: int) -> Image.Image:
    """밝기는 그대로 두고 색상만 돌린 것."""
    hsv = np.asarray(image.convert("HSV")).copy()
    hsv[..., 0] = (hsv[..., 0].astype(int) + turn) % 256
    other = np.asarray(Image.fromarray(hsv, "HSV").convert("RGB")).astype(np.float32)
    off = np.asarray(image.convert("L"), np.float32) - np.asarray(Image.fromarray(other.astype(np.uint8)).convert("L"), np.float32)
    return Image.fromarray(np.clip(other + off[..., None], 0, 255).astype(np.uint8))


def in_window(image: Image.Image, dark: bool = False) -> Image.Image:
    """재생 창을 통째로 찍은 것: 원본은 작게 들어 있고 둘레에 창과 막대가 있다."""
    out = Image.new("RGB", (1000, 680), "#202020" if dark else "#F0F0F0")
    out.paste(image.resize((880, 495)), (60, 70))
    ImageDraw.Draw(out).rectangle((60, 600, 700, 606), "#FF3030")
    return out


def compare(capture: Image.Image, original: Image.Image) -> matching.Match:
    return matching.Capture(capture).compare(matching.Picture.of(original))[0]


# 견주기


@pytest.mark.parametrize("change", [
    lambda image: image,
    lambda image: image.resize((700, 394)),
    lambda image: image.crop((80, 60, 1000, 640)),
    lambda image: ImageEnhance.Brightness(image).enhance(.6),
    in_window,
    lambda image: in_window(image, dark=True)], ids=["그대로", "작게", "일부만", "어둡게", "창째로", "어두운 창째로"])
def test_a_capture_matches_its_own_slide_and_not_another_with_the_same_layout(change):
    capture = matching.Capture(change(slide(7)))
    scores = {n: capture.compare(matching.Picture.of(slide(n)))[0].score for n in (6, 7, 8)}
    assert scores[7] >= captures.SURE
    assert max(scores[6], scores[8]) < captures.SHOWN


def test_a_photo_matches_only_itself():
    capture = scene(1).crop((200, 100, 1000, 700)).resize((560, 420))
    assert compare(capture, scene(1)).score >= captures.SURE
    assert compare(capture, scene(2)).score < captures.SHOWN


@pytest.mark.parametrize("image", [Image.new("RGB", (900, 500), "white"), Image.new("RGB", (3000, 33), "black"),
                                   Image.linear_gradient("L").convert("RGB")], ids=["빈 화면", "가는 띠", "번짐"])
def test_pictures_without_any_pattern_match_nothing(image):
    assert compare(image, slide(1)).score == 0
    assert compare(slide(1), image).score == 0


def test_only_real_changes_between_two_frames_count():
    base = matching.Picture.of(slide(3))
    noise = np.random.default_rng(0).integers(-3, 4, (720, 1280, 3))
    assert not matching.changed(base, matching.Picture.of(Image.fromarray(np.clip(np.asarray(slide(3)) + noise, 0, 255).astype(np.uint8))))
    one_line_more = slide(3)
    ImageDraw.Draw(one_line_more).text((90, 640), "one more line", "#222222", ImageFont.load_default(28))
    assert matching.changed(base, matching.Picture.of(one_line_more))
    lamps = [status(color) for color in ("#C62828", "#2A7E2E")]           # 회색으로 보면 같은 빨강과 초록
    assert matching.changed(*map(matching.Picture.of, lamps))


def test_matrix_threads_are_given_back():
    library = next((ctypes.CDLL(str(path)) for path in Path(np.__file__).parent.with_name("numpy.libs").glob("libscipy_openblas64_*.dll")), None)
    if library is None:
        pytest.skip("numpy without the bundled OpenBLAS")
    count = library.scipy_openblas_get_num_threads64_
    before = count()
    with pytest.raises(KeyError), matching.one_thread():
        assert count() == 1
        raise KeyError
    assert count() == before


# 색


def jpeg(image: Image.Image, quality: int) -> Image.Image:
    data = io.BytesIO()
    image.save(data, "JPEG", quality=quality)
    return Image.open(data).convert("RGB")


def tinted(image: Image.Image, *by: float) -> Image.Image:
    return Image.fromarray(np.clip(np.asarray(image, np.float32) * by, 0, 255).astype(np.uint8))


@pytest.mark.parametrize("change", [
    lambda image: image,
    lambda image: ImageEnhance.Brightness(image).enhance(.4),
    lambda image: ImageEnhance.Brightness(image).enhance(1.15),
    lambda image: Image.blend(image, Image.new("RGB", image.size, "white"), .25),
    lambda image: ImageEnhance.Contrast(image).enhance(.7),
    lambda image: tinted(image, 1, .93, .8),
    lambda image: tinted(image, .9, 1, 1.05),
    lambda image: jpeg(image, 40),
    lambda image: jpeg(ImageEnhance.Brightness(image.resize((700, image.height * 700 // image.width))).enhance(.7), 60),
    lambda image: in_window(image, dark=True)],
    ids=["그대로", "어둡게", "밝게", "옅게", "대비 낮게", "따뜻하게", "차갑게", "압축", "작고 어둡고 압축", "어두운 창째로"])
@pytest.mark.parametrize("original", [scene(4, (1280, 720)), status("#C62828")], ids=["사진", "상태 화면"])
def test_a_darker_warmer_or_compressed_capture_is_still_the_same_picture(original, change):
    assert compare(change(original), original).sure is True          # numpy의 bool이면 JSON에 쓰지 못한다


@pytest.mark.parametrize("original, other", [
    (scene(4), recolored(scene(4), 85)),
    (scene(4), recolored(scene(4), 43)),
    (scene(4), scene(4).convert("L").convert("RGB")),
    (scene(4), tinted(scene(4).convert("L").convert("RGB"), 1, .8, .95)),
    (status("#C62828"), status("#2A7E2E")),
    (status("#FBC02D"), status("#2A7E2E")),
    (status("#C62828", 20), status("#2A7E2E", 20)),
    (trend("#1565C0"), trend("#E67E22")),
    (status("#C62828"), status("#5E5E5E"))],
    ids=["색상만 돌린 사진", "색상을 조금 돌린 사진", "회색 사진", "한 색으로 물들인 사진", "빨간 등과 초록 등", "노란 등과 초록 등", "작은 등", "가는 선", "켜진 등과 꺼진 등"])
def test_the_same_shapes_in_other_colors_are_only_alike(original, other):
    for capture, source in ((other, original), (original, other), (ImageEnhance.Brightness(other).enhance(.6), original)):
        match = compare(capture, source)
        assert match.score >= captures.SURE and match.sure is False


def test_a_picture_in_other_colors_is_shown_as_alike_below_the_real_one(shelf):
    """QA에서 나온 것: 모양이 같고 색만 다른 그림을 붙이면 원본으로 확정해 보였다."""
    shelf.photo("chart.png", scene(4), 0)
    hit, = shelf.find(recolored(scene(4), 85)).ordered()
    assert not hit.sure and "비슷한 그림" in app.captured_place(hit)
    shelf.photo("recolored.png", recolored(scene(4), 85), 0)
    assert [(Path(hit.path).name, hit.sure) for hit in shelf.find(recolored(scene(4), 85)).ordered()] == [("recolored.png", True), ("chart.png", False)]
    assert [(Path(hit.path).name, hit.sure) for hit in shelf.find(scene(4)).ordered()] == [("chart.png", True), ("recolored.png", False)]


def test_the_page_and_the_time_with_the_right_color_are_chosen(shelf):
    red, green = status("#C62828"), status("#2A7E2E")
    pages = [slide(1), red, green, slide(2)]
    pages[0].save(shelf.folder / "status.pdf", "PDF", save_all=True, append_images=pages[1:])
    file = shelf.add("status.pdf", "pdf", {"pages": 4})
    for at in range(1, 5):
        shelf.store.add_segment(file, "page_image", "image", at, vector=unit(0))
    shelf.store.commit()
    shelf.film("status.mp4", [(0, slide(1)), (40, red), (100, green), (160, slide(2))], 240.0, 0)
    for picture, page, start, end in ((red, 2, 40, 100), (green, 3, 100, 160)):
        hits = {hit.kind: hit for hit in shelf.find(ImageEnhance.Brightness(picture).enhance(.8)).ordered()}
        assert hits["pdf"].loc == page and hits["pdf"].sure
        assert hits["video"].sure and [(m.start, m.end) for m in hits["video"].moments] == [(start, end)]
    hits = shelf.find(status("#FBC02D")).ordered()
    assert hits and not any(hit.sure for hit in hits)


def board(color: str, frame: str = "#4C4C4C", left: int = 620, top: int = 90, right: int = 1180, bottom: int = 660) -> Image.Image:
    """상태판: 글자와 테두리는 같고, 글자가 없는 넓은 칸의 색이 상태를 말한다."""
    image = Image.new("RGB", (1280, 720), "#F4F6F8")
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(28)
    lines = ("Line 4 status", "Pressure 2.41 bar, limit 3.00", "Flow 118 l/min, limit 140", "Operator: Park, Shift B", "Started 06:00, next check 14:30",
             "Temperature 71.5 C, limit 90", "Motor 1480 rpm, load 62 %", "Vibration 2.8 mm/s, limit 4.5", "Tank 3 level 77 %, tank 4 level 41 %")
    for n, line in enumerate(lines * 2):
        draw.text((40, 40 + 36 * n), line, "#202020", font)
    draw.rectangle((left - 40, top - 40, right + 40, bottom + 40), frame)
    draw.rectangle((left, top, right, bottom), color)
    return image


RED, GREEN = "#FE0000", "#008200"         # 회색으로 보면 같은 밝기(76)


@pytest.mark.parametrize("one, other", [
    (board(RED), board(GREEN)),
    (board(RED, left=980, top=480), board(GREEN, left=980, top=480)),
    (board(RED, left=1100, top=590, bottom=655, right=1165), board(GREEN, left=1100, top=590, bottom=655, right=1165)),
    (board(RED, "#FFFFFF"), board(GREEN, "#FFFFFF")),
    (board(RED, "#101010"), board(GREEN, "#101010")),
    (board("#7A1010", "#333333"), board("#0B4A0B", "#333333")),
    (board("#F8BBBB", "#C9C9C9"), board("#9FE0A4", "#C9C9C9")),
    (board("#1565C0", "#5A5A5A"), board("#9A4A10", "#5A5A5A")),
    (board("#C62828", "#4C4C4C"), board("#4C4C4C", "#4C4C4C"))],
    ids=["넓은 면", "작은 면", "더 작은 면", "흰 테두리", "검은 테두리", "어두운 색", "옅은 색", "파랑과 갈색", "켜짐과 꺼짐"])
def test_a_wide_plain_area_in_another_color_is_only_alike(one, other):
    """QA에서 나온 것: 무늬가 있는 칸만 봐서, 글자 없는 넓은 면이 빨강에서 초록으로 바뀌어도 원본이라고 했다."""
    for capture, source in ((one, other), (other, one)):
        for change in (lambda image: image, lambda image: ImageEnhance.Brightness(image).enhance(.6), lambda image: jpeg(image.resize((800, 450)), 50)):
            shot = matching.Capture(change(capture))
            own, apart = (shot.compare(matching.Picture.of(image))[0] for image in (capture, source))
            assert own.sure and apart.score >= captures.SURE and apart.sure is False
            assert matching.closest([apart, own]) is own


def lined(color: str, width: int = 12) -> Image.Image:
    """회색 바탕(76)의 꺾은선 그래프. 빨강과 초록 선은 바탕과 밝기가 같아 회색으로 보면 보이지 않는다."""
    image = board("#4C4C4C")
    heights = np.random.default_rng(5).integers(130, 620, 7).tolist()
    ImageDraw.Draw(image).line([(650 + 80 * n, height) for n, height in enumerate(heights)], color, width, "curve")
    return image


@pytest.mark.parametrize("width", [4, 6, 12, 22])
def test_a_line_as_bright_as_its_ground_in_another_color_is_only_alike(width):
    """QA에서 나온 것: 맞는 칸을 회색의 무늬로만 골라, 바탕과 밝기가 같은 선이 빨강에서 초록으로 바뀌어도 원본이라고 했다."""
    red, green = lined(RED, width), lined(GREEN, width)
    for capture, source in ((red, green), (green, red)):
        for change in (lambda image: image, lambda image: ImageEnhance.Brightness(image).enhance(.6), lambda image: jpeg(image.resize((800, 450)), 50)):
            shot = matching.Capture(change(capture))
            own, apart = (shot.compare(matching.Picture.of(image))[0] for image in (capture, source))
            assert own.sure and apart.score >= captures.SURE and apart.sure is False
            assert matching.closest([apart, own]) is own


def covered(image: Image.Image, *boxes, color=(20, 20, 20), strength=.8) -> Image.Image:
    layer = Image.new("L", image.size)
    for box in boxes:
        ImageDraw.Draw(layer).rectangle(box, int(255 * strength))
    return Image.composite(Image.new("RGB", image.size, color), image, layer)


@pytest.mark.parametrize("change", [
    lambda image: covered(image, (840, 300, 960, 420)),
    lambda image: covered(image, (500, 650, 1000, 690)),
    lambda image: covered(image, (0, 690, 1280, 720)),
    lambda image: covered(image, (900, 470, 1280, 720), color=(250, 250, 250), strength=1),
    lambda image: covered(image, (700, 150, 1000, 350), color=(0, 110, 210), strength=1),
    lambda image: image.crop((40, 40, 1000, 600)),
    lambda image: ImageEnhance.Brightness(image).enhance(1.1),
    lambda image: image.point([round(255 * (v / 255) ** 1.3) for v in range(256)] * 3),
    lambda image: image.point([round(255 * (v / 255) ** .8) for v in range(256)] * 3),
    lambda image: tinted(image, 1, .93, .8),
    lambda image: tinted(image, .88, .97, 1),
    lambda image: Image.blend(image, Image.new("RGB", image.size, "white"), .25),
    lambda image: jpeg(ImageEnhance.Brightness(image.resize((700, 394))).enhance(.7), 50)],
    ids=["재생 단추", "자막", "재생 막대", "덮은 흰 창", "덮은 파란 창", "일부만", "밝게", "진한 감마", "옅은 감마", "따뜻하게", "차갑게", "옅게", "작고 어둡고 압축"])
@pytest.mark.parametrize("original", [board(RED), board(GREEN), board("#F8BBBB", "#C9C9C9"), lined(RED)], ids=["빨강", "초록", "옅은 색", "빨간 선"])
def test_a_covered_or_brighter_wide_area_is_still_the_same_picture(original, change):
    match = compare(change(original), original)
    assert match.sure is True


@pytest.mark.parametrize("painted", [board, lined], ids=["넓은 면", "선"])
def test_the_picture_in_the_right_color_comes_first_and_its_time_starts_where_the_color_changes(shelf, painted):
    red, green, blue = painted(RED), painted(GREEN), painted("#1565C0")
    pages = [slide(1), red, green]
    pages[0].save(shelf.folder / "board.pdf", "PDF", save_all=True, append_images=pages[1:])
    file = shelf.add("board.pdf", "pdf", {"pages": 3})
    for at in range(1, 4):
        shelf.store.add_segment(file, "page_image", "image", at, vector=unit(0))
    shelf.store.commit()
    shelf.photo("red.png", red, 0)
    shelf.photo("green.png", green, 0)
    shelf.film("board.mp4", [(0, slide(1)), (40, red), (100, green), (160, slide(2))], 240.0, 0)
    for picture, name, page, start, end in ((red, "red.png", 2, 40, 100), (green, "green.png", 3, 100, 160)):
        for capture in (picture, ImageEnhance.Brightness(picture).enhance(.7), covered(picture, (840, 300, 960, 420), (500, 650, 1000, 690))):
            photos = shelf.find(capture, kinds={"image"}).ordered()
            assert names(photos)[0] == name and [hit.sure for hit in photos] == [True, False]
            hits = {Path(hit.path).name: hit for hit in shelf.find(capture, kinds={"pdf", "video"}).ordered()}
            assert hits["board.pdf"].sure and hits["board.pdf"].loc == page
            film = hits["board.mp4"]
            assert film.sure and film.loc == start and [(m.start, m.end) for m in film.moments] == [(start, end)]
    shelf.film("short.mp4", [(0, red), (43, green), (48, red)], 120.0, 0)           # 초록은 키프레임(10초마다) 사이에만 나온다
    hit = next(hit for hit in shelf.find(green, kinds={"video"}).ordered() if hit.path.endswith("short.mp4"))
    assert hit.sure and [(m.start, m.end) for m in hit.moments] == [(43, 48)]
    hits = shelf.find(blue).ordered()
    assert hits and not any(hit.sure for hit in hits)
    assert all("비슷한" in app.captured_place(hit) for hit in hits)


@pytest.mark.parametrize("order", ["빨강 문서 초록", "문서 빨강 초록", "빨강 초록 문서"])
@pytest.mark.parametrize("sure", [True, False])
def test_the_nearer_color_comes_first_whatever_lies_between(shelf, order, sure):
    """QA에서 나온 것: 모양이 거의 같은 사진 둘 사이에 PDF가 끼면 색이 먼 사진이 먼저 나왔다."""
    finder = captures.Finder(shelf.store, slide(1), lambda: "", lambda: None)
    near = {"빨강": .9547, "문서": .9756, "초록": .9763}            # 회색 바탕의 12px 선 그래프를 초록 캡처로 찾을 때 잰 값
    for place, name in enumerate(order.split()):
        kind, segment, page = ("pdf", "page", 2.0) if name == "문서" else ("image", "image", None)
        finder.hits.append(Hit(name, kind, .9823 - place / 20000, None, None, None, segment, 0, page, None, {}, sure=sure))
        finder.near[name] = near[name]
    assert [hit.path for hit in finder.ordered()] == ["초록", "문서", "빨강"]


def test_a_heavily_covered_capture_still_picks_the_page_in_its_color():
    """많이 가려져 '비슷한'으로만 나와도, 모양이 같은 것 가운데 색이 맞는 쪽이 먼저다."""
    boards = [matching.Picture.of(board(color)) for color in (RED, GREEN)]
    for own, color in enumerate((RED, GREEN)):
        capture = matching.Capture(covered(board(color), (0, 560, 600, 720), color=(120, 120, 120), strength=.9))
        matches = [capture.compare(picture)[0] for picture in boards]
        assert captures.SHOWN <= matches[own].score < captures.SURE
        assert matching.closest(matches) is matches[own] and matching.closest(matches[::-1]) is matches[own]


# 후보와 확인. 벡터는 진짜 모델 대신 그림마다 정해 둔 것을 쓴다


def unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=engine.DIM).astype(np.float32)
    return v / np.linalg.norm(v)


class Shelf:
    """원본 파일들과 그 색인."""

    def __init__(self, folder: Path):
        self.folder = folder / "files"
        self.folder.mkdir()
        self.db = folder / "index.sqlite"
        self.store = IndexStore(self.db)
        _write_versions(self.store)
        self.films: dict[str, list[tuple[float, Image.Image]]] = {}

    def add(self, name: str, kind: str, info: dict | None = None) -> int:
        path = self.folder / name
        status = path.stat()
        file = self.store.upsert_file(str(path), kind, status.st_size, status.st_mtime, 1, 1)
        self.store.finish(file, "done", info=info)
        return file

    def pdf(self, name: str, numbers: list[int], texts: dict[int, str] | None = None) -> None:
        pages = [slide(n) for n in numbers]
        pages[0].save(self.folder / name, "PDF", save_all=True, append_images=pages[1:])
        file = self.add(name, "pdf", {"pages": len(pages)})
        for at, n in enumerate(numbers, 1):
            text = (texts or {}).get(n)
            self.store.add_segment(file, "page_image", "image", at, vector=unit(n // 10), text=text, excerpt=text)
        self.store.commit()

    def photo(self, name: str, image: Image.Image, seed: int, kind: str = "image") -> None:
        image.save(self.folder / name)
        self.store.add_segment(self.add(name, kind), "image", "image", vector=unit(seed))
        self.store.commit()

    def film(self, name: str, shots: list[tuple[float, Image.Image]], duration: float, seed: int) -> None:
        """`shots`: (시작 시각, 그림). 색인은 비슷한 장면을 합치므로 구간 하나뿐이다."""
        (self.folder / name).write_bytes(b"film")
        self.films[str(self.folder / name)] = [(at, matching.Picture.of(image)) for at, image in shots]
        self.store.add_segment(self.add(name, "video", {"duration": duration}), "frame", "image", 0.0, vector=unit(seed), loc_end=duration)
        self.store.commit()

    def scan(self, path, start, length, step, side, keys_only, should_stop=lambda: False):
        """media.scan 대신: 키프레임은 10초마다 있다."""
        shots = self.films[path]
        at = start
        while at < start + length:
            if should_stop():
                raise captures.Stopped
            seen = at // 10 * 10 if keys_only else at
            picture = next(picture for begin, picture in reversed(shots) if begin <= seen)
            yield at, picture.gray.astype(np.uint8), picture.colors
            at += step

    def find(self, capture: Image.Image, seed: int | None = 0, text: str = "", **options) -> captures.Finder:
        finder = captures.Finder(self.store, capture, lambda: text, lambda: None if seed is None else unit(seed), **options)
        self.steps = list(finder.find())
        return finder


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    made = Shelf(tmp_path)
    monkeypatch.setattr(media, "scan", made.scan)
    monkeypatch.setattr(media, "find", lambda tool: tool)
    yield made
    made.store.close()


def names(hits) -> list[str]:
    return [Path(hit.path).name for hit in hits]


def test_the_right_page_the_right_time_and_the_photo_come_first(shelf):
    shelf.pdf("week3.pdf", [1, 2, 3, 4, 5])
    shelf.pdf("week4.pdf", [6, 7, 8, 9])
    shelf.photo("sea.png", scene(1), 5)
    shelf.photo("hill.png", scene(2), 5)
    shelf.film("week3.mp4", [(n * 20.0, slide(n + 1)) for n in range(5)], 100.0, 0)
    before = list(shelf.store.db.execute("SELECT * FROM segments")), list(shelf.store.db.execute("SELECT * FROM files"))

    pdf, film = sorted(shelf.find(in_window(slide(4))).ordered(), key=lambda hit: hit.kind)
    assert (Path(pdf.path).name, pdf.segment, pdf.loc, pdf.sure) == ("week3.pdf", "page", 4.0, True)
    assert (Path(film.path).name, film.segment, film.sure) == ("week3.mp4", "capture", True)
    assert [(m.start, m.end) for m in film.moments] == [(60.0, 80.0)] and 60 <= film.loc < 80
    assert 60 <= look_at(film, 100.0) < 80

    photo, = shelf.find(scene(1).crop((100, 100, 900, 700)), 5).ordered()
    assert (Path(photo.path).name, photo.segment, photo.loc) == ("sea.png", "image", None)
    assert before == (list(shelf.store.db.execute("SELECT * FROM segments")), list(shelf.store.db.execute("SELECT * FROM files")))


def test_nothing_is_shown_when_the_original_is_not_indexed(shelf):
    shelf.pdf("week3.pdf", [1, 2, 3])
    shelf.photo("sea.png", scene(1), 0)
    shelf.film("week3.mp4", [(0.0, slide(1)), (20.0, slide(2))], 40.0, 0)
    assert shelf.find(slide(50)).ordered() == []
    assert shelf.find(scene(9)).ordered() == []


def test_a_slide_shown_only_between_key_frames_is_found(shelf):
    shelf.film("talk.mp4", [(0.0, slide(1)), (23.0, slide(2)), (28.0, slide(3))], 60.0, 0)
    film, = shelf.find(slide(2)).ordered()
    assert 23 <= film.loc < 28 and film.moments[0].start == pytest.approx(23, abs=1.01)


def test_every_time_the_scene_appears_is_marked(shelf):
    shelf.film("talk.mp4", [(0.0, slide(1)), (20.0, slide(2)), (40.0, slide(1)), (60.0, slide(3))], 80.0, 0)
    film, = shelf.find(slide(1)).ordered()
    assert [(m.start, m.end, m.kind) for m in film.moments] == [(0.0, 20.0, "capture"), (40.0, 60.0, "capture")]


@pytest.mark.parametrize("original", ["사진", "PDF"])
def test_the_original_and_the_video_that_shows_it_both_come(shelf, original):
    """색인은 영상의 비슷한 장면을 하나로 합쳐 두어 가까운 장면의 둘레에는 그 그림이 없다. 원본을 먼저 찾았어도 영상을 훑는다."""
    shown = scene(7, (1280, 720))
    shelf.film("발표.mp4", [(0.0, slide(50)), (10.0, shown), (20.0, slide(51)), (30.0, shown)], 40.0, seed=3)
    without = shelf.find(shown, seed=3).ordered()
    assert [hit.kind for hit in without] == ["video"] and len(without[0].moments) == 2
    if original == "사진":
        shelf.photo("기차.png", shown, seed=3)
    else:
        shown.save(shelf.folder / "기차.pdf", "PDF")
        shelf.store.add_segment(shelf.add("기차.pdf", "pdf", {"pages": 1}), "page_image", "image", 1, vector=unit(3))
        shelf.store.commit()
    found = shelf.find(shown, seed=3).ordered()
    assert sorted(hit.kind for hit in found) == sorted(["video", "image" if original == "사진" else "pdf"])
    assert next(hit for hit in found if hit.kind == "video").moments == without[0].moments


def test_only_near_videos_are_read_to_the_end_once_the_original_is_found(shelf, monkeypatch):
    """원본 사진을 찾은 뒤 상관없는 영상까지 모두 훑으면 오래 걸린다."""
    shown, read = scene(7, (1280, 720)), []
    shelf.photo("기차.png", shown, seed=3)
    shelf.film("가까운 것.mp4", [(0.0, slide(50)), (10.0, shown)], 40.0, seed=3)
    shelf.film("먼 것.mp4", [(0.0, slide(51))], 40.0, seed=4)
    monkeypatch.setattr(media, "scan", lambda path, start, length, step, side, keys_only, should_stop=None:
                        (keys_only and read.append(Path(path).name), shelf.scan(path, start, length, step, side, keys_only))[1])
    assert sorted(names(shelf.find(shown, seed=3).ordered())) == ["가까운 것.mp4", "기차.png"]
    assert set(read) == {"가까운 것.mp4"}


def test_the_last_few_seconds_are_read_even_if_the_original_is_found(shelf, monkeypatch):
    """마지막 3초에만 나온 쪽은 전에 만든 색인에도, 키프레임에도 없을 수 있다. 원본 사진을 찾은 뒤에는 끝만 풀어 본다."""
    shown, read = scene(7, (1280, 720)), []
    shelf.film("발표.mp4", [(0.0, slide(50)), (35.0, shown)], 38.0, seed=3)
    shelf.photo("기차.png", shown, seed=3)
    monkeypatch.setattr(media, "scan", lambda path, start, length, step, side, keys_only, should_stop=None:
                        (not keys_only and read.append((start, length)), shelf.scan(path, start, length, step, side, keys_only))[1])
    found = shelf.find(shown, seed=3).ordered()
    assert sorted(names(found)) == ["기차.png", "발표.mp4"]
    assert next(hit for hit in found if hit.kind == "video").loc == pytest.approx(35, abs=1)
    assert sum(length for start, length in read if start >= 30) <= 6 and all(length <= 6 for _, length in read)      # 오래 걸리지 않게


def test_a_better_fit_found_in_another_scene_is_tried_on_the_best_one(shelf, monkeypatch):
    """가까운 장면의 둘레에서 잡은 자리 셋이 모두 조금씩 어긋나 있으면, 다른 장면에서 찾은 자리가 그 장면에 더 잘 맞을 수 있다."""
    path = str(shelf.folder / "강의.mp4")
    times = [float(at) for at in range(0, 100, 10)]
    monkeypatch.setattr(captures.Finder, "_frames", lambda self, file, start, length, step, keys:
                        iter([(at, SimpleNamespace(at=at, gray=np.full((4, 4), at, np.uint8), colors=np.zeros((4, 4, 3), np.uint8))) for at in times]))
    monkeypatch.setattr(matching, "Picture", lambda gray, colors: SimpleNamespace(at=float(gray[0, 0]), gray=gray, colors=colors))
    monkeypatch.setattr(matching, "changed", lambda new, old: True)

    def match(score: float) -> matching.Match:
        return matching.Match(score, 10 ** 6)

    near, other = SimpleNamespace(shape=(9, 9)), SimpleNamespace(shape=(9, 9))
    fits = lambda place, at: {10.0: .79 if place is near else .82, 70.0: .6}.get(at, .1)      # noqa: E731
    monkeypatch.setattr(matching, "compare", lambda places, picture: max(((match(fits(p, picture.at)), p) for p in places), key=lambda m: m[0].score))
    finder = captures.Finder(shelf.store, slide(1), lambda: "", lambda: None)
    finder.capture = SimpleNamespace(compare=lambda picture: (match(fits(other, picture.at)), other) if picture.at == 70 else (match(.1), None))
    finder.pool = SimpleNamespace(map=map)
    file = captures._File(1, path, "video", {"duration": 50.0})
    video = captures._Video(file, 50.0, best=.79, places=[(.79, near), (.79, near), (.79, near)], seen=[(10.0, match(.79))])
    assert finder._scan(file, video)
    assert video.best >= captures.SURE and max(video.seen, key=lambda look: look[1].score)[0] == 10.0


def test_words_in_the_capture_find_pages_without_the_image_engine(shelf):
    shelf.pdf("week3.pdf", [1, 2, 3], {2: "residual variance of the sample mean"})
    assert shelf.find(slide(2), None).ordered() == []
    page, = shelf.find(slide(2), None, "residual vari-nce sample").ordered()
    assert page.loc == 2.0


def test_only_the_chosen_kinds_and_folders_are_read(shelf, monkeypatch):
    shelf.pdf("week3.pdf", [1, 2])
    shelf.film("week3.mp4", [(0.0, slide(1)), (20.0, slide(2))], 40.0, 0)
    assert names(shelf.find(slide(2), kinds={"video"}).ordered()) == ["week3.mp4"]
    assert names(shelf.find(slide(2), kinds={"pdf"}).ordered()) == ["week3.pdf"]
    assert shelf.find(slide(2), allowed=lambda path: False).ordered() == []


def test_without_ffmpeg_the_rest_is_still_found_and_said(shelf, monkeypatch):
    shelf.pdf("week3.pdf", [1, 2])
    shelf.film("week3.mp4", [(0.0, slide(1)), (20.0, slide(2))], 40.0, 0)
    monkeypatch.setattr(media, "find", lambda tool: None)
    finder = shelf.find(slide(2))
    assert names(finder.ordered()) == ["week3.pdf"] and finder.skipped_videos


def test_one_unreadable_original_does_not_stop_the_others(shelf):
    for name in ("broken.pdf", "week3.pdf", "gone.pdf"):
        shelf.pdf(name, [1, 2])
    (shelf.folder / "broken.pdf").write_bytes(b"%PDF-1.7 broken")
    (shelf.folder / "gone.pdf").unlink()
    assert names(shelf.find(slide(2)).ordered()) == ["week3.pdf"]


def test_the_search_can_be_stopped_at_any_step(shelf):
    shelf.pdf("week3.pdf", [1, 2, 3])
    shelf.film("week3.mp4", [(0.0, slide(1)), (20.0, slide(2))], 40.0, 0)
    for calls in (0, 1, 3, 6, 9):
        left = iter(range(calls))
        with pytest.raises(captures.Stopped):
            shelf.find(slide(2), should_stop=lambda: next(left, None) is None)


@requires_ffmpeg
def test_a_real_video_is_read_without_writing_anything(tmp_path):
    folder = tmp_path / "shots"
    folder.mkdir()
    for n in range(6):
        slide(n + 1).resize((640, 360)).save(folder / f"{n}.png")
    film = tmp_path / "강의.mp4"
    subprocess.run([media.find("ffmpeg"), "-v", "error", "-framerate", "1/4", "-i", str(folder / "%d.png"), "-c:v", "mpeg4", "-q:v", "3",
                    "-r", "10", "-g", "100", str(film)], check=True)
    before = sorted(tmp_path.rglob("*"))
    every = list(media.scan(str(film), 0.0, 24.0, 1.0, 800, False))
    assert [round(at, 1) for at, *_ in every] == [0, *(n + .5 for n in range(24))] and every[0][1].shape == (450, 800) and every[0][2].shape == (113, 200, 3)
    part = list(media.scan(str(film), 9.0, 2.0, 1.0, 800, False))
    assert part[0][0] == 9.0 and not matching.changed(matching.Picture(*part[0][1:]), matching.Picture(*every[9][1:]))
    keys = list(media.scan(str(film), 0.0, 24.0, 2.0, 800, True))
    assert keys and not matching.changed(matching.Picture(*keys[0][1:]), matching.Picture(*every[0][1:]))
    assert sorted(tmp_path.rglob("*")) == before

    store = IndexStore(tmp_path / "index.sqlite")
    status = film.stat()
    file = store.upsert_file(str(film), "video", status.st_size, status.st_mtime, 1, 1)
    store.add_segment(file, "frame", "image", 0.0, vector=unit(0), loc_end=24.0)
    store.finish(file, "done", info={"duration": 24.0})
    store.commit()
    finder = captures.Finder(store, in_window(slide(4)), lambda: "", lambda: unit(0))
    for _ in finder.find():
        pass
    store.close()
    hit, = finder.ordered()
    assert 12 <= hit.loc < 16 and hit.sure


# 붙여 넣은 그림 읽기


def test_transparent_large_and_rotated_pictures_are_read(tmp_path):
    clear = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    ImageDraw.Draw(clear).rectangle((100, 50, 200, 150), (10, 20, 30, 255))
    clear.save(tmp_path / "clear.png")
    opened = captures.open_picture(str(tmp_path / "clear.png"))
    assert opened.mode == "RGB" and opened.getpixel((5, 5)) == (255, 255, 255) and opened.getpixel((150, 100)) == (10, 20, 30)
    Image.new("P", (9000, 5000), 0).save(tmp_path / "large.png")
    assert max(captures.open_picture(str(tmp_path / "large.png")).size) == 3000


def test_pictures_that_cannot_be_read_say_why(tmp_path, monkeypatch):
    slide(1).save(tmp_path / "cut.png")
    (tmp_path / "cut.png").write_bytes((tmp_path / "cut.png").read_bytes()[:4000])
    (tmp_path / "text.png").write_text("not a picture", encoding="utf-8")
    Image.new("RGB", (400, 9)).save(tmp_path / "thin.png")
    for name, said in (("cut.png", "읽지 못했습니다"), ("text.png", "읽지 못했습니다"), ("thin.png", "너무 작아"), ("no.png", "열지 못했습니다")):
        with pytest.raises(captures.Unreadable, match=said) as problem:
            captures.open_picture(str(tmp_path / name))
        assert str(tmp_path) not in str(problem.value)
    slide(1).save(tmp_path / "huge.png")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with pytest.raises(captures.Unreadable, match="너무 커서"):
        captures.open_picture(str(tmp_path / "huge.png"))


# 클립보드


def as_qimage(image: Image.Image) -> QImage:
    image = image.convert("RGBA")
    data = image.tobytes()               # QImage는 이 메모리를 빌려 쓴다: 복사할 때까지 붙들어 둔다
    return QImage(data, image.width, image.height, QImage.Format.Format_RGBA8888).copy()


def test_text_wins_over_a_picture_except_for_a_dragged_picture_address(qt, tmp_path):  # noqa: F811
    drawn = as_qimage(slide(1))

    def mime(text=None, image=False, urls=(), html=None) -> QMimeData:
        out = QMimeData()
        if text is not None:
            out.setText(text)
        if html:
            out.setHtml(html)
        if image:
            out.setImageData(drawn)
        if urls:
            out.setUrls([QUrl(url) if "://" in url else QUrl.fromLocalFile(url) for url in urls])
        return out

    assert app.picture_in(mime("그냥 글자")) is None
    assert isinstance(app.picture_in(mime(image=True)), QImage)
    assert app.picture_in(mime("A1\tB1", image=True)) is None                       # 엑셀: 글자
    assert isinstance(app.picture_in(mime(image=True, html="<img src='https://a.b/c.png'>")), QImage)      # 브라우저의 '이미지 복사'
    address = "https://a.b/c.png"
    assert isinstance(app.picture_in(mime(address, image=True, urls=[address])), QImage)                    # 브라우저에서 끌어 온 그림
    assert app.picture_in(mime(address, urls=[address])) is None                    # 주소뿐: 내려받지 않는다
    picture, note = str(tmp_path / "캡처.PNG"), str(tmp_path / "글.txt")
    assert Path(app.picture_in(mime(urls=[note, picture]))) == Path(picture)
    assert app.picture_in(mime(urls=[note])) is None
    far = mime(urls=["file://server/share/a.png"])
    assert app.picture_in(far) is None                                              # 웹 화면이 준 주소로 다른 컴퓨터에 접속하지 않는다
    far.setData('application/x-qt-windows-mime;value="Shell IDList Array"', b"1")
    assert app.picture_in(far) == "//server/share/a.png"                            # 탐색기에서 복사한 네트워크 폴더의 파일


# 서비스


class Eyes:
    """그림 분석 엔진 대신."""

    def __init__(self, seed: int = 0, gate: threading.Event | None = None):
        self.seed, self.gate, self.closed, self.asked = seed, gate, 0, 0

    def embed_image(self, source, budget):
        self.asked += 1
        assert not isinstance(source, (str, os.PathLike)) and budget == captures.BUDGET      # 디스크를 거치지 않는다
        assert Image.open(source).mode == "RGB"
        if self.gate is not None:
            self.gate.wait(10)
        return unit(self.seed)

    def close(self):
        self.closed += 1
        if self.gate is not None:
            self.gate.set()


class Heard:
    def __init__(self, service):
        self.pictures, self.found, self.failed = [], [], []
        service.picture.connect(lambda *a: self.pictures.append(a))
        service.found.connect(lambda *a: self.found.append(a))
        service.failed.connect(lambda *a: self.failed.append(a))


@pytest.fixture
def serve(shelf, monkeypatch, qt):  # noqa: F811
    monkeypatch.setattr(ocr, "text_of_image", lambda source: "비밀 residual 글자")
    made = []

    def start(factory=None, **options):
        service = services.CaptureService(shelf.db, embedder_factory=factory or (lambda stop: Eyes()), **options)
        made.append(service)
        return service, Heard(service)

    yield start
    for service in made:
        service.shutdown()


def test_the_service_finds_shows_and_keeps_the_engine_for_the_next_capture(shelf, serve):
    shelf.pdf("week3.pdf", [1, 2, 3])
    engines = []

    def launch(stop):
        engines.append(Eyes())
        return engines[-1]

    service, heard = serve(launch)
    service.find(1, as_qimage(slide(2)), None)
    service.find(2, as_qimage(slide(3)), None)
    assert [number for number, _ in heard.pictures] == [1, 2] and max(heard.pictures[0][1].width(), heard.pictures[0][1].height()) == 192
    done = [(number, names(hits), hits[0].loc, note) for number, hits, note, end in heard.found if end]
    assert done == [(1, ["week3.pdf"], 2.0, ""), (2, ["week3.pdf"], 3.0, "")]
    assert any(note.startswith("캡처의 글자") for _, _, note, end in heard.found if not end)
    assert len(engines) == 1 and engines[0].asked == 2 and service._idle.isActive()
    service._close_engine()
    service._worker.submit(lambda: None).result()
    assert engines[0].closed == 1 and service._engine is None


def test_captures_leave_nothing_in_the_log_or_on_the_disk(shelf, serve, caplog, tmp_path):
    shelf.pdf("week3.pdf", [1, 2, 3])
    (shelf.folder / "week3.pdf").write_bytes(b"%PDF-1.7 broken")
    slide(2).save(tmp_path / "내 화면.png")

    def broken(stop):
        raise RuntimeError("no engine")

    with caplog.at_level(logging.DEBUG):
        service, heard = serve(broken)
        before = sorted(tmp_path.rglob("*"))
        service.find(1, str(tmp_path / "내 화면.png"), None)
        (tmp_path / "내 화면.png").write_bytes(b"x")
        service.find(2, str(tmp_path / "내 화면.png"), None)
    assert [p for p in sorted(tmp_path.rglob("*")) if p not in before and not p.name.startswith("index.sqlite-")] == []
    assert caplog.text and not any(word in caplog.text for word in ("비밀", "residual", "내 화면"))
    assert "읽지 못했습니다" in heard.failed[0][1]


def test_missing_parts_are_said_and_words_still_find_pages(shelf, serve):
    shelf.pdf("week3.pdf", [1, 2, 3], {2: "residual variance"})

    def missing(stop):
        raise FileNotFoundError(2, "engine file not found", "mmproj.gguf")

    service, heard = serve(missing)
    service.find(1, as_qimage(slide(2)), None)
    number, hits, note, end = heard.found[-1]
    assert end and names(hits) == ["week3.pdf"] and hits[0].loc == 2.0 and "그림을 읽는 데 쓰는 파일이 없어" in note and not heard.failed


def test_a_newer_request_ends_the_running_one(shelf, serve):
    shelf.pdf("week3.pdf", [1, 2, 3])
    gate = threading.Event()
    service, heard = serve(lambda stop: Eyes(gate=gate))
    threading.Timer(0.3, lambda: setattr(service, "latest", 2)).start()
    service.find(1, as_qimage(slide(2)), None)            # 엔진이 대답하지 않는 동안 다른 것을 찾기 시작했다
    assert not any(end for *_, end in heard.found) and not heard.failed
    gate.set()
    service.find(1, as_qimage(slide(2)), None)            # 큐에 남아 있던 옛 요청
    assert not any(end for *_, end in heard.found)
    service.find(2, as_qimage(slide(2)), None)
    assert heard.found[-1][0] == 2 and heard.found[-1][3]


def test_an_index_from_another_engine_is_left_alone(shelf, serve):
    shelf.pdf("week3.pdf", [1])
    shelf.store.db.execute("UPDATE meta SET value = 'other'")
    shelf.store.commit()
    service, heard = serve()
    service.find(1, as_qimage(slide(1)), None)
    assert "함께 쓸 수 없습니다" in heard.failed[0][1]


# 검색 창


@pytest.fixture
def window(qt):  # noqa: F811
    window = app.SearchWindow()
    window.asked = []
    window.capture_query.connect(lambda *a: window.asked.append(a))
    window.texts = []
    window.query.connect(lambda *a: window.texts.append(a))
    window.engine_is_ready("준비됨")
    window.setGeometry(20, 60, 560, 460)
    window.show()
    yield window
    window.close()
    window.shutdown()
    QGuiApplication.clipboard().clear()


def copy(image=None, text=None) -> None:
    mime = QMimeData()
    if image is not None:
        mime.setImageData(as_qimage(image))
    if text is not None:
        mime.setText(text)
    QGuiApplication.clipboard().setMimeData(mime)


# 목록에는 미리보기와 Enter가 여는 시각이 보인다: 바뀌는 순간(32:10)보다 1초 안쪽
def film(loc=1930.0, sure=True, count=1) -> Hit:
    return Hit(r"d\3주차.mp4", "video", .9, None, None, None, "capture", 0, loc, None, {"duration": 3000.0},
               moments=[Moment(loc + 100 * n, loc + 100 * n + 20, "capture") for n in range(count)], sure=sure)


def page(sure=True) -> Hit:
    return Hit(r"d\3주차.pdf", "pdf", .9, None, None, None, "page", 0, 18.0, None, {}, sure=sure)


def small() -> QImage:
    return as_qimage(slide(1).resize((96, 54)))


def test_pasting_a_picture_shows_it_and_typing_or_the_button_removes_it(window):
    copy(slide(1))
    window.box.setText("전에 찾던 것")
    QTest.keyClick(window.box, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert window.box.text() == "" and len(window.asked) == 1 and window.asked[0][0] == window.request
    below = window.status.mapTo(window, QPoint(0, 0)).y()
    window.show_capture(window.request, small())
    QTest.qWait(20)
    assert window.status.mapTo(window, QPoint(0, 0)).y() - below <= 1       # 결과 자리가 밀리지 않는다 (화면 없는 Qt의 글꼴은 1픽셀 낮다)
    assert window.chip.isVisible() and "찾" not in window.box.placeholderText()

    told = []
    window.superseded.connect(told.append)
    window.box.insert("가")
    assert window.capture is None and not window.chip.isVisible() and told and told[0] > window.asked[0][0]
    window._send()
    assert window.texts[-1][1] == window.box.text() and len(window.asked) == 1

    for remove in (lambda: window.chip.click(), lambda: QTest.keyClick(window.box, Qt.Key.Key_Backspace)):
        window.box.clear()
        window.set_capture(as_qimage(slide(1)))
        window.show_capture(window.request, small())
        window.show_capture_results(window.request, [page()], "영상에서 시각을 찾는 중", False)
        remove()
        assert window.capture is None and not window.chip.isVisible() and window.hits == [] and window.box.placeholderText() == app.PLACEHOLDER


def test_pasted_text_goes_into_the_box_as_before(window):
    copy(slide(1), "표본 평균")
    QTest.keyClick(window.box, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert window.box.text() == "표본 평균" and window.capture is None and window.asked == []
    assert not any(action.text() == "캡처 붙여 넣기" for action in window.box.menu().actions())
    copy(slide(1))
    assert any(action.text() == "캡처 붙여 넣기" for action in window.box.menu().actions())


def test_a_dropped_picture_file_is_searched(window, tmp_path):
    slide(1).save(tmp_path / "a.png")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "a.png"))])
    for target in (window, window.box):
        target.dropEvent(QDropEvent(QPointF(QPoint(5, 5)), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.NoModifier))
    assert [Path(source).name for _, source in window.asked] == ["a.png", "a.png"]


def test_results_arrive_in_steps_and_say_where(window):
    window.set_capture(as_qimage(slide(1)))
    window.show_capture(window.request, small())
    window.show_capture_results(window.request, [page()], "영상에서 시각을 찾는 중", False)
    assert window.status.text() == "영상에서 시각을 찾는 중… 지금까지 1개"
    window.engine_is_ready("찾을 수 있는 파일 9개")          # 글 검색 엔진의 소식이 덮지 않는다
    window.show_error(-1, "검색 엔진을 시작하지 못했습니다.")
    assert window.status.text() == "영상에서 시각을 찾는 중… 지금까지 1개"
    window.show_capture_results(window.request, [film(count=2), page()], "", True)
    rows = [window.list.item(i).data(app.ROW) for i in range(window.list.count())]
    assert [(row.title, row.right) for row in rows] == [("3주차.mp4", "32:11 외 1곳"), ("3주차.pdf", "18쪽")]
    assert app.open_target(window.hits[0]) == (None, 1931.0) and app.open_target(window.hits[1]) == (18, None)
    window.show_capture_results(window.request - 1, [], "", True)                  # 앞선 찾기의 늦은 대답
    assert len(window.hits) == 2


def test_alike_and_missing_results_are_said(window):
    window.set_capture(as_qimage(slide(1)))
    window.show_capture(window.request, small())
    window.show_capture_results(window.request, [film(sure=False), page(sure=False)], "", True)
    rows = [window.list.item(i).data(app.ROW) for i in range(window.list.count())]
    assert [row.right for row in rows] == ["비슷한 장면 · 32:11", "비슷한 쪽 · 18쪽"]
    read = [window.list.item(i).data(Qt.ItemDataRole.AccessibleTextRole) for i in range(2)]       # 화면 읽기 프로그램에도
    assert all(row.right in text for row, text in zip(rows, read))
    assert window.status.text().startswith("비슷한 것 2개를 찾았습니다.")
    window.show_capture_results(window.request, [], "영상·녹음 읽기 부품이 없어 영상은 찾지 못했습니다.", True)
    assert window.status.text() == "이 캡처와 같은 장면이나 쪽을 찾지 못했습니다. 영상·녹음 읽기 부품이 없어 영상은 찾지 못했습니다."
    asked = []
    window.open_parts.connect(lambda: asked.append(True))
    assert window.parts_button.isVisibleTo(window)            # 안내 옆에서 바로 받으러 간다
    window.parts_button.click()
    window.show_capture_results(window.request, [], "", True)
    assert asked == [True] and not window.parts_button.isVisibleTo(window)


def test_an_unreadable_picture_is_said_and_dropped(window):
    window.set_capture(r"d\broken.png")
    window.show_capture_error(window.request, "그림을 읽지 못했습니다.")
    assert window.status.text() == "그림을 읽지 못했습니다." and window.capture is None and not window.chip.isVisible()


def test_another_filter_searches_the_same_capture_again(window):
    window.set_capture(as_qimage(slide(1)))
    window.show_capture(window.request, small())
    window.kind_filter.setCurrentIndex(window.kind_filter.findText("영상"))
    assert len(window.asked) == 2 and window.asked[1][0] == window.request and window.capture is not None and window.chip.isVisible()


def test_the_app_finds_a_capture_and_quits_while_searching(qt, shelf, tmp_path, monkeypatch):  # noqa: F811
    import json

    from noseout import prefs

    shelf.pdf("week3.pdf", [1, 2, 3])
    monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("준비됨"))
    monkeypatch.setattr(ocr, "text_of_image", lambda source: "")
    (tmp_path / "settings.json").write_text(json.dumps({"folders": [str(shelf.folder)], "watch": False}), encoding="utf-8")
    gate, engines = threading.Event(), []

    def launch(stop):
        engines.append(Eyes(gate=gate))
        return engines[-1]

    made = app.App(qt, tmp_path, register_hotkey=False, setup=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""), capture_factory=launch)
    try:
        made.start()
        made.window.set_capture(as_qimage(slide(2)))
        assert wait_for(lambda: engines and engines[0].asked)
        made.window.box.setText("다른 것")                    # 도중에 다른 검색: 화면은 멈추지 않고 옛 결과도 오지 않는다
        assert made.captures.latest == made.window.request
        gate.set()
        made.window.box.clear()
        made.window.set_capture(as_qimage(slide(2)))
        assert wait_for(lambda: made.window.capture is not None and made.window.content_state == "done")
        assert [(Path(hit.path).name, hit.loc) for hit in made.window.hits] == [("week3.pdf", 2.0)]
        gate.clear()
        made.window.set_capture(as_qimage(slide(3)))
        assert wait_for(lambda: engines[0].asked >= 3)
    finally:
        made.quit()
    assert engines[0].closed and not made.capture_thread.isRunning()
