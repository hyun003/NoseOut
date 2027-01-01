# 제3자 소프트웨어와 자료 출처

NoseOut 자체 코드의 MIT 허가는 외부 라이브러리·모델·코덱의 라이선스를 대체하지 않습니다.
이 소스 묶음에는 Python 환경, 모델, 엔진, 코덱 DLL과 EXE가 포함되지 않습니다.
외부 구성요소를 내려받아 결합하거나 실행 파일로 배포할 때는 각각의 조건을 따로 충족해야 합니다.

## 원본 DigUp

- 프로젝트: [ARahim3/DigUp](https://github.com/ARahim3/DigUp)
- 참조 리비전: `f9b8106ffb8308b4f48b76149d270f7c2e6b4918`
- Copyright (c) 2026 Abdur Rahim
- 허가: MIT. 원문은 [licenses/DigUp-MIT.txt](licenses/DigUp-MIT.txt)에 수정 없이 보존합니다.
- NoseOut은 비공식 Windows 재구현입니다. 원작자의 공식 제품이나 보증을 뜻하지 않습니다.
- `src/noseout/`의 여러 모듈은 원본 엔진 입력, 이미지 크기, 추출, 저장, 검색 점수, 제외 규칙,
  코드 검색 동작을 이식·참조했습니다. 각 파일의 출처 주석과 `docs/architecture.md`를 함께 봅니다.
- `tests/reference/photo.jpg`, `screen.png`, `speech.wav`, `vectors.json`은 위 리비전의 합성 기준 자료입니다.
  이미지·음성 기준 자료도 원본 MIT 고지의 대상입니다.
- 자체 Windows GUI·OCR·감시·독립 이름 검색 및 NoseOut 아이콘 등의 변경을 포함합니다.

## 직접 의존성과 외부 실행 도구

아래는 현재 설치 버전의 메타데이터와 공식 안내를 확인한 요약이며, 모든 전이 의존성의 전문을 대체하지 않습니다.

| 구성요소 | 라이선스 또는 조건 | 출처 |
|---|---|---|
| NumPy | BSD-3-Clause 및 동봉 구성별 MIT/0BSD/Zlib/CC0 등 | https://github.com/numpy/numpy |
| Pillow | MIT-CMU 및 동봉 라이브러리별 조건 | https://github.com/python-pillow/Pillow |
| requests, huggingface-hub | Apache-2.0 | https://github.com/psf/requests / https://github.com/huggingface/huggingface_hub |
| pytest, python-docx, WinRT Python | MIT 계열, 실제 구성별 고지 확인 | https://github.com/pytest-dev/pytest / https://github.com/python-openxml/python-docx / https://github.com/pywinrt/pywinrt |
| pypdfium2 | BSD-3-Clause / Apache-2.0 및 PDFium 등 의존성별 조건 | https://github.com/pypdfium2-team/pypdfium2 |
| PySide6-Essentials, PySide6-Addons(QtMultimedia만 사용), shiboken6 | LGPL-3.0 / GPL 선택 조건, Qt 모듈별 라이선스 | https://www.qt.io/development/open-source-lgpl-obligations |
| pillow-heif 1.8.1 | Python 소스 BSD-3-Clause. 설치 wheel의 `LICENSES_bundled.txt`는 GPLv2를 명시 | https://github.com/bigcat88/pillow_heif/blob/v1.8.1/LICENSES_bundled.txt |
| libheif, libde265, x265 | 설치 wheel 고지 기준 LGPLv3, LGPLv3, GPLv2 | 위 pillow-heif 동봉 고지 |
| llama.cpp | MIT | https://github.com/ggml-org/llama.cpp |
| EmbeddingGemma 2 | Apache-2.0. 사용한 모델·GGUF 리비전의 LICENSE/NOTICE 확인 | https://ai.google.dev/gemma/docs/embeddinggemma/model_card_2 / https://huggingface.co/ggml-org/embeddinggemma-2-GGUF |
| FFmpeg 실행 파일 (분석용, 별도로 받음) | 사용 빌드 기준 LGPLv3. 빌드 옵션·별도 코덱·소스 제공 조건 확인 | https://www.ffmpeg.org/legal.html |
| FFmpeg 9.0.1 DLL (미리보기 재생용, PySide6-Addons에 포함) | LGPL-2.1 이상. Qt가 GPL·비공개 옵션과 패치 없이 빌드 | https://doc.qt.io/qt-6/qtmultimedia-attribution-ffmpeg.html |
| transcribe.cpp 0.6.0 (받아쓰기 엔진, 별도로 받음) | MIT. 함께 든 ggml·miniz·Silero VAD도 MIT | https://github.com/handy-computer/transcribe.cpp |
| koasr-nano-450m v5.1.3 Q8_0 (받아쓰기 모델, 별도로 받음) | Apache-2.0 | https://huggingface.co/minpeter/koasr-nano-450m-gguf |
| `ggml-vulkan.dll` (llama.cpp의 Vulkan 엔진) | llama.cpp는 MIT. 함께 컴파일된 Vulkan-Headers(Apache-2.0 또는 MIT)와 SPIRV-Headers(MIT)의 고지는 `licenses/Vulkan-SDK-1.4.357` | https://github.com/ggml-org/llama.cpp/releases/tag/b11461 |
| NVIDIA CUDA DLL | 해당 CUDA 버전의 재배포 목록과 라이선스 | https://docs.nvidia.com/cuda/eula/index.html |
| PyInstaller | GPL 및 부트로더 예외. PyInstaller 사용만으로 앱 전체가 GPL이 되는 것은 아님 | https://pyinstaller.org/en/stable/license.html |
| Inno Setup 7.1.1 (설치 파일과 제거 프로그램) | Inno Setup License. 상업용을 포함해 쓰고 다시 배포할 수 있으며 저작권 고지를 지우지 않아야 함. 원문은 `licenses/InnoSetup-7.1.1` | https://jrsoftware.org/files/is/license.txt |
| Microsoft Visual C++ 런타임 (동봉하지 않음) | 설치 파일이 필요할 때 Microsoft에서 받아 실행. 사용 조건은 그 설치본의 약관 | https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist |

## 미리보기 재생 (QtMultimedia와 FFmpeg)

검색 창의 미리보기는 PySide6-Addons의 QtMultimedia로 영상과 녹음을 재생합니다. 이 패키지에는 Qt가 만든 FFmpeg 9.0.1의
공유 DLL(`avcodec-63`, `avformat-63`, `avutil-61`, `swresample-7`, `swscale-10`)이 들어 있습니다.
DLL에 적힌 라이선스는 "LGPL version 2.1 or later"이고 빌드 옵션에 `--enable-gpl`, `--enable-nonfree`와 외부 코덱 라이브러리가 없습니다.
분석에 쓰는 `ffmpeg.exe`, `ffprobe.exe`와는 다른 파일이며, 그 둘은 여전히 공개용 구성에 넣지 않습니다.
고지 원문은 `licenses/FFmpeg-9.0.1`과 `licenses/Qt-6.12.0/qtmultimedia-everywhere-src-6.12.0`에 있습니다.

FFmpeg의 저작권 허가는 H.264, HEVC, AAC 같은 형식의 특허 사용권을 주지 않습니다. 실행 파일을 공개하거나 판매하기 전에
배포 지역과 방식에 맞는지 따로 확인해야 합니다.

## 말한 내용 받아쓰기 (transcribe.cpp와 koasr-nano)

엔진과 모델은 이 저장소와 공개용 패키지에 없습니다. 쓸 사람이 앱의 설정 > 영상·녹음에서 [받기]를 눌러 각 배포처에서 직접
받습니다. 주소, 해시, 라이선스는 `src/noseout/assets/parts.json`에 있고, 받은 엔진 폴더의 `licenses`에 고지 원문이 함께 풀립니다. 모델 배포 페이지는 가중치를 Apache-2.0으로 표시하고 학습 자료의 출처를 따로 적어 두었습니다.
그 자료들의 원래 조건을 하나하나 확인하지는 않았습니다.

## 한글 문서 (HWP, HWPX)

본 제품은 한글과컴퓨터의 ᄒᆞᆫ글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.

읽는 코드(`src/noseout/hangul.py`)는 공개 문서를 보고 새로 썼고 Python 표준 라이브러리만 씁니다. 공개 문서의 원문이나 다른 프로젝트의
코드는 넣지 않았습니다. 참고한 문서와 고지 조건은 `licenses/Hancom-HWP/NOTICE.txt`에 있습니다.

## 상표와 모델 사용 정책

Gemma is a trademark of Google LLC. NoseOut is not affiliated with or endorsed by Google.
(Gemma는 Google LLC의 상표입니다. NoseOut은 Google과 제휴하지 않았으며 Google의 보증을 받지 않았습니다.)
원본 DigUp도 같은 상표 고지를 둡니다.

EmbeddingGemma 2 모델 카드는 배포와 사용이 [Gemma Prohibited Use Policy](https://ai.google.dev/gemma/prohibited_use_policy)를
따라야 한다고 안내합니다. 모델이 들어 있는 NoseOut을 사용하거나 다시 배포할 때도 이 정책을 확인하세요.
모델 카드 원문은 `licenses/EmbeddingGemma-2/Google-model-README.md`에 보존합니다.

## HEIC와 EXE 배포의 남은 검토

HEIC를 읽기만 해도 설치된 wheel에서 x265 등 코덱이 제외되었다고 단정할 수 없습니다.
현재 개인용 EXE 제작 도구는 설치된 pillow-heif를 수집하므로 해당 바이너리의 조건이 관련됩니다.
자체 소스에 MIT를 붙이거나 앱 소스를 공개했다는 사실만으로 전체 결합 실행물의 배포 조건이 해결되지는 않습니다.
실제 DLL 구성·연결, GPL 버전 호환과 대응 소스 제공 범위를 검토하거나 적절한 대체 빌드를 준비해야 합니다.
현재 EXE는 공개 배포 조건을 완료한 패키지가 아닙니다.

2026-10-15 추가한 `--public-candidate`는 별도 구성입니다. 이 공개용 구성에는 pillow-heif·libheif·libde265·x265와
FFmpeg 실행 파일을 포함하지 않습니다(재생용 FFmpeg DLL은 위 절 참고). Microsoft 런타임 DLL과 선택적 Qt Mesa DLL도 제외합니다.
FFmpeg는 사용자가 공식 배포처에서 해시를 확인해 직접 받으며, Microsoft 런타임은 공식 설치본을 사용합니다.
공개용에 동봉한 Python 패키지별 고지는 `licenses/packages`, Qt 원문·제3자 고지는 `licenses/Qt-6.12.0`,
GNU 전문은 `licenses/GNU`에 있습니다. NVIDIA는 공식 CUDA 13.4.1 패키지와 DLL 해시를 대조한 EULA,
모델은 고정 GGUF 리비전의 README·원모델 리비전·Apache 전문을 보존합니다.
대응 소스 제공과 개별 권리는 [공개용 배포 조건](docs/binary-distribution.md)을 따릅니다.

## 시험 자료와 아이콘

- `tests/fixtures/*.png`: `scripts/make_fixtures.py`가 도형과 글자를 합성한 자료입니다. 글꼴 파일은 포함하지 않습니다.
- `tests/fixtures/hangul`: [neolord0](https://github.com/neolord0)의 hwp2hwpx, hwplib, hwpxlib에 든 작은 예제 문서입니다(Apache-2.0,
  전문은 `licenses/Apache-2.0.txt`). 파일마다의 출처와 리비전은 그 폴더의 README에 있습니다.
- Windows `System.Speech`로 생성한 `meeting_en.wav`, `weather_en.wav`, `recipe_en.wav`, `train_ko.wav`의
  출력 재배포 조건은 확정하지 못했습니다. 공개용 소스 내보내기에서는 이 네 파일을 제외합니다.
  문장·생성 스크립트는 포함하며, 필요한 시험 자료는 각자의 환경에서 생성합니다.
  생성 결과를 재배포할 권리까지 보장하는 설명은 아닙니다.
- `src/noseout/assets/noseout.svg`: NoseOut용으로 작성한 원형 탐색 벡터 심볼이며 저장소의 MIT 허가에 포함됩니다.
  다른 서비스의 로고 파일을 가져오지 않았습니다. 상표 무충돌을 보증하지 않습니다.
- Everything 설치 파일·DB·역분석 산출물은 이 소스 묶음에 포함하지 않습니다. 독립 이름 검색은
  `os.scandir`, SQLite, Windows의 공식 MFT/USN API와 디렉터리 변경 감시를 사용합니다.
