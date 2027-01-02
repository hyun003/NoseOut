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
    ("0.00E+00", 12345, "1.23E+04"), ("0.00E+00", 999.99, "1.00E+03"), ("0.00E+00", 9.999e-5, "1.00E-04"), ("##0.0E+0", 999960, "1.0E+6"), ("0E+0", 0, "0E+0"),
    ("mm:ss.0", 0.12345, "57:46.1"), ("mm:ss.00", 0.5 / 86400 * 2.0001, "00:01.00"), ("[s].000", 1.23456 / 86400, "1.235"), ("h:mm:ss", 40.5 / 86400, "0:00:41"),
    (".00", 12.345, "12.35"), ("0.0", 1e308, "1E+308"), ("# ?/?", 0.5, "0.5"), ("[>=1000]#,##0;0", 5, "5"), ('"', 3, ""), ("[", 3, "["), ("0" * 300, 3, "3"), (";;;", 5, ""),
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


@pytest.mark.parametrize("code, since1900, since1904", [
    ("[h]:mm:ss", "36:00:00", "36:00:00"), ("[mm]:ss", "2160:00", "2160:00"), ("h:mm", "12:00", "12:00"), ("yyyy-mm-dd h:mm", "1900-01-01 12:00", "1904-01-02 12:00")])
def test_elapsed_time_does_not_depend_on_the_calendar(code, since1900, since1904):
    assert (formats.shower(code)(1.5), formats.shower(code, True)(1.5)) == (since1900, since1904)


def test_the_largest_number_is_shown(tmp_path):
    assert found(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [["큰 값", 1e308, -1.7e308]]))) == {"시트 가": "큰 값\t1E+308\t-1.7E+308"}


# 엑셀


def test_every_kind_of_cell(tmp_path):
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("예산", [
        ["항목", "금액", "비율", "날짜", "확인"],
        ["인쇄비", Styled(350000, "#,##0원"), Styled(0.125, "0.0%"), Styled(45672, "yyyy-mm-dd"), True],
        [Inline("바로 적은 글"), Formula("SUM(B2:B9)", 350000), None, Formula('"합"&"계"', "합계")],
        ["줄이\n바뀐  칸", "_x000D_끝_x0041_ _xD83D__xDE00__xd83d_ _x005F_x0041_"]]))
    assert found(path) == {"시트 예산": "항목\t금액\t비율\t날짜\t확인\n인쇄비\t350,000원\t12.5%\t2025-01-15\tTRUE\n바로 적은 글\t350000\t\t합계\n줄이 바뀐 칸\t끝A 😀 _x0041_"}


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


def test_sheets_without_cells_are_found_by_name(tmp_path):
    """차트만 있는 시트의 이름은 읽고, 프로그램이 지은 이름은 빼고, 파일에 없는 시트는 그렇다고 알린다."""
    parts = workbook([Sheet("표", [["글"]]), Sheet("분기별 매출 추이"), Sheet("Chart1"), Sheet("차트 2")])
    links = {"r1": ("worksheet", "worksheets/sheet1.xml"), "t": ("sharedStrings", "sharedStrings.xml")} | {f"r{i}": ("chartsheet", f"chartsheets/sheet{i}.xml") for i in (2, 3, 4)}
    parts |= {f"xl/chartsheets/sheet{i}.xml": "<chartsheet/>" for i in (2, 3, 4)} | {"xl/_rels/workbook.xml.rels": relations(links)}
    path = pack(tmp_path / "a.xlsx", parts)
    assert found(path) == {"시트 표": "글", "시트 분기별 매출 추이": "분기별 매출 추이"} and office.read(str(path)).note is None
    del parts["xl/chartsheets/sheet2.xml"]
    path = pack(tmp_path / "b.xlsx", parts)
    assert "시트 분기별 매출 추이" in found(path) and office.read(str(path)).note == office.DAMAGED


