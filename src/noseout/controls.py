"""설정 창과 첫 실행 창에서 함께 쓰는 것: 켬·끔 단추, 체크, 접는 '고급', 되돌리기 줄, 화면에 맞추기. 색과 크기는 모두 look.py에서 온다."""

from __future__ import annotations

import contextlib
import math
from dataclasses import dataclass
from typing import Callable, Iterable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QAccessibleEvent, QColor, QFontMetrics, QKeySequence, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QKeySequenceEdit, QLabel, QLayout, QLayoutItem, QLineEdit, QListWidget, QPushButton, QScrollArea, QSizePolicy,
                               QStyle, QStyleOptionButton, QStylePainter, QTextEdit, QVBoxLayout, QWidget)

from . import look


def announce(widget: QWidget, text: str) -> None:
    """화면 읽기 프로그램에 `text`를 읽게 한다. 초점은 옮기지 않고, 읽던 것을 끊지 않는다. 그런 프로그램이 없으면 아무 일도 없다."""
    if text:
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, text))


# 화면이 낮거나 배율이 높아도 창이 화면 안에 들어가게 한다: 내용은 스크롤하고 아래 단추는 늘 보인다


class Page(QWidget):
    """스크롤 안의 내용. 자리가 모자랄 때만 스크롤하도록 가장 작은 높이를 알린다(기본값은 목록을 다 펼친 높이다)."""

    def heightForWidth(self, width: int) -> int:
        return self.layout().minimumHeightForWidth(width) if self.layout().hasHeightForWidth() else -1

    def guard_wheel(self) -> None:
        """스크롤하다가 고르기 상자 위를 지나도 값이 바뀌지 않게 한다."""
        for box in self.findChildren(QComboBox):
            box.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel:
            event.ignore()      # 스크롤이 받는다
            return True
        return super().eventFilter(watched, event)


def scrolling(page: Page) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(page)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.viewport().setAutoFillBackground(False)
    page.setAutoFillBackground(False)       # setWidget이 켠다: 창 바탕이 그대로 보이게
    page.guard_wheel()
    return area


def fit_to_screen(window: QWidget, least: tuple[int, int] = (0, 0)) -> None:
    """이미 띄운 창을 제목 표시줄과 테두리까지 작업 영역 안에 넣는다. `least`: 이보다 작게 줄이지 못한다(화면이 더 작으면 화면만큼)."""
    handle = window.windowHandle()
    if handle is None or window.windowState() != Qt.WindowState.WindowNoState:
        return
    area = window.screen().availableGeometry().marginsRemoved(handle.frameMargins())
    if any(least):
        window.setMinimumSize(min(look.px(least[0]), area.width()), min(look.px(least[1]), area.height()))
    now = window.geometry()
    width, height = min(now.width(), area.width()), min(now.height(), area.height())
    x = min(max(now.x(), area.x()), area.x() + area.width() - width)
    y = min(max(now.y(), area.y()), area.y() + area.height() - height)
    if QRect(x, y, width, height) != now:
        window.setGeometry(x, y, width, height)


def say_changed(widget: QWidget) -> None:
    """화면 읽기 프로그램에 이름이나 설명이 바뀌었다고 알린다."""
    QAccessible.updateAccessibility(QAccessibleEvent(widget, QAccessible.Event.DescriptionChanged))


def on_press(button: QPushButton, now: Callable[[], object], act: Callable[[object], object]) -> None:
    """`button`을 누르면 `act(now())`를 부른다. 값은 누르기 시작한 순간의 것이다: 누르고 있는 동안 줄의 내용이 바뀌어도, 손을 뗄 때 바뀐 것이
    실행되지 않는다. 하는 일이 그때그때 바뀌는 단추에 쓴다."""
    held: list = []

    def press() -> None:
        held[:] = [now()]
    button.pressed.connect(press)
    button.clicked.connect(lambda: act(held.pop() if held else now()))


