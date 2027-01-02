"""하이브리드 검색: 뜻(EmbeddingGemma 2 벡터) + 단어(FTS5). 원본 Searcher.swift를 옮겼다.
코드 색인(code.sqlite)의 검색기(`code=True`)만 원본의 코드 동작을 쓴다: 이름은 한 구절로 찾고, 단어 가중치는
CODE_WORD_WEIGHT, 결과마다 열 줄(focus)과 코드 문맥을 정한다. 일반 검색의 점수·setsScale은 그대로다.

- 뜻: 모든 벡터와 코사인 → 모달(text/image)별 평균을 빼고 전체 표준편차로 나눈 z → 파일별 최고 구간
- 단어: 검색어의 단어를 FTS5로 찾고, 파일마다 검색어 단어 중 몇 %가 있는지(coverage)
- 점수 = 뜻 가중치 × max(z, 0) + 단어 가중치 × coverage^1.5 (+ 질의가 말한 종류면 1)
- 후보: z ≥ 2(눈에 띄는 뜻) 또는 단어 절반 이상
- 받아쓴 문장(transcripts.py)은 위의 점수에 섞지 않고 따로 매긴다(Spoken). 녹음의 점수 = max(위의 점수, 가장 잘 맞는 문장의 점수)
  이므로 받아쓴 내용이 없는 파일의 점수와 순서는 달라지지 않는다.
"""

from __future__ import annotations

import functools
import json
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np

from . import code as code_files
from . import pathkey, saying, search_text, transcripts
from .indexer import BIG_PDF_PAGES, DOC_STEP, PDF_STEP
from .media import FRAME_INTERVAL, MAX_FRAMES
from .store import CURRENT_TRANSCRIPTS, DIM, ODD, IndexStore

WORD_WEIGHT = 2.0
# 코드의 단어는 어디에나 있다("app", "running"): 원본이 실제 코드 평가(2026-10-09, 27개 질의)로 정한 값. 코드 색인에만.
CODE_WORD_WEIGHT = 1.0
Z_GATE = 2.0
# 눈금(평균과 표준편차)을 구할 구간이 이보다 적으면 평범한 글로 채워서도 잰다(Searcher._meaning). 구간 n개에서 나올 수 있는 가장 큰 z는 √(n−1)이라
# 네 개까지는 아무리 잘 맞아도 Z_GATE를 넘지 못하고, 몇십 개까지도 잘 맞는 것 자신이 눈금을 벌려 놓는다(results/small-index.json).
ENOUGH = 60
# 엑셀과 파워포인트의 짧은 조각(슬라이드 한 장)은 말 한 마디만 비슷해도 점수가 높아, 긴 글의 정답을 밀어낸다. 그런 조각은 이어진 조각들의 묶음
# (office.AROUND)으로 잰 점수를 이 비율로 섞어 파일의 차례를 정한다. 보여 주는 자리는 조각의 점수로 고른다(docs/architecture.md 2.4.23)
AROUND = .5
ORDINARY = Path(__file__).parent / "assets" / "ordinary.npz"      # scripts/make_ordinary.py
# 받아쓴 문장의 뜻 점수가 이 이상이어야 그 녹음을 찾은 것으로 본다. 한 시간 녹음이면 문장이 수백 개라 그중 가장 높은 값은 우연히도 커진다:
# 두 시간 반 분량의 녹음을 함께 두고 문서를 찾는 질문 29개에서, 찾던 문서가 다섯 결과 밖으로 밀려나지 않는 가장 낮은 값(2027-01-01).
# 따로 둔 질문 32개에서도 찾던 파일은 모두 남고, 찾던 것이 아닌 파일 하나가 밀려났다(results/transcripts-pc.json).
SPEECH_GATE = 4.0
# 이미 찾은 녹음에서 순간으로 보여 줄 문장. 순위에는 쓰지 않는다. 소리 창의 기준(Z_GATE)과 비슷한 수의 순간이 나오는 값이다.
SPEECH_MOMENT_GATE = 3.0
# 따로 찾은 키워드 둘이 이만큼(초)까지 떨어져 나오면 함께 나온 것으로 본다 (scene_gap)
TOGETHER = 12.0
# 함께 나오는 곳을 처음 보일 때, 뒤에 나오는 것보다 이만큼(초)까지만 앞에서 시작한다 (_spot)
LEAD = 5.0
# 여러 키워드를 따로 찾을 때 뜻으로 나온 것으로 세는 기준. 나온 키워드의 수로 차례를 정하므로, 조금 비슷할 뿐인 장면 하나가 파일을 맨 위로 올린다.
# 장면이 수백 개인 긴 영상은 어느 키워드에나 그런 것이 하나쯤 있다: Z_GATE로 세면 새 질문 50개에서 찾던 파일이 1위인 것이 22개, 이 값이면 40개다.
# 대신 있는 키워드를 빠뜨리는 일이 9%에서 12%로 는다(results/keywords-ways.json). 글자가 맞은 것과 말한 것을 세는 기준은 그대로다.
EACH_GATE = 3.0
# 벡터가 있는 구간이 적으면 잘 맞은 것 자신이 눈금을 벌려 z가 3까지 오르기 어렵다(ENOUGH). 앞의 수까지는 Z_GATE로 세고, 뒤의 수까지 서서히 올린다:
# 한 곳에서 바꾸면 파일 하나를 더 읽었을 때 1위가 다섯에 하나꼴로 바뀐다. 이미 본 질문으로만 정했다(docs/architecture.md).
EACH_GROWS = (30, 150)
BLOCK_ROWS = 16384

STOPWORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "with", "and", "or", "my", "me", "that", "this",
    "these", "those", "from", "about", "where", "what", "which", "who", "when", "is", "was", "are", "were", "be",
    "it", "its", "some", "any", "find", "show", "file", "files", "photo", "photos", "picture", "image", "images",
    "screenshot", "screenshots", "video", "videos", "pdf", "document", "documents", "recording",
    # 한국어 (원본은 벵골어·아랍어; 이 PC 사용자를 위해 한국어로 바꿈)
    "그", "이", "저", "것", "및", "또는", "에서", "있는", "관한", "대한", "찾아줘", "찾기", "보여줘",
    "사진", "이미지", "그림", "스크린샷", "캡처", "화면", "문서", "파일", "영상", "동영상", "녹음",
}

KIND_WORDS = {
    "screenshot": "screenshot", "screenshots": "screenshot", "photo": "image", "photos": "image",
    "picture": "image", "pictures": "image", "image": "image", "images": "image", "pdf": "pdf", "pdfs": "pdf",
    "paper": "pdf", "papers": "pdf", "document": "doc", "documents": "doc", "note": "doc", "notes": "doc",
    "video": "video", "videos": "video", "clip": "video", "movie": "video", "audio": "audio", "song": "audio",
    "podcast": "audio", "voice": "audio", "sound": "audio", "recording": "audio",
    "영상": "video", "동영상": "video", "비디오": "video", "녹음": "audio", "음성": "audio", "노래": "audio",
    "오디오": "audio",
    "스크린샷": "screenshot", "캡처": "screenshot", "사진": "image", "이미지": "image", "그림": "image",
    "문서": "doc", "메모": "doc", "노트": "doc",
}


@dataclass
class Moment:
    """영상·녹음에서 검색한 것이 나온 구간(초). frame은 장면이 이어진 동안이고, audio는 30초 창이라 그 안 어디쯤인지는 모른다.
    speech는 받아쓴 문장 하나를 말한 동안이다. capture는 캡처와 같은 장면이 이어진 동안이다."""
    start: float
    end: float
    kind: str       # "frame" | "audio" | "speech" | "capture"
    text: str = ""  # speech: 그 문장


@dataclass
class Hit:
    path: str
    kind: str
    score: float
    z: float | None
    cosine: float | None
    keyword_rank: int | None
    segment: str
    segment_id: int
    loc: float | None
    excerpt: str | None
    info: dict
    loc_end: float | None = None
    focus: int | None = None                         # 코드: 열 줄 (정의 줄이나 검색어가 든 첫 줄)
    context: list[tuple[int, str]] | None = None     # 코드: 보여 줄 (줄 번호, 줄)
    moments: list[Moment] = field(default_factory=list)     # 영상·녹음: 기준을 넘은 모든 구간 (시각 순)
    body: str | None = None                          # 문서·코드: 찾은 묶음의 원문 (미리보기)
    named: bool = False                              # 파일 이름만 맞았다: 내용은 맞지 않았거나, 읽지 못했거나 아직 읽지 않았다
    sure: bool = True                                # 캡처로 찾기: 거짓이면 비슷할 뿐 같은 장면인지 확실하지 않다
    listed: bool = False                             # 알아들은 날짜와 종류에 맞는 파일 안에서 찾았다 (NameHit.listed)
    parts: list[Part] = field(default_factory=list)  # 여러 가지를 따로 찾았을 때: 키워드마다 찾은 것, 입력한 차례로 (search_each)
    spots: list[Spot] = field(default_factory=list)  # 그 가운데 둘 이상이 함께 나오는 곳 (시각 순)


@dataclass
class Part:
    """따로 찾은 키워드 하나와, 이 파일에서 그것만으로 찾은 결과. 나오지 않았으면 hit이 없다."""
    word: str
    hit: Hit | None = None

    @property
    def moments(self) -> list[Moment]:
        return self.hit.moments if self.hit is not None else []


