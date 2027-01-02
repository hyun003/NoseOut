"""바뀌지 않은 파일을 앱이 스스로 다시 읽을 때 전에 읽은 것을 잃지 않는가, 도구가 실패하거나 끝까지 내보내지 않은 것을 영상의 전부로 보지 않는가, 전에 읽은
영상을 살피는 동안에도 진행이 보이고 중지와 일시정지가 듣는가. ffmpeg 없이 가짜 프로그램으로 본다."""

import json
import threading
import time
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from noseout import indexer, media, ocr, pace, services, start
from noseout.extractors import ExtractError, Stopped
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_media_limits import tools  # noqa: F401
from test_review_fixes import LONG, folder_with
from test_scene_times import PICTURES, older, probed
from test_ui import qt, wait_for  # noqa: F401
from test_video_scenes import Counting

CONTENT = "SELECT file, kind, loc, loc_end, excerpt, vec FROM segments WHERE kind != 'name' ORDER BY id"


def scenes(*slots: int) -> str:
    return PICTURES.format([("frame-", slot) for slot in slots])


def reread(store: IndexStore) -> None:
    """버전이 올라 다시 읽을 것으로 둔다."""
    store.db.execute("UPDATE files SET state = 'pending'")
    store.commit()


def info(store: IndexStore) -> dict:
    return json.loads(store.db.execute("SELECT info FROM files").fetchone()[0])


def sync(store: IndexStore, root: Path, **more) -> list[str]:
    return list(Indexer(store, Counting()).sync([root], **more).results.values())


# 도구의 답을 확인한다


@pytest.mark.parametrize("answer", ["pass", "print('index=0')", "print('codec_type=video')", "print('codec_type=video\\nduration=?')"])
def test_a_probe_without_a_whole_answer_is_a_failure(tools, answer):  # noqa: F811
    """소리도 영상도 없는 파일로 보면 있던 내용이 지워진다."""
    tools["ffprobe"] = answer
    with pytest.raises(ExtractError, match="no usable answer"):
        media.probe("x.mp4")


def test_a_probe_without_a_length_is_still_an_answer(tools):  # noqa: F811
    tools["ffprobe"] = "print('index=0\\ncodec_type=video\\nduration=N/A')"
    assert media.probe("x.webm") == (0.0, False, True)


def test_no_pictures_from_a_video_is_a_failure(tools, tmp_path):  # noqa: F811
    tools["ffprobe"], tools["ffmpeg"] = probed(60, pictures=[59.0]), "pass"
    with pytest.raises(ExtractError, match="on video frames"):
        media.keyframes("x.mp4", tmp_path)


@pytest.mark.parametrize("last, whole", [(8.0, True), (59.0, False)])
def test_pictures_that_stop_early_are_a_failure_only_when_there_are_more(tools, tmp_path, last, whole):  # noqa: F811
    """적힌 길이보다 일찍 끝나는 영상(소리만 더 길거나 길이가 틀리게 적힌 것)은 실패가 아니다."""
    tools["ffprobe"] = probed(60, pictures=[0.0, last])
    tools["ffmpeg"] = PICTURES.format([("frame-", 0), ("frame-", 2)]).replace(
        "for name", "names = [a for a in sys.argv if a.endswith('.jpg')]\nif 'late-' in names[0]: Image.effect_noise((64, 48), 90).convert('RGB').save(names[0] % 1); sys.exit()\nfor name")
    if whole:
        assert len(media.keyframes("x.mp4", tmp_path)[0]) == 2
    else:
        with pytest.raises(ExtractError, match="before the end of the video"):
            media.keyframes("x.mp4", tmp_path)


