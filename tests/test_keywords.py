"""쉼표로 나눈 검색어: 무엇을 나누고 무엇을 나누지 않는가, 날짜와 종류는 모든 키워드의 조건인가."""

import time
from datetime import datetime

import pytest

from noseout import keywords, when_what

NOW = datetime(2027, 1, 20, 14, 30)


@pytest.mark.parametrize("text, parts", [
    ("바다, 강아지, 생일 케이크", ["바다", "강아지", "생일 케이크"]),
    ("바다，강아지、케이크", ["바다", "강아지", "케이크"]),                       # 전각 쉼표
    (" ,바다 , , 강아지,, ", ["바다", "강아지"]),                              # 빈 것은 버린다
    ("생일   케이크, 바다", ["생일 케이크", "바다"]),
    ("바다, !!, 강아지", ["바다", "강아지"]),                                  # 찾을 글자가 없는 것
    ("바다,", ["바다"]), (",", []), ("", []), ("바다", ["바다"]),
    ("2025, 2026", ["2025", "2026"]),
    ("1,000원, 영수증", ["1,000원", "영수증"]),
    ("도쿄(신주쿠, 시부야), 오사카", ["도쿄(신주쿠, 시부야)", "오사카"]),
    ('"바다, 강아지", 케이크', ['"바다, 강아지"', "케이크"]),
    ("바다 (여름, 강아지", ["바다 (여름", "강아지"]),                            # 닫지 않은 괄호는 괄호가 아니다
    ("and/or, 계약", ["and/or", "계약"]),
    ("'개, 새', 사과", ["'개, 새'", "사과"]), ("'개, 새'를, 사과", ["'개, 새'를", "사과"]), ("‘개, 새’, 사과", ["‘개, 새’", "사과"]),
    ("「개, 새」, 사과", ["「개, 새」", "사과"]), ("『개, 새』, 사과", ["『개, 새』", "사과"]), ("“개, 새”, 사과", ["“개, 새”", "사과"]),
    ("《개, 새》, 사과", ["《개, 새》", "사과"]), ("〈개, 새〉, 사과", ["〈개, 새〉", "사과"]), ("（개，새），사과", ["（개，새）", "사과"]),
    ("don't, can't, 사과", ["don't", "can't", "사과"]),                          # 낱말 속의 '는 따옴표가 아니다
    ("'90s, '80s", ["'90s", "'80s"]), ("dogs', cats'", ["dogs'", "cats'"]), ("'개, don't, 새', 사과", ["'개, don't, 새'", "사과"]),
    ('27" 모니터, 24" 모니터', ['27" 모니터', '24" 모니터']), ("(가, 나]", ["(가", "나]"]),
    ("a.csv, b.csv", ["a.csv", "b.csv"]), ("달리기, 2.5", ["달리기", "2.5"]), ("달리기, 3.5km", ["달리기", "3.5km"]),
    ("1，000원，바다", ["1，000원", "바다"]), ("2026년, 바다", ["2026년", "바다"]),
])
def test_commas_divide(text, parts):
    assert keywords.pieces(text) == parts


@pytest.mark.parametrize("text", [
    "1,000원", "3,4월 매출", "3, 4월 매출", "1, 2학기", "foo(a, b)", "x = 1, y = 2", "{a, b}", "arr[0, 1]", "items.map(a, b); run()",
    r"C:\자료, 사진\여름", "D:/자료, 사진/여름", r"\\server\공유, 자료", "https://example.com/a,b", "./src, ./tests", "code: retry, backoff",
    "바다, 강아지.mp4", "회의록, 최종.docx", "이름에 쉼표, 있는 것.hwp",
    "회의, 최종.csv", "회의, 최종.PY", "회의, 최종.xyz", "회의, 최종.7z", "3，4월", "3、4월", "3, 4, 5월 사진", "작년 3, 4월 사진", "2025, 2026년 사진"])
def test_what_is_not_a_list_stays_whole(text):
    assert keywords.pieces(text) == [text]
    read = keywords.read(text, NOW)
    assert read.find(True, False) is None and read.find(False, True) is None


@pytest.mark.parametrize("text", ["바다", "바다의 강아지 사진", "지난달 계약서 PDF", "지난달 PDF", "작년 영상", "INV-4821", "1,000원", "2026년 3월 4월 사진", ""])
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
    assert read.reading == when_what.read("바다 작년 영상", NOW)
    assert read.find(True, False) == read.find(False, False) == read.find(True, True) == keywords.Find(sentence="바다 작년 영상", plain=(), alone=True)


