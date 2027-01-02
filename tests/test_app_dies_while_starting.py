"""앱이 프로그램(엔진, 받아쓰기 도우미, FFmpeg)을 막 띄우고 작업 개체에 묶기 전에 죽어도 그 프로그램이 돌지 않는지."""

import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from noseout import devices, engine, media, speech

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows 작업 개체")
STARTS = {
    "engine": "engine.Embedder(engine.ServerConfig(exe=Path(sys.executable), text_model=Path(sys.executable), media_model=None))",
    "cards": "devices.cards()",
    "speech": "speech.Recognizer(command=['speech'])",
    "media": "media._Tool(['ffmpeg'], 60, lambda: False)",
}
APP = """
import os, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, {src!r})
import PySide6.QtCore
from noseout import devices, engine, media, speech
engine.SERVER_EXE = Path(sys.executable)
real = subprocess.Popen
subprocess.Popen = lambda args, **options: real([sys._base_executable, "-I", "-c", {tool!r}], **options)
def dies(self, process, *rest, **more):
    Path({pid!r}).write_text(str(process.pid))
    os._exit(23)
engine._ServerJob.assign = dies
{start}
"""


@pytest.mark.parametrize("which", STARTS)
def test_a_program_not_yet_tied_to_the_app_does_not_run(tmp_path, which):
    ran, pid = tmp_path / "ran", tmp_path / "pid"
    tool = f"import time; open({str(ran)!r}, 'w').close(); time.sleep(60)"
    code = APP.format(src=str(Path(engine.__file__).parents[1]), tool=tool, pid=str(pid), start=STARTS[which])
    try:
        assert subprocess.run([sys.executable, "-c", code], timeout=60).returncode == 23
        time.sleep(1.5)
        assert not ran.exists()
    finally:
        try:
            os.kill(int(pid.read_text()), signal.SIGTERM)          # 방금 여기서 띄운 것만
        except OSError:
            pass


def test_a_program_runs_once_it_is_tied(tmp_path):
    ran = tmp_path / "ran"
    with media._Tool([sys.executable, "-c", f"open({str(ran)!r}, 'w').close()"], 30, lambda: False) as tool:
        assert tool.finish() == 0
    assert ran.exists()


def test_a_media_tool_that_cannot_be_tied_still_works(tmp_path, monkeypatch):
    """작업 개체에 묶을 수 없는 환경: 영상과 녹음은 그대로 읽는다. 멈춘 채로 두면 안 된다."""
    monkeypatch.setattr(media._own_job().api, "AssignProcessToJobObject", lambda *_: 0)
    ran = tmp_path / "ran"
    with media._Tool([sys.executable, "-c", f"open({str(ran)!r}, 'w').close()"], 30, lambda: False) as tool:
        assert tool.finish() == 0
    assert ran.exists()


def test_an_engine_that_cannot_be_tied_is_ended(monkeypatch):
    started, real, job = [], subprocess.Popen, engine._ServerJob

    def popen(args, **options):
        started.append(real([sys.executable, "-c", textwrap.dedent("import time; time.sleep(60)")], **options))
        return started[-1]

    class Untied(job):
        def __init__(self):
            super().__init__()
            self.api.AssignProcessToJobObject = lambda *_: 0

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(engine, "_ServerJob", Untied)
    monkeypatch.setattr(speech, "_ServerJob", Untied)
    with pytest.raises(OSError):
        engine.Embedder(engine.ServerConfig(exe=Path(sys.executable), text_model=Path(sys.executable), media_model=None))
    with pytest.raises(OSError):
        speech.Recognizer(command=["speech"])
    monkeypatch.setattr(engine, "SERVER_EXE", Path(sys.executable))
    assert devices.cards() == []                 # 그래픽카드를 모르면 CPU로 읽는다
    assert len(started) == 3 and all(process.poll() is not None for process in started)
