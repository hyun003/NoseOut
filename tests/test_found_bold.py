"""찾은 말을 노랑과 함께 굵게: 굵은 글은 폭이 다르므로 줄이기와 칠하기와 줄바꿈이 그린 글과 맞아야 한다. 쉼표로 나눠 찾은 키워드는 목록에서도 모두 칠한다."""

import os
import random
import unicodedata
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
import pytest  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QImage, QPainter, QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import __main__ as command, app, look, results, search_text, sentences  # noqa: E402
from noseout.preview import Preview  # noqa: E402
from noseout.searcher import Moment, joined  # noqa: E402
from noseout.loading import pdf_page  # noqa: E402
from noseout.searcher import Searcher  # noqa: E402
from noseout.sentences import SentenceList  # noqa: E402
from noseout.store import DIM, IndexStore  # noqa: E402
from excerpts import told  # noqa: E402
from test_keyword_window import answer, hit, window  # noqa: E402,F401
from test_ui import qt  # noqa: E402,F401
from test_when_line import type_in  # noqa: E402


@pytest.fixture
def fonts(qt):  # noqa: F811
    """화면 없는 Qt에는 글꼴이 하나도 없어 굵어도 폭이 같다. Windows의 글꼴을 이 시험에서만 준다."""
    before = QFont(qt.font())
    added = [QFontDatabase.addApplicationFont(f"C:/Windows/Fonts/{name}.ttf") for name in ("segoeui", "segoeuib", "malgun", "malgunbd", "consola", "consolab")]
    qt.setFont(QFont("Segoe UI"))
    plain, bold = QFontMetrics(look.font()), QFontMetrics(look.font(bold=True))
    assert bold.horizontalAdvance("Running 2026") > plain.horizontalAdvance("Running 2026")
    yield plain, bold
    qt.setFont(before)
    for number in added:
        if number >= 0:
            QFontDatabase.removeApplicationFont(number)


@pytest.fixture
def pane(fonts):
    made = SentenceList()
    made.resize(300, 400)
    made.show()
    yield made
    made.close()
    made.deleteLater()


# 목록


LINES = [
    ("Minutes of the running budget meeting 2026", ["running", "2026"]),
    ("바다 위 강아지 옆 생일 케이크를 본 날의 Running memo", ["바다", "강아지", "생일", "케이크", "Running"]),
    ("WWWWWWWWWW", ["WWWWWWWWWW"]),
    ("앞 👨‍👩‍👧 MMMM 👍🏽MMMM👍🏽 뒤의 긴 글이 더 있다", ["MMMM"]),
    ("\u1112\u1161\u11ab\u1100\u1173\u11af \u1100\u1161\u1102\u1161 Running \u1112\u1161\u11ab\u1100\u1173\u11af", ["Running"]),
    ("앞에 아주 긴 이야기가 있고 그다음에야 나오는 report 2026", ["report"]),
]


@pytest.fixture(params=[1, 1.5, 2, 2.25])
def sized(fonts, monkeypatch, request):
    monkeypatch.setattr(look, "_scale", request.param)
    return QFontMetrics(look.font()), QFontMetrics(look.font(bold=True))


def letters(text: str) -> set[int]:
    """끊어도 되는 자리."""
    return {at for at in range(len(text) + 1) if not results._clings(text, at)}


@pytest.mark.parametrize("text, words", [*LINES, ("Running", ["Running"]), ("Running go", ["Running"]), ("앞에 글이 있는 Running", ["Running"]), ("바다를 바다를", ["바다"]),
                                         ("고양이 밥 고양이", ["고양이"]), ("가나 🇰🇷🇯🇵 강아지 🏴\U000e0067\U000e0062\U000e007f", ["가나", "강아지"]), ("회의… 바다… 끝", ["바다"])])
def test_what_fits_is_not_shortened_and_what_does_not_is_never_wider_than_its_place(sized, text, words):
    plain, bold = sized
    marks = results.find_words(text, words)
    whole = sum(size for _, _, size in results.fit(text, marks, plain, bold, 99999))
    dots = plain.horizontalAdvance("…")
    for width in [*range(0, whole + 3), 99999]:
        pieces = results.fit(text, marks, plain, bold, width)
        shown = "".join(piece for piece, _, _ in pieces)
        assert sum(size for _, _, size in pieces) <= max(width, 0)
        if width >= whole:
            assert shown == text
            continue
        assert width < dots and not pieces or pieces[-1][0].endswith("…") or pieces[0][0].startswith("…")
        assert all("…" not in piece and any(text[start:start + size].startswith(piece) for start, size in marks) for piece, found, _ in pieces if found)
        front, back = pieces[:1] == [("…", False, dots)], pieces[-1:] == [("…", False, dots)]
        inside = "".join(piece for piece, _, _ in pieces[front:len(pieces) - back if len(pieces) > 1 else 1])
        at = text.find(inside) if inside else 0
        assert at >= 0 and {at, at + len(inside)} <= letters(text)                  # 글자의 가운데에서 끊지 않았다


