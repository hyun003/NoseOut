"""미리 읽기·쪽지·저장 직전의 확인(ahead.py, reading.py, original.py)이 이름의 대소문자와, 짧은 영상·표지가 든 영상·비운 구간을 읽는 길과 만나는 자리."""

import json
import os
import shutil

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from noseout import media, ocr, original, pathkey, reading, stats
from noseout.indexer import Indexer, OCR_NOT_READY
from noseout.store import IndexStore
from test_ahead import content, index, names, opened, photos, scene, sized, Slow, vector_of  # noqa: F401
from test_case_sensitive_folders import case_sensitive
from test_media import requires_ffmpeg
from test_review_fixes import FakeEmbedder
from test_same_path import as_before
from test_transcripts import later, SPOKEN
from speech_lab import lab, Voices  # noqa: F401
from test_video_scenes import clip, cover, film, lecture


def rewrite(path) -> None:
    """크기와 고친 시각은 그대로 두고 안만 바꾼다."""
    before = path.stat()
    with open(path, "r+b") as file:
        file.seek(-1, os.SEEK_END)
        last = file.read(1)
        file.seek(-1, os.SEEK_END)
        file.write(bytes([last[0] ^ 1]))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)


# 미리 읽은 사진


def twin_photos(tmp_path):
    root = case_sensitive((tmp_path / "chosen").resolve())
    for n, name in enumerate(("가.jpg", "É.jpg", "é.jpg")):
        scene(400, 300, seed=n).save(root / name)
        sized(root / name, n)
    assert len(os.listdir(root)) == 3
    return root


def test_pictures_that_differ_only_in_case_keep_their_own_content(tmp_path, opened):  # noqa: F811
    """대소문자를 구별하는 폴더의 두 사진을 함께 미리 읽는다. 서로의 그림으로 저장되지 않는다."""
    root = twin_photos(tmp_path)
    index(tmp_path, root, Slow())
    assert {name for name, here in opened if not here} == {"É.jpg", "é.jpg"}
    for name in ("É.jpg", "é.jpg"):
        alone = tmp_path / f"alone-{pathkey.key(name)}-{name == 'É.jpg'}"
        alone.mkdir()
        shutil.copy2(root / name, alone / name)
        index(tmp_path, alone, Slow(seconds=0), f"{alone.name}.sqlite")
        assert vector_of(tmp_path, "index.sqlite", name) == vector_of(tmp_path, f"{alone.name}.sqlite", name) != []


@pytest.mark.parametrize("gone", ["É.jpg", "é.jpg"])
def test_a_picture_read_ahead_is_not_saved_as_the_other_one(tmp_path, gone):
    """둘을 미리 읽어 둔 뒤 하나가 지워졌다. 남은 것이 그 이름으로 저장되지 않는다."""
    root = twin_photos(tmp_path)
    report, found = index(tmp_path, root, Slow(lambda name: name == "가.jpg" and (root / gone).unlink()))
    left = "é.jpg" if gone == "É.jpg" else "É.jpg"
    assert report.results[str(root / gone)].startswith("retry later") and found == {"가.jpg": "done", left: "done", gone: "pending"}
    assert not vector_of(tmp_path, "index.sqlite", gone) and vector_of(tmp_path, "index.sqlite", left)


def test_a_picture_whose_name_changes_case_after_it_was_read_ahead_is_kept_once(tmp_path):
    """미리 읽은 뒤 이름의 대소문자만 바뀌었다. 같은 파일이므로 그대로 쓰고, 다음 색인은 표기만 고치고 다시 읽지 않는다."""
    root = photos(tmp_path, 3, name="École{:02d}.jpg")
    index(tmp_path, root, Slow(lambda name: name == "École00.jpg" and (root / "École01.jpg").rename(root / "école01.jpg")))
    engine = Slow()
    report, found = index(tmp_path, root, engine)
    assert not report.results and not engine.asked and found == {"École00.jpg": "done", "école01.jpg": "done", "École02.jpg": "done"}
    index(tmp_path, root, Slow(seconds=0), "fresh.sqlite")
    assert vector_of(tmp_path, "index.sqlite", "école01.jpg") == vector_of(tmp_path, "fresh.sqlite", "école01.jpg") != []


