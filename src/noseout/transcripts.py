"""색인한 영상·녹음에서 말한 내용을 받아써 문장으로 넣는다. 다른 분석이 모두 끝난 파일만, 하나씩, 가장 낮은 우선순위로 한다.

- 기존 색인은 다시 읽지 않는다: 상태가 'done'인 영상·녹음에 문장만 더한다.
- 30초 이하 조각마다 문장과 어디까지 했는지를 한 트랜잭션으로 넣는다. 어디서 끊겨도 다음에 그 조각부터 이어진다.
- 조각 앞에서마다, 그리고 문장을 넣기 직전과 다 했다고 적기 직전에 파일이 그대로인지 본다. 지워지거나 바뀌었으면 그만두고, 바뀐
  파일은 색인이 다시 읽은 뒤 처음부터 받아쓴다.
- 엔진이 거듭 멈춘 조각은 비우고 넘어가되 어디를 비웠는지 적어 두고(speech_gaps), 시간을 두고 그 구간만 다시 한다.
- 파일 탓에 안 되는 것은 실패로 적고 그 파일이 바뀔 때까지 다시 하지 않는다. 엔진 탓이면 아무 파일도 실패로 적지 않고 멈춘다.
문장과 파일 이름은 로그에 남기지 않는다.
"""

from __future__ import annotations

import logging
import math
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import requests

from . import media, original, parts, pathkey, prompts, search_text, speech
from .engine import BadAnswer, InputRejected, doubts
from .extractors import ExtractError, Stopped
from .indexer import priority
from .original import Original
from .store import CURRENT_TRANSCRIPTS, DIM, SPEECH_GAPS, IndexStore

log = logging.getLogger("noseout")

SHORT = 4                 # 글자가 이보다 적은 문장("네.")은 뜻 벡터를 만들지 않는다. 어떤 검색어와도 비슷하게 나온다
SKIPS = 3                 # 한 파일에서 엔진을 거듭 멈추게 한 조각이 이만큼이면 그 파일은 그만둔다
TRIES = 3                 # 도구가 나아가지 못한 채 이만큼 실패하면 받아쓰지 못하는 파일로 적는다
KEPT_STOPPING = "the speech engine kept stopping on this file"
AGAIN = (600.0, 3600.0, 21600.0)     # 비운 구간을 이만큼(초) 지나 다시 해 본다. 그래도 안 되면 그 구간은 정말 받아쓸 수 없는 것으로 본다
LATER = 10 * 86400.0      # 다시 할 때가 이보다 멀면 PC의 시계가 바뀐 것이다: 기다리지 않는다
NO_VECTOR = np.zeros(0, np.float16)      # 벡터를 아직 만들지 못한 문장. 잘못된 벡터와 같이 다음에 다시 만든다(store.ODD)
BACKGROUND_KEY = "transcripts.background"
# 문장의 뜻 점수에서 뺄 기준. 짧은 문장은 어떤 검색어와도 코사인이 높아(1차 실험 0.590 대 0.556, docs/progress.md) 문서·그림과 그대로 견줄 수 없다.
# 녹음의 내용과 관계없는 평범한 문장들의 평균을 빼면 받아쓴 문장이 하나뿐이어도 같은 기준이 된다(results/u1-asr2.json).
BACKGROUND = [
    "오늘은 하늘이 맑고 바람이 조금 불어요.", "잠깐 쉬었다가 다시 시작할게요.", "그 얘기는 나중에 다시 하자.",
    "지금 막 집에 도착했어요.", "다들 잘 지내고 있지요?", "생각보다 시간이 오래 걸렸네요.", "조금만 기다려 주세요.",
    "이건 어디에 두면 될까요?", "다음에 또 연락할게요.", "오늘 하루도 수고 많으셨어요.", "방금 메시지를 확인했어요.",
    "그건 잘 모르겠어요.", "이따가 다시 전화할게요.", "벌써 저녁이 다 됐네요.", "날씨가 점점 추워지고 있어요.",
    "어제 이야기한 대로 진행할게요.", "그럼 그렇게 하기로 해요.", "오랜만에 산책을 했어요.", "음악을 틀어 놓고 일했어요.",
    "생각난 김에 적어 둘게요.", "창문을 조금 열어 두었어요.", "길이 생각보다 막혔어요.", "이번 주는 조금 바빴어요.",
    "물 한 잔 마시고 올게요.", "곧 출발할 거예요.", "이 부분은 다시 확인해 볼게요.", "별일 없이 잘 끝났어요.",
    "내일 다시 이야기해요.", "오후에는 좀 한가할 것 같아요.", "괜찮으면 같이 가요.",
    "It is a little windy outside today.", "Let me take a short break and come back.", "We can talk about that later.",
    "I just got home.", "I hope everyone is doing well.", "That took longer than I expected.", "Please wait a moment.",
    "Where should I put this?", "I will get in touch again soon.", "Thanks for all your work today.",
    "I just saw your message.", "I am not sure about that.", "I will call you back in a bit.",
    "It is already getting dark.", "The weather is slowly getting colder.", "Let's go ahead as we discussed.",
    "Okay, let's do it that way.", "I went for a walk for the first time in a while.", "I worked with some music on.",
    "Let me write this down before I forget.", "I left the window open a little.", "Traffic was worse than I thought.",
    "This week has been a bit busy.", "I will grab a glass of water.", "I am leaving soon.", "I will double check this part.",
    "Everything went fine.", "Let's talk again tomorrow.", "The afternoon should be quieter.", "Come along if you like.",
]


