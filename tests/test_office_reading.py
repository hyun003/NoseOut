"""엑셀과 파워포인트의 글 읽기, 깨진 파일과 일부러 만든 파일. 시험 파일은 코드로 만든다(office_files)."""

import re
import sys
import tracemalloc
import zipfile
from pathlib import Path

import pytest

from hangul_files import compound
from noseout import extractors, formats, hangul, office, sheets, slides
from noseout.extractors import ExtractError, LeftOut, Stopped
from office_files import Box, Chart, Formula, Grid, Inline, Sheet, Slide, Smart, Styled, box, column, deck, pack, relations, slide_xml, workbook, write_pptx, write_xlsx

ROWS = [["품명", "수량"], ["접착제", 6], ["장갑", 40]]


def found(path: Path) -> dict[str, str]:
    """자리 → 거기서 읽은 글."""
    reading = office.read(str(path))
    return {label: "\n".join(office.own_text(piece.text) for number, piece in enumerate(reading.pieces, 1)
                             if office.place_of([list(place) for place in reading.places], number) == label) for _, label in reading.places}


def read_or_reason(path: Path) -> office.Reading | str:
    """읽은 것, 아니면 까닭. 다른 예외와 예상하지 못한 오류는 시험을 실패하게 한다."""
    try:
        return office.read(str(path))
    except ExtractError as error:
        assert office.UNEXPECTED not in str(error)
        return str(error)


def peak(path: Path) -> tuple[office.Reading | str, int]:
    tracemalloc.start()
    try:
        return read_or_reason(path), tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


# 숫자의 모양


@pytest.mark.parametrize("code, value, shown", [
    ("General", 1234567.0, "1234567"), ("General", 0.1 + 0.2, "0.3"), ("General", 1012345678.0, "1012345678"),
    ("#,##0", 1234567.4, "1,234,567"), ("#,##0원", 12000, "12,000원"), ('"₩"#,##0', 5500, "₩5,500"), ("[$₩-412]#,##0", -5500, "-₩5,500"),
    ("#,##0;[Red]-#,##0", -1200, "-1,200"), ("#,##0;(#,##0)", -1200, "(1,200)"), ('#,##0;-#,##0;"-"', 0, "-"),
    ("0%", 0.035, "4%"), ("0.0%", 0.035, "3.5%"), ("0.00", 2.5, "2.50"), ("#,##0,", 1234567, "1,235"), ("00-0000", 123456, "12-3456"), ("000", 7, "007"),
    ("yyyy-mm-dd", 45672, "2025-01-15"), ('yyyy"년" m"월" d"일"', 45672, "2025년 1월 15일"), ("m/d", 45672, "1/15"), ("yyyy-mm-dd(aaa)", 45672, "2025-01-15(수)"),
    ("h:mm", 0.75, "18:00"), ("AM/PM h:mm", 0.75, "오후 6:00"), ("yyyy-mm-dd h:mm", 45672.5, "2025-01-15 12:00"), ("[h]:mm", 1.5, "36:00"), ("mm:ss", 0.001, "01:26"),
    ("yyyy-mm-dd", 59, "1900-02-28"), ("yyyy-mm-dd", 61, "1900-03-01"), ("yyyy-mm-dd", -5, "-5"), ("yyyy-mm-dd", 1e12, "1000000000000"),
    ("0.00E+00", 12345, "1.23E+04"), ("# ?/?", 0.5, "0.5"), ("[>=1000]#,##0;0", 5, "5"), ('"', 3, ""), ("[", 3, "["), ("0" * 300, 3, "3"), (";;;", 5, ""),
])
def test_numbers_look_like_the_screen(code, value, shown):
    assert formats.shower(code)(float(value)) == shown


@pytest.mark.parametrize("number, value, shown", [(3, 1200, "1,200"), (9, 0.5, "50%"), (10, 0.035, "3.50%"), (14, 45672, "2025-01-15"), (20, 0.75, "18:00"),
                                                   (31, 45672, "2025년 01월 15일"), (38, -1200, "-1,200"), (42, 5500, "₩5,500"), (56, 45672, "2025-01-15"), (57, 45672, "2025年 01月 15日")])
def test_formats_that_are_only_numbers_in_the_file(number, value, shown):
    """코드 없이 번호만 저장되는 서식."""
    assert formats.shower(formats.BUILT_IN[number])(float(value)) == shown


