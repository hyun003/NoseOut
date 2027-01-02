"""설치 파일(installer/noseout.iss)의 설치·업데이트·제거.

실제로 설치하고 제거하는 시험은 NOSEOUT_INSTALLER_TESTS=1일 때만 돈다. 작은 가짜 앱을 'NoseOutTest'라는 다른 이름으로 설치하므로
이 PC의 NoseOut, 설정(%LOCALAPPDATA%\\NoseOut), 시작 항목은 건드리지 않는다. 앞의 시험들은 파일만 읽는다.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import pytest

from noseout import devices, logs, parts, runtime_setup, stash, workdir
from setup_windows import BOX, CANCEL, NO, OK, QUESTION, REMOVING, WIZARD, WM_NULL, YES, Window, end_windows, wait_window

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "installer" / "noseout.iss").read_text(encoding="utf-8")
# 이름을 다르게 주면 여러 묶음으로 나눠 동시에 돌릴 수 있다(--basetemp도 다르게). Inno Setup을 푸는 일은 한 번에 하나만 되므로 몇 초씩 어긋나게 시작한다.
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


def fits(name: str, shapes: str) -> bool:
    """[Code]의 FitsAny와 같은 규칙."""
    kinds = {"h": "[0-9a-f]", "r": "[a-z0-9_]", "a": "[A-Za-z0-9]", "u": "[A-Z0-9]", "d": "[0-9]"}
    for shape in shapes.split("|"):
        parts = re.split(r"<(\w)(\d+)>", shape)
        pattern = re.escape(parts[0])
        for kind, least, rest in zip(parts[1::3], parts[2::3], parts[3::3]):
            pattern += f"{kinds[kind]}{{{least}{',' if kind == 'd' else ''}}}" + re.escape(rest)
        if re.fullmatch(pattern, name):
            return True
    return False


def test_removing_settings_covers_every_file_the_app_creates():
    """설정을 지우고 제거하면 앱이 설정 폴더에 만드는 파일이 남지 않아야 한다."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "src" / "noseout").glob("*.py"))
    names = set(re.findall(r'(?:base|home|home\(\)) / "([\w-]+\.[\w.-]+)"', source))
    assert {"index.sqlite", "code.sqlite", "names.sqlite", "settings.json", "app.log", "app.lock",
            "startup-error.log", "erase-all.json"} <= names
    names.add(devices.FILE)
    names |= {f"{name}{end}" for name in names if name.endswith(".sqlite") for end in ("-wal", "-shm")}
    names |= {"index.sqlite.reading", "code.sqlite.reading", "index.sqlite.reading.new", "code.sqlite.reading.new", "app.log.1", "app.log.2", "settings.json.bad",
              "settings.json.bad-2", "settings.json.ab12cd_9.tmp", "erase-all.json.ab12cd_9.tmp", "device.json.ab12cd_9.tmp", "etilqs_aB3dE6gH9jK2mN5"}
    shapes = constant("DataFiles")
    assert {n for n in names if not fits(n, shapes)} == set()
    for mine in ("settings.json.backup.tmp", "device.json.backup.tmp", "settings.json.bad-mine", "index.sqlite-backup", "index.sqlite.new", "names.sqlite.reading.new",
                 "app.log.bak", "my.sqlite", "etilqs_mine"):
        assert not fits(mine, shapes), mine


def test_removing_settings_knows_every_setting():
    """모르는 항목이 있는 설정은 지우지 않는다. 그래서 설정에 항목을 더하거나 뺄 때 제거 프로그램의 목록에도 더하고, 뺀 것은 남겨 둔다."""
    from noseout.app import Settings

    kinds = {"str": "S", "bool": "B", "int": "N", "float": "N", "list[str]": "[S", "list[int]": "[N"}
    known = dict(item.split("=") for item in constant("SettingKeys").strip("|").split("|"))
    assert known == {field.name: kinds[field.type] for field in dataclasses.fields(Settings)} | {"large_view": "S"}


def test_removing_settings_knows_what_is_remembered_about_graphics_cards():
    """잰 그래픽카드를 적은 파일은 항목과 값의 종류가 정해진 차례로 모두 맞을 때만 지운다."""
    kinds = {"str": "S", "bool": "B", "int": "N", "float": "N"}
    for shape, kind in (("ChoiceKeys", devices.Choice), ("SeenKeys", devices.Seen)):
        known = [tuple(item.split("=")) for item in constant(shape).split("|")]
        fields = [(field.name, "H" if field.name == "mark" else kinds.get(field.type)) for field in dataclasses.fields(kind)]
        assert known == [field for field in fields if field[0] != "cards"]
    assert [field.name for field in dataclasses.fields(devices.Choice)][-1] == "cards"


def test_removing_settings_knows_the_log_by_its_first_line(tmp_path, monkeypatch):
    """앱이 적는 글은 늘어난다. 제거 프로그램은 글의 목록이 아니라 첫 줄의 표지로 알아보므로, 어느 글을 적든 나눈 파일마다 첫 줄이 그것이어야 한다."""
    assert all(f"Starts(Text, '{logs.HEADER}'{end})" in SCRIPT for end in ("#13", "#10"))
    source = "\n".join(path.read_text(encoding="utf-8") for path in (ROOT / "src" / "noseout").glob("*.py"))
    said = re.findall(r'\blog(?:ger)?\.(?:info|warning|error|exception)\(\s*"([^"]+)"', source)
    assert len(said) > 50 and "device: %s" in said and "no device was chosen" in said
    monkeypatch.setattr(logs, "SIZE", 3000)
    file = logs.LogFile(tmp_path)
    for text in said:
        file.emit(logging.LogRecord("noseout", logging.INFO, "", 0, text.replace("%", "%%"), (), None))
    file.close()
    logs.failed_to_start(tmp_path, "x")
    made = {path.name: path.read_bytes().splitlines()[0].decode() for path in tmp_path.iterdir()}
    assert made == dict.fromkeys(("app.log", "app.log.1", "app.log.2", "startup-error.log"), logs.HEADER)


def test_removing_settings_knows_the_working_folders():
    """앱이 스스로 치우는 규칙(workdir.py)과 같은 이름만 지운다."""
    kinds = re.findall(r"'([^']+)'", re.search(r"Kinds := \[(.+)\];", SCRIPT)[1])
    shapes = re.findall(r"'([^']+)'", re.search(r"Shapes := \[(.+)\];", SCRIPT)[1])
    assert kinds == list(workdir.FILES) and len(shapes) == len(kinds)
    assert f"'{workdir.MARK}|'" in SCRIPT and f"'{workdir.MARK_TEXT.decode().strip()}'#10" in SCRIPT
    names = ["0" * 32 + ".wav", f"frame-{'0' * 32}-000100.jpg", f"frame-{'0' * 32}-1234567.jpg",
             *(f"{kind}-{'0' * 32}-{mark}000100.jpg" for kind in ("frame", "end-frame", "late-frame") for mark in ("", "whole-", "half-")), "page-1.png", "page-120.png",
             "control.png", "control.wav", "0" * 31 + ".wav", "0" * 33 + ".wav", f"frame-{'0' * 32}-100.jpg", "page-x.png", "a.wav"]
    for kind, shape in zip(kinds, shapes):
        for name in names:
            assert fits(name, shape) == bool(re.fullmatch(workdir.FILES[kind], name)), (kind, name)


def test_every_place_that_deletes_is_in_the_document():
    """지우는 함수를 부르는 줄에는 모두 '표: 이름'이 있고, 그 이름들이 docs/installer.md의 지우는 자리 표와 같다."""
    tools, rest = re.search(r"-- 파일 지우기\n.+?(?=// -{60,} )", SCRIPT, re.S)[0], SCRIPT
    calls = r"\b(DelTree|DeleteFile|RemoveDir|RegDelete\w+|DeleteMarked|DeleteFiles|DeleteTogether|DeleteRecorded|DeleteOne)\("
    sites = [line for line in rest.replace(tools, "").splitlines() if re.search(calls, line)]
    assert len(sites) > 15 and [line for line in sites if "// 표: " not in line] == []
    assert tools.count("RemoveDir(") == 1 and "DelTree(" not in SCRIPT and "[InstallDelete]" not in SCRIPT and "[UninstallDelete]" not in SCRIPT
    table = (ROOT / "docs" / "installer.md").read_text(encoding="utf-8").split("| 지우는 것 |")[1].split("\n\n")[0]
    rows = {line.split("|")[1].split("(")[0].strip() for line in table.splitlines()[2:]}
    assert set(re.findall(r"(?:;|//) 표: (.+)", SCRIPT)) == rows


def test_runtime_is_called_by_the_name_of_the_file_we_get():
    """화면과 안내 글에 적는 이름은 지금 받는 파일의 제품 이름이어야 한다. 전의 이름(2015-2022)은 README에서 전의 이름이라고 밝힐 때만 쓴다."""
    name = "Microsoft Visual C++ v14 Redistributable (x64)"
    assert f'#define RuntimeName "{name}"' in SCRIPT and "2015" not in SCRIPT
    for path in ("README.md", "scripts/build_exe.py", "scripts/prepare_runtime.ps1", "src/noseout/runtime_setup.py", "docs/installer.md"):
        text = (ROOT / path).read_text(encoding="utf-8-sig")
        assert name in text, path
        assert path.endswith(".md") or "2015" not in text, path
    assert name.replace("(x64)", "^(x64^)") in (ROOT / "scripts/first_run.bat").read_text(encoding="utf-8")


def test_runtime_rule_is_the_same_as_the_app():
    names = re.search(r"Names := \[('vcruntime.+)\];", SCRIPT)[1]
    assert tuple(re.findall(r"'([^']+)'", names)) == runtime_setup.REQUIRED
    assert SCRIPT.count("(14 shl 16) or 44") == 2 and runtime_setup.MIN_VERSION == (14, 44)


def test_every_downloaded_part_is_on_the_removal_list():
    """제거할 때는 여기 적힌 그대로인 파일만 지운다. 앱이 받는 목록(assets/parts.json)에서 만들므로 둘이 어긋날 수 없다."""
    lines = [line.replace("\\", "/").split("|") for line in load("build_installer").downloaded_parts()]
    listed = {path: digest for size, digest, path in lines if int(size) and re.fullmatch("[0-9a-f]{64}", digest)}
    assert len(listed) == len(lines)
    for part in parts.PARTS.values():
        assert {f"{part.folder}/{file.name}": file.sha256 for file in part.files}.items() <= listed.items()
    old = "vendor/ffmpeg/ffmpeg-n8.1.3-9-g29e619e767-win64-lgpl-8.1"      # 예전의 받기 도구가 함께 풀어 둔 것도 지운다
    assert {f"{old}/bin/ffplay.exe", f"{old}/doc/ffmpeg.html"} <= set(listed)
    assert not [name for name in listed if ".." in name or not name.startswith(("vendor/ffmpeg/", "vendor/transcribe/", "models/koasr"))]


def test_folders_for_unfinished_downloads_are_known_to_the_uninstaller():
    """받다가 끊긴 폴더의 이름, 그 안의 기록, 예전 버전이 쓰던 이름을 앱(stash.py, parts.py)과 제거 프로그램이 똑같이 알아야 한다."""
    for part in parts.PARTS.values():
        name = part.stash(Path()).name
        assert fits(name, constant("StashFolders")) and parts.TEMPORARY.fullmatch(name)
    assert constant("Archives").split("|") == list(parts.ARCHIVES)
    for folder in parts.UNPACKED:
        assert f"PickListed(Folder, '{folder}'," in SCRIPT
    assert f"ReadRecord(Folder, '{stash.RECORD}', '{stash.HEAD}'," in SCRIPT and f"['{stash.IN_USE}', '{stash.DOWNLOAD}']" in SCRIPT
    assert f"Length(Path) - {len(stash.BESIDE) - 1}, {len(stash.BESIDE)}) <> '{stash.BESIDE}'" in SCRIPT
    lines = load("build_installer").unfinished_parts()
    assert {f"begins|{part.begins.hex()}" for part in parts.PARTS.values()} | {f"folder|{part.stash(Path()).name}" for part in parts.PARTS.values()} == set(lines)


def test_nothing_says_that_everything_was_put_back_before_it_was():
    """되돌리기는 이 글이 나온 뒤에 한다. 되돌리지 못하는 일도 있다."""
    said = re.search(r"^SetupAborted=(.+)$", SCRIPT, re.M)[1]
    assert "되돌렸습니다" not in said and "되돌리지 못한 것이 있으면" in said


