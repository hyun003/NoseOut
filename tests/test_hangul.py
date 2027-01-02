"""한글 문서(HWP 5.0, HWPX)의 글 읽기, 색인, 미리보기. 시험 파일은 코드로 만들고(hangul_files), 한글로 저장한 작은 공개 예제도 쓴다."""

import io
import json
import os
import re
import struct
import sys
import time
import tracemalloc
import zipfile
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from hangul_files import (Cell, Equation, Field, Gone, Part, Picture, Table, compound, deflate, hwp_header, record,  # noqa: E402
                          section_records, section_xml, write_hwp, write_hwpx)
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


def test_bars_people_wrote_stay(tmp_path):
    """칸에 든 |는 글이다. |뿐인 줄도 빼지 않는다."""
    assert both(tmp_path, [[Table([["|"]])], "끝"]) == "|\n끝"
    assert both(tmp_path, [[Table([["이름", "기본액", "추가액"], ["|", "", ""], ["", "|", "|"], ["다", "", "사만원"]])]]) == \
        "이름 | 기본액 | 추가액\n| |\n| | | |\n다 | | 사만원"
    bars = Table([["가", "1"], ["|", "|"], ["|", ""]])
    assert seen(both(tmp_path, [[Table([["앞", [[bars]], "", [[bars]], "뒤"], ["1", "2", "3", "4", ""]])]])) == \
        "앞 |\n가 | 1\n| | |\n| |\n가 | 1\n| | |\n| |\n| 뒤\n1 | 2 | 3 | 4 |"


@BOTH
def test_a_table_too_big_to_show_its_empty_cells_says_so(tmp_path, monkeypatch, make):
    """빈 칸이 정말 빠졌을 때만 알린다."""
    monkeypatch.setattr(hangul, "MAX_GRID", 8)
    head = ["항목", "전월", "금월"]
    for rows, expected in (([head, ["교통비", "", "삼만원"], ["식비", "만원", "이만원"]], ("항목\t전월\t금월\n교통비\t삼만원\n식비\t만원\t이만원", hangul.WIDE)),
                           ([head, ["교통비", "", "삼만원"]], ("항목 | 전월 | 금월\n교통비 | | 삼만원", None)),
                           ([head, ["교통비", "만원", "삼만원"], ["식비", "만원", "이만원"]], ("항목\t전월\t금월\n교통비\t만원\t삼만원\n식비\t만원\t이만원", None)),
                           ([["1", "", "가"], ["2", "", "나"], ["3", "", "다"]], ("1\t가\n2\t나\n3\t다", None))):       # 모양을 내려고 비운 열
        assert hangul.read(str(make(tmp_path / "a", [[Table(rows)]]))) == expected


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
    """글, 아니면 까닭. 다른 예외와 예상하지 못한 오류는 시험을 실패하게 한다."""
    try:
        return hangul.read(str(path))
    except ExtractError as error:
        assert "예상하지 못한" not in str(error)
        return "", str(error)


def steps(work) -> int:
    """`work`를 하는 동안 글 읽기 코드가 돈 횟수(줄과 반복). 시간과 달리 PC가 바빠도 같다."""
    count, tool, events = 0, sys.monitoring.PROFILER_ID, sys.monitoring.events
    files = {hangul.__file__, extractors.__file__}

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


