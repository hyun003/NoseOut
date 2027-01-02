"""찾은 파일을 다른 곳에서 쓰기: 오른쪽 클릭 메뉴, 끌어다 놓기, Ctrl+C. 파일은 바꾸지도 지우지도 않는다.

- 무엇을 넘길지 만드는 함수(clipboard_file, clipboard_text, dragged)와 넘기는 함수(put, Uses.run_drag)를 나눴다. 시험은 앞의 것을 본다.
- 메뉴와 끌기는 단추를 누른 순간의 결과를 들고 있다. 그 사이 목록이 바뀌어도 그 파일에 대해 한다.
- 파일이나 연결된 프로그램을 확인하는 일은 다른 스레드에 묻고 잠깐만 기다린다(ask). 확인하지 못한 파일은 복사하거나 끌지 않는다.
- 시작하는 길은 모두 SearchWindow.means를 지난다: 지금 검색 칸의 말로 찾은 결과만 쓴다.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
import threading
import time
from ctypes import wintypes
from functools import partial
from pathlib import Path

from PySide6.QtCore import QDir, QEvent, QMimeData, QObject, QPoint, QPointF, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QContextMenuEvent, QDrag, QFontMetrics, QGuiApplication, QKeySequence,
                           QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import QMenu, QStyleFactory, QWidgetAction

from . import look, opener, pathkey, rules, scope
from .controls import Words, announce
from .results import INDEX, clock

# 클립보드에 넣을 것 [(형식, 내용)]. 형식은 Windows의 번호이거나 등록된 이름이다
Contents = list[tuple[int | str, bytes]]
CF_UNICODETEXT, CF_HDROP = 13, 15
DROP_EFFECT = "Preferred DropEffect"
COPY = 1                      # DROPEFFECT_COPY: 붙여 넣는 쪽이 옮기지(잘라내기) 않는다
WAIT = 0.25                   # 파일이 있는지 보는 데 기다리는 시간(초). 답이 없는 네트워크 드라이브 때문에 화면이 멈추지 않게
WAIT_PROGRAM = 0.1            # 연결된 프로그램을 확인하는 데 기다리는 시간(초)
TELL_SECONDS, TROUBLE_SECONDS = 3.0, 6.0
LEAST = 10                    # 메뉴와 알림의 글을 화면에 맞게 줄일 때 가장 작은 크기(px)

GONE, AWAY, SILENT, ODD, CLOUD, LONG = "gone", "away", "silent", "odd", "cloud", "long"
# 메뉴의 맨 위에 보일 까닭
NOTES = {GONE: "그 자리에 없습니다. 옮겨졌거나 지워졌습니다.",
         AWAY: "이 파일이 있는 드라이브나 폴더를 지금 열 수 없습니다.",
         SILENT: "드라이브가 아직 답하지 않습니다. 잠시 뒤 다시 해 주세요.",
         ODD: "다른 프로그램이 다른 파일로 읽는 이름입니다(끝이 점이나 빈칸이거나 NUL).",
         CLOUD: "내용이 클라우드에만 있습니다. 열면 내려받습니다.",
         LONG: "경로가 260자를 넘어 열 수 없습니다."}
# 이때는 복사하지도 끌지도 않는다. 알림은 한 줄이라 짧게: "{까닭} 복사하지 못했습니다."
BECAUSE = {GONE: "파일이 그 자리에 없어", AWAY: "드라이브나 폴더를 열 수 없어", SILENT: "드라이브가 아직 답하지 않아",
           ODD: "다른 프로그램이 못 읽는 이름이라"}
WATCHED = {getattr(QEvent.Type, name) for name in ("KeyPress", "ShortcutOverride", "WindowDeactivate", "Resize", "LayoutRequest", "DragEnter", "DragMove", "Drop", "ContextMenu",
                                                "MouseButtonPress", "MouseButtonDblClick", "MouseMove", "MouseButtonRelease")}
_NOT_READY = {15, 21, 53, 55, 64, 65, 67, 121, 1219, 1231, 1232, 1326}      # 드라이브가 없거나 준비되지 않았거나, 네트워크에 닿지 않는다


# 넘길 내용


def _drop_files(path: str) -> bytes:
    """CF_HDROP: 탐색기와 같은 파일 목록 (DROPFILES, UTF-16)."""
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + path.encode("utf-16-le", "surrogatepass") + b"\0\0\0\0"


def _text(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass") + b"\0\0"


def _ordinary(path: str) -> str:
    """다른 프로그램에 넘길 표기."""
    return os.path.normpath(pathkey.plain(path))


def clipboard_file(path: str) -> Contents:
    """파일을 복사한 것. 받는 쪽은 앞의 형식부터 본다: 파일을 받는 곳에는 파일이, 글만 받는 칸에는 경로가 들어간다."""
    path = _ordinary(path)
    return [(CF_HDROP, _drop_files(path)), (DROP_EFFECT, struct.pack("<I", COPY)), (CF_UNICODETEXT, _text(path))]


def clipboard_text(path: str) -> Contents:
    return [(CF_UNICODETEXT, _text(_ordinary(path)))]


def file_url(path: str) -> QUrl | None:
    """Qt가 다시 파일 경로로 바꿨을 때 글자까지 같은 주소. Qt는 네트워크 경로의 서버 이름을 인터넷 주소의 규칙으로 바꾸므로(대문자는 소문자로,
    한글은 xn--로) 그때는 서버 이름까지 경로에 둔다."""
    path = _ordinary(path)
    whole = QUrl()
    whole.setScheme("file")
    whole.setPath(path.replace("\\", "/"), QUrl.ParsingMode.DecodedMode)
    return next((url for url in (QUrl.fromLocalFile(path), whole)
                 if url.isLocalFile() and QDir.toNativeSeparators(url.toLocalFile()) == path), None)


def dragged(path: str) -> QMimeData | None:
    """끌어다 놓을 것: 탐색기처럼 파일만. 글이나 다른 형식을 더하면 Qt가 file:// 주소까지 함께 넘겨, 파일을 붙이는 대신 링크를 넣는 프로그램이 있다."""
    url = file_url(path)
    if url is None:
        return None
    mime = QMimeData()
    mime.setUrls([url])
    return mime


