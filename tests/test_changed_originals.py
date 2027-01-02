"""확인한 파일과 실제로 읽는 파일이 다를 수 없다. 확인을 마친 뒤, 읽기 바로 앞에서 그 자리를 바꾸고 엔진이 무엇을 받았는지로 판정한다
(모델·ffmpeg 없이). 원래 파일은 ORANGE(어두운 그림, 작은 소리), 그 자리에 들어온 파일은 LEMON(밝은 그림, 큰 소리)이다."""

import io
import os
import subprocess
import sys
import wave
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pytest

from hangul_files import write_hwp, write_hwpx
from noseout import crawler, media, ocr, original, rules
from noseout.indexer import Indexer
from noseout.reading import ReadingNote
from noseout.store import IndexStore
from test_code_search import git
from test_review_fixes import FakeEmbedder, wrap, write_text_pdf

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 경로와 정션을 쓴다")
KINDS = {"text": ".txt", "docx": ".docx", "hwp": ".hwp", "hwpx": ".hwpx", "pdf": ".pdf", "image": ".png",
         "screenshot": ".png", "recording": ".wav", "video": ".mp4", "code": ".py"}
TOOL = """
import sys
args = sys.argv[1:]
source = args[args.index("-i") + 1] if "-i" in args else args[-1]
data = (sys.stdin.buffer if source == "fd:" else open(source, "rb")).read()
new = b"LEMON" in data
if "-show_entries" in args:
    print("codec_type=audio\\nduration=9" + ("\\ncodec_type=video" if b"video" in data else ""))
elif args[-1] == "-":
    sys.stderr.write("@0 144000\\n")       # 진짜처럼 소리의 자리를 먼저 알린다
    sys.stderr.flush()
    sys.stdout.buffer.write((b"\\x00\\x40" if new else b"\\x00\\x10") * 16000 * 9)
else:
    from PIL import Image
    Image.new("L", (64, 48), 220 if new else 40).save(args[-1] % 1)
"""


def write(path: Path, kind: str, word: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    words = f"{word} maintenance report. " * (20 if word == "ORANGE" else 31)
    if kind in ("image", "screenshot"):
        from PIL import Image

        Image.new("L", (400, 300) if word == "ORANGE" else (640, 360), 40 if word == "ORANGE" else 220).save(path)
    elif kind == "pdf":
        write_text_pdf(path, [wrap(words)], word)
    elif kind == "docx":
        import docx

        document = docx.Document()
        document.add_paragraph(words)
        document.save(path)
    elif kind in ("hwp", "hwpx"):
        (write_hwp if kind == "hwp" else write_hwpx)(path, [words])
    elif kind == "code":
        path.write_text(f"def {word}():\n    return '{word} total'\n" * (8 if word == "ORANGE" else 12), encoding="utf-8")
    else:
        path.write_text(f"{kind} {words}", encoding="utf-8")


class Engine(FakeEmbedder):
    """받은 것이 어느 파일의 내용인지 적는다."""

    def __init__(self):
        super().__init__()
        self.got: list[str] = []

    def embed_texts(self, texts):
        self.got += [word for text in texts for word in ("ORANGE", "LEMON") if word in text]
        return super().embed_texts(texts)

    def embed_image(self, picture, budget=280):
        from PIL import Image

        with Image.open(io.BytesIO(picture) if isinstance(picture, bytes) else picture) as image:
            self.got.append("LEMON" if np.asarray(image.convert("L")).mean() > 128 else "ORANGE")
        return self._unit()

    def embed_audio(self, path):
        with wave.open(path) as sound:
            self.got.append("LEMON" if np.frombuffer(sound.readframes(100), "<i2").max() > 8000 else "ORANGE")
        return self._unit()


def change(file: Path, kind: str, how: str) -> None:
    """그 자리에 다른 파일이 들어온다. 크기와 시각까지 달라지는 것도, 시각이 같은 것도 있다."""
    before = file.stat()
    if how == "junction":                            # 상위 폴더가 다른 폴더를 가리킨다
        elsewhere = file.parents[2] / "elsewhere"
        write(elsewhere / file.name, kind, "LEMON")
        file.parent.rename(file.parents[2] / "moved")
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(file.parent), str(elsewhere)], capture_output=True)
        assert made.returncode == 0
    elif how == "recreated":                         # 지우고 같은 이름으로 새로 만든다
        file.unlink()
        write(file, kind, "LEMON")
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    else:
        write(file, kind, "LEMON")


