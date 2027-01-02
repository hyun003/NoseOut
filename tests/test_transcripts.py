"""받아쓴 문장을 색인에 넣고 찾기 (엔진·ffmpeg 없이, 만든 소리와 가짜 엔진으로)."""

import logging
import os
import random
import sqlite3
import time
import tracemalloc
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
import requests

from excerpts import seen
from noseout import media, prompts, rules, saying, speech, transcripts
from noseout.engine import InputRejected
from noseout.extractors import ExtractError, Stopped
from noseout.searcher import NOUN_ENDINGS, STOPWORDS, Moment, Searcher, Spoken, strip_particle
from noseout.store import DIM, IndexStore
from noseout.transcripts import EngineTrouble, Transcriber
from ranking_data import QUERIES, build, near, vector
from speech_lab import TOPIC, Voices, lab, said  # noqa: F401

RATE = media.SAMPLE_RATE


# 넣기


def test_sentences_are_stored_with_their_times(lab):
    file = lab.record()
    voices = Voices(said((3, "얼룩말은 아프리카에 산다."), (8, "네."), (41, "다음 달 예산을 정합니다.")))
    seen = []
    report = lab.run(voices, progress=lambda p: seen.append((p.file, p.files, p.read_to, p.duration)))
    assert (report.done, report.failed, report.stopped) == (1, 0, False)
    assert [(a, text) for a, _, text in lab.store.lines(file)] == [
        (3, "얼룩말은 아프리카에 산다."), (8, "네."), (41, "다음 달 예산을 정합니다.")]
    assert lab.store.transcript(file)[0] == "done"
    assert seen[0] == (1, 1, 0.0, 90.0) and [s[2] for s in seen] == sorted(s[2] for s in seen) and seen[-1][2] == 90
    assert max(length for _, length in voices.asked) <= 30
    # 너무 짧은 말은 단어로만 찾는다
    assert lab.store.db.execute("SELECT count(*) FROM lines WHERE vec IS NULL").fetchone()[0] == 1
    assert transcripts.background(lab.store).shape == (DIM,)
    # 색인의 나머지는 그대로다
    assert lab.store.db.execute("SELECT state FROM files").fetchall() == [("done",)] and lab.rows("segments") == 2
    voices.asked.clear()
    assert lab.run(voices).done == 0 and not voices.asked and voices.launched == ["speech", "text"]


def test_a_sentence_cut_between_two_pieces_is_joined(lab):
    file = lab.record(content="50")
    # 20초(가장 조용한 곳으로 고르는 자리)에 걸친 문장
    lab.run(Voices([(18.5, 18.9, "내년"), (19.2, 19.8, "예산은"), (20.1, 20.5, "동결"), (20.6, 21.0, "합니다.")]))
    assert lab.store.lines(file) == [(18.5, 21.0, "내년 예산은 동결 합니다.")]
    assert lab.rows("lines_fts") == 1


def everything(lab, file):
    """그 파일에 대해 색인에 남은 것 모두 (번호 빼고)."""
    db = lab.store.db
    return (db.execute("SELECT start, stop, text, vec FROM lines WHERE file = ? ORDER BY start, id", (file,)).fetchall(),
            db.execute("""SELECT body FROM lines_fts WHERE rowid IN (SELECT id FROM lines WHERE file = ?) ORDER BY body""", (file,)).fetchall(),
            db.execute("SELECT state, read_to, duration, detail FROM transcripts WHERE file = ?", (file,)).fetchall())


ACROSS = {     # 조각은 20초마다 잘린다
    "이어지는 문장": [(18.5, 18.9, "내년"), (19.2, 19.8, "예산은"), (20.1, 20.5, "동결"), (20.6, 21.0, "합니다.")],
    "세 조각에 걸친 문장": [(18.8 + n, 19.4 + n, f"낱말{n}") for n in range(24)],
    "마침표로 끝난 문장": [(19.2, 19.8, "끝났습니다."), (20.1, 20.5, "다음"), (20.6, 21.0, "이야기")],
    "쉬었다 시작한 문장": [(17.0, 17.8, "여기서"), (20.1, 20.5, "다시"), (20.6, 21.0, "시작")],
    "걸러진 마지막 문장": [(10, 10.5, "멀쩡한"), (10.6, 11.0, "문장입니다."), *[(11.1 + n * 0.09, 11.15 + n * 0.09, "음") for n in range(98)],
                   (20.1, 20.5, "그다음"), (20.6, 21.0, "말")],
    "경계에서 되풀이한 문장": [(18.0, 18.5, "시청해"), (18.6, 19.0, "주셔서"), (19.1, 19.5, "감사합니다."), (20.1, 20.5, "시청해"),
                     (20.6, 21.0, "주셔서"), (21.1, 21.5, "감사합니다.")],
    "건너뛴 조각": [(19.2, 19.8, "앞의"), (40.1, 40.5, "뒤의"), (40.6, 41.0, "말")],
}


@pytest.mark.parametrize("name", ACROSS)
def test_resumed_transcript_is_the_same_as_an_uninterrupted_one(lab, name):
    """조각마다 멈췄다 잇는다. 문장, 벡터, 단어 색인이 한 번에 받아쓴 것과 같다."""
    kills = lambda second: name == "건너뛴 조각" and second == 20        # noqa: E731
    whole = lab.record("한 번에.m4a", "70")
    assert lab.run(Voices(ACROSS[name], kills=kills)).done == 1
    pieces = lab.record("나눠서.m4a", "70")
    for _ in range(10):
        voices = Voices(ACROSS[name], kills=kills)
        if lab.run(voices, should_yield=lambda: bool(voices.asked)).done:
            break
    a, b = everything(lab, whole), everything(lab, pieces)
    assert a[:2] == b[:2] and a[0] and lab.store.transcript(pieces)[0] == "done"
    if name != "건너뛴 조각":        # 건너뛴 조각의 수는 이어서 할 때 다시 센다
        assert a == b and a[2][0][3] is None


def test_partial_transcript_of_an_older_version_continues_the_sentence(lab):
    file = lab.record(content="50")
    script = ACROSS["이어지는 문장"]
    voices = Voices(script)
    assert lab.run(voices, should_yield=lambda: bool(voices.asked)).stopped
    lab.store.db.execute("UPDATE transcripts SET detail = NULL")       # 이전 버전은 적지 않았다
    lab.store.commit()
    assert lab.run(Voices(script)).done == 1
    assert lab.store.lines(file) == [(18.5, 21.0, "내년 예산은 동결 합니다.")]


@pytest.mark.parametrize("how", ["stop", "yield", "crash"])
def test_interrupted_transcription_continues_where_it_was(lab, how):
    file = lab.record(content="100")
    script = said((3, "첫 문장입니다."), (23, "둘째 문장입니다."), (47, "셋째 문장입니다."), (90, "마지막 문장입니다."))
    first = Voices(script)
    if how == "crash":       # 셋째 조각을 넣기 전에 앱이 통째로 죽은 것처럼: 커밋하지 않은 것은 사라진다
        def words(samples, should_stop):
            if len(first.asked) == 2:
                raise KeyboardInterrupt
            return Voices._words(first, samples)
        first._words = words
        with pytest.raises(KeyboardInterrupt):
            lab.run(first)
    else:
        flag = {"should_stop" if how == "stop" else "should_yield": lambda: len(first.asked) >= 2}
        assert lab.run(first, **flag).stopped
    state, read_to, _ = lab.store.transcript(file)
    assert (state, read_to) == ("partial", 40) and [line[0] for line in lab.store.lines(file)] == [3, 23]
    second = Voices(script)
    assert lab.run(second).done == 1
    assert second.asked[0][0] == 40 and lab.opened[-1] == ("강의.m4a", 40.0)
    assert [line[0] for line in lab.store.lines(file)] == [3, 23, 47, 90]


class StopDuringLookup(dict):
    """엔진 목록. 정한 번째로 글 엔진을 찾은 직후, 화면 스레드가 중지하고 interrupt까지 마친 것처럼 만든다.
    `running`: 떠 있는 엔진을 찾은 것만 센다."""

    def __init__(self, nth, stop, running=False):
        super().__init__()
        self.nth, self.stop, self.running = nth, stop, running

    def _looked(self, name, found):
        if name == "text" and (found or not self.running):
            self.nth -= 1
            if self.nth == 0:
                self.stop()
        return found

    def __contains__(self, name):
        return self._looked(name, super().__contains__(name))

    def get(self, name, default=None):
        return self._looked(name, super().get(name, default))


