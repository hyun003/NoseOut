"""첫 실행: 폴더를 고르는 창과 그 바로 뒤의 검색 창. 가짜 폴더와 가짜 엔진만 쓴다."""

import itertools
import json
import os
import subprocess
import sys
import threading
import time
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PIL import Image  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

from noseout import app, crawler, examples, firstrun, media, pace, parts, parts_panel, prefs, services, start, stats, updates  # noqa: E402
from noseout.engine import DIM  # noqa: E402
from noseout.searcher import Hit  # noqa: E402
from parts_shop import qt, shop  # noqa: E402,F401
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_unsure_rules import locked  # noqa: E402


def wait_for(condition, seconds=10):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return condition()


@pytest.fixture
def home(qt, tmp_path, monkeypatch):  # noqa: F811
    """문서, 사진, 다운로드, 바탕 화면이 있는 PC. 사진은 다른 드라이브로 옮겨 두었다."""
    places = {"문서": tmp_path / "OneDrive" / "문서", "사진": tmp_path / "D" / "내 사진", "다운로드": tmp_path / "Downloads",
              "바탕 화면": tmp_path / "Desktop"}
    for place in places.values():
        place.mkdir(parents=True)
    monkeypatch.setattr(app, "known_folder", lambda guid: next((str(places[label]) for label, one in app.KNOWN_FOLDERS.items() if one == guid), None))
    monkeypatch.setattr(app, "check_folder", lambda path: None)
    monkeypatch.setattr(services.SearchService, "start", lambda self: self.ready.emit("아직 읽은 파일이 없습니다."))
    monkeypatch.setattr(media, "usable", lambda: False)
    monkeypatch.setattr(app, "usable_ffmpeg", lambda: False)
    monkeypatch.setattr(app, "QUIET_SECONDS", 0.0)
    made = []

    def launch(**options):
        one = app.App(qt, tmp_path / "home", index_factory=options.pop("index_factory", FakeEmbedder), register_hotkey=False,
                      startup=prefs.Startup(prefs.MemoryRun(), exe=""), **options)
        if one.setup is not None:
            one.setup.drive_box.setChecked(False)                # 이 PC의 드라이브를 걷지 않는다
        made.append(one)
        one.start()
        if one.setup is not None:
            assert wait_for(one.setup.isVisible)
            assert wait_for(lambda: one._pace_known)             # 켤 때 잰 답(엔진이 없어 모름)이 늦게 와서 시험이 준 빠르기를 지우지 않게
        return one
    launch.places, launch.base, launch.settings = places, tmp_path / "home", tmp_path / "home" / "settings.json"
    yield launch
    for one in made:
        one.quit()


def fill(folder: Path, count: int, name: str = "글") -> None:
    for i in range(count):
        (folder / f"{name} {i}.txt").write_text(f"{i}번째 회의에서 정한 일정", encoding="utf-8")


def row(setup, label):
    return next(row for row in setup.rows if row.label == label)


# 고르는 창


def test_nothing_is_chosen_or_opened_before_the_user_chooses(home, monkeypatch):
    for place in home.places.values():
        fill(place, 2)
    opened, real = [], os.scandir
    monkeypatch.setattr(os, "scandir", lambda path=".": opened.append(str(path)) or real(path))
    one = home()
    setup = one.setup
    assert setup.isVisible() and [(row.label, row.path) for row in setup.rows] == [(label, str(path)) for label, path in home.places.items()]
    assert setup.chosen() == [] and not setup.ok_button.isEnabled()
    assert not wait_for(lambda: False, 0.3) and not [path for path in opened if any(str(p) in path for p in home.places.values())]
    row(setup, "문서").box.setChecked(True)
    assert setup.ok_button.isEnabled()                            # 다 세기 전에도 시작할 수 있다
    assert wait_for(lambda: "파일 2개" in row(setup, "문서").told.text())
    touched = [path for path in opened if str(home.places["사진"]) in path]
    assert not touched and not home.settings.exists()


def test_missing_and_repeated_folders_are_left_out(home, monkeypatch):
    home.places["사진"].rmdir()
    home.places["다운로드"] = home.places["문서"]                  # 같은 곳으로 옮겨 두었다
    assert [label for label, _ in app.setup_candidates()] == ["문서", "바탕 화면"]


def test_the_same_folder_written_another_way_is_one_row(home):
    """Windows가 알려 준 경로 끝에 구분자가 붙어 있어도 같은 폴더다."""
    fill(home.places["문서"], 2)
    home.places["다운로드"] = str(home.places["문서"]) + "\\"
    setup = home().setup
    assert [one.label for one in setup.rows] == ["문서", "사진", "바탕 화면"]
    row(setup, "문서").box.setChecked(True)
    assert setup.add_folder(str(home.places["문서"]) + "\\") and len(setup.rows) == 3
    assert wait_for(lambda: setup.total.text().startswith("모두 2개"))


def test_the_counts_leave_out_what_will_not_be_read(home, monkeypatch):
    place = home.places["문서"]
    fill(place, 3)
    (place / "설치.exe").write_bytes(b"x")
    (place / "영상.mp4").write_bytes(b"x")                          # FFmpeg가 없어 지금은 읽지 않는다
    (place / "node_modules").mkdir()
    fill(place / "node_modules", 5)
    found = firstrun.count(str(place), threading.Event())
    assert (found.files, found.done, found.online, found.waiting) == (3, True, 0, {"video": 1})
    monkeypatch.setattr(media, "usable", lambda: True)
    found = firstrun.count(str(place), threading.Event())
    assert found.files == 4 and not found.waiting


def test_videos_that_wait_for_a_part_are_told_apart(home):
    """부품이 없어 지금 읽지 않는 영상과 녹음도 없는 것처럼 말하지 않는다."""
    for name in ("여행.mp4", "회의.mp3", "강의.m4a"):
        (home.places["사진"] / name).write_bytes(b"x")
    setup = home().setup
    one = row(setup, "사진")
    one.box.setChecked(True)
    assert wait_for(lambda: one.count is not None and one.count.done)
    assert one.told.text() == "지금 읽을 파일이 없습니다\n영상 1개, 녹음 2개는 부품이 있어야 읽습니다"
    assert setup.total.text() == "지금 읽을 파일이 없습니다.\n영상 1개, 녹음 2개는 부품을 받으면 읽습니다."
    fill(home.places["문서"], 2)
    row(setup, "문서").box.setChecked(True)
    assert wait_for(lambda: setup.total.text().startswith("모두 2개 · ")) and setup.total.text().endswith("\n영상 1개, 녹음 2개는 부품을 받으면 읽습니다.")


