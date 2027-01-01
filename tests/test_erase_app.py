"""앱을 켠 채로 지우기: 폴더 빼기와 제외, 저장된 내용 모두 지우기. 데이터 폴더의 모든 파일을 바이트로 뒤진다 (erase.py, App)."""

import json
import logging
import os
import sqlite3
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QLockFile, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QMessageBox  # noqa: E402

from erase_lab import Embedder, Words, contents, traces, write  # noqa: E402
from noseout import app, erase, logs, ocr, prefs, services  # noqa: E402
from noseout.searcher import Moment  # noqa: E402
from test_preview import Found, tone  # noqa: E402
from test_scope_saving import locked  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401


class Slow(Embedder):
    """읽는 도중에 지우기를 시작할 수 있게, 놓아줄 때까지 답하지 않는다."""

    hold: threading.Event | None = None

    def __init__(self, *args, should_stop=lambda: False, **options):
        super().__init__()
        self.closed = False

    def embed_texts(self, texts):
        import requests

        while self.hold is not None and not self.hold.wait(0.02):
            if self.closed:
                raise requests.ConnectionError("closed")
        return super().embed_texts(texts)

    def close(self):
        self.closed = True


class Home:
    def __init__(self, qt_app, tmp_path):
        self.qt, self.base, self.root = qt_app, tmp_path / "home", tmp_path / "files"
        self.words, self.rare, self.apps = Words(21), {}, []
        for name in ("keep", "go"):
            (self.root / name).mkdir(parents=True)
            self.rare[name] = []
            for kind in ("txt", "md", "pdf", "hwpx", "txt", "txt"):
                self.rare[name] += write(self.root / name, kind, self.words)[1]
        self.base.mkdir()
        self.log = logs.LogFile(self.base)

    def start(self, folders=("",), **settings) -> app.App:
        if not (self.base / "settings.json").exists():
            app.Settings([str(self.root / name) for name in folders], hotkey="Ctrl+Alt+K", theme="dark", **settings).save(self.base / "settings.json")
        made = app.App(self.qt, self.base, index_factory=Slow, register_hotkey=False, setup=False,
                       startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        self.apps.append(made)
        made.start()
        return made

    def index(self, made) -> None:
        made.start_indexing(list(made.settings.folders))
        assert wait_for(lambda: not made.index_active and made.name_job["state"] == "done" and made.search.searcher is not None, 20)
        assert traces(self.base, self.rare["go"])

    def gone(self, words) -> bool:
        try:
            return not traces(self.base, words)
        except OSError:              # 그 사이 없어진 파일
            return False

    def erase(self, made, old=False) -> None:
        made.preferences.confirm_erase = lambda offered: (True, old)
        made.erase_everything()

    def files(self) -> list[str]:
        return sorted(name for name in contents(self.base))


@pytest.fixture
def home(qt, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(services.engine, "Embedder", Slow)
    monkeypatch.setattr(ocr, "text_of_image", lambda file: "")
    monkeypatch.setattr(services, "REST_MS", 200)
    monkeypatch.setattr(app, "TIDY_MS", 300)
    monkeypatch.setattr(app, "ERASE_AGAIN_MS", 100)
    Slow.hold = None
    made = Home(qt, tmp_path)
    logger = logging.getLogger("noseout")
    level = logger.level
    logger.addHandler(made.log)
    logger.setLevel(logging.INFO)
    yield made
    if Slow.hold is not None:
        Slow.hold.set()
    for application in made.apps:
        application.quit()
    logger.removeHandler(made.log)
    logger.setLevel(level)
    made.log.close()
    Slow.hold = None


@pytest.mark.parametrize("how", ["exclude", "drop", "delete"])
def test_erased_while_the_app_runs(home, how):
    """앱을 켠 채로, 찾기가 색인을 열어 둔 채로."""
    made = home.start(("keep", "go"))
    home.index(made)
    made.window.box.setText(home.rare["go"][0])
    assert wait_for(lambda: made.window.hits, 10)
    made.window.box.clear()
    if how == "exclude":
        assert made.folders.add_exclusion(str(home.root / "go"))
    elif how == "drop":
        made._save_folders([str(home.root / "keep")])
    else:
        for path in (home.root / "go").iterdir():
            path.unlink()
    expected = home.rare["go"]
    assert wait_for(lambda: home.gone(expected), 25), traces(home.base, expected)
    assert traces(home.base, home.rare["keep"])
    made.window.box.setText(home.rare["keep"][0])
    assert wait_for(lambda: made.window.hits, 10)          # 찾기는 그대로 된다


def test_excluding_while_indexing_does_not_wait_for_the_end(home):
    made = home.start(("keep", "go"))
    home.index(made)
    for _ in range(3):
        write(home.root / "keep", "txt", home.words)
    Slow.hold = threading.Event()
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: made.ai_job["planned"], 10)
    made.folders.pause_indexing.emit()
    assert made.folders.add_exclusion(str(home.root / "go"))
    Slow.hold.set()
    assert wait_for(lambda: made.indexing.paused, 10)
    assert wait_for(lambda: home.gone(home.rare["go"]), 15), traces(home.base, home.rare["go"])
    assert made.indexing.paused and made.index_active      # 일시정지한 작업은 그대로 기다린다
    made.folders.resume_indexing.emit()
    assert wait_for(lambda: not made.index_active, 10)


def test_erasing_everything_returns_to_the_beginning(home):
    made = home.start(("keep", "go"), code_folders=[str(home.root / "keep")], name_folders=[str(home.root)])
    home.index(made)
    made.window.box.setText(home.rare["go"][0])
    assert wait_for(lambda: made.window.hits, 10)
    made.window.list.setCurrentRow(0)
    home.erase(made)
    assert made.erasing and not made.preferences.erase_button.isEnabled()
    assert wait_for(lambda: not made.erasing, 20)
    every = home.rare["go"] + home.rare["keep"]
    assert wait_for(lambda: set(home.files()) <= {"app.log", "settings.json"}, 5), home.files()
    assert traces(home.base, every) == {}
    saved = json.loads((home.base / "settings.json").read_text(encoding="utf-8"))
    assert not any(saved[key] for key in erase.SCOPE) and saved["hotkey"] == "Ctrl+Alt+K" and saved["theme"] == "dark"
    window, folders = made.window, made.folders
    assert window.box.text() == "" and not window.hits and not window._thumbs and folders.log.toPlainText() == ""
    assert not folders.folders() and folders.list.count() == folders.extra_list.count() == folders.name_list.count() == 0
    assert "모두 지웠습니다" in made.preferences.erase_note.text() and made.preferences.erase_button.isEnabled()
    assert home.root.joinpath("go").exists() and len(list((home.root / "go").iterdir())) == 6        # 내 파일은 그대로
    # 처음처럼 다시 쓸 수 있다
    made._save_folders([str(home.root / "keep")])
    made.start_indexing([str(home.root / "keep")])
    assert wait_for(lambda: not made.index_active and made.search.searcher is not None, 20)
    made.window.box.setText(home.rare["keep"][0])
    assert wait_for(lambda: made.window.hits, 10)
    assert traces(home.base, home.rare["go"]) == {}


def test_erasing_everything_while_a_file_is_being_read(home):
    made = home.start(("keep", "go"))
    home.index(made)
    write(home.root / "keep", "txt", home.words)
    Slow.hold = threading.Event()
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: made.ai_job["planned"], 10)
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 20)
    assert not made.index_active and made.ai_job["state"] == "idle"
    assert wait_for(lambda: set(home.files()) <= {"app.log", "settings.json"}, 5), home.files()


