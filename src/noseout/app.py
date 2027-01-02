"""NoseOut 화면 (5단계, PySide6): 트레이, 전역 단축키, 검색 창, 검색 폴더·색인.

실행: .venv\\Scripts\\python -m noseout app
설정·색인 위치: %LOCALAPPDATA%\\NoseOut (환경 변수 NOSEOUT_HOME으로 바꿀 수 있다). settings.json, index.sqlite, app.log.
옛 이름(%LOCALAPPDATA%\\DigUpWin, DIGUPWIN_HOME)에서의 이전은 paths.py.
원본 DigUp의 검색 패널(⇧⌘Space, ↑↓, ↩ 열기, ⌘↩ Finder에서 보기)을 Windows식으로 옮겼다:
Ctrl+Shift+Space, ↑↓(미리보기), Enter 열기, Ctrl+Enter 탐색기에서 보기, Esc 미리보기 닫기·숨기기.
Ctrl+P 재생·멈춤, Alt+←→ 이전·다음 순간, Ctrl+C 파일 복사, 오른쪽 클릭·메뉴 키로 메뉴(uses.py).
"""

from __future__ import annotations

import errno
import json
import logging
import math
import os
import re
import sys
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Callable
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import QEvent, QLockFile, QObject, QRect, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (QAction, QColor, QDesktopServices, QFont, QFontMetrics, QGuiApplication, QIcon, QImage, QKeySequence, QPainter,
                           QPixmap, QShortcut)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QLineEdit, QListWidget, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
                               QStyledItemDelegate, QSystemTrayIcon, QVBoxLayout, QWidget, QToolButton)

from . import captures, code as code_files, controls, devices, engine
from . import (erase, firstrun, hangul, hotkey, logs, look, narrowing, office, opener, pace, parts, paths, places, prefs, recent, rules, runtime_setup, scope,
               speech, start, stats, tight, updates, uses, when_line, when_what)
from .controls import (Button, Copyable, Facts, Flow, Fold, Keys, Link, Page, PathList, Pick, Row as SettingRow, Switch, UndoLine, Words, button, buttons,
                       fit_to_screen, heading, into_view, line, on_press, scrolling, tab_order, words)
from .examples import Examples
from .loading import TOO_LONG, Job, Loader
from .parts_panel import BUNDLES, PartsPanel, usable_ffmpeg
from .preview import Preview, duration_of, end_thread, start_thread
from .results import HEAD, INDEX, MORE, MORE_LISTED, ROW, ResultList, Row, badge, clock, find_words, find_written, held_enter, joined_marks, marked, numbers, whole_numbers
from .searcher import TIMED, doubtful, look_at, terms
from .services import (CaptureService, IndexService, NameSearchService, NameService, SearchService, StatsService, check_file,
                       check_folder, check_name_folder, said)
from .sweep import Sweeper, untouched
from .watcher import WatchService
from . import keywords, pathkey, search_text, spelling
from .engine import _pc_seconds

log = logging.getLogger("noseout")

KIND_LABELS = {"screenshot": "스크린샷", "image": "그림", "pdf": "PDF", "doc": "문서", "audio": "녹음", "video": "영상"}
NAME_PREVIEW = 8          # 내용 결과가 있을 때 이름 일치는 이만큼만 보이고 '더 보기'로 펼친다
LISTED_PREVIEW = 3        # 날짜와 상관없이 찾은 것이 있을 때, 그 위의 날짜와 종류가 맞는 것은 이만큼만 (arranged)
REFRESH_MS = 3000         # AI 색인 중 의미 검색 벡터를 다시 읽는 간격 (다시 읽기 시간은 docs/progress.md)
SPEECH_REFRESH_MS = 20_000   # 받아쓰는 중 새 문장을 검색에 반영하는 간격
QUIT_SECONDS = 30.0          # 앱을 끌 때 누른 순간부터 프로세스가 끝날 때까지 모두 합친 시간. 창은 먼저 숨긴다. 보통은 1초 안에 끝난다
SPEECH_AGAIN = (300, 900)     # 받아쓰기 엔진이 멈추면 이만큼(초) 지나 다시 해 본다. 한 조각도 받아쓰지 못한 채 이어서 한 번 더 멈추면 그만둔다
SPEECH_GAVE_UP = "받아쓰기가 이 PC에서 자꾸 멈춰 그만두었습니다. 앱을 다시 켜거나 부품을 다시 받으면 다시 해 봅니다."
SPEECH_LOOK_MS = 30_000      # 다시 할 때가 되었고 PC가 한가한지 보는 간격
SPEECH_WAIT_MS = 5000        # 앱을 켠 뒤 놓친 변경 확인을 기다렸다 받아쓰기를 시작하는 시간
STATUS_LABELS = {"unavailable": "열 수 없음", "unknown": "확인하지 못함"}
READY = ("찾을 수 있는 파일", "아직 읽은 파일이 없습니다")       # 이것으로 시작하는 상태 글(SearchService._status)은 문제가 없다는 뜻이다
PLACEHOLDER = "찾고 싶은 것을 설명하거나 캡처를 붙여 넣으세요"
THEMES = {"system": "시스템 설정 따르기", "light": "밝게", "dark": "어둡게"}
VIEWS = {"list": "목록", "grid": "그림 격자"}          # 검색 결과의 보기
SMALL_SIZE, LARGE_SIZE = (560, 460), (960, 640)      # 검색 창의 기본 크기: 처음, 미리보기를 열었을 때
OLD_SIZES = ([820, 540], [1180, 760])                # 창이 둘이던 때의 기본 크기: 사용자가 정한 크기가 아니다
DRESS_MS = 300            # 검색 창을 띄우고 이만큼 뒤에 설정 창의 색을 입혀 둔다 (SettingsDialog.dress)
SOON_SECONDS = 30.0       # 곧 읽을 파일이 있으면 이만큼까지 더 기다렸다 묻는다 (App._reading_soon)
QUIET_SECONDS = 3.0       # 일이 끝나고 이만큼 조용해야 검색 창 아래에서 묻거나 알린다 (App._one_line)
SETTLE_SECONDS = 0.5      # 창을 띄우거나 놓은 뒤 Windows가 자리를 다듬는 시간
STILL = 60.0              # 창이 보여도 이만큼(초) PC를 손대지 않았으면 쉬는 때로 본다 (sweep.py)
TELL_MS = 700             # 결과가 이만큼 바뀌지 않으면 화면 읽기 프로그램에 수를 알린다
HOLD_MS = 150             # 새 결과를 기다리며 이전 결과를 그대로 두는 시간
STATS_MS = 3000           # 읽는 중에 설정의 '상태'를 다시 세는 간격
REST_CHECK_MS = 30_000    # 검색 엔진을 끌 때가 됐는지 보는 간격 (services.REST_SECONDS)
TIDY_MS = 60_000          # 읽기가 끝난 뒤 지운 것의 흔적을 정리할 때까지 쉬는 시간 (erase.py)
ERASE_AGAIN_MS = 2000     # 모두 지우기에서 다른 프로그램이 잡고 있는 파일을 다시 지워 보는 간격
POLL_MS = 1000            # USN 변경 기록을 읽는 간격 (이름 목록, ntfs.py)
NAME_METHODS = {"auto": "자동", "ntfs": "빠르게 (관리자 권한을 물음)", "walk": "폴더를 하나씩 훑기"}


# 설정


def home() -> Path:
    return paths.home()


class SettingsUnreadable(Exception):
    """settings.json이 있는데 읽지 못했다. 기본값으로 덮어쓰면 사용자의 폴더·제외 목록을 잃는다.
    `data`: 열어 보니 깨져 있던 내용. None이면 열지도 못했다(다른 프로그램이 쓰는 중 등): 그 안의 설정은 멀쩡할 수 있다."""

    def __init__(self, reason: str, data: bytes | None = None):
        super().__init__(reason)
        self.data = data


@dataclass
class Settings:
    folders: list[str] = field(default_factory=list)
    hotkey: str = hotkey.DEFAULT
    exclusions: list[str] = field(default_factory=list)
    watch: bool = True        # 고른 폴더의 변경을 자동으로 색인에 반영 (6단계)
    code_folders: list[str] = field(default_factory=list)   # 코드 검색 폴더 (6단계, 원본 codeRoots)
    code_editor: str = ""     # 코드 결과를 열 편집기: ""(자동), opener.EDITORS의 id, "notepad"
    # 이름만 검색하는 범위(드라이브 루트 가능). 파일 이름·경로만 읽고 내용은 읽지 않는다(2026-10-14).
    name_folders: list[str] = field(default_factory=list)
    # 이름 결과에서 '내용 분석'으로 하나씩 고른 파일 (그 파일만 AI가 읽는다. 부모 폴더는 승인하지 않는다)
    extra_files: list[str] = field(default_factory=list)
    # 설정창 일반·화면 (2026-10-14). 기존 settings.json에 없으면 아래 기본값: 로그인 시 실행은 꺼짐, 시작하면 검색 창 표시,
    # 시스템 테마, 결과는 목록, 창 위치는 저장값 없음.
    launch_at_login: bool = False
    start_in_tray: bool = False
    theme: str = "system"
    result_view: str = "list"
    window_small: list[int] = field(default_factory=list)   # x, y, 너비, 높이 (미리보기를 닫은 검색 창)
    window_large: list[int] = field(default_factory=list)   # 미리보기를 연 검색 창
    # 이름 목록 방식 (2026-10-15, ntfs.py): auto(USN으로 따라잡기, UAC 없음) | ntfs(처음 등록을 MFT로, 사용자가 누를 때만 UAC) | walk
    name_method: str = "auto"
    # 영상·녹음에서 말한 내용 받아쓰기 (2단계, transcripts.py). 부품이 없으면 켜져 있어도 아무 일도 하지 않는다
    transcribe: bool = True
    device: str = "auto"      # 파일을 읽는 장치 (devices.MODES): auto(그래픽카드가 나으면 그것) | cpu
    # 새 버전 알림 (updates.py). "ask"(아직 묻지 않음) | "on" | "off". "on"이 아니면 저절로 접속하지 않는다
    update_check: str = "ask"
    update_tried: float = 0.0    # 마지막으로 시도한 때. 접속하기 전에 적는다
    update_checked: float = 0.0  # 마지막으로 확인한 때
    update_latest: str = ""      # 그때의 최신 릴리스 태그
    update_skipped: str = ""     # '이 버전은 건너뛰기'
    update_asks: int = 0         # 검색 창에서 물은 횟수
    first_day: str = ""          # 처음 쓴 날 (이 기능이 생기기 전부터 쓰던 사람은 빈 채로 둔다)
    searches: int = 0            # 찾아 본 횟수. start.EXAMPLES_UNTIL까지만 세고, 그때까지 예시를 보인다
    parts_later: list[str] = field(default_factory=list)   # 검색 창에서 [나중에]를 누른 부품 묶음: 다시 묻지 않는다

    @staticmethod
    def load(path: Path) -> "Settings":
        """읽지 못하면 기본값. 앱은 이유를 알아야 하므로 read를 쓴다."""
        try:
            return Settings.read(path)
        except SettingsUnreadable:
            return Settings()

    @staticmethod
    def read(path: Path) -> "Settings":
        """파일이 없으면 기본값(첫 실행). 있는데 열지 못하거나 내용이 깨졌으면 SettingsUnreadable."""
        try:
            raw = prefs.read_settings(path)
        except FileNotFoundError:
            return Settings()
        except OSError as error:
            raise SettingsUnreadable(f"파일을 열 수 없음: {error.strerror or error}") from error
        return Settings.parse(raw)

    @staticmethod
    def parse(raw: bytes) -> "Settings":
        try:
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=updates.doubted)
            return Settings(folders=_texts(data, "folders"),
                            hotkey=str(data.get("hotkey", hotkey.DEFAULT)),
                            exclusions=_texts(data, "exclusions"),
                            watch=data.get("watch", True) is not False,
                            code_folders=_texts(data, "code_folders"),
                            code_editor=str(data.get("code_editor", "")),
                            name_folders=_texts(data, "name_folders"),
                            extra_files=_texts(data, "extra_files"),
                            launch_at_login=data.get("launch_at_login") is True,
                            start_in_tray=data.get("start_in_tray") is True,
                            theme=data.get("theme") if data.get("theme") in THEMES else "system",
                            result_view=data.get("result_view") if data.get("result_view") in VIEWS else "list",
                            window_small=_rect(data.get("window_small")),
                            window_large=_rect(data.get("window_large")),
                            name_method=data.get("name_method") if data.get("name_method") in NAME_METHODS else "auto",
                            transcribe=data.get("transcribe", True) is not False,
                            device="cpu" if data.get("device") == "cpu" else "auto",
                            searches=_count(data.get("searches", start.EXAMPLES_UNTIL)),     # 이 값이 없으면 이미 쓰던 사람이다
                            parts_later=[key for key in _listed(data.get("parts_later")) if key in BUNDLES],
                            **updates.stored(data))
        except (ValueError, AttributeError, TypeError) as error:
            raise SettingsUnreadable("내용이 깨짐", raw) from error

    def save(self, path: Path) -> None:
        """임시 파일에 쓴 뒤 바꿔 넣는다(prefs.atomic_write). 실패하면 OSError, 기존 settings.json은 그대로."""
        prefs.atomic_write(path, json.dumps(asdict(self), ensure_ascii=False, indent=2))


def _texts(data: dict, key: str) -> list[str]:
    value = data.get(key, [])
    if not isinstance(value, list):      # 문자열이면 글자 하나하나가 폴더가 된다
        raise TypeError(f"{key} is not a list")
    return [str(item) for item in value]


def _listed(value) -> list:
    return value if isinstance(value, list) else []


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else start.EXAMPLES_UNTIL


def _rect(value) -> list[int]:
    if isinstance(value, list) and len(value) == 4 and all(isinstance(v, int) and not isinstance(v, bool) for v in value)             and value[2] > 0 and value[3] > 0:
        return list(value)
    return []


def apply_theme(qt_app, theme: str) -> None:
    """시스템·밝게·어둡게. Unknown은 Windows 설정을 다시 따른다(Qt 6.8+ QStyleHints.setColorScheme)."""
    scheme = {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(theme, Qt.ColorScheme.Unknown)
    try:
        qt_app.styleHints().setColorScheme(scheme)
    except AttributeError:
        log.warning("color scheme is not supported by this Qt")


def screen_rects() -> list[tuple[int, int, int, int]]:
    """작업 영역(작업 표시줄 제외), 주 모니터가 먼저."""
    primary = QGuiApplication.primaryScreen()
    screens = sorted(QGuiApplication.screens(), key=lambda s: s is not primary)
    return [(r.x(), r.y(), r.width(), r.height()) for r in (s.availableGeometry() for s in screens)]


# 첫 설정: 고를 만한 폴더 (경로만 확인하고 안을 열지 않는다)

KNOWN_FOLDERS = {   # SHGetKnownFolderPath: OneDrive 등으로 옮긴 위치도 따른다
    "문서": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", "사진": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "다운로드": "{374DE290-123F-4565-9164-39C4925E467B}", "바탕 화면": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
}


def known_folder(guid: str) -> str | None:
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("data", ctypes.c_ubyte * 16)]

        value = GUID()
        ctypes.memmove(value.data, uuid.UUID(guid).bytes_le, 16)
        out = ctypes.c_wchar_p()
        shell = ctypes.windll.shell32
        shell.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE,
                                               ctypes.POINTER(ctypes.c_wchar_p)]
        if shell.SHGetKnownFolderPath(ctypes.byref(value), 0, None, ctypes.byref(out)) != 0:
            return None
        path = out.value
        ctypes.windll.ole32.CoTaskMemFree(out)
        return path
    except (AttributeError, OSError, ValueError):
        return None


def setup_candidates() -> list[tuple[str, str]]:
    """첫 실행 창에 보일 (이름, 경로): 문서, 사진, 다운로드, 바탕 화면. 있는지만 보고 안을 열지 않는다. 없거나, 고를 수 없는 곳(check_folder)이거나,
    앞의 것과 같은 곳이면 뺀다."""
    out: list[tuple[str, str]] = []
    for label, guid in KNOWN_FOLDERS.items():
        path = known_folder(guid)
        if path and os.path.isdir(path) and not any(scope.same(path, other) for _, other in out) and not check_folder(path):
            out.append((label, os.path.normpath(path)))
    return out


def pick_folder(parent: QWidget, title: str) -> str:
    """폴더 선택 창. Qt가 넘기는 문자열에는 짝 없는 서로게이트가 빠져 있어 없는 폴더나 이름이 비슷한 다른 폴더를 가리킨다. 그대로 든
    주소에서 찾으면 원래 이름을 돌려주어 check_folder가 거절하게 한다."""
    url = QFileDialog.getExistingDirectoryUrl(parent, title, supportedSchemes=["file"])
    address = unquote_to_bytes(bytes(url.toEncoded())).decode("utf-8", "surrogatepass")
    return url.toLocalFile() if scope.storable(address) else address.removeprefix("file:").lstrip("/")


class SetupDialog(firstrun.SetupDialog):
    """첫 실행 창. 고르는 창과 검사는 설정과 같은 것을 쓴다."""

    def __init__(self, candidates: list[tuple[str, str]], drive: str, parent=None):
        super().__init__(candidates, drive, lambda window, title: pick_folder(window, title), lambda path: check_folder(path), parent)
        self.setWindowIcon(app_icon())


# 결과 표시 (UI 없이 테스트할 수 있게 함수로)


def code_line(hit) -> int | None:
    """코드 결과를 열 줄: 정의 줄이나 검색어가 든 줄(focus), 없으면 묶음의 첫 줄. 노트북(셀)은 줄이 없어 None."""
    if hit.segment != "lines" or hit.loc is None:
        return None
    focus = getattr(hit, "focus", None)
    return int(focus if focus is not None else hit.loc)


def location(hit) -> str:
    """결과가 가리키는 자리: PDF 쪽, 음성·영상 시점, 시트와 슬라이드, 문서의 몇 번째 부분, 코드의 줄·노트북의 셀."""
    if hit.loc is None:
        return ""
    if hit.segment == "lines":
        return f"{code_line(hit)}번째 줄"
    if hit.segment == "cells":
        return f"{int(hit.loc)}번째 셀"
    if hit.segment in ("page", "page_image"):
        return f"{int(hit.loc)}쪽"
    if hit.segment in ("audio", "frame", "speech", "capture"):
        return clock(open_target(hit)[1])              # 여는 곳과 같은 시각
    if hit.segment == "chunk":
        return office.place(hit) or (f"{int(hit.loc)}번째 부분" if hit.loc > 1 else "")
    return ""


def held(hit) -> str:
    """여러 키워드를 따로 찾은 결과에서 나온 키워드. 나오지 않은 것은 적지 않는다: 있는데 찾지 못했을 수도 있다."""
    parts = getattr(hit, "parts", None) or []
    found = [part.word for part in parts if part.hit is not None]
    return f"{keywords.count(len(parts))} 모두 나옴" if parts and len(found) == len(parts) else ", ".join(found)


def open_target(hit) -> tuple[int | None, float | None]:
    """(쪽, 초): opener.open_result에 넘길 값. 영상·녹음은 미리보기가 처음 보이는 바로 그 시각이다: 목록의 작은 그림, 미리보기, Enter, 메뉴가
    같은 순간을 가리킨다."""
    if hit.loc is not None and hit.segment in ("page", "page_image"):
        return int(hit.loc), None
    if getattr(hit, "moments", None):        # 가장 잘 맞은 것이 이름이어도 순간은 있을 수 있다
        return None, look_at(hit, duration_of(hit))
    return None, float(hit.loc) if hit.loc is not None and hit.segment in ("audio", "frame", "speech", "capture") else None


def place(hit) -> str:
    """위치 열: AI 결과는 쪽·시점·줄, 이름 결과는 접근 상태(고른 폴더를 열 수 없음, 그 폴더를 읽지 못함)."""
    status = getattr(hit, "status", None)
    return STATUS_LABELS.get(status, status) if status else location(hit)


def excerpt_text(hit) -> str:
    context = getattr(hit, "context", None)
    if context:
        # 코드 문맥: 줄 번호와 함께, 열 줄에는 '>' (고정폭 글꼴에 있는 글자라 열이 어긋나지 않는다)
        focus = code_line(hit)
        return "\n".join(f"{'>' if number == focus else ' '}{number:>5}  {line}" for number, line in context)
    return search_text.unmarked(hit.excerpt) or ""


def kind_label(hit) -> str:
    if hit.kind == "code":
        return f"코드 · {code_files.language(hit.path)}"
    if hit.kind == "folder":
        return "폴더"
    if hit.kind == "other":
        ext = Path(hit.path).suffix.lstrip(".").upper()
        return f"파일 · {ext}" if ext else "파일"
    return KIND_LABELS.get(hit.kind, hit.kind)


def merge(name_hits: list, content_hits: list, expanded: bool, kept: bool = False) -> tuple[list, list, set[str], int]:
    """(보일 이름 결과, 내용 결과, 이름도 맞은 내용 결과의 경로 키, 숨긴 이름 결과 수). 내용(AI) 결과의 순서·위치는 그대로
    두고, 같은 파일이 이름으로도 맞았으면 이름 칸에서 빼고 내용 칸의 그 줄에 '이름·내용'으로 표시한다. 내용은 맞지 않은 것(암호가 걸려
    읽지 못한 문서)은 '이름'이다(Hit.named). `kept`: 사용자가 '더 보기' 줄을 골라 두었다. 펼쳐도 될 때가 되어도 접어 두어 그 줄을 지킨다."""
    tell_apart([*name_hits, *content_hits])
    content_keys = {_key(h) for h in content_hits}
    names_only = [h for h in name_hits if _key(h) not in content_keys]
    both = {_key(h) for h in name_hits} & content_keys
    limit = len(names_only) if expanded or not (content_hits or kept) else NAME_PREVIEW
    return names_only[:limit], list(content_hits), both, max(0, len(names_only) - limit)


@dataclass
class Group:
    """목록의 한 묶음."""
    title: str                    # 제목 줄. 비었으면 두지 않는다
    hits: list
    hidden: int = 0               # 접어 둔 수
    more: int = MORE              # '더 보기' 줄의 번호와 글
    more_title: str = ""
    apart: str = ""               # 날짜나 종류가 맞지 않아도 넣은 묶음이면 그 말. 제목 줄이 없는 격자에서 칸마다 적는다


def _key(hit) -> str:
    """같은 파일의 결과는 같은 키다."""
    return hit.path if getattr(hit, "twin", False) else pathkey.key(hit.path)


def tell_apart(hits: list) -> None:
    """대소문자를 구별하는 폴더의 École.txt와 école.txt는 다른 파일이다: 그런 결과는 적힌 경로 그대로 견주게 표시한다(_key). 표기만 다른 것이
    함께 나왔을 때만 디스크를 본다."""
    first: dict[str, object] = {}
    disk = spelling.Spelling()
    for hit in hits:
        other = first.setdefault(pathkey.key(hit.path), hit)
        if other.path != hit.path and disk.apart(other.path, hit.path):
            other.twin = hit.twin = True


def _once(hits: list, seen: set[str]) -> list:
    """`seen`에 없는 파일만, 한 번씩."""
    out: dict[str, object] = {}
    for hit in hits:
        if _key(hit) not in seen:
            out.setdefault(_key(hit), hit)
    return list(out.values())


def arranged(reading: when_what.Reading, name_hits: list, content_hits: list, opened: set[int] = frozenset(), waiting: bool = False,
             partial: str = "", kept: int | None = None) -> list[Group]:
    """날짜와 종류를 알아들은 검색의 묶음. 위에서부터
    1. 쓴 말이 그대로 이름에 든 것
    2. 날짜와 종류가 맞는 것
    3. 날짜와 종류에 상관없이, 쓴 말 그대로 내용에서 찾은 것 (남은 말이 있을 때만 찾는다)
    지키는 것은 하나다: 알아듣지 않았을 때 앞에 나왔을 파일은 알아들어도 눈에 띄는 자리에 있다. 그래서 1과 3의 차례는 알아듣지 않았을 때
    그대로이고, 3이 있으면 2는 몇 줄만 보이고 접는다. 한 파일은 보이는 자리 가운데 맨 위에 한 번만 나온다. 접혀서 보이지 않는 것은 아래
    묶음에서 빼지 않는다.

    `opened`: 펼친 '더 보기' 줄의 번호. `waiting`: 내용 결과가 아직 오지 않았다. `partial`: 2가 아직 일부면 그 말. `kept`:
    사용자가 골라 둔 '더 보기' 줄의 번호. 접을 까닭이 없어져도 그 묶음은 접어 두어 그 줄이 사라지지 않게 한다."""
    def split(hits: list, listed: bool) -> list:
        return [hit for hit in hits if getattr(hit, "listed", False) == listed]

    tell_apart([*name_hits, *content_hits])
    # 이름과 내용이 모두 맞은 파일은 찾은 문장과 자리를 아는 내용 결과로 보인다
    plain, found = ({_key(hit): hit for hit in split(content_hits, listed)} for listed in (False, True))
    typed = [plain.get(_key(hit), hit) for hit in split(name_hits, False)]
    named = split(name_hits, True)
    # 폴더 이름만 맞은 것(tier 3)은 내용이 맞은 것보다 뒤에 둔다
    matching = [*(found.get(_key(hit), hit) for hit in named if hit.tier < 3), *found.values(), *(hit for hit in named if hit.tier >= 3)]

    room = len(typed) if MORE in opened or not (matching or plain or waiting or kept == MORE) else NAME_PREVIEW
    first, folded = typed[:room], typed[room:]
    seen = {_key(hit) for hit in first}
    matching = _once(matching, seen)
    room = len(matching)
    if room > LISTED_PREVIEW + 1 and MORE_LISTED not in opened and (plain or waiting or kept == MORE_LISTED):
        room = LISTED_PREVIEW
    apart = _once(list(plain.values()), seen | {_key(hit) for hit in matching[:room]})
    if not apart and not waiting and kept != MORE_LISTED:
        room = len(matching)

    what = "날짜와 종류" if reading.dated and reading.kind else "날짜" if reading.dated else "종류"
    others = f"{what.replace('와 ', '·')}와 상관없이"
    groups = [Group(f"이름 일치 · {len(typed)}개", first, len(folded), MORE, f"이름 일치 {len(folded)}개 더 보기 (Enter)")] if typed else []
    if matching or partial:
        full = not reading.rest and len(named) >= narrowing.LISTED
        count = f"새것부터 {len(named)}개만" if full else f"{len(matching)}개" if matching else ""
        title = " · ".join(t for t in (f"{what}가 맞음", count, partial) if t)
        groups.append(Group(title if typed or apart or waiting or partial or full else "",          # 이것뿐이면 제목 줄 없이 바로 보인다
                            matching[:room], len(matching) - room, MORE_LISTED, f"{what}가 맞는 파일 {len(matching) - room}개 더 보기 (Enter)"))
    if apart:
        none = "" if named or found or partial else f"{what}가 맞는 파일 없음 · "
        groups.append(Group(f"{none}{others} · {len(apart)}개", apart, apart=others))
    return groups


def content_note(info: dict) -> str:
    """내용 결과가 없을 때 지금 상태로 까닭을 알린다(info: App._update_jobs). 숫자는 색인을 센 값만 쓰고, 세는 중이면 말하지 않는다.
    아직 읽지 않은 파일이 이 검색어에 맞을 것이라고 말하지 않는다."""
    searchable = info.get("searchable")
    if searchable is None:
        return ""
    remaining, unchecked, running = info.get("remaining"), info.get("unchecked", 0), info.get("running", False)
    if searchable == 0 and not info.get("scope"):
        return "지금은 파일 이름으로만 찾습니다. 폴더를 고르면 내용으로도 찾습니다."
    if running:
        return "아직 읽는 중이라 나오지 않았을 수 있습니다."
    if searchable == 0:
        return "아직 읽은 파일이 없습니다."
    if remaining:
        return f"다 읽지 못한 파일이 {remaining:,}개 있습니다."
    if unchecked:
        return "아직 읽지 않은 폴더가 있습니다."
    return ""


def unfinished(left: list | None) -> str:
    """도중에 멈췄을 때 남은 파일을 알리는 말. 아직 세지 않았으면(None) 수를 말하지 않고, 남은 것이 없으면 빈 글."""
    if left is None:
        return "남은 파일은 이어서 읽을 수 있습니다."
    return f"남은 파일 {len(left):,}개는 이어서 읽을 수 있습니다." if left else ""


def left_note(left: list, engine_trouble: bool = False) -> str:
    """다 읽지 못하고 남은 파일(retries.Left)과 언제 다시 읽는지. 없으면 빈 글."""
    resting = [file for file in left if file.until]
    if not left:
        return ""
    text = f"다 읽지 못한 파일이 {len(left):,}개 있습니다."
    if len(resting) < len(left):
        text += " '읽기 시작'을 누르면 다시 읽습니다."
    if resting:
        day = time.localtime(min(file.until for file in resting))
        text += (f" 그중 {len(resting):,}개는" if len(resting) < len(left) else "") + (
            f" 읽을 때마다 앱이 꺼진 파일이라 {day.tm_mon}월 {day.tm_mday}일이 지나야 다시 읽습니다.")
    if engine_trouble:
        text += " 파일을 읽는 프로그램이 되풀이해서 멈췄습니다. 그래픽카드를 많이 쓰는 다른 프로그램을 끄고 다시 해 보세요."
    return text


def thumb_key(hit, grid: bool = True) -> tuple[str, float] | None:
    """작은 그림의 열쇠 (경로, 초). 그림과 영상만 있다. 영상은 미리보기가 처음 보이는 장면(open_target). 이름으로만 찾은 그림은 내용을 분석하지 않은 파일일 수 있어, 사용자가 격자 보기를 골랐을 때만 연다."""
    if getattr(hit, "source", "") == "name" and not grid:
        return None
    if hit.kind in ("image", "screenshot"):
        return hit.path, 0.0
    if hit.kind == "video" and getattr(hit, "moments", None):
        return hit.path, open_target(hit)[1]
    return None


# EXE·창·트레이가 같은 벡터 원본을 사용한다.


def app_icon() -> QIcon:
    pixmap = QPixmap(256, 256)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(str(Path(__file__).parent / "assets" / "noseout.svg")).render(painter)
    painter.end()
    return QIcon(pixmap)


# 검색 창


class StatusLine(Words):
    """안내 문구. 결과 수처럼 오른쪽 위나 묶음 제목에 이미 보이는 말은 화면에 두지 않는다(quiet). 어디에 보일지는 창이 정한다
    (SearchWindow._place_status)."""

    said = Signal()

    def __init__(self):
        super().__init__()
        self.loud = False
        self.go = ""             # 글 옆에 둘 단추 (start.GO). 목록이 비었을 때만 보인다

    def setText(self, text: str, loud: bool = True, go: str = "") -> None:  # noqa: N802
        super().setText(text)
        self.loud, self.go = loud and bool(text), go
        self.said.emit()

    def quiet(self, text: str) -> None:
        self.setText(text, loud=False)


