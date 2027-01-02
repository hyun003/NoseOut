"""진짜 Windows에서 쓰기: 클립보드에 넣은 것을 탐색기와 글 칸에 붙여 넣고, 진짜 키와 마우스로 메뉴를 열고 탐색기에 끌어다 놓는다.

쓰는 사람의 클립보드, 마우스, 키보드를 쓰므로 GitHub의 러너에서만 돈다(NOSEOUT_CLIPBOARD_TESTS=1). 쓰는 중인 PC에서는 켜지 않는다."""

import ctypes
import json
import os
import subprocess
import sys
import time
import warnings
from ctypes import wintypes
from pathlib import Path

import pytest

ON = os.environ.get("NOSEOUT_CLIPBOARD_TESTS") == "1"
if not ON and os.environ.get("GITHUB_ACTIONS"):
    raise RuntimeError("러너에서는 NOSEOUT_CLIPBOARD_TESTS=1로 돌린다: 조용히 건너뛰지 않는다")
pytestmark = pytest.mark.skipif(not ON, reason="진짜 클립보드와 마우스를 쓰는 시험은 러너에서만 돈다")

CHILD = Path(__file__).with_name("real_window.py")
ENV = {**os.environ, "QT_QPA_PLATFORM": "windows", "PYTHONIOENCODING": "utf-8"}
CONTROL, SHIFT, ESCAPE, APPS, F10, C = 0x11, 0x10, 0x1B, 0x5D, 0x79, 0x43
NAMES = ["보고서 최종 1.txt", "100% #1 [x] ;,+&'%20.txt", "바다 😀🏖️.txt", "각.txt"]


