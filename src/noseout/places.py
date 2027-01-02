"""고른 폴더와 제외한 폴더를 저장된 경로와 견준다. 지우기, 찾기, 걷기, 감시, 세기가 모두 이 판정을 쓴다.

색인과 이름 목록에는 고른 폴더가 실제로 가리키는 경로가 적힌다. Z:\\문서를 골랐어도 \\\\서버\\공유\\문서\\…로 적히므로 설정에 적힌 글자 그대로
견주면 제외한 것이 남고, 제외하지 않은 것이 숨는다. 그래서 폴더마다 세 가지를 함께 본다: 설정에 적힌 것, 지금 가리키는 곳(look), 전에
가리켰다고 그 색인에 적어 둔 곳(load, remember).

지우는 것은 사용자가 뺀 것이 확실할 때뿐이다(Range.verdict).
- 드라이브가 끊겼거나, 주소가 풀리지 않거나, 오류가 나면 적어 둔 곳으로 견준다. 그 폴더에서 저장한 것은 그대로 남는다.
- 같은 문자가 다른 곳을 가리키게 되어도 전에 저장한 것은 남는다. 그 폴더를 빼면 전의 것까지 지운다.
- 적어 둔 것도 없으면(이 버전 전에 만든 색인) 그 폴더의 것일 수 있는 파일은 지우지 않고 나중에 다시 본다."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterable
from functools import cached_property
from pathlib import Path

from . import pathkey, spelling
from .scope import key

META = "roots"                                  # 색인의 meta에 적어 두는 것: 폴더(key) → 가리킨 곳들, 마지막 것이 가장 최근
KEEP, ERASE, LATER = "keep", "erase", "later"
DRIVE_REMOTE = 4


def _plain(path) -> str:
    """색인에 적히는 꼴의 절대 경로."""
    return pathkey.plain(os.path.abspath(path))


def _is_remote(drive: str) -> bool:
    if os.name != "nt" or len(drive) != 2:
        return False
    import ctypes

    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == DRIVE_REMOTE


def look(folder) -> str | None:
    """지금 가리키는 곳. 알 수 없으면 None: 드라이브가 끊겼거나, 네트워크 드라이브인데 주소가 풀리지 않거나, 물어보다가 오류가 났다.
    끊긴 네트워크 드라이브에서는 몇 초 걸릴 수 있으므로 화면 스레드에서 부르지 않는다."""
    path = _plain(folder)
    try:
        place = pathkey.plain(Path(path).resolve())
        if key(place) != key(path):
            return place
        drive = os.path.splitdrive(path)[0]
        return place if os.path.exists(drive + "\\") and not _is_remote(drive) else None
    except (OSError, RuntimeError, ValueError):
        return None


def load(db: sqlite3.Connection) -> dict[str, list[str]]:
    """그 색인에 적어 둔 것. 없거나 읽을 수 없으면 비어 있다."""
    try:
        row = db.execute("SELECT value FROM meta WHERE key = ?", (META,)).fetchone()
        known = json.loads(row[0]) if row else {}
        return {pathkey.key(folder): [str(place) for place in ([places] if isinstance(places, str) else places)] for folder, places in known.items()}
    except (sqlite3.Error, ValueError, TypeError, AttributeError):
        return {}


def remember(db: sqlite3.Connection, known: dict[str, list[str]], whole: bool = False) -> bool:
    """적어 둔다. `whole`이면 여기 없는 폴더는 이제 고르지 않은 것이므로 없앤다. 바뀐 것이 없으면 쓰지 않는다. 커밋은 부른 쪽이."""
    from . import erase

    before = load(db)
    after = ({} if whole else before) | {folder: places for folder, places in known.items() if places}
    if after == before:
        return False
    db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (META, json.dumps(after, ensure_ascii=False, sort_keys=True)))
    if any(place not in after.get(folder, ()) for folder, places in before.items() for place in places):
        erase.mark_soon(db)                     # 뺀 폴더의 경로도 조각으로 남지 않게
    return True


def added(places: list[str], now: str | None) -> list[str]:
    return [p for p in places if now is None or key(p) != key(now)] + ([now] if now is not None else [])


def moved(path: str, folder: str, place: str) -> str | None:
    """folder가 place를 가리킬 때 path가 가리키는 곳. Z:\\문서가 \\\\서버\\공유\\문서이면 Z:\\문서\\비밀은 \\\\서버\\공유\\문서\\비밀이다.
    둘의 뒷부분이 같은 만큼 위로 올라가서 보므로 folder의 위쪽 폴더도 된다. 상관없는 경로면 None."""
    path, folder, place = _plain(path), _plain(folder).rstrip("\\/"), _plain(place).rstrip("\\/")
    while (name := os.path.basename(folder)) and pathkey.key(name) == pathkey.key(os.path.basename(place)):
        folder, place = os.path.dirname(folder).rstrip("\\/"), os.path.dirname(place).rstrip("\\/")
    if key(path) != pathkey.key(folder) and not pathkey.key(path).startswith(pathkey.key(folder) + os.sep):
        return None
    rest = path[len(folder):].rstrip("\\/")
    return place + rest if rest or place[-1:] != ":" else place + "\\"


class Within:
    """폴더들 가운데 하나의 안인가. 수십만 번 부르므로 폴더는 한 번만 정리해 둔다."""

    def __init__(self, folders: Iterable[str]):
        self.keys = {key(folder) for folder in folders}
        self.starts = tuple(k + os.sep for k in self.keys)

    def __call__(self, path_key: str) -> bool:
        return path_key in self.keys or path_key.startswith(self.starts)


class Range:
    """고른 폴더(제외한 폴더를 뺀)와 하나씩 고른 파일.

    `known`: 그 색인에 적어 둔 것(load). `ask`: 지금 가리키는 곳도 본다. 읽기만 하는 쪽(찾기, 세기)은 끊긴 드라이브를 기다리지 않게 적어 둔
    것이 없는 폴더만 본다: 쓰는 쪽이 범위가 바뀔 때마다, 그리고 색인하기 전에 적어 둔다."""

    def __init__(self, folders: Iterable = (), exclusions: Iterable = (), files: Iterable = (), known: dict[str, list[str]] | None = None,
                 ask: bool = True):
        self.folders, self.exclusions, self.files = list(folders), list(exclusions), list(files)
        self.known, self.ask = known or {}, ask

    # 폴더마다

    @cached_property
    def now(self) -> dict[str, str | None]:
        """고른 폴더(key) → 지금 가리키는 곳. 알 수 없으면 None."""
        return {key(f): self._look(f) for f in self.folders}

    def _look(self, folder) -> str | None:
        return look(folder) if self.ask or not self.known.get(key(folder)) else None

    @cached_property
    def places(self) -> dict[str, list[str]]:
        """고른 폴더(key) → 가리켰다고 아는 곳들. 마지막 것이 가장 최근. 아는 것이 없으면 빈 목록."""
        return {k: added(self.known.get(k, []), now) for k, now in self.now.items()}

    def place(self, folder) -> str:
        """그 폴더의 것이 적히는 곳. 아는 것이 없으면 고른 그대로다."""
        return (self.places.get(key(folder)) or [_plain(folder)])[-1]

    def lost(self, folder) -> bool:
        """전에는 다른 곳을 가리켰는데 지금은 알 수 없다: 걷거나 읽지 않는다. 고른 글자 그대로 읽으면 같은 파일이 다른 경로로 한 번 더 들어간다."""
        k = key(folder)
        return self.now.get(k) is None and any(key(p) != k for p in self.places.get(k, []))

    def stored(self, path) -> str:
        """감시 같은 데서 고른 폴더의 꼴로 온 경로를, 저장된 꼴로."""
        k = key(path)
        for folder in self.folders:
            if k == key(folder) or k.startswith(key(folder) + os.sep):
                return moved(path, folder, self.place(folder)) or _plain(path)
        return _plain(path)

    # 제외한 폴더

    @cached_property
    def _excluded(self) -> tuple[list[str], list[str], dict[str, list[str]], bool]:
        """(지울 만큼 확실한 곳들, 가릴 곳들, 적어 둘 것, 어디인지 모르는 것이 있는가).
        고른 폴더의 안이면 그 폴더가 가리키는 곳에서 헤아린다. 그러면 끊겨 있어도, 폴더가 이미 없어졌어도 알 수 있다."""
        sure, hidden, memory, unknown = [], [], {}, False
        for excluded in self.exclusions:
            k, found = key(excluded), False
            sure.append(_plain(excluded))
            for folder in self.folders:
                places = [place for p in self.places[key(folder)] if (place := moved(excluded, folder, p))]
                if places:
                    found = True
                    sure.append(places[-1])
                    hidden += places
            if not found:
                own = added(self.known.get(k, []), self._look(excluded))
                unknown = unknown or not own
                memory[k] = own
                sure += own[-1:]
                hidden += own
        return sure, sure + hidden, memory, unknown

    @property
    def excluded_surely(self) -> list[str]:
        """제외한 폴더의 지금 꼴들. 여기 든 것은 지운다. 대소문자만 다른 두 폴더를 모두 제외했을 수 있어 표기가 다르면 모두 준다."""
        return list(dict.fromkeys(self._excluded[0]))

    @property
    def excluded_forms(self) -> list[str]:
        """제외한 폴더의 모든 꼴. 여기 든 것은 보이지도 않고 읽지도 않는다."""
        return list({key(p): p for p in self._excluded[1]}.values())

    @property
    def folder_forms(self) -> list[str]:
        """고른 폴더의 모든 꼴."""
        return list({key(p): p for f in self.folders for p in self.forms(f)}.values())

    def forms(self, folder) -> list[str]:
        return [_plain(folder), *self.places.get(key(folder), [])]

    @property
    def unsure(self) -> bool:
        """어디를 가리키는지 모르는 폴더가 있다: 나중에 다시 본다."""
        return any(not places for places in self.places.values()) or self._excluded[3]

    def memory(self, left: bool = True) -> dict[str, list[str]]:
        """색인에 적어 둘 것(remember). 고른 폴더 안에서 따로 고른 파일도 적는다: 그 파일을 빼면 바깥 폴더의 규칙으로 다시 보아야 한다.
        `left`: 대소문자만 다른 두 파일 가운데 하나를 뺐으면 그것도 계속 적어 둔다. 지운 뒤에는 적지 않는다."""
        files: dict[str, list[str]] = {}
        for file in map(_plain, self.files):
            if self._bounds[0](k := key(file)):
                files.setdefault(k, self._unpicked(k) if left else []).append(file)
        return {**self._excluded[2], **files, **self.places}

    def _unpicked(self, k: str) -> list[str]:
        """전에 골랐다가 뺀 파일 가운데, 지금 고른 것과 이름의 대소문자만 다른 것."""
        return [p for p in self.known.get(k, []) if key(p) == k and not self.picked(p)]

    def left_inside(self) -> list[str]:
        """전에 골랐다가 뺐지만 지금 고른 폴더의 안에 있는 것. 그것을 고른 덕에 저장한 것은 바깥 폴더를 걸을 때는 보이지 않을 수 있다(건너뛰는 폴더의
        안이면 그렇다). 적어 둔 것과 견주므로 뺀 뒤에 앱이 꺼졌어도 안다."""
        now = {key(f) for f in self.folders} | self._picked
        gone = [known[-1] for path, known in self.known.items() if path not in now and known]
        return [path for path in gone + [p for k in self._picked for p in self._unpicked(k)] if self._bounds[0](key(path))]

    # 판정

    @cached_property
    def _picked(self) -> set[str]:
        return {key(f) for f in self.files}

    def picked(self, path: str) -> bool:
        """하나씩 고른 파일인가."""
        return key(path) in self._picked and any(self._another(path, f) is not True for f in map(_plain, self.files) if key(f) == key(path))

    @cached_property
    def _disk(self) -> spelling.Spelling:
        return spelling.Spelling()

    def _another(self, path: str, folder: str) -> bool | None:
        """고른 것을 볼 때: 키로는 folder이거나 그 안인 path가 실은 대소문자만 다른, 따로 있는 폴더나 파일의 것인가(대소문자를 구별하게 해 둔
        폴더). 지금 알 수 없으면 None. 여기서 True면 고른 것이 아니어서 지우므로, 둘 다 있는 것을 보았을 때만 True다. 표기가 그대로면 디스크를
        보지 않는다."""
        there = path[:len(folder)]
        if there == folder:
            return False
        apart = self._disk.apart(there, folder)
        if apart is None and not os.path.lexists(there) and os.path.exists(os.path.splitdrive(there)[0] + "\\"):
            return False                        # 드라이브는 있는데 그 표기의 것은 없다: 지킬 다른 폴더가 없다
        return apart

    def _not_excluded(self, path: str, folder: str) -> bool | None:
        """뺀 것을 볼 때: 키로는 제외한 folder이거나 그 안인 path가 실은 대소문자만 다른 폴더의 것인가. 지금 알 수 없으면 None. 여기서 False면
        지우므로, 적힌 표기의 것이 지금 디스크에 있으면 제외한 쪽이 없어도 True다(spelling.Spelling.another)."""
        there = path[:len(folder)]
        if there == folder:
            return False
        other = self._disk.another(there, folder)
        return None if other is False and not self._standing(path) else other

    def _standing(self, path: str) -> bool:
        """path가 든 고른 폴더가 지금 있는가. 그 폴더째 보이지 않으면(드라이브가 끊겼거나 통째로 옮겼다) 안의 것이 없어졌는지 알 수 없다. 고른
        폴더의 것이 아니면 기다릴 것이 없다."""
        k = key(path) + os.sep
        chosen = [form for form in self.folder_forms if k.startswith(key(form) + os.sep)]
        return not chosen or any(map(os.path.isdir, chosen))

    def _holds(self, path: str, folders: list[str], ask) -> list[bool | None]:
        """키로 path가 든 folders마다, 대소문자만 다른 다른 폴더의 것인가. `ask`: _another | _not_excluded."""
        k = key(path) + os.sep
        return [ask(path, folder.rstrip("\\")) for folder in folders if k.startswith(key(folder) + os.sep)]

    @cached_property
    def _bounds(self) -> tuple[Within, Within, Within]:
        return Within(self.folder_forms), Within(self.excluded_forms), Within(self.excluded_surely)

    def allows(self, path: str) -> bool:
        """찾기에 보이고, 읽어도 되는가. `path`: 저장된 절대 경로(고른 폴더의 꼴이어도 된다)."""
        k, (inside, hidden, _) = key(path), self._bounds
        return inside(k) and not hidden(k) or k in self._picked and self.picked(path)

    def may_hold(self, path: str) -> bool:
        """어디를 가리키는지 모르는 폴더의 것일 수 있는가. 어디를 가리키든 폴더의 이름은 경로에 들어 있다."""
        k = key(path) + os.sep
        return any(f"{os.sep}{name}{os.sep}" in k if (name := os.path.basename(f)) else True for f, places in self.places.items() if not places)

    def verdict(self, path: str) -> str:
        """저장된 것을 어떻게 할까: KEEP | ERASE(사용자가 뺀 것이 확실하다) | LATER(지금은 알 수 없다). 내용과 이름 모두, 지우는 것은 ERASE일
        때뿐이다."""
        k, (inside, hidden, surely) = key(path), self._bounds
        if k in self._picked and self.picked(path):
            return KEEP
        # 대소문자만 다른 두 폴더가 따로 있으면 고르기와 제외는 둘을 하나로 본다. 지우는 것만은 사용자가 뺀 바로 그 폴더의 것이어야 한다:
        # 제외한 것과 표기만 다른 폴더의 것은 함께 가려질 뿐 남고, 고른 것과 표기만 다른 폴더의 것은 고른 것이 아니다
        if surely(k) and False in self._holds(path, self.excluded_surely, self._not_excluded):
            return ERASE
        if hidden(k) and not all(self._holds(path, self.excluded_forms, self._not_excluded)):
            return LATER
        if inside(k) and not all(self._holds(path, self.folder_forms, self._another)):
            return KEEP
        return LATER if self.may_hold(path) else ERASE
