"""따로 받는 부품(FFmpeg, 받아쓰기 엔진과 모델): 목록, 상태, 확인, 꺼내서 제자리에 놓기. 내려받기는 fetch.py, 화면은 parts_panel.py.

- 무엇을 어디서 받는지는 assets/parts.json에만 적는다. 받아쓰기 도우미와 설치 파일을 만드는 도구도 그 파일을 읽는다.
- 받는 자리는 앱 폴더 바로 아래의 임시 폴더다. 이름은 `.ffmpeg-download-`나 `.transcribe-download-` 뒤에 받을 파일의 SHA-256
  앞 32자다. 이름이 늘 같아 끊긴 곳부터 이어 받고, 제거 프로그램이 지우는 이름의 틀(installer/noseout.iss)과도 맞는다.
- 크기와 SHA-256이 모두 맞는 파일만 제자리로 옮긴다. 확인이 끝나기 전에는 있던 부품을 건드리지 않는다.
- FFmpeg는 앱을 켠 뒤 처음 쓸 때 내용을 다시 읽고, 그때부터 앱을 끌 때까지 바꾸지 못하게 열어 둔다(trusted).
- 압축 파일에서는 목록에 있는 파일만, 목록에 적힌 자리에 쓴다. 압축 파일에 적힌 이름은 고르는 데만 쓰므로 폴더 밖에 쓸 수 없다.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import tarfile
import threading
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

log = logging.getLogger("noseout")

ROOT = Path(__file__).resolve().parents[2]
LIST = Path(__file__).with_name("assets") / "parts.json"
TEMPORARY = re.compile(r"\.(?:ffmpeg|transcribe)-download-[0-9a-f]{32}")
SPARE = 64 << 20           # 받는 동안 다른 프로그램이 쓸 공간까지 본 여유
PATIENCE = 20.0            # 백신이 방금 쓴 파일을 검사하느라 잡고 있는 동안 기다리는 시간(초)
BLOCK = 1 << 20
MISSING, DAMAGED, READY = "missing", "damaged", "ready"
# 색인에 적히는 실패 이유의 끝부분(media._tool). 이것으로 끝나는 까닭(없음, 오래됨)으로 읽지 못한 파일은 쓸 수 있는 FFmpeg가 생기면 다시 읽는다(indexer).
NEEDED = "(audio and video need it)"
NO_TOOL = f"isn't installed {NEEDED}"
NO_TOOL_SAID = "FFmpeg가 없어 읽지 못했습니다."
BUSY_TOOL = f"is in use by another program {NEEDED}"
BUSY_TOOL_SAID = "다른 프로그램이 FFmpeg를 쓰고 있어 읽지 못했습니다. 잠시 뒤에 다시 읽습니다."
OLD_TOOL = f"is older than version 6 {NEEDED}"
OLD_TOOL_SAID = "FFmpeg가 6.0보다 오래되어 읽지 못했습니다."


class Stopped(Exception):
    """취소했거나 앱을 끄는 중이다."""


class Trouble(Exception):
    """받지 못한 까닭과 할 일(화면에 그대로 보이는 글). `kind`는 테스트와 로그용."""

    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind, self.text = kind, text


@dataclass(frozen=True)
class File:
    name: str              # 부품 폴더에서 본 자리 ("bin/ffmpeg.exe")
    size: int
    sha256: str

    @property
    def opened(self) -> bool:
        """앱이 실행하거나 여는 파일인가. 나머지는 라이선스 글이라 없어져도 부품은 쓸 수 있다."""
        return self.name.endswith((".exe", ".dll", ".gguf"))


@dataclass(frozen=True)
class Part:
    key: str
    name: str
    version: str
    url: str
    size: int
    sha256: str
    folder: str            # 앱 폴더에서 본 자리
    inside: str | None     # 압축 파일 안의 맨 위 폴더. None이면 받은 파일이 곧 부품이다
    temporary: str
    license: str
    license_page: str
    license_file: str | None
    source: str
    files: tuple[File, ...]

    def home(self, root: Path) -> Path:
        return root / self.folder

    def stash(self, root: Path) -> Path:
        return root / f"{self.temporary}{self.sha256[:32]}"

    @property
    def unpacked(self) -> int:
        return sum(f.size for f in self.files)


def read_list(path: Path = LIST) -> dict[str, Part]:
    listed = json.loads(path.read_text(encoding="utf-8"))
    return {key: Part(key=key, name=p["name"], version=p["version"], url=p["url"], size=p["bytes"], sha256=p["sha256"],
                      folder=p["folder"], inside=p["inside"], temporary=p["temporary"], license=p["license"],
                      license_page=p["license_page"], license_file=p["license_file"], source=p["source"],
                      files=tuple(File(f["file"], f["bytes"], f["sha256"]) for f in p["files"]))
            for key, p in listed.items() if isinstance(p, dict)}


PARTS = read_list()


# 상태와 확인


_known: dict[str, tuple[tuple[int, int], bool]] = {}      # 경로 → (크기와 고친 시각, 내용이 맞았는가). 파일이 바뀌면 다시 본다
_known_lock = threading.Lock()


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        about = os.stat(path)
    except OSError:
        return None
    return about.st_size, about.st_mtime_ns


def _remembered(path: Path, stamp: tuple[int, int]) -> bool | None:
    with _known_lock:
        seen = _known.get(os.path.normcase(path))
    return seen[1] if seen and seen[0] == stamp else None


def _looks_right(path: Path, file: File) -> bool:
    """읽지 않고 본다: 크기가 맞고, 읽어 본 적이 있으면 그때 내용도 맞았다."""
    stamp = _stamp(path)
    return stamp is not None and stamp[0] == file.size and _remembered(path, stamp) is not False


def digest(path: Path, stop: Callable[[], object] = lambda: None) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as source:
        while block := source.read(BLOCK):
            if stop():
                raise Stopped
            sha.update(block)
    return sha.hexdigest()


def intact(path: Path, file: File, stop: Callable[[], object] = lambda: None) -> bool:
    """내용까지 확인한다. 한 번 확인한 파일은 크기와 고친 시각이 그대로면 다시 읽지 않는다."""
    stamp = _stamp(path)
    if stamp is None or stamp[0] != file.size:
        return False
    if (seen := _remembered(path, stamp)) is not None:
        return seen
    try:
        right = digest(path, stop) == file.sha256
    except OSError:                        # 백신이 막았거나 지금 읽을 수 없다: 맞다고 하지 않고, 다음에 다시 본다
        return False
    with _known_lock:
        _known[os.path.normcase(path)] = (stamp, right)
    return right


def strangers(part: Part, root: Path) -> list[str]:
    """엔진 폴더에 있는, 목록에 없는 프로그램. 도우미는 이런 폴더를 열지 않는다(transcribe_helper.check_parts)."""
    if part.key != "engine":
        return []
    ours = {os.path.normcase(f.name) for f in part.files}
    try:
        names = os.listdir(part.home(root))
    except OSError:
        return []
    return [n for n in names if n.lower().endswith((".dll", ".exe")) and os.path.normcase(n) not in ours]


def state(part: Part, root: Path | None = None, test: Callable[[Path, File], bool] = _looks_right) -> str:
    """MISSING | DAMAGED | READY. 기본은 파일을 읽지 않아 화면에서 불러도 된다. `test=intact`면 내용까지 본다."""
    home = part.home(root or ROOT)
    needed = [f for f in part.files if f.opened]
    if not any((home / f.name).exists() for f in needed):
        return MISSING
    return READY if all(test(home / f.name, f) for f in needed) and not strangers(part, root or ROOT) else DAMAGED


def program(tool: str, root: Path) -> Path | None:
    """받아 둔 FFmpeg의 프로그램. 크기가 다르거나 내용이 틀린 것으로 드러난 파일은 주지 않는다."""
    part = PARTS["ffmpeg"]
    file = next((f for f in part.files if f.name == f"bin/{tool}.exe"), None)
    path = part.home(root) / file.name if file else None
    return path if path and _looks_right(path, file) else None


_held: dict[str, BinaryIO] = {}         # 경로 → 확인하고 열어 둔 파일
_held_lock = threading.Lock()
_taken: set[str] = set()              # 다른 프로그램이 쓰고 있어 열지 못한 파일. 없거나 틀린 것이 아니다
listeners: list[Callable[[], None]] = []    # 실행하기 전의 확인에서 상태가 바뀌었다: 열려 있는 화면이 바로 고쳐 보인다. 아무 스레드에서나 부른다


def _tell() -> None:
    for listener in list(listeners):
        listener()


def busy(part: Part, root: Path | None = None) -> bool:
    """받은 파일은 그대로인데 다른 프로그램이 쓰고 있어 마지막에 열지 못했다. 잠시 뒤 다시 하면 된다."""
    return any(os.path.normcase(part.home(root or ROOT) / file.name) in _taken for file in part.files)


def trusted(path: str | Path, root: Path) -> bool:
    """실행하기 바로 전에 본다. 우리가 받은 자리의 파일이면 내용이 목록과 같아야 한다. 사용자가 따로 준비한 FFmpeg는 그대로 쓴다."""
    for part in PARTS.values():
        for file in part.files:
            if os.path.normcase(part.home(root) / file.name) == os.path.normcase(path):
                with _held_lock:
                    return _hold(Path(path), file)
    return True


def _hold(path: Path, file: File) -> bool:
    """내용을 확인한 파일을 앱이 끝날 때까지 열어 둔다. 그동안 Windows가 쓰기, 지우기, 이름 바꾸기를 막으므로 다시 읽지 않아도 된다.
    지난번 확인(intact)은 믿지 않고 새로 읽는다. 다른 프로그램이 쓰는 중인 파일은 열리지 않는다: 이번에는 쓰지 않는다."""
    key = os.path.normcase(path)
    with contextlib.suppress(OSError):           # 드라이브를 뺐다 꽂았으면 열어 둔 것이 소용없다
        if key in _held and os.path.samestat(os.fstat(_held[key].fileno()), os.stat(path)):
            return True
    if key in _held:
        _held.pop(key).close()
    try:
        source = open(path, "rb", opener=_open_unchangeable)
    except OSError as error:
        log.warning("a received program could not be opened for checking")
        if getattr(error, "winerror", None) in (32, 33) and key not in _taken:      # 공유 위반, 잠금 위반
            _taken.add(key)
            _tell()
        return False
    freed = key in _taken
    _taken.discard(key)
    try:
        right, stamp = hashlib.file_digest(source, "sha256").hexdigest() == file.sha256, _stamp(path)
    except OSError:
        source.close()
        return False
    if stamp:
        with _known_lock:
            _known[key] = (stamp, right)         # 틀렸으면 화면에도 '손상됨'으로 보이고 다시 받을 수 있다
    if right:
        _held[key] = source
    else:
        source.close()
    if freed or not right:
        _tell()                                  # 설정 창이 열려 있으면 '손상됨'이 바로 보인다
    return right


def _open_unchangeable(path: str, flags: int) -> int:
    """읽기로 열고, 닫을 때까지 다른 프로그램에는 읽기와 실행만 허락한다."""
    if os.name != "nt":
        return os.open(path, flags)
    import ctypes
    import msvcrt
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                              wintypes.HANDLE]
    handle = k.CreateFileW(path, 0x80000000, 0x1, None, 3, 0x80, None)      # GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)


def part_received(part: Part, root: Path) -> int:
    """받다가 멈춘 양(바이트)."""
    about = _stamp(part.stash(root) / "download")
    return min(about[0], part.size) if about else 0


# 받기


def get(part: Part, root: Path, fetch: Callable, stop: Callable[[], object] = lambda: None,
        say: Callable[[str, int], None] = lambda doing, received: None) -> None:
    """부품 하나를 받아 확인하고 제자리에 놓는다. 이미 온전하면 아무것도 받지 않는다.

    `fetch(주소, 파일, 크기, stop, 진행)`은 fetch.fetch. `say("receiving" | "checking", 받은 바이트)`.
    실패하면 Trouble, 멈추면 Stopped를 낸다. 어느 쪽이든 받던 파일은 남아 다음에 이어 받는다. 버리려면 discard."""
    say("checking", part_received(part, root))
    if state(part, root, lambda path, file: intact(path, file, stop)) == READY:
        discard(part, root)
        return
    if odd := strangers(part, root):
        raise Trouble("strangers", f"받아쓰기 폴더에 이 앱의 것이 아닌 파일이 있어 쓸 수 없습니다: {', '.join(odd[:3])}. "
                      f"{part.home(root)} 폴더에서 그 파일을 옮긴 뒤 다시 누르세요.")
    _sweep(root)
    try:
        with _alone(part, root) as stash:
            # 기다리는 사이에 다른 NoseOut이 받아 놓았을 수 있다
            if state(part, root, lambda path, file: intact(path, file, stop)) != READY:
                download = stash / "download"
                resumed = part_received(part, root) > 0
                _receive(part, root, download, fetch, stop, say)
                if resumed and digest(download, stop) != part.sha256:
                    download.unlink()          # 이어 붙인 것이 틀렸다: 처음부터 한 번 더
                    _receive(part, root, download, fetch, stop, say)
                say("checking", part.size)
                _check(part, download, stop)
                _put(part, root, stash, download, stop)
    except OSError as error:
        raise explain(error, root) from error
    discard(part, root)


def _receive(part: Part, root: Path, download: Path, fetch: Callable, stop: Callable[[], object], say) -> None:
    have = part_received(part, root)
    need = part.size - have + (part.unpacked if part.inside else 0) + SPARE
    free = shutil.disk_usage(root).free
    if free < need:
        raise _full(root, need - free)
    if have < part.size or download.stat().st_size != part.size:
        say("receiving", have)
        fetch(part.url, download, part.size, stop, lambda received: say("receiving", received))


def _check(part: Part, download: Path, stop: Callable[[], object]) -> None:
    if download.stat().st_size != part.size or digest(download, stop) != part.sha256:
        download.unlink()
        log.warning("a downloaded part (%s) did not match the list and was deleted", part.key)
        raise Trouble("different", "받은 파일이 정해 둔 것과 달라 지웠습니다. 다시 누르세요. 되풀이되면 보안 프로그램이나 회사·학교의 "
                      "인터넷이 파일을 바꾸는 것일 수 있으니 다른 인터넷에서 받아 보세요.")


def unpack(part: Part, archive: Path, into: Path, stop: Callable[[], object] = lambda: None) -> None:
    """목록에 있는 파일만 꺼낸다. 하나라도 없거나 크기나 내용이 다르면 그만둔다."""
    wanted = {f"{part.inside}/{f.name}": f for f in part.files}
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as packed:
                for name, file in list(wanted.items()):
                    with packed.open(name) as source:
                        _write(source, into / file.name, file, stop)
                    del wanted[name]
        else:
            with tarfile.open(archive, "r:gz") as packed:
                for member in packed:
                    if stop():
                        raise Stopped
                    if (file := wanted.get(member.name)) and member.isreg():
                        _write(packed.extractfile(member), into / file.name, file, stop)
                        del wanted[member.name]
    except (KeyError, zipfile.BadZipFile, tarfile.TarError, EOFError) as error:
        raise _odd_archive(part) from error
    if wanted:
        raise _odd_archive(part)


def _odd_archive(part: Part) -> Trouble:
    log.warning("the archive of %s does not hold the listed files", part.key)
    return Trouble("archive", "받은 파일에서 필요한 것을 꺼내지 못했습니다. NoseOut을 새 버전으로 바꾼 뒤 다시 해 보세요.")


def _write(source: BinaryIO, target: Path, file: File, stop: Callable[[], object]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    sha, left = hashlib.sha256(), file.size
    with source, open(target, "wb") as out:
        while block := source.read(min(BLOCK, left + 1)):
            if stop():
                raise Stopped
            left -= len(block)
            if left < 0:
                break
            sha.update(block)
            out.write(block)
    if left or sha.hexdigest() != file.sha256:
        raise KeyError(file.name)


def _put(part: Part, root: Path, stash: Path, download: Path, stop: Callable[[], object]) -> None:
    """확인한 파일을 제자리로. 같은 드라이브라 이름만 바뀐다. 이미 있는 폴더에서는 틀린 파일만 바꾸고 나머지는 그대로 둔다."""
    home, made = part.home(root), stash / "files"
    if part.inside:
        if made.exists():                  # 지난번에 꺼내다 멈췄다
            shutil.rmtree(made)
        try:
            unpack(part, download, made, stop)
        except BaseException:
            shutil.rmtree(made, ignore_errors=True)      # 공간이 모자라 멈췄을 수 있다
            raise
    home.parent.mkdir(parents=True, exist_ok=True)
    if part.inside and not home.exists():
        _move(made, home, stop)
    else:
        for file in part.files:
            target = home / file.name
            if not intact(target, file, stop):
                target.parent.mkdir(parents=True, exist_ok=True)
                _move(made / file.name if part.inside else download, target, stop)
    # 옮긴 자리에서 한 번 더 읽는다: 백신이 여는 순간 막거나 치우면 여기서 드러난다
    if state(part, root, lambda path, file: intact(path, file, stop)) != READY:
        raise _blocked()


def _move(source: Path, target: Path, stop: Callable[[], object]) -> None:
    """백신은 방금 만든 프로그램을 몇 초 동안 잡고 있곤 한다. PATIENCE초까지 다시 해 본다."""
    until = time.monotonic() + PATIENCE
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) in (225, 226) or not source.exists():
                raise _blocked() from error
            if time.monotonic() > until:
                if target.exists():
                    raise Trouble("in use", "지금 쓰는 중이라 바꾸지 못했습니다. NoseOut을 끄고 다시 켠 뒤 누르세요. 받은 것은 남아 "
                                  "있어 다시 받지 않습니다.") from error
                raise _blocked() from error
        except FileNotFoundError as error:
            raise _blocked() from error
        if stop():
            raise Stopped
        time.sleep(0.25)


def _blocked() -> Trouble:
    return Trouble("blocked", "받은 파일을 백신이 막은 것 같습니다. 백신의 검사 기록에서 NoseOut 폴더의 파일을 허용한 뒤 다시 누르세요. "
                   "배포처가 올린 것과 같은 파일인지는 확인했습니다.")


def _full(root: Path, lacking: int) -> Trouble:
    megabytes = max(1, -(-lacking // (1 << 20)))
    return Trouble("full", f"{root.anchor} 드라이브에 공간이 {megabytes:,}MB 모자랍니다. 비운 뒤 다시 누르세요.")


def explain(error: OSError, root: Path) -> Trouble:
    """파일을 쓰거나 옮기다 난 오류."""
    code = getattr(error, "winerror", None)
    log.warning("could not put a part in place: %s (%s)", type(error).__name__, code or error.errno)
    if error.errno == errno.ENOSPC or code in (39, 112):
        return Trouble("full", f"{root.anchor} 드라이브에 공간이 모자랍니다. 비운 뒤 다시 누르세요.")
    if code in (225, 226):
        return _blocked()
    if isinstance(error, PermissionError) or error.errno == errno.EROFS:
        return Trouble("not writable", f"NoseOut 폴더({root})에 쓸 수 없습니다. NoseOut 폴더를 문서 폴더처럼 쓸 수 있는 곳으로 옮기거나, "
                       "설치 파일로 설치한 뒤 다시 누르세요.")
    return Trouble("files", "받은 파일을 저장하지 못했습니다. 드라이브를 확인하고 다시 누르세요.")


# 임시 폴더


@contextlib.contextmanager
def _alone(part: Part, root: Path) -> Iterator[Path]:
    """임시 폴더를 혼자 쓴다. 같은 앱 폴더에서 NoseOut을 두 개 켤 수 있다(설정 폴더가 다를 때). 잠금은 앱이 죽으면 Windows가 푼다."""
    stash = part.stash(root)
    stash.mkdir(parents=True, exist_ok=True)
    with open(stash / "in-use", "ab") as handle:
        if not _lock(handle):
            raise Trouble("another", "다른 NoseOut이 같은 것을 받고 있습니다. 끝난 뒤 다시 누르세요.")
        yield stash


def _lock(handle: BinaryIO) -> bool:
    if os.name != "nt":
        return True
    import msvcrt

    for _ in range(10):                    # 강제로 끝난 앱의 잠금은 조금 뒤에 풀린다
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            time.sleep(0.1)
    return False


def discard(part: Part, root: Path) -> None:
    """받던 것을 버린다. 다른 NoseOut이 쓰는 중이면 그대로 둔다."""
    _remove(part.stash(root))


def _remove(folder: Path) -> None:
    if not TEMPORARY.fullmatch(folder.name) or not folder.is_dir():
        return
    try:
        # 쓰는 중이면 이 파일부터 지워지지 않는다
        (folder / "in-use").unlink(missing_ok=True)
        shutil.rmtree(folder)
    except OSError:
        log.info("a temporary folder for parts could not be removed now")


def _sweep(root: Path) -> None:
    """지금 목록의 것이 아닌 임시 폴더(옛 버전이나 옛 받기 도구가 남긴 것)를 지운다."""
    current = {part.stash(root).name for part in PARTS.values()}
    with contextlib.suppress(OSError):
        for entry in list(os.scandir(root)):
            if TEMPORARY.fullmatch(entry.name) and entry.name not in current and entry.is_dir(follow_symlinks=False):
                _remove(Path(entry.path))
