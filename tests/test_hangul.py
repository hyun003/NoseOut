"""한글 문서(HWP 5.0, HWPX)의 글 읽기, 색인, 미리보기. 시험 파일은 코드로 만들고(hangul_files), 한글로 저장한 작은 공개 예제도 쓴다."""

import json
import os
import struct
import time
import tracemalloc
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from hangul_files import (Cell, Equation, Field, Gone, Part, Picture, Table, compound, deflate, record, section_records,  # noqa: E402
                          section_xml, write_hwp, write_hwpx)
from noseout import extractors, hangul  # noqa: E402
from noseout.extractors import ExtractError, LeftOut, Stopped  # noqa: E402
from noseout.indexer import DOC_STEP, Indexer  # noqa: E402
from noseout.names import NameIndex  # noqa: E402
from noseout.searcher import Searcher  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_preview import found_name, show, window  # noqa: E402,F401
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt, wait_for  # noqa: E402,F401

FIXTURES = Path(__file__).parent / "fixtures" / "hangul"
BOTH = pytest.mark.parametrize("make", [write_hwp, write_hwpx], ids=["hwp", "hwpx"])


def both(tmp_path: Path, *sections: list) -> str:
    """두 형식이 같은 글을 낸다."""
    one = hangul.read(str(write_hwp(tmp_path / "a.hwp", *sections, flags=0x4001)))
    other = hangul.read(str(write_hwpx(tmp_path / "a.hwpx", *sections)))
    assert one == other and one[1] is None
    return one[0]


# 글


def test_text_comes_in_reading_order(tmp_path):
    assert both(tmp_path, ["제목", [Part("head", "머리말"), "첫 문단", Part("note", "각주"), Part("end", "미주"), "의 뒤"],
                           [Part("foot", "꼬리말"), "둘째\t탭"], "", "𠀀 드문 한자, 😀"],
                ["다음 구역"]) == \
        "제목\n머리말\n첫 문단의 뒤\n각주\n둘째\t탭\n\n𠀀 드문 한자, 😀\n미주\n꼬리말\n다음 구역"


def test_rows_keep_names_and_values_together(tmp_path):
    table = Table([[Cell("신청인", rows=2), "성명", "홍길동"], ["연락처", ["02-123-4567", "팩스 없음"]], [Cell("위와 같이 신청합니다.", columns=3)]],
                  caption="표 1. 신청서")
    assert both(tmp_path, ["앞", [table], "뒤"]) == \
        "앞\n표 1. 신청서\n신청인\t성명\t홍길동\n신청인\t연락처\t02-123-4567 팩스 없음\n위와 같이 신청합니다.\n뒤"


def test_long_cells_keep_their_lines_and_are_not_repeated(tmp_path):
    long = "가" * (hangul.LABEL + 1)
    assert both(tmp_path, [[Table([[Cell([long, "끝"], rows=2), "1"], ["2"]])]]) == f"{long}\n끝\t1\n2"


def seen(text: str) -> str:
    """색인과 미리보기에 들어가는 글."""
    return "\n".join(extractors.chunks(text))


def test_empty_cells_show_which_column_a_value_is_in(tmp_path):
    def table(*rows):
        return seen(both(tmp_path, [[Table([["항목", "지난달 쓴 돈", "이번 달 쓴 돈"], *rows])]]))

    assert table(["교통비", "", "삼만원"]) == "항목 | 지난달 쓴 돈 | 이번 달 쓴 돈\n교통비 | | 삼만원"
    assert table(["교통비", "삼만원", ""]) == "항목 | 지난달 쓴 돈 | 이번 달 쓴 돈\n교통비 | 삼만원 |"
    assert table(["교통비", "만원", "삼만원"]) == "항목 지난달 쓴 돈 이번 달 쓴 돈\n교통비 만원 삼만원"          # 빈 칸이 없으면 전과 같다
    assert seen(both(tmp_path, [[Table([["연필", "", "구천원"], ["공책", "이천원", ""]])]])) == "연필 | | 구천원\n공책 | 이천원 |"