def test_numbers_written_as_text_are_all_found(tmp_path):
    """글 형식으로 적은 학번과 전화번호는 숫자만 있는 줄이라도 글이다. 뜻은 없으므로 벡터를 만들지 않는다."""
    rows = [[f"2026{i:04}", Inline(f"010-5555-{i:04}")] for i in range(6000)]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("Sheet1", rows))))
    text = "\n".join(piece.text for piece in reading.pieces)
    assert all(f"2026{i:04}\t010-5555-{i:04}" in text for i in range(6000)) and reading.note is None
    assert not any(piece.spoken for piece in reading.pieces)


def test_rows_of_numbers_are_read_while_there_is_room(tmp_path):
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [[20260000 + i, i] for i in range(6000)]))))
    assert "20265999\t5999" in reading.pieces[-1].text and reading.note is None
    assert all(piece.spoken is None for piece in reading.pieces)           # 번호뿐인 줄에는 뜻이 없다: 낱말로만 찾는다


def test_rows_that_will_be_dropped_cost_nothing(tmp_path, monkeypatch):
    """한도에 거의 닿으면 남은 숫자 줄은 모양대로 바꾸지 않고 버린다: 몇 글자가 남았다고 수십만 줄을 하나씩 맞춰 보지 않는다."""
    monkeypatch.setattr(sheets, "MAX_CHARS", 20_000)
    shown, calls = sheets._Book.shown, []
    monkeypatch.setattr(sheets._Book, "shown", lambda self, *args: (calls.append(1), shown(self, *args))[1])
    rows = [[i * 1.25, i * 7 + 1000, 12345.678 * i] for i in range(20_000)]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows))))
    assert len(calls) < 5_000 and 14_000 < reading.chars < 20_000 and reading.note == sheets.MANY_NUMBERS


def test_numbers_do_not_bury_the_one_line_of_words(tmp_path):
    """숫자 수천 줄 사이의 글 한 줄도 뜻으로 찾는다: 엔진에는 글이 든 줄만 보낸다."""
    rows = [["시각", "온도", "습도"]] + [[i, i + .5, 48.9] for i in range(3000)] + [[3000, 22.5, 48.9, "정전으로 비상 발전기 가동"]] + [[i, i + .5, 48.9] for i in range(3001, 4000)]
    pieces = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows)))).pieces
    piece = next(piece for piece in pieces if "발전기" in piece.text)
    assert piece.spoken == "가\n시각: 3000, 온도: 22.5, 습도: 48.9, 정전으로 비상 발전기 가동" and "3001\t3001.5" in piece.text
    assert pieces[0].spoken == "가\n시각 | 온도 | 습도"


def test_what_is_left_out_first(tmp_path, monkeypatch):
    """자리가 모자라면 숫자만 있는 줄, 되풀이되는 줄, 번호의 차례로 버린다. 줄이 어느 시트에 있는지는 상관없다."""
    monkeypatch.setattr(sheets, "MAX_CHARS", 3000)
    sheet = {"숫자": [[i + .25] for i in range(40)], "되풀이": [["가나다"]] * 40, "번호": [[f"#{i:03}"] for i in range(40)]}
    last = [[f"새 글 {i:04}"] for i in range(100)]

    def left(count: int) -> tuple[dict[str, int], str | None]:
        reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", *(Sheet(name, rows) for name, rows in sheet.items()), Sheet("가장 큰 시트", last[:count]))))
        text = "\n".join(office.own_text(piece.text) for piece in reading.pieces)
        return {"숫자": text.count(".25"), "되풀이": text.count("가나다") - 1, "번호": text.count("#"), "새 글": text.count("새 글")}, reading.note

    assert left(1) == ({"숫자": 40, "되풀이": 39, "번호": 40, "새 글": 1}, None)
    monkeypatch.setattr(sheets, "MAX_CHARS", 2700)
    counts, note = left(80)
    assert counts["숫자"] < 40 and (counts["되풀이"], counts["번호"], counts["새 글"]) == (39, 40, 80) and note == sheets.MANY_NUMBERS
    monkeypatch.setattr(sheets, "MAX_CHARS", 2200)
    counts, note = left(80)
    assert counts["숫자"] == 0 and 0 < counts["되풀이"] < 39 and (counts["번호"], counts["새 글"]) == (40, 80) and note == sheets.CUT
    monkeypatch.setattr(sheets, "MAX_CHARS", 1700)
    counts, note = left(80)
    assert (counts["숫자"], counts["되풀이"]) == (0, 0) and 0 < counts["번호"] < 40 and counts["새 글"] == 80 and note == sheets.CUT


