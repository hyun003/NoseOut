"""따로 받는 부품을 안전하게 받기와, 잘 안 될 때. 컴퓨터 안의 작은 서버와 가짜 부품만 쓴다."""

import getpass
import json
import os
import re
import shutil
import socket
import stat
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

from noseout import erase, fetch, media, parts, stash  # noqa: E402
from parts_shop import CONTENT, Shop, cut, junction, qt, sha, shop, status, tarred, zipped  # noqa: E402,F401

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows file locks")


def fails(shop, kind, key="ffmpeg"):
    with pytest.raises(parts.Trouble) as caught:
        shop.get(key)
    assert caught.value.kind == kind, caught.value.text
    said = caught.value.text.replace(str(shop.root), "").replace(parts.PARTS[key].stash(Path()).name, "")      # 폴더의 이름은 그대로 보인다
    assert re.search("다시|누르|바꾸|옮기", said) and not re.search("[0-9a-f]{20}|Error|Exception", said)
    return caught.value.text


def leftovers(shop):
    return [p.name for p in shop.root.iterdir() if p.name.startswith(".")]


def half(shop, data, key="ffmpeg"):
    """앱이 받다가 멈춘 것. 받던 파일을 돌려준다."""
    part = parts.PARTS[key]
    made = stash.Stash.make(iter([part.stash(shop.root)]), part.sha256)
    with made.create("download") as out:
        out.write(data)
    made.close()
    return made.folder / "download"


def full(source, out, *_):
    out.close()
    raise OSError(28, "No space left")


# 안전하게 받기


def test_the_real_list_is_pinned_to_secure_addresses():
    for part in parts.read_list().values():
        assert part.size > 10**7 and len(part.files) == len({f.name for f in part.files})
        for one in part.each:
            assert fetch.is_secure(QUrl(one.url)) and re.fullmatch("[0-9a-f]{64}", one.sha256) and len(one.begins) >= 64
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
    fails(shop, "not ours")                                      # 누가 바꿨는지 알 수 없어 덮어쓰지 않는다
    path.unlink()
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
    half(shop, b"?" * 100_000)
    shop.get()
    assert [h.get("Range") for _, h in shop.asked] == ["bytes=100000-", None] and shop.has() == CONTENT["ffmpeg"]
    shutil.rmtree(part.home(shop.root))
    for size in (part.size, part.size + 9):
        half(shop, b"?" * size)
        shop.get()
        assert shop.has() == CONTENT["ffmpeg"] and not leftovers(shop)
        shutil.rmtree(part.home(shop.root))


def test_server_errors(shop):
    shop.acts = [status(503)]
    shop.get()
    assert len(shop.asked) == 2                                  # 잠깐이면 알아서 다시 한다
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    shop.acts = [status(500)] * 3
    assert "받는 곳에 문제" in fails(shop, "server")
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
    monkeypatch.setattr(parts, "_write", full)
    fails(shop, "full")                                          # 푸는 도중에 찼다
    assert shop.state() == parts.MISSING and not list(shop.root.rglob("*.exe"))
    monkeypatch.undo()


def test_full_while_unpacking_does_not_download_again(shop, monkeypatch):
    real = parts._write
    monkeypatch.setattr(parts, "_write", full)
    fails(shop, "full")
    monkeypatch.setattr(parts, "_write", real)
    shop.get()
    assert len(shop.asked) == 1 and shop.has() == CONTENT["ffmpeg"]


def denied(code, path=None):
    error = PermissionError(13, "denied", *([str(path)] if path else []))
    error.winerror = code
    return error


def test_antivirus(shop, monkeypatch):
    real, busy = os.rename, [denied(5), denied(32)]

    def rename_(source, target):
        if busy:
            raise busy.pop(0)
        real(source, target)
    monkeypatch.setattr(parts.os, "rename", rename_)
    shop.get()                                                   # 검사하느라 잠깐 잡은 것은 기다린다
    assert shop.state() == parts.READY and not busy
    shutil.rmtree(parts.PARTS["ffmpeg"].home(shop.root))
    busy += [denied(225)]                                        # 바이러스로 보고 막았다
    assert "백신" in fails(shop, "blocked")
    shop.get()
    assert shop.state() == parts.READY


