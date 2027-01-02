"""엑셀과 파워포인트의 색인, 자리 보이기, 미리보기, 이미 쓰던 색인과 이름 목록 (모델 없이)."""

import ctypes
import io
import json
import os
import zipfile
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QFontMetrics, QImage, QMouseEvent, QTextCursor, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QAbstractSlider, QApplication  # noqa: E402

from hangul_files import write_hwp, write_hwpx  # noqa: E402
from noseout import extractors, hangul, look, narrowing, office, office_view, original, pace, prompts, rules, search_text, sheets, when_what  # noqa: E402
from noseout.app import location  # noqa: E402
from noseout.indexer import DOC_STEP, Indexer  # noqa: E402
from noseout.names import NameIndex  # noqa: E402
from noseout.preview import PictureArea  # noqa: E402
from noseout.results import short_place  # noqa: E402
from noseout.searcher import Searcher  # noqa: E402
from noseout.store import DIM, IndexStore  # noqa: E402
from office_files import Box, Grid, Inline, Sheet, Slide, write_pptx, write_xlsx  # noqa: E402
from test_preview import found_name, show, window  # noqa: E402,F401
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401


class Listening(FakeEmbedder):
    """엔진에 보낸 글을 적어 둔다."""

    def __init__(self):
        super().__init__()
        self.told = []

    def embed_texts(self, texts):
        self.told += texts
        return super().embed_texts(texts)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "chosen").mkdir()
    return tmp_path / "chosen"


def make(root: Path) -> None:
    write_xlsx(root / "예산.xlsx", Sheet("요약", [["올해의 예산"]]), Sheet("지출", [["항목", "금액"]] + [[f"물건 {i}", i * 1000] for i in range(300)] + [["얼룩말 사료", 77000]]),
               Sheet("급여", [["얼룩말 사육사", 3]], state="hidden"))
    write_pptx(root / "발표.pptx", Slide([Box(["동물원 소개"], "title")]), Slide([Box(["먹이"], "title"), Grid([["동물", "먹이"], ["기린", "아카시아"]])], notes=["얼룩말 인형을 꺼낼 것"]),
               Slide([Box(["끝"])], hidden=True))


def states(store: IndexStore) -> dict[str, tuple[str, str | None]]:
    return {Path(path).name: (state, detail) for path, state, detail in store.db.execute("SELECT path, state, detail FROM files")}


def bodies(store: IndexStore, name: str) -> list[str]:
    return [body for (body,) in store.db.execute("""SELECT coalesce(t.original, t.body) FROM fts t JOIN segments s ON s.id = t.rowid JOIN files f ON f.id = s.file
                                                    WHERE s.kind = 'chunk' AND f.path LIKE ? ORDER BY s.loc""", (f"%{name}",))]


def hits(store: IndexStore, text: str) -> dict[str, object]:
    return {Path(hit.path).name: hit for hit in Searcher(store).search(text, None)}


# 색인


def test_contents_are_found_with_their_places(tmp_path, root):
    make(root)
    engine = Listening()
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, engine).sync([root])
        assert states(store) == {"예산.xlsx": ("done", None), "발표.pptx": ("done", None)}
        for text, name, place in (("사료", "예산.xlsx", "시트 지출"), ("사육사", "예산.xlsx", "시트 급여 (숨김)"), ("올해", "예산.xlsx", "시트 요약"),
                                  ("아카시아", "발표.pptx", "슬라이드 2"), ("인형", "발표.pptx", "슬라이드 2 (메모)"), ("동물원", "발표.pptx", "슬라이드 1")):
            hit = hits(store, text)[name]
            assert location(hit) == place and hit.kind == "doc"
            assert not (hit.excerpt or "").startswith("지출")              # 조각마다 되풀이한 머리글은 목록에 보이지 않는다
    assert any("항목: 얼룩말 사료, 금액: 77000" in told for told in engine.told)        # 뜻은 머리글의 이름과 함께 잰다
    assert all(told.startswith("title: 예산 |") or told.startswith("title: 발표 |") for told in engine.told), engine.told[0]


def test_an_index_made_before_reads_only_the_new_documents(tmp_path, root, monkeypatch):
    """엑셀과 파워포인트를 이름으로만 찾던 때의 색인: 다른 파일은 다시 읽지 않고, 도중에 꺼져도 이어서 한다."""
    (root / "메모.txt").write_text("얼룩말", encoding="utf-8")
    for i in range(3):
        write_xlsx(root / f"{i}.xlsx", Sheet("가", [[f"기린 {i}"]]))
        write_pptx(root / f"{i}.pptx", Slide([Box([f"기린 {i}"])]))
    with IndexStore(tmp_path / "index.sqlite") as store:
        with monkeypatch.context() as patch:
            patch.setattr(rules, "DOC_EXTENSIONS", rules.DOC_EXTENSIONS - rules.OFFICE_EXTENSIONS)
            Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"메모.txt": ("done", None)}
        before = store.db.execute("SELECT id, vec FROM segments ORDER BY id").fetchall()

        opened, real = [], original.Original.open
        monkeypatch.setattr(original.Original, "open", lambda self: opened.append(Path(self.path).name) or real(self))
        indexer = Indexer(store, FakeEmbedder())
        assert indexer.versions.changed_components == []
        report = indexer.sync([root], should_stop=lambda: len(set(opened)) >= 2)
        assert report.unchanged == 1 and sorted(state for state, _ in states(store).values()).count("pending") == 4
        Indexer(store, FakeEmbedder()).sync([root])
        assert set(opened) == {f"{i}.{suffix}" for i in range(3) for suffix in ("xlsx", "pptx")}
        assert {state for state, _ in states(store).values()} == {"done"}
        assert store.db.execute("SELECT id, vec FROM segments ORDER BY id LIMIT ?", (len(before),)).fetchall() == before
        assert len(hits(store, "기린")) == 6


