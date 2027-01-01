"""DOCX에서 꺼내는 글: 넣은 글, 콘텐츠 컨트롤, 머리말과 꼬리말, 표의 빈 칸 (모델 없이)."""

import re
import tracemalloc

import docx
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from noseout import extractors, hangul
from noseout.indexer import Indexer
from noseout.store import IndexStore
from test_review_fixes import LONG, FakeEmbedder


def xml(body: str):
    return parse_xml(re.sub(r"^<w:\w+", lambda tag: f"{tag[0]} {nsdecls('w')}", body))


def run(text: str) -> str:
    return f"<w:r><w:t xml:space='preserve'>{text}</w:t></w:r>"


def control(content: str, properties: str = "") -> str:
    return f"<w:sdt><w:sdtPr>{properties}</w:sdtPr><w:sdtContent>{content}</w:sdtContent></w:sdt>"


def put(document, body: str) -> None:
    document.element.body.insert(len(document.element.body) - 1, xml(body))


def text_of(document, tmp_path) -> str:
    document.save(tmp_path / "a.docx")
    return extractors.read_text(str(tmp_path / "a.docx"))


def table(document, rows: list[list[str]]):
    made = document.add_table(len(rows), len(rows[0]))
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            made.cell(r, c).text = text
    return made


def test_inserted_text_is_read_and_deleted_text_is_not(tmp_path):
    document = docx.Document()
    change = 'w:id="1" w:author="a" w:date="2027-01-01T00:00:00Z"'
    put(document, f"<w:p>{run('계약 기간은 ')}<w:del {change}><w:r><w:delText>일 년</w:delText></w:r></w:del>"
                  f"<w:ins {change}>{run('이 년')}</w:ins>{run('이다')}</w:p>")
    put(document, f"<w:p><w:moveFrom {change}>{run('옮기기 전 자리')}</w:moveFrom><w:moveTo {change}>{run('옮긴 자리')}</w:moveTo></w:p>")
    assert text_of(document, tmp_path) == "계약 기간은 이 년이다\n옮긴 자리"


def test_comments_are_not_read(tmp_path):
    document = docx.Document()
    paragraph = document.add_paragraph("본문")
    document.add_comment(paragraph.runs, text="메모의 글", author="a", initials="a")
    assert text_of(document, tmp_path) == "본문"


def test_content_controls_are_read_where_they_are(tmp_path):
    document = docx.Document()
    document.add_paragraph("앞")
    put(document, control(f"<w:p>{run('목차의 줄')}</w:p>" + control(f"<w:p>{run('겹친 칸')}</w:p>")))
    put(document, f"<w:p>{run('이름: ')}{control(run('홍길동'))}{control(run('여기를 눌러 입력하세요'), '<w:showingPlcHdr/>')}</w:p>")
    document.add_paragraph("뒤")
    cell = f"<w:tc><w:p>{run('칸')}</w:p></w:tc>"
    put(document, control(f"<w:tbl><w:tblPr/><w:tblGrid/>{control(f'<w:tr>{cell}{control(cell)}</w:tr>')}</w:tbl>"))
    assert text_of(document, tmp_path) == "앞\n목차의 줄\n겹친 칸\n이름: 홍길동\n뒤\n칸\t칸"


def test_headers_and_footers_are_read_once_without_page_numbers(tmp_path):
    document = docx.Document()
    document.add_paragraph("본문")
    section = document.sections[0]
    section.header.paragraphs[0].text = "대외비 계약 번호 A-77"
    table_in_header = section.header.add_table(1, 2, 3_000_000)
    table_in_header.cell(0, 0).text, table_in_header.cell(0, 1).text = "담당", "총무팀"
    number = section.footer.paragraphs[0]._p
    for part in (run("- "), "<w:r><w:fldChar w:fldCharType='begin'/></w:r>", "<w:r><w:instrText> PAGE </w:instrText></w:r>",
                 "<w:r><w:fldChar w:fldCharType='separate'/></w:r>", run("7"), "<w:r><w:fldChar w:fldCharType='end'/></w:r>", run(" -")):
        number.append(xml(part))
    section.footer.add_paragraph("서울시 중구")._p.append(xml(f"<w:fldSimple w:instr=' NUMPAGES '>{run('31')}</w:fldSimple>"))
    document.settings.odd_and_even_pages_header_footer = False
    section.even_page_header.paragraphs[0].text = "켜지 않은 짝수 쪽"
    section.first_page_header.paragraphs[0].text = "물려받은 첫 쪽"
    second = document.add_section()
    second.header.is_linked_to_previous = False
    second.header.paragraphs[0].text = "대외비 계약 번호 A-77"
    second.header.add_table(1, 2, 3_000_000)
    assert "물려받은 첫 쪽" not in text_of(document, tmp_path)
    second.different_first_page_header_footer = True
    lines = text_of(document, tmp_path).split("\n")
    assert lines[0] == "본문" and "켜지 않은 짝수 쪽" not in lines
    assert [line for line in lines[1:] if line] == ["대외비 계약 번호 A-77", "담당\t총무팀", "서울시 중구", "물려받은 첫 쪽"]


