"""결과 줄의 표시: 이름만 맞은 것, 소수의 강조."""

from pathlib import Path

import numpy as np

from noseout import app
from noseout.results import ROW
from noseout.searcher import Searcher
from noseout.store import DIM, IndexStore
from test_names_app import name_hit
from test_ui import qt  # noqa: F401


def test_a_file_that_could_not_be_read_is_marked_as_a_name_match(qt, tmp_path):  # noqa: F811
    with IndexStore(tmp_path / "index.sqlite") as store:
        for number, (name, text) in enumerate({"보고서 잠김.hwp": None, "보고서 열림.txt": "보고서의 본문"}.items()):
            file = store.upsert_file(rf"C:\d\{name}", "doc", 1, 1.0, number, 1)
            if text:
                store.add_segment(file, kind="chunk", modality="text", loc=1, text=text, vector=np.ones(DIM, np.float32) / DIM ** 0.5)
            store.finish(file, "done" if text else "skipped")
        store.commit()
        hits = Searcher(store).search("보고서", None)
    assert {Path(hit.path).name: hit.named for hit in hits} == {"보고서 잠김.hwp": True, "보고서 열림.txt": False}
    window = app.SearchWindow()
    window.engine_is_ready("준비됨")
    window.box.setText("보고서")
    window._send()
    window.show_name_results(window.request, "보고서", [name_hit(hit.path) for hit in hits])
    window.show_results(window.request, "보고서", hits)
    marks = {item.data(ROW).title: item.data(ROW).right.split(" · ")[0] for item in window.items}
    assert marks == {"보고서 잠김.hwp": "이름", "보고서 열림.txt": "이름·내용"}
    window.close()
