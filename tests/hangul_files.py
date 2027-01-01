"""시험용 HWP 5.0과 HWPX를 코드로 만든다. 한글 프로그램과 개인 문서 없이 같은 내용을 두 형식으로 얻는다.

문서는 문단의 목록이고, 문단은 글이나 (글과 아래 개체의) 목록이다. 한글이 여는 온전한 문서가 아니라 글을 읽는 데 필요한 부분만 적는다."""

from __future__ import annotations

import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr


@dataclass
class Table:
    rows: list                      # 줄 → 칸: 글 | 문단의 목록 | Cell
    caption: str = ""
    inline: bool = True


@dataclass
class Cell:
    body: object
    columns: int = 1                # 가로로 합친 칸의 수
    rows: int = 1                   # 세로로 합친 칸의 수


@dataclass
class Part:
    """kind: note(각주) | end(미주) | head | foot | box(글상자) | comment(숨은 설명) | memo"""
    kind: str
    body: object


@dataclass
class Field:
    """누름틀. 비워 두면 한글은 안내문을 본문의 글로 적어 둔다."""
    guide: str
    text: str = ""


@dataclass
class Gone:
    """변경 추적에서 지운 글."""
    text: str


@dataclass
class Equation:
    script: str


@dataclass
class Picture:
    about: str


@dataclass
class Document:
    sections: list = field(default_factory=list)


def _blocks(body) -> list:
    return [body] if isinstance(body, str) else list(body)


def _cells(table: Table):
    """(줄, 열, 칸). 위에서 세로로 합친 칸이 차지한 열은 건너뛴다."""
    taken = set()
    for r, row in enumerate(table.rows):
        c = 0
        for cell in row:
            cell = cell if isinstance(cell, Cell) else Cell(cell)
            while (r, c) in taken:
                c += 1
            taken |= {(r + i, c + j) for i in range(cell.rows) for j in range(cell.columns)}
            yield r, c, cell
            c += cell.columns


# HWPX

_NS = ('xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" '
       'xmlns:hc="http://www.hancom.co.kr/hwpml/2011/core"')
_PARTS = {"note": "footNote", "end": "endNote", "head": "header", "foot": "footer", "comment": "hiddenComment"}


def _x_list(body) -> str:
    return "<hp:subList>" + "".join(map(_x_paragraph, _blocks(body))) + "</hp:subList>"


def _x_item(item) -> str:
    if isinstance(item, str):
        return "<hp:t>" + escape(item).replace("\t", "<hp:tab/>").replace("\n", "<hp:lineBreak/>") + "</hp:t>"
    if isinstance(item, Table):
        caption = f'<hp:caption side="TOP">{_x_list(item.caption)}</hp:caption>' if item.caption else ""
        rows = [[] for _ in item.rows]
        for r, c, cell in _cells(item):
            rows[r].append(f'<hp:tc>{_x_list(cell.body)}<hp:cellAddr colAddr="{c}" rowAddr="{r}"/>'
                           f'<hp:cellSpan colSpan="{cell.columns}" rowSpan="{cell.rows}"/></hp:tc>')
        return (f'<hp:tbl><hp:pos treatAsChar="{int(item.inline)}"/>{caption}'
                + "".join(f"<hp:tr>{''.join(row)}</hp:tr>" for row in rows) + "</hp:tbl>")
    if isinstance(item, Field):
        return (f'<hp:ctrl><hp:fieldBegin type="CLICK_HERE"><hp:parameters><hp:stringParam name="Direction">{escape(item.guide)}'
                f'</hp:stringParam></hp:parameters></hp:fieldBegin></hp:ctrl>{_x_item(item.text or item.guide)}'
                '<hp:ctrl><hp:fieldEnd/></hp:ctrl>')
    if isinstance(item, Gone):
        return f'<hp:t><hp:deleteBegin Id="1" TcId="1"/>{escape(item.text)}<hp:deleteEnd Id="1" TcId="1" paraend="0"/></hp:t>'
    if isinstance(item, Equation):
        return f"<hp:equation><hp:pos treatAsChar=\"1\"/><hp:script>{escape(item.script)}</hp:script></hp:equation>"
    if isinstance(item, Picture):
        return f"<hp:pic><hp:pos treatAsChar=\"1\"/><hp:shapeComment>{escape(item.about)}</hp:shapeComment></hp:pic>"
    if item.kind == "memo":
        return (f'<hp:ctrl><hp:fieldBegin type="MEMO">{_x_list(item.body)}</hp:fieldBegin></hp:ctrl>'
                "<hp:ctrl><hp:fieldEnd/></hp:ctrl>")
    if item.kind == "box":
        return f'<hp:rect><hp:pos treatAsChar="0"/><hp:drawText>{_x_list(item.body)}</hp:drawText></hp:rect>'
    return f"<hp:ctrl><hp:{_PARTS[item.kind]}>{_x_list(item.body)}</hp:{_PARTS[item.kind]}></hp:ctrl>"


