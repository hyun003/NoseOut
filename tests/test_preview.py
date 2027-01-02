"""검색 창 하나가 넓어지는 동작과 미리보기: 고르기·닫기, 시간 막대, 재생, 사진·PDF·글, 파일 놓기. 시험 파일은 모두 여기서 만든다."""

import math
import os
import struct
import subprocess
import sys
import threading
import wave
from dataclasses import dataclass, field
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPalette, QTextCursor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, extractors, loading, look, media, preview, results, rules, start  # noqa: E402
from noseout.results import INDEX, MORE, ROW  # noqa: E402
from noseout.searcher import Moment, shown_at  # noqa: E402
from test_ui import press, qt, wait_for  # noqa: E402,F401


@dataclass
class Found:
    path: str
    kind: str
    segment: str = "name"
    loc: float | None = None
    excerpt: str | None = None
    score: float = 1.0
    moments: list = field(default_factory=list)
    info: dict = field(default_factory=dict)
    body: str | None = None


def found_name(path: str, kind: str = "other", **more):
    hit = Found(path, kind)
    for key, value in {"source": "name", "status": None, "is_dir": False, "size": 0, "mtime": 0.0, **more}.items():
        setattr(hit, key, value)
    return hit


@pytest.fixture
def window(qt):  # noqa: F811
    window = app.SearchWindow()
    window.engine_is_ready("준비됨")
    window.setGeometry(20, 60, 560, 460)
    window.show()
    yield window
    window.close()
    window.shutdown()


def show(window, hits, text: str = "얼룩말") -> int:
    window.box.setText(text)
    window.debounce.stop()
    window._send()
    window.show_results(window.request, text, hits)
    return window.request


def texts(count: int, folder: str = "d") -> list[Found]:
    return [Found(os.path.join(folder, f"{i}.txt"), "doc", "chunk", 1.0, f"«얼룩말» {i}", body=f"초원의 얼룩말 {i}") for i in range(count)]


def picture(path: Path, color: str, size=(80, 60)) -> str:
    Image.new("RGB", size, color).save(path)
    return str(path)


def tone(path: Path, seconds: float = 4.0) -> str:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 5))) for i in range(int(8000 * seconds))))
    return str(path)


def film(path: Path, seconds: int = 12) -> str:
    tool = media.find("ffmpeg")
    if tool is None:
        pytest.skip("ffmpeg가 없다")
    done = subprocess.run([tool, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=10:d={seconds}", "-c:v", "mpeg4", "-q:v", "3",
                           "-pix_fmt", "yuv420p", str(path)], capture_output=True)
    if done.returncode:
        pytest.skip("이 ffmpeg로는 시험 영상을 만들 수 없다")
    return str(path)


