"""다 읽지 못하고 남은 파일을 알리는 글 (docs/architecture.md 2.4.5의 넷째 약속). 색인 창, 트레이 알림, 작업 줄, 색인 현황, '결과 없음'의 안내가 늘 같은 수를
말하고, 남은 파일이 없어지면 옛 안내도 없어진다. 맞는 수는 시험이 색인을 직접 읽어 따로 센다 (가짜 엔진)."""

import os
import random
import re
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from noseout import app, prefs, retries, services, stats
from noseout.store import IndexStore
from test_code_search import git
from test_engine_loss import Lab
from test_retry_promises import Row, over
from test_review_fixes import LONG
from test_settings import qt, wait_for  # noqa: F401

DAY = 24 * 3600.0
COUNTS = re.compile(r"다 읽지 못한 파일이? ([\d,]+)개|다 읽지 않은 파일이 ([\d,]+)개|남은 파일 ([\d,]+)개|남은 ([\d,]+)개는|다 읽지 못함 ([\d,]+)")

STOPPED, FAILED = "읽기를 그만두었습니다. 남은 파일은 이어서 읽을 수 있습니다", "파일을 읽다가 멈췄습니다"


class Desk:
    """켜 둔 앱 하나. docs(검색 폴더)와 code(코드 폴더), 하나씩 고른 파일을 모두 쓴다. 이름이 bad로 시작하는 파일에서 엔진이 끊긴다."""

    def __init__(self, qt, folder: Path, monkeypatch):  # noqa: F811
        self.ahead, self.bad, self.told, self.qt = 0.0, True, [], qt
        self.stopping = False                                    # 첫 파일을 읽는 사이에 [그만두기]를 누른다
        monkeypatch.setattr(services.SearchService, "start", lambda service: None)
        collect = stats.collect                                  # 센 것은 조금 늦게 도착한다: 그 사이 작업이 끝나면 옛 수다
        monkeypatch.setattr(stats, "collect", lambda *args, **kinds: (collect(*args, **kinds), time.sleep(0.03))[0])
        monkeypatch.setattr(retries, "time", SimpleNamespace(time=lambda: time.time() + self.ahead))
        if git("init", "-q", cwd=folder).returncode != 0:        # 임시 폴더가 이 저장소의 git 무시 목록에 든다
            pytest.skip("git init failed")
        self.docs, self.code, self.more, self.home = (folder / name for name in ("docs", "code", "more", "home"))
        for each in (self.docs, self.docs / "sub", self.code, self.more):
            each.mkdir()
        app.Settings(folders=[str(self.docs)], code_folders=[str(self.code)], watch=False).save(self.home / "settings.json")
        self.app = app.App(qt, self.home, index_factory=Lab(self._kills), register_hotkey=False, setup=False,
                           startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        monkeypatch.setattr(self.app.tray, "showMessage", lambda title, text, *rest: self.told.append(f"{title}: {text}"))
        self.app.start()
        self.app.show_settings("status")

    def _kills(self, part, content):
        if self.stopping:
            self.app.indexing.request_stop()
        return self.bad and "BAD" in content

    def write(self, folder: Path, name: str) -> Path:
        words = "BAD" if name.startswith("bad") else "GOOD"
        body = f"def {words}():\n    return 'total of the invoice'\n" * 9 if name.endswith(".py") else f"{words} {LONG}"
        (folder / name).write_text(body, encoding="utf-8")
        return folder / name

    def truth(self) -> int:
        """고른 범위 안에서 끝나지 않은 파일의 수."""
        settings, count = self.app.settings, 0
        for db, folders, files in ((self.home / "index.sqlite", settings.folders, settings.extra_files), (self.home / "code.sqlite", settings.code_folders, [])):
            if not db.exists():
                continue
            with closing(IndexStore(db)) as store:
                for path, state, detail, info, at in store.db.execute("SELECT path, state, detail, info, indexed_at FROM files"):
                    inside = [folder for folder in folders if path.lower().startswith(folder.lower() + os.sep)]
                    outside = [folder for folder in settings.exclusions if path.lower().startswith(folder.lower() + os.sep)]
                    if (inside and not outside or path.lower() in map(str.lower, files)) and not over(Row(state, detail, 0, retries.json.loads(info or "{}"), at)):
                        count += 1
        return count

    def texts(self) -> dict[str, str]:
        return {"지금 하는 일": self.app.folders.state.text(), "검색 창 아래": self.app.window.jobs.text.text(), "상태": self.app.preferences.stats_labels["ai"].text(),
                "결과 없음": app.content_note(self.app.window.index_info)}

    def said(self) -> dict[str, set[int]]:
        return {where: {int("".join(found).replace(",", "")) for found in COUNTS.findall(text)} for where, text in self.texts().items()}

    def settle(self, job=True) -> int:
        """작업과 집계가 모두 끝날 때까지 기다리고, 그동안과 끝난 뒤의 모든 글을 본다. 남은 수를 준다. `job`: 작업이 끝나기를 기다린다. 범위만 바꿨으면 다시 셀
        때까지는 옛 수를 말한다."""
        def calm():
            if not self.app.index_active:                    # 끝난 순간부터 어디에서도 다른 수를 말하지 않는다
                numbers = set().union(*self.said().values())
                assert numbers <= {self.truth()} if job else len(numbers) <= 1, (self.truth(), self.texts())
            return not (self.app.index_active or self.app._stats_busy or self.app._stats_again)
        assert wait_for(calm, 30)
        count, said = self.truth(), self.said()
        assert all(numbers <= {count} for numbers in said.values()), f"남은 파일은 {count}개인데: {self.texts()}"
        assert said["상태"] == {count}
        below = self.texts()["검색 창 아래"]         # 남은 것이 없으면 아무 말도 하지 않는다. 그만두었거나 멈췄으면 수 대신 그것을 말한다
        assert said["검색 창 아래"] == ({count} if count and below not in (STOPPED, FAILED) else set()), self.texts()
        if not count:
            assert "다 읽지 못한" not in "".join(self.texts().values()) and "되풀이해서" not in self.texts()["지금 하는 일"], self.texts()
        return count

    def index(self) -> int:
        self.told.clear()
        self.app.start_indexing(list(self.app.settings.folders))
        count = self.settle()
        assert len(self.told) <= 1
        if self.told and self.app.ai_job["state"] == "done":
            assert [int("".join(found)) for found in COUNTS.findall(self.told[0])] == ([count] if count else []), (count, self.told)
            assert self.said()["지금 하는 일"] == ({count} if count else set()), self.texts()
        return count

    def update(self) -> int:
        """자동 갱신."""
        self.app._auto_index([], [str(self.docs), str(self.code)])
        return self.settle()


@pytest.fixture
def desk(qt, tmp_path, monkeypatch):  # noqa: F811
    made = Desk(qt, tmp_path, monkeypatch)
    yield made
    made.app.quit()


def test_notices_follow_the_files_left(desk):
    desk.write(desk.docs, "good.txt"), desk.write(desk.docs, "bad.txt")
    assert desk.index() == 1
    desk.app.preferences.hide()                              # 창이 보이면 트레이로 알리지 않는다
    assert desk.index() == 1 and desk.told == ["읽기를 마쳤지만 다 읽지 못한 파일이 있습니다: 읽음 0, 읽지 못함 1, 다 읽지 못함 1"]
    desk.app.show_settings("status")
    assert desk.update() == 1                                # 쉬는 중이다
    desk.bad, desk.ahead = False, DAY + 60
    assert desk.update() == 0                                # 자동 갱신이 마저 읽었다
    text, log = desk.texts()["지금 하는 일"], desk.app.folders.log.toPlainText()
    assert text == "남아 있던 파일 1개를 읽었습니다." and log.splitlines()[-1] == "다 읽음: bad.txt"
    assert desk.update() == 0 and desk.texts()["지금 하는 일"] == text        # 할 일이 없던 자동 갱신은 안내를 그대로 둔다


@pytest.mark.parametrize("how", ["excluded", "dropped", "deleted", "unpicked"])
def test_notice_goes_away_when_the_file_is_no_longer_wanted(desk, how):
    desk.write(desk.docs, "good.txt")
    bad = desk.write(desk.more if how == "unpicked" else desk.docs / "sub", "bad.txt")
    if how == "unpicked":
        desk.app.analyze_file(str(bad))
        assert desk.settle() == 1 and "다 읽지 못한 파일이 1개" in desk.texts()["지금 하는 일"]
        desk.app._save_extra([])
    else:
        assert desk.index() == 1
        if how == "excluded":
            desk.app._save_exclusions([str(desk.docs / "sub")])
        elif how == "dropped":
            desk.app._save_folders([])
        else:
            bad.unlink()
            assert desk.update() == 0
    assert desk.settle(job=False) == 0
    assert desk.texts()["지금 하는 일"] == ("바뀐 파일을 읽었습니다. 새 파일 0, 바뀐 파일 0, 지운 파일 1" if how == "deleted" else "다 읽지 못했던 파일이 이제 없습니다.")


def test_a_failed_index_leaves_no_old_message(desk):
    for n in range(6):
        desk.write(desk.docs, f"bad{n}.txt")
    desk.app.start_indexing([str(desk.docs)])
    assert desk.settle() == 6 and "되풀이해서 멈춰" in desk.texts()["지금 하는 일"]
    desk.bad = False
    assert desk.update() == 0 and desk.texts()["지금 하는 일"] == "남아 있던 파일 6개를 읽었습니다."


@pytest.mark.parametrize("auto", [False, True])
def test_what_is_left_is_counted_when_reading_is_stopped_halfway(desk, auto):
    desk.write(desk.docs, "good.txt")
    assert desk.index() == 0
    desk.told.clear()
    for n in range(5):
        desk.write(desk.docs, f"good{n}.txt")
    desk.app.preferences.hide()
    desk.stopping = True
    desk.app._auto_index([], [str(desk.docs)]) if auto else desk.app.start_indexing([str(desk.docs)])
    assert wait_for(lambda: desk.app.ai_job["state"] == "stopped" and not desk.app._stats_busy and not desk.app._stats_again)
    left = desk.truth()
    assert 0 < left < 5
    said = f"남은 파일 {left}개는 이어서 읽을 수 있습니다."
    assert said in desk.texts()["지금 하는 일"]
    assert desk.told == ([] if auto else [f"읽기를 그만두었습니다: 읽음 {5 - left}, 읽지 못함 0\n{said}"])
    desk.stopping = False
    desk.app.show_settings("status")
    assert desk.index() == 0 and "남은 파일" not in desk.texts()["지금 하는 일"]


def test_what_is_left_is_counted_when_reading_fails_halfway(desk):
    desk.write(desk.docs, "bad.txt")
    assert desk.index() == 1
    desk.told.clear()
    desk.app.ai_job["state"] = "running"
    desk.app._index_failed("디스크에 자리가 없습니다.")
    assert desk.told == []                                   # 센 뒤에 한 번만 알린다
    assert wait_for(lambda: desk.told)
    said = "디스크에 자리가 없습니다.\n남은 파일 1개는 이어서 읽을 수 있습니다."
    assert desk.texts()["지금 하는 일"] == said and desk.told == [f"파일을 읽지 못했습니다: {said}"]


def test_files_left_in_the_other_index_are_counted_too(desk):
    """코드 색인에 남은 파일이 있는데 일반 파일 하나만 분석한다: 이번 작업이 건드리지 않은 색인의 파일도 남은 파일이다."""
    desk.write(desk.code, "bad.py"), desk.write(desk.code, "good.py")
    assert desk.index() == 1
    desk.app.preferences.hide()
    desk.told.clear()
    desk.app.analyze_file(str(desk.write(desk.more, "good.txt")))
    assert wait_for(lambda: not desk.app.index_active)
    desk.app.show_settings("status")
    assert desk.settle() == 1 and "다 읽지 못함 1" in desk.told[0] and "다 읽지 못한 파일이 1개" in desk.texts()["지금 하는 일"]


@pytest.mark.parametrize("seed", range(12))
def test_every_notice_says_the_same_number_whatever_happens(desk, seed):
    """색인, 자동 갱신, 중지, 범위 바꾸기, 파일 넣고 지우기, 엔진이 나았다 말았다, 시간이 지나기를 아무 순서로나."""
    dice, number = random.Random(seed), 0
    for _ in range(20):
        what = dice.choice(("index", "index", "update", "update", "add", "add", "delete", "scope", "engine", "stop", "pick", "day"))
        if what == "index":
            desk.index()
        elif what == "update":
            desk.update()
        elif what == "add":
            for _ in range(dice.randint(1, 4)):
                number += 1
                folder = dice.choice((desk.docs, desk.docs / "sub", desk.code))
                desk.write(folder, f"{dice.choice(('good', 'bad'))}{number}{'.py' if folder == desk.code else '.txt'}")
        elif what == "delete":
            files = [path for folder in (desk.docs, desk.code) for path in folder.rglob("*.*")]
            for path in dice.sample(files, min(2, len(files))):
                path.unlink()
        elif what == "scope":
            desk.app._save_exclusions([] if desk.app.settings.exclusions else [str(desk.docs / "sub")])
        elif what == "engine":
            desk.bad = not desk.bad
        elif what == "stop":
            desk.app.start_indexing([str(desk.docs)])
            desk.app.indexing.request_stop()
        elif what == "pick":
            number += 1
            desk.app.analyze_file(str(desk.write(desk.more, f"{dice.choice(('good', 'bad'))}{number}.txt")))
        else:
            desk.ahead += dice.choice((DAY + 60, 31 * DAY))
        desk.settle(job=what != "scope")
    desk.bad, desk.ahead = False, desk.ahead + 31 * DAY
    assert desk.index() == 0
