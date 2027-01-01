"""따로 받는 부품을 안전하게 받기와, 잘 안 될 때. 컴퓨터 안의 작은 서버와 가짜 부품만 쓴다."""

import getpass
import os
import re
import shutil
import socket
import subprocess
import sys
import textwrap
import time
from dataclasses import replace
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)
from PySide6.QtCore import QUrl  # noqa: E402
from PySide6.QtNetwork import QNetworkProxy  # noqa: E402

from noseout import fetch, media, parts  # noqa: E402
from parts_shop import CONTENT, Shop, cut, qt, sha, shop, status, tarred, zipped  # noqa: E402,F401

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows file locks")


def fails(shop, kind, key="ffmpeg"):
    with pytest.raises(parts.Trouble) as caught:
        shop.get(key)
    assert caught.value.kind == kind, caught.value.text
    assert re.search("다시|누르|바꾸|옮기", caught.value.text) and not re.search("[0-9a-f]{20}|Error|Exception", caught.value.text)
    return caught.value.text


def leftovers(shop):
    return [p.name for p in shop.root.iterdir() if p.name.startswith(".")]


# 안전하게 받기


def test_the_real_list_is_pinned_to_secure_addresses():
    for part in parts.read_list().values():
        assert fetch.is_secure(QUrl(part.url)) and part.size > 10**7 and len(part.files) == len({f.name for f in part.files})
        for file in part.files:
            assert re.fullmatch("[0-9a-f]{64}", file.sha256) and not re.search(r"(^|/)\.\.(/|$)|^/|\\|:", file.name)
            assert not re.search(r"\.\.|^/|\\|:", part.folder)
    assert "FFmpeg-Builds/FFmpeg-Builds" in parts.read_list()["ffmpeg"].url


@pytest.mark.parametrize("key", ["ffmpeg", "engine", "model"])
def test_only_the_listed_files_are_put_in_place(shop, key):
    told = []
    shop.get(key, say=lambda doing, received: told.append((doing, received)))
    assert shop.has(key) == CONTENT[key] and shop.state(key) == parts.READY
    assert not list(shop.root.parent.rglob("evil.exe")) and not list(shop.root.rglob("ffplay.exe")) and not leftovers(shop)
    size = parts.PARTS[key].size
    assert ("receiving", 0) in told and ("receiving", size) in told and told[-1] == ("checking", size)
    asked = len(shop.asked)
    shop.get(key)                                       # 이미 온전하면 접속하지 않는다
    assert len(shop.asked) == asked == 1


def test_requests_tell_nothing_about_the_user(shop):
    shop.get()
    path, headers = shop.asked[0]
    assert path == "/ffmpeg" and {name.lower() for name in headers} == \
        {"host", "user-agent", "accept", "accept-encoding", "accept-language", "connection"}
    assert headers["User-Agent"] == "NoseOut" and headers["Accept-Language"] == "*"
    said = " ".join(headers.values()).lower()
    assert getpass.getuser().lower() not in said and socket.gethostname().lower() not in said


def test_redirects_are_followed_only_over_https(shop):
    other = Shop()
    other.goods["/ffmpeg"] = shop.goods["/ffmpeg"]
    try:
        shop.acts = [status(302, Location=f"{other.url}/ffmpeg")]
        fails(shop, "unsafe")
        assert not other.asked and shop.state() == parts.MISSING
        shop.acts = [status(302, Location="/ffmpeg"), status(307, Location=f"{shop.url}/ffmpeg")]
        shop.get()
        assert shop.state() == parts.READY
    finally:
        other.close()
    for address in ("http://example.com/a", "file:///C:/a", "ftp://example.com/a", "https://me:pw@example.com/a", "https:///a", ""):
        assert not fetch.is_secure(QUrl(address))


def test_endless_redirects_stop(shop):
    shop.acts = [status(302, Location="/ffmpeg")] * 100
    fails(shop, "server")
    assert len(shop.asked) <= fetch.HOPS * 3


@windows_only
def test_a_server_without_a_real_certificate_is_refused(shop, monkeypatch):
    part = parts.PARTS["ffmpeg"]
    monkeypatch.setitem(parts.PARTS, "ffmpeg", replace(part, url=part.url.replace("http:", "https:")))
    fails(shop, "tls")
    assert not shop.asked


