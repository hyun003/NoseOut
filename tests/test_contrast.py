"""글자와 바탕의 대비(4.5:1, 큰 글자 3:1)와 고대비의 색."""

import gc
import re
from collections import Counter
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QImage, QPalette
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel, QLineEdit, QMenu, QPlainTextEdit, QToolButton, QWidget

from noseout import controls, loading, look, parts_panel, results, sentences, start, uses
from test_look import opened  # noqa: F401
from test_preview import pdf
from test_settings import make_app, qt  # noqa: F401
from test_ui import FakeHit


def high(ground="#202020", ink="#ffffff", chosen="#8ee3f0", chosen_ink="#263b50", off="#a6a6a6") -> QPalette:
    palette = QPalette()
    for role, color in ((QPalette.ColorRole.Window, ground), (QPalette.ColorRole.WindowText, ink),
                        (QPalette.ColorRole.Highlight, chosen), (QPalette.ColorRole.HighlightedText, chosen_ink)):
        palette.setColor(role, QColor(color))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(off))
    return palette


def settle(times=8):
    for _ in range(times):
        QApplication.processEvents()


def colors_in(image: QImage) -> Counter:
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    pixels = np.frombuffer(image.constBits(), np.uint32).reshape(image.height(), -1)[:, :image.width()] & 0xFFFFFF
    return Counter({f"#{value:06x}": int(count) for value, count in zip(*np.unique(pixels, return_counts=True))})


