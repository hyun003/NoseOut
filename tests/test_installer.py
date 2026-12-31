"""설치 파일(installer/noseout.iss)의 설치·업데이트·제거.

실제로 설치하고 제거하는 시험은 NOSEOUT_INSTALLER_TESTS=1일 때만 돈다. 작은 가짜 앱을 'NoseOutTest'라는 다른 이름으로 설치하므로
이 PC의 NoseOut, 설정(%LOCALAPPDATA%\\NoseOut), 시작 항목은 건드리지 않는다. 앞의 시험들은 파일만 읽는다.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time

import pytest

from noseout import runtime_setup, workdir

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "installer" / "noseout.iss").read_text(encoding="utf-8")
# 이름을 다르게 주면 여러 묶음으로 나눠 동시에 돌릴 수 있다(--basetemp도 다르게).
APP = "NoseOutTest" + os.environ.get("NOSEOUT_INSTALLER_NAME", "")


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def constant(name: str) -> str:
    """[Code]의 문자열 상수(여러 줄에 나눠 적은 것 포함)."""
    found = re.search(rf"\b{name} = ((?:'[^']*'[\s+]*)+);", SCRIPT)
    return "".join(re.findall(r"'([^']*)'", found[1]))


# ---------------------------------------------------------------- 파일만 읽는 시험


def test_version_is_written_in_one_place():
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    assert re.fullmatch(r"\d+\.\d+\.\d+", version)
    build = load("build_exe")
    assert build.VERSION == version
    assert f"'FileVersion', '{version}'" in build.version_resource(version)
    assert version not in SCRIPT
    sources = json.loads((ROOT / "licenses" / "corresponding-sources.json").read_text(encoding="utf-8"))
    assert sources["archive"] == f"NoseOut-{version}-corresponding-sources.zip"


def test_removing_settings_covers_every_file_the_app_creates():
    """설정을 지우고 제거하면 앱이 설정 폴더에 만드는 파일이 남지 않아야 한다."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "noseout").glob("*.py"))
    names = set(re.findall(r'(?:base|home|home\(\)) / "([\w-]+\.[\w.-]+)"', source))
    assert {"index.sqlite", "code.sqlite", "names.sqlite", "settings.json", "app.log", "app.lock",
            "startup-error.log"} <= names
    names |= {f"{name}{end}" for name in names if name.endswith(".sqlite") for end in ("-wal", "-shm")}
    names |= {"index.sqlite.reading", "code.sqlite.reading", "app.log.1", "app.log.2", "settings.json.bad",
              "settings.json.bad-2", "settings.json.ab12cd.tmp"}
    patterns = constant("DataFiles").split("|")
    assert {n for n in names if not any(fnmatch.fnmatchcase(n, p) for p in patterns)} == set()


def test_removing_settings_knows_the_working_folders():
    kinds = re.search(r"Kinds := \[(.+)\];", SCRIPT)[1]
    assert set(re.findall(r"'(\w+)'", kinds)) == set(workdir.FILES)
    patterns = constant("WorkFiles").split("|")
    for name in (workdir.MARK, "0" * 32 + ".wav", f"frame-{'0' * 32}-000100.jpg", "page-12.png", "control.png", "control.wav"):
        assert any(fnmatch.fnmatchcase(name, p) for p in patterns), name


def test_runtime_rule_is_the_same_as_the_app():
    names = re.search(r"Names := \[(.+)\];", SCRIPT)[1]
    assert tuple(re.findall(r"'([^']+)'", names)) == runtime_setup.REQUIRED
    assert SCRIPT.count("(14 shl 16) or 44") == 2 and runtime_setup.MIN_VERSION == (14, 44)