def test_merged_cells_keep_the_columns_in_line(tmp_path):
    rows = [[Cell("항목", rows=2), Cell("금액", columns=2), Cell("비고", rows=2)], ["지난달", "이번 달"], ["교통비", "", "삼만원", ""],
            [Cell("식비", rows=2), "만원", "", "점심"], ["", "이만원", "저녁"], ["합계", Cell("육만원", columns=2), ""],
            [Cell("위와 같이 신청하며 아래의 내용에 모두 동의합니다.", columns=4)]]
    assert seen(both(tmp_path, [[Table(rows)]])) == (
        "항목 | 금액 | 금액 | 비고\n항목 | 지난달 | 이번 달 | 비고\n교통비 | | 삼만원 |\n식비 | 만원 | | 점심\n식비 | | 이만원 | 저녁\n"
        "합계 | 육만원 | 육만원 |\n위와 같이 신청하며 아래의 내용에 모두 동의합니다.")
    # 위의 긴 글이 걸친 줄에서도 열이 맞는다
    long = "가" * (hangul.LABEL + 1)
    assert both(tmp_path, [[Table([[Cell(long, rows=2), "", "1"], ["2", ""]])]]) == f"{long} | | 1\n| 2 |"


def test_empty_cells_for_looks_do_not_litter_the_text(tmp_path):
    """모양을 내려고 비운 칸과 아직 쓰지 않은 서식에서는 |가 늘어서지 않는다."""
    assert both(tmp_path, [[Table([["붙임 1", "", "행사 개요"]])], [Table([["", ""], ["", ""]])], "끝"]) == "붙임 1\t행사 개요\n\n끝"
    assert both(tmp_path, [[Table([["성명", "", "연락처", ""], [Cell("주소", columns=2), Cell("", columns=2)], ["", "", "", ""]])]]) == \
        "성명 | 연락처\n주소 |"
    days = [["일", "월", "화", "수", "목", "금", "토"], ["", "", "", "1", "2", "3", "4"], ["5", "", "", "", "", "", ""]]
    assert both(tmp_path, [[Table(days)]]) == "일 | 월 | 화 | 수 | 목 | 금 | 토\n| | | 1 | 2 | 3 | 4\n5 |"
    grid = [["구분", *map(str, range(1, 25))], *[[f"{i}호기", *[""] * 24] for i in range(1, 9)]]
    assert both(tmp_path, [[Table(grid)]]).split("\n")[1:] == [f"{i}호기 |" for i in range(1, 9)]


def test_rows_of_a_table_inside_a_cell_stay_apart(tmp_path):
    inner = Table([["갑부서", "자두"], ["을부서", "포도"]])
    assert seen(both(tmp_path, [[Table([["기타", [[inner]], "마침"]])]])) == "기타\n갑부서 자두\n을부서 포도\n마침"
    assert seen(both(tmp_path, [[Table([["부서", "과일", "값"], ["기타", ["앞", ["상자", Part("box", [[inner]])], "뒤"], ""]])]])) == \
        "부서 | 과일 | 값\n기타 |\n앞\n상자\n갑부서 자두\n을부서 포도\n뒤"
    blanks = Table([["갑부서", "", "3"], ["을부서", "4", ""]])
    assert seen(both(tmp_path, [[Table([[Cell([[blanks]], rows=2), "왼쪽 표"], ["둘째 줄"]])]])) == \
        "갑부서 | | 3\n을부서 | 4 |\n왼쪽 표\n둘째 줄"


def test_tables_and_boxes_inside_each_other(tmp_path):
    inner = Table([["안쪽 이름", "안쪽 값"]])
    assert both(tmp_path, [["상자 앞 문장", Part("box", ["상자 글", [inner]])], [Table([["바깥", [[inner]]]])]]) == \
        "상자 앞 문장\n상자 글\n안쪽 이름\t안쪽 값\n바깥\t안쪽 이름\t안쪽 값"


def test_floating_things_do_not_split_a_sentence(tmp_path):
    assert both(tmp_path, [["문장의 앞 ", Part("box", "상자"), "문장의 뒤"], ["앞 ", Table([["떠", "있음"]], inline=False), "뒤"]]) == \
        "문장의 앞 문장의 뒤\n상자\n앞 뒤\n떠\t있음"


def test_what_is_not_the_document_is_left_out(tmp_path):
    text = both(tmp_path, [["남은 ", Gone("지운 글"), "글"], ["메모 앞", Part("memo", "메모의 글"), " 메모 뒤"],
                           ["설명", Part("comment", "숨은 설명의 글")],
                           ["이름: ", Field("여기에 이름을 쓰세요"), ", 날짜: ", Field("날짜를 쓰세요", "3월 2일")]])
    assert text == "남은 글\n메모 앞 메모 뒤\n설명\n이름: , 날짜: 3월 2일"


