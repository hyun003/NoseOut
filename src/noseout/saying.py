"""받아쓴 문장이 검색어를 말했는지.

띄어쓰기는 받아쓰기가 정하므로 문장과 검색어의 띄어쓰기를 빼고 견주되, 검색어의 단어는 한 글자짜리("한", "2", "B")까지 모두 있어야 한다.
한 단어를 말한 것으로 보는 규칙은 하나다. 시작과 끝이 모두 맞아야 한다:
- 시작: 문장의 단어가 시작하는 곳이거나, 앞선 검색어 단어(와 조사) 바로 뒤다. "서울시청앞"의 "앞"은 "시청" 바로 뒤다.
- 끝: 문장의 단어가 끝나거나, 다음 검색어 단어가 바로 이어지거나, 남은 것이 그 단어에 붙을 수 있는 말이다. 두 글자 이상의 한글은 무엇이
  붙어도 되고("청구서를", "시작했습니다"), 한글 한 글자는 조사와 '-이다'만("한"과 "한국"), 숫자와 영문은 한글만("API를") 된다. 숫자에 붙은
  단위도 한 글자면 한글 한 글자와 같다("2차는").
- 숫자는 통째로 같아야 한다: "100"은 "1000", "100.5", "100만"이 아니고, "3:3"은 "3:30"이 아니다.
이렇게 통째로 말한 것 말고 뒤에 다른 말을 붙여 쓴 것("3시"와 "3시30분", "3층"과 "3층회의실", "API"와 "Apiary")도 찾되 그 아래에 둔다(Word.open).
단위가 달라지는 것("3시"와 "3시간")만 뺀다. 무엇을 말했는지는 그 문장만 보고 정한다: 다른 문장이 무엇을 말했는지에 따라 달라지지 않는다.
띄어 말한 곳을 지나가는 단어("커피주문"과 "커피 주문했습니다")는 띄어 쓴 조각의 끝으로 본다. 쉼표나 마침표는 지나가지 않는다."""

from __future__ import annotations

import functools
import re
from bisect import bisect_right
from collections.abc import Iterable
from dataclasses import dataclass, replace

import numpy as np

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
# 한 글자 단위로 시작하는 다른 단위: "3시"와 "3시간", "3분"과 "3분의 1". 여기 없는 것은 붙여 쓴 말로 보고 아래에 둔다
_OTHER_UNIT = re.compile(r"시간|시즌|차원|차선(?![거발정출])|개월|개년|개국|주년|분기(?!다)|분의\d|달러|인치|인분|단계|단지|세대|세기|세트|호선|등급|위안|군데")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")
# 낱말에 붙는 말. 문서의 단어 찾기(searcher.Searcher)도 이 목록을 쓴다
PARTICLES = tuple(("에게서 에게 에서 한테 으로 까지 부터 처럼 보다 만큼 이라도 라도 이나 이랑 랑 하고 마다 밖에 조차 마저 씩 쯤 뿐 "
                   "은 는 이 가 을 를 에 의 도 와 과 로 만 나").split())
DOUBLED = tuple(head + tail for heads, tails in (
    ("에서 에게 에 한테 으로 로 까지 부터 처럼 만", "는 은 도 만 의"), ("와 과 이랑 랑 하고 보다 에게서", "는 은 도 의"), ("만 까지 부터", "이 가 을 를"))
    for head in heads.split() for tail in tails.split() if head != tail)
# '-이다'의 꼴. 뒤에 무엇이 더 붙어도 되는 것("입니다", "였습니다")과, 더 붙으면 다른 낱말이 될 수 있는 것("이야기", "이면지")
OPEN_COPULA = tuple("입니 이었 였 이라 이고 이지 이죠 이네 인데 인가 일까".split())
COPULA = tuple("이다 이에요 이예요 이요 예요 에요 이야 야 이니 이니까 이면 이며".split())
_PARTICLES = re.compile("|".join((*DOUBLED, *PARTICLES)))
_ENDING = re.compile(rf"{_PARTICLES.pattern}|(?:{'|'.join((*OPEN_COPULA, *COPULA))}).*")


