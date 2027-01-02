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


@pytest.mark.parametrize("now, text, first, after", [
    ((2027, 1, 20), "작년 여름 사진", "2026-06-01", "2026-09-01"), ((2027, 1, 20), "올해 봄 사진", "2027-03-01", "2027-06-01"),
    ((2027, 1, 20), "올해 봄", "2027-03-01", "2027-06-01"), ((2027, 1, 20), "재작년 가을 문서", "2025-09-01", "2025-12-01"),
    ((2027, 1, 20), "2025년 여름 사진", "2025-06-01", "2025-09-01"), ((2027, 1, 20), "지난해 봄에 찍은 사진", "2026-03-01", "2026-06-01"),
    # 겨울은 해를 넘긴다
    ((2027, 1, 20), "지난겨울 영상", "2025-12-01", "2026-03-01"), ((2027, 3, 1), "지난겨울 영상", "2026-12-01", "2027-03-01"),
    ((2027, 2, 28), "지난 겨울 영상", "2025-12-01", "2026-03-01"), ((2027, 7, 1), "저번 겨울 영상", "2026-12-01", "2027-03-01"),
    ((2027, 7, 1), "작년 겨울 사진", "2026-12-01", "2027-03-01"), ((2027, 7, 1), "2023년 겨울 사진", "2023-12-01", "2024-03-01"),
    ((2027, 1, 20), "올겨울 사진", "2026-12-01", "2027-03-01"), ((2027, 1, 20), "올해 겨울 사진", "2026-12-01", "2027-03-01"),
    ((2027, 12, 1), "이번 겨울 사진", "2027-12-01", "2028-03-01"), ((2027, 7, 1), "올 겨울 사진", "2026-12-01", "2027-03-01"),
    # "지난"은 이미 끝난 것, "이번"과 "올"은 올해의 것
    ((2027, 8, 31), "지난여름 사진", "2026-06-01", "2026-09-01"), ((2027, 9, 1), "지난여름 사진", "2027-06-01", "2027-09-01"),
    ((2027, 8, 31), "올여름 사진", "2027-06-01", "2027-09-01"), ((2027, 10, 1), "이번 여름에 받은 파일", "2027-06-01", "2027-09-01"),
    ((2027, 1, 20), "작년 여름철 사진", "2026-06-01", "2026-09-01"), ((2027, 1, 20), "지난가을사진", "2026-09-01", "2026-12-01"),
])
def test_seasons(now, text, first, after):
    assert days(read(text, datetime(*now))) == (first, after)


@pytest.mark.parametrize("text, rest", [("작년 여름 휴가 사진", "휴가"), ("제주도 작년 여름에 찍은 사진", "제주도"), ("작년 여름휴가 사진", "여름휴가"),
                                       ("작년 겨울왕국 영상", "겨울왕국")])
def test_what_is_left_beside_a_season(text, rest):
    """붙여 쓴 낱말의 계절은 날짜가 아니라 찾을 말이다."""
    reading = read(text)
    assert reading.rest == rest and reading.label.startswith("작년(" if "여름휴가" in text or "왕국" in text else "작년 여름(")


@pytest.mark.parametrize("text", [
    "여름휴가 계획서", "겨울왕국", "겨울왕국 영상", "여름 사진", "봄 사진", "가을 문서", "지난 겨울왕국 영상", "작년 여름의 기억", "작년 여름부터 사진", "작년 여름까지 사진",
    "작년 여름 이후 사진", "올여름휴가 계획서", "2025년 여름", "여름방학 숙제 문서", "올가미 사진", "작년 여름 7월 사진", "다음 겨울 사진", "작년 봄 여름 사진",
])
def test_seasons_that_are_not_dates(text):
    assert read(text) is None


@pytest.mark.parametrize("when", ["지난 봄", "이번 겨울", "올여름", "3월", "지난달", "지난주 금요일", "어제", "최근", "2025년 3월", "작년"])
@pytest.mark.parametrize("word, end", [("사진관", "사진"), ("영상제", "영상"), ("사진전", "문서"), ("그림자", "사진"), ("녹음기", "문서"), ("문서고", "사진"),
                                       ("코드네임", "문서"), ("파일럿", "영상"), ("wordpress", "문서"), ("쓴맛", "문서"), ("캡처보드", "사진")])
