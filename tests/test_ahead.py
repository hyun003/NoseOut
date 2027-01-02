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


def rewrite(path, seed=77):
    """크기와 고친 시각, 파일 번호까지 그대로인 다른 그림: 안만 바뀐다."""
    before = path.stat()
    picture = io.BytesIO()
    scene(400, 300, seed=seed).save(picture, "JPEG")
    with open(path, "r+b") as file:
        file.write(picture.getvalue().ljust(before.st_size, b"\0"))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (before.st_size, before.st_mtime_ns, before.st_ino)


def replace(path):
    other = path.with_name("other.tmp")
    scene(520, 470, seed=333).save(other, "JPEG")
    os.replace(other, path)


CHANGES = {"rewritten": rewrite, "saved": lambda path: scene(520, 470, seed=333).save(path), "replaced": replace, "deleted": Path.unlink,
           "renamed": lambda path: path.rename(path.with_name("elsewhere.jpg"))}


def vector_of(tmp_path, db, name):
    return [row[-1] for row in content(tmp_path, db) if Path(row[0]).name == name and row[4] == "image"]


def is_as_if_read_now(tmp_path, root, name):
    """다음 색인까지 끝나면 처음부터 지금 모습만 본 색인과 같다."""
    found = index(tmp_path, root, Slow(seconds=0))[1]
    index(tmp_path, root, Slow(seconds=0), "fresh.sqlite")
    assert vector_of(tmp_path, "index.sqlite", name) == vector_of(tmp_path, "fresh.sqlite", name)
    return found


def test_a_picture_rewritten_in_place_after_it_was_read_ahead_is_read_again(tmp_path, monkeypatch):
    """앞 사진을 보내는 사이 안만 바뀌었다. 차례가 되었을 때의 모습으로 이번 색인에 바로 들어간다."""
    root, made, real = photos(tmp_path, 3), threading.Event(), ahead.read
    target = root / "p01.jpg"

    def read(source, *rest):
        picture = real(source, *rest)
        if source.path == str(target):
            made.set()
        return picture

    monkeypatch.setattr(ahead, "read", read)
    engine = Slow(lambda name: name == "p00.jpg" and made.wait(10) and rewrite(target))
    assert set(index(tmp_path, root, engine)[1].values()) == {"done"} and made.is_set()
    index(tmp_path, root, Slow(seconds=0), "fresh.sqlite")
    assert vector_of(tmp_path, "index.sqlite", "p01.jpg") == vector_of(tmp_path, "fresh.sqlite", "p01.jpg")


@pytest.mark.parametrize("how", CHANGES)
def test_a_picture_that_changes_while_its_turn_waits_for_it_is_not_used(tmp_path, monkeypatch, how):
    """차례가 되어 파일을 확인한 다음, 미리 읽던 것이 끝나기를 기다리는 사이에 바뀐다."""
    root, real, take = photos(tmp_path, 4), ahead.read, ahead.Ahead.take
    target, here, made, changed = root / "p01.jpg", threading.get_ident(), threading.Event(), threading.Event()

    def read(source, *rest):
        picture = real(source, *rest)
        if source.path == str(target) and threading.get_ident() != here:
            made.set()
            assert changed.wait(10)
        return picture

    def taking(self, file_id, source):
        if source.path == str(target):
            assert made.wait(10)
            CHANGES[how](target)
            changed.set()
        return take(self, file_id, source)

    monkeypatch.setattr(ahead, "read", read)
    monkeypatch.setattr(ahead.Ahead, "take", taking)
    engine = Slow(lambda name: name == "p00.jpg" and made.wait(10))
    report, found = index(tmp_path, root, engine)
    assert "p01.jpg" not in engine.asked and found["p01.jpg"] == "pending"
    assert report.results[str(target)].startswith("retry later") and not vector_of(tmp_path, "index.sqlite", "p01.jpg")
    monkeypatch.undo()
    assert set(is_as_if_read_now(tmp_path, root, "p01.jpg").values()) == {"done"}


