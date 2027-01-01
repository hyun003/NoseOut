"""GitHub 자동 테스트를 시험 파일 단위로 나눠 돌리고, 빠지거나 두 번 돈 파일이 없는지 확인한다(.github/workflows/windows-tests.yml).

- 나누기: `python -m pytest -p scripts.ci_split --group <묶음>`. 목록은 없다. 시험 파일을 그때그때 읽어 정하므로 새 파일도 저절로 한
  묶음에 들어간다.
  - `ocr`: 내용에 OCR이 나오는 파일. 한국어 OCR을 설치한 러너에서 돈다.
  - `first`, `second`: 나머지를 이름 차례대로 놓고 글자 수가 비슷하게 한 번 자른다. 바로 앞 시험에 따라 결과가 달라지는 시험이
    있어, 섞지 않고 차례를 지킨다.
- 확인: `python scripts/ci_split.py`. 모든 묶음이 통과했고, 묶음들이 실제로 읽은 파일을 모으면 tests의 시험 파일과 하나씩 맞아야 한다.
"""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
REST = ("first", "second")
GROUPS = ("ocr", *REST)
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


def pytest_runtest_logreport(report):
    ran[report.nodeid.split("::")[0]] += report.duration


def pytest_terminal_summary(terminalreporter, config):
    terminalreporter.section("파일마다 걸린 시간")
    for name, seconds in sorted(ran.items(), key=lambda item: -item[1]):
        terminalreporter.write_line(f"{seconds:7.1f}s {name}")
    counts = {word: len(terminalreporter.stats.get(word, [])) for word in ("passed", "skipped")}
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"{config.getoption('--group')}={json.dumps({'files': sorted(ran), **counts})}\n")


# 확인: 마지막 작업


def problems(needs: dict, files: list[str]) -> list[str]:
    """`needs`는 GitHub의 needs 값. 비어 있으면 모두 괜찮다."""
    found = [f"{name}: {job['result']}" for name, job in needs.items() if job["result"] != "success"]
    reports = {group: json.loads(text) for job in needs.values() for group, text in job["outputs"].items() if text}
    for group, report in reports.items():
        print(f"{group}: 파일 {len(report['files'])}개, {report['passed']} passed, {report['skipped']} skipped")
    print(f"합계: 시험 파일 {len(files)}개, {sum(r['passed'] for r in reports.values())} passed, "
          f"{sum(r['skipped'] for r in reports.values())} skipped")
    times = Counter(name for report in reports.values() for name in report["files"])
    found += [f"돌지 않은 시험 파일: {name}" for name in files if not times[name]]
    found += [f"두 번 이상 돈 시험 파일: {name}" for name, count in times.items() if count > 1]
    return found


def main() -> int:
    needs = json.loads(os.environ["NEEDS"])
    found = problems(needs, test_files()) if needs else ["확인할 묶음이 없습니다."]
    print("\n".join(found) or "모든 묶음이 통과했고, 모든 시험 파일이 한 번씩 돌았습니다.")
    return 1 if found else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