def test_downloaded_parts_match_the_removal_rules():
    """제거할 때 지우는 부품의 이름이 실제로 받는 것과 맞는가."""
    ffmpeg = json.loads((ROOT / "licenses" / "ffmpeg-download.json").read_text(encoding="utf-8"))
    speech = json.loads((ROOT / "licenses" / "transcribe-download.json").read_text(encoding="utf-8"))
    assert fnmatch.fnmatchcase(ffmpeg["archive_root"], "ffmpeg-*") and "'ffmpeg-*'" in SCRIPT
    assert fnmatch.fnmatchcase(speech["engine"]["folder"], "transcribe-*") and "'transcribe-*'" in SCRIPT
    assert fnmatch.fnmatchcase(speech["model"]["file"], "koasr-nano-*.gguf") and "'koasr-nano-*.gguf'" in SCRIPT
    for library in speech["engine"]["libraries"]:
        assert re.fullmatch(r"ggml\.dll|ggml-.*\.dll|transcribe\.dll", library["file"])
    for name in speech["engine"]["licenses"]:
        assert re.fullmatch(r"licenses/(ggml/|src/third_party/[^/]+/)?LICENSE", name)


def make_public(folder: Path) -> Path:
    for name in ("NoseOut.exe", "runtime-setup.json", "_internal/numpy.libs/x.dll", "licenses/a.txt",
                 "models/embeddinggemma-2-Q8_0.gguf", "vendor/llama/llama-server.exe"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    return folder


@pytest.mark.parametrize("extra", [
    "vendor/ffmpeg/ffmpeg-n8/bin/ffmpeg.exe", "vendor/transcribe/t/ggml.dll", "models/koasr-nano-450m.gguf",
    "_internal/numpy.libs/msvcp140-0123abcd.dll", "_internal/pillow_heif/x.pyd", "내 문서/a.txt",
])
def test_only_a_fresh_public_folder_goes_into_the_installer(tmp_path, extra):
    build = load("build_installer")
    bundle = make_public(tmp_path / "NoseOut")
    build.check_bundle(bundle)
    (bundle / extra).parent.mkdir(parents=True, exist_ok=True)
    (bundle / extra).write_bytes(b"x")
    with pytest.raises(SystemExit):
        build.check_bundle(bundle)


def test_personal_folder_does_not_go_into_the_installer(tmp_path):
    bundle = make_public(tmp_path / "NoseOut")
    (bundle / "runtime-setup.json").unlink()
    with pytest.raises(SystemExit):
        load("build_installer").check_bundle(bundle)


def test_list_has_every_file_with_its_size(tmp_path):
    bundle = make_public(tmp_path / "NoseOut")
    (bundle / "받아쓰기 다운로드.ps1").write_bytes(b"12345")
    total = load("build_installer").write_list(bundle, tmp_path / "list.txt", "1.2.3")
    lines = (tmp_path / "list.txt").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "NoseOut|1.2.3" and "5|받아쓰기 다운로드.ps1" in lines
    assert r"1|vendor\llama\llama-server.exe" in lines
    assert len(lines) == 8 and total == 11


# ---------------------------------------------------------------- 실제로 설치하는 시험

installs = pytest.mark.skipif(os.environ.get("NOSEOUT_INSTALLER_TESTS") != "1",
                              reason="NOSEOUT_INSTALLER_TESTS=1일 때만 가짜 앱을 실제로 설치한다")
LOCAL = Path(os.environ.get("LOCALAPPDATA", "."))
DATA = LOCAL / APP
DEFAULT = LOCAL / "Programs" / APP
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}_is1"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
FFMPEG = "vendor/ffmpeg/ffmpeg-n8.1.3-9-g29e619e767-win64-lgpl-8.1"
SPEECH = "vendor/transcribe/transcribe-0.6.0-windows-x86_64-cpu"
DOWNLOADED = [f"{FFMPEG}/bin/ffmpeg.exe", f"{FFMPEG}/bin/ffprobe.exe", f"{FFMPEG}/doc/ffmpeg.html", f"{FFMPEG}/doc/default.css",
              f"{FFMPEG}/presets/libvpx-720p.ffpreset", f"{FFMPEG}/LICENSE.txt", f"{SPEECH}/ggml.dll", f"{SPEECH}/ggml-base.dll",
              f"{SPEECH}/transcribe.dll", f"{SPEECH}/licenses/LICENSE", f"{SPEECH}/licenses/ggml/LICENSE",
              f"{SPEECH}/licenses/src/third_party/miniz/LICENSE", "models/koasr-nano-450m-v5.1.3-Q8_0.gguf"]
ALIAS = "_internal/numpy.libs/msvcp140-0123abcd.dll"
KILLED = 99


