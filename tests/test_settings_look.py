"""설정 창과 검색 창의 보이는 것과 키보드: 긴 이름, 글자 크기, 초점, 대비, 단추. 그려진 것과 실제 키로 확인한다."""

import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFontMetrics, QKeySequence, QPainter, QPixmap  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QWidget  # noqa: E402

from noseout import app, controls, look, results, services, start  # noqa: E402
from test_look import contrast  # noqa: E402
from test_settings import make_app  # noqa: E402,F401
from test_ui import qt  # noqa: E402,F401

LONG = "Annual_Report_Final_v2." * 5 + "끝"                 # 116자. 어디에서도 낱말 사이가 없다
SCALES = [1.0, 1.5, 2.25]


def settle() -> None:
    for _ in range(6):
        QApplication.processEvents()


@pytest.fixture
def narrow(make_app, monkeypatch):  # noqa: F811
    """가장 작은 크기의 설정 창."""
    def launch(tab, scale=1.0, **fields):
        monkeypatch.setattr(look, "_scale", scale)
        one, _ = make_app(app.Settings(**{"update_check": "off", **fields}))
        one.show_settings(tab)
        one.preferences.resize(one.preferences.minimumSize())
        for fold in one.preferences.findChildren(controls.Fold):
            fold.unfold()
        settle()
        return one
    return launch


def fits(dialog) -> None:
    """옆으로 밀지 않아도 되고, 보이는 글과 단추가 모두 창 안에 있고, 글의 높이가 모자라지 않다."""
    page = dialog.pages.currentWidget()
    assert page.horizontalScrollBar().maximum() == 0
    for one in page.widget().findChildren(QWidget):
        if one.isVisible() and isinstance(one, (QLabel, controls.Button, controls.Copyable)):
            left = one.mapTo(page.widget(), QPoint(0, 0)).x()
            assert 0 <= left and left + one.width() <= page.viewport().width(), (type(one).__name__, one.text()[:40])
            if isinstance(one, QLabel) and one.wordWrap():
                assert one.height() >= one.heightForWidth(one.width()), one.text()[:40]


@pytest.mark.parametrize("scale", SCALES)
def test_what_a_press_says_below_the_button_is_in_view(narrow, tmp_path, scale):
    """가장 작은 창에서도, 제외한 뒤의 안내와 모두 지우기의 결과가 누른 단추 아래의 화면 밖에 숨지 않는다."""
    def seen(widget):
        page = one.preferences.pages.currentWidget()
        top = widget.mapTo(page.viewport(), QPoint(0, 0)).y()
        return widget.isVisible() and top >= 0 and top + widget.height() <= page.viewport().height()

    (tmp_path / "문서" / "비밀").mkdir(parents=True)
    one = narrow("scope", scale, folders=[str(tmp_path / "문서")])
    page = one.preferences.pages.currentWidget()
    page.verticalScrollBar().setValue(one.folders.exclude_button.mapTo(page.widget(), QPoint(0, 0)).y() + one.folders.exclude_button.height()
                                      - page.viewport().height())
    assert one.folders.add_exclusion(str(tmp_path / "문서" / "비밀"))
    settle()
    assert app.WILL_ERASE in one.folders.excluded.undo.text.text() and seen(one.folders.excluded.undo)
    one.preferences.show_tab("status")
    settle()
    page = one.preferences.pages.currentWidget()
    page.verticalScrollBar().setValue(page.verticalScrollBar().maximum())
    window = one.preferences
    window.follow_erase()
    window.forget()
    window.show_erasing("저장된 내용을 지우는 중입니다…", busy=True)
    settle()
    assert seen(window.erase_note)
    window.failure_reason.setText("위의 내용이 길어진다 " * 60)
    window.failure_reason.show()
    settle()
    assert seen(window.erase_note)
    window.show_erasing("저장된 내용을 모두 지웠습니다. " * 3)
    settle()
    assert seen(window.erase_note)
    window._unfollow()
    page.verticalScrollBar().setValue(0)
    window.show_erasing("디스크에 빈 자리가 모자랍니다.")                    # 저절로 바뀐 안내는 읽던 곳을 움직이지 않는다
    settle()
    assert page.verticalScrollBar().value() == 0


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("part, field", [("included", "folders"), ("coding", "code_folders"), ("picked", "extra_files")])
def test_a_long_name_without_spaces_does_not_widen_the_page(narrow, scale, part, field):
    """뺐다는 안내에 든 긴 이름은 가운데에서도 접힌다. 되돌리기 단추가 창 밖으로 밀려나지 않는다."""
    one = narrow("code", scale, **{field: [f"D:\\{LONG}", "D:\\둘째"]})
    section = getattr(one.folders, part)
    section.list.setCurrentRow(0)
    section.take()
    section.trouble(f"D:\\{LONG} 폴더를 열 수 없습니다.")
    settle()
    assert LONG in section.undo.text.text() and section.undo.button.isVisible()
    fits(one.preferences)


