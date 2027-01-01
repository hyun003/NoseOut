"""NoseOut 화면 (5단계, PySide6): 트레이, 전역 단축키, 검색 창, 검색 폴더·색인.

실행: .venv\\Scripts\\python -m noseout app
설정·색인 위치: %LOCALAPPDATA%\\NoseOut (환경 변수 NOSEOUT_HOME으로 바꿀 수 있다). settings.json, index.sqlite, app.log.
옛 이름(%LOCALAPPDATA%\\DigUpWin, DIGUPWIN_HOME)에서의 이전은 paths.py.
원본 DigUp의 검색 패널(⇧⌘Space, ↑↓, ↩ 열기, ⌘↩ Finder에서 보기)을 Windows식으로 옮겼다:
Ctrl+Shift+Space, ↑↓(미리보기), Enter 열기, Ctrl+Enter 탐색기에서 보기, Esc 미리보기 닫기·숨기기.
Ctrl+P 재생·멈춤, Alt+←→ 이전·다음 순간.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import re
import sys
import time
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Callable
from urllib.parse import unquote_to_bytes

from PySide6.QtCore import QEvent, QLockFile, QObject, QRect, QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import (QAction, QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QImage, QKeySequence, QPainter,
                           QPixmap, QShortcut)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget, QStyledItemDelegate,
                               QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget)

from . import captures, code as code_files
from . import (erase, hangul, hotkey, logs, look, narrowing, opener, parts, paths, places, prefs, rules, runtime_setup, scope, speech, stats,
               updates, when_line, when_what)
from .loading import TOO_LONG, Job, Loader
from .parts_panel import PartsPanel, usable_ffmpeg
from .preview import Preview, duration_of, start_thread
from .results import HEAD, INDEX, MORE, MORE_LISTED, ROW, ResultList, Row, badge, find_words, held_enter, marked, numbers, whole_numbers
from .searcher import doubtful, look_at, shown_at, terms
from .services import (CaptureService, IndexService, NameSearchService, NameService, SearchService, StatsService, check_file,
                       check_folder, check_name_folder, said)
from .watcher import WatchService

log = logging.getLogger("noseout")

KIND_LABELS = {"screenshot": "스크린샷", "image": "그림", "pdf": "PDF", "doc": "문서", "audio": "음성", "video": "영상"}
NAME_PREVIEW = 8          # 내용 결과가 있을 때 이름 일치는 이만큼만 보이고 '더 보기'로 펼친다
LISTED_PREVIEW = 3        # 날짜와 상관없이 찾은 것이 있을 때, 그 위의 날짜와 종류가 맞는 것은 이만큼만 (arranged)
REFRESH_MS = 3000         # AI 색인 중 의미 검색 벡터를 다시 읽는 간격 (다시 읽기 시간은 docs/progress.md)
SPEECH_REFRESH_MS = 20_000   # 받아쓰는 중 새 문장을 검색에 반영하는 간격
SPEECH_WAIT_MS = 5000        # 앱을 켠 뒤 놓친 변경 확인을 기다렸다 받아쓰기를 시작하는 시간
STATUS_LABELS = {"unavailable": "접근 불가", "unknown": "상태 미확인"}
PLACEHOLDER = "찾고 싶은 것을 설명하거나 캡처를 붙여 넣으세요"
THEMES = {"system": "시스템 설정 따르기", "light": "밝게", "dark": "어둡게"}
VIEWS = {"list": "목록", "grid": "그림 격자"}          # 검색 결과의 보기
SMALL_SIZE, LARGE_SIZE = (560, 460), (960, 640)      # 검색 창의 기본 크기: 처음, 미리보기를 열었을 때
OLD_SIZES = ([820, 540], [1180, 760])                # 창이 둘이던 때의 기본 크기: 사용자가 정한 크기가 아니다
SETTLE_SECONDS = 0.5      # 창을 띄우거나 놓은 뒤 Windows가 자리를 다듬는 시간
HOLD_MS = 150             # 새 결과를 기다리며 이전 결과를 그대로 두는 시간
STATS_MS = 3000           # 분석·등록 중 색인 현황을 다시 세는 간격
TIDY_MS = 60_000          # 색인 작업이 끝난 뒤 지운 것의 흔적을 정리할 때까지 쉬는 시간 (erase.py)
ERASE_AGAIN_MS = 2000     # 모두 지우기에서 다른 프로그램이 잡고 있는 파일을 다시 지워 보는 간격
POLL_MS = 1000            # USN 변경 기록을 읽는 간격 (이름 목록, ntfs.py)
NAME_METHODS = {"auto": "자동 (변경 기록 사용, 권한 요청 없음)", "ntfs": "빠른 NTFS (처음 등록에 관리자 권한)",
                "walk": "폴더 순회 (기존 방식)"}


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
    # 새 버전 알림 (updates.py). "ask"(아직 묻지 않음) | "on" | "off". "on"이 아니면 저절로 접속하지 않는다
    update_check: str = "ask"
    update_tried: float = 0.0    # 마지막으로 시도한 때. 접속하기 전에 적는다
    update_checked: float = 0.0  # 마지막으로 확인한 때
    update_latest: str = ""      # 그때의 최신 릴리스 태그
    update_skipped: str = ""     # '이 버전은 건너뛰기'
    update_asks: int = 0         # 검색 창에서 물은 횟수
    first_day: str = ""          # 처음 쓴 날 (이 기능이 생기기 전부터 쓰던 사람은 빈 채로 둔다)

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
    "문서": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}", "바탕 화면": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "다운로드": "{374DE290-123F-4565-9164-39C4925E467B}", "사진": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
}
WORK_FOLDER_NAMES = ("Projects", "projects", "source\\repos", "repos", "dev", "work", "workspace", "code", "GitHub")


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
    """(이름, 경로): 문서·바탕 화면·다운로드·사진, 그리고 사용자 폴더 바로 아래의 작업 폴더(있는지만 본다). 폴더 안의
    파일은 열지 않는다(사용자가 고르기 전에는 내용을 읽지 않는다). 색인 금지 규칙(check_folder)에 걸리는 것은 뺀다."""
    out, seen = [], set()
    candidates = [(label, known_folder(guid)) for label, guid in KNOWN_FOLDERS.items()]
    candidates += [(f"작업 폴더 ({name})", str(Path.home() / name)) for name in WORK_FOLDER_NAMES]
    for label, path in candidates:
        if not path or not os.path.isdir(path) or os.path.normcase(path) in seen or check_folder(path):
            continue
        seen.add(os.path.normcase(path))
        out.append((label, os.path.normpath(path)))
    return out


def pick_folder(parent: QWidget, title: str) -> str:
    """폴더 선택 창. Qt가 넘기는 문자열에는 짝 없는 서로게이트가 빠져 있어 없는 폴더나 이름이 비슷한 다른 폴더를 가리킨다. 그대로 든
    주소에서 찾으면 원래 이름을 돌려주어 check_folder가 거절하게 한다."""
    url = QFileDialog.getExistingDirectoryUrl(parent, title, supportedSchemes=["file"])
    address = unquote_to_bytes(bytes(url.toEncoded())).decode("utf-8", "surrogatepass")
    return url.toLocalFile() if scope.storable(address) else address.removeprefix("file:").lstrip("/")


# 화면이 낮거나 배율이 높아도 창이 화면 안에 들어가게 한다: 내용은 스크롤하고 아래 단추는 늘 보인다


class Page(QWidget):
    """스크롤 안의 내용. 자리가 모자랄 때만 스크롤하도록 가장 작은 높이를 알린다(기본값은 목록을 다 펼친 높이다)."""

    def heightForWidth(self, width: int) -> int:
        return self.layout().minimumHeightForWidth(width) if self.layout().hasHeightForWidth() else -1

    def guard_wheel(self) -> None:
        """스크롤하다가 고르기 상자 위를 지나도 값이 바뀌지 않게 한다."""
        for box in self.findChildren(QComboBox):
            box.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()      # 스크롤이 받는다
            return True
        return super().eventFilter(watched, event)


def scrolling(page: Page) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.viewport().setAutoFillBackground(False)
    page.setAutoFillBackground(False)       # setWidget이 켠다: 탭 바탕이 그대로 보이게
    page.guard_wheel()
    return area


def fit_to_screen(window: QWidget) -> None:
    """이미 띄운 창을 제목 표시줄과 테두리까지 작업 영역 안에 넣는다."""
    handle = window.windowHandle()
    if handle is None or window.windowState() != Qt.WindowState.WindowNoState:
        return
    area = window.screen().availableGeometry().marginsRemoved(handle.frameMargins())
    now = window.geometry()
    width, height = min(now.width(), area.width()), min(now.height(), area.height())
    x = min(max(now.x(), area.x()), area.x() + area.width() - width)
    y = min(max(now.y(), area.y()), area.y() + area.height() - height)
    if QRect(x, y, width, height) != now:
        window.setGeometry(x, y, width, height)


class SetupDialog(QDialog):
    """첫 실행: 검색할 폴더를 한 번에 고른다. 고르기 전에는 어떤 폴더의 내용도 읽지 않는다."""

    def __init__(self, candidates: list[tuple[str, str]], drive: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NoseOut 처음 설정")
        self.setWindowIcon(app_icon())
        intro = QLabel("내용까지 찾을 폴더를 고르세요(AI가 이 폴더 안의 문서·그림·음성·영상을 읽습니다). 고르기 전에는 "
                       "폴더 안을 열지 않습니다. 최근 파일·작은 문서부터 분석하고 큰 영상·음성은 나중에 읽습니다.")
        intro.setWordWrap(True)
        page = Page()
        layout = self.choices = QVBoxLayout(page)
        layout.addWidget(intro)
        self.boxes: list[tuple[QCheckBox, str]] = []
        for label, path in candidates:
            box = QCheckBox(f"{label}  —  {path}")
            box.setChecked(True)
            layout.addWidget(box)
            self.boxes.append((box, path))
        self.extra: list[str] = []
        self.add_button = QPushButton("다른 폴더 추가…")
        layout.addWidget(self.add_button)
        self.drive = drive
        self.drive_box = QCheckBox(f"{drive} 드라이브 전체를 이름으로 검색 (파일 이름·경로만, 내용은 읽지 않음. "
                                   "Windows·프로그램·앱 데이터·숨김·개발 폴더·비밀 파일 제외)")
        self.drive_box.setChecked(True)
        layout.addWidget(self.drive_box)
        self.start_box = QCheckBox("확인을 누르면 고른 폴더의 내용 분석을 바로 시작")
        self.start_box.setChecked(True)
        layout.addWidget(self.start_box)
        if not usable_ffmpeg():
            parts_note = QLabel("영상과 녹음은 설정 > 영상·녹음에서 부품을 받아야 분석합니다.")
            parts_note.setWordWrap(True)
            layout.addWidget(parts_note)
        layout.addStretch(1)
        outer = QVBoxLayout(self)
        outer.addWidget(scrolling(page), 1)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.later_button = QPushButton("나중에")
        self.ok_button = QPushButton("확인")
        buttons.addWidget(self.later_button)
        buttons.addWidget(self.ok_button)
        outer.addLayout(buttons)
        self.resize(max(640, page.minimumSizeHint().width() + 40), 420)
        self.ok_button.clicked.connect(self.accept)
        self.later_button.clicked.connect(self.reject)
        self.add_button.clicked.connect(lambda: self.add_folder())

    def add_folder(self, path: str | None = None) -> bool:
        path = path or pick_folder(self, "검색할 폴더 고르기")
        if not path:
            return False
        problem = check_folder(os.path.normpath(path))
        if problem:
            QMessageBox.warning(self, "이 폴더는 고를 수 없습니다", problem)
            return False
        self.extra.append(os.path.normpath(path))
        box = QCheckBox(f"추가한 폴더  —  {os.path.normpath(path)}")
        box.setChecked(True)
        self.choices.insertWidget(1 + len(self.boxes), box)
        self.boxes.append((box, os.path.normpath(path)))
        return True

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self)

    def chosen(self) -> list[str]:
        return [path for box, path in self.boxes if box.isChecked()]


# 결과 표시 (UI 없이 테스트할 수 있게 함수로)


def code_line(hit) -> int | None:
    """코드 결과를 열 줄: 정의 줄이나 검색어가 든 줄(focus), 없으면 묶음의 첫 줄. 노트북(셀)은 줄이 없어 None."""
    if hit.segment != "lines" or hit.loc is None:
        return None
    focus = getattr(hit, "focus", None)
    return int(focus if focus is not None else hit.loc)


def location(hit) -> str:
    """결과가 가리키는 자리: PDF 쪽, 음성·영상 시점, 문서의 몇 번째 부분, 코드의 줄·노트북의 셀."""
    if hit.loc is None:
        return ""
    if hit.segment == "lines":
        return f"{code_line(hit)}번째 줄"
    if hit.segment == "cells":
        return f"{int(hit.loc)}번째 셀"
    if hit.segment in ("page", "page_image"):
        return f"{int(hit.loc)}쪽"
    if hit.segment in ("audio", "frame", "speech", "capture"):
        seconds = int(hit.loc)
        return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 \
            else f"{seconds // 60}:{seconds % 60:02d}"
    if hit.segment == "chunk" and hit.loc > 1:
        return f"{int(hit.loc)}번째 부분"
    return ""


def open_target(hit) -> tuple[int | None, float | None]:
    """(쪽, 초): opener.open_result에 넘길 값."""
    if hit.loc is not None and hit.segment in ("page", "page_image"):
        return int(hit.loc), None
    if hit.loc is not None and hit.segment in ("audio", "frame", "speech", "capture"):
        return None, float(hit.loc)
    return None, None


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
    text = (hit.excerpt or "").replace("«", "").replace("»", "")
    return text


def kind_label(hit) -> str:
    if hit.kind == "code":
        return f"코드 · {code_files.language(hit.path)}"
    if hit.kind == "folder":
        return "폴더"
    if hit.kind == "other":
        ext = Path(hit.path).suffix.lstrip(".").upper()
        return f"파일 · {ext}" if ext else "파일"
    return KIND_LABELS.get(hit.kind, hit.kind)


def merge(name_hits: list, content_hits: list, expanded: bool) -> tuple[list, list, set[str], int]:
    """(보일 이름 결과, 내용 결과, 이름도 맞은 내용 결과의 경로 키, 숨긴 이름 결과 수). 내용(AI) 결과의 순서·위치는 그대로
    두고, 같은 파일이 이름으로도 맞았으면 이름 칸에서 빼고 내용 칸의 그 줄에 '이름·내용'으로 표시한다. 내용은 맞지 않은 것(암호가 걸려
    읽지 못한 문서)은 '이름'이다(Hit.named)."""
    content_keys = {os.path.normcase(h.path) for h in content_hits}
    names_only = [h for h in name_hits if os.path.normcase(h.path) not in content_keys]
    both = {os.path.normcase(h.path) for h in name_hits} & content_keys
    limit = len(names_only) if expanded or not content_hits else NAME_PREVIEW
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
    return os.path.normcase(hit.path)


def _once(hits: list, seen: set[str]) -> list:
    """`seen`에 없는 파일만, 한 번씩."""
    out: dict[str, object] = {}
    for hit in hits:
        if _key(hit) not in seen:
            out.setdefault(_key(hit), hit)
    return list(out.values())


def arranged(reading: when_what.Reading, name_hits: list, content_hits: list, opened: set[int] = frozenset(), waiting: bool = False,
             partial: str = "") -> list[Group]:
    """날짜와 종류를 알아들은 검색의 묶음. 위에서부터
    1. 쓴 말이 그대로 이름에 든 것
    2. 날짜와 종류가 맞는 것
    3. 날짜와 종류에 상관없이, 쓴 말 그대로 내용에서 찾은 것 (남은 말이 있을 때만 찾는다)
    지키는 것은 하나다: 알아듣지 않았을 때 앞에 나왔을 파일은 알아들어도 눈에 띄는 자리에 있다. 그래서 1과 3의 차례는 알아듣지 않았을 때
    그대로이고, 3이 있으면 2는 몇 줄만 보이고 접는다. 한 파일은 보이는 자리 가운데 맨 위에 한 번만 나온다. 접혀서 보이지 않는 것은 아래
    묶음에서 빼지 않는다.

    `opened`: 펼친 '더 보기' 줄의 번호. `waiting`: 내용 결과가 아직 오지 않았다. `partial`: 2가 아직 일부면 그 말."""
    def split(hits: list, listed: bool) -> list:
        return [hit for hit in hits if getattr(hit, "listed", False) == listed]

    # 이름과 내용이 모두 맞은 파일은 찾은 문장과 자리를 아는 내용 결과로 보인다
    plain, found = ({_key(hit): hit for hit in split(content_hits, listed)} for listed in (False, True))
    typed = [plain.get(_key(hit), hit) for hit in split(name_hits, False)]
    named = split(name_hits, True)
    # 폴더 이름만 맞은 것(tier 3)은 내용이 맞은 것보다 뒤에 둔다
    matching = [*(found.get(_key(hit), hit) for hit in named if hit.tier < 3), *found.values(), *(hit for hit in named if hit.tier >= 3)]

    room = len(typed) if MORE in opened or not (matching or plain or waiting) else NAME_PREVIEW
    first, folded = typed[:room], typed[room:]
    seen = {_key(hit) for hit in first}
    matching = _once(matching, seen)
    room = len(matching)
    if room > LISTED_PREVIEW + 1 and MORE_LISTED not in opened and (plain or waiting):
        room = LISTED_PREVIEW
    apart = _once(list(plain.values()), seen | {_key(hit) for hit in matching[:room]})
    if not apart and not waiting:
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
    """내용 결과가 없을 때 지금 색인·작업 상태로 이유를 안내한다(info: App._update_jobs). 숫자는 색인을 센 값만 쓰고, 세는
    중이면 말하지 않는다. 아직 분석하지 않은 파일이 이 검색어에 맞을 것이라고 말하지 않는다."""
    searchable = info.get("searchable")
    if searchable is None:
        return ""
    remaining, unchecked, running = info.get("remaining"), info.get("unchecked", 0), info.get("running", False)
    if searchable == 0:
        if not info.get("scope"):
            return "내용 분석 범위가 없습니다. 설정 > 검색 범위에서 폴더를 고르면 내용으로도 찾습니다."
        if running or remaining or unchecked:
            return "아직 내용 분석 전입니다. 분석을 마친 파일만 내용으로 찾습니다."
        return "내용 분석을 마친 파일이 없습니다."
    if running:
        return f"분석 중이며 완료된 {searchable:,}개만 검색했습니다. 아직 분석하지 않은 파일은 검색 대상이 아닙니다."
    if remaining:
        return f"분석을 마친 {searchable:,}개에서 찾았습니다. 남은 {remaining:,}개는 아직 다 분석하지 못해 읽은 부분만 찾습니다."
    if unchecked:
        return f"분석을 마친 {searchable:,}개에서 찾았습니다. 아직 분석을 시작하지 않은 폴더는 검색 대상이 아닙니다."
    return f"분석을 마친 {searchable:,}개에서 찾았습니다."


def left_note(left: list, engine_trouble: bool = False) -> str:
    """다 읽지 못하고 남은 파일(retries.Left)과 언제 다시 읽는지. 없으면 빈 글."""
    resting = [file for file in left if file.until]
    if not left:
        return ""
    text = f"다 읽지 못한 파일이 {len(left):,}개 있습니다."
    if len(resting) < len(left):
        text += " '색인 시작'을 누르면 다시 읽습니다."
    if resting:
        day = time.localtime(min(file.until for file in resting))
        text += (f" 그중 {len(resting):,}개는" if len(resting) < len(left) else "") + (
            f" 읽을 때마다 앱이 꺼진 파일이라 {day.tm_mon}월 {day.tm_mday}일이 지나야 다시 읽습니다.")
    if engine_trouble:
        text += " 분석 엔진이 되풀이해서 멈췄습니다. GPU 메모리나 엔진 파일을 확인하세요."
    return text


def thumb_key(hit, grid: bool = True) -> tuple[str, float] | None:
    """작은 그림의 열쇠 (경로, 초). 그림과 영상만 있다. 영상은 처음 나온 순간의 장면. 이름으로만 찾은 그림은 내용을 분석하지
    않은 파일일 수 있어, 사용자가 격자 보기를 골랐을 때만 연다."""
    if getattr(hit, "source", "") == "name" and not grid:
        return None
    if hit.kind in ("image", "screenshot"):
        return hit.path, 0.0
    if hit.kind == "video" and getattr(hit, "moments", None):
        return hit.path, look_at(hit, duration_of(hit)) if hit.segment == "capture" else shown_at(hit.moments[0], duration_of(hit))
    return None


def square_corners(window: QWidget) -> None:
    """Windows 11이 창 모서리를 둥글게 깎지 않게 한다(DWMWA_WINDOW_CORNER_PREFERENCE = DONOTROUND). 다른 Windows에서는 하는 일이 없다."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    import ctypes

    value = ctypes.c_int(1)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(ctypes.c_void_p(int(window.winId())), 33, ctypes.byref(value), ctypes.sizeof(value))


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


