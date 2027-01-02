"""시험에서 쓰는 발췌. 색인은 찾은 단어를 눈에 보이지 않는 글자로 감싼다: 시험에는 «»로 적고 여기서 바꾼다."""

from noseout.search_text import CLOSE, OPEN


def told(text: str) -> str:
    return text.replace("«", OPEN).replace("»", CLOSE)


def seen(excerpt: str | None) -> str | None:
    return excerpt and excerpt.replace(OPEN, "«").replace(CLOSE, "»")
