"""화면의 색과 간격과 글자 크기. 모든 창이 여기 있는 것만 쓴다.

색은 "먹과 노랑"이다. 노랑(found)은 찾은 곳에만 쓴다: 켬·끔, 진행 막대, 알림에는 쓰지 않는다. 마우스를 올리거나 누르거나 쓸 수 없을 때의 색과
고른 줄 안의 선은 같은 색의 밝기만 바꾼 것이다. 바탕과 가까운 것(어두운 화면의 켠 단추와 시간 막대)은 테두리로 가린다.
밝고 어두움은 Qt가 알려 주는 색 구성(Windows 설정 또는 설정 > 일반의 밝기)을 따르고, 고대비에서는 시스템 색을 쓴다.

글자 크기는 Windows의 '텍스트 크기'(접근성, 100~225%)를 따른다. 글자가 들어가는 높이도 함께 커진다(px).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPalette

# 간격과 크기 (화면 배율과 텍스트 크기를 적용하기 전의 px)
PAD = 16                  # 창 가장자리와 내용 사이
GAP = 12                  # 나란히 놓인 것 사이
ROW = 64                  # 결과 한 줄
ROW_SAID = 86             # 받아쓴 문장도 보이는 결과 한 줄
HEAD = 28                 # 묶음 제목 줄, '더 보기' 줄
THUMB = (60, 40)          # 목록의 작은 그림
TILE = (184, 168)         # 격자 한 칸
TILE_PICTURE = (160, 107)
LIST_LEAST = 220          # 미리보기 옆의 목록이 적어도 이만큼 넓다. 화면이 그보다 좁으면 미리보기만 보인다
WORDS_LEAST = 96, 168      # 좁은 창에서 글과 단추를 이 폭까지는 줄이지 않는다. 뒤의 것은 글자가 아무리 커도 넘지 않을 폭: 폭 400의 화면에서 설정에 남는 자리다
PREVIEW_LEAST = 380       # 미리보기를 열 때 창이 적어도 이만큼 넓어진다
BUTTON = 28               # 글자 단추와 고르기 칸의 높이
BESIDE = 2                # 단추가 든 줄의 위아래 빈 곳
CHIP = (46, 24)           # 검색 칸 앞의 캡처: 검색 칸보다 높지 않아 넣고 지워도 아래가 밀리지 않는다
STRIP, STRIP_WIDE = 10, 18    # 시간 막대 높이: 목록, 미리보기
MARK = 4                  # 찾은 곳 표시의 가장 좁은 폭
TEXT, SMALL, QUERY = 14, 12, 20    # 글자 크기: 본문과 파일 이름, 작은 글, 검색 칸과 큰 제목
LARGEST = 2.25            # Windows가 고르게 하는 가장 큰 텍스트 크기


@dataclass(frozen=True)
class Look:
    ground: str           # 바탕
    ink: str              # 글자
    sub: str              # 보조 글자
    line: str             # 옅은 선 (결과 줄 사이, 작은 그림의 테두리)
    edge: str             # 짙은 선 (창의 구역 사이, 입력 칸과 단추의 테두리)
    strip: str            # 시간 막대
    found: str            # 찾은 곳
    found_ink: str
    chosen: str           # 고른 항목, 주된 단추, 켠 단추, 진행 막대
    chosen_ink: str
    chosen_strip: str
    chosen_line: str
    hover: str            # 마우스를 올린 단추의 바탕
    press: str            # 누르는 동안의 바탕
    off: str              # 쓸 수 없는 것의 글자와 테두리
    chosen_hover: str     # 마우스를 올린 주된 단추의 바탕
    grip: str             # 스크롤 손잡이
    strip_edge: str = ""  # 시간 막대의 테두리: 막대와 바탕이 가까운 화면에서만
    found_line: str = ""  # 찾은 말 아래의 선: 색만으로 구별하지 않게 고대비에서만


LIGHT = Look(ground="#F8F9FA", ink="#222831", sub="#5A626D", line="#D6DADE", edge="#5A626D", strip="#393E46",
             found="#FFCE45", found_ink="#222831",
             chosen="#393E46", chosen_ink="#F8F9FA", chosen_strip="#222831", chosen_line="#8C95A1",
             hover="#ECEEF1", press="#D6DADE", off="#6A727D", chosen_hover="#222831", grip="#838C98")
DARK = Look(ground="#222831", ink="#E6E8EA", sub="#AEB5BF", line="#3A414B", edge="#AEB5BF", strip="#4A515C",
            found="#FFD369", found_ink="#222831",
            chosen="#4A515C", chosen_ink="#FFFFFF", chosen_strip="#222831", chosen_line="#AEB5BF",
            hover="#2C333D", press="#3A414B", off="#8A929E", chosen_hover="#5A626D", grip="#7E8793", strip_edge="#7E8793")


def contrast(one: str, other: str) -> float:
    """두 색의 밝기 대비 (WCAG 2: 1~21). 글은 4.5, 큰 글자와 그림은 3보다 커야 한다."""
    def light(name: str) -> float:
        red, green, blue = (part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4
                            for part in (QColor(name).redF(), QColor(name).greenF(), QColor(name).blueF()))
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    low, high = sorted((light(one), light(other)))
    return (high + 0.05) / (low + 0.05)


def on_paper(colors: Look) -> str:
    """PDF의 흰 종이와 검은 글자에 겹칠 찾은 곳의 색. 고대비의 강조색이 짙으면 글자가 묻혀 밝은 화면의 노랑을 쓴다."""
    return colors.found if contrast(colors.found, "#000000") >= 4.5 else LIGHT.found


def system(palette: QPalette) -> Look:
    """고대비: 사용자가 고른 시스템 색만 쓴다. 강조색이 바탕과 가까우면 찾은 곳은 글자색과 바탕색을 뒤집어 표시한다."""
    role = QPalette.ColorRole
    ground, ink, chosen, chosen_ink = (palette.color(r).name() for r in (role.Window, role.WindowText, role.Highlight,
                                                                        role.HighlightedText))
    off = palette.color(QPalette.ColorGroup.Disabled, role.WindowText).name()
    found, found_ink = (chosen, chosen_ink) if contrast(chosen, ground) >= 3 else (ink, ground)
    return Look(ground=ground, ink=ink, sub=ink, line=ink, edge=ink, strip=ground, found=found, found_ink=found_ink, found_line=found_ink,
                chosen=chosen, chosen_ink=chosen_ink, chosen_strip=chosen_ink, chosen_line=chosen_ink, hover=ground, press=ground,
                off=off, chosen_hover=chosen, grip=ink, strip_edge=ink)


def high_contrast() -> bool:
    hints = QGuiApplication.styleHints()
    accessibility = hints.accessibility()      # hints를 붙들지 않으면 PySide가 이 객체를 먼저 지운다
    return accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast


def current() -> Look:
    if high_contrast():
        return system(QGuiApplication.palette())
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


# 글자 크기


def read_text_scale() -> float:
    """Windows 설정 > 접근성 > 텍스트 크기. 읽기만 한다. 테스트가 바꾼다."""
    if sys.platform != "win32":
        return 1.0
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Accessibility") as key:
            value = winreg.QueryValueEx(key, "TextScaleFactor")[0]
        return min(max(int(value), 100), 225) / 100
    except (OSError, TypeError, ValueError):
        return 1.0


_scale: float | None = None


def text_scale() -> float:
    global _scale
    if _scale is None:
        _scale = read_text_scale()
    return _scale


def text_scale_changed() -> bool:
    """Windows의 텍스트 크기를 다시 읽는다. 바뀌었으면 True."""
    global _scale
    before, _scale = _scale, read_text_scale()
    return before is not None and before != _scale


def px(size: float) -> int:
    """글자와 함께 커지는 크기."""
    return round(size * text_scale())


def row_height(size: int) -> int:
    """글자가 든 줄의 높이. 글자 줄만 커지고 위아래의 빈 곳은 그대로다."""
    return max(px(size - 18) + 18, THUMB[1] + 12) if size >= ROW else px(size)


def least() -> int:
    """글과 단추의 가장 좁은 폭."""
    return min(px(WORDS_LEAST[0]), WORDS_LEAST[1])


def button(low: bool = False) -> int:
    """글자 단추의 높이. `low`: 작은 화면이라 위아래의 빈 곳을 줄인다. 그래도 처음의 높이보다 낮아지지는 않는다."""
    return max(BUTTON, QFontMetrics(font(SMALL)).height() + 6) if low else px(BUTTON)


def tile() -> tuple[int, int]:
    """격자 한 칸: 그림은 그대로이고 아래의 글자 두 줄만 커진다."""
    return TILE[0], TILE_PICTURE[1] + 24 + 2 * tile_line()


def tile_line() -> int:
    return px(18)


def frame(painter: QPainter, rect: QRect) -> None:
    """`rect` 안쪽 가장자리에 지금 펜의 색으로 1px 테두리. 선으로 그리면 화면 배율 150%에서 창의 가장자리와 겹친 변이 빠질 수 있어 채워 그린다."""
    ink, x, y, width, height = painter.pen().color(), rect.x(), rect.y(), rect.width(), rect.height()
    for side in ((x, y, width, 1), (x, y + height - 1, width, 1), (x, y, 1, height), (x + width - 1, y, 1, height)):
        painter.fillRect(*side, ink)


def font(size: int = TEXT, bold: bool = False) -> QFont:
    """Windows 기본 글꼴 그대로, 크기만."""
    out = QFont(QGuiApplication.font())
    out.setPixelSize(px(size))
    out.setBold(bold)
    return out


def code_font() -> QFont:
    """코드 미리보기만 고정폭."""
    out = QFont("Consolas")
    out.setStyleHint(QFont.StyleHint.Monospace)
    out.setPixelSize(px(TEXT))
    return out


def sheet(look: Look) -> str:
    """검색 창 안의 위젯에만 건다. 설정 창처럼 이 창을 부모로 두는 다른 창에는 닿지 않게 #page에서 시작한다."""
    return f"""
#page, #page QWidget {{ background: {look.ground}; color: {look.ink}; }}
#page QLabel {{ background: transparent; }}
#page QLineEdit#query {{ border: 0; padding: 0; font-size: {px(QUERY)}px; placeholder-text-color: {look.sub}; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; }}
#page QLineEdit#query[low="true"] {{ font-size: {px(TEXT)}px; }}
#page #sub, #page #status {{ color: {look.sub}; }}
#page #sub, #page #status, #page #jobs QLabel, #page #ask QLabel, #page #update QLabel, #page #notice QLabel {{ font-size: {px(SMALL)}px; }}
#page #top, #page #notice {{ border-bottom: 1px solid {look.edge}; }}
#page #tools {{ border-bottom: 1px solid {look.line}; }}
#page #jobs, #page #status, #page #ask, #page #update {{ border-top: 1px solid {look.line}; }}
#page #jobs QLabel, #page #ask QLabel, #page #update QLabel {{ border: 0; }}
#page #told {{ background: {look.ground}; border-top: 1px solid {look.line}; }}
#page #foot {{ border-top: 1px solid {look.edge}; }}
#page #top QLabel, #page #tools QLabel {{ border: 0; }}
#page QListWidget {{ border: 0; outline: 0; }}
#page QComboBox QAbstractItemView {{ border: 1px solid {look.edge}; background: {look.ground}; color: {look.ink};
    selection-background-color: {look.chosen}; selection-color: {look.chosen_ink}; outline: 0; }}
#page QComboBox QAbstractItemView::item {{ padding: 2px 6px; }}
#page QComboBox QAbstractItemView::item:hover {{ background: {look.line}; color: {look.ink}; }}
#page QComboBox QAbstractItemView::item:selected {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#page #preview {{ border-left: 1px solid {look.edge}; }}
#page #preview QLabel {{ border: 0; }}
#page QPlainTextEdit, #page QTextEdit {{ border: 0; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; }}
#page QPlainTextEdit#path {{ border-top: 1px solid {look.line}; color: {look.sub}; padding: 9px {PAD}px; }}
#page QLabel#plain, #page QPushButton#plain, #page QPushButton#link {{ font-size: {px(TEXT)}px; }}
#page QPushButton#plain {{ border: 1px solid {look.edge}; background: {look.ground}; min-height: {px(BUTTON) - 14}px; padding: 6px 12px; }}
#page QPushButton#plain:hover, #page QPushButton#plain:focus {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#page QPushButton#link {{ border: 1px solid transparent; background: transparent; min-height: {px(BUTTON) - 8}px; padding: 3px 4px; text-align: left; text-decoration: underline; }}
#page QPushButton#link:hover {{ background: {look.hover}; }}
#page QPushButton#link:focus {{ border-color: {look.ink}; }}
#page QPushButton#recent {{ border: 0; background: transparent; min-height: {px(BUTTON) - 4}px; padding: 2px {PAD}px; text-align: left; font-size: {px(TEXT)}px; }}
#page QPushButton#recent:hover {{ background: {look.hover}; }}
#page QPushButton#recent:checked {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#page #line {{ background: {look.line}; }}
#page QPushButton#plain:disabled {{ color: {look.off}; border-color: {look.off}; background: {look.ground}; }}
""" + _scroll_bars("#page", look)