def test_the_number_only_grows_while_counting(home, monkeypatch):
    """세는 동안의 수도 마지막 수와 같은 기준이다: 부품을 기다리는 영상, Git이 무시할 수 있는 파일, 기계가 만든 그림 묶음은 처음부터 넣지 않는다."""
    place = home.places["문서"]
    (place / "가 묶음").mkdir()
    for i in range(crawler.DATASET_MINIMUM):
        (place / "가 묶음" / f"{i:08}.jpg").touch()
    (place / "나 저장소" / ".git").mkdir(parents=True)
    (place / "나 저장소" / ".gitignore").write_text("*.txt\n", encoding="utf-8")
    fill(place / "나 저장소", 70)
    for i in range(90):
        (place / f"다 {i}.mp4").touch()
    (place / "라 사진").mkdir()
    for i in range(70):
        (place / "라 사진" / f"가족 {i}.jpg").touch()
    fill(place, 150, "마")
    ticks, repos = itertools.count(), crawler._GitRules.repos
    monkeypatch.setattr(crawler, "clock", lambda: next(ticks) * 10.0)        # 볼 때마다 알린다
    # 시험 폴더가 어느 저장소 안에 있으면 Git이 무시할 수 있는 파일뿐이라 끝까지 0개다. 그 저장소는 없는 것으로 한다
    monkeypatch.setattr(crawler._GitRules, "repos", lambda self, folder: tuple(one for one in repos(self, folder) if Path(one).is_relative_to(place)))
    told = []
    found = firstrun.count(str(place), threading.Event(), lambda now: told.append(now.files))
    assert found.files == 220 and found.waiting == {"video": 90}
    assert told == sorted(told) and told[-1] <= 220 and len({*told} - {0}) > 1, told


def test_reopening_keeps_the_choice_and_counts_again(home, monkeypatch):
    """[나중에]나 X로 닫으면 세기를 그만둔다. 다시 열면 고른 것은 그대로이고 새로 센다."""
    place = home.places["문서"]
    fill(place, 1)
    one = home()
    setup = one.setup
    row(setup, "문서").box.setChecked(True)
    assert wait_for(lambda: setup.total.text().startswith("모두 1개"))
    setup.close()
    fill(place, 3)
    one.go("folders")
    assert setup.isVisible() and row(setup, "문서").box.isChecked() and wait_for(lambda: setup.total.text().startswith("모두 3개"))
    # 세는 중에 닫았다
    real = firstrun.count
    monkeypatch.setattr(firstrun, "count", lambda folder, stop, tell: (tell(firstrun.Count(files=7)), stop.wait(20), real(folder, threading.Event(), tell))[-1])
    row(setup, "사진").box.setChecked(True)
    assert wait_for(lambda: row(setup, "사진").told.text() == "세는 중 · 7개")
    setup.later_button.click()
    monkeypatch.setattr(firstrun, "count", real)
    one.go("folders")
    assert wait_for(lambda: row(setup, "사진").told.text() == "읽을 파일이 없습니다" and setup.total.text().startswith("모두 3개"))


def test_a_very_deep_folder_is_walked(home, monkeypatch):
    """폴더를 아주 깊이 겹쳐도 세고 읽는다. 여기서는 긴 경로를 못 여는 PC에서도 되게 60겹으로 하고, 대신 재귀 한도를 낮춘다."""
    place = deep = home.places["다운로드"] / "d"
    place.mkdir()
    (place / "requirements.txt").write_text("x", encoding="utf-8")        # Git 저장소가 아닌 프로젝트: .gitignore를 위에서부터 읽는다
    (place / ".gitignore").write_text("*.log\n", encoding="utf-8")
    for _ in range(45):
        deep = deep / "x"
        deep.mkdir()
    (deep / "끝.txt").write_text("끝", encoding="utf-8")
    limit, out = sys.getrecursionlimit(), []

    def work():
        try:
            out.append([Path(found.path).name for found in crawler.crawl([place]).files])
            out.append(firstrun.count(str(place), threading.Event()).files)
            out.append([Path(found.path).name for found in crawler.crawl_targets([place], [place / "x"])[0].files])
        except RecursionError as error:
            out.append(error)
    for git in (crawler.GIT, None):                                   # Git이 없는 PC에서는 규칙을 직접 읽는다
        monkeypatch.setattr(crawler, "GIT", git)
        out.clear()
        thread = threading.Thread(target=work)
        sys.setrecursionlimit(75)
        try:
            thread.start()
            thread.join()
        finally:
            sys.setrecursionlimit(limit)
        assert out == [["끝.txt"], 1, ["끝.txt"]]


@pytest.mark.skipif(crawler.GIT is None or os.name != "nt", reason="git not installed, or not Windows file locks")
def test_what_may_be_ignored_is_not_counted_because_it_will_not_be_read(home):
    """Git이 무시하는 것이 확실한 문서도, 무시하는지 알 수 없는 문서(규칙을 읽지 못한 폴더)도 읽지 않으므로 세지 않는다."""
    place = home.places["문서"]
    fill(place, 2)
    subprocess.run([crawler.GIT, "init", "-q", str(place)], check=True, capture_output=True)
    (place / ".gitignore").write_text("비공개/\n", encoding="utf-8")
    for name in ("비공개", "모름"):
        (place / name).mkdir()
        fill(place / name, 3)
    assert firstrun.count(str(place), threading.Event()).files == 5
    (place / "모름" / ".gitignore").write_text("*.log\n", encoding="utf-8")
    with locked(place / "모름" / ".gitignore"):                     # 다른 프로그램이 쓰고 있어 규칙을 읽지 못한다
        found = firstrun.count(str(place), threading.Event())
        assert found.files == len(crawler.crawl([str(place)]).files) == 2 and not found.problem
    assert firstrun.count(str(place), threading.Event()).files == 5