class EngineTrouble(RuntimeError):
    """받아쓰기나 문장 벡터를 만드는 엔진이 평범한 입력도 처리하지 못한다. 파일 탓이 아니므로 이번 받아쓰기를 멈춘다."""


@dataclass
class Report:
    done: int = 0
    failed: int = 0
    skipped: int = 0
    later: int = 0            # 지금은 열 수 없어 다음에 다시 볼 파일
    stopped: bool = False
    left: float | None = None     # 비운 구간을 다시 해 볼 때까지 남은 시간(초). 다시 할 것이 없으면 None
    trouble: bool = False         # 엔진 탓에 그만두었다: 시간이 지나 다시 하면 될 수 있다


@dataclass
class Progress:
    """화면에 보일 진행. 색인에 이미 있는 값만 쓴다."""
    file: int                 # 몇 번째 파일
    files: int
    path: str
    read_to: float
    duration: float


def waiting(store, allowed: Callable[[str], bool] = lambda path: True) -> list[tuple[int, str]]:
    """받아쓸 파일 (id, 경로). store는 IndexStore이거나, 읽기만 하는 연결을 담은 것(db, has_transcripts)이다. 하던 것 먼저, 그다음 최근·짧은 것부터.
    비운 구간만 남은 파일은 넣지 않는다(gaps)."""
    marks = "NULL" if not store.has_transcripts() else \
        f"(SELECT t.state FROM {CURRENT_TRANSCRIPTS} WHERE t.file = files.id)"
    rows = [row for row in store.db.execute(
        f"""SELECT id, path, kind, size, mtime, {marks} FROM files
            WHERE kind IN ('audio', 'video') AND state = 'done'
            AND coalesce(json_extract(info, '$.sound_windows'), '1') != '0'""") if row[5] in (None, "partial") and allowed(row[1])]
    now = time.time()
    rows.sort(key=lambda row: (row[5] is None, priority(row[2], row[3], row[4], now), row[1]))
    return [(row[0], row[1]) for row in rows]


def gaps(store: IndexStore, allowed: Callable[[str], bool] = lambda path: True) -> tuple[list[tuple[int, str]], float | None]:
    """비운 구간을 지금 다시 해 볼 파일 (id, 경로)들과, 그다음 것까지 남은 시간(초). 더 없으면 None."""
    if not store.has_gaps():
        return [], None
    now, ready, left = time.time(), {}, None
    for file, path, after in store.db.execute(
            f"""SELECT f.id, f.path, g.after FROM {CURRENT_TRANSCRIPTS} JOIN speech_gaps g ON g.file = t.file
                WHERE g.tries <= {len(AGAIN)} AND f.state = 'done' AND (t.state = 'done' OR t.state = 'failed' AND t.detail = ?)
                ORDER BY g.after""", (KEPT_STOPPING,)):
        if not allowed(path):
            continue
        if after <= now or after > now + LATER:
            ready[file] = path
        elif left is None:
            left = after - now
    return list(ready.items()), left


