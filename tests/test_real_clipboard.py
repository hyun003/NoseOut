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
CONTROL, SHIFT, ALT, ESCAPE, APPS, F10, INSERT, C = 0x11, 0x10, 0x12, 0x1B, 0x5D, 0x79, 0x2D, 0x43
FOLDER = "안 폴더"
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


@pytest.mark.parametrize("name", ["aux.c", "con.txt"])
def test_a_reserved_name_that_windows_reads_as_a_file(folders, name):
    """Windows 11은 이 이름을 보통 파일로 읽어 그대로 넘긴다. 다른 것이 가면 안 된다."""
    from noseout import uses

    source, into = folders
    path = source / name
    path.write_text("얼룩말", encoding="utf-8")
    assert uses.condition(str(path)) == ""
    put("file", path)
    assert clipboard()["files"] == [str(path)]
    pasted = paste_in_explorer(into, name)
    there = [one.name for one in into.iterdir()]
    assert there == [name] and pasted.read_text(encoding="utf-8") == "얼룩말" or not there
    warnings.warn(f"탐색기가 {name}을 붙여 넣었다: {bool(there)}", stacklevel=1)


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
    send(Input(1, Either(key=Key(code, 0, (0 if down else 2) | (1 if code in (APPS, INSERT) else 0), 0, 0))))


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

    def do(self, what: str) -> None:
        part = self.state.with_name("do.part")
        part.write_text(what, encoding="utf-8")
        os.replace(part, self.state.with_name("do"))
        assert until(lambda: not self.state.with_name("do").exists()), self.trouble()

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
    (folders[0] / FOLDER).mkdir()
    (folders[0] / FOLDER / "가.txt").write_text("얼룩말", encoding="utf-8")
    paths.append(folders[0] / FOLDER)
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


def right_button(at, *flags) -> None:
    for flag in flags or (8, 16):                     # 누름, 놓음
        point(*at, flags=flag)


@pytest.mark.parametrize("second", [C, INSERT], ids=["ctrl+c", "ctrl+insert"])
def test_the_copy_key_works_in_the_open_menu(real, second):
    put("text", "전에 있던 것")
    right_button(real.now()["rows"][1])
    real.until(lambda now: now["menu"])
    press(CONTROL, second)
    now = real.until(lambda now: now["menu"] is None and now["told"])
    assert clipboard()["files"] == [str(real.paths[1])] and now["visible"] and NAMES[1] in now["told"]


def test_the_menu_is_of_the_row_that_was_pressed(real):
    """단추를 누르고 있는 동안 같은 결과가 거꾸로 다시 온다."""
    at = real.now()["rows"][0]
    point(*at)
    right_button(at, 8)
    real.do("again")
    real.until(lambda now: now["first"] == str(real.paths[-1]))
    right_button(at, 16)
    now = real.until(lambda now: now["menu"])
    assert now["chosen"] == str(real.paths[0])
    press(CONTROL, C)
    real.until(lambda now: now["menu"] is None and now["told"])
    assert clipboard()["files"] == [str(real.paths[0])]


def test_calling_the_window_while_the_menu_is_open(real):
    right_button(real.now()["rows"][1])
    real.until(lambda now: now["menu"])
    real.do("summon")
    now = real.until(lambda now: now["menu"] is None and now["active"] and now["focus"])
    assert now["visible"]
    press(CONTROL, C)                                 # 검색 칸의 글이 골라져 있다: 글이 먼저다
    assert until(lambda: clipboard()["text"] == "얼룩말") and clipboard()["files"] == []


def user32():
    user = ctypes.WinDLL("user32")
    user.FindWindowExW.restype = user.WindowFromPoint.restype = user.GetAncestor.restype = user.GetForegroundWindow.restype = wintypes.HWND
    user.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.WindowFromPoint.argtypes, user.GetAncestor.argtypes = [wintypes.POINT], [wintypes.HWND, wintypes.UINT]
    user.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, *[ctypes.c_int] * 4, wintypes.UINT]
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    return user


def explorers() -> set[int]:
    user, out, one = user32(), set(), None
    while one := user.FindWindowExW(None, one, "CabinetWClass", None):
        out.add(one)
    return out


