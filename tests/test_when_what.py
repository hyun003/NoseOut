"""검색어에서 날짜와 종류를 알아듣는 규칙. 시각은 고정한다."""

from datetime import datetime

import pytest

from noseout import when_what
from noseout.when_what import CREATED, MODIFIED, TAKEN

NOW = datetime(2027, 1, 20, 14, 30)          # 수요일


def read(text, now=NOW):
    return when_what.read(text, now)


def days(reading) -> tuple[str, str]:
    """(첫날, 마지막 날의 다음 날)."""
    start, end = (datetime.fromtimestamp(edge) for edge in (reading.start, reading.end))
    assert (start.hour, end.hour) == (0, 0)
    return f"{start:%Y-%m-%d}", f"{end:%Y-%m-%d}"


@pytest.mark.parametrize("text, first, after", [
    ("오늘 만든 파일", "2027-01-20", "2027-01-21"), ("어제 파일", "2027-01-19", "2027-01-20"), ("그제 파일", "2027-01-18", "2027-01-19"),
    ("그저께 받은 파일", "2027-01-18", "2027-01-19"),
    ("이번 주 문서", "2027-01-18", "2027-01-25"), ("지난주 문서", "2027-01-11", "2027-01-18"), ("저번주 문서", "2027-01-11", "2027-01-18"),
    ("이번 달 PDF", "2027-01-01", "2027-02-01"), ("지난달 PDF", "2026-12-01", "2027-01-01"), ("지난 달PDF", "2026-12-01", "2027-01-01"),
    ("올해 사진", "2027-01-01", "2028-01-01"), ("작년 사진", "2026-01-01", "2027-01-01"), ("재작년 사진", "2025-01-01", "2026-01-01"),
    ("최근 PDF", "2026-12-22", "2027-01-21"), ("최근 일주일 PDF", "2027-01-14", "2027-01-21"),
    ("3일 전 파일", "2027-01-17", "2027-01-18"), ("2주 전 파일", "2027-01-04", "2027-01-11"), ("두 달 전 사진", "2026-11-01", "2026-12-01"),
    ("2025년 계약서", "2025-01-01", "2026-01-01"), ("2025년 3월 사진", "2025-03-01", "2025-04-01"), ("2025년3월5일 사진", "2025-03-05", "2025-03-06"),
    ("3월 사진", "2026-03-01", "2026-04-01"), ("3월사진", "2026-03-01", "2026-04-01"), ("3월 5일 사진", "2026-03-05", "2026-03-06"),
    ("1월 사진", "2027-01-01", "2027-02-01"), ("지난 1월 사진", "2026-01-01", "2026-02-01"), ("1월 21일 사진", "2026-01-21", "2026-01-22"),
])
def test_dates_follow_the_calendar(text, first, after):
    assert days(read(text)) == (first, after)


@pytest.mark.parametrize("now, text, first, after", [
    ((2027, 1, 1, 0, 0), "어제 파일", "2026-12-31", "2027-01-01"), ((2027, 1, 1, 0, 0), "지난달 PDF", "2026-12-01", "2027-01-01"),
    ((2027, 1, 1, 0, 0), "이번 주 문서", "2026-12-28", "2027-01-04"), ((2026, 12, 31, 23, 59), "올해 문서", "2026-01-01", "2027-01-01"),
    ((2027, 3, 31, 12, 0), "한 달 전 사진", "2027-02-01", "2027-03-01"), ((2027, 3, 31, 12, 0), "최근 한 달 사진", "2027-03-01", "2027-04-01"),
    ((2028, 3, 1, 12, 0), "어제 사진", "2028-02-29", "2028-03-01"), ((2028, 3, 1, 12, 0), "지난달 사진", "2028-02-01", "2028-03-01"),
    ((2027, 3, 1, 12, 0), "지난달 사진", "2027-02-01", "2027-03-01"), ((2027, 3, 1, 12, 0), "2월 29일 사진", "2024-02-29", "2024-03-01"),
    ((2027, 11, 1, 12, 0), "지난주 문서", "2027-10-25", "2027-11-01"),
])
def test_turns_of_the_month_the_year_and_leap_days(now, text, first, after):
    assert days(read(text, datetime(*now))) == (first, after)