@pytest.mark.parametrize("nth", range(1, 7))
def test_stopping_at_any_moment_of_adding_sentences_is_a_normal_stop(lab, monkeypatch, nth):
    """글 엔진을 찾는 순간마다 중지해 본다. 오류가 아니라 중지로 끝나고, 닫힌 엔진에 보내거나 새 엔진의 답을 기다리지 않는다."""
    file, stopped, engines = lab.record(content="50"), [], []
    voices = Voices(said((3, "첫 문장입니다."), (23, "둘째 문장입니다."), (43, "셋째 문장입니다.")))

    class Text:
        closed = False

        def embed_texts(self, texts):
            if self.closed:
                raise requests.ConnectionError("closed")
            assert not stopped, "멈춘 뒤에 띄운 엔진은 아무도 닫아 주지 않는다"
            return [vector(len(text)) for text in texts]

        def close(self):
            self.closed = True

    writer = Transcriber(lab.store, voices.recognizer, lambda: engines.append(Text()) or engines[-1], should_stop=lambda: bool(stopped))
    writer._engines = StopDuringLookup(nth, lambda: (stopped.append(1), writer.interrupt()))
    report = writer.run()
    assert report.stopped == bool(stopped) and report.failed == 0 and all(e.closed for e in engines)
    state, read_to, _ = lab.store.transcript(file)
    assert state == ("partial" if stopped else "done") and len(lab.store.lines(file)) == {0: 0, 20: 1, 40: 2, 50: 3}[read_to]
    assert lab.run(Voices(voices.script)).done == (1 if stopped else 0)
    assert [line[0] for line in lab.store.lines(file)] == [3, 23, 43]


def test_unfinished_file_comes_first(lab):
    a, b = lab.record("a.m4a"), lab.record("b.m4a", "100000")
    Transcriber(lab.store, None, None)
    lab.store.begin_transcript(b, "m", 100000)
    lab.store.set_transcript(b, "partial", 40)
    lab.store.commit()
    assert [row[0] for row in transcripts.waiting(lab.store)] == [b, a]
    assert transcripts.counts(lab.store) == {"done": 0, "waiting": 2, "failed": 0}
    assert transcripts.counts(lab.store, lambda path: path.endswith("a.m4a"))["waiting"] == 1


def test_only_finished_recordings_with_sound_are_transcribed(lab):
    lab.record("pending.m4a", state="pending")
    lab.record("failed.m4a", state="failed")
    lab.record("silent.mp4", kind="video", sound_windows="0")
    lab.record("note.txt", kind="doc")
    quiet = lab.record("조용함.m4a", "60 quiet")
    mute = lab.record("소리없음.mp4", "60 silent", kind="video")
    voices = Voices([])
    report = lab.run(voices)
    assert (report.done, report.skipped) == (1, 1) and voices.asked == []       # 소리가 없으면 엔진에 보내지 않는다
    assert lab.store.transcript(quiet)[0] == "done" and lab.store.transcript(mute)[0] == "skipped"
    assert lab.run(voices) == transcripts.Report()


def test_broken_file_fails_after_a_few_tries(lab):
    """색인은 읽은 파일이라 한 번 못 연 것은 도구의 탓일 수 있다. 그래도 끝은 있다."""
    file = lab.record("깨짐.mp4", "broken", kind="video")
    good = lab.record("a.m4a", "30")
    voices = Voices(said((1, "멀쩡한 녹음입니다.")))
    assert lab.run(voices) == transcripts.Report(done=1, later=1) and len(lab.store.lines(good)) == 1
    assert [lab.run(voices) for _ in range(transcripts.TRIES)] == [transcripts.Report(later=1), transcripts.Report(failed=1), transcripts.Report()]
    assert lab.store.transcript(file)[0] == "failed"
    lab.record("깨짐.mp4", "30", kind="video")                # 고쳐진 파일은 다시 받아쓴다
    assert lab.run(voices).done == 1


@pytest.fixture
def cut(monkeypatch):
    """때(초)를 주면 도구가 그 소리까지만 주고 실패한다. 0이면 파일을 열지도 못한다."""
    at, sound, probe = [], media.sound, media.probe

    def broken(source, duration, start=0.0, should_stop=None):
        if at and start < at[0]:
            yield from sound(source, at[0], start)
        if at:
            raise ExtractError("ffmpeg ended before the end of the audio")
        yield from sound(source, duration, start)

    def unread(source, should_stop=None):
        if at == [0]:
            raise ExtractError("ffprobe gave no usable answer")
        return probe(source)

    monkeypatch.setattr(media, "sound", broken)
    monkeypatch.setattr(media, "probe", unread)
    return at


@pytest.mark.parametrize("second", [0, 65])
def test_a_tool_that_failed_once_does_not_end_the_transcription(lab, cut, second):
    """처음부터 잘된 것과 같은 결과가 된다. 전에는 실패로 적어 다시 받아쓰지 않았다."""
    file, voices = lab.record(content="100"), Voices(SPOKEN)
    cut[:] = [second]
    assert lab.run(voices) == transcripts.Report(later=1) and transcripts.counts(lab.store)["waiting"] == 1
    assert [line[0] for line in lab.store.lines(file)] == ([3, 23, 33] if second else [])
    cut.clear()
    assert lab.run(voices) == transcripts.Report(done=1)
    assert [line[0] for line in lab.store.lines(file)] == [3, 23, 33, 47, 70]
    assert lab.store.db.execute("SELECT state, detail, read_to, duration FROM transcripts").fetchall() == [("done", None, 100.0, 100.0)]


def test_a_tool_that_keeps_failing_ends_but_loses_nothing(lab, cut):
    """나아가지 못한 것만 센다. 받아쓴 문장은 남는다."""
    file, voices = lab.record(content="100"), Voices(SPOKEN)
    cut[:] = [45]
    assert lab.run(voices).later == lab.run(voices).later == 1
    cut[:] = [85]
    assert [lab.run(voices) for _ in range(4)] == [transcripts.Report(later=1)] * 2 + [transcripts.Report(failed=1), transcripts.Report()]
    assert [line[0] for line in lab.store.lines(file)][:3] == [3, 23, 33] and lab.store.transcript(file)[1] >= 60


@pytest.mark.parametrize("second", [0, 20])
def test_a_finished_recording_stays_finished_when_the_tool_fails_on_a_part(lab, cut, monkeypatch, second):
    """비운 구간을 다시 하다가 도구가 실패해도 다 받아쓴 파일이고, 그 구간은 다음에 또 해 본다. 거기에도 끝이 있다."""
    file, voices = lab.record(content="100"), Voices(SPOKEN, kills=lambda s: s == 20)
    lab.run(voices)
    voices.kills, cut[:] = lambda s: False, [second]
    for n, wait in enumerate(transcripts.AGAIN):
        later(monkeypatch, wait + 1)
        report = lab.run(voices)
        assert lab.store.transcript(file)[0] == "done" and [gap[2] for gap in lab.store.gaps(file)] == [n + 2], report
        if n == 0 and second:
            break
    if second:
        cut.clear()
        later(monkeypatch, transcripts.AGAIN[1] + 1)
        assert lab.run(voices) == transcripts.Report(done=1) and [line[0] for line in lab.store.lines(file)] == [3, 23, 33, 47, 70]
    else:
        assert report.left is None and lab.run(voices) == transcripts.Report()


def test_file_that_changes_or_goes_away_midway(lab):
    file = lab.record(content="100")
    script = said((3, "첫 문장입니다."), (47, "셋째 문장입니다."))
    voices = Voices(script)
    path = lab.folder / "강의.m4a"
    assert lab.run(voices, progress=lambda p: p.read_to == 40 and path.write_text("100 changed")).later == 1
    assert [s for s, _ in voices.asked] == [0, 20]           # 바뀐 뒤의 소리를 옛 문장에 이어 붙이지 않는다
    lab.record(content="100 changed again")                  # 색인이 다시 읽었다: 옛 문장은 없고 처음부터
    assert lab.store.lines(file) == [] and lab.rows("lines_fts") == 0
    path.unlink()
    assert lab.run(voices).later == 1 and lab.store.transcript(file) is None


def test_file_rewritten_in_place_midway(lab):
    """크기와 고친 시각까지 그대로인 덮어쓰기: 앞부분의 문장에 다른 녹음의 소리를 이어 붙이지 않는다."""
    lab.record(content="100")
    voices, path = Voices(said((3, "첫 문장입니다."), (47, "셋째 문장입니다."))), lab.folder / "강의.m4a"

    def rewrite():
        before = path.stat()
        with open(path, "r+b") as file:
            file.write(b"9")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert (path.stat().st_size, path.stat().st_mtime_ns) == (before.st_size, before.st_mtime_ns)

    assert lab.run(voices, progress=lambda p: p.read_to == 40 and rewrite()).later == 1
    assert [s for s, _ in voices.asked] == [0, 20]