def test_antivirus_takes_the_file_away_after_it_was_put_in_place(shop, monkeypatch):
    real = os.rename

    def rename_(source, target):
        real(source, target)
        if Path(target).is_dir():
            (Path(target) / "bin" / "ffmpeg.exe").unlink()
    monkeypatch.setattr(parts.os, "rename", rename_)
    text = fails(shop, "vanished")
    assert "ffmpeg.exe" in text and "백신의 검사 기록에 이 파일이 있으면" in text      # 백신이 그랬다고 단정하지 않는다
    assert shop.state() == parts.DAMAGED


def test_a_folder_that_cannot_be_written(shop, monkeypatch):
    real = os.mkdir

    def mkdir(path, *rest):
        if Path(path).name.startswith(".ffmpeg"):
            raise denied(5, path)
        real(path, *rest)
    monkeypatch.setattr(os, "mkdir", mkdir)
    assert str(shop.root) in fails(shop, "not writable") and not shop.asked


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
    """예전 버전은 기록을 남기지 않았다. 받을 파일의 앞부분이나 부품 목록의 내용과 같은 것만 앱의 것으로 본다."""
    old, script, mine, mixed = (shop.root / f".ffmpeg-download-{name}" for name in ("a" * 32, "b" * 32, "mine", "c" * 32))
    received, program = shop.goods["/ffmpeg"][:1000], CONTENT["ffmpeg"]["bin/ffmpeg.exe"]
    for file, data in ((old / "in-use", b""), (old / "download", received), (old / "files/bin/a.exe", program),
                       (script / "ffmpeg.zip", received), (script / "expanded/b/b.txt", b"LGPL"), (mine / "download", received),
                       (mixed / "download", received), (mixed / "내 영상.mp4", b"x"), (mixed / "files/note.txt", b"memo"),
                       (mixed / "files/a.exe", program), (shop.root / f".ffmpeg-download-{'d' * 32}" / "download", b"my own file" * 20)):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    shop.get()
    assert not old.exists() and not script.exists() and (mine / "download").exists()
    assert everything(mixed) == {"내 영상.mp4": b"x", "files/note.txt": b"memo"}
    assert (shop.root / f".ffmpeg-download-{'d' * 32}" / "download").exists()


@pytest.mark.parametrize("key", ["ffmpeg", "engine", "model"])
def test_what_an_older_version_was_receiving_goes_on(shop, key):
    part = parts.PARTS[key]
    some = part.size // 2
    part.stash(shop.root).mkdir()
    (part.stash(shop.root) / "in-use").touch()
    (part.stash(shop.root) / "download").write_bytes(shop.goods[f"/{key}"][:some])
    assert parts.part_received(part, shop.root) == some
    shop.get(key)
    assert shop.asked[0][1]["Range"] == f"bytes={some}-" and shop.has(key) == CONTENT[key] and not leftovers(shop)
    (part.stash(shop.root)).mkdir()
    (part.stash(shop.root) / "in-use").touch()
    (part.stash(shop.root) / "download").write_bytes(shop.goods[f"/{key}"][:some])
    parts.discard(part, shop.root)
    assert not leftovers(shop)