@dataclass(frozen=True)
class Word:
    """검색어의 단어. `forms`: 이 가운데 하나를 말하면 된다. `open`: 뒤에 다른 말을 붙여 쓴 것도 찾는다(통째로 말한 것보다 아래).
    `counts`: 말해야 하는 단어. 찾는 데 쓰지 않는 단어("이", "대한")는 세지 않지만, 앞뒤가 붙어 있을 때("이침략은") 잇는 데는 쓴다.
    `article`: "plan a review"의 "a". 관사인지 이름인지 알 수 없어, 그대로 말한 문장이 하나라도 있을 때만 센다. "토요일에 만나는 곳"의 "곳"도 그렇다(_MODIFIES):
    찾는 것이 무엇인지 말할 뿐이고 녹음에서는 "인천공항에서"처럼 다른 말로 나온다."""
    forms: tuple[str, ...]
    open: bool = False
    counts: bool = True
    article: bool = False
    bare: str = ""          # "고양이"의 "고양": 조사를 뗀 것이 맞는지 알 수 없다. 홀로 쓰였거나 조사만 붙었을 때만 말한 것으로 본다


def _forms(word: Word) -> tuple[str, ...]:
    return (*word.forms, word.bare) if word.bare else word.forms


# 검색어 맨 끝에서 무엇을 묻는지만 말하는 것. 다른 단어가 둘 이상이고, 바로 앞말이 꾸미는 꼴("만나는 곳", "맡긴 날")일 때만 그렇게 본다
ASKED = frozenset({"곳", "때", "날"})
# 꾸미는 꼴로 끝나는가. "톱 날", "생일 때"처럼 이름이 앞에 오면 '날'과 '때'도 찾는 말이다. "칼"과 "갈", "기린"과 "내린"은 글자만으로 가를 수 없어,
# 이름에 거의 없는 끝("는", "된")만 그대로 믿고 나머지는 흔한 것을 적는다. 여기 없는 것은 그 말까지 찾는다
_MODIFIES = re.compile(r"""
      .+(?:는|던|된|될|긴|낸|낼|힌|뀐|쁜|쁠) | 된|될|긴|던
    | .*(?<!가)(?<!마)(?<!노)(?<!고)(?<!^)(?:은|을)
    | .+(?<!북)(?<!남)(?<!대)(?<!기)(?<!제)(?<!권)(?<!무)(?<!상)(?<!시)(?<!극)(?<!원)(?<!소)(?<!신)한 | .*(?<!역)(?<!분)(?<!관)할
    | .+(?<!장)(?<!재)(?<!가)(?<!피)(?<!고)(?<!비)(?<!수)(?<!도)난 | .*(?:만|끝|떠|어|타)날
    | (?:.*[해어아여려겨워와가나녀라져러쳐내놔])?(?:간|온|본|준|둔|갈|올|볼) | (?:.*[해어려겨워와내])(?:줄|둘)
    | (?:.*[어라해려겨여워아])(?:진|질)
    | .*(?:열|걸|내|버|기다|(?<!바이)올|빌|들|달|돌|실|알|흘|잘|눌|풀|밀|팔|물|말|어|때|가|부)린 | .*(?:열|걸|내|버|기다|올|빌|달|돌|실|알|풀|어)릴
    | .*(?:맡|숨|남|옮|넘|즐|생|벗)길 | .*(?:모|보|놓|쌓|쓰|붙|줄)[인일]
    | .*(?:세|배|태|치|키|채|지|비|싸|까|추|더|두|매|벼|거|러|로|려|쉬|아|다|마)운 | .*(?:세|배|태|치|키|채|까|추|더|두|매|벼|무거|러|로|려|쉬)울 | .*(?:마|다|고|지|미|훔|마주|겹)친 | .*(?:마|다|고|훔|마주)칠 | .*(?:시|지)[킨킬]
    | .*(?:만|잠|힘|모여|물)[든들] | .*(?:멈|맞|감|갖)[춘출] | .*(?:빠|다|푸|이|오|부|고|누|흐|바|자|들)른 | .*[이그저]런 | 어떤|모든|머물
    | .*(?:아|고|슬|나)[픈플] | .*(?:계|하|가|오|되|주)[신실] | (?:비)?싼 | 산|탄|탈|판|쓴|쓸|살|쉴|놀|큰|클|먼
""", re.VERBOSE)


