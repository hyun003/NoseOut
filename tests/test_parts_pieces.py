"""주소 여럿에서 받는 부품(parts.json의 downloads)과, 받은 부품을 지우기 (parts.py)."""

import ctypes
import json
import os
import re
import threading
from dataclasses import replace
from pathlib import Path

import pytest
from parts_shop import CONTENT, PIECES, Shop, cut, noise, qt, sha, shop, status  # noqa: F401

from noseout import indexer, parts

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows의 파일 공유")
LARGE, SMALL = PIECES[0], PIECES[1]


def put(shop, *names):
    """이미 받아 놓은 것처럼."""
    home = parts.PARTS["cuda"].home(shop.root)
    home.mkdir(parents=True, exist_ok=True)
    for name in names:
        (home / name).write_bytes(CONTENT["cuda"][name])
    return home


def asked(shop):
    return [path for path, _ in shop.asked]


def leftovers(shop):
    return [p.name for p in shop.root.iterdir() if p.name.startswith(".")]


def test_the_list_says_which_engine_the_part_belongs_to():
    """엔진만 올리고 이 부품을 그대로 두면 여기서 걸린다."""
    import importlib.util

    about = importlib.util.spec_from_file_location("build_exe", Path(__file__).parents[1] / "scripts" / "build_exe.py")
    build = importlib.util.module_from_spec(about)
    about.loader.exec_module(build)
    part = parts.read_list()["cuda"]
    assert re.search(r"llama\.cpp-(b\d+)", indexer.ENGINE)[1] == part.version == re.search(r"llama-(b\d+)-", build.VULKAN_ZIP)[1]
    assert part.folder == f"vendor/cuda/llama-{part.version}" and part.fits.name == "vendor/llama/ggml-base.dll"
    assert all(f"/llama.cpp/releases/download/{part.version}/" in piece.url for piece in part.pieces)
    assert part.files[-1].name == "ggml-cuda.dll"           # 마지막에 놓고 가장 먼저 지운다


def test_a_flat_entry_and_one_with_downloads_are_both_read(tmp_path):
    listed = json.loads(parts.LIST.read_text(encoding="utf-8"))
    flat = parts.read_list()["model"]
    assert flat.each == (flat,) and flat.url and not flat.packed
    one = {key: listed["model"].pop(key) for key in ("url", "bytes", "sha256", "begins", "inside", "files")}
    listed["model"]["downloads"] = [one]
    (tmp_path / "parts.json").write_text(json.dumps(listed), encoding="utf-8")
    again = parts.read_list(tmp_path / "parts.json")["model"]
    assert again.pieces == (flat,) and (again.size, again.files, again.folder) == (flat.size, flat.files, flat.folder)


def test_both_archives_are_received_and_put_in_one_folder(shop):
    told, part = [], parts.PARTS["cuda"]
    shop.get("cuda", say=lambda doing, received: told.append((doing, received)))
    assert shop.has("cuda") == CONTENT["cuda"] and shop.state("cuda") == parts.READY and not leftovers(shop)
    assert asked(shop) == ["/cuda-0", "/cuda-1"] and not list(shop.root.parent.rglob("evil.exe"))
    received = [amount for doing, amount in told if doing == "receiving"]
    assert received == sorted(received) and received[-1] == part.size
    shop.get("cuda")
    assert len(shop.asked) == 2                             # 다시 받지 않는다


def test_with_only_one_archive_in_place_it_waits_for_the_other(shop):
    put(shop, *LARGE)
    part = parts.PARTS["cuda"]
    assert shop.state("cuda") == parts.MISSING              # 손상된 것이 아니다
    assert parts.part_received(part, shop.root) == part.pieces[0].size
    shop.get("cuda")
    assert asked(shop) == ["/cuda-1"] and shop.state("cuda") == parts.READY


def test_a_cut_download_goes_on_from_where_it_stopped(shop):
    part = parts.PARTS["cuda"]
    shop.acts = [lambda handler: handler.serve(), *[cut(30_000), *[status(503)] * 3]]
    with pytest.raises(parts.Trouble):
        shop.get("cuda")
    assert shop.state("cuda") == parts.MISSING and parts.part_received(part, shop.root) >= part.pieces[0].size + 30_000
    shop.acts, shop.asked[:] = [], []
    shop.get("cuda")
    assert asked(shop) == ["/cuda-1"] and "Range" in shop.asked[0][1] and shop.state("cuda") == parts.READY and not leftovers(shop)


def test_a_wrong_archive_is_not_put_in_place(shop):
    shop.goods["/cuda-1"] = shop.goods["/cuda-1"][:-1] + b"?"
    with pytest.raises(parts.Trouble) as caught:
        shop.get("cuda")
    assert caught.value.kind == "different" and set(shop.has("cuda")) == set(LARGE) and shop.state("cuda") == parts.MISSING


def test_the_room_for_everything_is_checked_before_the_first_byte(shop, monkeypatch):
    part = parts.PARTS["cuda"]
    first, second = part.pieces
    most = max(first.size + first.unpacked, first.unpacked + second.size + second.unpacked) + parts.SPARE
    usage = parts.shutil.disk_usage(shop.root)
    monkeypatch.setattr(parts.shutil, "disk_usage", lambda _: usage._replace(free=most - 1))
    with pytest.raises(parts.Trouble) as caught:
        shop.get("cuda")
    assert caught.value.kind == "full" and not shop.asked and not leftovers(shop)
    monkeypatch.setattr(parts.shutil, "disk_usage", lambda _: usage._replace(free=most))
    shop.get("cuda")
    assert shop.state("cuda") == parts.READY


