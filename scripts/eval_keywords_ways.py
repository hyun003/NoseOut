"""나눠 찾은 결과의 순서를 정하는 더 많은 방법을 견준다 (7단계). 앞의 네 가지는 scripts/eval_keywords_order.py.

약한 비슷함이 긴 파일을 위로 올리는 것을 막는 방법들:
- 마: 뜻으로 나온 것으로 세는 기준을 높인다 (z)
- 바: 세지 않고 키워드마다의 점수를 부드럽게 눌러 더한다 (로지스틱: 가운데 c, 폭 t)
- 사: 어느 검색어에나 조금씩 걸리는 구간을 깎는다. 평범한 검색어(BANK)에 대한 그 구간의 점수를 미리 재어 뺀다 (CSLS, QB-Norm) 또는 나눈다
- 아: 마와 같게 세고, 나온 수가 같으면 쉼표만 뺀 한 문장의 순서
- 자: 그 키워드로 가장 잘 맞은 파일의 점수에 견주어 너무 낮은 것은 세지 않는다
- 차: 구간이 많은 파일일수록 기준을 높인다. 구간 하나가 우연히 기준을 넘을 확률을 구간 수로 나눈다 (Šidák)
제품의 검색 코드는 바꾸지 않는다.

값은 이미 본 evals/keywords.json과 keywords-order.json에서만 고르고, 정한 것을 evals/keywords-ways.json으로 한 번 잰다.

usage: .venv\\Scripts\\python scripts\\eval_keywords_ways.py --explore | --index | --final keywords-ways.json | --small keywords-ways.json | --edge keywords-ways.json | --speed
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from eval_keywords import best, check, copied, grow, need, need_engine, touches  # noqa: E402
from eval_keywords_order import LONG, LONG_SECONDS, NEAR, ahead, together  # noqa: E402
from eval_korean import LIMIT, ROOT, build, make  # noqa: E402

from noseout import engine, prompts, searcher  # noqa: E402
from noseout.store import IndexStore  # noqa: E402

SEEN = ("keywords.json", "keywords-order.json")      # 값을 고른 질문
LAST = "keywords-ways.json"                          # 마지막에 한 번만 본 질문
# 평범한 검색어. 평가 질문의 낱말과 겹치는 것은 쓰기 전에 뺀다(bank())
BANK = """가방 가위 가족사진 간판 감자 강의 계산기 계약서 고구마 골목 공항 과자 교실 구두 구름 국수 군인 귤 그네 그림책 극장 글씨 기념일 김치 나무 나비 낚시 냄비 냉장고 노을
노트북 놀이터 농구 눈물 다이어트 단추 달력 달리기 담배 당근 대문 도로 도서관 도시락 독서 돈 동전 두통 드라마 딸기 떡국 라디오 라면 로봇 립스틱 마늘 마스크 만화 망치 머리카락 메뉴판 면접 모래 모자
목걸이 목욕 무지개 물고기 미역국 바나나 바지 박물관 반지 발표 밤하늘 방학 배추 버튼 번개 베개 벽돌 별 병원 보리밭 복숭아 봉투 부엌 분수 비누 비빔밥 비행기 빨래 사과 사무실 사전 산책 상자 색연필 샌드위치
생선 서랍 선물 선생님 설거지 세금 소금 소나무 소파 손가락 수건 수박 수술 숟가락 숲 스키 시계 시골집 신문 신발 쌀 아기 아파트 안개 안경 야구 약국 양말 어린이집 엘리베이터 여름휴가 여행 가방 연필 열쇠
영수증 영화 옥수수 옷장 와인 외투 요리 우체국 운동화 웃는 얼굴 월급 유리창 은행 음악회 의자 이불 이사 인형 일기예보 자동차 작업복 장갑 저녁밥 전화기 접시 젓가락 정류장 정원 졸업식 주차장 주스 지갑 지도 지붕 지하철
집들이 창문 채소 책상 청소 초콜릿 추석 춤 치마 치약 친구 침대 칠판 칫솔 카메라 커튼 컵 컴퓨터 콩나물 크리스마스 태풍 택시 토마토 통장 튀김 트럭 파도 파티 팔찌 편지 포도 프린터 필통 학교 한복 할인 행진 향수
현관 형광등 호수 화분 화장실 회사 회의 휴지""".split()
TRY_C, TRY_T = (2.5, 3.0, 3.5), (0.15, 0.3, 0.6)


def bank(asked: list[str]) -> list[str]:
    used = {part for text in asked for part in text.split()} | {text.replace(" ", "") for text in asked}
    return [word for word in dict.fromkeys(BANK) if len(word) > 1 and not any(word in part or part in word for part in used)]


class Even(searcher.Searcher):
    """구간마다 평범한 검색어에 걸리는 만큼을 깎는 검색기. 받아쓴 문장의 눈금은 그대로 둔다."""
    hub: np.ndarray | None = None
    plain_hub: np.ndarray | None = None      # 눈금을 채우는 평범한 글(searcher.ordinary)에서 깎을 것
    listen: float = 0.0                      # 다 받아쓴 파일의 30초 소리 창에서 더 요구하는 z: 말은 문장으로 찾으므로 창은 뚜렷한 소리일 때만 본다
    apart = False                            # 종류(글, 그림, 소리)마다 폭을 따로 맞춘다

    def _meaning(self, query, scores=None):
        scores, z, centre = super()._meaning(query, scores)
        if self.hub is not None:
            even = scores - self.hub
            centered, mean, deviation = searcher.spread(even, self.row_modality, self.row_sets_scale)
            z = (centered - mean) / deviation
            lacking = max(0, searcher.ENOUGH - int(self.row_sets_scale.sum()))
            if lacking:
                filled, mean, deviation = searcher.spread(np.concatenate([even, searcher.ordinary()[:lacking] @ query - self.plain_hub[:lacking]]),
                                                          np.concatenate([self.row_modality, np.full(lacking, "text")]),
                                                          np.concatenate([self.row_sets_scale, np.ones(lacking, bool)]))
                z = np.maximum(z, (filled[:len(scores)] - mean) / deviation)
            if self.apart:
                for kind in np.unique(self.row_modality):
                    rows = self.row_modality == kind
                    if rows.sum() >= 20:
                        z[rows] /= max(float(z[rows & self.row_sets_scale].std()), .5)
            if self.listen and len(self.spoken.done):
                z[(self.row_modality == "audio") & np.isin(self.row_file, list(self.spoken.done))] -= self.listen
        return scores, z, centre

    def near(self, files: list[int], each: list, counted: list[set[int]]) -> dict[int, int]:
        """Searcher._together와 같되, 나온 것으로 센 키워드의 자리만 본다: 줄에 '없음'인 키워드가 함께 나온 수에 들어가지 않게."""
        out: dict[tuple[int, ...], list[int]] = {}
        for file in files:
            inside = [n for n, held in enumerate(counted) if file in held]
            out.setdefault(tuple(inside), []).append(file)
        return {file: number for inside, some in out.items() if len(inside) > 1 for file, (number, _, _) in self._together(some, [each[n] for n in inside]).items()}


def hubs(matrix: np.ndarray, plain: np.ndarray, level: np.ndarray | None = None, top: int = 10) -> tuple[np.ndarray, np.ndarray]:
    """구간마다 평범한 검색어 가운데 가장 가까운 `top`개와의 코사인의 평균. 둘째 것은 그 검색어에서 몇 번째로 가까운 구간이었는지의 가장 앞."""
    each = np.concatenate([matrix[start:start + 8192].astype(np.float32) @ plain.T for start in range(0, len(matrix), 8192)])
    if level is None:
        level = np.zeros(len(plain), np.float32)
    first = (-each).argsort(axis=0).argsort(axis=0).min(axis=1)
    return np.sort(each - level, axis=1)[:, -top:].mean(axis=1), first


def embed(texts: list[str]) -> dict[str, np.ndarray]:
    """검색어의 벡터. 한 번 만든 것은 .tmp에 두고 다시 쓴다."""
    kept = ROOT / ".tmp" / "keywords-ways-vectors.npz"
    have: dict[str, np.ndarray] = {}
    if kept.exists():
        with np.load(kept) as saved:
            have = dict(zip(saved["texts"].tolist(), saved["vectors"]))
    lacking = [text for text in dict.fromkeys(texts) if text not in have]
    if lacking:
        need_engine()
        with engine.Embedder(engine.ServerConfig(media_model=None)) as embedder:
            have |= dict(zip(lacking, (np.asarray(v, np.float32) for v in embedder.embed_texts([prompts.query(text) for text in lacking]))))
        np.savez(kept, texts=np.array(list(have)), vectors=np.stack(list(have.values())))
    return {text: have[text] for text in texts}


def strict(count: int, gate: float) -> float:
    """구간 하나일 때 `gate`와 같은 만큼만 우연을 허락하는 기준."""
    chance = statistics.NormalDist().cdf(-gate)
    return -statistics.NormalDist().inv_cdf(1 - (1 - chance) ** (1 / count)) if count > 1 else gate


class One:
    """질문 하나의 재료: 키워드마다 가장 낮은 기준(z 2.0)으로 찾은 것."""

    def __init__(self, find: searcher.Searcher, words: list[str], vectors: list[np.ndarray], rows: dict[int, int]):
        self.find, self.rows = find, rows
        scores = find._scores(np.stack(vectors, axis=1))
        self.scores, self.words, self.vectors, self.kept = scores, words, vectors, {}

    def at(self, gate: float) -> list:
        if gate not in self.kept:
            self.kept[gate] = [self.find._rank(word, self.vectors[i], None, gate, False, None, self.scores[:, i], {}) for i, word in enumerate(self.words)]
        return self.kept[gate]

    def counted(self, way: str, value: float) -> list[set[int]]:
        """키워드마다 나온 것으로 세는 파일."""
        if way == "z":
            return [set(found.scored) for found in self.at(value)]
        low = self.at(2.0)
        firm = [set(found.scored) for found in self.at(99.0)]         # 글자나 말이 맞은 것은 언제나 센다
        if way == "자":
            return [sure | {f for f, s in found.scored.items() if s >= value * max(found.scored.values())} for sure, found in zip(firm, low)]
        return [sure | {f for f in found.scored if found.best.get(f, (0,))[0] >= strict(self.rows[f], value)} for sure, found in zip(firm, low)]

    def order(self, counted: list[set[int]], gate: float, second: dict[int, int] | None = None, show: float | None = None) -> list[int]:
        count, each = Counter(f for files in counted for f in files), self.at(gate)
        score = {f: sum(found.scored.get(f, 0.0) for files, found in zip(counted, each) if f in files) for f in count}
        if second is not None:
            return sorted(count, key=lambda f: (-count[f], second.get(f, 10**9), -score[f], f))
        near = self.find.near([f for f, n in count.items() if n > 1], self.at(show or gate), counted)
        return sorted(count, key=lambda f: (-count[f], -near.get(f, 1), -score[f], f))

    def soft(self, c: float, t: float) -> list[int]:
        each = self.at(2.0)
        total: Counter = Counter()
        for found in each:
            for f, score in found.scored.items():
                total[f] += 1 / (1 + math.exp(min((c - score) / t, 50)))
        near = self.find.near(list(total), each, [set(found.scored) for found in each])
        return sorted(total, key=lambda f: (-round(total[f], 2), -near.get(f, 1), -total[f], f))


def ways(one: One, joined: list[int]) -> dict[str, tuple[list[int], list[set[int]] | None]]:
    out: dict = {}
    for gate in (2.0, 2.5, 3.0, 3.5):
        counted = one.counted("z", gate)
        out[f"{'가' if gate == 2 else '마'} z{gate}"] = one.order(counted, gate), counted
    second = {f: i for i, f in enumerate(joined)}
    first = out["가 z2.0"][0]
    out["나"] = [*joined[:LIMIT], *(f for f in first if second.get(f, LIMIT) >= LIMIT)], None
    for gate in (2.5, 3.0):
        counted = one.counted("z", gate)
        out[f"아 z{gate}"] = one.order(counted, gate, second), counted
    for c in TRY_C:
        for t in TRY_T:
            out[f"바 c{c} t{t}"] = one.soft(c, t), None
    for share in (.5, .6, .7):
        counted = one.counted("자", share)
        out[f"자 {share}"] = one.order(counted, 2.0), counted
    for gate in (2.0, 2.33, 2.5):
        counted = one.counted("차", gate)
        out[f"차 {gate}"] = one.order(counted, gate), counted
    return out


def load(name: str) -> tuple[dict, dict, Path]:
    evals = json.loads((ROOT / "evals" / name).read_text(encoding="utf-8"))
    times = json.loads((ROOT / "evals" / evals["times"]).read_text(encoding="utf-8"))
    check({**evals, "queries": [{**q, "expect": [*q["expect"], *q.get("far", [])]} for q in evals["queries"]]}, times, (ROOT / evals["base"]).resolve())
    return evals, times, (ROOT / evals["base"]).resolve()


def measure(db: Path, names: tuple[str, ...]) -> dict:
    out: dict = {}
    with IndexStore(db) as store:
        find = Even(store)
        rows = Counter(find.row_file.tolist())
        size = Counter(rows)
        size.update(find.spoken.file.tolist())
        for (file,) in store.db.execute("SELECT id FROM files WHERE CAST(json_extract(info, '$.duration') AS REAL) >= ?", (LONG_SECONDS,)):
            size[file] = max(size[file], 1000)
        sets = {name: load(name) for name in names}
        asked = sorted({text for evals, _, _ in sets.values() for q in evals["queries"] for text in [*q["words"], " ".join(q["words"])]})
        plain = list(dict.fromkeys(BANK))
        vectors = embed([*asked, *plain])
        all_plain = np.stack([vectors[word] for word in plain])
        apart = np.isin(plain, bank(asked))
        words_too = np.concatenate([all_plain, np.stack([vectors[text] for text in asked if len(text.split()) < 3])])
        top, first = hubs(find.matrix, all_plain)
        floor = float(np.median(top))
        even = {"위10": top, "위5": hubs(find.matrix, all_plain, top=5)[0], "위20": hubs(find.matrix, all_plain, top=20)[0],
                "질문말뺌": hubs(find.matrix, all_plain[apart])[0], "질문말넣음": hubs(find.matrix, words_too)[0],
                "반ㄱ": hubs(find.matrix, all_plain[::2])[0], "반ㄴ": hubs(find.matrix, all_plain[1::2])[0],
                **{f"윗자리{k}만": np.where(first < k, np.maximum(top, floor), floor) for k in (1, 5, 20)}}
        path = dict(store.db.execute("SELECT id, path FROM files"))
        byname = {full: file for file, full in path.items()}
        print("평범한 검색어", len(plain), "질문의 말을 뺀 것", int(apart.sum()), "구간", len(find.matrix), "윗자리 1·5·20", [int((first < k).sum()) for k in (1, 5, 20)])
        for name, (evals, times, base) in sets.items():
            number = {Path(full).relative_to(base).as_posix(): file for file, full in path.items() if Path(full).is_relative_to(base)}
            clips = {file: held for file, held in times.items() if file.startswith(("영상/", "녹음/"))}
            each: dict[str, list[dict]] = {}
            for q in evals["queries"]:
                words, text = q["words"], " ".join(q["words"])
                find.hub = None
                joined = [byname[hit.path] for hit in find.search(text, vectors[text], limit=10_000)]
                real = [word for word in words if word not in q.get("missing", [])]
                expect = {number[file] for file in q["expect"]}
                full = [number[file] for file, held in clips.items() if all(word in held for word in real) and together(held, real)]
                single = [number[file] for file, held in clips.items() if sum(word in held or word + "?" in held for word in real) == 1]
                found = ways(One(find, words, [vectors[word] for word in words], rows), joined)
                second = {f: i for i, f in enumerate(joined)}
                for label, find.hub in even.items():
                    one = One(find, words, [vectors[word] for word in words], rows)
                    for gate in (2.5, 3.0):
                        counted = one.counted("z", gate)
                        found[f"사 {label} z{gate}"] = one.order(counted, gate), counted
                        if label == "위10":
                            found[f"사아 {label} z{gate}"] = one.order(counted, gate, second), counted
                    if label == "위10":
                        for c in (2.5, 3.0):
                            found[f"사바 {label} c{c}"] = one.soft(c, .3), None
                for way, (order, counted) in found.items():
                    place = {file: i + 1 for i, file in enumerate(order[:LIMIT])}
                    rank = min((place[file] for file in expect if file in place), default=None)
                    above = [file for file in order[:(rank or LIMIT + 1) - 1] if size[file] >= LONG and file not in expect]
                    row = {"q": text, "tag": q["tag"], "rank": rank, "long": len(above),
                           "pairs": ahead(place, full, single), "of": len(full) * len(single)}
                    if counted is not None:
                        row["held"] = [0, 0, 0, 0]
                        for word, files in zip(words, counted):
                            for file, held in times.items():
                                if word in held:
                                    row["held"][0] += number[file] not in files
                                    row["held"][1] += 1
                                elif word + "?" not in held:
                                    row["held"][2] += number[file] in files
                                    row["held"][3] += 1
                    each.setdefault(way, []).append(row)
            out[name] = {way: total(rows_) for way, rows_ in each.items()}
            out[name + " 질문"] = {way: [[r["rank"], r["long"]] for r in rows_] for way, rows_ in each.items()}
    return out


class Few(Even):
    """고른 파일만 색인한 것처럼 찾는다 (scripts/eval_small.py와 같은 방법)."""
    PER_ROW = ("row_segment", "row_file", "row_modality", "row_sets_scale", "row_span", "row_placed", "matrix")
    chosen: set[int] | None = None

    def keep(self, top: np.ndarray, plain_hub: np.ndarray) -> None:
        self.whole, self.top, self.plain_hub = {name: getattr(self, name) for name in self.PER_ROW}, top, plain_hub

    def choose(self, files: list[int], even: bool) -> None:
        rows = np.isin(self.whole["row_file"], files)
        for name, each in self.whole.items():
            setattr(self, name, each[rows])
        self.hub, self.chosen = self.top[rows] if even else None, set(files)

    def _rank(self, text, query_vector, kinds, z_gate, prefix_last, allowed_files, scores=None, every=False):
        return super()._rank(text, query_vector, kinds, z_gate, prefix_last, self.chosen if allowed_files is None else allowed_files, scores, every)


TRY_FEW = (60, 100, 200, 400)
SIZES, ROUNDS = (1, 2, 3, 5, 10, 20), 3
FINAL = {"가": (False, 2.0, False), "마": (False, 3.0, False), "아": (False, 3.0, True), "사마": (True, 3.5, False)}      # 깎는가, 기준, 나온 수가 같으면 한 문장 점수로
FEW = 100                       # 마와 아는 구간이 이보다 적은 색인에서는 2.0으로 센다 (이미 본 질문에서 정했다)


def small(db: Path, name: str, ways: dict = FINAL, tried: bool = False) -> dict:
    """파일이 몇 개뿐일 때: 정답 하나와 아무 파일을 섞어 가며 1위, 있는데 없다고 한 비율, 없는데 있다고 한 비율."""
    evals, times, base = load(name)
    random, out = np.random.default_rng(1), {}
    with IndexStore(db) as store:
        find = Few(store)
        asked = sorted({text for q in evals["queries"] for text in [*q["words"], " ".join(q["words"])]})
        vectors = embed([*asked, *dict.fromkeys(BANK)])
        plain = np.stack([vectors[word] for word in dict.fromkeys(BANK)])
        find.keep(hubs(find.matrix, plain)[0], hubs(searcher.ordinary(), plain)[0])
        path = dict(store.db.execute("SELECT id, path FROM files WHERE state = 'done'"))
        number = {Path(full).relative_to(base).as_posix(): file for file, full in path.items() if Path(full).is_relative_to(base)}
        known = {number[file]: held for file, held in times.items()}
        ways = {**ways, **{f"{way} {few}개부터": ways[way] for way in ("마", "아") for few in (TRY_FEW if tried else (FEW,))}}
        for size in SIZES:
            rows = []
            seen = {way: np.zeros(6, int) for way in ways}
            few = {way: np.zeros(2, int) for way in ways}
            for q in evals["queries"]:
                words, answers = q["words"], {number[file] for file in [*q["expect"], *q.get("far", [])]}
                others = [file for file in path if file not in answers]
                for turn in range(ROUNDS):
                    answer = number[q["expect"][turn % len(q["expect"])]]
                    files = [answer, *(int(n) for n in random.choice(others, size - 1, replace=False))]
                    for way, (even, gate, sentence) in ways.items():
                        find.choose(files, even)
                        if " " in way and len(find.row_file) < int(way.split()[1][:-3]):
                            gate = 2.0
                        if way == "가":
                            rows.append(len(find.row_file))
                        one = One(find, words, [vectors[word] for word in words], {})
                        counted = one.counted("z", gate)
                        second = None
                        if sentence:
                            whole = find._rank(" ".join(words), vectors[" ".join(words)], None, searcher.Z_GATE, False, None).order()
                            second = {f: i for i, f in enumerate(whole)}
                        order = one.order(counted, gate, second)
                        seen[way][:2] += order[:1] == [answer], 1
                        for word, found in zip(words, counted):
                            for file in files:
                                held = known.get(file)
                                if held is None or word + "?" in held:
                                    continue
                                at = 2 if word in held else 4
                                wrong = (file in found) != (word in held)
                                seen[way][at:at + 2] += wrong, 1
                                if at == 2 and len(find.row_file) < searcher.ENOUGH:
                                    few[way] += wrong, 1
            out[size] = {"구간": [int(np.median(rows)), round(float(np.mean(np.array(rows) < 100)), 2)], **{way: {"top1": f"{s[0]}/{s[1]}", "wrong_none": round(float(s[2] / s[3]), 3), "wrong_held": round(float(s[4] / max(s[5], 1)), 3),
                               "wrong_none_few": round(float(few[way][0] / max(few[way][1], 1)), 3)} for way, s in seen.items()}}
    return out


SHOWN = {"가": (2.0,), "마": (3.0, 2.0), "아": (3.0, 2.0), "사마": (3.5, 2.5)}      # 나온 키워드의 줄에 보일 순간의 기준


GROWS = {"100에서": lambda rows: 2.0 if rows < FEW else 3.0, "서서히": searcher.each_gate}      # 앱이 쓰는 것은 서서히 (searcher.EACH_GROWS)


def edge(db: Path, name: str) -> dict:
    """색인이 커질 때: 구간이 이만큼인 색인에서 찾고, 작은 파일 하나를 더 읽은 뒤 다시 찾는다. 앱의 검색 코드를 그대로 부르고 기준만 바꾼다."""
    evals, _, base = load(name)
    random, out, kept = np.random.default_rng(11), {}, searcher.each_gate
    with IndexStore(db) as store:
        find = Few(store)
        vectors = embed(sorted({word for q in evals["queries"] for word in q["words"]}))
        find.keep(np.zeros(len(find.row_file)), None)
        path = dict(store.db.execute("SELECT id, path FROM files WHERE state='done'"))
        number = {Path(p).relative_to(base).as_posix(): file for file, p in path.items() if Path(p).is_relative_to(base)}
        size = dict(zip(*(a.tolist() for a in np.unique(find.whole["row_file"], return_counts=True))))

        def found(q: dict, files: list[int], way: str) -> list[str]:
            find.choose(files, False)
            searcher.each_gate = GROWS[way]
            try:
                return [hit.path for hit in find.search_each(q["words"], [vectors[word] for word in q["words"]], limit=100, allowed_files=find.chosen)]
            finally:
                searcher.each_gate = kept

        for rows in (30, 60, 80, 99, 130):
            sums = {way: Counter() for way in GROWS}
            for q, turn in ((q, turn) for q in evals["queries"] for turn in range(2)):
                answer = number[q["expect"][turn % len(q["expect"])]]
                files, total_ = [answer], size[answer]
                for file in random.permutation([file for file in size if file != answer]).tolist():
                    if total_ + size[file] <= rows:
                        files.append(file)
                        total_ += size[file]
                if size[answer] > rows or rows == FEW - 1 and total_ < FEW - 3:
                    continue
                more = next(file for file in random.permutation([file for file, n in size.items() if 3 <= n <= 5]).tolist() if file not in files)
                for way, sum_ in sums.items():
                    before, after = found(q, files, way), [p for p in found(q, [*files, more], way) if p != path[more]]
                    sum_.update({"asked": 1, "top1": before[:1] == [path[answer]], "not_found": path[answer] not in before, "hits": len(before),
                                 "hits_after": len(after), "top_changed": before[:1] != after[:1], "answer_lost": path[answer] in before and path[answer] not in after})
            out[str(rows)] = {way: dict(sum_) for way, sum_ in sums.items()}
    return out


def gathered(held: dict, words: list[str]) -> list[list[float]]:
    """정답에서 모든 키워드가 NEAR초 안의 사이로 이어져 나오는 묶음들의 구간."""
    groups: list[list] = []
    for start, stop, word in sorted((start, stop, word) for word in words for start, stop in held.get(word) or []):
        if groups and start <= groups[-1][0] + NEAR:
            groups[-1][0] = max(groups[-1][0], stop)
        else:
            groups.append([stop, set(), []])
        groups[-1][1].add(word)
        groups[-1][2].append([start, stop])
    return [span for _, inside, spans in groups if inside == set(words) for span in spans]


def final(db: Path, name: str, ways: dict = FINAL) -> dict:
    """마지막으로 견주는 방법들을 제품이 보일 것까지 만들어 잰다: 순위, 줄에 보이는 순간, 처음 가는 곳, 없는 것을 찾았을 때."""
    evals, times, base = load(name)
    with IndexStore(db) as store:
        find = Even(store)
        rows = Counter(find.row_file.tolist())
        size = Counter(rows)
        size.update(find.spoken.file.tolist())
        for (file,) in store.db.execute("SELECT id FROM files WHERE CAST(json_extract(info, '$.duration') AS REAL) >= ?", (LONG_SECONDS,)):
            size[file] = max(size[file], 1000)
        nothing = evals.get("nothing", [])
        asked = sorted({text for q in [*evals["queries"], *nothing] for text in [*q["words"], " ".join(q["words"])]})
        vectors = embed([*asked, *dict.fromkeys(BANK)])
        top = hubs(find.matrix, np.stack([vectors[word] for word in dict.fromkeys(BANK)]))[0]
        path = dict(store.db.execute("SELECT id, path FROM files"))
        byname = {full: file for file, full in path.items()}
        number = {Path(full).relative_to(base).as_posix(): file for file, full in path.items() if Path(full).is_relative_to(base)}
        clips = {file: held for file, held in times.items() if file.startswith(("영상/", "녹음/"))}
        each: dict[str, list[dict]] = {}
        empty: dict[str, list[int]] = {}
        for q in [*evals["queries"], *nothing]:
            words, text, real = q["words"], " ".join(q["words"]), [word for word in q["words"] if word not in q.get("missing", [])]
            find.hub = None
            joined = [byname[hit.path] for hit in find.search(text, vectors[text], limit=10_000)]
            second, found = {f: i for i, f in enumerate(joined)}, {}
            for way, (even, gate, sentence) in ways.items():
                find.hub = top if even else None
                find.listen, find.apart = {"ㄱ": 1.0, "ㄴ": 2.0}.get(way[-1], 0.0), way[-1] == "폭"
                one = One(find, words, [vectors[word] for word in words], rows)
                counted = one.counted("z", gate)
                for show in SHOWN[way]:
                    order = one.order(counted, gate, second if sentence else None, show)
                    parts = {f: searcher.joined(words, [find._hit(part, f, 0) if f in files and f in part.scored else None
                                                        for files, part in zip(counted, one.at(show))]) for f in order[:LIMIT]}
                    found[way if len(SHOWN[way]) == 1 else f"{way} 줄{show}"] = order, counted, parts
            first = found["가"]
            found["나"] = [*joined[:LIMIT], *(f for f in first[0] if second.get(f, LIMIT) >= LIMIT)], first[1], None
            # 앱이 부르는 그대로: 차례, 같은 점수, 함께 나온 것, 보이는 순간까지 모두 제품의 것이다
            find.hub, find.listen, find.apart = None, 0.0, False          # 앞의 방법이 바꾼 것을 되돌린다
            hits = {byname[hit.path]: hit for hit in find.search_each(words, [vectors[word] for word in words], limit=10_000)}
            found["앱"] = list(hits), [{file for file, hit in hits.items() if hit.parts[n].hit is not None} for n in range(len(words))], hits
            if "expect" not in q:
                for way, (order, _, _) in found.items():
                    empty.setdefault(way, []).append(len(order))
                continue
            expect = {number[file] for file in q["expect"]}
            full = [number[file] for file, held in clips.items() if all(word in held for word in real) and together(held, real)]
            single = [number[file] for file, held in clips.items() if sum(word in held or word + "?" in held for word in real) == 1]
            for way, (order, counted, parts) in found.items():
                place = {file: i + 1 for i, file in enumerate(order[:LIMIT])}
                rank = min((place[file] for file in expect if file in place), default=None)
                above = [file for file in order[:(rank or LIMIT + 1) - 1] if size[file] >= LONG and file not in expect]
                row = {"q": text, "tag": q["tag"], "rank": rank, "long": len(above), "top": [Path(path[file]).name for file in order[:3]],
                       "pairs": ahead(place, full, single), "of": len(full) * len(single), "held": [0, 0, 0, 0],
                       "none": [[word, file] for word, files in zip(words, counted) for file in q["expect"] if word in times[file] and number[file] not in files],
                       "asked": sum(word in times[file] for word in words for file in q["expect"]),
                       "said": [[word, file] for word, files in zip(words, counted) for file in q["expect"] if word in q.get("missing", []) and number[file] in files]}
                for word, files in zip(words, counted):
                    for file, held in times.items():
                        if word in held or word + "?" not in held:
                            at = 0 if word in held else 2
                            row["held"][at] += (number[file] in files) != (word in held)
                            row["held"][at + 1] += 1
                if parts is not None:
                    row |= {"pointed": [0, 0], "spans": [0, 0], "wrong": [0, 0], "blank": sum(
                        part.hit is not None and not part.moments and hit.kind in searcher.TIMED for hit in parts.values() for part in hit.parts)}
                    for file in [file for file in q["expect"] if file in clips]:
                        held, hit = times[file], parts.get(number[file])
                        lines = {part.word: part.moments for part in hit.parts} if hit is not None else {}
                        for word in words:
                            spans, moments = held.get(word) or [], lines.get(word, [])
                            right = [any(touches(m, [span]) for m in moments) for span in spans]
                            row["pointed"] = [row["pointed"][0] + any(right), row["pointed"][1] + bool(spans)]
                            row["spans"] = [row["spans"][0] + sum(right), row["spans"][1] + len(right)]
                            sure = [m for m in moments if not touches(m, held.get(word + "?"))]
                            row["wrong"] = [row["wrong"][0] + sum(not touches(m, spans) for m in sure), row["wrong"][1] + len(sure)]
                            row.setdefault("wrong_at", []).extend([word, Path(file).name, m.kind, round(m.start), round(m.end)] for m in sure if not touches(m, spans))
                        places = gathered(held, real)
                        if places:
                            spot = best(hit.spots) if hit is not None else None
                            at = spot.at if spot is not None else searcher.look_at(hit, float(hit.info.get("duration") or 0)) if hit is not None else -99.0
                            row["first"] = row.get("first", 0) + (hit is not None and any(
                                start - 3 <= at <= stop + 3 or any(m.kind == "audio" and abs(m.start - at) < .01 and m.end > start and m.start < stop
                                                                   for m in hit.moments) for start, stop in places))
                            row["firsts"] = row.get("firsts", 0) + 1
                each.setdefault(way, []).append(row)
    return {"ways": {way: {**total(rows_), **seen_total(rows_), "nothing": empty.get(way)} for way, rows_ in each.items()}, "questions": each}


def seen_total(rows: list[dict]) -> dict:
    def rate(key: str) -> list:
        a, b = (sum(r[key][i] for r in rows if key in r) for i in (0, 1))
        return [f"{a}/{b}", round(a / max(b, 1), 3)]

    out = {"none_in_answers": [f"{sum(len(r['none']) for r in rows)}/{sum(r['asked'] for r in rows)}", round(sum(len(r["none"]) for r in rows) / sum(r["asked"] for r in rows), 3)],
           "missing_shown": f"{sum(len(r['said']) for r in rows)}/{sum('one-missing' in r['tag'] for r in rows)}"}
    if "pointed" in rows[0]:
        out |= {key: rate(key) for key in ("pointed", "spans", "wrong")}
        out |= {"first": f"{sum(r.get('first', 0) for r in rows)}/{sum(r.get('firsts', 0) for r in rows)}", "blank": sum(r["blank"] for r in rows)}
    return out


def speed(rows: int = 100_000) -> dict:
    """합성 색인에서 찾고 차례를 정하는 시간. 방법을 번갈아 잰다. 한 문장은 지금의 검색 그대로다."""
    db = ROOT / ".tmp" / f"keywords-{rows}.sqlite"
    if not db.exists():
        grow(ROOT / ".index" / "keywords.sqlite", db, rows)
    queries = [q["words"] for name in SEEN for q in load(name)[0]["queries"] if len(q["words"]) == 3][:10]
    with IndexStore(db) as store:
        find, random = Even(store), np.random.default_rng(3)
        plain = np.stack([vector for vector in embed(list(dict.fromkeys(BANK))).values()])
        started = time.perf_counter()
        top = hubs(find.matrix, plain)[0]
        took: dict[str, list[float]] = {"미리 재기": [(time.perf_counter() - started) * 1000]}
        for turn in range(4):
            for a, b in zip(queries, [*queries[1:], queries[0]]):
                for words in (a, [*a, *b][:5]):
                    vectors = [find.matrix[random.integers(len(find.matrix))].astype(np.float32) for _ in range(len(words) + 1)]
                    for way in [*FINAL][turn:] + [*FINAL][:turn]:
                        even, gate, sentence = FINAL[way]
                        find.hub = top if even else None
                        started = time.perf_counter()
                        one = One(find, words, vectors[:-1], {})
                        counted, second = one.counted("z", gate), None
                        if sentence:
                            second = {f: i for i, f in enumerate(find._rank(" ".join(words), vectors[-1], None, searcher.Z_GATE, False, None).order())}
                        one.order(counted, gate, second)
                        took.setdefault(f"{way} {len(words)}개", []).append((time.perf_counter() - started) * 1000)
                find.hub = None
                started = time.perf_counter()
                find._rank(" ".join(a), vectors[-1], None, searcher.Z_GATE, False, None).order()
                took.setdefault("한 문장", []).append((time.perf_counter() - started) * 1000)
        return {"segments": len(find.matrix), **{way: round(statistics.median(each), 1) for way, each in took.items()}}


def total(rows: list[dict]) -> dict:
    missing = [r for r in rows if "one-missing" in r["tag"]]
    held = np.array([r["held"] for r in rows if "held" in r]).sum(axis=0).tolist() if "held" in rows[0] else None
    return {"top1": sum(r["rank"] == 1 for r in rows), "top3": sum(r["rank"] is not None and r["rank"] <= 3 for r in rows),
            "mrr": round(statistics.mean(1 / r["rank"] if r["rank"] else 0 for r in rows), 3),
            "missing_top1": sum(r["rank"] == 1 for r in missing), "long_above": sum(r["long"] > 0 for r in rows),
            "pair_rate": round(sum(r["pairs"] for r in rows) / max(sum(r["of"] for r in rows), 1), 3),
            **({"wrong_none": round(held[0] / held[1], 3), "wrong_held": round(held[2] / held[3], 3)} if held else {})}


def index(name: str) -> Path:
    if name != LAST:
        return need(ROOT / ".index" / "keywords-order.sqlite")
    db = ROOT / ".index" / "keywords-ways.sqlite"
    if not db.exists():
        evals, _, base = load(name)
        need_engine()
        half = db.with_name("keywords-ways-part.sqlite")      # 다 읽은 뒤에만 쓴다: 읽다 멈춘 색인으로 재지 않게
        copied(ROOT / ".index" / "keywords-order.sqlite", half)
        print(build(half, [base, *(make(folder).resolve() for folder in evals["with"])]))
        half.replace(db)
    return db


def laid(value, depth: int = 0) -> str:
    """한 방법의 수는 한 줄에: 다시 잰 것을 전의 것과 나란히 볼 수 있다."""
    if not isinstance(value, dict) or not value or not all(isinstance(one, (dict, list)) for one in value.values()):
        return json.dumps(value, ensure_ascii=False)
    body = ",\n".join(f"{' ' * (depth + 1)}{json.dumps(key, ensure_ascii=False)}: {laid(one, depth + 1)}" for key, one in value.items())
    return f"{{\n{body}\n{' ' * depth}}}"


def keep(out: Path, label: str, result: dict) -> None:
    kept = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    out.write_text(laid({**kept, label: result}) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--explore", action="store_true", help="이미 본 질문에서 여러 방법과 값")
    parser.add_argument("--index", action="store_true", help="마지막 질문의 자료를 색인만 한다 (결과는 보지 않는다)")
    parser.add_argument("--final", choices=(*SEEN, LAST), help="마지막으로 견주는 방법들")
    parser.add_argument("--tried", action="store_true", help="--final과 함께: 사의 틀린 순간을 줄이는 여러 가지 (이미 본 질문에서만)")
    parser.add_argument("--small", choices=(*SEEN, LAST), help="파일이 몇 개뿐인 색인")
    parser.add_argument("--edge", choices=(*SEEN, LAST), help="색인이 커지며 기준이 올라갈 때")
    parser.add_argument("--speed", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "results" / "keywords-ways.json")
    args = parser.parse_args()
    if args.index:
        index(LAST)
    if args.explore:
        result = measure(index(SEEN[0]), SEEN)
        for way in result[SEEN[0]]:
            a, b = (result[name][way] for name in SEEN)
            print(f"{way:14s} 1위 {a['top1']:2d}+{b['top1']:2d}={a['top1'] + b['top1']:2d}  3위안 {a['top3'] + b['top3']:2d}  하나없음 {a['missing_top1']}/6 {b['missing_top1']}/10"
                  f"  긴파일 {a['long_above']}+{b['long_above']}  짝 {a['pair_rate']:.3f} {b['pair_rate']:.3f}")
        keep(args.out, "explore", {name: result[name] for name in SEEN})
    if args.final:
        tried = {way: (True, gate, False) for way, gate in (("사3", 3.0), ("사3ㄱ", 3.0), ("사3ㄴ", 3.0), ("사3폭", 3.0), ("사3.5", 3.5), ("사4", 4.0))} if args.tried and args.final in SEEN else {}
        SHOWN.update({way: (gate,) for way, (_, gate, _) in tried.items()})
        result = final(index(args.final), args.final, {"가": FINAL["가"], **tried} if tried else FINAL)
        for way, one in result["ways"].items():
            print(way, json.dumps(one, ensure_ascii=False))
        for way, rows in result["questions"].items():
            print("##", way, [(r["q"], r["rank"], r["top"][0] if r["top"] else None) for r in rows if r["rank"] != 1], [at for r in rows for at in r.get("wrong_at", [])], [r["none"] for r in rows if r["none"]])
        keep(args.out, f"{'tried' if tried else 'final'}: {args.final}", result["ways"] if args.final in SEEN else {
            "ways": result["ways"], "questions": {way: [{key: r[key] for key in ("q", "rank", "long", "top", "none", "wrong_at") if key in r} for r in rows]
                                                  for way, rows in result["questions"].items()}})
    if args.small:
        result = small(index(args.small), args.small, tried=args.tried)
        for size, each in result.items():
            print(f"{args.small} 파일 {size}개", json.dumps(each, ensure_ascii=False))
        keep(args.out, f"small: {args.small}", result)
    if args.edge:
        result = edge(index(args.edge), args.edge)
        for rows, each in result.items():
            print(f"{args.edge} 구간 {rows}개", json.dumps(each, ensure_ascii=False))
        keep(args.out, f"edge: {args.edge}", result)
    if args.speed:
        result = speed()
        print(json.dumps(result, ensure_ascii=False, indent=1))
        keep(args.out, "speed-100k", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