def test_new_words_survive_the_limit_on_pieces(tmp_path, monkeypatch):
    """조각의 수가 끝에 닿아도 되풀이되는 줄보다 새 글이 먼저 남고, 자리도 맞는다."""
    monkeypatch.setattr(office, "MAX_CHUNKS", 20)
    path = write_xlsx(tmp_path / "a.xlsx", Sheet("기록", [["서울지점", "정상", "특이 사항 없음"]] * 2000), Sheet("요약", [["부산지점은 누수로 휴점"]]))
    reading = office.read(str(path))
    assert len(reading.pieces) == 20 and "누수로" in reading.pieces[-1].text and reading.places == [(1, "시트 기록"), (20, "시트 요약")]
    assert reading.note == office.CUT


def test_numbers_do_not_crowd_out_words(tmp_path, monkeypatch):
    """숫자만 있는 줄은 자리가 남는 만큼만, 글이 든 줄은 그 뒤에 있어도 읽는다."""
    monkeypatch.setattr(sheets, "MAX_CHARS", 1000)
    rows = [["시각", "값"]] + [[i, i * 2] for i in range(5000)] + [["비고", "센서를 바꿈"]]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("측정", rows), Sheet("설명", [["온도 기록"]]))))
    text = "\n".join(piece.text for piece in reading.pieces)
    assert "49\t98" in text and "90\t180" not in text and "센서를 바꿈" in text and "온도 기록" in text
    assert reading.note == sheets.MANY_NUMBERS and len(reading.pieces) < 10


def test_a_row_of_many_numbers_says_it_was_cut(tmp_path):
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [["합계", *range(150), "끝"]]))))
    assert reading.note == sheets.MANY_NUMBERS and reading.pieces[0].text.endswith("끝") and "\t99\t" in reading.pieces[0].text and "\t100" not in reading.pieces[0].text


def test_new_words_come_before_repeated_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "MAX_CHARS", 3000)
    rows = [["서울지점", "정상"]] * 2000 + [["부산지점", "누수로 휴점"]]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows))))
    assert "누수로 휴점" in reading.pieces[-1].text and reading.note == sheets.CUT and reading.chars < 4000


def test_vectors_have_one_limit_for_the_whole_file(tmp_path, monkeypatch):
    """새 글과 되풀이를 더해 VECTORS개까지다."""
    monkeypatch.setattr(office, "VECTORS", 30)
    monkeypatch.setattr(office, "AGAIN", 10)
    for new, vectors in ((2000, 30), (430, 30), (150, 20)):
        rows = [[f"새로 적은 글 {i}", "설명을 길게 적은 칸이다"] for i in range(new)] + [["서울지점", "정상", "특이 사항 없음"]] * 2000
        reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", rows))))
        count = sum(piece.spoken is not None for piece in reading.pieces) + len(reading.around)
        assert vectors - (1 if vectors == 30 else 3) <= count <= 30, count


def test_short_pieces_are_also_measured_together(tmp_path):
    """이어진 짧은 조각은 AROUND자까지 묶어 한 번 더 잰다. 벡터를 받지 않는 조각(번호뿐)은 들지 않고 그 앞뒤를 나누며, 혼자인 조각은
    묶지 않는다."""
    slides = [Slide([Box([f"제목 {i}"], "title"), Box([f"내용 {i} " + "가" * 300])]) for i in range(5)]
    reading = office.read(str(write_pptx(tmp_path / "a.pptx", *slides)))
    assert [(first, last) for first, last, _ in reading.around] == [(1, 2), (3, 4)]
    assert all(text == "\n".join(piece.spoken for piece in reading.pieces[first - 1:last]) and len(text) <= office.AROUND for first, last, text in reading.around)
    sheets_ = [Sheet("가", [["물의 온도"]]), Sheet("나", [["소의 몸무게"]]), Sheet("1", [[Inline("20240001")]]), Sheet("다", [["닭의 수"]])]
    reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", *sheets_)))
    assert reading.around == [(1, 2, "가\n물의 온도\n나\n소의 몸무게")] and len(reading.pieces) == 4
    assert office.read(str(write_xlsx(tmp_path / "a.xlsx", sheets_[0]))).around == []


