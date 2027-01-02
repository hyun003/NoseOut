"""Git 기록·설치 환경·TTS 출력 없이 HEAD 커밋의 소스 스냅샷을 만든다. 공개 업로드는 하지 않는다."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from noseout import programs  # noqa: E402

ALLOWED_ROOTS = {"src", "tests", "scripts", "installer", "docs", "evals", "results", "licenses"}
ALLOWED_FILES = {".gitignore", "README.md", "LICENSE", "VERSION", "THIRD_PARTY_NOTICES.md",
                 "pytest.ini", "requirements.txt", "requirements-build.txt"}
# 개발 일지·작업 규칙(PC 사양, 내부 진행 기록)과 공개 준비 과정의 내부 검토 문서는 저장소에만 두고
# 공개 스냅샷에는 넣지 않는다. 라이선스 이행 설명은 docs/binary-distribution.md와 THIRD_PARTY_NOTICES.md가 맡는다.
INTERNAL_FILES = {"AGENTS.md", "docs/progress.md",
                  "docs/exe-license-review-20261015.md", "docs/history-and-license-cleanup-20261015.md",
                  "docs/publication-review.md", "docs/github-publication.md"}
EXCLUDED_TTS = {f"tests/fixtures/{name}.wav" for name in
                ("meeting_en", "weather_en", "recipe_en", "train_ko")}
BLOCKED_SUFFIXES = {".exe", ".dll", ".gguf", ".sqlite", ".log", ".zip", ".pyc"}
CREDENTIAL = re.compile(rb"(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{35,}|"
                        rb"sk-[A-Za-z0-9_-]{25,}|AKIA[A-Z0-9]{16})")
PERSONAL_PATH = re.compile(rb"(?i)[A-Z]:[\\/]+Users[\\/]+(?!(?:Public|Default)(?:[\\/'\"\s]|$))[^\\/\s\"<>]+")
# 시험이 지어낸 경로가 적힌 줄: 파일 → 그 줄(앞뒤 빈칸 없이)의 SHA-256 앞 16자. 이름으로 거르지 않는다: 누군가의 진짜 계정 이름일 수 있다.
# 줄을 고치면 다시 걸린다. 그때 지어낸 경로인지 보고 여기도 고친다.
MADE_UP = {"tests/test_erase.py": {"577bbb5a6a2bd4be", "a56a60b2d4d159f4", "7161d486cbdfb954",
                                   "5e935b447eb7cbf2"},
           "tests/test_hangul.py": {"68851e450dcfb3b2", "69afc65054d8b1af"},
           "tests/test_speech_helper.py": {"1c7c949a1ebb8323", "e5f6348734f82c30"},
           "tests/test_unsure_rules.py": {"b5294aec9fc61fd1"}}


def looks_private(data: bytes, name: str = "") -> bool:
    """비밀정보나 사용자 폴더의 경로가 있는가. UTF-16으로 적힌 것(글자마다 0이 낀다)도 본다."""
    made_up = MADE_UP.get(name, ())
    for text in {data, data.replace(b"\0", b"")}:
        for line in text.split(b"\n"):
            if CREDENTIAL.search(line) or PERSONAL_PATH.search(line) and hashlib.sha256(line.strip()).hexdigest()[:16] not in made_up:
                return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "public-source")
    args = parser.parse_args()
    output = args.output.resolve()
    # 기존 작업을 지우지 않고 비어 있는 출력 폴더에만 만든다.
    if output.exists() and any(output.iterdir()):
        raise SystemExit("출력 폴더가 비어 있지 않습니다. 다른 폴더를 지정하세요.")
    # with_suffix는 'NoseOut-0.1.0-source'의 '.0-source'를 확장자로 보고 바꿔 버린다: 이름 끝에 붙인다.
    archive = output.with_name(output.name + ".zip")
    if archive.exists():
        raise SystemExit("같은 이름의 ZIP이 있습니다. 다른 출력 폴더를 지정하세요.")
    # 스냅샷은 커밋(HEAD)의 내용과 바이트 단위로 같아야 한다(core.autocrlf가 켜진 작업 트리는 줄바꿈이 다를 수 있음).
    # 그래서 작업 트리가 아니라 HEAD의 blob을 읽고, 커밋하지 않은 변경이 있으면 만들지 않는다.
    git = programs.find("git")
    if not git:
        raise SystemExit("PATH에서 git을 찾지 못했습니다.")
    if subprocess.check_output([git, "status", "--porcelain", "--untracked-files=all"], cwd=ROOT).strip():
        raise SystemExit("커밋하지 않은 변경이 있습니다. 커밋한 뒤 내보내세요.")
    head = subprocess.check_output([git, "rev-parse", "HEAD"], cwd=ROOT).decode().strip()
    tree = subprocess.check_output([git, "ls-tree", "-r", "-z", head], cwd=ROOT).decode("utf-8").split("\0")
    included: dict[str, bytes] = {}
    excluded: list[str] = []
    for entry in filter(None, tree):
        info, name = entry.split("\t", 1)
        mode, kind, blob = info.split()
        rel = Path(name)
        if (name in EXCLUDED_TTS or name in INTERNAL_FILES
                or (rel.parts[0] not in ALLOWED_ROOTS and name not in ALLOWED_FILES)):
            excluded.append(name)
            continue
        if kind != "blob" or mode not in ("100644", "100755"):
            raise SystemExit(f"일반 파일이 아닙니다: {name}")
        data = subprocess.check_output([git, "cat-file", "blob", blob], cwd=ROOT)
        if rel.suffix.lower() in BLOCKED_SUFFIXES or ".sqlite" in rel.name or len(data) > 20_000_000:
            raise SystemExit(f"공개 대상에 부적합한 파일을 발견했습니다: {name}")
        if rel.suffix.lower() == ".wav" and name != "tests/reference/speech.wav":
            raise SystemExit(f"출처를 확인하지 않은 음성 파일입니다: {name}")
        if looks_private(data, name):
            raise SystemExit(f"개인 경로나 비밀정보 후보입니다. 확인하세요: {name}")
        included[name] = data
    required = {"LICENSE", "licenses/DigUp-MIT.txt", "THIRD_PARTY_NOTICES.md", "README.md"}
    if not required.issubset(included):
        raise SystemExit("필수 라이선스 고지가 없습니다.")
    # 공개 문서가 스냅샷에서 뺀 내부 문서를 링크하면 깨진 링크가 된다.
    stems = b"|".join(re.escape(Path(name).stem.encode()) for name in sorted(INTERNAL_FILES))
    internal_link = re.compile(rb"\]\((?:\.\./|\./)?(?:docs/)?(?:" + stems + rb")\.md")
    linked = [name for name, data in included.items() if name.endswith(".md") and internal_link.search(data)]
    if linked:
        raise SystemExit(f"공개 문서가 내부 문서를 링크합니다: {linked}")
    output.mkdir(parents=True, exist_ok=True)
    for name, data in included.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    manifest = {"base_commit": head, "includes_working_changes": False, "includes_git_history": False,
        "status": "source snapshot; binary distribution requires docs/binary-distribution.md and corresponding sources",
        "excluded_tracked_or_untracked_files": excluded,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in included.items()}}
    (output / "PUBLIC_SOURCE_MANIFEST.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    # 원본과 복사본을 비교한 뒤 이 스냅샷만 담은 ZIP을 만든다.
    for name, data in included.items():
        if (output / name).read_bytes() != data:
            raise SystemExit(f"복사본 검증에 실패했습니다: {name}")
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(output.rglob("*")):
            if path.is_file():
                zf.write(path, Path(output.name) / path.relative_to(output))
    print(f"SOURCE_READY: {len(included)} files; archive: {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