@pytest.mark.parametrize("same", [True, False], ids=["settings in the app folder", "settings elsewhere"])
def test_erasing_everything_stored_keeps_the_parts(shop, tmp_path, same):
    """'저장된 내용 모두 지우기'는 받은 부품과 받다가 멈춘 것(기록까지)을 남기고, 이어서 받을 수 있다. 설정 폴더가 앱 폴더와 같아도 그렇다."""
    shop.get("ffmpeg")
    half(shop, shop.goods["/engine"][:300], "engine")
    shutil.copytree(parts.PARTS["engine"].stash(shop.root), tmp_path / "older")           # 기록이 없던 버전이 남긴 것
    (tmp_path / "older" / "record").unlink()
    shutil.move(tmp_path / "older", parts.PARTS["model"].stash(shop.root))
    before = everything(shop.root)
    assert any(name.endswith("/record") for name in before) and len(before) > 4
    base = shop.root if same else tmp_path / "settings"
    base.mkdir(exist_ok=True)
    for name in ("index.sqlite", "app.log", "settings.json.bad", "etilqs_aB3dE6gH9jK2mN5"):
        (base / name).write_bytes(b"x")
    erase.begin(base, True)
    assert erase.resume(base) == erase.Outcome([])
    assert everything(shop.root) == before and (same or not everything(base))
    assert parts.part_received(parts.PARTS["engine"], shop.root) == 300
    shop.get("engine")
    assert shop.has("engine") == CONTENT["engine"]


# 사용자의 파일을 바꾸지 않기

KEYS = pytest.mark.parametrize("key", ["ffmpeg", "engine", "model"])


def everything(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def first_file(shop, key):
    part = parts.PARTS[key]
    return part.home(shop.root) / part.files[0].name


@windows_only
@KEYS
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("same_size", [False, True])
def test_a_file_that_is_not_ours_is_left_alone(shop, tmp_path, key, linked, same_size):
    """같은 이름의 다른 파일이 있으면 받기 전에 멈추고, 그것을 옮기면 받는다. 폴더를 다른 곳으로 이어 두었어도 같다."""
    part, outside = parts.PARTS[key], tmp_path / "다른 곳"
    outside.mkdir()
    if linked:
        junction(part.home(shop.root), outside)
    file = first_file(shop, key)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"?" * (part.files[0].size if same_size else 9))
    (file.parent / "내 메모.txt").write_bytes(b"memo")
    place = outside if linked else part.home(shop.root)
    before = everything(place)
    for _ in range(2):
        text = fails(shop, "not ours", key)
        assert file.name in text and str(file.parent) in text and not shop.asked and everything(place) == before
    parts.discard(part, shop.root)
    assert everything(place) == before
    file.rename(tmp_path / "옮긴 파일")
    shop.get(key)
    memo = (file.parent / "내 메모.txt").relative_to(part.home(shop.root)).as_posix()
    assert shop.state(key) == parts.READY and everything(place) == CONTENT[key] | {memo: b"memo"}


@windows_only
@KEYS
@pytest.mark.parametrize("above", [False, True])
def test_a_linked_folder_goes_on_working(shop, tmp_path, key, above):
    """부품을 둘 폴더나 그 위의 폴더를 일부러 다른 곳으로 이어 쓰는 사람: 비어 있거나 앱이 받은 파일만 있으면 그대로 받고, 없어진 것도 채운다."""
    part, outside = parts.PARTS[key], tmp_path / "다른 곳"
    outside.mkdir()
    folder = shop.root / Path(part.folder).parts[0] if above else part.home(shop.root)
    junction(folder, outside)
    shop.get(key)
    assert shop.has(key) == CONTENT[key] and folder.is_junction() and len(everything(outside)) == len(CONTENT[key])
    first_file(shop, key).unlink()
    shop.get(key)
    shop.get(key)
    assert shop.has(key) == CONTENT[key] and folder.is_junction() and len(shop.asked) == 2 and not leftovers(shop)


@windows_only
@KEYS
@pytest.mark.parametrize("linked", [False, True])
def test_a_file_that_appears_at_the_last_moment_is_left_alone(shop, tmp_path, monkeypatch, key, linked):
    """비어 있는 것을 확인하고 옮기기 바로 전에 그 이름의 파일이나 연결이 생겨도 덮어쓰지 않는다."""
    part, outside, real = parts.PARTS[key], tmp_path / "다른 곳", os.rename
    file, place = first_file(shop, key), outside if linked else part.home(shop.root)
    mine = {part.files[0].name: b"mine"}

    def rename(source, target):
        if not file.exists():
            (place / part.files[0].name).parent.mkdir(parents=True, exist_ok=True)
            (place / part.files[0].name).write_bytes(b"mine")
            if linked:
                if part.home(shop.root).exists():
                    part.home(shop.root).rmdir()
                junction(part.home(shop.root), outside)
        real(source, target)
    monkeypatch.setattr(parts.os, "rename", rename)
    fails(shop, "not ours", key)
    assert mine.items() <= everything(place).items()
    monkeypatch.undo()


