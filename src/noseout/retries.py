"""끝까지 읽지 못한 파일을 언제 다시 읽을지와, 작업 하나에서 엔진을 몇 번까지 띄울지. 규칙은 모두 여기 있다 (표: docs/architecture.md 2.4.5).

끊긴 것이 그 파일 탓인지 엔진 탓인지는 한 번으로 알 수 없다. 가르려 하지 않고 다음만 지킨다.
- 끝까지 읽지 못한 파일은 이번 작업에서 읽거나, 다음에 읽을 때가 정해져 있다. 그것을 정하는 것은 place() 하나이고, 읽을 목록과 화면에 보이는
  '남은 파일'이 모두 여기서 나온다. 모르는 표시가 있으면 지금 맨 끝에 읽는다.
- 사용자가 시킨 작업('색인 시작', '내용 분석')은 끊긴 파일을 모두 다시 읽는다. 자동 갱신은 맨 끝에서도 끊긴 파일을 하루에 한 번만 읽는다.
  앱을 CRASHES번 죽인 파일은 누가 시켜도 한 달에 한 번이다: '색인 시작'을 누를 때마다 앱이 꺼지면 안 된다.
- 한 작업에서 한 파일은 두 번까지 읽는다: 제 차례에 한 번, 끊겼으면 나머지를 모두 읽은 뒤 맨 끝에서 한 번 더. 맨 끝 차례는 폴더나 색인이 여럿이어도
  작업에 하나이고, 오래 기다린 것부터 읽는다(Place.waited). 읽어 보면 줄의 맨 뒤로 가므로, 끊는 파일이 몇 개든 작업을 되풀이하면 차례가 온다.
- 읽다가 앱이 죽었던 파일은 다른 파일을 모두 읽은 뒤에 읽는다: 먼저 읽어 앱이 또 죽으면 나머지를 못 읽는다. 다만 하나만 더 끊기면 맨 끝 차례가 끝날
  때는 이 파일도 오래 기다린 순서로 고른다. 그러지 않으면 늘 끊기는 파일 몇 개 뒤에서 영영 기다린다(Job.in_turn).
- 엔진을 띄우는 것은 파일과 폴더가 몇 개든 작업 하나에 LAUNCHES번까지다. 세는 곳은 실제로 띄우는 Job.launch 하나다.
- 같은 종류의 파일 ENGINE_DOUBT개가 이어서 끊기면 거기서 멈춘다. '이어서'는 파일 하나를 끝까지 읽어야 끊긴다(긴 파일의 앞부분으로는 아니다).

files.info에 적는 것 (파일이 바뀌거나 끝까지 읽히면 모두 없어진다)
- cut: 마지막으로 끊긴 시각      - tries: 맨 끝에서도 끊긴 횟수      - crashes: 읽다가 앱이 죽은 횟수"""

from __future__ import annotations

import json
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Iterator

import requests

from .engine import BadAnswer, InputRejected
from .store import IndexStore

ENGINE_DOUBT = 5
LAUNCHES = 10
DOUBT_REST = 24 * 3600.0
CRASHES = 2
CRASH_REST = 30 * DOUBT_REST
ENGINE_STOPPED = "the engine stopped while reading this file, twice"
ENGINE_SILENT = "the engine did not answer in time, twice"
ENGINE_WRONG = "the engine did not give a usable answer for this file, twice"
ENGINE_REFUSED = "engine rejected this input"
APP_CLOSED = "the app closed while reading this file"
MARKS = ("cut", "tries", "crashes", "lost", "suspect")       # lost, suspect: 이전 버전이 적던 것
FIRST, LONG, LAST = "first", "long", "last"


class EngineUnstable(RuntimeError):
    """엔진이 파일과 무관하게 되풀이해서 멈춘다. 남은 파일은 실패로 적지 않았다."""


class EnoughLaunches(EngineUnstable):
    """이 작업에서는 엔진을 더 띄우지 않는다."""


