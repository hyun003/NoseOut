"""날짜와 종류로 좁혀 찾기: 이름 목록, 내용 색인, 날짜 채우기 (모델 없이, 고정한 시각)."""

import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from noseout import extractors, names, narrowing, ntfs, services, watcher, when_what
from noseout.indexer import Indexer, check_versions
from noseout.searcher import Searcher
from noseout.store import DIM, IndexStore
from test_names_app import wait_for
from test_ntfs import FakeJournal, FakeVolume, real_volume, touch
from test_review_fixes import FakeEmbedder
from test_ui import qt  # noqa: F401
from test_watch import FakeWatcher, service

NOW = datetime(2027, 1, 20, 14, 30)


def at(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def read(text: str) -> when_what.Reading:
    return when_what.read(text, NOW)


def write(path: Path, when: str) -> Path:
    touch(path)
    os.utime(path, (at(when), at(when)))
    return path


@pytest.fixture
def listing(tmp_path):
    """(폴더, 이름 목록). 만들어진 날은 바꿀 수 없어 목록에서 고친다."""
    root = tmp_path / "폴더"
    for name, when in {"지난달 첫날.pdf": "2026-12-01 00:00", "지난달 끝.PDF": "2026-12-31 23:59", "이번 달.pdf": "2027-01-01 00:00",
                       "예산.xlsx": "2026-12-10 09:00", "발표.pptx": "2026-12-11 09:00", "계약서.docx": "2026-12-12 09:00", "옛 계약서.docx": "2025-12-12 09:00",
                       "미래.pdf": "2028-05-01 09:00", "사진.jpg": "2026-12-20 09:00", "스크린샷 2026-12-05 101010.png": "2026-12-05 10:10",
                       "지난달 문서 목록.txt": "2024-01-01 09:00", "빼는 곳/비밀.pdf": "2026-12-15 09:00", "확장자 없음": "2026-12-15 09:00"}.items():
        write(root / name, when)
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [root / "빼는 곳"])
        yield root, index


def found(index, text: str, **options) -> list[str]:
    return [hit.name for hit in narrowing.find_names(index, read(text), **options)]


def test_files_of_the_range_newest_first(listing):
    root, index = listing
    assert found(index, "지난달 PDF") == ["지난달 끝.PDF", "지난달 첫날.pdf"]       # 경계의 두 순간, 대문자 확장자
    assert found(index, "지난달 엑셀") == ["예산.xlsx"] and found(index, "지난달 파워포인트") == ["발표.pptx"]
    assert found(index, "이번 달 PDF") == ["이번 달.pdf"]                          # 미래 날짜의 파일은 어느 달에도 끼지 않는다
    assert found(index, "지난달 사진") == ["사진.jpg"] and found(index, "지난달 스크린샷") == ["스크린샷 2026-12-05 101010.png"]
    assert "확장자 없음" in found(index, "지난달 파일") and "확장자 없음" not in found(index, "지난달 문서")
    assert all(hit.listed and hit.date for hit in narrowing.find_names(index, read("지난달 PDF")))
    assert found(index, "지난달 PDF", kinds={"doc"}) == []                        # 화면의 종류 필터와 함께
    assert found(index, "지난달 PDF", roots=[str(root / "다른 곳")]) == []


def test_left_over_words_are_searched_inside_the_range(listing):
    _, index = listing
    assert found(index, "지난달 계약서") == ["계약서.docx"]


def test_a_list_is_cut_at_the_newest(listing, monkeypatch):
    monkeypatch.setattr(narrowing, "LISTED", 1)
    assert found(listing[1], "지난달 PDF") == ["지난달 끝.PDF"]


def test_slides_and_archives(listing):
    root, index = listing
    for name, when in {"기말 발표 자료.pdf": "2026-12-13 09:00", "팀_발표자료.hwp": "2025-12-13 09:00", "백업.zip": "2026-12-14 09:00", "압축 푸는 법.txt": "2026-12-14 10:00"}.items():
        write(root / name, when)
    index.scan([root], [root / "빼는 곳"])
    assert found(index, "지난달 발표자료") == ["기말 발표 자료.pdf", "발표.pptx"]
    assert found(index, "지난달 기말 발표자료") == ["기말 발표 자료.pdf"]
    assert found(index, "지난달 압축 파일") == ["백업.zip"]
    assert found(index, "지난달 문서 중 예산") == ["예산.xlsx"]