def test_unchecking_stops_at_once_and_late_answers_are_ignored(home, monkeypatch):
    fill(home.places["문서"], 2)
    started, stopped = threading.Event(), threading.Event()

    def slow(folder, stop, tell=lambda found: None):
        tell(firstrun.Count(files=41_000))
        started.set()
        stop.wait(20)
        stopped.set()
        raise crawler.Stopped
    monkeypatch.setattr(firstrun, "count", slow)
    setup = home().setup
    one = row(setup, "문서")
    one.box.setChecked(True)
    assert started.wait(5) and wait_for(lambda: one.told.text() == "세는 중 · 41,000개")
    assert "지금까지 41,000개" in setup.total.text() and "다 세지 않아도 시작할 수 있습니다" in setup.total.text()
    began = time.monotonic()
    one.box.setChecked(False)
    assert stopped.wait(2) and time.monotonic() - began < 1
    assert one.told.text() == "" and not wait_for(lambda: one.told.text(), 0.2)


def test_closing_while_counting_does_not_wait(home, monkeypatch):
    """답이 없는 드라이브를 세는 중에 닫고 앱을 끈다."""
    stuck = threading.Event()
    monkeypatch.setattr(firstrun, "count", lambda *a: stuck.wait(15) or firstrun.Count(done=True))
    one = home()
    for each in one.setup.rows:
        each.box.setChecked(True)
    began = time.monotonic()
    one.setup.later_button.click()
    assert time.monotonic() - began < 1 and not one.setup.isVisible()
    one.quit()
    assert time.monotonic() - began < 6
    stuck.set()


def test_a_folder_that_cannot_be_opened_says_so_in_its_row(home, monkeypatch):
    home.places["다운로드"].rmdir()
    found = firstrun.count(str(home.places["다운로드"]), threading.Event())           # 고르는 사이 없어졌다
    assert found.done and found.problem == "이 폴더를 열 수 없습니다"
    monkeypatch.setattr(crawler, "crawl", lambda *a, **k: (_ for _ in ()).throw(PermissionError(13, "거부")))
    setup = home().setup
    one = row(setup, "문서")
    one.box.setChecked(True)
    assert wait_for(lambda: one.told.text() == "이 폴더를 열 수 없습니다")
    assert setup.total.text() == "폴더를 열 수 없어 다 세지 못했습니다."                  # 빈 폴더라고 하지 않는다


def test_what_could_not_be_opened_inside_is_not_called_empty(home, monkeypatch):
    place = home.places["문서"]
    (place / "잠긴 곳").mkdir()
    real = os.scandir

    def scandir(path="."):
        if os.path.basename(path) == "잠긴 곳":
            raise PermissionError(13, "거부")
        return real(path)
    monkeypatch.setattr(os, "scandir", scandir)
    setup = home().setup
    one = row(setup, "문서")
    one.box.setChecked(True)
    assert wait_for(lambda: one.told.text() == "다 세지 못했습니다\n확인하지 못한 1개는 빼고")
    assert setup.total.text() == "폴더를 열 수 없어 다 세지 못했습니다."
    fill(place, 2)
    one.box.setChecked(False)
    one.box.setChecked(True)
    assert wait_for(lambda: one.told.text() == "파일 2개\n확인하지 못한 1개는 빼고") and setup.total.text().endswith("확인하지 못한 곳은 빼고 셌습니다.")


def test_a_hundred_thousand_files_do_not_block_the_window(home, monkeypatch):
    """폴더를 십만 개로 만드는 대신 걷는 함수가 십만 개를 천천히 내놓는다. 그동안 창은 계속 대답한다."""
    def crawl(roots, watching=None, **options):
        found = crawler.CrawlResult()
        for i in range(100_000):
            found.files.append(crawler.Found(f"D:\\x\\{i}.txt", "doc", 1000, 0.0, i, 0))
            if i % 200 == 0:
                watching(found)
                time.sleep(0.002)
        return found
    monkeypatch.setattr(crawler, "crawl", crawl)
    setup = home().setup
    setup.set_probe(pace.FAST)
    one, longest, before = row(setup, "문서"), 0.0, (began := time.monotonic())
    one.box.setChecked(True)
    while one.count is None or not one.count.done:
        QApplication.processEvents()
        now = time.monotonic()
        longest, before = max(longest, now - before), now
        assert now - began < 30
        time.sleep(0.001)
    assert longest < 0.3 and one.told.text().startswith("파일 100,000개 · 약 ")


def test_folders_inside_each_other_are_counted_once(home):
    fill(home.places["문서"], 2)
    inner = home.places["문서"] / "안"
    inner.mkdir()
    fill(inner, 3)
    setup = home().setup
    setup.set_probe(pace.FAST)
    row(setup, "문서").box.setChecked(True)
    assert setup.add_folder(str(inner)) and setup.add_folder(str(inner)) and len(setup.rows) == 5
    assert wait_for(lambda: setup.total.text().startswith("모두 5개"))
    assert all(each.box.isChecked() for each in setup.rows if each.path in (str(inner), str(home.places["문서"])))


def test_a_folder_chosen_inside_one_that_is_left_out_is_added(home):
    """바깥 폴더에서는 들어가지 않는 곳도 따로 고르면 읽는다. 합계는 실제로 읽을 수와 같다."""
    place = home.places["문서"]
    fill(place, 2)
    for inner, many in (("node_modules", 4), ("안", 3)):
        (place / inner / "더 안").mkdir(parents=True)
        fill(place / inner, 1)
        fill(place / inner / "더 안", many)
    setup = home().setup
    row(setup, "문서").box.setChecked(True)
    folders = [str(place / "node_modules" / "더 안"), str(place / "안"), str(place / "안" / "더 안")]
    assert all(setup.add_folder(folder) for folder in folders)
    assert wait_for(lambda: all(each.count is not None and each.count.done for each in setup.rows if each.box.isChecked()))
    assert setup.total.text().startswith("모두 10개 · ")
    assert len({found.path for found in crawler.crawl([str(place), *folders]).files}) == 10


def test_the_estimate_is_honest(home):
    fill(home.places["문서"], 2)
    setup = home().setup
    row(setup, "문서").box.setChecked(True)
    assert wait_for(lambda: row(setup, "문서").count is not None and row(setup, "문서").count.done)
    setup.probe, setup.probing = None, True
    setup._tell()
    assert "셈하는 중" in setup.total.text() and "분" not in row(setup, "문서").told.text()
    setup.set_probe(None)                                         # 재지 못했다
    assert "시작하고 몇 분 뒤에 알려 드립니다" in setup.total.text()
    setup.set_probe(pace.FAST)
    assert setup.total.text() == "모두 2개 · 1분 안쪽" and row(setup, "문서").told.text() == "파일 2개 · 1분 안쪽"


