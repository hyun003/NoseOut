"""설정 창에서 빼거나 제외한 것: 창이 열려 있는 동안은 되돌릴 수 있게 남기고, 닫을 때(닫지 못하고 꺼졌으면 다음에 켤 때) 지운다.

지워졌는지와 남았는지는 색인의 표와 데이터 폴더의 바이트로 직접 본다."""

import json
import os
import random
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint  # noqa: E402

from erase_lab import traces, write  # noqa: E402
from noseout import app, erase, places, prefs, scope, services, start  # noqa: E402
from noseout.indexer import Indexer  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_code_search import git  # noqa: E402
from test_case_sensitive_folders import case_sensitive  # noqa: E402
from test_erase_app import home, Search, Slow  # noqa: E402,F401
from test_preview import tone  # noqa: E402,F401
from test_scope_saving import locked  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401

READ, NAMES = "설정 창을 닫으면 읽어 둔 내용도 지웁니다.", "설정 창을 닫으면 모아 둔 이름도 지웁니다."


def rows(base: Path, name: str = "index.sqlite", table: str = "files") -> set[str]:
    """색인(files)이나 이름 목록(entries)에 적힌 파일의 경로."""
    return set(map(os.path.normcase, listed(base, name, table)))


def listed(base: Path, name: str = "index.sqlite", table: str = "files") -> list[str]:
    """적힌 그대로."""
    if not (base / name).exists():
        return []
    db = sqlite3.connect(f"file:{base / name}?mode=ro", uri=True)
    try:
        where = " WHERE is_dir = 0" if table == "entries" else ""
        return [path for (path,) in db.execute(f"SELECT path FROM {table}{where}")]
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):        # 막 만드는 중이다
            raise
        return []
    finally:
        db.close()


def inside(paths: set[str], folder: Path) -> set[str]:
    return {path for path in paths if scope.contains(folder, path)}


def idle(made) -> bool:
    return state(made) in ((False, False, "done", False), (False, False, "idle", False))


def state(made) -> tuple:
    return made.index_active, made.indexing.running, made.name_job["state"], made.names.busy


def shown(made, word: str, path, seconds: float = 10) -> bool:
    """그 말로 찾으면 `path`(의 안)의 것이 나오는가. 뜻으로 찾으면 다른 것도 나오므로 경로를 본다."""
    made.window.box.clear()
    assert wait_for(lambda: not made.window.hits, 5)
    made.window.box.setText(word)
    found = wait_for(lambda: any(scope.contains(path, hit.path) for hit in made.window.hits), seconds)
    made.window.box.clear()
    return found


def take(section, path) -> None:
    section.list.setCurrentRow([os.path.normcase(p) for p in section.paths()].index(os.path.normcase(str(path))))
    section.take()


@pytest.fixture(autouse=True)
def drive(tmp_path, monkeypatch):
    """첫 실행 창은 드라이브 전체의 이름도 모은다. 시험에서는 가짜 드라이브만 걷는다."""
    fake = tmp_path / "드라이브"
    fake.mkdir()
    monkeypatch.setattr(app, "SetupDialog", lambda candidates, _drive, parent, real=app.SetupDialog: real(candidates, str(fake), parent))
    return fake


@pytest.fixture
def sent(monkeypatch):
    """읽으려고 엔진에 보낸 글."""
    out = []
    monkeypatch.setattr(Slow, "embed_texts", lambda self, texts, real=Slow.embed_texts: (
        None if isinstance(self, Search) else out.extend(texts), real(self, texts))[1])
    return out


# 빼고, 되돌리고, 닫기


@pytest.mark.parametrize("how", ["folder", "exclude", "code", "file"])
def test_kept_until_the_window_closes(home, sent, how):  # noqa: F811
    keep, go = home.root / "keep", home.root / "go"
    if how == "code":
        (go / "main.py").write_text("def " + home.rare["go"][0] + "():\n    return 1\n", encoding="utf-8")
        made = home.start(("keep",), code_folders=[str(go)])
    elif how == "file":
        made = home.start(("keep",), extra_files=[str(path) for path in sorted(go.iterdir())[:1]])
    else:
        made = home.start(("keep", "go"))
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20)
    store = "code.sqlite" if how == "code" else "index.sqlite"
    before, names, read = inside(rows(home.base, store), go), inside(rows(home.base, "names.sqlite", "entries"), go), len(sent)
    word = (sorted(go.iterdir())[0].stem if how == "file" else home.rare["go"][0]).split()[0]
    assert before and traces(home.base, [word]) and shown(made, word, go)
    made.show_settings("scope")
    folders = made.folders
    section, path = {"folder": (folders.included, go), "exclude": (folders.excluded, go), "code": (folders.coding, go),
                     "file": (folders.picked, sorted(go.iterdir())[0])}[how]

    def drop():
        if how == "exclude":
            assert folders.add_exclusion(str(go))
        else:
            take(section, path)

    drop()
    assert READ in section.undo.text.text()
    assert not shown(made, word, go, 1.5) and wait_for(lambda: idle(made), 10)        # 찾은 것에서는 바로 빠진다
    made.start_indexing(list(made.settings.folders))                         # 그동안 읽어도
    assert wait_for(lambda: idle(made), 20)
    made._auto_index([str(path)], [str(keep), str(go)])                      # 바뀐 것을 반영해도
    assert wait_for(lambda: idle(made), 20)
    made._tidy_now()
    assert wait_for(lambda: idle(made), 20)
    assert inside(rows(home.base, store), go) == before and inside(rows(home.base, "names.sqlite", "entries"), go) == names
    # 되돌리면 그대로 다시 나오고, 다시 읽지 않는다
    if how == "exclude":
        take(section, go)
        assert READ not in section.undo.text.text()
    else:
        section.undo.button.click()
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20) and shown(made, word, go)
    assert len(sent) == read and inside(rows(home.base, store), go) == before
    # 다시 빼고 닫으면 지운다
    drop()
    made.preferences.close_button.click()
    assert wait_for(lambda: home.gone([word]), 20), traces(home.base, [word])
    assert wait_for(lambda: idle(made), 10)
    assert not inside(rows(home.base, store), go) and not inside(rows(home.base, "names.sqlite", "entries"), go)
    assert inside(rows(home.base), keep) and traces(home.base, home.rare["keep"]) and len(sent) == read


