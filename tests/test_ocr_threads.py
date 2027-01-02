"""글자 인식기와 그림 형식은 처음 쓸 때 준비한다. 여러 스레드가 함께 처음 쓰거나, 준비하지 못했거나, 읽다가 오류가 나도 멀쩡한 그림을
'글자가 없는 그림'이나 '읽을 수 없는 그림'으로 적지 않는지. 실제 인식기가 필요한 것은 requires_ocr."""

import json
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from noseout import indexer, ocr
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_ahead import Slow, index, sized
from test_index_isolation import states
from test_review_fixes import FakeEmbedder

requires_ocr = pytest.mark.skipif(not ocr.available(), reason="Windows OCR (winrt) not available")
SRC = str(Path(ocr.__file__).parents[1])


def saying(path, text, size=(900, 300)):
    picture = Image.new("RGB", size, "white")
    ImageDraw.Draw(picture).text((40, 90), text, "black", ImageFont.load_default(72))
    picture.save(path)


def screenshots(tmp_path, count):
    root = tmp_path / "chosen"
    root.mkdir()
    for n in range(count):
        saying(root / f"Screenshot {n}.png", f"STATION {n}{n}{n}")
        sized(root / f"Screenshot {n}.png", n)
    return root


def written(tmp_path, db="index.sqlite"):
    """파일마다 (글자 구간의 글자, 색인에 적은 것)"""
    with IndexStore(tmp_path / db) as store:
        return {Path(path).name: (text, json.loads(info)) for path, info, text in store.db.execute(
            """SELECT f.path, f.info, (SELECT s.excerpt FROM segments s WHERE s.file = f.id AND s.kind = 'ocr')
               FROM files f ORDER BY f.path""")}


@pytest.fixture
def unprepared(monkeypatch):
    """인식기를 아직 한 번도 쓰지 않은 앱."""
    monkeypatch.setattr(ocr, "_engines", None)
    monkeypatch.setattr(ocr, "_failed_at", None)


def reading(monkeypatch, read=lambda png: "STATION"):
    """실제 인식기 대신 `read(그림)`이 읽는다."""
    async def _read(png, engines):
        assert engines
        return read(png)

    monkeypatch.setattr(ocr, "_read", _read)
    monkeypatch.setattr(ocr, "_max_side", lambda: 2000)


def test_nobody_sees_engines_that_are_still_being_made(unprepared, monkeypatch):
    made, asked, seen = threading.Event(), [], []

    def create():
        asked.append(1)
        made.wait(10)
        return {"ko": object()}

    monkeypatch.setattr(ocr, "_create_engines", create)
    threads = [threading.Thread(target=lambda: seen.append(ocr.available())) for _ in range(4)]
    for thread in threads:
        thread.start()
    time.sleep(0.2)
    assert seen == [] and ocr._engines is None
    made.set()
    for thread in threads:
        thread.join(10)
    assert seen == [["ko"]] * 4 and len(asked) == 1


def test_the_first_screenshots_all_get_their_words(tmp_path, unprepared, monkeypatch):
    """인식기를 준비하는 데 걸리는 동안 미리 읽는 스레드와 색인 스레드가 모두 그것을 찾는다."""
    monkeypatch.setattr(ocr, "_create_engines", lambda: time.sleep(0.5) or {"ko": object()})
    reading(monkeypatch)
    index(tmp_path, screenshots(tmp_path, 6), Slow(seconds=0))
    assert {name: text for name, (text, _) in written(tmp_path).items()} == {f"Screenshot {n}.png": "STATION" for n in range(6)}


COLD = """
import sys
sys.path[:0] = [{src!r}, {tests!r}]
import PySide6.QtCore
from noseout import indexer
from noseout.store import IndexStore
from test_ahead import Slow
with IndexStore({db!r}) as store:
    indexer.Indexer(store, Slow(seconds=0)).sync([{root!r}])
"""


@requires_ocr
def test_the_first_screenshots_of_a_new_app_get_their_words(tmp_path):
    """새 프로세스에서 실제 인식기로: 준비 시간은 처음 한 번만 걸려 이 프로세스에서는 다시 볼 수 없다."""
    root = screenshots(tmp_path, 6)
    script = textwrap.dedent(COLD).format(src=SRC, tests=str(Path(__file__).parent), db=str(tmp_path / "index.sqlite"), root=str(root))
    subprocess.run([sys.executable, "-c", script], check=True, timeout=120)
    found = written(tmp_path)
    assert len(found) == 6 and all("STATION" in (text or "") and info["ocr_chars"] != "0" for text, info in found.values())


