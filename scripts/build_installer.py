"""공개용 폴더를 설치 파일 하나로 만든다(installer/noseout.iss, Inno Setup).

실행: .venv/Scripts/python scripts/build_installer.py
공개용 폴더(build_exe.py --public-candidate)를 새로 만들고, 버전과 해시를 고정한 Inno Setup을 .tmp에 받아 설치 파일을 만든다.
이미 만든 공개용 폴더가 있으면 --bundle로 준다. 한 번도 실행하지 않은 폴더여야 한다.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_exe  # noqa: E402

SCRIPT = ROOT / "installer" / "noseout.iss"
LIST = "installed-files.txt"
# 공식 배포처(jrsoftware.org가 연결하는 GitHub 릴리스)의 파일. 버전을 올릴 때는 크기·해시·licenses/InnoSetup-*을 함께 바꾼다.
INNO_VERSION = "7.1.1"
INNO_URL = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
INNO_BYTES = 14336568
INNO_SHA256 = "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0"
# 공개용 폴더의 맨 위에 있어야 하는 폴더. 이 밖의 폴더가 있으면 실행했거나 다른 것이 섞인 폴더다.
FOLDERS = {"_internal", "licenses", "models", "vendor"}
MODELS = {"embeddinggemma-2-Q8_0.gguf", "mmproj-embeddinggemma-2-Q8_0.gguf"}


def sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compiler(cache: Path) -> Path:
    """고정한 Inno Setup의 ISCC.exe. 없으면 받아 해시를 확인하고 cache 안에만 푼다(레지스트리·시작 메뉴는 바꾸지 않음)."""
    folder = cache / f"innosetup-{INNO_VERSION}"
    iscc = folder / "ISCC.exe"
    if iscc.is_file():
        return iscc
    cache.mkdir(parents=True, exist_ok=True)
    setup = cache / INNO_URL.rsplit("/", 1)[1]
    if not setup.is_file() or setup.stat().st_size != INNO_BYTES or sha256(setup) != INNO_SHA256:
        print(f"Inno Setup {INNO_VERSION} 받는 중: {INNO_URL}")
        partial = setup.with_suffix(".part")
        with urllib.request.urlopen(INNO_URL, timeout=60) as response, open(partial, "wb") as out:
            while block := response.read(1 << 20):
                out.write(block)
        if partial.stat().st_size != INNO_BYTES or sha256(partial) != INNO_SHA256:
            partial.unlink()
            raise SystemExit("받은 Inno Setup의 크기나 해시가 다릅니다. 실행하지 않고 지웠습니다.")
        partial.replace(setup)
    subprocess.run([str(setup), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/PORTABLE=1",
                    f"/DIR={folder}"], check=True)
    if not iscc.is_file():
        raise SystemExit("Inno Setup을 풀었지만 ISCC.exe가 없습니다.")
    return iscc


def check_bundle(bundle: Path) -> None:
    """설치 파일에 넣어도 되는 공개용 폴더인가. 개인용이거나, 실행했거나, 부품을 더 받은 폴더는 거부한다."""
    if not (bundle / "NoseOut.exe").is_file() or not (bundle / "runtime-setup.json").is_file():
        raise SystemExit(f"공개용 폴더가 아닙니다(build_exe.py --public-candidate로 만든 것이 필요함): {bundle}")
    problems = [p.name for p in bundle.iterdir() if p.is_dir() and p.name not in FOLDERS]
    problems += [f"vendor/{p.name}" for p in (bundle / "vendor").iterdir() if p.name != "llama"]
    problems += [f"models/{p.name}" for p in (bundle / "models").iterdir() if p.name not in MODELS]
    for path in bundle.rglob("*"):
        name = path.name.lower()
        if (name.startswith(("msvcp140", "vcruntime140", "concrt140", "vcomp140")) and name.endswith(".dll")
                or "pillow_heif" in name or name.startswith(("libheif", "libx265", "libde265"))):
            problems.append(path.relative_to(bundle).as_posix())
    if problems:
        raise SystemExit(f"설치 파일에 넣지 않는 것이 있습니다. 새로 만든 폴더를 쓰세요: {', '.join(sorted(problems))}")


def write_list(bundle: Path, target: Path, version: str, name: str = "NoseOut") -> int:
    """설치할 파일의 목록(크기와 경로). 설치·업데이트·제거가 이 목록만 보고 파일을 옮기고 지운다. 전체 크기를 돌려준다."""
    total, lines = 0, [f"{name}|{version}"]
    for path in sorted(p for p in bundle.rglob("*") if p.is_file()):
        relative = str(path.relative_to(bundle)).replace("/", "\\")
        size = path.stat().st_size
        if relative.lower() == LIST or "|" in relative:
            raise SystemExit(f"목록에 적을 수 없는 이름입니다: {relative}")
        lines.append(f"{size}|{relative}")
        total += size
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return total


def compile_installer(iscc: Path, bundle: Path, output: Path, name: str, icon: Path, version: str,
                      compression: str = "lzma2/max", app: str = "NoseOut", **defines: object) -> Path:
    """설치 파일을 만들어 그 경로를 돌려준다. app과 defines는 테스트가 실제 설치와 겹치지 않는 이름을 주려고 쓴다."""
    listing = output / f"{name}.files.txt"
    total = write_list(bundle, listing, version, app)
    values = {"AppVersion": version, "AppName": app, "BundleDir": bundle, "ListSource": listing, "PayloadBytes": total,
              "OutputDir": output, "OutputName": name, "IconFile": icon, "Compression": compression, **defines}
    try:
        subprocess.run([str(iscc), "/Qp", *(f"/D{key}={value}" for key, value in values.items()), str(SCRIPT)], check=True)
    finally:
        listing.unlink()
    return output / f"{name}.exe"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--bundle", type=Path, help="이미 만든 공개용 NoseOut 폴더(없으면 새로 만든다)")
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "installer")
    args = parser.parse_args()
    output = args.output.resolve()
    target = output / f"NoseOut-{build_exe.VERSION}-setup.exe"
    if target.exists():
        raise SystemExit(f"이미 있습니다. 옮기거나 지운 뒤 다시 실행하세요: {target}")
    output.mkdir(parents=True, exist_ok=True)
    iscc = compiler(ROOT / ".tmp" / "tools")
    bundle = args.bundle.resolve() if args.bundle else output / "NoseOut"
    if not args.bundle:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_exe.py"), "--public-candidate", "--output", str(output)],
                       check=True)
    check_bundle(bundle)
    icon = build_exe.make_icon(ROOT / ".tmp" / "installer-icon")
    compile_installer(iscc, bundle, output, target.stem, icon, build_exe.VERSION)
    installed = sum(p.stat().st_size for p in bundle.rglob("*") if p.is_file())
    print(f"설치 파일: {target}\n받는 크기: {target.stat().st_size:,}바이트\n설치 뒤 크기: {installed:,}바이트\nSHA-256: {sha256(target)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