def test_by_keyboard(home):
    fill(home.places["사진"], 1)
    setup = home().setup
    setup.activateWindow()
    setup.rows[0].box.setFocus()
    reached = []
    for _ in range(9):
        reached.append(setup.focusWidget())
        QTest.keyClick(setup.focusWidget(), Qt.Key.Key_Tab)
    assert [each.box for each in setup.rows] == reached[:4] and {setup.add_button, setup.drive_box, setup.later_button} <= set(reached)
    setup.rows[1].box.setFocus()
    QTest.keyClick(setup.rows[1].box, Qt.Key.Key_Space)
    assert setup.chosen() == [str(home.places["사진"])] and setup.rows[1].box.accessibleName().startswith("사진, ")
    assert wait_for(lambda: "파일" in setup.rows[1].box.accessibleDescription() or "읽을 파일" in setup.rows[1].box.accessibleDescription())


def test_only_folders_and_names_are_asked_here(home):
    """부품과 새 버전은 여기서 묻지 않는다."""
    setup = home().setup
    text = " ".join(label.text() for label in setup.findChildren(QLabel))
    assert "MB" not in text and "FFmpeg" not in text and "새 버전" not in text and setup.drive_box.text().endswith("파일 이름으로도 찾기")


# 시작한 뒤


class Meaning(FakeEmbedder):
    """뜻이 있는 가짜 엔진: 같은 말(TOPICS)이 든 글끼리만 가깝다."""
    TOPICS = ("회의", "바다", "산행", "음식", "오류")

    def _about(self, at: int, text: str):
        rng = np.random.default_rng(zlib.crc32(text.encode("utf-8")))
        base = np.random.default_rng(1000 + at).normal(size=DIM) if at >= 0 else 0
        vector = (base + (0.5 if at >= 0 else 1) * rng.normal(size=DIM)).astype(np.float32)
        return vector / np.linalg.norm(vector)

    def embed_texts(self, texts):
        return np.stack([self._about(next((at for at, topic in enumerate(self.TOPICS) if topic in text), -1), text) for text in texts])

    def embed_image(self, path, budget=280):
        """단색 그림: 어느 말과도 멀다."""
        vector = -sum(self._about(at, "") for at in range(len(self.TOPICS)))
        return vector / np.linalg.norm(vector)

    def close(self):
        pass


@pytest.fixture
def searching(home, monkeypatch):
    """검색 엔진까지 있는 앱: 실제 검색과 같은 길로 찾는다."""
    def start(self):           # 이름이 같아야 찾기 스레드에서 불린다. 다르면 화면 스레드가 연 색인을 찾기 스레드가 쓰지 못할 때가 있다
        self.embedder = Meaning()
        self._open()
    monkeypatch.setattr(services.SearchService, "start", start)
    monkeypatch.setattr(examples, "REST", 0)          # 느린 PC에서는 쉬는 동안이 시험보다 길다. 쉬는 것은 test_start가 본다
    return home


def pictures(folder: Path, count: int) -> None:
    for i in range(count):
        Image.new("RGB", (800, 600), (200, 40 * i, 90)).save(folder / f"그림 {i}.png")


def offered(one) -> list[str]:
    return [link.text() for link in one.window.empty.links] if one.window.empty.isVisible() else []


def settled(one) -> bool:
    """다 읽고, 다 세고, 예시도 다 확인했다."""
    return (not one.index_active and not one._stats_busy and one.name_job["state"] != "running" and bool(one.last_stats.get("ai", {}).get("done"))
            and not one.examples._asked)


def begin(home, label: str = "문서"):
    one = home(index_factory=Meaning)
    row(one.setup, label).box.setChecked(True)
    one.setup.ok_button.click()
    assert wait_for(lambda: settled(one), 20) and not wait_for(lambda: False, 0.5)
    return one


def test_every_example_finds_something_when_it_is_pressed(searching):
    """읽은 종류만 보고 권하지 않는다: 산행 글과 단색 그림뿐이면 바다 사진도 회의 일정도 권하지 않는다. 권한 것은 누르면 결과가 나온다."""
    place = searching.places["문서"]
    for i in range(25):
        (place / f"글 {i}.txt").write_text(f"{i}번째 겨울 산행에서 눈을 밟으며 걸은 이야기", encoding="utf-8")
    pictures(place, 5)
    one = begin(searching)
    assert wait_for(lambda: offered(one))
    shown = offered(one)
    assert {"doc", "image"} <= set(one.last_stats["ai"]["kinds"]) and "바다에서 찍은 사진" not in shown and "회의에서 정한 일정" not in shown
    one.settings.searches = -10                                   # 여러 번 눌러 보는 동안 사라지지 않게
    for text in shown:
        next(link for link in one.window.empty.links if link.text() == text).click()
        assert wait_for(lambda: one.window.content_state == "done" and one.window.hits), text
        one.window.box.clear()
        assert wait_for(lambda: offered(one) == shown)


def test_an_example_about_what_was_read_is_offered(searching):
    fill(searching.places["문서"], 4)
    for i in range(25):
        (searching.places["문서"] / f"산 {i}.txt").write_text(f"{i}번째 겨울 산행 이야기", encoding="utf-8")
    one = begin(searching)
    assert wait_for(lambda: "회의에서 정한 일정" in offered(one))
    next(link for link in one.window.empty.links if link.text() == "회의에서 정한 일정").click()
    assert wait_for(lambda: one.window.content_state == "done" and len(one.window.hits) >= 4)
    assert all(hit.path.endswith(".txt") for hit in one.window.hits)


def test_examples_that_no_longer_find_anything_leave(searching):
    """파일이 지워지거나 폴더를 빼면 그 예시는 더 보이지 않는다."""
    fill(searching.places["문서"], 30)
    (searching.places["사진"] / "메모.txt").write_text("아무 말이나 적은 글", encoding="utf-8")
    one = begin(searching)
    assert wait_for(lambda: "회의에서 정한 일정" in offered(one))
    assert one._change_scope(folders=[str(searching.places["사진"])])
    assert "회의에서 정한 일정" not in offered(one)               # 확인하지 못한 것을 그사이에도 보이지 않는다
    assert wait_for(lambda: not one._stats_busy) and not wait_for(lambda: "회의에서 정한 일정" in offered(one), 0.5)


