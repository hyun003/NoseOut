# NoseOut 공개용 패키지와 배포 조건

이 문서는 `--public-candidate`로 만든 패키지에 적용한다. 그 폴더를 담은 ZIP과 설치 파일(`scripts/build_installer.py`)에 똑같이 적용한다.
설치 파일이 하는 일은 [설치 파일](https://github.com/hyun003/NoseOut/blob/main/docs/installer.md)에 적었다. 기존 개인용 `outputs/NoseOut`의 배포 허가 문서가 아니다.

## 구성과 첫 실행

- HEIC/HEIF 내용 분석은 제외한다. 이름 검색은 가능하다. 다른 지원 형식은 기존대로 처리한다.
- FFmpeg, 받아쓰기 엔진(transcribe.cpp 0.6.0)과 모델(koasr-nano-450m Q8_0)은 동봉하지 않는다. 쓸 사람이 앱의 설정 > 영상·녹음에서
  [받기]를 눌러 각 배포처에서 직접 받는다(선택). 받기 전에 쓰임, 크기, 받는 곳, 라이선스를 보인다. 주소와 해시는
  `src/noseout/assets/parts.json`에 고정했고, 크기와 SHA-256이 모두 맞는 파일만 제자리에 놓는다.
- FFmpeg는 FFmpeg-Builds(예전 이름 BtbN)의 2026-09-30 월말 LGPL 빌드다. **배포처가 월말 빌드를 2년만 보관하므로 2028년 9월쯤
  지워진다.** 그 전에 새 빌드로 바꾼 버전을 내야 한다. 지워진 뒤에는 새로 받는 사람에게 NoseOut을 새 버전으로 바꾸라고 알리고,
  이미 받은 사람은 그대로 쓴다.
- 받은 폴더에 FFmpeg(LGPL v3)와 transcribe.cpp(MIT)의 라이선스 글이 함께 놓인다. 모델의 Apache-2.0은 `licenses/Apache-2.0.txt`에 있다.
- 검색 창의 미리보기 재생에는 Qt가 만든 FFmpeg 9.0.1 DLL(LGPL-2.1 이상)을 쓴다. PySide6-Addons 가운데 QtMultimedia만
  넣고, 다른 Addons 모듈이 섞이면 `scripts/build_exe.py`가 제작을 멈춘다. PyInstaller가 함께 끌어오는 가상 키보드(GPL 전용)와
  Qt Quick은 쓰지 않으므로 뺀다. 위의 FFmpeg 실행 파일을 받지
  않아도 재생은 된다. AV1은 그래픽 카드가 지원할 때만 그림이 나온다(이 FFmpeg에는 AV1 소프트웨어 디코더가 없다).
- Microsoft VC++ 런타임 DLL은 ZIP에도 설치 파일에도 동봉하지 않는다. 설치 파일은 런타임이 없을 때 Microsoft의 공식 주소에서 설치본을 받아
  서명을 확인하고 실행한다. 아래의 1은 그때 끝난다. ZIP의 사용 순서는 **VC++ 설치 → `NoseOut.exe`(또는 `처음 실행.bat`)**이다.
  1. Microsoft의 `Microsoft Visual C++ v14 Redistributable (x64)`(14.44 이상)를 설치한다. 전에 나온 것의 이름은 2015–2022다.
  2. `NoseOut.exe`를 실행한다. EXE는 NumPy를 불러오기 전에(`runtime_setup.py`) System32의 런타임 다섯 개와 버전을 확인하고,
     `runtime-setup.json`에 적힌 NumPy 별칭(`_internal/numpy.libs/msvcp140-*.dll`, 원본은 `msvcp140.dll`만)을 정식
     설치본에서 복사한다. 앱 폴더 밖 경로나 다른 이름은 거부하고, 이미 있는 별칭의 내용이 달라도 덮어쓰지 않는다.
     앱 폴더에 쓸 수 없으면(Program Files 등) `%LOCALAPPDATA%\NoseOut\runtime\`에 복사하고 그 폴더를 DLL 검색 경로에
     추가한다. 런타임이 없거나 오래되면 Microsoft 안내 페이지를 담은 메시지를 보이고 종료하며 이유를
     `startup-error.log`에 남긴다. 시스템 DLL은 수정하지 않는다.
  3. `처음 실행.bat`은 런타임이 없어 `python314.dll`부터 로드되지 않는 경우(앱 코드가 알릴 수 없음)를 위한 안내용이다. EXE가 확인하는 것과 같은 파일 다섯 개가 있는지 보고, 버전은 EXE가 본다.
     하나라도 없으면 안내 페이지를 열고, 있으면 `NoseOut.exe`를 실행한다.
  4. `런타임 준비.ps1`은 같은 규칙(추가로 Authenticode 서명 확인)의 수동 대안으로 남긴다.
  한 번 실행한 로컬 폴더에는 Microsoft DLL이 추가되므로 그 폴더를 다시 공개 배포하지 않는다.
- 설정과 색인은 `%LOCALAPPDATA%\NoseOut`에 저장된다. 이전 이름의 `%LOCALAPPDATA%\DigUpWin`만 있으면 첫 실행 때
  복사·검증해 옮기고 옛 폴더는 남긴다. '저장된 내용 모두 지우기…'에서 골라 지울 수 있다([저장하는 것](storage.md)).
- 서명하지 않은 EXE이므로 Windows SmartScreen 경고가 뜰 수 있다.
- Qt의 선택적 Mesa 소프트웨어 OpenGL DLL은 제외한다. Windows 플랫폼 플러그인과 시스템 그래픽 드라이버를 사용한다.

Microsoft 공식 설치 안내: <https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist>.
배포한 PowerShell 도구는 시스템 전체의 실행 정책이나 PATH를 바꾸지 않는다.

## 적용 라이선스

자체 코드와 원본 DigUp의 MIT 고지는 `LICENSE`, `licenses/DigUp-MIT.txt`에 있다. 이 허가는 모든 동봉 파일을 MIT로 바꾸지 않는다.
개별 원문과 저작권 고지는 `licenses/`, 패키지별 버전은 `licenses/runtime-packages.json`, 출처와 해시는 소스 목록에 보존한다.

- Qt/PySide6/shiboken6: 해당 공개 구성은 LGPLv3 경로로 사용한다. 라이브러리는 동적으로 연결한다.
- FFmpeg 9.0.1 DLL: LGPL-2.1 이상. `_internal/PySide6`의 `avcodec-63.dll`, `avformat-63.dll`, `avutil-61.dll`, `swresample-7.dll`,
  `swscale-10.dll`이다. Qt가 GPL·비공개 옵션 없이, 소스를 고치지 않고 공유 라이브러리로 빌드했다. 고지는 `licenses/FFmpeg-9.0.1`과
  `licenses/Qt-6.12.0/qtmultimedia-everywhere-src-6.12.0/src/3rdparty/ffmpeg`에 있다.
- Python·llama.cpp·Pillow·NumPy·PDFium·WinRT 및 기타 라이브러리: 각각의 동봉 라이선스·고지를 따른다.
- certifi: MPL-2.0. 해당 Python 소스와 인증서 묶음을 대응 소스 ZIP에 함께 제공한다.
- EmbeddingGemma 2: Apache-2.0. 고정 GGUF 리비전의 README·원모델 리비전·파일 해시와 Apache 전문을 보존한다.
  모델 파일은 원 배포처의 양자화/변환본을 수정하지 않고 복사했다. `licenses/EmbeddingGemma-2`를 확인한다.
- CUDA 런타임 13.4.49와 cuBLAS 13.7.0.27: NVIDIA CUDA 13.4.1 공식 재배포 패키지의 DLL과 해시가 일치한다.
  EULA 원문은 `licenses/NVIDIA-CUDA-13.4.1`에 있다. CUDA는 MIT/GPL로 재허가하지 않는다.
- Vulkan 엔진 `vendor/llama/vulkan/ggml-vulkan.dll`: llama.cpp 공식 릴리스 b11461의 `llama-b11461-bin-win-vulkan-x64.zip`에 든 것을 고치지 않고
  복사했다. MIT이며, 함께 컴파일된 Vulkan-Headers와 SPIRV-Headers의 고지는 `licenses/Vulkan-SDK-1.4.357`에 있다. 제작 도구가 해시를 확인한다.
  Vulkan 로더(`vulkan-1.dll`)와 그래픽 드라이버는 넣지 않는다. 그래픽카드의 드라이버가 설치한 것을 쓴다.
- PyInstaller: 부트로더 예외를 포함하는 고지를 보존한다.
- 한글 문서 읽기: 추가 패키지는 없다. 한글과컴퓨터 공개 문서의 조건에 따라 정해진 문구를 설정 창의 '일반' 탭, README, `사용법.txt`,
  소스에 적는다(`licenses/Hancom-HWP/NOTICE.txt`). 이 문구를 지우지 않는다.
- 엑셀과 파워포인트 읽기: 추가 패키지는 없다(표준 라이브러리). openpyxl과 python-pptx는 확인용 자료를 만드는 `scripts/make_office_data.py`에서만 쓰고 묶음에 넣지 않는다.
- Inno Setup 7.1.1: 설치 파일과 제거 프로그램(`uninstall\unins000.exe`)이 이 도구의 실행 파일이다. 고치지 않고 쓰며 고지는
  `licenses/InnoSetup-7.1.1/license.txt`에 있다. ZIP에는 들어 있지 않다.

NVIDIA 구성요소는 NoseOut의 별도 llama.cpp 엔진이 NVIDIA GPU에서 추론하는 용도로 사용한다. NVIDIA 파일의
독립 상품 재배포, 고지 제거, 라이선스에서 금지한 역공학·변형·재허가는 허용되지 않는다(법률상 강행 권리는 별도).
NVIDIA의 보증·후원을 주장하지 않으며 수출 및 사용 제한을 포함한 동봉 EULA가 해당 구성요소에 적용된다.
이 제한은 NoseOut MIT 소스나 Qt 등 오픈소스의 수정·역공학 권리를 제한하는 조항이 아니다.

Gemma is a trademark of Google LLC. NoseOut is not affiliated with or endorsed by Google.
EmbeddingGemma 2 모델 카드는 배포·사용이 [Gemma Prohibited Use Policy](https://ai.google.dev/gemma/prohibited_use_policy)를
따라야 한다고 안내한다. 원문은 `licenses/EmbeddingGemma-2/Google-model-README.md`에 있다.

## Qt 수정·교체와 대응 소스

사용자는 LGPL 라이브러리를 수정·교체하고 수정본을 디버깅하기 위해 필요한 역공학을 할 수 있다.
NoseOut은 Qt 교체를 막는 서명·무결성 검사를 두지 않는다. 앱을 종료하고 `_internal/PySide6`, `_internal/shiboken6`의
해당 DLL/PYD를 호환되는 x64·Qt 6.12 ABI 빌드로 교체할 수 있다. 설치 파일로 설치해도 같은 파일이 설치 폴더(`%LOCALAPPDATA%\Programs\NoseOut`)에
따로 놓이고 관리자 권한 없이 바꿀 수 있다. 덮어 설치하면 새 버전의 파일로 돌아가고 교체본은 이름 뒤에 `.이전`을 붙여 남기므로 다시 바꿔 넣으면 된다. FFmpeg DLL도 같은 이름의 호환 빌드로 교체할 수 있다. 다른 ABI로 변경하면 공개된 앱 소스로 다시 패키징할 수 있다.

실행 파일 ZIP이나 설치 파일과 **같은 공개 배포 위치에서** 같은 버전의 `NoseOut-<버전>-corresponding-sources.zip`도 제공해야 한다
(현재 묶음 이름은 `licenses/corresponding-sources.json`의 `archive`). 설치 파일을 만든 커밋에서 아래 명령으로 만든다. 공식 소스를 받아 크기와
해시를 확인하고 그 커밋의 NoseOut 소스와 묶은 뒤, 만든 ZIP을 다시 읽어 모든 파일이 목록의 해시와 같을 때만 `.tmp/installer`에 둔다. 이미 있는 파일은 바꾸지 않는다. 어디에도 올리지는 않는다.

```powershell
.\.venv\Scripts\python.exe scripts\build_sources.py
```

그 묶음에는 사용한 Qt 6.12.0의 qtbase·qtsvg·qtimageformats·qttranslations·qtmultimedia 및 pyside-setup 공식 소스, FFmpeg 9.0.1
공식 소스와 Qt가 그것을 빌드한 스크립트·옵션(`qt-ffmpeg-build`), certifi 소스·인증서,
NoseOut 소스·빌드 도구·고정 의존성 목록과 파일별 해시가 들어간다. Qt 소스는 수정하지 않았다.
Qt 공식 소스의 Windows 빌드 안내와 pyside-setup의 빌드 안내에 따라 MSVC 2022·CMake/Ninja로 호환 라이브러리를 만들 수 있다.
Qt와 바인딩 소스의 내부 빌드 도구 및 제3자 원문은 원 소스 묶음에 보존되어 있다.

실행 파일 ZIP이나 설치 파일만 올리고 대응 소스를 생략하거나 최신 홈페이지 링크로 대체하지 않는다. 릴리스를 다시 묶거나
구성요소 버전을 바꾸면 대응 소스·해시·고지를 함께 갱신한다. 개인 데이터·환경·기존 Git 백업은 배포하지 않는다.

## 배포 확인

공개용 폴더에는 `LICENSE`, `THIRD_PARTY_NOTICES.md`, `licenses`, `배포조건.md`, `runtime-setup.json`, `처음 실행.bat`,
준비 도구와 파일 목록이 있어야 한다.
HEIC/GPL 코덱·FFmpeg 실행 파일(`ffmpeg.exe`, `ffprobe.exe`)·받아쓰기 엔진과 모델(`vendor/transcribe`, `koasr-*.gguf`)·독립 Microsoft 런타임 DLL(`msvcp140*`·`vcruntime140*`·`concrt140*`·`vcomp140*`, 자동 준비로
생긴 별칭 포함)이 들어 있으면 이 공개 구성과 다른 패키지다.
`NoseOut.exe`를 한 번이라도 실행했거나 다운로드 도구로 파일을 추가한 폴더를 공개 ZIP이나 설치 파일 제작에 다시 사용하지 않는다. 만들 때 폴더 옆에 남는 `NoseOut.files.txt`와 다르면 `scripts/build_installer.py`가 거부한다.
`licenses/Qt-6.12.0`은 `scripts/collect_qt_notices.py`로 공식 소스 묶음에서 고지 원문만 꺼낸 것이다(예제·도구·설정 제외).

공개 전에 정할 것: FFmpeg의 LGPL 허가는 H.264, HEVC, AAC 같은 형식의 특허 사용권을 포함하지 않는다. 배포 지역과 방식에 맞는지
확인한 뒤 공개한다.

이 문서는 확인한 배포 구성의 라이선스 이행 자료이며 모든 국가의 상표·코덱 특허 또는 모델의 전체 권리에 대한 보증은 아니다.
실행 파일과 대응 소스를 실제로 공개하는 행위는 이번 준비 작업에 포함되지 않는다.
