"""엔진 쉬기·사진 미리 읽기와 지우기(erase.py)가 만나는 곳. 미리 읽는 것이 지운 것을 되살리거나 어디에 남기지 않고, 지운 것의 흔적을 정리하는 일과
엔진을 끄는 일이 서로 깨우거나 미루지 않는다."""

import json
import os
import threading
from pathlib import Path

import pytest

from erase_lab import traces
from noseout import app, erase, places, reading, services
from noseout.store import IndexStore
from test_ahead import opened, photos, Slow  # noqa: F401
from test_engine_rest import clock, home, lab, LATER, slept  # noqa: F401
from test_search_engine_restart import service  # noqa: F401
from test_settings import qt, wait_for  # noqa: F401


@pytest.fixture
def two(tmp_path):
    """작은 사진 둘이 든 keep 다음에 사진 넷이 든 go를 읽는다."""
    root = tmp_path / "files"
    root.mkdir()
    photos(tmp_path, 2, name="a{:02d}.jpg").rename(root / "keep")
    go = photos(tmp_path, 6, name="b{:02d}.jpg").rename(root / "go")
    for name in ("b00.jpg", "b01.jpg"):
        (go / name).unlink()                     # keep의 사진보다 모두 크게: 나중에 읽는다
    return root


def indexing(tmp_path, folders, on):
    """IndexService 하나와 그 엔진. `on(이름, 서비스)`는 엔진이 그 사진을 받아 답하는 사이에 불린다."""
    made = services.IndexService(tmp_path / "data" / "index.sqlite", embedder_factory=lambda: made.engine)
    made.engine = Slow(lambda name: on(name, made))
    made.db.parent.mkdir(exist_ok=True)
    made.set_scope([str(one) for one in folders], [], [], [])
    made.narrow()
    made.prepare()
    return made


def stored(made) -> dict:
    with IndexStore(made.db) as store:
        return {Path(path).name: state for path, state in store.db.execute("SELECT path, state FROM files")}


@pytest.mark.parametrize("how", ["drop", "exclude", "delete"])
def test_what_was_read_ahead_is_not_saved_after_it_was_erased(tmp_path, two, opened, how):  # noqa: F811
    """go의 사진을 이미 미리 풀어 두었는데 그 폴더를 빼거나, 제외하거나, 파일을 지웠다."""
    keep, go = two / "keep", two / "go"

    def on(name, made):
        if name != "a01.jpg":
            return
        assert wait_for(lambda: {"b02.jpg", "b03.jpg"} <= {one for one, _ in opened}, 5)
        if how == "delete":
            for path in go.iterdir():
                path.unlink()
            return
        made.set_scope([str(keep)] if how == "drop" else [str(two)], [] if how == "drop" else [str(go)], [], [])
        made.narrow()

    made = indexing(tmp_path, [keep, go] if how == "drop" else [two], on)
    made.run(list(made.folders))
    if how == "delete":
        assert made.engine.asked == ["a00.jpg", "a01.jpg"] and "done" not in {state for name, state in stored(made).items() if name[0] == "b"}
        made.prepare()
        made.run(list(made.folders))                     # 지워진 파일은 다음 확인에서 색인에서도 없어진다
    made.erase(False)
    assert made.engine.asked[:2] == ["a00.jpg", "a01.jpg"] and not [name for name in made.engine.asked if name[0] == "b"]
    assert stored(made) == {"a00.jpg": "done", "a01.jpg": "done"}
    assert traces(made.db.parent, ["b02.jpg", "b03.jpg", "b04.jpg"]) == {}
    assert sorted(path.name for path in made.db.parent.iterdir()) == ["index.sqlite"]


def test_what_is_dropped_while_the_engine_answers_about_it_is_erased(tmp_path, two):
    """엔진이 답하던 바로 그 사진이 든 폴더를 뺐다. 그 답은 다음 파일로 넘어가며 지워진다."""
    keep, go = two / "keep", two / "go"

    def on(name, made):
        if name == "b02.jpg":
            made.set_scope([str(keep)], [], [], [])
            made.narrow()

    made = indexing(tmp_path, [keep, go], on)
    made.run([str(keep), str(go)])
    made.erase(False)
    assert made.engine.asked == ["a00.jpg", "a01.jpg", "b02.jpg"] and stored(made) == {"a00.jpg": "done", "a01.jpg": "done"}
    assert traces(made.db.parent, ["b02.jpg", "b03.jpg"]) == {}


def test_what_is_put_back_before_the_window_closes_is_read(tmp_path, two):
    """설정 창에서 뺐다가 되돌렸다. 그 사이 미리 읽지 못했거나 버린 사진도 제 차례에 읽는다."""
    keep, go = two / "keep", two / "go"

    def on(name, made):
        if name in ("a00.jpg", "a01.jpg"):
            made.hold()
            made.set_scope([str(keep)] if name == "a00.jpg" else [str(keep), str(go)], [], [], [])
        if name == "a01.jpg":
            made.narrow()

    made = indexing(tmp_path, [keep, go], on)
    made.run([str(keep), str(go)])
    made.erase(False)
    assert set(stored(made).values()) == {"done"} and len(stored(made)) == 6


