"""DOCX의 글. 화면에 보이는 지금의 글을 넣는다: 변경 추적으로 넣은 글, 콘텐츠 컨트롤(목차, 서식의 입력 칸) 안의 글, 글상자, 각주와 미주,
머리말과 꼬리말까지. 변경 추적에서 지운 글과 표의 줄, 메모, 채우지 않은 입력 칸의 안내문, 쪽 번호는 뺀다 (한글 문서와 같은 규칙, hangul.py).

순서는 본문의 문단, 표, 미주, 머리말과 꼬리말이다. 글상자와 각주는 그것이 달린 문단(표 안의 각주는 표) 바로 뒤에 놓는다. 표는 한글 문서와
똑같이 짠다: 줄마다 한 줄, 빈 칸이 있는 표는 칸 사이에 |, 칸 안의 표는 그 줄들을 따로 (extractors.table_lines, hangul._Page)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterator

from docx.opc.constants import RELATIONSHIP_TYPE
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from lxml.etree import XMLSyntaxError

from . import extractors, hangul

_RUN, _PARAGRAPH, _TABLE, _ROW, _CELL = qn("w:r"), qn("w:p"), qn("w:tbl"), qn("w:tr"), qn("w:tc")
_CONTROL = qn("w:sdt")
# 글을 감싸기만 하는 것. 여기에 없는 것(지운 글 w:del, 옮겨 간 자리 w:moveFrom, 메모의 자리)은 들어가지 않는다
_WRAPPERS = {qn(name) for name in ("w:ins", "w:moveTo", "w:hyperlink", "w:smartTag", "w:customXml", "w:fldSimple", "w:dir", "w:bdo")}
_PAGE_NUMBER = re.compile(r"\s*(?:PAGE|NUMPAGES|SECTIONPAGES)\b", re.IGNORECASE)
_BOX = qn("w:txbxContent")
# 같은 그림을 새 방식과 옛 방식으로 두 번 적은 것. 글상자가 든 쪽 하나만 읽는다
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_EITHER, _WAYS = _MC + "AlternateContent", (_MC + "Choice", _MC + "Fallback")
_DRAWN = (qn("w:drawing"), qn("w:pict"), _EITHER)
_AROUND = (_BOX, *_DRAWN, *_WAYS)
_NOTES = {qn("w:footnoteReference"): RELATIONSHIP_TYPE.FOOTNOTES, qn("w:endnoteReference"): RELATIONSHIP_TYPE.ENDNOTES}


def read(document, cancelled: Callable[[], bool] = lambda: False) -> tuple[str, str | None]:
    """python-docx로 연 문서의 (글, 다 읽지 못한 까닭)."""
    return _Word(document, cancelled).read()


def _on(element) -> bool:
    """켜고 끄는 속성. 있기만 하면 켠 것이고, 값이 0이면 끈 것이다."""
    return element is not None and (element.get(qn("w:val")) or "1").lower() not in ("0", "false", "off")


def _inside(element, *tags: str) -> Iterator:
    """바로 아래의 것들. 콘텐츠 컨트롤과 감싸는 것 안도 바로 아래로 본다."""
    for child in element.iterchildren(*tags, _CONTROL, *_WRAPPERS):
        if child.tag in tags:
            yield child
        elif child.tag != _CONTROL:
            yield from _inside(child, *tags)
        elif not _on(child.find(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}")):       # 안내문("여기를 눌러 입력하세요")이 아닌 글
            for content in child.iterchildren(qn("w:sdtContent")):
                yield from _inside(content, *tags)


@dataclass(slots=True)
class _Around:
    """글상자를 찾는 동안 지금 자리를 감싼 것."""
    element: object
    tag: str
    boxes: list              # 이것이 든 그림의 글상자
    read: bool               # 글을 읽을 쪽이다
    found: bool = False      # 두 번 적은 그림: 앞쪽에 글상자가 있었다


class _Word:
    def __init__(self, document, cancelled: Callable[[], bool]):
        self.document = document
        self.page = hangul._Page(extractors.Budget(hangul.MAX_WORK, cancelled))      # 표를 짜고, 글의 양을 세고, 중지를 본다
        self.depth = 0                                       # 표와 글상자가 겹친 깊이
        self.parts: dict[str, dict[str, object]] = {}        # 각주와 미주: 종류 → 번호 → 아직 읽지 않은 것
        self.boxes: dict[object, list] = {}                  # 그림 → 글상자. 아직 읽지 않은 것
        self.damaged = False                                 # 각주나 미주가 없거나 깨졌다

    def read(self) -> tuple[str, str | None]:
        page = self.page
        lines = self._story(self.document.element.body)
        lines += page.tail
        seen = set()
        for element in _margins(self.document):
            for line in self._story(element):
                # 구역마다 되풀이되는 줄은 한 번만. 쪽 번호를 빼고 남은 "- -" 같은 줄은 글이 아니다
                if line not in seen and any(map(str.isalnum, line)):
                    seen.add(line)
                    lines.append(line)
        return "\n".join(lines), hangul.CUT if page.cut else hangul.DEEP if page.deep else hangul.WIDE if page.wide else hangul.DAMAGED if self.damaged else None

    def _full(self) -> bool:
        """표가 너무 많다. 그만 읽고 그렇다고 알린다."""
        self.page.cut = self.page.cut or self.page.size > hangul.MAX_CHARS
        return self.page.size > hangul.MAX_CHARS

    def _story(self, element) -> list[str]:
        """본문, 머리말, 글상자, 각주 하나의 글: 문단, 그다음 표."""
        lines, tables = [], []
        for child in _inside(element, _PARAGRAPH, _TABLE):
            if child.tag == _TABLE:
                tables.append(child)
            else:
                lines += self._paragraph(child)
                lines += self._notes()
        for table in tables:
            if self._full():
                break
            lines += self._table(table)
            lines += self._notes()
        return lines

    def _notes(self) -> list[str]:
        """여기까지 달린 각주. 표나 글상자 안이면 그것을 다 읽은 뒤에 놓는다."""
        if self.depth:
            return []
        notes, self.page.notes = self.page.notes, []
        return notes

    def _deeper(self, read: Callable[[object], list[str]], element) -> list[str]:
        if self.depth >= hangul.MAX_DEPTH:
            self.page.deep = True
            return []
        self.depth += 1
        try:
            return read(element)
        finally:
            self.depth -= 1

    def _paragraph(self, paragraph) -> list[str]:
        """문단의 글과, 거기 달린 글상자의 글. 쪽 번호 필드의 값은 Word가 그릴 때 매기므로 뺀다."""
        out, fields, boxes = [], [], []         # 열린 필드마다 [쪽 번호인가, 값이 시작됐는가]
        for run in _inside(paragraph, _RUN):
            self.page.budget.owe(1)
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
            for drawn in run.iterchildren(*_DRAWN):
                if drawn not in self.boxes:
                    self._find_boxes(drawn)
                boxes += self.boxes.pop(drawn)
            for reference in run.iterchildren(*_NOTES):
                self._note(reference)
        lines = ["".join(out)]
        for box in boxes:
            lines += [line for line in self._deeper(self._story, box) if line and not line.isspace()]
        return lines

    def _find_boxes(self, top) -> None:
        """`top`과 그 안의 글상자에 든 그림까지, 그림마다 글상자를 한 번에 찾는다. 글상자 안의 글상자는 그 안의 그림의 것이다.
        다른 태그는 lxml이 안에서 건너뛴다. 하나씩 꺼내면 꺼낼 때마다 이름공간의 주소를 다시 펼쳐, 주소의 길이 × 태그의 수만큼 일한다
        (한글 문서가 이름을 펼치지 않는 것과 같은 까닭, extractors.read_xml)."""
        around: list[_Around] = []
        for element in top.iter(*_AROUND):
            self.page.budget.owe(1)
            outer = next(element.iterancestors(*_AROUND), None)
            while around and around[-1].element is not outer:
                around.pop()
            tag, last = element.tag, around[-1] if around else None
            if last is None or last.tag == _BOX:
                here = _Around(element, tag, [], tag in _DRAWN)
                if here.read:
                    self.boxes[element] = here.boxes
            else:
                here = _Around(element, tag, last.boxes, last.read and (last.tag != _EITHER or tag in _WAYS and not last.found))
                if tag == _BOX and here.read:
                    last.boxes.append(element)
                    for entry in reversed(around):            # 이 쪽에 글상자가 있으니 다른 쪽은 읽지 않는다
                        if entry.tag == _BOX or entry.found:
                            break
                        entry.found = entry.tag == _EITHER
            around.append(here)

    def _note(self, reference) -> None:
        kind = _NOTES[reference.tag]
        if kind not in self.parts:
            part = next((rel.target_part for rel in self.document.part.rels.values() if rel.reltype == kind and not rel.is_external), None)
            try:
                # 줄만 그은 것(각주와 본문 사이의 선)은 종류가 적혀 있다
                self.parts[kind] = {} if part is None else {
                    note.get(qn("w:id")): note for note in parse_xml(part.blob) if note.get(qn("w:type")) in (None, "normal")}
                self.damaged = self.damaged or part is None
            except XMLSyntaxError:                # 각주만 깨졌다: 본문은 읽고 그렇게 알린다
                self.parts[kind], self.damaged = {}, True
        note = self.parts[kind].pop(reference.get(qn("w:id")), None)
        if note is not None:
            lines = [line for line in self._deeper(self._story, note) if line and not line.isspace()]
            (self.page.notes if kind == RELATIONSHIP_TYPE.FOOTNOTES else self.page.tail).extend(lines)

    def _table(self, table) -> list[str]:
        page = self.page
        cells: list[list] = []                  # [줄, 열, 걸친 줄 수, 걸친 열 수, 글]
        above: dict[int, list | None] = {}      # 윗줄에서 칸이 시작하는 열 → 그 칸. 지운 줄에서 시작한 칸은 None
        number = 0
        for row in _inside(table, _ROW):
            gone = row.find(f"{qn('w:trPr')}/{qn('w:del')}") is not None        # 변경 추적에서 지운 줄
            now, column = {}, row.grid_before
            for tc in _inside(row, _CELL):
                if self._full():
                    return page._rows([tuple(cell) for cell in cells])
                if tc.vMerge == "continue" and column not in above:
                    raise ValueError(f"no cell above the merged one at column {column}")
                cell = above[column] if tc.vMerge == "continue" else None
                if gone:
                    pass                        # 위에서 이어 온 칸은 이 줄을 건너 아래로 이어진다
                elif cell is not None:
                    cell[2] = number - cell[0] + 1
                else:                           # 이어진 칸이라도 그 시작이 지운 줄이었으면 여기서 시작한다
                    cell = [number, column, 1, min(tc.grid_span, extractors.MAX_TABLE_COLUMNS), self._cell(tc)]
                    cells.append(cell)
                    page.size += 16
                now.setdefault(column, cell)
                column += tc.grid_span
            above = now
            number += not gone
        return page._rows([tuple(cell) for cell in cells])

    def _cell(self, tc) -> str:
        """칸의 글. 칸 안에 여러 줄짜리 표가 있으면 그 줄들이 바깥 표의 칸과 섞이지 않게 앞뒤에서 줄을 바꾼다 (hangul._Page.close)."""
        lines, tabled = [], False
        for child in _inside(tc, _PARAGRAPH, _TABLE):
            if self._full():
                break
            if child.tag == _TABLE:
                block = "\n".join(line for line in self._deeper(self._table, child) if line and not line.isspace())
                tabled = tabled or "\n" in block or "|" in block
            else:
                before = self.page.size
                block = "\n".join(self._paragraph(child))
                inner = self.page.size - before          # 글상자 안의 표는 이미 셌다
                block = block[:max(0, hangul.MAX_CHARS - before)]
                self.page.size += max(0, len(block) - inner)
            lines.append(block)
        text = "\n".join(lines).strip()
        return f"\n{text}\n" if tabled and text else text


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