def _x_paragraph(paragraph) -> str:
    return "<hp:p><hp:run>" + "".join(map(_x_item, [paragraph] if isinstance(paragraph, str) else paragraph)) + "</hp:run></hp:p>"


def section_xml(paragraphs: list) -> str:
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hs:sec {_NS}>' + "".join(map(_x_paragraph, paragraphs)) + "</hs:sec>"


def write_hwpx(path: Path, *sections: list, preview: str = "", locked: bool = False, xml: str | bytes | None = None) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/hwp+zip", zipfile.ZIP_STORED)
        secret = "<odf:encryption-data/>" if locked else ""
        archive.writestr("META-INF/manifest.xml", f'<odf:manifest xmlns:odf="urn">{secret}</odf:manifest>')
        for i, paragraphs in enumerate(sections):
            archive.writestr(f"Contents/section{i}.xml", section_xml(paragraphs))
        if xml is not None:
            archive.writestr("Contents/section0.xml", xml)
        if preview:
            archive.writestr("Preview/PrvText.txt", preview)
    return path


# HWP 5.0


def record(tag: int, level: int, data: bytes = b"") -> bytes:
    size = len(data)
    head = struct.pack("<I", tag | level << 10 | min(size, 0xFFF) << 20)
    return head + (struct.pack("<I", size) if size >= 0xFFF else b"") + data