def test_only_what_is_not_in_the_last_list_is_erased(home, sent):  # noqa: F811
    """여러 번 빼고 더하고 되돌린 뒤."""
    keep, go = home.root / "keep", home.root / "go"
    made = home.start(("keep", "go"))
    home.index(made)
    stored, read = rows(home.base), len(sent)
    made.show_settings("scope")
    included, excluded = made.folders.included, made.folders.excluded
    take(included, keep)
    take(included, go)
    included.undo.button.click()
    included.undo.button.click()
    assert made.folders.add_exclusion(str(keep))
    take(excluded, keep)
    take(included, go)
    assert made.folders.add_folder(str(go))
    take(included, keep)
    assert made.folders.add_folder(str(keep))
    made.preferences.hide()
    assert wait_for(lambda: idle(made), 20)
    assert rows(home.base) == stored and len(sent) == read
    made.show_settings("scope")
    take(included, go)
    included.undo.button.click()
    take(included, keep)
    made.preferences.hide()
    assert wait_for(lambda: idle(made) and home.gone(home.rare["keep"]), 20), traces(home.base, home.rare["keep"])
    assert rows(home.base) == inside(stored, go) and len(sent) == read


def test_minimizing_the_window_is_not_closing_it(home):  # noqa: F811
    made = home.start(("keep", "go"))
    home.index(made)
    made.show_settings("scope")
    take(made.folders.included, home.root / "go")
    made.preferences.showMinimized()
    made.qt.processEvents()
    made._tidy_now()
    assert wait_for(lambda: idle(made), 10) and inside(rows(home.base), home.root / "go")
    made.preferences.showNormal()
    made.folders.included.undo.button.click()
    assert len(made.settings.folders) == 2


def test_removed_while_reading_is_kept_until_the_window_closes(home):  # noqa: F811
    """읽는 동안에 뺄 수 있는 것은 하나씩 고른 파일이다. 창을 닫으면 읽기가 끝나기를 기다리지 않고 지운다."""
    go = sorted((home.root / "go").iterdir())[0]
    word = go.stem.split()[0]
    made = home.start(("keep",), extra_files=[str(go)])
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20) and traces(home.base, [word])
    for _ in range(4):
        write(home.root / "keep", "txt", home.words)
    Slow.hold = threading.Event()
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: made.ai_job["planned"], 10)
    made.show_settings("scope")
    take(made.folders.picked, go)
    done = len([1 for _ in rows(home.base)])
    Slow.hold.set()
    time.sleep(0.05)
    Slow.hold.clear()
    assert wait_for(lambda: made.ai_job["done"] >= 1 or done, 10) and os.path.normcase(go) in rows(home.base)
    made.preferences.hide()
    Slow.hold.set()
    assert wait_for(lambda: home.gone([word]), 20), traces(home.base, [word])
    assert wait_for(lambda: idle(made), 20)


# 다른 고른 폴더의 안


@pytest.mark.parametrize("what", ["folder", "file"])
@pytest.mark.parametrize("close", ["window", "app"])
def test_what_only_its_own_choice_had_read(home, what, close):  # noqa: F811
    """node_modules 안의 폴더와 git이 무시하는 파일은 따로 골라야만 읽는다. 그것을 빼면 바깥 폴더가 남아 있어도 지운다."""
    inner = home.root / "keep" / ("node_modules" if what == "folder" else "저장소") / "내 글"
    inner.mkdir(parents=True)
    path, rare = write(inner, "txt", home.words)
    if what == "file":
        if git("init", "-q", cwd=inner).returncode != 0:
            pytest.skip("git init failed")
        (inner / ".gitignore").write_text("*.txt\n", encoding="utf-8")
    picks = {"extra_files": [str(path)]} if what == "file" else {}
    made = home.start(("keep", *(["keep/node_modules/내 글"] if what == "folder" else [])), **picks)
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20) and os.path.normcase(path) in rows(home.base)
    stored = rows(home.base)
    made.show_settings("scope")
    section = made.folders.picked if what == "file" else made.folders.included
    take(section, path if what == "file" else inner)
    assert what == "file" or READ in section.undo.text.text() and not shown(made, rare[-1], inner, 1.5)
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20) and rows(home.base) == stored
    section.undo.button.click()
    assert shown(made, rare[-1], inner)
    take(section, path if what == "file" else inner)
    if close == "window":
        made.preferences.hide()
    else:
        made.quit()
        made = home.start()
    if what == "file":
        rare = rare[-2:]                       # 이름은 바깥 폴더의 것으로 남는다: 이름 목록은 git이 무시하는 파일도 모은다
    assert wait_for(lambda: idle(made) and home.gone(rare), 20), traces(home.base, rare)
    assert rows(home.base) == stored - {os.path.normcase(path)}


def test_what_another_folder_still_holds_is_kept_and_not_announced(home, sent):  # noqa: F811
    inner = home.root / "keep" / "안쪽"
    inner.mkdir()
    write(inner, "txt", home.words)
    made = home.start(("keep", "keep/안쪽"))
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20)
    stored, read = rows(home.base), len(sent)
    made.show_settings("scope")
    take(made.folders.included, inner)
    assert made.folders.included.undo.text.text() == "안쪽 폴더를 뺐습니다."
    made.preferences.hide()
    assert wait_for(lambda: idle(made), 20)
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20) and rows(home.base) == stored and len(sent) == read


