"""공개용 패키지·소스 스냅샷의 구성 규칙. 저장소 파일만 읽는다(빌드·내보내기는 하지 않음)."""

from pathlib import Path, PurePosixPath
import importlib.util
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("path", [
    "examples/widgets/dialogs/licensewizard/licensewizard.py",
    "examples/widgets/dialogs/licensewizard/doc/licensewizard.png",
    "examples/widgets/doc/src/licensewizard.qdoc",
    "tools/license_check.py",
    "src/3rdparty/libjpeg/generate_copyright.py",
    "src/3rdparty/freetype/src/tools/update-copyright",
    "src/3rdparty/freetype/src/tools/update-copyright-year",
    "src/3rdparty/freetype/src/tools/no-copyright",
    "src/gui/vulkan/licenseheader.h.in",
    "src/tools/moc/util/licenseheader.cpp.in",
    "cmake/QtPublicSbomLicenseHelpers.cmake",
    "coin/instructions/run_license_check.yaml",
    "tests/auto/corelib/io/qfile/forCopying.txt",
    "tests/manual/examples/widgets/tools/settingseditor/inifiles/licensepage.ini",
    "tests/auto/cmake/RunCMake/Sbom/custom_licenses/LicenseRef-TestLicense.txt",
    "licenseRule.json",
    "sources/pyside6/PySide6/licensecomment.txt",
])
def test_qt_notice_filter_skips_files_that_only_mention_licenses(path):
    assert not load("collect_qt_notices").is_notice(PurePosixPath(path))


@pytest.mark.parametrize("path", [
    "LICENSES/LGPL-3.0-only.txt", "src/3rdparty/zlib/LICENSE", "src/3rdparty/pcre2/LICENCE.md",
    "src/3rdparty/pcre2/LICENSE-SLJIT", "src/3rdparty/freetype/BDF-LICENSE.txt", "src/3rdparty/libjpeg/COPYRIGHT.txt",
    "src/3rdparty/sha3/CC0_LICENSE", "sources/shiboken6/COPYING.libshiboken", "src/gui/opengl/LICENSE.KHRONOS.txt",
    "cmake/3rdparty/kwin/COPYING-CMAKE-SCRIPTS", "src/3rdparty/libjpeg/ijg-license.txt",
])
def test_qt_notice_filter_keeps_notice_texts(path):
    assert load("collect_qt_notices").is_notice(PurePosixPath(path))


def test_bundled_qt_notices_are_only_notice_texts():
    collect = load("collect_qt_notices")
    folder = ROOT / "licenses" / "Qt-6.12.0"
    files = [p.relative_to(folder) for p in folder.rglob("*") if p.is_file()]
    assert files
    assert [p for p in files if not collect.is_notice(PurePosixPath(*p.parts[1:]))] == []


def test_playback_parts_have_notices_and_sources():
    import json

    build = load("build_exe")
    sources = json.loads((ROOT / "licenses" / "corresponding-sources.json").read_text(encoding="utf-8"))["components"]
    names = {part["file"] for part in sources}
    assert {"qtmultimedia-everywhere-src-6.12.0.tar.xz", "ffmpeg-9.0.1.tar.gz", "qt-ffmpeg-build/install-ffmpeg.ps1",
            "qt-ffmpeg-build/ffmpeg_config_options.txt"} <= names
    assert all(re.fullmatch(r"[0-9a-f]{64}", part["sha256"]) and part["url"].startswith("https://") for part in sources)
    assert (ROOT / "licenses" / "FFmpeg-9.0.1" / "COPYING.LGPLv2.1").is_file()
    notices = ROOT / "licenses" / "Qt-6.12.0" / "qtmultimedia-everywhere-src-6.12.0" / "src" / "3rdparty" / "ffmpeg"
    assert (notices / "LICENSE.LGPL-2.1-or-later.txt").is_file()
    assert not build.MULTIMEDIA & set(build.UNUSED_QT)


