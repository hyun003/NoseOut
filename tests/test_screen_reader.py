"""화면 읽기 프로그램: 결과의 수를 한 번 읽어 주고, 누르고 쓰는 것에는 모두 이름이 있고, Tab은 보이는 차례대로 간다."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAccessible
from PySide6.QtWidgets import QAbstractButton, QAbstractItemView, QApplication, QComboBox, QKeySequenceEdit, QLineEdit, QPlainTextEdit, QTextEdit, QWidget

from noseout import controls
from test_look import opened  # noqa: F401
from test_settings import make_app, qt  # noqa: F401
from test_ui import FakeHit
from test_when_line import type_in, window  # noqa: F401


@pytest.fixture
def said(monkeypatch):
    out = []
    monkeypatch.setattr(controls, "announce", lambda widget, text: out.append(text))
    return out


def answer(window, text, count):  # noqa: F811
    window.show_name_results(window.request, text, [])
    window.show_results(window.request, text, [FakeHit(rf"C:\d\{i}.txt", "doc", "chunk", 1.0, "글") for i in range(count)])


def wait_out(window):  # noqa: F811
    """결과가 가라앉았다."""
    if window._tell.isActive():
        window._tell.stop()
        window._tell_results()


def test_the_number_is_read_once_when_the_results_settle(window, said):  # noqa: F811
    assert window._tell.isSingleShot() and window._tell.interval() >= 500
    type_in(window, "계약서")
    window.show_name_results(window.request, "계약서", [])
    wait_out(window)
    assert said == []                                       # 내용의 답을 기다린다
    answer(window, "계약서", 3)
    wait_out(window)
    assert said == ["파일 3개를 찾았습니다."]
    window._render()                                        # 같은 결과를 다시 그렸다
    wait_out(window)
    window._send(asked=False)                               # 색인이 바뀌어 저절로 다시 찾았다
    answer(window, "계약서", 4)
    wait_out(window)
    assert said == ["파일 3개를 찾았습니다."]
    type_in(window, "없는말")
    answer(window, "없는말", 0)
    wait_out(window)
    assert said[1:] == [window.status.text()] and said[1].startswith("맞는 파일이 없습니다.")


def test_nothing_is_read_while_typing_or_hidden(window, said):  # noqa: F811
    type_in(window, "계약")
    answer(window, "계약", 2)
    window.box.setText("계약서")                            # 이어서 친다
    assert window.debounce.isActive()
    wait_out(window)
    assert said == []
    window._send()
    answer(window, "계약서", 2)
    window.hide()
    wait_out(window)
    type_in(window, "")
    wait_out(window)
    assert said == []


def test_announcing_without_a_reader_does_nothing(window):  # noqa: F811
    controls.announce(window.box, "파일 3개를 찾았습니다.")
    controls.announce(window.box, "")


def name_of(widget: QWidget) -> str:
    return QAccessible.queryAccessibleInterface(widget).text(QAccessible.Text.Name)


def test_everything_that_is_pressed_or_typed_in_has_a_name(opened):  # noqa: F811
    window, settings = opened.window, opened.preferences
    window.when.hear("작년 영상")
    window.preview.show()
    for top in (window, settings, settings.licenses, opened.setup):
        for one in top.findChildren(QWidget):
            if one.window() is not top or not isinstance(one, (QAbstractButton, QAbstractItemView, QComboBox, QKeySequenceEdit, QLineEdit, QPlainTextEdit, QTextEdit)):
                continue
            if one.parent().inherits("QComboBoxPrivateContainer") or isinstance(one, QAbstractButton) and not one.text() and not one.isVisible() \
                    or one.objectName().startswith("qt_") and not isinstance(one, QLineEdit) or one.inherits("QLineEditIconButton"):
                continue                                    # Qt가 안에 둔 것과, 글이 정해질 때까지 감춘 단추
            assert name_of(one).strip(), (type(top).__name__, type(one).__name__, one.objectName())


def test_tab_goes_through_every_window_in_the_order_seen(opened):  # noqa: F811
    settings = opened.preferences

    def walk(top, first) -> list[QWidget]:
        out, one = [first], first
        while True:
            one = one.nextInFocusChain()
            if one is first:
                return out
            if one.isVisible() and one.isEnabled() and one.window() is top and one.focusPolicy() & Qt.FocusPolicy.TabFocus and one.focusProxy() is None:
                out.append(one)

    def check(top, seen):
        places = [(one.mapTo(top, QPoint()).y() + one.height() // 2, one.mapTo(top, QPoint()).x()) for one in seen]
        for (y, x), (later, right), one in zip(places, places[1:], seen[1:]):
            assert later > y - 14 and (later > y + 14 or right > x), (type(top).__name__, one.accessibleName())

    settings.resize(900, 2400)
    for fold in settings.findChildren(controls.Fold):
        fold.unfold()
    for tab in settings.TABS:
        settings.show_tab(tab)
        for _ in range(6):
            QApplication.processEvents()
        seen = walk(settings, settings.nav)
        assert len(seen) >= 3
        check(settings, seen[1:])
        wanted = {one for one in settings.pages.currentWidget().findChildren(QAbstractButton)
                  if one.isVisible() and one.isEnabled() and one.focusPolicy() & Qt.FocusPolicy.TabFocus}
        assert wanted <= set(seen)
    check(opened.setup, walk(opened.setup, opened.setup.rows[0].box))


def test_the_number_of_the_search_before_is_not_read(window, said):  # noqa: F811
    """날짜와 종류만으로 찾으면 내용의 답을 기다리지 않는다. 이름과 날짜의 답이 늦는 동안 앞 검색의 수를 말하지 않는다."""
    type_in(window, "회의")
    answer(window, "회의", 3)
    assert window._tell.isActive()
    type_in(window, "작년 영상")
    assert not window._tell.isActive()
    window._render()                                        # 답이 오기 전에 다시 그려도
    wait_out(window)
    assert said == []
    window.show_name_results(window.request, "작년 영상", [])
    wait_out(window)
    assert len(said) == 1 and said[0].startswith("맞는 파일이 없습니다.")


def test_the_number_waits_for_the_names_too(window, said):  # noqa: F811
    type_in(window, "회의")
    window.show_results(window.request, "회의", [FakeHit(r"C:\d\a.txt", "doc", "chunk", 1.0, "글")])
    wait_out(window)
    assert said == []
    window.show_name_results(window.request, "회의", [FakeHit(r"C:\d\회의.txt", "doc", "name", 1.0, "")])
    wait_out(window)
    assert said == ["파일 2개를 찾았습니다."]


def test_keywords_searched_apart_are_read_once_when_all_have_come(window, said):  # noqa: F811
    """키워드마다 따로 찾는 동안에는 말하지 않는다. 글자로 먼저 찾은 것(엔진이 켜지는 동안)과 다 찾은 것의 수가 같으면 한 번뿐이고, 한 문장으로 바꾸면 다른 검색이다."""
    text = "바다, 강아지"
    type_in(window, text)
    window.show_name_results(window.request, text, [])
    wait_out(window)
    assert said == []                                       # 키워드마다 찾는 중이다
    answer(window, text, 3)
    window._render()
    wait_out(window)
    wait_out(window)
    assert said == ["파일 3개를 찾았습니다."]
    window._send(asked=False)
    answer(window, text, 4)
    wait_out(window)
    assert len(said) == 1
    window.when.switch_join()
    wait_out(window)
    assert len(said) == 1                                   # 새 답이 오기 전에는 앞의 수를 말하지 않는다
    answer(window, text, 3)
    wait_out(window)
    assert said == ["파일 3개를 찾았습니다."] * 2


def test_the_number_is_read_again_when_a_condition_is_left_out(window, said):  # noqa: F811
    text = "작년 바다, 강아지 영상"
    type_in(window, text)
    answer(window, text, 2)
    wait_out(window)
    window.when.drop("date")
    answer(window, text, 2)
    wait_out(window)
    assert len(said) == 2 and said[0] == said[1]
