"""엑셀과 파워포인트에서 읽은 글을 미리보기에 그린다: 시트와 슬라이드마다 이름을 적고, 표는 얇은 선으로 나눈다.

파일을 다시 열지 않고 색인에 담긴 글을 보인다. 찾은 조각이 든 시트나 슬라이드의 처음부터, 앞뒤로 정해진 만큼만 그린다: 수천 줄짜리 표를 모두 그리면 화면이
멈춘다."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtGui import QColor, QFontMetricsF, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument, QTextFrameFormat, QTextLength, QTextTableFormat

from . import look, office, pathkey, stats

BEFORE, AFTER = 20, 60          # 찾은 조각의 앞뒤로 그리는 조각의 수
MAX_COLUMNS = 60                # 이보다 넓은 표는 칸 사이를 띄운 글로 그린다
PADDING = 5                     # 칸의 글과 선 사이
WIDEST = 24                     # 칸의 가장 넓은 폭(글자 크기의 몇 배). 더 긴 글은 칸 안에서 줄을 바꾼다
MORE_ABOVE = "앞부분은 줄였습니다. 모두 보려면 파일을 여세요."
MORE_BELOW = "뒷부분은 줄였습니다. 모두 보려면 파일을 여세요."


@dataclass
class Sheet:
    """시트나 슬라이드 하나에서 보일 줄들."""
    label: str
    lines: list[tuple[int, str]] = field(default_factory=list)       # (조각의 번호, 글)


@dataclass
class Shown:
    sheets: list[Sheet]
    above: bool = False         # 앞에 그리지 않은 것이 있다
    below: bool = False


def read(index: Path | None, path: str, chunk: int) -> Shown:
    """색인에 담긴 글 가운데 `chunk`번째 조각의 둘레. 색인을 읽을 수 없으면 빈 것."""
    if index is None or not stats._wal_ready(index):
        return Shown([])
    try:
        with closing(stats._connect(index)) as db:
            row = pathkey.find(db, "SELECT id, json_extract(info, '$.places') FROM files", path, pathkey.filled(db, "files"))
            if row is None:
                return Shown([])
            total = db.execute("SELECT MAX(loc) FROM segments WHERE file = ? AND kind = 'chunk'", (row[0],)).fetchone()[0] or 0
            pieces = db.execute("""SELECT s.loc, coalesce(fts.original, fts.body) FROM segments s JOIN fts ON fts.rowid = s.id
                                   WHERE s.file = ? AND s.kind = 'chunk' AND s.loc BETWEEN ? AND ? ORDER BY s.loc""",
                                (row[0], chunk - BEFORE, chunk + AFTER)).fetchall()
    except sqlite3.Error:
        return Shown([])
    return arrange([(int(loc), text) for loc, text in pieces], office.listed(row[1]), int(total))


def arrange(pieces: list[tuple[int, str]], places: list, total: int = 0) -> Shown:
    """조각들을 자리마다 모은다. 조각마다 되풀이한 머리글은 한 번만 남긴다."""
    found: list[Sheet] = []
    for number, text in pieces:
        label = office.place_of(places, number) or ""
        fresh = not found or found[-1].label != label
        if fresh:
            found.append(Sheet(label))
        own = office.own_text(text)
        if fresh and found[1:] == [] and "\t" in (head := text[:len(text) - len(own)].strip("\n").rpartition("\n")[2]):
            own = f"{head}\n{own}"          # 시트의 중간부터 그린다: 머리글은 보인다
        found[-1].lines += [(number, line) for line in own.split("\n")]
    return Shown(found, bool(pieces) and pieces[0][0] > 1, bool(pieces) and pieces[-1][0] < total)


def draw(document: QTextDocument, shown: Shown, colors: look.Look) -> dict[int, tuple[int, int]]:
    """문서를 새로 채우고, 조각마다 놓인 자리(처음과 끝)를 돌려준다."""
    document.clear()
    cursor = QTextCursor(document)
    cursor.beginEditBlock()
    sub, ink = QTextCharFormat(), QTextCharFormat()
    sub.setForeground(QColor(colors.sub))
    places: dict[int, tuple[int, int]] = {}

    def line(text: str, style: QTextCharFormat, above: int = 0, height: int = 150) -> None:
        block = QTextBlockFormat()
        block.setTopMargin(above)
        block.setLineHeight(height, QTextBlockFormat.LineHeightTypes.ProportionalHeight.value)
        if cursor.position():
            cursor.insertBlock(block, style)
        else:
            cursor.setBlockFormat(block)
        cursor.insertText(text, style)

    def grow(number: int, start: int) -> None:
        places[number] = (min(start, places.get(number, (start, 0))[0]), cursor.position())

    if shown.above:
        line(MORE_ABOVE, sub)
    for number, sheet in enumerate(shown.sheets):
        if sheet.label:
            line(sheet.label, sub, look.PAD if cursor.position() else 0)
            sheet_start = cursor.position() - len(sheet.label)
        else:
            sheet_start = cursor.position()
        for table, lines in _runs(sheet.lines):
            if table:
                _table(cursor, lines, colors, ink, places)
            else:
                for chunk, text in lines:
                    start = cursor.position()
                    line(text, ink)
                    grow(chunk, start)
        first = sheet.lines[0][0] if sheet.lines else 0
        if first in places:                  # 첫 조각은 이름부터다
            places[first] = (sheet_start, places[first][1])
    if shown.below:
        line(MORE_BELOW, sub, look.PAD)
    cursor.endEditBlock()
    return places


def _runs(lines: list[tuple[int, str]]):
    """(표인가, 줄들). 표의 줄은 탭으로 칸을 나눈 것이다. 표의 가운데에 칸 하나만 있는 줄도 표의 줄이다."""
    at = 0
    tabbed = [i for i, (_, text) in enumerate(lines) if "\t" in text]
    while at < len(lines):
        if "\t" not in lines[at][1]:
            end = next((i for i in tabbed if i >= at), len(lines))
            yield False, lines[at:end]
        else:
            end = at + 1
            while end < len(lines) and ("\t" in lines[end][1] or end + 1 < len(lines) and "\t" in lines[end + 1][1]):
                end += 1
            yield True, lines[at:end]
        at = end


def _table(cursor: QTextCursor, lines: list[tuple[int, str]], colors: look.Look, ink: QTextCharFormat, places: dict[int, tuple[int, int]]) -> None:
    rows = [(chunk, text.split("\t")) for chunk, text in lines]
    columns = max(len(cells) for _, cells in rows)
    if columns > MAX_COLUMNS:
        for chunk, cells in rows:
            start = cursor.position()
            cursor.insertBlock(QTextBlockFormat(), ink)
            cursor.insertText("  ".join(filter(None, cells)), ink)
            places[chunk] = (min(start, places.get(chunk, (start, 0))[0]), cursor.position())
        return
    style = QTextTableFormat()
    style.setBorder(1)
    style.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
    style.setBorderBrush(QColor(colors.line))
    style.setBorderCollapse(True)
    style.setCellSpacing(0)
    style.setCellPadding(PADDING)
    style.setTopMargin(6)
    style.setBottomMargin(6)
    # 폭은 글에 맞춘다: 맡겨 두면 화면에 넣으려고 날짜와 금액의 가운데에서 줄을 바꾼다. 넘치면 옆으로 민다. 찾은 말은 굵으므로 굵은 글로 잰다
    font = cursor.document().defaultFont()
    font.setBold(True)
    metrics = QFontMetricsF(font)
    widths = [0.0] * columns
    for _, cells in rows:
        for column, text in enumerate(cells):
            widths[column] = max(widths[column], metrics.horizontalAdvance(text[:200]))
    most, least = WIDEST * metrics.height() * .75, metrics.height()
    style.setColumnWidthConstraints([QTextLength(QTextLength.Type.FixedLength, min(most, max(least, width)) + 2 * PADDING + 4) for width in widths])
    table = cursor.insertTable(len(rows), columns, style)
    for number, (chunk, cells) in enumerate(rows):
        for column, text in enumerate(cells):
            inside = table.cellAt(number, column).firstCursorPosition()
            if text:
                inside.insertText(text, ink)
        start, end = table.cellAt(number, 0).firstCursorPosition().position(), table.cellAt(number, columns - 1).lastCursorPosition().position()
        places[chunk] = (min(start, places.get(chunk, (start, 0))[0]), end)
    cursor.movePosition(QTextCursor.MoveOperation.End)