def test_a_long_table_is_read_in_steps_but_unfolded_once(tmp_path, root, monkeypatch):
    path = write_xlsx(root / "긴 표.xlsx", Sheet("가", [["이름", "값"]] + [[Inline(f"글 {i} " + "가나다 " * 20), i] for i in range(600)]))
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer, read, real = Indexer(store, FakeEmbedder()), [], office.read
        monkeypatch.setattr(office, "read", lambda *args: read.append(1) or real(*args))
        indexer.sync([root], finish_long=False)
        assert states(store)["긴 표.xlsx"][0] == "partial"
        indexer.finish_long_files()
        assert len(read) == 1 and states(store)["긴 표.xlsx"] == ("done", None) and indexer._unfolded == (None, None)
        whole = [piece.text for piece in real(str(path)).pieces]
        assert len(whole) > DOC_STEP and bodies(store, "긴 표.xlsx") == whole
        assert location(hits(store, '"글 599"')["긴 표.xlsx"]) == "시트 가"


@pytest.mark.parametrize("ending", ["txt", "docx", "hwpx", "xlsx"])
def test_work_grows_with_the_length_of_a_document(tmp_path, root, monkeypatch, ending):
    """나눠 읽는 단계마다 파일 전체를 다시 풀거나 조각을 모두 다시 만들지 않는다: 한 번 풀고, 조각마다 한 번씩만 다룬다."""
    path, lines = root / f"긴 글.{ending}", [f"얼룩말 {i} " + "가나다 " * 60 for i in range(900)]
    if ending == "txt":
        path.write_text("\n".join(lines), encoding="utf-8")
    elif ending == "docx":
        import docx

        document = docx.Document()
        for line in lines:
            document.add_paragraph(line)
        document.save(path)
    elif ending == "hwpx":
        write_hwpx(path, lines)
    else:
        write_xlsx(path, Sheet("가", [[line] for line in lines]))
    counts = dict.fromkeys(("read", "chunks", "has_words", "document", "excerpt"), 0)
    for module, name, as_ in ((extractors, "read_text", "read"), (extractors, "docx_text", "read"), (hangul, "read", "read"), (office, "read", "read"), (extractors, "chunks", "chunks"),
                              (search_text, "has_words", "has_words"), (prompts, "document", "document"), (search_text, "excerpt", "excerpt")):
        def counted(*args, real=getattr(module, name), as_=as_, **more):
            counts[as_] += 1
            return real(*args, **more)
        monkeypatch.setattr(module, name, counted)
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        pieces = len(bodies(store, path.name))
        assert pieces > DOC_STEP * 3 and states(store)[path.name] == ("done", None)
    assert counts["read"] == 1 and counts["chunks"] <= 1 and all(counts[name] <= pieces for name in ("has_words", "document", "excerpt")), counts


def test_a_document_cut_at_a_limit_says_so(tmp_path, root, monkeypatch):
    """끝까지 읽지 못한 것은 형식과 상관없이 알린다."""
    import docx
    import pypdfium2

    words = [f"얼룩말 {i} " + "가나다 " * 60 for i in range(100)]
    (root / "긴 글.txt").write_text("\n".join(words), encoding="utf-8")
    document = docx.Document()
    for line in words:
        document.add_paragraph(line)
    document.save(root / "긴 글.docx")
    write_hwpx(root / "긴 글.hwpx", words)
    pdf = pypdfium2.PdfDocument.new()
    for _ in range(4):
        pdf.new_page(200, 200)
    pdf.save(root / "긴 글.pdf")
    (root / "짧은 글.txt").write_text("얼룩말", encoding="utf-8")
    monkeypatch.setattr(extractors, "MAX_CHUNKS", 10)
    monkeypatch.setattr(extractors, "MAX_PAGES", 3)
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        notes = {Path(path).name: store.info(file).get("note") for file, path in store.db.execute("SELECT id, path FROM files")}
        assert len(bodies(store, "긴 글.txt")) == 10
        assert notes == dict.fromkeys(("긴 글.txt", "긴 글.docx", "긴 글.hwpx", "긴 글.pdf"), hangul.CUT) | {"짧은 글.txt": None}
        monkeypatch.undo()
        monkeypatch.setattr(extractors, "MAX_TEXT_BYTES", 100)
        (root / "큰 글.txt").write_text("얼룩말 " * 50, encoding="utf-8")
        Indexer(store, FakeEmbedder()).sync([root])
        assert {Path(path).name: store.info(file).get("note") for file, path in store.db.execute("SELECT id, path FROM files")}["큰 글.txt"] == hangul.CUT


