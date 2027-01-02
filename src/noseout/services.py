"""화면이 멈추지 않도록 검색과 색인을 각자의 QThread에서 돌린다(5단계).

- SearchService: 텍스트 전용 엔진(mmproj 없이, 원본의 검색 헬퍼와 같은 역할)과 색인 연결을 자기 스레드에서 가진다.
  화면은 요청 번호와 함께 검색을 보내고, 가장 최근 요청만 처리·표시한다.
- 코드 검색(6단계): "code:"로 시작하는 검색만 코드 색인(code.sqlite)을 본다(원본 CodeQuery). 코드 색인은 코드 폴더의
  코드 파일만 담고, 일반 색인과 따로 만든다.
- 검색 엔진은 REST_SECONDS 동안 찾기도 분석도 없으면 끈다(SearchService.rest). 일부러 끈 것은 고장이 아니다: 다시 찾으면 쓴 글자 그대로 찾은 것을
  먼저 보내고(early), 옆 스레드에서 켠 뒤 같은 요청의 답을 보낸다. 검색 창을 열면 그때부터 켠다(wake).
- IndexService: 색인할 때만 전체 엔진(텍스트+이미지+음성)을 띄운다. 파일마다 진행을 알리고, 중지하면 지금 파일이 끝난 뒤
  멈춘다(파일마다 커밋하므로 읽은 것은 남는다). 앱을 끌 때 오래 걸리면 엔진을 먼저 끊어 지금 파일을 되돌리고 끝낸다.
사용자에게는 이해하기 쉬운 한국어 안내만 보낸다. 자세한 오류는 로그 파일에 남긴다.
"""

from __future__ import annotations

import logging
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import ExitStack, contextmanager, nullcontext
from functools import cache
from pathlib import Path

import requests
from PIL import Image
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QImage

from . import code as code_files
from . import captures, crawler, engine, erase, keywords, media, names, narrowing, ntfs, ocr, pace, parts, places, prompts, retries, rules, scope, speech, stats, transcripts, when_what
from .crawler import root_problem, Stopped
from .indexer import Chosen, CODE_COMPONENTS, disk_changed, EngineUnstable, INDEX_FORMAT, IncompatibleIndex, Indexer, read_last, version_problem
from .reading import forget, ReadingNote
from .searcher import Searcher, Superseded
from .store import IndexStore, SCHEMA_VERSION
from .workdir import sweep
from . import pathkey, spelling

log = logging.getLogger("noseout")

# 검색 엔진을 띄우는 횟수의 상한. 검색에 한 번 성공하면 다시 0부터 센다: 가끔 죽는 엔진은 계속 살리고, 뜨지 못하거나 뜨자마자
# 죽기를 되풀이하는 엔진은 그만 띄운다. 띄우기에 실패했을 때만 다음 시도 전에 쉰다(GPU 메모리가 비기를 기다린다).
MAX_LAUNCHES = 3
CAPTURE_ENGINE_MS = 60_000     # 캡처를 찾은 뒤 그림을 읽는 엔진을 켜 두는 시간. 이어서 또 붙여 넣으면 바로 쓴다
REST_SECONDS = 600.0           # 이만큼 찾기도 분석도 없으면 검색 엔진을 꺼서 메모리를 돌려준다
WAKE_AGAIN = 60.0              # 다시 켜지 못했으면(다른 프로그램이 그래픽 메모리를 다 씀 등) 이만큼은 새로 찾아도 켜 보지 않는다
VECTORS = 50
REST_MS = 5_000            # 이름 목록이 바뀐 뒤 지운 이름의 흔적을 정리할 때까지 기다리는 시간
RETRY_MS = 600_000         # 디스크가 모자라거나 다른 연결이 읽고 있어 정리하지 못했을 때 다시 해 보는 간격
LAUNCH_WAIT = (2.0, 10.0)   # 첫 번째, 두 번째 실패 뒤에 쉬는 초


class EngineGaveUp(RuntimeError):
    """검색 엔진을 MAX_LAUNCHES번 띄워도 검색 한 번을 끝내지 못했다."""


@contextmanager
def giving_way(db: sqlite3.Connection, over: Callable[[], bool]) -> Iterator[None]:
    """이 안에서 하는 조회는 `over`가 참이 되면 도중에도 그만둔다(sqlite3.OperationalError). 큰 목록에서 조회 하나가 오래 걸려도 기다리는 것이 없다."""
    db.set_progress_handler(over, 20_000)
    try:
        yield
    finally:
        db.set_progress_handler(None, 0)


def _why_incompatible(problem: str) -> str:
    """읽어 둔 것을 함께 쓸 수 없는 까닭(indexer.version_problem). 아는 것만 말한다: 버전이 다르다는 것은 저장한 모양의 번호가 다를 때만 안다."""
    if re.search(r"\bengine ", problem):
        return "지금과 다른 모델이나 프로그램으로 만든 것이라"
    made = re.search(r"\bformat '(\d+)'", problem)
    if made:
        return f"{'더 새 버전의' if int(made[1]) > int(INDEX_FORMAT) else '버전이 다른'} NoseOut이 만든 것이라"
    return "무엇으로 만든 것인지 알 수 없어"


def friendly(error: BaseException) -> str:
    """예외를 사용자용 한국어 안내로. traceback은 보여 주지 않는다(로그에만)."""
    if isinstance(error, IncompatibleIndex):
        name = "code.sqlite" if "code.sqlite" in str(error) else "index.sqlite"
        what = "코드에서 읽어 둔 내용" if name == "code.sqlite" else "읽어 둔 내용"
        return (f"{what}은 {_why_incompatible(str(error))} 함께 쓸 수 없습니다. 지우지 않고 그대로 두었습니다. 다시 읽으려면 NoseOut을 끄고 "
                f"설정 폴더의 {name} 파일을 다른 곳으로 옮긴 뒤, NoseOut을 켜고 '읽기 시작'을 누르세요.")
    if isinstance(error, FileNotFoundError) and str(getattr(error, "filename", "") or "").lower().endswith(
            ("llama-server.exe", ".gguf")):
        return "내용으로 찾는 데 쓰는 파일이 없습니다. NoseOut을 다시 설치하거나, 받은 ZIP을 새 폴더에 모두 풀어 주세요."
    if isinstance(error, EngineGaveUp):
        return "내용으로 찾는 기능이 되풀이해서 멈춰 더 켜지 않습니다. 그래픽카드를 많이 쓰는 다른 프로그램을 끈 뒤 NoseOut을 다시 시작하세요."
    if isinstance(error, EngineUnstable):
        return ("파일을 읽는 프로그램이 되풀이해서 멈춰 읽기를 그만두었습니다. 그래픽카드를 많이 쓰는 다른 프로그램을 "
                "끈 뒤 '읽기 시작'을 다시 누르면 이어서 읽습니다.")
    if isinstance(error, engine.InputRejected):
        return "이 검색어로는 내용을 찾을 수 없습니다. 다른 검색어로 찾아 보세요."
    if isinstance(error, (TimeoutError, RuntimeError)) and "llama-server" in str(error):
        return "내용으로 찾는 기능을 켜지 못했습니다. 그래픽카드를 많이 쓰는 다른 프로그램을 끈 뒤 다시 시도하세요."
    if isinstance(error, requests.RequestException):
        return "내용을 읽고 찾는 기능이 도중에 멈췄습니다. 다시 시도하세요. 읽던 파일은 다음에 이어서 읽습니다."
    if isinstance(error, ValueError) and ("refusing to index" in str(error) or "not a folder" in str(error)):
        return folder_message(str(error))
    return "예상하지 못한 오류가 났습니다. 자세한 내용은 설정 폴더의 app.log에 남겼습니다."


BROKEN_NAME = ("폴더 이름이나 그 위 폴더 이름에 깨진 글자가 있어 고를 수 없습니다. 파일 탐색기에서 이름을 바꾼 뒤 다시 골라 "
               "주세요. 다른 설정은 그대로입니다.")


def said(reason: str) -> str:
    """색인에 적힌 실패 이유를 화면에 보일 말로. 사용자가 고칠 수 있는 것만 바꾼다."""
    marks = ((parts.NO_TOOL, parts.NO_TOOL_SAID), (parts.OLD_TOOL, parts.OLD_TOOL_SAID), (parts.BUSY_TOOL, parts.BUSY_TOOL_SAID))
    return next((text for mark, text in marks if reason.endswith(mark)), reason)


def folder_message(problem: str) -> str:
    if "cannot store the name" in problem:
        return BROKEN_NAME
    if "drive root" in problem:
        return "드라이브 전체는 고를 수 없습니다. 검색할 폴더를 골라 주세요."
    if "whole user folder" in problem:
        return "사용자 폴더 전체는 고를 수 없습니다. 문서·사진처럼 검색할 하위 폴더를 골라 주세요."
    if "system folder" in problem:
        return "Windows·프로그램·앱 데이터 폴더는 고를 수 없습니다."
    if "link or junction" in problem:
        return "다른 폴더로 이어 주기만 하는 연결 폴더는 고를 수 없습니다. 실제 폴더를 골라 주세요."
    if "not a folder" in problem:
        return "폴더가 없거나 열 수 없습니다."
    return "이 폴더는 고를 수 없습니다."


def name_folder_message(problem: str) -> str:
    if "link or junction" in problem:
        return "다른 폴더로 이어 주기만 하는 연결 폴더는 고를 수 없습니다. 실제 폴더나 드라이브를 골라 주세요."
    if "system folder" in problem:
        return "Windows·프로그램·앱 데이터 폴더는 이름으로만 찾는 곳으로도 고를 수 없습니다."
    return "폴더가 없거나 열 수 없습니다."


def check_name_folder(path: str) -> str | None:
    """이름 검색 범위로 고를 때의 검사: 드라이브 루트·사용자 폴더 전체 허용(이름·경로만), 시스템 폴더·링크는 거부."""
    if not scope.storable(path):
        return BROKEN_NAME
    problem = rules.name_root_problem(path)
    return name_folder_message(problem) if problem else None


FILE_PROBLEMS = {
    "missing": "파일이 없습니다(옮겨졌거나 지워짐).",
    "name": "파일이나 폴더 이름에 깨진 글자가 있어 읽을 수 없습니다. 파일 탐색기에서 이름을 바꾼 뒤 다시 해 보세요.",
    "long": "경로가 260자를 넘어 읽을 수 없습니다. 상위 폴더 이름을 줄이거나 짧은 곳으로 옮기세요.",
    "link": "다른 곳으로 이어 주는 연결을 거친 파일은 읽지 않습니다.",
    "folder": "폴더는 통째로 고를 수 없습니다. 설정의 '폴더'에서 추가하세요.",
    "hidden": "숨김 파일은 읽지 않습니다.", "secret": "키·비밀번호 파일은 읽지 않습니다.",
    "unsupported": "이 종류는 내용을 읽지 못합니다(문서·PDF·그림·녹음·영상만).",
    "system": "Windows·프로그램·앱 데이터 폴더의 파일은 읽지 않습니다.",
    "developer": "개발·숨김 폴더(node_modules, .venv 등) 안의 파일은 읽지 않습니다.",
    "cloud": "인터넷(OneDrive 등)에만 있는 파일은 저절로 내려받지 않으므로 읽지 않습니다. 이 PC에 내려받은 뒤 다시 해 보세요.",
}


def check_file(path: str) -> str | None:
    from .crawler import file_problem

    problem = file_problem(path)
    return FILE_PROBLEMS.get(problem, problem) if problem else None


def check_folder(path: str) -> str | None:
    """폴더를 고를 때의 검사: 색인(crawler)과 같은 규칙. 문제가 있으면 사용자용 안내."""
    problem = root_problem(path)
    return folder_message(problem) if problem else None


def _interrupt(db) -> None:
    """다른 스레드에서 다시 쓰는 중이면 그만두게 한다. SQLite가 되돌리므로 색인은 그대로다."""
    try:
        if db is not None:
            db.interrupt()
    except sqlite3.ProgrammingError:       # 막 닫혔다
        pass


