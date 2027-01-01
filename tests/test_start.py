"""걸리는 시간의 어림과 진행(pace.py), 검색 창의 예시와 아래 줄(start.py). 창 없이 시험할 수 있는 것들."""

import time
from datetime import datetime, timedelta

import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from noseout import pace, parts, start, when_what  # noqa: E402
from noseout.examples import Examples  # noqa: E402
from parts_shop import qt  # noqa: E402,F401


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def tally(files, probe=pace.FAST):
    clock = Clock()
    made = pace.Tally(probe, clock)
    made.plan(files)
    return made, clock


@pytest.mark.parametrize("seconds, text", [(3, "1분 안쪽"), (49, "1분 안쪽"), (55, "약 1분"), (190, "약 3분"), (3500, "약 58분"), (3700, "약 1시간"),
                                           (5400, "약 1시간 30분"), (80000, "약 22시간 10분"), (100000, "약 하루"), (200000, "약 2.5일")])
def test_time_is_said_in_round_words(seconds, text):
    assert pace.about(seconds) == text


def test_a_slow_pc_is_told_a_longer_time():
    for kind in pace.COSTS:
        fast, slow = (pace.cost(kind, 2_000_000, probe) for probe in (pace.FAST, pace.SLOW))
        assert 0 < fast < slow < pace.cost(kind, 2_000_000, pace.SLOW * 2)
        assert pace.cost(kind, 200_000_000, pace.FAST) >= fast


def test_numbers_never_go_back_when_files_are_read_again():
    """FFmpeg가 없어 빠졌던 영상을 끝에서 다시 읽고, 긴 문서는 나눠 읽고, 엔진이 끊긴 파일은 미뤘다가 다시 읽는다."""
    made, clock = tally([(f"{i}.txt", "doc", 1000) for i in range(6)] + [("긴.pdf", "pdf", 9_000_000), ("가.mp4", "video", 5_000_000), ("나.mp3", "audio", 1)])
    steps = [("0.txt", "done"), ("가.mp4", f"failed: ffprobe {parts.NO_TOOL}"), ("긴.pdf", "partial: 10 of 40"), ("1.txt", "put off: timed out"),
             ("긴.pdf", "partial: 20 of 40"), ("2.txt", "done"), ("나.mp3", f"failed: ffprobe {parts.NO_TOOL}"), ("3.txt", "retry later: locked"),
             ("4.txt", "done"), ("5.txt", "failed: broken"), ("긴.pdf", "done"), ("1.txt", "done")]
    seen = []
    for path, result in steps:
        clock.now += 2
        seen.append(made.step(path, result))
    made.plan([("가.mp4", "video", 5_000_000), ("나.mp3", "audio", 1)])             # 읽는 사이 FFmpeg를 받았다
    for path in ("가.mp4", "나.mp3"):
        clock.now += 2
        seen.append(made.step(path, "done"))
    assert [s.done for s in seen] == sorted(s.done for s in seen) and {s.total for s in seen} == {9}
    assert seen[-1].done == seen[-1].total and all(s.done <= s.total for s in seen)


