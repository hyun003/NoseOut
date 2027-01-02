"""장치 고르기의 규칙: 그래픽카드마다 따로 기억하기, 어느 길로 켜든 확인하기, 쓰는 중에 바꾸기, 실제로 쓰는 것을 말하기 (가짜 그래픽카드와 엔진)."""

import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import replace

import numpy as np
import pytest
import requests

from noseout import devices, engine, services
from noseout.devices import Card, Choice, Chooser
from test_devices import (ARC, INSIDE, LOST, NVIDIA, RADEON, REFUSED, RIGHT, Engine, application, library, on_card, pc, radeon, rest,  # noqa: F401
                          saved, settled)

SLOW = {"none": 1.0}            # CPU가 요청 하나에 1초
BOTH = [RADEON, ARC]


def results(chooser):
    return {one.title: one.result for one in chooser.choice.cards.values()}


@pytest.fixture
def most(pc, monkeypatch):
    """한때 함께 떠 있던 엔진의 가장 많은 수."""
    seen, real = [0], pc.embedder

    def embedder(*args, **options):
        made = real(*args, **options)
        seen[0] = max(seen[0], len(pc.open()))
        return made

    monkeypatch.setattr(engine, "Embedder", embedder)
    return seen


# 고르기


def test_every_card_is_measured(pc, tmp_path):
    """첫 카드가 충분히 빨라도 더 빠른 카드가 있을 수 있다."""
    pc.cards, pc.speed = BOTH, {"Vulkan0": 0.15, "Vulkan1": 0.01, **SLOW}
    assert settled(tmp_path).choice.title == ARC.title
    assert [device for device, _ in pc.started()] == ["Vulkan0", "Vulkan1", "none"]


def test_shared_card_is_always_compared_with_the_cpu(pc, tmp_path):
    """0.45초로 빨라도 CPU가 0.48초면 내장 그래픽을 쓸 까닭이 없다."""
    pc.cards, pc.speed = [INSIDE], {"Vulkan0": 0.15, "none": 0.16}
    assert settled(tmp_path).choice.way == "cpu"


@pytest.mark.parametrize("own, shared, cpu, chosen", [
    (0.90, 0.84, 1.08, RADEON.title),          # 내장이 더 빠르지만 1.5배가 안 된다: CPU가 아니라 외장이다
    (0.90, 0.60, 1.08, INSIDE.title), (0.50, 0.60, 1.08, RADEON.title), (1.20, 0.80, 1.08, ""), (1.20, 0.60, 1.08, INSIDE.title)])
def test_fastest_of_those_better_than_the_cpu(pc, tmp_path, own, shared, cpu, chosen):
    pc.cards = [RADEON, replace(INSIDE, device="Vulkan1")]
    pc.speed = {"Vulkan0": own / 3, "Vulkan1": shared / 3, "none": cpu / 3}
    chooser = settled(tmp_path)
    assert chooser.choice.title == chosen and chooser.choice.way == ("vulkan" if chosen else "cpu")


def test_each_of_two_same_cards_says_its_own_reason(pc, tmp_path):
    """같은 모델 두 장 가운데 하나는 틀리고 하나는 느리다: 이름이 같아도 틀린 것이 가려지지 않는다."""
    pc.cards, pc.wrong = [RADEON, replace(RADEON, device="Vulkan1", free=16000)], {"Vulkan1"}
    pc.speed = {"Vulkan0": 1.0, "none": 0.1}
    said = settled(tmp_path).said()
    assert "읽는 것보다 낫습니다." in said and "계산이 맞지 않습니다. 드라이버를 업데이트하면" in said
    pc.wrong, pc.mark = set(), "new driver"                 # 까닭까지 같으면 한 번만 말한다
    pc.speed["Vulkan1"] = 1.0
    assert settled(tmp_path).said().count("읽는 것보다 낫습니다.") == 1


def test_old_nvidia_card_stays_with_what_was_chosen(pc, tmp_path):
    """NVIDIA 드라이버는 있지만 CUDA로 켜지지 않는 오래된 카드: CPU로 정했으면 켤 때마다 CUDA를 다시 켜 보지 않는다."""
    pc.cards, pc.broken = [NVIDIA], {"": RuntimeError("llama-server exited with 1")}
    chooser = settled(tmp_path)
    assert chooser.choice.way == "cpu" and results(chooser) == {NVIDIA.title: "failed"}
    engines = len(pc.engines)
    for pictures in (True, False):
        with chooser.launch(pictures) as running:
            running.embed_texts(["file"])
            assert not running.on_card
    assert [device for device, _ in pc.started()[engines:]] == ["none", "none"]