@dataclass
class Spot:
    """둘 이상의 키워드가 함께 나오는 곳."""
    at: float                 # 미리보기가 이동할 시각
    start: float
    end: float
    words: tuple[int, ...]    # 함께 나온 키워드의 번호


# 한국어 검색어 끝의 조사. 문서 쪽은 접두어 검색("청구서*" → "청구서를")으로 맞추지만, 검색어에 조사가 붙으면
# ("비용은") 조사 없는 문서 단어("비용")를 못 찾는다. 긴 것부터 떼고, 두 글자 이상 남을 때만 뗀다.
KO_PARTICLES = ("에서는", "으로는", "에게서", "에서", "에게", "으로", "까지", "부터", "처럼", "보다", "은", "는", "이",
                "가", "을", "를", "에", "의", "도", "와", "과", "로", "만")


# 이 조사들은 낱말의 끝 글자이기도 하다: "고양이"는 고양에 '이'가 붙은 말일 수도, 그 자체가 한 낱말일 수도 있다
NOUN_ENDINGS = frozenset("이가에의도와과로만")
# 그런 낱말은 입력한 그대로(1)를 먼저 찾고, 조사를 뗀 말은 홀로 쓰였거나 조사나 '-이다'가 붙었을 때("고양", "고양의", "고양에서는", "고양입니다")
# 보조로 본다. 다른 글자가 더 붙은 말("고양시")은 다른 낱말일 수 있어 그것만으로는 결과가 되지 않는다(0.5 미만).
BARE, LONGER = 0.9, 0.4
ENDINGS = ("", *saying.PARTICLES, *saying.DOUBLED, *saying.COPULA)


def strip_particle(word: str) -> str:
    if not search_text.inflects(word):
        return word
    for particle in KO_PARTICLES:
        if word.endswith(particle) and len(word) - len(particle) >= 2:
            return word[: -len(particle)]
    return word


def terms(text: str) -> list[str]:
    seen: set[str] = set()
    out = []
    for word in search_text.words(text):
        word = strip_particle(word)
        if len(word) >= 2 and word not in STOPWORDS and word not in seen:
            seen.add(word)
            out.append(word)
    return out


def doubtful(text: str) -> dict[str, str]:
    """조사를 뗐지만 조사가 아닐 수도 있는 낱말: 뗀 꼴 → 입력한 그대로."""
    typed = search_text.words(text)
    out = {}
    for word in typed:
        stem = strip_particle(word)
        if len(word) - len(stem) == 1 and word[-1] in NOUN_ENDINGS and stem not in typed:
            out.setdefault(stem, word)
    return out


def patterns(words: list[str], prefix_last: bool = False) -> list[str]:
    return [f'"{w}"' + ("*" if (prefix_last and i == len(words) - 1) or search_text.inflects(w) else "")
            for i, w in enumerate(words)]


def is_lookup(words: list[str]) -> bool:
    """코드·번호("INV-4821", "4815162342")로만 된 검색어: 단어를 두 배, 뜻을 절반으로."""
    return bool(words) and all(any(c.isdigit() for c in w) and (any(c.isalpha() for c in w) or len(w) >= 4)
                               for w in words)


def kind_hints(text: str) -> set[str]:
    hints = set()
    for word in search_text.words(text):
        kind = KIND_WORDS.get(word)
        if kind is None:
            kind = next((k for key, k in KIND_WORDS.items()
                         if search_text.inflects(key) and len(key) >= 2 and word.startswith(key)), None)
        if kind:
            hints.add(kind)
    return hints


def meaning(scores: np.ndarray, modality: np.ndarray, sets_scale: np.ndarray | None = None) -> np.ndarray:
    centered, mean, deviation = spread(scores, modality, sets_scale)
    return (centered - mean) / deviation


def spread(scores: np.ndarray, modality: np.ndarray,
           sets_scale: np.ndarray | None = None) -> tuple[np.ndarray, float, float]:
    """원본 Searcher.meaning과 같은 식:
        c = 코사인 − (그 모달의 평균, 단 모달이 20개 미만이면 전체 평균)
        z = (c − mean(c)) / max(std(c), 0.02)
    작은 모달이 섞이면 mean(c)가 0이 아니므로 마지막에 한 번 더 중심을 맞춘다(원본도 같다).
    평균과 표준편차는 `sets_scale`인 행에서만 구한다: 긴 파일의 뒷부분(나중 단계에서 읽은 페이지·청크)은 점수는 받지만
    척도를 움직이지 않는다. 책 한 권의 수백 쪽이 모든 검색의 텍스트 평균을 끌어내리지 않게 (원본 setsScale)."""
    scale = np.ones(len(scores), bool) if sets_scale is None else sets_scale
    if not scale.any():
        scale = np.ones(len(scores), bool)
    overall = float(scores[scale].mean()) if len(scores) else 0.0
    centered = scores.astype(np.float64).copy()
    for m in np.unique(modality):
        mask = modality == m
        counted = mask & scale
        centered[mask] -= scores[counted].mean() if counted.sum() >= 20 else overall
    deviation = max(float(centered[scale].std()), 0.02)
    return centered, centered[scale].mean(), deviation


@functools.cache
def ordinary() -> np.ndarray:
    """주제가 없는 평범한 글 ENOUGH개의 벡터."""
    with np.load(ORDINARY) as saved:
        return saved["vectors"].astype(np.float32)


def join_moments(pieces: list[tuple[str, float, float]]) -> list[Moment]:
    """(구간 종류, 시작, 끝) 조각들을 종류마다 이어진 것끼리 합쳐 시각 순으로. 장면의 끝은 다음 장면의 시작이고 소리 창은 5초씩
    겹치므로, 시작이 앞 구간의 끝을 넘지 않으면 이어진 것이다. 장면과 소리는 정확한 정도가 달라 서로 합치지 않는다."""
    out: list[Moment] = []
    last: dict[str, Moment] = {}
    for kind, start, end in sorted(pieces, key=lambda p: (p[1], p[0])):
        before = last.get(kind)
        if before is not None and start <= before.end + 0.05:
            before.end = max(before.end, end)
            continue
        last[kind] = Moment(start, max(start, end), kind)
        out.append(last[kind])
    return out


@dataclass
class _Heard:
    """검색 한 번에서 한 파일의 받아쓴 문장들."""
    score: float              # 이 녹음을 찾은 것으로 볼 문장이 없으면 -inf (순위에 쓰지 않는다)
    best: int                 # Spoken의 행 번호
    said: int                 # 검색어의 단어를 모두 말한 문장이 있으면 2, 뒤에 다른 말을 붙여 쓴 것("3시30분")뿐이면 1, 없으면 0
    rows: list[tuple[int, float]]     # 찾은 문장 모두(행 번호, 점수): 뜻이 순간의 기준을 넘었거나, 검색어의 단어가 모두 들었다


