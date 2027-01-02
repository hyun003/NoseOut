"""설정의 '영상·녹음'과, 받은 뒤 이어서 분석하기. 컴퓨터 안의 작은 서버와 가짜 부품만 쓴다."""

import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
import requests

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from noseout import app, crawler, fetch, media, parts, parts_panel, prefs, services  # noqa: E402
from parts_shop import CONTENT, cut, qt, shop, status  # noqa: E402,F401
from speech_lab import RATE, Voices, said  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402

TAKES_OPEN_FILES = media._takes_open_files


def leftovers(shop):
    return [p.name for p in shop.root.iterdir() if p.name.startswith(".")]


def wait_for(condition, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return condition()


@pytest.fixture
def panel(shop, monkeypatch):
    monkeypatch.setattr(media, "ROOT", shop.root)
    monkeypatch.setattr(media.programs, "find", lambda tool: None)
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)
    made = parts_panel.PartsPanel(shop.root, shop.fetch)
    made.arrived = []
    made.ready.connect(made.arrived.append)
    made.ask_both = lambda: pytest.fail("묻지 않는다")
    yield made
    made.close_down()
    made.deleteLater()
    QApplication.processEvents()


def words(panel, key):
    card = panel.cards[key]
    return card.state.text(), card.note.text() if card.note.isVisibleTo(card) else "", \
        [b.text() for b in (card.get_button, card.cancel_button, card.read_button, card.folder_button) if b.isVisibleTo(card)]


def test_everything_to_know_is_shown_before_the_button_is_pressed(panel, shop):
    panel.show()
    assert wait_for(lambda: True, 0.1)
    for key in panel.cards:
        assert words(panel, key) == ("없음", "", ["받기"])
        text = " ".join(label.text() for label in panel.cards[key].findChildren(QLabel))
        assert "받는 크기" in text and "라이선스 보기" in text and ("github.com" in text or "huggingface" in text)
        assert not re.search("[0-9a-f]{32}|sha|SHA", text)
    assert not shop.asked


