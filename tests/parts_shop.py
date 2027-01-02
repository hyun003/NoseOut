"""부품 테스트가 함께 쓰는 작은 서버와 가짜 부품 (test_parts.py, test_parts_app.py)."""

import functools
import hashlib
import http.server
import io
import re
import subprocess
import tarfile
import threading
import zipfile
from dataclasses import replace

import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtWidgets import QApplication  # noqa: E402

from noseout import fetch, parts  # noqa: E402


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def noise(name: str, size: int) -> bytes:
    return (hashlib.sha256(name.encode()).digest() * (size // 32 + 1))[:size]


def junction(folder, target) -> None:
    """folder를 target을 가리키는 폴더(junction)로 만든다."""
    folder.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(target)], check=True, capture_output=True)


class Shop:
    """부품을 내주는 작은 서버. `acts`에 넣은 것을 요청마다 하나씩 먼저 한다."""

    def __init__(self):
        self.goods: dict[str, bytes] = {}
        self.acts: list = []
        self.asked: list[tuple[str, dict]] = []
        self.hold = threading.Event()        # act가 기다릴 때 쓴다. 테스트가 끝나면 켜진다
        shop = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):  # noqa: N802
                shop.asked.append((self.path, dict(self.headers.items())))
                try:
                    if shop.acts:
                        shop.acts.pop(0)(self)
                    else:
                        self.serve()
                except OSError:              # 받는 쪽이 먼저 끊었다
                    self.close_connection = True

            def serve(self, until=None, ranges=True, body=None):
                body = body if body is not None else shop.goods[self.path]
                start = int(m[1]) if ranges and (m := re.match(r"bytes=(\d+)-", self.headers.get("Range", ""))) else 0
                self.send_response(206 if start else 200)
                if start:
                    self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                self.send_header("Content-Length", str(len(body) - start))
                self.end_headers()
                self.wfile.write(body[start:until])
                self.wfile.flush()
                if until is not None:
                    self.close_connection = True

            def say(self, status, **headers):
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def close(self):
        self.hold.set()
        self.server.shutdown()
        self.server.server_close()

    def stall(self, until):
        """`until`바이트까지만 보내고 가만히 있는다."""
        def act(handler):
            handler.serve(until=until)
            self.hold.wait(20)
        return act


def cut(until):
    return lambda handler: handler.serve(until=until)


def status(code, **headers):
    return lambda handler: handler.say(code, **headers)


def zipped(files: dict[str, bytes]) -> bytes:
    made = io.BytesIO()
    with zipfile.ZipFile(made, "w", zipfile.ZIP_STORED) as packed:
        for name, data in files.items():
            packed.writestr(name, data)
    return made.getvalue()


def tarred(files: dict[str, bytes]) -> bytes:
    made = io.BytesIO()
    with tarfile.open(fileobj=made, mode="w:gz") as packed:
        for name, data in files.items():
            about = tarfile.TarInfo(name)
            about.size = len(data)
            packed.addfile(about, io.BytesIO(data))
    return made.getvalue()


CONTENT = {"ffmpeg": {"bin/ffmpeg.exe": noise("ffmpeg", 300_000), "bin/ffprobe.exe": noise("ffprobe", 200_000), "LICENSE.txt": b"LGPL"},
           "engine": {"transcribe.dll": noise("dll", 90_000), "ggml.dll": noise("ggml", 50_000), "licenses/MIT.txt": b"MIT"},
           "model": {"model.gguf": noise("model", 400_000)},
           "cuda": {"cublas64_13.dll": noise("cublas", 300_000), "cudart64_13.dll": noise("cudart", 20_000), "ggml-cuda.dll": noise("cuda", 100_000)}}
PIECES = (("cublas64_13.dll", "cudart64_13.dll"), ("ggml-cuda.dll",))      # cuda는 주소 둘에서 받는다: /cuda-0, /cuda-1
FITS = b"the engine"                                                       # 엔진의 판을 알아보는 파일 (Part.fits)


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def shop(qt, tmp_path, monkeypatch):
    """가짜 부품의 목록과 서버. 부품은 tmp_path에 놓인다."""
    made = Shop()
    made.root = tmp_path / "NoseOut"
    made.root.mkdir()
    for key, pack in (("ffmpeg", zipped), ("engine", tarred), ("model", None)):
        part, files = parts.PARTS[key], CONTENT[key]
        body = pack({f"top/{name}": data for name, data in files.items()} | {"top/bin/ffplay.exe": b"x" * 5000, "../evil.exe": b"x"}) \
            if pack else files["model.gguf"]
        made.goods[f"/{key}"] = body
        monkeypatch.setitem(parts.PARTS, key, replace(
            part, url=f"{made.url}/{key}", size=len(body), sha256=sha(body), inside="top" if pack else None, begins=body[:64],
            files=tuple(parts.File(name, len(data), sha(data)) for name, data in files.items())))
    pieces = []
    for number, names in enumerate(PIECES):
        files = {name: CONTENT["cuda"][name] for name in names}
        body = made.goods[f"/cuda-{number}"] = zipped(files | {"llama-server.exe": b"x" * 5000, "../evil.exe": b"x"})
        pieces.append(replace(parts.read_list()["cuda"].pieces[number], url=f"{made.url}/cuda-{number}", size=len(body), sha256=sha(body), begins=body[:64],
                              files=tuple(parts.File(name, len(data), sha(data)) for name, data in files.items())))
    fits = parts.File("vendor/llama/ggml-base.dll", len(FITS), sha(FITS))
    monkeypatch.setitem(parts.PARTS, "cuda", parts.joined(pieces, fits))
    monkeypatch.setattr(fetch, "WAITS", (0.02, 0.02))
    monkeypatch.setattr(parts, "PATIENCE", 0.6)
    monkeypatch.setattr(parts, "_known", {})
    held = {}                                # 테스트가 monkeypatch를 먼저 되돌려도 이 테스트가 연 것만 닫게 따로 든다
    monkeypatch.setattr(parts, "_held", held)
    made.fetch = functools.partial(fetch.fetch, allowed=lambda url: fetch.is_secure(url) or url.port() == made.server.server_port)
    made.get = lambda key="ffmpeg", **more: parts.get(parts.PARTS[key], made.root, made.fetch, **more)
    made.state = lambda key="ffmpeg": parts.state(parts.PARTS[key], made.root, parts.intact)
    made.has = lambda key="ffmpeg": {p.relative_to(h).as_posix(): p.read_bytes() for h in [parts.PARTS[key].home(made.root)]
                                     for p in h.rglob("*") if p.is_file()}
    yield made
    for handle in held.values():
        handle.close()
    made.close()