def make_public(folder: Path) -> Path:
    """build_exe.py --public-candidate가 만든 것과 같은 모양: 폴더와, 그 옆의 목록."""
    for name in ("NoseOut.exe", "runtime-setup.json", "_internal/numpy.libs/x.dll", "licenses/a.txt",
                 "models/embeddinggemma-2-Q8_0.gguf", "vendor/llama/llama-server.exe", "런타임 준비.ps1"):
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x")
    lines = load("build_exe").file_list(folder)
    folder.with_name("NoseOut.files.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return folder


@pytest.mark.parametrize("extra", [
    "vendor/ffmpeg/ffmpeg-n8/bin/ffmpeg.exe", "models/koasr-nano-450m.gguf", "_internal/numpy.libs/msvcp140-0123abcd.dll",
    "내 문서/a.txt", "개인 메모.txt", "_internal/notes.docx", "licenses/a.txt",
])
def test_only_the_public_folder_as_it_was_made_goes_into_the_installer(tmp_path, extra):
    """만든 뒤에 섞이거나 바뀐 파일이 있으면 어디에 있든 이름을 알리고 멈춘다."""
    build = load("build_installer")
    bundle = make_public(tmp_path / "NoseOut")
    assert build.check_bundle(bundle) == (tmp_path / "NoseOut.files.txt").read_text(encoding="utf-8").splitlines()
    (bundle / extra).parent.mkdir(parents=True, exist_ok=True)
    (bundle / extra).write_bytes(b"y")
    with pytest.raises(SystemExit, match=re.escape(extra.replace("/", "\\"))):
        build.check_bundle(bundle)


def symlink(path: Path, target: Path) -> None:
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("이 계정은 심볼릭 링크를 만들 수 없다")


@pytest.mark.parametrize("kind", ["폴더 링크", "파일 링크", "깨진 링크", "연결(junction)"])
def test_links_in_the_public_folder_are_refused_by_name(tmp_path, kind):
    """폴더를 훑는 코드마다 링크를 다르게 다룬다. 그래서 링크가 하나라도 있으면 종류와 상관없이 목록을 만들지 않는다."""
    build = load("build_installer")
    bundle = make_public(tmp_path / "NoseOut")
    outside = tmp_path / "내 문서"
    put(outside, "메모.txt")
    place = bundle / "_internal" / "personal"
    if kind == "연결(junction)":
        if os.name != "nt":
            pytest.skip("Windows에만 있다")
        link(place, outside)
    else:
        symlink(place, {"폴더 링크": outside, "파일 링크": outside / "메모.txt", "깨진 링크": outside / "없음"}[kind])
    for make in (build.check_bundle, load("build_exe").file_list):
        with pytest.raises(SystemExit, match="personal"):
            make(bundle)


def test_folder_without_its_list_or_of_another_version_is_refused(tmp_path):
    build = load("build_installer")
    bundle = make_public(tmp_path / "NoseOut")
    listing = tmp_path / "NoseOut.files.txt"
    listing.write_text(listing.read_text(encoding="utf-8").replace("NoseOut|", "NoseOut|9", 1), encoding="utf-8")
    with pytest.raises(SystemExit, match="버전"):
        build.check_bundle(bundle)
    listing.unlink()                                  # 개인용으로 만든 폴더에는 목록이 없다
    with pytest.raises(SystemExit, match="목록"):
        build.check_bundle(bundle)


def test_list_has_every_file_with_its_size_and_hash(tmp_path):
    bundle = make_public(tmp_path / "NoseOut")
    (bundle / "런타임 준비.ps1").write_bytes(b"12345")
    lines = load("build_exe").file_list(bundle, "1.2.3")
    assert f"5|{hashlib.sha256(b'12345').hexdigest()}|런타임 준비.ps1" in lines
    assert f"1|{hashlib.sha256(b'x').hexdigest()}|vendor\\llama\\llama-server.exe" in lines
    body = "".join(line + "\n" for line in lines[1:])
    assert lines[0] == f"NoseOut|1.2.3|{hashlib.sha256(body.encode('utf-16-le')).hexdigest()}" and len(lines) == 8


# ---------------------------------------------------------------- 실제로 설치하는 시험

installs = pytest.mark.skipif(os.environ.get("NOSEOUT_INSTALLER_TESTS") != "1",
                              reason="NOSEOUT_INSTALLER_TESTS=1일 때만 가짜 앱을 실제로 설치한다")
LOCAL = Path(os.environ.get("LOCALAPPDATA", "."))
DATA = LOCAL / APP
OLD = LOCAL / f"{APP}Old"          # 예전 이름의 설정 폴더. 진짜 이름(DigUpWin)은 쓰지 않는다
DEFAULT = LOCAL / "Programs" / APP
UNINSTALL_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP}_is1"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
DOWNLOADED = [line.split("|")[-1].replace("\\", "/") for line in load("build_installer").downloaded_parts()]
# 받은 부품 가운데 실제로 실행해 보는 것. 내용은 가짜 앱이다.
RUNNABLE = "vendor/ffmpeg/runs/bin/ffmpeg.exe"
ALIAS = f"_internal/numpy.libs/msvcp140-{'0a' * 16}.dll"
BEGINS, UNFINISHED = b"made-up archive ", f".ffmpeg-download-{'ab' * 16}"       # 받을 파일의 앞부분, 그것을 받는 폴더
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
    # WScript.Shell은 한국어가 아닌 Windows에서 한글 경로를 ?로 돌려준다.
    return powershell(f"(New-Object -ComObject Shell.Application).Namespace('{link.parent}').ParseName('{link.name}').GetLink.Path")


def tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def everything(folder: Path) -> dict[str, bytes | None]:
    """빈 폴더까지 포함해 폴더에 있는 모든 것."""
    return tree(folder) | {p.relative_to(folder).as_posix() + "/": None for p in folder.rglob("*") if p.is_dir()}