class Check(QCheckBox):
    """네모 체크. Qt의 체크 상자 그대로이고 그리는 것만 다르다: Space로 누르고, 화면 읽기 프로그램은 체크 여부를 읽는다."""

    SIDE = 16

    def __init__(self, *args):
        super().__init__(*args)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)      # 긴 이름은 뒤를 줄인다

    def _side(self) -> int:
        return look.px(self.SIDE)

    def _gap(self) -> int:
        return 9 if self.text() else 0

    def _mark_width(self) -> int:
        return self._side()

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(look.font())
        return QSize(self._mark_width() + self._gap() + metrics.horizontalAdvance(self.text()) + 8, max(look.px(look.BUTTON), metrics.height() + 8))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(min(self.sizeHint().width(), look.least()), self.sizeHint().height())

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def _inks(self) -> tuple[look.Look, QColor, QColor]:
        colors = look.current()
        return colors, QColor(colors.ink if self.isEnabled() else colors.off), QColor(colors.edge if self.isEnabled() else colors.off)

    def _focus(self, painter: QPainter, ink: QColor) -> None:
        if self.hasFocus():
            painter.setPen(QPen(ink, 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            look.frame(painter, self.rect())

    def _write(self, painter: QPainter, x: int, ink: QColor) -> None:
        painter.setFont(look.font())
        painter.setPen(ink)
        room = QRect(x, 0, self.width() - x - 3, self.height())
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         QFontMetrics(look.font()).elidedText(self.text(), Qt.TextElideMode.ElideRight, room.width()))

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        colors, ink, edge = self._inks()
        side = self._side()
        box = QRect(4, (self.height() - side) // 2, side, side)
        on = self.isChecked()
        painter.fillRect(box, QColor((colors.chosen if self.isEnabled() else colors.off) if on else colors.ground))
        painter.setPen(QPen(ink if self.underMouse() and self.isEnabled() else edge, 1))
        look.frame(painter, box)
        if on:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(colors.chosen_ink if self.isEnabled() else colors.ground), max(1.6, side / 9)))
            painter.drawPolyline([QPoint(box.x() + round(side * a), box.y() + round(side * b)) for a, b in ((.24, .52), (.43, .70), (.77, .32))])
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._write(painter, 4 + side + self._gap(), ink)
        self._focus(painter, ink)


class Switch(Check):
    """바로 적용되는 켬·끔. 색과 모양만으로 알리지 않고 '켬', '끔'을 함께 쓴다. 체크 상자와 똑같이 움직이고 읽힌다."""

    def __init__(self, name: str = ""):
        super().__init__()
        self.setAccessibleName(name)
        self._tell()

    def checkStateSet(self) -> None:  # noqa: N802
        """Qt가 상태를 바꿀 때마다 부른다. 신호를 막고 바꿔도(저장된 값을 보일 때) 불리므로 읽히는 말이 늘 지금 상태다."""
        super().checkStateSet()
        self._tell()

    def nextCheckState(self) -> None:  # noqa: N802
        super().nextCheckState()
        self._tell()

    def _tell(self) -> None:
        self.setAccessibleDescription("켬" if self.isChecked() else "끔")
        say_changed(self)

    def _mark_width(self) -> int:
        return self._side() * 2 + 2

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(look.font())
        return QSize(self._mark_width() + 9 + metrics.horizontalAdvance("켬") + 12, max(look.px(look.BUTTON), metrics.height() + 8))

    minimumSizeHint = sizeHint

    def paintEvent(self, _event):  # noqa: N802
        painter = QPainter(self)
        colors, ink, edge = self._inks()
        side, on = self._side(), self.isChecked()
        track = QRect(4, (self.height() - side) // 2, self._mark_width(), side)
        painter.fillRect(track, QColor((colors.chosen if self.isEnabled() else colors.off) if on else colors.ground))
        painter.setPen(QPen(ink if self.underMouse() and self.isEnabled() else edge, 1))      # 바탕과 가까운 어두운 화면에서도 테두리로 보인다
        look.frame(painter, track)
        knob = QRect(track.right() - side + 4 if on else track.x() + 3, track.y() + 3, side - 6, side - 6)
        painter.fillRect(knob, QColor(colors.chosen_ink if on and self.isEnabled() else colors.ground if on else ink.name()))
        painter.setFont(look.font())
        painter.setPen(ink)
        painter.drawText(QRect(track.right() + 9, 0, self.width(), self.height()), Qt.AlignmentFlag.AlignVCenter, "켬" if on else "끔")
        self._focus(painter, ink)


class Button(QPushButton):
    """단추. Space처럼 Enter로도 누른다: 초점이 있는 단추만 눌리고, 다른 칸에서 누른 Enter로는 눌리지 않는다."""

    def __init__(self, text: str = "", name: str = ""):
        super().__init__(text)
        self.setAutoDefault(False)           # 창의 기본 단추가 되면 다른 칸에서 누른 Enter로도 눌린다
        if name:
            self.setAccessibleName(name)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """아주 좁은 창에서는 글의 뒤를 줄인다: 긴 단추 하나 때문에 창에 가로 스크롤이 생기지 않게."""
        hint = self.sizeHint()
        return QSize(min(hint.width(), look.least()), hint.height())

    def shown(self) -> str:
        """지금 폭에 보이는 글."""
        over, metrics = self.sizeHint().width() - self.width(), QFontMetrics(self.font())
        return self.text() if over <= 0 else metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, max(0, metrics.horizontalAdvance(self.text()) - over))

    def paintEvent(self, event) -> None:  # noqa: N802
        if (shown := self.shown()) == self.text():
            super().paintEvent(event)
            return
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = shown
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, option)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
        else:
            super().keyPressEvent(event)


