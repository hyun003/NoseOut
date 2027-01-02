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


class Search(Slow):
    """찾기와 예시 확인(examples.py)의 엔진은 늘 바로 답한다: 파일을 읽는 엔진만 붙든다."""
    hold = None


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
    monkeypatch.setattr(services.engine, "Embedder", Search)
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
    monkeypatch.setattr(erase, "erase_all", lambda base, *_, real=erase.erase_all: real(base, 2, 0.05))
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
    monkeypatch.setattr(erase, "erase_all", lambda base, *_, real=erase.erase_all: real(base, 1, 0))
    with open(home.base / "index.sqlite", "rb"):
        home.erase(made)
        assert wait_for(lambda: "index.sqlite" in made.preferences.erase_note.text(), 10)
        made.quit()
    monkeypatch.undo()
    assert erase.resume(home.base) == erase.Outcome([])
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
        assert not box.checkBox().isChecked() and box.checkBox().text() == "예전 이름(DigUpWin)으로 저장한 내용도 지우기"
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


def test_app_starts_even_when_an_index_cannot_be_erased(home, monkeypatch):
    """지울 권한이 없는 색인이 남았다. 앱은 켜지고, 까닭과 할 일을 알리고, 그 색인을 열지 않고, 지워지면 바로 쓸 수 있다."""
    made = home.start(("keep", "go"))
    home.index(made)
    made.quit()
    erase.begin(home.base, False)
    real = erase.workdir.remove

    def remove(file):
        if file.name.startswith("index.sqlite"):
            raise PermissionError(13, "denied", str(file), 5)
        real(file)

    monkeypatch.setattr(erase.workdir, "remove", remove)
    monkeypatch.setattr(erase, "_delete", lambda files, tries, wait, real=erase._delete: real(files, 1, 0))
    # 내용을 비우지도 못하게
    monkeypatch.setattr("builtins.open", lambda file, mode="r", *a, real=open, **k: _refuse(file) if "+" in mode else real(file, mode, *a, **k))
    left = erase.resume(home.base)
    assert left.left and {one.name for one in left.left} == {"index.sqlite"} and not left.whole
    made = app.App(home.qt, home.base, index_factory=Slow, register_hotkey=False, setup=False,
                   startup=prefs.Startup(prefs.MemoryRun(), exe=""), erasing=left)
    home.apps.append(made)
    made.start()
    note = made.preferences.erase_note.text()
    assert made.erasing and "권한" in note and "index.sqlite" in note and "다른 프로그램" not in note and "모두 지웠습니다" not in note
    assert made.window.notice.text() == note and not made.settings.folders and not made.folders.add_button.isEnabled()
    made.start_indexing([str(home.root / "keep")])
    assert not made.index_active and made.search.searcher is None
    monkeypatch.undo()
    assert wait_for(lambda: not made.erasing, 15)
    assert "모두 지웠습니다" in made.preferences.erase_note.text() and made.folders.add_button.isEnabled() and not erase.asked(home.base)
    assert traces(home.base, home.rare["go"] + home.rare["keep"]) == {}


def _refuse(file):
    raise PermissionError(13, "denied", str(file), 5)


def test_what_is_left_besides_the_indexes_is_named(home):
    """잠긴 쪽 그림만 남았다. 모두 지웠다고 하지 않고 이름을 말하지만, 앱은 바로 쓸 수 있다."""
    made = home.start(("keep",))
    folder = home.base / "noseout-pdf-ab12cd_9"
    folder.mkdir()
    (folder / "page-1.png").write_bytes(b"secret")
    with locked(folder / "page-1.png"):
        home.erase(made)
        assert wait_for(lambda: not made.erasing, 30)
        note = made.preferences.erase_note.text()
        assert "모두 지웠습니다" not in note and folder.name in note and "다음에" in note and erase.asked(home.base)
    assert erase.resume(home.base).whole and not folder.exists()


def test_old_folder_without_anything_to_erase_is_not_offered(home):
    """옛 폴더에 내 파일만 남았거나, 지운 뒤 app.lock만 남았다."""
    old = home.base.with_name("DigUpWin")
    old.mkdir()
    (old / "내 메모.txt").write_text("mine", encoding="utf-8")
    (old / "app.lock").write_text("", encoding="utf-8")
    (home.base / "migrated-from-DigUpWin.json").write_text(json.dumps({"from": str(old)}), encoding="utf-8")
    made = home.start(("keep",))
    offered = []
    made.preferences.confirm_erase = lambda old: (offered.append(old), (False, False))[1]
    made.erase_everything()
    (old / "names.sqlite").write_text("x", encoding="utf-8")
    made.erase_everything()
    assert offered == [False, True]


