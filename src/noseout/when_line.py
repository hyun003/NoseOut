"""검색 칸 아래 줄의 왼쪽: 검색어에서 날짜와 종류로 알아들은 것을 보이고, 하나씩 빼거나 한 번에 끄고 켠다. 쉼표로 나눠 찾았으면 그것도 알리고, 한 문장으로
찾기로 바꾸고 되돌린다. 그 줄은 늘 있고 높이도 같아서, 입력하는 동안 알아들은 것이 나타났다 사라져도 아래의 목록은 움직이지 않는다."""

from __future__ import annotations

from datetime import datetime
from functools import partial

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from . import keywords, look, when_what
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

    def say(self, word: str, short: str, dropped: bool, returns: bool = True) -> None:
        """`returns`: 빼면 그 낱말이 검색어로 돌아간다. 쉼표로 나눴는데 그 조각에 날짜와 종류뿐이면("작년 영상, 바다, 강아지") 찾을 말이 늘지 않는다."""
        self.word, self.short, self.dropped = word, short, dropped
        self.setText(word)
        self.setAccessibleName(f"{self.what} 조건 {word} {'다시 넣기' if dropped else '빼기'}")
        self.setToolTip(f"{word}: {self.what}로 좁히기" if dropped else f"{word}: {self.what}로 좁히지 않고 {'보통 검색어로 ' if returns else ''}찾기")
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
    switched = Signal()             # 껐거나 켰거나, 하나를 뺐거나, 나누고 잇기를 바꿨다: 같은 검색어로 다시 찾는다

    def __init__(self, button: QPushButton, join: QPushButton):
        """`button`: 끄고 켜는 단추, `join`: 한 문장으로 찾기와 따로 찾기를 오가는 단추 (app.FootButton, app.LineButton)."""
        super().__init__()
        self.setObjectName("when")
        self.button, self.join = button, join
        self.asked = keywords.Asked()                   # 검색어를 알아들은 것. 껐어도 남는다
        self._text = ""                                 # 그 검색어
        self.joined: str | None = None                  # 한 문장으로 찾기로 한 검색어. 다른 말을 치면 다시 나눠 찾는다
        self.off: str | None = None                     # 끈 것 (Reading.key). 같은 날짜와 종류를 말하는 동안 꺼 둔다
        self.dropped: frozenset[str] = frozenset()      # 하나씩 뺀 것: "date", "kind". 검색어를 새로 치면 처음으로 돌아간다
        self.dating = False                             # 이름 목록이 파일 날짜를 아직 채우는 중이다 (services.NameService)
        self.spare = False                              # 아주 작은 화면이다: 자리가 모자라면 `join`을 빼도 '메뉴'에 있다 (tight.Folding)
        self._words = "", ""                            # 줄의 글과, 좁을 때의 짧은 글
        self.label, self.split = OneLine(), OneLine()
        for label in (self.label, self.split):
            label.setObjectName("sub")
        self.parts = {"date": Part("날짜"), "kind": Part("종류")}
        row = QHBoxLayout(self)
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.label)
        for name, part in self.parts.items():
            row.addWidget(part)
            part.clicked.connect(partial(self.drop, name))
        row.addWidget(button)
        row.addWidget(self.split)
        row.addWidget(join)
        row.addStretch(1)
        button.clicked.connect(self.switch)
        join.clicked.connect(self.switch_join)
        self.hide()

    @property
    def heard(self) -> when_what.Reading | None:
        """알아들은 날짜와 종류. 껐어도 남는다."""
        return self.asked.reading

    def _used(self, asked: keywords.Asked, dropped: frozenset[str], text: str) -> tuple[when_what.Reading | None, keywords.Find | None]:
        """이 검색어를 찾는 데 쓸 날짜와 종류, 나눠 찾는 법."""
        reading = asked.reading
        without = next(iter(dropped), "")
        if reading is None or reading.key == self.off or len(dropped) == 2:
            reading = None
        elif without:
            reading = {"date": reading.undated, "kind": reading.unkinded}[without]
        return reading, asked.find(reading is not None, text == self.joined, without)

    @property
    def reading(self) -> when_what.Reading | None:
        """지금 찾는 데 쓰는 날짜와 종류."""
        return self._used(self.asked, self.dropped, self._text)[0]

    @property
    def find(self) -> keywords.Find | None:
        """지금 쉼표로 나눠(또는 한 문장으로 이어) 찾는 법. 쉼표로 나눌 것이 없으면 None."""
        return self._used(self.asked, self.dropped, self._text)[1]

    @property
    def divided(self) -> keywords.Find | None:
        """나누고 잇는 것을 화면에 보일 때만. 찾을 것이 하나뿐이면("올해 영상, 바다") 쉼표 없이 찾을 때와 같은 화면이다."""
        find = self.find
        return None if find is None or find.alone else find

    def means(self, text: str):
        """지금 이 말로 찾으면 쓸 것 모두. 이것이 다르면 말이 같아도 다른 검색이다. 날이 바뀌면 "오늘"은 다른 날이다. 나눠 찾을 것이 없으면
        날짜와 종류뿐이다."""
        return self._whole(keywords.read(text), self.dropped if text == self._text else frozenset(), text)

    @property
    def meant(self):
        """보낸 검색에 쓴 것 모두 (means와 같은 꼴)."""
        return self._whole(self.asked, self.dropped, self._text)

    def _whole(self, asked: keywords.Asked, dropped: frozenset[str], text: str):
        reading, find = self._used(asked, dropped, text)
        return reading if find is None else (reading, find)

    def hear(self, text: str) -> None:
        """새로 찾을 검색어."""
        self.asked = keywords.read(text)
        if text != self._text:
            self._text, self.dropped = text, frozenset()
        if not text or self.heard is not None and self.heard.key != self.off:
            self.off = None
        if text != self.joined:
            self.joined = None
        self._show()

    def start_over(self) -> None:
        """다른 말로 바꿨다: 끄거나 뺀 것, 한 문장으로 찾기로 한 것을 잊는다. 다음에 찾을 때(hear) 보인다."""
        self.off = self.joined = None
        self.dropped = frozenset()

    def stale(self, text: str) -> bool:
        """날이 바뀌어 "어제"가 다른 날이 되었는가."""
        return self.heard is not None and keywords.read(text).reading != self.heard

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

    def switch_join(self, *_args) -> None:
        """나눠 찾기와 한 문장으로 찾기를 오간다."""
        if self.divided is not None:
            self.joined = None if self.joined is not None else self._text
            self._show()
            self.switched.emit()

    def paint_with(self, colors: look.Look) -> None:
        for part in self.parts.values():
            part.colors = colors
            part.update()
        self.fit()                       # 글자 크기도 바뀌었을 수 있다

    def _show(self) -> None:
        find = self.divided
        for widget in (self.label, self.button):
            widget.setVisible(self.heard is not None)
        for widget in (self.split, self.join):
            widget.setVisible(find is not None)
        self._show_heard()
        if find is not None:
            self._show_split(find)
        self.setVisible(self.heard is not None or find is not None)
        self.fit()

    def _show_heard(self) -> None:
        heard = self.heard
        on, apart = self.reading is not None, heard is not None and heard.undated is not None and heard.key != self.off
        if apart:
            self.label.hide()
            asked, one = self.asked, len(self.asked.words) < 2
            self.parts["date"].say(heard.unkinded.label, heard.unkinded.short, "date" in self.dropped, one or asked.undated != asked.words)
            self.parts["kind"].say(heard.kind.label, heard.kind.label, "kind" in self.dropped, one or asked.unkinded != asked.words)
        elif heard is not None and any(part.hasFocus() for part in self.parts.values()):
            self.button.setFocus()
        for part in self.parts.values():
            part.setVisible(apart)
        self.layout().setContentsMargins(0 if apart else 4, 0, 0, 0)         # 단추 안의 빈 곳까지 더하면 글은 같은 자리에서 시작한다
        if heard is None:
            return
        self._words = (heard.label, heard.short) if on else (f"좁히지 않고 찾음: {heard.label}", f"끔: {heard.short}")
        self.button.word = "끄기" if on else "켜기"
        self.button.setAccessibleName(f"{heard.label}로 좁히기 {self.button.word}")
        self.button.updateGeometry()
        self.button.update()

    def _show_split(self, find: keywords.Find) -> None:
        if find.sentence:
            self.split.setText("한 문장으로 찾았습니다")
        else:
            count = keywords.count(len(find.words or find.plain))
            self.split.setText(f"처음 {count}만 따로 찾았습니다" if find.more else f"{count}를 따로 찾았습니다")

    def join_words(self) -> tuple[str, str]:
        """나누고 잇는 단추의 말과 짧은 말."""
        return ("따로 찾기", "따로") if self.divided is not None and self.divided.sentence else ("한 문장으로 찾기", "한 문장")

    def fit(self) -> None:
        """자리가 모자라면 차례로: 나눠 찾았다는 글을 빼고(옆의 단추로도 안다), 단추에 단축키를 적지 않고(그대로 된다), 나누고 잇는 단추의 말을 줄이고, 날짜의
        설명을 뺀다("작년(2026년)"은 "작년"). 그래도 모자라면 아주 작은 화면에서는 나누고 잇는 단추를 '메뉴'로 보내고(`spare`), 글의 뒤를 줄인다. 뺀 설명은
        도구 설명에 있다."""
        heard, find = self.heard, self.divided
        if heard is None and find is None:
            return
        parts = [part for part in self.parts.values() if not part.isHidden()]
        gap, letters = self.layout().spacing(), self.label.fontMetrics()
        full, short = self.join_words()

        def need(said: bool, key: bool, whole: bool, long: bool, joining: bool = True) -> int:
            out = self.layout().contentsMargins().left()
            if heard is not None:
                out += self.button.full_width() if key else self.button.short_width()
                out += sum(part.width_of(part.word if long else part.short) + gap for part in parts) if parts \
                    else letters.horizontalAdvance(self._words[0 if long else 1]) + 2 + gap
            if find is not None:
                out += gap * (heard is not None) + (self.split.sizeHint().width() + gap if said else 0)
                out += self.join.width_of(full if whole else short) if joining else 0
            return out

        steps = ((True,) * 4, (False, True, True, True), (False, False, True, True), (False, False, False, True), (False,) * 4)
        said, key, whole, long = next((step for step in steps if need(*step) <= self.width()), steps[-1])
        joining = not self.spare or need(said, key, whole, long) <= self.width()
        for part in parts:
            if part.brief == long:
                part.brief = not long
                part.updateGeometry()
                part.update()
        self.label.setText(self._words[0 if long else 1], self._words[0])
        if self.button.tight == key:
            self.button.tight = not key
            self.button.updateGeometry()
            self.button.update()
        if find is None:
            return
        if self.join.word != (word := full if whole else short):
            self.join.say(word)
        self.join.setAccessibleName(full)
        self.join.setToolTip("" if said else self.split.text())
        self.split.setVisible(said)
        self.join.setVisible(joining)

    def least(self) -> int:
        """나눠 찾았을 때, 말을 모두 줄여 적어도 단추들이 잘리지 않을 폭. 끄고 켜거나 나누고 이어도 같다: 누른 단추가 그 자리에 있어야 한다."""
        if self.divided is None:
            return 0
        widths = [self.join.width_of("한 문장")]
        if self.heard is not None:
            widths.append(self.button.short_width())
            widths += [part.minimumSizeHint().width() for part in self.parts.values()] if self.heard.undated is not None else [0]
        return self.layout().contentsMargins().left() + sum(widths) + self.layout().spacing() * (len(widths) - 1)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def nothing(self) -> str:
        """날짜와 종류만 말했는데 맞는 파일이 없을 때."""
        both = self.reading is self.heard and self.heard.undated is not None
        return ("위의 ×를 누르면 하나만, '끄기'를 누르면 날짜와 종류를 모두 가리지 않고 찾습니다." if both
                else "위의 '끄기'를 누르면 날짜와 종류를 가리지 않고 찾습니다.")

    def partial(self) -> str:
        """날짜로 좁혔는데 목록의 날짜가 아직 다 차지 않았을 때 묶음 제목에 붙일 말."""
        return "아직 일부(날짜 확인 중)" if self.dating and self.reading is not None and self.reading.dated else ""