def form_sheet(look: Look) -> str:
    """첫 실행 창과 설정 창(#form)."""
    return f"""
#form, #form QWidget {{ background: {look.ground}; color: {look.ink}; font-size: {px(TEXT)}px; }}
#form QLabel {{ background: transparent; }}
#form QLabel:disabled {{ color: {look.off}; }}
#form QLabel#sub {{ color: {look.sub}; font-size: {px(SMALL)}px; }}
#form QLabel#title {{ font-weight: bold; }}
#form QLabel#large {{ font-size: {px(QUERY)}px; }}
#form #line {{ background: {look.line}; }}
#form #edge {{ background: {look.edge}; }}
#form QPushButton {{ border: 1px solid {look.edge}; background: {look.ground}; min-height: {px(BUTTON) - 12}px; padding: 5px 12px; }}
#form QPushButton:hover {{ background: {look.hover}; }}
#form QPushButton:pressed {{ background: {look.press}; }}
#form QPushButton:focus {{ border: 2px solid {look.ink}; padding: 4px 11px; }}
#form QPushButton:disabled {{ background: {look.ground}; color: {look.off}; border-color: {look.off}; }}
#form QPushButton#main {{ background: {look.chosen}; color: {look.chosen_ink}; border-color: {look.edge}; }}
#form QPushButton#main:hover, #form QPushButton#main:pressed {{ background: {look.chosen_hover}; }}
#form QPushButton#main:focus {{ border-color: {look.ink}; background: {look.chosen_hover}; }}
#form QPushButton#main:disabled {{ background: {look.ground}; color: {look.off}; border-color: {look.off}; }}
#form QPushButton#link, #form QPushButton#fold {{ border: 1px solid transparent; background: transparent; min-height: {px(BUTTON) - 8}px; padding: 3px 4px; text-align: left; }}
#form QPushButton#link {{ text-decoration: underline; }}
#form QPushButton#link:hover, #form QPushButton#fold:hover {{ background: {look.hover}; }}
#form QPushButton#link:focus, #form QPushButton#fold:focus {{ border: 1px solid {look.ink}; padding: 3px 4px; }}
#form QLineEdit {{ border: 1px solid {look.edge}; padding: 4px 6px; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; }}
#form QLineEdit:focus {{ border: 2px solid {look.ink}; padding: 3px 5px; }}
#form QListWidget {{ border: 1px solid {look.edge}; outline: 0; }}
#form QListWidget::item {{ padding: 2px 6px; }}
#form QListWidget::item:hover {{ background: {look.hover}; color: {look.ink}; }}
#form QListWidget::item:selected {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#form QListWidget#nav {{ border: 2px solid {look.ground}; }}
#form QListWidget#nav::item {{ padding: 8px {PAD}px; }}
#form QListWidget#nav[low="true"]::item {{ padding: 8px {PAD // 4}px; }}
#form QPlainTextEdit {{ border: 1px solid {look.edge}; placeholder-text-color: {look.sub}; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; font-size: {px(SMALL)}px; }}
#form QListWidget:focus, #form QListWidget#nav:focus, #form QPlainTextEdit:focus {{ border: 2px solid {look.ink}; }}
#form QTextEdit {{ border: 0; selection-background-color: {look.chosen}; selection-color: {look.chosen_ink}; }}
#form QComboBox QAbstractItemView {{ border: 1px solid {look.edge}; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; outline: 0; }}
#form QComboBox QAbstractItemView::item {{ padding: 4px 6px; }}
#form QComboBox QAbstractItemView::item:selected {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#form QProgressBar {{ border: 1px solid {look.edge}; background: {look.ground}; min-height: 6px; max-height: 6px; }}
#form QProgressBar::chunk {{ background: {look.chosen}; }}
""" + _scroll_bars("#form", look)