def test_a_1904_workbook_counts_days_from_1904(tmp_path):
    rows = [["날짜", "일"], [Styled(44210, "yyyy-mm-dd"), "개교기념일"]]
    assert found(write_xlsx(tmp_path / "a.xlsx", Sheet("일정", rows), date1904=True))["시트 일정"].endswith("2025-01-15\t개교기념일")
    assert found(write_xlsx(tmp_path / "b.xlsx", Sheet("일정", rows)))["시트 일정"].endswith("2021-01-14\t개교기념일")


# 엑셀


def test_every_kind_of_cell(tmp_path):
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("예산", [
        ["항목", "금액", "비율", "날짜", "확인"],
        ["인쇄비", Styled(350000, "#,##0원"), Styled(0.125, "0.0%"), Styled(45672, "yyyy-mm-dd"), True],
        [Inline("바로 적은 글"), Formula("SUM(B2:B9)", 350000), None, Formula('"합"&"계"', "합계")],
        ["줄이\n바뀐  칸", "_x000D_끝_x0041_"]]))
    assert found(path) == {"시트 예산": "항목\t금액\t비율\t날짜\t확인\n인쇄비\t350,000원\t12.5%\t2025-01-15\tTRUE\n바로 적은 글\t350000\t\t합계\n줄이 바뀐 칸\t끝A"}


def test_formulas_are_not_read_and_errors_are_left_out(tmp_path):
    sheet = Sheet("가", xml='<row r="1"><c r="A1" t="e"><f>VLOOKUP("비밀",A:B,2,0)</f><v>#N/A</v></c><c r="B1" t="str"><f>"가"</f><v>결과</v></c>'
                          '<c r="C1" t="str"><f>"아직 셈하지 않은 수식"</f></c></row>')
    assert found(write_xlsx(tmp_path / "a.xlsx", sheet)) == {"시트 가": "결과"}


def test_reading_aids_and_runs(tmp_path):
    parts = workbook([Sheet("가", xml='<row><c t="s"><v>0</v></c></row>')])
    parts["xl/sharedStrings.xml"] = "<sst><si><r><t>굵은</t></r><r><t> 글</t></r><rPh><t>후리가나</t></rPh></si></sst>"
    assert found(pack(tmp_path / "a.xlsx", parts)) == {"시트 가": "굵은 글"}


def test_sheets_in_order_hidden_ones_and_empty_ones(tmp_path):
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("둘째", [["긴 시트"]] * 50), Sheet("첫째", [["짧은 시트"]]), Sheet("급여", [["연봉"]], state="hidden"),
                      Sheet("아주 숨김", [["금고"]], state="veryHidden"), Sheet("내년 계획"), Sheet("Sheet6"))
    assert list(found(path)) == ["시트 둘째", "시트 첫째", "시트 급여 (숨김)", "시트 아주 숨김 (숨김)", "시트 내년 계획"]


def test_header_is_repeated_when_a_table_is_cut(tmp_path):
    rows = [["2026년 재고"], ["품명", "수량", "자리"]] + [[f"물건 {i}", i, "창고 안쪽 선반"] for i in range(200)]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("재고", rows))))
    assert len(reading.pieces) > 5
    assert reading.pieces[0].text.startswith("재고\n\n2026년 재고\n품명\t수량\t자리\n물건 0\t0\t창고")
    for piece in reading.pieces[1:]:
        assert piece.text.startswith("재고\n품명\t수량\t자리\n\n물건 ") and not office.own_text(piece.text).startswith("재고")
        assert len(piece.text) < office.TABLE_SIZE + 100 and piece.spoken.startswith("재고\n품명: 물건 ")
    assert "\n".join(office.own_text(piece.text) for piece in reading.pieces).count("물건") == 200          # 빠지거나 겹치는 줄이 없다


def test_a_second_table_gets_its_own_header(tmp_path):
    rows = ROWS + [None, ["이름", "전화"]] + [[f"사람 {i}", 1000 + i] for i in range(100)]
    last = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows)))).pieces[-1]
    assert last.text.startswith("가\n이름\t전화\n\n")


