"""적힌 장면의 시각에 정말 그 장면이 보이는가. 그림마다 제 시각을 적어 넣은 영상을 만들어 본다. 중간에 크기나 색 정보가 바뀌는 영상에서는 전에 3~6초(긴 영상은 18초,
캡처로 찾으면 몇 분) 어긋났다. ffmpeg가 없으면 뒤쪽의 가짜 프로그램 시험만 돈다."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image
from PySide6.QtCore import QSize

from noseout import captures, indexer, loading, media
from noseout.indexer import Indexer
from noseout.searcher import Moment, look_at, shown_at
from noseout.store import IndexStore
from test_media import requires_ffmpeg
from test_media_limits import tools  # noqa: F401
from test_preview import Found, show, window  # noqa: F401
from test_ui import qt, wait_for  # noqa: F401
from test_video_scenes import Counting, ffmpeg

SMALL, LARGE, TALL = (320, 180), (640, 360), (180, 320)


def stamped(at: float, scene: int, size: tuple[int, int] = SMALL) -> Image.Image:
    """위 절반에 시각(0.1초 단위의 이진수 12자리), 아래 절반에 장면마다 다른 무늬."""
    cells = np.zeros((16, 24), np.uint8)
    for bit in range(12):
        cells[:8, 2 * bit:2 * bit + 2] = 225 if round(at * 10) >> bit & 1 else 30
    cells[8:] = np.random.default_rng(scene).integers(0, 2, (2, 6)).repeat(4, 0).repeat(4, 1) * 150 + 50
    return Image.fromarray(cells).resize(size, Image.Resampling.NEAREST)


def stamp(picture: Image.Image) -> float:
    """그림에 적힌 시각. 가로세로가 바뀌어 남는 곳을 검게 둔 그림에서는 그 안의 것을 본다."""
    picture = picture.crop(picture.convert("L").point(lambda light: 255 * (light > 16)).getbbox())
    gray = np.asarray(picture.convert("L").resize((240, 160), Image.Resampling.BOX), np.int16)
    return sum((int(gray[20:60, 20 * bit + 5:20 * bit + 15].mean()) > 127) << bit for bit in range(12)) / 10


def drawn(image) -> Image.Image:
    """QImage를 PIL 그림으로."""
    image = image.convertToFormat(image.Format.Format_Grayscale8)
    return Image.fromarray(np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), -1)[:, :image.width()].copy())


def part(path: Path, start: float, shots: list[float], end: float, size=SMALL, *codec) -> Path:
    """`start`초부터 `end`초까지. 그림은 `shots`의 시각에 나오고 다음 것까지 그대로다. 5초마다 다른 장면이다."""
    folder = path.parent / path.stem
    folder.mkdir()
    for number, at in enumerate(shots):
        stamped(at, int(at // 5), size).save(folder / f"{number}.png")
    (folder / "list.txt").write_text("".join(f"file '{number}.png'\nduration {after - at:.3f}\n"
                                             for number, (at, after) in enumerate(zip(shots, [*shots[1:], end]))))
    ffmpeg("-f", "concat", "-i", folder / "list.txt", *(() if "-r" in codec else ("-fps_mode", "vfr", "-enc_time_base", "1:1000")),
           *(codec or ("-c:v", "mjpeg", "-q:v", "3")), path)
    return path


def joined(path: Path, parts: list[tuple[Path, float]]) -> Path:
    """다시 압축하지 않고 이어 붙인다."""
    (path.parent / "parts.txt").write_text("".join(f"file '{piece.name}'\nduration {seconds}\n" for piece, seconds in parts))
    ffmpeg("-f", "concat", "-i", path.parent / "parts.txt", "-c", "copy", path)
    return path


def every(start: float, end: float, step: float = 0.2) -> list[float]:
    return [round(start + n * step, 1) for n in range(round((end - start) / step))]


def mpeg2(colours: str) -> tuple:
    return "-c:v", "mpeg2video", "-q:v", "3", "-r", "25", "-pix_fmt", "yuv420p", \
        "-color_primaries", colours, "-color_trc", colours, "-colorspace", colours


def film(folder: Path, kind: str) -> tuple[Path, list[float]]:
    """(영상, 그림이 바뀌는 시각들). 중간에 바뀌는 것은 10초마다 바뀐다."""
    kinds = {"그대로": [()], "크기": [(SMALL,), (LARGE,)], "방향": [(SMALL,), (TALL,)],
             "픽셀 형식": [(SMALL, "-c:v", "mjpeg", "-pix_fmt", "yuvj420p"), (SMALL, "-c:v", "mjpeg", "-pix_fmt", "yuvj444p")],
             "색 정보": [(SMALL, *mpeg2("bt709")), (SMALL, *mpeg2("smpte170m"))]}
    if kind == "드문 그림과 크기":          # 화면이 바뀔 때만 적는 회의 녹화
        shots = [0.0, 12.0, 30.0, 45.0, 60.0, 61.0, 80.0, 95.0]
        cuts = [(0.0, 30.0, SMALL), (30.0, 60.0, LARGE), (60.0, 80.0, SMALL), (80.0, 100.0, LARGE)]
        parts = [(part(folder / f"p{n}.mkv", a, [at for at in shots if a <= at < b], b, size), b - a) for n, (a, b, size) in enumerate(cuts)]
        return joined(folder / "영상.mkv", parts), shots
    if kind == "자주 바뀜":
        parts = [(part(folder / f"p{n}.mkv", n, every(n, n + 1), n + 1, (SMALL, LARGE)[n % 2]), 1.0) for n in range(30)]
        return joined(folder / "영상.mkv", parts), every(0, 30)
    ways = kinds[kind]
    parts = [(part(folder / f"p{n}.mkv", 10 * n, every(10 * n, 10 * n + 10), 10 * n + 10, *ways[n % len(ways)]), 10.0) for n in range(4)]
    return joined(folder / "영상.mkv", parts), every(0, 40)


KINDS = ["그대로", "크기", "방향", "픽셀 형식", "색 정보", "드문 그림과 크기", "자주 바뀜"]


def visible(shots: list[float], at: float) -> float:
    """그 시각에 보이는 그림."""
    return max((shot for shot in shots if shot <= at), default=shots[0])


# 진짜 ffmpeg로


@requires_ffmpeg
@pytest.mark.parametrize("kind", KINDS)
def test_each_scene_is_shown_at_its_time(tmp_path, kind):
    path, shots = film(tmp_path, kind)
    frames, duration, _ = media.keyframes(str(path), tmp_path)
    times = [(shown_at(Moment(p.start, p.end, "frame"), duration), stamp(Image.open(p.path))) for p in frames]
    assert all(abs(visible(shots, at) - seen) <= .3 for at, seen in times), times
    # 빠진 장면도 없다: 3초 넘게 보인 것은 모두 있다
    lasting = {int(at // 5) for at, after in zip(shots, [*shots[1:], duration]) if after - at > 3} or {int(at // 5) for at in shots}
    assert lasting <= {int(seen // 5) for _, seen in times}


@requires_ffmpeg
def test_the_first_scene_of_an_mpg_with_few_pictures_is_not_lost(tmp_path):
    """목차가 없는 MPG(초당 5장)에서 0.5초로 옮겨 가면 첫 키프레임을 지나쳐 그다음 것부터 나온다. 맨 앞은 처음부터 풀어 따로 받는다."""
    path = part(tmp_path / "영상.mpg", 0, every(0, 12), 12, SMALL, "-c:v", "mpeg2video", "-q:v", "3", "-r", "5", "-pix_fmt", "yuv420p")
    frames, *_ = media.keyframes(str(path), tmp_path)
    seen = [(piece.start, stamp(Image.open(piece.path))) for piece in frames]
    assert seen[0][0] == .5 and abs(seen[0][1] - 2) <= .4 and [int(at // 5) for _, at in seen] == [0, 1, 2], seen


@requires_ffmpeg
@pytest.mark.parametrize("what, cut", [("-frame_pts", 2.6), ("-frame_pts", 5.2), ("s16le", 3.0), ("s16le", 5.5)])
def test_a_tool_that_stops_early_without_a_word_loses_nothing(tmp_path, monkeypatch, what, cut):
    """진짜 ffmpeg가 앞의 `cut`초만 풀고 0으로 끝나게 한다. 6초짜리에서 3초를 놓쳐도 전에는 그것이 전부인 줄 알았다."""
    root = tmp_path / "영상"
    root.mkdir()
    ffmpeg("-i", part(tmp_path / "a.mkv", 2, every(2, 8), 8), "-f", "lavfi", "-i", "sine=523:d=6:r=16000", "-c:v", "copy", "-c:a", "pcm_s16le", root / "b.mkv")
    real, broken = media.subprocess.Popen, [False]

    def popen(args, **options):
        if broken[0] and what in args:
            args = [*args[:args.index("-i")], "-t", str(cut - .5 if "-frame_pts" == what else cut), *args[args.index("-i"):]]
        return real(args, **options)

    monkeypatch.setattr(media.subprocess, "Popen", popen)
    rows = lambda: store.db.execute("SELECT kind, loc, loc_end FROM segments WHERE kind != 'name' ORDER BY id").fetchall()      # noqa: E731
    with IndexStore(tmp_path / "index.sqlite") as store:
        sync = lambda: list(Indexer(store, Counting()).sync([root]).results.values())      # noqa: E731
        first = sync()
        before = rows()
        assert first == ["done: 2 frames, 1 sound windows, 6 s"]
        store.db.execute("UPDATE files SET state = 'pending'")
        store.commit()
        broken[0] = True
        assert sync()[0].startswith("done: kept previous index (ffmpeg ended before the end of the ") and rows() == before
        broken[0] = False
        assert sync() == first and rows() == before


@requires_ffmpeg
@pytest.mark.parametrize("keys_only", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_looking_for_a_capture_gives_the_time_of_each_picture(tmp_path, kind, keys_only):
    path, shots = film(tmp_path, kind)
    duration = media.probe(str(path))[0]
    for start in (0.0, duration / 2):
        found = [(at, stamp(Image.fromarray(gray))) for at, gray, _ in media.scan(str(path), start, duration - start, 2.0, 320, keys_only)]
        assert found and all(seen in (visible(shots, at - .05), visible(shots, at + .05)) for at, seen in found), found
        assert found[-1][0] > duration - 25 and [at for at, _ in found] == sorted({at for at, _ in found})


@requires_ffmpeg
def test_pictures_without_a_written_time_are_not_lost(tmp_path):
    """B 프레임이 든 AVI에는 시각이 없는 그림이 있고 첫 그림도 그렇다. 전에는 처음부터 훑어도 첫 키프레임을 지나쳐 깨진 그림부터 나왔다."""
    shots = every(0, 12)
    whole = part(tmp_path / "whole.mp4", 0, shots, 12, SMALL, "-c:v", "mpeg4", "-bf", "2", "-q:v", "3", "-r", "25", "-pix_fmt", "yuv420p")
    ffmpeg("-i", whole, "-c", "copy", tmp_path / "old.avi")
    for keys_only, off in ((False, .21), (True, .61)):      # 그림에 적힌 시각은 0.2초 단위다
        times = [(at, stamp(Image.fromarray(gray))) for at, gray, _ in media.scan(str(tmp_path / "old.avi"), 0, 12, 3, 320, keys_only)]
        assert times[0][1] == 0 and len(times) >= 4 and all(-.05 <= at - seen <= off for at, seen in times), times
    assert stamp(drawn(loading.video_still(str(tmp_path / "old.avi"), 0, QSize(320, 180), lambda: False))) == 0


@requires_ffmpeg
@pytest.mark.parametrize("kind", ["그대로", "크기", "드문 그림과 크기"])
def test_the_small_picture_and_the_preview_show_the_same_moment(qt, window, tmp_path, kind):  # noqa: F811
    """목록의 작은 그림, 미리보기가 처음 보이는 그림, 색인이 본 그림이 모두 같은 때의 것이다. 드문 그림이 든 WebM과 MKV에서는 재생기가 다음 그림부터
    보이기도 한다(그림마다의 길이가 적혀 있지 않다): 여기서는 MP4로 본다."""
    made, shots = film(tmp_path, kind)
    path = tmp_path / "영상.mp4"
    ffmpeg("-i", made, "-c", "copy", path)
    (tmp_path / "장면").mkdir()
    frames, duration, _ = media.keyframes(str(path), tmp_path / "장면")
    for piece in (frames[len(frames) // 2], frames[-1]):
        hit = Found(str(path), "video", "frame", piece.start, moments=[Moment(piece.start, piece.end, "frame")], info={"duration": f"{duration:.1f}"})
        second = look_at(hit, duration)
        small = loading.video_still(str(path), second, QSize(320, 180), lambda: False)
        show(window, [hit], f"{second}")
        window.move_selection(1)
        view = window.preview.media
        assert wait_for(lambda: view._ready and not view.screen.image.isNull() and abs(view.player.position() / 1000 - second) < .2, 20)
        expected = visible(shots, second)
        wait_for(lambda: abs(stamp(drawn(view.screen.image)) - expected) <= .3, 5)
        assert [abs(stamp(each) - expected) <= .3 for each in (drawn(small), drawn(view.screen.image), Image.open(piece.path))] == [True] * 3
        window.escape()


@requires_ffmpeg
def test_the_small_picture_is_the_one_on_the_screen_at_that_time(tmp_path):
    """드문 그림: 전에는 그다음에 나올 그림을 보였다. 그림이 아직 나오지 않은 때는 재생기처럼 처음 것을 보인다."""
    path, shots = film(tmp_path, "드문 그림과 크기")
    still = lambda path, at: stamp(drawn(loading.video_still(str(path), at, QSize(320, 180), lambda: False)))      # noqa: E731
    for at in (0.0, 5.0, 11.9, 12.0, 29.5, 44.0, 60.5, 79.0, 99.0):
        assert still(path, at) == visible(shots, at), at
    ffmpeg("-itsoffset", 3, "-i", path, "-f", "lavfi", "-i", "sine=440:d=50", "-c:v", "copy", tmp_path / "late.mkv")
    assert [still(tmp_path / "late.mkv", at) for at in (0.5, 4.0, 16.0)] == [0.0, 0.0, 12.0]


@requires_ffmpeg
def test_times_count_from_the_start_of_the_file(tmp_path):
    """그림이 소리보다 늦게 시작하는 영상, 시작이 0이 아닌 영상, 앞을 잘라 편집 목록이 든 MP4."""
    shots = every(0, 30)
    plain = part(tmp_path / "plain.mkv", 0, shots, 30, SMALL, *mpeg2("bt709"))
    sine = ["-f", "lavfi", "-i", "sine=440:d=36"]
    ffmpeg("-itsoffset", 4, "-i", plain, *sine, "-c:v", "copy", tmp_path / "late.mkv")                 # 그림이 4초 늦다
    ffmpeg("-i", plain, *sine, "-c:v", "copy", "-output_ts_offset", 20, tmp_path / "begins.ts")        # 모두 20초부터
    ffmpeg("-ss", 7.3, "-i", plain, "-c", "copy", tmp_path / "cut.mp4")                                # 앞 7.3초를 잘랐다
    for name, off in (("late.mkv", -4), ("begins.ts", 0), ("cut.mp4", 7.3)):
        frames, duration, _ = media.keyframes(str(tmp_path / name), tmp_path)
        times = [(shown_at(Moment(p.start, p.end, "frame"), duration), stamp(Image.open(p.path)) - off) for p in frames]
        assert len(times) >= 4 and all(abs(at - seen) <= .35 for at, seen in times[:-1]), (name, times)
        for at, gray, _ in media.scan(str(tmp_path / name), 0.0, duration, 2.0, 320, False):
            assert abs(at - (stamp(Image.fromarray(gray)) - off)) <= .15 or at == 0, name


@requires_ffmpeg
def test_a_single_picture_keeps_its_own_time(tmp_path):
    """소리만 길고 그림은 7.2초에 한 장. 전에는 0.5초에 적었다."""
    part(tmp_path / "one.mkv", 7.2, [7.2], 7.3)
    ffmpeg("-itsoffset", 7.2, "-i", tmp_path / "one.mkv", "-f", "lavfi", "-i", "sine=440:d=30", "-c:v", "copy", tmp_path / "a.mkv")
    (piece,), *_ = media.keyframes(str(tmp_path / "a.mkv"), tmp_path)
    assert piece.start == pytest.approx(7.2, abs=.05) and stamp(Image.open(piece.path)) == 7.2


@requires_ffmpeg
def test_sound_that_begins_late_or_stops_for_a_while_keeps_its_time(tmp_path):
    """5초마다 삐 소리. 전에는 비어 있는 만큼 뒤의 소리가 당겨졌다: 받아쓴 말의 시각도 그만큼 일렀다."""
    rate = 16_000
    clock = np.arange(40 * rate) / rate
    media.write_wav((12_000 * np.sin(5000 * clock) * (clock % 5 < .2)).astype(np.int16), tmp_path / "beeps.wav")
    part(tmp_path / "v.mkv", 0, every(0, 40, 1), 40)
    ffmpeg("-i", tmp_path / "v.mkv", "-itsoffset", 3, "-ss", 3, "-i", tmp_path / "beeps.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le",
           tmp_path / "late.mkv")
    ffmpeg("-i", tmp_path / "v.mkv", "-i", tmp_path / "beeps.wav", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le",
           "-bsf:a", "noise=drop='between(pts*tb,11,18)'", tmp_path / "gap.mkv")

    def beeps(name: str, start: float = 0.0) -> list[float]:
        samples = np.concatenate(list(media.sound(str(tmp_path / name), media.probe(str(tmp_path / name))[0], start)))
        loud = np.abs(samples[:len(samples) // 160 * 160].astype(np.int32)).reshape(-1, 160).max(1) > 3000
        return [round(start + n / 100) for n in np.flatnonzero(loud & ~np.r_[False, loud[:-1]])]

    assert beeps("beeps.wav") == [0, 5, 10, 15, 20, 25, 30, 35]
    assert beeps("late.mkv") == [5, 10, 15, 20, 25, 30, 35] and beeps("late.mkv", 12.0) == [15, 20, 25, 30, 35]
    assert beeps("gap.mkv") == [0, 5, 10, 20, 25, 30, 35] and beeps("gap.mkv", 12.0) == [20, 25, 30, 35]
    windows = [(round(p.start), round(p.end)) for p in media.audio_windows(str(tmp_path / "late.mkv"), tmp_path, 40.0)]
    assert windows == [(0, 30), (25, 40)]


# 이미 만든 색인


def older(store: IndexStore) -> None:
    """살핀 적이 없는 색인으로 바꾼다."""
    for file_id, info in store.db.execute("SELECT id, info FROM files WHERE kind = 'video'").fetchall():
        store.db.execute("UPDATE files SET info = ? WHERE id = ?",
                         (json.dumps({name: value for name, value in json.loads(info or "{}").items() if name != "timed"}), file_id))
    store.commit()


@requires_ffmpeg
def test_only_videos_that_change_midway_are_read_again(tmp_path, monkeypatch):
    root = tmp_path / "files"
    root.mkdir()
    for kind in ("그대로", "크기", "색 정보"):
        (tmp_path / kind).mkdir()
        os.replace(film(tmp_path / kind, kind)[0], root / f"{kind}.mkv")
    names = lambda report: {Path(path).stem for path in report.results}      # noqa: E731
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert names(Indexer(store, Counting()).sync([root])) == {"그대로", "크기", "색 정보"}
        assert Indexer(store, Counting()).sync([root]).results == {}                 # 새로 읽은 것은 살피지 않는다
        older(store)
        store.db.execute("UPDATE segments SET loc = loc + 3 WHERE kind = 'frame' AND loc > 10")
        store.commit()
        rows = "SELECT loc, loc_end, vec FROM segments JOIN files ON files.id = file WHERE segments.kind = 'frame' AND path LIKE ? ORDER BY loc"
        plain = store.db.execute(rows, ("%그대로.mkv",)).fetchall()

        # 지금 살필 수 없으면 읽은 내용도 적힌 것도 그대로 두고 다음에 본다
        rest = "SELECT path, state, detail FROM files"
        before = store.db.execute(rest).fetchall(), store.db.execute("SELECT * FROM segments").fetchall()
        with monkeypatch.context() as away:
            away.setattr(media, "usable", lambda: False)
            assert Indexer(store, Counting()).sync([root]).results == {}
        with monkeypatch.context() as broken:
            broken.setattr(media, "changes_midway", lambda *_: (_ for _ in ()).throw(media.ExtractError("busy")))
            assert Indexer(store, Counting()).sync([root]).results == {}
        assert before == (store.db.execute(rest).fetchall(), store.db.execute("SELECT * FROM segments").fetchall())

        embedder, planned = Counting(), []
        report = Indexer(store, embedder).sync([root], on_plan=lambda count, _: planned.append(count))
        assert names(report) == {"크기", "색 정보"} and {Path(path).stem for path, *_ in report.plan} == {"크기", "색 정보"}
        assert store.db.execute(rows, ("%그대로.mkv",)).fetchall() == plain           # 바뀌지 않는 영상은 그대로다
        assert all(loc < 40 for loc, *_ in store.db.execute(rows, ("%크기.mkv",)))
        assert Indexer(store, Counting()).sync([root]).results == {}                 # 한 번뿐이다


@requires_ffmpeg
def test_a_video_that_cannot_be_read_again_keeps_what_was_read(tmp_path, monkeypatch):
    root = tmp_path / "files"
    root.mkdir()
    os.replace(film(tmp_path, "크기")[0], root / "영상.mkv")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Counting()).sync([root])
        older(store)
        before = store.db.execute("SELECT kind, loc, loc_end, vec FROM segments").fetchall()
        monkeypatch.setattr(media, "keyframes", lambda *_, **__: (_ for _ in ()).throw(media.ExtractError("broken")))
        for _ in range(indexer.REREADS):
            report = Indexer(store, Counting()).sync([root])
            assert list(report.results.values()) == ["done: kept previous index (broken)"]
            assert store.db.execute("SELECT kind, loc, loc_end, vec FROM segments").fetchall() == before
        assert Indexer(store, Counting()).sync([root]).results == {}                 # 끝없이 되풀이하지 않는다


# ffmpeg 없이: 가짜 프로그램으로


def probed(duration: float, pictures=(), frames=(), audio: bool = False, sounds=()) -> str:
    """가짜 ffprobe. `pictures`, `sounds`: 그림과 소리가 든 때. `frames`: 키프레임마다 (때, 그 나머지 칸)."""
    shape = "index=0\ncodec_type=video\nwidth=1280\nheight=720\nDISPOSITION:default=1\nDISPOSITION:attached_pic=0\n" + \
        ("index=1\ncodec_type=audio\nDISPOSITION:default=1\nDISPOSITION:attached_pic=0\n" if audio else "") + f"duration={duration}"
    packets = ["\n".join(f"packet,{n},{at},{at},100,K__" for at in times) for n, times in enumerate((pictures, sounds))]
    shots = "\n".join(f"frame,{at},{rest}" for at, rest in frames)
    return (f"import sys\nwhat = ' '.join(sys.argv)\nlast = '\\nformat,matroska,0.0'\n"
            f"if 'packet=' in what: print({packets}[what.split('-select_streams ')[1][0] == 'a'] + last)\n"
            f"elif 'frame=' in what: print({shots!r} + last)\nelse: print({shape!r})\n")


PICTURES = ("import sys\nfrom PIL import Image\n"
            "for name, number in {}:\n"
            "    target = next(a for a in sys.argv if name in a and a.endswith('.jpg') and a.rsplit(chr(92), 1)[-1].startswith(name))\n"
            "    Image.effect_noise((64, 48), 90).convert('RGB').save(target % number)\n")


def test_the_time_comes_from_ffmpeg_and_not_from_counting(tools, tmp_path):  # noqa: F811
    """그림이 빠지거나(3, 4번째 칸) 늦게 시작해도 나머지의 시각은 그대로다."""
    tools["ffprobe"] = probed(60, pictures=[35.0])
    tools["ffmpeg"] = PICTURES.format([("frame-", slot) for slot in (2, 5, 6, 11)])
    frames, *_ = media.keyframes("x.mp4", tmp_path)
    assert [(piece.start, piece.end) for piece in frames] == [(6.5, 15.5), (15.5, 18.5), (18.5, 33.5), (33.5, 60.0)]
    args = next(tool.args for tool in tools["started"] if "-reinit_filter" in tool.args)
    assert args[args.index("-reinit_filter") + 1] == "0" and args.index("-reinit_filter") < args.index("-i")      # 필터를 다시 시작하지 않는다
    assert args.count("-frame_pts") == 2 and args.count("-fps_mode") == args.count("passthrough") == 3       # 장면, 끝의 것, 어디까지 풀었는지


def test_pictures_after_the_written_length_keep_their_time(tools, tmp_path):  # noqa: F811
    """길이가 짧게 적힌 영상. 적힌 끝에서 받은 그림은 끝이 아니다."""
    tools["ffprobe"] = "print('codec_type=video'); print('duration=10')"
    tools["ffmpeg"] = PICTURES.format([("frame-", 0), ("frame-", 9), ("end-", 14)])
    frames, duration, _ = media.keyframes("x.mp4", tmp_path)
    assert [(piece.start, piece.end) for piece in frames] == [(0.5, 27.5), (27.5, 29.0)] and duration == 29.0
    assert not list(tmp_path.glob("end-*"))


def test_a_capture_is_compared_at_the_time_ffmpeg_tells(tools):  # noqa: F811
    tools["ffmpeg"] = ("import sys\nfor at in (-2.5, 4.25, 31.0):\n"
                       "    sys.stderr.write(f'{at}\\n'); sys.stderr.flush()\n"
                       "    sys.stdout.buffer.write(b'P6\\n8 5\\n255\\n' + bytes(120)); sys.stdout.flush()\n")
    assert [at for at, *_ in media.scan("x.mp4", 10.0, 60.0, 2.0, 8, True)] == [7.5, 14.25, 41.0]
    assert [at for at, *_ in media.scan("x.mp4", 0.0, 60.0, 2.0, 8, True)][0] == 0.0


@pytest.mark.parametrize("lines, changes", [
    (["1280,720,yuv420p,tv,bt709"] * 3, False), (["1280,720,yuv420p,tv,bt709", "1280,720,yuv420p,tv,bt709,"], False),
    (["1280,720,yuv420p,tv,bt709", "1280,720,yuv420p,tv,smpte170m"], True), (["1280,720,yuv420p,tv,bt709", "640,360,yuv420p,tv,bt709"], True)])
def test_a_change_midway_is_seen_without_reading_to_the_end(tools, lines, changes):  # noqa: F811
    tools["ffprobe"] = probed(60, frames=list(enumerate(lines)))
    if changes:
        tools["ffprobe"] = tools["ffprobe"].replace("+ last)\nelse", ", flush=True), __import__('time').sleep(60)\nelse")
    assert media.changes_midway("x.mp4") is changes


@pytest.mark.parametrize("begins, late", [(0.0, False), (0.9, False), (4.0, True)])
def test_pictures_that_begin_late_are_found(tools, begins, late):  # noqa: F811
    """그림이 늦게 시작하면 전에는 첫 장면부터 당겨 적었다."""
    tools["ffprobe"] = probed(60, frames=[(begins, "1280,720,yuv420p,tv,bt709")])
    assert media.changes_midway("x.mp4") is late


@pytest.mark.parametrize("answer", ["", "print('frame,0.0,1280,720,yuv420p,tv,bt709')", "print('format,matroska,0.0')",
                                    "print('frame,0.0,1280,720,yuv420p,tv,bt709\\nformat,matroska,0.0'); sys.exit(1)"])
def test_an_unfinished_check_is_not_an_answer(tools, answer):  # noqa: F811
    """끝까지 살피지 못한 것을 바뀌지 않는 영상으로 보지 않는다."""
    tools["ffprobe"] = f"import sys\nif 'frame=' in ' '.join(sys.argv):\n    {answer or 'pass'}\nelse:\n    print('index=0\\ncodec_type=video\\nduration=60')"
    with pytest.raises(media.ExtractError):
        media.changes_midway("x.mp4")


def test_videos_that_gave_no_scene_because_they_kept_changing_are_read_once_more(tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer.check_versions(store)
        for name, detail in (("바뀌는 것.mkv", "ffmpeg failed (4294967274) on video frames"), ("깨진 것.mkv", "unreadable media: x")):
            store.finish(store.upsert_file(str(tmp_path / name), "video", 1, 1.0, 1, 1), "failed", detail)
        old = {name: version for name, version in json.loads(store.meta("components")).items() if name != "video.steady"}
        store.set_meta("components", json.dumps(old))
        store.commit()
        assert indexer.check_versions(store).requeued == 1
        assert indexer.check_versions(store).requeued == 0
        states = {Path(path).name: state for path, state in store.db.execute("SELECT path, state FROM files")}
        assert states == {"바뀌는 것.mkv": "pending", "깨진 것.mkv": "failed"}


def test_the_mark_of_a_checked_video_stays_with_its_scenes(tmp_path):
    """두 번 든 파일을 합칠 때 장면을 가져온 쪽의 표시를 쓴다."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        ids = []
        for number, (scenes, more) in enumerate(((1, {}), (3, {"timed": "1"}))):
            file = store.upsert_file(str(tmp_path / f"{number}.mp4"), "video", 1, 1.0, 1, 1)
            for n in range(scenes):
                store.add_segment(file, "frame", "image", n * 3.0, vector=Counting().embed_image(""), loc_end=n * 3.0 + 3)
            store.finish(file, "done", info={"duration": "9.0", "frames": str(scenes), **more})
            ids.append(file)
        assert store.info(store.join(ids, str(tmp_path / "1.mp4")))["timed"] == "1"


