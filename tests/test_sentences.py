"""받아쓴 문장의 화면: 결과 줄, 미리보기의 문장 목록, 누르면 이동, 재생을 따라가기, 수천 문장."""

import os
import random
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from noseout import app, look, preview, transcripts  # noqa: E402
from noseout.results import ROW  # noqa: E402
from noseout.searcher import Moment  # noqa: E402
from noseout.sentences import SentenceList  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from excerpts import told  # noqa: E402
from test_preview import Found, position, same_color, show, tone, window  # noqa: E402,F401
from test_ui import qt, wait_for  # noqa: E402,F401

LINES = [(0.0, 1.5, "오늘은 얼룩말 이야기를 합니다."), (2.0, 3.5, "다음은 예산입니다."), (4.0, 5.5, "얼룩말로 돌아옵니다.")]


def said(path="d/강의.m4a", at=2, **more):
    moments = [Moment(a, b, "speech", text) for a, b, text in LINES if "얼룩말" in text]
    return Found(path, "audio", "speech", LINES[at][0], told("«얼룩말»로 돌아옵니다."), moments=moments, info={"duration": "6"}, **more)


def index(path, media, lines=LINES, state="done", read_to=6.0):
    with IndexStore(path) as store:
        now = os.stat(media)
        file = store.upsert_file(str(media), "audio", now.st_size, now.st_mtime, now.st_ino, now.st_dev)
        store.finish(file, "done")
        store.commit()
        store.ensure_transcripts()
        store.begin_transcript(file, "test", 6.0)
        for a, b, text in lines:
            store.add_line(file, a, b, text, None)
        store.set_transcript(file, state, read_to)
        store.commit()
    return path


@pytest.fixture
def pane(qt):  # noqa: F811
    made = SentenceList()
    made.resize(400, 300)
    made.show()
    yield made
    made.close()
    made.deleteLater()


def many(count=5000):
    pick = random.Random(1)
    words = "다음 분기 예산과 일정 조정 문제를 먼저 이야기하고 배포 계획을 보겠습니다".split()
    return [(i * 5.0, i * 5.0 + 4, " ".join(pick.choices(words, k=pick.randint(2, 30)))) for i in range(count)]


# 결과 줄


def test_result_row_has_the_sentence_and_the_strip(window):  # noqa: F811
    plain = Found("d/노래.mp3", "audio", "audio", 30.0, moments=[Moment(30, 60, "audio")], info={"duration": "90"})
    show(window, [said(), plain])
    row, other = (item.data(ROW) for item in window.items)
    assert (row.at, row.detail, row.marks, len(row.moments), row.right) == ("0:04", "얼룩말로 돌아옵니다.", [(0, 3)], 2, "2곳")
    assert other.at == "" and other.moments
    tall, usual = (window.list.visualItemRect(item).height() for item in window.items)
    assert (tall, usual) == (look.ROW_SAID, look.ROW)
    shot = window.list.grab().toImage()
    ratio = shot.devicePixelRatio()
    colors = {shot.pixelColor(x, round(at * ratio)).name() for x in range(shot.width())
              for at in range(window.list.visualItemRect(window.items[0]).top(), window.list.visualItemRect(window.items[0]).bottom())}
    assert look.LIGHT.found.lower() in colors
    assert app.open_target(said()) == (None, 4.0) and app.location(said()) == "0:04"


# 미리보기


def test_preview_lists_the_sentences_and_jumps(window, tmp_path):  # noqa: F811
    path = tone(tmp_path / "강의.wav", 6)
    window.preview.index = index(tmp_path / "index.sqlite", path)
    show(window, [said(path)])
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready and abs(position(window) - 4) < 0.2, 10)        # 목록에 보인 그 문장부터
    pane = view.sentences
    assert pane.isVisible() and [line[2] for line in pane.lines] == [line[2] for line in LINES]
    assert view.note.text() == preview.AUTOMATIC and view.note.isVisible() and pane.current == 2
    at = QPoint(150, int(pane._tops[1]) - pane.verticalScrollBar().value() + 10)
    QTest.mouseClick(pane.viewport(), Qt.MouseButton.LeftButton, pos=at)
    assert wait_for(lambda: abs(position(window) - 2) < 0.2, 5) and pane.current == 1
    pane.setFocus()
    QTest.keyClick(pane, Qt.Key.Key_Up)
    QTest.keyClick(pane, Qt.Key.Key_Return)
    assert wait_for(lambda: position(window) < 0.2, 5) and pane.current == 0
    view.toggle()                                                                       # 재생하면 지금 문장이 따라 바뀐다
    assert wait_for(lambda: pane.current == 1, 8)
    window.escape()
    assert not pane.lines and pane.isHidden() and view.note.isHidden()


def test_preview_without_sentences_looks_as_before(window, tmp_path):  # noqa: F811
    path = tone(tmp_path / "강의.wav", 6)
    for number, where in enumerate((None, tmp_path / "없음.sqlite", index(tmp_path / "old.sqlite", path, []))):
        window.preview.index = where
        show(window, [Found(path, "audio", "audio", 2.0, moments=[Moment(2, 4, "audio")], info={"duration": "6"}, score=number)])
        window.move_selection(1)
        view = window.preview.media
        assert wait_for(lambda: view._ready, 10)
        assert view.sentences.isHidden() and view.note.isHidden() and view.layout_.stretch(view.layout_.count() - 1) == 1
        window.escape()


