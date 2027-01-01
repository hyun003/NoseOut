"""문서·PDF·이미지에서 내용 꺼내기 (모델 없이)."""

import time

import pytest

from noseout import extractors


def test_chunks_short_text_is_one_chunk():
    assert extractors.chunks("  hello \t world  ") == ["hello world"]
    assert extractors.chunks("   ") == []


def test_chunks_overlap_and_size():
    words = [f"word{i}" for i in range(2000)]
    text = " ".join(words)
    pieces = extractors.chunks(text)
    assert len(pieces) > 1
    assert all(len(p) <= extractors.CHUNK_SIZE for p in pieces)
    # 겹침: 다음 조각은 앞 조각 끝부분의 단어로 시작한다
    for a, b in zip(pieces, pieces[1:]):
        assert b.split()[0] in a.split()[-40:]
    # 빠지는 단어가 없다
    seen = set(" ".join(pieces).split())
    assert seen == set(words)
    # 단어 중간에서 끊지 않는다
    assert all(p.split()[0] in words and p.split()[-1] in words for p in pieces)


def test_chunks_limit():
    assert len(extractors.chunks("lorem ipsum " * 5000, limit=3)) == 3


def test_read_text_encodings(tmp_path):
    (tmp_path / "a.txt").write_bytes("주차 요금".encode("cp949"))
    (tmp_path / "b.txt").write_bytes("﻿요금 BOM".encode("utf-8"))
    (tmp_path / "c.txt").write_text("UTF-16 메모", encoding="utf-16")
    assert extractors.read_text(str(tmp_path / "a.txt")) == "주차 요금"
    assert extractors.read_text(str(tmp_path / "b.txt")) == "요금 BOM"
    assert extractors.read_text(str(tmp_path / "c.txt")) == "UTF-16 메모"


def merged_tables(path, columns=6, rows=5, width=3):
    """가로·세로·둘 다 합친 칸, 빈 칸, 앞뒤가 빈 줄, 칸 안의 여러 문단과 표가 섞인 문서."""
    import docx
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    document = docx.Document()
    document.add_paragraph("표 앞의 글")
    for shape in range(4):
        table = document.add_table(rows, columns)
        for r in range(rows):
            for c in range(columns):
                table.cell(r, c).text = "" if (r + c + shape) % 5 == 0 else f"표{shape} {r}줄 {c}칸"
        if shape & 1:
            table.cell(0, 0).merge(table.cell(0, width)).add_paragraph("가로로 합침")
        if shape & 2:
            table.cell(1, 1).merge(table.cell(rows - 1, 2)).add_paragraph("둘 다 합침")
            table.cell(1, 4).merge(table.cell(3, 4))
    table = document.add_table(3, 3)
    for r in range(3):
        for c in range(3):
            table.cell(r, c).text = f"{r}{c}"
    row = table.rows[1]._tr
    row.remove(row.tc_lst[0])                 # 둘째 열에서 시작하는 줄
    before = OxmlElement("w:gridBefore")
    before.set(qn("w:val"), "1")
    row.get_or_add_trPr().append(before)
    table.cell(1, 1).merge(table.cell(2, 1))
    table.cell(0, 0).add_table(1, 1).cell(0, 0).text = "안의 표"
    document.save(path)
    return document


@pytest.mark.parametrize("columns, width", [(6, 3), (63, 62)])
def test_tables_read_the_same_text_as_before(tmp_path, columns, width):
    """제한 안의 표는 전에 읽던 글과 글자 하나까지 같다: 색인을 다시 만들지 않아도 되고 검색 순위도 그대로다."""
    path = tmp_path / "표.docx"
    document = merged_tables(path, columns, width=width)
    before = [p.text for p in document.paragraphs]
    before += ["\t".join(cell.text for cell in row.cells) for table in document.tables for row in table.rows]
    assert extractors.read_text(str(path)) == "\n".join(before)


def test_table_size_is_limited(tmp_path, monkeypatch):
    path = tmp_path / "표.docx"
    merged_tables(path)
    whole = extractors.read_text(str(path))
    assert whole.count("표1 0줄 0칸") + whole.count("가로로 합침") >= 4
    monkeypatch.setattr(extractors, "MAX_TABLE_COLUMNS", 2)
    assert extractors.read_text(str(path)).count("가로로 합침") < whole.count("가로로 합침")
    monkeypatch.undo()
    monkeypatch.setattr(extractors, "MAX_TABLE_CHARS", 300)
    cut = extractors.read_text(str(path))
    assert whole.startswith(cut) and len(cut) <= 300 + len("표 앞의 글\n") + 1