def test_the_windows_proxy_setting_is_used(shop, monkeypatch):
    proxy = Shop()
    proxy.goods[f"{shop.url}/ffmpeg"] = shop.goods["/ffmpeg"]
    try:
        seen = []
        monkeypatch.setattr(fetch, "system_proxy", lambda url: seen.append(url.toString()) or QNetworkProxy(
            QNetworkProxy.ProxyType.HttpProxy, "127.0.0.1", proxy.server.server_port))
        shop.get()
        assert seen == [f"{shop.url}/ffmpeg"] and not shop.asked and proxy.asked[0][0] == f"{shop.url}/ffmpeg"
        assert shop.state() == parts.READY
        shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
        proxy.acts = [status(407, **{"Proxy-Authenticate": "Basic"})] * 5
        fails(shop, "proxy")
    finally:
        proxy.close()


def test_a_file_that_does_not_match_is_never_put_in_place(shop):
    good = shop.goods["/ffmpeg"]
    shop.goods["/ffmpeg"] = b"?" + good[1:]                      # 크기만 같다
    fails(shop, "different")
    assert shop.state() == parts.MISSING and not parts.part_received(parts.PARTS["ffmpeg"], shop.root)
    shop.goods["/ffmpeg"] = good + b"more"
    fails(shop, "different")
    shop.acts = [lambda h: (h.send_response(200), h.end_headers(), h.wfile.write(good + b"more"), setattr(h, "close_connection", True))]
    fails(shop, "different")                                     # 크기를 알리지 않는 서버
    shop.goods["/ffmpeg"] = good
    shop.get()
    assert shop.has() == CONTENT["ffmpeg"]


def test_an_archive_with_other_contents_is_refused(shop, monkeypatch):
    for body in (zipped({"top/bin/ffmpeg.exe": b"x" * 300_000, "top/bin/ffprobe.exe": CONTENT["ffmpeg"]["bin/ffprobe.exe"]}),
                 zipped({"other/ffmpeg.exe": b"x"}), tarred({"top/../../bin/ffmpeg.exe": b"x"}), b"not an archive"):
        shop.goods["/ffmpeg"] = body
        monkeypatch.setitem(parts.PARTS, "ffmpeg", replace(parts.PARTS["ffmpeg"], size=len(body), sha256=sha(body)))
        fails(shop, "archive")
        assert shop.state() == parts.MISSING and not parts.PARTS["ffmpeg"].home(shop.root).exists()


@pytest.fixture
def only_received(shop, monkeypatch):
    """받은 것 말고는 FFmpeg가 없는 PC."""
    monkeypatch.setattr(media, "ROOT", shop.root)
    monkeypatch.setattr(media.programs, "find", lambda tool: None)
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)


@pytest.mark.parametrize("traceless", [False, True])
def test_a_changed_program_is_not_started(shop, only_received, traceless):
    """받은 뒤 처음 쓸 때 내용을 다시 읽어 확인한다."""
    shop.get()
    path = parts.PARTS["ffmpeg"].home(shop.root) / "bin" / "ffmpeg.exe"
    before = path.stat()
    path.write_bytes(b"!" * before.st_size)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns) if traceless else (1, 1))
    assert media.find("ffmpeg") == str(path)                     # 읽지 않고는 모른다
    assert media.ready("ffmpeg") is None and media.find("ffmpeg") is None
    with pytest.raises(media.ExtractError, match=re.escape(parts.NO_TOOL)):
        media._tool("ffmpeg")
    other = shop.root / "vendor" / "ffmpeg" / "older" / "bin"    # 다른 버전이 있으면 그것을 쓴다
    other.mkdir(parents=True)
    (other / "ffmpeg.exe").write_bytes(b"x")
    assert media.ready("ffmpeg") == str(other / "ffmpeg.exe")
    assert parts.state(parts.PARTS["ffmpeg"], shop.root) == parts.DAMAGED      # [다시 받기]가 보인다
    assert media.ready("ffprobe") == str(path.with_name("ffprobe.exe"))        # 온전한 쪽을 쓰는 중이어도 다시 받을 수 있다
    shop.get()
    assert shop.has() == CONTENT["ffmpeg"] and media.ready("ffmpeg") == str(path)


