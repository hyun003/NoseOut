"""Windows에만 있는 경로: 짝 없는 서로게이트가 든 이름(UTF-8로 저장할 수 없음)과 260자를 넘는 경로. 한 항목 때문에 전체가 멈추거나
있는 폴더가 지워진 것으로 처리되면 안 된다. 긴 경로 시험은 시스템의 긴 경로 설정이 꺼져 있을 때 뜻이 있다(켜져 있어도 통과한다)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from noseout import crawler, names, ntfs, scope, services  # noqa: E402
from noseout.indexer import Indexer  # noqa: E402
from noseout.store import IndexStore  # noqa: E402
from test_ntfs import listed, mft_records, real_volume  # noqa: E402
from test_review_fixes import FakeEmbedder  # noqa: E402
from test_ui import qt  # noqa: E402,F401

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows 경로")
TEXT = "The quarterly maintenance report lists every pump. " * 3
BAD_FILE, BAD_FOLDER = "m\ud83dbad.txt", "n\udc00dir"


def write(path: str | Path, text: str = TEXT) -> None:
    with open(path, "w", encoding="utf-8") as out:
        out.write(text)


def raw(path: Path) -> str:
    return "\\\\?\\" + str(path)


@pytest.fixture
def odd(tmp_path) -> Path:
    """a.txt, m?bad.txt, n?dir\\in.txt, z.txt"""
    root = tmp_path / "odd"
    root.mkdir()
    for name in ("a.txt", BAD_FILE, "z.txt"):
        write(f"{root}\\{name}")
    os.mkdir(f"{root}\\{BAD_FOLDER}")
    write(f"{root}\\{BAD_FOLDER}\\in.txt")
    return root


@pytest.fixture
def deep(tmp_path) -> tuple[Path, Path, Path]:
    """(고른 폴더, 경로만 260자를 넘는 파일, 폴더 경로부터 260자를 넘는 파일)"""
    root = folder = tmp_path / "long"
    while len(str(folder)) < 235:
        folder = folder / ("깊은폴더" + "x" * 14)
    longer = folder / ("더깊은" + "z" * 25)
    os.makedirs(raw(longer))
    first, second = folder / ("파일" + "y" * 30 + ".txt"), longer / "속.txt"
    write(raw(first))
    write(raw(second))
    write(root / "a.txt")
    assert len(str(first)) > 260 and len(str(longer)) > 260
    return root, first, second


def found(index) -> set[str]:
    return {name for (name,) in index.db.execute("SELECT name FROM entries")}


def troubles(index) -> list[str]:
    return [Path(p).name for (p,) in index.db.execute("SELECT path FROM trouble ORDER BY path")]


# 짝 없는 서로게이트


def test_unstorable_names_do_not_stop_registration(odd, tmp_path):
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        report = index.scan([str(odd)], [])
        assert found(index) == {"a.txt", "z.txt"} and report.trouble == 2
        assert troubles(index) == ["m\ufffdbad.txt", "n\ufffddir"]
        os.rename(f"{odd}\\{BAD_FILE}", odd / "fixed.txt")             # 이름을 고치면 들어오고 표시도 사라진다
        index.apply([str(odd / "fixed.txt")])
        assert "fixed.txt" in found(index) and troubles(index) == ["n\ufffddir"]


def test_unstorable_names_do_not_stop_ai_indexing(odd, tmp_path):
    with IndexStore(tmp_path / "index.sqlite") as store:
        report = Indexer(store, FakeEmbedder()).sync([odd])
        assert {Path(p).name: r.split(":")[0] for p, r in report.results.items()} == {"a.txt": "done", "z.txt": "done"}
        assert {r for r in report.skipped.values()} == {crawler.UNSTORABLE}
        write(f"{odd}\\later.txt")
        report = Indexer(store, FakeEmbedder()).sync_paths([str(odd)], [str(odd)])
        assert [Path(p).name for p in report.results] == ["later.txt"]


def test_mft_and_walk_agree_on_unstorable_names(odd, tmp_path):
    records, _ = mft_records(odd, volume := os.path.splitdrive(str(odd))[0] + "\\")
    parsed = [ntfs.parse_records(b"\0" * 8 + ntfs.pack_record(r.frn, r.parent, r.name, r.attrs))[0] for r in records]
    assert [r.name for r in parsed] == [r.name for r in records]       # 이름을 바꿔 읽으면 없는 파일이 목록에 들어간다
    with names.NameIndex(tmp_path / "walk.sqlite") as walked, names.NameIndex(tmp_path / "mft.sqlite") as index:
        walked.scan([], [], name_roots=[str(odd)])
        index.set_scope([], [], name_roots=[str(odd)])
        index.import_mft(volume, [str(odd)], [parsed], names.ScanReport())
        assert listed(index, odd) == listed(walked, odd) == ["a.txt", "z.txt"]
        assert troubles(index) == troubles(walked)


def test_real_usn_keeps_moving_past_an_unstorable_name(qt, tmp_path):  # noqa: F811
    root = tmp_path / "scope"
    root.mkdir()
    write(root / "a.txt")
    if real_volume(root) is None:
        pytest.skip("이 볼륨은 일반 권한 USN을 쓸 수 없음")
    service = services.NameService(tmp_path / "names.sqlite")
    try:
        service.scan_with([str(root)], [], [], [], {"method": "auto"})
        write(f"{root}\\{BAD_FILE}")
        os.mkdir(f"{root}\\{BAD_FOLDER}")
        write(f"{root}\\{BAD_FOLDER}\\in.txt")                            # 부모 폴더의 경로부터 저장할 수 없다
        write(root / "zafter.txt")
        end = time.time() + 5
        while "zafter.txt" not in found(service.index) and time.time() < end:
            service.poll()
            time.sleep(0.1)
        assert found(service.index) == {"a.txt", "zafter.txt"}
        before = service.index.volume_states()[0]["usn"]
        write(root / "last.txt")
        service.poll()
        assert "last.txt" in found(service.index) and service.index.volume_states()[0]["usn"] > before
    finally:
        service.shutdown()


# 260자를 넘는 경로


def test_long_paths_are_registered_and_stay(deep, tmp_path):
    root, first, second = deep
    with names.NameIndex(tmp_path / "names.sqlite") as index:
        index.scan([str(root)], [])
        assert {first.name, second.name, second.parent.name} <= found(index)
        again = index.scan([str(root)], [])
        assert (again.added, again.changed, again.removed, again.trouble) == (0, 0, 0, 0)
        assert [h.path for h in index.search("속.txt")] == [str(second)]     # \\?\ 를 붙이지 않은 보통 경로
        write(raw(second.with_name("새로.txt")))
        index.apply([str(second.with_name("새로.txt"))])
        os.remove(raw(first))
        index.apply([str(first)])
        assert "새로.txt" in found(index) and first.name not in found(index)


def test_real_usn_follows_long_paths(qt, deep, tmp_path):  # noqa: F811
    root, first, second = deep
    if real_volume(root) is None:
        pytest.skip("이 볼륨은 일반 권한 USN을 쓸 수 없음")
    service = services.NameService(tmp_path / "names.sqlite")
    try:
        service.scan_with([str(root)], [], [], [], {"method": "auto"})
        assert {first.name, second.name} <= found(service.index)
        os.rename(raw(second), raw(second.with_name("바뀜.txt")))
        end = time.time() + 5
        while "바뀜.txt" not in found(service.index) and time.time() < end:
            service.poll()
            time.sleep(0.1)
        assert "바뀜.txt" in found(service.index) and second.name not in found(service.index)
        assert first.name in found(service.index)
    finally:
        service.shutdown()


def test_long_paths_open_as_too_long_not_missing(deep):
    """이름 검색에는 나오지만 이 앱과 대부분의 프로그램이 열 수 없다: 지워졌다고 알리지 않는다."""
    root, first, second = deep
    if os.path.exists(second):
        pytest.skip("시스템의 긴 경로가 켜져 있어 그대로 열린다")
    assert crawler.file_problem(second) == "long" and "260자" in services.check_file(str(second))
    assert crawler.file_problem(second.with_name("없음.txt")) == "missing"
    assert scope.too_long(second) and not scope.too_long(root / "a.txt") and not scope.too_long(root / "없음.txt")


@pytest.mark.parametrize("path, expected", [
    ("C:\\짧은.txt", "C:\\짧은.txt"),
    ("C:\\" + "a" * 250, "\\\\?\\C:\\" + "a" * 250),
    ("\\\\nas\\share\\" + "a" * 250, "\\\\?\\UNC\\nas\\share\\" + "a" * 250),
    ("\\\\?\\C:\\" + "a" * 250, "\\\\?\\C:\\" + "a" * 250),
])
def test_long_prefix(path, expected):
    assert scope.long_path(path) == expected