def registry(path: str, name: str):
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return None


def set_registry(path: str, name: str, value) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, path) as key:
        if value is None:
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        else:
            winreg.SetValueEx(key, name, 0, winreg.REG_BINARY if isinstance(value, bytes) else winreg.REG_SZ, value)


def powershell(command: str) -> str:
    done = subprocess.run(["powershell", "-NoProfile", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8;" + command],
                          capture_output=True, encoding="utf-8", check=True)
    return done.stdout.strip()


SHORTCUTS = {"start": 0x02, "desktop": 0x10}     # CSIDL_PROGRAMS, CSIDL_DESKTOPDIRECTORY


def shortcut(where: str) -> Path:
    import ctypes

    folder = ctypes.create_unicode_buffer(260)
    assert ctypes.windll.shell32.SHGetFolderPathW(None, SHORTCUTS[where], None, 0, folder) == 0
    return Path(folder.value) / f"{APP}.lnk"


def target_of(link: Path) -> str:
    return powershell(f"(New-Object -ComObject WScript.Shell).CreateShortcut('{link}').TargetPath")


def tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def put(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, encoding="utf-8")


def until(condition, seconds: float = 20) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.1)
    return False


class Kit:
    """시험용 설치 파일들과, 그것으로 설치하고 제거하는 방법."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.build = load("build_installer")
        self.iscc = self.build.compiler(ROOT / ".tmp" / "tools")
        self.icon = load("build_exe").make_icon(folder)
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        self.exe = folder / f"{APP}.exe"
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", f"/out:{self.exe}",
                        str(ROOT / "tests" / "installer_app.cs")], check=True)
        self.old = self.bundle("0.1.0", "_internal/only-in-old.dll", "licenses/old/notice.txt", "removed.txt", "models/old.gguf")
        self.new = self.bundle("0.2.0", "_internal/only-in-new.dll", "added.txt", "사용법.txt")
        # 받는 주소를 닿지 않는 곳으로 바꿔, 런타임이 있는 PC에서도 인터넷 없는 상황을 시험한다.
        nowhere = {"RuntimeUrl": "https://127.0.0.1:9/vc_redist.x64.exe"}
        self.setup_old = self.compile(self.old, "old", "0.1.0", **nowhere)
        self.setup_new = self.compile(self.new, "new", "0.2.0", **nowhere)
        self.setup_huge = self.compile(self.new, "huge", "0.2.0", NeedBytes=10**15, **nowhere)

    def bundle(self, version: str, *extra: str) -> Path:
        folder = self.folder / f"bundle-{version}"
        put(folder, "LICENSE", "_internal/app.dll", "_internal/numpy.libs/x.dll", "licenses/common.txt", "models/a.gguf", *extra)
        (folder / "_internal/version.txt").write_text(version)
        (folder / "models/a.gguf").write_bytes(version.encode() * 2_400_000)     # 12 MB: 푸는 도중에 끊어 볼 수 있는 크기
        for name in (f"{APP}.exe", "vendor/llama/llama-server.exe"):
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.exe, folder / name)
        return folder

    def compile(self, bundle: Path, name: str, version: str, **defines) -> Path:
        return self.build.compile_installer(self.iscc, bundle, self.folder, name, self.icon, version, "none",
                                            app=APP, AppExe=f"{APP}.exe", Testing=1, **defines)

    def run(self, setup: Path, *args: str, folder: Path | None = None) -> int:
        self.log = self.folder / "setup.log"
        self.log.unlink(missing_ok=True)
        command = [str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", f"/LOG={self.log}", *args]
        if folder:
            command.append(f"/DIR={folder}")
        return subprocess.run(command, timeout=180).returncode

    def install(self, setup: Path, *args: str, folder: Path | None = None) -> None:
        code = self.run(setup, *args, folder=folder)
        assert code == 0, self.log.read_text(encoding="utf-8", errors="replace")[-6000:]

    def uninstall(self, folder: Path, *args: str) -> int:
        """제거 프로그램은 자기 복사본을 띄우고 먼저 끝나므로, 등록이 사라질 때까지 기다린다."""
        code = subprocess.run([str(folder / "uninstall/unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                               f"/LOG={self.folder / 'uninstall.log'}", *args], timeout=180).returncode
        if code == 0:
            assert until(lambda: registry(UNINSTALL_KEY, "DisplayName") is None)
            until(lambda: not (folder / "uninstall").exists())
        return code

    def is_exactly(self, folder: Path, bundle: Path, *others: str) -> None:
        """설치 폴더에 그 버전의 파일과 others만 있는가."""
        found = tree(folder)
        expected = tree(bundle)
        own = {name for name in found if name.startswith("uninstall/")} | {"installed-files.txt"}
        assert own >= {"uninstall/unins000.exe", "uninstall/unins000.dat"}
        assert set(found) - own == set(expected) | set(others)
        assert {name: found[name] for name in expected} == expected
        assert not (folder / ".setup").exists()


def clean() -> None:
    for name in (f"{APP}.exe",):
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)
    for path in (DATA, DEFAULT):
        shutil.rmtree(path, ignore_errors=True)
    for where in SHORTCUTS:
        shortcut(where).unlink(missing_ok=True)
    set_registry(RUN_KEY, APP, None)
    set_registry(APPROVED_KEY, APP, None)
    subprocess.run(["reg", "delete", rf"HKCU\{UNINSTALL_KEY}", "/f"], capture_output=True)


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    return Kit(tmp_path_factory.mktemp("installer"))


@pytest.fixture
def place(tmp_path):
    """한글과 빈칸이 든 설치 폴더. 시험이 만든 것은 앞뒤로 지운다."""
    clean()
    yield tmp_path / "홍 길동" / "새 폴더 (1)"
    clean()


@pytest.fixture
def running():
    """가짜 앱을 띄우고 시험이 끝나면 직접 띄운 것만 끝낸다."""
    started = []

    def start(exe: Path, *args: str) -> subprocess.Popen:
        process = subprocess.Popen([str(exe), *args])
        started.append(process)
        if exe.stem == APP:
            assert until(lambda: (DATA / "app.lock").exists() and (DATA / "app.lock").stat().st_size)
        return process

    yield start
    for process in started:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)


@installs
def test_install_then_remove_leaves_nothing_but_settings(kit, place):
    put(DATA, "settings.json", "index.sqlite")
    kit.install(kit.setup_new)
    kit.is_exactly(DEFAULT, kit.new)
    assert registry(UNINSTALL_KEY, "DisplayName") == APP and registry(UNINSTALL_KEY, "DisplayVersion") == "0.2.0"
    assert Path(target_of(shortcut("start"))) == DEFAULT / f"{APP}.exe"
    assert not shortcut("desktop").exists()

    assert kit.uninstall(DEFAULT) == 0
    assert not DEFAULT.exists() and not shortcut("start").exists()
    assert sorted(tree(DATA)) == ["index.sqlite", "settings.json"]


@installs
def test_desktop_shortcut_is_made_only_when_chosen_and_survives_updates(kit, place):
    kit.install(kit.setup_old, "/DESKTOPICON=1", folder=place)
    assert Path(target_of(shortcut("desktop"))) == place / f"{APP}.exe"
    kit.install(kit.setup_new)
    assert shortcut("desktop").exists()
    shortcut("desktop").unlink()
    kit.install(kit.setup_new)
    assert not shortcut("desktop").exists()          # 사용자가 지운 바로 가기를 다시 만들지 않는다
    assert kit.uninstall(place) == 0
    assert not shortcut("desktop").exists() and not place.exists()


@installs
def test_update_replaces_the_old_version_and_keeps_everything_else(kit, place):
    kit.install(kit.setup_old, folder=place)
    kit.is_exactly(place, kit.old)
    put(DATA, "settings.json", "index.sqlite")
    put(place, *DOWNLOADED, ALIAS, "내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt", "added.txt")

    kit.install(kit.setup_new)                       # 폴더를 주지 않아도 설치한 곳을 찾는다
    # 옛 버전의 파일과 런타임 사본은 없어지고, 받은 부품과 직접 넣은 파일은 남는다. 새 버전과 이름이 겹치면 이름을 바꿔 남긴다.
    kit.is_exactly(place, kit.new, *DOWNLOADED, "내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt", "added.txt.이전")
    assert (place / "added.txt.이전").read_text(encoding="utf-8") == "added.txt"
    assert registry(UNINSTALL_KEY, "DisplayVersion") == "0.2.0"
    assert sorted(tree(DATA)) == ["index.sqlite", "settings.json"]

    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {"내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt", "added.txt.이전"}


@installs
def test_folder_with_other_files_is_refused(kit, place):
    put(place, "사진.jpg", "NoseOut.exe")
    assert kit.run(kit.setup_new, folder=place) != 0
    assert set(tree(place)) == {"사진.jpg", "NoseOut.exe"}
    assert registry(UNINSTALL_KEY, "DisplayName") is None


@installs
def test_existing_empty_folder_is_used_and_removed(kit, place):
    place.mkdir(parents=True)
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place) == 0
    assert not place.exists()


@installs
def test_not_enough_space_stops_before_anything_changes(kit, place):
    assert kit.run(kit.setup_huge, folder=place) != 0
    assert not place.exists()
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_huge) != 0
    kit.is_exactly(place, kit.old)


@installs
def test_running_app_is_not_touched_without_permission(kit, place, running):
    kit.install(kit.setup_old, folder=place)
    app = running(place / f"{APP}.exe")
    assert kit.run(kit.setup_new) != 0
    assert app.poll() is None
    kit.is_exactly(place, kit.old)
    assert kit.uninstall(place) != 0
    assert app.poll() is None
    kit.is_exactly(place, kit.old)


@installs
def test_running_app_is_closed_the_normal_way_then_updated(kit, place, running):
    kit.install(kit.setup_old, folder=place)
    app = running(place / f"{APP}.exe")
    kit.install(kit.setup_new, "/CLOSEAPPLICATIONS")
    assert app.poll() == 0 and (DATA / "closed-by-itself.txt").exists()
    kit.is_exactly(place, kit.new)


@installs
def test_app_that_does_not_close_is_left_running(kit, place, running):
    kit.install(kit.setup_old, folder=place)
    app = running(place / f"{APP}.exe", "--stubborn")
    assert kit.run(kit.setup_new, "/CLOSEAPPLICATIONS") != 0
    assert app.poll() is None
    kit.is_exactly(place, kit.old)


@installs
def test_app_from_the_zip_folder_is_noticed_too(kit, place, running):
    """전에 ZIP으로 쓰던 앱이 켜져 있으면 새로 설치한 앱을 켤 수 없다(설정 폴더를 하나가 잠근다)."""
    app = running(kit.old / f"{APP}.exe")
    assert kit.run(kit.setup_new, folder=place) != 0
    assert app.poll() is None and not place.exists()
    kit.install(kit.setup_new, "/CLOSEAPPLICATIONS", folder=place)
    assert app.poll() == 0


@installs
def test_only_the_engine_left_in_this_folder_is_ended(kit, place, running):
    kit.install(kit.setup_old, folder=place)
    left = running(place / "vendor/llama/llama-server.exe")
    other = running(kit.old / "vendor/llama/llama-server.exe")
    kit.install(kit.setup_new)
    assert left.poll() is not None and other.poll() is None
    kit.is_exactly(place, kit.new)


@installs
@pytest.mark.parametrize("locked", ["_internal/app.dll", "models/a.gguf", "uninstall/unins000.exe"])
def test_locked_file_keeps_the_old_version(kit, place, locked):
    """마지막 단계에서 실패해도 옛 버전이 그대로 남고, 풀린 뒤에는 업데이트된다."""
    kit.install(kit.setup_old, "/DESKTOPICON=1", folder=place)
    put(place, "내 메모.txt")
    with open(place / locked, "rb"):
        assert kit.run(kit.setup_new) != 0
        kit.is_exactly(place, kit.old, "내 메모.txt")
        assert target_of(shortcut("start")) == target_of(shortcut("desktop")) == str(place / f"{APP}.exe")
    assert registry(UNINSTALL_KEY, "DisplayVersion") == "0.1.0"
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "내 메모.txt")


@installs
def test_files_held_for_a_moment_are_removed_too(kit, place):
    """방금 닫은 앱의 DLL은 백신이나 Windows가 잠깐 더 붙들고 있을 수 있다. 기다렸다가 지워야 폴더가 남지 않는다."""
    kit.install(kit.setup_new, folder=place)
    held = open(place / "_internal/app.dll", "rb")

    def release():
        until(lambda: not (place / "LICENSE").exists(), 60)      # 다른 파일을 이미 지운 뒤까지 붙들고 있는다
        time.sleep(0.7)
        held.close()

    thread = threading.Thread(target=release)
    thread.start()
    assert kit.uninstall(place) == 0
    thread.join()
    assert not place.exists()


@installs
def test_file_held_until_the_end_is_cleaned_next_time(kit, place):
    kit.install(kit.setup_old, folder=place)
    with open(place / "_internal/app.dll", "rb"):
        assert kit.uninstall(place) == 0
        assert set(tree(place)) == {"_internal/app.dll", "installed-files.txt"}
    kit.install(kit.setup_new, folder=place)
    kit.is_exactly(place, kit.new)


@installs
def test_old_file_still_in_memory_is_not_mistaken_for_a_user_file(kit, place):
    """메모리에 올라 있는 실행 파일은 옮길 수는 있어도 지울 수 없다. 옛 버전의 것은 치워 두었다가 다음에 지운다."""
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LoadLibraryExW.argtypes, kernel.LoadLibraryExW.restype = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32], ctypes.c_void_p
    kernel.FreeLibrary.argtypes = [ctypes.c_void_p]
    kit.install(kit.setup_old, folder=place)
    put(place, "내 메모.txt")
    module = kernel.LoadLibraryExW(str(place / f"{APP}.exe"), None, 0x20)     # LOAD_LIBRARY_AS_IMAGE_RESOURCE
    assert module, ctypes.get_last_error()
    try:
        kit.install(kit.setup_new)
        left = {name for name in tree(place) if name.startswith(".setup/")}
        assert left == {f".setup/old/{APP}.exe", ".setup/old/installed-files.txt"}
        assert not [name for name in tree(place) if name.endswith(".이전")]
    finally:
        kernel.FreeLibrary(module)
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "내 메모.txt")


@installs
def test_killed_while_copying_keeps_the_old_version(kit, place):
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, "/TESTKILLCOPY=1") == KILLED
    partial = tree(place / ".setup/new")
    assert partial and partial.get("models/a.gguf") != (kit.new / "models/a.gguf").read_bytes()
    before = {name: data for name, data in tree(place).items() if not name.startswith((".setup/", "uninstall/"))}
    assert set(before) == set(tree(kit.old)) | {"installed-files.txt"}
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new)


@installs
@pytest.mark.parametrize("moves", [1, 2, 5, 9, 14, 17])
def test_killed_while_swapping_goes_back_or_finishes(kit, place, moves):
    """새 버전으로 바꾸던 중에 꺼지면 다음에 설치 파일을 실행할 때 옛 버전으로 되돌린 뒤 다시 설치한다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "내 메모.txt")
    assert kit.run(kit.setup_new, f"/TESTKILLAFTER={moves}") == KILLED
    # 공간이 모자란 설치 파일은 정리만 하고 멈춘다. 그때 폴더에는 한 버전만 온전히 있어야 한다.
    assert kit.run(kit.setup_huge) != 0
    version = (place / "_internal/version.txt").read_text()
    kit.is_exactly(place, {"0.1.0": kit.old, "0.2.0": kit.new}[version], "내 메모.txt")
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "내 메모.txt")