def test_table_text_over_the_limit_is_never_built(tmp_path, monkeypatch):
    """제한을 넘는 글은 만들었다가 자르지 않고 처음부터 만들지 않는다. 잘린 글은 다 읽은 글의 앞부분이다."""
    import tracemalloc

    import docx

    path, columns, size = tmp_path / "표.docx", 20, 300_000
    document = docx.Document()
    table = document.add_table(2, columns)
    table.cell(0, 0).merge(table.cell(0, columns - 1)).text = "가" * size
    table.cell(1, 0).text = "끝"
    document.save(path)
    whole = extractors.read_text(str(path))
    assert whole.count("가") == columns * size and "끝" in whole
    for limit in (size + 1, 3 * size, columns * (size + 1) - 2, columns * (size + 1) - 1, columns * (size + 1) + 1):
        monkeypatch.setattr(extractors, "MAX_TABLE_CHARS", limit)
        cut = extractors.read_text(str(path))
        assert whole.startswith(cut) and min(limit, len(whole)) - len(cut) in (0, 1)      # 줄바꿈 한 자리까지만 다르다
    monkeypatch.setattr(extractors, "MAX_TABLE_CHARS", 2 * size)
    tracemalloc.start()
    try:
        extractors.read_text(str(path))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2 * columns * size          # 다 만들면 글자마다 2바이트에 이어 붙인 사본까지 든다


def test_html_and_docx(test_data):
    page = extractors.read_text(str(test_data / "documents" / "kickoff_meeting.html"))
    assert "Project Aurora kickoff meeting" in page and "offline mode" in page
    assert "console.log" not in page and "font-family" not in page
    invoice = extractors.read_text(str(test_data / "documents" / "invoice_INV-4821.docx"))
    assert "INVOICE INV-4821" in invoice
    assert "Web hosting (12 months)\t$480.00" in invoice   # 표도 읽는다


@pytest.mark.parametrize("source", [
    "<!DOCTYPE html><html><head><meta charset=utf-8><title>탭 제목</title><body><p>보이는 본문</p></body></html>",
    "<!DOCTYPE html><meta charset=utf-8><style>p { color: 코드 }</style><p>보이는 본문",
    "<head><title>탭 제목</title><link rel=stylesheet href=a.css><h1>보이는 본문</h1>",
    "<html><head><title>탭 제목</title>보이는 본문</html>",
    "<HTML><HEAD><TITLE>탭 제목</TITLE><STYLE>p { color: 코드 }</STYLE><BODY>보이는 본문",
    "<head><script>if (a < b) document.write('<p>코드</p>')</script><p>보이는 본문</p><script>코드</script>",
    "<head><noscript><p>코드</p></noscript><template><p>코드</p></template><p>보이는 본문</p>",
    "<head><title>탭 제목</title></head><head><body>보이는 본문<style>코드</style>",
    "<head><script src=a.js /></script><body>보이는 본문<script/>코드</script>",
    "<head><script>코드</script></script><body>보이는 본문</style>",
], ids=["no-end-head", "no-head", "flow-tag", "bare-text", "upper-case", "script", "noscript-template", "two-heads",
        "self-closed-script", "stray-end-tags"])
def test_html_body_is_found_without_the_optional_tags(tmp_path, source):
    """</head>·<body>는 생략할 수 있다. 브라우저에 보이는 글만 나오고 탭 제목, script·style 안은 나오지 않는다."""
    path = tmp_path / "a.html"
    path.write_text(source, encoding="utf-8")
    assert extractors.read_text(str(path)).split() == ["보이는", "본문"]


def test_html_with_a_closed_head_reads_as_before(tmp_path):
    path = tmp_path / "a.html"
    path.write_text("<html><head><title>제목</title><style>코드</style></head><body><h1>하나</h1><p>둘 <b>셋</b></p>"
                    "<script>코드</script><ul><li>넷</ul></body></html>", encoding="utf-8")
    assert extractors.read_text(str(path)).split() == ["하나", "둘", "셋", "넷"]