def query_words(text: str, stopwords: set[str], strip_particle, noun_endings: frozenset[str] = frozenset(),
                prefix_last: bool = False) -> list[Word]:
    """검색어의 단어. 숫자나 영문 한 글자도 뺀 것 없이 센다. `noun_endings`: 조사가 아니라 낱말의 끝 글자일 수도 있는 조사.
    `prefix_last`: 마지막 단어는 아직 입력하는 중일 수 있다."""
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
        # 숫자와 단위("3시에"), 영문("API가") 뒤의 것은 조사가 맞다
        doubted = len(word) - len(stem) == 1 and word[-1] in noun_endings and search_text.inflects(stem[-1]) and not _COUNTED.search(stem)
        bare = stem if doubted else ""
        time = _TIME.fullmatch(stem)
        spoken = f"{int(time[1])}시{int(time[2])}분" if time and int(time[2]) else ""        # "3:30"은 "3시 30분"이라고도 쓴다
        entry = Word(tuple(dict.fromkeys(form for form in (word if bare else stem, short, spoken) if form)), counts=stem not in stopwords or name,
                     article=word == "a" and not name, bare=bare)
        if not entry.counts or entry not in out:
            out.append(entry)
    if sum(word.counts for word in out) > 2 and pieces[-1].group() in ASKED and out[-1].forms[0] in ASKED \
            and _MODIFIES.fullmatch(pieces[-2].group()):
        out[-1] = replace(out[-1], counts=False, article=True)
    needed = [word.forms[0] for word in out if word.counts]
    if not needed or len(needed) == 1 and len(needed[0]) == 1 and not search_text.inflects(needed[0]):
        return []                 # "3"이나 "B"만으로는 무엇을 찾는지 알 수 없다

    def opens(number: int, word: str) -> bool:
        """단위가 붙은 수("3층건물")와 세 글자 이상의 영문과 숫자("100km"). 두 글자 이상의 한글은 그러지 않아도 뒤에 무엇이든 붙는다."""
        least = 2 if prefix_last and number == len(out) - 1 else 3
        return _COUNTED.search(word) is not None or not search_text.inflects(word[-1]) and len(word) >= least

    return [replace(word, open=word.counts and opens(number, word.forms[0])) for number, word in enumerate(out)]


def said(text: str, words: list[Word], whole: bool = False) -> set[int]:
    """문장이 말한 검색어 단어의 번호. 세지 않는 단어는 넣지 않는다. `whole`: 붙여 쓴 것은 빼고 통째로 말한 것만."""
    line, starts = _joined(text)
    spots = []                    # (시작, 끝, 단어 번호)
    bare = set()                  # 그 가운데 조사를 뗀 꼴로 찾은 것
    for number, word in enumerate(words):
        for form in _forms(word):
            at = line.find(form)
            while at >= 0:
                if _whole(line, starts, at, at + len(form)):
                    spots.append((at, at + len(form), number))
                    if form == word.bare:
                        bare.add(spots[-1])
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
        if _ends(line, starts, spot[0], spot[1], words[spot[2]].open and not whole, spot in bare) or any(follows(spot, other) for other in done):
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


def _ends(line: str, starts: list[int], begin: int, end: int, open_: bool, bare: bool = False) -> bool:
    if end == len(line) or end in starts or line[end] == "|":
        return True
    number = _NUMBER.search(line, begin, end)
    if number and _MORE.match(line, end):
        return False
    if number or not search_text.inflects(line[end - 1]):
        return open_ or search_text.inflects(line[end]) and not line[end].isdigit()
    counted = _COUNTED.search(line, begin, end)
    if counted and _OTHER_UNIT.match(line, end - 1):
        return False
    after = bisect_right(starts, end)
    piece = end - max(begin, starts[after - 1])          # 마지막으로 띄어 쓴 조각의 길이
    if (piece >= 2 and not counted or counted and open_) and not bare:
        return True
    stop = starts[after] if after < len(starts) else len(line)
    if counted and (about := _ABOUT.match(line, end, stop)):
        end = about.end()
    left = line[end:stop].split("|")[0]
    return not left or _ENDING.fullmatch(left) is not None