def test_a_very_long_cell_says_it_was_cut(tmp_path):
    whole = "가" * office.MAX_PIECE
    for value in (whole, Inline(whole), Inline("_x000D_" * 20_000 + "끝")):
        reading = office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [[value]]))))
        assert reading.note is None and sum(len(office.own_text(piece.text)) for piece in reading.pieces) in (office.MAX_PIECE, 1)
    for sheet in (Sheet("가", [[whole + "나"]]), Sheet("가", [[Inline(whole + "나")]]), Sheet("가", [["글"]], notes={"A1": whole + "나"})):
        assert office.read(str(write_xlsx(tmp_path / "a.xlsx", sheet))).note == office.LONG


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


def test_every_name_in_a_chart_is_read(tmp_path, monkeypatch):
    names = [f"지점 {i}" for i in range(700)]
    path = write_pptx(tmp_path / "a.pptx", Slide([Chart("매출", ["올해"], names)]))
    text = found(path)["슬라이드 1"].replace("\n", " ")
    assert all(f"{name}," in text + "," for name in names) and office.read(str(path)).note is None
    monkeypatch.setattr(slides, "MAX_CHARS", 3000)
    reading = office.read(str(path))
    text = "\n".join(piece.text for piece in reading.pieces)
    assert reading.note == office.CUT and "지점 50," in text and "지점 699" not in text


def test_dates_in_a_chart_look_like_the_screen(tmp_path):
    cat = "<c:cat><c:numRef><c:numCache><c:formatCode>{}</c:formatCode><c:pt><c:v>{}</c:v></c:pt></c:numCache></c:numRef></c:cat>"
    for date1904, serial in (("", 45672), ('<c:date1904 val="1"/>', 44210)):
        chart = f"<c:chartSpace>{date1904}<c:chart><c:ser>{cat.format('yyyy-mm-dd', serial)}</c:ser><c:ser>{cat.format('General', 7.0)}</c:ser></c:chart></c:chartSpace>"
        assert found(write_pptx(tmp_path / "a.pptx", Slide([Chart("가", ["나"], [])]), extra={"ppt/charts/chart1_0.xml": chart})) == {"슬라이드 1": "2025-01-15, 7"}


def test_what_people_wrote_is_read_even_if_it_looks_like_a_guide(tmp_path):
    """비어 있는 자리의 안내 글은 레이아웃에만 있다. 슬라이드에 적힌 것은 누가 쓴 글이다."""
    path = write_pptx(tmp_path / "a.pptx", Slide([Box([], "title"), Box(["제목을 입력하십시오."], "body"), Box(["Click to add text"])]), Slide([Box([], "title"), Box([], "body")]))
    assert found(path) == {"슬라이드 1": "제목을 입력하십시오.\nClick to add text"}


def test_paragraphs_with_any_prefix(tmp_path):
    """DrawingML의 이름공간에 어떤 접두어를 붙여도 된다."""
    inside = slide_xml(box(Box(["접두어가 바뀐 글"]))).replace("<a:", "<p:").replace("</a:", "</p:")
    assert found(write_pptx(tmp_path / "a.pptx", Slide([]), extra={"ppt/slides/slide1.xml": inside})) == {"슬라이드 1": "접두어가 바뀐 글"}