@installs
@pytest.mark.parametrize("how", ["/TESTKILLCOPY=1", "/TESTKILLAFTER=3", "/TESTKILLAFTER=8"])
def test_killed_first_install_can_be_run_again(kit, place, how):
    assert kit.run(kit.setup_new, how, folder=place) == KILLED
    kit.install(kit.setup_new, folder=place)
    kit.is_exactly(place, kit.new)
    assert kit.uninstall(place) == 0
    assert not place.exists()


@installs
def test_removing_settings_deletes_only_what_the_app_made(kit, place, tmp_path):
    outside = tmp_path / "내 사진"
    put(outside, "가족.jpg", "app.log")
    kit.install(kit.setup_new, folder=place)
    put(place, *DOWNLOADED, ALIAS, ".ffmpeg-download-0123/ffmpeg.zip")
    put(DATA, "settings.json", "settings.json.bad-2", "index.sqlite", "index.sqlite-wal", "code.sqlite", "names.sqlite", "app.log",
        "app.log.1", "app.lock", "runtime/msvcp140-0123abcd.dll", f"noseout-audio-abcd1234/{'0' * 32}.wav",
        "noseout-pdf-abcd1234/page-1.png")
    mine = ["내 메모.txt", "noseout-pdf-abcd1234/내 문서.pdf", "사진/a.jpg"]
    put(DATA, *mine)
    # 다른 폴더를 가리키는 폴더: 가리키는 곳의 파일은 그대로 남아야 한다
    for link in (DATA / "noseout-video-abcd1234", place / "vendor/ffmpeg/ffmpeg-mine", place / "내 사진"):
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)

    assert kit.uninstall(place, "/REMOVEDATA") == 0
    assert set(tree(outside)) == {"가족.jpg", "app.log"}
    assert {name for name in tree(DATA) if not name.startswith("noseout-video")} == set(mine)
    assert {p.name for p in place.iterdir()} == {"vendor", "내 사진"}
    for link in (DATA / "noseout-video-abcd1234", place / "vendor/ffmpeg/ffmpeg-mine", place / "내 사진"):
        os.rmdir(link)


