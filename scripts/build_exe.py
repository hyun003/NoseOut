"""현재 PC용 폴더형 EXE 제작. 모델·엔진을 옆에 두고 사용자 설정은 복사하지 않는다.

실행: .venv/Scripts/python scripts/build_exe.py --output <결과 폴더>
PyInstaller는 .venv에 별도로 설치한다. --public-candidate는 HEIC 코덱을 제외하고 고지를 동봉한다.
후보 제작은 배포 조건 검증 완료를 뜻하지 않는다.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# 버전 번호는 이 파일에만 적는다. EXE의 버전 정보와 설치 파일(build_installer.py)이 함께 읽는다.
VERSION = (ROOT / "VERSION").read_text(encoding="ascii").strip()
# PySide6-Addons에서 쓰는 것은 재생(QtMultimedia)뿐이다. PyInstaller가 넣은 파일을 이 목록과 맞춰 본다.
MULTIMEDIA = {"QtMultimedia.pyd", "Qt6Multimedia.dll", "avcodec-63.dll", "avformat-63.dll", "avutil-61.dll",
              "swresample-7.dll", "swscale-10.dll", "ffmpegmediaplugin.dll"}
# 재생 플러그인은 FFmpeg 하나만 쓴다. Windows 플러그인은 Qt 6.10부터 폐기 예정이고, 나머지는 QML용이다.
# QtMultimediaWidgets는 PyInstaller가 늘 함께 넣는다. 가상 키보드는 GPL 전용이고, Addons를 설치하면 그 플러그인을 따라 Qt Quick까지 들어온다.
UNUSED_QT = ("windowsmediaplugin.dll", "Qt6MultimediaQuick.dll", "QtMultimediaWidgets.pyd", "Qt6MultimediaWidgets.dll",
             "qtvirtualkeyboardplugin.dll", "Qt6VirtualKeyboard.dll", "Qt6Quick.dll", "Qt6Qml.dll", "Qt6QmlMeta.dll",
             "Qt6QmlModels.dll", "Qt6QmlWorkerScript.dll", "Qt6OpenGL.dll")

# llama.cpp 공식 릴리스의 Vulkan 묶음에서 쓰는 것은 이 파일 하나다. 나머지는 CUDA 묶음과 바이트까지 같다. 엔진 판을 올릴 때 함께 바꾼다.
VULKAN_ZIP = "llama-b11461-bin-win-vulkan-x64.zip"
VULKAN_SHA256 = "905256b09c55a0d9df17ea74fb296b8da80bbde23a217efdfd5f0b1bc6695b8f"


def keep_only_multimedia(bundle: Path) -> None:
    """쓰지 않는 Qt 파일을 빼고, 재생에 필요한 파일이 다 있는지와 다른 Addons 모듈이 섞이지 않았는지 확인한다."""
    folder = bundle / "_internal" / "PySide6"
    for name in UNUSED_QT:
        for path in folder.rglob(name):
            path.unlink()
    from importlib.metadata import files

    addons = {Path(str(f)).name for f in files("PySide6_Addons") or ()} - {Path(str(f)).name for f in files("PySide6_Essentials") or ()}
    found = {p.name for p in folder.rglob("*") if p.is_file() and p.suffix in (".dll", ".pyd", ".exe")}
    if missing := MULTIMEDIA - found:
        raise SystemExit(f"재생에 필요한 파일이 빠졌습니다: {', '.join(sorted(missing))}")
    if extra := (found & addons) - MULTIMEDIA:
        raise SystemExit(f"쓰지 않는 PySide6-Addons 모듈이 들어갔습니다: {', '.join(sorted(extra))}")


def copy_speech_parts(bundle: Path, public: bool) -> None:
    """받아쓰기 엔진과 모델: 공개용에는 넣지 않는다(앱의 설정에서 받는다). 개인용에는 받아 둔 것이 있으면 FFmpeg처럼 함께 복사한다."""
    parts = json.loads((ROOT / "src" / "noseout" / "assets" / "parts.json").read_text(encoding="utf-8"))
    folder = ROOT / parts["engine"]["folder"]
    model = ROOT / parts["model"]["folder"] / parts["model"]["files"][0]["file"]
    if public or not folder.is_dir() or not model.is_file():
        return
    shutil.copytree(folder, bundle / "vendor" / "transcribe" / folder.name)
    shutil.copy2(model, bundle / "models" / model.name)


def copy_vulkan(bundle: Path) -> None:
    """NVIDIA가 아닌 그래픽카드에 쓰는 엔진 파일. 공식 릴리스의 그 파일이 맞는지 확인하고 복사한다. CUDA 엔진 옆이 아니라 하위 폴더에 두므로 필요할
    때만 불러온다(engine.VULKAN_DLL)."""
    path = ROOT / "vendor" / "llama" / "vulkan" / "ggml-vulkan.dll"
    if not path.is_file():
        raise SystemExit(f"{VULKAN_ZIP}에 든 ggml-vulkan.dll을 {path}에 두세요(docs/model-validation.md 5절).")
    with open(path, "rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != VULKAN_SHA256:
            raise SystemExit(f"{VULKAN_ZIP}의 파일이 아닙니다(해시가 다름): {path}")
    target = bundle / path.relative_to(ROOT)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target)


def version_resource(version: str) -> str:
    """탐색기의 속성과 작업 관리자에 보이는 이름과 버전. PyInstaller의 --version-file 형식이다."""
    numbers = tuple(int(part) for part in version.split("."))
    numbers += (0,) * (4 - len(numbers))
    text = {"CompanyName": "hyun003", "FileDescription": "NoseOut", "FileVersion": version, "InternalName": "NoseOut",
            "OriginalFilename": "NoseOut.exe", "ProductName": "NoseOut", "ProductVersion": version}
    strings = ", ".join(f"StringStruct({key!r}, {value!r})" for key, value in text.items())
    return (f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}),\n"
            f"  kids=[StringFileInfo([StringTable('041204B0', [{strings}])]),\n"
            f"        VarFileInfo([VarStruct('Translation', [0x0412, 1200])])])\n")


def files_in(folder: str | Path) -> Iterator[Path]:
    """폴더 안의 모든 파일. 다른 곳을 가리키는 것(심볼릭 링크, junction)을 만나면 따라가지도 건너뛰지도 않고 이름을 알리고 멈춘다."""
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.is_symlink() or entry.is_junction():
                raise SystemExit(f"공개용 폴더 안에 다른 곳을 가리키는 연결이 있습니다. 새로 만든 폴더를 쓰세요: {entry.path}")
            if entry.is_dir():
                yield from files_in(entry.path)
            else:
                yield Path(entry.path)


def file_list(bundle: Path, version: str = VERSION, name: str = "NoseOut") -> list[str]:
    """폴더에 든 파일의 목록. 첫 줄은 "이름|버전|나머지 줄의 SHA-256", 나머지는 "크기|SHA-256|경로"다.

    설치 파일에 무엇을 담을지(build_installer.py), 설치한 PC에서 무엇이 우리 파일인지(installer/noseout.iss)를 모두 이 목록으로 정한다.
    """
    lines = []
    for path in sorted(files_in(bundle)):
        with open(path, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        relative = str(path.relative_to(bundle)).replace("/", "\\")
        lines.append(f"{path.stat().st_size}|{digest}|{relative}")
    body = "".join(f"{line}\n" for line in lines)
    return [f"{name}|{version}|{hashlib.sha256(body.encode('utf-16-le')).hexdigest()}", *lines]


def make_icon(folder: Path) -> Path:
    """창·트레이와 같은 SVG를 여러 크기의 ICO로 그린다. EXE와 설치 파일이 함께 쓴다."""
    from PIL import Image
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    folder.mkdir(parents=True, exist_ok=True)
    icon = QImage(256, 256, QImage.Format.Format_ARGB32)
    icon.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon)
    QSvgRenderer(str(ROOT / "src" / "noseout" / "assets" / "noseout.svg")).render(painter)
    painter.end()
    png_path = folder / "noseout.png"
    icon.save(str(png_path))
    icon_path = folder / "noseout.ico"
    with Image.open(png_path) as source:
        source.save(icon_path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return icon_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "exe-dist")
    parser.add_argument("--public-candidate", action="store_true",
                        help="HEIC를 제외하고 라이선스 고지를 동봉한 공개 후보를 별도 제작")
    args = parser.parse_args()
    if importlib.util.find_spec("PyInstaller") is None:
        raise SystemExit("PyInstaller를 프로젝트 .venv에 먼저 설치하세요.")
    output = args.output.resolve()
    # PyInstaller는 기존 onedir를 먼저 지우므로 실행 중이거나 보관 중인 패키지를 덮어쓰지 않는다.
    if (output / "NoseOut").exists():
        raise SystemExit("이미 NoseOut 폴더가 있는 출력 경로입니다. 비어 있는 새 경로를 지정하세요.")
    output.mkdir(parents=True, exist_ok=True)
    profile = "public" if args.public_candidate else "native"
    work = ROOT / ".tmp" / f"exe-build-{profile}"
    specs = ROOT / ".tmp" / f"exe-spec-{profile}"
    specs.mkdir(parents=True, exist_ok=True)
    assets = ROOT / "src" / "noseout" / "assets"
    icon_path = make_icon(specs)
    version_path = specs / "version.txt"
    version_path.write_text(version_resource(VERSION), encoding="utf-8")
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed",
               "--noupx", "--name", "NoseOut", "--icon", str(icon_path), "--version-file", str(version_path),
               "--paths", str(ROOT / "src"), "--add-data", f"{assets};noseout/assets", "--distpath", str(output),
               "--workpath", str(work), "--specpath", str(specs),
               "--collect-all", "winrt", "--collect-all", "pypdfium2",
               "--exclude-module", "pytest", "--exclude-module", "PySide6.QtQml",
               "--exclude-module", "PySide6.QtQuick", str(ROOT / "scripts" / "run_app.py")]
    if args.public_candidate:
        # 선택 import는 ImportError를 처리한다. GPL 코덱이 달린 wheel을 수집하지 않는다.
        command[3:3] = ["--exclude-module", "pillow_heif", "--exclude-module", "_pillow_heif"]
    else:
        command[3:3] = ["--collect-all", "pillow_heif"]
    # 제작 도구를 띄운 앱의 PATH에 Poppler 등 다른 ICU DLL이 있어도 섞이지 않게 한다.
    # Windows 11의 Qt는 System32/icuuc.dll을 사용한다.
    build_env = os.environ.copy()
    build_env["PATH"] = os.pathsep.join([
        str(Path(sys.executable).parent),
        str(Path(os.environ["SystemRoot"]) / "System32"),
        os.environ["SystemRoot"],
        str(ROOT / ".venv" / "Lib" / "site-packages" / "PySide6"),
        str(ROOT / ".venv" / "Lib" / "site-packages" / "shiboken6"),
    ])
    subprocess.run(command, cwd=ROOT, check=True, env=build_env)
    bundle = output / "NoseOut"
    keep_only_multimedia(bundle)
    # onedir의 _internal/noseout/engine.py 기준 ROOT는 EXE가 놓인 폴더다.
    models = bundle / "models"
    models.mkdir(exist_ok=True)
    for name in ("embeddinggemma-2-Q8_0.gguf", "mmproj-embeddinggemma-2-Q8_0.gguf"):
        shutil.copy2(ROOT / "models" / name, models / name)
    llama = bundle / "vendor" / "llama"
    llama.mkdir(parents=True, exist_ok=True)
    for path in (ROOT / "vendor" / "llama").iterdir():
        if path.is_file() and (path.suffix == ".dll" or path.name == "llama-server.exe"
                               or path.name.startswith("LICENSE")):
            shutil.copy2(path, llama / path.name)
    copy_vulkan(bundle)
    for source_bin in (() if args.public_candidate else (ROOT / "vendor" / "ffmpeg").glob("*/bin")):
        target = bundle / "vendor" / "ffmpeg" / source_bin.parent.name
        (target / "bin").mkdir(parents=True, exist_ok=True)
        for name in ("ffmpeg.exe", "ffprobe.exe"):
            shutil.copy2(source_bin / name, target / "bin" / name)
        for path in source_bin.parent.glob("LICENSE*"):
            shutil.copy2(path, target / path.name)
        break
    copy_speech_parts(bundle, args.public_candidate)
    # 소스 저장소의 고지도 실제 배포 폴더로 복사해야 수신자에게 전달된다.
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(ROOT / name, bundle / name)
    shutil.copytree(ROOT / "licenses", bundle / "licenses")
    if args.public_candidate:
        # Qt가 선택적으로 쓰는 별도 Mesa DLL은 이 후보에서 배포하지 않는다.
        # Windows 플랫폼 플러그인과 시스템 그래픽 드라이버를 사용한다.
        software_gl = bundle / "_internal" / "PySide6" / "opengl32sw.dll"
        software_gl.unlink(missing_ok=True)
        aliases = []
        for path in bundle.rglob("*.dll"):
            lower = path.name.lower()
            if lower.startswith(("msvcp140", "vcruntime140", "concrt140", "vcomp140")):
                if lower.startswith("msvcp140-"):
                    aliases.append({"system_name": "msvcp140.dll",
                                    "relative_path": path.relative_to(bundle).as_posix()})
                # 재배포 사용권을 전제하지 않고 사용자가 설치한 Microsoft 런타임을 사용한다.
                path.unlink()
        (bundle / "runtime-setup.json").write_text(json.dumps(
            {"requires": "Microsoft Visual C++ 2015-2022 x64 (14.44 or newer)",
             "local_aliases": aliases}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        forbidden = ("libx265", "libheif", "libde265", "_pillow_heif", "pillow_heif")
        if any(any(part in path.name.lower() for part in forbidden) for path in bundle.rglob("*")):
            raise SystemExit("공개 후보에 제외한 HEIC 구성요소가 남아 있습니다.")
        shutil.copy2(ROOT / "docs" / "binary-distribution.md", bundle / "배포조건.md")
        # 수동 대안. NoseOut.exe가 시작할 때 같은 규칙으로 별칭을 자동 준비한다(runtime_setup.py).
        shutil.copy2(ROOT / "scripts" / "prepare_runtime.ps1", bundle / "런타임 준비.ps1")
        # 런타임이 아예 없으면 python314.dll부터 로드되지 않아 앱이 안내할 수 없으므로 bat로 안내한다.
        # cmd는 BOM을 명령으로 읽고 LF만 있는 줄에서 레이블을 놓치므로 BOM 없는 UTF-8·CRLF를 보장한다.
        first_run = (ROOT / "scripts" / "first_run.bat").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        if first_run.startswith(b"\xef\xbb\xbf") or b"chcp 65001" not in first_run:
            raise SystemExit("처음 실행.bat은 BOM 없는 UTF-8이고 chcp 65001을 써야 합니다.")
        first_run.decode("utf-8")
        (bundle / "처음 실행.bat").write_bytes(first_run)
    (bundle / "사용법.txt").write_text(
        ("NoseOut.exe를 더블클릭하면 실행됩니다.\n" if not args.public_candidate else
         "설치 파일로 설치했으면 1과 2는 끝났습니다. 시작 메뉴에서 NoseOut을 여세요.\n"
         "1. Microsoft Visual C++ 2015-2022 x64 런타임(14.44 이상)을 공식 페이지에서 설치하세요.\n"
         "   https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist\n"
         "2. NoseOut.exe(또는 처음 실행.bat)를 실행하세요. 필요한 앱 내부 준비는 자동으로 합니다.\n"
         "   런타임이 없으면 처음 실행.bat이 안내 페이지를 엽니다.\n"
         "   자동 준비가 안 될 때만 수동 대안으로 런타임 준비.ps1을 쓸 수 있습니다\n"
         "   (powershell -ExecutionPolicy Bypass -File \".\\런타임 준비.ps1\").\n")
        + "EXE만 옮기지 말고 _internal, models, vendor를 포함한 폴더 전체를 유지하세요.\n"
        "설정·색인은 %LOCALAPPDATA%\\NoseOut에 저장됩니다(예전 DigUpWin 폴더가 있으면 첫 실행 때 복사하고 원본은 남깁니다).\n"
        "검색: Ctrl+Shift+Space / 숨기기: Esc / 종료: 트레이 메뉴의 종료\n"
        "한글 문서(HWP, HWPX): 본 제품은 한글과컴퓨터의 ᄒᆞᆫ글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.\n"
        + ("내용 분석은 그래픽카드가 있으면 빠릅니다. 무엇으로 읽을지는 앱이 재어 보고 정하며, 설정 > 색인 현황에 보입니다.\n"
           "   NVIDIA: GeForce RTX 20·GTX 16 시리즈 이상과 드라이버 R580 이상(권장 R615 이상).\n"
           "   AMD·Intel과 그보다 오래된 NVIDIA: Vulkan 1.2 이상을 지원하는 드라이버. 이 카드들에서 직접 확인하지는 못했습니다.\n"
           "   쓸 수 있는 그래픽카드가 없으면 CPU로 동작하지만 문서·사진·영상 분석이 매우 느립니다. 이름 검색은 그래픽카드와 무관합니다.\n"
           "   NVIDIA 드라이버가 없는 환경(Windows 샌드박스)에서 CPU로 동작을 확인했습니다.\n"
           "   측정은 고성능 데스크톱 CPU 기준이며 노트북에서는 더 느릴 수 있습니다.\n"
           "HEIC/HEIF 사진의 내용 분석은 지원하지 않습니다. 이름 검색은 가능합니다.\n"
           "영상·녹음 분석과 말한 내용 찾기(선택): 설정 > 영상·녹음에서 [받기]를 누르세요.\n"
           "서명하지 않은 EXE라 Windows SmartScreen 경고가 뜰 수 있습니다.\n"
           "배포조건.md와 licenses의 고지 및 별도 대응 소스 묶음을 함께 확인하세요.\n"
           "배포 조건은 배포조건.md를 참고하세요.\n"
           if args.public_candidate else
           "이 패키지는 현재 PC 개인용이며, 공개 배포 라이선스 검토를 완료한 설치 파일이 아닙니다.\n"),
        encoding="utf-8")
    if args.public_candidate:
        # build_installer.py가 그 뒤에 섞이거나 바뀐 파일이 없는지 이 목록과 맞춰 본다.
        (output / "NoseOut.files.txt").write_text("\n".join(file_list(bundle)) + "\n", encoding="utf-8")
    label = "Public candidate created" if args.public_candidate else "EXE ready"
    print(f"{label}: {bundle / 'NoseOut.exe'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