def pdf(path: Path, pages: list[str]) -> str:
    """글자가 든 가장 작은 PDF."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {len(pages)} /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] >>",
               "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for i, text in enumerate(pages):
        stream = f"BT /F1 24 Tf 40 200 Td ({text}) Tj ET"
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 400] /Contents {5 + 2 * i} 0 R "
                       "/Resources << /Font << /F1 3 0 R >> >> >>")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
    out, places = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode()
    table = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{at:010d} 00000 n \n".encode() for at in places)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{table}\n%%EOF\n".encode()
    path.write_bytes(out)
    return str(path)


def same_color(a, b: str, off: int = 12) -> bool:
    a, b = QColor(a), QColor(b)
    return all(abs(x - y) <= off for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))


# 창 하나가 넓어지고 작아진다


def test_results_alone_do_not_widen_the_window(window, monkeypatch):
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda *a: opened.append(a[0]))
    hits = texts(3)
    show(window, hits)
    assert not window.expanded and window.width() == 560 and window.preview.isHidden()
    assert window.current_hit() is hits[0] and not window.touched
    press(window.box, Qt.Key.Key_Return)                     # Enter는 고르지 않아도 첫 결과를 연다
    assert opened == [hits[0].path] and not window.expanded


def test_down_opens_the_preview_and_escape_returns(window):
    hits = texts(30)
    show(window, hits)
    for expected in (0, 1, 2):
        press(window.box, Qt.Key.Key_Down)
        assert window.current_hit() is hits[expected] and window.expanded and not window.preview.isHidden()
        assert window.preview.text.toPlainText() == hits[expected].body
    assert window.width() >= 700
    window.list.verticalScrollBar().setValue(80)
    window.escape()
    assert not window.expanded and window.preview.isHidden() and window.isVisible()
    assert [window.x_y(), window.width(), window.height()] == [(20, 60), 560, 460]
    assert window.box.text() == "얼룩말" and window.current_hit() is hits[2] and window.list.verticalScrollBar().value() == 80
    press(window.box, Qt.Key.Key_Down)                       # 고른 줄에서 이어 간다
    assert window.current_hit() is hits[3] and window.expanded
    window.escape()
    window.escape()
    assert not window.isVisible()


def test_click_opens_the_preview(window):
    hits = texts(4)
    show(window, hits)
    at = window.list.visualItemRect(window.items[2]).center()
    QTest.mouseClick(window.list.viewport(), Qt.MouseButton.LeftButton, pos=at)
    assert window.expanded and window.preview.hit is hits[2]


def test_list_keys_move_like_the_search_box(window):
    hits = texts(4)
    show(window, hits)
    window.list.setFocus()
    press(window.list, Qt.Key.Key_Down)
    press(window.list, Qt.Key.Key_Down)
    assert window.current_hit() is hits[1] and window.preview.hit is hits[1]
    press(window.list, Qt.Key.Key_End)
    assert window.preview.hit is hits[3]


def test_wide_window_stays_on_the_screen(window):
    left, top, width, height = app.screen_rects()[0]
    window.setGeometry(left + width - 560, top + height - 460, 560, 460)
    home = window.x_y()
    show(window, texts(2))
    window.move_selection(1)
    g = window.geometry()
    assert g.x() >= left and g.y() >= top and g.right() < left + width and g.bottom() < top + height
    window.escape()
    assert window.x_y() == home                              # 옮기지 않았으면 원래 자리로


def test_new_search_keeps_the_width_and_empties_the_preview(window):
    show(window, texts(2))
    window.move_selection(1)
    fresh = texts(3, "e")
    show(window, fresh, "사자")
    assert window.expanded and window.preview.hit is None and not window.touched and window.preview.path.isHidden()
    press(window.box, Qt.Key.Key_Down)
    assert window.preview.hit is fresh[0]


def test_late_results_keep_the_chosen_row_and_its_preview(window):
    hits = texts(3)
    request = show(window, hits)
    window.move_selection(1)
    window.move_selection(1)
    window.show_name_results(request, "얼룩말", [found_name(os.path.join("d", "얼룩말.zip"))])
    assert window.current_hit() is hits[1] and window.preview.hit is hits[1] and window.touched
    window.show_results(request, "얼룩말", [hits[0]])          # 고른 파일이 결과에서 빠졌다
    assert window.preview.hit is None and not window.touched


def answer(window, which: str, hits: list) -> None:
    """이름이나 내용 검색의 답 하나가 왔다."""
    (window.show_name_results if which == "이름" else window.show_results)(window.request, "얼룩말", hits)


@pytest.fixture(params=["list", "grid"])
def found_both(window, request):
    """이름으로 6개, 내용으로 30개를 찾은 창. (창, 이름 결과, 내용 결과, 보고 있는 목록)"""
    window.set_view(request.param)
    names = [found_name(os.path.join("d", f"얼룩말 {i}.zip")) for i in range(6)]
    contents = texts(30)
    show(window, contents)
    answer(window, "이름", names)
    return window, names, contents, window.list if request.param == "list" else window.grid


def choose(window, path: str) -> None:
    window._select(next(i for i, hit in enumerate(window.hits) if hit.path == path))
    window.pick()


@pytest.mark.parametrize("order", [("이름", "내용"), ("내용", "이름")])
@pytest.mark.parametrize("chosen", ["이름", "내용"])
def test_the_same_search_again_keeps_the_chosen_row_in_any_order(found_both, chosen, order):
    """분석이 끝나면 같은 검색을 다시 보낸다. 어느 답이 먼저 와도 고른 줄, 미리보기, 스크롤이 그대로다."""
    window, names, contents, view = found_both
    path = names[3].path if chosen == "이름" else contents[20].path
    choose(window, path)
    at = view.verticalScrollBar().value()
    assert chosen == "이름" or at > 0
    window.engine_is_ready("찾을 수 있는 파일 36개")
    for which in order:
        answer(window, which, [found_name(hit.path) for hit in names] if which == "이름" else texts(30))
        assert window.touched and window.current_hit().path == path and window.preview.hit.path == path
        assert view.verticalScrollBar().value() == at and len(window.hits) == 36


@pytest.mark.parametrize("order", [("이름", "내용"), ("내용", "이름")])
def test_a_row_is_let_go_only_when_both_answers_lack_it(found_both, order):
    window, names, contents, _view = found_both
    answers = {"이름": names[:3], "내용": contents[:5]}
    choose(window, names[4].path)
    window.engine_is_ready("찾을 수 있는 파일 36개")
    answer(window, order[0], answers[order[0]])
    assert window.current_hit() is names[4] and window.preview.hit is names[4]      # 나머지 답에 있을 수 있다
    answer(window, order[1], answers[order[1]])
    assert window.preview.hit is None and not window.touched and window.current_hit() is names[0] and len(window.hits) == 8


@pytest.mark.parametrize("order", [("이름", "내용"), ("내용", "이름")])
def test_a_file_found_by_name_stays_chosen_when_its_content_is_found(found_both, order):
    """고른 파일이 이름 칸에서 내용 칸으로 옮겨 간다: 새로 찾은 내용을 보여 준다."""
    window, names, contents, _view = found_both
    choose(window, names[5].path)
    read = Found(names[5].path, "doc", "chunk", 1.0, "«얼룩말»이", body="이제 읽은 얼룩말")
    window.engine_is_ready("찾을 수 있는 파일 37개")
    for which in order:
        answer(window, which, names if which == "이름" else [*contents, read])
        assert window.current_hit().path == read.path
    assert window.preview.hit is read and window.preview.text.toPlainText() == "이제 읽은 얼룩말"


def test_a_chosen_name_is_not_folded_away_by_content(window):
    """내용 결과가 오면 이름 결과는 8개만 보인다. 그 뒤의 것을 골라 두었으면 접지 않는다."""
    names = [found_name(os.path.join("d", f"얼룩말 {i:02}.zip")) for i in range(12)]
    window.box.setText("얼룩말")
    window.debounce.stop()
    window._send()
    answer(window, "이름", names)
    choose(window, names[10].path)
    answer(window, "내용", texts(3))
    assert window.current_hit() is names[10] and window.preview.hit is names[10] and len(window.hits) == 15
    window.engine_is_ready("찾을 수 있는 파일 15개")       # 펼친 것도 다시 접지 않는다
    answer(window, "내용", texts(3))
    answer(window, "이름", names)
    assert window.current_hit() is names[10] and len(window.hits) == 15


def test_more_row_stays_current_when_the_same_search_comes_again(window):
    names = [found_name(os.path.join("d", f"얼룩말 {i:02}.zip")) for i in range(12)]
    show(window, texts(3))
    answer(window, "이름", names)
    window.list.setCurrentItem(window.nav[app.NAME_PREVIEW])
    window.pick()
    window.engine_is_ready("찾을 수 있는 파일 15개")
    for which in ("내용", "이름"):
        answer(window, which, names if which == "이름" else texts(3))
        assert window.list.currentItem().data(INDEX) == MORE
    window.list.verticalScrollBar().setValue(60)
    window.open_selected()                                  # 펼치면 처음부터 보인다
    assert len(window.hits) == 15 and window.list.verticalScrollBar().value() == 0


def test_scroll_stays_without_choosing_but_a_new_search_starts_at_the_top(found_both):
    window, names, contents, view = found_both
    bar = view.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    at = bar.value()
    window.engine_is_ready("찾을 수 있는 파일 36개")
    answer(window, "내용", contents)
    answer(window, "이름", names)
    assert at > 0 and bar.value() == at and not window.touched
    window.box.setText("사자")
    window.debounce.stop()
    window._send()
    window.show_results(window.request, "사자", contents)
    assert bar.value() == 0


def test_a_failed_search_again_keeps_what_was_chosen(found_both):
    """다시 찾다가 실패한 것은 결과에서 빠진 것이 아니다."""
    window, names, contents, _view = found_both
    choose(window, contents[2].path)
    window.engine_is_ready("찾을 수 있는 파일 36개")
    window.show_error(window.request, "검색 엔진과 연결이 끊겼습니다.")
    answer(window, "이름", names)
    assert window.current_hit() is contents[2] and window.preview.hit is contents[2]


def test_enter_means_the_first_result_until_one_is_chosen(window):
    """이름 결과가 먼저 오고 내용 결과가 그 위에 끼어들어도, 고르기 전에는 첫 줄이 Enter로 열리는 줄이다."""
    hits = texts(3)
    window.box.setText("얼룩말")
    window.debounce.stop()
    window._send()
    window.show_name_results(window.request, "얼룩말", [found_name(hits[1].path, "doc")])
    assert window.current_hit().path == hits[1].path
    window.show_results(window.request, "얼룩말", hits)
    assert window.current_hit() is hits[0] and not window.touched


def test_progress_line_is_shown_only_when_something_is_left(window):
    window.jobs.show_doing(start.Doing())
    assert window.jobs.isHidden()
    window.jobs.show_doing(start.Doing("3개 중 1개를 읽었습니다", "pause"))
    assert not window.jobs.isHidden() and window.jobs.text.text() == "3개 중 1개를 읽었습니다" and window.jobs.button.text() == "잠시 멈춤"
    window.jobs.show_doing(start.Doing("파일 이름을 모으는 중입니다"))
    assert window.jobs.button.isHidden()


def test_hiding_lets_go_and_next_time_is_small(window):
    show(window, texts(2))
    window.move_selection(1)
    QApplication.processEvents()
    window.hide()
    assert not window.expanded and window.preview.hit is None
    window.show()
    assert window.width() == 560 and window.box.text() == "얼룩말"


def test_more_row_does_not_open_a_preview(window):
    window.box.setText("a")
    window.debounce.stop()
    window._send()
    window.show_name_results(window.request, "a", [found_name(os.path.join("d", f"a{i}.zip")) for i in range(12)])
    window.show_results(window.request, "a", texts(1))
    row = next(i for i in range(window.list.count()) if window.list.item(i).data(INDEX) == MORE)
    window.list.scrollToItem(window.list.item(row))
    QTest.mouseClick(window.list.viewport(), Qt.MouseButton.LeftButton, pos=window.list.visualItemRect(window.list.item(row)).center())
    assert window.preview.hit is None
    window.open_selected()
    assert len(window.items) == 13


def test_old_default_sizes_become_the_new_ones(window):
    window.geometries = {"small": [30, 70, 820, 540], "large": [30, 70, 1180, 760]}
    window.apply_geometry()
    assert (window.width(), window.height()) == app.SMALL_SIZE and window.geometries["large"][2:] == list(app.LARGE_SIZE)
    window.geometries = {"small": [30, 70, 700, 500], "large": []}
    window.apply_geometry()
    assert (window.width(), window.height()) == (700, 500)       # 사용자가 정한 크기는 그대로


# 읽기: 화면을 막지 않고, 마지막에 고른 것만


FIRST_USE = """
import sys, threading
import PySide6.QtCore as core, PySide6.QtGui as gui
from noseout import loading