@pytest.mark.parametrize("how", ["deleted", "changed"])
@pytest.mark.parametrize("during", ["speech", "text"])
def test_file_that_goes_away_during_the_last_piece_is_not_finished(lab, how, during):
    """마지막 조각을 엔진에 넘긴 뒤에 지우거나 바꾼다: 그 조각의 문장을 넣지 않고 다 했다고 적지도 않는다."""
    file = lab.record(content="50")
    path = lab.folder / "강의.m4a"
    # 첫 조각의 마지막 문장이 둘째 조각으로 이어진다: 그만둘 때 앞 문장이 사라지면 안 된다
    voices = Voices([(3, 3.4, "얼룩말입니다."), (19.2, 19.9, "내년"), (20.2, 20.6, "예산입니다."), (41, 41.4, "끝입니다.")])
    calls = {"speech": "_words", "text": "_embed"}[during]
    real = getattr(voices, calls)

    def leave(*args):
        if voices.asked and voices.asked[-1][0] == 20 or during == "speech" and int(args[0][0]) == 1020:
            path.unlink(missing_ok=True) if how == "deleted" else path.write_text("50 changed")
        return real(*args)
    setattr(voices, calls, leave)
    report = lab.run(voices)
    assert (report.later, report.done, report.failed) == (1, 0, 0)
    assert lab.store.transcript(file)[:2] == ("partial", 20.0)
    assert [text for *_, text in lab.store.lines(file)] == ["얼룩말입니다.", "내년"] and lab.rows("lines_fts") == 2


def test_file_deleted_right_after_the_last_piece_is_not_finished(lab):
    file = lab.record(content="30")
    path = lab.folder / "강의.m4a"
    voices = Voices(said((1, "얼룩말 이야기입니다.")))
    assert lab.run(voices, progress=lambda p: p.read_to == 30 and path.unlink()).later == 1
    assert lab.store.transcript(file)[0] == "partial"


def test_cloud_only_file_is_not_opened(lab, monkeypatch):
    lab.record()
    monkeypatch.setattr(rules, "is_placeholder", lambda st: True)
    assert lab.run(Voices([])).later == 1 and lab.opened == []


def test_removed_file_takes_its_sentences_with_it(lab):
    file, other = lab.record(content="30"), lab.record("b.m4a", "30")
    lab.run(Voices(said((1, "얼룩말 이야기입니다."))))
    lab.store.remove_file(file)
    lab.store.commit()
    assert [lab.rows(t) for t in ("lines", "lines_fts", "transcripts")] == [1, 1, 1]
    # 이 표를 모르는 이전 버전이 지워도 함께 지워진다
    lab.store.db.execute("DELETE FROM files WHERE id = ?", (other,))
    lab.store.commit()
    assert [lab.rows(t) for t in ("lines", "lines_fts", "transcripts")] == [0, 0, 0]


def test_sentences_of_a_file_changed_by_an_older_version_are_not_used(lab):
    file = lab.record(content="30")
    voices = Voices(said((1, "얼룩말 이야기입니다.")))
    lab.run(voices)
    assert len(Searcher(lab.store).search("얼룩말", None)) == 1
    lab.store.db.execute("UPDATE files SET size = size + 1 WHERE id = ?", (file,))
    lab.store.commit()
    assert lab.store.lines(file) == [] and Searcher(lab.store).search("얼룩말", None) == []
    assert [row[0] for row in transcripts.waiting(lab.store)] == [file]


# 엔진의 문제


def test_piece_that_kills_the_engine_is_left_out(lab):
    file = lab.record(content="100")
    voices = Voices(said((3, "첫 문장입니다."), (23, "둘째 문장입니다."), (47, "셋째 문장입니다.")), kills=lambda s: s == 20)
    assert lab.run(voices).done == 1
    assert [line[0] for line in lab.store.lines(file)] == [3, 47]
    assert [s for s, _ in voices.asked].count(20) == 2       # 두 번만 해 본다


def test_file_that_keeps_killing_the_engine_fails(lab):
    file = lab.record(content="600")
    voices = Voices([], kills=lambda s: True)
    assert lab.run(voices).failed == 1 and lab.store.transcript(file)[0] == "failed"
    assert len(voices.asked) == 2 * transcripts.SKIPS


SPOKEN = said((3, "첫 문장입니다."), (23, "둘째 문장입니다."), (33, "얼룩말 이야기입니다."), (47, "셋째 문장입니다."), (70, "넷째 문장입니다."))


def later(monkeypatch, seconds=transcripts.AGAIN[0] + 1):
    now = time.time() + seconds
    monkeypatch.setattr(transcripts.time, "time", lambda: now)


def test_only_the_part_left_out_is_heard_again_later(lab, monkeypatch):
    """비운 구간만 다시 하고, 결과는 처음부터 잘된 것과 같다."""
    file = lab.record(content="100")
    voices = Voices(SPOKEN, kills=lambda s: s == 20)
    report = lab.run(voices)
    assert report.done == 1 and transcripts.AGAIN[0] - 5 < report.left <= transcripts.AGAIN[0]
    assert [line[0] for line in lab.store.lines(file)] == [3, 47, 70]
    assert transcripts.counts(lab.store) == {"done": 1, "waiting": 0, "failed": 0}
    voices.kills, voices.asked = lambda s: False, []
    assert lab.run(voices) == transcripts.Report(left=pytest.approx(transcripts.AGAIN[0], abs=5)) and not voices.asked      # 아직 때가 아니다
    later(monkeypatch)
    assert lab.run(voices) == transcripts.Report(done=1)
    assert voices.asked == [(20, 20.0)]
    assert [line[0] for line in lab.store.lines(file)] == [3, 23, 33, 47, 70]
    assert Searcher(lab.store).search("얼룩말", None)[0].loc == 33
    assert lab.store.db.execute("SELECT state, detail, read_to FROM transcripts").fetchall() == [("done", None, 100.0)]
    voices.asked = []
    assert lab.run(voices) == transcripts.Report() and not voices.asked


@pytest.mark.parametrize("how", ["whole", "stopped", "one is due", "three"])
def test_parts_left_out_side_by_side_are_all_heard_again(lab, monkeypatch, how):
    """이어진 구간 하나를 다시 한 뒤 어떻게 되든, 바로 뒤 구간의 예약은 그 구간을 들을 때까지 남는다."""
    file = lab.record(content="100")
    voices = Voices(SPOKEN, kills=lambda s: s in ((0, 20, 40) if how == "three" else (20, 40)))
    lab.run(voices)
    left = [gap[:2] for gap in lab.store.gaps(file)]
    assert left == [(0, 20), (20, 40), (40, 60)][how != "three":]
    if how == "one is due":
        lab.store.db.execute("UPDATE speech_gaps SET after = after + 100 WHERE start = 40")
        lab.store.commit()
    later(monkeypatch)
    voices.kills, voices.asked = lambda s: False, []
    report = lab.run(voices, should_yield=lambda: bool(voices.asked) and how in ("stopped", "three"))
    if how != "whole":
        assert report.stopped == (how != "one is due") and voices.asked == [(left[0][0], 20.0)]
        assert [gap[:2] for gap in lab.store.gaps(file)] == left[1:]
        later(monkeypatch, 10000)
        lab.run(voices)
    assert [line[0] for line in lab.store.lines(file)] == [3, 23, 33, 47, 70]
    assert not lab.store.gaps(file) and lab.store.transcript(file)[0] == "done"


def test_sound_that_ends_inside_a_part_leaves_the_next_part(lab, monkeypatch):
    """적힌 길이보다 소리가 먼저 끝난 구간도 자기 예약만 지운다."""
    file = lab.record(content="100")
    lab.run(Voices(SPOKEN, kills=lambda s: s in (20, 40)))
    later(monkeypatch)
    real = media.sound
    monkeypatch.setattr(media, "sound", lambda source, duration, start=0.0, should_stop=None:
                        real(source, min(duration, 30) if start < 30 else duration, start, should_stop))
    voices = Voices(SPOKEN)
    lab.run(voices, should_yield=lambda: bool(voices.asked))
    assert [gap[:2] for gap in lab.store.gaps(file)][-1] == (40, 60)


def test_a_part_that_never_works_is_given_up(lab, monkeypatch):
    lab.record(content="100")
    voices = Voices(SPOKEN, kills=lambda s: s == 20)
    lab.run(voices)
    for wait in transcripts.AGAIN:
        voices.asked = []
        later(monkeypatch, wait + 1)
        report = lab.run(voices)
        assert [s for s, _ in voices.asked] == [20, 20]
    assert report.left is None
    voices.asked = []
    later(monkeypatch, 10 ** 6)
    assert lab.run(voices) == transcripts.Report() and not voices.asked
    assert lab.store.db.execute("SELECT state, detail FROM transcripts").fetchall() == [("done", "left out 1 parts")]