class SearchService(QObject):
    ready = Signal(str)                  # 상태 문구
    refreshed = Signal(str)              # 색인 중 새로 읽은 뒤의 상태 문구 (검색을 다시 보내지 않는다)
    results = Signal(int, str, list)     # 요청 번호, 검색어, Hit 목록
    early = Signal(int, str, list)       # 꺼 둔 엔진을 켜는 동안: 쓴 글자가 그대로 든 것만. 뜻까지 찾은 답은 results로 이어서 간다
    failed = Signal(int, str)            # 요청 번호(-1 = 켜지 못했거나 켜지 못해 다시 해 보는 중), 안내
    awake = Signal()                     # 꺼 둔 엔진이 켜졌는데 기다리던 검색이 없다: 켜지 못했다고 알린 검색이 화면에 있으면 다시 찾게 한다
    _woke = Signal(object)               # 옆 스레드에서 다시 켜는 일이 끝났다: 켜지 못했으면 그 오류
    paced = Signal(object)               # 이 PC의 빠르기 (measure)
    probed = Signal(int, bool)           # 예시의 번호, 결과가 있는지 (probe)

    def __init__(self, db: Path, config: engine.ServerConfig | None = None, roots: list[str] | None = None,
                 exclusions: list[str] | None = None, code_db: Path | None = None,
                 code_roots: list[str] | None = None):
        super().__init__()
        self.db = Path(db)
        self.code_db = Path(code_db) if code_db else self.db.with_name("code.sqlite")
        self.code_roots = code_roots   # None: 범위 제한 없음(기존 API), 앱은 목록을 넘긴다
        self.code_store: IndexStore | None = None
        self.code_searcher: Searcher | None = None
        self.allowed_code: set[int] | None = None
        self.incompatible: dict[str, str] = {}   # "main"/"code" → 사용자 안내 (엔진이 다른 색인은 검색에 쓰지 않는다)
        self.config = config             # 없으면 글만 쓰는 엔진 (engine.launch)
        self.latest = 0                  # 화면의 마지막 요청 번호. 이보다 앞선 검색은 버린다: 엔진을 다시 띄우지도, 실패로 알리지도 않는다
        self.busy: Callable[[], bool] = lambda: False      # 지금은 끄면 안 되는가 (앱이 정한다: 분석, 받아쓰기, 캡처로 찾기)
        self.probing = -1                # 화면이 확인하려는 예시의 번호. 사람이 찾기 시작하면 바뀌어 확인이 물러난다
        self._example_vectors: dict[str, object] = {}
        self._pace_wanted = False        # 꺼 둔 사이에 빠르기를 물었다: 켜지면 잰다
        self.embedder: engine.Embedder | None = None
        self._launches = 0               # 마지막으로 검색에 성공한 뒤 엔진을 띄운 횟수
        self._engine_down = False        # 띄웠던 엔진이 끊겼다: 다음 검색 때 다시 띄운다
        self.resting = False             # 쓰지 않아 일부러 껐다 (다시 켜는 중에도 참이다). 이 스레드에서만 바꾼다
        self.used_at = time.monotonic()  # 마지막으로 사용자가 찾았거나, 찾으려고 창을 열었거나, 시킨 분석이 끝난 때
        self._waking = False
        self._waiting: tuple | None = None       # 켜지면 답할 마지막 검색 (search의 인자)
        self._no_wake: tuple[float, str] | None = None     # 다시 켜지 못한 때와 그 안내
        self._launcher: ThreadPoolExecutor | None = None
        self._vectors: dict[str, object] = {}    # 최근에 쓴 검색어의 벡터(오래 쓰지 않은 것이 앞): 같은 말로 다시 찾을 때 엔진을 쓰지 않는다
        self._woke.connect(self._awake)
        self.store: IndexStore | None = None
        self.searcher: Searcher | None = None
        self._stop = threading.Event()
        self.roots = roots  # None은 기존 서비스 API(범위 제한 없음), 앱은 빈 목록도 명시해 아무 폴더도 검색하지 않는다
        self.exclusions = exclusions or []
        self.allowed_files: set[int] | None = None
        self.refresh_ms: list[float] = []   # 색인 중 다시 읽는 데 걸린 시간 (측정용)
        self.extra_files: set[str] = set()  # '내용 분석'으로 하나씩 고른 파일
        self.sealed = False                 # 저장된 내용을 모두 지우는 중: 색인을 열지 않는다

    @Slot()
    def measure(self) -> None:
        """이 PC의 빠르기를 잰다 (pace.probe). 엔진이 없으면 None. 쉬고 있으면 켜서 잰다."""
        if self.resting:
            self._pace_wanted = True
            self._wake()
        self._pace_wanted = self._pace_wanted and self._waking
        if self._pace_wanted:
            return
        seconds = None
        try:
            if self.embedder is not None and not self.resting and not self._engine_down and not self._stop.is_set():
                seconds = pace.probe(self.embedder)
        except Exception:  # noqa: BLE001 - 걸리는 시간을 미리 알리지 못할 뿐이다
            log.warning("the pace could not be measured", exc_info=True)
        self.paced.emit(seconds)

    @Slot()
    def start(self) -> None:
        try:
            if not self._launch():
                self.shutdown()
                return
            self._open()
        except Exception as error:  # noqa: BLE001
            self.shutdown()
            if self._stop.is_set():
                return
            log.exception("search engine start failed")
            self.failed.emit(-1, friendly(error))
            return

    def _launch(self) -> bool:
        """검색 엔진을 띄운다. 실패하면 쉬었다가 MAX_LAUNCHES번까지 다시 해 보고, 그래도 안 되면 마지막 오류를 낸다.
        앱이 끝나는 중이면 띄우지 않고 False."""
        while not self._stop.is_set():
            if self._launches >= MAX_LAUNCHES:
                raise EngineGaveUp("search engine launch limit reached")
            self._launches += 1
            try:
                self.embedder = engine.launch(False, self._stop.is_set, self.config)
            except FileNotFoundError:
                raise                    # 엔진·모델 파일이 없다: 다시 띄워도 같다
            except Exception:  # noqa: BLE001
                if self._stop.is_set():
                    return False
                if self._launches >= MAX_LAUNCHES:
                    raise
                log.warning("search engine launch %d of %d failed", self._launches, MAX_LAUNCHES, exc_info=True)
                self.failed.emit(-1, "내용으로 찾는 기능을 켜지 못해 다시 시도하는 중입니다.")
                self._stop.wait(LAUNCH_WAIT[self._launches - 1])
                continue
            self._engine_down = False
            if self._stop.is_set():      # request_stop이 이 엔진을 보기 전에 지나갔을 수 있다
                self.embedder.close()
                return False
            return True
        return False

    @Slot()
    def rest(self) -> None:
        """앱이 이따금 부른다. 한동안 쓰지 않은 엔진을 꺼서 메모리와 그래픽 메모리를 돌려준다. 색인 연결과 검색기는 그대로 둔다.
        이 스레드의 차례로 오므로, 먼저 온 검색은 끝난 뒤이고 나중에 온 검색은 꺼진 것을 안다: 끈 엔진에 보내는 일이 없다. 차례를 기다리는 사이
        분석을 시작했을 수 있어 끄기 직전에 다시 묻는다(busy)."""
        if self.resting or self.embedder is None or self._engine_down or self._stop.is_set() \
                or time.monotonic() - self.used_at < REST_SECONDS or self.busy():
            return
        process = getattr(self.embedder, "process", None)
        gone = getattr(self.embedder, "closed", False) or process is not None and process.poll() is not None
        self.embedder.close()
        if gone:                         # 스스로 죽은 것은 쉬는 것이 아니다: 되풀이해서 죽는지 계속 센다
            self._engine_down = True
            log.warning("the search engine was found dead")
            return
        self.resting, self._launches, self._no_wake = True, 0, None       # 일부러 끈 것은 실패로 세지 않는다
        log.info("search engine closed: not used for a while")

    @Slot()
    def wake(self) -> None:
        """검색 창을 열었다: 곧 찾을 것이므로 미리 켠다."""
        self.used_at = time.monotonic()
        self._wake()

    def _wake(self) -> None:
        if not self.resting or self._waking or self._stop.is_set() or self._why_not():
            return
        self._waking = True
        self._launcher = self._launcher or ThreadPoolExecutor(1, thread_name_prefix="wake")
        self._launcher.submit(self._launch_aside)

    def _launch_aside(self) -> None:
        """켜는 몇 초 동안에도 이 서비스가 글자 그대로 찾은 것을 보낼 수 있게 옆 스레드에서 켠다."""
        error = None
        try:
            self._launch()
        except Exception as problem:  # noqa: BLE001
            error = problem
        self._woke.emit(error)

    @Slot(object)
    def _awake(self, error: Exception | None) -> None:
        self._waking = False
        waiting, self._waiting = self._waiting, None
        if self._stop.is_set() or self.embedder is None:
            return
        wanted = waiting is not None and waiting[0] >= self.latest      # 그 사이 말을 지우거나 바꿨으면 버린다
        if error is None:
            self.resting, self._no_wake = False, None
            if self._pace_wanted:
                self.measure()
            if wanted:
                self.search(*waiting)        # 이 답이 켜지 못했다는 안내도 거둔다
            else:
                self.awake.emit()
            return
        log.error("the search engine did not start again", exc_info=error)
        self._launches, self._no_wake = 0, (time.monotonic(), friendly(error))     # 잠시 뒤의 찾기부터 다시 켜 본다
        if self._pace_wanted:
            self.measure()
        if wanted:                           # 버린 검색의 실패는 알리지 않는다: 다음 찾기가 제 답으로 알린다
            self.failed.emit(waiting[0], self._why_not())

    def _asleep(self, asked: bool, *words: str) -> bool:
        """이 말들의 벡터를 아직 모르는데 엔진이 꺼져 있다. 끊긴 엔진은 사용자가 시킨 검색만 다시 띄운다."""
        return (self.resting or self._engine_down and not asked) and any(prompt not in self._vectors for prompt in words)

    def _why_not(self) -> str:
        """조금 전에 켜지 못했으면 그 안내. 언제부터 다시 해 보는지도 알린다."""
        left = self._no_wake[0] + WAKE_AGAIN - time.monotonic() if self._no_wake else 0
        if left <= 0:
            return ""
        return f"{self._no_wake[1]} {'1분' if left > WAKE_AGAIN - 5 else f'{math.ceil(left)}초'} 뒤부터 다시 찾거나 창을 열면 켜 봅니다."

    def _meanwhile(self, asked: bool, find: Callable[[], list], request: int, text: str, *rest) -> None:
        """엔진이 꺼져 있다. 켜기 시작하고, 그동안 `find`(뜻 없이 글자로만 찾기)의 결과를 보낸다. 색인이 바뀌어 저절로 다시 찾는 것은
        엔진을 깨우지 않는다: 그래픽 메모리가 모자란 동안 파일이 바뀔 때마다 띄워 보게 된다."""
        if asked:
            self._wake()
        if self._waking:
            self._waiting = (request, text, *rest)
        try:
            self.early.emit(request, text, find())
        except Superseded:
            return
        except Exception:  # noqa: BLE001
            log.exception("search without the engine failed")       # 켜진 뒤의 검색이 오류를 알린다
        if not self._waking and not self._stop.is_set():
            why = self._no_wake[1] if self._no_wake else "내용으로 찾는 기능이 쉬고 있어 쓴 글자로만 찾았습니다."
            self.failed.emit(request, self._why_not() or f"{why} 다시 찾거나 창을 열면 켜 봅니다.")

    def _embed(self, request: int, prompt: str):
        """검색어 벡터. 더 최근 검색이 왔거나 앱이 끝나면 None."""
        found = self._embed_all(request, [prompt])
        return None if found is None else found[0]

    def _embed_all(self, request: int, wanted: list[str]) -> list | None:
        """검색어들의 벡터. 아직 모르는 것만 한 번에 만든다. 엔진이 끊겼으면 다시 띄워 한 번만 더 해 본다. 그 사이 더 최근 검색이 왔거나 앱이
        끝나면 None."""
        for last_try in (False, True):
            for prompt in wanted:
                if prompt in self._vectors:
                    self._vectors[prompt] = self._vectors.pop(prompt)        # 자주 쓰는 말을 먼저 버리지 않는다
            unknown = [prompt for prompt in wanted if prompt not in self._vectors]
            if not unknown:
                return [self._vectors[prompt] for prompt in wanted]
            if request < self.latest or self._engine_down and not self._launch():
                return None
            if request < self.latest:
                return None
            try:
                made = self.embedder.embed_texts(unknown)
            except requests.RequestException:
                self.embedder.close()    # 응답하지 않을 뿐 살아 있을 수도 있다. 색인 연결과 검색기는 그대로 둔다
                self._engine_down = True
                if self._stop.is_set():
                    return None
                if last_try:
                    raise
                log.warning("search engine connection lost; launching it again", exc_info=True)
                continue
            finally:
                self._forget_doubted()
            self._launches = 0
            self._vectors.update(zip(unknown, made))
            if any(prompt not in self._vectors for prompt in wanted):
                return self._embed_all(request, wanted)      # 엔진이 다른 말에도 똑같은 벡터를 냈다: 알던 것도 버렸으므로 다시 만든다
            found = [self._vectors[prompt] for prompt in wanted]
            while len(self._vectors) > VECTORS:
                del self._vectors[next(iter(self._vectors))]
            return None if request < self.latest else found
        return None

    def _forget_doubted(self) -> None:
        """엔진이 다른 말에도 똑같은 벡터를 냈다: 전에 받아 둔 검색어와 예시의 벡터도 믿을 수 없다."""
        if engine.doubts(self.embedder):
            self._vectors.clear()
            self._example_vectors.clear()

    def _checked(self, path: Path, key: str, components=None) -> IndexStore | None:
        """색인을 열되, 이 프로그램의 벡터와 섞을 수 없으면(엔진이 다름 등) 닫고 안내만 남긴다. 색인은 바꾸지 않는다."""
        store = IndexStore(path)
        try:
            problem = version_problem(store, components)
        except Exception:
            store.close()                # 열린 채 두면 깨진 색인을 지울 수 없다
            raise
        if problem is None:
            self.incompatible.pop(key, None)
            return store
        store.close()
        log.warning("index %s not usable for search: %s", path.name, problem)
        self.incompatible[key] = friendly(IncompatibleIndex(f"{problem}; the index at {path.name} was left unchanged"))
        return None

    def _open(self, announce: bool = True) -> None:
        if self.sealed:
            return
        if self.searcher is None and self.db.exists():
            self.store = self._checked(self.db, "main")
            self.searcher = Searcher(self.store) if self.store else None
        if self.code_searcher is None and self.code_db.exists():
            self.code_store = self._checked(self.code_db, "code", CODE_COMPONENTS)
            self.code_searcher = Searcher(self.code_store, code=True) if self.code_store else None
        self._scope_files()
        if announce:
            self.ready.emit(self._status())

    def _status(self) -> str:
        code = ""
        if self.code_searcher is not None:
            count = sum(state == "done" and (self.allowed_code is None or file in self.allowed_code)
                        for file, state in self.code_store.db.execute("SELECT id, state FROM files"))
            code = f" · 코드 파일 {count}개 ('code:'로 찾기)"
        if "main" in self.incompatible or "code" in self.incompatible:
            return " ".join(self.incompatible.values())
        if self.searcher is None and code:
            return code.removeprefix(" · ") + " · 다른 파일은 아직 읽지 않았습니다"
        if self.searcher is None:
            return "아직 읽은 파일이 없습니다."
        files = sum(state == "done" and (self.allowed_files is None or file in self.allowed_files)
                    for file, state in self.store.db.execute("SELECT id, state FROM files"))
        return f"찾을 수 있는 파일 {files}개" + code

    def _scope_files(self) -> None:
        if self.store:
            # '내용 분석'으로 하나씩 고른 파일은 고른 폴더 밖이어도 검색한다(그 파일만, 부모 폴더는 아님)
            self.allowed_files = None if self.roots is None else self._allowed(self.store, self.roots, self.extra_files)
        if self.code_store:
            self.allowed_code = None if self.code_roots is None else self._allowed(self.code_store, self.code_roots)

    def _allowed(self, store: IndexStore, roots, files=()) -> set[int]:
        allows = Chosen(roots, self.exclusions, files, known=places.load(store.db), ask=False).allows
        return {file for file, path in store.db.execute("SELECT id, path FROM files") if allows(path)}

    @Slot(list)
    def set_extra(self, files: list) -> None:
        self.extra_files = {pathkey.plain(os.path.abspath(f)) for f in files}
        self._scope_files()

    @Slot(list, list)
    def set_scope(self, roots: list, exclusions: list) -> None:
        self.roots, self.exclusions = list(roots), list(exclusions)
        self._scope_files()

    @Slot(list)
    def set_code_scope(self, code_roots: list) -> None:
        self.code_roots = list(code_roots)
        self._scope_files()

    @Slot()
    def reload(self) -> None:
        """색인이 바뀐 뒤 벡터를 다시 읽는다."""
        try:
            if self.searcher is None or (self.code_searcher is None and self.code_db.exists()):
                self._open()
            if self.embedder is not None:
                for searcher in (self.searcher, self.code_searcher):
                    if searcher is not None:
                        searcher.reload()
                self._open()
        except Exception as error:  # noqa: BLE001
            log.exception("search index reload failed")
            self.failed.emit(self.latest, friendly(error))           # 지금 화면의 결과가 옛 색인의 것이다

    @Slot()
    def refresh(self) -> None:
        """AI 색인이 도는 동안 주기적으로 부른다: 끝낸 파일부터 의미 검색에 나오게 벡터를 다시 읽는다. 이 연결은 색인 쓰기와
        다른 연결이라 커밋된 구간만 보인다(파일·긴 파일 단계마다 커밋). 화면의 검색을 다시 보내지 않고(ready 대신 refreshed)
        목록이 바뀌는 시간을 measure_names.py로 잰다."""
        if self.embedder is None or self._stop.is_set():
            return
        started = time.perf_counter()
        try:
            if self.searcher is None or (self.code_searcher is None and self.code_db.exists()):
                self._open(announce=False)
            else:
                for searcher in (self.searcher, self.code_searcher):
                    if searcher is not None:
                        searcher.reload()
                self._scope_files()
            self.refresh_ms.append((time.perf_counter() - started) * 1000)
            self.refreshed.emit(self._status())
        except Exception:  # noqa: BLE001
            log.exception("search index refresh failed")

    @Slot(int, str, object, object, bool, object)
    def search(self, request: int, text: str, kinds: set[str] | None = None, reading: when_what.Reading | None = None,
               asked: bool = True, find: keywords.Find | None = None) -> None:
        """`reading`: 검색어에서 알아들은 날짜와 종류. 남은 말로 그 범위 안에서 찾은 것(Hit.listed)을 앞에 더한다. 쓴 말 그대로 찾은 것은 늘
        전과 같다: 한 파일이 두 번 들 수 있고, 무엇을 어디에 보일지는 화면이 정한다(app.arranged).
        `asked`: 사용자가 찾았다. 아니면 색인이 바뀌어 창에 있는 말로 저절로 다시 찾는 것이다: 엔진을 쓴 것으로 세지도, 켜지도 않는다.
        `find`: 쉼표로 나눈 검색어를 찾는 법. 없으면 쓴 말 그대로 한 번 찾는다."""
        if request < self.latest or self.embedder is None or self._stop.is_set():
            return
        if asked:
            self.used_at = time.monotonic()          # 벡터를 이미 알아 엔진을 쓰지 않았어도: 다음에는 새 말을 찾을 것이다
        code = code_files.query_text(text)
        if code is not None:
            self._search_code(request, text, code, asked)
            return
        if self.searcher is None and "main" in self.incompatible:
            self.failed.emit(request, self.incompatible["main"])
            return
        if self.searcher is None:
            self.results.emit(request, text, [])
            return

        if self._asleep(asked, *self._prompts(text, reading, find)):
            self._meanwhile(asked, lambda: self._hits(text, kinds, reading, {}, find, over=lambda: request < self.latest or self._stop.is_set()), request, text, kinds, reading, True, find)
            return
        try:
            wanted = self._prompts(text, reading, find)
            vectors = self._embed_all(request, wanted) if find is not None else []      # 여러 키워드는 한 번에: 하나씩 만들면 그만큼 더 기다린다
            for prompt in wanted if find is None else ():
                if (vector := self._embed(request, prompt)) is None:
                    return
                vectors.append(vector)
            if vectors is not None:
                self.results.emit(request, text, self._hits(text, kinds, reading, dict(zip(wanted, vectors)), find, over=lambda: request < self.latest or self._stop.is_set()))
        except Superseded:
            return
        except Exception as error:  # noqa: BLE001
            log.exception("search failed")
            self.failed.emit(request, friendly(error))

    @staticmethod
    def _prompts(text: str, reading: when_what.Reading | None, find: keywords.Find | None) -> list[str]:
        """이 검색에 벡터가 드는 말."""
        if find is not None and not find.sentence:
            asked = [*find.plain, *find.words]
        else:
            asked = [find.sentence if find is not None else text, *([reading.rest] if reading is not None and reading.rest else [])]
        return list(dict.fromkeys(prompts.query(word) for word in asked))

    def _hits(self, text: str, kinds: set[str] | None, reading: when_what.Reading | None, vectors: dict, find: keywords.Find | None = None,
              limit: int = 30, over: Callable[[], bool] = lambda: False) -> list:
        """`vectors`: 프롬프트마다의 벡터 (_prompts). 비었으면 글자로만 찾는다. `over`: 여러 키워드를 찾는 사이 새 검색이 왔는가(searcher.Superseded)."""
        def look(words: tuple[str, ...], text: str, allowed: set[int] | None) -> list:
            if words:
                return self.searcher.search_each(words, [vectors[prompts.query(word)] for word in words] if vectors else None, kinds=kinds, limit=limit,
                                                 allowed_files=allowed, over=over)
            return self.searcher.search(text, vectors.get(prompts.query(text)), kinds=kinds, limit=limit, allowed_files=allowed)

        hits = look((), text, self.allowed_files) if find is None else look(find.plain, find.sentence, self.allowed_files)
        if reading is not None and reading.rest:
            hits = self._within(reading, lambda allowed: look(find.words if find is not None else (), reading.rest, allowed)) + hits
        return hits

    @Slot(int, str, object, object)
    def probe(self, number: int, text: str, kinds: set[str] | None = None, reading: when_what.Reading | None = None) -> None:
        """예시를 눌렀을 때 결과가 나오는지 search와 같은 길로 본다(examples.Examples). 사람이 찾기 시작했으면 답하지 않고 물러난다.
        알 수 없으면 없다고 답한다: 엔진을 여기서 다시 띄우지는 않는다. 쉬는 엔진도 깨우지 않는다(켜지면 App이 다시 확인하게 한다)."""
        def embed(prompt: str):
            if number != self.probing:
                return None
            if self.resting and prompt not in self._example_vectors:
                return None
            if prompt not in self._example_vectors:      # 글이 정해져 있어 한 번만 셈한다: 읽는 동안 다시 확인해도 엔진을 쓰지 않는다
                try:
                    vector = self.embedder.embed_texts([prompt])[0]
                finally:
                    self._forget_doubted()
                self._example_vectors[prompt] = vector
            return self._example_vectors[prompt] if number == self.probing else None

        if number != self.probing or self._stop.is_set():
            return
        found: list | None = []
        if self.embedder is not None and not self._engine_down and self.searcher is not None:
            try:
                wanted = self._prompts(text, reading, None)
                vectors = {prompt: embed(prompt) for prompt in wanted}
                found = None
                if all(vector is not None for vector in vectors.values()):
                    with giving_way(self.store.db, lambda: number != self.probing):
                        found = self._hits(text, kinds, reading, vectors, limit=1)
            except Exception:  # noqa: BLE001 - 예시를 보이지 않을 뿐이다
                if number == self.probing:
                    log.warning("an example could not be checked", exc_info=True)
        if (found is not None or self.resting) and number == self.probing:
            self.probed.emit(number, bool(found))

    def _within(self, reading: when_what.Reading, look: Callable[[set[int]], list]) -> list:
        """날짜와 종류에 맞는 파일 안에서 남은 말로 찾은 것(`look`에 그 파일들을 준다). 여기서 난 오류로 전처럼 찾은 것까지 잃지 않는다."""
        try:
            allowed = narrowing.files(self.store, reading, self.allowed_files, self.db.with_name("names.sqlite"))
            hits = look(allowed)
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode == sqlite3.SQLITE_INTERRUPT:      # 확인을 그만두었다 (probe)
                raise
            log.exception("narrowed search failed")
            return []
        except Superseded:
            raise
        except Exception:  # noqa: BLE001
            log.exception("narrowed search failed")
            return []
        for hit in hits:
            hit.listed = True
        return hits

    def _search_code(self, request: int, text: str, query: str, asked: bool) -> None:
        """코드 검색: 코드 색인만, 원본처럼 코드용 검색 프롬프트로 (종류 필터는 쓰지 않는다)."""
        if query and self.code_searcher is None and "code" in self.incompatible:
            self.failed.emit(request, self.incompatible["code"])
            return
        if not query or self.code_searcher is None:
            self.results.emit(request, text, [])
            return

        def find(vector) -> list:
            return self.code_searcher.search(query, vector, limit=30, allowed_files=self.allowed_code)

        if self._asleep(asked, prompts.code_query(query)):
            self._meanwhile(asked, lambda: find(None), request, text)
            return
        try:
            vector = self._embed(request, prompts.code_query(query))
            if vector is None:
                return
            self.results.emit(request, text, find(vector))
        except Exception as error:  # noqa: BLE001
            log.exception("code search failed")
            self.failed.emit(request, friendly(error))

    @Slot()
    def shutdown(self) -> None:
        if self._launcher is not None:       # 켜는 중이면 끝나기를 기다린다: 켜진 엔진을 남기지 않는다 (앱을 끄는 중이면 곧 그만둔다)
            self._launcher.shutdown(wait=True, cancel_futures=True)
            self._launcher = None
        self.resting = False
        if self.embedder:
            self.embedder.close()
            self.embedder = None
        self.let_go()

    @Slot()
    def let_go(self) -> None:
        """색인 연결과 읽어 둔 벡터, 찾은 말을 놓는다. 엔진은 그대로 둔다."""
        self._waiting = None             # 꺼 둔 엔진이 켜지기를 기다리던 말
        self._vectors.clear()
        for store in (self.store, self.code_store):
            if store:
                store.close()
        self.store = self.code_store = None
        self.searcher = self.code_searcher = None

    def request_stop(self) -> None:
        """화면 스레드에서 진행 중인 HTTP·엔진 시작을 취소한다. SQLite는 소유 스레드에서 닫는다."""
        self._stop.set()
        if self.embedder:
            self.embedder.close()


