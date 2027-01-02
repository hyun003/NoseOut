"""여러 키워드의 평가(scripts/eval_keywords*.py)가 세는 법과, 평가에 필요한 것이 없을 때의 안내."""

import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import eval_keywords as first  # noqa: E402
import eval_keywords_order as order  # noqa: E402
import eval_keywords_ways as ways  # noqa: E402
import make_keywords_data  # noqa: E402
import make_keywords_order_data  # noqa: E402
import make_keywords_ways_data  # noqa: E402


@pytest.fixture
def empty(tmp_path, monkeypatch):
    """평가에 필요한 것이 하나도 없는 저장소."""
    for module in (first, order, ways):
        monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / "evals").mkdir()
    for name in ("keywords", "keywords-order", "keywords-ways"):
        for file in (f"{name}.json", f"{name}-times.json"):
            (tmp_path / "evals" / file).write_bytes((ROOT / "evals" / file).read_bytes())
    monkeypatch.setattr(first, "need_engine", lambda: None)
    monkeypatch.setattr(order, "need_engine", lambda: None)
    monkeypatch.setattr(ways, "need_engine", lambda: None)
    return tmp_path


@pytest.mark.parametrize("module, args, told", [
    (first, [], "make_keywords_data.py --sounds"),
    (first, ["--speed"], "eval_keywords.py"),
    (order, ["--judge"], "make_keywords_order_data.py --sounds"),
    (order, ["--tune"], "eval_keywords.py"),
    (order, ["--look"], "make_keywords_order_data.py --sounds"),
    (order, ["--speed"], "make_keywords_order_data.py --sounds"),
    (ways, ["--index"], "make_keywords_ways_data.py --sounds"),
    (ways, ["--explore"], "eval_keywords_order.py --judge"),
    (ways, ["--final", "keywords-ways.json"], "make_keywords_ways_data.py --sounds"),
    (ways, ["--small", "keywords-order.json"], "eval_keywords_order.py --judge"),
    (ways, ["--edge", "keywords.json"], "eval_keywords_order.py --judge"),
    (ways, ["--speed"], "eval_keywords.py"),
])
def test_what_is_missing_and_how_to_make_it(empty, monkeypatch, module, args, told):
    """없는 색인을 sqlite가 빈 것으로 만들고 한참 뒤에 'no such table'로 끝나지 않는다."""
    monkeypatch.setattr(sys, "argv", ["eval", *args, *([] if module is not first else ["--db", str(empty / ".index" / "keywords.sqlite")])])
    with pytest.raises(SystemExit) as stopped:
        module.main()
    assert told in str(stopped.value) and "없습니다" in str(stopped.value)
    assert not list(empty.rglob("*.sqlite*")) and not (empty / "results").exists()


def test_one_missing_file_says_how_to_make_the_data(tmp_path):
    """폴더는 있고 소리 하나만 없을 때: 소리는 받은 녹음으로 만들어 저장소에 없다."""
    times = json.loads((ROOT / "evals" / "keywords-ways-times.json").read_text(encoding="utf-8"))
    base = tmp_path / "test_data_keywords_ways"
    for name in list(times)[1:]:
        (base / name).parent.mkdir(parents=True, exist_ok=True)
        (base / name).touch()
    with pytest.raises(SystemExit) as stopped:
        first.check({"queries": []}, times, base)
    assert list(times)[0] in str(stopped.value) and "make_keywords_ways_data.py --sounds" in str(stopped.value)


def test_every_index_says_how_it_is_made(empty, monkeypatch):
    """자료는 있고 앞 평가의 색인만 없을 때. 만들다 멈춘 것도 다 된 색인으로 쓰지 않는다."""
    monkeypatch.setattr(ways, "load", lambda name: ({"with": []}, {}, empty))
    with pytest.raises(SystemExit, match="keywords-order.sqlite"):
        ways.index(ways.LAST)
    (empty / ".index").mkdir(exist_ok=True)
    with sqlite3.connect(empty / ".index" / "keywords-order.sqlite") as made:
        made.execute("CREATE TABLE t (a)")
    made.close()

    def stopped(db, folders):
        raise KeyboardInterrupt

    monkeypatch.setattr(ways, "build", stopped)
    with pytest.raises(KeyboardInterrupt):
        ways.index(ways.LAST)
    assert not (empty / ".index" / "keywords-ways.sqlite").exists()
    monkeypatch.setattr(ways, "build", lambda db, folders: {})
    assert ways.index(ways.LAST).name == "keywords-ways.sqlite" and ways.LAST not in ways.SEEN


def test_the_engine_is_looked_for_first(tmp_path, monkeypatch):
    monkeypatch.setattr(first.engine, "TEXT_MODEL", tmp_path / "model.gguf")
    monkeypatch.setattr(first.engine, "SERVER_EXE", Path(sys.executable))
    with pytest.raises(SystemExit, match="model.gguf(.|\n)*prepare_runtime"):
        first.need_engine()


@pytest.mark.parametrize("maker", [make_keywords_data, make_keywords_order_data, make_keywords_ways_data])
def test_the_sounds_are_looked_for_before_anything_is_fetched(tmp_path, monkeypatch, maker):
    monkeypatch.setattr(sys, "argv", ["make", "--sounds", str(tmp_path)])
    with pytest.raises(SystemExit, match="eval_transcripts.py sounds"):
        maker.main()


def test_how_many_questions_have_an_answer():
    """문서에 적는 수: 답이 있는 질문은 50개이고, 어디에도 없는 것만 찾는 네 개는 따로다."""
    evals = json.loads((ROOT / "evals" / "keywords-ways.json").read_text(encoding="utf-8"))
    assert len(evals["queries"]) == 50 and all(q["expect"] for q in evals["queries"]) and len(evals["nothing"]) == 4


def test_results_are_kept_with_the_ones_before(tmp_path):
    """한 방법의 수는 한 줄이고, 파일 수(숫자)를 이름으로 쓴 것도 다시 읽힌다."""
    out = tmp_path / "results.json"
    ways.keep(out, "small", {1: {"가": {"top1": "3/4"}}, 20: {"마": {"top1": "4/4"}}})
    ways.keep(out, "final", {"ways": {"가": {"top1": 1, "first": "1/2"}}, "questions": {"가": [{"q": "바다", "rank": None}]}})
    assert json.loads(out.read_text(encoding="utf-8")) == {
        "small": {"1": {"가": {"top1": "3/4"}}, "20": {"마": {"top1": "4/4"}}},
        "final": {"ways": {"가": {"top1": 1, "first": "1/2"}}, "questions": {"가": [{"q": "바다", "rank": None}]}}}
    assert '   "가": {"top1": 1, "first": "1/2"}\n' in out.read_text(encoding="utf-8")
