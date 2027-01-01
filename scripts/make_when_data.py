"""날짜와 종류로 찾기 평가용 자료를 test_data_when/ 에 만든다 (4단계). 질문과 채점 규칙은 evals/when.json, 재는 것은 scripts/eval_when.py.

질문에서 '지금'은 2027년 1월 20일 수요일 오전 10시로 고정한다. 파일마다 고친 날, 만들어진 날, (사진은) 촬영 날짜를 FILES에 적은 대로 둔다.
- 글은 모두 이 스크립트에 직접 쓴 것이다. 나오는 사람, 회사, 숫자는 지어낸 것이다.
- 사진은 make_korean_data.py가 받은 CC0 사진을 줄여 촬영 날짜를 넣은 것이라, 그것을 먼저 돌려야 한다.
- 엑셀, 파워포인트, 압축 파일은 이름과 날짜만 쓰므로 내용이 없는 파일이다.
- 자료, 질문, 정답은 검색 결과를 보기 전에 정했다(2027-01-01). 결과를 보고 고치지 않았다.

usage: .venv\\Scripts\\python scripts\\make_when_data.py
"""

from __future__ import annotations

import ctypes
import os
import sys
import wave
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test_data_when"
PHOTOS = ROOT / "test_data_korean" / "사진" / "2026"
sys.path.insert(0, str(Path(__file__).parent))