@pytest.mark.parametrize("text, words", LINES)
def test_a_line_is_shortened_by_the_widths_it_is_drawn_with(fonts, text, words):
    plain, bold = fonts
    marks = results.find_words(text, words)
    whole = plain.horizontalAdvance(text) + 200
    assert "".join(piece for piece, _, _ in results.fit(text, marks, plain, bold, whole)) == text
    found_words = [text[start:start + size] for start, size in marks]
    for width in range(60, whole, 7):
        pieces = results.fit(text, marks, plain, bold, width)
        assert sum(size for _, _, size in pieces) <= width
        for piece, found, size in pieces:
            assert size == (bold.horizontalAdvance(piece) + 4 if found else plain.horizontalAdvance(piece))
            assert not found or any(word.startswith(piece) for word in found_words)           # 줄임표는 찾은 말이 아니다
        shown = "".join(piece for piece, _, _ in pieces)
        assert shown.strip("…") in text and shown.count("…") <= 2
        if bold.horizontalAdvance(found_words[0]) + 4 + 2 * plain.horizontalAdvance("…") <= width:
            assert next(piece for piece, found, _ in pieces if found) == found_words[0]          # 첫 일치는 온전히 보인다


def test_a_shortened_line_does_not_cut_a_letter_in_two():
    """조합형 글자와 이어 붙인 이모지의 가운데에서 시작하거나 표시를 끝내지 않는다."""
    family, syllable = "👨‍👩‍👧", "\u1112\u1161\u11ab"
    for letters in (family, syllable, "e\u0301", "👍🏽"):
        text = letters + "x"
        assert [at for at in range(1, len(text)) if not results._clings(text, at)] == [len(letters)]
    assert results.whole_letters("cafe\u0301 x", [(0, 4)]) == [(0, 5)] and results.whole_letters("얼룩말은", [(0, 3)]) == [(0, 3)]


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
@pytest.mark.parametrize("touched", [False, True], ids=["waiting", "chosen"])
def test_the_list_draws_the_found_word_in_bold_inside_its_yellow(fonts, colors, touched):
    plain, bold = fonts
    view = results.ResultList()
    view.resize(420, 120)
    view.add(results.Row("메모.txt", "TXT", detail="aaaa mmmm cccc", marks=[(5, 4)]), 0)
    view.setCurrentRow(0)
    view.paint_with(colors, touched)
    image = view.viewport().grab().toImage()
    yellow = [(x, y) for y in range(image.height()) for x in range(image.width()) if image.pixelColor(x, y).name() == colors.found.lower()]
    box = QRect(min(x for x, _ in yellow), min(y for _, y in yellow), 0, 0)
    box.setRight(max(x for x, _ in yellow))
    box.setBottom(max(y for _, y in yellow))
    assert box.width() == bold.horizontalAdvance("mmmm") + 4
    wanted = QImage(box.size(), image.format())
    wanted.fill(colors.found)
    painter = QPainter(wanted)
    painter.setFont(look.font(bold=True))
    painter.setPen(colors.found_ink)
    inside = (plain.ascent() - plain.descent()) // 2 + 1 + plain.height() // 2
    painter.drawText(2, inside, "mmmm")
    painter.end()
    assert image.copy(box) == wanted
    view.deleteLater()


# 쉼표로 나눠 찾은 키워드


SAID = "바다 위 강아지 옆 생일 케이크"


def heard(word: str, excerpt: str | None, *, found: bool = True):
    return hit(r"C:\d\녹음.m4a", "audio", "speech", 2.0, excerpt=excerpt, moments=[Moment(2, 4, "speech", SAID)], info={"duration": "8"}) if found else None


def marked(window) -> list[str]:  # noqa: F811
    row = window.items[0].data(app.ROW)
    return [row.detail[start:start + size] for start, size in row.marks]


def test_every_keyword_in_the_excerpt_is_marked_in_the_list_as_in_the_preview(window):  # noqa: F811
    type_in(window, "바다, 강아지, 생일 케이크")
    one = joined(["바다", "강아지", "생일 케이크"], [heard("바다", told("«바다» 위 강아지 옆 생일 케이크")), heard("강아지", told("바다 위 «강아지» 옆 생일 케이크")),
                                          heard("생일 케이크", told("바다 위 강아지 옆 «생일» «케이크»"))])
    answer(window, one)
    assert marked(window) == ["바다", "강아지", "생일", "케이크"]
    assert window.items[0].data(app.ROW).marks == results.find_words(SAID, window._preview_words(one))