def test_blank_cells_show_which_column_a_value_is_in(tmp_path):
    """한글 문서와 같은 글이 된다(extractors.table_lines)."""
    document = docx.Document()
    table(document, [["항목", "전월", "금월"], ["교통비", "", "삼만원"], ["식비", "이만원", ""]])
    text = text_of(document, tmp_path)
    assert text == "항목 | 전월 | 금월\n교통비 | | 삼만원\n식비 | 이만원 |"
    assert extractors.chunks(text) == [text]


def test_full_tables_read_the_same_as_before(tmp_path):
    document = docx.Document()
    table(document, [["항목", "전월"], ["교통비", "삼만원"]])
    assert text_of(document, tmp_path) == "항목\t전월\n교통비\t삼만원"


def test_merged_cells(tmp_path):
    document = docx.Document()
    made = table(document, [["구분", "2026년", "", "비고"], ["", "상반기", "하반기", ""], ["매출", "10억", "", "잠정"]])
    made.cell(0, 1).merge(made.cell(0, 2))
    made.cell(0, 0).merge(made.cell(1, 0))
    assert text_of(document, tmp_path).split("\n") == ["구분 | 2026년 | 2026년 | 비고", "구분 | 상반기 | 하반기 |", "매출 | 10억 | | 잠정"]


def test_rows_that_start_in_a_later_column(tmp_path):
    document = docx.Document()
    made = table(document, [["가", "나", "다"], ["", "라", "마"], ["바", "", "사"]])
    row = made.rows[1]._tr
    row.remove(row.tc_lst[0])
    row.get_or_add_trPr().append(xml("<w:gridBefore w:val='1'/>"))
    assert text_of(document, tmp_path) == "가 | 나 | 다\n| 라 | 마\n바 | | 사"


def test_text_over_the_limit_is_never_built(tmp_path, monkeypatch):
    """작은 파일이 메모리를 다 쓰게 하지 못한다: 제한을 넘는 표는 읽은 데까지만 짠다."""
    document = docx.Document()
    made = table(document, [["가" * 300_000] + [""] * 19, ["끝"] + [""] * 19])
    made.cell(0, 0).merge(made.cell(0, 19))
    whole = text_of(document, tmp_path)
    assert whole.count("가") == 300_000 and "끝" in whole
    monkeypatch.setattr(hangul, "MAX_CHARS", 1000)
    tracemalloc.start()
    try:
        cut = extractors.read_text(str(tmp_path / "a.docx"))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert cut.count("가") == 1000 and "끝" not in cut and peak < 8_000_000


def test_columns_are_limited(tmp_path):
    document = docx.Document()
    made = table(document, [["제목", ""], ["a", ""]])
    made.cell(0, 0)._tc.grid_span = 1_000_000
    assert len(text_of(document, tmp_path)) < 100


def test_only_word_documents_indexed_before_are_read_again(tmp_path):
    root = tmp_path / "문서"
    root.mkdir()
    document = docx.Document()
    document.add_paragraph(LONG)
    document.sections[0].header.paragraphs[0].text = "머리말에만 있는 말"
    document.save(root / "a.docx")
    (root / "b.txt").write_text(LONG, encoding="utf-8")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        # 이 구성요소가 없던 때의 색인
        store.db.execute("UPDATE meta SET value = json_remove(value, '$.\"doc.docx\"') WHERE key = 'components'")
        store.commit()
        indexer = Indexer(store, FakeEmbedder())
        assert indexer.versions.changed_components == ["doc.docx"] and indexer.versions.requeued == 1
        assert store.db.execute("SELECT COUNT(*) FROM segments WHERE kind = 'chunk'").fetchone()[0] >= 2       # 다시 읽기 전에도 찾아진다
        assert [path.rsplit("\\")[-1] for path in indexer.sync([root]).results] == ["a.docx"]
        assert store.db.execute("SELECT COUNT(*) FROM fts WHERE fts MATCH '\"머리말에만\"'").fetchone()[0] == 1
        assert Indexer(store, FakeEmbedder()).versions.requeued == 0
