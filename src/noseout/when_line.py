"""검색 칸 아래 줄의 왼쪽: 검색어에서 날짜와 종류로 알아들은 것을 보이고, 한 번에 끄고 켠다. 그 줄은 늘 있고 높이도 같아서, 입력하는 동안
알아들은 것이 나타났다 사라져도 아래의 목록은 움직이지 않는다."""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from . import code as code_files
from . import when_what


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

    def __init__(self, button: QPushButton):
        """`button`: 끄고 켜는 단추 (app.FootButton)."""
        super().__init__()
        self.setObjectName("when")
        self.button = button
        self.heard: when_what.Reading | None = None     # 알아들은 것. 껐어도 남는다
        self.off: str | None = None                     # 끈 것 (Reading.key). 같은 날짜와 종류를 말하는 동안 꺼 둔다
        self.dating = False                             # 이름 목록이 파일 날짜를 아직 채우는 중이다 (services.NameService)
        self.label = OneLine()
        self.label.setObjectName("sub")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.label)
        row.addWidget(button)
        row.addStretch(1)
        button.clicked.connect(self.switch)
        self.hide()

    @property
    def reading(self) -> when_what.Reading | None:
        """지금 찾는 데 쓰는 것."""
        return self.heard if self.heard is not None and self.heard.key != self.off else None

    @staticmethod
    def _read(text: str) -> when_what.Reading | None:
        """코드 검색은 알아듣지 않는다."""
        return when_what.read(text) if text and code_files.query_text(text) is None else None

    def means(self, text: str) -> when_what.Reading | None:
        """지금 이 말로 찾으면 쓸 것. 날이 바뀌면 "오늘"은 다른 날이다."""
        heard = self._read(text)
        return heard if heard is not None and heard.key != self.off else None

    def hear(self, text: str) -> None:
        """새로 찾을 검색어."""
        self.heard = self._read(text)
        if not text or self.heard is not None and self.heard.key != self.off:
            self.off = None
        self._show()

    def stale(self, text: str) -> bool:
        """날이 바뀌어 "어제"가 다른 날이 되었는가."""
        return self.heard is not None and self._read(text) != self.heard

    def switch(self) -> None:
        if self.heard is not None:
            self.off = None if self.off == self.heard.key else self.heard.key
            self._show()
            self.switched.emit()

    def _show(self) -> None:
        if self.heard is None:
            self.hide()
            return
        on = self.reading is not None
        self.label.setText(self.heard.label if on else f"좁히지 않고 찾음: {self.heard.label}")
        self.button.word = "끄기" if on else "켜기"
        self.button.setAccessibleName(f"{self.heard.label}로 좁히기 {self.button.word}")
        self.button.updateGeometry()
        self.button.update()
        self.show()

    def nothing(self) -> str:
        """날짜와 종류만 말했는데 맞는 파일이 없을 때."""
        return "위의 '끄기'를 누르면 날짜와 종류를 가리지 않고 찾습니다."

    def partial(self) -> str:
        """날짜로 좁혔는데 목록의 날짜가 아직 다 차지 않았을 때 묶음 제목에 붙일 말."""
        return "아직 일부(날짜 확인 중)" if self.dating and self.reading is not None and self.reading.dated else ""
