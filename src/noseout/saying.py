"""받아쓴 문장이 검색어를 말했는지.

띄어쓰기는 받아쓰기가 정하므로 문장과 검색어의 띄어쓰기를 빼고 견주되, 검색어의 단어는 한 글자짜리("한", "2", "B")까지 모두 있어야 한다.
한 단어를 말한 것으로 보는 규칙은 하나다. 시작과 끝이 모두 맞아야 한다:
- 시작: 문장의 단어가 시작하는 곳이거나, 앞선 검색어 단어(와 조사) 바로 뒤다. "서울시청앞"의 "앞"은 "시청" 바로 뒤다.
- 끝: 문장의 단어가 끝나거나, 다음 검색어 단어가 바로 이어지거나, 남은 것이 그 단어에 붙을 수 있는 말이다. 두 글자 이상의 한글은 무엇이
  붙어도 되고("청구서를", "시작했습니다"), 한글 한 글자는 조사와 '-이다'만("한"과 "한국"), 숫자와 영문은 한글만("API를"과 "Apiary")
  된다. 숫자에 붙은 단위도 한 글자면 한글 한 글자와 같다("2차는"과 "2차원", "5개를"과 "5개월").
- 숫자는 통째로 같아야 한다: "100"은 "1000", "100.5", "100만"이 아니고, "3:3"은 "3:30"이 아니다.
띄어 말한 곳을 지나가는 단어("커피주문"과 "커피 주문했습니다")는 띄어 쓴 조각의 끝으로 본다. 쉼표나 마침표는 지나가지 않는다."""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass

from . import search_text

_LETTERS = r"(?:[^\W_]|[\u0300-\u036f\u0900-\u0963\u0966-\u0dff]|(?<=\d)[.:](?=\d))+"      # "2.1"과 "3:30"은 한 단어다
_WORD = re.compile(_LETTERS)
_SCALE = "[십백천만억조]"
# 한 수를 나눠 쓴 것: "13,000", "1만 2천"
_SPLIT = re.compile(rf"(?<=\d),(?=\d{{3}}(?!\d))|(?<=[\d십백천만억조]{_SCALE}) +(?=\d[\d.,]*(?:{_SCALE}|원))")
_NUMBER = re.compile(rf"\d{_SCALE}*\Z")
_MORE = re.compile(rf"[\d.:]|{_SCALE}(?!각|큼)")      # 숫자 뒤에 오면 다른 수가 되는 것. "2조각"과 "3만큼"은 아니다
_COUNTED = re.compile(rf"\d{_SCALE}*[가-힣]\Z")
_ABOUT = re.compile("짜리|어치|정도|가량|경|동안|이상|이하|미만|(?<!시)간|(?<!번)째")      # 단위 뒤에 붙어도 같은 수: "3일간", "100원짜리"
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
_PARTICLE = ("에게서|에게|에서|한테|으로|까지|부터|처럼|보다|만큼|이라도|라도|이나|이랑|랑|하고|마다|밖에|조차|마저|씩|쯤|뿐|"
             "은|는|이|가|을|를|에|의|도|와|과|로|만|나")
_PARTICLES = re.compile(rf"(?:{_PARTICLE})|(?:에서|에게|에|한테|으로|로|까지|부터|처럼|만)(?:는|은|도|만|의)")
_ENDING = re.compile(rf"{_PARTICLES.pattern}|(?:이다|입니|이에요|이예요|이요|예요|에요|이었|였|이야|야|이고|이지|이죠|이라|이니|이면|이네|인데|인가|일까).*")
_CLOSE = str.maketrans("", "", " \t\r\n-,")


@dataclass(frozen=True)
class Word:
    """검색어의 단어. `forms`: 이 가운데 하나를 말하면 된다. `open`: 영문과 단위가 붙은 수도 더 긴 단어의 앞부분이면 된다.
    `counts`: 말해야 하는 단어. 찾는 데 쓰지 않는 단어("이", "대한")는 세지 않지만, 앞뒤가 붙어 있을 때("이침략은") 잇는 데는 쓴다.
    `article`: "plan a review"의 "a". 관사인지 이름인지 알 수 없어, 그대로 말한 문장이 하나라도 있을 때만 센다."""
    forms: tuple[str, ...]
    open: bool = False
    counts: bool = True
    article: bool = False

    @property
    def extends(self) -> bool:
        """더 긴 단어의 앞부분일 수 있다(`open`이 뜻이 있다): 영문, 숫자("100km"), 단위가 붙은 수("3층건물")."""
        return not search_text.inflects(self.forms[0][-1]) or _COUNTED.search(self.forms[0]) is not None


def squeezed(text: str) -> str:
    """문장을 빨리 거르는 데 쓴다: 말한 단어는 띄어쓰기를 뺀 글에 반드시 들어 있다."""
    return text.lower().translate(_CLOSE)