def test_reading_ahead_does_not_touch_the_index_from_another_thread(tmp_path, two, opened, monkeypatch):  # noqa: F811
    """색인 연결은 색인 스레드만 쓸 수 있다. 미리 읽는 스레드가 거기서 범위를 읽으면 폴더가 가리키던 주소를 모르는 범위로 판정하고, 그것이 색인
    스레드에도 남는다."""
    here, asked, real = threading.get_ident(), [], places.load

    def load(db):
        asked.append(threading.get_ident() == here)
        return real(db)

    monkeypatch.setattr(places, "load", load)
    made = indexing(tmp_path, [two], lambda name, made: None)
    made.run([str(two)])
    assert set(stored(made).values()) == {"done"} and sum(not own for _, own in opened) >= 4
    assert all(asked) and made._ranges[False, False][2].known


# 앱이 죽은 뒤에 남는 쪽지


@pytest.mark.parametrize("gone, left", [(["go"], ["a00.jpg"]), (["keep"], ["b02.jpg", "b03.jpg"]), (["keep", "go"], [])])
def test_the_note_forgets_pictures_read_ahead_that_were_taken_out(tmp_path, two, gone, left):
    made = indexing(tmp_path, [two], lambda name, made: None)
    made.run([str(two)])
    note = reading.ReadingNote()
    note.begin(made.db, str(two / "keep" / "a00.jpg"), 1, 1.0, 1)
    for name in ("b02.jpg", "b03.jpg"):
        note.begin_ahead(made.db, str(two / "go" / name), 1, 1.0, 1)
    draft = made.db.with_name("index.sqlite.reading.new")
    draft.write_text(str(two / "go" / "b04.jpg"), encoding="utf-8")       # 고쳐 쓰다가 죽었다
    made.set_scope([str(two)], [str(two / name) for name in gone], [], [])
    made.narrow()
    made.erase(True)
    assert not draft.exists()
    found = reading.take(made.db)
    assert [Path(one["path"]).name for one in ([found, *found.get("ahead", ())] if found else ())] == left
    assert not traces(made.db.parent, [name for name in ("b02.jpg", "b03.jpg") if "go" in gone])


def test_erasing_everything_takes_the_half_written_note(tmp_path):
    for name in ("index.sqlite.reading", "index.sqlite.reading.new", "code.sqlite.reading.new"):
        (tmp_path / name).write_text(json.dumps({"path": "secret"}))
    erase.begin(tmp_path, False)
    assert erase.carry_out(tmp_path, tries=1, wait=0).whole and not list(tmp_path.iterdir())


# 흔적 정리와 엔진 끄기


def test_cleaning_up_neither_wakes_nor_uses_nor_holds_the_engine(home, lab, clock, monkeypatch):  # noqa: F811
    """지운 것의 흔적을 정리하고 나면 창에 남은 말로 다시 찾는다. 꺼 둔 엔진은 그대로 쉬고, 정리는 10분을 다시 세지도 늦추지도 않는다."""
    it = home()
    extra = it.root / "sub"
    extra.mkdir()
    it._file("sub/second.txt", "lighthouse second " * 5)
    it.app.start_indexing([str(it.root)])
    assert wait_for(lambda: not it.app.index_active)
    it.ask("lighthouse")
    assert wait_for(lambda: len(it.window.content_hits) == 2)
    clock(LATER - 60)
    monkeypatch.setattr(app, "TIDY_MS", 50)
    used, done = it.app.search.used_at, []
    it.app.indexing.erased.connect(done.append)
    it.app._change_scope(exclusions=[str(extra)])
    assert wait_for(lambda: any(report["removed"] for report in done), 10)
    wait_for(lambda: False, 0.3)
    assert it.app.search.used_at == used and not it.app.search.resting
    clock(120)
    assert wait_for(lambda: it.app.search.resting)               # 정리한 때부터 다시 10분이 아니다
    launched = lab.launches
    for _ in range(3):                                            # 쉬는 동안에도 정리는 제때 하고, 엔진은 그대로 쉰다
        seen = len(done)
        it.app._tidy_now()
        assert wait_for(lambda: len(done) > seen)
        it.app._erased({"removed": 1, "problem": "", "next": None})
        wait_for(lambda: False, 0.1)
    assert it.app.search.resting and lab.launches == launched