@pytest.fixture
def tools(monkeypatch):
    """ffprobe·ffmpeg 자리에서 도는 작은 프로그램. 받은 파일에 무엇이 적혔는지에 따라 다른 소리와 장면을 낸다."""
    real, started = subprocess.Popen, []

    def popen(args, **options):
        started.append(real([sys.executable, "-c", TOOL, *args[1:]] if args[0] in ("ffprobe", "ffmpeg") else args, **options))
        return started[-1]

    monkeypatch.setattr(media, "_tool", lambda name: name)
    monkeypatch.setattr(media, "_takes_open_files", lambda tool: True, raising=False)
    monkeypatch.setattr(media.subprocess, "Popen", popen)
    monkeypatch.setattr(ocr, "text_of_image", lambda source: "")
    yield
    left = [process for process in started if process.poll() is None]
    for process in left:
        process.kill()
    assert not left                 # 읽는 사이에 파일이 바뀌어 그만두어도 띄운 프로그램은 끝낸다


def check(store, engine, file: Path) -> None:
    """엔진이 받은 것은 모두 색인에 적힌 그 파일의 내용이다."""
    size, state = store.db.execute("SELECT size, state FROM files").fetchone()
    pieces = store.db.execute("SELECT count(*) FROM segments WHERE kind != 'name'").fetchone()[0]
    if state == "done":
        assert size == file.stat().st_size and not file.parent.is_junction() and engine.got and set(engine.got) == {"LEMON"}
    else:
        assert state == "pending" and not pieces and "LEMON" not in engine.got


@pytest.mark.parametrize("how", ["junction", "recreated", "saved"])
@pytest.mark.parametrize("kind", KINDS)
def test_what_is_read_is_what_was_checked(tmp_path, tools, kind, how):
    if kind == "code" and git("init", "-q", cwd=tmp_path).returncode != 0:
        pytest.skip("git init failed")
    root = tmp_path / "chosen"
    file = root / "sub" / (("Screenshot 1" if kind == "screenshot" else "plain") + KINDS[kind])
    write(file, kind, "ORANGE")
    changed = []

    class Note(ReadingNote):                         # 확인을 모두 마치고 '지금 읽는 파일'을 적은 바로 뒤
        def begin(self, *args):
            super().begin(*args)
            if not changed:
                changed.append(change(file, kind, how))

    engine = Engine()
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, engine, code=kind == "code", note=Note()).sync([root])
        assert changed and report.results[str(file)].startswith("retry later") and engine.got == []
        check(store, engine, file)
        Indexer(store, engine, code=kind == "code").sync([root])       # 다음 색인이 지금 모습대로 맞춘다
        if how == "junction":
            assert store.db.execute("SELECT count(*) FROM files").fetchone()[0] == 0 and engine.got == []
        else:
            check(store, engine, file)
            assert store.db.execute("SELECT state FROM files").fetchone() == ("done",)


@pytest.mark.parametrize("how", ["junction", "recreated", "saved"])
@pytest.mark.parametrize("kind", ["recording", "video"])
def test_recording_that_changes_between_two_looks_at_it(tmp_path, tools, monkeypatch, kind, how):
    """길이를 잰 뒤 소리를 풀기 전: 프로그램을 띄울 때마다 새로 확인한다."""
    file, changed, real = tmp_path / "chosen" / "sub" / f"plain{KINDS[kind]}", [], media._shape
    write(file, kind, "ORANGE")

    def probe(*args, **options):
        answer = real(*args, **options)
        if not changed:
            changed.append(change(file, kind, how))
        return answer

    monkeypatch.setattr(media, "_shape", probe)
    engine = Engine()
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, engine).sync([tmp_path / "chosen"])
        assert changed
        check(store, engine, file)