@windows_only
def test_a_linked_temporary_folder_is_not_written_or_emptied(shop, tmp_path):
    """임시 폴더의 이름이 다른 곳을 가리키면 그대로 두고 다른 이름으로 받는다."""
    part, outside = parts.PARTS["ffmpeg"], tmp_path / "다른 곳"
    for name, data in (("in-use", b""), ("download", shop.goods["/ffmpeg"][:1000]), ("files/a.txt", b"LGPL")):
        (outside / name).parent.mkdir(parents=True, exist_ok=True)
        (outside / name).write_bytes(data)
    before = everything(outside)
    junction(part.stash(shop.root), outside)
    junction(shop.root / f".ffmpeg-download-{'a' * 32}", outside)
    parts.discard(part, shop.root)
    shop.get()
    assert everything(outside) == before and shop.has() == CONTENT["ffmpeg"]
    assert sorted(leftovers(shop)) == sorted([part.stash(shop.root).name, f".ffmpeg-download-{'a' * 32}"])
    os.rmdir(part.stash(shop.root))
    half(shop, shop.goods["/ffmpeg"][:1000])
    junction(part.stash(shop.root) / "files", outside)
    parts.discard(part, shop.root)
    assert everything(outside) == before and (part.stash(shop.root) / "files").is_junction()


@windows_only
@KEYS
@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("ranges", [False, True])
def test_a_download_with_another_name_is_never_written(shop, tmp_path, key, recorded, ranges):
    """받던 파일이 다른 이름으로도 이어져 있으면 쓰지도 지우지도 않고 새 이름으로 처음부터 받는다."""
    part, mine = parts.PARTS[key], tmp_path / "내 파일"
    data = shop.goods[f"/{key}"][:300]
    if recorded:
        mine.hardlink_to(half(shop, data, key))
    else:
        mine.write_bytes(data)
        part.stash(shop.root).mkdir()
        (part.stash(shop.root) / "download").hardlink_to(mine)
    assert not parts.part_received(part, shop.root)
    shop.acts = [] if ranges else [lambda h: h.serve(ranges=False)]
    shop.get(key)
    assert mine.read_bytes() == data and "Range" not in shop.asked[0][1] and shop.has(key) == CONTENT[key]


@KEYS
def test_someone_elses_download_is_left_alone(shop, key):
    """이름만 같은 파일. 읽기 전용이어도 까닭 없이 멈추지 않는다."""
    part = parts.PARTS[key]
    half(shop, b"?" * 10, key).unlink()
    file = part.stash(shop.root) / "download"
    file.write_bytes(b"mine")                                   # 기록에는 있지만 그 파일이 아니다
    file.chmod(stat.S_IREAD)
    shop.get(key)
    parts.discard(part, shop.root)
    assert file.read_bytes() == b"mine" and shop.has(key) == CONTENT[key]
    file.chmod(stat.S_IREAD | stat.S_IWRITE)


@KEYS
@pytest.mark.parametrize("recorded", [False, True])
@pytest.mark.parametrize("cancelled", [False, True])
def test_unknown_files_in_the_temporary_folder_are_kept(shop, key, recorded, cancelled):
    """받기도 취소도 앱이 만든 파일만 지운다."""
    part, folder = parts.PARTS[key], parts.PARTS[key].stash(shop.root)
    if recorded:
        half(shop, shop.goods[f"/{key}"][:300], key)
    mine = {"files/private/sub/note.txt": b"mine", "expanded/photos.jpg": b"mine", "c.txt": b"mine"}
    for name, data in mine.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    if cancelled:
        parts.discard(part, shop.root)
    else:
        shop.get(key)
        assert shop.has(key) == CONTENT[key]
    assert everything(folder) == mine