def test_merged_names_stay_with_their_rows(tmp_path):
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("가", [["부서", "이름", "점수"], ["영업부", "박서준", 3], [None, "한지우", 4], ["총무부", "오하늘", 5]], merged=["A2:A3"]))
    assert found(path)["시트 가"] == "부서\t이름\t점수\n영업부\t박서준\t3\n영업부\t한지우\t4\n총무부\t오하늘\t5"


def test_notes_and_comments(tmp_path):
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("견적", [["금액", 5]], notes={"B1": "부가세 별도"}),
                      Sheet("명단", [["이름"]], state="hidden", notes={"A1": "[Threaded comment] 옛 Excel에 보일 사본"}, threads=[("A1", "휴직 중"), ("A1", "3월 복귀")]))
    assert found(path) == {"시트 견적": "금액\t5", "시트 견적 (메모)": "B1: 부가세 별도", "시트 명단 (숨김)": "이름", "시트 명단 (숨김, 메모)": "A1: 휴직 중\nA1: 3월 복귀"}


def test_numbers_do_not_crowd_out_words(tmp_path, monkeypatch):
    """숫자만 있는 줄은 앞부분까지만, 글이 든 줄은 그 뒤에 있어도 읽는다."""
    monkeypatch.setattr(sheets, "NUMBER_ROWS", 50)
    rows = [["시각", "값"]] + [[i, i * 2] for i in range(5000)] + [["비고", "센서를 바꿈"]]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("측정", rows), Sheet("설명", [["온도 기록"]]))))
    text = "\n".join(piece.text for piece in reading.pieces)
    assert "49\t98" in text and "50\t100" not in text and "센서를 바꿈" in text and "온도 기록" in text
    assert reading.note == sheets.MANY_NUMBERS and len(reading.pieces) < 10


def test_a_row_of_many_numbers_says_it_was_cut(tmp_path):
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [["합계", *range(150), "끝"]]))))
    assert reading.note == sheets.MANY_NUMBERS and reading.pieces[0].text.endswith("끝") and "\t99\t" in reading.pieces[0].text and "\t100" not in reading.pieces[0].text


def test_new_words_come_before_repeated_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "MAX_CHARS", 3000)
    rows = [["서울지점", "정상"]] * 2000 + [["부산지점", "누수로 휴점"]]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows))))
    assert "누수로 휴점" in reading.pieces[-1].text and reading.note == sheets.CUT and reading.chars < 4000


def test_repeated_pieces_get_few_vectors(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "AGAIN", 3)
    pieces = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [["서울지점", "정상"]] * 2000 + [["부산지점", "휴점"]])))).pieces
    assert sum(piece.spoken is not None for piece in pieces) == 3 + 2 and pieces[-1].spoken and pieces[0].spoken


def test_one_big_sheet_does_not_take_the_others_share(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "MAX_WORK", 9000)
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("기록", [[Inline(f"글 {i}"), i] for i in range(5000)]), Sheet("요약", [["결론은 이사"]]))
    reading = office.read(str(path))
    assert reading.places[-1][1] == "시트 요약" and "결론은 이사" in reading.pieces[-1].text and reading.note == sheets.CUT


def test_the_last_cell_and_a_wide_row(tmp_path):
    cell = '<c r="{}1" t="inlineStr"><is><t>{}</t></is></c>'
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("가", xml="<row>" + cell.format("A", "처음") + cell.format("XFD", "마지막") + "</row>"))
    assert found(path)["시트 가"] == "처음\t마지막"
    wide = write_xlsx(tmp_path / "b.xlsx", Sheet("가", [[f"이름{i}" for i in range(300)], [None] * 299 + ["끝"]]))
    reading = office.read(str(wide))
    assert reading.note == sheets.WIDE and reading.pieces[-1].text.endswith("끝") and "\t\t" not in reading.pieces[-1].text


def test_cells_out_of_order_and_twice(tmp_path):
    cell = '<c r="{}" t="inlineStr"><is><t>{}</t></is></c>'
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("가", xml=f'<row r="9">{cell.format("C9", "셋")}{cell.format("A9", "하나")}{cell.format("A9", "또")}</row>'
                                                         f'<row r="2">{cell.format("B2", "둘")}</row>'))
    assert found(path)["시트 가"] == "\t둘\n또\t\t셋"


# 파워포인트


