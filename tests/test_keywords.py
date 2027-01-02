"""쉼표로 나눈 검색어: 무엇을 나누고 무엇을 나누지 않는가, 날짜와 종류는 모든 키워드의 조건인가."""

from datetime import datetime

import pytest

from noseout import keywords, when_what

NOW = datetime(2027, 1, 20, 14, 30)


@pytest.mark.parametrize("text, parts", [
    ("바다, 강아지, 생일 케이크", ["바다", "강아지", "생일 케이크"]),
    ("바다，강아지、케이크", ["바다", "강아지", "케이크"]),                       # 전각 쉼표
    (" ,바다 , , 강아지,, ", ["바다", "강아지"]),                              # 빈 것은 버린다
    ("바다, 강아지, 바다,  강아지 ", ["바다", "강아지"]),                       # 같은 것은 한 번
    ("API, api, 회의", ["API", "회의"]),
    ("생일   케이크, 바다", ["생일 케이크", "바다"]),
    ("바다, !!, 강아지", ["바다", "강아지"]),                                  # 찾을 글자가 없는 것
    ("바다,", ["바다"]), (",", []), ("", []), ("바다", ["바다"]),
    ("2025, 2026", ["2025", "2026"]),
    ("1,000원, 영수증", ["1,000원", "영수증"]),
    ("도쿄(신주쿠, 시부야), 오사카", ["도쿄(신주쿠, 시부야)", "오사카"]),
    ('"바다, 강아지", 케이크', ['"바다, 강아지"', "케이크"]),
    ("바다 (여름, 강아지", ["바다 (여름", "강아지"]),                            # 닫지 않은 괄호는 괄호가 아니다
    ("and/or, 계약", ["and/or", "계약"]),
])
def test_commas_divide(text, parts):
    assert keywords.pieces(text) == parts


@pytest.mark.parametrize("text", [
    "1,000원", "3,4월 매출", "3, 4월 매출", "1, 2학기", "foo(a, b)", "x = 1, y = 2", "{a, b}", "arr[0, 1]", "items.map(a, b); run()",
    r"C:\자료, 사진\여름", "D:/자료, 사진/여름", r"\\server\공유, 자료", "https://example.com/a,b", "./src, ./tests", "code: retry, backoff",
    "바다, 강아지.mp4", "회의록, 최종.docx", "이름에 쉼표, 있는 것.hwp"])
def test_what_is_not_a_list_stays_whole(text):
    assert keywords.pieces(text) == [text]
    read = keywords.read(text, NOW)
    assert read.find(True, False) is None and read.find(False, True) is None


@pytest.mark.parametrize("text", ["바다", "바다의 강아지 사진", "지난달 계약서 PDF", "지난달 PDF", "작년 영상", "INV-4821", "1,000원", "바다,", "바다, 바다", ""])
def test_without_two_keywords_nothing_changes(text):
    read = keywords.read(text, NOW)
    assert read.reading == (when_what.read(text, NOW) if text else None)
    assert read.find(True, False) is None and read.find(False, False) is None


def test_code_is_not_read_for_dates_or_lists():
    assert keywords.read("code: 지난달, PDF", NOW) == keywords.Asked()


@pytest.mark.parametrize("text, same, words", [
    ("작년 영상, 바다, 강아지", "바다 강아지 작년 영상", ("바다", "강아지")),
    ("바다, 강아지, 작년 영상", "바다 강아지 작년 영상", ("바다", "강아지")),
    ("바다, 작년 영상, 강아지", "바다 강아지 작년 영상", ("바다", "강아지")),
    ("작년, 영상, 바다, 강아지", "바다 강아지 작년 영상", ("바다", "강아지")),
    ("지난달 바다, 강아지 사진", "지난달 바다 강아지 사진", ("바다", "강아지")),
])
def test_dates_and_kinds_are_conditions_for_every_keyword(text, same, words):
    read, plain = keywords.read(text, NOW), when_what.read(same, NOW)
    assert read.words == words
    assert (read.reading.start, read.reading.end, read.reading.kind, read.reading.rest) == (plain.start, plain.end, plain.kind, "바다 강아지")
    assert read.find(True, False) == keywords.Find(read.plain, words)


def test_one_keyword_with_a_condition_is_searched_as_before_but_narrowed():
    """과제가 정한 보기: "작년 영상, 바다". 나눌 것은 하나뿐이라 따로 찾지 않는다. 쉼표 없이 "바다 작년 영상"으로 쓴 것과 같다."""
    read = keywords.read("작년 영상, 바다", NOW)
    assert read.reading == when_what.read("바다 작년 영상", NOW) and read.find(True, False) is None and read.find(False, False) is None


def test_conditions_that_disagree_are_keywords():
    read = keywords.read("작년 사진, 올해 영상", NOW)
    assert read.reading is None and read.words == ("작년 사진", "올해 영상")
    assert keywords.read("할인, 코드", NOW).words == ("할인", "코드")           # 홀로 쓴 '코드'는 내용일 때가 많다


def test_turning_the_condition_off_leaves_the_words_as_written():
    read = keywords.read("지난달 바다, 강아지 사진", NOW)
    assert read.find(False, False) == keywords.Find(("지난달 바다", "강아지 사진"))
    assert read.find(False, True) == keywords.Find((), (), "지난달 바다 강아지 사진")


def test_only_the_first_five_are_searched():
    read = keywords.read("하나, 둘째, 셋째, 넷째, 다섯째, 여섯째, 일곱째", NOW)
    find = read.find(False, False)
    assert find.plain == ("하나", "둘째", "셋째", "넷째", "다섯째") and find.more
    assert read.find(False, True).sentence == "하나 둘째 셋째 넷째 다섯째 여섯째 일곱째"       # 한 문장에는 모두
    assert not keywords.read("하나, 둘째, 셋째, 넷째, 다섯째", NOW).find(False, False).more
    assert [keywords.count(n) for n in range(1, 6)] == ["한 가지", "두 가지", "세 가지", "네 가지", "다섯 가지"]


def test_a_mistake_while_reading_dates_still_searches(monkeypatch):
    monkeypatch.setattr(when_what, "_read", lambda *a: 1 / 0)
    read = keywords.read("지난달, 바다, 강아지", NOW)
    assert read.words == ("지난달", "바다", "강아지") and read.reading is None
