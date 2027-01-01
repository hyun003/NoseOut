"""입력한 그대로의 낱말을 먼저 찾는다: "고양이"는 "고양시"가 아니다 (모델 없이)."""

import numpy as np
import pytest

from noseout import saying, searcher
from noseout.app import search_words
from noseout.searcher import STOPWORDS, Searcher, strip_particle
from noseout.store import DIM, IndexStore

CITY = "고양시 일산동구의 올해 예산을 정리한 문서"


def find(tmp_path, texts: dict[str, str], query: str) -> list[str]:
    """단어로만 찾은 파일들을 점수 순으로."""
    with IndexStore(tmp_path / "index.sqlite") as store:
        for number, (name, text) in enumerate(texts.items()):
            file = store.upsert_file(rf"C:\t\{name}.txt", "doc", 1, 1.0, number, 1)
            store.add_segment(file, kind="chunk", modality="text", loc=1, text=text, vector=np.ones(DIM, np.float32) / DIM ** 0.5)
            store.finish(file, "done")
        store.commit()
        return [hit.path.split("\\")[-1].removesuffix(".txt") for hit in Searcher(store).search(query, None)]


@pytest.mark.parametrize("typed, other", [("고양이", CITY), ("어린이", "어린순을 데쳐 무치는 방법"), ("모래놀이", "모래놀음에 지나지 않는 일"),
                                          ("실내온도", "실내온실 만드는 비용"), ("학교제도", "학교제복 맞추는 곳")])
def test_a_noun_that_ends_like_a_particle_does_not_find_other_words(tmp_path, typed, other):
    assert find(tmp_path, {"다른 말": other, "맞는 말": f"{typed} 그림을 모았다"}, typed) == ["맞는 말"]
    (tmp_path / "2").mkdir()
    assert find(tmp_path / "2", {"다른 말": other}, typed) == []


def test_the_word_as_typed_comes_before_the_word_without_the_particle(tmp_path):
    texts = {"도시": "고양 시내버스 시간표. 고양은 넓다. 고양의 역사", "동물": "집에서 기르는 고양이 사진"}
    assert find(tmp_path, texts, "고양이") == ["동물", "도시"]
    with_proof = {**texts, "동물2": "고양이가 잔다"}
    (tmp_path / "2").mkdir()
    assert set(find(tmp_path / "2", with_proof, "고양이")) == {"동물", "동물2"}       # "고양이가"가 있으니 조사가 아니다


@pytest.mark.parametrize("query", ["계약서를", "계약서", "계약서는", "계약서에서", "계약서의", "계약서가", "계약서에", "계약서로", "계약서와", "계약서도", "계약서만"])
def test_a_real_particle_is_still_removed(tmp_path, query):
    assert find(tmp_path, {"가": "계약서", "나": "계약서를 확인", "다": "계약서는 두 부", "라": "아무 상관 없는 글"}, query).count("라") == 0
    (tmp_path / "2").mkdir()
    assert len(find(tmp_path / "2", {"가": "계약서", "나": "계약서를 확인", "다": "계약서는 두 부"}, query)) == 3


@pytest.mark.parametrize("typed, body", [
    ("계약서만", "임대 계약서입니다"), ("계약서의", "이 계약서에는 도장이 없다"), ("계약서에", "계약서에는 도장이 없다"), ("엄마와", "엄마랑 시장에 갔다"),
    ("계약이", "내년 계약입니다"), ("계약이", "내년 계약이었습니다"), ("부산에", "부산에서도 보인다"), ("엄마가", "엄마하고 통화했다"), ("회의록만", "지난 회의록이라서"),
    ("서울로", "서울까지만 간다"), ("계약서의", "두 번째 계약서였다"), ("계약서와", "계약서인데 날짜가 없다")])
def test_what_the_word_ends_with_does_not_matter(tmp_path, typed, body):
    """조사나 '-이다'가 붙은 것은 같은 낱말이다: 조사를 안 뗀 꼴이 든 글 다음에 바로 나온다."""
    assert find(tmp_path, {"가": body, "나": "아무 상관 없는 글"}, typed) == ["가"]


@pytest.mark.parametrize("typed, body", [("서울의", "서울이야기 모음"), ("계약서의", "계약서이면지"), ("고양이", CITY), ("고양이", "고양시에서는 안 된다"), ("고양이", "고양시입니다")])
def test_another_word_is_not_taken_for_an_ending(tmp_path, typed, body):
    assert find(tmp_path, {"가": body}, typed) == []


@pytest.mark.parametrize("word", ["놀이", "나이", "회의", "강의", "주의", "제도", "지도", "온도"])
def test_two_letter_words_are_kept_whole(tmp_path, word):
    assert searcher.terms(word) == [word]
    assert find(tmp_path, {"가": f"{word}에 대한 글", "나": f"{word[0]} 한 글자"}, word) == ["가"]


def test_words_around_a_doubtful_one_count_as_before(tmp_path):
    texts = {"맞음": "회의에서 정한 서울시 예산", "반": "서울에서 먹은 점심", "밖": "부산 여행"}
    assert find(tmp_path, texts, "서울의 회의에서")[0] == "맞음"


def said(line: str, query: str) -> bool:
    words = saying.query_words(query, STOPWORDS, strip_particle, searcher.NOUN_ENDINGS)
    return saying.said(line, words) == {i for i, word in enumerate(words) if word.counts}


def test_spoken_words_follow_the_same_rule():
    assert said("어제 고양이가 밥을 먹었다", "고양이") and said("고양이", "고양이")
    assert not said("고양시청으로 가 주세요", "고양이")
    assert said("계약은 내일 합니다", "계약이") and said("계약에 대해", "계약이")
    assert said("청구서를 보냈다", "청구서는")


def test_both_forms_are_marked():
    assert search_words("고양이 사진") == ["고양이", "고양"]
    assert search_words("계약서를 찾아줘") == ["계약서"]