def test_build_stops_when_playback_files_are_missing_or_other_addons_slip_in(tmp_path, monkeypatch):
    import importlib.metadata

    build = load("build_exe")
    listed = {"PySide6_Addons": [f"PySide6/{n}" for n in (*build.MULTIMEDIA, *build.UNUSED_QT, "Qt6Charts.dll")],
              "PySide6_Essentials": ["PySide6/Qt6Core.dll"]}
    monkeypatch.setattr(importlib.metadata, "files", lambda name: listed[name])
    folder = tmp_path / "_internal" / "PySide6"
    (folder / "plugins" / "multimedia").mkdir(parents=True)
    for name in (*build.MULTIMEDIA, "Qt6Core.dll"):
        (folder / name).write_bytes(b"")
    for name in build.UNUSED_QT:
        (folder / "plugins" / "multimedia" / name).write_bytes(b"")
    build.keep_only_multimedia(tmp_path)
    assert {p.name for p in folder.rglob("*.*")} == {*build.MULTIMEDIA, "Qt6Core.dll"}
    (folder / "Qt6Charts.dll").write_bytes(b"")
    with pytest.raises(SystemExit, match="Qt6Charts"):
        build.keep_only_multimedia(tmp_path)
    (folder / "Qt6Charts.dll").unlink()
    (folder / "avcodec-63.dll").unlink()
    with pytest.raises(SystemExit, match="avcodec-63"):
        build.keep_only_multimedia(tmp_path)


def test_speech_parts_are_left_out_of_the_public_package(tmp_path, monkeypatch):
    """공개용에는 넣지 않는다(앱에서 받는다). 개인용에는 받아 둔 엔진과 모델을 옮긴다."""
    import json

    build = load("build_exe")
    assets = Path("src") / "noseout" / "assets"
    listed = json.loads((ROOT / assets / "parts.json").read_text(encoding="utf-8"))
    (tmp_path / assets).mkdir(parents=True)
    (tmp_path / assets / "parts.json").write_text(json.dumps(listed), encoding="utf-8")
    folder = tmp_path / listed["engine"]["folder"]
    model = listed["model"]["files"][0]["file"]
    folder.mkdir(parents=True)
    (folder / "transcribe.dll").write_bytes(b"dll")
    monkeypatch.setattr(build, "ROOT", tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "models").mkdir(parents=True)
    build.copy_speech_parts(bundle, public=False)            # 모델이 없으면 엔진만 넣지 않는다
    assert not (bundle / "vendor").exists()
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / model).write_bytes(b"model")
    build.copy_speech_parts(bundle, public=True)
    assert not (bundle / "vendor").exists() and not list((bundle / "models").iterdir())
    build.copy_speech_parts(bundle, public=False)
    assert (bundle / "vendor" / "transcribe" / folder.name / "transcribe.dll").read_bytes() == b"dll"
    assert (bundle / "models" / model).read_bytes() == b"model"
    for part in (listed["ffmpeg"], listed["engine"], listed["model"]):
        assert part["url"].startswith("https://") and re.fullmatch(r"[0-9a-f]{64}", part["sha256"])


