"""엑셀·파워포인트 내용 찾기 평가에 쓸 파일 30개를 만든다(evals/office.json). 앱에는 들어가지 않는 도구가 있어야 한다:
    pip install openpyxl python-pptx
    python scripts/make_office_data.py [--to test_data_office]
글은 모두 지어냈다. 긴 표의 줄은 정해 둔 씨앗으로 고르므로 만들 때마다 같다."""

from __future__ import annotations

import argparse
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
from openpyxl.styles import Font
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]
WON, DAY, PERCENT = '#,##0"원"', "yyyy-mm-dd", "0.0%"
FAMILY = "김이박최정강조윤장임한오서신권황안송류홍"
GIVEN = ["민준", "서연", "도윤", "지우", "하은", "시우", "예린", "준호", "수빈", "지훈", "은지", "현우", "다은", "태영", "유진", "성민", "가영", "동혁"]


def book(path: Path, *sheets: dict) -> None:
    """sheets: name, rows(줄의 목록), formats(열 번호 → 서식), hidden, notes(자리 → 글), head(굵게 할 줄)."""
    made = openpyxl.Workbook()
    made.remove(made.active)
    for sheet in sheets:
        page = made.create_sheet(sheet["name"])
        for row in sheet["rows"]:
            page.append(row)
        for column, code in sheet.get("formats", {}).items():
            for (cell,) in page.iter_rows(min_col=column, max_col=column):
                if not isinstance(cell.value, str):
                    cell.number_format = code
        for cell in page[sheet.get("head", 1)]:
            cell.font = Font(bold=True)
        for at, text in sheet.get("notes", {}).items():
            page[at].comment = Comment(text, "작성자")
        for merged in sheet.get("merged", ()):
            page.merge_cells(merged)
        if sheet.get("hidden"):
            page.sheet_state = "hidden"
    path.parent.mkdir(parents=True, exist_ok=True)
    made.save(path)


def deck(path: Path, *slides: dict) -> None:
    """slides: title, lines, table, chart(제목, 항목, 계열), notes, hidden."""
    made = Presentation()
    for number, slide in enumerate(slides):
        layout = made.slide_layouts[0 if number == 0 else 1 if slide.get("lines") else 5]
        page = made.slides.add_slide(layout)
        page.shapes.title.text = slide["title"]
        if slide.get("lines"):
            page.placeholders[1].text = "\n".join(slide["lines"])
        if rows := slide.get("table"):
            grid = page.shapes.add_table(len(rows), len(rows[0]), Inches(.5), Inches(3), Inches(9), Inches(3)).table
            for r, row in enumerate(rows):
                for c, text in enumerate(row):
                    grid.cell(r, c).text = str(text)
        if chart := slide.get("chart"):
            title, names, series = chart
            data = CategoryChartData()
            data.categories = names
            for name, values in series.items():
                data.add_series(name, values)
            drawn = page.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(2), Inches(8), Inches(4), data).chart
            drawn.has_title = True
            drawn.chart_title.text_frame.text = title
        if slide.get("notes"):
            page.notes_slide.notes_text_frame.text = slide["notes"]
        if slide.get("hidden"):
            page._element.set("show", "0")
    path.parent.mkdir(parents=True, exist_ok=True)
    made.save(path)


def people(rng: random.Random, count: int) -> list[str]:
    names = [family + given for family in FAMILY for given in GIVEN]
    return rng.sample(names, count)


