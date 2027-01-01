"""사진을 한 번만 풀고, 다음 사진을 미리 읽는 것이 색인의 내용·차례·실패를 바꾸지 않는지 (모델 없이)."""

import io
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageOps

from noseout import ahead, extractors, image_sizing, indexer, ocr, original, reading, rules, services
from noseout.extractors import name_of
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_index_isolation import states
from test_review_fixes import LONG, FakeEmbedder, folder_with


def scene(width, height, mode="RGB", seed=0):
    """칸마다 색이 다르고 결이 있는 그림: 돌리거나 줄이는 방법이 조금만 달라도 바이트가 달라진다."""
    grid = np.random.default_rng(seed).integers(0, 256, (7, 9, 3), np.uint8)
    picture = Image.blend(Image.fromarray(grid).resize((width, height), Image.Resampling.BICUBIC),
                          Image.effect_noise((width, height), 60).convert("RGB"), 0.2)
    return picture if mode == "RGB" else picture.convert(mode)


def turned(tag, **more):
    exif = Image.Exif()
    exif[274] = tag
    exif.get_ifd(0x8769)[0x9003] = "2026:03:01 09:30:00"
    return {"exif": exif, **more}


def many_pages(path):
    scene(700, 500).save(path, save_all=True, append_images=[scene(700, 500, seed=1)])


def clear_png(path):
    picture = scene(640, 480, "RGBA")
    picture.putalpha(Image.linear_gradient("L").resize(picture.size))
    picture.save(path)


PICTURES = {
    **{f"turned{tag}.jpg": lambda path, tag=tag: scene(800, 600).save(path, **turned(tag, quality=90)) for tag in range(1, 9)},
    "large.jpg": lambda path: scene(3000, 2000).save(path, quality=85),
    "grey.jpg": lambda path: scene(600, 400, "L").save(path),
    "print.jpg": lambda path: scene(600, 400, "CMYK").save(path),
    "profile.jpg": lambda path: scene(600, 400).save(path, icc_profile=b"profile " * 40, dpi=(300, 300)),
    "palette.png": lambda path: scene(600, 400).quantize(64).save(path),
    "palette-clear.png": lambda path: scene(600, 400).quantize(64).save(path, transparency=3),
    "clear.png": clear_png,
    "one-clear-colour.png": lambda path: scene(600, 400).save(path, transparency=(10, 20, 30)),
    "deep.png": lambda path: Image.fromarray(np.arange(240_000, dtype=np.uint16).reshape(400, 600)).save(path),
    "line-art.png": lambda path: scene(600, 400, "1").save(path),
    "exact.png": lambda path: scene(576, 528).save(path),
    "tall.png": lambda path: scene(60, 2400).save(path),
    "picture.webp": lambda path: scene(900, 700).save(path, **turned(6)),
    "phone.heic": lambda path: scene(1200, 900).save(path, **turned(6, quality=70)),
    "moving.gif": many_pages,
    "pages.tiff": many_pages,
    "plain.bmp": lambda path: scene(500, 400).save(path),
}


def as_before(path, budget):
    """고치기 전의 세 단계를 그대로 옮긴 것: 정보를 읽으며 한 번, 줄이며 한 번, 글자를 읽으려고 한 번 푼다."""
    with Image.open(path) as image:
        taken = extractors._shot_at(image)
        size = ImageOps.exif_transpose(image).size
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        target = image_sizing.target_size(image.height, image.width, budget)
        if target != (image.height, image.width):
            image = image.resize((target[1], target[0]), Image.Resampling.BICUBIC)
        small = io.BytesIO()
        image.save(small, format="PNG", compress_level=1)
    with Image.open(path) as image:
        image = ImageOps.exif_transpose(image).convert("RGB")
        image.thumbnail((2000, 2000))
        screen = io.BytesIO()
        image.save(screen, "PNG")
    return (*size, taken), small.getvalue(), screen.getvalue()


@pytest.mark.parametrize("name", PICTURES)
def test_pictures_are_the_same_bytes_as_before(tmp_path, monkeypatch, name):
    monkeypatch.setattr(ocr, "_load_engines", lambda: {"ko": None})
    monkeypatch.setattr(ocr, "_max_side", lambda: 2000)
    path = tmp_path / name
    PICTURES[name](path)
    for budget in (indexer.PHOTO_BUDGET, indexer.SCREENSHOT_BUDGET):
        info, small, screen = as_before(path, budget)
        made = ahead.read(original.look(str(path)), budget, True, ahead.Room())
        assert (made.info.width, made.info.height, made.info.taken) == info
        assert bytes(made.small) == small and made.screen == screen and name_of(made.small) == str(path)
        assert bytes(image_sizing.prepare(str(path), budget)) == small and ocr.readable(str(path)) == screen