def test_vulkan_engine_is_checked_and_copied(tmp_path, monkeypatch):
    """공식 릴리스의 그 파일만 넣고, CUDA 엔진 옆이 아니라 앱이 찾는 하위 폴더에 둔다."""
    import hashlib
    import json

    from noseout import engine

    build = load("build_exe")
    assert re.fullmatch(r"[0-9a-f]{64}", build.VULKAN_SHA256)
    monkeypatch.setattr(build, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="vulkan-x64.zip"):
        build.copy_vulkan(tmp_path / "bundle")
    path = tmp_path / engine.VULKAN_DLL.relative_to(engine.ROOT)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"another file")
    with pytest.raises(SystemExit, match="해시가 다름"):
        build.copy_vulkan(tmp_path / "bundle")
    assert not (tmp_path / "bundle").exists()
    monkeypatch.setattr(build, "VULKAN_SHA256", hashlib.sha256(b"another file").hexdigest())
    build.copy_vulkan(tmp_path / "bundle")
    assert (tmp_path / "bundle" / engine.VULKAN_DLL.relative_to(engine.ROOT)).read_bytes() == b"another file"
    listed = {notice["file"]: notice["sha256"] for notice in
              json.loads((ROOT / "licenses" / "PROVENANCE.json").read_text(encoding="utf-8"))["upstream_notices"]}
    for name in ("Vulkan-Headers-LICENSE.md", "Vulkan-Headers-MIT.txt", "SPIRV-Headers-LICENSE"):
        text = (ROOT / "licenses" / "Vulkan-SDK-1.4.357" / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(text).hexdigest() == listed[f"Vulkan-SDK-1.4.357/{name}"]


def test_source_snapshot_leaves_out_internal_documents():
    export = load("export_source")
    internal = {"AGENTS.md", "docs/progress.md", "docs/exe-license-review-20261015.md",
                "docs/history-and-license-cleanup-20261015.md", "docs/publication-review.md",
                "docs/github-publication.md"}
    assert internal <= export.INTERNAL_FILES
    assert "AGENTS.md" not in export.ALLOWED_FILES
    stems = "|".join(re.escape(PurePosixPath(name).stem) for name in internal)
    link = re.compile(rf"\]\((?:\.\./|\./)?(?:docs/)?(?:{stems})\.md")
    public_docs = [ROOT / "README.md", ROOT / "THIRD_PARTY_NOTICES.md"] + [
        p for p in (ROOT / "docs").glob("*.md") if f"docs/{p.name}" not in internal]
    assert [p.name for p in public_docs if link.search(p.read_text(encoding="utf-8"))] == []


def test_source_snapshot_can_be_made_from_what_is_committed():
    """시험이 지어낸 경로 하나 때문에 배포할 때가 되어서야 소스 묶음을 못 만드는 일이 없게 한다. 진짜 이름이 든 경로는 여기서 걸린다."""
    import subprocess

    export = load("export_source")
    drive = "C:"                                          # 이어 적으면 이 파일이 걸린다
    assert export.looks_private(b"ghp_" + b"a" * 36)
    for name in ("kim2", "hong", "a", "me", "사용자", "Publican"):        # 시험에 흔히 쓰는 이름도 누군가의 진짜 계정 이름일 수 있다
        line = rf"열지 못함: {drive}\Users\{name}\a.txt"
        assert export.looks_private(line.encode()) and export.looks_private(line.encode("utf-16-le")), name
        assert export.looks_private(line.encode(), "tests/test_hangul.py")
    assert not export.looks_private(rf"{drive}\Users\Public\a.txt {drive}\Users\<이름>\a.txt".encode())
    try:
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode("utf-8").split("\0")
    except (OSError, subprocess.CalledProcessError):      # Git 기록 없이 소스만 받은 폴더
        names = [path.relative_to(ROOT).as_posix() for root in export.ALLOWED_ROOTS for path in (ROOT / root).rglob("*")
                 if path.suffix in (".py", ".md", ".iss", ".json", ".txt")]
    files = [name for name in names if name and name not in export.INTERNAL_FILES
             and (name.split("/")[0] in export.ALLOWED_ROOTS or name in export.ALLOWED_FILES) and (ROOT / name).is_file()]
    assert len(files) > 100
    assert [name for name in files if export.looks_private((ROOT / name).read_bytes(), name)] == []
    assert set(export.MADE_UP) <= set(files)


def test_source_archive_has_every_listed_source_and_ours(tmp_path, monkeypatch):
    """나눠 줄 때 함께 둘 대응 소스 ZIP. 목록의 소스는 크기와 해시가 맞는 것만 담는다."""
    import hashlib
    import json
    import zipfile

    sources = load("build_sources")
    listed = json.loads(sources.LISTING.read_text(encoding="utf-8"))["components"]
    assert all(item["url"].startswith("https://") and re.fullmatch("[0-9a-f]{64}", item["sha256"]) for item in listed)
    names = " ".join(item["file"] for item in listed)
    assert all(part in names for part in ("qtbase-", "qtsvg-", "qtimageformats-", "qttranslations-", "qtmultimedia-", "pyside-setup-",
                                          "ffmpeg-", "qt-ffmpeg-build/", "certifi-"))

    origin = tmp_path / "주는 곳"
    (origin / "안").mkdir(parents=True)
    (origin / "안" / "a.tar.xz").write_bytes(b"source")
    item = {"file": "안/a.tar.xz", "url": (origin / "안" / "a.tar.xz").as_uri(), "bytes": 6, "sha256": hashlib.sha256(b"source").hexdigest()}
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    listing = tmp_path / "목록.json"
    listing.write_text(json.dumps({"archive": f"NoseOut-{version}-corresponding-sources.zip", "components": [item]}), encoding="utf-8")
    monkeypatch.setattr(sources, "LISTING", listing)

    changes = []

    def snapshot(command, check):
        folder = Path(command[-1])
        folder.mkdir(parents=True)
        (folder / "LICENSE").write_text("MIT", encoding="utf-8")
        (folder / "PUBLIC_SOURCE_MANIFEST.json").write_text(
            json.dumps({"base_commit": "abc", "files": {"LICENSE": hashlib.sha256(b"MIT").hexdigest()}}), encoding="utf-8")
        for change in changes:
            change(folder)

    monkeypatch.setattr(sources.subprocess, "run", snapshot)
    archive = sources.build(tmp_path / "out", tmp_path / "cache")
    with zipfile.ZipFile(archive) as zf:
        found = {name.split("/", 1)[1]: zf.read(name) for name in zf.namelist()}
    assert found["upstream/안/a.tar.xz"] == b"source" and found["NoseOut/LICENSE"] == b"MIT" and "README.md" in found
    assert json.loads(found["SOURCE_MANIFEST.json"])["base_commit"] == "abc"
    with pytest.raises(SystemExit, match="같은 이름"):
        sources.build(tmp_path / "out", tmp_path / "cache")

    # 받은 뒤나 내보낸 뒤에 파일이 바뀌면, 정해진 해시와 다른 것을 담지 않는다
    for number, change in enumerate((lambda _: (tmp_path / "cache/안/a.tar.xz").write_bytes(b"edited"), lambda folder: (folder / "LICENSE").write_bytes(b"GPL"),
                                     lambda folder: (folder / "메모.txt").write_bytes(b"x"))):
        changes[:] = [change]
        with pytest.raises(SystemExit, match="바뀌었습니다|섞이거나"):
            sources.build(tmp_path / f"changed{number}", tmp_path / "cache")
        assert not list((tmp_path / f"changed{number}").iterdir())
        (tmp_path / "cache/안/a.tar.xz").write_bytes(b"source")
    changes.clear()

    (origin / "안" / "a.tar.xz").write_bytes(b"change")
    with pytest.raises(SystemExit, match="해시"):
        sources.build(tmp_path / "out2", tmp_path / "cache2")
    assert not [path for path in (tmp_path / "cache2").rglob("*") if path.is_file()] and not list((tmp_path / "out2").iterdir())


class Sent:
    """정해진 만큼 주고 끊기는 내려받기"""

    def __init__(self, blocks: list):
        self.blocks = iter(blocks)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self, size: int) -> bytes:
        block = next(self.blocks, b"")
        if isinstance(block, Exception):
            raise block
        return block


