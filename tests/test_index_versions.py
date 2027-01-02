"""U2: 종류별 색인 버전과 이전 형식 색인 호환 (모델 없이, 가짜 임베더).

이전 형식 색인은 pytest 임시 폴더(.tmp)에 만든다: 현재 코드로 만든 뒤, 조사(docs/progress.md U2)에서 실제 2·3단계 코드로
확인한 차이대로 되돌린다 — OCR 구간이 없고, 스캔 페이지에 글자가 없고, meta는 설정 문자열 하나다.
실제 .index/는 쓰지 않는다.
"""

import json
import shutil
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
import requests

from noseout import extractors, indexer as indexer_module
from noseout.indexer import (ENGINE, INDEX_FORMAT, LEGACY_STAGE2_3, LEGACY_STAGE4, VECTOR_SOURCE_MARKER,
                               IncompatibleIndex, Indexer, current_components)
from noseout.searcher import Searcher
from noseout.store import DIM, IndexStore
from test_review_fixes import LONG, FakeEmbedder, write_text_pdf
from make_test_data import wrap  # noqa: E402  (test_review_fixes가 scripts/를 sys.path에 넣는다)


ADDED = ["pdf.short_text", "doc.html.head", "doc.docx", "audio.short", "video.short", "video.cover", "video.steady"]     # 형식 2와 그 뒤에 새로 생긴 구성요소: 옛 표에는 없다


class CountingEmbedder(FakeEmbedder):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.calls = Counter()

    def embed_texts(self, texts):
        self.calls["text"] += len(texts)
        return super().embed_texts(texts)

    def embed_image(self, path, budget=280):
        self.calls["image"] += 1
        return super().embed_image(path, budget)

    def embed_audio(self, path):
        self.calls["audio"] += 1
        v = self.rng.normal(size=DIM).astype(np.float32)
        return v / np.linalg.norm(v)


@pytest.fixture
def folder(tmp_path, test_data):
    """스크린샷, 스캔 PDF, 텍스트 PDF, HTML, txt, 사진이 든 작은 합성 폴더 (test_data에서 복사)."""
    root = tmp_path / "chosen"
    (root / "shots").mkdir(parents=True)
    shutil.copy2(test_data / "pictures" / "Screenshots" / "Screenshot 2026-10-01 093000.png", root / "shots")
    shutil.copy2(test_data / "documents" / "엘리베이터_점검_안내.pdf", root)
    shutil.copy2(test_data / "documents" / "kickoff_meeting.html", root)
    shutil.copy2(test_data / "documents" / "tokyo_trip.md", root)
    shutil.copy2(test_data / "pictures" / "stop_sign.jpg", root)
    write_text_pdf(root / "lease.pdf", [wrap(LONG), wrap(LONG)], "Lease")
    return root


def build(root: Path, db: Path) -> IndexStore:
    store = IndexStore(db)
    Indexer(store, FakeEmbedder()).sync([root])
    return store


def downgrade_to_stage2_3(store: IndexStore) -> None:
    """2·3단계 코드가 만든 색인과 같게: OCR 키워드가 없고, meta는 옛 설정 문자열 하나."""
    db = store.db
    db.execute("DELETE FROM fts WHERE rowid IN (SELECT id FROM segments WHERE kind IN ('ocr', 'page_image'))")
    db.execute("DELETE FROM segments WHERE kind = 'ocr'")
    db.execute("UPDATE segments SET excerpt = NULL WHERE kind = 'page_image'")
    db.execute("DELETE FROM meta WHERE key IN ('index_format', 'engine', 'components')")
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('vector_source', ?)", (LEGACY_STAGE2_3,))
    db.commit()


def snapshot(store: IndexStore) -> list[str]:
    return list(store.db.iterdump())


def vectors_by_file(store: IndexStore) -> dict[str, list[bytes]]:
    out = {}
    for path, vec in store.db.execute(
            "SELECT f.path, s.vec FROM segments s JOIN files f ON f.id = s.file WHERE s.vec IS NOT NULL ORDER BY s.id"):
        out.setdefault(Path(path).name, []).append(vec)
    return out


def structure(store: IndexStore) -> dict:
    out = {}
    for fid, path, state in store.db.execute("SELECT id, path, state FROM files"):
        kinds = Counter(k for (k,) in store.db.execute("SELECT kind FROM segments WHERE file = ?", (fid,)))
        words = store.db.execute("SELECT COUNT(*) FROM fts JOIN segments s ON s.id = fts.rowid "
                                 "WHERE s.file = ? AND s.kind != 'name'", (fid,)).fetchone()[0]
        out[Path(path).name] = (state, dict(kinds), words)
    return out


