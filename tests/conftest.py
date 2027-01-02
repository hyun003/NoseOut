import gc
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
# 테스트(와 테스트가 띄우는 하위 프로세스)는 실제 %LOCALAPPDATA%\NoseOut·DigUpWin을 쓰거나 옮기지 않는다.
os.environ["NOSEOUT_HOME"] = str(ROOT / ".tmp" / "pytest-home")
os.environ.pop("DIGUPWIN_HOME", None)
# pytest.ini의 --basetemp(.tmp/pytest)는 상위 폴더를 만들지 않는다: 새로 받은 저장소에는 .tmp가 없어 tmp_path가 모두 실패했다.
(ROOT / ".tmp").mkdir(exist_ok=True)

try:
    # winrt(Windows OCR)를 PySide6보다 먼저 불러오면 PySide6를 불러올 때 프로세스가 죽는다(access violation, 2026-10-13
    # 확인). 앱은 app.py가 PySide6를 먼저 불러오므로 안전하다. 테스트도 같은 순서가 되게 여기서 먼저 불러 둔다.
    import PySide6.QtCore  # noqa: E402,F401
except ImportError:
    pass

from noseout import engine  # noqa: E402

RESULTS = ROOT / "results"
REFERENCE = Path(__file__).parent / "reference"
FIXTURES = Path(__file__).parent / "fixtures"


def _engine_ready() -> str | None:
    for path in (engine.SERVER_EXE, engine.TEXT_MODEL, engine.MEDIA_MODEL):
        if not path.exists():
            return f"missing {path.relative_to(ROOT)}"
    return None


requires_engine = pytest.mark.skipif(_engine_ready() is not None, reason=_engine_ready() or "")


@pytest.fixture(autouse=True)
def no_real_startup_entries(monkeypatch):
    """테스트는 실제 Windows 시작 항목(HKCU Run)을 읽거나 바꾸지 않는다: 기본 저장소를 메모리 대체 구현으로 바꾼다."""
    from noseout import prefs

    monkeypatch.setattr(prefs, "RegistryRun", prefs.MemoryRun)


@pytest.fixture(autouse=True)
def no_real_clipboard(monkeypatch):
    """어떤 시험도 쓰는 사람의 클립보드를 바꾸지 않는다. 넣은 것은 이 목록에 남는다. 진짜로 넣는 시험(test_real_clipboard.py)은 러너에서만 돈다."""
    try:
        from noseout import uses
    except ImportError:
        return None
    copied = []
    monkeypatch.setattr(uses, "put", lambda contents, owner=0: copied.append(contents) or True)
    return copied


@pytest.fixture(autouse=True)
def no_real_transcription(monkeypatch):
    """앱을 띄우는 테스트가 이 PC에 받아 둔 받아쓰기 엔진을 돌리지 않는다. 받아쓰기 테스트는 가짜 엔진을 주고 되돌린다."""
    try:
        from noseout.app import App
    except ImportError:
        return
    monkeypatch.setattr(App, "speech_missing", staticmethod(lambda: ["받아쓰기 엔진"]))


@pytest.fixture(autouse=True)
def no_device_choice(monkeypatch):
    """앱을 띄우는 테스트가 이 PC의 그래픽카드를 재지 않는다. 장치 고르기의 테스트(test_devices.py)는 가짜 그래픽카드를 주고 되돌린다."""
    monkeypatch.setattr(engine, "chooser", None)
    try:
        from noseout.app import App
    except ImportError:
        return
    monkeypatch.setattr(App, "choose_device", False)


@pytest.fixture(autouse=True)
def no_real_update_check(monkeypatch):
    """어떤 테스트도 진짜 GitHub에 새 버전을 묻지 않는다. 새 버전 테스트는 컴퓨터 안의 서버로 바꿔 쓴다. 코드에 적힌 진짜 주소를 준다."""
    try:
        from noseout import updates
    except ImportError:
        return None
    real = updates.ADDRESS
    monkeypatch.setattr(updates, "ADDRESS", "https://127.0.0.1:9/")
    return real


