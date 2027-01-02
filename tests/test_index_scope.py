"""색인은 지금 고른 범위의, 색인이 아는 그대로인 파일만 열고 엔진에 보낸다. 엔진이 끊겨 확인하거나 다시 읽을 때도 같다 (가짜 엔진)."""

import itertools
import os
import subprocess
from pathlib import Path

import pytest

from noseout import engine, extractors, indexer, media, ocr, scope, services
from noseout.indexer import Chosen, Indexer
from noseout.store import IndexStore
from test_code_search import git
from test_engine_loss import LONG, Lab, LabEngine, index
from test_index_isolation import states
from test_review_fixes import FakeEmbedder, wrap, write_text_pdf

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 경로와 정션을 쓴다")
KINDS = {"text": ".txt", "image": ".jpg", "pdf-text": ".pdf", "pdf-page": ".pdf", "recording": ".wav", "video": ".mp4", "code": ".py"}


def write(path: Path, kind: str, size=(400, 300)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    word = path.stem
    if kind == "image":
        from PIL import Image

        Image.effect_noise(size, 90).convert("RGB").save(path)
    elif kind.startswith("pdf"):
        words = f"{word} maintenance report. " * (20 if kind == "pdf-text" else 1)      # 글이 적은 쪽은 그림으로 읽는다
        write_text_pdf(path, [wrap(words)], word)
    elif kind == "code":
        path.write_text(f"def {word}():\n    return '{word} total'\n" * 8, encoding="utf-8")
    else:
        path.write_text(f"{word} maintenance report. " * 9, encoding="utf-8")
    return path


@pytest.fixture
def touched(monkeypatch):
    """색인이 연 파일과 엔진에 보낸 글. 'BAD'가 든 것을 보내면 엔진이 끊긴다."""
    log: list[str] = []

    def opened(module, name, answer=None):
        real = getattr(module, name)

        def call(source, *args, **options):
            log.append(Path(getattr(source, "path", None) or extractors.name_of(source)).name)
            return answer(source, *args, **options) if answer else real(source, *args, **options)
        monkeypatch.setattr(module, name, call)

    def windows(source, folder, duration, should_stop=None, before=None):
        out = folder / f"{Path(source.path).stem}.wav"
        out.write_bytes(b"x")
        yield media.Piece(str(out), 0.0, 30.0)

    opened(extractors, "pdf_pages")
    opened(extractors, "read_text")
    opened(media, "probe", lambda path, should_stop=None: (30.0, True, False))
    opened(media, "audio_windows", windows)
    opened(media, "keyframes", lambda path, folder, should_stop=None, **_: ([], 30.0, True))
    monkeypatch.setattr(ocr, "text_of_image", lambda path: "")
    monkeypatch.setattr(LabEngine, "embed_audio", lambda self, path: self._take("audio", Path(path).name)
                        or FakeEmbedder.embed_texts(self, ["x"])[0], raising=False)
    return log


def engine_lab(log: list[str]) -> Lab:
    def kills(part, content):
        if content.startswith(("control", "The quarterly report")):       # engine.control의 평범한 입력
            return False
        log.append(content)
        bad = next(line for line in reversed(log) if "BAD" in line or "ORANGE" in line or "LEMON" in line)
        return "BAD" in bad                      # PDF 쪽 그림은 이름이 모두 같아 방금 연 파일로 가린다
    return Lab(kills)


def info(store, name: str = "BAD") -> dict:
    return store.info(store.db.execute("SELECT id FROM files WHERE path LIKE ?", (f"%{name}%",)).fetchone()[0])


def chosen_folder(tmp_path, kind) -> Path:
    root = tmp_path / "chosen"
    root.mkdir()
    if kind == "code" and git("init", "-q", cwd=tmp_path).returncode != 0:      # 임시 폴더가 이 저장소의 git 무시 목록에 든다
        pytest.skip("git init failed")
    return root


# 엔진이 끊겼을 때 보내는 것: 그 파일과 앱의 시험 자료뿐


@pytest.mark.parametrize("kind", KINDS)
def test_no_other_file_is_opened_or_sent_when_the_engine_is_lost(tmp_path, touched, kind):
    root, suffix = chosen_folder(tmp_path, kind), KINDS[kind]
    for name in ("ORANGE", "LEMON"):
        write(root / f"{name}{suffix}", kind)
    assert set(index(tmp_path, root, Lab(), code=kind == "code")[1].values()) == {"done"}
    bad = write(root / f"BAD{suffix}", kind)
    for _ in range(4):
        del touched[:]
        lab = engine_lab(touched)
        found = index(tmp_path, root, lab, code=kind == "code")[1]
        assert found == {f"ORANGE{suffix}": "done", f"LEMON{suffix}": "done", bad.name: "failed"}
        assert touched and not [line for line in touched if "ORANGE" in line or "LEMON" in line]


def test_samples_are_as_large_as_anything_the_app_sends(tmp_path):
    """시험 자료가 진짜 입력보다 작으면 큰 입력에서만 멈추는 엔진을 멀쩡하다고 보게 된다."""
    import wave

    from PIL import Image

    sent = {}

    class Engine:
        def embed_texts(self, texts):
            sent["text"] = texts

        def embed_image(self, path, budget):
            with Image.open(path) as image:
                sent["image"] = (image.width // 48) * (image.height // 48), budget

        def embed_audio(self, path):
            with wave.open(path) as sound:
                sent["audio"] = sound.getnframes() / sound.getframerate()

    for part in ("text", "image", "audio"):
        engine.control(Engine(), part, tmp_path)
    assert len(sent["text"][0].split()) > engine.MAX_TOKENS
    most = max(indexer.PHOTO_BUDGET, indexer.SCREENSHOT_BUDGET, indexer.PAGE_BUDGET, indexer.FRAME_BUDGET)
    assert sent["image"] == (most, most)
    assert sent["audio"] == engine.AUDIO_SECONDS >= media.AUDIO_WINDOW


# 엔진이 끊긴 사이 파일이 달라졌을 때


def replace(path: Path, kind: str, change: str) -> None:
    if change == "deleted":
        path.unlink()
    elif change == "changed":
        write(path, kind, (640, 360))
        os.utime(path, (1.6e9, 1.6e9))
    else:                                            # 폴더가 다른 곳을 가리키는 정션으로 바뀐다
        write(path.parents[2] / "elsewhere" / path.name, kind, (640, 360))
        path.parent.rename(path.parents[2] / "moved")
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(path.parent), str(path.parents[2] / "elsewhere")], capture_output=True)
        assert made.returncode == 0


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("change", ["deleted", "changed", "junction"])
def test_file_that_changed_while_the_engine_restarts_waits_for_the_next_run(tmp_path, touched, kind, change):
    """읽던 파일에서 엔진이 끊기고 새로 뜨는 사이 그 파일이 달라진다: 옛 파일의 기록에 적지 않고, 다음 색인이 지금 모습대로 맞춘다."""
    root, code = chosen_folder(tmp_path, kind), kind == "code"
    bad = write(root / "sub" / f"BAD{KINDS[kind]}", kind)
    lab, seen = engine_lab(touched), []

    def launch():
        if lab.engines and not seen:
            lab.kills = lambda part, content: False                     # 엔진은 곧바로 멀쩡해졌다
            replace(bad, kind, change)
            seen.append(len(touched))
        return lab()

    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, launch, code=code).sync([root])
        assert len(seen) == 1 and len(touched) == seen[0]              # 그 뒤로 열지도 보내지도 않았다
        assert report.results[str(bad)].startswith("retry later") and states(store) == {bad.name: "pending"}
        assert store.db.execute("SELECT count(*) FROM segments WHERE kind != 'name'").fetchone()[0] == 0
        Indexer(store, Lab(), code=code).sync([root])
        if change != "changed":
            assert states(store) == {}
            return
        assert states(store) == {bad.name: "done"}
        now = bad.stat()
        assert store.db.execute("SELECT size, mtime FROM files").fetchone() == (now.st_size, now.st_mtime)
        if kind == "image":
            assert info(store)["width"] == "640"


