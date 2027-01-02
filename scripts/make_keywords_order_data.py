"""나눠 찾은 결과의 순서를 고르는 평가용 자료를 test_data_keywords_order/ 에 만든다 (7단계). 질문은 evals/keywords-order.json,
견주는 것은 scripts/eval_keywords_order.py.

만드는 방법과 출처의 종류는 scripts/make_keywords_data.py와 같다: 사진은 Wikimedia Commons의 CC0와 퍼블릭 도메인, 말소리는 Windows의 음성 합성이거나 FLEURS·HiKE의
실제 녹음(`--sounds`, scripts/eval_transcripts.py가 만든 폴더), 글은 여기에 직접 쓴 것. 긴 파일을 많이 섞는다: 18분 영상, 29분 강의 영상,
25분 녹음 둘, 1년 반 치 일기, 40쪽 규정집. 긴 파일에는 여러 가지가 멀리 떨어져 나온다.
자료와 질문, 고르는 기준은 이 자료의 결과를 보기 전에 정했다(2027-01-02).

usage: .venv\\Scripts\\python scripts\\make_keywords_order_data.py --sounds <폴더> [--times]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import make_keywords_data as base  # noqa: E402
from make_keywords_data import KOREAN, BOLD, ROOT, WORK, draw_page, fetch, ffmpeg, video, voice, write_docx, write_pdf, write_shot, write_wav16  # noqa: E402

OUT = ROOT / "test_data_keywords_order"
TIMES = ROOT / "evals" / "keywords-order-times.json"

PHOTOS: dict[str, tuple[str, list[str]]] = {
    "성1": ("Neuschwanstein Castle 2024-02.jpg", ["오래된 성"]),
    "성2": ("Castle of Otranto 03.jpg", ["오래된 성"]),
    "성3": ("Neuschwanstein Castle 2024.jpg", ["오래된 성"]),
    "성바다": ("Bourtzi castle harbour Karystos Euboea Greece.jpg", ["오래된 성", "바다"]),
    "폭포1": ("Peaceful waterfall (Unsplash).jpg", ["폭포"]),
    "폭포2": ("Waterfall in Kerala.jpg", ["폭포"]),
    "폭포3": ("Waterfall in forest.jpg", ["폭포"]),
    "폭포4": ("Waterfalls in forest - Bidar.jpg", ["폭포"]),
    "오토바이1": ("Moscow, Suzuki motorcycle September 2024 01.jpg", ["오토바이"]),
    "오토바이2": ("Moscow, Voge CU625 (578cc) motorcycle, June 2026 04.jpg", ["오토바이"]),
    "오토바이3": ("Big motorcycle in Tokyo.jpg", ["오토바이"]),
    "오토바이4": ("Moscow, Voge CU625 (578cc) motorcycle, June 2026 02.jpg", ["오토바이"]),
    "버스1": ("Bus Colibri (Isuzu), rue de la Gare (Saint-Maurice-de-Beynost) en septembre 2019 (1).jpg", ["버스"]),
    "버스2": ("Bus Lotto-Soudal à l'issue de la 2e étape du Tour de l'Ain 2021.jpg", ["버스"]),
    "버스3": ("Intercity bus at Asunción bus terminal.jpg", ["버스"]),
    "버스4": ("Bus de transport commun privée en Guinée.jpg", ["버스"]),
    "버스사막": ("Abandoned bus in San Pedro de Atacama (Unsplash).jpg", ["버스", "사막"]),
    "조각1": ("M.Nonius Balbus Nuceria equestrian Statue MANN.png", ["조각상"]),
    "조각2": ("Statues of St. John Chrysostom and Blessed Mainardo, Urbino Cathedral, Italy.jpg", ["조각상"]),
    "조각3": ("Augustus Bronze X23322 NAMAthens.jpg", ["조각상"]),
    "다람쥐1": ("Squirrel on a Branch.jpg", ["다람쥐"]),
    "다람쥐2": ("Squirrel eating nut in grass.png", ["다람쥐"]),
    "다람쥐3": ("Squirrel in Jardin botanique Roger-Van den Hende, Quebec city, Canada.jpg", ["다람쥐"]),
    "백조1": ("Swan on Lake Geneva.jpg", ["백조"]),
    "백조2": ("Swan (50216).jpg", ["백조"]),
    "백조3": ("Swan!.jpg", ["백조"]),
    "백조4": ("Ballyellen Lower swan family 3.png", ["백조"]),
    "벚꽃": ("Yulong Snow Mountain, Lijiang, China (Unsplash).jpg", ["벚꽃"]),
    "북극여우": ("Vulpes lagopus in Iceland.jpg", ["북극여우"]),
    "열기구": ("BR-MEA3 Balloon.webp", ["열기구"]),
    "눈산3": ("Snow rocky mountain under sky.jpg", ["눈 덮인 산"]),
    "눈산4": ("Snow mountain background photo (Unsplash).jpg", ["눈 덮인 산"]),
    "눈사람3": ("Moscow, tiny snowman, Jan 2026 05.jpg", ["눈사람"]),
    "눈사람4": ("Frozen Snowman.jpg", ["눈사람"]),
    "해바라기3": ("Sunflower field in late afternoon sun with cloudy sky in Munich, Germany.jpg", ["해바라기"]),
    "피아노5": ("Sohmer & Co. grand piano (2012-07-31 18.06.15 @pxhere 1347760).jpg", ["피아노"]),
    "텐트5": ("Camping lasy.jpg", ["텐트"]),
    "기차5": ("Turistren Passenger train with Steam locomotive no 85, outside Bogota, Colombia, 2007.jpg", ["기차"]),
    "축구3": ("Stadium of Football Club FC Barcelona - Camp Nou.jpg", ["축구장"]),
    # 사이를 채우는 것
    "버섯": base.PHOTOS["버섯"], "자국": base.PHOTOS["자국"], "턱뼈": base.PHOTOS["턱뼈"], "눈길": base.PHOTOS["눈길"],
}

VIDEOS: dict[str, tuple[list[tuple[str, int]], list]] = {
    "VID_0701.mp4": ([("자국", 25), ("성2", 9), ("버섯", 5), ("폭포1", 9), ("눈길", 40)], []),
    "VID_0702.mp4": ([("턱뼈", 20), ("오토바이1", 9), ("자국", 10), ("버스1", 9), ("버섯", 10), ("다람쥐1", 9), ("눈길", 50)], []),
    "VID_0703.mp4": ([("버섯", 30), ("버스2", 10), ("조각2", 10), ("자국", 45)], []),
    "VID_0704.mp4": ([("눈길", 15), ("벚꽃", 9), ("턱뼈", 5), ("다람쥐2", 9), ("버섯", 5), ("백조1", 9), ("자국", 60)], []),
    "VID_0705.mp4": ([("버섯", 20), ("북극여우", 9), ("자국", 10), ("눈사람3", 9), ("턱뼈", 40)], []),
    "VID_0706.mp4": ([("자국", 10), ("열기구", 9), ("버섯", 20), ("해바라기3", 9), ("턱뼈", 20), ("오토바이2", 9), ("눈길", 30)], []),
    "VID_0707.mp4": ([("눈길", 40), ("조각1", 9), ("자국", 5), ("피아노5", 9), ("버섯", 30)], []),
    "VID_0708.mp4": ([("백조2", 9), ("턱뼈", 5), ("폭포2", 9), ("자국", 50), ("백조2", 9)], []),
    # 한 가지만 나오는 것
    "VID_0711.mp4": ([("폭포4", 40), ("자국", 20), ("폭포2", 30)], []),
    "VID_0712.mp4": ([("버섯", 20), ("버스3", 40), ("눈길", 20)], []),
    "VID_0713.mp4": ([("오토바이3", 30), ("자국", 20), ("오토바이1", 20)], []),
    "VID_0714.mp4": ([("성1", 45), ("버섯", 30)], []),
    "VID_0715.mp4": ([("자국", 10), ("다람쥐3", 50), ("턱뼈", 10)], []),
    "VID_0716.mp4": ([("백조3", 40), ("눈길", 20)], []),
    "VID_0717.mp4": ([("조각3", 30), ("버섯", 30)], []),
    "VID_0718.mp4": ([("벚꽃", 60), ("자국", 10)], []),
}
# 18분짜리 여행 영상. 많은 것이 1분 넘게 떨어져 하나씩 나온다
LONG_VIDEO = ("VID_0750.mp4", [shot for name in ("성3", "버스4", "폭포3", "오토바이4", "조각3", "다람쥐3", "백조4", "기차5", "벚꽃", "해바라기3", "눈산4", "축구3")
                               for shot in ((name, 20), (("버섯", "자국", "턱뼈", "눈길")[len(name) % 4], 70))])

SOUNDS: dict[str, tuple[float, list]] = {
    "새로운 녹음 51.m4a": (80, [
        (3, "네, 고객님. 자동차 보험 갱신 때문에 전화 드렸습니다.", ["자동차 보험"]),
        (14, "그리고 타이어 교체는 가까운 정비소에서 이만 원 할인해 드립니다.", ["타이어 교체"]),
        (50, "더 궁금하신 것 있으실까요?", [])]),
    "새로운 녹음 52.m4a": (100, [
        (4, "유치원 입학 신청은 십일월 첫 주에 인터넷으로 받는대.", ["유치원 입학"]),
        (18, "가기 전에 예방 접종 기록도 떼어 와야 한다더라.", ["예방 접종"]),
        (60, "알았어, 내가 주말에 챙겨 볼게.", [])]),
    "새로운 녹음 53.m4a": (120, [
        (5, "환전 수수료는 앱으로 하시면 절반만 받습니다.", ["환전 수수료"]),
        (20, "여권 발급은 구청에서 나흘쯤 걸립니다.", ["여권 발급"]),
        (80, "서류는 신분증만 있으면 됩니다.", [])]),
    "새로운 녹음 54.m4a": (150, [
        (5, "다음 달 마라톤 대회는 아침 여덟 시에 출발한대.", ["마라톤 대회"]),
        (40, "비가 오면 모자를 쓰는 게 좋아.", []),
        (90, "무릎 통증이 있으면 이틀은 쉬는 게 낫지.", ["무릎 통증"])]),
    "새로운 녹음 55.m4a": (70, [(5, "자동차 보험은 지난달에 이미 냈어.", ["자동차 보험"]), (30, "우유 좀 사 와.", [])]),
    "새로운 녹음 56.m4a": (70, [(5, "환전 수수료가 은행마다 꽤 다르더라.", ["환전 수수료"]), (30, "밥 먹었어?", [])]),
}
# 실제 녹음에서 잘라 쓰는 긴 것: 이름 → (원본, 시작, 끝, {키워드: 그 말}, 강의 영상인가)
SPEECHES: dict[str, tuple[str, float, float, dict[str, str]]] = {
    "녹음/새로운 녹음 61.m4a": ("강연_상식", 960.0, 2460.0, {"피라미드": "피라미드", "사파리": "사파리", "골동품": "골동품", "요가": "요가", "염소": "염소", "커리": "커리"}),
    "녹음/새로운 녹음 62.m4a": ("강연_상식", 2460.0, 3890.0, {"사자": "사자", "인공위성": "인공위성", "양배추 주스": "양배추 주스", "망원경": "망원경", "그린란드": "그린란드",
                                                          "다림질": "다림질", "요가": "요가"}),
    "영상/lec_0702.mp4": ("강의_연구", 0.0, 1728.0, {"경복궁": "경복궁", "팔만대장경": "팔만대장경", "심전도": "심전도", "지진파": "지진파"}),
}
SLIDES = ["연구 배경", "앞선 연구", "문제 정의", "자료 모으기", "실험 장치", "실험 방법", "측정 결과 1", "측정 결과 2", "모형 구조", "학습 설정", "비교 실험", "오차 분석",
          "통계 검정", "표 정리", "논의", "한계점", "앞으로 할 일", "참고 문헌"]

# 사진 한 장이나 두 장을 나란히 붙인 것
PICTURES: dict[str, list[str]] = {
    "IMG_4001.jpg": ["성바다"], "IMG_4002.jpg": ["버스사막"], "IMG_4003.jpg": ["다람쥐2", "벚꽃"], "IMG_4004.jpg": ["오토바이3", "폭포1"],
    "IMG_4005.jpg": ["열기구", "눈산3"], "IMG_4006.jpg": ["북극여우", "텐트5"],
    "IMG_4011.jpg": ["성1"], "IMG_4012.jpg": ["폭포3"], "IMG_4013.jpg": ["오토바이2"], "IMG_4014.jpg": ["버스3"], "IMG_4015.jpg": ["다람쥐1"],
    "IMG_4016.jpg": ["백조3"], "IMG_4017.jpg": ["조각2"], "IMG_4018.jpg": ["눈사람4"]}

DOCS: dict[str, tuple[object, list[str]]] = {
    "메모/0703.md": ("# 거실 꾸미기\n\n커튼 길이는 창틀 위에서 바닥까지 235cm. 2cm 짧게 주문한다.\n\n벽지 색은 아이보리로. 견본을 낮과 밤에 한 번씩 대 본다.\n", ["커튼 길이", "벽지 색"]),
    "메모/0711.md": ("# 작은방\n\n커튼 길이 180cm, 폭은 창보다 한 뼘 넓게.\n", ["커튼 길이"]),
    "문서/0720.docx": (["집 옮긴 뒤 할 일", "전입 신고는 14일 안에 주민센터나 인터넷으로 한다. 신분증이 있어야 한다.",
                      "인터넷 이전은 일주일 전에 통신사에 전화한다. 기사님이 오는 날 집에 사람이 있어야 한다.",
                      "가스 검침은 나가는 날 아침에 숫자를 사진으로 찍어 보낸다."], ["전입 신고", "인터넷 이전", "가스 검침"]),
    "메모/0722.txt": ("전입 신고 다 했음. 확정일자도 받음.\n", ["전입 신고"]),
    "문서/JT-7.pdf": ([["전기 자전거 JT-7 안내", "", "타기 전에 안장 높이를 맞춥니다."], ["체인 기름", "", "한 달에 한 번, 마른 천으로 닦은 뒤 한 방울씩 떨어뜨립니다."],
                     ["전조등", "", "손잡이의 단추를 길게 누르면 켜집니다."], ["바퀴 공기압", "", "옆면에 적힌 숫자만큼 넣습니다. 한 주에 한 번 손으로 눌러 봅니다."]],
                    ["체인 기름", "바퀴 공기압"]),
    "메모/0730.txt": ("반찬\n\n두부 조림: 간장 두 숟갈, 고춧가루 한 숟갈, 중간 불에 십 분.\n\n멸치 육수: 머리와 내장을 떼고 마른 냄비에 볶은 뒤 물을 붓는다. 다시마는 끓기 전에 건진다.\n",
                    ["두부 조림", "멸치 육수"]),
    "메모/0731.txt": ("국수는 멸치 육수에 말아 먹는 게 제일 낫다. 김치를 잘게 썰어 올린다.\n", ["멸치 육수"]),
    "사진/캡처/스크린샷 2026-08-02 193011.png": (("chat", [
        ("지안", "택배 왔다는데 집에 아무도 없어"), ("나", "경비실에 맡겨 달라고 해"), ("지안", "응 전화했어"), ("나", "저녁에 내가 찾아갈게")]), ["택배", "경비실"]),
    "사진/캡처/스크린샷 2026-08-09 101500.png": (("chat", [("서점", "주문하신 책 택배 보냈습니다"), ("나", "네 감사합니다"), ("서점", "내일 도착해요")]), ["택배"]),
    "문서/0808.docx": (["여름 캠프 안내문", "준비물: 갈아입을 옷, 수건, 모자. 구명조끼는 저희가 빌려 드립니다. 몸무게를 미리 적어 주세요.",
                      "비상 연락망은 반마다 선생님 한 분과 부모님 두 분으로 짭니다. 번호가 바뀌면 바로 알려 주세요."], ["구명조끼", "비상 연락망"]),
}

PEOPLE = ["엄마", "아빠", "동생", "민지", "재훈", "팀장님", "옆집 아주머니", "고등학교 친구들", "사촌 누나", "지수"]
PLACES = ["시장", "도서관", "한강", "동네 빵집", "병원", "은행", "영화관", "수영장", "미용실", "세탁소", "회사 앞 카페", "주민센터"]
FOODS = ["된장찌개", "비빔국수", "만두", "잡채", "떡볶이", "삼겹살", "콩나물국", "샐러드", "김치볶음밥", "칼국수", "호박죽", "감자전"]
DAYS = ["아침에 {place}에 들렀다가 {who}를 만나 한참 이야기했다.", "저녁은 {food}. 생각보다 짜서 물을 많이 마셨다.", "하루 종일 비가 와서 집에만 있었다. 빨래가 마르지 않는다.",
        "{who}에게서 전화가 왔다. 별일은 없고 목소리가 듣고 싶었다고 한다.", "회의가 세 개나 있었다. 마지막 것은 없어도 됐을 것 같다.", "{place}까지 걸어갔다 왔다. 만 보를 조금 넘겼다.",
        "점심에 {food}를 먹고 졸려서 혼났다.", "책을 오십 쪽쯤 읽었다. 주인공이 왜 떠났는지 아직 모르겠다.", "냉장고를 비우고 닦았다. 언제 산 건지 모를 소스가 나왔다.",
        "{who}와 {food}를 먹었다. 값이 작년보다 이천 원 올랐다.", "잠이 오지 않아 새벽 두 시까지 깨어 있었다.", "휴대폰 요금제를 바꿨다. 한 달에 만 천 원이 준다.",
        "안경을 새로 맞췄다. 세상이 또렷하다.", "{place}에 줄이 길어서 그냥 돌아왔다.", "옷장을 정리해서 세 봉지를 버렸다.", "감기 기운이 있어 일찍 누웠다.",
        "컴퓨터가 느려서 다시 켰더니 한 시간이 걸렸다.", "{who}의 생일 선물로 장갑을 샀다.", "전철을 잘못 타서 두 정거장을 걸었다.", "보고서를 겨우 냈다. 표가 하나 빠진 것을 내고 나서 알았다.",
        "고지서가 세 장 왔다. 전기 요금이 많이 나왔다.", "{food}를 처음 만들어 봤다. 다음에는 불을 더 줄여야겠다.", "커튼을 빨아서 다시 달았다. 방이 환하다.", "뉴스를 오래 보다가 껐다."]
# 일기에만 있는 것 (날짜 번호 → 글). 여러 가지가 몇 달씩 떨어져 있다
DIARY = {37: ("퇴근길에 첫눈이 왔다. 손바닥에 닿자마자 녹았다.", "첫눈"), 120: ("할머니 생신이라 온 가족이 모여 떡을 먹었다.", "할머니 생신"),
         210: ("벽시계가 멈춰서 건전지를 갈았는데도 안 간다. 고치러 가야겠다.", "벽시계"), 330: ("자격증 시험에 붙었다. 세 번째 만이다.", "자격증 시험"),
         430: ("마당의 감나무를 베었다. 그늘이 사라지니 허전하다.", "감나무")}
RULES = ["신청은 부서장의 확인을 거쳐 담당 부서에 낸다.", "정한 날짜를 넘기면 다음 달로 넘어간다.", "서류는 오 년 동안 보관한다.", "이 조항은 모든 직원에게 똑같이 적용한다.",
         "예외가 필요하면 사유를 적어 미리 알린다.", "바뀐 내용은 게시판에 일주일 동안 알린다.", "두 번 어기면 경고하고 세 번째에는 징계 위원회에 넘긴다.",
         "담당자가 자리에 없으면 같은 팀의 다른 사람이 대신한다.", "비용은 회사가 내되 한도를 넘는 금액은 본인이 낸다.", "필요한 양식은 사내 게시판에서 내려받는다."]
CHAPTERS = ["목적", "적용 범위", "용어의 뜻", "근무 시간", "휴게 시간", "출퇴근 기록", "늦은 출근", "외근", "출장비 정산", "교육", "명함", "이메일", "문서 이름 짓기", "문서 보관", "회의실",
            "우편물", "비품 신청", "컴퓨터", "프로그램 설치", "비밀번호", "보안 카드 분실", "방문객", "사진 촬영", "옷차림", "식당", "건강 검진", "동호회", "경조사", "포상", "제안 제도",
            "고충 상담", "주차 등록", "흡연 구역", "화재 대피", "응급 상황", "유연 근무", "휴직", "복직", "퇴직", "부칙"]
LONG_DOCS = {"메모/일기.txt": [word for _, word in DIARY.values()], "문서/규정집_2026.pdf": ["출장비 정산", "보안 카드 분실", "주차 등록", "유연 근무"]}


def diary() -> str:
    rng, out, day = random.Random(17), [], date(2025, 1, 1)
    for n in range(540):
        said = [line.format(who=rng.choice(PEOPLE), place=rng.choice(PLACES), food=rng.choice(FOODS)) for line in rng.sample(DAYS, 3)]
        if n in DIARY:
            said.insert(1, DIARY[n][0])
        when = day + timedelta(n)
        out.append(f"{when.year}. {when.month}. {when.day}.\n{' '.join(said)}\n")
    return "\n".join(out)


def rules() -> list[list[str]]:
    rng = random.Random(23)
    return [[f"제{n + 1}조 {name}", "", *rng.sample(RULES, 4)] for n, name in enumerate(CHAPTERS)]


def lecture(path: Path, sounds: Path, source: str, start: float, end: float) -> None:
    from make_korean_data import font
    from PIL import Image, ImageDraw

    each, listing = (end - start) / len(SLIDES), []
    for n, title in enumerate(SLIDES):
        im = Image.new("RGB", (960, 540), (250, 250, 250))
        d = ImageDraw.Draw(im)
        d.rectangle((0, 0, 960, 90), fill=(40, 60, 90))
        d.text((40, 24), f"{n + 1}. {title}", fill="white", font=font(36, True))
        for i in range(4):
            d.rectangle((60, 150 + i * 80, 60 + 300 + (n * 97 + i * 131) % 480, 170 + i * 80), fill=(190, 198, 210))
        im.save(WORK / f"slide{n}.png")
        listing += [f"file '{(WORK / f'slide{n}.png').as_posix()}'", f"duration {each}"]
    (WORK / "lecture.txt").write_text("\n".join([*listing, listing[-2]]) + "\n", encoding="utf-8")
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(WORK / "lecture.txt"), "-ss", str(start), "-t", str(end - start), "-i", str(sounds / f"{source}.wav"),
           "-vf", "fps=5,format=yuv420p", "-threads", "2", "-c:v", "mpeg4", "-q:v", "6", "-c:a", "aac", "-b:a", "64k", "-t", str(end - start), str(path))


def main() -> None:
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser()
    parser.add_argument("--sounds", type=Path, required=True)
    parser.add_argument("--times", action="store_true", help="정답 시각을 evals/keywords-order-times.json에 적는다")
    args = parser.parse_args()
    if not (args.sounds / "truth.json").is_file():
        raise SystemExit(f"소리 폴더가 아닙니다(truth.json이 없습니다): {args.sounds}\n먼저 scripts/eval_transcripts.py sounds로 만드세요. 받을 것은 그 파일의 첫머리에 있습니다")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    QGuiApplication.instance() or QGuiApplication([])
    for file in (KOREAN, BOLD):
        QFontDatabase.addApplicationFont(file)
    (WORK / "frames").mkdir(parents=True, exist_ok=True)
    (WORK / "photos").mkdir(exist_ok=True)

    def place(name: str) -> Path:
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    for name, (title, _) in PHOTOS.items():
        kept = WORK / "photos" / f"{name}.jpg"
        fetch(title, kept)
        ImageOps.pad(ImageOps.exif_transpose(Image.open(kept)).convert("RGB"), (960, 540)).save(WORK / "frames" / f"{name}.jpg", quality=92)
    base.PHOTOS.update(PHOTOS)
    times: dict = {}
    with ThreadPoolExecutor(3) as pool:
        made = {name: pool.submit(video, place("영상/" + name), shots, lines) for name, (shots, lines) in {**VIDEOS, LONG_VIDEO[0]: (LONG_VIDEO[1], [])}.items()}
        times |= {"영상/" + name: work.result() for name, work in made.items()}
    for name, (seconds, lines) in SOUNDS.items():
        samples, times["녹음/" + name] = voice(lines, seconds, Path(name).stem)
        write_wav16(samples, WORK / "sound.wav")
        ffmpeg("-i", str(WORK / "sound.wav"), "-c:a", "aac", "-b:a", "64k", str(place("녹음/" + name)))
    truth = json.loads((args.sounds / "truth.json").read_text(encoding="utf-8"))
    for name, (source, start, end, words) in SPEECHES.items():
        if name.startswith("영상/"):
            lecture(place(name), args.sounds, source, start, end)
        else:
            ffmpeg("-ss", str(start), "-t", str(end - start), "-i", str(args.sounds / f"{source}.wav"), "-c:a", "aac", "-b:a", "64k", str(place(name)))
        lines = [line for line in truth[source] if line["start"] >= start and line["end"] <= end]
        times[name] = {word: [[round(line["start"] - start, 1), round(line["end"] - start, 1)] for line in lines if re.search(said, line["text"])]
                       for word, said in words.items()}
    for name, photos in PICTURES.items():
        images = [ImageOps.exif_transpose(Image.open(WORK / "photos" / f"{photo}.jpg")).convert("RGB") for photo in photos]
        if len(images) > 1:
            images = [ImageOps.fit(im, (800, 900)) for im in images]
        whole = Image.new("RGB", (sum(im.width for im in images), images[0].height))
        for n, im in enumerate(images):
            whole.paste(im, (n * 800, 0))
        whole.save(place("사진/" + name), quality=92)
        times["사진/" + name] = dict.fromkeys(word for photo in photos for word in PHOTOS[photo][1])
    for name, (body, words) in DOCS.items():
        path = place(name)
        if name.endswith(".pdf"):
            write_pdf(path, body, draw_page)
        elif name.endswith(".docx"):
            write_docx(path, body)
        elif name.endswith(".png"):
            write_shot(path, *body)
        else:
            path.write_text(body, encoding="utf-8")
        times[name] = dict.fromkeys(words)
    place("메모/일기.txt").write_text(diary(), encoding="utf-8")
    write_pdf(place("문서/규정집_2026.pdf"), rules(), draw_page)
    times |= {name: dict.fromkeys(words) for name, words in LONG_DOCS.items()}
    print(f"keywords order data -> {OUT}: {sum(p.is_file() for p in OUT.rglob('*'))} files")
    if args.times:
        rows = ",\n".join(f"  {json.dumps(name, ensure_ascii=False)}: {json.dumps(spans, ensure_ascii=False)}" for name, spans in sorted(times.items()))
        TIMES.write_text("{\n" + rows + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