class Link(Button):
    """글자뿐인 단추. 밑줄로 누를 수 있다는 것을 알린다."""

    def __init__(self, text: str, name: str = ""):
        super().__init__(text, name)
        self.setObjectName("link")
        self.setCursor(Qt.CursorShape.PointingHandCursor)


def tab_order(root: QWidget) -> list[QWidget]:
    """Tab으로 보이는 차례(위에서 아래, 왼쪽에서 오른쪽)대로 옮겨 가게 한다. 그냥 두면 만든 차례라, 나중에 위에 끼워 넣은 것이 맨 끝에 온다."""
    found: list[QWidget] = []

    def visit(widget: QWidget) -> None:
        if widget.focusPolicy() & Qt.FocusPolicy.TabFocus:
            found.append(widget)
        if isinstance(widget, QScrollArea):
            visit(widget.widget())
        elif widget.layout() is not None:
            inside(widget.layout())

    def inside(layout: QLayout) -> None:
        for at in range(layout.count()):
            item = layout.itemAt(at)
            if item.widget() is not None:
                visit(item.widget())
            elif item.layout() is not None:
                inside(item.layout())
    visit(root)
    for before, after in zip(found, found[1:]):
        QWidget.setTabOrder(before, after)
    return found


def line() -> QFrame:
    """구역 안의 줄 사이."""
    out = QFrame()
    out.setObjectName("line")
    out.setFixedHeight(1)
    return out