folder, size, answers = sys.argv[1], core.QSize(60, 60), []


class Tool:                                    # ffmpeg 대신: 영상의 장면으로 그림 파일을 준다
    def __init__(self, *_, **__):
        self.process, self.stdout = self, open(folder + "/a.jpg", "rb")
    def __enter__(self):
        return self
    def __exit__(self, *_):
        self.stdout.close()
    def finish(self):
        pass


class Frame:
    def toImage(self):
        return gui.QImage(200, 100, gui.QImage.Format.Format_RGB32)


def read(*jobs):
    loader = loading.Loader()
    loader.ready.connect(lambda answer: answers.append((answer.job.what, answer.problem)), core.Qt.ConnectionType.DirectConnection)
    for what, name in jobs:
        loader.load(loading.Job(1, what, folder + "/" + name, size, words=["zebra"]))


def frames():
    reader = loading.FrameReader()
    reader.ready.connect(lambda number, image: answers.append(("frame", image.isNull() or None)), core.Qt.ConnectionType.DirectConnection)
    reader._next = (0, Frame(), size)
    reader._read()


def together(*work):
    gate = threading.Barrier(len(work))
    threads = [threading.Thread(target=lambda run=run: (gate.wait(), run())) for run in work]
    [thread.start() for thread in threads]
    [thread.join() for thread in threads]