def _counted(text: str) -> bytes:
    data = text.encode("utf-16-le")
    return struct.pack("<H", len(data) // 2) + data


def _sign(code: int, name: bytes) -> str:
    """글 안의 여덟 자리짜리 컨트롤."""
    return struct.pack("<H4sIIH", code, name[::-1], 0, 0, code).decode("utf-16-le", "surrogatepass")


def _h_list(body, level: int, more: bytes = b"") -> bytes:
    blocks = _blocks(body)
    return record(72, level, struct.pack("<II", len(blocks), 0) + more) + b"".join(_h_paragraph(block, level) for block in blocks)


def _h_item(item, level: int) -> tuple[str, bytes]:
    """(문단의 글에 들어가는 것, 문단 뒤에 오는 레코드)."""
    if isinstance(item, str):
        return item.replace("\t", _sign(9, b"\0\0\0\0")), b""
    if isinstance(item, Table):
        common = b" lbt" + struct.pack("<I", int(item.inline)) + bytes(36) + _counted("")
        out = record(71, level, common)
        if item.caption:
            out += _h_list(item.caption, level + 1, struct.pack("<IIHI", 2, 0, 0, 0))      # 캡션은 TABLE보다 앞에 온다
        out += record(77, level + 1, bytes(8))
        for r, c, cell in _cells(item):
            out += _h_list(cell.body, level + 1, struct.pack("<4H", c, r, cell.columns, cell.rows) + bytes(16))
        return _sign(11, b"tbl "), out
    if isinstance(item, Field):
        command = f"Clickhere:set:0:Direction:wstring:{len(item.guide)}:{item.guide} HelpState:wstring:0:  "
        return (_sign(3, b"%clk") + (item.text or item.guide) + _sign(4, b"%clk"),
                record(71, level, b"klc%" + bytes(5) + _counted(command) + bytes(8)))
    if isinstance(item, Equation):
        return _sign(11, b"eqed"), record(71, level, b"deqe" + struct.pack("<I", 1) + bytes(36) + _counted("")) + \
            record(88, level + 1, bytes(4) + _counted(item.script))
    if isinstance(item, Picture):
        return _sign(11, b"gso "), record(71, level, b" osg" + struct.pack("<I", 1) + bytes(36) + _counted(item.about)) + \
            record(76, level + 1, b"cip$" * 2)
    if item.kind == "box":
        return _sign(11, b"gso "), record(71, level, b" osg" + bytes(40) + _counted("")) + \
            record(76, level + 1, b"cer$" * 2) + _h_list(item.body, level + 2)
    code, name = {"note": (17, b"fn  "), "end": (17, b"en  "), "head": (16, b"head"), "foot": (16, b"foot"),
                  "comment": (15, b"tcmt")}[item.kind]
    return _sign(code, name), record(71, level, name[::-1] + bytes(8)) + _h_list(item.body, level + 1)


def _h_paragraph(paragraph, level: int) -> bytes:
    text, after, gone = "", b"", []
    for item in [paragraph] if isinstance(paragraph, str) else paragraph:
        if isinstance(item, Gone):
            start = _units(text)
            text += item.text
            gone.append(struct.pack("<3I", start, _units(text), 0x11 << 24))
        elif isinstance(item, Part) and item.kind == "memo":
            text += _sign(3, b"%%me") + _sign(4, b"%%me")
            after += record(71, level + 1, b"em%%" + bytes(5) + _counted("MEMO") + bytes(8))
        else:
            sign, records = _h_item(item, level + 1)
            text, after = text + sign, after + records
    data = (text + "\r").encode("utf-16-le", "surrogatepass")
    return record(66, level, struct.pack("<I", len(data) // 2) + bytes(18)) + record(67, level + 1, data) + \
        (record(70, level + 1, b"".join(gone)) if gone else b"") + after


def _units(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _memos(paragraphs: list) -> bytes:
    """메모의 글은 구역 끝에 모여 있다."""
    found = [item for paragraph in paragraphs if not isinstance(paragraph, str) for item in paragraph
             if isinstance(item, Part) and item.kind == "memo"]
    return b"".join(record(93, 1, bytes(4)) + _h_list(memo.body, 1) for memo in found)


def section_records(paragraphs: list) -> bytes:
    return b"".join(_h_paragraph(paragraph, 0) for paragraph in paragraphs) + _memos(paragraphs)


def deflate(data: bytes) -> bytes:
    engine = zlib.compressobj(6, zlib.DEFLATED, -15)
    return engine.compress(data) + engine.flush()


def hwp_header(flags: int) -> bytes:
    return b"HWP Document File".ljust(32, b"\0") + bytes([0, 0, 0, 5]) + struct.pack("<I", flags) + bytes(216)


def write_hwp(path: Path, *sections: list, preview: str = "", flags: int = 1, raw: bytes | None = None) -> Path:
    """`flags`: 1 압축, 2 암호, 4 배포용, 0x10 DRM, 0x4000 변경 추적. `raw`: 첫 구역의 레코드를 그대로."""
    bodies = [section_records(paragraphs) for paragraphs in sections] if raw is None else [raw]
    body = {f"Section{i}": deflate(data) if flags & 1 else data for i, data in enumerate(bodies)}
    streams = {"FileHeader": hwp_header(flags), "BodyText": body}
    if preview:
        streams["PrvText"] = preview.encode("utf-16-le")
    path.write_bytes(compound(streams))
    return path


FREE, END, FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD


def compound(streams: dict) -> bytes:
    """OLE 복합 파일. 값이 dict면 저장소다. 4096바이트보다 작은 스트림은 작은 섹터에 모은다."""
    entries = [["Root Entry", 5, FREE, FREE, END, 0]]           # 이름, 종류, 오른쪽, 아래, 시작, 크기
    sectors, table, mini, mini_table = [], [], bytearray(), []

    def chain(data: bytes) -> int:
        start = len(table)
        pieces = [data[at:at + 512].ljust(512, b"\0") for at in range(0, len(data), 512)]
        sectors.extend(pieces)
        table.extend([*range(start + 1, start + len(pieces)), END] if pieces else [])
        return start if pieces else END

    def add(items: dict, parent: int) -> None:
        last = None
        for name, value in items.items():
            number = len(entries)
            entries.append([name, 1 if isinstance(value, dict) else 2, FREE, FREE, 0, 0])
            if last is None:
                entries[parent][3] = number
            else:
                entries[last][2] = number
            last = number
            if isinstance(value, dict):
                add(value, number)
            elif len(value) >= 4096:
                entries[number][4:] = [chain(value), len(value)]
            else:
                start, count = len(mini_table), -(-len(value) // 64)
                mini.extend(value.ljust(count * 64, b"\0"))
                mini_table.extend([*range(start + 1, start + count), END] if count else [])
                entries[number][4:] = [start if count else END, len(value)]

    add(streams, 0)
    entries[0][4:] = [chain(bytes(mini)), len(mini)]
    mini_start = chain(struct.pack(f"<{len(mini_table)}I", *mini_table).ljust(-(-len(mini_table) // 128) * 512, b"\xff"))
    listing = b""
    for name, kind, right, child, start, size in entries:
        text = name.encode("utf-16-le")
        listing += text.ljust(64, b"\0") + struct.pack("<HBB3I", len(text) + 2, kind, 1, FREE, right, child) + bytes(36) + \
            struct.pack("<IQ", start, size)
    directory = chain(listing)
    count = 0
    while count * 128 < len(table) + count:
        count += 1
    first = len(table)
    table.extend([FAT] * count)
    table.extend([FREE] * (count * 128 - len(table)))
    head = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(16) + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + bytes(6) + \
        struct.pack("<9I", 0, count, directory, 0, 4096, mini_start, -(-len(mini_table) // 128), END, 0)
    head += struct.pack("<109I", *range(first, first + count), *[FREE] * (109 - count))
    return head + b"".join(sectors) + struct.pack(f"<{len(table)}I", *table)