def test_the_note_says_what_will_be_erased(home):  # noqa: F811
    go = home.root / "go"
    made = home.start(("keep",), name_folders=[str(go)])
    made.show_settings("scope")
    (go / "안쪽").mkdir()
    assert made.folders.add_exclusion(str(go / "안쪽"))
    assert made.folders.excluded.undo.text.text() == NAMES and made.folders.excluded.undo.button.isHidden()
    take(made.folders.excluded, go / "안쪽")
    assert made.folders.excluded.undo.text.text() == "안쪽 폴더를 뺐습니다."              # 다시 찾게 하는 것이라 지울 것이 없다
    take(made.folders.naming, go)
    assert made.folders.naming.undo.text.text() == f"go 폴더를 뺐습니다. {NAMES}"
    assert made.folders.naming.undo.button.accessibleName() == "되돌리기: go 폴더를 뺐습니다."


# 저장하지 못했을 때, 드라이브가 끊겼을 때


def test_a_change_that_was_not_saved_erases_nothing(home):  # noqa: F811
    made = home.start(("keep", "go"))
    home.index(made)
    stored = rows(home.base)
    made.show_settings("scope")
    with locked(home.base / "settings.json"):
        take(made.folders.included, home.root / "go")
        assert not made.folders.add_exclusion(str(home.root / "go"))
        assert len(made.folders.included.paths()) == 2 and not made.folders.included.undo.isVisible()
        made.preferences.hide()
    made._tidy_now()
    assert wait_for(lambda: idle(made), 20) and rows(home.base) == stored and not home.gone(home.rare["go"])


@pytest.mark.parametrize("when", ["before", "after"])
def test_an_unplugged_folder_was_not_removed(home, when):  # noqa: F811
    """끊긴 드라이브의 것은 남기고, 사용자가 뺀 것만 지운다."""
    away = home.root / "멀리"
    away.mkdir()
    rare = write(away, "txt", home.words)[1]
    made = home.start(("keep", "go", "멀리"))
    home.index(made)
    made.show_settings("scope")
    hidden = away.with_name("뽑음")
    if when == "before":
        away.rename(hidden)
    take(made.folders.included, home.root / "go")
    if when == "after":
        away.rename(hidden)
    made.preferences.hide()
    assert wait_for(lambda: idle(made) and home.gone(home.rare["go"]), 20), traces(home.base, home.rare["go"])
    assert traces(home.base, rare) and inside(rows(home.base), away) and inside(rows(home.base, "names.sqlite", "entries"), away)
    hidden.rename(away)


@pytest.mark.parametrize("method", ["walk", "auto"])
def test_names_inside_a_skipped_folder_go_even_if_it_was_unplugged(home, method):  # noqa: F811
    """따로 골라 이름을 모은 뒤 바깥 폴더를 더했다. 드라이브가 끊긴 채로 안쪽 것을 뺐어도, 이어진 뒤에 지운다."""
    inner = home.root / "keep" / "node_modules" / "내 글"
    inner.mkdir(parents=True)
    path, rare = write(inner, "txt", home.words)
    made = home.start((), name_folders=[str(inner)], name_method=method, watch=False)
    assert wait_for(lambda: idle(made) and os.path.normcase(path) in rows(home.base, "names.sqlite", "entries"), 10)
    made.show_settings("scope")
    assert made.folders.add_name_folder(str(home.root / "keep"))
    assert wait_for(lambda: idle(made), 10) and os.path.normcase(path) in rows(home.base, "names.sqlite", "entries")
    hidden = home.root / "뽑음"
    wait_for(lambda: False, 0.3)
    (home.root / "keep").rename(hidden)
    take(made.folders.naming, inner)
    made.preferences.hide()
    assert wait_for(lambda: idle(made), 10)
    assert os.path.normcase(path) in rows(home.base, "names.sqlite", "entries")          # 없어 보이는 것은 뽑은 것일 수 있다
    hidden.rename(home.root / "keep")
    made._scan_names()
    assert wait_for(lambda: idle(made) and home.gone(rare[:1]), 10), traces(home.base, rare[:1])
    assert len(inside(rows(home.base, "names.sqlite", "entries"), home.root / "keep")) == 6


def test_a_folder_inside_a_skipped_one_survives_a_look_at_the_outer_folder(home, sent):  # noqa: F811
    """바깥 폴더만 다시 훑을 때, 건너뛰는 폴더 안에서 따로 고른 폴더와 git이 무시하지만 따로 고른 파일은 보이지 않는다. 목록에 있으므로 남는다."""
    inner = home.root / "keep" / "node_modules" / "내 글"
    inner.mkdir(parents=True)
    gone, path = (write(inner, "txt", home.words)[0] for _ in range(2))
    repo = home.root / "keep" / "저장소"
    repo.mkdir()
    picked = write(repo, "txt", home.words)[0]
    if git("init", "-q", cwd=repo).returncode != 0:
        pytest.skip("git init failed")
    (repo / ".gitignore").write_text("*.txt\n", encoding="utf-8")
    made = home.start(("keep", "keep/node_modules/내 글"), extra_files=[str(picked)])
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20)
    stored, read = rows(home.base), len(sent)
    assert {os.path.normcase(one) for one in (gone, path, picked)} <= stored
    made._auto_index([], [str(home.root / "keep")])
    assert wait_for(lambda: idle(made), 20) and rows(home.base) == stored and len(sent) == read
    gone.unlink()                                                          # 정말 없어진 것은 지운다
    made._auto_index([], [str(inner)])
    assert wait_for(lambda: idle(made) and rows(home.base) == stored - {os.path.normcase(gone)}, 20)