class FootButton(Button):
    """아래 줄의 글자 단추: 단축키는 진하게, 하는 일은 보조 글자로."""

    def __init__(self, key: str, text: str):
        super().__init__(f"{key}  {text}" if key else text)
        self.key, self.word, self.colors = key, text, look.LIGHT
        self.tight = False               # 자리가 좁아 단축키를 적지 않는다 (SearchWindow.make_room)
        self.low = False                 # 자리가 낮아 위아래의 빈 곳을 줄인다 (tight.Folding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(text)

    def say(self, text: str) -> None:
        self.word = text
        self.setText(text)
        self.setAccessibleName(text)
        self.updateGeometry()

    def _parts(self, tight: bool | None = None) -> list[tuple[str, QFont]]:
        key = "" if (self.tight if tight is None else tight) else self.key
        return [(part, look.font(look.SMALL, bold)) for part, bold in ((key, True), (self.word, False)) if part]

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._width(self._parts()), look.button(self.low))

    def width_of(self, word: str) -> int:
        """이 말을 적을 때의 폭."""
        return self._width([(word, font) for _, font in self._parts()[-1:]])

    def _width(self, parts: list[tuple[str, QFont]]) -> int:
        return sum(QFontMetrics(font).horizontalAdvance(text) for text, font in parts) + 5 * (len(parts) - 1) + 9 + (10 if self.menu() else 0)

    def full_width(self) -> int:
        """단축키까지 적을 때의 폭."""
        return self._width(self._parts(False))

    def short_width(self) -> int:
        """단축키를 적지 않을 때의 폭."""
        return self._width(self._parts(True))

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        ink, sub = QColor(self.colors.ink), QColor(self.colors.sub)
        if not self.isEnabled():
            ink = sub = QColor(self.colors.off)
        if self.hasFocus():
            painter.setPen(ink)
            look.frame(painter, self.rect())
        x = 4
        for text, font in self._parts():
            painter.setFont(font)
            painter.setPen(ink if text is self.key or self.underMouse() else sub)
            painter.drawText(QRect(x, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignVCenter, text)
            x += QFontMetrics(font).horizontalAdvance(text) + 5
        if self.menu():
            paint_arrow(painter, x - 1, self.height() // 2, sub)


class LineButton(FootButton):
    """안내 줄의 단추: 밑줄로 누를 수 있다는 것을 알린다."""

    def _parts(self, _tight: bool | None = None) -> list[tuple[str, QFont]]:
        font = look.font(look.SMALL)
        font.setUnderline(True)
        return [(self.word, font)] if self.word else []

    def paintEvent(self, event):  # noqa: N802
        self.key = self.word                # 글자색으로 그린다
        super().paintEvent(event)


def paint_arrow(painter: QPainter, x: int, middle: int, color: QColor) -> None:
    """누르면 목록이 열린다는 표시 (폭 8)."""
    painter.setPen(color)
    for i in range(4):
        painter.drawPoint(x + i, middle - 1 + i)
        painter.drawPoint(x + 6 - i, middle - 1 + i)


class Choice(QComboBox):
    """안내 줄의 글자뿐인 고르기 칸."""

    def __init__(self, name: str):
        super().__init__()
        self.colors = look.LIGHT
        self.setAccessibleName(name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setItemDelegate(QStyledItemDelegate(self))      # 목록에 Windows의 강조색 막대를 그리지 않는다
        self.currentIndexChanged.connect(self.updateGeometry)

    def showPopup(self) -> None:  # noqa: N802
        metrics = QFontMetrics(self.view().font())
        self.view().setMinimumWidth(max(metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())) + 48)
        super().showPopup()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(QFontMetrics(look.font(look.SMALL)).horizontalAdvance(self.currentText()) + 24, look.px(look.BUTTON))

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        ink = QColor(self.colors.ink if self.underMouse() or self.hasFocus() else self.colors.sub)
        if self.hasFocus():
            painter.setPen(ink)
            look.frame(painter, self.rect())
        painter.setFont(look.font(look.SMALL))
        painter.setPen(ink)
        painter.drawText(self.rect().adjusted(5, 0, -16, 0), Qt.AlignmentFlag.AlignVCenter, self.currentText())
        paint_arrow(painter, self.width() - 13, self.height() // 2, ink)


def search_words(text: str) -> list[str]:
    """미리보기와 목록에서 노란색으로 표시할 단어: 검색이 실제로 찾는 단어와 같다."""
    code = code_files.query_text(text)
    if code is None:
        return [*numbers(text), *doubtful(text).values(), *terms(text)]
    return [code.strip().removesuffix("()")] if code_files.identifier(code) else [*numbers(code), *terms(code)]


def part_words(parts) -> list[str]:
    """쉼표로 나눠 찾은 것에서, 이 파일에 나온 키워드의 단어."""
    return list(dict.fromkeys(word for part in parts if part.hit is not None for word in search_words(part.word)))


def captured_place(hit) -> str:
    """캡처로 찾은 결과의 자리: "32:10 외 1곳", "비슷한 쪽 · 18쪽"."""
    where = location(hit)
    if len(hit.moments) > 1:
        where += f" 외 {len(hit.moments) - 1}곳"
    alike = "" if hit.sure else {"capture": "비슷한 장면", "page": "비슷한 쪽"}.get(hit.segment, "비슷한 그림")
    return " · ".join(t for t in (alike, where) if t)


def picture_in(mime) -> QImage | str | None:
    """붙여 넣거나 끌어다 놓은 것에서 찾을 그림. 없으면 None이고, 그때는 지금처럼 글자로 다룬다.

    그림 파일은 경로로 준다. 글자와 그림이 함께 있으면 글자가 먼저다: 엑셀과 워드는 복사한 글자를 그림으로도 넣어 준다. 브라우저에서
    끌어 온 그림에 붙는 주소는 글자로 치지 않는다. 인터넷 주소만 있으면 내려받지 않는다."""
    explorer = any("Shell IDList Array" in name for name in mime.formats())
    for url in mime.urls():
        if url.host() and not explorer:        # 다른 컴퓨터의 파일은 탐색기에서 온 것만 연다
            continue
        if url.isLocalFile() and Path(url.toLocalFile()).suffix.lower().lstrip(".") in rules.IMAGE_EXTENSIONS:
            return url.toLocalFile()
    if not mime.hasImage():
        return None
    text = mime.text().strip() if mime.hasFormat("text/plain") else ""
    if text and set(text.split()) - {form for url in mime.urls() for form in (url.toString(), bytes(url.toEncoded()).decode())}:
        return None
    image = mime.imageData()
    image = image.toImage() if isinstance(image, QPixmap) else image
    return image if isinstance(image, QImage) and not image.isNull() else None


_JAMO = "ㄱ-ㅣ"                       # 홀로 쓴 자음과 모음
_UNFINISHED = re.compile(f"(?<=[가-힣])[{_JAMO}](?!\\w)|(?<!\\S)[{_JAMO}](?!\\S)")


def finished(text: str) -> str:
    """찾을 말. 아직 글자가 되지 않은 자모 하나("고양ㅇ", "고양이 ㅅ")는 뺀다: 그대로 찾으면 나오던 결과가 사라진다.
    그것뿐이면("ㄱ") 쓴 그대로 찾는다."""
    return _UNFINISHED.sub("", text).strip() or text.strip()


class QueryBox(QLineEdit):
    """검색 칸. 그림을 붙여 넣거나 끌어다 놓으면 글자 대신 `picture`로 알린다. 조합 중인 한글은 text()에 없으므로
    찾을 말은 query()로 읽는다."""

    picture = Signal(object)
    erased = Signal()                 # 빈 칸에서 Backspace
    composed = Signal()               # 조합 중인 글자가 바뀌었다
    started_over = Signal()           # 이어 친 것이 아니라 다른 말로 바꿨다: 칸을 비웠거나, 모두 골라 놓고 쳤거나, 앞뒤가 모두 달라졌다

    def __init__(self):
        super().__init__()
        self._composing = ""
        self._before, self._all_chosen = "", False
        self.textChanged.connect(self._changed)                  # Qt는 글이 바뀐 것을 먼저, 고른 곳이 바뀐 것을 나중에 알린다
        self.selectionChanged.connect(self._chosen)

    def _chosen(self) -> None:
        self._all_chosen = bool(self.text()) and self.selectedText() == self.text()

    def _changed(self, text: str) -> None:
        before, self._before = self._before.casefold(), text
        chosen, self._all_chosen, now = self._all_chosen, False, text.casefold()
        if before and (chosen or not now or now[0] != before[0] and now[-1] != before[-1]):
            self.started_over.emit()

    def settled(self) -> bool:
        """보이는 말이 모두 확정된 글자다. 조합 중인 글자는 아직 바뀔 수 있다."""
        return finished(self.text()) == self.query()

    def forget_undo(self) -> None:
        """실행 취소로 앞의 말이 돌아오지 않게 한다. 지금 보이는 말과 커서는 그대로다."""
        at, blocked = self.cursorPosition(), self.blockSignals(True)
        self.setText(self.text())
        self.setCursorPosition(at)
        self.blockSignals(blocked)

    def inputMethodEvent(self, event):  # noqa: N802
        before = self._composing
        # 글자가 확정되면 아래에서 textChanged가 바로 나간다: 그때 이미 새 상태여야 확정된 글자를 두 번 세지 않는다
        self._composing = event.preeditString()
        super().inputMethodEvent(event)
        if self._composing != before:
            self.composed.emit()

    def visible_text(self) -> str:
        """화면에 보이는 그대로: 조합 중인 글자까지. Qt의 커서 자리는 UTF-16 기준이라 그림 문자 뒤에서는 파이썬의 자리와 다르다."""
        text, composing = (t.encode("utf-16-le", "surrogatepass") for t in (self.text(), self._composing))
        at = 2 * self.cursorPosition()
        return (text[:at] + composing + text[at:]).decode("utf-16-le", "surrogatepass")

    def query(self) -> str:
        """찾을 말. 한글이 아닌 입력기의 조합(병음, 가나)은 전처럼 확정된 뒤에 찾는다."""
        if re.search("[가-힣]", self._composing):
            return finished(self.visible_text())
        return finished(self.text()) if self.text().strip() else ""

    def keyPressEvent(self, event):  # noqa: N802
        if event.matches(QKeySequence.StandardKey.Paste) and self.paste_picture():
            return
        if event.key() == Qt.Key.Key_Backspace and not self.visible_text():
            self.erased.emit()
        if not held_enter(event):
            super().keyPressEvent(event)

    def paste_picture(self) -> bool:
        source = picture_in(QGuiApplication.clipboard().mimeData())
        if source is None:
            return False
        self.picture.emit(source)
        return True

    def contextMenuEvent(self, event):  # noqa: N802
        menu = self.menu()
        menu.exec(event.globalPos())
        menu.deleteLater()

    def menu(self) -> QMenu:
        """Windows의 기본 메뉴. 클립보드에 그림이 있으면 '붙여넣기' 대신 '캡처 붙여 넣기'를 둔다."""
        menu = self.createStandardContextMenu()
        if picture_in(QGuiApplication.clipboard().mimeData()) is not None:
            add = QAction("캡처 붙여 넣기", menu)
            add.triggered.connect(self.paste_picture)
            old = next((action for action in menu.actions() if action.objectName() == "edit-paste"), None)
            menu.insertAction(old, add)
            if old is not None:
                menu.removeAction(old)
        return menu

    def dragEnterEvent(self, event):  # noqa: N802
        event.acceptProposedAction() if picture_in(event.mimeData()) is not None else super().dragEnterEvent(event)

    def dragMoveEvent(self, event):  # noqa: N802
        event.acceptProposedAction() if picture_in(event.mimeData()) is not None else super().dragMoveEvent(event)

    def dropEvent(self, event):  # noqa: N802
        source = picture_in(event.mimeData())
        if source is None:
            super().dropEvent(event)
            return
        event.acceptProposedAction()
        self.picture.emit(source)


class CaptureChip(Button):
    """검색 칸 앞의 캡처: 작은 그림과 ×. 누르면 지운다."""

    def __init__(self):
        super().__init__()
        self.colors = look.LIGHT
        self.image = QPixmap()
        self.setAccessibleName("캡처 지우기")
        self.setToolTip("캡처 지우기 (Backspace)")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()

    def show_image(self, image: QImage) -> None:
        self.image = QPixmap.fromImage(image)
        self.updateGeometry()
        self.setVisible(not image.isNull())

    def _picture(self) -> QSize:
        return self.image.size().scaled(QSize(*look.CHIP), Qt.AspectRatioMode.KeepAspectRatio).expandedTo(QSize(8, 8)) \
            if not self.image.isNull() else QSize(*look.CHIP)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self._picture().width() + 26, look.CHIP[1])

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        size = self._picture()
        frame = QRect(1, (self.height() - size.height()) // 2, size.width(), size.height())
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(frame, self.image)
        painter.setPen(QColor(self.colors.line))
        look.frame(painter, frame)
        painter.setPen(QColor(self.colors.ink if self.underMouse() or self.hasFocus() else self.colors.sub))
        x, y = frame.right() + 9, self.height() // 2
        for up in (1, -1):
            painter.drawLine(x, y - 4 * up, x + 8, y + 4 * up)
        if self.hasFocus():
            look.frame(painter, self.rect())


def result_row(hit, both: bool, words: list[str]) -> Row:
    """결과를 목록 한 줄로. 영상·녹음은 나온 순간을 막대로, 나머지는 찾은 문장이나 폴더를 둘째 줄에 둔다. 말한 내용으로 찾은
    영상·녹음은 그 문장도 시각과 함께 보인다."""
    path = Path(hit.path)
    moments = getattr(hit, "moments", None) or None
    captured = hit.segment == "capture" or not getattr(hit, "sure", True)
    words_held = held(hit)
    where = captured_place(hit) if captured else "" if words_held else f"{len(moments)}곳" if moments else place(hit)
    detail, marks, lead = "", None, None
    parts = getattr(hit, "parts", None)
    typed = part_words(parts) if parts else words
    dated = getattr(hit, "date", None)
    context = getattr(hit, "context", None)
    if context:
        focus = code_line(hit)
        detail = next((line.strip() for number, line in context if number == focus), context[0][1].strip())
    elif hit.excerpt:
        detail, marks = marked(hit.excerpt)
        marks = whole_numbers(detail, marks, typed)
    marks = marks or find_words(detail, typed)
    if parts:          # 발췌에는 그것을 찾은 키워드만 표시되어 있다: 나머지도 미리보기와 같은 법으로 찾는다. 좁은 줄에서 보일 곳은 원래 찾은 말이 정한다
        lead = marks[0][0] if marks else None
        marks = joined_marks([*marks, *find_written(detail, words)])
    return Row(path.name or hit.path, badge(hit.path, "folder" if getattr(hit, "is_dir", False) else hit.kind),
               " · ".join(t for t in ("이름" if getattr(hit, "named", False) else "이름·내용" if both else "", where, when_line.day(dated) if dated else "") if t), detail or str(path.parent), not detail,
               marks, moments, duration_of(hit),
               at=location(hit) if hit.segment == "speech" and detail else "", held=words_held, place=where, lead=lead)


class Notice(QWidget):
    """검색 칸 아래의 알림. 단축키를 쓸 수 없거나, 설정 파일을 읽지 못했거나 저장하지 못했을 때만 나온다. 까닭마다 한 줄이고 단추는 자기 줄에 붙는다:
    저장하지 못했다는 글 옆에 '단축키 바꾸기'가 놓이지 않는다."""
    KINDS = ("erase", "settings", "save", "hotkey")
    pressed = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("notice")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(look.PAD, 4, look.PAD - 4, 4)
        layout.setSpacing(0)
        self.rows: dict[str, tuple[QWidget, QLabel, LineButton]] = {}
        self._where: dict[str, str] = {}
        for kind in self.KINDS:
            row, text, go = QWidget(), words(), LineButton("", "")
            text.setContentsMargins(0, 3, 0, 3)
            inside = QHBoxLayout(row)
            inside.setContentsMargins(0, 0, 0, 0)
            inside.setSpacing(8)
            inside.addWidget(text, 1)
            inside.addWidget(go, 0, Qt.AlignmentFlag.AlignTop)
            on_press(go, partial(self._where.get, kind, ""), self.pressed.emit)
            row.hide()
            layout.addWidget(row)
            self.rows[kind] = row, text, go
        self.hide()

    def say(self, kind: str, text: str, where: str = "") -> None:
        """`where`: 그 일을 하러 갈 곳(start.GO). 빈 글이면 단추가 없다."""
        row, line_, go = self.rows[kind]
        line_.setText(text)
        self._where[kind] = where
        go.say(start.GO.get(where, ""))
        go.setVisible(bool(where))
        row.show()
        self.show()

    def unsay(self, kind: str) -> None:
        self.rows[kind][0].hide()
        self.setVisible(bool(self.count()))

    def count(self) -> int:
        return sum(not row.isHidden() for row, _, _ in self.rows.values())

    def text(self) -> str:
        return "\n".join(text.text() for row, text, _ in self.rows.values() if not row.isHidden())


class SearchWindow(QWidget):
    """창 하나. 작게 시작하고, 사용자가 결과를 고르면 오른쪽에 미리보기를 붙여 넓어진다(expanded)."""

    query = Signal(int, str)          # 검색 서비스로 (AI 내용 검색)
    capture_query = Signal(int, object)      # 캡처로 찾기: 붙여 넣은 그림(QImage)이나 그림 파일의 경로
    superseded = Signal(int)          # 이 번호보다 앞선 요청은 화면에 쓰지 않는다: 오래 걸리는 캡처 찾기와 엔진을 기다리는 검색을 그만두게 한다
    dated = Signal()                  # 사용자가 내용 검색 없이 찾았다(날짜와 종류뿐): 곧 또 찾을 것이다
    name_query = Signal(int, str)     # 이름 검색 서비스로 (엔진과 무관하게 늘 보낸다)
    typing = Signal()                 # 검색 칸이 바뀌었다 (아직 찾기 전이다)
    analyze = Signal(str)             # 이름 결과의 '내용 분석' (그 파일만)
    go = Signal(str)                  # 안내 옆의 단추를 눌렀다 (start.GO)
    open_settings = Signal()
    open_parts = Signal()
    hidden = Signal()                 # 창 크기·위치를 저장할 때
    shown = Signal()
    searched = Signal()               # 빈 칸에서 시작해 한 번 찾아 보았다
    _thumb_jobs = Signal(object)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("NoseOut 검색")
        self.setWindowIcon(app_icon())
        self.resize(*SMALL_SIZE)
        self.request = 0
        self.shown_request = 0
        self.engine_ready = False
        self.engine_problem: str | None = None   # 엔진 시작 실패 안내 (이름 검색은 계속된다)
        self.waking = False                      # 쓰지 않아 꺼 둔 엔진을 다시 켜는 중이다 (show_early)
        self.hits: list = []
        self.name_hits: list = []
        self.content_hits: list = []
        self.content_state = "idle"      # idle | waiting | done | error
        self.content_error = ""
        self.names_expanded = False
        self.listed_expanded = False     # 날짜와 종류가 맞는 것을 모두 펼쳤다
        self.items: list = []            # self.hits와 같은 순서의 목록 줄 (그룹 머리 줄 제외)
        self.nav: list = []              # ↑↓로 움직이는 줄: 결과 줄과 '더 보기' 줄
        self.text = ""                   # 결과를 받는 말: 보낸 검색의 말. 검색 칸은 그 뒤에 바뀌었을 수 있다
        self._asked: str | None = ""     # 마지막으로 찾은 말 (None: 그대로여도 다시 찾는다)
        self.by_user = True              # 마지막으로 보낸 검색을 사용자가 시켰는가 (_send)
        self._typing = ""                # 입력이 멎기를 기다리는 말
        self._read_as = None             # 보낸 검색의 말에서 알아들은 날짜와 종류, 나눠 찾는 법 (WhenLine.means)
        # 무엇으로 찾은 결과인가: (캡처, 말, 알아들은 것). 결과와 함께 받아 두고, 그릴 때 줄마다(INDEX 번호) 적는다
        self._names_for: tuple = (None, "", None)
        self._content_for: tuple = (None, "", None)
        self._more_to_come = 0           # 내용의 답을 일부만 받은 요청. 같은 번호로 이어서 온다(show_early, show_capture_results)
        self._found_for: dict[int, tuple] = {}
        self.capture: QImage | str | None = None     # 찾는 캡처. 이것이 있는 동안 검색 칸은 비어 있다
        self.capture_note = ""           # 캡처를 찾는 동안 하는 일, 끝난 뒤에는 찾지 못한 종류의 안내
        self.words: list[str] = []       # 노란색으로 표시할 단어
        self.narrow_words: list[str] = []        # 날짜와 종류에 맞아 찾은 결과(listed)에서는 남은 말의 단어만
        self.expanded = False            # 미리보기가 열려 있다
        self.touched = False             # 사용자가 이 검색의 결과를 고른 적이 있다
        self._let_go = False             # 골라 둔 '더 보기' 줄이 없어졌다: 다시 고를 때까지 아무것도 고르지 않아 Enter로 엉뚱한 파일이 열리지 않는다
        self.chosen_since = False        # 창을 마지막으로 부른 뒤에 골랐다 (summon)
        self.picked: str | None = None   # 사용자가 고른 결과의 경로 (다시 그려도 유지)
        self._names_due = False          # 목록에 보이는 말을 다시 보냈는데 이름의 답이 아직 오지 않았다
        self._drawn: tuple | None = None # 지금 목록의 검색어와 거기서 알아들은 날짜·종류
        self._wide_from: tuple | None = None     # 넓히기 전 자리와 넓힌 자리: 옮기지 않았으면 닫을 때 제자리로
        self._placing = False            # 창 크기를 코드가 바꾸는 중
        self._settled_at = 0.0           # 코드가 창을 놓거나 띄운 뒤 Windows가 자리를 다듬는 동안(이 시각까지)의 변화는 사용자가 한 것이 아니다
        self._placed: dict[str, list[int]] = {}
        self.adjusted: set[str] = set()  # 사용자가 옮기거나 크기를 바꾼 것 (small | large)
        self._restored: set[str] = set() # 나중에 되살린 자리(restore_geometry). 사용자가 옮기기 전에는 저장값을 그대로 둔다
        self.code_editor = ""            # 코드 결과를 열 편집기 (설정)
        self.examples: list[str] = []    # 검색 칸이 비었을 때 보일 예시 (App이 정한다)
        self.page = QWidget()            # 창에 보이는 모든 것. 아래에서 다 만든 뒤에 늘어놓는다
        self._hid: QSize | None = None   # 작은 창을 숨길 때의 크기 (showEvent)
        self._helping = False            # 목록 대신 안내와 단추를 보인다 (_place_status)
        self._left = 0                   # 화면에서 가운데(목록이나 미리보기)가 쓸 수 있는 높이
        self._least = 0                  # 아래에 줄이 있는 동안 보고 있던 결과를 지킬 목록의 높이 (_keep_chosen)
        self._using = False              # 빈 칸에서 시작한 이번 검색을 세었다
        self.index_info: dict = {}       # 색인·작업 상태 (결과 없음 안내, App._update_jobs)
        self.geometries: dict[str, list[int]] = {"small": [], "large": []}   # 창을 닫을 때 저장, 다음 실행 때 복원
        self._thumbs: dict[tuple, QPixmap | None] = {}      # 읽은 작은 그림 (None: 읽지 못했거나 읽는 중)
        self._thumb_loader = None
        self._thumb_number = 0

        # 위: 검색 칸과 파일 수
        self.chip = CaptureChip()
        self.box = QueryBox()
        self.box.setObjectName("query")
        self.box.setPlaceholderText(PLACEHOLDER)
        self.box.setToolTip("예: 해변의 강아지 사진, INV-4821, code: 재시도 대기\n화면 캡처를 붙여 넣으면(Ctrl+V) 그 장면이 나온 영상, PDF, 사진을 찾습니다.")
        self.box.setAccessibleName("검색어")
        self.box.setClearButtonEnabled(True)
        for clear in self.box.findChildren(QToolButton):        # Qt가 만든 ×에는 이름이 없다
            clear.setAccessibleName("검색어 지우기")
        self.count = QLabel()
        self.count.setObjectName("sub")
        self.note_button = LineButton("", "")    # "안내 2개": 자리가 모자라 안내를 접었을 때 파일 수 대신 보인다 (tight.Folding)
        self.note_button.low = True              # 검색 칸보다 높지 않아, 나오고 없어져도 아래가 밀리지 않는다
        self.note_button.hide()
        top = QWidget()
        top.setObjectName("top")
        top_layout = self.top = QHBoxLayout(top)
        top_layout.setContentsMargins(look.PAD, tight.TOP[tight.ALL], look.PAD, tight.TOP[tight.ALL])
        top_layout.setSpacing(look.GAP)
        top_layout.addWidget(self.chip)
        top_layout.addWidget(self.box, 1)
        top_layout.addWidget(self.count)
        top_layout.addWidget(self.note_button)
        self.when = when_line.WhenLine(FootButton("Ctrl+D", "끄기"), LineButton("", "한 문장으로 찾기"))      # 날짜와 종류로 알아들은 것, 나눠 찾았다는 것
        self.notice = Notice()
        self.notice.pressed.connect(self.go)

        # 알아들은 날짜와 종류, 종류 필터, 보기. 이 줄은 늘 같은 높이라 목록은 늘 같은 자리에서 시작한다
        self.kind_filter = Choice("파일 종류")
        self.kind_filter.addItem("모든 파일", None)
        self.kind_filter.addItem("그림·스크린샷", {"image", "screenshot"})
        for kind, label in KIND_LABELS.items():
            self.kind_filter.addItem(label, {kind})
        self.view_mode = Choice("보기")
        for key, label in VIEWS.items():
            self.view_mode.addItem(label, key)
        tools = QWidget()
        tools.setObjectName("tools")
        tools_layout = QHBoxLayout(tools)
        tools_layout.setContentsMargins(look.PAD - 4, look.BESIDE, look.PAD - 4, look.BESIDE)
        tools_layout.setSpacing(4)
        tools_layout.addWidget(self.when, 1)
        self.parts_button = FootButton("", "부품 받기…")      # FFmpeg가 없어 영상을 찾지 못했다는 안내가 있을 때만 보인다. 어느 부품인지는 그 안내에 있다
        self.parts_button.setAccessibleName("영상·녹음 읽기 부품 받기")
        self.parts_button.hide()
        tools_layout.addWidget(self.parts_button, 0, Qt.AlignmentFlag.AlignTop)
        tools_layout.addStretch(0)
        tools_layout.addWidget(self.kind_filter, 0, Qt.AlignmentFlag.AlignTop)
        tools_layout.addWidget(self.view_mode, 0, Qt.AlignmentFlag.AlignTop)
        self.more_button = FootButton("", "메뉴")        # 자리가 아주 모자라 아래의 단추 줄까지 접었을 때만 보인다
        self.more_button.hide()
        tools_layout.addWidget(self.more_button, 0, Qt.AlignmentFlag.AlignTop)

        # 가운데: 결과(목록이나 격자)와 미리보기
        self.list = ResultList()
        self.list.setAccessibleName("검색 결과")
        self.grid = ResultList(tiles=True)
        self.grid.setAccessibleName("검색 결과")
        self.views = QStackedWidget()
        self.views.addWidget(self.list)
        self.views.addWidget(self.grid)
        self.preview = Preview()
        self.preview_area = QScrollArea()        # 화면이 낮으면 미리보기를 스크롤해 본다
        self.preview_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self.preview_area.setWidgetResizable(True)
        self.preview_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.preview_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.preview_area.setWidget(self.preview)        # 여기서 보이라고 한다
        self.preview.media.each.row_chosen.connect(self._see_word)
        self.preview.hide()
        self.preview_area.hide()
        body = self.body = QHBoxLayout()
        body.setSpacing(0)
        self.empty = start.EmptyView(Link)       # 결과가 없을 때의 안내와 단추, 예시
        self.empty.pressed.connect(self.go)
        self.empty.chosen.connect(self.fill)
        body.addWidget(self.views, 2)
        self.empty_area = scrolling(self.empty)
        self.empty_area.hide()
        body.addWidget(self.empty_area, 2)
        self.notes = tight.Notes()               # 자리가 모자랄 때 접어 둔 안내
        body.addWidget(self.notes.area, 2)
        self.recent = recent.Recent()            # 최근 검색어: 메모리에만 있다
        self.recents = recent.RecentView()
        self.recents.chosen.connect(self.fill)
        self.recents.erase.connect(self.forget_recent)
        body.addWidget(self.recents.area, 2)
        self._dwell = QTimer(self)               # 결과를 이만큼 두고 보면 찾은 말이다
        self._dwell.setSingleShot(True)
        self._dwell.setInterval(round(recent.SECONDS * 1000))
        self._dwell.timeout.connect(partial(self._note_searched, False))
        self._tell = QTimer(self)                # 결과가 가라앉으면 화면 읽기 프로그램에 수를 알린다
        self._tell.setSingleShot(True)
        self._tell.setInterval(TELL_MS)
        self._tell.timeout.connect(self._tell_results)
        self._told: tuple | None = None
        self._dwelling = self._rendered = ""     # 두고 보는 말과, 지금 목록을 그린 말
        self._dwell_left = 0                     # 창을 숨겨 멈춘 동안: 더 볼 시간(ms)
        self._ripe: tuple[str, bool] | None = None       # 찾은 말이 될 만한데 아직 조합 중인 말. 글자가 확정되면 담는다 (recent.Recent.add)
        self._named = -1                         # 이름의 답이 온 마지막 요청
        body.addWidget(self.preview_area, 3)

        # 안내 문구: 목록이 비었으면 그 자리에, 아니면 목록 아래에 (_place_status)
        self.status = StatusLine()
        self.status.setObjectName("status")
        self.status.setContentsMargins(look.PAD, 6, look.PAD, 6)

        # 지금 읽는 진행과, 부품을 받을지 묻는 줄
        self.jobs = start.JobsLine(LineButton("", ""))
        self.jobs.pressed.connect(self.go)
        self.ask = start.AskLine(LineButton("", "출처와 라이선스"), LineButton("", "나중에"), LineButton("", "받기"))
        self.update_line = updates.UpdateLine(LineButton)      # 새 버전 알림

        # 아래: 할 수 있는 일
        self.open_button = FootButton("Enter", "열기")
        self.reveal_button = FootButton("Ctrl+Enter", "폴더에서 보기")
        self.analyze_button = FootButton("", "내용도 읽기")
        self.analyze_button.setToolTip("이 파일 하나만 내용까지 읽습니다. 폴더의 다른 파일은 읽지 않습니다.")
        self.analyzable = lambda hit: False      # 앱이 정한다: 분석 범위 밖이고 분석할 수 있는 이름 결과인가
        self.indexed = lambda hit: False         # 앱이 정한다: 내용 색인에 아직 있는 파일인가
        self.settings_button = FootButton("", "설정…")
        self.menu_button = FootButton("", "메뉴")
        self.close_button = FootButton("Esc", "미리보기 닫기")
        self.close_button.hide()
        foot = QWidget()
        foot.setObjectName("foot")
        foot.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        foot_layout = QVBoxLayout(foot)
        foot_layout.setContentsMargins(look.PAD - 4, look.BESIDE, look.PAD - 4, look.BESIDE)
        self.foot = Flow(self.open_button, self.reveal_button, self.analyze_button, right=(self.settings_button, self.menu_button, self.close_button))
        foot_layout.addLayout(self.foot)
        self.foot_buttons = (self.open_button, self.reveal_button, self.analyze_button, self.settings_button,
                             self.menu_button, self.close_button)

        # 색은 page 안에만 건다: 설정 창은 이 창을 부모로 두지만 page 밖이라 바뀌지 않는다
        self.page.setObjectName("page")
        layout = QVBoxLayout(self.page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(top)
        layout.addWidget(self.notice)
        layout.addWidget(tools)
        layout.addLayout(body, 1)
        layout.addWidget(self.status)
        layout.addWidget(self.jobs)
        layout.addWidget(self.ask)
        layout.addWidget(self.update_line)
        layout.addWidget(foot)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.page)
        self._set_buttons(None)
        self.folding = tight.Folding(self)       # 화면이 작으면 덜 중요한 것을 접는다
        self.status.said.connect(self._place_status)              # 모두 제자리에 붙은 뒤에: 그 전에 보이라고 하면 저 혼자 창이 된다
        self.status.quiet("내용으로 찾을 준비를 하는 중…")

        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(250)
        self.debounce.timeout.connect(self._send_typed)
        # 새 결과가 금방 오면 이전 결과에서 한 번에 바꾼다: 글자마다 목록이 비었다 차지 않는다
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(HOLD_MS)
        self._hold.timeout.connect(self._show_waiting)
        self.box.textChanged.connect(self._typed)
        self.box.composed.connect(self._typed)
        self.box.started_over.connect(self._started_over)
        self.box.picture.connect(self.set_capture)
        self.box.erased.connect(self.clear_capture)
        self.chip.clicked.connect(self.clear_capture)
        for changed in (self.box.textChanged, self.box.composed, self.box.picture, self.box.erased, self.chip.clicked):
            changed.connect(lambda *_: self.typing.emit())
        self.setAcceptDrops(True)
        self.box.returnPressed.connect(self.open_selected)
        for view in (self.list, self.grid):
            view.itemActivated.connect(lambda *_: self.open_selected())
            view.picked.connect(self.pick)
            view.stepped.connect(self.move_selection)
            view.verticalScrollBar().valueChanged.connect(lambda _: self._thumb_timer.start())
        self.list.currentRowChanged.connect(self._list_selected)
        self.grid.currentRowChanged.connect(self._grid_selected)
        self.view_mode.currentIndexChanged.connect(self._view_changed)
        self.kind_filter.currentIndexChanged.connect(self._filter_changed)
        self.preview.open_requested.connect(self.open_selected)
        self.open_button.clicked.connect(self.open_selected)
        self.analyze_button.clicked.connect(self._analyze_clicked)
        self.reveal_button.clicked.connect(self.reveal_selected)
        self.settings_button.clicked.connect(self.open_settings)
        self.parts_button.clicked.connect(self.open_parts)
        self.close_button.clicked.connect(self.close_preview)
        self.update_line.left.connect(self.box.setFocus)
        self.lines = (self.jobs, self.ask, self.update_line)
        self._chosen_was = (0, False)        # 아래의 줄이 바뀌기 전: 고른 결과가 보였으면 그때의 목록 높이, 통째로 보일 자리를 지킬 것인가
        for line in self.lines:
            line.moving.connect(self._note_chosen)
            line.moved.connect(self._keep_chosen)
        self.when.switched.connect(self._send)
        for keys, action in (("Ctrl+D", self.when.switch), ("Ctrl+Return", self.reveal_selected), ("Ctrl+Enter", self.reveal_selected),
                             ("Escape", self.escape), ("Ctrl+V", self.box.paste_picture), ("Ctrl+P", self.preview.media.toggle),
                             ("Alt+Right", lambda: self.preview.media.step(1)),
                             ("Alt+Left", lambda: self.preview.media.step(-1))):
            QShortcut(QKeySequence(keys), self, action).setAutoRepeat(action not in (self.reveal_selected, self.escape))
        self.box.installEventFilter(self)
        self.page.installEventFilter(self)
        self._thumb_timer = QTimer(self)
        self._thumb_timer.setSingleShot(True)
        self._thumb_timer.setInterval(60)
        self._thumb_timer.timeout.connect(self._ask_thumbs)
        # PySide가 먼저 지우지 않게 붙들어 둔다 (look.high_contrast)
        self._hints = QGuiApplication.styleHints()
        self._accessibility = self._hints.accessibility()
        self._hints.colorSchemeChanged.connect(self.restyle)
        self._accessibility.contrastPreferenceChanged.connect(self.restyle)
        self.uses = uses.Uses(self)              # 오른쪽 클릭 메뉴, 끌어다 놓기, Ctrl+C
        self.restyle()

    # 모양

    def restyle(self, *_args) -> None:
        """밝게·어둡게·고대비가 바뀔 때."""
        self.colors = look.current()
        self.page.setFont(look.font())
        self.status.setFont(look.font(look.SMALL))
        self.page.setStyleSheet(look.sheet(self.colors))
        for widget in (*self.page.findChildren(FootButton), self.kind_filter, self.view_mode, self.chip):
            widget.colors = self.colors
            widget.update()
        self.when.paint_with(self.colors)
        self.preview.paint_with(self.colors)
        self.uses.close_menu()                   # 열린 메뉴는 앞의 색과 크기 그대로다
        self.folding.dress()
        self._repaint_rows()
        self.make_room()

    def _repaint_rows(self) -> None:
        for view in (self.list, self.grid):
            view.paint_with(self.colors, self.touched)

    def _place_status(self) -> None:
        """안내 문구를 둘 곳. 목록 위에는 두지 않는다: 글이 길어지거나 없어질 때마다 목록이 움직인다. 누를 것이 있으면 목록 대신 EmptyView를 보인다."""
        empty, idle = not self.list.count(), not self.text and self.capture is None
        text, go = (self.status.text(), self.status.go) if self.status.loud else ("", "")
        if idle and not text and self.index_info.get("nothing"):
            text, go = "찾을 폴더를 아직 고르지 않았습니다.", "folders"
        examples = self.examples if idle else []
        helping = empty and bool(go or examples)
        if helping:
            self.empty.say(text, go, examples)
            if any(view.hasFocus() for view in (self.list, self.grid)):
                self.box.setFocus()
        for view in (self.list, self.grid):
            view.say(text if empty and not helping else "")
        if self.recents.rows and not self.idle():
            self.recents.empty()
        self._helping = helping
        self.status.setVisible(self.status.loud and not empty)
        self.show_body()
        self.make_room()

    def show_body(self) -> None:
        """가운데에 보일 것 하나: 접어 둔 안내, 최근 검색어, 결과가 없을 때의 안내, 목록. 미리보기는 그 옆에 두고, 자리가 좁으면 목록 대신 보인다."""
        notes, recalling = self.folding.reading, bool(self.recents.rows)
        plain = not notes and not recalling
        preview = self.expanded and not notes
        self.notes.area.setVisible(notes)
        self.recents.area.setVisible(recalling and not notes)
        self.empty_area.setVisible(plain and self._helping)
        self.views.setVisible(plain and not self._helping and not (preview and self._alone()))
        self.preview_area.setVisible(preview)

    def _alone(self) -> bool:
        """화면이 목록과 미리보기를 나란히 둘 만큼 넓지 않다."""
        return self.screen_area()[2] < look.PREVIEW_LEAST + look.px(look.LIST_LEAST)

    def grid_fits(self) -> bool:
        """격자의 첫 줄이 온전히 보일 높이가 된다."""
        return self.folding.level != tight.LEAST or self._left >= look.tile()[1]

    def choose_view(self) -> None:
        self.views.setCurrentWidget(self.grid if self.view_mode.currentData() == "grid" and self.grid_fits() else self.list)

    def idle(self) -> bool:
        """찾을 것이 아직 없다: 예시를 보이는 자리다."""
        return self.capture is None and not self.box.visible_text().strip()

    # 최근 검색어 (recent.py)

    def open_recent(self) -> bool:
        """빈 검색 칸에서 ↓. 찾은 말이 아직 없으면 아무 일도 없다."""
        if not self.idle() or not len(self.recent):
            return False
        self.folding.read(False)
        self.recents.open(self.recent.texts())
        self._place_status()
        return True

    def close_recent(self) -> bool:
        if not self.recents.rows:
            return False
        self.recents.empty()
        self._place_status()
        return True

    def forget_recent(self) -> None:
        self._dwell.stop()
        self._dwelling, self._dwell_left, self._ripe = "", 0, None
        self._told = None                    # 읽어 준 말도 잊는다
        self.recent.clear()
        self.box.forget_undo()
        self.close_recent()

    def _started_over(self) -> None:
        self.when.start_over()
        self.recent.settle()

    def _look_on(self, watching: bool) -> None:
        """결과를 두고 보는 시간은 창이 보이는 동안만 센다."""
        if not watching and self._dwell.isActive():
            self._dwell_left = max(1, self._dwell.remainingTime())
            self._dwell.stop()
        elif watching and self._dwell_left:
            self._dwell.start(self._dwell_left)
            self._dwell_left = 0

    def _note_searched(self, used: bool = True) -> None:
        """지금 말이 찾은 말이 되었다: 결과를 골랐거나 열었거나(`used`) 한동안 보고 있다. 저절로 다시 찾은 것과 아직 답이 없는 말은 세지 않는다."""
        if self.capture is None and self.hits and self.text and self.text == self._rendered == self.box.query() and (used or self.isVisible()):
            if self.box.settled():
                self.recent.add(self.text, used)
            else:
                self._ripe = self.text, used

    def _tell_results(self) -> None:
        """결과가 몇 개인지 한 번 읽어 준다. 치는 동안과 답이 마저 오기를 기다리는 동안에는 말하지 않고, 같은 검색의 같은 말은 되풀이하지 않는다.
        저절로 다시 찾아 수가 달라진 것도 말하지 않는다: 사용자가 부르지 않은 말이 읽던 것을 끊는다."""
        if self.debounce.isActive() or not self.isVisible() or self.idle() or not self.by_user \
                or self.content_state == "waiting" and self.engine_ready and not self.waking \
                or self.capture is None and self._named != self.request:         # 이름과 날짜의 답이 아직 오지 않았다: 수가 바뀐다
            return
        said = f"{self.count.text()}를 찾았습니다." if self.hits else self.status.text()
        if self.hits and self.content_state in ("waiting", "error"):
            said = f"{said} {self.status.text()}"
        told = self.capture or self.text, self.when.meant, said         # 나누고 잇거나 조건을 뺀 것은 같은 말이어도 다른 검색이다
        if said and told != self._told:
            self._told = told
            controls.announce(self.box, said)

    def offer_examples(self, examples: list[str]) -> None:
        self.examples = examples
        self._place_status()

    def fill(self, example: str) -> None:
        """예시를 눌렀다: 검색 칸에 넣고 바로 찾는다."""
        self.box.setText(example)
        self.box.setFocus()
        self._send()

    # 검색

    def _next_request(self) -> None:
        self.parts_button.hide()
        self.request += 1
        self.superseded.emit(self.request)

    def _typed(self, *_args) -> None:
        if self.capture is not None:
            if not self.box.visible_text():
                return
            self._drop_capture()       # 글로 찾기 시작했다
        if self.recents.rows:
            self._place_status()       # 다른 말을 치기 시작했다: 최근 검색어를 닫는다
        query = self.box.query()
        self.folding.read(False)
        self.recent.typed(self.box.visible_text())
        if self._ripe is not None and (self._ripe[0] != query or self.box.settled()):
            if self._ripe[0] == query:
                self.recent.add(*self._ripe)
            self._ripe = None
        if query != self._typing or not self.debounce.isActive():
            self._typing = query
            self.debounce.start()

    def _send_typed(self) -> None:
        """입력이 멎었다. 찾을 말과 그것을 찾는 법이 그대로면(조합하던 글자가 확정됐을 뿐이면) 다시 찾지 않는다."""
        query = self.box.query()
        if self.capture is None and query == self._asked and self.when.means(query) == self._read_as and self.content_state != "error":
            return
        self._send()

    def set_capture(self, source) -> None:
        """그림을 붙여 넣거나 끌어다 놓았다."""
        self._drop_capture()
        self.capture = source
        self.box.blockSignals(True)
        self.box.clear()
        self.box.blockSignals(False)
        self.box.setPlaceholderText("")
        self.box.setAccessibleDescription("캡처한 그림으로 찾는 중입니다. 글자를 입력하면 캡처를 지웁니다.")
        self.box.setFocus()
        self._send()

    def clear_capture(self) -> None:
        if self.capture is not None:
            self._drop_capture()
            self.box.setFocus()
            self._send()

    def _drop_capture(self) -> None:
        self._next_request()
        self._asked = None
        self.capture, self.capture_note = None, ""
        self.touched, self.picked, self._let_go = False, None, False
        self.chip.show_image(QImage())
        self.box.setPlaceholderText(PLACEHOLDER)
        self.box.setAccessibleDescription("")

    def show_capture(self, request: int, image: QImage) -> None:
        if request == self.request and self.capture is not None:
            self.chip.show_image(image)

    def show_capture_results(self, request: int, hits: list, note: str, done: bool) -> None:
        """찾는 동안 여러 번 온다. `note`: 지금 하는 일, 끝났으면 찾지 못한 종류의 안내."""
        if request != self.request or self.capture is None:
            return
        self.shown_request = request
        self.capture_note = note
        self.content_state = "done" if done else "waiting"
        if done or hits != self.content_hits:
            self._take_content(request, hits, (self.capture, "", None), partial=not done)
            self._render()
        else:
            self._say_capture()

    def show_capture_error(self, request: int, message: str) -> None:
        if request != self.request or self.capture is None:
            return
        if not self.chip.isVisibleTo(self):       # 그림을 읽지 못했다: 보여 줄 것도, 다시 찾을 것도 없다
            self._drop_capture()
        self.content_hits, self.content_state, self.content_error = [], "error", message
        self._render()
        self.status.setText(message)

    def _say_capture(self) -> None:
        count = len(self.content_hits)
        self.parts_button.setVisible(self.content_state == "done" and captures.NO_FFMPEG in self.capture_note)
        if self.content_state == "error":
            self.status.setText(self.content_error)
        elif self.content_state != "done":
            self.status.setText((self.capture_note or "캡처를 여는 중") + "…" + (f" 지금까지 {count}개" if count else ""))
        elif not count:
            note = " ".join(t for t in (self.capture_note, content_note(self.index_info)) if t)
            self.status.setText("이 캡처와 같은 장면이나 쪽을 찾지 못했습니다." + (f" {note}" if note else ""))
        else:
            sure = any(hit.sure for hit in self.content_hits)
            text = f"결과 {count}개" if sure else f"비슷한 것 {count}개를 찾았습니다. 같은 장면인지는 확실하지 않습니다"
            say = self.status.quiet if sure and not self.capture_note else self.status.setText
            say(f"{text} · {self.capture_note}" if self.capture_note else text)

    def dragEnterEvent(self, event):  # noqa: N802
        if picture_in(event.mimeData()) is not None:
            event.acceptProposedAction()

    def dropEvent(self, event):  # noqa: N802
        source = picture_in(event.mimeData())
        if source is not None:
            event.acceptProposedAction()
            self.set_capture(source)

    def _send(self, asked: bool = True) -> None:
        """`asked`: 사용자가 찾았다. 아니면 색인이나 범위가 바뀌어 창에 있는 말로 저절로 다시 찾는 것이다(SearchService.search). 사용자가 찾은 것의
        답을 아직 기다리고 있었으면 이것이 그 답이 된다."""
        self.by_user = asked or self.debounce.isActive() or self.by_user and self.content_state == "waiting"
        text = self.box.query()
        self._next_request()
        self.debounce.stop()
        self._hold.stop()
        self._tell.stop()                    # 앞 검색의 수를 말하지 않는다
        self._asked = text if self.capture is None else None
        self.when.hear(text if self.capture is None else "")
        as_before, self._read_as = self.when.meant == self._read_as, self.when.meant
        if self.capture is not None:
            self.names_expanded = self.listed_expanded = self._names_due = False
            self.name_hits, self.content_hits, self.content_error, self.capture_note = [], [], "", ""
            self.text, self.content_state, self.waking = "", "waiting", False
            self._render()
            self.capture_query.emit(self.request, self.capture)
            return
        if text and not self._using:
            self.searched.emit()
        self._using = bool(text)
        self.content_error, self._names_due = "", bool(text) and (text, self._read_as) == self._drawn
        if text != self.text or not as_before:       # 새 검색: 처음 상태로 돌아간다. 같은 검색을 다시 보내면 새 답이 올 때까지 결과와 고른 줄을 지킨다
            self.names_expanded = self.listed_expanded = False
            self.name_hits, self.content_hits = [], []
            self.touched, self.picked, self._let_go = False, None, False
        if not text:
            self.content_state = "idle"
            self.show_results(self.request, "", [])
            return
        # 이름 검색은 AI 엔진 시작·실패·버전 불일치·색인 진행과 상관없이 바로 보낸다
        self.text = text
        self.name_query.emit(self.request, text)
        if self.when.reading is not None and not self.when.reading.rest:
            self.content_state, self.waking = "done", False      # 날짜와 종류뿐이다: 내용으로 찾을 말이 없어 엔진을 기다리지 않는다
            if self.by_user:
                self.dated.emit()
            if not self.hits:
                self.status.setText("찾는 중…")
            return
        if not self.engine_ready:
            self.content_state = "error" if self.engine_problem else "waiting"
            self.content_error = self.engine_problem or ""
            self.status.setText(f"{self.engine_problem} 이름 일치만 찾습니다." if self.engine_problem
                                else "내용으로 찾을 준비를 하는 중… 준비되면 바로 찾습니다. 이름 일치는 먼저 보여 줍니다.")
            return
        self.content_state = "waiting"
        if self.hits:
            self._hold.start()
        else:
            self.status.setText("찾는 중…")
        self.query.emit(self.request, text)

    def _show_waiting(self) -> None:
        """내용 결과가 늦는다: 이전 결과를 그만 보이고 먼저 온 이름 결과를 보인다."""
        self._render()
        if not self.name_hits:
            self.status.setText("찾는 중…")

    def engine_is_ready(self, message: str) -> None:
        """처음 켜졌거나 색인이 바뀌었다: 창에 있는 말로 다시 찾는다."""
        self.engine_ready, self.engine_problem = True, None
        if self.capture is not None:       # 캡처 찾기는 이 엔진을 기다리지 않는다. 캡처의 안내와 오류도 그대로다
            return
        self.waking, self.content_error = False, ""
        self.say_ready(message)
        if self.box.query():
            self._send(asked=False)

    def engine_is_awake(self) -> None:
        """꺼 둔 엔진이 켜졌다. 켜지 못했다는 안내로 끝난 검색이 화면에 있으면 다시 찾는다. 답을 이미 보이고 있으면 아무 일도 없다."""
        if self.capture is None and self.box.query() and self.content_state == "error":
            self._send(asked=False)

    def say_ready(self, message: str) -> None:
        """찾을 준비가 됐다. 찾을 수 있는 파일의 수는 말하지 않아도 된다: 문제가 있을 때만 보인다."""
        if message.startswith(READY):
            self.status.quiet(message)
        else:
            self.status.setText(message)

    def show_results(self, request: int, text: str, hits: list) -> None:
        """내용(AI) 결과. 순서·위치(쪽·시점·줄)는 받은 그대로 보인다."""
        if request < self.request:          # 더 최근 검색이 있다
            return
        self._hold.stop()
        self.shown_request, self.waking, self.content_error = request, False, ""
        self._take_content(request, hits, (None, text, self._read_as))
        self.content_state = "done" if text else "idle"
        self.text = text
        self._render()

    def show_early(self, request: int, text: str, hits: list) -> None:
        """한동안 쓰지 않아 꺼 둔 엔진을 켜는 동안, 쓴 글자가 그대로 든 내용을 먼저 보인다. 뜻까지 찾은 답은 show_results로 이어서 온다."""
        if request < self.request or text != self.text:
            return
        self._hold.stop()
        self.waking, self.content_state = True, "waiting"
        self._take_content(request, hits, (None, text, self._read_as), partial=True)
        self._render()

    def _take_content(self, request: int, hits: list, found_for: tuple, partial: bool = False) -> None:
        """내용의 답을 받는다. 보고 있는 줄은 답이 이어서 와도 잃지 않는다: 글자로 먼저 찾은 것이 뜻까지 찾은 답의 순위 밖이어도, 분석이 끝나
        저절로 다시 찾은 답에서 밀려났어도(색인에서 지워진 것은 놓는다) 고른 줄은 같은 묶음의 그 차례에 남는다. 다른 줄의 차례는 받은 그대로다."""
        shown = next((hit for hit in self.hits if _key(hit) == self.picked), None) if self.picked else None
        at = next((i for i, hit in enumerate(self.content_hits) if hit is shown), None)
        hits = list(hits)
        if at is not None and found_for == self._content_for:
            listed = getattr(shown, "listed", False)        # 날짜와 종류가 맞는 것과 아닌 것은 따로 보인다

            def beside(some: list) -> list[int]:
                return [i for i, hit in enumerate(some) if getattr(hit, "listed", False) == listed]

            now = [i for i, hit in enumerate(hits) if _key(hit) == self.picked]
            same = next((i for i in now if i in beside(hits)), None)
            stays = None
            if same is not None:
                stays = hits.pop(same)
            elif not now and (request == self._more_to_come or self.indexed(shown)):
                stays = shown
            if stays is not None:
                places = beside(hits)
                places.append(places[-1] + 1 if places else 0 if listed else len(hits))
                hits.insert(places[min(len(beside(self.content_hits[:at])), len(places) - 1)], stays)
        self.content_hits, self._content_for, self._more_to_come = hits, found_for, request if partial else 0

    def show_name_results(self, request: int, text: str, hits: list) -> None:
        if request < self.request or text != self.text:
            return
        self.name_hits, self._names_for = list(hits), (None, text, self._read_as)
        self._names_due, self._named = False, request
        if not self._hold.isActive():
            self._render()

    def refresh_names(self) -> None:
        """이름 목록이 커밋되면(등록 중·감시 반영) 보낸 검색의 이름만 다시 찾는다. 요청 번호는 그대로라 내용 결과는 남는다.
        그 뒤에 입력한 말은 여기서 찾지 않는다: 아직 보내지 않은 검색이라 곧 새 번호로 나간다."""
        if self.text and code_files.query_text(self.text) is None:
            self.name_query.emit(self.request, self.text)

    def refresh_contents(self) -> None:
        """새로 읽은 것이 찾을 수 있게 됐다. 내용으로 찾은 것이 없던 검색이면 다시 찾는다: 시작하자마자 친 말의 결과가 저절로 나온다.
        이미 나온 결과는 보는 사이에 바꾸지 않는다."""
        if self.text and self.engine_ready and self.capture is None and self.content_state == "done" and not self.content_hits \
                and not (self.when.reading is not None and not self.when.reading.rest):
            self.query.emit(self.request, self.text)

    def _render(self) -> None:
        text, selected = self.text, self.current_hit()
        # 고른 줄은 결과가 더 와도 지킨다. 아직 고르지 않았으면 Enter로 열리는 것은 늘 첫 결과다
        keep = self.picked or (_key(selected) if selected is not None and self.touched else None)
        reading, meant = self.when.reading, self.when.meant
        on_more = self.list.currentItem().data(INDEX) if self.list.currentItem() is not None and self.touched else None
        on_more = on_more if on_more in (MORE, MORE_LISTED) else None

        def row_in(groups: list[Group]) -> int:
            return next((i for i, h in enumerate(hit for group in groups for hit in group.hits) if _key(h) == keep), -1)

        groups, both = self._groups(reading, on_more)
        found = row_in(groups)
        for folded in ("names_expanded", "listed_expanded"):
            if keep is not None and found < 0 and not getattr(self, folded) and any(group.hidden for group in groups):
                setattr(self, folded, True)            # 고른 줄이 '더 보기' 뒤로 접힌다
                wider, in_both = self._groups(reading)
                found = row_in(wider)
                if found < 0:
                    setattr(self, folded, False)
                else:
                    groups, both = wider, in_both
        if self.picked is not None and found < 0:
            if self._drawn == (text, meant) and (self._names_due or self.content_state == "waiting"):
                # 같은 검색을 다시 하는 중이라 아직 오지 않은 답에 있을 수 있다. 빠졌는지 알 때까지 지금 목록과 미리보기를 그대로 둔다
                if self.capture is not None:
                    self._say_capture()
                return
            self.touched, self.picked = False, None      # 고른 파일이 결과에서 빠졌거나, 이전 검색의 목록에서 고른 것이다
        self.hits = [hit for group in groups for hit in group.hits]
        self._rendered = text
        if not self.hits or self.capture is not None or text != self._dwelling:
            self._dwell.stop()
            self._dwelling, self._dwell_left = "", 0
            if self.hits and self.capture is None and text and self.by_user:
                self._dwelling, self._dwell_left = text, round(recent.SECONDS * 1000)
                self._look_on(self.isVisible())
        names = {id(hit) for hit in self.name_hits}
        self._found_for = {i: self._names_for if id(hit) in names else self._content_for for i, hit in enumerate(self.hits)}
        for group in groups:
            if group.hidden:             # '더 보기' 줄은 그 묶음의 줄들이 찾아온 말의 것이다: 내용이 먼저 왔으면 이름의 답을 기다리지 않는다
                told = {self._names_for if id(hit) in names else self._content_for for hit in group.hits}
                self._found_for[group.more] = told.pop() if len(told) == 1 else self._names_for
        self.words = search_words(text)
        self.narrow_words = search_words(reading.rest) if reading is not None else self.words
        view = self.views.currentWidget()
        in_sight = self._in_sight(view)
        top = view.visualItemRect(view.currentItem()).top() if in_sight and self.touched and self._drawn == (text, meant) else None
        again, self._drawn = self._drawn == (text, meant), (text, meant)
        scrolled = [view.verticalScrollBar().value() for view in (self.list, self.grid)]
        self._drop_thumb_jobs()
        # 줄 목록을 먼저 비운다: 격자를 지우는 동안 격자가 옛 줄 번호로 선택 신호를 보내면 이미 지운 목록 줄을 고르려 했다
        self.items, self.nav = [], []
        self.grid.clear()
        self.list.clear()
        code = code_files.query_text(text)
        for group in groups:
            if group.title:
                self.list.add(Row(group.title), HEAD)
            for hit in group.hits:
                row = result_row(hit, _key(hit) in both, self._preview_words(hit) if getattr(hit, "parts", None) else self._words_for(hit))
                row.thumb = self._thumbs.get(thumb_key(hit))
                tip = f"{hit.path}\n{kind_label(hit)}" + (f", {place(hit)}" if place(hit) else "") + (f"\n{row.held}" if row.held else "")
                item = self.list.add(row, len(self.items), tip)
                self.items.append(item)
                self.nav.append(item)
                self.grid.add(replace(row, right=group.apart) if group.apart else row, len(self.items) - 1, tip)
            if group.hidden:
                self.nav.append(self.list.add(Row(group.more_title), group.more))

        content = self.content_hits
        total = len({_key(hit) for hit in self.name_hits + content})
        name_count = total - len(content)
        self.count.setText(f"파일 {total:,}개" if total else "")
        if self.capture is not None:
            self._say_capture()
        elif self.waking and self.content_state == "waiting":
            self.status.setText("뜻으로 찾기를 준비하는 중…" + (" 글자가 그대로 든 것을 먼저 보입니다." if self.hits else ""))
        elif content and self.content_state == "error":      # 꺼 둔 엔진을 켜지 못했다: 쓴 글자로 찾은 것만 있다
            self.status.setText(self.content_error or "내용 검색을 쓸 수 없습니다")
        elif content and code is not None:
            self.status.quiet(f"코드 결과 {len(content)}개")
        elif reading is not None and self.hits:
            if self.content_state == "error":
                self.status.setText(self.content_error or "내용 검색을 쓸 수 없습니다")
            else:
                self.status.quiet(" · ".join(group.title for group in groups if group.title) or f"결과 {total}개")
        elif content:
            self.status.quiet(f"이름 일치 {name_count}개 · 내용 결과 {len(content)}개" if name_count
                              else f"결과 {len(content)}개")
        elif code == "":
            self.status.setText("'code:' 뒤에 찾을 코드를 이름이나 설명으로 쓰세요. (예: code: retry with backoff)")
        elif code is not None:
            if self.content_state == "done":
                self.status.setText("찾은 코드가 없습니다.", go="" if self.index_info.get("code") else "code")
        elif name_count:
            tail = {"waiting": "내용은 찾는 중…" if self.engine_ready else "내용은 찾을 준비를 하는 중…",
                    "error": self.content_error or "내용 검색을 쓸 수 없습니다"}.get(self.content_state, "내용 결과 없음")
            if self.content_state == "done" and self.index_info.get("running"):
                tail += " (아직 읽는 중)"
            self.status.setText(f"이름 일치 {name_count}개 · {tail}", loud=self.content_state != "waiting")       # 기다리는 중인 것은 제목 줄에도 있다
        elif self.content_state == "done" or not text:
            self.status.setText(self.empty_text() if text else "", go=self.empty_go() if text else "")
        # 이름 결과를 보다가 내용 결과가 도착해도 고른 줄과 보던 자리를 유지한다
        more = next((item for item in self.nav if item.data(INDEX) == on_more), None) if on_more is not None else None
        if on_more is not None and more is None and self.hits:
            self.touched, self._let_go = False, True
        if self._let_go:
            self.list.setCurrentItem(None)
            self.grid.setCurrentItem(None)
        elif self.hits:
            self._select(max(found, 0))
        if more is not None:
            self.list.setCurrentItem(more)
            found = max(found, 0)
        self._repaint_rows()
        self._place_status()
        self._set_buttons(self.current_hit())
        for bar, value in zip((self.list.verticalScrollBar(), self.grid.verticalScrollBar()), scrolled):
            bar.setValue(value if found >= 0 or again else 0)
        if found >= 0 and top is not None:
            view.keep_at(view.currentItem(), top)           # 위에 줄이 늘거나 줄어도 보던 줄은 화면의 그 자리에 있다
        elif found >= 0 and in_sight and not self._in_sight(view):
            view.scrollToItem(view.currentItem())
        self.show_row()
        self._tell.start()
        if self.expanded:
            if self.picked is None:
                self.preview.clear()
            elif found >= 0:
                self.preview.show_hit(self.hits[found], self._preview_words(self.hits[found]))
        self._thumb_timer.start()

    def _groups(self, reading: when_what.Reading | None, kept: int | None = None) -> tuple[list[Group], set[str]]:
        """(목록의 묶음들, 이름과 내용이 모두 맞은 파일). `kept`: 골라 둔 '더 보기' 줄."""
        waiting = {"waiting": "찾는 중…" if self.engine_ready and not self.waking else "찾을 준비를 하는 중…",
                   "error": "사용할 수 없음"}.get(self.content_state)
        if reading is not None:
            opened = {MORE} if self.names_expanded else set()
            if self.listed_expanded or self.views.currentWidget() is self.grid:          # 격자에는 '더 보기'가 없다
                opened.add(MORE_LISTED)
            groups = arranged(reading, self.name_hits, self.content_hits, opened, self.content_state == "waiting", self.when.partial(),
                              kept)
            if groups and waiting and not self.content_hits:
                groups.append(Group(f"내용 · {waiting}", []))
            return groups if self.name_hits or self.content_hits else [], \
                {_key(hit) for hit in self.name_hits} & {_key(hit) for hit in self.content_hits}
        names_shown, content, both, hidden = merge(self.name_hits, self.content_hits, self.names_expanded, kept == MORE)
        groups = [Group(f"이름 일치 · {len(names_shown) + hidden}개", names_shown, hidden, MORE,
                        f"이름 일치 {hidden}개 더 보기 (Enter)")] if names_shown else []
        if content or names_shown and waiting:
            label = "코드" if code_files.query_text(self.text) is not None else "내용"
            title = f"{label} · {len(content)}개" if content else f"{label} · {waiting}"
            groups.append(Group(title if names_shown else "", content))       # 내용 결과뿐이면 제목 줄 없이 바로 보인다
        return groups, both

    def _words_for(self, hit) -> list[str]:
        if getattr(hit, "parts", None):          # 나온 키워드의 단어만
            return part_words(hit.parts)
        return self.narrow_words if getattr(hit, "listed", False) else self.words

    @staticmethod
    def _in_sight(view) -> bool:
        """고른 줄이 지금 화면에 보인다."""
        item = view.currentItem()
        return item is not None and view.viewport().rect().intersects(view.visualItemRect(item))

    def empty_text(self) -> str:
        note = content_note(self.index_info) if self.engine_ready else ""
        if self.index_info.get("names_busy"):
            note += (" " if note else "") + "파일 이름을 아직 모으는 중입니다."
        partial = "파일 날짜를 확인하는 중이라 아직 일부입니다." if self.when.partial() else ""
        if self.when.reading is not None and not self.when.reading.rest:
            note = self.when.nothing()
        note = " ".join(t for t in (note, partial) if t)
        return f"맞는 파일이 없습니다. {note}" if note else "맞는 파일이 없습니다."

    def empty_go(self) -> str:
        """결과가 없을 때 옆에 둘 단추: 내용으로 찾을 폴더를 고르지 않았으면 그것이 까닭이다."""
        only_listed = self.when.reading is not None and not self.when.reading.rest
        return "" if only_listed or self.index_info.get("scope", True) or self.index_info.get("searchable") is None else "folders"

    # 고르기와 미리보기

    def pick(self) -> None:
        """사용자가 지금 줄을 골랐다: 미리보기를 연다. 검색 결과가 저절로 뜬 것만으로는 부르지 않는다."""
        if self.list.currentItem() is not None and self.views.currentWidget() is self.list \
                and self.list.currentItem().data(INDEX) in (MORE, MORE_LISTED):
            self.touched, self.picked, self.chosen_since, self._let_go = True, None, True, False
            self._repaint_rows()
            if self.expanded:
                self.preview.clear()
            return
        hit = self.current_hit()
        if hit is not None:
            self.open_preview()
            self.choose(hit)

    def choose(self, hit) -> None:
        """이 결과를 고른 줄로 둔다. 미리보기가 열려 있으면 함께 바뀌고, 닫혀 있으면 열지 않는다(메뉴를 열거나 끌 때 창이 넓어지지 않게)."""
        row = self.row_of(hit)
        if row is None:
            return
        hit = self.hits[row]
        self._select(row)
        self.touched, self.picked, self.chosen_since, self._let_go = True, _key(hit), True, False
        self._note_searched()
        self._repaint_rows()
        if self.expanded:
            self.preview.show_hit(hit, self._preview_words(hit))

    def row_of(self, hit) -> int | None:
        """이 결과가 지금 있는 줄. 다시 찾으면 같은 파일도 새 결과로 온다: 그때는 같은 파일의 줄이다. 없어졌으면 None."""
        same = [i for i, one in enumerate(self.hits) if one is hit] or [i for i, one in enumerate(self.hits) if _key(one) == _key(hit)]
        return same[0] if same else None

    def _preview_words(self, hit) -> list[str]:
        """검색어 단어에, 발췌에서 표시된 글자를 더한다: 어미가 달라도("running"과 "run") 실제로 맞은 단어가 표시된다."""
        out = self._words_for(hit)
        for found in [hit, *(part.hit for part in getattr(hit, "parts", ()) if part.hit is not None)]:
            text, marks = marked(found.excerpt or "")
            out = [*out, *(text[start:start + size] for start, size in marks)]
        return list(dict.fromkeys(out))

    def move_selection(self, step: int) -> None:
        """↑↓. 아직 고르지 않았으면 Enter로 열릴 줄(첫 결과)부터 고른다."""
        if not self.nav:
            return
        self.folding.read(False)
        if self.views.currentWidget() is self.grid:
            row = self.grid.currentRow() + (step if self.touched else 0)
            self._select(max(0, min(len(self.hits) - 1, row)))
        else:
            # 목록: 결과 줄과 '더 보기' 줄 사이를 움직인다(그룹 머리 줄은 건너뛴다)
            current = self.list.currentItem()
            at = next((i for i, item in enumerate(self.nav) if item is current), 0) + (step if self.touched else 0)
            at = max(0, min(len(self.nav) - 1, at))
            self.list.setCurrentItem(self.nav[at])
            if at == 0:
                self.list.scrollToTop()          # 첫 줄 위의 묶음 제목까지 보이게
                self.show_row()
        self.pick()

    def _select(self, row: int) -> None:
        self.list.setCurrentItem(self.items[row])
        self.grid.setCurrentRow(row)

    def _chosen_place(self) -> tuple[QRect, QRect]:
        """고른 결과의 자리와 목록에서 보이는 자리."""
        view = self.views.currentWidget()
        return view.visualItemRect(view.currentItem()) if view.currentItem() else QRect(), view.viewport().rect()

    def _note_chosen(self) -> None:
        place, shown = self._chosen_place()
        seen = place.intersects(shown)
        self._chosen_was = shown.height() if seen else 0, shown.contains(place) or seen and self.views.currentWidget() is self.list

    def _keep_chosen(self) -> None:
        """아래의 줄 때문에 목록이 짧아져도 보고 있던 결과가 가려지지 않게 한다. 화면 밖에 있던 것은 따라가지 않는다."""
        if not self.isVisible():
            return
        (height, keep), (place, _) = self._chosen_was, self._chosen_place()
        self._least = place.height() if keep and self._line_shown() else 0
        for _ in range(2):                   # 줄이 자기 폭을 알아야 높이를 정한다
            for line in self.lines:
                line.layout().activate()
            self.make_room()
            self.layout().activate()
            self.page.layout().activate()
        place, shown = self._chosen_place()
        if shown.height() < height and place.bottom() > shown.bottom():
            view = self.views.currentWidget()
            view.scrollTo(view.currentIndex())

    def _line_shown(self) -> bool:
        return not self.folding.level and any(not line.isHidden() for line in self.lines)

    def _first_height(self) -> int:
        """첫 결과가 이름까지 온전히 보일 높이. 목록은 묶음의 제목 줄까지 더한다(제목이 있고 없고에 따라 창이 커지지 않게 늘 같은 높이다)."""
        if self.views.currentWidget() is self.grid:
            return look.tile()[1]
        said = bool(self.hits) and bool(self.items[0].data(ROW).at)
        return look.row_height(look.HEAD) + look.row_height(look.ROW_SAID if said else look.ROW)

    def show_row(self) -> None:
        """목록이 묶음의 제목과 한 줄을 함께 보일 만큼 높지 않으면 제목보다 고른 줄을 보인다."""
        view, item = self.list, self.list.currentItem()
        room = view.viewport().height()
        if item is None or room >= look.row_height(look.HEAD) + look.row_height(look.ROW):
            return
        place = view.visualItemRect(item)
        if place.top() < 0 or place.bottom() >= room:
            view.scrollToItem(item, view.ScrollHint.EnsureVisible if place.height() <= room else view.ScrollHint.PositionAtTop)

    def foot_height(self, width: int) -> int:
        """아래 단추 줄의 높이."""
        return self.foot.heightForWidth(width - 2 * (look.PAD - 4)) + 2 * look.BESIDE

    def line_least(self) -> int:
        """쉼표로 나눠 찾았을 때 검색 칸 아래의 줄이 잘리지 않을 창의 폭. 작은 화면에서 접었는지와 상관없이 같다 (tight.Folding.settle)."""
        line = self.when.least()
        beside = [one.sizeHint().width() + 4 for one in (self.parts_button, self.kind_filter, self.view_mode) if one is not self.parts_button or not one.isHidden()]
        return line and line + sum(beside) + 2 * (look.PAD - 4)

    def _see_word(self, line: QRect) -> None:
        """↑↓로 고른 키워드의 줄. 낮은 화면에서는 줄들의 자리가 미리보기를 스크롤해야 나온다."""
        bar = self.preview.media.each
        middle = bar.mapTo(self.preview, line.center())
        self.preview_area.ensureVisible(middle.x(), middle.y(), 0, line.height())

    def make_room(self) -> None:
        """첫 결과 하나가 온전히 보이고 아래의 단추와 글이 잘리지 않을 만큼의 크기를 지킨다. 창이 그보다 작으면 모자란 만큼 커진다. 화면보다 커지지는 않는다:
        아주 작은 화면이면 아래 단추의 단축키를 적지 않고, 그래도 모자라면 다음 줄로 넘기고, 덜 중요한 것부터 접는다(tight.Folding)."""
        if not self.isVisible():             # 보일 때 한 번 한다 (showEvent)
            return
        wide, tall = tight.room(self.screen_area())
        shown = [button for button in self.foot_buttons if not button.isHidden()]
        full = sum(button.full_width() + 8 for button in shown) - 8 + 2 * (look.PAD - 4)
        least = min(max(full, self.line_least()), wide)
        if self.page.minimumWidth() != least:
            self.page.setMinimumWidth(least)
        for button in self.foot_buttons:
            if button.tight != (full > max(self.page.width(), self.page.minimumWidth())):
                button.tight = not button.tight
                button.updateGeometry()
                button.update()
        width, body = self.page.width(), self.body
        width_then = max(width, self.page.minimumWidth())
        self.open_button.parentWidget().setMinimumHeight(self.foot_height(width_then))
        self.folding.settle(width_then, tall)
        low = partial(tight.least_of, width=width)
        self._left = max(1, tall - low(self.page.layout()) + low(body))
        if self.folding.level == tight.LEAST and self.views.currentWidget() is self.grid and not self.grid_fits():
            self.choose_view()
        inside = tight.tall_of(self.preview, self.preview_area.width() if self.expanded else look.PREVIEW_LEAST)
        for area, least in ((self.views, max(self._least, self._first_height())), (self.preview_area, inside),
                            (self.empty_area, tight.tall_of(self.empty, width)), (self.notes.area, tight.tall_of(self.notes, width)),
                            (self.recents.area, self.recents.least())):
            least = min(max(least, self._first_height()), self._left)       # 무엇을 보이든 같은 높이라, 바꿔 보여도 창이 밀리지 않는다
            if area.minimumHeight() != least:
                area.setMinimumHeight(least)
                body.invalidate()            # 쪽의 배치 안에 든 배치는 Qt가 다음 차례에야 다시 잰다
        need = min(low(self.page.layout()), tall)
        if self.page.minimumHeight() != need:
            self.page.setMinimumHeight(need)

    def screen_area(self) -> tuple[int, int, int, int]:
        """창이 가장 많이 걸친 화면의 작업 영역."""
        mine = self.geometry()
        return max(screen_rects(), key=lambda area: (lambda both: both.width() * both.height())(QRect(*area).intersected(mine)))

    def _stay_on_screen(self, before: QSize) -> None:
        """아래 줄이 나오거나 글자가 커져 창이 `before`에서 더 커졌다. 그래서 화면 밖으로 나가게 됐으면 그만큼 옮긴다. 이미 화면 밖에 걸쳐 둔 창은 사용자가
        그렇게 둔 것이라 옮기지 않는다. 가로와 세로를 따로 본다: 옆으로 조금 걸쳐 두었어도 아래로 커진 만큼은 올린다."""
        was, now = ([*self.x_y(), size.width(), size.height()] for size in (before, self.size()))
        had, to = (prefs.fit_rect(rect, screen_rects(), SMALL_SIZE) for rect in (was, now))
        rect = list(now)
        for side in (0, 1):
            if (had[side], had[side + 2]) == (was[side], was[side + 2]):
                rect[side], rect[side + 2] = to[side], to[side + 2]
        if rect != now:
            self._place(rect)

    def open_preview(self) -> None:
        if self.expanded:
            return
        self._remember_geometry()
        self.folding.read(False)
        self.expanded = True
        if self.windowState() == Qt.WindowState.WindowNoState:
            home = self.geometry()
            small = [home.x(), home.y(), home.width(), home.height()]
            wide, tall = (self.geometries["large"] or [0, 0, *LARGE_SIZE])[2:]
            rect = prefs.fit_rect([small[0], small[1], max(wide, small[2] + look.PREVIEW_LEAST), max(tall, small[3])],
                                  screen_rects(), LARGE_SIZE)
            self._place(rect)
            self._wide_from = (small, rect[:2])
        self.preview.show()
        self.close_button.show()
        self.show_body()
        self.make_room()

    def close_preview(self) -> None:
        """미리보기를 닫고 다시 작게. 검색어, 고른 줄, 목록 위치는 그대로다."""
        if not self.expanded:
            return
        if self.preview.isAncestorOf(QApplication.focusWidget() or self):
            self.box.setFocus()
        self._remember_geometry()
        self.preview.clear()
        self.preview.hide()
        self.preview_area.hide()
        self.close_button.hide()
        if not self.isVisible():
            self.page.setMinimumSize(0, 0)     # 숨기는 중이라 아래에서 다시 재지 않는다. 다음에 보일 때 잰다 (showEvent)
        self.body.invalidate()
        for widget in (self.close_button.parentWidget(), self.page, self):
            widget.layout().invalidate()       # 미리보기가 있을 때의 최소 크기를 버려야 원래 크기까지 작아진다
            widget.layout().activate()
            if widget is self.page:
                self.make_room()
        self.expanded = False
        self.show_body()
        if self.windowState() == Qt.WindowState.WindowNoState and self._wide_from is not None:
            small, placed = self._wide_from
            if (self.x_y()) != tuple(placed):       # 넓은 동안 옮겼으면 옮긴 자리에서 작아진다
                small = [*self.x_y(), *small[2:]]
                if "large" in self.adjusted:
                    self.adjusted.add("small")
                    self._restored.discard("small")
            small = list(prefs.fit_rect(small, screen_rects(), SMALL_SIZE))
            self._place(small)
            self.geometries["small"] = small
        self._wide_from = None

    def escape(self) -> None:
        if not self.close_recent() and not self.folding.read(False):
            self.close_preview() if self.expanded else self.hide()

    # 창 크기·위치: 작을 때와 넓을 때를 따로 저장한다. 모니터 구성이 바뀌어 저장한 자리가 화면 밖이면 보이는 곳으로 옮긴다.

    def x_y(self) -> tuple[int, int]:
        return self.geometry().x(), self.geometry().y()

    def _place(self, rect) -> None:
        self._placing = True
        self._settled_at = time.monotonic() + SETTLE_SECONDS
        try:
            self.setGeometry(*rect)
        finally:
            self._placing = False
        self._note_placed()

    def _note_placed(self) -> None:
        g = self.geometry()
        self._placed["large" if self.expanded else "small"] = [g.x(), g.y(), g.width(), g.height()]

    def apply_geometry(self) -> None:
        """시작할 때: 저장한 작은 창의 자리. 사용자가 바꾸지 않은 옛 기본 크기는 새 기본 크기로."""
        for name, new in (("small", SMALL_SIZE), ("large", LARGE_SIZE)):
            rect = self.geometries.get(name)
            if rect and rect[2:] in OLD_SIZES:
                self.geometries[name] = [*rect[:2], *new]
        saved = self.geometries.get("small")
        if saved:
            self._place(prefs.fit_rect(saved, screen_rects(), SMALL_SIZE))
        else:
            self.resize(*SMALL_SIZE)

    def restore_geometry(self, saved: dict[str, list[int]]) -> None:
        """이미 띄운 뒤에 설정을 되살렸을 때: 사용자가 옮기지 않은 것은 저장해 둔 자리로 돌린다."""
        self._restored = {name for name in saved if name not in self.adjusted}
        self.geometries.update({name: list(saved[name]) for name in self._restored})
        if "small" in self._restored and self.geometries["small"]:
            if not self.expanded:
                self.apply_geometry()
            elif self._wide_from is not None:      # 미리보기를 닫을 때 돌아갈 자리
                self._wide_from = (list(self.geometries["small"]), self._wide_from[1])

    def put_geometry(self, small: list[int], large: list[int]) -> None:
        """설정에서 크기와 자리를 정했다. 비었으면 기본 크기로 화면 가운데에 둔다."""
        self.close_preview()
        self.geometries = {"small": small, "large": large}
        self._restored = set()
        self._place(prefs.fit_rect(small, screen_rects(), SMALL_SIZE))

    def _remember_geometry(self, hiding: bool = False, changed: bool = False) -> None:
        # 숨기는 중(hideEvent)에는 isVisible이 이미 거짓이다: 옮기지 않고 닫아도 지금 자리를 남긴다
        if (hiding or self.isVisible()) and not self._placing and self.windowState() == Qt.WindowState.WindowNoState:
            g, name = self.geometry(), "large" if self.expanded else "small"
            now = [g.x(), g.y(), g.width(), g.height()]
            if time.monotonic() < self._settled_at:
                self._placed[name] = now
            elif changed and now != self._placed.get(name):      # 창이 옮겨졌다는 이벤트가 왔다
                self.adjusted.add(name)
                self._restored.discard(name)
            if name not in self._restored:
                self.geometries[name] = now

    def moveEvent(self, event):  # noqa: N802
        super().moveEvent(event)
        self._remember_geometry(changed=True)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        # 내용이 다 들어갈 가장 작은 크기까지 커졌다: 사용자가 끈 것이 아니라 아래에 줄이 나와 밀린 것이다
        old = event.oldSize()
        pushed = self.isVisible() and not self._placing and self.windowState() == Qt.WindowState.WindowNoState \
            and (old.height() < self.height() <= self.minimumHeight() or old.width() < self.width() <= self.minimumWidth())
        self._remember_geometry(changed=not pushed)
        self.make_room()
        if pushed:
            self._stay_on_screen(old)
        self._thumb_timer.start()

    def showEvent(self, event):  # noqa: N802
        self._settled_at = time.monotonic() + SETTLE_SECONDS
        self.make_room()
        super().showEvent(event)
        if self.isVisible() and self.windowState() == Qt.WindowState.WindowNoState:
            self.layout().activate()
            _, _, wide, tall = self.screen_area()
            if self.width() > wide or self.height() > tall:        # 숨어 있는 동안 화면이 작아졌다
                self._place(prefs.fit_rect([*self.x_y(), self.width(), self.height()], screen_rects(), SMALL_SIZE))
            elif self._hid is not None:
                self._stay_on_screen(self._hid)  # 숨어 있는 동안 글자가 커졌거나 줄이 생겨 커졌다
        if "small" not in self.adjusted:
            self._note_placed()
        self._look_on(True)
        self.update_line.refresh()
        self.shown.emit()

    def hideEvent(self, event):  # noqa: N802
        self._look_on(False)
        if not event.spontaneous():     # 최소화(시스템이 숨김)는 크기·위치를 바꾸지 않는다
            self._remember_geometry(hiding=True)
            self._hid = None if self.expanded else self.size()
            self.close_preview()        # 재생을 멈추고 파일을 놓는다. 다음에는 작게 열린다
            self._drop_thumb_jobs()
            self.update_line.put_away()
            self.close_recent()
        super().hideEvent(event)
        self.hidden.emit()

    def _view_changed(self, *_args) -> None:
        row = self._current_row()
        self.choose_view()
        self._least = 0
        if 0 <= row < len(self.hits):
            self._select(row)
        if self.when.reading is not None and not self._hold.isActive():
            self._render()               # 격자에서는 날짜가 맞는 것을 접지 않는다
        self.make_room()
        self._thumb_timer.start()

    def set_dating(self, dating: bool) -> None:
        """이름 목록이 파일의 날짜를 채우기 시작했거나(아직 일부라고 알린다) 다 채웠다: 만든 날로 찾은 것은 이름도 내용도 달라진다."""
        filled, self.when.dating = self.when.dating and not dating, dating
        if self.when.reading is None or not self.when.reading.dated:
            return
        if filled:
            self._asked = None
            if not self.debounce.isActive():         # 입력하는 중이면 곧 새로 찾는다
                self._send(asked=False)
        elif not self._hold.isActive():
            self._render()

    def _filter_changed(self, *_args) -> None:
        self.invalidate_results()
        self._send()

    def invalidate_results(self) -> None:
        self._next_request()
        self._asked = None
        if self.capture is not None:
            self.debounce.start()        # 바뀐 범위로 다시 찾는다
        self.name_hits, self.content_state = [], "idle"
        self.touched, self.picked, self._let_go = False, None, False
        self.show_results(self.request, "", [])

    # 작은 그림: 보이는 줄만 다른 스레드에서 읽는다

    def _drop_thumb_jobs(self) -> None:
        """읽는 중이거나 기다리는 것을 버린다. 읽지 못한 표시로 남기지 않아 다음에 보일 때 다시 읽는다."""
        self._thumb_number += 1
        self._thumb_timer.stop()
        if self._thumb_loader is not None:
            self._thumb_loader.latest = self._thumb_number
        self._thumbs_asked: set = set()

    def _ask_thumbs(self) -> None:
        view = self.views.currentWidget()
        if not self.isVisible() or not self.hits:
            return
        shown = view.viewport().rect()
        rows = [(i, self.hits[i]) for i in range(len(self.hits))
                if (self.items[i] if view is self.list else self.grid.item(i)) is not None
                and shown.intersects(view.visualItemRect(self.items[i] if view is self.list else self.grid.item(i)))]
        for _, hit in rows:
            key = thumb_key(hit, view is self.grid)
            if key is None or key in self._thumbs or key in self._thumbs_asked:
                continue
            if self._thumb_loader is None:
                self._thumb_loader = Loader()
                self._thumb_thread = start_thread(self, self._thumb_loader)
                self._thumb_loader.latest = self._thumb_number
                self._thumb_jobs.connect(self._thumb_loader.load)
                self._thumb_loader.ready.connect(self._thumb_ready)
            self._thumbs_asked.add(key)
            self._thumb_jobs.emit(Job(self._thumb_number, "still" if hit.kind == "video" else "picture", hit.path,
                                      QSize(*look.TILE_PICTURE) * 2, second=key[1], key=key))

    def _thumb_ready(self, answer) -> None:
        if len(self._thumbs) > 400:
            self._thumbs.clear()
        pixmap = QPixmap.fromImage(answer.image) if answer.image is not None else None
        self._thumbs[answer.job.key] = pixmap
        for i, hit in enumerate(self.hits):
            if pixmap is not None and thumb_key(hit) == answer.job.key:
                for item in (self.items[i], self.grid.item(i)):
                    row = item.data(ROW)
                    row.thumb = pixmap
                    item.setData(ROW, row)
        for view in (self.list, self.grid):
            view.viewport().update()        # 같은 Row를 다시 넣은 것이라 목록은 바뀐 줄 모른다

    def show_error(self, request: int, message: str) -> None:
        """내용 검색의 문제(엔진 시작 실패 -1, 버전이 다른 색인 등). 이름 결과는 그대로 둔다. 지금 화면의 검색에 대한 것만 보인다: 켜 둔 적이 있는
        엔진을 다시 켜다 난 일(-1)은, 그것을 기다리는 검색이 화면에 있을 때만이다."""
        if request == -1 and not self.engine_ready:
            self.engine_problem = message
        if self.capture is not None:
            return
        if request == -1 and self.engine_ready and not (self.box.query() and (self.waking or self.content_state == "waiting")):
            return
        self.waking = self.waking and request == -1      # -1: 켜지 못해 다시 해 보는 중이다
        if request == -1 or request >= self.request:
            if self.box.query() and self.content_state in ("waiting", "error"):
                self._hold.stop()
                self.content_state, self.content_error = "error", message
                self._render()
            self.status.setText(f"이름 일치 {len(self.name_hits)}개 · {message}" if self.name_hits else message)

    @staticmethod
    def _row(item) -> int:
        value = item.data(INDEX) if item is not None else None
        return value if isinstance(value, int) else HEAD

    def _list_selected(self, _row: int) -> None:
        row = self._row(self.list.currentItem())
        if row >= 0:
            self.grid.setCurrentRow(row)
        self._set_buttons(self.current_hit())

    def _grid_selected(self, row: int) -> None:
        if 0 <= row < len(self.items):      # 다시 그리는 중(줄 목록이 아직 비어 있음)에는 건너뛴다
            self.list.setCurrentItem(self.items[row])
        self._set_buttons(self.current_hit())

    def _analyze_clicked(self) -> None:
        row = self._usable_row()
        if row is not None and row >= 0 and self.analyzable(self.hits[row]):
            self.analyze.emit(self.hits[row].path)

    def _set_buttons(self, hit) -> None:
        for button in (self.open_button, self.reveal_button):
            button.setEnabled(hit is not None)
        shown = hit is not None and self.only_shown(hit)           # 프로그램과 바로 가기: Enter도 Ctrl+Enter도 폴더에서 보인다
        if (word := "폴더에서 보기" if shown else "열기") != self.open_button.word:
            self.open_button.say(word)
        self.reveal_button.setVisible(not shown)
        can = hit is not None and bool(self.analyzable(hit))
        self.analyze_button.setEnabled(can)
        self.analyze_button.setVisible(can)

    def _current_row(self) -> int:
        """지금 줄의 번호(results.INDEX)."""
        return self._row(self.views.currentWidget().currentItem())

    def current_hit(self):
        row = self._current_row()
        return self.hits[row] if 0 <= row < len(self.hits) else None

    def set_view(self, view: str) -> None:
        self.view_mode.setCurrentIndex(max(0, self.view_mode.findData(view)))

    def forget(self) -> None:
        """저장된 내용을 모두 지운다: 찾은 말과 최근 검색어, 결과, 작은 그림, 미리보기(재생 중인 영상도)를 비운다."""
        self.close_preview()
        self.preview.clear()
        self._drop_capture()
        self._drop_thumb_jobs()
        self._thumbs.clear()
        self.box.clear()
        self._send()
        self.forget_recent()

    def shutdown(self, until: float | None = None) -> bool:
        """앱을 끝낼 때: 미리보기와 작은 그림을 읽던 스레드를 끝낸다. `until`(time.monotonic, 없으면 5초 뒤)까지 모두 끝나면 True."""
        until = time.monotonic() + 5 if until is None else until
        self._drop_thumb_jobs()
        if self._thumb_loader is not None:
            self._thumb_thread.quit()
        ended = self.preview.shutdown(until)
        return (self._thumb_loader is None or end_thread(self._thumb_thread, until)) and ended

    # 결과 열기

    def _usable_row(self) -> int | None:
        """지금 줄의 번호. 그 줄이 지금 검색 칸의 말(이나 캡처)로 찾은 것이 아니면 None: 파일에 무언가 하는 길은 모두 여기를 지난다.
        입력한 직후나 새 결과를 기다리는 동안에는 화면에 이전 줄이 남아 있다. 말이 같아도 그 말의 날짜가 달라졌으면(자정이 지난 "오늘",
        끄거나 켠 뒤) 다른 검색이다. 그때는 아무것도 열지 않고, 아직 보내지 않은 검색이면 기다리지 않고 바로 보낸다."""
        row = self._current_row()
        return row if self.means(self._found_for.get(row)) else None

    def means(self, found_for: tuple | None) -> bool:
        """이것으로 찾은 결과(_found_for의 값)가 지금 검색 칸의 말로 찾은 것인가 (_usable_row)."""
        query, (capture, text, read_as) = self.box.query(), found_for or (None, None, None)
        if self.capture is not None:
            return capture is self.capture
        now = self.when.means(query)
        if capture is None and (text, read_as) == (query, now):
            return True
        if query != self._asked or now != self._read_as:
            self._send()
        return False

    def open_selected(self) -> None:
        row = self._usable_row()
        if row in (MORE, MORE_LISTED):             # '더 보기' 줄
            opened = "names_expanded" if row == MORE else "listed_expanded"
            self._drawn = None                     # 펼친 목록은 처음부터 보인다
            if self.text == self.box.query():
                setattr(self, opened, True)
                self._render()
            else:                                  # 다른 말을 보냈다가 되돌아왔다: 그때 비운 이름 결과를 다시 받아 펼친다
                self._send()
                setattr(self, opened, True)
            return
        if row is not None:
            self.open_hit(self.hits[row])

    def target(self, hit) -> tuple[int | None, float | None]:
        """이 결과를 열 자리 (쪽, 초): 미리보기가 지금 보이는 곳이다. 재생하거나 옮겼으면 시간 막대가 가리키는 시각, 키워드의 줄을 눌러 다른 쪽을
        보고 있으면 그 쪽. 미리보기에 없으면 처음 보일 곳이다. Enter와 메뉴가 함께 쓴다."""
        if self.preview.hit is not hit:
            return open_target(hit)
        page, seconds = open_target(self.preview.spot or hit)
        media = self.preview.media
        return page, media.bar.position if hit.kind in TIMED and media.used else seconds       # 이름만 맞은 영상도 옮긴 뒤에는 옮긴 곳에서

    @staticmethod
    def only_shown(hit) -> bool:
        """열지 않고 탐색기에서 위치만 보이는 결과인가: 프로그램, 스크립트, 바로 가기. 코드 검색 결과(code:)는 편집기나 메모장의 그 줄에서
        연다(실행하지 않는다)."""
        return not getattr(hit, "is_dir", False) and opener.is_executable(hit.path) \
            and (hit.kind != "code" or getattr(hit, "source", "") == "name")

    def open_hit(self, hit, at: tuple[int | None, float | None] | None = None) -> None:
        """결과 하나를 연다. `at`: (쪽, 초). 없으면 미리보기가 보이는 자리 (target)."""
        page, seconds = self.target(hit) if at is None else at
        self._note_searched()
        try:
            if getattr(hit, "status", None) == "unavailable":
                self.status.setText("이 파일이 있는 폴더를 지금 열 수 없습니다(드라이브를 뺐거나 이름이 바뀜). "
                                    "다시 열리면 목록도 맞춰집니다.")
                return
            if getattr(hit, "is_dir", False):
                opener.open_folder(hit.path)
                self.status.setText(f"폴더를 열었습니다: {Path(hit.path).name}")
                return
            if self.only_shown(hit):
                note = opener.reveal(hit.path)
                self.status.setText(note or f"실행할 수 있는 파일이라 열지 않고 위치를 보여 줍니다: {Path(hit.path).name}")
                return
            if hit.kind == "code":
                # 코드는 편집기의 그 줄에서. 연결 프로그램으로 열면 스크립트가 실행될 수 있어 쓰지 않는다.
                line = code_line(hit)
                note = opener.open_code(hit.path, line, self.code_editor)
                self.status.setText(note or f"열었습니다: {Path(hit.path).name}" + (f" ({line}번째 줄)" if line else ""))
                return
            note = opener.open_result(hit.path, page, seconds)
            self.status.setText(note or f"열었습니다: {Path(hit.path).name}")
        except FileNotFoundError:
            self.status.setText(TOO_LONG if scope.too_long(hit.path) else
                                "파일이 더 이상 없습니다(옮겨졌거나 지워짐). 다시 읽으면 목록에서 빠집니다.")
        except opener.Misread:
            self.status.setText(uses.NOTES[uses.ODD])
        except OSError as error:
            log.exception("open failed")
            self.status.setText(f"파일을 열지 못했습니다: {error.strerror or '알 수 없는 오류'}")

    def reveal_selected(self) -> None:
        row = self._usable_row()
        if row is not None and row >= 0:
            self.reveal_hit(self.hits[row])

    def reveal_hit(self, hit) -> None:
        self._note_searched()
        try:
            if note := opener.reveal(hit.path):
                self.status.setText(note)
        except opener.Misread:
            self.status.setText(uses.NOTES[uses.ODD])
        except FileNotFoundError:
            self.status.setText(TOO_LONG if scope.too_long(hit.path) else "파일이 더 이상 없습니다(옮겨졌거나 지워짐).")
        except OSError:
            log.exception("reveal failed")
            self.status.setText("탐색기를 열지 못했습니다. 다시 시도하세요.")

    # 키보드: 검색 칸에서 ↑↓로 결과를 고른다 (원본 패널과 같음)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.box and event.type() == QEvent.Type.KeyPress and not self.hits and self._recent_key(event):
            return True
        if watched is self.box and event.type() == QEvent.Type.KeyPress and self.hits \
                and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and not event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.move_selection(1 if event.key() == Qt.Key.Key_Down else -1)
            return True
        if watched is self.page and event.type() == QEvent.Type.LayoutRequest:
            self.make_room()
        return super().eventFilter(watched, event)

    def _recent_key(self, event) -> bool:
        """최근 검색어를 열고, 고르고, 찾는 키. 첫 줄에서 ↑를 누르면 닫는다."""
        key, held = event.key(), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if held:
            return False
        if not self.recents.rows:
            return key == Qt.Key.Key_Down and self.open_recent()
        if key == Qt.Key.Key_Up and self.recents.at == 0:
            return self.close_recent()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self.recents.move(self.recents.at + (1 if key == Qt.Key.Key_Down else -1))
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.recents.press()
            return True
        return False

    def summon(self) -> None:
        self.uses.close_menu()
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            hotkey.bring_to_front(int(self.winId()))
        self.box.setFocus()
        self.box.selectAll()
        self.uses.greeted, self.chosen_since = True, False
        if self.capture is None and self.when.stale(self.box.query()):
            self._send()

    def closeEvent(self, event):  # noqa: N802
        # 창을 닫아도 트레이에서 계속 돈다. 끝내려면 트레이 메뉴의 '종료'.
        event.ignore()
        self.hide()


# 설정 창의 묶음 넷: 폴더, 영상·녹음, 일반, 상태. 바꾸면 바로 저장하고, 가끔 쓰는 것은 묶음마다 '고급'에 접어 둔다.


WILL_ERASE = "설정 창을 닫으면 읽어 둔 내용도 지웁니다."
WILL_ERASE_NAMES = "설정 창을 닫으면 모아 둔 이름도 지웁니다."


class PathSection(QWidget):
    """폴더(나 파일) 목록 하나: 제목, 한 줄 설명, 목록, 넣고 빼는 단추, 안 된 까닭, 되돌리기.

    뺀 것은 설정 창을 닫을 때까지 마지막 것부터 하나씩 되돌릴 수 있다. 그동안은 찾은 것에만 나오지 않고, 저장된 이름과 내용은 창을 닫을 때
    지운다(App._settle_scope). 그래서 되돌려도 다시 읽지 않는다."""

    changed = Signal(list)

    def __init__(self, title: str, note: str, nothing: str, add: QPushButton | None, remove: QPushButton, paths: list[str], what: str = "폴더"):
        """`what`: 목록에 든 것을 부르는 말 (뺐다고 알릴 때)."""
        super().__init__()
        self.what = what
        self.fate: Callable[[str], str] = lambda path: ""        # 뺀(제외 목록이면 넣은) 것의 저장된 내용이 어떻게 되는지 알리는 말
        self.list = PathList(title, nothing)
        self.list.show_paths(paths)
        self.add_button, self.remove_button, self.busy = add, remove, False
        self.problem = words()
        self.problem.hide()
        self.undo = UndoLine()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, look.GAP)
        layout.setSpacing(6)
        layout.addWidget(heading(title))
        if note:
            layout.addWidget(words(note, sub=True))
        layout.addWidget(self.list)
        layout.addLayout(buttons(*(b for b in (add, remove) if b is not None)))
        layout.addWidget(self.problem)
        layout.addWidget(self.undo)
        self.list.itemSelectionChanged.connect(self.enable)
        self.list.remove.connect(remove.click)
        remove.clicked.connect(self.take)
        self.enable()

    def paths(self) -> list[str]:
        return self.list.paths()

    def enable(self, busy: bool | None = None) -> None:
        """busy: 파일을 읽는 동안에는 넣고 빼지 못한다."""
        self.busy = self.busy if busy is None else busy
        if self.add_button is not None:
            self.add_button.setEnabled(not self.busy)
        self.remove_button.setEnabled(not self.busy and bool(self.list.selectedItems()))

    def show_paths(self, paths: list[str]) -> None:
        self.list.show_paths(paths)
        self._tell()
        self.enable()

    def _has(self, path: str) -> bool:
        return any(scope.same(path, one) for one in self.paths())

    def put(self, path: str) -> bool:
        self.trouble(None)
        self.list.add(path)
        self.changed.emit(self.paths())
        self._tell()
        return self._has(path)                 # 저장하지 못했으면 App이 목록을 되돌렸다

    def take(self) -> None:
        chosen = self.list.selectedItems()
        if not chosen or self.busy:
            return
        self.trouble(None)
        path, row = chosen[0].text(), self.list.row(chosen[0])
        self.list.takeItem(row)
        # 알리기 전에 적어 둔다: 듣는 쪽이 되돌릴 수 있는 것을 묻는다(FoldersDialog.removed). 저장하지 못했으면 App이 목록을 되돌리고, 목록에 다시
        # 있는 것은 되돌릴 것에서 빠진다(_tell)
        self.undo.offer(self._removed_text(path), partial(self._bring_back, path, row), self.list, path, self.fate(path))
        self.changed.emit(self.paths())
        self._tell()
        if self.list.count():
            self.list.setCurrentRow(min(row, self.list.count() - 1))

    def _removed_text(self, path: str) -> str:
        path = path.rstrip("\\/")
        drive = not os.path.basename(path)
        name = f"{path.rstrip(':')} 드라이브" if drive else f"{os.path.basename(path)} {self.what}"
        return f"{name}{'를' if drive or self.what == '폴더' else '을'} 뺐습니다."

    def gone(self) -> list[str]:
        """빼서 되돌릴 수 있는 것."""
        return [one.what for one in self.undo.done if not self._has(one.what)]

    def _tell(self) -> None:
        self.undo.keep(lambda one: not self._has(one.what))

    def _bring_back(self, path: str, row: int) -> bool:
        """`path` 하나만 있던 자리에 다시 넣는다. 그 사이에 더하거나 뺀 것은 그대로다."""
        now = self.paths()
        self.trouble(None)
        self.changed.emit([*now[:row], path, *now[row:]])
        return self._has(path)

    def trouble(self, text: str | None) -> None:
        """넣거나 빼지 못한 까닭."""
        self.problem.setText(text or "")
        self.problem.setVisible(bool(text))

    def forget(self) -> None:
        self.undo.drop()
        self.trouble(None)


class FoldersDialog(QWidget):
    """설정의 '폴더'와, '상태'에 들어가는 읽기 단추(working). 바꾸면 바로 저장한다."""

    start_indexing = Signal(list)
    stop_indexing = Signal()
    changed = Signal(list)
    exclusions_changed = Signal(list)
    pause_indexing = Signal()
    resume_indexing = Signal()
    watch_toggled = Signal(bool)
    code_changed = Signal(list)
    editor_changed = Signal(str)
    name_folders_changed = Signal(list)
    extra_changed = Signal(list)
    name_pause = Signal()
    name_resume = Signal()
    name_cancel = Signal()
    name_rescan = Signal()
    name_method_changed = Signal(str)
    name_walk_check = Signal()
    pause_speech = Signal()
    resume_speech = Signal()
    stop_speech = Signal()
    open_parts = Signal()
    settled = Signal()                # 설정 창을 닫았다: 뺀 것을 더는 되돌릴 수 없다

    def __init__(self, folders: list[str], parent=None, exclusions: list[str] | None = None, watch: bool = True,
                 code_folders: list[str] | None = None, code_editor: str = "", name_folders: list[str] | None = None,
                 extra_files: list[str] | None = None, name_method: str = "auto"):
        super().__init__(parent)
        self.stop_requested = False
        self.paused = False
        self.auto = False
        self._before_auto = ""
        self._notice: Callable[[list | None], str] | None = None     # 마지막 작업의 안내를, 지금 남은 파일(모르면 None)로 쓰는 함수
        self._noticed = ""                       # 그렇게 쓴 글
        self._left: list | None = None           # 그때의 남은 파일
        self._unread: set[str] = set()           # 마지막으로 마친 색인이 다 읽지 못한 파일
        self.indexing = False
        self.speech = "idle"         # 받아쓰기: running | paused | idle (show_speech)
        self.name_paused = False
        self.locked = False                      # 저장된 내용을 모두 지우는 중이다 (lock)

        self.add_button, self.remove_button = button("폴더 추가"), button("빼기", "내용으로 찾는 폴더에서 빼기")
        self.add_name_button, self.remove_name_button = button("드라이브나 폴더 추가"), button("빼기", "이름으로만 찾는 곳에서 빼기")
        self.exclude_button, self.unexclude_button = button("폴더 추가", "찾지 않을 폴더 추가"), button("빼기", "찾지 않는 폴더에서 빼기")
        self.add_code_button, self.remove_code_button = button("코드 폴더 추가"), button("빼기", "코드 폴더에서 빼기")
        self.remove_extra_button = button("빼기", "하나씩 고른 파일에서 빼기")
        self.included = PathSection("내용으로 찾는 폴더", "이 폴더의 문서, 엑셀, 파워포인트, 사진, PDF, 영상을 읽어 내용으로도 찾습니다.",
                                    "고른 폴더가 없습니다", self.add_button, self.remove_button, folders)
        self.naming = PathSection("이름으로만 찾는 곳", "파일 이름만 모으고 내용은 열지 않습니다. 드라이브 전체도 고를 수 있습니다.",
                                  "고른 곳이 없습니다", self.add_name_button, self.remove_name_button, name_folders or [])
        self.excluded = PathSection("찾지 않는 폴더", "위에서 고른 곳 안에서 빼고 싶은 폴더입니다.", "없습니다", self.exclude_button,
                                    self.unexclude_button, exclusions or [])
        self.coding = PathSection("코드 폴더", "'code:'로 시작하는 말로 찾습니다. 소스 파일과 저장소의 문서만 읽습니다.", "고른 폴더가 없습니다",
                                  self.add_code_button, self.remove_code_button, code_folders or [])
        self.picked = PathSection("하나씩 고른 파일", "찾은 결과에서 '내용도 읽기'를 누른 파일입니다.", "없습니다", None, self.remove_extra_button,
                                  extra_files or [], "파일")
        self.sections = (self.included, self.naming, self.excluded, self.coding, self.picked)
        self.list, self.name_list, self.excluded_list, self.code_list, self.extra_list = (section.list for section in self.sections)
        for section in self.sections:
            if section is not self.excluded:         # 제외를 푸는 것은 지우는 일이 아니다
                section.fate = partial(self._fate, section)
        self._asked = self.included              # 안 된 까닭을 쓸 곳

        self.watch_box = Switch("바뀐 파일 저절로 읽기")
        self.watch_box.setChecked(watch)
        # Windows 폴더 감시 핸들이 열려 있으면 상위 폴더의 이동·이름 변경이 거부된다(실측). 감시를 끄면 핸들이 닫힌다.
        self.watch_row = SettingRow("바뀐 파일 저절로 읽기", self.watch_box,
                             note="고른 폴더가 든 폴더를 옮기거나 이름을 바꾸거나, 외장 드라이브를 뺄 때는 잠시 끄세요.")
        self.watch_note = self.watch_row.note
        self.watch_state = words(sub=True)

        installed = opener.installed_editors()
        found = [editor for editor in opener.EDITORS if editor.id in installed]
        self.editor_box = Pick("코드를 열 편집기", [("자동", ""), *((editor.name, editor.id) for editor in found), ("메모장 (줄 위치로 열지 못함)", "notepad")])
        self.editor_box.setCurrentIndex(max(0, self.editor_box.findData(code_editor)))
        self.editor_note = words(f"찾은 줄에서 여는 편집기: {', '.join(e.name for e in found)}" if found else
                                 f"찾은 줄에서 여는 편집기({opener.SUPPORTED})가 없어 메모장으로 처음부터 엽니다.", sub=True)
        self.method_box = Pick("파일 이름을 모으는 방법", [(label, key) for key, label in NAME_METHODS.items()])
        self.method_box.setCurrentIndex(max(0, self.method_box.findData(name_method)))
        self.walk_check_button = button("빠진 이름 찾기")
        self.walk_check_button.setToolTip("폴더를 하나씩 훑어 다시 맞춥니다. 오래 걸릴 수 있습니다.")
        self.method_state = words(sub=True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        for section in (self.included, self.naming, self.excluded):
            layout.addWidget(section)
        layout.addWidget(line())
        layout.addWidget(self.watch_row)
        layout.addWidget(self.watch_state)
        self.fold = Fold()
        self.fold.inside.addWidget(self.coding)
        self.editor_row = SettingRow("코드를 열 편집기", self.editor_box, note=self.editor_note)
        self.fold.inside.addWidget(self.editor_row)
        self.fold.inside.addWidget(line())
        self.fold.inside.addWidget(self.picked)
        self.fold.inside.addWidget(line())
        self.method_row = SettingRow("파일 이름을 모으는 방법", self.method_box, self.walk_check_button, note=self.method_state)
        self.fold.inside.addWidget(self.method_row)
        self.places = {"folders": self.included, "name_folders": self.naming, "exclusions": self.excluded, "code_folders": self.coding,
                       "extra_files": self.picked, "watch": self.watch_row, "code_editor": self.editor_row, "name_method": self.method_row}
        layout.addWidget(self.fold)
        layout.addStretch(1)
        self._make_working()

        self.add_button.clicked.connect(self._add_and_read)
        self.exclude_button.clicked.connect(lambda: self.add_exclusion())
        self.add_code_button.clicked.connect(lambda: self.add_code_folder())
        self.add_name_button.clicked.connect(lambda: self.add_name_folder())
        for section, tell in ((self.included, self.changed), (self.naming, self.name_folders_changed), (self.excluded, self.exclusions_changed),
                              (self.coding, self.code_changed), (self.picked, self.extra_changed)):
            section.changed.connect(tell)
        self.watch_box.toggled.connect(self.watch_toggled)
        self.editor_box.currentIndexChanged.connect(lambda _: self.editor_changed.emit(self.editor_box.currentData()))
        self.method_box.currentIndexChanged.connect(lambda _: self.name_method_changed.emit(self.method_box.currentData()))
        self.walk_check_button.clicked.connect(self.name_walk_check)

    def _make_working(self) -> None:
        """'상태' 묶음의 위쪽: 지금 하는 일과 멈추고 다시 시작하는 단추."""
        self.working = QWidget()
        self.state = words("할 일이 없습니다.")
        self.state.setMinimumHeight(QFontMetrics(look.font()).height())
        self.progress = QProgressBar()
        self.progress.setMinimumWidth(1)          # 좁으면 창을 넓히지 않고 막대가 짧아진다
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName("읽은 만큼")
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.start_button, self.pause_button, self.stop_button = button("읽기 시작"), button("잠시 멈춤"), button("그만두기")
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.parts_button = button("영상·녹음 읽기 부품 받기")      # FFmpeg가 없어 읽지 못한 파일이 있을 때만 보인다
        self.parts_button.hide()
        layout = QVBoxLayout(self.working)
        layout.setContentsMargins(0, 0, 0, look.GAP)
        layout.setSpacing(8)
        layout.addWidget(heading("지금 하는 일"))
        layout.addWidget(self.state)
        layout.addWidget(self.progress)
        layout.addLayout(buttons(self.start_button, self.pause_button, self.stop_button, self.parts_button))
        # 파일 이름 모으기
        self.names_work = QWidget()
        self.name_state = words("아직 모으지 않았습니다.")
        self.name_pause_button, self.name_cancel_button = button("잠시 멈춤", "이름 모으기 잠시 멈춤"), button("그만두기", "이름 모으기 그만두기")
        self.name_rescan_button = button("다시 모으기", "이름 다시 모으기")
        names = QVBoxLayout(self.names_work)
        names.setContentsMargins(0, 0, 0, 0)
        names.setSpacing(6)
        names.addWidget(heading("파일 이름 모으기"))
        names.addWidget(self.name_state)
        names.addLayout(buttons(self.name_pause_button, self.name_cancel_button, self.name_rescan_button))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setAccessibleName("기록")
        self.log.setPlaceholderText("읽은 결과와 문제가 있는 파일이 여기 보입니다.")
        self.log.setFixedHeight(look.px(140))
        self.log.setTabChangesFocus(True)
        self.start_button.clicked.connect(lambda: self.start_indexing.emit(self.folders()))
        on_press(self.stop_button, lambda: self.speech != "idle", self._stop_clicked)
        on_press(self.pause_button, lambda: (self.speech != "idle", self.paused), self._pause_clicked)
        self.parts_button.clicked.connect(self.open_parts)
        on_press(self.name_pause_button, lambda: self.name_paused, self._name_pause_clicked)
        self.name_cancel_button.clicked.connect(self.name_cancel)
        self.name_rescan_button.clicked.connect(self.name_rescan)

    def show_scope(self, settings: Settings) -> None:
        """목록과 고른 값을 지금 설정과 같게 한다(저장하지 못한 변경을 되돌릴 때 등). 신호는 보내지 않는다."""
        for section, paths in ((self.included, settings.folders), (self.coding, settings.code_folders), (self.excluded, settings.exclusions),
                               (self.naming, settings.name_folders), (self.picked, settings.extra_files)):
            if section.paths() != paths:
                section.show_paths(paths)
        for box in (self.method_box, self.editor_box, self.watch_box):
            box.blockSignals(True)
        self.method_box.setCurrentIndex(max(0, self.method_box.findData(settings.name_method)))
        self.editor_box.setCurrentIndex(max(0, self.editor_box.findData(settings.code_editor)))
        self.watch_box.setChecked(settings.watch)
        for box in (self.method_box, self.editor_box, self.watch_box):
            box.blockSignals(False)

    def trouble(self, name: str, text: str | None) -> None:
        """그 설정을 저장하지 못했다. 값은 이미 되돌렸고, 까닭을 그 설정이 있는 자리에 쓴다."""
        if name in self.places:
            self.places[name].trouble(text)

    def removed(self) -> dict[str, list[str]]:
        """빼서 아직 되돌릴 수 있는 것."""
        return {"folders": self.included.gone(), "code_folders": self.coding.gone(), "name_folders": self.naming.gone(),
                "extra_files": self.picked.gone()}

    def forget_removed(self) -> None:
        """설정 창을 닫았다: 뺀 것을 더는 되돌리지 않는다. 저장된 것을 이때 지운다(App._settle_scope)."""
        for section in self.sections:
            section.forget()
        self.settled.emit()

    def _fate(self, section: PathSection, path: str) -> str:
        """빼거나 제외한 것의 저장된 내용이 어떻게 되는가. 남은 폴더에 여전히 들어 있으면 지우지 않으므로 말하지 않는다."""
        read = self.included.paths() + self.coding.paths()
        if section is self.excluded:
            return WILL_ERASE if scope.excluded(path, read) else WILL_ERASE_NAMES
        if section is self.naming:
            left, says = read + self.naming.paths(), WILL_ERASE_NAMES
        else:
            left, says = (self.coding if section is self.coding else self.included).paths(), WILL_ERASE
        return "" if any(scope.reaches(folder, path) for folder in left) else says

    # 넣기

    def name_folders(self) -> list[str]:
        return self.naming.paths()

    def extra_files(self) -> list[str]:
        return self.picked.paths()

    def folders(self) -> list[str]:
        return self.included.paths()

    def code_folders(self) -> list[str]:
        return self.coding.paths()

    def exclusions(self) -> list[str]:
        return self.excluded.paths()

    def _add(self, section: PathSection, path: str | None, title: str, check: Callable[[str], str | None]) -> bool:
        self._asked = section
        path = path or pick_folder(self, title)
        if not path:
            return False
        path = os.path.normpath(path)
        problem = check(path)
        if problem:
            self.warn_folder(problem)
            return False
        if any(scope.same(path, one) for one in section.paths()):
            return False
        return section.put(path)

    def _add_and_read(self) -> None:
        """폴더를 골라 넣으면 바로 읽기 시작한다."""
        if self.add_folder():
            self.start_indexing.emit(self.folders())

    def add_folder(self, path: str | None = None) -> bool:
        return self._add(self.included, path, "내용으로 찾을 폴더 고르기", lambda path: check_folder(path))

    def add_name_folder(self, path: str | None = None) -> bool:
        """드라이브 루트·사용자 폴더 전체 허용(이름·경로만), 시스템 폴더·링크·정션은 거부."""
        if path and len(path) == 2 and path[1] == ":":
            path += "\\"
        return self._add(self.naming, path, "이름으로 찾을 드라이브나 폴더 고르기", lambda path: check_name_folder(path))

    def add_code_folder(self, path: str | None = None) -> bool:
        """검색 폴더와 같은 검사(드라이브 전체·사용자 폴더 전체·시스템 폴더·링크·정션 거부)."""
        return self._add(self.coding, path, "코드 폴더 고르기", lambda path: check_folder(path))

    def add_exclusion(self, path: str | None = None) -> bool:
        def check(path: str) -> str | None:
            if scope.excluded(path, self.name_folders()):        # 이름으로 찾는 드라이브 안의 사용자 폴더 등은 뺄 수 있다
                return check_folder(path) and check_name_folder(path)
            if problem := check_folder(path):
                return problem
            chosen = self.folders() + self.code_folders() + self.name_folders()
            inside = scope.excluded(path, chosen)
            if not inside:          # 드라이브 문자로 고른 폴더를 \\서버\공유로 들어가 골랐거나 그 반대일 수 있다
                forms = places.Range(chosen).folder_forms
                inside = any(scope.excluded(place, forms) for place in (path, places.look(path)) if place)
            return None if inside else "위에서 고른 폴더 안에 있는 폴더만 뺄 수 있습니다."

        added = self._add(self.excluded, path, "찾지 않을 폴더 고르기", check)
        if added:
            self.excluded.undo.tell(self._fate(self.excluded, self.exclusions()[-1]))
        return added

    def warn_folder(self, problem: str) -> None:
        """고를 수 없는 폴더: 까닭을 그 자리에 쓴다."""
        self._asked.trouble(problem)

    # 빼기

    def remove_folder(self) -> None:
        self.included.take()

    def remove_name_folder(self) -> None:
        self.naming.take()

    def remove_code_folder(self) -> None:
        self.coding.take()

    def remove_exclusion(self) -> None:
        self.excluded.take()

    def remove_extra(self) -> None:
        self.picked.take()

    # 파일 이름 모으기

    def _name_pause_clicked(self, paused: bool) -> None:
        if paused:
            self.name_resume.emit()
        else:
            self.name_pause.emit()

    def names_paused(self, paused: bool) -> None:
        self.name_paused = paused
        self.name_pause_button.setText("이어서 모으기" if paused else "잠시 멈춤")
        self.name_pause_button.setAccessibleName("이름 이어서 모으기" if paused else "이름 모으기 잠시 멈춤")
        if paused:
            self.name_state.setText("잠시 멈췄습니다. 이미 모은 이름은 찾을 수 있습니다.")

    def show_method_state(self, state: dict) -> None:
        """NameService.method_state: 방식과 볼륨별 상태(관리자 권한 사용 여부, 대체 방식의 이유)."""
        method = state.get("method", "auto")
        lines = []
        for root, info in sorted(state.get("roots", {}).items()):
            if info["method"] == "usn":
                by = {"mft": ", 처음에는 드라이브의 파일 목록에서 한 번에 모음(관리자 권한)",
                      "walk": ", 처음에는 폴더를 하나씩 훑어 모음"}.get(info["registered_by"], "")
                text = f"{root} 바뀐 것만 다시 확인{by}"
            else:
                text = f"{root} 폴더를 하나씩 훑어 확인" + (f" ({info['detail']})" if info["detail"] else "")
                info = dict(info, detail="")
            if info.get("detail"):
                text += f", {info['detail']}"
            if info.get("unresolved"):
                # 범위 안의 열 수 없는 폴더에서 온 변경만 (범위 밖 기록은 세어 두기만 하고 여기 보이지 않는다)
                text += f", 열 수 없는 폴더에서 바뀐 {info['unresolved']:,}건은 확인하지 못함"
            lines.append(text)
        if method == "ntfs":
            lines.append("관리자 권한은 이 방법을 고를 때와 '다시 모으기'를 누를 때, 필요하면 묻습니다.")
        self.method_state.setText("\n".join(lines))
        self.method_state.setVisible(bool(lines))

    def names_progress(self, added: int, folder: str) -> None:
        if not self.name_paused:
            self.name_state.setText(f"모으는 중입니다. 새 이름 {added:,}개 · {folder}")

    def names_finished(self, summary: dict) -> None:
        head = "그만두었습니다. 다음에 켤 때 이어서 모읍니다." if summary.get("stopped") else "모두 모았습니다."
        self.name_state.setText(f"{head} 파일 {summary.get('files', 0):,}개, 폴더 {summary.get('folders', 0):,}개"
                                + (f", 열지 못한 곳 {summary['trouble']}개" if summary.get("trouble") else ""))

    # 받아쓰기도 같은 자리에서 보이고 같은 단추로 멈춘다. 색인이 시작되면 받아쓰기가 물러나므로 둘이 겹치지 않는다.

    def show_speech(self, state: str, text: str, percent: int = 0) -> None:
        """state: running | paused | idle. idle이면 단추를 돌려놓고, 받아쓰기 안내가 남아 있을 때만 text로 바꾼다."""
        if self.indexing:
            return
        shown = self.speech != "idle"
        self.speech = state
        self.paused = state == "paused"
        self.pause_button.setText("이어서 하기" if self.paused else "잠시 멈춤")
        self.pause_button.setEnabled(state != "idle")
        self.stop_button.setEnabled(state != "idle")
        if state != "idle":
            self.progress.setRange(0, 100)
            self.progress.setValue(percent)
            self.state.setText(text)
        elif shown:
            self.progress.setRange(0, 1)
            self.progress.setValue(1)
            self.state.setText(text)

    # 읽기

    def _stop_clicked(self, speech: bool = False) -> None:
        if speech != (self.speech != "idle"):
            return                           # 누르는 사이에 다른 일로 바뀌었다
        if speech:
            self.stop_speech.emit()
            return
        self.stop_requested = True
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.state.setText("읽던 파일까지 읽고 그만둡니다…")
        self.stop_indexing.emit()

    def _pause_clicked(self, pressed: tuple[bool, bool]) -> None:
        if pressed != (self.speech != "idle", self.paused):
            return                           # 누르는 사이에 다른 일로 바뀌었다
        if self.speech != "idle":
            (self.resume_speech if self.paused else self.pause_speech).emit()
            return
        self.pause_button.setEnabled(False)
        if self.paused:
            self.resume_indexing.emit()
        else:
            self.state.setText("읽던 파일까지 읽고 멈춥니다…")
            self.pause_indexing.emit()

    def indexing_paused(self, paused: bool) -> None:
        self.paused = paused
        self.pause_button.setText("이어서 읽기" if paused else "잠시 멈춤")
        if not self.stop_requested:
            self.pause_button.setEnabled(True)
            self.state.setText("잠시 멈췄습니다." if paused else "이어서 읽습니다…")

    def indexing_started(self, auto: bool = False) -> None:
        """auto: 감시가 시작한 자동 갱신. 같은 단추로 멈추고, 그동안 폴더를 넣고 빼지 못한다."""
        self.stop_requested = False
        self.paused = False
        self.auto = auto
        self._before_auto = "할 일이 없습니다." if self.speech != "idle" else self.state.text()
        self.indexing, self.speech = True, "idle"
        self.pause_button.setText("잠시 멈춤")
        if not auto:
            self.log.clear()
        self.progress.setRange(0, 0)       # 전체 수를 알기 전까지는 움직이는 막대
        self.state.setText("바뀐 파일을 확인하는 중입니다…" if auto else "읽을 파일을 살피는 중입니다…")
        self.start_button.setEnabled(False)
        for section in self.sections:
            section.enable(busy=section is not self.picked and section is not self.naming)
        self.stop_button.setEnabled(True)
        self.pause_button.setEnabled(True)

    def indexing_progress(self, done: int, total: int, path: str, result: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        if self.pause_button.isEnabled() and not self.stop_requested:
            self.state.setText(f"{total:,}개 중 {done:,}개를 읽었습니다 · {Path(path).name}")
        if result.startswith(("failed", "retry")):
            self.log.appendPlainText(f"문제: {Path(path).name} — {said(result)}")
            if result.endswith((parts.NO_TOOL, parts.OLD_TOOL)) and not usable_ffmpeg():      # 그 사이에 받았으면 이 색인이 끝에서 다시 읽는다
                self.parts_button.show()

    def indexing_status(self, message: str) -> None:
        if self.pause_button.isEnabled() and not self.stop_requested:
            self.state.setText(message)

    def indexing_finished(self, summary: dict) -> None:
        self._idle()
        self.progress.setRange(0, 1)
        self.progress.setValue(1)
        left = None if summary.get("stopped") else summary.get("left") or []       # 중지하면 세지 않는다
        if summary.get("auto"):
            self._auto_finished(summary, left)
        else:
            self._tell(partial(self._finished_text, summary), left)
        self._log_problems(summary)

    def _tell(self, notice: Callable[[list | None], str], left: list | None) -> None:
        """작업이 끝났다는 안내."""
        self._notice, self._left, self._noticed = notice, left, notice(left)
        self.state.setText(self._noticed)

    def lock(self, locked: bool) -> None:
        """저장된 내용을 모두 지우는 동안에는 이 설정들을 바꾸거나 읽기를 시작할 수 없다."""
        self.locked = locked
        for widget in (self.start_button, self.watch_box, self.editor_box, self.method_box, self.walk_check_button, self.name_pause_button,
                       self.name_cancel_button, self.name_rescan_button):
            widget.setEnabled(not locked)
        for section in self.sections:
            section.enable(busy=locked)

    def forget(self) -> None:
        """저장된 내용을 모두 지웠다: 지난 작업의 안내에는 파일과 폴더의 이름이 있다."""
        self._notice, self._left, self._noticed = None, [], ""
        self.speech = "idle"           # 남겨 두면 다음에 "받아쓰기를 마쳤습니다"라고 한다
        for section in self.sections:
            section.forget()           # 되돌릴 것도 없다
        self.log.clear()
        self.parts_button.hide()
        self.state.setText("할 일이 없습니다.")
        self.names_paused(False)
        self.name_state.setText("아직 모으지 않았습니다.")
        self.method_state.clear()
        self.method_state.hide()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self._idle()

    def show_left(self, left: list) -> None:
        """남은 파일을 새로 셌다. 마지막 안내가 아직 보이면 그 수로 고친다. 모두 없어졌으면(읽었거나, 지웠거나, 범위에서 뺐거나) 옛 안내도 없앤다."""
        if self._notice is None or self.indexing or self.state.text() != self._noticed:
            return
        gone = self._left and not left
        self._tell((lambda left: left_note(left) or "다 읽지 못했던 파일이 이제 없습니다.") if gone else self._notice, left)

    @staticmethod
    def _finished_text(summary: dict, left: list | None) -> str:
        note = left_note(left or [], summary.get("engine_trouble", False))
        if summary.get("stopped"):
            head = " ".join(t for t in ("읽기를 그만두었습니다.", unfinished(left)) if t)
        else:
            head = f"읽기를 마쳤지만 {note}" if note else "다 읽었습니다."
        return (f"{head}\n새 파일 {summary['added']:,}, 바뀐 파일 {summary['changed']:,}, 지운 파일 {summary['removed']:,} · 읽음 {summary['done']:,}, "
                f"건너뜀 {summary['skipped']:,}, 읽지 못함 {summary['failed']:,}"
                + (f" (코드 파일 {summary['code_done']:,})" if "code_done" in summary else ""))

    def _log_problems(self, summary: dict) -> None:
        for line in summary.get("errors", [])[:50]:
            self.log.appendPlainText(f"읽지 못함: {line}")
        if summary.get("stopped"):
            return
        left = [file.path for file in summary.get("left") or []]
        read = {path for path, result in summary["results"].items() if result.startswith("done")} - set(left)
        for path in sorted(self._unread & read)[:50]:       # 위에 적혀 있는 옛 줄이 지금도 그런 것처럼 보이지 않게
            self.log.appendPlainText(f"다 읽음: {Path(path).name}")
        # 자동 반영은 자주 돈다: 지난번에 이미 적은 파일은 되풀이해서 적지 않는다
        for path in [path for path in left if not summary.get("auto") or path not in self._unread][:50]:
            self.log.appendPlainText(f"다 읽지 못함: {Path(path).name}")
        self._unread = set(left)

    def _auto_finished(self, summary: dict, left: list | None) -> None:
        if any(summary[key] for key in ("stopped", "added", "changed", "removed", "failed", "done")) or left:
            self._tell(partial(self._auto_text, summary), left)
        else:
            self.state.setText(self._before_auto)   # 바뀐 것도 읽은 것도 없는 확인: 이전 안내를 그대로 둔다
            self.show_left([])
        for root in summary.get("unavailable", []):
            self.log.appendPlainText(f"열 수 없는 폴더(읽은 내용은 그대로 둡니다): {root}")

    @staticmethod
    def _auto_text(summary: dict, left: list | None) -> str:
        note = left_note(left or [], summary.get("engine_trouble", False))
        if summary.get("stopped"):
            return "저절로 읽기를 멈췄습니다. '읽기 시작'을 누르면 그동안 바뀐 것까지 읽습니다." + (f" {unfinished(left)}" if left else "")
        if summary["added"] or summary["changed"] or summary["removed"] or summary["failed"]:
            text = (f"바뀐 파일을 읽었습니다. 새 파일 {summary['added']:,}, 바뀐 파일 {summary['changed']:,}, 지운 파일 {summary['removed']:,}"
                    + (f", 읽지 못함 {summary['failed']:,}" if summary["failed"] else ""))
        elif summary["done"]:
            text = f"남아 있던 파일 {summary['done']:,}개를 읽었습니다."
        else:
            return f"바뀐 파일을 확인했지만 {note}" if note else "바뀐 파일을 확인했습니다."
        return f"{text} · {note}" if note else text

    def show_watch_state(self, text: str) -> None:
        self.watch_state.setText(text)

    def indexing_failed(self, message: str) -> None:
        self._idle()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self._tell(lambda left: f"{message}\n{unfinished(left)}" if left else message, None)     # 남은 수는 다시 센 뒤에 안다 (show_left)
        self.log.appendPlainText(f"오류: {message}")

    def _idle(self) -> None:
        self.start_button.setEnabled(not self.locked)
        for section in self.sections:
            section.enable(busy=self.locked)
        self.stop_button.setEnabled(False)
        self.pause_button.setText("잠시 멈춤")
        self.pause_button.setEnabled(False)
        self.paused = False
        self.indexing = False
        self.auto = False


GENERAL_DEFAULTS = {"hotkey": hotkey.DEFAULT, "launch_at_login": False, "start_in_tray": False, "transcribe": True,
                    "device": "auto", "update_check": "off", "theme": "system", "result_view": "list"}
FIELD_LABELS = {"hotkey": "단축키", "launch_at_login": "Windows와 함께 켜기", "start_in_tray": "켤 때", "transcribe": "말한 내용 받아쓰기",
                "device": "파일을 읽는 장치", "update_check": "새 버전 알리기", "theme": "밝기", "result_view": "찾은 것 보기"}
ISSUES = "https://github.com/hyun003/NoseOut/issues"


# 설정 파일을 통째로 쓰지 않고 그 칸만 쓰는 것 (App._save_updates)
OWN_FIELDS = (*updates.FIELDS, "searches", "parts_later")


class UpdateRow(SettingRow):
    """설정 > 일반의 '새 버전'. 켬·끔은 다른 설정처럼 바로 저장하고(SettingsDialog), [지금 확인]은 켜지 않아도 한 번 확인한다."""

    def __init__(self):
        self.box, self.button = Switch("새 버전이 나오면 알리기"), button("지금 확인", "새 버전 지금 확인")
        super().__init__("새 버전이 나오면 알리기", self.button, self.box, note="하루 한 번 GitHub에서 버전 번호만 확인합니다. 저절로 받지 않습니다.")
        self.updates: updates.Updates | None = None
        self._problem = ("", "")                 # 브라우저를 열지 못한 태그와 알릴 말. 다른 결과가 나오면 보이지 않는다
        self.result = words()
        self.go = Link("받으러 가기")
        self.checked = words(sub=True)
        self.layout().addLayout(Flow(self.result, self.go, lead=130))
        self.layout().addWidget(self.checked)
        self.button.clicked.connect(self._check)
        on_press(self.go, lambda: self.updates.found, self._go)

    def attach(self, source: updates.Updates) -> None:
        self.updates = source
        source.changed.connect(self.refresh)
        self.refresh()

    def opened(self) -> None:
        """설정 창을 열었다: 지난번 [지금 확인]의 결과는 지운다."""
        self._problem = ("", "")
        if self.updates is not None and not self.updates.checking():
            self.updates.result = self.updates.found = ""
        self.refresh()

    def refresh(self) -> None:
        if self.updates is None:
            return
        on = self.updates.state() == "on"
        if self.box.isChecked() != on:           # 검색 창의 줄에서 정했다
            self.box.blockSignals(True)
            self.box.setChecked(on)
            self.box.blockSignals(False)
            self.trouble(None)
        self.button.setEnabled(not self.updates.checking())
        found = self.updates.found
        problem = self._problem[1] if found and self._problem[0] == found else ""
        self.result.setText("\n".join(text for text in (self.updates.result, problem) if text))
        # 브라우저를 열지 못했을 때 주소를 복사할 수 있게
        self.result.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
                                            if problem else Qt.TextInteractionFlag.NoTextInteraction)
        self.result.setVisible(bool(self.updates.result))
        self.go.setVisible(bool(found))
        at = self.updates.settings().update_checked
        self.checked.setText(f"마지막으로 확인한 때: {stats.time_text(at)}" if at else "")
        self.checked.setVisible(bool(at))

    def _check(self) -> None:
        self.trouble(None)                       # 저장하지 못했다는 글이 확인한 결과와 섞이지 않게
        if self.updates is not None:
            self.updates.check_now()

    def _go(self, tag: str) -> None:
        self._problem = (tag, self.updates.open_page(tag))
        self.refresh()


class LicenseDialog(QDialog):
    """NoseOut과 함께 든 프로그램들의 라이선스. 앱 폴더에 든 글을 그대로 보인다."""

    def __init__(self, parent=None, root: Path = parts.ROOT):
        super().__init__(parent)
        self.setObjectName("form")
        self.setWindowTitle("라이선스")
        self.setWindowIcon(app_icon())
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setTabChangesFocus(True)
        self.text.setAccessibleName("라이선스")
        pages = []
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
            try:
                pages.append((root / name).read_text(encoding="utf-8"))
            except OSError:
                pages.append(f"{name} 파일을 열지 못했습니다.")
        self.text.setPlainText("\n\n\n".join(pages))
        self.folder_button, self.close_button = button("전체 글이 든 폴더 열기"), button("닫기")
        self.folder_button.clicked.connect(lambda: opener.open_folder(str(root / "licenses")))
        self.folder_button.setVisible((root / "licenses").is_dir())
        self.close_button.clicked.connect(self.close)
        # 아주 좁으면 글의 뒤를 줄인다. 처음 정책(Minimum)은 글이 다 보이는 폭보다 좁아지지 않아 창이 화면보다 넓어진다
        self.folder_button.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout()
        row.addWidget(self.folder_button)
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(look.PAD, look.PAD, look.PAD, look.PAD)
        layout.addWidget(self.text, 1)
        layout.addLayout(row)
        self.resize(look.px(640), look.px(560))
        self.restyle()

    def restyle(self, *_args) -> None:
        self.setStyleSheet(look.form_sheet(look.current()))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        fit_to_screen(self)


class SettingsDialog(QDialog):
    """apply(values) → 안 된 까닭 또는 None. 고른 것은 바로 저장하고 적용한다. 안 되면 App이 단축키와 시작 항목까지 되돌리고, 여기서는 그 항목을 바꾸기
    전 값으로 돌린 뒤 까닭을 그 자리에 쓴다."""

    TABS = {"folders": "폴더", "media": "영상·녹음", "general": "일반", "status": "상태"}
    PLACES = {"scope": "folders", "code": "folders", "parts": "media", "hotkey": "general", "display": "general"}       # 다른 곳에서 부르는 이름
    LEAST = 480, 380             # 가장 작은 크기 (글자 크기를 적용하기 전의 px)
    ROOMY = 300                  # 이보다 좁으면(아주 작은 화면에 큰 글자) 묶음 이름의 옆을 줄인다
    closed = Signal()

    def __init__(self, folders: FoldersDialog, current, apply, startup: prefs.Startup, parent=None):
        super().__init__(parent)
        self.licenses: LicenseDialog | None = None
        self.setObjectName("form")
        self.setWindowTitle("NoseOut 설정")
        self.setWindowIcon(app_icon())
        self.current = current          # () → 지금 적용된 Settings
        self.apply = apply
        self.startup = startup
        self.folders = folders
        self.refresh_requested = None   # App이 정한다: 상태 다시 세기
        self.erase_requested = None     # App이 정한다: 저장된 내용 모두 지우기
        self.confirm_erase = self._confirm_erase
        self.open_folder = opener.open_folder
        self.open_page = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.base: Path | None = None
        self._loading = False
        self.speech_missing = speech.missing        # App이 자기 것으로 바꾼다
        self.hotkey_idle = lambda: False            # App이 정한다: 단축키가 지금 등록되어 있지 않은가
        self._failure_rows: list[tuple[str, str]] = []
        self._follow = False                   # 모두 지우기를 눌렀다: 그 결과가 창 밖으로 밀려나지 않게 따라간다

        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setAccessibleName("설정 묶음")
        self.nav.addItems(list(self.TABS.values()))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.pages = QStackedWidget()
        for key, make in (("folders", lambda: self.folders), ("media", self._media), ("general", self._general), ("status", self._status)):
            page = Page()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(look.PAD, look.PAD, look.PAD, look.PAD)
            layout.addWidget(make(), 1)
            area = scrolling(page)
            area.verticalScrollBar().rangeChanged.connect(self._show_erase_note)
            self.pages.addWidget(area)
        side = QFrame()
        side.setObjectName("edge")
        side.setFixedWidth(1)
        middle = QHBoxLayout()
        middle.setSpacing(0)
        middle.addWidget(self.nav)
        middle.addWidget(side)
        middle.addWidget(self.pages, 1)
        self.close_button = button("닫기")
        below = line()
        below.setObjectName("edge")
        foot = QHBoxLayout()
        foot.setContentsMargins(look.PAD, look.GAP, look.PAD, look.GAP)
        foot.addWidget(words("바꾸면 바로 저장됩니다.", sub=True), 1)
        foot.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(middle, 1)
        layout.addWidget(below)
        layout.addLayout(foot)

        self.rows = {"hotkey": self.hotkey_row, "launch_at_login": self.launch_row, "start_in_tray": self.start_row, "theme": self.theme_row,
                     "result_view": self.view_row, "transcribe": self.speech_row, "device": self.device_row, "update_check": self.update_row}
        for name, signal in (("hotkey", self.hotkey_edit.editingFinished), ("launch_at_login", self.launch_box.toggled),
                             ("transcribe", self.speech_box.toggled), ("device", self.device_box.currentIndexChanged),
                             ("start_in_tray", self.start_mode.currentIndexChanged),
                             ("theme", self.theme_box.currentIndexChanged), ("result_view", self.view_box.currentIndexChanged),
                             ("update_check", self.update_row.box.toggled)):
            signal.connect(lambda *_args, name=name: self._edited(name))
        self.close_button.clicked.connect(self.close)
        tab_order(self)
        self.nav.currentRowChanged.connect(self._tab_changed)
        self.nav.setCurrentRow(0)
        self._dressed = False                # 색과 크기를 입히는 것은 보이기 전에 한다 (dress)
        self.resize(look.px(760), look.px(640))
        self.load(self.current())

    # 묶음

    def _media(self) -> QWidget:
        self.speech_box = Switch("영상과 녹음에서 말한 내용 받아쓰기")
        self.speech_note = words(sub=True)
        self.speech_row = SettingRow("영상과 녹음에서 말한 내용 받아쓰기", self.speech_box, note=self.speech_note)
        self.parts = PartsPanel()
        self.parts.add_above(self.speech_row)
        return self.parts

    def _general(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.hotkey_edit = Keys("검색 창을 여는 단축키")
        self.hotkey_default = button("처음 값으로", "단축키를 처음 값으로")
        self.hotkey_row = SettingRow("검색 창을 여는 단축키", self.hotkey_edit, self.hotkey_default, note="칸을 누르고 쓰고 싶은 키를 함께 누르세요.")
        self.hotkey_note = self.hotkey_row.problem
        self.launch_box = Switch("Windows와 함께 켜기")
        self.launch_note = words(sub=True)
        self.launch_row = SettingRow("Windows와 함께 켜기", self.launch_box, note=self.launch_note)
        self.start_mode = Pick("NoseOut을 켤 때", [("검색 창 보이기", False), ("숨긴 채로 켜기", True)])
        self.start_row = SettingRow("NoseOut을 켤 때", self.start_mode)
        self.theme_box = Pick("밝기", [(label, key) for key, label in THEMES.items()])
        self.theme_row = SettingRow("밝기", self.theme_box)
        self.view_box = Pick("찾은 것 보기", [(label, key) for key, label in VIEWS.items()])
        self.view_row = SettingRow("찾은 것 보기", self.view_box)
        self.update_row = UpdateRow()
        for row in (self.hotkey_row, self.launch_row, self.start_row, self.theme_row, self.view_row, self.update_row):
            layout.addWidget(row)
            if row is not self.update_row:
                layout.addWidget(line())
        self.reset_window_button = button("처음 크기로")
        self.defaults_button = button("모두 처음 값으로")
        self.general_undo = UndoLine()
        self.device_box = Pick("파일을 읽는 장치", [(label, key) for key, label in devices.MODES.items()])
        self.device_row = SettingRow("파일을 읽는 장치", self.device_box, note=(
            "'CPU만'을 고르면 그래픽카드를 쓰지 않습니다. 파일을 읽는 데 더 오래 걸릴 수 있지만 찾는 결과는 같습니다."))
        self.general_fold = Fold()
        self.general_fold.inside.addWidget(self.device_row)
        self.general_fold.inside.addWidget(line())
        self.general_fold.inside.addWidget(SettingRow("검색 창의 크기와 자리", self.reset_window_button))
        self.general_fold.inside.addWidget(line())
        self.general_fold.inside.addWidget(SettingRow("위의 설정과 받아쓰기", self.defaults_button, note=(
            "단축키부터 새 버전 알리기까지와 '영상·녹음'의 받아쓰기, 파일을 읽는 장치를 처음 값으로 바꿉니다. 받아쓰기는 켜지고 새 버전 알리기는 꺼집니다. "
            "폴더, 저절로 읽기, 읽은 내용, 창의 크기와 자리는 그대로 둡니다.")))
        self.general_fold.inside.addWidget(self.general_undo)
        layout.addSpacing(look.GAP)
        layout.addWidget(self.general_fold)
        layout.addSpacing(look.GAP)
        layout.addWidget(line())
        layout.addSpacing(look.GAP)
        version = updates.current_version()
        self.version = words(f"NoseOut {version}" if version else "NoseOut")
        self.license_button, self.issue_button = button("라이선스 보기"), button("문제 알리기")
        self.issue_button.setToolTip("브라우저에서 GitHub의 문제 목록을 엽니다. 이 PC의 정보는 보내지 않습니다.")
        about = Flow(self.version, self.license_button, self.issue_button, lead=150)
        layout.addWidget(heading("정보"))
        layout.addLayout(about)
        self.about_problem = words()
        self.about_problem.hide()
        layout.addWidget(self.about_problem)
        layout.addWidget(words(hangul.NOTICE, sub=True))         # 한컴 공개 문서의 조건: 제품의 화면에도 적는다
        layout.addStretch(1)
        self.hotkey_default.clicked.connect(self._default_hotkey)
        self.reset_window_button.clicked.connect(self.reset_window)
        self.defaults_button.clicked.connect(self.restore_defaults)
        self.license_button.clicked.connect(self.show_licenses)
        self.issue_button.clicked.connect(self._open_issues)
        return page

    def _status(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(look.GAP)
        layout.addWidget(self.folders.working)
        layout.addWidget(line())
        layout.addWidget(heading("읽은 것"))
        self.stats_labels: dict[str, QLabel] = {}
        facts = Facts()
        layout.addLayout(facts)          # 먼저 붙인다: 붙지 않은 배치에 넣은 이름은 주인이 없어 바로 지워진다
        for key, label in (("ai", "내용"), ("names", "파일 이름"), ("speech", "말한 내용"), ("code", "코드"), ("device", "읽는 장치"),
                                           ("updated", "읽은 때"), ("storage", "쓰는 공간")):
            value = Copyable(label)
            value.setText("세는 중입니다…")
            self.stats_labels[key] = value
            facts.add(words(label), value)
        layout.addWidget(line())
        layout.addWidget(heading("읽지 못한 파일"))
        self.failures = PathList("읽지 못한 파일", "없습니다")
        self.failure_reason = Copyable("읽지 못한 까닭")
        self.parts_button = button("영상·녹음 읽기 부품 받기")      # 없어서 읽지 못한 파일이 있을 때만 보인다
        self.parts_button.hide()
        layout.addWidget(self.failures)
        layout.addWidget(self.failure_reason)
        layout.addLayout(buttons(self.parts_button))
        self.status_fold = Fold()
        self.status_fold.inside.addWidget(self.folders.names_work)
        self.status_fold.inside.addWidget(line())
        self.status_fold.inside.addWidget(heading("기록"))
        self.status_fold.inside.addWidget(self.folders.log)
        self.refresh_button, self.open_settings_button = button("다시 세기"), button("설정 폴더 열기")
        self.open_logs_button = button("기록 폴더 열기")
        self.stats_state = words(sub=True)
        self.status_fold.inside.addLayout(buttons(self.refresh_button, self.open_settings_button, self.open_logs_button))
        self.status_fold.inside.addWidget(self.stats_state)
        self.erase_button = button("모두 지우기…", "저장된 내용 모두 지우기")
        self.erase_row = SettingRow("저장된 내용 모두 지우기", self.erase_button, note=(
            "읽은 내용, 파일 이름, 받아쓴 글, 기록을 지우고 고른 폴더를 모두 뺍니다. 내 파일은 지우지 않습니다."))
        self.status_fold.inside.addWidget(line())
        self.status_fold.inside.addWidget(self.erase_row)
        self.erase_note = words()       # 지우는 중이거나 지운 결과, 흔적을 정리하지 못하는 까닭. 접혀 있어도 보인다
        self.erase_note.hide()
        layout.addWidget(self.status_fold)
        layout.addWidget(self.erase_note)
        layout.addStretch(1)
        self.parts_button.clicked.connect(lambda: self.show_tab("media"))
        self.refresh_button.clicked.connect(lambda: self.refresh_requested and self.refresh_requested())
        self.erase_button.clicked.connect(lambda: self.erase_requested and self.erase_requested())
        self.open_settings_button.clicked.connect(lambda: self.base and self.open_folder(str(self.base)))
        self.open_logs_button.clicked.connect(lambda: self.base and self.open_folder(str(self.base)))
        self.failures.currentRowChanged.connect(self._failure_selected)
        return page

    # 창

    def show_licenses(self) -> None:
        if self.licenses is None:
            self.licenses = LicenseDialog(self)
        self.licenses.show()
        self.licenses.raise_()
        self.licenses.activateWindow()

    def dress(self) -> None:
        """색과 글자 크기를 입힌다. 수십 ms가 걸려 앱을 켤 때 하지 않고, 검색 창이 뜬 바로 뒤(App.start)나 처음 열 때 한다."""
        if not self._dressed:
            self._dressed = True
            self.restyle()

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        if visible:
            self.dress()
        super().setVisible(visible)

    def restyle(self, *_args) -> None:
        """밝게·어둡게나 글자 크기가 바뀔 때."""
        if not self._dressed:
            return
        self.setStyleSheet(look.form_sheet(look.current()))
        self._fit_nav()
        for box in self.findChildren(PathList):
            box.fit()
        for one in self.findChildren(QWidget):
            one.updateGeometry()
        if self.isVisible():
            fit_to_screen(self, self.LEAST)          # 글자가 커지면 가장 작은 크기도 커진다

    def _fit_nav(self) -> None:
        """묶음의 이름들. 창이 좁고 글자가 크면 이름 옆의 빈 곳을 줄여 오른쪽에 준다."""
        side = look.PAD if self.width() >= look.px(self.ROOMY) else look.PAD // 4
        self.nav.setProperty("low", side != look.PAD)
        self.nav.style().unpolish(self.nav)
        self.nav.style().polish(self.nav)
        metrics = QFontMetrics(look.font())
        self.nav.setFixedWidth(max(metrics.horizontalAdvance(name) for name in self.TABS.values()) + 2 * side + (16 if side == look.PAD else 8))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._dressed and self.nav.property("low") != (self.width() < look.px(self.ROOMY)):
            self._fit_nav()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        fit_to_screen(self, self.LEAST)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if not event.spontaneous():
            self.general_undo.drop()
            self.folders.forget_removed()
            self.closed.emit()

    def _tab_changed(self, row: int) -> None:
        self.pages.setCurrentIndex(row)
        if list(self.TABS)[row] == "status" and self.refresh_requested:
            self.refresh_requested()

    def show_tab(self, name: str) -> None:
        self.nav.setCurrentRow(list(self.TABS).index(self.PLACES.get(name, name)))
        if name == "code":
            self.folders.fold.unfold()
            QTimer.singleShot(0, lambda: self._reveal(self.folders.add_code_button))
        elif name == "hotkey":
            self.hotkey_edit.setFocus()
        elif name in ("folders", "scope"):
            self.folders.add_button.setFocus()

    def _reveal(self, widget: QWidget) -> None:
        self.pages.currentWidget().ensureWidgetVisible(widget)
        widget.setFocus()

    def tab(self) -> str:
        return list(self.TABS)[self.nav.currentRow()]

    # 값

    @staticmethod
    def _qt_sequence(text: str) -> str:
        return "+".join("Meta" if p.strip().lower() == "win" else p.strip() for p in text.split("+"))

    def load(self, settings: Settings) -> None:
        """보이는 값을 지금 설정과 같게 한다. 저장하지 않는다."""
        self._loading = True
        self.hotkey_edit.setKeySequence(QKeySequence(self._qt_sequence(settings.hotkey)))
        self.launch_box.setChecked(settings.launch_at_login)
        self.start_mode.setCurrentIndex(1 if settings.start_in_tray else 0)
        self.speech_box.setChecked(settings.transcribe)
        self.device_box.setCurrentIndex(max(0, self.device_box.findData(settings.device)))
        self.theme_box.setCurrentIndex(max(0, self.theme_box.findData(settings.theme)))
        self.view_box.setCurrentIndex(max(0, self.view_box.findData(settings.result_view)))
        self.update_row.box.setChecked(settings.update_check == "on")
        self._loading = False
        self._show_startup_state(settings)
        self._show_speech_state()

    def opened(self) -> None:
        """창을 새로 연다: 지난번에 안 된 까닭은 지운다."""
        for row in (*self.rows.values(), *self.folders.places.values()):
            row.trouble(None)
        self.about_problem.hide()
        self.update_row.opened()
        self.load(self.current())

    def values(self) -> dict:
        sequence = self.hotkey_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        return {"hotkey": prefs.hotkey_from_sequence(sequence), "launch_at_login": self.launch_box.isChecked(),
                "start_in_tray": bool(self.start_mode.currentData()), "transcribe": self.speech_box.isChecked(),
                "device": self.device_box.currentData(), "update_check": "on" if self.update_row.box.isChecked() else "off",
                "theme": self.theme_box.currentData(),
                "result_view": self.view_box.currentData()}

    def applied_values(self) -> dict:
        settings = self.current()
        return {name: prefs.normalize_hotkey(settings.hotkey) if name == "hotkey" else getattr(settings, name) for name in GENERAL_DEFAULTS}

    def _edited(self, name: str) -> bool:
        """하나를 바꿨다: 바로 적용하고 저장한다."""
        if self._loading:
            return True
        value = self.values()[name]
        if value == self.applied_values()[name] and not (name == "hotkey" and self.hotkey_idle()):      # 등록되지 않은 단축키는 다시 등록해 본다
            self.rows[name].trouble(None)
            return True
        problem = self.apply({name: value})
        self.load(self.current())
        self.rows[name].trouble(problem)
        return problem is None

    def _default_hotkey(self) -> None:
        self.hotkey_edit.setKeySequence(QKeySequence(self._qt_sequence(hotkey.DEFAULT)))
        self._edited("hotkey")

    def _show_speech_state(self) -> None:
        missing = dict.fromkeys("영상·녹음 읽기" if name == "FFmpeg" else "말한 내용 찾기" for name in self.speech_missing())      # 아래에 보이는 부품의 이름
        self.speech_row.say(f"아직 받지 않은 부품이 있어 받아쓰지 않습니다: {', '.join(missing)}. 아래에서 받을 수 있습니다." if missing else
                                 "이 PC 안에서 천천히 받아씁니다. 틀린 곳이 있을 수 있습니다. 꺼도 이미 받아쓴 문장은 찾을 수 있습니다.")

    def _show_startup_state(self, settings: Settings) -> None:
        state, notes = self.startup.state(), []
        if not self.startup.supported:
            notes.append("NoseOut.exe로 켰을 때만 쓸 수 있습니다.")
            self.launch_box.setEnabled(settings.launch_at_login)
        else:
            self.launch_box.setEnabled(True)
        if state == "other":
            notes.append("Windows와 함께 켜지는 것 가운데 이름이 같은 다른 프로그램이 있어 바꾸지 않습니다.")
        elif settings.launch_at_login and state == "off":
            notes.append("지금은 Windows와 함께 켜지지 않습니다. 껐다가 다시 켜면 맞춥니다.")
        elif settings.launch_at_login and state == "moved":
            notes.append("Windows가 켜는 것은 다른 자리에 있는 NoseOut입니다.")
        if settings.launch_at_login and self.startup.disabled_by_windows():
            notes.append("Windows 설정의 '시작 앱'에서 꺼져 있어 켜지지 않습니다.")
        self.launch_row.say(" ".join(notes))

    # 처음 값으로 (되돌릴 수 있어 먼저 묻지 않는다)

    def reset_window(self) -> bool:
        problem = self.apply({})                 # 지금 창의 자리를 먼저 적는다
        before = list(self.current().window_small), list(self.current().window_large)
        if not problem and self._first_place(*before):
            self.general_undo.tell("이미 처음 크기입니다.")
            return False
        problem = problem or self.apply({"window": ([], [])})
        if problem:
            self.general_undo.tell(problem)
            return False
        self.general_undo.offer("검색 창을 처음 크기로 바꿨습니다.", lambda: self._put_back({"window": before}), self.reset_window_button)
        return True

    @staticmethod
    def _first_place(small: list[int], large: list[int]) -> bool:
        screens = screen_rects()
        return all(prefs.fit_rect(now, screens, size) == prefs.fit_rect([], screens, size) for now, size in ((small, SMALL_SIZE), (large, LARGE_SIZE)))

    def restore_defaults(self) -> bool:
        """위의 항목과 받아쓰기의 설정만. 폴더, 읽은 내용, 창의 자리는 그대로다."""
        before = self.applied_values()
        after = {name: value for name, value in GENERAL_DEFAULTS.items() if before[name] != value
                 and not (name == "update_check" and before[name] == "ask")}        # 아직 묻지 않은 것도 꺼진 것이다
        if "hotkey" not in after and self.hotkey_idle():
            self.rows["hotkey"].trouble(self.apply({"hotkey": before["hotkey"]}))   # 값은 같지만 등록되지 않았다: 다시 등록해 본다
        if not after:
            self.general_undo.tell("이미 모두 처음 값입니다.")
            return False
        problem = self.apply(after)
        self.load(self.current())
        if problem:
            self.general_undo.tell(problem)
            return False
        self.general_undo.offer(f"처음 값으로 바꿨습니다: {', '.join(FIELD_LABELS[name] for name in after)}.",
                                lambda: self._put_back({name: before[name] for name in after}), self.defaults_button)
        return True

    def _put_back(self, values: dict) -> bool:
        problem = self.apply(values)
        self.load(self.current())
        if problem:
            self.general_undo.tell(problem)
        return not problem

    def _open_issues(self) -> None:
        """정해진 주소만 연다. 경로, 로그, PC 정보는 붙이지 않는다."""
        opened = self.open_page(ISSUES)
        self.about_problem.setText("" if opened else f"브라우저를 열지 못했습니다. 주소: {ISSUES}")
        self.about_problem.setVisible(not opened)

    # 상태

    def _confirm_erase(self, old: bool) -> tuple[bool, bool]:
        """(지울까, 옛 이름의 색인도 지울까). Enter를 눌러 지나치면 지우지 않는다."""
        box = QMessageBox(QMessageBox.Icon.Warning, "저장된 내용 모두 지우기",
                          "NoseOut이 저장한 내용을 모두 지울까요?", parent=self)
        box.setInformativeText("읽은 내용, 파일 이름, 받아쓴 글, 기록을 지우고 고른 폴더도 모두 뺍니다. 내 파일은 지우지 않습니다.\n"
                               "단축키 같은 설정과 받은 부품은 남습니다. 다시 찾으려면 폴더를 고르고 처음부터 읽어야 합니다.")
        yes = box.addButton("모두 지우기", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        also = QCheckBox(f"{erase.OLD_NAME}도 지우기")
        if old:
            box.setCheckBox(also)
        box.exec()
        return box.clickedButton() is yes, old and also.isChecked()

    def warn(self, title: str, text: str) -> None:
        """모두 지우기를 시작하지 못한 까닭. 단추가 있는 자리에 쓴다."""
        self.show_erasing(f"{title}. {text}")

    def follow_erase(self) -> None:
        """모두 지우기를 눌렀다. 지우는 동안 위의 내용이 길어져도 결과가 보이게 한다. 저절로 바뀐 안내 때문에 읽던 곳이 움직이지는 않는다."""
        self._follow = True

    def _show_erase_note(self, *_range) -> None:
        if self._follow:
            into_view(self.erase_note)

    def _unfollow(self) -> None:
        self._follow = self._follow and not self.erase_button.isEnabled()

    def show_erasing(self, text: str, busy: bool = False) -> None:
        changed = text != self.erase_note.text()
        self.erase_note.setText(text)
        self.erase_note.setVisible(bool(text))
        if changed:
            self._show_erase_note()
        if self._follow and not busy:
            QTimer.singleShot(1000, self, self._unfollow)       # 다시 센 수가 들어오면서 한 번 더 밀린다
        self.erase_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)

    def forget(self) -> None:
        """저장된 내용을 모두 지우는 중: 지난 현황에는 파일의 이름이 있다."""
        for key, label in self.stats_labels.items():
            if key != "device":              # 지우지 않는다: 그래픽카드의 이름뿐이다
                label.setText("지우는 중")
        self.stats_state.clear()
        self._failure_rows = []
        self.failures.clear()
        self.failure_reason.clear()
        self.failure_reason.hide()
        self.parts_button.hide()
        self.parts.tell({"media": "", "speech": ""})

    def stats_pending(self) -> None:
        self.stats_state.setText("세는 중입니다…")

    def show_stats(self, data: dict, jobs: dict) -> None:
        """data: stats.collect 결과(아직 없으면 빈 dict), jobs: App._job_texts (이름 모으기와 읽기의 상태)."""
        self.stats_labels["device"].setText(jobs.get("device", "세는 중입니다…"))
        if not data:
            self.stats_state.setText("세는 중입니다…")
            return
        names, ai, code = data.get("names", {}), data.get("ai", {}), data.get("code", {})
        self.stats_state.setText(f"{time.strftime('%H:%M:%S')}에 셌습니다.")
        if names.get("error"):
            text = f"열지 못함: {names['error']}"
        elif names.get("busy"):
            text = "만드는 중"
        elif not names.get("exists"):
            text = "아직 없음"
        else:
            text = f"파일 {names['files']:,}개, 폴더 {names['folders']:,}개" + (
                f", 열지 못한 곳 {names['trouble']:,}개" if names.get("trouble") else "")
        self.stats_labels["names"].setText(f"{text} · {jobs.get('names', '할 일 없음')}")
        if ai.get("error"):
            text = f"열지 못함: {ai['error']}"
        elif ai.get("busy"):
            text = "만드는 중"
        elif not ai.get("exists"):
            text = "아직 없음"
        else:
            text = ", ".join(f"{word} {ai[key]:,}개" for key, word in (("done", "다 읽음"), ("partial", "일부만 읽음"), ("pending", "기다림"),
                                                                    ("failed", "읽지 못함"), ("skipped", "건너뜀")) if ai[key] or key == "done")
        self.stats_labels["ai"].setText(f"{text}\n{jobs.get('ai', '할 일 없음')} · 찾을 수 있는 파일 {jobs.get('searchable', '세는 중')}"
                                        f" · 남은 파일 {jobs.get('remaining', '세는 중')}")
        counts = ai.get("speech") or {"done": 0, "waiting": 0, "failed": 0}
        text = f"받아씀 {counts['done']:,}개, 기다림 {counts['waiting']:,}개" + (
            f", 받아쓰지 못함 {counts['failed']:,}개" if counts["failed"] else "")
        self.stats_labels["speech"].setText(f"{text} · {jobs.get('speech', '할 일 없음')}")
        if code.get("error"):
            self.stats_labels["code"].setText(f"열지 못함: {code['error']}")
        else:
            self.stats_labels["code"].setText(f"파일 {code.get('done', 0):,}개" if code.get("exists") else "아직 없음")
        self.stats_labels["updated"].setText(
            f"내용 {stats.time_text(ai.get('last'))}, 파일 이름 {stats.time_text(names.get('checked_at'))}, 코드 {stats.time_text(code.get('last'))}")
        storage = data.get("storage", {})
        self.stats_labels["storage"].setText(
            f"모두 {stats.size_text(storage.get('total', 0))} (내용 {stats.size_text(storage.get('index', 0))}, 코드 "
            f"{stats.size_text(storage.get('code', 0))}, 파일 이름 {stats.size_text(storage.get('names', 0))}, 기록 파일 "
            f"{stats.size_text(storage.get('logs', 0))})")
        failures = list(ai.get("failures", []))
        if failures != self._failure_rows:
            self._failure_rows = failures
            self.failures.clear()
            for path, _reason in failures:
                self.failures.add(path)
            self.failure_reason.setText("고르면 까닭이 보입니다." if failures else "")
            self.failure_reason.setVisible(bool(failures))
        self.parts_button.setVisible(any(reason.endswith((parts.NO_TOOL, parts.OLD_TOOL)) for _, reason in self._failure_rows) and not usable_ffmpeg()
                                     or bool(counts["waiting"] and self.current().transcribe and self.speech_missing()))

    def _failure_selected(self, row: int) -> None:
        if 0 <= row < len(self._failure_rows):
            path, reason = self._failure_rows[row]
            self.failure_reason.setText(f"{path}\n{said(reason) or '까닭이 적혀 있지 않습니다.'}")


# 앱


class App(QObject):
    """트레이, 단축키, 두 서비스 스레드를 묶는다. 종료할 때 진행 중인 색인과 엔진을 정리한다."""

    run_index = Signal(list)
    search_reload = Signal()                     # 색인이 바뀌었다
    search_request = Signal(int, str, object, object, bool, object)
    search_probe = Signal(int, str, object, object)      # 예시를 확인한다 (_probe)
    name_probe = Signal(int, str, object, object)
    search_scope = Signal(list, list)
    capture_request = Signal(int, object, object)
    run_changes = Signal(list, list, list)
    release_engine = Signal()
    search_code_scope = Signal(list)
    search_rest = Signal()                       # 한동안 쓰지 않았으면 검색 엔진 끄기
    search_wake = Signal()                       # 검색 창을 열었다: 꺼 둔 엔진을 미리 켜기
    search_refresh = Signal()                    # AI 색인 중 끝낸 파일을 의미 검색에 반영
    name_scan = Signal(list, list, list, list)   # 이름 목록: 검색 폴더·제외·코드 폴더·이름 범위 전체 맞추기
    search_extra = Signal(list)                  # '내용 분석'으로 고른 파일 (검색 범위)
    run_files = Signal(list)                     # 그 파일만 분석
    name_apply = Signal(list, list)              # 이름 목록: 감시가 알려 준 변경만
    name_request = Signal(int, str, object, object, str)
    name_scope = Signal(list, list)
    stats_request = Signal(object)               # 설정의 '상태' 세기 (StatsService 스레드)
    name_scan_with = Signal(list, list, list, list, object)   # 이름 목록 맞추기 + 방식·UAC 허용·다시 등록
    name_poll = Signal()                         # USN 변경 기록 읽기 (ntfs.py)
    tidy_index = Signal()                        # 앱이 갑자기 꺼져 남은 임시 폴더 지우기
    run_transcripts = Signal(list, list)         # 말한 내용 받아쓰기: 검색 폴더, 제외
    erase_request = Signal(bool)                 # 범위 밖의 파일과 지운 것의 흔적을 색인에서 지우기: 앱을 막 켰는가
    erase_all_request = Signal(object)           # 저장된 내용 모두 지우기: 설정 폴더
    let_go = Signal()                            # 다른 스레드의 색인 연결 닫기

    speech_missing = staticmethod(speech.missing)     # 받아쓰기에 없는 부품. 테스트가 바꾼다
    choose_device = True                              # 테스트는 끈다: 이 PC의 그래픽카드를 재지 않는다
    ask_pace = Signal()                          # 이 PC의 빠르기 재기 (SearchService.measure)
    settle_device = Signal()                     # 무엇으로 읽을지 정해 두기 (IndexService.settle_device)
    device_changed = Signal()                    # 무엇으로 읽을지 정했거나 바뀌었다 (Chooser.changed)

    def __init__(self, qt_app: QApplication, base: Path, search_config=None, index_factory=None,
                 register_hotkey: bool = True, setup: bool = True, hotkey_backend=None, startup=None,
                 name_backend: dict | None = None, speech_factory=None, capture_factory=None, erasing: erase.Outcome | None = None):
        """hotkey_backend: (RegisterHotKey, UnregisterHotKey) 대체(테스트). startup: prefs.Startup(테스트는 MemoryRun).
        `erasing`: 지난번에 모두 지우다가 꺼졌고 아직 남은 것이 있다. 앱은 켜되, 다 지울 때까지 새로 저장하지 않는다."""
        super().__init__()
        self.sweeper = Sweeper(self, self._at_rest)      # 스레드를 만들기 전에
        self.qt = qt_app
        self.base = base
        self.chooser: devices.Chooser | None = None      # 엔진을 어느 장치로 돌릴지 정하는 것 (start). 엔진을 받아서 쓰면 없다
        self._own_engines = self.choose_device and search_config is None and index_factory is None
        self.settings_path = base / "settings.json"
        # settings.json을 읽지 못했고 그 뒤로 사용자가 설정을 저장한 적이 없다: "locked"(열지 못함) | "damaged"(내용이 깨짐)
        self.settings_lost = ""
        self._unsaved: dict = {}       # 그 사이 사용자가 바꿔 지금 적용했지만 저장하지 못한 것. 되살린 설정보다 우선한다
        settings_notice = ""
        try:
            self.settings = Settings.read(self.settings_path)
        except SettingsUnreadable as problem:
            log.error("settings unreadable (%s)", "open" if problem.data is None else "content", exc_info=True)
            self.settings = Settings()
            settings_notice = self._settings_notice(problem)
        self.db = base / "index.sqlite"
        self.code_db = base / "code.sqlite"   # 코드 색인: 일반 색인과 같은 설정 폴더의 별도 파일
        self.startup = startup if startup is not None else prefs.Startup()
        apply_theme(self.qt, self.settings.theme)

        self.window = SearchWindow()
        self.window.set_view(self.settings.result_view)
        self.window.preview.index = self.db
        self.window.geometries = {"small": list(self.settings.window_small), "large": list(self.settings.window_large)}
        self.window.apply_geometry()
        self.window.hidden.connect(self._save_window)
        first_run = not self.settings_path.exists()
        # 폴더 화면은 설정 창의 '폴더' 묶음에 들어간다.
        self.folders = FoldersDialog(self.settings.folders, exclusions=self.settings.exclusions,
                                     watch=self.settings.watch, code_folders=self.settings.code_folders,
                                     code_editor=self.settings.code_editor, name_folders=self.settings.name_folders,
                                     extra_files=self.settings.extra_files, name_method=self.settings.name_method)
        self.preferences = SettingsDialog(self.folders, lambda: self.settings, self.apply_preferences, self.startup,
                                          self.window)
        self.preferences.base = base
        self.preferences.speech_missing = lambda: self.speech_missing()
        self.preferences.hotkey_idle = lambda: self.hotkey_live and not self.hotkey.registered
        self.preferences.load(self.settings)
        self.preferences.refresh_requested = self.refresh_stats
        self.preferences.erase_requested = self.erase_everything
        self.folders.name_folders_changed.connect(self._save_name_folders)
        self.folders.extra_changed.connect(self._save_extra)
        self.may_setup = setup
        self.setup = self._new_setup() if first_run and setup else None
        self.updates = updates.Updates(lambda: self.settings, self._save_updates, lambda: self._read_updates() is not None,
                                       newcomer=self._newcomer(self.settings))
        self.quitting = False
        self.window.update_line.allow(False)      # 차례가 되면 (_one_line)
        self.window.update_line.attach(self.updates)
        self.preferences.update_row.attach(self.updates)
        self.window.analyzable = self._analyzable
        self.window.indexed = lambda hit: stats.holds(self.code_db if hit.kind == "code" else self.db, hit.path)
        self.window.analyze.connect(self.analyze_file)
        self.window.code_editor = self.settings.code_editor
        self.folders.code_changed.connect(self._save_code_folders)
        self.folders.editor_changed.connect(self._save_editor)
        self.window.go.connect(self.go)
        self.window.searched.connect(self._searched)
        self.window.ask.wanted.connect(self._get_parts)
        self.window.ask.put_off.connect(self._parts_later)
        self.window.ask.source.clicked.connect(lambda: self.show_settings("parts"))
        self.preferences.parts.changed.connect(self._ask_parts)
        self.preferences.closed.connect(self._one_line)
        self.window.open_settings.connect(self.show_settings)
        self.window.open_parts.connect(lambda: self.show_settings("parts"))
        self.folders.open_parts.connect(lambda: self.show_settings("parts"))
        self.preferences.parts.ready.connect(self._part_ready)
        self.preferences.parts.go.connect(self.go)
        self.folders.settled.connect(self._settle_scope)
        self.preferences.closed.connect(self._start_over)
        self._undoable = False                 # 설정 창에서 빼거나 제외한 것이 있어 창을 닫을 때 지운다
        self._fresh = False                    # 저장된 내용을 모두 지웠다: 첫 실행 창을 다시 띄운다
        # 작업 상태: 이름 등록과 내용(AI) 분석을 따로 (검색 창 아래 줄, 설정 > 상태, 결과 없음 안내)
        self.name_job = {"state": "idle", "added": 0}
        self.ai_job = {"state": "idle", "done": 0, "total": 0, "planned": False, "standing": None}
        self.auto_job = False                  # 저절로 반영하는 작업이다
        self._left = pace.Left()               # 보이는 남은 시간
        self.last_stats: dict = {}
        self._to_tell: tuple | None = None       # 남은 파일을 다시 센 뒤에 낼 트레이 알림 (_tell_tray)
        self.left_files: list | None = None      # 다 읽지 못하고 남은 파일(retries.Left). 안내에 나오는 수는 모두 이것이다. 아직 모르면 None
        # 받아쓰기: idle(할 일 없음) | running | paused | stopped(다음 색인 시작·앱 시작까지) | failed(위와 같음)
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.left: list[str] = []              # 끌 때 제때 끝나지 않은 스레드 (main)
        self.speech_active = False             # 색인 스레드에서 받아쓰는 중이거나 큐에 넣었다
        self._parts_came = False               # 받아쓰기를 시작한 뒤에 부품을 받았다
        self._example_kinds = False
        self.examples = Examples(lambda: self.window.isVisible() and not self.quitting and self.window.idle())
        self.examples.changed.connect(self.window.offer_examples)
        self.examples.ask.connect(self._probe)
        self.window.typing.connect(self.examples.go_on)                 # 쓰는 동안은 확인하지 않는다: 검색이 기다리지 않는다
        self.window.shown.connect(self.examples.forget)                 # 숨어 있던 사이 날이 바뀌었을 수도 있다
        self.window.kind_filter.currentIndexChanged.connect(lambda _: self.examples.forget(hide=True))
        self.missed: dict[str, str] = {}       # FFmpeg가 없어 빠졌다가, 받은 뒤 이어서 분석하는 영상·녹음 (비교용 경로 → 경로)
        self.folders.changed.connect(self._save_folders)
        self.folders.exclusions_changed.connect(self._save_exclusions)
        self.index_active = False
        self._queued_files: list[str] = []     # 도는 작업이 끝나기를 기다리는 '내용 분석' 파일
        self.name_method_state: dict = {}

        # 검색 서비스 스레드
        self.search_thread = QThread()
        self.search = SearchService(self.db, search_config, self.settings.folders, self.settings.exclusions,
                                    code_db=self.code_db, code_roots=self.settings.code_folders)
        self.search.moveToThread(self.search_thread)
        self.search_thread.started.connect(self.search.start)
        self.window.query.connect(self._query)
        self.search.results.connect(self.window.show_results)
        self.search.early.connect(self.window.show_early)
        self.search_rest.connect(self.search.rest)
        self.search_wake.connect(self.search.wake)
        self.window.shown.connect(self.search_wake)
        self.window.dated.connect(self._engine_used)
        self.search.busy = lambda: self.quitting or self.index_active or self.speech_active or self.captures.busy
        self.search.awake.connect(self.window.engine_is_awake)
        self.search.awake.connect(self.examples.forget)
        self._rest_timer = QTimer(self)
        self._rest_timer.setInterval(REST_CHECK_MS)
        self._rest_timer.timeout.connect(self._rest_engine)
        self.search.failed.connect(self.window.show_error)
        self.search.ready.connect(self.window.engine_is_ready)
        self.search_reload.connect(self.search.reload)
        self.search_request.connect(self.search.search)     # 다른 스레드라 큐로 전달된다
        self.search_scope.connect(self.search.set_scope)
        self.search_code_scope.connect(self.search.set_code_scope)
        self.search_refresh.connect(self.search.refresh)
        self.search_extra.connect(self.search.set_extra)
        self.search.extra_files = {pathkey.plain(os.path.abspath(f)) for f in self.settings.extra_files}
        self.search.refreshed.connect(self._search_refreshed)
        self.ask_pace.connect(self.search.measure)
        self.search.paced.connect(self._paced)
        self.search_probe.connect(self.search.probe)
        self.search.probed.connect(self.examples.answer)
        self.search.ready.connect(self._search_ready)
        self._pace_asked = self._pace_waits = self._pace_known = False
        self._search_pace: float | None = None  # 글로 찾는 엔진의 빠르기 (pace.probe)
        self.device_changed.connect(self._device_changed)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(REFRESH_MS)
        self._refresh_timer.timeout.connect(self.search_refresh)

        # 캡처로 찾기: 몇 초 걸리므로 글로 찾는 스레드와 따로 돈다
        self.capture_thread = QThread()
        self.captures = CaptureService(self.db, self.settings.folders, self.settings.exclusions, capture_factory)
        self.captures.extra_files = set(self.search.extra_files)
        self.captures.moveToThread(self.capture_thread)
        self.window.capture_query.connect(self._capture_query)
        self.window.superseded.connect(self._superseded)
        self.capture_request.connect(self.captures.find)
        self.captures.picture.connect(self.window.show_capture)
        self.captures.found.connect(self.window.show_capture_results)
        self.captures.failed.connect(self.window.show_capture_error)
        # 바로 부른다: 찾기가 끝났다고(busy) 한 뒤에 알면 그 틈에 검색 엔진을 끌 수 있다
        self.captures.found.connect(self._capture_ended, Qt.ConnectionType.DirectConnection)
        self.captures.failed.connect(self._capture_ended, Qt.ConnectionType.DirectConnection)
        self.search_scope.connect(self.captures.set_scope)
        self.search_extra.connect(self.captures.set_extra)

        # 빠른 이름 검색: 이름 목록(names.sqlite)을 쓰는 스레드와 읽는 스레드. 엔진·AI 색인 스레드와 따로 돈다.
        self.names_db = base / "names.sqlite"
        self.name_thread = QThread()
        self.names = NameService(self.names_db, **(name_backend or {}))
        self.names.moveToThread(self.name_thread)
        self.name_scan.connect(self.names.scan)
        self.name_scan_with.connect(self.names.scan_with)
        self.name_poll.connect(self.names.poll)
        self.names.method_state.connect(self._name_method_state)
        self.names.respelled.connect(self._folders_respelled)
        self.names.stage.connect(self._name_stage)
        self.names.dating.connect(self.window.set_dating)
        self.folders.name_method_changed.connect(self._save_name_method)
        self.folders.name_walk_check.connect(lambda: self._scan_names(force=True, method="auto"))
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_MS)
        self._poll_timer.timeout.connect(self._poll_names)
        self.name_apply.connect(self.names.apply)
        self.names.changed.connect(self._names_changed)
        self.names.finished.connect(self._names_finished)
        self.names.failed.connect(self._names_failed)
        # 다른 스레드의 신호는 lambda에 잇지 않는다: 그 스레드에서 불려 화면을 함께 건드리게 된다
        self.names.progress.connect(self._show_name_progress)
        self.names.finished.connect(self._show_names_finished)
        self.names.paused_changed.connect(self._show_names_paused)
        self.names.progress.connect(self._name_progress)
        self.names.paused_changed.connect(self._name_paused)
        # 일시정지·중지는 이름 스레드가 걷는 중에도 바로 닿아야 한다(Event·Condition만 바꾸는 함수)
        self.folders.name_pause.connect(self.names.request_pause, Qt.ConnectionType.DirectConnection)
        self.folders.name_resume.connect(self.names.resume, Qt.ConnectionType.DirectConnection)
        self.folders.name_cancel.connect(self.names.request_cancel, Qt.ConnectionType.DirectConnection)
        self.folders.name_rescan.connect(lambda: self._scan_names(force=True, prompt=self.settings.name_method == "ntfs"))
        self.name_search_thread = QThread()
        self.name_search = NameSearchService(self.names_db, self._named(), self.settings.exclusions)
        self.name_search.moveToThread(self.name_search_thread)
        self.window.name_query.connect(self._name_query)
        self.name_request.connect(self.name_search.search)
        self.name_search.results.connect(self.window.show_name_results)
        self.name_scope.connect(self.name_search.set_scope)
        self.name_probe.connect(self.name_search.probe)
        self.name_search.probed.connect(self.examples.answer)
        self._names_timer = QTimer(self)   # 등록 중 커밋마다 다시 찾지 않고 0.3초에 한 번
        self._names_timer.setSingleShot(True)
        self._names_timer.setInterval(300)
        self._names_timer.timeout.connect(self.window.refresh_names)
        self._names_timer.timeout.connect(lambda: self.name_job["state"] == "running" or self.examples.forget(only_shown=True))

        # 색인 서비스 스레드
        self.index_thread = QThread()
        self.indexing = IndexService(self.db, index_factory, code_db=self.code_db, speech_factory=speech_factory)
        self.indexing.moveToThread(self.index_thread)
        self.run_index.connect(self.indexing.run)
        self.folders.start_indexing.connect(self.start_indexing)
        # 색인 run이 스레드를 차지하므로 큐에 넣으면 끝난 뒤에야 중지된다. Event만 바꾸는 함수라 즉시 호출해도 안전하다.
        self.folders.stop_indexing.connect(self.indexing.request_stop, Qt.ConnectionType.DirectConnection)
        self.folders.pause_indexing.connect(self.indexing.request_pause, Qt.ConnectionType.DirectConnection)
        self.folders.resume_indexing.connect(self.indexing.resume, Qt.ConnectionType.DirectConnection)
        self.indexing.paused_changed.connect(self._index_paused)
        self.indexing.planned.connect(self._index_planned)
        self.indexing.progress.connect(self._show_index_progress)
        self.indexing.progress.connect(self._index_progress)
        self.indexing.standing.connect(self._standing)
        self.indexing.status.connect(self.folders.indexing_status)
        self.indexing.finished.connect(self._index_finished)
        self.indexing.failed.connect(self._index_failed)
        self.run_changes.connect(self.indexing.run_changes)
        self.run_files.connect(self.indexing.run_files)
        self._tell_indexing()
        self.release_engine.connect(self.indexing.release_engine)
        # 말한 내용 받아쓰기: 색인 스레드가 비었을 때만 돈다
        self.run_transcripts.connect(self.indexing.transcribe)
        self.tidy_index.connect(self.indexing.tidy)
        self.settle_device.connect(self.indexing.settle_device)
        self.indexing.pace = self._pace
        self.indexing.heard.connect(self._speech_progress)
        self.indexing.transcribed.connect(self._speech_ended)
        self.folders.pause_speech.connect(self._pause_speech)
        self.folders.resume_speech.connect(self._resume_speech)
        self.folders.stop_speech.connect(self._stop_speech)
        self._speech_refresh = QTimer(self)     # 받아쓴 문장을 검색에 반영하는 간격
        self._speech_refresh.setSingleShot(True)
        self._speech_refresh.setInterval(SPEECH_REFRESH_MS)
        self._speech_refresh.timeout.connect(self.search_refresh)
        self._speech_due: float | None = None   # 멈춘 받아쓰기나 비운 구간을 이때(monotonic) 다시 한다
        self._speech_troubles = 0
        self._speech_look = QTimer(self)
        self._speech_look.setInterval(SPEECH_LOOK_MS)
        self._speech_look.timeout.connect(self._speech_again)

        # 지운 것의 흔적 정리와 모두 지우기 (erase.py)
        self.erasing: dict | None = None        # 모두 지우는 중: {"old": 옛 이름의 색인도}
        self._still = erasing                   # 켤 때 아직 남아 있던 것
        self._short: set[str] = set()           # 디스크가 모자라 흔적을 정리하지 못하고 있는 것: index | names
        self.names.short.connect(self._names_short)
        self.erase_request.connect(self.indexing.erase)
        self.erase_all_request.connect(self.indexing.erase_everything)
        self.indexing.erased.connect(self._erased)
        self.indexing.all_erased.connect(self._all_erased)
        self.let_go.connect(self.search.let_go)
        self.let_go.connect(self.names.shutdown)
        self.let_go.connect(self.name_search.shutdown)
        self._erase_timer = QTimer(self)
        self._erase_timer.setSingleShot(True)
        self._erase_timer.timeout.connect(self._tidy_now)

        # 폴더 감시 (6단계): 이벤트를 화면 스레드에서 모아, 색인 스레드가 쉬고 있을 때 같은 큐로 넘긴다.
        # 설정 폴더(색인·로그·임시 파일)의 변경은 듣지 않는다: 자기 쓰기로 감시가 다시 돌지 않게.
        # 드라이브 전체를 이름 범위로 감시하면 앱 데이터·캐시 쓰기 알림이 쏟아진다: 시스템 폴더는 이벤트 단계에서 버린다
        # (이름 목록에도 넣지 않는 폴더라 결과는 같다).
        ignore = [base] + [f for f in rules._system_folders() if os.path.isdir(f)]
        self.watch = WatchService(self._watched(), self.settings.exclusions, ignore=ignore,
                                  enabled=self.settings.watch, busy=lambda: self.index_active,
                                  index=[self.db, self.code_db], name_roots=self.settings.name_folders,
                                  extra_files=self.settings.extra_files)
        self.watch.dispatch.connect(self._auto_index)
        self.watch.names_changed.connect(self._names_watch)
        self.watch.names_written.connect(self.names.rewritten)
        self.watch.state_changed.connect(self._watch_state)
        self.watch.engine_idle.connect(self.release_engine)
        self.folders.watch_toggled.connect(self._toggle_watch)
        self.folders.stop_indexing.connect(self.watch.hold)
        self.folders.stop_indexing.connect(self._drop_queued_files)

        # 상태: 다른 스레드에서 읽기만 한다. 세는 중에 다시 요청되면 끝난 뒤 한 번 더 센다.
        self.stats_thread = QThread()
        self.stats_service = StatsService()
        self.stats_service.moveToThread(self.stats_thread)
        # 끌 때 화면이 다른 스레드의 답을 기다리지 않게: 서비스는 제 스레드가 끝날 때 그 스레드에서 연결과 엔진을 닫는다(quit)
        for thread, service in ((self.search_thread, self.search), (self.capture_thread, self.captures), (self.name_thread, self.names),
                                (self.name_search_thread, self.name_search)):
            thread.finished.connect(service.shutdown, Qt.ConnectionType.DirectConnection)
        self.stats_request.connect(self.stats_service.collect)
        self.stats_service.ready.connect(self._stats_ready)
        self._stats_busy = False
        self._stats_again = False
        self._stats_old = False           # 작업이 끝났는데 아직 다시 세지 않았다: 그 전에 센 남은 수를 말하지 않는다
        self._ask = start.Ask()           # 부품을 받을지 물을 것. 차례가 되어야 보인다(_one_line)
        self._counted = False             # 켠 뒤 한 번은 세어 보았다
        self._busy_at = self._got_at = time.monotonic()      # 마지막으로 일하고 있던 때, 부품을 받고 있던 때
        self._soon_since: float | None = None
        self._settle = QTimer(self)
        self._settle.setSingleShot(True)
        self._settle.timeout.connect(self._one_line)
        self.updates.changed.connect(self._one_line)
        self.window.shown.connect(self._one_line)
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(STATS_MS)
        self._stats_timer.timeout.connect(self.refresh_stats)

        # 트레이
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("NoseOut 검색")
        menu = QMenu()
        self.action_open = QAction("검색 창 열기", menu)
        self.action_folders = QAction("폴더…", menu)
        self.action_settings = QAction("설정…", menu)
        self.action_quit = QAction("종료", menu)
        self.action_open.triggered.connect(self.window.summon)
        self.action_folders.triggered.connect(self.show_folders)
        self.action_settings.triggered.connect(self.show_settings)
        self.action_quit.triggered.connect(self.quit)
        menu.addAction(self.action_open)
        menu.addAction(self.action_folders)
        menu.addAction(self.action_settings)
        menu.addSeparator()
        menu.addAction(self.action_quit)
        uses.flat_menu(menu)
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        # Windows 11의 숨김 트레이에 접근하기 어려울 때도 같은 메뉴로 종료할 수 있다.
        self.window.menu_button.setMenu(menu)
        self.window.folding.app_menu = menu
        self.tray.activated.connect(self._tray_activated)

        # 전역 단축키 (창의 핸들로 등록)
        self.hotkey = hotkey.GlobalHotkey(int(self.window.winId()), self.settings.hotkey, *(hotkey_backend or ()))
        self.hotkey.pressed.connect(self.window.summon)
        self.qt.installNativeEventFilter(self.hotkey)
        # 실제로 등록하는가: 끈 테스트는 바꾼 단축키도 시스템에 등록하지 않는다(대체 구현을 주면 그것으로 등록)
        self.hotkey_live = register_hotkey or hotkey_backend is not None
        if self.hotkey_live and not self.hotkey.register():
            self._hotkey_notice()
        if settings_notice:
            self.window.notice.say("settings", settings_notice)
            self.folders.log.appendPlainText(settings_notice)
        self.end_process = None      # 끄기 시작하고 QUIT_SECONDS가 지나면 부른다. main()이 정한다
        self.qt.aboutToQuit.connect(self.quit)
        # 색과 글자 크기: 밝고 어두움과 고대비는 Qt가 알려 주고, Windows의 텍스트 크기는 앱으로 돌아올 때 다시 읽는다
        self._hints = QGuiApplication.styleHints()
        self._accessibility = self._hints.accessibility()
        self._hints.colorSchemeChanged.connect(self.restyle)
        self._accessibility.contrastPreferenceChanged.connect(self.restyle)
        self.qt.paletteChanged.connect(self._system_colors_changed)
        self.qt.applicationStateChanged.connect(self._came_back)

    def restyle(self, *_args) -> None:
        """열려 있는 창 모두를 지금 색과 글자 크기로 함께 바꾼다."""
        for window in (self.window, self.setup, self.preferences, self.preferences.parts, self.preferences.licenses):
            if window is not None:
                window.restyle()
        self.tray_menu.setStyleSheet(look.menu_sheet(look.current()))        # 열려 있어도 바로 바뀐다

    def _system_colors_changed(self, *_args) -> None:
        """고대비를 켠 채 다른 고대비 테마로 바꾸면 고대비인지도 밝고 어두움도 그대로라 색만 바뀐다."""
        if look.high_contrast() and look.current() != self.window.colors:
            self.restyle()

    def _came_back(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive and look.text_scale_changed():
            self.restyle()

    def _settings_notice(self, problem: SettingsUnreadable) -> str:
        """켤 때 읽지 못한 설정 파일을 알리는 글. 깨진 내용은 바로 사본을 남긴다."""
        head = f"설정 파일을 읽지 못해 기본 설정으로 시작했습니다({problem})."
        self.settings_lost = "locked" if problem.data is None else "damaged"
        if problem.data is None:
            return (f"{head} 원래 파일은 그대로 두었습니다. 다른 프로그램이 쓰는 중일 수 있으니 NoseOut을 끄고 다시 켜 보세요. "
                    "끄지 않아도 파일이 열린 뒤 설정을 바꾸면 원래 설정을 되살립니다. 그때까지는 설정을 바꿔도 저장하지 않습니다.")
        try:
            kept = prefs.keep_copy(self.settings_path, problem.data)
        except OSError as error:
            log.warning("damaged settings could not be copied: %s", logs.describe(error))
            return (f"{head} 원래 파일은 그대로 두었습니다. 사본을 남길 수 없어({error.strerror or error}) 그때까지는 설정을 바꿔도 "
                    "저장하지 않습니다.")
        log.info("damaged settings kept as %s", kept.name)
        return (f"{head} 원래 파일은 설정 폴더에 {kept.name} 파일로 보관했습니다. 읽은 내용은 그대로 있으니 폴더를 "
                "다시 고르면 이어서 쓸 수 있습니다.")

    def _regain_settings(self) -> bool:
        """켤 때 읽지 못한 설정 파일이 이제 읽히면 그것을 지금 설정으로 삼는다. 읽지 못한 사이 일어난 일(_unsaved)과 옮긴 창이 저장돼 있던 것보다
        우선이고, 나머지는 저장돼 있던 값이다. 지금 바꾸는 것은 부른 쪽이 그 위에 얹는다."""
        if not self.settings_lost or not self.settings_path.exists():
            return False
        try:
            saved = Settings.read(self.settings_path)
        except SettingsUnreadable as problem:
            self.settings_lost = "locked" if problem.data is None else "damaged"
            return False
        log.info("settings became readable")
        before, self.settings = self.settings, replace(saved, **self._unsaved)
        # 부른 쪽이 곧 저장한다. 그것이 안 되면 한 칸씩 저장하는 것들이 저장할 때 자기 것은 함께 쓴다 (_save_updates)
        self.settings_lost, self._unsaved = "", {k: v for k, v in self._unsaved.items() if k in OWN_FIELDS}
        for kind in Notice.KINDS:
            self.window.notice.unsay(kind)
        self.window.code_editor = self.settings.code_editor
        if self.window.view_mode.currentData() == before.result_view:
            self.window.set_view(saved.result_view)
        self.window.restore_geometry({"small": saved.window_small, "large": saved.window_large})
        apply_theme(self.qt, saved.theme)
        self.folders.show_scope(self.settings)
        self.preferences.load(self.settings)
        if self.hotkey_live and not self.hotkey.change(saved.hotkey):
            self._hotkey_notice()
        elif not self.hotkey_live:
            self.hotkey.text = saved.hotkey
        self._extra_changed()
        self._scope_changed()
        if self.settings.watch != before.watch:
            self.watch.set_enabled(self.settings.watch)
        self._choose_device()
        if saved.transcribe != before.transcribe:
            self._speech_toggled()
        self.updates.regained(self._newcomer(saved))
        return True

    def _save_settings(self, settings: Settings) -> None:
        """settings.json을 통째로 쓰는 곳은 여기뿐이다(새 버전 알림은 자기 칸만 쓴다: _save_updates). 저장된 설정을 읽지 못한 채로는
        덮어쓰지 않는다(OSError)."""
        if self.settings_lost and self.settings_path.exists():
            self._give_up_damaged()
        settings.save(self.settings_path)
        self.settings_lost, self._unsaved = "", {}
        self.window.notice.unsay("save")

    def _give_up_damaged(self) -> None:
        """덮어써도 되는지 쓰기 직전에 다시 본다. 되살리려고 읽은 뒤에 잠금이 풀렸을 수 있으므로 앞의 판정을 믿지 않는다. 지금 읽은 내용이 깨져
        있고, 바로 그 내용의 사본을 남겼고, 그 사이 바뀌지 않았을 때만 돌아온다."""
        raw = prefs.read_settings(self.settings_path, tries=1)
        try:
            Settings.parse(raw)
        except SettingsUnreadable:
            kept = prefs.keep_copy(self.settings_path, raw)
            log.info("damaged settings kept as %s", kept.name)
            if prefs.read_settings(self.settings_path, tries=1) == raw:
                return
        raise OSError(errno.EBUSY, "설정 파일이 방금 바뀌어 덮어쓰지 않음")

    @staticmethod
    def _newcomer(settings: Settings) -> bool:
        return not (settings.folders or settings.name_folders or settings.code_folders)

    def _read_updates(self) -> dict | None:
        """설정 파일을 다시 읽어 새 버전 알림의 켬·끔을 파일의 지금 값으로 맞추고, 파일의 내용을 준다. 앱 밖에서 끈 것을 켬으로 되돌리거나
        그대로 접속하지 않으려는 것이다. 읽을 수 없거나, 켤 때 읽지 못한 설정을 아직 되살리지 않았거나, 파일이 없으면(첫 설정 전) None."""
        if self.settings_lost:
            return None
        try:
            raw = prefs.read_settings(self.settings_path, tries=1)      # 화면 스레드라 기다리지 않는다
            self.settings.update_check, data = Settings.parse(raw).update_check, json.loads(raw)
        except FileNotFoundError:
            return None
        except (OSError, SettingsUnreadable, RecursionError) as error:
            log.warning("settings could not be read again: %s", error)
            return None
        return data

    def _save_updates(self, keep: bool = False, **values) -> bool:
        """새 버전 알림의 칸(과 찾아 본 횟수, 부품을 [나중에]로 미룬 것)만 저장한다: 쓰기 직전에 파일을 다시 읽어 나머지 칸은 그대로 둔다. 저장하지 못하면 False이고 지금 설정도 바꾸지
        않는다. keep: 이미 일어난 일(확인한 때, 처음 쓴 날)이라 지금 설정에 남겨 두었다가 다음에 저장할 때 함께 쓴다. 첫 설정을 마치지 않았거나
        설정을 읽지 못했으면 쓰지 않는다: 첫 설정 창이 다시 나오지 않거나, 다시 켜면 읽힐 수 있는 설정을 덮어쓴다."""
        with erase.SETTINGS:
            return self._write_updates(keep, values)

    def _write_updates(self, keep: bool, values: dict) -> bool:
        data = self._read_updates()
        saved = data is not None
        if saved:
            if self.erasing:         # 모두 지우는 중이다: 다시 읽은 폴더를 되살리지 않는다
                data = {**data, **erase.FRESH}
            waiting = {k: v for k, v in self._unsaved.items() if k in OWN_FIELDS}
            try:
                prefs.atomic_write(self.settings_path, json.dumps(
                    {**data, "update_check": self.settings.update_check, **waiting, **values}, ensure_ascii=False, indent=2))
                self._unsaved = {k: v for k, v in self._unsaved.items() if k not in waiting}
            except OSError:
                log.exception("update settings save failed")
                saved = False
        if saved or keep:
            for name, value in values.items():
                setattr(self.settings, name, value)
        if keep and not saved:
            self._unsaved.update(values)
        return saved

    def _hotkey_notice(self) -> None:
        self.window.notice.say("hotkey", f"{self.hotkey.error} 작업 표시줄의 NoseOut 아이콘을 눌러 검색 창을 열 수 있습니다.", "hotkey")

    def start(self) -> None:
        self.sweeper.everything()            # 켜며 만든 것을 처음 보는 데 15밀리초쯤 걸린다: 창을 띄우기 전에 해 둔다
        if self._own_engines:
            self.chooser = engine.chooser = devices.Chooser(self.base, only_cpu=self.settings.device == "cpu")
            self.chooser.changed = self.device_changed.emit
        if self._still is not None:          # 스레드보다 먼저: 아직 지우지 못한 색인을 열지 않는다
            self.settings = replace(self.settings, **erase.FRESH)
            self._seal({"old": bool((erase.asked(self.base) or {}).get("old")), "had_old": False})
        self.stats_thread.start()
        if self.settings.launch_at_login and self.startup.supported and self.startup.state() == "moved":
            # EXE 폴더를 옮긴 뒤 처음 실행: 이 앱이 만든 시작 항목만 지금 위치로 고친다
            try:
                self.startup.enable()
                log.info("startup entry moved to the current exe")
            except prefs.StartupError:
                log.exception("startup entry update failed")
        self.name_thread.start()
        self.name_search_thread.start()
        self._poll_timer.start()
        # 이름 목록: 저장된 목록으로 바로 찾을 수 있고, 꺼져 있던 동안의 변경은 뒤에서 맞춘다(처음이면 등록)
        if not self.settings_lost:       # 설정을 읽지 못해 범위가 빈 것이면 맞추지 않는다: 등록해 둔 이름이 모두 지워진다
            self._scan_names()
        self.search_thread.start()
        self._rest_timer.start()
        if self.setup is not None:
            self._ask_pace()
        self.capture_thread.start()
        self.index_thread.start()
        if self._still is None:
            self.tidy_index.emit()   # 색인 작업보다 먼저 큐에 들어간다
            self._narrow()
            self.erase_request.emit(True)
        else:
            self._all_erased(self._still)
        self.settle_device.emit()    # 켤 때의 지우기보다 뒤에: 처음이면 몇십 초 걸리기도 한다
        self.updates.start(note_day=not self.settings_lost)
        self.watch.start()
        if parts.state(parts.PARTS["ffmpeg"], self.preferences.parts.root) == parts.READY:
            self._media_came()   # 받아 두고 읽지 않은 채로 껐으면 다시 켜도 알린다
        self.watch.reconcile()   # 앱이 꺼져 있던 동안 놓친 변경 확인 (이미 색인한 폴더만)
        if len(self.watch.batcher):
            # 놓친 변경 확인이 곧 시작되고, 끝나면 받아쓰기를 부른다. 지금 시작하면 엔진을 켜자마자 물러났다가 다시 켠다.
            QTimer.singleShot(SPEECH_WAIT_MS, self._start_speech)      # 그 확인이 시작되지 않았을 때를 위해
        else:
            self._start_speech()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
            hint = f"{self.settings.hotkey} 또는 작업 표시줄의 NoseOut 아이콘으로 검색 창을 엽니다." if self.hotkey.registered \
                else "작업 표시줄의 NoseOut 아이콘으로 검색 창을 엽니다."
            self.tray.showMessage("NoseOut이 실행 중입니다", hint, app_icon(), 4000)
        # 트레이에서 시작: 트레이를 쓸 수 없거나 첫 설정이면 창을 연다(창도 트레이도 없는 상태를 만들지 않는다)
        if not (self.settings.start_in_tray and QSystemTrayIcon.isSystemTrayAvailable()) or self.setup is not None:
            self.window.summon()
            QTimer.singleShot(0, self.window.summon)  # 이벤트 루프가 시작된 뒤에도 전경 표시를 요청한다
        QTimer.singleShot(DRESS_MS, self.preferences.dress)
        self.refresh_stats()
        if self.setup is not None:
            QTimer.singleShot(0, self.setup.show)  # 첫 실행: 폴더를 한 번에 고른다(모달 아님: 검색 창도 쓸 수 있다)
        self._start_over()

    # 첫 실행

    def _new_setup(self) -> SetupDialog:
        setup = SetupDialog(setup_candidates(), os.environ.get("SystemDrive", "C:") + "\\", self.window)
        setup.accepted.connect(self._setup_accepted)
        setup.rejected.connect(lambda: self._persist(lost="다음에 켜면 처음에 폴더를 고르는 창이 다시 나옵니다."))   # 저장하면 다시 묻지 않는다
        return setup

    def _setup_accepted(self) -> None:
        """고른 것을 더한다. 이 창이 떠 있는 동안 설정 창에서 고른 것이 있어도 빼지 않는다."""
        def joined(old: list[str], new: list[str]) -> list[str]:
            return old + [path for path in new if not any(scope.same(path, one) for one in old)]

        if self.erasing:
            return
        chosen = self.setup.chosen()
        folders = joined(self.settings.folders, chosen)
        names = {"name_folders": joined(self.settings.name_folders, [self.setup.drive])} if self.setup.drive_box.isChecked() else {}
        if self._change_scope(folders=folders, **names) and chosen:
            self.start_indexing(folders)
        self.window.summon()

    def _start_over(self) -> None:
        """저장된 내용을 모두 지웠으면 처음 켰을 때처럼 폴더를 고르는 창을 띄운다. 설정 창에서 결과를 읽는 중이면 그 창을 닫은 뒤에."""
        if not self._fresh or self.quitting or self.erasing or self.preferences.isVisible():
            return
        self._fresh = False
        if self.may_setup and self._nothing_chosen() and not self.settings_lost:
            self.go("folders")

    def _ask_pace(self) -> None:
        """이 PC의 빠르기를 한 번 잰다. 검색 엔진이 준비된 다음 차례라 기다리지 않아도 된다. 무엇으로 읽을지 정하느라 재는 중이면 서로 느려지므로
        정한 뒤에 한다 (_device_changed)."""
        self._pace_waits = not self._pace_asked and self.chooser is not None and self.chooser.undecided
        if not self._pace_asked and not self._pace_waits:
            self._pace_asked = True
            self.ask_pace.emit()

    def _paced(self, probe: float | None) -> None:
        self._search_pace, self._pace_known = probe, True
        self._tell_pace()

    def _pace(self) -> float | None:
        """파일을 읽는 빠르기. 모르면 None. 색인 스레드에서도 부른다."""
        return self._search_pace if self.chooser is None else self.chooser.pace(self._search_pace)

    def _tell_pace(self) -> None:
        if self.setup is not None:
            pace = self._pace()
            self.setup.set_probe(pace, pace is None and (not self._pace_known or self.chooser is not None and self.chooser.undecided))

    def _device_changed(self) -> None:
        if self.quitting:
            return
        if self._pace_waits:
            self._ask_pace()
        self._tell_pace()
        self._update_jobs()

    def _choose_device(self) -> None:
        """설정의 '파일을 읽는 장치'를 따른다. 떠 있는 엔진은 다음 요청부터 바뀐다."""
        only_cpu = self.settings.device == "cpu"
        if self.chooser is None or self.chooser.only_cpu == only_cpu:
            return
        self.chooser.only_cpu = only_cpu
        self._search_pace, self._pace_known, self._pace_asked = None, False, False
        if not only_cpu:
            self.settle_device.emit()
        if self.setup is not None:
            self._ask_pace()
        self._device_changed()

    def _nothing_chosen(self) -> bool:
        return not (self.settings.folders or self.settings.name_folders or self.settings.code_folders or self.settings.extra_files)

    def go(self, where: str) -> None:
        """안내 옆의 단추 (start.GO)."""
        if self.erasing and where != "status":       # 지우는 중에는 고르거나 읽지 않는다
            return
        if where == "folders" and self.may_setup and self._nothing_chosen() and not self.settings_lost:
            if self.setup is None:
                self.setup = self._new_setup()
            self._ask_pace()
            self._tell_pace()
            self.setup.show()
            self.setup.raise_()
            self.setup.activateWindow()
        elif where == "pause":
            if self.index_active:            # 누르는 사이에 끝났으면 멈출 것이 없다: 다음 일이 멈춘 채 시작하지 않게
                self.ai_job["pausing"] = True
                self.indexing.request_pause()
                self._update_jobs()
        elif where == "resume":
            self.ai_job.pop("pausing", None)
            self.indexing.resume()
            self._update_jobs()
        elif where == "read":
            self.start_indexing(list(self.settings.folders))
        elif where == "pause_speech":
            self._pause_speech()
        elif where == "resume_speech":
            self._resume_speech()
        elif where == "resume_names":
            self.names.resume()
        else:
            self.show_settings({"folders": "scope", "media": "parts"}.get(where, where))

    def _searched(self) -> None:
        """빈 칸에서 시작해 한 번 찾았다. 몇 번 찾아 보면 예시를 더 보이지 않는다."""
        if self.settings.searches < start.EXAMPLES_UNTIL:
            self._save_updates(keep=True, searches=self.settings.searches + 1)
            self._offer_examples()

    def _offer_examples(self) -> None:
        """지금 찾을 수 있는 것에 맞는 예시. 눌렀을 때 결과가 나오는 것만 보이고(examples.py), 보는 동안 까닭 없이 바꾸지 않는다."""
        if self.settings.searches >= start.EXAMPLES_UNTIL:
            self.examples.want([])
            return
        kinds = self.last_stats.get("ai", {}).get("kinds", {})
        self.examples.want(start.examples(kinds, self.last_stats.get("names", {}).get("kinds", {}), usable_ffmpeg()),
                           afresh=bool(kinds) and not self._example_kinds)
        self._example_kinds = bool(kinds)

    def _probe(self, number: int, example: str) -> None:
        """예시 하나를 눌렀을 때와 같은 곳에서 찾아 본다. 날짜와 종류뿐이면 이름 목록만, 아니면 내용을 본다."""
        self.search.probing = self.name_search.probing = number
        if number >= 0:
            reading = when_what.read(example)
            by_name = reading is not None and not reading.rest
            (self.name_probe if by_name else self.search_probe).emit(number, example, self.window.kind_filter.currentData(), reading)

    # 검색 창 아래의 줄

    def _one_line(self) -> None:
        """한 번에 한 줄만 보인다. 차례: 하고 있는 일, 부품을 받을지, 새 버전, 일이 끝난 뒤에 남은 안내. 남은 안내는 치울 수 없어 맨 뒤다: 앞에 두면
        답을 기다리는 줄이 나오지 못한다. 작업과 작업 사이의 잠깐에 물음이 스쳐 지나가지 않게(그래도 물은 것이 된다) 조용해진 뒤에 보인다: 부품을 받은
        뒤라면 그것으로 읽는 일까지 끝난 뒤다. 이미 보이는 물음은 짧은 작업이 지나간다고 숨겼다 다시 보이지 않는다."""
        if self.quitting:
            return
        window, doing, now = self.window, self._doing(), time.monotonic()
        planning = self.ai_job["state"] == "running" and not self.ai_job["planned"]
        receiving = bool(self.preferences.parts.busy)
        busy = doing.going or planning or self.name_job["state"] == "running" or not self._counted or self._reading_soon()
        if busy:
            self._busy_at = now
        if receiving:
            self._got_at = now
        rest = (self._busy_at if receiving else max(self._busy_at, self._got_at)) + QUIET_SECONDS - now
        asks = bool(self._ask.key)
        line = window.ask if asks else window.update_line
        staying = not line.isHidden() and (not asks or window.ask.now.key == self._ask.key)
        if doing.going or not (asks or window.update_line.wants()):
            turn = window.jobs
        elif (busy or rest > 0) and not staying:
            turn = None
            self._settle.start(max(50, math.ceil(rest * 1000)))
        else:
            turn = line
        focus = window.focusWidget()
        if focus is not None and any(line is not turn and line.isAncestorOf(focus) for line in window.lines):
            window.box.setFocus()
        for line in (window.ask, window.update_line):        # 숨기는 것이 먼저다: 둘이 함께 보이는 순간이 없다
            if line is not turn:
                line.allow(False)
        window.jobs.show_doing(doing if turn is window.jobs else start.Doing())
        window.ask.show_ask(self._ask)
        if turn in (window.ask, window.update_line):
            turn.allow(True)
            if turn.isHidden():              # 물은 횟수를 적지 못해 지금은 묻지 않는다: 남은 안내를 가리지 않는다
                window.jobs.show_doing(doing)

    def _reading_soon(self) -> bool:
        """바뀐 파일이 있어 곧 저절로 읽는다. 쓰는 중이라 오래 기다리는 파일 하나가 물음을 언제까지나 막지는 않는다."""
        if not self.settings.watch or self.watch.held or not len(self.watch.batcher):
            self._soon_since = None
            return False
        self._soon_since = self._soon_since or time.monotonic()
        return time.monotonic() - self._soon_since < SOON_SECONDS

    def _ask_parts(self) -> None:
        if self.quitting:
            return
        panel = self.preferences.parts
        key = next((key for key in ("media", "speech") if key in panel.busy), "")
        if key:
            ask = start.Ask(key, panel.progress_text(key), get="", later="")
        else:
            counts = self.last_stats.get("ai", {}).get("media") or {"video": 0, "audio": 0}
            ask = start.parts_question(counts, usable_ffmpeg(), not self.settings.transcribe or not self.speech_missing(),
                                       self.settings.parts_later, {key: panel.size_text(key) for key in panel.cards},
                                       [key for key in panel.cards if panel.begun(key)])
            if ask.key and (note := panel.notes.get(ask.key)):        # 받지 못했다
                more = ask.get == start.GET_MORE
                ask = replace(ask, text=f"{note} 남은 크기는 {panel.size_text(ask.key)}입니다." if more else note, get=ask.get if more else "다시 받기")
        self._ask = ask
        self._one_line()

    def _get_parts(self, key: str) -> None:
        self.preferences.parts.start(key)

    def _parts_later(self, key: str) -> None:
        """다시 묻지 않는다. 설정의 '영상·녹음'에서는 언제든 받을 수 있다."""
        self._save_updates(keep=True, parts_later=sorted({*self.settings.parts_later, key}))
        self._ask_parts()
        self.window.box.setFocus()

    def _query(self, request: int, text: str) -> None:
        if self.erasing:
            return
        self.search.latest = request            # 서비스가 큐에 쌓인 오래된 요청을 건너뛰게
        self.search_request.emit(request, text, self.window.kind_filter.currentData(), self.window.when.reading, self.window.by_user,
                                 self.window.when.find)

    def _at_rest(self) -> bool:
        """화면이 10~20밀리초 멈춰도 되는 때인가: 재생하지 않고, 창이 모두 숨어 있거나 보여도 한동안 손대지 않았다."""
        if self.window.preview.media.play_button.playing:
            return False
        return untouched() >= STILL or not any(window.isVisible() for window in self.qt.topLevelWidgets())

    def _rest_engine(self) -> None:
        """분석하거나 받아쓰거나 캡처로 찾는 동안은 끄지 않는다. 자동 반영은 도는 동안만 미루고 10분을 다시 세지 않는다: 가끔 바뀌는 파일 하나
        때문에 메모리를 영영 돌려주지 못하면 안 된다. 얼마나 쓰지 않았는지는 검색 스레드가 보고, 그때 다시 묻는다(SearchService.rest)."""
        if not self.search.busy():
            self.search_rest.emit()

    def _engine_used(self) -> None:
        self.search.used_at = time.monotonic()

    def _capture_ended(self, _request: int, _answer, _note: str = "", done: bool = True) -> None:
        """오래 걸린 캡처 찾기가 끝나자마자 끄지 않는다. 캡처를 찾는 스레드에서 불린다."""
        if done:
            self._engine_used()

    def _capture_query(self, request: int, source) -> None:
        if self.erasing:
            return
        self._engine_used()
        self.capture_request.emit(request, source, self.window.kind_filter.currentData())

    def _superseded(self, request: int) -> None:
        self.captures.latest = self.search.latest = request

    def _named(self) -> list[str]:
        """이름 목록의 범위: 검색 폴더, 코드 폴더(코드 프로젝트의 안전한 이름), 이름 검색 범위(드라이브 전체 등)."""
        return self._watched() + list(self.settings.name_folders)

    def _scan_names(self, force: bool = False, prompt: bool = False, method: str | None = None) -> None:
        """prompt: 이번 등록에 관리자 권한(UAC)을 요청해도 되는가. 사용자가 '빠른 NTFS'를 고르거나 '다시 등록'을 눌렀을 때만 참이다
        (앱 시작·자동 실행·범위 변경 때는 요청하지 않는다). method: 이번만 다른 방식(폴더 순회로 전체 확인).
        설정을 읽지 못해 범위가 빈 동안에는 맞추지 않는다: 맞추면 등록해 둔 이름이 모두 지워진다."""
        if self.quitting or self.erasing:              # 뺀 것이 있는 채로 끈다: 다음에 켤 때 맞춘다
            return
        if self.settings_lost:
            changed = bool(self._unsaved)
            if not self._regain_settings():
                how = "폴더를 다시 고르면 맞춥니다." if self.settings_lost == "damaged" else "설정 파일이 열린 뒤 다시 누르세요."
                self.folders.name_state.setText(f"설정을 읽지 못해 맞추지 않았습니다. 모아 둔 이름은 그대로입니다. {how}")
                return
            if changed:
                self._persist()    # 읽지 못한 사이 바꾼 것을 되살린 설정과 함께 남긴다
        self.name_job = {"state": "checking", "added": 0}
        self._update_jobs()
        # 뺀 것을 되돌릴 수 있으면(hold) 모아 둔 이름은 지우지 않되 더 모으지도 세지도 않는다. 찾을 때는 이미 빠져 있다(name_scope)
        options = {"method": method or self.settings.name_method, "prompt": prompt, "force": force, "hold": self._undoable}
        self.name_scan_with.emit(list(self.settings.folders), list(self.settings.exclusions), list(self.settings.code_folders),
                                 list(self.settings.name_folders), options)

    def _save_name_folders(self, folders: list) -> None:
        self._change_scope(name_folders=list(folders))

    def _folders_respelled(self, folders: list) -> None:
        """고른 폴더(나 그 상위)의 이름이 대소문자만 바뀌었다. 이름 목록은 벌써 맞췄다. 내용 색인도 한 번 훑어 경로를 고쳐 적게 한다(다시 읽지는 않는다)."""
        self.watch.reconcile([folder for folder in self._watched()
                              if any(scope.contains(folder, now) or scope.contains(now, folder) for now in folders)])

    # 지운 것의 흔적 (erase.py)

    def _tell_scope(self) -> None:
        """바뀐 범위를 색인 스레드에 알린다. 읽는 중이면 뺀 것은 지금부터 읽지 않는다. 저장된 것은 지금 지우되, 설정 창에서 뺀 것이 있으면 창을 닫을
        때까지 미룬다."""
        self.indexing.yield_transcripts()      # 받아쓰는 중이면 새 범위로 다시 시작한다(_speech_ended)
        if self._undoable:
            self.indexing.hold()
            self._tell_indexing()
            self._start_speech()               # 되돌린 녹음의 남은 받아쓰기를 잇는다. 받아쓰는 중이거나 할 일이 없으면 아무것도 하지 않는다
        else:
            self._tell_indexing()
            self._narrow()
            self._erase_leftovers()

    def _removed_in_settings(self) -> None:
        """범위에서 무언가를 뺐다(_tell_scope보다 먼저). 설정 창에서 뺀 것은 창을 닫을 때까지 되돌릴 수 있다. 창이 닫혀 있으면 바로 지운다."""
        self._undoable = self._undoable or self.preferences.isVisible()
        if not self._undoable:
            self.window.forget_recent()
            self.sweeper.everything()        # 버려진 것이 색인을 열어 둔 채 남아 있으면 다시 쓰지 못한다

    def _settle_scope(self) -> None:
        """설정 창을 닫았다: 지금 목록에 없는 것을 색인과 이름 목록에서 지운다. 여러 번 빼고 되돌렸어도 마지막으로 저장된 목록만 본다. 그 전에 앱이
        꺼지면 다음에 켤 때 start가 지운다."""
        if not self._undoable or self.quitting or self.erasing:
            return
        self._undoable = False
        self.window.forget_recent()          # 뺀 폴더의 파일 이름이 찾은 말에 남아 있을 수 있다
        self.sweeper.everything()
        self._narrow()
        self._erase_leftovers()
        self._scan_names()

    def _hidden(self, folders: list[str]) -> list[str]:
        """찾을 때 가릴 것: 제외한 폴더와, 방금 빼서 아직 남아 있지만 남은 `folders`를 걸어서는 읽지 않을 것."""
        gone = [path for paths in self.folders.removed().values() for path in paths]
        return self.settings.exclusions + [path for path in gone if scope.excluded(path, folders)
                                           and not any(scope.reaches(folder, path) for folder in folders)]

    def _narrow(self) -> None:
        """지금 고른 범위 밖의 파일을 색인에서 지우게 한다. 저장된 설정을 읽어 정해진 범위일 때만이다: 설정을 읽지 못했거나 설정 파일이 없으면
        범위가 빈 것이 사용자의 뜻이 아니다."""
        if not self.settings_lost and self.settings_path.exists():
            self._tell_indexing()
            self.indexing.narrow()

    def _erase_leftovers(self) -> None:
        """색인 스레드가 쉬고 있으면 정리한다. 받아쓰는 중이면 지금 조각까지만 하고 물러났다가 잇는다. 색인하는 중이면 그 작업이 파일 사이에 범위
        밖의 것을 지우고, 다시 쓰는 것은 끝난 뒤에 한다."""
        if self.quitting or self.erasing or self.index_active:
            return
        self.indexing.yield_transcripts()
        self.erase_request.emit(False)

    def _erase_missed(self) -> None:
        """읽을 파일을 모두 지난 뒤, 작업이 끝나기 전에 범위가 줄었다: 그 작업이 지우지 못했으므로 쉬는 시간(TIDY_MS)을 기다리지 않고 지운다."""
        if self.indexing.owes_erasing() and not (self.quitting or self.erasing or self.index_active):
            self.sweeper.everything()
            self.erase_request.emit(False)

    def _tidy_now(self) -> None:
        """정리할 때가 되었다. 받아쓰는 중이면 정말 정리할 것이 있을 때만 물러나게 한다."""
        if self.quitting or self.erasing or self.index_active:
            return
        if self.speech_active:
            self.indexing.look_for_leftovers()
        else:
            self.erase_request.emit(False)

    def _erased(self, report: dict) -> None:
        if self.quitting or self.erasing:
            return
        if report["removed"]:
            self.refresh_stats()
        if report["removed"] or report.get("moved"):      # moved: 드라이브 문자가 가리키는 곳을 새로 적었다
            self.search_refresh.emit()
        self._tell_short("index", report["problem"] == "space")
        if report["next"] is not None:
            self._erase_timer.start(int(min(max(report["next"], TIDY_MS / 1000), 24 * 3600) * 1000))

    def _tell_short(self, what: str, short: bool) -> None:
        """디스크가 모자라 흔적을 정리하지 못하고 있는가. 색인과 이름 목록 가운데 하나라도 그러면 알린다."""
        before = bool(self._short)
        (self._short.add if short else self._short.discard)(what)
        if self.erasing or self.quitting or before == bool(self._short):
            return                         # 달라진 것이 없으면 "모두 지웠습니다" 같은 안내를 덮어쓰지 않는다
        self.preferences.show_erasing("디스크에 빈 자리가 모자라 지운 내용의 흔적을 아직 정리하지 못했습니다. 자리가 생기면 이어서 합니다."
                                      if self._short else "")

    def _names_short(self, short: bool) -> None:
        self._tell_short("names", short)

    def _tidy_later(self) -> None:
        """작업이 끝났다. 바로 다음 작업이 올 수 있으므로 조금 쉬었다가 정리한다."""
        if not self.quitting and not self.erasing and (not self._erase_timer.isActive() or self._erase_timer.remainingTime() > TIDY_MS):
            self._erase_timer.start(TIDY_MS)

    def erase_everything(self) -> None:
        """저장된 내용을 모두 지우고 처음 상태로 돌아간다. 먼저 지우는 중이라고 적고(erase.begin) 폴더를 설정에서 빼므로, 그 뒤에는 언제 꺼져도
        다음에 켤 때 끝까지 지운다. 그 전에 실패하면 아무것도 바꾸지 않는다."""
        if self.quitting or self.erasing:
            return
        old = erase.old_folder(self.base) is not None
        yes, with_old = self.preferences.confirm_erase(old)
        if not yes or self.quitting or self.erasing:
            return
        self.preferences.follow_erase()
        self._regain_settings()
        try:
            erase.begin(self.base, with_old)
        except OSError as error:
            log.warning("erasing could not begin: %s", logs.describe(error))
            self.preferences.warn("지우지 못했습니다", f"설정 폴더에 쓸 수 없어 아무것도 지우지 않았습니다({error.strerror or '알 수 없는 오류'}).")
            return
        empty = replace(self.settings, **erase.FRESH)
        erase.workdir.writable(self.base / "settings.json")        # 앱이 만든 파일이다: 읽기 전용이면 푼다
        try:
            self._save_settings(empty)
        except OSError as error:
            log.warning("the chosen folders could not be removed from the settings: %s", logs.describe(error))
            if erase.cancel(self.base):
                self.preferences.warn("지우지 못했습니다", f"설정 파일을 저장하지 못해 아무것도 지우지 않았습니다({error.strerror or '알 수 없는 오류'}).")
                return
            # 지우는 중이라는 표시가 남았으므로 다음에 켤 때 어차피 지운다: 지우지 않았다고 말하지 않고 그대로 한다. 설정은 _all_erased가 다시 비운다
        self.settings = empty
        self._seal({"old": with_old, "had_old": old})
        self._erase_stored()

    def _erase_stored(self) -> None:
        """색인 스레드가 지우기 전에, 버려졌지만 아직 파일을 열고 있는 것을 여기(화면 스레드)서 치운다."""
        if not self.quitting:
            self.sweeper.everything()
            self.erase_all_request.emit(self.base)

    def _seal(self, asked: dict) -> None:
        """다 지울 때까지 새로 저장하지 않는다: 하던 일을 모두 멈추고 색인을 놓는다."""
        self.erasing = asked
        self._undoable = False
        if self.setup is not None:              # 고르던 폴더와 센 수도 버린다. 다 지우면 새로 띄운다(_start_over)
            self.setup.counting.close(0)
            self.setup.hide()
            self.setup.deleteLater()
            self.setup = None
        self.preferences.show_erasing("저장된 내용을 지우는 중입니다…", busy=True)
        for timer in (self._erase_timer, self._refresh_timer, self._speech_refresh, self._speech_look, self._stats_timer, self._names_timer,
                      self._poll_timer):
            timer.stop()
        self._queued_files.clear()
        self.missed.clear()
        self._short.clear()
        self.indexing.sealed = self.search.sealed = True
        self.names.seal()
        self.indexing.stop_transcripts()
        self.indexing.abort_engine()
        self.watch.forget()
        # 화면에 남은 것
        self.window.forget()
        self.examples.want([])
        self._ask = start.Ask()
        self.preferences.general_undo.drop()
        self.index_active = self.speech_active = False
        self._speech_due, self._speech_troubles = None, 0
        self.name_job = {"state": "idle", "added": 0}
        self.ai_job = {"state": "idle", "done": 0, "total": 0, "planned": False, "standing": None}
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.last_stats, self.left_files, self._to_tell = {}, None, None
        self.folders.show_scope(self.settings)
        self.folders.forget()
        self.folders.lock(True)
        self.preferences.forget()
        # 범위를 비우고 다른 스레드가 색인을 놓게 한다
        self._tell_indexing()
        self.search_extra.emit([])
        self.search_scope.emit([], [])
        self.search_code_scope.emit([])
        self.name_scope.emit([], [])
        self.watch.set_extra([])
        self.watch.set_scope([], [], [])
        self.let_go.emit()
        self._one_line()

    def _all_erased(self, outcome: erase.Outcome) -> None:
        if self.quitting or not self.erasing:
            return
        if outcome.left:         # 지울 때까지 색인을 새로 만들지 않는다
            self._show_left(outcome.left)
            QTimer.singleShot(ERASE_AGAIN_MS, self._erase_stored)      # 다른 스레드가 늦게 놓은 것도 그때 치운다
            return
        asked, self.erasing = self.erasing, None
        self.indexing.prepare()                 # 멈추라고 한 것을 푼다
        log.info("everything stored was erased" if outcome.whole else "the indexes were erased; something else is still left")
        kept = f"{erase.OLD_NAME}은 지우지 않아 그대로 남아 있습니다." if asked["had_old"] and not asked["old"] else ""
        self.indexing.sealed = self.search.sealed = self.names.sealed = False
        self.index_active = self.speech_active = False
        self._stats_busy = self._stats_again = False
        self._narrow()
        self.folders.forget()
        self.folders.lock(False)
        self._poll_timer.start()
        self.window.notice.unsay("erase")
        self.search_reload.emit()
        self.refresh_stats()
        self._update_jobs()
        self.preferences._show_speech_state()
        head = "저장된 내용을 모두 지웠습니다." if outcome.whole else "읽은 내용과 파일 이름은 지웠습니다."
        self.preferences.show_erasing(" ".join(text for text in (head, *outcome.notes, kept) if text))
        self._fresh = True
        self._start_over()

    def _show_left(self, left: list) -> None:
        """아직 지우지 못한 것과 까닭, 사용자가 할 일."""
        text = f"저장된 내용을 아직 다 지우지 못했습니다. {erase.said(left)} 그동안 계속 다시 지우고, 다 지우면 다시 폴더를 고를 수 있습니다."
        self.preferences.show_erasing(text, busy=True)
        self.window.notice.say("erase", text)

    def _ai_scope(self, path: str) -> bool:
        return scope.allows(path, self.settings.folders + self.settings.code_folders, self.settings.exclusions) or self.watch.ai_allows(path) or \
            scope.key(path) in map(scope.key, self.settings.extra_files)

    def _analyzable(self, hit) -> bool:
        """'내용 분석' 버튼: 이름 결과이고, 분석 범위 밖이며, 분석할 수 있는 종류의 파일."""
        return getattr(hit, "source", "") == "name" and not getattr(hit, "is_dir", False) \
            and getattr(hit, "status", None) is None and rules.classify(Path(hit.path).name)[0] == "index" \
            and not self._ai_scope(hit.path)

    def analyze_file(self, path: str) -> None:
        """이름 결과의 그 파일만 내용 분석에 추가한다. 부모 폴더는 승인하지 않는다(검색 폴더 목록은 그대로)."""
        problem = "저장된 내용을 지우는 중입니다." if self.erasing else check_file(path)
        if problem:
            self.window.status.setText(f"읽지 않습니다: {problem}")
            return
        path = pathkey.plain(os.path.abspath(path))
        disk = spelling.Spelling()
        if not any(pathkey.key(f) == pathkey.key(path) and not disk.apart(f, path) for f in self.settings.extra_files):
            if not self._change_settings(extra_files=[*self.settings.extra_files, path]):
                self.window.status.setText("설정을 저장하지 못해 읽지 않습니다.")
                return
        self._extra_changed()
        waiting = self.index_active
        self._queued_files.append(path)
        self._run_queued_files()
        when = "지금 읽는 것이 끝나면 읽습니다." if waiting else "다 읽으면 내용으로도 찾습니다."
        self.window.status.setText(f"{Path(path).name}의 내용도 읽습니다. {when}")
        self.window._set_buttons(self.window.current_hit())

    def _run_queued_files(self) -> None:
        """'내용 분석'으로 고른 파일의 작업을 시작한다. 다른 색인이 도는 중이면(중지를 누르고 아직 끝나지 않은 때도) 그 작업이 끝난
        뒤에 시작한다: 도는 작업의 중지를 여기서 풀면 안 되고, 풀지 않고 넣으면 이 작업까지 중지된다."""
        if self.index_active or self.quitting or self.erasing or not self._queued_files:
            return
        files, self._queued_files = self._queued_files, []
        self._begin_job()
        self.run_files.emit(files)

    def _drop_queued_files(self) -> None:
        """중지: 기다리던 '내용 분석'도 함께 멈춘다. 고른 파일 목록에는 남아 있어 다음 '색인 시작'이 읽는다."""
        self._queued_files.clear()

    def _begin_job(self, auto: bool = False, folders: list | None = None) -> None:
        """색인 스레드에 작업을 넣기 전에 늘 함께 하는 일. 앞 작업의 중지가 남아 새 작업까지 멈추지 않게 prepare를 꼭 거친다."""
        self.index_active = True
        self.auto_job = auto
        self.indexing.yield_transcripts()      # 받아쓰는 중이면 지금 조각까지만 하고 물러난다
        if not auto:
            self.indexing.make_way()           # 흔적을 정리하는 중이면 나중으로 미룬다
        if not auto and self.speech_job["state"] in ("stopped", "failed"):
            self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.ai_job = {"state": "running", "done": 0, "total": 0, "planned": False, "standing": None}
        self._left = pace.Left()
        self._update_jobs()
        self.folders.indexing_started(auto=auto)
        self.indexing.prepare()
        self._tell_indexing(folders)

    def _tell_indexing(self, folders: list | None = None) -> None:
        self.indexing.set_scope([*self.settings.folders, *(folders or [])], self.settings.exclusions, self.settings.code_folders,
                                self.settings.extra_files)

    def _save_extra(self, files: list) -> None:
        before = self.settings.extra_files
        if not self._change_settings(extra_files=list(files)):
            return
        if set(before) - set(self.settings.extra_files):
            self._removed_in_settings()
        self._extra_changed()
        self.window.invalidate_results()
        self.window._send(asked=False)

    def _extra_changed(self) -> None:
        self._tell_scope()
        self.search_extra.emit(list(self.settings.extra_files))
        self.watch.set_extra(self.settings.extra_files)
        self.refresh_stats()                   # 고른 것이 달라지면 남은 파일의 수도 달라진다

    def _name_query(self, request: int, text: str) -> None:
        if self.erasing:
            return
        self.name_search.latest = request
        find = self.window.when.find
        self.name_request.emit(request, text, self.window.kind_filter.currentData(), self.window.when.reading,
                               find.sentence if find is not None and find.alone else "")

    def _names_changed(self) -> None:
        if not self._names_timer.isActive():
            self._names_timer.start()

    def _names_watch(self, targets: list, rescans: list) -> None:
        if not self.quitting and not self.erasing:
            self.name_apply.emit(list(targets), list(rescans))

    def _names_finished(self, summary: dict) -> None:
        if self.erasing:
            return
        self.name_job = {"state": "stopped" if summary.get("stopped") else "done", "added": summary.get("added", 0)}
        self._update_jobs()
        self.refresh_stats()
        self._names_changed()
        for root in summary.get("unavailable", []):
            self.folders.log.appendPlainText(
                f"전과 다른 디스크가 꽂힌 폴더(전 디스크에서 모은 이름은 그대로 둡니다. 이 디스크로 바꾸려면 폴더를 빼고 설정 창을 닫은 뒤 다시 넣으세요): {root}"
                if root in summary.get("swapped", []) else f"열 수 없는 폴더(모아 둔 이름은 그대로 둡니다): {root}")

    def _names_failed(self, message: str) -> None:
        if self.erasing:
            return
        self.folders.log.appendPlainText(f"파일 이름: {message}")

    def _index_progress(self, done: int = 0, total: int = 0, path: str = "", result: str = "") -> None:
        if self.erasing:
            return
        if parts.NEEDED in result and usable_ffmpeg():
            self.missed[pathkey.key(path)] = path      # 받기 바로 전에 차례였던 파일: 이 색인이 끝에서 다시 읽는다
        if self.ai_job["state"] in ("running", "paused"):
            self.ai_job.update(done=done, total=total, planned=True)
            self._update_jobs()
            if not self._stats_timer.isActive():
                self._stats_timer.start()
        # 분석 중에도 끝낸 파일부터 의미 검색에 나오게 몇 초마다 다시 읽는다(커밋된 구간만 보인다)
        if not self.quitting and not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _standing(self, standing: pace.Standing) -> None:
        if self.ai_job["state"] in ("running", "paused"):
            self.ai_job["standing"] = standing
            self._update_jobs()

    def _search_refreshed(self, message: str) -> None:
        # 다시 읽는 동안 검색 스레드는 다음 검색을 처리하지 못한다(10만 벡터 약 0.44초, results/names-bench.json).
        # 간격을 다시 읽기 시간의 10배 이상으로 두어 막히는 시간이 색인 중 10%를 넘지 않게 한다.
        if self.search.refresh_ms:
            self._refresh_timer.setInterval(max(REFRESH_MS, int(self.search.refresh_ms[-1] * 10)))
        if not self.window.box.query() and self.window.capture is None:
            self.window.say_ready(message)
        self.window.refresh_contents()
        self.examples.forget(only_shown=True)

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.summon()

    def show_folders(self) -> None:
        self.show_settings("scope")

    def show_settings(self, tab: str | None = None) -> None:
        if not self.preferences.isVisible():
            self.preferences.opened()
        if tab:
            self.preferences.show_tab(tab)
        self.preferences.show()
        self.preferences.raise_()
        self.preferences.activateWindow()
        self._one_line()
        self.refresh_stats()

    # 설정 저장·적용

    def _change_settings(self, **values) -> bool:
        """폴더, 저절로 읽기, 편집기, 이름 모으는 방법을 바꾼다. 저장에 성공했을 때만 적용한다: 저장하지 못한 범위로 이름 목록을 맞추면 저장된 설정에는
        있는 폴더의 이름이 지워지고, 저장하지 못한 값은 다음에 켤 때 말없이 돌아간다. 실패하면 화면도 지금 설정으로 되돌리고 그 자리에 까닭을 쓴다."""
        before = self.settings
        if self.erasing:                 # 아직 지우는 중이다: 새로 고르지 않는다
            self.folders.show_scope(self.settings)
            return False
        if self._regain_settings():      # 화면의 목록은 빈 설정에서 출발했다: 거기에 더한 것만 저장된 목록에 더한다
            for name, value in values.items():
                if isinstance(value, list):
                    saved = getattr(self.settings, name)
                    known = {scope.key(p) for p in saved + getattr(before, name)}
                    values[name] = saved + [p for p in value if scope.key(p) not in known]
        new = replace(self.settings, **values)
        problem = self._keep(new, "이번 변경은 적용하지 않았습니다. 잠시 뒤 다시 해 보세요.")
        if problem is None:
            self.settings = new
        self.folders.show_scope(self.settings)
        for name in values:
            self.folders.trouble(name, problem)
        if problem is not None and not self.preferences.isVisible():     # 설정 창이 보이면 그 자리에 썼다
            self.window.notice.say("save", problem)
        return problem is None

    def _change_scope(self, **values) -> bool:
        before = self.settings
        changed = self._change_settings(**values)
        if changed:
            lost = any(set(getattr(before, name)) - set(getattr(self.settings, name)) for name in ("folders", "code_folders", "name_folders"))
            if lost or set(self.settings.exclusions) - set(before.exclusions):
                self._removed_in_settings()
                self.names.replace()         # 지금 그 폴더의 이름을 모으는 중이면 더 모으지 않는다 (이어서 _scan_names가 맞춘다)
            self._scope_changed()
        return changed

    def _persist(self, lost: str = "이번 변경은 지금 적용했습니다. 다음에 설정을 저장할 때 함께 저장하고, 그 전에 NoseOut을 끄면 사라집니다.") -> bool:
        """지금 설정을 저장한다. 실패하면 검색 창에 알린다."""
        problem = self._keep(self.settings, lost)
        if problem is not None:
            self.window.notice.say("save", problem)
        return problem is None

    def _keep(self, settings: Settings, lost: str) -> str | None:
        """설정 파일을 안전하게 바꿔 넣는다. 실패하면 기존 파일은 그대로이고 안 된 까닭을 돌려준다. lost: 그때 이번 변경이 어떻게 되는지."""
        try:
            self._save_settings(settings)
            return None
        except OSError as error:
            log.exception("settings save failed")
            message = f"설정 파일을 저장하지 못했습니다({error.strerror or error}). 저장된 설정 파일은 그대로입니다. {lost}"
            self.folders.log.appendPlainText(message)
            return message

    def apply_preferences(self, values: dict) -> str | None:
        """설정 창에서 바꾼 값. 단축키·시작 항목(외부 상태)을 먼저 바꾸고 설정 파일을 저장한다. 어느 단계든 실패하면 이미 바꾼 외부 상태를
        되돌리고 이전 설정을 그대로 둔다(저장된 설정과 실제 상태가 어긋나지 않게). 안 된 까닭을 돌려준다. `window`: 검색 창의 (작을 때, 넓을 때)
        크기와 자리. 비었으면 처음 크기로 가운데에."""
        values = dict(values)
        placed = values.pop("window", None)
        self._regain_settings()
        if set(values) == {"update_check"} and placed is None and not self.settings_lost and self.settings_path.exists():
            return None if self.updates.turn(values["update_check"] == "on") else updates.NOT_SAVED      # 이 칸만 쓴다
        if self.hotkey_live and not self.hotkey.registered and "hotkey" in values \
                and prefs.normalize_hotkey(values["hotkey"]) == prefs.normalize_hotkey(self.settings.hotkey):
            # 충돌로 등록하지 못한 같은 단축키: 그 사이에 비었을 수 있으니 다시 등록해 본다. 바뀐 값이 아니라 저장할 것이 없고, 안 되어도 함께 바꾸는
            # 다른 설정은 막지 않는다
            if self.hotkey.change(prefs.normalize_hotkey(values["hotkey"])):
                self.window.notice.unsay("hotkey")
            elif set(values) == {"hotkey"}:
                return f"{self.hotkey.error} 작업 표시줄의 NoseOut 아이콘을 눌러 검색 창을 열 수 있습니다."
            if set(values) == {"hotkey"} and placed is None:
                return None
        self._remember_window()
        new = replace(self.settings, **values)
        new.hotkey = prefs.normalize_hotkey(new.hotkey)
        if placed is not None:
            new.window_small, new.window_large = map(list, placed)
        undo: list = []

        def rollback() -> None:
            for step in reversed(undo):
                try:
                    step()
                except Exception:  # noqa: BLE001 - 되돌리기 실패는 로그로 남기고 다음 단계를 계속 되돌린다
                    log.exception("settings rollback step failed")

        hotkey_changed = prefs.normalize_hotkey(self.settings.hotkey) != new.hotkey
        if hotkey_changed:
            problem = prefs.hotkey_problem(new.hotkey)
            if problem:
                return f"{problem} 전의 단축키({self.settings.hotkey})를 그대로 씁니다."
            if self.hotkey_live:
                old_text, was = self.hotkey.text, self.hotkey.registered
                if not self.hotkey.change(new.hotkey):
                    return f"{self.hotkey.error} 전의 단축키({old_text})를 그대로 씁니다."

                def restore_hotkey() -> None:
                    if was:
                        self.hotkey.change(old_text)
                    else:
                        self.hotkey.unregister()
                        self.hotkey.text = old_text
                undo.append(restore_hotkey)
            else:
                old_text = self.hotkey.text
                self.hotkey.text = new.hotkey
                undo.append(lambda: setattr(self.hotkey, "text", old_text))
        if new.launch_at_login != self.settings.launch_at_login:
            before = self.startup.backend.get(prefs.ENTRY)
            try:
                self.startup.enable() if new.launch_at_login else self.startup.disable()
            except prefs.StartupError as error:
                rollback()
                return f"{error} 바꾸지 않았습니다."

            def restore_startup() -> None:
                if before is None:
                    self.startup.backend.delete(prefs.ENTRY)
                else:
                    self.startup.backend.set(prefs.ENTRY, before)
            undo.append(restore_startup)
        try:
            self._save_settings(new)
        except OSError as error:
            log.exception("settings apply failed")
            rollback()
            return f"설정 파일을 저장하지 못했습니다({error.strerror or error}). 전의 설정을 그대로 둡니다."
        speech_changed = new.transcribe != self.settings.transcribe
        self.settings = new
        self._choose_device()
        if speech_changed:
            self._speech_toggled()
        self.updates.settled()
        apply_theme(self.qt, new.theme)
        self.window.set_view(new.result_view)
        if placed is not None:
            self.window.put_geometry(*map(list, placed))
        self.window.notice.unsay("settings")
        if self.hotkey.registered:
            self.window.notice.unsay("hotkey")
        log.info("settings applied: %s", ", ".join(sorted(values)))
        return None

    def _speech_toggled(self) -> None:
        self._speech_troubles = 0
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        if self.settings.transcribe:
            self._start_speech()
        else:
            self.indexing.stop_transcripts()
        self._show_speech()

    def _remember_window(self) -> None:
        self.settings.window_small = list(self.window.geometries.get("small") or [])
        self.settings.window_large = list(self.window.geometries.get("large") or [])

    def _save_window(self) -> None:
        """검색 창을 숨길 때(Esc·닫기·종료) 크기·위치를 저장한다. 바뀌지 않았으면 쓰지 않는다."""
        before = (list(self.settings.window_small), list(self.settings.window_large))
        if self.window.isVisible():
            self.window._remember_geometry()
        self._remember_window()
        # 읽지 못한 설정 파일은 창 위치 때문에 덮어쓰지 않는다: 다시 켜면 읽힐 수 있고, 아니면 다시 알려야 한다
        if (self.settings.window_small, self.settings.window_large) != before and not self.settings_lost:
            try:
                self._save_settings(self.settings)
            except OSError:
                log.exception("window position save failed")   # 창 위치만: 다음 저장 때 다시 쓴다

    # 작업 상태

    def refresh_stats(self) -> None:
        if self.quitting or self.erasing:
            return
        if self._stats_busy:
            self._stats_again = True
            return
        self._stats_busy = True
        if self.preferences.isVisible():
            self.preferences.stats_pending()
        self.stats_request.emit({"base": self.base, "folders": list(self.settings.folders),
                                 "code_folders": list(self.settings.code_folders),
                                 "extra_files": list(self.settings.extra_files),
                                 "exclusions": list(self.settings.exclusions),
                                 "missed": [path for path in self.missed.values() if self._ai_scope(path)],
                                 "named": self._named() if self._undoable else None})

    def _stats_ready(self, data: dict) -> None:
        self._stats_busy = False
        if self.quitting or self.erasing:
            return
        self.last_stats, self._stats_old, self._counted = data if "error" not in data else {}, self._stats_again, True
        if not self._stats_again and data.get("left") is not None:       # 세는 사이에 작업이 끝났으면 옛 수다: 곧 다시 센다
            self.left_files = data["left"]
            self.folders.show_left(self.left_files)
        if not self._stats_again:
            self._tell_tray(data.get("left"))
        self._update_jobs()
        if self._stats_again:
            self._stats_again = False
            self.refresh_stats()
        self._tell_parts()
        self._ask_parts()
        self._offer_examples()

    def _job_texts(self) -> dict:
        names, ai = self.name_job, self.ai_job
        counted = self.last_stats.get("names", {})
        name_text = {"running": f"모으는 중(새 이름 {names['added']:,}개)", "paused": "잠시 멈춤", "checking": "바뀐 것을 확인하는 중",
                     "stopped": "그만둠(다음에 켤 때 이어서)"}.get(names["state"], "다 모음" if counted.get("exists") or names["state"] == "done" else "할 일 없음")
        progress = f" {ai['done']:,}/{ai['total']:,}" if ai["planned"] and ai["total"] else ""
        ai_text = {"running": f"읽는 중{progress}" if ai["planned"] else "읽을 파일을 살피는 중", "paused": f"잠시 멈춤{progress}",
                   "done": f"다 읽지 못한 파일 {len(self.left_files):,}개" if self.left_files else "다 읽음", "stopped": "그만둠(이어서 읽을 수 있음)",
                   "failed": "읽다가 멈춤"}.get(ai["state"], "할 일 없음")
        counts = self.last_stats.get("ai", {})
        if not counts or counts.get("error") or counts.get("busy"):
            searchable = remaining = "세는 중"
        else:
            searchable = f"{counts['done'] + counts['partial']:,}개"
            if self._remaining() is None:
                remaining = "세는 중"
            else:
                remaining = f"{self._remaining():,}개"
                if counts.get("unchecked_roots"):
                    remaining += f", 아직 읽지 않은 폴더 {counts['unchecked_roots']}개"
        return {"names": name_text, "ai": ai_text, "searchable": searchable, "remaining": remaining,
                "speech": self._speech_text(), "device": self.chooser.said() if self.chooser else "알 수 없음"}

    def _remaining(self) -> int | None:
        """다 분석하지 못한 파일의 수. 작업이 읽을 파일을 아직 정하지 않았으면 모른다."""
        planning = self.ai_job["state"] in ("running", "paused") and not self.ai_job["planned"]
        return None if planning or self.left_files is None else len(self.left_files)

    def _update_jobs(self) -> None:
        if self.quitting or self.erasing:
            return
        texts = self._job_texts()
        counts = self.last_stats.get("ai", {})
        known = bool(counts) and not counts.get("error") and not counts.get("busy")
        running = self.ai_job["state"] in ("running", "paused")
        self.window.index_info = {
            "searchable": counts["done"] + counts["partial"] if known else None,
            "remaining": self._remaining() if known else None,
            "unchecked": counts.get("unchecked_roots", 0) if known else 0,
            "running": running, "scope": bool(self.settings.folders or self.settings.extra_files), "code": bool(self.settings.code_folders),
            "nothing": self._nothing_chosen() and not self.settings_lost,
            "names_busy": self.name_job["state"] in ("running", "checking")}
        self._one_line()
        self.window._place_status()
        if self.preferences.isVisible():
            self.preferences.show_stats(self.last_stats, texts)

    def _doing(self) -> start.Doing:
        """검색 창 아래에 보일 지금 하는 일 하나: 읽기, 이름 모으기, 받아쓰기, 남은 일의 차례로."""
        if self.erasing:
            return start.Doing("저장된 내용을 지우는 중입니다")
        ai, names, speech_ = self.ai_job["state"], self.name_job, self.speech_job
        if ai in ("running", "paused"):
            if ai == "running" and self.ai_job.get("pausing"):
                return start.Doing("읽던 파일까지 읽고 멈춥니다", "resume")
            doing = start.reading(self.ai_job["standing"], ai, self._left, self.auto_job)
            if doing.text:
                return doing
        if names["state"] == "paused":
            return start.Doing("파일 이름 모으기를 멈췄습니다", "resume_names")
        if names["state"] == "running" and names["added"]:
            return start.Doing(f"파일 이름을 모으는 중입니다 · {names['added']:,}개")
        if speech_["state"] in ("running", "paused") and (at := speech_["progress"]) is not None:
            count = f"영상·녹음 {at.files:,}개 중 {at.file:,}번째의 말한 내용을 받아쓰"
            return start.Doing(f"{count}다가 멈췄습니다", "resume_speech") if speech_["state"] == "paused" else start.Doing(f"{count}는 중입니다", "pause_speech")
        if ai == "failed":
            return start.Doing("파일을 읽다가 멈췄습니다", "status")
        if ai == "stopped":
            return start.Doing("읽기를 그만두었습니다. 남은 파일은 이어서 읽을 수 있습니다", "read")
        if speech_["state"] == "failed":
            return start.Doing("말한 내용을 받아쓰지 못했습니다", "status")
        counts = self.last_stats.get("ai", {})
        if self._missed_waiting():         # 설정 창이 열려 있으면 부품 아래에서 말한다(_tell_parts): 같은 말을 두 곳에 두지 않는다
            return start.Doing() if self.preferences.isVisible() else start.Doing(self._missed_text(), "read")
        if ai not in ("running", "paused") and not self.index_active and not self._stats_old and not counts.get("busy") and not counts.get("error"):
            if left := self._remaining():
                return start.Doing(f"아직 다 읽지 않은 파일이 {left:,}개 있습니다", "read")
            if counts.get("unchecked_roots"):
                return start.Doing(f"아직 읽지 않은 폴더가 {counts['unchecked_roots']:,}개 있습니다", "read")
        return start.Doing()

    def _save_name_method(self, method: str) -> None:
        if method == self.settings.name_method:
            return
        if not self._change_settings(name_method=method):
            return
        # 사용자가 고른 순간: 빠른 NTFS면 등록이 필요한 볼륨에만 관리자 권한을 요청한다(이미 맞춘 볼륨은 변경 기록만 따라잡음)
        self._scan_names(prompt=method == "ntfs")

    def _name_method_state(self, state: dict) -> None:
        if self.erasing:
            return
        self.name_method_state = state
        self.folders.show_method_state(state)
        self.watch.set_usn_roots(state.get("usn_roots", []))

    def _name_stage(self, stage: str) -> None:
        if self.name_job["state"] in ("checking", "running"):
            self.name_job["state"] = "checking" if stage == "checking" else "running"
            self._update_jobs()

    def _poll_names(self) -> None:
        if not self.quitting and self.settings.watch and self.settings.name_method != "walk" and not self.names.busy:
            self.name_poll.emit()

    # 모두 지우는 중에 늦게 온 것은 보이지 않는다: 파일과 폴더의 이름이 있다

    def _show_name_progress(self, added: int, folder: str) -> None:
        if not self.erasing:
            self.folders.names_progress(added, folder)

    def _show_names_finished(self, summary: dict) -> None:
        if not self.erasing:
            self.folders.names_finished(summary)

    def _show_names_paused(self, paused: bool) -> None:
        if not self.erasing:
            self.folders.names_paused(paused)

    def _show_index_progress(self, done: int, total: int, path: str, result: str) -> None:
        if not self.erasing:
            self.folders.indexing_progress(done, total, path, result)

    def _search_ready(self, _status: str) -> None:
        self.examples.forget()

    def _name_progress(self, added: int, _folder: str) -> None:
        if self.name_job["state"] != "paused":
            self.name_job = {"state": "running", "added": added}
            self._update_jobs()

    def _name_paused(self, paused: bool) -> None:
        self.name_job["state"] = "paused" if paused else "running"
        self._update_jobs()

    def _index_planned(self, _count: int) -> None:
        self.ai_job["planned"] = True
        self.refresh_stats()     # 계획을 커밋한 뒤라 남은 분석 수를 셀 수 있다

    def _save_folders(self, folders: list) -> None:
        self._change_scope(folders=list(folders))

    def _save_exclusions(self, exclusions: list) -> None:
        self._change_scope(exclusions=list(exclusions))

    def _scope_changed(self) -> None:
        self._tell_scope()
        self.window.invalidate_results()  # 범위 밖 파일을 열거나 미리 보지 않게 즉시 비우고 옛 응답도 거부한다
        self.search_scope.emit(self.settings.folders, self._hidden(self.settings.folders + self.settings.code_folders))
        self.search_code_scope.emit(self.settings.code_folders)
        # 이름 목록: 범위 밖은 즉시 숨기고(검색 범위), 새로 고른 폴더는 바로 등록한다(AI 분석은 '색인 시작'으로)
        self.name_scope.emit(self._named(), self._hidden(self._named()))
        self._scan_names()
        self.watch.set_scope(self._watched(), self.settings.exclusions, self.settings.name_folders)
        self.refresh_stats()
        self.window._send(asked=False)
        self.examples.forget(hide=True)

    def _watched(self) -> list[str]:
        """감시할 폴더: 검색 폴더와 코드 폴더 (같은 폴더는 한 번)."""
        seen, out = set(), []
        for folder in self.settings.folders + self.settings.code_folders:
            if scope.key(folder) not in seen:
                seen.add(scope.key(folder))
                out.append(folder)
        return out

    def _save_code_folders(self, folders: list) -> None:
        self._change_scope(code_folders=list(folders))

    def _save_editor(self, editor: str) -> None:
        if self._change_settings(code_editor=editor or ""):
            self.window.code_editor = self.settings.code_editor

    def _toggle_watch(self, enabled: bool) -> None:
        if self._change_settings(watch=enabled):
            self.watch.set_enabled(enabled)
            self._tell_parts()

    def _watch_state(self, text: str) -> None:
        self.folders.show_watch_state(text)
        self.tray.setToolTip(f"NoseOut 검색 — {text}")

    def _auto_index(self, targets: list, rescans: list) -> None:
        if self.erasing:
            self.watch.job_failed()
            return
        if self.index_active or self.quitting:
            # 그 사이 수동 색인이 시작됨: 다시 모아 두었다가 끝난 뒤 반영한다
            self.watch.job_failed()
            for path in targets:
                self.watch.batcher.add(path)
            for folder in rescans:
                self.watch.batcher.rescan(folder)
            return
        self._begin_job(auto=True)
        self.run_changes.emit(list(self.settings.folders), list(targets), list(rescans))

    def start_indexing(self, folders: list) -> None:
        if not folders and not self.settings.code_folders and not self.settings.extra_files:
            self.folders.indexing_failed("먼저 폴더를 추가하세요.")
            return
        if self.index_active or self.quitting or self.erasing:
            return
        self._begin_job(folders=folders)
        self.watch.manual_started()
        self._scan_names()   # 이름 목록도 다시 맞춘다
        self.run_index.emit(list(folders))

    def _index_finished(self, summary: dict) -> None:
        if not summary.get("auto"):
            self._engine_used()                  # 시킨 분석이 끝났다: 곧 찾아볼 것이다
        if summary.get("stopped") and not self.quitting and not self.erasing:
            self.speech_job = {"state": "stopped", "progress": None, "error": ""}     # 중지를 누르면 받아쓰기도 시작하지 않는다
        self._show_finished(summary)
        self._run_queued_files()
        self._erase_missed()
        self._start_speech()

    def _show_finished(self, summary: dict) -> None:
        if self.erasing:         # 지우려고 멈춘 작업이다
            self.index_active = False
            self.watch.job_failed()
            return
        self.index_active = False
        self._tidy_later()
        self.ai_job = dict(self.ai_job, state="stopped" if summary.get("stopped") else "done")
        self.left_files = None if summary.get("stopped") else summary.get("left") or []
        self._stats_old = True
        self._update_jobs()
        self.refresh_stats()
        self.folders.indexing_finished(summary)
        self.watch.job_finished(summary)
        if summary.get("auto") and not (summary["added"] or summary["changed"] or summary["removed"]
                                        or summary["results"]):
            return   # 바뀐 것이 없는 확인: 검색 벡터를 다시 읽지 않는다
        self.search_reload.emit()
        if not self.quitting and not self.preferences.isVisible() and not summary.get("auto"):
            read = f"읽음 {summary['done']:,}, 읽지 못함 {summary['failed']:,}"
            if summary.get("stopped"):
                self._to_tell = "읽기를 그만두었습니다", read, app_icon(), 4000
            else:
                self.tray.showMessage("읽기를 마쳤지만 다 읽지 못한 파일이 있습니다" if summary.get("left") else "다 읽었습니다",
                                      read + (f", 다 읽지 못함 {len(summary['left']):,}" if summary.get("left") else ""), app_icon(), 4000)

    def _tell_tray(self, left: list | None) -> None:
        """도중에 멈춘 작업의 알림. 남은 수를 말하려고 다시 셀 때까지 미뤄 둔 것이다."""
        (told, self._to_tell) = self._to_tell, None
        if told is not None and not self.quitting:
            title, text, icon, wait = told
            self.tray.showMessage(title, "\n".join(t for t in (text, unfinished(left)) if t), icon, wait)

    def _index_paused(self, paused: bool) -> None:
        self.folders.indexing_paused(paused)
        self.ai_job.pop("pausing", None)
        if self.ai_job["state"] in ("running", "paused"):
            self.ai_job["state"] = "paused" if paused else "running"
            self._update_jobs()
            self.refresh_stats()
        if paused:
            self.search_reload.emit()  # 커밋 경계에서 기다리므로 이미 끝낸 구간은 안전하게 검색에 반영한다

    def _index_failed(self, message: str) -> None:
        if self.erasing:
            self._show_finished({})
            return
        self.index_active = False
        self._tidy_later()
        self.ai_job, self.left_files = dict(self.ai_job, state="failed"), None
        self._update_jobs()
        self.refresh_stats()
        self.folders.indexing_failed(message)
        self.watch.job_failed()
        if getattr(self, "auto_job", False):
            # 자동 갱신이 실패하면(엔진이 다른 색인, 엔진 시작 실패 등) 변경마다 같은 실패를 되풀이하지 않게 멈춘다.
            # '색인 시작'을 누르면 다시 시도하고 감시도 다시 켠다.
            self.watch.hold()
        if not self.quitting:
            self._to_tell = "파일을 읽지 못했습니다", message, app_icon(), 6000
        self._run_queued_files()
        self._erase_missed()
        self._start_speech()

    # 따로 받는 부품 (parts_panel.py)

    def _part_ready(self, what: str) -> None:
        """방금 받은 부품을 바로 쓴다. FFmpeg가 없어 빠졌던 영상·녹음만 이어서 분석하고, 그것이 끝나면 받아쓰기가 시작된다."""
        if self.quitting:
            return
        if self.erasing:
            self._parts_came = True
            self.preferences._show_speech_state()        # 지우는 중에 받았어도 "부품이 없습니다"라고 하지 않게
            if what == "media":
                self.folders.parts_button.hide()
            return
        if what == "media":
            self.folders.parts_button.hide()
            self._media_came()
        self.preferences._show_speech_state()
        self._parts_came, self._speech_troubles = True, 0
        if self.speech_job["state"] == "failed":      # 없거나 틀린 부품 때문에 멈췄을 수 있다. 사용자가 멈춘 것은 그대로 둔다
            self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self._start_speech()
        self.refresh_stats()

    def _media_came(self) -> None:
        """FFmpeg가 없어 빠졌던 영상과 녹음을 찾아 둔다. 저절로 읽기가 켜져 있으면 바로 읽고, 꺼져 있으면 검색 창과 설정에서 읽을지 알린다."""
        left = [path for path in stats.unread_media(self.db) if self._ai_scope(path)]
        self.missed.update((pathkey.key(path), path) for path in left)
        if self.settings.watch and not self.watch.held:
            for path in left:
                self.watch.batcher.add(path)      # 다른 것을 읽는 중이면 끝난 뒤에 시작한다

    def _tell_parts(self) -> None:
        """받은 뒤에 하는 일이 지금 어디까지 됐는지 '영상·녹음' 탭에 알린다. 세는 중이면 다 센 뒤에 한다: 끝난 일을 남았다고 하지 않게."""
        if not self.quitting and not self._stats_busy:
            self.preferences.parts.tell({"media": self._missed_text(), "speech": self._heard_text()},
                                        "read" if self._missed_waiting() else "status" if self._missed_failed() else "")

    def _missed_waiting(self) -> bool:
        """받기 전에 읽지 못한 영상과 녹음이 남아 있고, 지금 읽고 있지도 곧 저절로 읽지도 않는다."""
        return bool(self.last_stats.get("missed", {}).get("left")) and not self.index_active and self.ai_job["state"] != "paused" \
            and not (self.settings.watch and not self.watch.held and len(self.watch.batcher))

    def _missed_failed(self) -> bool:
        """모두 읽어 보았고, 그 가운데 읽지 못한 것이 있다."""
        missed = self.last_stats.get("missed", {})
        return bool(missed.get("failed")) and not missed.get("left")

    def _missed_text(self) -> str:
        done, failed, left = (self.last_stats.get("missed", {}).get(key, 0) for key in ("done", "failed", "left"))
        every = done + failed + left
        if not every:
            return ""
        if left and self.ai_job["state"] == "paused":
            return f"읽지 못했던 영상·녹음 {every:,}개를 읽다가 잠시 멈췄습니다."
        if left and not self._missed_waiting():
            return f"읽지 못했던 영상·녹음 {every:,}개를 읽고 있습니다." + (f" {done + failed:,}개를 마쳤습니다." if left < every else "")
        if left:
            return f"읽지 못했던 영상·녹음 {left:,}개를 이제 읽을 수 있습니다."
        if failed:
            return f"읽지 못했던 영상·녹음 {every:,}개 가운데 {done:,}개를 읽었습니다. {failed:,}개는 읽지 못했습니다."
        return f"읽지 못했던 영상·녹음 {every:,}개를 읽었습니다."

    def _heard_text(self) -> str:
        if not self.settings.transcribe:
            return "받아쓰기가 꺼져 있습니다. 위에서 켜면 시작합니다."
        if self.speech_missing():
            return ""
        state, progress = self.speech_job["state"], self.speech_job["progress"]
        if state == "failed":
            return self.speech_job["error"]
        if state == "stopped":
            return "받아쓰기를 그만두었습니다. 다음에 켜거나 읽을 때 이어서 합니다."
        if state == "paused":
            return "받아쓰기를 잠시 멈췄습니다."
        if progress is not None:
            return f"말한 내용을 받아쓰고 있습니다({progress.file:,}/{progress.files:,})."
        ai = self.last_stats.get("ai", {})
        if not ai or ai.get("error") or ai.get("busy"):
            return ""
        counts = ai["speech"]
        if self.index_active or self.last_stats.get("missed", {}).get("left"):
            return "다른 파일을 다 읽으면 받아쓰기 시작합니다."
        if counts["waiting"]:
            return "말한 내용을 받아쓸 준비를 하고 있습니다." if self.speech_active else \
                f"받아쓸 영상·녹음이 {counts['waiting']:,}개 있습니다. 다음에 켜거나 읽을 때 받아씁니다."
        if not (counts["done"] or counts["failed"]):
            return "지금은 받아쓸 영상·녹음이 없습니다."
        return f"영상·녹음 {counts['done']:,}개를 받아썼습니다." + (
            f" {counts['failed']:,}개는 받아쓰지 못했습니다." if counts["failed"] else "")

    # 말한 내용 받아쓰기

    def _start_speech(self) -> None:
        """다른 분석이 모두 끝났을 때만 시작한다. 색인이 시작되면 물러나고(_begin_job) 끝난 뒤 다시 부른다."""
        if self.index_active or self.speech_active or self.quitting or self.erasing or not self.settings.transcribe \
                or self.speech_job["state"] in ("paused", "stopped", "failed") or self.speech_missing():
            self._show_speech()
            return
        if self._speech_troubles > len(SPEECH_AGAIN):        # 다음 색인 때마다 다시 띄우지 않는다
            self.speech_job = {"state": "failed", "progress": None, "error": SPEECH_GAVE_UP}
            self._show_speech()
            return
        self.speech_active, self._parts_came, self._speech_due = True, False, None
        self._speech_look.stop()
        self.indexing.prepare_transcripts()
        self._tell_indexing()
        self.run_transcripts.emit(list(self.settings.folders), list(self.settings.exclusions))

    def _speech_progress(self, progress) -> None:
        if self.quitting or not self.speech_active or self.speech_job["state"] not in ("idle", "running"):
            return       # 멈추는 중에 온 마지막 진행
        before = self.speech_job["progress"]
        if before is not None and before.path == progress.path and progress.read_to > before.read_to:
            self._speech_troubles = 0       # 엔진이 일하고 있다
        self.speech_job.update(state="running", progress=progress)
        self._show_speech()
        if not self._speech_refresh.isActive():
            self._speech_refresh.start()

    def _speech_ended(self, report, problem: str) -> None:
        self.speech_active = False
        if self.quitting or self.erasing:
            return
        if report is not None:       # 넣은 문장이 있을 수 있다
            self._speech_refresh.stop()
            self.search_refresh.emit()
        again = bool(problem) and self._parts_came      # 받기 전의 부품으로 시작했다가 안 된 것이다: 받은 것으로 다시 한다
        if report is not None and report.trouble and not again:
            self._speech_troubles += 1
            if self._speech_troubles > len(SPEECH_AGAIN):
                log.warning("the speech engine keeps stopping; not trying again")
                problem = SPEECH_GAVE_UP
        if problem and not again:
            self.speech_job = {"state": "failed", "progress": None, "error": problem}
        elif self.speech_job["state"] == "running":
            self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.refresh_stats()
        self._show_speech()
        if self._erase_timer.isActive() or report is not None:
            self._tidy_later()       # 이어 붙이다 버린 문장이 있을 수 있다
        if again or report is not None and report.stopped:
            self._start_speech()     # 물러난 까닭이 그 사이 없어졌으면(껐다 켬, 이어하기) 바로 잇는다
        elif report is not None and report.trouble:
            if self._speech_troubles <= len(SPEECH_AGAIN):
                self._speech_later(SPEECH_AGAIN[self._speech_troubles - 1])
        elif report is not None and report.left is not None:
            self._speech_later(report.left)

    def _speech_later(self, seconds: float) -> None:
        """엔진 탓에 멈췄거나 비워 둔 구간이 있다: 그만큼 지나고 PC가 한가할 때 사용자가 손대지 않아도 이어 간다."""
        self._speech_due, self._pc_before = time.monotonic() + seconds, _pc_seconds()
        self._speech_look.start()

    def _speech_again(self) -> None:
        before, now = self._pc_before, _pc_seconds()
        self._pc_before = now
        if self.quitting or self._speech_due is None or self.speech_job["state"] not in ("idle", "failed") or not self.settings.transcribe \
                or self.speech_missing():
            self._speech_look.stop()         # 그 사이 사용자가 멈췄거나 껐거나, 이미 이어 갔다
            return
        busy = now is not None and before is not None and now[0] - before[0] < 0.3 * (now[1] - before[1])
        if busy or time.monotonic() < self._speech_due or self.index_active:
            return
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self._start_speech()

    def _pause_speech(self) -> None:
        """지금 조각까지만 하고 엔진도 끈다. 이어하기를 누르면 그 자리부터 잇는다."""
        if self.speech_job["state"] == "running":
            self.speech_job["state"] = "paused"
            self.indexing.yield_transcripts()
            self._show_speech()

    def _resume_speech(self) -> None:
        if self.speech_job["state"] == "paused":
            self.speech_job["state"] = "running"
            self._start_speech()      # 멈추는 중이면 끝난 뒤 _speech_ended가 잇는다
            self._show_speech()

    def _stop_speech(self) -> None:
        self.speech_job = {"state": "stopped", "progress": None, "error": ""}
        self.indexing.stop_transcripts()
        self._show_speech()

    def _speech_text(self) -> str:
        """검색 창 아래 줄과 설정 > 상태에 같은 말로 보인다."""
        job, progress = self.speech_job, self.speech_job["progress"]
        if job["state"] == "failed":
            return f"멈춤 ({job['error']})"
        if job["state"] == "stopped":
            return "그만둠(다음에 켤 때 이어서)"
        if progress is not None:
            part = f" {min(100, int(100 * progress.read_to / progress.duration))}%" if progress.duration else ""
            where = f"{progress.file}/{progress.files} · {Path(progress.path).name}{part}"
            return f"잠시 멈춤 ({where})" if job["state"] == "paused" else f"받아쓰는 중 {where}"
        if not self.settings.transcribe:
            return "꺼짐"
        return "부품이 없어 받아쓰지 않음" if self.speech_missing() else "기다림"

    def _show_speech(self) -> None:
        if self.quitting or self.erasing:
            return
        job, progress = self.speech_job, self.speech_job["progress"]
        text = f"말한 내용: {self._speech_text()}"
        percent = int(100 * progress.read_to / progress.duration) if progress and progress.duration else 0
        if job["state"] in ("running", "paused"):
            self.folders.show_speech(job["state"], text, min(percent, 100))
        else:
            self.folders.show_speech("idle", text if job["state"] in ("failed", "stopped") else "받아쓰기를 마쳤습니다."
                                     if self.settings.transcribe else "꺼짐")
        self._update_jobs()
        self._tell_parts()

    def quit(self) -> None:
        """진행 중인 색인을 멈추고 엔진들을 끈 뒤 끝낸다. 누른 순간부터 모두 합쳐 QUIT_SECONDS를 넘기지 않는다."""
        if self.quitting:
            return
        self.quitting = True
        ends = time.monotonic() + QUIT_SECONDS
        if self.end_process is not None:       # 아래 어디에서든(파이썬이 끝나는 동안에도) 멈춰 있으면 그때 끝낸다
            timer = threading.Timer(QUIT_SECONDS, self.end_process)
            timer.daemon = True
            timer.start()
        until = ends - min(1.0, QUIT_SECONDS / 10)        # 정리를 마치고 프로세스가 끝날 시간을 남긴다
        self._save_window()          # 창이 이미 숨겨져 있어도 마지막 크기·위치를 남긴다
        self.tray.hide()
        self.window.hide()
        self.preferences.hide()
        if self.setup is not None:
            self.setup.counting.close()
            self.setup.hide()
        # 여기서부터 프로세스가 끊겨도(Windows 종료 포함) 읽던 파일 탓이 아니다. 파일을 지우는 일이라 디스크가 느리면 기다리지 않는다
        closing = {"note": _aside(self.indexing.note.hold)}
        closing["note"].join(1)
        # 엔진에 새로 보내지 않는다. 멈추라는 신호를 모두 보낸 다음에 기다린다: 미리보기와 감시 스레드를 기다리는 동안 계속 보내지 않게.
        # 엔진을 닫는 것은 잠금과 프로세스를 기다릴 수 있어 옆에서 한다
        self.indexing.begin_quit()
        self.names.request_stop()    # 걷는 중이면 다음 폴더 앞에서 멈춘다 (커밋한 것은 남는다)
        closing |= {"speech engine": _aside(self.indexing.stop_transcripts), "search engine": _aside(self.search.request_stop),
                    "capture engine": _aside(self.captures.request_stop)}
        self.hotkey.unregister()
        self.qt.removeNativeEventFilter(self.hotkey)
        for timer in (self._stats_timer, self._erase_timer, self._refresh_timer, self._rest_timer, self._speech_refresh, self._speech_look, self._names_timer,
                      self._poll_timer):
            timer.stop()
        # 멈추라는 신호를 모두 보낸 뒤에 치운다: 먼저 하면 그동안 엔진에 더 보낸다. 스레드를 기다리기 전이다
        self.sweeper.stop()
        self.sweeper.everything()
        # 먼저 모두에게 끝내라고 한 다음 기다린다. 서비스는 제 스레드가 끝날 때 스스로 닫는다(App.__init__의 thread.finished)
        services = {"search": self.search_thread, "capture": self.capture_thread, "names": self.name_thread,
                    "name search": self.name_search_thread, "stats": self.stats_thread}
        for thread in services.values():
            thread.quit()

        def soon() -> float:
            return min(until, time.monotonic() + 5)
        self.left = [] if self.window.shutdown(soon()) else ["preview"]
        if not self.preferences.parts.close_down(soon()):      # 받던 부품은 다음에 이어 받는다
            self.left.append("parts")
        self.updates.close()
        self.watch.shutdown(soon())
        # 이미 보낸 것의 답이 금방 오지 않으면 엔진을 끊어 되돌리고 끝낸다(파일마다 커밋하므로 이미 읽은 것은 남는다)
        answer = min(until, time.monotonic() + 3)
        while self.indexing.running and time.monotonic() < answer:
            self.qt.processEvents()
            QThread.msleep(50)
        if self.indexing.running:
            closing["index engine"] = _aside(self.indexing.abort_engine)
        if not end_thread(self.index_thread, until):
            unfinished = _aside(self.indexing.note.unfinished)     # 엔진·ffmpeg를 끊고도 그 파일에서 돌아오지 않는다: 다음에는 건너뛴다
            unfinished.join(max(0.1, ends - time.monotonic() - 0.2))
            self.left.append("index")
        self.left += [name for name, thread in services.items() if not end_thread(thread, until)]
        for name, thread in closing.items():
            thread.join(max(0.0, until - time.monotonic()))
            if thread.is_alive():
                self.left.append(name)
        if self.left:
            log.warning("still busy while quitting: %s", ", ".join(self.left))
        if engine.chooser is self.chooser:
            engine.chooser = None
        self.qt.quit()


def _aside(work) -> threading.Thread:
    """끄는 동안 오래 걸릴 수 있는 일을 옆에서 한다. 끝나지 않아도 프로세스가 끝나는 것을 막지 않는다."""
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    return thread


def _end_process() -> None:
    """정해 둔 시간이 지나도 끝나지 않았다. 커밋한 것은 남고, 띄운 엔진은 작업 개체가 함께 끝낸다."""
    os._exit(0)


class _Trouble(QObject):
    """예상하지 못한 오류를 알리는 창. 뒤쪽 스레드의 오류도 화면 스레드에서 알린다: 창은 거기서만 만들 수 있다."""

    came = Signal()

    def __init__(self):
        super().__init__()
        self._showing = False
        self.came.connect(self.show)

    def show(self) -> None:
        if self._showing:                    # 거듭 나는 오류로 창이 쌓이지 않게
            return
        self._showing = True
        try:
            QMessageBox.critical(None, "NoseOut", "예상하지 못한 오류가 났습니다. 자세한 내용은 설정 폴더의 app.log에 남겼습니다.")
        finally:
            self._showing = False


def setup_logging(base: Path) -> None:
    base.mkdir(parents=True, exist_ok=True)
    log.addHandler(logs.LogFile(base))       # base / "app.log". 무엇을 적지 않는지와 크기·기간의 한도는 logs.py
    log.setLevel(logging.INFO)

    trouble = _Trouble()

    def hook(kind, value, tb):
        log.error("unhandled error", exc_info=(kind, value, tb))
        trouble.came.emit()

    sys.excepthook = hook


def install_korean(qt_app: QApplication) -> bool:
    """Qt 표준 버튼·대화상자(예/아니요/확인, 파일 고르기)를 한국어로. PySide6에 들어 있는 qtbase_ko.qm을 쓴다(EXE에도 포함)."""
    from PySide6.QtCore import QLibraryInfo, QTranslator

    import PySide6

    translator = QTranslator(qt_app)
    for folder in (QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath),
                   str(Path(PySide6.__file__).parent / "translations")):
        if translator.load("qtbase_ko", folder):
            return qt_app.installTranslator(translator)
    log.warning("Korean Qt translation not found")
    return False


def main() -> int:
    base = home()
    base.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(base / "app.lock"))
    if not lock.tryLock(100):                # 로그보다 먼저: 두 번째 앱이 app.log를 열면 모두 지우기가 지우지 못한다
        _qt_app = QApplication(sys.argv[:1])
        install_korean(_qt_app)
        QMessageBox.information(None, "NoseOut", "NoseOut이 이미 실행 중입니다. 작업 표시줄의 NoseOut 아이콘이나 단축키로 검색 창을 여세요.")
        return 0
    resumed = erase.resume(base)             # 지난번에 모두 지우다가 꺼졌으면 색인과 설정을 열기 전에 마저 지운다
    erase.temp_files_here(base)
    setup_logging(base)
    for note in runtime_setup.NOTES:       # 로그 설정 전(공개용 EXE 시작 직후)에 준비한 런타임 기록
        log.info(logs.without_paths(note))
    for note in paths.NOTES:               # 설정 폴더 이전·옛 환경 변수 경고
        log.warning(logs.without_paths(note))
    qt_app = QApplication(sys.argv[:1])
    qt_app.setApplicationName("NoseOut")
    install_korean(qt_app)
    qt_app.setQuitOnLastWindowClosed(False)
    app = None
    try:
        app = App(qt_app, base, erasing=resumed if resumed and resumed.left else None)
        app.end_process = _end_process
        if resumed and not resumed.left:
            done = "지난번에 멈춘 지우기를 마쳤습니다." if resumed.whole else "지난번에 멈춘 지우기를 이어서 했습니다. 읽은 내용과 파일 이름은 지웠습니다."
            app.window.notice.say("erase", "\n".join([done, *resumed.notes]))
            app._fresh = True
        app.start()
        return qt_app.exec()
    finally:
        if app is not None:
            app.quit()
        lock.unlock()
        if app is not None and app.left:
            # 돌아오지 않는 스레드가 있으면 파이썬은 그것을 끝없이 기다린다. 커밋한 것은 남고, 띄운 엔진은 작업 개체가 함께 끝낸다
            logging.shutdown()
            os._exit(0)
