"""시험용 엑셀과 파워포인트 문서를 코드로 만든다: 글을 읽는 데 필요한 부분만 적은 ZIP이다. openpyxl이나 Office가 없어도 된다."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DRAWING = "http://schemas.openxmlformats.org/drawingml/2006/main"
SHOW = "http://schemas.openxmlformats.org/presentationml/2006/main"
CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
DIAGRAM = "http://schemas.openxmlformats.org/drawingml/2006/diagram"


def pack(path: Path, parts: dict[str, str | bytes], method: int = zipfile.ZIP_DEFLATED) -> Path:
    with zipfile.ZipFile(path, "w", method) as archive:
        for name, data in parts.items():
            archive.writestr(name, data)
    return path


def relations(items: dict[str, tuple[str, str]], external: bool = False) -> str:
    """번호 → (종류, 가리키는 곳)."""
    mode = ' TargetMode="External"' if external else ""
    return "<Relationships>" + "".join(f'<Relationship Id="{key}" Type="{OFFICE}/{kind}" Target={quoteattr(target)}{mode}/>'
                                       for key, (kind, target) in items.items()) + "</Relationships>"


# 엑셀


@dataclass
class Styled:
    """표시 형식이 있는 숫자."""
    value: float
    code: str


@dataclass
class Formula:
    text: str
    result: object


@dataclass
class Inline:
    text: str


@dataclass
class Sheet:
    name: str
    rows: list[list] = field(default_factory=list)
    state: str = "visible"
    merged: list[str] = field(default_factory=list)
    frozen: int = 0
    notes: dict[str, str] = field(default_factory=dict)          # 칸 → 메모
    threads: list[tuple[str, str]] = field(default_factory=list)
    xml: str | None = None                                       # <sheetData>를 직접 적는다


def column(number: int) -> str:
    name = ""
    while number:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


def workbook(sheets: list[Sheet], date1904: bool = False, extra: dict | None = None) -> dict[str, str | bytes]:
    """압축에 담을 부분들. 줄이 None이면 빈 줄이다."""
    strings: dict[str, int] = {}
    codes: list[str] = []

    def cell(at: str, value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, Formula):
            kind = ' t="str"' if isinstance(value.result, str) else ""
            return f'<c r="{at}"{kind}><f>{escape(value.text)}</f><v>{escape(str(value.result))}</v></c>'
        if isinstance(value, Inline):
            return f'<c r="{at}" t="inlineStr"><is><t>{escape(value.text)}</t></is></c>'
        if isinstance(value, bool):
            return f'<c r="{at}" t="b"><v>{int(value)}</v></c>'
        if isinstance(value, Styled):
            if value.code not in codes:
                codes.append(value.code)
            return f'<c r="{at}" s="{codes.index(value.code) + 1}"><v>{value.value!r}</v></c>'
        if isinstance(value, str):
            return f'<c r="{at}" t="s"><v>{strings.setdefault(value, len(strings))}</v></c>'
        return f'<c r="{at}"><v>{value!r}</v></c>'

    parts: dict[str, str | bytes] = {"_rels/.rels": relations({"rId1": ("officeDocument", "xl/workbook.xml")})}
    listing, links = "", {"s": ("styles", "styles.xml"), "t": ("sharedStrings", "sharedStrings.xml")}
    for number, sheet in enumerate(sheets, 1):
        listing += f'<sheet name={quoteattr(sheet.name)} sheetId="{number}" state="{sheet.state}" r:id="r{number}"/>'
        links[f"r{number}"] = "worksheet", f"worksheets/sheet{number}.xml"
        rows = "".join(f'<row r="{i}">{"".join(cell(f"{column(j)}{i}", value) for j, value in enumerate(row, 1))}</row>'
                       for i, row in enumerate(sheet.rows, 1) if row)
        pane = f'<sheetViews><sheetView><pane ySplit="{sheet.frozen}" state="frozen"/></sheetView></sheetViews>' if sheet.frozen else ""
        merged = f"<mergeCells>{''.join(f'<mergeCell ref="{where}"/>' for where in sheet.merged)}</mergeCells>" if sheet.merged else ""
        parts[f"xl/worksheets/sheet{number}.xml"] = f'<worksheet xmlns="{MAIN}">{pane}<sheetData>{sheet.xml or rows}</sheetData>{merged}</worksheet>'
        own = {}
        if sheet.notes:
            own["c"] = "comments", f"../comments{number}.xml"
            parts[f"xl/comments{number}.xml"] = f'<comments xmlns="{MAIN}"><commentList>' + "".join(
                f'<comment ref="{at}"><text><r><t>{escape(text)}</t></r></text></comment>' for at, text in sheet.notes.items()) + "</commentList></comments>"
        if sheet.threads:
            own["h"] = "threadedComment", f"../threadedComments/t{number}.xml"
            parts[f"xl/threadedComments/t{number}.xml"] = "<ThreadedComments>" + "".join(
                f'<threadedComment ref="{at}"><text>{escape(text)}</text></threadedComment>' for at, text in sheet.threads) + "</ThreadedComments>"
        if own:
            parts[f"xl/worksheets/_rels/sheet{number}.xml.rels"] = relations(own)
    parts["xl/workbook.xml"] = f'<workbook xmlns="{MAIN}" xmlns:r="{OFFICE}"><workbookPr date1904="{int(date1904)}"/><sheets>{listing}</sheets></workbook>'
    parts["xl/_rels/workbook.xml.rels"] = relations(links)
    parts["xl/sharedStrings.xml"] = f'<sst xmlns="{MAIN}">' + "".join(f'<si><t xml:space="preserve">{escape(text)}</t></si>' for text in strings) + "</sst>"
    parts["xl/styles.xml"] = (f'<styleSheet xmlns="{MAIN}"><numFmts>' + "".join(f'<numFmt numFmtId="{200 + i}" formatCode={quoteattr(code)}/>' for i, code in enumerate(codes))
                              + '</numFmts><cellXfs><xf numFmtId="0"/>' + "".join(f'<xf numFmtId="{200 + i}"/>' for i in range(len(codes))) + "</cellXfs></styleSheet>")
    return parts | (extra or {})


def write_xlsx(path: Path, *sheets: Sheet, **how) -> Path:
    return pack(path, workbook(list(sheets), **how))


# 파워포인트


@dataclass
class Box:
    """글상자. role은 자리의 종류(title, body, sldNum …)."""
    lines: list[str]
    role: str = ""


@dataclass
class Grid:
    rows: list[list[str]]


@dataclass
class Chart:
    title: str
    series: list[str]
    names: list[str]


@dataclass
class Smart:
    """SmartArt."""
    lines: list[str]


@dataclass
class Slide:
    shapes: list = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    hidden: bool = False


def paragraphs(lines: list[str]) -> str:
    return "".join(f"<a:p><a:r><a:t>{escape(line)}</a:t></a:r></a:p>" for line in lines)


def box(shape: Box) -> str:
    role = f'<p:nvPr><p:ph type="{shape.role}"/></p:nvPr>' if shape.role else ""
    return f"<p:sp><p:nvSpPr>{role}</p:nvSpPr><p:txBody>{paragraphs(shape.lines)}</p:txBody></p:sp>"


def slide_xml(inside: str, attributes: str = "", root: str = "sld") -> str:
    return f'<p:{root} xmlns:p="{SHOW}" xmlns:a="{DRAWING}" xmlns:r="{OFFICE}" xmlns:c="{CHART}" xmlns:dgm="{DIAGRAM}"{attributes}><p:cSld><p:spTree>{inside}</p:spTree></p:cSld></p:{root}>'


def deck(slides: list[Slide], order: list[int] | None = None, extra: dict | None = None) -> dict[str, str | bytes]:
    """`order`: 발표 순서(0부터). 파일의 이름은 적힌 차례를 따른다."""
    parts: dict[str, str | bytes] = {"_rels/.rels": relations({"rId1": ("officeDocument", "ppt/presentation.xml")})}
    links = {}
    for number, slide in enumerate(slides, 1):
        links[f"r{number}"] = "slide", f"slides/slide{number}.xml"
        own, inside = {"layout": ("slideLayout", "../slideLayouts/slideLayout1.xml")}, ""
        for i, shape in enumerate(slide.shapes):
            if isinstance(shape, Box):
                inside += box(shape)
            elif isinstance(shape, Grid):
                inside += "<p:graphicFrame><a:graphic><a:graphicData><a:tbl>" + "".join(
                    "<a:tr>" + "".join(f"<a:tc><a:txBody>{paragraphs([text])}</a:txBody></a:tc>" for text in row) + "</a:tr>" for row in shape.rows) + \
                    "</a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
            elif isinstance(shape, Chart):
                own[f"x{i}"] = "chart", f"../charts/chart{number}_{i}.xml"
                inside += f'<p:graphicFrame><a:graphic><a:graphicData><c:chart r:id="x{i}"/></a:graphicData></a:graphic></p:graphicFrame>'
                names = "".join(f"<c:pt><c:v>{escape(name)}</c:v></c:pt>" for name in shape.names)
                parts[f"ppt/charts/chart{number}_{i}.xml"] = f'<c:chartSpace xmlns:c="{CHART}" xmlns:a="{DRAWING}"><c:chart><c:title><c:tx><c:rich>{paragraphs([shape.title])}</c:rich></c:tx></c:title>' + \
                    "".join(f"<c:ser><c:tx><c:strRef><c:strCache><c:pt><c:v>{escape(one)}</c:v></c:pt></c:strCache></c:strRef></c:tx><c:cat><c:strCache>{names}</c:strCache></c:cat>"
                            "<c:val><c:numCache><c:pt><c:v>98765</c:v></c:pt></c:numCache></c:val></c:ser>" for one in shape.series) + "</c:chart></c:chartSpace>"
            elif isinstance(shape, Smart):
                own[f"d{i}"] = "diagramData", f"../diagrams/data{number}_{i}.xml"
                inside += f'<p:graphicFrame><a:graphic><a:graphicData><dgm:relIds r:dm="d{i}"/></a:graphicData></a:graphic></p:graphicFrame>'
                parts[f"ppt/diagrams/data{number}_{i}.xml"] = f'<dgm:dataModel xmlns:dgm="{DIAGRAM}" xmlns:a="{DRAWING}"><dgm:ptLst>' + \
                    "".join(f"<dgm:pt><dgm:t>{paragraphs([line])}</dgm:t></dgm:pt>" for line in shape.lines) + "</dgm:ptLst></dgm:dataModel>"
            else:
                inside += shape
        if slide.notes:
            own["n"] = "notesSlide", f"../notesSlides/notes{number}.xml"
            parts[f"ppt/notesSlides/notes{number}.xml"] = slide_xml(box(Box(slide.notes, "body")) + box(Box([str(number)], "sldNum")), root="notes")
        parts[f"ppt/slides/slide{number}.xml"] = slide_xml(inside, ' show="0"' if slide.hidden else "")
        parts[f"ppt/slides/_rels/slide{number}.xml.rels"] = relations(own)
    parts["ppt/slideLayouts/slideLayout1.xml"] = slide_xml(box(Box(["마스터 제목 스타일 편집"], "title")), root="sldLayout")
    listing = "".join(f'<p:sldId id="{256 + i}" r:id="r{i + 1}"/>' for i in (order or range(len(slides))))
    parts["ppt/presentation.xml"] = f'<p:presentation xmlns:p="{SHOW}" xmlns:r="{OFFICE}"><p:sldIdLst>{listing}</p:sldIdLst></p:presentation>'
    parts["ppt/_rels/presentation.xml.rels"] = relations(links)
    return parts | (extra or {})


def write_pptx(path: Path, *slides: Slide, **how) -> Path:
    return pack(path, deck(list(slides), **how))