def test_slides_in_the_order_of_the_show(tmp_path):
    path = write_pptx(tmp_path / "a.pptx", Slide([Box(["본문 글"]), Box(["첫 파일"], "title")]), Slide([Box(["둘째 파일"], "ctrTitle")], hidden=True),
                      Slide([Box(["셋째 파일"])], notes=["천천히 말하기", "물 마시기"]), order=[2, 0, 1])
    assert found(path) == {"슬라이드 1": "셋째 파일", "슬라이드 1 (메모)": "천천히 말하기\n물 마시기", "슬라이드 2": "첫 파일\n본문 글", "슬라이드 3 (숨김)": "둘째 파일"}


def test_tables_charts_and_smartart(tmp_path):
    path = write_pptx(tmp_path / "a.pptx", Slide([Grid([["이름", "맡은 일"], ["조시우", "발표"]]), Chart("가입 경로", ["올해"], ["소개", "검색"]), Smart(["모은다", "고른다"])]))
    assert found(path) == {"슬라이드 1": "이름\t맡은 일\n조시우\t발표\n가입 경로\n올해\n소개, 검색\n모은다\n고른다"}


def test_guides_numbers_and_old_copies_are_left_out(tmp_path):
    number = '<p:sp><p:txBody><a:p><a:fld type="slidenum"><a:t>7</a:t></a:fld></a:p></p:txBody></p:sp>'
    twice = f'<mc:AlternateContent><mc:Choice>{box(Box(["한 번만"]))}</mc:Choice><mc:Fallback>{box(Box(["한 번만"]))}</mc:Fallback></mc:AlternateContent>'
    path = write_pptx(tmp_path / "a.pptx", Slide([Box(["제목을 입력하십시오"], "title"), Box(["Click to add text"]), Box(["3"], "sldNum"), Box(["2026-01-01"], "dt"),
                                                  Box(["회사 이름"], "ftr"), number, twice.replace("<mc:AlternateContent", '<mc:AlternateContent xmlns:mc="m"')]))
    assert found(path) == {"슬라이드 1": "한 번만"}


def test_a_slide_with_nothing_to_read_keeps_its_number(tmp_path):
    assert found(write_pptx(tmp_path / "a.pptx", Slide(["<p:pic/>"]), Slide([Box(["둘째"])]))) == {"슬라이드 2": "둘째"}


def test_runs_breaks_and_merged_cells(tmp_path):
    shape = "<p:sp><p:txBody><a:p><a:r><a:t>이어진</a:t></a:r><a:r><a:t>글</a:t></a:r><a:br/><a:r><a:t>다음</a:t></a:r></a:p></p:txBody></p:sp>"
    table = "<p:graphicFrame><a:tbl><a:tr><a:tc gridSpan=\"2\"><a:p><a:r><a:t>합친 칸</a:t></a:r></a:p></a:tc><a:tc hMerge=\"1\"><a:p><a:r><a:t>숨은 글</a:t></a:r></a:p></a:tc>" \
            "<a:tc><a:p><a:r><a:t>끝</a:t></a:r></a:p></a:tc></a:tr></a:tbl></p:graphicFrame>"
    assert found(write_pptx(tmp_path / "a.pptx", Slide([shape, table]))) == {"슬라이드 1": "이어진글 다음\n합친 칸\t\t끝"}


# 읽지 않는 것, 깨진 것


def test_endings_do_not_matter(tmp_path):
    """형식은 내용으로 가린다: 확장자만 바꾼 파일은 제 종류로 읽거나 까닭을 말한다."""
    assert found(write_xlsx(tmp_path / "a.pptx", Sheet("가", ROWS))) == found(write_xlsx(tmp_path / "a.xlsm", Sheet("가", ROWS)))
    for name, data, reason in (("글.xlsx", "그냥 글".encode(), office.UNKNOWN), ("빈.xlsx", b"", office.EMPTY), ("그림.pptx", b"\x89PNG\r\n\x1a\n" + bytes(99), office.UNKNOWN)):
        (tmp_path / name).write_bytes(data)
        assert read_or_reason(tmp_path / name) == reason
    for parts in ({"a.txt": "글"}, {"_rels/.rels": relations({"a": ("officeDocument", "word/document.xml")}), "word/document.xml": "<w:document xmlns:w='w'/>"}):
        assert read_or_reason(pack(tmp_path / "b.xlsx", parts)) == office.UNKNOWN