@pytest.mark.parametrize("last, whole", [(9.0, True), (12.0, False), (59.0, False)])
def test_sound_that_stops_early_is_a_failure_only_when_there_is_more(tools, last, whole):  # noqa: F811
    tools["ffprobe"] = probed(60, audio=True, sounds=[0.0, last])
    tools["ffmpeg"] = "import sys; sys.stderr.write('@0 144000\\n'); sys.stderr.flush(); sys.stdout.buffer.write(bytes([0, 40]) * 144000)"
    if whole:
        assert sum(map(len, media.sound("x.mp4", 60.0))) == 144000
    else:
        with pytest.raises(ExtractError, match="before the end of the audio"):
            list(media.sound("x.mp4", 60.0))


def test_scenes_written_too_late_before_do_not_hold_back_the_right_ones(tools, tmp_path):  # noqa: F811
    """여러 번 바뀐 드문 녹화는 전에 마지막 장면이 몇십 초 늦게 적혔다. 그림이 정말 거기서 끝나면 전보다 일찍 끝나도 맞게 읽은 것이다."""
    for trouble in ("", "sys.stderr.write('[error] broken\\n')\n"):
        tools["ffmpeg"] = scenes(0, 2) + trouble
        tools["ffprobe"] = probed(60, pictures=[0.0, 8.0])
        assert len(media.keyframes("x.mp4", tmp_path, before=50.0)[0]) == 2
        tools["ffprobe"] = probed(60, pictures=[0.0, 8.0, 50.0])
        with pytest.raises(ExtractError, match="before the end of the video"):
            media.keyframes("x.mp4", tmp_path, before=50.0)


def player(pictures: float, sounds: float = 0.0, cut: float = 1e9, sound_cut: float = 1e9, says: str = "", only_first: Path | None = None) -> str:
    """진짜처럼 내보내는 가짜 ffmpeg. 그림은 `pictures`초까지 3초마다 다른 것이 초당 5장, 소리는 `sounds`초까지. `cut`, `sound_cut`초까지만 풀고도 0으로 끝난다.
    `says`: 그때 하는 말. `only_first`(아직 없는 파일의 이름)를 주면 첫 번에만 그친다."""
    return f"""
import random, sys
from pathlib import Path
from PIL import Image
pictures, sounds, cut, sound_cut, says, once = {pictures}, {sounds}, {cut}, {sound_cut}, {says!r}, {str(only_first or "")!r}
args = sys.argv
after = float(args[args.index('-ss') + 1]) if '-ss' in args else 0.0
if once and Path(once).exists():
    cut = sound_cut = 1e9
elif once:
    Path(once).touch()
def tell(line):
    sys.stderr.write(line + chr(10)); sys.stderr.flush()
if 's16le' in args:
    length = float(args[args.index('-t') + 1]) if '-t' in args else 1e9
    count = round(16000 * (min(after + length, sounds, sound_cut) - after))
    if count > 0:
        tell(f'@0 {{count}}')
        sys.stdout.buffer.write(bytes([0, 40]) * count)
    if says and sound_cut < sounds:
        tell(says)
    sys.exit()
def draw(path, number, at):
    Image.frombytes('L', (8, 8), random.Random(int(at // 3)).randbytes(64)).resize((64, 48), 0).save(path % number)
end = min(pictures, cut)
for path in (a for a in args if a.endswith('.jpg')):
    if '-frames:v' in args:
        if after < (pictures if 'late-' in path else end):
            draw(path, 0, after)
    elif 'end-' in path:
        for number in range(200):
            if pictures - 3.5 <= after + number / 2 < end:
                draw(path, number, after + number / 2)
    else:
        for number in range(round((end - after) / 3)):
            draw(path, number, min(after + 3 * number + 1.5, end))
        if end - after < 1.5:
            tell('[error] Nothing was written into output file')
if '-stats_enc_pre' in args:
    for number in range(round(end * 5)):
        if number / 5 >= after:
            tell(f'@{{round(200 * number - 1000 * after)}}')
if says and cut < pictures:
    tell(says)
"""