@pytest.fixture(autouse=True)
def no_real_folders_or_text_size(monkeypatch):
    """첫 실행 창이 이 PC의 문서와 사진 폴더를 보지 않고, 크기 시험이 이 PC의 텍스트 크기에 따라 달라지지 않게 한다. 쓰는 테스트는 자기 값을 준다."""
    try:
        from noseout import app, look
    except ImportError:
        return
    monkeypatch.setattr(app, "known_folder", lambda guid: None)
    monkeypatch.setattr(look, "read_text_scale", lambda: 1.0)
    monkeypatch.setattr(look, "_scale", None)


@pytest.fixture
def swept():
    """앞의 시험이 버린 Qt 창을 본 스레드에서 먼저 치운다. 첫 실행 창이 폴더를 세는 스레드에서 파이썬의 쓰레기 수집이 돌면 그 창들이 거기서 지워지고,
    Qt의 창은 본 스레드에서만 지울 수 있어 프로세스가 가끔 죽었다(access violation, 2027-01-02)."""
    gc.collect()


@pytest.fixture(scope="session", autouse=True)
def no_collecting_by_chance():
    """시험이 버린 창과 타이머를 뒤쪽 스레드가 치우다 프로세스가 가끔 죽었다(access violation, 2027-01-02, docs/architecture.md 2.4.22). 앱처럼 저절로
    치우지 않게 하고, 시험 하나가 끝날 때마다 쌓였으면 여기서 치운다."""
    gc.disable()
    yield
    gc.enable()


@pytest.fixture(autouse=True)
def swept_here(no_collecting_by_chance):
    yield
    try:
        from noseout import sweep
    except ImportError:
        return
    sweep.sweep()


@pytest.fixture(scope="session", autouse=True)
def delete_leftover_widgets():
    """세션이 끝날 때 남은 최상위 Qt 위젯을 QApplication이 살아 있을 때 지운다. 부모 없는 대화상자가 Python 종료
    단계까지 남으면 QApplication보다 늦게 정리되며 모든 테스트가 통과한 뒤에도 프로세스가 간헐적으로 죽었다
    (0xC0000005/0xC0000409, Git Bash에서는 127·139로 보임; 2026-10-14 재현, docs/progress.md)."""
    yield
    try:
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return
    application = QApplication.instance()
    if application is None:
        return
    for widget in application.topLevelWidgets():
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


@pytest.fixture(scope="session")
def embedder():
    RESULTS.mkdir(exist_ok=True)
    with engine.Embedder(engine.ServerConfig(log=RESULTS / "llama-server.log")) as e:
        yield e


TEST_DATA = ROOT / "test_data"


@pytest.fixture(scope="session")
def test_data() -> Path:
    """2단계 합성 테스트 폴더. 없으면 scripts/make_test_data.py로 만든다. 테스트는 이 폴더만 읽는다."""
    if not (TEST_DATA / "documents" / "lease_agreement.pdf").exists():
        import subprocess

        subprocess.run([sys.executable, str(ROOT / "scripts" / "make_test_data.py")], check=True)
    return TEST_DATA


@pytest.fixture(scope="session")
def record():
    """테스트가 측정값을 results/metrics.json에 남긴다."""
    RESULTS.mkdir(exist_ok=True)
    metrics: dict = {}
    yield metrics
    (RESULTS / "metrics.json").write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")


@pytest.fixture(autouse=True)
def no_version_question(request, monkeypatch):
    """검색 창 아래는 한 번에 한 줄이라, 새 버전을 알릴지 묻는 동안 남은 안내가 보이지 않는다. 그 물음을 보는 시험이 아니면 묻지 않는다."""
    if request.module.__name__ not in ("test_updates", "test_first_run", "test_regain_settings") and "noseout.updates" in sys.modules:
        monkeypatch.setattr(sys.modules["noseout.updates"].Updates, "question", lambda self: False)