@BOTH
def test_cut_anywhere(tmp_path, make):
    """파일을 어디서 잘라도, 저장 구조 안의 본문을 어디서 잘라도 잘린 것을 온전하다고 하지 않는다."""
    body = ["첫 문단", [Table([["이름", "값"]])], "끝" * 3000]
    path = make(tmp_path / "a", body)
    data = path.read_bytes()
    for size in range(0, len(data), max(1, len(data) // 97)):
        path.write_bytes(data[:size])
        text, reason = read_or_reason(path)
        assert reason or text.endswith("끝" * 3000)
    # 저장 구조는 온전하고 본문만 잘렸다: 읽은 데까지 넣고 그렇다고 알린다
    body = ["첫 문단", [Table([["이름", "값"]])], *(f"문단 {i}" for i in range(40))]
    whole = hangul.read(str(make(path, body)))[0]
    inside = section_records(body) if make is write_hwp else section_xml(body).encode()
    kept = 0
    for size in range(0, len(inside), max(1, len(inside) // 197)):
        text, reason = read_or_reason(write_hwp(path, raw=inside[:size], flags=0) if make is write_hwp else write_hwpx(path, xml=inside[:size]))
        assert whole.startswith(text) and (reason or not text or whole.startswith(text.rstrip("\n") + "\n"))     # HWP는 레코드 사이에서 잘리면 알 수 없다
        kept += bool(text) and reason == hangul.DAMAGED
    assert kept > 100


@BOTH
def test_every_byte_changed(tmp_path, make):
    body = ["첫 문단", [Table([["이름", "값"]])], ["이름: ", Field("이름을 쓰세요")]]
    path = make(tmp_path / "a", body)
    data = path.read_bytes()
    for at in range(0, len(data), max(1, len(data) // 400)):
        path.write_bytes(data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:])
        read_or_reason(path)
    inside = section_records(body) if make is write_hwp else section_xml(body).encode()
    for at in range(0, len(inside), max(1, len(inside) // 400)):
        changed = inside[:at] + bytes([inside[at] ^ 1]) + inside[at + 1:]
        read_or_reason(write_hwp(path, raw=changed, flags=0) if make is write_hwp else write_hwpx(path, xml=changed))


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


def test_lengths_that_lie_again_and_again(tmp_path):
    """부풀린 길이가 되풀이돼도 만든 글이 파일에 있는 글보다 많아지지 않는다."""
    lies = "Text:wstring:99999:" * 400
    text, _ = hangul.read(str(write_hwp(tmp_path / "a.hwp", raw=section_records(["앞 문단"]) + record(91, 0, lies.encode("utf-16-le")))))
    assert text.startswith("앞 문단") and len(text) < len(lies) + 10


def test_guides_that_lie_do_not_fill_the_memory(tmp_path):
    fields = [Field("Direction:wstring:99999:" * 1300, "쓴 글") for _ in range(3)]
    text, _, peak = measured(write_hwp(tmp_path / "a.hwp", [fields]))
    assert text == "쓴 글" * 3 and peak < 4 << 20        # 되풀이해 복사하면 39MB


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
def test_text_and_work_limits_keep_the_front(tmp_path, monkeypatch, make):
    path = make(tmp_path / "a", [f"문단 {i}" for i in range(20_000)])
    whole = hangul.read(str(path))[0]
    for name, limit in (("MAX_CHARS", 5000), ("MAX_WORK", 9000)):
        with monkeypatch.context() as patch:
            patch.setattr(hangul, name, limit)
            text, note = hangul.read(str(path))
        assert note == hangul.CUT and 1000 < len(text) < len(whole) / 2 and whole.startswith(text[:-10])


@BOTH
def test_a_long_paragraph_is_cut_with_a_reason(tmp_path, monkeypatch, make):
    """한 문단이 글의 한도를 넘어도 잘렸다고 알린다."""
    path = make(tmp_path / "a", ["앞", "가나다라" * 50_000])
    monkeypatch.setattr(hangul, "MAX_CHARS", 150_000)
    text, note = hangul.read(str(path))
    assert text == ("앞\n" + "가나다라" * 50_000)[:150_001] and note == hangul.CUT


def test_many_short_lines_do_not_fill_the_memory(tmp_path):
    """한 문단의 아주 짧은 줄 수십만 개. 줄마다 글자 객체를 만들어 두지 않는다."""
    count = 400_000
    lines = "가\n" * count
    text, note, peak = measured(write_hwpx(tmp_path / "a", xml=f'<s xmlns="u"><p><t>{lines}</t></p></s>'))
    assert (text, note) == (lines[:-1], None) and peak < 14 << 20         # 줄마다 만들면 30MB가 넘는다
    lines = "가 " * count
    tracemalloc.start()
    try:
        assert len(extractors.chunks(lines)) > 400 and tracemalloc.get_traced_memory()[1] < 10 << 20
    finally:
        tracemalloc.stop()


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
    """글 한 칸마다 줄과 열이 하나씩 느는 표, 모두 비운 표, 칸마다 오른쪽 끝까지 합친 표."""
    cells = "".join(f'<tc><cellAddr rowAddr="{i}" colAddr="{i}"/><cellSpan rowSpan="9" colSpan="99999"/><subList><p><t>가</t></p></subList></tc>'
                    for i in range(20_000))
    text, _, peak = measured(write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><tbl>{cells}</tbl></p></s>'))
    assert text.count("가") >= 20_000 and len(text) < 500_000 and peak < 60 << 20
    cells = "".join(f'<tc><cellAddr rowAddr="{i >> 6}" colAddr="{i & 63}"/></tc>' for i in range(60_000))
    text, _, peak = measured(write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><t>앞</t><tbl>{cells}</tbl></p></s>'))
    assert text == "앞" and peak < 60 << 20
    # 첫 표는 MAX_GRID를 넘어 빈 칸을 적지 않는다. 그 안쪽의 표는 합친 칸을 자리마다 한 번씩만 펼친다
    for rows, columns in ((500, 500), (1, 1500)):
        cells = "".join(f'<tc><cellAddr rowAddr="{i % rows}" colAddr="{i}"/><cellSpan rowSpan="9" colSpan="99999"/><p><t>{"가" if i % 2 else ""}</t></p></tc>'
                        for i in range(columns))
        path, read = write_hwpx(tmp_path / "a.hwpx", xml=f'<s xmlns="u"><p><tbl>{cells}</tbl></p></s>'), []
        work = steps(lambda: read.append(hangul.read(str(path))))
        text, note = read[0]
        assert rows * columns <= hangul.MAX_GRID and note is None and columns // 2 <= text.count("가") and len(text) < 500_000
        assert work < 10 * rows * columns + 300 * columns


def wide(count: int) -> str:
    """한 줄의 칸마다 오른쪽 끝까지 합쳤다고 하는 표."""
    return "".join(f'<tc><cellAddr rowAddr="0" colAddr="{i}"/><cellSpan colSpan="99999"/><p><t>{"가" if i % 2 else ""}</t></p></tc>' for i in range(count))


def crossed(count: int) -> str:
    """첫 줄과 첫 열에만 칸이 있는 표."""
    cell = '<tc><cellAddr rowAddr="{}" colAddr="{}"/><p><t>가</t></p></tc>'
    return "".join(cell.format(0, i) for i in range(count)) + "".join(cell.format(i, 0) for i in range(1, count))


@pytest.mark.parametrize("cells", [wide, crossed])
def test_work_on_a_table_grows_with_its_cells(tmp_path, monkeypatch, cells):
    """줄 수 × 열 수만큼 돌지 않는다. 빈 칸을 적는 표는 줄 수 × 열 수가 MAX_GRID까지라 첫 줄만 긴 것으로 본다."""
    for grid in (1 << 18, 0) if cells is wide else (0,):
        monkeypatch.setattr(hangul, "MAX_GRID", grid)
        small, big = (steps(lambda: hangul.read(str(write_hwpx(tmp_path / "a", xml=f'<s xmlns="u"><p><tbl>{cells(count)}</tbl></p></s>'))))
                      for count in (200, 400))
        assert small > 1000 and big < small * 2.5


def test_table_lines_work_grows_with_the_cells():
    """DOCX의 표도 쓰는 함수: 한 줄만 긴 표, 끝까지 합친 긴 줄."""
    def crossed(count):
        return [["가"] * count, *[["나"] for _ in range(count)]]

    def blank(count):
        return [["가", *["", "다"] * (count // 2)], ["라"] * (count + 1), *[["나"] for _ in range(count)]]

    for table in (crossed, blank):
        small, big = (steps(lambda: extractors.table_lines(table(count))) for count in (300, 600))
        assert small > 300 and big < small * 2.5
    assert extractors.table_lines(crossed(3)) == ["가\t가\t가", "나", "나", "나"]
    assert extractors.table_lines(blank(4)) == ["가 | | 다 | | 다", "라 | 라 | 라 | 라 | 라", "나", "나", "나", "나"]
    assert extractors.table_lines([["가", *["나"] * 3000], ["", "다", *[None] * 2999]])[1] == "| 다"


@pytest.mark.parametrize("grid", [1 << 18, 0])
def test_stopping_while_a_table_is_put_together(tmp_path, monkeypatch, grid):
    monkeypatch.setattr(hangul, "MAX_GRID", grid)
    path = write_hwpx(tmp_path / "a", xml=f'<s xmlns="u"><p><tbl>{"".join(f"""<tc><cellAddr rowAddr="{i}" colAddr="{i % 9}"/><p><t>가</t></p></tc>"""
                                                                         for i in range(9000))}</tbl></p></s>')
    real, began = hangul._Page._rows, []
    monkeypatch.setattr(hangul._Page, "_rows", lambda page, cells: began.append(1) or real(page, cells))
    with pytest.raises(Stopped):
        hangul.read(str(path), lambda: bool(began))


def same_stream(path: Path, count: int, size: int) -> Path:
    """구역 `count`개가 모두 압축이 아닌 덩어리 하나를 가리키는 HWP."""
    names = {f"Section{i}": b"\xff" * (size if i == 0 else 64) for i in range(count)}
    data = bytearray(compound({"FileHeader": hwp_header(1), "BodyText": names}))
    at = [data.find((name + "\0").encode("utf-16-le")) for name in names]
    for other in at[1:]:
        data[other + 116:other + 124] = data[at[0] + 116:at[0] + 124]
    path.write_bytes(data)
    return path


def test_sections_that_share_one_stream(tmp_path, monkeypatch):
    """구역마다 같은 덩어리를 처음부터 다시 읽어도 읽는 양에 한도가 있고, 도중에 멈춘다."""
    path = same_stream(tmp_path / "a.hwp", 300, 64 << 10)
    real, reads = hangul._Storage._read, []
    monkeypatch.setattr(hangul._Storage, "_read", lambda storage, number: reads.append(number) or real(storage, number))
    with pytest.raises(Stopped):
        hangul.read(str(path), lambda: len(reads) > 1000)
    assert len(reads) < 20_000
    reads.clear()
    monkeypatch.setattr(hangul, "MAX_WORK", 4000, raising=False)
    with pytest.raises(ExtractError):
        hangul.read(str(path))
    assert len(reads) < 20_000                     # 모두 읽으면 38,000개가 넘는다


@pytest.mark.parametrize("where", ["missing", "not a stream"])
def test_sections_that_are_missing(tmp_path, where):
    """가운데 구역이 없으면 나머지만 넣고 그렇다고 알린다."""
    first, last = section_records(["첫 구역"]), section_records(["셋째 구역"])
    middle = {"Section1": {"a": first}} if where == "not a stream" else {}
    (tmp_path / "a.hwp").write_bytes(compound({"FileHeader": hwp_header(0), "BodyText": {"Section0": first, **middle, "Section2": last}}))
    assert hangul.read(str(tmp_path / "a.hwp")) == ("첫 구역\n셋째 구역", hangul.DAMAGED)
    with zipfile.ZipFile(tmp_path / "a.hwpx", "w") as archive:
        archive.writestr("Contents/section0.xml", section_xml(["첫 구역"]))
        archive.writestr("Contents/section2.xml", section_xml(["셋째 구역"]))
    assert hangul.read(str(tmp_path / "a.hwpx")) == ("첫 구역\n셋째 구역", hangul.DAMAGED)


def test_two_sections_with_one_name_are_told(tmp_path):
    with pytest.warns(UserWarning), zipfile.ZipFile(tmp_path / "a.hwpx", "w") as archive:
        for text in ("첫 구역", "바뀐 구역"):
            archive.writestr("Contents/section0.xml", section_xml([text]))
    assert hangul.read(str(tmp_path / "a.hwpx")) == ("바뀐 구역", hangul.DAMAGED)


def test_fields_outside_a_paragraph(tmp_path):
    """문단 밖의 필드 하나 때문에 나머지 글까지 못 읽지 않는다."""
    field = '<fieldBegin><stringParam name="Direction">안내</stringParam></fieldBegin>'
    for body in (f"{field}<fieldEnd/><p><t>나머지 글</t></p>", f"{field}<p><t>나머지 글</t><fieldEnd/></p>", f"<p>{field}<t>나머지 글</t></p><fieldEnd/>"):
        assert hangul.read(str(write_hwpx(tmp_path / "a", xml=f'<s xmlns="u">{body}</s>'))) == ("나머지 글", None)


@pytest.mark.parametrize("error, words", [(MemoryError(), "메모리가 모자라"), (TypeError("'NoneType' object is not subscriptable"), "예상하지 못한")])
def test_reasons_are_in_korean(tmp_path, monkeypatch, error, words):
    def broken(*_):
        raise error

    monkeypatch.setattr(hangul._Page, "start_paragraph", broken)
    with pytest.raises(ExtractError) as raised:
        hangul.read(str(write_hwp(tmp_path / "a.hwp", ["글"])))
    assert words in str(raised.value) and "object" not in str(raised.value)


def test_the_end_of_a_field_does_not_copy_the_text():
    page = hangul._Page()
    page.start_paragraph()
    page.start_field("안내")
    for _ in range(16):
        page.write("가" * 50_000)
    tracemalloc.start()
    try:
        page.end_field()
        assert tracemalloc.get_traced_memory()[1] < 100_000         # 잇고 나서 견주면 1.6MB
    finally:
        tracemalloc.stop()
    assert len(page.finish()) == 800_000


@pytest.mark.parametrize("pieces, left", [(["안내"], ""), ([" ", "안", "내 ", "\t"], ""), ([" 안내문"], "안내문"), (["안", " 내"], "안 내"), (["안"], "안"), ([" "], "")])
def test_only_the_whole_guide_is_left_out(pieces, left):
    page = hangul._Page()
    page.start_paragraph()
    page.start_field(" 안내 ")
    for piece in pieces:
        page.write(piece)
    page.end_field()
    assert page.finish() == left


def test_hidden_text_is_not_put_together(tmp_path, monkeypatch):
    """숨은 곳의 덧말이 되풀이돼도 버릴 글을 만들지 않는다."""
    real, made = hangul._Page.write, []
    monkeypatch.setattr(hangul._Page, "write", lambda page, text: made.append(len(text)) or real(page, text))
    body = f'<p><t>앞</t></p><hiddenComment><mainText>{"가" * 10_000}</mainText>{"<subText>나</subText>" * 50}</hiddenComment>'
    assert hangul.read(str(write_hwpx(tmp_path / "a", xml=f'<s xmlns="u">{body}</s>'))) == ("앞", None)
    assert sum(made) < 20_000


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


# 한 일의 양


def section(path: Path, body: str) -> Path:
    return write_hwpx(path, xml=f'<s xmlns="u">{body}</s>')


def nested(body: list, depth: int, kind: str = "table") -> list:
    for _ in range(depth):
        body = [[Table([[body]]) if kind == "table" else Part("box", body)]]
    return body


def names_beside(rows: int, names: int = 1) -> list:
    """세로로 합친 항목 이름이 줄마다 되풀이되는 표."""
    return [[Table([[*[Cell("이름" * 30, rows=rows)] * names, "1"], *[["1"] for _ in range(rows - 1)]])]]


@BOTH
@pytest.mark.parametrize("kind", ["table", "box"])
def test_closing_what_is_around_a_table_does_not_read_its_lines_again(tmp_path, monkeypatch, make, kind):
    class Loose:
        count, pattern = 0, extractors._LOOSE

        def search(self, text):
            self.count += len(text)
            return self.pattern.search(text)

    def scanned(depth: int) -> int:
        loose = Loose()
        monkeypatch.setattr(extractors, "_LOOSE", loose)
        text, note = hangul.read(str(make(tmp_path / "a", nested(names_beside(300), depth, kind))))
        assert text == "\n".join(["이름" * 30 + "\t1"] * 300) and note is None
        return loose.count

    small, big = scanned(4), scanned(16)
    assert big <= small                            # 겹마다 다시 훑으면 세 배가 넘는다


@BOTH
def test_names_repeated_by_merged_cells_are_work(tmp_path, monkeypatch, make):
    """합친 칸의 이름을 줄이나 열마다 되풀이해 불어난 글도, 바깥이 겹친 만큼 예산에 든다."""
    made = []
    monkeypatch.setattr(hangul, "Budget", lambda *args: made.append(extractors.Budget(*args)) or made[-1])
    columns = 120
    across = [[Table([[*map(str, range(columns)), "끝"], *[[Cell("이름" * 10, columns=columns - 1), "", "1"] for _ in range(columns)]])]]
    for body in (names_beside(400, 20), across):
        for depth in (0, 10):
            text, note = hangul.read(str(make(tmp_path / "a", nested(body, depth))))
            assert note is None and len(text) > 200_000
            assert hangul.MAX_WORK - made[-1].left > len(text) * (1 + 2 * depth) / 64
    # 예산을 다 쓴 뒤에는 마지막 표라도 얼마쯤만 더 되풀이한다
    monkeypatch.setattr(hangul, "MAX_WORK", 30_000)
    monkeypatch.setattr(hangul, "SPARE", 10_000, raising=False)
    cut, note = hangul.read(str(make(tmp_path / "a", nested(names_beside(400, 20), 10))))
    assert made[-1].left > -30_000 and note == hangul.CUT and cut.startswith("이름" * 30 + "\t")


def test_names_come_as_they_are_written(tmp_path, monkeypatch):
    real, given = hangul._HwpxSection._start, []
    monkeypatch.setattr(hangul._HwpxSection, "_start",
                        lambda self, name, attributes: given.append(len(name) + sum(map(len, attributes))) or real(self, name, attributes))
    for address in ("v", "v" * 50_000):
        given.clear()
        body = "".join(f'<x:a{i} x:b="1"/>' for i in range(300))
        text, note, peak = measured(write_hwpx(tmp_path / "a", xml=f'<s xmlns="u" xmlns:x="{address}"><p><t>앞</t></p>{body}</s>'))
        assert (text, note) == ("앞", None) and sum(given) < 5000 and peak < 2 << 20


def test_any_prefix_reads_the_same(tmp_path):
    """접두어는 문서마다 다를 수 있다: 다른 이름, 기본 이름공간, 태그마다 다시 적은 것."""
    body = [[Part("head", "머리말"), "앞 ", Gone("지운 글"), Equation("E=mc^2"), Part("note", "각주")], ["이름: ", Field("이름을 쓰세요")],
            [Table([[Cell("항목", rows=2), "1"], ["2"]], caption="표 1")], [Picture("조직도"), Part("box", "상자")]]
    xml, home = section_xml(body), "http://www.hancom.co.kr/hwpml/2011/paragraph"
    whole = hangul.read(str(write_hwpx(tmp_path / "a", xml=xml)))
    assert whole[1] is None and all(word in whole[0] for word in ("머리말", "E=mc^2", "각주", "항목\t2", "조직도", "상자")) and "지운" not in whole[0]
    renamed = re.sub(r"(</?)hp:", r"\1본문.1:", xml).replace("xmlns:hp=", "xmlns:본문.1=")
    default = re.sub(r"(</?)hp:", r"\1", xml).replace("xmlns:hp=", "xmlns=")
    again = re.sub(r"(</)hp:", r"\1q:", re.sub(r"<hp:(\w+)", rf'<q:\1 xmlns:q="{home}"', xml))
    for other in (renamed, default, again, xml.replace("UTF-8", "UTF-16").encode("utf-16")):
        assert other != xml and hangul.read(str(write_hwpx(tmp_path / "a", xml=other))) == whole


def test_what_the_parser_keeps_is_counted(tmp_path, monkeypatch):
    """처음 보는 이름과 아직 끝나지 않은 태그: 꺼낸 글에는 나타나지 않지만 해석기가 들고 있다."""
    def read(more: str) -> tuple[str, str | None]:
        return hangul.read(str(section(tmp_path / "a", f"<p><t>앞</t></p>{more}<p><t>뒤</t></p>")))

    with monkeypatch.context() as patch:
        patch.setattr(hangul, "MAX_WORK", 30_000)
        assert read("<x/>" * 5000) == ("앞\n뒤", None)
        assert read("".join(f"<x{i}/>" for i in range(5000)))[1] == hangul.CUT
    monkeypatch.setattr(extractors, "MAX_TAG", 1 << 18, raising=False)
    assert read(f'<x a="{"a" * 150_000}"/><!--{"a" * 150_000}-->') == ("앞\n뒤", None)
    for long in (f'<x a="{"a" * 900_000}"/>', f'<!--{"a" * 900_000}-->'):
        assert read(long) == ("앞", hangul.CUT)


def test_a_list_of_too_many_parts_is_refused_before_it_is_read(tmp_path, monkeypatch):
    class Source(io.BytesIO):
        taken = 0

        def read(self, size=-1):
            data = super().read(size)
            self.taken += len(data)
            return data

    path = write_hwpx(tmp_path / "a", ["글"])
    with zipfile.ZipFile(path, "a") as archive:
        for i in range(600):
            archive.writestr(f"BinData/image{i}.png", b"")
    assert hangul.read(str(path)) == ("글", None)
    monkeypatch.setattr(extractors, "MAX_LISTING", 20_000, raising=False)
    source = Source(path.read_bytes())
    with pytest.raises(ExtractError) as error:
        hangul.read(source)
    assert str(error.value) == hangul.TOO_BIG and source.taken < 1000


def test_stopping_is_heard_inside_the_zip_reader(tmp_path):
    xml = '<s xmlns="u"><p><t>글</t></p></s>'.encode()
    with zipfile.ZipFile(tmp_path / "a", "w") as archive:
        archive.writestr("Contents/section0.xml", b"\0\0\0\xff\xff" * (1 << 21) + deflate(xml))
        part = archive.infolist()[0]
        part.compress_type, part.file_size, part.CRC = zipfile.ZIP_DEFLATED, len(xml), zlib.crc32(xml)
    with open(tmp_path / "a", "r+b") as file:        # 항목의 머리에도 같은 압축 방식을 적는다: 목록과 다르면 새 zipfile이 거절한다
        file.seek(8)
        file.write(struct.pack("<H", zipfile.ZIP_DEFLATED))
    assert hangul.read(str(tmp_path / "a")) == ("글", None)
    with pytest.raises(Stopped):
        hangul.read(str(tmp_path / "a"), lambda: True)


def linked(path: Path, data: bytes, table: int, order: list[int]) -> Path:
    """복합 파일의 사슬을 `order` 순서로 다시 잇는다. `table`: 그 표의 자리를 적은 머리의 위치."""
    data = bytearray(data)
    at = 512 + struct.unpack_from("<I", data, table)[0] * 512
    for number, after in zip(order, [*order[1:], 0xFFFFFFFE]):
        struct.pack_into("<I", data, at + number * 4, after)
    path.write_bytes(data)
    return path


def test_sectors_all_over_the_file_are_more_work(tmp_path, monkeypatch):
    count, reads, real = 8000, [], hangul._Storage._read
    data = compound({"FileHeader": hwp_header(0), "BodyText": {"Section0": b"\xff" * (count * 512)}})
    monkeypatch.setattr(hangul._Storage, "_read", lambda storage, number: reads.append(number) or real(storage, number))
    monkeypatch.setattr(hangul, "MAX_WORK", 3000)
    for order, least, most in ((list(range(count)), count, count + 200), ([x for i in range(count // 2) for x in (i, i + count // 2)], 300, 1000)):
        reads.clear()
        with pytest.raises(ExtractError):
            hangul.read(str(linked(tmp_path / "a.hwp", data, 76, order)))
        assert least <= len(reads) <= most


def short_chains(path: Path, count: int, together: int) -> Path:
    """작은 구역들이 사슬을 `together`개씩 함께 쓰는 HWP."""
    size, first = 63, 4                            # 구역 하나와 그 앞의 FileHeader가 쓰는 작은 섹터의 수
    data = compound({"FileHeader": hwp_header(0), "BodyText": {f"Section{i}": b"\xff" * size * 64 for i in range(count)}})
    for at in range(0, count, together):
        data = linked(path, data, 60, list(range(first + at * size, first + min(at + together, count) * size))).read_bytes()
    return path


def test_following_short_chains_is_work(tmp_path, monkeypatch):
    path = short_chains(tmp_path / "a.hwp", 60, 60)
    monkeypatch.setattr(hangul, "MAX_WORK", 8000)
    assert steps(lambda: read_or_reason(path)) < 250_000          # 세지 않으면 70만쯤


def test_the_same_tracked_range_again_and_again(tmp_path):
    def raw(count: int) -> bytes:
        return record(66, 0) + record(67, 1, "지운글".encode("utf-16-le")) + record(70, 1, struct.pack("<3I", 0, 2, 0x11 << 24) * count)

    assert hangul.read(str(write_hwp(tmp_path / "a", raw=raw(1), flags=0x4001))) == ("글", None)
    text, note, peak = measured(write_hwp(tmp_path / "a", raw=raw(300_000), flags=0x4001))
    assert (text, note) == ("글", None) and peak < 14 << 20         # 하나씩 들고 있으면 30MB가 넘는다


def tracked(path: Path, count: int) -> Path:
    ranges = b"".join(struct.pack("<3I", i * 4, i * 4 + 2, 0x11 << 24) for i in range(count))
    return write_hwp(path, raw=record(66, 0) + record(67, 1, "지운남은".encode("utf-16-le") * count) + record(70, 1, ranges), flags=0x4001)


def many_sections(path: Path, count: int) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for i in range(count):
            archive.writestr(f"Contents/section{i}.xml", section_xml(["글"]))
    return path


SHAPES = {
    "문단 hwp": lambda path, n: write_hwp(path, ["글"] * n * 3),
    "문단 hwpx": lambda path, n: write_hwpx(path, ["글"] * n * 3),
    "컨트롤 글자": lambda path, n: write_hwp(path, raw=record(66, 0) + record(67, 1, ("가\n" + "\x0b" * 8).encode("utf-16-le") * n * 3)),
    "지운 자리": lambda path, n: tracked(path, n * 3),
    "사슬": lambda path, n: short_chains(path, n // 5, 10),
    "디렉터리": lambda path, n: path.write_bytes(compound({"FileHeader": hwp_header(0), "BodyText": {"Section0": b""}, **{f"S{i}": b"" for i in range(n * 2)}})) and path,
    "구역": many_sections,
    "처음 보는 이름": lambda path, n: section(path, "<p><t>앞</t></p>" + "".join(f"<x{i}/>" for i in range(n * 5))),
    "조각": lambda path, n: section(path, f"<p>{'<t>가</t><lineBreak/>' * n * 3}</p>"),
    "누름틀": lambda path, n: write_hwpx(path, [["값 ", Field("여기에 쓰세요")]] * n),
    "지운 표시": lambda path, n: section(path, "<p>" + "".join(f'<deleteBegin Id="{i}"/>' for i in range(n * 5)) + "</p>"),
    "머리말": lambda path, n: write_hwpx(path, [[Part("head", f"머리 {i}"), "글"] for i in range(n)]),
    "설명": lambda path, n: write_hwpx(path, [[Picture("그림입니다.\n사람이 쓴 줄\n" * n)]]),
    "칸": lambda path, n: write_hwpx(path, [[Table([["항목", "", "값"] for _ in range(n)])]]),
    "되풀이한 이름": lambda path, n: write_hwpx(path, names_beside(n, 3)),
    "겹친 표": lambda path, n: write_hwpx(path, nested(names_beside(n), 8)),
}


@pytest.mark.parametrize("shape", SHAPES)
def test_twice_the_input_is_twice_the_work(tmp_path, monkeypatch, shape):
    """입력이 두 배면 도는 줄과 쓴 예산도 두 배쯤이고, 도는 줄은 쓴 예산에 비례한다. 라이브러리 안에서 하는 일은 여기서 보이지 않는다:
    그것은 위의 시험들이 저마다 센다."""
    made = []
    monkeypatch.setattr(hangul, "Budget", lambda *args: made.append(extractors.Budget(*args)) or made[-1])
    work, spent = [], []
    for count in (300, 600):
        path = SHAPES[shape](tmp_path / "a", count)
        work.append(steps(lambda: read_or_reason(path)))
        spent.append(hangul.MAX_WORK - made[-1].left)
    assert work[1] < work[0] * 2.5 and spent[1] < spent[0] * 2.5
    assert work[1] < spent[1] * 60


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
        real = Indexer._unpack
        monkeypatch.setattr(Indexer, "_unpack", lambda self, source, how: read.append(Path(source.path).name) or real(self, source, how))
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
        show(window, [found_name(str(root / name), "doc", size=2048)], name)
        window.move_selection(1)
        assert wait_for(lambda: reason in view.message.text())
        assert "파일 이름이 일치합니다." in view.message.text()
    show(window, [found_name(str(root / "보통.hwp"), "doc", size=2048)], "보통")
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