class StatusLine(QLabel):
    """안내 문구. 결과 수처럼 오른쪽 위나 묶음 제목에 이미 보이는 말은 화면에 두지 않는다(quiet). 어디에 보일지는 창이 정한다
    (SearchWindow._place_status)."""

    said = Signal()

    def __init__(self):
        super().__init__()
        self.loud = False

    def setText(self, text: str, loud: bool = True) -> None:  # noqa: N802
        super().setText(text)
        self.loud = loud and bool(text)
        self.said.emit()

    def quiet(self, text: str) -> None:
        self.setText(text, loud=False)


class FootButton(QPushButton):
    """아래 줄의 글자 단추: 단축키는 진하게, 하는 일은 보조 글자로."""

    def __init__(self, key: str, text: str):
        super().__init__(f"{key}  {text}" if key else text)
        self.key, self.word, self.colors = key, text, look.LIGHT
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(text)

    def _parts(self) -> list[tuple[str, QFont]]:
        return [(part, look.font(look.SMALL, bold)) for part, bold in ((self.key, True), (self.word, False)) if part]

    def sizeHint(self) -> QSize:  # noqa: N802
        parts = self._parts()
        width = sum(QFontMetrics(font).horizontalAdvance(text) for text, font in parts) + 5 * (len(parts) - 1)
        return QSize(width + 9 + (10 if self.menu() else 0), 22)

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        ink, sub = QColor(self.colors.ink), QColor(self.colors.sub)
        if not self.isEnabled():
            sub.setAlpha(110)
            ink = sub
        if self.hasFocus():
            painter.setPen(ink)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        x = 4
        for text, font in self._parts():
            painter.setFont(font)
            painter.setPen(ink if text is self.key or self.underMouse() else sub)
            painter.drawText(QRect(x, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignVCenter, text)
            x += QFontMetrics(font).horizontalAdvance(text) + 5
        if self.menu():
            paint_arrow(painter, x - 1, self.height() // 2, sub)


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
        return QSize(QFontMetrics(look.font(look.SMALL)).horizontalAdvance(self.currentText()) + 24, 22)

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        ink = QColor(self.colors.ink if self.underMouse() or self.hasFocus() else self.colors.sub)
        if self.hasFocus():
            painter.setPen(ink)
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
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

    def __init__(self):
        super().__init__()
        self._composing = ""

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


class CaptureChip(QPushButton):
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
        painter.drawRect(frame.adjusted(0, 0, -1, -1))
        painter.setPen(QColor(self.colors.ink if self.underMouse() or self.hasFocus() else self.colors.sub))
        x, y = frame.right() + 9, self.height() // 2
        for up in (1, -1):
            painter.drawLine(x, y - 4 * up, x + 8, y + 4 * up)
        if self.hasFocus():
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


def result_row(hit, both: bool, words: list[str]) -> Row:
    """결과를 목록 한 줄로. 영상·녹음은 나온 순간을 막대로, 나머지는 찾은 문장이나 폴더를 둘째 줄에 둔다. 말한 내용으로 찾은
    영상·녹음은 그 문장도 시각과 함께 보인다."""
    path = Path(hit.path)
    moments = getattr(hit, "moments", None) or None
    captured = hit.segment == "capture" or not getattr(hit, "sure", True)
    where = captured_place(hit) if captured else f"{len(moments)}곳" if moments else place(hit)
    detail, marks = "", None
    dated = getattr(hit, "date", None)
    context = getattr(hit, "context", None)
    if context:
        focus = code_line(hit)
        detail = next((line.strip() for number, line in context if number == focus), context[0][1].strip())
    elif hit.excerpt:
        detail, marks = marked(hit.excerpt)
        marks = whole_numbers(detail, marks, words)
    return Row(path.name or hit.path, badge(hit.path, "folder" if getattr(hit, "is_dir", False) else hit.kind),
               " · ".join(t for t in ("이름" if getattr(hit, "named", False) else "이름·내용" if both else "", where, when_line.day(dated) if dated else "") if t), detail or str(path.parent), not detail,
               marks or find_words(detail, words), moments, duration_of(hit),
               at=location(hit) if hit.segment == "speech" and detail else "")


class SearchWindow(QWidget):
    """창 하나. 작게 시작하고, 사용자가 결과를 고르면 오른쪽에 미리보기를 붙여 넓어진다(expanded)."""

    query = Signal(int, str)          # 검색 서비스로 (AI 내용 검색)
    capture_query = Signal(int, object)      # 캡처로 찾기: 붙여 넣은 그림(QImage)이나 그림 파일의 경로
    superseded = Signal(int)          # 이 번호보다 앞선 요청은 화면에 쓰지 않는다: 오래 걸리는 캡처 찾기를 그만두게 한다
    name_query = Signal(int, str)     # 이름 검색 서비스로 (엔진과 무관하게 늘 보낸다)
    analyze = Signal(str)             # 이름 결과의 '내용 분석' (그 파일만)
    open_folders = Signal()
    open_settings = Signal()
    open_parts = Signal()
    hidden = Signal()                 # 창 크기·위치를 저장할 때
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
        self._typing = ""                # 입력이 멎기를 기다리는 말
        self._read_as: when_what.Reading | None = None      # 보낸 검색의 말에서 알아들은 날짜와 종류
        # 무엇으로 찾은 결과인가: (캡처, 말, 알아들은 것). 결과와 함께 받아 두고, 그릴 때 줄마다(INDEX 번호) 적는다
        self._names_for: tuple = (None, "", None)
        self._content_for: tuple = (None, "", None)
        self._found_for: dict[int, tuple] = {}
        self.capture: QImage | str | None = None     # 찾는 캡처. 이것이 있는 동안 검색 칸은 비어 있다
        self.capture_note = ""           # 캡처를 찾는 동안 하는 일, 끝난 뒤에는 찾지 못한 종류의 안내
        self.words: list[str] = []       # 노란색으로 표시할 단어
        self.narrow_words: list[str] = []        # 날짜와 종류에 맞아 찾은 결과(listed)에서는 남은 말의 단어만
        self.expanded = False            # 미리보기가 열려 있다
        self.touched = False             # 사용자가 이 검색의 결과를 고른 적이 있다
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
        self.count = QLabel()
        self.count.setObjectName("sub")
        top = QWidget()
        top.setObjectName("top")
        top_layout = QHBoxLayout(top)
        top_layout.setContentsMargins(look.PAD, 13, look.PAD, 13)
        top_layout.setSpacing(look.GAP)
        top_layout.addWidget(self.chip)
        top_layout.addWidget(self.box, 1)
        top_layout.addWidget(self.count)
        self.when = when_line.WhenLine(FootButton("Ctrl+D", "끄기"))      # 날짜와 종류로 알아들은 것
        self.notice = QLabel()
        self.notice.setObjectName("notice")
        self.notice.setWordWrap(True)
        self.notice.setContentsMargins(look.PAD, 8, look.PAD, 8)
        self.notice.hide()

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
        tools_layout.setContentsMargins(look.PAD, 5, look.PAD - 4, 5)
        tools_layout.setSpacing(4)
        tools_layout.addWidget(self.when, 1)
        self.parts_button = FootButton("", "FFmpeg 받기…")      # FFmpeg가 없어 영상을 찾지 못했다는 안내가 있을 때만 보인다
        self.parts_button.hide()
        tools_layout.addWidget(self.parts_button, 0, Qt.AlignmentFlag.AlignTop)
        tools_layout.addStretch(0)
        tools_layout.addWidget(self.kind_filter, 0, Qt.AlignmentFlag.AlignTop)
        tools_layout.addWidget(self.view_mode, 0, Qt.AlignmentFlag.AlignTop)

        # 가운데: 결과(목록이나 격자)와 미리보기
        self.list = ResultList()
        self.list.setAccessibleName("검색 결과")
        self.grid = ResultList(tiles=True)
        self.grid.setAccessibleName("검색 결과")
        self.views = QStackedWidget()
        self.views.addWidget(self.list)
        self.views.addWidget(self.grid)
        self.preview = Preview()
        self.preview.hide()
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.views, 2)
        body.addWidget(self.preview, 3)

        # 안내 문구: 목록이 비었으면 그 자리에, 아니면 목록 아래에 (_place_status)
        self.status = StatusLine()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setContentsMargins(look.PAD, 6, look.PAD, 6)
        self.status.said.connect(self._place_status)
        self.status.setText("검색 엔진을 준비하는 중…")

        # 이름 등록과 내용(AI) 분석의 진행·일시정지·완료를 따로 보여 준다
        self.jobs = QLabel()
        self.jobs.setObjectName("jobs")
        self.jobs.setWordWrap(True)
        self.jobs.setContentsMargins(look.PAD, 6, look.PAD, 6)
        self.jobs.hide()
        self.update_line = updates.UpdateLine(FootButton)      # 새 버전 알림

        # 아래: 할 수 있는 일
        self.open_button = FootButton("Enter", "열기")
        self.reveal_button = FootButton("Ctrl+Enter", "폴더에서 보기")
        self.analyze_button = FootButton("", "내용 분석")
        self.analyze_button.setToolTip("분석 범위 밖의 이 파일만 내용 분석에 추가합니다(폴더 전체는 추가하지 않음).")
        self.analyzable = lambda hit: False      # 앱이 정한다: 분석 범위 밖이고 분석할 수 있는 이름 결과인가
        self.settings_button = FootButton("", "설정…")
        self.menu_button = FootButton("", "메뉴")
        self.close_button = FootButton("Esc", "미리보기 닫기")
        self.close_button.hide()
        foot = QWidget()
        foot.setObjectName("foot")
        foot_layout = QHBoxLayout(foot)
        foot_layout.setContentsMargins(look.PAD - 4, 5, look.PAD - 4, 5)
        foot_layout.setSpacing(8)
        for button in (self.open_button, self.reveal_button, self.analyze_button):
            foot_layout.addWidget(button)
        foot_layout.addStretch(1)
        for button in (self.settings_button, self.menu_button, self.close_button):
            foot_layout.addWidget(button)
        self.foot_buttons = (self.open_button, self.reveal_button, self.analyze_button, self.settings_button,
                             self.menu_button, self.close_button)

        # 색은 page 안에만 건다: 설정 창은 이 창을 부모로 두지만 page 밖이라 바뀌지 않는다
        self.page = QWidget()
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
        layout.addWidget(self.update_line)
        layout.addWidget(foot)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.page)
        self._set_buttons(None)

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
        self.box.picture.connect(self.set_capture)
        self.box.erased.connect(self.clear_capture)
        self.chip.clicked.connect(self.clear_capture)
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
        self._chosen_was = (0, False)        # 새 버전 줄이 바뀌기 전: 고른 결과가 보였으면 그때의 목록 높이, 통째로 보일 자리를 지킬 것인가
        self.update_line.moving.connect(self._note_chosen)
        self.update_line.moved.connect(self._keep_chosen)
        self.when.switched.connect(self._send)
        for keys, action in (("Ctrl+D", self.when.switch), ("Ctrl+Return", self.reveal_selected), ("Ctrl+Enter", self.reveal_selected),
                             ("Escape", self.escape), ("Ctrl+V", self.box.paste_picture), ("Ctrl+P", self.preview.media.toggle),
                             ("Alt+Right", lambda: self.preview.media.step(1)),
                             ("Alt+Left", lambda: self.preview.media.step(-1))):
            QShortcut(QKeySequence(keys), self, action).setAutoRepeat(action != self.reveal_selected)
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
        self.restyle()

    # 모양

    def restyle(self, *_args) -> None:
        """밝게·어둡게·고대비가 바뀔 때."""
        self.colors = look.current()
        self.page.setFont(look.font())
        self.page.setStyleSheet(look.sheet(self.colors))
        for widget in (*self.foot_buttons, *self.update_line.buttons, self.parts_button, self.when.button, self.kind_filter, self.view_mode,
                       self.chip):
            widget.colors = self.colors
            widget.update()
        self.preview.paint_with(self.colors)
        self._repaint_rows()

    def _repaint_rows(self) -> None:
        for view in (self.list, self.grid):
            view.paint_with(self.colors, self.touched)

    def _place_status(self) -> None:
        """안내 문구를 둘 곳. 목록 위에는 두지 않는다: 글이 길어지거나 없어질 때마다 목록이 움직인다."""
        empty = not self.list.count()
        for view in (self.list, self.grid):
            view.say(self.status.text() if empty and self.status.loud else "")
        self.status.setVisible(self.status.loud and not empty)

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
        query = self.box.query()
        if query != self._typing or not self.debounce.isActive():
            self._typing = query
            self.debounce.start()

    def _send_typed(self) -> None:
        """입력이 멎었다. 찾을 말이 그대로면(조합하던 글자가 확정됐을 뿐이면) 다시 찾지 않는다."""
        if self.capture is None and self.box.query() == self._asked and self.content_state != "error":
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
        self.touched, self.picked = False, None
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
            self.content_hits, self._content_for = list(hits), (self.capture, "", None)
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

    def _send(self) -> None:
        text = self.box.query()
        self._next_request()
        self.debounce.stop()
        self._hold.stop()
        self._asked = text if self.capture is None else None
        self.when.hear(text if self.capture is None else "")
        as_before, self._read_as = self.when.reading == self._read_as, self.when.reading
        if self.capture is not None:
            self.names_expanded = self.listed_expanded = self._names_due = False
            self.name_hits, self.content_hits, self.content_error, self.capture_note = [], [], "", ""
            self.text, self.content_state = "", "waiting"
            self._render()
            self.capture_query.emit(self.request, self.capture)
            return
        self.content_error, self._names_due = "", bool(text) and (text, self._read_as) == self._drawn
        if text != self.text or not as_before:       # 새 검색: 처음 상태로 돌아간다. 같은 검색을 다시 보내면 새 답이 올 때까지 결과와 고른 줄을 지킨다
            self.names_expanded = self.listed_expanded = False
            self.name_hits, self.content_hits = [], []
            self.touched, self.picked = False, None
        if not text:
            self.content_state = "idle"
            self.show_results(self.request, "", [])
            return
        # 이름 검색은 AI 엔진 시작·실패·버전 불일치·색인 진행과 상관없이 바로 보낸다
        self.text = text
        self.name_query.emit(self.request, text)
        if self.when.reading is not None and not self.when.reading.rest:
            self.content_state = "done"      # 날짜와 종류뿐이다: 내용으로 찾을 말이 없어 엔진을 기다리지 않는다
            if not self.hits:
                self.status.setText("찾는 중…")
            return
        if not self.engine_ready:
            self.content_state = "error" if self.engine_problem else "waiting"
            self.content_error = self.engine_problem or ""
            self.status.setText(f"{self.engine_problem} 이름 일치만 찾습니다." if self.engine_problem
                                else "검색 엔진을 준비하는 중… 준비되면 바로 찾습니다. 이름 일치는 먼저 보여 줍니다.")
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
        self.engine_ready = True
        self.engine_problem = None
        if self.capture is not None:       # 캡처 찾기는 이 엔진을 기다리지 않는다
            return
        self.status.setText(message)
        if self.box.query():
            self._send()

    def show_results(self, request: int, text: str, hits: list) -> None:
        """내용(AI) 결과. 순서·위치(쪽·시점·줄)는 받은 그대로 보인다."""
        if request < self.request:          # 더 최근 검색이 있다
            return
        self._hold.stop()
        self.shown_request = request
        self.content_hits, self._content_for = list(hits), (None, text, self._read_as)
        self.content_state = "done" if text else "idle"
        self.text = text
        self._render()

    def show_name_results(self, request: int, text: str, hits: list) -> None:
        if request < self.request or text != self.text:
            return
        self.name_hits, self._names_for = list(hits), (None, text, self._read_as)
        self._names_due = False
        if not self._hold.isActive():
            self._render()

    def refresh_names(self) -> None:
        """이름 목록이 커밋되면(등록 중·감시 반영) 보낸 검색의 이름만 다시 찾는다. 요청 번호는 그대로라 내용 결과는 남는다.
        그 뒤에 입력한 말은 여기서 찾지 않는다: 아직 보내지 않은 검색이라 곧 새 번호로 나간다."""
        if self.text and code_files.query_text(self.text) is None:
            self.name_query.emit(self.request, self.text)

    def _render(self) -> None:
        text, selected = self.text, self.current_hit()
        # 고른 줄은 결과가 더 와도 지킨다. 아직 고르지 않았으면 Enter로 열리는 것은 늘 첫 결과다
        keep = self.picked or (os.path.normcase(selected.path) if selected is not None and self.touched else None)
        reading = self.when.reading

        def row_in(groups: list[Group]) -> int:
            return next((i for i, h in enumerate(hit for group in groups for hit in group.hits) if _key(h) == keep), -1)

        groups, both = self._groups(reading)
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
            if self._drawn == (text, reading) and (self._names_due or self.content_state == "waiting"):
                # 같은 검색을 다시 하는 중이라 아직 오지 않은 답에 있을 수 있다. 빠졌는지 알 때까지 지금 목록과 미리보기를 그대로 둔다
                if self.capture is not None:
                    self._say_capture()
                return
            self.touched, self.picked = False, None      # 고른 파일이 결과에서 빠졌거나, 이전 검색의 목록에서 고른 것이다
        self.hits = [hit for group in groups for hit in group.hits]
        names = {id(hit) for hit in self.name_hits}
        self._found_for = {i: self._names_for if id(hit) in names else self._content_for for i, hit in enumerate(self.hits)}
        self._found_for.update({group.more: self._names_for for group in groups if group.hidden})
        self.words = search_words(text)
        self.narrow_words = search_words(reading.rest) if reading is not None else self.words
        again, self._drawn = self._drawn == (text, reading), (text, reading)
        view = self.views.currentWidget()
        in_sight = self._in_sight(view)
        on_more = self.list.currentItem().data(INDEX) if self.list.currentItem() is not None else None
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
                row = result_row(hit, _key(hit) in both, self._words_for(hit))
                row.thumb = self._thumbs.get(thumb_key(hit))
                tip = f"{hit.path}\n{kind_label(hit)}" + (f", {place(hit)}" if place(hit) else "")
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
                self.status.setText("찾은 코드가 없습니다. 코드 폴더를 추가하고 색인했는지 확인하세요.")
        elif name_count:
            tail = {"waiting": "내용은 찾는 중…" if self.engine_ready else "내용은 검색 엔진 준비 중",
                    "error": self.content_error or "내용 검색을 쓸 수 없습니다"}.get(self.content_state, "내용 결과 없음")
            if self.content_state == "done" and self.index_info.get("running"):
                tail += " (분석 중: 완료된 파일만 검색)"
            self.status.setText(f"이름 일치 {name_count}개 · {tail}", loud=self.content_state != "waiting")       # 기다리는 중인 것은 제목 줄에도 있다
        elif self.content_state == "done" or not text:
            self.status.setText(self.empty_text() if text else "")
        # 이름 결과를 보다가 내용 결과가 도착해도 고른 줄과 보던 자리를 유지한다
        if self.hits:
            self._select(max(found, 0))
        if on_more in (MORE, MORE_LISTED) and self.touched:
            for item in self.nav:
                if item.data(INDEX) == on_more:
                    self.list.setCurrentItem(item)
        self._repaint_rows()
        self._place_status()
        self._set_buttons(self.current_hit())
        for bar, value in zip((self.list.verticalScrollBar(), self.grid.verticalScrollBar()), scrolled):
            bar.setValue(value if found >= 0 or again else 0)
        if found >= 0 and in_sight and not self._in_sight(view):
            view.scrollToItem(view.currentItem())           # 위에 줄이 늘어 보던 줄이 밀려났다
        if self.expanded:
            if self.picked is None:
                self.preview.clear()
            elif found >= 0:
                self.preview.show_hit(self.hits[found], self._preview_words(self.hits[found]))
        self._thumb_timer.start()

    def _groups(self, reading: when_what.Reading | None) -> tuple[list[Group], set[str]]:
        """(목록의 묶음들, 이름과 내용이 모두 맞은 파일)."""
        waiting = {"waiting": "찾는 중…" if self.engine_ready else "검색 엔진 준비 중",
                   "error": "사용할 수 없음"}.get(self.content_state)
        if reading is not None:
            opened = {MORE} if self.names_expanded else set()
            if self.listed_expanded or self.views.currentWidget() is self.grid:          # 격자에는 '더 보기'가 없다
                opened.add(MORE_LISTED)
            groups = arranged(reading, self.name_hits, self.content_hits, opened, self.content_state == "waiting", self.when.partial())
            if groups and waiting and not self.content_hits:
                groups.append(Group(f"내용 · {waiting}", []))
            return groups if self.name_hits or self.content_hits else [], \
                {_key(hit) for hit in self.name_hits} & {_key(hit) for hit in self.content_hits}
        names_shown, content, both, hidden = merge(self.name_hits, self.content_hits, self.names_expanded)
        groups = [Group(f"이름 일치 · {len(names_shown) + hidden}개", names_shown, hidden, MORE,
                        f"이름 일치 {hidden}개 더 보기 (Enter)")] if names_shown else []
        if content or names_shown and waiting:
            label = "코드" if code_files.query_text(self.text) is not None else "내용"
            title = f"{label} · {len(content)}개" if content else f"{label} · {waiting}"
            groups.append(Group(title if names_shown else "", content))       # 내용 결과뿐이면 제목 줄 없이 바로 보인다
        return groups, both

    def _words_for(self, hit) -> list[str]:
        return self.narrow_words if getattr(hit, "listed", False) else self.words

    @staticmethod
    def _in_sight(view) -> bool:
        """고른 줄이 지금 화면에 보인다."""
        item = view.currentItem()
        return item is not None and view.viewport().rect().intersects(view.visualItemRect(item))

    def empty_text(self) -> str:
        note = content_note(self.index_info) if self.engine_ready else ""
        if self.index_info.get("names_busy"):
            note += (" " if note else "") + "이름 등록이 진행 중이라 이름 결과도 아직 일부입니다."
        partial = "파일 날짜를 확인하는 중이라 아직 일부입니다." if self.when.partial() else ""
        if self.when.reading is not None and not self.when.reading.rest:
            note = self.when.nothing()
        note = " ".join(t for t in (note, partial) if t)
        return f"일치하는 파일 없음 · {note}" if note else "일치하는 파일 없음"

    def set_jobs(self, text: str, busy: bool = True) -> None:
        """이름 등록과 내용 분석의 상태. 할 일이 남았거나 문제가 있을 때만 줄을 차지한다(끝난 상태는 설정 > 색인 현황에 있다)."""
        self.jobs.setText(text)
        self.jobs.setVisible(bool(text) and busy)

    # 고르기와 미리보기

    def pick(self) -> None:
        """사용자가 지금 줄을 골랐다: 미리보기를 연다. 검색 결과가 저절로 뜬 것만으로는 부르지 않는다."""
        if self.list.currentItem() is not None and self.views.currentWidget() is self.list \
                and self.list.currentItem().data(INDEX) in (MORE, MORE_LISTED):
            self.touched, self.picked = True, None
            self._repaint_rows()
            if self.expanded:
                self.preview.clear()
            return
        hit = self.current_hit()
        if hit is None:
            return
        self.touched, self.picked = True, os.path.normcase(hit.path)
        self._repaint_rows()
        self.open_preview()
        self.preview.show_hit(hit, self._preview_words(hit))

    def _preview_words(self, hit) -> list[str]:
        """검색어 단어에, 발췌에서 표시된 글자를 더한다: 어미가 달라도("running"과 "run") 실제로 맞은 단어가 표시된다."""
        text, marks = marked(hit.excerpt or "")
        return list(dict.fromkeys([*self._words_for(hit), *(text[start:start + size] for start, size in marks)]))

    def move_selection(self, step: int) -> None:
        """↑↓. 아직 고르지 않았으면 Enter로 열릴 줄(첫 결과)부터 고른다."""
        if not self.nav:
            return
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
        """새 버전 줄 때문에 목록이 짧아져도 보고 있던 결과가 가려지지 않게 한다. 화면 밖에 있던 것은 따라가지 않는다."""
        if not self.isVisible():
            return
        (height, keep), (place, _) = self._chosen_was, self._chosen_place()
        self.views.setMinimumHeight(place.height() if keep and not self.update_line.isHidden() else 0)
        for _ in range(2):                   # 줄이 자기 폭을 알아야 높이를 정한다
            self.update_line.layout().activate()
            self._make_room()
            self.layout().activate()
            self.page.layout().activate()
        place, shown = self._chosen_place()
        if shown.height() < height and place.bottom() > shown.bottom():
            view = self.views.currentWidget()
            view.scrollTo(view.currentIndex())

    def _make_room(self) -> None:
        """새 버전 줄이 보이는 동안은 글이 잘리지 않을 만큼의 높이를 지킨다. 창이 그보다 작으면 모자란 만큼 커진다."""
        need = self.page.layout().totalMinimumHeightForWidth(self.page.width()) if not self.update_line.isHidden() else 0
        if self.page.minimumHeight() != max(need, 0):
            self.page.setMinimumHeight(max(need, 0))

    def open_preview(self) -> None:
        if self.expanded:
            return
        self._remember_geometry()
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

    def close_preview(self) -> None:
        """미리보기를 닫고 다시 작게. 검색어, 고른 줄, 목록 위치는 그대로다."""
        if not self.expanded:
            return
        if self.preview.isAncestorOf(QApplication.focusWidget() or self):
            self.box.setFocus()
        self._remember_geometry()
        self.preview.clear()
        self.preview.hide()
        self.close_button.hide()
        for widget in (self.close_button.parentWidget(), self.page, self):
            widget.layout().invalidate()       # 미리보기가 있을 때의 최소 크기를 버려야 원래 크기까지 작아진다
            widget.layout().activate()
            if widget is self.page:
                self._make_room()
        self.expanded = False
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

    def reset_geometry(self) -> None:
        """설정 > 화면의 기본값: 저장한 크기·위치를 지우고 기본 크기로 화면 가운데에 둔다."""
        self.close_preview()
        self.geometries = {"small": [], "large": []}
        self._restored = set()
        self._place(prefs.fit_rect([], screen_rects(), SMALL_SIZE))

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
        self._remember_geometry(changed=True)
        self._make_room()
        self._thumb_timer.start()

    def showEvent(self, event):  # noqa: N802
        self._settled_at = time.monotonic() + SETTLE_SECONDS
        super().showEvent(event)
        if "small" not in self.adjusted:
            self._note_placed()
        square_corners(self)
        self.update_line.refresh()

    def hideEvent(self, event):  # noqa: N802
        if not event.spontaneous():     # 최소화(시스템이 숨김)는 크기·위치를 바꾸지 않는다
            self._remember_geometry(hiding=True)
            self.close_preview()        # 재생을 멈추고 파일을 놓는다. 다음에는 작게 열린다
            self._drop_thumb_jobs()
            self.update_line.put_away()
        super().hideEvent(event)
        self.hidden.emit()

    def _view_changed(self, *_args) -> None:
        row = self._current_row()
        self.views.setCurrentWidget(self.grid if self.view_mode.currentData() == "grid" else self.list)
        if 0 <= row < len(self.hits):
            self._select(row)
        if self.when.reading is not None and not self._hold.isActive():
            self._render()               # 격자에서는 날짜가 맞는 것을 접지 않는다
        self._thumb_timer.start()

    def set_dating(self, dating: bool) -> None:
        """이름 목록이 파일의 날짜를 채우기 시작했거나(아직 일부라고 알린다) 다 채웠다: 만든 날로 찾은 것은 이름도 내용도 달라진다."""
        filled, self.when.dating = self.when.dating and not dating, dating
        if self.when.reading is None or not self.when.reading.dated:
            return
        if filled:
            self._asked = None
            if not self.debounce.isActive():         # 입력하는 중이면 곧 새로 찾는다
                self._send()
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
        self.touched, self.picked = False, None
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
        """내용 검색의 문제(엔진 시작 실패 -1, 버전이 다른 색인 등). 이름 결과는 그대로 둔다."""
        if request == -1 and not self.engine_ready:
            self.engine_problem = message
        if self.capture is not None:
            return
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
        """저장된 내용을 모두 지운다: 찾은 말, 결과, 작은 그림, 미리보기(재생 중인 영상도)를 비운다."""
        self.close_preview()
        self.preview.clear()
        self._drop_capture()
        self._drop_thumb_jobs()
        self._thumbs.clear()
        self.box.clear()
        self._send()

    def shutdown(self) -> None:
        """앱을 끝낼 때: 미리보기와 작은 그림을 읽던 스레드를 끝낸다."""
        self.preview.shutdown()
        self._drop_thumb_jobs()
        if self._thumb_loader is not None:
            self._thumb_thread.quit()
            self._thumb_thread.wait(5000)

    # 결과 열기

    def _usable_row(self) -> int | None:
        """지금 줄의 번호. 그 줄이 지금 검색 칸의 말(이나 캡처)로 찾은 것이 아니면 None: 파일에 무언가 하는 길은 모두 여기를 지난다.
        입력한 직후나 새 결과를 기다리는 동안에는 화면에 이전 줄이 남아 있다. 말이 같아도 그 말의 날짜가 달라졌으면(자정이 지난 "오늘",
        끄거나 켠 뒤) 다른 검색이다. 그때는 아무것도 열지 않고, 아직 보내지 않은 검색이면 기다리지 않고 바로 보낸다."""
        row, query = self._current_row(), self.box.query()
        capture, text, read_as = self._found_for.get(row, (None, None, None))
        if self.capture is not None:
            return row if capture is self.capture else None
        now = self.when.means(query)
        if capture is None and (text, read_as) == (query, now):
            return row
        if query != self._asked or now != self._read_as:
            self._send()
        return None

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
        if row is None:
            return
        hit = self.hits[row]
        page, seconds = open_target(hit)
        try:
            if getattr(hit, "status", None) == "unavailable":
                self.status.setText("이 파일이 있는 폴더를 지금 열 수 없습니다(드라이브 분리·이름 변경 등). "
                                    "다시 열리면 목록이 갱신됩니다.")
                return
            if getattr(hit, "is_dir", False):
                opener.open_folder(hit.path)
                self.status.setText(f"폴더를 열었습니다: {Path(hit.path).name}")
                return
            if opener.is_executable(hit.path) and (hit.kind != "code" or getattr(hit, "source", "") == "name"):
                # 프로그램·스크립트·바로 가기는 Enter로 실행하지 않는다: 탐색기에서 위치만 보여 준다.
                # 코드 검색 결과(code:)는 원래대로 편집기·메모장의 그 줄에서 연다(실행하지 않음).
                opener.reveal(hit.path)
                self.status.setText(f"실행할 수 있는 파일이라 열지 않고 위치를 보여 줍니다: {Path(hit.path).name}")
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
                                "파일이 더 이상 없습니다(옮겨졌거나 지워짐). 다시 색인하면 목록에서 빠집니다.")
        except OSError as error:
            log.exception("open failed")
            self.status.setText(f"파일을 열지 못했습니다: {error.strerror or '알 수 없는 오류'}")

    def reveal_selected(self) -> None:
        row = self._usable_row()
        if row is None or row < 0:
            return
        hit = self.hits[row]
        try:
            opener.reveal(hit.path)
        except FileNotFoundError:
            self.status.setText(TOO_LONG if scope.too_long(hit.path) else "파일이 더 이상 없습니다(옮겨졌거나 지워짐).")
        except OSError:
            log.exception("reveal failed")
            self.status.setText("탐색기를 열지 못했습니다. 다시 시도하세요.")

    # 키보드: 검색 칸에서 ↑↓로 결과를 고른다 (원본 패널과 같음)

    def eventFilter(self, watched, event):  # noqa: N802
        if watched is self.box and event.type() == QEvent.Type.KeyPress and self.hits \
                and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and not event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self.move_selection(1 if event.key() == Qt.Key.Key_Down else -1)
            return True
        if watched is self.page and event.type() == QEvent.Type.LayoutRequest:
            self._make_room()
        return super().eventFilter(watched, event)

    def summon(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()
        if sys.platform == "win32" and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            hotkey.bring_to_front(int(self.winId()))
        self.box.setFocus()
        self.box.selectAll()
        if self.capture is None and self.when.stale(self.box.query()):
            self._send()

    def closeEvent(self, event):  # noqa: N802
        # 창을 닫아도 트레이에서 계속 돈다. 끝내려면 트레이 메뉴의 '종료'.
        event.ignore()
        self.hide()


# 검색 폴더와 색인


class FoldersDialog(QWidget):
    """검색 범위 관리. 설정창의 '검색 범위' 탭에 그대로 들어간다(2026-10-14: 따로 뜨던 '검색 폴더' 창과 같은 화면·같은 저장).
    여기서 바꾼 범위는 누르는 즉시 settings.json에 저장된다(설정창의 적용·취소·기본값 복원과 무관)."""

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

    def __init__(self, folders: list[str], parent=None, exclusions: list[str] | None = None, watch: bool = True,
                 code_folders: list[str] | None = None, code_editor: str = "", name_folders: list[str] | None = None,
                 extra_files: list[str] | None = None, name_method: str = "auto"):
        super().__init__(parent)
        self.setWindowTitle("검색 폴더")
        self.setWindowIcon(app_icon())
        self.resize(760, 580)
        self.stop_requested = False
        self.paused = False
        self.auto = False
        self._before_auto = ""
        self._notice: Callable[[list | None], str] | None = None     # 마지막 작업의 안내를, 지금 남은 파일(모르면 None)로 쓰는 함수
        self._noticed = ""                       # 그렇게 쓴 글
        self._left: list | None = None           # 그때의 남은 파일
        self._unread: set[str] = set()           # 마지막으로 마친 색인이 다 읽지 못한 파일
        intro = QLabel("<b>이 탭의 변경은 누르는 즉시 저장됩니다</b>(아래 적용·취소·기본값 복원과 무관). "
                       "<b>이름 검색 범위</b>는 파일 이름·경로만 등록하고, <b>AI 분석</b> 폴더·개별 파일은 내용까지 읽습니다. "
                       "파일은 바꾸지 않습니다. AI 분석 폴더로 드라이브 전체·사용자 폴더 전체·Windows와 프로그램 폴더는 "
                       "고를 수 없습니다.")
        intro.setWordWrap(True)
        self.list = QListWidget()
        self.list.addItems(folders)
        self.excluded_list = QListWidget()
        self.excluded_list.addItems(exclusions or [])
        self.code_list = QListWidget()
        self.code_list.addItems(code_folders or [])
        self.add_code_button = QPushButton("코드 폴더 추가…")
        self.remove_code_button = QPushButton("목록에서 빼기")
        self.editor_box = QComboBox()
        self.editor_box.addItem("자동 (설치된 편집기)", "")
        installed = opener.installed_editors()
        for editor in opener.EDITORS:
            if editor.id in installed:
                self.editor_box.addItem(editor.name, editor.id)
        self.editor_box.addItem("메모장 (줄 위치로 열지 못함)", "notepad")
        self.editor_box.setCurrentIndex(max(0, self.editor_box.findData(code_editor)))
        found = ", ".join(e.name for e in opener.EDITORS if e.id in installed)
        self.editor_note = QLabel(f"줄 위치로 여는 편집기: {found}" if found else
                                  f"줄 위치로 여는 편집기({opener.SUPPORTED})를 찾지 못했습니다. 코드는 메모장으로 "
                                  "처음부터 열립니다.")
        self.editor_note.setWordWrap(True)
        self.add_button = QPushButton("폴더 추가…")
        self.remove_button = QPushButton("목록에서 빼기")
        self.exclude_button = QPushButton("제외 폴더 추가…")
        self.unexclude_button = QPushButton("제외 해제")
        self.start_button = QPushButton("색인 시작")
        self.stop_button = QPushButton("중지")
        self.stop_button.setEnabled(False)
        self.pause_button = QPushButton("일시정지")
        self.pause_button.setEnabled(False)
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.state = QLabel("대기 중")
        self.state.setWordWrap(True)
        self.indexing = False
        self.speech = "idle"         # 받아쓰기: running | paused | idle (show_speech)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        self.log.setPlaceholderText("색인 결과와 문제가 있는 파일이 여기 표시됩니다.")

        row = QHBoxLayout()
        for button in (self.add_button, self.remove_button):
            row.addWidget(button)
        row.addStretch(1)
        actions = QHBoxLayout()
        self.parts_button = QPushButton("영상·녹음 부품 받기…")      # FFmpeg가 없어 분석하지 못한 파일이 있을 때만 보인다
        self.parts_button.hide()
        self.parts_button.clicked.connect(self.open_parts)
        actions.addWidget(self.parts_button)
        actions.addStretch(1)
        actions.addWidget(self.pause_button)
        actions.addWidget(self.start_button)
        actions.addWidget(self.stop_button)
        included = QWidget()
        included_layout = QVBoxLayout(included)
        included_layout.addWidget(self.list)
        included_layout.addLayout(row)
        excluded = QWidget()
        excluded_layout = QVBoxLayout(excluded)
        excluded_layout.addWidget(self.excluded_list)
        excluded_buttons = QHBoxLayout()
        excluded_buttons.addWidget(self.exclude_button)
        excluded_buttons.addWidget(self.unexclude_button)
        excluded_buttons.addStretch(1)
        excluded_layout.addLayout(excluded_buttons)
        coding = QWidget()
        coding_layout = QVBoxLayout(coding)
        code_intro = QLabel("코드 폴더의 소스 파일·저장소 문서만 별도 코드 색인에 넣습니다. 검색어를 'code:'로 시작하면 "
                            "코드만 찾습니다(예: code: retry with backoff). 의존성·빌드 폴더(node_modules, vendor, build, "
                            "dist 등), git이 무시하는 파일, 데이터·비밀·1MB 넘는 파일은 읽지 않습니다.")
        code_intro.setWordWrap(True)
        coding_layout.addWidget(code_intro)
        coding_layout.addWidget(self.code_list)
        code_buttons = QHBoxLayout()
        code_buttons.addWidget(self.add_code_button)
        code_buttons.addWidget(self.remove_code_button)
        code_buttons.addStretch(1)
        code_buttons.addWidget(QLabel("코드 열기"))
        code_buttons.addWidget(self.editor_box)
        coding_layout.addLayout(code_buttons)
        coding_layout.addWidget(self.editor_note)
        self.tabs = QTabWidget()
        self.tabs.addTab(included, "AI 분석 폴더")
        self.tabs.addTab(coding, "코드 폴더")
        self.tabs.addTab(excluded, "제외 폴더(공통)")
        # 이름 검색 범위 (드라이브 전체 가능)
        self.name_list = QListWidget()
        self.name_list.addItems(name_folders or [])
        self.locked = False             # 저장된 내용을 모두 지우는 중
        self.add_name_button = QPushButton("드라이브·폴더 추가…")
        self.remove_name_button = QPushButton("목록에서 빼기")
        self.name_pause_button = QPushButton("이름 등록 일시정지")
        self.name_cancel_button = QPushButton("중지")
        self.name_rescan_button = QPushButton("다시 등록")
        self.name_state = QLabel("이름 목록: 대기 중")
        self.name_state.setWordWrap(True)
        self.name_paused = False
        naming = QWidget()
        naming_layout = QVBoxLayout(naming)
        name_intro = QLabel("여기 고른 범위는 파일 이름·경로만 등록해 이름으로 찾습니다(내용은 읽지 않음, AI 엔진 없이 동작). "
                            "드라이브 전체도 고를 수 있습니다. Windows·프로그램·ProgramData·앱 데이터(AppData) 폴더, 숨김·시스템 "
                            "파일, node_modules·.venv 같은 개발 폴더, 키·인증서 같은 비밀 파일, 링크·정션은 넣지 않습니다. "
                            "내용 분석은 'AI 분석 폴더'와 이름 결과에서 '내용 분석'으로 고른 파일만 합니다. "
                            "외장 드라이브 전체를 고르면 감시 중에는 안전하게 제거되지 않을 수 있으니 자동 반영을 끄고 빼세요.")
        name_intro.setWordWrap(True)
        naming_layout.addWidget(name_intro)
        naming_layout.addWidget(self.name_list)
        name_buttons = QHBoxLayout()
        for button in (self.add_name_button, self.remove_name_button):
            name_buttons.addWidget(button)
        name_buttons.addStretch(1)
        for button in (self.name_pause_button, self.name_cancel_button, self.name_rescan_button):
            name_buttons.addWidget(button)
        naming_layout.addLayout(name_buttons)
        method_row = QHBoxLayout()
        method_row.addWidget(QLabel("등록 방식"))
        self.method_box = QComboBox()
        for key, label in NAME_METHODS.items():
            self.method_box.addItem(label, key)
        self.method_box.setCurrentIndex(max(0, self.method_box.findData(name_method)))
        method_row.addWidget(self.method_box, 1)
        self.walk_check_button = QPushButton("폴더 순회로 전체 확인")
        self.walk_check_button.setToolTip("하드링크의 다른 이름 등 MFT 목록에 없는 항목까지 폴더를 걸어 다시 맞춥니다.")
        method_row.addWidget(self.walk_check_button)
        naming_layout.addLayout(method_row)
        method_note = QLabel("NTFS 드라이브는 볼륨 단위 메타데이터(MFT 목록·변경 기록)를 읽지만, 등록·검색은 고른 범위와 제외 "
                             "규칙 안만 합니다. 파일 내용은 읽지 않습니다. 빠른 NTFS는 '다시 등록'을 누를 때만 관리자 권한을 "
                             "요청하고, 자동 실행 때는 요청하지 않습니다. 네트워크·NTFS가 아닌 드라이브는 폴더 순회로 합니다.")
        method_note.setWordWrap(True)
        naming_layout.addWidget(method_note)
        self.method_state = QLabel("현재 방식: 확인 중")
        self.method_state.setWordWrap(True)
        naming_layout.addWidget(self.method_state)
        naming_layout.addWidget(self.name_state)
        self.tabs.addTab(naming, "이름 검색 범위")
        # 이름 결과에서 하나씩 '내용 분석'에 추가한 파일
        self.extra_list = QListWidget()
        self.extra_list.addItems(extra_files or [])
        self.remove_extra_button = QPushButton("목록에서 빼기")
        chosen = QWidget()
        chosen_layout = QVBoxLayout(chosen)
        chosen_note = QLabel("검색 창의 이름 결과에서 '내용 분석'을 누른 파일입니다. 그 파일만 읽고, 들어 있는 폴더는 분석 범위에 "
                             "넣지 않습니다. 빼면 그 파일에서 저장한 내용도 바로 지웁니다.")
        chosen_note.setWordWrap(True)
        chosen_layout.addWidget(chosen_note)
        chosen_layout.addWidget(self.extra_list)
        extra_buttons = QHBoxLayout()
        extra_buttons.addWidget(self.remove_extra_button)
        extra_buttons.addStretch(1)
        chosen_layout.addLayout(extra_buttons)
        self.tabs.addTab(chosen, "AI 분석 개별 파일")
        scope_note = QLabel("폴더를 빼거나 제외하면 저장된 내용도 바로 지웁니다. 내 파일은 그대로입니다. 다시 넣으면 처음부터 읽습니다. "
                            "자동 반영이 켜져 있으면 이미 색인한 폴더의 변경을 바로 확인하고, "
                            "처음 고른 폴더는 '색인 시작'으로 읽습니다.")
        scope_note.setWordWrap(True)
        pause_note = QLabel("일시정지: 현재 파일/단계 완료 뒤 같은 작업에서 대기 · 이어하기: 남은 작업 계속 · "
                            "중지: 작업과 색인 엔진 종료, 다음 색인 때 목록을 다시 확인")
        pause_note.setWordWrap(True)
        self.watch_box = QCheckBox("폴더 변경 자동 반영 (파일 추가·수정·삭제·이름 변경 감시)")
        self.watch_box.setChecked(watch)
        self.watch_state = QLabel("")
        self.watch_state.setWordWrap(True)
        watch_row = QHBoxLayout()
        watch_row.addWidget(self.watch_box)
        watch_row.addWidget(self.watch_state, 1)
        # Windows 폴더 감시 핸들이 열려 있으면 상위 폴더의 이동·이름 변경이 거부된다(실측). 감시를 끄면 핸들이 닫힌다.
        self.watch_note = QLabel("감시 중에는 검색 폴더의 상위 폴더를 옮기거나 이름을 바꿀 수 없습니다. "
                                 "그런 작업 전에는 자동 반영을 잠시 끄세요.")
        self.watch_note.setWordWrap(True)
        page = Page()
        layout = QVBoxLayout(page)
        layout.addWidget(intro)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(scope_note)
        layout.addWidget(pause_note)
        layout.addLayout(watch_row)
        layout.addWidget(self.watch_note)
        layout.addLayout(actions)
        layout.addWidget(self.progress)
        layout.addWidget(self.state)
        layout.addWidget(self.log, 1)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolling(page))

        self.add_button.clicked.connect(self.add_folder)
        self.remove_button.clicked.connect(self.remove_folder)
        self.start_button.clicked.connect(lambda: self.start_indexing.emit(self.folders()))
        self.stop_button.clicked.connect(self._stop_clicked)
        self.pause_button.clicked.connect(self._pause_clicked)
        self.exclude_button.clicked.connect(self.add_exclusion)
        self.unexclude_button.clicked.connect(self.remove_exclusion)
        self.watch_box.toggled.connect(self.watch_toggled)
        self.add_code_button.clicked.connect(lambda: self.add_code_folder())
        self.remove_code_button.clicked.connect(self.remove_code_folder)
        self.editor_box.currentIndexChanged.connect(lambda _: self.editor_changed.emit(self.editor_box.currentData()))
        self.add_name_button.clicked.connect(lambda: self.add_name_folder())
        self.remove_name_button.clicked.connect(self.remove_name_folder)
        self.remove_extra_button.clicked.connect(self.remove_extra)
        self.name_pause_button.clicked.connect(self._name_pause_clicked)
        self.name_cancel_button.clicked.connect(self.name_cancel)
        self.name_rescan_button.clicked.connect(self.name_rescan)
        self.method_box.currentIndexChanged.connect(lambda _: self.name_method_changed.emit(self.method_box.currentData()))
        self.walk_check_button.clicked.connect(self.name_walk_check)

    def show_scope(self, settings: Settings) -> None:
        """목록과 고른 값을 지금 설정과 같게 한다(저장하지 못한 변경을 되돌릴 때 등). 신호는 보내지 않는다."""
        for widget, paths in ((self.list, settings.folders), (self.code_list, settings.code_folders),
                              (self.excluded_list, settings.exclusions), (self.name_list, settings.name_folders),
                              (self.extra_list, settings.extra_files)):
            widget.clear()
            widget.addItems(paths)
        for box in (self.method_box, self.editor_box, self.watch_box):
            box.blockSignals(True)
        self.method_box.setCurrentIndex(max(0, self.method_box.findData(settings.name_method)))
        self.editor_box.setCurrentIndex(max(0, self.editor_box.findData(settings.code_editor)))
        self.watch_box.setChecked(settings.watch)
        for box in (self.method_box, self.editor_box, self.watch_box):
            box.blockSignals(False)

    def name_folders(self) -> list[str]:
        return [self.name_list.item(i).text() for i in range(self.name_list.count())]

    def add_name_folder(self, path: str | None = None) -> bool:
        """이름 검색 범위: 드라이브 루트·사용자 폴더 전체 허용(이름·경로만), 시스템 폴더·링크·정션은 거부."""
        path = path or pick_folder(self, "이름으로 찾을 드라이브·폴더 고르기")
        if not path:
            return False
        path = os.path.normpath(path)
        if len(path) == 2 and path[1] == ":":
            path += "\\"
        problem = check_name_folder(path)
        if problem:
            self.warn_folder(problem)
            return False
        if os.path.normcase(path) in {os.path.normcase(f) for f in self.name_folders()}:
            return False
        self.name_list.addItem(path)
        self.name_folders_changed.emit(self.name_folders())
        return path in self.name_folders()

    def remove_name_folder(self) -> None:
        for item in self.name_list.selectedItems():
            self.name_list.takeItem(self.name_list.row(item))
        self.name_folders_changed.emit(self.name_folders())

    def extra_files(self) -> list[str]:
        return [self.extra_list.item(i).text() for i in range(self.extra_list.count())]

    def remove_extra(self) -> None:
        for item in self.extra_list.selectedItems():
            self.extra_list.takeItem(self.extra_list.row(item))
        self.extra_changed.emit(self.extra_files())

    def _name_pause_clicked(self) -> None:
        if self.name_paused:
            self.name_resume.emit()
        else:
            self.name_pause.emit()

    def names_paused(self, paused: bool) -> None:
        self.name_paused = paused
        self.name_pause_button.setText("이름 등록 이어하기" if paused else "이름 등록 일시정지")
        if paused:
            self.name_state.setText("이름 목록: 일시정지 — 이미 등록한 이름은 검색됩니다. '이름 등록 이어하기'로 계속")

    def show_method_state(self, state: dict) -> None:
        """NameService.method_state: 방식과 볼륨별 상태(관리자 권한 사용 여부, 대체 방식의 이유)."""
        method = state.get("method", "auto")
        lines = [f"현재 방식: {NAME_METHODS.get(method, method)}"]
        if method == "walk":
            lines.append("모든 범위를 폴더 순회와 폴더 감시로 맞춥니다.")
        for root, info in sorted(state.get("roots", {}).items()):
            if info["method"] == "usn":
                by = {"mft": "MFT 목록(관리자 도우미)", "walk": "폴더 순회"}.get(info["registered_by"], "이전 등록")
                text = f"{root}: 변경 기록(USN)으로 갱신 · 등록: {by}"
            else:
                text = f"{root}: 폴더 순회" + (f" ({info['detail']})" if info["detail"] else "")
                info = dict(info, detail="")
            if info.get("detail"):
                text += f" · {info['detail']}"
            if info.get("unresolved"):
                # 범위 안의 열 수 없는 폴더에서 온 변경만 (범위 밖 기록은 세어 두기만 하고 여기 보이지 않는다)
                text += f" · 열 수 없는 폴더의 변경 {info['unresolved']}건은 확인하지 못함(그 폴더는 '상태 미확인')"
            lines.append(text)
        lines.append("권한: 앱은 일반 사용자 권한으로 실행 중" + (" · MFT 등록 때만 관리자 도우미 사용" if method == "ntfs" else ""))
        self.method_state.setText("\n".join(lines))

    def names_progress(self, added: int, folder: str) -> None:
        if not self.name_paused:
            self.name_state.setText(f"이름 목록: 등록 중 — 새 이름 {added:,}개 · {folder}")

    def names_finished(self, summary: dict) -> None:
        head = "중지함(다음 '다시 등록'·앱 시작 때 이어서 맞춤)" if summary.get("stopped") else "완료"
        self.name_state.setText(f"이름 목록: {head} — 파일 {summary.get('files', 0):,}개, 폴더 {summary.get('folders', 0):,}개 · "
                                f"{summary.get('seconds', 0):.1f}초"
                                + (f" · 읽지 못한 경로 {summary['trouble']}개(지우지 않음)" if summary.get("trouble") else ""))

    def folders(self) -> list[str]:
        return [self.list.item(i).text() for i in range(self.list.count())]

    def code_folders(self) -> list[str]:
        return [self.code_list.item(i).text() for i in range(self.code_list.count())]

    def add_code_folder(self, path: str | None = None) -> bool:
        """코드 폴더: 검색 폴더와 같은 검사(드라이브 전체·사용자 폴더 전체·시스템 폴더·링크·정션 거부)."""
        path = path or pick_folder(self, "코드 폴더 고르기")
        if not path:
            return False
        path = os.path.normpath(path)
        problem = check_folder(path)
        if problem:
            self.warn_folder(problem)
            return False
        if os.path.normcase(path) in {os.path.normcase(f) for f in self.code_folders()}:
            return False
        self.code_list.addItem(path)
        self.code_changed.emit(self.code_folders())
        return path in self.code_folders()      # 저장하지 못했으면 App이 목록을 되돌렸다

    def remove_code_folder(self) -> None:
        for item in self.code_list.selectedItems():
            self.code_list.takeItem(self.code_list.row(item))
        self.code_changed.emit(self.code_folders())

    def exclusions(self) -> list[str]:
        return [self.excluded_list.item(i).text() for i in range(self.excluded_list.count())]

    def add_exclusion(self, path: str | None = None) -> bool:
        path = path or pick_folder(self, "제외할 폴더 고르기")
        if not path:
            return False
        path = os.path.normpath(path)
        problem = check_folder(path)
        chosen = self.folders() + self.code_folders() + self.name_folders()
        inside = scope.excluded(path, chosen)
        if not inside and not problem:          # 드라이브 문자로 고른 폴더를 \\\\서버\\공유로 들어가 골랐거나 그 반대일 수 있다
            forms = places.Range(chosen).folder_forms
            inside = any(scope.excluded(place, forms) for place in (path, places.look(path)) if place)
        if problem and scope.excluded(path, self.name_folders()):
            problem = check_name_folder(path)   # 드라이브 이름 범위 안의 사용자 폴더 등은 이름 검색에서 뺄 수 있다
        if problem or not inside:
            self.warn_folder(problem or "AI 분석 폴더·코드 폴더·이름 검색 범위로 고른 폴더의 하위 폴더만 제외할 수 있습니다.")
            return False
        if any(os.path.normcase(path) == os.path.normcase(p) for p in self.exclusions()):
            return False
        self.excluded_list.addItem(path)
        self.exclusions_changed.emit(self.exclusions())
        return path in self.exclusions()

    def remove_exclusion(self) -> None:
        for item in self.excluded_list.selectedItems():
            self.excluded_list.takeItem(self.excluded_list.row(item))
        self.exclusions_changed.emit(self.exclusions())

    def add_folder(self, path: str | None = None) -> bool:
        path = path or pick_folder(self, "검색할 폴더 고르기")
        if not path:
            return False
        path = os.path.normpath(path)
        problem = check_folder(path)
        if problem:
            self.warn_folder(problem)
            return False
        if os.path.normcase(path) in {os.path.normcase(f) for f in self.folders()}:
            return False
        self.list.addItem(path)
        self.changed.emit(self.folders())
        return path in self.folders()

    def warn_folder(self, problem: str) -> None:
        QMessageBox.warning(self, "이 폴더는 고를 수 없습니다", problem)

    def remove_folder(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self.changed.emit(self.folders())

    # 받아쓰기도 같은 자리에서 보이고 같은 단추로 멈춘다. 색인이 시작되면 받아쓰기가 물러나므로 둘이 겹치지 않는다.

    def show_speech(self, state: str, text: str, percent: int = 0) -> None:
        """state: running | paused | idle. idle이면 단추를 돌려놓고, 받아쓰기 안내가 남아 있을 때만 text로 바꾼다."""
        if self.indexing:
            return
        shown = self.speech != "idle"
        self.speech = state
        self.paused = state == "paused"
        self.pause_button.setText("이어하기" if self.paused else "일시정지")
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

    def _stop_clicked(self) -> None:
        if self.speech != "idle":
            self.stop_speech.emit()
            return
        self.stop_requested = True
        self.pause_button.setEnabled(False)
        self.stop_button.setEnabled(False)
        self.state.setText("지금 파일이 끝나면 멈춥니다…")
        self.stop_indexing.emit()

    def _pause_clicked(self) -> None:
        if self.speech != "idle":
            (self.resume_speech if self.paused else self.pause_speech).emit()
            return
        self.pause_button.setEnabled(False)
        if self.paused:
            self.resume_indexing.emit()
        else:
            self.state.setText("현재 파일/단계가 끝나면 일시정지합니다…")
            self.pause_indexing.emit()

    def indexing_paused(self, paused: bool) -> None:
        self.paused = paused
        self.pause_button.setText("이어하기" if paused else "일시정지")
        if not self.stop_requested:
            self.pause_button.setEnabled(True)
            self.state.setText("일시정지 중 — 이어하기를 누르면 남은 작업을 계속합니다." if paused else "이어서 색인합니다…")

    def indexing_started(self, auto: bool = False) -> None:
        """auto: 감시가 시작한 자동 갱신. 같은 일시정지·중지 버튼을 쓰고, 그동안 폴더 범위 편집은 막는다."""
        self.stop_requested = False
        self.paused = False
        self.auto = auto
        self._before_auto = "대기 중" if self.speech != "idle" else self.state.text()
        self.indexing, self.speech = True, "idle"
        self.pause_button.setText("일시정지")
        if not auto:
            self.log.clear()
        self.progress.setRange(0, 0)       # 전체 수를 알기 전까지는 움직이는 막대
        self.state.setText("자동 반영: 바뀐 파일을 확인하는 중…" if auto else "색인을 시작합니다…")
        for widget in (self.start_button, self.add_button, self.remove_button, self.exclude_button, self.unexclude_button,
                       self.add_code_button, self.remove_code_button):
            widget.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.pause_button.setEnabled(True)

    def indexing_progress(self, done: int, total: int, path: str, result: str) -> None:
        self.progress.setRange(0, max(total, 1))
        self.progress.setValue(done)
        if self.pause_button.isEnabled() and not self.stop_requested:
            self.state.setText(f"{done}/{total}  {Path(path).name}")
        if result.startswith(("failed", "retry")):
            self.log.appendPlainText(f"문제: {Path(path).name} — {said(result)}")
            if said(result) != result and not usable_ffmpeg():      # 그 사이에 받았으면 이 색인이 끝에서 다시 읽는다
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
        """저장된 내용을 모두 지우는 동안에는 범위를 바꾸거나 색인을 시작할 수 없다."""
        for widget in (self.start_button, self.add_button, self.remove_button, self.exclude_button, self.unexclude_button,
                       self.add_code_button, self.remove_code_button, self.add_name_button, self.remove_name_button):
            widget.setEnabled(not locked)
        self.locked = locked

    def forget(self) -> None:
        """저장된 내용을 모두 지웠다: 지난 작업의 안내에는 파일과 폴더의 이름이 있다."""
        self._notice, self._left, self._noticed = None, [], ""
        self.speech = "idle"           # 남겨 두면 다음에 "받아쓰기를 마쳤습니다"라고 한다
        self.log.clear()
        self.state.setText("대기 중")
        self.name_state.setText("이름 목록: 대기 중")
        self.method_state.setText("현재 방식: 확인 중")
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
            head = "색인을 중지했습니다." + (" 남은 파일은 다음 색인 때 이어집니다." if left or left is None else "")
        else:
            head = f"색인을 마쳤지만 {note}" if note else "색인을 마쳤습니다."
        return (f"{head}  새 파일 {summary['added']}, 바뀐 파일 {summary['changed']}, 지운 파일 {summary['removed']}, 그대로 "
                f"{summary['unchanged']} · 읽음 {summary['done']}, 건너뜀 {summary['skipped']}, 실패 {summary['failed']}"
                + (f" (코드 파일 {summary['code_done']})" if "code_done" in summary else ""))

    def _log_problems(self, summary: dict) -> None:
        for line in summary.get("errors", [])[:50]:
            self.log.appendPlainText(f"실패: {line}")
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
            self.log.appendPlainText(f"열 수 없는 폴더(색인은 그대로 둠): {root}")

    @staticmethod
    def _auto_text(summary: dict, left: list | None) -> str:
        note = left_note(left or [], summary.get("engine_trouble", False))
        if summary.get("stopped"):
            return "자동 반영을 중지했습니다. '색인 시작'을 누르면 놓친 변경까지 확인합니다."
        if summary["added"] or summary["changed"] or summary["removed"] or summary["failed"]:
            text = (f"자동 반영 완료: 새 파일 {summary['added']}, 바뀐 파일 {summary['changed']}, 지운 파일 {summary['removed']}"
                    + (f" · 실패 {summary['failed']}" if summary["failed"] else ""))
        elif summary["done"]:
            text = f"자동 반영 완료: 남아 있던 파일 {summary['done']:,}개를 읽었습니다."
        else:
            return f"자동 반영을 마쳤지만 {note}" if note else "자동 반영을 마쳤습니다."
        return f"{text} · {note}" if note else text

    def show_watch_state(self, text: str) -> None:
        self.watch_state.setText(text)

    def indexing_failed(self, message: str) -> None:
        self._idle()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self._tell(lambda left: message, None)
        self.log.appendPlainText(f"오류: {message}")

    def _idle(self) -> None:
        for widget in (self.start_button, self.add_button, self.remove_button, self.exclude_button, self.unexclude_button,
                       self.add_code_button, self.remove_code_button):
            widget.setEnabled(not self.locked)
        self.stop_button.setEnabled(False)
        self.pause_button.setText("일시정지")
        self.pause_button.setEnabled(False)
        self.paused = False
        self.indexing = False
        self.auto = False


# 설정창 (2026-10-14): 일반·화면은 적용·확인·취소, 검색 범위는 위 FoldersDialog를 그대로(즉시 저장), 색인 현황은 읽기만


GENERAL_DEFAULTS = {"hotkey": hotkey.DEFAULT, "launch_at_login": False, "start_in_tray": False, "transcribe": True,
                    "update_check": "off"}
DISPLAY_DEFAULTS = {"theme": "system", "result_view": "list", "reset_window": False}
FIELD_LABELS = {"hotkey": "검색 창 단축키", "launch_at_login": "Windows 로그인 시 실행", "start_in_tray": "앱 시작 시",
                "transcribe": "말한 내용 받아쓰기", "update_check": "새 버전 알리기",
                "theme": "테마", "result_view": "검색 결과 기본 보기", "reset_window": "검색창 크기·위치"}


def field_text(key: str, value) -> str:
    if key in ("launch_at_login", "transcribe"):
        return "켬" if value else "끔"
    if key == "update_check":
        return "켬" if value == "on" else "끔"
    if key == "start_in_tray":
        return "트레이에서 시작" if value else "검색 창 표시"
    if key == "theme":
        return THEMES.get(value, value)
    if key == "result_view":
        return VIEWS.get(value, value)
    if key == "reset_window":
        return "기본 크기·화면 가운데로 초기화" if value else "저장한 크기·위치 유지"
    return str(value)


def describe_changes(before: dict, after: dict) -> list[str]:
    """기본값 복원 전에 보여 줄 변경 목록(일반·화면 항목만)."""
    return [f"{FIELD_LABELS[k]}: {field_text(k, before.get(k))} → {field_text(k, after[k])}"
            for k in FIELD_LABELS if k in after and before.get(k) != after[k]]


class SettingsDialog(QDialog):
    """apply(values) → 오류 문구 또는 None. 실패하면 App이 이전 설정·단축키·시작 항목을 되돌리고, 여기의 입력은 남겨 고칠 수 있게
    한다. 취소는 적용하지 않은 입력만 버린다(이미 적용한 설정은 되돌리지 않는다)."""

    TABS = ("general", "scope", "display", "status", "parts")

    def __init__(self, folders: QWidget, current, apply, startup: prefs.Startup, parent=None):
        super().__init__(parent)
        self.setWindowTitle("NoseOut 설정")
        self.setWindowIcon(app_icon())
        self.resize(820, 1000)         # '검색 범위'가 스크롤 없이 보이는 높이. 화면이 낮으면 띄울 때 줄인다
        self.current = current          # () → 지금 적용된 Settings
        self.apply = apply
        self.startup = startup
        self.warn = lambda title, text: QMessageBox.warning(self, title, text)
        self.confirm = lambda title, text: QMessageBox.question(self, title, text) == QMessageBox.StandardButton.Yes
        self.refresh_requested = None   # App이 정한다: 색인 현황 다시 세기
        self.erase_requested = None     # App이 정한다: 저장된 내용 모두 지우기
        self.confirm_erase = self._confirm_erase
        self.open_folder = opener.open_folder
        self.base: Path | None = None
        self._loading = False
        self.touched: set[str] = set()  # 연 뒤로 사용자가 손댄 입력 (values의 이름)

        # 일반
        general = Page()
        form = QFormLayout(general)
        self.hotkey_edit = QKeySequenceEdit()
        self.hotkey_edit.setMaximumSequenceLength(1)
        self.hotkey_default = QPushButton("기본값")
        row = QHBoxLayout()
        row.addWidget(self.hotkey_edit, 1)
        row.addWidget(self.hotkey_default)
        form.addRow("검색 창 단축키", row)
        self.hotkey_note = QLabel()
        self.hotkey_note.setWordWrap(True)
        form.addRow("", self.hotkey_note)
        self.launch_box = QCheckBox("Windows에 로그인하면 NoseOut 실행 (현재 사용자 계정만)")
        form.addRow("시작 프로그램", self.launch_box)
        self.launch_note = QLabel()
        self.launch_note.setWordWrap(True)
        form.addRow("", self.launch_note)
        self.start_mode = QComboBox()
        self.start_mode.addItem("검색 창 표시", False)
        self.start_mode.addItem("트레이에서 시작(창 숨김)", True)
        form.addRow("앱 시작 시", self.start_mode)
        self.speech_box = QCheckBox("영상과 녹음에서 말한 내용을 받아써서 찾기")
        form.addRow("받아쓰기", self.speech_box)
        self.speech_note = QLabel()
        self.speech_note.setWordWrap(True)
        self.speech_note.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                                 | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.speech_note.linkActivated.connect(self.show_tab)
        form.addRow("", self.speech_note)
        self.speech_missing = speech.missing        # App이 자기 것으로 바꾼다
        self.update_row = updates.CheckRow()
        form.addRow("새 버전", self.update_row)
        hangul_note = QLabel(hangul.NOTICE)         # 한컴 공개 문서의 조건: 제품의 화면에도 적는다
        hangul_note.setWordWrap(True)
        form.addRow("한글 문서", hangul_note)

        # 화면
        display = Page()
        display_form = QFormLayout(display)
        self.theme_box = QComboBox()
        for key, label in THEMES.items():
            self.theme_box.addItem(label, key)
        display_form.addRow("테마", self.theme_box)
        self.view_box = QComboBox()
        for key, label in VIEWS.items():
            self.view_box.addItem(label, key)
        display_form.addRow("검색 결과 기본 보기", self.view_box)
        self.reset_window_box = QCheckBox("적용할 때 검색창 크기·위치를 기본으로 초기화")
        display_form.addRow("검색창 크기·위치", self.reset_window_box)
        window_note = QLabel("검색 창의 크기와 위치는 미리보기를 닫았을 때와 열었을 때를 따로 저장하고 다음 실행 때 복원합니다. "
                             "모니터 구성이 바뀌어 저장한 자리가 화면 밖이면 보이는 곳으로 옮깁니다.")
        window_note.setWordWrap(True)
        display_form.addRow("", window_note)

        # 색인 현황 (읽기만, 다른 스레드에서 센다)
        status = Page()
        status_layout = QVBoxLayout(status)
        self.stats_state = QLabel("확인 중…")
        self.stats_labels: dict[str, QLabel] = {}
        stats_form = QFormLayout()
        for key, label in (("names", "이름 등록"), ("ai", "내용(AI) 분석"), ("speech", "말한 내용 받아쓰기"), ("code", "코드 색인"), ("updated", "마지막 갱신"),
                           ("storage", "색인 저장 공간")):
            value = QLabel("확인 중…")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.stats_labels[key] = value
            stats_form.addRow(label, value)
        status_layout.addWidget(self.stats_state)
        status_layout.addLayout(stats_form)
        status_layout.addWidget(QLabel("분석 실패 파일 (고르면 이유가 보입니다)"))
        self.failures = QListWidget()
        self.failure_reason = QLabel()
        self.failure_reason.setWordWrap(True)
        self.failure_reason.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        status_layout.addWidget(self.failures, 1)
        status_layout.addWidget(self.failure_reason)
        status_buttons = QHBoxLayout()
        self.refresh_button = QPushButton("새로 고침")
        self.open_settings_button = QPushButton("설정 폴더 열기")
        self.open_logs_button = QPushButton("로그 폴더 열기")
        self.parts_button = QPushButton("영상·녹음 부품 받기…")      # 없어서 분석하지 못한 파일이 있을 때만 보인다
        self.parts_button.hide()
        self.parts_button.clicked.connect(lambda: self.show_tab("parts"))
        status_buttons.addWidget(self.parts_button)
        for button in (self.refresh_button, self.open_settings_button, self.open_logs_button):
            status_buttons.addWidget(button)
        status_buttons.addStretch(1)
        self.erase_button = QPushButton("저장된 내용 모두 지우기…")
        self.erase_button.clicked.connect(lambda: self.erase_requested and self.erase_requested())
        status_buttons.addWidget(self.erase_button)
        status_layout.addLayout(status_buttons)
        self.erase_note = QLabel()       # 지우는 중이거나 지운 결과, 흔적을 정리하지 못하는 까닭
        self.erase_note.setWordWrap(True)
        self.erase_note.hide()
        status_layout.addWidget(self.erase_note)

        self.tabs = QTabWidget()
        self.tabs.addTab(scrolling(general), "일반")
        self.tabs.addTab(folders, "검색 범위")
        self.tabs.addTab(scrolling(display), "화면")
        self.tabs.addTab(scrolling(status), "색인 현황")
        self.parts = PartsPanel()
        self.tabs.addTab(self.parts, "영상·녹음")

        self.defaults_button = QPushButton("기본값 복원…")
        self.defaults_button.setToolTip("일반·화면 설정만 기본값으로 돌립니다. 검색 범위·제외·개별 분석 파일·색인은 그대로입니다.")
        self.ok_button = QPushButton("확인")
        self.cancel_button = QPushButton("취소")
        self.apply_button = QPushButton("적용")
        self.scope_note = QLabel("적용·취소·기본값 복원은 '일반'과 '화면'에만 해당합니다.")
        self.scope_note.setEnabled(False)
        bottom = QHBoxLayout()
        bottom.addWidget(self.defaults_button)
        bottom.addWidget(self.scope_note, 1)
        for button in (self.ok_button, self.cancel_button, self.apply_button):
            bottom.addWidget(button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(bottom)

        self.hotkey_default.clicked.connect(
            lambda: self.hotkey_edit.setKeySequence(QKeySequence(self._qt_sequence(hotkey.DEFAULT))))
        for name, signal in (("hotkey", self.hotkey_edit.keySequenceChanged), ("launch_at_login", self.launch_box.toggled),
                             ("transcribe", self.speech_box.toggled), ("update_check", self.update_row.box.toggled),
                             ("start_in_tray", self.start_mode.currentIndexChanged), ("theme", self.theme_box.currentIndexChanged),
                             ("result_view", self.view_box.currentIndexChanged), ("reset_window", self.reset_window_box.toggled)):
            signal.connect(lambda *_args, name=name: self._edited(name))
        self.ok_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        self.apply_button.clicked.connect(self.apply_now)
        self.defaults_button.clicked.connect(self.restore_defaults)
        self.refresh_button.clicked.connect(lambda: self.refresh_requested and self.refresh_requested())
        self.open_settings_button.clicked.connect(lambda: self.base and self.open_folder(str(self.base)))
        self.open_logs_button.clicked.connect(lambda: self.base and self.open_folder(str(self.base)))
        self.failures.currentRowChanged.connect(self._failure_selected)
        self.tabs.currentChanged.connect(self._tab_changed)
        self._failure_rows: list[tuple[str, str]] = []
        self.load(self.current())

    def showEvent(self, event) -> None:
        super().showEvent(event)
        fit_to_screen(self)

    # 일반·화면: 입력 ↔ 값

    @staticmethod
    def _qt_sequence(text: str) -> str:
        return "+".join("Meta" if p.strip().lower() == "win" else p.strip() for p in text.split("+"))

    def _fill(self, values: dict) -> None:
        self.hotkey_edit.setKeySequence(QKeySequence(self._qt_sequence(values["hotkey"])))
        self.launch_box.setChecked(values["launch_at_login"])
        self.start_mode.setCurrentIndex(1 if values["start_in_tray"] else 0)
        self.speech_box.setChecked(values["transcribe"])
        self.update_row.box.setChecked(values["update_check"] == "on")
        self.theme_box.setCurrentIndex(max(0, self.theme_box.findData(values["theme"])))
        self.view_box.setCurrentIndex(max(0, self.view_box.findData(values["result_view"])))
        self.reset_window_box.setChecked(values["reset_window"])

    def load(self, settings: Settings, keep_touched: bool = False) -> None:
        """적용된 설정으로 입력을 되돌린다(열 때, 취소, 적용 성공 뒤). keep_touched: 사용자가 손댄 입력은 남긴다(설정을 되살렸을 때)."""
        if not keep_touched:
            self.touched.clear()
        now = self.values()
        self._loading = True
        self.update_row.load(settings.update_check)      # 체크의 뜻은 적용된 상태를 알아야 정해진다(CheckRow.value)
        self._fill({**{name: getattr(settings, name) for name in now if name != "reset_window"}, "reset_window": False,
                    **{name: now[name] for name in self.touched}})
        self._loading = False
        self._show_startup_state(settings)
        self._show_speech_state()
        self._edited()

    def values(self) -> dict:
        sequence = self.hotkey_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        return {"hotkey": prefs.hotkey_from_sequence(sequence), "launch_at_login": self.launch_box.isChecked(),
                "start_in_tray": bool(self.start_mode.currentData()), "transcribe": self.speech_box.isChecked(),
                "update_check": self.update_row.value(), "theme": self.theme_box.currentData(),
                "result_view": self.view_box.currentData(), "reset_window": self.reset_window_box.isChecked()}

    def applied_values(self) -> dict:
        settings = self.current()
        return {"hotkey": prefs.normalize_hotkey(settings.hotkey), "launch_at_login": settings.launch_at_login,
                "start_in_tray": settings.start_in_tray, "transcribe": settings.transcribe,
                "update_check": settings.update_check, "theme": settings.theme, "result_view": settings.result_view,
                "reset_window": False}

    def pending(self) -> bool:
        return self.values() != self.applied_values()

    def _edited(self, name: str = "") -> None:
        if self._loading:
            return
        if name:
            self.touched.add(name)
        problem = prefs.hotkey_problem(self.values()["hotkey"])
        self.hotkey_note.setText(problem or "Ctrl·Alt·Win 중 하나 이상과 글자·숫자·F1~F12·Space 등을 함께 누르세요. "
                                 "다른 프로그램이 쓰는 조합이면 적용할 때 알려 주고 기존 단축키를 유지합니다.")
        self.apply_button.setEnabled(self.pending())

    def _show_speech_state(self) -> None:
        missing = self.speech_missing()
        note = ("모두 이 PC 안에서 합니다. 다른 분석이 끝난 뒤 천천히 받아쓰고, 자동으로 받아써서 틀린 곳이 있을 수 있습니다. "
                "끄면 새로 받아쓰지 않으며, 이미 받아쓴 문장은 계속 찾을 수 있습니다.")
        if missing:
            note = f"아직 없는 것이 있어 받아쓰지 않습니다: {', '.join(missing)}. " \
                   f"<a href='parts' style='color: {look.current().ink}'>영상·녹음에서 받기</a>"
        self.speech_note.setText(note)
        self.speech_note.setFocusPolicy(Qt.FocusPolicy.StrongFocus if missing else Qt.FocusPolicy.NoFocus)

    def _show_startup_state(self, settings: Settings) -> None:
        state = self.startup.state()
        if not self.startup.supported:
            note = "소스(python)로 실행 중이라 지원하지 않습니다. NoseOut.exe로 실행했을 때만 켤 수 있습니다."
            if settings.launch_at_login:
                note += " (끄기는 할 수 있습니다)"
            self.launch_box.setEnabled(settings.launch_at_login)
        else:
            note = "켜면 현재 EXE 위치로 사용자 계정의 시작 항목에 등록하고, 끄면 이 앱이 만든 항목만 지웁니다."
            self.launch_box.setEnabled(True)
        if state == "other":
            note += " 시작 항목에 이 앱이 만들지 않은 같은 이름의 항목이 있어 바꾸지 않습니다."
        elif settings.launch_at_login and state == "off":
            note += " 지금 시작 항목이 없습니다(직접 지움 등). 껐다가 다시 켜면 등록합니다."
        elif settings.launch_at_login and state == "moved":
            note += " 등록된 경로가 지금 EXE와 다릅니다."
        if settings.launch_at_login and self.startup.disabled_by_windows():
            note += " Windows 설정의 '시작 앱'에서 꺼져 있어 로그인 때 실행되지 않습니다."
        self.launch_note.setText(note)

    def apply_now(self) -> bool:
        if not self.pending():
            return True
        error = self.apply(self.values())
        if error:
            self.warn("설정을 적용하지 못했습니다", error)
            self.hotkey_note.setText(error)
            return False
        self.load(self.current())
        return True

    def accept(self) -> None:
        if self.apply_now():
            super().accept()

    def reject(self) -> None:
        self.load(self.current())     # 적용하지 않은 입력만 버린다
        super().reject()

    def restore_defaults(self) -> bool:
        """일반·화면 설정만. 바뀔 내용을 보여 주고 동의하면 입력에 채운다(적용·확인을 눌러야 반영)."""
        before = self.values()
        settings = self.current()
        after = dict(GENERAL_DEFAULTS, **DISPLAY_DEFAULTS)
        after["reset_window"] = bool(settings.window_small or settings.window_large)
        if before["update_check"] == "ask":
            after["update_check"] = "ask"        # 아직 묻지 않은 것도 꺼진 것이다
        changes = describe_changes(before, after)
        if not changes:
            self.warn("기본값 복원", "일반·화면 설정이 이미 기본값입니다.")
            return False
        text = ("다음 항목을 기본값으로 바꿉니다:\n\n" + "\n".join(f"• {line}" for line in changes)
                + "\n\n검색 범위·제외 규칙·개별 분석 파일·색인은 바꾸지 않습니다. '적용' 또는 '확인'을 눌러야 반영됩니다.")
        if not self.confirm("기본값 복원", text):
            return False
        self._fill(after)
        return True

    # 색인 현황

    def _tab_changed(self, index: int) -> None:
        if self.TABS[index] == "status" and self.refresh_requested:
            self.refresh_requested()

    def show_tab(self, name: str) -> None:
        self.tabs.setCurrentIndex(self.TABS.index(name))

    def _confirm_erase(self, old: bool) -> tuple[bool, bool]:
        """(지울까, 옛 이름의 색인도 지울까). Enter를 눌러 지나치면 지우지 않는다."""
        box = QMessageBox(QMessageBox.Icon.Warning, "저장된 내용 모두 지우기",
                          "NoseOut이 저장한 내용을 모두 지울까요?", parent=self)
        box.setInformativeText("색인, 파일 이름 목록, 받아쓴 글, 기록을 지우고 고른 폴더도 모두 뺍니다. 내 파일은 지우지 않습니다.\n"
                               "단축키 같은 설정과 내려받은 부품은 남습니다. 다시 찾으려면 폴더를 고르고 처음부터 색인해야 합니다.")
        yes = box.addButton("모두 지우기", QMessageBox.ButtonRole.DestructiveRole)
        no = box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(no)
        box.setEscapeButton(no)
        also = QCheckBox(f"{erase.OLD_NAME}도 지우기")
        if old:
            box.setCheckBox(also)
        box.exec()
        return box.clickedButton() is yes, old and also.isChecked()

    def show_erasing(self, text: str, busy: bool = False) -> None:
        self.erase_note.setText(text)
        self.erase_note.setVisible(bool(text))
        self.erase_button.setEnabled(not busy)

    def forget(self) -> None:
        """저장된 내용을 모두 지우는 중: 지난 현황에는 파일의 이름이 있다."""
        for label in self.stats_labels.values():
            label.setText("지우는 중")
        self._failure_rows = []
        self.failures.clear()
        self.failure_reason.setText("")

    def stats_pending(self) -> None:
        self.stats_state.setText("확인 중… (색인을 읽기만 합니다)")

    def show_stats(self, data: dict, jobs: dict) -> None:
        """data: stats.collect 결과(아직 없으면 빈 dict), jobs: App._job_texts (이름 등록·분석 작업 상태)."""
        if not data:
            self.stats_state.setText("확인 중…")
            return
        names, ai, code = data.get("names", {}), data.get("ai", {}), data.get("code", {})
        self.stats_state.setText(f"{time.strftime('%H:%M:%S')} 기준 · 세는 데 {data.get('seconds', 0):.2f}초")
        if names.get("error"):
            text = f"읽지 못함: {names['error']}"
        elif names.get("busy"):
            text = "확인 중 (만드는 중)"
        elif not names.get("exists"):
            text = "아직 없음"
        else:
            text = f"파일 {names['files']:,}개 · 폴더 {names['folders']:,}개" + (
                f" · 읽지 못한 경로 {names['trouble']:,}개" if names.get("trouble") else "")
        self.stats_labels["names"].setText(f"{text}\n상태: {jobs.get('names', '대기')}")
        if ai.get("error"):
            text = f"읽지 못함: {ai['error']}"
        elif ai.get("busy"):
            text = "확인 중 (만드는 중)"
        elif not ai.get("exists"):
            text = "아직 없음"
        else:
            text = (f"완료 {ai['done']:,} · 일부만 읽음 {ai['partial']:,} · 대기 {ai['pending']:,} · "
                    f"실패 {ai['failed']:,} · 건너뜀 {ai['skipped']:,}")
        self.stats_labels["ai"].setText(f"{text}\n상태: {jobs.get('ai', '대기')} · 검색 가능 {jobs.get('searchable', '확인 중')}"
                                        f" · 남은 분석 {jobs.get('remaining', '확인 중')}")
        counts = ai.get("speech") or {"done": 0, "waiting": 0, "failed": 0}
        text = f"완료 {counts['done']:,} · 대기 {counts['waiting']:,}" + (
            f" · 받아쓰지 못함 {counts['failed']:,}" if counts["failed"] else "")
        self.stats_labels["speech"].setText(f"{text}\n상태: {jobs.get('speech', '대기')}")
        if code.get("error"):
            self.stats_labels["code"].setText(f"읽지 못함: {code['error']}")
        else:
            self.stats_labels["code"].setText(f"파일 {code.get('done', 0):,}개" if code.get("exists") else "아직 없음")
        self.stats_labels["updated"].setText(
            f"이름 목록 {stats.time_text(names.get('checked_at'))} · 내용 분석 {stats.time_text(ai.get('last'))} · "
            f"코드 {stats.time_text(code.get('last'))}")
        storage = data.get("storage", {})
        self.stats_labels["storage"].setText(
            f"합계 {stats.size_text(storage.get('total', 0))} (내용 {stats.size_text(storage.get('index', 0))}, 코드 "
            f"{stats.size_text(storage.get('code', 0))}, 이름 {stats.size_text(storage.get('names', 0))}, 로그 "
            f"{stats.size_text(storage.get('logs', 0))})")
        self._failure_rows = list(ai.get("failures", []))
        self.failures.clear()
        for path, _reason in self._failure_rows:
            item = QListWidgetItem(Path(path).name)
            item.setToolTip(path)
            self.failures.addItem(item)
        self.failure_reason.setText("" if self._failure_rows else "실패한 파일이 없습니다.")
        self.parts_button.setVisible(any(said(reason) != reason for _, reason in self._failure_rows)
                                     or bool(counts["waiting"] and self.current().transcribe and self.speech_missing()))

    def _failure_selected(self, row: int) -> None:
        if 0 <= row < len(self._failure_rows):
            path, reason = self._failure_rows[row]
            self.failure_reason.setText(f"{path}\n이유: {said(reason) or '기록 없음'}")


# 앱


class App(QObject):
    """트레이, 단축키, 두 서비스 스레드를 묶는다. 종료할 때 진행 중인 색인과 엔진을 정리한다."""

    run_index = Signal(list)
    search_reload = Signal()
    search_request = Signal(int, str, object, object)
    search_scope = Signal(list, list)
    capture_request = Signal(int, object, object)
    run_changes = Signal(list, list, list)
    release_engine = Signal()
    search_code_scope = Signal(list)
    search_refresh = Signal()                    # AI 색인 중 끝낸 파일을 의미 검색에 반영
    name_scan = Signal(list, list, list, list)   # 이름 목록: 검색 폴더·제외·코드 폴더·이름 범위 전체 맞추기
    search_extra = Signal(list)                  # '내용 분석'으로 고른 파일 (검색 범위)
    run_files = Signal(list)                     # 그 파일만 분석
    name_apply = Signal(list, list)              # 이름 목록: 감시가 알려 준 변경만
    name_request = Signal(int, str, object, object)
    name_scope = Signal(list, list)
    stats_request = Signal(object)               # 색인 현황 세기 (StatsService 스레드)
    name_scan_with = Signal(list, list, list, list, object)   # 이름 목록 맞추기 + 방식·UAC 허용·다시 등록
    name_poll = Signal()                         # USN 변경 기록 읽기 (ntfs.py)
    tidy_index = Signal()                        # 앱이 갑자기 꺼져 남은 임시 폴더 지우기
    run_transcripts = Signal(list, list)         # 말한 내용 받아쓰기: 검색 폴더, 제외
    erase_request = Signal(bool)                 # 범위 밖의 파일과 지운 것의 흔적을 색인에서 지우기: 앱을 막 켰는가
    erase_all_request = Signal(object)           # 저장된 내용 모두 지우기: 설정 폴더
    let_go = Signal()                            # 다른 스레드의 색인 연결 닫기

    speech_missing = staticmethod(speech.missing)     # 받아쓰기에 없는 부품. 테스트가 바꾼다

    def __init__(self, qt_app: QApplication, base: Path, search_config=None, index_factory=None,
                 register_hotkey: bool = True, setup: bool = True, hotkey_backend=None, startup=None,
                 name_backend: dict | None = None, speech_factory=None, capture_factory=None, erasing: erase.Outcome | None = None):
        """hotkey_backend: (RegisterHotKey, UnregisterHotKey) 대체(테스트). startup: prefs.Startup(테스트는 MemoryRun).
        `erasing`: 지난번에 모두 지우다가 꺼졌고 아직 남은 것이 있다. 앱은 켜되, 다 지울 때까지 새로 저장하지 않는다."""
        super().__init__()
        self.qt = qt_app
        self.base = base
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
        # 검색 범위 화면은 설정창의 '검색 범위' 탭에 들어간다(따로 뜨던 '검색 폴더' 창과 같은 화면, 같은 저장).
        self.folders = FoldersDialog(self.settings.folders, exclusions=self.settings.exclusions,
                                     watch=self.settings.watch, code_folders=self.settings.code_folders,
                                     code_editor=self.settings.code_editor, name_folders=self.settings.name_folders,
                                     extra_files=self.settings.extra_files, name_method=self.settings.name_method)
        self.preferences = SettingsDialog(self.folders, lambda: self.settings, self.apply_preferences, self.startup,
                                          self.window)
        self.preferences.base = base
        self.preferences.speech_missing = lambda: self.speech_missing()
        self.preferences.load(self.settings)
        self.preferences.refresh_requested = self.refresh_stats
        self.preferences.erase_requested = self.erase_everything
        self.folders.name_folders_changed.connect(self._save_name_folders)
        self.folders.extra_changed.connect(self._save_extra)
        self.setup = SetupDialog(setup_candidates(), os.environ.get("SystemDrive", "C:") + "\\", self.window) \
            if first_run and setup else None
        if self.setup is not None:
            self.setup.accepted.connect(self._setup_accepted)
            self.setup.rejected.connect(lambda: self._persist())   # 다시 묻지 않는다
        self.updates = updates.Updates(lambda: self.settings, self._save_updates, lambda: self._read_updates() is not None,
                                       newcomer=self._newcomer(self.settings))
        self.window.update_line.attach(self.updates)
        self.preferences.update_row.attach(self.updates)
        self.window.analyzable = self._analyzable
        self.window.analyze.connect(self.analyze_file)
        self.window.code_editor = self.settings.code_editor
        self.folders.code_changed.connect(self._save_code_folders)
        self.folders.editor_changed.connect(self._save_editor)
        self.window.open_folders.connect(self.show_folders)
        self.window.open_settings.connect(self.show_settings)
        self.window.open_parts.connect(lambda: self.show_settings("parts"))
        self.folders.open_parts.connect(lambda: self.show_settings("parts"))
        self.preferences.parts.ready.connect(self._part_ready)
        # 작업 상태: 이름 등록과 내용(AI) 분석을 따로 (검색 창 작업 줄, 설정 > 색인 현황, 결과 없음 안내)
        self.name_job = {"state": "idle", "added": 0}
        self.ai_job = {"state": "idle", "done": 0, "total": 0, "planned": False}
        self.last_stats: dict = {}
        self.left_files: list | None = None      # 다 읽지 못하고 남은 파일(retries.Left). 안내에 나오는 수는 모두 이것이다. 아직 모르면 None
        # 받아쓰기: idle(할 일 없음) | running | paused | stopped(다음 색인 시작·앱 시작까지) | failed(위와 같음)
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.speech_active = False             # 색인 스레드에서 받아쓰는 중이거나 큐에 넣었다
        self._parts_came = False               # 받아쓰기를 시작한 뒤에 부품을 받았다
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
        self.search.failed.connect(self.window.show_error)
        self.search.ready.connect(self.window.engine_is_ready)
        self.search_reload.connect(self.search.reload)
        self.search_request.connect(self.search.search)     # 다른 스레드라 큐로 전달된다
        self.search_scope.connect(self.search.set_scope)
        self.search_code_scope.connect(self.search.set_code_scope)
        self.search_refresh.connect(self.search.refresh)
        self.search_extra.connect(self.search.set_extra)
        self.search.extra_files = {os.path.normcase(os.path.abspath(f)) for f in self.settings.extra_files}
        self.search.refreshed.connect(self._search_refreshed)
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
        self.names.progress.connect(self.folders.names_progress)
        self.names.finished.connect(self.folders.names_finished)
        self.names.paused_changed.connect(self.folders.names_paused)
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
        self._names_timer = QTimer(self)   # 등록 중 커밋마다 다시 찾지 않고 0.3초에 한 번
        self._names_timer.setSingleShot(True)
        self._names_timer.setInterval(300)
        self._names_timer.timeout.connect(self.window.refresh_names)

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
        self.indexing.progress.connect(self.folders.indexing_progress)
        self.indexing.progress.connect(self._index_progress)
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
        self.indexing.heard.connect(self._speech_progress)
        self.indexing.transcribed.connect(self._speech_ended)
        self.folders.pause_speech.connect(self._pause_speech)
        self.folders.resume_speech.connect(self._resume_speech)
        self.folders.stop_speech.connect(self._stop_speech)
        self._speech_refresh = QTimer(self)     # 받아쓴 문장을 검색에 반영하는 간격
        self._speech_refresh.setSingleShot(True)
        self._speech_refresh.setInterval(SPEECH_REFRESH_MS)
        self._speech_refresh.timeout.connect(self.search_refresh)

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

        # 색인 현황: 다른 스레드에서 읽기만 한다. 세는 중에 다시 요청되면 끝난 뒤 한 번 더 센다.
        self.stats_thread = QThread()
        self.stats_service = StatsService()
        self.stats_service.moveToThread(self.stats_thread)
        self.stats_request.connect(self.stats_service.collect)
        self.stats_service.ready.connect(self._stats_ready)
        self._stats_busy = False
        self._stats_again = False
        self._stats_timer = QTimer(self)
        self._stats_timer.setSingleShot(True)
        self._stats_timer.setInterval(STATS_MS)
        self._stats_timer.timeout.connect(self.refresh_stats)

        # 트레이
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("NoseOut 검색")
        menu = QMenu()
        self.action_open = QAction("검색 창 열기", menu)
        self.action_folders = QAction("검색 폴더…", menu)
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
        self.tray_menu = menu
        self.tray.setContextMenu(menu)
        # Windows 11의 숨김 트레이에 접근하기 어려울 때도 같은 메뉴로 종료할 수 있다.
        self.window.menu_button.setMenu(menu)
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
            shown = [self.window.notice.text()] if self.hotkey_live and not self.hotkey.registered else []
            self.window.notice.setText("\n".join([settings_notice, *shown]))
            self.window.notice.show()
            self.folders.log.appendPlainText(settings_notice)
        self.quitting = False
        self.qt.aboutToQuit.connect(self.quit)

    def _settings_notice(self, problem: SettingsUnreadable) -> str:
        """켤 때 읽지 못한 설정 파일을 알리는 글. 깨진 내용은 바로 사본을 남긴다."""
        head = f"설정 파일을 읽지 못해 기본 설정으로 시작했습니다({problem})."
        self.settings_lost = "locked" if problem.data is None else "damaged"
        if problem.data is None:
            return (f"{head} 원래 파일은 그대로 두었습니다. 다른 프로그램이 쓰는 중일 수 있으니 NoseOut을 끄고 다시 켜 보세요. "
                    "끄지 않아도 파일이 열린 뒤 설정을 바꾸면 원래 설정을 되살립니다. 그때까지 직접 바꾼 것은 그대로 두고 함께 "
                    "저장합니다.")
        try:
            kept = prefs.keep_copy(self.settings_path, problem.data)
        except OSError as error:
            log.warning("damaged settings could not be copied: %s", logs.describe(error))
            return (f"{head} 원래 파일은 그대로 두었습니다. 사본을 남길 수 없어({error.strerror or error}) 그때까지는 설정을 바꿔도 "
                    "저장하지 않습니다.")
        log.info("damaged settings kept as %s", kept.name)
        return (f"{head} 원래 파일은 설정 폴더에 {kept.name} 파일로 보관했습니다. 색인은 그대로 있으니 검색 폴더와 제외 폴더를 "
                "다시 고르면 이어서 쓸 수 있습니다.")

    def _regain_settings(self, **now) -> bool:
        """켤 때 읽지 못한 설정 파일이 이제 읽히면 그것을 지금 설정으로 삼는다. 읽지 못한 사이 사용자가 바꾼 것(_unsaved, 설정 창에서 손댄
        입력, 옮긴 창)과 지금 바꾸는 것(`now`)이 저장돼 있던 것보다 우선이고, 바꾸지 않은 것은 저장돼 있던 값이다."""
        if not self.settings_lost or not self.settings_path.exists():
            return False
        try:
            saved = Settings.read(self.settings_path)
        except SettingsUnreadable as problem:
            self.settings_lost = "locked" if problem.data is None else "damaged"
            return False
        log.info("settings became readable")
        before, self.settings = self.settings, replace(saved, **{**self._unsaved, **now})
        # 부른 쪽이 곧 저장한다. 그것이 안 되면 새 버전 알림이 저장할 때 자기 것은 함께 쓴다
        self.settings_lost, self._unsaved = "", {k: v for k, v in self._unsaved.items() if k in updates.FIELDS}
        self.window.notice.hide()
        self.window.code_editor = self.settings.code_editor
        if self.window.view_mode.currentData() == before.result_view:
            self.window.set_view(saved.result_view)
        self.window.restore_geometry({"small": saved.window_small, "large": saved.window_large})
        apply_theme(self.qt, saved.theme)
        self.folders.show_scope(self.settings)
        self.preferences.load(self.settings, keep_touched=True)
        if self.hotkey_live and not self.hotkey.change(saved.hotkey):
            self._hotkey_notice()
        elif not self.hotkey_live:
            self.hotkey.text = saved.hotkey
        self._extra_changed()
        self._scope_changed()
        if self.settings.watch != before.watch:
            self.watch.set_enabled(self.settings.watch)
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
        """새 버전 알림의 칸만 저장한다: 쓰기 직전에 파일을 다시 읽어 나머지 칸은 그대로 둔다. 저장하지 못하면 False이고 지금 설정도 바꾸지
        않는다. keep: 이미 일어난 일(확인한 때, 처음 쓴 날)이라 지금 설정에 남겨 두었다가 다음에 저장할 때 함께 쓴다. 첫 설정을 마치지 않았거나
        설정을 읽지 못했으면 쓰지 않는다: 첫 설정 창이 다시 나오지 않거나, 다시 켜면 읽힐 수 있는 설정을 덮어쓴다."""
        with erase.SETTINGS:
            return self._write_updates(keep, values)

    def _write_updates(self, keep: bool, values: dict) -> bool:
        data = self._read_updates()
        saved = data is not None
        if saved:
            if self.erasing:         # 모두 지우는 중이다: 다시 읽은 폴더를 되살리지 않는다
                data = {**data, **{key: [] for key in erase.SCOPE}}
            waiting = {k: v for k, v in self._unsaved.items() if k in updates.FIELDS}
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
        self.window.notice.setText(f"{self.hotkey.error} 트레이 아이콘을 눌러 검색 창을 열 수 있습니다. "
                                   f"단축키는 설정 > 일반에서 바꿀 수 있습니다.")
        self.window.notice.show()

    def start(self) -> None:
        if self._still is not None:          # 스레드보다 먼저: 아직 지우지 못한 색인을 열지 않는다
            self.settings = replace(self.settings, **{key: [] for key in erase.SCOPE})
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
        self.capture_thread.start()
        self.index_thread.start()
        if self._still is None:
            self.tidy_index.emit()   # 색인 작업보다 먼저 큐에 들어간다
            self._narrow()
            self.erase_request.emit(True)
        else:
            self._all_erased(self._still)
        self.updates.start(note_day=not self.settings_lost)
        self.watch.start()
        self.watch.reconcile()   # 앱이 꺼져 있던 동안 놓친 변경 확인 (이미 색인한 폴더만)
        if len(self.watch.batcher):
            # 놓친 변경 확인이 곧 시작되고, 끝나면 받아쓰기를 부른다. 지금 시작하면 엔진을 켜자마자 물러났다가 다시 켠다.
            QTimer.singleShot(SPEECH_WAIT_MS, self._start_speech)      # 그 확인이 시작되지 않았을 때를 위해
        else:
            self._start_speech()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
            hint = f"{self.settings.hotkey} 또는 트레이 아이콘으로 검색 창을 엽니다." if self.hotkey.registered \
                else "트레이 아이콘으로 검색 창을 엽니다."
            self.tray.showMessage("NoseOut이 실행 중입니다", hint, app_icon(), 4000)
        # 트레이에서 시작: 트레이를 쓸 수 없거나 첫 설정이면 창을 연다(창도 트레이도 없는 상태를 만들지 않는다)
        if not (self.settings.start_in_tray and QSystemTrayIcon.isSystemTrayAvailable()) or self.setup is not None:
            self.window.summon()
            QTimer.singleShot(0, self.window.summon)  # 이벤트 루프가 시작된 뒤에도 전경 표시를 요청한다
        self.refresh_stats()
        if self.setup is not None:
            QTimer.singleShot(0, self.setup.show)  # 첫 실행: 폴더를 한 번에 고른다(모달 아님: 검색 창도 쓸 수 있다)

    def _setup_accepted(self) -> None:
        folders = self.setup.chosen()
        names = {"name_folders": [self.setup.drive]} if self.setup.drive_box.isChecked() else {}
        saved = self._change_scope(folders=folders, **names)
        if saved and folders and self.setup.start_box.isChecked():
            self.start_indexing(folders)

    def _query(self, request: int, text: str) -> None:
        if self.erasing:
            return
        self.search.latest = request            # 서비스가 큐에 쌓인 오래된 요청을 건너뛰게
        self.search_request.emit(request, text, self.window.kind_filter.currentData(), self.window.when.reading)

    def _capture_query(self, request: int, source) -> None:
        if self.erasing:
            return
        self.capture_request.emit(request, source, self.window.kind_filter.currentData())

    def _superseded(self, request: int) -> None:
        self.captures.latest = request

    def _named(self) -> list[str]:
        """이름 목록의 범위: 검색 폴더, 코드 폴더(코드 프로젝트의 안전한 이름), 이름 검색 범위(드라이브 전체 등)."""
        return self._watched() + list(self.settings.name_folders)

    def _scan_names(self, force: bool = False, prompt: bool = False, method: str | None = None) -> None:
        """prompt: 이번 등록에 관리자 권한(UAC)을 요청해도 되는가. 사용자가 '빠른 NTFS'를 고르거나 '다시 등록'을 눌렀을 때만 참이다
        (앱 시작·자동 실행·범위 변경 때는 요청하지 않는다). method: 이번만 다른 방식(폴더 순회로 전체 확인).
        설정을 읽지 못해 범위가 빈 동안에는 맞추지 않는다: 맞추면 등록해 둔 이름이 모두 지워진다."""
        if self.erasing:
            return
        if self.settings_lost:
            changed = bool(self._unsaved)
            if not self._regain_settings():
                how = "검색 폴더를 다시 고르면 맞춥니다." if self.settings_lost == "damaged" else "설정 파일이 열린 뒤 다시 누르세요."
                self.folders.name_state.setText(f"이름 목록: 설정을 읽지 못해 맞추지 않았습니다(등록해 둔 이름은 그대로). {how}")
                return
            if changed:
                self._persist()    # 읽지 못한 사이 바꾼 것을 되살린 설정과 함께 남긴다
        self.name_job = {"state": "checking", "added": 0}
        self._update_jobs()
        options = {"method": method or self.settings.name_method, "prompt": prompt, "force": force}
        self.name_scan_with.emit(list(self.settings.folders), list(self.settings.exclusions),
                                 list(self.settings.code_folders), list(self.settings.name_folders), options)

    def _save_name_folders(self, folders: list) -> None:
        self._change_scope(name_folders=list(folders))

    # 지운 것의 흔적 (erase.py)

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
        self._regain_settings()
        try:
            erase.begin(self.base, with_old)
        except OSError as error:
            log.warning("erasing could not begin: %s", logs.describe(error))
            self.preferences.warn("지우지 못했습니다", f"설정 폴더에 쓸 수 없어 아무것도 지우지 않았습니다({error.strerror or '알 수 없는 오류'}).")
            return
        empty = replace(self.settings, **{key: [] for key in erase.SCOPE})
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
        self.erase_all_request.emit(self.base)

    def _seal(self, asked: dict) -> None:
        """다 지울 때까지 새로 저장하지 않는다: 하던 일을 모두 멈추고 색인을 놓는다."""
        self.erasing = asked
        self.preferences.show_erasing("저장된 내용을 지우는 중입니다…", busy=True)
        for timer in (self._erase_timer, self._refresh_timer, self._speech_refresh, self._stats_timer, self._names_timer, self._poll_timer):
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
        self.index_active = self.speech_active = False
        self.name_job, self.ai_job = {"state": "idle", "added": 0}, {"state": "idle", "done": 0, "total": 0, "planned": False}
        self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self.last_stats, self.left_files = {}, None
        self.folders.show_scope(self.settings)
        self.folders.forget()
        self.folders.lock(True)
        self.window.set_jobs("", False)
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

    def _all_erased(self, outcome: erase.Outcome) -> None:
        if self.quitting or not self.erasing:
            return
        if outcome.left:         # 지울 때까지 색인을 새로 만들지 않는다
            self._show_left(outcome.left)
            QTimer.singleShot(ERASE_AGAIN_MS, lambda: not self.quitting and self.erase_all_request.emit(self.base))
            return
        asked, self.erasing = self.erasing, None
        self.indexing.prepare()                 # 멈추라고 한 것을 푼다
        log.info("everything stored was erased" if outcome.whole else "the indexes were erased; something else is still left")
        kept = f"{erase.OLD_NAME}은 지우지 않아 그대로 남아 있습니다." if asked["had_old"] and not asked["old"] else ""
        self.indexing.sealed = self.search.sealed = self.names.sealed = False
        self.index_active = self.speech_active = False
        self._stats_busy = self._stats_again = False
        self.folders.forget()
        self.folders.lock(False)
        self._poll_timer.start()
        self.window.notice.hide()
        self.search_reload.emit()
        self.refresh_stats()
        self._update_jobs()
        self.preferences._show_speech_state()
        head = "저장된 내용을 모두 지웠습니다." if outcome.whole else "색인과 파일 이름 목록은 지웠습니다."
        self.preferences.show_erasing(" ".join(text for text in (head, *outcome.notes, kept) if text))

    def _show_left(self, left: list) -> None:
        """아직 지우지 못한 것과 까닭, 사용자가 할 일."""
        text = f"저장된 내용을 아직 다 지우지 못했습니다. {erase.said(left)} 그동안 계속 다시 지우고, 다 지우면 다시 색인할 수 있습니다."
        self.preferences.show_erasing(text, busy=True)
        self.window.notice.setText(text)
        self.window.notice.show()

    def _ai_scope(self, path: str) -> bool:
        return scope.allows(path, self.settings.folders + self.settings.code_folders, self.settings.exclusions) or self.watch.ai_allows(path) or \
            os.path.normcase(os.path.abspath(path)) in {os.path.normcase(f) for f in self.settings.extra_files}

    def _analyzable(self, hit) -> bool:
        """'내용 분석' 버튼: 이름 결과이고, 분석 범위 밖이며, 분석할 수 있는 종류의 파일."""
        return getattr(hit, "source", "") == "name" and not getattr(hit, "is_dir", False) \
            and getattr(hit, "status", None) is None and rules.classify(Path(hit.path).name)[0] == "index" \
            and not self._ai_scope(hit.path)

    def analyze_file(self, path: str) -> None:
        """이름 결과의 그 파일만 내용 분석에 추가한다. 부모 폴더는 승인하지 않는다(검색 폴더 목록은 그대로)."""
        problem = "저장된 내용을 지우는 중입니다." if self.erasing else check_file(path)
        if problem:
            self.window.status.setText(f"내용 분석에 추가하지 않았습니다: {problem}")
            return
        path = os.path.normpath(os.path.abspath(path))
        if os.path.normcase(path) not in {os.path.normcase(f) for f in self.settings.extra_files}:
            if not self._change_settings(extra_files=[*self.settings.extra_files, path]):
                self.window.status.setText("설정을 저장하지 못해 내용 분석에 추가하지 않았습니다.")
                return
        self._extra_changed()
        waiting = self.index_active
        self._queued_files.append(path)
        self._run_queued_files()
        when = "지금 하는 색인이 끝나면 분석합니다." if waiting else "분석이 끝나면 내용 결과에 나옵니다."
        self.window.status.setText(f"내용 분석에 추가했습니다: {Path(path).name} — {when}")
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
        self.ai_job = {"state": "running", "done": 0, "total": 0, "planned": False}
        self._update_jobs()
        self.folders.indexing_started(auto=auto)
        self.indexing.prepare()
        self._tell_indexing(folders)

    def _tell_indexing(self, folders: list | None = None) -> None:
        self.indexing.set_scope([*self.settings.folders, *(folders or [])], self.settings.exclusions, self.settings.code_folders,
                                self.settings.extra_files)

    def _save_extra(self, files: list) -> None:
        if not self._change_settings(extra_files=list(files)):
            return
        self._extra_changed()
        self.window.invalidate_results()
        self.window._send()

    def _extra_changed(self) -> None:
        self.indexing.yield_transcripts()
        self._tell_indexing()
        self._narrow()
        self._erase_leftovers()
        self.search_extra.emit(list(self.settings.extra_files))
        self.watch.set_extra(self.settings.extra_files)
        self.refresh_stats()                   # 고른 것이 달라지면 남은 파일의 수도 달라진다

    def _name_query(self, request: int, text: str) -> None:
        if self.erasing:
            return
        self.name_search.latest = request
        self.name_request.emit(request, text, self.window.kind_filter.currentData(), self.window.when.reading)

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
        if not self.window.box.query() and summary.get("added"):
            # 덧붙이기만 한다: 엔진 시작 실패·다른 엔진의 색인 같은 안내를 덮어쓰지 않게(최종 점검에서 발견)
            note = f"이름 {summary['files'] + summary['folders']:,}개 등록됨(이름으로 바로 찾기)"
            text = self.window.status.text().split(" · 이름 ")[0]
            if text.startswith("이름 ") and text.endswith("바로 찾기)"):
                text = ""
            self.window.status.setText(f"{text} · {note}" if text else note)
        for root in summary.get("unavailable", []):
            other = root in summary.get("swapped", [])
            self.folders.log.appendPlainText(
                f"전과 다른 디스크가 꽂힌 폴더(전 디스크의 이름을 그대로 둠. 이 디스크로 바꾸려면 폴더를 뺐다가 이름이 사라진 뒤 다시 더하세요): {root}" if other
                else f"열 수 없는 폴더(이름 목록은 그대로 두고 '접근 불가'로 표시): {root}")

    def _names_failed(self, message: str) -> None:
        self.folders.log.appendPlainText(f"이름 목록: {message}")

    def _index_progress(self, done: int = 0, total: int = 0, path: str = "", result: str = "") -> None:
        if self.erasing:
            return
        if parts.NEEDED in result and usable_ffmpeg():
            self.missed[os.path.normcase(path)] = path      # 받기 바로 전에 차례였던 파일: 이 색인이 끝에서 다시 읽는다
        if self.ai_job["state"] in ("running", "paused"):
            self.ai_job.update(done=done, total=total, planned=True)
            self._update_jobs()
            if not self._stats_timer.isActive():
                self._stats_timer.start()
        # 분석 중에도 끝낸 파일부터 의미 검색에 나오게 몇 초마다 다시 읽는다(커밋된 구간만 보인다)
        if not self.quitting and not self._refresh_timer.isActive():
            self._refresh_timer.start()

    def _search_refreshed(self, message: str) -> None:
        # 다시 읽는 동안 검색 스레드는 다음 검색을 처리하지 못한다(10만 벡터 약 0.44초, results/names-bench.json).
        # 간격을 다시 읽기 시간의 10배 이상으로 두어 막히는 시간이 색인 중 10%를 넘지 않게 한다.
        if self.search.refresh_ms:
            self._refresh_timer.setInterval(max(REFRESH_MS, int(self.search.refresh_ms[-1] * 10)))
        if not self.window.box.query() and self.window.capture is None:
            self.window.status.setText(f"색인 중 · {message}" if self.index_active else message)

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.window.summon()

    def show_folders(self) -> None:
        self.show_settings("scope")

    def show_settings(self, tab: str | None = None) -> None:
        if not self.preferences.isVisible():
            self.preferences.load(self.settings)   # 열 때마다 적용된 값에서 시작한다
        if tab:
            self.preferences.show_tab(tab)
        self.preferences.show()
        self.preferences.raise_()
        self.preferences.activateWindow()
        self.refresh_stats()

    # 설정 저장·적용

    def _change_settings(self, **values) -> bool:
        """검색 범위와 이름 목록 방식을 바꾼다. 저장에 성공했을 때만 적용한다: 저장하지 못한 범위로 이름 목록을 맞추면 저장된 설정에는 있는
        폴더의 이름이 지워진다. 실패하면 화면의 목록도 지금 설정으로 되돌린다."""
        before = self.settings
        if self.erasing:                 # 아직 지우는 중이다: 새로 고르지 않는다
            self.folders.show_scope(self.settings)
            return False
        if self._regain_settings():      # 화면의 목록은 빈 설정에서 출발했다: 거기에 더한 것만 저장된 목록에 더한다
            for name, value in values.items():
                if isinstance(value, list):
                    saved = getattr(self.settings, name)
                    known = {os.path.normcase(p) for p in saved + getattr(before, name)}
                    values[name] = saved + [p for p in value if os.path.normcase(p) not in known]
        new = replace(self.settings, **values)
        if self._persist(new, "바꾸려던 검색 범위는 적용하지 않았습니다. 잠시 뒤 다시 해 보세요."):
            self.settings = new
        self.folders.show_scope(self.settings)
        return new is self.settings

    def _apply_now(self, **values) -> None:
        """범위가 아닌 설정: 저장하지 못해도 지금 적용한다. 설정 파일을 아직 읽지 못했으면 기억해 두었다가 되살린 설정에 얹는다."""
        if not self._regain_settings(**values):
            self.settings = replace(self.settings, **values)
            if self.settings_lost:
                self._unsaved.update(values)
        self.folders.show_scope(self.settings)
        self._persist()

    def _change_scope(self, **values) -> bool:
        changed = self._change_settings(**values)
        if changed:
            self._scope_changed()
        return changed

    def _persist(self, settings: Settings | None = None, lost: str = "이번 변경은 지금 적용했습니다. 다음에 설정을 저장할 때 "
                 "함께 저장하고, 그 전에 NoseOut을 끄면 사라집니다.") -> bool:
        """설정 파일을 안전하게 바꿔 넣는다. 실패하면 기존 파일은 그대로이고, 화면에 알린다. lost: 실패했을 때 이번 변경이 어떻게 되는지."""
        try:
            self._save_settings(settings or self.settings)
            return True
        except OSError as error:
            log.exception("settings save failed")
            message = (f"설정 파일을 저장하지 못했습니다({error.strerror or error}). 저장된 설정 파일은 그대로입니다. "
                       f"{lost}")
            self.window.notice.setText(message)
            self.window.notice.show()
            self.folders.log.appendPlainText(message)
            return False

    def apply_preferences(self, values: dict) -> str | None:
        """설정창 일반·화면의 '적용'. 단축키·시작 항목(외부 상태)을 먼저 바꾸고 설정 파일을 저장한다. 어느 단계든 실패하면
        이미 바꾼 외부 상태를 되돌리고 이전 설정을 그대로 둔다(저장된 설정과 실제 상태가 어긋나지 않게). 오류 문구를 돌려준다."""
        values = dict(values)
        reset_window = values.pop("reset_window", False)
        before = self.settings
        if self._regain_settings():      # 설정 창은 기본값에서 출발했다: 사용자가 바꾼 것만
            values = {k: v for k, v in values.items() if v != getattr(before, k) or k in self.preferences.touched}
            if values.get("update_check") == "ask":      # 켰다가 다시 끈 입력: '아직 묻지 않음'이 저장돼 있던 '끔'을 덮지 않게
                values["update_check"] = self.preferences.update_row.value()
        self._remember_window()
        new = replace(self.settings, **values)
        new.hotkey = prefs.normalize_hotkey(new.hotkey)
        if reset_window:
            new.window_small, new.window_large = [], []
        undo: list = []

        def rollback() -> None:
            for step in reversed(undo):
                try:
                    step()
                except Exception:  # noqa: BLE001 - 되돌리기 실패는 로그로 남기고 다음 단계를 계속 되돌린다
                    log.exception("settings rollback step failed")

        hotkey_changed = prefs.normalize_hotkey(self.settings.hotkey) != new.hotkey
        if not hotkey_changed and self.hotkey_live and not self.hotkey.registered and "hotkey" in values:
            # 시작 때 충돌로 등록하지 못한 같은 단축키: 다른 설정 적용을 막지 않고 다시 시도만 한다
            if self.hotkey.change(new.hotkey):
                undo.append(self.hotkey.unregister)
        if hotkey_changed:
            problem = prefs.hotkey_problem(new.hotkey)
            if problem:
                return f"{problem} 기존 단축키({self.settings.hotkey})를 그대로 씁니다."
            if self.hotkey_live:
                old_text, was = self.hotkey.text, self.hotkey.registered
                if not self.hotkey.change(new.hotkey):
                    return f"{self.hotkey.error} 기존 단축키({old_text})를 그대로 씁니다. 다른 조합을 고르세요."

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
                return f"{error} 다른 설정도 적용하지 않았습니다."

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
            return (f"설정 파일을 저장하지 못했습니다({error.strerror or error}). 이전 설정과 단축키·시작 항목을 그대로 "
                    "둡니다.")
        speech_changed = new.transcribe != self.settings.transcribe
        self.settings = new
        if speech_changed:
            self._speech_toggled()
        self.updates.settled()
        apply_theme(self.qt, new.theme)
        self.window.set_view(new.result_view)
        if reset_window:
            self.window.reset_geometry()
        if self.hotkey.registered:
            self.window.notice.hide()
        log.info("settings applied: %s", ", ".join(sorted(values)))
        return None

    def _speech_toggled(self) -> None:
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

    # 작업 상태와 색인 현황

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
                                 "missed": [path for path in self.missed.values() if self._ai_scope(path)]})

    def _stats_ready(self, data: dict) -> None:
        self._stats_busy = False
        if self.quitting or self.erasing:
            return
        self.last_stats = data if "error" not in data else {}
        if not self._stats_again and data.get("left") is not None:       # 세는 사이에 작업이 끝났으면 옛 수다: 곧 다시 센다
            self.left_files = data["left"]
            self.folders.show_left(self.left_files)
        self._update_jobs()
        if self._stats_again:
            self._stats_again = False
            self.refresh_stats()
        self._tell_parts()

    def _job_texts(self) -> dict:
        names, ai = self.name_job, self.ai_job
        counted = self.last_stats.get("names", {})
        name_text = {"running": f"등록 중 (새 이름 {names['added']:,}개)", "paused": "일시정지 (이미 등록한 이름은 검색됨)",
                     "checking": "변경 확인 중 (저장된 목록으로 검색 가능)",
                     "stopped": "중지됨 (다음 실행·'다시 등록' 때 이어서 맞춤)"}.get(names["state"])
        if name_text is None:
            name_text = f"완료 ({counted.get('files', 0) + counted.get('folders', 0):,}개)" if counted.get("exists")                 else ("완료" if names["state"] == "done" else "아직 없음")
        progress = f" {ai['done']:,}/{ai['total']:,}" if ai["planned"] and ai["total"] else ""
        ai_text = {"running": f"분석 중{progress}" if ai["planned"] else "분석 중 (목록 확인 중)",
                   "paused": f"일시정지{progress}", "done": f"완료 (다 읽지 못한 파일 {len(self.left_files):,}개)" if self.left_files else "완료", "stopped": "중지됨 (남은 파일은 다음에 이어서)",
                   "failed": "실패 (설정 > 색인 현황·로그 확인)"}.get(ai["state"], "대기")
        counts = self.last_stats.get("ai", {})
        if not counts or counts.get("error") or counts.get("busy"):
            searchable = remaining = "확인 중"
        else:
            searchable = f"{counts['done'] + counts['partial']:,}개"
            if self._remaining() is None:
                remaining = "확인 중"
            else:
                remaining = f"{self._remaining():,}개"
                if counts.get("unchecked_roots"):
                    remaining += f" + 분석 시작 전 폴더 {counts['unchecked_roots']}개"
        return {"names": name_text, "ai": ai_text, "searchable": searchable, "remaining": remaining,
                "speech": self._speech_text()}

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
            "running": running, "scope": bool(self.settings.folders or self.settings.extra_files),
            "names_busy": self.name_job["state"] in ("running", "checking")}
        busy = (self.window.index_info["names_busy"] or running or self.name_job["state"] not in ("idle", "done")
                or self.ai_job["state"] not in ("idle", "done")
                or known and bool(counts["pending"] + counts["partial"] + counts.get("unchecked_roots", 0))     # 쉬는 파일만 남았으면 할 일이 없다
                or self.speech_job["state"] != "idle")
        show = bool(self.settings.folders or self.settings.extra_files or self.settings.name_folders
                    or self.settings.code_folders or self.last_stats.get("names", {}).get("exists")
                    or counts.get("exists"))
        self.window.set_jobs(f"이름 등록: {texts['names']} · 내용 분석: {texts['ai']} · 검색 가능 {texts['searchable']} · "
                             f"남은 분석 {texts['remaining']}"
                             + (f" · 말한 내용: {texts['speech']}" if self.speech_job["state"] != "idle" else "")
                             if show else "", busy)
        if self.preferences.isVisible():
            self.preferences.show_stats(self.last_stats, texts)

    def _save_name_method(self, method: str) -> None:
        if method == self.settings.name_method:
            return
        if not self._change_settings(name_method=method):
            return
        # 사용자가 고른 순간: 빠른 NTFS면 등록이 필요한 볼륨에만 관리자 권한을 요청한다(이미 맞춘 볼륨은 변경 기록만 따라잡음)
        self._scan_names(prompt=method == "ntfs")

    def _name_method_state(self, state: dict) -> None:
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
        self.indexing.yield_transcripts()      # 받아쓰는 중이면 새 범위로 다시 시작한다(_speech_ended)
        self._tell_indexing()                  # 색인하는 중이면 뺀 것은 지금부터 읽지 않는다
        self._narrow()                         # 뺀 것은 색인에서도 지운다
        self._erase_leftovers()
        self.window.invalidate_results()  # 범위 밖 파일을 열거나 미리 보지 않게 즉시 비우고 옛 응답도 거부한다
        self.search_scope.emit(self.settings.folders, self.settings.exclusions)
        self.search_code_scope.emit(self.settings.code_folders)
        # 이름 목록: 범위 밖은 즉시 숨기고(검색 범위), 새로 고른 폴더는 바로 등록한다(AI 분석은 '색인 시작'으로)
        self.name_scope.emit(self._named(), list(self.settings.exclusions))
        self._scan_names()
        self.watch.set_scope(self._watched(), self.settings.exclusions, self.settings.name_folders)
        self.refresh_stats()
        self.window._send()

    def _watched(self) -> list[str]:
        """감시할 폴더: 검색 폴더와 코드 폴더 (같은 폴더는 한 번)."""
        seen, out = set(), []
        for folder in self.settings.folders + self.settings.code_folders:
            if os.path.normcase(folder) not in seen:
                seen.add(os.path.normcase(folder))
                out.append(folder)
        return out

    def _save_code_folders(self, folders: list) -> None:
        self._change_scope(code_folders=list(folders))

    def _save_editor(self, editor: str) -> None:
        self._apply_now(code_editor=editor or "")
        self.window.code_editor = self.settings.code_editor

    def _toggle_watch(self, enabled: bool) -> None:
        self._apply_now(watch=enabled)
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
            self.folders.indexing_failed("먼저 검색할 폴더나 코드 폴더를 추가하세요.")
            return
        if self.index_active or self.quitting or self.erasing:
            return
        self._begin_job(folders=folders)
        self.watch.manual_started()
        self._scan_names()   # 이름 목록도 다시 맞춘다
        self.run_index.emit(list(folders))

    def _index_finished(self, summary: dict) -> None:
        if summary.get("stopped") and not self.quitting and not self.erasing:
            self.speech_job = {"state": "stopped", "progress": None, "error": ""}     # 중지를 누르면 받아쓰기도 시작하지 않는다
        self._show_finished(summary)
        self._run_queued_files()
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
        self._update_jobs()
        self.refresh_stats()
        self.folders.indexing_finished(summary)
        self.watch.job_finished(summary)
        if summary.get("auto") and not (summary["added"] or summary["changed"] or summary["removed"]
                                        or summary["results"]):
            return   # 바뀐 것이 없는 확인: 검색 벡터를 다시 읽지 않는다
        self.search_reload.emit()
        if not self.quitting and not self.preferences.isVisible() and not summary.get("auto"):
            title = "색인을 중지했습니다" if summary.get("stopped") else \
                "색인을 마쳤지만 다 읽지 못한 파일이 있습니다" if summary.get("left") else "색인을 마쳤습니다"
            self.tray.showMessage(title, f"읽음 {summary['done']}, 실패 {summary['failed']}"
                                  + (f", 다 읽지 못함 {len(summary['left'])}" if summary.get("left") else ""), app_icon(), 4000)

    def _index_paused(self, paused: bool) -> None:
        self.folders.indexing_paused(paused)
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
            self.tray.showMessage("색인하지 못했습니다", message, app_icon(), 6000)
        self._run_queued_files()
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
            left = [path for path in stats.unread_media(self.db) if self._ai_scope(path)]
            self.missed.update((os.path.normcase(path), path) for path in left)
            if self.settings.watch and not self.watch.held:
                for path in left:
                    self.watch.batcher.add(path)      # 다른 분석이 도는 중이면 끝난 뒤에 시작한다
        self.preferences._show_speech_state()
        self._parts_came = True
        if self.speech_job["state"] == "failed":      # 없거나 틀린 부품 때문에 멈췄을 수 있다. 사용자가 멈춘 것은 그대로 둔다
            self.speech_job = {"state": "idle", "progress": None, "error": ""}
        self._start_speech()
        self.refresh_stats()

    def _tell_parts(self) -> None:
        """받은 뒤에 하는 일이 지금 어디까지 됐는지 '영상·녹음' 탭에 알린다. 세는 중이면 다 센 뒤에 한다: 끝난 일을 남았다고 하지 않게."""
        if not self.quitting and not self._stats_busy:
            self.preferences.parts.tell({"media": self._missed_text(), "speech": self._heard_text()})

    def _missed_text(self) -> str:
        done, failed, left = (self.last_stats.get("missed", {}).get(key, 0) for key in ("done", "failed", "left"))
        every = done + failed + left
        if not every:
            return ""
        if left and self.ai_job["state"] == "paused":
            return f"빠졌던 영상·녹음 {every:,}개를 분석하다가 일시정지했습니다. '검색 범위'에서 이어할 수 있습니다."
        if left and (self.index_active or self.settings.watch and not self.watch.held and len(self.watch.batcher)):
            return f"빠졌던 영상·녹음 {every:,}개를 이어서 분석하고 있습니다." + (f" {done + failed:,}개를 마쳤습니다." if left < every else "")
        if left:
            return f"빠졌던 영상·녹음이 {left:,}개 있습니다. '검색 범위'에서 [색인 시작]을 누르면 분석합니다."
        if failed:
            return (f"빠졌던 영상·녹음 {every:,}개 가운데 {done:,}개를 분석했습니다. {failed:,}개는 읽지 못했습니다. "
                    "까닭은 '색인 현황'에 있습니다.")
        return f"빠졌던 영상·녹음 {every:,}개를 분석했습니다."

    def _heard_text(self) -> str:
        if not self.settings.transcribe:
            return "받아쓰기가 꺼져 있습니다. '일반'에서 켜고 [적용]을 누르면 시작합니다."
        if self.speech_missing():
            return ""
        state, progress = self.speech_job["state"], self.speech_job["progress"]
        if state == "failed":
            return self.speech_job["error"]
        if state == "stopped":
            return "받아쓰기를 중지했습니다. 다음에 색인하거나 앱을 켤 때 이어서 합니다."
        if state == "paused":
            return "받아쓰기를 일시정지했습니다. '검색 범위'에서 이어할 수 있습니다."
        if progress is not None:
            return f"말한 내용을 받아쓰고 있습니다({progress.file:,}/{progress.files:,})."
        ai = self.last_stats.get("ai", {})
        if not ai or ai.get("error") or ai.get("busy"):
            return ""
        counts = ai["speech"]
        if self.index_active or self.last_stats.get("missed", {}).get("left"):
            return "다른 분석이 끝나면 말한 내용을 받아쓰기 시작합니다."
        if counts["waiting"]:
            return "말한 내용을 받아쓸 준비를 하고 있습니다." if self.speech_active else \
                f"받아쓸 영상·녹음이 {counts['waiting']:,}개 있습니다. 다음에 색인하거나 앱을 켤 때 받아씁니다."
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
        self.speech_active, self._parts_came = True, False
        self.indexing.prepare_transcripts()
        self._tell_indexing()
        self.run_transcripts.emit(list(self.settings.folders), list(self.settings.exclusions))

    def _speech_progress(self, progress) -> None:
        if self.quitting or not self.speech_active or self.speech_job["state"] not in ("idle", "running"):
            return       # 멈추는 중에 온 마지막 진행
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
        """작업 줄·색인 현황·검색 범위 탭에 같은 말로 보인다."""
        job, progress = self.speech_job, self.speech_job["progress"]
        if job["state"] == "failed":
            return f"멈춤 ({job['error']})"
        if job["state"] == "stopped":
            return "중지됨 (다음 색인이나 앱 시작 때 이어서)"
        if progress is not None:
            part = f" {min(100, int(100 * progress.read_to / progress.duration))}%" if progress.duration else ""
            where = f"{progress.file}/{progress.files} · {Path(progress.path).name}{part}"
            return f"일시정지 ({where})" if job["state"] == "paused" else f"받아쓰는 중 {where}"
        if not self.settings.transcribe:
            return "꺼짐"
        return "부품이 없어 받아쓰지 않음" if self.speech_missing() else "대기"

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
                                     if self.settings.transcribe else "대기 중")
        self._update_jobs()
        self._tell_parts()

    def quit(self) -> None:
        """진행 중인 색인을 멈추고 엔진들을 끈 뒤 끝낸다."""
        if self.quitting:
            return
        self.indexing.note.hold()    # 여기서부터 프로세스가 끊겨도(Windows 종료 포함) 읽던 파일 탓이 아니다
        # 여기서부터 엔진에 새로 보내지 않는다. 멈추라는 신호를 모두 보낸 다음에 기다린다: 미리보기와 감시 스레드를 기다리는 동안 계속 보내지 않게
        self.indexing.begin_quit()
        self.indexing.stop_transcripts()
        self.search.request_stop()
        self.captures.request_stop()
        self.names.request_stop()    # 걷는 중이면 다음 폴더 앞에서 멈춘다 (커밋한 것은 남는다)
        self._save_window()          # 창이 이미 숨겨져 있어도 마지막 크기·위치를 남긴다
        self.quitting = True
        self.hotkey.unregister()
        self.qt.removeNativeEventFilter(self.hotkey)
        self.tray.hide()
        self.window.hide()
        self.window.shutdown()
        self.preferences.hide()
        self.preferences.parts.close_down()      # 받던 부품은 다음에 이어 받는다
        self.updates.close()
        self._stats_timer.stop()
        self._erase_timer.stop()
        self.watch.shutdown()
        self._refresh_timer.stop()
        self._speech_refresh.stop()
        self._names_timer.stop()
        self._poll_timer.stop()
        if self.indexing.running:
            # 이미 보낸 것의 답이 금방 오지 않으면 엔진을 끊어 되돌리고 끝낸다(파일마다 커밋하므로 이미 읽은 것은 남는다)
            deadline = 3000
            waited = 0
            while self.indexing.running and waited < deadline:
                self.qt.processEvents()
                QThread.msleep(50)
                waited += 50
            if self.indexing.running:
                self.indexing.abort_engine()
        self.index_thread.quit()
        if not self.index_thread.wait(30000):
            self.indexing.note.unfinished()    # 엔진·ffmpeg를 끊고도 그 파일에서 돌아오지 않는다: 다음에는 건너뛴다
        from PySide6.QtCore import QMetaObject

        if self.search_thread.isRunning():
            QMetaObject.invokeMethod(self.search, "shutdown", Qt.ConnectionType.BlockingQueuedConnection)
        self.search_thread.quit()
        self.search_thread.wait(10000)
        for thread, service in ((self.capture_thread, self.captures), (self.name_thread, self.names),
                                (self.name_search_thread, self.name_search)):
            if thread.isRunning():
                QMetaObject.invokeMethod(service, "shutdown", Qt.ConnectionType.BlockingQueuedConnection)
            thread.quit()
            thread.wait(10000)
        self.stats_thread.quit()      # 세는 중이면 그 한 번이 끝난 뒤 멈춘다(읽기만 함)
        self.stats_thread.wait(10000)
        self.qt.quit()


def setup_logging(base: Path) -> None:
    base.mkdir(parents=True, exist_ok=True)
    log.addHandler(logs.LogFile(base))       # base / "app.log". 무엇을 적지 않는지와 크기·기간의 한도는 logs.py
    log.setLevel(logging.INFO)

    def hook(kind, value, tb):
        log.error("unhandled error", exc_info=(kind, value, tb))
        QMessageBox.critical(None, "NoseOut", "예상하지 못한 오류가 났습니다. 자세한 내용은 설정 폴더의 app.log에 남겼습니다.")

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
        QMessageBox.information(None, "NoseOut", "NoseOut이 이미 실행 중입니다. 트레이 아이콘이나 단축키로 검색 창을 여세요.")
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
        if resumed and not resumed.left:
            done = "지난번에 멈춘 지우기를 마쳤습니다." if resumed.whole else "지난번에 멈춘 지우기를 이어서 했습니다. 색인과 파일 이름 목록은 지웠습니다."
            app.window.notice.setText("\n".join([done, *resumed.notes]))
            app.window.notice.show()
        app.start()
        return qt_app.exec()
    finally:
        if app is not None:
            app.quit()
        lock.unlock()