def test_a_keyword_found_in_another_form_or_not_found_at_all(window):  # noqa: F811
    """다른 키워드의 발췌에서 알게 된 꼴("running")도 칠하고, 겹친 자리는 하나로 잇는다. 이 파일에서 못 찾은 키워드는 칠하지 않는다."""
    type_in(window, "budget, run, 강아지")
    text = "The budget for running with 강아지"
    one = joined(["budget", "run", "강아지"], [hit(r"C:\d\a.txt", "doc", "chunk", 1, 2.0, excerpt=told("The «budget» for running with 강아지")),
                                           hit(r"C:\d\a.txt", "doc", "chunk", 1, 1.0, excerpt=told("The budget for «running» with 강아지")), None])
    answer(window, one)
    assert window.items[0].data(app.ROW).detail == text and marked(window) == ["budget", "running"]


def test_without_commas_only_what_the_search_marked_is_marked(window):  # noqa: F811
    type_in(window, "바다 강아지")
    answer(window, hit(r"C:\d\a.txt", "doc", "chunk", 1, excerpt=told("«바다» 위 강아지")))
    assert marked(window) == ["바다"]


# 받아쓴 문장


def test_sentences_are_measured_with_the_bold_words_they_are_drawn_with(pane):
    """굵어진 말 때문에 줄이 늘어도 다음 문장과 겹치지 않는다."""
    text = "wwww mmmm wwww mmmm wwww mmmm wwww mmmm"
    lines = [(float(i), i + 0.5, text) for i in range(4)]
    for width in range(160, 460, 3):
        pane.resize(width, 400)
        pane.show_lines(lines, [], 0.0)
        few = pane._layout(0).lineCount()
        pane.show_lines(lines, ["mmmm"], 0.0)             # 같은 글에서 다른 말을 찾았다
        if pane._layout(0).lineCount() > few:
            break
    else:
        raise AssertionError("굵어서 줄이 늘어나는 폭이 없다")
    pane.grab()
    assert pane._heights.tolist() == [pane._height_of(pane._layout(0))] * 4
    assert all(part.format.fontWeight() == QFont.Weight.Bold for part in pane._layout(0, chosen=True).formats())


# 미리보기의 본문


@pytest.fixture
def shown_preview(fonts):
    made = Preview()
    made.resize(420, 400)
    made.paint_with(look.LIGHT)
    made.show()
    yield made
    made.close()
    made.shutdown()
    made.deleteLater()


def right_of(view, at: int) -> int:
    cursor = QTextCursor(view.document())
    cursor.setPosition(at)
    return view.cursorRect(cursor).x()


@pytest.mark.parametrize("kind", ["doc", "code"])
def test_the_text_after_a_bold_word_moves_over(shown_preview, fonts, kind):
    preview, text = shown_preview, "😀 mmmm mmmm end\nplain mmmm"
    at = len("xx mmmm mmmm ")                              # 😀은 UTF-16으로 둘이다
    segment = {"doc": "chunk", "code": "lines"}[kind]
    views = {"doc": preview.text, "code": preview.code}
    places = []
    for words in (["없는말"], ["mmmm"]):
        preview.show_hit(hit(r"C:\d\a.txt", kind, segment, 1, body=text, segment_id=len(places)), words)
        view = views[kind]
        if kind == "code":
            at = 8 + len("xx mmmm mmmm ")
        QApplication.processEvents()
        places.append(right_of(view, at))
    font = look.code_font() if kind == "code" else look.font()
    heavy = QFont(font)
    heavy.setBold(True)
    more = 2 * (QFontMetrics(heavy).horizontalAdvance("mmmm") - QFontMetrics(font).horizontalAdvance("mmmm"))
    assert abs(places[1] - places[0] - more) <= 1 and (more > 0 or kind == "code")           # 고정폭 글꼴은 굵어도 폭이 같다
    formats = [part for block in (0, 1) for part in view.document().findBlockByNumber(block).layout().formats()]
    assert len(formats) == 3 == len(view.extraSelections()) and all(part.format.fontWeight() == QFont.Weight.Bold for part in formats)
    for colors in (look.DARK, look.LIGHT):                   # 밝기를 바꿔도 그대로다
        preview.paint_with(colors)
    assert abs(right_of(view, at) - places[1]) <= 1
    cursor = view.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    assert "font-weight" not in cursor.selection().toHtml().split("<body", 1)[1]            # 골라서 복사한 글은 굵지 않다


# 목록과 미리보기가 같은 것을 칠한다


SPLIT = unicodedata.normalize("NFD", "강아지")


