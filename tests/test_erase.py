"""지운 것이 저장된 파일에 남지 않는가 (erase.py). 드문 낱말을 넣어 색인하고 지운 뒤, 데이터 폴더의 모든 파일을 바이트로 뒤진다."""

import bisect
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from erase_lab import KINDS, Embedder, Words, contents, touch_later, traces, vectors_of, write  # noqa: E402
from noseout import erase, indexer as indexer_module, logs, names, ocr, scope, services, store as store_module  # noqa: E402
from noseout.indexer import Chosen, Indexer  # noqa: E402
from noseout.store import IndexStore  # noqa: E402


@pytest.fixture(autouse=True)
def read_names_as_screens(monkeypatch):
    """화면 속 글자를 읽는 자리에 정해 둔 글을 준다(Windows OCR 없이)."""
    monkeypatch.setattr(ocr, "readable", lambda file: file)
    monkeypatch.setattr(ocr, "text_of_image", lambda file: SCREEN["text"])
    SCREEN["text"] = ""


SCREEN = {"text": ""}


class Library:
    """종류마다 문서가 여럿인 폴더와 그 색인. `data`에는 앱이 저장하는 것만 둔다."""

    def __init__(self, tmp_path: Path, seed: int = 1, fill: int = 12):
        self.words, self.root, self.data = Words(seed), tmp_path / "files", tmp_path / "data"
        self.keep, self.go = self.root / "keep", self.root / "go"
        for folder in (self.keep, self.go, self.data):
            folder.mkdir(parents=True)
        self.db, self.rare, self.control = self.data / "index.sqlite", {}, [self.words.english() for _ in range(40)]
        SCREEN["text"] = f"{self.words.english()} {self.words.korean()}"
        for folder in (self.keep, self.go):
            for kind in KINDS:
                for _ in range(fill if kind in ("txt", "md") else 2):
                    path, rare = write(folder, kind, self.words)
                    self.rare[path] = rare
        self.sync()

    def sync(self, roots=None, **options):
        with IndexStore(self.db) as store:
            report = Indexer(store, Embedder()).sync(roots or [self.root], **options)
            store.empty_log()
        return report

    def words_under(self, folder: Path) -> list[str]:
        return [word for path, rare in self.rare.items() if folder in path.parents for word in rare]

    def vectors_under(self, folder: Path) -> list[bytes]:
        with IndexStore(self.db) as store:
            own = vectors_of(store.db, f"path LIKE '{folder}%'")
            others = set(vectors_of(store.db, f"path NOT LIKE '{folder}%'"))
        return [vector for vector in own if vector not in others]

    def wipe(self) -> None:
        with IndexStore(self.db) as store:
            assert erase.wipe(store.db, self.db) == ""

    def left(self, words, vectors=()) -> dict:
        assert traces(self.data, self.control) == {}          # 우연히 맞는 일은 없다
        return traces(self.data, words, vectors)


@pytest.fixture
def library(tmp_path):
    return Library(tmp_path)


def service(library, folders, exclusions=(), files=(), code=()):
    made = services.IndexService(library.db, Embedder)
    made.set_scope([str(f) for f in folders], [str(e) for e in exclusions], [str(c) for c in code], [str(f) for f in files])
    made.reports = []
    made.erased.connect(made.reports.append)
    return made


# 지우기


def remove_files(library):
    for path in list(library.rare):
        if library.go in path.parents:
            path.unlink()
    library.sync()


def rewrite_files(library):
    """이름은 그대로 두고 내용을 바꾼다. 이름의 낱말은 남아야 하므로 찾지 않는다."""
    for path in list(library.rare):
        if library.go in path.parents:
            if path.suffix in (".txt", ".md"):
                path.write_text(library.words.filler(60), encoding="utf-8")
                touch_later(path)
                library.rare[path] = library.rare[path][-2:]
            else:
                path.unlink()
    library.sync()


def exclude(library):
    library.sync(exclusions=[library.go])


def drop_folder(library):
    made = service(library, [library.keep])
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["removed"] and made.reports[-1]["next"] is None


def exclude_in_settings(library):
    made = service(library, [library.root], [library.go])
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["removed"]