@dataclass(frozen=True)
class Place:
    """끝까지 읽지 못한 파일을 언제 읽는가."""
    turn: str                     # FIRST: 처음 읽거나 바뀐 파일 | LONG: 긴 파일의 나머지 | LAST: 끊긴 적이 있어 맨 끝에
    until: float = 0.0            # 이때까지 쉰다. 0이면 지금 읽는다
    crashes: int = 0
    tries: int = 0
    at: float = 0.0               # 마지막으로 읽어 본 시각. 0이면 모른다

    @property
    def waited(self) -> tuple:
        """오래 기다린 순서: 맨 끝 차례를 아직 가진 적이 없는 것, 그다음은 마지막으로 읽어 본 지 오래된 것. 그것도 같으면 덜 끊긴 것."""
        ends = self.tries + self.crashes
        return ends > 0, self.at, ends, self.crashes


@dataclass(frozen=True)
class Left:
    """작업이 끝났는데 다 읽지 못한 파일."""
    path: str
    until: float                  # '색인 시작'을 눌러도 이때까지는 읽지 않는다. 0이면 누르면 바로 읽는다


@dataclass
class Case:
    """맨 끝에서도 끊겼고 새 엔진은 멀쩡하지만, 아직 누구 탓인지 정하지 않은 파일."""
    part: str
    blame: Callable[[], None]


@dataclass
class Job:
    """사용자가 보는 작업 하나: '색인 시작' 한 번, '내용 분석' 한 번, 자동 갱신 한 번. 폴더와 색인이 몇 개든 함께 쓴다."""
    asked: bool = True                                           # 사용자가 시켰다 (자동 갱신이 아니다)
    launches: int = 0
    gave_up: bool = False                                        # 엔진이 되풀이해서 멈춰 맨 끝 차례를 그만뒀다
    parts: list = field(default_factory=list)                    # 맞춘 것마다 (색인기, 그때 찾은 경로들, 결과)
    cases: list[Case] = field(default_factory=list)
    _works: set[str] = field(default_factory=set)                # 이 작업에서 파일 하나를 끝까지 읽어 낸 종류
    _row: dict[str, dict[str, bool]] = field(default_factory=dict)   # 종류 → 마지막으로 그 종류를 끝까지 읽은 뒤로 이어서 끊긴 {파일: 전부터 파일 탓인가}

    def launch(self, make: Callable[[], object]) -> object:
        """엔진을 띄우는 길은 여기뿐이다."""
        if self.launches >= LAUNCHES:
            raise EnoughLaunches(f"the engine was launched {LAUNCHES} times; the files left are still waiting")
        self.launches += 1
        return make()

    def finished(self, parts: set[str]) -> None:
        """파일 하나를 끝까지 읽어 냈다. `parts`: 그 파일로 엔진에 보낸 종류."""
        self._works |= parts
        for part in parts:
            self._row.pop(part, None)

    def cut(self, part: str, path: str, blamed: bool) -> None:
        """`blamed`: 이 작업 전에 이미 파일 탓으로 적은 파일이다."""
        self._row.setdefault(part, {}).setdefault(path, blamed)

    def doubtful(self) -> bool:
        return any(len(files) >= ENGINE_DOUBT for files in self._row.values())

    def in_turn(self, files: list[tuple[Place, tuple]]) -> Iterator[tuple]:
        """맨 끝 차례에 읽을 파일을 하나씩 준다. 줄 때마다 그때까지의 결과를 보고 고른다."""
        careful = deque(sorted(files, key=lambda file: (file[0].crashes, file[0].waited, file[1])))
        longest = deque(sorted(files, key=lambda file: (file[0].waited, file[1])))
        given = set()
        while len(given) < len(files):
            one_more = self.launches >= LAUNCHES - 1 or any(len(row) >= ENGINE_DOUBT - 1 for row in self._row.values())      # 더 끊기면 끝이다
            file = (longest if one_more else careful).popleft()[1]
            if file not in given:
                given.add(file)
                yield file

    def judge(self) -> None:
        """맨 끝 차례가 끝났다. 이 작업에서 그 종류를 하나도 읽어 내지 못한 채 멀쩡할 수도 있는 파일 ENGINE_DOUBT개가 끊겼으면 엔진 탓일 수 있으므로
        대기로 둔다. 아니면 파일 탓으로 보고 실패로 적는다. 어느 쪽이든 다시 읽는 때는 같다: 사용자에게 보이는 이름만 다르다."""
        for case in self.cases:
            if case.part in self._works or sum(not blamed for blamed in self._row.get(case.part, {}).values()) < ENGINE_DOUBT:
                case.blame()
        self.cases.clear()