def find_gaps(store: IndexStore) -> None:
    """비운 구간을 적지 않던 버전이 남긴 것: 몇 조각을 비웠다고만 적혀 있다. 문장 사이가 한 조각(20초)보다 오래 비었고 소리도 있던 곳을 그 구간으로
    보고 다시 한다(말이 아닌 소리도 들어가지만 결과는 같다). 거듭 멈춰 그만둔 파일은 멈춘 자리부터도 이어진다. 한 번만 한다."""
    if store.has_gaps() or not store.has_transcripts():
        return
    store.db.execute("BEGIN IMMEDIATE")
    try:
        store.db.execute(SPEECH_GAPS)
        for file, read_to, detail in store.db.execute(
                f"SELECT t.file, t.read_to, t.detail FROM {CURRENT_TRANSCRIPTS} WHERE t.detail LIKE 'left out %' OR t.detail = ?", (KEPT_STOPPING,)).fetchall():
            heard, empty = 0.0, []
            for start, stop, _ in [*store.lines(file), (read_to, read_to, "")]:
                if start - heard >= (speech.LONGEST - speech.SEARCH if start < read_to else speech.PAUSE):
                    empty.append((heard, start))
                heard = max(heard, stop)
            left_out = int(detail.split()[2]) if detail != KEPT_STOPPING else SKIPS
            for start, stop in _with_sound(store, file, empty, left_out):
                store.set_gap(file, start, stop, 0, 0.0)
        store.commit()
    except BaseException:
        store.db.rollback()
        raise


def _with_sound(store: IndexStore, file: int, empty: list[tuple[float, float]], pieces: int) -> list[tuple[float, float]]:
    """빈 곳(`empty`)에서 색인이 소리를 찾은 창과 겹치는 곳만. 그곳에 비운 조각 `pieces`개가 다 들어가지 않으면 아주 작은 소리의 조각도 있었던
    것이므로 모두 돌려준다."""
    sound: list[list[float]] = []
    for start, stop in store.db.execute("SELECT loc, loc_end FROM segments WHERE file = ? AND kind = 'audio' ORDER BY loc", (file,)):
        if sound and start <= sound[-1][1]:
            sound[-1][1] = max(sound[-1][1], stop)
        else:
            sound.append([start, stop])
    found = [(max(a, start), min(b, stop)) for a, b in empty for start, stop in sound if min(b, stop) - max(a, start) >= speech.PAUSE]
    room = sum(math.ceil((stop - start) / (speech.LONGEST - speech.SEARCH)) for start, stop in found)
    return found if room >= pieces else empty


def odd(store: IndexStore, allowed: Callable[[str], bool] = lambda path: True) -> list[tuple[int, str]]:
    """벡터를 다시 만들 문장 (번호, 글). 범위에서 뺀 파일의 것은 엔진에 보내지 않는다."""
    return [(line, text) for line, text, path in store.odd_lines() if allowed(path)]


def counts(store, allowed: Callable[[str], bool] = lambda path: True) -> dict:
    """설정의 색인 현황: 받아쓴 파일, 남은 파일, 받아쓰지 못한 파일."""
    out = {"done": 0, "waiting": len(waiting(store, allowed)), "failed": 0}
    if store.has_transcripts():
        for path, state in store.db.execute(f"SELECT f.path, t.state FROM {CURRENT_TRANSCRIPTS}"):
            if state in out and allowed(path):
                out[state] += 1
    return out


@dataclass
class _File:
    id: int
    path: str
    source: Original | None = None                # 색인이 본 그 파일. 소리는 이것으로만 연다
    read_to: float = 0.0
    duration: float = 0.0
    tail: list = field(default_factory=list)      # 앞 조각의 마지막 문장 (통째로 한 단어처럼): 다음 조각에서 이어질 수 있다
    tail_line: int | None = None
    before: list = field(default_factory=list)    # 바로 앞 문장의 글 (되풀이 거르기)
    skips: int = 0