def test_a_file_that_kept_stopping_continues_when_the_engine_works_again(lab, monkeypatch):
    file = lab.record(content="300")
    script = said((5, "첫 문장입니다."), (45, "둘째 문장입니다."), (130, "셋째 문장입니다."), (290, "끝 문장입니다."))
    voices = Voices(script, kills=lambda s: True)
    assert lab.run(voices).failed == 1
    later(monkeypatch)
    assert lab.run(voices).failed == 1                       # 아직 안 된다
    assert transcripts.counts(lab.store)["failed"] == 1
    later(monkeypatch, transcripts.AGAIN[1] + 1)
    voices.kills = lambda s: False
    assert lab.run(voices).done == 1
    assert [line[0] for line in lab.store.lines(file)] == [5, 45, 130, 290]
    assert lab.store.db.execute("SELECT state, detail FROM transcripts").fetchall() == [("done", None)]


@pytest.mark.parametrize("how", ["stop", "change"])
def test_stopping_or_changing_while_a_part_is_heard_again(lab, monkeypatch, how):
    file = lab.record(content="100")
    voices = Voices(SPOKEN, kills=lambda s: s == 20)
    lab.run(voices)
    later(monkeypatch)
    voices.kills = lambda s: False
    real, stop = voices._words, []

    def words(samples, should_stop=lambda: False):
        heard = real(samples, should_stop)
        if how == "stop":
            stop.append(1)
            raise Stopped
        (lab.folder / "강의.m4a").write_text("101 changed")
        return heard
    voices._words = words
    report = lab.run(voices, should_stop=lambda: bool(stop))
    assert (report.stopped, report.later) == ((True, 0) if how == "stop" else (False, 1))
    assert [line[0] for line in lab.store.lines(file)] == [3, 47, 70] and len(lab.store.gaps(file)) == 1
    if how == "stop":
        voices._words = real
        assert lab.run(voices).done == 1 and len(lab.store.lines(file)) == 5


def test_parts_left_out_by_an_older_version_are_found_and_heard(lab):
    """예전 버전은 어디를 비웠는지 적지 않았다. 처음부터 다시 받아쓰지 않는다."""
    done, stopped = lab.record("a.m4a", "200"), lab.record("b.m4a", "400")
    for file, state, detail, read_to, lines in (
            (done, "done", "left out 1 parts", 200.0, [(3, 18), (22, 38), (62, 99), (101, 139), (141, 199.5)]),
            (stopped, "failed", transcripts.KEPT_STOPPING, 80.0, [(2, 19)])):
        lab.store.ensure_transcripts()
        lab.store.begin_transcript(file, speech.MODEL_NAME, 0)
        for start, stop in lines:
            lab.store.add_line(file, start, stop, "전에 받아쓴 문장입니다.", None)
        lab.store.db.execute("UPDATE transcripts SET duration = ? WHERE file = ?", (200.0 if file == done else 400.0, file))
        lab.store.set_transcript(file, state, read_to, detail)
    lab.store.db.execute("DROP TABLE IF EXISTS speech_gaps")
    lab.store._gaps = False
    lab.store.commit()
    voices = Voices(said((45, "얼룩말 이야기입니다."), (150, "뒤의 문장입니다.")))
    assert lab.run(voices).done == 2
    assert [(s, n) for s, n in voices.asked if s < 62][:1] == [(38, 24.0)]
    assert min(s for s, _ in voices.asked[1:]) == 19         # 그만둔 파일: 비운 구간, 그리고 멈춘 80초부터 끝까지
    assert sum(n for _, n in voices.asked[1:]) == 400 - 19
    assert [line[0] for line in lab.store.lines(done)] == [3, 22, 45, 62, 101, 141]
    assert [line[0] for line in lab.store.lines(stopped)] == [2, 45, 150]


@pytest.mark.parametrize("windows, pieces, parts", [
    ([(0, 30)], 1, [(2, 30)]),
    ([(0, 30), (25, 55), (1000, 1030)], 1, [(2, 55), (1000, 1030)]),
    ([(0, 30)], 3, [(2, 3600)]),              # 소리가 있는 곳에 다 들어가지 않는다: 어딘지 모르므로 모두
    ([], 1, [(2, 3600)]),
])
def test_only_places_with_sound_are_taken_for_parts_left_out(lab, windows, pieces, parts):
    """예전 버전의 기록: 거의 말이 없는 한 시간짜리 녹음을 통째로 다시 듣지 않는다."""
    file = lab.record(content="3600")
    lab.store.ensure_transcripts()
    lab.store.db.execute("DELETE FROM segments")
    for at, (start, stop) in enumerate(windows):
        lab.store.add_segment(file, "audio", "audio", loc=float(start), loc_end=float(stop), vector=vector(at))
    lab.store.begin_transcript(file, speech.MODEL_NAME, 3600)
    lab.store.add_line(file, 1, 2, "전에 받아쓴 문장입니다.", None)
    lab.store.set_transcript(file, "done", 3600.0, f"left out {pieces} parts")
    lab.store.db.execute("DROP TABLE IF EXISTS speech_gaps")
    lab.store._gaps = False
    lab.store.commit()
    transcripts.find_gaps(lab.store)
    assert [gap[:2] for gap in lab.store.gaps(file)] == parts


def test_a_changed_or_removed_file_takes_its_gaps_with_it(lab):
    file = lab.record(content="100")
    lab.run(Voices(SPOKEN, kills=lambda s: s == 20))
    assert lab.rows("speech_gaps") == 1
    lab.record(content="101")
    assert lab.rows("speech_gaps") == 0
    lab.run(Voices(SPOKEN, kills=lambda s: s == 20))
    lab.store.db.execute("DELETE FROM files WHERE id = ?", (file,))      # 이 표를 모르는 이전 버전이 지워도
    lab.store.commit()
    assert lab.rows("speech_gaps") == 0


def test_dead_engine_blames_no_file(lab):
    file = lab.record()
    with pytest.raises(EngineTrouble):
        lab.run(Voices([], dead=True))
    assert lab.store.transcript(file)[0] == "partial" and transcripts.counts(lab.store)["failed"] == 0


def test_text_engine_is_launched_again_once(lab):
    file = lab.record(content="30")
    voices = Voices(said((1, "얼룩말 이야기입니다.")))
    real, failures = voices._embed, [requests.ConnectionError("reset")]

    def embed(texts):
        if failures:
            raise failures.pop()
        return real(texts)
    voices._embed = embed
    assert lab.run(voices).done == 1 and voices.launched == ["speech", "text", "text"]
    lab.record(content="31")
    failures += [requests.ConnectionError("reset")] * 9
    with pytest.raises(EngineTrouble):
        lab.run(voices)
    assert lab.store.lines(file) == [] and lab.store.transcript(file)[:2] == ("partial", 0)


def test_rejected_sentence_is_still_found_by_word(lab):
    file = lab.record(content="30")
    voices = Voices(said((1, "거부되는 얼룩말 문장입니다."), (10, "평범한 문장입니다.")))
    real = voices._embed

    def embed(texts):
        if any("거부" in text for text in texts):
            raise InputRejected("no")
        return real(texts)
    voices._embed = embed
    assert lab.run(voices).done == 1
    assert len(lab.store.lines(file)) == 2 and Searcher(lab.store).search("거부되는", None)[0].loc == 1


def test_stopping_while_an_engine_starts_is_not_an_error(lab):
    lab.record()
    stop = []

    def launch():
        stop.append(True)
        raise RuntimeError("llama-server startup stopped")
    voices = Voices([])
    voices.recognizer = launch
    assert lab.run(voices, should_stop=lambda: bool(stop)).stopped


def test_nothing_said_reaches_the_log(lab, caplog):
    caplog.set_level(logging.DEBUG)
    lab.record("비밀스러운이름.m4a", "100")
    lab.run(Voices(said((3, "얼룩말 비밀입니다."), (23, "둘째 문장입니다.")), kills=lambda s: s == 40))
    assert "speech engine" in caplog.text and "비밀" not in caplog.text


# 지어낸 문장


def test_made_up_sentences_are_left_out():
    line = speech.Line
    keep = [line(0, 3, "네, 네, 네. 그렇게 하겠습니다."), line(3, 4, "네."), line(4, 5, "네."), line(5, 9, "하하하하하 정말요?"),
            line(9, 14, "예산은 삼백오십만 원에서 사백만 원으로 올랐습니다.")]
    assert speech.trusted(keep) == keep
    loop = line(0, 30, "감사합니다. " * 40)
    letters = line(0, 30, "아" * 300)
    phrase = line(0, 30, "그래서 " + "다음 영상에서 만나요 " * 12)
    fast = line(0, 1, "한 번에 말할 수 없을 만큼 긴 글이 일 초 만에 쏟아져 나오면 지어낸 것으로 봅니다")
    dots = line(0, 3, "... !!")
    assert speech.trusted([loop, letters, phrase, fast, dots]) == []
    again = [line(n, n + 1, "시청해 주셔서 감사합니다.") for n in range(5)]
    assert speech.trusted(again) == again[:1] and speech.trusted(again, ["시청해 주셔서 감사합니다."]) == []