@pytest.mark.parametrize("broken", [RuntimeError("llama-server exited with 1"), None])
def test_choice_without_the_cpu_is_for_this_time(pc, tmp_path, broken):
    """CPU를 재지 못했다(켜지지 않거나 답이 틀리다): 쓰기는 하지만 기억하지 않는다."""
    pc.cards, pc.speed = [RADEON], {"Vulkan0": 1.0, "none": 0.1}
    pc.broken, pc.wrong = ({"none": broken}, set()) if broken else ({}, {"none"})
    chooser = settled(tmp_path)
    assert chooser.choice.way == "vulkan" and not (tmp_path / devices.FILE).exists()
    engines = len(pc.engines)
    chooser.settle()
    assert len(pc.engines) == engines                  # 이번에는 그대로 쓴다
    pc.broken, pc.wrong = {}, set()
    pc.now += devices.LONGEST_REST + 1
    chooser.settle()
    assert chooser.choice.way == "cpu" and [device for device, _ in pc.started()[engines:]] == ["none"] and saved(tmp_path)["way"] == "cpu"


def test_cards_are_remembered_one_by_one(pc, tmp_path):
    """메모리가 모자라 재지 못한 카드를, 답이 틀린 다른 카드와 섞지 않는다."""
    pc.cards, pc.wrong, pc.speed = [replace(RADEON, free=100), ARC], {"Vulkan1"}, SLOW
    chooser = settled(tmp_path)
    assert results(chooser) == {RADEON.title: "room", ARC.title: "wrong"} and not chooser.choice.lasting
    said = chooser.said()
    assert f"그래픽카드({RADEON.title})의 메모리가 모자랍니다." in said and f"그래픽카드({ARC.title})의 계산이 맞지 않습니다. 드라이버를 업데이트하면" in said
    engines = len(pc.engines)
    chooser = settled(tmp_path)                        # 달라진 것이 없으면 목록만 본다
    assert len(pc.engines) == engines and results(chooser)[RADEON.title] == "room"
    pc.cards = BOTH
    chooser = settled(tmp_path)
    assert chooser.choice.title == RADEON.title and "Vulkan1" not in [device for device, _ in pc.started()[engines:]] and chooser.choice.lasting


def test_card_that_had_no_room_is_looked_at_again(pc, tmp_path):
    """다른 카드를 골랐어도, 재지 못한 더 빠른 카드를 나중에 본다."""
    pc.cards, pc.speed = [replace(RADEON, free=100), ARC], {"Vulkan1": 0.3, **SLOW}
    assert settled(tmp_path).choice.title == ARC.title
    engines, pc.cards = len(pc.engines), BOTH
    chooser = settled(tmp_path)
    assert chooser.choice.title == RADEON.title and chooser.choice.lasting
    assert [device for device, _ in pc.started()[engines:]] == ["Vulkan0", "none"]


def test_tries_are_counted_for_each_card(pc, tmp_path):
    pc.cards, pc.broken, pc.speed = BOTH, {"Vulkan0": RuntimeError("llama-server exited with 1")}, SLOW
    for tries in (1, 2, 3, 3):
        chooser = settled(tmp_path)
        assert chooser.choice.title == ARC.title and chooser.choice.tries == tries
    assert [device for device, _ in pc.started()].count("Vulkan0") == 3 and [device for device, _ in pc.started()].count("Vulkan1") == 1


def test_card_that_is_out_of_sight_is_not_forgotten(pc, tmp_path):
    """원격 데스크톱에서는 그래픽카드가 보이지 않는다."""
    pc.cards, pc.wrong, pc.speed = [replace(RADEON, free=100), ARC], {"Vulkan1"}, SLOW
    settled(tmp_path)
    pc.cards = []
    assert results(settled(tmp_path)) == {RADEON.title: "gone", ARC.title: "wrong"}
    pc.cards, engines = BOTH, len(pc.engines)
    assert settled(tmp_path).choice.title == RADEON.title and "Vulkan1" not in [device for device, _ in pc.started()[engines:]]