@pytest.mark.parametrize("length, cut", [(6, 2.6), (10, 6.9), (20, 14.0), (32, 27.0), (32, 29.0), (60, 45.0)])
def test_pictures_cut_short_without_a_word_do_not_replace_what_was_read(tools, tmp_path, length, cut):  # noqa: F811
    """ffmpeg가 일부만 내보내고도 잘 끝났다고 한다. 전에는 끝에서 몇 초 안이면 그것이 전부인 줄 알고 마지막 장면을 지웠다."""
    tools["ffprobe"], good = probed(length, pictures=[0.0, length - .2]), player(length)
    tools["ffmpeg"] = good
    with IndexStore(tmp_path / "index.sqlite") as store:
        root = folder_with(tmp_path, {"영상.mp4": "x"})
        (result,) = sync(store, root)
        before = store.db.execute(CONTENT).fetchall()
        assert len(before) >= 2, result
        reread(store)
        tools["ffmpeg"] = player(length, cut=cut)
        assert sync(store, root) == ["done: kept previous index (ffmpeg ended before the end of the video)"]
        assert store.db.execute(CONTENT).fetchall() == before and info(store)["rereads"] == 1
        tools["ffmpeg"] = good                                  # 다음에 켰을 때 도구가 나아 있으면 새것으로 바뀐다
        assert sync(store, root) == [result] and "rereads" not in info(store)


@pytest.mark.parametrize("length, cut", [(35, 28.0), (35, 34.0), (60, 50.0)])
def test_sound_cut_short_without_a_word_does_not_replace_what_was_heard(tools, tmp_path, length, cut):  # noqa: F811
    tools["ffprobe"] = probed(length, audio=True, sounds=[0.0, length - .1]).replace("index=0\\ncodec_type=video\\nwidth=1280\\nheight=720\\n", "")
    tools["ffmpeg"] = good = player(0, length)
    with IndexStore(tmp_path / "index.sqlite") as store:
        root = folder_with(tmp_path, {"녹음.mp3": "x"})
        (result,) = sync(store, root)
        before = store.db.execute(CONTENT).fetchall()
        assert len(before) == 2 + (length == 60), result
        reread(store)
        tools["ffmpeg"] = player(0, length, sound_cut=cut)
        assert sync(store, root) == ["done: kept previous index (ffmpeg ended before the end of the audio)"]
        assert store.db.execute(CONTENT).fetchall() == before
        tools["ffmpeg"] = good
        assert sync(store, root) == [result] and "rereads" not in info(store)


def test_a_new_file_cut_short_is_read_once_more_and_then_is_a_failure(tools, tmp_path):  # noqa: F811
    """처음 읽는 것도 조용히 모자란 것을 다 읽었다고 적지 않는다."""
    tools["ffprobe"] = probed(30, pictures=[0.0, 29.8], audio=True, sounds=[0.0, 29.9])
    for number, (cut, result) in enumerate([
            ({"cut": 26.0}, "failed: ffmpeg ended before the end of the video"), ({"cut": 1.0}, "failed: ffmpeg ended before the end of the video"),
            ({"sound_cut": 26.0}, "failed: ffmpeg ended before the end of the audio"),
            ({"cut": 26.0, "only_first": tmp_path / "once"}, "done: 10 frames, 1 sound windows, 30 s"), ({}, "done: 10 frames, 1 sound windows, 30 s")]):
        tools["ffmpeg"] = player(30, 30, **cut)
        with IndexStore(tmp_path / f"{number}.sqlite") as store:
            root = folder_with(tmp_path / str(number), {"영상.mp4": "x"})
            assert sync(store, root) == [result]


@pytest.mark.parametrize("says", ["[error] Error during demuxing: Permission denied", "[error] Error during demuxing: Invalid argument", "x.mp4: Input/output error"])
@pytest.mark.parametrize("what", ["cut", "sound_cut"])
def test_a_file_that_could_not_be_read_is_not_a_short_one(tools, tmp_path, what, says):  # noqa: F811
    """디스크나 네트워크에서 읽지 못해도 ffmpeg는 0으로 끝난다. 깨진 파일이면 거기까지가 전부지만 이것은 아니다."""
    tools["ffprobe"] = probed(30, pictures=[0.0, 29.8], audio=True, sounds=[0.0, 29.9])
    tools["ffmpeg"] = player(30, 30, **{what: 12.0}, says=says)
    with pytest.raises(ExtractError, match="could not read all of the"):
        media.keyframes("x.mp4", tmp_path)
        list(media.sound("x.mp4", 30.0))