def test_checking_examples_gives_way_to_a_search(searching):
    """확인하는 사이 쓰기 시작하면 남은 확인을 그만둔다: 검색 앞에 확인이 줄을 서지 않는다. 칸을 비우면 이어서 한다."""
    fill(searching.places["문서"], 30)
    one = begin(searching)
    assert wait_for(lambda: offered(one))
    order, gate, real = [], threading.Event(), Meaning.embed_texts

    def slow(texts):
        order.append(texts[0])
        gate.wait(5)
        return real(one.search.embedder, texts)
    one.search.embedder.embed_texts = slow
    one.search._example_vectors.clear()
    one.examples.forget()
    assert wait_for(lambda: len(order) == 1)                      # 첫 예시를 확인하는 중이다
    one.window.box.setText("산행")
    assert wait_for(lambda: one.search.latest == one.window.request and one.window.text == "산행")
    gate.set()
    assert wait_for(lambda: one.window.content_state == "done")
    assert len(order) == 2 and "산행" in order[1]                 # 바로 다음이 사람의 검색이다
    one.window.box.clear()
    assert wait_for(lambda: "회의에서 정한 일정" in offered(one))      # 그만둔 확인을 이어서 한다


def test_a_long_check_is_cut_short_by_a_search(searching, monkeypatch):
    """목록이 아주 커서 확인 하나가 오래 걸려도, 쓰기 시작하면 조회 도중에 그만둔다."""
    fill(searching.places["문서"], 30)
    one = begin(searching)
    assert wait_for(lambda: offered(one))
    searcher, real, going = one.search.searcher, one.search.searcher.search, threading.Event()
    endless = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 4000000000) SELECT count(*) FROM n"

    def search(text, *args, **options):
        if options.get("limit") == 1:
            going.set()
            searcher.store.db.execute(endless).fetchone()
        return real(text, *args, **options)
    monkeypatch.setattr(searcher, "search", search)
    one.examples._rest_until = 0
    one.examples.forget()
    assert wait_for(going.is_set)
    one.window.box.setText("회의")
    assert wait_for(lambda: one.window.content_state == "done" and one.window.hits, 5)


def test_examples_are_checked_again_without_asking_the_engine(searching, monkeypatch):
    """읽는 동안 몇 초마다 다시 확인해도 예시 글은 한 번만 셈한다: 읽기와 엔진을 다투지 않는다."""
    fill(searching.places["문서"], 30)
    asked, real = [], Meaning.embed_texts
    monkeypatch.setattr(Meaning, "embed_texts", lambda self, texts: asked.extend(texts) or real(self, texts))
    one = begin(searching)
    assert wait_for(lambda: offered(one))
    for _ in range(3):
        one._search_refreshed("찾을 수 있는 파일 30개")
        assert wait_for(lambda: not one.examples._asked)
    once = [text for text in asked if text.startswith("task: search result")]
    assert once and len(once) == len(set(once)) and offered(one)


def test_from_the_first_window_to_the_first_result(searching):
    home = searching
    fill(home.places["문서"], 30)
    one = home(index_factory=Meaning)
    row(one.setup, "문서").box.setChecked(True)
    one.setup.ok_button.click()
    window = one.window
    assert window.isVisible() and not one.setup.isVisible() and one.index_active
    assert one.settings.folders == [str(home.places["문서"])] and home.settings.exists()
    assert wait_for(lambda: not one.index_active and one.last_stats.get("ai", {}).get("done") == 30, 40)
    assert wait_for(lambda: window.jobs.isHidden())               # 끝나면 조용히 사라진다
    assert wait_for(lambda: window.empty.isVisible() and "회의에서 정한 일정" in [link.text() for link in window.empty.links])
    link = next(link for link in window.empty.links if link.text() == "회의에서 정한 일정")
    link.click()
    assert window.box.text() == "회의에서 정한 일정"
    assert wait_for(lambda: window.content_state == "done" and len(window.hits) >= 20)        # 누르면 실제로 찾는다
    one.quit()
    again = home()
    assert again.setup is None and again.settings.searches == 1


def test_what_was_typed_while_reading_is_answered_by_itself(home):
    """시작하자마자 친 말: 아직 아무것도 읽지 않아 비어 있다가, 읽은 것이 생기면 다시 치지 않아도 나온다. 이미 나온 결과는 바꾸지 않는다."""
    one = home()
    window, asked = one.window, []
    window.query.connect(lambda request, text: asked.append((request, text)))
    window.engine_ready = True
    window.box.setText("회의 일정")
    assert wait_for(lambda: asked == [(window.request, "회의 일정")])
    one._search_refreshed("찾을 수 있는 파일 1개")
    assert len(asked) == 1                                         # 아직 답을 기다리는 중이다
    window.show_results(window.request, "회의 일정", [])
    one._search_refreshed("찾을 수 있는 파일 1개")
    assert asked == [(window.request, "회의 일정")] * 2
    window.show_results(window.request, "회의 일정", [Hit("C:\\x\\글.txt", "doc", 0.9, None, None, None, "s", 1, 0.0, "일정", {})])
    one._search_refreshed("찾을 수 있는 파일 9개")
    assert len(asked) == 2 and len(window.hits) == 1


def test_the_last_count_is_not_told_after_reading_ends(home):
    """작업이 끝난 바로 뒤에는 끝나기 전에 센 남은 수밖에 없다. 다시 셀 때까지 아무 말도 하지 않는다."""
    fill(home.places["문서"], 30)
    one = home()
    row(one.setup, "문서").box.setChecked(True)
    told, tell = [], one.window.jobs.show_doing
    one.window.jobs.show_doing = lambda doing: (told.append(doing.text), tell(doing))
    one.setup.ok_button.click()
    assert wait_for(lambda: not one.index_active and not one._stats_busy and one.last_stats.get("ai", {}).get("done") == 30)
    assert told and not [text for text in told if "아직" in text]


def test_examples_go_away_after_a_few_searches(searching, monkeypatch):
    """세 번 찾고 칸을 비우면 바로 없다. 다시 세기를 기다리지 않는다."""
    home = searching
    fill(home.places["문서"], 30)
    one = begin(home)
    monkeypatch.setattr(one, "refresh_stats", lambda: None)
    for i in range(start.EXAMPLES_UNTIL):
        assert wait_for(lambda: offered(one)), i                  # 두 번까지는 다시 보인다
        one.window.box.setText(f"찾기 {i}")
        assert wait_for(lambda: one.settings.searches == i + 1)
        one.window.box.clear()
        assert wait_for(lambda: one.window.text == "" and one.window.content_state == "idle")
    assert offered(one) == [] and not wait_for(lambda: offered(one), 0.3)
    assert json.loads(home.settings.read_text(encoding="utf-8"))["searches"] == start.EXAMPLES_UNTIL