# 경로 → (고친 날, 만들어진 날 (None: 고친 날과 같다), 내용)
# 내용: 글이면 그 글, "photo:파일"이면 그 사진(뒤에 @촬영 날짜), 빈 글이면 내용 없는 파일
FILES: dict[str, tuple[str, str | None, str]] = {
    # 오늘은 2027-01-20(수). 이번 주는 1/18(월)부터
    "받은 파일/견적_한빛.pdf": ("2026-11-03 09:10", "2027-01-19 14:02",
                          "한빛인테리어 견적서\n\n거실 도배와 장판 교체 견적입니다. 도배는 실크 벽지 기준 92만 원, 장판은 2.2mm 기준 78만 원입니다.\n"
                          "철거와 폐기물 처리 비용은 따로 12만 원이며, 작업은 이틀 걸립니다.\n"),
    "받은 파일/setup_printer.zip": ("2025-06-11 11:00", "2027-01-19 20:31", ""),
    "받은 파일/입주안내.docx": ("2026-10-05 10:00", "2027-01-12 08:45",
                        "입주 안내\n\n이사하는 날에는 관리사무소에 차량 번호를 미리 알려 주세요. 승강기는 오전 9시부터 두 시간씩 예약합니다.\n"
                        "폐기물 스티커는 지하 1층에서 삽니다."),
    "회사/예산_최종.xlsx": ("2027-01-19 17:40", "2026-09-02 10:00", ""),
    "회사/거래처 목록.xlsx": ("2027-01-18 09:20", "2025-03-11 10:00", ""),
    "회사/재고.xls": ("2027-01-14 18:00", "2026-02-02 09:00", ""),
    "회사/출장비.xlsx": ("2026-12-10 11:30", None, ""),
    "회사/신제품 발표.pptx": ("2027-01-13 16:00", "2026-12-20 10:00", ""),
    "회사/연간 계획.pptx": ("2026-01-09 15:00", None, ""),
    "회사/임대차.docx": ("2025-04-02 14:00", None,
                      "상가 임대차 계약서\n\n임대인과 임차인은 아래와 같이 계약한다. 보증금은 3천만 원, 차임은 매월 140만 원으로 하고 매월 5일에 낸다.\n"
                      "계약 기간은 이 년이다. 임차인은 간판을 달 때 임대인의 동의를 받는다."),
    "회사/용역.docx": ("2026-08-21 14:00", None,
                     "홈페이지 제작 용역 계약서\n\n제작비는 480만 원이고 착수할 때 절반, 검수한 뒤 절반을 낸다. 납품이 늦으면 하루에 천분의 일을 뺀다."),
    "회사/0107 주간.docx": ("2027-01-07 18:00", None,
                          "주간 회의록\n\n참석: 정다은, 오세훈, 민경\n배송 지연 문의가 늘어 상담 시간을 한 시간 늘리기로 했다. 창고 이전은 2월로 미뤘다."),
    "회사/0114 주간.docx": ("2027-01-14 18:10", None,
                          "주간 회의록\n\n참석: 정다은, 민경\n반품 상자 규격을 하나로 줄이기로 했다. 창고 이전 업체 세 곳에서 견적을 받는다."),
    "회사/매출.pdf": ("2026-12-28 10:00", None,
                    "작년 대비 매출 분석\n\n작년 대비 매출은 12퍼센트 늘었다. 온라인 판매가 늘었고 매장 판매는 조금 줄었다. 반품 비율은 그대로다.\n"),
    "회사/안전수칙.pdf": ("2026-12-15 09:00", "2026-05-02 09:00",
                      "작업장 안전 수칙\n\n지게차가 다니는 길에는 물건을 두지 않는다. 사다리는 두 사람이 함께 쓰고, 보호 장갑을 낀다.\n"),
    "회사/old/거래명세.pdf": ("2025-12-31 23:50", None,
                          "거래 명세\n\n포장 상자 300개, 완충재 20롤. 대금은 다음 달 10일에 보낸다.\n"),
    "회사/사내 교육.hwpx": ("2026-12-03 13:00", None, ""),
    "회사/공문 회신.hwp": ("2026-07-07 13:00", None, ""),
    "학교/과제3.pdf": ("2026-12-01 00:10", None,
                     "운영체제 과제 3\n\n페이지 교체 알고리즘을 비교한다. 먼저 들어온 것을 먼저 내보내는 방법과 오래 쓰지 않은 것을 내보내는 방법의 "
                     "부재 횟수를 표로 정리한다.\n"),
    "학교/졸업논문.docx": ("2027-01-20 08:30", "2026-04-01 10:00",
                       "도시 텃밭이 이웃 관계에 주는 영향\n\n텃밭을 함께 가꾼 주민은 그렇지 않은 주민보다 이웃의 이름을 더 많이 알고 있었다."),
    "학교/sort.py": ("2027-01-19 22:00", None, "def merge(left, right):\n    return sorted(left + right)\n"),
    "학교/graph.py": ("2026-06-02 22:00", None, "def walk(graph, start):\n    return [start]\n"),
    "학교/실험 결과.txt": ("2027-01-06 15:00", None, "콩나물 실험\n\n빛을 가린 콩나물이 이틀 먼저 자랐다. 물은 하루에 네 번 주었다."),
    "집/가계부.xlsx": ("2026-12-31 21:00", "2024-01-01 09:00", ""),
    "집/전기요금.pdf": ("2026-03-27 10:00", None,
                     "전기 사용량 안내\n\n이번 청구 금액은 41,200원이고 지난번보다 줄었습니다. 검침일은 매달 22일입니다.\n"),
    "집/보험 증권.pdf": ("2025-07-15 10:00", None, "자동차 보험 증권\n\n대인 배상은 무한, 대물 배상은 5억 원. 긴급 출동은 한 해에 여섯 번이다.\n"),
    "집/시계가 틀린 파일.pdf": ("2031-05-05 05:05", None, "오래된 카메라의 시계가 틀려 앞날이 적힌 문서\n\n렌즈 덮개 보관법.\n"),
    "녹음/통화 0311.m4a": ("2026-03-11 15:00", None, "sound"),
    "녹음/회의 0318.m4a": ("2026-03-18 15:00", None, "sound"),
    "녹음/회의 0922.m4a": ("2026-09-22 15:00", None, "sound"),
    "녹음/노래 연습.m4a": ("2027-01-16 20:00", None, "sound"),
    "영상/발표 연습.mp4": ("2027-01-17 19:00", None, "broken"),
    "영상/돌잔치.mp4": ("2026-05-23 13:00", None, "broken"),
    # 사진: 고친 날과 촬영 날짜가 다르다. 옮기거나 보정하면 고친 날이 바뀐다
    "사진/DSC_0101.jpg": ("2027-01-03 12:00", "2027-01-03 12:00", "photo:IMG_2305.jpg@2026-08-14 19:20"),          # 해 질 녘 바다
    "사진/DSC_0102.jpg": ("2026-08-15 12:00", None, "photo:IMG_2321.jpg@2026-08-15 11:02"),                        # 모래 놀이 하는 아이들
    "사진/DSC_0087.jpg": ("2026-07-01 12:00", "2026-07-01 12:00", "photo:IMG_2330.jpg@2024-07-28 15:40"),          # 바닷가 모래성, 재작년
    "사진/DSC_0110.jpg": ("2026-12-24 22:00", None, "photo:IMG_2260.jpg@2026-12-24 21:30"),                        # 불꽃놀이
    "사진/DSC_0111.jpg": ("2027-01-10 10:00", None, "photo:IMG_2011.jpg@2026-12-05 08:12"),                        # 키보드 위의 고양이
    "사진/DSC_0120.jpg": ("2027-01-15 10:00", None, "photo:IMG_2102.jpg@2027-01-15 09:30"),                        # 케이크
    "사진/scan_face.jpg": ("2026-12-11 10:00", None, "photo:IMG_2203.jpg"),                                         # 텐트. 촬영 날짜가 없다
    # 같은 낱말이 내용인 것. 질문의 말이 이름이 아니라 글에 있다
    "자료실/a01.txt": ("2024-05-02 10:00", None,
                    "PDF 합치는 방법\n\n여러 문서를 하나로 묶으려면 인쇄 창에서 파일로 저장을 고르고 차례를 정한다. 쪽 번호는 나중에 붙인다."),
    "자료실/a02.txt": ("2023-03-02 10:00", None,
                    "사진 동아리 회칙\n\n제1조 회원은 한 달에 한 번 출사에 참여한다. 제2조 회비는 만 원이다. 제3조 암실은 회장이 관리한다."),
    "자료실/a03.txt": ("2022-11-19 10:00", None,
                    "3월의 눈\n\n봄인 줄 알고 얇은 옷을 꺼냈는데 창밖에 눈이 내렸다. 우리는 말없이 난로를 다시 켰다. (단편 소설 습작)"),
    "자료실/a04.txt": ("2025-08-08 10:00", None,
                    "녹음 기능 설명서\n\n단추를 길게 누르면 녹음이 시작되고 빨간 등이 켜진다. 다시 누르면 멈춘다. 배터리는 여덟 시간 간다."),
    "자료실/a05.txt": ("2025-02-10 10:00", None,
                    "엑셀 단축키 모음\n\n줄 전체를 고르려면 Shift와 사이띄개를 누른다. 오늘 날짜는 Ctrl과 쌍반점으로 넣는다."),
    "자료실/a06.txt": ("2024-10-01 10:00", None,
                    "영상 편집 프로그램 비교\n\n무료인 것은 자막 글꼴이 적고, 유료인 것은 색 보정이 쉽다. 초보자는 자르기와 붙이기부터 익힌다."),
    "자료실/a07.txt": ("2023-12-20 10:00", None,
                    "2024년 최저임금\n\n시간급 9,860원이고 한 달 209시간으로 치면 2,060,740원이다. 수습 기간에는 열에 하나를 뺄 수 있다."),
    "자료실/a08.txt": ("2025-05-05 10:00", None,
                    "오늘의 운세를 만드는 법\n\n띠마다 문장을 서른 개씩 써 두고 날마다 하나씩 고른다. 나쁜 말은 부드럽게 바꾼다."),
    "자료실/a09.txt": ("2024-02-14 10:00", None,
                    "최근 연구 동향\n\n말뭉치를 줄이고도 성능을 지키는 방법이 늘었다. 작은 모델을 여러 개 묶는 방법도 다시 쓰인다."),
    "자료실/a10.txt": ("2023-06-30 10:00", None,
                    "일주일 전 취소 규정\n\n숙소는 일주일 전까지 취소하면 모두 돌려준다. 사흘 전에는 절반, 하루 전에는 돌려주지 않는다."),
    "자료실/a11.txt": ("2022-09-09 10:00", None,
                    "코드 리뷰 잘하는 법\n\n고칠 것과 물어볼 것을 나눠 쓴다. 사람이 아니라 글을 두고 말한다. 작은 묶음으로 자주 보낸다."),
    "자료실/a12.txt": ("2024-08-01 10:00", None,
                    "한글 맞춤법 정리\n\n되와 돼는 하와 해를 넣어 보면 가려진다. 안과 않은 뜻을 뒤집는지 본다."),
    "자료실/a13.txt": ("2025-01-02 10:00", None,
                    "올해 목표\n\n한 달에 책 두 권 읽기, 허리 펴고 앉기, 물 자주 마시기. 야식은 금요일에만."),
    "자료실/a14.txt": ("2024-07-17 10:00", None,
                    "문서 세단기 사용법\n\n한 번에 여덟 장까지 넣는다. 종이가 걸리면 거꾸로 돌림 단추를 누른다. 기름종이는 달마다 한 번 넣는다."),
    "자료실/a15.txt": ("2023-10-10 10:00", None,
                    "이번 주 식단표\n\n월요일 된장국과 두부조림, 화요일 카레, 수요일 비빔밥, 목요일 콩나물국, 금요일 칼국수."),
    "자료실/a16.txt": ("2024-04-04 10:00", None,
                    "사진 잘 찍는 법\n\n해를 등지고 서고 눈높이를 맞춘다. 격자를 켜면 수평을 맞추기 쉽다."),
    "자료실/a17.txt": ("2022-03-01 10:00", None,
                    "3월 1일 만세 운동\n\n탑골 공원에서 시작한 만세는 장터를 따라 퍼졌다. 학생들은 태극기를 밤새 그렸다."),
    "자료실/a18.txt": ("2025-09-15 10:00", None,
                    "어제보다 나은 오늘\n\n큰 다짐보다 작은 버릇이 오래간다. 자기 전에 내일 입을 옷을 꺼내 두는 것부터 시작했다. (수필)"),
    "자료실/a19.txt": ("2023-01-15 10:00", None,
                    "파워포인트 배경 바꾸는 방법\n\n디자인 차림표에서 배경 서식을 고르고 모두 적용을 누른다. 인쇄할 때는 흰 바탕이 낫다."),
    "자료실/a20.txt": ("2024-12-12 10:00", None,
                    "2월 29일에 태어난 사람의 생일\n\n네 해에 한 번 오는 날이라 평년에는 하루 앞이나 하루 뒤에 잔치를 한다."),
}


