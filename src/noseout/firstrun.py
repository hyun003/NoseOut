"""첫 실행 창: 어느 폴더에서 찾을지 고른다. 미리 골라 두지 않고, 체크하기 전에는 그 폴더 안을 열지 않는다.

체크하면 그 폴더를 바로 센다(Count). 색인과 같은 규칙으로 걸으므로(crawler.crawl) 실제로 읽을 파일만 나온다. 파일은 열지 않고 이름, 크기, 날짜만 본다.
온라인 전용 파일은 내려받지 않고 빼서 따로 센다. 체크를 풀거나 창을 닫으면 그만둔다."""

from __future__ import annotations

import logging
import os
import threading
from collections import Counter
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from . import crawler, look, media, pace, scope
from .controls import Check, Flow, Page, fit_to_screen, heading, line, scrolling, words
from .when_line import OneLine

log = logging.getLogger("noseout")

TELL_SECONDS = 0.3        # 세는 동안 지금까지의 수를 알리는 간격


@dataclass(frozen=True)
class Count:
    """폴더 하나를 센 것. `done`이 아니면 지금까지 센 것이다."""
    files: int = 0
    sizes: dict[str, tuple[int, int]] = field(default_factory=dict)      # 종류 → (파일 수, 크기의 합)
    online: int = 0                                                       # 온라인 전용이라 읽지 않는 파일
    done: bool = False
    problem: str = ""                                                     # 세지 못한 까닭

    def seconds(self, probe: float) -> float:
        """종류마다 평균 크기로 셈한다: 파일마다 더한 것과 같다(상한이 걸리는 긴 문서는 조금 길게 나온다)."""
        return sum(many * pace.cost(kind, size // max(1, many), probe) for kind, (many, size) in self.sizes.items())


def count(folder: str, stop: threading.Event, tell=lambda count: None) -> Count:
    """`folder`에서 읽을 파일을 센다. 그만두게 했으면 crawler.Stopped."""
    def watching(found: crawler.CrawlResult) -> None:
        if stop.is_set():
            raise crawler.Stopped
        now = crawler.clock()
        if now - told[0] >= TELL_SECONDS:
            told[0] = now
            tell(Count(files=len(found.files)))

    told = [crawler.clock()]
    try:
        found = crawler.crawl([folder], watching=watching)
    except (OSError, ValueError):
        log.info("a folder could not be counted", exc_info=True)
        return Count(done=True, problem="이 폴더를 열 수 없습니다")
    root = os.path.normcase(os.path.realpath(folder))
    if not found.files and any(os.path.normcase(path) == root for path in found.unreadable):
        return Count(done=True, problem="이 폴더를 열 수 없습니다")
    able = media.usable()       # 없으면 영상과 녹음은 읽지 않는다
    many, size = Counter(), Counter()
    for file in found.files:
        if able or file.kind not in pace.MEDIA:
            many[file.kind] += 1
            size[file.kind] += file.size
    return Count(sum(many.values()), {kind: (many[kind], size[kind]) for kind in many},
                 sum(why == "cloud-only file" for why in found.skipped.values()), done=True)


class Counting(QObject):
    """폴더마다 스레드 하나로 센다: 아주 큰 폴더가 작은 폴더를 막지 않는다."""

    counted = Signal(str, int, object)       # 폴더, 번호, Count

    def __init__(self):
        super().__init__()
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
        """모두 그만둔다. 답이 없는 드라이브에서 멈춰 있어도 잠깐만 기다린다."""
        for folder in list(self._stops):
            self.stop(folder)
        for thread in self._threads:
            thread.join(wait)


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
        self.told = QLabel()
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
        elif not found.files:
            text = "읽을 파일이 없습니다"
        else:
            text = f"파일 {found.files:,}개" + (f" · {pace.about(found.seconds(probe))}" if probe is not None else "")
        if found is not None and found.done and found.online and self.box.isChecked():
            text += f"\n온라인에만 있는 {found.online:,}개는 빼고"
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
        self.counting = Counting()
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
        layout.addWidget(words("고른 폴더의 문서, 사진, PDF를 읽어 내용으로도 찾습니다.\n모두 이 PC 안에서 하고, 파일은 바꾸지 않습니다."))
        layout.addSpacing(look.GAP)
        layout.addWidget(line())
        self._list = QVBoxLayout()
        self._list.setSpacing(0)
        layout.addLayout(self._list)
        for label, path in candidates:
            self._add(label, path)
        self.add_button = QPushButton("다른 폴더 고르기")
        self.add_button.setAutoDefault(False)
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
        self.later_button, self.ok_button = QPushButton("나중에"), QPushButton("시작")
        self.ok_button.setObjectName("main")
        self.ok_button.setDefault(True)
        self.later_button.setAutoDefault(False)
        foot = QHBoxLayout()
        foot.setContentsMargins(look.PAD + 4, look.GAP, look.PAD + 4, look.PAD)
        foot.setSpacing(8)
        foot.addWidget(self.total, 1)
        foot.addWidget(self.later_button)
        foot.addWidget(self.ok_button)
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
        self._tell()

    def _add(self, label: str, path: str) -> FolderRow:
        row = FolderRow(label, path)
        row.box.toggled.connect(lambda on, row=row: self._toggled(row, on))
        self.rows.append(row)
        self._list.addWidget(row)
        self._list.addWidget(line())
        return row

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
        row = next((row for row in self.rows if os.path.normcase(row.path) == os.path.normcase(path)), None)
        row = row or self._add(os.path.basename(path) or path, path)
        row.box.setChecked(True)
        row.box.setFocus()
        return True

    def chosen(self) -> list[str]:
        return [row.path for row in self.rows if row.box.isChecked()]

    def set_probe(self, probe: float | None) -> None:
        """이 PC의 빠르기를 쟀다. 재지 못했으면 None."""
        self.probe, self.probing = probe, False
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
        # 고른 폴더가 겹치면 바깥 것만 센다: 안쪽 파일을 두 번 세지 않는다
        outer = [row for row in chosen if not any(other is not row and scope.contains(other.path, row.path) for other in chosen)]
        counts = [row.count for row in outer]
        files = sum(one.files for one in counts if one is not None)
        ready = all(one is not None and one.done for one in counts)
        self.ok_button.setEnabled(bool(chosen) or self.drive_box.isChecked())
        if not chosen:
            text = "폴더를 고르지 않으면 파일 이름으로만 찾습니다." if self.drive_box.isChecked() else "찾을 곳을 하나는 골라 주세요."
        elif not ready:
            text = (f"지금까지 {files:,}개 · " if files else "") + "세는 중입니다. 다 세지 않아도 시작할 수 있습니다."
        elif not files:
            text = "읽을 파일이 없습니다. 파일이 생기면 저절로 읽습니다."
        elif self.probe is not None:
            text = f"모두 {files:,}개 · {pace.about(sum(one.seconds(self.probe) for one in counts))}"
        elif self.probing:
            text = f"모두 {files:,}개 · 걸리는 시간을 셈하는 중"
        else:
            text = f"모두 {files:,}개 · 걸리는 시간은 시작하고 몇 분 뒤에 알려 드립니다."
        self.total.setText(text)

    def restyle(self, *_args) -> None:
        self.setStyleSheet(look.form_sheet(look.current()))
        for row in self.rows:
            row.told.setMinimumWidth(QFontMetrics(look.font()).horizontalAdvance("파일 00,000개 · 약 00분"))

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.restyle()
        fit_to_screen(self, (420, 360))
        QTimer.singleShot(0, lambda: self.rows and self.rows[0].box.setFocus())