def test_a_copied_record_proves_nothing(shop):
    """임시 폴더를 통째로 복사해 둔 것. 기록의 파일과 번호가 다르다."""
    part = parts.PARTS["ffmpeg"]
    half(shop, b"?" * 50)
    kept = shop.root / "copy"
    shutil.copytree(part.stash(shop.root), kept)
    parts.discard(part, shop.root)
    kept.rename(part.stash(shop.root))
    before = everything(part.stash(shop.root))
    parts.discard(part, shop.root)
    shop.get()
    assert everything(part.stash(shop.root)) == before and len(before) == 3


def test_a_record_names_only_the_places_the_app_uses():
    target = parts.PARTS["model"].files[0].name
    for name in ("../../a", "../a.txt", "..", "a/../../b", "C:/a", "a\\..\\b", "/a", "", "../../a.noseout-part/../b", "내 메모.txt", "files", "mine/a.txt",
                 "files/../a", "files/.. /a", "files//a", "files-x/a", "../models/a.gguf.12345678.noseout-part", f"../models/{target}.noseout-part",
                 f"../models/{target}.1234567g.noseout-part", f"../models/{target}.12345678.noseout-part.txt", f"../models/../models/{target}.12345678.noseout-part"):
        assert not stash._allowed(name), name
    for name in ("record", "in-use", "download", "ffmpeg.zip", "files/bin/a.exe", "files-2/a.dll", "expanded/a/b.txt", f"../models/{target}.12345678.noseout-part"):
        assert stash._allowed(name), name


@windows_only
@KEYS
@pytest.mark.parametrize("cancelled", [False, True])
def test_a_record_does_not_decide_what_is_deleted(shop, tmp_path, key, cancelled):
    """기록에 적혀 있고 번호까지 맞아도, 앱이 쓰는 자리의 파일이 아니면 그대로 둔다."""
    part, outside = parts.PARTS[key], tmp_path / "notes"
    outside.mkdir()
    half(shop, shop.goods[f"/{key}"][:300], key)
    folder, place = part.stash(shop.root), f"../{part.folder}/{part.files[0].name}"
    junction(folder / "files" / "linked", outside)
    names = ["../notes/mine.noseout-part", "../notes/mine.txt.12345678.noseout-part", f"{place}.noseout-part", f"{place}.1234567.noseout-part",
             "../../notes/mine.noseout-part", "mine.txt", (outside / "whole.txt").as_posix(), "files/linked/behind.txt"]
    mine = [folder / name for name in names]
    for file in mine:
        (shop.root / "notes").mkdir(exist_ok=True)
        Path(os.path.normpath(file)).parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"mine")
    with open(folder / "record", "ab") as record:
        record.write("".join(f"{name}|{stash.number(file)}\n" for name, file in zip(names, mine)).encode())
    if cancelled:
        parts.discard(part, shop.root)
    else:
        shop.get(key)
        assert shop.asked[0][1]["Range"] == "bytes=300-" and shop.state(key) == parts.READY
    assert [file.read_bytes() for file in mine] == [b"mine"] * len(mine) and not (folder / "download").exists()