def test_settings_window_matches_while_and_after_erasing(home, monkeypatch):
    """지우는 동안: 범위 단추가 모두 꺼지고, 현황에 지난 수가 남지 않는다(읽는 장치는 지우는 것이 아니라 그대로 보인다). 지운 뒤: 다시 켜지고, 지난
    작업의 안내가 없다."""
    made = home.start(("keep", "go"))
    home.index(made)
    folders, prefs_ = made.folders, made.preferences
    prefs_.show()
    made.refresh_stats()
    assert wait_for(lambda: "개" in prefs_.stats_labels["names"].text(), 10)
    buttons = [folders.start_button, folders.add_button, folders.exclude_button, folders.add_code_button, folders.add_name_button]
    monkeypatch.setattr(erase, "erase_all", lambda base, *_, real=erase.erase_all: real(base, 1, 0))
    with open(home.base / "names.sqlite", "rb"):
        home.erase(made)
        assert not any(button.isEnabled() for button in buttons) and not prefs_.erase_button.isEnabled()
        assert {label.text() for key, label in prefs_.stats_labels.items() if key != "device"} == {"지우는 중"}
        made._part_ready("media")                          # 지우는 중에 부품을 받았다
        made._index_failed("멈췄습니다") if hasattr(made, "_index_failed") else folders.indexing_failed("멈췄습니다")
        assert wait_for(lambda: "names.sqlite" in prefs_.erase_note.text(), 10)
        assert not any(button.isEnabled() for button in buttons)
        assert {label.text() for key, label in prefs_.stats_labels.items() if key != "device"} == {"지우는 중"}
    assert wait_for(lambda: not made.erasing, 10)
    assert all(button.isEnabled() for button in buttons) and prefs_.erase_button.isEnabled()
    assert wait_for(lambda: "지우는 중" not in {label.text() for label in prefs_.stats_labels.values()}, 10)
    assert "마쳤습니다" not in folders.state.text()


def test_full_disk_is_told_even_for_the_name_list_alone(home, monkeypatch):
    """이름 목록만 다시 쓰지 못했다. 안내가 나오고, 다른 일이 생겨도 정한 때보다 먼저 다시 하지 않고, 되면 안내가 사라진다."""
    made = home.start(("keep", "go"))
    home.index(made)
    tried, full = [], [True]
    real = erase.wipe

    def wipe(db, path, *args, **options):
        if path.name != "names.sqlite":
            return real(db, path, *args, **options)
        tried.append(path.name)
        return "space" if full[0] else real(db, path, *args, **options)

    monkeypatch.setattr(erase, "wipe", wipe)
    assert made.folders.add_exclusion(str(home.root / "go"))
    note = made.preferences.erase_note
    assert wait_for(lambda: "빈 자리가 모자라" in note.text(), 15) and len(tried) == 1
    for _ in range(2):
        write(home.root / "keep", "txt", home.words)
        made._scan_names()
        assert wait_for(lambda: made.name_job["state"] == "done", 10)
        made._tidy_later()
        QTest.qWait(700)
    assert len(tried) == 1 and "빈 자리가 모자라" in note.text()
    full[0] = False
    made.names._hold = 0.0
    made._scan_names()
    assert wait_for(lambda: note.text() == "", 15) and len(tried) == 2


def test_read_only_data_folder_is_erased_while_the_app_runs(home):
    """읽기 전용 표시가 남은 색인과 설정(백업에서 되돌린 폴더). 다른 프로그램이 쓴다고 하며 영원히 기다리면 안 된다."""
    made = home.start(("keep",))
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: not made.index_active and made.search.searcher is not None and made.name_job["state"] == "done", 20)
    for name in ("index.sqlite", "names.sqlite", "settings.json"):
        os.chmod(home.base / name, 0o400)
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 15)
    assert "모두 지웠습니다" in made.preferences.erase_note.text() and wait_for(lambda: set(home.files()) <= {"app.log", "settings.json"}, 5)
    assert json.loads((home.base / "settings.json").read_text(encoding="utf-8"))["folders"] == [] and not traces(home.base, home.rare["keep"])


def test_update_notice_saved_while_erasing_does_not_bring_the_folders_back(home, monkeypatch):
    """새 버전 알림은 settings.json을 다시 읽어 자기 칸만 바꾼다. 지우다가 꺼져 폴더가 아직 적혀 있을 때 그대로 되쓰면 안 된다."""
    made = home.start(("keep",))
    with monkeypatch.context() as patch:
        patch.setattr(erase, "carry_out", lambda base, *_: erase.Outcome([erase.Left("names.sqlite", erase.BUSY)]))
        home.erase(made)
        file = home.base / "settings.json"
        file.write_text(json.dumps({**json.loads(file.read_text(encoding="utf-8")), "folders": [str(home.root / "go")]}), encoding="utf-8")
        assert made._save_updates(update_check="off")
        saved = json.loads(file.read_text(encoding="utf-8"))
        assert saved["folders"] == [] and saved["update_check"] == "off"
    assert wait_for(lambda: not made.erasing, 15)
    assert json.loads(file.read_text(encoding="utf-8"))["update_check"] == "off"


def test_update_notice_and_erasing_take_turns_with_the_settings(home, monkeypatch):
    """둘 다 settings.json을 읽고 고쳐 쓴다. 한쪽이 읽고 쓰는 사이에 다른 쪽이 쓰면 그 내용이 사라진다."""
    made, free, real = home.start(("keep",)), [], prefs.atomic_write

    def write(*args):
        def other():
            if erase.SETTINGS.acquire(blocking=False):
                erase.SETTINGS.release()
                free.append(True)
            else:
                free.append(False)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        return real(*args)

    monkeypatch.setattr(prefs, "atomic_write", write)
    assert made._save_updates(update_check="off")
    erase.clear_scope(home.base)
    assert free == [False, False]
    saved = json.loads((home.base / "settings.json").read_text(encoding="utf-8"))
    assert saved["folders"] == [] and saved["update_check"] == "off"
