"""찾은 파일을 다른 곳에서 쓰기: 오른쪽 클릭 메뉴, 끌어다 놓기, Ctrl+C. 파일은 바꾸지도 지우지도 않는다.

- 무엇을 넘길지 만드는 함수(clipboard_file, clipboard_text, dragged)와 넘기는 함수(put, Uses.run_drag)를 나눴다. 시험은 앞의 것을 본다.
- 메뉴와 끌기는 시작한 순간의 결과를 들고 있다. 그 사이 목록이 바뀌어도 그 파일에 대해 한다.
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

from PySide6.QtCore import QDir, QEvent, QMimeData, QObject, QPoint, QPointF, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import (QAccessible, QAccessibleAnnouncementEvent, QColor, QContextMenuEvent, QDrag, QFontMetrics, QGuiApplication, QKeySequence,
                           QPainter, QPixmap, QShortcut)
from PySide6.QtWidgets import QLabel, QMenu, QStyleFactory, QWidgetAction

from . import look, opener, rules, scope
from .controls import Words
from .results import INDEX, clock

# 클립보드에 넣을 것 [(형식, 내용)]. 형식은 Windows의 번호이거나 등록된 이름이다
Contents = list[tuple[int | str, bytes]]
CF_UNICODETEXT, CF_HDROP = 13, 15
DROP_EFFECT = "Preferred DropEffect"
COPY = 1                      # DROPEFFECT_COPY: 붙여 넣는 쪽이 옮기지(잘라내기) 않는다
WAIT = 0.2                    # 파일이 있는지 보는 데 기다리는 시간(초). 답이 없는 네트워크 드라이브 때문에 화면이 멈추지 않게
TELL_SECONDS, TROUBLE_SECONDS = 3.0, 6.0

GONE, AWAY, CLOUD, LONG = "gone", "away", "cloud", "long"
NOTES = {GONE: "그 자리에 없습니다. 옮겨졌거나 지워졌습니다.",
         AWAY: "이 파일이 있는 드라이브나 폴더를 지금 열 수 없습니다.",
         CLOUD: "내용이 클라우드에만 있습니다. 열면 내려받습니다.",
         LONG: "경로가 260자를 넘어 열 수 없습니다."}
WATCHED = {getattr(QEvent.Type, name) for name in ("ShortcutOverride", "Resize", "LayoutRequest", "DragEnter", "DragMove", "Drop", "ContextMenu",
                                                "MouseButtonPress", "MouseButtonDblClick", "MouseMove", "MouseButtonRelease")}
_NOT_READY = {15, 21, 53, 55, 64, 65, 67, 121, 1219, 1231, 1232, 1326}      # 드라이브가 없거나 준비되지 않았거나, 네트워크에 닿지 않는다


# 넘길 내용


def _drop_files(path: str) -> bytes:
    """CF_HDROP: 탐색기와 같은 파일 목록 (DROPFILES, UTF-16)."""
    return struct.pack("<IiiII", 20, 0, 0, 0, 1) + path.encode("utf-16-le", "surrogatepass") + b"\0\0\0\0"


def _text(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass") + b"\0\0"


def clipboard_file(path: str) -> Contents:
    """파일을 복사한 것. 받는 쪽은 앞의 형식부터 본다: 파일을 받는 곳에는 파일이, 글만 받는 칸에는 경로가 들어간다."""
    path = os.path.normpath(path)
    return [(CF_HDROP, _drop_files(path)), (DROP_EFFECT, struct.pack("<I", COPY)), (CF_UNICODETEXT, _text(path))]


def clipboard_text(path: str) -> Contents:
    return [(CF_UNICODETEXT, _text(os.path.normpath(path)))]


def file_url(path: str) -> QUrl | None:
    """Qt가 다시 파일 경로로 바꿨을 때 글자까지 같은 주소. Qt는 네트워크 경로의 서버 이름을 인터넷 주소의 규칙으로 바꾸므로(대문자는 소문자로,
    한글은 xn--로) 그때는 서버 이름까지 경로에 둔다."""
    path = os.path.normpath(path)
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


def put(contents: Contents, owner: int = 0) -> bool:
    """Windows의 클립보드에 넣는다. 다른 프로그램이 쓰고 있어 넣지 못하면 False이고, 그때는 전에 있던 것이 그대로다.

    Qt로 넣지 않는 까닭: Qt는 파일 주소에서 인터넷 주소와 글 형식을 스스로 더 만들고, 실패를 알려 주지 않으며, 붙여 넣을 때에야 내용을 준다."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return False                       # 화면 없는 시험이 쓰는 사람의 클립보드를 바꾸지 않는다
    user, kernel = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    for function, result, arguments in (
            (user.OpenClipboard, wintypes.BOOL, [wintypes.HWND]), (user.SetClipboardData, wintypes.HANDLE, [wintypes.UINT, wintypes.HANDLE]),
            (user.RegisterClipboardFormatW, wintypes.UINT, [wintypes.LPCWSTR]), (kernel.GlobalAlloc, wintypes.HGLOBAL, [wintypes.UINT, ctypes.c_size_t]),
            (kernel.GlobalLock, wintypes.LPVOID, [wintypes.HGLOBAL]), (kernel.GlobalUnlock, wintypes.BOOL, [wintypes.HGLOBAL]),
            (kernel.GlobalFree, wintypes.HGLOBAL, [wintypes.HGLOBAL])):
        function.restype, function.argtypes = result, arguments
    ready: list[tuple[int, int]] = []
    try:
        for kind, data in contents:
            handle = kernel.GlobalAlloc(0x0002, len(data))             # GMEM_MOVEABLE
            place = kernel.GlobalLock(handle) if handle else None
            if not place:
                if handle:
                    kernel.GlobalFree(handle)
                return False
            ctypes.memmove(place, data, len(data))
            kernel.GlobalUnlock(handle)
            ready.append((user.RegisterClipboardFormatW(kind) if isinstance(kind, str) else kind, handle))
        for attempt in range(10):
            if user.OpenClipboard(owner or None):
                break
            time.sleep(0.03)
        else:
            return False
        try:
            if not user.EmptyClipboard():
                return False
            while ready:
                if not user.SetClipboardData(*ready[0]):
                    user.EmptyClipboard()                              # 반만 넣은 채로 두지 않는다
                    return False
                ready.pop(0)                                           # 이제 Windows의 것이다
            return True
        finally:
            user.CloseClipboard()
    finally:
        for _, handle in ready:
            kernel.GlobalFree(handle)