def test_unfinished_transcript_says_how_far_it_got(window, tmp_path):  # noqa: F811
    path = tone(tmp_path / "강의.wav", 6)
    window.preview.index = index(tmp_path / "index.sqlite", path, LINES[:1], "partial", 2.0)
    show(window, [said(path, 0)])
    window.move_selection(1)
    assert wait_for(lambda: window.preview.media.sentences.lines, 10)
    assert "0:02까지만" in window.preview.media.note.text()


def test_changed_file_does_not_show_old_sentences(tmp_path):
    path = tone(tmp_path / "강의.wav", 6)
    db = index(tmp_path / "index.sqlite", path)
    assert len(transcripts.read(db, str(path))[0]) == 3 and transcripts.read(db, str(path).upper())[0]
    with IndexStore(db) as store:
        store.db.execute("UPDATE files SET mtime = mtime + 5")
        store.commit()
    assert transcripts.read(db, str(path)) == ([], None)
    broken = tmp_path / "broken.sqlite"
    broken.write_bytes(b"not a database" * 100)
    assert transcripts.read(broken, str(path)) == ([], None)


# 문장 목록


def test_thousands_of_sentences_open_quickly_at_the_found_one(pane):
    lines = many()
    started = time.perf_counter()
    pane.show_lines(lines, ["예산"], lines[4200][0])
    pane.viewport().repaint()
    opened = time.perf_counter() - started
    assert pane.current == 4200 and pane._visible(4200)
    assert not pane._known.all() and opened < 0.5          # 모두 재고 나서 보이는 것이 아니다
    top = pane._tops[4200] - pane.verticalScrollBar().value()
    slowest = 0.0
    while not pane._known.all():
        step = time.perf_counter()
        pane._measure_some()
        slowest = max(slowest, time.perf_counter() - step)
    assert abs(pane._tops[4200] - pane.verticalScrollBar().value() - top) <= 1       # 재는 동안 보던 줄이 움직이지 않는다
    assert slowest < 0.25
    pane.resize(700, 300)
    assert pane._visible(4200) or pane.verticalScrollBar().value() > 0
    pane._shown()
    # 마지막 문장까지 넘길 수 있다
    while not pane._known.all():
        pane._measure_some()
    pane.verticalScrollBar().setValue(pane.verticalScrollBar().maximum())
    assert pane._shown()[-1] == len(lines) - 1


def test_follows_playback_unless_the_reader_moved_away(pane):
    lines = many(300)
    pane.show_lines(lines, [], 0.0)
    for row in range(40):
        pane.set_position(lines[row][0] + 1)
        assert pane.current == row and pane._visible(row)
    pane.verticalScrollBar().setValue(int(pane._tops[200]))
    here = pane.verticalScrollBar().value()
    pane.set_position(lines[40][0] + 1)
    assert pane.current == 40 and pane.verticalScrollBar().value() == here           # 읽던 자리를 빼앗지 않는다
    pane.set_position(lines[120][0], jump=True)                                      # 직접 옮기면 그 문장을 보인다
    assert pane._visible(120)


def test_nothing_is_marked_while_no_one_speaks(pane):
    pane.show_lines([(10.0, 12.0, "처음"), (60.0, 62.0, "나중")], [], 0.0)
    assert pane.current == -1
    for seconds, row in ((9.8, 0), (11, 0), (13, 0), (20, -1), (59.8, 1), (70, -1)):
        pane.set_position(seconds)
        assert pane.current == row, seconds
    pane.show_lines([], [], 5.0)
    pane.set_position(3.0)
    pane.viewport().repaint()
    QTest.keyClick(pane, Qt.Key.Key_Down)
    assert pane.current == -1


def test_colors(pane, qt):  # noqa: F811
    for colors in (look.LIGHT, look.DARK, look.system(QPalette())):
        pane.paint_with(colors)
        pane.show_lines([(0.0, 5.0, "얼룩말 😀 얼룩말"), (6.0, 9.0, "얼룩말 이야기"), (10.0, 12.0, "다른 말")], ["얼룩말"], 1.0)
        shot = pane.viewport().grab().toImage()
        ratio = shot.devicePixelRatio()
        seen = []
        for row in range(3):
            top, bottom = int(pane._tops[row]), int(pane._tops[row + 1]) - 1
            seen.append({shot.pixelColor(x, y).name() for x in range(shot.width()) for y in range(round(top * ratio), round(bottom * ratio))})
            edge = shot.pixelColor(2, round(bottom * ratio))
            assert same_color(edge, colors.chosen if row == 0 else colors.line, 30)
        assert colors.chosen.lower() in seen[0] and colors.ground.lower() in seen[1]
        assert colors.found.lower() in seen[1] and (colors.found == colors.chosen or colors.found.lower() not in seen[2])
        assert (colors.chosen_ink if colors.found == colors.chosen else colors.found).lower() in seen[0]