def moment(text: str) -> float:
    return datetime.strptime(text, "%Y-%m-%d %H:%M").timestamp()


def set_times(path: Path, modified: str, created: str) -> None:
    """고친 날과 만들어진 날. 만들어진 날은 os.utime으로 바꿀 수 없다."""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    api.CreateFileW.restype = wintypes.HANDLE
    api.SetFileTime.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 3
    api.CloseHandle.argtypes = [wintypes.HANDLE]

    def stamp(text: str) -> wintypes.FILETIME:
        ticks = int((moment(text) + 11_644_473_600) * 10_000_000)
        return wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)

    handle = api.CreateFileW(str(path), 0x100, 7, None, 3, 0x02000000, None)        # FILE_WRITE_ATTRIBUTES
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not api.SetFileTime(handle, ctypes.byref(stamp(created)), None, ctypes.byref(stamp(modified))):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        api.CloseHandle(handle)


def write_photo(path: Path, source: str) -> None:
    name, _, taken = source.partition("@")
    with Image.open(PHOTOS / name) as picture:
        picture = picture.convert("RGB")
        picture.thumbnail((900, 900))
        exif = Image.Exif()
        if taken:
            exif.get_ifd(0x8769)[0x9003] = taken.replace("-", ":") + ":00"
        picture.save(path, "JPEG", quality=88, exif=exif)