def put(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(name, encoding="utf-8")


def remembered(folder: Path) -> list[bytes]:
    """앱이 잰 그래픽카드를 적는 모양마다 하나씩: 없음, 하나, 여럿(내장, 같은 모델 둘, 재지 못한 것), 틀린 카드를 뺀 뒤."""
    from noseout.devices import Choice, Seen

    mark, whole = hashlib.sha256(b"x").hexdigest(), []
    card, mine = "Radeon RX 7800 XT", '내장 "그래픽" \\ (TM)'
    fast, slow = Seen(card, False, "right", 0, 0.123456789, 1e-05), Seen(mine, True, "slow", 2, 12.5, 3)
    for choice in (Choice(mark, "cpu"),
                   Choice(mark, "cuda", "GeForce RTX 4070 SUPER", cards={"cuda:0:own:GeForce RTX 4070 SUPER": Seen("GeForce RTX 4070 SUPER", False, "right", 0, 0.5, 0.1)}),
                   Choice(mark, "vulkan", card, False, 1, 2.25, {f"vulkan:0:own:{card}": Seen(card, False, "room"), f"vulkan:1:own:{card}": fast,
                                                                f"vulkan:0:shared:{mine}": slow, "vulkan:0:own:Arc": Seen("Arc", False, "gone", 3)}),
                   Choice(mark, cards={"cuda:0:own:": Seen("", False, "wrong")})):
        devices.Chooser(folder)._remember(choice)
        whole.append((folder / devices.FILE).read_bytes())
    return whole


@functools.cache
def made_by_the_app() -> dict[str, bytes]:
    """앱의 코드로 만든 설정 폴더의 파일. 제거 프로그램은 이름이 아니라 내용을 보고 앱의 것인지 안다."""
    from noseout import erase, logs, paths
    from noseout.app import Settings
    from noseout.names import NameIndex
    from noseout.reading import ReadingNote
    from noseout.store import IndexStore

    with tempfile.TemporaryDirectory() as folder:
        base, old = Path(folder) / "new", Path(folder) / "old"
        old.mkdir()
        Settings().save(old / "settings.json")
        assert paths.migrate(old, base)                        # 옮긴 기록
        index = IndexStore(base / "index.sqlite")
        index.ensure_transcripts()
        index.ensure_erasing()
        assert erase.wipe(index.db, index.path) == ""          # 지운 것을 정리해 다시 쓴 색인
        index.close()
        NameIndex(base / "names.sqlite").close()
        note = ReadingNote()
        note.begin(base / "index.sqlite", r"C:\문서\a.pdf", 1, 2.0, 3)
        note.begin_ahead(base / "index.sqlite", r"C:\사진\b.jpg", 4, 5.0, 6)
        erase.begin(base, False)
        remembered(base)
        logs.failed_to_start(base, "runtime setup failed: x")
        log = logs.LogFile(base)
        log.emit(logging.LogRecord("noseout", logging.INFO, "", 0, "started", None, None))
        log.close()
        made = {path.name: path.read_bytes() for path in base.iterdir()}
    made["code.sqlite"], made["code.sqlite.reading"] = made["index.sqlite"], made["index.sqlite.reading"]
    for name in ("index.sqlite.reading", "code.sqlite.reading"):
        made[f"{name}.new"] = made[name]                       # 고쳐 쓰고 이름을 바꾸기 전에 꺼졌다
    return made


def real(name: str) -> bytes:
    """앱이 설정 폴더와 numpy.libs에 그 이름으로 만드는 파일의 내용"""
    base = name.rsplit("/", 1)[-1]
    made = made_by_the_app()
    for start in (base, *(start for start in ("settings.json", "erase-all.json", "device.json", "app.log") if base.startswith(start))):
        if start in made:
            return made[start]
    if base.startswith("msvcp140-"):
        return (Path(os.environ["SystemRoot"]) / "System32/msvcp140.dll").read_bytes()
    if base.startswith("etilqs_"):
        return b"\0" * 4096
    return next(data for end, data in {
        "-wal": b"\x37\x7f\x06\x82", "-shm": b"\x18\xe2\x2d\0", "-journal": b"\xd9\xd5\x05\xf9", ".wav": b"RIFF",
        ".jpg": b"\xff\xd8\xff", ".png": b"\x89PNG", workdir.MARK: workdir.MARK_TEXT, "app.lock": b"1234\nNoseOut\nPC\n"}.items() if base.endswith(end))


def put_real(root: Path, *names: str) -> None:
    for name in names:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(real(name))
        if "etilqs_" in name:
            mark_hidden(root / name, 0x102)


def mark_hidden(file: Path, attributes: int) -> None:
    import ctypes

    assert ctypes.windll.kernel32.SetFileAttributesW(str(file), attributes)


def put_mine(root: Path, *names: str) -> None:
    """새 버전의 파일과 이름은 같고 내용은 다른 사용자의 파일."""
    for name in names:
        (root / name).write_text(f"내 {name}", encoding="utf-8")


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
        self.iscc = self.build.compiler(ROOT / ".tmp" / "tools", folder / "inno")
        self.icon = load("build_exe").make_icon(folder)
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        self.exe = folder / f"{APP}.exe"
        subprocess.run([str(csc), "/nologo", "/target:winexe", "/r:System.Windows.Forms.dll", f"/out:{self.exe}",
                        str(ROOT / "tests" / "installer_app.cs")], check=True)
        self.old = self.bundle("0.1.0", "_internal/only-in-old.dll", "licenses/old/notice.txt", "removed.txt", "models/old.gguf")
        self.new = self.bundle("0.2.0", "_internal/only-in-new.dll", "added.txt", "사용법.txt",
                               "vendor/llama/vulkan/ggml-vulkan.dll")      # 0.2.0까지는 없던 하위 폴더
        # 받은 부품은 이름만 진짜이고 내용은 put이 적는 가짜다.
        self.parts = folder / "parts.txt"
        self.parts.write_text("".join(f"{len(name)}|{hashlib.sha256(name.encode()).hexdigest()}|{name}\n".replace("/", "\\")
                                      for name in DOWNLOADED)
                              + f"{self.exe.stat().st_size}|{self.build.pinned.sha256(self.exe)}|{RUNNABLE}\n".replace("/", "\\")
                              + f"begins|{BEGINS.hex()}\nfolder|{UNFINISHED}\n", encoding="ascii")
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
        return self.pack(bundle, self.build.build_exe.file_list(bundle, version, APP), name, **defines)

    def pack(self, bundle: Path, lines: list[str], name: str, **defines) -> Path:
        return self.build.compile_installer(self.iscc, bundle, lines, self.folder, name, self.icon, "none",
                                            AppExe=f"{APP}.exe", OldName=OLD.name, PartsSource=self.parts, **{"Testing": 1} | defines)

    def copy_program(self, target: Path, mine: bool = False) -> None:
        """실행할 수 있는 파일을 놓는다. mine이면 내용이 달라 우리가 설치하거나 받은 것이 아니다."""
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(self.exe.read_bytes() + (b"mine" if mine else b""))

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

    def start_setup(self, folder: Path, *args: str) -> subprocess.Popen:
        """새 버전의 설치 창을 띄우고 바로 돌아온다."""
        return subprocess.Popen([str(self.setup_new), "/NORESTART", f"/DIR={folder}", *args])

    def start_wizard(self, setup: Path, *args: str) -> Window:
        """설치 창을 사람이 쓰는 그대로 띄운다. 관리자 계정에서 돌 때 먼저 나오는 안내는 지나간다."""
        import ctypes

        subprocess.Popen([str(setup), "/NORESTART", *args])
        if ctypes.windll.shell32.IsUserAnAdmin():
            wait_window(f"{APP} 설치", BOX).choose(NO)
        return wait_window(f"{APP} ", WIZARD)

    def start_uninstall(self, folder: Path, *args: str) -> subprocess.Popen:
        (self.folder / "uninstall.log").unlink(missing_ok=True)
        return subprocess.Popen([str(folder / "uninstall/unins000.exe"), "/NORESTART", f"/LOG={self.folder / 'uninstall.log'}", *args])

    def uninstall(self, folder: Path, *args: str) -> int:
        """제거 프로그램은 자기 복사본을 띄우고 먼저 끝나므로, 그 복사본이 기록을 닫을 때까지 기다린다."""
        log = self.folder / "uninstall.log"
        log.unlink(missing_ok=True)
        code = subprocess.run([str(folder / "uninstall/unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                               f"/LOG={log}", *args], timeout=180).returncode
        if code == 0:
            assert until(lambda: log.exists() and "Log closed." in log.read_text(encoding="utf-8", errors="replace"), 90)
            assert registry(UNINSTALL_KEY, "DisplayName") is None
        return code

    def is_exactly(self, folder: Path, bundle: Path, *others: str, uninstaller: bool = True) -> None:
        """설치 폴더에 그 버전의 파일과 others만 있는가."""
        found = tree(folder)
        expected = tree(bundle)
        own = {name for name in found if name.startswith("uninstall/")} | {"installed-files.txt"}
        assert not uninstaller or own >= {"uninstall/unins000.exe", "uninstall/unins000.dat"}
        assert set(found) - own == set(expected) | set(others)
        assert {name: found[name] for name in expected} == expected
        assert not (folder / ".setup").exists()


def clean() -> None:
    end_windows(f"{APP} ")
    for name in (f"{APP}.exe",):
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)
    for path in (DATA, OLD, DEFAULT):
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

    def start(exe: Path, *args: str, cwd: Path | None = None, flags: int = 0) -> subprocess.Popen:
        process = subprocess.Popen([str(exe), *args], cwd=cwd, creationflags=flags)
        started.append(process)
        if exe.stem == APP and not flags:
            assert until(lambda: (DATA / "app.lock").exists() and (DATA / "app.lock").stat().st_size)
        return process

    yield start
    for process in started:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)


@installs
def test_install_then_remove_leaves_nothing_but_settings(kit, place):
    put_real(DATA, "settings.json", "index.sqlite")
    kit.install(kit.setup_new)
    kit.is_exactly(DEFAULT, kit.new)
    assert registry(UNINSTALL_KEY, "DisplayName") == APP and registry(UNINSTALL_KEY, "DisplayVersion") == "0.2.0"
    assert Path(target_of(shortcut("start"))) == DEFAULT / f"{APP}.exe"
    assert not shortcut("desktop").exists()

    assert kit.uninstall(DEFAULT) == 0
    assert not DEFAULT.exists() and not shortcut("start").exists()
    assert sorted(tree(DATA)) == ["index.sqlite", "settings.json"]


@installs
def test_only_what_was_checked_goes_into_the_installer(kit, place, tmp_path):
    """목록을 만든 뒤에 폴더에 무엇이 생겨도 담기지 않는다. 담을 파일의 내용이 바뀌었으면 만들지 않는다."""
    bundle = tmp_path / "담을 폴더"
    shutil.copytree(kit.new, bundle)
    lines = kit.build.build_exe.file_list(bundle, "0.2.0", APP)
    put(tmp_path / "내 문서", "메모.txt")
    put(bundle, "_internal/나중에 생긴 것.txt")
    link(bundle / "_internal/personal", tmp_path / "내 문서")
    symlink(bundle / "licenses/personal", tmp_path / "내 문서")
    kit.install(kit.pack(bundle, lines, "late"), folder=place)
    kit.is_exactly(place, kit.new)
    for folder in ("_internal/personal", "licenses/personal"):
        os.rmdir(bundle / folder)
    (bundle / "LICENSE").write_text("licence", encoding="utf-8")      # 크기는 같다
    with pytest.raises(SystemExit):
        kit.pack(bundle, lines, "changed")
    assert not (kit.folder / "changed.exe").exists()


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
    put_real(DATA, "settings.json", "index.sqlite")
    put(place, *DOWNLOADED, "내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt")
    put_real(place, ALIAS)
    put_mine(place, "added.txt")

    kit.install(kit.setup_new)                       # 폴더를 주지 않아도 설치한 곳을 찾는다
    # 옛 버전의 파일과 런타임 사본은 없어지고, 받은 부품과 직접 넣은 파일은 남는다. 새 버전과 이름이 겹치면 이름을 바꿔 남긴다.
    kit.is_exactly(place, kit.new, *DOWNLOADED, "내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt", "added.txt.이전")
    assert (place / "added.txt.이전").read_text(encoding="utf-8") == "내 added.txt"
    assert registry(UNINSTALL_KEY, "DisplayVersion") == "0.2.0"
    assert sorted(tree(DATA)) == ["index.sqlite", "settings.json"]

    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {"내 메모.txt", "_internal/내 파일.txt", "licenses/old/메모.txt", "added.txt.이전"}


@installs
def test_user_files_with_the_same_name_never_replace_each_other(kit, place):
    kit.install(kit.setup_old, folder=place)
    put_mine(place, "added.txt", "added.txt.이전", "added.txt.이전2")
    shutil.copy2(kit.new / "사용법.txt", place / "사용법.txt")       # 새 버전과 내용까지 같은 파일은 하나만 둔다
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "added.txt.이전", "added.txt.이전2", "added.txt.이전3")
    assert (place / "added.txt.이전3").read_text(encoding="utf-8") == "내 added.txt"
    assert (place / "added.txt.이전").read_text(encoding="utf-8") == "내 added.txt.이전"


@installs
def test_files_the_user_changed_are_kept(kit, place):
    """설치한 파일이라도 사용자가 내용을 바꿨으면 사용자의 것이다. 업데이트하면 이름을 바꿔 남기고, 제거하면 그 자리에 남긴다."""
    kit.install(kit.setup_old, folder=place)
    put(place, *DOWNLOADED)
    part = DOWNLOADED[1]
    put_mine(place, "LICENSE", "removed.txt", part)
    (place / "licenses/common.txt").write_text("내" + "x" * 16, encoding="utf-8")     # 19바이트: 크기만으로는 알 수 없다
    assert (place / "licenses/common.txt").stat().st_size == (kit.old / "licenses/common.txt").stat().st_size
    os.utime(place / "_internal/version.txt")         # 내용은 그대로인데 고친 시각만 바뀐 파일은 우리 것이다
    kit.install(kit.setup_new)
    kept = ("LICENSE.이전", "removed.txt", "licenses/common.txt.이전")
    kit.is_exactly(place, kit.new, *DOWNLOADED, *kept)
    put_mine(place, "_internal/app.dll")
    os.utime(place / "_internal/version.txt")
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {*kept, "_internal/app.dll", part}
    assert (place / "LICENSE.이전").read_text(encoding="utf-8") == "내 LICENSE"


def damage(listing: Path, how: str) -> None:
    """설치한 파일의 목록을 못 쓰게 만든다."""
    lines = listing.read_bytes().splitlines(keepends=True)
    if how == "없어짐":
        listing.unlink()
    elif how == "두 줄만":
        listing.write_bytes(b"".join(lines[:2]))
    elif how == "한 줄 빠짐":
        listing.write_bytes(b"".join(lines[:-2] + lines[-1:]))
    else:                                             # 사용자의 파일을 가리키게 바뀜
        listing.write_bytes(b"".join(lines).replace(b"LICENSE", b"license.txt"))


@installs
@pytest.mark.parametrize("how", ["없어짐", "두 줄만", "한 줄 빠짐", "한 줄 바뀜"])
def test_damaged_list_is_never_used_and_can_be_repaired(kit, place, how):
    """목록이 온전하지 않으면 무엇이 우리 것인지 알 수 없다. 제거는 멈추고, 다시 설치하면 있던 것을 지우지 않고 모아 둔 뒤 고친다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "_internal/내 파일.txt", "내 메모.txt", *DOWNLOADED)
    damage(place / "installed-files.txt", how)
    before = everything(place)
    assert kit.uninstall(place) != 0
    assert everything(place) == before
    assert registry(UNINSTALL_KEY, "DisplayName") == APP
    kit.install(kit.setup_new)
    # 옛 버전에만 있던 파일이 새 버전에 섞이지 않는다. 새 버전과 같은 파일은 하나만 두고, 받은 부품은 그대로 둔다.
    kept = {f"이전 파일/{name}" for name in (
        "_internal/내 파일.txt", "내 메모.txt", "_internal/only-in-old.dll", "_internal/version.txt", "licenses/old/notice.txt",
        "removed.txt", "models/old.gguf", "models/a.gguf", *(["installed-files.txt"] if how != "없어짐" else []))}      # 온전하지 않은 목록도 지우지 않는다
    kit.is_exactly(place, kit.new, *kept, *DOWNLOADED)
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == kept


@installs
def test_damaged_list_without_the_app_is_not_called_success(kit, place):
    kit.install(kit.setup_new, folder=place)
    (place / f"{APP}.exe").unlink()
    damage(place / "installed-files.txt", "두 줄만")
    before = everything(place)
    assert kit.uninstall(place) != 0
    assert everything(place) == before


@installs
def test_app_deleted_by_hand_can_still_be_taken_off_the_list(kit, place):
    kit.install(kit.setup_new, folder=place)
    for item in place.iterdir():
        if item.name != "uninstall":
            shutil.rmtree(item) if item.is_dir() else item.unlink()
    assert kit.uninstall(place) == 0
    assert not place.exists() and not shortcut("start").exists()


@installs
@pytest.mark.parametrize("mine", [
    ["사진.jpg", "NoseOut.exe"],
    ["uninstall/unins000.exe", "uninstall/unins000.dat"],            # Inno Setup으로 만든 다른 프로그램도 같은 이름을 쓴다
    ["installed-files.txt", "사진.jpg"],
    [".setup/noseout-setup", ".setup/new/사진.jpg", ".setup/trash/1/문서.txt", ".setup/old/installed-files.txt", "내 파일.txt"],
    [".setup/noseout-setup", ".setup/trash1/문서.txt"],
    [".setup/", "내 파일.txt"],
    [".setup/내 파일.txt"],
])
def test_folders_that_only_look_like_ours_are_refused_untouched(kit, place, mine):
    """우리 것과 이름만 같은 파일이 있는 폴더에는 설치하지 않고, 거절할 때 빈 폴더 하나도 바꾸지 않는다."""
    place.mkdir(parents=True)
    put(place, *(name for name in mine if not name.endswith("/")))
    for name in mine:
        (place / name).mkdir(exist_ok=True) if name.endswith("/") else None
    before = everything(place.parent)
    for setup in (kit.setup_huge, kit.setup_new):
        assert kit.run(setup, folder=place) != 0
        assert everything(place.parent) == before
    assert registry(UNINSTALL_KEY, "DisplayName") is None


@installs
def test_setup_folder_made_by_someone_else_is_left_alone(kit, place):
    kit.install(kit.setup_old, folder=place)
    put(place, ".setup/내 파일.txt", ".setup/noseout-setup")
    before = everything(place)
    assert kit.run(kit.setup_new) != 0
    assert everything(place) == before
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {".setup/내 파일.txt", ".setup/noseout-setup"}


@installs
def test_uninstall_record_of_another_program_is_not_ours(kit, place, tmp_path):
    """같은 도구로 만든 다른 프로그램의 진짜 제거 기록이 있어도 우리가 설치한 폴더로 보지 않는다."""
    kit.install(kit.setup_old, folder=place)
    record = (place / "uninstall/unins000.dat").read_bytes()
    assert record[64:64 + len(APP) + 1] == APP.encode() + b"\0"
    other = tmp_path / "다른 프로그램"
    put(other, "uninstall/unins000.exe", "doc.txt")
    (other / "uninstall/unins000.dat").write_bytes(record[:64] + b"Another".ljust(128, b"\0") + record[192:])
    before = everything(other)
    assert kit.uninstall(place) == 0
    assert kit.run(kit.setup_new, folder=other) != 0
    assert everything(other) == before


@installs
def test_existing_empty_folder_is_used_and_removed(kit, place):
    place.mkdir(parents=True)
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place) == 0
    assert not place.exists()


@installs
def test_not_enough_space_stops_before_anything_changes(kit, place):
    assert kit.run(kit.setup_huge, folder=place) != 0
    assert not place.parent.exists()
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
def test_programs_left_before_they_could_run_are_ended(kit, place, running):
    """엔진과 받아쓰기(앱 자신을 다시 띄운 것)는 멈춘 채로 띄워 묶은 뒤에 돌게 한다. 그 사이에 앱이 죽어 멈춘 채로 남은 것도 끝내고 설치하고 제거한다."""
    from noseout.engine import _ServerJob

    def left() -> list[subprocess.Popen]:
        found = [running(place / name, flags=_ServerJob.PAUSED) for name in ("vendor/llama/llama-server.exe", f"{APP}.exe")]
        time.sleep(0.5)
        assert [p.poll() for p in found] == [None, None] and not (DATA / "app.lock").exists()
        return found

    kit.install(kit.setup_old, folder=place)
    other = running(kit.old / "vendor/llama/llama-server.exe", flags=_ServerJob.PAUSED)
    before = left()
    kit.install(kit.setup_new, "/CLOSEAPPLICATIONS")
    assert None not in [p.poll() for p in before]
    kit.is_exactly(place, kit.new)
    before = left()
    assert kit.uninstall(place, "/CLOSEAPPLICATIONS") == 0
    assert None not in [p.poll() for p in before] and other.poll() is None and not place.exists()


@installs
def test_second_copy_that_only_shows_a_notice_is_closed_too(kit, place, running):
    """앱을 두 번 켜면 두 번째는 "이미 실행 중"이라는 창만 띄운다. 그 창이 열려 있어도 설치가 막히지 않는다."""
    import ctypes

    kit.install(kit.setup_old, folder=place)
    app, second = running(place / f"{APP}.exe"), running(place / f"{APP}.exe")
    assert until(lambda: ctypes.windll.user32.FindWindowW(None, f"{APP} notice"))
    assert kit.run(kit.setup_new) != 0 and app.poll() is None and second.poll() is None
    kit.install(kit.setup_new, "/CLOSEAPPLICATIONS")
    assert app.poll() == 0 and second.poll() == 0
    kit.is_exactly(place, kit.new)


PROGRAM = "vendor/llama/llama-server.exe"


def short_path(path: Path) -> Path:
    """짧은 이름(8.3)으로 적은 경로. 이렇게 실행하면 Windows가 알려 주는 프로세스의 경로도 짧은 이름이다. 짧은 이름이 없으면 그대로다."""
    import ctypes

    name = ctypes.create_unicode_buffer(600)
    return Path(name.value) if ctypes.windll.kernel32.GetShortPathNameW(str(path), name, 600) else path


@installs
def test_only_programs_we_installed_or_downloaded_are_ended(kit, place, running, tmp_path):
    """설치한(받은) 그대로인 파일로 실행한 것만 끝낸다. 자리와 이름이 같아도 내용이 다르거나, 내용이 같아도 연결 너머에 있으면 사용자의 것이다."""
    kit.install(kit.setup_old, folder=place)
    replaced = next(name for name in DOWNLOADED if name.endswith("/ffmpeg.exe"))
    mine = [replaced, "llama-server.exe", "vendor/personal/llama-server.exe", "vendor/llama/mine/llama-server.exe"]
    for name in (RUNNABLE, *mine):
        kit.copy_program(place / name, mine=name == replaced)
    outside = tmp_path / "다른 폴더"
    linked = "vendor/ffmpeg/runs2"
    kit.copy_program(outside / "bin/ffmpeg.exe")
    link(place / linked, outside)
    ours = [running(short_path(place / RUNNABLE)), running(place / PROGRAM)]
    theirs = [running(place / name) for name in (*mine, f"{linked}/bin/ffmpeg.exe")] + [running(outside / "bin/ffmpeg.exe")]
    kit.install(kit.setup_new)
    assert None not in [p.poll() for p in ours] and {p.poll() for p in theirs} == {None}
    kit.is_exactly(place, kit.new, RUNNABLE, *mine, f"{linked}/bin/ffmpeg.exe")
    assert kit.uninstall(place) == 0
    assert {p.poll() for p in theirs} == {None}
    assert set(tree(place)) == {*mine, f"{linked}/bin/ffmpeg.exe"}
    os.rmdir(place / linked)


@installs
def test_linked_download_folder_does_not_make_outside_programs_ours(kit, place, running, tmp_path):
    """받은 부품의 bin을 다른 곳으로 옮기고 이어 두었으면, 그곳에서 실행한 프로그램은 내용이 같아도 끝내지 않는다."""
    kit.install(kit.setup_old, folder=place)
    outside = tmp_path / "옮긴 곳"
    kit.copy_program(outside / "ffmpeg.exe")
    folder = (place / RUNNABLE).parent
    link(folder, outside)
    program = running(outside / "ffmpeg.exe")
    kit.install(kit.setup_new)
    assert kit.uninstall(place) == 0
    assert program.poll() is None and folder.is_junction() and sorted(tree(outside)) == ["ffmpeg.exe"]
    os.rmdir(folder)


@installs
def test_program_in_the_way_is_named_and_left_running(kit, place, running):
    """엔진 자리에 사용자가 넣은 프로그램이 폴더를 붙들고 있어 바꿀 수 없으면, 끝내지 않고 무엇을 닫아야 하는지 알린다."""
    kit.install(kit.setup_old, folder=place)
    kit.copy_program(place / PROGRAM, mine=True)
    program = running(place / PROGRAM, cwd=(place / PROGRAM).parent)
    assert kit.run(kit.setup_new) != 0
    assert program.poll() is None
    log = kit.log.read_text(encoding="utf-8", errors="replace")
    assert str(place / PROGRAM) in log.split("닫아야 하는 프로그램:")[1]
    assert (place / "_internal/version.txt").read_text() == "0.1.0" and not (place / ".setup").exists()
    program.kill()
    program.wait()
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, f"{PROGRAM}.이전")


@installs
def test_program_whose_folder_was_swapped_is_not_mistaken_for_the_new_one(kit, place, running):
    """실행한 뒤 폴더째 옮겨지면 Windows는 옛 경로를 알려 준다. 그 자리에 들어온 새 엔진의 내용을 보고 사용자의 프로그램을 끝내면 안 된다."""
    kit.install(kit.setup_old, folder=place)
    kit.copy_program(place / PROGRAM, mine=True)
    program = running(place / PROGRAM)
    assert kit.run(kit.setup_new, "/TESTKILLAT=lifted 사용법.txt") == KILLED
    assert (place / PROGRAM).read_bytes() == kit.exe.read_bytes()
    kit.install(kit.setup_new)
    assert program.poll() is None
    kit.is_exactly(place, kit.new, f"{PROGRAM}.이전")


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
def test_uninstaller_held_for_a_while_is_still_replaced(kit, place):
    """방금 실행한 제거 프로그램은 끝난 뒤에도 Windows나 백신이 더 붙들고 있을 수 있다. Inno가 기다리는 4초보다 오래 붙들어도 업데이트된다."""
    kit.install(kit.setup_old, folder=place)
    held = open(place / "uninstall/unins000.exe", "rb")

    def release():
        until((place / ".setup/new/installed-files.txt").exists, 60)      # 마지막으로 푸는 파일. 곧 제거 프로그램을 바꾼다
        time.sleep(8)
        held.close()

    thread = threading.Thread(target=release)
    thread.start()
    kit.install(kit.setup_new)
    thread.join()
    kit.is_exactly(place, kit.new)
    assert registry(UNINSTALL_KEY, "DisplayVersion") == "0.2.0"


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
@pytest.mark.parametrize("released", [True, False])
def test_app_cannot_be_started_while_its_files_are_being_replaced(kit, place, running, released):
    """잠긴 파일을 기다리는 몇 초 사이에 앱을 켜면, 앱은 켜진 채 파일만 새 버전으로(또는 도로 옛 버전으로) 바뀐다. 그동안은 켤 수 없어야 한다."""
    kit.install(kit.setup_old, folder=place)
    held = open(place / "_internal/app.dll", "rb")
    started = []

    def try_to_start():
        until((place / ".setup/old").exists, 60)
        end = time.monotonic() + 2
        while time.monotonic() < end:
            try:
                started.append(running(place / f"{APP}.exe"))
                break
            except OSError:
                time.sleep(0.05)
        if released:
            held.close()

    thread = threading.Thread(target=try_to_start)
    thread.start()
    code = kit.run(kit.setup_new)
    thread.join()
    held.close()
    assert started == [] and (code == 0) == released
    kit.is_exactly(place, kit.new if released else kit.old)
    assert running(place / f"{APP}.exe").poll() is None      # 끝나면 바로 켤 수 있다


@installs
def test_app_cannot_be_started_while_it_is_being_removed(kit, place, running):
    kit.install(kit.setup_new, folder=place)
    held = open(place / "LICENSE", "rb")                     # 목록에서 실행 파일보다 먼저 나온다
    started = []

    def try_to_start():
        until(lambda: not (place / "models/a.gguf").exists(), 60)
        try:
            started.append(running(place / f"{APP}.exe"))
        except OSError:
            pass
        held.close()

    thread = threading.Thread(target=try_to_start)
    thread.start()
    assert kit.uninstall(place) == 0
    thread.join()
    assert started == [] and not place.exists(), (started, [*place.rglob("*")], uninstall_log(kit)[-3000:])


@installs
def test_window_moves_and_says_why_while_a_file_is_held(kit, place):
    """잠긴 파일을 기다리는 동안 창이 "응답 없음"이 되지 않고, 무엇을 기다리는지 적힌다."""
    kit.install(kit.setup_old, folder=place)
    for make, kind in ((kit.start_setup, WIZARD), (kit.start_uninstall, REMOVING)):
        with open(place / "_internal/app.dll", "rb"):
            process = make(place, "/SILENT", "/SUPPRESSMSGBOXES")
            window = wait_window(f"{APP} ", kind)
            stuck, said = 0, ""
            while window.open and "기다리는 중" not in said:
                stuck += window.ask(WM_NULL, 0.7) is None and window.open
                said = window.words()
            assert "다른 프로그램이 쓰고 있는 파일을 기다리는 중" in said and stuck == 0
            assert until(lambda: str(place / "_internal") in window.words(), 2)
            assert kind != WIZARD or not window.part("취소").enabled
            held = window.part(str(place / "_internal"))
            bar = next(part for part in window.parts() if "Progress" in part.kind and part.kind != kind)
            assert not held.covers(bar) and not held.covers(window.part("기다리는 중")), (held.box, bar.box)
            for _ in range(5):
                assert window.ask(WM_NULL, 0.7) is not None
        process.wait(120)
        if kind == WIZARD:
            kit.is_exactly(place, kit.new)
    log = kit.folder / "uninstall.log"
    assert until(lambda: "Log closed." in log.read_text(encoding="utf-8", errors="replace"), 60)
    assert registry(UNINSTALL_KEY, "DisplayName") is None and (not place.exists() or everything(place) == {})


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
        # 두 번째 업데이트도 막히지 않아야 한다.
        for setup in (kit.setup_new, kit.setup_old, kit.setup_new):
            kit.install(setup)
            left = {name for name in tree(place) if name.startswith(".setup/")}
            assert left == {f".setup/trash/1/{APP}.exe", ".setup/noseout-setup", ".setup/files.txt"}
            assert not [name for name in tree(place) if ".이전" in name]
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
    assert kit.run(kit.setup_new, f"/TESTKILLAT=move{moves}") == KILLED
    # 공간이 모자란 설치 파일은 정리만 하고 멈춘다. 그때 폴더에는 한 버전만 온전히 있어야 한다.
    assert kit.run(kit.setup_huge) != 0
    version = (place / "_internal/version.txt").read_text()
    kit.is_exactly(place, {"0.1.0": kit.old, "0.2.0": kit.new}[version], "내 메모.txt")
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "내 메모.txt")


@installs
@pytest.mark.parametrize("point", ["cleared-old", "cleared-list"])
def test_killed_while_going_back_keeps_user_files(kit, place, point):
    """되돌린 뒤 임시 폴더를 치우다 꺼져도, 새 버전과 이름이 같은 사용자 파일을 새 버전의 것으로 잘못 보지 않는다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "내 메모.txt")
    put_mine(place, "added.txt")
    with open(place / "models/a.gguf", "rb"):
        assert kit.run(kit.setup_new, f"/TESTKILLAT={point}") == KILLED
    assert (place / ".setup").exists()
    assert kit.run(kit.setup_huge) != 0
    kit.is_exactly(place, kit.old, "added.txt", "내 메모.txt")
    assert (place / "added.txt").read_text(encoding="utf-8") == "내 added.txt"