@pytest.mark.parametrize("source, text", [
    ("<head><script/>숨김<script>foo</script></head><p>내용", "내용"),
    ("<head><style/>숨김<style>bad</style></head><p>내용", "내용"),
    ("<head><SCRIPT src='a>b.js' />숨김</script></head><p>내용", "내용"),
    ("<body><p>앞<script src=a.js/>숨김 <p>숨김</p> 1<2 <script>foo</script><p>뒤", "앞 뒤"),
    ("<head><template><template>속</template>숨김</template><p>본문", "본문"),
    ("<head><template><template/>속</template>숨김</template><p>본문", "본문"),
    ("<head><title/>숨김</title><p>본문", "본문"),
    ("<head><template><template>속</head><body>본문", "본문"),                      # 닫지 않은 것이 본문까지 가리지 않는다
    ("<head><template><body>가림</body></template></head><p>본문", "본문"),         # 그 안의 body는 본문이 아니다
    ("<head><template></head><p>가림</p><script>코드</script></template><p>본문", "본문"),
    ("<body><template>가림<script>코드</script></template>본문", "본문"),           # 본문에서도 보이지 않는다
    ("<p>앞<template><p>가림<template>속</template>가림</template>뒤</template>끝", "앞 뒤 끝"),
    ("<p>앞<template>닫지 않음<p>본문", "앞 닫지 않음 본문"),
    ("<head><template><noscript>가림</template><p>본문", "본문"),
    ("<head><template>가림", ""),
    ("<head><noscript><template>가림</template>가림</noscript><p>본문", "본문"),
    ("<div><template shadowrootmode=open><p>보임</p></template>본문</div>", "보임 본문"),
    ("<head><script src='a.js'/><title>제목</title></head><p>본문", "본문"),       # 닫는 태그가 없으면 나머지를 버리지 않는다
    ("<p>앞<script>x</script><script/>뒤", "앞 뒤"),
    ("<p>앞<svg><style/><text>그림 속</text></svg>뒤<style>x</style>", "앞 그림 속 뒤"),       # SVG에서는 정말 닫힌 태그다
])
def test_html_reads_only_what_a_browser_shows(tmp_path, source, text):
    page = tmp_path / "page.html"
    page.write_text(source, encoding="utf-8")
    assert extractors.read_text(str(page)).split() == text.split()


@pytest.mark.parametrize("piece", ["<script/>", "<style/>가", "<template>", "<template/>", "</template>", "<svg>"])
def test_broken_html_takes_linear_time(piece):
    def seconds(count):
        started = time.process_time()
        extractors._html_text("<head>" + piece * count + "</script></style>")
        return time.process_time() - started

    seconds(100)
    assert seconds(32_000) < 40 * max(seconds(2_000), 0.01)      # 16배 길어졌다


def test_pdf_text_pages(test_data, tmp_path):
    pages, total, title = extractors.pdf_pages(str(test_data / "documents" / "lease_agreement.pdf"), tmp_path)
    assert total == 3 and title == "Residential Lease - 48 Maple Street"
    assert [p.number for p in pages] == [1, 2, 3]
    assert all(p.image_path is None for p in pages)
    assert "SECTION 7. PETS" in pages[1].text


@pytest.mark.parametrize("text, own", [
    ("지하 주차장 바닥을 3월에\n다시 칠합니다", "지하 주차장 바닥을 3월에\n다시 칠합니다"),
    ("- 4 -", ""), ("", ""), ("목차", ""), ("1234 5678 90 11 12 13 14 15\n16 17 18", "")])
def test_short_page_has_words_of_its_own(text, own):
    """쪽 번호나 제목만으로는 글이 아니다. 머리글은 tests/test_pdf_pages.py에서 본다."""
    assert extractors._own_text(extractors.Page(1, text, "page-1.png", ([], text.splitlines(), [])), {}) == own


def test_pdf_scanned_page_is_rendered(test_data, tmp_path):
    pages, total, _ = extractors.pdf_pages(str(test_data / "documents" / "엘리베이터_점검_안내.pdf"), tmp_path)
    assert total == 1 and pages[0].text == ""
    from PIL import Image

    with Image.open(pages[0].image_path) as image:
        assert max(image.size) == extractors.RENDER_PIXELS


def test_bad_pdf(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4 broken")
    with pytest.raises(extractors.ExtractError):
        extractors.pdf_pages(str(bad), tmp_path)


def test_image_info(test_data):
    rotated = extractors.image_info(str(test_data / "pictures" / "IMG_0042.jpg"))
    assert (rotated.width, rotated.height) == (600, 800)          # 저장은 800×600, EXIF 회전 적용
    assert rotated.taken == "2026:05:17 14:03:00"
    heic = extractors.image_info(str(test_data / "pictures" / "sunset_beach.heic"))
    assert (heic.width, heic.height) == (1200, 800)
    with pytest.raises(extractors.ExtractError, match="small image"):
        extractors.image_info(str(test_data / "pictures" / "app_icon.png"))