@pytest.mark.parametrize("text, words, wanted", [
    (f"옆집 {SPLIT} 산책", ["강아지"], [SPLIT]),
    (f"😀{SPLIT}😀와 강아지, 👨‍👩‍👧{SPLIT}를", ["강아지"], [SPLIT, "강아지", SPLIT]),               # 조합형과 완성형이 섞였고 이모지가 붙었다
    (f"{unicodedata.normalize('NFD', '나무')} 바다 {unicodedata.normalize('NFD', '바다에서')}", ["바다"], ["바다", unicodedata.normalize("NFD", "바다")]),
    (unicodedata.normalize("NFD", "café start"), ["café", "art"], [unicodedata.normalize("NFD", "café")]),
    ("강\u00ad아지와 ２０２６년", ["강아지", "2026"], ["강\u00ad아지", "２０２６"]),
    ("강아지 산책", ["강아지"], ["강아지"]),
])
def test_words_are_found_where_they_are_in_the_original_letters(text, words, wanted):
    found = results.find_written(text, words)
    assert [text[start:start + size] for start, size in found] == wanted
    assert len(found) == len(results.find_words(search_text.normalized(text), words))
    assert search_text.is_normalized(text) == (search_text.normalized(text) == text)


@pytest.mark.parametrize("kind, segment", [("doc", "chunk"), ("code", "lines")])
def test_a_document_written_in_split_letters_is_marked_in_the_preview_as_in_the_list(shown_preview, tmp_path, kind, segment):
    body = f"첫 줄 😀\n😀 옆집 {SPLIT}와 강아지"
    with IndexStore(tmp_path / "index.sqlite") as store:
        file = store.upsert_file(r"C:\d\a.txt", kind, 1, 1.0, 1, 1)
        store.add_segment(file, kind=segment, modality="text", loc=1, text=body, vector=np.ones(DIM, np.float32) / DIM ** 0.5)
        store.finish(file, "done")
        store.commit()
        [one] = Searcher(store).search("강아지", None)
    assert one.body == body                                     # 미리보기의 글은 원문 그대로다
    row = app.result_row(one, False, ["강아지"])
    listed = [row.detail[start:start + size] for start, size in row.marks]
    assert listed == ["강아지와", "강아지"]
    shown_preview.show_hit(one, ["강아지", *listed])            # SearchWindow._preview_words
    view = shown_preview.text if kind == "doc" else shown_preview.code
    assert [part.cursor.selectedText() for part in view.extraSelections()] == [SPLIT + "와", "강아지"]
    block = view.document().findBlockByNumber(1)
    raw = block.text().encode("utf-16-le")                      # Qt의 자리는 UTF-16이다
    assert [raw[2 * part.start:2 * (part.start + part.length)].decode("utf-16-le") for part in block.layout().formats()] == [SPLIT + "와", "강아지"]


def test_a_sentence_in_split_letters_is_marked(pane):
    pane.show_lines([(0.0, 1.0, f"👍🏽{SPLIT} 이야기")], ["강아지"], 0.0)
    assert [(part.start, part.length) for part in pane._layout(0).formats()] == [(4, len(SPLIT))]


def korean_pdf(path, lines: list[str]) -> str:
    """글꼴이 없는 PC에서도 글과 자리가 나오는 한 쪽: 글자마다 폭이 20px인 네모를 스스로 그린다(Type 3)."""
    letters = sorted({letter for line in lines for letter in line})
    code = {letter: f"{number:02X}" for number, letter in enumerate(letters, 1)}
    table = "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n1 begincodespacerange <00> <FF> endcodespacerange\n" \
            f"{len(letters)} beginbfchar\n" + "\n".join(f"<{code[letter]}> <{ord(letter):04X}>" for letter in letters) + "\nendbfchar\nendcmap end end"
    drawn = "BT /F 20 Tf 40 TL 20 160 Td " + " ".join(f"<{''.join(code[letter] for letter in line)}> Tj T*" for line in lines) + " ET"
    glyph = "1000 0 0 0 1000 800 d1 0 760 1000 40 re f 0 0 1000 20 re f"
    names = [f"/g{number}" for number in range(1, len(letters) + 1)]
    parts = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
             "<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 200]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>", f"<</Length {len(drawn)}>>stream\n{drawn}\nendstream",
             f"<</Type/Font/Subtype/Type3/FontBBox[0 0 1000 800]/FontMatrix[.001 0 0 .001 0 0]/FirstChar 1/LastChar {len(letters)}/Widths[{'1000 ' * len(letters)}]"
             f"/Encoding<</Type/Encoding/Differences[1 {''.join(names)}]>>/CharProcs<<{''.join(f'{name} 6 0 R' for name in names)}>>/ToUnicode 7 0 R>>",
             f"<</Length {len(glyph)}>>stream\n{glyph}\nendstream", f"<</Length {len(table)}>>stream\n{table}\nendstream"]
    out, at = "%PDF-1.5\n", []
    for number, part in enumerate(parts, 1):
        at.append(len(out))
        out += f"{number} 0 obj{part}endobj\n"
    begin = len(out)
    out += f"xref\n0 {len(at) + 1}\n0000000000 65535 f \n" + "".join(f"{one:010} 00000 n \n" for one in at) + f"trailer<</Size {len(at) + 1}/Root 1 0 R>>\nstartxref\n{begin}\n%%EOF"
    path.write_bytes(out.encode("ascii"))
    return str(path)


