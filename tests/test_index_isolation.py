"""파일 하나의 실패가 색인 전체를 멈추지 않는지, 엔진·DB 장애와 파일 탓을 가르는지 (모델 없이)."""

import hashlib
import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pytest
import requests

from noseout import engine, ocr
from noseout.indexer import DOC_STEP, Indexer
from noseout.store import DIM, IndexStore
from test_review_fixes import LONG, FakeEmbedder, folder_with


def states(store) -> dict[str, str]:
    return {Path(path).name: state for path, state in store.db.execute("SELECT path, state FROM files")}


# 색인: 파일 하나의 예상 밖 예외


def broken_table_docx(path: Path) -> None:
    """python-docx가 열 수는 있지만 표를 읽을 때 ValueError를 내는 문서 (세로로 합친 칸의 윗줄에 그 칸이 없다)."""
    import docx
    from docx.oxml import OxmlElement

    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    top, bottom = table.rows[0]._tr, table.rows[1]._tr
    for cell in list(top.tc_lst):
        top.remove(cell)
    bottom.tc_lst[0].get_or_add_tcPr().append(OxmlElement("w:vMerge"))
    document.save(path)


def test_file_with_unexpected_error_does_not_stop_the_others(tmp_path):
    root = folder_with(tmp_path, {"one.txt": LONG, "two.txt": LONG})
    broken_table_docx(root / "broken.docx")
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"broken.docx": "failed", "one.txt": "done", "two.txt": "done"}
        reason = next(r for path, r in report.results.items() if path.endswith("broken.docx"))
        assert reason.startswith("failed: unexpected ValueError")
        # 바뀌지 않은 실패 파일을 매번 다시 읽지 않는다
        assert Indexer(store, FakeEmbedder()).sync([root]).results == {}


def test_unexpected_error_rolls_back_only_that_file(tmp_path, monkeypatch):
    from PIL import Image

    root = folder_with(tmp_path, {"one.txt": LONG})
    Image.new("RGB", (400, 300), "white").save(root / "Screenshot 1.png")

    def broken(_path):
        raise KeyError("짝 없는 글자 \ud83d")      # 이 문구를 그대로 적으면 실패 기록 자체가 실패한다

    monkeypatch.setattr(ocr, "text_of_image", broken)       # 그림 벡터를 넣은 뒤에 난다
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, FakeEmbedder()).sync([root])
        assert states(store) == {"Screenshot 1.png": "failed", "one.txt": "done"}
        kinds = [k for (k,) in store.db.execute("SELECT s.kind FROM segments s JOIN files f ON f.id = s.file "
                                                "WHERE f.path LIKE '%.png'")]
        assert kinds == ["name"]


def test_unexpected_error_in_a_later_step_keeps_what_was_read(tmp_path):
    root = folder_with(tmp_path, {"long.txt": "\n\n".join(f"Part {n}. {LONG * 4}" for n in range(DOC_STEP + 20)),
                                  "short.txt": LONG})

    class Later(FakeEmbedder):
        def embed_texts(self, texts):
            if any(f"Part {DOC_STEP + 10}." in t for t in texts):
                raise ValueError("bad chunk")
            return super().embed_texts(texts)

    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Later()).sync([root])
        assert states(store) == {"long.txt": "done", "short.txt": "done"}
        chunks = store.db.execute("SELECT COUNT(*) FROM segments s JOIN files f ON f.id = s.file "
                                  "WHERE f.path LIKE '%long.txt' AND s.kind = 'chunk'").fetchone()[0]
        assert chunks == DOC_STEP and store.partial() == []


class Refusing(FakeEmbedder):
    """본문에 REFUSE가 든 입력만 거절하는 엔진."""

    def embed_texts(self, texts):
        if any("REFUSE" in t for t in texts):
            raise engine.InputRejected("engine rejected this input (HTTP 500)")
        return super().embed_texts(texts)


def test_input_the_engine_rejects_fails_only_that_file(tmp_path):
    root = folder_with(tmp_path, {"a.txt": "REFUSE " + LONG, "b.txt": LONG, "c.txt": LONG})
    with IndexStore(tmp_path / "index.sqlite") as store:
        Indexer(store, Refusing()).sync([root])
        assert states(store) == {"a.txt": "failed", "b.txt": "done", "c.txt": "done"}


