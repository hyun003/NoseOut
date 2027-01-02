"""결과 줄의 표시: 이름만 맞은 것, 소수의 강조."""

from pathlib import Path

import numpy as np
import pytest

from noseout import app
from noseout.results import ROW, find_words
from noseout.searcher import Searcher
from noseout.store import DIM, IndexStore
from excerpts import told
from test_names_app import name_hit
from test_ui import FakeHit, qt  # noqa: F401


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


@pytest.mark.parametrize("query, excerpt, marked", [
    ("합계 218.7", told("«합계» «218».7 만원"), ["합계", "218.7"]), ("6,252,000", told("합계 «6»,«252»,«000»"), ["6,252,000"]),
    ("218", told("«218».7 만원"), ["218"]), ("합계 218.7", told("«합계» 218"), ["합계"]), ("218.7", told("a «218» b"), ["218"]),
    ("2.10", told("«2».101 12.«10» 2.«10»"), ["2.10"]), ("2.10", told("«2».101 12.«10»"), []), ("2.10", told("«10»월 «2».«10»"), ["10", "2.10"]),
])
def test_a_decimal_is_marked_as_one_number(query, excerpt, marked):
    row = app.result_row(FakeHit(r"C:\d\a.txt", "doc", "chunk", 1.0, excerpt), False, app.search_words(query))
    assert [row.detail[start:start + size] for start, size in row.marks] == marked


def test_a_decimal_is_marked_in_the_preview():
    text = "합계 218.7 (218.70)"
    assert [text[a:a + n] for a, n in find_words(text, app.search_words("합계 218.7"))] == ["합계", "218.7", "218.7"]
    text = "2.101 12.10 1,210 2.10 2.100 10월 10.5"
    assert [(a, text[a:a + n]) for a, n in find_words(text, app.search_words("2.10"))] == [(18, "2.10"), (23, "2.10"), (29, "10")]
    assert find_words("12.10", app.search_words("10")) == [(3, 2)]          # "10"만 입력했으면 전처럼
