"""한국어 검색 평가용 자료를 test_data_korean/ 에 만든다 (4단계). 질문은 evals/korean.json, 재는 것은 scripts/eval_korean.py.

대학생과 직장인이 한 PC에 둘 만한 것을 섞었다: 과제와 강의 자료, 계약서, 안내문, 영수증, 회의록, 사진, 화면 캡처, 강의 영상, 녹음.
- 글, 화면 캡처, 슬라이드, 영수증은 모두 이 스크립트에 직접 쓴 것이다. 나오는 사람, 회사, 번호는 지어낸 것이다.
- 녹음과 영상의 말소리는 Windows에 든 한국어 음성 합성으로 읽은 것이다(실제 사람의 말보다 또렷하다).
- 사진과 짧은 영상은 Wikimedia Commons의 CC0(퍼블릭 도메인) 파일이다. 출처는 PHOTOS와 CLIPS에 있고 처음 한 번 받는다.
- 자료와 질문은 검색 결과를 보기 전에 정했다(2027-01-01). 결과를 보고 고치지 않았다.
여러 번 실행해도 같은 내용이 나온다. test_data_korean/ 밖에는 임시 파일(.tmp/korean)만 쓴다.

usage: .venv\\Scripts\\python scripts\\make_korean_data.py
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "test_data_korean"
WORK = ROOT / ".tmp" / "korean"
sys.path.insert(0, str(Path(__file__).parent))
from make_test_data import ffmpeg, read_wav, tts_wav, write_wav16  # noqa: E402  (만드는 도구만 다시 쓴다)

KOREAN = "C:/Windows/Fonts/malgun.ttf"
BOLD = "C:/Windows/Fonts/malgunbd.ttf"

# Wikimedia Commons, 모두 CC0. 가로 1280점으로 줄인 것을 받는다. 파일 이름은 휴대폰이 붙이는 모양으로 바꿔 내용을 알 수 없게 한다.
PHOTOS = {
    "IMG_2011.jpg": "Cat Sleeping on Keyboard.jpg",
    "IMG_2034.jpg": "Cyprus Cat Sleeping.jpg",
    "IMG_2102.jpg": "Icing around Cherry Topping on a Birthday Cake with Candles.jpg",
    "IMG_2140.jpg": "Korea University Station sign.jpg",
    "IMG_2177.jpg": "Sun shine subway station 20190129 170142 01.jpg",
    "IMG_2203.jpg": "Camping tent on tarp.jpg",
    "IMG_2218.jpg": "Tents at Ullu-Tau alpine camp.jpg",
    "IMG_2260.jpg": "Fireworks display at night.jpg",
    "IMG_2305.jpg": "Sunset Beach Geraldton.jpg",
    "IMG_2321.jpg": "Children making sandcastles on Rossbeigh Beach, County Kerry, Ireland 01.jpg",
    "IMG_2330.jpg": "Sandcastle on the beach of Ahlbeck.JPG",
}
CLIPS = {"VID_0312.webm": "Milchkochen.webm", "VID_0340.webm": "Cooking Chicken and Rice.webm"}

# 글 파일. 경로 → 본문


TEXTS: dict[str, str] = {}

TEXTS["학교/2학기/조모임_0928.md"] = """# 9/28 모임

참석: 지우, 현서, 민재, 도윤 (소연 결석 - 아르바이트)

- 주제는 '동네 서점이 살아남는 방법'으로 확정
- 인터뷰는 서점 두 곳. 섭외는 현서가 이번 주 안에
- 설문 문항은 지우가 초안을 쓰고 단톡방에서 같이 고치기
- 슬라이드는 도윤, 앞에 나가서 말하는 건 민재가 맡기로 함. 질의응답은 지우가 도와준다
- 다음에는 10/5 저녁 7시 중앙도서관 스터디룸 3번

소연한테 오늘 정한 것 알려 주기 (지우)
"""

TEXTS["학교/2학기/조모임_1005.md"] = """# 10/5 모임

참석: 전원

- 인터뷰 한 곳은 완료, 다른 한 곳은 사장님이 바빠서 다음 주로 미룸
- 설문은 지금까지 61명. 목표는 100명
- 그래프는 막대로 통일하고 색은 두 가지만 쓰기
- 중간 점검 보고서 분량은 세 쪽, 금요일 밤 11시까지 제출
"""

TEXTS["학교/2학기/시험범위.txt"] = """중간고사 정리

미시경제: 1장~5장, 탄력성 계산 문제 꼭 나온다고 하심. 계산기 가져가도 됨
서양미술사: 르네상스부터 바로크까지, 작품 사진 보고 제목과 작가 쓰기 20개
통계: 교재 3, 4, 6장. 공식 종이 한 장 허용(손으로 쓴 것만)
교양영어: 범위 없음, 에세이 하나
"""

TEXTS["학교/2학기/독후감.txt"] = """'모모'를 다시 읽고

어릴 때는 회색 신사가 그냥 무서운 사람들이었다. 이번에 다시 읽으니 그 사람들이 하는 말이 내가 나한테 하는 말과 똑같았다.
친구와 밥을 먹는 한 시간, 창밖을 보는 십 분을 '아깝다'고 생각하기 시작하면 시간은 늘지 않고 하루가 얇아진다.
모모가 가진 재주는 특별한 것이 아니라 남의 말을 끝까지 듣는 것이었다. 이야기를 하다 보면 말하는 사람이 스스로 답을 찾는다.
나는 요즘 누구의 말을 끝까지 들었는지 떠올려 보았는데 잘 생각나지 않았다.
"""

TEXTS["학교/2학기/수강계획.md"] = """# 다음 학기에 들을 것

| 과목 | 학점 | 요일 |
|---|---|---|
| 데이터베이스 | 3 | 월수 |
| 운영체제 | 3 | 화목 |
| 글쓰기와 토론 | 2 | 금 |
| 테니스 | 1 | 금 오후 |

졸업까지 전공 21학점, 교양 6학점이 남았다. 운영체제를 못 잡으면 컴퓨터네트워크로 바꾸기.
"""

TEXTS["학교/2학기/교환학생.txt"] = """지원 동기 초안

저는 도시가 오래된 건물을 어떻게 다시 쓰는지에 관심이 있습니다. 2학년 때 인천 개항장 거리를 조사하면서 창고가 카페와 공연장으로
바뀌는 과정을 기록했고, 같은 일을 먼저 겪은 함부르크의 항구 창고 지구를 직접 보고 싶어졌습니다.
독일어는 B1까지 마쳤고 파견 전까지 B2를 목표로 하고 있습니다. 돌아온 뒤에는 두 도시를 비교한 글로 졸업 논문을 쓸 계획입니다.
"""

# 옛 메모장처럼 cp949로 저장한다
TEXTS["학교/2학기/exp3.txt"] = """실험 3 결과 정리

목적: 농도를 모르는 식초 속 아세트산의 농도를 구한다.
방법: 식초를 10배로 묽힌 용액 20 mL에 페놀프탈레인 두 방울을 넣고 0.1 M 수산화나트륨을 뷰렛으로 떨어뜨렸다.
      옅은 분홍색이 30초 넘게 사라지지 않을 때를 종말점으로 보았다.
