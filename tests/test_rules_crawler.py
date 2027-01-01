"""무엇을 읽고 무엇을 건너뛰는지 (모델 없이)."""

import os
from pathlib import Path

import pytest
from PIL import Image

from noseout import crawler, rules


@pytest.mark.parametrize("name, expected", [
    ("report.pdf", ("index", "pdf")),
    ("notes.md", ("index", "doc")),
    ("letter.docx", ("index", "doc")),
    ("page.HTML", ("index", "doc")),
    ("photo.HEIC", ("index", "image")),
    ("Screenshot 2026-10-01 093000.png", ("index", "screenshot")),
    ("스크린샷 2026-10-01.png", ("index", "screenshot")),
    ("server.key", ("skip", "key or password file")),
    ("id_ed25519", ("skip", "key or password file")),
    (".env.local", ("skip", "key or password file")),
    ("credentials.json", ("skip", "key or password file")),
    ("data.csv", ("skip", "code or data file")),
    ("main.py", ("skip", "code or data file")),
    ("song.mp3", ("index", "audio")),
    ("clip.MOV", ("index", "video")),
    ("archive.zip", ("ignore", "")),
])
def test_classify(name, expected):
    assert rules.classify(name) == expected


@pytest.mark.parametrize("stem, machine", [
    ("clip_000123", True), ("frame-0042", True), ("3f9a1c0e-1b2c", True),
    ("IMG_1234", False), ("KakaoTalk_20260101_123456", False), ("beach day", False),
])
def test_machine_names(stem, machine):
    assert rules.looks_machine_named(stem) is machine


def test_forbidden_roots():
    assert rules.forbidden_root_reason(Path("C:/")) == "drive root"
    assert rules.forbidden_root_reason(Path.home()) == "whole user folder"
    assert rules.forbidden_root_reason(Path(os.environ["SystemRoot"]) / "System32").startswith("system folder")
    assert rules.forbidden_root_reason(Path(os.environ["LOCALAPPDATA"]) / "Temp").startswith("system folder")
    assert rules.forbidden_root_reason(Path(__file__).parent) is None
    with pytest.raises(ValueError, match="drive root"):
        crawler.crawl(["C:/"])


def test_crawl_test_data(test_data):
    result = crawler.crawl([test_data])
    found = {Path(f.path).relative_to(test_data).as_posix(): f.kind for f in result.files}
    assert found["documents/lease_agreement.pdf"] == "pdf"
    assert found["documents/invoice_INV-4821.docx"] == "doc"
    assert found["documents/김치찌개_레시피.txt"] == "doc"
    assert found["pictures/sunset_beach.heic"] == "image"
    assert found["pictures/Screenshots/Screenshot 2026-10-01 093000.png"] == "screenshot"
    # 코드 프로젝트 안에서도 사람이 만든 문서는 읽는다
    assert found["code_project/Screenshot 2026-10-02 retry.png"] == "screenshot"
    assert found["code_project/NOTES.md"] == "doc"
    # 비밀·숨김·개발 폴더는 읽지 않는다
    for never in ["id_rsa", "certs/server.key", ".hidden/diary.txt", "node_modules/left-pad/README.md",
                  "measurements.csv"]:
        assert never not in found
    skipped = {Path(p).relative_to(test_data).as_posix(): why for p, why in result.skipped.items()}
    assert skipped["id_rsa"] == "key or password file"
    assert skipped["node_modules"] == "developer folder"
    assert skipped["code_project/index.js"] == "code or data file"
    assert not any(".hidden" in p for p in skipped)  # 숨김은 보고도 하지 않는다


MADE_BY_PEOPLE = ["README.md", "메모.txt", "보고서/최종.docx", "보고서/발표.pdf", "사진/실험.jpg", "녹음/회의.m4a", "영상/시연.mp4",
                  "packages/app/기획.md", "notice_1107.txt", "license_plate.jpg", "requirements.md", "license 계약 메모.txt",
                  "build-notes/빌드 방법.md", "docs/설계.md", "examples/예제 설명.txt", "엔진/구조.md"]