def test_what_could_not_be_looked_at_is_looked_at_again(home, monkeypatch):  # noqa: F811
    """뺀 폴더를 바깥 폴더의 규칙으로 다시 보려는데 그 바깥 폴더를 열 수 없었다. 남겨 두되 무엇을 뺐는지 잊지 않고, 열리면 지운다."""
    inner = home.root / "keep" / "node_modules" / "내 글"
    inner.mkdir(parents=True)
    words = write(inner, "txt", home.words)[1]
    made = home.start(("keep", "keep/node_modules/내 글"), watch=False)
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20)
    stored, looked = rows(home.base), []

    def closed(*args, real=services.crawler.crawl_targets, **options):
        found, covered = real(*args, **options)
        found.unreadable.add(os.path.normcase(home.root / "keep"))
        looked.append(1)
        return found, covered

    with monkeypatch.context() as patch:
        patch.setattr(services.crawler, "crawl_targets", closed)
        made.show_settings("scope")
        take(made.folders.included, inner)
        made.preferences.hide()
        assert wait_for(lambda: looked and idle(made), 10) and rows(home.base) == stored
    made._erase_leftovers()
    assert wait_for(lambda: idle(made) and rows(home.base) == {path for path in stored if not scope.contains(inner, path)}, 10)
    assert wait_for(lambda: home.gone(words), 10)


@pytest.mark.parametrize("method", ["walk", "auto"])
def test_names_come_back_when_an_exclusion_that_covered_the_folder_is_lifted(home, method):  # noqa: F811
    inner = home.root / "go" / "속"
    inner.mkdir()
    write(inner, "txt", home.words)
    made = home.start(("go", "go/속"), name_method=method, watch=False)
    assert wait_for(lambda: idle(made), 10)
    names = {path for path in rows(home.base, "names.sqlite", "entries") if scope.contains(inner, path)}
    made.show_settings("scope")
    assert names and made.folders.add_exclusion(str(home.root / "go"))
    take(made.folders.included, home.root / "go")
    made.preferences.hide()
    assert wait_for(lambda: idle(made) and not rows(home.base, "names.sqlite", "entries"), 10)
    made.show_settings("scope")
    take(made.folders.excluded, home.root / "go")
    made.preferences.hide()
    assert wait_for(lambda: idle(made) and rows(home.base, "names.sqlite", "entries") == names, 10)


# 꺼짐


def test_quitting_with_the_window_open_erases_at_the_next_start(home):  # noqa: F811
    made = home.start(("keep", "go"))
    home.index(made)
    made.show_settings("scope")
    take(made.folders.included, home.root / "go")
    assert wait_for(lambda: idle(made), 10)
    made.quit()
    assert inside(rows(home.base), home.root / "go")                        # 끄는 동안에는 지우기 시작하지 않는다
    made = home.start()
    assert wait_for(lambda: idle(made) and home.gone(home.rare["go"]), 20), traces(home.base, home.rare["go"])
    assert inside(rows(home.base), home.root / "keep")


KILLED = """
import os, sys
sys.path[:0] = {path!r}
import test_settle as t
from PySide6.QtWidgets import QApplication
from pathlib import Path
from noseout import app, ocr, prefs, services
services.engine.Embedder = t.Search
ocr.text_of_image = lambda file: ""
qt = QApplication([])
made = app.App(qt, Path({base!r}), index_factory=t.Slow, register_hotkey=False, setup=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""))
made.start()
assert t.wait_for(lambda: t.idle(made), 20)
made.show_settings("scope")
t.take(made.folders.included, {go!r})
if {close!r}:
    made.preferences.hide()
else:
    assert t.wait_for(lambda: t.idle(made), 20)
print("ready", flush=True)
while True:
    qt.processEvents()
"""


@pytest.mark.parametrize("close", [False, True])
def test_killed_before_it_was_erased(home, close):  # noqa: F811
    """창이 열린 채로, 그리고 닫아 지우기 시작한 바로 그때 프로세스가 죽는다."""
    made = home.start(("keep", "go"))
    home.index(made)
    stored = rows(home.base)
    made.quit()
    here = Path(__file__).parent
    fake = home.base.parent / "fake"
    fake.mkdir()
    ran = subprocess.Popen([sys.executable, "-c", KILLED.format(path=[str(here), str(here.parent / "src")], base=str(home.base), go=str(home.root / "go"), close=close)],
                           stdout=subprocess.PIPE, text=True, env={**os.environ, **{name: str(fake) for name in (
                               "TEMP", "TMP", "LOCALAPPDATA", "APPDATA", "USERPROFILE")}, "NOSEOUT_HOME": str(home.base)})
    try:
        assert ran.stdout.readline().strip() == "ready"
    finally:
        ran.kill()
        ran.wait(10)
    assert json.loads((home.base / "settings.json").read_text(encoding="utf-8"))["folders"] == [str(home.root / "keep")]
    made = home.start()
    assert wait_for(lambda: idle(made) and home.gone(home.rare["go"]), 20), traces(home.base, home.rare["go"])
    assert rows(home.base) == inside(stored, home.root / "keep")


# 색인기: 걷는 사이에 범위가 달라졌다


def test_a_sync_forgets_only_what_is_gone_while_the_scope_may_come_back(tmp_path):
    """빼는 것과 되돌리는 것 사이에 걸은 결과로 지우지 않는다."""
    root, turn = tmp_path / "고름", [1]
    for name in ("남음.txt", "숨음.txt", "없어짐.txt"):
        root.mkdir(exist_ok=True)
        (root / name).write_text("글", encoding="utf-8")
    with IndexStore(tmp_path / "i.sqlite") as store:
        made = Indexer(store, Slow(), settled=lambda: turn[0])
        made.sync([root])
        assert len(store.files_under(str(root))) == 3
        (root / "없어짐.txt").unlink()
        (root / "제외").mkdir()
        (root / "숨음.txt").rename(root / "제외" / "숨음.txt")
        made.sync([root])
        assert sorted(Path(p).name for p in store.files_under(str(root))) == ["남음.txt", "숨음.txt"]
        for state in (None, 2):                       # 아직 되돌릴 수 있거나, 걷는 사이에 확정했다
            turn[0] = state
            made._settled = iter([1, *[state] * 50]).__next__ if state else (lambda: None)
            made.sync([root], exclusions=[root / "제외"])
            assert sorted(Path(p).name for p in store.files_under(str(root))) == ["남음.txt", "숨음.txt"]
        made._settled = lambda: 2
        made.sync([root], exclusions=[root / "제외"])
        assert sorted(Path(p).name for p in store.files_under(str(root))) == ["남음.txt"]