def test_only_one_of_the_choices_is_read(tmp_path):
    def either(*choices: str, fallback: str = "") -> str:
        return '<mc:AlternateContent xmlns:mc="m">' + "".join(f"<mc:Choice>{inside}</mc:Choice>" for inside in choices) + \
            (f"<mc:Fallback>{fallback}</mc:Fallback>" if fallback else "") + "</mc:AlternateContent>"

    def said(text: str) -> str:
        return box(Box([text]))

    for shape, text in ((either(said("새 방식"), said("옛 방식"), fallback=said("그림")), "새 방식"), (either("<p:pic/>", said("둘째"), said("셋째")), "둘째"),
                        (either(fallback=said("이것뿐")), "이것뿐"), (either(either(said("안"), said("안의 둘째")), said("밖의 둘째")) + said("다음"), "안\n다음")):
        assert found(write_pptx(tmp_path / "a.pptx", Slide([shape]))) == {"슬라이드 1": text}


def test_equations_are_left_out_like_in_word(tmp_path):
    math = '<m:oMath xmlns:m="m"><m:r><a:t>x+1</a:t></m:r></m:oMath>'
    shape = f"<p:sp><p:txBody><a:p><a:r><a:t>앞 글</a:t></a:r>{math}<a:r><a:t> 뒷글</a:t></a:r></a:p><a:p><m:oMathPara>{math}</m:oMathPara></a:p></p:txBody></p:sp>"
    assert found(write_pptx(tmp_path / "a.pptx", Slide([shape]))) == {"슬라이드 1": "앞 글 뒷글"}


def test_a_missing_slide_keeps_its_number(tmp_path):
    """없거나 깨진 슬라이드가 있어도 뒤 슬라이드의 번호가 당겨지지 않는다."""
    show = [Slide([Box([f"{number}번 글"])]) for number in (1, 2, 3)]
    links = {f"r{i}": ("slide", f"slides/slide{i}.xml") for i in (1, 2, 3)}
    for extra in ({"ppt/_rels/presentation.xml.rels": relations({"r1": links["r1"], "r3": links["r3"]})},
                  {"ppt/_rels/presentation.xml.rels": relations(links | {"r2": ("slideLayout", "slideLayouts/slideLayout1.xml")})},
                  {"ppt/_rels/presentation.xml.rels": relations(links | {"r2": ("slide", "slides/none.xml")})},
                  {"ppt/_rels/presentation.xml.rels": relations(links | {"r2": ("slide", "slideLayouts/slideLayout1.xml")})},
                  {"ppt/slides/slide2.xml": "<p:sld><p:sp>"}):
        path = write_pptx(tmp_path / "a.pptx", *show, extra=extra)
        assert found(path) == {"슬라이드 1": "1번 글", "슬라이드 3": "3번 글"} and office.read(str(path)).note == office.DAMAGED
    parts = deck(show)                          # 구역의 목록에는 같은 슬라이드가 한 번 더 있다
    section = '<p:extLst><p:ext><p14:sectionLst xmlns:p14="p14"><p14:section><p14:sldIdLst><p14:sldId id="256"/></p14:sldIdLst></p14:section></p14:sectionLst></p:ext></p:extLst>'
    path = pack(tmp_path / "b.pptx", parts | {"ppt/presentation.xml": parts["ppt/presentation.xml"].replace("</p:presentation>", section + "</p:presentation>")})
    assert len(found(path)) == 3 and office.read(str(path)).note is None


@pytest.mark.parametrize("part", ["ppt/charts/chart1_1.xml", "ppt/diagrams/data1_2.xml", "ppt/notesSlides/notes1.xml", "ppt/slides/_rels/slide1.xml.rels"])
def test_a_missing_chart_or_note_is_told(tmp_path, part):
    parts = deck([Slide([Box(["글"]), Chart("차트", ["가"], ["나"]), Smart(["그림 글"])], notes=["메모"])])
    assert office.read(str(pack(tmp_path / "a.pptx", parts))).note is None
    for bad in (None, parts[part][:-20], "<p:other/>" if "_rels" not in part else "<Relationships/>"):
        reading = office.read(str(pack(tmp_path / "a.pptx", {name: data for name, data in (parts | {part: bad}).items() if data is not None})))
        # 메모는 슬라이드의 글에 적혀 있지 않다: 가리키는 관계가 사라지면 있었는지 알 수 없다
        assert reading.note == office.DAMAGED and reading.pieces[0].text.startswith("글")


