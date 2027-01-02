"""test_real_clipboard.py가 띄우는 진짜 검색 창. 지금 모습을 파일에 적고, 그만두라는 파일이 생기면 끝난다.

python real_window.py <상태 파일> <그만둘 파일> <찾은 파일>...      창을 띄운다. 상태 파일 옆의 do에 적힌 일을 한다:
    summon(단축키를 누른 것처럼 창을 부른다), again(같은 결과를 거꾸로 다시 받는다), front <창 번호>(다른 창을 앞으로)
python real_window.py --put <file|text> <경로>                    클립보드에 넣고 바로 끝난다"""

import ctypes
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from noseout import app, uses
from noseout.searcher import Hit


def main() -> int:
    qt = QApplication(sys.argv[:1])
    if sys.argv[1] == "--put":
        make = uses.clipboard_file if sys.argv[2] == "file" else uses.clipboard_text
        uses.put(make(sys.argv[3]))                  # 넣지 못하면 NotCopied로 끝난다
        return 0
    state, stop, paths = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3:]
    drags, used, answers = [], [], []

    class Drag(uses.QDrag):
        def exec(self, *actions):
            answers.append(super().exec(*actions).name)
            return uses.Qt.DropAction.IgnoreAction

    uses.QDrag = Drag
    run = uses.Uses.run_drag
    uses.Uses.run_drag = staticmethod(lambda drag: (run(drag), drags.append("done")))
    app.opener.open_result = lambda path, *_: used.append(path)
    app.opener.reveal = lambda path: used.append(path)
    window = app.SearchWindow()
    window.engine_is_ready("준비됨")
    window.setGeometry(20, 60, 480, 480)
    window.summon()
    window.box.setText("얼룩말")
    window._send()

    def answer(paths) -> None:
        hits = [Hit(path, "doc", 1.0, None, None, "얼룩말", "chunk", 0, 1.0, "얼룩말", {}) for path in paths]
        for hit in hits:
            hit.is_dir = os.path.isdir(hit.path)
        window.show_results(window.request, "얼룩말", hits)

    answer(paths)
    todo = state.with_name("do")

    def work() -> None:
        try:
            what, _, more = todo.read_text(encoding="utf-8").partition(" ")
            todo.unlink()
        except OSError:
            return
        if what == "summon":
            window.summon()
        elif what == "again":
            answer([hit.path for hit in reversed(window.hits)])
        elif what == "front":
            ctypes.WinDLL("user32").SetForegroundWindow(ctypes.c_void_p(int(more)))

    until = time.monotonic() + 90

    def tell() -> None:
        if stop.exists() or time.monotonic() > until:
            window.hide()
            window.shutdown()
            qt.quit()
            return
        work()
        view, ratio = window.list, window.devicePixelRatioF()
        middle = [view.viewport().mapToGlobal(view.visualItemRect(item).center()) for item in window.items]
        menu = window.uses.menu
        text = json.dumps({"active": window.isActiveWindow(), "visible": window.isVisible(), "expanded": window.expanded, "touched": window.touched,
                           "chosen": window.current_hit().path, "first": window.hits[0].path, "answers": answers, "told": "" if window.uses.told.isHidden() else window.uses.told.text(),
                           "menu": [action.text() for action in menu.actions()] if menu is not None and menu.isVisible() else None,
                           "focus": window.box.hasFocus(), "rows": [[at.x() * ratio, at.y() * ratio] for at in middle],
                           "dragging": window.uses.dragging, "drags": len(drags), "used": used, "capture": window.capture is not None,
                           "text": window.box.text()})
        part = state.with_suffix(".part")
        try:
            part.write_text(text, encoding="utf-8")
            os.replace(part, state)
        except OSError:
            pass                                     # 읽는 중이다: 다음에 적는다

    timer = QTimer(interval=50)
    timer.timeout.connect(tell)
    timer.start()
    return qt.exec()


if __name__ == "__main__":
    raise SystemExit(main())