@pytest.mark.parametrize("scale", SCALES)
def test_long_paths_in_the_status_do_not_widen_the_page(narrow, scale):
    path = f"D:\\{'a' * 130}.pdf"
    one = narrow("status", scale)
    dialog = one.preferences
    data = {"ai": {"exists": True, "done": 1, "partial": 0, "pending": 0, "failed": 1, "skipped": 0, "failures": [(path, "읽을 수 없습니다")]}}
    dialog.show_stats(data, {"speech": f"받아쓰는 중 1/3 · {LONG}.m4a 30%"})
    dialog.failures.setCurrentRow(0)
    one.folders.state.setText(f"3개 중 1개를 읽었습니다 · {LONG}.hwpx")
    one.folders.name_state.setText(f"모으는 중입니다. 새 이름 3개 · D:\\{LONG}")
    settle()
    fits(dialog)
    assert dialog.failure_reason.text().startswith(path)               # 글자가 끼어들지 않아 복사한 경로를 그대로 쓸 수 있다
    dialog.failure_reason.selectAll()
    assert dialog.failure_reason.textCursor().selectedText().split("\u2029")[0] == path


@pytest.mark.parametrize("scale", SCALES)
def test_long_names_in_the_search_window_stay_inside(narrow, scale):
    """검색 창의 안내와 아래 줄, 미리보기의 글도 긴 이름 때문에 창을 넓히지 않는다."""
    one = narrow("status", scale)
    window = one.window
    window.show()
    window.resize(window.minimumSize())
    settle()
    least = window.minimumSizeHint().width()
    window.status.setText(f"{LONG}.hwpx의 내용도 읽습니다.")
    window.notice.say("save", f"설정 파일을 저장하지 못했습니다({LONG}).")
    window.jobs.show_doing(start.Doing(f"{LONG}을 읽는 중입니다", "pause"))
    window.ask.show_ask(start.Ask("media", LONG))
    settle()
    assert window.minimumSizeHint().width() <= max(least, look.px(controls.Words.LEAST) + 200)
    for line in (window.notice, window.jobs):
        assert line.width() <= window.width() and line.height() >= 3 * QFontMetrics(look.font(look.SMALL)).height()


@pytest.mark.parametrize("scale", [1.0, 2.25])
def test_every_word_in_the_search_window_follows_the_text_size(narrow, monkeypatch, scale):
    """빈자리의 예시와 단추도 본문 크기다: 글자를 키워도 혼자 작게 남는 것이 없다."""
    one = narrow("general", scale)
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)          # 창이 앞에 나올 때 다시 읽는다
    one.preferences.close()
    window = one.window
    window.show()
    window.offer_examples(["이번 달 문서"])
    settle()
    window.empty.say("찾을 폴더를 아직 고르지 않았습니다.", "folders", ["이번 달 문서"])
    settle()
    font = look.font()
    font.setPixelSize(round(look.TEXT * scale))
    for widget in (window.empty.button, *window.empty.links, window.empty.text):
        assert widget.isVisible() and abs(widget.fontMetrics().height() - QFontMetrics(font).height()) <= 1, widget