# 색인: 내용, 차례, 실패가 전과 같다


class Slow(FakeEmbedder):
    """엔진이 답하는 데 시간이 걸린다. `on(이름)`은 그 사이에 불린다. 벡터는 그림의 바이트로 정해진다."""

    def __init__(self, on=lambda name: None, seconds=0.05):
        super().__init__()
        self.on, self.seconds, self.asked, self.closed = on, seconds, [], False

    def embed_image(self, picture, budget=280):
        name = Path(name_of(picture)).name
        self.asked.append(name)
        time.sleep(self.seconds)
        self.on(name)
        vector = np.random.default_rng(np.frombuffer(bytes(picture)[:256], np.uint8)).normal(size=768).astype(np.float32)
        return vector / np.linalg.norm(vector)

    def close(self):
        self.closed = True


def photos(tmp_path, count, size=(400, 300), name="p{:02d}.jpg"):
    root = tmp_path / "chosen"
    root.mkdir(exist_ok=True)
    for n in range(count):
        path = root / name.format(n)
        scene(*size, seed=n).save(path)
        sized(path, n)
    return root


def sized(path, n):
    """작은 파일을 먼저 읽는다: 읽는 차례가 늘 번호 순서가 되게 뒤를 채운다."""
    data = path.read_bytes()
    path.write_bytes(data + bytes(500_000 + n * 5_000 - len(data)))
    os.utime(path, (1_700_000_000,) * 2)


def index(tmp_path, root, engine, db="index.sqlite", **options):
    with IndexStore(tmp_path / db) as store:
        report = Indexer(store, engine, **options).sync([root])
        return report, states(store)


def content(tmp_path, db):
    with IndexStore(tmp_path / db) as store:
        return store.db.execute("""SELECT f.path, f.state, f.detail, f.info, s.kind, s.vec FROM files f LEFT JOIN segments s ON s.file = f.id
                                   ORDER BY f.path, s.id""").fetchall()


def names(report):
    return [Path(path).name for path in report.results]


@pytest.fixture
def opened(monkeypatch):
    """(파일 이름, 여는 스레드가 색인 스레드인가)"""
    seen, here, real = [], threading.get_ident(), ahead.read

    def spy(source, *rest):
        seen.append((Path(source.path).name, threading.get_ident() == here))
        return real(source, *rest)

    monkeypatch.setattr(ahead, "read", spy)
    return seen


def test_order_content_and_failures_are_the_same_with_and_without(tmp_path, monkeypatch, opened):
    root = photos(tmp_path, 12)
    folder_with(tmp_path, {"note.txt": LONG, "more.txt": LONG * 4})
    for n in (2, 5):                             # 잘린 사진과 사진이 아닌 것
        (root / f"p{n:02d}.jpg").write_bytes((root / f"p{n:02d}.jpg").read_bytes()[:3000] if n == 2 else b"not a picture")
    scene(40, 40).save(root / "icon.png")
    Image.new("RGB", (3000, 2)).save(root / "line.png")
    scene(900, 700).save(root / "Screenshot 1.png")
    engines = Slow(), Slow()
    report, found = index(tmp_path, root, engines[0], "ahead.sqlite")
    assert sum(not own for _, own in opened) >= 10
    monkeypatch.setattr(ahead.Ahead, "plan", lambda self, *given: None)
    plain, expected = index(tmp_path, root, engines[1], "plain.sqlite")
    assert report.results == plain.results and names(report) == names(plain) and found == expected
    assert engines[0].asked == engines[1].asked
    assert content(tmp_path, "ahead.sqlite") == content(tmp_path, "plain.sqlite")
    assert found["p02.jpg"] == found["p05.jpg"] == "failed" and found["icon.png"] == "skipped" and found["p03.jpg"] == "done"


def test_the_next_pictures_are_read_while_the_engine_works(tmp_path, opened):
    root = photos(tmp_path, 8)
    early = []
    engine = Slow(lambda name: early.append(len(opened) - len(engine.asked)), 0.15)
    index(tmp_path, root, engine)
    assert len(opened) == 8 and sum(own for _, own in opened) == 1              # 첫 장만 기다린다
    assert max(early) == ahead.AHEAD and min(early[:5]) >= 1                    # 그보다 앞서가지는 않는다
    assert not [thread for thread in threading.enumerate() if thread.name.startswith("ahead")]