@windows_only
def test_a_program_in_use_cannot_be_changed(shop, only_received, tmp_path):
    """한 번 확인한 프로그램은 앱이 켜져 있는 동안 바뀌지 않는다. 그래서 다시 읽지 않아도 된다."""
    shop.get()
    path = Path(media.ready("ffmpeg"))
    (tmp_path / "other.exe").write_bytes(b"!")
    for change in (lambda: path.write_bytes(b"!"), path.unlink, lambda: os.replace(tmp_path / "other.exe", path),
                   lambda: path.parent.rename(tmp_path / "moved")):
        with pytest.raises(PermissionError):
            change()
    assert media.ready("ffmpeg") == str(path) and path.read_bytes() == CONTENT["ffmpeg"]["bin/ffmpeg.exe"]
    shop.get()                                                   # 쓰는 중이어도 온전하면 할 일이 없다
    assert len(shop.asked) == 1


@windows_only
def test_a_program_someone_is_writing_is_not_started(shop, only_received):
    shop.get()
    path = parts.PARTS["ffmpeg"].home(shop.root) / "bin" / "ffmpeg.exe"
    with open(path, "r+b"):
        assert media.ready("ffmpeg") is None
    assert media.ready("ffmpeg") == str(path)


# 잘 안 될 때: 무엇이 안 됐는지 알리고, 다시 누르면 된다


def test_no_internet(shop, monkeypatch):
    monkeypatch.setattr(fetch, "WAITS", ())                      # Windows는 닫힌 자리에도 몇 초씩 다시 걸어 본다
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        part, port = parts.PARTS["ffmpeg"], closed.getsockname()[1]
        monkeypatch.setitem(parts.PARTS, "ffmpeg", replace(part, url=f"http://127.0.0.1:{port}/ffmpeg"))
        shop.fetch.keywords["allowed"] = lambda url: True
        assert "인터넷에 연결하지 못했습니다" in fails(shop, "offline")
    monkeypatch.setitem(parts.PARTS, "ffmpeg", part)
    shop.get()
    assert shop.state() == parts.READY