@pytest.mark.parametrize("written, pictures, says", [(60, 20, ""), (30, 20, "[error] broken"), (20.3, 20, ""), (0, 20, "")],
                         ids=["길이가 길게 적힘", "중간이 깨짐", "소리가 조금 김", "길이를 모름"])
def test_odd_but_whole_videos_are_read_again_as_before(tools, tmp_path, monkeypatch, written, pictures, says):  # noqa: F811
    """다시 읽을 때 늘 확인해도 멀쩡한 영상을 실패로 만들지 않는다."""
    monkeypatch.setattr(media, "video_length", lambda *_: 20.0)        # 길이가 적혀 있지 않을 때만 부른다
    tools["ffprobe"] = probed(written, pictures=[0.0, 19.8, *([28.0] if says else [])])
    tools["ffmpeg"] = player(28 if says else pictures, cut=pictures if says else 1e9, says=says)
    with IndexStore(tmp_path / "index.sqlite") as store:
        root = folder_with(tmp_path, {"영상.mp4": "x"})
        (result,) = sync(store, root)
        before = store.db.execute(CONTENT).fetchall()
        assert result.startswith("done: ") and len(before) >= 6
        reread(store)
        assert sync(store, root) == [result] and store.db.execute(CONTENT).fetchall() == before


def captured(pictures: list[tuple[str, int]], end: str = "") -> str:
    """가짜 훑기: (적는 시각, 내보내는 바이트 수)."""
    return ("import sys\n"
            f"for at, size in {pictures}:\n"
            "    sys.stderr.write(at); sys.stderr.flush()\n"
            "    sys.stdout.buffer.write((b'P6\\n8 5\\n255\\n' + bytes(120))[:size]); sys.stdout.flush()\n" + end)


WHOLE = 11 + 120


@pytest.mark.parametrize("pictures, end", [
    ([("0.0\n", WHOLE), ("nan\n", WHOLE)], ""), ([("0.0\n", WHOLE), ("inf\n", WHOLE)], ""), ([("x\n", WHOLE)], ""),
    ([("4.0\n", WHOLE), ("2.0\n", WHOLE)], ""), ([("4.0\n", WHOLE), ("4.0\n", WHOLE)], ""), ([("0.0\n", WHOLE), ("900.0\n", WHOLE)], ""),
    ([("0.0\n", WHOLE), ("2.0\n", 60)], ""), ([("0.0\n", WHOLE), ("", WHOLE)], ""), ([("0.0\n2.0\n", WHOLE)], ""),
    ([("0.0\n", WHOLE)], "sys.exit(3)"), ([(f"{n / 100}\n", WHOLE) for n in range(200)], ""),
    ([("0.0\n", 0)], "while True: sys.stdout.buffer.write(bytes(65536))")],
    ids=["수가 아님", "끝없는 시각", "시각이 아님", "뒤로 감", "같은 시각", "길이를 넘음", "잘린 그림", "시각이 모자람", "시각이 남음", "실패", "너무 많음", "끝없는 출력"])
def test_a_capture_is_not_compared_at_a_wrong_time(tools, pictures, end):  # noqa: F811
    tools["ffmpeg"] = captured(pictures, end)
    with pytest.raises(ExtractError):
        list(media.scan("x.mp4", 0.0, 20.0, 2.0, 8, True))