@pytest.mark.parametrize("bad", [0, 1])
def test_same_model_twice(pc, tmp_path, bad):
    """같은 모델이 둘이면 확인한 바로 그 카드를 쓴다. 메모리가 많이 남은 것이 아니다."""
    pc.cards, pc.speed = [RADEON, replace(RADEON, device="Vulkan1")], SLOW
    pc.cards[bad], pc.wrong = replace(pc.cards[bad], free=16000), {f"Vulkan{bad}"}
    settled(tmp_path)
    pc.engines.clear()
    pc.cards = [replace(INSIDE, device="Vulkan0"), *(replace(card, device=f"Vulkan{i + 1}") for i, card in enumerate(pc.cards))]     # 번호가 밀렸다
    pc.wrong = {f"Vulkan{bad + 1}"}
    with Chooser(tmp_path).launch(True) as running:
        assert running.on_card and pc.started() == [(f"Vulkan{2 - bad}", True)]


def test_wrong_cards_are_not_blamed_when_the_cpu_is_wrong_too(pc, tmp_path):
    """맞는 답의 파일이나 모델이 잘못된 것이다."""
    pc.cards, pc.wrong = [RADEON], {"Vulkan0", "none"}
    chooser = settled(tmp_path)
    assert chooser.choice.way == "cpu" and results(chooser) == {RADEON.title: "unsure"} and not (tmp_path / devices.FILE).exists()


@pytest.mark.parametrize("raw", [None, b"", b"{}", b"[" * 20_000, b'{"text": [1], "picture": [1], "sound": [1]}'])
@pytest.mark.parametrize("card", [RADEON, NVIDIA])
def test_without_the_right_answers_the_cpu_reads(pc, tmp_path, monkeypatch, raw, card):
    """확인할 수 없는 그래픽카드는 쓰지 않는다. 기억하지도 않는다."""
    monkeypatch.setattr(devices, "CHECK", tmp_path / "check.json")
    if raw is not None:
        devices.CHECK.write_bytes(raw)
    pc.cards = [card]
    chooser = Chooser(tmp_path)
    for decide in (False, True):
        with chooser.launch(True, decide=decide) as running:
            assert not running.on_card and pc.open() == ["none"] and running.embed_texts(["x"]).shape == (1, 768)
    assert "확인하지 못했습니다" in chooser.said() and not (tmp_path / devices.FILE).exists() and {d for d, _ in pc.started()} == {"none"}


def test_remembered_card_without_the_right_answers(pc, radeon, monkeypatch, tmp_path):
    monkeypatch.setattr(devices, "CHECK", tmp_path / "missing.json")
    with radeon.launch(True) as running:
        assert not running.on_card and pc.open() == ["none"] and pc.started() == [("none", True)]
    assert not pc.open() and rest(radeon) == (0, 0)


# 확인하기


@pytest.mark.parametrize("pictures", [True, False])
def test_first_cuda_answer_is_checked_on_every_way(pc, tmp_path, pictures):
    """아직 정하지 않았을 때 찾기나 캡처가 먼저 켜진다: 틀린 CUDA는 한 번도 답하지 않고, 정한 뒤와 다음 실행에도 쓰지 않는다."""
    pc.cards, pc.wrong = [NVIDIA], {""}
    chooser = Chooser(tmp_path)
    with chooser.launch(pictures) as running:
        assert pc.open() == ["none"] and (running.embed_texts(["file"])[0] == RIGHT["text"]).all()
    assert saved(tmp_path)["way"] == "" and not pc.open()
    for again in (chooser, Chooser(tmp_path)):
        pc.engines.clear()
        with again.launch(pictures):
            assert pc.started() == [("none", pictures)]
    assert settled(tmp_path).choice.why == "wrong"
    pc.mark, pc.wrong = "new driver", set()
    with Chooser(tmp_path).launch(pictures) as running:
        assert running.on_card