@pytest.mark.parametrize("how", CHANGES)
@pytest.mark.parametrize("before", [False, True], ids=["new", "indexed by an older version"])
def test_a_picture_that_changes_while_the_engine_answers_is_not_saved(tmp_path, how, before):
    root = photos(tmp_path, 2)
    target = root / "p01.jpg"
    if before:
        index(tmp_path, root, Slow(seconds=0))
        with IndexStore(tmp_path / "index.sqlite") as store:
            store.db.execute("UPDATE files SET state = 'pending' WHERE path = ?", (str(target),))
            store.commit()
    kept = vector_of(tmp_path, "index.sqlite", "p01.jpg")
    report, found = index(tmp_path, root, Slow(lambda name: name == "p01.jpg" and CHANGES[how](target), 0))
    assert report.results[str(target)].startswith("retry later") and found["p01.jpg"] == "pending"
    assert vector_of(tmp_path, "index.sqlite", "p01.jpg") == kept and len(kept) == before
    assert set(is_as_if_read_now(tmp_path, root, "p01.jpg").values()) == {"done"}


@pytest.mark.parametrize("name", ["note.txt", "long.txt", "page.pdf"])
def test_a_document_that_changes_while_the_engine_answers_is_not_saved(tmp_path, test_data, name):
    root = tmp_path / "chosen"
    root.mkdir()
    target = root / name
    if name == "page.pdf":
        target.write_bytes((test_data / "documents" / "lease_agreement.pdf").read_bytes())
    else:
        target.write_text(LONG * (40 if name == "long.txt" else 1), encoding="utf-8")

    def swap(*_):
        """크기와 고친 시각을 그대로 두고 안만 바꾼다."""
        before, data = target.stat(), target.read_bytes()
        target.write_bytes(data[:-1] + b"?")
        os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))

    class Changing(FakeEmbedder):
        def embed_texts(self, texts):
            swap()
            return super().embed_texts(texts)

    report, found = index(tmp_path, root, Changing())
    assert report.results[str(target)].startswith("retry later") and found[name] == "pending"
    assert {row[4] for row in content(tmp_path, "index.sqlite")} <= {None, "name"}
    assert index(tmp_path, root, FakeEmbedder())[1][name] == "done"


@pytest.mark.parametrize("error", [extractors.ExtractError("broken"), ValueError("broken")])
def test_a_file_that_changes_while_it_fails_is_not_written_down_as_failed(tmp_path, monkeypatch, error):
    """반쯤 저장된 것을 읽다 실패했다. 그것을 실패로 적으면, 고친 시각이 그대로인 다 저장된 파일을 영영 읽지 않는다."""
    root = folder_with(tmp_path, {"note.txt": LONG})
    real = extractors.read_text

    def read(file):
        with open(root / "note.txt", "r+b") as again:
            again.write(b"Saved")
        os.utime(root / "note.txt", (1_700_000_000,) * 2)
        raise error

    os.utime(root / "note.txt", (1_700_000_000,) * 2)
    monkeypatch.setattr(extractors, "read_text", read)
    assert index(tmp_path, root, FakeEmbedder())[1] == {"note.txt": "pending"}
    monkeypatch.setattr(extractors, "read_text", real)
    assert index(tmp_path, root, FakeEmbedder())[1] == {"note.txt": "done"}


def test_nothing_is_read_ahead_where_such_a_change_cannot_be_seen(tmp_path, monkeypatch, opened):
    """FAT·exFAT·네트워크 드라이브: 안만 바뀐 것을 가릴 수 없으므로 전처럼 제 차례에만 읽는다."""
    monkeypatch.setattr(original, "_changed", lambda file: None)
    assert set(index(tmp_path, photos(tmp_path, 4), Slow(seconds=0))[1].values()) == {"done"}
    assert opened == [(f"p0{n}.jpg", True) for n in range(4)]