@pytest.mark.parametrize("pictures, lost", [([70.0], False), ([], False), ([3.0, 70.0], False), ([12.0], True)], ids=["그림이 더 뒤", "그림이 없음", "앞과 뒤뿐", "그림이 있음"])
def test_a_stretch_without_pictures_is_not_a_failure(tools, pictures, lost):  # noqa: F811
    """소리가 먼저 시작하는 녹화의 앞처럼 그림이 없는 구간에서도 ffmpeg는 실패로 끝난다. 그것으로 영상 전체를 버리면 캡처를 찾지 못한다."""
    tools["ffmpeg"], tools["ffprobe"] = "import sys; sys.exit(183)", probed(90, pictures=pictures)
    look = lambda: list(media.scan("x.mp4", 10.0, 20.0, 2.0, 8, True))      # noqa: E731
    if lost:
        with pytest.raises(ExtractError, match="183"):
            look()
    else:
        assert look() == []


def test_the_first_picture_passed_by_on_the_way_is_looked_for_from_the_start(tools):  # noqa: F811
    tools["ffprobe"] = probed(90, pictures=[12.0])
    tools["ffmpeg"] = "import sys\nif '-ss' in sys.argv: sys.exit(183)\n" + captured([("4.0\n", WHOLE), ("12.0\n", WHOLE)])
    assert [at for at, *_ in media.scan("x.mp4", 10.0, 20.0, 2.0, 8, True)] == [12.0]


def test_pictures_from_well_before_the_stretch_are_not_too_many(tools):  # noqa: F811
    """깨진 영상에서는 훨씬 앞의 키프레임으로 옮겨 가기도 한다. 시각이 맞으므로 실패가 아니다."""
    tools["ffmpeg"] = captured([(f"{at}.0\n", WHOLE) for at in range(-50, 20, 2)])
    assert [at for at, *_ in media.scan("x.mp4", 60.0, 20.0, 2.0, 8, True)] == [float(at) for at in range(10, 80, 2)]


def test_a_long_silence_takes_no_memory(tools, monkeypatch):  # noqa: F811
    """세 시간 비었다가 다시 나오는 소리. 전에는 ffmpeg가 그만큼을 한꺼번에 만들어 시간마다 1~3GB를 썼다."""
    monkeypatch.setattr(media, "SECTION", 60.0)
    again = 3 * 3600 * media.SAMPLE_RATE + 5
    tools["ffprobe"] = probed(0, audio=True, sounds=[0.0, 10800.0])
    tools["ffmpeg"] = ("import sys\nfor at in (0, %d):\n    sys.stderr.write(f'@{at} 16000\\n'); sys.stderr.flush()\n"
                       "    sys.stdout.buffer.write(bytes([0, 40]) * 16000); sys.stdout.flush()\n") % again
    total, heard = 0, []
    tracemalloc.start()
    try:
        for section in media.sound("x.mka", 0.0):
            heard += [total + int(n) for n in np.flatnonzero(section)[[0, -1]]] if section.any() else []
            total += len(section)
        most = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert heard == [0, 15999, again, again + 15999] and total == again + 16000
    assert most < 12 * 60 * media.SAMPLE_RATE * 2
    assert not any("async" in str(part) for part in tools["started"][-1].args)       # 빈 곳은 ffmpeg에 채우게 하지 않는다


# 전에 읽은 것을 잃지 않는다


@pytest.fixture
def film(tools, tmp_path):  # noqa: F811
    """장면 여섯과 소리를 읽어 둔 60초짜리 영상."""
    tools["ffprobe"] = probed(60, pictures=[0.0, 59.0], audio=True, sounds=[0.0, 59.9])
    tools["ffmpeg"] = scenes(0, 4, 8, 12, 16, 19).replace("import sys\n", (
        "import sys\nif 's16le' in sys.argv:\n    at = '-ss' in sys.argv\n    sys.stderr.write('@0 960000\\n'); sys.stderr.flush()\n"
        "    sys.stdout.buffer.write(bytes([0, 40]) * 960000); sys.exit()\n"), 1)
    root = folder_with(tmp_path, {"영상.mp4": "x"})
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert sync(store, root) == ["done: 6 frames, 3 sound windows, 60 s"]
        yield store, root


GOOD_SOUND = "sys.stdout.buffer.write(bytes([0, 40]) * 960000)"


