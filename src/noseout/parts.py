"""따로 받는 부품(FFmpeg, 받아쓰기 엔진과 모델, NVIDIA 전용 파일): 목록, 상태, 확인, 꺼내서 제자리에 놓기. 내려받기는 fetch.py, 화면은 parts_panel.py.

- 무엇을 어디서 받는지는 assets/parts.json에만 적는다. 받아쓰기 도우미와 설치 파일을 만드는 도구도 그 파일을 읽는다.
- 받는 자리는 앱 폴더 바로 아래의 임시 폴더다(stash.py). 이름은 `.ffmpeg-download-` 같은 머리말(temporary) 뒤에 받을 파일의 SHA-256
  앞 32자다. 그 이름의 폴더가 앱의 것인지 확인되지 않으면 그대로 두고, 앞 24자가 같은 새 이름을 쓴다. 앱이 만든 것이 확인된 파일만 이어 받거나 지운다.
- 크기와 SHA-256이 모두 맞는 파일만, **비어 있는 자리에만** 놓는다. 그 자리에 내용이 다른 파일이 있으면 누구의 것인지 알 수 없으므로 바꾸거나 지우지
  않고 알린다. 확인한 뒤에 생긴 파일도 같다(_move). 폴더를 다른 곳으로 이어 두어도 이 규칙만으로 그곳의 파일이 그대로 남는다.
- 그래서 새 버전의 부품은 경로가 달라야 한다(tests/test_parts.py가 parts.json을 확인한다).
- 주소 여럿에서 받는 부품(목록의 downloads)은 주소마다 따로 받아 확인하고 같은 폴더에 놓는다(Part.pieces). 모두 놓여야 READY다. 하나만 놓고 멈췄으면
  손상된 것이 아니라 받다가 멈춘 것이고, 이어 받으면 놓인 것은 다시 받지 않는다.
- 지울 때(remove)도 내용이 목록과 같은 파일만 지운다.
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
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

from .stash import DOWNLOAD, IN_USE, Stash, delete_opened, is_link, number, open_file, open_to_delete, single

log = logging.getLogger("noseout")

ROOT = Path(__file__).resolve().parents[2]
LIST = Path(__file__).with_name("assets") / "parts.json"
TEMPORARY = re.compile(r"\.(?:ffmpeg|transcribe|cuda)-download-[0-9a-f]{32}")
SPARE = 64 << 20           # 받는 동안 다른 프로그램이 쓸 공간까지 본 여유
PATIENCE = 20.0            # 백신이 방금 쓴 파일을 검사하느라 잡고 있는 동안 기다리는 시간(초)
BLOCK = 1 << 20
MISSING, DAMAGED, READY = "missing", "damaged", "ready"
# 색인에 적히는 실패 이유의 끝부분(media._tool). 이것으로 끝나는 까닭(없음, 오래됨)으로 읽지 못한 파일은 쓸 수 있는 FFmpeg가 생기면 다시 읽는다(indexer).
NEEDED = "(audio and video need it)"
NO_TOOL = f"isn't installed {NEEDED}"
NO_TOOL_SAID = "영상·녹음 읽기 부품이 없어 읽지 못했습니다."
BUSY_TOOL = f"is in use by another program {NEEDED}"
BUSY_TOOL_SAID = "다른 프로그램이 영상·녹음 읽기 부품을 쓰고 있어 읽지 못했습니다. 잠시 뒤에 다시 읽습니다."
OLD_TOOL = f"is older than version 6 {NEEDED}"
OLD_TOOL_SAID = "영상·녹음 읽기 부품이 오래되어 읽지 못했습니다."


class Stopped(Exception):
    """취소했거나 앱을 끄는 중이다."""


class Trouble(Exception):
    """받지 못한 까닭과 할 일(화면에 그대로 보이는 글). `kind`는 테스트와 로그용. `folder`: 사용자가 열어 볼 폴더(화면의 [폴더 열기])."""

    def __init__(self, kind: str, text: str, folder: Path | None = None):
        super().__init__(text)
        self.kind, self.text, self.folder = kind, text, folder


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
    inside: str | None     # 압축 파일 안의 맨 위 폴더. 폴더 없이 바로 들어 있으면 "", None이면 받은 파일이 곧 부품이다
    temporary: str
    begins: bytes          # 받을 파일의 처음 몇 바이트. 예전 버전이 받다 만 것을 알아본다
    license: str
    license_page: str
    license_file: str | None
    source: str
    files: tuple[File, ...]
    pieces: tuple[Part, ...] = ()       # 주소 여럿에서 받으면 주소마다 하나. 그때 이 부품의 url, sha256, begins, inside는 비어 있고 size와 files는 모두 합친 것이다
    fits: File | None = None            # 앱 폴더의 이 파일이 적힌 그대로일 때만 쓸 수 있다. 이름은 앱 폴더에서 본 자리다

    @property
    def each(self) -> tuple[Part, ...]:
        """받는 것 하나하나."""
        return self.pieces or (self,)

    def home(self, root: Path) -> Path:
        return root / self.folder

    def stash(self, root: Path) -> Path:
        return root / f"{self.temporary}{self.sha256[:32]}"

    @property
    def packed(self) -> bool:
        """압축 파일인가. 아니면 받은 파일이 곧 부품이다."""
        return self.inside is not None

    @property
    def unpacked(self) -> int:
        return sum(f.size for f in self.files)


def read_list(path: Path = LIST) -> dict[str, Part]:
    listed = json.loads(path.read_text(encoding="utf-8"))
    return {key: _read(key, p) for key, p in listed.items() if isinstance(p, dict)}


def _read(key: str, p: dict) -> Part:
    def file(f: dict) -> File:
        return File(f["file"], f["bytes"], f["sha256"])

    def one(d: dict) -> Part:
        return Part(key=key, name=p["name"], version=p["version"], url=d["url"], size=d["bytes"], sha256=d["sha256"],
                    folder=p["folder"], inside=d["inside"], temporary=p["temporary"], begins=bytes.fromhex(d["begins"]), license=p["license"],
                    license_page=p["license_page"], license_file=p["license_file"], source=p["source"], files=tuple(map(file, d["files"])))

    return joined([one(d) for d in p["downloads"]], file(p["fits"]) if "fits" in p else None) if "downloads" in p else one(p)


def joined(pieces: list[Part], fits: File | None = None) -> Part:
    """주소마다 하나인 것들을 부품 하나로 묶는다. 적힌 차례로 받는다."""
    return replace(pieces[0], url="", size=sum(p.size for p in pieces), sha256="", inside=None, begins=b"", files=tuple(f for p in pieces for f in p.files),
                   pieces=tuple(pieces), fits=fits)


PARTS = read_list()


# 상태와 확인


_known: dict[str, tuple[tuple, bool]] = {}      # 경로 → (그 파일의 모습, 내용이 맞았는가). 파일이 바뀌면 다시 본다
_known_lock = threading.Lock()


def _stamp(path: Path) -> tuple | None:
    """크기, 고친 시각, 파일의 번호와 만든 시각. 크기와 시각이 같은 다른 파일로 바꿔 놓아도 번호가 다르다."""
    try:
        about = os.stat(path)
    except OSError:
        return None
    return about.st_size, about.st_mtime_ns, about.st_ino, getattr(about, "st_birthtime_ns", 0)


def _remembered(path: Path, stamp: tuple) -> bool | None:
    with _known_lock:
        seen = _known.get(os.path.normcase(path))
    return seen[1] if seen and seen[0] == stamp else None


def _looks_right(path: Path, file: File) -> bool:
    """읽지 않고 본다: 크기가 맞고, 읽어 본 적이 있으면 그때 내용도 맞았다."""
    stamp = _stamp(path)
    return stamp is not None and stamp[0] == file.size and _remembered(path, stamp) is not False


def digest(path: Path, stop: Callable[[], object] = lambda: None) -> str:
    with open(path, "rb") as source:
        return _digest(source, stop)


def _digest(source: BinaryIO, stop: Callable[[], object]) -> str:
    sha = hashlib.sha256()
    while block := source.read(BLOCK):
        if stop():
            raise Stopped
        sha.update(block)
    return sha.hexdigest()


LOADED_WHOLE = {"engine": "받아쓰기", "cuda": "NVIDIA 전용 파일"}      # 부품 → 안내에서 부르는 폴더의 이름
RIGHT, OTHER, FOLDER, GONE, BUSY, DENIED, BLOCKED, UNREADABLE = "right", "other", "folder", "gone", "busy", "denied", "blocked", "unreadable"
IN_USE_CODES, VIRUS_CODES = (32, 33), (225, 226)      # 공유 위반과 잠금 위반, 백신이 바이러스라고 막음


def _code(error: OSError) -> int | None:
    """Windows의 오류 번호. open()은 번호를 알려 주지 않으므로(C 런타임의 errno만 준다) 그 파일을 한 번 더 열어 물어본다."""
    code = getattr(error, "winerror", None)
    if code is None and os.name == "nt" and isinstance(error.filename, str) and os.path.isfile(error.filename):
        try:
            os.close(_open_unchangeable(error.filename, 0, shared=0x7))
        except OSError as again:
            return getattr(again, "winerror", None)
    return code


def examine(path: Path, file: File, stop: Callable[[], object] = lambda: None) -> str:
    """내용까지 본다. RIGHT, 내용이 다름, 같은 이름의 폴더, 없음(끊긴 연결도), 다른 프로그램이 쓰는 중, 읽을 권한이 없음, 백신이 막음, 그 밖.
    맞았던 파일은 그대로면 다시 읽지 않는다. 틀렸던 것은 고쳤을 수 있으므로 늘 다시 읽는다."""
    if os.path.isdir(path):
        return FOLDER
    stamp = _stamp(path)
    if stamp is None:
        return UNREADABLE if os.path.lexists(path) and not is_link(path) else GONE
    if stamp[0] != file.size:
        return OTHER
    if _remembered(path, stamp):
        return RIGHT
    try:
        right = digest(path, stop) == file.sha256
    except FileNotFoundError:
        return GONE
    except OSError as error:               # 맞다고도 틀리다고도 하지 않고, 다음에 다시 본다
        code = _code(error)
        return BUSY if code in IN_USE_CODES else BLOCKED if code in VIRUS_CODES else DENIED if code == 5 else \
            (BUSY if os.name == "nt" else DENIED) if isinstance(error, PermissionError) else UNREADABLE      # 다시 여니 열린다: 잠깐 쓰는 중이었다
    with _known_lock:
        _known[os.path.normcase(path)] = (stamp, right)
    return RIGHT if right else OTHER


def intact(path: Path, file: File, stop: Callable[[], object] = lambda: None) -> bool:
    return examine(path, file, stop) == RIGHT


def strangers(part: Part, root: Path) -> list[str]:
    """엔진이 통째로 불러오는 폴더에 있는, 목록에 없는 프로그램. 이런 폴더는 쓰지 않는다(transcribe_helper.check_parts, cuda.py)."""
    if part.key not in LOADED_WHOLE:
        return []
    ours = {os.path.normcase(f.name) for p in (part, PARTS[part.key]) for f in p.files}      # 받는 것 하나만 볼 때도 함께 놓이는 것은 남의 것이 아니다
    try:
        names = os.listdir(part.home(root))
    except OSError:
        return []
    return [n for n in names if n.lower().endswith((".dll", ".exe")) and os.path.normcase(n) not in ours]


def state(part: Part, root: Path | None = None, test: Callable[[Path, File], bool] = _looks_right) -> str:
    """MISSING | DAMAGED | READY. 기본은 파일을 읽지 않아 화면에서 불러도 된다. `test=intact`면 내용까지 본다."""
    if part.pieces:          # 아직 놓지 않은 것이 있는 것과, 놓은 것이 바뀐 것은 다르다
        states = {state(piece, root, test) for piece in part.pieces}
        return DAMAGED if DAMAGED in states or strangers(part, root or ROOT) else MISSING if MISSING in states else READY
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
        if getattr(error, "winerror", None) in IN_USE_CODES and key not in _taken:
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


def _open_unchangeable(path: str, flags: int, shared: int = 0x1) -> int:
    """읽기로 열고, 닫을 때까지 다른 프로그램에는 읽기와 실행만 허락한다(`shared`=FILE_SHARE_READ)."""
    return open_file(path, 0x80000000, shared)      # GENERIC_READ


def _names(part: Part, root: Path) -> Iterator[Path]:
    """임시 폴더로 쓸 이름들: 늘 같은 이름 하나와, 그것을 쓸 수 없을 때의 새 이름들."""
    yield part.stash(root)
    while True:
        yield root / f"{part.temporary}{part.sha256[:24]}{os.urandom(4).hex()}"


def _stashes(part: Part, root: Path, deep: bool = False) -> list[Stash]:
    """이 부품을 받던, 앱의 것이 확인된 임시 폴더. `deep`: 예전 버전이 꺼내 둔 파일까지 읽어 확인한다."""
    start = f"{part.temporary}{part.sha256[:24]}"
    try:
        names = sorted(name for name in os.listdir(root) if name.startswith(start) and TEMPORARY.fullmatch(name))
    except OSError:
        return []
    found = (Stash.find(root / name, part.sha256, lambda folder: _proven(folder, deep)) for name in names)
    return [stash for stash in found if stash]


def part_received(part: Part, root: Path) -> int:
    """받다가 멈춘 양(바이트). 이어 받을 수 있는 것만 센다. 주소 여럿에서 받으면 이미 제자리에 놓은 것도 받은 것이다."""
    if part.pieces:
        return sum(piece.size if state(piece, root) == READY else part_received(piece, root) for piece in part.pieces)
    return min(max((stash.size(DOWNLOAD) for stash in _stashes(part, root) if stash.usable()), default=0), part.size)


# 받기


def get(part: Part, root: Path, fetch: Callable, stop: Callable[[], object] = lambda: None,
        say: Callable[[str, int], None] = lambda doing, received: None) -> None:
    """부품 하나를 받아 확인하고 제자리에 놓는다. 이미 온전하면 아무것도 받지 않는다.

    `fetch(주소, 연 파일, 크기, stop, 진행)`은 fetch.fetch. `say("receiving" | "checking", 받은 바이트)`.
    실패하면 Trouble, 멈추면 Stopped를 낸다. 어느 쪽이든 받던 파일은 남아 다음에 이어 받는다. 버리려면 discard."""
    if part.pieces:
        return _get_each(part, root, fetch, stop, say)
    say("checking", part_received(part, root))
    if state(part, root, lambda path, file: intact(path, file, stop)) == READY:
        discard(part, root)
        return
    if odd := strangers(part, root):
        raise _strangers(part, root, odd)
    _empty_places(part, root, stop)        # 놓을 수 없는 것은 받기 전에 알린다
    _sweep(root)
    try:
        with _alone(part, root) as stash:
            # 기다리는 사이에 다른 NoseOut이 받아 놓았을 수 있다
            if state(part, root, lambda path, file: intact(path, file, stop)) != READY:
                _receive(part, root, stash, fetch, stop, say)
                say("checking", part.size)
                _check(part, stash, stop)
                _put(part, root, stash, stop)
    except OSError as error:
        raise explain(error, root) from error
    discard(part, root)


def _get_each(part: Part, root: Path, fetch: Callable, stop: Callable[[], object], say: Callable[[str, int], None]) -> None:
    """주소마다 차례로. 놓지 못할 것과 모자란 공간은 첫 번째를 받기 전에 알린다."""
    say("checking", part_received(part, root))
    wanted = [piece for piece in part.pieces if state(piece, root, lambda path, file: intact(path, file, stop)) != READY]
    if odd := strangers(part, root):
        raise _strangers(part, root, odd)
    placed = most = 0
    for piece in wanted:                    # 압축 파일은 꺼내고 나면 지운다: 가장 많이 차지하는 순간을 셈한다
        _empty_places(piece, root, stop)
        most = max(most, placed + piece.size - part_received(piece, root) + (piece.unpacked if piece.packed else 0))
        placed += piece.unpacked
    if wanted and (free := shutil.disk_usage(root).free) < most + SPARE:
        raise _full(root, most + SPARE - free)
    before = part.size - sum(piece.size for piece in wanted)
    for piece in wanted:
        get(piece, root, fetch, stop, lambda doing, received, before=before: say(doing, before + received))
        before += piece.size
    for piece in part.pieces:
        discard(piece, root)


def _receive(part: Part, root: Path, stash: Stash, fetch: Callable, stop: Callable[[], object], say) -> None:
    if not stash.owns(DOWNLOAD):
        stash.create(DOWNLOAD).close()
    with stash.held(DOWNLOAD) as download:       # 여기서 연 파일에만 쓴다. 이름으로 다시 열지 않는다
        resumed = download.seek(0, os.SEEK_END) > 0
        _fetch(part, root, download, fetch, stop, say)
        download.seek(0)
        if resumed and _digest(download, stop) != part.sha256:
            download.truncate(0)                 # 이어 붙인 것이 틀렸다: 처음부터 한 번 더
            _fetch(part, root, download, fetch, stop, say)


def _fetch(part: Part, root: Path, download: BinaryIO, fetch: Callable, stop: Callable[[], object], say) -> None:
    size = download.seek(0, os.SEEK_END)
    have = min(size, part.size)
    need = part.size - have + (part.unpacked if part.packed else 0) + SPARE
    free = shutil.disk_usage(root).free
    if free < need:
        raise _full(root, need - free)
    if size != part.size:
        say("receiving", have)
        fetch(part.url, download, part.size, stop, lambda received: say("receiving", received))


def _check(part: Part, stash: Stash, stop: Callable[[], object]) -> None:
    download = stash.folder / DOWNLOAD
    if os.path.getsize(download) != part.size or digest(download, stop) != part.sha256:
        stash.remove(DOWNLOAD)
        log.warning("a downloaded part (%s) did not match the list and was deleted", part.key)
        raise Trouble("different", "받은 파일이 정해 둔 것과 달라 지웠습니다. 다시 누르세요. 되풀이되면 보안 프로그램이나 회사·학교의 "
                      "인터넷이 파일을 바꾸는 것일 수 있으니 다른 인터넷에서 받아 보세요.")


def unpack(part: Part, archive: Path, create: Callable[[str], BinaryIO], stop: Callable[[], object] = lambda: None) -> None:
    """목록에 있는 파일만 꺼낸다. `create(이름)`이 새 파일을 만든다. 하나라도 없거나 크기나 내용이 다르면 그만둔다."""
    wanted = {f"{part.inside}/{f.name}" if part.inside else f.name: f for f in part.files}
    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as packed:
                for name, file in list(wanted.items()):
                    with packed.open(name) as source:
                        _write(source, create(file.name), file, stop)
                    del wanted[name]
        else:
            with tarfile.open(archive, "r:gz") as packed:
                for member in packed:
                    if stop():
                        raise Stopped
                    if (file := wanted.get(member.name)) and member.isreg():
                        _write(packed.extractfile(member), create(file.name), file, stop)
                        del wanted[member.name]
    except (KeyError, zipfile.BadZipFile, tarfile.TarError, EOFError) as error:
        raise _odd_archive(part) from error
    if wanted:
        raise _odd_archive(part)


def _odd_archive(part: Part) -> Trouble:
    log.warning("the archive of %s does not hold the listed files", part.key)
    return Trouble("archive", "받은 파일에서 필요한 것을 꺼내지 못했습니다. NoseOut을 새 버전으로 바꾼 뒤 다시 해 보세요.")


def _write(source: BinaryIO, out: BinaryIO, file: File, stop: Callable[[], object]) -> None:
    sha, left = hashlib.sha256(), file.size
    with source, out:
        while block := source.read(min(BLOCK, left + 1)):
            if stop():
                raise Stopped
            left -= len(block)
            if left < 0:
                break
            sha.update(block)
            out.write(block)
        _settle(out)
    if left or sha.hexdigest() != file.sha256:
        raise KeyError(file.name)


def _settle(out: BinaryIO) -> None:
    """디스크에 다 쓰일 때까지 기다린다. 제자리에 놓은 뒤 전원이 나가면 크기만 맞고 내용이 빈 파일이 남을 수 있다."""
    out.flush()
    os.fsync(out.fileno())


def _places(part: Part, root: Path) -> Iterator[tuple[File, Path, Path | None]]:
    """파일마다 놓을 자리와, 그리로 가는 길을 막은 것(폴더가 아닌 파일이나 끊긴 연결)."""
    for file in part.files:
        above = [root / folder for folder in reversed(Path(part.folder, file.name).parents)]
        yield file, part.home(root) / file.name, next((a for a in above if os.path.lexists(a) and not os.path.isdir(a)), None)


def _empty_places(part: Part, root: Path, stop: Callable[[], object]) -> list[File]:
    """아직 놓지 않은 파일. 그 자리에 앱이 받은 것이라고 확인되지 않은 것이 있으면 Trouble. 라이선스 글은 놓을 수 없으면 놓지 않고 넘어간다."""
    empty, found = [], {}
    for file, target, blocked in _places(part, root):
        if blocked:
            if file.opened:
                raise _no_folder(blocked)
        elif not os.path.lexists(target):
            empty.append(file)
        elif file.opened and (seen := examine(target, file, stop)) != RIGHT:
            found.setdefault(seen, []).append(target)
    if found:
        raise _in_the_way(found)
    return empty


def in_the_way(part: Part, root: Path) -> Trouble | None:
    """[다시 받기]를 누르기 전에 사용자가 먼저 치워야 하는 것. 파일을 읽지 않으므로 화면에서 불러도 된다."""
    if odd := strangers(part, root):
        return _strangers(part, root, odd)
    found = {}
    for file, target, blocked in _places(part, root):
        if file.opened and blocked:
            return _no_folder(blocked)
        if file.opened and os.path.lexists(target) and not (os.path.isfile(target) and _looks_right(target, file)):
            found.setdefault(FOLDER if os.path.isdir(target) else OTHER if os.path.exists(target) else GONE, []).append(target)
    return _in_the_way(found) if found else None


def _put(part: Part, root: Path, stash: Stash, stop: Callable[[], object]) -> None:
    """확인한 파일을 빈 자리에 놓는다. 같은 드라이브면 이름만 바뀐다. 이미 있는 파일은 온전한 것도 아닌 것도 건드리지 않는다."""
    home, download = part.home(root), stash.folder / DOWNLOAD
    if part.packed:
        for top in {name.split("/")[0] for name in stash.made if "/" in name and not name.startswith("..")}:
            stash.remove_under(top)        # 지난번에 꺼내다 멈췄다
        made = stash.folder_for("files")
        try:
            unpack(part, download, lambda name: stash.create(f"{made}/{name}"), stop)
        except BaseException:
            with contextlib.suppress(OSError):
                stash.remove_under(made)   # 공간이 모자라 멈췄을 수 있다
            raise
    else:
        with stash.held(DOWNLOAD) as received:
            _settle(received)
    empty = _empty_places(part, root, stop)
    home.parent.mkdir(parents=True, exist_ok=True)
    if not (part.packed and _move(stash, made, home, stop)):
        for file in empty:
            try:
                target = home / file.name
                target.parent.mkdir(parents=True, exist_ok=True)
                there = not _move(stash, f"{made}/{file.name}" if part.packed else DOWNLOAD, target, stop, None if file.opened else 0)
            except (OSError, Trouble):
                if file.opened:
                    raise
                log.info("a license text was not put in place")
                continue
            if there and file.opened:
                raise _in_the_way({FOLDER if target.is_dir() else OTHER: [target]})
    # 옮긴 자리에서 한 번 더 읽는다: 백신이 여는 순간 막거나 치우면 여기서 드러난다
    found: dict[str, list[Path]] = {}
    for file in part.files:
        if file.opened and (seen := examine(home / file.name, file, stop)) != RIGHT:
            found.setdefault(seen, []).append(home / file.name)
    if found:
        raise _vanished(found[GONE]) if GONE in found else _in_the_way(found)
    if odd := strangers(part, root):
        raise _strangers(part, root, odd)


def _move(stash: Stash, name: str, target: Path, stop: Callable[[], object], patience: float | None = None) -> bool:
    """빈 자리로 옮긴다. 그 이름이 이미 있으면 False. Windows의 rename은 이름이 있으면 실패하므로, 확인한 뒤에 생긴 것도 덮어쓰지 않는다.
    백신은 방금 만든 프로그램을 몇 초 동안 잡고 있곤 한다. PATIENCE초까지 다시 해 본다."""
    source, until = stash.folder / name, time.monotonic() + (PATIENCE if patience is None else patience)
    while True:
        try:
            os.rename(source, target)
            return True
        except FileExistsError:
            return False
        except PermissionError as error:
            if getattr(error, "winerror", None) in VIRUS_CODES:
                raise _blocked(source) from error
            if not source.exists():
                raise _vanished([target]) from error
            if time.monotonic() > until:
                raise _held_by_someone(target, getattr(error, "winerror", None)) from error
        except FileNotFoundError as error:
            raise _vanished([target]) from error
        except OSError as error:
            if error.errno != errno.EXDEV and getattr(error, "winerror", None) != 17:
                raise
            return source.is_file() and _copy(stash, source, target, stop, patience)      # 폴더면 부른 쪽이 파일마다 다시 부른다
        if stop():
            raise Stopped
        time.sleep(0.25)


def _copy(stash: Stash, source: Path, target: Path, stop: Callable[[], object], patience: float | None) -> bool:
    """다른 드라이브로 이어 둔 폴더에 놓는다. 이름만 바꿔 옮길 수 없으므로 옆에 새 임시 이름으로 다 쓴 뒤 이름을 바꾼다.
    임시 파일도 기록해 두므로 여기서 꺼지면 다음에 받거나 취소할 때 지운다."""
    temporary = stash.beside(target)
    try:
        with stash.create(temporary) as out, open(source, "rb") as received:
            while block := received.read(BLOCK):
                if stop():
                    raise Stopped
                out.write(block)
            _settle(out)
        return _move(stash, temporary, target, stop, patience)
    except OSError as error:
        if (trouble := explain(error, Path(os.path.realpath(target.parent)))).kind == "full":
            raise trouble from error
        raise
    finally:
        with contextlib.suppress(OSError):
            stash.remove(temporary)        # 이름을 바꾼 뒤에 같은 이름으로 생긴 것은 다른 파일이라 남는다


# 지우기


def old_files(part: Part, root: Path) -> list[tuple[Path, File]]:
    """예전 버전이 이 부품의 자리 옆에 받아 둔 파일. 이제 쓰지 않는다."""
    beside = part.folder.rpartition("/")[0] + "/"
    return [(root / name, File(name, size, sha256)) for name, size, sha256 in _removed_too()
            if name.startswith(beside) and (root / name).is_file() and os.path.getsize(root / name) == size]


def remove(part: Part, root: Path, stop: Callable[[], object] = lambda: None) -> None:
    """받은 부품과, 그 옆에 남은 예전 판을 지운다. 내용이 목록과 같은 파일만 지우고 다른 것은 그대로 둔다. 다른 프로그램이 쓰는 중이면 아무것도 지우지
    않고 Trouble. 마지막에 놓은 것부터 지운다: 거기서 멈추면 부품이 없는 것으로 보여 쓰지 않는다."""
    _erase([(part.home(root) / file.name, file) for file in reversed(part.files)] + old_files(part, root), root, stop)
    discard(part, root)


def remove_old(part: Part, root: Path, stop: Callable[[], object] = lambda: None) -> None:
    _erase(old_files(part, root), root, stop)


def _erase(files: list[tuple[Path, File]], root: Path, stop: Callable[[], object]) -> None:
    release([path for path, _ in files])
    opened: list[tuple[Path, int]] = []
    until = time.monotonic() + PATIENCE
    try:
        for path, file in files:
            if not os.path.isfile(path):
                continue
            while True:
                try:
                    handle = open_to_delete(path)
                    break
                except FileNotFoundError:
                    handle = None
                    break
                except OSError as error:                 # 방금 끝낸 엔진이나 백신이 아직 놓지 않았을 수 있다
                    if _code(error) not in (5, *IN_USE_CODES) or time.monotonic() > until:
                        raise _not_removed(path, error) from error
                if stop():
                    raise Stopped
                time.sleep(0.25)
            if handle is None:
                continue
            with open(handle, "rb", closefd=False) as source:
                right = os.fstat(handle).st_size == file.size and _digest(source, stop) == file.sha256
            if right:
                opened.append((path, handle))
            else:
                os.close(handle)
        for path, handle in opened:
            while True:
                try:
                    delete_opened(handle, path)
                    break
                except OSError as error:                 # 실행 중인 DLL은 열리지만 지워지지 않는다
                    if time.monotonic() > until:
                        raise _not_removed(path, error) from error
                time.sleep(0.25)
    finally:
        for _, handle in opened:
            os.close(handle)
    above = {folder for path, _ in files for folder in path.parents if root in folder.parents}
    for folder in sorted(above, key=lambda folder: -len(folder.parts)):
        if not is_link(folder):
            with contextlib.suppress(OSError):           # 비어 있을 때만 없어진다
                os.rmdir(folder)


def release(paths: list[Path]) -> None:
    """쓰느라 열어 둔 것을 놓는다(_hold). 지우려면 먼저 놓아야 한다."""
    with _held_lock:
        for path in paths:
            if held := _held.pop(os.path.normcase(path), None):
                held.close()


def _not_removed(path: Path, error: OSError) -> Trouble:
    log.warning("a part could not be removed: %s (%s)", type(error).__name__, _code(error) or error.errno)
    return Trouble("in use", f"다른 프로그램이 {path.name} 파일을 쓰고 있어 지우지 못했습니다. 다른 NoseOut이 켜져 있으면 끄고 다시 누르세요.", path.parent)


# 까닭과 할 일. 확인한 것만 말하고, 모르면 모른다고 한다


def _listed(files: list[Path]) -> str:
    return ", ".join(f.name for f in files[:3]) + (f" 외 {len(files) - 3}개" if len(files) > 3 else "")


def _in_the_way(found: dict[str, list[Path]]) -> Trouble:
    """부품을 놓을 자리에 있는, 그대로 쓸 수 없는 것."""
    log.warning("places of a part are taken: %s", {seen: len(files) for seen, files in found.items()})
    for seen in (FOLDER, OTHER, GONE, BLOCKED, DENIED, BUSY, UNREADABLE):
        if files := found.get(seen):
            break
    names, folder = _listed(files), files[0].parent
    if seen == FOLDER:
        return Trouble("folder in place", f"부품을 둘 자리에 이름이 같은 폴더가 있습니다: {names}. {folder} 폴더를 열어 그 폴더를 다른 곳으로 옮기거나 "
                       "이름을 바꾼 뒤 다시 누르세요.", folder)
    if seen == OTHER:
        return Trouble("not ours", f"부품을 둘 자리에 내용이 다른 파일이 있습니다: {names}. NoseOut은 이 파일을 바꾸거나 지우지 않습니다. "
                       f"{folder} 폴더를 열어, 필요한 파일이면 다른 곳으로 옮기고 필요 없으면 지운 뒤 다시 누르세요.", folder)
    if seen == BLOCKED:
        return _blocked(files[0])
    if seen == GONE:
        return Trouble("broken link", f"부품을 둘 자리에 끊긴 연결이 있습니다: {names}. {folder} 폴더를 열어 그 연결을 지우거나 옮긴 뒤 다시 누르세요.", folder)
    if seen == BUSY:
        return Trouble("in use", f"다른 프로그램이 쓰고 있어 {names} 파일을 확인하지 못했습니다. 그 프로그램을 닫거나 잠시 기다린 뒤 다시 누르세요. "
                       f"파일이 있는 곳: {folder}", folder)
    if seen == DENIED:
        return Trouble("denied", f"{names} 파일을 읽을 권한이 없습니다. {folder} 폴더를 열어 그 파일을 다른 곳으로 옮기거나 지운 뒤 다시 누르세요. "
                       "옮길 수도 없으면 이 PC를 관리하는 사람에게 물어보세요.", folder)
    return Trouble("unreadable", f"{names} 파일을 읽지 못했습니다. {folder} 폴더를 열어 그 파일을 다른 곳으로 옮긴 뒤 다시 누르세요. "
                   "되풀이되면 드라이브에 문제가 있을 수 있습니다.", folder)


def _strangers(part: Part, root: Path, odd: list[str]) -> Trouble:
    return Trouble("strangers", f"{LOADED_WHOLE[part.key]} 폴더에 이 앱의 것이 아닌 파일이 있어 쓸 수 없습니다: {', '.join(odd[:3])}. "
                   f"{part.home(root)} 폴더를 열어 그 파일을 다른 곳으로 옮긴 뒤 다시 누르세요.", part.home(root))


def _no_folder(folder: Path) -> Trouble:
    if is_link(folder):
        return Trouble("folder", f"부품을 둘 폴더가 다른 곳으로 연결되어 있는데 그곳을 열 수 없습니다: {folder}. 그 드라이브가 꽂혀 있는지 확인하고, "
                       "이제 쓰지 않는 연결이면 지운 뒤 다시 누르세요.", folder.parent)
    return Trouble("folder", f"부품을 둘 폴더의 자리에 이름이 같은 파일이 있습니다: {folder}. 그 파일을 다른 곳으로 옮긴 뒤 다시 누르세요.", folder.parent)


def _blocked(path: Path) -> Trouble:
    return Trouble("blocked", "백신이 받은 파일을 위험한 것으로 보고 막았습니다(Windows가 그렇게 알렸습니다). 원래 올라온 것과 같은 파일인지는 "
                   "확인했습니다. 백신의 검사 기록에서 이 파일을 허용한 뒤 다시 누르세요. "
                   f"파일이 있던 곳: {path.parent}", path.parent)


def _vanished(files: list[Path]) -> Trouble:
    return Trouble("vanished", f"받은 파일이 사라졌습니다: {_listed(files)}. NoseOut은 지우지 않았습니다. 백신의 검사 기록에 이 파일이 있으면 허용하고, "
                   "없으면 그대로 다시 누르세요.")


def _held_by_someone(target: Path, code: int | None) -> Trouble:
    if code in IN_USE_CODES:
        return Trouble("in use", f"다른 프로그램이 방금 받은 파일을 쓰고 있어 제자리에 놓지 못했습니다: {target.name}. 잠시 기다린 뒤 다시 누르세요. "
                       "받은 것은 남아 있습니다.")
    return Trouble("held", f"Windows가 방금 받은 파일을 제자리에 놓지 못하게 했습니다: {target}. 그 폴더를 열어 둔 프로그램이 있으면 닫고 다시 누르세요. "
                   "되풀이되면 Windows를 다시 시작한 뒤 해 보세요.", target.parent)


def _full(root: Path, lacking: int) -> Trouble:
    megabytes = max(1, -(-lacking // (1 << 20)))
    return Trouble("full", f"{root.anchor} 드라이브에 공간이 {megabytes:,}MB 모자랍니다. 비운 뒤 다시 누르세요.")


def _writable(folder: Path) -> bool:
    try:
        with tempfile.TemporaryFile(dir=folder):
            return True
    except OSError:
        return False


def explain(error: OSError, root: Path) -> Trouble:
    """파일을 쓰거나 옮기다 난 오류."""
    code = _code(error)
    log.warning("could not put a part in place: %s (%s)", type(error).__name__, code or error.errno)
    path = Path(error.filename) if isinstance(error.filename, str) and error.filename else root
    if error.errno == errno.ENOSPC or code in (39, 112):
        return Trouble("full", f"{root.anchor} 드라이브에 공간이 모자랍니다. 비운 뒤 다시 누르세요.")
    if code in VIRUS_CODES:
        return _blocked(path)
    if code == 19 or error.errno == errno.EROFS:
        return Trouble("read only", f"{root.anchor} 드라이브가 쓰기 금지로 되어 있습니다. 쓰기 금지를 풀거나 NoseOut 폴더를 다른 드라이브로 옮긴 뒤 다시 누르세요.",
                       root)
    if code in IN_USE_CODES:
        return Trouble("in use", f"다른 프로그램이 {path.name} 파일을 쓰고 있습니다. 그 프로그램을 닫거나 잠시 기다린 뒤 다시 누르세요.")
    if isinstance(error, PermissionError):
        place = next((p for p in path.parents if p.is_dir()), root)
        if place == root or root not in place.parents or not _writable(root):
            return Trouble("not writable", f"NoseOut 폴더({root})에 쓸 수 없습니다. NoseOut 폴더를 문서 폴더처럼 쓸 수 있는 곳으로 옮기거나, "
                           "설치 파일로 설치한 뒤 다시 누르세요.", root)
        return Trouble("not writable", f"이 폴더에 쓸 권한이 없습니다: {place}. 그 폴더를 다른 곳으로 옮기거나 이름을 바꾼 뒤 다시 누르세요. 새 폴더를 만들어 받습니다.",
                       place.parent)
    if isinstance(error, FileNotFoundError):
        return _vanished([path])
    return Trouble("files", "받은 파일을 저장하지 못했습니다. 드라이브를 확인하고 다시 누르세요.")


# 임시 폴더


@contextlib.contextmanager
def _alone(part: Part, root: Path) -> Iterator[Stash]:
    """임시 폴더를 혼자 쓴다. 같은 앱 폴더에서 NoseOut을 두 개 켤 수 있다(설정 폴더가 다를 때)."""
    stash = max((found for found in _stashes(part, root, deep=True) if found.usable()), key=lambda found: found.size(DOWNLOAD), default=None)
    try:
        if stash and not stash.open(part.sha256):
            raise Trouble("another", "다른 NoseOut이 같은 것을 받고 있습니다. 끝난 뒤 다시 누르세요.")
    except FileNotFoundError:          # 그사이 다른 파일이 되었다: 쓰지 않고 새 이름으로 받는다
        stash = None
    stash = stash or Stash.make(_names(part, root), part.sha256)
    try:
        yield stash
    finally:
        stash.close()


def discard(part: Part, root: Path) -> None:
    """받던 것을 버린다. 다른 NoseOut이 쓰는 중이면 그대로 둔다. 주소 여럿에서 받으면 제자리에 놓은 파일은 여기서 지우지 않는다(remove)."""
    for piece in part.each:
        for stash in _stashes(piece, root, deep=True):
            _clear(stash, piece.sha256)


def _clear(stash: Stash, sha256: str) -> None:
    try:
        if stash.open(sha256):
            stash.clear()
    except OSError:
        log.info("a temporary folder for parts could not be opened for clearing")


def _sweep(root: Path) -> None:
    """지금 목록의 것이 아닌 임시 폴더(옛 버전이나 옛 받기 도구가 남긴 것)에서 앱이 만든 것을 지운다."""
    current = tuple(f"{one.temporary}{one.sha256[:24]}" for part in PARTS.values() for one in part.each)
    with contextlib.suppress(OSError):
        for name in os.listdir(root):
            if TEMPORARY.fullmatch(name) and not name.startswith(current) and \
                    (stash := Stash.find(root / name, None, lambda folder: _proven(folder, True))):
                _clear(stash, "")


# 기록을 남기지 않던 때의 이름. 뒤의 셋은 0.1.0까지 있던 받기 스크립트가 만들었다
ARCHIVES = (DOWNLOAD, "ffmpeg.zip", "engine.tar.gz", "model.gguf")
UNPACKED = ("files", "expanded")


def _removed_too() -> list[tuple[str, int, str]]:
    """이제 받지 않지만 예전 버전이 받았을 수 있는 파일: 앱 폴더에서 본 자리, 크기, SHA-256."""
    lines = (line.split("|") for line in json.loads(LIST.read_text(encoding="utf-8"))["removed_too"])
    return [(name.replace("\\", "/"), int(size), sha256) for size, sha256, name in lines]


def places() -> set[str]:
    """부품을 놓는 자리 모두, 앱 폴더에서 본 이름. 예전 버전이 놓던 자리도 든다."""
    return {f"{part.folder}/{file.name}" for part in PARTS.values() for file in part.files} | {name for name, _, _ in _removed_too()}


def _proven(folder: Path, deep: bool) -> dict[str, str] | None:
    """기록이 없는 임시 폴더에서 앱의 것이라고 내용으로 확인되는 파일: 받을 파일의 앞부분과 같은 것과, 부품 목록에 있는 것.
    빈 파일은 폴더의 이름이나 다른 파일로 앱의 폴더라는 것이 확인될 때만 센다. 하나도 확인되지 않으면 None."""
    made = {}
    for name in ARCHIVES:
        path = folder / name
        if os.path.lexists(path):
            with contextlib.suppress(OSError):
                if single(path) and any(_begins(path, one.begins) for part in PARTS.values() for one in part.each):
                    made[name] = number(path)
                elif name == DOWNLOAD and os.lstat(path).st_size:
                    return None                # 앱이 받던 자리에 다른 파일이 있다: 이 폴더는 쓰지 않는다
    if deep:
        listed = {(file.size, file.sha256): None for part in PARTS.values() for file in part.files} | \
                 {(size, sha256): None for _, size, sha256 in _removed_too()}
        sizes = {size for size, _ in listed}
        for top in UNPACKED:
            for above, folders, names in os.walk(folder / top) if not is_link(folder / top) else ():
                folders[:] = [name for name in folders if not is_link(Path(above, name))]
                for name in names:
                    path = Path(above, name)
                    with contextlib.suppress(OSError):
                        if number(path) and (size := os.lstat(path).st_size) in sizes and (size, digest(path)) in listed:
                            made[path.relative_to(folder).as_posix()] = number(path)
    if made or folder.name in {one.stash(folder.parent).name for part in PARTS.values() for one in part.each}:
        for name in (IN_USE, DOWNLOAD):
            path = folder / name
            if single(path) and os.lstat(path).st_size == 0:
                made[name] = number(path)
    return made or None


def _begins(path: Path, head: bytes) -> bool:
    with open(path, "rb") as source:
        seen = source.read(len(head))
    return seen == head