@pytest.mark.parametrize("changes", [False, True])
def test_a_picture_listed_twice_is_joined_and_read_once(tmp_path, changes):
    """이전 버전이 두 표기로 넣은 사진. 하나로 합친 뒤 미리 읽고, 엔진이 답하는 사이 바뀌었으면 적지 않는다."""
    root = photos(tmp_path, 2, name="É{:02d}.jpg")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Slow()).sync([root], should_stop=lambda: True)
        as_before(store.db, "files")
        store._keyed = pathkey.NONE
        file = original.look(str(root / "É01.jpg"))
        store.upsert_file(str(root / "é01.jpg"), "image", file.size, file.mtime, file.inode, 1, old=None)
        store.commit()
        assert store.db.execute("SELECT count(*) FROM files").fetchone() == (3,)
    engine = Slow(lambda name: changes and name == "É01.jpg" and rewrite(root / name))
    report, found = index(tmp_path, root, engine)
    assert engine.asked == ["É00.jpg", "É01.jpg"] and found == {"É00.jpg": "done", "É01.jpg": "pending" if changes else "done"}
    assert len(vector_of(tmp_path, "index.sqlite", "É01.jpg")) == (not changes)


# 읽던 파일을 적는 쪽지


def test_the_note_counts_a_picture_once_however_its_path_is_written(tmp_path):
    db, note = tmp_path / "index.sqlite", reading.ReadingNote()
    note.begin_ahead(db, "C:\\사진\\É.jpg", 2, 2.0, 7)
    note.begin(db, "C:/사진/é.jpg", 2, 2.0, 7)
    assert json.loads(reading.location(db).read_text()) == {"path": "C:/사진/é.jpg", "size": 2, "mtime": 2.0, "inode": 7}
    note.end()
    note.begin(db, "C:\\사진\\é.jpg", 2, 2.0, 8)         # 대소문자를 구별하는 폴더의 다른 파일: 둘 다 적는다
    assert [one["inode"] for one in json.loads(reading.location(db).read_text())["ahead"]] == [7]
    note.begin_ahead(db, "C:\\사진\\é.jpg", 2, 2.0, 8)
    for path in ("C:\\사진\\É.jpg", "C:\\사진\\é.jpg"):
        note.end_ahead(path)
    note.end()
    assert not reading.location(db).exists()


def crashes(tmp_path, root, noted, before=lambda: None) -> dict:
    """`noted`를 읽다가 앱이 죽은 뒤, 다음 색인이 어느 파일의 탓으로 세었는가."""
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        Indexer(store, Slow()).sync([root], should_stop=lambda: True)
        file, note = original.look(str(root / noted)), reading.ReadingNote()
        note.begin(db, file.path, file.size, file.mtime, file.inode)
        before()
        Indexer(store, Slow()).sync([root], should_stop=lambda: True)
        return {os.path.basename(path): count for path, count in store.db.execute("SELECT path, json_extract(info, '$.crashes') FROM files")}


def test_a_file_that_killed_the_app_is_known_after_its_name_changed_case(tmp_path):
    root = photos(tmp_path, 2, name="É{:02d}.jpg")
    assert crashes(tmp_path, root, "É00.jpg", lambda: (root / "É00.jpg").rename(root / "é00.jpg")) == {"é00.jpg": 1, "É01.jpg": None}


def test_only_the_one_of_two_names_that_killed_the_app_is_blamed(tmp_path):
    assert crashes(tmp_path, twin_photos(tmp_path), "é.jpg") == {"가.jpg": None, "É.jpg": None, "é.jpg": 1}


def test_screenshots_wait_for_the_letters_whatever_their_name(tmp_path, monkeypatch):
    """글자 인식기가 준비되지 않아 글자 없이 적은 스크린샷. 경로에 어떤 글자가 있어도 준비되면 다시 읽는다(Windows가 대소문자로 보지 않는 글자)."""
    root = tmp_path / "\U00010400 사진"
    root.mkdir()
    scene(400, 300).save(root / "Screenshot 1.png")
    monkeypatch.setattr(ocr, "text_of_image", lambda picture: (_ for _ in ()).throw(ocr.NotReady()))
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Slow()).sync([root])
        assert json.loads(store.db.execute("SELECT info FROM files").fetchone()[0])["ocr"] == OCR_NOT_READY
        monkeypatch.setattr(ocr, "text_of_image", lambda picture: "STATION")
        monkeypatch.setattr(ocr, "available", lambda: ["ko"])
        Indexer(store, Slow()).sync([root])
        assert json.loads(store.db.execute("SELECT info FROM files").fetchone()[0]).get("ocr_chars") == "7"


