"""나눠 찾은 결과의 순서를 마지막으로 고르는 평가용 자료를 test_data_keywords_ways/ 에 만든다 (7단계). 질문은 evals/keywords-ways.json,
견주는 것은 scripts/eval_keywords_ways.py.

만드는 방법과 출처의 종류는 scripts/make_keywords_data.py와 같다: 사진은 Wikimedia Commons의 CC0와 퍼블릭 도메인, 말소리는 Windows의 음성 합성이거나 HiKE의
실제 녹음(`--sounds`, scripts/eval_transcripts.py가 만든 폴더), 글은 여기에 직접 쓴 것. 앞의 두 자료에 없던 것과 없던 말로만 만든다.
자료와 질문, 견줄 방법과 그 값, 고르는 규칙은 이 자료의 결과를 보기 전에 정했다(2027-01-02).

usage: .venv\\Scripts\\python scripts\\make_keywords_ways_data.py --sounds <폴더> [--times]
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
import make_keywords_order_data as order  # noqa: E402
from make_keywords_data import KOREAN, BOLD, ROOT, WORK, draw_page, fetch, ffmpeg, video, voice, write_docx, write_pdf, write_shot, write_wav16  # noqa: E402

OUT = ROOT / "test_data_keywords_ways"
TIMES = ROOT / "evals" / "keywords-ways-times.json"

PHOTOS: dict[str, tuple[str, list[str]]] = {
    "풍차1": ("Upminster Windmill in 2021.jpg", ["풍차"]),
    "풍차2": ("Windmill in Schiedam.jpg", ["풍차"]),
    "풍차3": ("Windmill 1 - Shchyolokovsky Khutor.jpg", ["풍차"]),
    "튤립1": ("Tulip Garden Kashmir.jpg", ["튤립"]),
    "튤립2": ("צבעונים.JPG", ["튤립"]),
    "튤립3": ("Tulip Blumen.jpg", ["튤립"]),
    "튤립4": ("Volčji Potok Arboretum 2015.jpeg", ["튤립"]),
    "트랙터1": ("Farmall 560 tractor VA1.jpg", ["트랙터"]),
    "트랙터2": ("Tractor fertilizing a field in Brittany.jpg", ["트랙터"]),
    "트랙터3": ("Tractor cultivating a field in Brittany.jpg", ["트랙터"]),
    "트랙터4": ("Tractor towing a bowser York Oct26.jpg", ["트랙터"]),
    "나비1": ("Common Jezebel Delias eucharis by kadavoor 3.jpg", ["나비"]),
    "나비2": ("Elymnias hypermnestra male by kadavoor.jpg", ["나비"]),
    "나비3": ("Cruiser Butterfly (17414789383).jpg", ["나비"]),
    "목마1": ("Carousel on the Eye of York Aug25 01.jpg", ["회전목마"]),
    "목마2": ("Carousel of Méga Parc in motion, Quebec City (3 s exposure).jpg", ["회전목마"]),
    "목마3": ("A double-decker carousel in Milton Keynes, England at Christmas.jpg", ["회전목마"]),
    "목마관람차": ("Carousel at the Carolina Beach Boardwalk Amusement Park.jpg", ["회전목마", "관람차"]),
    "관람차1": ("Ferris wheel in Prater.jpg", ["관람차"]),
    "관람차2": ("Ferris wheel at the Carolina Beach Boardwalk Amusement Park.jpg", ["관람차"]),
    "관람차3": ("Ferris Wheel and Moon Together in the Annual Fair at Vidisha.jpg", ["관람차"]),
    "서핑1": ("Vicenzo Berti surfando na Barra da Lagoa em Florianópolis SC Brasil.jpg", ["서핑"]),
    "서핑2": ("Surfing cold water.jpg", ["서핑"]),
    "서핑3": ("Surfing trickster (Unsplash).jpg", ["서핑"]),
    "바이올린1": ("Dusty violin (Unsplash).jpg", ["바이올린"]),
    "바이올린2": ("Violin (139307167).jpeg", ["바이올린"]),
    "바이올린3": ("Ex \"Kurtz\" Violin MET DP302645.jpg", ["바이올린"]),
    "보드1": ("Skateboard upside.jpg", ["스케이트보드"]),
    "보드2": ("Skateboard backside.jpg", ["스케이트보드"]),
    "보드3": ("Skate (89860863).jpeg", ["스케이트보드"]),
    "보드4": ("Skate (89897845).jpeg", ["스케이트보드"]),
    "빵1": ("SZ 深圳 Shenzhen 南山區 Nanshan 深圳灣 Shenzhen Bay MixC mall shop 1-7 Bread Bakery May 2026 N13P 14.jpg", ["진열된 빵"]),
    "빵2": ("SZ 深圳 Shenzhen 南山區 Nanshan 深圳灣 Shenzhen Bay MixC mall shop 1-7 Bread Bakery May 2026 N13P 07.jpg", ["진열된 빵"]),
    "빵3": ("SZ 深圳 Shenzhen 南山區 Nanshan 深圳灣 Shenzhen Bay MixC mall shop 1-7 Bread Bakery May 2026 N13P 09.jpg", ["진열된 빵"]),
    "거북1": ("Turtle at Kamogawa Sea World.jpg", ["거북이"]),
    "거북2": ("Big turtle on sand beach (Unsplash).jpg", ["거북이"]),
    "거북3": ("Green Sea Turtle. (17219615561).jpg", ["거북이"]),
    "체스1": ("Chess game Staunton No. 6 perfil view 8.jpg", ["체스판"]),
    "체스2": ("Gold-Silver Chess Set.jpg", ["체스판"]),
    "체스3": ("CHESS GAME M vs K.jpg", ["체스판"]),
    "분수1": ("Point Fountain, 2024-09-11.jpg", ["분수"]),
    "분수2": ("Geschwister-Scholl-Platz fountain 2015.jpg", ["분수"]),
    "분수3": ("Fountain show.jpg", ["분수"]),
    "소방차1": ("KME fire truck.jpg", ["소방차"]),
    "소방차2": ("Fire truck in Tokyo.jpg", ["소방차"]),
    "소방차3": ("Fire truck at Maïdo reunion.jpg", ["소방차"]),
    "전차1": ("Moscow tram 5142 2004-02 71-608K Novogireyevo tram stop.jpg", ["노면 전차"]),
    "전차2": ("Moscow, Paveletskaya Square tram triangle, Oct 2025 08.jpg", ["노면 전차"]),
    "전차3": ("Tram depot in Kawęczyńska Street in Warsaw.jpg", ["노면 전차"]),
    "공작1": ("Male Peafowl (Peacock) at China National GeneBank, Shenzhen.jpg", ["공작새"]),
    "공작2": ("Peacock MET 201939.jpg", ["공작새"]),
    "배1": ("Boats in harbor - Picton, NZ - DSC00341.jpg", ["항구에 묶인 배"]),
    "배2": ("2006 July 24, Harbor near Athens 14.jpg", ["항구에 묶인 배"]),
    "배3": ("Marblehead Massachusetts harbor scene boats and water.JPG", ["항구에 묶인 배"]),
    # 사이를 채우는 것
    "초가": ("Goat haven.jpg", []),
    "통로": ("High Trestle Trail Bridge, Madrid, Iowa, United States (Unsplash F9o7u-CnDJk).jpg", []),
    "자국": base.PHOTOS["자국"], "턱뼈": base.PHOTOS["턱뼈"], "눈길": base.PHOTOS["눈길"],
}

VIDEOS: dict[str, tuple[list[tuple[str, int]], list]] = {
    "VID_0801.mp4": ([("자국", 20), ("풍차1", 9), ("초가", 6), ("튤립1", 9), ("눈길", 45)], []),
    "VID_0802.mp4": ([("통로", 15), ("트랙터1", 9), ("자국", 8), ("풍차3", 9), ("초가", 8), ("나비1", 9), ("턱뼈", 50)], []),
    "VID_0803.mp4": ([("눈길", 25), ("목마관람차", 12), ("턱뼈", 30)], []),
    "VID_0804.mp4": ([("초가", 30), ("서핑1", 9), ("통로", 5), ("거북1", 9), ("자국", 5), ("배1", 9), ("눈길", 40)], []),
    "VID_0805.mp4": ([("바이올린1", 12), ("자국", 10), ("체스1", 12), ("통로", 50), ("바이올린1", 9)], []),
    "VID_0806.mp4": ([("턱뼈", 12), ("보드3", 9), ("눈길", 10), ("빵1", 9), ("초가", 10), ("분수1", 9), ("자국", 60)], []),
    "VID_0807.mp4": ([("통로", 35), ("소방차1", 10), ("전차1", 10), ("턱뼈", 40)], []),
    "VID_0808.mp4": ([("초가", 10), ("공작1", 9), ("통로", 12), ("나비2", 9), ("눈길", 50)], []),
    "VID_0809.mp4": ([("분수2", 9), ("자국", 6), ("목마2", 9), ("턱뼈", 6), ("바이올린2", 9), ("초가", 70), ("목마2", 9), ("통로", 20)], []),
    "VID_0810.mp4": ([("눈길", 30), ("빵2", 24), ("자국", 60)],
                     [(5, "안녕하세요. 오늘은 가게 문을 조금 일찍 열었습니다.", []),
                      (36, "천연 발효종은 하루에 한 번 밀가루와 물을 섞어 줘야 살아 있습니다.", ["천연 발효종"]),
                      (80, "그럼 내일 또 뵙겠습니다.", [])]),
    "VID_0811.mp4": ([("초가", 30), ("바이올린3", 24), ("통로", 50)],
                     [(4, "레슨을 다시 시작한 지 석 달이 됐어요.", []),
                      (35, "활 털은 일 년에 한 번 새것으로 갈아 주는 게 좋습니다.", ["활 털"]),
                      (75, "이제 저녁 준비를 하러 가야겠네요.", [])]),
    # 한 가지만 나오는 것
    "VID_0821.mp4": ([("풍차2", 40), ("통로", 20)], []),
    "VID_0822.mp4": ([("자국", 15), ("튤립2", 40)], []),
    "VID_0823.mp4": ([("트랙터2", 30), ("턱뼈", 20), ("트랙터3", 20)], []),
    "VID_0824.mp4": ([("목마1", 45), ("눈길", 20)], []),
    "VID_0825.mp4": ([("초가", 20), ("관람차1", 40)], []),
    "VID_0826.mp4": ([("서핑2", 30), ("통로", 10), ("서핑3", 20)], []),
    "VID_0827.mp4": ([("눈길", 10), ("보드4", 40), ("자국", 10)], []),
    "VID_0828.mp4": ([("전차2", 50), ("초가", 15)], []),
    "VID_0829.mp4": ([("턱뼈", 15), ("거북2", 40)], []),
    "VID_0830.mp4": ([("바이올린2", 45), ("통로", 15)], []),
}
# 17분짜리. 열한 가지가 1분 넘게 떨어져 하나씩 나온다
LONG_VIDEO = ("VID_0850.mp4", [shot for n, name in enumerate(("풍차2", "전차3", "튤립4", "거북3", "빵3", "체스2", "소방차2", "관람차2", "보드1", "배2", "트랙터4"))
                               for shot in ((name, 16), (("초가", "자국", "턱뼈", "통로", "눈길")[n % 5], 76))])

SOUNDS: dict[str, tuple[float, list]] = {
    "새로운 녹음 71.m4a": (80, [
        (3, "윗집 층간 소음 때문에 관리실에 한 번 더 말씀드렸어요.", ["층간 소음"]),
        (16, "그리고 승강기 점검은 이번 주 목요일 오전이라고 하네요.", ["승강기 점검"]),
        (50, "네, 들어가세요.", [])]),
    "새로운 녹음 72.m4a": (100, [
        (4, "답례품은 수건으로 하기로 했어. 백 개면 되겠지?", ["답례품"]),
        (19, "사회자는 사촌 형이 맡아 준대.", ["사회자"]),
        (60, "응, 나머지는 만나서 얘기하자.", [])]),
    "새로운 녹음 73.m4a": (110, [
        (5, "중고차 시세는 작년보다 백만 원쯤 내렸대.", ["중고차 시세"]),
        (22, "참, 운전면허 갱신은 경찰서에서도 된다더라.", ["운전면허 갱신"]),
        (70, "알았어. 조심히 와.", [])]),
    "새로운 녹음 74.m4a": (150, [
        (5, "사랑니를 뽑고 나서는 빨대를 쓰지 말래.", ["사랑니"]),
        (40, "창문 좀 닫아 줄래?", []),
        (100, "도시가스 요금은 자동이체로 바꿔 놨어.", ["도시가스 요금"])]),
    "새로운 녹음 75.m4a": (70, [(5, "중고차 시세가 너무 들쭉날쭉해서 모르겠어.", ["중고차 시세"]), (30, "일단 밥부터 먹자.", [])]),
    "새로운 녹음 76.m4a": (70, [(5, "층간 소음으로 또 싸울 뻔했어.", ["층간 소음"]), (30, "우산 챙겨 가.", [])]),
}
# 실제 녹음: 이름 → (원본, 시작, 끝, {키워드: 그 말}). '?'가 붙은 것은 그렇다고도 아니라고도 할 수 있다
SPEECHES: dict[str, tuple[str, float, float, dict[str, str]]] = {
    "녹음/새로운 녹음 81.m4a": ("회의_업무", 0.0, 1361.0, {"막걸리": "막걸리", "김치찌개": "김치찌개", "판소리": "판소리", "사물놀이": "사물놀이", "홍삼": "홍삼", "비빔밥": "비빔밥",
                                                          "새벽 배송": "새벽 배송", "한복": "한복", "갈비탕": "갈비탕", "떡볶이": "떡볶이"}),
    "녹음/새로운 녹음 82.m4a": ("병원_기록", 0.0, 565.0, {"기침": "기침", "기침?": "[Pp]neumonia", "모발": "모발"}),
    "영상/lec_0801.mp4": ("회의_개발", 0.0, 1212.0, {"memory leak": "memory leak", "race condition": "race condition", "feature flag": "feature flag",
                                                   "feature flag?": "feature toggle", "hotfix": "hotfix"}),
}
SLIDES = ["지난주 정리", "이번 주 할 일", "화면 바꾸기", "느린 곳", "고칠 것 1", "고칠 것 2", "시험 결과", "일정", "맡은 사람", "질문", "다음 모임", "덧붙임"]

PICTURES: dict[str, list[str]] = {
    "IMG_5001.jpg": ["목마관람차"], "IMG_5002.jpg": ["트랙터1", "튤립3"], "IMG_5003.jpg": ["체스3", "공작1"], "IMG_5004.jpg": ["소방차3", "보드2"],
    "IMG_5005.jpg": ["거북2", "전차2"],
    "IMG_5011.jpg": ["풍차3"], "IMG_5012.jpg": ["나비3"], "IMG_5013.jpg": ["관람차3"], "IMG_5014.jpg": ["서핑3"], "IMG_5015.jpg": ["빵1"],
    "IMG_5016.jpg": ["분수3"], "IMG_5017.jpg": ["배3"], "IMG_5018.jpg": ["트랙터3"], "IMG_5019.jpg": ["공작2"], "IMG_5020.jpg": ["목마3"]}

DOCS: dict[str, tuple[object, list[str]]] = {
    "메모/0803.md": ("# 주말 농장\n\n고추 모종은 사십 센티미터씩 띄워서 심고 지지대를 세운다.\n\n상추 씨는 흙을 아주 얇게 덮는다. 사흘 동안 마르지 않게 한다.\n", ["고추 모종", "상추 씨"]),
    "메모/0809.txt": ("고추 모종 스무 개에 만 원. 다음 장날에 더 사기.\n", ["고추 모종"]),
    "문서/DW-30.pdf": ([["식기세척기 DW-30 안내", "", "그릇은 음식 찌꺼기를 털고 넣습니다."], ["세척 날개", "", "한 달에 한 번 빼서 구멍에 낀 것을 이쑤시개로 뺍니다."],
                      ["소금 통", "", "바닥의 뚜껑을 열고 굵은 소금을 가득 채웁니다."], ["배수 호스", "", "꺾이지 않게 놓습니다. 바닥에서 사십 센티미터보다 높이 겁니다."]],
                     ["세척 날개", "배수 호스"]),
    "문서/0815.docx": (["가을 모임 준비", "장기 자랑은 반마다 한 팀씩, 오 분을 넘기지 않는다. 상품은 세 등까지 준다.",
                      "기념 수건에는 학교 이름과 졸업한 해를 새긴다. 백이십 장을 맞춘다."], ["장기 자랑", "기념 수건"]),
    "메모/0822.txt": ("깍두기\n무를 두 센티미터로 썰어 소금에 한 시간 절인다. 새우젓 두 숟갈.\n\n수정과\n계피와 생강을 따로 끓여서 섞는다. 곶감은 먹기 전에 띄운다.\n", ["깍두기", "수정과"]),
    "메모/0823.txt": ("할머니가 주신 수정과 두 병. 냉장고 맨 아래 칸에 있음.\n", ["수정과"]),
    "사진/캡처/스크린샷 2026-08-25 184512.png": (("chat", [
        ("누나", "보조 바퀴는 언제 떼는 게 좋아?"), ("나", "일곱 살쯤? 헬멧은 꼭 씌우고"), ("누나", "그럼 주말에 공터로 가자"), ("나", "응 공구 챙겨 갈게")]), ["보조 바퀴", "헬멧"]),
    "사진/캡처/스크린샷 2026-08-29 090021.png": (("chat", [("민재", "헬멧 새로 샀다며"), ("나", "응 좀 무거워"), ("민재", "나도 하나 사야 하는데")]), ["헬멧"]),
}

STAFF = ["사장님", "민지 씨", "주말 알바", "새로 온 친구", "옆 가게 사장님", "단골 손님", "본사 직원", "청소 이모님"]
ITEMS = ["라테", "레몬차", "치즈케이크", "아메리카노", "샌드위치", "딸기 스무디", "스콘", "생강차", "쿠키", "바닐라 라테"]
WORKDAYS = ["아침에 {item}가 먼저 다 떨어졌다.", "{who}이 한 시간 늦게 왔다. 바쁘지 않아서 다행이었다.", "비가 와서 손님이 적었다. 컵을 모두 닦았다.", "점심에 단체 손님이 와서 정신이 없었다.",
            "{item}를 잘못 만들어 두 잔을 버렸다.", "우유가 세 통 남았다. 내일은 덜 주문한다.", "{who}과 자리를 다시 놓았다. 창가가 넓어졌다.", "카드 기계가 잠깐 멈췄다가 다시 됐다.",
            "화장실 휴지를 채웠다.", "{item}가 평소보다 두 배 팔렸다.", "음악이 너무 크다는 말을 들었다.", "쓰레기봉투를 열 장 샀다.", "{who}에게 마감하는 법을 알려 줬다.",
            "영업이 끝나고 바닥에 물청소를 했다.", "설탕과 빨대를 주문했다. 모레 온다.", "손님이 두고 간 지갑을 맡아 두었다가 돌려드렸다.", "냉동실 문이 덜 닫혀 있었다.",
            "{item} 값을 물어보는 전화가 세 번 왔다.", "유리컵 두 개가 깨졌다.", "날이 더워서 에어컨을 하루 종일 틀었다."]
# 일지에만 있는 것 (날짜 번호 → 글). 여러 달씩 떨어져 있다
WORKLOG = {41: ("제빙기가 얼음을 만들지 않는다. 기사님을 불렀다.", "제빙기"), 133: ("간판 불이 나가서 저녁에 사다리를 놓고 갈았다.", "간판"),
           262: ("위생 점검이 있었다. 지적받은 것 없이 끝났다.", "위생 점검"), 371: ("원두를 바꾸면서 메뉴판도 새로 찍었다.", "메뉴판")}
TERMS = ["관리사무소에 미리 알리고 확인을 받는다.", "어기면 먼저 말로 알리고, 되풀이하면 글로 알린다.", "입주자 대표 회의에서 정한 금액을 낸다.", "정한 시간은 아침 아홉 시부터 저녁 여섯 시까지이다.",
         "이 조항은 세 들어 사는 사람에게도 똑같이 적용한다.", "다툼이 생기면 관리 위원회가 사흘 안에 듣는다.", "바뀐 내용은 게시판과 승강기 안에 붙인다.", "부득이한 까닭이 있으면 달리 정할 수 있다.",
         "기록은 삼 년 동안 보관한다.", "서류는 관리사무소에서 받거나 누리집에서 내려받는다."]
CLAUSES = ["목적", "쓰는 말의 뜻", "적용하는 곳", "입주자의 권리", "입주자의 의무", "대표 회의", "선거", "임기", "관리비 내기", "연체", "장부 공개", "공사 신고", "인테리어 시간", "베란다", "택배 보관함",
           "자전거 보관대", "방문 차량", "전기차 충전", "주차 자리", "이사하는 날", "음식물 쓰레기", "재활용품", "큰 물건 버리기", "화단", "놀이터", "경로당", "독서실", "체육 시설", "옥상 출입", "지하 창고",
           "물탱크 청소", "소독", "반려동물", "담배", "소리와 떨림", "불이 났을 때", "비상벨", "현관 비밀번호", "카메라", "분실물", "광고지", "장터", "주민 행사", "위탁 관리", "직원", "예산", "감사", "부칙"]
LONG_DOCS = {"메모/가게일지.txt": [word for _, word in WORKLOG.values()], "문서/관리규약_개정안.pdf": ["택배 보관함", "음식물 쓰레기", "옥상 출입", "반려동물"]}


def worklog() -> str:
    rng, out, day = random.Random(31), [], date(2025, 3, 3)
    for n in range(480):
        said = [line.format(who=rng.choice(STAFF), item=rng.choice(ITEMS)) for line in rng.sample(WORKDAYS, 3)]
        if n in WORKLOG:
            said.insert(1, WORKLOG[n][0])
        when = day + timedelta(n)
        out.append(f"[{when.year}-{when.month:02d}-{when.day:02d}]\n{' '.join(said)}\n")
    return "\n".join(out)


def terms() -> list[list[str]]:
    rng = random.Random(37)
    return [[f"제{n + 1}조 ({name})", "", *rng.sample(TERMS, 4)] for n, name in enumerate(CLAUSES)]


def main() -> None:
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser()
    parser.add_argument("--sounds", type=Path, required=True)
    parser.add_argument("--times", action="store_true", help="정답 시각을 evals/keywords-ways-times.json에 적는다")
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
    order.SLIDES = SLIDES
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
            order.lecture(place(name), args.sounds, source, start, end)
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
    place("메모/가게일지.txt").write_text(worklog(), encoding="utf-8")
    write_pdf(place("문서/관리규약_개정안.pdf"), terms(), draw_page)
    times |= {name: dict.fromkeys(words) for name, words in LONG_DOCS.items()}
    print(f"keywords ways data -> {OUT}: {sum(p.is_file() for p in OUT.rglob('*'))} files")
    if args.times:
        rows = ",\n".join(f"  {json.dumps(name, ensure_ascii=False)}: {json.dumps(spans, ensure_ascii=False)}" for name, spans in sorted(times.items()))
        TIMES.write_text("{\n" + rows + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