class Explorer:
    """`what`을 연 탐색기 창. `middle`은 그 안의 빈 곳이다."""

    def __init__(self, what: str):
        before = explorers()
        subprocess.Popen(["explorer.exe", what])
        new = until(lambda: explorers() - before, 30)
        assert new, "탐색기 창이 열리지 않았다"
        self.window = new.pop()
        time.sleep(2)
        user32().SetWindowPos(self.window, None, 530, 20, 480, 680, 0x0004)
        time.sleep(1)
        self.middle = 530 + 330, 20 + 450

    def under_the_middle(self) -> bool:
        user = user32()
        return user.GetAncestor(user.WindowFromPoint(wintypes.POINT(*self.middle)), 2) == self.window

    def close(self) -> None:
        user32().PostMessageW(self.window, 0x0010, 0, 0)
        until(lambda: self.window not in explorers(), 10)


@pytest.fixture
def explorer(folders):
    """받을 폴더를 연 탐색기 창."""
    one = Explorer(str(folders[1]))
    yield one
    one.close()


@pytest.fixture
def bin_():
    """휴지통을 연 탐색기 창. 바탕 화면의 휴지통과 같은 곳이 받는다."""
    one = Explorer("shell:RecycleBinFolder")
    yield one
    one.close()


@pytest.mark.parametrize("held", [0, SHIFT, CONTROL, ALT], ids=["plain", "shift means move", "ctrl", "alt means link"])
def test_a_row_dropped_on_explorer_is_copied_and_never_moved(explorer, folders, real, held):
    assert explorer.under_the_middle()
    drag(real.now()["rows"][2], explorer.middle, held=held)
    went = folders[1] / NAMES[2]
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    copied = until(went.exists, 10 if held in (0, CONTROL) else 3)
    assert real.paths[2].read_text(encoding="utf-8") == "얼룩말 " + NAMES[2]              # 원본은 늘 남는다
    assert copied or held in (SHIFT, ALT), now         # 옮기거나 바로 가기를 만들겠다는 것이면 받지 않아도 된다
    assert [one.name for one in folders[1].iterdir()] == ([went.name] if copied else []), now       # 바로 가기는 생기지 않는다
    assert now["visible"] and not now["expanded"] and now["chosen"] == str(real.paths[2])


def test_a_folder_dropped_on_explorer_is_copied_with_what_is_in_it(explorer, folders, real):
    drag(real.now()["rows"][3], explorer.middle)
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    assert until((folders[1] / FOLDER / "가.txt").exists, 10), now
    assert (real.paths[3] / "가.txt").read_text(encoding="utf-8") == "얼룩말"


@pytest.mark.parametrize("held", [0, SHIFT], ids=["plain", "shift means move"])
@pytest.mark.parametrize("row", [2, 3], ids=["file", "folder"])
def test_nothing_dropped_on_the_recycle_bin_goes_into_it(bin_, real, row, held):
    assert bin_.under_the_middle()
    drag(real.now()["rows"][row], bin_.middle, held=held)
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    time.sleep(2)
    left = real.paths[2] if row == 2 else real.paths[3] / "가.txt"
    assert left.read_text(encoding="utf-8").startswith("얼룩말") and now["visible"], now
    warnings.warn(f"휴지통의 답: {now['answers']}", stacklevel=1)


def test_going_to_another_program_closes_the_menu(explorer, real):
    right_button(real.now()["rows"][1])
    real.until(lambda now: now["menu"])
    real.do(f"front {explorer.window}")
    now = real.until(lambda now: now["menu"] is None)
    assert user32().GetForegroundWindow() == explorer.window and now["visible"] and not now["active"], now


def test_escape_while_dragging_changes_nothing(explorer, folders, real):
    drag(real.now()["rows"][1], explorer.middle, drop=False)
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    time.sleep(0.5)
    assert now["visible"] and not list(folders[1].iterdir()) and real.now()["visible"] and not real.now()["expanded"]


def test_dropping_on_the_window_itself_changes_nothing(folders, real):
    rows = real.now()["rows"]
    drag(rows[2], (rows[0][0], rows[0][1] - 60))
    now = real.until(lambda now: now["drags"] == 1 and not now["dragging"])
    assert now["visible"] and not now["expanded"] and not now["capture"] and now["text"] == "얼룩말"