def painted(path: str, words: list[str]) -> list[list[tuple[int, int]]]:
    """줄마다 칠한 글자 (몇 번째부터, 몇 글자). 글자 하나가 20px이다."""
    image, _, _ = pdf_page(path, 1, 400, words, "#ffce45")
    out = []
    for line in range(4):
        y = 200 - 160 + 40 * line - 2                           # 글자의 아래쪽
        on = [any(image.pixelColor(20 + 20 * n + dx, y + dy).name() == "#ffce45" for dx in range(3, 17) for dy in (-6, -3, 0)) for n in range(18)]
        begins = [n for n in range(18) if on[n] and not (n and on[n - 1])]
        out.append([(n, next((m for m in range(n, 18) if not on[m]), 18) - n) for n in begins])
    return out


def test_a_pdf_page_is_marked_by_the_same_rule_as_the_list(tmp_path):
    lines = ["start art arts", "2.101 2.10 2.100", "바다를 바다에서 푸른바다", SPLIT + " 강아지의"]
    path = korean_pdf(tmp_path / "a.pdf", lines)
    for query in ("art", "2.10", "바다", "바다를", "강아지가", "없는말"):
        words = app.search_words(query)
        wanted = [results.find_written(line, words) for line in lines]
        assert painted(path, words) == wanted, query
    assert painted(path, app.search_words("art"))[0] == [(6, 3), (10, 3)]          # "start"의 가운데는 아니다
    assert painted(path, app.search_words("바다에서"))[2] == [(0, 2), (4, 2), (11, 2)]       # 조사가 붙었거나 앞에 다른 말이 붙어도 칠한다
    assert painted(path, ["바다", "바다를"])[2] == [(0, 3), (4, 2), (11, 2)]                # 발췌에서 알게 된 꼴까지


# 1차 QA에서 나온 것


def stored(tmp_path, *bodies: str, kind: str = "doc", segment: str = "chunk") -> IndexStore:
    store = IndexStore(tmp_path / "index.sqlite")
    for number, body in enumerate(bodies):
        file = store.upsert_file(rf"C:\d\{number}.txt", kind, 1, 1.0, number + 1, 1)
        store.add_segment(file, kind=segment, modality="text", loc=1, text=body, excerpt=search_text.excerpt(body), vector=np.ones(DIM, np.float32) / DIM ** 0.5)
        store.finish(file, "done")
    store.commit()
    return store


def painted_words(row) -> list[str]:
    return [row.detail[start:start + size] for start, size in row.marks or []]


JAMO = [("ㄱㅏㄴㅏ", ["가나"], ["ㄱㅏㄴㅏ"]), ("바다 ㄱㅏㄴㅏ다", ["바다", "가나"], ["바다", "ㄱㅏㄴㅏ"]), ("ｶﾞ", ["ガ"], ["ｶﾞ"]), ("ﾊﾟﾊﾟとｶﾞｽ", ["ガス", "パパ"], ["ﾊﾟﾊﾟ", "ｶﾞｽ"]),
        ("ガス", ["ｶﾞｽ"], ["ガス"]), ("각", ["가"], [])]
HIDDEN = [("st\u00adart art", ["art"], ["art"]), ("st\u200dart art", ["start", "art"], ["st\u200dart", "art"]), ("inter\u00adnational", ["international", "national"], ["inter\u00adnational"]),
          ("바\u00ad다를", ["다를"], ["다를"]), (unicodedata.normalize("NFD", "éart"), ["art"], [])]


@pytest.mark.parametrize("text, words, wanted", JAMO + HIDDEN)
def test_letters_that_join_when_normalized_are_found_as_one_word(text, words, wanted):
    """여럿이 모여 한 글자가 되는 것은 모아서 정규화하고, 숨은 글자로 이어진 낱말의 안쪽에서 따로 찾지 않는다."""
    assert [text[start:start + size] for start, size in results.find_written(text, words)] == wanted