def _picture(image: QImage):
    """붙여 넣은 그림을 Pillow로. 투명도를 살려 옮긴 뒤 흰 바탕에 놓는다."""
    if image.isNull():
        raise captures.Unreadable("그림을 읽지 못했습니다. 손상되었거나 지원하지 않는 그림입니다.")
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return captures.checked(captures.clean(Image.frombuffer(
        "RGBA", (image.width(), image.height()), bytes(image.constBits()), "raw", "RGBA", image.bytesPerLine(), 1)))


def _small(image) -> QImage:
    """검색 창에 보일 작은 그림."""
    image = image.copy()
    image.thumbnail((192, 192))
    data = image.tobytes()               # QImage는 이 메모리를 빌려 쓴다: 복사할 때까지 붙들어 둔다
    return QImage(data, image.width, image.height, image.width * 3, QImage.Format.Format_RGB888).copy()


class CaptureService(QObject):
    """화면 캡처로 원본 찾기(captures.py). 몇 초 걸리는 일이라 글로 찾는 스레드와 따로 돈다.

    그림 분석 엔진은 캡처를 찾을 때만 띄우고 CAPTURE_ENGINE_MS 동안 쓰지 않으면 끈다. 캡처의 그림과 글자는 메모리에만 두고
    로그에 쓰지 않는다."""

    picture = Signal(int, object)              # 요청 번호, 검색 창에 보일 작은 그림(QImage)
    found = Signal(int, list, str, bool)       # 요청 번호, 지금까지의 결과(Hit), 지금 하는 일이나 끝난 뒤의 안내, 끝났는지
    failed = Signal(int, str)

    def __init__(self, db: Path, roots: list[str] | None = None, exclusions: list[str] | None = None,
                 embedder_factory=None):
        super().__init__()
        self.db = Path(db)
        self.roots, self.exclusions = roots, exclusions or []
        self.extra_files: set[str] = set()
        self.latest = 0                        # 화면의 마지막 요청 번호. 이보다 앞선 찾기는 도중에 그만둔다
        self.busy = False
        self._factory = embedder_factory or (lambda should_stop: engine.launch(should_stop=should_stop))
        self._engine: engine.Embedder | None = None
        self._worker = ThreadPoolExecutor(1)   # 엔진은 이 스레드에서만 켜고 쓴다: 켜지는 동안 캡처의 글자를 읽고 글자로 찾는다
        self._stop = threading.Event()
        self._idle: QTimer | None = None

    @Slot(int, object, object)
    def find(self, request: int, source: object, kinds: set[str] | None = None) -> None:
        """`source`: 붙여 넣은 그림(QImage)이나 그림 파일의 경로."""
        def over() -> bool:
            return request < self.latest or self._stop.is_set()

        if over():
            return
        self.busy = True
        if self._idle is not None:
            self._idle.stop()
        try:
            self._find(request, source, kinds, over)
        except captures.Stopped:
            pass
        except captures.Unreadable as problem:
            if not over():
                self.failed.emit(request, str(problem))
        except Exception as error:  # noqa: BLE001
            log.error("capture search failed", exc_info=True)
            if not over():
                self.failed.emit(request, friendly(error))
        finally:
            self.busy = False
            if self._engine is not None and not self._stop.is_set():
                if self._idle is None:
                    self._idle = QTimer(self)
                    self._idle.setSingleShot(True)
                    self._idle.setInterval(CAPTURE_ENGINE_MS)
                    self._idle.timeout.connect(self._close_engine)
                self._idle.start()

    def _find(self, request: int, source: object, kinds: set[str] | None, over) -> None:
        image = _picture(source) if isinstance(source, QImage) else captures.open_picture(source)
        self.picture.emit(request, _small(image))
        if not self.db.exists():
            self.found.emit(request, [], "", True)
            return
        with IndexStore(self.db) as store:
            if problem := version_problem(store):
                raise captures.Unreadable(friendly(IncompatibleIndex(f"{problem}; index.sqlite")))
            lacking = []
            analysing = self._worker.submit(self._vector, image, over)

            def vector():
                """엔진이 없거나 켜지지 않으면 글자로만 찾는다."""
                try:
                    while not analysing.done():
                        if over():
                            raise captures.Stopped
                        wait([analysing], 0.05)
                    return analysing.result()
                except captures.Stopped:
                    raise
                except FileNotFoundError:
                    lacking.append("그림을 읽는 데 쓰는 파일이 없어 캡처의 글자가 든 PDF와 스크린샷만 찾았습니다. NoseOut을 다시 설치하거나, 받은 ZIP을 새 폴더에 모두 풀어 주세요.")
                except Exception:  # noqa: BLE001
                    if over():
                        raise captures.Stopped from None
                    log.warning("capture: image engine failed", exc_info=True)
                    lacking.append("그림을 읽지 못해 캡처의 글자가 든 PDF와 스크린샷만 찾았습니다.")
                return None

            allowed = (lambda path: True) if self.roots is None else \
                Chosen(self.roots, self.exclusions, self.extra_files, known=places.load(store.db), ask=False).allows
            finder = captures.Finder(store, image, lambda: ocr.text_or_nothing(captures.png(image)), vector, allowed, kinds, over)
            hits: list = []
            for doing, hits in finder.find():
                if over():
                    raise captures.Stopped
                if doing:
                    self.found.emit(request, hits, doing, False)
        if finder.skipped_videos:
            lacking.append(captures.BUSY_FFMPEG if parts.busy(parts.PARTS["ffmpeg"]) else captures.NO_FFMPEG)
        self.found.emit(request, hits, " ".join(lacking), True)

    def _vector(self, image, over):
        png = captures.png(image)
        for last_try in (False, True):
            if over():
                raise captures.Stopped
            if self._engine is None:
                self._engine = self._factory(self._stop.is_set)
                self._engine.cancelled = self._stop.is_set      # 켜지는 사이 앱을 끄기 시작했으면 보내지 않는다
            try:
                return self._engine.embed_image(png, captures.BUDGET)
            except requests.RequestException:
                self._drop_engine()
                png.seek(0)
                if last_try or self._stop.is_set():
                    raise

    @Slot()
    def _close_engine(self) -> None:
        self._worker.submit(self._drop_engine)

    def _drop_engine(self) -> None:
        if self._engine is not None:
            self._engine.close()
            self._engine = None

    @Slot(list, list)
    def set_scope(self, roots: list, exclusions: list) -> None:
        self.roots, self.exclusions = list(roots), list(exclusions)

    @Slot(list)
    def set_extra(self, files: list) -> None:
        self.extra_files = {pathkey.plain(os.path.abspath(f)) for f in files}

    @Slot()
    def shutdown(self) -> None:
        if self._idle is not None:
            self._idle.stop()
        self._worker.shutdown(wait=True, cancel_futures=True)
        self._drop_engine()

    def request_stop(self) -> None:
        """화면 스레드에서: 진행 중인 찾기와 엔진 시작을 그만두게 한다."""
        self._stop.set()
        running = self._engine
        if running is not None:
            running.close()


