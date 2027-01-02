"""설정의 '영상·녹음' 묶음: 따로 받는 부품의 상태를 보이고 버튼으로 받는다. 받는 일은 자기 스레드에서 한다(parts.get, fetch.fetch).

이 탭은 [받기]를 눌렀을 때만 인터넷에 접속한다. 탭을 열 때 하는 확인은 이 PC에 있는 파일을 읽는 것뿐이다.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QSize, Qt, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QProgressBar, QVBoxLayout, QWidget

from . import look, media, opener, parts
from .controls import Button, Copyable, Flow, Words, heading, line, on_press, words
from .fetch import fetch
from .preview import end_thread

log = logging.getLogger("noseout")


@dataclass(frozen=True)
class Bundle:
    """화면에서 한 번에 받는 것."""
    key: str
    title: str
    use: str
    parts: tuple[str, ...]


BUNDLES = {b.key: b for b in (
    Bundle("media", "영상·녹음 읽기", "영상의 장면과 소리, 녹음을 읽어 내용으로 찾습니다. 캡처로 영상의 시각을 찾을 때도 씁니다.", ("ffmpeg",)),
    Bundle("speech", "말한 내용 찾기", "영상과 녹음에서 말한 내용을 이 PC 안에서 받아써 찾습니다. '영상·녹음 읽기'도 있어야 합니다.",
           ("engine", "model")))}

NEXT = {"read": "지금 읽기", "status": "까닭 보기"}      # App.go가 아는 이름 → 단추의 글


def megabytes(size: int) -> str:
    return f"{size / (1 << 20):,.0f}MB"


def usable_ffmpeg() -> bool:
    return bool(media.find("ffmpeg") and media.find("ffprobe")) and not media.too_old()


def chosen_ffmpeg() -> str:
    """환경 변수로 정한 FFmpeg를 쓰고 있으면 그 변수의 이름. 받은 것이 있어도 그것을 먼저 쓴다(media.find)."""
    own = media.chosen()
    return own[0] if own and any((own[1] / f"{tool}.exe").exists() for tool in ("ffmpeg", "ffprobe")) else ""


class Receiver(QObject):
    """받기와 확인을 하는 스레드의 일꾼. cancel과 close는 화면 스레드에서 바로 부른다."""

    doing = Signal(str, str, object, object)     # 묶음, "receiving" | "checking", 받은 바이트, 모두 몇 바이트
    ended = Signal(str, object)                  # 묶음, None(다 받음) | parts.Trouble | parts.Stopped
    looked = Signal()                            # 받아 둔 파일의 내용을 확인했다

    def __init__(self, root: Path, fetcher: Callable = fetch):
        super().__init__()
        self.root, self.fetcher = root, fetcher
        self._cancelled: set[str] = set()
        self._closing = threading.Event()
        self._line: list[str] = []      # 차례를 기다리는 묶음
        self._working = False

    def cancel(self, key: str) -> None:
        self._cancelled.add(key)

    def allow(self, key: str) -> None:
        self._cancelled.discard(key)

    def close(self) -> None:
        self._closing.set()

    @Slot(str)
    def get(self, key: str) -> None:
        """하나씩 받는다. 받는 동안 이 스레드의 이벤트 루프가 돌아(fetch) 다음 부탁이 그 사이에 들어올 수 있다."""
        self._line.append(key)
        if self._working:
            return
        self._working = True
        try:
            while self._line:
                self._get(self._line.pop(0))
        finally:
            self._working = False

    def _get(self, key: str) -> None:
        def stop() -> bool:
            return self._closing.is_set() or key in self._cancelled

        chosen = [parts.PARTS[name] for name in BUNDLES[key].parts]
        try:
            if stop():
                raise parts.Stopped
            wanted = [p for p in chosen if parts.state(p, self.root, lambda path, file: parts.intact(path, file, stop)) != parts.READY]
            total, before = sum(p.size for p in wanted), 0
            for part in wanted:
                parts.get(part, self.root, self.fetcher, stop,
                          lambda doing, received, before=before: self.doing.emit(key, doing, before + received, total))
                before += part.size
            result = None
        except parts.Trouble as trouble:
            log.warning("parts were not received (%s: %s)", key, trouble.kind)
            result = trouble
        except parts.Stopped as stopped:
            result = stopped
        except Exception as error:  # noqa: BLE001
            log.exception("receiving parts failed")
            result = parts.explain(error, self.root) if isinstance(error, OSError) else parts.Trouble(
                "unexpected", "예상하지 못한 오류로 받지 못했습니다. 자세한 내용은 설정 폴더의 app.log에 남겼습니다.")
        if key in self._cancelled and not self._closing.is_set():
            for part in chosen:
                parts.discard(part, self.root)
        if not self._closing.is_set():
            self.ended.emit(key, result)

    @Slot()
    def look(self) -> None:
        """받아 둔 파일의 내용을 확인한다. 바뀌지 않은 파일은 한 번만 읽는다."""
        if self._working:
            return
        try:
            for part in parts.PARTS.values():
                parts.state(part, self.root, lambda path, file: parts.intact(path, file, self._closing.is_set))
        except parts.Stopped:
            return
        self.looked.emit()


FOLD = "\u200b"            # 여기서 줄을 바꿔도 된다


class Sources(QLabel):
    """받는 곳과 라이선스. 링크가 있는 글이라 controls.Words를 쓸 수 없다. 긴 주소 때문에 창에 가로 스크롤이 생기지 않게 좁은 데서도 접힌다."""

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), look.px(Words.LEAST)), hint.height())


class Card(QWidget):
    """묶음 하나: 이름과 상태, 쓰임, 크기와 출처, 진행, 알림, 단추."""

    def __init__(self, bundle: Bundle, open_license: Callable[[str], None]):
        super().__init__()
        self.bundle = bundle
        chosen = [parts.PARTS[name] for name in bundle.parts]
        title = heading(bundle.title)
        self.state = QLabel()
        self.state.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head = QHBoxLayout()
        head.addWidget(title, 1)
        head.addWidget(self.state)
        use = Words(bundle.use)
        sizes = QLabel(f"받는 크기 {megabytes(sum(p.size for p in chosen))} · 설치 뒤 {megabytes(sum(p.unpacked for p in chosen))}")
        sizes.setObjectName("sub")
        sizes.setWordWrap(True)
        sources = Sources()
        sources.setObjectName("sub")
        sources.setWordWrap(True)
        # 링크에도 Tab으로 갈 수 있게
        sources.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        sources.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        sources.linkActivated.connect(open_license)
        self.sources = sources
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setAccessibleName(f"{bundle.title} 진행")
        self.note = Copyable(f"{bundle.title} 안내")
        self.get_button = Button("받기")
        self.cancel_button = Button("취소")
        self.read_button = Button()                    # 받은 뒤의 일에 할 것이 있을 때 (NEXT)
        self.read_button.hide()
        self.folder_button = Button("폴더 열기")         # 먼저 치워야 하는 것이 있을 때
        self.folder_button.setAccessibleName(f"{bundle.title} 폴더 열기")
        self.folder_button.hide()
        buttons = Flow(self.get_button, self.cancel_button, self.folder_button, self.read_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, look.GAP, 0, look.PAD)
        layout.setSpacing(6)
        layout.addLayout(head)
        for widget in (use, sizes, sources, self.bar, self.note):
            layout.addWidget(widget)
        layout.addLayout(buttons)

    def paint_with(self, ink: str) -> None:
        self.sources.setText("<br>".join(f"{p.name} · {p.source.replace('/', f'/{FOLD}')} · {p.license} (<a href='{p.key}' style='color: {ink}'>라이선스 보기</a>)"
                                         for p in (parts.PARTS[name] for name in self.bundle.parts)))
        self.sources.setAccessibleName(f"{self.bundle.title}: 받는 곳과 라이선스")

    def show_state(self, state: str, note: str = "", get: str = "", cancel: bool = False, percent: int | None = None, go: str = "",
                   folder: bool = False) -> None:
        """`get`: 받기 단추의 글. 비어 있으면 숨긴다. `percent`: 막대. None이면 숨긴다. `folder`: [폴더 열기]를 보인다."""
        focused = any(button.hasFocus() for button in (self.get_button, self.cancel_button, self.read_button, self.folder_button))
        self.state.setText(state)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        self.get_button.setText(get or "받기")
        self.get_button.setAccessibleName(f"{self.bundle.title} {get}")
        self.cancel_button.setAccessibleName(f"{self.bundle.title} 취소")
        self.get_button.setVisible(bool(get))
        self.cancel_button.setVisible(cancel)
        self.read_button.setText(NEXT.get(go, ""))
        self.read_button.setVisible(bool(go))
        self.folder_button.setVisible(folder)
        self.bar.setVisible(percent is not None)
        self.bar.setValue(percent or 0)
        if focused:          # 누른 단추가 사라져도 키보드의 자리를 잃지 않게
            (self.get_button if get else self.cancel_button if cancel else self.read_button if go else self.sources).setFocus()


class PartsPanel(QWidget):
    changed = Signal()                   # 받는 일이 나아갔거나 끝났다. 검색 창의 묻는 줄이 듣는다
    ready = Signal(str)                  # 묶음을 다 받았다. App이 이어서 할 일을 정하고 tell로 알린다
    go = Signal(str)                     # 받은 뒤의 일에 붙은 단추 (NEXT의 열쇠)
    _get = Signal(str)
    _look = Signal()
    _turned = Signal()                   # 다른 스레드가 쓰기 전에 확인하다 상태가 바뀐 것을 알았다 (parts.listeners)

    def __init__(self, root: Path | None = None, fetcher: Callable = fetch, parent=None):
        super().__init__(parent)
        self.root = root or parts.ROOT
        self.busy: dict[str, tuple[str, int, int]] = {}      # 받는 묶음 → (waiting | receiving | checking | stopping, 받은 바이트, 모두)
        self.notes: dict[str, str] = {}                      # 받지 못한 까닭
        self.folders: dict[str, Path] = {}                   # 그 까닭을 없애려면 열어 볼 폴더
        self.after: dict[str, str] = {}                      # 받은 뒤에 하는 일이 어디까지 됐는지 (App이 바뀔 때마다 알린다)
        self.next = ""
        self._started: dict[str, tuple[float, int]] = {}     # 남은 시간을 재는 기준: 받기 시작한 때와 그때 받은 바이트
        self.ask_both = self._ask_both                       # 테스트가 바꾼다
        self.open_page = lambda url: QDesktopServices.openUrl(QUrl(url))
        self.open_file = lambda path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self.open_folder = opener.open_folder
        self.receiver = Receiver(self.root, fetcher)
        self.thread_ = QThread()
        self.receiver.moveToThread(self.thread_)
        self._get.connect(self.receiver.get)
        self._look.connect(self.receiver.look)
        self.receiver.doing.connect(self._doing)
        self.receiver.ended.connect(self._ended)
        self.receiver.looked.connect(self.refresh)
        self._turned.connect(self.refresh, Qt.ConnectionType.QueuedConnection)
        self._listener = lambda: self._turned.emit()
        parts.listeners.append(self._listener)

        layout = self._layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(heading("따로 받는 부품"))
        layout.addWidget(words("크기가 커서 따로 받습니다. 받기를 눌러야 받습니다.", sub=True))
        layout.addSpacing(look.GAP)
        self.cards = {key: Card(bundle, self.open_license) for key, bundle in BUNDLES.items()}
        for key, card in self.cards.items():
            layout.addWidget(line())
            layout.addWidget(card)
            card.get_button.clicked.connect(lambda _=False, key=key: self.start(key))
            card.cancel_button.clicked.connect(lambda _=False, key=key: self.cancel(key))
            card.folder_button.clicked.connect(lambda _=False, key=key: self.show_folder(key))
            on_press(card.read_button, lambda: self.next, self.go.emit)
        layout.addStretch(1)
        self._hints = QGuiApplication.styleHints()
        self._hints.colorSchemeChanged.connect(self.restyle)
        self.restyle()
        self.refresh()

    def add_above(self, widget: QWidget) -> None:
        """부품보다 위에 둘 설정."""
        self._layout.insertWidget(0, widget)
        self._layout.insertSpacing(1, look.GAP)

    def restyle(self, *_args) -> None:
        for card in self.cards.values():
            card.paint_with(look.current().ink)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.restyle()               # 링크의 색은 글에 적혀 있다: 만든 뒤 보이기 전에 밝기가 바뀌었으면 여기서 맞춘다
        self.refresh()
        if not self.busy and not self.receiver._closing.is_set():
            self._run()
            self._look.emit()

    def _run(self) -> None:
        if not self.thread_.isRunning():
            self.thread_.start(QThread.Priority.LowPriority)

    # 누르기

    def start(self, key: str) -> None:
        """[받기]. 말한 내용 찾기에는 FFmpeg도 있어야 하므로 없으면 함께 받을지 한 번 묻는다."""
        if key in self.busy or self.receiver._closing.is_set():
            return
        wanted = [key]
        if key == "speech" and "media" not in self.busy and not usable_ffmpeg():
            both = self.ask_both()
            if both is None:
                return
            if both:
                wanted = ["media", "speech"]
        for name in wanted:
            self._forget(name)
            self._started.pop(name, None)
            self.receiver.allow(name)
            self.busy[name] = ("waiting", 0, 0)
            self._run()
            self._get.emit(name)
        self.refresh()

    def _ask_both(self) -> bool | None:
        """True: 함께, False: 이것만, None: 받지 않는다."""
        size = ("남은 " if self.begun("media") else "") + self.size_text("media")
        box = QMessageBox(QMessageBox.Icon.NoIcon, "말한 내용 찾기", f"말한 내용을 찾으려면 '영상·녹음 읽기'({size})도 있어야 합니다. "
                          "함께 받을까요?", parent=self.window())
        both = box.addButton("함께 받기", QMessageBox.ButtonRole.AcceptRole)
        only = box.addButton("이것만 받기", QMessageBox.ButtonRole.ActionRole)
        box.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(both)
        box.exec()
        return True if box.clickedButton() is both else False if box.clickedButton() is only else None

    def cancel(self, key: str) -> None:
        """받는 중이면 멈추고, 받다가 멈춰 둔 것이면 버린다. 어느 쪽이든 받던 것은 지운다."""
        self.receiver.cancel(key)
        self._forget(key)
        if key in self.busy:
            self.busy[key] = ("stopping", 0, 0)
        else:
            for name in BUNDLES[key].parts:
                parts.discard(parts.PARTS[name], self.root)
        self.refresh()

    def _forget(self, key: str) -> None:
        self.notes.pop(key, None)
        self.folders.pop(key, None)

    def show_folder(self, key: str) -> None:
        """치워야 할 것이 있는 폴더를 연다. 그사이 없어졌으면 그 위의 폴더."""
        folder = self._folder(key)
        if found := next((place for place in (folder, *folder.parents) if place.is_dir()), None) if folder else None:
            self.open_folder(str(found))

    def _folder(self, key: str) -> Path | None:
        if key in self.notes:
            return self.folders.get(key)
        way = self._in_the_way(key)
        return way.folder if way else None

    def _in_the_way(self, key: str) -> parts.Trouble | None:
        """받기를 누르기 전에 먼저 치워야 하는 것."""
        return next((way for part in self._missing(key) if (way := parts.in_the_way(part, self.root))), None)

    def open_license(self, key: str) -> None:
        """받은 것이나 앱에 든 글이 있으면 그것을, 없으면 배포처의 쪽을 연다."""
        part = parts.PARTS[key]
        kept = [part.home(self.root) / part.license_file] if part.license_file else []
        kept.append(self.root / "licenses" / {"LGPL-3.0": "GNU/LGPL-3.0.txt", "Apache-2.0": "Apache-2.0.txt"}.get(part.license, "-"))
        for path in kept:
            if path.is_dir():
                self.open_folder(str(path))
                return
            if path.is_file():
                self.open_file(path)
                return
        self.open_page(part.license_page)

    # 받는 스레드가 알리는 것

    def _doing(self, key: str, doing: str, received: int, total: int) -> None:
        if key not in self.busy or self.busy[key][0] == "stopping":
            return
        self.busy[key] = (doing, received, total)
        if doing == "receiving":
            self._started.setdefault(key, (time.monotonic(), received))
        self._show(key)

    def _ended(self, key: str, result: object) -> None:
        self.busy.pop(key, None)
        if isinstance(result, parts.Trouble):
            self.notes[key] = result.text
            if result.folder:
                self.folders[key] = result.folder
        self.refresh()
        if result is None:
            self.ready.emit(key)
            self.refresh()

    def tell(self, after: dict[str, str], go: str = "") -> None:
        """받은 뒤에 이어지는 일이 지금 어디까지 됐는지. 받은 묶음에만 보인다. `go`: 영상·녹음에 할 것이 있으면 그 단추 (NEXT의 열쇠)."""
        if (after, go) != (self.after, self.next):
            self.after, self.next = after, go
            self.refresh()

    # 보이기

    def refresh(self) -> None:
        for key in self.cards:
            self._show(key)

    def size_text(self, key: str) -> str:
        """이제 받을 크기. 받아 둔 부품과 받다가 멈춘 만큼은 뺀다."""
        missing = self._missing(key)
        return megabytes(sum(part.size - parts.part_received(part, self.root) for part in missing or [parts.PARTS[name] for name in BUNDLES[key].parts]))

    def begun(self, key: str) -> bool:
        """받다가 멈췄다: 다시 누르면 이어 받는다."""
        return any(parts.part_received(part, self.root) for part in self._missing(key))

    def _missing(self, key: str) -> list[parts.Part]:
        return [part for name in BUNDLES[key].parts if parts.state(part := parts.PARTS[name], self.root) != parts.READY]

    def progress_text(self, key: str) -> str:
        """받는 동안 검색 창에 보일 한 줄."""
        doing, received, total = self.busy[key]
        what = f"'{BUNDLES[key].title}' 부품"
        if doing == "receiving" and total:
            return f"{what}을 받는 중입니다 · {int(100 * received / total)}%{self._left(key, received, total)}"
        return {"checking": f"받은 {what}을 확인하는 중입니다", "stopping": "받기를 멈추는 중입니다"}.get(doing, f"{what}을 받을 차례를 기다리는 중입니다")

    def _show(self, key: str) -> None:
        self._draw(key)
        self.changed.emit()

    def _draw(self, key: str) -> None:
        card, note = self.cards[key], self.notes.get(key, "")
        if key in self.busy:
            doing, received, total = self.busy[key]
            if doing == "receiving":
                percent = int(100 * received / total) if total else 0
                card.show_state(f"받는 중 {percent}%", f"{megabytes(received)} / {megabytes(total)}{self._left(key, received, total)}",
                                cancel=True, percent=percent)
            elif doing == "checking":
                card.show_state("확인 중", "받은 파일이 맞는지 확인하고 있습니다.", cancel=True, percent=int(100 * received / total) if total else 0)
            elif doing == "stopping":
                card.show_state("멈추는 중")
            else:
                card.show_state("차례를 기다리는 중", cancel=True, percent=0)
            return
        chosen = [parts.PARTS[name] for name in BUNDLES[key].parts]
        states = [parts.state(part, self.root) for part in chosen]
        own = chosen_ffmpeg() if key == "media" else ""
        folder = bool(note) and key in self.folders
        if all(state == parts.READY for state in states):
            if own:
                card.show_state("받음", f"환경 변수 {own}으로 정한 FFmpeg를 먼저 쓰고 있습니다. 받은 것을 쓰려면 그 환경 변수를 지우고 "
                                "NoseOut을 다시 켜세요.")
            elif key == "media" and parts.busy(chosen[0], self.root):
                card.show_state("지금은 쓸 수 없음", "다른 프로그램이 이 파일을 쓰고 있습니다. 잠시 뒤에 다시 됩니다.")
            elif key == "media" or usable_ffmpeg():
                card.show_state("사용 중", self.after.get(key, ""), go=self.next if key == "media" else "")
            else:
                card.show_state("받음", "'영상·녹음 읽기'도 받아야 시작합니다.")
        elif key == "media" and usable_ffmpeg():
            card.show_state("사용 중", note or (f"환경 변수 {own}으로 정한 FFmpeg를 쓰고 있습니다. 받아도 그것을 먼저 씁니다." if own else
                                            "이 PC에 따로 있는 FFmpeg를 쓰고 있습니다. 받으면 받은 것을 씁니다."), "받기", folder=folder)
        elif (received := sum(parts.part_received(p, self.root) for p, s in zip(chosen, states) if s != parts.READY)):
            share = int(100 * received / sum(p.size for p, s in zip(chosen, states) if s != parts.READY))
            card.show_state(f"받다가 멈춤 {share}%", note, "이어서 받기", cancel=True, percent=share, folder=folder)
        elif parts.DAMAGED in states:
            way = None if note else self._in_the_way(key)
            card.show_state("손상됨", note or (way.text.replace("다시 누르세요", "[다시 받기]를 누르세요") if way else
                                            "일부 파일이 없어져 쓰지 않습니다. [다시 받기]를 누르면 없는 것을 받아 채웁니다."), "다시 받기",
                            folder=folder or bool(way and way.folder))
        elif parts.READY in states:
            card.show_state("일부만 있음", note, "받기", folder=folder)
        elif key == "media" and media.too_old():
            card.show_state("오래됨", note or (f"환경 변수 {own}으로 정한 FFmpeg가 6.0보다 오래되어 쓸 수 없습니다. 받은 것을 쓰려면 그 환경 변수를 "
                                          "지우고 NoseOut을 다시 켜세요." if own else
                                          "이 PC에 있는 FFmpeg가 6.0보다 오래되어 쓸 수 없습니다. 받으면 받은 것을 씁니다."), "받기", folder=folder)
        else:
            card.show_state("없음", note, "받기", folder=folder)

    def _left(self, key: str, received: int, total: int) -> str:
        began, had = self._started.get(key, (time.monotonic(), received))
        spent = time.monotonic() - began
        if spent < 3 or received <= had:
            return ""
        seconds = (total - received) * spent / (received - had)
        return f" · 약 {seconds / 60:,.0f}분 남음" if seconds >= 90 else " · 1분쯤 남음" if seconds >= 30 else " · 곧 끝남"

    def close_down(self, until: float | None = None) -> bool:
        """앱을 끌 때. 받던 것은 남겨 다음에 이어 받는다. `until`(time.monotonic, 없으면 5초 뒤)까지 끝나면 True."""
        self.receiver.close()
        if self._listener in parts.listeners:
            parts.listeners.remove(self._listener)
        if end_thread(self.thread_, time.monotonic() + 5 if until is None else until):
            return True
        log.warning("receiving parts did not stop in time")
        return False