def reason(error: Exception) -> str:
    if isinstance(error, InputRejected):
        return str(error)
    if isinstance(error, requests.HTTPError):
        return f"{ENGINE_REFUSED} (HTTP {getattr(error.response, 'status_code', '?')})"
    return ENGINE_SILENT if isinstance(error, requests.Timeout) else ENGINE_WRONG if isinstance(error, BadAnswer) else ENGINE_STOPPED


def without_marks(info: dict) -> dict:
    return {key: value for key, value in info.items() if key not in MARKS}


def _number(value) -> float:
    """적혀 있는 횟수나 시각. 숫자로 쓸 수 없는 것은 0."""
    return value if isinstance(value, (int, float)) and 0 <= value < 1e12 else 0


def place(state: str, detail: str | None, info: dict, indexed_at: float | None, asked: bool, now: float) -> Place | None:
    """files의 한 줄이 언제 읽힐 것인가. None이면 끝난 파일이다: 다 읽었거나, 파일 자체를 읽을 수 없어 바뀔 때까지 다시 읽지 않는다.
    그 둘이 아니면 반드시 차례가 있다. 어떤 버전이 어떤 표시를 남겼든 같다."""
    detail = detail or ""
    app = APP_CLOSED in detail or info.get("suspect") == "app"
    cut = app or any(mark in info for mark in MARKS) or any(
        text in detail for text in (ENGINE_STOPPED, ENGINE_SILENT, ENGINE_WRONG, ENGINE_REFUSED))
    if state in ("done", "skipped", "failed") and (not cut or state == "done" and not detail):
        return None
    if not cut:
        return Place(LONG if state == "partial" else FIRST)
    crashes, tries = int(_number(info.get("crashes", app))), int(_number(info.get("tries")))
    at = _number(info.get("cut")) or _number(indexed_at)
    if at > now:                  # 시계가 뒤로 간 PC: 언제였는지 모른다
        at = 0.0
    rest = CRASH_REST if crashes >= CRASHES else DOUBT_REST if tries and not asked else 0.0
    return Place(LAST, at + rest if now - at < rest else 0.0, crashes, tries, at)


def waiting(store: IndexStore, asked: bool) -> list[tuple[Place, tuple]]:
    """끝까지 읽지 못한 모든 파일과 그 차례. 파일은 (id, 경로, 종류, 크기, mtime)."""
    now, out = time.time(), []
    for *file, state, detail, at, info in store.db.execute(
            """SELECT id, path, kind, size, mtime, state, detail, indexed_at, info FROM files
               WHERE state != 'done' OR detail IS NOT NULL"""):
        found = place(state, detail, json.loads(info) if info else {}, at, asked, now)
        if found:
            out.append((found, tuple(file)))
    return out


def left(store: IndexStore, allows: Callable[[str], bool]) -> list[Left]:
    """지금 고른 범위(`allows`)에서 다 읽지 못하고 남은 파일. 화면의 어디에 나오든 남은 파일의 수는 모두 여기서 나온다(작업의 결과, 색인 현황)."""
    return [Left(file[1], place.until) for place, file in waiting(store, asked=True) if allows(file[1])]


def now_at(store: IndexStore, file_id: int) -> Place | None:
    state, detail, at = store.db.execute("SELECT state, detail, indexed_at FROM files WHERE id = ?", (file_id,)).fetchone()
    return place(state, detail, store.info(file_id), at, True, time.time())


def mark(store: IndexStore, file_id: int, tries: int = 0, crashes: int = 0) -> int:
    """읽다가 끊겼다. 바로 적어 둔다: 여기서 작업이 멈추더라도 다음에는 이 파일을 맨 끝에 읽는다. 앱이 죽은 횟수를 준다."""
    before = now_at(store, file_id) or Place(FIRST)
    counted = {"tries": before.tries + tries, "crashes": before.crashes + crashes}
    info = {**without_marks(store.info(file_id)), "cut": time.time(), **{key: count for key, count in counted.items() if count}}
    info.pop("rereads", None)           # 파일 탓으로 센 것(Indexer._once_more). 이제 끊긴 파일의 차례를 따른다
    store.db.execute("UPDATE files SET info = ? WHERE id = ?", (json.dumps(info, ensure_ascii=False), file_id))
    store.commit()
    return counted["crashes"]