def test_normalizing_in_pieces_gives_the_same_text_and_every_letter_has_its_place():
    some, rng = ["ㄱ", "ㅏ", "ㄴ", "ﾞ", "ｶ", "가", "\u1100", "\u1161", "\u11ab", "e", "\u0301", "\u0323", "é", "２", "\u00ad", "\u200d", "\u200b", " ", "\n", "👨", "½", "ﬁ", "क", "\u093c", "ؤ", "و", "\u0654", "ا", "ﾡ", "ￂ", "¨"], random.Random(3)
    for _ in range(3000):
        text = "".join(rng.choices(some, k=rng.randint(1, 9)))
        normal, begins, ends = results._spread(text)
        assert normal == search_text.normalized(text) and len(begins) == len(ends) == len(normal)
        assert begins == sorted(begins) and all(0 <= begin < end <= len(text) for begin, end in zip(begins, ends))
    for code in range(0x110000):            # 앞의 글자와 합쳐지는 글자를 하나도 빠뜨리지 않는다
        parts = unicodedata.decomposition(chr(code)).split()
        if len(parts) == 2 and parts[0][0] != "<" and unicodedata.normalize("NFC", "".join(chr(int(part, 16)) for part in parts)) == chr(code):
            assert results._joins(chr(int(parts[1], 16))), hex(code)


@pytest.mark.parametrize("text, words, wanted", [
    ("가나다라", ["가나", "나다라"], [(0, 4)]), ("가나다라 나다", ["나다라", "가나", "나다"], [(0, 4), (5, 2)]), ("하하하 하하", ["하하"], [(0, 3), (4, 2)]),
    ("바다를 바다", ["바다", "바다를"], [(0, 3), (4, 2)]), ("바다바다", ["바다"], [(0, 2), (2, 2)]), ("12.10 2.10", ["12.10", "2.10", "10"], [(0, 5), (6, 4)]),
])
def test_matches_that_overlap_are_marked_from_end_to_end(text, words, wanted):
    assert results.find_words(text, words) == results.find_written(text, words) == wanted


def test_quotation_marks_in_the_text_are_not_taken_for_found_words(tmp_path, capsys, monkeypatch):
    bodies = ["바다 «인용» 강아지", "바다 «안 닫힘 강아지", "안 연 것» 바다 강아지", f"바다 {search_text.OPEN}숨은 글자{search_text.CLOSE} 강아지"]
    with stored(tmp_path, *bodies) as store:
        searcher = Searcher(store)
        for hit_ in searcher.search("바다", None):
            row = app.result_row(hit_, False, ["바다"])
            assert painted_words(row) == ["바다"] and row.detail == search_text.normalized(row.detail) == app.excerpt_text(hit_)
            assert ("«" in row.detail or "»" in row.detail) == any(mark in bodies[int(hit_.path[5])] for mark in "«»")
        for hit_ in searcher.search_each(["바다", "강아지"], None):
            row = app.result_row(hit_, False, app.SearchWindow._preview_words(SimpleNamespace(_words_for=lambda one: app.part_words(one.parts)), hit_))
            assert painted_words(row) == ["바다", "강아지"]
        # 뜻으로만 찾으면 색인해 둔 발췌(원문)를 보인다: 원문에 든 글자를 표시로 읽지 않는다
        for hit_ in searcher.search("없는말", np.ones(DIM, np.float32) / DIM ** 0.5):
            assert painted_words(app.result_row(hit_, False, ["없는말"])) == []
    assert command._seen(f"{search_text.OPEN}바다{search_text.CLOSE} 위") == "«바다» 위" and command._seen(None) is None


def test_the_place_where_a_line_is_cut_is_chosen_by_what_the_search_found(tmp_path, fonts):
    """더해서 칠한 키워드가 앞에 있어도, 좁은 줄에서 보이는 곳은 원래 찾은 말이다."""
    plain, bold = fonts
    with stored(tmp_path, "예산 " + "회의 " * 7 + "강아지", *["예산 " + "회의 " * 7 + "검토"] * 39) as store:
        [one, *_] = Searcher(store).search_each(["강아지", "예산"], None)
    window_ = SimpleNamespace(_words_for=lambda hit_: app.part_words(hit_.parts))
    row = app.result_row(one, False, app.SearchWindow._preview_words(window_, one))
    assert painted_words(row) == ["예산", "강아지"] and row.detail[row.lead:] == "강아지"
    wide = sum(size for _, _, size in results.fit(row.detail, row.marks, plain, bold, 9999))
    for width in range(90, wide - 10):           # 굵은 말 하나의 여백까지 다 들어갈 듯한 폭은 뺀다
        pieces = results.fit(row.detail, row.marks, plain, bold, width, row.lead)
        alone = results.fit(row.detail, [(row.lead, 3)], plain, bold, width)            # 더한 것이 없을 때
        assert ("강아지", True) in [piece[:2] for piece in pieces] and "".join(piece for piece, _, _ in pieces).lstrip("…") in row.detail
        assert ("예산", True) not in [piece[:2] for piece in pieces] and "".join(p for p, _, _ in pieces) == "".join(p for p, _, _ in alone)
    assert ("예산", True) in [piece[:2] for piece in results.fit(row.detail, row.marks, plain, bold, wide, row.lead)]          # 보이는 안에 있으면 칠한다