def test_index_database_error_still_stops_everything(tmp_path, monkeypatch):
    root = folder_with(tmp_path, {"one.txt": LONG, "two.txt": LONG})
    with IndexStore(tmp_path / "index.sqlite") as store:
        def full(*args, **kwargs):
            raise sqlite3.OperationalError("database or disk is full")

        monkeypatch.setattr(store, "add_segment", full)
        with pytest.raises(sqlite3.OperationalError):
            Indexer(store, FakeEmbedder()).sync([root])
        assert set(states(store).values()) == {"pending"}


@pytest.mark.parametrize("error", [RuntimeError("llama-server exited with 1"),
                                   TimeoutError("llama-server did not become ready"),
                                   FileNotFoundError(2, "engine file not found", "llama-server.exe")],
                         ids=["exited", "timeout", "missing"])
def test_engine_that_does_not_start_is_not_blamed_on_files(tmp_path, error):
    root = folder_with(tmp_path, {"one.txt": LONG, "two.txt": LONG})
    starts = []

    def factory():
        starts.append(True)
        raise error

    with IndexStore(tmp_path / "index.sqlite") as store:
        with pytest.raises(type(error)):
            Indexer(store, factory).sync([root])
        assert set(states(store).values()) == {"pending"} and len(starts) == 1    # 파일마다 다시 띄우지 않는다


# 엔진: 입력 거절과 엔진 장애의 구분 (llama-server 대신 작은 HTTP 서버)


def unit(content) -> list[float]:
    """입력마다 다른, 길이 1인 벡터."""
    vector = np.random.default_rng(list(hashlib.sha256(json.dumps(content).encode()).digest())).standard_normal(DIM)
    return (vector / np.linalg.norm(vector)).tolist()


@pytest.fixture
def fake_server():
    """`refuse(payload)`가 참인 요청에 500을 준다. "cut"을 돌려주면 응답 없이 연결을 끊는다."""
    rule = {"refuse": lambda payload: False}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            verdict = rule["refuse"](payload)
            if verdict == "cut":
                self.close_connection = True
                return
            if self.path == "/tokenize":
                body = {"tokens": [2, len(payload["content"]), 1]}
            else:
                asked = payload["content"] if isinstance(payload["content"], list) else [payload["content"]]
                body = [{"index": i, "embedding": [unit(one)]} for i, one in enumerate(asked)]
            data = json.dumps({"error": "refused"} if verdict else body).encode()
            self.send_response(500 if verdict else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    embedder = engine.Embedder.__new__(engine.Embedder)      # 서버 프로세스 없이 HTTP 부분만
    embedder.http, embedder.eos = requests.Session(), 1
    embedder.http.trust_env = False
    embedder.url = f"http://127.0.0.1:{server.server_port}"
    yield embedder, rule
    embedder.http.close()
    server.shutdown()
    server.server_close()


def test_engine_tells_a_refused_text_from_a_broken_engine(fake_server):
    embedder, rule = fake_server
    assert embedder.embed_texts(["hello", "world"]).shape == (2, DIM)
    rule["refuse"] = lambda payload: "REFUSE" in str(payload["content"])       # 토큰화부터 거절
    with pytest.raises(engine.InputRejected):
        embedder.embed_texts(["REFUSE this"])
    assert embedder.embed_texts(["hello"]).shape == (1, DIM)
    rule["refuse"] = lambda payload: True                                      # 무엇을 보내도 오류
    with pytest.raises(requests.HTTPError):
        embedder.embed_texts(["hello"])
    rule["refuse"] = lambda payload: "cut"
    with pytest.raises(requests.ConnectionError):
        embedder.embed_texts(["hello"])


def test_engine_tells_a_refused_picture_from_a_broken_media_part(fake_server, tmp_path):
    from PIL import Image

    embedder, rule = fake_server
    picture = tmp_path / "p.png"
    Image.effect_noise((400, 300), 60).convert("RGB").save(picture)
    media = lambda payload: isinstance(payload["content"], dict)               # noqa: E731
    rule["refuse"] = lambda payload: media(payload) and len(payload["content"]["multimodal_data"][0]) > 10_000
    with pytest.raises(engine.InputRejected):
        embedder.embed_image(str(picture))
    rule["refuse"] = media                      # 글자는 되지만 그림은 모두 안 된다: 그림 파일들을 실패로 적으면 안 된다
    with pytest.raises(requests.HTTPError):
        embedder.embed_image(str(picture))


def test_engine_probes_are_valid_media():
    import io
    import wave

    from PIL import Image

    assert Image.open(io.BytesIO(engine._probe_image())).size == (288, 288)
    with wave.open(io.BytesIO(engine._probe_audio())) as sound:
        assert (sound.getframerate(), sound.getnchannels(), sound.getnframes()) == (16_000, 1, 32_000)