class NameService(QObject):
    """이름 목록(names.sqlite)을 자기 스레드에서 등록·갱신한다. 엔진을 쓰지 않으므로 엔진 시작·실패·버전 불일치·AI 색인 진행과
    무관하다. 폴더를 고르면 바로 등록하고, 앱 시작·'색인 시작' 때 전체를 다시 맞추고, 감시 이벤트는 AI 갱신을 기다리지 않고
    반영한다(색인 스레드와 따로 돈다)."""

    progress = Signal(int, str)   # 지금까지 새로 등록한 수, 걷는 폴더 (0.25초에 한 번까지)
    changed = Signal()            # 커밋했다: 검색 창이 이름 결과를 새로 고친다
    paused_changed = Signal(bool)
    finished = Signal(dict)
    failed = Signal(str)
    method_state = Signal(dict)   # 이름 목록 방식(자동·빠른 NTFS·폴더 순회)과 볼륨별 상태 (설정 화면, 감시)
    dating = Signal(bool)         # 파일의 날짜를 채우는 중인가 (그동안 날짜로 찾은 결과는 일부다)
    respelled = Signal(list)      # 이름의 대소문자만 바뀐 고른 폴더들 (지금의 표기)
    _more = Signal()
    stage = Signal(str)           # "checking"(저장된 목록으로 검색하며 변경 확인) | "registering"
    short = Signal(bool)          # 디스크가 모자라 지운 이름의 조각을 정리하지 못하고 있는가

    def __init__(self, db: Path, volume_factory=None, volume_of=None, helper=None):
        super().__init__()
        self.db = Path(db)
        self.index: names.NameIndex | None = None
        self.method = "auto"
        self.ntfs: ntfs.NtfsNames | None = None
        # 시험에서 가짜 볼륨·도우미로 바꾼다. 기본은 실제 API(일반 권한)와 UAC 도우미.
        self._volume_factory = volume_factory or ntfs.Volume
        self._volume_of = volume_of or ntfs.volume_of
        self._helper = helper if helper is not None else ntfs.Helper()
        self.roots: list[str] = []
        self.exclusions: list[str] = []
        self.code_roots: list[str] = []
        self.name_roots: list[str] = []     # 이름만 검색하는 범위(드라이브 전체 등)
        self.holding = False                # 설정 창에서 뺀 것이 있다: 그것을 되돌릴 수 있어 그 이름을 지우지 않는다 (names.NameIndex.set_scope)
        self._stop = threading.Event()      # 앱 종료
        self._cancel = threading.Event()    # 지금 전체 걷기만 중지 (다음 scan에서 처음부터 다시 맞춘다)
        self._replaced = False              # 좁아진 범위로 곧 다시 맞춘다(replace): 그때까지 아무것도 모으지 않고, 걷기가 멈춘 것도 알리지 않는다
        self._control = threading.Condition()
        self._pause = False
        self.paused = False
        self._progress_at = 0.0
        self._stage = ""
        self.busy = False
        self._undated: list[str] = []       # 날짜를 채울 폴더
        self.sealed = False                 # 저장된 내용을 모두 지우는 중: 목록을 열지 않는다
        self._rest: QTimer | None = None    # 지운 이름의 흔적을 정리할 때
        self._hold = 0.0                    # 디스크가 모자랐다: 이때(time.monotonic) 전에는 다시 쓰지 않는다
        self._first = True                  # 앱을 켠 뒤 아직 정리를 확인하지 않았다
        self._again: QTimer | None = None   # 끊긴 드라이브가 돌아왔는지 다시 볼 때
        self._wiping = None                 # 지금 다시 쓰는 연결
        self._more.connect(self._fill_dates, Qt.ConnectionType.QueuedConnection)

    def request_pause(self) -> None:
        with self._control:
            self._pause = True

    def resume(self) -> None:
        with self._control:
            self._pause = False
            self._control.notify_all()

    def request_cancel(self) -> None:
        """화면에서 부른다: 지금 걷기를 폴더 경계에서 멈춘다. 이미 등록한 이름은 남는다(커밋 단위)."""
        self._cancel.set()
        self.resume()

    def replace(self) -> None:
        """화면에서 부른다: 걷는 곳이 범위에서 빠졌다. 지금 걷기를 멈추고, 이어서 오는 scan_with가 새 범위로 맞춘다. 그때까지는 먼저 온 확인도 하지
        않는다: 뺀 뒤에 생긴 이름이 옛 범위로 들어온다. 잠시 멈춘 것은 멈춘 채로 둔다."""
        self._replaced = True
        if self.busy:
            self._cancel.set()
            with self._control:
                self._control.notify_all()

    def _over(self) -> bool:
        """끄는 중이거나, 모두 지우는 중이거나, 좁아진 범위로 곧 다시 맞춘다."""
        return self._stop.is_set() or self.sealed or self._replaced

    def _scan_again(self) -> None:
        """마지막에 받은 범위와 방법 그대로 다시 맞춘다."""
        self.scan_with(self.roots, self.exclusions, self.code_roots, self.name_roots, {"method": self.method, "hold": self.holding})

    def _should_stop(self) -> bool:
        """폴더 경계마다 불린다. 일시정지면 여기서 기다린다(걸은 자리를 잃지 않는다). 기다리는 동안 이름 검색은 다른
        스레드라 계속된다."""
        with self._control:
            if self._pause and not (self._stop.is_set() or self._cancel.is_set()):
                self.paused = True
                self.paused_changed.emit(True)
                while self._pause and not (self._stop.is_set() or self._cancel.is_set()):
                    self._control.wait(0.5)
                self.paused = False
                self.paused_changed.emit(False)
        return self._stop.is_set() or self._cancel.is_set() or self.sealed

    def _progress(self, added: int, folder: str) -> None:
        if self._stage != "registering":
            self._stage = "registering"
            self.stage.emit("registering")
        now = time.perf_counter()
        if now - self._progress_at >= 0.25:
            self._progress_at = now
            self.progress.emit(added, folder)

    def _open(self) -> names.NameIndex:
        if self.index is None:
            self.index = names.NameIndex(self.db)
            self.index.on_commit = self.changed.emit
        return self.index

    def request_stop(self) -> None:
        self._stop.set()
        _interrupt(self._wiping)
        with self._control:
            self._control.notify_all()

    def seal(self) -> None:
        """화면 스레드에서: 저장된 내용을 모두 지우려 한다. 하던 일을 멈추고 더 시작하지 않는다."""
        self.sealed = True
        self.request_cancel()
        _interrupt(self._wiping)

    def _settle(self) -> None:
        """조금 뒤에 지운 이름의 흔적을 정리한다."""
        if self._rest is None:
            self._rest = QTimer(self)
            self._rest.setSingleShot(True)
            self._rest.timeout.connect(self.tidy)
        if not self._rest.isActive() or self._rest.remainingTime() > REST_MS:
            self._rest.start(REST_MS)

    @Slot()
    def tidy(self) -> None:
        """지운 이름이 파일에 남지 않게 한다(erase.py). 다시 쓰는 동안에도 이름 찾기는 된다(다른 연결)."""
        if self.index is None or self._stop.is_set() or self.sealed:
            return
        if self._undated:
            self._settle()
            return
        db = self.index.db
        self.busy = True
        try:
            db.commit()
            problem = "" if erase.empty_log(db) else "busy"
            wait, held = erase.due(db, self._first), self._hold - time.monotonic()
            if wait == 0 and held > 0:
                problem, wait = "space", held
            elif wait == 0:
                self._wiping = db
                problem, wait = erase.wipe(db, self.db, lambda: self._stop.is_set() or self.sealed), None
                self._hold = time.monotonic() + RETRY_MS / 1000 if problem == "space" else 0.0
            if problem:
                log.info("the name list was not rewritten now: %s", problem)
                wait = wait or (RETRY_MS / 1000 if problem == "space" else 60.0)
            self.short.emit(problem == "space")
            self._first = self._first and wait is not None
            if wait is not None:
                self._settle()
                self._rest.start(int(max(wait * 1000, REST_MS)))
        except Exception:  # noqa: BLE001 - 목록은 그대로다. 다음에 다시 한다
            log.exception("rewriting the name list failed")
            self._rest.start(RETRY_MS) if self._rest is not None else self._settle()
        finally:
            self.busy = False
            self._wiping = None

    def _watch_lost(self) -> None:
        """어디를 가리키는지 알 수 없는 드라이브가 있으면 나중에 다시 본다."""
        if self._again is None:
            self._again = QTimer(self)
            self._again.setSingleShot(True)
            self._again.timeout.connect(self._look_again)
        if self.index is not None and self.index.unsure:
            if not self._again.isActive():          # 다른 폴더가 바뀔 때마다 미루면 영영 다시 보지 않는다
                self._again.start(RETRY_MS)
        else:
            self._again.stop()

    @Slot()
    def _look_again(self) -> None:
        if self.index is None or self._over():
            return
        try:
            back = self.index.look_again()
        except Exception:  # noqa: BLE001 - 목록은 그대로다. 다음에 다시 본다
            log.exception("looking for an unplugged drive failed")
            self.index.db.rollback()
            back = False
        if back:
            self._scan_again()
        else:
            self._watch_lost()

    def _run(self, work) -> None:
        if self._stop.is_set() or self.sealed:
            return
        self.busy = True
        try:
            report = work(self._open())
            if self._replaced and report.stopped:
                return
            self.finished.emit({"added": report.added, "changed": report.changed, "removed": report.removed,
                                "unavailable": list(report.unavailable), "swapped": list(report.swapped), "trouble": report.trouble,
                                "seconds": report.seconds, "stopped": report.stopped, **self._open().counts()})
        except Exception as error:  # noqa: BLE001
            log.exception("name list update failed")
            self.failed.emit("파일 이름 목록을 새로 맞추지 못했습니다. 자세한 내용은 설정 폴더의 app.log에 남겼습니다."
                             if not isinstance(error, (OSError, ValueError)) else friendly(error))
            if self.index is not None and self.index.db is not None and self.index.db.in_transaction:
                self.index.db.rollback()
        finally:
            self.busy = False
            self._settle()
            self._watch_lost()

    @Slot(list, list, list, list)
    def scan(self, roots: list, exclusions: list, code_roots: list, name_roots: list) -> None:
        self.scan_with(roots, exclusions, code_roots, name_roots, {})

    @Slot(list, list, list, list, object)
    def scan_with(self, roots: list, exclusions: list, code_roots: list, name_roots: list, options: dict) -> None:
        """고른 범위 전체를 맞춘다(처음 등록, 앱 시작, 폴더·제외 목록 변경, '색인 시작', '다시 등록').
        options: method(auto|ntfs|walk), prompt(이번에 UAC를 띄워도 되는가: 사용자가 누른 등록만), force(저장 상태를 무시하고 다시 등록),
        hold(설정 창이 열려 있어 뺀 것을 되돌릴 수 있다: names.NameIndex.set_scope).
        - walk: 기존처럼 폴더 순회. 검색·코드 폴더를 먼저, 이름 범위(드라이브 등)를 나중에 걷는다.
        - auto·ntfs: USN을 쓸 수 있는 볼륨은 저장한 위치부터 따라잡기만 하고(저장된 목록으로 바로 검색), 처음이거나 기록을 잃은
          볼륨만 다시 등록한다(ntfs + prompt면 MFT, 아니면 폴더 순회). 나머지(네트워크 등)는 폴더 순회. 일시정지·중지할 수 있다."""
        self.roots, self.exclusions = list(roots), list(exclusions)
        self.code_roots, self.name_roots, self.holding = list(code_roots), list(name_roots), bool(options.get("hold"))
        self.method = options.get("method", self.method)
        self._replaced = False
        self._cancel.clear()

        def work(index: names.NameIndex):
            try:
                return self._sync_all(index, bool(options.get("prompt")), bool(options.get("force")))
            except Exception:
                self.dating.emit(False)          # 더 채우지 않는다
                raise

        self._run(work)

    def _walk(self, index: names.NameIndex, report, only: list[str] | None) -> None:
        index.scan(self.roots, self.exclusions, should_stop=self._should_stop, progress=self._progress,
                   code_roots=self.code_roots, name_roots=self.name_roots, only=only, report=report, hold=self.holding)

    def _sync_all(self, index: names.NameIndex, prompt: bool, force: bool):
        started = time.perf_counter()
        report = names.ScanReport()
        self._stage = "checking"
        self.stage.emit("checking")
        index.set_scope(self.roots, self.exclusions, self.code_roots, self.name_roots, self.holding)
        self.dating.emit(not index.counts()["files"] or bool(index.undated()))       # 아래에서 폴더를 걸으며 채우기도 한다
        if self.method == "walk":
            for state in index.volume_states():
                index.forget_volume(state["root"])   # 폴더 순회로 돌아감: 감시 핸들을 다시 연다
            self._close_ntfs()
            self._walk(index, report, None)
            statuses = {}
        else:
            engine = self._engine(index)
            result = engine.sync(self.method, report, allow_prompt=prompt, should_stop=self._should_stop,
                                 progress=self._progress, walk=lambda roots: self._walk(index, report, roots),
                                 force=force)
            if result.walk_roots and not report.stopped:
                self._walk(index, report, result.walk_roots)
            live = {pathkey.key(r) for r in index.outer}
            for state in index.volume_states():
                if not any(pathkey.key(r) in live for r in state["roots"]) or \
                        not any(scope.contains(state["root"], r) for r in index.roots):
                    index.forget_volume(state["root"])   # 이제 그 볼륨에 고른 범위가 없다
            if not report.stopped:
                index.reveal(report, self._should_stop, self._progress)
            statuses = engine.statuses
        if report.respelled:
            self.respelled.emit(report.respelled)
        report.trouble = index.counts()["trouble"]
        report.seconds = time.perf_counter() - started
        self._emit_method(index, statuses)
        self._undated = [] if report.stopped else index.undated()
        self.dating.emit(bool(self._undated))
        if self._undated:
            self._more.emit()
        return report

    @Slot()
    def _fill_dates(self) -> None:
        """날짜를 모르는 파일의 날짜를 채운다. 드라이브 전체면 오래 걸리므로 조금씩 나눠, 그 사이에 온 변경을 먼저 반영한다."""
        if self._over() or self.index is None or not self._undated:
            return
        until = time.perf_counter() + 0.5
        self.index.on_commit = None         # 이름은 그대로라 화면을 거듭 그리지 않는다. 다 채운 뒤 한 번 알린다
        try:
            while self._undated and time.perf_counter() < until and not self._over():
                folders, self._undated = self._undated[:50], self._undated[50:]
                self.index.fill_dates(folders)
        except Exception:  # noqa: BLE001
            log.exception("filling file dates failed")      # 이름 목록은 그대로 쓴다. 다음 실행에서 다시 채운다
            self._undated = []
        finally:
            self.index.on_commit = self.changed.emit
        if self._undated:
            self._more.emit()
        else:
            self.dating.emit(False)
            self.changed.emit()

    def _engine(self, index: names.NameIndex) -> ntfs.NtfsNames:
        if self.ntfs is None or self.ntfs.index is not index:
            self._close_ntfs()
            self.ntfs = ntfs.NtfsNames(index, self._volume_factory, self._volume_of, self._helper)
        return self.ntfs

    def _close_ntfs(self) -> None:
        if self.ntfs is not None:
            self.ntfs.close()
            self.ntfs = None

    def _emit_method(self, index: names.NameIndex, statuses: dict) -> None:
        states = index.volume_states()
        self.method_state.emit({
            "method": self.method,
            "usn_roots": ntfs.usn_roots(states),
            "volumes": {s["root"]: {"complete": s["complete"], "registered_by": s["registered_by"] or "",
                                    "detail": s["detail"] or ""} for s in states},
            "roots": {r: {"method": v.method, "detail": v.detail, "registered_by": v.registered_by,
                          "unresolved": v.unresolved, "outside": v.outside} for r, v in statuses.items()}})

    @Slot()
    def poll(self) -> None:
        """실행 중 반영(앱 타이머가 약 1초마다, 등록 중이 아닐 때). 변경 기록을 잃은 볼륨은 그 범위만 폴더 순회로 다시 등록한다
        (자동으로 UAC를 띄우지 않는다)."""
        if self.method == "walk" or self.index is None or self.busy or self._over():
            return
        engine = self._engine(self.index)
        report = names.ScanReport()
        try:
            lost = engine.poll(report, should_stop=self._over)
        except Exception:  # noqa: BLE001
            log.exception("USN poll failed")
            return
        if report.respelled:
            self.respelled.emit(report.respelled)
        if report.removed or report.changed:
            self._settle()
        if lost and not self._over():
            self._scan_again()

    @Slot(list, list)
    def apply(self, targets: list, rescans: list) -> None:
        """감시가 알려 준 변경만 맞춘다. 범위는 마지막 scan의 것."""
        if self._over():
            return
        if self.index is None:
            self._open().set_scope(self.roots, self.exclusions, self.code_roots, self.name_roots, self.holding)
        self._run(lambda index: index.apply(list(targets), list(rescans), should_stop=self._over))

    @Slot(list)
    def rewritten(self, paths: list) -> None:
        """감시가 알려 준, 내용만 바뀐 파일의 크기와 날짜를 다시 읽는다. 이름은 그대로라 화면에 알리지 않는다."""
        if self.index is None or self._stop.is_set() or self.sealed:
            return
        try:
            self.index.refresh_written([self.index.range.stored(path) for path in paths])
            self.index.db.commit()
        except Exception:  # noqa: BLE001
            log.exception("refreshing file dates failed")      # 다음 전체 확인에서 맞춘다
            self.index.db.rollback()

    @Slot()
    def shutdown(self) -> None:
        for timer in (self._rest, self._again):
            if timer is not None:
                timer.stop()
        self._undated = []
        self._close_ntfs()
        if self.index is not None:
            self.index.close()
            self.index = None


