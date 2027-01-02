"""큰 엑셀과 파워포인트를 읽는 데 걸리는 시간과 가장 많이 쓴 메모리를 잰다. 엔진은 쓰지 않는다.

파일은 압축에 바로 써서 만든다(표준 라이브러리만). 파일마다 새 프로세스에서 읽는다.
usage: .venv\\Scripts\\python scripts\\measure_office.py 폴더 [이름 ...]      (폴더에 만들고, 이미 있으면 다시 쓴다)
"""

from __future__ import annotations

import ctypes
import os
import random
import subprocess
import sys
import time
import zipfile
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

MAIN = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
DRAW = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SYLLABLES = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허고노도로모보소오조초코토포호구누두루무부수우주추쿠투푸후"


def relations(*targets: tuple[str, str]) -> str:
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{n}" Type="{TYPE}/{kind}" Target="{target}"/>' for n, (kind, target) in enumerate(targets, 1)) + "</Relationships>")


def word(rng: random.Random, size: int = 4) -> str:
    return "".join(rng.choice(SYLLABLES) for _ in range(size))


def workbook(path: Path, rows, strings: list[str]) -> None:
    """rows(번호) → 칸의 XML. 시트 하나짜리 통합 문서."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as out:
        out.writestr("_rels/.rels", relations(("officeDocument", "xl/workbook.xml")))
        out.writestr("xl/workbook.xml", f'<workbook {MAIN}><sheets><sheet name="자료" sheetId="1" r:id="rId1"/></sheets></workbook>')
        out.writestr("xl/_rels/workbook.xml.rels", relations(("worksheet", "worksheets/sheet1.xml"), ("sharedStrings", "sharedStrings.xml"), ("styles", "styles.xml")))
        out.writestr("xl/styles.xml", f'<styleSheet {MAIN}><cellXfs count="3"><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="4"/></cellXfs></styleSheet>')
        out.writestr("xl/sharedStrings.xml", f'<sst {MAIN}>' + "".join(f"<si><t>{text}</t></si>" for text in strings) + "</sst>")
        with out.open("xl/worksheets/sheet1.xml", "w", force_zip64=True) as sheet:
            sheet.write(f"<worksheet {MAIN}><sheetData>".encode())
            part = []
            for row in rows:
                part.append(row)
                if len(part) == 5000:
                    sheet.write("".join(part).encode())
                    part = []
            sheet.write(("".join(part) + "</sheetData></worksheet>").encode())


def numbers(path: Path) -> None:
    """날짜와 숫자 넷인 줄 50만 개. 끝에서 세 번째 줄에만 글이 있다."""
    rng = random.Random(1)

    def rows():
        yield "<row r=\"1\">" + "".join(f'<c r="{c}1" t="s"><v>{n}</v></c>' for n, c in enumerate("ABCDE")) + "</row>"
        for r in range(2, 500_001):
            note = f'<c r="F{r}" t="s"><v>5</v></c>' if r == 499_998 else ""
            yield (f'<row r="{r}"><c r="A{r}" s="1"><v>{40000 + r % 6000}</v></c>'
                   + "".join(f'<c r="{c}{r}" s="2"><v>{rng.random() * 1000:.3f}</v></c>' for c in "BCDE") + note + "</row>")
    workbook(path, rows(), ["날짜", "온도", "습도", "전압", "전류", "정전으로 측정을 멈춤"])


def ledger(path: Path) -> None:
    """같은 이름이 되풀이되는 줄 50만 개: 지점, 상태, 숫자 셋."""
    rng = random.Random(2)
    strings = ["지점", "상태", "수량", "금액", "차이", *(f"{word(rng, 3)}지점" for _ in range(200)), "정상", "보류", "취소"]

    def rows():
        yield "<row r=\"1\">" + "".join(f'<c r="{c}1" t="s"><v>{n}</v></c>' for n, c in enumerate("ABCDE")) + "</row>"
        for r in range(2, 500_001):
            yield (f'<row r="{r}"><c r="A{r}" t="s"><v>{5 + rng.randrange(200)}</v></c><c r="B{r}" t="s"><v>{205 + rng.randrange(3)}</v></c>'
                   + "".join(f'<c r="{c}{r}" s="2"><v>{rng.randrange(10 ** 6)}</v></c>' for c in "CDE") + "</row>")
    workbook(path, rows(), strings)


def texts(path: Path) -> None:
    """모두 다른 글이 든 칸 10만 개 (2만 줄 × 5칸)."""
    rng = random.Random(3)
    strings = [f"{word(rng)} {word(rng, 3)}" for _ in range(100_000)]
    workbook(path, (f'<row r="{r + 1}">' + "".join(f'<c r="{c}{r + 1}" t="s"><v>{r * 5 + n}</v></c>' for n, c in enumerate("ABCDE")) + "</row>" for r in range(20_000)), strings)


def small(path: Path) -> None:
    """보통 엑셀(50KB쯤): 줄 800개 × 7칸."""
    rng = random.Random(4)
    strings = [f"{word(rng)} {word(rng, 2)}" for _ in range(2400)]
    workbook(path, (f'<row r="{r + 1}">' + "".join(f'<c r="{c}{r + 1}" t="s"><v>{r * 3 + n}</v></c>' for n, c in enumerate("ABC"))
                    + "".join(f'<c r="{c}{r + 1}" s="2"><v>{rng.randrange(10 ** 6)}</v></c>' for c in "DEFG") + "</row>" for r in range(800)), strings)


def deck(path: Path, count: int, picture: int) -> None:
    rng = random.Random(5)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("_rels/.rels", relations(("officeDocument", "ppt/presentation.xml")))
        out.writestr("ppt/presentation.xml", f"<p:presentation {DRAW}><p:sldIdLst>" + "".join(f'<p:sldId id="{256 + n}" r:id="rId{n}"/>' for n in range(1, count + 1))
                     + "</p:sldIdLst></p:presentation>")
        out.writestr("ppt/_rels/presentation.xml.rels", relations(*(("slide", f"slides/slide{n}.xml") for n in range(1, count + 1))))
        shape = '<p:sp><p:nvSpPr><p:nvPr><p:ph type="{}"/></p:nvPr></p:nvSpPr><p:txBody>{}</p:txBody></p:sp>'
        say = lambda n: "".join(f"<a:p><a:r><a:rPr lang=\"ko-KR\"/><a:t>{' '.join(word(rng, rng.randint(2, 4)) for _ in range(8))}</a:t></a:r></a:p>" for _ in range(n))  # noqa: E731
        for n in range(1, count + 1):
            out.writestr(f"ppt/slides/slide{n}.xml", f"<p:sld {DRAW}><p:cSld><p:spTree>{shape.format('title', say(1))}{shape.format('body', say(7))}</p:spTree></p:cSld></p:sld>")
            out.writestr(f"ppt/slides/_rels/slide{n}.xml.rels", relations(("notesSlide", f"../notesSlides/notesSlide{n}.xml"), ("image", f"../media/image{n}.jpg")))
            out.writestr(f"ppt/notesSlides/notesSlide{n}.xml", f"<p:notes {DRAW}><p:cSld><p:spTree>{shape.format('body', say(3))}</p:spTree></p:cSld></p:notes>")
            out.writestr(f"ppt/media/image{n}.jpg", rng.randbytes(picture), zipfile.ZIP_STORED)


MAKERS = {"숫자 50만 줄.xlsx": numbers, "되풀이 50만 줄.xlsx": ledger, "글 10만 칸.xlsx": texts, "보통.xlsx": small,
          "슬라이드 300장.pptx": lambda path: deck(path, 300, 20_000), "보통.pptx": lambda path: deck(path, 20, 250_000)}


class _Memory(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
        "peak", "now", "a", "b", "c", "d", "pagefile", "peak_pagefile")]


def peak() -> int:
    """이 프로세스가 가장 많이 쓴 메모리 (바이트)."""
    found = _Memory(cb=ctypes.sizeof(_Memory))
    read = ctypes.windll.kernel32.K32GetProcessMemoryInfo
    read.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    read(wintypes.HANDLE(-1), ctypes.byref(found), found.cb)
    return found.peak


def one(path: str) -> None:
    from noseout import office

    before, started = peak(), time.perf_counter()
    try:
        with open(path, "rb") as file:            # 색인기와 같은 순서: 메모리에 옮기고 바로 닫는다
            held = office.hold(file)
            closed = time.perf_counter() - started
            found = None if held else office.read(file)
        found = found or office.read(held)
    except office.ExtractError as error:
        print(f"{Path(path).name}: {type(error).__name__} {error}")
        return
    took = time.perf_counter() - started
    print(f"{Path(path).name}: {os.path.getsize(path) / 1e6:.2f} MB, {took:.2f}초(파일을 연 동안 {closed:.3f}초), 메모리 {peak() >> 20} MB(읽기 전 {before >> 20}), 조각 {len(found.pieces)}, "
          f"뜻 {sum(piece.spoken is not None for piece in found.pieces)}, 글자 {found.chars:,}, {found.note}")


def main() -> None:
    folder, names = Path(sys.argv[1]), sys.argv[2:] or list(MAKERS)
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        if not (folder / name).exists():
            MAKERS[name](folder / name)
        subprocess.run([sys.executable, __file__, "--one", str(folder / name)], check=True)


if __name__ == "__main__":
    one(sys.argv[2]) if sys.argv[1] == "--one" else main()
