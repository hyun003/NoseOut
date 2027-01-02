"""DOCX에서 꺼내는 글: 넣은 글, 콘텐츠 컨트롤, 머리말과 꼬리말, 표의 빈 칸 (모델 없이)."""

import re
import sys
import tracemalloc
import zipfile

import docx
import pytest
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from noseout import docx_text, extractors, hangul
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


CHANGE = 'w:id="1" w:author="a" w:date="2027-01-01T00:00:00Z"'


def cell(text: str, merge: str = "") -> str:
    return f"<w:tc><w:tcPr>{merge}</w:tcPr><w:p>{run(text) if text else ''}</w:p></w:tc>"


def rows(*lines: str) -> str:
    return f"<w:tbl><w:tblPr/><w:tblGrid/>{''.join(f'<w:tr>{line}</w:tr>' for line in lines)}</w:tbl>"


def test_rows_deleted_while_tracking_changes_are_not_read(tmp_path):
    gone, start, more = f"<w:trPr><w:del {CHANGE}/></w:trPr>", "<w:vMerge w:val='restart'/>", "<w:vMerge/>"
    document = docx.Document()
    put(document, rows(cell("항목") + cell("금액"), gone + cell("지운 항목") + cell("삼만원"), cell("식비") + cell("이만원")))
    assert text_of(document, tmp_path) == "항목\t금액\n식비\t이만원"
    # 세로로 합친 칸은 지운 줄을 건너 이어지고, 시작이 지운 줄이었으면 남은 줄에서 새로 시작한다
    document = docx.Document()
    put(document, rows(cell("교통", start) + cell("버스"), gone + cell("", more) + cell("택시"), cell("", more) + cell("기차")))
    assert text_of(document, tmp_path) == "교통\t버스\n교통\t기차"
    document = docx.Document()
    put(document, rows(gone + cell("지운 제목", start) + cell("가"), cell("", more) + cell("나"), cell("끝") + cell("다")))
    assert text_of(document, tmp_path) == "| 나\n끝 | 다"


def test_a_filled_control_is_read_even_if_the_guide_mark_is_left_off(tmp_path):
    document = docx.Document()
    for value, text in (("0", "홍길동"), ("false", "김하나"), ("off", "이둘"), ("1", "안내문 하나"), ("true", "안내문 둘")):
        put(document, f"<w:p>{control(run(text), f'<w:showingPlcHdr w:val=\"{value}\"/>')}</w:p>")
    assert text_of(document, tmp_path).split() == ["홍길동", "김하나", "이둘"]


NAMES = ('xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" xmlns:v="urn:schemas-microsoft-com:vml" '
         'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape"')


def box(content: str) -> str:
    """Word가 적는 글상자: 새 방식과 옛 방식으로 두 번."""
    inner = f"<w:txbxContent>{content}</w:txbxContent>"
    return (f"<w:r><mc:AlternateContent {NAMES}><mc:Choice Requires='wps'><w:drawing><wps:wsp><wps:txbx>{inner}</wps:txbx></wps:wsp></w:drawing></mc:Choice>"
            f"<mc:Fallback><w:pict><v:shape><v:textbox>{inner}</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>")


def test_text_boxes_are_read_once_after_their_paragraph(tmp_path):
    document = docx.Document()
    old = f"<w:r><w:pict {NAMES}><v:shape><v:textbox><w:txbxContent><w:p>{run('옛 글상자')}</w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
    put(document, f"<w:p>{run('문장의 앞 ')}{box(f'<w:p>{run('상자의 글')}{box(f'<w:p>{run('안쪽 상자')}</w:p>')}</w:p>')}{run('문장의 뒤')}</w:p>")
    put(document, f"<w:p>{old}</w:p>")
    put(document, f"<w:p><w:del {CHANGE}>{box(f'<w:p>{run('지운 상자')}</w:p>')}</w:del></w:p>")
    put(document, rows(cell("가") + f"<w:tc><w:p>{run('나')}{box(f'<w:p>{run('칸의 상자')}</w:p>')}</w:p></w:tc>"))
    assert [line for line in text_of(document, tmp_path).split("\n") if line] == [
        "문장의 앞 문장의 뒤", "상자의 글", "안쪽 상자", "옛 글상자", "가\t나 칸의 상자"]