class NameSearchService(QObject):
    """이름 검색 전용 스레드: names.sqlite를 읽기만 하는 자기 연결로 찾는다. AI 검색 스레드(엔진 시작에 묶임)와 이름 등록
    스레드(쓰기)와 따로 돌아 서로를 기다리지 않는다(WAL)."""

    results = Signal(int, str, list)   # 요청 번호, 검색어, NameHit 목록
    probed = Signal(int, bool)         # 예시의 번호, 결과가 있는지 (probe)

    def __init__(self, db: Path, roots: list[str] | None = None, exclusions: list[str] | None = None):
        super().__init__()
        self.db = Path(db)
        self.index: names.NameIndex | None = None
        self.roots = list(roots or [])
        self.exclusions = list(exclusions or [])
        self._shaped = None                 # (무엇으로 헤아렸는가, 폴더들의 꼴)
        self.latest = 0
        self.probing = -1                # SearchService.probing과 같다

    @Slot(int, str, object, object, str)
    def search(self, request: int, text: str, kinds: set[str] | None = None, reading: when_what.Reading | None = None, words: str = "") -> None:
        """쓴 말이 그대로 이름에 든 것은 늘 전과 같다. `reading`이 있으면 그 날짜와 종류에 맞는 파일(NameHit.listed)을 뒤에 더한다.
        `words`가 있으면 `text` 대신 그 말로 찾는다: 쉼표를 썼어도 찾을 것이 하나뿐이면 쉼표 없이 쓴 것과 같다(keywords.Find.alone)."""
        if request >= self.latest:
            self.results.emit(request, text, self._hits(words or text, kinds, reading))

    @Slot(int, str, object, object)
    def probe(self, number: int, text: str, kinds: set[str] | None = None, reading: when_what.Reading | None = None) -> None:
        """예시를 눌렀을 때 결과가 나오는지 search와 같은 길로 본다 (SearchService.probe)."""
        if number != self.probing:
            return
        db = self.index.db if self.index is not None else None
        with giving_way(db, lambda: number != self.probing) if db is not None else nullcontext():
            found = bool(self._hits(text, kinds, reading, lambda: number != self.probing))
        if number == self.probing:
            self.probed.emit(number, found)

    def _hits(self, text: str, kinds: set[str] | None, reading: when_what.Reading | None, over=None) -> list:
        """`over`: 참이 되면 찾는 도중에도 그만둔다 (예시를 확인할 때)."""
        if code_files.query_text(text) is not None or not self.roots:
            return []                    # 코드 검색은 코드 색인만 본다
        try:
            if self.index is None:
                self.index = names.NameIndex(self.db, readonly=True)
            roots, exclusions = self._forms()
            hits = self.index.search(text, kinds=kinds, roots=roots, exclusions=exclusions)
        except Exception:  # noqa: BLE001
            if over is not None and over():
                return []
            # 이름 목록을 읽지 못해도 AI 검색은 계속된다. 다음 검색에서 다시 연다.
            log.exception("name search failed")
            self.shutdown()
            hits = []
        if reading is not None and self.index is not None:
            try:
                hits += narrowing.find_names(self.index, reading, kinds, roots, exclusions, self.db.with_name("index.sqlite"))
            except Exception:  # noqa: BLE001
                if over is None or not over():
                    log.exception("narrowed name search failed")
        return hits

    def _forms(self) -> tuple[list[str], list[str]]:
        """고른 폴더와 제외한 폴더를 이름 목록에 적힌 꼴로(places.Range). 목록에 적어 둔 것이 그대로면 다시 헤아리지 않는다."""
        known = places.load(self.index.db) if self.index.ready() else {}
        given = (self.roots, self.exclusions, known)
        if self._shaped is None or self._shaped[0] != given:
            here = Chosen(self.roots, self.exclusions, known=known, ask=False)
            self._shaped = given, (here.folder_forms, here.excluded_forms)
        return self._shaped[1]

    @Slot(list, list)
    def set_scope(self, roots: list, exclusions: list) -> None:
        self.roots, self.exclusions = list(roots), list(exclusions)

    @Slot()
    def shutdown(self) -> None:
        if self.index is not None:
            self.index.close()
            self.index = None