def test_removed_before_and_after_the_window_was_reopened(home):  # noqa: F811
    """창을 닫고 지우기 전에 다시 열어 다른 것을 뺐다: 앞의 것은 지우고 뒤의 것은 아직 남긴다. 앞의 것을 다시 넣었으면 그것도 남긴다."""
    made = home.start(("keep", "go"))
    home.index(made)
    service, keep, go = made.indexing, str(home.root / "keep"), str(home.root / "go")
    stored = rows(home.base)
    made.quit()
    with IndexStore(home.base / "index.sqlite") as store:
        service.set_scope([keep], [], [], [])
        service.narrow()
        service.hold()
        service.set_scope([], [], [], [])
        say = service._verdict(False, store)
        assert {say(path) for path in inside(stored, Path(go))} == {places.ERASE} and {say(p) for p in inside(stored, Path(keep))} == {places.KEEP}
        service.hold()
        service.set_scope([keep, go], [], [], [])
        say = service._verdict(False, store)
        assert {say(path) for path in stored} == {places.KEEP}


# 첫 실행 창


def test_first_run_window_adds_to_what_was_chosen_meanwhile(home, monkeypatch, drive):  # noqa: F811
    monkeypatch.setattr(app, "setup_candidates", lambda: [("go", str(home.root / "go"))])
    made = app.App(home.qt, home.base, index_factory=Slow, register_hotkey=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""))
    home.apps.append(made)
    made.start()
    home.qt.processEvents()
    assert made.setup.isVisible()
    made.show_settings("scope")
    assert made.folders.add_folder(str(home.root / "keep"))
    made.preferences.hide()
    made.start_indexing(list(made.settings.folders))
    assert wait_for(lambda: idle(made), 20), state(made)
    made.setup.rows[0].box.setChecked(True)
    made.setup.ok_button.click()
    assert made.settings.name_folders == [str(drive)]
    assert made.settings.folders == [str(home.root / "keep"), str(home.root / "go")]
    assert wait_for(lambda: idle(made) and inside(rows(home.base), home.root / "go"), 20), (state(made), made.folders.state.text(), made.folders.log.toPlainText())
    assert traces(home.base, home.rare["keep"])


# 모두 지우기와 설정 창의 네 묶음