@pytest.mark.parametrize("breaks", [
    {"ffprobe": "pass"}, {"ffprobe": "print('index=0\\ncodec_type=data\\nduration=60')"},                              # 아무것도 없다고 한다
    {"ffprobe": "print('index=0\\ncodec_type=video\\nDISPOSITION:default=1\\nDISPOSITION:attached_pic=0\\nduration=60')"},       # 소리가 없다고 한다
    {"ffmpeg": "pass"}, {"ffmpeg": "import sys; sys.exit(1)"},
    {"ffmpeg": ("(0, 4, 8, 12, 16, 19)", "")}, {"ffmpeg": (GOOD_SOUND, "pass")},
    {"ffmpeg": (GOOD_SOUND, "sys.stdout.buffer.write(bytes(1920000))")}],                                                        # 소리가 모두 조용하다
    ids=["빈 답", "영상이 없음", "소리가 없음", "그림이 없음", "실패", "일찍 그침", "소리가 그침", "조용함"])
def test_less_than_before_does_not_replace_what_was_read(film, tools, breaks):  # noqa: F811
    store, root = film
    before, good = store.db.execute(CONTENT).fetchall(), dict(tools)
    for tool, how in breaks.items():
        if how == ("(0, 4, 8, 12, 16, 19)", ""):
            how = ("('frame-', 8), ('frame-', 12), ('frame-', 16), ('frame-', 19)", "")
        tools[tool] = how if isinstance(how, str) else good[tool].replace(*how)
        assert tools[tool] != good[tool]
    reread(store)
    for tries in range(1, indexer.REREADS + 1):
        (result,) = sync(store, root)
        assert result.startswith("done: kept previous index ("), result
        assert store.db.execute(CONTENT).fetchall() == before and info(store)["rereads"] == tries
    assert sync(store, root) == []                              # 끝없이 되풀이하지 않는다
    assert store.db.execute(CONTENT).fetchall() == before


def test_reading_again_after_a_passing_failure_succeeds(film, tools):  # noqa: F811
    store, root = film
    good = tools["ffprobe"]
    reread(store)
    tools["ffprobe"] = "pass"
    sync(store, root)
    tools["ffprobe"] = good
    assert sync(store, root) == ["done: 6 frames, 3 sound windows, 60 s"]
    assert "rereads" not in info(store) and sync(store, root) == []


def test_a_changed_file_is_read_as_it_is_now(film, tools):  # noqa: F811
    """사용자가 짧게 잘라 저장한 영상이면 적은 것이 맞다."""
    store, root = film
    (root / "영상.mp4").write_text("cut", encoding="utf-8")
    tools["ffprobe"], tools["ffmpeg"] = probed(6, pictures=[0.0, 5.0]), scenes(0, 1)
    assert sync(store, root) == ["done: 2 frames, 0 sound windows, 6 s"]


def test_a_changed_file_that_fails_does_not_keep_the_old_content(film, tools):  # noqa: F811
    store, root = film
    (root / "영상.mp4").write_text("cut", encoding="utf-8")
    tools["ffprobe"] = "pass"
    assert sync(store, root) == ["failed: ffprobe gave no usable answer"] and not store.db.execute(CONTENT).fetchall()


def test_letters_and_text_are_kept_too(tmp_path, monkeypatch):
    """글자 인식이 되지 않은 스크린샷과 글을 얻지 못한 문서. 전에는 글자 없이, 글 없이 덮었다."""
    from PIL import Image

    root = folder_with(tmp_path, {"글.txt": LONG})
    Image.effect_noise((1280, 720), 90).convert("RGB").save(root / "Screenshot 1.png")
    monkeypatch.setattr(ocr, "text_of_image", lambda _: "오류 코드 0x80070005")
    with IndexStore(tmp_path / "index.sqlite") as store:
        sync(store, root)
        before = store.db.execute(CONTENT).fetchall()
        assert {kind for _, kind, *_ in before} == {"image", "ocr", "chunk"}
        monkeypatch.setattr(indexer, "_letters_of", lambda _: ("", indexer.OCR_FAILED))
        monkeypatch.setattr(indexer.extractors, "read_text", lambda _: "")
        reread(store)
        assert sorted(sync(store, root)) == ["done: kept previous index (fewer letters than before)", "done: kept previous index (nothing in it, unlike before)"]
        assert store.db.execute(CONTENT).fetchall() == before


