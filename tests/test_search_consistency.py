"""검색하는 동안 색인이 바뀌어도 검색이 실패하거나 다른 파일의 내용을 보이지 않는지 (모델 없이, 만든 벡터로)."""

from pathlib import Path

import numpy as np
import pytest

from noseout.searcher import Searcher
from noseout.store import IndexStore
from test_store_searcher import unit


# 검색: 메모리의 벡터를 읽은 뒤 색인이 바뀐 경우


def add(store, path, text, vector) -> int:
    file = store.upsert_file(path, "doc", 1, 1.0, 1, 1)
    store.add_segment(file, "chunk", "text", loc=1, excerpt=text, text=text, vector=vector)
    store.finish(file, "done")
    return file


@pytest.fixture
def searching(tmp_path):
    """색인 연결(쓰기)과 검색 연결(읽기)을 앱처럼 따로 둔다. target.txt가 질의와 가장 가깝고 near.txt가 다음이다."""
    db = tmp_path / "index.sqlite"
    query = unit(1)
    with IndexStore(db) as writer:
        for n in range(40):
            add(writer, rf"C:\d\noise{n}.txt", f"noise {n}", unit(100 + n))
        near = query + 0.8 * unit(2)
        add(writer, r"C:\d\near.txt", "near words", near / np.linalg.norm(near))
        target = add(writer, r"C:\d\target.txt", "harbour lighthouse", query)
        writer.commit()
        with IndexStore(db) as reader:
            searcher = Searcher(reader)
            names = lambda text="zzz", **k: [Path(h.path.replace("\\", "/")).name       # noqa: E731
                                             for h in searcher.search(text, query, **k)]
            assert names()[:2] == ["target.txt", "near.txt"]
            yield writer, searcher, names, target, query


def test_removed_candidate_is_left_out(searching):
    writer, searcher, names, target, _ = searching
    writer.remove_file(target)
    writer.commit()
    assert names()[0] == "near.txt" and "target.txt" not in names()
    assert names(limit=1) == ["near.txt"]                    # 빠진 자리는 다음 결과가 채운다


def test_reindexed_candidate_is_left_out_until_reload(searching):
    writer, searcher, names, target, _ = searching
    old = writer.db.execute("SELECT MAX(id) FROM segments").fetchone()[0]
    assert add(writer, r"C:\d\target.txt", "cooking recipe", unit(3)) == target
    writer.commit()
    # 지운 구간의 번호를 같은 파일의 새 구간이 다시 쓴다: 번호만 보면 옛 점수로 새 내용을 보여 주게 된다
    assert writer.db.execute("SELECT MAX(id) FROM segments").fetchone()[0] == old
    assert names()[0] == "near.txt" and "target.txt" not in names()
    searcher.reload()
    assert names("cooking")[0:2].count("target.txt") == 1


def test_reused_numbers_never_show_another_file(searching):
    writer, searcher, names, target, query = searching
    writer.remove_file(target)
    other = add(writer, r"C:\private\other.txt", "unrelated secret", unit(4))
    writer.commit()
    assert other == target                                   # 파일 번호까지 다시 쓰였다
    assert not {"other.txt", "target.txt"} & set(names())
    # 옛 파일에 허용된 번호로 단어가 맞아도, 다른 파일이면 보이지 않는다
    assert names("unrelated", allowed_files={target}) == []
    # 내용(벡터)까지 같은 다른 파일
    writer.remove_file(other)
    assert add(writer, r"C:\private\copy.txt", "harbour lighthouse", query) == target
    writer.commit()
    assert "copy.txt" not in names(allowed_files={target})
    searcher.reload()
    assert names()[0] == "copy.txt"


def test_commit_in_the_middle_of_a_search(searching):
    """단어 순위를 매긴 뒤 발췌를 읽기 전에 색인이 그 파일을 지운다: 한 검색은 한 시점의 색인만 본다."""
    writer, searcher, names, target, _ = searching
    removed = []

    def trace(sql):
        if "snippet(" in sql and not removed:
            removed.append(True)
            writer.remove_file(target)
            writer.commit()

    searcher.store.db.set_trace_callback(trace)
    assert names("harbour")[0] == "target.txt" and removed
    searcher.store.db.set_trace_callback(None)
    assert not searcher.store.db.in_transaction              # 읽기 잠금을 남기지 않는다
    assert "target.txt" not in names("harbour")