# 파일의 지금 상태


def condition(path: str, wait: float = WAIT) -> str:
    """GONE, AWAY, CLOUD, LONG, 괜찮거나 아직 모르면 "". 특성만 보고 파일을 열지 않아 클라우드의 파일을 내려받게 하지 않는다."""
    answer: list[str] = []
    thread = threading.Thread(target=lambda: answer.append(_condition(path)), daemon=True)
    thread.start()
    thread.join(wait)
    return answer[0] if answer else ""


def _condition(path: str) -> str:
    try:
        return CLOUD if rules.is_placeholder(os.stat(path, follow_symlinks=False)) else ""
    except FileNotFoundError:
        if scope.too_long(path):
            return LONG
        return GONE if os.path.exists(Path(path).anchor) else AWAY
    except OSError as error:
        return AWAY if getattr(error, "winerror", None) in _NOT_READY else ""
    except ValueError:
        return GONE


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
        self.hide()

    def mousePressEvent(self, _event):  # noqa: N802
        self.hide()


class Uses(QObject):
    """검색 창(SearchWindow)에 붙는다. 목록과 격자가 받는 마우스와 메뉴 키를 먼저 본다."""

    def __init__(self, window):
        super().__init__(window)
        self.window, self.box, self.preview, self.views = window, window.box, window.preview, (window.list, window.grid)
        self.menu: QMenu | None = None
        self.told = Told(window.page)
        self._press: tuple[QPointF, object, tuple] | None = None      # 왼쪽 단추를 누른 자리, 그 결과, 무엇으로 찾은 것인가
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

    def eventFilter(self, watched, event):  # noqa: N802
        kind = event.type()
        if kind not in WATCHED:                  # 나머지는 건드리지 않는다: 창이 없어지는 중에도 온다
            return False
        if kind == QEvent.Type.ShortcutOverride:
            return self._leave_copy(watched, event)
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

    # 알림

    def tell(self, text: str, name: str = "", seconds: float = TELL_SECONDS) -> None:
        """`text`의 {}에 파일 이름을 넣는다. 이름이 길면 가운데를 줄인다."""
        told = self.told
        told.setFont(look.font(look.SMALL))
        metrics = QFontMetrics(told.font())
        room = self.window.page.width() - 2 * look.PAD - metrics.horizontalAdvance(text.replace("{}", "") + "가가")
        said = text.replace("{}", name)
        told.setText(text.replace("{}", metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, max(room, look.px(80)))))
        told.setAccessibleName(said)
        self._place()
        told.show()
        told.raise_()
        told.clock.start(round(seconds * 1000))
        if QAccessible.isActive():
            QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(told, said))

    def _place(self) -> None:
        window, page = self.window, self.window.page
        bottom = window.settings_button.parentWidget().geometry().top()
        height = self.told.heightForWidth(page.width())
        under = [line.geometry().top() for line in (window.status, *window.lines) if not line.isHidden()]
        top = min([bottom - height, *under])
        self.told.setGeometry(0, top, page.width(), bottom - top)

    def _window_hidden(self) -> None:
        self.told.hide()
        if self.menu is not None:
            self.menu.close()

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
        """검색 칸에서 글을 골라 두었다. 창을 부를 때 저절로 골라진 글은, 그 뒤에 결과를 골랐으면 고른 것으로 치지 않는다."""
        return self.box.hasSelectedText() and not (self.greeted and self.window.touched)

    def copy_chosen(self) -> None:
        """Ctrl+C: Enter로 열리는 것과 같은 결과를 복사한다."""
        row = self.window._usable_row()
        if row is not None and row >= 0:
            self.copy_file(self.window.hits[row])

    def copy_file(self, hit) -> None:
        state = self._condition(hit)
        if state in (GONE, AWAY):                # 붙여 넣을 수 없는 것으로 지금 클립보드에 있는 것을 지우지 않는다
            self.tell(f"복사하지 못했습니다. {NOTES[state]}", seconds=TROUBLE_SECONDS)
            return
        what = "폴더를" if getattr(hit, "is_dir", False) else "파일을"
        self._put(clipboard_file(hit.path), what, hit, {CLOUD: " 붙여 넣으면 내려받습니다.", LONG: " 경로가 길어 붙여 넣지 못하는 곳이 있습니다."}.get(state, ""))

    def copy_path(self, hit) -> None:
        self._put(clipboard_text(hit.path), "경로를", hit)

    def _put(self, contents: Contents, what: str, hit, more: str = "") -> None:
        if put(contents, int(self.window.winId())):
            self.tell(f"{what} 복사했습니다: {{}}{'.' if more else ''}{more}", Path(hit.path).name or hit.path)
        else:
            self.tell("복사하지 못했습니다. 다른 프로그램이 클립보드를 쓰고 있습니다. 다시 눌러 주세요.", seconds=TROUBLE_SECONDS)

    # 메뉴

    def _asked_for_menu(self, watched, event) -> bool:
        window, view = self.window, self._inside.get(watched)
        if event.reason() == QContextMenuEvent.Reason.Keyboard:
            if watched is self.box and (not window.touched or self._text_chosen()):
                return False                     # 아직 글을 쓰는 중이다: 검색 칸의 메뉴
            if watched is not self.box and watched not in self.views:
                return False
            view = window.views.currentWidget()
            if not view.isVisible():
                return False
            row = window._usable_row()
            if row is not None and row >= 0:
                view.scrollToItem(view.currentItem())
                place = view.visualItemRect(view.currentItem())
                at = QPoint(place.left() + look.PAD, min(place.center().y(), view.viewport().height() - 1))
                self._open_menu(window.hits[row], view.viewport().mapToGlobal(at))
            return True
        if view is None:
            return False
        found = self._hit_at(view, event.pos())
        if found is not None and window.means(window._found_for.get(found[0])):
            self._open_menu(found[1], event.globalPos())
        return True

    def _open_menu(self, hit, at: QPoint) -> None:
        self.window.choose(hit)
        self.menu_for(hit).popup(at)

    def moment(self, hit) -> float | None:
        """'이 순간': 미리보기에서 다른 순간으로 옮겼으면 그 순간, 아니면 결과가 가리키는 순간. 그 시각부터 열 수 없으면 None."""
        _, seconds = self.window.target(hit)
        if seconds is None or opener.is_executable(hit.path) or not opener.starts_at(hit.path, seconds):
            return None
        media = self.preview.media
        if self.preview.hit is hit and media.used and (at := media.bar.current()) >= 0:
            chosen = media.bar.moments[at]
            if not chosen.start <= seconds <= chosen.end:
                return chosen.start
        return seconds

    def menu_for(self, hit) -> QMenu:
        """이 결과의 메뉴. 그 뒤에 목록이 바뀌어도 이 결과에 대해 한다."""
        window = self.window
        state = self._condition(hit)
        reachable, folder = state in ("", CLOUD), getattr(hit, "is_dir", False)
        seconds = self.moment(hit) if reachable else None
        menu = self.menu = QMenu(window)
        menu.setStyle(_flat())                   # Windows의 모양은 투명한 바탕과 그림자를 더한다
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        menu.setStyleSheet(look.menu_sheet(look.current()))
        menu.setAccessibleName(f"{Path(hit.path).name} 메뉴")
        if state:
            note = QWidgetAction(menu)           # 쓸 수 없는 항목의 옅은 색이 아니라 읽을 수 있는 색으로
            note.setText(NOTES[state])
            label = QLabel(NOTES[state])
            label.setIndent(0)
            note.setDefaultWidget(label)
            note.setEnabled(False)
            menu.addAction(note)
            menu.setAccessibleDescription(NOTES[state])
            menu.addSeparator()

        def add(text: str, work, usable: bool = True) -> None:
            action = menu.addAction(text)
            action.setEnabled(usable)
            action.triggered.connect(lambda *_: work())

        if seconds is None:
            add("열기\tEnter", partial(window.open_hit, hit), reachable)
        else:
            page, enter = window.target(hit)
            add(f"이 순간부터 열기 ({clock(seconds)})" + ("\tEnter" if seconds == enter else ""), partial(window.open_hit, hit, (page, seconds)))
            add("처음부터 열기", partial(window.open_hit, hit, (None, None)))
        add("폴더에서 보기\tCtrl+Enter", partial(window.reveal_hit, hit), reachable)
        menu.addSeparator()
        add(f"{'폴더' if folder else '파일'} 복사\tCtrl+C", partial(self.copy_file, hit), state not in (GONE, AWAY))
        add("경로 복사", partial(self.copy_path, hit))
        menu.aboutToHide.connect(self._menu_closed)
        return menu

    def _menu_closed(self) -> None:
        menu, self.menu = self.menu, None
        if menu is not None:
            menu.deleteLater()                   # 고른 일은 이 다음에 불린다. 그때까지는 살아 있다

    # 끌기

    def _mouse(self, view, kind, event) -> bool:
        if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
            self._press, self._dragged = None, False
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
        if state in (GONE, AWAY) or mime is None:
            self.tell(NOTES.get(state, "이 경로는 끌어다 놓을 수 없습니다. 복사해서 붙여 넣으세요."), seconds=TROUBLE_SECONDS)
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


_style = None


def _flat():
    global _style
    if _style is None:
        _style = QStyleFactory.create("Fusion")
    return _style