@pytest.mark.parametrize("ending", ["docx", "hwpx", "hwp", "xlsx"])
def test_a_document_is_closed_before_it_is_unfolded(tmp_path, root, monkeypatch, ending):
    """푸는 동안 원본을 열어 두지 않는다: 그 사이에 문서를 통째로 바꿔 저장하는 것을 막지 않는다."""
    import docx

    path = root / f"글.{ending}"
    if ending == "docx":
        document = docx.Document()
        document.add_paragraph("얼룩말")
        document.save(path)
    else:
        {"hwpx": write_hwpx, "hwp": write_hwp}[ending](path, ["얼룩말"]) if ending != "xlsx" else write_xlsx(path, Sheet("가", [["얼룩말"]]))
    module, name = {"docx": (extractors, "docx_text"), "xlsx": (office, "read")}.get(ending, (hangul, "read"))
    opened, real = [], getattr(module, name)

    def reads(file, *rest):
        opened.append(hasattr(file, "fileno") and not isinstance(file, io.BytesIO))
        return real(file, *rest)

    monkeypatch.setattr(module, name, reads)
    with IndexStore(tmp_path / "index.sqlite") as store:
        for held in (office.HELD, 10):
            monkeypatch.setattr(office, "HELD", held)
            os.utime(path, (held % 1000 + 1e9,) * 2)
            Indexer(store, FakeEmbedder()).sync([root])
            assert states(store) == {path.name: ("done", None)} and len(hits(store, "얼룩말")) == 1
    assert opened == [False, True]


def test_a_table_changed_between_steps_is_read_again(tmp_path, root):
    rows = [[Inline(f"글 {i} " + "가나다 " * 20), i] for i in range(600)]
    write_xlsx(root / "긴 표.xlsx", Sheet("가", rows))
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, FakeEmbedder())
        indexer.sync([root], finish_long=False)
        write_xlsx(root / "긴 표.xlsx", Sheet("나", [["바뀐 글"]]))
        indexer.finish_long_files()
        indexer.sync([root])
        assert bodies(store, "긴 표.xlsx") == ["나\n\n바뀐 글"]


def test_lock_files_cloud_files_and_old_formats_stay_names(tmp_path, root, monkeypatch):
    write_xlsx(root / "예산.xlsx", Sheet("가", ROWS := [["얼룩말"]]))
    write_xlsx(root / "클라우드.xlsx", Sheet("가", ROWS))
    write_xlsx(root / "~$예산.xlsx", Sheet("가", ROWS))
    for name in ("옛 표.xls", "옛 발표.ppt", "바이너리.xlsb"):
        (root / name).write_bytes(b"\xd0\xcf\x11\xe0")
    opened, real = [], original.Original.open
    monkeypatch.setattr(original.Original, "open", lambda self: opened.append(Path(self.path).name) or real(self))
    assert ctypes.windll.kernel32.SetFileAttributesW(str(root / "클라우드.xlsx"), 0x1000)          # FILE_ATTRIBUTE_OFFLINE
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        assert set(opened) == {"예산.xlsx"} and list(hits(store, "얼룩말")) == ["예산.xlsx"]


def test_names_kept_from_before_become_documents(tmp_path, root):
    for name in ("예산.xlsx", "발표.PPTX", "틀.potx", "~$예산.xlsx", "옛것.xls", "예산.xyz", "~$보고서.docx", "~$메모.txt", "~$그림.png"):
        (root / name).write_bytes(b"x")
    with NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        index.db.execute("UPDATE entries SET kind = 'other' WHERE is_dir = 0")
        index.db.execute("UPDATE entries SET kind = 'doc' WHERE name = '~$보고서.docx'")
        index.db.execute("UPDATE meta SET value = 'hwp' WHERE key = 'kinds'")
        index.db.commit()
    for _ in range(2):
        with NameIndex(tmp_path / "names.sqlite") as index:
            assert dict(index.db.execute("SELECT name, kind FROM entries WHERE is_dir = 0")) == {
                "예산.xlsx": "doc", "발표.PPTX": "doc", "틀.potx": "doc", "~$예산.xlsx": "other", "옛것.xls": "other", "예산.xyz": "other",
                "~$보고서.docx": "other", "~$메모.txt": "doc", "~$그림.png": "image"}


def test_only_locks_of_office_are_left_out(tmp_path, root):
    """~$로 시작하는 이름은 Office의 문서일 때만 잠금 파일이다. 다른 파일은 사용자가 지은 이름이다."""
    assert all(rules.classify(f"~$가.{ending}") == ("skip", "lock file") for ending in ("xlsx", "DOCX", "docm", "pptx", "xls", "ppt", "doc", "xlsb"))
    assert [rules.classify(f"~$가.{ending}") for ending in ("txt", "pdf", "hwp", "png")] == [("index", "doc"), ("index", "pdf"), ("index", "doc"), ("index", "image")]
    (root / "~$메모.txt").write_text("얼룩말", encoding="utf-8")
    write_xlsx(root / "~$예산.xlsx", Sheet("가", [["얼룩말"]]))
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        assert list(hits(store, "얼룩말")) == ["~$메모.txt"]