def test_a_picture_changed_after_it_was_read_ahead_is_not_used(tmp_path):
    """p00을 보내는 동안 p01은 덮어쓰고 p02는 지운다. 둘 다 이미 읽어 두었다."""
    root = photos(tmp_path, 5)

    def change(name):
        if name == "p00.jpg":
            time.sleep(0.5)
            scene(500, 500, seed=99).save(root / "p01.jpg")
            (root / "p02.jpg").unlink()

    engine = Slow(change)
    report, found = index(tmp_path, root, engine)
    assert engine.asked == ["p00.jpg", "p03.jpg", "p04.jpg"]
    assert found["p01.jpg"] == found["p02.jpg"] == "pending" and found["p04.jpg"] == "done"
    assert all(report.results[str(root / f"p0{n}.jpg")].startswith("retry later") for n in (1, 2))
    again = Slow()
    assert index(tmp_path, root, again)[1] == {f"p0{n}.jpg": "done" for n in (0, 1, 3, 4)} and again.asked == ["p01.jpg"]


def test_a_picture_locked_only_while_reading_ahead_is_read_in_its_turn(tmp_path, monkeypatch):
    root, here, real = photos(tmp_path, 4), threading.get_ident(), original._opened

    def locked(path):
        if path.endswith("p02.jpg") and threading.get_ident() != here:
            raise PermissionError(13, "locked")
        return real(path)

    monkeypatch.setattr(original, "_opened", locked)
    assert set(index(tmp_path, root, Slow())[1].values()) == {"done"}


def test_a_folder_taken_out_while_indexing_is_not_read_ahead_any_more(tmp_path, opened):
    root = photos(tmp_path, 4)
    private = root / "private"
    private.mkdir()
    for n in range(3):
        scene(400, 300, seed=50 + n).save(private / f"q{n}.jpg")
        sized(private / f"q{n}.jpg", 50 + n)
    taken_out = []
    engine = Slow(lambda name: name == "p00.jpg" and taken_out.append(str(private)))
    found = index(tmp_path, root, engine, chosen=lambda: indexer.Chosen([str(root)], list(taken_out)))[1]
    assert engine.asked == ["p00.jpg", "p01.jpg", "p02.jpg", "p03.jpg"]
    assert not [name for name, _ in opened if name.startswith("q")] and found["q0.jpg"] == "pending"


def test_stopping_finishes_this_picture_and_reads_no_more(tmp_path, opened):
    root, stop = photos(tmp_path, 9), threading.Event()
    engine = Slow(lambda name: name == "p02.jpg" and stop.set())
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, engine).sync([root], should_stop=stop.is_set)
        found = states(store)
    assert report.stopped and engine.asked == ["p00.jpg", "p01.jpg", "p02.jpg"]
    assert found["p02.jpg"] == "done" and found["p03.jpg"] == "pending" and len(opened) <= 3 + ahead.AHEAD
    assert not (tmp_path / "index.sqlite.reading").exists()
    assert set(index(tmp_path, root, Slow())[1].values()) == {"done"}


def test_quitting_does_not_wait_for_pictures_being_read_ahead(tmp_path, monkeypatch):
    """다음 사진이 풀리지 않고 있어도 앱을 끄면 바로 나온다."""
    root, quitting, real = photos(tmp_path, 4), threading.Event(), ahead.read
    here = threading.get_ident()

    def endless(source, budget, screen, room, stopped):
        if threading.get_ident() != here:
            while not stopped():
                time.sleep(0.01)
            raise extractors.Stopped
        return real(source, budget, screen, room, stopped)

    monkeypatch.setattr(ahead, "read", endless)
    threading.Timer(0.6, quitting.set).start()
    started = time.monotonic()
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, Slow(), cancelled=quitting.is_set).sync([root])
        assert report.stopped and states(store)["p00.jpg"] == "done" and states(store)["p01.jpg"] == "pending"
    assert time.monotonic() - started < 5


def test_pausing_leaves_only_a_few_pictures_in_memory(tmp_path, opened):
    root, counts = photos(tmp_path, 9), []

    def checkpoint():
        if len(counts) == 2:
            time.sleep(0.5)
        counts.append(len(opened))

    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Slow()).sync([root], checkpoint=checkpoint)
    assert counts[2] <= 3 + ahead.AHEAD          # 읽은 둘, 차례가 된 것, 그다음 AHEAD장


# 메모리