def test_words_break_inside_a_long_word_only_when_they_must(qt):  # noqa: F811
    """짧은 글은 낱말 사이에서만 접는다."""
    short = controls.words("폴더를 뺐습니다. 되돌릴 수 있습니다.")
    plain = QLabel(short.text())
    plain.setWordWrap(True)
    for width in (80, 120, 400):
        assert short.heightForWidth(width) == plain.heightForWidth(width)
    long = controls.words(LONG)
    metrics = QFontMetrics(long.font())
    assert long.minimumSizeHint().width() <= look.px(controls.Words.LEAST)
    assert long.heightForWidth(200) >= metrics.height() * (metrics.horizontalAdvance(LONG) // 200)
    # 마지막 글자까지 그려진다
    long.resize(200, long.heightForWidth(200))
    image = long.grab().toImage()
    ground = image.pixelColor(199, 0)
    last = range(image.height() - metrics.height(), image.height())
    assert any(image.pixelColor(x, y) != ground for y in last for x in range(200))
    assert controls.words("<b>이름</b>").textFormat() == Qt.TextFormat.PlainText


@pytest.mark.parametrize("scale", SCALES)
def test_the_hotkey_is_shown_whole_after_the_text_grows(narrow, monkeypatch, scale):
    """설정 창이 열린 채 Windows의 텍스트 크기가 바뀌어도, 긴 단축키로 바꿔도 칸에 다 보인다."""
    one = narrow("general", 1.0, hotkey="Ctrl+Alt+Shift+Win+F12")
    one.preferences.resize(look.px(760), look.px(640))
    edit = one.preferences.hotkey_edit
    monkeypatch.setattr(look, "read_text_scale", lambda: scale)
    one._came_back(Qt.ApplicationState.ApplicationActive)
    settle()

    def whole():
        inner = edit.findChild(QLineEdit)
        shown = edit.keySequence().toString(QKeySequence.SequenceFormat.NativeText)
        room = one.preferences.pages.currentWidget().viewport().width() - 2 * look.PAD         # 창이 그보다 좁으면 있는 폭을 다 쓴다 (시험의 글꼴은 아주 넓다)
        return shown and (inner.width() - 14 >= QFontMetrics(look.font()).horizontalAdvance(shown) or edit.width() == room)
    assert whole()
    edit.setKeySequence(QKeySequence("Ctrl+Shift+Space"))
    settle()
    assert whole()
    edit.setKeySequence(QKeySequence("Ctrl+Alt+Shift+Meta+Backspace"))
    settle()
    assert whole()
    one.preferences.resize(one.preferences.minimumSize())
    settle()
    fits(one.preferences)
    edit.setKeySequence(QKeySequence("Ctrl+Shift+Space"))
    settle()
    assert whole()
    fits(one.preferences)


def test_what_dictation_does_is_said(narrow, monkeypatch):
    """받아쓰기의 설명은 부품이 있든 없든 보인다."""
    one = narrow("media")
    dialog = one.preferences
    for missing, said in ((["받아쓰기 엔진"], "아직 받지 않은 부품이 있어"), ([], "이 PC 안에서 천천히")):
        monkeypatch.setattr(one, "speech_missing", lambda missing=missing: missing)
        dialog.load(one.settings)
        settle()
        assert dialog.speech_note.isVisible() and said in dialog.speech_note.text()


# 키보드


def test_enter_presses_the_focused_button(narrow):
    """Space처럼 Enter로도 누른다. 다른 칸에서 누른 Enter는 단추를 누르지 않는다."""
    one = narrow("general")
    dialog = one.preferences
    dialog.activateWindow()
    pressed = []
    dialog.defaults_button.clicked.connect(lambda: pressed.append(1))
    QTest.keyClick(dialog.theme_box, Qt.Key.Key_Return)
    assert not pressed and dialog.isVisible()
    QTest.keyClick(dialog.defaults_button, Qt.Key.Key_Return)
    QTest.keyClick(dialog.defaults_button, Qt.Key.Key_Space)
    assert len(pressed) == 2
    QTest.keyClick(dialog.close_button, Qt.Key.Key_Return)
    assert not dialog.isVisible()


def tabbed(first) -> list:
    """`first`에서 Tab을 눌러 한 바퀴 도는 동안 초점이 오는 것들."""
    out, now = [first], first
    while (now := now.nextInFocusChain()) is not first:
        if now.isVisible() and now.isEnabled() and now.focusPolicy() & Qt.FocusPolicy.TabFocus and now.window() is first.window() and now.focusProxy() is None \
                and not isinstance(now.parentWidget(), controls.Keys):
            out.append(now)
    return out


def in_rows(widgets, page) -> bool:
    """위에서 아래로, 한 줄에서는 왼쪽에서 오른쪽으로 놓였다."""
    rows = []
    for widget in widgets:
        at = widget.mapTo(page, QPoint(0, 0))
        y = at.y() + widget.height() // 2
        rows.append((rows[-1][0] if rows and abs(rows[-1][0] - y) <= 8 else y, at.x()))
    return rows == sorted(rows)


def test_tab_in_the_first_window_reaches_an_added_folder_before_start(qt, tmp_path):  # noqa: F811
    from noseout import firstrun
    setup = firstrun.SetupDialog([("문서", "D:\\문서")], "C:\\", lambda *a: None, lambda path: None)
    setup.show()
    try:
        assert setup.add_folder(str(tmp_path))
        settle()
        order = tabbed(setup.rows[0].box)
        assert order[:2] == [row.box for row in setup.rows] and order[-1] is setup.ok_button and in_rows(order[:-2], setup)
        pressed = []
        setup.later_button.clicked.connect(lambda: pressed.append("나중에"))
        setup.ok_button.clicked.connect(lambda: pressed.append("시작"))
        QTest.keyClick(setup.later_button, Qt.Key.Key_Return)
        assert pressed == ["나중에"]
    finally:
        setup.counting.close()
        setup.close()


def test_tab_in_the_search_window_follows_what_is_shown(narrow):
    window = narrow("general").window
    window.show()
    window.resize(700, 600)
    window.notice.say("hotkey", "단축키를 쓸 수 없습니다.", "hotkey")
    window.ask.show_ask(start.Ask("media", "영상이 3개 있습니다."))
    window.ask.allow(True)
    settle()
    assert in_rows(tabbed(window.box), window)


@pytest.mark.parametrize("tab", list(app.SettingsDialog.TABS))
def test_tab_moves_in_the_order_things_are_shown(narrow, tab):
    """Tab은 묶음 고르기에서 시작해 위에서 아래로, 마지막에 닫기로 간다."""
    one = narrow(tab)
    dialog, page = one.preferences, one.preferences.pages.currentWidget().widget()
    order = tabbed(dialog.nav)
    assert order[-1] is dialog.close_button and len(order) > 4
    assert in_rows(order[1:-1], page)


def border(widget, colors) -> QColor:
    image = widget.grab().toImage()
    return image.pixelColor(image.width() // 2, 0)


@pytest.mark.parametrize("colors", [look.LIGHT, look.DARK], ids=["light", "dark"])
def test_borders_and_handles_can_be_seen(narrow, monkeypatch, colors):
    """목록과 기록의 테두리, 스크롤 손잡이는 바탕과 3:1 이상. 묶음 고르기에 초점이 오면 그것이 보인다."""
    monkeypatch.setattr(look, "current", lambda: colors)
    one = narrow("status", folders=[f"D:\\{i}" for i in range(12)])
    dialog = one.preferences
    one.restyle()
    one.folders.log.setPlainText("\n".join(map(str, range(60))))
    settle()
    for box in (dialog.failures, one.folders.log):
        assert contrast(border(box, colors).name(), colors.ground) >= 3, box
    for area in (one.folders.log, dialog.pages.currentWidget()):
        bar = area.verticalScrollBar()
        assert bar.isVisible() and bar.maximum() > 0
        bar.setValue(0)
        settle()
        image = bar.grab().toImage()
        assert contrast(image.pixelColor(image.width() // 2, 6).name(), colors.ground) >= 3
    dialog.show_tab("folders")
    settle()
    assert contrast(border(one.folders.included.list, colors).name(), colors.ground) >= 3
    dialog.activateWindow()
    shots = []
    for widget in (dialog.nav, dialog.close_button):
        widget.setFocus()
        settle()
        assert widget.hasFocus()
        shots.append(dialog.nav.grab().toImage())
    assert shots[0] != shots[1]
    inked = sum(shots[0].pixelColor(x, 0).name().upper() == colors.ink for x in range(shots[0].width()))
    assert inked > shots[0].width() * 0.9


# 결과 목록의 확장자


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize("name", ["DOCX", "XLSX", "PPTX", "HWPX", "M4A", "폴더", "WWWWWW"])
def test_file_kinds_fit_their_box(qt, monkeypatch, scale, name):  # noqa: F811
    """글자를 크게 해도 작은 칸 안에 다 들어간다."""
    monkeypatch.setattr(look, "_scale", scale)
    colors = look.LIGHT
    canvas = QPixmap(200, 100)
    canvas.fill(QColor(colors.ground))
    painter = QPainter(canvas)
    view = results.ResultList()
    box = QRect(50, 20, *look.THUMB)
    view.itemDelegate()._box(painter, box, results.Row("이름", name), colors, False)
    painter.end()
    image = canvas.toImage()
    drawn = [(x, y) for x in range(200) for y in range(100) if image.pixelColor(x, y) != QColor(colors.ground)
             and not (x in (box.left(), box.right()) or y in (box.top(), box.bottom()))]
    assert drawn and all(box.left() + 2 < x < box.right() - 2 and box.contains(x, y) for x, y in drawn)
    assert QFontMetrics(results.badge_font(name, box.width() - 6)).horizontalAdvance(name) <= box.width() - 6


# 쉬운 말


def test_choices_say_what_they_do(narrow):
    """편집기, 관리자 권한, 처음 값으로의 설명이 실제와 같다."""
    one = narrow("code")
    folders, dialog = one.folders, one.preferences
    assert folders.editor_box.itemText(folders.editor_box.findData("notepad")) == "메모장 (줄 위치로 열지 못함)"
    folders.show_method_state({"method": "ntfs", "roots": {}})
    assert "고를 때" in folders.method_state.text() and "다시 모으기" in folders.method_state.text()
    row = dialog.defaults_button.parentWidget()
    assert "받아쓰기" in row.title.text() and "새 버전 알리기는 꺼집니다" in row.note.text()
    shown = "\n".join([*(one.text() for one in dialog.findChildren(QLabel)), *app.NAME_METHODS.values(), *services.FILE_PROBLEMS.values(),
                       *(say(problem) for say in (services.folder_message, services.name_folder_message) for problem in ("link or junction", "system folder", ""))])
    assert not re.search("정션|온디맨드|걷기|볼륨|MFT|USN|저널", shown)


def test_starting_does_not_wait_for_the_settings_window(make_app):
    """설정 창의 색을 입히는 수십 ms는 검색 창이 뜬 뒤에 쓴다. 그 전에 열어도 다 입힌 채로 보인다."""
    one, _ = make_app(app.Settings(update_check="off"))
    assert one.preferences.styleSheet() == ""
    one.show_settings("general")
    assert one.preferences.styleSheet() != "" and one.preferences.nav.width() > 60


def test_no_stray_window_appears_while_starting(qt, make_app):  # noqa: F811
    """붙을 곳이 정해지기 전에 보이라고 한 글이나 목록은 저 혼자 창이 되었다 사라진다: 켤 때마다 번쩍이고 그만큼 늦게 켜진다."""
    class Watch(QObject):
        seen: list[str] = []

        def eventFilter(self, widget, event):  # noqa: N802
            if event.type() == QEvent.Type.Show and isinstance(widget, QWidget) and widget.isWindow():
                self.seen.append(type(widget).__name__)
            return False
    watch = Watch()
    qt.installEventFilter(watch)
    try:
        one, _ = make_app(app.Settings(update_check="off"))
        for tab in ("scope", "general", "parts", "status"):
            one.show_settings(tab)
        settle()
    finally:
        qt.removeEventFilter(watch)
    assert set(watch.seen) <= {"SearchWindow", "SettingsDialog"}