@pytest.mark.parametrize("how", [remove_files, rewrite_files, exclude, drop_folder, exclude_in_settings], ids=lambda f: f.__name__)
def test_what_was_erased_is_in_no_file(library, how):
    vectors = library.vectors_under(library.go)
    before = library.left(library.words_under(library.go), vectors)
    assert before and vectors          # 지우기 전에는 이 도구가 찾는다
    with IndexStore(library.db) as store:
        kept = {path for (path,) in store.db.execute("SELECT path FROM files") if str(library.keep) in path}
    how(library)
    # 커밋한 바로 뒤: -wal은 비었고, 지운 행의 글과 벡터가 그 자리에 없다
    assert not (library.data / "index.sqlite-wal").exists() or not (library.data / "index.sqlite-wal").stat().st_size
    assert all("vector" not in found for found in library.left([], vectors).values())
    library.wipe()
    assert library.left(library.words_under(library.go), vectors) == {}
    with IndexStore(library.db) as store:
        assert {path for (path,) in store.db.execute("SELECT path FROM files") if str(library.keep) in path} == kept
        assert store.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        store.db.execute("INSERT INTO fts(fts) VALUES('integrity-check')")
    assert library.left(library.words_under(library.keep)[:1])         # 남긴 것은 그대로 있다


def test_a_single_deletion_leaves_no_word_right_away(library):
    """몇 개만 지울 때는 다시 쓰기 전에도 낱말까지 바로 없어진다."""
    gone = [path for path in library.rare if path.parent == library.go][:5]
    words = [word for path in gone for word in library.rare[path]]
    with IndexStore(library.db) as store:
        for path in gone:
            store.remove_file(store.file_at(str(path))[1][0])
        store.commit()
        assert store.empty_log()
        assert erase.due(store.db) is not None
    whole = [word for word in words for data in contents(library.data).values() if word.encode() in data.lower()]
    assert whole == []


def test_signposts_of_the_word_index_go_too(tmp_path):
    """낱말 색인은 덩이 안의 자리를 찾으려고 낱말의 앞부분을 따로 적어 둔다. 덩이가 하나뿐이면 optimize가 아무것도 하지 않아 그것이 남는다."""
    words = Words(31)
    with IndexStore(tmp_path / "index.sqlite") as store:
        for row in range(1, 3001):
            store.db.execute("INSERT INTO fts(rowid, body) VALUES(?, ?)", (row, " ".join(words.english() for _ in range(5))))
        erase.wipe(store.db, store.path)

        def strangers() -> int:
            """살아 있는 어떤 낱말의 앞부분도 아닌 것의 수."""
            store.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.living USING fts5vocab(main, fts, row)")
            living = sorted(term.encode() for (term,) in store.db.execute("SELECT term FROM temp.living"))
            posts = [bytes(term)[1:] for (term,) in store.db.execute("SELECT CAST(term AS BLOB) FROM fts_idx")]
            return sum(not living[at:at + 1] or not living[at].startswith(post) for post in posts if post
                       for at in [bisect.bisect_left(living, post)])

        assert strangers() == 0
        store.db.execute("INSERT INTO fts(fts, rank) VALUES('secure-delete', 1)")
        store.db.execute("DELETE FROM fts WHERE rowid % 3")
        erase.mark_soon(store.db)
        store.commit()
        assert strangers() > 0 and store.db.execute("SELECT count(DISTINCT segid) FROM fts_idx").fetchone() == (1,)
        assert erase.wipe(store.db, store.path) == "" and strangers() == 0


def test_transcript_is_erased_with_the_file(tmp_path):
    words = Words(5)
    data = tmp_path / "data"
    said, kept = [words.korean() for _ in range(20)], [words.korean() for _ in range(20)]
    with IndexStore(data / "index.sqlite") as store:
        store.ensure_transcripts()
        files = [store.upsert_file(rf"C:\x\{n}.m4a", "audio", 1, 1.0, n, 1) for n in range(2)]
        vectors = [Embedder()._vector(word) for word in said]
        for file, lines in zip(files, (said, kept)):
            store.begin_transcript(file, "m", 60.0)
            for at, (word, vector) in enumerate(zip(lines, vectors)):
                store.add_line(file, at, at + 1, f"오늘은 {word} 이야기를 합니다", vector if lines is said else None)
            store.set_transcript(file, "done", 60.0)
        store.commit()
        assert erase.due(store.db) is None
        stored = [vector.astype(np.float16).tobytes() for vector in vectors]
        assert traces(data, said, stored)
        store.remove_file(files[0])
        store.commit()
        assert erase.wipe(store.db, store.path) == ""
        assert traces(data, said, stored) == {} and len(store.lines(files[1])) == 20