측정: 1회 16.8 mL, 2회 16.6 mL, 3회 16.7 mL. 평균 16.7 mL
계산: 묽힌 용액 0.0835 M, 원래 식초 0.835 M. 표시된 값(산도 5%)과 비슷하다.
오차: 눈금을 읽는 눈높이, 첫 회에 뷰렛 끝의 공기 방울을 빼지 않은 것.
"""

TEXTS["회사/2026/답장_초안.txt"] = """안녕하세요, 김 과장님.

말씀하신 9월분 세금계산서는 공급받는 자의 상호가 예전 이름으로 들어가 있어 취소하고 다시 끊어 드렸습니다.
새 계산서의 승인번호는 메일 아래쪽에 적어 두었습니다. 이미 부가세 신고에 쓰셨다면 수정신고가 필요할 수 있으니 세무사님께 한번
확인해 주세요. 번거롭게 해 드려 죄송합니다.

다음 달부터는 바뀐 상호로 나가도록 저희 쪽 거래처 정보도 고쳐 두었습니다.
감사합니다.
"""

TEXTS["회사/2026/주간_38.md"] = """# 38주차

한 일
- 물류센터 재고 실사 지원 (화, 수)
- 반품 사유 분류표를 7개에서 4개로 줄임
- 신입 온보딩 자료 2장 검토

할 일
- 반품 분류 결과를 CS팀과 맞춰 보기
- 10월 프로모션 물량 예측
- 휴가자 업무 인수 (박 대리, 금요일까지)
"""

TEXTS["회사/2026/주간_39.md"] = """# 39주차

한 일
- 10월 프로모션 예측 1차: 평소의 1.8배로 잡음
- 포장재 단가 비교 세 곳
- CS팀과 반품 분류 기준 합의

막힌 것
- 창고 2층 승강기 고장으로 상하차가 하루 밀림. 수리 기사 방문은 다음 주 월요일
"""

TEXTS["회사/2026/워크숍.txt"] = """가을 워크숍 준비

장소: 가평 숲속 연수원 (1박 2일, 38명)
버스: 45인승 1대, 회사 앞 8시 30분 출발
방: 4인실 9개 + 2인실 1개
프로그램: 첫날 오후 부서 소개, 저녁 바비큐, 둘째 날 오전 산책 뒤 해산
준비물: 이름표, 구급상자, 블루투스 스피커, 비 올 때 쓸 실내 게임
채식하는 분 3명, 해산물 못 드시는 분 1명
"""

TEXTS["회사/2026/재택신청.txt"] = """재택근무 신청 방법

1. 전주 목요일까지 팀장에게 말하고 일정표에 '재택'으로 적는다.
2. 한 주에 이틀까지. 월요일 전체 회의가 있는 날은 사무실에 나온다.
3. 오전 9시 30분과 오후 5시에 메신저로 하고 있는 일을 짧게 남긴다.
4. 고객 정보가 든 파일은 집 컴퓨터에 내려받지 않는다.
"""

TEXTS["회사/2026/출장_부산.md"] = """# 부산 다녀온 것

- 10/13 거래처 두 곳 방문. 첫 곳은 포장 불량 사진을 직접 보여 주며 개선을 요청함. 11월 물량부터 완충재를 두 겹으로 넣기로 함
- 두 번째 곳은 담당자가 바뀜. 새 담당자에게 발주 절차를 다시 설명
- 비용: 왕복 기차 119,600원, 숙박 88,000원, 식비 41,500원
"""

TEXTS["집/메모/제주.md"] = """# 11월 제주 3박 4일

1일차: 낮 비행기, 렌터카 받고 애월 쪽 숙소. 저녁은 흑돼지
2일차: 새별오름 → 협재 바다 → 카페
3일차: 성산일출봉, 섭지코지. 날씨가 궂으면 야외는 포기하고 아쿠아리움이나 빛의 벙커로 바꾼다
4일차: 동문시장에서 선물 사고 저녁 비행기

렌터카 반납은 비행기 두 시간 전까지. 기름은 가득 채워서.
"""

TEXTS["집/메모/엄마가_알려준_것.txt"] = """소갈비 4인분

핏물은 찬물에 두 시간, 중간에 물을 두 번 갈아 준다.
양념: 간장 한 컵, 배 반 개 간 것, 양파 반 개 간 것, 다진 마늘 두 숟가락, 설탕 세 숟가락, 참기름 한 숟가락, 후추.
한 번 끓여 기름을 걷어 낸 고기에 양념의 3분의 2를 붓고 하룻밤 재운다.
다음 날 약한 불에 한 시간 반. 무와 당근은 마지막 40분에, 밤과 은행은 20분 남기고.
너무 짜면 물이 아니라 다시마 우린 물을 넣는다.
"""

TEXTS["집/메모/화분.txt"] = """몬스테라: 겉흙이 마르면 듬뿍, 여름엔 5일에 한 번 겨울엔 2주에 한 번. 해는 커튼 뒤로.
스투키: 한 달에 한 번. 겨울에는 거의 안 줘도 됨. 작년에 너무 자주 줘서 물렀다.
율마: 물을 좋아하고 바람 잘 드는 곳. 손으로 쓸어 주면 향이 난다.
봄에 셋 다 분갈이하기. 배양토 10L 남아 있음.
"""

TEXTS["집/메모/운동.md"] = """# 10주 달리기

1~2주: 2분 걷고 1분 뛰기 여덟 번
3~5주: 1분 걷고 3분 뛰기 여섯 번
6~8주: 쉬지 않고 20분
9~10주: 30분, 5km

무릎 바깥쪽이 아프면 하루 쉬고 얼음찜질. 신발은 작년 3월에 산 것이라 곧 바꿔야 한다.
"""

TEXTS["집/메모/초코.txt"] = """초코 병원 기록

2026-02-14 종합백신 5차 맞음. 집에 와서 하루 종일 잠만 잠
2026-03-14 광견병
2026-05-02 슬개골 2기라고 함. 미끄럽지 않게 거실에 매트 깔기, 살 빼기(지금 4.8kg, 목표 4.2kg)
2026-08-20 귀에 염증, 약 7일치
매달 1일 심장사상충 약
"""

TEXTS["집/메모/정비.txt"] = """차 손본 날

2026-01-09 엔진오일, 오일 필터 (52,300km)
2026-04-18 앞 타이어 두 짝 교체, 휠 얼라인먼트
2026-07-02 에어컨 냄새 나서 필터 갈고 송풍구 청소
2026-09-27 블랙박스 메모리 카드 교체, 와이퍼
다음: 60,000km 되면 미션오일
"""

TEXTS["집/메모/가계부_9월.md"] = """# 9월

| 항목 | 금액 |
|---|---|
| 월세·관리비 | 712,000 |
| 식비 | 468,300 |
| 교통 | 93,400 |
| 통신 | 58,000 |
| 경조사 | 150,000 |
| 기타 | 121,700 |

외식이 지난달보다 7만 원 늘었다. 배달 앱 지우기.
"""

TEXTS["집/메모/전세대출.txt"] = """은행에서 가져오라고 한 것

- 확정일자 받은 전세 계약서 원본
- 계약금 낸 이체 내역
- 주민등록등본, 가족관계증명서 (한 달 안에 뗀 것)
- 재직증명서, 작년 원천징수영수증
- 집주인 통장 사본