def test_right_cuda_is_checked_once(pc, tmp_path):
    """멀쩡한 NVIDIA PC: 짧은 글 하나를 처음 한 번만 더 묻고, 엔진을 더 띄우지 않는다."""
    pc.cards, asked = [NVIDIA], []
    pc.fails = lambda device, kind, content: asked.append(kind)
    chooser = Chooser(tmp_path)
    for _ in range(2):
        with chooser.launch(False), chooser.launch(True):
            pass
    assert asked == ["text"] and {device for device, _ in pc.started()} == {""} and len(pc.engines) == 4
    settled(tmp_path)
    asked.clear()
    with Chooser(tmp_path).launch(False), Chooser(tmp_path).launch(True):
        assert not asked                                # 기억한 PC에서는 전과 같다


def test_cuda_is_checked_again_after_an_odd_answer_or_a_new_driver(pc, tmp_path):
    pc.cards = [NVIDIA]
    chooser, asked = settled(tmp_path), []
    pc.fails = on_card(engine.BadAnswer("zeros"))
    with chooser.launch(True) as running:
        running.embed_texts(["file"])
        pc.fails = lambda device, kind, content: asked.append(device)
        running.embed_texts(["other"])
        assert running.on_card and asked == ["", ""]     # 확인한 글 하나와 부탁한 글 하나
    pc.mark = "new driver"
    asked.clear()
    with chooser.launch(False):
        assert asked == [""]


@pytest.mark.parametrize("answer", [np.ones(767), np.ones((1, 768)), None, "x", -RIGHT["picture"]])
def test_odd_answer_while_starting_again(pc, radeon, tmp_path, monkeypatch, answer):
    """다시 켤 때의 확인에서 차원이 다르거나 틀린 답: 그 엔진을 닫고 CPU로 잇는다. 틀린 것은 다음 실행에도 기억한다."""
    monkeypatch.setattr(Engine, "embed_image", lambda self, source, budget=280: RIGHT["picture"] if self.device == "none" else answer)
    with radeon.launch(True) as running:
        assert not running.on_card and pc.open() == ["none"] and pc.started() == [("Vulkan0", True), ("none", True)]
        assert radeon.choice.why == "wrong" and "계산이 맞지 않습니다" in radeon.said()
    assert not pc.open()
    pc.engines.clear()
    with settled(tmp_path).launch(True):
        assert pc.started() == [("none", True)]


@pytest.mark.parametrize("error", [IndexError("empty"), OverflowError("too big"), ValueError("odd"), KeyError("x"), RecursionError("deep"), MemoryError()])
def test_any_error_while_starting_again(pc, radeon, error):
    pc.broken = {"Vulkan0": error}
    with radeon.launch(True) as running:
        assert not running.on_card and pc.open() == ["none"]
    pc.broken, pc.fails = {}, lambda device, kind, content: error if device == "Vulkan0" else None
    radeon._rests.clear()
    with radeon.launch(True) as running:
        assert not running.on_card and pc.open() == ["none"]
    assert not pc.open()


def test_second_card_takes_over_from_a_wrong_one(pc, tmp_path):
    """다시 켤 때 답이 틀리면 전에 잰 다음 카드를 쓴다."""
    pc.cards, pc.speed = BOTH, {"Vulkan0": 0.01, "Vulkan1": 0.02, **SLOW}
    chooser = settled(tmp_path)
    pc.wrong = {"Vulkan0"}
    with chooser.launch(True) as running:
        running.embed_texts(["file"])
        assert pc.open() == ["Vulkan1"] and chooser.said() == f"그래픽카드({ARC.title})로 읽습니다."
    assert Chooser(tmp_path).choice.title == ARC.title


def test_card_is_not_blamed_while_running_when_the_cpu_is_wrong_too(pc, radeon):
    pc.wrong = {"Vulkan0", "none"}
    with radeon.launch(True) as running:
        assert not running.on_card and radeon.choice.why == "" and radeon.choice.way == "vulkan"


# 쓰는 중에 바꾸기


def test_choosing_only_the_cpu_stops_the_measuring(pc, tmp_path):
    pc.cards = BOTH
    chooser = Chooser(tmp_path)
    pc.on_start = lambda device: setattr(chooser, "only_cpu", True)
    chooser.settle()
    assert pc.started() == [("Vulkan0", True)] and not pc.open() and not chooser.choice.way and not (tmp_path / devices.FILE).exists()
    assert chooser.said() == "CPU로만 읽습니다."


