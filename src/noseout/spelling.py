"""표기만 다른 두 경로가 정말 같은 파일인지 디스크를 보고 판단한다. 파일을 열지 않고 이름과 번호만 본다.

Windows는 보통 대소문자를 가리지 않지만, 폴더마다 구별하게 할 수 있다(WSL과 개발 도구가 그렇게 한다). 그런 폴더에서는 École.txt와
école.txt가 서로 다른 파일로 함께 있다. 글만 보고는 이름을 바꾼 한 파일과 가를 수 없으므로(pathkey.py), 키가 같은데 표기가 다른 두
경로를 하나로 보기 전에 여기에 묻는다. 이런 일은 드물어 보통은 한 번도 부르지 않는다."""

from __future__ import annotations

import os

from . import pathkey, scope


class Spelling:
    """한 번 맞추는 동안 쓴다: 폴더마다의 답을 기억한다(폴더 이름이 바뀌면 그 아래 파일이 모두 묻는다)."""

    def __init__(self):
        self._folders: dict[tuple[str, str], bool | None] = {}
        self._names: dict[str, set[str]] = {}

    def apart(self, one: str, other: str) -> bool | None:
        """키가 같은 두 경로가 다른 파일인가. 둘 다 따로 있으면 True, 하나가 없거나 같은 것이면 False, 지금은 알 수 없으면 None."""
        if one == other:
            return False
        (above, name), (there, called) = os.path.split(one), os.path.split(other)
        if above == one or there == other:             # 드라이브 문자와 네트워크 주소는 늘 대소문자를 가리지 않는다
            return False
        if above != there:
            asked = above, there
            if asked not in self._folders:
                self._folders[asked] = self.apart(above, there)
            if self._folders[asked] is not False:
                return self._folders[asked]
            if name == called:                         # 같은 폴더이거나, 한쪽 폴더가 없다
                return False
        try:
            here, now = self._look(one), self._look(other)
        except OSError:
            return None
        if here is None and now is None:
            return None                                # 드라이브가 빠졌거나 그 사이 지워졌다
        if here is None or now is None:
            return False
        return self._two(one, other, here, now)

    def another(self, stored: str, left_out: str) -> bool | None:
        """지우기 전에 묻는다: `stored`로 적힌 것이, 키가 같은 `left_out`(사용자가 뺀 것)과 다른 것인가. 지금은 알 수 없으면 None.
        한쪽만 있을 때가 apart와 다르다. 대소문자를 가리지 않는 폴더라면 어느 표기로 물어도 찾아지므로 한쪽만 없을 수 없다: `stored`가 있는데
        `left_out`이 없으면 그것은 뺀 것이 아니다. `stored`가 없으면 지킬 것이 없어 False다."""
        if stored == left_out:
            return False
        (above, name), (there, called) = os.path.split(stored), os.path.split(left_out)
        if above == stored or there == left_out:
            return False
        if above != there:
            parents = self.another(above, there)
            if parents is not False or name == called:
                return parents
        try:
            if (here := self._look(stored)) is None:
                return False
            if (now := self._look(left_out)) is None:
                return True if self._look(stored) is not None else None        # 묻는 사이에 둘 다 없어졌다: 이름이 바뀌는 중일 수 있다
        except OSError:
            return None
        return self._two(stored, left_out, here, now)

    def _two(self, one: str, other: str, here: os.stat_result, now: os.stat_result) -> bool | None:
        """둘 다 있을 때 다른 것인가."""
        if here.st_ino and now.st_ino and (here.st_ino, here.st_dev) != (now.st_ino, now.st_dev):
            return True
        if here.st_ino and here.st_nlink <= 1:
            return False
        # 번호가 없는 드라이브이거나, 이름이 여럿인 파일(하드 링크)이다: 폴더의 목록에 두 이름이 따로 있는지 본다
        try:
            return {os.path.basename(one), os.path.basename(other)} <= self._listed(os.path.dirname(other))
        except OSError:
            return None

    def goes_with(self, other: str, path: str) -> bool | None:
        """`path`가 없어졌거나 목록에서 빠질 때, 표기만 다르게 적힌 `other`도 그것인가. `path`는 없는데 `other`는 있으면 다른 파일이다. 지금은 알 수
        없으면 None: 그것으로 치지 않는다."""
        if other == path:
            return True
        try:
            if self._look(other) is None:
                return True
            if self._look(path) is None:
                return False
            apart = self.apart(other, path)
            return None if apart is None else not apart
        except OSError:
            return None

    def gone(self, path: str) -> bool:
        """정말 없는가. 볼 수 없는 것은 없는 것이 아니다."""
        try:
            return self._look(path) is None
        except OSError:
            return False

    @staticmethod
    def _look(path: str) -> os.stat_result | None:
        try:
            return os.lstat(scope.long_path(path))
        except (FileNotFoundError, NotADirectoryError):
            return None

    def _listed(self, folder: str) -> set[str]:
        if folder not in self._names:
            self._names[folder] = set(os.listdir(scope.long_path(folder)))
        return self._names[folder]


def real(path: str) -> str:
    """그 경로의 지금 표기. 폴더 이름의 대소문자가 바뀐 뒤에도 감시와 변경 기록은 전의 표기로 알려 오고, 사용자는 아무렇게나 적을 수 있다."""
    try:
        there = pathkey.plain(os.path.realpath(scope.long_path(path)))
    except OSError:
        return path
    return there if pathkey.key(there) == pathkey.key(path) else path          # subst 드라이브처럼 다른 주소로 풀리면 그대로 둔다


def living(paths: list[str]) -> str:
    """표기만 다른, 같은 파일인 경로들 가운데 지금 있는 것의 지금 표기. 대소문자를 구별하는 폴더에서는 하나만 남고 나머지는 지워졌을 수 있다."""
    return real(next((path for path in paths if os.path.lexists(scope.long_path(path))), paths[-1]))


def groups(paths: list[str], spelling: Spelling) -> list[list[str]]:
    """키가 같은 경로들을 같은 파일끼리 묶는다. 알 수 없는 것은 묶지 않는다."""
    out: list[list[str]] = []
    for path in paths:
        into = next((group for group in out if all(spelling.apart(other, path) is False for other in group)), None)
        out.append([path]) if into is None else into.append(path)
    return out


def own(path: str, place: str, spelling: Spelling) -> bool | None:
    """`place`(폴더나 파일)를 다 살폈을 때 `path`도 살핀 것인가. 키로는 `place`이거나 그 아래인 경로만 준다. 대소문자를 구별하는 폴더에서는 표기만
    다른, 살피지 않은 다른 폴더의 것일 수 있다. 지금은 알 수 없으면 None."""
    place = place.rstrip("\\")
    return spelling.goes_with(path[:len(place)], place)