def company(to: Path) -> None:
    rng = random.Random(1)
    teams = ["영업부", "개발부", "총무부", "디자인부", "생산부", "품질관리부"]
    items = [("사무용품비", 300), ("출장비", 1800), ("접대비", 900), ("소프트웨어 구독료", 1200), ("교육훈련비", 700), ("통신비", 250)]
    plan = [["2027년 부서별 연간 계획"], [], ["부서", "항목", *[f"{m}월" for m in range(1, 13)], "합계"]]
    for team in teams:
        for item, base in items:
            months = [round(base * rng.uniform(.6, 1.4)) * 1000 for _ in range(12)]
            plan.append([team, item, *months, sum(months)])
    spent = [["일자", "부서", "사용 내역", "금액", "결제 수단", "영수증"]]
    what = ["프린터 토너 구입", "거래처 점심 식사", "택배 발송", "KTX 승차권", "회의실 다과", "모니터 받침대 구입", "명함 인쇄", "주차 요금", "생수 정기 배송", "서버 호스팅 요금"]
    for n in range(140):
        spent.append([date(2026, 7, 1) + timedelta(days=n), rng.choice(teams), rng.choice(what), rng.randint(3, 400) * 1000, rng.choice(["법인카드", "계좌이체"]), "있음"])
    spent[97] = [date(2026, 10, 5), "총무부", "옥상 방수 공사 잔금", 4_800_000, "계좌이체", "세금계산서"]
    spent[131] = [date(2026, 11, 8), "개발부", "노트북 액정 파손 수리", 385_000, "법인카드", "있음"]
    book(to / "회사/최종_수정2.xlsx",
         {"name": "예산", "rows": plan, "formats": {c: WON for c in range(3, 16)}, "head": 3, "merged": ["A1:E1"]},
         {"name": "집행내역", "rows": spent, "formats": {1: DAY, 4: WON}},
         {"name": "검토", "hidden": True, "rows": [["직급", "현재 연봉", "인상률", "조정 후"], ["팀장", 72_000_000, .035, 74_520_000], ["과장", 58_000_000, .041, 60_378_000],
                                                ["대리", 46_000_000, .052, 48_392_000], ["사원", 36_000_000, .06, 38_160_000]], "formats": {2: WON, 3: PERCENT, 4: WON}})
    names = people(rng, 90)
    towns = ["마포구 성산동", "은평구 응암동", "고양시 일산서구", "성남시 분당구", "강서구 화곡동", "노원구 상계동", "부천시 원미구", "안양시 동안구"]
    rows = [["이름", "소속", "직위", "휴대전화", "집 주소", "가족 연락처(관계)", "혈액형"]]
    for name in names:
        rows.append([name, rng.choice(teams), rng.choice(["사원", "대리", "과장", "팀장"]), f"010-{rng.randint(2000, 9999)}-{rng.randint(1000, 9999)}", rng.choice(towns),
                     f"010-{rng.randint(2000, 9999)}-{rng.randint(1000, 9999)} ({rng.choice(['배우자', '부', '모', '형제'])})", rng.choice(["A", "B", "O", "AB"])])
    rows[63][0], rows[63][1], rows[63][4] = "남궁세라", "품질관리부", "제주시 애월읍"
    book(to / "회사/Book1.xlsx", {"name": "Sheet1", "rows": rows})
    parts = ["육각 볼트", "와셔", "베어링", "고무 패킹", "알루미늄 프레임", "전원 케이블", "컨트롤 보드", "방열판", "LED 모듈", "포장 상자", "완충재", "라벨지"]
    rows = [["품번", "품명", "규격", "현재 수량", "최소 보유량", "보관 위치", "비고"]]
    for n in range(110):
        rows.append([f"P-{1000 + n}", rng.choice(parts), rng.choice(["M6", "M8", "M10", "소", "중", "대"]), rng.randint(40, 900), 50, f"{rng.choice('ABCD')}동 {rng.randint(1, 20)}열", None])
    rows[78] = ["P-1077", "실리콘 접착제", "300ml", 6, 50, "C동 11열", "거의 떨어짐, 급히 발주해야 함"]
    rows[40][6] = "습기에 약함. 제습기 옆에 둘 것"
    book(to / "회사/0312.xlsx", {"name": "현황", "rows": rows}, {"name": "입출고", "rows": [
        ["날짜", "품번", "구분", "수량", "담당"], *[[date(2026, 9, 1) + timedelta(days=n), f"P-{rng.randint(1000, 1109)}", rng.choice(["입고", "출고"]), rng.randint(5, 100), rng.choice(names)] for n in range(60)]],
        "formats": {1: DAY}})
    makers = ["한빛전자", "대성산업", "우리포장", "미래물류", "동방인쇄", "새길건설", "푸른식품", "태양유통", "정다운상사", "바른회계법인", "가온디자인", "누리정보통신"]
    rows = [["상호", "대표자", "사업자번호", "담당자", "전화", "거래 품목", "결제 조건"]]
    for n in range(72):
        rows.append([f"{rng.choice(makers)} {rng.choice(['본사', '부산지점', '대전지점', '인천지점'])}", rng.choice(names), f"{rng.randint(100, 899)}-{rng.randint(10, 99)}-{rng.randint(10000, 99999)}", rng.choice(names),
                     f"0{rng.randint(2, 6)}-{rng.randint(200, 999)}-{rng.randint(1000, 9999)}", rng.choice(["부품", "포장재", "인쇄물", "운송", "식자재", "사무기기"]), rng.choice(["월말 정산", "선금 30%", "세금계산서 발행 후 15일"])])
    rows[55] = ["해오름유리", "탁재훈", "417-81-20931", "편서준", "031-555-0188", "강화유리 절단 가공", "현금 선불만 가능"]
    book(to / "회사/list_v2.xlsx", {"name": "Sheet1", "rows": rows})
    shops = ["홍대점", "강남점", "수원점", "대구점", "광주점", "부산서면점"]
    rows = [["매장", "월", "방문객", "판매액", "전년 대비", "특이 사항"]]
    for shop in shops:
        for month in (4, 5, 6):
            rows.append([shop, f"{month}월", rng.randint(2000, 9000), rng.randint(3000, 9000) * 10000, rng.uniform(-.2, .3), None])
    rows[9][5] = "에어컨 고장으로 사흘 동안 문을 닫음"
    rows[16][5] = "인근에 경쟁 매장이 새로 생겨 손님이 줄어듦"
    book(to / "회사/2분기.xlsx", {"name": "매장별", "rows": rows, "formats": {3: "#,##0", 4: '"₩"#,##0', 5: "+0.0%;-0.0%"}})
    book(to / "회사/plan_b.xlsx", {"name": "공정표", "rows": [
        ["단계", "작업", "책임자", "시작", "마감", "진척도", "막힌 점"],
        ["1. 준비", "요구 사항 모으기", "윤태영", date(2026, 9, 1), date(2026, 9, 12), 1, None],
        ["1. 준비", "화면 설계", "서가영", date(2026, 9, 8), date(2026, 9, 26), 1, None],
        ["2. 개발", "결제 모듈 연동", "한동혁", date(2026, 9, 29), date(2026, 10, 24), .6, "카드사 심사가 늦어져 2주 밀림"],
        ["2. 개발", "관리자 화면", "임유진", date(2026, 10, 6), date(2026, 11, 7), .35, None],
        ["3. 시험", "부하 시험", "한동혁", date(2026, 11, 10), date(2026, 11, 21), 0, "시험 장비를 빌려야 함"],
        ["4. 공개", "앱 장터 등록", "윤태영", date(2026, 11, 24), date(2026, 12, 5), 0, None]], "formats": {4: 'm"월" d"일"', 5: 'm"월" d"일"', 6: "0%"}, "merged": ["A2:A3", "A4:A5"]})
    book(to / "회사/Q-2291.xlsx", {"name": "Sheet1", "rows": [
        ["공급가 제안"], ["받는 곳", "도담초등학교 행정실"], ["유효 기간", date(2026, 12, 31)], [], ["품목", "규격", "수량", "단가", "금액"],
        ["높낮이 조절 책상", "1200×600", 30, 184_000, 5_520_000], ["학생용 의자", "5호", 30, 62_000, 1_860_000], ["이동식 칠판", "1800×900", 2, 310_000, 620_000],
        ["설치와 운반", None, 1, 400_000, 400_000], [], ["합계", None, None, None, 8_400_000], ["부가세는 따로입니다. 낡은 가구 수거는 포함하지 않습니다."]],
        "formats": {2: DAY, 4: WON, 5: WON}, "head": 5})
    rows = [["순번", "성명", "부서", "1회차", "2회차", "3회차", "이수 여부"]]
    for n, name in enumerate(rng.sample(names, 45), 1):
        seen = [rng.random() > .15 for _ in range(3)]
        rows.append([n, name, rng.choice(teams), *["O" if s else "X" for s in seen], "이수" if all(seen) else "보충 필요"])
    book(to / "회사/참석.xlsx", {"name": "성희롱 예방", "rows": rows}, {"name": "소방 훈련", "rows": [
        ["장소", "일시", "진행", "내용"], ["본관 지하 주차장", datetime(2026, 10, 21, 14, 0), "방화관리자", "소화기 분사 실습과 완강기 타기"],
        ["별관 3층", datetime(2026, 10, 22, 10, 30), "방화관리자", "비상계단으로 대피하고 인원 확인하기"]], "formats": {2: "yyyy-mm-dd h:mm"}})
    rows = [["시각", "온도", "습도", "전압"]]
    start = datetime(2026, 8, 1)
    for n in range(6000):
        rows.append([start + timedelta(minutes=5 * n), round(rng.gauss(24, 2), 2), round(rng.gauss(50, 6), 1), round(rng.gauss(220, 1.5), 2)])
    rows[4210].append("정전으로 비상 발전기 가동")
    book(to / "회사/log_08.xlsx", {"name": "Sheet1", "rows": rows, "formats": {1: "yyyy-mm-dd h:mm"}})

    deck(to / "회사/0920.pptx",
         {"title": "숨결 S2 공개", "lines": ["더 조용하고 더 얇은 공기청정기", "2026년 9월 20일 상품기획팀"]},
         {"title": "누구를 위한 물건인가", "lines": ["아이를 키우는 30대 부부", "원룸에 사는 직장인", "반려동물과 함께 사는 집"], "notes": "여기서 지난해 사용자 면담 영상을 1분 보여 줄 것"},
         {"title": "달라진 점", "lines": ["밤에는 도서관보다 조용한 18데시벨", "필터를 물로 씻어 다시 쓴다", "두께 11센티미터로 벽에 걸 수 있다"]},
         {"title": "가격과 판매처", "table": [["모델", "정가", "판매처"], ["S2 기본형", "289,000원", "온라인 몰"], ["S2 대용량", "429,000원", "백화점, 대형 마트"]]},
         {"title": "부품별 원가", "hidden": True, "table": [["부품", "단가"], ["모터", "31,000원"], ["필터", "12,500원"], ["기판", "18,200원"]], "notes": "외부 발표에서는 숨긴다. 질문이 나와도 숫자는 말하지 않는다."},
         {"title": "앞으로의 일정", "lines": ["10월 2일 예약 판매 시작", "10월 중순 첫 배송", "12월 일본 수출"]})
    deck(to / "회사/deck_final.pptx",
         {"title": "상반기 마케팅 전략", "lines": ["브랜드전략실"]},
         {"title": "지난 시즌 돌아보기", "lines": ["배너 광고의 클릭률이 절반으로 떨어졌다", "입소문으로 온 고객이 가장 오래 남았다"]},
         {"title": "고객이 알게 된 경로", "chart": ("신규 고객 유입 경로", ["지인 추천", "검색", "인스타그램", "전단지"], {"2025년": (31, 28, 22, 19), "2026년": (42, 25, 27, 6)})},
         {"title": "올해 할 일", "lines": ["동네 빵집과 함께 쿠폰 행사", "단골에게 손편지 보내기", "전단지 예산을 없애고 짧은 영상에 쓰기"], "notes": "손편지는 대표님 아이디어. 비용은 한 통에 2천 원 안쪽."},
         {"title": "성과를 재는 법", "lines": ["석 달 뒤 다시 찾아온 비율", "추천 코드로 들어온 가입자 수"]})
    deck(to / "회사/kickoff.pptx",
         {"title": "전산 시스템 교체 첫 모임", "lines": ["2026년 11월 3일 대회의실"]},
         {"title": "왜 바꾸나", "lines": ["지금 프로그램은 2011년에 들여와 더는 지원이 없다", "월말 마감에 나흘이 걸린다", "창고와 회계의 숫자가 서로 맞지 않는다"]},
         {"title": "맡은 일", "table": [["역할", "이름", "할 일"], ["총괄", "장성민 팀장", "범위와 예산 결정"], ["자료 옮기기", "권예린 과장", "옛 거래 기록 15년 치 정리"], ["교육", "오다은 대리", "부서마다 사용법 안내"]]},
         {"title": "걱정되는 점", "lines": ["옛 자료의 품번이 겹쳐 그대로 옮길 수 없다", "연말 결산과 시기가 겹친다"], "notes": "결산 담당자가 강하게 반대함. 1월로 미루는 안도 준비해 둘 것."},
         {"title": "다음 모임", "lines": ["11월 17일 오후 2시", "업체 세 곳의 제안을 견주어 보기"]})
    deck(to / "회사/안내_2.pptx",
         {"title": "작업장에서 다치지 않으려면", "lines": ["생산부 정기 교육"]},
         {"title": "기계를 만지기 전에", "lines": ["전원을 내리고 자물쇠를 건다", "장갑이 말려 들어갈 수 있는 회전 기계에서는 장갑을 벗는다"]},
         {"title": "무거운 것 들기", "lines": ["허리가 아니라 무릎을 굽혀 든다", "25킬로그램이 넘으면 둘이 든다"]},
         {"title": "화학 약품이 눈에 들어갔을 때", "lines": ["흐르는 물로 15분 넘게 씻는다", "비비지 않는다", "물질안전보건자료를 들고 병원에 간다"]},
         {"title": "지난해 사고", "chart": ("사고 종류별 건수", ["끼임", "넘어짐", "베임", "화상"], {"건수": (3, 7, 5, 1)})})
    deck(to / "회사/IR_short.pptx",
         {"title": "텃밭지기", "lines": ["도시 농부를 위한 씨앗 구독 서비스"]},
         {"title": "문제", "lines": ["베란다에서 채소를 키우다 석 달 안에 그만두는 사람이 열에 일곱"]},
         {"title": "우리의 답", "lines": ["계절에 맞는 모종과 흙을 달마다 문 앞에", "잎 사진을 찍으면 병을 알려 주는 앱"]},
         {"title": "돈 버는 방법", "lines": ["월 1만 9천 원 구독료", "화분과 비료 판매 수수료"]},
         {"title": "필요한 투자", "lines": ["8억 원", "온실 임대와 개발자 두 명 채용에 쓴다"], "notes": "지분은 12퍼센트까지 줄 수 있다. 먼저 말하지 말 것."})
    deck(to / "회사/welcome.pptx",
         {"title": "새로 오신 것을 환영합니다", "lines": ["인사팀"]},
         {"title": "첫날 할 일", "lines": ["출입증 사진 찍기", "노트북과 이메일 계정 받기", "점심은 짝꿍 선배와 함께"]},
         {"title": "쉬는 날", "lines": ["입사하고 한 달을 채울 때마다 연차 하루", "경조사 휴가는 따로", "반반차는 두 시간 단위"]},
         {"title": "복지", "lines": ["도서 구입비 분기마다 10만 원", "독감 예방 접종", "사내 어린이집은 대기 신청"]},
         {"title": "궁금할 때", "lines": ["급여는 재무팀", "컴퓨터 고장은 전산 도움방 내선 7119"]})
    deck(to / "회사/report_1014.pptx",
         {"title": "10월 14일 서비스 중단 보고", "lines": ["운영팀"]},
         {"title": "무슨 일이 있었나", "lines": ["오전 9시 12분부터 47분 동안 로그인이 되지 않았다", "문의 전화 312통"]},
         {"title": "원인", "lines": ["보안 인증서의 기한이 지난밤에 끝났다", "알림 메일이 퇴사자의 편지함으로 가고 있었다"]},
         {"title": "다시 일어나지 않게", "lines": ["인증서 갱신을 자동으로 바꾼다", "알림을 공용 채널로 보낸다", "분기마다 만료 목록을 점검한다"]})