# 이름 목록


def test_names_leave_the_list(tmp_path):
    words, root, data = Words(7), tmp_path / "files", tmp_path / "data"
    rare = {}
    for folder in ("keep", "go", "secret"):
        (root / folder).mkdir(parents=True)
        for _ in range(60):
            name = [words.english(), words.korean()]
            (root / folder / f"{' '.join(name)}.bin").write_bytes(b"")
            rare.setdefault(folder, []).extend(name)
    index = names.NameIndex(data / "names.sqlite")
    index.scan([root], [])
    assert erase.due(index.db) is None
    erase.empty_log(index.db)
    assert traces(data, rare["go"])
    first = rare["go"][:2]                   # 하나만 지우면 다시 쓰기 전에도 바로 없다
    (root / "go" / f"{' '.join(first)}.bin").unlink()
    index.scan([root], [])
    assert erase.empty_log(index.db) and traces(data, first) == {} and traces(data, rare["go"][2:])
    shutil.rmtree(root / "go")
    index.scan([root], [root / "secret"])
    assert erase.due(index.db) == 0          # 제외해서 지웠다: 기다리지 않는다
    assert erase.wipe(index.db, index.path) == "" and erase.due(index.db) is None
    assert traces(data, rare["go"] + rare["secret"]) == {}
    assert traces(data, rare["keep"][:1])
    old = root / "keep" / f"{' '.join(rare['keep'][:2])}.bin"
    old.rename(old.with_name(old.name.upper()))           # 대소문자만 바뀐 이름도 옛 이름을 지운 것이다
    index.scan([root], [root / "secret"])
    assert erase.due(index.db) is not None
    assert erase.empty_log(index.db) and old.name.upper().encode() in b"".join(contents(data).values())
    old.with_name(old.name.upper()).rename(old)           # 소문자로 바꾼 꼴은 찾기용 열에 늘 있으므로 대문자가 없어졌는지 본다
    index.scan([root], [root / "secret"])
    assert erase.empty_log(index.db) and old.name.upper().encode() not in b"".join(contents(data).values())
    index.close()


# 언제 다시 쓰는가


def test_rewriting_waits_in_proportion_to_the_size(tmp_path, monkeypatch):
    with IndexStore(tmp_path / "index.sqlite") as store:
        file = store.upsert_file(r"C:\x\a.txt", "doc", 1, 1.0, 1, 1)
        store.commit()
        assert erase.due(store.db) is None                       # 새 색인에는 지운 것이 없다
        store.remove_file(file)
        store.commit()
        assert 0 < erase.due(store.db) <= 300
        monkeypatch.setattr(erase, "_bytes", lambda db: 1000 << 20)
        assert 9 * 3600 < erase.due(store.db) <= 10 * 3600
        assert 0 < erase.due(store.db, first=True) <= 3600       # 앱을 켠 뒤에는 한 시간 안에
        store.set_meta(erase.WIPED_AT, str(time.time() + 10 ** 9))      # 시계가 뒤로 갔다
        assert erase.due(store.db) <= 10 * 3600
        erase.mark_soon(store.db)
        assert erase.due(store.db) == 0
        store.db.rollback()
        assert erase.due(store.db) > 0


def test_index_of_an_older_version_is_rewritten_once(library):
    """표시도 방아쇠도 없고, 지운 것을 덮지 않던 버전의 색인."""
    words = library.words_under(library.go)
    db = sqlite3.connect(library.db)
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE '%_left'").fetchall():
        db.execute(f"DROP TRIGGER {name}")
    db.execute("DELETE FROM meta WHERE key LIKE 'wiped%'")
    db.execute("INSERT INTO fts(fts, rank) VALUES('secure-delete', 0)")
    gone = [file for (file,) in db.execute("SELECT id FROM files WHERE path LIKE ?", (f"{library.go}%",))]
    for file in gone:
        db.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE file = ?)", (file,))
        db.execute("DELETE FROM segments WHERE file = ?", (file,))
        db.execute("DELETE FROM files WHERE id = ?", (file,))
    db.commit()
    rows = [db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() for table in ("files", "segments")]
    db.close()
    assert library.left(words)
    made = service(library, [library.root])
    made.erase(True)
    assert made.reports == [{"removed": 0, "next": None, "problem": ""}]
    assert library.left(words) == {}
    with IndexStore(library.db) as store:
        assert [store.db.execute(f"SELECT * FROM {table} ORDER BY id").fetchall() for table in ("files", "segments")] == rows
        file = store.db.execute("SELECT id FROM files LIMIT 1").fetchone()[0]
        store.remove_file(file)
        store.commit()
        assert erase.due(store.db) is not None                   # 이제부터는 지우면 표시가 남는다