def test_a_kind_and_a_month_narrow_what_was_found_inside(tmp_path, root):
    make(root)
    (root / "메모.txt").write_text("얼룩말", encoding="utf-8")
    now, last = datetime(2027, 1, 20), datetime(2026, 12, 10).timestamp()
    os.utime(root / "예산.xlsx", (last, last))
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        searcher = Searcher(store)
        for text, names in (("지난달 얼룩말 엑셀", {"예산.xlsx"}), ("얼룩말 엑셀", {"예산.xlsx"}), ("얼룩말 파워포인트", {"발표.pptx"}), ("이번 달 얼룩말 엑셀", set()),
                            ("얼룩말 문서 파일", {"예산.xlsx", "발표.pptx", "메모.txt"})):
            reading = when_what.read(text, now)
            allowed = narrowing.files(store, reading, None, None)
            assert {Path(hit.path).name for hit in searcher.search("얼룩말", None, allowed_files=allowed)} == names, text


def test_the_first_run_counts_them(tmp_path, root):
    import threading
    from noseout import firstrun

    make(root)
    (root / "안").mkdir()
    write_xlsx(root / "안" / "표.xlsx", Sheet("가", [["글"]]))
    (root / "메모.txt").write_text("글", encoding="utf-8")
    (root / "옛것.xls").write_bytes(b"x")
    found = firstrun.count(str(root), threading.Event())
    assert found.done and found.files == 4 and {kind: many for kind, (many, _) in found.sizes.items()} == {"sheet": 2, "slides": 1, "doc": 1}
    assert found.seconds(pace.FAST) > 0
    less = found.without([str(root / "안")])
    assert less.files == 3 and less.sizes["sheet"][0] == 1


def test_time_is_told_for_tables_and_slides():
    assert pace.sort("a.xlsx", "doc") == "sheet" and pace.sort("a.PPTX", "doc") == "slides" and pace.sort("a.docx", "doc") == "doc"
    plan = pace.Tally(pace.FAST)
    plan.plan([("a.xlsx", "doc", 90_000), ("b.pptx", "doc", 5_000_000)])           # 볼 수 없는 파일은 크기로
    assert 0.5 < sum(units for _, units in plan._files.values()) < 30


def told_seconds(*paths: Path) -> float:
    weigh = pace.Weigh()
    return sum(pace.cost(kind := pace.sort(path.name, "doc"), weigh(str(path), kind, path.stat().st_size), pace.FAST) for path in paths)


def test_time_follows_what_is_written_inside(root):
    """파일의 크기가 아니라 안에 든 글의 양으로 어림한다: 잰 값(조각 하나에 0.02~0.04초, 1MB를 푸는 데 0.1초)의 두 배 안팎이다."""
    texts = [[f"{i}번 거래처에 {i * 7919 % 9973}호 견본을 보내고 답을 기다린다", f"담당 {i * 31 % 977}"] for i in range(3000)]
    files = {"글": write_xlsx(root / "글.xlsx", Sheet("가", texts)), "숫자": write_xlsx(root / "숫자.xlsx", Sheet("가", [["값"]] + [[i, i * 1.5, i / 7] for i in range(20_000)])),
             "발표": write_pptx(root / "발표.pptx", *(Slide([Box([f"{i}번째 안건"])], notes=[f"{i}번 메모"]) for i in range(40)))}
    with zipfile.ZipFile(files["발표"], "a", zipfile.ZIP_STORED) as archive:
        archive.writestr("ppt/media/image1.png", os.urandom(3_000_000))               # 발표 자료는 대개 그림이 크기를 정한다
    small = [write_xlsx(root / f"{i}.xlsx", Sheet("가", [["회비", 12000]])) for i in range(30)]
    for name, path in files.items():
        reading = office.read(str(path))
        many = sum(piece.spoken is not None for piece in reading.pieces) + len(reading.around)
        unfolded = sum(part.file_size for part in zipfile.ZipFile(path).infolist() if part.filename.endswith(".xml")) / 1e6
        wanted = many * (.02 if name == "발표" else .035) + .1 * unfolded + .03
        assert wanted / 2.2 < told_seconds(path) < wanted * 2.2, (name, many, told_seconds(path), wanted)
    assert told_seconds(files["글"]) > 3 * told_seconds(files["숫자"]) and files["글"].stat().st_size < files["숫자"].stat().st_size
    assert .03 * 30 < told_seconds(*small) < .09 * 30