심사는 영업일로 5~7일. 잔금 치르는 날 3주 전에는 접수해야 한다고 함. 중도상환수수료는 없다고 했음.
"""

# 프로젝트 폴더 안에 함께 둔 보고서와 기록. 표지(package.json, requirements.txt)가 있는 폴더다.

TEXTS["작업/졸업작품/package.json"] = '{"name": "pot-dashboard", "version": "1.0.0", "scripts": {"start": "node server.js"}}\n'
TEXTS["작업/졸업작품/server.js"] = ("const http = require('http');\nlet last = {moisture: 0};\n"
                              "http.createServer((q, s) => s.end(JSON.stringify(last))).listen(3000);\n")
TEXTS["작업/졸업작품/README.md"] = """# pot-dashboard

센서 값을 보여 주는 화면.

```
npm install
npm start
```
"""
TEXTS["작업/졸업작품/node_modules/left-pad/README.md"] = "# left-pad\n\nString left pad. `npm install left-pad`\n"
TEXTS["작업/졸업작품/dist/index.html"] = "<!doctype html><html><head><title>pot</title></head><body><div id=app>불러오는 중</div></body></html>\n"
TEXTS["작업/분류과제/requirements.txt"] = "numpy==2.1.0\nscikit-learn==1.5.2\ntorch==2.5.0\n"
TEXTS["작업/분류과제/train.py"] = "import torch\n\n\ndef step(model, batch, optimizer):\n    loss = model(batch).loss\n    loss.backward()\n    optimizer.step()\n"
TEXTS["작업/분류과제/기록.md"] = """# 잎 병해 분류 실험

데이터: 토마토 잎 4종, 학습 3,200장 / 검증 400장

| 번호 | 바꾼 것 | 학습 정확도 | 검증 정확도 |
|---|---|---|---|
| 1 | 기본 | 99.1% | 81.3% |
| 2 | 드롭아웃 0.3 | 96.8% | 86.0% |
| 3 | 드롭아웃 0.3 + 좌우 뒤집기, 밝기 바꾸기 | 94.2% | 90.5% |
| 4 | 3번 + 학습률 절반 | 93.9% | 90.8% |

1번은 학습 자료를 외워 버렸다. 처음 보는 잎에서는 잎마름병과 점무늬병을 자주 헷갈린다.
3번부터 차이가 줄었고 4번은 거의 그대로라 3번으로 제출한다. 혼동 행렬은 표로 옮겨 두기.
"""

# HTML

HTML: dict[str, str] = {}
# </head>와 <body>를 생략한 글. HTML 표준이 허락하는 모양이고 오래된 게시판과 손으로 쓴 쪽에 흔하다.
HTML["학교/2학기/notice_1107.html"] = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>공지사항</title>
<style>td { padding: 4px }</style>
<h2>2027학년도 1학기 국가장학금 1차 신청 안내</h2>
<p>신청 기간은 11월 20일 오전 9시부터 12월 26일 오후 6시까지입니다. 재학생은 1차에 신청하는 것이 원칙입니다.
<p>소득인정액 구간에 따라 등록금을 지원하며, 가구원(부모 또는 배우자)이 정보 제공에 동의해야 심사가 시작됩니다.
<table>
<tr><td>1~3구간<td>학기당 최대 300만 원
<tr><td>4~6구간<td>학기당 최대 220만 원
<tr><td>7~8구간<td>학기당 최대 180만 원
</table>
<p>직전 학기에 12학점 이상 이수하고 백분위 80점 이상이어야 합니다. 기초·차상위 계층은 70점 이상입니다.
<p>문의: 학생지원팀 (본관 1층)
<script>document.title = '공지';</script>
"""
HTML["학교/2학기/notice_0902.html"] = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>공지사항</title></head><body>
<h2>중앙도서관 시험 기간 연장 운영</h2>
<p>10월 12일부터 10월 24일까지 제1열람실을 24시간 엽니다. 밤 11시 이후에는 학생증을 대야 들어갈 수 있습니다.</p>
<p>자리를 맡아 두고 한 시간 넘게 비우면 짐을 안내 데스크로 옮깁니다.</p>
</body></html>
"""
HTML["회사/2026/secure.html"] = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>사내 게시판</title></head><body>
<h1>수상한 메일을 받았을 때</h1>
<p>택배 조회, 급여 명세서, 계정 정지 안내처럼 꾸민 메일이 늘고 있습니다. 보낸 사람 주소의 철자를 먼저 확인하세요.</p>
<h2>이미 주소를 누르거나 첨부 파일을 열었다면</h2>
<ol><li>랜선을 뽑거나 와이파이를 끕니다. 컴퓨터를 끄지는 마세요.</li>
<li>전산팀 내선 119로 바로 알립니다. 혼나지 않습니다.</li>
<li>다른 기기에서 회사 계정의 비밀번호를 바꿉니다.</li>
<li>화면에 나온 내용을 휴대폰으로 찍어 둡니다.</li></ol>
</body></html>
"""
HTML["집/메모/분리배출.html"] = """<html><head><title>안내</title></head><body>
<h3>요일별 내놓는 것</h3>
<ul><li>월·목: 종이, 상자(테이프 떼고 펼쳐서)</li><li>화·금: 플라스틱, 비닐</li><li>수: 병, 캔</li></ul>
<p>헌 옷은 정문 옆 수거함에, 큰 가구는 관리실에서 스티커를 산 뒤 내놓으세요. 밤 8시부터 다음 날 아침 7시까지만 가능합니다.</p>
</body></html>
"""

# Word 문서: 경로 → 문단 (표는 탭으로 나눈 줄의 묶음)