def test_too_little_room_keeps_the_index_and_says_so(library, monkeypatch):
    remove_files(library)
    with IndexStore(library.db) as store:
        erase.mark_soon(store.db)
        store.commit()
        before = store.db.execute("SELECT * FROM files").fetchall()
    monkeypatch.setattr(erase, "_room", lambda folder: 1 << 20)
    made = service(library, [library.root])
    made.erase(False)
    assert made.reports[-1]["problem"] == "space" and made.reports[-1]["next"] == services.RETRY_MS / 1000
    with IndexStore(library.db) as store:
        assert store.db.execute("SELECT * FROM files").fetchall() == before and erase.due(store.db) == 0
    monkeypatch.undo()
    made.erase(False)
    assert made.reports[-1] == {"removed": 0, "next": None, "problem": ""}


def test_disk_that_fills_up_midway_keeps_the_index(library):
    """SQLite가 쓸 자리를 얻지 못하면 되돌린다."""
    remove_files(library)
    with IndexStore(library.db) as store:
        before = store.db.execute("SELECT * FROM segments").fetchall()
        pages = store.db.execute("PRAGMA page_count").fetchone()[0]
        store.db.execute(f"PRAGMA max_page_count = {pages}")       # 낱말을 다시 쓸 자리가 없다
        assert erase.wipe(store.db, library.db) in ("space", "")
        assert store.db.execute("SELECT * FROM segments").fetchall() == before
        assert store.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_a_reader_delays_the_end_but_not_the_search(library):
    remove_files(library)
    reader = sqlite3.connect(library.db)
    rows = reader.execute("SELECT id FROM segments")
    rows.fetchone()                       # 읽다 만 연결은 옛 페이지를 붙든다
    with IndexStore(library.db) as store:
        assert erase.wipe(store.db, library.db, wait=0.5) == "busy" and erase.due(store.db) is not None
        assert len(rows.fetchall()) > 10                # 읽던 쪽은 끝까지 읽는다
        reader.close()
        assert erase.wipe(store.db, library.db) == ""
    assert library.left(library.words_under(library.go)) == {}


def test_user_work_interrupts_the_rewrite(library, monkeypatch):
    remove_files(library)
    made = service(library, [library.root])
    with IndexStore(library.db) as store:
        erase.mark_soon(store.db)
        store.commit()
    real = erase._merge

    def merge(db):
        real(db)
        made.make_way()              # 화면 스레드에서 작업을 시작했다

    monkeypatch.setattr(erase, "_merge", merge)
    made.erase(False)
    assert made.reports[-1]["next"] == 60.0 and made.reports[-1]["problem"] == "stopped"
    monkeypatch.setattr(erase, "_merge", real)
    made.erase(False)
    assert made.reports[-1]["next"] is None
    assert library.left(library.words_under(library.go)) == {}


# 무엇을 지우는가


def test_hidden_files_are_the_erased_files(tmp_path):
    """찾기가 숨기는 것과 지우는 것이 같다."""
    words = Words(3)
    parts = ["a", "A B", "ab", "문서", "문서 2", "c"]
    for number in range(150):
        paths = {"C:\\" + "\\".join(words.rng.choice(parts) for _ in range(words.rng.randint(1, 4))) + f"\\{n}.txt" for n in range(12)}
        pick = lambda: ["C:\\" + "\\".join(words.rng.choice(parts) for _ in range(words.rng.randint(1, 3)))  # noqa: E731
                        for _ in range(words.rng.randint(0, 3))]
        folders, exclusions = pick(), pick()
        files = words.rng.sample(sorted(paths), 2)
        extra = {os.path.normcase(f) for f in files}
        shown = {p for p in paths if scope.allows(p, folders, exclusions) or os.path.normcase(p) in extra}
        fake = SimpleNamespace(meta=lambda key: None, set_meta=lambda *a: None, files_under=lambda root: {})
        allows = erase.kept(fake, folders, exclusions, files)
        assert {p for p in paths if allows(p)} == shown, (folders, exclusions, files)


