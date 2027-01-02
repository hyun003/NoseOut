"""멈춘 ffmpeg·ffprobe 끝내기, 중지, 느리지만 나아가는 영상 지키기, docx를 푼 크기 상한 (모델·ffmpeg 없이 가짜 프로그램으로)."""

import subprocess
import sys
import textwrap
import threading
import time
import zipfile
from pathlib import Path

import pytest

from noseout import extractors, media
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_index_isolation import states
from test_review_fixes import LONG, FakeEmbedder, folder_with
from test_speech_helper import alive, gone

HANG = "import time; time.sleep(60)"
PROBED = "print('codec_type=audio'); print('codec_type=video'); print('duration=9')"
SOUND = "import sys; sys.stderr.write('@0 144000\\n'); sys.stderr.flush(); sys.stdout.buffer.write(bytes([0, 40]) * 16000 * 9)"


@pytest.fixture
def tools(monkeypatch):
    """ffprobe·ffmpeg 자리에 Python 코드를 돌린다. 띄운 프로세스를 돌려준다."""
    code, started = {"ffprobe": PROBED, "ffmpeg": SOUND}, []
    real = subprocess.Popen

    def popen(args, **options):
        if args[0] not in code:
            return real(args, **options)
        started.append(real([sys.executable, "-c", code[args[0]], *args[1:]], **options))
        return started[-1]

    monkeypatch.setattr(media, "_tool", lambda name: name)
    monkeypatch.setattr(media, "_takes_open_files", lambda tool: True)
    monkeypatch.setattr(media.subprocess, "Popen", popen)
    code["started"] = started
    yield code
    assert all(p.poll() is not None for p in started), "끝나지 않은 프로그램이 남았다"


def jpegs(count: int, pause: float, tail: str = "") -> str:
    """장면을 `pause`초마다 하나씩 쓰는 가짜 ffmpeg."""
    return ("import sys, time\nfrom PIL import Image\n"
            f"for i in range({count}):\n    time.sleep({pause})\n"
            "    Image.effect_noise((64, 48), 90).convert('RGB').save(sys.argv[-1] % i)\n" + tail)


def test_hung_probe_ends(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "PROBE_SECONDS", 0.5)
    tools["ffprobe"] = HANG
    with pytest.raises(extractors.ExtractError, match="ffprobe made no progress"):
        media.probe("x.mp4")


def test_hung_sound_and_frames_end(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "STALL_SECONDS", 1.0)
    monkeypatch.setattr(media, "SLOWEST_DECODING", 0.0)
    tools["ffmpeg"] = SOUND + "; sys.stdout.flush(); " + HANG         # 조금 내보내다 멈춘다
    with pytest.raises(extractors.ExtractError, match="ffmpeg made no progress"):
        list(media.audio_windows("x.mp4", tmp_path, 9.0))
    tools["ffmpeg"] = jpegs(2, 0, HANG)
    with pytest.raises(extractors.ExtractError, match="ffmpeg made no progress"):
        media.keyframes("x.mp4", tmp_path)


def test_waiting_for_the_reader_is_not_a_hang(tools, tmp_path, monkeypatch):
    """길이를 모르는 파일은 이어서 푼다. 받은 쪽이 오래 걸려 ffmpeg가 기다리는 것은 멈춘 것이 아니다."""
    monkeypatch.setattr(media, "STALL_SECONDS", 0.6)
    monkeypatch.setattr(media, "SECTION", 1.0)
    monkeypatch.setattr(media, "_last_at", lambda *_: 7.9)         # 소리가 거기까지다
    tools["ffmpeg"] = "import sys; sys.stderr.write('@0 128000\\n'); sys.stderr.flush(); sys.stdout.buffer.write(bytes(32000 * 8))"
    seconds = 0
    for section in media.sound("x.mp4", 0.0):
        time.sleep(0.3)
        seconds += len(section) / media.SAMPLE_RATE
    assert seconds == 8


def test_slow_but_advancing_video_is_read_to_the_end(tools, tmp_path, monkeypatch):
    """전체로는 제한보다 오래 걸려도 장면이 계속 나오면 끊지 않는다."""
    monkeypatch.setattr(media, "STALL_SECONDS", 2.0)
    monkeypatch.setattr(media, "SLOWEST_DECODING", 0.0)
    tools["ffmpeg"] = jpegs(6, 0.6)
    started = time.monotonic()
    frames, _, _ = media.keyframes("x.mp4", tmp_path)
    assert len(frames) >= 2 and time.monotonic() - started > 3


def test_long_video_is_given_more_time_between_frames(tools, tmp_path, monkeypatch):
    """긴 영상은 장면 간격이 넓어 한 장이 나오기까지 더 오래 걸린다."""
    limits = []
    real = media._Tool.__init__

    def spy(self, args, limit, *rest, **options):
        if args[0] == "ffmpeg":
            limits.append(limit)
        real(self, args, limit, *rest, **options)

    monkeypatch.setattr(media._Tool, "__init__", spy)
    monkeypatch.setattr(media, "_last_at", lambda *_: None)        # 그림이 일찍 끝난 영상이다
    tools["ffmpeg"] = jpegs(1, 0)
    media.keyframes("x.mp4", tmp_path)
    tools["ffprobe"] = PROBED.replace("duration=9", "duration=36000")
    media.keyframes("x.mp4", tmp_path)
    assert limits == [360, 3600]


