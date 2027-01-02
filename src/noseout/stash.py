"""부품을 받는 임시 폴더 하나. 앱이 만든 것이 확인된 파일만 이어 쓰거나 지우고, 나머지는 그대로 둔다.

- 폴더도 파일도 없던 이름으로만 만든다. 만든 파일마다 Windows가 붙인 번호와 만든 시각을 폴더의 `record`에 한 줄씩 적는다.
  이름이 같아도 번호나 시각이 다르면 다른 파일이다. 제거 프로그램(installer/noseout.iss의 ReadRecord)도 이 기록을 읽는다.
- 기록이 없는 폴더는 예전 버전이 남긴 것일 수 있다. 그때는 내용으로 확인한다(proven).
- 쓰거나 지울 때는 그 파일을 한 번 열어, 연 것이 그 파일인지 확인하고 그대로 쓰거나 지운다. 확인한 뒤에 이름으로 다시 열지 않는다.
- 기록은 앱이 만든 것인지 확인하는 데만 쓴다. 건드리는 자리는 앱이 쓰는 자리뿐이다(_allowed).
- 폴더를 통째로 지우는 일은 없다. 파일을 하나씩 지우고, 그래서 빈 폴더만 없앤다.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import stat
import time
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

log = logging.getLogger("noseout")

RECORD, IN_USE, DOWNLOAD = "record", "in-use", "download"
HEAD = "NoseOut parts"                # record의 첫 줄: "NoseOut parts|받을 파일의 SHA-256"
BESIDE = ".noseout-part"              # 다른 드라이브로 옮길 때 옮길 곳에 만드는 임시 파일의 끝


def is_link(path: Path) -> bool:
    return os.path.islink(path) or os.path.isjunction(path)


def _number(about: os.stat_result) -> str | None:
    """파일의 번호와 만든 시각(1601년부터 100나노초), 16진수 열여섯 자리씩. 보통 파일이 아니면 None."""
    if not stat.S_ISREG(about.st_mode):
        return None
    made = getattr(about, "st_birthtime_ns", 0) // 100 + 116444736000000000
    return f"{about.st_ino & (1 << 64) - 1:016X}{made:016X}"


def number(path: Path) -> str | None:
    try:
        return _number(os.lstat(path))
    except OSError:
        return None


def single(path: Path) -> bool:
    """이름이 하나뿐인 보통 파일인가. 하드 링크로 이어진 파일에 쓰면 다른 이름의 내용도 바뀐다."""
    try:
        about = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(about.st_mode) and about.st_nlink == 1


def open_file(path: str | Path, access: int, shared: int, flags: int = 0x80) -> int:
    """Windows의 권한과 공유를 정해 있는 파일을 연다(CreateFileW)."""
    if os.name != "nt":
        return os.open(path, os.O_RDWR if access & 0x40000000 else os.O_RDONLY)
    import ctypes
    import msvcrt
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                              wintypes.HANDLE]
    handle = k.CreateFileW(str(path), access, shared, None, 3, flags, None)      # OPEN_EXISTING
    if handle == wintypes.HANDLE(-1).value:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code), str(path), code)
    return msvcrt.open_osfhandle(handle, (os.O_RDWR if access & 0x40000000 else os.O_RDONLY) | os.O_BINARY | os.O_NOINHERIT)


def _open_made(path: Path, seen: str | None, access: int, shared: int, alone: bool = True) -> int:
    """연 파일이 `seen`인 그 파일일 때만 돌려준다. 링크는 링크 자체를 연다. `alone`: 이름도 하나뿐이어야 한다. 아니면 FileNotFoundError."""
    handle = open_file(path, access, shared, 0x00200080)
    about = os.fstat(handle)
    if not seen or _number(about) != seen or alone and about.st_nlink != 1:
        os.close(handle)
        raise FileNotFoundError(2, "the file is not the one the app made", str(path))
    return handle


def _open_to_write(path: Path, seen: str | None) -> BinaryIO:
    """앱이 만든 그 파일을 읽고 쓰게 연다. 읽기 전용 표시도 연 파일에서 푼다. 열어 둔 동안 Windows는 이름을 바꾸거나 지우지 못하게 한다."""
    handle = _open_made(path, seen, 0x180, 0x7)                          # 속성 읽기와 쓰기
    try:
        with contextlib.suppress(OSError):
            os.fchmod(handle, stat.S_IREAD | stat.S_IWRITE)
    finally:
        os.close(handle)
    return open(path, "r+b", opener=lambda *_: _open_made(path, seen, 0xC0000000, 0x3))


def _delete(path: Path, seen: str) -> None:
    """앱이 만든 그 파일을 연 채로 지운다. 읽기 전용이어도 지운다."""
    handle = _open_made(path, seen, 0x00010180, 0x7, alone=False)        # 지우기, 속성 읽기와 쓰기
    try:
        delete_opened(handle, path)
    finally:
        os.close(handle)


def open_to_delete(path: Path) -> int:
    """읽어 본 그 파일을 그대로 지울 수 있게 연다. 열어 둔 동안 다른 프로그램은 쓰지 못한다. 링크면 링크 자체를 연다."""
    return open_file(path, 0x80010100, 0x5, 0x00200080)                  # 읽기, 지우기, 속성 쓰기


def delete_opened(handle: int, path: Path) -> None:
    """연 그 파일을 지운다. `path`는 오류에 적을 이름이다."""
    if os.name != "nt":
        return path.unlink()
    import ctypes
    import msvcrt
    from ctypes import wintypes

    change = ctypes.WinDLL("kernel32", use_last_error=True).SetFileInformationByHandle
    change.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    if not change(msvcrt.get_osfhandle(handle), 21, ctypes.byref(wintypes.DWORD(0x13)), 4):        # FileDispositionInfoEx
        with contextlib.suppress(OSError):                               # NTFS가 아니면 위의 것이 없다
            os.fchmod(handle, stat.S_IREAD | stat.S_IWRITE)
        if not change(msvcrt.get_osfhandle(handle), 4, ctypes.byref(wintypes.DWORD(1)), 1):        # FileDispositionInfo
            code = ctypes.get_last_error()
            raise OSError(None, ctypes.FormatError(code), str(path), code)


def _allowed(name: str) -> bool:
    """앱이 쓰는 자리의 이름인가: 임시 폴더 안의 정해진 자리와, 다른 드라이브로 옮길 때 실제 부품의 자리 옆에 만드는 임시 파일."""
    from . import parts

    if beside := re.fullmatch(rf"\.\./(.+)\.[0-9a-f]{{8}}{re.escape(BESIDE)}", name):
        return beside[1] in parts.places()
    top, *steps = name.split("/")
    if not steps:
        return name in (RECORD, IN_USE, *parts.ARCHIVES)
    return re.sub(r"-[0-9]+$", "", top) in parts.UNPACKED and \
        all(step and step == step.rstrip(" .") and not re.search(r'[\x00-\x1f\\:|]', step) for step in steps)


def read_record(folder: Path, sha256: str | None, proven: Callable[[Path], dict[str, str] | None]) -> dict[str, str] | None:
    """만든 파일의 이름 → 번호. 기록이 없거나, 이 폴더에서 만든 기록이 아니거나, `sha256`을 받던 것이 아니면 None."""
    try:
        with open(folder / RECORD, "rb") as source:
            lines = source.read(1 << 20).decode("utf-8", "replace").split("\n")
    except OSError:
        return None
    kind, _, receiving = lines[0].partition("|")
    if kind != HEAD or sha256 not in (None, receiving):
        return None
    made = {}
    for line in lines[1:-1]:
        name, _, seen = line.partition("|")
        if _allowed(name) and len(seen) == 32:
            made[name] = seen
    if not made.get(RECORD) or made[RECORD] != number(folder / RECORD):      # 통째로 복사한 폴더도 여기서 걸린다
        return None
    if last := lines[-1].rstrip("\0"):          # 줄바꿈으로 끝나지 않은 마지막 줄은 적다가 꺼진 것이다. 그 파일은 남은 글이나 내용으로 확인한다
        name, _, seen = last.partition("|")
        now = number(folder / name) if _allowed(name) and len(seen) >= 16 else None      # 앞의 16자가 파일의 번호다
        made |= (proven(folder) or {}) | ({name: now} if now and now.startswith(seen) else {})
    return made


class Stash:
    """열어 둔 임시 폴더. 여는 동안 다른 NoseOut은 쓰지 못한다. 앱이 죽으면 잠금은 Windows가 푼다."""

    def __init__(self, folder: Path, made: dict[str, str]):
        self.folder, self.made = folder, made
        self._record: BinaryIO | None = None
        self._lock: BinaryIO | None = None

    @staticmethod
    def make(names: Iterator[Path], sha256: str) -> Stash:
        """`names` 가운데 아직 없는 첫 이름으로 새로 만든다."""
        for folder in names:
            try:
                os.mkdir(folder)
            except FileExistsError:
                continue
            stash = Stash(folder, {})
            if stash.open(sha256):
                return stash
        raise AssertionError("names never end")

    @staticmethod
    def find(folder: Path, sha256: str | None, proven: Callable[[Path], dict[str, str] | None]) -> Stash | None:
        """있는 폴더가 앱의 것이면 그것. 아니면 None. 여기서는 아무것도 쓰지 않는다."""
        if is_link(folder) or not folder.is_dir():
            return None
        made = proven(folder) if not os.path.lexists(folder / RECORD) else read_record(folder, sha256, proven)
        return None if made is None else Stash(folder, made)

    def open(self, sha256: str) -> bool:
        """쓰기 시작한다. 다른 NoseOut이 쓰고 있으면 False. 기록이 앱이 만든 그 파일이 아니면 아무것도 쓰지 않고 FileNotFoundError."""
        there = os.path.lexists(self.folder / IN_USE)
        if there and not self._take():
            return False
        try:
            if RECORD in self.made:
                self._record = _open_to_write(self.folder / RECORD, self.made[RECORD])
                self._record.seek(-1, os.SEEK_END)
                if self._record.read(1) != b"\n":             # 적다가 꺼진 줄 뒤에 이어 쓰면 다음 줄까지 읽지 못한다
                    self._add("\n", *self.made)
            else:                                 # 내용으로 확인한 예전 버전의 폴더: 이제부터는 기록으로 안다
                self._start(sha256)
            if not there:
                self.create(IN_USE).close()
                return self._take()
        except FileExistsError:                   # 방금 다른 NoseOut이 만들었다
            self.close()
            return False
        except BaseException:
            self.close()
            raise
        return True

    def _start(self, sha256: str) -> None:
        self._record = open(self.folder / RECORD, "xb")
        self.made = {RECORD: _number(os.fstat(self._record.fileno())) or ""} | self.made
        self._add(f"{HEAD}|{sha256}\n", *self.made)

    def _add(self, before: str, *names: str) -> None:
        self._record.seek(0, os.SEEK_END)
        self._record.write((before + "".join(f"{name}|{self.made[name]}\n" for name in names)).encode())
        self._record.flush()

    def _note(self, name: str, out: BinaryIO) -> None:
        self.made[name] = _number(os.fstat(out.fileno())) or ""
        self._add("", name)

    def usable(self) -> bool:
        """여기서 이어 받아도 되는가. 앱이 쓸 이름을 다른 파일이 차지했거나, 받던 파일이 다른 이름으로도 이어져 있으면 안 된다."""
        return all(not os.path.lexists(self.folder / name) or self.owns(name) and single(self.folder / name) for name in (RECORD, IN_USE, DOWNLOAD))

    def owns(self, name: str) -> bool:
        """앱이 만든 그 파일인가. 임시 폴더 안의 폴더가 다른 곳을 가리키면 그 너머는 아니다."""
        seen = self.made.get(name)
        return bool(seen) and seen == number(self.folder / name) and \
            (name.startswith("..") or not any(is_link(self.folder / above) for above in Path(name).parents))

    def size(self, name: str) -> int:
        """이어 받을 수 있는 그 파일의 크기. 아니면 0."""
        path = self.folder / name
        return os.lstat(path).st_size if self.owns(name) and single(path) else 0

    def create(self, name: str) -> BinaryIO:
        """없던 이름으로만 만들고 기록한다. 이미 있으면 FileExistsError."""
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        out = open(path, "xb")
        try:
            self._note(name, out)
        except BaseException:
            out.close()
            raise
        return out

    def beside(self, target: Path) -> str:
        """`target` 옆에 만들 임시 파일의, 기록에 적는 이름."""
        where = f"{target.name}.{os.urandom(4).hex()}{BESIDE}"
        return Path(os.path.relpath(target.parent / where, self.folder)).as_posix()

    def folder_for(self, name: str) -> str:
        """없던 이름으로 새 폴더를 만들고 그 이름을 돌려준다."""
        count = 1
        while True:
            chosen = name if count == 1 else f"{name}-{count}"
            try:
                os.mkdir(self.folder / chosen)
                return chosen
            except FileExistsError:
                count += 1

    @contextlib.contextmanager
    def held(self, name: str) -> Iterator[BinaryIO]:
        """앱이 만든 그 파일을 읽고 쓰게 열어 둔다. 그동안 Windows는 이름을 바꾸거나 지우지 못하게 한다."""
        with _open_to_write(self.folder / name, self.made.get(name)) as handle:
            yield handle

    def remove(self, name: str) -> None:
        """여기서 만든 그 파일이면 지우고, 비게 된 폴더도 없앤다."""
        if self.owns(name):
            with contextlib.suppress(FileNotFoundError):
                _delete(self.folder / name, self.made[name])
        if not name.startswith(".."):
            for folder in list(Path(name).parents)[:-1]:
                try:
                    if not is_link(self.folder / folder):
                        os.rmdir(self.folder / folder)
                except OSError:
                    break

    def remove_under(self, top: str) -> None:
        for name in list(self.made):
            if name.startswith(f"{top}/"):
                self.remove(name)
        with contextlib.suppress(OSError):
            if not is_link(self.folder / top):
                os.rmdir(self.folder / top)

    def clear(self) -> None:
        """여기서 만든 것을 모두 지우고, 비었으면 폴더도 없앤다. 지금 지울 수 없는 것이 있으면 기록과 함께 남겨 다음에 지운다."""
        left = False
        for name in list(self.made):
            if name not in (RECORD, IN_USE):
                try:
                    self.remove(name)
                except OSError:
                    left = True
        self.close()
        try:
            if not left:
                self.remove(IN_USE)
                self.remove(RECORD)
                os.rmdir(self.folder)
        except OSError:
            left = True
        if left:
            log.info("something in a temporary folder for parts was left as it is")

    def _take(self) -> bool:
        self._lock = open(self.folder / IN_USE, "rb")
        if os.name != "nt":
            return True
        import msvcrt

        for _ in range(10):                       # 강제로 끝난 앱의 잠금은 조금 뒤에 풀린다
            try:
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
                return True
            except OSError:
                time.sleep(0.1)
        self.close()
        return False

    def close(self) -> None:
        for handle in (self._lock, self._record):
            if handle is not None:
                handle.close()
        self._lock = self._record = None
