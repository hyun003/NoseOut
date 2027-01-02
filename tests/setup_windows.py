"""설치·제거 창을 찾아 읽고 누르는 시험 도구. 화면이 없는 세션에서도 창은 만들어지므로 사진 없이 글과 단추만 본다."""

from __future__ import annotations

import ctypes
import re
import subprocess
import time

WM_NULL, WM_GETTEXT, WM_COMMAND, BM_GETCHECK, BM_CLICK, TDM_CLICK_BUTTON = 0x0, 0xD, 0x111, 0xF0, 0xF5, 0x400 + 102
OK, CANCEL, YES, NO = 1, 2, 6, 7
WIZARD, REMOVING, QUESTION, BOX = "TWizardForm", "TUninstallProgressForm", "TSetupForm", "#32770"


def user32():
    from ctypes import wintypes

    api = ctypes.WinDLL("user32")
    api.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM, wintypes.UINT, wintypes.UINT,
                                        ctypes.c_void_p]
    api.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
    api.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    for name in ("IsWindowEnabled", "IsWindow"):
        getattr(api, name).argtypes = [wintypes.HWND]
    api.GetWindowLongW.argtypes, api.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_int], [wintypes.HWND, wintypes.UINT]
    api.GetAncestor.restype = api.GetDesktopWindow.restype = wintypes.HWND
    api.GetWindowTextW.argtypes = api.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    return api


def found(parent: int = 0) -> list[int]:
    """맨 위의 창들, 또는 parent 안의 모든 창."""
    from ctypes import wintypes

    handles: list[int] = []
    kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    api = ctypes.WinDLL("user32")
    api.EnumChildWindows.argtypes = [wintypes.HWND, kind, wintypes.LPARAM]
    api.EnumChildWindows(parent, kind(lambda handle, _: bool(handles.append(handle)) or True), 0)
    return handles


class Window:
    def __init__(self, handle: int):
        self.handle, self.api = handle, user32()

    def _text(self, read) -> str:
        text = ctypes.create_unicode_buffer(2000)
        read(self.handle, text, 2000)
        return text.value

    @property
    def title(self) -> str:
        if "Edit" in self.kind:                # 다른 프로그램의 입력 칸에 적힌 글은 GetWindowText로 읽히지 않는다
            text, answer = ctypes.create_unicode_buffer(2000), ctypes.c_size_t()
            self.api.SendMessageTimeoutW(self.handle, WM_GETTEXT, 2000, ctypes.cast(text, ctypes.c_void_p).value, 2, 1000, ctypes.byref(answer))
            return text.value
        return self._text(self.api.GetWindowTextW)

    @property
    def kind(self) -> str:
        return self._text(self.api.GetClassNameW)

    @property
    def visible(self) -> bool:
        """화면이 없는 세션에서는 IsWindowVisible이 늘 거짓이어서, 창과 그 바깥 창들의 WS_VISIBLE을 직접 본다."""
        handle, desktop = self.handle, self.api.GetDesktopWindow()
        while handle and handle != desktop:
            if not self.api.GetWindowLongW(handle, -16) & 0x10000000:
                return False
            handle = self.api.GetAncestor(handle, 1)
        return True

    @property
    def enabled(self) -> bool:
        return bool(self.api.IsWindowEnabled(self.handle))

    @property
    def open(self) -> bool:
        return bool(self.api.IsWindow(self.handle))

    def ask(self, message: int, seconds: float = 1) -> int | None:
        """창이 대답한 값. 그 안에 대답하지 않으면(창이 멈춰 있으면) None."""
        answer = ctypes.c_size_t()
        return answer.value if self.api.SendMessageTimeoutW(self.handle, message, 0, 0, 2, int(seconds * 1000), ctypes.byref(answer)) else None

    @property
    def checked(self) -> bool:
        return self.ask(BM_GETCHECK) == 1

    @property
    def default(self) -> bool:
        """Enter를 누르면 눌리는 단추인가(BS_DEFPUSHBUTTON)."""
        return self.api.GetWindowLongW(self.handle, -16) & 0xF == 1

    @property
    def box(self) -> tuple[int, int, int, int]:
        """화면에서의 자리: 왼쪽, 위, 오른쪽, 아래."""
        box = (ctypes.c_long * 4)()
        self.api.GetWindowRect(ctypes.c_void_p(self.handle), box)
        return tuple(box)

    def covers(self, other: Window) -> bool:
        mine, its = self.box, other.box
        return mine[0] < its[2] and its[0] < mine[2] and mine[1] < its[3] and its[1] < mine[3]

    def parts(self) -> list[Window]:
        return [part for part in map(Window, found(self.handle)) if part.visible]

    def words(self) -> str:
        """창에 보이는 글 모두."""
        return "\n".join(part.title for part in self.parts())

    def part(self, words: str, *, button: bool = False) -> Window | None:
        """그 글이 적힌 단추나 글. 단축키 표시(&K)는 빼고 본다. 똑같은 것이 있으면 그것, 없으면 그 글이 든 것."""
        parts = [(re.sub(r"\(&.\)", "", part.title), part) for part in self.parts() if not button or "Text" not in part.kind]
        return next((part for title, part in parts if title == words), None) or next((part for title, part in parts if words in title), None)

    def press(self, words: str) -> None:
        part = self.part(words, button=True)              # 제목에도 "업데이트"라고 적혀 있다
        assert part, (words, self.words())
        part.api.PostMessageW(part.handle, BM_CLICK, 0, 0)

    def choose(self, *buttons: int) -> None:
        """Windows의 알림 창에서 그 번호의 단추를 누른다. 창이 다 만들어지기 전에 누른 것은 사라지므로 닫힐 때까지 누른다."""
        end = time.monotonic() + 20
        while self.open and time.monotonic() < end:
            for button in buttons:
                self.api.PostMessageW(self.handle, TDM_CLICK_BUTTON, button, 0)
                self.api.PostMessageW(self.handle, WM_COMMAND, button, 0)
            time.sleep(0.2)

    def confirm(self) -> None:
        """단추가 [확인] 하나뿐인 창을 닫는다. 그런 창에서는 그 단추의 번호가 취소(2)이기도 하다."""
        self.choose(OK, CANCEL)


def wait_window(title: str, *kinds: str, seconds: float = 60, but: tuple[int, ...] = ()) -> Window:
    """제목이 title로 시작하는 창이 뜰 때까지 기다린다. but은 이미 본 창이다."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for window in map(Window, found()):
            if window.handle not in but and window.visible and window.kind in kinds and window.title.startswith(title):
                return window
        time.sleep(0.05)
    raise AssertionError(f"창이 뜨지 않음: {title} {kinds}; " + str([(w.kind, w.title) for w in map(Window, found()) if w.visible and w.title]))


def end_windows(title: str) -> None:
    """시험이 도중에 실패해 남은 설치·제거 창의 프로세스를 끝낸다."""
    for window in map(Window, found()):
        if window.kind in (WIZARD, REMOVING, QUESTION, BOX) and window.title.startswith(title):
            process = ctypes.c_ulong()
            window.api.GetWindowThreadProcessId(window.handle, ctypes.byref(process))
            subprocess.run(["taskkill", "/F", "/PID", str(process.value)], capture_output=True)