@pytest.mark.parametrize("job", ["names", "contents"])
def test_erasing_everything_ends_a_paused_job(home, job):
    """일시정지한 작업은 색인을 열어 둔 채 기다린다."""
    made = home.start(("keep", "go"))
    home.index(made)
    for _ in range(3):
        write(home.root / "keep", "txt", home.words)
    worker = made.names if job == "names" else made.indexing
    if job == "names":
        worker.request_pause()
        made.start_indexing(list(made.settings.folders))
    else:
        Slow.hold = threading.Event()
        made.start_indexing(list(made.settings.folders))
        assert wait_for(lambda: made.ai_job["planned"], 10)
        worker.request_pause()
        Slow.hold.set()
    assert wait_for(lambda: worker.paused, 10)
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 9)
    assert wait_for(lambda: set(home.files()) <= {"app.log", "settings.json"}, 5), home.files()
    made._save_folders([str(home.root / "keep")])         # 다음 작업은 일시정지된 채로 시작하지 않는다
    made.start_indexing([str(home.root / "keep")])
    assert wait_for(lambda: not made.index_active and made.search.searcher is not None and made.name_job["state"] == "done", 20)


def test_erasing_everything_while_a_recording_plays(home):
    made = home.start(("keep", "go"))
    home.index(made)
    path = tone(home.root / "keep" / "얼룩말.wav", 20)
    window = made.window
    window.show()
    window.show_results(window.request, "", [Found(path, "audio", "audio", 0.0, moments=[Moment(0, 1, "audio")])])
    window.move_selection(1)
    view = window.preview.media
    assert wait_for(lambda: view._ready, 10)
    view.sound.setVolume(0)
    view.toggle()
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 20)
    assert window.preview.isHidden() and not window.hits
    os.rename(path, path + ".bak")                         # 재생하던 파일도 놓았다