def test_letters_wait_for_the_recognizer_without_being_lost(tmp_path, monkeypatch):
    """인식기가 준비되지 않은 것은 실패로 세지 않는다. 준비되면 다시 읽는다."""
    from PIL import Image

    root = folder_with(tmp_path, {})
    root.mkdir()
    Image.effect_noise((1280, 720), 90).convert("RGB").save(root / "Screenshot 1.png")
    monkeypatch.setattr(ocr, "text_of_image", lambda _: "오류 코드 0x80070005")
    with IndexStore(tmp_path / "index.sqlite") as store:
        sync(store, root)
        before = store.db.execute(CONTENT).fetchall()
        with monkeypatch.context() as away:
            away.setattr(indexer, "_letters_of", lambda _: ("", indexer.OCR_NOT_READY))
            away.setattr(ocr, "available", lambda: False)
            reread(store)
            assert sync(store, root) == [f"done: kept previous index ({indexer.OCR_LATER})"]
            assert [sync(store, root) for _ in range(4)] == [[]] * 4
            assert store.db.execute(CONTENT).fetchall() == before and "rereads" not in info(store)
        monkeypatch.setattr(ocr, "available", lambda: True)
        (result,) = sync(store, root)
        assert result.startswith("done: ocr ") and store.db.execute(CONTENT).fetchall()[1][4] == before[1][4]
        assert "ocr" not in info(store)


# 전에 읽은 영상을 살핀다


@pytest.fixture
def library(tmp_path, monkeypatch):
    """살핀 적이 없는 영상 넷. 장면은 하나뿐이다."""
    root = folder_with(tmp_path, {f"{n}.mp4": "x" for n in range(4)})

    def keyframes(source, folder, **_):
        (folder / "a.jpg").write_bytes(b"x")
        return [media.Piece(str(folder / "a.jpg"), 0.5, 60.0)], 60.0, False

    monkeypatch.setattr(media, "keyframes", keyframes)
    monkeypatch.setattr(media, "usable", lambda: True)
    with IndexStore(tmp_path / "index.sqlite") as store:
        sync(store, root)
        older(store)
        yield store, root


def at(path) -> str:
    return Path(getattr(path, "path", path)).stem


def test_a_video_with_one_scene_is_checked_too(library, monkeypatch):
    store, root = library
    monkeypatch.setattr(media, "changes_midway", lambda path, _: at(path) == "2")
    report = Indexer(store, Counting()).sync([root])
    assert [Path(path).stem for path in report.results] == ["2"]


def test_checks_that_fail_are_tried_again_but_not_forever(library, monkeypatch):
    store, root = library
    looked = []

    def look(path, _):
        looked.append(at(path))
        if at(path) == "1":
            raise ExtractError("ffprobe ended (1) before the end of the file")
        if at(path) == "3":
            raise OSError("locked")
        return False

    monkeypatch.setattr(media, "changes_midway", look)
    for _ in range(6):
        assert sync(store, root) == []
    assert {name: looked.count(name) for name in "0123"} == {"0": 1, "1": indexer.REREADS, "2": 1, "3": 6}       # 잠긴 파일은 열릴 때까지


def test_looking_shows_where_it_is_and_the_plan_grows(library, monkeypatch):
    store, root = library
    monkeypatch.setattr(media, "changes_midway", lambda path, _: at(path) in "13")
    seen = []
    report = Indexer(store, Counting(), looking=lambda *where: seen.append(where)).sync(
        [root], on_plan=lambda count, seconds: seen.append((count, seconds > 0)))
    assert seen == [(0, False), (1, 4), (2, 4), (1, True), (3, 4), (4, 4), (2, True), (0, 0)]
    assert report.planned == 2 == len(report.plan) == len(report.results) and not report.stopped