def test_contrast_is_measured_as_wcag_does():
    assert look.contrast("#000000", "#FFFFFF") == pytest.approx(21) and look.contrast("#FFFFFF", "#FFFFFF") == 1
    assert look.contrast("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.01)


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
def test_every_pair_of_colors_can_be_read(colors):
    for ink, ground in ((colors.ink, colors.ground), (colors.sub, colors.ground), (colors.off, colors.ground), (colors.ink, colors.hover),
                        (colors.ink, colors.press), (colors.chosen_ink, colors.chosen), (colors.chosen_ink, colors.chosen_hover),
                        (colors.found_ink, colors.found)):
        assert look.contrast(ink, ground) >= 4.5, (ink, ground)
    for shape in (colors.edge, colors.grip):                # 글이 아닌 것: 칸과 단추의 테두리, 스크롤 손잡이
        assert look.contrast(shape, colors.ground) >= 3, shape


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
def test_every_text_on_every_window_can_be_read(opened, monkeypatch, colors):  # noqa: F811
    """글이 있는 것마다 크게 그려, 바탕과 가장 다른 색의 대비를 잰다. 안내 글과 쓸 수 없는 단추도 잰다."""
    monkeypatch.setattr(look, "current", lambda: colors)
    monkeypatch.setattr(look, "read_text_scale", lambda: 2.25)
    look.text_scale_changed()
    opened.restyle()
    window, settings = opened.window, opened.preferences
    window.offer_examples(["작년 사진"])
    window.notice.say("hotkey", "단축키를 쓸 수 없습니다.", "hotkey")
    window.ask.show_ask(start.Ask("media", "영상이 24개 있습니다."))
    for fold in settings.findChildren(controls.Fold):
        fold.unfold()
    settings.resize(1500, 2400)

    def check(top):
        settle()
        whole = top.grab().toImage()
        for one in top.findChildren(QWidget):
            if not isinstance(one, (QLabel, QAbstractButton, QLineEdit, QComboBox, QPlainTextEdit)) or isinstance(one, QToolButton) or not one.isVisible() or one.window() is not top.window():
                continue
            text = one.currentText() if isinstance(one, QComboBox) else one.toPlainText() if isinstance(one, QPlainTextEdit) else one.text()
            place = QRect(one.mapTo(top, QPoint()), one.size()).adjusted(4, 4, -4, -4).intersected(whole.rect())
            if not (text or getattr(one, "placeholderText", str)()) or place.isEmpty():
                continue
            seen = colors_in(whole.copy(place))
            ground = seen.most_common(1)[0][0]
            best = max(look.contrast(ground, name) for name, count in seen.items() if count >= 6)
            assert best >= 4.5, (type(one).__name__, one.accessibleName() or text, round(best, 2))

    for top in (window, opened.setup, settings.licenses):
        check(top)
    for tab in settings.TABS:
        settings.show_tab(tab)
        settle()
        check(settings.pages.currentWidget().widget())      # 아래로 밀어야 보이는 곳까지 통째로


def test_the_license_links_follow_the_light_even_when_nothing_told_them(qt, monkeypatch):  # noqa: F811
    """부품 안내를 만든 뒤 보이기 전에 밝기가 바뀌었다: 링크만 앞의 흐린 색으로 남지 않는다."""
    monkeypatch.setattr(look, "current", lambda: look.DARK)
    panel = parts_panel.PartsPanel()
    try:
        monkeypatch.setattr(look, "current", lambda: look.LIGHT)
        panel.show()
        assert all(look.LIGHT.ink in card.sources.text() and look.DARK.ink not in card.sources.text() for card in panel.cards.values())
    finally:
        panel.close_down()
        panel.close()


# 고대비


def test_every_window_follows_another_high_contrast_theme(opened, monkeypatch, qt):  # noqa: F811
    """고대비를 켠 채 다른 고대비 테마로 바꾸면 고대비인지는 그대로이고 색만 바뀐다."""
    was = QPalette(qt.palette())
    monkeypatch.setattr(look, "high_contrast", lambda: True)
    try:
        for palette in (high(), high("#fffaef", "#3d3d3d", "#903909", "#fff5e3")):
            qt.setPalette(palette)
            settle()
            colors = look.system(palette)
            for top in (opened.window.page, opened.preferences, opened.preferences.licenses, opened.setup):
                seen = colors_in(top.grab().toImage())
                assert seen.most_common(1)[0][0] == colors.ground and seen[colors.ink] > 50, type(top).__name__
            assert all(colors.ink in card.sources.text() for card in opened.preferences.parts.cards.values())
    finally:
        qt.setPalette(was)


@pytest.mark.parametrize("palette", [high(), high("#fffaef", "#3d3d3d", "#903909", "#fff5e3"), high("#000000", "#ffffff", "#202020", "#ffffff")],
                         ids=["dark", "light", "own"])
def test_found_words_stand_out_in_high_contrast_without_color(palette):
    colors = look.system(palette)
    assert look.contrast(colors.found, colors.ground) >= 3 and look.contrast(colors.found_ink, colors.found) >= 4.5
    assert colors.found_line and not look.LIGHT.found_line and not look.DARK.found_line
    assert look.contrast(look.on_paper(colors), "#000000") >= 4.5           # PDF의 검은 글자에 겹쳐도 읽힌다


def test_found_words_are_underlined_in_high_contrast(qt):  # noqa: F811
    view = sentences.SentenceList()
    view.words = ["얼룩말"]
    view.lines = [(0.0, 1.0, "초원의 얼룩말 무리")]
    for colors, lined in ((look.LIGHT, False), (look.system(high()), True)):
        view.colors = colors
        assert [part.format.fontUnderline() for part in view._layout(0, marked=True).formats()] == [lined]


@pytest.mark.parametrize("touched", [False, True], ids=["waiting", "chosen"])
def test_found_words_in_the_list_are_underlined_in_high_contrast(qt, touched):  # noqa: F811
    """찾은 말이 여럿이면(키워드마다) 저마다 긋는다. 고른 줄은 색이 뒤집혀도 같다. 밑줄이 있을 때와 없을 때의 그림을 견주어 그은 곳을 센다."""
    def lines(colors, marks) -> list[tuple[int, str]]:
        """그은 선마다 (길이, 색)."""
        pictures = []
        for one in (colors, replace(colors, found_line="")):
            view = results.ResultList()
            view.resize(420, 120)
            view.add(results.Row("메모.txt", "TXT", detail="aaaa bbbb cccc", marks=marks), 0)
            view.setCurrentRow(0)
            view.paint_with(one, touched)
            pictures.append(view.viewport().grab().toImage())
            view.deleteLater()
        new, old = pictures
        changed = [[x for x in range(new.width()) if new.pixel(x, y) != old.pixel(x, y)] for y in range(new.height())]
        row = max(range(new.height()), key=lambda y: len(changed[y]))
        starts = [x for x in changed[row] if x - 1 not in changed[row]]
        ends = [x for x in changed[row] if x + 1 not in changed[row]]
        return [(end - start + 1, new.pixelColor(start, row).name()) for start, end in zip(starts, ends)]

    for palette in (high(), high("#fffaef", "#3d3d3d", "#903909", "#fff5e3")):
        colors = look.system(palette)
        ink = QColor(colors.chosen if touched and colors.found == colors.chosen else colors.found_ink).name()
        for marks in ([(0, 4)], [(0, 4), (10, 4)]):
            found = lines(colors, marks)
            assert len(found) == len(marks) and all(length >= 20 and color == ink for length, color in found)
    assert lines(look.LIGHT, [(0, 4)]) == lines(look.DARK, [(0, 4)]) == []


def test_found_words_in_a_pdf_get_a_line_in_high_contrast(tmp_path):
    path = pdf(tmp_path / "a.pdf", ["striped zebra herd"])
    plain = loading.pdf_page(path, 1, 400, ["zebra"], look.LIGHT.found)[0]
    lined = loading.pdf_page(path, 1, 400, ["zebra"], look.LIGHT.found, True)[0]
    assert colors_in(lined)["#000000"] > colors_in(plain)["#000000"] + 20


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK, look.system(high()), look.system(high("#fffaef", "#3d3d3d", "#903909", "#fff5e3", "#676767"))],
                         ids=["light", "dark", "aquatic", "desert"])