def test_files_already_there_are_never_replaced_by_a_download(tmp_path, monkeypatch):
    """임시 파일은 없던 이름으로 만들고, 받아 둘 자리에 다른 파일이 있으면 바꾸지 않고 멈춘다. 끊기거나 너무 크면 반쪽 파일을 남기지 않는다."""
    import hashlib
    import http.client

    pinned = load("pinned")
    target, digest = tmp_path / "a.zip", hashlib.sha256(b"right").hexdigest()
    mine = tmp_path / "a.zip.part"
    mine.write_bytes(b"memo")
    sent = []
    monkeypatch.setattr(pinned.urllib.request, "urlopen", lambda *_, **__: Sent(sent))
    endless = (b"x" * 10 for _ in iter(int, 1))
    for blocks, said in (([b"wrong"], "해시"), ([b"ri"], "해시"), ([b"ri", ConnectionResetError("cut")], "끊겼습니다"),
                         ([b"ri", http.client.IncompleteRead(b"")], "끊겼습니다"), (endless, "커서")):
        sent = blocks
        with pytest.raises(SystemExit, match=said):
            pinned.fetch("https://example.com/a", target, 5, digest)
        assert [path.name for path in tmp_path.iterdir()] == ["a.zip.part"] and mine.read_bytes() == b"memo"
    sent = [b"right"]
    assert pinned.fetch("https://example.com/a", target, 5, digest) == target and target.read_bytes() == b"right"
    target.write_bytes(b"my own file")
    with pytest.raises(SystemExit, match="바꾸지 않고"):
        pinned.fetch("https://example.com/a", target, 5, digest)
    assert target.read_bytes() == b"my own file" and mine.read_bytes() == b"memo" and len(list(tmp_path.iterdir())) == 2
    other = tmp_path / "b.zip"

    class Late(Sent):
        def __exit__(self, *_):
            other.write_bytes(b"made meanwhile")

    monkeypatch.setattr(pinned.urllib.request, "urlopen", lambda *_, **__: Late([b"right"]))
    with pytest.raises(SystemExit, match="생겼습니다"):
        pinned.fetch("https://example.com/b", other, 5, digest)
    assert other.read_bytes() == b"made meanwhile" and len(list(tmp_path.iterdir())) == 3