DOCX: dict[str, list] = {}
DOCX["학교/2학기/final_v3.docx"] = [
    "1인 가구의 증가와 식생활의 변화",
    "1. 들어가며",
    "통계청에 따르면 2023년 1인 가구는 전체의 35.5%로 가장 흔한 가구 형태가 되었다. 이 글은 혼자 사는 사람이 늘어나면서 먹는 일이 "
    "어떻게 바뀌었는지를 장보기, 조리, 함께 먹기의 세 가지로 나누어 살펴본다.",
    "2. 장보기",
    "대형 마트의 묶음 상품은 혼자 사는 사람에게 부담이 된다. 면담한 열두 명 가운데 아홉 명이 채소를 사서 절반 넘게 버린 적이 있다고 "
    "답했다. 대신 편의점의 소포장 채소와 새벽에 집 앞으로 오는 반조리 식품을 산다. 한 끼 값은 더 비싸지만 버리는 것이 없어 낫다고 여긴다.",
    "3. 조리",
    "집에서 불을 쓰는 횟수는 일주일에 평균 2.3회였다. 원룸의 좁은 부엌과 환기 문제가 가장 큰 이유였고, 설거지가 그다음이었다. "
    "전자레인지와 에어프라이어만으로 끝나는 음식이 그 자리를 채웠다.",
    "4. 함께 먹기",
    "혼자 먹는 것이 외롭다는 대답은 생각보다 적었다. 오히려 화면 속 사람과 함께 먹는다는 대답이 많았다. 밥상은 가족이 모이는 자리에서 "
    "하루를 쉬는 자리로 뜻이 바뀌고 있다.",
    "5. 나가며",
    "식생활의 변화는 개인의 게으름이 아니라 집의 크기, 일하는 시간, 파는 방식이 함께 만든 결과다. 작은 포장과 공유 부엌 같은 "
    "제도가 뒤따라야 한다.",
]
DOCX["학교/2학기/stat_hw2.docx"] = [
    "통계학 과제 2",
    "문제 1. 어느 카페의 하루 손님 수는 평균 210명, 표준편차 30명인 정규분포를 따른다. 하루에 250명 넘게 올 확률을 구하라.",
    "풀이. z = (250 - 210) / 30 = 1.33 이므로 확률은 약 0.092이다.",
    "문제 2. 36일을 뽑아 평균을 냈을 때 그 평균이 200명보다 적을 확률을 구하라.",
    "풀이. 표본평균의 표준오차는 30 / 6 = 5, z = -2.0 이므로 약 0.023이다.",
]
DOCX["회사/2026/0917.docx"] = [
    "9월 17일 제품 회의",
    "참석: 기획 이수정, 개발 한동훈, 디자인 오세라, 품질 강민석, 영업 최유진",
    "결정한 것",
    "새 공기청정기의 판매 시작을 10월 7일에서 11월 4일로 늦춘다. 품질팀 시험에서 8시간 넘게 켜 두면 모터가 뜨거워져 소음이 기준을 "
    "넘는 제품이 스무 대 가운데 세 대 나왔다. 부품 업체가 베어링을 바꾼 것이 원인으로 보이며, 새 부품으로 다시 시험하는 데 3주가 걸린다.",
    "할 일",
    "강민석: 새 베어링 50개로 연속 운전 시험, 10월 12일까지 결과 공유",
    "최유진: 예약 구매한 고객 412명에게 늦어진다는 안내와 필터 1개 증정 문자 발송",
    "오세라: 포장 상자의 날짜 문구 수정",
    "남은 문제",
    "홈쇼핑 편성이 10월 15일로 잡혀 있다. 옮길 수 있는지 영업팀이 확인한다.",
]
DOCX["회사/2026/0924.docx"] = [
    "9월 24일 제품 회의",
    "참석: 이수정, 한동훈, 강민석, 최유진",
    "앱 연동 기능의 첫 화면을 단순하게 바꾸기로 했다. 지금은 연결까지 여섯 단계인데 세 단계로 줄인다. 와이파이 비밀번호를 잘못 넣으면 "
    "처음으로 돌아가는 문제를 먼저 고친다.",
    "겨울용 가습 모델은 내년 2분기로 계획을 옮긴다.",
    "할 일: 한동훈 - 연결 화면 시안 반영, 이수정 - 설문 문항 정리",
]
DOCX["회사/2026/1008_마케팅.docx"] = [
    "10월 8일 마케팅 회의",
    "겨울 광고는 아이가 있는 집을 중심으로 한다. 모델 사진은 실제 고객의 거실에서 찍는다.",
    "검색 광고 예산은 월 800만 원에서 600만 원으로 줄이고 남는 돈은 체험단에 쓴다. 체험단은 50가구, 한 달 사용 뒤 후기.",
    "할 일: 체험단 모집 글 초안, 거실 촬영 동의서 양식",
]
DOCX["회사/2026/guide.docx"] = [
    "입사하신 분께",
    "1. 연차",
    "입사 1년이 되기 전에는 한 달 개근할 때마다 하루가 생깁니다. 1년이 지나면 15일이 생기고, 그 뒤로 2년마다 하루씩 늘어 최대 25일입니다. "
    "쓰지 않은 연차는 이듬해 1월 급여에 수당으로 드립니다.",
    "2. 경조 휴가와 경조금",
    "본인 결혼 5일, 자녀 결혼 1일. 배우자와 부모님 상 5일, 조부모님과 외조부모님 상 3일, 형제자매 상 3일을 유급으로 드립니다. "
    "발인일이 주말이면 앞뒤로 나누어 쓸 수 있습니다. 경조금은 총무팀에 증빙을 내면 사흘 안에 입금합니다.",
    "3. 점심과 교통",
    "점심은 하루 만 원까지 식권 앱으로 냅니다. 밤 10시가 넘어 퇴근하면 택시비를 드립니다. 영수증에 이용 시각이 보여야 합니다.",
    "4. 장비",
    "노트북은 4년마다 바꿉니다. 고장은 전산팀에, 분실은 그날 안에 팀장과 전산팀 모두에게 알려 주세요.",
]
DOCX["회사/2026/견적_사무가구.docx"] = [
    "견적서",
    "받는 곳: 주식회사 새봄물산   유효 기간: 발행일부터 30일",
    "품목\t수량\t단가\t금액\n높이 조절 책상\t12\t285,000\t3,420,000\n의자\t12\t172,000\t2,064,000\n이동 서랍\t12\t64,000\t768,000\n"
    "합계\t\t\t6,252,000",
    "설치비 포함, 부가세 별도. 기존 가구 수거는 한 점에 5,000원입니다.",
]
DOCX["회사/2026/채용_물류.docx"] = [
    "물류 운영 담당자를 찾습니다",
    "하는 일: 입출고 계획, 재고 정확도 관리, 창고 안전 점검",
    "이런 분이면 좋겠습니다: 물류센터 경험 2년 이상, 엑셀 피벗을 편하게 쓰는 분, 지게차 자격증이 있으면 우대",
    "일하는 곳: 이천 센터 (통근 버스 있음)   전형: 서류 → 면접 한 번 → 합격 안내까지 2주 안",
]
DOCX["작업/졸업작품/보고서/최종.docx"] = [
    "흙의 습기를 재어 스스로 물을 주는 화분",
    "요약",
    "집을 비우는 동안 식물이 말라 죽는 문제를 풀기 위해, 흙 속 수분을 재는 센서와 작은 펌프를 단 화분을 만들었다. 수분이 정한 값보다 "
    "낮아지면 펌프가 3초 동안 물을 보내고 10분을 기다린 뒤 다시 잰다.",
    "만든 과정",
    "처음에는 저항식 센서를 썼는데 2주 만에 전극이 녹슬어 값이 튀었다. 정전식 센서로 바꾸고 나서 한 달 동안 안정적이었다. 물통이 비었는데 "
    "펌프가 도는 것을 막으려고 바닥에 물 높이 스위치를 달았다.",
    "결과",
    "바질 화분 네 개를 21일 동안 비교했다. 사람이 이틀에 한 번 물을 준 화분보다 잎의 수가 평균 18% 많았고 물은 27% 적게 썼다.",
    "한계",
    "배터리는 9일을 버텼다. 태양 전지를 달면 더 오래갈 것으로 보인다.",
]

# 글 PDF: 경로 → 쪽마다 줄 목록. 한 쪽이 200자가 안 되는 것과 넘는 것이 섞여 있다(따로 적은 표시는 없다: 실제로도 섞여 있다).

