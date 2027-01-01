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
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
LISTING = ROOT / "licenses" / "corresponding-sources.json"
README = """# NoseOut {version} 대응 소스

설치 파일이나 실행 파일 ZIP과 같은 배포 위치에서 이 ZIP도 제공하세요.

- `NoseOut/`: 앱 소스, 빌드 도구, 설명과 고지
- `upstream/`: 고치지 않은 공식 소스. Qt 6.12.0, PySide6/shiboken6, FFmpeg와 Qt가 그것을 빌드한 스크립트, certifi(MPL-2.0)

앱을 다시 만들려면 `NoseOut/README.md`와 `NoseOut/docs/binary-distribution.md`를 봅니다.
Qt를 바꾸려면 Qt 소스의 Windows 빌드 안내와 pyside-setup의 README.pyside6.md에 따라 MSVC 2022와 CMake/Ninja로
호환되는 x64, Qt 6.12 ABI를 빌드한 뒤 앱의 `_internal` 폴더에 넣습니다.
원본의 주소와 해시는 `SOURCE_MANIFEST.json`에 있습니다.
"""


def digest(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(component: dict, cache: Path) -> Path:
    """적힌 크기와 해시가 맞는 파일만 돌려준다. 받아 둔 것이 맞으면 다시 받지 않는다."""
    def right(path: Path) -> bool:
        return path.is_file() and path.stat().st_size == component["bytes"] and digest(path) == component["sha256"]

    target = cache / component["file"]
    if right(target):
        return target
    print(f"받는 중: {component['url']}", flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    request = urllib.request.Request(component["url"], headers={"User-Agent": "source-archive"})
    with urllib.request.urlopen(request, timeout=60) as response, open(partial, "wb") as out:
        while block := response.read(1 << 20):
            out.write(block)
    if not right(partial):
        partial.unlink()
        raise SystemExit(f"받은 파일의 크기나 해시가 목록과 다릅니다. 쓰지 않고 지웠습니다: {component['file']}")
    partial.replace(target)
    return target


def build(output: Path, cache: Path) -> Path:
    listing = json.loads(LISTING.read_text(encoding="utf-8"))
    version = (ROOT / "VERSION").read_text(encoding="ascii").strip()
    archive = output / listing["archive"]
    if archive.name != f"NoseOut-{version}-corresponding-sources.zip":
        raise SystemExit(f"licenses/corresponding-sources.json의 이름이 VERSION({version})과 다릅니다: {archive.name}")
    if archive.exists():
        raise SystemExit(f"같은 이름의 ZIP이 있습니다. 지우거나 다른 출력 폴더를 지정하세요: {archive}")
    output.mkdir(parents=True, exist_ok=True)
    files = {f"upstream/{item['file']}": fetch(item, cache) for item in listing["components"]}
    with tempfile.TemporaryDirectory(prefix="noseout-sources-") as temporary:
        source = Path(temporary) / "NoseOut"
        subprocess.run([sys.executable, str(ROOT / "scripts" / "export_source.py"), "--output", str(source)], check=True)
        files |= {f"NoseOut/{path.relative_to(source).as_posix()}": path for path in sorted(source.rglob("*")) if path.is_file()}
        snapshot = json.loads((source / "PUBLIC_SOURCE_MANIFEST.json").read_text(encoding="utf-8"))
        manifest = {"version": version, "base_commit": snapshot["base_commit"], "components": listing["components"],
                    "files": {name: digest(path) for name, path in files.items()}}
        partial = archive.with_name(archive.name + ".part")
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, path in files.items():
                zf.write(path, f"{archive.stem}/{name}",
                         zipfile.ZIP_STORED if path.suffix in (".xz", ".gz") else zipfile.ZIP_DEFLATED)
            zf.writestr(f"{archive.stem}/SOURCE_MANIFEST.json", json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
            zf.writestr(f"{archive.stem}/README.md", README.format(version=version))
    partial.replace(archive)
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "installer")
    parser.add_argument("--cache", type=Path, default=ROOT / ".tmp" / "tools" / "sources")
    args = parser.parse_args()
    archive = build(args.output.resolve(), args.cache.resolve())
    print(f"SOURCES_READY: {archive} ({archive.stat().st_size:,}바이트, SHA-256 {digest(archive)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