@installs
@pytest.mark.parametrize("point", ["sorted-old", "cleared-old", "cleared-list"])
def test_killed_while_deleting_the_old_version_finishes_next_time(kit, place, point):
    kit.install(kit.setup_old, folder=place)
    put(place, "_internal/내 파일.txt")
    put_mine(place, "added.txt")
    assert kit.run(kit.setup_new, f"/TESTKILLAT={point}") == KILLED
    assert kit.run(kit.setup_huge) != 0
    kit.is_exactly(place, kit.new, "added.txt.이전", "_internal/내 파일.txt")


@installs
def test_files_added_after_a_kill_are_kept(kit, place):
    """바꾸던 중에 꺼진 뒤 사용자가 새 버전의 폴더에 넣은 파일은, 옛 버전으로 되돌릴 때도 남는다. 옮길 수 없으면 되돌리기를 미룬다."""
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, r"/TESTKILLAT=lifted models\a.gguf") == KILLED
    late = place / "_internal/나중 파일.txt"
    assert (place / "_internal/version.txt").read_text() == "0.2.0"
    put(place, "_internal/나중 파일.txt")
    with open(late, "rb"):                            # 다른 프로그램이 쓰고 있어 옮길 수 없다
        assert kit.run(kit.setup_huge) != 0
        assert [p.read_text(encoding="utf-8") for p in place.rglob("나중 파일.txt")] == ["_internal/나중 파일.txt"]
    assert kit.run(kit.setup_huge) != 0
    kit.is_exactly(place, kit.old, "_internal/나중 파일.txt")


@installs
def test_interrupted_update_is_not_touched_while_the_app_is_open(kit, place, running):
    """끊긴 설치를 정리하면 앱의 파일이 바뀌므로, 앱을 닫기 전에는 아무것도 하지 않는다."""
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, "/TESTKILLAT=move14") == KILLED
    app = running(kit.old / f"{APP}.exe")
    before = tree(place)
    assert kit.run(kit.setup_new) != 0
    assert app.poll() is None and tree(place) == before
    kit.install(kit.setup_new, "/CLOSEAPPLICATIONS")
    kit.is_exactly(place, kit.new)


@installs
def test_interrupted_update_can_be_removed(kit, place):
    """목록을 바꾸던 순간에 꺼져 목록이 제자리에 없어도 제거할 수 있다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "내 메모.txt")
    assert kit.run(kit.setup_new, "/TESTKILLAT=lifted installed-files.txt") == KILLED
    assert not (place / "installed-files.txt").exists()
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {"내 메모.txt"}


@installs
def test_read_only_files_do_not_get_in_the_way(kit, place):
    """백업에서 되살린 폴더처럼 모든 파일과 폴더에 읽기 전용 표시가 있어도 업데이트하고 제거한다."""
    def mark(sign: str, *where: str) -> None:
        subprocess.run(["attrib", sign, str(place.joinpath(*where)), "/S", "/D"], check=True)

    kit.install(kit.setup_old, folder=place)
    put(place, "_internal/내 파일.txt")
    mark("+R", "*")
    assert not os.access(place / "uninstall/unins000.dat", os.W_OK)
    before = tree(place)
    assert kit.uninstall(place) != 0 and tree(place) == before    # Inno는 제거 기록이 읽기 전용이면 시작하지 않는다
    kit.install(kit.setup_new)                                    # 설치 파일을 다시 실행하면 풀린다
    kit.is_exactly(place, kit.new, "_internal/내 파일.txt")
    mark("+R", "*")
    mark("-R", "uninstall", "*")
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {"_internal/내 파일.txt"}
    mark("-R", "*")


@installs
def test_file_whose_folder_became_a_file_is_gathered(kit, place):
    """사용자가 만든 폴더와 이름이 같은 파일이 새 버전에 생겼으면, 제자리에 둘 수 없는 파일을 '이전 파일'에 모은다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "added.txt/내 파일.txt")
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "이전 파일/내 파일.txt")
    assert (place / "이전 파일/내 파일.txt").read_text(encoding="utf-8") == "added.txt/내 파일.txt"


@installs
def test_lock_file_that_cannot_be_opened_does_not_mean_the_app_is_open(kit, place):
    put_real(DATA, "app.lock")
    (DATA / "app.lock").chmod(0o444)
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place, "/REMOVEDATA") == 0
    assert not DATA.exists()


@installs
@pytest.mark.parametrize("how", ["/TESTKILLCOPY=1", "/TESTKILLAT=move3", "/TESTKILLAT=move8"])
def test_killed_first_install_can_be_run_again(kit, place, how):
    assert kit.run(kit.setup_new, how, folder=place) == KILLED
    kit.install(kit.setup_new, folder=place)
    kit.is_exactly(place, kit.new)
    assert kit.uninstall(place) == 0
    assert not place.exists()


