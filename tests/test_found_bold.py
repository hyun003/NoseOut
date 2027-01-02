"""찾은 말을 노랑과 함께 굵게: 굵은 글은 폭이 다르므로 줄이기와 칠하기와 줄바꿈이 그린 글과 맞아야 한다. 쉼표로 나눠 찾은 키워드는 목록에서도 모두 칠한다."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QImage, QPainter, QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import app, look, results  # noqa: E402
from noseout.preview import Preview  # noqa: E402
from noseout.searcher import Moment, joined  # noqa: E402
from noseout.sentences import SentenceList  # noqa: E402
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
            assert not found or piece in found_words or piece.endswith("…") and any(word.startswith(piece[:-1]) for word in found_words)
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
    one = joined(["바다", "강아지", "생일 케이크"], [heard("바다", "«바다» 위 강아지 옆 생일 케이크"), heard("강아지", "바다 위 «강아지» 옆 생일 케이크"),
                                          heard("생일 케이크", "바다 위 강아지 옆 «생일» «케이크»")])
    answer(window, one)
    assert marked(window) == ["바다", "강아지", "생일", "케이크"]
    assert window.items[0].data(app.ROW).marks == results.find_words(SAID, window._preview_words(one))


def test_a_keyword_found_in_another_form_or_not_found_at_all(window):  # noqa: F811
    """다른 키워드의 발췌에서 알게 된 꼴("running")도 칠하고, 겹친 자리는 하나로 잇는다. 이 파일에서 못 찾은 키워드는 칠하지 않는다."""
    type_in(window, "budget, run, 강아지")
    text = "The budget for running with 강아지"
    one = joined(["budget", "run", "강아지"], [hit(r"C:\d\a.txt", "doc", "chunk", 1, 2.0, excerpt="The «budget» for running with 강아지"),
                                           hit(r"C:\d\a.txt", "doc", "chunk", 1, 1.0, excerpt="The budget for «running» with 강아지"), None])
    answer(window, one)
    assert window.items[0].data(app.ROW).detail == text and marked(window) == ["budget", "running"]


def test_without_commas_only_what_the_search_marked_is_marked(window):  # noqa: F811
    type_in(window, "바다 강아지")
    answer(window, hit(r"C:\d\a.txt", "doc", "chunk", 1, excerpt="«바다» 위 강아지"))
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