def school(to: Path) -> None:
    rng = random.Random(2)
    names = people(rng, 32)
    rows = [["번호", "이름", "국어", "수학", "영어", "과학", "평균"]]
    for n, name in enumerate(names, 1):
        marks = [rng.randint(45, 100) for _ in range(4)]
        rows.append([n, name, *marks, sum(marks) / 4])
    book(to / "학교/sheet_a.xlsx", {"name": "2학년 3반", "rows": rows, "formats": {7: "0.0"}, "notes": {"D9": "시험 날 독감으로 결석해서 다시 본 점수입니다.", "C15": "서술형 채점을 다시 해 달라는 요청이 있었음"}})
    rows = [["화분", "빛의 색", "심은 날", "7일째 키(cm)", "14일째 키(cm)", "잎의 수", "관찰"]]
    for n in range(24):
        color = ["빨강", "파랑", "초록", "흰색"][n % 4]
        rows.append([f"{n + 1}번", color, date(2026, 5, 4), round(rng.uniform(2, 5), 1), round(rng.uniform(6, 14) * (.6 if color == "초록" else 1), 1), rng.randint(2, 8), None])
    rows[7][6] = "잎 끝이 노랗게 말라 물을 줄임"
    book(to / "학교/실험2.xlsx", {"name": "강낭콩", "rows": rows, "formats": {3: 'm"월" d"일"'}},
         {"name": "정리", "rows": [["빛의 색", "평균 키(cm)"], ["빨강", 11.2], ["파랑", 10.8], ["초록", 6.1], ["흰색", 10.5], [], ["초록빛은 잎이 거의 되비추어 자라는 데 쓰이지 못한다."]]})
    says = ["급식 줄이 너무 길어요", "도서관을 저녁 8시까지 열어 주세요", "체육관 바닥이 미끄러워요", "매점에 과일을 팔면 좋겠어요", "화장실 휴지가 자주 떨어져요", "자전거 세울 곳이 모자라요"]
    rows = [["응답 시각", "학년", "만족도(5점)", "바라는 점"]]
    for n in range(80):
        rows.append([datetime(2026, 6, 1, 9) + timedelta(minutes=17 * n), f"{rng.randint(1, 3)}학년", rng.randint(1, 5), rng.choice(says)])
    rows[58][3] = "교실 창문에 방충망이 없어서 여름에 모기가 들어와요"
    book(to / "학교/응답(1).xlsx", {"name": "설문지 응답 시트1", "rows": rows, "formats": {1: "yyyy. m. d AM/PM h:mm:ss"}})

    deck(to / "학교/3주차.pptx",
         {"title": "식물은 어떻게 먹고 사나", "lines": ["생명과학 1단원"]},
         {"title": "잎 속의 공장", "lines": ["엽록체의 틸라코이드에서 빛을 받아 물을 쪼갠다", "스트로마에서 이산화탄소를 묶어 포도당을 만든다"]},
         {"title": "기공", "lines": ["잎 뒷면의 작은 구멍", "낮에 열려 이산화탄소를 들이고 수증기를 내보낸다", "가물면 닫힌다"]},
         {"title": "확인 문제", "lines": ["밤에도 산소가 나올까?", "초록 잎이 초록으로 보이는 까닭은?"], "notes": "답: 밤에는 나오지 않는다. 학생들이 호흡과 자주 헷갈리니 칠판에 그림으로 견주어 줄 것."})
    deck(to / "학교/조3.pptx",
         {"title": "조선 후기의 장사꾼들", "lines": ["한국사 3조"]},
         {"title": "보부상", "lines": ["봇짐과 등짐을 지고 장과 장 사이를 걸었다", "닷새마다 서는 장이 전국에 천 곳이 넘었다"]},
         {"title": "개성 상인", "lines": ["인삼을 키워 청나라에 팔았다", "사개치부법이라는 그들만의 장부를 썼다"]},
         {"title": "상평통보", "lines": ["숙종 때부터 널리 쓰였다", "돈이 모자라 값이 오르는 전황이 일어나기도 했다"]},
         {"title": "나눈 일", "table": [["이름", "맡은 부분"], ["송하은", "자료 찾기"], ["조시우", "발표"], ["안지우", "그림과 편집"]]})
    deck(to / "학교/week10.pptx",
         {"title": "우연일까 아닐까", "lines": ["통계학 입문 10주"]},
         {"title": "귀무가설", "lines": ["차이가 없다고 먼저 가정한다", "자료가 그 가정과 얼마나 어긋나는지 본다"]},
         {"title": "유의 확률", "lines": ["가정이 맞을 때 이만큼 드문 결과가 나올 확률", "0.05보다 작으면 가정을 버린다", "효과의 크기를 말해 주지는 않는다"]},
         {"title": "두 가지 잘못", "lines": ["없는 차이를 있다고 하기", "있는 차이를 놓치기"], "notes": "화재 경보기 비유: 불이 없는데 울리는 것과 불이 났는데 울리지 않는 것."})
    deck(to / "학교/1학기_상담.pptx",
         {"title": "학부모님께", "lines": ["2026년 1학기"]},
         {"title": "고교학점제", "lines": ["3년 동안 192학점을 채워야 졸업한다", "듣고 싶은 과목을 스스로 고른다"]},
         {"title": "체험 학습", "lines": ["5월 셋째 주 경주", "버스로 이동하고 숙소는 네 명씩"]},
         {"title": "부탁드립니다", "lines": ["아침을 꼭 먹여 보내 주세요", "휴대전화는 조회 때 걷고 종례 때 돌려줍니다"]})


