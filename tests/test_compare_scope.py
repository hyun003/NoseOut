"""엔진이 멀쩡한지 견줘 보려고 전에 읽은 내용을 다시 보낼 때도, 지금 사용자가 고른 범위의 그대로인 파일만 열고 보낸다 (가짜 엔진)."""

import os
import subprocess
from pathlib import Path

import pytest

from noseout import extractors, indexer, media, ocr, services
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_code_search import git
from test_engine_loss import Lab, LabEngine
from test_index_isolation import states
from test_review_fixes import FakeEmbedder, wrap, write_text_pdf

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 경로와 정션을 쓴다")
KINDS = {"text": ".txt", "image": ".jpg", "pdf-text": ".pdf", "pdf-page": ".pdf", "recording": ".wav", "video": ".mp4", "code": ".py"}
DIFFERENT = {"video": ".wav"}         # 영상의 소리는 새 녹음이 끊겼을 때 견주는 데 쓰인다


def write(path: Path, kind: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    word = path.stem
    if kind == "image":
        from PIL import Image

        Image.effect_noise((400, 300), 90).convert("RGB").save(path)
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

        def call(path, *args, **options):
            log.append(Path(path).name)
            return answer(path, *args, **options) if answer else real(path, *args, **options)
        monkeypatch.setattr(module, name, call)

    def windows(path, folder, duration, should_stop=None):
        out = folder / f"{Path(path).stem}.wav"
        out.write_bytes(b"x")
        yield media.Piece(str(out), 0.0, 30.0)

    opened(extractors, "pdf_pages")
    opened(extractors, "read_text")
    opened(media, "probe", lambda path, should_stop=None: (30.0, True, False))
    opened(media, "audio_windows", windows)
    opened(media, "keyframes", lambda path, folder, should_stop=None: ([], 30.0, True))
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


def info(store) -> dict:
    return store.info(store.db.execute("SELECT id FROM files WHERE path LIKE '%BAD%'").fetchone()[0])


def run(tmp_path, log, sync) -> tuple[dict, dict]:
    del log[:]
    with IndexStore(tmp_path / "index.sqlite") as store:
        sync(store, engine_lab(log))
        return states(store), info(store)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("change", ["excluded", "dropped", "none"])
def test_left_out_content_is_neither_opened_nor_sent(tmp_path, touched, kind, change):
    """제외한 폴더, 뺀 폴더. 'none'은 범위 안의 내용이면 실제로 견주는 데 쓴다는 확인이다."""
    code, suffix = kind == "code", KINDS[kind]
    root, other = tmp_path / "chosen", tmp_path / ("other" if change == "dropped" else "chosen/other")
    write(other / f"ORANGE{suffix}", kind)
    root.mkdir(exist_ok=True)
    if code and git("init", "-q", cwd=tmp_path).returncode != 0:      # 임시 폴더가 이 저장소의 git 무시 목록에 든다
        pytest.skip("git init failed")
    roots = [root, other] if change == "dropped" else [root]
    assert run_first(tmp_path, roots, code) == {f"ORANGE{suffix}": "done"}
    write(root / f"BAD{DIFFERENT.get(kind, suffix)}", kind)
    found, noted = run(tmp_path, touched, lambda store, lab: Indexer(store, lab, code=code).sync(
        [root], exclusions=[other] if change == "excluded" else []))
    used = [line for line in touched if "ORANGE" in line]
    assert found[f"BAD{DIFFERENT.get(kind, suffix)}"] == "failed" and found[f"ORANGE{suffix}"] == "done"
    if change == "none":
        assert used and noted == {"blamed": "file"}
    else:
        assert not used and noted["doubt"]["tries"] == 1      # 견줄 것이 없으니 확정하지 않는다


def run_first(tmp_path, roots, code=False) -> dict:
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab(), code=code).sync(roots)
        return states(store)


@pytest.mark.parametrize("kind", ["text", "image", "pdf-text", "pdf-page", "recording"])
@pytest.mark.parametrize("change", ["deleted", "changed", "hidden", "junction", "project"])
def test_content_that_is_no_longer_the_indexed_file_is_not_used(tmp_path, touched, kind, change):
    """색인한 뒤 지워졌거나, 바뀌었거나, 지금은 읽지 않을 파일. 감시는 알려 준 경로만 살피므로 색인에는 아직 남아 있다."""
    if kind == "text" and change == "project":
        pytest.skip("코드 프로젝트의 문서도 그림과 같은 규칙이다")
    suffix, root = KINDS[kind], tmp_path / "chosen"
    old = write(root / "other" / f"ORANGE{suffix}", kind)
    run_first(tmp_path, [root])
    if change == "deleted":
        old.unlink()
    elif change == "changed":
        os.utime(old, (1e9, 1e9))
    elif change == "hidden":
        subprocess.run(["attrib", "+h", str(old)], check=True)
    elif change == "project":
        (old.parent / "package.json").write_text("{}", encoding="utf-8")
    else:
        old.parent.rename(tmp_path / "moved")
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(old.parent), str(tmp_path / "moved")], capture_output=True)
        assert made.returncode == 0
    bad = write(root / f"BAD{suffix}", kind)
    found, noted = run(tmp_path, touched, lambda store, lab: Indexer(store, lab).sync_paths([root], [bad]))
    assert found[bad.name] == "failed" and noted["doubt"]["tries"] == 1
    assert not [line for line in touched if "ORANGE" in line]


def test_files_chosen_one_by_one(tmp_path, touched):
    """'내용 분석'으로 고른 파일: 목록에서 뺀 파일은 견주는 데 쓰지 않고, 아직 고른 파일은 쓴다."""
    dropped, kept = write(tmp_path / "a" / "ORANGE.txt", "text"), write(tmp_path / "a" / "LEMON.txt", "text")
    bad = write(tmp_path / "a" / "BAD.txt", "text")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Lab()).sync_files([dropped])
    noted = run(tmp_path, touched, lambda store, lab: Indexer(store, lab).sync_files([bad]))[1]
    assert "doubt" in noted and not [line for line in touched if "ORANGE" in line]
    noted = run(tmp_path, touched, lambda store, lab: Indexer(store, lab).sync_files([kept, bad]))[1]
    assert noted == {"blamed": "file"} and not [line for line in touched if "ORANGE" in line]


# 색인하는 사이 범위를 바꿨을 때


@pytest.mark.parametrize("kind", ["text", "image"])
@pytest.mark.parametrize("change", ["excluded", "dropped"])
def test_scope_changed_while_indexing_is_followed_at_once(tmp_path, touched, monkeypatch, kind, change):
    """BAD에서 엔진이 끊긴 순간 사용자가 폴더를 제외하거나 뺀다: 견주는 데 쓰지 않고, 아직 읽지 않은 파일도 읽지 않는다."""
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
        assert "doubt" in info(store)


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


@pytest.mark.skipif(media.find("ffmpeg") is None, reason="ffmpeg not available")
def test_one_frame_of_a_video(test_data, tmp_path):
    from PIL import Image

    video = next(p for p in sorted((test_data).rglob("*.mp4")))
    with Image.open(media.one_frame(str(video), tmp_path)) as image:
        assert max(image.size) <= media.FRAME_PIXELS
    assert len(list(tmp_path.iterdir())) == 1