def test_made_up_sentences_do_not_reach_the_results(lab):
    file = lab.record(content="60")
    lab.run(Voices([*said((3, "얼룩말을 보았습니다.")), *[(20 + n * 0.05, 20 + n * 0.05, "얼룩말") for n in range(190)]]))
    assert [line[0] for line in lab.store.lines(file)] == [3]
    hit = Searcher(lab.store).search("얼룩말", TOPIC["얼룩말"])[0]
    assert [m for m in hit.moments if m.kind == "speech"] == [Moment(3, 3.9, "speech", "얼룩말을 보았습니다.")]


def test_quiet_place_is_where_the_sound_is_cut():
    rng = np.random.default_rng(1)
    samples = rng.normal(0, 3000, 40 * RATE).astype(np.int16)
    samples[int(25.0 * RATE):int(25.6 * RATE)] = 0
    assert 25.0 <= speech.first_cut(samples) / RATE <= 25.6
    assert not speech.is_silent(samples) and speech.is_silent(np.zeros(RATE * 30, np.int16))
    word = np.zeros(RATE * 30, np.int16)
    word[:RATE] = samples[:RATE] // 100          # 아주 작게 한 마디
    assert not speech.is_silent(word)


# 옛 색인


def test_old_index_is_left_alone_until_the_first_transcript(lab):
    lab.record()
    before = lab.store.db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    Searcher(lab.store).search("강의", vector(1))
    assert transcripts.counts(lab.store) == {"done": 0, "waiting": 1, "failed": 0} and lab.store.lines(1) == []
    assert lab.store.db.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall() == before


def test_interrupted_upgrade_leaves_the_index_as_it_was(lab):
    file = lab.record()
    statements = []
    real = lab.store.db

    class Failing:
        """셋째 문장을 실행하다 앱이 죽은 것처럼."""

        def execute(self, sql, *rest):
            if sql.lstrip().startswith("CREATE"):
                statements.append(sql)
                if len(statements) == 3:
                    raise sqlite3.OperationalError("disk I/O error")
            return real.execute(sql, *rest)

        def __getattr__(self, name):
            return getattr(real, name)
    before = real.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall()
    lab.store.db = Failing()
    with pytest.raises(sqlite3.OperationalError):
        lab.store.ensure_transcripts()
    lab.store.db = real
    assert real.execute("SELECT name FROM sqlite_master ORDER BY name").fetchall() == before
    assert not lab.store.has_transcripts() and lab.rows("segments") == 2
    assert lab.run(Voices(said((1, "얼룩말 이야기입니다.")))).done == 1 and lab.store.lines(file)


# 찾기


def speak(store, file, *lines, model="m"):
    """lines: (시작, 끝, 글, 벡터 또는 None)"""
    store.ensure_transcripts()
    if transcripts.background(store) is None:
        store.db.execute("INSERT INTO meta(key, value) VALUES(?, ?)",
                         (transcripts.BACKGROUND_KEY, (vector(77) * 0.3).astype("<f4").tobytes().hex()))
    store.begin_transcript(file, model, 120.0)
    for start, stop, text, vec in lines:
        store.add_line(file, start, stop, text, vec)
    store.set_transcript(file, "done", 120.0)
    store.commit()


def found(hits):
    return [(h.path, h.score, h.z, h.segment, h.segment_id, h.loc, h.excerpt, h.moments) for h in hits]


def test_other_files_keep_their_scores_and_order(tmp_path):
    """받아쓴 내용이 없는 파일의 점수·순서·가리키는 곳은 하나도 달라지지 않는다."""
    def ask(store):
        finder = Searcher(store)
        return [found(finder.search(text, None if seed is None else vector(seed), kinds=kinds, limit=100))
                for text, seed, kinds in QUERIES]
    with build(tmp_path / "index.sqlite") as store:
        before = ask(store)
        store.ensure_transcripts()
        assert ask(store) == before                 # 표만 생겼을 때는 완전히 같다
        spoken = [(file, path) for file, path in store.db.execute("SELECT id, path FROM files WHERE kind = 'audio' LIMIT 4")]
        for n, (file, _) in enumerate(spoken):
            speak(store, file, *[(s, s + 4, f"얼룩말 줄무늬 비용 회의 {s}", near(vector(1 + n % 3), 9000 + s, .7)) for s in range(0, 100, 5)])
        after = ask(store)
    paths = {path for _, path in spoken}
    raised = 0
    for old, new in zip(before, after, strict=True):
        assert [h for h in new if h[0] not in paths] == [h for h in old if h[0] not in paths]
        was = {h[0]: h[1] for h in old}
        for hit in new:
            if hit[0] in paths:                     # 받아쓴 녹음의 점수는 오르기만 한다
                assert hit[1] >= was.get(hit[0], 0)
                raised += hit[1] > was.get(hit[0], 0)
    assert raised > 5


@pytest.fixture
def library(tmp_path):
    with build(tmp_path / "index.sqlite") as store:
        yield store, store.db.execute("SELECT id FROM files WHERE path LIKE '%clip_01.audio'").fetchone()[0]


def test_found_by_meaning_and_by_exact_words(library):
    store, file = library
    speak(store, file, (12.5, 16.0, "초원에 사는 줄무늬 동물", near(vector(5), 8001, .8)),
          (61.0, 64.0, "프로젝터가 고장 나서 회의를 미뤘습니다.", vector(8002)), (90.0, 92.0, "다음 주에 봅시다.", vector(8003)))
    finder = Searcher(store)
    hit = finder.search("아무 단어도 겹치지 않는 말", vector(5))[0]
    assert (hit.segment, hit.loc, hit.loc_end, hit.excerpt) == ("speech", 12.5, 16.0, "초원에 사는 줄무늬 동물")
    assert hit.moments[0] == Moment(12.5, 16.0, "speech", "초원에 사는 줄무늬 동물")
    # 조사가 붙어 있어도 찾고, 찾은 단어를 표시한다
    hit = next(h for h in finder.search("프로젝터 고장", vector(6)) if h.path.endswith("clip_01.audio"))
    assert (hit.loc, seen(hit.excerpt)) == (61.0, "«프로젝터가» «고장» 나서 회의를 미뤘습니다.")
    assert finder.search("프로젝터 고장", None)[0].loc == 61.0           # 뜻 없이 단어만으로도
    # 단어가 한 문장에 모두 있어야 한다: 흔한 단어 하나로 긴 녹음이 끼어들지 않는다
    assert finder.search("프로젝터 구매 영수증", None) == []
    assert finder.search("고장 봅시다", None) == []


@pytest.fixture
def talks(tmp_path):
    """소리 창은 저마다 다른 녹음 셋. 이름으로 부른다."""
    with build(tmp_path / "index.sqlite") as store:
        files = [file for (file,) in store.db.execute("SELECT id FROM files WHERE kind = 'audio' ORDER BY path LIMIT 3")]

        def order(text, seed):
            by = {store.db.execute("SELECT path FROM files WHERE id = ?", (file,)).fetchone()[0]: name for file, name in zip(files, "가나다")}
            return "".join(by[hit.path] for hit in Searcher(store).search(text, None if seed is None else vector(seed), limit=100) if hit.path in by)
        yield store, files, order


def test_recording_that_says_it_comes_before_one_that_only_means_it(talks):
    store, (a, b, c), order = talks
    speak(store, a, (5.0, 6.0, "완전 냉동.", near(vector(5), 1, .95)))
    speak(store, b, (8.0, 12.0, "겨울에 빙판을 통과하면 소음이 납니다.", near(vector(5), 2, .3)))
    assert order("빙판", 5)[:2] == "나가"
    # 아무도 말하지 않은 단어면 뜻이 가까운 순서 그대로다
    assert order("살얼음", 5)[0] == "가"
    # 30초 소리 창이 비슷할 뿐인 녹음도, 다 받아썼는데 그 말이 없으면 위에 오지 않는다
    store.add_segment(c, "audio", "audio", loc=0.0, loc_end=30.0, vector=vector(5))
    speak(store, c, (1.0, 2.0, "다른 이야기입니다.", vector(8003)))
    assert order("빙판", 5)[0] == "나"
    # 아직 받아쓰는 중이면 나머지에서 말했을 수 있어 소리 창의 순위를 지킨다
    store.set_transcript(c, "partial", 30.0)
    store.commit()
    assert order("빙판", 5)[0] == "다"