@windows_only
@KEYS
@pytest.mark.parametrize("name", ["record", "download"])
@pytest.mark.parametrize("linked", [False, True])
@pytest.mark.parametrize("cancelled", [False, True])
def test_a_file_changed_after_the_check_is_not_touched(shop, tmp_path, monkeypatch, key, name, linked, cancelled):
    """쓰거나 지우는 것은 확인한 그 파일이다. 확인한 바로 뒤에 같은 이름의 다른 파일이 되었으면 내용도 읽기 전용 표시도 그대로 둔다."""
    part, mine, changed = parts.PARTS[key], tmp_path / "내 메모.txt", []
    file, number = half(shop, shop.goods[f"/{key}"][:300], key).with_name(name), stash.number
    mine.write_bytes(b"mine")

    def seen(path):
        found = number(path)
        if Path(path) == file and not changed and found and sys._getframe(1).f_code.co_name == ("owns" if name == "download" else "read_record"):
            file.unlink()
            file.hardlink_to(mine) if linked else file.write_bytes(b"mine")
            changed.append(file.chmod(stat.S_IREAD))
        return found
    monkeypatch.setattr(stash, "number", seen)
    if cancelled:
        parts.discard(part, shop.root)
    else:
        shop.get(key)
        assert shop.has(key) == CONTENT[key]
    assert changed and file.read_bytes() == mine.read_bytes() == b"mine" and not os.access(file, os.W_OK)
    file.chmod(stat.S_IREAD | stat.S_IWRITE)


@KEYS
@pytest.mark.parametrize("ending", [b"", b"\0" * 40], ids=["cut", "zeros"])
@pytest.mark.parametrize("lost", [1, 5, 15, 30, 36, 43])
@pytest.mark.parametrize("cancelled", [False, True])
def test_a_record_cut_short_still_tells_what_is_ours(shop, key, ending, lost, cancelled):
    """기록의 마지막 줄을 적다가 꺼졌다. 받던 것을 이어 받고, 끝나면 남는 것이 없다. 이어 적은 기록도 다시 읽을 수 있다."""
    part = parts.PARTS[key]
    record = half(shop, shop.goods[f"/{key}"][:300], key).with_name("record")
    record.write_bytes(record.read_bytes()[:-lost] + ending)
    if cancelled:
        parts.discard(part, shop.root)
    else:
        shop.acts = [shop.stall(400)]
        with pytest.raises(parts.Stopped):
            shop.get(key, stop=lambda: parts.part_received(part, shop.root) == 400)
        shop.get(key)
        assert [asked[1]["Range"] for asked in shop.asked] == ["bytes=300-", "bytes=400-"] and shop.has(key) == CONTENT[key]
    assert not leftovers(shop)


@windows_only
@KEYS
def test_a_link_to_nowhere_is_explained(shop, tmp_path, key):
    """연결한 드라이브를 뺐다."""
    part = parts.PARTS[key]
    (tmp_path / "없어질 곳").mkdir()
    junction(part.home(shop.root), tmp_path / "없어질 곳")
    (tmp_path / "없어질 곳").rmdir()
    assert str(part.home(shop.root)) in fails(shop, "folder", key) and not shop.asked
    os.rmdir(part.home(shop.root))
    part.home(shop.root).write_bytes(b"mine")                    # 폴더 자리에 파일이 있다
    fails(shop, "folder", key)
    assert part.home(shop.root).read_bytes() == b"mine"


@pytest.fixture
def other_drive(shop, tmp_path, monkeypatch):
    """부품 폴더를 다른 드라이브로 이어 두었다. 이름만 바꿔 옮길 수 없다고 하는 것을 흉내 낸다."""
    outside, real = tmp_path / "다른 드라이브", os.rename
    outside.mkdir()

    def rename(source, target):
        if outside.resolve() in Path(target).resolve().parents and outside.resolve() not in Path(source).resolve().parents:
            error = OSError(18, "The system cannot move the file to a different disk drive")
            error.winerror = 17
            raise error
        real(source, target)
    monkeypatch.setattr(parts.os, "rename", rename)
    return outside