# 문장이 많을 때: 한 단어가 나온 자리를 한 번에 찾아, 규칙을 하나씩 볼 문장을 줄인다

_SPACE, _MARK, _LETTER, _DIGIT, _KOREAN = range(5)      # 글자의 종류. _SPACE는 버리는 것, _KOREAN은 조사가 붙는 문자
_INSIDE, _START, _DOUBT, _BREAK = range(4)              # 글자의 자리. _DOUBT: 단어의 시작이거나, 앞의 수에 이어진 수다


@functools.cache
def _kinds() -> np.ndarray:
    def kind(ch: str) -> int:
        if ch in " \t\r-":
            return _SPACE
        if not _WORD.fullmatch(ch):
            return _LETTER if 0xD800 <= ord(ch) < 0xE000 else _MARK       # 두 칸짜리 글자의 반쪽
        return _DIGIT if ch.isdigit() else _KOREAN if search_text.inflects(ch) else _LETTER

    return np.array([kind(chr(code)) for code in range(0x10000)], np.uint8)


def _units(text: str) -> np.ndarray:
    return np.frombuffer(text.encode("utf-16-le", "surrogatepass"), np.uint16)


_SCALES = _units("십백천만억조")
_DOTS = _units(".:")
_UNIT_SECONDS = _units("".join(unit[1] for unit in _OTHER_UNIT.pattern.split("|")))      # 다른 단위의 둘째 글자. 모두 두 글자로 시작한다
_PICTURES = re.compile("[^\\w\0-\uffff]")      # 두 칸짜리 가운데 글자가 아닌 것(그림 문자)


