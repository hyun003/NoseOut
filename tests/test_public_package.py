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


def test_first_run_batch_file_is_utf8_without_bom_and_ascii_comments():
    data = (ROOT / "scripts" / "first_run.bat").read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8")
    lines = text.replace("\r\n", "\n").split("\n")
    assert lines[:2] == ["@echo off", "chcp 65001 >nul"]
    # cmd가 긴 UTF-8 주석 줄 뒤에서 줄 위치를 잘못 잡으므로 주석은 ASCII만
    assert all(line.isascii() for line in lines if line.lower().startswith("rem"))
    assert "https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist" in text
    assert all(name in text for name in ("vcruntime140.dll", "msvcp140.dll", "NoseOut.exe"))