def test_the_time_left_is_corrected_slowly_and_does_not_jump():
    """실제로는 어림보다 세 배 느리다: 몇 분 안에 맞는 값에 다가가고, 보이는 말은 한 번에 크게 뛰지 않는다."""
    each = pace.cost("image", 2_000_000, pace.FAST)
    count = round(350 / each)
    made, clock = tally([(f"{i}.jpg", "image", 2_000_000) for i in range(count)])
    left, shown, seconds = pace.Left(), [], []
    assert made.now().seconds == pytest.approx(350, rel=0.05)
    for i in range(count):
        clock.now += 3 * each
        standing = made.step(f"{i}.jpg", "done")
        seconds.append(standing.seconds)
        shown.append(left.text(standing.seconds))
    assert all(b - a < 30 for a, b in zip(seconds, seconds[1:]))
    actual = [(count - 1 - i) * 3 * each for i in range(count)]
    assert all(abs(seconds[i] - actual[i]) < actual[i] * 0.25 for i in range(count // 4, count * 9 // 10))
    changes = [text for text, before in zip(shown, [None, *shown]) if text != before]
    minutes = [int(text.split()[1][:-1]) for text in changes if text.startswith("약 ")]
    falls = minutes[minutes.index(max(minutes)):]
    assert falls == sorted(falls, reverse=True) and len(changes) < 30


def test_nothing_is_made_up_without_a_measure():
    made, clock = tally([(f"{i}.txt", "doc", 1000) for i in range(40)], probe=None)
    assert made.now().seconds is None
    told = []
    for i in range(20):
        clock.now += 5
        told.append(made.step(f"{i}.txt", "done").seconds)
    assert told[:7] == [None] * 7 and told[-1] == pytest.approx(100, rel=0.3)
    assert "몇 분 뒤에 알려 드립니다" in start.reading(pace.Standing(3, 40, None), "running", pace.Left()).text


def test_waiting_for_the_engine_is_not_the_speed_of_files():
    made, clock = tally([(f"{i}.jpg", "image", 1) for i in range(100)])
    clock.now += 300
    made.skip(300)
    clock.now += 0.35
    assert made.step("0.jpg", "done").seconds < 60


def test_the_line_while_reading():
    left = pace.Left()
    assert start.reading(pace.Standing(833, 2192, 360.0), "running", left) == \
        start.Doing("2,192개 중 833개를 읽었습니다 · 약 6분 남음", "pause")
    assert start.reading(pace.Standing(833, 2192, 360.0), "paused", left) == start.Doing("2,192개 중 833개를 읽고 멈췄습니다", "resume")
    assert start.reading(pace.Standing(1, 3, 4.0), "running", left, auto=True) == start.Doing()          # 저절로 반영하는 작은 일은 알리지 않는다
    assert start.reading(None, "running", left).text == "읽을 파일을 살피는 중입니다"


def test_examples_are_only_what_can_be_found_now():
    now = time.time()
    assert start.examples({}, {}) == []
    few = start.examples({"doc": now}, {"doc": now})
    assert "회의에서 정한 일정" in few and not any("사진" in text or "영상" in text for text in few)
    many = start.examples({"image": now, "doc": now, "pdf": now, "screenshot": now}, {})
    assert many[0] == "바다에서 찍은 사진" and "회의에서 정한 일정" in many[:3] and len(set(many)) == len(many)
    dated = next(text for text in many if when_what.read(text) is not None and when_what.read(text).dated)
    assert when_what.read(dated).within(now)                                                            # 눌러도 나온다
    assert not any("녹음" in text for text in start.examples({"audio": now}, {}, media=False))            # 부품이 없으면 찾을 수 없다
    old = (datetime.now() - timedelta(days=3000)).timestamp()
    assert not any("올해" in text or "작년" in text for text in start.examples({"pdf": old}, {}))


def checked(finds):
    """답이 정해진 확인. (예시, 물은 것)."""
    free, asked, shown = [True], [], []
    one = Examples(lambda: free[0])
    one.ask.connect(lambda number, text: number >= 0 and asked.append((number, text)))
    one.changed.connect(shown.append)

    def work():
        while asked:
            number, text = asked.pop(0)
            one.answer(number, finds(text))
    return one, asked, shown, free, work


def test_only_checked_examples_are_shown():
    found = {"가": False, "나": True, "다": True, "라": False, "마": True, "바": True}
    one, asked, shown, free, work = checked(found.get)
    one.want(list(found))
    assert one.shown == [] and len(asked) == 1                    # 확인하기 전에는 보이지 않고, 한 번에 하나만 묻는다
    work()
    assert one.shown == ["나", "다", "마"] and shown == [["나", "다", "마"]]      # 셋을 찾으면 더 묻지 않는다
    found["다"] = False
    one.forget(only_shown=True)
    work()
    assert one.shown == ["나", "마", "바"]                        # 나머지는 그 자리에 남는다
    one.forget(hide=True)
    assert one.shown == []
    work()
    assert one.shown == ["나", "마", "바"]


def test_slow_checks_are_not_repeated_right_away(qt, monkeypatch):  # noqa: F811
    """확인하는 데 1초 걸리는 목록이면 10초는 쉬었다 다시 본다. 범위가 바뀌면 쉬지 않는다."""
    now = [100.0]
    monkeypatch.setattr("noseout.examples.time.monotonic", lambda: now[0])
    one, asked, shown, free, work = checked(lambda text: now.__setitem__(0, now[0] + 1) or True)
    one.want(["가"])
    work()
    assert one.shown == ["가"]
    now[0] += 5
    one.forget(only_shown=True)
    assert not asked and one.shown == ["가"] and one._later.isActive()
    now[0] += 6
    one.forget(only_shown=True)
    assert len(asked) == 1
    work()
    one.forget(hide=True)
    assert len(asked) == 1 and one.shown == []


def test_a_late_answer_is_thrown_away():
    one, asked, shown, free, work = checked(lambda text: True)
    one.want(["가"])
    number, _ = asked.pop()
    free[0] = False
    one.go_on()                                                   # 쓰기 시작했다
    one.answer(number, True)
    assert one.shown == [] and not asked
    free[0] = True
    one.go_on()
    work()
    assert one.shown == ["가"]


def test_parts_are_asked_for_only_when_there_is_something_to_read():
    sizes = {"media": "163MB", "speech": "521MB"}
    ask = start.parts_question({"video": 24, "audio": 0}, False, False, [], sizes)
    assert ask == start.Ask("media", "영상이 24개 있습니다. 장면으로도 찾으려면 163MB를 받아야 합니다.")
    assert start.parts_question({"video": 0, "audio": 3}, False, False, [], sizes).text == "녹음이 3개 있습니다. 소리로도 찾으려면 163MB를 받아야 합니다."
    assert start.parts_question({"video": 0, "audio": 0}, False, False, [], sizes) == start.Ask()
    assert start.parts_question({"video": 1, "audio": 1}, False, False, ["media"], sizes) == start.Ask()      # [나중에] 뒤에는 묻지 않는다
    after = start.parts_question({"video": 1, "audio": 1}, True, False, [], sizes)                            # 말한 내용은 그다음에 따로
    assert after.key == "speech" and "영상이 1개, 녹음이 1개" in after.text and "521MB" in after.text
    assert start.parts_question({"video": 1, "audio": 1}, True, True, [], sizes) == start.Ask()
    more = start.parts_question({"video": 24, "audio": 0}, False, False, [], {"media": "80MB"}, ["media"])      # 받다 만 것이 있다
    assert (more.text, more.get) == ("영상이 24개 있습니다. 장면으로도 찾으려면 남은 80MB를 받아야 합니다.", "이어서 받기")
    assert start.parts_question({"video": 1, "audio": 1}, True, False, ["speech"], sizes) == start.Ask()


@pytest.mark.parametrize("takes, fastest, most", [([0.2] * 4 + [0.025] * 20, 0.025, 12), ([0.5] * 20, 0.5, 2), ([3.0, 0.4, 0.4], 0.4, 2)])
def test_a_graphics_card_that_was_asleep_is_not_taken_for_a_slow_one(monkeypatch, takes, fastest, most):
    now, asked = [0.0], []

    class Engine:
        def embed_texts(self, texts):
            now[0] += takes[len(asked)]
            asked.append(texts)
    monkeypatch.setattr(pace.time, "perf_counter", lambda: now[0])
    assert pace.probe(Engine()) == pytest.approx(fastest) and len(asked) <= most