def test_looking_inside_has_an_end_and_leaves_the_cloud_alone(root, monkeypatch):
    """목록을 보는 시간에는 끝이 있고, 그 뒤로는 본 것과의 비율로 어림한다. 내용이 클라우드에만 있는 파일은 읽지 않는다."""
    paths = [write_xlsx(root / f"{i}.xlsx", Sheet("가", [[f"{k}번 {i}", "설명을 길게 적은 글"] for k in range(200)])) for i in range(6)]
    seen, now = [], [0.0]
    amount = office.amount
    monkeypatch.setattr(office, "amount", lambda file: (seen.append(file), now.__setitem__(0, now[0] + .4), amount(file))[-1])
    weigh = pace.Weigh(1.0, lambda: now[0])
    found = [weigh(str(path), "sheet", path.stat().st_size) for path in paths]
    assert len(seen) == 3 and max(found) < 1.2 * min(found)
    monkeypatch.setattr(rules, "is_placeholder", lambda _stat: True)
    assert pace.Weigh()(str(paths[0]), "sheet", 2_000) == 1_000_000 and len(seen) == 3
    (root / "깨짐.xlsx").write_bytes(b"PK\x03\x04" + b"x" * 2000)
    monkeypatch.undo()
    assert pace.Weigh()(str(root / "깨짐.xlsx"), "sheet", 2_000) == 1_000_000
    assert pace.Weigh()("a.txt", "doc", 77) == 77


# 쓰는 동안에도


def test_saving_is_not_held_up_while_reading(root, monkeypatch):
    """읽는 일(몇 초)을 하는 동안 파일은 닫혀 있다: Excel처럼 새 파일로 통째로 바꾸는 저장도 된다."""
    path, new = write_xlsx(root / "가.xlsx", Sheet("가", [["옛 글"]])), write_xlsx(root / "새것.tmp", Sheet("가", [["새 글"]]))
    real, replaced = office.Package, []

    def package(file, budget):
        replaced.append(ctypes.windll.kernel32.ReplaceFileW(str(path), str(new), None, 0, None, None))
        return real(file, budget)

    monkeypatch.setattr(office, "Package", package)
    with IndexStore(root.parent / "index.sqlite") as store:
        indexer = Indexer(store, FakeEmbedder())
        indexer.sync([root])
        assert replaced[0] == 1
        monkeypatch.undo()
        indexer.sync([root])
        assert bodies(store, "가.xlsx") == ["가\n\n새 글"]


def test_a_file_open_in_excel_is_read(tmp_path, root):
    """Excel은 읽기만 함께 쓰게 열어 둔다."""
    path = write_xlsx(root / "가.xlsx", Sheet("가", [["얼룩말"]]))
    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.argtypes, create.restype = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE], wintypes.HANDLE
    handle = create(str(path), 0xC0000000, 1, None, 3, 0, None)          # 읽고 쓰기, FILE_SHARE_READ, 있는 것 열기
    assert handle and handle != wintypes.HANDLE(-1).value
    try:
        with IndexStore(tmp_path / "index.sqlite") as store:
            Indexer(store, FakeEmbedder()).sync([root])
            assert states(store) == {"가.xlsx": ("done", None)}
    finally:
        ctypes.windll.kernel32.CloseHandle(wintypes.HANDLE(handle))


# 짧은 조각의 묶음과 순위


def around(store: IndexStore) -> list[tuple]:
    return store.db.execute("SELECT loc, loc_end, vec IS NOT NULL FROM segments WHERE kind = 'around' ORDER BY id").fetchall()


def test_groups_are_kept_once_over_the_steps(tmp_path, root):
    """여러 단계에 나누어 읽어도 묶음은 한 번씩 적히고, 사람에게 보이는 구간의 수에는 들지 않는다. 다시 읽으면 바뀐 것만 남는다."""
    path = write_pptx(root / "긴 발표.pptx", *(Slide([Box([f"{i}번째 이야기 " + "가나다 " * 60])]) for i in range(100)))
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, FakeEmbedder())
        indexer.sync([root], finish_long=False)
        assert 0 < len(around(store)) < 33
        indexer.sync([root])
        wanted = [(first, last, 1) for first, last, _ in office.read(str(path)).around]
        assert around(store) == wanted and len(wanted) == 33 and any(first <= DOC_STEP < last for first, last, _ in wanted)
        assert store.counts()["segments"] == store.counts()["vectors"] == 100
        write_pptx(path, Slide([Box(["하나"])]), Slide([Box(["둘"])]))
        Indexer(store, FakeEmbedder()).sync([root])
        assert around(store) == [(1, 2, 1)]
        write_pptx(path, Slide([Box(["하나"])]))
        Indexer(store, FakeEmbedder()).sync([root])
        assert around(store) == []


def towards(closeness: float, at: int) -> np.ndarray:
    """검색어(첫 축)와의 코사인이 closeness이고 나머지는 저마다 다른 쪽을 보는 벡터."""
    vector = np.zeros(DIM, np.float32)
    vector[0], vector[at] = closeness, (1 - closeness ** 2) ** .5
    return vector


def ranking(tmp_path, *, grouped: bool) -> IndexStore:
    """발표의 한 장(0.50)이 긴 글(0.45)보다 조금 더 비슷하지만, 앞뒤와 함께 보면(0.20) 그렇지 않다."""
    store = IndexStore(tmp_path / f"{grouped}.sqlite").__enter__()
    number = iter(range(1, DIM))

    def add(name: str, *pieces: float, together: float | None = None) -> None:
        file = store.upsert_file(str(tmp_path / name), "doc", 1, 1.0, next(number), 1)
        for loc, closeness in enumerate(pieces, 1):
            store.add_segment(file, "chunk", "text", loc=loc, text=f"{name} {loc}", vector=towards(closeness, next(number)))
        if together is not None:
            store.add_segment(file, "around", "text", loc=1, loc_end=len(pieces), vector=towards(together, next(number)))
        store.finish(file, "done")

    add("발표.pptx", .1, .5, .1, together=.2 if grouped else None)
    add("긴 글.txt", .45)
    for i in range(80):
        add(f"{i}.txt", .1 + i % 5 * .01)
    store.db.commit()
    return store