def test_later_means_only_when_asked_for(home):
    one = home()
    one.setup.later_button.click()
    window = one.window
    window.summon()
    assert home.settings.exists() and wait_for(lambda: window.empty.isVisible())
    assert window.empty.text.text() == "찾을 폴더를 아직 고르지 않았습니다." and window.empty.button.text() == "폴더 고르기"
    window.empty.button.click()
    assert one.setup.isVisible()                                  # 첫 실행 창을 다시 연다
    one.setup.later_button.click()
    one.quit()
    again = home()
    again.window.summon()
    assert again.setup is None and wait_for(lambda: again.window.empty.isVisible())      # 다시 켜도 먼저 묻지 않는다
    again.window.empty.button.click()
    row(again.setup, "문서").box.setChecked(True)
    again.setup.ok_button.click()
    assert again.settings.folders == [str(home.places["문서"])] and wait_for(lambda: not again.window.index_info.get("nothing"))


def test_quitting_right_after_the_start_goes_on_next_time(home):
    fill(home.places["문서"], 40)

    class Slow(FakeEmbedder):
        def embed_texts(self, texts):
            time.sleep(0.05)
            return super().embed_texts(texts)
    one = home(index_factory=Slow)
    row(one.setup, "문서").box.setChecked(True)
    one.setup.ok_button.click()
    began = time.monotonic()
    one.quit()
    assert time.monotonic() - began < 8
    again = home()
    assert again.setup is None and again.settings.folders == [str(home.places["문서"])]
    assert wait_for(lambda: again.last_stats.get("ai", {}).get("done") == 40, 20)


def test_old_settings_never_see_the_window(home):
    """옛 버전이 쓴 파일: 첫 실행 창도, 예시도 나오지 않는다."""
    home.base.mkdir()
    home.settings.write_text(json.dumps({"folders": [str(home.places["문서"])], "hotkey": "Ctrl+Alt+K", "theme": "dark"}), encoding="utf-8")
    fill(home.places["문서"], 1)
    one = home()
    assert one.setup is None and one.settings.searches == start.EXAMPLES_UNTIL and one.settings.theme == "dark"
    assert wait_for(lambda: one.window.update_line.isVisible())         # 한 번에 한 줄: 쓰던 사람에게는 새 버전을 먼저 묻는다
    one.window.update_line.no.click()
    assert wait_for(lambda: "아직 읽지 않은 폴더가 1개" in one.window.jobs.text.text())
    one.window.jobs.button.click()                                # [이어서 읽기]
    assert wait_for(lambda: one.last_stats.get("ai", {}).get("done") == 1)
    assert not wait_for(lambda: one.window.examples, 0.2)


def test_an_older_version_can_read_what_this_one_saves(tmp_path):
    """새로 생긴 값은 더한 것뿐이다: 옛 버전은 모르는 이름을 지나치고, 있던 값의 꼴은 그대로다."""
    path = tmp_path / "settings.json"
    app.Settings(["D:\\docs"], searches=2, parts_later=["media"]).save(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    old = {"folders": list, "hotkey": str, "exclusions": list, "watch": bool, "code_folders": list, "code_editor": str, "name_folders": list,
           "extra_files": list, "name_method": str, "launch_at_login": bool, "start_in_tray": bool, "theme": str, "result_view": str,
           "window_small": list, "window_large": list, "transcribe": bool, "update_check": str}
    assert all(isinstance(data[name], kind) for name, kind in old.items())
    for broken in ({"searches": "x"}, {"searches": -3}, {"parts_later": "media"}, {"parts_later": [1, "모르는 것", "speech"]}):
        path.write_text(json.dumps({**data, **broken}), encoding="utf-8")
        read = app.Settings.load(path)
        assert read.folders == ["D:\\docs"] and isinstance(read.searches, int) and read.searches >= 0
        assert all(isinstance(name, str) for name in read.parts_later)


# 부품을 묻는 줄


@pytest.fixture
def asked(home, shop, monkeypatch):  # noqa: F811
    """영상이 든 폴더를 고른 뒤. FFmpeg는 가짜 가게에서 받는다."""
    monkeypatch.setattr(media, "ROOT", shop.root)
    monkeypatch.setattr(media.programs, "find", lambda tool: None)
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)
    monkeypatch.setattr(app, "usable_ffmpeg", parts_panel.usable_ffmpeg)
    monkeypatch.setattr(media, "_takes_open_files", lambda tool: True)
    fill(home.places["사진"], 1)
    for i in range(3):
        (home.places["사진"] / f"가족 {i}.mp4").write_bytes(b"video")

    def launch():
        one = home()
        panel = one.preferences.parts
        panel.root = panel.receiver.root = shop.root
        panel.receiver.fetcher = shop.fetch
        panel.refresh()
        return one
    return launch


def test_parts_are_asked_for_in_one_line_when_there_are_videos(asked, home, shop):  # noqa: F811
    one = asked()
    window = one.window
    row(one.setup, "사진").box.setChecked(True)
    one.setup.ok_button.click()
    line = window.ask
    assert wait_for(lambda: line.isVisible())
    size = parts_panel.megabytes(parts.PARTS["ffmpeg"].size)
    assert line.text.text() == f"영상이 3개 있습니다. 장면으로도 찾으려면 {size}를 받아야 합니다."
    assert line.get.isVisible() and line.later.isVisible() and not window.update_line.isVisible() and not shop.asked
    line.source.click()                                           # 받기 전에 출처와 라이선스를 본다
    assert one.preferences.isVisible() and one.preferences.tab() == "media"
    line.later.click()
    assert not line.isVisible() and one.settings.parts_later == ["media"]
    one.quit()
    again = asked()
    again.window.summon()
    assert wait_for(lambda: again.last_stats.get("ai", {}).get("media", {}).get("video") == 3)
    assert not wait_for(lambda: again.window.ask.isVisible(), 0.3)      # 다시 묻지 않는다
    assert again.preferences.parts.cards["media"].get_button.isVisibleTo(again.preferences.parts)      # 설정에서는 언제든
    assert not shop.asked


