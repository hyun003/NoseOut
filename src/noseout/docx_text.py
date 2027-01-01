"""DOCX의 글. 화면에 보이는 지금의 글을 넣는다: 변경 추적으로 넣은 글, 콘텐츠 컨트롤(목차, 서식의 입력 칸) 안의 글, 머리말과 꼬리말까지.
변경 추적에서 지운 글, 메모, 채우지 않은 입력 칸의 안내문, 쪽 번호는 뺀다 (한글 문서와 같은 규칙, hangul.py).

순서는 본문의 문단, 표, 머리말과 꼬리말이다. 표는 한글 문서와 똑같이 짠다: 줄마다 한 줄, 빈 칸이 있는 표는 칸 사이에 |
(extractors.table_lines, hangul._Page)."""

from __future__ import annotations

import re
from typing import Iterator

from docx.oxml.ns import qn

from . import extractors, hangul

_RUN, _PARAGRAPH, _TABLE, _ROW, _CELL = qn("w:r"), qn("w:p"), qn("w:tbl"), qn("w:tr"), qn("w:tc")
_CONTROL = qn("w:sdt")
# 글을 감싸기만 하는 것. 여기에 없는 것(지운 글 w:del, 옮겨 간 자리 w:moveFrom, 메모의 자리)은 들어가지 않는다
_WRAPPERS = {qn(name) for name in ("w:ins", "w:moveTo", "w:hyperlink", "w:smartTag", "w:customXml", "w:fldSimple", "w:dir", "w:bdo")}
_PAGE_NUMBER = re.compile(r"\s*(?:PAGE|NUMPAGES|SECTIONPAGES)\b", re.IGNORECASE)


def read(document) -> str:
    """python-docx로 연 문서의 글."""
    page = hangul._Page()
    lines = _story(document.element.body, page)
    seen = set()
    for element in _margins(document):
        for line in _story(element, page):
            # 구역마다 되풀이되는 줄은 한 번만. 쪽 번호를 빼고 남은 "- -" 같은 줄은 글이 아니다
            if line not in seen and any(map(str.isalnum, line)):
                seen.add(line)
                lines.append(line)
    return "\n".join(lines)


def _inside(element, *tags: str) -> Iterator:
    """바로 아래의 것들. 콘텐츠 컨트롤과 감싸는 것 안도 바로 아래로 본다."""
    for child in element.iterchildren(*tags, _CONTROL, *_WRAPPERS):
        if child.tag in tags:
            yield child
        elif child.tag != _CONTROL:
            yield from _inside(child, *tags)
        elif child.find(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}") is None:       # 안내문("여기를 눌러 입력하세요")이 아닌 글
            for content in child.iterchildren(qn("w:sdtContent")):
                yield from _inside(content, *tags)


def _story(element, page: hangul._Page) -> list[str]:
    """본문이나 머리말 하나의 글: 문단, 그다음 표."""
    lines, tables = [], []
    for child in _inside(element, _PARAGRAPH, _TABLE):
        tables.append(child) if child.tag == _TABLE else lines.append(_text(child))
    for table in tables:
        if page.size > hangul.MAX_CHARS:
            break
        lines += _table(table, page)
    return lines


def _text(paragraph) -> str:
    """문단의 글. 쪽 번호 필드의 값은 Word가 그릴 때 매기므로 뺀다."""
    out, fields = [], []                    # 열린 필드마다 [쪽 번호인가, 값이 시작됐는가]
    for run in _inside(paragraph, _RUN):
        simple = run.getparent()
        if simple.tag == qn("w:fldSimple") and _PAGE_NUMBER.match(simple.get(qn("w:instr")) or ""):
            continue
        for mark in run.iterchildren(qn("w:fldChar"), qn("w:instrText")):
            kind = mark.get(qn("w:fldCharType"))
            if kind == "begin":
                fields.append([False, False])
            elif kind == "end":
                fields[-1:] = []
            elif fields and kind == "separate":
                fields[-1][1] = True
            elif fields and kind is None and not fields[-1][1]:
                fields[-1][0] = fields[-1][0] or _PAGE_NUMBER.match(mark.text or "") is not None
        if not any(number for number, _ in fields):
            out.append(run.text)
    return "".join(out)


def _table(table, page: hangul._Page) -> list[str]:
    cells: list[list] = []                  # [줄, 열, 걸친 줄 수, 걸친 열 수, 글]
    above: dict[int, list] = {}             # 윗줄에서 칸이 시작하는 열 → 그 칸
    for number, row in enumerate(_inside(table, _ROW)):
        now, column = {}, row.grid_before
        for tc in _inside(row, _CELL):
            if page.size > hangul.MAX_CHARS:
                return page._rows([tuple(cell) for cell in cells])
            if tc.vMerge == "continue":
                if column not in above:
                    raise ValueError(f"no cell above the merged one at column {column}")
                cell = above[column]
                cell[2] = number - cell[0] + 1
            else:
                text = "\n".join(_text(p) for p in _inside(tc, _PARAGRAPH)).strip()[:max(0, hangul.MAX_CHARS - page.size)]
                cell = [number, column, 1, min(tc.grid_span, extractors.MAX_TABLE_COLUMNS), text]
                cells.append(cell)
                page.size += len(text) + 16
            now.setdefault(column, cell)
            column += tc.grid_span
        above = now
    return page._rows([tuple(cell) for cell in cells])


def _margins(document) -> Iterator:
    """화면에 나오는 머리말과 꼬리말. 첫 쪽용과 짝수 쪽용은 켰을 때만. 뒤 구역은 앞 구역의 것을 물려받으므로 첫 쪽용은 어느 구역에서든
    켰으면 넣는다."""
    even = document.settings.odd_and_even_pages_header_footer
    first = any(section.titlePg_val for section in document.element.body.iter(qn("w:sectPr")))
    for reference in document.element.body.iter(qn("w:headerReference"), qn("w:footerReference")):
        kind = reference.get(qn("w:type"))
        if kind == "even" and not even or kind == "first" and not first:
            continue
        part = document.part.related_parts.get(reference.get(qn("r:id")))
        if getattr(part, "element", None) is not None:
            yield part.element