def test_the_list_draws_the_line_where_the_search_found_it(fonts):
    drawn = []
    for lead in (None, 30):
        view = results.ResultList()
        view.resize(260, 80)
        view.add(results.Row("메모.txt", "TXT", detail="예산 " + "회의 " * 9 + "강아지 이야기", marks=[(0, 2), (30, 3)], lead=lead), 0)
        drawn.append(view.viewport().grab().toImage())
        view.deleteLater()
    assert drawn[0] != drawn[1]


def selected(view) -> list[str]:
    return [part.cursor.selectedText() for part in view.extraSelections()]


@pytest.mark.parametrize("kind, segment", [("doc", "chunk"), ("code", "cells")])
@pytest.mark.parametrize("ending", ["\r\n", "\n", "\r"], ids=["crlf", "lf", "cr"])
def test_the_first_match_is_in_sight_whatever_ends_the_lines(shown_preview, kind, segment, ending):
    shown_preview.show_hit(hit(r"C:\d\a.txt", kind, segment, 1, body=f"😀 줄{ending}" * 100 + "바다 끝"), ["바다"])
    view = shown_preview.text if kind == "doc" else shown_preview.code
    assert selected(view) == ["바다"] and view.textCursor().block().text() == "바다 끝" and view.textCursor().positionInBlock() == 0


def test_a_break_inside_a_line_of_code_does_not_move_the_numbers(shown_preview):
    body = "a = 1\u2028b\r\n바다 = 2\u2029c\r\n바다 = 3"
    shown_preview.show_hit(hit(r"C:\d\a.py", "code", "lines", 7, body=body, focus=9), ["바다"])
    view = shown_preview.code
    assert view.blockCount() == 3 and selected(view) == ["바다", "바다"] and view.textCursor().block().text() == ">    9  바다 = 3"


def test_no_word_is_left_out_when_there_are_too_many_places(shown_preview):
    """한도는 그대로 두되 줄 번호는 세지 않고, 단어마다 나눠 쓴다."""
    def show(kind, segment, body, words):
        shown_preview.show_hit(hit(r"C:\d\a.txt", kind, segment, 1, body=body, segment_id=len(body)), words)
        return shown_preview.text if kind == "doc" else shown_preview.code

    lines = ["x"] * 600 + ["바다"]                                 # 줄 번호에 1이 500개 넘게 있다
    assert selected(show("code", "lines", "\n".join(lines), ["1", "바다"])) == ["바다"]
    found = selected(show("code", "lines", "\n".join(["1"] * 600 + ["바다"] * 3), ["1", "바다"]))
    assert len(found) == 500 and found.count("바다") == 3
    found = selected(show("doc", "chunk", "바다 " * 700 + "강아지 " * 700 + "고양이", ["바다", "강아지", "고양이"]))
    assert len(found) == 500 and found.count("고양이") == 1 and abs(found.count("바다") - found.count("강아지")) <= 1
    view = show("doc", "chunk", "바다 " * 700, ["바다"])            # 하나면 처음부터 500개
    assert [part.cursor.selectionStart() for part in view.extraSelections()] == list(range(0, 1500, 3))


def test_a_match_over_two_lines_is_bold_on_both(shown_preview):
    shown_preview.show_hit(hit(r"C:\d\a.txt", "doc", "chunk", 1, body="앞 바다\n\n강아지 뒤"), ["바다\n\n강아지"])
    document = shown_preview.text.document()
    formats = [[(part.start, part.length) for part in document.findBlockByNumber(number).layout().formats()] for number in range(3)]
    assert formats == [[(2, 2)], [], [(0, 3)]]


def test_a_word_cut_by_a_hyphen_at_the_end_of_a_line_is_marked_as_one(tmp_path):
    path = korean_pdf(tmp_path / "a.pdf", ["st-", "art art", "sea-art", "바-"])
    assert painted(path, ["start"]) == [[(0, 3)], [(0, 3)], [], []]
    assert painted(path, ["art"]) == [[], [(4, 3)], [(4, 3)], []]                  # 이어진 낱말의 가운데는 아니다
    assert painted(path, ["start", "art"]) == [[(0, 3)], [(0, 3), (4, 3)], [(4, 3)], []]


def wide_pdf(path, line: str) -> str:
    """한 줄이 긴 쪽. 글자마다 20이다."""
    import pypdfium2 as pdfium

    narrow = korean_pdf(path.with_name("narrow.pdf"), [line])
    with pdfium.PdfDocument(narrow) as pdf:
        page = pdf[0]
        page.set_mediabox(0, 0, 40 + 20 * len(line), 200)
        page.close()
        pdf.save(str(path))
    return str(path)