def test_only_what_people_wrote_about_a_picture(tmp_path):
    made = "그림입니다.\n원본 그림의 이름: C:\\Users\\hong\\a.png\n원본 그림의 크기: 가로 10pixel, 세로 10pixel"
    assert both(tmp_path, [[Picture("회사 조직도")], ["글", Picture(made)], [Picture(made + "\n매출 그래프")],
                           [Picture("This is Picture.\nOriginal Picture Name: a.png")]]) == "회사 조직도\n글\n매출 그래프\n"


@pytest.mark.parametrize("text", ["한강대교입니다.", "This is Seoul.", "우리 그림입니다.", "교량명: 성수대교", "사진 찍은 날짜: 준공식 날", "프로그램 이름: 봄맞이 음악회",
                                  "원본 그림의 크기: 벽 하나", "행사 사진 : 시청 앞"])
def test_lines_people_wrote_are_kept_between_the_ones_hangul_writes(tmp_path, text):
    assert both(tmp_path, [[Picture(text)]]) == text
    made = "그림입니다.\r\n원본 그림의 이름: C:\\Users\\hong\\회의: 1.png\r\n"
    assert both(tmp_path, [[Picture(f"{made}{text}\r\n사진 찍은 날짜: 2026년 08월 06일 오후 2:58")]]) == text


@pytest.mark.parametrize("text", ["그림입니다.", "묶음 개체입니다.", "개체 연결선 입니다.", "This is Picture.", "OLE 개체입니다.\n개체 형식은 Bitmap Image입니다.",
                                  "그림입니다.\n원본 그림의 크기: 가로 40pixel, 세로 30pixel\n사진 찍은 날짜: 2019년 12월 30일, 오후 5:12\n카메라 모델 : SM-G950N\n"
                                  "프로그램 이름 : Adobe Photoshop 27.9 (Macintosh)\nF-스톱 : 1.7\n노출 시간 : 1/66초\n35mm 초점 거리 : 26\nEXIF 버전 : 0220"])
def test_lines_hangul_writes_by_itself_are_left_out(tmp_path, text):
    assert both(tmp_path, [["앞", Picture(text), "뒤"]]) == "앞뒤"


@pytest.mark.parametrize("script, text", [("이익 = {매출 - 비용} over 인원", "이익 = 매출 - 비용 인원"), ("E=mc^2", "E=mc^2"),
                                          ("int _{0} ^{1} {x dx}", ""), ("x" * 100, "")])
def test_only_equations_that_read_as_text(tmp_path, script, text):
    assert " ".join(both(tmp_path, [["식", Equation(script), "의 뒤"]]).split()) == (f"식 {text} 의 뒤" if text else "식의 뒤")


def test_repeated_headers_come_once(tmp_path):
    section = [[Part("head", "회사 이름"), Part("foot", "대외비"), "본문"]]
    assert both(tmp_path, section, section, section) == "회사 이름\n본문\n대외비\n본문\n본문"


@pytest.mark.parametrize("name, expected", [
    ("header_footer", "Header\nheader2\n\n풋터"), ("dutmal", "메인(서버)\nmmm(ssss)\nmain(sub)"),
    ("memo", "\n메모 앞 글. 메모가 달린 글 메모 뒤 글."), ("nested_sublist", "\n칸 앞\n안쪽 칸\n안쪽 캡션\n칸 뒤\n표 다음 문단"), ("hidden_comment", "")])
def test_real_files_in_both_formats(name, expected):
    for suffix in ("hwp", "hwpx"):
        assert hangul.read(str(FIXTURES / f"{name}.{suffix}")) == (expected, None)


def test_real_table_and_tracked_change():
    assert hangul.read(str(FIXTURES / "table.hwp"))[0].strip() == "ABC 123\tDEF\tGHI\nLMN\tOPQ\tSTR\nUVM\t123\t456\n표"
    assert hangul.read(str(FIXTURES / "change_track.hwpx")) == ("변경 \t인간은", None)


def test_format_is_told_by_the_contents_not_the_name(tmp_path):
    path = write_hwpx(tmp_path / "이름은.hwp", ["속은 HWPX"])
    assert hangul.read(str(path)) == ("속은 HWPX", None)


