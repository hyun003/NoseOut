"""받아쓰기 도우미 프로세스: 부품 확인, 주고받기, 멈춤과 종료 (가짜 도우미로). 마지막 시험만 실제 엔진을 쓴다."""

import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import numpy as np
import pytest

from noseout import media, parts as listed, speech, transcribe_helper as helper
from noseout.extractors import Stopped

RATE = media.SAMPLE_RATE
windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows job objects")
SOUND = np.ones(RATE, np.int16)


@pytest.fixture
def fake(tmp_path):
    """받은 조각마다 body를 실행하는 가짜 도우미. (명령, 도우미가 자기 PID를 적는 파일)"""
    def make(body, hello='{"ready": true}'):
        path = tmp_path / "fake_helper.py"
        path.write_text(textwrap.dedent(f"""
            import json, os, struct, sys, time
            open({str(tmp_path / "pid")!r}, "w").write(str(os.getpid()))
            source, target = sys.stdin.buffer, sys.stdout.buffer
            def send(body):
                body = body.encode()
                target.write(struct.pack("<I", len(body)) + body); target.flush()
            send({hello!r})
            while head := source.read(4):
                pcm = source.read(struct.unpack("<I", head)[0])
                {body}
        """), encoding="utf-8")
        return [sys.executable, "-I", str(path)]
    return make


def alive(pid: int) -> bool:
    import ctypes
    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    code = ctypes.c_uint32()
    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
    ctypes.windll.kernel32.CloseHandle(handle)
    return code.value == 259


def gone(tmp_path, seconds=10) -> bool:
    pid = int((tmp_path / "pid").read_text())
    until = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < until:
        time.sleep(0.05)
    return not alive(pid)


def test_sound_goes_out_and_words_come_back(fake):
    answer = """send(json.dumps({"status": 0, "words": [[0.5, 1.0, f"소리 {len(pcm)}"]]}, ensure_ascii=False))"""
    with speech.Recognizer(command=fake(answer)) as engine:
        assert engine.words(SOUND) == [(0.5, 1.0, f"소리 {RATE * 2}")]
        assert engine.words(SOUND[:100]) == [(0.5, 1.0, "소리 200")]


@pytest.mark.parametrize("status, usable", [(0, True), (18, True), (19, True), (1, False), (13, False)])
def test_partial_results_are_used(fake, status, usable):
    """길이나 되풀이 때문에 중간에 그친 결과는 쓴다(지어낸 부분은 뒤에서 거른다). 나머지는 엔진의 오류다."""
    with speech.Recognizer(command=fake(f"""send('{{"status": {status}, "words": [[0, 1, "a"]]}}')""")) as engine:
        if usable:
            assert engine.words(SOUND) == [(0.0, 1.0, "a")]
        else:
            with pytest.raises(speech.SpeechError):
                engine.words(SOUND)


@windows_only
@pytest.mark.parametrize("busy", [False, True])
def test_engine_that_dies_or_hangs_is_reported_and_ended(fake, tmp_path, monkeypatch, busy):
    """`busy`: PC의 CPU가 꽉 차 있었다가 한가해진다. 그동안은 기다리고, 그래도 일하지 않으면 멈춘 것이다."""
    with speech.Recognizer(command=fake("os._exit(3)")) as engine:
        for _ in range(2):
            with pytest.raises(speech.SpeechError, match="ended"):
                engine.words(SOUND)
            engine._answers.put(None)
    monkeypatch.setattr(speech, "ANSWER_SECONDS", 1.5)
    started = time.monotonic()
    use_pc(monkeypatch, lambda: busy and time.monotonic() < started + 4)
    with speech.Recognizer(command=fake("time.sleep(600)")) as engine:
        with pytest.raises(speech.SpeechError, match="no answer"):
            engine.words(SOUND)
    assert gone(tmp_path)
    assert (time.monotonic() - started > 5) == busy


def use_pc(monkeypatch, full) -> None:
    """PC가 바쁜지를 정한다: 논 시간이 늘지 않으면 꽉 찬 것이다."""
    seen = [0.0, time.monotonic()]

    def seconds():
        now = time.monotonic()
        seen[0] += 0 if full() else 8 * (now - seen[1])
        seen[1] = now
        return seen[0], now * 16
    monkeypatch.setattr(speech, "_pc_seconds", seconds)


