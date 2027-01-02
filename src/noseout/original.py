"""색인·받아쓰기가 사용자의 파일을 여는 한 길. 먼저 연 다음, 연 그것이 색인이 아는 파일인지 확인하고, 그 열린 파일에서만 읽는다.

경로를 확인한 뒤 이름으로 다시 열면 그 사이 파일이나 폴더가 달라질 수 있다. 확인을 아무리 늦춰도 틈은 남는다. 그래서 순서를 바꿨다:
연 파일이 실제로 어느 경로의 것인지 Windows에 물어 그 경로일 때만 쓴다. 이름은 다시 쓰지 않는다. ffmpeg·ffprobe에도 이름이 아니라
열린 파일을 넘긴다(media._Tool). `Original`은 일부러 문자열도 경로 객체도 아니다: 실수로 이름으로 여는 코드는 바로 오류가 난다.

열어 두는 것은 내용을 읽는 동안뿐이고, 엔진의 답을 기다리거나 녹음의 한 구간을 처리하는 동안은 닫혀 있다. 다만 원하는 자리로 옮겨 가지 못하는
녹음(길이를 모르거나 목차가 깨진 파일, 앞 10초와 똑같은 소리가 되풀이되는 긴 녹음)은 한 번에 이어서 풀어야 해서, 엔진의 답을 기다리는 동안에도 끝까지
ffmpeg가 열어 둔다(media._stream). 다시 읽을 때마다 새로 열고 새로 확인한다. 열어 둔 동안에도 사용자는 그 파일을 저장하고, 이름을 바꾸고, 지울 수
있다(모든 공유를 허락한다. 보통의 open()은 지우기와 이름 바꾸기를 막는다). 상위 폴더의 이름 바꾸기와, 다른 파일로 통째로 덮어쓰는 저장은 열려 있는
동안 막힌다. 보통의 open()도 같다."""

from __future__ import annotations

import ctypes
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Iterator

from . import pathkey, rules, scope
from .store import signed64


class Changed(OSError):
    """지금 그 자리에 있는 것이 색인이 아는 파일이 아니다: 바뀌었거나, 없어졌거나, 링크를 지나 다른 곳으로 이어진다."""


@dataclass
class Original:
    """색인이 아는 파일 하나. 읽으려면 open()으로만 연다."""
    path: str
    size: int
    mtime: float
    inode: int                     # store.signed64를 거친 값
    device: int = 0
    changed: int | None = None     # 파일 시스템이 적는 '마지막으로 바뀐 때'(_changed). 모르면 None
    demuxer: str | None = None     # 이름을 모르는 ffmpeg에 알려 줄 형식 (media.probe가 필요할 때만 정한다)

    @contextmanager
    def open(self) -> Iterator[BinaryIO]:
        """열 때와 다 읽었을 때 모두 본다: 읽는 사이 같은 파일에 덮어썼으면 읽은 것을 쓰지 않는다."""
        with _opened(self.path) as (file, _):
            self._same(file)
            yield file
            self._same(file)

    def check(self) -> None:
        """지금도 그대로인가. 읽은 것을 색인에 적기 직전에 본다: 엔진의 답을 기다리는 동안에는 파일이 닫혀 있다."""
        with self.open():
            pass

    def _same(self, file: BinaryIO) -> None:
        now = os.fstat(file.fileno())
        if (now.st_size, now.st_mtime, signed64(now.st_ino)) != (self.size, self.mtime, self.inode) or (
                self.changed is not None and _changed(file) != self.changed):
            raise Changed("읽는 사이 파일이 바뀌었습니다")


def look(path: str) -> Original:
    """지금 그 자리에 있는 파일. 링크·정션을 지나면 다른 곳에 있는 것이므로 Changed."""
    with _opened(path) as (file, now):
        return Original(path, now.st_size, now.st_mtime, signed64(now.st_ino), signed64(now.st_dev), _changed(file))


def head(path: str, length: int) -> bytes:
    """파일의 앞부분. 색인하기 전에 무슨 파일인지 볼 때 쓴다."""
    with _opened(path) as (file, _):
        return file.read(length)


@contextmanager
def glance(path: str) -> Iterator[BinaryIO]:
    """색인하기 전에 파일의 한 부분만 볼 때. 내용이 클라우드에만 있으면 열지 않는다(Changed)."""
    with _opened(path) as (file, _):
        yield file


@contextmanager
def _opened(path: str) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    with open(path, "rb", opener=_shared) as file:
        now = os.fstat(file.fileno())
        if not stat.S_ISREG(now.st_mode) or not _is_at(file, path):
            raise Changed("파일이 없거나 다른 곳으로 이어 주는 연결로 바뀌었습니다")
        if rules.is_placeholder(now):
            raise Changed("내용이 클라우드에만 있습니다")       # 읽으면 내려받게 된다
        yield file, now


