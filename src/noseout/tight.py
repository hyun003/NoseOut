"""작은 화면에 큰 글자: 검색 창에 다 놓을 자리가 없을 때 덜 중요한 것부터 접는다. 찾을 말, 알아들은 날짜와 종류, 첫 결과 한 줄은 늘 남긴다.

0  다 보인다.
1  안내(검색 칸 아래의 알림, 목록 아래의 글과 물음, 진행)를 접는다. 파일 수의 자리에 "안내 2개"를 두고, 누르면 목록의 자리에서 보인다.
2  아래의 단추 줄, 파일 종류, 보기까지 접는다. 그 일은 조건 줄 오른쪽의 '메뉴'에 모으고, 검색 칸의 글자와 단추의 위아래 빈 곳을 줄인다.

쉼표로 나눠 찾았는데 조건 줄이 화면의 폭에 들어가지 않을 때도 2단계다: 한 문장으로 찾기가 '메뉴'에 있다.

몇 단계인지는 화면, 글자 크기, 지금 있는 안내와 조건으로만 정한다. 창의 지금 높이로 정하면 접었다 폈다를 되풀이한다."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QEvent, QObject, QSize
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QLayout, QMenu, QVBoxLayout, QWidget

from . import look, prefs, uses
from .controls import Page, scrolling

ALL, FOLDED, LEAST = range(3)
TOP = {ALL: 13, FOLDED: 13, LEAST: 4}        # 검색 칸 위아래의 빈 곳


def least_of(layout: QLayout, width: int) -> int:
    return layout.totalMinimumHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalMinimumSize().height()


def tall_of(widget: QWidget, width: int) -> int:
    """이 폭에서 내용이 잘리지 않을 가장 낮은 높이."""
    layout = widget.layout()
    if layout is None:
        return max(widget.minimumHeight(), widget.heightForWidth(width) if widget.hasHeightForWidth() else widget.minimumSizeHint().height())
    return least_of(layout, width)


class Notes(Page):
    """접어 둔 안내들. 목록의 자리에서 스크롤해 본다."""

    def __init__(self):
        super().__init__()
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(0)
        self.rows.addStretch(1)
        self.area = scrolling(self)
        self.area.setAccessibleName("안내")
        self.area.hide()


class Folding(QObject):
    """검색 창(SearchWindow)에 붙는다. `menu`: 2단계의 메뉴. 그 끝에 `app_menu`의 항목(설정, 종료 등)을 잇는다."""

    def __init__(self, window):
        super().__init__(window)
        self.window, self.level, self.reading = window, ALL, False
        self.app_menu: QMenu | None = None
        self.menu = QMenu(window)
        self.menu.setAccessibleName("메뉴")
        self._inside: list[QMenu] = []
        self.menu.aboutToShow.connect(self.fill)
        window.more_button.setMenu(self.menu)
        window.note_button.clicked.connect(lambda *_: self.read(not self.reading))
        window.list.viewport().installEventFilter(self)

    def dress(self) -> None:
        self.menu.close()
        uses.flat_menu(self.menu)

    # 무엇을 접을까

    def notes(self) -> list[QWidget]:
        """지금 있는 안내. 접혀 있어도 센다."""
        window = self.window
        return [one for one in (window.notice, window.status, *window.lines) if not one.isHidden()]

    def count(self) -> int:
        notice = self.window.notice
        return sum(notice.count() if one is notice else 1 for one in self.notes())

    def settle(self, width: int, tall: int) -> None:
        """`width`: 창의 폭, `tall`: 제목 표시줄을 뺀 화면의 높이."""
        window = self.window
        top = QFontMetrics(look.font(look.QUERY)).height() + 2 + 2 * TOP[ALL] + 1
        line = look.px(look.BUTTON) + 2 * look.BESIDE + 1
        need = top + line + look.row_height(look.HEAD) + look.row_height(look.ROW) + window.foot_height(width) + 1
        level = LEAST if need > tall or window.line_least() > room(window.screen_area())[0] else FOLDED if need + sum(tall_of(one, width) for one in self.notes()) > tall else ALL
        if level != self.level:
            self._go(level)
        self._tell()

    def _go(self, level: int) -> None:
        window, was, self.level = self.window, self.level, level
        focus = window.focusWidget()
        if bool(was) != bool(level):
            self._move(bool(level))
        least = level == LEAST
        foot = window.open_button.parentWidget()
        for widget in (foot, window.kind_filter, window.view_mode):
            widget.setVisible(not least)
        window.more_button.setVisible(least)
        for widget in (window.when.button, window.when.join, window.parts_button, window.more_button, *window.when.parts.values()):
            widget.low = least
            widget.updateGeometry()
        window.when.spare = least
        window.when.fit()
        around = window.top.contentsMargins()
        window.top.setContentsMargins(around.left(), TOP[level], around.right(), TOP[level])
        if (was == LEAST) != least:
            window.box.setProperty("low", least)         # 검색 칸의 글자도 본문만 하게 한다 (look.sheet)
            window.box.style().unpolish(window.box)
            window.box.style().polish(window.box)
            window.choose_view()
        if not level:
            self.reading = False
            window.show_body()
        if focus is not None and (not focus.isVisibleTo(window) or self.reading and window.views.isAncestorOf(focus)):
            window.box.setFocus()

    def _move(self, fold: bool) -> None:
        """안내를 접는 곳으로 옮기거나 제자리로 돌린다."""
        window = self.window
        page, folded = window.page.layout(), window.notes.rows
        for one in (window.notice, window.status, *window.lines):
            hidden = one.isHidden()
            if fold:
                folded.insertWidget(folded.count() - 1, one)
            else:
                page.insertWidget(1 if one is window.notice else page.count() - 1, one)
            one.setVisible(not hidden)

    def _tell(self) -> None:
        window, count = self.window, self.count() if self.level else 0
        if not count and self.reading:
            self.read(False)
        word = f"안내 {count}개" if count else ""
        if window.note_button.word != word:
            window.note_button.say(word)
        window.note_button.setAccessibleName(f"{word} {'닫기' if self.reading else '보기'}")
        window.note_button.setVisible(bool(count))
        window.count.setVisible(not count)
        picked = window.kind_filter.currentText() if window.kind_filter.currentData() else ""
        word = f"메뉴 · {picked}" if picked else "메뉴"         # 종류를 골라 둔 것을 잊지 않게
        if window.more_button.word != word:
            window.more_button.say(word)

    def read(self, reading: bool) -> bool:
        """접어 둔 안내를 목록의 자리에 보이거나 닫는다. 하던 대로면 False."""
        reading = reading and bool(self.level and self.notes())
        if reading == self.reading:
            return False
        self.reading = reading
        window = self.window
        if reading:
            window.close_recent()
            window.close_preview()
        elif window.notes.area.isAncestorOf(window.focusWidget() or window):
            window.box.setFocus()
        window.show_body()
        window.make_room()
        return True

    # 메뉴

    def fill(self) -> None:
        window, menu = self.window, self.menu
        menu.clear()
        for one in self._inside:
            one.deleteLater()
        self._inside = []
        if self.count():
            menu.addAction("안내 닫기" if self.reading else f"안내 {self.count()}개 보기").triggered.connect(lambda *_: self.read(not self.reading))
        if window.expanded:
            menu.addAction("미리보기 닫기\tEsc").triggered.connect(lambda *_: window.close_preview())
        for button in (window.open_button, window.reveal_button, window.analyze_button):
            if button.isEnabled() and not button.isHidden():
                menu.addAction(button.word + (f"\t{button.key}" if button.key else "")).triggered.connect(lambda *_, button=button: button.click())
        if window.when.divided is not None:
            menu.addAction(window.when.join_words()[0]).triggered.connect(lambda *_: window.when.switch_join())
        if menu.actions():
            menu.addSeparator()
        for choice in (window.kind_filter, window.view_mode):
            if choice is window.view_mode and not window.grid_fits():
                continue
            inside = QMenu(choice.accessibleName(), menu)
            uses.flat_menu(inside)
            for at in range(choice.count()):
                action = inside.addAction(choice.itemText(at))
                action.setCheckable(True)
                action.setChecked(at == choice.currentIndex())
                action.triggered.connect(partial(lambda choice, at, *_: choice.setCurrentIndex(at), choice, at))
            menu.addMenu(inside)
            self._inside.append(inside)
        if self.app_menu is not None:
            menu.addSeparator()
            menu.addActions(self.app_menu.actions())
        uses.fit_menu(menu, QSize(*window.screen_area()[2:]))

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Resize and watched is self.window.list.viewport():
            self.window.show_row()
        return False


def room(area: tuple[int, int, int, int]) -> tuple[int, int]:
    """창이 쓸 수 있는 폭과 높이."""
    return area[2], area[3] - prefs.TITLE_BAR