def test_stopping_while_looking_is_a_stop(library, monkeypatch):
    store, root = library
    stop = threading.Event()

    def look(path, should_stop):
        if at(path) == "1":
            stop.set()
        if should_stop():
            raise Stopped
        return True

    monkeypatch.setattr(media, "changes_midway", look)
    assert Indexer(store, Counting()).sync([root], should_stop=stop.is_set).stopped
    monkeypatch.setattr(media, "changes_midway", lambda *_: False)
    report = Indexer(store, Counting()).sync([root])
    assert not report.stopped and [Path(path).stem for path in report.results] == ["0"]         # 찾아 둔 것은 잊지 않는다


def test_pausing_lets_go_of_the_video_and_looks_at_it_again(library, monkeypatch):
    store, root = library
    held, looked, waits = threading.Event(), [], []

    def look(path, should_stop):
        looked.append(at(path))
        if looked == ["0", "1"]:
            held.set()
        if should_stop():
            raise Stopped
        return False

    def checkpoint():
        if held.is_set():
            waits.append(looked[-1])
            held.clear()

    monkeypatch.setattr(media, "changes_midway", look)
    assert not Indexer(store, Counting(), hold=held.is_set).sync([root], checkpoint=checkpoint).stopped
    assert looked == ["0", "1", "1", "2", "3"] and waits == ["1"]


def test_the_app_says_it_is_looking(qt, library, tmp_path, monkeypatch):  # noqa: F811
    """작업 하나로 본다: 살피는 동안의 말, 일시정지, 중지."""
    store, root = library
    store.close()
    entered, go = threading.Event(), threading.Event()

    def look(path, should_stop):
        entered.set()
        while not go.is_set():
            if should_stop():
                raise Stopped
            time.sleep(.01)
        return True

    monkeypatch.setattr(media, "changes_midway", look)
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=Counting)
    lines, pauses, ends = [], [], []
    left = pace.Left()
    service.standing.connect(lambda now: lines.append(start.reading(now, "running", left).text), services.Qt.ConnectionType.DirectConnection)
    service.paused_changed.connect(pauses.append, services.Qt.ConnectionType.DirectConnection)
    service.finished.connect(ends.append, services.Qt.ConnectionType.DirectConnection)
    service.prepare()
    worker = threading.Thread(target=service.run, args=([str(root)],))
    worker.start()
    try:
        assert entered.wait(20)
        service.request_pause()
        assert wait_for(lambda: pauses == [True], 10)
        service.resume()
        assert wait_for(lambda: pauses == [True, False], 10)
        service.request_stop()
    finally:
        go.set()
        service.request_stop()
        worker.join(20)
    assert "전에 읽은 영상 4개 중 1번째를 살피는 중입니다" in lines
    assert ends[0]["stopped"] and not ends[0]["results"]


def test_what_the_line_says_while_looking():
    left = pace.Left()
    now = pace.Standing(0, 2, 30.0, looking=(7, 40))
    assert start.reading(now, "running", left) == start.Doing("전에 읽은 영상 40개 중 7번째를 살피는 중입니다 · 다시 읽을 것 2개", "pause")
    assert start.reading(now, "paused", left) == start.Doing("전에 읽은 영상 40개 중 7번째를 살피다가 멈췄습니다", "resume")
    assert not start.reading(pace.Standing(0, 0, None, looking=(1, 3)), "running", left, auto=True).text
    clock = [0.0]
    tally = pace.Tally(0.1, clock=lambda: clock[0])
    tally.plan([("a.mp4", "video", 1)])
    clock[0] = 500.0
    tally.look(1, 9)
    tally.look(0, 0)
    clock[0] += 1
    tally.step("a.mp4", "done")
    assert tally._kinds["video"].spent == 1            # 살핀 시간은 읽은 시간으로 세지 않는다