def test_long_file_that_changed_during_a_later_step_is_read_from_the_start(tmp_path, touched):
    def parts(word: str) -> str:
        return "\n\n".join(f"{word} part {n}. {LONG * 4}" for n in range(indexer.DOC_STEP + 20))

    root = chosen_folder(tmp_path, "text")
    file = root / "long.txt"
    file.write_text(parts("old"), encoding="utf-8")
    lab = Lab()
    lab.kills = lambda part, content: f"old part {indexer.DOC_STEP + 5}." in content and len(lab.engines) == 1

    def launch():
        if lab.engines:
            file.write_text(parts("new"), encoding="utf-8")
            os.utime(file, (1.6e9, 1.6e9))
        return lab()

    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, launch).sync([root])
        assert states(store) == {"long.txt": "partial"}
        Indexer(store, Lab()).sync([root])
        assert states(store) == {"long.txt": "done"}
        words = {text.split()[0] for (text,) in store.db.execute("SELECT excerpt FROM segments WHERE kind = 'chunk'") if " part " in text[:20]}
        assert words == {"new"}


# 색인하는 사이 범위를 바꿨을 때


@pytest.mark.parametrize("kind", ["text", "image"])
@pytest.mark.parametrize("change", ["excluded", "dropped"])
def test_scope_changed_while_indexing_is_followed_at_once(tmp_path, touched, monkeypatch, kind, change):
    """BAD에서 엔진이 끊긴 순간 사용자가 폴더를 제외하거나 뺀다: 이미 읽은 파일은 다시 열지 않고, 아직 읽지 않은 파일도 읽지 않는다."""
    suffix, root, other = KINDS[kind], tmp_path / "chosen", tmp_path / "other"
    write(other / f"ORANGE{suffix}", kind)
    write(root / f"BAD{suffix}", kind)
    write(other / f"LEMON{suffix}", kind)
    folders, order = [str(root), str(other)], {f"ORANGE{suffix}": 0, f"BAD{suffix}": 1, f"LEMON{suffix}": 2}
    sizes, changed, done = {}, [], []
    for path in (*root.iterdir(), *other.iterdir()):          # 읽는 차례를 고정한다
        os.utime(path, (1.7e9 + order[path.name], 1.7e9 + order[path.name]))
        sizes[path.stat().st_mtime] = order[path.name]
    monkeypatch.setattr(indexer, "priority", lambda kind, size, mtime, now: sizes[mtime])
    lab = engine_lab(touched)
    kills = lab.kills
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    service.set_scope(folders, [], [], [])
    service.finished.connect(done.append)

    def lose(part, content):
        dead = kills(part, content)
        if dead:
            service.set_scope([str(root)] if change == "dropped" else folders,
                              [str(other)] if change == "excluded" else [], [], [])
            changed.append(len(touched))
        return dead

    lab.kills = lose
    service.run(folders)
    assert done and changed
    assert not [line for line in touched[changed[0]:] if "ORANGE" in line or "LEMON" in line]
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert states(store) == {f"ORANGE{suffix}": "done", f"BAD{suffix}": "failed", f"LEMON{suffix}": "pending"}
        assert info(store)["tries"] == 1