def menu_sheet(look: Look, size: int = 0) -> str:
    """결과의 메뉴. #page 밖에 따로 뜨는 창이라 메뉴에 바로 건다. `size`: 글자 크기(px), 없으면 본문과 같다."""
    size = size or px(TEXT)
    return f"""
QMenu {{ background: {look.ground}; color: {look.ink}; border: 1px solid {look.edge}; padding: 4px 0; font-size: {size}px; }}
QMenu QLabel {{ background: transparent; color: {look.sub}; padding: 6px 24px 6px 12px; font-size: {size}px; }}
QMenu::item {{ background: transparent; padding: 6px 24px 6px 12px; }}
QMenu::item:selected {{ background: {look.chosen}; color: {look.chosen_ink}; }}
QMenu::item:disabled {{ color: {look.off}; }}
QMenu::item:disabled:selected {{ background: {look.hover}; color: {look.sub}; }}
QMenu::separator {{ height: 1px; background: {look.line}; margin: 4px 0; }}
"""


def _scroll_bars(root: str, look: Look) -> str:
    return f"""
{root} QScrollBar {{ background: {look.ground}; border: 0; }}
{root} QScrollBar:vertical {{ width: 10px; }}
{root} QScrollBar:horizontal {{ height: 10px; }}
{root} QScrollBar::handle {{ background: {look.grip}; min-height: 28px; min-width: 28px; }}
{root} QScrollBar::handle:hover {{ background: {look.sub}; }}
{root} QScrollBar::add-line, {root} QScrollBar::sub-line {{ width: 0; height: 0; }}
{root} QScrollBar::add-page, {root} QScrollBar::sub-page {{ background: transparent; }}
"""