@windows_only
@KEYS
def test_a_folder_linked_to_another_drive(shop, other_drive, monkeypatch, key):
    """옮길 곳에 만드는 임시 파일도 없던 이름으로 만들고, 그 파일만 지운다."""
    junction(parts.PARTS[key].home(shop.root), other_drive)
    file = first_file(shop, key)
    file.parent.mkdir(exist_ok=True)
    mine = {}
    for name in (f"{file.name}.noseout-part", f"{file.name}.00000000.noseout-part"):
        file.with_name(name).write_bytes(CONTENT[key][parts.PARTS[key].files[0].name][:1000])
        mine[file.with_name(name).relative_to(parts.PARTS[key].home(shop.root)).as_posix()] = file.with_name(name).read_bytes()
    real = os.rename

    def rename(source, target):
        real(source, target)
        if str(source).endswith(".noseout-part"):                # 이름을 바꾼 바로 뒤에 같은 이름의 파일이 생긴다
            Path(source).write_bytes(b"new")
            mine[Path(source).resolve().relative_to(other_drive.resolve()).as_posix()] = b"new"
    monkeypatch.setattr(parts.os, "rename", rename)
    shop.get(key)
    assert everything(other_drive) == CONTENT[key] | mine and len(mine) > 2 and len(shop.asked) == 1 and not leftovers(shop)


@windows_only
def test_an_app_killed_while_copying_to_another_drive(shop, other_drive):
    part = parts.PARTS["model"]
    junction(part.home(shop.root), other_drive)
    half(shop, shop.goods["/model"], "model")
    made = stash.Stash.find(part.stash(shop.root), part.sha256, lambda folder: None)
    assert made.open(part.sha256)
    with made.create(made.beside(part.home(shop.root) / "model.gguf")) as out:
        out.write(b"half")
    made.close()
    assert len(everything(other_drive)) == 1
    parts.discard(part, shop.root)
    assert not everything(other_drive) and not leftovers(shop)


@windows_only
def test_stopping_or_filling_up_another_drive_leaves_nothing_there(shop, other_drive, monkeypatch):
    junction(parts.PARTS["model"].home(shop.root), other_drive)
    with pytest.raises(parts.Stopped):
        shop.get("model", stop=lambda: any(other_drive.glob("*.noseout-part")))
    assert not everything(other_drive)
    real = parts._settle

    def settle(out):
        if other_drive.resolve() in Path(out.name).resolve().parents:
            raise OSError(28, "No space left")
        real(out)
    monkeypatch.setattr(parts, "_settle", settle)
    fails(shop, "full", "model")
    assert not everything(other_drive)
    monkeypatch.setattr(parts, "_settle", real)
    shop.get("model")
    assert everything(other_drive) == CONTENT["model"] and len(shop.asked) == 1


def test_a_changed_license_text_is_kept_and_does_not_stop_anything(shop):
    shop.get()
    home = parts.PARTS["ffmpeg"].home(shop.root)
    (home / "LICENSE.txt").write_bytes(b"my note")
    (home / "bin" / "ffmpeg.exe").unlink()
    shop.get()
    assert shop.has() == CONTENT["ffmpeg"] | {"LICENSE.txt": b"my note"} and shop.state() == parts.READY


@pytest.mark.parametrize("place", ["licenses", "licenses/MIT.txt"])
def test_something_in_the_place_of_a_license_text_stops_nothing(shop, place):
    home = parts.PARTS["engine"].home(shop.root)
    (home / place).parent.mkdir(parents=True)
    if place == "licenses":
        (home / place).write_bytes(b"notes")
    else:
        (home / place).mkdir()
    shop.get("engine")
    assert shop.state("engine") == parts.READY and (home / place).exists() and not leftovers(shop)


@KEYS
def test_a_file_put_right_is_read_again(shop, key):
    """틀린 파일을 멀쩡한 것으로 바꾸면 크기와 시각이 같아도 지난번의 실패를 기억하지 않는다."""
    file, data = first_file(shop, key), CONTENT[key][parts.PARTS[key].files[0].name]
    file.parent.mkdir(parents=True)
    file.write_bytes(b"?" * len(data))
    stamp = file.stat().st_mtime_ns
    fails(shop, "not ours", key)
    file.write_bytes(data)
    os.utime(file, ns=(stamp, stamp))
    shop.get(key)
    assert shop.has(key) == CONTENT[key]