@pytest.mark.parametrize("kind", ["text", "image", "pdf-page"])
def test_file_left_out_while_the_engine_restarts_is_not_read_again(tmp_path, touched, kind):
    """읽던 파일에서 엔진이 끊긴 순간 그 파일을 제외한다: 확인하려고 한 번 더 읽지 않는다."""
    bad = write(tmp_path / "chosen" / "out" / f"BAD{KINDS[kind]}", kind)
    folders, lab, seen, done = [str(tmp_path / "chosen")], engine_lab(touched), [], []
    kills = lab.kills
    service = services.IndexService(tmp_path / "index.sqlite", embedder_factory=lab)
    service.set_scope(folders, [], [], [])
    service.finished.connect(done.append)

    def lose(part, content):
        dead = kills(part, content)
        if dead:
            service.set_scope(folders, [str(bad.parent)], [], [])
            seen.append(len(touched))
        return dead

    lab.kills = lose
    service.run(folders)
    assert done and len(seen) == 1 and len(touched) == seen[0]
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert states(store) == {bad.name: "pending"}


def test_chosen_scope_agrees_with_the_shared_rule():
    """남은 파일을 셀 때 빠르게 판정하려고 폴더를 미리 정리해 둔다. 화면과 검색이 쓰는 scope.allows와 늘 같아야 한다."""
    folders = ["C:\\", "C:\\Work", "c:\\work\\Sub\\", "C:\\문서"]
    paths = ["C:\\a.txt", "C:\\Work", "C:\\Work\\a.txt", "C:\\WORK\\sub\\b.txt", "C:\\Works\\c.txt", "C:\\문서\\x\\d.txt", "C:\\문서2\\e.txt", "E:\\h.txt",
             "C:\\Work\\Sub.\\i.txt", "C:\\Work\\sub.\\deep\\j.txt"]        # Sub와 'Sub.'이 함께 있으면 Windows는 둘을 같은 폴더로 열고, 이런 경로도 색인에 든다
    for count in range(4):
        for roots in itertools.combinations(folders, count):
            for out in [[], *([one] for one in folders), folders[1:3]]:
                chosen = Chosen(list(roots), out, ["e:\\H.txt"])
                for path in paths:
                    assert chosen.allows(path) == (path == "E:\\h.txt" or scope.allows(path, list(roots), out)), (roots, out, path)