class Transcriber:
    """`recognizer`와 `embedder`는 엔진을 띄우는 함수다. 필요할 때 띄우고 끝나면 닫는다.
    `should_stop`: 바로 멈춘다(하던 조각은 버린다). `should_yield`: 이 조각까지만 하고 다른 일에 자리를 내준다."""

    def __init__(self, store: IndexStore, recognizer: Callable[[], object], embedder: Callable[[], object],
                 should_stop: Callable[[], bool] = lambda: False, should_yield: Callable[[], bool] = lambda: False,
                 progress: Callable[[Progress], None] = lambda p: None, allowed: Callable[[str], bool] = lambda path: True):
        self.store = store
        self._launch = {"speech": recognizer, "text": embedder}
        self._engines: dict[str, object] = {}
        self._stop, self._yield = should_stop, should_yield
        self._progress, self._allowed = progress, allowed
        self._doubted: set[bytes] = set()      # 이미 적었는데 믿을 수 없게 된 벡터 (engine.doubts)
        store.ensure_transcripts()
        find_gaps(store)
        store.ensure_odd_index()

    def run(self) -> Report:
        report = Report()
        try:
            self._mend()
            files = [*waiting(self.store, self._allowed), *gaps(self.store, self._allowed)[0]]
            for number, (file_id, path) in enumerate(files, 1):
                if self._stop() or self._yield():
                    report.stopped = True
                    break
                state = self._file(_File(file_id, path), number, len(files))
                setattr(report, state, getattr(report, state) + 1)
            if self._doubted and not report.stopped:
                self._mend()
        except Stopped:
            report.stopped = True
        finally:
            self.store.db.rollback()
            self._forget_doubted()
            self.close()
        report.left = gaps(self.store, self._allowed)[1]
        return report

    def _mend(self) -> None:
        """벡터가 잘못된 문장은 받아쓴 글을 그대로 두고 벡터만 다시 만든다."""
        self._forget_doubted()
        lines = odd(self.store, self._allowed)
        for start in range(0, len(lines), 16):
            if self._stop() or self._yield():
                raise Stopped
            part = lines[start:start + 16]
            for (line, _), vector in zip(part, self._vectors([text for _, text in part])):
                self.store.set_line_vector(line, vector)
            self.store.commit()

    def _forget_doubted(self) -> None:
        """엔진이 다른 문장에도 똑같은 벡터를 냈다: 그 벡터로 이미 적은 문장도 다시 만들 것으로 남긴다."""
        for vector in self._doubted:
            self.store.doubt_lines(vector)
        self._doubted.clear()
        self.store.commit()

    def close(self) -> None:
        for name in list(self._engines):
            self._drop(name)

    def _drop(self, name: str) -> None:
        close = getattr(self._engines.pop(name, None), "close", None)
        if close:
            close()

    def interrupt(self) -> None:
        """다른 스레드에서, should_stop이 참이 된 뒤에 부른다. 글 엔진의 답을 기다리는 중이면 엔진을 닫아 바로 풀려나게 한다(소리 엔진은
        기다리는 동안 should_stop을 스스로 본다). 받아쓰는 쪽은 엔진을 띄운 뒤에 should_stop을 다시 보고, 닫힌 엔진에서 난 오류는
        중지로 다루므로 어느 순간에 불려도 된다."""
        self._drop("text")

    # 파일 하나

    def _file(self, file: _File, number: int, total: int) -> str:
        """돌려주는 값: Report의 칸 이름 (done | failed | skipped | later)."""
        try:
            if not self._unchanged(file):
                return "later"
            known = self.store.transcript(file.id)
            duration, has_audio, _ = media.probe(file.source, self._stop)      # 이어서 할 때도: 어떤 형식으로 열지 여기서 정해진다
            if known:
                file.read_to, file.duration = known[1], known[2] or duration
                if file.duration != known[2]:             # 길이를 읽기 전에 도구가 그쳐 0으로 적혀 있었다
                    self.store.db.execute("UPDATE transcripts SET duration = ? WHERE file = ?", (duration, file.id))
                self._recall(file)
            else:
                self.store.begin_transcript(file.id, speech.MODEL_NAME, duration)
                file.duration = duration
            if not has_audio and not file.read_to:
                return self._finish(file, "skipped", "no sound")
            self.store.commit()
            self._progress(Progress(number, total, file.path, file.read_to, file.duration))
            if known and known[0] != "partial":           # 비운 구간만 다시 한다
                done = self._fill(file)
                if done is None:
                    return "later"
                if known[0] == "done" or not done:
                    return self._finish(file, known[0], self._left_out(file) if known[0] == "done" else KEPT_STOPPING)
                self.store.set_transcript(file.id, "partial", file.read_to, "closed")     # 거듭 멈추던 파일이 이제 된다: 멈춘 자리부터 잇는다
                self.store.commit()
                self._recall(file)
            for samples in self._chunks(file):
                if self._stop() or self._yield():
                    raise Stopped
                if not self._unchanged(file):
                    return "later"
                if not self._chunk(file, samples):
                    return "later"
                if file.skips >= SKIPS:
                    return self._finish(file, "failed", KEPT_STOPPING)
                self._progress(Progress(number, total, file.path, file.read_to, file.duration))
            return self._finish(file, "done", self._left_out(file))
        except ExtractError as error:
            self.store.db.rollback()
            if str(error).endswith(parts.NEEDED):       # 녹음 탓이 아니다: 실패로 적으면 FFmpeg를 다시 받아도 받아쓰지 않는다
                raise speech.BadParts(str(error)) from error
            return self._cut_off(file, str(error)[:300])
        except (Stopped, requests.RequestException):     # RequestException은 OSError의 하위 클래스라 먼저 가린다
            raise
        except OSError:
            self.store.db.rollback()
            log.warning("a recording could not be opened for transcription", exc_info=False)
            return "later"

    def _cut_off(self, file: _File, problem: str) -> str:
        """도구가 이 파일에서 실패했다. 색인이 이미 읽은 파일이라 도구의 탓일 수 있으므로 다음에 이어서 다시 하고, 조금도 나아가지 못한 채 TRIES번이면 실패로
        적는다. 다 받아쓴 파일의 비운 구간을 다시 하던 것이면 받아쓴 글은 그대로 두고 그 구간만 미룬다."""
        if not self._unchanged(file):
            return "later"
        known = self.store.transcript(file.id)
        if known and known[0] != "partial":
            for start, stop, tries, after in self.store.gaps(file.id):
                if tries <= len(AGAIN) and not time.time() < after <= time.time() + LATER:
                    self._leave(file, start, stop - start, tries + 1)
            self.store.commit()
            return "later"
        if known is None:
            self.store.begin_transcript(file.id, speech.MODEL_NAME, file.duration)
        file.read_to = known[1] if known else 0.0
        # partial의 detail: "open"이나 "closed"(_chunk), 그 뒤에 나아가지 못한 횟수. 한 조각이라도 받아쓰면 횟수는 지워진다
        detail, = self.store.db.execute("SELECT detail FROM transcripts WHERE file = ?", (file.id,)).fetchone()
        ends, _, tried = (detail or "open").partition(" ")
        if int(tried or 0) + 1 >= TRIES:
            return self._finish(file, "failed", problem)
        self.store.set_transcript(file.id, "partial", file.read_to, f"{ends} {int(tried or 0) + 1}")
        self.store.commit()
        return "later"

    def _left_out(self, file: _File) -> str | None:
        count = len(self.store.gaps(file.id))
        return f"left out {count} parts" if count else None

    def _fill(self, file: _File) -> bool | None:
        """비운 구간을 다시 받아쓴다. 모두 되었으면 참, 또 멈춘 곳이 있으면 거짓, 그사이 파일이 지워지거나 바뀌었으면 None."""
        whole = True
        for start, stop, tries, after in self.store.gaps(file.id):
            if tries > len(AGAIN) or time.time() < after <= time.time() + LATER:
                continue
            if file.skips >= SKIPS:                       # 엔진을 거듭 멈추게 하는 파일이다: 나머지는 해 보지 않고 미룬다
                self._leave(file, start, stop - start, tries + 1)
                self.store.commit()
                continue
            at = start
            for samples in self._chunks(file, start, stop):
                if self._stop() or self._yield():
                    raise Stopped
                length = len(samples) / media.SAMPLE_RATE
                words = self._heard(file, samples, at)
                before = [text for _, end, text in self.store.lines(file.id) if end <= at][-1:]
                lines = [] if words is None else speech.trusted([speech.to_line(group) for group in speech.sentences(words)], before)
                vectors = self._vectors_of(lines)
                if not self._unchanged(file):
                    self.store.db.rollback()
                    return None
                self._add(file, lines, vectors)
                self.store.drop_gap(file.id, at)
                if at + length < stop - 0.1:              # 길게 잡은 구간이면 남은 곳부터. 여기서 꺼져도 이어진다
                    self.store.set_gap(file.id, at + length, stop, tries, after)
                if words is None:
                    whole = False
                    self._leave(file, at, length, tries + 1)
                self.store.commit()
                at += length
                if file.skips >= SKIPS:
                    break
            # 여기까지 오면 이 구간에 남은 것은 [at, stop)뿐이다. 끝까지 했으면 지울 것이 없다: at은 바로 이어진 다음 구간의 시작이다
            if file.skips < SKIPS:
                if at == start or at < stop - 0.1:        # 소리가 그 앞에서 끝났다
                    self.store.drop_gap(file.id, at)
            elif at < stop - 0.1:
                self._leave(file, at, stop - at, tries + 1)
            self.store.commit()
        return whole

    def _leave(self, file: _File, start: float, length: float, tries: int) -> None:
        self.store.set_gap(file.id, start, start + length, tries, time.time() + (AGAIN[tries - 1] if tries <= len(AGAIN) else 0.0))

    def _finish(self, file: _File, state: str, detail: str | None) -> str:
        if not self._unchanged(file):                    # 마지막 조각을 받아쓰는 사이 지워졌거나 바뀌었다
            self.store.db.rollback()
            return "later"
        if self.store.transcript(file.id) is None:       # 길이도 읽지 못했다
            self.store.begin_transcript(file.id, speech.MODEL_NAME, file.duration)
        self.store.set_transcript(file.id, state, file.read_to, detail)
        self.store.commit()
        return state

    def _unchanged(self, file: _File) -> bool:
        """색인이 본 그 파일인가. 링크가 되었거나, 지워졌거나, 바뀌었거나, 클라우드로 올라가 PC에 없으면 열지 않는다(내려받게 된다)."""
        try:
            now = original.look(file.path)
        except OSError:
            return False
        row = self.store.db.execute("SELECT size, mtime, inode FROM files WHERE id = ? AND path = ? AND state = 'done'",
                                    (file.id, file.path)).fetchone()
        if row != (now.size, now.mtime, now.inode):
            return False
        file.source = file.source or now
        return now.changed == file.source.changed       # 크기와 고친 시각을 되돌린 덮어쓰기

    def _chunks(self, file: _File, start: float | None = None, stop: float | None = None):
        """이어서 받아쓸 소리(또는 `start`초부터 `stop`초까지)를 30초 이하 조각으로. 조용한 곳에서 자른다."""
        longest = int(speech.LONGEST * media.SAMPLE_RATE)
        rest = np.zeros(0, np.int16)
        start, left = file.read_to if start is None else start, None if stop is None else round((stop - start) * media.SAMPLE_RATE)
        for section in media.sound(file.source, file.duration if left is None or file.duration <= 0 else stop, start, self._stop):
            if left is not None:
                section = section[:left]
                left -= len(section)
            rest = np.concatenate([rest, section])
            while len(rest) > longest:
                cut = speech.first_cut(rest)
                yield rest[:cut]
                rest = rest[cut:]
            if left == 0:
                break
        if len(rest):
            yield rest

    # 조각 하나

    def _chunk(self, file: _File, samples: np.ndarray) -> bool:
        """받아써서 넣는다. 받아쓰는 사이 파일이 지워지거나 바뀌었으면 아무것도 넣지 않고 False."""
        start, length = file.read_to, len(samples) / media.SAMPLE_RATE
        heard = self._heard(file, samples, start)
        words = heard or []
        lines = self._lines(file, words)
        vectors = self._vectors_of(lines)
        if not self._unchanged(file):
            self.store.db.rollback()       # 이어 붙이려고 지운 앞 문장도 돌아온다
            return False
        self._add(file, lines, vectors)
        if heard is None:
            self._leave(file, start, length, 1)
        file.read_to = start + length
        # 마지막 문장이 아직 끝나지 않았으면 다음 조각의 말과 이어 붙인다. 이어 붙이기 전에 앱이 꺼져도 지금 넣은 문장은 남는다.
        last = speech.sentences(words)[-1] if words else []
        goes_on = bool(last and lines and speech.to_line(last) == lines[-1])
        self.store.set_transcript(file.id, "partial", file.read_to, "open" if goes_on else "closed")
        self.store.commit()
        self._recall(file)
        return True

    def _heard(self, file: _File, samples: np.ndarray, start: float) -> list | None:
        """`start`초부터인 조각에서 들은 (시작, 끝, 단어). 엔진이 이 조각에서 거듭 멈추면 None."""
        length = len(samples) / media.SAMPLE_RATE
        words = [] if speech.is_silent(samples) else self._words(file, samples)
        return None if words is None else [(start + a, start + min(b, length), text) for a, b, text in words if text.strip()]

    def _vectors_of(self, lines: list[speech.Line]) -> list:
        """문장마다의 벡터. 뜻을 볼 만하지 않은 문장은 None."""
        vectors = iter(self._vectors([line.text for line in lines if self._has_meaning(line.text)]))
        return [next(vectors) if self._has_meaning(line.text) else None for line in lines]

    def _add(self, file: _File, lines: list[speech.Line], vectors: list) -> None:
        for line, vector in zip(lines, vectors):
            self.store.add_line(file.id, line.start, line.end, line.text, vector)

    def _recall(self, file: _File) -> None:
        """앞 조각의 마지막 문장을 색인에서 읽는다. 이어서 할 때나 쭉 할 때나 같은 것을 보므로 어디서 멈췄든 결과가 같다."""
        last = self.store.last_line(file.id)
        file.tail, file.tail_line = [], None
        if last:
            line, start, stop, text, goes_on = last
            file.before = [text]
            if goes_on:
                file.tail, file.tail_line = [(start, stop, text)], line

    def _lines(self, file: _File, words: list) -> list[speech.Line]:
        """이 조각의 문장들. 앞 조각의 마지막 문장이 이어지면 그 문장을 빼고 이어진 문장으로 바꾼다(같은 트랜잭션)."""
        joined = bool(file.tail and words and not speech.ends_here(file.tail, words[0][0]))
        if joined:
            words[:0] = file.tail
        lines = speech.trusted([speech.to_line(group) for group in speech.sentences(words)], [] if joined else file.before)
        if joined:
            said = "".join(file.tail[0][2].split())
            self.store.remove_line(file.tail_line, lost=not any("".join(line.text.split()).startswith(said) for line in lines))
        return lines

    @staticmethod
    def _has_meaning(text: str) -> bool:
        return len(speech.letters(text)) >= SHORT and search_text.has_words(text)

    # 엔진

    def _engine(self, name: str):
        found = self._engines.get(name)          # 한 번만 찾는다: 그 사이 interrupt가 뺄 수 있다
        if found is None:
            try:
                found = self._engines[name] = self._launch[name]()
            except Exception:
                if self._stop():          # 띄우는 중에 중지했다
                    raise Stopped from None
                raise
            if self._stop():              # 띄우는 사이에 중지했다: interrupt가 이미 지나가 이 엔진을 닫아 줄 것이 없다
                raise Stopped
        return found

    def _words(self, file: _File, samples: np.ndarray) -> list[tuple[float, float, str]] | None:
        """엔진이 죽으면 새로 띄워 한 번 더 해 본다. 또 죽으면 평범한 소리로 확인해, 엔진이 멀쩡하면 이 조각만 비운다(None)."""
        for _ in range(2):
            try:
                return self._engine("speech").words(samples, self._stop)
            except speech.BadParts:
                raise
            except speech.SpeechError as error:
                if self._stop():
                    raise Stopped from None
                log.warning("the speech engine stopped: %s", error)
                self._drop("speech")
        try:
            time_axis = np.arange(5 * media.SAMPLE_RATE) / media.SAMPLE_RATE
            self._engine("speech").words((8000 * np.sin(2 * np.pi * 220 * time_axis)).astype(np.int16), self._stop)
        except speech.BadParts:
            raise
        except speech.SpeechError as error:
            if self._stop():
                raise Stopped from None
            raise EngineTrouble(str(error)) from error
        file.skips += 1
        return None

    def _vectors(self, texts: list[str]) -> list:
        out: list = []
        for start in range(0, len(texts), 16):
            out += self._embed([prompts.document(text) for text in texts[start:start + 16]])
        return out

    def _embed(self, texts: list[str]) -> list:
        for last_try in (False, True):
            text_engine = None
            try:
                text_engine = self._engine("text")
                self._background(text_engine)
                return list(text_engine.embed_texts(texts))
            except InputRejected:
                if self._stop():
                    raise Stopped from None
                # 글 하나가 거부되면 하나씩 보내 그 글만 벡터 없이 둔다(단어로는 찾는다)
                return [None] if len(texts) == 1 else [vector for text in texts for vector in self._embed([text])]
            except requests.RequestException as error:
                if self._stop():
                    raise Stopped from None
                self._drop("text")
                if last_try and isinstance(error, BadAnswer) and self._works():
                    # 이 글에만 쓸 수 없는 답을 한다. 하나씩 보내 그 문장만 벡터를 비워 두고(NO_VECTOR) 다음에 다시 만든다
                    return [NO_VECTOR] if len(texts) == 1 else [vector for text in texts for vector in self._embed([text])]
                if last_try:
                    raise EngineTrouble("the text engine stopped") from error
                log.warning("the text engine stopped while adding a transcript; launching it again")
            finally:
                self._doubted.update(doubts(text_engine))
        raise AssertionError

    def _works(self) -> bool:
        """새로 띄운 글 엔진이 평범한 문장에는 맞는 답을 하는가."""
        try:
            self._engine("text").embed_texts([prompts.document(text) for text in BACKGROUND[:2]])
            return True
        except (requests.RequestException, InputRejected):
            self._drop("text")
            return False

    def _background(self, text_engine) -> None:
        """평범한 문장들의 평균 벡터를 한 번 만들어 색인에 적어 둔다. 검색은 이 벡터 하나만 읽는다."""
        if background(self.store) is None:
            vectors = text_engine.embed_texts([prompts.document(text) for text in BACKGROUND])
            self.store.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                                  (BACKGROUND_KEY, np.mean(vectors, axis=0).astype("<f4").tobytes().hex()))