def test_a_long_cleanup_does_not_keep_the_engine_on(home, lab, clock, monkeypatch):  # noqa: F811
    """큰 색인을 다시 쓰는 데 1분이 걸려도 그동안 검색 엔진을 끌 수 있고, 엔진을 끄는 것이 다시 쓰기를 그만두게 하지 않는다."""
    it = home()
    gate, ended = threading.Event(), []

    def wipe(db, path, stop, wait=10.0):
        gate.wait(10)
        ended.append(stop())
        return ""

    monkeypatch.setattr(erase, "wipe", wipe)
    monkeypatch.setattr(erase, "due", lambda db, first=False: 0.0)
    it.app._tidy_now()
    assert wait_for(lambda: it.app.indexing.running)
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    gate.set()
    assert wait_for(lambda: ended and not it.app.indexing.running) and not any(ended)       # 켜자마자 한 것과 겹쳐 두 번일 수 있다


def test_erasing_everything_forgets_the_words_that_were_searched(home, lab, clock):  # noqa: F811
    """꺼 둔 엔진이 켜지기를 기다리던 말과 최근에 찾은 말의 벡터도 놓는다. 켜진 뒤에 그 말로 찾지 않는다."""
    it = home()
    it.ask("lighthouse")
    assert wait_for(lambda: it.window.content_state == "done")
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    gate, seen = threading.Event(), []
    lab.on_launch = lambda: gate.wait(10)
    it.app.search.results.connect(lambda request, text, hits: seen.append(text))
    it.ask("harbour")
    assert wait_for(lambda: it.window.waking and it.app.search._waiting)
    it.app.preferences.confirm_erase = lambda offered: (True, False)
    it.app.erase_everything()
    assert wait_for(lambda: it.app.erasing is None, 20) and it.app.search._waiting is None
    gate.set()
    assert wait_for(lambda: not it.app.search.resting)
    wait_for(lambda: False, 0.2)
    assert not seen and not any("harbour" in prompt or "lighthouse" in prompt for prompt in it.app.search._vectors)
    assert not it.window.hits and not it.window.waking


def test_a_picked_row_does_not_outlive_its_folder(home, lab, clock):  # noqa: F811
    """고른 줄은 다시 찾아도 남지만, 그 폴더를 제외했으면 아직 지우기 전이어도(설정 창이 열려 있어도) 남지 않는다."""
    it = home()
    inner = it.root / "sub"
    inner.mkdir()
    it._file("sub/second.txt", "lighthouse second " * 5)
    it.app.start_indexing([str(it.root)])
    assert wait_for(lambda: not it.app.index_active)
    it.ask("lighthouse")
    assert wait_for(lambda: len(it.window.content_hits) == 2)
    it.window.pick()
    while not it.window.picked.endswith("second.txt"):
        before = it.window.picked
        it.window.move_selection(1)
        assert it.window.picked != before
    it.app.show_settings("scope")
    it.app._change_scope(exclusions=[str(inner)])
    for _ in range(3):
        it.window._send(asked=False)
        wait_for(lambda: it.window.content_state == "done", 5)
    assert [os.path.basename(hit.path) for hit in it.window.content_hits] == ["harbour.txt"]
    assert not (it.window.picked or "").endswith("second.txt")


def test_what_the_search_engine_says_reaches_the_window_on_its_own_thread(home, lab, monkeypatch):  # noqa: F811
    """쉬기 때문에 새로 생긴 신호도 화면 스레드에서만 화면을 건드린다."""
    seen = []
    for owner, name in ((app.SearchWindow, "show_early"), (app.SearchWindow, "engine_is_awake"), (app.Examples, "forget")):
        def watched(self, *args, _name=name, _real=getattr(owner, name), **options):
            seen.append((_name, threading.current_thread() is threading.main_thread()))
            return _real(self, *args, **options)
        watched.__name__ = name            # 신호는 받는 쪽을 이름으로 찾는다. 이름이 다르면 보낸 스레드에서 부른다
        monkeypatch.setattr(owner, name, watched)
    it = home()
    sent = threading.Thread(target=lambda: (it.app.search.early.emit(-5, "", []), it.app.search.awake.emit()))
    sent.start()
    sent.join()
    assert wait_for(lambda: {name for name, _ in seen} == {"show_early", "engine_is_awake", "forget"}, 5)
    assert all(there for _, there in seen), seen


def test_taking_a_file_out_in_settings_does_not_wake_the_engine(home, lab, clock):  # noqa: F811
    """하나씩 고른 파일을 뺐다. 창에 남은 말로 저절로 다시 찾지만 사용자가 찾은 것이 아니다."""
    it = home()
    extra = it.base.parent / "alone.txt"
    extra.write_text("lighthouse alone", encoding="utf-8")
    assert it.app._change_settings(extra_files=[str(extra)])
    it.ask("lighthouse")
    assert wait_for(lambda: it.window.content_state == "done")
    clock(LATER)
    assert wait_for(lambda: it.app.search.resting)
    used = it.app.search.used_at
    it.app._save_extra([])
    wait_for(lambda: False, 0.3)
    assert it.app.search.resting and lab.launches == 1 and it.app.search.used_at == used