def test_a_short_piece_is_ranked_with_what_is_around_it(tmp_path):
    """말 한 마디가 비슷한 짧은 조각은 앞뒤와 함께 잰 점수만큼 내려간다. 보여 주는 자리는 그대로 그 조각이다."""
    query = towards(1, 1)
    for grouped, order in ((False, ["발표.pptx", "긴 글.txt"]), (True, ["긴 글.txt", "발표.pptx"])):
        store = ranking(tmp_path, grouped=grouped)
        try:
            found = Searcher(store).search("", query)
            assert [Path(hit.path).name for hit in found[:2]] == order
            assert {hit.segment for hit in found} == {"chunk"} and next(hit for hit in found if hit.path.endswith("pptx")).loc == 2
            each = Searcher(store).search_each(["가나", "다라"], [query, query])
            assert [Path(hit.path).name for hit in each[:2]] == order and {part.hit.segment for hit in each for part in hit.parts if part.hit} == {"chunk"}
        finally:
            store.__exit__(None, None, None)


def test_what_is_around_never_lifts_a_piece(tmp_path):
    """앞뒤와 함께 본 점수가 더 높아도 조각의 점수보다 올라가지 않고, 묶음이 없는 파일의 점수는 그대로다."""
    store = ranking(tmp_path, grouped=True)
    try:
        store.db.execute("UPDATE segments SET vec = ? WHERE kind = 'around'", (towards(.9, 700).astype(np.float16).tobytes(),))
        searcher = Searcher(store)
        rank = searcher._rank("", towards(1, 1), None, 2, False, None)
        own = {file: max(rank.z[searcher.row_file == file]) for file in rank.best}
        assert {file: z for file, (z, _, _) in rank.best.items()} == own
    finally:
        store.__exit__(None, None, None)


TOGETHER = {("page", "page_image"): {"pages", "scanned_pages", "ocr"}, ("chunk", "around"): {"chunks", "chars", "note", "places"}, ("image",): set(),
            ("ocr",): {"ocr", "ocr_chars"}, ("frame",): {"frames"}, ("audio",): {"sound_windows"}, ("lines", "cells"): {"lines", "cells"}}


def test_every_kind_of_contents_is_checked():
    assert TOGETHER.keys() == IndexStore._READ_TOGETHER.keys()


@pytest.mark.parametrize("kinds, told", TOGETHER.items())
def test_a_file_listed_twice_keeps_what_goes_with_its_contents(tmp_path, kinds, told):
    """한 파일이 두 번 든 색인을 합칠 때, 내용과 그것을 말하는 정보(표와 발표의 자리 이름까지)가 함께 옮겨 간다."""
    path = tmp_path / "가.xlsx"
    path.write_bytes(b"1")
    now = path.stat()
    with IndexStore(tmp_path / "index.sqlite") as store:
        first, second = (store.upsert_file(name, "doc", now.st_size, now.st_mtime, now.st_ino, now.st_dev, old=None) for name in (str(path), str(tmp_path / "가 .xlsx")))
        store.finish(first, "done", info={"kept": "1"} | dict.fromkeys(told, "옛것"))
        for kind in kinds:
            store.add_segment(second, kind, "text", loc=1.0, text=None if kind == "around" else "얼룩말", vector=towards(.5, 1))
        store.finish(second, "partial", info=dict.fromkeys(told, "새것"))
        kept = store.join([first, second], str(path))
        info = json.loads(store.db.execute("SELECT info FROM files WHERE id = ?", (kept,)).fetchone()[0])
        assert kept == first and info == {"kept": "1"} | dict.fromkeys(told, "새것")
        assert {kind for (kind,) in store.db.execute("SELECT kind FROM segments WHERE file = ? AND kind != 'name'", (kept,))} == set(kinds)


# 미리보기


def indexed(tmp_path, root, window, text):  # noqa: F811
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        found = list(hits(store, text).values())
    window.preview.index = tmp_path / "index.sqlite"
    show(window, found, text)
    return found


def drawn(view) -> str:
    return view.text.toPlainText()


def pick(window, name: str) -> None:  # noqa: F811
    window._select(next(i for i, hit in enumerate(window.hits) if hit.path.endswith(name)))
    window.pick()
    assert wait_for(lambda: window.preview._drawn is not None)