class Lines:
    """문장들의 글을 띄어쓰기 없이 하나로 이은 배열. 글자마다 단어의 어느 자리인지도 둔다 (글자마다 3바이트)."""

    def __init__(self, parts: Iterable[list[str]]):
        """`parts`: 문장을 몇천 개씩 나눈 것. 한꺼번에 읽지 않아도 된다."""
        units, marks = [np.zeros(0, np.uint16)], [np.zeros(0, np.uint8)]
        for bodies in parts:
            text = "\n".join([*bodies, ""])
            if text.count("\n") != len(bodies):
                text = "\n".join([*(body.replace("\n", " ") for body in bodies), ""])
            text = text.lower()
            line = _units(text)
            if len(line) != len(text):
                line = _units(_PICTURES.sub("·", text))
            kind = _kinds()[line]
            digit = kind == _DIGIT
            within = np.flatnonzero(digit[:-2] & digit[2:]) + 1
            kind[within[np.isin(line[within], _DOTS)]] = _LETTER       # "2.1"과 "3:30"은 한 단어다
            kind[within[line[within] == ord(",")]] = _SPACE            # "13,000"
            start = (kind >= _LETTER) & (np.concatenate([[_MARK], kind[:-1]]) < _LETTER)
            kept = kind != _SPACE
            line, kind, start = line[kept], kind[kept], start[kept]
            mark = np.where(kind == _MARK, _BREAK, np.where(start, _START, _INSIDE)).astype(np.uint8)
            before = np.concatenate([[_MARK], kind[:-1]])
            mark[1:][start[1:] & (kind[1:] == _DIGIT) & ((before[1:] == _DIGIT) | np.isin(line[:-1], _SCALES))] = _DOUBT
            units.append(line)
            marks.append(mark)
        self.units, self.marks = np.concatenate(units), np.concatenate(marks)
        self.stops = np.flatnonzero(self.units == 10).astype(np.int32)        # 문장마다 끝에 둔 줄바꿈

    def look(self, words: list[Word], whole: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """(말했을 수도 있는 문장, 확실히 말한 문장). 단어마다 한 줄, 문장마다 한 칸. 앞의 것에만 든 문장은 said로 보아야 한다."""
        maybe, sure = np.zeros((2, len(words), len(self.stops)), bool)
        said = np.zeros(0, np.int64)         # 앞선 단어를 확실히 말한 자리의 끝
        for number, word in enumerate(words):
            if word.counts or word.article:
                lasts = _units("".join(form[-1] for other in words[:number] for form in _forms(other)))
                firsts = _units("".join(form[0] for other in words[number + 1:] for form in _forms(other)))
                ends = [said]
                for form in _forms(word):
                    at, certain = self._spots(form, word.open and not whole, lasts, firsts, said, form == word.bare)
                    rows = np.searchsorted(self.stops, at)
                    maybe[number, rows] = True
                    sure[number, rows[certain]] = True
                    ends.append(at[certain] + len(_units(form)))
                said = np.concatenate(ends)
        return maybe, sure

    def _spots(self, form: str, open_: bool, lasts: np.ndarray, firsts: np.ndarray, said: np.ndarray,
               bare: bool = False) -> tuple[np.ndarray, np.ndarray]:
        """이 꼴을 말했을 수 있는 자리들과 그 가운데 확실한 것. `lasts`, `firsts`: 앞선 단어들의 끝 글자와 뒤에 올 단어들의 첫 글자."""
        kinds, wanted = _kinds(), _units(form)
        at = np.flatnonzero(self.units == wanted[0])
        for step, unit in enumerate(wanted[1:], 1):           # 글은 줄바꿈으로 끝나므로 넘어가지 않는다
            at = at[self.units[at + step] == unit]
            if unit in _DOTS:
                at = at[self.marks[at + step] == _INSIDE]     # "2. 1"이 아니라 "2.1"
        # 시작: 단어의 처음이 아니면 앞선 단어나 그 조사 바로 뒤여야 한다
        before = self.units[at - 1]
        at = at[(self.marks[at] != _INSIDE) | (len(lasts) > 0) & ((kinds[before] == _KOREAN) | np.isin(before, lasts))]
        # 끝: 영문과 숫자, 단위 뒤에 다른 영문이나 숫자가 이어지면 다음 단어의 처음이어야 한다
        korean, counted = kinds[wanted[-1]] == _KOREAN, _COUNTED.search(form) is not None
        if (counted or not korean) and not open_:
            after = self.units[at + len(wanted)]
            at = at[(self.marks[at + len(wanted)] != _INSIDE) | (kinds[after] == _KOREAN) | np.isin(after, firsts)]
        after, mark = self.units[at + len(wanted)], self.marks[at + len(wanted)]
        # 확실한 것: 단어의 처음이나 확실히 말한 앞 단어 바로 뒤에서 시작해, 조사인지 따져 볼 것 없이 끝난다
        certain = self.marks[at] == _START
        if len(said):
            certain |= np.isin(at, said) & ~((kinds[wanted[0]] == _DIGIT) & (kinds[self.units[at - 1]] == _DIGIT))
        first, last = np.zeros((2, len(at)), np.int64)        # 처음과 마지막으로 띄어 말한 곳
        for step in range(1, len(wanted)):
            spaced = self.marks[at + step] == _START
            certain &= spaced | (self.marks[at + step] == _INSIDE)
            first[spaced & (first == 0)] = last[spaced] = step
        certain &= (first == 0) | (kinds[wanted[0]] == _KOREAN) & ((first > 1) | (form[0] not in _POINTING))
        ends = (mark == _START) | (mark == _BREAK)
        if _NUMBER.search(form):
            ends |= (kinds[after] == _KOREAN) & ~np.isin(after, _SCALES)
        elif not korean:
            ends |= (kinds[after] == _KOREAN) | open_
        elif counted:
            ends |= open_ & ~np.isin(after, _UNIT_SECONDS)
        elif not bare:
            ends |= len(wanted) - last >= 2
        return at, certain & ends
