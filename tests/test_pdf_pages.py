"""글자가 적은 PDF 쪽: 머리글과 본문 가리기 (모델 없이, 손으로 만든 PDF로)."""

from pathlib import Path

import pytest

from noseout import extractors

HEADER = "Weekly Company Financial Report For Employees"
WIDE, HIGH = 612, 792
TOP, UNDER, MIDDLE, BOTTOM = 750, 700, 400, 40      # 머리글, 그 아래 줄(맨 위 15% 안), 본문, 바닥글의 높이


def write_pdf(path: Path, pages: list[dict]) -> Path:
    """쪽: {높이: 줄}. "images": [(왼쪽, 아래, 너비, 높이)], "form": 그림을 절반 크기의 묶음 안에 넣는다, "turn": 보이는 방향."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
               b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 /ColorSpace /DeviceGray /Length 1 >>\n"
               b"stream\n\x80\nendstream"]
    kids = []
    for page in pages:
        turn = page.get("turn", 0)
        pictures = "".join(f"q {w} 0 0 {h} {x} {y} cm /I Do Q\n" for x, y, w, h in page.get("images", []))
        if page.get("form"):
            objects.append(f"<< /Type /XObject /Subtype /Form /BBox [0 0 {2 * WIDE} {2 * HIGH}] /Matrix [0.5 0 0 0.5 0 0] "
                           f"/Resources << /XObject << /I 4 0 R >> >> /Length {len(pictures)} >>\nstream\n{pictures}\nendstream".encode())
            pictures = "/G Do\n"
        form = f"/G {len(objects)} 0 R" if page.get("form") else ""
        # 돌려서 보이는 쪽: 보이는 대로 놓이게 글자도 돌려 쓴다
        place = {0: lambda y: f"1 0 0 1 60 {y}", 90: lambda y: f"0 1 -1 0 {WIDE - y * WIDE // HIGH} 60",
                 180: lambda y: f"-1 0 0 -1 {WIDE - 60} {HIGH - y}", 270: lambda y: f"0 -1 1 0 {y * WIDE // HIGH} {HIGH - 60}"}[turn]
        words = "".join(f"BT /F 11 Tf {place(y)} Tm ({line}) Tj ET\n" for y, line in page.items() if isinstance(y, int))
        objects.append(f"<< /Length {len(pictures + words)} >>\nstream\n{pictures}{words}\nendstream".encode("latin-1"))
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDE} {HIGH}] /Rotate {turn} /Contents {len(objects)} 0 R "
                       f"/Resources << /Font << /F 3 0 R >> /XObject << /I 4 0 R {form} >> >> >>".encode())
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()
    out, places = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % place for place in places)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, table)
    path.write_bytes(bytes(out))
    return path


@pytest.fixture
def own(tmp_path, monkeypatch):
    """쪽들 → {쪽 번호: 글로도 찾을 글}. 나눠 읽어도 같아야 한다."""
    monkeypatch.setattr(extractors, "RENDER_PIXELS", 60)           # 그림은 보지 않는다

    def read(pages: list[dict]) -> dict[int, str]:
        path = write_pdf(tmp_path / "a.pdf", pages)
        whole = extractors.pdf_pages(path, tmp_path)[0]
        parts = [page for start in range(0, len(pages), 3) for page in extractors.pdf_pages(path, tmp_path, start, start + 3)[0]]
        assert [(p.number, p.text, p.own) for p in parts] == [(p.number, p.text, p.own) for p in whole]
        return {page.number: page.own for page in whole if page.own}

    return read


LINE = "Our regional office will refund {} dollars per customer"


BODIES = {
    "amount": [{UNDER: LINE.format(n * n)} for n in range(1, 11)],                          # 이웃한 쪽에서 금액만 다르다
    "scattered": [{UNDER: LINE.format(n)} if n in (1, 31, 61) else {UNDER: "Short summary"} for n in range(1, 62)],
    "middle": [{MIDDLE: LINE.format(5)} for _ in range(5)],                                 # 똑같아도 쪽의 한가운데다
    "moving": [{(TOP, BOTTOM, MIDDLE)[n % 3]: LINE.format(5)} for n in range(6)],           # 자리가 다르다
    "twice": [{TOP: LINE.format(5)} for _ in range(2)],
    "long number": [{TOP: LINE.format(10 ** 8 + n)} for n in range(5)],                     # 쪽과 함께 커져도 쪽 번호가 아니다
}


@pytest.mark.parametrize("name", BODIES)
def test_lines_that_differ_or_are_not_at_the_edge_are_the_page_itself(own, name):
    wanted = {n: line for n, page in enumerate(BODIES[name], 1) for line in page.values() if "refund" in line}
    assert own(BODIES[name]) == wanted


HEADS = {
    "header": [{TOP: HEADER} for _ in range(12)],
    "page number": [{TOP: f"{HEADER} {n}"} for n in range(7, 19)],
    "page of pages": [{BOTTOM: f"Page {n} of 12, 2026 edition, {HEADER}"} for n in range(1, 13)],
    "left and right": [{TOP: HEADER if n % 2 else "A book about the rivers of this country"} for n in range(12)],
    "two lines": [{TOP: HEADER, UNDER: "Printed by the north office", BOTTOM: f"{n}"} for n in range(12)],
}


@pytest.mark.parametrize("name, turn", [*((name, 0) for name in HEADS), ("page number", 90), ("page number", 180), ("page number", 270)])
def test_headers_and_footers_are_not_the_page_itself(own, name, turn):
    """`turn`: 돌려서 보이는 쪽은 보이는 대로의 위아래를 본다."""
    notice = {3: "Parking garage closed for repainting on Monday", 12: "Water will be off from nine until noon"}
    pages = [{**head, "turn": turn, **({MIDDLE: notice[n]} if n in notice else {})} for n, head in enumerate(HEADS[name], 1)]
    assert own(pages) == notice


def test_a_header_over_full_pages(own):
    """긴 글 사이에 낀 짧은 쪽. 머리글은 글이 많은 쪽에도 있다."""
    body = {y: f"The harbor keeps {y} boats and the crew repairs them every winter" for y in range(150, 690, 15)}
    assert own([{TOP: f"{HEADER} {n}", **({} if n == 4 else body)} for n in range(1, 8)]) == {}


def test_a_broken_page_nearby_does_not_matter(tmp_path, monkeypatch):
    """머리글을 가리려고 보는 앞뒤 쪽이 깨졌어도 이번에 읽는 쪽은 읽는다."""
    import pypdfium2 as pdfium
    monkeypatch.setattr(extractors, "RENDER_PIXELS", 60)
    path = write_pdf(tmp_path / "a.pdf", [{TOP: f"{HEADER} {n}"} for n in range(1, 9)])
    real = extractors._page

    def broken_from_5(pdf, index):
        if index >= 4:
            raise pdfium.PdfiumError("Failed to load page.")
        return real(pdf, index)

    monkeypatch.setattr(extractors, "_page", broken_from_5)
    assert [page.own for page in extractors.pdf_pages(path, tmp_path, 0, 4)[0]] == [""] * 4
    with pytest.raises(extractors.ExtractError):
        extractors.pdf_pages(path, tmp_path, 4, 8)