# 클립보드에 넣기


class NotCopied(Exception):
    """클립보드에 넣지 못했다. 글은 사용자에게 보일 까닭이다."""


def put(contents: Contents, owner: int = 0) -> None:
    """Windows의 클립보드에 넣는다. 넣지 못하면 NotCopied.

    Qt로 넣지 않는 까닭: Qt는 파일 주소에서 인터넷 주소와 글 형식을 스스로 더 만들고, 실패를 알려 주지 않으며, 붙여 넣을 때에야 내용을 준다."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        raise NotCopied("이 화면에서는 복사할 수 없습니다.")       # 화면 없는 시험이 쓰는 사람의 클립보드를 바꾸지 않는다
    user, kernel = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    for function, result, arguments in (
            (user.OpenClipboard, wintypes.BOOL, [wintypes.HWND]), (user.SetClipboardData, wintypes.HANDLE, [wintypes.UINT, wintypes.HANDLE]),
            (user.RegisterClipboardFormatW, wintypes.UINT, [wintypes.LPCWSTR]), (kernel.GlobalAlloc, wintypes.HGLOBAL, [wintypes.UINT, ctypes.c_size_t]),
            (kernel.GlobalLock, wintypes.LPVOID, [wintypes.HGLOBAL]), (kernel.GlobalUnlock, wintypes.BOOL, [wintypes.HGLOBAL]),
            (kernel.GlobalFree, wintypes.HGLOBAL, [wintypes.HGLOBAL])):
        function.restype, function.argtypes = result, arguments
    give(user, kernel, ctypes.memmove, ctypes.get_last_error, contents, owner)


def give(user, kernel, write, last_error, contents: Contents, owner: int = 0) -> None:
    """put이 하는 일. 시험은 가짜 user32와 kernel32를 준다. 넣을 것을 모두 준비하고 클립보드를 연 다음에야 전에 있던 것을 비운다: 그 앞에서 실패하면
    전에 있던 것이 그대로다."""
    ready: list[tuple[int, int]] = []
    try:
        for kind, data in contents:
            handle = kernel.GlobalAlloc(0x0002, len(data))             # GMEM_MOVEABLE
            place = kernel.GlobalLock(handle) if handle else None
            number = user.RegisterClipboardFormatW(kind) if isinstance(kind, str) else kind
            if handle:
                ready.append((number, handle))
            if not place:
                raise NotCopied("Windows에 남은 메모리가 모자라 복사하지 못했습니다.")
            if not number:
                raise NotCopied("Windows가 클립보드를 준비해 주지 않아 복사하지 못했습니다.")
            write(place, data, len(data))
            kernel.GlobalUnlock(handle)
        for attempt in range(10):
            if user.OpenClipboard(owner or None):
                break
            time.sleep(0.03)
        else:
            busy = last_error() == 5                                   # ERROR_ACCESS_DENIED: 다른 창이 열어 두고 있다
            raise NotCopied("다른 프로그램이 클립보드를 쓰고 있어 복사하지 못했습니다." if busy else
                            "Windows가 클립보드를 열어 주지 않아 복사하지 못했습니다.")
        try:
            if not user.EmptyClipboard():
                raise NotCopied("Windows가 클립보드를 비워 주지 않아 복사하지 못했습니다.")
            while ready:
                if not user.SetClipboardData(*ready[0]):
                    user.EmptyClipboard()                              # 반만 넣은 채로 두지 않는다
                    raise NotCopied("복사하지 못했고, 전에 복사해 둔 것도 비워졌습니다.")
                ready.pop(0)                                           # 이제 Windows의 것이다
        finally:
            user.CloseClipboard()
    finally:
        for _, handle in ready:
            kernel.GlobalFree(handle)


# 파일의 지금 상태


_asking: dict[str, threading.Thread] = {}


def ask(where: str, work, wait: float):
    """다른 스레드에서 `work`를 하고 `wait`초까지만 기다린다. 그 안에 답이 없으면 None이고, 하던 일은 뒤에서 마저 한다.

    같은 곳(`where`: 드라이브)에 묻는 스레드는 하나뿐이다: 답이 없는 드라이브의 파일에서 거듭 눌러도 스레드가 쌓이지 않는다."""
    until = time.monotonic() + wait
    before = _asking.get(where)
    if before is not None:
        before.join(wait)
        if before.is_alive():
            return None
    answer: list = []
    thread = _asking[where] = threading.Thread(target=lambda: answer.append(work()), daemon=True)
    thread.start()
    thread.join(max(0.0, until - time.monotonic()))
    return answer[0] if answer else None


def condition(path: str, wait: float = WAIT) -> str:
    """NOTES의 한 가지이거나, 괜찮으면 "". 특성만 보고 파일을 열지 않아 클라우드의 파일을 내려받게 하지 않는다.

    `wait`초 안에 답이 없으면 SILENT다. 괜찮은 것으로 치면 붙여 넣을 수 없는 것을 복사했다고 말하고 전에 복사해 둔 것까지 지운다."""
    answer = ask(os.path.splitdrive(path)[0].lower(), lambda: _condition(path), wait)
    return SILENT if answer is None else answer


def _condition(path: str) -> str:
    odd = pathkey.misread(path)              # 있는지는 적힌 그대로의 이름으로 본다: 보통 표기로 보면 있는 파일을 없다고 하거나 다른 파일을 본다
    try:
        about = os.stat(scope.verbatim(_ordinary(path)) if odd else path, follow_symlinks=False)
    except FileNotFoundError:
        if scope.too_long(path):
            return LONG
        return GONE if os.path.exists(Path(path).anchor) else AWAY
    except OSError as error:
        return AWAY if getattr(error, "winerror", None) in _NOT_READY else ODD if odd else ""
    except ValueError:
        return GONE
    return ODD if odd else CLOUD if rules.is_placeholder(about) else ""


def drag_distance() -> tuple[int, int]:
    """누른 자리에서 이보다 멀어지면 끌기다: Windows의 값(화면의 실제 픽셀). Qt는 이 값을 읽지 않고 늘 10을 쓴다."""
    if sys.platform != "win32":
        return 4, 4
    metrics = ctypes.WinDLL("user32").GetSystemMetrics
    return max(1, metrics(68)), max(1, metrics(69))         # SM_CXDRAG, SM_CYDRAG


def name_picture(name: str, colors: look.Look, ratio: float) -> QPixmap:
    """끄는 동안 마우스 옆에 보일 그림: 파일 이름만."""
    metrics = QFontMetrics(look.font())
    text = metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, look.px(300))
    width, height = metrics.horizontalAdvance(text) + 20, metrics.height() + 10
    out = QPixmap(round(width * ratio), round(height * ratio))
    out.setDevicePixelRatio(ratio)
    out.fill(QColor(colors.ground))
    painter = QPainter(out)
    painter.setPen(QColor(colors.edge))
    look.frame(painter, QRect(0, 0, width, height))
    painter.setPen(QColor(colors.ink))
    painter.setFont(look.font())
    painter.drawText(QRect(0, 0, width, height), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return out


class Told(Words):
    """잠깐 보이는 한 줄. 창 아래에 떠 있어 목록을 밀지 않고, 그 자리에 있던 줄을 가려 아래에는 늘 이것 하나만 보인다. 누르면 사라진다."""

    def __init__(self, page):
        super().__init__()
        self.setParent(page)
        self.setObjectName("told")
        self.setContentsMargins(look.PAD, 6, look.PAD, 6)
        self.clock = QTimer(self)
        self.clock.setSingleShot(True)
        self.clock.timeout.connect(self.hide)
        self.template, self.name = "", ""
        self.hide()

    def fit(self, width: int) -> None:
        """`width`에 한 줄로 들어가게 한다: 이름의 가운데를 줄이고, 그래도 넘치면(창이 좁고 글자가 크면) 글자를 줄인다. 까닭은 자르지 않는다."""
        for size in range(look.px(look.SMALL), LEAST - 1, -1):
            font = look.font(look.SMALL)
            font.setPixelSize(size)
            metrics = QFontMetrics(font)
            left = width - 2 * look.PAD - 8 - metrics.horizontalAdvance(self.template.replace("{}", ""))
            least = min(metrics.horizontalAdvance(self.name), metrics.horizontalAdvance("가가가…가.txt"))
            self.setFont(font)
            self.setText(self.template.replace("{}", metrics.elidedText(self.name, Qt.TextElideMode.ElideMiddle, max(left, least))))
            if left >= least and self.heightForWidth(width) < 2 * metrics.height() + 12:
                break

    def mousePressEvent(self, _event):  # noqa: N802
        self.hide()


class Reason(Words):
    """메뉴의 맨 위에 보이는 까닭. 여러 줄로 접히고, 차지할 크기는 fit_menu가 정한다."""

    def __init__(self, text: str):
        super().__init__(text)
        self.setIndent(0)
        self.room = QSize(0, 0)

    def sizeHint(self) -> QSize:  # noqa: N802
        return self.room

    minimumSizeHint = sizeHint


class Uses(QObject):
    """검색 창(SearchWindow)에 붙는다. 목록과 격자가 받는 마우스와 메뉴 키를 먼저 본다."""

    def __init__(self, window):
        super().__init__(window)
        self.window, self.box, self.preview, self.views = window, window.box, window.preview, (window.list, window.grid)
        self.menu: QMenu | None = None
        self.told = Told(window.page)
        self._press: tuple[QPointF, object, tuple] | None = None      # 왼쪽 단추를 누른 자리, 그 결과, 무엇으로 찾은 것인가
        self._right: tuple | None = None        # 오른쪽 단추를 누른 (목록이나 격자, 그 결과). 빈 곳이었으면 결과가 None
        self._key_hit = None          # 메뉴 키를 누른 순간에 고른 결과: Windows는 키를 뗄 때 메뉴를 달라고 한다
        self._starts: dict[str, bool] = {}      # 확장자마다, 연결된 프로그램이 시각부터 열 수 있는가 (마지막으로 안 것)
        self._dragged = False         # 이번 누름은 끌기가 되었다: 단추를 놓아도 누른 것으로 치지 않는다
        self.dragging = False         # 끄는 중이다
        self.greeted = False          # 검색 칸의 글은 창을 부를 때 저절로 골라진 것이다 (SearchWindow.summon)
        self.box.selectionChanged.connect(self._text_picked)
        self._inside = {view.viewport(): view for view in self.views}
        for view in self.views:
            view.installEventFilter(self)
            view.viewport().installEventFilter(self)
        for widget in (window, window.page, self.box, self.preview.text, self.preview.code, self.preview.path):
            widget.installEventFilter(self)
        shortcut = QShortcut(window)
        shortcut.setKeys(QKeySequence.StandardKey.Copy)
        shortcut.setAutoRepeat(False)
        shortcut.activated.connect(self.copy_chosen)
        window.hidden.connect(self._window_hidden)
        QGuiApplication.instance().applicationStateChanged.connect(self._app_state)

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if kind not in WATCHED:                  # 나머지는 건드리지 않는다: 창이 없어지는 중에도 온다
            return False
        if kind == QEvent.Type.KeyPress:
            return self._key(watched, event)
        if kind == QEvent.Type.ShortcutOverride:
            return self._leave_copy(watched, event)
        if kind == QEvent.Type.WindowDeactivate:
            if watched is self.window:
                self.close_menu()
            return False
        if kind in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            if watched is self.window.page and not self.told.isHidden():
                QTimer.singleShot(0, self._place)
            return False
        if kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            if self.dragging:
                event.ignore()                   # 내 결과를 끌다 이 창에 놓았다고 그 그림으로 새로 찾지 않는다
            return self.dragging
        if kind == QEvent.Type.ContextMenu:
            return self._asked_for_menu(watched, event)
        view = self._inside.get(watched)
        return view is not None and self._mouse(view, kind, event)

    # 고른 결과

    def _hit_at(self, view, at: QPoint) -> tuple[int, object] | None:
        item = view.itemAt(at)
        row = item.data(INDEX) if item is not None else -1
        return (row, self.window.hits[row]) if 0 <= row < len(self.window.hits) else None

    def _condition(self, hit) -> str:
        return AWAY if getattr(hit, "status", None) == "unavailable" else condition(hit.path)

    def _key(self, watched, event) -> bool:
        if watched is self.menu:
            return self._menu_key(event)
        if watched is self.box and event.matches(QKeySequence.StandardKey.SelectAll):
            self.greeted = False                 # 이미 모두 골라져 있으면 selectionChanged가 오지 않는다
        menu = event.key() == Qt.Key.Key_Menu or event.key() == Qt.Key.Key_F10 and event.modifiers() == Qt.KeyboardModifier.ShiftModifier
        if not menu:
            self._key_hit = None
        elif not event.isAutoRepeat():
            self._key_hit = self.window.current_hit()
        return False

    # 알림

    def tell(self, text: str, name: str = "", seconds: float = TELL_SECONDS) -> None:
        """`text`의 {}에 파일 이름을 넣는다. 이름이 길면 가운데를 줄인다."""
        told = self.told
        told.template, told.name = text, name
        said = text.replace("{}", name)
        told.setAccessibleName(said)
        self._place()
        told.show()
        told.raise_()
        told.clock.start(round(seconds * 1000))
        announce(told, said)

    def _place(self) -> None:
        window, page = self.window, self.window.page
        foot = window.settings_button.parentWidget()
        bottom = page.height() if foot.isHidden() else foot.geometry().top()
        self.told.fit(page.width())
        height = self.told.heightForWidth(page.width())
        _, top, _, tall = window.screen_area()
        seen = page.mapFromGlobal(QPoint(0, top + tall)).y()          # 창의 아래가 화면 밖이면 보이는 데까지만 쓴다
        if height <= seen < bottom:
            bottom = seen
        under = [line.geometry().top() for line in (window.status, *window.lines) if not line.isHidden() and not window.folding.level]
        top = min([bottom - height, *under])
        self.told.setGeometry(0, top, page.width(), bottom - top)

    def _window_hidden(self) -> None:
        self.told.hide()
        self._right = self._key_hit = None
        self.close_menu()

    def close_menu(self) -> None:
        if self.menu is not None:
            self.menu.close()

    def _app_state(self, state) -> None:
        """다른 프로그램으로 옮겨 갔다. 메뉴가 열려 있는 동안 Qt는 창이 비활성이 됐다고 알리지 않는다."""
        if state != Qt.ApplicationState.ApplicationActive:
            self.close_menu()

    # 복사

    def _leave_copy(self, watched, event) -> bool:
        """고른 글이 있으면 Ctrl+C를 그 글 칸에, 없으면 창의 단축키(copy_chosen)에 준다."""
        if not event.matches(QKeySequence.StandardKey.Copy):
            return False
        if watched is self.box:
            chosen = self._text_chosen()
        elif watched in (self.preview.text, self.preview.code, self.preview.path):
            chosen = watched.textCursor().hasSelection()
        else:
            return False
        event.setAccepted(chosen)                # 읽기만 하는 글 칸은 고른 글이 있어도 스스로 쓰겠다고 하지 않는다
        return True

    def _text_picked(self) -> None:
        self.greeted = False

    def _text_chosen(self) -> bool:
        """검색 칸에서 글을 골라 두었다. 창을 부를 때 저절로 골라진 글은, 그 뒤에 결과를 골랐으면 고른 것으로 치지 않는다. 부르기 전에 골라
        둔 결과는 치지 않는다."""
        return self.box.hasSelectedText() and not (self.greeted and self.window.touched and self.window.chosen_since)

    def copy_chosen(self) -> None:
        """Ctrl+C: Enter로 열리는 것과 같은 결과를 복사한다. 보이는 결과가 지금 친 말의 결과일 때만이다: 검색이 아직 빼고 찾는 글자("얼룩말ㄱ"의 ㄱ,
        한글이 아닌 입력기의 조합)가 칸에 있으면 그 말의 결과가 아니다."""
        if self.box.visible_text().strip() != self.box.query():
            return
        row = self.window._usable_row()
        if row is not None and row >= 0:
            self.copy_file(self.window.hits[row])

    def copy_file(self, hit) -> None:
        state = self._condition(hit)
        if state in BECAUSE:                     # 붙여 넣을 수 없는 것으로 지금 클립보드에 있는 것을 지우지 않는다
            self.tell(f"{BECAUSE[state]} 복사하지 못했습니다.", seconds=TROUBLE_SECONDS)
            return
        what = "폴더를" if getattr(hit, "is_dir", False) else "파일을"
        self._put(clipboard_file(hit.path), {CLOUD: "복사했습니다(붙여 넣으면 내려받음): {}", LONG: "복사했습니다(경로가 길어 못 붙이는 곳 있음): {}"}.get(
            state, f"{what} 복사했습니다: {{}}"), hit)

    def copy_path(self, hit) -> None:
        self._put(clipboard_text(hit.path), "경로를 복사했습니다: {}", hit)

    def _put(self, contents: Contents, done: str, hit) -> None:
        try:
            put(contents, int(self.window.winId()))
        except NotCopied as error:
            self.tell(str(error), seconds=TROUBLE_SECONDS)
        else:
            self.tell(done, Path(hit.path).name or hit.path)

    # 메뉴

    def _asked_for_menu(self, watched, event) -> bool:
        window, view = self.window, self._inside.get(watched)
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            chosen, self._key_hit = self._key_hit, None
            if watched is self.box and (not window.touched or self._text_chosen()):
                return False                     # 아직 글을 쓰는 중이다: 검색 칸의 메뉴
            if watched is not self.box and watched not in self.views:
                return False
            view = window.views.currentWidget()
            if not view.isVisible():
                return False
            row = window.row_of(chosen) if chosen is not None else window._current_row()
            if row is not None and row >= 0 and window.means(window._found_for.get(row)):
                window._select(row)
                view.scrollToItem(view.currentItem())
                place = view.visualItemRect(view.currentItem())
                at = QPoint(place.left() + look.PAD, min(place.center().y(), view.viewport().height() - 1))
                self._open_menu(window.hits[row], view.viewport().mapToGlobal(at))
            return True
        if view is None:
            return False
        pressed, self._right = self._right, None
        if pressed is None or pressed[0] is not view:      # 누름 없이 온 것(터치)은 그 자리의 줄
            found = self._hit_at(view, event.pos())
            pressed = view, found and found[1]
        row = window.row_of(pressed[1]) if pressed[1] is not None else None
        if row is not None and window.means(window._found_for.get(row)):
            self._open_menu(window.hits[row], event.globalPos())
        return True

    def _open_menu(self, hit, at: QPoint) -> None:
        self.window.choose(hit)
        self.menu_for(hit, QGuiApplication.screenAt(at)).popup(at)

    def _menu_key(self, event) -> bool:
        """메뉴에 적어 둔 단축키는 메뉴가 열려 있을 때도 그 일을 한다. 고른 항목이 있으면 Enter는 그 항목의 것이다."""
        enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        if event.matches(QKeySequence.StandardKey.Copy):
            key = "Ctrl+C"
        elif enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            key = "Ctrl+Enter"
        elif enter and self.menu.activeAction() is None:
            key = "Enter"
        else:
            return False
        action = next((one for one in self.menu.actions() if one.text().partition("\t")[2] == key), None)
        if action is not None and action.isEnabled() and not event.isAutoRepeat():
            self.close_menu()
            action.trigger()
        return True

    def moment(self, hit) -> float | None:
        """'이 순간': 미리보기에서 재생하거나 자리를 옮겼으면 시간 막대가 가리키는 시각, 아니면 미리보기가 처음 보이는(Enter로 열리는) 시각.
        그 시각부터 열 수 없으면 None."""
        _, seconds = self.window.target(hit)
        if seconds is None or self.window.only_shown(hit):
            return None
        media = self.preview.media
        if self.preview.hit is hit and media.used:
            seconds = media.bar.position
        return seconds if self._starts_at(hit.path, seconds) else None

    def _starts_at(self, path: str, seconds: float) -> bool:
        """연결된 프로그램이 네트워크에 있으면 확인하는 데 오래 걸린다. 잠깐 안에 답이 없으면 전에 안 것을 쓰고, 처음이면 없는 것으로 친다
        ('열기'만 보인다). 그 답은 다음 메뉴가 쓴다."""
        kind = rules.extension(path)

        def learn() -> bool:
            self._starts[kind] = opener.starts_at(path, seconds)
            return True

        ask("program", learn, WAIT_PROGRAM)
        return self._starts.get(kind, False)

    def menu_for(self, hit, screen=None) -> QMenu:
        """이 결과의 메뉴. 그 뒤에 목록이 바뀌어도 이 결과에 대해 한다. `screen`: 메뉴가 뜰 화면."""
        window = self.window
        state = self._condition(hit)
        reachable, folder = state in ("", CLOUD), getattr(hit, "is_dir", False)
        seconds = self.moment(hit) if reachable else None
        menu = self.menu = QMenu(window)
        menu.installEventFilter(self)
        flat_menu(menu)
        menu.setAccessibleName(f"{Path(hit.path).name} 메뉴")
        if state:
            note = QWidgetAction(menu)           # 쓸 수 없는 항목의 옅은 색이 아니라 읽을 수 있는 색으로
            note.setText(NOTES[state])
            label = Reason(NOTES[state])
            note.setDefaultWidget(label)
            note.setEnabled(False)
            menu.addAction(note)
            menu.setAccessibleDescription(NOTES[state])
            menu.addSeparator()

        def add(text: str, work, usable: bool = True) -> None:
            action = menu.addAction(text)
            action.setEnabled(usable)
            action.triggered.connect(lambda *_: work())

        if seconds is not None:
            page, enter = window.target(hit)
            add(f"이 순간부터 열기 ({clock(seconds)})" + ("\tEnter" if int(seconds) == int(enter) else ""),
                partial(window.open_hit, hit, (page, seconds)))
            add("처음부터 열기", partial(window.open_hit, hit, (None, None)))
        elif not window.only_shown(hit):         # 프로그램과 바로 가기는 열지 않고 위치만 보인다: '폴더에서 보기'와 같다
            add("열기\tEnter", partial(window.open_hit, hit), reachable)
        add("폴더에서 보기\tCtrl+Enter", partial(window.reveal_hit, hit), reachable or state == ODD)
        menu.addSeparator()
        add(f"{'폴더' if folder else '파일'} 복사\tCtrl+C", partial(self.copy_file, hit), state not in BECAUSE)
        add("경로 복사", partial(self.copy_path, hit))
        menu.aboutToHide.connect(self._menu_closed)
        fit_menu(menu, (screen or window.screen()).availableGeometry().size())
        return menu

    def _menu_closed(self) -> None:
        menu, self.menu = self.menu, None
        if menu is not None:
            menu.deleteLater()                   # 고른 일은 이 다음에 불린다. 그때까지는 살아 있다

    # 끌기

    def _mouse(self, view, kind, event) -> bool:
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self._press, self._right, self._dragged = None, None, False
            if event.button() == Qt.MouseButton.RightButton:          # 빠르게 두 번째 누른 것은 DblClick으로 온다
                found = self._hit_at(view, event.position().toPoint())
                self._right = view, found and found[1]
            if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                found = self._hit_at(view, event.position().toPoint())
                if found is not None:
                    self._press = event.globalPosition(), found[1], self.window._found_for.get(found[0])
        elif kind == QEvent.Type.MouseMove and event.buttons() & Qt.MouseButton.LeftButton:
            if self._press is not None:
                away = (event.globalPosition() - self._press[0]) * view.devicePixelRatioF()
                across, down = drag_distance()
                if abs(away.x()) > across or abs(away.y()) > down:
                    self._drag(view)
                return True                      # 누른 채 지나가는 줄로 고른 것이 옮겨 가지 않게 한다
            return self._dragged
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            if self._dragged:
                self._dragged = False
                return True
        return False

    def _drag(self, view) -> None:
        (_, hit, found_for), self._press, self._dragged = self._press, None, True
        if not self.window.means(found_for):
            return
        self.window.choose(hit)
        state = self._condition(hit)
        mime = dragged(hit.path)
        if state in BECAUSE or mime is None:
            self.tell(f"{BECAUSE[state]} 끌지 못했습니다." if state in BECAUSE else "끌 수 없는 경로입니다. 복사해서 붙여 넣으세요.", seconds=TROUBLE_SECONDS)
            return
        drag = QDrag(view)
        drag.setMimeData(mime)
        drag.setPixmap(name_picture(Path(hit.path).name or hit.path, look.current(), view.devicePixelRatioF()))
        drag.setHotSpot(QPoint(-14, -18))        # 마우스 화살표의 오른쪽 아래
        self.dragging = True
        try:
            self.run_drag(drag)                  # 받는 쪽이 무엇이라고 답하든 원본에는 아무것도 하지 않는다
        finally:
            self.dragging = False

    @staticmethod
    def run_drag(drag: QDrag) -> None:
        """놓거나 취소할 때까지 돌아오지 않는다. 복사만 허용한다."""
        drag.exec(Qt.DropAction.CopyAction)


def fit_menu(menu: QMenu, room: QSize) -> None:
    """메뉴를 `room`(화면의 작업 영역) 안에 넣는다. 까닭은 여러 줄로 접고, 그래도 넘치면(작은 화면에 큰 글자) 글자를 들어갈 만큼만 줄인다.
    Qt는 화면보다 넓은 메뉴의 오른쪽(단축키)을 자르고, 높은 메뉴는 여러 칸으로 나눈다."""
    note = next((action for action in menu.actions() if isinstance(action, QWidgetAction)), None)
    edge = 2                                     # 메뉴의 테두리

    def width_with(room_: QSize) -> int:
        note.defaultWidget().room = room_
        note.setVisible(False)                   # 메뉴가 크기를 다시 재게 한다
        note.setVisible(True)
        return menu.sizeHint().width()

    for size in range(look.px(look.TEXT), LEAST - 1, -1):
        menu.setStyleSheet(look.menu_sheet(look.current(), size))
        if note is not None:
            label, wide = note.defaultWidget(), 20 * size
            label.ensurePolished()
            items = width_with(QSize(0, 1))
            keys = width_with(QSize(items + wide, 1)) - items - wide - edge        # Qt는 까닭에도 단축키의 자리를 더한다
            whole = min(max(items, wide), room.width()) - edge
            width_with(QSize(max(0, whole - keys), label.heightForWidth(whole)))
        need = menu.sizeHint()
        if need.width() <= room.width() and need.height() <= room.height():
            break


def flat_menu(menu: QMenu) -> None:
    """앱의 모양으로: 지금의 색, 각진 테두리. Windows의 모양은 투명한 바탕과 그림자를 더한다.

    모양(QStyle)은 메뉴마다 따로 둔다. PySide는 메뉴를 버릴 때 그 모양도 지우므로, 함께 쓰면 남은 메뉴가 지워진 모양을 가리킨다."""
    if not menu.property("flat"):
        style = QStyleFactory.create("Fusion")
        style.setParent(menu)
        menu.setStyle(style)
        menu.setProperty("flat", True)
    menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
    menu.setStyleSheet(look.menu_sheet(look.current()))