def test_file_chosen_one_by_one_stays_in_an_excluded_folder(library):
    picked = next(path for path in library.rare if path.parent == library.go and path.suffix == ".txt")
    made = service(library, [library.root], [library.go], [picked])
    made.narrow()
    made.erase(False)
    with IndexStore(library.db) as store:
        rest = [path for (path,) in store.db.execute("SELECT path FROM files") if str(library.go) in path]
        assert rest == [str(picked)]
        indexer = Indexer(store, Embedder(), chosen=lambda: Chosen([str(library.root)], [str(library.go)], [str(picked)]))
        indexer.sync([library.root], exclusions=[library.go])
        assert store.file_at(str(picked))


def test_unplugged_drive_keeps_its_files(tmp_path, monkeypatch):
    """네트워크 드라이브는 색인에 실제 주소로 들어간다. 끊긴 동안에는 Z:가 어디인지 알 수 없다."""
    real, letter = r"\\server\share\docs", "Z:\\docs"
    online = {"now": True}
    path_type = type(Path())
    resolve, exists = path_type.resolve, os.path.exists
    monkeypatch.setattr(path_type, "resolve", lambda self, strict=False: path_type(real)
                        if online["now"] and str(self) == letter else self if str(self)[0] in "Z\\" else resolve(self, strict))
    monkeypatch.setattr(os.path, "exists", lambda p: online["now"] if str(p).lower().startswith("z:") else exists(p))
    with IndexStore(tmp_path / "index.sqlite") as store:
        for path in (real + r"\a.txt", r"C:\gone\b.txt", r"C:\out\c.txt"):
            store.upsert_file(path, "doc", 1, 1.0, 1, 1)
        store.commit()

        def rest(folders, exclusions=()):
            allows = erase.kept(store, folders, list(exclusions), [])
            return [path for (path,) in store.db.execute("SELECT path FROM files ORDER BY id") if allows(path)]

        online["now"] = False
        assert len(rest([letter])) == 3                                # 모르면 미룬다
        assert len(rest([letter], [r"C:\out"])) == 2                   # 제외한 것은 분명하다
        online["now"] = True
        assert rest([letter]) == [real + r"\a.txt"]
        online["now"] = False
        assert rest([letter]) == [real + r"\a.txt"]                    # 이어져 있을 때 적어 두었다
        assert rest([]) == []
        assert store.meta(erase.ROOTS) == "{}"                         # 뺀 폴더는 적어 둔 것에서도 없앤다


def test_index_with_another_engine_is_erased_too_but_an_unknown_format_is_not(library):
    with IndexStore(library.db) as store:
        store.set_meta("engine", "other")
    made = service(library, [library.keep])
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["removed"]
    with IndexStore(library.db) as store:
        count = store.db.execute("SELECT count(*) FROM files").fetchone()
        store.db.execute("PRAGMA user_version = 9")
    made.set_scope([], [], [], [])
    made.narrow()
    made.erase(False)
    assert made.reports[-1]["removed"] == 0
    with IndexStore(library.db) as store:
        assert store.db.execute("SELECT count(*) FROM files").fetchone() == count


def test_folder_dropped_during_indexing_is_erased_between_files(library):
    """색인은 몇 시간 걸릴 수 있다. 끝나기를 기다리지 않는다."""
    words, vectors = library.words_under(library.go), library.vectors_under(library.go)
    for _ in range(6):
        write(library.keep, "txt", library.words)
    made = service(library, [library.root])
    seen = []

    def progress(done, total, path, result):
        if done == 2:
            made.set_scope([str(library.keep)], [], [], [])
            made.narrow()
        seen.append(dict(library.left(words, vectors)) if done > 3 else None)

    made.progress.connect(progress)
    made.prepare()
    made.run([str(library.keep)])
    assert len(seen) == 6 and seen[3:] == [{}, {}, {}]


# 도중에 꺼져도


KILLED = """
import sys, time
sys.path[:0] = {places!r}
from pathlib import Path
from noseout import erase
from noseout.store import IndexStore
with IndexStore({db!r}) as store:
    store.ensure_erasing()
    print("ready", flush=True)
    while True:
        erase.drop(store, lambda path: "keep" in path)
        erase.mark_soon(store.db)
        store.commit()
        erase.wipe(store.db, store.path)
"""