@KEYS
def test_a_folder_in_the_place_of_a_file(shop, key):
    file = first_file(shop, key)
    file.mkdir(parents=True)
    assert "폴더가 있습니다" in fails(shop, "folder in place", key) and not shop.asked
    assert parts.in_the_way(parts.PARTS[key], shop.root).folder == file.parent
    file.rmdir()
    assert parts.in_the_way(parts.PARTS[key], shop.root) is None
    shop.get(key)


@windows_only
def test_a_file_held_by_another_program_is_told_apart_from_one_without_permission(shop):
    """진짜 파일로 본다. Python의 open()은 둘 다 같은 오류로 알린다."""
    shop.get("engine")
    home = parts.PARTS["engine"].home(shop.root)
    (home / "ggml.dll").unlink()
    parts._known.clear()
    handle = parts._open_unchangeable(str(home / "transcribe.dll"), 0, shared=0)
    try:
        assert "transcribe.dll" in fails(shop, "in use", "engine")
    finally:
        os.close(handle)
    who = getpass.getuser()
    subprocess.run(["icacls", str(home / "transcribe.dll"), "/deny", f"{who}:(RD)"], check=True, capture_output=True)
    try:
        assert "권한이 없습니다" in fails(shop, "denied", "engine")
    finally:
        subprocess.run(["icacls", str(home / "transcribe.dll"), "/remove:d", who], check=True, capture_output=True)
    shop.get("engine")
    assert shop.has("engine") == CONTENT["engine"]


@pytest.mark.parametrize("code, kind", [(225, "blocked"), (226, "blocked"), (32, "in use"), (19, "read only"), (112, "full"), (3, "files")])
def test_each_error_says_its_own_reason(shop, monkeypatch, code, kind):
    def mkdir(path, *rest):
        error = OSError(22, "?", str(path))
        error.winerror = code
        raise error
    monkeypatch.setattr(os, "mkdir", mkdir)
    text = fails(shop, kind)
    assert ("백신" in text) == (kind == "blocked")


def test_a_file_that_cannot_be_read_now_is_not_called_someone_elses(shop, monkeypatch):
    shop.get("engine")
    (parts.PARTS["engine"].home(shop.root) / "ggml.dll").unlink()
    parts._known.clear()
    monkeypatch.setattr(parts, "digest", lambda *args: (_ for _ in ()).throw(denied(32)))
    assert "transcribe.dll" in fails(shop, "in use", "engine")


@KEYS
def test_everything_is_on_the_disk_before_it_is_put_in_place(shop, monkeypatch, key):
    """제자리에 놓은 뒤 전원이 나가도 크기만 맞고 내용이 빈 파일이 남지 않는다."""
    done, rename, fsync = [], os.rename, os.fsync
    monkeypatch.setattr(parts.os, "rename", lambda *names: (done.append("rename"), rename(*names)))
    monkeypatch.setattr(parts.os, "fsync", lambda number: (done.append("fsync"), fsync(number)))
    shop.get(key)
    assert done == ["fsync"] * len(CONTENT[key]) + ["rename"]


def test_a_new_version_never_takes_the_place_of_an_old_file():
    """제자리의 파일은 바꾸지 않으므로, 새 버전의 부품은 폴더나 파일의 이름이 달라야 한다(assets/parts.json)."""
    listed = json.loads(parts.LIST.read_text(encoding="utf-8"))
    now = [f"{part.folder}/{file.name}".lower() for part in parts.read_list().values() for file in part.files]
    old = {line.split("|")[2].lower().replace("\\", "/") for line in listed["removed_too"]}
    assert all(name.startswith("vendor/") for name in old)
    assert len(now) == len(set(now)) and not old & set(now)


@windows_only
def test_missing_files_are_filled_in_while_the_others_are_in_use(shop):
    shop.get("engine")
    home = parts.PARTS["engine"].home(shop.root)
    good, gone = home / "ggml.dll", home / "transcribe.dll"
    os.utime(good, ns=(10**18, 10**18))
    gone.unlink()
    assert shop.state("engine") == parts.DAMAGED
    with open(good, "rb"):
        shop.get("engine")
    assert shop.has("engine") == CONTENT["engine"]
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
