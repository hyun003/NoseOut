"""이름의 대소문자만 다른 것과 지우기가 만나는 자리. 같은 파일의 다른 표기면 뺀 것은 남김없이 지우고, 대소문자를 구별하는 폴더의 다른 파일이면 뺀 것만
지운다. 두 번 든 것을 하나로 합치면서 버린 글도 파일에 남지 않는다 (pathkey.py, spelling.py, places.py, erase.py)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from erase_lab import Embedder, traces, vectors_of
from noseout import erase, names, pathkey, places, services
from noseout.indexer import Chosen, Indexer
from noseout.store import IndexStore
from test_case_sensitive_folders import case_sensitive
from test_code_search import git
from test_same_path import as_before, listed, rows, spelled

PAIRS = [("École", "école"), ("Report", "REPORT"), ("Папка", "ПАПКА")]


class Lab:
    """폴더 하나와 그 색인. 파일마다 이름과 글에 드문 낱말을 넣는다."""

    def __init__(self, tmp_path):
        self.data, self.root, self.engine = tmp_path / "data", (tmp_path / "files").resolve(), Embedder()
        self.data.mkdir()
        self.root.mkdir()
        self.db = self.data / "index.sqlite"

    def write(self, path: str, word: str):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(f"적어 둔 말 {word} 끝", encoding="utf-8")
        return file

    def service(self, folders, exclusions=(), files=()) -> services.IndexService:
        made = services.IndexService(self.db, lambda *_, **__: self.engine)
        made.set_scope([str(f) for f in folders], [str(e) for e in exclusions], [], [str(f) for f in files])
        made.reports = []
        made.erased.connect(made.reports.append)
        made.prepare()
        return made

    def read(self, folders, exclusions=(), files=()) -> None:
        made, failed = self.service(folders, exclusions, files), []
        made.failed.connect(failed.append)
        made.run([str(f) for f in folders])
        assert not failed

    def narrow(self, folders, exclusions=(), files=()) -> dict:
        """설정 창을 닫았다."""
        made = self.service(folders, exclusions, files)
        made.narrow()
        made.erase(False)
        return made.reports[-1]

    def stored(self) -> set[str]:
        with IndexStore(self.db) as store:
            return set(rows(store))

    def names(self, folders, exclusions=(), hold=False) -> set[str]:
        with names.NameIndex(self.data / "names.sqlite") as index:
            index.scan(folders, exclusions, hold=hold)
            if not hold:
                erase.wipe(index.db, index.path)
            return {path for path in listed(index) if os.path.isfile(path)}


@pytest.fixture
def lab(tmp_path):
    return Lab(tmp_path)


# 한 파일의 두 표기


@pytest.mark.parametrize("before, after", PAIRS)
def test_what_is_excluded_in_another_spelling_is_erased(lab, before, after):
    """설정에 적힌 표기와 디스크의 표기가 대소문자만 다르다."""
    lab.write("남김/a.txt", "qkeepkeepkeep1")
    lab.write(f"{before}/qnamenamename2.txt", "qgonegonegone3")
    lab.read([lab.root])
    lab.names([lab.root])
    assert traces(lab.data, ["qgonegonegone3", "qnamenamename2"])
    report = lab.narrow([lab.root], [lab.root / after])
    left = {str(lab.root / "남김" / "a.txt")}
    assert report["removed"] == 1 and lab.stored() == left == lab.names([lab.root], [lab.root / after])
    assert traces(lab.data, ["qgonegonegone3", "qnamenamename2"]) == {} and traces(lab.data, ["qkeepkeepkeep1"])


def test_every_way_to_write_an_excluded_folder_erases_it(lab):
    for at, way in enumerate(spelled(lab.root / "비밀")):
        lab.write("비밀/a.txt", f"qgonegonegone{at}")
        lab.read([lab.root])
        assert lab.narrow([way.replace("비밀", "").rstrip("\\/")], [way])["removed"] == 1, way
        assert not lab.stored() and traces(lab.data, [f"qgonegonegone{at}"]) == {}


@pytest.mark.parametrize("before, after", PAIRS)
def test_a_folder_renamed_while_it_could_still_be_put_back(lab, before, after):
    """뺐지만 되돌릴 수 있는 동안 이름의 대소문자가 바뀌었다. 되돌리면 다시 읽지 않고 한 번씩만 있고, 다시 빼고 닫으면 남지 않는다."""
    lab.write("남김/a.txt", "qkeepkeepkeep1")
    lab.write(f"{before}/qnamenamename2.txt", "qgonegonegone3")
    keep, go = lab.root / "남김", lab.root / before
    lab.read([keep, go])
    lab.names([keep, go])
    sent = len(lab.engine.sent)
    made = lab.service([keep])
    made.hold()
    go.rename(lab.root / after)
    made.run([str(keep)])
    made.erase(False)
    assert len(lab.stored()) == 2 and lab.names([keep], hold=True) >= {str(keep / "a.txt")}
    lab.read([keep, go])
    now = {str(keep / "a.txt"), str(lab.root / after / "qnamenamename2.txt")}
    assert lab.stored() == now == lab.names([keep, go]) and len(lab.engine.sent) == sent
    lab.narrow([keep])
    assert lab.stored() == {str(keep / "a.txt")} == lab.names([keep])
    assert traces(lab.data, ["qgonegonegone3", "qnamenamename2"]) == {} and len(lab.engine.sent) == sent


def test_what_was_dropped_while_joining_a_double_leaves_nothing(lab):
    """École.txt로 읽은 옛 글과 école.txt로 읽은 새 글이 함께 든 색인을 하나로 합쳤다. 버린 쪽의 글과 벡터는 정리한 뒤 파일에 없고, 남긴 쪽은 바이트까지
    그대로다."""
    file = lab.write("école.txt", "qkeepkeepkeep1")
    lab.read([lab.root])
    with IndexStore(lab.db) as store:
        store.ensure_transcripts()
        as_before(store.db, "files")
        store._keyed = pathkey.NONE
        now = store.file_at(str(file))[1]
        old = store.upsert_file(str(lab.root / "École.txt"), "doc", 5, 1.0, now[3], 1, old=None)
        store.add_segment(old, "chunk", "text", text="옛 내용 qgonegonegone2", vector=lab.engine._vector("옛"))
        store.begin_transcript(old, "m", 9.0)
        store.add_line(old, 0.0, 1.0, "qsaidsaidsaid3", lab.engine._vector("말"))
        store.finish(old, "done")
        erase.wipe(store.db, lab.db)
        assert store.meta(erase.WIPED) == "1"
        kept, dropped = vectors_of(store.db, f"file = {now[0]}"), vectors_of(store.db, f"file = {old}")
    words = ["qgonegonegone2", "qsaidsaidsaid3"]
    assert traces(lab.data, words, dropped)
    sent = len(lab.engine.sent)
    lab.read([lab.root])
    with IndexStore(lab.db) as store:
        assert rows(store) == [str(file)] and store.meta(erase.WIPED) != "1"        # 정리할 것이 있다고 적혔다
        assert vectors_of(store.db) == kept
    with IndexStore(lab.db) as store:
        assert erase.wipe(store.db, lab.db) == ""
    assert traces(lab.data, words, dropped) == {} and len(lab.engine.sent) == sent
    assert traces(lab.data, ["qkeepkeepkeep1"], kept)
    with IndexStore(lab.db) as store:
        assert store.meta(erase.WIPED) == "1" and store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_the_old_spelling_is_not_left_behind(lab):
    """이름의 대소문자만 바뀌어도 전의 표기를 지운 것으로 본다."""
    folder = lab.root / "ÉÀÜ"
    lab.write("ÉÀÜ/a.txt", "qkeepkeepkeep1")
    lab.read([lab.root])
    lab.names([lab.root])
    lab.service([lab.root]).erase(True)
    assert "ÉÀÜ".encode() in lab.db.read_bytes()
    folder.rename(lab.root / "éàü")
    lab.read([lab.root])
    lab.names([lab.root])
    lab.service([lab.root]).erase(True)
    for db in (lab.db, lab.data / "names.sqlite"):
        assert "ÉÀÜ".encode() not in db.read_bytes() and "éàü".encode() in db.read_bytes(), db


# 대소문자를 구별하는 폴더의 다른 파일


@pytest.mark.parametrize("gone, left", [("É", "é"), ("é", "É"), ("A", "a"), ("a", "A")])
def test_excluding_one_folder_does_not_erase_its_twin(lab, gone, left):
    """제외한 폴더의 것만 지운다. 표기만 다른 폴더는 함께 가려지지만 읽어 둔 것은 남고, 제외를 풀면 다시 읽지 않는다."""
    case_sensitive(lab.root / "둘")
    lab.write(f"둘/{gone}/a.txt", "qgonegonegone1")
    lab.write(f"둘/{left}/b.txt", "qkeepkeepkeep2")
    lab.read([lab.root])
    named = lab.names([lab.root])
    hidden, kept, sent = [lab.root / "둘" / gone], str(lab.root / "둘" / left / "b.txt"), len(lab.engine.sent)
    report = lab.narrow([lab.root], hidden)
    assert report["removed"] == 1 and report["next"] is None
    lab.read([lab.root], hidden)                          # 그 뒤에 훑어도
    lab.narrow([lab.root], hidden)
    assert lab.stored() == {kept} and traces(lab.data, ["qgonegonegone1"]) == {} and traces(lab.data, ["qkeepkeepkeep2"])
    assert lab.names([lab.root], hidden) == named & {kept}
    (lab.root / "둘" / gone / "a.txt").unlink()
    lab.read([lab.root])
    assert lab.stored() == {kept} and len(lab.engine.sent) == sent
    assert lab.names([lab.root]) == {kept} or gone.isascii()        # 이름 목록에는 영어 대소문자만 다른 것 가운데 하나만 들어간다


@pytest.mark.parametrize("chosen, other", [("É", "é"), ("é", "É"), ("A", "a"), ("a", "A")])
def test_a_twin_of_a_chosen_folder_is_not_chosen(lab, chosen, other):
    """바깥 폴더를 빼고 안의 하나만 남겼다. 표기만 다른 폴더의 것은 고르지 않았으므로 지운다."""
    case_sensitive(lab.root / "둘")
    lab.write(f"둘/{chosen}/a.txt", "qkeepkeepkeep1")
    lab.write(f"둘/{other}/qnamenamename2.txt", "qgonegonegone3")
    lab.read([lab.root])
    lab.names([lab.root])
    only, kept = [lab.root / "둘" / chosen], {str(lab.root / "둘" / chosen / "a.txt")}
    assert lab.narrow(only)["removed"] == 1
    assert lab.stored() == kept == lab.names(only)
    assert traces(lab.data, ["qgonegonegone3", "qnamenamename2"]) == {} and traces(lab.data, ["qkeepkeepkeep1"])


@pytest.mark.parametrize("picked, other", [("É", "é"), ("é", "É"), ("A", "a"), ("a", "A")])
def test_a_twin_of_a_picked_file_is_not_picked(lab, picked, other):
    case_sensitive(lab.root / "둘")
    one, two = lab.write(f"둘/{picked}.txt", "qkeepkeepkeep1"), lab.write(f"둘/{other}.txt", "qgonegonegone2")
    lab.read([lab.root])
    assert lab.stored() == {str(one), str(two)}
    assert lab.narrow([], files=[one])["removed"] == 1
    assert lab.stored() == {str(one)} and traces(lab.data, ["qgonegonegone2"]) == {} and traces(lab.data, ["qkeepkeepkeep1"])
    # 고르지 않은 쪽이 바뀌었다는 알림이 와도 읽지 않고, 고른 쪽이 없어졌다는 알림에는 그것만 지운다
    made, sent = lab.service([], files=[one]), len(lab.engine.sent)
    made.run_changes([], [str(two)], [])
    assert lab.stored() == {str(one)} and len(lab.engine.sent) == sent
    lab.read([lab.root], files=[one])
    one.unlink()
    lab.service([lab.root], files=[one]).run_changes([str(lab.root)], [str(one)], [])
    assert lab.stored() == {str(two)} and traces(lab.data, ["qgonegonegone2"])


def test_removing_one_picked_twin_erases_only_that(lab):
    """git이 무시해 따로 골라야만 읽는 둘 가운데 하나를 뺐다."""
    case_sensitive(lab.root / "둘")
    if git("init", "-q", cwd=lab.root / "둘").returncode != 0:
        pytest.skip("git init failed")
    one, two, other = lab.write("둘/É.txt", "qkeepkeepkeep1"), lab.write("둘/é.txt", "qgonegonegone2"), lab.write("밖.txt", "qotherotherother")
    (lab.root / "둘" / ".gitignore").write_text("*.txt\n", encoding="utf-8")
    lab.read([lab.root], files=[one, two])
    assert lab.stored() == {str(one), str(two), str(other)}
    made = lab.service([lab.root], files=[one])
    made.hold()
    made.run([str(lab.root)])                          # 창을 닫기 전에 한 번 더 읽으면 남아 있고, 뺀 것을 잊지 않는다
    assert lab.stored() == {str(one), str(two), str(other)}
    assert lab.narrow([lab.root], files=[one])["removed"] == 1
    assert lab.stored() == {str(one), str(other)} and traces(lab.data, ["qgonegonegone2"]) == {}


def test_unpicking_one_twin_leaves_the_other_that_a_folder_still_holds(lab):
    """고른 폴더 안의 É.txt를 따로 골랐다가 뺐다. 뺀 것을 폴더의 규칙으로 다시 볼 때, 표기만 다른 é.txt까지 사라진 것으로 보지 않는다."""
    case_sensitive(lab.root / "둘")
    one, two = lab.write("둘/É.txt", "qoneoneoneone1"), lab.write("둘/é.txt", "qtwotwotwotwo2")
    lab.read([lab.root], files=[one])
    sent = len(lab.engine.sent)
    assert lab.narrow([lab.root])["removed"] == 0
    assert lab.stored() == {str(one), str(two)} and len(lab.engine.sent) == sent


def test_a_folder_removed_while_the_last_change_is_settled_is_not_forgotten(lab, monkeypatch):
    """범위 밖의 것을 헤아리는 사이에 폴더를 빼고 창을 닫았다. 무엇을 뺐는지 잊지 않고 다음 차례에 지운다."""
    inner = lab.write("node_modules/따로/a.txt", "qgonegonegone1").parent
    lab.write("b.txt", "qkeepkeepkeep2")
    lab.read([lab.root, inner])
    made = lab.service([lab.root, inner])

    def looked(*args, real=made._overlooked):
        found = real(*args)
        if len(made.folders) == 2:
            made.hold()
            made.set_scope([str(lab.root)], [], [], [])
            made.narrow()
        return found

    monkeypatch.setattr(made, "_overlooked", looked)
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["next"] == 0.0             # 바로 다시 온다
    made.erase(False)
    assert lab.stored() == {str(lab.root / "b.txt")} and traces(lab.data, ["qgonegonegone1"]) == {}


def test_what_cannot_be_told_apart_now_is_kept(tmp_path, monkeypatch):
    """드라이브가 빠져 있어 같은 폴더의 다른 표기인지 다른 폴더인지 알 수 없으면 지우지 않고 나중에 다시 본다. 표기가 그대로면 바로 지운다."""
    monkeypatch.setattr(places, "look", lambda folder: None)
    here = places.Range(["Q:\\글"], ["Q:\\글\\École"], known={places.key("Q:\\글"): ["Q:\\글"]})
    assert here.verdict("Q:\\글\\École\\a.txt") == places.ERASE
    assert here.verdict("Q:\\글\\école\\a.txt") == places.LATER and not here.allows("Q:\\글\\école\\a.txt")
    assert here.verdict("Q:\\글\\a.txt") == places.KEEP


def test_ordinary_paths_do_not_touch_the_disk(tmp_path, monkeypatch):
    """파일마다 부르므로, 표기가 같으면 디스크를 보지 않는다."""
    root = tmp_path.resolve()
    here = Chosen([str(root)], [str(root / "École")], [str(root / "école" / "b.txt")])
    here.verdict(str(root / "a.txt"))
    monkeypatch.setattr(os, "lstat", lambda *_: pytest.fail("looked at the disk"))
    assert [here.verdict(str(root / name)) for name in ("a.txt", "École\\a.txt")] == [places.KEEP, places.ERASE]


def test_a_roots_note_from_before_still_fits(lab):
    """저장된 폴더의 키를 os.path.normcase로 적던 때의 색인."""
    for name in ("École", "ＡＢＣ", "보통"):
        lab.write(f"{name}/a.txt", f"q{name}")
    folders = [lab.root / name for name in ("École", "ＡＢＣ", "보통")]
    lab.read(folders)
    with IndexStore(lab.db) as store:
        assert {os.path.normcase(folder) for folder in folders} == set(places.load(store.db))
        store.set_meta("roots", '{"' + str(lab.root).replace("\\", "/") + '/École": ["x"]}')
        assert places.load(store.db) == {places.key(folders[0]): ["x"]}
    with IndexStore(lab.db) as store:
        Indexer(store, lab.engine).sync(folders)
        assert places.load(store.db)[places.key(folders[0])][-1] == str(folders[0])