def test_the_row_on_screen_is_still_in_the_index_after_its_name_changed_case(tmp_path):
    db = tmp_path / "index.sqlite"
    with IndexStore(db) as store:
        store.finish(store.upsert_file("C:\\사진\\école.txt", "doc", 1, 1.0, 1, 1), "done")
        store.finish(store.upsert_file("C:\\사진\\깨짐É.txt", "doc", 1, 1.0, 2, 1), "failed", "broken")
        store.commit()
    assert stats.holds(db, "C:\\사진\\École.txt") and not stats.holds(db, "C:\\사진\\다른.txt") and not stats.holds(db, "C:\\사진\\깨짐é.txt")


# 이 PR이 고친 읽는 길에서도 저장 직전에 다시 본다


class Changing(FakeEmbedder):
    """`part`를 보내면 답하는 사이 파일의 안만 바뀐다."""

    def __init__(self, path, part):
        super().__init__()
        self.path, self.part = path, part

    def _sent(self, part):
        if part == self.part:
            self.part = None
            rewrite(self.path)

    def embed_image(self, *args):
        self._sent("image")
        return super().embed_image(*args)

    def embed_audio(self, *args):
        self._sent("audio")
        return self._unit()


MADE = {"짧은 영상": ("a.mp4", lambda path: clip(path, 1.0, sound=True), ("image", "audio")),
        "한 장뿐인 영상": ("a.mp4", lambda path: clip(path, 0.04), ("image",)),
        "길이가 없는 영상": ("a.mkv", lambda path: clip(path, 5, 10, True, "-live", "1"), ("image", "audio")),
        "표지가 든 영상": ("a.mp4", lambda path: cover(path, "cover", "video", "sound"), ("image", "audio")),
        "짧은 녹음": ("a.wav", lambda path: media.write_wav(tone(0.5), path), ("audio",)),
        "긴 녹음": ("a.wav", lambda path: media.write_wav(tone(70), path), ("audio",))}


def tone(seconds: float):
    import numpy as np

    return (8000 * np.sin(np.arange(int(media.SAMPLE_RATE * seconds)) / 8)).astype(np.int16)


@requires_ffmpeg
@pytest.mark.parametrize("name, part", [(name, part) for name, (_, _, parts) in MADE.items() for part in parts])
def test_a_video_or_recording_that_changes_while_the_engine_answers_is_not_saved(tmp_path, name, part):
    root = tmp_path / "chosen"
    root.mkdir()
    file = root / MADE[name][0]
    MADE[name][1](file)
    report, found = index(tmp_path, root, Changing(file, part))
    assert report.results[str(file)].startswith("retry later") and found == {file.name: "pending"}
    assert {row[4] for row in content(tmp_path, "index.sqlite")} <= {None, "name"}
    assert index(tmp_path, root, Changing(file, None))[1] == {file.name: "done"}


@requires_ffmpeg
def test_a_slide_shown_only_at_the_end_is_not_saved_from_a_video_that_changed(tmp_path):
    made = tmp_path / "made"
    made.mkdir()
    root = tmp_path / "chosen"
    root.mkdir()
    shutil.move(film(made, [lecture(1)] * 4 + [lecture(2)]), root / "a.mp4")
    report, found = index(tmp_path, root, Changing(root / "a.mp4", "image"))
    assert found == {"a.mp4": "pending"} and {row[4] for row in content(tmp_path, "index.sqlite")} <= {None, "name"}


@pytest.mark.parametrize("during", ["speech", "text"])
def test_a_part_left_out_is_not_filled_from_a_recording_that_changed(lab, monkeypatch, during):  # noqa: F811
    """비운 구간을 다시 듣는 사이 크기와 시각을 그대로 둔 채 안만 바뀌었다: 그 문장을 넣지 않고 예약도 지우지 않는다."""
    file = lab.record(content="100")
    lab.run(Voices(SPOKEN, kills=lambda s: s in (20, 40)))
    before, lines = lab.store.gaps(file), lab.store.lines(file)
    later(monkeypatch)
    voices = Voices(SPOKEN)
    calls = {"speech": "_words", "text": "_embed"}[during]
    real = getattr(voices, calls)

    def answering(*args):
        rewrite(lab.folder / "강의.m4a")
        return real(*args)

    setattr(voices, calls, answering)
    report = lab.run(voices)
    assert (report.done, report.later) == (0, 1) and lab.store.gaps(file) == before and lab.store.lines(file) == lines