def home(to: Path) -> None:
    rng = random.Random(3)
    sheets = []
    for month in range(1, 13):
        rows = [["날짜", "쓴 곳", "분류", "금액", "메모"]]
        for n in range(28):
            place, sort, most = rng.choice([("동네 마트", "식비", 90), ("버스·지하철", "교통비", 5), ("약국", "의료비", 20), ("카페", "식비", 15), ("온라인 서점", "문화", 40), ("주유소", "교통비", 80)])
            rows.append([date(2026, month, n + 1), place, sort, rng.randint(2, most) * 1000, None])
        sheets.append({"name": f"{month}월", "rows": rows, "formats": {1: 'm"/"d', 4: "#,##0"}})
    sheets[4]["rows"][15] = [date(2026, 5, 15), "꽃집", "경조사", 45000, "담임 선생님 카네이션"]
    sheets[8]["rows"][20] = [date(2026, 9, 20), "정비소", "수리비", 180000, "세탁기 배수 펌프 교체"]
    book(to / "집/2026.xlsx", *sheets)
    book(to / "집/11월.xlsx", {"name": "하루하루", "rows": [
        ["날", "시각", "어디", "무엇을", "예약 번호"], ["첫째 날", time(7, 40), "김포공항", "제주행 비행기", "KE1207"], ["첫째 날", time(12, 0), "동문시장", "고기국수", None],
        ["첫째 날", time(15, 30), "함덕 해변", "산책하고 숙소로", "HD-5521"], ["둘째 날", time(6, 0), "성산일출봉", "해돋이 보기. 손전등 챙기기", None], ["둘째 날", time(13, 0), "우도", "전기 자전거 빌리기", "UD-88"],
        ["셋째 날", time(11, 0), "빛의 벙커", "미술 전시", "B-1029"], ["셋째 날", time(18, 20), "제주공항", "집으로", "KE1256"]], "formats": {2: "h:mm"}},
        {"name": "챙길 것", "rows": [["물건", "개수", "챙겼나"], ["바람막이", 3, "O"], ["멀미약", 1, None], ["충전기", 2, "O"], ["아이 여벌 옷", 4, None], ["우산", 2, None]]})
    book(to / "집/체크.xlsx", {"name": "Sheet1", "rows": [
        ["언제", "할 일", "누가", "끝"], ["두 달 전", "집주인에게 나간다고 알리기", "나", "O"], ["한 달 전", "포장 이사 업체 세 곳에 물어보기", "나", "O"], ["2주 전", "인터넷 옮겨 달라고 신청", "언니", None],
        ["2주 전", "대형 폐기물 스티커 사기", "나", None], ["일주일 전", "냉장고 비우기", "함께", None], ["당일", "도시가스 잠그고 계량기 사진 찍기", "나", None], ["당일", "보증금 돌려받기", "나", None], ["다음 날", "전입 신고와 확정 일자", "언니", None]]})
    rows = [["날짜", "주행 거리(km)", "한 일", "비용", "다음에 할 때"]]
    for n, (what, cost) in enumerate([("엔진 오일 교환", 85000), ("앞 타이어 두 짝 교체", 260000), ("와이퍼 교체", 24000), ("에어컨 필터 교체", 18000), ("브레이크 패드 교체", 140000), ("배터리 교체", 130000), ("정기 검사", 35000)]):
        rows.append([date(2025, 3, 10) + timedelta(days=83 * n), 41000 + 3100 * n, what, cost, None])
    rows[5][4] = "4만 km 뒤, 삐 소리가 나면 더 일찍"
    book(to / "집/K3.xlsx", {"name": "기록", "rows": rows, "formats": {1: DAY, 2: "#,##0", 4: WON}})
    rows = [["제목", "지은이", "다 읽은 날", "별점", "한 줄"]]
    for title, author, stars, line in [("밤의 수영장", "도하린", 4, "잠이 오지 않는 사람들이 물속에서 비밀을 나눈다"), ("흙 한 줌", "배문성", 5, "할아버지의 논을 물려받은 손자의 사계절"), ("느린 우체통", "진세아", 3, "일 년 뒤에 도착하는 편지가 이어 준 두 가족"),
                                      ("달의 뒷면", "구자윤", 4, "혼자 탐사선을 지키는 기관사의 일기"), ("식탁 위의 세계사", "모은찬", 5, "감자와 설탕이 나라를 바꾼 이야기")]:
        rows.append([title, author, date(2026, rng.randint(1, 12), rng.randint(1, 28)), stars, line])
    book(to / "집/읽은것.xlsx", {"name": "Sheet1", "rows": rows, "formats": {3: 'yyyy"년" m"월" d"일"', 4: '"★" 0'}})
    deck(to / "집/행사_순서.pptx",
         {"title": "준호와 수빈", "lines": ["2026년 10월 31일 낮 12시"]},
         {"title": "차례", "lines": ["양가 어머니 촛불 켜기", "신랑 신부 함께 걸어 들어오기", "서로에게 쓴 편지 읽기", "친구들의 축가", "부모님께 인사"]},
         {"title": "맡은 사람", "table": [["무엇", "누구"], ["사회", "대학 친구 류성민"], ["축가", "합창 동아리"], ["사진", "사촌 형"]], "notes": "사회자에게 마이크 시험은 11시 20분이라고 다시 알려 줄 것"})
    deck(to / "집/모임.pptx",
         {"title": "가을 산행", "lines": ["산바람 모임"]},
         {"title": "코스", "lines": ["북한산 백운대 네 시간 반", "가파른 쇠줄 구간이 있어 장갑이 필요하다"]},
         {"title": "회비", "table": [["항목", "금액"], ["점심", "12,000원"], ["버스 대절", "15,000원"], ["보험", "1,500원"]]},
         {"title": "비가 오면", "lines": ["전날 저녁 8시에 단체방에서 정한다", "취소하면 둘레길과 파전으로 바꾼다"]})


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--to", type=Path, default=ROOT / "test_data_office")
    to = parser.parse_args().to
    for make in (company, school, home):
        make(to)
    print(f"{sum(1 for path in to.rglob('*.*') if path.is_file())} files in {to.name}")


if __name__ == "__main__":
    main()