def test_slow_is_waited_for_but_silence_is_not(shop, monkeypatch):
    monkeypatch.setattr(fetch, "STALL", 0.5)
    body = shop.goods["/ffmpeg"]

    def trickle(handler):
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        for at in range(0, len(body), len(body) // 8):           # 모두 1초 넘게 걸리지만 멈추지는 않는다
            handler.wfile.write(body[at:at + len(body) // 8])
            handler.wfile.flush()
            time.sleep(0.12)
    shop.acts = [trickle]
    shop.get()
    assert len(shop.asked) == 1
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    shop.acts = [shop.stall(100_000), shop.stall(150_000), shop.stall(150_000), shop.stall(150_000)]
    assert "응답이 없습니다" in fails(shop, "slow")
    assert parts.part_received(parts.PARTS["ffmpeg"], shop.root) == 150_000       # 받은 것은 남는다
    shop.acts = []
    shop.get()
    assert shop.asked[-1][1]["Range"] == "bytes=150000-" and shop.has() == CONTENT["ffmpeg"]


def test_a_cut_connection_goes_on_where_it_stopped(shop):
    shop.acts = [cut(100_000), cut(200_000), cut(300_000), cut(400_000)]      # 조금씩이라도 나아가면 몇 번이든 이어 받는다
    shop.get()
    assert [h.get("Range") for _, h in shop.asked] == [None, *(f"bytes={n}00000-" for n in (1, 2, 3, 4))]
    assert shop.has() == CONTENT["ffmpeg"]
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    shop.acts = [cut(100_000)] * 4
    assert "끊겼습니다" in fails(shop, "cut")


def test_servers_that_cannot_resume_start_over(shop):
    shop.acts = [cut(100_000), lambda h: h.serve(ranges=False)]
    shop.get()
    assert shop.has() == CONTENT["ffmpeg"] and len(shop.asked) == 2


def test_a_wrong_half_is_received_again_from_the_start(shop):
    part = parts.PARTS["ffmpeg"]
    part.stash(shop.root).mkdir()
    (part.stash(shop.root) / "download").write_bytes(b"?" * 100_000)
    shop.get()
    assert [h.get("Range") for _, h in shop.asked] == ["bytes=100000-", None] and shop.has() == CONTENT["ffmpeg"]
    shutil.rmtree(part.home(shop.root))
    part.stash(shop.root).mkdir()
    (part.stash(shop.root) / "download").write_bytes(b"?" * (part.size + 9))
    shop.get()
    assert shop.has() == CONTENT["ffmpeg"]


def test_server_errors(shop):
    shop.acts = [status(503)]
    shop.get()
    assert len(shop.asked) == 2                                  # 잠깐이면 알아서 다시 한다
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    shop.acts = [status(500)] * 3
    assert "서버에 문제" in fails(shop, "server")
    shop.acts = [status(403)]
    fails(shop, "refused")
    for code in (404, 410):
        shop.acts, shop.asked = [status(code)], []
        assert "NoseOut을 새 버전으로 바꾸면" in fails(shop, "gone") and len(shop.asked) == 1


def test_those_who_already_have_it_do_not_mind_a_gone_address(shop):
    shop.get()
    shop.goods.clear()
    shop.get()
    assert shop.state() == parts.READY


def test_not_enough_space(shop, monkeypatch):
    real = shutil.disk_usage
    monkeypatch.setattr(parts.shutil, "disk_usage", lambda path: real(path)._replace(free=40 << 20))
    assert re.search(r"공간이 \d+MB 모자랍니다", fails(shop, "full")) and not shop.asked
    monkeypatch.setattr(parts.shutil, "disk_usage", real)
    monkeypatch.setattr(parts, "_write", lambda *args: (_ for _ in ()).throw(OSError(28, "No space left")))
    fails(shop, "full")                                          # 푸는 도중에 찼다
    assert shop.state() == parts.MISSING and not list(shop.root.rglob("*.exe"))
    monkeypatch.undo()


def test_full_while_unpacking_does_not_download_again(shop, monkeypatch):
    real = parts._write
    monkeypatch.setattr(parts, "_write", lambda *args: (_ for _ in ()).throw(OSError(28, "No space left")))
    fails(shop, "full")
    monkeypatch.setattr(parts, "_write", real)
    shop.get()
    assert len(shop.asked) == 1 and shop.has() == CONTENT["ffmpeg"]


def denied(code):
    error = PermissionError(13, "denied")
    error.winerror = code
    return error


def test_antivirus(shop, monkeypatch):
    real, busy = os.replace, [denied(5), denied(32)]

    def replace_(source, target):
        if busy:
            raise busy.pop(0)
        real(source, target)
    monkeypatch.setattr(parts.os, "replace", replace_)
    shop.get()                                                   # 검사하느라 잠깐 잡은 것은 기다린다
    assert shop.state() == parts.READY and not busy
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    busy += [denied(225)]                                        # 바이러스로 보고 막았다
    assert "백신" in fails(shop, "blocked")
    shop.get()
    assert shop.state() == parts.READY


def test_antivirus_takes_the_file_away_after_it_was_put_in_place(shop, monkeypatch):
    real = os.replace

    def replace_(source, target):
        real(source, target)
        if Path(target).is_dir():
            (Path(target) / "bin" / "ffmpeg.exe").unlink()
    monkeypatch.setattr(parts.os, "replace", replace_)
    fails(shop, "blocked")
    assert shop.state() == parts.DAMAGED


def test_a_folder_that_cannot_be_written(shop, monkeypatch):
    real = Path.mkdir
    monkeypatch.setattr(Path, "mkdir", lambda self, *a, **k: (_ for _ in ()).throw(denied(5)) if self.name.startswith(".ffmpeg")
                        else real(self, *a, **k))
    assert "쓸 수 없습니다" in fails(shop, "not writable") and not shop.asked


HELPER = """
    import functools, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    from PySide6.QtCore import QCoreApplication
    application = QCoreApplication([])
    from dataclasses import replace
    from noseout import fetch, parts
    url, size, sha, root = sys.argv[2], int(sys.argv[3]), sys.argv[4], Path(sys.argv[5])
    part = replace(parts.PARTS["ffmpeg"], url=url, size=size, sha256=sha)
    parts.get(part, root, functools.partial(fetch.fetch, allowed=lambda url: True), lambda: None, lambda *about: print(*about, flush=True))
"""


@windows_only
def test_two_apps_and_a_killed_app(shop, tmp_path):
    """다른 NoseOut이 받는 동안에는 기다리라고 하고, 그것이 강제로 끝나면 받던 곳부터 이어 받는다."""
    part, script = parts.PARTS["ffmpeg"], tmp_path / "other.py"
    script.write_text(textwrap.dedent(HELPER), encoding="utf-8")
    shop.acts = [shop.stall(250_000)]
    other = subprocess.Popen([sys.executable, str(script), str(Path(parts.__file__).parents[1]), part.url, str(part.size), part.sha256,
                              str(shop.root)], stdout=subprocess.PIPE, text=True)
    try:
        until = time.monotonic() + 30
        while parts.part_received(part, shop.root) < 250_000 and time.monotonic() < until:
            time.sleep(0.02)
        assert "다른 NoseOut" in fails(shop, "another")
        parts.discard(part, shop.root)                            # 남이 받는 것은 버리지 않는다
        assert parts.part_received(part, shop.root) == 250_000
    finally:
        other.kill()
        other.wait()
        other.stdout.close()
    shop.get()
    assert shop.asked[-1][1]["Range"] == "bytes=250000-" and len(shop.asked) == 2 and shop.has() == CONTENT["ffmpeg"]


def test_stopping_keeps_what_was_received(shop):
    part = parts.PARTS["ffmpeg"]
    shop.acts = [shop.stall(100_000)]
    with pytest.raises(parts.Stopped):
        shop.get(stop=lambda: parts.part_received(part, shop.root) >= 100_000)
    assert parts.part_received(part, shop.root) == 100_000 and shop.state() == parts.MISSING
    shop.get()
    assert shop.asked[-1][1]["Range"] == "bytes=100000-"


def test_leftovers_of_other_versions_are_cleared_but_nothing_else(shop):
    old, mine = shop.root / f".ffmpeg-download-{'a' * 32}", shop.root / ".ffmpeg-download-mine"
    for folder in (old, mine):
        folder.mkdir()
        (folder / "a.zip").write_bytes(b"x")
    shop.get()
    assert not old.exists() and (mine / "a.zip").exists()


@windows_only
def test_damaged_files_in_use_are_replaced_later_without_receiving_again(shop):
    shop.get("engine")
    home = parts.PARTS["engine"].home(shop.root)
    good, bad = home / "ggml.dll", home / "transcribe.dll"
    os.utime(good, ns=(10**18, 10**18))
    bad.write_bytes(b"?" * bad.stat().st_size)
    assert shop.state("engine") == parts.DAMAGED
    with open(bad, "rb"):
        assert "쓰는 중" in fails(shop, "in use", "engine")
        assert bad.exists() and good.stat().st_mtime_ns == 10**18
    asked = len(shop.asked)
    shop.get("engine")
    assert len(shop.asked) == asked and shop.has("engine") == CONTENT["engine"]
    assert good.stat().st_mtime_ns == 10**18                     # 온전한 파일은 건드리지 않는다


@windows_only
def test_a_new_version_goes_next_to_the_one_in_use(shop, monkeypatch):
    shop.get()
    old = parts.PARTS["ffmpeg"]
    files = {"bin/ffmpeg.exe": b"new" * 1000, "bin/ffprobe.exe": b"probe" * 1000}
    body = zipped({f"n/{name}": data for name, data in files.items()})
    shop.goods["/new"] = body
    new = replace(old, url=f"{shop.url}/new", size=len(body), sha256=sha(body), inside="n", folder="vendor/ffmpeg/new",
                  files=tuple(parts.File(name, len(data), sha(data)) for name, data in files.items()))
    monkeypatch.setitem(parts.PARTS, "ffmpeg", new)
    monkeypatch.setattr(media, "ROOT", shop.root)
    monkeypatch.delenv("NOSEOUT_FFMPEG", raising=False)
    monkeypatch.delenv("DIGUPWIN_FFMPEG", raising=False)
    with open(old.home(shop.root) / "bin" / "ffmpeg.exe", "rb"):       # 옛 버전이 도는 중이다
        assert media.ready("ffmpeg") == str(old.home(shop.root) / "bin" / "ffmpeg.exe")
        shop.acts = [status(404)]
        fails(shop, "gone")
        assert media.ready("ffmpeg") == str(old.home(shop.root) / "bin" / "ffmpeg.exe")      # 못 받아도 쓰던 것을 쓴다
        shop.get()
    assert media.ready("ffmpeg") == str(new.home(shop.root) / "bin" / "ffmpeg.exe") and old.home(shop.root).exists()


def test_strange_programs_next_to_the_engine_are_pointed_out(shop):
    shop.get("engine")
    (parts.PARTS["engine"].home(shop.root) / "other.dll").write_bytes(b"x")
    assert "other.dll" in fails(shop, "strangers", "engine") and len(shop.asked) == 1
