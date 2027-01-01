"""공개용 폴더를 설치 파일 하나로 만든다(installer/noseout.iss, Inno Setup).

실행: .venv/Scripts/python scripts/build_installer.py
공개용 폴더(build_exe.py --public-candidate)를 새로 만들고, 버전과 해시를 고정한 Inno Setup을 .tmp에 받아 설치 파일을 만든다.
이미 만든 공개용 폴더가 있으면 --bundle로 준다. 만든 뒤에 파일이 하나라도 섞이거나 바뀌었으면 멈춘다.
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_exe  # noqa: E402

SCRIPT = ROOT / "installer" / "noseout.iss"
# 공식 배포처(jrsoftware.org가 연결하는 GitHub 릴리스)의 파일. 버전을 올릴 때는 크기·해시·licenses/InnoSetup-*을 함께 바꾼다.
INNO_VERSION = "7.1.1"
INNO_URL = "https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe"
INNO_BYTES = 14336568
INNO_SHA256 = "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0"


def sha256(path: Path) -> str:
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def compiler(cache: Path, folder: Path) -> Path:
    """고정한 Inno Setup의 ISCC.exe. cache에 받아 둔 파일의 해시를 확인하고 folder에 새로 푼다(레지스트리·시작 메뉴는 바꾸지 않음)."""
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
    if not (folder / "ISCC.exe").is_file():
        raise SystemExit("Inno Setup을 풀었지만 ISCC.exe가 없습니다.")
    return folder / "ISCC.exe"


def check_bundle(bundle: Path) -> list[str]:
    """build_exe.py --public-candidate가 만든 그대로인 폴더만 받아 그 목록을 돌려준다. 섞이거나 바뀌거나 없어진 파일이 있으면 이름을 알리고 멈춘다."""
    listing = bundle.with_name(f"{bundle.name}.files.txt")
    if not listing.is_file():
        raise SystemExit(f"공개용 폴더의 목록이 없습니다(build_exe.py --public-candidate로 새로 만든 것이 필요함): {listing}")
    made, found = listing.read_text(encoding="utf-8").splitlines(), build_exe.file_list(bundle)
    if made != found:
        names = sorted({line.rsplit("|", 1)[1] for line in set(made[1:]) ^ set(found[1:])})
        raise SystemExit("만든 뒤에 섞이거나 바뀌거나 없어진 파일이 있습니다. 새로 만든 폴더를 쓰세요: "
                         + (", ".join(names) or f"버전이 다름({made[0]})"))
    return found


def downloaded_parts() -> list[str]:
    """앱이 받는 부품 가운데 제거할 때 지울 파일: "크기|SHA-256|경로". 앱과 같은 목록(assets/parts.json)에서 만든다.
    removed_too는 이제 받지 않지만 예전 버전이 받아 두었을 수 있는 파일이다."""
    listed = json.loads((ROOT / "src" / "noseout" / "assets" / "parts.json").read_text(encoding="utf-8"))
    lines = [f"{file['bytes']}|{file['sha256']}|{part['folder']}/{file['file']}"
             for part in listed.values() if isinstance(part, dict) for file in part["files"]] + listed["removed_too"]
    return sorted((line.replace("/", "\\") for line in lines), key=lambda line: line.split("|")[2])


def compile_installer(iscc: Path, bundle: Path, lines: list[str], output: Path, name: str, icon: Path,
                      compression: str = "lzma2/max", **defines: object) -> Path:
    """lines(file_list)에 적힌 것만 담은 설치 파일을 만들어 그 경로를 돌려준다. defines는 테스트가 바꾸는 값이다.

    폴더를 훑어 담지 않는다. 목록의 한 줄마다 [Files]의 한 줄을 적고, 담으면서 읽은 내용의 SHA-256이 목록과 다르면 Inno Setup이 멈춘다.
    그래서 목록을 만든 뒤에 폴더가 바뀌어도 목록에 없는 것은 담기지 않는다."""
    app, version, _ = lines[0].split("|")
    files = [line.split("|") for line in lines[1:]]
    listing, packing = output / f"{name}.list", output / f"{name}.files.iss"
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    removable = output / f"{name}.parts"
    removable.write_text("\n".join(downloaded_parts()) + "\n", encoding="ascii")
    packing.write_text("".join(
        f'Source: "{{#BundleDir}}\\{path}"; DestDir: "{{app}}\\.setup\\new\\{path.rpartition("\\")[0]}"; Hash: "{digest}"; {{#PackFlags}}\n'
        for _, digest, path in files), encoding="utf-8-sig")
    values = {"AppVersion": version, "AppName": app, "BundleDir": bundle, "ListSource": listing, "FilesSource": packing,
              "PartsSource": removable, "PayloadBytes": sum(int(size) for size, _, _ in files),
              "OutputDir": output, "OutputName": name, "IconFile": icon, "Compression": compression, **defines}
    try:
        if subprocess.run([str(iscc), "/Qp", *(f"/D{key}={value}" for key, value in values.items()), str(SCRIPT)]).returncode:
            raise SystemExit("설치 파일을 만들지 못했습니다. 위에 적힌 파일이 목록을 만든 뒤에 바뀌었으면 공개용 폴더를 새로 만드세요.")
    finally:
        listing.unlink()
        removable.unlink()
        packing.unlink()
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
    bundle = args.bundle.resolve() if args.bundle else output / "NoseOut"
    if not args.bundle:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_exe.py"), "--public-candidate", "--output", str(output)],
                       check=True)
    lines = check_bundle(bundle)
    icon = build_exe.make_icon(ROOT / ".tmp" / "installer-icon")
    tools = ROOT / ".tmp" / "tools"
    tools.mkdir(parents=True, exist_ok=True)
    # 방금 끝난 ISCC.exe를 백신이 잠깐 붙들고 있을 수 있다. 못 지운 것은 .tmp에 남는다.
    with tempfile.TemporaryDirectory(dir=tools, ignore_cleanup_errors=True) as folder:
        compile_installer(compiler(tools, Path(folder) / "inno"), bundle, lines, output, target.stem, icon)
    installed = sum(int(line.split("|")[0]) for line in lines[1:])
    print(f"설치 파일: {target}\n받는 크기: {target.stat().st_size:,}바이트\n설치 뒤 크기: {installed:,}바이트\nSHA-256: {sha256(target)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