def test_recordings_without_sentences_or_found_by_name_are_not_moved(talks):
    store, (a, b, c), order = talks
    for file in (a, c):
        store.add_segment(file, "audio", "audio", loc=0.0, loc_end=30.0, vector=vector(5))
    store._add_name_row(c, "빙판 소리.wav")
    store.commit()
    speak(store, b, (8.0, 12.0, "겨울에 빙판을 통과하면 소음이 납니다.", near(vector(5), 2, .3)))
    speak(store, a)                                              # 다 받아썼지만 말이 없는 연주
    speak(store, c, (1.0, 2.0, "다른 이야기입니다.", vector(8003)))    # 이름에 검색어가 있다
    assert order("빙판", 5) == "다가나"


def test_picture_in_a_video_keeps_its_place(talks):
    store, (a, b, _), order = talks
    store.db.execute("UPDATE files SET kind = 'video' WHERE id = ?", (a,))
    store.add_segment(a, "frame", "image", loc=0.0, loc_end=3.0, vector=vector(5))
    store.commit()
    speak(store, a, (5.0, 6.0, "완전 냉동.", vector(8001)))
    speak(store, b, (8.0, 12.0, "빙판을 통과합니다.", near(vector(5), 2, .3)))
    assert order("빙판", 5)[:2] == "가나"


@pytest.mark.parametrize("line", [vector(8001), near(vector(5), 1, .9)], ids=["sound", "sentence"])
def test_video_whose_sound_is_closer_than_its_matching_picture_keeps_its_place(talks, line):
    store, (a, b, _), order = talks
    store.db.execute("UPDATE files SET kind = 'video' WHERE id = ?", (a,))
    store.add_segment(a, "frame", "image", loc=15.0, loc_end=17.0, vector=near(vector(5), 3, .7))
    store.add_segment(a, "audio", "audio", loc=0.0, loc_end=30.0, vector=near(vector(5), 4, .8))
    store.commit()
    speak(store, a, (5.0, 6.0, "한밤중 교통 정보", line))
    alone = {hit.path: hit.score for hit in Searcher(store).search("빙판", vector(5), limit=100)}
    speak(store, b, (8.0, 12.0, "빙판을 통과합니다.", near(vector(5), 2, .3)))
    assert order("빙판", 5)[:2] == "가나"
    path = store.db.execute("SELECT path FROM files WHERE id = ?", (a,)).fetchone()[0]
    after = {hit.path: hit.score for hit in Searcher(store).search("빙판", vector(5), limit=100)}
    assert after[path] == pytest.approx(alone[path], rel=1e-6)          # 다른 녹음이 그 말을 했다고 점수가 바뀌지 않는다


SAYS = [        # (검색어, 검색어를 말한 문장, 말하지 않은 문장)
    # 조사와 어미
    ("API 문서", "그 API를 설명하는 문서를 썼어요.", "AP 문서만 봤어요."),
    ("커피를 주문", "커피 주문하실래요?", "커피를 마셨다"),
    ("커피 한 잔을 주문", "커피 한 잔 주문했습니다", "커피주문 했습니다"),
    ("서울 시청 앞", "지금 서울 시청 앞이에요.", "서울 시청에서 앞서 말했듯이"),
    # 띄어쓰기는 받아쓰기가 정한다
    ("동성 결혼", "동성결혼 합법화 법안", "동성 친구의 이야기"),
    ("동성결혼", "동성 결혼 합법화 법안", "동성 친구의 이야기"),
    ("커피 주문", "커피주문 했습니다", "커피를 마셨다"),
    ("커피주문", "커피 주문했습니다", "커피 한 잔 주문"),
    ("지하철 출구 앞", "지하철출구앞", "지하철출구에서 만나요"),
    ("커피 한 잔 주문", "커피한잔을주문했어요", "커피한잔을 마셨어요"),
    ("이 침략은 드래군", "이침략은드래군 작전이라 불렸다", "저 침략은 달랐다"),
    # 한 글자 단어도 모두 말해야 한다
    ("커피 한 잔", "따뜻한 커피 한 잔을 마셨다", "커피 다섯 잔을 마셨다"),
    ("커피 한 잔 주문", "커피 한 잔 주문 했습니다", "커피주문 했습니다"),
    ("커피 한 잔 주문", "커피주문 한 잔 했습니다", "커피주문 다섯 잔 했습니다"),
    ("커피 한 잔 주문", "커피 한잔 주문", "커피주문"),
    # 단위
    ("회의 자료 한 부", "회의자료 한부", "회의자료"),
    ("열차 두 대 출발", "열차 두대가 출발", "열차출발"),
    ("기차 한 대 도착", "기차 한 대가 도착", "기차 한국 도착"),
    ("회의 2 시 시작", "회의 2시에 시작", "회의 12시에 시작"),
    ("3만 원", "3만 원입니다", "3 원입니다"),
    # 지명과 방향
    ("서울 시청 앞", "서울시청앞에서 만나요", "서울시청"),
    ("비상 출구 쪽", "비상출구쪽으로 가세요", "비상출구"),
    ("한강 공원", "한강공원에서", "한 강사가 공원에서"),
    # 숫자
    ("버전 2 배포", "버전 2 배포", "버전배포"),
    ("버전 2 배포", "버전2 배포했습니다", "버전 3 배포했습니다"),
    ("버전 2 배포", "버전 2를 배포", "버전 2.1 배포"),
    ("버전 2.1 배포", "버전 2.1을 배포", "버전 1.2 배포"),
    ("버전 12 배포", "버전 12 배포", "버전 1 2 배포"),
    ("3000원", "모두 3,000원입니다", "모두 13,000원입니다"),
    # 숫자는 통째로 같아야 한다. 맞는 문장이 붙여 쓴 말이라 그 숫자가 단어로 따로 나오지 않아도 그렇다
    ("요금 100 원", "요금100원", "요금 1000 원"),
    ("요금 100 원", "요금100원이요", "요금 100만 원"),
    ("요금 100", "요금100", "요금 100.5"),
    ("출구 101", "출구101안내", "출구 1010"),
    ("버전 2.1 배포", "버전2.1배포", "버전 2.10 배포"),
    ("버전 2.1 배포", "버전2.1배포", "버전 2.1.3 배포"),
    ("금액 1,000 원", "금액1,000원", "금액 1,000,000 원"),
    ("1만 원", "1만원입니다", "1만 2천 원입니다"),
    ("1만 2천 원", "1만2천원입니다", "2천 원입니다"),
    ("3천 원", "3천원입니다", "3천만 원입니다"),
    ("3만 원", "3만원이에요", "3만 5천 원이에요"),
    ("피자 2", "피자 2조각", "피자 2조 원"),
    ("GPT4 시험", "GPT4시험", "GPT45 시험"),
    # 시각
    ("회의 3:30", "회의 3:30에", "회의 3:35에"),
    ("회의 3:30", "회의는 3시 30분", "회의는 13시 30분"),
    ("점수 3:3", "점수는 3:3", "점수는 3:30"),
    ("3 회의", "3 회의", "3:30 회의"),
    # 단위가 붙은 수
    ("3층 회의실", "3층회의실", "13층 회의실"),
    ("100원 동전", "100원짜리 동전", "1100원 동전"),
    ("3일 휴가", "3일간 휴가", "13일 휴가"),
    # 한 글자 단위로 시작하는 다른 단위
    ("2차 회의", "2차는 회의", "2차원 회의"),
    ("2시 회의", "2시쯤 회의", "2시간 회의"),
    ("5개 구매", "5개를 구매", "5개월 구매"),
    ("회의 3시", "회의 3시 간단히", "회의 3시간"),
    ("10분 휴식", "10분의 휴식", "10분의 1 휴식"),
    ("2차 도로", "2차선발 도로", "2차선 도로"),
    ("1등 상품", "1등이 상품", "1등급 상품"),
    ("2인 좌석", "2인용 좌석", "2인분 좌석"),
    ("4호 출구", "4호기 출구", "4호선 출구"),
    ("2군 연습", "2군은 연습", "2군데 연습"),
    # 영어
    ("plan B review", "Plan B review is done", "planreview is done"),
    ("plan B review", "planB review is done", "Plan A review is done"),
    ("plan A review", "The plan A review", "The plan B review"),
    ("A 그룹 결과", "A그룹 결과는", "B그룹 결과는"),
    ("A team", "the A team won", "the B team won"),
    ("vitamin a", "Vitamin A is good", "Vitamin C is good"),
    ("새 API 배포", "새API배포", "새 AP 배포"),
    ("new API rollout", "the newAPIrollout", "renewAPI rollout"),
    ("water fall", "the waterfall is loud", "the water is loud"),
    ("waterfall", "the water fall is loud", "the watering is loud"),
    ("design review", "We designed it and are reviewing it", "the designer left"),
    # 한 글자 단어만 있는 검색어
    ("눈 속", "눈속에서 놀았다", "눈썹 속눈썹"),
    ("집 앞", "집 앞이야", "집안에 앞치마가"),
    ("비", "비가 온다", "비행기가 온다"),
    # 띄어 쓰면 다른 말
    ("이사회", "이사회를 열었다", "이 사회는 달라졌다"),
    ("전화기", "전화기가 울린다", "전화 기다릴게요"),
    ("커피주문", "커피주문", "커피, 주문"),
]