def test_preview_goes_to_the_sheet(window, tmp_path, root):  # noqa: F811
    make(root)
    indexed(tmp_path, root, window, "얼룩말 사료")
    pick(window, "예산.xlsx")
    view = window.preview
    assert view.place.text() == "시트 지출" and view.stack.currentWidget() is view.text
    text = drawn(view)
    assert "시트 지출" in text and "얼룩말 사료" in text and "시트 급여 (숨김)" in text
    table = view.text.textCursor().document().rootFrame().childFrames()[0]
    assert table.columns() == 2 and table.cellAt(0, 0).firstCursorPosition().block().text() == "항목"
    marked = {text[mark.cursor.selectionStart():mark.cursor.selectionEnd()] for mark in view.text.extraSelections()}
    assert marked == {"얼룩말", "사료"}
    find = view.text.document().find("얼룩말 사료")
    assert view.text.viewport().rect().intersects(view.text.cursorRect(find))                 # 찾은 줄이 보인다


def test_preview_says_where_the_notes_are(window, tmp_path, root):  # noqa: F811
    make(root)
    indexed(tmp_path, root, window, "인형")
    pick(window, "발표.pptx")
    assert window.preview.place.text() == "슬라이드 2 (메모)"
    assert [line for line in drawn(window.preview).split("\n") if line.startswith("슬라이드")] == ["슬라이드 1", "슬라이드 2", "슬라이드 2 (메모)", "슬라이드 3 (숨김)"]


def test_a_narrow_row_keeps_what_is_beside_the_name(qt):  # noqa: F811
    """좁은 목록에서도 숨긴 시트와 발표자 메모임은 보인다. 긴 이름의 가운데를 줄인다."""
    metrics = QFontMetrics(look.font())
    for place, end in (("시트 지점별 급여와 상여금 지급 내역 (숨김)", " (숨김)"), ("슬라이드 104 (숨김, 메모)", " (숨김, 메모)"), ("슬라이드 4 (메모)", " (메모)")):
        whole = metrics.horizontalAdvance(place)
        assert short_place(metrics, place, whole) == place
        for width in range(metrics.horizontalAdvance("시트…" + end) + 2, whole, 3):
            shown = short_place(metrics, place, width)
            assert shown.endswith(end) and "…" in shown and metrics.horizontalAdvance(shown) <= width, (shown, width)
        assert end.strip()[:2] in short_place(metrics, place, metrics.horizontalAdvance(end))      # 이름이 들어갈 곳이 없으면 이것만
    assert short_place(metrics, "시트 (메모) 모음", metrics.horizontalAdvance("시트 (메")).endswith("…")


def test_changing_the_look_redraws_the_table_where_it_was(window, tmp_path, root):  # noqa: F811
    make(root)
    indexed(tmp_path, root, window, "얼룩말 사료")
    pick(window, "예산.xlsx")
    view = window.preview
    before, at = drawn(view), view.text.verticalScrollBar().value()
    for colors in (look.DARK, look.LIGHT):
        view.paint_with(colors)
        table = view.text.document().rootFrame().childFrames()[0]
        assert table.format().borderBrush().color().name() == look.QColor(colors.line).name()
        assert drawn(view) == before and abs(view.text.verticalScrollBar().value() - at) < 5


def wide(root: Path) -> None:
    """창을 줄이면 찾은 칸이 오른쪽 바깥으로 나가는 표."""
    head = [f"항목 {i}" for i in range(35)]
    write_xlsx(root / "급여.xlsx", Sheet("급여", [head] + [[f"값 {r}-{i}" for i in range(35)] for r in range(30)] + [[f"값 {i}" for i in range(34)] + ["얼룩말특별수당"]]))


def seen(view) -> bool:
    """찾은 첫 낱말의 처음과 끝이 모두 보이는가."""
    marks = view.extraSelections()
    found = marks[0].cursor
    ends = []
    for at in (found.selectionStart(), found.selectionEnd()):
        cursor = QTextCursor(view.document())
        cursor.setPosition(at)
        ends.append(view.viewport().rect().contains(view.cursorRect(cursor).center()))
    return all(ends)


SIZES = ((1350, 700), (670, 600), (900, 460), (1350, 700), (670, 420))


def test_what_was_found_stays_in_view_when_the_window_changes(window, tmp_path, root, qt):  # noqa: F811
    wide(root)
    (root / "긴 글.txt").write_text("가나다 라마바사 " * 400 + "얼룩말특별수당 " + "가나다 라마바사 " * 40, encoding="utf-8")
    indexed(tmp_path, root, window, "얼룩말특별수당")
    for name in ("급여.xlsx", "긴 글.txt"):
        window._select(next(i for i, hit in enumerate(window.hits) if hit.path.endswith(name)))
        window.pick()
        view = window.preview.text
        assert wait_for(lambda: bool(view.extraSelections()) and (window.preview._drawn is not None) == name.endswith("xlsx"))
        for size in SIZES:
            window.resize(*size)
            qt.processEvents()
            assert seen(view), (name, size)