def test_a_kind_that_begins_another_word_is_not_a_kind(when, word, end):
    """날짜에 붙여 쓴 "사진"은 낱말이 거기서 끝날 때만 사진이다. "봄사진관", "3월영상제"는 이름이므로 통째로 찾는다."""
    reading = read(f"{when}{word} {end}")
    whole = {"지난주 금요일": "금요일"}.get(when)           # 띄어 쓴 앞부분은 그것만으로도 날짜다
    assert reading.rest == whole + word if whole else reading is None
    assert read(f"{when} {word} {end}").rest == word                     # 띄어 쓴 것은 전처럼 날짜다


@pytest.mark.parametrize("text, rest, by", [
    ("지난 봄사진", "", MODIFIED), ("3월사진들", "", MODIFIED), ("지난달사진만", "", MODIFIED), ("어제사진파일", "", MODIFIED), ("작년사진 중 바다", "바다", MODIFIED),
    ("3월PDF", "", MODIFIED), ("어제받은파일", "", CREATED), ("어제찍은사진", "", TAKEN), ("어제 찍은사진들", "", TAKEN), ("어제쓴글 문서", "쓴글", MODIFIED),
    ("어제만든것", "", CREATED), ("3월에받은계약서", "받은계약서", MODIFIED),
])
def test_what_is_written_together_with_a_date_is_still_read(text, rest, by):
    reading = read(text)
    assert reading.dated and (reading.rest, reading.by) == (rest, by)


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
    ("예산 xltx", "예산", "엑셀"), ("예산 xlsm 파일", "예산", "엑셀"), ("지난달 xlsb", "", "엑셀"), ("발표 pptm", "발표", "파워포인트"), ("틀 potx", "틀", "파워포인트"), ("어제 받은 PPSX", "", "파워포인트"),
    ("지난달 docm", "", "워드"), ("지난달 dotx", "", "워드"),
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
    "PDF 합치는 법", "문서 보관 기간", "코드 리뷰", "할인 코드", "어제 본 영화", "어제 읽은 문서", "지난주에 보낸 파일", "3월부터 5월 사진",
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
    assert read("작년 여름 사진").label == "작년 여름(2026년 6월 1일~8월 31일) · 사진"
    assert read("2023년 겨울 사진").label == "2023년 겨울(2023년 12월 1일~2024년 2월 29일) · 사진"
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


@pytest.mark.parametrize("text, without_date, without_kind", [
    ("작년 영상", "작년", "영상"), ("작년에 찍은 바다 사진", "작년에 찍은 바다", "바다 사진"), ("바다 사진 작년", "바다 작년", "바다 사진"),
    ("어제 받은 PDF 중 청구서", "어제 받은 청구서", "청구서 PDF"), ("지난달 계약서 PDF 찾아줘", "지난달 계약서", "계약서 PDF"),
    ("작년 사진 파일을", "작년", "사진"), ("3월사진", "3월", "사진"), ("작년 가족사진", "작년 가족사진", "가족사진"),
    ("지난달 계약서 받은 PDF", "지난달 계약서 받은", "계약서 PDF"), ("작년 한글 문서", "작년", "한글 문서"), ("지난달에 찍은 파일", "지난달에 찍은", ""),
])
def test_one_of_the_two_can_be_left_out_and_is_searched_as_a_word(text, without_date, without_kind):
    reading = read(text)
    undated, unkinded = reading.undated, reading.unkinded
    assert undated.rest == without_date and undated.kind is reading.kind and not undated.dated
    assert unkinded.rest == without_kind and unkinded.kind is None
    assert (unkinded.start, unkinded.end, unkinded.by) == (reading.start, reading.end, reading.by)
    assert f"{undated.label}" in reading.label and len({reading.key, undated.key, unkinded.key}) == 3


@pytest.mark.parametrize("text", ["어제 파일", "지난달", "회의록 엑셀", "작년 계약서"])
def test_what_was_read_alone_has_nothing_to_leave_out(text):
    reading = read(text)
    assert reading is not None and reading.undated is None and reading.unkinded is None