# 읽지 않는 것


@pytest.mark.parametrize("flags, reason", [(0x3, hangul.LOCKED), (0x5, hangul.DISTRIBUTED), (0x11, hangul.SECURED), (0x101, hangul.SECURED)])
def test_blocked_hwp_is_not_opened(tmp_path, flags, reason):
    with pytest.raises(LeftOut, match=reason.split("라 ")[0].replace("(", r"\(").replace(")", r"\)")):
        hangul.read(str(write_hwp(tmp_path / "a.hwp", ["본문"], flags=flags)))
    text, note = hangul.read(str(write_hwp(tmp_path / "a.hwp", ["본문"], flags=flags, preview="<이름><값>\r\n머리 글\r\n")))
    assert (text, note) == ("이름\t값\n머리 글", hangul.PREVIEW[reason])
    path = write_hwp(tmp_path / "a.hwp", ["본문"], flags=flags, preview="<항목><전월><금월>\r\n<교통비><><삼만원>\r\n<끝>")
    assert hangul.read(str(path))[0] == "항목 | 전월 | 금월\n교통비 | | 삼만원\n끝"


def test_locked_hwpx_is_not_opened(tmp_path):
    with pytest.raises(LeftOut) as error:
        hangul.read(str(write_hwpx(tmp_path / "a.hwpx", ["본문"], locked=True)))
    assert str(error.value) == hangul.LOCKED


def test_old_and_unknown_files_say_why(tmp_path):
    path = tmp_path / "a.hwp"
    path.write_bytes(b"HWP Document File V3.00 \x1a\1\2\3\4\5" + bytes(200))
    with pytest.raises(LeftOut) as error:
        hangul.read(str(path))
    assert str(error.value) == hangul.OLD
    for data in (b"", b"hello", b"%PDF-1.7", compound({"WordDocument": b"word"})):
        path.write_bytes(data)
        with pytest.raises(ExtractError) as error:
            hangul.read(str(path))
        assert not isinstance(error.value, LeftOut) and str(error.value) == hangul.UNKNOWN


# 믿을 수 없는 파일


def read_or_reason(path: Path) -> tuple[str, str | None]:
    """글, 아니면 까닭. 다른 예외는 시험을 실패하게 한다."""
    try:
        return hangul.read(str(path))
    except ExtractError as error:
        return "", str(error)