def test_stop_right_after_deciding(pc, tmp_path, monkeypatch):
    """정한 바로 그때 앱을 끄거나 'CPU만'을 골랐다: 쓰지도 적지도 않는다."""
    pc.cards = [RADEON]
    chooser, stop, real = Chooser(tmp_path), threading.Event(), Chooser._decide

    def decide(self, *args):
        found = real(self, *args)
        assert found[0].way == "vulkan"
        stop.set()
        return found

    monkeypatch.setattr(Chooser, "_decide", decide)
    chooser.settle(stop.is_set)
    assert not chooser.choice.way and not (tmp_path / devices.FILE).exists()


@pytest.mark.parametrize("pictures", [True, False])
def test_back_to_auto_reaches_open_engines(pc, tmp_path, most, pictures):
    """'CPU만'에서 '자동'으로: 열린 엔진이 다음 요청부터 그래픽카드를 쓴다. 글만 쓰는 엔진도 그렇다."""
    pc.cards = [NVIDIA]
    chooser = Chooser(tmp_path, only_cpu=True)
    with chooser.launch(pictures) as running:
        running.embed_texts(["a"])
        assert pc.open() == ["none"]
        chooser.only_cpu = False
        running.embed_texts(["b"])
        assert pc.open() == [""]
        chooser.only_cpu = True
        running.embed_texts(["c"])
        assert pc.open() == ["none"]
    assert most == [1]


def test_back_to_auto_decides_while_indexing(pc, tmp_path, most):
    pc.cards, pc.speed = [RADEON], SLOW
    chooser = Chooser(tmp_path, only_cpu=True)
    with chooser.launch(True, decide=True) as running, chooser.launch(False) as searching:
        most[0] = 0
        chooser.only_cpu = False
        assert chooser.said() == "지금은 CPU로 읽습니다. 다음에 파일을 읽기 시작할 때 다시 정합니다."
        searching.embed_texts(["찾는 글"])
        assert chooser.choice.way == ""                 # 찾는 사람을 기다리게 하지 않는다
        running.embed_texts(["a"])
        assert running.on_card and chooser.choice.way == "vulkan" and saved(tmp_path)["way"] == "vulkan"
        assert most == [2]                              # 찾는 엔진과 색인하는 엔진


def test_deciding_that_was_cut_short_goes_on_at_the_first_request(pc, tmp_path):
    """색인을 시작하며 재는 사이 'CPU만'을 골랐다가 바로 되돌렸다."""
    pc.cards, pc.speed = [RADEON], SLOW
    chooser = Chooser(tmp_path)

    def twice(device):
        pc.on_start = lambda device: None
        chooser.only_cpu = True
        chooser.only_cpu = False

    pc.on_start = twice
    with chooser.launch(True, decide=True) as running:
        assert pc.open() == ["none"] and not chooser.choice.way
        running.embed_texts(["a"])
        assert pc.open() == ["Vulkan0"] and chooser.choice.way == "vulkan"


def test_open_engine_follows_a_new_choice(pc, tmp_path):
    """드라이버가 바뀌어 다시 골랐다: 쓰던 엔진도 다음 요청부터 그것을 쓴다."""
    pc.cards, pc.speed = [NVIDIA], SLOW
    chooser = settled(tmp_path)
    with chooser.launch(True) as running, chooser.launch(False) as searching:
        pc.mark, pc.cards, pc.broken = "new", [replace(ARC, device="Vulkan0"), replace(RADEON, device="Vulkan1")], {"": RuntimeError("no CUDA")}
        pc.wrong = {"Vulkan1"}
        chooser.settle()
        running.embed_texts(["a"]), searching.embed_texts(["a"])
        assert sorted(pc.open()) == ["Vulkan0", "none"] and chooser.said() == f"그래픽카드({ARC.title})로 읽습니다."


@pytest.mark.parametrize("error", [LOST, REFUSED, requests.ReadTimeout("slow"), engine.BadAnswer("zeros")])
def test_two_engines_are_never_open_together(pc, tmp_path, most, error):
    """메모리가 적은 노트북: 그래픽카드에서 CPU로 갈 때도, 돌아갈 때도 먼저 닫고 띄운다."""
    pc.cards, pc.fails, pc.memory = [RADEON], on_card(error), devices.SHARED_MEMORY - 1
    with settled(tmp_path).launch(True) as running:
        for _ in range(3):
            running.embed_texts(["file"])
            pc.now += devices.LONGEST_REST + 1
            running.embed_texts(["other"])
            assert running.on_card
    assert most == [1] and not pc.open()


