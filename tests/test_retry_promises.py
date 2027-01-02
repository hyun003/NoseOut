"""다시 읽기의 약속(retries.py, docs/architecture.md 2.4.5)을 나올 수 있는 모든 상태에서 확인한다 (가짜 엔진, 가짜 시각).

1. 끝까지 읽지 못한 파일은 이번 작업에서 읽히거나, 다음에 읽을 때가 정해져 있다: '색인 시작'은 지금, 자동 갱신은 늦어도 하루 뒤에 읽는다.
   읽다가 앱이 두 번 죽은 파일만 한 달을 쉰다. 이전 버전이 남긴 표시도, 모르는 표시도 같다.
2. 이미 끝난 파일은 다시 분석하지 않는다.
3. 엔진을 띄우는 횟수는 파일과 폴더가 몇 개든 작업 하나에 정해진 만큼이다.
4. 작업을 마치고 알리는 '남은 파일'은 실제로 남은 파일이다 (화면의 모든 안내가 같은 수이고 제때 없어지는지는 test_leftover_notices.py).
5. 멈추거나 끄기 시작한 뒤에는 새 요청을 보내지 않는다 (나눈 요청 사이는 test_retry_rules.py, 앱을 끄는 길은 test_quit.py).
6. 끊긴 파일은 어떤 표시를 가졌든, 엔진을 끊는 파일이 함께 몇 개 기다리든, 색인을 정해진 횟수만 되풀이하면 차례가 온다.
7. 읽다가 앱이 죽었던 파일을 다시 읽어 앱이 또 죽기 전에, 읽을 수 있는 다른 파일을 모두 읽는다."""

import itertools
import json
import logging
import os
import random
import time
from collections import namedtuple
from contextlib import nullcontext
from pathlib import Path

import pytest
from PIL import Image

from noseout import extractors, indexer, original, reading, retries, rules, services
from noseout.extractors import name_of
from noseout.store import IndexStore
from test_code_search import git
from test_engine_loss import Lab

DAY = 24 * 3600.0
NOW = 1.9e9
STOPPED, SILENT = "the engine stopped while reading this file, twice", "the engine did not answer in time, twice"
REFUSED, CLOSED = "engine rejected this input (HTTP 500)", "the app closed while reading this file"
WRONG = "the engine did not give a usable answer for this file, twice"
OWN = "unreadable docx"                                     # 파일 자체의 문제: 바뀔 때까지 다시 읽지 않는다
PARTS = [f"Part {n} lists the pumps and valves." for n in (1, 2, 3)]      # 문서마다 세 조각. 한 번에 두 조각씩 읽는다
ALL = len(PARTS)
MOST = 10                                                   # 작업 하나에서 엔진을 띄우는 횟수의 상한

# 색인에 적힌 파일 하나. pieces: 색인에 든 조각 수, at: indexed_at
Row = namedtuple("Row", "state detail pieces info at")
# 어떤 버전이든 남길 수 있는 (state, detail, pieces)
SHAPES = [("pending", None, 0), ("pending", None, 2), ("pending", None, ALL), ("partial", "read to 2 of 3", 2), ("done", None, ALL), ("skipped", "no text", 0),
          *(("failed", why, 0) for why in (STOPPED, SILENT, REFUSED, WRONG, CLOSED, OWN)),
          *(("done", f"read to 2, not after: {why}", 2) for why in (STOPPED, REFUSED, CLOSED, OWN)),
          *(("done", f"kept previous index, re-reading failed: {why}", pieces) for why in (STOPPED, CLOSED, OWN) for pieces in (2, ALL)),
          ("unheard-of", None, 0), ("partial", "read to 2 of 3", 0)]       # 모르는 상태, 어디까지 읽었는지 모르는 긴 파일
SHAPES += [("pending", detail, pieces) for _, detail, pieces in SHAPES if detail]        # 분석 방법이 바뀌어 다시 읽게 된 줄: 앞의 까닭이 남아 있다
MARKS = {"cut": (None, True), "tries": (None, 1, 3), "crashes": (None, 1, 2), "suspect": (None, "engine", "app", "moon"),
         "lost": (None, "text"), "later": (None, {"v": 9})}
TIMES = (NOW - 400 * DAY, NOW - 60, NOW + DAY, None)        # 오래전, 방금, 시계가 뒤로 간 PC, 적혀 있지 않음


def row(shape, marks, at) -> Row:
    state, detail, pieces = shape
    info = {} if state == "pending" and not pieces else {"chunks": str(ALL), "chars": "99"}
    if state == "partial" and pieces:
        info.update(read_to="2", read_end=str(ALL))
    info.update((name, at if name == "cut" else value) for name, value in marks.items() if value is not None)
    return Row(state, detail, pieces, info, at)


