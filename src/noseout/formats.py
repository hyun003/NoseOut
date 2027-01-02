"""엑셀의 숫자를 화면에 보이는 모양에 가깝게: 저장된 것은 45672나 0.035지만 사람이 본 것은 "2025-01-15"나 "3.5%"다.

서식 코드("#,##0원;[Red]-#,##0원", "yyyy년 m월 d일")를 한 번 풀어 두고 칸마다 쓴다. 색, 너비를 맞추는 빈자리, 분수 모양은 옮기지 않는다. 모르는
서식은 숫자 그대로 적는다. 달과 요일의 이름, 오전과 오후는 한국어 Excel에서 보이는 대로다."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

GENERAL = "General"
MAX_CODE = 255            # Excel이 받는 서식 코드의 길이
MAX_DATE = 2_958_466      # 9999-12-31의 다음 날
# 번호만 저장되고 코드는 파일에 없는 서식 (ECMA-376 1부 18.8.30, 27번부터는 한국어의 것). 14와 22는 Windows의 날짜 모양을 따른다: 한국어의 것으로.
# 37~40의 음수는 표준에서 괄호로 묶지만("(1,200)") 다른 숫자처럼 빼기로 적는다
BUILT_IN = {
    0: GENERAL, 1: "0", 2: "0.00", 3: "#,##0", 4: "#,##0.00", 5: "#,##0", 6: "#,##0", 7: "#,##0.00", 8: "#,##0.00", 9: "0%", 10: "0.00%",
    11: "0.00E+00", 12: GENERAL, 13: GENERAL, 14: "yyyy-mm-dd", 15: "d-mmm-yy", 16: "d-mmm", 17: "mmm-yy", 18: "h:mm AM/PM",
    19: "h:mm:ss AM/PM", 20: "h:mm", 21: "h:mm:ss", 22: "yyyy-mm-dd h:mm", 27: 'yyyy"年" mm"月" dd"日"', 28: "mm-dd", 29: "mm-dd", 30: "mm-dd-yy",
    31: 'yyyy"년" mm"월" dd"일"', 32: 'h"시" mm"분"', 33: 'h"시" mm"분" ss"초"', 34: "yyyy-mm-dd", 35: "yyyy-mm-dd", 36: 'yyyy"年" mm"月" dd"日"',
    37: "#,##0", 38: "#,##0", 39: "#,##0.00", 40: "#,##0.00", 41: "#,##0", 42: '"₩"#,##0', 43: "#,##0.00", 44: '"₩"#,##0.00', 45: "mm:ss",
    46: "[h]:mm:ss", 47: "mm:ss.0", 48: "##0.0E+0", 49: "@", 50: 'yyyy"年" mm"月" dd"日"', 51: "mm-dd", 52: "yyyy-mm-dd", 53: "yyyy-mm-dd",
    54: "mm-dd", 55: "yyyy-mm-dd", 56: "yyyy-mm-dd", 57: 'yyyy"年" mm"月" dd"日"', 58: "mm-dd"}

_WINDOWS = {"$-F800": 'yyyy"년" m"월" d"일" aaaa', "$-F400": "AM/PM h:mm:ss"}       # Windows에서 정한 긴 날짜와 시각. 한국어의 기본 모양으로
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_TOKEN = re.compile(r"""
    "(?P<quoted>[^"]*)"? | \\(?P<escaped>.) | _. | \*. | (?P<bracket>\[[^\]]*\](?:(?<=s\])\.0+)?)
  | (?P<general>General|G/표준) | (?P<ampm>AM/PM|A/P|오전/오후) | (?P<exponent>E[+-]) | (?P<date>y+|m+|d+|h+|s+(?:\.0+)?|a{3,4}|e+|g+|b+)
  | (?P<digit>[0#?]) | (?P<dot>\.) | (?P<comma>,) | (?P<percent>%) | (?P<text>@) | (?P<other>.)""", re.VERBOSE | re.IGNORECASE | re.DOTALL)


def general(x: float) -> str:
    """서식이 없는 숫자. 전화번호나 카드 번호로 쓴 긴 정수(열다섯 자리까지)는 줄이지 않는다."""
    if abs(x) < 1e15 and x == int(x):
        return str(int(x))
    return f"{x:.11g}".replace("e", "E")


def shower(code: str, date1904: bool = False) -> Callable[[float], str]:
    """서식 코드 → 숫자를 보이는 모양으로 바꾸는 함수. 오류를 내지 않는다."""
    parts = _sections(code) if code and len(code) <= MAX_CODE else []
    if not parts:
        return general
    conditional = any(part.when for part in parts)

    def show(x: float) -> str:
        try:
            if conditional:
                part = next((part for part in parts if part.when and part.when(x)), None) or next((part for part in parts if not part.when), None)
                return general(x) if part is None else part.show(x, True, date1904)
            if x < 0 and len(parts) > 1:
                return parts[1].show(-x, False, date1904)
            return parts[2 if x == 0 and len(parts) > 2 else 0].show(x, True, date1904)
        except (ArithmeticError, ValueError, OverflowError):
            return general(x)
    return show


class _Section:
    """서식 코드에서 ;로 나눈 한 도막."""

    def __init__(self, tokens: list[tuple[str, str]]):
        self.when: Callable[[float], bool] | None = None
        self.tokens: list[tuple[str, str]] = []
        for kind, text in tokens:
            if kind == "bracket":
                self._bracket(text)
            elif kind in ("quoted", "escaped", "other"):
                self.tokens.append(("literal", text))
            else:
                self.tokens.append((kind, text))
        kinds = {kind for kind, _ in self.tokens}
        self.dated = not kinds.isdisjoint({"date", "ampm", "elapsed"}) and "digit" not in kinds and "general" not in kinds
        if self.dated:
            self._minutes()
        self.calendar = any(kind == "date" and text[0] not in "hHsS" for kind, text in self.tokens)        # 해, 달, 날, 요일이 있다
        marks = [text for kind, text in self.tokens if kind in ("date", "elapsed")]
        self.finest = 10 ** min(3, max((len(text.partition(".")[2]) for text in marks), default=0))         # 1초를 몇으로 나눠 보이는가
        self.general = "general" in kinds or "text" in kinds
        places = [i for i, (kind, _) in enumerate(self.tokens) if kind == "digit"]
        dot = next((i for i, (kind, _) in enumerate(self.tokens) if kind == "dot"), len(self.tokens))
        power = next((i for i, (kind, _) in enumerate(self.tokens) if kind == "exponent"), len(self.tokens))
        self.whole = [i for i in places if i < min(dot, power)]
        self.after = [i for i in places if dot < i < power]
        self.power = [i for i in places if i > power]
        commas = [i for i, (kind, _) in enumerate(self.tokens) if kind == "comma"]
        last = max(self.whole + self.after, default=-1)
        self.grouped = bool(self.whole) and any(self.whole[0] < i < self.whole[-1] for i in commas)
        self.thousands = sum(last < i for i in commas) if last >= 0 else 0
        self.percents = sum(kind == "percent" for kind, _ in self.tokens)
        self.fraction = any(kind == "literal" and text == "/" for kind, text in self.tokens) and len(places) > 1

    def _bracket(self, text: str) -> None:
        inside, _, finer = text[1:].partition("]")
        if inside.startswith("$"):                    # [$₩-412]: 통화와 언어
            money = inside[1:].partition("-")[0]
            if money:
                self.tokens.append(("literal", money))
        elif re.fullmatch(r"h+|m+|s+", inside, re.IGNORECASE):
            self.tokens.append(("elapsed", inside.lower() + finer))
        elif found := re.fullmatch(r"(<=|>=|<>|<|>|=)\s*(-?\d{1,15}(?:\.\d{1,15})?)", inside):
            sign, edge = found[1], float(found[2])
            self.when = {"<=": lambda x: x <= edge, ">=": lambda x: x >= edge, "<>": lambda x: x != edge, "<": lambda x: x < edge,
                         ">": lambda x: x > edge, "=": lambda x: x == edge}[sign]

    def _minutes(self) -> None:
        """시 바로 뒤나 초 바로 앞의 m은 달이 아니라 분이다."""
        timed = [i for i, (kind, _) in enumerate(self.tokens) if kind in ("date", "elapsed")]
        for at, i in enumerate(timed):
            kind, text = self.tokens[i]
            if kind == "date" and text[0] in "mM" and len(text) <= 2:
                before = self.tokens[timed[at - 1]][1][0].lower() if at else ""
                after = self.tokens[timed[at + 1]][1][0].lower() if at + 1 < len(timed) else ""
                if before == "h" or after == "s":
                    self.tokens[i] = ("minute", text)

    def show(self, x: float, signed: bool, date1904: bool) -> str:
        if self.dated:
            return self._date(x, date1904)
        sign = "-" if signed and x < 0 else ""
        if self.general or self.fraction:
            said = general(abs(x))
            text = "".join(said if kind in ("general", "text") else text for kind, text in self.tokens if kind in ("literal", "general", "text"))
            return sign + (said if self.fraction else text.strip())
        if not self.whole and not self.after:
            return sign * bool(self.tokens) + "".join(text for kind, text in self.tokens if kind in ("literal", "percent")).strip()
        return self._number(abs(x), sign)

    def _number(self, x: float, sign: str) -> str:
        value = Decimal(repr(x)).scaleb(2 * self.percents - 3 * self.thousands)
        if value >= Decimal("1e21"):
            return sign + general(x)
        power, step, finest = 0, max(1, len(self.whole)), Decimal(1).scaleb(-len(self.after))
        if self.power and value:
            power = value.adjusted() // step * step
            value = value.scaleb(-power)
        value = value.quantize(finest, ROUND_HALF_UP)
        if self.power and value >= 10 ** step:             # 반올림으로 한 자리가 늘었다: 9.9999 → 10.00 → 1.00, 지수는 하나 위
            power, value = power + step, value.scaleb(-step).quantize(finest, ROUND_HALF_UP)
        whole, _, rest = f"{value:f}".partition(".")
        first = next((n for n, i in enumerate(self.whole) if self.tokens[i][1] == "0"), len(self.whole))      # 처음 나오는 0부터는 빈자리도 0이다
        whole = whole.lstrip("0").rjust(len(self.whole) - first, "0")
        keep = max((n for n, i in enumerate(self.after, 1) if self.tokens[i][1] == "0" or rest[n - 1] != "0"), default=0)
        put = dict(zip(self.after, rest[:keep]))
        if self.grouped:
            put[self.whole[0]] = re.sub(r"(?<=\d)(?=(\d{3})+$)", ",", whole)
        else:
            for i in reversed(self.whole[1:]):
                put[i], whole = whole[-1:], whole[:-1]
            if self.whole:
                put[self.whole[0]] = whole
        put |= dict(zip(reversed(self.power), reversed(str(abs(power)).rjust(len(self.power), "0"))))
        if self.power and len(digits := str(abs(power))) > len(self.power):
            put[self.power[0]] = digits[:len(digits) - len(self.power) + 1]
        out = []
        for i, (kind, text) in enumerate(self.tokens):
            if kind == "digit":
                out.append(put.get(i, ""))
            elif kind in ("literal", "percent"):
                out.append(text)
            elif kind == "dot" and (keep or not self.after):
                out.append("." if self.whole else f"{whole}.")          # 점 앞에 자리가 없는 서식(.00)도 정수 부분을 보인다
            elif kind == "exponent":
                out.append("E" + ("-" if power < 0 else "+"))
        return sign + " ".join("".join(out).split())

    def _date(self, x: float, date1904: bool) -> str:
        days = x + (1462 if date1904 and self.calendar else 0)
        if not 0 <= days < MAX_DATE:
            return general(x)
        # 1900년을 윤년으로 세는 오래된 잘못을 Excel이 지키고 있어, 3월 전의 날짜는 하루 다르다
        when = datetime(1899, 12, 30 if days >= 61 else 31) + timedelta(seconds=self._seconds(days))
        half = any(kind == "ampm" for kind, _ in self.tokens)
        out = []
        for kind, text in self.tokens:
            low, size = text.lower(), len(text)
            if kind == "literal":
                out.append(text)
            elif kind == "elapsed":                # 지나간 시간은 날짜의 기준과 상관없다
                seconds, (whole, _, finer) = self._seconds(x), low.partition(".")
                out.append(str(int(seconds // {"h": 3600, "m": 60, "s": 1}[low[0]])).rjust(len(whole), "0"))
                if finer:
                    out.append(f".{round(seconds % 1 * 1000):03}"[:1 + len(finer)])
            elif kind == "minute":
                out.append(str(when.minute).rjust(size, "0"))
            elif kind == "ampm":
                out.append(("오전" if when.hour < 12 else "오후"))
            elif kind in ("dot", "comma", "percent"):
                out.append(text)
            elif kind == "date":
                out.append(self._piece(low, size, when, half))
        return " ".join("".join(out).split())

    def _seconds(self, days: float) -> float:
        """보이는 자리에서 반올림한 초."""
        return math.floor(round(days * 86400 * self.finest, 3) + .5) / self.finest

    @staticmethod
    def _piece(low: str, size: int, when: datetime, half: bool) -> str:
        if low[0] in "ye":
            return f"{when.year:04}" if size > 2 or low[0] == "e" else f"{when.year % 100:02}"
        if low[0] == "m":
            return str(when.month).rjust(size, "0") if size <= 2 else _MONTHS[when.month - 1][:3 if size == 3 else 1 if size == 5 else None]
        if low[0] == "d":
            return str(when.day).rjust(size, "0") if size <= 2 else _DAYS[when.weekday()][:3 if size == 3 else None]
        if low[0] == "a":
            return "월화수목금토일"[when.weekday()] + ("요일" if size > 3 else "")
        if low[0] == "h":
            hour = (when.hour % 12 or 12) if half else when.hour
            return str(hour).rjust(min(size, 2), "0")
        if low[0] == "s":
            whole, _, rest = low.partition(".")
            return str(when.second).rjust(min(len(whole), 2), "0") + (f".{when.microsecond // 1000:03}"[:1 + len(rest)] if rest else "")
        return ""


def _sections(code: str) -> list[_Section]:
    parts: list[list[tuple[str, str]]] = [[]]
    for found in _TOKEN.finditer(code):
        kind, text = found.lastgroup, found[0]
        if kind is None:                     # 너비를 맞추는 자리
            continue
        if kind == "other" and text == ";":
            parts.append([])
            continue
        if kind == "bracket" and (own := _WINDOWS.get(text[1:-1].upper())):
            return _sections(own)            # 뒤에 적힌 것은 다른 언어로 볼 때의 모양이다
        parts[-1].append((kind, found[kind]))
    return [_Section(part) for part in parts[:4]]