def until(ready, seconds: float = 15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if found := ready():
            return found
        time.sleep(0.05)
    return ready()


def put(kind: str, path) -> None:
    done = subprocess.run([sys.executable, str(CHILD), "--put", kind, str(path)], env=ENV, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr


def clipboard() -> dict:
    """Windows에 물은 것: 형식의 차례, 파일 목록, 글, 잘라내기인가. 넣은 프로세스는 이미 끝났다."""
    user, kernel, shell = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32"), ctypes.WinDLL("shell32")
    user.GetClipboardData.restype, kernel.GlobalLock.restype = wintypes.HANDLE, ctypes.c_void_p
    kernel.GlobalLock.argtypes = kernel.GlobalUnlock.argtypes = [wintypes.HANDLE]
    shell.DragQueryFileW.argtypes = [wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    assert until(lambda: user.OpenClipboard(None))
    try:
        kinds, kind = [], 0
        while kind := user.EnumClipboardFormats(kind):
            kinds.append(kind)
        out = {"kinds": kinds, "files": [], "text": None, "effect": None}
        if files := user.GetClipboardData(15):
            for i in range(shell.DragQueryFileW(files, 0xFFFFFFFF, None, 0)):
                name = ctypes.create_unicode_buffer(shell.DragQueryFileW(files, i, None, 0) + 1)
                shell.DragQueryFileW(files, i, name, len(name))
                out["files"].append(name.value)
        if text := user.GetClipboardData(13):
            out["text"] = ctypes.wstring_at(kernel.GlobalLock(text))
            kernel.GlobalUnlock(text)
        if effect := user.GetClipboardData(user.RegisterClipboardFormatW("Preferred DropEffect")):
            out["effect"] = ctypes.c_uint32.from_address(kernel.GlobalLock(effect)).value
            kernel.GlobalUnlock(effect)
        return out
    finally:
        user.CloseClipboard()


def paste_in_explorer(folder: Path, name: str) -> Path:
    """탐색기의 붙여넣기. 복사가 끝날 때까지 기다린다."""
    script = ("$f = (New-Object -ComObject Shell.Application).NameSpace($env:INTO).Self; $f.InvokeVerb('paste'); "
              "$end = (Get-Date).AddSeconds(20); "
              "while ((Get-Date) -lt $end -and -not (Get-ChildItem -LiteralPath $env:INTO)) { [Threading.Thread]::Sleep(100) }; [Threading.Thread]::Sleep(300)")
    subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", script], env={**os.environ, "INTO": str(folder)}, timeout=60)
    return folder / name


@pytest.fixture
def folders(tmp_path):
    (tmp_path / "에서").mkdir()
    (tmp_path / "으로").mkdir()
    return tmp_path / "에서", tmp_path / "으로"


@pytest.mark.parametrize("name", NAMES)
def test_explorer_pastes_a_copy_and_a_text_box_gets_the_path(folders, name):
    source, into = folders
    path = source / name
    path.write_text("얼룩말 " + name, encoding="utf-8")
    put("file", path)
    found = clipboard()
    assert found["files"] == [str(path)] and found["text"] == str(path) and found["effect"] == 1 and found["kinds"][0] == 15, found
    pasted = paste_in_explorer(into, name)
    assert pasted.read_text(encoding="utf-8") == "얼룩말 " + name
    assert path.exists()                             # 잘라내기가 아니다
    assert text_box() == str(path)


def text_box() -> str:
    """Windows의 글 칸에 붙여 넣는다."""
    user = ctypes.WinDLL("user32")
    user.CreateWindowExW.restype = wintypes.HWND
    user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]
    box = wintypes.HWND(user.CreateWindowExW(0, "EDIT", None, 0x0080, 0, 0, 200, 30, None, None, None, None))
    assert box
    try:
        user.SendMessageW(box, 0x0302, 0, None)      # WM_PASTE
        text = ctypes.create_unicode_buffer(2000)
        user.SendMessageW(box, 0x000D, len(text), ctypes.cast(text, ctypes.c_void_p))
        return text.value
    finally:
        user.DestroyWindow(box)


def test_a_folder_a_network_path_and_only_the_path(folders):
    source, into = folders
    (source / "안").mkdir()
    (source / "안" / "가.txt").write_text("x")
    put("file", source / "안")
    assert (paste_in_explorer(into, "안") / "가.txt").exists() and (source / "안" / "가.txt").exists()
    put("text", source / "안")
    found = clipboard()
    assert found["files"] == [] and found["text"] == str(source / "안") == text_box()

    shared = Path(rf"\\localhost\{source.drive[0]}$") / source.relative_to(source.anchor) / "안" / "가.txt"
    if not shared.exists():
        pytest.fail("러너에서 관리용 공유를 열 수 없다")
    put("file", shared)
    (into / "안" / "가.txt").unlink()
    assert clipboard()["files"] == [str(shared)] and paste_in_explorer(into / "안", "가.txt").exists()


def test_a_path_longer_than_260(folders):
    source, into = folders
    deep = source / ("긴 이름 " + "가" * 90) / ("나" * 100)
    os.makedirs("\\\\?\\" + str(deep))
    path = deep / "끝.txt"
    Path("\\\\?\\" + str(path)).write_text("얼룩말", encoding="utf-8")
    assert len(str(path)) > 260
    put("file", path)
    found = clipboard()
    assert found["files"] == [str(path)] and found["text"] == str(path) == text_box()
    pasted = paste_in_explorer(into, "끝.txt")
    # 받는 쪽의 일이라 맞고 틀림을 정하지 않는다. 통과한 시험에서도 로그에 남게 경고로 적는다
    warnings.warn(f"탐색기가 긴 경로를 붙여 넣었다: {pasted.exists()}", stacklevel=1)


# 진짜 창, 키, 마우스


class Mouse(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("extra", ctypes.c_size_t)]


class Key(ctypes.Structure):
    _fields_ = [("code", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class Either(ctypes.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("of", Either)]


def send(one: Input) -> None:
    assert ctypes.WinDLL("user32").SendInput(1, ctypes.byref(one), ctypes.sizeof(one)) == 1
    time.sleep(0.03)


def key(code: int, down: bool) -> None:
    send(Input(1, Either(key=Key(code, 0, (0 if down else 2) | (1 if code == APPS else 0), 0, 0))))


def press(*codes: int) -> None:
    for code in codes:
        key(code, True)
    for code in reversed(codes):
        key(code, False)


def point(x: float, y: float, flags: int = 0) -> None:
    user = ctypes.WinDLL("user32")
    width, height = user.GetSystemMetrics(0), user.GetSystemMetrics(1)
    send(Input(0, Either(mouse=Mouse(round(x * 65536 / width) + 1, round(y * 65536 / height) + 1, 0, 0x8001 | flags, 0, 0))))


def drag(start, end, drop: bool = True, held: int = 0) -> None:
    point(*start)
    point(*start, flags=2)
    for i in range(1, 21):
        point(start[0] + (end[0] - start[0]) * i / 20, start[1] + (end[1] - start[1]) * i / 20)
    if held:
        key(held, True)
    for i in range(6):                               # 받는 쪽이 대답할 시간
        point(end[0] + i % 2 * 3, end[1])
        time.sleep(0.1)
    if not drop:
        press(ESCAPE)
        time.sleep(0.3)
    point(*end, flags=4)
    if held:
        time.sleep(0.3)
        key(held, False)


class Real:
    def __init__(self, folder: Path, paths: list[Path]):
        self.state, self.stop = folder / "state.json", folder / "stop"
        self.out = open(folder / "child.txt", "w+", encoding="utf-8")
        self.process = subprocess.Popen([sys.executable, str(CHILD), str(self.state), str(self.stop), *map(str, paths)], env=ENV, stdout=self.out,
                                        stderr=subprocess.STDOUT)
        assert until(lambda: self.state.exists() and self.now()["active"] and self.now()["focus"], 40), self.trouble()

    def now(self) -> dict:
        for _ in range(50):
            try:
                return json.loads(self.state.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                time.sleep(0.02)
        raise AssertionError(self.trouble())

    def until(self, ready, seconds: float = 10) -> dict:
        until(lambda: ready(self.now()), seconds)
        now = self.now()
        assert ready(now), (now, self.trouble())
        return now

    def trouble(self) -> str:
        self.out.flush()
        return Path(self.out.name).read_text(encoding="utf-8")

    def close(self) -> None:
        self.stop.write_text("")
        try:
            assert self.process.wait(30) == 0, self.trouble()
        finally:
            self.process.kill()
            self.out.close()


@pytest.fixture
def real(tmp_path, folders):
    paths = []
    for name in NAMES[:3]:
        path = folders[0] / name
        path.write_text("얼룩말 " + name, encoding="utf-8")
        paths.append(path)
    one = Real(tmp_path, paths)
    one.paths = paths
    yield one
    one.close()


def test_real_keys_copy_and_open_the_menu(real):
    put("text", "전에 있던 것")
    press(CONTROL, C)
    now = real.until(lambda now: now["told"])
    assert NAMES[0] in now["told"] and clipboard()["files"] == [str(real.paths[0])]
    press(0x28)                                       # ↓: 고르고 미리보기를 연다
    real.until(lambda now: now["touched"])
    for keys in ((APPS,), (SHIFT, F10)):
        press(*keys)
        now = real.until(lambda now: now["menu"])
        assert now["menu"][-1] == "경로 복사"
        press(ESCAPE)
        now = real.until(lambda now: now["menu"] is None)
        assert now["visible"] and now["expanded"]
    point(*real.now()["rows"][1])
    for flags in (8, 16):                             # 오른쪽 단추
        point(*real.now()["rows"][1], flags=flags)
    now = real.until(lambda now: now["menu"])
    assert now["chosen"] == str(real.paths[1])
    press(0x26)                                       # ↑: 맨 아래의 '경로 복사'
    press(0x0D)
    real.until(lambda now: now["told"].startswith("경로를"))
    found = clipboard()
    assert found["text"] == str(real.paths[1]) and found["files"] == [] and real.now()["used"] == []


@pytest.fixture
def explorer(folders):
    """받을 폴더를 연 탐색기 창. 그 안의 빈 곳."""
    user = ctypes.WinDLL("user32")
    user.FindWindowW.restype, user.FindWindowW.argtypes = wintypes.HWND, [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    subprocess.Popen(["explorer.exe", str(folders[1])])
    window = until(lambda: user.FindWindowW("CabinetWClass", None), 30)
    assert window, "탐색기 창이 열리지 않았다"
    time.sleep(2)
    user.SetWindowPos(window, None, 530, 20, 480, 680, 0x0004)
    time.sleep(1)
    yield 530 + 330, 20 + 450
    user.PostMessageW(window, 0x0010, 0, 0)


@pytest.mark.parametrize("held", [0, SHIFT, CONTROL], ids=["plain", "shift means move", "ctrl"])
def test_a_row_dropped_on_explorer_is_copied_and_never_moved(explorer, folders, real, held):
    drag(real.now()["rows"][2], explorer, held=held)
    went = folders[1] / NAMES[2]
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    copied = until(went.exists, 10)
    assert real.paths[2].read_text(encoding="utf-8") == "얼룩말 " + NAMES[2]              # 원본은 늘 남는다
    assert copied or held == SHIFT, now                # 옮기기만 하겠다는 것이면 받지 않아도 된다
    assert now["visible"] and not now["expanded"] and now["chosen"] == str(real.paths[2])


def test_escape_while_dragging_changes_nothing(explorer, folders, real):
    drag(real.now()["rows"][1], explorer, drop=False)
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    time.sleep(0.5)
    assert now["visible"] and not list(folders[1].iterdir()) and real.now()["visible"] and not real.now()["expanded"]


def test_dropping_on_the_window_itself_changes_nothing(folders, real):
    rows = real.now()["rows"]
    drag(rows[2], (rows[0][0], rows[0][1] - 60))
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    assert now["visible"] and not now["expanded"] and not now["capture"] and now["text"] == "얼룩말"