@pytest.mark.parametrize("text, rest, kind", [
    ("지난달 PDF", "", "PDF"), ("지난달 계약서 PDF", "계약서", "PDF"), ("작년에 찍은 바다 사진", "바다", "사진"), ("어제 작업한 엑셀", "", "엑셀"),
    ("지난주 발표 파워포인트 찾아줘", "발표", "파워포인트"), ("이번 달 피피티", "", "파워포인트"), ("지난달 회의 녹음", "회의", "녹음"),
    ("지난달 동영상", "", "영상"), ("어제 고친 한글 문서", "", "한글 문서"), ("오늘 만든 워드 파일", "", "워드"), ("지난주 문서", "", "문서"),
    ("예산 엑셀", "예산", "엑셀"), ("사진 파일", "", "사진"), ("어제 수정한 코드", "", "코드"), ("지난달 계약서", "계약서", None),
    ("어제 받은 압축 파일", "", "압축 파일"), ("지난주 백업 압축파일", "백업", "압축 파일"), ("어제 받은 zip", "", "압축 파일"), ("zip 파일", "", "압축 파일"),
    ("오늘 고친 발표자료", "", "발표자료"), ("지난주 기말 발표 자료", "기말", "발표자료"),
    ("한글 문서만", "", "한글 문서"), ("이미지만", "", "그림"), ("바다 사진만", "바다", "사진"), ("PDF만", "", "PDF"), ("지난달 이미지만", "", "그림"),
    ("어제 받은 파일 중 청구서", "청구서", None), ("어제 받은 파일들 가운데 청구서 찾아줘", "청구서", None), ("어제 받은 파일 중에서 PDF", "", "PDF"),
    ("작년에 찍은 사진 중 바다", "바다", "사진"), ("지난달 문서 중에 계약서 PDF", "계약서", "PDF"),
])
def test_kinds_and_what_is_left(text, rest, kind):
    reading = read(text)
    assert (reading.rest, reading.kind.label if reading.kind else None) == (rest, kind)


@pytest.mark.parametrize("text, by", [
    ("어제 받은 파일", CREATED), ("지난주에 다운로드한 PDF", CREATED), ("작년에 찍은 사진", TAKEN), ("어제 수정한 문서", MODIFIED),
    ("지난달 문서", MODIFIED), ("작년 사진", MODIFIED), ("지난달 회의에서 받은 PDF", CREATED),
])
def test_the_verb_says_which_date(text, by):
    assert read(text).by == by


@pytest.mark.parametrize("text", [
    "작년 대비 매출", "3월의 눈", "오늘의 운세", "올해의 책", "2025년 회고", "3월", "2025년", "PDF", "사진", "사진 동아리 회칙", "엑셀 단축키",
    "PDF 합치는 법", "문서 보관 기간", "코드 리뷰", "할인 코드", "어제 본 영화", "어제 읽은 문서", "지난주에 보낸 파일", "3월부터 5월 사진", "작년 여름 사진",
    "압축 파일", "압축 파일 푸는 법", "파일 압축 풀기", "기말 발표자료", "발표자료", "발표자료 만드는 법", "할인 코드만", "지난달 받은 할인 코드만", "사진 중 바다",
    "작년 사진 중 가장 잘 나온 것", "어제 회의 중 나온 이야기", "지난달 공사 중 사진 정리", "한글만", "너만", "사진만 찍는 법",
    "2월 30일 사진", "13월 사진", "최근 이슈", "내일 회의 문서", "이번 주말 사진", "3일차 사진", "", "   ", "계약서",
])
def test_doubtful_words_are_left_alone(text):
    assert read(text) is None


@pytest.mark.parametrize("text", ["60년 전", "60년 전 사진", "999년 전 사진", "최근 100년 파일", "지난 60년 문서", "999달 전 문서", "0일 전 파일"])
def test_dates_no_file_has_are_left_alone(text):
    """전에는 1970년보다 앞선 날짜에서 오류가 났다(Windows)."""
    assert read(text) is None


def test_an_error_while_reading_dates_is_not_an_error_of_the_search(monkeypatch):
    monkeypatch.setattr(when_what, "_span", lambda *_: 1 / 0)
    assert read("지난달 계약서 PDF") is None


def test_label_says_the_days_it_means():
    assert read("지난달 PDF").label == "지난달(12월 1~31일) · PDF"
    assert read("3월 사진").label == "3월(2026년 3월 1~31일) · 사진"
    assert read("지난주 문서").label == "지난주(1월 11~17일) · 문서"
    assert read("어제 받은 파일").label == "어제(1월 19일) · 만들어진 날 기준"
    assert read("이번 주 문서", datetime(2027, 1, 1)).label == "이번 주(12월 28일~1월 3일) · 문서"
    assert read("작년에 찍은 사진").label == "작년(2026년) · 사진 · 찍은 날 기준"


def test_screenshots_are_not_photos():
    photo, shot = read("지난달 사진").kind, read("지난달 스크린샷").kind
    assert photo.shots is False and shot.shots is True
    assert read("지난달 사진").holds("DSC_1.jpg") and not read("지난달 사진").holds("스크린샷 2026-12-01 101010.png")
    assert read("지난달 스크린샷").holds("스크린샷 2026-12-01 101010.png") and not read("지난달 스크린샷").holds("DSC_1.jpg")


def test_slides_are_known_by_their_name_too():
    """ "발표자료"라는 이름의 PDF도 발표자료다."""
    reading = read("오늘 고친 발표자료")
    assert [reading.holds(name) for name in ("1팀.pptx", "발표자료 최종.pdf", "기말_발표 자료.hwp", "발표.pdf", "메모.txt")] == [True, True, True, False, False]
    assert read("어제 받은 파일 중 청구서").by == CREATED


def test_reading_is_quick_enough_for_every_keystroke():
    import time

    texts = ["지난달 계약서 PDF", "가" * 2000, "3월 " * 500, "어제 받은 " + "파일 " * 400]
    began = time.perf_counter()
    for text in texts * 5:
        read(text)
    assert time.perf_counter() - began < 1.0