PDFS: dict[str, list[list[str]]] = {}
PDFS["회사/2026/용역_최종.pdf"] = [
    ["웹사이트 제작 용역 계약서", "",
     "주식회사 새봄물산(이하 '갑')과 도토리스튜디오(이하 '을')는 다음과 같이 계약한다.",
     "제1조 (목적) 을은 갑의 상품 소개 및 주문 웹사이트를 기획, 디자인, 개발하여 납품한다.",
     "제2조 (기간) 계약일부터 2026년 11월 30일까지로 한다. 갑이 자료를 늦게 준 날수만큼 기간을 늘린다.",
     "제3조 (대금) 총액은 3,800만 원(부가세 별도)이며 착수금 30%, 중도금 30%, 잔금 40%로 나누어 지급한다.",
     "제4조 (검수) 갑은 납품받은 날부터 10일 안에 검수 결과를 서면으로 알린다. 그 안에 알리지 않으면 합격으로 본다."],
    ["제5조 (지체상금) 을이 정해진 날까지 납품하지 못하면 늦은 날마다 총액의 1,000분의 1.5를 대금에서 뺀다. 다만 그 합은 총액의",
     "10%를 넘지 않는다. 천재지변이나 갑의 사정으로 늦은 날은 세지 않는다.",
     "제6조 (하자 보수) 을은 검수가 끝난 날부터 1년 동안 프로그램의 오류를 무상으로 고친다. 기능을 더하거나 바꾸는 일은",
     "따로 견적을 내어 정한다.",
     "제7조 (저작권) 결과물의 저작권은 잔금을 모두 지급한 때 갑에게 넘어간다. 을이 전부터 가지고 있던 모듈은 그러하지 아니하다.",
     "제8조 (비밀 유지) 양쪽은 이 일로 알게 된 상대의 영업 비밀을 계약이 끝난 뒤 3년 동안 다른 곳에 알리지 않는다."],
    ["제9조 (해지) 한쪽이 계약을 어기고 14일 안에 고치지 않으면 상대는 서면으로 계약을 끝낼 수 있다. 이때 그동안 한 일에 대한",
     "대금은 진척도에 따라 정산한다.",
     "제10조 (다툼의 해결) 이 계약에서 생긴 다툼은 먼저 서로 의논하여 풀고, 풀리지 않으면 서울중앙지방법원을 관할로 한다.",
     "", "2026년 8월 24일", "갑: 주식회사 새봄물산 대표 정하윤   을: 도토리스튜디오 대표 백승우"],
]
PDFS["회사/2026/사무실.pdf"] = [
    ["상가 임대차 계약 특약", "",
     "1. 보증금은 5,000만 원, 월 차임은 280만 원으로 하며 매월 5일에 낸다.",
     "2. 임차인이 벽과 바닥을 꾸민 경우, 나갈 때 들어오기 전의 상태로 되돌려 놓는다.",
     "3. 간판은 2층 창 아래에만 달 수 있다.",
     "4. 주차는 두 대까지 무료이다."],
]
PDFS["학교/2학기/week06.pdf"] = [
    ["유전학 6주차  연관과 교차", "",
     "멘델의 독립 법칙은 두 유전자가 서로 다른 염색체에 있을 때 성립한다. 같은 염색체에 가까이 놓인 유전자는 함께 전해지는 일이",
     "많은데, 이를 연관이라고 한다.",
     "초파리의 몸 색과 날개 모양을 교배한 모건의 실험에서는 부모와 같은 조합이 83%, 새로운 조합이 17% 나왔다. 독립이라면 네 가지가",
     "고르게 25%씩 나와야 한다.",
     "새로운 조합이 나오는 까닭은 감수 분열 때 상동 염색체가 짝을 이루어 일부를 맞바꾸기 때문이다."],
    ["재조합 빈도와 유전자 지도", "",
     "재조합 빈도는 새로운 조합인 자손의 수를 전체 자손의 수로 나눈 값이다. 1%를 1 센티모건(cM)이라고 한다.",
     "두 유전자가 멀수록 그 사이에서 교차가 일어날 가능성이 커지므로, 빈도를 거리로 삼아 유전자의 차례를 정할 수 있다.",
     "예제. A-B가 8 cM, B-C가 12 cM, A-C가 19 cM이면 차례는 A-B-C이다. 합(20)보다 조금 작은 것은 두 번 교차한 경우가",
     "빠졌기 때문이다.",
     "빈도는 50%를 넘지 않는다. 50%이면 서로 다른 염색체에 있는 것과 구별할 수 없다."],
]
PDFS["집/메모/약관요약.pdf"] = [
    ["실손의료보험 가입 내용 요약", "", "보험 기간 1년 (자동 갱신)", "입원 하루 한도 없음, 연간 5,000만 원", "통원 한 번에 20만 원까지"],
    ["내가 부담하는 돈", "", "급여 항목: 치료비의 20%", "비급여 항목: 치료비의 30%", "통원은 병원 1만 원, 상급종합병원 2만 원을", "먼저 빼고 계산합니다."],
    ["보험금 청구", "", "진료비 영수증과 세부 내역서를 앱으로 찍어", "보냅니다. 10만 원이 넘으면 진단서도 냅니다.", "3년이 지나면 받을 수 없습니다."],
]
PDFS["집/메모/result_2026.pdf"] = [
    ["일반건강검진 결과 통보서", "",
     "신장 174.2 cm, 체중 78.5 kg, 허리둘레 88 cm, 체질량지수 25.9 (과체중)",
     "혈압 128/82 mmHg (경계)",
     "공복혈당 97 mg/dL (정상)",
     "총콜레스테롤 228 mg/dL, 중성지방 214 mg/dL (높음), HDL 41 mg/dL, LDL 144 mg/dL (경계)",
     "간기능 AST 24, ALT 38 U/L (정상)   신사구체여과율 96 (정상)   혈색소 15.1 g/dL (정상)",
     "흉부 촬영: 이상 소견 없음   청력: 정상   시력: 좌 0.9 우 1.0 (교정)",
     "의사 소견: 혈중 지질이 높습니다. 기름진 음식과 술을 줄이고 일주일에 세 번 이상 땀이 나게 걸으십시오. 3개월 뒤에",
     "가까운 의원에서 피검사를 다시 받으시기 바랍니다. 혈압은 집에서 아침저녁으로 재어 적어 두십시오."],
]
PDFS["회사/2026/q3.pdf"] = [
    ["3분기 실적 요약", "",
     "매출은 42억 원으로 지난해 같은 기간보다 6% 늘었다. 온라인 직접 판매가 11억 원으로 31% 늘어난 반면 백화점은 8% 줄었다.",
     "영업이익은 3억 1천만 원이다. 원자재 값이 내렸지만 해상 운임이 올라 이익률은 7.4%로 지난 분기와 같다.",
     "반품률은 4.1%에서 3.2%로 내려갔다. 가장 많은 사유는 '생각보다 크다'였으며, 상품 쪽에 실제 크기 비교 사진을 넣은 뒤 줄었다.",
     "4분기에는 겨울 상품 물량을 두 차례로 나누어 들여와 창고 비용을 줄인다."],
]
PDFS["집/메모/이사견적.pdf"] = [
    ["포장이사 견적", "", "5톤 트럭 1대, 작업 인원 4명", "이사일 12월 12일 (토) 오전 8시", "기본 110만 원 + 사다리차 2회 18만 원", "에어컨 분리와 설치는 별도 15만 원"],
]
# 슬라이드: 경로 → (제목, 줄 목록, 그림)
SLIDES: dict[str, list[tuple[str, list[str], str]]] = {}
SLIDES["학교/2학기/ch4.pdf"] = [
    ("4장 가격 결정", ["원가, 수요, 경쟁의 세 갈래"], "triangle"),
    ("원가 기준", ["원가에 일정한 이익을 더한다", "계산은 쉽지만 손님의 생각은 빠진다"], "stack"),
    ("가치 기준", ["손님이 느끼는 값어치에서 거꾸로 정한다"], "scale"),
    ("신제품 가격 1  침투", ["싸게 시작해 빨리 많은 손님을 모은다", "규모가 커지면 원가가 내려간다"], "up"),
    ("신제품 가격 2  스키밍", ["비싸게 내놓고 시간이 지나면 차례로 낮춘다", "먼저 사려는 사람에게서 이익을 거둔다", "예: 게임기, 대형 텔레비전"], "down"),
    ("묶음 가격", ["따로 살 때보다 함께 살 때 싸다", "햄버거 세트, 통신 결합 상품"], "boxes"),
    ("단수 가격", ["10,000원보다 9,900원", "왼쪽 숫자가 바뀌면 훨씬 싸게 느낀다"], "tag"),
]

