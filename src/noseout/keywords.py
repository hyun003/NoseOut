"""쉼표로 나눈 검색어: "바다, 강아지, 생일 케이크" → 세 가지를 따로 찾는다.

쉼표가 늘 여러 가지를 뜻하지는 않는다. 나누지 않아야 할 것을 나누면 찾던 것이 사라지므로 이럴 때는 통째로 한 가지다:
- 숫자 사이에 붙여 쓴 쉼표: "1,000원", "3,4월". 띄어 써도 뒤의 단위를 함께 쓰는 것("3, 4월", "1, 2학기")은 같다. "2025, 2026"은 나눈다.
- 괄호나 따옴표 안의 쉼표: "foo(a, b)", "도쿄(신주쿠, 시부야) 여행". 짝이 맞을 때만이다.
- 경로와 주소, 코드에 쓰는 기호가 있는 말: "C:\\자료, 사진\\a", "{a, b}", "x = 1, y = 2". "code:"로 찾는 것도 같다.
- 확장자로 끝나는 말: "바다, 강아지.mp4"는 파일 이름 하나다.
이름으로 찾기에는 나누지 않은 글을 그대로 쓰므로(app.SearchWindow), 이름에 쉼표가 든 파일은 언제나 전처럼 이름으로 찾아진다.

날짜와 종류("작년 영상, 바다")는 키워드가 아니라 모든 키워드에 걸리는 조건이다. 무엇이 날짜와 종류인지는 when_what.py가 정한다. 조건을 빼고
한 가지만 남으면 나누지 않고, 쉼표 없이 쓴 "바다 작년 영상"과 같게 좁혀 찾는다."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import datetime

from . import code as code_files
from . import rules, search_text, when_what

MOST = 5                        # 한 번에 찾는 가짓수
COMMAS = ",，、､"
_COMMA = re.compile(f"[{COMMAS}]")
_PAIRS = {"(": ")", "[": "]", "（": "）", "「": "」", "『": "』", "“": "”", "‘": "’", "《": "》", "〈": "〉", '"': '"'}
_CODE = re.compile(r"[\\;{}=<>`|]|://|(?<!\S)[A-Za-z]:/|(?<!\S)(?:~|\.{1,2})?/|[^\W\d]+/[^\W\d]+/|\w\(\)")
_EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,8})\s*$")
_KNOWN = (frozenset(rules.IMAGE_EXTENSIONS) | frozenset(rules.VIDEO_EXTENSIONS) | frozenset(rules.AUDIO_EXTENSIONS) | frozenset(rules.DOC_EXTENSIONS)
          | frozenset(rules.HANGUL_EXTENSIONS) | frozenset(rules.CODE_SOURCE_EXTENSIONS) | when_what.WORD_FILES | when_what.EXCEL_FILES
          | when_what.SLIDE_FILES | {"pdf", "zip", "7z", "rar", "exe", "msi", "iso", "lnk", "url", "rtf", "odt"})
# 홀로 쓰면 종류가 아니라 내용을 찾는 말일 때가 많다: "할인, 코드", "벽난로, 그림"
_CONTENT = frozenset({"코드", "발표자료", "그림"})
_SMALL = re.compile(r"\s*\d{1,2}\s*")                   # "3, 4월"의 앞과 뒤
_UNIT = re.compile(r"\s*\d+[^\W\d_]")
COUNTS = ("", "한", "두", "세", "네", "다섯")
_MARK = ","


@dataclass(frozen=True)
class Find:
    """쉼표로 나눌 수 있는 검색어를 찾는 법. 쉼표로 나눌 것이 없는 검색어에는 이것이 없다(None): 전과 똑같이 찾는다."""
    plain: tuple[str, ...]                  # 따로 찾을 것. 날짜와 종류로 알아들은 말도 쓴 그대로다
    words: tuple[str, ...] = ()             # 날짜와 종류에 맞는 파일 안에서 따로 찾을 것
    sentence: str = ""                      # 이것이 있으면 나누지 않고 이 한 문장으로 찾는다
    more: bool = False                      # 다섯보다 많이 썼다: 처음 다섯만 찾는다


@dataclass(frozen=True)
class Asked:
    """검색어 하나를 알아들은 것."""
    reading: when_what.Reading | None = None            # 모든 키워드에 걸리는 날짜와 종류. 남은 말(rest)은 키워드를 빈칸으로 이은 것이다
    words: tuple[str, ...] = ()                         # 따로 찾을 것. 둘보다 적으면 나누지 않는다
    plain: tuple[str, ...] = ()                         # 날짜와 종류를 쓰지 않을 때 따로 찾을 것
    sentence: str = ""                                  # 쉼표를 빈칸처럼 본 글

    def find(self, narrowed: bool, joined: bool) -> Find | None:
        """`narrowed`: 날짜와 종류로 좁힌다. `joined`: 한 문장으로 찾는다."""
        words = self.words if narrowed else self.plain
        if len(words) < 2:
            return None
        return Find((), (), self.sentence) if joined else Find(self.plain[:MOST], words[:MOST] if narrowed else (), more=len(words) > MOST)


def count(number: int) -> str:
    """ "세 가지"."""
    return f"{COUNTS[number]} 가지"


def pieces(text: str) -> list[str]:
    """쉼표로 나눈 것, 쓴 차례로. 빈 것과 같은 것은 한 번만. 나누지 않아야 하면 하나다."""
    whole = text.strip()
    if not _COMMA.search(whole):
        return [whole] if whole else []
    ending = _EXTENSION.search(whole)
    if code_files.query_text(whole) is not None or _CODE.search(whole) or ending and ending[1].lower() in _KNOWN:
        return [whole]
    out, seen = [], set()
    for part in _cut(whole):
        part = " ".join(part.split())
        key = search_text.normalized(part).casefold()
        if key and key not in seen and search_text.words(part):
            seen.add(key)
            out.append(part)
    return out


def _cut(text: str) -> list[str]:
    """괄호, 따옴표 안과 숫자 사이의 쉼표는 두고 나눈다."""
    out, begin, at = [], 0, 0
    while at < len(text):
        ending = _PAIRS.get(text[at])
        if ending and (close := _close(text, at, ending)) > 0:
            at = close
        elif text[at] in COMMAS and not (text[at] == "," and _within_number(text, begin, at)):
            out.append(text[begin:at])
            begin = at + 1
        at += 1
    return [*out, text[begin:]]


def _within_number(text: str, begin: int, at: int) -> bool:
    return text[at - 1:at].isdigit() and text[at + 1:at + 2].isdigit() \
        or _SMALL.fullmatch(text, begin, at) is not None and _UNIT.match(text, at + 1) is not None


def _close(text: str, at: int, ending: str) -> int:
    """`at`에서 연 괄호가 닫히는 곳. 닫지 않았으면 -1."""
    opening, depth = text[at], 1
    for i in range(at + 1, len(text)):
        if text[i] == ending:
            depth -= 1
            if not depth:
                return i
        elif text[i] == opening:
            depth += 1
    return -1


def read(text: str, now: datetime | None = None) -> Asked:
    """쉼표로 나눈 것과 날짜, 종류. 나눌 것이 없으면 when_what.read가 알아들은 것뿐이다."""
    if not text or code_files.query_text(text) is not None:
        return Asked()
    parts = pieces(text)
    if len(parts) < 2:
        return Asked(when_what.read(text, now))
    words, reading, conditions = _conditions(parts, now or datetime.now())
    plain = [part for part in parts if part not in conditions]
    return Asked(replace(reading, rest=" ".join(words)) if reading else None, tuple(words), tuple(plain), " ".join(parts))


def _conditions(parts: list[str], now: datetime) -> tuple[list[str], when_what.Reading | None, set[str]]:
    """(찾을 것, 날짜와 종류, 조건으로만 쓴 조각)."""
    # 이어서 한 문장으로 읽어 본다: "지난달 바다, 강아지 사진". 쉼표는 낱말처럼 남겨 두어 어디서 나뉘는지 안다
    if (whole := when_what.read(f" {_MARK} ".join(parts), now)) is not None and whole.dated:
        words = [word for word in (" ".join(part.split()) for part in whole.rest.split(_MARK)) if search_text.words(word)]
        if words and not any(_only_kind(word) for word in words):
            gone = {part for part in parts if _condition(part, now) is not None and not _condition(part, now).rest}
            return words, whole, gone
    # 조각마다 읽는다: "작년 영상, 바다". 날짜나 종류가 둘이면("작년 사진, 올해 영상") 어느 것인지 알 수 없다
    read_as = {part: found for part in parts if (found := _condition(part, now)) is not None}
    dated = [found for found in read_as.values() if found.dated]
    kinds = {found.kind for found in read_as.values() if found.kind is not None}
    words = [read_as[part].rest if part in read_as else part for part in parts]
    words = [word for word in words if word]
    if not read_as or len(dated) > 1 or len(kinds) > 1 or not words:
        return parts, None, set()
    first = dated[0] if dated else next(iter(read_as.values()))
    kind = next(iter(kinds), None)
    if kind is not first.kind:
        first = replace(first, kind=kind, label=f"{first.label} · {kind.label}", key=f"{first.key} {kind.label}")
    return list(dict.fromkeys(words)), first, {part for part, found in read_as.items() if not found.rest}


def _condition(part: str, now: datetime) -> when_what.Reading | None:
    found = when_what.read(part, now)
    if found is None and (kind := _only_kind(part)) is not None:
        return when_what.Reading("", kind.label, kind.label, kind=kind)
    return found


def _only_kind(part: str) -> when_what.Kind | None:
    kind, _, left = when_what._head(" ".join(search_text.normalized(part).split()))
    return kind if kind is not None and not left and kind.label not in _CONTENT else None