@pytest.mark.parametrize("which", ["probe", "sound", "frames"])
def test_stop_ends_the_tool_at_once(tools, tmp_path, which):
    tools["ffprobe" if which == "probe" else "ffmpeg"] = HANG
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    with pytest.raises(extractors.Stopped):
        {"probe": lambda: media.probe("x.mp4", stop.is_set),
         "sound": lambda: list(media.audio_windows("x.mp4", tmp_path, 9.0, should_stop=stop.is_set)),
         "frames": lambda: media.keyframes("x.mp4", tmp_path, should_stop=stop.is_set)}[which]()
    assert time.monotonic() - started < 10


def test_waking_from_sleep_is_not_a_hang(tools, tmp_path, monkeypatch):
    """절전 동안 시계가 몇 시간을 건너뛰어도 끊지 않는다."""
    real, jump = time.monotonic, [0.0]
    monkeypatch.setattr(media.time, "monotonic", lambda: real() + jump[0])
    threading.Timer(0.5, lambda: jump.__setitem__(0, 8 * 3600)).start()
    tools["ffprobe"] = "import time; time.sleep(1.5); " + PROBED
    assert media.probe("x.mp4") == (9.0, True, True)


def test_probe_reads_korean_messages(tools):
    tools["ffprobe"] = "import sys; sys.stderr.buffer.write('휴가 영상.mp4: Invalid data'.encode()); sys.exit(1)"
    with pytest.raises(extractors.ExtractError, match="unreadable media: 휴가 영상.mp4: Invalid data"):
        media.probe("x.mp4")


# 색인에서: 그 파일만 실패하거나, 중지하면 되돌려 다음에 이어 읽는다


def test_hung_video_fails_alone_and_is_not_read_again(tools, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "PROBE_SECONDS", 0.5)
    tools["ffprobe"] = HANG
    root = folder_with(tmp_path, {"a.mp4": "x", "b.txt": LONG, "c.txt": LONG})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"a.mp4": "failed", "b.txt": "done", "c.txt": "done"}
        assert Indexer(store, FakeEmbedder()).sync([root]).results == {}
        (root / "a.mp4").write_text("changed", encoding="utf-8")                      # 바뀌면 다시 읽는다
        assert list(Indexer(store, FakeEmbedder()).sync([root]).results.values()) == \
            ["failed: ffprobe made no progress for 0 s"]


def test_stop_during_a_video_leaves_it_for_next_time(tools, tmp_path):
    tools["ffmpeg"] = HANG
    root = folder_with(tmp_path, {"a.txt": LONG, "b.mp4": "x" * 5_000_000})
    stop = threading.Event()
    with IndexStore(tmp_path / "index.sqlite") as store:
        threading.Timer(1.0, stop.set).start()
        report = Indexer(store, FakeEmbedder()).sync([root], should_stop=stop.is_set)
        assert report.stopped and states(store) == {"a.txt": "done", "b.mp4": "pending"}
        assert not list(tmp_path.glob("noseout-video-*"))
        tools["ffmpeg"] = jpegs(3, 0)
        tools["ffprobe"] = PROBED.replace("print('codec_type=audio'); ", "")
        Indexer(store, FakeEmbedder()).sync([root])
        assert states(store)["b.mp4"] == "done"


# docx


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 작업 개체")
def test_tool_ends_when_the_app_is_killed(tmp_path):
    """앱이 정리할 틈 없이 죽어도, 오래 아무것도 쓰지 않는 ffmpeg가 남지 않는다."""
    pid = tmp_path / "pid"
    tool = f"import os, time; open({str(pid)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    app = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(Path(media.__file__).parents[1])!r})
        from noseout import media
        held = media._Tool([sys.executable, "-c", {tool!r}], 60, lambda: False)
        time.sleep(60)
    """)])
    try:
        until = time.monotonic() + 30
        while not (pid.exists() and pid.read_text()) and time.monotonic() < until:
            time.sleep(0.05)
        assert alive(int(pid.read_text()))
    finally:
        app.kill()
        app.wait()
    assert gone(tmp_path)


def packed(path, sizes: dict[str, int]):
    """정상 docx에 압축이 아주 잘 되는 부분을 더한다."""
    import docx

    document = docx.Document()
    document.add_paragraph(LONG)
    document.save(path)
    with zipfile.ZipFile(path, "a", zipfile.ZIP_DEFLATED) as archive:
        for name, size in sizes.items():
            with archive.open(name, "w", force_zip64=True) as part:
                for _ in range(size >> 20):
                    part.write(bytes(1 << 20))


@pytest.mark.parametrize("sizes, reason", [({"word/media/a.bmp": 5 << 20}, "docx is too big"),
                                           ({"word/extra.xml": 3 << 20}, "docx text is too big"),
                                           ({"word/media/a.xml": 3 << 20}, "docx text is too big"),
                                           ({"word/media/a.bmp": 3 << 20, "word/extra.xml": 1 << 20}, None)])
def test_docx_that_unpacks_too_big_is_refused_before_reading(tmp_path, monkeypatch, sizes, reason):
    import docx

    monkeypatch.setattr(extractors, "MAX_DOCX_BYTES", 5 << 20)
    monkeypatch.setattr(extractors, "MAX_DOCX_XML_BYTES", 2 << 20)
    packed(tmp_path / "a.docx", sizes)
    assert (tmp_path / "a.docx").stat().st_size < 100_000
    if reason is None:
        assert "maintenance" in extractors.read_text(str(tmp_path / "a.docx"))
        return
    monkeypatch.setattr(docx, "Document", lambda *_: pytest.fail("풀기 전에 거절해야 한다"))
    with pytest.raises(extractors.ExtractError, match=reason):
        extractors.read_text(str(tmp_path / "a.docx"))