def test_only_what_is_in_the_file_moves_its_change_time(tmp_path):
    path = photos(tmp_path, 1) / "p00.jpg"
    first = original.look(str(path))
    assert first.changed is not None, "이 시험은 NTFS나 ReFS에서 돌린다"
    path.read_bytes()
    assert original.look(str(path)) == first
    with pytest.raises(original.Changed), first.open():
        rewrite(path)                       # 연 채로 읽는 사이
    with pytest.raises(original.Changed):
        first.check()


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


def entered(path, screen=False):
    """읽는 동안 셈에 넣은 것 (4바이트짜리 픽셀)"""
    counted = []

    class Counting(ahead.Room):
        def enter(self, pixels, stopped):
            counted.append(pixels)
            super().enter(pixels, stopped)

    room = Counting()
    ahead.read(original.look(str(path)), indexer.PHOTO_BUDGET, screen, room)
    assert len(counted) == 1 and room.used == 0
    return counted[0]


def test_the_limit_is_two_hundred_megabytes_in_the_app_itself(tmp_path):
    """시험이 바꾼 값이 아니라 앱이 쓰는 값으로: 2천만 둘은 함께, 3천만 둘은 따로."""
    for pixels, together in ((20_000_000, True), (30_000_000, False)):
        with IndexStore(tmp_path / "index.sqlite") as store:
            room, inside = Indexer(store, Slow())._room, threading.Event()
        room.enter(pixels, lambda: False)
        other = threading.Thread(target=lambda: (room.enter(pixels, lambda: False), inside.set()))
        other.start()
        assert inside.wait(0.5) == together
        room.leave(pixels)
        other.join(10)
        assert inside.is_set()


@pytest.mark.parametrize("name", ["plain.png", "dated.png", "turned.png", "clear.webp", "small.webp", "lossless.webp", "plain.jpg", "pages.tiff",
                                  "moving.gif", "phone.heic"])
def test_no_picture_takes_memory_before_it_is_let_in(tmp_path, monkeypatch, name):
    """Pillow는 EXIF가 없는 PNG의 EXIF를 물으면 그림을 풀고, WebP는 여는 순간 화면을 잡는다."""
    from PIL import ImageFile, WebPImagePlugin

    how = {"dated": turned(1), "turned": turned(6), "lossless": {"lossless": True}}.get(name.split(".")[0], {})
    if name in ("moving.gif", "pages.tiff"):
        many_pages(tmp_path / name)
    else:
        scene(700, 500, "RGBA" if name == "clear.webp" else "RGB").save(tmp_path / name, **how)
    happened, prepare, decoder = [], ImageFile.ImageFile.load_prepare, WebPImagePlugin._webp.WebPAnimDecoder
    monkeypatch.setattr(ImageFile.ImageFile, "load_prepare", lambda self: (happened.append("memory"), prepare(self))[1])
    monkeypatch.setattr(WebPImagePlugin._webp, "WebPAnimDecoder", lambda data: (happened.append("memory"), decoder(data))[1])
    enter = ahead.Room.enter
    monkeypatch.setattr(ahead.Room, "enter", lambda self, *given: (happened.append("let in"), enter(self, *given))[1])
    picture = ahead.read(original.look(str(tmp_path / name)), indexer.PHOTO_BUDGET, False, ahead.Room())
    assert happened[0] == "let in" and "memory" in happened and happened.count("let in") == 1
    assert (picture.info.width, picture.info.height) == ((500, 700) if name == "turned.png" else (700, 500))