def test_a_program_holding_a_file_only_delays_it(home, monkeypatch):
    made = home.start(("keep", "go"))
    home.index(made)
    monkeypatch.setattr(erase, "erase_all", lambda base, real=erase.erase_all: real(base, tries=2, wait=0.05))
    with open(home.base / "names.sqlite", "rb"):          # 백신처럼 지우기만 막는다
        home.erase(made)
        assert wait_for(lambda: "names.sqlite" in made.preferences.erase_note.text(), 10)
        made.start_indexing([str(home.root / "keep")])
        made._save_folders([str(home.root / "keep")])
        assert made.erasing and not made.index_active and not made.settings.folders and not made.folders.folders()
        assert (home.base / erase.MARK).exists()
    assert wait_for(lambda: not made.erasing, 10)
    assert set(home.files()) <= {"app.log", "settings.json"}


def test_quitting_midway_finishes_at_the_next_start(home, monkeypatch):
    made = home.start(("keep", "go"))
    home.index(made)
    monkeypatch.setattr(erase, "erase_all", lambda base, real=erase.erase_all: real(base, tries=1, wait=0))
    with open(home.base / "index.sqlite", "rb"):
        home.erase(made)
        assert wait_for(lambda: "index.sqlite" in made.preferences.erase_note.text(), 10)
        made.quit()
    monkeypatch.undo()
    assert erase.resume(home.base) == ([], "")
    assert traces(home.base, home.rare["go"] + home.rare["keep"]) == {} and set(home.files()) <= {"app.log", "settings.json"}


def test_nothing_is_erased_unless_confirmed_and_recorded(home):
    made = home.start(("keep", "go"))
    home.index(made)
    made.preferences.confirm_erase = lambda old: (False, False)
    made.erase_everything()
    said = []
    made.preferences.warn = lambda title, text: said.append(text)
    with locked(home.base / "settings.json"):          # 폴더를 설정에서 빼지 못한다
        home.erase(made)
        assert not made.erasing and not (home.base / erase.MARK).exists() and "아무것도 지우지 않았습니다" in said.pop()
    (home.base / erase.MARK).mkdir()                   # 표시를 적지 못한다
    home.erase(made)
    assert not made.erasing and "아무것도 지우지 않았습니다" in said[-1]
    (home.base / erase.MARK).rmdir()
    assert len(made.settings.folders) == 2 and traces(home.base, home.rare["go"])


def test_it_goes_on_when_it_can_be_neither_saved_nor_taken_back(home, monkeypatch):
    """설정도 저장하지 못하고 시작했다는 표시도 지우지 못했다. 지우지 않았다고 말하면 다음에 켤 때 말과 다르게 지워진다."""
    made = home.start(("keep", "go"))
    home.index(made)
    said = []
    made.preferences.warn = lambda title, text: said.append(text)
    monkeypatch.setattr(erase, "begin", lambda base, old, real=erase.begin: (real(base, old), held.append(open(base / erase.MARK, "rb"))))
    held = []
    with locked(home.base / "settings.json"):
        home.erase(made)
        assert made.erasing and not said
        held.pop().close()
        assert wait_for(lambda: "settings.json" in made.preferences.erase_note.text(), 15)
        assert (home.base / erase.MARK).exists()
    assert wait_for(lambda: not made.erasing, 10)
    assert set(home.files()) <= {"app.log", "settings.json"} and traces(home.base, home.rare["go"] + home.rare["keep"]) == {}


def test_name_list_of_an_older_version_is_rewritten_even_when_no_name_changed(home):
    made = home.start(("keep", "go"))
    home.index(made)
    made.quit()
    path, ghost = home.base / "names.sqlite", home.words.english()
    with sqlite3.connect(path) as db:                      # 전 버전이 남긴 모습: 방아쇠도 표시도 없고, 지운 이름이 빈자리에 있다
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND (name LIKE '%_left' OR name LIKE '%_renamed')").fetchall():
            db.execute(f"DROP TRIGGER {name}")
        db.execute("DELETE FROM meta WHERE key LIKE 'wiped%'")
        db.execute("PRAGMA secure_delete = OFF")
        db.execute("CREATE TABLE ghost(a)")
        db.executemany("INSERT INTO ghost VALUES(?)", [(ghost * 20,)] * 50)
        db.commit()
        db.execute("DROP TABLE ghost")
    db.close()
    assert traces(home.base, [ghost])
    home.start()
    assert wait_for(lambda: home.gone([ghost]), 20)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT value FROM meta WHERE key = 'wiped'").fetchone() == ("1",)
        assert db.execute("SELECT count(*) FROM entries").fetchone()[0] >= 12
    db.close()