def test_losing_the_network_while_receiving_says_so_and_goes_on(asked, home, shop):  # noqa: F811
    from parts_shop import cut, status

    one = asked()
    row(one.setup, "사진").box.setChecked(True)
    one.setup.ok_button.click()
    line = one.window.ask
    assert wait_for(lambda: line.isVisible())
    shop.acts = [cut(200_000), status(500), status(500), status(500)]
    line.get.click()
    assert wait_for(lambda: one.preferences.parts.busy) and wait_for(lambda: not one.preferences.parts.busy, 20)
    panel = one.preferences.parts
    assert line.isVisible() and line.get.text() == "이어서 받기"           # 받다 만 것이 있다: 남은 만큼만 받는다
    left = parts_panel.megabytes(parts.PARTS["ffmpeg"].size - parts.part_received(parts.PARTS["ffmpeg"], shop.root))
    assert line.text.text() == f"{panel.notes['media']} 남은 크기는 {left}입니다."
    line.get.click()
    assert wait_for(lambda: not one.preferences.parts.busy and parts.state(parts.PARTS["ffmpeg"], shop.root) == parts.READY, 20)
    assert wait_for(lambda: line.now.key != "media")
    assert any(request[1].get("Range") for request in shop.asked)       # 이어 받았다


def test_the_new_version_line_waits_for_the_parts_line(asked, home, shop, monkeypatch):  # noqa: F811
    one = asked()
    row(one.setup, "사진").box.setChecked(True)
    one.setup.ok_button.click()
    assert wait_for(lambda: one.window.ask.isVisible())
    monkeypatch.setattr(one.updates, "question", lambda: True)
    one.updates.changed.emit()
    assert one.window.ask.isVisible() and one.window.update_line.isHidden() and one.settings.update_asks == 0
    one.window.ask.later.click()
    assert wait_for(lambda: one.window.update_line.isVisible()) and one.window.ask.isHidden() and one.settings.update_asks == 1


@pytest.fixture
def lines(home, monkeypatch):
    """부품 줄, 새 버전 줄, 진행 줄, 남은 안내를 마음대로 켜고 끈다. 보이는 줄의 이름들을 준다."""
    (home.base / "빈").mkdir(parents=True)
    app.Settings(folders=[str(home.base / "빈")], watch=False).save(home.settings)
    on = {"reading": False, "parts": False, "version": False, "left": False}
    monkeypatch.setattr(updates.Updates, "question", lambda self: on["version"])
    one = home()
    window = one.window
    window.show()
    assert wait_for(lambda: one._counted and not one.index_active and one.name_job["state"] not in ("checking", "running"))
    monkeypatch.setattr(one, "_doing", lambda: start.Doing("3개 중 1개를 읽었습니다", "pause") if on["reading"]
                        else start.Doing("아직 다 읽지 않은 파일이 3개 있습니다", "read") if on["left"] else start.Doing())
    monkeypatch.setattr(start, "parts_question", lambda *a: start.Ask("media", "영상이 3개 있습니다.") if on["parts"] else start.Ask())

    def seen(**change):
        on.update(change)
        one._ask_parts()
        for _ in range(3):
            QApplication.processEvents()
        return [name for name, line in (("jobs", window.jobs), ("ask", window.ask), ("update", window.update_line)) if line.isVisible()]
    seen.app = one
    seen(**on)
    return seen


@pytest.mark.parametrize("order", list(itertools.permutations(("reading", "parts", "version"))))
def test_only_one_line_is_shown_whatever_comes_first(lines, order):
    """셋이 어떤 차례로 생겨도 하나만 보인다: 읽는 중, 부품, 새 버전의 차례로. 가려진 동안은 물은 것이 아니다."""
    rank = {"reading": "jobs", "parts": "ask", "version": "update"}
    there, counted = [], 0
    for name in order:
        there.append(name)
        first = next(each for each in rank if each in there)
        counted = counted or int(first == "version")
        assert lines(**{name: True}) == [rank[first]] and lines.app.settings.update_asks == counted
    assert lines(reading=False) == ["ask"] and lines(parts=False) == ["update"]           # 앞의 것이 사라지면 다음 것
    assert lines.app.settings.update_asks == 1


def test_what_is_left_over_waits_for_the_questions(lines):
    """일이 끝난 뒤에 남은 안내는 치울 수 없다. 앞에 두면 답을 기다리는 줄이 나오지 못한다."""
    assert lines(left=True) == ["jobs"]
    assert lines(version=True) == ["update"] and lines(parts=True) == ["ask"] and lines(parts=False) == ["update"]
    assert lines(version=False) == ["jobs"]


def test_a_question_does_not_flash_between_two_jobs(lines, monkeypatch):
    monkeypatch.setattr(app, "QUIET_SECONDS", 0.5)
    assert lines(reading=True, version=True) == ["jobs"]
    assert lines(reading=False) == [] and lines(reading=True) == ["jobs"] and lines.app.settings.update_asks == 0
    assert lines(reading=False) == [] and wait_for(lambda: lines.app.window.update_line.isVisible(), 3)
    assert lines.app.settings.update_asks == 1


def test_a_button_does_what_it_said_when_it_was_pressed(lines, monkeypatch):
    """누르고 있는 동안 줄의 질문이나 일이 바뀌어도, 손을 뗄 때 바뀐 것을 하지 않는다."""
    window, panel, got = lines.app.window, lines.app.preferences.parts, []
    monkeypatch.setattr(panel, "start", got.append)
    monkeypatch.setattr(lines.app, "_save_updates", lambda keep=False, **fields: got.append(fields) or True)
    monkeypatch.setattr(lines.app, "_one_line", lambda: None)
    ask, left = window.ask, Qt.MouseButton.LeftButton

    def press(button, change):
        QTest.mousePress(button, left)
        change()
        QTest.mouseRelease(button, left)
        out, got[:] = list(got), []
        return out
    ask.allow(True)
    for button, did in ((ask.get, ["media"]), (ask.later, [{"parts_later": ["media"]}])):
        ask.show_ask(start.Ask("media", "영상이 3개 있습니다."))
        QApplication.processEvents()
        assert press(button, lambda: ask.show_ask(start.Ask("speech", "녹음이 3개 있습니다."))) == did
    # 지금 하는 일의 단추
    monkeypatch.setattr(lines.app, "go", got.append)
    window.jobs.pressed.connect(got.append)
    window.jobs.show_doing(start.Doing("5개 중 1개를 읽었습니다", "pause"))
    QApplication.processEvents()
    assert set(press(window.jobs.button, lambda: window.jobs.show_doing(start.Doing("읽지 못한 파일이 1개 있습니다", "status")))) == {"pause"}
    # 알림과 빈자리의 단추
    window.notice.say("hotkey", "알림", "hotkey")
    window.notice.pressed.connect(got.append)
    QApplication.processEvents()
    assert set(press(window.notice.rows["hotkey"][2], lambda: window.notice.say("hotkey", "알림", "folders"))) == {"hotkey"}