def test_killed_at_any_moment_it_finishes_next_time(library, tmp_path):
    """프로세스를 아무 때나 끊는다. 색인은 늘 온전하고, 다시 켜면 끝까지 지운다."""
    root = Path(__file__).parents[1]
    words, vectors = library.words_under(library.go), library.vectors_under(library.go)
    saved = tmp_path / "saved.sqlite"
    shutil.copy2(library.db, saved)
    with IndexStore(library.db) as store:
        kept = store.db.execute("SELECT path, state FROM files WHERE path LIKE ? ORDER BY path", (f"{library.keep}%",)).fetchall()
    script = tmp_path / "killed.py"
    script.write_text(KILLED.format(places=[str(root / "src"), str(root / "tests"), *sys.path], db=str(library.db)), encoding="utf-8")
    for turn in range(8):
        for end in ("-wal", "-shm"):
            Path(f"{library.db}{end}").unlink(missing_ok=True)
        shutil.copy2(saved, library.db)
        # 가상 환경의 python.exe는 진짜 python을 띄우고 기다리기만 한다. 그것만 끝내면 진짜가 잠깐 더 색인을 쓴다
        child = subprocess.Popen([sys._base_executable, str(script)], stdout=subprocess.PIPE)
        assert child.stdout.readline().strip() == b"ready"
        time.sleep(0.02 * 1.7 ** turn)
        child.kill()
        child.wait()
        child.stdout.close()
        made = service(library, [library.keep])
        made.narrow()
        made.erase(True)
        assert made.reports[-1]["next"] is None, turn
        assert library.left(words, vectors) == {}, turn
        with IndexStore(library.db) as store:
            assert store.db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert store.db.execute("SELECT path, state FROM files ORDER BY path").fetchall() == kept


# 검색 결과


def test_search_is_the_same_before_and_after_rewriting(library):
    from noseout.searcher import Searcher

    remove_files(library)
    questions = [library.rare[path][-1] for path in list(library.rare)[:10]] + ["회의 자료", "travel plan", "영수증"]
    embedder = Embedder()

    def answers():
        with IndexStore(library.db) as store:
            searcher = Searcher(store)
            return [[(hit.path, hit.score, hit.loc, hit.excerpt) for hit in searcher.search(q, embedder._vector(q), limit=30)] for q in questions]

    before = answers()
    library.wipe()
    assert answers() == before and any(before)


# 기록


def test_log_says_what_happened_but_not_to_whom(tmp_path):
    words = Words(9)
    secret = words.english()
    handler = logs.LogFile(tmp_path)
    logger = logging.Logger("one")
    logger.addHandler(handler)
    try:
        try:
            open(tmp_path / secret / "x.txt")
        except OSError as error:
            raise ValueError(f"text of the file: {secret}") from error
    except ValueError:
        logger.exception("unexpected error while indexing a %s file", "doc")
    try:
        sqlite3.connect(":memory:").execute(f"SELECT {secret}")
    except sqlite3.Error:
        logger.exception("search failed")
    try:
        raise RuntimeError("llama-server exited with 3")
    except RuntimeError:
        logger.exception("search engine start failed")
    handler.close()
    text = (tmp_path / "app.log").read_text(encoding="utf-8")
    assert traces(tmp_path, [secret]) == {} and str(tmp_path) not in text
    for needed in ("unexpected error while indexing a doc file", "FileNotFoundError (errno 2", "ValueError", "then:", "test_erase.py:",
                   "OperationalError (sqlite_errorname SQLITE_ERROR)", "llama-server exited with 3"):
        assert needed in text, needed
    assert logs.without_paths(r"settings from C:\Users\사용자 이름\x failed") == "settings from …"