@pytest.mark.parametrize("damage", ["locked", "damaged", "missing"])
def test_scope_that_was_not_read_erases_nothing(home, damage):
    """설정을 읽지 못하면 고른 폴더가 빈 것처럼 보인다. 그때 지우면 몇 시간 걸린 색인이 없어진다."""
    made = home.start(("keep", "go"))
    home.index(made)
    made.quit()
    path = home.base / "settings.json"

    def rows():
        with sqlite3.connect(home.base / "index.sqlite") as db:
            return db.execute("SELECT path FROM files ORDER BY path").fetchall()

    before = rows()
    assert len(before) == 12
    if damage == "damaged":
        path.write_text("{", encoding="utf-8")
    elif damage == "missing":
        path.unlink()

    def start():
        second = app.App(home.qt, home.base, index_factory=Slow, register_hotkey=False, setup=False,
                         startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        home.apps.append(second)
        reports = []
        second.indexing.erased.connect(reports.append)
        second.start()
        assert wait_for(lambda: reports, 10) and reports[0]["removed"] == 0
        second._erase_leftovers()
        assert wait_for(lambda: len(reports) > 1, 10)

    if damage == "locked":
        with locked(path):
            start()
    else:
        start()
    assert rows() == before


def test_old_name_is_offered_unticked_and_the_result_says_it_stays(home, monkeypatch):
    old = home.base.with_name("DigUpWin")
    old.mkdir()
    rare = home.words.english()
    (old / "index.sqlite").write_text(rare, encoding="utf-8")
    (home.base / "migrated-from-DigUpWin.json").write_text(json.dumps({"from": str(old)}), encoding="utf-8")
    made = home.start(("keep",))
    offered = []
    made.preferences.confirm_erase = lambda old: (offered.append(old), (True, False))[1]
    made.erase_everything()
    assert wait_for(lambda: not made.erasing, 20) and offered == [True]
    assert "그대로 남아 있습니다" in made.preferences.erase_note.text() and traces(old, [rare])
    made.preferences.confirm_erase = lambda old: (True, True)
    made.erase_everything()
    assert wait_for(lambda: not made.erasing, 20) and not old.exists()
    assert "남아" not in made.preferences.erase_note.text()


def _answer(action) -> None:
    def act():
        box = next((w for w in QApplication.topLevelWidgets() if isinstance(w, QMessageBox) and w.isVisible()), None)
        if box is None:
            QTimer.singleShot(20, act)
        else:
            action(box)

    QTimer.singleShot(20, act)


def test_question_is_answered_with_the_keyboard_and_enter_is_safe(home):
    made = home.start(("keep",))
    ask, seen = made.preferences._confirm_erase, []

    def enter(box):
        seen.append((box.text() + box.informativeText(), box.findChild(QCheckBox), box.defaultButton().text()))
        QTest.keyClick(box, Qt.Key.Key_Return)

    _answer(enter)
    assert ask(False) == (False, False)
    text, tick, default = seen[0]
    assert "내 파일은 지우지 않습니다" in text and "부품" in text and default == "취소"
    _answer(lambda box: QTest.keyClick(box, Qt.Key.Key_Escape))
    assert ask(True) == (False, False)

    def tick_and_erase(box):
        box.checkBox().setFocus()
        assert not box.checkBox().isChecked() and box.checkBox().text() == "예전 이름(DigUpWin)으로 쓰던 색인도 지우기"
        QTest.keyClick(box.checkBox(), Qt.Key.Key_Space)
        button = next(b for b in box.buttons() if b.text() == "모두 지우기")
        button.setFocus()
        QTest.keyClick(button, Qt.Key.Key_Space)

    _answer(tick_and_erase)
    assert ask(True) == (True, True)


def test_second_app_does_not_touch_the_data_folder(home, monkeypatch, tmp_path):
    """두 번째 앱은 잠금을 얻지 못하면 기록도 열지 않는다: 열면 첫 앱이 모두 지울 때 지우지 못한다."""
    base = tmp_path / "other"
    base.mkdir()
    lock = QLockFile(str(base / "app.lock"))
    assert lock.tryLock(100)
    erase.begin(base, False)
    shown = []
    monkeypatch.setattr(app, "home", lambda: base)
    monkeypatch.setattr(app, "QApplication", lambda argv: home.qt)
    monkeypatch.setattr(app.QMessageBox, "information", lambda *args: shown.append(args[2]))
    assert app.main() == 0 and "이미 실행 중" in shown[0]
    assert sorted(p.name for p in base.iterdir()) == ["app.lock", erase.MARK]
    lock.unlock()