# 스캔한 종이: 글자가 그림으로만 들어 있다

SCANS: dict[str, list[tuple[str, int]]] = {
    "회사/2026/scan_0031.pdf": [
        ("화로숯불갈비 역삼점", 54), ("사업자 312-08-55120  대표 문정아", 30), ("2026-09-25 (금) 20:47", 32), ("", 20),
        ("돼지갈비 8인분        136,000", 34), ("된장찌개 3            21,000", 34), ("공기밥 6               6,000", 34),
        ("맥주 5                25,000", 34), ("", 20), ("합계               188,000원", 46), ("법인카드 (1142)  승인 30928841", 30),
        ("감사합니다. 또 오세요", 30)],
    "집/메모/스캔_7.pdf": [
        ("급수 중단 안내", 66), ("", 30), ("저수조 청소와 배관 교체로 아래 시간에", 40), ("물이 나오지 않습니다.", 40), ("", 20),
        ("일시: 11월 19일(목) 10시 ~ 16시", 40), ("대상: 103동, 104동 모든 세대", 40), ("", 20),
        ("쓰실 물을 미리 받아 두시기 바랍니다.", 40), ("공사가 끝나면 녹물이 나올 수 있으니", 40), ("3분쯤 흘려보낸 뒤 쓰십시오.", 40), ("", 30),
        ("관리사무소장", 44)],
    "집/메모/스캔_5.pdf": [
        ("주차 등록 신청서", 60), ("", 30), ("동호수: 103동 802호", 40), ("차량 번호: 48가 2917", 40), ("차종: 흰색 해치백", 40), ("", 20),
        ("두 번째 차부터 한 달에 3만 원을 냅니다.", 40)],
}

# 화면 캡처: 경로 → (종류, 내용)

SHOTS: dict[str, tuple[str, list]] = {
    "사진/캡처/스크린샷 2026-10-19 184522.png": ("chat", [
        ("수빈", "내일 몇 시에 봐?"), ("나", "7시 어때 회사에서 가면 그쯤 될 듯"), ("수빈", "좋아 그럼 성수역 3번 출구 앞에서 보자"),
        ("수빈", "거기 파스타집 예약해 둘게 네 명"), ("나", "오키 내가 케이크 들고 갈게"), ("수빈", "주연이한테는 비밀이야 ㅋㅋ")]),
    "사진/캡처/스크린샷 2026-10-27 091103.png": ("ticket", [
        ("승차권 정보", ""), ("출발", "서울 08:30"), ("도착", "부산 11:09"), ("날짜", "2026년 11월 6일 금요일"), ("열차", "KTX 017"),
        ("좌석", "5호차 12A, 12B"), ("어른 2명", "119,600원"), ("반환 수수료", "출발 3시간 전까지 없음")]),
    "사진/캡처/스크린샷 2026-11-03 221640.png": ("chat", [
        ("엄마", "김장 이번 주 토요일에 한다"), ("엄마", "배추 30포기 절여 놨어"), ("나", "몇 시까지 가면 돼요?"), ("엄마", "9시까지 와 고무장갑 챙겨 오고"),
        ("나", "네 수육은 제가 사 갈게요")]),
    "사진/캡처/스크린샷 2026-09-08 140210.png": ("error", [
        ("저장하지 못했습니다", "디스크 공간이 부족합니다. 240MB를 더 비운 뒤 다시 시도하세요. (0x80070070)")]),
}

# 녹음: 경로 → 말한 것 (문단 사이는 잠깐 쉰다)

SOUNDS: dict[str, list[str]] = {
    "녹음/새로운 녹음 7.m4a": [
        "네, 팀장님 안녕하세요. 새봄물산 최유진입니다. 지난번에 보내 드린 견적 보셨을까요?",
        "아, 네. 수량을 오백 개에서 천 개로 늘리시면 개당 가격을 조금 더 낮춰 달라는 말씀이시죠.",
        "지금 만 이천 원인데요, 천 개면 만 천 원까지는 제가 맞춰 드릴 수 있을 것 같습니다. 만 원은 솔직히 어렵습니다.",
        "대신 배송비는 저희가 부담하겠습니다. 결제는 물건 받으시고 삼십 일 안에 해 주시면 됩니다.",
        "그럼 내일 오전까지 고친 견적서를 메일로 다시 보내 드리겠습니다. 감사합니다.",
    ],
    "녹음/새로운 녹음 9.m4a": [
        "일단 앉아요. 초안은 잘 읽었어요. 자료를 많이 모은 건 좋은데, 지금 주제는 석사 과정에서 다루기에 너무 넓어요.",
        "도시 재생 전체를 보지 말고, 창고를 공연장으로 바꾼 사례 두세 곳으로 좁혀 보면 어떨까요?",
        "그리고 선행 연구를 정리한 장에서 최근 오 년 안에 나온 논문이 두 편밖에 없어요. 그건 꼭 채워 오세요.",
        "면담 기록은 연구 윤리 심의를 먼저 받아야 쓸 수 있으니까 이번 달 안에 신청하고요.",
        "이 주 뒤 수요일에 다시 봅시다. 그때는 목차를 한 장으로 줄여서 가져와요.",
    ],
    "녹음/새로운 녹음 12.m4a": [
        "집에 가는 길에 생각난 것. 냉장고에 남은 재료를 사진으로 찍으면 저녁 메뉴를 골라 주는 앱.",
        "유통 기한이 가까운 것부터 쓰게 하고, 설거지가 적게 나오는 순서로 보여 주기.",
        "이름은 뭐가 좋을까. 남은 밥상, 아니면 냉털. 주말에 비슷한 게 있는지 찾아보자.",
    ],
    "녹음/새로운 녹음 15.m4a": [
        "오늘은 커피가 어떻게 세계로 퍼졌는지 이야기해 보겠습니다.",
        "에티오피아의 염소치기가 열매를 먹고 밤새 뛰노는 염소를 보았다는 전설이 있지요.",
        "커피는 예멘의 항구를 거쳐 이슬람 세계로 갔고, 십칠 세기에는 베네치아와 런던에 커피 집이 생겼습니다.",
        "런던의 커피 집에서는 배와 화물에 대한 소식이 오갔고, 그 가운데 한 곳이 오늘날의 큰 보험 시장으로 자랐습니다.",
        "다음 시간에는 차와 설탕을 다루겠습니다. 교재 칠십 쪽까지 읽어 오세요.",
    ],
}