@pytest.mark.parametrize("query, says, other", SAYS, ids=[f"{query} - {says}" for query, says, _ in SAYS])
def test_which_sentences_say_the_words(talks, query, says, other):
    store, (a, b, _), order = talks
    speak(store, a, (1.0, 2.0, other, None))
    assert order(query, None) == ""
    speak(store, b, (1.0, 2.0, says, None))
    assert order(query, None) == "나"


ATTACHED = [        # (검색어, 뒤에 다른 말을 붙여 쓴 문장, 그 단어만 통째로 말한 다른 문장)
    ("약속 3시", "약속 3시30분", "3시 남은시간"),
    ("회의 3층", "회의 3층회의실", "3층 공사"),
    ("주소 301호", "주소 301호실", "301호 열쇠"),
    ("일정 12월", "일정 12월31일", "12월 날씨"),
    ("발표 2차", "발표 2차회의", "2차 접종"),
    ("3층 화재", "3층건물 화재", "3층은 비었다"),
    ("3번 출구", "3번째 출구", "3번을 눌러"),
    ("회의 3:30", "회의 3시30분까지야", "3시 30분 기차"),
    ("API 배포", "Apiary 배포", "API를 설명"),
    ("new API rollout", "new Apiary rollout", "the API"),
    ("속도 100", "속도 100km", "100을 넘었다"),
]


@pytest.mark.parametrize("query, attached, part", ATTACHED, ids=[query for query, *_ in ATTACHED])
def test_other_recordings_do_not_decide_what_a_sentence_says(talks, query, attached, part):
    """QA에서 나온 것: 아무 녹음이나 "3시"를 통째로 말하면 "약속 3시30분"이 결과에서 사라졌다. 통째로 말한 녹음이 위에 올 뿐이다."""
    store, (a, b, c), order = talks
    speak(store, a, (1.0, 2.0, attached, None))
    assert order(query, None) == "가"
    speak(store, b, (1.0, 2.0, part, None))
    assert order(query, None) == "가"
    speak(store, c, (1.0, 2.0, query, None))
    assert order(query, None) == "다가"


def test_what_is_found_in_a_large_index_is_what_is_found_alone(tmp_path):
    """표의 문장을 모두 한 녹음에 넣고 찾은 문장은, 그 문장 하나만 있을 때 찾은 것과 같다."""
    texts = list(dict.fromkeys(text for _, *pair in SAYS + ATTACHED for text in pair))
    queries = list(dict.fromkeys(query for query, *_ in SAYS + ATTACHED))

    def told(name, texts):
        with build(tmp_path / f"{name}.sqlite") as store:
            speak(store, 2, *((i * 5.0, i * 5 + 3.0, text, None) for i, text in enumerate(texts)))
            finder = Searcher(store)
            return {(query, last): {m.text for hit in finder.search(query, None, {"audio"}, prefix_last=last) for m in hit.moments}
                    for query in queries for last in (False, True)}

    together = told("all", texts)
    assert sum(map(len, together.values())) > 2 * len(queries)
    for text in random.Random(3).sample(texts, 12):
        for asked, alone in told(texts.index(text), [text]).items():
            assert (text in alone) == (text in together[asked]), (asked, text)


def test_recordings_that_say_it_whole_come_first_then_attached_then_meaning(talks):
    store, (a, b, c), order = talks
    speak(store, a, (1.0, 2.0, "완전 냉동.", near(vector(5), 1, .95)))
    speak(store, b, (1.0, 2.0, "약속 3시30분", near(vector(5), 2, .6)))
    assert order("약속 3시", 5)[:2] == "나가"
    speak(store, c, (1.0, 2.0, "약속 3시", near(vector(5), 3, .1)))
    assert order("약속 3시", 5)[:3] == "다나가"
    # 한 녹음에 둘 다 있으면 통째로 말한 문장을 가리키고, 붙여 쓴 문장도 찾은 문장으로 보인다
    speak(store, c, (1.0, 2.0, "약속 3시30분", None), (5.0, 6.0, "약속 3시", None))
    hit = Searcher(store).search("약속 3시", None)[0]
    assert (hit.loc, [m.text for m in hit.moments]) == (5.0, ["약속 3시30분", "약속 3시"])


def test_recordings_with_attached_words_keep_their_own_order(talks):
    """통째로 말한 녹음이 하나 늘었다고 나머지의 순서가 바뀌지 않는다."""
    store, (a, b, c), order = talks
    speak(store, a, (1.0, 2.0, "약속 3시30분", near(vector(5), 1, .3)))
    speak(store, b, (1.0, 2.0, "약속 3시40분", near(vector(5), 2, .6)))
    assert order("약속 3시", 5)[:2] == "나가"
    speak(store, c, (1.0, 2.0, "약속 3시", near(vector(5), 3, .1)))
    assert order("약속 3시", 5)[:3] == "다나가"


def test_looking_at_all_sentences_at_once_agrees_with_reading_each():
    """문장이 많으면 단어가 나온 자리를 한꺼번에 찾아 읽을 문장을 줄인다(saying.Lines). 하나씩 읽었을 때와 답이 같아야 한다."""
    chance = random.Random(7)
    pieces = ["회의", "자료", "앞", "한", "이", "를", "만", "에서", "층", "차", "원", "시", "분", "간", "100", "10", "1", "0", "2.1", "3:30", "1,000", "만",
              "천", "api", "API", "a", "A", "b", "plan", "s", "é", "ก", "बि", "😀", "𠀀", "_", "입니다", "짜리", "고양", "고양이", "포도", "포도가", "은", "였던", "이요"]
    gaps = ["", "", " ", " ", "  ", "-", ",", ", ", ". ", ".", ":", "\n"]
    bodies = ["".join(chance.choice(pieces) + chance.choice(gaps) for _ in range(chance.randint(0, 7))) for _ in range(500)] + ["", " ", "끝"]
    lines = saying.Lines([bodies[:200], [], bodies[200:]])
    kinds, bare = {"확실": 0, "읽어 봄": 0, "아님": 0}, 0
    for _ in range(120):
        query = "".join(chance.choice(pieces) + chance.choice(["", " ", " "]) for _ in range(chance.randint(1, 4)))
        words = [replace(word, open=chance.random() < .3) for word in saying.query_words(query, STOPWORDS, strip_particle, NOUN_ENDINGS)]
        bare += sum(bool(word.bare) for word in words)
        whole = chance.random() < .3
        maybe, sure = lines.look(words, whole)
        for row, body in enumerate(bodies):
            told = saying.said(body, words, whole)
            for number, word in enumerate(words):
                if word.counts or word.article:
                    assert maybe[number, row] >= (number in told) >= sure[number, row], (query, body, word)
                    kinds["확실" if sure[number, row] else "읽어 봄" if maybe[number, row] else "아님"] += 1
    assert kinds["확실"] > kinds["읽어 봄"] > 0 and bare > 10        # "고양이"처럼 조사로 보이는 글자로 끝난 단어도 있었다


def test_only_doubtful_sentences_are_read(talks, monkeypatch):
    """검색은 글자를 칠 때마다 한다. 문장이 많아도 흔한 단어나 없는 단어로 찾을 때 문장을 하나하나 읽지 않고, 글을 메모리에 두지도 않는다."""
    store, (a, b, _), order = talks
    speak(store, a, *((i * 4.0, i * 4 + 3.0, f"오늘 논의할 회의 자료에 있는 신제품 일정과 고객 요청에 대한 답변입니다 {i}", None) for i in range(3000)))
    speak(store, b, (1.0, 2.0, "회의자료는 어디에 있나요", None))
    tracemalloc.start()
    spoken = Spoken(store)
    kept = tracemalloc.get_traced_memory()[0] - spoken.matrix.nbytes
    tracemalloc.stop()
    assert len(spoken) == 3001 and kept < 3001 * 250         # 전에는 한 문장에 600바이트쯤이었다
    read, judge = [], saying.said
    monkeypatch.setattr(saying, "said", lambda text, *rest: read.append(text) or judge(text, *rest))
    for query, found, most in (("회의 자료", "가나", 1), ("자료", "가", 1), ("산호초", "", 0), ("plan B review", "", 0), ("pla", "", 0), ("일정 20", "가", 0)):
        read.clear()
        assert order(query, None) == found and len(read) <= most, (query, read[:3])