class IndexService(QObject):
    progress = Signal(int, int, str, str)   # 처리한 수, 전체, 경로, 결과
    status = Signal(str)
    finished = Signal(dict)                 # 요약
    failed = Signal(str)
    paused_changed = Signal(bool)
    standing = Signal(object)               # 작업 하나의 진행 (pace.Standing). 몇 번에 나눠 읽어도 되돌아가지 않는다
    planned = Signal(int)                   # 읽을 파일 목록을 정했다(남은 분석 수를 색인에서 셀 수 있다)
    heard = Signal(object)                  # 받아쓰기 진행 (transcripts.Progress)
    transcribed = Signal(object, str)       # 받아쓰기가 끝나거나 멈췄다: transcripts.Report 또는 None(할 일 없음), 오류 안내
    erased = Signal(dict)                   # 흔적 정리: removed(색인에서 지운 파일 수), next(다음에 할 때까지 초, 없으면 None), problem
    all_erased = Signal(object)             # 모두 지우기를 한 번 해 본 결과 (erase.Outcome)

    def __init__(self, db: Path, embedder_factory=None, code_db: Path | None = None, speech_factory=None):
        """speech_factory: 받아쓰기의 (소리 엔진, 글 엔진)을 띄우는 함수 둘. 테스트가 바꾼다."""
        super().__init__()
        self.db = Path(db)
        self.code_db = Path(code_db) if code_db else self.db.with_name("code.sqlite")
        self.code_roots: list[str] = []   # 코드 폴더 (코드 색인, 6단계)
        self.extra_files: list[str] = []  # '내용 분석'으로 하나씩 고른 파일 (이름 결과에서)
        self._stop = threading.Event()
        self._own_engine = embedder_factory is None
        self._factory = embedder_factory or (lambda: engine.launch(should_stop=self._stop.is_set, decide=True))
        self._embedder = None
        self.running = False
        self.paused = False
        self._pause = False
        self._control = threading.Condition()
        self.folders: list[str] | None = None      # 지금 고른 검색 폴더. App이 알려 주기 전에는 작업에 받은 것(_roots, _paths)을 쓴다
        self._roots: list[str] = []
        self._paths: list[str] = []
        self.exclusions: list[str] = []
        self.sealed = False                 # 저장된 내용을 모두 지우는 중: 색인을 열지 않는다
        self._abort = threading.Event()     # 앱을 끄는 중: 지금 파일도 끝내지 않고 더 보내지 않는다
        self._job = retries.Job()           # 지금 작업. 엔진을 띄운 횟수와 끊긴 파일을 색인기 여럿이 함께 센다
        self._engine_used = False          # 이번 자동 반영이 엔진을 썼는가
        self.pace: Callable[[], float | None] = lambda: None      # 이 PC의 빠르기 (pace.probe). App이 넣는다
        self._tally = pace.Tally()          # 지금 작업의 진행
        self._looked = 0.0                  # 살피는 중임을 마지막으로 알린 때 (_looking)
        self.note = ReadingNote()           # 지금 읽는 파일 (앱이 읽다가 죽으면 다음 색인이 그 파일을 맨 끝으로 미룬다)
        # 받아쓰기는 색인의 중지와 따로 멈춘다: 다른 작업에 자리를 내주는 것과 그만두는 것이 다르다
        self._speech_stop = threading.Event()
        self._speech_yield = threading.Event()
        self._transcriber: transcripts.Transcriber | None = None      # 지금 도는 받아쓰기
        self._narrowed = threading.Event()  # 고른 범위가 줄었다: 범위 밖의 파일을 색인에서 지운다
        self._settled: tuple | None = None  # 마지막으로 확정한 범위 (narrow)
        self._undoable = False              # 그 뒤에 범위가 달라졌고 사용자가 아직 되돌릴 수 있다 (hold)
        self._turn = 0                      # 확정하거나 풀 때마다 는다
        self._opened: list[IndexStore] = [] # 지금 작업이 열어 둔 색인
        self._flushed = 0.0                 # 마지막으로 -wal을 비운 때
        self._wiping = None                 # 지금 다시 쓰는 색인의 연결
        self._first = False                 # 앱을 켜고 아직 다 정리하지 못했다
        self._unsettled = False             # 범위 밖인지 아직 알 수 없거나 지우다 만 것이 있다: 다음에 다시 본다
        self._hold: dict[str, float] = {}   # 디스크가 모자랐던 색인: 이때(time.monotonic) 전에는 다시 쓰지 않는다
        self._look = threading.Event()      # 받아쓰는 중에 정리할 때가 되었다: 정말 할 일이 있는지 본다
        self._ranges: dict[tuple, tuple] = {}
        self._make_way = threading.Event()  # 사용자가 새 작업을 시작했다: 흔적 정리는 나중에 한다
        self._speech_factory = speech_factory or (
            lambda: speech.Recognizer(should_stop=self._speech_stop.is_set),
            lambda: engine.launch(False, self._speech_stop.is_set))

    def set_scope(self, folders: list, exclusions: list, code_roots: list, extra_files: list) -> None:
        """화면 스레드에서 부른다. 색인하는 중에도 바로 통한다: 그 사이 제외했거나 뺀 것은 다음 파일부터 읽지 않는다."""
        self.exclusions, self.folders = list(exclusions), list(folders)
        self.code_roots, self.extra_files = list(code_roots), list(extra_files)

    def hold(self) -> None:
        """화면 스레드에서, set_scope보다 먼저: 곧 바뀔 범위를 사용자가 아직 되돌릴 수 있다(설정 창이 열려 있다). narrow를 부를 때까지 뺀 것을 읽지
        않고 찾지도 않지만 지우지도 않는다."""
        self._undoable = True
        self._turn += 1

    def narrow(self) -> None:
        """화면 스레드에서, 저장된 설정으로 set_scope를 부른 뒤에: 지금 고른 범위를 확정하고, 그 밖의 파일을 색인에서 지우게 한다. 색인하는 중이면
        지금 파일이 끝난 뒤, 아니면 erase에서 한다. 설정을 읽지 못해 범위가 빈 동안에는 부르면 안 된다: 색인이 모두 지워진다."""
        self._settled = self._picks()
        self._undoable = False
        self._turn += 1
        self._narrowed.set()

    def owes_erasing(self) -> bool:
        """범위가 줄었는데 아직 그 밖의 파일을 지우지 않았는가. 화면 스레드에서도 부른다."""
        return self._narrowed.is_set()

    def _picks(self) -> tuple:
        """지금 고른 것: 폴더, 제외, 코드 폴더, 하나씩 고른 파일."""
        folders, files = (self._roots, self.extra_files + self._paths) if self.folders is None else (self.folders, self.extra_files)
        return list(folders), list(self.exclusions), list(self.code_roots), list(files)

    def _settled_turn(self) -> int | None:
        """Indexer의 `settled`."""
        return None if self._undoable else self._turn

    def make_way(self) -> None:
        """화면 스레드에서: 사용자가 시작한 작업을 큐에 넣는다. 흔적 정리를 그만두고 되돌린다. 작업이 끝난 뒤 다시 한다."""
        self._make_way.set()
        _interrupt(self._wiping)

    def look_for_leftovers(self) -> None:
        """화면 스레드에서, 받아쓰는 중에: 정리할 때가 되었다. 정말 정리할 것이 있을 때만 받아쓰기가 지금 조각 뒤에 물러난다."""
        self._look.set()

    def _speech_gives_way(self, store: IndexStore) -> bool:
        """받아쓰기의 조각 사이마다: 물러날까."""
        if self._speech_yield.is_set():
            return True
        if not self._look.is_set():
            return False
        self._look.clear()
        soonest = [] if store.empty_log() and erase.empty_log(store.db) else [60.0]
        work = self._narrowed.is_set() or self._unsettled
        for db in (self.db, self.code_db):
            if not work and db.exists():
                wait = self._due(store.db, db) if db == self.db else self._peek(db)
                work = wait == 0
                if wait is not None:
                    soonest.append(wait)
        if not work:
            self.erased.emit({"removed": 0, "next": min(soonest, default=None), "problem": "space" if self._held() else ""})
        return work

    def _held(self) -> bool:
        return any(until > time.monotonic() for until in self._hold.values())

    def _due(self, connection, db: Path) -> float | None:
        wait = erase.due(connection, self._first)
        return wait if wait is None else max(wait, self._hold.get(db.name, 0.0) - time.monotonic())

    def _peek(self, db: Path) -> float | None:
        try:
            with IndexStore(db) as store:
                return self._due(store.db, db) if store.db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION else None
        except sqlite3.Error:
            return None

    def _chosen(self, code: bool, store: IndexStore | None = None, settled: bool = False) -> Chosen:
        """지금 고른 범위(`settled`면 확정한 범위). 파일을 읽기 직전마다 묻는데, 폴더가 가리키는 곳은 30초에 한 번만 다시 본다(끊긴 드라이브에서는
        몇 초 걸린다)."""
        folders, exclusions, code_roots, files = self._settled if settled and self._settled else self._picks()
        given = (code_roots, exclusions, []) if code else (folders, exclusions, files)
        known = places.load(store.db) if store is not None else None
        before = self._ranges.get((code, settled))
        if before and before[0] == given and time.monotonic() < before[1] and known in (None, before[2].known):
            return before[2]
        here, started = Chosen(*given, known=known), time.monotonic()
        here.excluded_surely                # 여기서 폴더가 가리키는 곳을 본다
        now = time.monotonic()
        self._ranges[code, settled] = (given, now + max(30.0, 20 * (now - started)), here)
        return here

    def _indexer(self, store: IndexStore, code: bool = False) -> Indexer:
        return Indexer(store, self._engine, code=code, release=self._close_engine, note=self.note,
                       cancelled=self._abort.is_set, chosen=lambda: self._chosen(code, store), job=self._job,
                       settled=self._settled_turn, still=lambda path: self._still_chosen(code, path),
                       looking=self._looking, hold=lambda: self._pause or self._narrowed.is_set())

    def _still_chosen(self, code: bool, path: str) -> bool:
        """사진을 미리 읽는 스레드에서: 지금도 고른 범위 안인가. 색인 연결은 색인 스레드만 쓸 수 있으므로, 그 스레드가 마지막으로 읽은 것(known)에
        지금 고른 것을 견준다. 그래서 그 사이 뺀 것도 안다."""
        before = self._ranges.get((code, False))
        if before is None:
            return False
        folders, exclusions, code_roots, files = self._picks()
        given = (code_roots, exclusions, []) if code else (folders, exclusions, files)
        here = before[2] if before[0] == given else Chosen(*given, known=before[2].known, ask=False)
        return here.allows(path)

    def _verdict(self, code: bool, store: IndexStore) -> Callable[[str], str]:
        """저장된 것을 어떻게 할까 (places.Range.verdict). 확정한 범위와 지금 범위 둘 다에서 빠진 것만 지운다: 확정한 뒤에 뺀 것은 아직 되돌릴
        수 있고, 뺐다가 그 사이에 다시 넣은 것은 남겨야 한다."""
        settled, now = self._chosen(code, store, settled=True), self._chosen(code, store)

        def verdict(path: str) -> str:
            say = settled.verdict(path)
            return now.verdict(path) if say == places.ERASE else say

        return verdict

    def _overlooked(self, code: bool, store: IndexStore) -> tuple[set[str], int]:
        """뺀 폴더나 파일이 다른 고른 폴더의 안에 있으면 그 폴더의 규칙으로 다시 본다: 건너뛰는 폴더(node_modules 등)의 안이라 그것을 고른 덕에만 읽은
        것은 이제 범위 밖이다. (지울 것(적힌 경로), 지금은 알 수 없어 남긴 수)"""
        here, turn, disk = self._chosen(code, store, settled=True), self._turn, spelling.Spelling()

        def saved(path: str) -> dict[str, int]:
            files = {under: row[0] for rows in (store.files_under(path), store.files_at(path)) for under, row in rows.items()}
            out = {}
            for under, file in files.items():
                if here.verdict(under) != places.KEEP or here.picked(under):
                    continue
                if (own := spelling.own(under, path, disk)) is None:
                    doubtful.add(under)
                elif own:                   # 대소문자만 다른 다른 파일이나 폴더의 것은 뺀 것이 아니다
                    out[under] = file
            return out

        doubtful: set[str] = set()
        left = [path for path in here.left_inside() if saved(path)]
        if not left:
            return set(), len(doubtful)
        if self._undoable:                  # 그 사이에 또 바뀌고 있다: 확정하면 그때 본다
            return set(), 1

        def watching(_found) -> None:
            if self._stop_erasing():
                raise Stopped

        found, covered = crawler.crawl_targets([here.place(f) for f in here.folders if not here.lost(f)], left,
                                               exclusions=here.excluded_surely, code=code, watching=watching)
        seen, unread = {}, places.Within(found.unreadable)
        for file in found.files:
            seen.setdefault(places.key(file.path), []).append(file.path)
        gone, unsure = set(), len(doubtful)
        for path in left:
            sure = any(scope.contains(top, path) for top in covered)
            for under, file in saved(path).items():
                k = places.key(under)
                if any(disk.apart(under, at) is not True for at in seen.get(k, ())):       # 대소문자만 다른 다른 파일이 보인 것이 아니다
                    continue
                if not sure or unread(k) or disk_changed(store, under, file):
                    unsure += 1
                else:
                    gone.add(under)
        return (gone, unsure) if turn == self._turn else (set(), 1)

    def request_stop(self) -> None:
        """화면 스레드에서 부른다: 지금 파일이 끝나면 멈춘다. ffmpeg가 도는 중이면 바로 끊고 그 파일은 다음에 다시 읽는다."""
        self._stop.set()
        with self._control:
            self._control.notify_all()

    def _stop_erasing(self) -> bool:
        return self._abort.is_set() or self._make_way.is_set()

    def _tend(self) -> None:
        """파일 사이마다: 지운 것이 -wal에 오래 남지 않게 하고, 그 사이 범위가 줄었으면 바로 지운다."""
        if any(store.erased for store in self._opened) and time.monotonic() - self._flushed > 2:
            self._flushed = time.monotonic()
            for store in self._opened:
                store.empty_log()
        if self._narrowed.is_set():
            self._make_way.clear()
            self._erase(now=True)

    def _erase(self, now: bool = False) -> None:
        """범위 밖의 파일을 지우고, 지운 것의 흔적을 정리한다. `now`: 색인하는 도중이다(방금 지운 것이 있을 때만 다시 쓴다)."""
        narrowed = self._narrowed.is_set() or self._unsettled and not now
        self._narrowed.clear()              # 지우는 사이 또 줄면 다시 온다
        unsettled = narrowed and self._stop_erasing()
        out = {"removed": 0, "problem": "", "moved": False}
        soonest = []
        for db, code in ((self.db, False), (self.code_db, True)):
            if not db.exists() or self._stop_erasing():
                continue
            try:
                wait, settled = self._erase_one(db, code, narrowed, now, out)
            except Exception:  # noqa: BLE001 - 한 색인이나 한 드라이브의 오류로 다른 것까지 잊지 않는다. 색인은 그대로다(SQLite가 되돌린다)
                log.exception("erasing leftovers in %s failed", db.name)
                wait, settled = RETRY_MS / 1000, not narrowed
            unsettled = unsettled or not settled
            if wait is not None:
                soonest.append(wait)
        if narrowed:
            self._unsettled = unsettled
            if unsettled:
                soonest.append(RETRY_MS / 1000)
        if self._narrowed.is_set():
            soonest.append(0.0)
        self._first = self._first and bool(soonest)
        if self._held():
            out["problem"] = "space"
        self.erased.emit({**out, "next": min(soonest, default=None)})

    def _erase_one(self, db: Path, code: bool, narrowed: bool, now: bool, out: dict) -> tuple[float | None, bool]:
        """색인 하나. (몇 초 뒤에 다시 볼까, 범위 밖의 것을 모두 판정하고 지웠는가)"""
        with IndexStore(db) as store:
            if store.db.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                return None, True
            store.ensure_erasing()
            gone, settled, turn = 0, True, self._turn
            if narrowed:
                try:
                    hidden, unsure = self._overlooked(code, store)
                except Stopped:
                    return 60.0, False
                verdict, here = self._verdict(code, store), self._chosen(code, store, settled=True)
                gone, later, done = erase.drop(
                    store, lambda path: places.ERASE if path in hidden else verdict(path), self._stop_erasing)
                out["removed"] += gone
                later += unsure
                settled = done and not later
                if later:
                    log.info("%d files in %s belong to a folder that cannot be reached; they are kept for now", later, db.name)
                # 되돌릴 수 있는 것과 아직 다 보지 못한 것이 있거나 그 사이 범위가 또 바뀌었으면, 적어 둔 것을 없애지 않는다
                whole = done and not unsure and not self._undoable and turn == self._turn
                if places.remember(store.db, here.memory(left=not whole), whole=whole):
                    store.commit()
                    out["moved"] = True
            waits = [] if erase.empty_log(store.db) else [60.0]
            wait = self._due(store.db, db)
            if wait == 0 and (gone or not now) and not self._stop_erasing():
                self._wiping = store.db
                try:
                    trouble = erase.wipe(store.db, db, self._stop_erasing)
                finally:
                    self._wiping = None
                if trouble:
                    log.info("%s was not rewritten now: %s", db.name, trouble)
                    out["problem"] = out["problem"] or trouble
                self._hold.pop(db.name, None)
                if trouble == "space":
                    self._hold[db.name] = time.monotonic() + RETRY_MS / 1000
                wait = {"": None, "busy": 60.0, "stopped": 60.0, "space": RETRY_MS / 1000}[trouble]
            return min([*waits, *([] if wait is None else [wait])], default=None), settled

    @Slot(bool)
    def erase(self, first: bool) -> None:
        """색인 작업이 없을 때 App이 부른다. `first`: 앱을 막 켰다."""
        if self.sealed:
            return
        self.running = True
        self._first = first or self._first
        self._make_way.clear()
        try:
            if first:
                try:
                    self._drop_note()
                except Exception:  # noqa: BLE001
                    log.exception("erasing the reading note failed")
            self._erase()
        finally:
            self.running = False

    def _drop_note(self) -> None:
        """앱이 읽다가 꺼진 파일의 쪽지(reading.py)에는 경로가 있다. 그 사이 범위에서 뺀 파일의 것이면 지운다."""
        if not self._narrowed.is_set():
            return
        for db, code in ((self.db, False), (self.code_db, True)):
            if db.exists():
                with IndexStore(db) as store:
                    verdict = self._verdict(code, store)
                    forget(db, lambda path: verdict(path) == places.ERASE)

    @Slot(object)
    def erase_everything(self, base: Path) -> None:
        """저장된 내용을 모두 지운다. 다른 스레드도 색인을 놓은 뒤라야 지워지므로 기다리며 되풀이한다."""
        self.running = True
        try:
            self._close_engine()
            self._opened.clear()
            outcome = erase.carry_out(base)
        except Exception:  # noqa: BLE001
            log.exception("erasing everything failed")
            outcome = erase.Outcome([erase.Left(erase.MARK, erase.BUSY)])
        finally:
            self.running = False
        self.all_erased.emit(outcome)

    def prepare(self) -> None:
        """큐에 넣기 전에 초기화한다: 시작 직후 누른 중지가 run에서 지워지면 안 된다."""
        self._stop.clear()
        self._abort.clear()
        with self._control:
            self._pause = False

    def prepare_transcripts(self) -> None:
        """transcribe를 큐에 넣기 전에 부른다(prepare와 같은 이유)."""
        self._speech_stop.clear()
        self._speech_yield.clear()

    def yield_transcripts(self) -> None:
        """받아쓰기가 지금 조각(30초 이하)까지만 넣고 색인 스레드를 비운다. 엔진도 끈다. 다음에 그 자리부터 잇는다."""
        self._speech_yield.set()

    def stop_transcripts(self) -> None:
        """받아쓰기를 바로 멈춘다. 하던 조각만 버린다. 문장 벡터를 기다리는 중이면 그 엔진을 끊는다."""
        self._speech_stop.set()
        transcriber = self._transcriber
        if transcriber is not None:
            transcriber.interrupt()

    def request_pause(self) -> None:
        with self._control:
            self._pause = True

    def resume(self) -> None:
        with self._control:
            self._pause = False
            self._control.notify_all()

    def _checkpoint(self) -> None:
        self._tend()
        with self._control:
            if self._pause and not self._stop.is_set():
                self.paused = True
                self.paused_changed.emit(True)
                since = time.monotonic()
                while self._pause and not self._stop.is_set():
                    self._control.wait(1.0)
                    if self._narrowed.is_set() and not self._stop.is_set():
                        self._control.release()       # 멈춰 있는 동안 범위를 줄여도 바로 지운다
                        try:
                            self._tend()
                        finally:
                            self._control.acquire()
                self._tally.skip(time.monotonic() - since)
                self.paused = False
                self.paused_changed.emit(False)

    def begin_quit(self) -> None:
        """앱을 끄기 시작하면 가장 먼저 부른다: 여기서부터 엔진에 새로 보내지 않는다(보내기 직전마다 _abort를 본다: Indexer._send, Embedder._ask).
        이미 보낸 것의 답은 받는다. 그것으로 파일을 다 읽었으면 적고, 아니면 되돌려 다음에 읽는다."""
        self._abort.set()
        _interrupt(self._wiping)
        self.request_stop()

    def abort_engine(self) -> None:
        """앱을 끄는데 이미 보낸 것의 답이 오래 오지 않는다: 엔진을 끊어 지금 파일을 되돌리고(rollback) 빨리 끝나게 한다."""
        self.begin_quit()
        closer = getattr(self._embedder, "close", None)
        if closer:
            closer()

    def _engine(self):
        """색인 엔진은 필요할 때만 띄운다. 자동 갱신 뒤 남겨 둔 엔진이 있으면 다시 쓴다(새로 띄우면 약 2초)."""
        self._engine_used = True
        if self._embedder is None:
            self.status.emit("읽을 준비를 하는 중…")
            since = time.monotonic()
            self._embedder = self._job.launch(self._factory)
            self._tally.skip(time.monotonic() - since)
        return self._embedder

    def _close_engine(self) -> None:
        closer = getattr(self._embedder, "close", None)
        if closer:
            closer()
        self._embedder = None

    @Slot()
    def tidy(self) -> None:
        """앱을 시작할 때 한 번: 지난번에 앱이 갑자기 꺼져 색인 옆에 남은 임시 폴더를 지우고, 대소문자만 다른 경로로 두 번 든 파일을
        정리한다(자동 반영이 꺼져 있어도). 파일은 다시 읽지 않는다."""
        sweep(self.db.parent)
        for db in (self.db, self.code_db):
            try:
                if db.exists():
                    with IndexStore(db) as store:
                        if version_problem(store, CODE_COMPONENTS if db == self.code_db else None) is None:
                            store.ensure_path_index()
            except (sqlite3.Error, OSError):       # 다음 색인이 다시 한다
                log.warning("could not tidy the index", exc_info=True)

    @Slot()
    def settle_device(self) -> None:
        """아직 정하지 않았거나 그래픽카드나 앱이 바뀌었으면 무엇으로 읽을지 정해 둔다. 처음이면 몇십 초 걸리기도 해서, 켤 때의 지우기보다 뒤에 한다."""
        if self._own_engine and engine.chooser is not None:
            engine.chooser.settle(self._stop.is_set)

    @Slot()
    def release_engine(self) -> None:
        """자동 갱신 뒤 한동안 변경이 없으면 색인 엔진(GPU 메모리)을 놓는다. 색인 스레드 큐로 받아 작업과 겹치지 않는다."""
        if not self.running:
            self._close_engine()

    @staticmethod
    def _summary(auto: bool = False) -> dict:
        return {"added": 0, "changed": 0, "removed": 0, "unchanged": 0, "done": 0, "failed": 0, "skipped": 0,
                "stopped": False, "errors": [], "results": {}, "auto": auto, "unavailable": [],
                "left": [], "engine_trouble": False,      # 마쳤는데도 다 읽지 못한 파일(retries.Left), 엔진이 되풀이해서 멈췄는가
                "engine": False}                          # 자동 반영이 색인 엔진을 썼는가 (watcher가 얼마나 더 켜 둘지 정한다)

    def _options(self) -> dict:
        return {"progress": self._progress, "should_stop": self._stop.is_set, "checkpoint": self._checkpoint}

    def _progress(self, _done: int, _total: int, path: str, result: str) -> None:
        """파일 하나를(긴 파일은 한 부분을) 읽었다. 색인기가 세는 수는 폴더와 차례마다 새로 시작하므로 쓰지 않는다."""
        now = self._tally.step(path, result)
        self.progress.emit(now.done, now.total, path, result)
        self.standing.emit(now)

    def _looking(self, number: int, total: int) -> None:
        """읽는 것이 아니라 전에 읽은 영상을 살피는 중이다: `total`개 가운데 `number`번째. 다 살폈으면 (0, 0)."""
        self._tally.look(number, total)
        if number in (0, 1, total) or time.monotonic() - self._looked >= 0.2:       # 살피는 것은 영상마다 0.1초쯤이기도 하다
            self._looked = time.monotonic()
            self.standing.emit(self._tally.now())

    def _count(self, *_args) -> None:
        """읽을 파일이 정해졌다. 부품이 없어 읽지 않을 영상과 녹음은 세지 않는다: 부품이 생기면 그때 다시 정한다."""
        plan = self._job.parts[-1][2].plan
        if any(file[1] in pace.MEDIA for file in plan) and not media.usable():
            plan = [file for file in plan if file[1] not in pace.MEDIA]
        self._tally.plan(plan)
        self.standing.emit(self._tally.now())

    @contextmanager
    def _work(self, summary: dict) -> Iterator[Callable[[bool], Indexer]]:
        """사용자가 보는 작업 하나. 색인기를 주는 함수(코드 색인인가)를 준다. 나갈 때, 읽다가 끊긴 파일을 두 색인에서 모아 한 번 더 읽고 결과를 모은다.
        그래서 두 색인을 끝까지 열어 둔다."""
        self._job = retries.Job(asked=not summary["auto"])
        self._tally = pace.Tally(self.pace())
        with ExitStack() as opened:
            def indexer(code: bool) -> Indexer:
                store = opened.enter_context(IndexStore(self.code_db if code else self.db))
                self._opened.append(store)
                return self._indexer(store, code)

            try:
                yield cache(indexer)
                read_last(self._job, **self._options())
            finally:
                for store in self._opened:
                    store.empty_log()
                self._opened.clear()
        for indexer, _, report in self._job.parts:
            for key in ("added", "changed", "removed", "unchanged"):
                summary[key] += getattr(report, key)
            summary["stopped"] = summary["stopped"] or report.stopped
            summary["results"].update(report.results)
            summary["left"] += report.left
            if indexer.code:
                summary["code_done"] = summary.get("code_done", 0) + sum(r.startswith("done") for r in report.results.values())
        for code, db in ((False, self.db), (True, self.code_db)):       # 이번 작업이 건드리지 않은 색인에 남은 파일도 센다: 색인 현황과 같은 수다
            if not summary["stopped"] and db.exists() and not any(indexer.code == code for indexer, *_ in self._job.parts):
                with IndexStore(db) as store:
                    summary["left"] += retries.left(store, self._chosen(code, store).allows)
        summary["engine_trouble"] = self._job.gave_up
        for path, result in summary["results"].items():
            state, _, why = result.partition(":")
            if state in ("done", "partial"):
                summary["done"] += 1
            elif state == "failed":
                summary["failed"] += 1
                summary["errors"].append(f"{Path(path).name}: {said(why.strip())}")
            elif state == "skipped":           # 그 밖은 읽지 못하고 남은 것이라 left에 있다
                summary["skipped"] += 1

    def _stopped_by_engine(self, error: BaseException) -> bool:
        return self._stop.is_set() and (isinstance(error, requests.RequestException)
                                        or str(error) == "llama-server startup stopped")

    @Slot(list)
    def run(self, folders: list) -> None:
        summary = self._summary()
        if self.sealed:
            self.finished.emit(dict(summary, stopped=True))
            return
        self.running = True
        self._roots = list(folders)
        try:
            code_roots = list(self.code_roots)
            for folder in list(folders) + code_roots:
                problem = check_folder(folder)
                if problem:
                    raise ValueError(root_problem(folder))
            self.status.emit("파일 목록을 살피는 중…")
            # 일반 색인 다음에 코드 색인 (코드 폴더가 있을 때만 code.sqlite를 만든다)
            with self._work(summary) as indexer:
                for roots, code in ((list(folders), False), (code_roots, True)):
                    if not roots:
                        continue
                    if self._stop.is_set() and self._job.parts:
                        summary["stopped"] = True
                        continue
                    if code:
                        self.status.emit("코드 파일 목록을 살피는 중…")
                    requeued = indexer(code).versions.requeued
                    if requeued:
                        self.status.emit(f"설정이 바뀐 파일 {requeued}개를 다시 읽습니다.")
                    indexer(code).sync(roots, exclusions=list(self.exclusions), on_plan=self._plan, **self._options())
                if self.extra_files and self._stop.is_set():
                    summary["stopped"] = True
                elif self.extra_files:
                    indexer(False).sync_files(list(self.extra_files), on_plan=self._plan, **self._options())
            self.finished.emit(summary)
        except Exception as error:  # noqa: BLE001
            if self._stopped_by_engine(error):
                summary["stopped"] = True
                self.finished.emit(summary)   # 앱 종료로 엔진을 끊은 경우: 오류가 아니다
            else:
                log.exception("indexing failed")
                self.failed.emit(friendly(error))
        finally:
            self._close_engine()
            self.running = False
            self.paused = False

    def _plan(self, count: int, _seconds: float) -> None:
        self._count()
        self.planned.emit(count)
        if count:
            self.status.emit("최근 파일과 작은 문서부터 읽습니다…")

    @Slot(list)
    def run_files(self, paths: list) -> None:
        """이름 결과에서 '내용 분석'을 고른 파일만 읽는다. 같은 색인 스레드라 다른 작업과 겹치지 않는다."""
        summary = self._summary()
        if self.sealed:
            self.finished.emit(dict(summary, stopped=True))
            return
        self.running = True
        self._paths = list(paths)
        summary["files"] = True
        try:
            with self._work(summary) as indexer:
                indexer(False).sync_files(list(paths), on_plan=self._plan, **self._options())
            self.finished.emit(summary)
        except Exception as error:  # noqa: BLE001
            if self._stopped_by_engine(error):
                summary["stopped"] = True
                self.finished.emit(summary)
            else:
                log.exception("analysing chosen files failed")
                self.failed.emit(friendly(error))
        finally:
            self._close_engine()
            self.running = False
            self.paused = False

    def _changes(self, indexer: Indexer, roots: list, targets: list, rescans: list, summary: dict) -> None:
        here = Chosen(roots, self.exclusions, known=places.load(indexer.store.db))
        usable = [r for r in roots if not root_problem(r) and not here.lost(r)]
        summary["unavailable"] += [r for r in roots if r not in usable]
        here = Chosen(usable, self.exclusions, known=here.known)
        # 감시는 폴더가 실제로 가리키는 경로로 알려 준다. 색인에 적힌 꼴로 바꿔 견준다
        mine = [t for t in map(here.stored, targets) if here.allows(t)]           # 이 색인의 폴더 안 변경만
        options = {"exclusions": list(self.exclusions), "on_plan": self._count, **self._options()}
        for folder in map(here.stored, rescans):
            if self._stop.is_set():
                summary["stopped"] = True
                return
            # 이미 색인한 고른 폴더만 본다(처음 색인은 사용자가 시작한다). 그 안의 폴더는 제외를 막 푼 것일 수 있어 색인에 파일이 없어도 본다
            owner = next((r for r in usable if scope.contains(here.place(r), folder) and indexer.store.files_under(here.place(r))), None)
            if owner is None or not here.allows(folder):
                continue
            itself = next((r for r in usable if places.key(here.place(r)) == places.key(folder)), None)
            if itself is not None:
                self.status.emit("놓친 변경이 있는지 확인하는 중…")
                indexer.sync([itself], **options)
            else:
                indexer.sync_paths(usable, [folder], **options)
        if mine and not self._stop.is_set():
            indexer.sync_paths(usable, mine, **options)
        elif mine:
            summary["stopped"] = True
        # '내용 분석'으로 고른 파일의 변경 (고른 폴더 밖이라 위에서 빠진다)
        picked = Chosen(files=self.extra_files).picked
        touched = [t for t in targets if picked(pathkey.plain(os.path.abspath(t)))]
        if touched and not indexer.code and not self._stop.is_set():
            indexer.sync_files(touched, on_plan=self._count, **self._options())

    @Slot(list, list, list)
    def run_changes(self, roots: list, targets: list, rescans: list) -> None:
        """감시가 알려 준 변경만 반영한다(6단계). 같은 색인 스레드에서 돌므로 수동 색인과 겹치지 않고, 일시정지·중지도
        같은 체크포인트를 쓴다. `rescans`(놓친 변경 확인)는 이미 색인한 폴더만 다시 살핀다: 처음 색인은 사용자가 시작한다.
        열 수 없는 고른 폴더는 건너뛰고 그 색인은 지우지 않는다. 엔진은 끄지 않고 남겨 다음 변경을 빨리 읽는다."""
        summary = self._summary(auto=True)
        if self.sealed:
            self.finished.emit(dict(summary, stopped=True))
            return
        self.running = True
        self._roots = list(roots)
        self._engine_used = False
        try:
            # 일반 색인과 코드 색인 각각: 아직 만든 적이 없는 색인은 자동 갱신이 만들지 않는다(처음 색인은 사용자가)
            with self._work(summary) as indexer:
                for db, folders, code in ((self.db, list(roots), False), (self.code_db, list(self.code_roots), True)):
                    if (folders or (not code and self.extra_files)) and db.exists():
                        self._changes(indexer(code), folders, targets, rescans, summary)
            self.finished.emit(summary | {"engine": self._engine_used})
        except Exception as error:  # noqa: BLE001
            self._close_engine()      # 끊긴 엔진은 다시 쓰지 않는다
            if self._stopped_by_engine(error):
                summary["stopped"] = True
                self.finished.emit(summary | {"engine": self._engine_used})
            else:
                log.exception("automatic indexing failed")
                self.failed.emit(friendly(error))
        finally:
            if self._stop.is_set():
                self._close_engine()  # 중지·종료: 엔진도 끈다 (수동 색인의 중지와 같게)
            self.running = False
            self.paused = False


    @Slot(list, list)
    def transcribe(self, folders: list, exclusions: list) -> None:
        """색인해 둔 영상·녹음에서 말한 내용을 받아쓴다. 다른 색인 작업이 없을 때 App이 부르고, 새 작업이 오면 자리를 내준다.
        검색 범위(고른 폴더와 '내용 분석'으로 고른 파일) 밖의 파일은 받아쓰지 않는다."""
        if self._speech_yield.is_set() or self._speech_stop.is_set() or self.sealed:
            self.transcribed.emit(transcripts.Report(stopped=True), "")
            return
        self.running = True
        report, problem = None, ""
        try:
            if self.db.exists():
                with IndexStore(self.db) as store:
                    allowed = Chosen(folders, exclusions, self.extra_files, known=places.load(store.db)).allows
                    ready, left, odd = [], None, []
                    if not version_problem(store):
                        transcripts.find_gaps(store)
                        ready, left = transcripts.gaps(store, allowed)
                        ready += transcripts.waiting(store, allowed)
                        odd = transcripts.odd(store, allowed)          # 받아쓴 글은 그대로 두고 벡터만 다시 만들 문장
                        report = None if left is None else transcripts.Report(left=left)
                    if ready or odd:
                        self._close_engine()     # 자동 갱신 뒤 남겨 둔 색인 엔진: 받아쓰는 동안은 필요 없다
                        self._transcriber = transcripts.Transcriber(
                            store, *self._speech_factory, should_stop=self._speech_stop.is_set,
                            should_yield=lambda: self._speech_gives_way(store), progress=self.heard.emit, allowed=allowed)
                        try:
                            report = self._transcriber.run()
                        finally:
                            store.empty_log()        # 이어 붙이다 버린 문장이 -wal에 남지 않게
        except speech.BadParts as error:
            log.warning("transcription parts were refused: %s", error)
            problem = ("다른 프로그램이 영상·녹음 읽기 부품을 쓰고 있어 받아쓰지 못했습니다. 다음에 켜거나 읽을 때 이어서 합니다."
                       if str(error).endswith(parts.BUSY_TOOL) else "말한 내용 찾기 부품이 없거나 손상되었습니다. 다시 받아야 합니다.")
        except (speech.SpeechError, transcripts.EngineTrouble) as error:
            log.warning("transcription stopped: %s", error)
            report = transcripts.Report(trouble=True)
            problem = "받아쓰기가 멈췄습니다. PC가 한가해지면 이어서 합니다."
        except Exception as error:  # noqa: BLE001
            log.exception("transcription failed")
            problem = friendly(error)
        finally:
            self._transcriber = None
            self.running = False
        self.transcribed.emit(report, problem)


class StatsService(QObject):
    """색인 현황(stats.collect)을 자기 스레드에서 센다: 큰 색인에서도 화면이 멈추지 않게. 색인은 읽기만 한다."""

    ready = Signal(dict)

    @Slot(object)
    def collect(self, request: dict) -> None:
        try:
            data = stats.collect(**request)
        except Exception as error:  # noqa: BLE001
            log.exception("index stats failed")
            data = {"error": str(error)}
        self.ready.emit(data)