def read(index, path: str) -> tuple[list[tuple[float, float, str]], float | None]:
    """미리보기가 보일 (문장들, 아직 받아쓰는 중이면 어디까지 했는지). 색인을 읽기만 하고, 열 수 없으면 빈 목록이다."""
    from . import stats

    if index is None or not stats._wal_ready(index):
        return [], None
    try:
        db = stats._connect(index)
    except sqlite3.Error:
        return [], None
    try:
        row = pathkey.find(db, f"SELECT t.file, t.state, t.read_to FROM {CURRENT_TRANSCRIPTS}", path, pathkey.filled(db, "files"), "f.path")
        if row is None:
            return [], None
        lines = db.execute("SELECT start, stop, text FROM lines WHERE file = ? ORDER BY start, id", (row[0],)).fetchall()
        return lines, row[2] if row[1] == "partial" else None
    except sqlite3.Error:                    # 받아쓴 적이 없는 색인에는 표가 없다
        return [], None
    finally:
        db.close()


def background(store: IndexStore) -> np.ndarray | None:
    """잘못 적힌 것이면 없는 것과 같다: 받아쓸 때 다시 만든다."""
    try:
        found = np.frombuffer(bytes.fromhex(store.meta(BACKGROUND_KEY) or ""), "<f4")
    except ValueError:
        return None
    return found if found.shape == (DIM,) and np.isfinite(found).all() and found.any() else None
