"""짧은 영상과 녹음 읽기, 영상의 장면 나누기, 전에 읽지 못한 것 다시 읽기 (모델 없이). ffmpeg가 없으면 건너뛴다."""

import json
import shutil
import subprocess
from collections import Counter

import numpy as np
import pytest
from PIL import Image, ImageDraw

from noseout import media
from noseout.engine import DIM
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_media import requires_ffmpeg

pytestmark = requires_ffmpeg


def ffmpeg(*args) -> None:
    subprocess.run([media.find("ffmpeg"), "-v", "error", "-y", *map(str, args)], check=True)


def clip(path, seconds: float, rate: float = 25, sound: bool = False, *more):
    """색 무늬가 움직이는 영상."""
    tone = ["-f", "lavfi", "-i", f"sine=440:d={seconds}"] if sound else []
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=320x180:r={rate}:d={seconds}", *tone, "-c:v", "mpeg4", "-q:v", "3", *more, path)
    return path


def read(path, folder) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(장면들, 소리 창들)의 시각."""
    frames, duration, has_audio = media.keyframes(str(path), folder)
    sound = [(round(p.start, 1), round(p.end, 1)) for p in media.audio_windows(str(path), folder, duration)] if has_audio else []
    assert all(0 <= p.start <= p.end <= duration + .01 for p in frames)
    return [(round(p.start, 1), round(p.end, 1)) for p in frames], sound


# 짧은 것


@pytest.mark.parametrize("sound", [False, True])
@pytest.mark.parametrize("seconds", [0.12, 0.5, 1.0, 1.48, 1.9])
def test_a_clip_shorter_than_two_seconds_gives_a_scene_and_its_sound(tmp_path, seconds, sound):
    scenes, windows = read(clip(tmp_path / "a.mp4", seconds, sound=sound), tmp_path)
    assert len(scenes) == 1
    assert bool(windows) == sound
    # 캡처로 찾을 때도 그 장면을 본다
    assert list(media.scan(str(tmp_path / "a.mp4"), 0.0, seconds, 2.0, 160, True))


def test_a_video_of_a_single_picture_gives_that_picture(tmp_path):
    scenes, _ = read(clip(tmp_path / "a.mp4", 0.04, sound=False), tmp_path)
    assert len(scenes) == 1


def test_a_cover_picture_over_a_long_sound_is_read_with_all_of_the_sound(tmp_path):
    """그림 한 장에 소리만 긴 영상."""
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=0.04", "-f", "lavfi", "-i", "sine=440:d=20", "-c:v", "mpeg4", tmp_path / "a.mp4")
    scenes, windows = read(tmp_path / "a.mp4", tmp_path)
    assert len(scenes) == 1 and windows == [(0.0, 20.0)]


@pytest.mark.parametrize("seconds", [1, 20])
def test_a_video_without_a_written_length_is_measured(tmp_path, seconds):
    """브라우저로 녹화한 영상에는 길이가 적혀 있지 않다."""
    clip(tmp_path / "a.mkv", seconds, 10, True, "-live", "1")
    assert media.probe(str(tmp_path / "a.mkv"))[0] == 0
    scenes, windows = read(tmp_path / "a.mkv", tmp_path)
    assert scenes and windows == [(0.0, float(seconds))]
    assert scenes[-1][1] == pytest.approx(seconds, abs=.3)


@pytest.mark.parametrize("pictures, tones", [(0.1, 5), (4, 20), (20, 4)])
def test_the_length_reaches_the_end_of_the_longer_of_picture_and_sound(tmp_path, pictures, tones):
    """길이가 적혀 있지 않고 그림과 소리의 길이가 다른 영상(정지 화면에 말만 이어지는 녹화)."""
    ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=320x180:r=10:d={pictures}", "-f", "lavfi", "-i", f"sine=440:d={tones}", "-c:v", "mpeg4", "-live", "1",
           tmp_path / "a.mkv")
    frames, duration, has_audio = media.keyframes(str(tmp_path / "a.mkv"), tmp_path)
    assert frames and has_audio and duration == pytest.approx(max(pictures, tones), abs=.3)
    assert list(media.audio_windows(str(tmp_path / "a.mkv"), tmp_path, duration))[-1].end == pytest.approx(tones, abs=.3)


def cover(path, *order, sound: bool = True):
    """내려받은 영상에 흔한, 큰 표지 그림이 따로 든 MP4. 진짜 영상은 8초다."""
    folder = path.parent
    Image.new("RGB", (1280, 720), "#335577").save(folder / "cover.png")
    clip(folder / "plain.mp4", 8, sound=True)
    maps = {"video": ["-map", "0:v"], "sound": ["-map", "0:a"] if sound else [], "cover": ["-map", "1"]}
    at = [name for name in order if name != "sound"].index("cover")
    ffmpeg("-i", folder / "plain.mp4", "-i", folder / "cover.png", *(part for name in order for part in maps[name]), "-c", "copy",
           f"-disposition:v:{at}", "attached_pic", path)
    for name in ("cover.png", "plain.mp4"):
        (folder / name).unlink()
    return path


@pytest.mark.parametrize("order", [("video", "sound", "cover"), ("cover", "video", "sound")])
def test_a_video_with_a_cover_picture_is_read_as_a_video(tmp_path, order):
    path = cover(tmp_path / "a.mp4", *order)
    assert media.probe(str(path)) == (pytest.approx(8, abs=.1), True, True)
    frames, *_ = media.keyframes(str(path), tmp_path)
    assert len(frames) >= 2
    for frame in frames:
        assert Image.open(frame.path).size == (1024, 576) and len(np.unique(media.look(tmp_path / frame.path)[1])) > 50      # 표지가 아니다
    assert all(picture.max() > picture.min() for _, picture, _ in media.scan(str(path), 0.0, 8.0, 2.0, 160, True))


def test_a_song_with_a_cover_picture_is_still_only_sound(tmp_path):
    Image.new("RGB", (640, 640), "#335577").save(tmp_path / "cover.png")
    ffmpeg("-f", "lavfi", "-i", "sine=440:d=3", "-i", tmp_path / "cover.png", "-map", "0", "-map", "1", "-c:v", "png", "-disposition:v", "attached_pic",
           tmp_path / "a.mp4")
    assert media.probe(str(tmp_path / "a.mp4"))[1:] == (True, False)


@pytest.mark.parametrize("name", ["a.mkv", "a.mp4"])
def test_a_slow_video_keeps_the_time_of_each_picture(tmp_path, name):
    """4초에 한 장인 영상: 그림마다 제 시각에 나온다."""
    for n in range(3):
        image = Image.new("L", (320, 180), "black")
        ImageDraw.Draw(image).rectangle([0, 0, 159, 179] if n % 2 else [160, 0, 319, 179], fill="white")
        image.save(tmp_path / f"{n}.png")
    ffmpeg("-framerate", "1/4", "-i", tmp_path / "%d.png", "-c:v", "mpeg4", "-q:v", "3", tmp_path / name)
    scenes, _ = read(tmp_path / name, tmp_path)
    assert len(scenes) == 3
    for (start, _), shown in zip(scenes, (0, 4, 8)):
        assert abs(start - shown) <= media.FRAME_INTERVAL / 2


def test_a_short_recording_is_read(tmp_path):
    media.write_wav((8000 * np.sin(np.arange(media.SAMPLE_RATE // 2) / 8)).astype(np.int16), tmp_path / "a.wav")
    assert [(p.start, p.end) for p in media.audio_windows(str(tmp_path / "a.wav"), tmp_path, 0.5)] == [(0.0, 0.5)]


# 전에 읽지 못한 것 다시 읽기


class Counting:
    def __init__(self):
        self.calls, self.rng = Counter(), np.random.default_rng(0)

    def _one(self, what):
        self.calls[what] += 1
        v = self.rng.normal(size=DIM).astype(np.float32)
        return v / np.linalg.norm(v)

    def embed_image(self, path, budget=280):
        return self._one("image")

    def embed_audio(self, path):
        return self._one("audio")

    def embed_texts(self, texts):
        return np.stack([self._one("text") for _ in texts])


def test_only_the_short_files_an_older_version_could_not_read_are_read_again(tmp_path):
    root = tmp_path / "files"
    root.mkdir()
    for name, seconds, sound in (("짧은 것.mp4", 1, False), ("짧은 소리.mp4", 1, True), ("소리만 놓친 것.mp4", 1.9, True), ("긴 것.mp4", 8, True),
                                 ("조용한 긴 것.mp4", 8, False)):
        clip(root / name, seconds, sound=sound)
    media.write_wav((8000 * np.sin(np.arange(media.SAMPLE_RATE) / 8)).astype(np.int16), root / "짧은 녹음.wav")
    (root / "깨진 것.mp4").write_bytes(b"not a video")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Counting()).sync([root])
        # 옛 버전이 만든 색인으로 바꾼다
        kept = {name: version for name, version in json.loads(store.meta("components")).items() if not name.endswith(".short")}
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'", (json.dumps(kept),))

        def old(name, state, detail, info=None):
            store.db.execute("UPDATE files SET state = ?, detail = ?, info = ? WHERE path LIKE ?", (state, detail, info, f"%{name}"))
        old("짧은 것.mp4", "failed", "ffmpeg failed (4294967274) on video frames")
        old("짧은 소리.mp4", "failed", "ffmpeg failed (234) on video frames")
        old("소리만 놓친 것.mp4", "done", None, '{"duration": "1.9", "frames": "1", "sound_windows": "0"}')
        old("짧은 녹음.wav", "skipped", "silent or shorter than 2 s")
        store.commit()
        embedder = Counting()
        report = Indexer(store, embedder).sync([root])
        again = {path.rsplit("\\", 1)[-1]: result for path, result in report.results.items()}
        assert set(again) == {"짧은 것.mp4", "짧은 소리.mp4", "소리만 놓친 것.mp4", "짧은 녹음.wav"}
        assert all(result.startswith("done") for result in again.values()), again
        assert embedder.calls == {"image": 3, "audio": 3}
        # 한 번뿐이다
        assert Indexer(store, embedder).sync([root]).results == {}


def test_videos_with_a_cover_that_ended_without_pictures_are_read_once_more(tmp_path):
    """표지 때문에 그림이 없는 것으로 본 영상. 소리가 있으면 소리만 읽고 끝났고, 없으면 건너뛰었다."""
    root = tmp_path / "files"
    root.mkdir()
    cover(root / "소리도.mp4", "video", "sound", "cover")
    cover(root / "그림만.mp4", "video", "cover", sound=False)
    clip(root / "보통.mp4", 8, sound=True)
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Counting()).sync([root])
        kept = {name: version for name, version in json.loads(store.meta("components")).items() if name != "video.cover"}
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'", (json.dumps(kept),))
        store.db.execute("""UPDATE files SET info = '{"duration": "8.0", "frames": "0", "sound_windows": "1"}' WHERE path LIKE '%소리도.mp4'""")
        store.db.execute("UPDATE files SET state = 'skipped', detail = 'no frames or sound', info = NULL WHERE path LIKE '%그림만.mp4'")
        store.db.execute("DELETE FROM segments WHERE kind = 'frame' AND file IN (SELECT id FROM files WHERE path NOT LIKE '%보통.mp4')")
        store.commit()
        report = Indexer(store, Counting()).sync([root])
        assert {path.rsplit("\\", 1)[-1] for path in report.results} == {"소리도.mp4", "그림만.mp4"}
        assert all(not result.startswith("done: 0 frames") and result.startswith("done") for result in report.results.values()), report.results
        assert Indexer(store, Counting()).sync([root]).results == {}


# 장면 나누기


def film(tmp_path, pictures: list[Image.Image], each: float = 3.0):
    folder = tmp_path / "shots"
    folder.mkdir()
    for n, picture in enumerate(pictures):
        picture.save(folder / f"{n}.png")
    ffmpeg("-framerate", f"1/{each:g}", "-i", folder / "%d.png", "-c:v", "mpeg4", "-q:v", "3", "-r", "5", "-g", "15", tmp_path / "a.mp4")
    return tmp_path / "a.mp4"


def lecture(page: int, face: int | None = None) -> Image.Image:
    """틀이 같은 슬라이드. `face`: 오른쪽 아래 강사 화면이 그만큼 움직였다."""
    rng = np.random.default_rng(page)
    image = Image.new("RGB", (960, 540), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, 960, 70], fill="#1F4E79")
    draw.text((30, 20), f"{page}. {rng.integers(10 ** 9)}", fill="white", font_size=34)
    for line in range(6):
        draw.text((50, 110 + 62 * line), "".join(rng.choice(list("abcdefghij  "), int(rng.integers(18, 34)))), fill="#222222", font_size=32)
    if face is not None:
        move = np.random.default_rng(1000 + face).integers(-28, 29, 2)
        draw.rectangle([740, 380, 959, 539], fill="#7A8890")
        draw.ellipse([800 + move[0], 410 + move[1], 900 + move[0], 530 + move[1]], fill="#E8C9A8")
    return image


def starts(tmp_path) -> list[int]:
    frames, *_ = media.keyframes(str(tmp_path / "a.mp4"), tmp_path)
    return [int(p.start) for p in frames]


def test_slides_with_the_same_layout_are_separate_scenes(tmp_path):
    """8×8 해시로는 모두 같은 그림이다."""
    pages = [1, 1, 2, 2, 2, 3, 3, 4, 4, 5, 5]
    path = film(tmp_path, [lecture(page) for page in pages])
    hashes = [media.look(tmp_path / "shots" / f"{n}.png")[0] for n in range(len(pages))]
    assert all((a ^ b).bit_count() <= media.HASH_BITS_SAME for a in hashes for b in hashes)
    assert path.exists() and starts(tmp_path) == [0, 6, 15, 21, 27]


@pytest.mark.parametrize("last", [1.5, 2.0, 3.0])
@pytest.mark.parametrize("before", [9, 12, 13.5, 14])
def test_a_slide_shown_only_at_the_very_end_is_a_scene(tmp_path, before, last):
    """마지막 몇 초에만 나온 같은 틀의 끝 쪽. 3초마다 보아서는 한 번 걸리거나 아예 걸리지 않는다."""
    film(tmp_path, [lecture(1)] * round(before * 2) + [lecture(2)] * round(last * 2), 0.5)
    frames, duration, _ = media.keyframes(str(tmp_path / "a.mp4"), tmp_path)
    assert len(frames) == 2 and before - 1.5 <= frames[1].start < duration == frames[1].end == pytest.approx(before + last, abs=.3)
    assert frames[0].end == frames[1].start
    last_page = media.look(tmp_path / "shots" / f"{round(before * 2)}.png")
    assert not media.new_scene(media.look(tmp_path / frames[1].path), last_page, [])
    assert not list(tmp_path.glob("end-*.jpg")) or frames[1].path.startswith(str(tmp_path / "end-"))


def test_a_black_end_or_a_moving_end_is_not_one_more_scene(tmp_path):
    """검게 끝나는 것과, 마지막까지 움직이는 영상."""
    black = [Image.new("RGB", (960, 540), "black")]
    film(tmp_path, [lecture(1)] * 18 + black * 3, 0.5)
    assert starts(tmp_path) == [0]
    shutil.rmtree(tmp_path / "shots")
    film(tmp_path, [lecture(1)] * 20 + black * 2, 0.5)       # 3초마다 보는 것에 검은 화면이 걸렸다. 그 앞의 화면이 한 번 더 들어가지 않는다
    assert starts(tmp_path) == [0, 9]
    shutil.rmtree(tmp_path / "shots")
    film(tmp_path, [lecture(1, face) for face in range(24)], 0.5)
    assert len(starts(tmp_path)) == 1


def test_a_moving_face_beside_the_slide_does_not_make_scenes(tmp_path):
    film(tmp_path, [lecture(page, face) for face, page in enumerate([1] * 8 + [2] * 8)])
    found = starts(tmp_path)
    assert 24 in found                                       # 슬라이드가 바뀐 때는 잡고
    assert len(found) <= 4                                   # 얼굴이 움직인 것은 세지 않는다 (3초마다면 16장면)


def test_compression_noise_is_not_a_new_scene():
    gray = np.full((180, 320), 120, np.int16)
    noisy = gray + np.random.default_rng(0).integers(-7, 8, gray.shape)
    assert not media.new_scene((0, noisy), (0, gray), [(0, gray)])
    # 칸 전체가 조금 밝아지거나 어두워진 것도 같은 그림이다. 압축은 칸 하나를 통째로 흔들기도 한다
    for shift in (1, 4, 8, -8):
        assert media._share_changed(gray + shift, gray) == 0 and not media.new_scene((0, gray + shift), (0, gray), [(0, gray)])
    assert media._share_changed(gray + 9, gray) == 1 and media.new_scene((0, gray + 9), (0, gray), [(0, gray + 9)])