def test_an_effect_on_a_chart_is_not_a_chart(tmp_path):
    shape = '<p:sp><p:txBody><a:p><a:r><a:t>글</a:t></a:r></a:p></p:txBody><a:chart seriesIdx="1"/></p:sp>'
    assert office.read(str(write_pptx(tmp_path / "a.pptx", Slide([shape])))).note is None


def test_one_slide_that_is_too_long_keeps_its_beginning(tmp_path, monkeypatch):
    monkeypatch.setattr(slides, "MAX_CHARS", 2000)
    long = [f"문단 {i:04}" for i in range(1000)]
    for shape in (Box(long), Grid([[line, "칸"] for line in long]), Grid([long]), Smart(long), Chart("차트", ["가"], long)):
        reading = office.read(str(write_pptx(tmp_path / "a.pptx", Slide([Box(["제목"], "title"), shape], hidden=True), Slide([Box(["다음 장"])]))))
        text = "\n".join(piece.text for piece in reading.pieces)
        assert reading.note == office.CUT and reading.places == [(1, "슬라이드 1 (숨김)")] and text.startswith("제목\n") and "문단 0050" in text and "문단 0999" not in text


def test_too_many_relations_are_told(tmp_path, monkeypatch):
    monkeypatch.setattr(office, "MAX_RELATIONS", 4)
    assert office.read(str(write_pptx(tmp_path / "a.pptx", *(Slide([Box([f"글 {i}"])]) for i in range(4))))).note is None
    path = write_pptx(tmp_path / "b.pptx", *(Slide([Box([f"글 {i}"])]) for i in range(6)))
    assert office.CUT in office.read(str(path)).note and len(found(path)) == 4