WORKS = """(lambda until: [sum(range(20000)) for _ in iter(lambda: time.monotonic() < until, False)])(time.monotonic() + 5); send('{"status": 0, "words": []}')"""


@windows_only
@pytest.mark.parametrize("how", ["working", "no turn"])
def test_a_slow_engine_is_waited_for(fake, monkeypatch, how):
    """오래 걸려도 일하고 있으면, 그리고 PC가 바빠 차례를 얻지 못하면 멈춘 것이 아니다."""
    monkeypatch.setattr(speech, "ANSWER_SECONDS", 1.5)
    use_pc(monkeypatch, lambda: how == "no turn")
    body = WORKS if how == "working" else """time.sleep(5); send('{"status": 0, "words": []}')"""
    with speech.Recognizer(command=fake(body)) as engine:
        started = time.monotonic()
        assert engine.words(SOUND) == [] and time.monotonic() - started > 4


@windows_only
def test_an_engine_that_works_forever_without_an_answer_is_ended(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(speech, "WORK_SECONDS", 2.0)
    with speech.Recognizer(command=fake("while True: pass")) as engine:
        with pytest.raises(speech.SpeechError, match="no answer"):
            engine.words(SOUND)
    assert gone(tmp_path)


class Clock:
    """시계, 도우미가 쓴 CPU, PC의 논 시간을 시험이 정한다."""

    def __init__(self, monkeypatch, full: bool):
        self.now, self.cpu, self.moved, self.idle = 1000.0, 0.0, 0, 0.0
        self.full = full
        monkeypatch.setattr(speech.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(speech, "_work", lambda job: (self.cpu, self.moved))
        monkeypatch.setattr(speech, "_pc_seconds", lambda: (self.idle, self.now * 16))

    def over_after(self, patience, limit: int, cpu: float = 0.0) -> int | None:
        """1초씩 `limit`초까지. 멈췄다고 한 때(초). `cpu`: 1초마다 쓰는 CPU 시간."""
        for second in range(1, limit + 1):
            self.now += 1
            self.cpu += cpu
            self.idle += 0 if self.full else 8
            if patience.over():
                return second


def test_time_limits_of_the_helper(monkeypatch):
    """꽉 찬 PC: 30분 동안 한 일이 전혀 없을 때만 멈춘 것이다. 한가한 PC: 2분. 일하고 있으면 CPU를 40분 쓸 때까지."""
    def after(full, limit, cpu=0.0):
        clock = Clock(monkeypatch, full)
        return clock.over_after(speech._Patience(None, speech.ANSWER_SECONDS), limit, cpu)
    assert speech.ANSWER_SECONDS == 120 and after(False, 200) == 121
    assert after(True, 2000) == 1801
    assert after(True, 20_000, cpu=0.01) is None                    # 아주 조금씩이라도 차례를 얻는다
    assert after(False, 2399, cpu=1.0) is None and after(True, 2500, cpu=1.0) == 2401
    assert after(False, 700, cpu=4.0) == 601                        # 여러 스레드로 쓴 것은 더한다


@windows_only
@pytest.mark.parametrize("how", ["stop", "hang"])
def test_an_engine_that_does_not_take_the_sound_is_not_waited_for_forever(tmp_path, monkeypatch, how):
    """도우미가 읽지 않으면 30초 조각(약 1MB)을 다 쓰지 못한다."""
    path = tmp_path / "fake_helper.py"
    path.write_text("""import struct, sys, time
body = b'{"ready": true}'
sys.stdout.buffer.write(struct.pack("<I", len(body)) + body); sys.stdout.buffer.flush()
time.sleep(600)""")
    monkeypatch.setattr(speech, "ANSWER_SECONDS", 1.5)
    use_pc(monkeypatch, lambda: False)
    started = time.monotonic()
    with speech.Recognizer(command=[sys.executable, "-I", str(path)]) as engine:
        with pytest.raises(Stopped if how == "stop" else speech.SpeechError):
            engine.words(np.ones(30 * RATE, np.int16), should_stop=lambda: how == "stop" and time.monotonic() - started > 1)
    assert time.monotonic() - started < 15


@windows_only
def test_stop_does_not_wait_for_the_engine(fake, tmp_path):
    with speech.Recognizer(command=fake("time.sleep(600)")) as engine:
        started = time.monotonic()
        with pytest.raises(Stopped):
            engine.words(SOUND, should_stop=lambda: time.monotonic() - started > 0.5)
        assert time.monotonic() - started < 5
    assert gone(tmp_path)


def test_bad_parts_are_told_apart_from_other_problems(fake):
    with pytest.raises(speech.BadParts, match="not the expected file"):
        speech.Recognizer(command=fake("pass", '{"error": "BadParts: x is not the expected file", "parts": true}'))
    with pytest.raises(speech.SpeechError, match="memory") as caught:
        speech.Recognizer(command=fake("pass", '{"error": "RuntimeError: memory", "parts": false}'))
    assert not isinstance(caught.value, speech.BadParts)


@windows_only
def test_helper_ends_when_the_app_is_killed(fake, tmp_path):
    """앱이 정리할 틈 없이 죽어도 도우미가 남지 않는다."""
    app = tmp_path / "app.py"
    app.write_text(textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, {str(Path(speech.__file__).parents[1])!r})
        from noseout import speech
        engine = speech.Recognizer(command={fake("time.sleep(600)")!r})
        print("ready", flush=True)
        time.sleep(600)
    """), encoding="utf-8")
    process = subprocess.Popen([sys.executable, str(app)], stdout=subprocess.PIPE)
    try:
        assert process.stdout.readline().strip() == b"ready"
        assert alive(int((tmp_path / "pid").read_text()))
    finally:
        process.kill()          # venv의 python.exe는 진짜 파이썬을 자식으로 띄우고, 그것도 함께 끝난다
        process.wait()
        process.stdout.close()
    assert gone(tmp_path)


def test_engine_settings_are_not_taken_from_the_environment(monkeypatch):
    for name in ("TRANSCRIBE_ONE", "transcribe_two", "GGML_THREE"):
        monkeypatch.setenv(name, "x")
    monkeypatch.setenv("NOSEOUT_TEST_KEEP", "1")
    kept = {name.upper() for name in speech.helper_environment()}
    assert "NOSEOUT_TEST_KEEP" in kept and not any(name.startswith(("TRANSCRIBE_", "GGML_")) for name in kept)


# 부품 확인


@pytest.fixture
def parts(tmp_path, monkeypatch):
    folder, model = tmp_path / "engine", tmp_path / "model.gguf"
    folder.mkdir()
    model.write_bytes(b"model")
    monkeypatch.setattr(helper, "MODEL", ("model.gguf", 5, hashlib.sha256(b"model").hexdigest()))
    monkeypatch.setattr(helper, "LIBRARIES", {name: (1, hashlib.sha256(name.encode()).hexdigest()) for name in ("a.dll", "b.dll")})
    for name in ("a.dll", "b.dll"):
        (folder / name).write_bytes(name.encode())
    (folder / "LICENSE").write_text("MIT")
    monkeypatch.setattr(speech, "ENGINE_FOLDER", folder)
    monkeypatch.setattr(speech, "MODEL_FILE", model)
    monkeypatch.setattr(speech, "find", lambda tool: "C:/ffmpeg/" + tool)
    return folder, model


def test_only_the_expected_files_are_opened(parts):
    folder, model = parts
    helper.check_parts(str(folder), str(model))
    (folder / "extra.dll").write_bytes(b"x")
    with pytest.raises(helper.BadParts):
        helper.check_parts(str(folder), str(model))
    (folder / "extra.dll").unlink()
    (folder / "b.dll").write_bytes(b"changed")
    with pytest.raises(helper.BadParts, match="b.dll"):
        helper.check_parts(str(folder), str(model))
    (folder / "b.dll").write_bytes(b"b.dll")
    model.write_bytes(b"other")
    with pytest.raises(helper.BadParts, match="model"):
        helper.check_parts(str(folder), str(model))


@windows_only
def test_missing_parts_are_named(parts, monkeypatch):
    folder, model = parts
    assert speech.missing() == []
    model.write_bytes(b"half downloaded")
    assert speech.missing() == ["받아쓰기 모델"]
    model.unlink()
    (folder / "a.dll").unlink()
    assert speech.missing() == ["받아쓰기 엔진", "받아쓰기 모델"]
    monkeypatch.setattr(speech, "find", lambda tool: None)
    assert speech.missing() == ["받아쓰기 엔진", "받아쓰기 모델", "FFmpeg"]


def test_helper_refuses_other_arguments(tmp_path):
    def run(*args):
        done = subprocess.run([sys.executable, "-I", str(Path(helper.__file__)), *args], capture_output=True, input=b"")
        size = struct.unpack("<I", done.stdout[:4])[0] if done.stdout else 0
        return done.returncode, json.loads(done.stdout[4:4 + size] or b"null"), done.stderr
    assert run() == (2, None, b"") and run("--engine", "x", "--model", "y", "--threads", "many") == (2, None, b"")
    code, answer, errors = run("--engine", "vendor", "--model", "m.gguf", "--threads", "4")       # 상대 경로는 열지 않는다
    assert (code, errors) == (1, b"") and "absolute" in answer["error"] and answer["parts"] is True


def test_oversized_request_ends_the_helper():
    class Never:
        def run(self, pcm):
            raise AssertionError
    target = io.BytesIO()
    helper.serve(io.BytesIO(struct.pack("<I", helper.LONGEST + 2)), target, Never())
    helper.serve(io.BytesIO(struct.pack("<I", 100) + b"only this"), target, Never())
    assert target.getvalue() == b""


def test_pinned_files_match_the_download_list():
    """도우미가 여는 파일과 앱이 받는 파일이 같은 것이어야 한다."""
    engine, model = listed.PARTS["engine"], listed.PARTS["model"]
    assert {f.name: (f.size, f.sha256) for f in engine.files if f.opened} == helper.LIBRARIES
    assert [(f.name, f.size, f.sha256) for f in model.files] == [helper.MODEL] and model.sha256 == helper.MODEL[2]
    assert engine.home(speech.ROOT) == speech.ENGINE_FOLDER and engine.version == helper.ENGINE_VERSION
    assert model.home(speech.ROOT) == speech.MODEL_FILE.parent


@pytest.mark.skipif(bool(speech.missing()), reason="speech engine not in vendor/transcribe and models")
def test_real_engine_hears_nothing_in_noise_and_words_in_speech(test_data):
    """한국어 음성 합성으로 만든 메모(make_test_data.py)."""
    path = test_data / "media" / "음성메모_0917.m4a"
    if not path.exists() or media.find("ffmpeg") is None:
        pytest.skip("no Korean voice memo in test_data")
    rng = np.random.default_rng(0)
    noise = rng.normal(0, 1500, 10 * RATE).astype(np.int16)
    with speech.Recognizer() as engine:
        assert engine.words(noise) == []
        duration = media.probe(str(path))[0]
        words = engine.words(next(media.sound(str(path), duration)))
    text = "".join(word for _, _, word in words)
    assert len(text) > 10 and any("가" <= ch <= "힣" for ch in text)
    assert all(0 <= a <= b <= duration + 1 for a, b, _ in words) and [w[0] for w in words] == sorted(w[0] for w in words)


def test_reasons_sent_to_the_app_hold_no_path():
    """앱은 도우미가 보낸 까닭을 기록에 적는다. 오류의 글에는 사용자의 폴더가 든다."""
    missing = FileNotFoundError(2, "No such file", r"C:\Users\홍길동\model.gguf")
    for error in (missing, OSError(r"Could not find module 'C:\Users\홍길동\x.dll'"), RuntimeError(r"C:\Users\홍길동")):
        assert "홍길동" not in helper._plain(error) and type(error).__name__ in helper._plain(error)
    assert helper._plain(missing) == "FileNotFoundError (2)" and "expected file" in helper._plain(helper.BadParts("the model is not the expected file"))