def query_words(text: str, stopwords: set[str], strip_particle) -> list[Word]:
    """검색어의 단어. 숫자나 영문 한 글자도 뺀 것 없이 센다."""
    text = _SPLIT.sub("", search_text.normalized(text))
    korean, out, before, pieces = search_text.inflects(text), [], "", list(_WORD.finditer(text))
    for found in pieces:
        word = found.group().lower()
        # "A team", "vitamin a", "A 그룹": 영어 문장의 관사가 아니면 이름의 일부다
        name = word == "a" and (korean or found.group() == "A" or found is pieces[-1])
        stem = word if word[-1] in "도만" and word[-2:-1].isdigit() else strip_particle(word)       # "3만", "20도"
        # 조사를 떼고 한 글자가 남는 것은 "회의"와 "잔을"을 가를 수 없어 둘 다 본다. 숫자나 한 글자 단어 뒤("한 잔을")와 "B를"에서만이다
        short = word[:-1] if len(word) == 2 and _PARTICLES.fullmatch(word[-1]) and word[-1] not in "도만" else ""
        if short and not (len(before) == 1 or before.isdigit() or not search_text.inflects(short)):
            short = ""
        before = word
        time = _TIME.fullmatch(stem)
        spoken = f"{int(time[1])}시{int(time[2])}분" if time and int(time[2]) else ""        # "3:30"은 "3시 30분"이라고도 쓴다
        entry = Word(tuple(dict.fromkeys(form for form in (stem, short, spoken) if form)), counts=stem not in stopwords or name,
                     article=word == "a" and not name)
        if not entry.counts or entry not in out:
            out.append(entry)
    needed = [word.forms[0] for word in out if word.counts]
    if not needed or len(needed) == 1 and len(needed[0]) == 1 and not search_text.inflects(needed[0]):
        return []                 # "3"이나 "B"만으로는 무엇을 찾는지 알 수 없다
    return out


def said(text: str, words: list[Word]) -> set[int]:
    """문장이 말한 검색어 단어의 번호. 세지 않는 단어는 넣지 않는다."""
    line, starts = _joined(text)
    spots = []                    # (시작, 끝, 단어 번호)
    for number, word in enumerate(words):
        for form in word.forms:
            at = line.find(form)
            while at >= 0:
                if _whole(line, starts, at, at + len(form)):
                    spots.append((at, at + len(form), number))
                at = line.find(form, at + 1)
    if not spots:
        return set()
    spots.sort()

    def follows(first: tuple[int, int, int], second: tuple[int, int, int]) -> bool:
        """검색어에서 뒤에 오는 단어가 첫 단어(와 조사)에 바로 붙어 있는지. 숫자끼리는 붙이면 다른 수가 된다."""
        if first[1] > second[0] or first[2] >= second[2] or line[second[0] - 1].isdigit() and line[second[0]].isdigit():
            return False
        between = line[first[1]:second[0]]
        return not between or _PARTICLES.fullmatch(between) is not None \
            and not (_NUMBER.search(line, first[0], first[1]) and _MORE.match(between))       # "100만 원"의 "만"은 조사가 아니다

    begun = []
    for spot in spots:
        if spot[0] in starts or any(follows(other, spot) for other in begun):
            begun.append(spot)
    done: list[tuple[int, int, int]] = []
    for spot in reversed(begun):
        if _ends(line, starts, spot[0], spot[1], words[spot[2]].open) or any(follows(spot, other) for other in done):
            done.append(spot)
    # 이어진 단어의 뒤가 틀렸으면 앞도 거기서 끝난 것이 아니고, 앞이 틀렸으면 뒤도 시작이 없다
    kept: list[tuple[int, int, int]] = []
    for spot in reversed(done):
        if spot[0] in starts or any(follows(other, spot) for other in kept):
            kept.append(spot)
    return {number for _, _, number in kept if words[number].counts or words[number].article}


def _joined(text: str) -> tuple[str, list[int]]:
    """(띄어쓰기를 뺀 글, 단어가 시작하는 자리들). 쉼표나 마침표가 있던 자리에는 '|'를 둔다."""
    text = _SPLIT.sub("", text.lower())
    parts, starts, size, end = [], [], 0, 0
    for found in _WORD.finditer(text):
        if parts and text[end:found.start()].strip(" \t\r\n-"):
            parts.append("|")
            size += 1
        starts.append(size)
        parts.append(found.group())
        size += len(found.group())
        end = found.end()
    return "".join(parts), starts


def _whole(line: str, starts: list[int], begin: int, end: int) -> bool:
    """띄어 말한 곳을 지나가는 것 가운데 다른 말인 것을 거른다: "20"과 "2 0", "이사회"와 "이 사회"."""
    inner = [at for at in starts if begin < at < end]
    if any(line[at - 1].isdigit() and line[at].isdigit() for at in inner):
        return False
    return not inner or line[begin:inner[0]] not in _POINTING


_POINTING = frozenset("이 그 저 것 a the in on at to of".split())


def _ends(line: str, starts: list[int], begin: int, end: int, open_: bool) -> bool:
    if end == len(line) or end in starts or line[end] == "|":
        return True
    number = _NUMBER.search(line, begin, end)
    if number and _MORE.match(line, end):
        return False
    if number or not search_text.inflects(line[end - 1]):
        return open_ or search_text.inflects(line[end])
    after = bisect_right(starts, end)
    piece = end - max(begin, starts[after - 1])          # 마지막으로 띄어 쓴 조각의 길이
    counted = _COUNTED.search(line, begin, end)
    if piece >= 2 and not counted or counted and open_:
        return True
    stop = starts[after] if after < len(starts) else len(line)
    if counted and (about := _ABOUT.match(line, end, stop)):
        end = about.end()
    left = line[end:stop].split("|")[0]
    return not left or _ENDING.fullmatch(left) is not None