def test_no_keyword_is_left_out_of_a_crowded_pdf_page(tmp_path):
    line = "바다 " * 210 + "강아지"
    path = wide_pdf(tmp_path / "wide.pdf", line)

    def columns(words, **more) -> list[int]:
        """칠한 낱말의 번호."""
        image, _, _ = pdf_page(path, 1, 40 + 20 * len(line), words, "#ffce45", **more)
        scale = image.width() / (40 + 20 * len(line))
        y = round(image.height() * (1 - 158 / 200))
        return [n for n in range(211) if any(image.pixelColor(round((20 + 60 * n + dx) * scale), y + dy).name() == "#ffce45" for dx in (6, 10, 14) for dy in range(-2, 3))]

    assert columns(["강아지"]) == [210] and columns(["바다"]) == list(range(200))
    for words in (["강아지", "바다"], ["바다", "강아지"]):
        assert columns(words) == [*range(199), 210]
    # 쉼표 없이 찾은 것은 전처럼 앞의 단어부터 쓴다
    assert columns(["바다", "강아지"], several=False) == list(range(200)) and columns(["강아지", "바다"], several=False) == [*range(199), 210]


def test_only_a_search_with_commas_shares_the_marks_on_a_pdf_page(shown_preview, monkeypatch):
    jobs = []
    shown_preview._jobs.connect(jobs.append)
    one = hit(r"C:\d\a.pdf", "pdf", "page", 1)
    for shown in (one, joined(["바다", "강아지"], [one, one])):
        shown_preview.show_hit(shown, ["바다"])
        shown_preview._load()
    assert [job.several for job in jobs] == [False, True]


def test_sentences_without_a_found_word_are_measured_the_cheap_way_and_heights_are_exact(pane, monkeypatch):
    rng = random.Random(5)
    some = "바다 강아지를 Running budget 2026 meeting WWWW 회의에서 이야기하고 👍🏽 일정을 조정합니다 illicit Minimum".split() + [SPLIT]
    lines = [(float(n), n + 0.5, " ".join(rng.choices(some, k=rng.randint(1, 16)))) for n in range(150)]
    words = ["강아지", "Running", "2026", "WWWW", "Minimum"]
    bold, real = [], SentenceList._layout
    monkeypatch.setattr(SentenceList, "_layout", lambda self, row, chosen=False: bold.append(row) or real(self, row, chosen))
    for width in (180, 233, 300, 417, 600):
        pane.resize(width, 400)
        pane.show_lines(lines, words, 0.0)
        bold.clear()
        pane._known[:] = False
        pane._measure(range(len(lines)))
        found = {row for row in range(len(lines)) if results.find_written(lines[row][2], words)}
        assert set(bold) <= found and 0 < len(found) < len(lines) and len(bold) < len(found)
        assert pane._heights.tolist() == [pane._height_of(real(pane, row)) for row in range(len(lines))]


def test_measuring_stops_when_its_time_is_up(pane, monkeypatch):
    lines = [(float(n), n + 0.5, "바다 이야기") for n in range(400)]
    pane.show_lines(lines, ["바다"], 0.0)
    now = [0.0]
    monkeypatch.setattr(sentences.time, "perf_counter", lambda: now.__setitem__(0, now[0] + 0.001) or now[0])
    before = int(pane._known.sum())
    pane._measure_some()
    assert 0 < int(pane._known.sum()) - before <= round(sentences.SLICE * 1000) + 1 <= 11
    while not pane._known.all():             # 그래도 늘 앞으로 나아간다
        before = int(pane._known.sum())
        pane._measure_some()
        assert pane._known.sum() > before


def test_places_are_counted_as_qt_counts_them():
    text = "😀바다 👨‍👩‍👧 강아지 😀😀 끝"
    found = results.find_words(text, ["바다", "강아지", "😀", "끝"])
    raw = text.encode("utf-16-le")
    assert [raw[2 * start:2 * (start + size)].decode("utf-16-le") for start, size in sentences.utf16(text, found)] == [text[start:start + size] for start, size in found]


def test_sentences_looked_up_together_keep_their_own_places(pane):
    texts = ["바다", "", "\u0301바다 끝", "👍🏽 " + SPLIT, "강", "아지", "cafe\u0301 바다\n바다", "강아지"] * 20
    pane.show_lines([(float(n), n + 0.5, text) for n, text in enumerate(texts)], ["바다", "강아지", "café"], 0.0)
    for row, text in enumerate(texts):
        found = results.whole_letters(text, results.find_written(text, pane.words))
        assert pane._marks(row) == (sentences.utf16(text, found), [text[start:start + size] for start, size in found])
