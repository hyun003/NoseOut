"""첫 실행 창: 어느 폴더에서 찾을지 고른다. 미리 골라 두지 않고, 체크하기 전에는 그 폴더 안을 열지 않는다.

체크하면 그 폴더를 바로 센다(Count). 색인과 같은 규칙으로 걸으므로(crawler.crawl) 실제로 읽을 파일만 나온다. 이름, 크기, 날짜만 본다. 엑셀과 파워포인트는
크기로 글의 양을 알 수 없어, 열어서 압축의 목록만 본다(pace.Weigh. 내용은 풀지 않고 시간에 끝이 있다).
온라인 전용 파일은 내려받지 않고 빼서 따로 센다. 부품을 받아야 읽는 영상과 녹음, 열지 못한 곳도 따로 센다. 세는 동안의 수는 읽을 것이 확실한 것만 센
것이라 늘기만 한다. 체크를 풀거나 창을 닫으면 그만두고, 창을 다시 열면 골라 둔 폴더를 새로 센다."""

from __future__ import annotations

import bisect
import logging
import os
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QDialog, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from . import crawler, look, media, pace, pathkey, scope, start
from .controls import Beside, Button, Check, Flow, Page, fit_to_screen, heading, line, scrolling, tab_order, words
from .when_line import OneLine

log = logging.getLogger("noseout")

TELL_SECONDS = 0.3        # 세는 동안 지금까지의 수를 알리는 간격
CLOSED = "이 폴더를 열 수 없습니다"


