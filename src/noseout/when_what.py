"""검색어에서 날짜와 파일 종류를 알아듣는다: "작년에 찍은 바다 사진" → 2026년, 사진, 남은 말 "바다".

정해 둔 낱말과 규칙만 쓴다(모델 없음). 잘못 알아들으면 찾던 것이 사라지므로, 애매하면 알아듣지 않는다. 한국어에서 찾는 것은 맨 끝에 온다:
- 종류는 날짜와 부탁하는 말("찾아줘")을 뺀 맨 끝의 낱말일 때만이다. "바다 사진"은 사진을, "사진 동아리 회칙"은 회칙을 찾는다.
- 날짜는 맨 끝이 파일을 가리킬 때만이다: 종류, "파일", 문서 이름("계약서", "회의록"). "지난달"처럼 오늘에서 세는 날짜뿐이어도 된다.
- 날짜 바로 뒤가 "의", "대비", "부터"처럼 뜻을 바꾸는 말이면 날짜가 아니라 내용이다: "3월의 눈", "작년 대비 매출".
- 날짜 없이 종류만으로 좁히는 것은 형식의 이름(PDF, 엑셀)이거나 "사진 파일", "이미지만"처럼 분명히 쓴 때뿐이다.
- 계절은 해나 "지난", "이번", "올"이 앞에 있고 낱말이 거기서 끝날 때만이다: "작년 여름 사진", "지난겨울 영상". "여름휴가 계획서", "겨울왕국"은 내용이다.
어느 날짜인지는 바로 뒤나 맨 끝 바로 앞의 동사가 정한다: 받은·만든(만들어진 날), 찍은(촬영 날짜), 나머지는 고친 날.

달력은 이 컴퓨터의 시간대를 따르고 한 주는 월요일부터다. 범위는 [start, end)인 시각(초)이다."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import rules, search_text

log = logging.getLogger("noseout")

MODIFIED, CREATED, TAKEN = "modified", "created", "taken"

WORD_FILES = frozenset({"doc", "docx", "docm", "dotx", "dotm"})
EXCEL_FILES = frozenset({"xls", "xlsx", "xlsm", "xlsb", "xltx", "xltm"})
SLIDE_FILES = frozenset({"ppt", "pptx", "pptm", "pps", "ppsx", "ppsm", "potx", "potm"})
IMAGES, VIDEOS = frozenset(rules.IMAGE_EXTENSIONS), frozenset(rules.VIDEO_EXTENSIONS)
SHOTS = "screenshots"           # 스크린샷은 확장자가 아니라 이름으로 안다 (rules.is_screenshot)


_TAKEN = re.compile(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+\-]\d{2}:?\d{2})?")


def taken_at(text: str | None, now: float | None = None) -> float | None:
    """사진에 적힌 촬영 날짜("2026:08:14 19:20:00")의 시각. 카메라가 적은 날짜는 그 자리의 시계 그대로다. 시계를 맞추지 않은 카메라의
    "0000:00:00 00:00:00", 깨진 값, 아직 오지 않은 날은 쓰지 않는다."""
    found = _TAKEN.fullmatch((text or "").strip("\0 "))
    try:
        when = datetime(*map(int, found.groups())).timestamp() if found else None
    except (ValueError, OSError, OverflowError):
        return None
    return None if when is None or when > (time.time() if now is None else now) else when


@dataclass(frozen=True)
class Kind:
    label: str
    words: str                          # 정규식
    extensions: frozenset[str]
    plain: bool = False                 # 형식의 이름: 날짜가 없어도 "예산 엑셀"처럼 맨 끝에 오면 그 형식을 찾는 말이다
    shots: bool | None = None           # True: 스크린샷만, False: 스크린샷은 빼고
    named: str = ""                     # 형식이 달라도 이름에 이 말이 있으면 그 종류다 (띄어쓰기와 밑줄은 보지 않는다)


KINDS = (
    Kind("PDF", r"pdf|피디에프", frozenset({"pdf"}), plain=True),
    Kind("한글 문서", r"한글\s*(?:문서|파일)|hwpx?", frozenset(rules.HANGUL_EXTENSIONS), plain=True),
    Kind("워드", r"워드|word|doc[xm]?|dot[xm]", WORD_FILES),
    Kind("엑셀", r"엑셀|excel|xls[xmb]?|xlt[xm]", EXCEL_FILES, plain=True),
    Kind("발표자료", r"발표\s*자료", SLIDE_FILES, named="발표자료"),
    Kind("압축 파일", r"압축\s*파일|zip|rar|7z", frozenset("zip 7z rar alz egg tar gz tgz bz2 xz".split())),
    Kind("파워포인트", r"파워\s*포인트|피피티|powerpoint|ppt[xm]?|pps[xm]?|pot[xm]", SLIDE_FILES, plain=True),
    Kind("스크린샷", r"스크린\s*샷|화면\s*캡처|캡처", IMAGES, shots=True),
    Kind("사진", r"사진", IMAGES, shots=False),
    Kind("그림", r"그림|이미지", IMAGES),
    Kind("영상", r"동영상|영상|비디오", VIDEOS),
    Kind("녹음", r"음성\s*녹음|녹음본|녹음|음성|오디오", frozenset(rules.AUDIO_EXTENSIONS)),
    Kind("코드", r"소스\s*코드|코드", frozenset(rules.CODE_SOURCE_EXTENSIONS) - {"html", "htm"}),
    Kind("문서", r"문서", frozenset(rules.DOC_EXTENSIONS) | {"pdf", "rtf", "odt"} | WORD_FILES | EXCEL_FILES | SLIDE_FILES),
)
CAMERA = Kind("사진·영상", "", IMAGES | VIDEOS)       # "지난달에 찍은 파일"


@dataclass(frozen=True)
class Reading:
    """알아들은 것."""
    rest: str                           # 남은 말. 비었으면 해당하는 파일을 새것부터 보인다
    label: str                          # 화면에 보일 글: "지난달(12월 1~31일) · PDF"
    key: str                            # 알아들은 낱말들. 같은 것을 끈 채로 이어서 입력할 수 있게 기억하는 데 쓴다
    start: float | None = None
    end: float | None = None
    by: str = MODIFIED
    kind: Kind | None = None
    # 날짜와 종류를 모두 알아들었을 때: 하나만 뺀 것. 뺀 낱말은 보통 검색어로 남은 말에 든다
    undated: Reading | None = field(default=None, compare=False, repr=False)
    unkinded: Reading | None = field(default=None, compare=False, repr=False)

    @property
    def short(self) -> str:
        """자리가 좁을 때의 글: "지난달 · PDF". 그 날짜가 며칠인지와 어느 날짜로 보는지는 뺀다."""
        return " · ".join(re.sub(r"\s*\(.*?\)", "", part) for part in self.label.split(" · ") if not part.endswith("기준"))

    @property
    def dated(self) -> bool:
        return self.start is not None

    def holds(self, name: str) -> bool:
        """파일 이름만 보고 종류가 맞는가."""
        if self.kind is None:
            return True
        if self.kind.named and self.kind.named in re.sub(r"[\s_]", "", search_text.normalized(name).casefold()):
            return True
        return rules.extension(name) in self.kind.extensions and self.kind.shots in (None, rules.is_screenshot(name))

    def within(self, when: float | None) -> bool:
        return not self.dated or when is not None and self.start <= when < self.end


# 날짜

_COUNT = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "열흘": 10, "보름": 15, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}


def _amount_words(name: str) -> str:
    """ "3일", "두 달", "일주일". 나온 것은 그룹 <name>n·<name>unit이나 <name>days에 담긴다."""
    return (rf"(?:(?P<{name}n>\d{{1,3}}|한|두|세|네|다섯|여섯)\s*(?P<{name}unit>일|주일|주|달|개월|년|해)"
            rf"|(?P<{name}days>하루|이틀|사흘|나흘|열흘|보름|일주일))")


RECENT_DAYS = 30                    # "최근"
SEASONS = {"봄": 3, "여름": 6, "가을": 9, "겨울": 12}      # 시작하는 달. 석 달씩이고 겨울은 다음 해 2월까지다
_SEASON = "|".join(SEASONS)
YEARS = range(1980, 2201)           # 파일에 적힐 만한 해. 이 밖의 날짜("60년 전", "최근 100년")는 알아듣지 않는다
# 날짜 바로 뒤에 오면 그 날짜의 파일이 아니라 내용을 말하는 것이거나, 우리가 모르는 범위다
_CHANGES = re.compile(rf"\s*(?:[~\-]|(?:대비|기준|부터|까지|이후|이전|이래|이내|전|후|뒤|안|안에|중|동안|내내|쯤|경|무렵|즈음|초|말|초순|중순|하순|중반|후반|상반기|하반기"
                      rf"|(?:{_SEASON})철?(?:부터|까지|이후|이전|전|후|초|말|쯤|경|무렵)?|주말|첫|첫째|둘째|셋째|넷째|다섯째|마지막)(?:에|에는|의)?(?!\S))")
# 알아들은 날짜 밖에 날짜가 또 있으면 어느 것인지 알 수 없다
_OTHER = re.compile(r"오늘|어제|그제|그저께|내일|모레|작년|올해|내년|지난\s*[주달해]|이번\s*[주달]|저번\s*[주달]|다음\s*[주달해]"
                    r"|매[일주달월년](?![가-힣])|(?<!\S)(?:다음|오는)(?!\S)|\d\s*[년월일](?!차)")

_VERBS = {
    CREATED: r"새로\s*(?:받은|만든)|내려\s*받은|다운로드\s*받은|다운로드\s*한|다운\s*받은|받은|만든|생성한|생긴",
    TAKEN: r"촬영한|찍은",
    MODIFIED: r"고친|수정한|바꾼|변경한|편집한|저장한|작성한|작업한|쓴|녹음한|녹화한|캡처한",
}
_VERB = "|".join(rf"(?P<{by}>{words})" for by, words in _VERBS.items())
_NEVER_KNOWN = r"열어\s*본|본|연|읽은|들은|보낸|지운|삭제한|공유한|인쇄한|출력한|복사한|옮긴|올린"      # 파일에 남지 않는 날짜
_ANY_KIND = "|".join(kind.words for kind in KINDS)
# 붙여 쓴 종류는 낱말이 거기서 끝나야 한다: "3월사진"은 사진이지만 "봄사진관", "겨울영상제", "어제파일럿"은 다른 말이다
_ENDS = r"(?:\s*파일|문서)?들?(?:을|를|은|는|이|가|만|도|의|중에서|중에|중의|중|가운데에서|가운데)?(?=\s|$)"
_GLUED = rf"(?:{_ANY_KIND}|파일){_ENDS}"
# 날짜 바로 뒤는 띄어 쓴 곳이거나, 붙여 쓴 동사와 종류다("3월사진", "어제받은파일"). "쓴"은 "쓴맛"과 가르려고 뒤까지 본다
_GLUED_VERB = "|".join(words.replace("|쓴|", "|") for words in _VERBS.values()) + rf"|쓴(?=\s|$|글|것|거|\S*서{_ENDS}|{_GLUED})"
_DATE = re.compile(rf"""(?<!\S)(?P<date>
      {_amount_words("ago")}\s*전
    | (?:최근|지난)\s*{_amount_words("last")}(?:\s*(?:간|동안))?
    | (?P<week>이번|지난|저번)\s*주(?:\s*(?P<weekday>[월화수목금토일])요일)?
    | (?P<month>이번|지난|저번)\s*달(?:\s*(?P<monthday>\d{{1,2}})\s*일)?
    | (?P<year>재작년|작년|지난\s*해|올해|\d{{4}}\s*년)(?:\s*(?P<ymonth>\d{{1,2}})\s*월(?:\s*(?P<yday>\d{{1,2}})\s*일)?|\s*(?P<yseason>{_SEASON})철?)?
    | (?P<which>이번|지난|저번|올)\s*(?P<season>{_SEASON})철?
    | (?P<past>지난\s*)?(?P<bare>\d{{1,2}})\s*월(?:\s*(?P<bareday>\d{{1,2}})\s*일)?
    | (?P<day>오늘|어제|어저께|그제|그저께)
    | (?P<recent>최근)
    )(?:에는|에)?(?=\s|$|{_GLUED_VERB}|{_GLUED})""", re.VERBOSE | re.IGNORECASE)
_AFTER = re.compile(rf"\s*(?:{_VERB}|(?P<unknown>{_NEVER_KNOWN}))(?=\s|$|(?:{_ANY_KIND}|파일|것|거))", re.IGNORECASE)
_BEFORE = re.compile(rf"(?<!\S)(?:{_VERB}|(?P<unknown>{_NEVER_KNOWN}))\s*$", re.IGNORECASE)

# 맨 끝의 낱말

_ASK = re.compile(r"(?:^|\s+)(?:찾아\s*줘|찾아\s*주세요|찾아|찾기|보여\s*줘|보여\s*주세요|보여|전부|모두|다|목록|좀)\s*$")
_TAIL = r"들?(?:을|를|은|는|이|가|만)?$"
_KIND = [(kind, re.compile(rf"(?<!\S)(?:{kind.words})(?P<file>\s*(?:파일|문서))?{_TAIL}", re.IGNORECASE)) for kind in KINDS]
_KIND_GLUED = [(kind, re.compile(rf"(?<=[가-힣])(?:{kind.words}){_TAIL}")) for kind in KINDS if kind.label in ("사진", "영상", "녹음", "문서")]
_FILE = re.compile(rf"(?<!\S)파일{_TAIL}")
_THING = re.compile(r"(?<!\S)(?:것|거)(?:들|를|을|만)*$")
_PAPER = re.compile(rf"(?<!\S)(?:\S{{2,}}(?<!에)(?<!로)서|\S*(?:회의록|영수증|자료|리포트|레포트|노트|메모)){_TAIL}")
# "어제 받은 파일 중 청구서": 날짜 바로 뒤의 파일이나 종류 가운데 무엇. "청구서 파일"과 같은 말이다
_AMONG = re.compile(rf"^(?P<all>파일|(?:{_ANY_KIND})(?:\s*파일)?)들?\s*(?:중|가운데)(?:에서|에|의)?\s+(?P<one>\S+(?:\s\S+)?)$", re.IGNORECASE)
_FILLER = {"내", "제", "그", "모든", "전체", "좀", "다"}


def read(text: str, now: datetime | None = None) -> Reading | None:
    """알아들은 것이 없으면 None. `now`는 이 컴퓨터의 시각(시험에서는 고정한다). 풀이하다 오류가 나도 None이다: 검색은 전처럼 된다."""
    try:
        return _read(text, now or datetime.now())
    except Exception:  # noqa: BLE001
        log.exception("reading dates in the query failed")
        return None


def _read(text: str, now: datetime) -> Reading | None:
    whole = _squeeze(search_text.normalized(text))
    whole = _unasked(whole)
    dates = list(_DATE.finditer(whole))
    found = _dated(whole, dates[0], now) if len(dates) == 1 else None
    if found is None:
        return _by_kind(whole)
    if found == "unknown":
        return None
    before, after, span, spoken, relative, by, verb = found
    left = _unasked(_squeeze(f"{before} {after}"))
    if (among := _AMONG.match(left)) and not _THING.search(among["one"]):
        cut, left = left[:among.start("one")].strip(), f"{among['one']} {among['all']}"
        kind, explicit, left = _head(left)
    else:
        whole_left = left
        kind, explicit, left = _head(left)
        cut = whole_left[len(left):].strip()
    thing = _THING.search(left) if kind is None else None
    any_file = _FILE.search(left) if kind is None else None
    if kind is None and any_file:
        cut, left = any_file[0], left[:any_file.start()].strip()
    elif thing and (verb or _BEFORE.search(left[:thing.start()].strip())):
        left = left[:thing.start()].strip()
    else:
        thing = None
    if verb is None and (kind or any_file or thing) and (late := _BEFORE.search(left)):
        if late["unknown"]:
            return None
        by, verb, left = _which(late), late[0].strip(), left[:late.start()].strip()
    left = _meant(left)
    named = _bare(kind, cut, left)
    if kind is not None and kind.label == "코드" and left and not explicit:
        return None                     # "지난달 받은 할인 코드"
    if not (kind or any_file or thing or _PAPER.search(left) or relative and not left):
        return _by_kind(whole)
    if by == TAKEN and kind is None:
        kind = CAMERA
    basis = {CREATED: "만들어진 날 기준", TAKEN: "찍은 날 기준"}.get(by, "")
    label = " · ".join(t for t in (spoken, kind.label if kind else "", basis) if t)
    key = " ".join(t for t in (dates[0]["date"], verb or "", kind.label if kind else "") if t)
    start, end = (datetime.combine(day, datetime.min.time()).timestamp() for day in span)
    if kind is None:
        return Reading(left, label, key, start, end, by)
    return Reading(left, label, key, start, end, by, kind,
                   undated=Reading(_without(whole, cut), kind.label, f"{key} -날짜", kind=kind),
                   unkinded=Reading(_squeeze(f"{left} {named}"), " · ".join(t for t in (spoken, basis) if t), f"{key} -종류", start, end, by))


def _bare(kind: Kind | None, said: str, left: str) -> str:
    """종류를 말한 곳("사진 파일을", "PDF 중에서")에서 종류의 낱말만. 남은 말에 이미 있으면 빈 글이다("작년 사진 중 고양이 사진")."""
    found = re.match(kind.words, said, re.IGNORECASE) if kind is not None and said else None
    return found[0] if found and found[0].casefold() not in left.casefold().split() else ""


def _without(text: str, said: str) -> str:
    """`text`에서 맨 뒤의 `said`를 뺀 말."""
    at = text.rfind(said) if said else -1
    return _squeeze(f"{text[:at]} {text[at + len(said):]}") if at >= 0 else text


def _squeeze(text: str) -> str:
    return " ".join(text.split())


def _unasked(text: str) -> str:
    """끝의 부탁하는 말을 뺀다. 그것뿐이면 그대로 둔다."""
    while (found := _ASK.search(text)) and found.start():
        text = text[:found.start()].strip()
    return text


def _meant(text: str) -> str:
    return "" if all(word in _FILLER for word in text.split()) or not search_text.words(text) else text


def _head(text: str) -> tuple[Kind | None, bool, str]:
    """(맨 끝이 말하는 종류, 분명히 썼는가("사진 파일", "이미지만"), 그 앞의 말)."""
    for kind, pattern in _KIND:
        if found := pattern.search(text):
            left = text[:found.start()].strip()
            only = text.endswith("만") and not (kind.label == "코드" and left)         # "할인 코드만"은 할인 코드를 찾는다
            return kind, bool(found["file"]) or only, left
    for kind, pattern in _KIND_GLUED:            # "가족사진": 종류를 알려 주지만 찾을 말이기도 하다
        if pattern.search(text):
            return kind, False, text
    return None, False, text


def _by_kind(text: str) -> Reading | None:
    """날짜 없이 종류만 말한 것."""
    kind, explicit, left = _head(text)
    if kind is None or left == text or kind.named:          # 발표자료는 날짜가 있을 때만 종류로 본다: 내용을 찾는 말이기도 하다
        return None
    left = _meant(left)
    if not (explicit or kind.plain and left):
        return None
    return Reading(left, kind.label, kind.label, kind=kind)


def _which(found: re.Match) -> str:
    return next(by for by in _VERBS if found[by])


def _dated(text: str, found: re.Match, now: datetime):
    """(앞의 말, 뒤의 말, (첫날, 마지막 날의 다음 날), 화면에 보일 날짜, 오늘에서 세는 날짜인가, 어느 날짜, 동사). 날짜로 볼 수 없으면 None,
    파일에 남지 않는 날짜를 물으면 "unknown"."""
    before, after = text[:found.start()].strip(), text[found.end():]
    if _CHANGES.match(after) or _OTHER.search(f"{before} | {after}"):
        return None
    span = _span(found, now.date())
    if span is None or span[0].year not in YEARS or span[1].year not in YEARS:
        return None
    by, verb = MODIFIED, None
    if said := _AFTER.match(after):
        if said["unknown"]:
            return "unknown"
        by, verb, after = _which(said), said[0].strip(), after[said.end():]
    relative = not (found["bare"] or (found["year"] or "0")[0].isdigit() and found["year"])
    return before, after.strip(), span, _spoken(_squeeze(found["date"]), found, span, now.date()), relative, by, verb


def _shift(day: date, months: int) -> date:
    """몇 달 앞뒤의 같은 날. 그 달에 그날이 없으면 말일."""
    month = day.year * 12 + day.month - 1 + months
    first = date(month // 12, month % 12 + 1, 1)
    return first.replace(day=min(day.day, (_month(first.year, first.month)[1] - first).days))


def _month(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year + month // 12, month % 12 + 1, 1)


def _whole(first: date, unit: str) -> tuple[date, date]:
    """그날이 든 달력의 하루, 한 주, 한 달, 한 해."""
    if unit == "day":
        return first, first + timedelta(1)
    if unit == "week":
        monday = first - timedelta(first.weekday())
        return monday, monday + timedelta(7)
    if unit == "month":
        return _month(first.year, first.month)
    return date(first.year, 1, 1), date(first.year + 1, 1, 1)


_UNITS = {"일": "day", "주": "week", "주일": "week", "달": "month", "개월": "month", "년": "year", "해": "year"}


def _amount(found: re.Match, name: str) -> tuple[int, str] | None:
    if words := found[name + "days"]:
        return (1, "week") if words == "일주일" else (_COUNT[words], "day")
    if found[name + "n"]:
        number = found[name + "n"]
        return _COUNT.get(number) or int(number), _UNITS[found[name + "unit"]]
    return None


def _back(today: date, number: int, unit: str) -> date:
    return today - timedelta(number * (7 if unit == "week" else 1)) if unit in ("day", "week") else \
        _shift(today, -number * (12 if unit == "year" else 1))


def _span(found: re.Match, today: date) -> tuple[date, date] | None:
    """[첫날, 마지막 날의 다음 날). 없는 날짜(2월 30일)면 None."""
    try:
        if ago := _amount(found, "ago"):
            return _whole(_back(today, *ago), ago[1]) if ago[0] else None
        if last := _amount(found, "last"):
            return (_back(today, *last) + timedelta(1), today + timedelta(1)) if last[0] else None
        if found["week"]:
            monday = _whole(today, "week")[0] - timedelta(0 if found["week"] == "이번" else 7)
            if found["weekday"]:
                return _whole(monday + timedelta("월화수목금토일".index(found["weekday"])), "day")
            return monday, monday + timedelta(7)
        if found["month"]:
            first = _shift(today.replace(day=1), 0 if found["month"] == "이번" else -1)
            return _whole(first.replace(day=int(found["monthday"])), "day") if found["monthday"] else _whole(first, "month")
        if found["year"]:
            word = found["year"]
            year = int(re.match(r"\d+", word)[0]) if word[0].isdigit() else today.year - {"올해": 0, "재작년": 2}.get(word, 1)
            if year not in YEARS:
                return None
            if found["yseason"]:
                return _season(year, found["yseason"]) if word != "올해" else _this_season(found["yseason"], today)
            if not found["ymonth"]:
                return _whole(date(year, 1, 1), "year")
            return _in_month(year, int(found["ymonth"]), found["yday"])
        if found["season"]:
            if found["which"] in ("이번", "올"):
                return _this_season(found["season"], today)
            return next(span for year in (today.year, today.year - 1, today.year - 2)        # 이미 끝난 것 가운데 가장 가까운 것
                        if (span := _season(year, found["season"]))[1] <= today)
        if found["bare"]:
            return _latest(found, today)
        if found["day"]:
            return _whole(today - timedelta({"오늘": 0, "어제": 1, "어저께": 1}.get(found["day"], 2)), "day")
        return today - timedelta(RECENT_DAYS - 1), today + timedelta(1)
    except (ValueError, OverflowError):
        return None


def _in_month(year: int, month: int, day: str | None) -> tuple[date, date]:
    return _whole(date(year, month, int(day)), "day") if day else _month(year, month)


def _season(year: int, name: str) -> tuple[date, date]:
    """그해에 시작한 계절: 2025년 겨울은 2025년 12월부터 2026년 2월까지다."""
    first = date(year, SEASONS[name], 1)
    return first, _shift(first, 3)


def _this_season(name: str, today: date) -> tuple[date, date]:
    """올해의 계절. 겨울은 지금이거나 바로 앞에 지나간 것이다: 1월에 말하는 "올겨울"은 작년 12월에 시작했다."""
    span = _season(today.year, name)
    return span if name != "겨울" or span[0] <= today else _season(today.year - 1, name)


def _latest(found: re.Match, today: date) -> tuple[date, date] | None:
    """해가 없는 "3월"과 "3월 5일": 이미 시작한 것 가운데 가장 가까운 것. "지난 3월"은 이번 달이 아니다. 2월 29일은 윤년까지 거슬러 간다."""
    month, day = int(found["bare"]), found["bareday"]
    if not 1 <= month <= 12:
        return None
    for year in range(today.year, today.year - 9, -1):
        try:
            span = _in_month(year, month, day)
        except ValueError:
            continue
        if span[0] <= today and not (found["past"] and span[1] > today):
            return span
    return None


def _spoken(said: str, found: re.Match, span: tuple[date, date], today: date) -> str:
    """ "지난달(12월 1~31일)". 해를 말하지 않은 "3월"과 오래된 날짜에는 해를 함께 적는다."""
    first, last = span[0], span[1] - timedelta(1)
    season = found["season"] or found["yseason"]
    if found["year"] and found["year"][0].isdigit() and not season:
        return said
    if (first, last) == (date(first.year, 1, 1), date(first.year, 12, 31)):
        return f"{said}({first.year}년)"
    if found["recent"]:
        said = f"최근 {RECENT_DAYS}일"
    year = f"{first.year}년 " if season or found["bare"] or found["year"] or (today - first).days > 183 else ""
    text = f"{year}{first.month}월 {first.day}"
    if first == last:
        text += "일"
    elif (first.year, first.month) == (last.year, last.month):
        text += f"~{last.day}일"
    else:
        text += f"일~{f'{last.year}년 ' if season and last.year != first.year else ''}{last.month}월 {last.day}일"
    return f"{said}({text})"
