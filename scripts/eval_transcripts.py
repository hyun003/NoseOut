"""받아쓰기 엔진·모델 비교: 공개 한국어 음성으로 말한 시각을 아는 긴 녹음을 만들고, 받아쓴 것을 정답과 견준다.

소리는 사용 조건이 분명한 것만 쓰고 저장소에는 넣지 않는다(--sounds 폴더에 만든다).
- FLEURS ko_kr test (CC BY 4.0): 사람이 읽은 백과사전 문장 270개를 이어 한 시간이 넘는 녹음 하나
- HiKE (Apache-2.0): 사람이 말한 한국어·영어 섞인 문장. 개발·연구·업무·병원 네 녹음
- 말이 없는 소리: 무음, 잡음, 미국 해병대 군악대의 행진곡(퍼블릭 도메인)
소리의 정답 질문은 evals/transcripts.json에 있다. 받아쓴 결과를 보기 전에 정했고, 그 뒤 고치지 않았다.
문장을 읽은 녹음을 이어 붙인 것이라 실제 강의보다 또렷하고 말이 겹치지 않는다. 앞 15분에 울림과 잡음을 섞은 녹음으로 어려운 경우를 따로 본다.

받을 것 (받은폴더 아래 이 이름으로 둔다). numpy, soundfile, pyarrow가 필요하다.
    fleurs/test.tar.gz, fleurs/test.tsv  https://huggingface.co/datasets/google/fleurs (data/ko_kr/audio/test.tar.gz, data/ko_kr/test.tsv)
    hike/test.parquet                    https://huggingface.co/datasets/thetaone-ai/HiKE (data/test-00000-of-00001.parquet)
    music/march.ogg                      https://commons.wikimedia.org 의 "March, The Stars and Stripes Forever · United States Marine Band"

    python scripts/eval_transcripts.py sounds --sources 받은폴더 --sounds 폴더
    python scripts/eval_transcripts.py transcribe --engine transcribe|whisper|llama --program 경로 --model 경로 --sounds 폴더 --out 결과.json
    python scripts/eval_transcripts.py score --sounds 폴더 결과.json ...
    python scripts/eval_transcripts.py find --sounds 폴더 --work 폴더 [--documents evals/test_data.json] 결과.json ...
    python scripts/eval_transcripts.py rank --sounds 폴더 --work 폴더 --sets tune confirm 결과.json
find는 제품의 색인·검색 코드와 엔진을 그대로 쓴다: 받아쓴 문장이 없는 색인(30초 소리 창만)과 있는 색인에서 같은 질문을 찾는다.
rank는 녹음을 5분씩 잘라 서른 개 가까운 파일로 만들고, 검색어를 말한 녹음이 말하지 않은 녹음보다 위에 오는지 본다(evals/transcripts-rank.json).
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import unicodedata
import urllib.request
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
RATE = 16000
HIKE = {"software development": "회의_개발", "academic": "강의_연구", "business": "회의_업무", "medical": "병원_기록"}
LECTURE, HARD = "강연_상식", "강연_울림"
QUIET = ("소리없음", "잡음", "행진곡")


# 소리 만들기


def write_wav(path: Path, samples: np.ndarray) -> None:
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())


def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as f:
        return np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float32) / 32768


def decode(data: bytes) -> np.ndarray:
    import soundfile
    samples, rate = soundfile.read(io.BytesIO(data), dtype="float32", always_2d=True)
    samples = samples.mean(axis=1)
    if rate != RATE:
        at = np.arange(int(len(samples) * RATE / rate)) * rate / RATE
        samples = np.interp(at, np.arange(len(samples)), samples).astype(np.float32)
    peak = np.abs(samples).max() or 1.0
    return samples * (0.5 / peak)


def fleurs(sources: Path) -> list[tuple[str, str, np.ndarray]]:
    rows = {}
    for line in (sources / "fleurs" / "test.tsv").read_text(encoding="utf-8").splitlines():
        id_, name, text = line.split("\t")[:3]
        rows.setdefault(id_, (name, text))
    wanted = {name: (id_, text) for id_, (name, text) in rows.items()}
    out = []
    with tarfile.open(sources / "fleurs" / "test.tar.gz") as tar:
        for member in tar:
            found = wanted.get(Path(member.name).name)
            if found and member.isfile():
                out.append((found[0], found[1], decode(tar.extractfile(member).read())))
    return sorted(out, key=lambda row: row[0])


def hike(sources: Path) -> dict[str, list]:
    import pyarrow.parquet as parquet
    out: dict[str, list] = {name: [] for name in HIKE.values()}
    for row in parquet.read_table(sources / "hike" / "test.parquet").to_pylist():
        if row["category"] in HIKE:
            out[HIKE[row["category"]]].append((row["sample_id"][:8], row["text"].strip(), decode(row["audio"]["bytes"])))
    return out


def join(rows: list, rng: np.random.Generator, gaps: tuple[float, float], breaks: dict[int, np.ndarray]) -> tuple[np.ndarray, list]:
    pieces, lines, at = [], [], 0
    for n in range(len(rows)):
        if n in breaks:
            pieces.append(breaks[n])
            at += len(breaks[n])
        id_, text, samples = rows[n]
        gap = rng.normal(0, 2e-4, int(RATE * rng.uniform(*gaps))).astype(np.float32)
        pieces += [gap, samples]
        # 정답 시각은 파일의 앞뒤 무음을 뺀 자리: 가장 큰 소리의 -30dB를 처음·마지막으로 넘는 곳
        level = np.sqrt(np.convolve(samples ** 2, np.ones(320) / 320, "same"))
        loud = np.flatnonzero(level > level.max() * 0.03)
        lines.append({"id": id_, "text": text, "start": round((at + len(gap) + loud[0]) / RATE, 2),
                      "end": round((at + len(gap) + loud[-1]) / RATE, 2)})
        at += len(gap) + len(samples)
    return np.concatenate(pieces), lines


def make_sounds(args) -> None:
    args.sounds.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(20270101)
    march = decode((args.sources / "music" / "march.ogg").read_bytes())
    truth = {}
    rows = fleurs(args.sources)
    rng.shuffle(rows)
    silence = np.zeros(RATE * 60, np.float32)
    samples, lines = join(rows, rng, (0.6, 1.8), {90: march[:RATE * 60], 180: silence})
    write_wav(args.sounds / f"{LECTURE}.wav", samples)
    truth[LECTURE] = lines
    # 울리는 방 + 배경 잡음(신호 대 잡음 10dB)
    first = [line for line in lines if line["end"] < 900]
    part = samples[: int(first[-1]["end"] * RATE) + RATE]
    n = int(0.5 * RATE)
    echo = rng.normal(0, 1, n) * np.exp(-6.9 * np.arange(n) / n) * 0.05
    echo[0] = 1.0
    size = 1 << (len(part) + n).bit_length()
    wet = np.fft.irfft(np.fft.rfft(part, size) * np.fft.rfft(echo, size), size)[: len(part)]
    noise = pink(len(part), rng)
    noise *= np.sqrt((wet ** 2).mean() / (noise ** 2).mean()) * 10 ** (-10 / 20)
    mixed = wet + noise
    write_wav(args.sounds / f"{HARD}.wav", (mixed * 0.7 / np.abs(mixed).max()).astype(np.float32))
    truth[HARD] = first
    for name, part_rows in hike(args.sources).items():
        rng.shuffle(part_rows)
        samples, truth[name] = join(part_rows, rng, (0.4, 1.4), {})
        write_wav(args.sounds / f"{name}.wav", samples)
    write_wav(args.sounds / "소리없음.wav", np.zeros(RATE * 120, np.float32))
    write_wav(args.sounds / "잡음.wav", (pink(RATE * 120, rng) * 0.02).astype(np.float32))
    write_wav(args.sounds / "행진곡.wav", march)
    truth.update({name: [] for name in QUIET})
    (args.sounds / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, lines in truth.items():
        print(f"{name}: {seconds(args.sounds / f'{name}.wav') / 60:.1f}분, {len(lines)}문장")


def pink(n: int, rng: np.random.Generator) -> np.ndarray:
    spectrum = np.fft.rfft(rng.normal(0, 1, n))
    spectrum /= np.sqrt(np.maximum(np.arange(len(spectrum)), 1))
    out = np.fft.irfft(spectrum, n)
    return out / out.std()


def seconds(path: Path) -> float:
    with wave.open(str(path), "rb") as f:
        return f.getnframes() / f.getframerate()


# 받아쓰기


def quiet_cuts(samples: np.ndarray, longest: float = 30.0, search: float = 10.0) -> list[tuple[int, int]]:
    """longest초를 넘지 않게, 마지막 search초 안의 가장 조용한 곳에서 자른다."""
    out, start, step = [], 0, RATE // 50
    while len(samples) - start > longest * RATE:
        low, high = start + int((longest - search) * RATE), start + int(longest * RATE)
        power = np.convolve(samples[low:high] ** 2, np.ones(RATE // 5), "same")[::step]
        cut = low + int(power.argmin()) * step
        out.append((start, cut))
        start = cut
    return [*out, (start, len(samples))]


def peak_mb(pid: int) -> float | None:
    if os.name != "nt":
        import resource
        return round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 2 ** 20, 1)

    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32), *((name, ctypes.c_size_t) for name in (
            "peak", "now", "a", "b", "c", "d", "pagefile", "peak_pagefile"))]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = ctypes.c_void_p
    handle = kernel.OpenProcess(0x1000 | 0x10, False, pid)
    counters = Counters(cb=ctypes.sizeof(Counters))
    kernel.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    ok = kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    return round(counters.peak / 2 ** 20, 1) if ok else None


def sentences(words: list[tuple[float, float, str]]) -> list[dict]:
    """단어 시각을 문장으로 묶는다: 마침표에서, 1초 넘게 쉬면, 너무 길면 끊는다."""
    out, line = [], []
    for n, (start, end, text) in enumerate(words):
        line.append((start, end, text))
        pause = words[n + 1][0] - end if n + 1 < len(words) else 9.0
        if re.search(r"[.?!。]$", text.strip()) or pause > 1.0 or end - line[0][0] > 20:
            out.append({"start": line[0][0], "end": line[-1][1], "text": " ".join(w[2].strip() for w in line)})
            line = []
    return out


def with_transcribe(args, files: list[Path]) -> tuple[dict, int]:
    """transcribe.cpp의 라이브러리(파이썬 바인딩은 PYTHONPATH로 준다). 이 프로세스 안에서 돈다."""
    os.environ["TRANSCRIBE_LIBRARY"] = str(args.program)
    import transcribe_cpp
    results = {}
    with transcribe_cpp.Model(str(args.model), backend=args.backend) as model, model.session(n_threads=args.threads) as session:
        for path in files:
            samples = read_wav(path)
            started = time.perf_counter()
            words, truncated = [], 0
            for a, b in quiet_cuts(samples):
                try:
                    found = session.run(samples[a:b], language=args.language or None, timestamps="auto")
                except transcribe_cpp.OutputTruncated as error:
                    found, truncated = error.partial_result, truncated + 1
                rows = found.words or found.segments
                words += [(round(a / RATE + w.t0_ms / 1000, 2), round(a / RATE + w.t1_ms / 1000, 2), w.text) for w in rows]
            results[path.stem] = {"wall": time.perf_counter() - started, "lines": sentences(words), "truncated": truncated}
            print(path.stem, round(results[path.stem]["wall"], 1), flush=True)
    return results, os.getpid()


def with_whisper(args, files: list[Path]) -> tuple[dict, int]:
    results, peak = {}, 0.0
    for path in files:
        out = args.out.parent / f"{args.out.stem}-{path.stem}"
        command = [str(args.program), "-m", str(args.model), "-f", str(path), "-l", args.language or "auto", "-t",
                   str(args.threads), "-oj", "-of", str(out), "-np", *args.extra]
        started = time.perf_counter()
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        errors = process.communicate()[1].decode("utf-8", "replace")
        wall = time.perf_counter() - started
        if process.returncode:
            raise SystemExit(f"whisper-cli {process.returncode}: {errors[-800:]}")
        peak = max(peak, peak_mb(process.pid) or 0.0)     # 끝난 프로세스도 핸들이 열려 있어 물어볼 수 있다
        found = json.loads(out.with_suffix(".json").read_text(encoding="utf-8", errors="replace"))["transcription"]
        results[path.stem] = {"wall": wall, "lines": [
            {"start": row["offsets"]["from"] / 1000, "end": row["offsets"]["to"] / 1000, "text": row["text"].strip()}
            for row in found if row["text"].strip()]}
        print(path.stem, round(wall, 1), flush=True)
    results["_peak"] = peak
    return results, 0


def with_llama(args, files: list[Path]) -> tuple[dict, int]:
    """llama-server의 채팅 API에 30초 이하 조각을 보낸다. 조각 안의 시각은 알 수 없다."""
    server = subprocess.Popen([str(args.program), "-m", str(args.model), "--mmproj", str(args.projector), "--port", "18099",
                               "--host", "127.0.0.1", "-t", str(args.threads), "-c", "4096", "--parallel", "1", *args.extra],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(240):
            try:
                urllib.request.urlopen("http://127.0.0.1:18099/health", timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        results = {}
        for path in files:
            samples = read_wav(path)
            started = time.perf_counter()
            lines = []
            for a, b in quiet_cuts(samples):
                buffer = io.BytesIO()
                with wave.open(buffer, "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(RATE)
                    out.writeframes((samples[a:b] * 32767).astype("<i2").tobytes())
                body = {"messages": [{"role": "user", "content": [{"type": "input_audio", "input_audio": {
                    "data": base64.b64encode(buffer.getvalue()).decode(), "format": "wav"}}]}],
                    "temperature": 0, "max_tokens": 512}
                request = urllib.request.Request("http://127.0.0.1:18099/v1/chat/completions", json.dumps(body).encode(),
                                                 {"Content-Type": "application/json"})
                text = json.load(urllib.request.urlopen(request, timeout=600))["choices"][0]["message"]["content"].strip()
                text = re.sub(r"^language \w+<asr_text>", "", text).strip()
                if text:
                    lines.append({"start": round(a / RATE, 2), "end": round(b / RATE, 2), "text": text})
            results[path.stem] = {"wall": time.perf_counter() - started, "lines": lines}
            print(path.stem, round(results[path.stem]["wall"], 1), flush=True)
        results["_peak"] = peak_mb(server.pid)
        return results, 0
    finally:
        server.terminate()
        server.wait(30)


def transcribe(args) -> None:
    names = args.only or [LECTURE, HARD, *HIKE.values(), *QUIET]
    files = [args.sounds / f"{name}.wav" for name in names]
    run = {"transcribe": with_transcribe, "whisper": with_whisper, "llama": with_llama}[args.engine]
    results, pid = run(args, files)
    peak = results.pop("_peak", None) or peak_mb(pid)
    if pid and os.name != "nt":
        import resource
        peak = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2 ** 20, 1)
    size = args.model.stat().st_size + (args.projector.stat().st_size if args.projector else 0)
    args.out.write_text(json.dumps({"name": args.name or args.model.stem, "engine": args.engine, "threads": args.threads,
                                    "model_mb": round(size / 1e6), "peak_mb": peak, "files": results},
                                   ensure_ascii=False, indent=1), encoding="utf-8")


# 정답과 견주기


def plain(text: str) -> str:
    text = re.sub(r"\([^)]*\)", "", unicodedata.normalize("NFKC", text)).lower()
    return "".join(c for c in text if c.isalnum())


def distance(a: str, b: str) -> int:
    """편집 거리(Myers의 비트 방식). 두 시간 분량의 글자도 1초 안에 센다."""
    if not a:
        return len(b)
    where: dict[str, int] = {}
    for n, c in enumerate(a):
        where[c] = where.get(c, 0) | 1 << n
    full, last = (1 << len(a)) - 1, 1 << (len(a) - 1)
    up, down, score = full, 0, len(a)
    for c in b:
        eq = where.get(c, 0)
        x = eq | down
        h = (((eq & up) + up) ^ up) | eq
        plus, minus = down | ~(h | up) & full, up & h
        score += bool(plus & last) - bool(minus & last)
        plus = plus << 1 | 1
        up = (minus << 1 | ~(x | plus)) & full
        down = plus & x & full
    return score


def near(lines: list[dict], start: float, end: float, slack: float = 2.0) -> list[dict]:
    return [line for line in lines if line["end"] > start - slack and line["start"] < end + slack]


def pairs(text: str) -> set[str]:
    text = plain(text)
    return {text[i:i + 2] for i in range(len(text) - 1)}


def score(truth: dict, run: dict) -> dict:
    out: dict = {"name": run["name"], "model_mb": run["model_mb"], "peak_mb": run["peak_mb"]}
    spoken = [name for name in truth if truth[name] and name in run["files"]]
    for name in spoken:
        reference = plain("".join(line["text"] for line in truth[name]))
        written = plain("".join(line["text"] for line in run["files"][name]["lines"]))
        out[f"cer:{name}"] = round(100 * distance(reference, written) / len(reference), 1)
    hits = total = 0
    offsets = []
    for name in spoken:
        lines = run["files"][name]["lines"]
        for said in truth[name]:
            close = near(lines, said["start"], said["end"])
            if name in HIKE.values():
                heard = set(re.findall(r"[a-z]+", " ".join(line["text"] for line in close).lower()))
                terms = re.findall(r"[a-z]{3,}", said["text"].lower()) if re.search("[가-힣]", said["text"]) else []
                hits += sum(term in heard for term in terms)
                total += len(terms)
            opening = pairs(said["text"][:24])
            best = max(close, key=lambda line: len(opening & pairs(line["text"])), default=None)
            if best and len(opening & pairs(best["text"])) >= len(opening) * 0.4:
                offsets.append(best["start"] - said["start"])
    out["terms"] = round(100 * hits / total, 1) if total else None
    late = np.abs(offsets) if offsets else np.array([np.nan])
    out["start_median_s"], out["start_p90_s"] = round(float(np.median(late)), 2), round(float(np.percentile(late, 90)), 2)
    out["placed"] = round(100 * len(offsets) / sum(len(truth[name]) for name in spoken))
    out["invented"] = {name: "".join(line["text"] for line in run["files"][name]["lines"])[:80] for name in QUIET if name in run["files"]}
    out["invented_chars"] = {name: len(plain("".join(line["text"] for line in run["files"][name]["lines"])))
                             for name in QUIET if name in run["files"]}
    out["truncated"] = sum(f.get("truncated", 0) for f in run["files"].values())
    return out


def compare(args) -> None:
    truth = json.loads((args.sounds / "truth.json").read_text(encoding="utf-8"))
    rows = []
    for path in args.results:
        run = json.loads(path.read_text(encoding="utf-8"))
        row = score(truth, run)
        length = {name: seconds(args.sounds / f"{name}.wav") for name in run["files"]}
        spoken = [name for name in run["files"] if truth[name]]
        row["minutes_per_hour"] = round(60 * sum(run["files"][n]["wall"] for n in spoken) / sum(length[n] for n in spoken), 1)
        rows.append(row)
    print(json.dumps(rows, ensure_ascii=False, indent=1))


# 질문으로 찾기: 제품의 색인과 검색기 그대로


def search_index(folders: list[Path], work: Path, embedder) -> Path:
    """받아쓴 문장이 없는 색인. 지금 제품이 녹음을 찾는 방식(30초 소리 창)의 기준이다. 한 번 만든 것은 다시 쓴다."""
    from noseout.indexer import Indexer
    from noseout.store import IndexStore
    path = work / "sound-only.sqlite"
    with IndexStore(path) as store:
        Indexer(store, embedder).sync(folders)
    return path


def add_transcript(path: Path, run: dict, embedder) -> int:
    """받아쓴 결과를 제품과 같은 방법으로 거르고 넣는다. 넣은 문장 수."""
    from noseout import prompts, speech, transcripts
    from noseout.store import IndexStore
    count = 0
    with IndexStore(path) as store:
        store.ensure_transcripts()
        texts = [prompts.document(text) for text in transcripts.BACKGROUND]
        store.set_meta(transcripts.BACKGROUND_KEY, np.mean(embedder.embed_texts(texts), axis=0).astype("<f4").tobytes().hex())
        for file, name in store.db.execute("SELECT id, path FROM files WHERE kind IN ('audio', 'video')").fetchall():
            found = run["files"].get(Path(name).stem)
            if found is None:
                continue
            store.begin_transcript(file, run["name"], 0)
            lines = speech.trusted([speech.Line(line["start"], line["end"], line["text"]) for line in found["lines"]])
            spoken = [line for line in lines if transcripts.Transcriber._has_meaning(line.text)]
            vectors = []
            for start in range(0, len(spoken), 64):
                vectors += list(embedder.embed_texts([prompts.document(line.text) for line in spoken[start:start + 64]]))
            by_line = {id(line): vector for line, vector in zip(spoken, vectors)}
            for line in lines:
                store.add_line(file, line.start, line.end, line.text, by_line.get(id(line)))
            store.set_transcript(file, "done", 0)
            count += len(lines)
        store.commit()
    return count


def place(hits: list, name: str, start: float, end: float) -> dict:
    """질문 하나의 결과: 그 녹음의 순위, 처음 가리킨 곳에 정말 그 말이 있는지, 보여 준 순간들 가운데에라도 있는지."""
    def holds(a, b):
        return a is not None and a < end + 1 and (b or a) > start - 1
    for rank, hit in enumerate(hits, 1):
        if Path(hit.path).stem == name:
            return {"rank": rank, "place": holds(hit.loc, hit.loc_end), "any": any(holds(m.start, m.end) for m in hit.moments),
                    "moments": len(hit.moments), "seconds": round((hit.loc_end or hit.loc or 0) - (hit.loc or 0), 1)}
    return {"rank": None, "place": False, "any": False, "moments": 0, "seconds": None}


def find(args) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    import shutil
    from noseout import engine, prompts, searcher
    from noseout.store import IndexStore
    truth = json.loads((args.sounds / "truth.json").read_text(encoding="utf-8"))
    said = {line["id"]: (name, line["start"], line["end"]) for name in truth if name != HARD for line in truth[name]}
    questions = json.loads((ROOT / "evals" / "transcripts.json").read_text(encoding="utf-8"))["queries"]
    args.work.mkdir(parents=True, exist_ok=True)
    folder = args.work / "녹음"      # 강연_울림은 강연_상식과 같은 말이라 함께 두면 정답이 둘이 된다
    folder.mkdir(exist_ok=True)
    for name in truth:
        if name != HARD and not (folder / f"{name}.wav").exists():
            os.link(args.sounds / f"{name}.wav", folder / f"{name}.wav")
    documents = []                   # (문서 폴더, 질문)
    for item in args.documents:
        evals = json.loads(item.read_text(encoding="utf-8"))
        documents.append((ROOT / evals["base"], evals["queries"]))
    report = {"questions": len(questions), "runs": []}
    with engine.Embedder() as embedder:
        plain_index = search_index([folder, *(base for base, _ in documents)], args.work, embedder)
        vectors = {(n, kind): embedder.embed_texts([prompts.query(q[kind])])[0] for n, q in enumerate(questions)
                   for kind in ("word", "meaning")}
        other = [(q["q"], embedder.embed_texts([prompts.query(q["q"])])[0]) for _, queries in documents for q in queries]

        def measure(path: Path, names: set[str] | None) -> tuple[dict, list]:
            with IndexStore(path) as store:
                finder = searcher.Searcher(store)
                rows = {}
                for kind in ("word", "meaning"):
                    rows[kind] = [{"target": q["target"], **place(finder.search(q[kind], vectors[n, kind], limit=10), *said[q["target"]])}
                                  for n, q in enumerate(questions) if names is None or said[q["target"]][0] in names]
                return rows, [[(Path(h.path).name, h.kind) for h in finder.search(q, vector, limit=5)] for q, vector in other]

        def summary(rows: dict) -> dict:
            out = {}
            for kind, row in rows.items():
                found = [r for r in row if r["rank"] == 1]
                out[kind] = {"questions": len(row), "file_first": len(found), "place_first": sum(r["place"] for r in found),
                             "place_shown": sum(r["any"] for r in found),
                             "moments_median": float(np.median([r["moments"] for r in found])) if found else 0}
            return out

        runs = [json.loads(path.read_text(encoding="utf-8")) for path in args.results]
        names = {name for name in truth if truth[name] and all(name in run["files"] for run in runs)} if runs else None
        rows, before = measure(plain_index, names)
        report["recordings"] = sorted(names) if names else "all"
        report["runs"].append({"name": "sound windows only", **summary(rows), "rows": rows if args.rows else None})
        for run in runs:
            index = args.work / "with-speech.sqlite"
            shutil.copy2(plain_index, index)
            lines = add_transcript(index, run, embedder)
            for gate in args.gate or [searcher.SPEECH_GATE]:
                searcher.SPEECH_GATE = gate
                rows, after = measure(index, names)
                media = lambda top: sum(kind in ("audio", "video") for _, kind in top)      # noqa: E731
                report["runs"].append({
                    "name": run["name"], "gate": gate, "lines": lines, **summary(rows), "documents": {
                        "questions": len(other), "first_changed": sum(a[:1] != b[:1] for a, b in zip(before, after)),
                        "pushed_out_of_five": sum(bool({x for x in a if x[1] not in ("audio", "video")} - set(b))
                                                  for a, b in zip(before, after)),
                        "recordings_in_five": [sum(map(media, before)), sum(map(media, after))]},
                    "rows": rows if args.rows else None})
    for run in report["runs"]:
        if run["rows"] is None:
            del run["rows"]
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)


PIECE = 300      # rank에서 녹음 하나의 길이(초)


def rank(args) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    import shutil
    from noseout import engine, prompts, searcher
    from noseout.store import IndexStore
    truth = json.loads((args.sounds / "truth.json").read_text(encoding="utf-8"))
    run = json.loads(args.results.read_text(encoding="utf-8"))
    questions = json.loads((ROOT / "evals" / "transcripts-rank.json").read_text(encoding="utf-8"))
    questions["first30"] = json.loads((ROOT / "evals" / "transcripts.json").read_text(encoding="utf-8"))["queries"]
    documents = [json.loads((ROOT / "evals" / name).read_text(encoding="utf-8")) for name in ("test_data.json", "holdout.json")]
    folder = args.work / "나눈 녹음"
    folder.mkdir(parents=True, exist_ok=True)

    def in_pieces(name: str, lines: list[dict]) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        for line in lines:
            begin = line["start"] // PIECE * PIECE
            out.setdefault(f"{name}_{int(begin // PIECE):02d}", []).append(
                {**line, "start": line["start"] - begin, "end": line["end"] - begin})
        return out

    said, written = {}, {}
    for name in truth:
        if not truth[name] or name == HARD:
            continue
        said |= in_pieces(name, truth[name])
        written |= in_pieces(name, run["files"][name]["lines"])
        with wave.open(str(args.sounds / f"{name}.wav")) as source:
            for n in range(1000):
                frames = source.readframes(source.getframerate() * PIECE)
                if not frames:
                    break
                if not (folder / f"{name}_{n:02d}.wav").exists():
                    with wave.open(str(folder / f"{name}_{n:02d}.wav"), "wb") as piece:
                        piece.setparams(source.getparams())
                        piece.writeframes(frames)
    where = {line["id"]: (name, line["start"], line["end"]) for name, lines in said.items() for line in lines}

    def speakers(words: str) -> set[str]:
        """정답 글에서 이 단어들을 한 문장에 말한 녹음."""
        return {name for name, lines in said.items()
                if any(all(plain(word) in plain(line["text"]) for word in words.split()) for line in lines)}

    def media(hits: list) -> list[str]:
        return [Path(hit.path).stem for hit in hits if hit.kind in ("audio", "video")]

    report: dict = {"pieces": len(said), "sets": {}}
    with engine.Embedder() as embedder:
        plain_index = search_index([folder, *(ROOT / d["base"] for d in documents)], args.work, embedder)
        index = args.work / "with-speech.sqlite"
        shutil.copy2(plain_index, index)
        report["lines"] = add_transcript(index, {**run, "files": {name: {"lines": lines} for name, lines in written.items()}}, embedder)
        with IndexStore(plain_index) as before, IndexStore(index) as after:
            old, new = searcher.Searcher(before), searcher.Searcher(after)
            ask = lambda finder, text, limit=30: finder.search(      # noqa: E731
                text, embedder.embed_texts([prompts.query(text)])[0], limit=limit)
            for name in args.sets:
                word = {"questions": 0, "speaker_first": 0, "target_in_five_recordings": 0}
                meaning = {"questions": 0, "file_first": 0, "file_in_five": 0, "place_first": 0, "place_shown": 0}
                wrong = []
                for q in questions[name]:
                    target, start, end = where[q["target"]]
                    hits = ask(new, q["word"])
                    right = bool(media(hits)) and media(hits)[0] in speakers(q["word"]) | {target}
                    word["questions"] += 1
                    word["speaker_first"] += right
                    word["target_in_five_recordings"] += target in media(hits)[:5]
                    if not right:
                        wrong.append(q["word"])
                    if q["meaning"] is None:
                        continue
                    hits = ask(new, q["meaning"])
                    found = place(hits, target, start, end)
                    first = found["rank"] == 1
                    meaning["questions"] += 1
                    meaning["file_first"] += first
                    meaning["file_in_five"] += found["rank"] is not None and found["rank"] <= 5
                    meaning["place_first"] += first and found["place"]
                    meaning["place_shown"] += first and found["any"]
                report["sets"][name] = {"word": word, "meaning": meaning, "word_wrong": wrong}
            files = {"questions": 0, "first_changed": 0, "expected_first": [0, 0], "expected_in_five": [0, 0], "other_files_left_five": 0}
            for d in documents:
                for q in d["queries"]:
                    tops = [[Path(hit.path).name for hit in ask(finder, q["q"], 5)] for finder in (old, new)]
                    wanted = q.get("expect") or []
                    wanted = {Path(name).name for name in ([wanted] if isinstance(wanted, str) else wanted)}
                    files["questions"] += 1
                    files["first_changed"] += tops[0][:1] != tops[1][:1]
                    files["other_files_left_five"] += bool({name for name in tops[0] if not name.endswith(".wav")} - set(tops[1]))
                    for n, top in enumerate(tops):
                        files["expected_first"][n] += bool(wanted & set(top[:1]))
                        files["expected_in_five"][n] += bool(wanted & set(top))
            report["documents"] = files
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("sounds")
    one.add_argument("--sources", type=Path, required=True)
    one.add_argument("--sounds", type=Path, required=True)
    one = commands.add_parser("transcribe")
    one.add_argument("--engine", choices=("transcribe", "whisper", "llama"), required=True)
    one.add_argument("--program", type=Path, required=True)
    one.add_argument("--model", type=Path, required=True)
    one.add_argument("--projector", type=Path)
    one.add_argument("--sounds", type=Path, required=True)
    one.add_argument("--out", type=Path, required=True)
    one.add_argument("--name", default="")
    one.add_argument("--language", default="ko")
    one.add_argument("--threads", type=int, default=4)
    one.add_argument("--backend", default="cpu")
    one.add_argument("--only", nargs="*")
    one.add_argument("extra", nargs="*", help="엔진에 그대로 넘길 것 (-- 뒤에)")
    one = commands.add_parser("score")
    one.add_argument("--sounds", type=Path, required=True)
    one.add_argument("results", type=Path, nargs="+")
    one = commands.add_parser("find")
    one.add_argument("--sounds", type=Path, required=True)
    one.add_argument("--work", type=Path, required=True, help="시험용 색인을 둘 폴더")
    one.add_argument("--documents", type=Path, nargs="*", default=[ROOT / "evals" / "test_data.json"],
                     help="함께 색인할 문서와 그 질문 (녹음이 문서 검색에 끼어드는지 본다)")
    one.add_argument("--gate", type=float, nargs="*", help="searcher.SPEECH_GATE 대신 볼 값들")
    one.add_argument("--rows", action="store_true", help="질문마다의 결과도")
    one.add_argument("--out", type=Path)
    one.add_argument("results", type=Path, nargs="*")
    one = commands.add_parser("rank")
    one.add_argument("--sounds", type=Path, required=True)
    one.add_argument("--work", type=Path, required=True)
    one.add_argument("--sets", nargs="+", default=["tune"], choices=("tune", "tune2", "confirm", "first30"))
    one.add_argument("--out", type=Path)
    one.add_argument("results", type=Path)
    args = parser.parse_args()
    {"rank": rank, "find": find, "sounds": make_sounds, "transcribe": transcribe, "score": compare}[args.command](args)


if __name__ == "__main__":
    main()