@pytest.mark.parametrize("text, same", [
    ("올해 영상, 바다", "바다 올해 영상"), ("바다, 올해 영상", "바다 올해 영상"), ("영상, 올해, 바다", "바다 올해 영상"), ("바다,", "바다"), ("바다, !!", "바다"),
    ("고양이, 고양이", "고양이"), ("API, api", "API"), ("작년, 영상", "작년 영상"),
    ("지난달 바다, 바다 사진", "지난달 바다 사진"), ("2026년, 3월 사진, 바다", "바다 2026년 3월 사진"),
])
def test_one_thing_to_find_is_the_same_as_without_commas(text, same):
    read, plain = keywords.read(text, NOW), keywords.read(same, NOW)
    assert read.reading == plain.reading == when_what.read(same, NOW)
    for narrowed in (True, False):
        find = read.find(narrowed, False)
        assert (find.sentence, find.plain, find.words, find.alone) == (same, (), (), True)
        assert plain.find(narrowed, False) is None


def test_commas_inside_a_piece_survive_taking_the_conditions_off():
    for text, words in (("지난달 바다, 1,000원 사진", ("바다", "1,000원")), ("지난달 바다, foo(a, b) 사진", ("바다", "foo(a, b)")),
                        ('지난달 바다, "개, 새" 사진', ("바다", '"개, 새"')), ("지난달 바다 사진, 강아지 사진", ("바다", "강아지"))):
        read = keywords.read(text, NOW)
        assert read.words == words and read.reading.label.startswith("지난달") and read.reading.kind.label == "사진"
        assert len(read.plain) == len(words) and not read.find(True, False).more


def test_repeats_go_after_the_conditions_and_the_five_are_counted_last():
    read = keywords.read("지난달 바다, 강아지, 달, 별, 해, 강아지, 바다 사진", NOW)
    assert read.words == ("바다", "강아지", "달", "별", "해") and read.plain == ("지난달 바다", "강아지", "달", "별", "해")
    assert not read.find(True, False).more and not read.find(False, False).more
    assert keywords.read("작년 회의, 회의, 여행 영상", NOW).words == ("회의", "여행")
    assert keywords.read("API, api, 회의", NOW).words == ("API", "회의")


@pytest.mark.parametrize("text, same", [("2026년 3월, 4월 사진", "2026년 3월 4월 사진"), ("2026년 3월, 4월", "2026년 3월 4월"), ("3월 3일, 4일 사진", "3월 3일 4일 사진"),
                                        ("작년 사진, 올해 영상", "작년 사진 올해 영상")])
def test_more_than_one_date_is_neither_divided_nor_narrowed_to_one(text, same):
    read = keywords.read(text, NOW)
    assert read.reading is None and read.find(False, False) == keywords.Find((), (), same, alone=True)


def test_dates_stay_together_beside_other_keywords():
    assert keywords.read("바다, 강아지, 2026년 3월, 4월 사진", NOW).words == ("바다", "강아지", "2026년 3월 4월 사진")
    assert keywords.read("3월 회의, 4월 소풍", NOW).words == ("3월 회의", "4월 소풍")            # 둘 다 찾을 말이 있다
    for text in ("3, 4월 사진", "2026년 3, 4월 사진"):
        assert keywords.read(text, NOW) == keywords.Asked()                                     # 4월로만 좁히지 않는다