def test_the_word_for_what_is_asked_need_not_be_said(tmp_path):
    """ "토요일에 만나는 곳"을 찾으면 "토요일에는 인천공항에서 만나요"라고 말한 녹음이 나온다."""
    def found(name, query, *lines):
        with IndexStore(tmp_path / f"{name}.sqlite") as store:
            store.ensure_transcripts()
            for number, line in enumerate(lines):
                file = store.upsert_file(str(tmp_path / f"{number}.wav"), "audio", 1, 1.0, number, 1)
                store.finish(file, "done")
                store.commit()
                speak(store, file, (1.0, 3.0, line, None))
            return [Path(hit.path).stem for hit in Searcher(store).search(query, None)]
    assert found("a", "토요일에 만나는 곳", "이번 주 토요일에는 인천공항에서 만나요.", "토요일에는 쉽니다.") == ["0"]
    assert found("b", "토요일에 만나는 곳", "토요일에는 공항에서 만나요.", "토요일에 만나는 곳은 공항입니다.")[0] == "1"      # 그대로 말한 것이 먼저다
    assert found("e", "주방에서 쓰는 칼 날", "주방에서 쓰는 칼을 샀습니다.") == []      # 앞말이 꾸미지 않으면 그 말까지 찾는다
    assert found("c", "좋은 곳", "좋은 아침입니다.") == []                    # 남는 말이 하나뿐이면 흔한 말 하나로 끼어들지 않는다
    assert found("d", "곳 이름 목록", "이름 목록을 봅시다.") == []              # 맨 끝에서만이다


def test_an_article_counts_only_when_some_sentence_says_it(talks):
    """"plan a review"의 "a"가 관사인지 이름인지는 알 수 없다: 그대로 말한 문장이 있으면 그것이 먼저, 없으면 빼고 찾는다."""
    store, (a, b, _), order = talks
    speak(store, a, (1.0, 2.0, "plan review", near(vector(5), 1, .95)))
    assert order("plan a review", None) == "가"
    speak(store, b, (1.0, 2.0, "plan A review", near(vector(5), 2, .1)))
    assert order("plan a review", None) == order("plan a review", 5)[:2] == "나가"
    found = {hit.path: hit.score for hit in Searcher(store).search("plan a review", None)}
    assert len(found) == 2 and len(set(found.values())) == 2


@pytest.mark.parametrize("longer", ["요금 1000", "요금 100.5", "요금 100만"])
def test_a_number_is_not_found_in_another_number(talks, longer):
    store, (a, *_), order = talks
    speak(store, a, (1.0, 2.0, longer, None))
    assert order("요금 100", None) == ""


def test_a_missing_letter_does_not_win_by_meaning(talks):
    """QA에서 나온 것: 숫자가 빠진 문장이 정확한 문장과 같은 점수를 받아 뜻만으로 앞섰다."""
    store, (a, b, _), order = talks
    speak(store, a, (1.0, 2.0, "버전배포", near(vector(5), 1, .95)))
    speak(store, b, (1.0, 2.0, "버전 2 배포", near(vector(5), 2, .1)))
    assert order("버전 2 배포", 5)[:2] == "나가"


def test_a_lone_digit_or_letter_is_not_searched_in_sentences(talks):
    store, (a, *_), order = talks
    speak(store, a, (1.0, 2.0, "버전 3 배포, plan B", None))
    assert order("3", None) == order("B", None) == ""


def test_sentence_time_replaces_the_sound_window_that_holds_it(library):
    store, file = library
    store.db.execute("DELETE FROM segments WHERE file = ? AND kind = 'audio'", (file,))
    for n, start in enumerate((0.0, 25.0, 50.0, 75.0)):
        store.add_segment(file, "audio", "audio", loc=start, loc_end=start + 30,
                          vector=near(vector(5), 7000 + n, .9) if start in (25.0, 75.0) else vector(7000 + n))
    store.commit()
    speak(store, file, (31.0, 35.0, "약하게 맞는 문장", near(vector(5), 8001, .3)), (60.0, 62.0, "다른 말", vector(8002)))
    hit = next(h for h in Searcher(store).search("겹치지 않는 말", vector(5)) if h.path.endswith("clip_01.audio"))
    # 소리 창이 더 잘 맞았어도, 그 안에서 찾은 문장이 있으면 문장의 시각을 가리킨다. 문장이 없는 창은 그대로 남는다.
    assert (hit.segment, hit.loc) == ("speech", 31.0)
    assert hit.moments == [Moment(31.0, 35.0, "speech", "약하게 맞는 문장"), Moment(75.0, 105.0, "audio")]


def test_sentences_that_changed_since_loading_are_not_shown(library):
    store, file = library
    speak(store, file, (10.0, 12.0, "프로젝터 하나", vector(8001)), (20.0, 22.0, "프로젝터 둘", vector(8002)))
    finder = Searcher(store)
    assert len(finder.search("프로젝터", None)[0].moments) == 2
    speak(store, file, (50.0, 52.0, "새로 받아쓴 말", vector(8003)))      # 번호가 다시 쓰인다
    assert finder.search("프로젝터", None) == []
    finder.reload()
    assert finder.search("새로 받아쓴", None)[0].loc == 50.0


def test_kinds_and_allowed_files_apply_to_sentences(library):
    store, file = library
    speak(store, file, (10.0, 12.0, "프로젝터 하나", vector(8001)))
    finder = Searcher(store)
    assert finder.search("프로젝터", None, kinds={"doc"}) == [] and len(finder.search("프로젝터", None, kinds={"audio"})) == 1
    assert finder.search("프로젝터", None, allowed_files=set()) == [] and len(finder.search("프로젝터", None, allowed_files={file})) == 1


def test_background_sentences_are_embedded_like_documents(lab):
    lab.record(content="30")
    voices = Voices(said((1, "얼룩말 이야기입니다.")))
    lab.run(voices)
    assert voices.texts[: len(transcripts.BACKGROUND)] == [prompts.document(t) for t in transcripts.BACKGROUND]
    assert prompts.document("얼룩말 이야기입니다.") in voices.texts


@pytest.mark.parametrize("word, modifies", [
    *((word, True) for word in """만나는 맡기는 타는 있는 없는 살던 가던 먹던 예약한 주차한 선물한 조용한 필요한 취소된 
        시작될 취소할 여행할 숨긴 맡긴 남긴 생긴 보낸 끝낸 보낼 찍힌 막힌 바뀐 바쁜 예쁜 맡은 
        받은 먹은 높은 좋은 같은 먹을 찾을 없을 있을 만난 끝난 떠난 태어난 지난 만날 떠날 끝날 
        다녀간 들어간 나간 간 온 본 준 돌아온 찾아온 나온 가본 먹어본 해준 알려준 도와준 세워둔 
        놔둔 넣어둔 갈 올 볼 나갈 돌아올 해줄 떨어진 헤어진 사라진 정해진 헤어질 열린 내린 
        잃어버린 기다린 어린 어릴 내릴 버릴 맡길 숨길 모인 보인 모일 세운 배운 태운 가까운 추운 
        더운 아름다운 추울 무거운 어두운 고마운 마친 다친 고친 마칠 시킨 지킨 만든 힘든 잠든 
        만들 힘들 멈춘 맞춘 빠른 다른 부른 그런 이런 어떤 모든 아픈 아플 슬플 계신 하신 비싼 싼 
        산 탄 쓴 쉴 큰 머물 들른 지은 지을 사는 노는""".split()),
    *((word, False) for word in """톱 칼 전기톱 면도기 면도칼 커터칼 드릴 그릴 사진 시간 기간 공간 주간 서울 겨울 거울 가을 
        마을 노을 고을 생일 휴일 평일 과일 파일 메일 내일 매일 오늘 병원 공원 주인 애인 할인 확인 
        기온 체온 고온 일본 기본 기준 수준 북한 기한 제한 권한 최소한 최대한 신한 역할 분할 관할 
        장난 재난 가난 피난 도난 기린 그린 크린 스크린 클린 바이올린 치킨 냅킨 화장실 사무실 
        교실 지하철 호텔 터미널 커플 애플 오픈 가든 어른 통신 배신 교체 잔디깎이 회전 행운 기운 
        퇴근길 지름길 봄날 옛날 톱날 줄 둘 대패 은 을 한 설 추석 명절 결혼 졸업 방학 회의 월급 이사""".split())])
def test_the_last_word_may_be_left_out_only_after_a_word_that_describes_it(word, modifies):
    """"만나는 곳"의 "곳"은 말하지 않았을 수 있지만, "톱 날"의 "날"과 "생일 때"의 "때"는 찾는 말이다."""
    from noseout.saying import query_words
    for asked in ("곳", "때", "날"):
        last = query_words(f"회의실에서 어머니가 {word} {asked}", set(), lambda word: word)[-1]
        assert (last.forms, last.article, last.counts) == ((asked,), modifies, not modifies)