def test_new_index_records_engine_and_components(folder, tmp_path):
    with build(folder, tmp_path / "i.sqlite") as store:
        assert store.meta("index_format") == INDEX_FORMAT and store.meta("engine") == ENGINE
        assert store.meta("vector_source") == VECTOR_SOURCE_MARKER   # 옛 코드가 이 색인을 쓰지 못하게
        indexer = Indexer(store, CountingEmbedder())
        assert indexer.versions.changed_components == [] and indexer.versions.requeued == 0


def test_current_index_reopens_without_any_work(folder, tmp_path):
    with build(folder, tmp_path / "i.sqlite") as store:
        before = vectors_by_file(store)
        embedder = CountingEmbedder()
        report = Indexer(store, embedder).sync([folder])
        assert report.unchanged == 6 and report.results == {} and not embedder.calls
        assert vectors_by_file(store) == before


def test_stage4_index_is_accepted_without_reading_anything(folder, tmp_path):
    """4단계 형식: 문서·이미지·음성·영상 조건이 모두 같다. 뒤에 생긴 구성요소에 해당하는 파일이 없으면 다시 읽지 않는다."""
    (folder / "엘리베이터_점검_안내.pdf").unlink()       # 스캔이라도 OCR로 읽은 글이 짧으면 글자 적은 쪽으로 보고 한 번 다시 읽는다
    with build(folder, tmp_path / "i.sqlite") as store:
        store.db.execute("DELETE FROM meta WHERE key IN ('index_format', 'engine', 'components')")
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'vector_source'", (LEGACY_STAGE4,))
        store.db.commit()
        before = vectors_by_file(store)
        embedder = CountingEmbedder()
        indexer = Indexer(store, embedder)
        assert indexer.versions.migrated_from == "stage4"
        assert (indexer.versions.changed_components, indexer.versions.requeued) == (ADDED, 0)
        assert indexer.sync([folder]).results == {} and not embedder.calls
        assert vectors_by_file(store) == before
        assert store.meta("index_format") == INDEX_FORMAT


def test_stage2_3_index_rereads_only_what_changed(folder, tmp_path):
    with build(folder, tmp_path / "fresh.sqlite") as fresh:
        expected = structure(fresh)
    with build(folder, tmp_path / "old.sqlite") as store:
        downgrade_to_stage2_3(store)
        old_vectors = vectors_by_file(store)
        embedder = CountingEmbedder()
        indexer = Indexer(store, embedder)
        assert indexer.versions.migrated_from == "stage2-3"
        assert sorted(indexer.versions.changed_components) == [
            "audio.short", "audio.vectors", "doc.docx", "doc.html", "doc.html.head", "pdf.ocr", "pdf.short_text", "screenshot.ocr",
            "video.cover", "video.short", "video.steady", "video.vectors"]
        pending = sorted(Path(p).name for (p,) in store.db.execute("SELECT path FROM files WHERE state = 'pending'"))
        assert pending == ["Screenshot 2026-10-01 093000.png", "kickoff_meeting.html", "엘리베이터_점검_안내.pdf"]
        # 다시 읽기 전에도 이전 구간은 그대로 있어 검색된다
        assert vectors_by_file(store) == old_vectors
        assert Searcher(store).search("kickoff", None)

        report = indexer.sync([folder])
        assert sorted(Path(p).name for p in report.results) == pending
        # 다시 읽은 것만 임베딩: 스크린샷 그림 1, 스캔 페이지 그림 1, HTML 청크 1 (처음부터면 텍스트 PDF·md·사진까지)
        assert embedder.calls == Counter({"image": 2, "text": 1})
        assert structure(store) == expected                                  # 새로 만든 색인과 같은 구조
        untouched = ["lease.pdf", "tokyo_trip.md", "stop_sign.jpg"]
        after = vectors_by_file(store)
        assert all(after[name] == old_vectors[name] for name in untouched)   # 나머지 벡터는 그대로
        assert Searcher(store).search("CARD_DECLINED_51", None)              # 이제 OCR 키워드가 있다


def old_components(store: IndexStore, *without: str) -> None:
    """이 구성요소가 생기기 전에 만든 색인으로 되돌린다."""
    kept = {name: version for name, version in current_components().items() if name not in without}
    store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'", (json.dumps(kept),))
    store.db.commit()