def test_guides_numbers_and_old_copies_are_left_out(tmp_path):
    number = '<p:sp><p:txBody><a:p><a:fld type="slidenum"><a:t>7</a:t></a:fld></a:p></p:txBody></p:sp>'
    twice = f'<mc:AlternateContent><mc:Choice>{box(Box(["한 번만"]))}</mc:Choice><mc:Fallback>{box(Box(["한 번만"]))}</mc:Fallback></mc:AlternateContent>'
    path = write_pptx(tmp_path / "a.pptx", Slide([Box([], "title"), Box(["3"], "sldNum"), Box(["2026-01-01"], "dt"),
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
    path = pack(tmp_path / "a.xlsx", parts)
    assert found(path) == {"시트 가": "있는 글\t5"} and office.read(str(path)).note == office.DAMAGED


def test_broken_files_do_not_say_too_big(tmp_path):
    """깨진 것을 "표가 너무 커서"라고 하지 않고, 큰 것을 "손상돼"라고 하지 않는다."""
    parts = workbook([Sheet("가", [["글"]]), Sheet("나", [["다른 글"]])])
    path = pack(tmp_path / "a.xlsx", parts | {"xl/worksheets/sheet2.xml": parts["xl/styles.xml"]})
    assert found(path) == {"시트 가": "글", "시트 나": "나"} and office.read(str(path)).note == office.DAMAGED
    for name in ("xl/sharedStrings.xml", "xl/styles.xml"):
        reading = office.read(str(pack(tmp_path / "b.xlsx", workbook([Sheet("가", [[Inline("글")]])]) | {name: parts["xl/worksheets/sheet1.xml"]})))
        assert reading.note == office.DAMAGED and reading.pieces
    twice = tmp_path / "c.xlsx"
    with pytest.warns(UserWarning), zipfile.ZipFile(twice, "w") as archive:
        for name, data in [*parts.items(), ("XL/worksheets/sheet1.xml", "<worksheet/>"), ("xl/worksheets/sheet2.xml", parts["xl/worksheets/sheet2.xml"])]:
            archive.writestr(name, data)
    assert office.read(str(twice)).note == office.DAMAGED


def test_shared_strings_that_do_not_fit_are_told(tmp_path, monkeypatch):
    monkeypatch.setattr(sheets, "MAX_TABLE_CHARS", 300)
    assert office.read(str(write_xlsx(tmp_path / "a.xlsx", Sheet("가", [[f"글 {i}"] for i in range(100)])))).note == sheets.CUT


def test_the_same_part_twice_is_fine_when_it_is_the_same(tmp_path):
    path = tmp_path / "a.xlsx"
    parts = workbook([Sheet("가", [["글"]])])
    with pytest.warns(UserWarning), zipfile.ZipFile(path, "w") as archive:
        for name, data in [*parts.items(), *parts.items()]:
            archive.writestr(name, data)
    assert office.read(str(path)).note is None


def test_every_reason_is_told(tmp_path):
    """까닭이 둘이면 둘 다 알린다."""
    parts = workbook([Sheet("가", [["가" * 40_000, *range(150)]])])
    reading = office.read(str(pack(tmp_path / "a.xlsx", parts | {"xl/styles.xml": "<a/>"})))
    assert reading.note.split("\n") == [office.DAMAGED, office.LONG, sheets.MANY_NUMBERS]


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
                assert found(path) == {"시트 가": "안의 글", "시트 나": "나"}
            assert seen == [str(path)]


def test_a_relation_that_says_outside_is_not_looked_up_inside(tmp_path):
    """바깥이라고 적은 관계는 안에 같은 이름의 부분이 있어도 읽지 않는다."""
    sheet = workbook([Sheet("가", [["안의 글"]]), Sheet("나", [["다른 글"]])])
    sheet["xl/_rels/workbook.xml.rels"] = relations({"r1": ("worksheet", "worksheets/sheet1.xml"), "t": ("sharedStrings", "sharedStrings.xml")})[:-len("</Relationships>")] + \
        relations({"r2": ("worksheet", "worksheets/sheet2.xml")}, external=True)[len("<Relationships>"):]
    assert found(pack(tmp_path / "a.xlsx", sheet)) == {"시트 가": "안의 글", "시트 나": "나"}
    show = deck([Slide([Box(["글"]), Chart("차트 제목", ["가"], ["나"]), Smart(["그림 글"])], notes=["메모"])])
    name = "ppt/slides/_rels/slide1.xml.rels"
    show[name] = show[name].replace("/>", ' TargetMode="External"/>')
    assert found(pack(tmp_path / "a.pptx", show)) == {"슬라이드 1": "글"}


def test_parts_that_point_at_each_other(tmp_path):
    """시트 둘이 한 부분을, 슬라이드가 자신과 서로를, 차트와 SmartArt가 슬라이드를 가리킨다."""
    parts = workbook([Sheet(f"시트 이름 {i}", [["한 번"]]) for i in range(5)])
    parts["xl/_rels/workbook.xml.rels"] = relations({f"r{i}": ("worksheet", "worksheets/sheet1.xml") for i in range(1, 6)} | {"t": ("sharedStrings", "sharedStrings.xml")})
    assert list(found(pack(tmp_path / "a.xlsx", parts)).values()) == ["한 번"] + [f"시트 이름 {i}" for i in range(1, 5)]
    shape = Slide([Box(["글"], "body"), Chart("가", ["나"], ["다"]), Smart(["라"])], notes=["마"])
    parts = deck([shape, shape], order=[0, 1, 0, 0, 1])
    for number in (1, 2):
        other = f"slide{3 - number}.xml"
        parts[f"ppt/slides/_rels/slide{number}.xml.rels"] = relations({"x1": ("chart", other), "d2": ("diagramData", other), "n": ("notesSlide", f"slide{number}.xml")})
        parts[f"ppt/slides/_rels/{other}.rels"] = parts[f"ppt/slides/_rels/slide{number}.xml.rels"]
    reading = office.read(str(pack(tmp_path / "a.pptx", parts)))
    assert [label for _, label in reading.places] == ["슬라이드 1", "슬라이드 2"] and reading.chars < 100 and reading.note == office.DAMAGED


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
    "같은 글 형식의 번호": lambda: row(f"<row>{CELL.format('0101234')}</row>" * (BIG // 60)),
    "숫자만 있는 줄": lambda: row("<row><c><v>12</v></c></row>" * (BIG // 27)),
    "깊은 슬라이드": lambda: one("<p:sp>" * (BIG // 6)),
    "빈 도형": lambda: one("<p:sp/>" * (BIG // 7)),
    "표의 빈 칸": lambda: one("<p:graphicFrame><a:tr>" + "<a:tc/>" * (BIG // 7) + "</a:tr></p:graphicFrame>"),
    "큰 문단": lambda: one(box(Box(["가" * (BIG // 3)]))),
    "문단이 많은 차트": lambda: deck([Slide([Chart("가", ["나"], ["다"])])], extra={"ppt/charts/chart1_0.xml": "<chartSpace><title>" + "<p><t>가나다라</t></p>" * (BIG // 30) + "</title></chartSpace>"}),
    "항목이 많은 차트": lambda: deck([Slide([Chart("가", ["나"], ["다"])])], extra={"ppt/charts/chart1_0.xml": "<chartSpace><cat>" + "".join(
        f"<pt><v>{i}</v></pt>" for i in range(BIG // 24)) + "</cat></chartSpace>"}),
    "큰 차트": lambda: deck([Slide([Chart("가", ["나"], ["다"])])], extra={"ppt/charts/chart1_0.xml": f"<chartSpace><title><p><t>{'가' * (BIG // 3)}</t></p></title></chartSpace>"}),
    "공유 문자열": lambda: row("<row/>") | {"xl/sharedStrings.xml": "<sst>" + "<si><t>가나</t></si>" * (BIG // 25) + "</sst>"},
    "공유 문자열 하나": lambda: row("<row/>") | {"xl/sharedStrings.xml": f"<sst><si><t>{'가' * (BIG // 3)}</t></si></sst>"},
    "깊은 공유 문자열": lambda: row("<row/>") | {"xl/sharedStrings.xml": "<sst>" + "<a>" * (BIG // 3)},
    "시트 이름": lambda: workbook([]) | {"xl/workbook.xml": "<workbook xmlns:r='r'>" + "".join(f'<sheet name="이름 {i}" r:id="r{i}"/>' for i in range(100_000)) + "</workbook>",
                                     "xl/_rels/workbook.xml.rels": relations({f"r{i}": ("worksheet", f"worksheets/s{i}.xml") for i in range(100_000)})},
    "서식": lambda: row("<row/>") | {"xl/styles.xml": "<styleSheet><cellXfs>" + "<xf/>" * (BIG // 5) + "</cellXfs></styleSheet>"},
    "긴 서식": lambda: row("<row/>") | {"xl/styles.xml": "<styleSheet><numFmts>" + "".join(f'<numFmt numFmtId="{i}" formatCode="{"0" * 40_000}"/>' for i in range(1000)) + "</numFmts></styleSheet>"},
    "관계": lambda: workbook([]) | {"_rels/.rels": "<R>" + '<Relationship Id="a" Target="b"/>' * (BIG // 33) + "</R>"},
    "긴 관계": lambda: workbook([]) | {"_rels/.rels": relations({str(i): ("a", "가" * 4000) for i in range(3000)})},
    "메모": lambda: workbook([Sheet("가", [["글"]], notes={"A1": "가"})], extra={"xl/comments1.xml": "<comments><comment ref='A1'><t>" + "가" * (BIG // 3) + "</t></comment></comments>"}),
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
        for parts in (row("<row>" + CELL.format("글") + "</row>" + nested), row("<row>" + CELL.format("글") + "</row>") | {"xl/styles.xml": f"<styleSheet>{nested}</styleSheet>"}):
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
    "차트의 항목": lambda n: deck([Slide([Chart("가", ["나"], [f"항목 {i}" for i in range(n * 10)])])]),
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
