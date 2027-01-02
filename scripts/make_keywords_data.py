"""여러 가지를 쉼표로 나눠 찾기의 평가용 자료를 test_data_keywords/ 에 만든다 (7단계). 질문은 evals/keywords.json, 재는 것은 scripts/eval_keywords.py.

두세 가지가 서로 다른 때에, 또는 가까이 함께 나오는 영상과 녹음을 만든다. 무엇이 몇 초에 나오는지를 정해 놓고 그대로 이어 붙이므로 정답의
시각이 정확하다. 이 시각은 evals/keywords-times.json에 적는다(--times). 여러 가지가 함께 든 사진과 문서, 한 가지만 든 비슷한 파일도 섞는다.
- 사진은 Wikimedia Commons의 CC0(퍼블릭 도메인) 파일이고 교회 종소리도 같다. 출처는 PHOTOS와 BELLS. 처음 한 번 받는다.
- 글과 화면 캡처는 이 스크립트에 직접 쓴 것이고, 말소리는 Windows에 든 한국어 음성 합성이다.
- `--sounds`: 실제 사람이 읽은 녹음(FLEURS, CC BY 4.0). scripts/eval_transcripts.py가 만든 폴더의 '강연_상식.wav'에서 앞 16분을 쓴다.
- 자료, 질문, 채점 방법은 검색 결과를 보기 전에 정했다(2027-01-02). 결과를 보고 고치지 않았다.

usage: .venv\\Scripts\\python scripts\\make_keywords_data.py --sounds <폴더> [--times]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test_data_keywords"
WORK = ROOT / ".tmp" / "keywords"
TIMES = ROOT / "evals" / "keywords-times.json"
sys.path.insert(0, str(Path(__file__).parent))
from make_korean_data import BOLD, KOREAN, draw_page, fetch, write_docx, write_pdf, write_shot  # noqa: E402
from make_test_data import ffmpeg, read_wav, tts_wav, write_wav16  # noqa: E402

RATE = 16000

# 사진: 이름 → (Commons의 파일, 그 안에 보이는 것). '?'가 붙은 것은 보인다고도 아니라고도 할 수 있어 채점에서 뺀다.
PHOTOS: dict[str, tuple[str, list[str]]] = {
    "바다1": ("Ocean view - Mendocino Coast Botanical Gardens - DSC02145.JPG", ["바다"]),
    "바다2": ("Ocean coast at beach (Unsplash).jpg", ["바다"]),
    "바다3": ("Ocean waves drone view of Palm Coast beach.jpg", ["바다"]),
    "바다4": ("Northern coast Crete rocks waves detail.jpg", ["바다"]),
    "바다5": ("Ocean view - Mendocino Coast Botanical Gardens - DSC02120.JPG", ["바다"]),
    "개1": ("Dog at Nørre Vorupør Strand.jpg", ["강아지"]),
    "개2": ("Smithfield dog, NZ.jpg", ["강아지"]),
    "개3": ("Dog on dirt road.jpg", ["강아지"]),
    "개4": ("Dog in a muzzle.jpg", ["강아지"]),
    "개5": ("Picography-dog-yawning-1.jpg", ["강아지"]),
    "개바다": ("Dog in Chacachacare.jpg", ["강아지", "바다"]),
    "개눈산": ("Mixed-breed dogs in Serles.jpg", ["강아지", "눈 덮인 산"]),
    "케이크1": ("Tim Tams and Nuts on a Birthday Cake With Candles during her Anniversary.jpg", ["생일 케이크"]),
    "케이크2": ("Birthday cake..red.jpg", ["생일 케이크"]),
    "케이크3": ("Birthday Cake with Candles (Unsplash M20ylqCzSZw).jpg", ["생일 케이크"]),
    "케이크4": ("Birthday cake with seven candles.jpg", ["생일 케이크"]),
    "고양이1": ("Remy the Harvard Cat sleeping on a chair.jpg", ["자는 고양이"]),
    "고양이2": ("Cute-wildlife-pet-cat-sleeping-feline.jpg", ["자는 고양이"]),
    "기차1": ("Тепловоз ТЭМ2-1592 (TEM2-1592 diesel locomotive).jpg", ["기차"]),
    "기차2": ("Turistren Passenger train with steam locomotive no 85, 2007 - 4.jpg", ["기차"]),
    "기차3": ("Peru Rail train with diesel locomotive no 653 at Puno station in Peru 2010.jpg", ["기차"]),
    "기차4": ("Electric locomotive VL22m front.jpg", ["기차"]),
    "기차다리": ("JA1271 crossing the Otaki River.jpg", ["기차", "강 위의 다리"]),
    "다리1": ("Bir-Hakeim bridge, Paris 24 June 2021.jpg", ["강 위의 다리"]),
    "다리2": ("Pont Royal and Musée d'Orsay, Paris 10 July 2020.jpg", ["강 위의 다리"]),
    "불꽃1": ("Fireworks in Kuwait City (24244363641).jpg", ["불꽃놀이"]),
    "불꽃2": ("Fireworks on the closing night of BCF 2025.jpg", ["불꽃놀이"]),
    "불꽃다리": ("Fireworks of Korean New year's day eve.jpg", ["불꽃놀이", "강 위의 다리"]),
    "해바라기1": ("Sunflower Fields.jpg", ["해바라기"]),
    "해바라기2": ("Sunflower field in Harxheim, detail.jpg", ["해바라기"]),
    "자전거1": ("Electra Bike.JPG", ["자전거"]),
    "자전거2": ("Bicycles in a rack.jpg", ["자전거"]),
    "자전거3": ("Bicycles parked in Amsterdam.jpg", ["자전거"]),
    "자전거4": ("Fixed bollard bicycle stand.jpg", ["자전거"]),
    "자전거바다": ("Bicycle on Diamond Beach at sunrise, NSW.jpg", ["자전거", "바다"]),
    "눈산1": ("Snow-capped mountain range.jpg", ["눈 덮인 산"]),
    "눈산2": ("Imposing mountain under snow (Unsplash).jpg", ["눈 덮인 산"]),
    "피아노1": ("Young Chang grand pianos on the stage (2016-08-27 11.22.27 pxhere 1380087).jpg", ["피아노"]),
    "피아노2": ("Wurlitzer piano (2015-12-29 15.42.49 @pxhere 830485).jpg", ["피아노"]),
    "피아노3": ("Hupfeld piano played (2018-10-04 @pxhere 1546039).jpg", ["피아노"]),
    "피아노4": ("Kimball piano (2014-04-12 10.09.54 @pxhere 541901).jpg", ["피아노"]),
    "기타1": ("Ovation guitar detail.JPG", ["통기타"]),
    "기타2": ("Woman playing guitar on Douyin live broadcast.jpg", ["통기타"]),
    "풍선1": ("Toy Balloons, Helium Balloons in the sky.jpg", ["풍선"]),
    "풍선2": ("A many balloon.jpg", ["풍선"]),
    "축구1": ("Fujieda Football Stadium 20240922-2.jpg", ["축구장"]),
    "축구2": ("Football match at Sansiro Stadium in Bidibidi Refugee Settlement Zone One Village 10.jpg", ["축구장"]),
    "우산1": ("2427People with umbrellas.jpg", ["우산"]),
    "우산2": ("Umbrella (drawing).jpg", ["우산"]),
    "등대1": ("Belle Tout Lighthouse, June 2020 01.jpg", ["등대"]),
    "등대바다1": ("Lighthouse, harbor Saint-Martin-de-Ré, Ré island, Charente-Maritime, France.jpg", ["등대", "바다"]),
    "등대바다2": ("St Mary's Lighthouse at high tide.jpg", ["등대", "바다"]),
    "오로라1": ("Lofoten, Norway (Unsplash).jpg", ["오로라", "바다?"]),
    "텐트1": ("Hiking and camping between Esja and Thingvellir.jpg", ["텐트"]),
    "텐트2": ("Orange tent on reindeer moss field.jpg", ["텐트"]),
    "텐트3": ("August 2009, Tent in Daisetsuzan.jpg", ["텐트"]),
    "텐트4": ("Tente de sans-abri derrière l'auditorium de Lyon (mai 2019).jpg", ["텐트"]),
    "눈사람1": ("Moscow, tiny snowman, Jan 2026 04.jpg", ["눈사람"]),
    "눈사람2": ("Snowman quebec2026.jpg", ["눈사람"]),
    "과일1": ("Bangkok fruit stall.jpg", ["과일 가게"]),
    "과일2": ("Fruit stall at the Saúde street market, São Paulo.jpg", ["과일 가게"]),
    "단풍1": ("Autumn Forest Pathway with Fallen Leaves.jpg", ["단풍"]),
    "단풍2": ("Fall Leaves-Chugach-DW-004 (52502444629).jpg", ["단풍"]),
    "말1": ("Horse Field Grass Ear Middle.jpg", ["들판의 말"]),
    "말2": ("Field with horses on the Oak Trail.jpg", ["들판의 말"]),
    # 아무 질문에도 나오지 않는 것: 사이를 채운다
    "벚꽃": ("Yulong Snow Mountain, Lijiang, China (Unsplash).jpg", []),
    "버섯": ("Daxinganling snow mountain matsutake mushrooms.jpg", []),
    "자국": ("Car tire tracks in snow under sodium light.jpg", []),
    "거리": ("Cars parked on bicycle lanes in Shibuya-ku.jpg", ["자전거?"]),
    "턱뼈": ("Cranium - mandibula (dental bridge, dentistry).jpg", []),
    "눈길": ("Snow-covered 25e Rue in winter, Quebec City.jpg", []),
}
BELLS = "Zajeci zvony kostel 2025.ogg"      # 18.7초
BELL_SECONDS = 18.7

# 영상: (장면, 초)를 이은 것. 소리는 [(시작 초, 말, 그 말에 든 것)]. 말이 "종"이면 교회 종소리.
# 한 질문에 답하는 장면들의 사이는 0, 5, 10, 20, 40, 90초로 여러 가지다.
VIDEOS: dict[str, tuple[list[tuple[str, int]], list[tuple[float, str, list[str]]]]] = {
    "VID_0501.mp4": ([("거리", 30), ("바다1", 9), ("개1", 9), ("케이크1", 9), ("벚꽃", 40), ("바다2", 12), ("자국", 40)], []),
    "VID_0502.mp4": ([("바다3", 20), ("등대바다2", 12), ("버섯", 20), ("바다4", 20), ("눈길", 30)], []),
    "VID_0503.mp4": ([("케이크2", 12), ("풍선2", 12), ("벚꽃", 20), ("케이크4", 12), ("턱뼈", 20)], []),
    "VID_0504.mp4": ([("개2", 12), ("단풍2", 12), ("개3", 12), ("자국", 30), ("단풍1", 12)], []),
    "VID_0505.mp4": ([("눈길", 24), ("기차1", 9), ("벚꽃", 5), ("다리1", 9), ("버섯", 5), ("불꽃1", 9), ("자국", 60), ("기차3", 9)], []),
    "VID_0506.mp4": ([("자국", 30), ("기차2", 9), ("눈길", 10), ("눈산1", 9), ("턱뼈", 10), ("텐트1", 9), ("벚꽃", 45)], []),
    "VID_0507.mp4": ([("해바라기1", 9), ("눈길", 20), ("자전거1", 9), ("턱뼈", 20), ("바다4", 9), ("버섯", 60), ("해바라기2", 9)], []),
    "VID_0508.mp4": ([("피아노1", 9), ("버섯", 40), ("기타1", 9), ("벚꽃", 40), ("풍선1", 9), ("눈길", 30)], []),
    "VID_0509.mp4": ([("축구1", 12), ("자국", 45), ("턱뼈", 45), ("우산1", 12), ("눈길", 20)], []),
    "VID_0510.mp4": ([("벚꽃", 20), ("고양이1", 12), ("피아노2", 12), ("버섯", 30), ("축구2", 12)], []),
    "VID_0511.mp4": ([("눈길", 18), ("등대1", 9), ("버섯", 5), ("오로라1", 9), ("자국", 5), ("텐트2", 9), ("벚꽃", 40)], []),
    "VID_0512.mp4": ([("버섯", 15), ("눈사람1", 9), ("벚꽃", 10), ("개4", 9), ("턱뼈", 40), ("눈사람2", 9)], []),
    "VID_0513.mp4": ([("과일1", 9), ("턱뼈", 6), ("자전거2", 9), ("버섯", 6), ("우산2", 9), ("벚꽃", 6), ("다리2", 9), ("자국", 30)], []),
    "VID_0514.mp4": ([("벚꽃", 60), ("단풍1", 12), ("자국", 120), ("말1", 12), ("턱뼈", 150), ("단풍2", 9), ("눈길", 5), ("말2", 9), ("버섯", 5),
                      ("기타2", 9), ("벚꽃", 120), ("기타1", 12), ("자국", 60)], []),
    "VID_0515.mp4": ([("등대1", 12), ("자국", 60), ("자전거4", 12), ("버섯", 75), ("자전거3", 9), ("벚꽃", 5), ("등대바다1", 9), ("눈길", 60),
                      ("자전거1", 12)], []),
    "VID_0516.mp4": ([("벚꽃", 40), ("텐트3", 24), ("턱뼈", 60)],
                     [(6, "안녕하세요. 오늘도 영상을 보러 와 주셔서 고맙습니다.", []),
                      (48, "밤에는 전화기가 금방 꺼지니까 보조 배터리를 두 개는 꼭 챙기세요.", ["보조 배터리"]),
                      (90, "그럼 다음 시간에는 아침밥 만드는 방법을 보여 드리겠습니다.", [])]),
    "VID_0517.mp4": ([("자국", 30), ("피아노4", 24), ("벚꽃", 50)],
                     [(5, "이사한 지 벌써 한 달이 지났네요.", []),
                      (36, "조율 비용은 한 번에 십이만 원이고, 일 년에 한 번이면 충분하다고 합니다.", ["조율 비용"]),
                      (70, "다음에는 커튼을 고르러 가 보려고 합니다.", [])]),
    "VID_0518.mp4": ([("버섯", 30), ("자전거1", 24), ("자국", 80)],
                     [(34, "브레이크 패드가 다 닳아서 새것으로 갈았습니다.", ["브레이크 패드"]),
                      (60, "종", ["교회 종소리"]),
                      (100, "이제 저녁을 먹으러 들어가겠습니다.", [])]),
}

# 녹음: [(시작 초, 말, 그 말에 든 것)]
SOUNDS: dict[str, tuple[float, list[tuple[float, str, list[str]]]]] = {
    "새로운 녹음 31.m4a": (110, [
        (2, "종", ["교회 종소리"]),
        (26, "여보, 내일 아침 열 시에 치과 예약 있는 거 잊지 마. 끝나고 약국도 들르고.", ["치과 예약"]),
        (45, "저녁은 냉장고에 있는 국 데워 먹으면 돼.", []),
        (80, "나는 조금 늦을 것 같아. 먼저 자고 있어.", [])]),
    "새로운 녹음 32.m4a": (150, [
        (3, "여보세요. 네, 집주인입니다. 말씀하세요.", []),
        (12, "보증금은 나가시는 날 오전에 바로 돌려 드리겠습니다.", ["보증금"]),
        (22, "그리고 에어컨 수리는 제가 다음 주에 기사님을 불러서 해 놓겠습니다.", ["에어컨 수리"]),
        (34, "이사 날짜는 이월 십사일로 알고 있으면 될까요?", ["이사 날짜"]),
        (60, "관리실에는 제가 미리 말해 두겠습니다.", []),
        (120, "네, 그럼 그날 뵙겠습니다. 들어가세요.", [])]),
    "새로운 녹음 33.m4a": (210, [
        (4, "이번 기말 시험 범위는 오 장부터 구 장까지입니다. 팔 장은 빼고 공부하세요.", ["시험 범위"]),
        (30, "창가에 앉은 학생은 창문 좀 닫아 줄래요?", []),
        (60, "장학금을 신청할 사람은 금요일까지 과사무실에 서류를 내야 합니다.", ["장학금"]),
        (90, "지난번 숙제는 대체로 잘했어요.", []),
        (150, "기숙사 신청은 인터넷으로만 받는다고 합니다. 늦지 않게 하세요.", ["기숙사 신청"]),
        (180, "오늘은 여기까지 하겠습니다.", [])]),
    "새로운 녹음 34.m4a": (60, [
        (3, "장학금 면접은 다음 주 수요일이래. 정장을 입어야 하나?", ["장학금"]),
        (30, "아무튼 밥부터 먹으러 가자.", [])]),
}
LECTURE = ("새로운 녹음 35.m4a", "강연_상식", 960.0, {"호랑이": "호랑이", "백신": "백신", "오로라": "오로라", "홍콩": "홍콩", "보물 지도": "보물 ?지도",
                                             "바티칸": "바티칸"})

# 사진 한 장이 파일 하나
PICTURES = {"IMG_3001.jpg": "개바다", "IMG_3002.jpg": "개눈산", "IMG_3003.jpg": "자전거바다", "IMG_3004.jpg": "기차다리", "IMG_3005.jpg": "불꽃다리",
            "IMG_3011.jpg": "바다5", "IMG_3012.jpg": "개5", "IMG_3013.jpg": "케이크3", "IMG_3014.jpg": "자전거3", "IMG_3015.jpg": "기차4",
            "IMG_3016.jpg": "불꽃2", "IMG_3017.jpg": "눈산2", "IMG_3018.jpg": "고양이2", "IMG_3019.jpg": "피아노3", "IMG_3020.jpg": "텐트4"}

DOCS: dict[str, tuple[object, list[str]]] = {
    "메모/0412.md": ("""# 제주 2박 3일