def write_pdf(path: Path, text: str) -> None:
    from PySide6.QtGui import QFont, QPageSize, QPainter, QPdfWriter

    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(120)
    painter = QPainter(writer)
    font = QFont("Malgun Gothic")
    font.setPixelSize(22)
    painter.setFont(font)
    painter.drawText(60, 60, 860, 1200, 0x1000, text)         # TextWordWrap
    painter.end()


def write_sound(path: Path) -> None:
    """소리 없는 2초."""
    from make_test_data import ffmpeg

    wav = path.with_suffix(".wav")
    with wave.open(str(wav), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(b"\0\0" * 32000)
    ffmpeg("-i", str(wav), str(path))
    wav.unlink()


def main() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    QGuiApplication.instance() or QGuiApplication([])
    QFontDatabase.addApplicationFont("C:/Windows/Fonts/malgun.ttf")
    for name, (modified, created, content) in FILES.items():
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if content.startswith("photo:"):
            write_photo(path, content.removeprefix("photo:"))
        elif content == "sound":
            write_sound(path)
        elif path.suffix == ".docx":
            import docx

            document = docx.Document()
            for line in content.split("\n"):
                document.add_paragraph(line)
            document.save(path)
        elif path.suffix == ".pdf":
            write_pdf(path, content)
        elif path.suffix in (".txt", ".py"):
            path.write_text(content, encoding="utf-8")
        else:
            path.write_bytes(b"\0" * 64)          # 이름과 날짜만 쓴다
        set_times(path, modified, created or modified)
    print(f"when data -> {OUT}: {len(FILES)} files")


if __name__ == "__main__":
    main()