@requires_ocr
def test_pictures_read_at_the_same_time_all_get_their_words(tmp_path):
    """색인이 스크린샷을 읽는 동안 캡처로도 찾는다. 인식기 하나는 두 그림을 함께 읽지 못한다."""
    saying(tmp_path / "a.png", "STATION 89317")
    picture, found, gate = ocr.readable(str(tmp_path / "a.png")), [], threading.Barrier(4)

    def go():
        gate.wait(10)
        found.append(ocr.text_or_nothing(picture))

    threads = [threading.Thread(target=go) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(found) == 4 and all("89317" in text for text in found)


def test_a_picture_without_words_is_not_one_that_could_not_be_read(tmp_path, unprepared, monkeypatch):
    saying(tmp_path / "a.png", "")
    picture = str(tmp_path / "a.png")
    monkeypatch.setattr(ocr, "_create_engines", lambda: {})
    with pytest.raises(ocr.NotReady):
        ocr.text_of_image(picture)
    monkeypatch.setattr(ocr, "_engines", {"ko": object()})
    reading(monkeypatch, lambda png: "")
    assert ocr.text_of_image(picture) == ""
    reading(monkeypatch, lambda png: 1 / 0)
    with pytest.raises(ocr.Failed):
        ocr.text_of_image(picture)
    assert ocr.text_or_nothing(picture) == "" and ocr.text_or_nothing(None) == ""


def test_an_engine_that_cannot_be_prepared_is_tried_again_but_not_for_every_picture(unprepared, monkeypatch):
    now, asked = [1000.0], []

    def create():
        asked.append(now[0])
        if len(asked) < 3:
            raise OSError("not now")
        return {"ko": object()}

    monkeypatch.setattr(ocr, "_create_engines", create)
    monkeypatch.setattr(ocr.time, "monotonic", lambda: now[0])
    for _ in range(5):
        assert ocr.available() == []
    now[0] += ocr.RETRY - 1
    assert ocr.available() == [] and asked == [1000.0]
    now[0] += 1
    assert ocr.available() == [] and len(asked) == 2
    now[0] += ocr.RETRY
    assert ocr.available() == ["ko"] == ocr.available() and len(asked) == 3


def test_screenshots_read_without_the_engine_are_read_again_once_it_is_ready(tmp_path, monkeypatch):
    """준비하지 못한 동안의 스크린샷은 그림으로는 바로 찾아지고, 인식기가 준비된 뒤의 색인이 글자를 채운다. 그때까지는 다시 읽지 않는다."""
    root, ready = screenshots(tmp_path, 3), []

    def engines():
        if not ready:
            raise ocr.NotReady
        return {"ko": object()}

    monkeypatch.setattr(ocr, "_load_engines", engines)
    reading(monkeypatch)
    first = Slow(seconds=0)
    assert set(index(tmp_path, root, first)[1].values()) == {"done"} and len(first.asked) == 3
    assert {text for text, _ in written(tmp_path).values()} == {None}
    assert all(info["ocr"] == indexer.OCR_NOT_READY and "ocr_chars" not in info for _, info in written(tmp_path).values())
    idle = Slow(seconds=0)
    index(tmp_path, root, idle)
    assert idle.asked == []
    ready.append(1)
    index(tmp_path, root, Slow(seconds=0))
    assert all(text == "STATION" and info["ocr_chars"] == "7" and "ocr" not in info for text, info in written(tmp_path).values())
    index(tmp_path, root, idle)
    assert idle.asked == []


def test_a_picture_the_engine_fails_on_is_marked_and_not_read_over_and_over(tmp_path, monkeypatch):
    root = screenshots(tmp_path, 2)
    monkeypatch.setattr(ocr, "_load_engines", lambda: {"ko": object()})
    reading(monkeypatch, lambda png: 1 / 0)
    assert set(index(tmp_path, root, Slow(seconds=0))[1].values()) == {"done"}
    assert all(info["ocr"] == indexer.OCR_FAILED and text is None for text, info in written(tmp_path).values())
    again = Slow(seconds=0)
    index(tmp_path, root, again)
    assert again.asked == []


def test_scanned_pages_read_without_the_engine_are_read_again(tmp_path, monkeypatch):
    root, ready = tmp_path / "chosen", []
    root.mkdir()
    pages = [Image.new("RGB", (620, 877), (200 + n, 220, 240)) for n in range(indexer.PDF_STEP + 25)]
    pages[0].save(root / "scan.pdf", save_all=True, append_images=pages[1:])

    def engines():
        if not ready:
            raise ocr.NotReady
        return {"ko": object()}

    monkeypatch.setattr(ocr, "_load_engines", engines)
    reading(monkeypatch)
    with IndexStore(tmp_path / "index.sqlite") as store:
        for count in (0, len(pages)):
            Indexer(store, FakeEmbedder()).sync([root])
            assert states(store) == {"scan.pdf": "done"}
            info = json.loads(store.db.execute("SELECT info FROM files").fetchone()[0])
            assert info.get("ocr") == (None if ready else indexer.OCR_NOT_READY)
            assert store.db.execute("SELECT count(*) FROM segments WHERE excerpt LIKE '%STATION%'").fetchone()[0] == count
            ready.append(1)


FORMATS = """
import io, sys
sys.path.insert(0, {src!r})
from PIL import Image
from noseout import extractors
picture = io.BytesIO()
Image.new("RGB", (600, 500), "red").save(picture, "WEBP")
known = dict(Image.OPEN)
class Names(list):
    def copy(self):
        for name, how in known.items():       # 이 순간 다른 스레드가 형식을 모두 불러왔다
            if name not in self:
                self.append(name)
                Image.OPEN[name] = how
        Image._initialized = 2
        return list(self)
Image.ID = Names(name for name in Image.ID if name != "WEBP")
del Image.OPEN["WEBP"]
Image._initialized = 0
real = Image.init
def init():
    if Image._initialized < 2:
        Image.ID.copy()
    return real()
Image.init = init
assert extractors.decoded(picture)[0].width == 600
"""


def test_a_picture_opened_while_formats_are_being_loaded_is_still_read():
    """Pillow는 아는 형식을 모두 시험해 본 뒤, 그 목록을 적어 두고 나머지를 불러온다. 그 사이에 등록된 형식은 시험해 보지 않는다."""
    subprocess.run([sys.executable, "-c", FORMATS.format(src=SRC)], check=True, timeout=60)