def link(folder: Path, target: Path) -> None:
    """folder를 target을 가리키는 폴더(junction)로 만든다."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(target)], check=True, capture_output=True)


@installs
def test_removing_everything_deletes_only_what_the_app_made(kit, place):
    kit.install(kit.setup_new, folder=place)
    part = "0a" * 16
    put(place, *DOWNLOADED)
    put_real(place, ALIAS)
    (place / f".ffmpeg-download-{part}").mkdir()
    (place / f".ffmpeg-download-{part}/ffmpeg.zip").write_bytes(BEGINS + b"x" * 1000)
    put_real(DATA, "settings.json", "settings.json.bad-2", "index.sqlite", "index.sqlite-wal", "code.sqlite", "names.sqlite",
             "erase-all.json", "etilqs_aB3dE6gH9jK2mN5", "app.log", "app.log.1", "app.lock", f"runtime/msvcp140-{part}.dll", f"noseout-audio-abcd1234/{part}.wav",
             "noseout-audio-abcd1234/noseout-working", "noseout-pdf-abcd1234/page-1.png", "migrated-from-DigUpWin.json", "startup-error.log",
             "index.sqlite.reading", "index.sqlite.reading.new", "code.sqlite.reading.new", "index.sqlite-shm", "settings.json.ab12cd_9.tmp",
             "erase-all.json.ab12cd_9.tmp", "device.json", "device.json.ab12cd_9.tmp")
    # 이름이 비슷할 뿐인 사용자의 파일
    folder = next(name for name in DOWNLOADED if name.endswith("/ffmpeg.exe")).rsplit("/", 2)[0]
    mine_here = ["내 메모.txt", ".ffmpeg-download-mine/a.mp4", f".ffmpeg-download-{part}/내 영상.mp4", f"{folder}/bin/내 도구.exe", f"{folder}/doc/메모.html",
                 "vendor/ffmpeg/ffmpeg-mine/bin/ffmpeg.exe", "models/koasr-nano-mine.gguf", "_internal/numpy.libs/msvcp140-mine.dll"]
    mine_there = ["내 메모.txt", "사진/a.jpg", "settings.json.backup.tmp", "device.json.backup.tmp", "index.sqlite-backup", "runtime/msvcp140-mine.dll",
                  "noseout-pdf-wxyz1234/page-1.png", "noseout-pdf-wxyz1234/내 문서.pdf", "noseout-audio-내 녹음/a.wav"]
    put(place, *mine_here)
    put(DATA, *mine_there)
    assert kit.uninstall(place, "/REMOVEDATA") == 0
    assert set(tree(place)) == set(mine_here)
    assert set(tree(DATA)) == set(mine_there)


@installs
def test_nothing_behind_a_link_is_deleted(kit, place, tmp_path):
    """사용자가 폴더를 다른 곳으로 옮기고 연결해 두었으면(junction), 그곳에 이름이 같은 파일이 있어도 지우지 않는다."""
    outside = tmp_path / "다른 드라이브"
    kit.install(kit.setup_new, folder=place)
    put(place, *DOWNLOADED)
    put_real(DATA, "settings.json")
    speech = next(name for name in DOWNLOADED if name.endswith("/transcribe.dll")).rsplit("/", 1)[0]
    links = {place / "models": "models", place / "_internal": "_internal", place / speech: "speech", DATA / "runtime": "runtime",
             DATA / "noseout-audio-abcd1234": "sound"}
    put_real(DATA, f"runtime/msvcp140-{'0a' * 16}.dll", f"noseout-audio-abcd1234/{'0a' * 16}.wav")
    outside.mkdir()
    for folder, name in links.items():
        shutil.move(folder, outside / name)
        link(folder, outside / name)
    before = tree(outside)
    assert kit.run(kit.setup_old) != 0                # models가 다른 곳을 가리키면 업데이트하지 않는다
    assert tree(outside) == before
    assert kit.uninstall(place, "/REMOVEDATA") == 0
    assert tree(outside) == before
    assert {p for root in (place, DATA) for p in root.rglob("*") if p.is_junction()} == set(links)
    assert not (place / "LICENSE").exists() and not (place / "vendor/llama").exists() and not (DATA / "settings.json").exists()
    for folder in links:
        os.rmdir(folder)


@installs
def test_uninstaller_behind_a_link_is_not_deleted(kit, place, tmp_path):
    """제거 프로그램의 폴더를 옮기고 이어 두었으면 그곳의 파일을 지우거나 고치지 않고 멈춘다. 제자리에 돌려놓으면 제거된다."""
    outside = tmp_path / "옮긴 제거 프로그램"
    kit.install(kit.setup_old, folder=place)
    shutil.move(place / "uninstall", outside)
    link(place / "uninstall", outside)
    put(outside, "my.txt")
    before = everything(outside)
    assert kit.uninstall(place) != 0 and kit.run(kit.setup_new) != 0
    assert everything(outside) == before and (place / "uninstall").is_junction()
    os.rmdir(place / "uninstall")
    kit.is_exactly(place, kit.old, uninstaller=False)
    shutil.move(outside, place / "uninstall")
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == {"uninstall/my.txt"}


@installs
@pytest.mark.parametrize("folder", [".setup/new", ".setup/old", ".setup/old/models", ".setup/new/vendor"])
def test_interrupted_install_moved_behind_a_link_is_left_alone(kit, place, tmp_path, folder):
    """바꾸던 중에 꺼진 뒤 임시 폴더를 옮기고 이어 두었으면, 되돌리려고 그곳의 파일을 옮기거나 지우지 않는다."""
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, r"/TESTKILLAT=lifted vendor\llama") == KILLED
    outside = tmp_path / "옮긴 곳"
    shutil.move(place / folder, outside)
    link(place / folder, outside)
    put(outside, "사진.jpg")
    before = everything(outside)
    assert kit.run(kit.setup_new) != 0 and kit.uninstall(place) != 0
    assert everything(outside) == before and (place / folder).is_junction()
    os.rmdir(place / folder)
    (outside / "사진.jpg").unlink()
    shutil.move(outside, place / folder)
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new)


@installs
def test_link_in_place_of_unpacked_files_is_kept(kit, place, tmp_path):
    """푸는 도중에 꺼진 뒤 .setup/new를 다른 폴더로 이어 두어도, 그 연결도 그곳의 파일도 없어지지 않는다."""
    outside = tmp_path / "사진"
    put(outside, "사진.jpg")
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, "/TESTKILLCOPY=1") == KILLED
    shutil.rmtree(place / ".setup/new")
    link(place / ".setup/new", outside)
    assert kit.run(kit.setup_new) != 0
    assert (place / ".setup/new").is_junction() and sorted(everything(outside)) == ["사진.jpg"]
    assert kit.uninstall(place) == 0
    assert (place / ".setup/new").is_junction() and sorted(everything(outside)) == ["사진.jpg"]
    assert not (place / "LICENSE").exists()
    os.rmdir(place / ".setup/new")


@installs
def test_file_replaced_by_a_link_is_kept(kit, place, tmp_path):
    """설치한 파일 하나를 옮기고 심볼릭 링크로 이어 두었으면, 내용이 같아도 링크를 지우지 않는다."""
    outside = tmp_path / "옮긴 파일"
    outside.mkdir()
    kit.install(kit.setup_old, folder=place)
    for name in ("LICENSE", "removed.txt"):
        shutil.move(place / name, outside / name)
        symlink(place / name, outside / name)
    kit.install(kit.setup_new)
    assert (place / "LICENSE.이전").is_symlink() and (place / "removed.txt").is_symlink()
    assert kit.uninstall(place) == 0
    assert (place / "LICENSE.이전").is_symlink() and (place / "removed.txt").is_symlink()
    assert sorted(tree(outside)) == ["LICENSE", "removed.txt"]


@installs
def test_app_folder_moved_to_another_place_and_linked(kit, place, tmp_path, running):
    """앱 폴더를 다른 드라이브로 옮기고 원래 자리에 연결(junction)을 두고 쓴다. 똑같이 업데이트하고 제거하되 사용자의 파일과 연결은 남긴다."""
    moved = tmp_path / "다른 드라이브"
    kit.install(kit.setup_old, folder=place)
    put(place, *DOWNLOADED, "내 메모.txt", "_internal/내 파일.txt")
    shutil.move(place, moved)
    link(place, moved)
    put_mine(moved, "LICENSE")
    engine = running(place / "vendor/llama/llama-server.exe")       # Windows는 이 프로세스의 경로를 옮긴 곳으로 알려 준다
    mine = ["내 메모.txt", "_internal/내 파일.txt", "LICENSE.이전"]
    try:
        kit.install(kit.setup_new)
        assert engine.poll() is not None and place.is_junction()
        kit.is_exactly(moved, kit.new, *DOWNLOADED, *mine)
        put_mine(moved, "licenses/common.txt")
        assert kit.uninstall(place) == 0
        assert place.is_junction() and set(tree(moved)) == {*mine, "licenses/common.txt"}
        shutil.rmtree(moved)
        moved.mkdir()
        kit.install(kit.setup_new, folder=place)      # 빈 폴더를 가리키는 연결에도 설치한다
        assert kit.uninstall(place) == 0
        assert place.is_junction() and everything(moved) == {}
    finally:
        os.rmdir(place)


@installs
@pytest.mark.parametrize("what", ["앱의 설정", "다른 프로그램", "깨진 연결"])
def test_nothing_is_deleted_when_the_settings_folder_is_a_link(kit, place, tmp_path, what):
    """설정 폴더가 다른 곳으로 연결되어 있으면 그곳에 무엇이 있든 하나도 지우지 않고, 어디인지 알린다."""
    target = tmp_path / "옮긴 곳"
    kit.install(kit.setup_new, folder=place)
    put_real(target, "settings.json", "index.sqlite", "app.log", f"runtime/msvcp140-{'0a' * 16}.dll", "noseout-pdf-abcd1234/page-1.png")
    if what == "다른 프로그램":                     # NoseOut의 설정과 키 이름까지 같다
        (target / "settings.json").write_text('{"product": "Other", "hotkey": "Ctrl+A", "exclusions": []}', encoding="utf-8")
    link(DATA, target)
    if what == "깨진 연결":
        shutil.rmtree(target)
    before = everything(target)
    try:
        assert kit.uninstall(place, "/REMOVEDATA") == 0
        assert DATA.is_junction() and everything(target) == before and not place.exists()
        told = (kit.folder / "uninstall.log").read_text(encoding="utf-8").split("설정과 읽은 내용은 지우지 않았습니다")[1]
        assert f"연결: {DATA}" in told and (f"실제 폴더: {target.resolve()}" in told) == target.exists()
    finally:
        os.rmdir(DATA)


class Removal:
    """제거 창을 사람처럼 누른다. "제거할까요?"에 예를 누른 뒤 나오는 창이 self.question이다."""

    def __init__(self, kit: Kit, folder: Path):
        self.kit, self.title = kit, f"{APP} 제거"
        self.process = kit.start_uninstall(folder)
        first = wait_window(self.title, BOX)
        first.choose(YES)
        self.question = wait_window(self.title, BOX, QUESTION, but=(first.handle,))

    def finish(self, *, left: bool = False) -> None:
        """마지막 알림을 닫는다. left는 그 앞에 '남겨 둔 파일이 있습니다'가 나와야 하는가."""
        seen = [self.question.handle]
        for _ in range(1 + left):
            last = wait_window(self.title, BOX, but=tuple(seen))
            seen.append(last.handle)
            last.confirm()
        self.closed()
        assert ("남긴 파일이 있음" in (self.kit.folder / "uninstall.log").read_text(encoding="utf-8")) == left
        assert registry(UNINSTALL_KEY, "DisplayName") is None

    def closed(self) -> None:
        log = self.kit.folder / "uninstall.log"
        assert until(lambda: "Log closed." in log.read_text(encoding="utf-8", errors="replace"), 60)
        self.process.wait(60)


OLD_LABEL = f"예전 이름({OLD.name})으로 쓰던 설정과 읽은 내용도 지우기"
OLD_FILES = ("settings.json", "index.sqlite", "index.sqlite-wal", "names.sqlite", "app.log")


@installs
def test_settings_under_the_old_name_are_asked_about_and_removed(kit, place, tmp_path):
    """설정을 지워도 예전 이름의 폴더가 남아 있으면 다시 설치했을 때 앱이 거기서 도로 옮겨 온다. 있는 사람에게만, 꺼 둔 채로 묻는다."""
    target = tmp_path / "내 문서"
    put(target, "settings.json")
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json", "index.sqlite")
    put_real(OLD, *OLD_FILES)
    put(OLD, "내 메모.txt", "사진/a.jpg")
    link(OLD / "runtime", target)
    try:
        removal = Removal(kit, place)
        form = removal.question
        old = form.part(OLD_LABEL)
        assert form.part("남기기").checked and not old.checked and not old.enabled
        assert "다시 설치했을 때 예전 설정과 읽은 내용이 돌아옵니다" in form.words()
        form.press("지우기")
        assert until(lambda: old.enabled) and not old.checked      # 지우기를 골라도 저절로 켜지지 않는다
        form.press(OLD_LABEL)
        assert until(lambda: old.checked)
        form.press("남기기")                                       # 마음을 바꾸면 도로 꺼진다
        assert until(lambda: not old.enabled) and not old.checked
        form.press("지우기")
        assert until(lambda: old.enabled)
        form.press(OLD_LABEL)
        assert until(lambda: old.checked)
        form.press("제거")
        removal.finish(left=True)
        told = (kit.folder / "uninstall.log").read_text(encoding="utf-8").split("남긴 파일이 있음:")[1][:200]
        assert str(OLD) in told and str(place) not in told and f"{DATA}\n" not in told
        assert not DATA.exists() and not place.exists()
        assert set(everything(OLD)) >= {"내 메모.txt", "사진/", "사진/a.jpg"} and not {*OLD_FILES} & set(everything(OLD))
        assert (OLD / "runtime").is_junction() and set(everything(target)) == {"settings.json"}
    finally:
        os.rmdir(OLD / "runtime")


@installs
@pytest.mark.parametrize("what", ["끄고 지우기", "남기기", "묻지 않는 제거"])
def test_settings_under_the_old_name_stay_unless_chosen(kit, place, what):
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    put_real(OLD, *OLD_FILES)
    if what == "묻지 않는 제거":
        assert kit.uninstall(place, "/REMOVEDATA") == 0
    else:
        removal = Removal(kit, place)
        if what == "끄고 지우기":
            removal.question.press("지우기")
            assert until(lambda: removal.question.part("지우기").checked)
        removal.question.press("제거")
        removal.finish()
    assert set(everything(OLD)) == set(OLD_FILES) and DATA.exists() == (what == "남기기")


@installs
@pytest.mark.parametrize("old", ["없음", "앱의 것이 아님", "연결"])
def test_old_name_is_asked_about_only_when_it_can_be_removed(kit, place, tmp_path, old):
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    target = tmp_path / "옮긴 곳"
    put_real(target, *OLD_FILES)
    if old == "앱의 것이 아님":
        put(OLD, "내 메모.txt")
    elif old == "연결":
        link(OLD, target)
    try:
        removal = Removal(kit, place)
        assert removal.question.part(OLD_LABEL) is None
        assert (f"실제 폴더: {target.resolve()}" in removal.question.words()) == (old == "연결")
        removal.question.press("지우기")
        assert until(lambda: removal.question.part("지우기").checked)
        removal.question.press("제거")
        removal.finish()          # 지우기로 하지 않은 폴더는 '남겨 둔 파일'로 알리지 않는다
        assert not DATA.exists() and set(everything(target)) == set(OLD_FILES)
        assert (OLD / "내 메모.txt").exists() == (old == "앱의 것이 아님") and OLD.is_junction() == (old == "연결")
    finally:
        if old == "연결":
            os.rmdir(OLD)


@installs
@pytest.mark.parametrize("received", [False, True])
def test_removal_says_that_received_parts_go_too(kit, place, received):
    """[남기기]는 설정과 색인만 남긴다. 받은 부품이 있는 사람에게는 다시 받아야 한다고 미리 알린다."""
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    put(place, *(DOWNLOADED if received else ["내 메모.txt"]))
    removal = Removal(kit, place)
    assert ("함께 지워집니다" in removal.question.words()) == received
    removal.question.press("제거")
    removal.finish(left=not received)
    assert DATA.exists() and place.exists() != received


@installs
@pytest.mark.parametrize("which, title, button", [("old", "낮은 버전으로 바꾸기", "낮은 버전 설치"), ("new", "다시 설치", "다시 설치")])
def test_lower_and_same_versions_are_not_called_an_update(kit, place, which, title, button):
    kit.install(kit.setup_new, folder=place)
    window = kit.start_wizard(getattr(kit, f"setup_{which}"))
    words = window.words()
    assert window.part(title) and window.part(button).enabled and "업데이트" not in words
    assert ("0.2.0이 더 새 버전입니다. 일부러 낮추려는 것이 아니면 [취소]를 누르세요." in words) == (which == "old")
    end_windows(f"{APP} ")
    kit.is_exactly(place, kit.new)


@installs
def test_folder_with_other_files_shows_the_new_place(kit, place):
    """새 폴더로 바꿔 적었다고 하면서 고른 폴더만 보이면 어디에 설치되는지 알 수 없다."""
    put(place, "내 메모.txt")
    log = kit.folder / "wizard.log"
    window = kit.start_wizard(kit.setup_new, f"/DIR={place}", f"/LOG={log}")
    window.press("설치")
    box = wait_window(f"{APP} ", BOX, but=(window.handle,))
    assert f"고른 폴더: {place}" in (text := log.read_text(encoding="utf-8")) and f"설치할 폴더: {place / APP}" in text
    box.confirm()
    assert until(lambda: str(place / APP) in window.words())
    end_windows(f"{APP} ")
    assert everything(place) == {"내 메모.txt": "내 메모.txt".encode()}


@installs
def test_old_settings_in_use_are_left_alone(kit, place):
    """예전 이름의 앱이 아직 켜져 있으면 그 폴더에서 아무것도 지우지 않는다."""
    import ctypes

    kit.install(kit.setup_new, folder=place)
    put_real(OLD, *OLD_FILES, "app.lock")
    files = ctypes.WinDLL("kernel32")
    files.CreateFileW.restype, files.CloseHandle.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    lock = files.CreateFileW(str(OLD / "app.lock"), 0xC0000000, 1, None, 3, 0, None)      # Qt의 QLockFile처럼 읽기만 허용하고 연다
    try:
        assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
        assert set(everything(OLD)) == {*OLD_FILES, "app.lock"}
    finally:
        files.CloseHandle(lock)
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
    assert not OLD.exists()


@installs
@pytest.mark.parametrize("broken", [False, True])
def test_linked_settings_are_said_to_stay_from_the_start(kit, place, tmp_path, broken):
    """설정 폴더가 다른 곳으로 연결되어 있으면 지울 수 있는 것처럼 묻지 않는다."""
    kit.install(kit.setup_new, folder=place)
    target = tmp_path / "옮긴 곳"
    put_real(target, "settings.json", "index.sqlite")
    link(DATA, target)
    if broken:
        shutil.rmtree(target)
    before = everything(target)
    try:
        removal = Removal(kit, place)
        assert removal.question.part("지우기") is None and removal.question.part("제거", button=True).default
        assert f"연결: {DATA}" in removal.question.words()
        removal.question.press("취소")
        removal.closed()
        kit.is_exactly(place, kit.new)
        removal = Removal(kit, place)
        removal.question.press("제거")
        removal.finish()
        told = (kit.folder / "uninstall.log").read_text(encoding="utf-8")
        assert told.count("설정과 읽은 내용은 지우지 않습니다") == 1 and "설정과 읽은 내용은 지우지 않았습니다" not in told
        assert f"연결: {DATA}" in told and (f"실제 폴더: {target.resolve()}" in told) != broken
        assert DATA.is_junction() and everything(target) == before and not place.exists()
    finally:
        os.rmdir(DATA)


@installs
def test_app_started_while_the_question_is_open_is_noticed(kit, place, running):
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    removal = Removal(kit, place)
    app = running(place / f"{APP}.exe")
    removal.question.press("제거")
    again = wait_window(removal.title, BOX, but=(removal.question.handle,))      # "켜져 있습니다"
    assert app.poll() is None
    again.choose(CANCEL)
    removal.closed()
    assert app.poll() is None
    kit.is_exactly(place, kit.new)


@installs
def test_settings_are_removed_as_usual_when_the_whole_user_folder_was_moved(kit, place, tmp_path, monkeypatch):
    """사용자 폴더를 통째로 옮기고 연결해 쓰는 PC. 설정 폴더 자체는 연결이 아니라 앱이 만든 폴더이므로, 앱이 만드는 이름만 지운다."""
    user, moved = tmp_path / "사용자", tmp_path / "옮긴 사용자 폴더"
    data = moved / "AppData/Local" / APP
    kit.install(kit.setup_new, folder=place)
    put_real(data, "settings.json", "index.sqlite", f"runtime/msvcp140-{'0a' * 16}.dll")
    put(data, "내 메모.txt")
    link(user, moved)
    monkeypatch.setenv("USERPROFILE", str(user))      # Windows는 이 값으로 %LOCALAPPDATA%를 찾는다
    try:
        assert kit.uninstall(place, "/REMOVEDATA") == 0
        assert set(everything(data)) == {"내 메모.txt"} and user.is_junction()
    finally:
        os.rmdir(user)


@installs
def test_downloaded_parts_and_settings_are_removed_completely(kit, place):
    kit.install(kit.setup_new, folder=place)
    put(place, *DOWNLOADED)
    put_real(place, ALIAS)
    unpacked = place / f".transcribe-download-{'0a' * 16}/expanded/a/b.dll"          # 예전 버전이 꺼내다 만 것
    unpacked.parent.mkdir(parents=True)
    unpacked.write_bytes(DOWNLOADED[0].encode())
    put_real(DATA, "settings.json", "index.sqlite", f"runtime/msvcp140-{'0a' * 16}.dll")
    (place / "LICENSE").chmod(0o444)                  # 읽기 전용이 된 파일도 남기지 않는다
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
    cache = Path(os.environ["ProgramData"]) / "Package Cache"
    found = [p for p in cache.glob("*/VC_redist.x64.exe") if (runtime_setup.file_version(p) or (0,))[:2] >= runtime_setup.MIN_VERSION]
    if not found:
        pytest.skip("이 PC에 Microsoft가 서명한 14.44 이상의 런타임 설치 파일이 없다")

    def answer(path: Path) -> str:
        result = tmp_path / "answer.txt"
        result.unlink(missing_ok=True)
        kit.run(kit.setup_new, f"/TESTSIGNATURE={path}", f"/TESTANSWER={result}")
        return result.read_text()

    genuine = tmp_path / "진짜 파일.exe"
    shutil.copy2(found[0], genuine)
    assert answer(genuine) == "trusted"
    data = bytearray(genuine.read_bytes())
    data[len(data) // 4] ^= 1
    (tmp_path / "changed.exe").write_bytes(data)
    assert answer(tmp_path / "changed.exe") == "rejected"
    # Microsoft가 서명했고 버전도 높지만 런타임 설치 파일이 아닌 것
    assert answer(Path(os.environ["SystemRoot"]) / "System32/vcruntime140.dll") == "rejected"
    assert answer(kit.exe) == "rejected"                               # 서명 없음
    import sys

    assert answer(Path(sys.base_prefix) / "python314.dll") == "rejected"   # 다른 곳이 서명함


# ---------------------------------------------------------------- 앱이 만든 것으로 확인된 파일만 바꾸거나 지운다


def uninstall_log(kit: Kit) -> str:
    return (kit.folder / "uninstall.log").read_text(encoding="utf-8", errors="replace")


@installs
@pytest.mark.parametrize("first", [False, True])
def test_files_put_into_the_temporary_folders_are_kept(kit, place, first):
    """.setup에 만든 것은 기록해 둔 그 파일만 지운다. 그곳에 넣은 사용자의 파일은 이름이 새 버전의 파일과 같아도 남는다."""
    if not first:
        kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, "/TESTKILLCOPY=1", folder=place) == KILLED
    assert (place / ".setup/files.txt").exists()
    put(place, ".setup/new/_internal/내 메모.txt", ".setup/new/사진.jpg", ".setup/trash/1/문서.txt")
    (place / ".setup/new/LICENSE").unlink()
    put_mine(place, ".setup/new/LICENSE")
    put(place, "uninstall/is-ABCDEFGHIJ.tmp")                     # Inno Setup이 쓰는 이름의 틀과 같다
    kit.install(kit.setup_new, folder=place)
    mine = {"_internal/내 메모.txt": "내 메모", "사진.jpg": "사진", "이전 파일/1/문서.txt": "문서", "LICENSE.이전": "내 ", "uninstall/is-ABCDEFGHIJ.tmp": "is-"}
    if first:          # 앱의 목록이 아직 없는 폴더에 있던 것은 모두 한곳에 모인다
        mine = {"이전 파일/_internal/내 메모.txt": "내 메모", "이전 파일/사진.jpg": "사진", "이전 파일/1/문서.txt": "문서",
                "이전 파일/LICENSE": "내 ", "uninstall/is-ABCDEFGHIJ.tmp": "is-"}
    found = tree(place)
    assert {name for name in found if "이전" in name or "내 메모" in name or "사진" in name} == set(mine) - {"uninstall/is-ABCDEFGHIJ.tmp"}
    assert all(start in found[name].decode() for name, start in mine.items())
    assert not (place / ".setup").exists() and found["LICENSE"] == b"LICENSE"
    assert kit.uninstall(place) == 0
    assert set(tree(place)) == set(mine)


@installs
def test_update_broken_off_by_the_first_installer_is_still_cleaned(kit, place):
    """기록을 남기지 않던 예전 설치 프로그램이 끊겼어도, 목록과 내용이 같은 파일은 지우고 모르는 것은 모아 둔다."""
    kit.install(kit.setup_old, folder=place)
    assert kit.run(kit.setup_new, "/TESTKILLAT=move1") == KILLED
    (place / ".setup/files.txt").unlink()
    put(place, ".setup/new/사진.jpg")
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new, "사진.jpg")


@installs
def test_folder_for_unfinished_parts_loses_only_what_the_app_made(kit, place, tmp_path):
    """앱(stash.py)이 적은 기록을 제거 프로그램이 읽는다. 기록에 없는 파일, 이름은 같아도 다른 파일, 다른 이름으로도 이어진 파일의 내용은 그대로다."""
    kit.install(kit.setup_new, folder=place)
    folder = place / f".ffmpeg-download-{'cd' * 16}"
    made = stash.Stash.make(iter([folder]), "0" * 64)
    for name in ("download", "files/bin/ffmpeg.exe", "files/LICENSE.txt"):
        with made.create(name) as out:
            out.write(b"made by the app")
    made.close()
    os.link(folder / "download", tmp_path / "다른 이름.zip")
    (folder / "files/LICENSE.txt").unlink()
    put(folder, "files/LICENSE.txt", "files/내 영상.mp4", "내 메모.txt")          # 앱이 만든 이름에 새로 넣은 파일
    copied = place / f".ffmpeg-download-{'ef' * 16}"                              # 통째로 복사한 폴더의 기록은 이 폴더의 것이 아니다
    shutil.copytree(folder, copied)
    whole = tree(copied)
    empty = stash.Stash.make(iter([place / f".transcribe-download-{'cd' * 16}"]), "0" * 64)
    empty.close()
    assert kit.uninstall(place) == 0
    assert set(tree(folder)) == {"files/LICENSE.txt", "files/내 영상.mp4", "내 메모.txt"}
    assert (tmp_path / "다른 이름.zip").read_bytes() == b"made by the app"
    assert tree(copied) == whole and {p.name for p in place.iterdir()} == {folder.name, copied.name}


@installs
def test_a_record_does_not_decide_what_the_uninstaller_deletes(kit, place, tmp_path):
    """기록에 적혀 있고 번호까지 맞아도, 앱이 쓰는 자리의 파일이 아니면 남긴다. 부품의 자리 옆에 앱이 만든 임시 파일은 그 폴더를 이어 두었어도 지운다."""
    kit.install(kit.setup_new, folder=place)
    folder, outside, part = place / f".ffmpeg-download-{'cd' * 16}", tmp_path / "notes", next(name for name in DOWNLOADED if name.startswith("vendor/ffmpeg/"))
    outside.mkdir()
    link(place / Path(part).parent, outside)
    made = stash.Stash.make(iter([folder]), "0" * 64)
    names = ["../notes/mine.noseout-part", "../notes/mine.txt.12345678.noseout-part", f"../{part}.noseout-part", f"../{part}.1234567g.noseout-part",
             "../../mine.noseout-part", "mine.txt", "files/linked/behind.txt", (outside / "whole.txt").as_posix()]
    link(folder / "files/linked", outside)
    for name in names:
        Path(os.path.normpath(folder / name)).parent.mkdir(parents=True, exist_ok=True)
        with made.create(name) as out:
            out.write(b"mine")
    for name in ("files-2/bin/ffmpeg.exe", f"../{part}.12ab34cd.noseout-part", "download"):
        with made.create(name) as out:
            out.write(b"made by the app")
    made.close()
    try:
        assert kit.uninstall(place) == 0
        assert [(folder / name).read_bytes() for name in names] == [b"mine"] * len(names)
        assert {path.name for path in folder.iterdir()} == {"mine.txt", "files"} and len(list(outside.iterdir())) == 4
    finally:
        os.rmdir(folder / "files/linked")
        os.rmdir(place / Path(part).parent)


@installs
def test_unfinished_folder_without_a_record_is_checked_by_its_contents(kit, place):
    """기록을 남기지 않던 예전 버전의 폴더. 받을 파일의 앞부분과 같은 것만 지우고, 사용자가 넣은 동영상은 이름이 같아도 남긴다."""
    kit.install(kit.setup_new, folder=place)
    ours, mine = place / UNFINISHED, place / f".transcribe-download-{'cd' * 16}"
    put(ours, "in-use", "내 메모.txt")
    (ours / "in-use").write_bytes(b"")
    (ours / "download").write_bytes(BEGINS + b"x" * 5000)
    put(mine, "download", "in-use", "files/a.dll")
    assert kit.uninstall(place) == 0
    assert set(tree(ours)) == {"내 메모.txt"} and set(tree(mine)) == {"download", "in-use", "files/a.dll"}


@installs
@pytest.mark.parametrize("released", [True, False])
def test_nothing_is_replaced_while_the_program_cannot_be_held(kit, place, released):
    """실행 파일을 잡지 못하면 바꾸는 동안 앱이 켜지는 것을 막을 수 없다. 기다려도 안 되면 바꾸지도 지우지도 않는다."""
    kit.install(kit.setup_old, folder=place)
    held = open(place / f"{APP}.exe", "rb")
    thread = None
    if released:
        def release():
            until((place / ".setup/new/installed-files.txt").exists, 60)
            time.sleep(1)
            held.close()

        thread = threading.Thread(target=release)
        thread.start()
    try:
        if released:
            code = kit.run(kit.setup_new)
        else:
            child = kit.start_setup(place, "/VERYSILENT", "/SUPPRESSMSGBOXES", f"/LOG={kit.log}")
            while (code := child.poll()) is None:          # 바꾸기 시작한 적도 없어야 한다
                assert not (place / ".setup/old").exists()
                time.sleep(0.02)
        kit.is_exactly(place, kit.new if released else kit.old)
        assert (code == 0) == released
        if not released:
            assert "실행 파일을 잡아 두지 못함" in kit.log.read_text(encoding="utf-8", errors="replace")
            assert kit.uninstall(place) != 0
            kit.is_exactly(place, kit.old)
    finally:
        held.close()
        if thread:
            thread.join()
    kit.install(kit.setup_new)
    kit.is_exactly(place, kit.new)


@installs
def test_program_that_cannot_be_held_is_explained_and_tried_again(kit, place):
    kit.install(kit.setup_old, folder=place)
    held = open(place / f"{APP}.exe", "rb")
    try:
        window = kit.start_wizard(kit.setup_new)
        window.press("업데이트")
        box = wait_window(f"{APP} ", BOX, but=(window.handle,))
        assert {name for name in tree(place) if not name.startswith((".setup/", "uninstall/"))} == set(tree(kit.old)) | {"installed-files.txt"}
        held.close()
        box.choose(4)                                     # [다시 시도]
        assert until(lambda: window.part("마침", button=True), 90)
        end_windows(f"{APP} ")
        kit.is_exactly(place, kit.new)
    finally:
        held.close()


@installs
def test_uninstaller_held_for_a_while_is_removed_without_an_error(kit, place):
    """마지막으로 제거 프로그램 자신을 지울 때는 진행 화면이 이미 닫혔다. 그때 오래 기다려도 오류 창이 뜨지 않는다."""
    kit.install(kit.setup_new, folder=place)
    held = open(place / "uninstall/unins000.exe", "rb")

    def release():
        until(lambda: not (place / "uninstall/unins000.dat").exists(), 60)
        time.sleep(6)                                     # Inno Setup은 3초쯤 해 보고 넘어간다
        held.close()

    thread = threading.Thread(target=release)
    thread.start()
    assert kit.uninstall(place) == 0
    thread.join()
    assert "raised an exception" not in uninstall_log(kit) and not place.exists()


@installs
def test_uninstaller_that_cannot_be_removed_is_not_called_a_user_file(kit, place):
    kit.install(kit.setup_new, folder=place)
    with open(place / "uninstall/unins000.exe", "rb"):
        assert kit.uninstall(place) == 0
    log = uninstall_log(kit)
    assert set(tree(place)) == {"uninstall/unins000.exe"}
    assert "제거 프로그램(uninstall\\unins000.exe)을 다른 프로그램이 쓰고 있어" in log and "남긴 파일이 있음" not in log


@installs
def test_removal_asks_again_while_the_program_cannot_be_held(kit, place):
    """제거를 시작하기 전에는 기다리는 것을 보일 화면이 없다. 곧 까닭을 알리고, 놓아 준 뒤 [다시 시도]를 누르면 이어서 지운다."""
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    before = set(place.rglob("*"))
    with open(place / f"{APP}.exe", "rb"):
        removal = Removal(kit, place)
        removal.question.press("제거")
        box = wait_window(removal.title, BOX, but=(removal.question.handle,))
        assert set(place.rglob("*")) == before            # 제거 프로그램이 자기 기록을 열고 있어 내용은 읽을 수 없다
    box.choose(4)                                         # [다시 시도]
    removal.question = box
    removal.finish()
    assert not place.exists() and DATA.exists()


@installs
def test_file_made_while_waiting_to_remove_another_is_kept(kit, place):
    """잠긴 파일을 다시 지워 보는 사이에 이미 지운 자리에 새로 생긴 파일은 다른 파일이다."""
    kit.install(kit.setup_new, folder=place)
    held = open(place / "_internal/app.dll", "rb")

    def write_again():
        if until(lambda: not (place / "LICENSE").exists(), 60):
            (place / "LICENSE").write_bytes((kit.new / "LICENSE").read_bytes())      # 내용까지 같다
        time.sleep(0.7)
        held.close()

    thread = threading.Thread(target=write_again)
    thread.start()
    assert kit.uninstall(place) == 0
    thread.join()
    assert set(tree(place)) == {"LICENSE"}


@installs
def test_index_in_use_is_left_whole(kit, place):
    """색인과 딸린 파일은 함께 있어야 쓸 수 있다. 하나라도 다른 프로그램이 쓰고 있으면 그 묶음을 모두 남기고 알린다."""
    kit.install(kit.setup_new, folder=place)
    index = ("index.sqlite", "index.sqlite-wal", "index.sqlite-shm")
    for folder in (DATA, OLD):
        put_real(folder, *index, "names.sqlite", "settings.json", "app.log")
    with open(DATA / index[1], "rb"), open(OLD / index[0], "rb"):
        started = time.monotonic()
        assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
        assert time.monotonic() - started < 60
    assert set(tree(DATA)) == set(tree(OLD)) == set(index)
    told = uninstall_log(kit).split("지우지 못한 파일이 있습니다")[1]
    assert str(DATA) in told and str(OLD) in told
    # 기다리는 시간은 모두 합친 것이다: 첫 묶음에서 다 썼으면 둘째 묶음에서는 더 기다리지 않는다
    times = [float(line[17:19]) + float(line[20:23]) / 1000 + 60 * float(line[14:16])
             for line in uninstall_log(kit).splitlines() if "쓰고 있어 함께 남김" in line]
    assert len(times) == 2 and (times[1] - times[0]) % 3600 < 2


MINE = {"index.sqlite": b"SQLite format 3\0" + b"\0" * 100, "settings.json": b'{"product": "Other", "hotkey": "Ctrl+A", "exclusions": []}',
        "app.log": b"my own notes", "names.sqlite": b"names", "app.lock": b"mine", "index.sqlite-wal": b"wal",
        "app.log.1": b"NoseOut log 2026", "startup-error.log": b"Traceback (most recent call last):\n  my.py", "index.sqlite.reading": b"my books",
        "index.sqlite.reading.new": b"my new books", "code.sqlite.reading.new": b'{"path": "my books"}',
        "erase-all.json": b'{"mine": 1}', "erase-all.json.ab12cd_9.tmp": b"x", "device.json": b'{"device": "my phone"}', "device.json.ab12cd_9.tmp": b"y",
        "etilqs_aB3dE6gH9jK2mN5": b"SQLite format 3\0mine",
        "noseout-pdf-ab12cd_9/page-1.png": b"my picture", "noseout-pdf-ab12cd_9/noseout-working": b"mine"}


@installs
def test_files_that_only_have_the_same_names_are_not_settings(kit, place):
    """이름이 같아도 앱의 표가 든 색인, 앱의 설정, 앱의 기록이 아니면 묻지도 지우지도 않는다."""
    kit.install(kit.setup_new, folder=place)
    for folder in (DATA, OLD):
        for name, data in MINE.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(data)
    removal = Removal(kit, place)
    assert removal.question.kind == BOX and removal.question.part("지우기") is None      # 바로 "제거했습니다"
    removal.question.confirm()
    removal.closed()
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
    assert tree(DATA) == tree(OLD) == MINE
    # 진짜 설정과 이름 목록이 곁에 있어도 그것만 지운다
    others = {name: data for name, data in MINE.items() if name not in ("settings.json", "names.sqlite")}
    for folder in (DATA, OLD):
        put_real(folder, "settings.json", "names.sqlite", "code.sqlite", "code.sqlite-wal")
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
    assert tree(DATA) == tree(OLD) == others


def rewriting(folder: Path) -> Path:
    """앱과 같은 방법으로 색인을 다시 쓰는 도중에 SQLite가 만든 사본. 끝나면 SQLite가 지우므로 그 전에 베낀다(전원이 나가면 남는 것)."""
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("etilqs", "db"):
        (folder.parent / name).mkdir(exist_ok=True)
    code = """if True:
        import shutil, sqlite3, sys
        from pathlib import Path
        from noseout import erase
        made, db, kept = map(Path, sys.argv[1:])
        erase.temp_files_here(made)
        db = sqlite3.connect(db)
        db.executescript("CREATE TABLE t(x); WITH n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 9000) INSERT INTO t SELECT randomblob(900) FROM n")
        def copy():
            for file in made.glob("etilqs_*"):
                if file.stat().st_size and not (kept / file.name).exists():
                    shutil.copy2(file, kept / file.name)
            return 0
        db.set_progress_handler(copy, 1000)
        db.execute("VACUUM")
        db.set_progress_handler(None, 0)
        assert not list(made.glob("etilqs_*"))
    """
    subprocess.run([sys.executable, "-c", code, str(folder.parent / "etilqs"), str(folder.parent / "db" / "a.sqlite"), str(folder)], check=True,
                   env=os.environ | {"PYTHONPATH": str(ROOT / "src")})
    for name in ("etilqs", "db"):
        shutil.rmtree(folder.parent / name)
    found = list(folder.glob("etilqs_*"))
    assert len(found) == 1
    return found[0]


@installs
def test_what_an_unfinished_erase_left_is_removed(kit, place, tmp_path):
    """'저장된 내용 모두 지우기'나 색인을 다시 쓰는 일이 끝나기 전에 꺼진 뒤 제거한다: 지우겠다고 한 것은 하나도 남지 않고, 사용자의 파일은 남는다."""
    kit.install(kit.setup_new, folder=place)
    half = DATA.with_name(f"{DATA.name}.migrating-123-00aa11bb")
    beside = DATA.with_name(f"{DATA.name}.migrating-mine")
    working = "noseout-video-ab12cd_9"
    try:
        put_real(DATA, "erase-all.json", "index.sqlite-wal", "index.sqlite-shm", "index.sqlite.reading", "index.sqlite.reading.new", f"{working}/noseout-working",
                 f"{working}/{'0a' * 16}.wav", f"{working}/frame-{'0a' * 16}-000001.jpg")     # 색인은 먼저 지워졌다
        for name in ("code.sqlite", "app.log", "noseout-audio-ab12cd_9/noseout-working", f"{working}/{'0b' * 16}.wav"):
            (DATA / name).parent.mkdir(exist_ok=True)
            (DATA / name).touch()                            # 지울 권한이 없어 비우기만 했거나 만들자마자 꺼졌다
        (DATA / "noseout-pdf-ab12cd_9").mkdir()
        copied = rewriting(tmp_path / "kept")
        shutil.copy2(copied, DATA / copied.name)
        put(DATA, f"{working}/내 영상.mp4")
        put_real(half, "index.sqlite", "settings.json")
        put(half, "mine.txt")
        put_real(beside, "index.sqlite")
        put_real(OLD, "settings.json", "index.sqlite")
        (OLD / "app.log").write_bytes(b"2026-10-31 12:34:56,789 INFO startup entry moved to the current exe\n")                 # 기록에 표지가 없던 버전
        (OLD / "startup-error.log").write_bytes(b'Traceback (most recent call last):\n  File "run_app.py", line 34, in <module>\n')
        assert kit.uninstall(place, "/REMOVEDATA", "/TESTREMOVEOLD") == 0
        assert set(everything(DATA)) == {f"{working}/", f"{working}/내 영상.mp4"} and not OLD.exists()
        assert set(tree(half)) == {"mine.txt"} and set(tree(beside)) == {"index.sqlite"}
        told = uninstall_log(kit).split("남긴 파일이 있음:")[1]
        assert str(DATA) in told and str(half) in told
    finally:
        shutil.rmtree(half, ignore_errors=True)
        shutil.rmtree(beside, ignore_errors=True)


NOTES = ("index.sqlite.reading", "index.sqlite.reading.new", "code.sqlite.reading", "code.sqlite.reading.new")


def notes_by_the_app(folder: Path) -> list[bytes]:
    """앱이 적는 쪽지의 모양마다 하나씩과, 그것을 쓰다가 꺼져 어느 자리에서든 끝난 것."""
    from noseout.reading import ReadingNote, forget, location

    index, paths = folder / "index.sqlite", ('C:\\문서\\내 "글".hwp', "\\\\서버\\b.jpg", "D:\\c.png")
    note, whole = ReadingNote(), [json.dumps({"path": paths[0], "size": 1, "mtime": 1735000000.25}).encode()]      # 파일 번호가 없던 버전

    def keep() -> None:
        whole.append(location(index).read_bytes())

    note.begin(index, paths[0], 0, 1e-07)                                # 파일 번호를 알 수 없었다
    keep()
    note.begin(index, paths[0], 1, 1735000000.25, -3)
    keep()
    note.begin_ahead(index, paths[1], 22, 1735000001.0, 2 ** 62)
    keep()
    note.begin_ahead(index, paths[2], 333, -1.5)
    keep()
    forget(index, lambda path: path == paths[0])                         # 범위 밖의 것을 빼고 다시 적었다
    keep()
    note.end()
    keep()                                                               # 미리 풀던 것만 있다
    longest = max(whole, key=len)
    assert len({*whole}) == len(whole) - 1 and longest.count(b'"path"') == 3
    return [*whole, *(longest[:end] for end in range(len(longest))), longest[:90] + b"\0" * 90, b"\0" * 90]


@installs
def test_every_shape_of_the_reading_note_is_known(kit, place, tmp_path):
    """쪽지는 옛 모양이든 새 모양이든, 쓰다 만 것이든 지운다. 이름만 같은 사용자의 파일은 앱의 색인과 설정이 곁에 있어도 남는다."""
    whole = made_by_the_app()["index.sqlite.reading"]
    mine = [b"my books", b"[]", b"{}", b'{"books": []}', b'{"path": 1}', b'{"path": "C:\\\\a"}', b'{"path": "C:\\\\a", "title": "b", "mtime": 2.0}',
            b'{"path": "C:\\\\a", "size": 1, "mtime": 2.0, "mine": 1}', '{"path": "내 책", "size": 1, "mtime": 2.0}'.encode(),
            b'{"path": "C:\\\\a", "size": "big", "mtime": 2.0}', whole + b"\nmine", whole.replace(b'"ahead"', b'"books"'), whole[:-2] + b', "mine"]}', b" " + whole]
    kit.install(kit.setup_new, folder=place)
    beside, kept = [], {}

    def half() -> Path:
        beside.append(DATA.with_name(f"{DATA.name}.migrating-{len(beside) + 1}-00aa11bb"))
        put_real(beside[-1], "settings.json", "index.sqlite")
        return beside[-1]

    try:
        (tmp_path / "notes").mkdir()
        made = notes_by_the_app(tmp_path / "notes")
        for start in range(0, len(made), len(NOTES)):
            folder = half()
            for name, data in zip(NOTES, made[start:]):
                (folder / name).write_bytes(data)
        ours = list(beside)
        for data in mine:
            folder = half()
            kept[folder] = dict.fromkeys(NOTES, data)
            for name in NOTES:
                (folder / name).write_bytes(data)
        assert kit.uninstall(place, "/REMOVEDATA") == 0
        assert {folder.name: tree(folder) for folder in ours if folder.exists()} == {}
        assert {folder: tree(folder) for folder in kept} == kept
    finally:
        for folder in beside:
            shutil.rmtree(folder, ignore_errors=True)


@installs
def test_files_are_judged_by_everything_in_them(kit, place, tmp_path):
    """앱이 쓰는 모양은 v0.1.0의 것이든 쓰다 만 것이든 모두 지운다. 한 군데라도 다르면 앱의 색인이 곁에 있어도 남긴다."""
    from noseout import erase
    from noseout.app import Settings

    def settings(data: dict) -> bytes:
        return json.dumps(data, ensure_ascii=False, indent=2).replace("\n", "\r\n").encode()

    # 앱이 쓴 것
    made = tmp_path / "made"
    some = Settings(folders=["C:\\문서", 'D:\\"따옴표"\\끝\\'], window_small=[-5, 0, 560, 460], update_tried=1767312000.25, parts_later=["ffmpeg"])
    some.save(made / "some")
    dataclasses.replace(some, folders=[f"C:\\자료\\{'긴 이름 ' * 30}{n}" for n in range(1500)]).save(made / "many")
    first = {"folders": ["C:\\문서"], "hotkey": "Ctrl+Shift+Space", "exclusions": [], "watch": True, "code_folders": [], "code_editor": "", "name_folders": ["C:\\"],
             "extra_files": [], "launch_at_login": False, "start_in_tray": False, "theme": "system", "large_view": "grid", "window_small": [],
             "window_large": [1, 2, 3, 4], "name_method": "auto"}                            # v0.1.0
    some, many = (made / "some").read_bytes(), (made / "many").read_bytes()
    assert b"\r\n" in some and len(many) > 500_000
    marks = []
    for old, only in ((True, None), (False, None), (True, ["app.log", "etilqs_aB3dE6gH9jK2mN5"]), (False, ["내 것"]), (False, [])):
        erase.begin(made, old) if only is None else erase._remains(made, old, only)
        marks.append((made / "erase-all.json").read_bytes())
    stamp, trace = "2026-10-31 12:34:56,789 ", "Traceback (most recent call last):\r\n"
    frame = '  File "noseout\\services.py", line 12, in search\r\n'
    known = [f"{stamp}{level} {text}\r\n" for level, text in zip(("INFO", "WARNING", "ERROR") * 99, constant("OldLog").replace("*", "C:\\문서").split("|"))]
    assert len(known) > 100
    failed = (f"{stamp}ERROR search failed\r\n{trace}{frame}httpx.HTTPStatusError: Server error\r\nFor more information check: http\r\n\r\n"
              f"During handling of the above exception, another exception occurred:\r\n\r\n{trace}{frame}RuntimeError: 글\r\n")
    logs = ["".join(known) + failed + known[3], failed, failed * 2000, known[0].strip()]
    started = f'  File "run_app.py", line 34, in <module>\r\n'
    stops = ["runtime setup failed: 런타임\r\n", "Microsoft Visual C++ runtime missing or older than 14.44: msvcp140.dll\r\n",
             f"{trace}{started}{frame}OSError: [WinError 5]\r\n", f"{trace}{frame}KeyError: 1\r\n\r\nDuring handling\r\n\r\n{trace}{started}ValueError: 2\r\n"]
    ours = [{"settings.json": data} for data in (some, many, settings(first), settings({**first, "update_check": "on", "update_tried": 1e-07, "searches": 3}))]
    ours += [{"erase-all.json": data, "settings.json": some, "settings.json.bad": b"", "app.log.1": b"\0" * 70000, "startup-error.log": b"\0"} for data in marks]
    ours += [{"app.log": text.encode(), "app.log.2": real("app.log") + b"\0" * 9 + b"more"} for text in logs]
    ours += [{"startup-error.log": text.encode()} for text in stops]
    begun = some.index(b"[") + 1
    ours += [{f"settings.json.bad-{end}": some[:end] + b"\0" * (end % 3) for end in range(begun, len(some) + 1)},
             {f"settings.json.{end:08}.tmp": some[:end] for end in range(begun, len(some) + 1, 7)},
             {f"erase-all.json.{kind}{end:07}.tmp": mark[:end] for kind, mark in enumerate(marks) for end in range(8, len(mark) + 1)}]
    cards = remembered(made)                                        # 카드가 없는 것, 하나, 여럿, 틀린 카드를 뺀 것
    first_key = cards[2].index(b'"mark": ') + 8
    ours += [{"device.json": data, "device.json.ab12cd_9.tmp": data + b"\0" * 9} for data in cards]
    ours += [{"device.json": cards[0].replace(b"\r\n", b"\n"), "device.json.ab12cd_9.tmp": b""}]
    ours += [{f"device.json.{kind}{end:07}.tmp": data[:end] for kind, data in enumerate(cards) for end in range(first_key, len(data) + 1, 1 if kind == 2 else 9)}]
    # 사용자의 것
    line = f"{stamp}INFO startup entry moved to the current exe\r\n"
    other = {**first, "project": "sample"}
    mine = {
        "settings.json": [settings(other), json.dumps(other).encode(), b'{"folders": [], "hotkey": "x", "exclusions": [], "project": "sample"}',
                          settings({k: v for k, v in first.items() if k != "hotkey"}), settings({**first, "hotkey": 3}), settings({**first, "folders": [1]}),
                          settings({**first, "folders": {}}), settings({**first, "watch": "yes"}), some + b"\r\nmemo", some[:-3], many[:-3] + b',\r\n  "mine": 1\r\n}'],
        "settings.json.bad": [b'{"folders": ["sample"], "title": "project"}', settings({"folders": ["sample"], "title": "project"}), settings(other),
                              some[:200] + b"\r\nmemo", b'{\r\n  "fold', b"\0" * 9 + b"memo", some + b"\0memo", b"{"],
        "settings.json.ab12cd_9.tmp": [settings({"folders": [], "title": "x"})[:-9], b"memo", b"\0memo"],
        "erase-all.json": [b'{"old": "paper","new": "book"}', b'{"old": "paper"}', b'{"old": true, "new": 1}', b'{"old": 1}', b'{"old": true} memo', b'{"old": true',
                           b'{"old": false, "only": "x"}', b'{"old": false, "only": [1]}', b'{"old": false}\0memo'],
        "erase-all.json.ab12cd_9.tmp": [b'{"ol', b'{"old": "pa', b'{"old": true, "new'],
        "app.log": [f"{stamp}INFO shopping".encode(), (line + f"{stamp}INFO shopping\r\n").encode(), (line + "memo\r\n").encode(), ("memo\r\n" + line).encode(),
                    (f"{stamp}ERROR search failed\r\n{trace}" + '  File "my.py", line 1\r\nKeyError\r\n').encode(), (line * 2000 + "memo").encode(),
                    b"\0" + line.encode(), f"{stamp}INFO open failed today".encode(), b"NoseOut log 2026\r\n"],
        "startup-error.log": [line.encode(), (trace + '  File "my.py", line 1\r\n').encode(), b"runtime setup failed: x\r\nmemo", b"runtime setup failed",
                              b"\0memo", (trace + "memo about run_app.py\r\n").encode()],
        "device.json": [b'{"device": "my phone"}', json.dumps(json.loads(cards[1])).encode(), json.dumps(json.loads(cards[1]), indent=2).encode(),
                        cards[2][:-1], cards[2][:-3], cards[2][:cards[2].index(b"  }") + 3], cards[2] + b"\r\nmemo", cards[2] + b"\0memo",
                        cards[1].replace(b'"way"', b'"road"'), cards[1].replace(b'"nth": 0', b'"nth": "0"'), cards[1].replace(b'"tries"', b'"memo"'),
                        cards[1].replace(b'"mark": "', b'"mark": "my '), cards[0].replace(b'"cards": {}', b'"cards": []'),
                        cards[0].replace(b'"cards": {}', b'"cards": {},\r\n "mine": 1'), cards[1].replace(b' "nth": 0,\r\n', b"")],
        "device.json.ab12cd_9.tmp": [b"memo", b'{"mark": "1', b'{\r\n "mark": 1', b'{\r\n "name": "my phone"', cards[2][:200] + b"\r\nmemo", b"\0memo"],
        "index.sqlite.reading": [b"\0paper", real("index.sqlite.reading") + b"\0" * 70000 + b"paper", b"\0" * 70000 + b"1"],
        "index.sqlite.reading.new": [b"\0paper"]}
    kit.install(kit.setup_new, folder=place)
    beside, kept = [], {}

    def half(files: dict[str, bytes]) -> Path:
        beside.append(DATA.with_name(f"{DATA.name}.migrating-{len(beside) + 1}-00aa11bb"))
        put_real(beside[-1], "index.sqlite")
        for name, data in files.items():
            (beside[-1] / name).write_bytes(data)
        return beside[-1]

    try:
        for files in ours:
            half(files)
        gone = list(beside)
        for n in range(max(map(len, mine.values()))):
            files = {name: cases[n] for name, cases in mine.items() if n < len(cases)}
            kept[half(files)] = files
        begun = time.monotonic()
        assert kit.uninstall(place, "/REMOVEDATA") == 0
        assert time.monotonic() - begun < 90
        assert {folder.name: list(tree(folder)) for folder in gone if folder.exists()} == {}
        assert {(folder.name, name): data[:80] for folder, files in kept.items() for name, data in files.items() if tree(folder).get(name) != data} == {}
        assert {folder: set(tree(folder)) for folder in kept} == {folder: set(files) for folder, files in kept.items()}
        told = uninstall_log(kit).split("남긴 파일이 있음:")[1]
        assert all(str(folder) in told for folder in kept)
    finally:
        for folder in beside:
            shutil.rmtree(folder, ignore_errors=True)


@installs
def test_a_log_alone_is_not_a_reason_to_ask_about_the_old_name(kit, place):
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    put_real(OLD, "app.log")
    removal = Removal(kit, place)
    assert removal.question.part(OLD_LABEL) is None and OLD.name not in removal.question.words()
    removal.question.press("취소")
    removal.closed()


@installs
def test_cancel_is_the_default_while_something_would_be_deleted(kit, place):
    """지우기를 고른 채 Enter를 누르면 취소된다."""
    kit.install(kit.setup_new, folder=place)
    put_real(DATA, "settings.json")
    put_real(OLD, *OLD_FILES)
    removal = Removal(kit, place)
    form = removal.question
    go, stop = (next(part for part in form.parts() if part.title.startswith(name)) for name in ("제거(&", "취소"))
    assert go.default and not stop.default
    keep, arrow_down, key_down = form.part("남기기"), 0x28, 0x100
    keep.api.PostMessageW(keep.handle, key_down, arrow_down, 0)         # 사이의 설명 글이 아니라 다음 항목으로 간다
    assert until(lambda: form.part("지우기").checked) and until(lambda: stop.default) and not go.default
    form.press("남기기")
    assert until(lambda: go.default) and not stop.default
    form.press("취소")
    removal.closed()
    shutil.rmtree(DATA)
    removal = Removal(kit, place)                          # 예전 이름의 것만 있다
    form = removal.question
    stop = form.part("취소", button=True)
    assert form.part("남기기") is None and not stop.default and "다시 설치했을 때 예전 설정과 읽은 내용이 돌아옵니다" in form.words()
    form.press(f"예전 이름({OLD.name})으로 쓰던 설정과 읽은 내용 지우기")
    assert until(lambda: stop.default)
    form.press("취소")
    removal.closed()
    kit.is_exactly(place, kit.new)


@installs
@pytest.mark.parametrize("current", ["메모가 남음", "비워짐", "연결"])
def test_old_settings_are_said_to_come_back_only_when_they_do(kit, place, tmp_path, current):
    """앱은 지금 이름의 폴더가 없을 때만 예전 폴더에서 옮겨 온다(paths.py). 지금 폴더가 연결이어도 예전 것은 묻는다."""
    kit.install(kit.setup_new, folder=place)
    target = tmp_path / "옮긴 곳"
    put_real(target if current == "연결" else DATA, "settings.json")
    if current == "연결":
        link(DATA, target)
    elif current == "메모가 남음":
        put(DATA, "내 메모.txt")
    put_real(OLD, *OLD_FILES)
    try:
        removal = Removal(kit, place)
        form = removal.question
        comes_back = "다시 설치했을 때 예전 설정과 읽은 내용이 돌아옵니다" in form.words()
        assert comes_back == (current == "비워짐") and ("읽지 않습니다" in form.words()) != comes_back
        if current == "연결":
            old = form.part(f"예전 이름({OLD.name})으로 쓰던 설정과 읽은 내용 지우기")
            assert old.enabled and not old.checked and "지우기(&D)" not in form.words()
            form.press("취소")
            removal.closed()
            return
        form.press("지우기")
        assert until(lambda: form.part("지우기").checked)
        form.press("제거")
        removal.finish(left=current == "메모가 남음")
        assert DATA.exists() != comes_back and set(tree(OLD)) == set(OLD_FILES)
    finally:
        if current == "연결":
            os.rmdir(DATA)


@installs
@pytest.mark.parametrize("what", ["바뀐 파일", "연결 너머", "받다 만 것", "받은 것만"])
def test_parts_are_mentioned_only_when_some_will_be_deleted(kit, place, tmp_path, what):
    kit.install(kit.setup_new, folder=place)
    exe = next(name for name in DOWNLOADED if name.endswith("/ffmpeg.exe"))
    if what != "받은 것만":
        put_real(DATA, "settings.json")
    outside = tmp_path / "옮긴 곳"
    if what == "바뀐 파일":
        put(place, exe)
        put_mine(place, exe)
    elif what == "연결 너머":
        put(outside, "ffmpeg.exe")
        (outside / "ffmpeg.exe").write_text(exe, encoding="utf-8")
        link((place / exe).parent, outside)
    elif what == "받다 만 것":
        put(place, f"{UNFINISHED}/download")
        (place / UNFINISHED / "download").write_bytes(BEGINS * 2)
    else:
        put(place, exe)
    try:
        removal = Removal(kit, place)
        words = removal.question.words()
        assert ("따로 받은 부품(영상·녹음 읽기)은 함께 지워집니다" in words) == (what == "받은 것만")
        assert ("받다가 멈춘 부품은 함께 지워집니다" in words) == (what == "받다 만 것")
        assert ("부품" in words) == (what in ("받은 것만", "받다 만 것"))
        removal.question.press("취소")
        removal.closed()
    finally:
        if what == "연결 너머":
            os.rmdir((place / exe).parent)


@installs
@pytest.mark.parametrize("taken", [1, 3])
def test_suggested_folder_can_really_be_used(kit, place, taken):
    """권한 새 폴더도 차 있으면 처음부터 비어 있는 이름을 보인다."""
    put(place, "내 메모.txt", *(f"{APP}{'' if n == 1 else f' {n}'}/내 파일.txt" for n in range(1, taken + 1)))
    window = kit.start_wizard(kit.setup_new, f"/DIR={place}")
    window.press("설치")
    box = wait_window(f"{APP} ", BOX, but=(window.handle,))
    box.confirm()
    assert until(lambda: str(place / f"{APP} {taken + 1}") in window.words())
    end_windows(f"{APP} ")


@installs
def test_folder_too_deep_for_a_new_one_is_not_suggested(kit, place):
    deep = place / ("가" * (98 - len(str(place))))
    put(deep, "내 메모.txt")
    log = kit.folder / "wizard.log"
    window = kit.start_wizard(kit.setup_new, f"/DIR={deep}", f"/LOG={log}")
    window.press("설치")
    box = wait_window(f"{APP} ", BOX, but=(window.handle,))
    assert "다른 폴더를 고르세요" in (text := log.read_text(encoding="utf-8")) and "설치할 폴더:" not in text
    box.confirm()
    assert until(lambda: str(deep) in window.words()) and str(deep / APP) not in window.words()
    end_windows(f"{APP} ")


@installs
def test_shortcut_of_the_same_name_made_by_the_user_is_kept(kit, place):
    put(shortcut("desktop").parent, shortcut("desktop").name)
    mine = shortcut("desktop").read_bytes()
    kit.install(kit.setup_old, "/DESKTOPICON=1", folder=place)
    kit.install(kit.setup_new)
    assert kit.uninstall(place) == 0
    assert shortcut("desktop").read_bytes() == mine


@installs
def test_program_that_looks_like_an_uninstaller_is_kept(kit, place):
    """제거 프로그램의 폴더에 있는, 번호만 다른 다른 프로그램의 제거 파일은 지우지 않는다."""
    kit.install(kit.setup_old, folder=place)
    put(place, "uninstall/unins001.exe", "uninstall/unins001.dat", "uninstall/unins002.msg")
    (place / "installed-files.txt").unlink()
    kit.install(kit.setup_new, folder=place)
    assert kit.uninstall(place) == 0
    assert {"uninstall/unins001.exe", "uninstall/unins001.dat", "uninstall/unins002.msg"} <= set(tree(place))
