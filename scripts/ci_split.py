"""GitHub 자동 테스트를 시험 파일 단위로 나눠 돌리고, 빠지거나 두 번 돈 파일이 없는지 확인한다(.github/workflows/windows-tests.yml).

- 나누기: `python -m pytest -p scripts.ci_split --group <묶음>`. 목록은 없다. 시험 파일을 그때그때 읽어 정하므로 새 파일도 저절로 한
  묶음에 들어간다.
  - `ocr`: 내용에 OCR이 나오는 파일. 한국어 OCR을 설치한 러너에서 돈다.
  - `first`, `second`: 나머지를 이름 차례대로 놓고 글자 수가 비슷하게 한 번 자른다. 바로 앞 시험에 따라 결과가 달라지는 시험이
    있어, 섞지 않고 차례를 지킨다.
  - 알려진 까닭(KNOWN_SKIPS)이 아닌데 건너뛴 시험이 있으면 그 묶음은 실패한다. 파일에는 OCR이라는 말이 없고 공용 픽스처나 표시로만
    OCR을 쓰는 시험은 OCR이 없는 묶음으로 가서 조용히 건너뛰기 때문이다.
- 확인: `python scripts/ci_split.py`. 모든 묶음이 통과했고, 묶음마다 실제로 읽은 파일이 여기서 다시 나눈 것과 똑같아야 한다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
REST = ("first", "second")
GROUPS = ("ocr", *REST)
# 러너에서 건너뛰어도 되는 까닭(내려받지 않는 모델·엔진·FFmpeg, 러너의 디스크와 설정). 다른 까닭으로 건너뛴 시험이 있으면 실패한다.
KNOWN_SKIPS = {
    r"missing vendor\llama\llama-server.exe",
    "speech engine not in vendor/transcribe and models",
    "ffmpeg not in vendor/ffmpeg",
    "ffmpeg not installed",
    "ffmpeg가 없다",
    "이 볼륨은 일반 권한 USN을 쓸 수 없음",
    "시스템의 긴 경로가 켜져 있어 그대로 열린다",
    "진짜 클립보드와 마우스를 쓰는 시험은 러너에서만 돈다",       # 러너에서 변수가 빠지면 건너뛰지 않고 실패한다 (test_real_clipboard.py)
}
USES_OCR = re.compile(r"(?<![a-z])ocr(?![a-z])", re.IGNORECASE)      # ocr.text_of_image, requires_ocr, "OCR이"


def test_files() -> list[str]:
    """pytest가 기본으로 찾는 이름의 파일."""
    found = {path for name in ("test_*.py", "*_test.py") for path in (ROOT / "tests").rglob(name)}
    return sorted(path.relative_to(ROOT).as_posix() for path in found)


def split() -> dict[str, str]:
    """시험 파일마다 묶음 하나."""
    texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in test_files()}
    groups = {name: "ocr" for name, text in texts.items() if USES_OCR.search(text)}
    rest = {name: len(text) for name, text in texts.items() if name not in groups}
    before = 0
    for name, size in rest.items():
        groups[name] = REST[int((before + size / 2) * len(REST) / sum(rest.values()))] if size else REST[0]
        before += size
    return groups


# 나누기: pytest 플러그인

ran: dict[str, float] = {}      # 읽은 시험 파일 → 걸린 초
unknown_skips: list[str] = []


def pytest_addoption(parser):
    parser.addoption("--group", choices=GROUPS, required=True, help="돌릴 묶음")


def pytest_configure(config):
    config.ci_groups = split()


def pytest_ignore_collect(collection_path, config):
    if collection_path.is_relative_to(ROOT):
        group = config.ci_groups.get(collection_path.relative_to(ROOT).as_posix())
        if group and group != config.getoption("--group"):
            return True
    return None


def pytest_collectreport(report):
    if report.nodeid.endswith(".py"):
        ran.setdefault(report.nodeid, 0.0)
    check_skip(report)


def pytest_runtest_logreport(report):
    ran[report.nodeid.split("::")[0]] += report.duration
    check_skip(report)


def check_skip(report):
    """표시, 픽스처, 도우미 함수, 모듈 전체, xfail 가운데 무엇으로 건너뛰었든 여기를 지난다."""
    if report.skipped:
        reason = report.wasxfail if hasattr(report, "wasxfail") else report.longrepr[2].removeprefix("Skipped: ")
        if reason not in KNOWN_SKIPS:
            unknown_skips.append(f"{report.nodeid}: {reason}")


def pytest_sessionfinish(session):
    if unknown_skips and session.exitstatus == 0:
        session.exitstatus = 1


def pytest_terminal_summary(terminalreporter, config):
    if unknown_skips:
        terminalreporter.section("러너에서 건너뛰면 안 되는 시험")
        for line in unknown_skips:
            terminalreporter.write_line(line)
        terminalreporter.write_line("")
        terminalreporter.write_line("한국어 OCR이 없어서라면: 시험 파일의 설명에 OCR이라고 적는다. 그러면 한국어 OCR을 설치한 ocr 묶음으로 간다.")
        terminalreporter.write_line("러너에서 늘 건너뛰는 것이 맞다면: 까닭을 scripts/ci_split.py의 KNOWN_SKIPS에 더한다.")
    terminalreporter.section("파일마다 걸린 시간")
    for name, seconds in sorted(ran.items(), key=lambda item: -item[1]):
        terminalreporter.write_line(f"{seconds:7.1f}s {name}")
    counts = {word: len(terminalreporter.stats.get(word, [])) for word in ("passed", "skipped")}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"{config.getoption('--group')}={json.dumps({'files': sorted(ran), **counts})}\n")


# 확인: 마지막 작업


def report_problems(group: str, text: str, files: list[str]) -> list[str]:
    """한 묶음이 낸 결과를 여기서 나눈 파일(files)과 견준다."""
    try:
        report = json.loads(text)
        ran_files, counts = report["files"], [report["passed"], report["skipped"]]
        if not isinstance(ran_files, list) or not all(isinstance(name, str) for name in ran_files):
            raise TypeError("files")
    except (ValueError, KeyError, TypeError) as error:
        return [f"{group}: 결과를 읽을 수 없습니다({type(error).__name__}: {error}): {text[:80]!r}"]
    print(f"{group}: 파일 {len(ran_files)}개, {counts[0]} passed, {counts[1]} skipped")
    found = []
    if not all(type(count) is int and count >= 0 for count in counts) or sum(counts) == 0:
        found.append(f"{group}: 시험 수가 올바르지 않습니다: {counts[0]!r} passed, {counts[1]!r} skipped")
    found += [f"{group}: 돌지 않은 시험 파일: {name}" for name in files if name not in ran_files]
    found += [f"{group}: 이 묶음에 없어야 할 파일: {name}" for name in ran_files if name not in files]
    found += [f"{group}: 두 번 이상 나온 파일: {name}" for name in sorted(set(ran_files)) if ran_files.count(name) > 1]
    return found


def problems(needs: dict) -> list[str]:
    """`needs`는 GitHub의 needs 값. 비어 있으면 모두 괜찮다."""
    result, outputs = needs["group"]["result"], needs["group"]["outputs"]
    groups = split()
    found = [] if result == "success" else [f"묶음의 결과가 success가 아닙니다: {result}"]
    found += [f"어느 묶음에도 없는 시험 파일: {name}" for name in test_files() if groups.get(name) not in GROUPS]
    for group in GROUPS:
        found += report_problems(group, outputs.get(group) or "", [name for name in groups if groups[name] == group])
    return found


def main() -> int:
    try:
        found = problems(json.loads(os.environ["NEEDS"]))
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        found = [f"NEEDS를 읽을 수 없습니다({type(error).__name__}: {error})"]
    print("\n".join(found) or "모든 묶음이 통과했고, 모든 시험 파일이 제 묶음에서 한 번씩 돌았습니다.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
