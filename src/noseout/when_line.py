"""검색 칸 아래 줄의 왼쪽: 검색어에서 날짜와 종류로 알아들은 것을 보이고, 한 번에 끄고 켠다. 쉼표로 나눠 찾았으면 그것도 알리고, 한 문장으로
찾기로 바꾸고 되돌린다. 그 줄은 늘 있고 높이도 같아서, 입력하는 동안 알아들은 것이 나타났다 사라져도 아래의 목록은 움직이지 않는다."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import keywords, when_what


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
        self._whole = ""

    def text(self) -> str:
        return self._whole

    def setText(self, text: str) -> None:  # noqa: N802
        self._whole = text
        self.setAccessibleName(text)
        self._fit()
        self.updateGeometry()

    def _fit(self) -> None:
        shown = QFontMetrics(self.font()).elidedText(self._whole, Qt.TextElideMode.ElideRight, self.width())
        super().setText(shown)
        self.setToolTip(self._whole if shown != self._whole else "")

    def sizeHint(self) -> QSize:  # noqa: N802
        metrics = QFontMetrics(self.font())
        return QSize(metrics.horizontalAdvance(self._whole) + 2, metrics.height())

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()


class WhenLine(QWidget):
    switched = Signal()             # 껐거나 켰다: 같은 검색어로 다시 찾는다

    def __init__(self, button: QPushButton, join: QPushButton):
        """`button`: 끄고 켜는 단추, `join`: 한 문장으로 찾기와 따로 찾기를 오가는 단추 (app.FootButton)."""
        super().__init__()
        self.setObjectName("when")
        self.button = button
        self.asked = keywords.Asked()                   # 검색어를 알아들은 것. 껐어도 남는다
        self.joined: str | None = None                  # 한 문장으로 찾기로 한 검색어. 다른 말을 치면 다시 나눠 찾는다
        self._text = ""
        self.off: str | None = None                     # 끈 것 (Reading.key). 같은 날짜와 종류를 말하는 동안 꺼 둔다
        self.dating = False                             # 이름 목록이 파일 날짜를 아직 채우는 중이다 (services.NameService)
        self.label, self.split = OneLine(), OneLine()
        for label in (self.label, self.split):
            label.setObjectName("sub")
        self.join = join
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.label)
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

    def _used(self, asked: keywords.Asked, text: str) -> tuple[when_what.Reading | None, keywords.Find | None]:
        """이 검색어를 찾는 데 쓸 날짜와 종류, 나눠 찾는 법."""
        reading = asked.reading if asked.reading is not None and asked.reading.key != self.off else None
        return reading, asked.find(reading is not None, text == self.joined)

    @property
    def reading(self) -> when_what.Reading | None:
        """지금 찾는 데 쓰는 날짜와 종류."""
        return self._used(self.asked, self._text)[0]

    @property
    def find(self) -> keywords.Find | None:
        """지금 쉼표로 나눠(또는 한 문장으로 이어) 찾는 법. 쉼표로 나눌 것이 없으면 None."""
        return self._used(self.asked, self._text)[1]

    @property
    def divided(self) -> keywords.Find | None:
        """나누고 잇는 것을 화면에 보일 때만. 찾을 것이 하나뿐이면("올해 영상, 바다") 쉼표 없이 찾을 때와 같은 화면이다."""
        find = self.find
        return None if find is None or find.alone else find

    def means(self, text: str):
        """지금 이 말로 찾으면 쓸 것 모두. 이것이 다르면 말이 같아도 다른 검색이다. 날이 바뀌면 "오늘"은 다른 날이다. 나눠 찾을 것이 없으면
        날짜와 종류뿐이다."""
        return self._whole(keywords.read(text), text)

    @property
    def meant(self):
        """보낸 검색에 쓴 것 모두 (means와 같은 꼴)."""
        return self._whole(self.asked, self._text)

    def _whole(self, asked: keywords.Asked, text: str):
        reading, find = self._used(asked, text)
        return reading if find is None else (reading, find)

    def hear(self, text: str) -> None:
        """새로 찾을 검색어."""
        self.asked, self._text = keywords.read(text), text
        if not text or self.heard is not None and self.heard.key != self.off:
            self.off = None
        if text != self.joined:
            self.joined = None
        self._show()

    def stale(self, text: str) -> bool:
        """날이 바뀌어 "어제"가 다른 날이 되었는가."""
        return self.heard is not None and keywords.read(text).reading != self.heard

    def switch(self) -> None:
        if self.heard is not None:
            self.off = None if self.off == self.heard.key else self.heard.key
            self._show()
            self.switched.emit()

    def switch_join(self) -> None:
        """나눠 찾기와 한 문장으로 찾기를 오간다."""
        if self.divided is not None:
            self.joined = None if self.joined is not None else self._text
            self._show()
            self.switched.emit()

    def _show(self) -> None:
        find = self.divided
        for widget in (self.label, self.button):
            widget.setVisible(self.heard is not None)
        for widget in (self.split, self.join):
            widget.setVisible(find is not None)
        if find is not None:
            self._show_split(find)
        if self.heard is not None:
            self._show_heard()
        self._fit()
        self.setVisible(self.heard is not None or find is not None)

    def _fit(self) -> None:
        """자리가 모자라면 나눠 찾았다는 글부터 줄인다: 날짜와 종류를 무엇으로 알아들었는지가 먼저이고, 나눠 찾은 것은 옆의 단추로도 안다."""
        find = self.divided
        if find is None:
            return
        words = (("따로 찾기", "따로") if find.sentence else ("한 문장으로 찾기", "한 문장"))
        self.join.say(words[0])
        self.join.setToolTip("")
        self.split.show()
        if self.heard is None:
            return
        gap = self.layout().spacing()
        need = sum(widget.sizeHint().width() + gap for widget in (self.label, self.button, self.join))
        if need + self.split.sizeHint().width() > self.width():
            self.split.hide()
            self.join.setToolTip(self.split.text())
        if need > self.width():
            self.join.say(words[1])
            self.join.setAccessibleName(words[0])

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _show_split(self, find: keywords.Find) -> None:
        if find.sentence:
            self.split.setText("한 문장으로 찾았습니다")
        else:
            count = keywords.count(len(find.words or find.plain))
            self.split.setText(f"처음 {count}만 따로 찾았습니다" if find.more else f"{count}를 따로 찾았습니다")

    def _show_heard(self) -> None:
        on = self.reading is not None
        self.label.setText(self.heard.label if on else f"좁히지 않고 찾음: {self.heard.label}")
        self.button.word = "끄기" if on else "켜기"
        self.button.setAccessibleName(f"{self.heard.label}로 좁히기 {self.button.word}")
        self.button.updateGeometry()
        self.button.update()

    def nothing(self) -> str:
        """날짜와 종류만 말했는데 맞는 파일이 없을 때."""
        return "위의 '끄기'를 누르면 날짜와 종류를 가리지 않고 찾습니다."

    def partial(self) -> str:
        """날짜로 좁혔는데 목록의 날짜가 아직 다 차지 않았을 때 묶음 제목에 붙일 말."""
        return "아직 일부(날짜 확인 중)" if self.dating and self.reading is not None and self.reading.dated else ""