class Words(QLabel):
    """여러 줄로 접히는 글. 낱말 사이에서 접고, 한 줄보다 긴 낱말(공백 없는 폴더 이름, 경로)은 가운데에서 접는다. QLabel은 그런 낱말에 맞춰 스스로
    넓어져 창에 가로 스크롤을 만든다."""

    def __init__(self, text: str = ""):
        self._measured: tuple[tuple[str, str] | None, int] = (None, 0)
        super().__init__(text)
        self.setTextFormat(Qt.TextFormat.PlainText)       # 이름에 든 < > 를 서식으로 읽지 않는다
        self.setWordWrap(True)

    def _room(self, width: int) -> int:
        edges = self.contentsMargins()
        return max(1, width - edges.left() - edges.right() - 2 * self.margin())

    def _lines(self, width: int, mode: QTextOption.WrapMode) -> tuple[list[QTextLayout], float, float]:
        """(문단들, 가장 긴 줄의 폭, 높이). 접힌 줄 끝의 빈칸은 폭에 넣지 않는다."""
        metrics = QFontMetrics(self.font())
        option = QTextOption(Qt.AlignmentFlag.AlignLeft)
        option.setWrapMode(mode)
        out, widest, y = [], 0.0, 0.0
        for paragraph in self.text().split("\n"):
            layout = QTextLayout(paragraph, self.font())
            layout.setTextOption(option)
            layout.beginLayout()
            while (one := layout.createLine()).isValid():
                one.setLineWidth(width)
                one.setPosition(QPointF(0, y))
                y += one.height()
                if one.naturalTextWidth() > width:
                    widest = max(widest, metrics.horizontalAdvance(paragraph[one.textStart():one.textStart() + one.textLength()].rstrip()))
            layout.endLayout()
            out.append(layout)
        return out, widest, y

    def _too_long(self, width: int) -> bool:
        """낱말 사이에서만 접으면 `width`를 넘는 줄이 있는가."""
        room = self._room(width)
        return self.wordWrap() and self._longest() > room and self._lines(room, QTextOption.WrapMode.WordWrap)[1] > room + 0.5

    def _longest(self) -> int:
        """가장 긴 낱말의 폭. 배치하는 동안 폭마다 몇 번씩 묻는 값이라 적어 둔다: 대부분의 글은 이것만으로 접을 필요가 없는 줄 안다."""
        now = self.text(), self.font().key()
        if self._measured[0] != now:
            metrics = QFontMetrics(self.font())
            self._measured = now, max((metrics.horizontalAdvance(word) for word in now[0].split()), default=0)
        return self._measured[1]

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), look.least()), hint.height()) if self.wordWrap() else hint

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(hint.width(), self.heightForWidth(hint.width())) if self._too_long(hint.width()) else hint

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        if not self._too_long(width):
            return super().heightForWidth(width)
        edges = self.contentsMargins()
        tall = self._lines(self._room(width), QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)[2]
        return math.ceil(tall) + edges.top() + edges.bottom() + 2 * self.margin()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._too_long(self.width()):
            super().paintEvent(event)
            return
        room, painter = self.contentsRect().adjusted(self.margin(), self.margin(), -self.margin(), -self.margin()), QPainter(self)
        layouts, _, tall = self._lines(room.width(), QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        painter.setPen(self.palette().color(self.foregroundRole()))
        top = room.y() + (max(0.0, (room.height() - tall) / 2) if self.alignment() & Qt.AlignmentFlag.AlignVCenter else 0.0)
        for layout in layouts:
            layout.draw(painter, QPointF(room.x(), top))


class Copyable(QTextEdit):
    """마우스로 골라 복사하는 글. 여러 줄로 접히고(긴 경로는 가운데에서도) 글만큼 높아진다. 접힌 자리에 다른 글자가 들어가지 않아 복사한 경로를 그대로
    쓸 수 있다."""

    def __init__(self, name: str = ""):
        super().__init__()
        self.setReadOnly(True)
        self.setAcceptRichText(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)
        if name:
            self.setAccessibleName(name)
        self._fit()

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:  # noqa: N802
        if text != self.toPlainText():           # 고른 자리를 까닭 없이 잃지 않게
            self.setPlainText(text)

    def _fit(self, *_args) -> None:
        self.setFixedHeight(max(math.ceil(self.document().size().height()), QFontMetrics(self.font()).height()))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(look.least(), self.minimumHeight())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(look.px(240), self.minimumHeight())

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()                           # 창이 스크롤한다


def words(text: str = "", sub: bool = False, name: str = "") -> Words:
    """여러 줄로 접히는 글."""
    out = Words(text)
    if sub:
        out.setObjectName("sub")
    if name:
        out.setAccessibleName(name)
    return out


def heading(text: str) -> QLabel:
    out = Words(text)
    out.setObjectName("title")
    return out


class Fold(QWidget):
    """가끔 쓰는 것을 접어 둔다. 처음에는 접혀 있다."""

    opened = Signal(bool)

    def __init__(self, title: str = "고급"):
        super().__init__()
        self._title = title
        self.button = Button()
        self.button.setObjectName("fold")
        self.button.setCheckable(True)
        self.button.toggled.connect(self._toggled)
        self.body = QWidget()
        self.inside = QVBoxLayout(self.body)
        self.inside.setContentsMargins(0, 4, 0, 0)
        self.inside.setSpacing(look.GAP)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        layout.addWidget(line())
        layout.addWidget(self.button)
        layout.addWidget(self.body)
        self._toggled(False)

    def _toggled(self, on: bool) -> None:
        self.button.setText(f"{'−' if on else '+'}  {self._title}")
        self.button.setAccessibleName(f"{self._title} {'접기' if on else '펼치기'}")
        self.body.setVisible(on)
        self.opened.emit(on)

    def unfold(self) -> None:
        self.button.setChecked(True)


@dataclass(frozen=True, eq=False)
class Undo:
    """되돌릴 수 있는 일 하나."""
    text: str                                # 무엇을 했는가
    act: Callable[[], bool]                  # 되돌린다. 못 했으면 False
    after: QWidget | None = None             # 모두 되돌린 뒤 키보드의 자리가 갈 곳
    what: object = None                      # 부른 쪽이 알아보는 표
    more: str = ""                           # 덧붙여 알릴 말


def into_view(widget: QWidget) -> None:
    """방금 누른 것의 아래에 나온 글이 화면 밖이면 보이게 민다. 자리는 글이 놓인 뒤에야 정해진다."""
    def move() -> None:
        area = widget.parentWidget()
        while area is not None and not isinstance(area, QScrollArea):
            area = area.parentWidget()
        if area is not None and widget.isVisible():
            area.ensureWidgetVisible(widget, 0, 12)

    QTimer.singleShot(0, widget, move)


class UndoLine(QWidget):
    """방금 한 일을 그 자리에서 되돌린다. 한 일을 쌓아 두고 마지막 것부터 하나씩 되돌리며, 글에는 지금 누르면 돌아올 것이 나온다. 되돌리지 못하면(저장
    실패) 그대로 남아 다시 누를 수 있다. 설정 창을 닫으면 모두 없어진다."""

    def __init__(self):
        super().__init__()
        self.done: list[Undo] = []
        self.text = words()
        self.button = Button("되돌리기")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.text, 1)
        layout.addWidget(self.button)
        on_press(self.button, lambda: self.done[-1] if self.done else None, self._undo)
        self.hide()

    def offer(self, text: str, act: Callable[[], bool], after: QWidget | None = None, what: object = None, more: str = "") -> None:
        self.done.append(Undo(text, act, after, what, more))
        self._show()
        into_view(self)

    def tell(self, text: str) -> None:
        """알리기만 한다. 되돌릴 것이 남아 있으면 그대로 둔다."""
        self._show(text)
        into_view(self)

    def keep(self, wanted: Callable[[Undo], bool]) -> None:
        """더는 되돌릴 것이 아닌 일(다시 넣은 폴더)을 뺀다."""
        left = [one for one in self.done if wanted(one)]
        if left != self.done:
            self.done = left
            self._show()

    def drop(self) -> None:
        self.done = []
        self._show()

    def _show(self, said: str = "") -> None:
        last = self.done[-1] if self.done else None
        text = " ".join(part for part in (last.text, last.more) if part) if last else ""
        if len(self.done) > 1:
            text += f" 되돌리기를 누를 때마다 마지막 것부터 하나씩 돌아옵니다({len(self.done):,}번)."
        self.text.setText("\n".join(part for part in (said, text) if part))
        self.button.setAccessibleName(f"되돌리기: {last.text}" if last else "")
        self.button.setVisible(last is not None)
        self.setVisible(bool(said or last))

    def _undo(self, one: Undo | None) -> None:
        if one is None or not self.done or self.done[-1] is not one:
            return                               # 누르는 사이에 다른 것으로 바뀌었다
        if one.act() is False:
            return
        self.keep(lambda other: other is not one)
        if not self.done and one.after is not None:
            one.after.setFocus()