PEAK = """
import ctypes, sys
sys.path[:0] = [{src!r}, {tests!r}]
from ctypes import wintypes
from noseout import extractors
from test_ahead import entered
class Memory(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "peak_set", "set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "now", "peak", "private")]
api = ctypes.WinDLL("kernel32")
api.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
api.GetCurrentProcess.restype = wintypes.HANDLE
def memory():
    found = Memory(size=ctypes.sizeof(Memory))
    assert api.K32GetProcessMemoryInfo(api.GetCurrentProcess(), ctypes.byref(found), found.size)
    return found
extractors.shot_at({small!r})
before = memory().now
print(entered({path!r}) * 4, memory().peak - before)
"""


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
@pytest.mark.parametrize("name, mode, how", [("flat.jpg", "RGB", {}), ("turned.jpg", "RGB", turned(6)), ("slow.jpg", "RGB", {"progressive": True, "subsampling": 0}),
                                             ("grey.jpg", "L", {}), ("print.jpg", "CMYK", {}), ("clear.png", "RGBA", {}), ("turned.png", "RGB", turned(6)),
                                             ("flat.webp", "RGB", {}), ("phone.heic", "RGB", turned(6)), ("full.heic", "RGB", {"chroma": 444}),
                                             ("flat.avif", "RGB", {})])
def test_what_is_counted_is_what_it_takes(tmp_path, name, mode, how):
    """세운 사본, RGB 사본, 형식이 더 쓰는 것까지. 새 프로세스에서 실제로 늘어난 최고치와 견준다."""
    picture = Image.radial_gradient("L").resize((3000, 2000))
    Image.merge("RGB", (picture, picture.rotate(90, expand=False), picture)).convert(mode).save(tmp_path / name, **how)
    Image.new("RGB", (64, 64)).save(tmp_path / "small.png")
    script = PEAK.format(src=str(Path(ahead.__file__).parents[1]), tests=str(Path(__file__).parent), path=str(tmp_path / name), small=str(tmp_path / "small.png"))
    counted, taken = map(int, subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True, timeout=60).stdout.split())
    assert taken < counted + 20_000_000 and counted < taken * 1.8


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


@pytest.mark.parametrize("ahead_of_turn", [False, True])
def test_another_file_at_the_same_path_is_not_blamed(tmp_path, ahead_of_turn):
    """앱이 죽은 뒤 크기와 고친 시각이 같은 다른 파일이 그 자리에 왔다(동기화, 복원). 그대로인 파일은 전처럼 미룬다."""
    root, db = photos(tmp_path, 3), tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        Indexer(store, Slow()).sync([root], should_stop=lambda: True)
        note, seen = reading.ReadingNote(), {}
        for name in ("p00.jpg", "p01.jpg"):
            path = root / name
            seen[name] = original.look(str(path))
            if name == "p00.jpg" and not ahead_of_turn:
                note.begin(db, str(path), seen[name].size, seen[name].mtime, seen[name].inode)
            else:
                note.begin_ahead(db, str(path), seen[name].size, seen[name].mtime, seen[name].inode)
        other = root / "other.tmp"
        other.write_bytes((root / "p00.jpg").read_bytes())
        os.utime(other, ns=((root / "p00.jpg").stat().st_mtime_ns,) * 2)
        os.replace(other, root / "p00.jpg")
        now = original.look(str(root / "p00.jpg"))
        assert (now.size, now.mtime) == (seen["p00.jpg"].size, seen["p00.jpg"].mtime) and now.inode != seen["p00.jpg"].inode
        Indexer(store, Slow()).sync([root], should_stop=lambda: True)
        marks = dict(store.db.execute("SELECT path, json_extract(info, '$.crashes') FROM files").fetchall())
    assert marks == {str(root / "p00.jpg"): None, str(root / "p01.jpg"): 1, str(root / "p02.jpg"): None}


def test_the_app_marks_what_it_reads_with_the_file_number(tmp_path, monkeypatch):
    root, db, seen = photos(tmp_path, 3), tmp_path / "index.sqlite", {}

    def look(name):
        note = json.loads(reading.location(db).read_text(encoding="utf-8"))
        seen.update({Path(one["path"]).name: one.get("inode") for one in (note, *note.get("ahead", ()))})

    index(tmp_path, root, Slow(look))
    assert seen == {f"p0{n}.jpg": original.look(str(root / f"p0{n}.jpg")).inode for n in range(3)}