def test_large_pictures_are_not_decoded_together(tmp_path, monkeypatch):
    root, together, most, lock = photos(tmp_path, 6, (1000, 800)), [0], [0], threading.Lock()
    monkeypatch.setattr(ahead, "PIXELS", 1_000_000)
    enter, leave = ahead.Room.enter, ahead.Room.leave

    def entering(self, pixels, stopped):
        enter(self, pixels, stopped)
        with lock:
            together[0] += 1
            most[0] = max(most[0], together[0])
        time.sleep(0.05)

    def leaving(self, pixels):
        with lock:
            together[0] -= 1
        leave(self, pixels)

    monkeypatch.setattr(ahead.Room, "enter", entering)
    monkeypatch.setattr(ahead.Room, "leave", leaving)
    for limit, expected in ((1_000_000, 1), (1_600_000, 2)):
        monkeypatch.setattr(ahead.Room.__init__, "__defaults__", (limit,))
        most[0] = 0
        assert set(index(tmp_path, root, Slow(seconds=0), f"{limit}.sqlite")[1].values()) == {"done"}
        assert most[0] == expected and together[0] == 0


def test_room_lets_a_picture_larger_than_the_limit_in_alone():
    room, inside = ahead.Room(100), []
    room.enter(500, lambda: False)
    waiting = threading.Thread(target=lambda: (room.enter(10, lambda: False), inside.append(1)))
    waiting.start()
    time.sleep(0.15)
    assert not inside
    room.leave(500)
    waiting.join(5)
    assert inside and room.used == 10
    with pytest.raises(extractors.Stopped):
        room.enter(500, lambda: True)
    assert room.used == 10


# 앱이 사진을 풀다가 통째로 죽으면 (reading.py)


CRASH = """
import os, sys, time
sys.path[:0] = [{src!r}, {tests!r}]
from noseout import ahead, indexer
from noseout.store import IndexStore
from test_ahead import Slow
real = ahead.read
def read(source, *rest):
    if source.path.endswith("p03.jpg"):
        time.sleep(0.2)
        os._exit(1)
    return real(source, *rest)
ahead.read = read
with IndexStore({db!r}) as store:
    indexer.Indexer(store, Slow()).sync([{root!r}])
"""


def test_only_the_picture_that_kills_the_app_is_blamed(tmp_path):
    """p03을 푸는 순간 앱이 죽는다. 그때 함께 있던 사진들은 다음에 맨 끝에 하나씩 읽혀 제 이름을 되찾는다."""
    root, db = photos(tmp_path, 8), tmp_path / "index.sqlite"
    script = CRASH.format(src=str(Path(ahead.__file__).parents[1]), tests=str(Path(__file__).parent), db=str(db), root=str(root))
    runs = []
    for _ in range(3):
        runs.append(subprocess.run([sys.executable, "-c", textwrap.dedent(script)]).returncode)
        note = reading.location(db)
        if runs[-1]:
            assert "p03.jpg" in note.read_text(encoding="utf-8")
    assert runs == [1, 1, 0]                     # 미리 풀다 한 번, 맨 끝에서 한 번. 세 번째는 읽지 않는다
    with IndexStore(db) as store:
        assert states(store) == {f"p0{n}.jpg": "failed" if n == 3 else "done" for n in range(8)}
        assert reading.take(db) is None


def test_the_note_keeps_every_picture_being_read(tmp_path):
    db, note = tmp_path / "index.sqlite", reading.ReadingNote()
    file = reading.location(db)
    note.begin(db, "now", 1, 1.0)
    note.begin_ahead(db, "next", 2, 2.0)
    assert json.loads(file.read_text()) == {"path": "now", "size": 1, "mtime": 1.0, "ahead": [{"path": "next", "size": 2, "mtime": 2.0}]}
    note.end()
    assert json.loads(file.read_text())["path"] == "next"        # 제 차례의 파일은 끝났고 다음 것은 아직 푸는 중이다
    note.begin(db, "next", 2, 2.0)
    assert json.loads(file.read_text()) == {"path": "next", "size": 2, "mtime": 2.0}      # 차례가 왔다: 한 번만 적는다
    note.end()
    note.end_ahead("next")
    assert not file.exists()
    note.begin_ahead(db, "next", 2, 2.0)
    note.hold()                                                  # 앱을 끄는 중: 여기서 끊겨도 파일 탓이 아니다
    note.begin(db, "now", 1, 1.0)
    assert not file.exists()
    note.unfinished()
    assert reading.take(db) == {"path": "now", "size": 1, "mtime": 1.0, "ahead": [{"path": "next", "size": 2, "mtime": 2.0}]}
    note.unfinished()
    note.end()
    note.end_ahead("next")
    assert not file.exists()
    file.write_text('{"path": "x", "size": 1, "mtime": 1.0, "ahead": [3]}')
    assert reading.take(db) is None and not file.exists()


def test_the_app_indexes_pictures_this_way(tmp_path, opened):
    root = photos(tmp_path, 6)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=Slow)
    done = []
    service.finished.connect(done.append)
    service.run([str(root)])
    assert done[0]["done"] == 6 and sum(not own for _, own in opened) >= 4
    assert rules.classify("p00.jpg")[0] == "index"