def test_log_keeps_a_month_and_three_megabytes(tmp_path):
    (tmp_path / "app.log").write_text("2026-10-14 10:00:00,000 INFO 옛 버전의 기록\n", encoding="utf-8")
    old, new = (time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400)) for days in (40, 3))
    (tmp_path / "app.log.1").write_text(f"{logs.HEADER}\n{old} 10:00:00,000 ERROR old\n  more old\n{new} 10:00:00,000 INFO new\n", encoding="utf-8")
    (tmp_path / "app.log.2").write_text(f"{logs.HEADER}\n{old} 10:00:00,000 INFO old\n", encoding="utf-8")
    handler = logs.LogFile(tmp_path)
    logger = logging.Logger("two")
    logger.addHandler(handler)
    logger.info("first")
    assert (tmp_path / "app.log.1").read_text(encoding="utf-8").splitlines() == [logs.HEADER, f"{new} 10:00:00,000 INFO new"]
    assert not (tmp_path / "app.log.2").exists() and "옛 버전" not in (tmp_path / "app.log").read_text(encoding="utf-8")
    for _ in range(5000):
        logger.info("x" * 1000)
    handler.close()
    files = sorted(tmp_path.glob("app.log*"))
    assert len(files) == 3 and sum(f.stat().st_size for f in files) < 3_100_000
    assert all(f.read_text(encoding="utf-8").startswith(logs.HEADER) for f in files)


# 모두 지우기


def fill(base: Path, words: Words) -> list[str]:
    """앱이 데이터 폴더에 만드는 것 전부."""
    base.mkdir(parents=True, exist_ok=True)
    rare = [words.english() for _ in range(3)]
    for name in ("index.sqlite", "index.sqlite-wal", "index.sqlite-shm", "index.sqlite.reading", "code.sqlite", "names.sqlite",
                 "app.log", "app.log.1", "startup-error.log", "settings.json.bad", "settings.json.bad-2", "settings.json.ab12cd_9.tmp",
                 "etilqs_aB3dE6gH9jK2mN5"):
        (base / name).write_text(" ".join(rare), encoding="utf-8")
    working = base / "noseout-pdf-ab12cd_9"
    working.mkdir()
    (working / "page-1.png").write_text(rare[0])
    (working / "noseout-working").write_bytes(b"NoseOut working folder\n")
    (base / "settings.json").write_text(json.dumps({
        "folders": [rf"C:\{rare[0]}"], "exclusions": [rf"C:\{rare[0]}\x"], "code_folders": [rf"C:\{rare[1]}"],
        "name_folders": ["C:\\"], "extra_files": [rf"C:\{rare[2]}.txt"], "hotkey": "Ctrl+Alt+K", "theme": "dark"}), encoding="utf-8")
    (base / "runtime").mkdir()
    (base / "runtime" / "msvcp140.dll").write_bytes(b"x")
    (base / "mine.txt").write_text("사용자가 둔 파일", encoding="utf-8")
    return rare


@pytest.mark.parametrize("step", ["marked", "settings", "half", "files"])
def test_erasing_everything_finishes_after_a_crash_at_any_step(tmp_path, step):
    base = tmp_path / "NoseOut"
    rare = fill(base, Words(11))
    erase.begin(base, False)
    if step != "marked":
        erase.clear_scope(base)
    if step == "half":
        (base / "index.sqlite").unlink()
        (base / "app.log").unlink()
    if step == "files":
        assert erase.erase_all(base) == []
    assert erase.resume(base) == ([], "")
    assert traces(base, rare) == {}
    assert sorted(p.name for p in base.iterdir()) == ["mine.txt", "runtime", "settings.json"]
    settings = json.loads((base / "settings.json").read_text(encoding="utf-8"))
    assert settings["hotkey"] == "Ctrl+Alt+K" and settings["theme"] == "dark" and not any(settings[key] for key in erase.SCOPE)
    assert erase.resume(base) is None


def test_held_file_keeps_the_mark_until_it_is_gone(tmp_path, monkeypatch):
    from test_scope_saving import locked

    base = tmp_path / "NoseOut"
    rare = fill(base, Words(12))
    erase.begin(base, False)
    monkeypatch.setattr(erase.time, "sleep", lambda seconds: None)
    with locked(base / "names.sqlite"):
        assert erase.resume(base) == (["names.sqlite"], "")
        assert (base / erase.MARK).exists() and not (base / "index.sqlite").exists()
    with locked(base / "settings.json"):
        assert erase.resume(base) == (["settings.json"], "")
    assert erase.resume(base) == ([], "") and traces(base, rare) == {}


def test_damaged_settings_and_mark_do_not_stop_it(tmp_path):
    base = tmp_path / "NoseOut"
    rare = fill(base, Words(13))
    (base / "settings.json").write_text('{"folders": ["C:\\\\' + rare[0], encoding="utf-8")
    (base / erase.MARK).write_text("{", encoding="utf-8")
    assert erase.resume(base) == ([], "") and traces(base, rare) == {} and not (base / "settings.json").exists()