if os.name == "nt":
    import msvcrt
    from ctypes import wintypes

    _api = ctypes.WinDLL("kernel32", use_last_error=True)
    _api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.HANDLE]
    _api.CreateFileW.restype = wintypes.HANDLE
    _api.CloseHandle.argtypes = [wintypes.HANDLE]
    for _name, _types in (("GetFinalPathNameByHandleW", [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]),
                          ("GetLongPathNameW", [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD])):
        getattr(_api, _name).argtypes, getattr(_api, _name).restype = _types, wintypes.DWORD
    _api.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _api.GetVolumeInformationByHandleW.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]

    class _Times(ctypes.Structure):                 # FILE_BASIC_INFO
        _fields_ = [("created", ctypes.c_int64), ("read", ctypes.c_int64), ("written", ctypes.c_int64), ("changed", ctypes.c_int64),
                    ("attributes", wintypes.DWORD)]


def _changed(file: BinaryIO) -> int | None:
    """연 파일의 내용이나 속성이 마지막으로 바뀐 때(NTFS의 ChangeTime, 100나노초). 크기와 고친 시각을 되돌려 놓은 덮어쓰기도 이것은 바꾼다.
    앱이 켜져 있는 동안 두 번 본 것을 견주는 데만 쓰고 색인에는 적지 않는다: 속성이나 권한만 바뀌어도 달라진다. 이 시각을 적지 않는
    파일 시스템(FAT, exFAT)과 네트워크 드라이브에서는 None이다. 메모리에 올려 고치는 프로그램의 쓰기는 디스크에 내려갈 때 적혀 늦을 수 있다."""
    if os.name != "nt":
        return os.fstat(file.fileno()).st_ctime_ns
    handle, times, system = msvcrt.get_osfhandle(file.fileno()), _Times(), ctypes.create_unicode_buffer(32)
    remote = ctypes.create_string_buffer(256)       # FILE_REMOTE_PROTOCOL_INFO(13): 네트워크의 파일에서만 답이 온다
    if (not _api.GetVolumeInformationByHandleW(handle, None, 0, None, None, None, system, len(system)) or system.value not in ("NTFS", "ReFS")
            or _api.GetFileInformationByHandleEx(handle, 13, remote, len(remote))
            or not _api.GetFileInformationByHandleEx(handle, 0, ctypes.byref(times), ctypes.sizeof(times))):
        return None
    return times.changed or None


def _shared(path: str, flags: int) -> int:
    """읽기로 열되 다른 프로그램의 쓰기·이름 바꾸기·지우기를 막지 않는다."""
    if os.name != "nt":
        return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))
    everything = 0x1 | 0x2 | 0x4                    # FILE_SHARE_READ | WRITE | DELETE
    handle = _api.CreateFileW(scope.long_path(path), 0x80000000, everything, None, 3, 0x80, None)     # 읽기, 이미 있는 것만
    if handle == wintypes.HANDLE(-1).value:
        code = ctypes.get_last_error()
        raise OSError(None, ctypes.FormatError(code).strip(), path, code)
    try:
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY | os.O_NOINHERIT)
    except OSError:
        _api.CloseHandle(handle)
        raise


def _is_at(file: BinaryIO, path: str) -> bool:
    """연 파일이 정말 그 경로에 있는 것인가. 경로의 어디에든 링크나 정션이 끼었으면 실제 경로가 다르다."""
    real = _real_path(file)
    if real is None:             # 실제 경로를 알려 주지 않는 드라이브(일부 RAM 디스크 등): 경로에 링크가 없고 같은 파일인지 본다
        try:
            return scope.readable_file(path) and os.path.samestat(os.stat(path, follow_symlinks=False), os.fstat(file.fileno()))
        except OSError:
            return False
    same = pathkey.key(real)
    return same == pathkey.key(path) or same == pathkey.key(_spelled_out(path))


def _ask_path(call, *given) -> str | None:
    """경로를 돌려주는 Windows 함수. 짧은 버퍼면 필요한 길이를 알려 준다."""
    size = 400
    while True:
        buffer = ctypes.create_unicode_buffer(size)
        length = call(*given[:1], buffer, size, *given[1:])
        if length < size:
            return buffer.value if length else None
        size = length + 1


def _real_path(file: BinaryIO) -> str | None:
    if os.name != "nt":
        return None
    found = _ask_path(_api.GetFinalPathNameByHandleW, msvcrt.get_osfhandle(file.fileno()), 0)
    return found and _plain(found)


def _plain(path: str) -> str:
    """\\\\?\\를 뗀 보통 경로."""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


def _spelled_out(path: str) -> str:
    """같은 자리를 다르게 적은 것을 푼다: 8.3 짧은 이름(FOLDER~1), 다른 곳에 연결한 드라이브 문자(네트워크 드라이브, subst). 중간의
    링크·정션은 따라가지 않는다."""
    if os.name != "nt":
        return path
    path = _plain(_ask_path(_api.GetLongPathNameW, scope.long_path(path)) or path)
    drive, rest = os.path.splitdrive(path)
    try:
        return str(Path(os.path.realpath(drive + "\\")) / rest.lstrip("\\"))
    except OSError:
        return path