def test_pausing_what_has_just_ended_does_not_hold_the_next_job(home):
    """[잠시 멈춤]을 누르는 사이에 다 읽었다. 다음에 읽을 때 멈춘 채 시작하지 않는다."""
    one = home(setup=False)
    one.go("pause")
    assert not one.ai_job.get("pausing") and not one.indexing._pause


def test_the_query_gets_the_keys_when_a_line_goes_away(lines):
    lines(parts=True)
    window = lines.app.window
    window.activateWindow()
    window.ask.get.setFocus()
    lines(reading=True)
    assert window.focusWidget() is window.box


# 빼고 되돌리기


def scans(one):
    """이름을 모을 범위로 넘긴 것들."""
    seen = []
    one.name_scan_with.connect(lambda folders, exclusions, code, names, options: seen.append((list(folders), list(code), list(names), options["hold"])))
    return seen


def test_removing_a_folder_can_be_undone_without_reading_again(home):
    read = []

    class Counting(FakeEmbedder):
        def embed_texts(self, texts):
            read.extend(texts)
            return super().embed_texts(texts)
    fill(home.places["문서"], 5)
    fill(home.places["사진"], 1)
    one = home(index_factory=Counting)
    for label in ("문서", "사진"):
        row(one.setup, label).box.setChecked(True)
    one.setup.ok_button.click()
    assert wait_for(lambda: not one.index_active and one.last_stats.get("ai", {}).get("done") == 6)
    before, docs = len(read), str(home.places["문서"])
    one.show_settings("folders")
    section, seen = one.folders.included, scans(one)
    section.list.setCurrentRow(0)
    section.remove_button.click()
    assert one.settings.folders == [str(home.places["사진"])] and section.undo.isVisible() and section.undo.text.text() == "문서 폴더를 뺐습니다. 설정 창을 닫으면 읽어 둔 내용도 지웁니다."
    assert (seen[-1][0], seen[-1][3]) == ([str(home.places["사진"])], True)          # 범위에서는 빠지지만 이름은 아직 지우지 않는다
    assert wait_for(lambda: docs not in one.name_search.roots)
    section.undo.button.click()
    assert one.settings.folders == [docs, str(home.places["사진"])] and not section.undo.isVisible()
    assert wait_for(lambda: one.name_job["state"] not in ("checking", "running") and one.last_stats.get("ai", {}).get("done") == 6)
    one.start_indexing(one.settings.folders)
    assert wait_for(lambda: not one.index_active) and len(read) == before          # 다시 읽지 않았다
    # 닫으면 그때 이름을 정리한다
    section.list.setCurrentRow(0)
    section.remove_button.click()
    one.preferences.close_button.click()
    assert (seen[-1][0], seen[-1][3]) == ([str(home.places["사진"])], False) and not section.undo.isVisible()


@pytest.mark.parametrize("part, field", [("coding", "code_folders"), ("naming", "name_folders"), ("excluded", "exclusions"), ("picked", "extra_files")])
def test_other_lists_are_undone_the_same_way(home, part, field):
    docs = home.places["문서"]
    fill(docs, 2)
    for name in ("가", "나", "다"):
        (docs / name).mkdir()
    values = [str(docs / "글 0.txt"), str(docs / "글 1.txt")] if field == "extra_files" else [str(docs / name) for name in ("가", "나", "다")]
    base = {"folders": [str(docs)]} if field == "exclusions" else {}
    app.Settings(**base, **{field: values}, update_check="off").save(home.settings)
    one = home()
    one.show_settings("code")
    section = getattr(one.folders, part)
    assert section.paths() == values
    for _ in range(2):
        section.list.setCurrentRow(0)
        section.remove_button.click()
    assert getattr(one.settings, field) == values[2:] and section.undo.isVisible()
    for back in (values[1:], values):                             # 마지막에 뺀 것부터 하나씩
        assert section.undo.text.text().startswith(Path(back[0]).name)
        section.undo.button.click()
        assert getattr(one.settings, field) == section.paths() == back
    assert not section.undo.isVisible()
    assert app.Settings.read(home.settings) == one.settings
    section.list.setCurrentRow(1)
    QTest.keyClick(section.list, Qt.Key.Key_Delete)                # 키보드로도
    assert getattr(one.settings, field) == [values[0], *values[2:]] and section.undo.isVisible()


def test_quitting_with_a_removed_folder_does_not_start_to_read_names_again(home):
    fill(home.places["문서"], 3)
    one = home()
    row(one.setup, "문서").box.setChecked(True)
    one.setup.ok_button.click()
    assert wait_for(lambda: not one.index_active and one.name_job["state"] == "done")
    one.show_settings("scope")
    one.folders.included.list.setCurrentRow(0)
    one.folders.included.take()
    assert wait_for(lambda: one.name_job["state"] == "done")
    asked = []
    one.name_scan_with.connect(lambda *args: asked.append(args))
    one.quit()
    assert not asked and one.settings.folders == []


@pytest.mark.parametrize("gone, what, text", [(["D:\\내 사진"], "폴더", "내 사진 폴더를 뺐습니다."), (["C:\\"], "폴더", "C 드라이브를 뺐습니다."),
                                              (["D:\\a.txt"], "파일", "a.txt 파일을 뺐습니다.")])
def test_what_was_removed_is_named(qt, gone, what, text):  # noqa: F811
    section = app.PathSection("목록", "", "없음", None, app.button("빼기"), ["D:\\남는 것", *gone], what)
    section.changed.connect(section.show_paths)          # 앱처럼: 저장하고 목록을 다시 보인다
    section.list.setCurrentRow(1)
    section.take()
    assert section.paths() == ["D:\\남는 것"] and section.undo.text.text() == text
    section.undo.button.click()
    assert section.paths() == ["D:\\남는 것", *gone]


def test_the_page_for_problems_gets_nothing_about_this_pc(home):
    app.Settings(update_check="off").save(home.settings)
    one, opened = home(), []
    one.preferences.open_page = lambda url: opened.append(url) or True
    one.preferences.issue_button.click()
    assert opened == ["https://github.com/hyun003/NoseOut/issues"]
    one.preferences.open_page = lambda url: False
    one.preferences.issue_button.click()
    assert app.ISSUES in one.preferences.about_problem.text() and not one.preferences.about_problem.isHidden()