loading.media.find, loading.media._Tool = (lambda name: name), Tool
"""
EVERYTHING = ("picture", "a.jpg"), ("picture", "turned.jpg"), ("picture", "a.webp"), ("pdf", "a.pdf"), ("still", "a.jpg")


def first_use(tmp_path, work: str) -> subprocess.CompletedProcess:
    """형식을 아직 쓰지 않은 새 프로세스에서 돌린다. 죽는 것도 여기서는 결과다."""
    image = Image.new("RGB", (300, 200), "red")
    turned = Image.Exif()
    turned[0x112] = 6
    image.save(tmp_path / "a.jpg")
    image.save(tmp_path / "turned.jpg", exif=turned)
    image.save(tmp_path / "a.webp")
    pdf(tmp_path / "a.pdf", ["zebra"])
    return subprocess.run([sys.executable, "-c", FIRST_USE + work, str(tmp_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
                          env={**os.environ, "PYTHONPATH": str(Path(loading.__file__).parents[1]), "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"})


def test_two_threads_may_read_their_first_picture_together(tmp_path):
    """PySide 6.12.0은 형식을 처음 쓸 때 만들고, 두 스레드가 함께 만들면 프로세스가 죽는다. 스레드를 자주 바꿔 매번 겹치게 한다."""
    for _ in range(3):
        run = first_use(tmp_path, f"sys.setswitchinterval(1e-6)\njobs = {EVERYTHING}\ntogether(lambda: read(*jobs), lambda: read(*jobs))\nprint(len(answers), [a for a in answers if a[1]])")
        assert run.returncode == 0 and run.stdout.split() == [str(2 * len(EVERYTHING)), "[]"], f"{run.returncode & 0xFFFFFFFF:#x} {run.stdout} {run.stderr[-2000:]}"


def test_reading_threads_find_every_qt_type_ready_made(tmp_path):
    """미리보기 스레드에서 처음 만들어지는 형식이 있으면 loading.MADE_EARLY에 더한다."""
    run = first_use(tmp_path, f"""before = [set(vars(module)) for module in (core, gui)]