def test_every_row_of_a_menu_can_be_read(qt, colors):  # noqa: F811
    """쓸 수 없는 항목도, 화살표로 그 위에 갔을 때도."""
    sheet = look.menu_sheet(colors)
    base = re.search(r"QMenu {[^}]*background: (#\w+)", sheet)[1]
    ink = re.search(r"QMenu {[^}]*[; ]color: (#\w+)", sheet)[1]
    for state in ("item", "item:selected", "item:disabled", "item:disabled:selected"):
        rule = re.search(rf"QMenu::{state} {{([^}}]*)}}", sheet)[1]
        ground, text = re.search(r"background: (#\w+)", rule), re.search(r"(?<!-)color: (#\w+)", rule)
        assert look.contrast(text[1] if text else ink, ground[1] if ground else base) >= 4.5, state


def test_open_menus_do_not_keep_the_colors_before(opened, monkeypatch):  # noqa: F811
    window = opened.window
    window.show()
    menu = window.uses.menu_for(FakeHit(r"C:\d\a.txt", "doc", "name", 1.0, ""))
    menu.popup(QPoint(0, 0))
    opened.tray_menu.popup(QPoint(0, 0))
    settle()
    colors = look.system(high())
    monkeypatch.setattr(look, "current", lambda: colors)
    opened.restyle()
    assert window.uses.menu is None                                      # 결과의 메뉴는 닫고
    assert colors.ground in opened.tray_menu.styleSheet()                # 작업 표시줄 아이콘의 메뉴는 바로 바뀐다
    settle()
    seen = colors_in(opened.tray_menu.grab().toImage())
    assert seen.most_common(1)[0][0] == colors.ground.lower()
    opened.tray_menu.close()


def test_a_menu_thrown_away_leaves_the_other_menus_alone(qt):  # noqa: F811
    """메뉴 하나가 사라질 때 함께 쓰던 모양까지 지워지면, 늘 살아 있는 트레이 메뉴가 지워진 것을 가리킨다."""
    kept, owner = QMenu(), QWidget()
    kept.addAction("검색 창 열기")
    other = QMenu(owner)
    for menu in (kept, other):
        uses.flat_menu(menu)
    del menu, other, owner
    gc.collect()
    settle()
    uses.flat_menu(QMenu())                                      # 다음 메뉴도 그대로 만든다
    kept.setStyleSheet(look.menu_sheet(look.DARK))
    assert look.DARK.ground.lower() in colors_in(kept.grab().toImage())