## 첫째 날
공항에서 바로 빌린 차를 받는다. 숙소 체크인은 오후 3시부터라서 그 전에 점심을 먹고 시장을 구경한다.

## 둘째 날
아침 9시 반에 우도로 들어가는 배를 탄다. 우도 배편은 바람이 세면 그날 아침에 끊기니 전화로 물어보고 간다. 섬에서는 걸어서 한 바퀴.

## 셋째 날
렌터카 반납은 낮 12시까지. 기름은 가득 채워서 돌려준다. 공항까지는 셔틀버스로 5분.
""", ["숙소 체크인", "우도 배편", "렌터카 반납"]),
    "메모/0420.md": ("# 출장\n\n부산 숙소 체크인 오후 4시. 회의 자료는 전날 메일로 보낸다. 아침 식사는 포함되어 있지 않다.\n", ["숙소 체크인"]),
    "메모/0502.txt": ("렌터카 반납할 때 확인할 것\n\n- 옆면에 긁힌 곳 사진\n- 주유 눈금\n- 하이패스 카드 빼기\n", ["렌터카 반납"]),
    "문서/HX-200.pdf": ([
        ["공기 정화 장치 HX-200 사용 설명서", "", "처음 쓰기 전에 이 책을 끝까지 읽어 주세요.", "벽에서 30cm 넘게 떨어진 평평한 곳에 놓습니다.",
         "전원 선을 꽂으면 앞쪽 불이 세 번 깜박입니다."],
        ["필터 청소", "", "앞판을 당겨 열고 필터를 꺼냅니다. 2주에 한 번 진공 청소기로 먼지를 빨아들이세요.",
         "물로 씻으면 종이가 상해 쓸 수 없게 됩니다.", "6개월이 지나면 새것으로 바꾸세요."],
        ["바람 세기", "", "가운데 단추를 누를 때마다 약하게, 보통, 세게로 바뀝니다.", "잠잘 때는 달 모양 단추를 누르면 불이 꺼지고 조용해집니다."],
        ["오류 코드", "", "E1: 앞판이 열려 있습니다. 딸깍 소리가 날 때까지 닫으세요.", "E3: 먼지를 재는 부분이 더럽습니다. 마른 면봉으로 닦으세요.",
         "E7: 모터가 멈췄습니다. 전원을 뽑고 고객 센터로 전화하세요."],
        ["버리는 방법", "", "주민센터에서 스티커를 사서 붙인 뒤 내놓거나, 새 제품을 살 때 가져가 달라고 하세요."],
        ["보증 기간", "", "산 날부터 2년 동안 무료로 고쳐 드립니다. 영수증을 보관하세요.", "떨어뜨려 깨진 것은 돈을 받습니다."]],
        ["필터 청소", "오류 코드", "보증 기간"]),
    "문서/세탁기.pdf": ([["드럼 세탁기 안내", "", "통 안쪽은 한 달에 한 번 뜨거운 물로 헹굽니다.", "문이 열리지 않으면 10분 기다리세요."],
                     ["보증 기간", "", "제품은 1년, 모터는 10년입니다.", "이사하다 고장 난 것은 보증하지 않습니다."]], ["보증 기간"]),
    "문서/준비_0530.docx": ([
        "5월 30일 준비할 것", "두 달 전", "청첩장은 300장을 찍는다. 시안은 흰 바탕에 금색 글씨로 하고, 부모님 이름의 한자를 다시 확인한다.",
        "한 달 전", "축가는 대학 동아리 후배 두 명이 부르기로 했다. 반주 음원은 식장에 미리 보낸다.",
        "일주일 전", "하객 식사는 뷔페로 280명. 아이 의자 여섯 개를 부탁한다. 주차권은 두 시간짜리로 받는다."], ["청첩장", "축가", "하객 식사"]),
    "문서/견적_0611.docx": (["인쇄 견적", "청첩장 300장, 봉투 포함 27만 원. 금박은 장당 200원을 더 받습니다.", "시안을 확정한 뒤 닷새 안에 보냅니다."], ["청첩장"]),
    "사진/캡처/스크린샷 2026-04-25 113002.png": (("chat", [
        ("하준", "내일 공원 몇 시에 모여?"), ("나", "11시 정문 앞 ㅎㅎ"), ("서윤", "김밥은 내가 열 줄 싸 갈게"), ("하준", "그럼 난 돗자리 두 장"),
        ("나", "음료수랑 과자는 내가 살게"), ("서윤", "비 오면 우리 집으로!")]), ["김밥", "돗자리"]),
    "사진/캡처/스크린샷 2026-05-02 080911.png": (("chat", [
        ("엄마", "김밥 싸 놨으니까 가져가"), ("나", "네 고맙습니다"), ("엄마", "저녁은 몇 시에 와?"), ("나", "여덟 시쯤요")]), ["김밥"]),
    "메모/0618.txt": ("총무 일 넘겨주기\n\n회식 장소는 회사에서 걸어서 10분 안쪽, 20명이 한 방에 들어가는 곳으로 잡는다. 사흘 전에는 꼭 예약한다.\n\n"
                    "법인 카드는 재무팀 서랍에 있다. 쓰고 나면 그날 안에 영수증을 사진으로 올린다. 밤 11시가 넘으면 결제가 막힌다.\n\n"
                    "생일인 사람이 있으면 만 원짜리 상품권을 준다.\n", ["회식 장소", "법인 카드"]),
    "메모/0625.txt": ("법인 카드 한도를 한 달 200만 원에서 300만 원으로 올려 달라고 신청함. 팀장님 결재 기다리는 중.\n", ["법인 카드"]),
}

Spans = dict[str, list[list[float]]]


def add(spans: Spans, words: list[str], start: float, end: float) -> None:
    for word in words:
        kept = spans.setdefault(word, [])
        if kept and abs(kept[-1][1] - start) < .01:
            kept[-1][1] = round(end, 1)
        else:
            kept.append([round(start, 1), round(end, 1)])


def voice(lines: list[tuple[float, str, list[str]]], seconds: float, name: str) -> tuple[object, Spans]:
    """말과 종소리를 정한 시각에 놓은 소리와, 무엇이 언제 들리는지."""
    import numpy as np

    rng = np.random.default_rng(len(name) + int(seconds))
    out, spans = rng.normal(0, 60, int(seconds * RATE)), {}
    for n, (start, text, words) in enumerate(lines):
        made = WORK / f"{name}-{n}.wav"
        if text == "종":
            ffmpeg("-i", str(WORK / BELLS), "-ac", "1", "-ar", str(RATE), str(made))
        else:
            tts_wav(text, "ko-KR", made)
        samples = read_wav(made).astype(float)
        samples *= (9000 if text == "종" else 12000) / max(abs(samples).max(), 1)
        at = int(start * RATE)
        end = at + len(samples)
        following = lines[n + 1][0] if n + 1 < len(lines) else seconds
        assert end <= following * RATE, f"{name}: {text[:12]}이(가) 다음 말과 겹칩니다 ({end / RATE:.1f}초)"
        out[at:end] += samples
        add(spans, words, start, end / RATE)
    return np.clip(out, -32768, 32767), spans


def video(path: Path, shots: list[tuple[str, int]], lines: list[tuple[float, str, list[str]]]) -> Spans:
    spans: Spans = {}
    at, listing = 0.0, []
    for name, seconds in shots:
        add(spans, PHOTOS[name][1], at, at + seconds)
        listing += [f"file '{(WORK / 'frames' / f'{name}.jpg').as_posix()}'", f"duration {seconds}"]
        at += seconds
    (WORK / f"{path.stem}.txt").write_text("\n".join([*listing, listing[-2]]) + "\n", encoding="utf-8")
    sound = ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono"]
    if lines:
        samples, said = voice(lines, at, path.stem)
        write_wav16(samples, WORK / f"{path.stem}.wav")
        sound = ["-i", str(WORK / f"{path.stem}.wav")]
        spans |= said
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(WORK / f"{path.stem}.txt"), *sound, "-vf", "fps=10,format=yuv420p", "-threads", "2",
           "-c:v", "mpeg4", "-q:v", "4", "-c:a", "aac", "-b:a", "64k", "-t", str(at), str(path))
    return spans


def main() -> None:
    from PIL import Image, ImageOps

    parser = argparse.ArgumentParser()
    parser.add_argument("--sounds", type=Path, required=True)
    parser.add_argument("--times", action="store_true", help="정답 시각을 evals/keywords-times.json에 적는다")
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

    fetch(BELLS, WORK / BELLS, None)
    for name, (title, _) in PHOTOS.items():
        kept = WORK / "photos" / f"{name}.jpg"
        fetch(title, kept)
        ImageOps.pad(ImageOps.exif_transpose(Image.open(kept)).convert("RGB"), (960, 540)).save(WORK / "frames" / f"{name}.jpg", quality=92)
    times: dict[str, Spans | dict[str, None]] = {}
    with ThreadPoolExecutor(3) as pool:
        made = {name: pool.submit(video, place("영상/" + name), *plan) for name, plan in VIDEOS.items()}
        times |= {"영상/" + name: work.result() for name, work in made.items()}
    for name, (seconds, lines) in SOUNDS.items():
        samples, times["녹음/" + name] = voice(lines, seconds, Path(name).stem)
        write_wav16(samples, WORK / "sound.wav")
        ffmpeg("-i", str(WORK / "sound.wav"), "-c:a", "aac", "-b:a", "64k", str(place("녹음/" + name)))
    name, source, seconds, words = LECTURE
    ffmpeg("-t", str(seconds), "-i", str(args.sounds / f"{source}.wav"), "-c:a", "aac", "-b:a", "64k", str(place("녹음/" + name)))
    lines = [line for line in json.loads((args.sounds / "truth.json").read_text(encoding="utf-8"))[source] if line["end"] <= seconds]
    times["녹음/" + name] = {word: [[round(line["start"], 1), round(line["end"], 1)] for line in lines if re.search(said, line["text"])]
                           for word, said in words.items()}
    for name, photo in PICTURES.items():
        place("사진/" + name).write_bytes((WORK / "photos" / f"{photo}.jpg").read_bytes())
        times["사진/" + name] = dict.fromkeys(PHOTOS[photo][1])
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
    print(f"keywords data -> {OUT}: {sum(p.is_file() for p in OUT.rglob('*'))} files")
    if args.times:
        rows = ",\n".join(f"  {json.dumps(name, ensure_ascii=False)}: {json.dumps(spans, ensure_ascii=False)}" for name, spans in sorted(times.items()))
        TIMES.write_text("{\n" + rows + "\n}\n", encoding="utf-8")


if __name__ == "__main__":
    main()