def test_only_html_without_text_is_read_again_for_the_open_head(folder, tmp_path, monkeypatch):
    """전에는 </head>가 없는 HTML이 "no text"로 남았다. 그것만 다시 읽고 잘 읽힌 HTML과 다른 문서는 그대로 둔다."""
    (folder / "open.html").write_text("<head><title>탭</title><p>감자조림 레시피</p>", encoding="utf-8")
    (folder / "empty.txt").write_text(" ", encoding="utf-8")
    with IndexStore(tmp_path / "i.sqlite") as store:
        with monkeypatch.context() as old:
            read = extractors.read_text
            old.setattr(extractors, "read_text", lambda file: "" if file.name.endswith("open.html") else read(file))
            Indexer(store, FakeEmbedder()).sync([folder])
        old_components(store, "doc.html.head")
        before = vectors_by_file(store)
        indexer = Indexer(store, CountingEmbedder())
        assert (indexer.versions.changed_components, indexer.versions.requeued) == (["doc.html.head"], 1)
        assert [Path(p).name for p in indexer.sync([folder]).results] == ["open.html"]
        after = vectors_by_file(store)
        assert {name: after[name] for name in before} == before
        assert [hit.path for hit in Searcher(store).search("감자조림", None)] == [str(folder / "open.html")]
        assert Indexer(store, CountingEmbedder()).versions.requeued == 0       # 한 번만


def without_short_text(store: IndexStore) -> None:
    """글자 적은 쪽을 그림으로만 읽던 때의 색인으로: 글 구간이 없고 단어는 그림 구간에 있었다."""
    pairs = store.db.execute("""SELECT i.id, t.id FROM segments i JOIN segments t ON t.file = i.file AND t.loc = i.loc
                                WHERE i.kind = 'page_image' AND t.kind = 'page'""").fetchall()
    store.db.executemany("UPDATE fts SET rowid = ? WHERE rowid = ?", pairs)
    store.db.executemany("DELETE FROM segments WHERE id = ?", [(text,) for _, text in pairs])
    old_components(store, "pdf.short_text")


def test_only_pdfs_with_a_short_page_are_read_again_for_its_text(folder, tmp_path):
    """전에는 글자가 조금 든 쪽을 그림으로만 읽었고, 쪽 번호라도 있으면 그림 속 글자를 읽지 않았다. 그런 쪽이 있는 PDF만 다시 읽고,
    그 전에도 찾던 것은 그대로 나온다."""
    (folder / "엘리베이터_점검_안내.pdf").unlink()       # 위와 같은 까닭
    write_text_pdf(folder / "notice.pdf", [["Parking garage closed for repainting on Monday"]], "Notice")
    write_text_pdf(folder / "number.pdf", [["- 3 -"]], "Number")
    with build(folder, tmp_path / "i.sqlite") as store:
        fresh = structure(store)
        assert fresh["notice.pdf"] == ("done", {"name": 1, "page": 1, "page_image": 1}, 1)
        without_short_text(store)
        before = vectors_by_file(store)
        indexer = Indexer(store, CountingEmbedder())
        assert (indexer.versions.changed_components, indexer.versions.requeued) == (["pdf.short_text"], 2)
        assert vectors_by_file(store) == before
        assert [hit.path for hit in Searcher(store).search("repainting", None)] == [str(folder / "notice.pdf")]
        assert {Path(p).name for p in indexer.sync([folder]).results} == {"notice.pdf", "number.pdf"}
        assert structure(store) == fresh
        assert Indexer(store, CountingEmbedder()).versions.requeued == 0


@pytest.mark.parametrize("version", ["words5", "words5 whole1 ocr1"])
def test_pdfs_read_by_an_earlier_rule_are_read_again(folder, tmp_path, version):
    """이 브랜치의 앞선 판들: 머리글을 달리 가렸고, 그림이 대부분인 쪽도 글이 조금 있으면 그림 속 글자를 읽지 않았다."""
    notice = "Parking garage closed for repainting on Monday"
    write_text_pdf(folder / "long.pdf", [[notice], *([wrap(LONG)[0] * 3, *wrap(LONG)] for _ in range(60))], "Long")
    write_text_pdf(folder / "plain.pdf", [wrap(LONG) for _ in range(61)], "Plain")
    write_text_pdf(folder / "short.pdf", [[notice]], "Short")
    with build(folder, tmp_path / "i.sqlite") as store:
        components = {**current_components(), "pdf.short_text": version}
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'", (json.dumps(components),))
        store.db.execute("UPDATE files SET state = 'done'")
        store.commit()
        scanned = "엘리베이터_점검_안내.pdf"      # 스캔에서 읽은 글자가 200자보다 적다
        indexer = Indexer(store, CountingEmbedder())
        assert {Path(p).name for p in indexer.sync([folder]).results} == {"long.pdf", "short.pdf", scanned}
        assert Indexer(store, CountingEmbedder()).versions.requeued == 0