def test_first_run_batch_file_is_utf8_without_bom_and_ascii_comments():
    data = (ROOT / "scripts" / "first_run.bat").read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8")
    lines = text.replace("\r\n", "\n").split("\n")
    assert lines[:2] == ["@echo off", "chcp 65001 >nul"]
    # cmd가 긴 UTF-8 주석 줄 뒤에서 줄 위치를 잘못 잡으므로 주석은 ASCII만
    assert all(line.isascii() for line in lines if line.lower().startswith("rem"))
    assert "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist" in text
    from noseout import runtime_setup

    checked = re.search(r"for %%D in \(([^)]+)\)", text)[1]            # NoseOut.exe가 확인하는 것과 같아야 한다
    assert tuple(checked.split()) == runtime_setup.REQUIRED and "NoseOut.exe" in text


def test_guide_in_the_zip_is_enough_by_itself():
    """ZIP만 받은 사람에게는 사용법.txt밖에 없다. 설치한 사람과 할 일이 다르다."""
    guide = load("build_exe").guide(True)
    installed, zipped = guide.split("[설치 파일로 설치했으면]")[1].split("[ZIP을 받았으면]")
    assert "설치 파일을 다시 실행" in installed and "압축" not in installed
    assert "처음 실행.bat" in zipped and "주소 칸" in zipped and r'-File ".\런타임 준비.ps1"' in zipped
    assert "일부가 빠졌거나 오래되었다고" in zipped and "말한 내용" in zipped and "그 폴더가 없고 예전 이름의 DigUpWin 폴더가 있으면" in zipped
    assert "공개 배포 라이선스 검토를 완료한 설치 파일이 아닙니다" in load("build_exe").guide(False)