def test_refused_by_both_with_little_memory(pc, tmp_path, most):
    pc.cards, pc.memory = [RADEON], 1000
    chooser = settled(tmp_path)
    pc.fails = lambda device, kind, content: REFUSED if content == "file" else None
    with chooser.launch(True) as running:
        with pytest.raises(engine.InputRejected):
            running.embed_texts(["file"])
        running.embed_texts(["other"])
        assert running.on_card and rest(chooser) == (0, 0) and most == [1]


def test_cpu_engine_stays_while_the_card_has_no_room(pc, tmp_path):
    """쓸 수 없는 것을 목록에서 보고 안다: 쓰던 CPU 엔진을 닫았다 다시 띄우지 않는다."""
    pc.cards = [replace(RADEON, free=100)]
    chooser = Chooser(tmp_path)
    chooser.choice = Choice("pc", "vulkan", RADEON.title)
    with chooser.launch(True) as running:
        for _ in range(3):
            pc.now += devices.REST + 1
            running.embed_texts(["file"])
        assert pc.started() == [("none", True)]


@pytest.mark.parametrize("error", [ValueError("odd"), MemoryError()])
def test_nothing_is_left_when_the_cpu_fails_oddly(pc, radeon, error):
    pc.fails = lambda device, kind, content: error if device == "none" else REFUSED if content == "file" else None
    with radeon.launch(True) as running, pytest.raises(type(error)):
        running.embed_texts(["file"])
    assert not pc.open() and not radeon.carriers


def test_closed_between_starting_and_using(pc, radeon, monkeypatch):
    """새 엔진이 다 뜬 바로 그때 앱을 끈다: 닫은 쪽은 새 엔진을 보지 못했다."""
    real = devices.Carrier._start
    pc.fails = on_card(LOST)
    running = radeon.launch(True)

    def start(self, config):
        made = real(self, config)
        running.close()
        return made

    monkeypatch.setattr(devices.Carrier, "_start", start)
    with pytest.raises(requests.RequestException):
        running.embed_texts(["file"])
    assert len(pc.engines) == 2 and not pc.open()


# 오류


def test_troubles_of_one_card_do_not_rest_another(pc, tmp_path):
    pc.cards, pc.speed = BOTH, {"Vulkan1": 0.02, **SLOW}
    chooser = settled(tmp_path)
    first = chooser.target(True)
    chooser.trouble(first, at_once=True)
    pc.wrong = {"Vulkan0"}
    chooser.exclude(first)
    assert chooser.choice.title == ARC.title and chooser.resting(first) and not chooser.resting(chooser.target(True))
    with chooser.launch(True) as running:
        assert running.on_card


def test_hanging_card_keeps_resting_longer(pc, radeon):
    """쉬었다 돌아와 바로 또 멎는 카드. 쉰 시간을 무사한 시간으로 세지 않는다."""
    pc.fails, rests = on_card(requests.ReadTimeout("slow")), []
    with radeon.launch(True) as running:
        for _ in range(6):
            running.embed_texts(["file"])
            rests.append(round(rest(radeon)[1] - pc.now))
            pc.now = rest(radeon)[1] + 1
    assert rests == [600, 1200, 2400, 3600, 3600, 3600]


def test_work_without_trouble_is_counted(pc, radeon):
    pc.speed, pc.fails = {"Vulkan0": 600.0}, on_card(LOST)
    with radeon.launch(True) as running:
        running.embed_texts(["file"])
        for _ in range(8):
            running.embed_texts(["other"])
        running.embed_texts(["file"])
        assert rest(radeon)[0] == 1


# 실제로 쓰는 것을 말하기


def test_said_follows_the_engine_that_answers(pc, radeon):
    card = f"그래픽카드({RADEON.title})로 읽습니다."
    pc.fails = on_card(LOST)
    assert radeon.said() == card
    with radeon.launch(True) as running, radeon.launch(False):
        assert radeon.said() == card                    # 글만 쓰는 엔진은 CPU다: 파일을 읽는 것이 아니다
        running.embed_texts(["file"])
        assert pc.open() == ["none"] * 2 and radeon.said().startswith("지금은 CPU로 읽습니다.")
        running.embed_texts(["other"])
        assert radeon.said() == card
        radeon.only_cpu = True
        assert radeon.said() == f"지금은 {card} 다음 파일부터 CPU로만 읽습니다."
        running.embed_texts(["other"])
        assert radeon.said() == "CPU로만 읽습니다."
        radeon.only_cpu = False
        assert radeon.said() == f"지금은 CPU로 읽습니다. 다음 파일부터 {card}"
    assert radeon.said() == card and not radeon.carriers