def test_the_note_survives_dying_in_the_middle_of_writing_it(tmp_path, monkeypatch):
    """미리 읽는 스레드가 쪽지를 고쳐 쓰는 순간 앱이 죽는다. 앞에 적은 파일이 남아 있어야 다음에 맨 끝으로 간다."""
    db, note, real = tmp_path / "index.sqlite", reading.ReadingNote(), Path.write_text
    note.begin(db, "now", 1, 1.0, 5)

    def dies(self, text, **more):
        real(self, text[:10], **more)
        raise SystemExit

    monkeypatch.setattr(Path, "write_text", dies)
    with pytest.raises(SystemExit):
        note.begin_ahead(db, "next", 2, 2.0, 6)
    monkeypatch.undo()
    assert reading.take(db) == {"path": "now", "size": 1, "mtime": 1.0, "inode": 5}
    assert list(tmp_path.iterdir()) == []


def test_the_note_is_written_even_when_it_cannot_be_swapped(tmp_path, monkeypatch):
    db, note = tmp_path / "index.sqlite", reading.ReadingNote()
    note.begin(db, "now", 1, 1.0)

    def held(*_):
        raise PermissionError(13, "held by another program")

    monkeypatch.setattr(os, "replace", held)
    note.begin(db, "next", 2, 2.0)
    monkeypatch.undo()
    assert [path.name for path in tmp_path.iterdir()] == ["index.sqlite.reading"] and reading.take(db)["path"] == "next"


def test_the_app_indexes_pictures_this_way(tmp_path, opened):
    root = photos(tmp_path, 6)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=Slow)
    done = []
    service.finished.connect(done.append)
    service.run([str(root)])
    assert done[0]["done"] == 6 and sum(not own for _, own in opened) >= 4
    assert rules.classify("p00.jpg")[0] == "index"


def test_two_ordinary_phone_pictures_are_read_together(tmp_path):
    """1,200만 화소 HEIC 두 장은 한도 안에 든다. 넉넉히 세다가 한 장씩 읽게 되면 휴대폰 사진은 미리 읽는 것이 반으로 준다."""
    for name in ("phone.heic", "phone.jpg"):
        Image.new("RGB", (4032, 3024), "gray").save(tmp_path / name)
        assert entered(tmp_path / name) * 2 <= ahead.PIXELS


def test_what_is_no_longer_used_is_given_back_before_shrinking(tmp_path, monkeypatch):
    """세운 사진은 풀 때만 두 장이다. 줄이는 동안에도 두 장으로 세면 다음 사진이 까닭 없이 기다린다."""
    image = Image.new("RGB", (800, 500), "white")
    turned = Image.Exif()
    turned[274] = 6
    image.save(tmp_path / "turned.jpg", exif=turned)
    image.save(tmp_path / "plain.jpg")
    room, real, used = ahead.Room(), ahead.image_sizing.shrink, []
    monkeypatch.setattr(ahead.image_sizing, "shrink", lambda *args: used.append(room.used) or real(*args))
    for name, screen in (("turned.jpg", False), ("plain.jpg", False), ("turned.jpg", True)):
        ahead.read(original.look(str(tmp_path / name)), indexer.PHOTO_BUDGET, screen, room)
    assert used == [400_000, 400_000, 600_000] and room.used == 0


def test_a_screenshot_also_counts_the_picture_for_its_letters(tmp_path):
    """글자를 읽을 그림은 줄이지 않고 PNG로 만든다: 푼 그림 말고도 그 절반쯤을 더 쓴다."""
    Image.new("RGB", (800, 500), "white").save(tmp_path / "a.jpg")
    assert entered(tmp_path / "a.jpg") == 400_000 and entered(tmp_path / "a.jpg", screen=True) == 600_000