def test_erasing_everything_takes_the_undo_away_and_starts_over(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(app, "setup_candidates", lambda: [("keep", str(home.root / "keep"))])
    made = home.start(("keep", "go"), searches=start.EXAMPLES_UNTIL)
    made.may_setup = True
    home.index(made)
    made.show_settings("status")
    folders, window = made.folders, made.preferences
    take(folders.included, home.root / "go")
    window.general_undo.offer("바꿨습니다.", lambda: True)
    made.last_stats, made._ask = {"ai": {"kinds": {"doc": 1}}}, start.Ask("media", "영상이 1개 있습니다.")
    monkeypatch.setattr(erase, "erase_all", lambda base, *_, real=erase.erase_all: real(base, 1, 0))
    controls = [folders.start_button, folders.watch_box, folders.editor_box, folders.method_box, folders.walk_check_button, folders.name_pause_button,
                folders.name_cancel_button, folders.name_rescan_button, window.refresh_button, window.erase_button,
                *(section.add_button for section in folders.sections if section.add_button)]
    window.resize(window.minimumSize())
    window.status_fold.unfold()
    page = window.pages.currentWidget()

    def told() -> bool:
        """결과가 창 안에 보이는가. 지우는 동안 위의 내용이 길어진다."""
        top = window.erase_note.mapTo(page.viewport(), QPoint(0, 0)).y()
        return 0 <= top and top + window.erase_note.height() <= page.viewport().height()

    assert wait_for(lambda: page.verticalScrollBar().maximum() > 0, 5)
    page.ensureWidgetVisible(window.erase_button)
    with open(home.base / "names.sqlite", "rb"):
        home.erase(made)
        for _ in range(2):
            assert wait_for(told, 2)
            assert not any(one.isEnabled() for one in controls)
            assert not any(section.paths() or section.undo.done or section.undo.isVisible() for section in folders.sections)
            assert not window.general_undo.done and not made._ask.key and not made.examples.wanted
            assert folders.state.text() == "할 일이 없습니다." and folders.name_state.text() == "아직 모으지 않았습니다." and not folders.log.toPlainText()
            assert window.erase_note.isVisibleTo(window) and not window.failures.count()
            made.go("folders")
            assert made.setup is None                                    # 지우는 중에는 고르지 않는다
            assert wait_for(lambda: "names.sqlite" in window.erase_note.text(), 10)
    assert wait_for(lambda: not made.erasing, 10)
    assert all(one.isEnabled() for one in controls) and window.erase_note.text() == "저장된 내용을 모두 지웠습니다."
    assert made.setup is None and window.isVisible()                     # 결과를 읽는 동안에는 가리지 않는다
    wait_for(lambda: False, 1.2)                                         # 다시 센 수까지 들어왔다
    assert told()
    window.close_button.click()
    assert made.setup is not None and made.setup.isVisible() and not made.setup.chosen()
    assert made.settings.searches == 0 == json.loads((home.base / "settings.json").read_text(encoding="utf-8"))["searches"]
    assert not traces(home.base, [*home.rare["keep"], *home.rare["go"]])
    made.setup.rows[0].box.setChecked(True)                              # 새로 고르면 처음처럼 읽는다
    made.setup.ok_button.click()
    assert wait_for(lambda: idle(made) and inside(rows(home.base), home.root / "keep"), 20)
    assert not inside(rows(home.base), home.root / "go") and shown(made, home.rare["keep"][2], home.root / "keep")


def test_what_workers_say_is_shown_by_the_window_thread(home, monkeypatch):  # noqa: F811
    """색인, 이름, 찾기 스레드의 신호가 그 스레드에서 화면을 건드리면 앱이 죽을 수 있다. 화면 스레드에서만 받는다."""
    seen = []
    for owner, name in ((app.FoldersDialog, "names_progress"), (app.FoldersDialog, "names_finished"), (app.FoldersDialog, "names_paused"),
                        (app.FoldersDialog, "indexing_progress"), (app.Examples, "forget")):
        def watched(self, *args, _name=name, _real=getattr(owner, name), **options):
            seen.append((_name, threading.current_thread() is threading.main_thread()))
            return _real(self, *args, **options)
        monkeypatch.setattr(owner, name, watched)
    made = home.start(("keep", "go"))
    home.index(made)
    made.names.progress.emit(1, "")
    threading.Thread(target=lambda: (made.names.progress.emit(1, ""), made.names.paused_changed.emit(False), made.search.ready.emit(""),
                                     seen.append(("보냄", True)))).start()
    assert wait_for(lambda: ("보냄", True) in seen and {name for name, _ in seen} >= {"names_progress", "names_finished", "names_paused",
                                                                                    "indexing_progress", "forget"}, 10)
    assert wait_for(lambda: False, 0.3) is False and all(there for _, there in seen), seen


def test_first_run_window_that_was_open_is_replaced(home, monkeypatch):  # noqa: F811
    """고르다 만 첫 실행 창이 떠 있는 채로 모두 지웠다. 설정 창은 닫혀 있다: 다 지우면 바로 새 창이 뜬다."""
    monkeypatch.setattr(app, "setup_candidates", lambda: [("keep", str(home.root / "keep"))])
    made = home.start(())
    made.may_setup = True
    made.go("folders")
    old = made.setup
    old.rows[0].box.setChecked(True)
    home.erase(made)
    assert made.setup is None
    assert wait_for(lambda: made.setup is not None, 10)
    assert made.setup.isVisible() and not made.setup.chosen() and made.setup is not old


def test_nothing_of_the_first_days_is_left(home, tmp_path, monkeypatch):  # noqa: F811
    """첫 실행 창에서 고르고, 파일 수를 세고, 예시를 보고, 세 번 찾고, 부품을 미룬 뒤 모두 지웠다. 데이터 폴더와 임시 폴더 어디에도 그 파일의 이름과 글,
    찾은 말이 없고 설정도 처음으로 돌아간다."""
    temp = tmp_path / "temp"
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    chosen = home.root / "qzkeepfolderxv"
    (home.root / "keep").rename(chosen)
    monkeypatch.setattr(app, "setup_candidates", lambda: [("keep", str(chosen))])
    app.Settings([], hotkey="Ctrl+Alt+K", theme="dark", searches=0).save(home.base / "settings.json")
    made = home.start()
    made.may_setup = True
    made.go("folders")
    made.setup.rows[0].box.setChecked(True)
    assert wait_for(lambda: made.setup.rows[0].count is not None and made.setup.rows[0].count.done, 10)
    made.setup.ok_button.click()
    assert wait_for(lambda: idle(made) and rows(home.base), 20)
    made.window.summon()
    assert wait_for(lambda: made.examples.shown, 10)
    words = home.rare["keep"][:3]
    for word in words:
        assert shown(made, word, chosen)
    made._parts_later("media")
    settings = json.loads((home.base / "settings.json").read_text(encoding="utf-8"))
    assert settings["searches"] == start.EXAMPLES_UNTIL and settings["parts_later"] == ["media"]
    everything = [*home.rare["keep"], chosen.name]
    assert traces(home.base, [chosen.name])["settings.json"] and "settings.json" not in traces(home.base, words)      # 찾은 말은 적지 않는다
    home.erase(made)
    assert wait_for(lambda: not made.erasing, 10)
    assert not traces(home.base, everything) and not traces(temp, everything)
    assert json.loads((home.base / "settings.json").read_text(encoding="utf-8"))["searches"] == 0
    assert not made.examples.shown and not made.examples.wanted


# 무작위로 섞기: 모형과 견준다


class Model:
    """폴더 몇 개와 그 안의 글 파일들. 읽은 것과 모은 이름이 무엇이어야 하는지를 앱과 따로 헤아린다.
    `case`: "renamed"(폴더와 파일 이름의 대소문자가 바뀐다) | "twins"(대소문자를 구별하는 폴더에 이름의 대소문자만 다른 파일이 둘씩 있다)."""

    PLACES = ("가", "가/안", "가/node_modules/따로", "나", "나/깊이/더", "다")
    CASED = ("École", "École/안", "École/node_modules/Ärger", "나", "나/Über/더", "다")

    def __init__(self, base: Path, seed: int, case: str = ""):
        self.rng, self.home, self.root, self.case = random.Random(seed), base / f"home{seed}", base / f"files{seed}", case
        self.home.mkdir()
        self.words, self.files, self.lost, self.stale = {}, [], [], False
        self.places = self.CASED if case == "renamed" else self.PLACES
        for at, place in enumerate(self.places):
            if case == "twins":
                case_sensitive(self.root / place)
            (self.root / place).mkdir(parents=True, exist_ok=True)
            for number in range(2):
                name, word = (f"q{self.rng.getrandbits(60):015x}" for _ in "이말")         # 앞부분이 겹치지 않아야 조각으로 찾는다
                self.add(self.root / place / f"{'É' if case else ''}{name}.txt", name, word)
                if case == "twins":
                    self.add(self.root / place / f"é{name}.txt", name, f"q{self.rng.getrandbits(60):015x}")
        self.read: set[str] = set()

    def add(self, path: Path, name: str, word: str) -> None:
        path.write_text(f"적어 둔 말 {word} 끝", encoding="utf-8")
        self.files.append(path)
        self.words[self.key(path)] = (name, word)

    def key(self, path) -> str:
        """같은 파일이면 같다. 대소문자만 다른 파일이 따로 있으면 적힌 그대로 견준다."""
        return str(path) if self.case == "twins" else os.path.normcase(path)

    def keys(self, paths) -> set[str]:
        return set(map(self.key, paths))

    def turn(self) -> bool:
        """폴더나 파일 하나의 이름을 대소문자만 바꾼다."""
        path = self.rng.choice([*self.files, *(self.root / place for place in self.places)])
        letters = {a: b for pair in ("Éé", "Ää", "Üü") for a, b in (pair, pair[::-1])}
        now = next(name for name in os.listdir(path.parent) if os.path.normcase(name) == os.path.normcase(path.name))
        if now[0] not in letters:
            return False
        try:
            (path.parent / now).rename(path.parent / (letters[now[0]] + now[1:]))
        except PermissionError:              # 안쪽 폴더를 감시하는 중이면 Windows가 막는다
            return False
        return True

    def lose(self) -> None:
        """파일 하나를 지운다. 대소문자만 다른 것이 있으면 그것은 남는다."""
        path = self.files.pop(self.rng.randrange(len(self.files)))
        path.unlink()
        self.lost.append(path)
        self.read.discard(self.key(path))
        self.stale = True

    def saved(self) -> dict:
        return json.loads((self.home / "settings.json").read_text(encoding="utf-8"))

    @staticmethod
    def reached(path: Path, folders: list[str], exclusions: list[str]) -> bool:
        """가장 가까운 고른 폴더에서 내려올 때 건너뛰는 폴더를 지나지 않고, 제외한 폴더의 안도 아니다."""
        ups = list(path.parents)
        chosen, left = {Path(f) for f in folders}, {Path(e) for e in exclusions}
        if any(up in left for up in ups):
            return False
        for up in ups:
            if up in chosen:
                return True
            if up.name == "node_modules":
                return False
        return False

    def content(self, now: dict) -> set[str]:
        picked = self.keys(now["extra_files"])
        return {k for p in self.files if (k := self.key(p)) in picked or self.reached(p, now["folders"], now["exclusions"])}

    def names(self, now: dict) -> tuple[set[str], set[str]]:
        """(모여 있어야 하는 이름, 있어도 되는 이름). 이름은 겹친 폴더를 바깥 것 하나로 합쳐 훑으므로, 건너뛰는 폴더 안에서 따로 고른 것은 바깥 폴더도
        골랐으면 모으지 않을 수 있다."""
        folders = [Path(f) for f in now["folders"] + now["name_folders"]]
        outer = [str(f) for f in folders if not any(up in folders for up in f.parents)]
        least, most = (self.keys(p for p in self.files if self.reached(p, chosen, now["exclusions"])) for chosen in (outer, [str(f) for f in folders]))
        # 그런 곳은 바깥 폴더를 훑을 때 들어가지 않으므로, 디스크에서 지워진 것을 모르고 이름이 남아 있을 수 있다
        return least, most | self.keys(p for p in self.lost if self.reached(p, map(str, folders), now["exclusions"])
                                       and not self.reached(p, outer, now["exclusions"]))


def mix(qt_app, model: Model, steps: int, watch: bool = False, say=lambda *_: None) -> dict:
    """`steps`번 아무 일이나 한다. 창을 닫거나 앱이 꺼졌다 켜진 뒤마다 모형과 견준다. `watch`: 저절로 읽기를 켠다. 그러면 범위 안의 것을 더 읽어 둘
    수 있으므로, 전에 읽은 것이 모두 남았는지와 범위 밖의 것이 없는지를 본다. 한 일의 수를 돌려준다."""
    rng, root, base, count, made = model.rng, model.root, model.home, {}, None

    def start_app():
        one = app.App(qt_app, base, index_factory=Slow, register_hotkey=False, setup=False, startup=prefs.Startup(prefs.MemoryRun(), exe=""))
        one.start()
        return one

    def check(why):
        now = model.saved()
        keep = model.content(now)
        if model.stale:                          # 지워진 파일은 읽을 때 안다
            model.stale = False
            wait_for(lambda: idle(made), 20)
            made.start_indexing(list(made.settings.folders))
            made._scan_names()
            model.read |= keep
        model.read &= keep
        if watch:
            wait_for(lambda: idle(made) and not len(made.watch.batcher), 20)
            model.read |= keep & model.keys(listed(base))
        read, (least, most) = model.read, model.names(now)
        picked = model.keys(now["extra_files"])
        kept = {model.words[k][1] for k in read} | {model.words[k][0] for k in read | most | picked & set(model.words)}
        gone = [word for pair in model.words.values() for word in pair if word not in kept]

        def left() -> set[str]:                  # 남긴 낱말과 우연히 같은 조각은 세지 않는다
            return {piece for found in traces(base, gone).values() for piece in found if not any(piece in word for word in kept)}

        def right():
            files, names = listed(base), listed(base, "names.sqlite", "entries")
            return idle(made) and len(files) == len(model.keys(files)) and model.keys(files) == read and len(names) == len(model.keys(names)) \
                and least <= model.keys(names) <= most and not left()

        assert wait_for(right, 20), (why, count, now, "내용", sorted(model.keys(listed(base)) ^ read), "이름",
                                     sorted(model.keys(listed(base, "names.sqlite", "entries")) - most),
                                     sorted(least - model.keys(listed(base, "names.sqlite", "entries"))), left(), state(made))
        say(why, len(model.read), len(gone))

    app.Settings([str(root / model.places[at]) for at in (0, 2, 3)], update_check="off", watch=watch).save(base / "settings.json")
    made = start_app()
    sections = lambda: (made.folders.included, made.folders.naming, made.folders.picked, made.folders.excluded)  # noqa: E731
    try:
        made.start_indexing(list(made.settings.folders))
        model.read |= model.content(model.saved())
        check("처음")
        for _ in range(steps):
            what = rng.choices(("빼기", "더하기", "제외", "고르기", "되돌리기", "저장 실패", "읽기", "닫기", "끄기", "죽음", "끊김", "대소문자", "지움"),
                               (22, 12, 10, 6, 16, 6, 8, 12, 3, 3, 4, 14 * (model.case == "renamed"), 4 * bool(model.case)))[0]
            count[what] = count.get(what, 0) + 1
            if what not in ("닫기", "끄기", "죽음") and not made.preferences.isVisible():
                made.show_settings("scope")
            place = str(root / rng.choice(model.places))
            if what == "빼기":
                full = [section for section in sections() if section.paths()]
                if full:
                    section = rng.choice(full)
                    take(section, rng.choice(section.paths()))
            elif what == "더하기":
                rng.choice((made.folders.add_folder, made.folders.add_name_folder))(place)
            elif what == "제외":
                made.folders.add_exclusion(place)
            elif what == "고르기":
                path = str(rng.choice(model.files))
                if not made._ai_scope(path) and "node_modules" not in path:
                    made.analyze_file(path)
                    assert wait_for(lambda: idle(made), 20)
                    model.read.add(model.key(path))
            elif what == "되돌리기":
                undo = [section for section in sections() if section.undo.done]
                if undo:
                    rng.choice(undo).undo.button.click()
            elif what == "저장 실패":
                before = model.saved()
                with locked(base / "settings.json"):
                    full = [section for section in sections() if section.paths()]
                    if full:
                        take(full[0], rng.choice(full[0].paths()))
                    made.folders.add_exclusion(place)
                    made.folders.add_folder(place)
                assert {k: before[k] for k in erase.SCOPE} == {k: list(getattr(made.settings, k)) for k in erase.SCOPE}
            elif what == "읽기":
                made.start_indexing(list(made.settings.folders))
                assert wait_for(lambda: idle(made), 20)
                model.read |= model.content(model.saved())
            elif what == "대소문자":
                wait_for(lambda: idle(made), 20)
                model.turn()
            elif what == "지움":
                if len(model.files) > 6:
                    wait_for(lambda: idle(made), 20)
                    model.lose()
            elif what == "닫기":
                made.show_settings("scope")
                made.preferences.hide()
                check(what)
            elif what == "끊김":                    # 드라이브가 끊긴 채로 창을 닫는다. 뺀 것이 아니므로 남는다
                folders = [f for f in model.saved()["folders"] if Path(f).parent == root]
                if folders:
                    gone = Path(rng.choice(folders))
                    wait_for(lambda: idle(made), 20)
                    try:
                        gone.rename(gone.with_name("뽑은 것"))
                    except PermissionError:          # 안쪽 폴더를 감시하는 중이면 Windows가 이름을 바꾸지 못하게 한다: 뽑는 흉내를 낼 수 없다
                        continue
                    made.preferences.hide()
                    wait_for(lambda: idle(made), 20)
                    gone.with_name("뽑은 것").rename(gone)
                    made._scan_names()
                    made._narrow()
                    made._erase_leftovers()
                    check(what)
            else:
                if what == "끄기":
                    made.quit()
                else:                            # 프로세스가 죽은 것처럼: 아무것도 마저 하지 않고, 뺀 것을 지우라는 말도 없었다
                    made.preferences.hideEvent = lambda _event: None
                    made._settle_scope = lambda: None
                    made.quit()
                made = start_app()
                check(what)
        made.preferences.hide()
        check("끝")
    finally:
        made.quit()
    return count


@pytest.mark.parametrize("seed", range(4))
def test_any_order_of_changes_leaves_exactly_the_last_list(home, tmp_path, seed):  # noqa: F811
    """빼기, 더하기, 제외, 되돌리기, 저장 실패, 읽기, 닫기, 끄기, 죽음, 끊김을 아무렇게나 섞는다."""
    mix(home.qt, Model(tmp_path, seed), 25, watch=bool(seed % 2))


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("case", ["renamed", "twins"])
def test_any_order_of_changes_with_names_that_differ_only_in_case(home, tmp_path, case, seed):  # noqa: F811
    """위의 것에 대소문자만 바꾼 이름과, 대소문자를 구별하는 폴더에 나란히 있는 다른 파일을 섞는다. 살아 있는 파일의 것은 남고 뺀 것은 남지 않는다."""
    mix(home.qt, Model(tmp_path, seed, case), 25, watch=bool(seed % 2))


@pytest.mark.parametrize("fails", [False, True])
def test_closing_the_window_as_the_reading_ends_erases_without_waiting(home, monkeypatch, fails):  # noqa: F811
    """읽을 파일을 모두 지난 뒤, 작업이 끝났다고 알리기 전에 창을 닫았다. 그 작업은 더 지우지 않는다: 쉬었다가 하는 정리(TIDY_MS)까지 미루지 않는다."""
    made = home.start(("keep", "go"))
    home.index(made)
    monkeypatch.setattr(app, "TIDY_MS", 60_000)
    made._erase_timer.stop()
    made.show_settings("scope")
    take(made.folders.included, home.root / "go")
    last, closed = threading.Event(), threading.Event()

    def ending(*_args, **_options):
        last.set()
        closed.wait(10)
        if fails:
            raise RuntimeError("the job failed at its end")

    monkeypatch.setattr(services, "read_last", ending)
    made.start_indexing(list(made.settings.folders))
    assert wait_for(last.is_set, 10)
    made.preferences.close()
    closed.set()
    assert wait_for(lambda: idle(made) and not inside(rows(home.base), home.root / "go"), 10)
    assert inside(rows(home.base), home.root / "keep") and wait_for(lambda: home.gone(home.rare["go"]), 15)