# 강의 영상: 경로 → (슬라이드 제목, 줄, 그 동안 하는 말)

LESSONS: dict[str, list[tuple[str, list[str], str]]] = {
    "영상/lec_1104.mp4": [
        ("오늘 배울 것", ["잎이 하는 일", "빛 반응", "캘빈 회로"],
         "안녕하세요. 오늘은 식물이 햇빛을 받아 스스로 양분을 만드는 과정을 배웁니다. 잎 속의 엽록체에서 일어나는 일입니다."),
        ("빛 반응", ["엽록소가 빛을 붙잡는다", "물이 나뉘어 산소가 나온다"],
         "먼저 빛 반응입니다. 엽록소가 빛을 붙잡으면 물이 쪼개지면서 산소가 나오고, 에너지는 작은 분자에 담깁니다."),
        ("캘빈 회로", ["이산화 탄소를 붙인다", "포도당의 재료가 된다"],
         "그다음은 캘빈 회로입니다. 앞에서 모은 에너지로 공기 속 이산화 탄소를 붙여 포도당의 재료를 만듭니다. 이 단계에는 빛이 바로 필요하지 않습니다."),
        ("무엇이 빠르기를 정하나", ["빛의 세기", "이산화 탄소의 농도", "온도"],
         "빠르기는 빛의 세기, 이산화 탄소의 농도, 온도 가운데 가장 모자란 것이 정합니다. 온실에서 이산화 탄소를 넣어 주는 까닭입니다."),
    ],
    "영상/lec_1111.mp4": [
        ("산업 혁명의 시작", ["왜 영국이었나", "석탄, 강, 시장"],
         "이번 시간에는 산업 혁명이 왜 영국에서 먼저 일어났는지 봅니다. 얕은 곳에 묻힌 석탄과 물건을 사 줄 시장이 있었습니다."),
        ("방직 기계", ["제니 방적기", "수력 방적기"],
         "실을 뽑는 기계가 먼저 바뀌었습니다. 한 사람이 여러 가닥을 한꺼번에 뽑게 되면서 베를 짜는 쪽이 오히려 모자라게 되었습니다."),
        ("도시의 하루", ["열네 시간 노동", "1833년 공장법"],
         "공장의 하루는 열네 시간이 넘었습니다. 아이들의 노동을 제한하는 공장법은 천팔백삼십삼 년에야 나왔습니다."),
    ],
}


def font(size: int, bold: bool = False):
    return ImageFont.truetype(BOLD if bold else KOREAN, size)


def write_docx(path: Path, paragraphs: list[str]) -> None:
    import docx

    document = docx.Document()
    document.add_heading(paragraphs[0], level=1)
    for text in paragraphs[1:]:
        if "\t" not in text:
            document.add_paragraph(text)
            continue
        rows = [line.split("\t") for line in text.split("\n")]
        table = document.add_table(rows=len(rows), cols=len(rows[0]))
        for row, cells in zip(table.rows, rows):
            for cell, value in zip(row.cells, cells):
                cell.text = value
    document.save(path)


def write_pdf(path: Path, pages: list, draw, wide: bool = False) -> None:
    """글자가 든 PDF. `draw(painter, page, width, height)`가 한 쪽을 그린다."""
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QPageSize, QPainter, QPdfWriter

    writer = QPdfWriter(str(path))
    size = QPageSize(QSizeF(254, 142.9), QPageSize.Unit.Millimeter) if wide else QPageSize(QPageSize.PageSizeId.A4)
    writer.setPageSize(size)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(144)
    painter = QPainter(writer)
    for number, page in enumerate(pages):
        if number:
            writer.newPage()
        draw(painter, page, writer.width(), writer.height())
    painter.end()


