"""쉼표로 나눈 검색어: "바다, 강아지, 생일 케이크" → 세 가지를 따로 찾는다.

쉼표가 늘 여러 가지를 뜻하지는 않는다. 나누지 않아야 할 것을 나누면 찾던 것이 사라지므로 이럴 때는 통째로 한 가지다:
- 숫자 사이에 붙여 쓴 쉼표: "1,000원", "3,4월". 띄어 써도 뒤의 단위를 함께 쓰는 것("3, 4월", "1, 2학기", "작년 3, 4월", "2025, 2026년")은 같다.
  "2025, 2026"은 나눈다.
- 괄호나 따옴표 안의 쉼표: "foo(a, b)", "도쿄(신주쿠, 시부야) 여행", "'개, 새'". 짝이 맞을 때만이고, 낱말 속의 '("don't")는 따옴표가 아니다.
- 경로와 주소, 코드에 쓰는 기호가 있는 말: "C:\\자료, 사진\\a", "{a, b}", "x = 1, y = 2". "code:"로 찾는 것도 같다.
- 확장자로 끝나는 말: "회의, 최종.csv"는 파일 이름 하나다. 앞의 것도 확장자로 끝나면("a.csv, b.csv") 파일 여러 개다.
이름으로 찾기에는 나누지 않은 글을 그대로 쓰므로(app.SearchWindow), 이름에 쉼표가 든 파일은 언제나 전처럼 이름으로 찾아진다.

날짜와 종류("작년 영상, 바다")는 키워드가 아니라 모든 키워드에 걸리는 조건이다. 무엇이 날짜와 종류인지는 when_what.py가 정한다. 차례는 늘 같다:
나눈다 → 조각마다 조건을 뗀다(다시 나누지 않는다) → 같은 것을 버린다 → 다섯을 센다.
- 날짜가 둘 이상이면("2026년 3월, 4월 사진") 하나로만 좁히지 않는다. 날짜만 적은 조각은 옆의 날짜와 나누지도 않는다.
- 한 가지만 남으면 쉼표 없이 친 것과 똑같이 찾는다: "올해 영상, 바다"는 "바다 올해 영상"이고 "바다,"는 "바다"다."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime

from . import code as code_files
from . import rules, search_text, when_what

MOST = 5                        # 한 번에 찾는 가짓수
LONGEST = 2000                  # 글자. 이보다 긴 글은 적은 목록이 아니라 붙여 넣은 글이다: 나누지 않고 전처럼 통째로 찾는다
COMMAS = ",，、､"
_COMMA = re.compile(f"[{COMMAS}]")
# 전각 글자는 반각으로 보고 짝과 쉼표를 찾는다. 글자마다 하나로 바꾸므로 자리는 그대로다
_NARROW = {wide: wide - 0xFEE0 for wide in range(0xFF01, 0xFF5F)} | {0x3000: " ", ord("､"): "、"}
_PAIRS = {"(": ")", "[": "]", "「": "」", "『": "』", "“": "”", "‘": "’", "《": "》", "〈": "〉", "【": "】", "〔": "〕", "«": "»"}
_OPENED = {closing: opening for opening, closing in _PAIRS.items()}
_CODE = re.compile(r"[\\;{}=<>`|]|://|(?<!\S)[A-Za-z]:/|(?<!\S)(?:~|\.{1,2})?/|[^\W\d]/[^\W\d]+/|\w\(\)")
_EXTENSION = re.compile(r"\S\.([A-Za-z0-9]{1,8})$")
_KNOWN = (frozenset(rules.IMAGE_EXTENSIONS) | frozenset(rules.VIDEO_EXTENSIONS) | frozenset(rules.AUDIO_EXTENSIONS) | frozenset(rules.DOC_EXTENSIONS)
          | frozenset(rules.HANGUL_EXTENSIONS) | frozenset(rules.CODE_SOURCE_EXTENSIONS) | {"7z"})
# 홀로 쓰면 종류가 아니라 내용을 찾는 말일 때가 많다: "할인, 코드", "벽난로, 그림"
_CONTENT = frozenset({"코드", "발표자료", "그림"})
_SMALL = re.compile(r"\s*\d{1,2}\s*")                   # "3, 4월"의 앞
_UNIT = re.compile(r"\s*\d+[^\W\d_]")                   # 그 뒤
_LAST = re.compile(r"(?<!\S)(\d{1,2}|\d{4})\s*$")       # "작년 3, 4월", "사진 2025, 2026년"의 앞
_TIME = re.compile(r"\s*\d{1,4}\s*(년|월|일|분기|학기)")
_UP_TO = {"년": when_what.YEARS, "월": range(1, 13), "일": range(1, 32), "분기": range(1, 5), "학기": range(1, 3)}
# 날짜의 수를 셀 때: "3, 4월"의 앞의 수, when_what이 기간으로 알아듣지 않는 날짜("3월 3일, 4일 사진"의 뒤), 날짜 옆의 동사
_LISTED = re.compile(r"(?<!\d)\d{1,4}\s*[,、]\s*(?=(?:\d{1,4}\s*[,、]\s*){0,9}\d{1,4}\s*[년월일])")
_OTHER_DATE = re.compile(rf"(?<!\S)(?:내일|모레|내년|(?:다음|오는)\s*[주달해]|\d{{1,4}}\s*[년월일])(?=에?(?:\s|$)|{when_what._GLUED})")
_VERB = re.compile(rf"(?<!\S)(?:{'|'.join(when_what._VERBS.values())})(?=\s|$)")
_DATE_LETTER = re.compile("[년월일주달해전제늘레근봄름을울]")       # 날짜가 든 말에는 모두 이 가운데 하나가 있다
_MARK = "\ue000"                # 조각의 사이. 글에 쓰지 않는 글자라 조각 안의 쉼표와 헷갈리지 않는다
COUNTS = ("", "한", "두", "세", "네", "다섯")


@dataclass(frozen=True)
class Find:
    """쉼표를 쓴 검색어를 찾는 법. 쉼표로 나눌 것이 없는 검색어에는 이것이 없다(None): 전과 똑같이 찾는다."""
    plain: tuple[str, ...]                  # 따로 찾을 것. 날짜와 종류로 알아들은 말도 쓴 그대로다
    words: tuple[str, ...] = ()             # 날짜와 종류에 맞는 파일 안에서 따로 찾을 것
    sentence: str = ""                      # 이것이 있으면 나누지 않고 이 한 문장으로 찾는다
    more: bool = False                      # 다섯보다 많이 썼다: 처음 다섯만 찾는다
    alone: bool = False                     # 찾을 것이 하나뿐이라 한 문장이다: 나누고 잇는 것을 화면에 보이지 않는다


@dataclass(frozen=True)
class Asked:
    """검색어 하나를 알아들은 것."""
    reading: when_what.Reading | None = None            # 모든 키워드에 걸리는 날짜와 종류. 남은 말(rest)은 키워드를 빈칸으로 이은 것이다
    words: tuple[str, ...] = ()                         # 따로 찾을 것. 둘보다 적으면 나누지 않는다
    plain: tuple[str, ...] = ()                         # 날짜와 종류를 쓰지 않을 때 따로 찾을 것. words와 차례대로 짝이다
    sentence: str = ""                                  # 쉼표 없이 쓴 글. 통째로 두는 글("1,000원")이면 비었다
    undated: tuple[str, ...] = ()                       # 날짜만 뺐을 때와 종류만 뺐을 때 따로 찾을 것 (Reading.undated, unkinded). words와 차례대로 짝이고,
    unkinded: tuple[str, ...] = ()                      # 뺀 낱말은 그것을 쓴 키워드로 돌아간다. 둘 다 알아들었고 나눌 때만 있다

    def find(self, narrowed: bool, joined: bool, without: str = "") -> Find | None:
        """`narrowed`: 날짜와 종류로 좁힌다. `joined`: 한 문장으로 찾는다. `without`: 좁히되 그것만 뺀다("date", "kind")."""
        if len(self.words) < 2:
            return Find((), (), self.sentence, alone=True) if self.sentence else None
        words = {"date": self.undated, "kind": self.unkinded}.get(without, self.words)
        return Find((), (), self.sentence) if joined else Find(self.plain[:MOST], words[:MOST] if narrowed else (), more=len(self.words) > MOST)


def count(number: int) -> str:
    """ "세 가지"."""
    return f"{COUNTS[number]} 가지"


# 나누기. 긴 글을 붙여 넣어도 입력이 멈추지 않게, 글자 수에 비례하는 시간에 끝난다: 글자마다 그 뒤를 다시 훑지 않는다.


def pieces(text: str) -> list[str]:
    """쉼표로 나눈 것, 쓴 차례로. 찾을 글자가 없는 것은 버린다. 나누지 않아야 하면 하나다."""
    whole = text.strip()
    if not _COMMA.search(whole):
        return [whole] if whole else []
    if code_files.query_text(whole) is not None or _CODE.search(whole):
        return [whole]
    parts = [" ".join(part.split()) for part in _cut(whole)]
    if len(parts) > 1 and _is_file(parts[-1]) and not any(_is_file(part) for part in parts[:-1]):
        return [whole]
    return [part for part in parts if search_text.words(part)]


def _is_file(part: str) -> bool:
    """확장자로 끝난다. "2.5"와 "3.5km"는 아니다: 모르는 확장자는 글자로 시작하고 두 글자가 넘어야 한다."""
    found = _EXTENSION.search(part[-10:])
    return found is not None and (found[1].lower() in _KNOWN or len(found[1]) > 1 and found[1][0].isalpha())


def _cut(text: str) -> list[str]:
    """괄호, 따옴표 안과 숫자 사이의 쉼표는 두고 나눈다."""
    seen = text.translate(_NARROW)
    closes, commas, at = _closes(seen), [], 0
    while at < len(seen):
        at = closes.get(at, at)
        if seen[at] in ",、":
            commas.append(at)
        at += 1
    out, begin = [], 0
    for at in sorted(set(commas) - _within_numbers(seen, commas)):
        out.append(text[begin:at])
        begin = at + 1
    return [*out, text[begin:]]


def _within_numbers(text: str, commas: list[int]) -> set[int]:
    """숫자 사이의 쉼표. 뒤에서부터 본다: "3, 4, 5월"의 첫 쉼표는 맨 뒤의 단위를 함께 쓴다."""
    out, end, unit, time = set(), len(text), False, ""
    for number in range(len(commas) - 1, -1, -1):
        at, begin = commas[number], commas[number - 1] + 1 if number else 0
        if not _SMALL.fullmatch(text, at + 1, end) or number == len(commas) - 1:
            unit, found = _UNIT.match(text, at + 1, end) is not None, _TIME.match(text, at + 1, end)
            time = found[1] if found else ""
        before = _LAST.search(text, max(begin, at - 12), at)
        if text[at] == "," and text[at - 1:at].isdigit() and text[at + 1:at + 2].isdigit() or unit and _SMALL.fullmatch(text, begin, at) \
                or time and before and int(before[1]) in _UP_TO[time]:
            out.add(at)
        end = at
    return out


def _closes(text: str) -> dict[int, int]:
    """짝이 맞는 괄호와 따옴표: 연 곳 → 닫은 곳."""
    out: dict[int, int] = {}
    opened: dict[str, list[int]] = {}
    for at, letter in enumerate(text):
        if letter in _PAIRS:
            opened.setdefault(letter, []).append(at)
            continue
        if letter not in _OPENED and letter not in "\"'":
            continue
        before, after = text[at - 1:at], text[at + 1:at + 2]
        if letter in "'’" and _latin(before) and _latin(after):          # 낱말 속: "don't". 한글은 닫은 뒤에 조사를 붙여 쓴다
            continue
        waiting = opened.setdefault(_OPENED.get(letter, letter), [])
        begins = letter in "\"'" and after.isalnum() and (not before or before in " ,、")
        if waiting and not begins:
            out[waiting.pop()] = at
        elif letter in "\"'" and not _latin(before):           # '27"'의 "는 따옴표가 아니다
            waiting[:] = [at]
    return out


def _latin(letter: str) -> bool:
    return letter.isascii() and letter.isalnum()


# 알아듣기


def read(text: str, now: datetime | None = None) -> Asked:
    """쉼표로 나눈 것과 날짜, 종류. 나눌 것이 없으면 when_what.read가 알아들은 것뿐이다."""
    if not text or code_files.query_text(text) is not None:
        return Asked()
    if len(text) > LONGEST:
        return Asked(when_what.read(text, now))
    parts = pieces(text)
    dated = [_dates(part) for part in parts] if _COMMA.search(text) else []
    if sum(number for number, _ in dated) > 1:
        parts = _beside(parts, dated)
        dated = [_dates(part) for part in parts]
    several = sum(number for number, _ in dated) > 1
    if len(parts) < 2:
        sentence = parts[0] if parts and parts[0] != " ".join(text.split()) else ""
        return Asked(None if several else when_what.read(sentence or text, now), sentence=sentence)
    words, reading, undated, unkinded = (parts, None, parts, parts) if several else _conditions(parts, now)
    first: dict[str, int] = {}                      # 같은 것은 처음 것만. 조건을 뗀 다음에 견준다
    for number, word in enumerate(words):
        if word:
            first.setdefault(search_text.normalized(word).casefold(), number)
    kept = tuple(first.values())
    if len(kept) < 2:
        return _alone(parts, words, reading, undated, unkinded, now)
    chosen, without_date, without_kind = (tuple(some[number] for number in kept) for some in (words, undated, unkinded))
    apart = reading is not None and reading.undated is not None
    return Asked(_rested(reading, chosen, without_date, without_kind), chosen, tuple(parts[number] for number in kept), " ".join(parts),
                 without_date if apart else (), without_kind if apart else ())


def _rested(reading: when_what.Reading | None, words, undated, unkinded) -> when_what.Reading | None:
    """남은 말을 이 낱말들로 한 것. 날짜나 종류 하나만 뺐을 때의 남은 말도 함께 바꾼다: 그대로 두면 나누기 전에 읽은 글이 남는다."""
    if reading is None:
        return None
    return replace(reading, rest=" ".join(words), undated=reading.undated and replace(reading.undated, rest=" ".join(undated)),
                   unkinded=reading.unkinded and replace(reading.unkinded, rest=" ".join(unkinded)))


def _alone(parts: list[str], words: list[str], reading: when_what.Reading | None, undated: list[str], unkinded: list[str], now: datetime | None) -> Asked:
    """찾을 것이 하나뿐이거나 조건뿐이다: 쉼표 없이 친 것으로 바꾼다. 찾을 것이 먼저이고 날짜, 종류의 차례다("바다 올해 영상")."""
    at = next((number for number, word in enumerate(words) if word), None)

    def others(some: list[str]) -> list[str]:
        """그 하나 말고 적은 것. 되풀이해 적은 그 말은 뺀다."""
        left = [" ".join(search_text.normalized(part).replace(word, " ", 1).split()) if word else part for part, word in zip(some, words)]
        return [one for number, one in enumerate(left) if number != at and one]

    rest = others(parts)
    rest.sort(key=lambda part: not _dates(part)[0])
    sentence = " ".join([*([parts[at]] if at is not None else []), *rest]) if reading is not None else parts[at]
    alone = when_what.read(sentence, now)
    if reading is not None and (alone is None or (alone.start, alone.end, alone.by, alone.kind) != (reading.start, reading.end, reading.by, reading.kind)):
        first = [] if at is None else [at]
        alone = _rested(reading, [words[number] for number in first], *([*(some[number] for number in first), *others(some)] for some in (undated, unkinded)))
    return Asked(alone, (words[at],) if at is not None else (), (parts[at],) if at is not None else (), sentence)


def _dates(part: str) -> tuple[int, bool]:
    """(이 조각에 든 날짜의 수, 날짜와 종류 말고는 적은 것이 없는가)."""
    if not _DATE_LETTER.search(part):
        return 0, False
    left, listed = _LISTED.subn("", search_text.normalized(part))
    left, known = when_what._DATE.subn(" ", left)
    left, other = _OTHER_DATE.subn(" ", left)
    number = listed + known + other
    left = _VERB.sub(" ", left) if number else left
    return number, bool(number) and (not search_text.words(left) or _only_kind(left) is not None)


def _beside(parts: list[str], dated: list[tuple[int, bool]]) -> list[str]:
    """이웃한 날짜를 한 조각으로: "2026년 3월, 4월 바다 사진"의 3월은 홀로 찾을 말이 아니다. 둘 다 다른 말이 있으면("3월 회의, 4월 소풍") 그대로 둔다."""
    out, before = [], (0, False)
    for part, now in zip(parts, dated):
        if before[0] and now[0] and (before[1] or now[1]):
            out[-1] += f" {part}"
            now = now[0], before[1] and now[1]
        else:
            out.append(part)
        before = now
    return out


def _conditions(parts: list[str], now: datetime | None) -> tuple[list[str], when_what.Reading | None, list[str], list[str]]:
    """(조각마다 조건을 뗀 말, 날짜와 종류, 조각마다 종류만 뗀 말, 날짜만 뗀 말). 조건뿐이던 조각은 빈 글이다."""
    # 이어서 한 문장으로 읽어 본다: "지난달 바다, 강아지 사진". 조각의 사이는 낱말처럼 남겨 두어 어느 조각의 것인지 안다
    whole = when_what.read(f" {_MARK} ".join(parts), now)
    if whole is not None and whole.dated:
        words = [_as_written(word, part, whole.kind) for word, part in zip(whole.rest.split(_MARK), parts)]
        if whole.rest.count(_MARK) == len(parts) - 1 and any(words) and not any(word and _only_kind(word) for word in words):
            left, last = whole.rest.split(_MARK), when_what._unasked(" ".join(search_text.normalized(parts[-1]).split()))
            kind, _, before = when_what._head(last)
            left[-1] += f" {when_what._bare(kind, last[len(before):].strip(), left[-1])}"            # 종류를 말한 곳은 맨 끝이다
            undated = whole.undated.rest.split(_MARK) if whole.undated is not None else left
            if len(undated) != len(parts):
                undated = parts
            return words, whole, [_as_written(word, part, whole.kind) for word, part in zip(undated, parts)], [_as_written(word, part, None) for word, part in zip(left, parts)]
    # 조각마다 읽는다: "작년 영상, 바다". 종류가 둘이면("사진, 영상") 어느 것인지 알 수 없다
    read_as = [_condition(part, now) for part in parts]
    found = [one for one in read_as if one is not None]
    dated = [one for one in found if one.dated]
    kinds = {one.kind for one in found if one.kind is not None}
    if not found or len(dated) > 1 or len(kinds) > 1:
        return parts, None, parts, parts
    first, kind = (dated or found)[0], next(iter(kinds), None)
    if kind is not first.kind:                      # 날짜와 종류를 다른 조각에 적었다: "작년, 바다, 강아지, 영상". 하나씩 뺄 수 있는 것은 같다
        key = f"{first.key} {kind.label}"
        first = replace(first, kind=kind, label=f"{first.label} · {kind.label}", key=key,
                        undated=when_what.Reading("", kind.label, f"{key} -날짜", kind=kind), unkinded=replace(first, key=f"{key} -종류"))
    undated = [part if one is None or one.dated and one.undated is None else (one.undated or one).rest for part, one in zip(parts, read_as)]
    unkinded = [part if one is None or not one.dated else (one.unkinded or one).rest for part, one in zip(parts, read_as)]
    return [part if one is None else one.rest for part, one in zip(parts, read_as)], first, undated, unkinded


def _as_written(word: str, part: str, kind: when_what.Kind | None) -> str:
    """조건을 뗀 말. 뗄 것이 없던 조각은 쓴 그대로 둔다. 조건과 같은 종류를 또 적은 것("지난달 바다 사진, 강아지 사진")도 뗀다."""
    word = " ".join(word.split())
    if not search_text.words(word):
        return ""
    if kind is not None and kind.label not in _CONTENT:
        again, _, left = when_what._head(word)
        if again is kind and left:
            word = left
    return part if word == " ".join(search_text.normalized(part).split()) else word


def _condition(part: str, now: datetime | None) -> when_what.Reading | None:
    found = when_what.read(part, now)
    if found is None and (kind := _only_kind(part)) is not None:
        return when_what.Reading("", kind.label, kind.label, kind=kind)
    return found


def _only_kind(part: str) -> when_what.Kind | None:
    kind, _, left = when_what._head(" ".join(search_text.normalized(part).split()))
    return kind if kind is not None and not left and kind.label not in _CONTENT else None