def test_a_box_inside_a_box_is_read_where_it_is_and_only_one_way_of_a_drawing(tmp_path):
    def way(name: str, content: str) -> str:
        return f"<mc:{name}>{content}</mc:{name}>"

    def frame(content: str) -> str:
        return f"<w:txbxContent>{content}</w:txbxContent>"

    def paragraph(text: str, drawn: str = "") -> str:
        return f"<w:p>{run(text)}{drawn}</w:p>"

    document = docx.Document()
    inner = f"<w:r><mc:AlternateContent>{way('Choice', '<w:drawing/>')}{way('Fallback', f'<w:pict>{frame(paragraph("안"))}</w:pict>')}</mc:AlternateContent></w:r>"
    first = f"<w:drawing>{frame(paragraph('하나', inner) + paragraph('하나의 끝'))}<v:g>{frame(paragraph('둘'))}</v:g></w:drawing>"
    nested = f"<mc:AlternateContent>{way('Choice', first)}{way('Fallback', frame(paragraph('옛 방식')))}</mc:AlternateContent>"
    drawn = f"<w:r {NAMES}><mc:AlternateContent>{way('Choice', '<v:g/>')}{way('Choice', f'<v:g>{nested}</v:g>')}{way('Fallback', nested)}</mc:AlternateContent></w:r>"
    put(document, paragraph("앞", drawn + run(" 이어짐") + f"<w:r><w:pict {NAMES}>{frame(paragraph('셋'))}</w:pict></w:r>"))
    assert text_of(document, tmp_path) == "앞 이어짐\n하나\n안\n하나의 끝\n둘\n셋"


@pytest.mark.parametrize("shape", ["beside", "between", "nested"])
def test_what_is_not_a_box_is_not_taken_out_of_a_drawing(tmp_path, shape):
    """QA에서 나온 것: 그림 안의 태그를 하나씩 꺼내면 꺼낼 때마다 이름공간의 주소를 새로 펼쳐, 작은 파일이 몇 분 걸렸다. 시간 대신 부른 횟수를 센다."""
    def calls(count: int) -> int:
        other = "<a:x/>" * count
        inside = {"beside": f"{other}<w:txbxContent><w:p>{run('글')}</w:p></w:txbxContent>",
                  "between": f"<w:txbxContent>{other}<w:p>{run('글')}</w:p></w:txbxContent>{other}",
                  "nested": f"<a:g>{other}<w:txbxContent><w:p><w:r><w:pict>{other}<w:txbxContent><w:p>{run('글')}</w:p></w:txbxContent></w:pict></w:r></w:p></w:txbxContent></a:g>"}[shape]
        document = docx.Document()
        put(document, f"<w:p xmlns:a='urn:{'a' * 5000}'><w:r><w:pict>{inside}</w:pict></w:r></w:p>")
        made = [0]

        def count_calls(_frame, event, _what):
            made[0] += event in ("call", "c_call")

        sys.setprofile(count_calls)
        try:
            text, note = docx_text.read(document)
        finally:
            sys.setprofile(None)
        assert text.split() == ["글"] and note is None
        return made[0]

    assert calls(4000) < calls(40) * 1.5


def test_boxes_in_boxes_are_looked_for_once(monkeypatch):
    """글상자를 읽을 때마다 그 안을 처음부터 다시 훑으면 겹친 만큼 느려진다."""
    def looked(depth: int) -> int:
        document = docx.Document()
        around = "<w:p><w:r><w:pict><w:txbxContent>", "</w:txbxContent></w:pict></w:r></w:p>"
        put(document, around[0] * depth + "<w:p><w:r><w:pict>" + "<w:txbxContent/>" * 2000 + "</w:pict></w:r></w:p>" + around[1] * depth)
        budgets = []
        monkeypatch.setattr(extractors, "Budget", lambda *args: budgets.append(Budget(*args)) or budgets[-1])
        docx_text.read(document)
        return hangul.MAX_WORK - budgets[0].left

    Budget = extractors.Budget
    assert 2000 <= looked(25) < looked(1) * 1.5


def with_notes(document, kind: str, texts: dict[int, str], blob: bytes | None = None) -> None:
    body = "".join(f"<w:{kind} w:id='{number}'><w:p><w:r><w:{kind}Ref/></w:r>{run(text)}</w:p></w:{kind}>" for number, text in texts.items())
    line = f"<w:{kind} w:type='separator' w:id='-1'><w:p>{run('줄')}</w:p></w:{kind}>"
    blob = blob or f"<w:{kind}s {nsdecls('w')}>{line}{body}</w:{kind}s>".encode()
    document.part.relate_to(Part(PackURI(f"/word/{kind}s.xml"), f"application/vnd.openxmlformats-officedocument.wordprocessingml.{kind}s+xml", blob,
                                 document.part.package), f"http://schemas.openxmlformats.org/officeDocument/2006/relationships/{kind}s")