@pytest.mark.parametrize("kind", KINDS)
def test_file_saved_over_while_it_is_open_waits_for_the_next_index(tmp_path, tools, monkeypatch, kind):
    """열어서 확인한 바로 뒤, 같은 파일에 바로 덮어쓴다: 새 내용을 옛 크기·시각으로 다 읽었다고 적지 않는다."""
    if kind == "code" and git("init", "-q", cwd=tmp_path).returncode != 0:
        pytest.skip("git init failed")
    file = tmp_path / "chosen" / "sub" / (("Screenshot 1" if kind == "screenshot" else "plain") + KINDS[kind])
    write(file, kind, "ORANGE")
    changed, real = [], original.Original.open

    @contextmanager
    def opened(self):
        with real(self) as handle:
            if not changed:
                changed.append(write(file, kind, "LEMON"))
            yield handle

    monkeypatch.setattr(original.Original, "open", opened)
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, Engine(), code=kind == "code").sync([tmp_path / "chosen"])
        assert changed and report.results[str(file)].startswith("retry later") and [Path(left.path) for left in report.left] == [file]
        assert store.db.execute("SELECT state, (SELECT count(*) FROM segments WHERE kind != 'name') FROM files").fetchone() == ("pending", 0)
        engine = Engine()
        assert not Indexer(store, engine, code=kind == "code").sync([tmp_path / "chosen"]).left
        check(store, engine, file)
        assert store.db.execute("SELECT state FROM files").fetchone() == ("done",)


def test_log_that_keeps_growing_is_read_once_per_index(tmp_path):
    """읽을 때마다 뒤에 더 적히는 긴 글: 한 색인 안에서 처음부터 되풀이하지 않고 다음 색인에 맡긴다."""
    file = tmp_path / "chosen" / "app.log.txt"
    file.parent.mkdir()
    file.write_text("\n\n".join(f"{n}. " + "pumps and valves were checked on site. " * 50 for n in range(100)), encoding="utf-8")
    steps = []

    def grow(done, total, path, result):
        steps.append(result)
        if len(steps) < 20:
            with file.open("a", encoding="utf-8") as log:
                log.write("one more line of the log\n" * 40)

    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, FakeEmbedder()).sync([file.parent], progress=grow)
        assert [step.split(" of ")[0] for step in steps[:-1]] == ["partial: chunks 1-40"] and steps[-1].startswith("retry later") and report.left
        assert not Indexer(store, FakeEmbedder()).sync([file.parent]).left
        assert store.db.execute("SELECT state, detail, size FROM files").fetchone() == ("done", None, file.stat().st_size)


def test_looking_for_videos_named_ts_follows_the_same_rules(tmp_path, monkeypatch):
    """TypeScript인지 영상(MPEG-TS)인지 앞 600바이트로 가린다. 내용이 이 PC에 없는 파일(클라우드)은 열지 않고, 링크를 지나 다른 폴더의 파일을 읽지 않는다."""
    import ctypes

    root = tmp_path / "chosen"
    (root / "code").mkdir(parents=True)
    video = bytes([0x47] + [0] * 187) * 4
    for name in ("here.ts", "cloud.ts"):
        (root / "code" / name).write_bytes(video)
    assert ctypes.windll.kernel32.SetFileAttributesW(str(root / "code" / "cloud.ts"), 0x1000)          # FILE_ATTRIBUTE_OFFLINE
    looked, real = [], rules.is_mpeg_ts
    monkeypatch.setattr(rules, "is_mpeg_ts", lambda path: looked.append(Path(path).name) or real(path))
    found = crawler.crawl([root], code=True)
    assert looked == ["here.ts"] and not found.files and found.skipped == {str(root / "code" / "cloud.ts"): "cloud-only file"}
    assert not real(root / "code" / "cloud.ts") and real(root / "code" / "here.ts")
    subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "link"), str(root / "code")], capture_output=True, check=True)
    assert not real(root / "link" / "here.ts")