@pytest.mark.parametrize("how", ["wheel", "bar", "press"])
def test_a_place_the_user_moved_from_is_left_alone(window, tmp_path, root, qt, how):  # noqa: F811
    """직접 넘기거나 누른 뒤에는 크기가 바뀌어도, 화면의 색이 바뀌어도 찾은 곳으로 되돌아가지 않는다."""
    wide(root)
    indexed(tmp_path, root, window, "얼룩말특별수당")
    window.resize(1350, 700)
    pick(window, "급여.xlsx")
    view = window.preview.text
    at = QPointF(20, 20)
    if how == "wheel":
        QApplication.sendEvent(view.viewport(), QWheelEvent(at, view.viewport().mapToGlobal(at), QPoint(), QPoint(0, 12000), Qt.MouseButton.NoButton,
                                                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
    elif how == "bar":
        view.verticalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)
        view.horizontalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)
    else:
        QApplication.sendEvent(view.viewport(), QMouseEvent(QEvent.Type.MouseButtonPress, at, view.viewport().mapToGlobal(at), Qt.MouseButton.LeftButton,
                                                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
        view.verticalScrollBar().setValue(0)
    assert view.verticalScrollBar().value() == 0 and not seen(view)
    window.resize(670, 600)
    qt.processEvents()
    window.preview.paint_with(look.DARK)
    assert view.verticalScrollBar().value() == 0 and not seen(view)


def test_a_page_keeps_the_place_when_the_window_changes(qt):  # noqa: F811
    """PDF 쪽은 폭에 맞춰 줄어드므로, 찾은 곳의 높이도 함께 바뀐다."""
    area = PictureArea()
    try:
        area.resize(800, 600)
        area.show()
        page = QImage(1000, 3000, QImage.Format.Format_RGB32)
        area.show_image(page, True, .6)
        for size in ((800, 600), (300, 500), (700, 300)):
            area.resize(*size)
            qt.processEvents()
            line = .6 * area.picture.height() - area.verticalScrollBar().value()
            assert abs(line - area.viewport().height() // 3) <= 1, size
        area.verticalScrollBar().triggerAction(QAbstractSlider.SliderAction.SliderToMinimum)
        area.resize(300, 500)
        qt.processEvents()
        assert area.verticalScrollBar().value() == 0
    finally:
        area.close()


def test_reasons_are_shown(window, tmp_path, root, monkeypatch):  # noqa: F811
    from hangul_files import compound

    monkeypatch.setattr(sheets, "MAX_CHARS", 300)
    write_xlsx(root / "측정.xlsx", Sheet("가", [["얼룩말 몸무게"]] + [[i] for i in range(99)]))
    write_pptx(root / "빈.pptx", Slide())
    (root / "암호.xlsx").write_bytes(compound({"EncryptedPackage": bytes(5000)}))
    (root / "깨짐.pptx").write_bytes(b"broken")
    indexed(tmp_path, root, window, "얼룩말")
    with IndexStore(tmp_path / "index.sqlite") as store:
        assert states(store) == {"측정.xlsx": ("done", None), "암호.xlsx": ("skipped", office.LOCKED), "깨짐.pptx": ("failed", office.UNKNOWN), "빈.pptx": ("skipped", "no text")}
    pick(window, "측정.xlsx")
    view = window.preview
    assert view.place.text() == f"시트 가\n{sheets.MANY_NUMBERS}"
    for name, reason in (("암호.xlsx", office.LOCKED), ("깨짐.pptx", office.UNKNOWN), ("빈.pptx", "글이 없습니다")):
        show(window, [found_name(str(root / name), "doc", size=2048)], name)
        window.move_selection(1)
        assert wait_for(lambda: reason in view.message.text()), name
        assert "파일 이름이 일치합니다." in view.message.text()


def test_only_the_surroundings_of_a_long_table_are_drawn(tmp_path, root, qt):  # noqa: F811
    from PySide6.QtGui import QTextDocument

    write_xlsx(root / "긴 표.xlsx", Sheet("가", [["이름", "값"]] + [[Inline(f"글 {i} " + "가나다 " * 20), i] for i in range(1500)]))
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        total = len(bodies(store, "긴 표.xlsx"))
    shown = office_view.read(tmp_path / "index.sqlite", str(root / "긴 표.xlsx"), total // 2)
    assert shown.above and shown.below and shown.sheets[0].lines[0][1] == "이름\t값"            # 중간부터 그려도 머리글이 있다
    document = QTextDocument()
    places = office_view.draw(document, shown, look.LIGHT)
    text = document.toPlainText()
    assert text.startswith(office_view.MORE_ABOVE) and text.endswith(office_view.MORE_BELOW)
    cursor = QTextCursor(document)
    for number in (total // 2 - office_view.BEFORE, total // 2, total // 2 + office_view.AFTER):
        cursor.setPosition(places[number][0])
        cursor.setPosition(places[number][1], QTextCursor.MoveMode.KeepAnchor)
        line = next(line for at, line in shown.sheets[0].lines if at == number and line.startswith("글"))
        assert line.split("\t")[0].strip() in cursor.selectedText()


@pytest.mark.parametrize("places", [None, "", "x", "{}", "[1]", '[[1]]', '[["a", 2]]', '[[1, null]]'])
def test_places_that_cannot_be_read_are_left_out(places):
    assert office.place_of(office.listed(places), 3) is None and office_view.arrange([(3, "글")], office.listed(places)).sheets[0].label == ""


def test_limits_are_the_same_as_other_documents():
    assert sheets.MAX_CHARS == extractors.MAX_CHUNKS * office.TABLE_SIZE