def test_footnotes_follow_their_paragraph_and_endnotes_come_last(tmp_path):
    def mark(kind: str, number: int) -> str:
        return f"<w:r><w:{kind}Reference w:id='{number}'/></w:r>"

    document = docx.Document()
    put(document, f"<w:p>{run('첫 문단')}{mark('footnote', 2)}{mark('endnote', 2)}{run('의 끝')}</w:p>")
    put(document, f"<w:p>{run('둘째 문단')}<w:del {CHANGE}>{mark('footnote', 3)}</w:del></w:p>")
    put(document, rows(cell("가") + f"<w:tc><w:p>{run('나')}{mark('footnote', 4)}</w:p></w:tc>", cell("다") + cell("라")))
    with_notes(document, "footnote", {2: "각주의 글", 3: "지운 각주", 4: "표의 각주", 5: "아무도 가리키지 않는 각주"})
    with_notes(document, "endnote", {2: "미주의 글"})
    assert text_of(document, tmp_path) == "첫 문단의 끝\n각주의 글\n둘째 문단\n가\t나\n다\t라\n표의 각주\n미주의 글"
    broken = docx.Document()
    put(broken, f"<w:p>{run('본문')}{mark('footnote', 2)}</w:p>")
    with_notes(broken, "footnote", {}, b"<w:footnotes")
    assert text_of(broken, tmp_path) == "본문"
    with open(tmp_path / "a.docx", "rb") as file:
        assert extractors.docx_text(file)[1] == hangul.DAMAGED           # 각주를 읽지 못했다고 알린다
    missing = docx.Document()
    put(missing, f"<w:p>{run('본문')}{mark('footnote', 2)}</w:p>")
    missing.save(tmp_path / "b.docx")
    with open(tmp_path / "b.docx", "rb") as file:
        assert extractors.docx_text(file) == ("본문", hangul.DAMAGED)


def test_two_parts_with_one_name_are_told(tmp_path):
    document = docx.Document()
    put(document, f"<w:p>{run('본문')}</w:p>")
    document.save(tmp_path / "a.docx")
    with zipfile.ZipFile(tmp_path / "a.docx") as archive:
        body = archive.read("word/document.xml")
    for again, note in ((body, None), (body.replace("본문".encode(), "다른 글".encode()), hangul.DAMAGED)):
        document.save(tmp_path / "a.docx")
        with pytest.warns(UserWarning), zipfile.ZipFile(tmp_path / "a.docx", "a") as archive:
            archive.writestr("word/document.xml", again)
        with open(tmp_path / "a.docx", "rb") as file:
            assert extractors.docx_text(file)[1] == note


def test_a_table_inside_a_cell_keeps_its_lines(tmp_path):
    """한글 문서와 같은 글이 된다."""
    inner = rows(cell("상반기") + cell("10억"), cell("하반기") + cell(""))
    one = rows(cell("한 줄"))
    document = docx.Document()
    put(document, rows(cell("매출") + f"<w:tc><w:p>{run('단위: 원')}</w:p>{inner}<w:p/></w:tc>" + cell("잠정"), cell("비용") + f"<w:tc>{one}<w:p/></w:tc>" + cell("")))
    assert text_of(document, tmp_path) == "매출 |\n단위: 원\n상반기 | 10억\n하반기 |\n| 잠정\n비용 | 한 줄 |"
    deep = "<w:p/>"
    for number in range(40):
        deep = rows(f"<w:tc><w:p>{run(f'{number}겹')}</w:p>{deep}<w:p/></w:tc>")
    document = docx.Document()
    put(document, deep)
    document.save(tmp_path / "b.docx")
    with open(tmp_path / "b.docx", "rb") as file:
        text, note = extractors.docx_text(file)
    assert "39겹" in text and "20겹" in text and "0겹" not in text.split() and note == hangul.DEEP


def test_the_index_says_why_the_blanks_of_a_huge_table_are_missing(tmp_path, monkeypatch):
    root = tmp_path / "문서"
    root.mkdir()
    document = docx.Document()
    document.add_paragraph(LONG)
    table(document, [["항목", "전월", "금월"], ["교통비", "", "삼만원"]])
    document.save(root / "a.docx")

    def note() -> str | None:
        with IndexStore(tmp_path / "index.sqlite") as store:
            store.db.execute("UPDATE files SET state = 'pending'")
            store.commit()
            Indexer(store, FakeEmbedder()).sync([root])
            return store.info(1).get("note")

    assert note() is None
    monkeypatch.setattr(hangul, "MAX_GRID", 5)
    assert note() == hangul.WIDE


def test_building_a_table_can_be_stopped(tmp_path):
    document = docx.Document()
    line = "".join(cell("가") for _ in range(60))
    put(document, rows(*[line] * 200))
    document.save(tmp_path / "a.docx")
    with open(tmp_path / "a.docx", "rb") as file, pytest.raises(extractors.Stopped):
        extractors.docx_text(file, lambda: True)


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