@BOTH
def test_cut_anywhere(tmp_path, make):
    path = make(tmp_path / "a", ["첫 문단", [Table([["이름", "값"]])], "끝" * 3000])
    data = path.read_bytes()
    for size in range(0, len(data), max(1, len(data) // 97)):
        path.write_bytes(data[:size])
        text, reason = read_or_reason(path)
        assert reason or text.endswith("끝" * 3000)          # 잘린 것을 온전하다고 하지 않는다


@BOTH
def test_every_byte_changed(tmp_path, make):
    path = make(tmp_path / "a", ["첫 문단", [Table([["이름", "값"]])]])
    data = path.read_bytes()
    for at in range(0, len(data), max(1, len(data) // 400)):
        path.write_bytes(data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:])
        read_or_reason(path)


def test_damaged_body_keeps_what_was_read(tmp_path):
    raw = section_records([f"문단 {i}" for i in range(3000)])
    path = write_hwp(tmp_path / "a.hwp", raw=raw[:-7], flags=0)
    text, note = hangul.read(str(path))
    assert text.startswith("문단 0\n문단 1\n") and note == hangul.DAMAGED
    xml = section_xml([f"문단 {i}" for i in range(3000)])
    text, note = hangul.read(str(write_hwpx(tmp_path / "a.hwpx", xml=xml[:len(xml) // 2])))
    assert text.startswith("문단 0\n문단 1\n") and note == hangul.DAMAGED


def test_lengths_that_lie(tmp_path):
    """레코드, 글자 수, 칸 주소가 실제보다 크다고 해도 있는 만큼만 읽는다."""
    good = section_records(["앞 문단"])
    lies = [struct.pack("<I", 67 | 1 << 10 | 0xFFF << 20) + struct.pack("<I", 0xFFFFFFF0) + "글".encode("utf-16-le"),
            record(66, 0) + record(67, 1, b"\x0b\0") + record(71, 1, b" lbt") + record(77, 2) + record(72, 2, b"\xff" * 16),
            record(71, 0, b" osg" + b"\xff" * 42), record(88, 0, b"\xff" * 6), record(90, 0, b"\xff" * 40),
            record(91, 0, "Caption:wstring:99999:가".encode("utf-16-le")), record(70, 0, b"\xff" * 13)]
    for lie in lies:
        text, _ = hangul.read(str(write_hwp(tmp_path / "a.hwp", raw=good + lie, flags=0x4000)))
        assert text.startswith("앞 문단") and len(text) < 100


def test_storage_that_points_at_itself(tmp_path):
    """FAT, 디렉터리, 작은 섹터의 사슬이 저를 가리켜도 끝난다."""
    path = write_hwp(tmp_path / "a.hwp", ["글" * 9000], preview="앞", flags=0)
    data = bytearray(path.read_bytes())
    sectors = len(data) // 512 - 1
    fat = 512 + (sectors - 1) * 512
    assert struct.unpack_from("<I", data, 76)[0] == sectors - 1
    for target in (0, 1, sectors - 1):
        looped = data.copy()
        for i in range(min(sectors, 128)):
            struct.pack_into("<I", looped, fat + i * 4, target)
        path.write_bytes(looped)
        started = time.perf_counter()
        read_or_reason(path)
        assert time.perf_counter() - started < 5
    directory = 512 + struct.unpack_from("<I", data, 48)[0] * 512
    for entry in range(4):
        struct.pack_into("<3I", data, directory + entry * 128 + 68, entry, 1, 1)
    path.write_bytes(data)
    read_or_reason(path)


def measured(path: Path) -> tuple[str, str | None, int]:
    tracemalloc.start()
    try:
        text, note = hangul.read(str(path))
        return text, note, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


@BOTH
def test_body_that_unpacks_too_big_is_cut(tmp_path, monkeypatch, make):
    monkeypatch.setattr(hangul, "MAX_BODY_BYTES", 1 << 20)
    path = make(tmp_path / "a", ["앞부분"] + ["가나다라마바사 " * 1000] * 3000)
    assert path.stat().st_size < 1 << 20
    text, note, peak = measured(path)
    assert text.startswith("앞부분\n가나다") and note == hangul.CUT and peak < 20 << 20


@BOTH
def test_text_and_item_limits_keep_the_front(tmp_path, monkeypatch, make):
    path = make(tmp_path / "a", [f"문단 {i}" for i in range(20_000)])
    whole = hangul.read(str(path))[0]
    for name, limit in (("MAX_CHARS", 5000), ("MAX_ITEMS", 9000)):
        with monkeypatch.context() as patch:
            patch.setattr(hangul, name, limit)
            text, note = hangul.read(str(path))
        assert note == hangul.CUT and 1000 < len(text) < len(whole) / 2 and whole.startswith(text[:-10])


@BOTH
def test_endless_nesting_stops_at_a_depth(tmp_path, make):
    body = "가장 안쪽"
    for i in range(hangul.MAX_DEPTH + 20):
        body = [[f"{i}겹 ", Table([[body]])]]
    text, note = hangul.read(str(make(tmp_path / "a", ["앞", *body, "뒤"])))
    assert text.startswith("앞\n") and text.endswith("\n뒤") and "가장 안쪽" not in text and note == hangul.DEEP
    assert hangul.read(str(write_hwpx(tmp_path / "b", xml='<s xmlns="u"><p><t>앞</t></p>' + "<a>" * 200_000)))[1] == hangul.CUT


def test_deep_records_do_not_slow_each_other(tmp_path):
    """가장 깊은 겹(1023)에 레코드가 몰려도 하나마다 겹을 거슬러 훑지 않는다."""
    nest = b"".join(record(66, i) + record(71, i, b" osg") + record(76, i) + record(72, i) for i in range(1023))

    def spent(count: int) -> float:
        path = write_hwp(tmp_path / f"{count}.hwp", raw=nest + (record(72, 1023) + record(76, 1023)) * count)
        start = time.process_time()
        hangul.read(str(path))
        return time.process_time() - start

    assert spent(100_000) < 3     # 훑으면 7초쯤, 지금은 0.3초쯤


def test_merged_cells_cannot_multiply_the_text(tmp_path, monkeypatch):
    monkeypatch.setattr(hangul, "MAX_CHARS", 200_000)
    rows = "".join(f'<tc><cellAddr rowAddr="{i}" colAddr="0"/><cellSpan rowSpan="99999"/><subList><p><t>{"가" * 50}</t></p></subList></tc>'
                   for i in range(3000))
    text, _, peak = measured(write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><tbl>{rows}</tbl></p></s>'))
    assert len(text) < 500_000 and peak < 30 << 20


def test_empty_cells_cannot_multiply_the_text(tmp_path):
    """글 한 칸마다 줄과 열이 하나씩 느는 표, 모두 비운 표."""
    cells = "".join(f'<tc><cellAddr rowAddr="{i}" colAddr="{i}"/><cellSpan rowSpan="9" colSpan="99999"/><subList><p><t>가</t></p></subList></tc>'
                    for i in range(20_000))
    text, _, peak = measured(write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><tbl>{cells}</tbl></p></s>'))
    assert text.count("가") >= 20_000 and len(text) < 500_000 and peak < 60 << 20
    cells = "".join(f'<tc><cellAddr rowAddr="{i >> 6}" colAddr="{i & 63}"/></tc>' for i in range(60_000))
    text, _, peak = measured(write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><t>앞</t><tbl>{cells}</tbl></p></s>'))
    assert text == "앞" and peak < 60 << 20


def test_document_type_and_outside_things_are_refused(tmp_path):
    """DOCTYPE이 있어야 외부 개체와 불어나는 개체를 쓸 수 있다. 있으면 읽지 않는다."""
    (tmp_path / "비밀.txt").write_text("옆 파일의 글", encoding="utf-8")
    for kind in (f'<!ENTITY x SYSTEM "{(tmp_path / "비밀.txt").as_uri()}">', '<!ENTITY x "가가가가">', '<!ENTITY % x SYSTEM "http://127.0.0.1:9/"> %x;'):
        xml = f'<?xml version="1.0"?><!DOCTYPE s [{kind}]><s xmlns="u"><p><t>&x;</t></p></s>'
        with pytest.raises(ExtractError, match="DOCTYPE"):
            hangul.read(str(write_hwpx(tmp_path / "a.hwpx", xml=xml.encode("utf-8"))))


def test_other_kinds_of_packing_are_refused(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.hwpx", "w", zipfile.ZIP_LZMA) as archive:
        archive.writestr("Contents/section0.xml", section_xml(["글"]))
    assert read_or_reason(tmp_path / "a.hwpx") == ("", hangul.UNKNOWN)


@BOTH
def test_reading_stops_when_asked(tmp_path, make):
    with pytest.raises(Stopped):
        hangul.read(str(make(tmp_path / "a", ["문단"] * 9000)), lambda: True)


# 색인과 미리보기


def states(store: IndexStore) -> dict[str, tuple[str, str | None]]:
    return {Path(path).name: (state, detail) for path, state, detail in store.db.execute("SELECT path, state, detail FROM files")}


def test_an_index_made_before_reads_only_the_new_documents(tmp_path, monkeypatch):
    """한글 문서를 모르던 때의 색인: 다른 파일은 다시 분석하지 않고, 도중에 꺼져도 이어서 한다."""
    from noseout import rules

    root = tmp_path / "chosen"
    root.mkdir()
    (root / "메모.txt").write_text("얼룩말", encoding="utf-8")
    for i in range(3):
        write_hwp(root / f"{i}.hwp", [f"기린 {i}"])
        write_hwpx(root / f"{i}.hwpx", [f"기린 {i}"])
    with IndexStore(tmp_path / "index.sqlite") as store:
        with monkeypatch.context() as patch:
            patch.setattr(rules, "DOC_EXTENSIONS", rules.DOC_EXTENSIONS - rules.HANGUL_EXTENSIONS)
            Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"메모.txt": ("done", None)}
        before = store.db.execute("SELECT id, vec FROM segments ORDER BY id").fetchall()

        read = []
        real = hangul.read
        monkeypatch.setattr(hangul, "read", lambda file, stop: read.append(Path(file.name).name) or real(file, stop))
        indexer = Indexer(store, FakeEmbedder())
        assert indexer.versions.changed_components == []
        report = indexer.sync([root], should_stop=lambda: len(read) >= 2)
        assert report.unchanged == 1 and len(read) == 2
        assert sorted(state for state, _ in states(store).values()).count("pending") == 4
        Indexer(store, FakeEmbedder()).sync([root])
        assert sorted(read) == sorted(f"{i}.{suffix}" for i in range(3) for suffix in ("hwp", "hwpx"))      # 저마다 한 번씩
        assert {state for state, _ in states(store).values()} == {"done"}
        assert store.db.execute("SELECT id, vec FROM segments ORDER BY id LIMIT ?", (len(before),)).fetchall() == before
        assert {Path(hit.path).suffix for hit in Searcher(store).search("기린", None)} >= {".hwp", ".hwpx"}


def test_long_documents_are_read_in_steps(tmp_path):
    root = tmp_path / "chosen"
    root.mkdir()
    path = write_hwp(root / "긴 글.hwp", [f"{i}번째 문단입니다. " + "가나다 라마바 " * 100 for i in range(150)])
    with IndexStore(tmp_path / "index.sqlite") as store:
        indexer = Indexer(store, FakeEmbedder())
        indexer.sync([root], finish_long=False)
        assert states(store)["긴 글.hwp"][0] == "partial"
        indexer.finish_long_files()
        bodies = [body for (body,) in store.db.execute("""SELECT t.body FROM fts t JOIN segments s ON s.id = t.rowid
                                                          WHERE s.kind = 'chunk' ORDER BY s.loc""")]
    assert len(bodies) > DOC_STEP and bodies == extractors.chunks(hangul.read(str(path))[0])


def test_reasons_are_kept_and_shown(window, tmp_path):  # noqa: F811
    root = tmp_path / "chosen"
    root.mkdir()
    write_hwp(root / "암호.hwp", ["비밀"], flags=3)
    write_hwp(root / "배포용.hwp", ["비밀"], flags=5, preview="얼룩말 공고문")
    write_hwp(root / "빈 문서.hwp", [""])
    write_hwp(root / "보통.hwp", ["얼룩말"])
    (root / "깨짐.hwp").write_bytes(b"broken")
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"암호.hwp": ("skipped", hangul.LOCKED), "배포용.hwp": ("done", None), "보통.hwp": ("done", None),
                                 "빈 문서.hwp": ("skipped", "no text"), "깨짐.hwp": ("failed", hangul.UNKNOWN)}
        hits = {Path(hit.path).name: hit for hit in Searcher(store).search("얼룩말", None)}
    note = hangul.PREVIEW[hangul.DISTRIBUTED]
    assert hits["배포용.hwp"].info["note"] == note and "note" not in hits["보통.hwp"].info
    view = window.preview
    view.index = tmp_path / "index.sqlite"
    show(window, [hits["배포용.hwp"], hits["보통.hwp"]])
    window.move_selection(1)
    assert view.place.text() == note and view.text.toPlainText() == "얼룩말 공고문"
    window.move_selection(1)
    assert view.path.toPlainText().endswith("보통.hwp") and view.place.isHidden()
    for name, reason in (("암호.hwp", hangul.LOCKED), ("깨짐.hwp", hangul.UNKNOWN), ("빈 문서.hwp", "글이 없습니다"), ("배포용.hwp", note)):
        show(window, [found_name(str(root / name), "doc", size=2048)])
        window.move_selection(1)
        assert wait_for(lambda: reason in view.message.text())
        assert "파일 이름이 일치합니다." in view.message.text()
    show(window, [found_name(str(root / "보통.hwp"), "doc", size=2048)])
    window.move_selection(1)
    assert not wait_for(lambda: "읽" in view.message.text(), 0.5)


def test_names_kept_from_before_become_documents(tmp_path):
    root = tmp_path / "chosen"
    root.mkdir()
    for name in ("예산.hwp", "예산.HWPX", "예산.xyz"):
        (root / name).write_bytes(b"x")
    with NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([root], [])
        index.db.execute("UPDATE entries SET kind = 'other'")
        index.db.execute("DELETE FROM meta WHERE key = 'kinds'")
        index.db.commit()
    for _ in range(2):
        with NameIndex(tmp_path / "names.sqlite") as index:
            kinds = dict(index.db.execute("SELECT name, kind FROM entries WHERE is_dir = 0"))
            assert kinds == {"예산.hwp": "doc", "예산.HWPX": "doc", "예산.xyz": "other"}