def test_leftover_temporary_files_go_at_every_start(tmp_path):
    rare = fill(tmp_path / "b", Words(14))
    assert erase.resume(tmp_path / "b") is None
    left = {p.name for p in (tmp_path / "b").iterdir()}
    assert not any(name.endswith(".tmp") or name.startswith("etilqs") for name in left)
    assert {"index.sqlite", "settings.json", "settings.json.bad", "app.log", "mine.txt"} <= left and rare


def test_sqlite_writes_its_temporary_files_in_the_folder(tmp_path):
    """%TEMP%에 두면 전원이 나가 남은 것을 앱이 알아보지 못한다. 프로세스 전체의 설정이라 따로 띄워 본다."""
    script = f"""
import sqlite3, sys, os, threading
sys.path.insert(0, {str(Path(__file__).parents[1] / 'src')!r})
from pathlib import Path
from noseout import erase
base = Path({str(tmp_path / '홍 길동')!r}); base.mkdir()
erase.temp_files_here(base)
db = sqlite3.connect(base / "x.sqlite", check_same_thread=False)
db.execute("CREATE TABLE t(a)"); db.executemany("INSERT INTO t VALUES(?)", [(os.urandom(2000),) for _ in range(20000)]); db.commit()
seen, done = set(), threading.Event()
def look():
    while not done.is_set():
        seen.update(n for n in os.listdir(base) if n.startswith("etilqs"))
watcher = threading.Thread(target=look); watcher.start(); db.execute("VACUUM"); done.set(); watcher.join()
print(len(seen), all(erase._LITTER.fullmatch(n) for n in seen), [n for n in os.listdir(base) if n.startswith("etilqs")])
"""
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert out.stdout.split(" ", 1)[1].strip() == "True []" and int(out.stdout.split()[0]) >= 1, out


# 예전 이름의 폴더


def old_home(tmp_path) -> tuple[Path, Path, list[str]]:
    base, old = tmp_path / "NoseOut", tmp_path / "DigUpWin"
    rare = fill(old, Words(15))
    base.mkdir()
    (base / "migrated-from-DigUpWin.json").write_text(json.dumps({"from": str(old)}), encoding="utf-8")
    return base, old, rare


def test_old_folder_goes_only_when_asked_and_only_what_the_app_made(tmp_path):
    base, old, rare = old_home(tmp_path)
    assert erase.old_folder(base) == old
    erase.begin(base, False)
    assert erase.resume(base) == ([], "") and traces(old, rare) and erase.old_folder(base) == old
    erase.begin(base, True)
    assert erase.resume(base) == ([], "")
    assert traces(old, rare) == {} and sorted(p.name for p in old.iterdir()) == ["mine.txt", "runtime"]
    shutil.rmtree(old / "runtime")
    (old / "mine.txt").unlink()
    assert erase.erase_old(base) == "" and not old.exists() and erase.old_folder(base) is None


def test_old_folder_without_a_record_is_not_offered(tmp_path):
    base, old, _ = old_home(tmp_path)
    for text in ("{", json.dumps({"from": str(tmp_path / "other")}), json.dumps({}), json.dumps([1])):
        (base / "migrated-from-DigUpWin.json").write_text(text, encoding="utf-8")
        assert erase.old_folder(base) is None and erase.erase_old(base) == ""
    (base / "migrated-from-DigUpWin.json").unlink()
    assert erase.old_folder(base) is None and (old / "index.sqlite").exists()


def test_old_folder_in_use_stays_and_says_why(tmp_path):
    from PySide6.QtCore import QLockFile

    base, old, rare = old_home(tmp_path)
    lock = QLockFile(str(old / "app.lock"))
    assert lock.tryLock(100)
    assert "쓰는 중" in erase.erase_old(base) and traces(old, rare)
    lock.unlock()


def test_old_folder_that_is_a_junction_is_left_alone(tmp_path):
    base, old, rare = old_home(tmp_path)
    real = tmp_path / "elsewhere"
    old.rename(real)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(old), str(real)], check=True, capture_output=True)
    assert "연결되어" in erase.erase_old(base) and traces(real, rare)
    os.rmdir(old)