@dataclass(frozen=True)
class Count:
    """폴더 하나를 센 것. `done`이 아니면 지금까지 센 것이다."""
    files: int = 0                                                        # 지금 읽을 파일
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)      # 종류 → (파일 수, 크기의 합)
    online: int = 0                                                       # 온라인 전용이라 읽지 않는 파일
    done: bool = False
    problem: str = ""                                                     # 세지 못한 까닭
    waiting: dict[str, int] = field(default_factory=dict)                # 부품을 받아야 읽는 영상(video)과 녹음(audio)
    closed: int = 0                                                       # 열지 못해 세지 못한 곳
    places: tuple[tuple[str, str, int, int], ...] = ()                    # (안의 폴더, 종류, 파일 수, 크기의 합), 폴더 차례 (_places)

    def seconds(self, probe: float) -> float:
        """종류마다 평균 크기로 셈한다: 파일마다 더한 것과 같다(상한이 걸리는 긴 문서는 조금 길게 나온다)."""
        return sum(many * pace.cost(kind, size // max(1, many), probe) for kind, (many, size) in self.sizes.items())

    def without(self, folders: list[str]) -> Count:
        """안의 `folders`(서로 겹치지 않는다)에 든 것을 뺀 수."""
        left = {**self.sizes, **{kind: (many, 0) for kind, many in self.waiting.items()}}
        for folder in folders:
            low = _key(folder)
            inner = low.rstrip("\\") + "\\"
            for start, end in ((low, low), (inner, inner[:-1] + "]")):       # 그 폴더와, 그 아래의 폴더들
                for place, kind, many, size in self.places[bisect.bisect_left(self.places, (start,)):]:
                    if place != start and place >= end:
                        break
                    left[kind] = left[kind][0] - many, max(0, left[kind][1] - size)
        return _sorted_out(left, set(self.waiting), online=self.online, closed=self.closed, done=self.done, problem=self.problem)


def _key(folder: str) -> str:
    return pathkey.key(os.path.realpath(folder))


def _sorted_out(many: dict[str, tuple[int, int]], waiting: set[str], **rest) -> Count:
    """종류마다 (파일 수, 크기의 합)을 지금 읽을 것과 부품을 기다리는 것(`waiting`)으로 나눈다."""
    now = {kind: one for kind, one in many.items() if one[0] and kind not in waiting}
    return Count(sum(one[0] for one in now.values()), now, waiting={kind: many[kind][0] for kind in sorted(waiting, reverse=True) if many.get(kind, (0,))[0]}, **rest)


def count(folder: str, stop: threading.Event, tell=lambda count: None) -> Count:
    """`folder`에서 읽을 파일을 센다. 그만두게 했으면 crawler.Stopped."""
    def watching(found: crawler.CrawlResult) -> None:
        if stop.is_set():
            raise crawler.Stopped
        now = crawler.clock()
        if now - told[0] >= TELL_SECONDS:
            told[0] = now
            tell(Count(files=sure.count(found.files)))

    told = [crawler.clock()]
    waiting = set() if media.usable() else set(pace.MEDIA)       # 도구가 없으면 영상과 녹음은 읽지 않는다
    sure = crawler.SureCount(str(Path(folder).resolve()), waiting)
    try:
        found = crawler.crawl([folder], watching=watching)
    except (OSError, ValueError):
        log.info("a folder could not be counted", exc_info=True)
        return Count(done=True, problem=CLOSED)
    root = _key(folder)
    if not found.files and any(pathkey.key(path) == root for path in found.unreadable):
        return Count(done=True, problem=CLOSED)
    places: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    many: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    weigh = pace.Weigh()
    for file in found.files:
        if stop.is_set():
            raise crawler.Stopped
        kind = pace.sort(file.path, file.kind)
        size = weigh(file.path, kind, file.size)
        for tally in (places[pathkey.key(os.path.dirname(file.path)), kind], many[kind]):
            tally[0] += 1
            tally[1] += size
    return replace(_sorted_out({kind: tuple(tally) for kind, tally in many.items()}, waiting, done=True, closed=len(found.unreadable),
                               online=sum(why == "cloud-only file" for why in found.skipped.values())),
                   places=tuple(sorted((*place, *tally) for place, tally in places.items())))


class Counting(QObject):
    """폴더마다 스레드 하나로 센다: 아주 큰 폴더가 작은 폴더를 막지 않는다. `parent`와 함께 지워진다: 창이 없어진 뒤까지 세던 스레드가 마지막으로 놓아도
    그 스레드에서 지워지지 않는다."""

    counted = Signal(str, int, object)       # 폴더, 번호, Count

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._stops: dict[str, threading.Event] = {}
        self._threads: list[threading.Thread] = []
        self._number = 0
        self._newest: dict[str, int] = {}

    def start(self, folder: str) -> None:
        self.stop(folder)
        self._number += 1
        number, stop = self._number, threading.Event()
        self._stops[folder], self._newest[folder] = stop, number

        def work() -> None:
            def tell(found: Count) -> None:
                if not stop.is_set():
                    self.counted.emit(folder, number, found)

            try:
                tell(count(folder, stop, tell))
            except crawler.Stopped:
                pass
            except Exception:  # noqa: BLE001
                log.exception("counting a folder failed")
                tell(Count(done=True, problem="이 폴더를 세지 못했습니다"))

        self._threads = [thread for thread in self._threads if thread.is_alive()]
        thread = threading.Thread(target=work, name="count-folder", daemon=True)
        self._threads.append(thread)
        thread.start()

    def stop(self, folder: str) -> None:
        self._newest.pop(folder, None)
        stop = self._stops.pop(folder, None)
        if stop is not None:
            stop.set()

    def current(self, folder: str, number: int) -> bool:
        return self._newest.get(folder) == number

    def close(self, wait: float = 0.5) -> None:
        """모두 그만둔다. 답이 없는 드라이브에서 멈춰 있어도 모두 합쳐 `wait`초만 기다린다."""
        for folder in list(self._stops):
            self.stop(folder)
        until = time.monotonic() + wait
        for thread in self._threads:
            thread.join(max(0.0, until - time.monotonic()))


class FolderRow(QWidget):
    """폴더 하나: 체크와 이름, 그 아래 경로, 오른쪽에 센 결과."""

    def __init__(self, label: str, path: str):
        super().__init__()
        self.label, self.path = label, path
        self.count: Count | None = None
        self.box = Check(label)
        self.box.setAccessibleName(f"{label}, {path}")
        self.where = OneLine()
        self.where.setObjectName("sub")
        self.where.setText(path)
        self.where.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.told = Beside()
        self.told.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        named = QWidget()
        left = QVBoxLayout(named)
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(0)
        left.addWidget(self.box)
        below = QHBoxLayout()
        below.setContentsMargins(4 + look.px(Check.SIDE) + 9, 0, 0, 4)
        below.addWidget(self.where)
        left.addLayout(below)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 5, 0, 5)
        layout.addLayout(Flow(named, self.told, lead=170))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        """줄 어디를 눌러도 체크된다."""
        if event.button() == Qt.MouseButton.LeftButton and self.box.isEnabled():
            self.box.setFocus()
            self.box.toggle()

    def show_count(self, probe: float | None) -> None:
        found = self.count
        if not self.box.isChecked():
            text = ""
        elif found is None or not found.done:
            text = f"세는 중 · {found.files:,}개" if found is not None and found.files else "세는 중"
        elif found.problem:
            text = found.problem
        else:
            if found.files:
                text = f"파일 {found.files:,}개" + (f" · {pace.about(found.seconds(probe))}" if probe is not None else "")
            else:
                text = "다 세지 못했습니다" if found.closed else "지금 읽을 파일이 없습니다" if found.waiting else "읽을 파일이 없습니다"
            text += f"\n온라인에만 있는 {found.online:,}개는 빼고" if found.online else ""
            text += f"\n{start.media_words(found.waiting)}는 부품이 있어야 읽습니다" if found.waiting else ""
            text += f"\n확인하지 못한 {found.closed:,}개는 빼고" if found.closed else ""
        self.told.setText(text)
        self.box.setAccessibleDescription(text.replace("\n", ", "))


class SetupDialog(QDialog):
    """`pick`: 다른 폴더를 고르는 창을 띄워 경로를 준다. `check`: 고를 수 없는 폴더면 까닭을 준다."""

    def __init__(self, candidates: list[tuple[str, str]], drive: str, pick, check, parent=None):
        super().__init__(parent)
        self.setObjectName("form")
        self.setWindowTitle("NoseOut 시작하기")
        self.drive, self._pick, self._check = drive, pick, check
        self.probe: float | None = None
        self.probing = True                  # 이 PC의 빠르기를 아직 재는 중이다
        self.rows: list[FolderRow] = []
        self.counting = Counting(self)
        self.counting.counted.connect(self._counted)
        page = Page()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(look.PAD + 4, look.PAD, look.PAD + 4, look.GAP)
        layout.setSpacing(0)
        title = heading("어느 폴더에서 찾을까요?")
        title.setObjectName("large")
        title.setWordWrap(True)
        layout.addWidget(title)
        layout.addSpacing(6)
        layout.addWidget(words("고른 폴더의 문서, 엑셀, 파워포인트, 사진, PDF를 읽어 내용으로도 찾습니다.\n모두 이 PC 안에서 하고, 파일은 바꾸지 않습니다."))
        layout.addSpacing(look.GAP)
        layout.addWidget(line())
        self._list = QVBoxLayout()
        self._list.setSpacing(0)
        layout.addLayout(self._list)
        for label, path in candidates:
            if self._row(path) is None:
                self._add(label, path)
        self.add_button = Button("다른 폴더 고르기")
        self.problem = words()
        self.problem.hide()
        other = QHBoxLayout()
        other.setContentsMargins(0, look.GAP, 0, look.GAP)
        other.addWidget(self.add_button)
        other.addWidget(self.problem, 1)
        other.addStretch(0)
        layout.addLayout(other)
        layout.addWidget(line())
        self.drive_box = Check(f"{drive.rstrip(':\\/')} 드라이브 전체에서 파일 이름으로도 찾기")
        self.drive_box.setChecked(True)
        drive_row = QHBoxLayout()
        drive_row.setContentsMargins(0, 6, 0, 0)
        drive_row.addWidget(self.drive_box)
        layout.addLayout(drive_row)
        layout.addStretch(1)
        self.total = words()
        self.later_button, self.ok_button = Button("나중에"), QPushButton("시작")
        self.ok_button.setObjectName("main")
        self.ok_button.setDefault(True)
        foot = QVBoxLayout()
        foot.setContentsMargins(look.PAD + 4, look.GAP, look.PAD + 4, look.PAD)
        foot.addLayout(Flow(self.total, self.later_button, self.ok_button, lead=170))      # 좁으면 단추를 글 아래에 둔다
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(scrolling(page), 1)
        strong = line()
        strong.setObjectName("edge")
        outer.addWidget(strong)
        outer.addLayout(foot)
        self.resize(look.px(620), look.px(500))
        self.ok_button.clicked.connect(self.accept)
        self.later_button.clicked.connect(self.reject)
        self.add_button.clicked.connect(lambda: self.add_folder())
        self.drive_box.toggled.connect(self._tell)
        self.finished.connect(lambda _: self.counting.close(0))
        tab_order(self)
        self._tell()

    def _add(self, label: str, path: str) -> FolderRow:
        row = FolderRow(label, os.path.normpath(path))
        row.box.toggled.connect(lambda on, row=row: self._toggled(row, on))
        self.rows.append(row)
        self._list.addWidget(row)
        self._list.addWidget(line())
        return row

    def _row(self, path: str) -> FolderRow | None:
        """그 폴더의 줄. 같은 폴더는 한 줄만 둔다."""
        return next((row for row in self.rows if scope.same(row.path, path)), None)

    @property
    def boxes(self) -> list[tuple[Check, str]]:
        return [(row.box, row.path) for row in self.rows]

    def add_folder(self, path: str | None = None) -> bool:
        path = path or self._pick(self, "내용으로 찾을 폴더 고르기")
        if not path:
            return False
        path = os.path.normpath(path)
        problem = self._check(path)
        self.problem.setText(problem or "")
        self.problem.setVisible(bool(problem))
        if problem:
            return False
        row = self._row(path) or self._add(os.path.basename(path) or path, path)
        tab_order(self)                      # 새 줄은 만든 차례로는 [시작]보다 뒤다
        row.box.setChecked(True)
        row.box.setFocus()
        return True

    def chosen(self) -> list[str]:
        return [row.path for row in self.rows if row.box.isChecked()]

    def set_probe(self, probe: float | None, probing: bool = False) -> None:
        """이 PC의 빠르기를 쟀다. 재지 못했으면 None. `probing`: 아직 재는 중이다."""
        self.probe, self.probing = probe, probing
        self._tell()

    # 세기

    def _toggled(self, row: FolderRow, on: bool) -> None:
        row.count = None
        if on:
            self.counting.start(row.path)
        else:
            self.counting.stop(row.path)
        self._tell()

    def _counted(self, folder: str, number: int, found: Count) -> None:
        if not self.counting.current(folder, number):
            return                           # 체크를 푼 뒤에 온 것이다
        for row in self.rows:
            if row.path == folder:
                row.count = found
        self._tell()

    def _tell(self, *_args) -> None:
        for row in self.rows:
            row.show_count(self.probe)
        chosen = [row for row in self.rows if row.box.isChecked()]
        ready = all(row.count is not None and row.count.done for row in chosen)
        counts = self._apart(chosen, ready)
        files = sum(one.files for one in counts)
        waiting = {kind: sum(one.waiting.get(kind, 0) for one in counts) for kind in ("video", "audio")}
        closed = any(one.problem or one.closed for one in counts)
        self.ok_button.setEnabled(bool(chosen) or self.drive_box.isChecked())
        if not chosen:
            text = "폴더를 고르지 않으면 파일 이름으로만 찾습니다." if self.drive_box.isChecked() else "찾을 곳을 하나는 골라 주세요."
        elif not ready:
            text = (f"지금까지 {files:,}개 · " if files else "") + "세는 중입니다. 다 세지 않아도 시작할 수 있습니다."
        elif files:
            text = f"모두 {files:,}개 · "
            if self.probe is not None:
                text += pace.about(sum(one.seconds(self.probe) for one in counts))
            else:
                text += "걸리는 시간을 셈하는 중" if self.probing else "걸리는 시간은 시작하고 몇 분 뒤에 알려 드립니다."
        elif closed:
            text = "폴더를 열 수 없어 다 세지 못했습니다."
        else:
            text = "지금 읽을 파일이 없습니다." + ("" if any(waiting.values()) else " 파일이 생기면 저절로 읽습니다.")
        if ready and any(waiting.values()):
            text += f"\n{start.media_words(waiting)}는 부품을 받으면 읽습니다."
        if ready and files and closed:
            text += "\n확인하지 못한 곳은 빼고 셌습니다."
        self.total.setText(text)

    @staticmethod
    def _apart(chosen: list[FolderRow], ready: bool) -> list[Count]:
        """고른 폴더마다 센 것을, 더해도 같은 파일을 두 번 세지 않게. 고른 폴더가 겹치면 바깥 폴더의 수에서 안쪽 폴더에 든 것을 뺀다. 바깥에서는
        들어가지 않는 폴더(node_modules 등)도 따로 골랐으면 읽으므로, 안쪽 폴더의 수를 그대로 더해야 맞다. 세는 동안에는 바깥 것만 더한다."""
        out = []
        for row in chosen:
            if row.count is None or not ready and any(other is not row and scope.contains(other.path, row.path) for other in chosen):
                continue
            inner = [other.path for other in chosen if other is not row and scope.contains(row.path, other.path)]
            outermost = [path for path in inner if not any(path != other and scope.contains(other, path) for other in inner)]
            out.append(row.count.without(outermost) if ready and outermost else row.count)
        return out

    def restyle(self, *_args) -> None:
        self.setStyleSheet(look.form_sheet(look.current()))
        for row in self.rows:
            row.told.setMinimumWidth(min(QFontMetrics(look.font()).horizontalAdvance("파일 00,000개 · 약 00분"), look.px(200), 320))
        if self.isVisible():
            fit_to_screen(self, (420, 360))          # 글자가 커지면 가장 작은 크기도 커진다

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not event.spontaneous():
            for row in self.rows:            # 닫을 때 세기를 그만두었고, 그사이 파일이 늘거나 줄었을 수 있다
                self._toggled(row, row.box.isChecked())
        self.restyle()
        QTimer.singleShot(0, lambda: self.rows and self.rows[0].box.setFocus())