def test_long_pdf_keeps_its_unread_part_while_it_is_read_again(tmp_path):
    """버전이 바뀐 긴 PDF는 단계마다 읽은 쪽만 바꾼다. 중간에 꺼도 아직 다시 읽지 않은 뒷부분이 검색된다."""
    def word(page):
        return "zz" + "abcdefghij"[page // 10] + "abcdefghij"[page % 10]

    root = tmp_path / "chosen"
    root.mkdir()
    write_text_pdf(root / "book.pdf", [[f"Chapter {n} tells of the lighthouse {word(n)} and the sea"] for n in range(1, 71)], "Book")
    with IndexStore(tmp_path / "i.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        fresh = structure(store)
        assert fresh["book.pdf"][1] == {"name": 1, "page": 70, "page_image": 70}
        without_short_text(store)
        indexer = Indexer(store, FakeEmbedder())
        assert indexer.versions.requeued == 1
        for read_to in (30, 60):
            if read_to == 30:
                indexer.sync([root], finish_long=False)
            else:                                            # 한 단계만 더 읽고 멈춘다
                stops = iter([False, True])
                indexer.finish_long_files(should_stop=lambda: next(stops, True))
            assert store.db.execute("SELECT detail FROM files").fetchone() == (f"read to {read_to} of 70",)
            # 빠지거나 두 번 든 쪽이 없고, 다시 읽은 쪽에만 글 구간이 있다
            assert structure(store)["book.pdf"] == ("partial", {"name": 1, "page": read_to, "page_image": 70}, 70)
            assert all(len(Searcher(store).search(word(page), None)) == 1 for page in (1, 45, 70))
        Indexer(store, FakeEmbedder()).sync([root])           # 다시 켰다: 이어서 끝낸다
        assert structure(store) == fresh


def test_stage2_index_with_zero_file_ids_rereads_everything(folder, tmp_path):
    """2단계 색인은 file ID를 0으로 저장했다(DirEntry.stat). 받아들이되 모든 파일이 바뀐 것으로 보고 다시 읽는다."""
    with build(folder, tmp_path / "old.sqlite") as store:
        downgrade_to_stage2_3(store)
        store.db.execute("UPDATE files SET inode = 0")
        store.db.commit()
        report = Indexer(store, CountingEmbedder()).sync([folder])
        assert report.changed == 6 and report.unchanged == 0


@pytest.mark.parametrize("meta", [
    {"vector_source": "embeddinggemma-2@bfcd298 q8_0 llama.cpp-b11461 photo280 shot280 page280 chunk1800/200"},
    {"vector_source": "some other model"},
    {"index_format": INDEX_FORMAT, "engine": "embeddinggemma-2@other q4_0 llama.cpp-b12000", "components": "{}"},
    {"index_format": "99", "engine": ENGINE, "components": "{}"},
    {},
], ids=["unknown-legacy-settings", "unknown-legacy-model", "other-engine", "newer-format", "no-record-but-vectors"])
def test_incompatible_index_is_refused_and_left_unchanged(folder, tmp_path, meta):
    with build(folder, tmp_path / "i.sqlite") as store:
        store.db.execute("DELETE FROM meta")
        store.db.executemany("INSERT INTO meta(key, value) VALUES(?, ?)", list(meta.items()))
        store.db.commit()
        before = snapshot(store)
        with pytest.raises(IncompatibleIndex) as refused:
            Indexer(store, CountingEmbedder())
        assert "other vectors" in str(refused.value) and "left unchanged" in str(refused.value)
        assert "another --db" in str(refused.value)                           # 어떻게 하면 되는지 알려 준다
        assert snapshot(store) == before                                       # meta·파일·구간·벡터 모두 그대로
    assert (tmp_path / "i.sqlite").exists()                                    # 지우지 않는다


def test_changed_component_keeps_old_segments_until_reread_succeeds(folder, tmp_path):
    with build(folder, tmp_path / "i.sqlite") as store:
        components = current_components()
        components["doc.vectors"] = "chunk1000/100"                           # 문서 청크 조건이 달랐던 색인
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'",
                         (__import__("json").dumps(components),))
        store.db.commit()
        old = vectors_by_file(store)
        # 엔진 장애: 문서 파일은 pending으로 남고 이전 구간은 그대로
        with pytest.raises(requests.ConnectionError):
            Indexer(store, FakeEmbedder(fail_texts=requests.ConnectionError("down"))).sync([folder])
        pending = {Path(p).name for (p,) in store.db.execute("SELECT path FROM files WHERE state = 'pending'")}
        assert {"kickoff_meeting.html", "tokyo_trip.md"} <= pending
        assert vectors_by_file(store) == old
        # 엔진이 돌아오면 문서만 다시 읽는다 (PDF는 kind가 pdf라 doc.vectors와 무관)
        embedder = CountingEmbedder()
        report = Indexer(store, embedder).sync([folder])
        assert sorted(Path(p).name for p in report.results) == sorted(pending)
        assert vectors_by_file(store)["lease.pdf"] == old["lease.pdf"]


def test_requeued_file_that_fails_keeps_its_previous_index(folder, tmp_path, monkeypatch):
    with build(folder, tmp_path / "i.sqlite") as store:
        components = current_components()
        components["pdf.vectors"] = "page140 text4000 render1400"
        store.db.execute("UPDATE meta SET value = ? WHERE key = 'components'", (__import__("json").dumps(components),))
        store.db.commit()
        old = vectors_by_file(store)

        def broken(*args, **kwargs):
            raise extractors.ExtractError("unreadable pdf page: simulated")

        monkeypatch.setattr(extractors, "pdf_pages", broken)
        report = Indexer(store, CountingEmbedder()).sync([folder])
        results = {Path(p).name: r for p, r in report.results.items()}
        assert results["lease.pdf"].startswith("done: kept previous index")
        assert vectors_by_file(store)["lease.pdf"] == old["lease.pdf"]
        state, detail = store.db.execute("SELECT state, detail FROM files WHERE path LIKE '%lease.pdf'").fetchone()
        assert state == "done" and detail.startswith("kept previous index")


def test_changed_file_still_fails_without_old_content(folder, tmp_path, monkeypatch):
    """파일 내용이 바뀐 경우는 이전 구간이 이미 틀린 내용이므로 지금처럼 failed (이전 색인을 남기지 않는다)."""
    with build(folder, tmp_path / "i.sqlite") as store:
        write_text_pdf(folder / "lease.pdf", [wrap(LONG)], "Lease v2")
        monkeypatch.setattr(extractors, "pdf_pages",
                            lambda *a, **k: (_ for _ in ()).throw(extractors.ExtractError("broken")))
        report = Indexer(store, CountingEmbedder()).sync([folder])
        assert {Path(p).name: r for p, r in report.results.items()}["lease.pdf"] == "failed: broken"


def test_legacy_table_matches_the_old_code():
    """옛 형식 문자열은 2·3·4단계 코드의 VECTOR_SOURCE 그대로다(git show로 확인한 값)."""
    assert LEGACY_STAGE2_3 == ("embeddinggemma-2@bfcd298 q8_0 llama.cpp-b11461 photo140 shot280 page280 "
                               "chunk1800/200")
    assert LEGACY_STAGE4 == LEGACY_STAGE2_3 + " frame70/3s audio30/25s"
    # 4단계와 현재의 문서·이미지·음성·영상 조건이 같다는 표의 주장 (4단계 뒤에 생긴 구성요소만 표에 없다)
    now = {name: version for name, version in current_components().items() if name not in ADDED}
    assert indexer_module.LEGACY_COMPONENTS[LEGACY_STAGE4] == now


def test_cli_explains_an_incompatible_index(folder, tmp_path):
    """CLI는 traceback 대신 안내를 출력하고 2로 끝난다. 엔진을 띄우기 전에 거부하므로 모델이 없어도 된다."""
    import os
    import subprocess
    import sys

    db = tmp_path / "i.sqlite"
    with build(folder, db) as store:
        store.db.execute("UPDATE meta SET value = 'embeddinggemma-2@other q4_0 llama.cpp-b12000' WHERE key = 'engine'")
        store.db.commit()
        before = snapshot(store)
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "-m", "noseout", "--db", str(db), "index", str(folder)],
                          capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONIOENCODING": "utf-8"})
    assert done.returncode == 2
    assert "left unchanged" in done.stderr and "another --db" in done.stderr and "Traceback" not in done.stderr
    with IndexStore(db) as store:
        assert snapshot(store) == before


def test_empty_index_without_record_is_new(tmp_path):
    """버전 기록도 벡터도 없는 색인(예: 만들다 멈춘 빈 파일)은 새 색인으로 받는다."""
    with IndexStore(tmp_path / "i.sqlite") as store:
        store.db.execute("DELETE FROM meta")
        store.db.commit()
        assert Indexer(store, CountingEmbedder()).versions.created
        assert store.meta("engine") == ENGINE