def rows(thin=False):
    """모든 조합. `thin`: 실제로 색인해 볼 만큼만 고른다. 줄의 모양, 끊긴 시각·횟수·앱이 죽은 횟수, 적힌 때는 모두 짝짓고 나머지 표시는 번갈아 붙인다."""
    if not thin:
        yield from (row(shape, dict(zip(MARKS, values)), at) for shape in SHAPES for values in itertools.product(*MARKS.values()) for at in TIMES)
        return
    rest = list(itertools.product(*(MARKS[name] for name in ("suspect", "lost", "later"))))
    for number, (shape, cut, tries, crashes, at) in enumerate(itertools.product(SHAPES, (None, True), (None, 1), (None, 1, 2), TIMES)):
        yield row(shape, dict(zip(MARKS, (cut, tries, crashes, *rest[(number + number // 48) % 16]))), at)


def over(row: Row) -> bool:
    """다시 읽지 않는 것이 맞는 줄: 다 읽었거나, 엔진도 앱도 끊긴 적이 없고 파일 자체를 읽을 수 없다."""
    cut = set(row.info) & {"cut", "tries", "crashes", "suspect", "lost"} or any(
        why in (row.detail or "") for why in (STOPPED, SILENT, REFUSED, WRONG, CLOSED))
    return row.state == "done" and row.detail is None or row.state in ("done", "skipped", "failed") and not cut


def once_more(row: Row) -> bool:
    """바뀌지 않은 파일을 다시 읽다가 파일 탓으로 안 되어 전의 내용을 두었다. 세 번까지 다시 해 본다. 그동안에도 전의 내용이 온전하므로 남은 파일로 알리지 않는다."""
    return over(row) and (row.detail or "").startswith("kept previous index") and 0 < row.info.get("rereads", 0) < 3


def deadly(row: Row, now: float) -> bool:
    """앱을 두 번 죽인 지 한 달이 안 됐다."""
    return row.info.get("crashes", 0) >= 2 and 0 <= now - (row.info.get("cut") or row.at or 0) < 30 * DAY


class World:
    """색인 하나와 고른 폴더들. 작업은 앱처럼 IndexService로 돌린다."""

    def __init__(self, folder: Path, folders: int = 1):
        self.db, self.roots = folder / "index.sqlite", [(folder / f"chosen{n}").resolve() for n in range(folders)]
        for root in self.roots:
            root.mkdir()
        self.lab, self.sent = Lab(), []
        self.service = services.IndexService(self.db, embedder_factory=lambda: self.lab())
        self.service.finished.connect(lambda summary: setattr(self, "summary", summary))
        self.service.failed.connect(lambda message: setattr(self, "error", message))
        self.store = IndexStore(self.db)
        indexer.check_versions(self.store)

    def add(self, name: str, root: int = 0) -> str:
        (self.roots[root] / name).write_text(name, encoding="utf-8")
        return str(self.roots[root] / name)

    def work(self, auto: bool = False, kills=lambda name: False, lab: Lab | None = None) -> int:
        """작업 하나. `kills(파일 이름)`이 참인 파일에서 엔진이 죽는다. 엔진을 띄운 횟수를 준다. 보낸 파일의 이름은 sent에 남는다."""
        self.summary = self.error = None
        self.sent = []

        def asked(part, content):
            if content.startswith("The quarterly report"):      # 엔진이 멀쩡한지 보는 시험 자료
                return False
            self.sent.append(content.split("title: ", 1)[1].split(" | ")[0])
            return kills(self.sent[-1])

        self.lab = lab or Lab(asked)
        roots = [str(root) for root in self.roots]
        self.service.prepare()
        self.service.run_changes(roots, [], roots) if auto else self.service.run(roots)
        self.service.release_engine()
        assert len(self.lab.engines) <= MOST, "엔진을 너무 많이 띄웠다"
        return len(self.lab.engines)

    def put(self, given: dict[str, Row]) -> None:
        for path, row in given.items():
            now = os.stat(path)
            file = self.store.upsert_file(path, "doc", now.st_size, now.st_mtime, now.st_ino, now.st_dev)
            for n in range(row.pieces):
                self.store.add_segment(file, "chunk", "text", loc=n + 1, text=PARTS[n], vector=[1.0] + [0.0] * 767)
            self.store.db.execute("UPDATE files SET state = ?, detail = ?, info = ?, indexed_at = ? WHERE id = ?",
                                  (row.state, row.detail, json.dumps(row.info) if row.info else None, row.at, file))
        self.store.commit()

    def get(self) -> dict[str, Row]:
        """파일마다 지금 적힌 줄. 조각이 앞에서부터 빠짐없이 하나씩, 벡터와 함께 있는지도 본다."""
        held = {}
        for file, loc, vector in self.store.db.execute("SELECT file, loc, vec IS NOT NULL FROM segments WHERE kind = 'chunk' ORDER BY file, loc"):
            held.setdefault(file, []).append(loc)
            assert vector and loc == len(held[file]), "조각이 빠졌거나 겹쳤다"
        found = {path: Row(state, detail, len(held.get(file, ())), json.loads(info) if info else {}, at) for file, path, state, detail, info, at
                 in self.store.db.execute("SELECT id, path, state, detail, info, indexed_at FROM files")}
        assert all(row.pieces == ALL for row in found.values() if row.state == "done" and row.detail is None), "다 읽지 않고 완료로 적었다"
        return found

    def left(self) -> dict[str, float]:
        return {file.path: file.until for file in self.summary.get("left", ())}


@pytest.fixture
def clock(monkeypatch):
    """가짜 시각. 파일의 내용은 정해 둔 세 조각이다. 작업을 수천 번 돌리므로 규칙과 무관한 일(디스크 동기화, 고를 수 있는 폴더인지, 기록)은 뺀다."""
    at, opened = [NOW], IndexStore.__init__
    monkeypatch.setattr(time, "time", lambda: at[0])
    monkeypatch.setattr(indexer, "DOC_STEP", 2)
    monkeypatch.setattr(extractors, "read_text", lambda file: "\n".join(PARTS))
    monkeypatch.setattr(extractors, "chunks", lambda text: text.split("\n"))
    monkeypatch.setattr(IndexStore, "__init__", lambda self, *a: (opened(self, *a), self.db.execute("PRAGMA synchronous = OFF"))[0])
    monkeypatch.setattr(rules, "forbidden_root_reason", lambda path: None)
    logging.disable(logging.CRITICAL)
    yield at
    logging.disable(logging.NOTSET)


def whole(row: Row) -> bool:
    return row.state == "done" and row.detail is None


# 어떤 줄이 적혀 있든


def test_rule_gives_every_row_a_time():
    """표에 적힌 모든 조합과 엉뚱한 값까지: 끝난 줄이 아니면 반드시 차례가 있다."""
    odd = [row(shape, {"cut": True, name: value}, at) for shape in SHAPES for name in ("cut", "tries", "crashes")
           for value in ("soon", -1, True, [], float("nan"), float("inf")) for at in TIMES]
    count = 0
    for given in itertools.chain(rows(), odd):
        for asked in (True, False):
            place, count = retries.place(given.state, given.detail, given.info, given.at, asked, NOW), count + 1
            assert (place is None) == over(given), given
            if place:
                longest = 30 * DAY if place.crashes >= 2 else 0 if asked else DAY
                assert place.turn in ("first", "long", "last") and (place.until == 0 or NOW < place.until <= NOW + longest), given
    assert count > 80_000


@pytest.fixture
def filled(tmp_path, clock):
    """실제 파일마다 조합 하나씩."""
    world = World(tmp_path)
    given = {world.add(f"{number:05}.txt"): row for number, row in enumerate(rows(thin=True))}
    world.put(given)
    return world, given


def check(world, given, now, resting):
    """작업 하나가 끝났다. `resting(row)`: 아직 쉬는 것이 맞는 줄."""
    assert world.error is None and world.summary["failed"] == 0
    found, sent = world.get(), set(world.sent)
    for path, before in given.items():
        name = Path(path).stem
        if over(before):
            assert found[path] == before and name not in sent, f"끝난 파일을 다시 읽었다: {before}"
        elif resting(before):
            assert found[path] == before and name not in sent, f"쉬어야 할 파일을 읽었다: {before}"
        else:
            assert whole(found[path]), f"읽을 때가 없다: {before} -> {found[path]}"
    left = world.left()
    assert set(left) == {path for path, row in found.items() if not over(row)}
    for path, until in left.items():                       # 알리는 때는 '색인 시작'을 누르는 경우다
        assert now < until <= now + 30 * DAY if deadly(given[path], now) else until == 0
    return found


def test_index_the_user_starts_reads_every_row(filled, clock):
    world, given = filled
    assert len(given) > 1700
    world.work()
    check(world, given, NOW, resting=lambda row: deadly(row, NOW))
    clock[0] += 31 * DAY
    world.work()
    check(world, given, clock[0], resting=lambda row: False)


def test_automatic_index_reads_every_row_within_a_day(filled, clock):
    world, given = filled
    world.work(auto=True)
    found = check(world, given, NOW, resting=lambda row: deadly(row, NOW) or row.info.get("tries", 0) >= 1 and
                  0 <= NOW - (row.info.get("cut") or row.at or 0) < DAY)
    clock[0] += DAY + 60
    world.work(auto=True)
    found = check(world, found, clock[0], resting=lambda row: deadly(row, clock[0]))
    clock[0] += 30 * DAY
    world.work(auto=True)
    check(world, found, clock[0], resting=lambda row: False)


# 새 파일과 이전 버전이 남긴 줄에서 시작해, 무슨 일이 어떤 순서로 생기든

# 세 버전의 실제 코드로 만들어 본 줄 (main, 이 규칙이 처음 들어간 버전, 바로 앞 버전)
OLDER = [(("pending", None, 0), {"suspect": "engine"}), (("partial", "read to 2 of 3", 2), {"suspect": "engine"}),
         (("pending", None, 0), {"suspect": "app"}), (("partial", "read to 2 of 3", 2), {"suspect": "app"}),
         *((("failed", why, 0), {}) for why in (STOPPED, SILENT, REFUSED, CLOSED)),
         (("done", f"read to 2, not after: {STOPPED}", 2), {}), (("done", f"kept previous index, re-reading failed: {STOPPED}", ALL), {"suspect": "engine"}),
         *((shape, {"tries": tries}) for tries in (1, 3) for shape in (
             ("pending", None, 0), ("partial", "read to 2 of 3", 2), ("failed", STOPPED, 0), ("done", f"read to 2, not after: {STOPPED}", 2))),
         (("pending", None, 0), {"tries": 1, "suspect": "app"}),
         *((shape, marks) for shape in (("pending", None, 0), ("partial", "read to 2 of 3", 2)) for marks in (
             {"cut": True, "lost": "text"}, {"cut": True, "lost": "text", "tries": 2}, {"cut": True, "crashes": 1}, {"cut": True, "tries": 3})),
         (("failed", CLOSED, 0), {"crashes": 2})]
AGES = (0.0, DAY + 60, 31 * DAY)


def settled(row: Row, now: float) -> Row:
    """같은 상태는 한 번만 본다: 앱이 죽은 횟수는 2까지, 끊긴 횟수는 있는지만, 지난 시간은 방금·하루·한 달로 뭉뚱그리고 지금을 NOW로 옮긴다. 지난 시간은
    쉬는 파일에만 뜻이 있다(한 달은 앱을 두 번 죽인 파일에만). 이 뭉뚱그림이 맞는지는 위의 시험이 모든 조합으로 본다."""
    ages = AGES if row.info.get("crashes", 0) >= 2 else AGES[:2] if row.info.get("tries") else AGES[:1]

    def moved(at):
        return at and NOW - max(age for age in ages if age <= max(now - at, 0))
    info = {name: min(value, 2) if name == "crashes" else 1 if name == "tries" else moved(value) if name == "cut" else value
            for name, value in row.info.items()}
    return row._replace(info=info, at=None if "cut" in info or whole(row) else moved(row.at))


def test_whatever_happens_in_whatever_order_the_promises_hold(tmp_path, clock, monkeypatch):
    world = World(tmp_path, folders=2)
    path, others = world.add("x.txt"), [world.add(f"other{n}.txt", 1) for n in range(5)]
    both, world.roots = world.roots, world.roots[:1]
    monkeypatch.setattr(services, "IndexStore", lambda db: nullcontext(world.store))       # 작업마다 새로 열지 않는다

    def kill(always):
        """x를 읽을 때마다, 또는 처음 한 번만 엔진이 죽는다."""
        return lambda name: name == "x" and (always or world.sent.count("x") == 1)

    def broken_launch():
        world.lab = None
        lab = Lab(lambda part, content: "title: x |" in content)
        lab.start_errors = [RuntimeError("llama-server exited with 1")]
        world.work(lab=lab)

    def ended(how):
        def end(name):
            how()
            return True
        world.work(kills=end)
        assert len(world.sent) <= 1 and len(world.lab.engines) <= 1, "멈춘 뒤에 더 보냈다"

    def died():                                              # 읽는 도중 앱이 사라졌다: 쪽지만 남고, 다음 작업이 그것을 본다
        now = os.stat(path)
        reading.ReadingNote().begin(world.db, path, now.st_size, now.st_mtime)
        world.service.request_stop()
        world.service.run([str(world.roots[0])])
        world.summary = None

    def crowd():                                             # 다른 파일 다섯도 함께 끊겨 누구 탓인지 가르지 못한다
        world.put({other: row(("pending", None, 0), {"cut": True}, NOW - DAY) for other in others})
        world.roots = both
        world.work(kills=lambda name: True)
        world.roots = both[:1]

    def refuse(target, name, error):
        def work():
            with monkeypatch.context() as patch:
                patch.setattr(target, name, lambda *a: (_ for _ in ()).throw(error))
                world.work()
        return work

    def outdated():
        world.store.db.execute("UPDATE files SET state = 'pending'")
        world.store.commit()

    def rewrite():
        Path(path).write_text("x" * (os.stat(path).st_size % 50 + 1), encoding="utf-8")
        world.work(kills=kill(True))

    def wait(seconds):
        clock[0] += seconds

    events = {"멀쩡함": world.work, "자동, 멀쩡함": lambda: world.work(auto=True),
              "끊김": lambda: world.work(kills=kill(True)), "자동, 끊김": lambda: world.work(auto=True, kills=kill(True)),
              "한 번 끊김": lambda: world.work(kills=kill(False)), "여럿이 끊김": crowd,
              "시험 자료도 안 됨": lambda: world.work(lab=Lab(lambda part, content: True)), "다시 뜨지 않음": broken_launch,
              "중지": lambda: ended(world.service.request_stop), "종료": lambda: ended(world.service.abort_engine), "앱이 죽음": died,
              "잠김": refuse(original, "look", PermissionError("in use")), "깨진 파일": refuse(extractors, "read_text", extractors.ExtractError(OWN)),
              "바뀐 뒤 끊김": rewrite, "방법이 바뀜": outdated, "하루": lambda: wait(DAY + 60), "한 달": lambda: wait(31 * DAY)}

    def start(given):
        clock[0] = NOW
        reading.take(world.db)
        world.put({path: given})

    queue = [row(("pending", None, 0), {}, None)] + [row(shape, marks, NOW - age) for shape, marks in OLDER for age in AGES[:2]]
    queue, seen, steps = [settled(given, NOW) for given in queue], [], 0
    while queue:
        given = queue.pop()
        if given in seen:
            continue
        seen.append(given)
        shape = (given.state, given.detail, given.pieces)
        assert shape in SHAPES and set(given.info) <= {*MARKS, "chunks", "chars", "read_to", "read_end", "rereads"}, f"표에 없는 줄: {given}"
        for event, happen in events.items():
            start(given)
            world.summary = world.error = None
            happen()
            steps += 1
            found = world.get()[path]
            if event == "멀쩡함" and not over(given):
                assert whole(found) or deadly(given, NOW) and world.left().get(path, 0) > NOW, f"읽지도 때를 알리지도 않는다: {given}"
            if event == "자동, 멀쩡함" and not over(found):      # 쉬는 중이다: 정해진 때가 지나면 자동 갱신도 읽는다
                wait(31 * DAY if deadly(given, NOW) else DAY + 60)
                world.work(auto=True)
                found = world.get()[path]
                assert whole(found), f"때가 지나도 읽지 않는다: {given}"
            if event in ("멀쩡함", "자동, 멀쩡함") and once_more(given):
                assert whole(found) and "rereads" not in found.info, f"전의 내용을 둔 파일을 다시 해 보지 않는다: {given}"
            elif event in ("멀쩡함", "자동, 멀쩡함") and over(given):
                assert found == given and "x" not in world.sent, f"끝난 파일을 다시 읽었다: {given}"
            if world.summary and not world.summary["stopped"]:
                assert (path in world.left()) == (not over(found)), f"{event}: 남은 파일을 잘못 알린다: {found}"
            queue.append(settled(found, clock[0]))
    print(f"상태 {len(seen)}가지, 일 {steps}가지")
    assert len(seen) >= 60 and steps == len(seen) * len(events)


# 엔진을 띄우는 횟수와 차례


@pytest.mark.parametrize("folders", [1, 12, 25, 50])
@pytest.mark.parametrize("auto", [True, False], ids=["auto", "asked"])
def test_launches_do_not_grow_with_the_number_of_folders(tmp_path, clock, folders, auto):
    """폴더마다 엔진을 끊는 글이 하나씩 있다. 작업마다 MOST번까지만 띄우고(World.work), 남은 것은 숨기지 않으며, 되풀이하면 모두 차례가 온다."""
    world = World(tmp_path, folders)
    bad, good = [[world.add(f"{name}{n}.txt", n) for n in range(folders)] for name in ("bad", "good")]
    world.put({path: row(("pending", None, 0), {"cut": True}, NOW - 60) for path in bad})
    world.put({path: row(("done", None, ALL), {}, NOW) for path in good})
    tried = set()
    for job in range(folders // 4 + 2):
        world.work(auto, kills=lambda name: name.startswith("bad"))
        tried |= set(world.sent)
        found = world.get()
        assert world.error is None and {path for path, row in found.items() if not over(row)} == set(bad) == set(world.left())
        assert world.summary["skipped"] == 0 and world.summary["failed"] <= folders
        assert world.summary.get("engine_trouble") == (folders > 4) and all(whole(found[path]) for path in good)
        clock[0] += DAY + 60
    assert len(tried) == folders
    world.work(auto)                                         # 엔진이 돌아왔다
    assert all(map(whole, world.get().values())) and not world.left()


@pytest.mark.parametrize("auto", [True, False], ids=["auto", "asked"])
def test_normal_files_are_not_starved_by_bad_ones(tmp_path, clock, auto):
    """오래된 나쁜 파일 30개가 맨 끝 차례를 채워도, 함께 밀린 정상 파일 6개는 정해진 횟수 안에 읽힌다."""
    world = World(tmp_path)
    paths = [world.add(f"{'bad' if n % 6 else 'good'}{n:02}.txt") for n in range(36)]
    world.put({path: row(("pending", None, 0), {"cut": True, "tries": n % 3}, NOW - 40 * DAY - n) for n, path in enumerate(paths)})
    for _ in range(9):
        world.work(auto, kills=lambda name: name.startswith("bad"))
        clock[0] += DAY + 60
    assert all(whole(row) for path, row in world.get().items() if "good" in path)


# 표시가 다른 파일 여럿이 함께 기다릴 때. 기대값은 제품의 규칙에서 가져오지 않고, 파일마다 정해 둔 정체(good: 정상, bad: 엔진을 끊음,
# killer: 앱을 죽임)와 여기서 따로 센 횟수로만 정한다.


class AppDied(BaseException):
    """읽는 도중 앱이 사라졌다."""


class Crowd(World):
    """정체가 이름에 적힌 파일들. 그림(.png)과 글이 섞인다. 파일 하나를 읽을 때마다 1초가 지난다."""

    def __init__(self, folder: Path, monkeypatch, clock):
        super().__init__(folder)
        self.clock = clock
        monkeypatch.setattr(services, "IndexStore", lambda db: nullcontext(self.store))       # 작업마다 새로 열지 않는다
        monkeypatch.setattr(extractors, "read_text", self._text)
        self.deaths: list[str] = []

    def add(self, name: str, root: int = 0) -> str:
        path = super().add(name, root)
        if name.endswith(".png"):
            Image.effect_noise((64, 64), 80).convert("RGB").save(path)
        return path

    def _text(self, file) -> str:
        name = Path(name_of(file)).stem
        self.clock[0] += 1
        if name.startswith("killer"):
            self.deaths.append(name)
            raise AppDied
        return "\n".join(PARTS)

    def work(self, auto: bool = False, outage: bool = False, once: str = "") -> set[str]:
        """작업 하나. 차례가 온 파일의 이름을 준다(정상 파일은 다 읽혔을 때). `outage`: 엔진이 시험 자료는 읽지만 사용자의 파일에서는 모두 끊긴다.
        `once`: 이 이름으로 시작하는 파일도 처음 한 번은 끊긴다."""
        self.summary = self.error = None
        sent = set()

        def kills(part, content):
            name = Path(content).stem if part == "image" else content.split("title: ", 1)[-1].split(" | ")[0]
            if not name.startswith(("good", "bad")):        # 시험 자료
                return False
            again = name in sent
            sent.add(name)
            return outage or name.startswith("bad") or bool(once) and name.startswith(once) and not again
        lab, died, roots = Lab(kills), len(self.deaths), [str(root) for root in self.roots]
        self.lab = lab
        self.service.prepare()
        try:
            self.service.run_changes(roots, [], roots) if auto else self.service.run(roots)
        except AppDied:
            self.store.db.rollback()
            path = next(path for path in self.get() if Path(path).stem == self.deaths[-1])
            now = os.stat(path)
            reading.ReadingNote().begin(self.db, path, now.st_size, now.st_mtime)
        self.service.release_engine()
        assert len(lab.engines) <= MOST, "엔진을 너무 많이 띄웠다"
        if self.summary:
            assert set(self.left()) == {path for path, row in self.get().items() if not over(row)}, "남은 파일을 잘못 알린다"
        unread = {Path(path).stem for path, row in self.get().items() if not over(row)}
        return {name for name in sent if name.startswith("bad") or name not in unread} | set(self.deaths[died:])

    def get(self) -> dict[str, Row]:
        return {path: Row(state, detail, 0, json.loads(info) if info else {}, at) for path, state, detail, info, at
                in self.store.db.execute("SELECT path, state, detail, info, indexed_at FROM files")}


def enough(given: list[Row]) -> int:
    """이만큼 색인하면 기다리던 파일이 모두 한 번은 차례를 가졌어야 한다. 처음 보는 나쁜 파일은 다섯이 이어서 끊기면 그 작업이 끝나므로 다섯 개마다 한 번을
    먼저 쓰고, 그 뒤 맨 끝 차례에 다섯 개씩 읽는다. 앱이 죽었던 파일은 맨 나중으로 미뤄도 작업마다 하나씩은 읽는다. 한 번은 시계가 뒤로 갔던 PC에서 하루 쉬는 몫이다."""
    new = sum(not set(row.info) & set(MARKS) for row in given)
    return -(-new // 5) + -(-len(given) // 5) + sum("crashes" in row.info for row in given) + 1


OTHERS = {"new": {}, "cut": {"cut": True}, "tried": {"cut": True, "tries": 3}, "crashed": {"cut": True, "crashes": 1}}


@pytest.mark.parametrize("auto", [True, False], ids=["auto", "asked"])
@pytest.mark.parametrize("others", [*OTHERS, "mixed"])
def test_any_mark_gets_its_turn_among_any_number_of_bad_files(tmp_path, clock, monkeypatch, others, auto):
    """표시와 시각이 무엇이든 정상 파일 하나가, 엔진을 끊는 파일 여럿과 함께 기다려도 정해진 횟수 안에 읽힌다. 나쁜 파일도 모두 차례가 온다."""
    world, kinds = Crowd(tmp_path, monkeypatch, clock), list(OTHERS.values())
    good, bad, jobs = world.add("good.txt"), [], 0
    marks = [dict(zip(("cut", "tries", "crashes"), values)) for values in itertools.product((None, True), (None, 1, 3), (None, 1, 2))]
    for count in (5, 4, 11, 23):
        bad += [world.add(f"bad{n:02}.txt") for n in range(len(bad), count)]
        for number, (mark, at) in enumerate(itertools.product(marks, TIMES)):
            if (count != 5 or others != "mixed") and number % 7:      # 모든 짝은 한 번씩만 보고, 나머지는 골고루 몇 가지만
                continue
            given = {good: row(("pending", None, 0), mark, at)}
            given.update((path, row(("pending", None, 0), kinds[n % 4] if others == "mixed" else OTHERS[others], NOW - 3 * DAY - n % 3))
                         for n, path in enumerate(bad))
            clock[0] = NOW
            world.put(given)
            waiting = {Path(path).stem for path in given}
            for _ in range(enough(list(given.values()))):
                waiting, jobs = waiting - world.work(auto), jobs + 1
                clock[0] += 31 * DAY if mark["crashes"] == 2 else DAY + 60 if auto else 60
                if not waiting:
                    break
            assert not waiting, f"{count}개와 함께 기다린 {given[good]}: 아직 차례가 오지 않은 파일 {sorted(waiting)}"
    print(f"작업 {jobs}번")


@pytest.mark.parametrize("seed", range(60))
def test_mixed_files_keep_every_promise(tmp_path, clock, monkeypatch, seed):
    """정상 파일, 엔진을 끊는 파일, 앱을 죽이는 파일을 아무 표시로나 섞고, 가끔 엔진이 모두 끊기는 동안을 끼워 수동과 자동으로 되풀이한다."""
    dice, world = random.Random(seed), Crowd(tmp_path, monkeypatch, clock)
    names = [f"{name}{n:02}" for name, most in (("good", 9), ("bad", 14), ("killer", 2)) for n in range(dice.randint(name == "good", most))]
    given = {}
    for name in names:
        mark = {"cut": dice.choice((None, True)), "tries": dice.choice((None, None, 1, 3)), "crashes": dice.choice((None, None, None, 1, 2))}
        path = world.add(name + (".png" if not name.startswith("killer") and dice.random() < 0.3 else ".txt"))
        given[path] = row(("pending", None, 0), mark, dice.choice((*TIMES, NOW - dice.random() * 40 * DAY)))
    world.put(given)
    crashed, tried = ({Path(path).stem for path, row in given.items() if row.info.get(mark)} for mark in ("crashes", "tries"))
    times = {name: [] for name in names}
    clear = {}                                               # 앱을 죽인 파일 → 그 뒤로 엔진이 모두 끊긴 작업이 없었나

    def resting(row, auto):
        return deadly(row, clock[0]) or auto and row.info.get("tries", 0) >= 1 and 0 <= clock[0] - (row.info.get("cut") or 0) < DAY

    def work(auto, outage):
        before = {Path(path).stem: row for path, row in world.get().items()}
        for name in clear:
            clear[name] = clear[name] and not outage
        died = len(world.deaths)
        sent = world.work(auto, outage)
        for name in world.deaths[died:]:
            found = {Path(path).stem: row for path, row in world.get().items()}
            if clear.get(name, name in crashed and not outage):       # 이미 맨 끝에서도 끊긴 정상 파일은 그 전에 엔진이 모두 끊긴 작업이 있었던 것이다
                left = [other for other, row in found.items() if other.startswith("good") and other not in crashed
                        and (name in clear or other not in tried) and not over(row) and not resting(before[other], auto)]
                assert not left, f"{name}을 다시 읽어 앱이 죽었는데 정상 파일 {left}이 아직 남았다"
            times[name].append(clock[0])
            clear[name] = True
            assert sum(clock[0] - at < 30 * DAY for at in times[name]) <= 2, "앱이 한 달에 세 번 죽었다"
        return sent

    for outage in [dice.random() < 0.3 for _ in range(dice.randint(0, 6))]:
        work(dice.random() < 0.5, outage)
        clock[0] += dice.choice((1, 60, DAY + 60, 31 * DAY))
    for step in (60, DAY + 60, 31 * DAY):                    # 사용자가 이어서 누르기, 하루에 한 번, 한 달에 한 번
        clock[0] += step
        died = {name for name, at in times.items() if at and clock[0] - at[-1] < 30 * DAY}       # 방금 읽은 셈이다
        died |= set(world.deaths[-1:]) if reading.location(world.db).exists() else set()         # 앱이 죽은 것을 다음 작업이 알게 된다
        auto, waiting = step > DAY, {Path(path).stem for path, row in world.get().items() if not over(row) and not deadly(row, clock[0])} - died
        for _ in range(enough(list(world.get().values())) + 2 * len(times)):
            waiting -= work(auto, False)
            clock[0] += step
            if not waiting:
                break
        assert not waiting, f"차례가 오지 않은 파일: {sorted(waiting)}"
    assert all(over(row) for path, row in world.get().items() if "good" in path)


@pytest.mark.parametrize("outages", [0, 1, 2])
@pytest.mark.parametrize("bad", [0, 3, 5, 12])
@pytest.mark.parametrize("good", [1, 6])
def test_a_file_that_ends_the_app_is_read_after_the_normal_ones(tmp_path, clock, monkeypatch, good, bad, outages):
    world = Crowd(tmp_path, monkeypatch, clock)
    world.add("killer.txt")
    world.work()
    assert world.deaths == ["killer"]
    normal = [world.add(f"good{n}.txt") for n in range(good)]
    for n in range(bad):
        world.add(f"bad{n:02}.txt")
    for job in range(20):
        clock[0] += 60
        world.work(outage=job < outages and good + bad >= 5)     # 다섯 개가 안 되면 엔진 탓인지 알 수 없다
        if len(world.deaths) > 1:
            break
    found = world.get()
    assert world.deaths == ["killer"] * 2 and all(over(found[path]) for path in normal)
    for _ in range(5):
        clock[0] += DAY
        world.work()
    assert len(world.deaths) == 2


@pytest.mark.parametrize("bad", [4, 5, 12])
def test_a_normal_file_cut_after_the_app_died_is_still_read_first(tmp_path, clock, monkeypatch, bad):
    """늘 끊기는 파일들이 전부터 기다리고, 앱이 죽은 다음 작업에서 정상 파일이 제 차례에 한 번 끊겼다."""
    world = Crowd(tmp_path, monkeypatch, clock)
    for n in range(bad):
        world.add(f"bad{n:02}.txt")
    for _ in range(6):
        world.work()
    world.add("killer.txt")
    world.work()
    good = [world.add(f"good{n}.txt") for n in range(3)]
    for once in ("good", *[""] * 20):
        if len(world.deaths) == 1:
            world.work(once=once)
    assert world.deaths == ["killer"] * 2 and all(over(world.get()[path]) for path in good)


def test_turns_are_fair_for_any_kinds_of_files(clock):
    """글, 그림, 소리가 섞이면 같은 종류 다섯이 이어서 끊기기 전에 엔진을 띄우는 상한이 먼저 온다. 파일 없이 차례만 천 가지로 돌려 본다."""
    for seed in range(1000):
        dice = random.Random(seed)
        files = [(n, dice.choice(("text", "image", "audio")), dice.random() < 0.1) for n in range(dice.randint(1, 40))]      # 번호, 종류, 정상인가
        infos = {file: {"cut": NOW - dice.random() * 9 * DAY, "tries": dice.choice((0, 0, 1, 3)), "crashes": dice.choice((0, 0, 0, 0, 1))} for file in files}
        crashed, waiting, left, clock[0] = sum(info["crashes"] for info in infos.values()), set(files), set(files), NOW
        for _ in range(-(-len(files) // 5) + crashed):
            job, clock[0] = retries.Job(), clock[0] + 60
            job.launch(object)
            for file in job.in_turn([(retries.place("pending", None, infos[file], None, True, clock[0]), file) for file in left]):
                waiting.discard(file)
                clock[0] += 1
                number, kind, good = file
                if good:
                    left = left - {file}
                    job.finished({kind})
                    continue
                infos[file].update(cut=clock[0], tries=infos[file]["tries"] + 1)
                job.cut(kind, str(number), False)
                if job.launches == MOST or job.doubtful():
                    break
                job.launch(object)
        assert not waiting, f"{seed}: 파일 {len(files)}개(앱이 죽었던 것 {crashed}개) 가운데 차례가 오지 않은 것 {waiting}"


@pytest.mark.parametrize("count", [5, 8, 12])
def test_normal_files_are_read_as_soon_as_the_user_asks_after_an_outage(tmp_path, clock, count):
    """정상 파일만 있는데 엔진이 되풀이해서 끊겼다가 돌아왔다. '색인 시작'을 누르면 기다리지 않고 모두 읽는다."""
    world = World(tmp_path)
    for n in range(count):
        world.add(f"{n}.txt")
    for _ in range(5):
        world.work(kills=lambda name: True)
        assert world.error or len(world.left()) == count and world.summary["engine_trouble"]
        assert {row.state for row in world.get().values()} == {"pending"}, "엔진 탓일 수 있는데 실패로 적었다"
    assert world.work() == 1 and world.summary["done"] == count and not world.left() and all(map(whole, world.get().values()))


def test_both_indexes_and_chosen_files_are_one_job(tmp_path, clock, monkeypatch):
    """일반 색인, 코드 색인, 하나씩 고른 파일: 끊긴 파일은 모두의 제 차례가 끝난 뒤 맨 끝에 한 번 더, 상한은 함께."""
    monkeypatch.undo()
    if git("init", "-q", cwd=tmp_path).returncode != 0:          # 임시 폴더가 이 저장소의 git 무시 목록에 든다
        pytest.skip("git init failed")
    world, order = World(tmp_path), []
    (tmp_path / "code").mkdir()
    (tmp_path / "more").mkdir()
    for n in range(3):
        world.add(f"text{n}.txt")
        (tmp_path / "code" / f"code{n}.py").write_text(f"def code{n}():\n    return 'total {n}'\n" * 3, encoding="utf-8")
        (tmp_path / "more" / f"more{n}.txt").write_text(f"more{n} words", encoding="utf-8")
    world.service.set_scope([str(world.roots[0])], [], [str(tmp_path / "code")], [str(file) for file in (tmp_path / "more").iterdir()])

    def kills(part, content):
        name = next((word for word in ("text0", "text1", "text2", "code0", "code1", "code2", "more0", "more1", "more2") if word in content), None)
        order.append(name)
        return name and name.endswith("0")
    world.work(lab=Lab(kills))
    order = [name for name in order if name]
    assert [name for name in order[:9] if name.endswith("0")] and sorted(order[:9]) == sorted(set(order)) and len(order) == 12
    assert all(name.endswith("0") for name in order[9:]) and len(world.lab.engines) == 7
    assert world.summary["done"] == 6 and world.summary["failed"] == 3 and len(world.left()) == 3