class GoLine(QWidget):
    """한 줄의 안내와 그 자리에서 누르는 단추들."""

    moving = Signal()            # 이제 줄의 높이가 바뀔 수 있다
    moved = Signal()             # 바꿨다

    def __init__(self, *buttons: QPushButton):
        super().__init__()
        self.text = words()
        self.text.setContentsMargins(0, 3, 0, 3)        # 단추보다 높은 여러 줄의 글도 위의 선에 붙지 않게
        layout = self.row = QVBoxLayout(self)
        layout.setContentsMargins(look.PAD, look.BESIDE, look.PAD - 4, look.BESIDE)
        layout.addLayout(Flow(self.text, *buttons, lead=230))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    @contextlib.contextmanager
    def changing(self):
        """글, 단추, 보이는지를 바꾸는 동안. 검색 창이 그 앞뒤를 보고 고른 결과를 가리지 않게 한다."""
        self.moving.emit()
        yield
        self.layout().invalidate()
        self._keep_room()              # 다음 차례의 이벤트를 기다리면 그사이 한 번 단추의 아래가 잘려 보인다
        self.moved.emit()

    def _keep_room(self) -> None:
        self.setMinimumHeight(self.layout().heightForWidth(self.width()))

    def event(self, event) -> bool:
        """글이 여러 줄이 되면 그만큼 자리를 지킨다: 창이 낮아도 글의 끝이 잘리지 않는다."""
        done = super().event(event)
        if event.type() in (event.Type.Resize, event.Type.LayoutRequest):
            self._keep_room()
        return done


