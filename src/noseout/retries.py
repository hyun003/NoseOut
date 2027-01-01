"""읽다가 엔진이나 앱이 끊긴 파일을 언제 다시 읽을지. 규칙은 모두 여기 있고, 어떻게 끊겼는지는 가리지 않는다 (표: docs/architecture.md 2.4.5).

끊긴 것이 그 파일 탓인지 엔진 탓인지는 한 번으로 알 수 없다. 그래서 다음만 지킨다.
- 한 색인에서 한 파일은 두 번까지 읽는다: 제 차례에 한 번, 끊겼으면 나머지를 모두 읽은 뒤 맨 끝에서 한 번 더.
- 실패로 적고 횟수를 세는 것은 맨 끝에서 또 끊겼고, 새로 띄운 엔진이 평범한 입력은 처리할 때뿐이다. 한 색인에 한 번만 오른다.
- 같은 종류의 파일 ENGINE_DOUBT개가 이어서 끊기면 엔진을 의심해 색인을 멈춘다. '이어서'는 파일 하나를 끝까지 읽어야 끊긴다. 긴 파일의
  앞부분이 읽힌 것으로는 잊지 않는다. 한 종류에서 그만큼이 쌓였고 그 뒤로 하나도 읽히지 않았으면 실패로 적지 않는다.
- 엔진을 다시 띄우는 것은 파일이 몇 개든 작업 하나에 RELAUNCHES번까지다.
- 센 횟수가 DOUBT_TRIES가 되면 하루에 한 번만 다시 읽는다. 앱이 통째로 죽은 파일은 CRASHES번이면 한 달에 한 번이다. 영영 그만두지는 않는다.

files.info에 적는 것 (파일이 바뀌거나 끝까지 읽히면 모두 없어진다)
- cut: 마지막으로 끊긴 시각. 있으면 그 파일은 맨 끝에 읽는다      - tries: 맨 끝에서도 끊긴 횟수      - crashes: 읽다가 앱이 죽은 횟수
- lost: 끊긴 입력의 종류. 엔진 탓일 수 있다는 뜻이다. 같은 종류의 파일이 하나라도 끝까지 읽히면 lost와 그때까지의 tries를 지운다:
  엔진이 돌아왔으니 처음부터 다시 본다"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import requests

from . import extractors
from .engine import InputRejected
from .store import IndexStore

ENGINE_DOUBT = 5
DOUBT_TRIES = 3
DOUBT_REST = 24 * 3600.0
RELAUNCHES = 10
CRASHES = 2
CRASH_REST = 30 * DOUBT_REST
ENGINE_STOPPED = "the engine stopped while reading this file, twice"
ENGINE_SILENT = "the engine did not answer in time, twice"
ENGINE_REFUSED = "engine rejected this input"
APP_CLOSED = "the app closed while reading this file"
MARKS = ("cut", "lost", "tries", "crashes", "suspect")       # suspect: 이전 버전이 적던 것
_UNMARKED = "coalesce(" + ", ".join(f"json_extract(info, '$.{mark}')" for mark in ("cut", "tries", "crashes")) + ") IS NULL"


@dataclass
class Job:
    """색인 작업 하나. 일반 색인·코드 색인·고른 파일을 차례로 맞춰도 다시 띄운 횟수는 함께 센다."""
    relaunches: int = 0


def reason(error: Exception) -> str:
    if isinstance(error, InputRejected):
        return str(error)
    if isinstance(error, requests.HTTPError):
        return f"{ENGINE_REFUSED} (HTTP {getattr(error.response, 'status_code', '?')})"
    return ENGINE_SILENT if isinstance(error, requests.Timeout) else ENGINE_STOPPED


def without_marks(info: dict) -> dict:
    return {key: value for key, value in info.items() if key not in MARKS}


def _past(info: dict, detail: str | None) -> tuple[int, int]:
    """(crashes, tries). 횟수를 적지 않던 이전 버전이 실패로 적은 파일은 한 번 더 읽어 보게 센다."""
    detail = detail or ""
    crashes = info.get("crashes", detail.endswith(APP_CLOSED) or info.get("suspect") == "app")
    blamed = any(text in detail for text in (ENGINE_STOPPED, ENGINE_SILENT, ENGINE_REFUSED))
    return int(crashes), int(info.get("tries", DOUBT_TRIES - 1 if blamed else 0))


class Retries:
    """색인 파일 하나의 규칙. 색인을 시작할 때마다 begin을 부른다."""

    def __init__(self, store: IndexStore, job: Job | None = None):
        self.store, self._shared = store, job
        self.begin()

    def begin(self) -> None:
        self.job = self._shared or Job()
        self._row: dict[str, set[int]] = {}           # 종류 → 마지막으로 그 종류의 파일을 끝까지 읽은 뒤로 이어서 끊긴 파일들
        self._lost: dict[int, str] = dict(self.store.db.execute(
            """SELECT id, json_extract(info, '$.lost') FROM files
               WHERE state IN ('pending', 'partial') AND json_extract(info, '$.lost') IS NOT NULL"""))
        self._turned: set[int] = set()                # 이번 색인에서 맨 끝 차례까지 지난 파일
        self._spent = False                           # 다시 띄울 횟수를 다 썼다
        self.recovered = False                        # 전에 파일 탓으로 센 파일이 이번에 읽혔다: 엔진 탓이었다

    # 무슨 일이 생겼을 때

    def cut(self, file_id: int, part: str, last: bool) -> bool:
        """이 파일을 읽다가 끊겼다. 바로 적어 둔다: 여기서 색인이 멈추더라도 다음에는 이 파일을 맨 끝에 읽는다.
        맨 끝 차례였고 엔진 탓으로 보여 실패로 적지 않을 것이면 True."""
        self._row.setdefault(part, set()).add(file_id)
        info = {**self.store.info(file_id), "cut": time.time()}
        if "lost" in info or not info.get("tries"):
            info["lost"] = self._lost[file_id] = part
        doubted = last and list(self._lost.values()).count(part) >= ENGINE_DOUBT
        if doubted:
            info["tries"] = int(info.get("tries", 0)) + 1
        self._write(file_id, info)
        return doubted

    def in_a_row(self, part: str) -> bool:
        """같은 종류의 파일이 이어서 끊겼다."""
        return len(self._row.get(part, ())) >= ENGINE_DOUBT

    def may_relaunch(self) -> bool:
        self._spent = self.job.relaunches >= RELAUNCHES
        self.job.relaunches += not self._spent
        return not self._spent

    def blame(self, file_id: int) -> int:
        """맨 끝에서도 끊겼고 엔진은 멀쩡하다: 파일 탓으로 한 번 센다. 센 횟수를 준다."""
        self._lost.pop(file_id, None)
        return _past(self.store.info(file_id), None)[1] + 1

    def crashed(self, file_id: int) -> int:
        """앞 실행이 이 파일을 읽다가 통째로 죽었다. 죽은 횟수를 준다. CRASHES보다 적으면 맨 끝에 한 번 더 읽는다."""
        info = self.store.info(file_id)
        crashes = _past(info, None)[0] + 1
        if crashes < CRASHES:
            self._write(file_id, {**info, "cut": time.time(), "crashes": crashes})
        return crashes

    def finished(self, parts: set[str], before: dict) -> None:
        """파일 하나를 끝까지 읽어 냈다. `parts`: 그 파일로 엔진에 보낸 종류, `before`: 읽기 전의 info. 커밋은 부른 쪽이 한다."""
        self.recovered = self.recovered or bool(before.get("tries"))
        for part in parts:
            self._row.pop(part, None)
        for file_id in [f for f, part in self._lost.items() if part in parts]:
            del self._lost[file_id]
            self.store.db.execute("UPDATE files SET info = json_remove(info, '$.lost', '$.tries') WHERE id = ? AND state != 'done'", (file_id,))

    # 무엇을 읽을지

    def first_turn(self) -> list[tuple]:
        """처음 읽거나 바뀌어 다시 읽을 파일 (id, 경로, 종류, 크기, mtime)."""
        return self.store.db.execute(f"SELECT id, path, kind, size, mtime FROM files WHERE state = 'pending' AND {_UNMARKED}").fetchall()

    def long_files(self) -> list[tuple]:
        """첫 단계만 읽은 긴 파일 (id, 경로, 종류)."""
        return [row for row in self.store.partial() if not set(MARKS) & set(self.store.info(row[0]))]

    def last_turn(self, resting: bool = False) -> list[tuple]:
        """맨 끝에 읽을 파일. 덜 끊긴 것, 오래전에 끊긴 것부터: 한 파일이 몇 번을 끊든 다른 파일을 계속 막지 못한다.
        `resting`: 평소에는 쉬는 파일(DOUBT_TRIES번 센 것). 전에 센 파일이 이번에 읽혔으면 이것들도 엔진 탓이었을 수 있어 바로 읽어 본다."""
        now, out = time.time(), []
        for file_id, path, kind, size, mtime, state, detail, at, info in self.store.db.execute(
                """SELECT id, path, kind, size, mtime, state, detail, indexed_at, info FROM files
                   WHERE state IN ('pending', 'partial') AND info IS NOT NULL OR state = 'failed'
                      OR state = 'done' AND detail IS NOT NULL"""):
            info = json.loads(info) if info else {}
            waiting = state in ("pending", "partial")
            crashes, tries = _past(info, None if waiting else detail)
            if file_id in self._turned or not (crashes or tries or waiting and "cut" in info):
                continue
            at = info.get("cut", 0) if waiting else at or 0
            rest = CRASH_REST if crashes >= CRASHES else DOUBT_REST if tries >= DOUBT_TRIES else 0.0
            rests = 0 <= now - at < rest
            if rests == resting and not (resting and crashes):
                out.append((crashes, tries, at, path, (file_id, path, kind, size, mtime)))
        return [row for *_, row in sorted(out)]

    def enough(self) -> bool:
        """맨 끝 차례를 여기서 그만둘 것인가. 남은 파일은 다음 색인에서 읽는다. 이번에 센 파일이 뒤로 가므로 그때는 남은 것이 앞선다."""
        return self._spent or any(map(self.in_a_row, self._row))

    def reopen(self, file_id: int) -> None:
        """맨 끝 차례가 된 파일을 읽을 상태로 돌린다. 긴 파일의 뒷부분에서 끊겼으면 그 자리부터 읽는다."""
        self._turned.add(file_id)
        state, detail, kind = self.store.db.execute("SELECT state, detail, kind FROM files WHERE id = ?", (file_id,)).fetchone()
        if state in ("pending", "partial"):
            return
        info = self.store.info(file_id)
        info.update((key, value) for key, value in zip(("crashes", "tries"), _past(info, detail)) if value)
        count, most = ("pages", extractors.MAX_PAGES) if kind == "pdf" else ("chunks", extractors.MAX_CHUNKS)
        cut, end = re.match(r"read to (\d+), not after: ", detail or ""), min(int(info.get(count, 0)), most)
        state = "pending"
        if cut and int(cut[1]) < end:
            state = "partial"
            info.update(read_to=cut[1], read_end=str(end))
        self.store.db.execute("UPDATE files SET state = ?, detail = NULL WHERE id = ?", (state, file_id))
        self._write(file_id, info)

    def _write(self, file_id: int, info: dict) -> None:
        self.store.db.execute("UPDATE files SET info = ? WHERE id = ?", (json.dumps(info, ensure_ascii=False), file_id))
        self.store.commit()