def test_received_means_the_day_it_was_made_here(listing):
    _, index = listing
    index.db.execute("UPDATE entries SET created = ? WHERE name = '옛 계약서.docx'", (at("2027-01-19 10:00"),))
    index.db.execute("UPDATE entries SET created = ? WHERE name != '옛 계약서.docx'", (at("2020-01-19 10:00"),))
    assert found(index, "어제 받은 파일") == ["옛 계약서.docx"] and found(index, "어제 수정한 파일") == []


def test_words_typed_as_they_are_still_find_names_outside_the_range(listing, tmp_path, qt, monkeypatch):  # noqa: F811
    root, index = listing
    index.db.commit()
    service = services.NameSearchService(tmp_path / "names.sqlite", [str(root)], [str(root / "빼는 곳")])
    got = []
    service.results.connect(lambda _request, _text, hits: got.append([(hit.name, hit.listed) for hit in hits]))
    service.search(1, "지난달 문서", None, read("지난달 문서"))
    assert got[0][0] == ("지난달 문서 목록.txt", False) and ("계약서.docx", True) in got[0]
    service.search(2, "지난달 문서", None, None)            # 껐을 때
    assert got[1] == [("지난달 문서 목록.txt", False)]
    monkeypatch.setattr(narrowing, "find_names", lambda *_: 1 / 0)
    service.search(3, "지난달 문서", None, read("지난달 문서"))      # 좁히다 오류가 나도 이름으로는 찾는다
    assert got[2] == got[1]
    service.shutdown()


# 내용


def unit(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=DIM).astype(np.float32)
    return v / np.linalg.norm(v)