@pytest.mark.parametrize("unit, end", [("가", ",나"), ("(", ", a"), ("“", ", a"), ("'", ", a"), ('"', ", a"), (" '가", ", a"), ("가,", "가"), ("3, ", "4월"), ("a/", ",b")])
def test_dividing_takes_time_in_proportion_to_the_length(unit, end):
    """3만 자도 입력을 멈추지 않는다. 시각은 컴퓨터마다 달라, 네 배 긴 글이 네 배쯤만 걸리는지 본다(제곱이면 열여섯 배다)."""
    def took(size: int) -> float:
        text, best = unit * (size // len(unit)) + end, float("inf")
        for _ in range(5):
            began = time.perf_counter()
            keywords.pieces(text)
            best = min(best, time.perf_counter() - began)
        return best

    assert took(30_000) < max(9 * took(7_500), 0.02)


def test_a_pasted_text_is_not_a_list():
    assert keywords.read("바다, " * 600, NOW).reading is None and keywords.read("바다, 강아지, " * 600, NOW).find(False, False) is None
    assert keywords.read("바다, " + "가" * 1900, NOW).find(False, False) is not None


def test_conditions_that_disagree_are_keywords():
    read = keywords.read("바다 사진, 산 영상", NOW)
    assert read.reading is None and read.words == ("바다 사진", "산 영상")
    assert keywords.read("할인, 코드", NOW).words == ("할인", "코드")           # 홀로 쓴 '코드'는 내용일 때가 많다


def test_turning_the_condition_off_leaves_the_words_as_written():
    read = keywords.read("지난달 바다, 강아지 사진", NOW)
    assert read.find(False, False) == keywords.Find(("지난달 바다", "강아지 사진"))
    assert read.find(False, True) == keywords.Find((), (), "지난달 바다 강아지 사진")


@pytest.mark.parametrize("text, undated, unkinded", [
    ("지난달 바다, 강아지 사진", ("지난달 바다", "강아지"), ("바다", "강아지 사진")),
    ("강아지, 지난달 바다 사진", ("강아지", "지난달 바다"), ("강아지", "바다 사진")),
    ("지난달 바다 사진, 강아지 사진", ("지난달 바다", "강아지"), ("바다 사진", "강아지 사진")),
    ("어제 받은 바다, 강아지 PDF", ("어제 받은 바다", "강아지"), ("바다", "강아지 PDF")),
    ("지난달 바다, 강아지 찍은 사진", ("지난달 바다", "강아지 찍은"), ("바다", "강아지 사진")),
    ("지난달 바다, 1,000원 사진 찾아줘", ("지난달 바다", "1,000원"), ("바다", "1,000원 사진")),
    ("작년 바다, 강아지, 영상", ("작년 바다", "강아지"), ("바다", "강아지")),
    # 조건만 적은 조각은 찾을 말이 아니다: 모두 껐을 때와 같다
    ("작년 영상, 바다, 강아지", ("바다", "강아지"), ("바다", "강아지")),
    ("작년, 영상, 바다, 강아지", ("바다", "강아지"), ("바다", "강아지")),
])
def test_leaving_out_the_date_or_the_kind_gives_its_word_back_to_the_keyword_it_was_written_in(text, undated, unkinded):
    """뺀 낱말은 그것을 쓴 키워드로 돌아간다. 남은 말은 늘 키워드를 이은 것이고, 나누기 전에 읽은 글이 남지 않는다."""
    read = keywords.read(text, NOW)
    heard = read.reading
    assert heard.rest == " ".join(read.words)
    for name, left, words in (("date", heard.undated, undated), ("kind", heard.unkinded, unkinded)):
        find = read.find(True, False, name)
        assert find == keywords.Find(read.plain, words) and left.rest == " ".join(words)
        assert keywords._MARK not in left.rest and (left.dated, left.kind is not None) == (name == "kind", name == "date")
        assert read.find(True, True, name) == read.find(True, True)                  # 한 문장이면 무엇을 빼도 쓴 글 그대로이고, 좁힌 것은 남은 말로 찾는다
    assert (heard.undated.label, heard.unkinded.label) == (heard.kind.label, heard.label.replace(f" · {heard.kind.label}", ""))


@pytest.mark.parametrize("text, same", [("작년 영상, 바다", "바다 작년 영상"), ("영상, 올해, 바다", "바다 올해 영상"), ("지난달 바다, 바다 사진", "지난달 바다 사진"), ("작년, 영상", "작년 영상"),
                                        ("2026년, 3월 사진, 바다", "바다 2026년 3월 사진")])
def test_one_thing_to_find_leaves_out_a_condition_as_without_commas(text, same):
    """Reading의 ==는 하나만 뺀 것을 견주지 않으므로 남은 말을 바로 본다."""
    read, plain = keywords.read(text, NOW).reading, when_what.read(same, NOW)
    assert (read.undated.rest, read.unkinded.rest) == (plain.undated.rest, plain.unkinded.rest)


def test_a_condition_read_otherwise_than_without_commas_keeps_no_old_words():
    """하나만 남았는데 쉼표를 빼고 읽으면 다른 조건이 되는 말: 나눠 읽은 조건을 쓰고, 하나만 뺀 것의 남은 말도 거기서 만든다."""
    read = keywords.read("작년 봄사진, 찍은", NOW)
    assert read.find(True, False).alone and when_what.read(read.sentence, NOW).by != read.reading.by
    assert (read.reading.rest, read.reading.undated.rest, read.reading.unkinded.rest) == ("찍은", "찍은 작년 봄", "찍은 사진")


def test_five_are_still_five_without_one_condition():
    read = keywords.read("지난달 하나, 둘째, 셋째, 넷째, 다섯째, 여섯째 사진", NOW)
    assert read.find(True, False, "date") == keywords.Find(read.plain[:5], ("지난달 하나", "둘째", "셋째", "넷째", "다섯째"), more=True)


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
