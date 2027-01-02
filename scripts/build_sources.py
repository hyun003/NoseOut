"""설치 파일이나 실행 파일 ZIP과 같은 곳에 두는 대응 소스 ZIP을 만든다. 올리지는 않는다.

실행: .venv/Scripts/python scripts/build_sources.py
licenses/corresponding-sources.json에 적힌 공식 소스를 받아 크기와 SHA-256을 확인하고, HEAD 커밋의 NoseOut 소스(export_source.py)와 함께 묶는다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pinned  # noqa: E402

LISTING = ROOT / "licenses" / "corresponding-sources.json"
SNAPSHOT = "PUBLIC_SOURCE_MANIFEST.json"
README = """# NoseOut {version} 대응 소스

설치 파일이나 실행 파일 ZIP과 같은 배포 위치에서 이 ZIP도 제공하세요.

- `NoseOut/`: 앱 소스, 빌드 도구, 설명과 고지
- `upstream/`: 고치지 않은 공식 소스. Qt 6.12.0, PySide6/shiboken6, FFmpeg와 Qt가 그것을 빌드한 스크립트, certifi(MPL-2.0)

앱을 다시 만들려면 `NoseOut/README.md`와 `NoseOut/docs/binary-distribution.md`를 봅니다.
Qt를 바꾸려면 Qt 소스의 Windows 빌드 안내와 pyside-setup의 README.pyside6.md에 따라 MSVC 2022와 CMake/Ninja로
호환되는 x64, Qt 6.12 ABI를 빌드한 뒤 앱의 `_internal` 폴더에 넣습니다.
원본의 주소와 해시는 `SOURCE_MANIFEST.json`에 있습니다.
"""


def checked(snapshot: dict, source: Path) -> dict[str, tuple[Path, str]]:
    """내보낸 우리 소스: ZIP에 넣을 이름 → (파일, 커밋에서 읽은 내용의 SHA-256). export_source.py의 목록과 다르면 멈춘다."""
    listed = snapshot["files"] | {SNAPSHOT: pinned.sha256(source / SNAPSHOT)}
    found = {path.relative_to(source).as_posix(): path for path in sorted(source.rglob("*")) if path.is_file()}
    if set(found) != set(listed):
        raise SystemExit("내보낸 소스에 섞이거나 없어진 파일이 있습니다: " + ", ".join(sorted(set(found) ^ set(listed))[:10]))
    return {f"NoseOut/{name}": (path, listed[name]) for name, path in found.items()}


def pack(archive: Path, files: dict[str, tuple[Path, str]], notes: dict[str, str]) -> None:
    """files를 담고, 다 담은 ZIP을 처음부터 다시 읽어 모두 정해진 해시와 같을 때만 archive라는 이름을 준다."""
    with pinned.fresh(archive) as (partial, out):
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, (path, _) in files.items():
                zf.write(path, f"{archive.stem}/{name}",
                         zipfile.ZIP_STORED if path.suffix in (".xz", ".gz") else zipfile.ZIP_DEFLATED)
            for name, text in notes.items():
                zf.writestr(f"{archive.stem}/{name}", text)
        out.close()
        with zipfile.ZipFile(partial) as zf:
            if sorted(zf.namelist()) != sorted(f"{archive.stem}/{name}" for name in (*files, *notes)):
                raise SystemExit("만든 ZIP의 파일이 목록과 다릅니다. 지우고 멈췄습니다.")
            for name, (_, digest) in files.items():
                with zf.open(f"{archive.stem}/{name}") as inside:
                    if hashlib.file_digest(inside, "sha256").hexdigest() != digest:
                        raise SystemExit(f"담는 동안 파일이 바뀌었습니다. 만들던 ZIP을 지우고 멈췄습니다: {name}")
        try:
            pinned.put(partial, archive)
        except FileExistsError:
            raise SystemExit(f"만드는 동안 같은 이름의 ZIP이 생겼습니다. 바꾸지 않고 멈췄습니다: {archive}") from None


def build(output: Path, cache: Path) -> Path:
    listing = json.loads(LISTING.read_text(encoding="utf-8"))
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    archive = output / listing["archive"]
    if archive.name != f"NoseOut-{version}-corresponding-sources.zip":
        raise SystemExit(f"licenses/corresponding-sources.json의 이름이 VERSION({version})과 다릅니다: {archive.name}")
    if archive.exists():
        raise SystemExit(f"같은 이름의 ZIP이 있습니다. 지우거나 다른 출력 폴더를 지정하세요: {archive}")
    output.mkdir(parents=True, exist_ok=True)
    files = {f"upstream/{item['file']}": (pinned.fetch(item["url"], cache / item["file"], item["bytes"], item["sha256"]), item["sha256"])
             for item in listing["components"]}
    with tempfile.TemporaryDirectory(prefix="noseout-sources-") as temporary:
        source = Path(temporary) / "NoseOut"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "export_source.py"), "--output", str(source)], check=True)
        snapshot = json.loads((source / SNAPSHOT).read_text(encoding="utf-8"))
        files |= checked(snapshot, source)
        manifest = {"version": version, "base_commit": snapshot["base_commit"], "components": listing["components"],
                    "files": {name: digest for name, (_, digest) in files.items()}}
        pack(archive, files, {"SOURCE_MANIFEST.json": json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                              "README.md": README.format(version=version)})
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "installer")
    parser.add_argument("--cache", type=Path, default=ROOT / ".tmp" / "tools" / "sources")
    args = parser.parse_args()
    archive = build(args.output.resolve(), args.cache.resolve())
    print(f"SOURCES_READY: {archive} ({archive.stat().st_size:,}바이트, SHA-256 {pinned.sha256(archive)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
