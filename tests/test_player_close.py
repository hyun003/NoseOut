"""재생 중인 파일을 닫을 때 화면이 멈추지 않는지 본다.

QMediaPlayer.stop()은 PySide 6.12.0에서 GIL을 쥔 채 Qt 안으로 들어가 소리 스레드를 기다린다. 그때 소리 스레드가 GIL을 기다리면 둘 다 돌아오지
않는다. 실제로는 끝나는 소리 스레드가 QAudioOutput의 연결을 끊는 짧은 순간에만 겹쳐서 새 재생기를 백 번 닫으면 두 번쯤 멈췄다. 여기서는 소리
스레드가 부르는 파이썬 함수를 하나 붙여 그 순간을 늘린다: 닫을 때 소리 스레드가 반드시 GIL을 기다리므로, 화면 스레드가 GIL을 쥔 채
기다리면 매번 멈춘다. 멈춘 프로세스에서는 다른 테스트도 돌 수 없어 따로 띄우고, 거기서 스스로 스택을 남기고 끝난다.
"""

import math
import os
import struct
import subprocess
import sys
import wave
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
STUCK_SECONDS = 40       # 소리 장치를 처음 확인하는 동안(Qt가 한 번에 4초까지 기다린다)은 멈춘 것으로 보지 않는다

CHILD = """
import ctypes, faulthandler, os, sys, threading, time

from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtMultimedia import QAudioBufferOutput
from PySide6.QtWidgets import QApplication
from noseout import preview

app = QApplication([])
path, stuck = sys.argv[1], float(sys.argv[2])
screen, inside, seen = threading.get_ident(), threading.Event(), set()


def heard(_buffer):
    seen.add(threading.get_ident())
    inside.set()
    time.sleep(0.2)          # GIL을 놓았다가 다시 얻어야 돌아간다


def wait(until, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        QCoreApplication.processEvents()
        time.sleep(0.002)
    assert until()


view = preview.MediaView()
assert view._make_player()
view.sound.setVolume(0)
buffers = QAudioBufferOutput()
buffers.audioBufferReceived.connect(heard, Qt.ConnectionType.DirectConnection)
view.player.setAudioBufferOutput(buffers)
for _ in range(3):
    view.open(path, False, [], 6.0, 1.0)
    wait(lambda: view._ready)
    view.toggle()
    inside.clear()
    wait(inside.is_set)
    faulthandler.dump_traceback_later(stuck, exit=True)      # GIL 없이도 돈다
    view.close_file()
    faulthandler.cancel_dump_traceback_later()
    assert view.player.source().isEmpty()
    assert view.player.playbackState() == view.player.PlaybackState.StoppedState
    os.rename(path, path + ".x")                             # 닫자마자 바꿀 수 있다
    os.rename(path + ".x", path)
    inside.clear()
    time.sleep(0.3)
    assert not inside.is_set()                               # 닫은 파일의 소리는 더 나오지 않는다
assert seen and screen not in seen                           # 소리 스레드가 부른 것이 맞다
print("closed", flush=True)
# 여기서 보는 것은 닫기뿐이다: 끝낼 때의 Qt 정리는 거치지 않는다
ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0)
"""


def tone(path: Path, seconds: int = 6) -> str:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(8000)
        out.writeframes(b"".join(struct.pack("<h", int(3000 * math.sin(i / 5))) for i in range(8000 * seconds)))
    return str(path)


def test_closing_a_playing_file_does_not_hold_the_gil_while_it_waits(tmp_path):
    run = subprocess.run([sys.executable, "-c", CHILD, tone(tmp_path / "녹음.wav"), str(STUCK_SECONDS)], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=150,
                         env={**os.environ, "PYTHONPATH": str(SRC), "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"})
    assert run.returncode == 0 and "closed" in run.stdout, run.stderr[-6000:]