@pytest.mark.parametrize("name", ["ggml-vulkan.dll", "ggml-cuda-old.dll"])
def test_a_program_that_is_not_ours_keeps_the_folder_out_of_use(shop, name):
    """엔진은 이 폴더에 있는 것을 모두 불러온다."""
    home = put(shop, *LARGE, *SMALL)
    assert shop.state("cuda") == parts.READY
    (home / name).write_bytes(b"x")
    assert shop.state("cuda") == parts.DAMAGED
    assert parts.in_the_way(parts.PARTS["cuda"], shop.root).folder == home


# 지우기


def test_only_files_with_the_listed_content_are_removed(shop):
    home = put(shop, *LARGE, *SMALL)
    (home / "cudart64_13.dll").write_bytes(noise("someone else's", 20_000))
    (home / "메모.txt").write_bytes(b"mine")
    parts.remove(parts.PARTS["cuda"], shop.root)
    assert shop.has("cuda") == {"cudart64_13.dll": noise("someone else's", 20_000), "메모.txt": b"mine"}


def test_nothing_is_left_after_removing(shop):
    shop.get("cuda")
    part = parts.PARTS["cuda"]
    for file in part.files:                                  # 쓰느라 열어 두었다
        assert parts.trusted(part.home(shop.root) / file.name, shop.root)
    parts.remove(part, shop.root)
    assert shop.state("cuda") == parts.MISSING and not (shop.root / "vendor").exists()
    shop.get("cuda")
    assert shop.state("cuda") == parts.READY


@windows_only
def test_nothing_is_removed_while_another_program_has_one_open(shop):
    home = put(shop, *LARGE, *SMALL)
    with open(home / "cublas64_13.dll", "rb"), pytest.raises(parts.Trouble) as caught:
        parts.remove(parts.PARTS["cuda"], shop.root)
    assert caught.value.kind == "in use" and shop.has("cuda") == CONTENT["cuda"] and shop.state("cuda") == parts.READY


@windows_only
def test_nothing_is_removed_while_a_library_is_loaded(shop, monkeypatch):
    """불러온 DLL은 지우려고 열 수는 있지만 지워지지 않는다."""
    library = Path(os.environ["SystemRoot"], "System32", "version.dll").read_bytes()
    part = parts.PARTS["cuda"]
    piece = replace(part.pieces[1], files=(parts.File("ggml-cuda.dll", len(library), sha(library)),))
    monkeypatch.setitem(parts.PARTS, "cuda", part := parts.joined([part.pieces[0], piece], part.fits))
    home = put(shop, *LARGE)
    (home / "ggml-cuda.dll").write_bytes(library)
    kernel = ctypes.WinDLL("kernel32")
    kernel.LoadLibraryW.restype, kernel.FreeLibrary.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    loaded = kernel.LoadLibraryW(str(home / "ggml-cuda.dll"))
    assert loaded
    try:
        with pytest.raises(parts.Trouble) as caught:
            parts.remove(part, shop.root)
        assert caught.value.kind == "in use" and shop.state("cuda") == parts.READY
    finally:
        kernel.FreeLibrary(loaded)
    monkeypatch.setattr(parts, "PATIENCE", 10)
    parts.remove(part, shop.root)
    assert not home.exists()


@windows_only
def test_removing_waits_for_an_engine_that_is_just_ending(shop, monkeypatch):
    monkeypatch.setattr(parts, "PATIENCE", 10)
    home = put(shop, *LARGE, *SMALL)
    held = open(home / "ggml-cuda.dll", "rb")
    timer = threading.Timer(0.5, held.close)
    timer.start()
    parts.remove(parts.PARTS["cuda"], shop.root)
    timer.join()
    assert not home.exists()


def test_files_of_an_older_engine_are_removed_too(shop, monkeypatch):
    """앱이 업데이트되어 엔진의 판이 바뀐 뒤: 옛 파일은 쓰지 않고, 새것을 지울 때나 받은 뒤에 함께 지운다."""
    old = shop.root / "vendor" / "cuda" / "llama-b10000"
    old.mkdir(parents=True)
    (old / "ggml-cuda.dll").write_bytes(b"old cuda")
    (old / "cudart64_13.dll").write_bytes(b"changed!")
    ours = shop.root / "vendor" / "ffmpeg" / "old" / "ffplay.exe"
    ours.parent.mkdir(parents=True)
    ours.write_bytes(b"play")
    monkeypatch.setattr(parts, "_removed_too", lambda: [("vendor/cuda/llama-b10000/ggml-cuda.dll", 8, sha(b"old cuda")),
                                                        ("vendor/cuda/llama-b10000/cudart64_13.dll", 8, sha(b"original")),
                                                        ("vendor/ffmpeg/old/ffplay.exe", 4, sha(b"play"))])
    part = parts.PARTS["cuda"]
    assert shop.state("cuda") == parts.MISSING and len(parts.old_files(part, shop.root)) == 2
    parts.remove_old(part, shop.root)
    assert [p.name for p in old.iterdir()] == ["cudart64_13.dll"] and ours.exists()