def test_locked_and_old_documents_say_why(tmp_path):
    for streams, reason in (({"EncryptionInfo": b"x", "EncryptedPackage": bytes(5000)}, office.LOCKED), ({"Workbook": bytes(5000)}, office.OLD),
                            ({"PowerPoint Document": b"x"}, office.OLD)):
        (tmp_path / "a.xlsx").write_bytes(compound(streams))
        with pytest.raises(LeftOut, match=re.escape(reason)):
            office.read(str(tmp_path / "a.xlsx"))
    binary = pack(tmp_path / "b.xlsx", {"_rels/.rels": relations({"a": ("officeDocument", "xl/workbook.bin")}), "xl/workbook.bin": b"\x83\x01"})
    with pytest.raises(LeftOut):
        office.read(str(binary))


WHOLE = {"xlsx": lambda path: write_xlsx(path, Sheet("가", ROWS * 30, notes={"A1": "메모"}), Sheet("나", [["둘째 시트"]])),
         "pptx": lambda path: write_pptx(path, Slide([Box(["첫 장"], "title"), Chart("차트", ["가"], ["나"])], notes=["메모"]), Slide([Smart(["둘째 장"])]))}


@pytest.mark.parametrize("kind", WHOLE)
def test_cut_and_scribbled_files_never_surprise(tmp_path, kind):
    whole = WHOLE[kind](tmp_path / "a").read_bytes()
    broken = tmp_path / "b"
    for cut in range(0, len(whole), max(1, len(whole) // 60)):
        broken.write_bytes(whole[:cut])
        assert isinstance(read_or_reason(broken), str)
    for at in range(0, len(whole), max(1, len(whole) // 300)):
        broken.write_bytes(whole[:at] + bytes([whole[at] ^ 0xFF]) + whole[at + 1:])
        read_or_reason(broken)
    ole = compound({"EncryptedPackage": bytes(5000)})
    for at in range(0, len(ole), 37):
        broken.write_bytes(ole[:at] + bytes([ole[at] ^ 0xFF]) + ole[at + 1:])
        assert isinstance(read_or_reason(broken), str)


@pytest.mark.parametrize("kind", WHOLE)
def test_every_part_cut_short_missing_or_wrong(tmp_path, kind):
    """부분 하나만 깨져도 나머지는 읽는다."""
    with zipfile.ZipFile(WHOLE[kind](tmp_path / "a")) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    for name, data in parts.items():
        for bad in (data[:len(data) // 2], b"", "글이다".encode("cp949"), b"<a/>", b"<?xml version='1.0' encoding='x-none'?><a/>", None):
            result = read_or_reason(pack(tmp_path / "b", {key: value for key, value in (parts | {name: bad}).items() if value is not None}))
            if "sheet2" in name or "slides/slide2" in name:
                assert "첫 장" in result.pieces[0].text if kind == "pptx" else "접착제" in result.pieces[0].text
    half = pack(tmp_path / "c", parts | {"xl/worksheets/sheet1.xml": parts["xl/worksheets/sheet1.xml"][:-300]} if kind == "xlsx"
                else parts | {"ppt/slides/slide1.xml": parts["ppt/slides/slide1.xml"][:-30]})
    assert office.read(str(half)).note == office.DAMAGED and office.read(str(half)).pieces


def test_missing_strings_are_not_guessed(tmp_path):
    sheet = Sheet("가", xml='<row><c t="s"><v>0 </v></c><c t="s"><v>99</v></c><c t="s"><v>-1</v></c><c t="s"><v>١</v></c><c s="77"><v>5</v></c><c><v>nan</v></c><c><v>1e999</v></c></row>')
    parts = workbook([sheet])
    parts["xl/sharedStrings.xml"] = "<sst><si><t>있는 글</t></si></sst>"
    assert found(pack(tmp_path / "a.xlsx", parts)) == {"시트 가": "있는 글\t5"}


def test_entities_and_methods_that_office_never_writes(tmp_path):
    parts = workbook([Sheet("가", ROWS)])
    bomb = '<!DOCTYPE a [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;"><!ENTITY c SYSTEM "file:///c:/windows/win.ini">]>'
    for name in ("xl/workbook.xml", "xl/sharedStrings.xml", "xl/worksheets/sheet1.xml", "_rels/.rels"):
        assert "DOCTYPE" in read_or_reason(pack(tmp_path / "a.xlsx", parts | {name: bomb + parts[name]}))
    assert read_or_reason(pack(tmp_path / "a.xlsx", parts, zipfile.ZIP_LZMA)) == office.UNKNOWN


def test_nothing_outside_the_file_is_opened(tmp_path, monkeypatch):
    """바깥을 가리키는 관계와 압축을 벗어나는 경로는 열지 않는다."""
    (tmp_path / "secret.xml").write_text("<worksheet><sheetData><row><c t='inlineStr'><is><t>바깥 글</t></is></c></row></sheetData></worksheet>", encoding="utf-8")
    parts = workbook([Sheet("가", [["안의 글"]]), Sheet("나", [["다른 글"]])])
    for target in ("../../secret.xml", str(tmp_path / "secret.xml"), "file:///" + str(tmp_path / "secret.xml"), "http://localhost/a.xml", "\\\\localhost\\a\\secret.xml"):
        for external in (False, True):
            links = {"r1": ("worksheet", "worksheets/sheet1.xml")}
            parts["xl/_rels/workbook.xml.rels"] = relations(links | {"t": ("sharedStrings", "sharedStrings.xml")})[:-len("</Relationships>")] + \
                relations({"r2": ("worksheet", target)}, external)[len("<Relationships>"):]
            path = pack(tmp_path / "a.xlsx", parts | {"../secret.xml": "<a/>", "/etc/passwd": "x", "C:/a.xml": "x", "aux": "x"})
            seen = []
            real = open
            with monkeypatch.context() as patch:
                patch.setattr("builtins.open", lambda name, *rest, **more: seen.append(str(name)) or real(name, *rest, **more))
                assert found(path) == {"시트 가": "안의 글"}
            assert seen == [str(path)]


def test_parts_that_point_at_each_other(tmp_path):
    """시트 둘이 한 부분을, 슬라이드가 자신과 서로를, 차트와 SmartArt가 슬라이드를 가리킨다."""
    parts = workbook([Sheet(f"시트 이름 {i}", [["한 번"]]) for i in range(5)])
    parts["xl/_rels/workbook.xml.rels"] = relations({f"r{i}": ("worksheet", "worksheets/sheet1.xml") for i in range(1, 6)} | {"t": ("sharedStrings", "sharedStrings.xml")})
    assert list(found(pack(tmp_path / "a.xlsx", parts)).values()) == ["한 번"]
    shape = Slide([Box(["글"], "body"), Chart("가", ["나"], ["다"]), Smart(["라"])], notes=["마"])
    parts = deck([shape, shape], order=[0, 1, 0, 0, 1])
    for number in (1, 2):
        other = f"slide{3 - number}.xml"
        parts[f"ppt/slides/_rels/slide{number}.xml.rels"] = relations({"x1": ("chart", other), "d2": ("diagramData", other), "n": ("notesSlide", f"slide{number}.xml")})
        parts[f"ppt/slides/_rels/{other}.rels"] = parts[f"ppt/slides/_rels/slide{number}.xml.rels"]
    reading = office.read(str(pack(tmp_path / "a.pptx", parts)))
    assert len(reading.places) == 4 and reading.chars < 100


# 일부러 만든 큰 것: 읽는 양과 메모리에 끝이 있다


def row(inside: str) -> dict:
    return workbook([Sheet("가", xml=inside)])


def one(slide: str) -> dict:
    return deck([Slide([slide])])


BIG = 16 << 20
CELL = '<c t="inlineStr"><is><t>{}</t></is></c>'
HUGE = {
    "풀면 큰 칸": lambda: row("<row>" + CELL.format("가" * (BIG // 3)) + "</row>"),
    "풀면 큰 시트": lambda: row(f"<row>{CELL.format('같은 글')}{CELL.format('둘')}</row>" * (BIG // 130)),
    "칸이 많은 줄": lambda: row("<row>" + CELL.format("가") * (BIG // 50) + "</row>"),
    "긴 글을 여러 번 가리키는 줄": lambda: row("<row>" + '<c t="s"><v>0</v></c>' * 16_000 + "</row>") | {"xl/sharedStrings.xml": f"<sst><si><t>{'가' * 32_000}</t></si></sst>"},
    "긴 글을 여러 번 가리키는 줄들": lambda: row(('<row>' + '<c t="s"><v>0</v></c>' * 100 + "</row>") * 2000) | {"xl/sharedStrings.xml": f"<sst><si><t>{'가' * 32_000}</t></si></sst>"},
    "합친 칸": lambda: row("<row>" + CELL.format("가") * 16_000 + "</row>") | {"xl/worksheets/sheet1.xml": workbook(
        [Sheet("가", [[f"이름{i}" for i in range(2000)], ["나"], ["다"]], merged=["A1:A1048576"] * 300_000)])["xl/worksheets/sheet1.xml"]},
    "깊은 시트": lambda: row("<a>" * (BIG // 3)),
    "깊은 슬라이드": lambda: one("<p:sp>" * (BIG // 6)),
    "빈 도형": lambda: one("<p:sp/>" * (BIG // 7)),
    "표의 빈 칸": lambda: one("<p:graphicFrame><a:tr>" + "<a:tc/>" * (BIG // 7) + "</a:tr></p:graphicFrame>"),
    "큰 문단": lambda: one(box(Box(["가" * (BIG // 3)]))),
    "문단이 많은 차트": lambda: deck([Slide([Chart("가", ["나"], ["다"])])], extra={"ppt/charts/chart1_0.xml": "<c><title>" + "<p><t>가나다라</t></p>" * (BIG // 30) + "</title></c>"}),
    "큰 차트": lambda: deck([Slide([Chart("가", ["나"], ["다"])])], extra={"ppt/charts/chart1_0.xml": f"<c><title><p><t>{'가' * (BIG // 3)}</t></p></title></c>"}),
    "공유 문자열": lambda: row("<row/>") | {"xl/sharedStrings.xml": "<sst>" + "<si><t>가나</t></si>" * (BIG // 25) + "</sst>"},
    "공유 문자열 하나": lambda: row("<row/>") | {"xl/sharedStrings.xml": f"<sst><si><t>{'가' * (BIG // 3)}</t></si></sst>"},
    "깊은 공유 문자열": lambda: row("<row/>") | {"xl/sharedStrings.xml": "<a>" * (BIG // 3)},
    "시트 이름": lambda: workbook([]) | {"xl/workbook.xml": "<workbook xmlns:r='r'>" + "".join(f'<sheet name="이름 {i}" r:id="r{i}"/>' for i in range(100_000)) + "</workbook>",
                                     "xl/_rels/workbook.xml.rels": relations({f"r{i}": ("worksheet", f"worksheets/s{i}.xml") for i in range(100_000)})},
    "서식": lambda: row("<row/>") | {"xl/styles.xml": "<s><cellXfs>" + "<xf/>" * (BIG // 5) + "</cellXfs></s>"},
    "긴 서식": lambda: row("<row/>") | {"xl/styles.xml": "<s><numFmts>" + "".join(f'<numFmt numFmtId="{i}" formatCode="{"0" * 40_000}"/>' for i in range(1000)) + "</numFmts></s>"},
    "관계": lambda: workbook([]) | {"_rels/.rels": "<R>" + '<Relationship Id="a" Target="b"/>' * (BIG // 33) + "</R>"},
    "긴 관계": lambda: workbook([]) | {"_rels/.rels": relations({str(i): ("a", "가" * 4000) for i in range(3000)})},
    "메모": lambda: workbook([Sheet("가", [["글"]], notes={"A1": "가"})], extra={"xl/comments1.xml": "<c><comment ref='A1'><t>" + "가" * (BIG // 3) + "</t></comment></c>"}),
}


@pytest.mark.parametrize("shape", HUGE)
def test_memory_has_an_end(tmp_path, monkeypatch, shape):
    """풀면 16MB인 것을 읽는 데 그보다 훨씬 적게 쓴다. 해석기(expat)가 쥔 것은 여기서 보이지 않으므로 깊이는 따로 센다."""
    path = pack(tmp_path / "a", HUGE[shape]())
    assert path.stat().st_size < 3 << 20
    monkeypatch.setattr(office, "MAX_WORK", 600_000)
    monkeypatch.setattr(sheets, "MAX_CHARS", 500_000)
    monkeypatch.setattr(slides, "MAX_CHARS", 500_000)
    result, most = peak(path)
    assert most < 40 << 20, f"{most >> 20}MB"
    if not isinstance(result, str):
        assert len(result.pieces) <= extractors.MAX_CHUNKS and result.chars < 2_500_000


def test_depth_has_an_end(tmp_path):
    deepest = []
    for depth in (office.MAX_XML_DEPTH - 20, office.MAX_XML_DEPTH * 3):
        nested = "<a>" * depth + "</a>" * depth
        for parts in (row("<row>" + CELL.format("글") + "</row>" + nested), row("<row>" + CELL.format("글") + "</row>") | {"xl/styles.xml": f"<s>{nested}</s>"}):
            deepest.append(read_or_reason(pack(tmp_path / "a", parts)))
    assert [getattr(result, "note", result) for result in deepest] == [None, None, sheets.CUT, office.TOO_BIG]


def test_a_big_listing_is_refused(tmp_path):
    path = pack(tmp_path / "a", {f"{'가' * 60}{i}": b"" for i in range(40_000)}, zipfile.ZIP_STORED)
    result, most = peak(path)
    assert isinstance(result, str) and most < 60 << 20


def steps(work) -> int:
    """`work`를 하는 동안 읽기 코드가 돈 줄과 반복의 수. 시간과 달리 PC가 바빠도 같다."""
    count, tool, events = 0, sys.monitoring.PROFILER_ID, sys.monitoring.events
    files = {module.__file__ for module in (office, sheets, slides, formats, extractors, hangul)}

    def seen(code, *_):
        nonlocal count
        if code.co_filename not in files:
            return sys.monitoring.DISABLE
        count += 1

    sys.monitoring.use_tool_id(tool, "steps")
    try:
        for event in (events.LINE, events.JUMP):
            sys.monitoring.register_callback(tool, event, seen)
        sys.monitoring.set_events(tool, events.LINE | events.JUMP)
        work()
    finally:
        sys.monitoring.set_events(tool, 0)
        for event in (events.LINE, events.JUMP):
            sys.monitoring.register_callback(tool, event, None)
        sys.monitoring.free_tool_id(tool)
        sys.monitoring.restart_events()
    return count


SHAPES = {
    "줄": lambda n: workbook([Sheet("가", [[f"글 {i}", i, "같은 글"] for i in range(n * 3)])]),
    "칸": lambda n: workbook([Sheet("가", [[f"글 {i}" for i in range(n * 5)]] * 3)]),
    "숫자": lambda n: workbook([Sheet("가", [[i, Styled(i, "#,##0원")] for i in range(n * 3)])]),
    "시트": lambda n: workbook([Sheet(f"이름 {i}", ROWS, notes={"A1": "글"}) for i in range(n)]),
    "합친 칸": lambda n: workbook([Sheet("가", [["이름", i] for i in range(n * 3)], merged=[f"A{i}:A{i + 3}" for i in range(1, n * 3, 4)])]),
    "넓은 줄의 합친 칸": lambda n: workbook([Sheet("가", [[f"이름{i}" for i in range(n * 3)], [1] * (n * 3)], merged=[f"{column(i)}1:{column(i)}2" for i in range(1, n * 3)])]),
    "긴 칸": lambda n: workbook([Sheet("가", [["가나다 " * n * 20]])]),
    "슬라이드": lambda n: deck([Slide([Box(["글", "둘"]), Grid(ROWS[:1])], notes=["메모"])] * n),
    "차트": lambda n: deck([Slide([Chart("가", [f"계열 {i}" for i in range(n)], ["다"])])]),
    "겹친 도형": lambda n: deck([Slide(["<p:sp>" * 200 + "</p:sp>" * 200] * (n // 20))]),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_twice_the_input_is_twice_the_work(tmp_path, shape):
    work = [steps(lambda: read_or_reason(path)) for path in (pack(tmp_path / str(n), SHAPES[shape](n)) for n in (200, 400))]
    assert work[1] < work[0] * 2.4


def test_reading_can_be_stopped(tmp_path):
    path = write_xlsx(tmp_path / "a", Sheet("가", [[f"글 {i}", i] for i in range(30_000)]))
    asked = []
    with pytest.raises(Stopped):
        office.read(str(path), lambda: asked.append(1) or len(asked) > 2)
    assert len(asked) == 3


def test_an_open_handle_is_read_from_the_start(tmp_path):
    with open(write_xlsx(tmp_path / "a", Sheet("가", ROWS)), "rb") as file:
        whole = office.read(file)
        assert whole.pieces and office.read(office.hold(file)) == whole