@installs
def test_downloaded_parts_and_settings_are_removed_completely(kit, place):
    kit.install(kit.setup_new, folder=place)
    put(place, *DOWNLOADED, ALIAS, ".transcribe-download-0123/expanded/a/b.dll")
    put(DATA, "settings.json", "index.sqlite", "runtime/msvcp140-0123abcd.dll")
    assert kit.uninstall(place, "/REMOVEDATA") == 0
    assert not place.exists() and not DATA.exists()


@installs
def test_only_our_startup_entry_is_removed(kit, place):
    kit.install(kit.setup_new, folder=place)
    set_registry(RUN_KEY, APP, f'"{place / (APP + ".exe")}" --startup')
    set_registry(APPROVED_KEY, APP, b"\x02" + b"\0" * 11)
    assert kit.uninstall(place) == 0
    assert registry(RUN_KEY, APP) is None and registry(APPROVED_KEY, APP) is None

    kit.install(kit.setup_new, folder=place)
    other = rf'"C:\zip\{APP}.exe" --startup'
    set_registry(RUN_KEY, APP, other)
    assert kit.uninstall(place) == 0
    assert registry(RUN_KEY, APP) == other


@installs
def test_missing_runtime_without_internet_installs_nothing(kit, place, tmp_path):
    assert kit.run(kit.setup_new, f"/TESTRUNTIME={tmp_path}", folder=place) != 0
    assert not place.exists() and registry(UNINSTALL_KEY, "DisplayName") is None


@installs
def test_only_a_runtime_signed_by_microsoft_is_run(kit, tmp_path):
    system = Path(os.environ["SystemRoot"]) / "System32/vcruntime140.dll"
    if (runtime_setup.file_version(system) or (0,))[:2] < runtime_setup.MIN_VERSION:
        pytest.skip("Microsoft가 서명한 14.44 이상의 파일이 없다")

    def answer(path: Path) -> str:
        result = tmp_path / "answer.txt"
        result.unlink(missing_ok=True)
        kit.run(kit.setup_new, f"/TESTSIGNATURE={path}", f"/TESTANSWER={result}")
        return result.read_text()

    genuine = tmp_path / "진짜 파일.dll"
    shutil.copy2(system, genuine)
    assert answer(genuine) == "trusted"
    data = bytearray(genuine.read_bytes())
    data[len(data) // 2] ^= 1
    (tmp_path / "changed.dll").write_bytes(data)
    assert answer(tmp_path / "changed.dll") == "rejected"
    assert answer(kit.exe) == "rejected"                               # 서명 없음
    import sys

    assert answer(Path(sys.base_prefix) / "python314.dll") == "rejected"   # 다른 곳이 서명함
