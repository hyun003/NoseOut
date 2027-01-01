"""화면의 색과 간격. 색을 바꾸거나 다른 창에 쓸 때 이 파일만 본다(지금은 검색 창만 쓴다).

바탕 F5F7F8, 글자·선·시간 막대·고른 항목 45474B, 찾은 곳 F4CE14(이 용도에만). 옅은 선과 어두운 화면은 이 색의 밝기만 바꾼 것이다.
밝고 어두움은 Qt가 알려 주는 색 구성(Windows 설정 또는 설정 > 화면의 테마)을 따르고, 고대비에서는 시스템 색을 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication, QPalette

# 간격과 크기 (배율을 적용하기 전의 px)
PAD = 16                  # 창 가장자리와 내용 사이
GAP = 12                  # 나란히 놓인 것 사이
ROW = 60                  # 결과 한 줄
ROW_SAID = 80             # 받아쓴 문장도 보이는 결과 한 줄
HEAD = 28                 # 묶음 제목 줄, '더 보기' 줄
THUMB = (60, 40)          # 목록의 작은 그림
TILE = (184, 164)         # 격자 한 칸
TILE_PICTURE = (160, 107)
PREVIEW_LEAST = 380       # 미리보기를 열 때 창이 적어도 이만큼 넓어진다
CHIP = (46, 24)           # 검색 칸 앞의 캡처: 검색 칸보다 높지 않아 넣고 지워도 아래가 밀리지 않는다
STRIP, STRIP_WIDE = 10, 18    # 시간 막대 높이: 목록, 미리보기
MARK = 4                  # 찾은 곳 표시의 가장 좁은 폭
TEXT, SMALL, QUERY = 13, 12, 20    # 글자 크기


@dataclass(frozen=True)
class Look:
    ground: str           # 바탕
    ink: str              # 글자
    sub: str              # 보조 글자
    line: str             # 옅은 선 (결과 줄 사이, 작은 그림의 테두리)
    edge: str             # 짙은 선 (창의 구역 사이)
    strip: str            # 시간 막대
    found: str            # 찾은 곳
    found_ink: str
    chosen: str           # 고른 항목
    chosen_ink: str
    chosen_strip: str
    chosen_line: str
    strip_edge: str = ""  # 시간 막대의 테두리 (고대비에서만)


LIGHT = Look(ground="#F5F7F8", ink="#45474B", sub="#5F6266", line="#D3D8D8", edge="#45474B", strip="#45474B",
             found="#F4CE14", found_ink="#45474B",
             chosen="#45474B", chosen_ink="#F5F7F8", chosen_strip="#27282B", chosen_line="#7B7E83")
DARK = Look(ground="#2D2E31", ink="#F5F7F8", sub="#B8BABD", line="#45474B", edge="#5D6064", strip="#64676C",
            found="#F4CE14", found_ink="#45474B",
            chosen="#55585D", chosen_ink="#F5F7F8", chosen_strip="#27282B", chosen_line="#7B7E83")


def system(palette: QPalette) -> Look:
    """고대비: 사용자가 고른 시스템 색만 쓴다."""
    role = QPalette.ColorRole
    ground, ink, chosen, chosen_ink = (palette.color(r).name() for r in (role.Window, role.WindowText, role.Highlight,
                                                                        role.HighlightedText))
    return Look(ground=ground, ink=ink, sub=ink, line=ink, edge=ink, strip=ground, found=chosen, found_ink=chosen_ink,
                chosen=chosen, chosen_ink=chosen_ink, chosen_strip=chosen_ink, chosen_line=chosen_ink, strip_edge=ink)


def high_contrast() -> bool:
    hints = QGuiApplication.styleHints()
    accessibility = hints.accessibility()      # hints를 붙들지 않으면 PySide가 이 객체를 먼저 지운다
    return accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast


def current() -> Look:
    if high_contrast():
        return system(QGuiApplication.palette())
    dark = QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
    return DARK if dark else LIGHT


def font(size: int = TEXT, bold: bool = False) -> QFont:
    """Windows 기본 글꼴 그대로, 크기만."""
    out = QFont(QGuiApplication.font())
    out.setPixelSize(size)
    out.setBold(bold)
    return out


def code_font() -> QFont:
    """코드 미리보기만 고정폭."""
    out = QFont("Consolas")
    out.setStyleHint(QFont.StyleHint.Monospace)
    out.setPixelSize(TEXT)
    return out


def sheet(look: Look) -> str:
    """검색 창 안의 위젯에만 건다. 설정 창처럼 이 창을 부모로 두는 다른 창에는 닿지 않게 #page에서 시작한다."""
    return f"""
#page, #page QWidget {{ background: {look.ground}; color: {look.ink}; }}
#page QLabel {{ background: transparent; }}
#page QLineEdit#query {{ border: 0; padding: 0; font-size: {QUERY}px; selection-background-color: {look.chosen};
    selection-color: {look.chosen_ink}; }}
#page #sub, #page #status {{ color: {look.sub}; }}
#page #top, #page #notice {{ border-bottom: 1px solid {look.edge}; }}
#page #tools, #page #jobs {{ border-bottom: 1px solid {look.line}; }}
#page #jobs, #page #status, #page #update {{ border-bottom: 0; border-top: 1px solid {look.line}; }}
#page #update QLabel {{ border: 0; }}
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
#page QPushButton#plain {{ border: 1px solid {look.edge}; background: {look.ground}; padding: 6px 12px; }}
#page QPushButton#plain:hover, #page QPushButton#plain:focus {{ background: {look.chosen}; color: {look.chosen_ink}; }}
#page QScrollBar {{ background: {look.ground}; border: 0; }}
#page QScrollBar:vertical {{ width: 10px; }}
#page QScrollBar:horizontal {{ height: 10px; }}
#page QScrollBar::handle {{ background: {look.line}; min-height: 28px; min-width: 28px; }}
#page QScrollBar::handle:hover {{ background: {look.sub}; }}
#page QScrollBar::add-line, #page QScrollBar::sub-line {{ width: 0; height: 0; }}
#page QScrollBar::add-page, #page QScrollBar::sub-page {{ background: transparent; }}
"""