class Keys(QKeySequenceEdit):
    """단축키 칸. 지금 단축키가 다 보이는 폭이고, 단축키나 글자 크기가 바뀌면 따라 바뀐다."""

    def __init__(self, name: str):
        super().__init__()
        self.setMaximumSequenceLength(1)
        self.setAccessibleName(name)
        for inside in self.findChildren(QLineEdit):          # 화면 읽기 프로그램은 안쪽 칸을 읽는다
            inside.setAccessibleName(name)
        self.keySequenceChanged.connect(lambda _: self.updateGeometry())

    def sizeHint(self) -> QSize:  # noqa: N802
        text = self.keySequence().toString(QKeySequence.SequenceFormat.NativeText)
        return QSize(max(look.px(170), QFontMetrics(look.font()).horizontalAdvance(text) + 32), super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(look.least(), super().minimumSizeHint().height())


class Pick(QComboBox):
    """고르기 칸. 스타일시트를 걸면 화살표가 사라져 직접 그린다. 움직임과 읽히는 말은 Qt의 고르기 칸 그대로다."""

    def __init__(self, name: str, choices: Iterable[tuple[str, object]] = ()):
        super().__init__()
        self.setAccessibleName(name)
        for label, value in choices:
            self.addItem(label, value)

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(look.font())
        widest = max((metrics.horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        return QSize(widest + look.px(8) + 34, max(look.px(look.BUTTON), metrics.height() + 12))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(min(self.sizeHint().width(), look.least()), self.sizeHint().height())

    def paintEvent(self, _event):  # noqa: N802
        painter, colors = QPainter(self), look.current()
        ink = QColor(colors.ink if self.isEnabled() else colors.off)
        painter.fillRect(self.rect(), QColor(colors.hover if self.underMouse() and self.isEnabled() else colors.ground))
        painter.setPen(QPen(ink if self.hasFocus() else QColor(colors.edge if self.isEnabled() else colors.off), 1))
        look.frame(painter, self.rect())
        if self.hasFocus():
            look.frame(painter, self.rect().adjusted(1, 1, -1, -1))
        painter.setFont(look.font())
        painter.setPen(ink)
        room = self.rect().adjusted(9, 0, -24, 0)
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, QFontMetrics(look.font()).elidedText(self.currentText(), Qt.TextElideMode.ElideRight, room.width()))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        x, y = self.width() - 18, self.height() // 2 - 2
        painter.drawPolyline([QPoint(x, y), QPoint(x + 4, y + 4), QPoint(x + 8, y)])


class PathList(QListWidget):
    """폴더나 파일의 목록. 든 만큼 높아지고 MOST줄이 넘으면 안에서 스크롤한다. 긴 경로는 가운데를 줄이고, 비었으면 그렇다고 쓴다."""

    MOST = 6
    remove = Signal()           # Delete 키

    def __init__(self, name: str, nothing: str):
        super().__init__()
        self.setAccessibleName(name)
        self.nothing = nothing
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setUniformItemSizes(True)
        for signal in (self.model().rowsInserted, self.model().rowsRemoved, self.model().modelReset):
            signal.connect(self.fit)
        self.fit()

    def paths(self) -> list[str]:
        return [self.item(i).text() for i in range(self.count())]

    def show_paths(self, paths: Iterable[str]) -> None:
        chosen = self.currentItem().text() if self.currentItem() is not None else None
        self.clear()
        for path in paths:
            self.add(path)
            if path == chosen:
                self.setCurrentRow(self.count() - 1)

    def add(self, path: str) -> None:
        self.addItem(path)
        self.item(self.count() - 1).setToolTip(path)

    def fit(self, *_args) -> None:
        row = max(self.sizeHintForRow(0), QFontMetrics(look.font()).height() + 8)
        self.setFixedHeight(row * min(max(self.count(), 1), self.MOST) + 4)       # 초점이 오면 테두리가 2px가 된다
        self.setAccessibleDescription("" if self.count() else self.nothing)
        self.viewport().update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.fit()               # 보이기 전에는 스타일시트의 글자 크기와 간격을 모른다

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Delete:
            self.remove.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self.count():
            painter = QPainter(self.viewport())
            painter.setFont(look.font())
            painter.setPen(QColor(look.current().sub))
            painter.drawText(self.viewport().rect().adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter, self.nothing)


class Beside(Words):
    """이름의 오른쪽에 붙는 짧은 글(상태, 센 수). 자리가 있으면 한 줄로 두고, 모자랄 때만 접는다."""

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics, lines = QFontMetrics(self.font()), self.text().split("\n")
        return QSize(max(metrics.horizontalAdvance(one) for one in lines) + 2, max(metrics.height(), super().heightForWidth(100_000)))


class Flow(QLayout):
    """단추들을 왼쪽부터 놓고, 자리가 모자라면 다음 줄로 넘긴다(큰 글자, 좁은 창). `lead`가 있으면 첫째 것이 남는 폭을 모두 쓰고 나머지는 오른쪽에
    붙는다. 그렇게 했을 때 첫째 것이 `lead`보다 좁아지면 첫째 것만 한 줄에 두고 나머지를 그 아래에 놓는다. `right`는 오른쪽 끝에 붙일 것들이고, 모두 한
    줄에 들어갈 때만 그렇게 한다. 그때의 높이는 쓰는 쪽이 정한다(SearchWindow.make_room): 늘 있는 줄이 폭에 따라 높이가 바뀐다고 하면 Qt가 창의 가장 작은
    높이를 한 박자 늦게 고친다."""

    def __init__(self, *items: QWidget, lead: int = 0, right: tuple[QWidget, ...] = ()):
        super().__init__()
        self._items: list[QLayoutItem] = []
        self.lead, self.right = lead, right
        self.setSpacing(8)
        self.setContentsMargins(0, 0, 0, 0)
        for item in (*items, *right):
            self.addWidget(item)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, at: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[at] if 0 <= at < len(self._items) else None

    def takeAt(self, at: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(at) if 0 <= at < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return not self.right

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, room: QRect) -> None:  # noqa: N802
        super().setGeometry(room)
        self._place(room, True)

    def _shown(self) -> list[QLayoutItem]:
        return [item for item in self._items if not item.isEmpty()]

    def sizeHint(self) -> QSize:  # noqa: N802
        hints = [item.sizeHint() for item in self._shown()]
        return QSize(sum(hint.width() for hint in hints) + 8 * max(0, len(hints) - 1), max((hint.height() for hint in hints), default=0))

    def minimumSize(self) -> QSize:  # noqa: N802
        """단추는 Qt가 글이 다 보이는 폭을 가장 좁은 폭으로 치지만, 여기서는 그보다 좁은 자리면 글을 줄여 넣는다(_place)."""
        least = [item.minimumSize() for item in self._shown()]
        widths = [min(one.width(), item.widget().minimumSizeHint().width()) if isinstance(item.widget(), Button) else one.width()
                  for one, item in zip(least, self._shown())]
        return QSize(max(widths, default=0), max((one.height() for one in least), default=0))

    def _place(self, room: QRect, move: bool) -> int:
        items, y = self._shown(), room.y()
        if self.lead and items:
            first, rest = items[0], items[1:]
            beside = sum(item.sizeHint().width() + 8 for item in rest)
            left = room.width() - beside
            together = not rest or left >= min(look.px(self.lead), first.sizeHint().width())
            width = left if together else room.width()
            tall = first.heightForWidth(width) if first.hasHeightForWidth() else first.sizeHint().height()
            if together:
                tall = max(tall, max((item.sizeHint().height() for item in rest), default=0))
            if move:
                first.setGeometry(QRect(room.x(), y, width, tall))
            if together:
                x = room.x() + left + 8
                for item in rest:
                    hint = item.sizeHint()
                    if move:
                        item.setGeometry(QRect(QPoint(x, y + (tall - hint.height()) // 2), hint))
                    x += hint.width() + 8
                return tall
            y += tall + 6
            items = rest
        x, row = room.x(), 0
        spare = max(0, room.width() - self.sizeHint().width()) if self.right else 0
        for item in items:
            if spare and item.widget() in self.right:
                x, spare = x + spare, 0
            hint = item.sizeHint()
            width = min(hint.width(), room.width())
            if x > room.x() and x + width > room.x() + room.width():
                x, y, row = room.x(), y + row + 6, 0
            tall = item.heightForWidth(width) if width < hint.width() and item.hasHeightForWidth() else hint.height()
            if move:
                item.setGeometry(QRect(x, y, width, tall))
            x, row = x + width + 8, max(row, tall)
        return y + row - room.y()


class Facts(QLayout):
    """이름과 값의 줄들. 이름은 가장 긴 것에 맞춰 세로로 줄을 맞춘다. 값의 자리가 `LEAST`보다 좁아지면(큰 글자, 좁은 창) 값을 이름 아래에 둔다."""

    LEAST = 180

    def __init__(self):
        super().__init__()
        self._items: list[QLayoutItem] = []
        self.setSpacing(8)
        self.setContentsMargins(0, 0, 0, 0)

    def add(self, name: QWidget, value: QWidget) -> None:
        self.addWidget(name)
        self.addWidget(value)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, at: int) -> QLayoutItem | None:  # noqa: N802
        return self._items[at] if 0 <= at < len(self._items) else None

    def takeAt(self, at: int) -> QLayoutItem | None:  # noqa: N802
        return self._items.pop(at) if 0 <= at < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:  # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, room: QRect) -> None:  # noqa: N802
        super().setGeometry(room)
        self._place(room, True)

    def sizeHint(self) -> QSize:  # noqa: N802
        names, values = self._items[::2], self._items[1::2]
        return QSize(self._names() + look.GAP + max((value.sizeHint().width() for value in values), default=0),
                     sum(max(name.sizeHint().height(), value.sizeHint().height()) + 8 for name, value in zip(names, values)))

    def minimumSize(self) -> QSize:  # noqa: N802
        return QSize(max((item.minimumSize().width() for item in self._items), default=0), 0)

    def _names(self) -> int:
        return max((name.sizeHint().width() for name in self._items[::2]), default=0)

    def _place(self, room: QRect, move: bool) -> int:
        column, y = self._names() + look.GAP, room.y()
        beside = room.width() - column >= look.px(self.LEAST)
        for name, value in zip(self._items[::2], self._items[1::2]):
            width = room.width() - column if beside else room.width()
            said, tall = name.heightForWidth(room.width()) if name.hasHeightForWidth() and not beside else name.sizeHint().height(), value.sizeHint().height()
            if move:
                name.setGeometry(QRect(room.x(), y, column - look.GAP if beside else room.width(), said))
                value.setGeometry(QRect(room.x() + (column if beside else 0), y + (0 if beside else said + 2), width, tall))
            y += (max(said, tall) if beside else said + 2 + tall) + 8
        return max(0, y - 8 - room.y())


class Row(QWidget):
    """설정 한 줄: 왼쪽에 이름, 오른쪽에 고르는 것, 아래에 한 줄 설명과 안 된 까닭."""

    def __init__(self, title: str, *controls: QWidget, note: QLabel | str = ""):
        super().__init__()
        self.title = words(title)
        self.note = note if isinstance(note, QLabel) else words(note, sub=True)
        if not self.note.text():
            self.note.hide()        # 아직 붙은 곳이 없다: 여기서 보이라고 하면 저 혼자 창이 되었다 사라진다
        self.problem = words()
        self.problem.hide()
        top = Flow(self.title, *controls, lead=150)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 7, 0, 7)
        layout.setSpacing(3)
        layout.addLayout(top)
        layout.addWidget(self.note)
        layout.addWidget(self.problem)

    def say(self, text: str) -> None:
        self.note.setText(text)
        self.note.setVisible(bool(text))

    def trouble(self, text: str | None) -> None:
        """바꾸지 못했다. 값은 이미 되돌렸고, 까닭을 그 자리에 쓴다."""
        self.problem.setText(text or "")
        self.problem.setVisible(bool(text))


def buttons(*items: QWidget) -> Flow:
    return Flow(*items)


def button(text: str, name: str = "") -> Button:
    return Button(text, name)