@pytest.fixture
def content(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        for number in range(80):
            when = at("2026-12-10 09:00") if number < 5 else at("2025-06-01 09:00")
            file = store.upsert_file(rf"C:\t\{number}.txt", "doc", 1, when, number, 1)
            store.add_segment(file, kind="chunk", modality="text", loc=1, text=f"글 {number}", vector=unit(number))
            store.finish(file, "done")
        store.commit()
        yield store


def test_a_narrow_range_does_not_make_weak_matches_look_strong(content):
    """범위 안에 맞는 것이 없으면 그나마 나은 것이 올라오지 않는다: 점수의 눈금은 전체의 것 그대로다."""
    query = unit(40)
    searcher, reading = Searcher(content), read("지난달 문서")
    allowed = narrowing.files(content, reading, None, None)
    assert len(allowed) == 5
    assert [hit.path for hit in searcher.search("x", query)] == [r"C:\t\40.txt"]
    assert searcher.search("x", query, allowed_files=allowed) == []
    inside = searcher.search("x", unit(3), allowed_files=allowed)
    assert [(hit.path, hit.score) for hit in inside] == [(hit.path, hit.score) for hit in searcher.search("x", unit(3))]


def test_what_was_typed_is_searched_everywhere_as_before(tmp_path, qt, monkeypatch):  # noqa: F811
    """"3월 회의록"이라고 적힌 9월의 문서도 나온다. 알아듣지 않았을 때와 같은 차례, 같은 점수로."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        check_versions(store)
        for number, (name, text, when) in enumerate([("정답", "3월 회의록", "2026-09-10 09:00"), ("봄", "회의록 모음", "2026-03-10 09:00"),
                                                     ("딴것", "아무 글", "2026-03-11 09:00"), ("반쪽", "지난 회의록", "2025-09-10 09:00")]):
            file = store.upsert_file(rf"C:\t\{name}.txt", "doc", 1, at(when), number, 1)
            store.add_segment(file, kind="chunk", modality="text", loc=1, text=text, vector=unit(number))
            store.finish(file, "done")
        store.commit()
    service = services.SearchService(tmp_path / "index.sqlite", roots=["C:\\t"], exclusions=[])
    service.embedder = SimpleNamespace(embed_texts=lambda prompts: [unit(0)], close=lambda: None)
    service._open()
    got = []
    service.results.connect(lambda _request, _text, hits: got.append([(Path(hit.path).stem, hit.listed, hit.score) for hit in hits]))
    service.search(1, "3월 회의록", None, None)
    service.search(2, "3월 회의록", None, read("3월 회의록"))
    before, after = got
    assert before[0][0] == "정답" and [hit for hit in after if not hit[1]] == before
    assert [name for name, listed, _ in after if listed] == ["봄"]
    monkeypatch.setattr(narrowing, "files", lambda *_: 1 / 0)
    service.search(3, "3월 회의록", None, read("3월 회의록"))
    assert got[2] == before
    service.shutdown()


def test_photos_use_the_day_they_were_taken(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        for name, taken in (("a", "2026:08:14 19:20:00"), ("b", None), ("c", "0000:00:00 00:00:00"), ("d", "2024:08:14 19:20:00")):
            file = store.upsert_file(rf"C:\t\{name}.jpg", "image", 1, at("2026-03-01 09:00") if name != "d" else at("2026-03-02 09:00"), ord(name), 1)
            store.finish(file, "done", info={"taken": taken} if taken else {})
        store.commit()
        chosen = narrowing.files(store, read("작년 8월에 찍은 사진"), None, None)
        names_of = dict(store.db.execute("SELECT id, path FROM files"))
        assert {names_of[file][-5] for file in chosen} == {"a"}
        # 촬영 날짜를 모르거나 잘못 적힌 사진은 고친 날로
        assert {names_of[file][-5] for file in narrowing.files(store, read("작년 3월에 찍은 사진"), None, None)} == {"b", "c"}
        assert {names_of[file][-5] for file in narrowing.files(store, read("작년 3월 사진"), None, None)} == {"a", "b", "c", "d"}
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([tmp_path / "없음"], [])
        index.db.executemany("INSERT INTO entries(path, parent, name, is_dir, kind, name_fold, stem_fold, dir_fold, mtime) VALUES(?, 'C:\\t', ?, 0, 'image', ?, ?, '', ?)",
                             [(rf"C:\t\{n}.jpg", f"{n}.jpg", f"{n}.jpg", n, at("2026-03-01 09:00")) for n in "abcd"])
        assert found(index, "작년 8월에 찍은 사진", content=tmp_path / "index.sqlite") == ["a.jpg"]


def test_a_photo_in_a_folder_with_capital_letters_is_found_by_the_day_it_was_taken(tmp_path):
    """고친 날은 범위 밖이고 찍은 날만 범위 안이다. SQLite는 ASCII 밖의 대소문자를 접지 않는다."""
    paths = [r"C:\t\Фото\a.jpg", r"C:\t\Été\b.jpg", r"C:\t\PHOTO\c.jpg"]
    with IndexStore(tmp_path / "index.sqlite") as store, names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([tmp_path / "없음"], [])
        for number, path in enumerate(paths):
            store.finish(store.upsert_file(path, "image", 1, at("2026-03-01 09:00"), number, 1), "done", info={"shot": "2026:08:14 19:20:00"})
            index.db.execute("INSERT INTO entries(path, parent, name, is_dir, kind, name_fold, stem_fold, dir_fold, mtime) VALUES(?, '', ?, 0, 'image', ?, '', '', ?)",
                             (path, path[-5:], path[-5:], at("2026-03-01 09:00")))
        store.commit()
        assert sorted(found(index, "작년 8월에 찍은 사진", content=tmp_path / "index.sqlite")) == ["a.jpg", "b.jpg", "c.jpg"]
        assert len(narrowing.files(store, read("작년 8월에 찍은 사진"), None, None)) == 3


@pytest.mark.parametrize("text, known", [
    ("2026:08:14 19:20:00", True), ("2026:08:14 19:20:00\0", True), ("2026-08-14T19:20:00+09:00", True), ("2026:08:14 19:20:00.55", True),
    ("2026:08:14 19:20:000", False), ("2026:13:14 19:20:00", False), ("2026:08:14", False), ("    :  :     :  :  ", False), ("2026:12:17 09:01:00", False),
    ("2126:08:14 19:20:00", False), ("", False), (None, False)])
def test_a_broken_or_future_date_in_a_photo_is_not_used(text, known):
    """지금은 2026년 12월 17일 9시다."""
    assert (when_what.taken_at(text, at("2026-12-17 09:00")) is not None) == known


def photo(path: Path, changed: str, edited: str | None = None, shot: str | None = None, digitized: str | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    picture = Image.new("RGB", (300, 200), "gray")
    exif = Image.Exif()
    if edited:
        exif[0x0132] = edited
    for tag, text in ((0x9003, shot), (0x9004, digitized)):
        if text:
            exif.get_ifd(0x8769)[tag] = text
    picture.save(path, exif=exif)
    os.utime(path, (at(changed), at(changed)))
    return path


def test_the_day_a_photo_was_edited_is_not_the_day_it_was_taken(tmp_path):
    dates = [extractors.image_info(str(photo(tmp_path / f"{n}.jpg", "2026-03-01 09:00", **given))).taken for n, given in enumerate((
        {"edited": "2026:05:05 10:00:00"}, {"edited": "2026:05:05 10:00:00", "shot": "2026:04:04 10:00:00"}, {"digitized": "2026:02:02 10:00:00"},
        {"shot": "0000:00:00 00:00:00", "digitized": "2026:02:02 10:00:00"}, {"shot": "2926:04:04 10:00:00"}, {}))]
    assert dates == [None, "2026:04:04 10:00:00", "2026:02:02 10:00:00", "2026:02:02 10:00:00", None, None]


class Counting(FakeEmbedder):
    asked = 0

    def embed_image(self, path, budget=280):
        self.asked += 1
        return super().embed_image(path, budget)


def test_photos_already_read_get_the_right_day_without_reading_them_again(tmp_path):
    """전의 색인은 고친 날(0x0132)도 "taken"에 적었다. 엔진을 부르지 않고 날짜만 바로잡는다."""
    root, engine, now = tmp_path / "사진", Counting(), "2026-03-01 09:00"
    edited = photo(root / "편집.jpg", now, edited="2026:05:05 10:00:00")
    shot = photo(root / "촬영.jpg", now, edited="2026:05:05 10:00:00", shot="2026:04:04 10:00:00")
    changed = photo(root / "바뀜.jpg", now, edited="2026:05:05 10:00:00")
    with IndexStore(tmp_path / "index.sqlite") as store:
        def info() -> dict:
            return {path.split("\\")[-1][:-4]: json.loads(text) for path, text in store.db.execute("SELECT path, info FROM files")}

        def vectors() -> list:
            return store.db.execute("SELECT id, vec FROM segments ORDER BY id").fetchall()

        indexer = Indexer(store, engine)
        indexer.sync([root])
        assert "shot" not in info()["편집"] and info()["촬영"]["shot"] == "2026:04:04 10:00:00" and engine.asked == 3
        for path, text in ((edited, "2026:05:05 10:00:00"), (shot, "2026:04:04 10:00:00"), (changed, "2026:05:05 10:00:00")):
            store.db.execute("UPDATE files SET info = ? WHERE path = ?", (json.dumps({"width": "300", "height": "200", "taken": text}), str(path)))
        store.commit()
        before = vectors()
        assert len(narrowing.files(store, read("작년 5월에 찍은 사진"), None, None)) == 2           # 확인하기 전에는 전의 날짜를 쓴다
        asked = iter([True])
        indexer.sync([root], should_stop=lambda: next(asked, True))                                    # 바로 멈추면 그대로 둔다
        assert info()["편집"]["taken"]
        original_find = indexer._find

        def find(file_id, path):
            if path == str(changed):
                raise OSError("지금은 못 연다")
            return original_find(file_id, path)

        indexer._find = find
        indexer.sync([root])
        assert info()["편집"] == {"width": "300", "height": "200"}
        assert info()["촬영"] == {"width": "300", "height": "200", "shot": "2026:04:04 10:00:00"}
        assert info()["바뀜"]["taken"]                                                                  # 다음 색인 때 다시 본다
        indexer._find = original_find
        indexer.sync([root])
        assert "taken" not in info()["바뀜"] and engine.asked == 3 and vectors() == before
        assert narrowing.files(store, read("작년 5월에 찍은 사진"), None, None) == set()
        assert len(narrowing.files(store, read("작년 3월에 찍은 사진"), None, None)) == 2


# 날짜 채우기


def columns(index) -> set[str]:
    return {row[1] for row in index.db.execute("PRAGMA table_info(entries)")}


def test_an_old_list_gets_the_new_column_without_being_rebuilt(tmp_path):
    root, db = tmp_path / "폴더", tmp_path / "names.sqlite"
    write(root / "a.txt", "2026-12-10 09:00")
    with names.NameIndex(db) as index:
        index.scan([root], [])
        kept = index.db.execute("SELECT id, path FROM entries").fetchall()
    with sqlite3.connect(db) as raw:
        raw.execute("ALTER TABLE entries DROP COLUMN created")
    raw.close()
    with names.NameIndex(db, readonly=True) as reader:           # 새로 고친 직후, 쓰는 쪽보다 먼저 연 읽는 쪽
        assert reader.ready() and found(reader, "지난달 파일") == []
    with names.NameIndex(db) as index:
        assert "created" in columns(index) and index.db.execute("SELECT id, path FROM entries").fetchall() == kept
        assert index.undated() == [str(root)]
        index.set_scope([root], [])
        index.fill_dates()
        assert index.undated() == [] and found(index, "지난달 파일") == ["a.txt"]


def test_a_list_made_from_the_mft_is_filled_in_the_background(tmp_path, qt):  # noqa: F811
    """빠른 NTFS로 등록한 목록에는 이름만 있다. 일반 이름 검색을 막지 않게 등록이 끝난 뒤 채운다."""
    root = tmp_path / "폴더"
    for number in range(3):
        write(root / str(number) / "보고서.pdf", "2026-12-10 09:00")
    service = services.NameService(tmp_path / "names.sqlite")
    dating, changed = [], []
    service.dating.connect(dating.append)
    service.changed.connect(lambda: changed.append(1))
    service.scan_with([str(root)], [], [], [], {"method": "walk"})
    assert dating == [True, False]
    service.index.db.execute("UPDATE entries SET size = NULL, mtime = NULL, created = NULL")
    service.index.db.commit()
    service._undated = service.index.undated()
    changed.clear()
    dating.clear()
    service._more.emit()
    assert found(service.index, "지난달 PDF") == []
    assert wait_for(lambda: dating == [False], 5)
    assert len(found(service.index, "지난달 PDF")) == 3 and changed == [1]
    service.shutdown()


def journal_engine(tmp_path, root):
    journal = FakeJournal()
    journal.folder(10, root)
    index = names.NameIndex(tmp_path / "names.sqlite")
    index.set_scope([], [], name_roots=[str(root)])
    volume = os.path.splitdrive(str(tmp_path))[0] + "\\"
    engine = ntfs.NtfsNames(index, lambda r: FakeVolume(journal), lambda p: (volume, ""))
    report = names.ScanReport()
    engine.sync("auto", report, walk=lambda roots: index.scan([], [], name_roots=[str(root)], only=roots, report=report))
    return journal, index, engine, report


def test_dates_filled_while_walking_the_folders_are_announced_too(tmp_path, qt, monkeypatch):  # noqa: F811
    """폴더를 걷는 방식은 걸으면서 채운다. 그동안 찾은 것도 일부이고, 끝나면 알려야 다시 찾는다."""
    root = tmp_path / "chosen"
    write(root / "메모.txt", "2026-12-01 09:00")
    service = services.NameService(tmp_path / "names.sqlite")
    heard = []
    service.dating.connect(heard.append)
    options = {"method": "walk"}
    service.scan_with([str(root)], [], [], [], options)
    assert heard == [True, False]                       # 처음 등록
    service.scan_with([str(root)], [], [], [], options)
    assert heard[2:] == [False, False]
    service.index.db.execute("UPDATE entries SET created = NULL")
    service.index.db.commit()
    service.scan_with([str(root)], [], [], [], options)
    assert heard[4:] == [True, False] and not service.index.undated()
    monkeypatch.setattr(service, "_walk", lambda *_: 1 / 0)
    service.index.db.execute("UPDATE entries SET created = NULL")
    service.scan_with([str(root)], [], [], [], options)
    assert heard[6:] == [True, False]
    service.shutdown()


def test_writing_to_a_file_updates_its_date_but_not_the_screen(tmp_path, monkeypatch):
    """이름이 그대로인 저장도 "오늘 고친 문서"에 나온다. 폴더를 다시 읽지도, 화면을 다시 그리지도 않는다."""
    root = tmp_path / "scope"
    path = write(root / "메모.txt", "2026-12-10 09:00")
    journal, index, engine, report = journal_engine(tmp_path, root)
    told, read_again = [], []
    index.on_commit = lambda: told.append(1)
    real = index._sync
    monkeypatch.setattr(index, "_sync", lambda *a, **k: read_again.append(a) or real(*a, **k))
    os.utime(path, (at("2027-01-20 09:00"), at("2027-01-20 09:00")))
    journal.paths[999] = str(path)
    journal.log(10, 0x2)
    journal.log(10, 0x1 | 0x80000000)
    engine.poll(report)
    assert found(index, "오늘 고친 문서") == ["메모.txt"] and not told and not read_again
    journal.paths[999] = "denied"
    journal.log(10, 0x2)
    engine.poll(report)                                          # 열 수 없는 파일은 넘긴다
    assert index.volume_states()[0]["usn"] == journal.next
    index.close()


def test_real_usn_follows_a_write(tmp_path):
    root = tmp_path / "real"
    path = write(root / "메모.txt", "2020-01-01 09:00")
    if real_volume(root) is None:
        pytest.skip("이 볼륨은 일반 권한 USN을 쓸 수 없음")
    index = names.NameIndex(tmp_path / "names.sqlite")
    index.set_scope([], [], name_roots=[str(root)])
    report = names.ScanReport()
    engine = ntfs.NtfsNames(index)
    engine.sync("auto", report, walk=lambda roots: index.scan([], [], name_roots=[str(root)], only=roots, report=report))
    with path.open("a", encoding="utf-8") as file:
        file.write("더 씀")
    deadline = time.time() + 5
    while time.time() < deadline:
        engine.poll(report)
        if index.db.execute("SELECT mtime FROM entries WHERE name = '메모.txt'").fetchone()[0] > at("2026-01-01 00:00"):
            break
        time.sleep(0.1)
    assert index.db.execute("SELECT mtime, size FROM entries WHERE name = '메모.txt'").fetchone() == (path.stat().st_mtime, path.stat().st_size)
    engine.close()
    index.close()


def test_evaluation_answers_are_consistent():
    evals = json.loads((Path(__file__).parents[1] / "evals" / "when.json").read_text(encoding="utf-8"))
    now = datetime.strptime(evals["now"], "%Y-%m-%d %H:%M")
    assert (len(evals["range"]), len(evals["content"])) == (30, 20)
    assert all(when_what.read(q["q"], now) for q in evals["range"]) and not any(when_what.read(q["q"], now) for q in evals["content"])


def test_folder_watch_follows_a_write(tmp_path, qt):
    """USN을 쓸 수 없는 범위(네트워크 드라이브, '폴더 순회')도 저장한 파일의 고친 날을 맞춘다."""
    root = (tmp_path / "chosen").resolve()
    path = write(root / "메모.txt", "2020-01-01 09:00")
    service = services.NameService(tmp_path / "names.sqlite")
    service.scan_with([str(root)], [], [], [], {"method": "walk"})
    watch = watcher.WatchService([str(root)], [])
    watch.names_written.connect(service.rewritten)
    watch.start()
    time.sleep(0.5)
    with path.open("a", encoding="utf-8") as file:
        file.write("더 씀")
    row = lambda: service.index.db.execute("SELECT mtime, size FROM entries WHERE name = '메모.txt'").fetchone()
    deadline = time.time() + 10
    while time.time() < deadline and row()[1] != path.stat().st_size:
        watch.tick()
        time.sleep(0.05)
    assert row() == (path.stat().st_mtime, path.stat().st_size)
    watch.shutdown()
    service.shutdown()


def test_a_file_written_all_the_time_does_not_hold_the_others_back(tmp_path, qt):
    root = (tmp_path / "chosen").resolve()
    root.mkdir()
    svc, clock = service(tmp_path, [root])
    sent = []
    svc.names_written.connect(sent.append)
    sink = FakeWatcher.made[0].sink
    log, memo = str(root / "a.log"), str(root / "메모.txt")
    for step in range(30):                       # 3초 동안 0.1초마다 쓴다
        sink("modified", str(root), log, clock.now)
        if step == 5:
            sink("modified", str(root), memo, clock.now)
        svc.tick()
        clock.now += 0.1
    assert 2 <= len(sent) <= 4 and sum(memo in paths for paths in sent) == 1 and all(paths.count(log) == 1 for paths in sent)
    clock.now += 5
    svc.tick()
    sent.clear()
    svc.usn_roots = [str(root)]                  # USN이 맡은 범위는 두 번 읽지 않는다
    sink("modified", str(root), log, clock.now)
    clock.now += 5
    svc.tick()
    assert not sent
    svc.shutdown()