def test_the_mark_comes_with_the_scenes_even_when_the_other_row_is_kept(tmp_path):
    """소리를 더 많이 읽은 행이 대표로 남고 장면만 다른 행에서 오는 때: 장면을 살폈다는 표시와 그 그림의 비율도 장면을 따라온다."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        ids = []
        for number, (scenes, sounds, more) in enumerate(((1, 9, {}), (4, 1, {"timed": "1", "canvas": "512x288"}))):
            file = store.upsert_file(str(tmp_path / f"{number}.mp4"), "video", 1, 1.0, 1, 1)
            for kind, count in (("frame", scenes), ("audio", sounds)):
                for n in range(count):
                    store.add_segment(file, kind, kind, loc=n * 3.0, vector=Counting().embed_image(""), loc_end=n * 3.0 + 3)
            store.finish(file, "done", info={"duration": "30.0", "frames": str(scenes), "sound_windows": str(sounds), **more})
            ids.append(file)
        kept = store.join(ids, str(tmp_path / "0.mp4"))
        info = store.info(kept)
        assert kept == ids[0] and (info["frames"], info["sound_windows"]) == ("4", "9")
        assert info["timed"] == "1" and info["canvas"] == "512x288"


@requires_ffmpeg
def test_a_turned_picture_is_not_squashed(tmp_path):
    """가로로 시작해 세로로 바뀌는 영상: 세로 그림은 눌리지 않고 검은 여백 안에 들어간다. 캡처로 찾을 때도 같은 그림을 본다."""
    path, _ = film(tmp_path, "방향")
    (tmp_path / "장면").mkdir()
    frames, duration, _ = media.keyframes(str(path), tmp_path / "장면")
    assert {piece.canvas for piece in frames} == {"1024x576"} and not [*(tmp_path / "장면").glob("*whole-*")]

    def shape(picture: Image.Image) -> float:
        left, top, right, bottom = picture.convert("L").point(lambda light: 255 * (light > 16)).getbbox()
        return (right - left) / (bottom - top)

    for piece in frames:
        turned = int(stamp(Image.open(piece.path)) // 10) % 2
        assert shape(Image.open(piece.path)) == pytest.approx(9 / 16 if turned else 16 / 9, rel=.05), piece.start
    for canvas, tall in (("1024x576", 9 / 16), (None, 16 / 9)):
        found = {int(at // 10): shape(Image.fromarray(gray)) for at, gray, _ in media.scan(str(path), 0.0, duration, 2.0, 320, False, canvas=canvas)}
        assert found[1] == pytest.approx(tall, rel=.05) and found[2] == pytest.approx(16 / 9, rel=.05)


@requires_ffmpeg
def test_the_checked_track_is_the_one_that_is_read(tmp_path):
    """영상 트랙이 둘이면 ffmpeg는 크거나 기본으로 표시된 것을 읽는다. 전에는 첫 트랙만 살폈다."""
    (tmp_path / "a").mkdir()
    changing, _ = film(tmp_path / "a", "크기")
    still = part(tmp_path / "still.mkv", 0, every(0, 40), 40, (160, 90))
    for name, order, default, changes in (("first", (still, changing), 1, True), ("swapped", (changing, still), 1, False), ("large", (still, changing), None, True)):
        marks = ["-disposition:v:0", "0", "-disposition:v:1", "0"] if default is None else ["-disposition:v:0", "0", f"-disposition:v:{default}", "default"]
        path = tmp_path / f"{name}.mkv"
        ffmpeg("-i", order[0], "-i", order[1], "-map", "0", "-map", "1", "-c", "copy", *marks, path)
        assert media.changes_midway(str(path)) is changes, name
        (tmp_path / name).mkdir()
        frames, *_ = media.keyframes(str(path), tmp_path / name)
        assert all(abs(stamp(Image.open(piece.path)) - shown_at(Moment(piece.start, piece.end, "frame"), 40.0)) <= .3 for piece in frames), name


@requires_ffmpeg
def test_old_videos_whose_pictures_begin_late_are_found(tmp_path):
    """그림이 4초 늦게 시작하는 영상은 전에 첫 장면부터 당겨 적었다. 앞을 잘라 낸 보통 영상은 첫 키프레임이 늦어도 다시 읽지 않는다."""
    plain = part(tmp_path / "plain.mp4", 0, every(0, 30), 30, SMALL, "-c:v", "mpeg4", "-g", "100", "-q:v", "3", "-r", "10", "-pix_fmt", "yuv420p")
    ffmpeg("-itsoffset", 4, "-i", plain, "-f", "lavfi", "-i", "sine=440:d=36", "-c:v", "copy", tmp_path / "late.mkv")
    ffmpeg("-ss", 3, "-i", plain, "-c", "copy", tmp_path / "cut.mp4")
    assert [media.changes_midway(str(tmp_path / name)) for name in ("plain.mp4", "late.mkv", "cut.mp4")] == [False, True, False]


@requires_ffmpeg
@pytest.mark.parametrize("keys_only", [True, False])
def test_a_capture_is_looked_for_around_a_lone_late_picture(tmp_path, keys_only):
    """소리만 나오다가 그림이 한 장 나오는 파일: 그림이 없는 곳은 비어 있을 뿐이고, 그림 바로 앞부터 보아도 그 그림이 나온다."""
    one = part(tmp_path / "one.mp4", 0, [0.0], .04, SMALL, "-c:v", "mpeg4", "-q:v", "3", "-r", "25", "-pix_fmt", "yuv420p")
    ffmpeg("-itsoffset", 7.2, "-i", one, "-f", "lavfi", "-i", "sine=440:d=40", "-c:v", "copy", tmp_path / "late.mkv")
    found = {at: [round(seen, 1) for seen, *_ in media.scan(str(tmp_path / "late.mkv"), at, 1.0, .5, 320, keys_only)] for at in (0.0, 2.0, 6.7, 7.0)}
    assert found == {0.0: [], 2.0: [], 6.7: [7.2], 7.0: [7.2]}


@requires_ffmpeg
def test_an_old_avi_shows_the_same_picture_everywhere(tmp_path):
    """시각이 적히지 않은 AVI: 색인한 장면, 목록의 작은 그림, 캡처로 찾기가 같은 때에 같은 그림을 본다. 전에는 옮겨 간 자리마다 달랐다."""
    whole = part(tmp_path / "whole.mp4", 0, every(0, 24), 24, SMALL, "-c:v", "mpeg4", "-bf", "2", "-q:v", "3", "-r", "5", "-pix_fmt", "yuv420p")
    ffmpeg("-i", whole, "-c", "copy", tmp_path / "old.avi")
    path = str(tmp_path / "old.avi")
    still = lambda at: stamp(drawn(loading.video_still(path, at, QSize(320, 180), lambda: False)))      # noqa: E731
    frames, duration, _ = media.keyframes(path, tmp_path)
    for piece in frames:
        second = shown_at(Moment(piece.start, piece.end, "frame"), duration)
        scene, small = stamp(Image.open(piece.path)), still(second)
        assert abs(scene - small) <= .21 and second - .25 <= small <= second, (second, scene, small)      # 한 그림(0.2초) 안
    assert [still(at) for at in (3.1, 9.1, 15.1)] == [3.0, 9.0, 15.0]
    for start in (0.0, 7.0, 13.0):
        for keys_only in (False, True):
            for at, gray, _ in media.scan(path, start, duration - start, 2.0, 320, keys_only):
                assert abs(stamp(Image.fromarray(gray)) - at) <= .21, (start, at)


def test_a_capture_is_looked_for_in_the_shape_the_scenes_were_kept_in(monkeypatch):
    asked = []
    monkeypatch.setattr(captures.media, "scan", lambda *args: asked.append(args[7:]) or iter(()))
    for info in ({}, {"canvas": "512x288"}):
        finder, file = SimpleNamespace(should_stop=None), captures._File(1, "x.mp4", "video", info)
        assert not list(captures.Finder._frames(finder, file, 0.0, 9.0, 2.0, True))
    assert asked == [(), ("512x288",)]