def test_said_before_deciding_has_no_empty_name(pc, tmp_path):
    pc.cards = [NVIDIA]
    chooser = Chooser(tmp_path)
    with chooser.launch(True):
        assert chooser.said() == "그래픽카드로 읽습니다."
    assert chooser.said() == "파일을 읽기 시작할 때 정합니다."


# 목록


@pytest.mark.skipif(os.name != "nt", reason="Windows의 작업 개체")
def test_listing_ends_with_the_app():
    """목록을 묻는 사이 앱이 강제로 꺼진다: 묻던 프로세스도 함께 끝난다."""
    code = ("import subprocess, sys\nfrom noseout import devices\nreal = subprocess.Popen\n"
            "def hangs(args, **options):\n    made = real([sys.executable, '-c', 'import time; time.sleep(30)'], **{**options, 'cwd': None})\n"
            "    print(made.pid, flush=True)\n    return made\n"
            "devices.subprocess.Popen = hangs\nassign = devices.engine._ServerJob.assign\n"
            "devices.engine._ServerJob.assign = lambda self, process: (assign(self, process), print('ready', flush=True))\ndevices.cards()\n")
    source = os.path.dirname(os.path.dirname(engine.__file__))
    app = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, env={**os.environ, "PYTHONPATH": source})
    import ctypes

    api = ctypes.WinDLL("kernel32")
    api.OpenProcess.restype = ctypes.c_void_p
    api.WaitForSingleObject.argtypes, api.CloseHandle.argtypes = (ctypes.c_void_p, ctypes.c_uint), (ctypes.c_void_p,)
    handle = None
    try:
        handle = api.OpenProcess(0x100000, 0, int(app.stdout.readline()))       # SYNCHRONIZE
        assert handle and app.stdout.readline().strip() == b"ready"
        app.kill()
        assert api.WaitForSingleObject(handle, 10_000) == 0
    finally:
        app.kill()
        app.communicate()
        if handle:
            api.CloseHandle(handle)


# 환경 변수


@pytest.mark.parametrize("device", ["", "none", "Vulkan0", "목록"])
def test_engine_gets_only_the_settings_of_the_app(monkeypatch, device):
    """엔진과 목록 조회에는 앱이 정한 환경만 넘긴다. 어느 그래픽카드를 보일지와 그 밖의 것은 그대로다."""
    class Stop(Exception):
        pass

    def popen(args, **options):
        seen.update(options["env"])
        raise Stop

    seen: dict = {}
    names = ("GGML_BACKEND_PATH", "GGML_VK_ALLOW_SYSMEM_FALLBACK", "VK_DRIVER_FILES", "VK_ICD_FILENAMES", "VK_LAYER_PATH", "VK_ADD_LAYER_PATH", "VK_INSTANCE_LAYERS",
             "VK_ADD_DRIVER_FILES", "vk_loader_debug", "LLAMA_ARG_MODEL", "LLAMA_ARG_N_GPU_LAYERS", "CUDA_INJECTION64_PATH")
    for name in (*names, "GGML_VK_VISIBLE_DEVICES", "NOSEOUT_TEST"):
        monkeypatch.setenv(name, "inherited")
    monkeypatch.setattr(engine.Path, "exists", lambda self: True)
    monkeypatch.setattr(engine.subprocess, "Popen", popen)
    with pytest.raises(Stop):
        devices.cards() if device == "목록" else engine.Embedder(engine.ServerConfig(device=device))
    given = {name.upper(): value for name, value in seen.items()}
    assert not [name for name in names if given.get(name.upper()) == "inherited"]
    assert given["GGML_VK_VISIBLE_DEVICES"] == given["NOSEOUT_TEST"] == "inherited"
    assert ("GGML_BACKEND_PATH" in given) == (device in ("Vulkan0", "목록")) and given.get("LLAMA_MEDIA_MARKER", engine.MEDIA_MARKER) == engine.MEDIA_MARKER