class Spoken:
    """받아쓴 문장의 검색. 벡터와 단어 색인을 문서·그림과 따로 둔다.

    뜻: z = (문장 코사인 − 평범한 문장들의 평균 코사인 − 전체의 치우침) / 전체의 표준편차. 뒤의 둘은 그 검색에서 문서·그림·소리에 쓴 값이라
    같은 눈금이 되고, 평범한 문장을 빼므로 받아쓴 녹음이 하나뿐이어도 부풀지 않는다(results/u1-asr2.json의 '전사 채널').
    단어: 검색어의 단어가 한 문장에 모두 있을 때만 후보가 된다. 절반만 맞아도 넣으면 흔한 단어 하나로 긴 녹음이 문서 검색마다 끼어든다.
    무엇을 말한 것으로 볼지는 saying.py가 정한다. 문서의 단어 찾기(terms)와 달리 한 글자 단어도 보고 띄어쓰기는 보지 않는다.
    순서: 검색어를 말한 녹음이 있으면, 말하지 않고 뜻만 비슷한 문장의 녹음은 그보다 위에 오지 않는다. 짧은 문장은 뜻 점수가 높게 나와
    ("빙판"에 "완전 냉동.") 점수만으로는 앞선다(results/transcripts-rank.json). 뒤에 다른 말을 붙여 쓴 것("3시"에 "3시30분")도 통째로 말한
    녹음보다 위에 오지 않는다."""

    def __init__(self, store: IndexStore):
        rows = store.db.execute(
            f"""SELECT l.id, l.file, l.start, l.stop, CASE WHEN {ODD} THEN NULL ELSE l.vec END FROM {CURRENT_TRANSCRIPTS} JOIN lines l ON l.file = t.file
                ORDER BY l.id""").fetchall() if store.has_transcripts() else []
        self.store = store
        self.line = np.array([r[0] for r in rows], np.int64)
        self.file = np.array([r[1] for r in rows], np.int64)
        self.span = np.array([[r[2] for r in rows], [r[3] for r in rows]], np.float64).T      # 시작과 끝 (초)
        self.voiced = np.array([r[4] is not None for r in rows], bool)
        self.matrix = np.zeros((len(rows), DIM), np.float16)
        for i, r in enumerate(rows):
            if r[4] is not None:
                self.matrix[i] = np.frombuffer(r[4], np.float16)
        del rows
        self.lines = saying.Lines([body for _, body in part] for part in self._bodies(range(len(self)), 1000))
        self.background = transcripts.background(store) if len(self) else None
        # 문장이 있고 다 받아쓴 파일. 소리는 있어도 말이 없는 파일(연주)은 넣지 않는다
        self.done = {file for (file,) in store.db.execute(
            f"SELECT t.file FROM {CURRENT_TRANSCRIPTS} WHERE t.state = 'done'")} & set(self.file.tolist()) if len(self) else set()

    def __len__(self) -> int:
        return len(self.line)

    def search(self, vector: np.ndarray | None, scale: tuple[float, float], words: list[saying.Word],
               weights: tuple[float, float], allowed) -> dict[int, _Heard]:
        meaning_weight, words_weight = weights
        z = np.full(len(self), -np.inf)
        if vector is not None and self.background is not None:
            mean, deviation = scale
            z = np.empty(len(self), np.float64)
            for start in range(0, len(self), BLOCK_ROWS):
                block = self.matrix[start:start + BLOCK_ROWS].astype(np.float32)
                z[start:start + len(block)] = block @ vector
            z = (z - float(self.background @ vector) - mean) / deviation
            z[~self.voiced] = -np.inf
        close = z >= SPEECH_MOMENT_GATE
        share, (worded, exact, listed) = np.zeros(len(self)), np.zeros((3, len(self)), bool)
        if words:
            needed = np.array([word.counts for word in words])
            said, whole = self._said(words, needed, close)
            worded = listed = said[needed].all(axis=0)
            exact = whole[needed].all(axis=0)
            asked = needed | np.array([word.article for word in words])
            if not any(allowed(int(file)) for file in np.unique(self.file[worded & said[asked].all(axis=0)])):
                asked = needed            # "a"까지 말한 문장이 없다: 관사로 본다
            share = said[asked].mean(axis=0)
            # 통째로 말한 문장이 있는 녹음은 그 문장으로만 매긴다. 붙여 쓴 문장도 찾은 문장으로는 보인다
            strict = np.isin(self.file, self.file[exact])
            share, worded = np.where(strict, whole[asked].mean(axis=0), share), np.where(strict, exact, worded)
        counts = (z >= SPEECH_GATE) | worded
        out: dict[int, _Heard] = {}
        scores = meaning_weight * np.maximum(z, 0) + words_weight * share ** 1.5
        for row in np.flatnonzero(close | listed):
            file, row, score = int(self.file[row]), int(row), float(scores[row])
            if file not in out:
                if not allowed(file):
                    continue
                out[file] = _Heard(float("-inf"), row, 0, [])
            heard = out[file]
            heard.rows.append((row, score))
            if counts[row] and score > heard.score:
                heard.score, heard.best = score, row
        for level, rows in ((1, worded & (share == 1)), (2, exact & (share == 1))):
            for file in set(self.file[rows].tolist()) & out.keys():
                out[file].said = level
        return out

    def _bodies(self, rows: Sequence[int], size: int = 500) -> Iterator[list[tuple[int, str]]]:
        """문장의 번호와 글을 몇백 개씩. 그 사이 지워진 문장의 글은 비어 있다."""
        for start in range(0, len(rows), size):
            part = rows[start:start + size]
            lines = self.line[part].tolist()
            # 이어진 번호는 범위로 읽는 편이 두 배 빠르다
            close = lines[-1] - lines[0] < 2 * len(lines)
            found = dict(self.store.db.execute(
                f"SELECT rowid, body FROM lines_fts WHERE rowid {'BETWEEN ? AND ?' if close else 'IN (' + ','.join('?' * len(lines)) + ')'}",
                (lines[0], lines[-1]) if close else lines))
            yield [(row, found.get(line, "")) for row, line in zip(part, lines)]

    def _said(self, words: list[saying.Word], needed: np.ndarray, close: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(말한 단어, 통째로 말한 단어). 단어마다 한 줄, 문장마다 한 칸. 붙여 쓴 것도 찾는 단어가 없으면 둘은 같은 배열이다."""
        looks = [self._look(words, whole) for whole in ((False, True) if any(word.open for word in words) else (False,))]
        # 단어로든 뜻으로든 후보가 되는 문장 가운데 확실하지 않은 것만 글을 읽어 본다
        unclear = [(close | maybe[needed].all(axis=0)) & (maybe & ~sure).any(axis=0) for maybe, sure in looks]
        for part in self._bodies(np.flatnonzero(np.logical_or.reduce(unclear)).tolist()):
            for row, body in part:
                for whole, (_, sure) in enumerate(looks):
                    if unclear[whole][row]:
                        sure[list(saying.said(body, words, bool(whole))), row] = True
        return looks[0][1], looks[-1][1]

    def _look(self, words: list[saying.Word], whole: bool) -> tuple[np.ndarray, np.ndarray]:
        """(말했을 수도 있는 문장, 확실히 말한 문장), 단어마다 한 줄. 영어는 다른 꼴("design"과 "designed")로 말한 것도 단어 색인이 어간으로 찾는다."""
        maybe, sure = self.lines.look(words, whole)
        for number, word in enumerate(words):
            if word.counts and word.forms[0].isascii() and word.forms[0].isalpha():
                lines = np.array([line for (line,) in self.store.db.execute(
                    "SELECT rowid FROM lines_fts WHERE lines_fts MATCH ?", (f'"{word.forms[0]}"',))], np.int64)
                rows = np.searchsorted(self.line, lines)
                rows = rows[(rows < len(self)) & (self.line[np.minimum(rows, len(self) - 1)] == lines)]
                maybe[number, rows] = sure[number, rows] = True
        return maybe, sure

    def text(self, row: int, query: str) -> str | None:
        """찾은 단어를 search_text의 OPEN, CLOSE로 감싼 문장. 그 사이 지워졌거나 다른 문장이 되었으면 None (Searcher._still_there와 같은 이유)."""
        found = self.store.db.execute("SELECT file, start, vec, text FROM lines WHERE id = ?", (int(self.line[row]),)).fetchone()
        vec = self.matrix[row].tobytes() if self.voiced[row] else None
        if found is None or found[:3] != (int(self.file[row]), self.span[row, 0], vec):
            return None
        marked = self.store.db.execute(
            "SELECT highlight(lines_fts, 0, ?, ?) FROM lines_fts WHERE lines_fts MATCH ? AND rowid = ?",
            (search_text.OPEN, search_text.CLOSE, query, int(self.line[row]))).fetchone() if query else None
        return marked[0] if marked else search_text.unmarked(found[3])

    def moments(self, rows: list[int]) -> list[Moment]:
        out = []
        for start in range(0, len(rows), 500):
            part = {int(self.line[row]): row for row in rows[start:start + 500]}
            for line, file, begin, text in self.store.db.execute(
                    f"SELECT id, file, start, text FROM lines WHERE id IN ({','.join('?' * len(part))})", list(part)):
                row = part[line]
                if (file, begin) == (int(self.file[row]), self.span[row, 0]):
                    out.append(Moment(*self.span[row].tolist(), "speech", text))
        return out


def spoken_words(text: str, prefix_last: bool, nouns: set[str]) -> list[saying.Word]:
    """받아쓴 문장에서 찾을 단어. `nouns`: 조사가 붙은 말이 아니라 그 자체가 낱말인 것."""
    return [replace(word, bare="") if word.forms[0] in nouns else word
            for word in saying.query_words(text, STOPWORDS, strip_particle, NOUN_ENDINGS, prefix_last)]


def with_speech(windows: list[tuple[str, float, float]], spoken: list[Moment]) -> list[Moment]:
    """장면·소리 창과 문장을 시각 순으로. 30초 소리 창 안에서 문장도 찾았으면 그 창은 뺀다: 문장이 더 정확한 자리를 안다."""
    left = [(kind, start, end) for kind, start, end in windows
            if kind != "audio" or not any(m.start < end and m.end > start for m in spoken)]
    return sorted([*join_moments(left), *spoken], key=lambda m: (m.start, m.kind))


def look_at(hit, duration: float) -> float:
    """결과를 고르면 미리보기가 처음 보일 시각."""
    if together := getattr(hit, "spots", None):          # 가장 많은 키워드가 함께 나오는 곳. 같으면 먼저 나오는 곳
        return max(together, key=lambda spot: (len(spot.words), -spot.at)).at
    moments = getattr(hit, "moments", None) or []
    if hit.segment == "speech" and hit.loc is not None:
        return float(hit.loc)              # 목록에 보인 그 문장부터
    if hit.segment == "capture" and hit.loc is not None:       # 가장 똑같은 장면. 여러 번 나왔어도 그 구간으로 간다
        inside = [moment for moment in moments if moment.start <= hit.loc <= moment.end]
        return max(float(hit.loc), shown_at(inside[0], duration) if inside else 0.0)
    return shown_at(moments[0], duration) if moments else 0.0


def shown_at(moment: Moment, duration: float) -> float:
    """미리보기가 이동할 시각. 색인의 장면은 `step`초 구간마다 한 장이고 그 그림은 구간의 가운데쯤에서 나온다(ffmpeg의 fps 필터가
    가까운 장면으로 반올림한다): 구간의 시작으로 가면 찾은 장면 바로 앞이 보일 수 있다. 소리는 구간의 처음부터 듣는다."""
    if moment.kind == "capture":          # 바뀐 시각을 1초쯤 어긋나게 알 수 있어 조금 안쪽으로 간다
        return moment.start + min(1.0, (moment.end - moment.start) / 2)
    if moment.kind != "frame":
        return moment.start
    step = max(FRAME_INTERVAL, duration / MAX_FRAMES)
    return moment.start + min(step, moment.end - moment.start) / 2


@dataclass
class _Ranked:
    """한 가지를 찾은 파일들과 그 점수, 결과 줄을 만들 때 다시 볼 것 (Searcher._rank)."""
    text: str
    query: str                # FTS로 찾은 말. 비었으면 찾을 단어가 없다
    words: list[str]
    name: list[str] | None    # 코드의 이름
    z: np.ndarray | None
    z_gate: float
    best: dict[int, tuple[float, float, int]]
    keyword: dict[int, int]
    heard: dict[int, _Heard]
    written: dict[int, float]
    scored: dict[int, float]
    attached: dict[int, float]
    spoken_pats: list[str]
    written_in: _Written | None = None       # 단어로 찾은 구간 모두 (search_each)

    def order(self) -> list[int]:
        return [f for f, _ in sorted(self.scored.items(), key=lambda kv: (-kv[1], -self.attached.get(kv[0], 0), kv[0]))]


TIMED = frozenset({"audio", "video"})
WHOLE = frozenset({"image", "screenshot"})
PAGED = frozenset({"page", "page_image", "chunk"})


def each_gate(rows: int) -> float:
    """구간이 `rows`개인 색인에서 여러 키워드를 따로 찾을 때, 뜻으로 나온 것으로 세는 기준."""
    few, many = EACH_GROWS
    return Z_GATE + (EACH_GATE - Z_GATE) * min(max((rows - few) / (many - few), 0.0), 1.0)


def scene_gap(duration: float) -> float:
    """두 장면이 이만큼(초)까지 떨어져 있으면 함께 나온 것으로 본다. 긴 영상은 장면을 드문드문 보므로 그 간격의 두 배까지 넓힌다. 말과 소리는 길이와
    상관없이 빠짐없이 들으므로, 둘 가운데 하나라도 장면이 아니면 언제나 TOGETHER다."""
    return max(TOGETHER, 2 * max(FRAME_INTERVAL, duration / MAX_FRAMES))


@dataclass
class _Met:
    """`_meet`의 답. 앞의 셋은 일마다, 뒤의 셋은 파일마다."""
    order: np.ndarray         # 구간이 열리고(번호) 닫히는(번호 + 구간의 수) 일을 시각 순으로
    count: np.ndarray         # 그 일 뒤에 나와 있는 키워드의 수
    tops: np.ndarray          # 둘 이상이 이어서 나와 있는 동안마다, 가장 많이 모인 첫 일의 자리
    near: np.ndarray          # 가장 많이 모인 수
    times: np.ndarray         # 둘 이상이 이어서 나와 있는 동안의 수
    apart: np.ndarray         # 가장 많이 모였을 때, 먼저 것이 끝나고 뒤의 것이 시작하기까지 (초). 겹치면 0


def _meet(file: np.ndarray, number: np.ndarray, start: np.ndarray, end: np.ndarray, gap: float, files: int = 1) -> _Met:
    """나온 구간마다의 (파일의 번호, 키워드의 번호, 시작, 끝) → `gap` 안에 함께 나온 것. 순위(_together)와 미리보기의 자리(spots)가 함께 쓴다.
    구간을 앞뒤로 gap의 절반씩 늘리면, 서로 gap 안에 있는 것은 모두 겹치는 때가 있다."""
    rows = np.arange(len(file))
    who, closes = np.concatenate([rows, rows]), np.repeat([False, True], len(file))
    order = np.lexsort((closes, np.concatenate([start - gap / 2, end + gap / 2]), file[who]))
    who, closes = who[order], closes[order]
    here, count = file[who], np.zeros(len(order), np.int64)
    ended = np.full(len(order), np.inf)                     # 나와 있는 키워드마다 가장 늦게 끝나는 것 가운데 가장 이른 끝
    step = float(end.max() - min(start.min(), 0.0)) + 1.0 if len(end) else 1.0       # 파일마다 따로 세게 시각을 밀어 둔다
    for one in np.unique(number):
        mine = number[who] == one
        out = np.cumsum(np.where(mine, np.where(closes, -1, 1), 0)) > 0
        last = np.maximum.accumulate(np.where(mine & ~closes, end[who] + here * step, -np.inf))
        count += out
        ended = np.where(out, np.minimum(ended, last - here * step), ended)
    near, times, apart = np.ones(files, np.int64), np.zeros(files, np.int64), np.zeros(files)
    np.maximum.at(near, here, count)
    together = count > 1
    begins = together & ~np.concatenate([[False], together[:-1]])
    tops = first = np.flatnonzero(begins)
    if len(first):
        most = np.maximum.reduceat(np.where(together, count, 0), first)
        full = np.flatnonzero(together & (count == most[np.maximum(np.cumsum(begins) - 1, 0)]))
        tops = full[np.searchsorted(full, first)]
        np.add.at(times, here[first], 1)
        best = np.flatnonzero(together & ~closes & (count == near[here]))
        apart[:] = np.inf
        np.minimum.at(apart, here[best], np.maximum(start[who[best]] - ended[best], 0.0))
        apart[~np.isfinite(apart)] = 0.0
    return _Met(order, count, tops, near, times, apart)


def spots(found: Sequence[Sequence[Moment]], duration: float) -> list[Spot]:
    """키워드마다 나온 순간들 → 둘 이상이 함께 나오는 곳(시각 순). 이어진 곳에서는 가장 많은 키워드가 모인 자리 하나만 고른다."""
    every = [(number, moment) for number, moments in enumerate(found) for moment in moments]
    out = _spots(every, TOGETHER, duration)
    if (wide := scene_gap(duration)) > TOGETHER:            # 장면끼리만 더 넓게. 이어진 곳이면 많이 모인 쪽을, 같으면 더 가까운 쪽을 남긴다
        for begin, stop, spot in _spots([(number, moment) for number, moment in every if moment.kind == "frame"], wide, duration):
            beside = [one for one in out if one[0] <= stop and begin <= one[1]]
            if all(len(one[2].words) < len(spot.words) for one in beside):
                out = [one for one in out if one not in beside] + [(begin, stop, spot)]
    return [spot for _, _, spot in sorted(out, key=lambda one: (one[2].at, one[0]))]


def _spots(every: list[tuple[int, Moment]], gap: float, duration: float) -> list[tuple[float, float, Spot]]:
    """(함께 나온 것이 시작한 때, 끝난 때, 그곳)."""
    if not every:
        return []
    number, start, end = (np.array(column) for column in zip(*((number, m.start, max(m.end, m.start)) for number, m in every)))
    met = _meet(np.zeros(len(every), np.int64), number, start.astype(np.float64), end.astype(np.float64), gap)
    place = np.empty(len(met.order), np.int64)
    place[met.order] = np.arange(len(met.order))
    opens, closes, out = place[:len(every)], place[len(every):], []
    for top in met.tops.tolist():
        here = [every[i] for i in np.flatnonzero((opens <= top) & (closes > top))]
        stop = top + int(np.argmax(met.count[top:] < 2))
        out.append((min(m.start for _, m in here), max(float(end[met.order[stop] - len(every)]), *(m.end for _, m in here)), _spot(here, duration)))
    return out


def _spot(here: list[tuple[int, Moment]], duration: float) -> Spot:
    """함께 나오는 때가 있으면 그때부터 본다. 없으면 먼저 나온 것부터 보되, 뒤에 나오는 것보다 LEAD초 넘게 앞에서 시작하지 않는다. 먼저 것이 그보다
    일찍 끝났으면 아무것도 없는 사이가 아니라 뒤의 것에서 시작한다. 받아쓴 말은 말하는 도중부터 듣지 않게 그 문장의 처음으로 간다."""
    last = {number: max((m for other, m in here if other == number), key=lambda m: (m.end, m.start)) for number, _ in here}
    late, begins = max((shown_at(m, duration), m.start) for m in last.values())
    start, end = max(m.start for m in last.values()), min(m.end for m in last.values())
    at = late if late <= end else max(min(shown_at(m, duration) for m in last.values() if max(m.end, shown_at(m, duration)) > begins - LEAD), begins - LEAD)
    at = min([at, *(m.start for _, m in here if m.kind == "speech" and m.start < at < m.end)])
    return Spot(at, min(start, end), max(start, end), tuple(sorted(last)))


def joined(words: list[str], own: list[Hit | None]) -> Hit | None:
    """한 파일에서 키워드마다 찾은 결과를 하나로. 줄에 보일 것은 가장 잘 맞은 키워드의 것이고(문서는 여러 키워드가 가리키는 쪽이 먼저다),
    순간은 모두 모은다. 영상과 녹음이 가리키는 자리와 글은 미리보기가 처음 보일 순간의 것이다(_start_there)."""
    found = [hit for hit in own if hit is not None]
    if not found:
        return None
    pages = Counter(hit.loc for hit in found if hit.segment in PAGED)
    first = max(found, key=lambda hit: (pages[hit.loc] if hit.segment in PAGED else 1, hit.score))
    moments = sorted((moment for hit in found for moment in hit.moments), key=lambda m: (m.start, m.kind))
    length = _number((first.info or {}).get("duration"))
    hit = replace(first, score=sum(hit.score for hit in found), moments=moments, named=all(hit.named for hit in found),
                  parts=[Part(word, hit) for word, hit in zip(words, own)], spots=spots([hit.moments if hit is not None else [] for hit in own], length))
    if moments:
        _start_there(hit, found, length)
    return hit


def _start_there(hit: Hit, found: list[Hit], duration: float) -> None:
    """목록의 시각과 글을 처음 보일 순간(look_at)의 것으로: 그때 하는 말이 있으면 그 문장, 없으면 그때의 장면이나 소리. 함께 나오는 곳이 없고 가장 잘 맞은
    것이 말이면, 하나를 찾을 때처럼 가장 먼저가 아니라 가장 잘 맞은 문장이다."""
    at = look_at(hit, duration)
    there = min(hit.moments, key=lambda m: (not m.start <= at < max(m.end, m.start + .01), m.kind != "speech", abs(shown_at(m, duration) - at)))
    marked = next((one.excerpt for one in found if one.segment == there.kind == "speech" and one.loc == there.start), None)
    hit.segment, hit.loc, hit.loc_end, hit.excerpt = there.kind, at, max(there.end, at), marked or search_text.unmarked(there.text) or None


def _number(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


class Superseded(Exception):
    """찾는 동안 새 검색이 왔다: 남은 키워드는 찾지 않는다 (Searcher.search_each)."""


@dataclass
class _Written:
    """검색어의 단어가 든 구간 모두 (Searcher._written)."""
    segment: np.ndarray
    rank: np.ndarray          # bm25. 작을수록 잘 맞는다
    file: np.ndarray
    loc: np.ndarray
    name: np.ndarray          # 내용이 아니라 이름인가


class Searcher:
    def __init__(self, store: IndexStore, code: bool = False):
        self.store = store
        self.code = code
        self.reload()

    def reload(self) -> None:
        rows = self.store.db.execute(
            """SELECT s.id, s.file, s.modality, s.vec, s.kind, s.loc, f.kind,
                      CAST(json_extract(f.info, '$.pages') AS INTEGER), coalesce(s.loc_end, s.loc)
               FROM segments s JOIN files f ON f.id = s.file WHERE s.vec IS NOT NULL AND NOT (""" + ODD + ") ORDER BY s.id").fetchall()
        self.row_segment = np.array([r[0] for r in rows], dtype=np.int64)
        self.row_file = np.array([r[1] for r in rows], dtype=np.int64)
        self.row_modality = np.array([r[2] for r in rows])
        # 긴 파일의 뒷부분(첫 단계 뒤에 읽은 것)인지: 원본 Searcher.reload와 같은 판정
        self.row_sets_scale = np.array([
            not (seg_kind != "chunk" and (pages or 0) > BIG_PDF_PAGES and (loc or 0) > PDF_STEP
                 if file_kind == "pdf" else seg_kind in ("chunk", "around") and (loc or 0) > DOC_STEP)
            for _, _, _, _, seg_kind, loc, file_kind, pages, _ in rows], dtype=bool)
        # 나온 자리 (영상·녹음은 초, 문서는 쪽이나 몇 번째 부분). 사진은 이름까지 통째로 한 곳이고, 나머지에서 이름은 자리가 아니다
        self.row_span = np.array([(r[5] or 0.0, r[8] or 0.0) for r in rows], np.float64).reshape(len(rows), 2)
        self.row_placed = np.array([r[4] != "name" or r[6] in WHOLE for r in rows], bool)
        self._find_around(rows)
        self.row_scene, self.row_sound = np.array([[r[4] == "frame" for r in rows], [r[4] == "audio" for r in rows]], bool)
        self.matrix = np.empty((len(rows), DIM), np.float16)
        for i, r in enumerate(rows):
            self.matrix[i] = np.frombuffer(r[3], dtype=np.float16)
        self.file_kind, self.file_path = {}, {}
        for file, kind, path in self.store.db.execute("SELECT id, kind, path FROM files"):
            self.file_kind[file], self.file_path[file] = kind, pathkey.key(path)
        self.spoken = Spoken(self.store)

    def _find_around(self, rows: list[tuple]) -> None:
        """짧은 조각의 행(short)과 그 조각이 든 묶음의 행(short_in). 눈금은 조각 대신 묶음으로 구한다: 다른 문서의 조각과 길이가 비슷하다."""
        self.row_around = np.array([r[4] == "around" for r in rows], bool)
        self.short = self.short_in = np.empty(0, np.int64)
        if not self.row_around.any():
            return
        chunks = {(rows[row][1], rows[row][5]): row for row in np.flatnonzero(
            np.isin(self.row_file, self.row_file[self.row_around]) & ~self.row_around).tolist()}
        pairs = [(chunks[at], row) for row in np.flatnonzero(self.row_around).tolist()
                 for loc in range(int(rows[row][5]), int(rows[row][8]) + 1) if (at := (rows[row][1], loc)) in chunks]
        if pairs:
            self.short, self.short_in = np.array(pairs, np.int64).T
            self.row_sets_scale[self.short] = False
            # 묶음이 든 파일의 모든 구간을 파일의 차례로: 파일마다 가장 높은 점수를 한 번에 구한다
            mine = np.flatnonzero(np.isin(self.row_file, self.row_file[self.short]) & ~self.row_around)
            self.short_rows = mine[np.argsort(self.row_file[mine], kind="stable")]
            self.short_files, self.short_starts = np.unique(self.row_file[self.short_rows], return_index=True)

    def _with_around(self, z: np.ndarray, around: np.ndarray) -> np.ndarray:
        """short_files의 점수: 짧은 조각은 묶음의 점수와 섞되 제 점수보다 높아지지는 않는다."""
        mixed = z.copy()
        mixed[self.short] = np.minimum(z[self.short], (1 - AROUND) * z[self.short] + AROUND * around)
        return np.maximum.reduceat(mixed[self.short_rows], self.short_starts)

    def _still_there(self, file: int, row: int | None) -> tuple[str, str, str | None] | None:
        """후보가 reload 때 본 그 파일·그 구간이면 (path, kind, info), 아니면 None. 색인은 다른 연결이 바꾸므로 메모리의 번호가
        옛것일 수 있다. files·segments의 id는 지운 뒤 다시 쓰이므로(AUTOINCREMENT 아님) 번호가 있는 것만으로는 부족하다:
        경로가 같고, 점수를 매긴 벡터가 지금 그 구간의 벡터와 같아야 한다."""
        found = self.store.db.execute("SELECT path, kind, info FROM files WHERE id = ?", (file,)).fetchone()
        if found is None or self.file_path.get(file, pathkey.key(found[0])) != pathkey.key(found[0]):
            return None
        if row is not None:
            now = self.store.db.execute("SELECT file, vec FROM segments WHERE id = ?",
                                        (int(self.row_segment[row]),)).fetchone()
            if now is None or now[0] != file or now[1] != self.matrix[row].tobytes():
                return None
        return found

    def search(self, text: str, query_vector: np.ndarray | None, kinds: set[str] | None = None, limit: int = 20,
               z_gate: float = Z_GATE, prefix_last: bool = False, allowed_files: set[int] | None = None) -> list[Hit]:
        with self._one_moment():
            found = self._rank(text, query_vector, kinds, z_gate, prefix_last, allowed_files)
            hits: list[Hit] = []
            for file in found.order():
                if len(hits) >= limit:
                    break
                hit = self._hit(found, file, len(hits))
                if hit is not None:
                    hits.append(hit)
            return hits

    @contextmanager
    def _one_moment(self) -> Iterator[None]:
        """검색 한 번의 DB 읽기를 한 읽기 트랜잭션으로 묶는다: 도중에 색인이 커밋해도 모든 조회가 같은 시점을 본다."""
        if self.store.db.in_transaction:
            yield
            return
        self.store.db.execute("BEGIN")
        try:
            yield
        finally:
            self.store.db.rollback()      # 읽기만 했다

    def search_each(self, words: Sequence[str], vectors: Sequence[np.ndarray] | None, kinds: set[str] | None = None, limit: int = 20,
                    allowed_files: set[int] | None = None, over: Callable[[], bool] = lambda: False) -> list[Hit]:
        """`words`를 하나씩 따로 찾아 파일마다 모은다. 뜻으로 나온 것은 하나를 찾을 때(search)보다 엄하게 센다(EACH_GATE). 보여 주는 순간도
        센 것과 같은 기준이다. 차례는 _gather가 정한다. `over`: 참이 되면 다음 키워드를 찾지 않고 그만둔다(Superseded)."""
        gate = each_gate(len(self.row_file))
        with self._one_moment():
            scores = self._scores(np.stack([np.asarray(v, np.float32) for v in vectors], axis=1)) if vectors is not None and len(self.row_file) else None
            each, known = [], {}
            for i, word in enumerate(words):
                if over():
                    raise Superseded
                each.append(self._rank(word, None if scores is None else vectors[i], kinds, gate, False, allowed_files,
                                       None if scores is None else scores[:, i], known))
            if over():
                raise Superseded
            return self._gather(list(words), each, limit)

    def _gather(self, words: list[str], each: list[_Ranked], limit: int) -> list[Hit]:
        """파일의 차례:
        1. 나온 키워드의 수: 모두 나온 것이 먼저다
        2. 그 가운데 가까이 함께 나온 수
        3. 키워드마다의 점수의 합. 천분의 일까지 같으면 같은 점수다
        4. 함께 나온 곳의 수, 그다음 가장 많이 모인 곳에서 서로 떨어진 시간(짧은 것이 먼저)
        5. 여기까지 모두 같으면 하나를 찾을 때와 같이 색인에 먼저 든 것"""
        levels: dict[int, list[int]] = {}
        for file, count in Counter(file for found in each for file in found.scored).items():
            levels.setdefault(count, []).append(file)
        hits: list[Hit] = []
        for count in sorted(levels, reverse=True):
            files = levels[count]
            near = self._together(files, each) if count > 1 else {}

            def place(file: int) -> tuple:
                together, times, apart = near.get(file, (1, 0, 0.0))
                return -together, -round(sum(found.scored.get(file, 0.0) for found in each), 3), -times, round(apart, 1), file

            for file in sorted(files, key=place):
                if len(hits) >= limit:
                    return hits
                own = [self._hit(found, file, len(hits)) if file in found.scored else None for found in each]
                hit = joined(words, own)
                if hit is not None:
                    hits.append(hit)
        return hits

    def _together(self, files: list[int], each: list[_Ranked]) -> dict[int, tuple[int, int, float]]:
        """파일마다 (가까이 함께 나온 키워드의 수, 그런 곳의 수, 서로 떨어진 시간). 나온 것으로 센 키워드의 자리만 본다: 세지 않은 것도 비슷한
        문장이나 단어 하나는 있을 수 있다. 영상과 녹음은 화면에 보일 순간(_hit)의 시각으로, 문서는 같은 쪽이나 같은 부분인지로, 사진은 통째로
        한 곳으로 본다."""
        wanted = np.array(sorted(files), np.int64)
        timed = np.array([self.file_kind.get(file) in TIMED for file in wanted.tolist()], bool)
        whole = np.array([self.file_kind.get(file) in WHOLE for file in wanted.tolist()], bool)
        times, pages = [], []             # (파일의 번호, 키워드의 번호, 시작, 끝, 장면인가)를 줄마다 하나씩
        for number, found in enumerate(each):
            counted = np.array([file in found.scored for file in wanted.tolist()], bool)

            def among(file: np.ndarray, kept: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
                """(`wanted`에서의 번호, 이 키워드가 나온 것으로 센 파일 가운데 `kept`인 줄인가)."""
                at = np.minimum(np.searchsorted(wanted, file), len(wanted) - 1)
                return at, (wanted[at] == file) & counted[at] & kept[at]

            def add(into: list, at: np.ndarray, start: np.ndarray, end: np.ndarray, scene) -> None:
                into.append(np.stack([at, np.full(len(at), number), start, end, np.broadcast_to(scene, len(at))], axis=1).astype(np.float64))

            lines = np.array([row for file, heard in found.heard.items() if file in found.scored for row, _ in heard.rows], np.int64)
            at, kept = among(self.spoken.file[lines] if len(lines) else lines, timed)
            said, said_at = self.spoken.span[lines[kept]] if len(lines) else np.empty((0, 2)), at[kept]
            add(times, said_at, said[:, 0], said[:, 1], False)
            if found.z is not None:
                rows = np.flatnonzero((found.z >= found.z_gate) & self.row_placed)
                at, kept = among(self.row_file[rows], timed)
                kept &= (self.row_scene | self.row_sound)[rows]
                add(times, *self._left(at[kept], rows[kept], said_at, said))
                at, kept = among(self.row_file[rows], ~timed)
                add(pages, at[kept], self.row_span[rows[kept], 0], self.row_span[rows[kept], 0], False)
            if found.written_in is not None:
                at, kept = among(found.written_in.file, ~timed)
                kept &= ~found.written_in.name | whole[at]
                add(pages, at[kept], found.written_in.loc[kept], found.written_in.loc[kept], False)
        near, count, apart = np.ones(len(wanted), np.int64), np.zeros(len(wanted), np.int64), np.zeros(len(wanted))
        if len(rows := np.concatenate(pages) if pages else np.empty((0, 5))):
            spot = np.unique(rows[:, :3], axis=0)                                    # 같은 키워드가 한 쪽에 여러 번 나와도 한 번이다
            places, held = np.unique(spot[:, [0, 2]], axis=0, return_counts=True)
            at = places[:, 0].astype(np.int64)
            np.maximum.at(near, at, held)
            np.add.at(count, at, held > 1)
        if len(rows := np.concatenate(times)):
            self._together_in_time(wanted, rows, near, count, apart)
        return {file: found for file, *found in zip(wanted.tolist(), near.tolist(), count.tolist(), apart.tolist())}

    def _left(self, at: np.ndarray, rows: np.ndarray, said_at: np.ndarray, said: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """장면과 소리 창 가운데 화면에 남을 것 (with_speech와 같은 규칙): 문장도 찾은 소리 창은 뺀다."""
        start, end, scene = self.row_span[rows, 0], self.row_span[rows, 1], self.row_scene[rows]
        if len(said):
            far = float(max(end.max(initial=0), said.max())) + 1
            # 창이 끝나기 전에 시작한 문장의 수가 창이 시작하기 전에 끝난 문장의 수보다 많으면, 그 사이에 걸친 문장이 있다
            begun = np.searchsorted(np.sort(said[:, 0] + said_at * far), end + at * far, "left")
            gone = np.searchsorted(np.sort(said[:, 1] + said_at * far), start + at * far, "right")
            kept = scene | (begun <= gone)
            at, start, end, scene = at[kept], start[kept], end[kept], scene[kept]
        return at, start, end, scene

    def _together_in_time(self, wanted: np.ndarray, rows: np.ndarray, near: np.ndarray, count: np.ndarray, apart: np.ndarray) -> None:
        file, number, start, end, scene = rows[:, 0].astype(np.int64), rows[:, 1].astype(np.int64), rows[:, 2], np.maximum(rows[:, 3], rows[:, 2]), rows[:, 4] > 0
        met = _meet(file, number, start, end, TOGETHER, len(wanted))
        near[:], count[:], apart[:] = np.maximum(near, met.near), count + met.times, np.where(met.near > 1, met.apart, apart)
        lengths = self._lengths(wanted[np.unique(file[scene])])
        for at in np.flatnonzero(np.isin(wanted, [one for one, length in lengths.items() if scene_gap(length) > TOGETHER])).tolist():
            # 장면을 드문드문 본 긴 영상: 장면끼리는 더 넓게 본다
            mine, length = np.flatnonzero(file == at), lengths[int(wanted[at])]
            own = [[Moment(start[i], end[i], "frame" if scene[i] else "speech") for i in mine if number[i] == one] for one in range(number.max() + 1)]
            places, scenes = spots(own, length), mine[scene[mine]]
            wide = _meet(np.zeros(len(scenes), np.int64), number[scenes], start[scenes], end[scenes], scene_gap(length))
            if wide.near[0] > near[at]:
                near[at], apart[at] = wide.near[0], wide.apart[0]
            count[at] = len(places)

    def _lengths(self, files: np.ndarray) -> dict[int, float]:
        """영상과 녹음의 길이 (초)."""
        out: dict[int, float] = {}
        for start in range(0, len(files), 500):
            part = files[start:start + 500].tolist()
            out |= {file: length or 0.0 for file, length in self.store.db.execute(
                f"SELECT id, CAST(json_extract(info, '$.duration') AS REAL) FROM files WHERE id IN ({','.join('?' * len(part))})", part)}
        return out

    def _written(self, query: str) -> _Written:
        """단어 색인은 키워드마다 한 번만 읽는다: 순위, 함께 나온 쪽, 결과마다 가장 잘 맞은 구간을 모두 여기서 얻는다."""
        rows = self.store.db.execute(
            """SELECT s.id, bm25(fts, 3.0, 1.0), s.file, coalesce(s.loc, 0), s.kind = 'name' FROM fts JOIN segments s ON s.id = fts.rowid
               WHERE fts MATCH ?""", (query,)).fetchall()
        segment, rank, file, loc, name = zip(*rows) if rows else ((),) * 5
        return _Written(np.array(segment, np.int64), np.array(rank, np.float64), np.array(file, np.int64), np.array(loc, np.float64), np.array(name, bool))

    def _rank(self, text: str, query_vector: np.ndarray | None, kinds: set[str] | None, z_gate: float, prefix_last: bool,
              allowed_files: set[int] | None, scores: np.ndarray | None = None, known: dict | None = None) -> _Ranked:
        """이 말로 찾은 파일과 점수. `scores`: 미리 셈한 코사인. `known`을 주면 단어로 찾은 것도 순위로 자르지 않고 모두 본다(search_each): 앞의
        키워드를 찾으며 읽은 것을 담아 두고 다시 쓴다."""
        def allowed(file):
            return ((kinds is None or self.file_kind.get(file) in kinds)
                    and (allowed_files is None or file in allowed_files))

        if allowed_files is not None:
            # 결과 상한 뒤에 제외하면 남아야 할 후보도 사라진다. 점수·setsScale은 전체 행 기준을 유지한다.
            self.store.db.create_function("noseout_allowed", 1, lambda file: file in allowed_files)

        z, centre = None, None
        best: dict[int, tuple[float, float, int]] = {}   # file → (z, cosine, row)
        if query_vector is not None and len(self.row_file):
            scores, z, centre = self._meaning(np.asarray(query_vector, np.float32), scores)
            around = z[self.short_in]
            if self.row_around.any():
                z[self.row_around] = -np.inf                 # 묶음은 찾은 곳이 아니다
            order = np.argsort(-z)
            files, first = np.unique(self.row_file[order], return_index=True)
            rows = order[first]
            tops = z[rows]
            if len(self.short):
                tops[np.searchsorted(files, self.short_files)] = self._with_around(z, around)
            best = {file: found for file, *found in zip(files.tolist(), tops.tolist(), scores[rows].tolist(), rows.tolist()) if allowed(file)}

        words = terms(text)
        name = code_files.identifier(text) if self.code else None
        # 코드의 이름("retry_with_backoff")은 쓴 그대로 붙은 한 구절로 찾는다 (원본 CodeLookup.phrase)
        pats = [code_files.phrase(name)] if name else patterns(words, prefix_last)
        doubt = {} if name else {stem: typed for stem, typed in doubtful(text).items() if stem in words}
        nouns = {typed for typed in doubt.values() if self._noun(typed)}
        for i, w in enumerate(words if not name else []):  # 어디에도 없는 단어는 더 긴 단어의 앞부분으로 (원본과 같음)
            if len(w) >= 3 and not pats[i].endswith("*") and not self._indexed(pats[i]):
                pats[i] += "*"
        keyword: dict[int, int] = {}          # file → rank
        coverage: dict[int, float] = {}
        ways = [[(pattern, 1.0)] for pattern in pats]       # 낱말마다 찾는 꼴과 그 몫
        for i, w in enumerate(words):
            if w in doubt:
                ways[i] = [(f'"{doubt[w]}"*', 1.0)]
                if doubt[w] not in nouns:
                    ways[i] += [(" OR ".join([f'"{w}{end}"' for end in ENDINGS] + [f'"{w}{end}"*' for end in saying.OPEN_COPULA]), BARE), (f'"{w}"*', LONGER)]
        query, written_in = "", None
        if pats:
            query = " OR ".join(pattern for way in ways for pattern, share in way if share != BARE)      # 홀로 쓰인 꼴은 LONGER가 덮는다
        if pats and known is not None:
            if (written_in := known.get(query)) is None:
                written_in = known[query] = self._written(query)
            files, where = np.unique(written_in.file, return_inverse=True)
            best_rank = np.full(len(files), np.inf)
            np.minimum.at(best_rank, where, written_in.rank)
            keyword = {file: rank for rank, file in enumerate((file for file in files[np.lexsort((files, best_rank))].tolist() if allowed(file)), 1)}
            for way in ways:
                shares: dict[int, float] = {}
                for p, share in way:
                    if p == query:
                        have = keyword
                    elif (have := known.get((p,))) is None:
                        have = known[(p,)] = [file for (file,) in self.store.db.execute(
                            "SELECT DISTINCT s.file FROM fts JOIN segments s ON s.id = fts.rowid WHERE fts MATCH ?", (p,))]
                    for file in have:
                        if file in keyword:
                            shares[file] = max(shares.get(file, 0), share)
                for file, share in shares.items():
                    coverage[file] = coverage.get(file, 0) + share / len(ways)
        elif pats:
            # 파일마다 가장 잘 맞는 구간 하나로 순위를 매긴다. 구간 단위로 상위 N개를 자르면 페이지가 많은 PDF 하나가
            # 자리를 다 차지해 다른 파일이 후보에서 빠진다(Codex 검토). 종류 필터도 자르기 전에 SQL에서 건다.
            kind_filter, params = "", [query]
            if kinds is not None:
                kind_filter = f" AND f.kind IN ({','.join('?' * len(kinds))})"
                params += sorted(kinds)
            if allowed_files is not None:
                kind_filter += " AND noseout_allowed(f.id)"
            # bm25()는 집계 안에서 바로 쓸 수 없어, 구간 점수를 먼저 구한 뒤(MATERIALIZED) 파일별 최솟값을 낸다
            ranked = self.store.db.execute(
                f"""WITH m AS MATERIALIZED (SELECT rowid AS id, bm25(fts, 3.0, 1.0) AS r FROM fts WHERE fts MATCH ?)
                    SELECT s.file, MIN(m.r) AS rank FROM m
                    JOIN segments s ON s.id = m.id JOIN files f ON f.id = s.file
                    WHERE 1{kind_filter} GROUP BY s.file ORDER BY rank, s.file LIMIT 100""",
                params).fetchall()
            keyword = {file: rank for rank, (file, _) in enumerate(ranked, 1)}
            if keyword:
                only = f" AND s.file IN ({','.join(str(f) for f in keyword)})"
                for way in ways:
                    found: dict[int, float] = {}
                    for p, share in way:
                        for (file,) in self.store.db.execute(
                                f"SELECT DISTINCT s.file FROM fts JOIN segments s ON s.id = fts.rowid WHERE fts MATCH ?{only}", (p,)):
                            if file in keyword:
                                found[file] = max(found.get(file, 0), share)
                    for file, share in found.items():
                        coverage[file] = coverage.get(file, 0) + share / len(ways)

        lookup = is_lookup(words) or name is not None
        word_weight = CODE_WORD_WEIGHT if self.code else WORD_WEIGHT
        meaning_weight, words_weight = (0.5, word_weight * 2) if lookup else (1.0, word_weight)
        hinted = kind_hints(text)
        candidates = {f for f, (z, _, _) in best.items() if z >= z_gate} | {f for f, c in coverage.items() if c >= 0.5}
        scored = {}
        for f in candidates:
            score = meaning_weight * max(best.get(f, (0,))[0], 0) + words_weight * coverage.get(f, 0) ** 1.5
            if self.file_kind.get(f) in hinted:
                score += 1
            scored[f] = score
        heard, written, attached, spoken_pats = {}, scored, {}, []
        if len(self.spoken):
            spoken_pats = [f'"{doubt[w]}"*' if doubt.get(w) in nouns else p for w, p in zip(words, patterns(words, prefix_last))]
            heard = self.spoken.search(None if centre is None else np.asarray(query_vector, np.float32),
                                       centre or (0.0, 1.0), spoken_words(text, prefix_last, nouns),
                                       (meaning_weight, words_weight), allowed)
            scored = dict(written)
            for f, found in heard.items():
                if found.score > float("-inf"):
                    found.score += self.file_kind.get(f) in hinted
                    scored[f] = max(written.get(f, found.score), found.score)
            # 말한 녹음이 있으면, 말하지 않고 뜻(문장이나 30초 소리 창)만 비슷한 녹음은 그보다 위에 오지 않는다. 영상의 장면이 맞은 것은 다르다.
            # 검색어를 통째로 말한 녹음(2)과 뒤에 다른 말을 붙여 쓴 녹음(1) 사이도 같다
            said = {level: [f for f, found in heard.items() if found.said == level] for level in (2, 1)}
            # 소리가 더 가깝더라도 맞는 장면이 하나라도 있으면 소리만 비슷한 것이 아니다
            pictured = set() if z is None or not any(said.values()) else {
                int(f) for f in self.row_file[(self.row_modality == "image") & (z >= z_gate)]}
            limit_to = float("inf")
            for level, files in said.items():
                if not files:
                    continue
                limit_to = min(limit_to, float(np.nextafter(min(scored[f] for f in files), -np.inf)))
                for f in (heard.keys() | self.spoken.done) & scored.keys():
                    if f in pictured or f in heard and heard[f].said >= level:
                        continue
                    own, spoken = written.get(f, float("-inf")), heard[f].score if f in heard else float("-inf")
                    # 아직 받아쓰는 중이면 나머지에서 말했을 수도 있고, 파일 이름이 맞은 녹음은 뜻만 비슷한 것이 아니다
                    if (f in self.spoken.done and not coverage.get(f) and f in best
                            and self.row_modality[best[f][2]] == "audio"):
                        own = min(own, limit_to)
                    scored[f] = max(own, min(spoken, limit_to))
            attached = {f: heard[f].score for f in said[1]}        # 같은 자리까지 내려온 것끼리는 제 점수의 순서를 지킨다

        return _Ranked(text, query, words, name, z, z_gate, best, keyword, heard, written, scored, attached, spoken_pats, written_in)

    def _word_place(self, found: _Ranked, file: int) -> tuple[int, int, str | None] | None:
        """단어로 찾은 파일의 (차례, 가장 잘 맞은 구간, 발췌)."""
        if file not in found.keyword:
            return None
        if found.written_in is not None:
            rows = np.flatnonzero(found.written_in.file == file)
            segment = int(found.written_in.segment[rows[np.lexsort((found.written_in.segment[rows], found.written_in.rank[rows]))[0]]])
            return found.keyword[file], segment, self.store.db.execute(
                "SELECT snippet(fts, 1, ?, ?, '…', 12) FROM fts WHERE fts MATCH ? AND rowid = ?",
                (search_text.OPEN, search_text.CLOSE, found.query, segment)).fetchone()[0]
        segment, snippet = self.store.db.execute(
            """SELECT s.id, snippet(fts, 1, ?, ?, '…', 12) FROM fts JOIN segments s ON s.id = fts.rowid
               WHERE fts MATCH ? AND s.file = ? ORDER BY bm25(fts, 3.0, 1.0) LIMIT 1""",
            (search_text.OPEN, search_text.CLOSE, found.query, file)).fetchone()
        return found.keyword[file], segment, snippet

    def _hit(self, found: _Ranked, f: int, above: int) -> Hit | None:
        """찾은 파일 하나를 결과로. `above`: 이 위에 놓인 결과의 수."""
        score, z, z_gate, name, words = found.scored[f], found.z, found.z_gate, found.name, found.words
        semantic = found.best.get(f)
        voice = found.heard.get(f)
        current = self._still_there(f, semantic[2] if semantic else None)
        if current is None:
            return None      # 그 사이 지워졌거나 다시 색인됐다: 이 결과만 뺀다(다음 reload 뒤에 나온다)
        path, kind, info = current
        kw = self._word_place(found, f)
        if semantic is None and kw is None:      # 뜻 없이 단어로만 검색해 받아쓴 문장에서만 찾은 녹음
            hit = Hit(path, kind, score, None, None, None, "speech", 0, None, None, json.loads(info) if info else {})
            return hit if self._place_speech(hit, voice, float("-inf"), [], found.spoken_pats) else None
        use_meaning = semantic is not None and (semantic[0] >= z_gate or kw is None)
        segment_id = int(self.row_segment[semantic[2]]) if use_meaning else kw[1]
        focus = None
        if self.code:
            # 이름의 정의는 상위 10개에서만 찾는다: 큰 저장소에서 흔한 이름은 수백 묶음에 있다 (원본과 같음)
            segment_id, focus = self._code_place(f, segment_id, name if above < 10 else None, found.text, words,
                                                 (kw is not None and kw[1] == segment_id) or name is not None)
        seg_kind, loc, loc_end, stored = self.store.db.execute(
            "SELECT kind, loc, loc_end, excerpt FROM segments WHERE id = ?", (segment_id,)).fetchone()
        # 단어 발췌는 가리키는 구간에서 나온 것일 때만 (5쪽을 가리키며 2쪽 문장을 보이지 않게)
        snippet = kw[2] if kw and kw[1] == segment_id and kw[2] and search_text.OPEN in kw[2] else None
        hit = Hit(path, kind, score, semantic[0] if semantic else None, semantic[1] if semantic else None,
                  kw[0] if kw else None, seg_kind, segment_id, loc, snippet or search_text.unmarked(stored),
                  json.loads(info) if info else {}, loc_end)
        if seg_kind == "name":       # 이름이 가장 잘 맞았다. 내용도 맞았는가
            hit.named = f not in found.heard and not (~found.written_in.name & (found.written_in.file == f)).any() if found.written_in is not None \
                else f not in found.heard and self.store.db.execute(
                """SELECT 1 FROM fts JOIN segments s ON s.id = fts.rowid
                   WHERE fts MATCH ? AND s.file = ? AND s.kind != 'name' LIMIT 1""", (found.query, f)).fetchone() is None
        if kind in TIMED:
            pieces = self._pieces(f, z, z_gate) if z is not None else []
            hit.moments = join_moments(pieces)
            if voice is not None and not self._place_speech(hit, voice, found.written.get(f, float("-inf")), pieces, found.spoken_pats) \
                    and f not in found.written:
                return None      # 문장으로만 찾았는데 그 문장이 그 사이 없어졌다
        if seg_kind in ("chunk", "lines", "cells"):
            hit.body = self.segment_text(segment_id)
        if self.code:
            hit.focus = focus
            if hit.body is not None and loc is not None:
                hit.context = code_files.context(hit.body, int(loc), focus)
        return hit

    def _pieces(self, file: int, z: np.ndarray, gate: float) -> list[tuple[str, float, float]]:
        """이 파일에서 기준을 넘은 장면·소리 조각 모두 (종류, 시작, 끝). 점수와 순위에는 쓰지 않는다. 그 사이 다시 색인된 조각은 뺀다
        (_still_there와 같은 이유로 벡터까지 비교한다)."""
        rows = {int(self.row_segment[row]): row for row in np.flatnonzero((self.row_file == file) & (z >= gate))}
        if not rows:
            return []
        found = self.store.db.execute(
            f"""SELECT id, kind, loc, loc_end, vec FROM segments
                WHERE file = ? AND kind IN ('audio', 'frame') AND id IN ({','.join('?' * len(rows))})""",
            (file, *rows)).fetchall()
        return [(kind, loc, loc if end is None else end) for segment, kind, loc, end, vec in found
                if loc is not None and vec == self.matrix[rows[segment]].tobytes()]

    def _place_speech(self, hit: Hit, voice: _Heard, written: float, pieces: list[tuple[str, float, float]],
                      pats: list[str]) -> bool:
        """찾은 문장을 순간에 더하고, 문장이 더 잘 맞았거나 가리키던 30초 소리 창 안에 찾은 문장이 있으면 그 문장을 가리킨다.
        `written`: 문장 없이 매긴 점수. 가리킬 문장이 그 사이 없어졌으면 거짓(결과는 그대로 둔다)."""
        row = voice.best
        if written > voice.score:
            inside = [(score, row) for row, score in voice.rows if hit.segment == "audio" and hit.loc is not None
                      and self.spoken.span[row, 0] < (hit.loc_end or hit.loc) and self.spoken.span[row, 1] > hit.loc]
            row = max(inside)[1] if inside else None
        spoken = self.spoken.moments([row for row, _ in voice.rows])
        hit.moments = with_speech(pieces, spoken)
        if row is None:
            return True
        # 영문은 조사가 붙은 것("API를")도 표시하게 앞부분으로도 찾는다
        found = self.spoken.text(row, " OR ".join([*pats, *(p + "*" for p in pats if not p.endswith("*"))]))
        if found is None:
            return False
        hit.segment, hit.segment_id = "speech", int(self.spoken.line[row])
        hit.loc, hit.loc_end = self.spoken.span[row].tolist()
        hit.excerpt = found
        return True

    def segment_text(self, segment_id: int) -> str | None:
        """구간의 원문(정규화로 바뀐 경우 원래 글자). 코드 문맥 보기용."""
        row = self.store.db.execute("SELECT coalesce(original, body) FROM fts WHERE rowid = ?", (segment_id,)).fetchone()
        return row[0] if row else None

    def _code_place(self, file: int, segment: int, name: list[str] | None, query: str, words: list[str],
                    words_here: bool) -> tuple[int, int | None]:
        """코드: 가리킬 묶음과 열 줄 (원본 Searcher.codePlace). 이름을 찾으면 그것을 정의하는 묶음(쓰는 곳 말고)과 그 줄,
        아니면 검색어 단어가 이 묶음에서 맞았을 때 그 단어가 든 첫 줄, 뜻으로만 맞았으면 묶음의 첫 줄(None)."""
        typed = query.strip().replace("()", "")
        if name:
            best = None
            for seg, loc, body in self.store.db.execute(
                    """SELECT s.id, s.loc, coalesce(fts.original, fts.body) FROM fts JOIN segments s ON s.id = fts.rowid
                       WHERE fts MATCH ? AND s.file = ? ORDER BY s.loc LIMIT 300""",
                    (code_files.phrase(name), file)):
                if loc is None or body is None:
                    continue
                found = code_files.definition(typed, body, int(loc))
                if found and found[1] > (best[2] if best else 0):
                    best = (seg, found[0], found[1])
                    if found[1] == 2:
                        break
            if best:
                return best[0], best[1]
        if not (words_here or name):
            return segment, None
        body = self.segment_text(segment)
        loc = self.store.db.execute("SELECT loc FROM segments WHERE id = ?", (segment,)).fetchone()
        if body is None or not loc or loc[0] is None:
            return segment, None
        return segment, code_files.first_line([typed.lower()] if name else words, body, int(loc[0]))

    def _meaning(self, query: np.ndarray, scores: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
        """모든 벡터의 (코사인, z, 눈금). 눈금을 구할 구간이 ENOUGH개가 안 되면 평범한 글로 채운 눈금으로도 재어 높은 쪽을 쓴다:
        전에 나오던 것은 모두 나오고, ENOUGH개부터는 점수가 그대로다."""
        scores = self._scores(query) if scores is None else scores
        centered, mean, deviation = spread(scores, self.row_modality, self.row_sets_scale)
        z, scale = (centered - mean) / deviation, (float(mean), deviation)
        lacking = max(0, ENOUGH - int(self.row_sets_scale.sum()))
        if lacking:
            filled, mean, deviation = spread(np.concatenate([scores, ordinary()[:lacking] @ query]),
                                             np.concatenate([self.row_modality, np.full(lacking, "text")]),
                                             np.concatenate([self.row_sets_scale, np.ones(lacking, bool)]))
            z = np.maximum(z, (filled[:len(scores)] - mean) / deviation)
        return scores, z, scale

    def _scores(self, query: np.ndarray) -> np.ndarray:
        """모든 벡터와의 코사인(모두 단위 길이). 원본처럼 블록씩 float32로 바꿔 곱한다: 10만 구간에서도 검색마다
        전체 float32 사본(300 MB)을 만들지 않는다. 검색어가 여럿이면(열마다 하나) 그렇게 바꾼 것을 함께 쓴다."""
        scores = np.empty((len(self.matrix), *query.shape[1:]), np.float32)
        for start in range(0, len(self.matrix), BLOCK_ROWS):
            block = self.matrix[start:start + BLOCK_ROWS].astype(np.float32)
            scores[start:start + len(block)] = block @ query
        return scores

    def _noun(self, typed: str) -> bool:
        """받침 없이 끝난 이 말에 '가'나 '를'이 붙어 쓰인 적이 있는가. 조사 뒤에는 '가'와 '를'이 오지 않으므로, 있으면 끝 글자는 조사가 아니다
        ("고양이가"는 있고 "계약이가"는 없다)."""
        if not "가" <= typed[-1] <= "힣" or (ord(typed[-1]) - ord("가")) % 28:
            return False
        pattern = f'"{typed}가" OR "{typed}를"'
        return self._indexed(pattern) or self.store.has_transcripts() and self.store.db.execute(
            "SELECT 1 FROM lines_fts WHERE lines_fts MATCH ? LIMIT 1", (pattern,)).fetchone() is not None

    def _indexed(self, pattern: str) -> bool:
        return self.store.db.execute("SELECT 1 FROM fts WHERE fts MATCH ? LIMIT 1", (pattern,)).fetchone() is not None


def strong_count(hits: list[Hit], ratio: float = 0.5) -> int:
    if not hits or hits[0].score <= 0:
        return len(hits)
    return sum(1 for h in hits if h.score >= hits[0].score * ratio)
