"""검색 칸 아래 줄의 왼쪽: 검색어에서 날짜와 종류로 알아들은 것을 보이고, 하나씩 빼거나 한 번에 끄고 켠다. 그 줄은 늘 있고 높이도 같아서, 입력하는 동안
알아들은 것이 나타났다 사라져도 아래의 목록은 움직이지 않는다."""

from __future__ import annotations

from datetime import datetime
from functools import partial

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from . import code as code_files
from . import look, when_what
from .controls import Button


def day(when: float, now: datetime | None = None) -> str:
    """파일의 날짜: "12월 3일", 올해가 아니면 "2025년 12월 3일"."""
    try:
        date, now = datetime.fromtimestamp(when), now or datetime.now()
    except (ValueError, OSError, OverflowError):
        return ""
    return (f"{date.year}년 " if date.year != now.year else "") + f"{date.month}월 {date.day}일"


class OneLine(QLabel):
    """한 줄로만 보이는 글. 자리가 모자라면 뒤를 줄이고, 전체는 도구 설명에 둔다."""

    def __init__(self):
        super().__init__()
        self._whole = self._full = ""

    def text(self) -> str:
        return self._whole

    def setText(self, text: str, full: str = "") -> None:  # noqa: N802
        """`full`: 줄이기 전의 글. 도구 설명과 화면 읽기 프로그램에는 이것을 준다."""
        if (text, full or text) == (self._whole, self._full):
            return
        self._whole, self._full = text, full or text
        self.setAccessibleName(self._full)
        self._fit()
        self.updateGeometry()

    def _fit(self) -> None:
        shown = QFontMetrics(self.font()).elidedText(self._whole, Qt.TextElideMode.ElideRight, self.width())
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else "")

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self.font())
        return QSize(metrics.horizontalAdvance(self._whole) + 2, metrics.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class Part(Button):
    """알아들은 것 하나: "작년(2026년) ×". 누르면 그것만 빼고 그 낱말은 보통 검색어로 찾는다. 뺀 것은 줄을 긋고 "+"를 붙여 두어 다시 넣을 수 있다."""

    SIGN = 7                    # ×와 +의 크기 (글자 크기를 적용하기 전의 px)

    def __init__(self, what: str):
        super().__init__()
        self.what, self.word, self.short, self.dropped, self.colors = what, "", "", False, look.LIGHT
        self.brief = self.low = False       # 자리가 좁아 짧은 말로 적는다, 낮아서 위아래의 빈 곳을 줄인다
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.hide()

    def say(self, word: str, short: str, dropped: bool) -> None:
        self.word, self.short, self.dropped = word, short, dropped
        self.setText(word)
        self.setAccessibleName(f"{self.what} 조건 {word} {'다시 넣기' if dropped else '빼기'}")
        self.setToolTip(f"{word}: {self.what}로 좁히기" if dropped else f"{word}: {self.what}로 좁히지 않고 보통 검색어로 찾기")
        self.updateGeometry()
        self.update()

    def _font(self) -> QFont:
        font = look.font(look.SMALL)
        font.setStrikeOut(self.dropped)
        return font

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.width_of(self.short if self.brief else self.word), look.button(self.low))

    def width_of(self, word: str) -> int:
        return QFontMetrics(self._font()).horizontalAdvance(word) + look.px(self.SIGN) + 15

    def shown(self) -> str:
        """화면에 보이는 글. 짧은 말도 다 들어가지 않으면 뒤를 줄인다."""
        return QFontMetrics(self._font()).elidedText(self.short if self.brief else self.word, Qt.TextElideMode.ElideRight, self.width() - look.px(self.SIGN) - 14)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        """좁으면 글의 뒤를 줄인다. 앞의 두 글자와 누를 표는 늘 보인다: "…"만 남으면 무엇을 빼는 단추인지 알 수 없다."""
        return QSize(min(self.width_of(self.short), self.width_of(self.short[:2] + "…")), look.button(self.low))

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter, font, side = QPainter(self), self._font(), look.px(self.SIGN)
        ink = QColor(self.colors.ink)
        if self.hasFocus():
            painter.setPen(ink)
            look.frame(painter, self.rect())
        painter.setFont(font)
        painter.setPen(ink if self.underMouse() or self.hasFocus() else QColor(self.colors.sub))
        room = QRect(4, 0, self.width() - side - 14, self.height())
        painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, self.shown())
        x, y = self.width() - side - 5, (self.height() - side) // 2
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, not self.dropped)
        if self.dropped:
            painter.drawLine(QPoint(x, y + side // 2), QPoint(x + side, y + side // 2))
            painter.drawLine(QPoint(x + side // 2, y), QPoint(x + side // 2, y + side))
        else:
            painter.drawLine(QPoint(x, y), QPoint(x + side, y + side))
            painter.drawLine(QPoint(x + side, y), QPoint(x, y + side))


class WhenLine(QWidget):
    switched = Signal()             # 껐거나 켰거나 하나를 뺐다: 같은 검색어로 다시 찾는다

    def __init__(self, button: QPushButton):
        """`button`: 끄고 켜는 단추 (app.FootButton)."""
        super().__init__()
        self.setObjectName("when")
        self.button = button
        self.heard: when_what.Reading | None = None     # 알아들은 것. 껐어도 남는다
        self.off: str | None = None                     # 끈 것 (Reading.key). 같은 날짜와 종류를 말하는 동안 꺼 둔다
        self.dropped: frozenset[str] = frozenset()      # 하나씩 뺀 것: "date", "kind". 검색어를 새로 치면 처음으로 돌아간다
        self._text = ""                                 # 그 검색어
        self.dating = False                             # 이름 목록이 파일 날짜를 아직 채우는 중이다 (services.NameService)
        self._words = "", ""                            # 줄의 글과, 좁을 때의 짧은 글
        self.label = OneLine()
        self.label.setObjectName("sub")
        self.parts = {"date": Part("날짜"), "kind": Part("종류")}
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.label)
        for name, part in self.parts.items():
            row.addWidget(part)
            part.clicked.connect(partial(self.drop, name))
        row.addWidget(button)
        row.addStretch(1)
        button.clicked.connect(self.switch)
        self.hide()

    def _fit(self) -> None:
        """자리가 모자라면 차례로: 단추에 단축키를 적지 않고(그대로 된다), 날짜의 설명을 빼고("작년(2026년)"은 "작년"), 그래도 모자라면 글의 뒤를
        줄인다. 뺀 설명은 도구 설명에 있다."""
        if self.heard is None:
            return
        parts = [part for part in self.parts.values() if not part.isHidden()]
        long, short = self._words
        said = sum(part.width_of(part.word) + 4 for part in parts) if parts else self.label.fontMetrics().horizontalAdvance(long) + 10
        tight = self.width() < said + self.button.full_width()
        brief = self.width() < said + self.button.short_width()
        for part in parts:
            if part.brief != brief:
                part.brief = brief
                part.updateGeometry()
                part.update()
        self.label.setText(short if brief and not parts else long, long)
        if tight != self.button.tight:
            self.button.tight = tight
            self.button.updateGeometry()
            self.button.update()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    @property
    def reading(self) -> when_what.Reading | None:
        """지금 찾는 데 쓰는 것."""
        return self._used(self.heard, self.dropped)

    def _used(self, heard: when_what.Reading | None, dropped: frozenset[str]) -> when_what.Reading | None:
        if heard is None or heard.key == self.off or len(dropped) == 2:
            return None
        return heard.undated if "date" in dropped else heard.unkinded if "kind" in dropped else heard

    @staticmethod
    def _read(text: str) -> when_what.Reading | None:
        """코드 검색은 알아듣지 않는다."""
        return when_what.read(text) if text and code_files.query_text(text) is None else None

    def means(self, text: str) -> when_what.Reading | None:
        """지금 이 말로 찾으면 쓸 것. 날이 바뀌면 "오늘"은 다른 날이다."""
        return self._used(self._read(text), self.dropped if text == self._text else frozenset())

    def hear(self, text: str) -> None:
        """새로 찾을 검색어."""
        self.heard = self._read(text)
        if text != self._text:
            self._text, self.dropped = text, frozenset()
        if not text or self.heard is not None and self.heard.key != self.off:
            self.off = None
        self._show()

    def start_over(self) -> None:
        """다른 말로 바꿨다: 끈 것을 잊는다. 다음에 찾을 때(hear) 보인다."""
        self.off = None

    def stale(self, text: str) -> bool:
        """날이 바뀌어 "어제"가 다른 날이 되었는가."""
        return self.heard is not None and self._read(text) != self.heard

    def switch(self) -> None:
        """모두 끄거나, 모두 켠다. 하나만 뺀 채로 누르면 나머지도 끈다."""
        if self.heard is not None:
            self.off = self.heard.key if self.reading is not None else None
            self.dropped = frozenset()
            self._show()
            self.switched.emit()

    def drop(self, name: str, *_args) -> None:
        """"date"나 "kind" 하나만 빼거나 다시 넣는다."""
        if self.heard is not None and self.heard.undated is not None and self.heard.key != self.off:
            self.dropped = self.dropped ^ {name}
            self._show()
            self.switched.emit()

    def paint_with(self, colors: look.Look) -> None:
        for part in self.parts.values():
            part.colors = colors
            part.update()

    def _show(self) -> None:
        if self.heard is None:
            self.hide()
            return
        on, apart = self.reading is not None, self.heard.undated is not None and self.heard.key != self.off
        self.label.setVisible(not apart)
        if apart:
            self.parts["date"].say(self.heard.unkinded.label, self.heard.unkinded.short, "date" in self.dropped)
            self.parts["kind"].say(self.heard.kind.label, self.heard.kind.label, "kind" in self.dropped)
        elif any(part.hasFocus() for part in self.parts.values()):
            self.button.setFocus()
        for part in self.parts.values():
            part.setVisible(apart)
        self.layout().setContentsMargins(0 if apart else 4, 0, 0, 0)         # 단추 안의 빈 곳까지 더하면 글은 같은 자리에서 시작한다
        self._words = (self.heard.label, self.heard.short) if on else (f"좁히지 않고 찾음: {self.heard.label}", f"끔: {self.heard.short}")
        self.button.word = "끄기" if on else "켜기"
        self.button.setAccessibleName(f"{self.heard.label}로 좁히기 {self.button.word}")
        self.button.updateGeometry()
        self.button.update()
        self.show()
        self._fit()

    def nothing(self) -> str:
        """날짜와 종류만 말했는데 맞는 파일이 없을 때."""
        both = self.reading is self.heard and self.heard.undated is not None
        return ("위의 ×를 누르면 하나만, '끄기'를 누르면 날짜와 종류를 모두 가리지 않고 찾습니다." if both
                else "위의 '끄기'를 누르면 날짜와 종류를 가리지 않고 찾습니다.")

    def partial(self) -> str:
        """날짜로 좁혔는데 목록의 날짜가 아직 다 차지 않았을 때 묶음 제목에 붙일 말."""
        return "아직 일부(날짜 확인 중)" if self.dating and self.reading is not None and self.reading.dated else ""