def _say(painter, x: float, y: float, w: float, text: str, size: int, bold: bool = False, color: str = "#222222") -> float:
    """글을 쓰고 아래 끝을 돌려준다."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont

    face = QFont("Malgun Gothic")
    face.setPixelSize(size)
    face.setBold(bold)
    painter.setFont(face)
    painter.setPen(QColor(color))
    return painter.drawText(QRectF(x, y, w, 2000), int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap), text).bottom()


def draw_page(painter, lines: list[str], width: int, height: int) -> None:
    y = 120.0
    for i, line in enumerate(lines):
        y = (_say(painter, 110, y, width - 220, line, 32 if i == 0 else 20, i == 0) if line else y + 10) + 14


def draw_slide(painter, slide: tuple[str, list[str], str], width: int, height: int) -> None:
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QColor, QPen, QPolygonF

    title, lines, shape = slide
    painter.fillRect(QRectF(0, 0, width, 110), QColor("#23395B"))
    _say(painter, 60, 28, width - 120, title, 46, True, "#FFFFFF")
    y = 170.0
    for line in lines:
        y = _say(painter, 70, y, width * .55, "- " + line, 32) + 24
    painter.setPen(QPen(QColor("#23395B"), 6))
    left, top, size = width * .68, 220, 300
    bars = {"stack": [.3, .5, .9], "up": [.2, .4, .65, .95], "down": [.95, .7, .5, .3], "boxes": [.5, .5, .5]}.get(shape)
    if bars:
        for i, value in enumerate(bars):
            painter.fillRect(QRectF(left + i * size / len(bars), top + size * (1 - value), size / len(bars) - 12, size * value), QColor("#7BA05B"))
    elif shape == "triangle":
        painter.drawPolygon(QPolygonF([QPointF(left + size / 2, top), QPointF(left + size, top + size), QPointF(left, top + size)]))
    elif shape == "scale":
        painter.drawLine(QPointF(left, top + 60), QPointF(left + size, top + 120))
        painter.drawEllipse(QPointF(left, top + 160), 60, 30)
        painter.drawEllipse(QPointF(left + size, top + 220), 60, 30)
    else:
        painter.drawRect(QRectF(left, top + 60, size, 140))
        painter.drawEllipse(QPointF(left + 40, top + 130), 14, 14)


def write_scan(path: Path, lines: list[tuple[str, int]], seed: int) -> None:
    """종이를 스캔한 것처럼: 살짝 기울고 얼룩이 있는 그림 한 장. 글자 정보는 없다."""
    rng = random.Random(seed)
    page = Image.new("RGB", (1240, 1754), (250, 249, 245))
    d = ImageDraw.Draw(page)
    y = 170
    for text, size in lines:
        d.text((150, y), text, fill=(35, 35, 40), font=font(size))
        y += int(size * 1.9)
    page = page.rotate(rng.uniform(-.9, .9), resample=Image.Resampling.BICUBIC, fillcolor=(244, 243, 238)).filter(ImageFilter.GaussianBlur(.6))
    d = ImageDraw.Draw(page)
    for _ in range(2500):
        d.point((rng.randrange(1240), rng.randrange(1754)), fill=(205, 205, 200))
    page.save(path, "PDF", resolution=150, quality=80)


def write_shot(path: Path, kind: str, rows: list[tuple[str, str]]) -> None:
    if kind == "error":
        image = Image.new("RGB", (1280, 800), (232, 235, 239))
        d = ImageDraw.Draw(image)
        d.rectangle((280, 250, 1000, 520), fill="white", outline=(190, 190, 190))
        d.ellipse((310, 300, 370, 360), fill=(200, 50, 45))
        d.text((340, 330), "×", fill="white", font=font(44, True), anchor="mm")
        d.text((400, 300), rows[0][0], fill=(30, 30, 30), font=font(32, True))
        words, y = rows[0][1].split(" "), 365
        line = ""
        for word in [*words, None]:
            if word is None or d.textlength(f"{line} {word}", font=font(22)) > 560:
                d.text((400, y), line, fill=(70, 70, 70), font=font(22))
                y, line = y + 36, word
            else:
                line = f"{line} {word}".strip()
    elif kind == "ticket":
        image = Image.new("RGB", (900, 1200), (245, 246, 248))
        d = ImageDraw.Draw(image)
        d.rectangle((0, 0, 900, 110), fill=(28, 62, 122))
        d.text((40, 32), rows[0][0], fill="white", font=font(38, True))
        for i, (name, value) in enumerate(rows[1:]):
            d.rectangle((40, 150 + i * 130, 860, 265 + i * 130), fill="white", outline=(220, 222, 226))
            d.text((70, 168 + i * 130), name, fill=(120, 120, 125), font=font(24))
            d.text((70, 205 + i * 130), value, fill=(30, 30, 35), font=font(32, True))
    else:
        image = Image.new("RGB", (900, 1200), (186, 206, 220))
        d = ImageDraw.Draw(image)
        for i, (who, said) in enumerate(rows):
            y, mine = 90 + i * 150, who == "나"
            wide = int(d.textlength(said, font=font(28))) + 44
            left = 860 - wide if mine else 110
            if not mine:
                d.ellipse((30, y, 90, y + 60), fill=(150, 160, 175))
                d.text((110, y - 6), who, fill=(60, 60, 60), font=font(22))
            d.rounded_rectangle((left, y + 28, left + wide, y + 92), 14, fill=(255, 235, 51) if mine else "white")
            d.text((left + 22, y + 40), said, fill=(25, 25, 25), font=font(28))
    image.save(path)


def speak(paragraphs: list[str], name: str) -> tuple:
    """문단을 한국어 음성 합성으로 읽어 이어 붙인 소리와, 문단마다 시작하는 초."""
    import numpy as np

    WORK.mkdir(parents=True, exist_ok=True)
    gap, parts, starts, at = np.zeros(int(.8 * 16000), np.int16), [], [], 0
    for n, text in enumerate(paragraphs):
        file = WORK / f"{name}-{n}.wav"
        tts_wav(text, "ko-KR", file)
        voice = read_wav(file)
        starts.append(at / 16000)
        parts += [voice, gap]
        at += len(voice) + len(gap)
    return np.concatenate(parts), starts


def write_sound(path: Path, paragraphs: list[str]) -> None:
    import numpy as np

    name = path.stem.replace(" ", "_")
    samples, _ = speak(paragraphs, name)
    rng = np.random.default_rng(len(samples))           # 휴대폰 녹음처럼 작게 깔린 잡음
    noisy = np.clip(samples * .7 + rng.normal(0, 90, len(samples)), -32768, 32767)
    write_wav16(noisy, WORK / f"{name}.wav")
    ffmpeg("-i", str(WORK / f"{name}.wav"), "-c:a", "aac", "-b:a", "64k", str(path))


def write_lesson(path: Path, slides: list[tuple[str, list[str], str]]) -> None:
    samples, starts = speak([said for _, _, said in slides], path.stem)
    write_wav16(samples, WORK / f"{path.stem}.wav")
    ends = [*starts[1:], len(samples) / 16000]
    order = []
    for n, (title, lines, _) in enumerate(slides):
        image = Image.new("RGB", (1280, 720), (252, 251, 247))
        d = ImageDraw.Draw(image)
        d.rectangle((0, 0, 1280, 100), fill=(46, 94, 78))
        d.text((50, 22), title, fill="white", font=font(44, True))
        for i, line in enumerate(lines):
            d.text((90, 190 + i * 100), "· " + line, fill=(35, 35, 35), font=font(38))
        d.rectangle((980, 470, 1260, 700), fill=(120, 110, 100))           # 말하는 사람이 나오는 자리
        d.ellipse((1070, 510, 1170, 610), fill=(226, 190, 160))
        file = WORK / f"{path.stem}-{n}.png"
        image.save(file)
        order += [f"file '{file.name}'", f"duration {ends[n] - starts[n]:.2f}"]
    order.append(f"file '{WORK.joinpath(f'{path.stem}-{len(slides) - 1}.png').name}'")
    (WORK / f"{path.stem}.txt").write_text("\n".join(order), encoding="utf-8")
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(WORK / f"{path.stem}.txt"), "-i", str(WORK / f"{path.stem}.wav"), "-vf", "fps=10,format=yuv420p",
           "-c:v", "mpeg4", "-q:v", "4", "-c:a", "aac", "-b:a", "64k", "-shortest", str(path))


def fetch(title: str, path: Path, width: int | None = 1280) -> None:
    """Wikimedia Commons의 파일. 사진은 가로를 줄인 것을 받는다."""
    if path.exists():
        return
    import requests

    for attempt in range(5):
        reply = requests.get("https://commons.wikimedia.org/wiki/Special:FilePath/" + requests.utils.quote(title),
                             params={"width": width} if width else None, headers={"User-Agent": "korean-search-eval/1.0"}, timeout=120)
        if reply.status_code == 200 and len(reply.content) > 10_000:
            path.write_bytes(reply.content)
            time.sleep(1)
            return
        time.sleep(4 * (attempt + 1))         # 너무 자주 물으면 잠깐 막는다
    raise RuntimeError(f"could not fetch {title}: {reply.status_code}")


def main() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    QGuiApplication.instance() or QGuiApplication([])
    for file in (KOREAN, BOLD):
        QFontDatabase.addApplicationFont(file)

    def place(name: str) -> Path:
        path = OUT / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    for name, text in {**TEXTS, **HTML}.items():
        place(name).write_bytes(text.encode("cp949" if name.endswith("exp3.txt") else "utf-8"))
    for name, paragraphs in DOCX.items():
        write_docx(place(name), paragraphs)
    for name, pages in PDFS.items():
        write_pdf(place(name), pages, draw_page)
    for name, slides in SLIDES.items():
        write_pdf(place(name), slides, draw_slide, wide=True)
    for n, (name, lines) in enumerate(SCANS.items()):
        write_scan(place(name), lines, n + 1)
    for name, (kind, rows) in SHOTS.items():
        write_shot(place(name), kind, rows)
    for name, title in PHOTOS.items():
        fetch(title, place("사진/2026/" + name))
    for name, title in CLIPS.items():
        fetch(title, place("영상/" + name), None)
    for name, paragraphs in SOUNDS.items():
        write_sound(place(name), paragraphs)
    for name, slides in LESSONS.items():
        write_lesson(place(name), slides)
    print(f"korean data -> {OUT}: {sum(p.is_file() for p in OUT.rglob('*'))} files")


if __name__ == "__main__":
    main()