LEFT_OUT = ["node_modules/a/README.md", ".venv/b.md", "myenv/share/c.md", "dist/설명.md", "app/build/그림.png", "Bin/Debug/로고.png",
            "vendor/lib/README.md", "app.egg-info/SOURCES.txt", "src/__pycache__/d.txt", "logs/실행.txt", "packages/app/out/e.pdf",
            "index.html", "templates/메일.htm", "requirements.txt", "requirements-dev.txt", "LICENSE.txt", "LICENSE-MIT.md",
            "CMakeLists.txt", "NOTICE.txt", "robots.txt", "main.py", "data.csv",
            "cmake-build-debug/a.txt", "build-x64/b.txt", "build-앱-Desktop_Qt_6_MSVC_64bit-Debug/c.txt", "build_win32/d.txt",
            "vcpkg_installed/x64-windows/share/fmt/usage.txt", "src/__snapshots__/화면.txt", "엔진/CMakeLists.txt", "엔진/CMakeCache.txt",
            "출력/CMakeCache.txt", "출력/_deps/fmt/README.md", "내캐시/CACHEDIR.TAG", "내캐시/e.txt"]


@pytest.fixture
def project(tmp_path):
    """git 저장소 하나와, 그 밖의 같은 이름 폴더."""
    root = tmp_path / "작업"
    for name in MADE_BY_PEOPLE + LEFT_OUT + ["dist/Screenshot 1.png"]:
        path = root / "졸업작품" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    (root / "졸업작품" / ".git").mkdir()
    (root / "졸업작품" / "myenv" / "pyvenv.cfg").write_bytes(b"")
    (root / "bin").mkdir()
    (root / "bin" / "프로젝트 밖.html").write_bytes(b"x")
    return root


def test_documents_people_made_are_read_inside_a_project(project):
    found = {Path(f.path).relative_to(project).as_posix() for f in crawler.crawl([project]).files}
    assert found == {*(f"졸업작품/{name}" for name in MADE_BY_PEOPLE),
                     "졸업작품/dist/Screenshot 1.png",       # 전에도 찾던 것은 계속 찾는다
                     "bin/프로젝트 밖.html"}
    # 프로젝트 폴더나 그 안의 폴더를 바로 골라도 같다 (고른 폴더 위는 보지 않는다)
    inside = {Path(f.path).relative_to(project / "졸업작품").as_posix() for f in crawler.crawl([project / "졸업작품"]).files}
    assert inside == {*MADE_BY_PEOPLE, "dist/Screenshot 1.png"}


def test_watching_a_project_agrees_with_walking_it(project):
    """감시가 파일이나 폴더 하나만 살펴도 전체 걷기와 같은 판정이다."""
    whole = {f.path for f in crawler.crawl([project]).files}
    one_by_one = set()
    for path in project.rglob("*"):
        one_by_one.update(f.path for f in crawler.crawl_targets([project], [path])[0].files)
    assert one_by_one == whole


def test_user_exclusions_hold_inside_a_project(project):
    left_out = project / "졸업작품" / "보고서"
    found = {Path(f.path).name for f in crawler.crawl([project], [left_out]).files}
    assert "메모.txt" in found and not found & {"최종.docx", "발표.pdf"}


@pytest.mark.parametrize("count, kept", [(crawler.DATASET_MINIMUM - 1, True), (crawler.DATASET_MINIMUM, False)])
def test_dataset_inside_a_project_is_skipped(tmp_path, count, kept):
    frames = tmp_path / "분류과제" / "frames"
    frames.mkdir(parents=True)
    (tmp_path / "분류과제" / "pyproject.toml").write_bytes(b"")
    for i in range(count):
        (frames / f"frame_{i:05d}.png").write_bytes(b"x")
    assert bool(crawler.crawl([tmp_path]).files) is kept
    assert bool(crawler.crawl_targets([tmp_path], [frames / "frame_00001.png"])[0].files) is kept


def test_dataset_folder_is_skipped(tmp_path):
    root = tmp_path / "pics"
    (root / "frames").mkdir(parents=True)
    tiny = Image.new("RGB", (8, 8))
    for i in range(crawler.DATASET_MINIMUM):
        tiny.save(root / "frames" / f"frame_{i:05d}.png")
    tiny.save(root / "IMG_0001.png")
    result = crawler.crawl([root])
    assert [Path(f.path).name for f in result.files] == ["IMG_0001.png"]
    assert result.skipped[str((root / "frames").resolve())].startswith("looks like a dataset")


def test_links_are_not_followed(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret_plan.md").write_text("outside the chosen folder", encoding="utf-8")
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except OSError:
        # 심볼릭 링크는 개발자 모드나 관리자 권한이 필요하다: 권한 없이 되는 디렉터리 정션으로 대신 확인
        import subprocess

        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "link"), str(outside)], capture_output=True)
        if made.returncode != 0:
            pytest.skip("can't create a symlink or junction here")
    result = crawler.crawl([root])
    assert result.files == []
    assert list(result.skipped.values()) == ["link"]