def test_receiving_shows_progress_and_ends_in_use(panel, shop):
    size = parts.PARTS["ffmpeg"].size
    shop.acts = [lambda h: (h.serve(until=size // 2), shop.hold.wait(20))]
    card = panel.cards["media"]
    card.get_button.click()
    assert wait_for(lambda: words(panel, "media")[0] == "받는 중 50%" or words(panel, "media")[0] == "받는 중 49%")
    assert card.bar.isVisibleTo(card) and card.bar.value() in (49, 50) and words(panel, "media")[2] == ["취소"]
    shop.hold.set()
    assert wait_for(lambda: panel.arrived == ["media"]) and words(panel, "media") == ("사용 중", "", [])


def test_cancel_throws_away_what_was_received(panel, shop):
    shop.acts = [shop.stall(200_000)]
    panel.start("media")
    assert wait_for(lambda: parts.part_received(parts.PARTS["ffmpeg"], shop.root) >= 200_000)
    panel.cards["media"].cancel_button.click()
    assert words(panel, "media")[0] == "멈추는 중"
    assert wait_for(lambda: not panel.busy) and words(panel, "media") == ("없음", "", ["받기"])
    assert not leftovers(shop) and not panel.arrived
    panel.start("media")
    assert wait_for(lambda: panel.arrived == ["media"]) and shop.asked[-1][1].get("Range") is None


def test_a_failure_says_why_and_the_button_goes_on(panel, shop):
    shop.acts = [cut(200_000), status(500), status(500), status(500)]
    panel.start("media")
    assert wait_for(lambda: not panel.busy)
    state, note, buttons = words(panel, "media")
    assert state.startswith("받다가 멈춤") and "받는 곳에 문제" in note and buttons == ["이어서 받기", "취소"]
    assert panel.begun("media") and panel.size_text("media") == parts_panel.megabytes(parts.PARTS["ffmpeg"].size - 200_000)
    panel.cards["media"].get_button.click()
    assert wait_for(lambda: panel.arrived == ["media"]) and words(panel, "media") == ("사용 중", "", [])
    assert shop.asked[-1][1]["Range"] == "bytes=200000-"


def test_quitting_while_receiving_keeps_it_for_next_time(panel, shop):
    shop.acts = [shop.stall(200_000)]
    panel.start("media")
    assert wait_for(lambda: parts.part_received(parts.PARTS["ffmpeg"], shop.root) >= 200_000)
    began = time.monotonic()
    panel.close_down()
    assert time.monotonic() - began < 3 and not panel.thread_.isRunning()
    again = parts_panel.PartsPanel(shop.root, shop.fetch)
    try:
        assert words(again, "media")[0].startswith("받다가 멈춤") and words(again, "media")[2] == ["이어서 받기", "취소"]
        again.cancel("media")                                     # 이어 받지 않겠다
        assert words(again, "media") == ("없음", "", ["받기"]) and not leftovers(shop)
        assert not again.begun("media") and again.size_text("media") == parts_panel.megabytes(parts.PARTS["ffmpeg"].size)
    finally:
        again.close_down()


@pytest.mark.parametrize("answer, got", [(True, ["media", "speech"]), (False, ["speech"]), (None, [])])
def test_speech_asks_once_about_ffmpeg(panel, shop, answer, got):
    asked = []
    panel.ask_both = lambda: asked.append(True) or answer
    panel.start("speech")
    assert wait_for(lambda: not panel.busy) and panel.arrived == got and asked == [True]
    order = [path for path, _ in shop.asked]
    assert order == [f"/{name}" for key in got for name in parts_panel.BUNDLES[key].parts]     # 하나씩 차례로
    if answer is False:
        assert words(panel, "speech")[0] == "받음" and "영상·녹음 읽기" in words(panel, "speech")[1]
    elif answer:
        assert words(panel, "speech")[0] == words(panel, "media")[0] == "사용 중"


def test_one_after_another_and_the_waiting_one_can_be_cancelled(panel, shop):
    shop.acts = [lambda h: (h.serve(until=1000), shop.hold.wait(20))]
    panel.start("media")
    assert wait_for(lambda: shop.asked)
    panel.start("speech")
    panel.start("speech")
    assert words(panel, "speech")[0] == "차례를 기다리는 중" and not wait_for(lambda: len(shop.asked) > 1, 0.2)
    panel.cancel("speech")
    shop.hold.set()
    assert wait_for(lambda: not panel.busy) and panel.arrived == ["media"] and "/engine" not in [path for path, _ in shop.asked]
    assert words(panel, "speech")[0] == "없음"


def test_damage_is_found_when_the_tab_is_opened(panel, shop):
    shop.get()
    path = parts.PARTS["ffmpeg"].home(shop.root) / "bin" / "ffprobe.exe"
    path.write_bytes(b"?" * path.stat().st_size)
    os.utime(path, ns=(5, 5))
    panel.show()
    assert wait_for(lambda: words(panel, "media")[0] == "손상됨") and words(panel, "media")[2] == ["다시 받기", "폴더 열기"]
    note = words(panel, "media")[1]                             # 누르기 전부터 먼저 할 일을 말한다. 받으면 고쳐진다고 하지 않는다
    assert "ffprobe.exe" in note and "옮기" in note and "[다시 받기]를 누르세요" in note and "채웁니다" not in note
    opened = []
    panel.open_folder = opened.append
    panel.cards["media"].folder_button.click()
    panel.cards["media"].get_button.click()                     # 누가 바꿨는지 알 수 없는 파일은 그대로 두고 어떻게 할지 알린다
    assert wait_for(lambda: "다시 누르세요" in words(panel, "media")[1]) and not panel.arrived and len(shop.asked) == 1
    assert words(panel, "media")[2] == ["다시 받기", "폴더 열기"]
    panel.cards["media"].folder_button.click()
    assert opened == [str(path.parent)] * 2
    path.unlink()
    panel.refresh()
    panel.cards["media"].get_button.click()
    assert wait_for(lambda: panel.arrived == ["media"]) and shop.has() == CONTENT["ffmpeg"]


def test_ffmpeg_from_elsewhere_counts_as_in_use(panel, shop, monkeypatch):
    monkeypatch.setattr(media.programs, "find", lambda tool: f"C:/tools/{tool}.exe")
    panel.refresh()
    state, note, buttons = words(panel, "media")
    assert state == "사용 중" and "따로 있는 것을" in note and buttons == ["받기"]
    panel.start("speech")                                         # 묻지 않는다
    assert wait_for(lambda: panel.arrived == ["speech"])


@pytest.mark.parametrize("name", ["NOSEOUT_FFMPEG", "DIGUPWIN_FFMPEG"])
def test_ffmpeg_chosen_by_the_user_stays_in_use(panel, shop, tmp_path, monkeypatch, name):
    """환경 변수로 정한 것은 받은 것보다 먼저 쓴다. 안내도 그렇게 한다."""
    for tool in ("ffmpeg", "ffprobe"):
        (tmp_path / f"{tool}.exe").write_bytes(b"x")
    monkeypatch.setenv(name, str(tmp_path))
    panel.refresh()
    assert words(panel, "media") == ("사용 중", f"환경 변수 {name}으로 정한 것을 쓰고 있습니다. 받아도 그것을 먼저 씁니다.", ["받기"])
    panel.start("media")
    assert wait_for(lambda: panel.arrived == ["media"])
    assert media.find("ffmpeg") == media.ready("ffmpeg") == str(tmp_path / "ffmpeg.exe")
    assert words(panel, "media") == ("받음", f"환경 변수 {name}으로 정한 것을 먼저 쓰고 있습니다. 받은 것을 쓰려면 그 환경 변수를 "
                                     "지우고 NoseOut을 다시 켜세요.", [])


def test_licenses_open_from_what_was_received_or_the_web_page(panel, shop):
    opened = []
    panel.open_page, panel.open_file, panel.open_folder = opened.append, opened.append, opened.append
    panel.open_license("ffmpeg")
    assert opened == [parts.PARTS["ffmpeg"].license_page]
    shop.get()
    shop.get("engine")
    panel.open_license("ffmpeg")
    panel.open_license("engine")
    assert opened[1:] == [parts.PARTS["ffmpeg"].home(shop.root) / "LICENSE.txt", str(parts.PARTS["engine"].home(shop.root) / "licenses")]
    for part in parts.PARTS.values():
        assert part.license_page.startswith("https://")
        assert (parts.ROOT / "licenses" / {"LGPL-3.0": "GNU/LGPL-3.0.txt", "Apache-2.0": "Apache-2.0.txt"}.get(part.license, "")).exists()


def test_the_keyboard_reaches_everything(panel, shop):
    panel.resize(420, 300)                                        # 좁은 창
    panel.show()
    panel.activateWindow()
    assert wait_for(panel.isActiveWindow)
    assert panel.minimumSizeHint().width() <= 420                 # 옆으로 밀지 않아도 된다
    cards = panel.cards
    cards["media"].get_button.setFocus()
    reached = set()
    for _ in range(12):
        reached.add(QApplication.focusWidget())
        QTest.keyClick(QApplication.focusWidget() or panel, Qt.Key.Key_Tab)
    assert {cards[key].get_button for key in cards} | {cards[key].sources for key in cards} <= reached
    cards["media"].get_button.setFocus()
    QTest.keyClick(cards["media"].get_button, Qt.Key.Key_Space)
    assert wait_for(lambda: panel.arrived == ["media"])
    assert QApplication.focusWidget() is not None                 # 단추가 사라져도 자리를 잃지 않는다


# 앱: 받은 뒤 이어서 분석하기


@pytest.fixture
def home(shop, tmp_path, monkeypatch):
    """FFmpeg가 없는 PC. 받고 나면 소리를 만들어 주는 가짜 media가 대신한다."""
    monkeypatch.setattr(media, "ROOT", shop.root)
    monkeypatch.setattr(media.programs, "find", lambda tool: None)
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)
    monkeypatch.setattr(app, "check_folder", lambda path: None)
    monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("준비됨"))
    read, turns, cuts = [], [], []

    def probe(path, should_stop=None):
        turn = turns.pop(0) if turns else lambda: None      # 이 차례에 테스트가 시키는 일
        try:
            media._tool("ffprobe")
        finally:
            turn()
        read.append(Path(path.path).name)
        return 20.0, True, False
    monkeypatch.setattr(media, "probe", probe)
    monkeypatch.setattr(media, "_takes_open_files", lambda tool: True)       # 가짜 프로그램이라 실행해 볼 수 없다
    monkeypatch.setattr(media, "audio_windows", lambda path, folder, duration, should_stop=None, before=None: iter(
        [media.Piece(path, 0.0, 20.0)]))

    class Embedder(FakeEmbedder):
        def embed_audio(self, *args):
            if cuts:
                raise cuts.pop()                            # 읽다가 엔진이 끊긴다
            return self.embed_texts(["소리"])[0]

    voices = Voices(said((3, "다음 달 예산을 정합니다.")))
    monkeypatch.setattr(media, "sound", lambda path, duration, start=0.0, should_stop=None: iter(
        [(1000 + np.arange(int(start * RATE), int(duration * RATE)) // RATE).astype(np.int16)]))
    monkeypatch.setattr(app.App, "speech_missing", staticmethod(
        lambda: [key for key, part in parts.PARTS.items() if parts.state(part, shop.root) != parts.READY]))
    folder, base = tmp_path / "docs", tmp_path / "home"
    folder.mkdir()
    (folder / "메모.txt").write_text("예산 회의", encoding="utf-8")
    for name in ("강의.m4a", "회의.mp3"):
        (folder / name).write_bytes(b"sound")
    applications = []

    def start(**settings):
        app.Settings(**{"folders": [str(folder)], "transcribe": False, **settings}).save(base / "settings.json")
        made = app.App(QApplication.instance(), base, index_factory=Embedder, register_hotkey=False, setup=False,
                       startup=prefs.Startup(prefs.MemoryRun(), exe=""), speech_factory=(voices.recognizer, voices.embedder))
        made.preferences.parts.root = made.preferences.parts.receiver.root = shop.root
        made.preferences.parts.receiver.fetcher = shop.fetch
        made.preferences.parts.refresh()
        applications.append(made)
        made.start()
        return made
    start.voices, start.read, start.turns, start.cuts = voices, read, turns, cuts
    start.folder, start.db = folder, base / "index.sqlite"
    yield start
    for made in applications:
        made.quit()


class Gate:
    """한 차례를 붙잡아 둔다. 그 차례에 이르면 reached가 켜지고 open을 켤 때까지 기다린다."""

    def __init__(self):
        self.reached, self.open = threading.Event(), threading.Event()

    def __call__(self):
        self.reached.set()
        self.open.wait(20)


def rows(home):
    with closing(sqlite3.connect(home.db)) as db:
        return {Path(path).name: (state, detail or "", at) for path, state, detail, at in
                db.execute("SELECT path, state, detail, indexed_at FROM files")}


def index_now(application):
    application.folders.start_button.click()
    assert wait_for(lambda: not application.index_active and application.ai_job["state"] != "running", 30)


def test_nothing_connects_until_the_button_is_pressed(home, shop, monkeypatch):
    made = []
    monkeypatch.setattr(fetch, "QNetworkAccessManager", lambda *a: made.append(a) or pytest.fail("접속했다"))
    application = home()
    for tab in application.preferences.TABS:
        application.show_settings(tab)
        wait_for(lambda: False, 0.1)
    index_now(application)
    application.window.show()
    wait_for(lambda: False, 0.3)
    assert not made and not shop.asked


def test_only_what_was_missed_is_read_after_receiving(home, shop):
    application = home(watch=True)
    index_now(application)
    before = rows(home)
    assert before["메모.txt"][0] == "done" and before["강의.m4a"][0] == before["회의.mp3"][0] == "failed"
    log = application.folders.log.toPlainText()
    assert parts.NO_TOOL_SAID in log and "isn't installed" not in log
    assert application.folders.parts_button.isVisibleTo(application.folders.working)
    application.folders.parts_button.click()                       # 안내가 나온 자리에서 바로 간다
    settings = application.preferences
    assert settings.isVisible() and settings.tab() == "media"
    first, second = Gate(), Gate()
    home.turns += [first, second]
    settings.parts.cards["media"].get_button.click()
    assert wait_for(first.reached.is_set)
    assert wait_for(lambda: words(settings.parts, "media") == ("사용 중", "읽지 못했던 영상·녹음 2개를 읽고 있습니다.", []))
    assert not application.folders.parts_button.isVisibleTo(application.folders.working)
    first.open.set()
    assert wait_for(second.reached.is_set)
    assert wait_for(lambda: words(settings.parts, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽고 있습니다. 1개를 마쳤습니다.")
    second.open.set()
    assert wait_for(lambda: {r[0] for r in rows(home).values()} == {"done"}, 30)
    assert wait_for(lambda: words(settings.parts, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽었습니다.")
    settings.hide()
    application.show_settings("parts")                             # 다시 열어도 끝난 것으로 보인다
    assert wait_for(lambda: False, 0.3) is False and words(settings.parts, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽었습니다."
    assert sorted(home.read) == ["강의.m4a", "회의.mp3"] and rows(home)["메모.txt"] == before["메모.txt"]


def test_with_watching_off_the_user_is_told_how_to_start(home, shop):
    application = home(watch=False)
    index_now(application)
    done = rows(home)["메모.txt"]
    panel = application.preferences.parts
    panel.start("media")
    assert wait_for(lambda: words(panel, "media")[0] == "사용 중")
    waiting, line = "읽지 못했던 영상·녹음 2개를 이제 읽을 수 있습니다.", application.window.jobs
    assert wait_for(lambda: words(panel, "media") == ("사용 중", waiting, ["지금 읽기"]))
    application.window.show()
    assert wait_for(lambda: line.isVisible() and line.text.text() == waiting) and line.button.text() == "이어서 읽기"
    application.show_settings("parts")                             # 설정 창이 열려 있으면 부품 아래에서만 말한다
    assert words(panel, "media") == ("사용 중", waiting, ["지금 읽기"]) and panel.isVisible() and line.isHidden()
    assert not wait_for(lambda: not line.isHidden(), 0.5)
    application.preferences.close()
    assert line.isVisible() and line.text.text() == waiting        # 닫으면 바로 검색 창에서
    assert not wait_for(lambda: home.read, 0.5)
    application.quit()
    application = home(watch=False)                                # 껐다 켜도 알린다
    panel = application.preferences.parts
    assert wait_for(lambda: words(panel, "media") == ("사용 중", waiting, ["지금 읽기"]))
    assert wait_for(lambda: application.window.jobs.text.text() == waiting) and not home.read
    panel.cards["media"].read_button.click()
    assert wait_for(lambda: not application.index_active and application.ai_job["state"] != "running", 30)
    assert sorted(home.read) == ["강의.m4a", "회의.mp3"] and rows(home)["메모.txt"] == done
    assert wait_for(lambda: words(panel, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽었습니다.")
    home.read.clear()
    index_now(application)                                         # 다시 눌러도 다시 읽지 않는다
    assert home.read == []


def test_the_next_part_is_asked_for_once_after_everything_is_read(home, shop, monkeypatch):
    """받은 바로 뒤, 그것으로 읽기를 시작하기 전의 잠깐에 다음 물음이 스쳐 지나가지 않는다. 다 읽고 조용해진 뒤 한 번만 묻는다."""
    monkeypatch.setattr(app, "QUIET_SECONDS", 1.0)
    application = home(watch=True, transcribe=True)
    line, window, seen = application.window.ask, application.window, []
    window.show()

    def look():
        now = (line.now.key, line.now.get) if line.isVisible() else None
        if not seen or seen[-1][1] != now:
            seen.append((time.monotonic(), now))
        return now
    index_now(application)
    assert wait_for(lambda: look() == ("media", "받기"))
    seen.clear()
    line.get.click()
    assert wait_for(lambda: (look() or "")[:1] == ("speech",), 30)
    assert {row[0] for row in rows(home).values()} == {"done"} and sorted(home.read) == ["강의.m4a", "회의.mp3"]
    ended = max(row[2] for row in rows(home).values())
    assert time.time() - ended >= 0.9                              # 마지막 파일을 읽은 뒤 조용해진 다음이다
    wait_for(lambda: look() and False, 1.5)
    assert [now for _, now in seen if now and now[0] == "speech"] == [("speech", "받기")]


def test_a_question_stays_while_a_small_job_goes_by(home, shop, monkeypatch):
    """물음이 보이는 동안 파일 하나가 바뀌어 저절로 읽어도, 숨었다 다시 나오지 않는다."""
    monkeypatch.setattr(app, "QUIET_SECONDS", 0.5)
    application = home(watch=True)
    line = application.window.ask
    application.window.show()
    index_now(application)
    assert wait_for(line.isVisible)
    hidden = []
    (home.folder / "새 글.txt").write_text("새로 쓴 글", encoding="utf-8")
    application.watch.batcher.add(str(home.folder / "새 글.txt"))
    assert wait_for(lambda: hidden.append(line.isHidden()) or rows(home).get("새 글.txt", ("",))[0] == "done", 20)
    wait_for(lambda: hidden.append(line.isHidden()), 0.8)
    assert not any(hidden)


@pytest.mark.parametrize("watch", [True, False])
@pytest.mark.parametrize("held", [0, 1])
def test_a_file_being_read_while_the_parts_arrive_is_not_left_out(home, shop, watch, held):
    """FFmpeg가 없다고 안 바로 뒤, 그것을 색인에 적기 전에 받기가 끝난다. `held`: 몇 번째 파일에서 그랬는가."""
    application, gate = home(watch=watch), Gate()
    home.turns += [lambda: None] * held + [gate]
    application.folders.start_button.click()
    assert wait_for(gate.reached.is_set)
    panel = application.preferences.parts
    arrived = []
    panel.ready.connect(arrived.append)                            # App이 먼저 듣고 이어서 할 일을 정한다
    panel.start("media")
    assert wait_for(lambda: arrived == ["media"])
    gate.open.set()
    assert wait_for(lambda: len(rows(home)) == 3 and {r[0] for r in rows(home).values()} == {"done"}), rows(home)
    assert wait_for(lambda: not application.index_active and not len(application.watch.batcher))
    assert sorted(home.read) == ["강의.m4a", "회의.mp3"]             # 한 번씩만 읽었다
    assert not application.folders.parts_button.isVisibleTo(application.folders.working)
    assert wait_for(lambda: "개를 읽었습니다." in words(panel, "media")[1])


@pytest.mark.skipif(crawler.GIT is None, reason="git not installed")
@pytest.mark.parametrize("when", ["watching", "started", "running"])
def test_what_git_ignores_by_now_is_not_read_after_receiving(home, shop, tmp_path, when):
    """FFmpeg가 없어 빠진 뒤에 Git이 무시하게 된 녹음. 받은 것을 이어서 읽는 세 길(저절로 읽기, [지금 읽기], 읽고 있는 작업)이 모두 무시 규칙을 지난다.
    규칙은 고른 폴더 위에 적는다: 거기는 감시하지 않아 받기 전에 다시 살피지 않는다."""
    subprocess.run([crawler.GIT, "init", "-q", str(tmp_path)], check=True, capture_output=True)
    (home.folder / "private").mkdir()
    (home.folder / "private" / "상담.m4a").write_bytes(b"sound")
    application, gate = home(watch=when == "watching"), Gate()
    index_now(application)
    assert rows(home)["상담.m4a"][0] == "failed"
    (tmp_path / ".gitignore").write_text("private/\n", encoding="utf-8")
    if when == "running":
        (home.folder / "새 녹음.m4a").write_bytes(b"new")
        home.turns += [gate]
        application.folders.start_button.click()
        assert wait_for(gate.reached.is_set)
    panel = application.preferences.parts
    panel.start("media")
    assert wait_for(lambda: not panel.busy)
    gate.open.set()
    if when == "started":
        index_now(application)
    assert wait_for(lambda: {row[0] for row in rows(home).values()} == {"done"} and not application.index_active, 30), rows(home)
    assert "상담.m4a" not in home.read and "상담.m4a" not in rows(home) and {"강의.m4a", "회의.mp3"} <= set(home.read)
    assert wait_for(lambda: "개를 읽었습니다." in words(panel, "media")[1]), words(panel, "media")


def test_files_missed_by_an_earlier_index_are_read_in_the_one_that_is_running(home, shop):
    """자동 반영을 끈 채 다시 색인하는 사이에 받았다. 이번에는 바뀌지 않아 읽지 않던 영상과 녹음도 그 색인이 끝나기 전에 읽는다."""
    application, gate = home(watch=False), Gate()
    index_now(application)
    (home.folder / "새 녹음.m4a").write_bytes(b"new")
    home.turns += [gate]
    application.folders.start_button.click()
    assert wait_for(gate.reached.is_set)
    application.preferences.parts.start("media")
    assert wait_for(lambda: not application.preferences.parts.busy)
    gate.open.set()
    assert wait_for(lambda: not application.index_active)
    assert {r[0] for r in rows(home).values()} == {"done"} and sorted(home.read) == ["강의.m4a", "새 녹음.m4a", "회의.mp3"]


def test_parts_that_do_not_work_are_not_tried_forever(home, shop, monkeypatch):
    """받은 자리에 있지만 쓸 수 없다(다른 프로그램이 붙들고 있는 등): 색인의 처음과 끝에 한 번씩 확인만 하고 파일은 다시 열지 않는다."""
    application, tried = home(watch=True), []
    monkeypatch.setattr(media, "ready", lambda tool: tried.append(tool))
    index_now(application)
    tried.clear()
    application.preferences.parts.start("media")
    assert wait_for(lambda: tried and not application.index_active)
    assert not wait_for(lambda: len(tried) > 2, 3) and len(tried) == 2 and not home.turns and not home.read
    assert wait_for(lambda: words(application.preferences.parts, "media")[2] == ["지금 읽기"])


def test_files_that_could_not_be_read_are_told_apart(home, shop, monkeypatch):
    application = home(watch=True)
    index_now(application)
    real = media.probe

    def probe(path, should_stop=None):
        if path.path.endswith(".mp3"):
            media._tool("ffprobe")
            raise media.ExtractError("unreadable media: broken")
        return real(path, should_stop)
    monkeypatch.setattr(media, "probe", probe)
    panel = application.preferences.parts
    panel.start("media")
    assert wait_for(lambda: words(panel, "media")[1:] == ("읽지 못했던 영상·녹음 2개 가운데 1개를 읽었습니다. 1개는 읽지 못했습니다.", ["까닭 보기"]))
    panel.cards["media"].read_button.click()
    assert application.preferences.tab() == "status"


def test_an_engine_cut_after_receiving_does_not_lose_the_files(home, shop, monkeypatch):
    """받은 뒤 이어서 분석하다가 엔진이 끊긴다: 끊긴 녹음은 그 작업의 맨 끝에서 다시 읽는다. 깨진 녹음과 이미 분석한 글은 다시 읽지 않는다."""
    application = home(watch=True)
    (home.folder / "깨진 녹음.mp3").write_bytes(b"broken")
    index_now(application)
    memo, real, opened = rows(home)["메모.txt"], media.probe, []

    def probe(source, should_stop=None):
        opened.append(Path(source.path).name)
        if source.path.endswith("깨진 녹음.mp3"):
            raise media.ExtractError("unreadable media: broken")
        return real(source, should_stop)
    monkeypatch.setattr(media, "probe", probe)
    home.cuts.append(requests.ConnectionError("lost"))
    application.preferences.parts.start("media")
    assert wait_for(lambda: [rows(home)[name][0] for name in ("강의.m4a", "회의.mp3", "깨진 녹음.mp3")] == ["done", "done", "failed"], 20), rows(home)
    assert wait_for(lambda: not application.index_active)
    assert sorted(opened) in (sorted(["강의.m4a", "회의.mp3", "깨진 녹음.mp3", again]) for again in ("강의.m4a", "회의.mp3"))
    assert opened[-1] == opened[0] or opened[-1] == opened[1]       # 끊긴 것은 나머지를 모두 읽은 뒤에
    opened.clear()
    index_now(application)
    assert opened == [] and rows(home)["메모.txt"] == memo


def test_ffmpeg_that_is_too_old_is_called_old_and_replaced_by_the_received_one(home, shop, monkeypatch):
    """이 PC에 있는 FFmpeg가 6.0보다 오래됐다: 없다거나 쓰는 중이라고 하지 않고, 받으면 받은 것으로 이어서 읽는다."""
    run, made = subprocess.run, media.probe
    monkeypatch.setattr(media.programs, "find", lambda tool: f"C:/old/{tool}.exe")
    monkeypatch.setattr(media, "_takes_open_files", TAKES_OPEN_FILES)
    monkeypatch.setattr(media, "_recent_tools", set())
    monkeypatch.setattr(media, "_old_tools", set())
    monkeypatch.setattr(media.subprocess, "run", lambda args, **options: run(args, **options) if "-protocols" not in args else
                        subprocess.CompletedProcess(args, 0, b"Input:\n  file\n  pipe\n" + (b"" if args[0].startswith("C:/old") else b"  fd\n")))

    def probe(source, should_stop=None):
        if not media._takes_open_files(media._tool("ffprobe")):       # media._Tool이 하는 것
            raise media.ExtractError(f"ffprobe {parts.OLD_TOOL}")
        return made(source, should_stop)
    monkeypatch.setattr(media, "probe", probe)
    application = home(watch=True)
    panel = application.preferences.parts
    index_now(application)
    memo, log = rows(home)["메모.txt"], application.folders.log.toPlainText()
    assert parts.OLD_TOOL_SAID in log and parts.NO_TOOL_SAID not in log and "older than" not in log
    assert application.folders.parts_button.isVisibleTo(application.folders.working) and not application.missed
    application.show_settings("parts")
    assert words(panel, "media")[0] == "오래됨" and "따로 있는 것이 오래되어" in words(panel, "media")[1] and words(panel, "media")[2] == ["받기"]
    panel.start("media")
    assert wait_for(lambda: {r[0] for r in rows(home).values()} == {"done"}), rows(home)
    assert wait_for(lambda: words(panel, "media") == ("사용 중", "읽지 못했던 영상·녹음 2개를 읽었습니다.", []))
    assert not application.folders.parts_button.isVisibleTo(application.folders.working) and rows(home)["메모.txt"] == memo


def test_the_status_tab_points_to_the_button(home):
    application = home(watch=False)
    index_now(application)
    settings = application.preferences
    application.show_settings("status")
    assert wait_for(lambda: settings.parts_button.isVisibleTo(settings) and settings.failures.count() == 2)
    settings.failures.setCurrentRow(0)
    assert parts.NO_TOOL_SAID in settings.failure_reason.text()
    settings.parts_button.click()
    assert settings.tab() == "media"


def test_a_changed_part_is_shown_as_soon_as_it_is_refused(panel, shop):
    """쓰기 바로 전의 확인에서 걸리면, 열려 있는 설정 창이 바로 고쳐 보인다. 확인은 읽는 스레드에서 한다."""
    shop.get()
    panel.show()
    assert wait_for(lambda: words(panel, "media")[0] == "사용 중")
    path = parts.PARTS["ffmpeg"].home(shop.root) / "bin" / "ffmpeg.exe"
    before = path.stat()
    path.write_bytes(b"?" * before.st_size)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))    # 크기와 시각은 그대로라 화면은 아직 모른다
    panel.refresh()
    assert words(panel, "media")[0] == "사용 중"
    reader = threading.Thread(target=lambda: parts.trusted(path, shop.root))
    reader.start()
    assert wait_for(lambda: words(panel, "media")[0] == "손상됨") and words(panel, "media")[2] == ["다시 받기", "폴더 열기"]
    reader.join()


@pytest.mark.skipif(os.name != "nt", reason="Windows의 파일 잠금")
def test_a_part_in_use_is_read_again_soon_and_not_called_missing(home, shop):
    """다른 프로그램이 FFmpeg를 쓰고 있다: 없다고 하지 않고, 파일을 실패로 적지 않고, 풀리면 읽는다."""
    shop.get()
    path = parts.PARTS["ffmpeg"].home(shop.root) / "bin" / "ffprobe.exe"
    application = home(watch=False)
    with open(path, "r+b"):                                        # 쓰려고 열어 둔 동안은 확인하려고 열 수 없다
        index_now(application)
        assert parts.BUSY_TOOL_SAID in application.folders.log.toPlainText()
        assert parts.NO_TOOL_SAID not in application.folders.log.toPlainText()
        assert not application.folders.parts_button.isVisibleTo(application.folders.working)
        assert rows(home)["강의.m4a"][0] == rows(home)["회의.mp3"][0] == "pending"
        assert wait_for(lambda: words(application.preferences.parts, "media")[0] == "지금은 쓸 수 없음")
    index_now(application)
    assert {r[0] for r in rows(home).values()} == {"done"}
    assert wait_for(lambda: words(application.preferences.parts, "media")[0] == "사용 중")


def test_received_speech_parts_start_only_when_turned_on(home, shop, monkeypatch):
    application, started = home(watch=False), []
    monkeypatch.setattr(application, "_start_speech", lambda: started.append(True))
    panel = application.preferences.parts
    panel.ask_both = lambda: True
    panel.start("speech")
    assert wait_for(lambda: words(panel, "speech")[0] == "사용 중" and "받아쓰기가 꺼져 있습니다" in words(panel, "speech")[1])
    application.settings.transcribe = True
    application.speech_job["state"] = "failed"
    application._part_ready("speech")
    assert application.speech_job["state"] == "idle" and started
    application.speech_job["state"] = "paused"                     # 사용자가 멈춘 것은 그대로 둔다
    application._part_ready("media")
    assert application.speech_job["state"] == "paused"


def test_the_speech_card_says_what_is_going_on_now(home, shop):
    """함께 받기부터 받아쓰기까지: 기다림, 받아쓰는 중, 끝남. 끝난 일을 시작한다고 하지 않는다."""
    application, gate = home(watch=True, transcribe=True), Gate()
    index_now(application)
    panel = application.preferences.parts
    panel.ask_both = lambda: True
    home.turns += [gate]
    home.voices.hold = threading.Event()
    application.show_settings("parts")
    panel.start("speech")
    assert wait_for(lambda: gate.reached.is_set() and not panel.busy)
    assert wait_for(lambda: words(panel, "speech") == ("사용 중", "다른 파일을 다 읽으면 받아쓰기 시작합니다.", []))
    gate.open.set()
    assert wait_for(lambda: words(panel, "speech")[1] == "말한 내용을 받아쓰고 있습니다(1/2).")
    assert wait_for(lambda: words(panel, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽었습니다.")
    application.folders.pause_speech.emit()
    assert wait_for(lambda: words(panel, "speech")[1] == "받아쓰기를 잠시 멈췄습니다.")
    application.folders.resume_speech.emit()
    home.voices.hold.set()
    assert wait_for(lambda: words(panel, "speech")[1] == "영상·녹음 2개를 받아썼습니다.")
    application.preferences.hide()
    application.show_settings("parts")
    assert not wait_for(lambda: words(panel, "speech")[1] != "영상·녹음 2개를 받아썼습니다.", 0.3)


def test_the_speech_card_says_when_it_was_stopped(home, shop):
    application = home(watch=True, transcribe=True)
    index_now(application)
    panel = application.preferences.parts
    panel.ask_both = lambda: True
    home.voices.hold = threading.Event()
    panel.start("speech")
    assert wait_for(lambda: "받아쓰고 있습니다" in words(panel, "speech")[1])
    application.folders.stop_speech.emit()
    assert wait_for(lambda: words(panel, "speech")[1] == "받아쓰기를 그만두었습니다. 다음에 켜거나 읽을 때 이어서 합니다.")


def test_what_is_left_is_said_as_it_is(home, shop):
    """이어서 분석하다가 멈추면, 하고 있다거나 끝났다고 하지 않는다."""
    application, first = home(watch=True), Gate()
    index_now(application)
    panel = application.preferences.parts
    home.turns += [first]
    panel.start("media")
    assert wait_for(first.reached.is_set)
    application.folders.stop_indexing.emit()
    first.open.set()
    assert wait_for(lambda: words(panel, "media")[1] == "읽지 못했던 영상·녹음 1개를 이제 읽을 수 있습니다.")
    index_now(application)
    assert wait_for(lambda: words(panel, "media")[1] == "읽지 못했던 영상·녹음 2개를 읽었습니다.")


def test_nothing_to_hear_is_not_called_waiting(home, shop):
    for path in home.folder.glob("*.m*"):
        path.unlink()
    application = home(watch=True, transcribe=True)
    index_now(application)
    panel = application.preferences.parts
    panel.ask_both = lambda: True
    panel.start("speech")
    assert wait_for(lambda: words(panel, "speech") == ("사용 중", "지금은 받아쓸 영상·녹음이 없습니다.", []))
    assert words(panel, "media") == ("사용 중", "", [])