together(lambda: (read(*{EVERYTHING}), frames()))
print(len(answers), [a for a in answers if a[1]], [sorted(set(vars(module)) - old) for module, old in zip((core, gui), before)])""")
    assert run.stdout.strip() == f"{len(EVERYTHING) + 1} [] [[], []]", run.stdout + run.stderr[-2000:]


def test_fast_moves_show_only_the_last_picture(window, tmp_path, monkeypatch):
    hits = [Found(picture(tmp_path / f"{i}.png", color), "image", "image") for i, color in enumerate(("red", "green", "blue"))]
    show(window, hits)
    read, threads, real = [], set(), loading.picture
    gate = threading.Event()

    def slow(path, size):
        threads.add(threading.get_ident())
        read.append(Path(path).name)
        gate.wait(5)
        return real(path, size)

    window.move_selection(1)
    assert wait_for(lambda: window.preview.stack.currentWidget() is window.preview.area, 10)
    assert wait_for(lambda: len(window._thumbs) == 3, 10)
    monkeypatch.setattr(loading, "picture", slow)
    window.move_selection(1)
    assert wait_for(lambda: read == ["1.png"], 10)            # 둘째를 읽는 중에
    window.move_selection(1)                                  # 셋째를 고른다: 창은 기다리지 않는다
    press(window.box, Qt.Key.Key_End)
    window.box.insert(" ")
    window.debounce.stop()
    assert window.current_hit() is hits[2] and window.box.text() == "얼룩말 "
    gate.set()
    assert wait_for(lambda: not window.preview.area.picture.image.isNull(), 10)
    image = window.preview.area.picture.image.toImage()
    assert same_color(image.pixelColor(5, 5), "blue") and threading.get_ident() not in threads


def test_holding_a_key_does_not_open_every_file(window, tmp_path, monkeypatch):
    hits = [Found(picture(tmp_path / f"{i}.png", "red"), "image", "image") for i in range(6)]
    show(window, hits)
    assert wait_for(lambda: len(window._thumbs) >= 5, 10)
    read, real = [], loading.picture
    monkeypatch.setattr(loading, "picture", lambda path, size: read.append(Path(path).name) or real(path, size))
    monkeypatch.setattr(window, "_ask_thumbs", lambda: None)
    window._thumb_timer.stop()
    window.preview.settle.setInterval(300)
    for _ in range(6):
        window.move_selection(1)
    assert wait_for(lambda: window.preview.stack.currentWidget() is window.preview.area, 10)
    assert read == ["5.png"]


def test_cloud_only_files_are_not_opened(window, tmp_path, monkeypatch):
    monkeypatch.setattr(rules, "is_placeholder", lambda st: True)
    for name in ("picture", "pdf_page", "video_still"):
        monkeypatch.setattr(loading, name, lambda *a, _n=name: pytest.fail(f"{_n}이 클라우드 파일을 열었다"))
    window.preview.media.open = lambda *a: pytest.fail("재생기가 클라우드 파일을 열었다")
    hits = [Found(picture(tmp_path / "a.png", "red"), "image", "image"), Found(pdf(tmp_path / "b.pdf", ["zebra"]), "pdf", "page", 1.0),
            Found(tone(tmp_path / "c.wav", 1), "audio", "audio", 0.0, moments=[Moment(0, 1, "audio")])]
    show(window, hits)
    for hit in hits:
        window.move_selection(1)
        assert window.preview.hit is hit
        assert wait_for(lambda: window.preview.message.text() == loading.CLOUD, 5)
        assert not window.preview.open_button.isHidden()


def test_missing_and_broken_files_say_why(window, tmp_path, monkeypatch):
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not a picture")
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"not a pdf")
    hits = [Found(str(tmp_path / "gone.png"), "image", "image"), Found(str(broken), "image", "image"), Found(str(bad_pdf), "pdf", "page", 2.0)]
    show(window, hits)
    for word in ("더 이상 없습니다", "읽을 수 없습니다", "이 PDF를 읽을 수 없습니다"):
        window.move_selection(1)
        assert wait_for(lambda: word in window.preview.message.text(), 5), word
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda *a: opened.append(a))
    window.preview.open_button.click()
    assert opened == [(str(bad_pdf), 2, None)]


def test_name_only_hits_do_not_read_pictures_by_themselves(window, tmp_path):
    """이름으로만 찾은 그림은 분석 범위 밖의 파일일 수 있다: 목록에서는 저절로 열지 않는다."""
    path = picture(tmp_path / "a.png", "red")
    assert app.thumb_key(found_name(path, "image"), grid=False) is None
    assert app.thumb_key(found_name(path, "image"), grid=True) == (path, 0.0)
    assert app.thumb_key(Found(path, "image", "image"), grid=False) == (path, 0.0)
    show(window, [])
    window.show_name_results(window.request, "a", [found_name(path, "image")])
    window._ask_thumbs()
    assert not window._thumbs_asked


def test_thumbnail_of_a_video_is_its_first_moment(window, tmp_path):
    path = film(tmp_path / "v.mp4")
    hit = Found(path, "video", "frame", 3.0, moments=[Moment(3, 6, "frame"), Moment(9, 12, "frame")], info={"duration": "12"})
    assert app.thumb_key(hit) == (path, 4.5)
    show(window, [hit])
    assert wait_for(lambda: window.items[0].data(ROW).thumb is not None, 15)
    assert not window.items[0].data(ROW).thumb.isNull()


# 사진, PDF, 글


def test_turned_photo_is_shown_upright(qt, tmp_path):  # noqa: F811
    path = tmp_path / "turned.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (400, 200), "red").save(path, exif=exif)
    assert loading.picture(str(path), QSize(100, 100)).size() == QSize(50, 100)
    assert loading.picture(str(path), QSize(1000, 1000)).size() == QSize(200, 400)       # 작은 사진은 키우지 않는다


def test_pdf_shows_the_found_page_with_the_words_marked(window, tmp_path):
    path = pdf(tmp_path / "a.pdf", ["first page", "striped zebra herd", "third page"])
    show(window, [Found(path, "pdf", "page", 2.0, "striped «zebra» herd")], "zebra")
    window.move_selection(1)
    assert wait_for(lambda: window.preview.stack.currentWidget() is window.preview.area, 10)
    assert window.preview.path.toPlainText() == path and window.preview.place.text() == "3쪽 중 2쪽"
    image = window.preview.area.picture.image.toImage()
    yellow = sum(same_color(image.pixel(x, y), look.LIGHT.found, 3) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3))
    assert yellow > 20
    plain, pages, at = loading.pdf_page(path, 1, 400, ["zebra"], look.LIGHT.found)
    assert pages == 3 and at is None
    os.rename(path, tmp_path / "b.pdf")                       # 읽자마자 닫는다


def test_pdfium_is_used_by_one_thread_at_a_time(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["one"])
    done = threading.Event()
    with extractors.PDFIUM:
        worker = threading.Thread(target=lambda: (loading.pdf_page(path, 1, 200, [], "#F4CE14"), done.set()))
        worker.start()
        assert not done.wait(0.3)
    assert done.wait(10)
    worker.join()


def test_text_and_code_mark_the_words(window):
    note = Found(os.path.join("d", "a.md"), "doc", "chunk", 3.0, "🦓 «얼룩말»", body="🦓 머리말\n초원의 얼룩말은 줄무늬")
    code = Found(os.path.join("d", "a.py"), "code", "lines", 10.0, "", body="import re\ndef zebra_count(10):\n    return 1")
    code.focus, code.context = 11, [(11, "def zebra_count(10):")]
    show(window, [note, code])
    window.move_selection(1)

    def marked(view):
        out = []
        for selection in view.extraSelections():
            cursor = QTextCursor(selection.cursor)
            out.append(cursor.selectedText())
            assert same_color(selection.format.background().color(), look.LIGHT.found, 0) or window.colors is not look.LIGHT
        return out

    assert marked(window.preview.text) == ["얼룩말"]            # 그림 문자 뒤에서도 자리가 맞는다
    assert window.preview.path.toPlainText() == note.path and window.preview.place.text() == "3번째 부분"
    window.preview.show_hit(code, ["10", "zebra"])
    assert window.preview.place.isHidden()
    lines = window.preview.code.toPlainText().split("\n")
    assert [line[:6] for line in lines] == ["    10", ">   11", "    12"]
    assert marked(window.preview.code) == ["zebra", "10"]      # 줄 번호 10은 표시하지 않는다


@pytest.mark.parametrize("width", [300, 560, 960])
def test_a_long_path_does_not_hide_the_place_or_the_reason(window, width):
    """경로는 네 줄까지만 보인다. 어디인지와 일부만 읽은 까닭은 경로가 길어도, 창이 좁아도 모두 보인다."""
    long = "C:\\" + "\\".join(["연간 사업계획서 및 지역별 신청현황 자료모음집"] * 20)
    reason = "복사와 편집을 막은 배포용 문서라 문서에 함께 저장된 미리보기 글(앞부분)만 읽었습니다."
    hits = [Found(long + ".hwp", "doc", "chunk", 3.0, body="초원의 얼룩말", info={"note": reason}),
            Found(long + ".hwpx", "doc", "chunk", 1.0, body="초원의 얼룩말", info={"note": reason}),
            Found(long + ".ipynb", "code", "cells", 4.0, body="얼룩말 = 1"),
            Found(long + ".pdf", "pdf", "page", 2.0, info={"pages": "3"})]
    show(window, hits)
    for hit, text in zip(hits, [f"3번째 부분\n{reason}", reason, "4번째 셀", "3쪽 중 2쪽"]):
        window.move_selection(1)
        window.resize(width, 460)
        QTest.qWait(20)
        view = window.preview
        assert view.path.toPlainText() == hit.path and view.path.document().size().height() > 4
        assert view.place.text() == text and view.place.isVisible()
        assert view.place.height() >= view.place.heightForWidth(view.place.width()) and view.rect().contains(view.place.geometry())


def test_folder_and_other_files_show_what_is_known(window):
    window.box.setText("a")
    window.debounce.stop()
    window._send()
    window.show_name_results(window.request, "a", [found_name(os.path.join("d", "a.zip"), size=2048, mtime=1_700_000_000.0),
                                                   found_name(os.path.join("d", "a"), "folder", is_dir=True)])
    window.move_selection(1)
    assert "파일 이름이 일치" in window.preview.message.text() and "크기" in window.preview.message.text()
    window.move_selection(1)
    assert window.preview.message.text().startswith("폴더 이름이 일치")
    assert window.preview.path.toPlainText() == os.path.join("d", "a")


# 시간 막대


def bar_with(moments, duration, width=400):
    bar = preview.TimeBar()
    bar.resize(width, bar.height())
    bar.show_moments(moments, duration)
    bar.grab()                                                # 시각의 자리는 그릴 때 정해진다
    return bar


def test_strip_draws_ranges_and_keeps_short_ones_visible():
    moments = [Moment(0, 3, "frame"), Moment(1800, 1830, "audio"), Moment(3599, 3600, "frame")]
    assert results.spans(moments, 3600, 400) == [(0, 4), (200, 204), (396, 400)]
    assert results.spans([Moment(10, 40, "audio")], 100, 200) == [(20, 80)]
    assert results.spans([Moment(5, 9, "frame")], 0, 100) == [(56, 100)]       # 길이를 모르면 마지막 순간까지


def test_found_word_stays_visible_in_a_narrow_line(qt):  # noqa: F811
    metrics = QFontMetrics(look.font())
    text = "초원에서 무리를 지어 사는 동물 가운데 얼룩말은 줄무늬가 있다"
    marks = results.find_words(text, ["얼룩말"])
    assert results.bring_in(text, marks, metrics, metrics, 2000) == (text, marks)
    for width in (metrics.horizontalAdvance("…얼룩말…") + 4, 90, 140, 200):
        shown, [(start, size)] = results.bring_in(text, marks, metrics, metrics, width)
        assert shown[start: start + size] == "얼룩말"
        assert "얼룩말" in metrics.elidedText(shown, Qt.TextElideMode.ElideRight, width)


def test_labels_are_ranges_for_sound_and_do_not_overlap(qt):  # noqa: F811
    assert preview.moment_label(Moment(3, 6, "frame"), 60) == "0:04"
    assert preview.moment_label(Moment(30, 60, "audio"), 50) == "0:30~0:50"    # 소리는 30초 창보다 자세히 적지 않는다
    bar = bar_with([Moment(3 * i, 3 * i + 3, "frame") for i in range(0, 60, 2)], 180)
    rects = [rect for rect, _ in bar._labels]
    assert 2 < len(rects) < 30
    assert not any(a.intersects(b) for i, a in enumerate(rects) for b in rects[i + 1:])
    assert all(rect.left() >= 0 and rect.right() <= bar.width() for rect in rects)


def test_clicking_a_mark_goes_to_that_moment(qt):  # noqa: F811
    moments = [Moment(30, 33, "frame"), Moment(90, 93, "frame")]
    bar = bar_with(moments, 120)
    went = []
    bar.seek.connect(went.append)
    left, right = results.spans(moments, 120, 400)[1]
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint((left + right) // 2, 10))
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar._labels[0][0].center())
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(200, 10))
    assert went[0] == shown_at(moments[1], 120) == 91.5
    assert went[1] == shown_at(moments[bar._labels[0][1]], 120)
    assert went[2] == pytest.approx(60, abs=0.5)


def test_next_and_previous_moment(qt):  # noqa: F811
    bar = bar_with([Moment(30, 33, "frame"), Moment(90, 93, "frame"), Moment(60, 90, "audio")], 120)
    assert bar.next_from(1) == 31.5
    bar.set_position(31.5)
    assert bar.current() == 0 and bar.next_from(1) == 60 and bar.next_from(-1) == 31.5
    bar.set_position(61.5)
    assert bar.next_from(1) == 91.5 and bar.next_from(-1) == 60
    bar.set_position(91.5)
    assert bar.next_from(1) is None
    steps = []
    bar.step.connect(steps.append)
    press(bar, Qt.Key.Key_Right)
    press(bar, Qt.Key.Key_Left)
    assert steps == [1, -1]


# 재생: 멈춘 채 첫 순간에서 시작하고, 닫으면 파일을 놓는다


def position(window) -> float:
    return window.preview.media.player.position() / 1000


def test_sound_starts_paused_at_the_first_moment_and_lets_go(window, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer

    path = tone(tmp_path / "녹음 1.wav", 6)
    hit = Found(path, "audio", "audio", 4.0, moments=[Moment(2, 3, "audio"), Moment(4, 6, "audio")], info={"duration": "6"})
    show(window, [hit])
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 2) < 0.2, 10)
    assert view.player.playbackState() == QMediaPlayer.PlaybackState.PausedState and not view.play_button.playing
    assert view.screen.isHidden() and view.time.text() == "0:02 / 0:06"
    window.preview.media.step(1)
    assert wait_for(lambda: abs(position(window) - 4) < 0.2, 5)
    view.bar.seek.emit(5.0)
    assert wait_for(lambda: abs(position(window) - 5) < 0.2, 5)
    window.show_name_results(window.request, "얼룩말", [])      # 다시 그려도 보던 자리는 그대로
    assert abs(position(window) - 5) < 0.2
    window.escape()
    assert view.player.source().isEmpty() and not view.path
    renamed = tmp_path / "바꾼 이름.wav"
    os.rename(path, renamed)
    renamed.unlink()


@pytest.mark.parametrize("order", [("이름", "내용"), ("내용", "이름")])
def test_playing_goes_on_when_the_file_is_found_by_content_too(window, tmp_path, monkeypatch, order):
    """이름으로 찾아 듣던 녹음의 분석이 끝났다: 재생과 재생 위치는 그대로, 시간 막대에 나온 순간과 문장이 생긴다."""
    from PySide6.QtMultimedia import QMediaPlayer

    path = tone(tmp_path / "얼룩말.wav", 20)
    names = [found_name(path, "audio")]
    window.box.setText("얼룩말")
    window.debounce.stop()
    window._send()
    answer(window, "이름", names)
    answer(window, "내용", texts(3))
    choose(window, path)
    view = window.preview.media
    assert wait_for(lambda: view._ready, 10)
    view.sound.setVolume(0)
    view.go(5.0)
    view.toggle()
    assert wait_for(lambda: position(window) > 5.2, 10)
    opened, moved = [], []
    monkeypatch.setattr(view, "open", lambda *a: opened.append(a))
    monkeypatch.setattr(view, "go", moved.append)  # 재생 위치를 옮기는 길은 이것뿐이다
    heard = Found(path, "audio", "speech", 12.0, "«얼룩말»이 온다", moments=[Moment(12, 14, "speech")], info={"duration": "20"})
    window.engine_is_ready("찾을 수 있는 파일 4개")
    for which in order:
        before = position(window)
        answer(window, which, names if which == "이름" else [*texts(3), heard])
        assert view.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        assert window.current_hit().path == path and position(window) >= before - 0.1
    assert wait_for(lambda: [m.start for m in view.bar.moments] == [12], 10)
    assert view.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
    # 느린 PC에서는 여기까지 오는 동안 재생이 저절로 12초를 지나므로, 위치가 아니라 옮겼는지를 본다
    assert not opened and not moved and window.preview.hit is heard and position(window) > 5 and view.bar.position > 5
    window.escape()
    assert view.player.source().isEmpty() and not view.used


def test_an_untouched_recording_moves_to_the_new_moment(window, tmp_path):
    """열어 두기만 했으면 새로 찾은 순간을 보여 준다."""
    path = tone(tmp_path / "얼룩말.wav", 20)
    show(window, [Found(path, "audio", info={"duration": "20"})])
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready, 10) and not view.used
    window.show_results(window.request, "얼룩말", [Found(path, "audio", "speech", 12.0, moments=[Moment(12, 14, "speech")],
                                                     info={"duration": "20"})])
    assert wait_for(lambda: view._ready and abs(position(window) - 12) < 0.2, 10) and not view.used


def test_video_shows_the_first_moment_and_lets_go_when_another_is_chosen(window, tmp_path):
    from PySide6.QtMultimedia import QMediaPlayer

    path = film(tmp_path / "v.mp4")
    hit = Found(path, "video", "frame", 3.0, moments=[Moment(3, 6, "frame"), Moment(9, 12, "frame")], info={"duration": "12"})
    show(window, [hit, *texts(1)])
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._pictures > 0, 20)
    assert view.player.playbackState() == QMediaPlayer.PlaybackState.PausedState and abs(position(window) - 4.5) < 0.2
    assert not view.waiting.isActive() and window.preview.stack.currentWidget() is view
    assert wait_for(lambda: not view.screen.image.isNull(), 10) and view.screen.image.width() <= view.screen.pixels().width()
    assert view.screen.maximumHeight() == max(view.screen.minimumHeight(), round(view.width() * 9 / 16))      # 영상 비율에 맞춘 높이
    window.move_selection(1)
    assert view.player.source().isEmpty() and window.preview.stack.currentWidget() is window.preview.text
    wait_for(lambda: window.items[0].data(ROW).thumb is not None, 15)      # 작은 그림을 읽는 ffmpeg도 끝난 뒤
    os.rename(path, tmp_path / "w.mp4")


def test_broken_video_says_why_and_offers_the_default_program(window, tmp_path, monkeypatch):
    path = tmp_path / "broken.mp4"
    path.write_bytes(b"\x00" * 4096)
    opened = []
    monkeypatch.setattr(app.opener, "open_result", lambda *a: opened.append(a))
    show(window, [Found(str(path), "video", "frame", 3.0, moments=[Moment(3, 6, "frame")], info={"duration": "9"})])
    window.move_selection(1)
    assert wait_for(lambda: window.preview.message.text() == preview.BROKEN and not window.preview.open_button.isHidden(), 10)
    window.preview.open_button.click()
    assert opened == [(str(path), None, 4.5)]      # 재생할 수 있었으면 미리보기가 보였을 시각 (구간의 시작 3초가 아니다)
    window.escape()
    os.rename(path, tmp_path / "other.mp4")


def test_video_without_a_decodable_picture_is_explained(window, tmp_path, monkeypatch):
    """AV1처럼 이 PC가 풀지 못하는 영상은 오류 없이 검은 화면만 나온다: 그림이 하나도 오지 않으면 알린다."""
    path = tone(tmp_path / "a.wav", 2)
    show(window, [Found(path, "video", "frame", 0.0, moments=[Moment(0, 2, "frame")], info={"duration": "2"})])
    view = window.preview.media
    window.move_selection(1)
    assert wait_for(lambda: view._ready, 10)
    view.waiting.stop()
    view._no_picture()
    assert window.preview.message.text() == preview.NO_PICTURE and not window.preview.open_button.isHidden()

    class Frame:
        @staticmethod
        def isValid():
            return True

        @staticmethod
        def toImage():
            return QImage(1600, 900, QImage.Format.Format_RGB32)

    view._picture(Frame)                                      # 늦게 풀리면 안내를 거두고 보여 준다
    assert window.preview.stack.currentWidget() is view


def test_without_the_player_the_rest_still_works(window, tmp_path, monkeypatch):
    monkeypatch.setattr(window.preview.media, "_make_player", lambda: False)
    show(window, [Found(tone(tmp_path / "a.wav", 1), "audio", "audio", 0.0, moments=[Moment(0, 1, "audio")]), *texts(1)])
    window.move_selection(1)
    assert wait_for(lambda: window.preview.message.text() == preview.NO_PLAYER, 5)
    window.preview.media.toggle()
    window.preview.media.step(1)
    window.move_selection(1)
    assert window.preview.stack.currentWidget() is window.preview.text


# 색과 글


def test_colors_follow_dark_and_high_contrast(window, monkeypatch):
    show(window, texts(2))
    window.move_selection(1)
    for colors in (look.LIGHT, look.DARK):
        monkeypatch.setattr(look, "current", lambda colors=colors: colors)
        window.restyle()
        image = window.grab().toImage()
        first = window.list.mapTo(window, window.list.visualItemRect(window.items[0]).topLeft())
        second = window.list.mapTo(window, window.list.visualItemRect(window.items[1]).topLeft())
        assert same_color(image.pixel(first.x() + 5, first.y() + 5), colors.chosen, 0)
        assert same_color(image.pixel(second.x() + 5, second.y() + 5), colors.ground, 0)
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, "#000000"), (QPalette.ColorRole.WindowText, "#ffffff"),
                        (QPalette.ColorRole.Highlight, "#1aebff"), (QPalette.ColorRole.HighlightedText, "#000000")):
        palette.setColor(role, QColor(color))
    system = look.system(palette)
    assert {system.ground, system.ink, system.found, system.chosen, system.chosen_ink, system.line} == {"#000000", "#ffffff", "#1aebff"}


def test_settings_window_does_not_take_the_search_window_colors(window):
    assert window.styleSheet() == "" and "#page" in window.page.styleSheet()
    assert all(line.startswith(("#page", " ")) or not line.strip() for line in window.page.styleSheet().splitlines())


def test_words_are_found_where_the_search_finds_them():
    assert results.find_words("Start the art of zebra-art", ["art"]) == [(10, 3), (23, 3)]     # start의 art는 아니다
    assert results.find_words("흰얼룩말은 얼룩말이다", ["얼룩말"]) == [(1, 3), (6, 3)]              # 한글은 조사·접두어와 붙어도 찾는다
    assert results.find_words("a.b", ["."]) == [(1, 1)] and results.find_words("abc", []) == []
    assert results.marked("초원의 «얼룩말»  무리 «둘»") == ("초원의 얼룩말 무리 둘", [(4, 3), (11, 1)])
    assert app.search_words("code: parse_csv()") == ["parse_csv"]


def test_reading_one_file_does_not_stop_the_next(qt, tmp_path, monkeypatch):  # noqa: F811
    loader, answers = loading.Loader(), []
    loader.ready.connect(answers.append)
    monkeypatch.setattr(loading, "picture", lambda *a: 1 / 0)
    path = picture(tmp_path / "a.png", "red")
    loader.load(loading.Job(1, "picture", path))
    loader.latest = 3
    loader.load(loading.Job(2, "picture", path))              # 지난 것은 버린다
    loader.load(loading.Job(3, "check", path))
    assert [(a.job.number, a.problem) for a in answers] == [(1, loading.UNREADABLE), (3, None)]
