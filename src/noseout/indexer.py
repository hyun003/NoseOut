"""고른 폴더를 색인과 맞춘다: 새 파일·바뀐 파일은 다시 읽고, 없어진 파일은 지운다. 원본 Indexer.swift의 문서·이미지·PDF
부분을 따른다(음성·영상·OCR·코드는 이후 단계). 사용자 파일은 읽기만 하고, 쓰는 곳은 색인 파일과 그 옆 임시 폴더뿐이다."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import sqlite3
import time
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from typing import Callable, Iterator

import requests

from . import code as code_files
from . import ahead, crawler, extractors, hangul, media, ocr, original, parts, places, prompts, reading, retries, rules, scope, search_text
from .engine import BadAnswer, Embedder, InputRejected, control, doubts
from .original import Original
from .retries import DOUBT_REST, ENGINE_DOUBT, ENGINE_SILENT, ENGINE_STOPPED, EngineUnstable  # noqa: F401 (시험이 여기서 가져간다)
from .store import IndexStore, signed64
from .workdir import working_folder
from . import pathkey, spelling

log = logging.getLogger("noseout")

PHOTO_BUDGET = 140
SCREENSHOT_BUDGET = 280
PAGE_BUDGET = 280
KEPT = "kept previous index"            # files.detail: 바뀌지 않은 파일을 다시 읽지 못해 전의 내용을 두었다
REREADS = 3                             # 그런 파일을 다시 읽어 보는 횟수("rereads")와, 전에 읽은 영상을 살펴보는 횟수("checks")
OCR_NOT_READY, OCR_FAILED = "not ready", "failed"      # files.info의 "ocr": 글자를 읽지 못한 까닭 (_ocr_came)
OCR_LATER = "text recognition is not ready"
FRAME_BUDGET = 70
TEXT_BATCH = 16
# 긴 파일 나눠 읽기 (원본 IndexOptions): BIG_PDF_PAGES쪽 이하 PDF는 한 번에, 더 긴 PDF는 PDF_STEP쪽씩,
# 문서는 DOC_STEP청크(약 64,000자)씩. 모든 파일의 첫 단계를 먼저 하고, 나머지는 finish_long_files에서.
BIG_PDF_PAGES = 50
PDF_STEP = 30
DOC_STEP = 40
# 색인 버전 (U2, docs/progress.md). 4단계까지는 설정 문자열 하나(meta vector_source)를 통째로 비교했는데, 그러면
# 문서·이미지 벡터가 그대로인데도 음성·영상 설정이 더해졌다는 이유로 색인을 거부했고(4단계), 반대로 HTML 추출이
# 바뀌어 벡터 입력이 달라졌는데도 알아채지 못했다(3단계). 그래서 둘로 나눈다:
# - ENGINE: 모든 벡터를 만든 모델·양자화·llama.cpp. 다르면 섞을 수 없으므로 색인을 건드리지 않고 거부한다.
# - COMPONENTS: 종류별로 벡터나 키워드를 만드는 조건. 하나가 바뀌면 그 구성요소에 해당하는 파일만 pending으로 돌려
#   다음 sync에서 다시 읽는다. 다시 읽기 전까지 기존 구간은 지우지 않는다(검색에 남는다).
# 추출·OCR·임베딩 입력을 바꾸면 해당 구성요소의 버전을 올린다(AGENTS.md).
INDEX_FORMAT = "2"
ENGINE = "embeddinggemma-2@bfcd298 q8_0 llama.cpp-b11461"
_HTML = "(lower(path) LIKE '%.html' OR lower(path) LIKE '%.htm')"
_SCANNED_PDF = "kind = 'pdf' AND id IN (SELECT file FROM segments WHERE kind = 'page_image')"
# 글자가 조금 든 쪽(200자 미만)이 있는 PDF. 그런 쪽은 전에 그림 벡터만 있었고, 쪽 번호나 머리글만 글자인 스캔은 그림 속 글자를 읽지 않았다.
# 스캔에서 읽은 글자가 적은 쪽과 구별할 수 없어 그런 PDF도 든다. 글 구간도 있는 쪽은 그림이 대부분인데 그림 속 글자를 읽지 않았을 수 있다
_SHORT_PAGES = f"""kind = 'pdf' AND (id IN (SELECT s.file FROM segments s JOIN fts t ON t.rowid = s.id
                     WHERE s.kind = 'page_image' AND length(t.body) BETWEEN 1 AND {extractors.MIN_PAGE_TEXT - 1})
                  OR id IN (SELECT i.file FROM segments i JOIN segments t ON t.file = i.file AND t.loc = i.loc
                     WHERE i.kind = 'page_image' AND t.kind = 'page'))"""
# 이름: (현재 버전, 그 구성요소가 바뀌면 다시 읽을 파일을 고르는 SQL 조건)
COMPONENTS: dict[str, tuple[str, str]] = {
    "image.vectors": (f"photo{PHOTO_BUDGET}", "kind = 'image'"),
    "screenshot.vectors": (f"shot{SCREENSHOT_BUDGET}", "kind = 'screenshot'"),
    "screenshot.ocr": ("winocr1", "kind = 'screenshot'"),
    "pdf.vectors": (f"page{PAGE_BUDGET} text{extractors.PAGE_TEXT_LIMIT} render{extractors.RENDER_PIXELS}",
                    "kind = 'pdf'"),
    "pdf.ocr": ("winocr1", _SCANNED_PDF),
    "pdf.short_text": (f"words{extractors.SHORT_PAGE_WORDS} near1 ocr2", _SHORT_PAGES),
    "doc.vectors": (f"chunk{extractors.CHUNK_SIZE}/{extractors.CHUNK_OVERLAP}", "kind = 'doc'"),
    "doc.html": ("htmlparser1", f"kind = 'doc' AND {_HTML}"),
    # </head>가 없는 HTML의 본문 읽기. 전에는 글 전체가 빠져 "no text"였으므로 그것만 다시 읽는다(나머지의 추출은 그대로다)
    "doc.html.head": ("optional1", f"kind = 'doc' AND {_HTML} AND state = 'skipped' AND detail = 'no text'"),
    # 넣은 글(변경 추적), 콘텐츠 컨트롤과 글상자 안의 글, 각주, 머리말·꼬리말, 칸 안의 표, 표의 빈 칸. 색인만 보고는 그런 것이 있는 문서를 가려낼 수 없다
    "doc.docx": ("whole2", "kind = 'doc' AND lower(path) LIKE '%.docx'"),
    "audio.vectors": (f"audio{media.AUDIO_WINDOW:g}/{media.AUDIO_HOP:g}s", "kind = 'audio'"),
    "video.vectors": (f"frame{FRAME_BUDGET}/{media.FRAME_INTERVAL:g}s audio{media.AUDIO_WINDOW:g}/{media.AUDIO_HOP:g}s",
                      "kind = 'video'"),
    # 아주 짧거나 길이가 적혀 있지 않은 영상과 녹음. 전에는 장면이나 소리를 얻지 못했다: 그런 것만 다시 읽는다
    "audio.short": ("any1", "kind = 'audio' AND state = 'skipped' AND detail = 'silent or shorter than 2 s'"),
    "video.short": ("any1", """kind = 'video' AND (state = 'failed' AND detail LIKE 'ffmpeg failed (%) on video frames'
                    OR state = 'skipped' AND detail = 'no frames or sound' OR info LIKE '%"frames": "0"%'
                    OR info LIKE '%"sound_windows": "0"%' AND json_extract(info, '$.duration') + 0 < 4)"""),
    # 표지 그림이 따로 든 영상. 전에는 그림 없는 것으로 보았다. 표지가 있었는지는 적혀 있지 않아, 그림 없이 끝난 것만 한 번 다시 읽는다
    "video.cover": ("skip1", """kind = 'video' AND (state = 'failed' AND detail LIKE 'ffmpeg failed (%) on video frames'
                    OR state = 'skipped' AND detail = 'no frames or sound' OR info LIKE '%"frames": "0"%')"""),
    # 중간에 크기나 색 정보가 거듭 바뀌거나 그대로 이어 붙인 영상. 전에는 장면을 하나도 얻지 못하고 실패했다
    "video.steady": ("any1", "kind = 'video' AND state = 'failed' AND detail LIKE 'ffmpeg failed (%) on video frames'"),
}
# 코드 색인(code.sqlite, 6단계)의 구성요소. 일반 색인의 표와 따로 둔다: 두 색인은 서로의 파일을 갖지 않는다.
# "code1": 원본 IndexOptions.fingerprint와 같은 뜻(줄 묶음, 저장소 기준 경로를 제목으로). 읽는 방법을 바꾸면 올린다.
CODE_COMPONENTS: dict[str, tuple[str, str]] = {
    "code.vectors": (f"code1 lines{code_files.STRETCH}", "kind = 'code'"),
}
# 4단계까지의 설정 문자열 (형식 1). 이 두 개만 형식 2로 옮긴다. 그 밖의 문자열은 거부한다.
LEGACY_STAGE2_3 = f"{ENGINE} photo140 shot280 page280 chunk1800/200"
LEGACY_STAGE4 = f"{LEGACY_STAGE2_3} frame70/3s audio30/25s"
LEGACY_COMPONENTS = {
    # 2·3단계(ca753ed, aa9199c): 문서·이미지·PDF 벡터 조건은 지금과 같다(코드 diff로 확인). OCR이 없었고, 2단계의 HTML
    # 추출은 지금과 달랐다(3단계 색인과 문자열로 구분할 수 없어 HTML은 다시 읽는다). 음성·영상은 건너뛰어 색인에 없다.
    LEGACY_STAGE2_3: {"image.vectors": "photo140", "screenshot.vectors": "shot280", "screenshot.ocr": "none",
                      "pdf.vectors": "page280 text4000 render1400", "pdf.ocr": "none",
                      "doc.vectors": "chunk1800/200", "doc.html": "regex0",
                      "audio.vectors": "none", "video.vectors": "none"},
    # 4단계(f672ed5): 지금과 같다.
    LEGACY_STAGE4: {"image.vectors": "photo140", "screenshot.vectors": "shot280", "screenshot.ocr": "winocr1",
                    "pdf.vectors": "page280 text4000 render1400", "pdf.ocr": "winocr1",
                    "doc.vectors": "chunk1800/200", "doc.html": "htmlparser1",
                    "audio.vectors": "audio30/25s", "video.vectors": "frame70/3s audio30/25s"},
}
# 형식 2 색인에 옛 코드가 실수로 쓰지 않도록 vector_source 자리에 남기는 표지 (옛 코드는 다른 문자열이라 거부한다)
VECTOR_SOURCE_MARKER = f"index-format-{INDEX_FORMAT}; see meta 'engine' and 'components'"


# 분석 순서 (2026-10-14, 드라이브 전체 이름 검색 + 선택 범위 AI 분석). 원본은 종류 순서(스크린샷·그림·PDF·문서)로 읽었다.
# 선택 범위가 넓어지면 큰 영상·음성 몇 개가 앞을 막아 문서 대부분이 늦게 검색된다. 그래서 파일마다 분석 비용(초)을 대략
# 추정하고, 최근에 바뀐 파일은 비용을 낮게 쳐서 "최근 파일·작은 문서 먼저, 큰 영상·음성 나중"으로 읽는다. 읽는 순서만
# 바꾼다: 벡터·점수·위치는 순서와 무관하다(전후 평가 동일, docs/progress.md). 값은 이 PC(RTX 4070 SUPER)의 대략치다.
COST_BASE = {"image": 0.15, "screenshot": 0.45, "pdf": 0.4, "doc": 0.1, "audio": 0.5, "video": 1.0}
COST_PER_MB = {"image": 0.02, "screenshot": 0.02, "pdf": 0.6, "doc": 2.0,
               "audio": 0.6,     # 약 1MB/분, 30초 창(25초 간격)마다 약 0.25초
               "video": 0.5}     # 약 2MB/분 이상, 3초 간격 장면 + 소리 창
COST_CAP = {"pdf": 12.0, "doc": 6.0}   # 긴 PDF·문서는 첫 단계만 먼저 읽는다(나머지는 finish_long_files)
RECENT_WEIGHT = ((7, 4.0), (90, 2.0))   # (며칠 안에 바뀜, 비용을 나눌 값)


def estimated_seconds(kind: str, size: int) -> float:
    cost = COST_BASE.get(kind, 0.2) + COST_PER_MB.get(kind, 0.1) * size / 1_000_000
    return min(cost, COST_CAP[kind]) if kind in COST_CAP else cost


def priority(kind: str, size: int, mtime: float, now: float) -> float:
    """작을수록 먼저. 추정 비용을 최근성으로 나눈다."""
    age_days = max(0.0, (now - mtime) / 86400)
    weight = next((w for days, w in RECENT_WEIGHT if age_days <= days), 1.0)
    return estimated_seconds(kind, size) / weight


class Less(extractors.ExtractError):
    """바뀌지 않은 파일을 다시 읽었는데 전보다 적게 읽혔다. 도구나 부품의 탓일 수 있으므로 전에 읽은 것을 그대로 둔다."""


class IncompatibleIndex(RuntimeError):
    """다른 벡터로 만든 색인. 색인 파일은 바꾸지 않았다."""


@dataclass
class VersionCheck:
    created: bool = False
    migrated_from: str | None = None         # "stage2-3" | "stage4" | None
    changed_components: list[str] = field(default_factory=list)
    requeued: int = 0


def current_components(components: dict[str, tuple[str, str]] | None = None) -> dict[str, str]:
    return {name: version for name, (version, _) in (components or COMPONENTS).items()}


def check_versions(store: IndexStore, components: dict[str, tuple[str, str]] | None = None) -> VersionCheck:
    """색인의 버전을 확인하고, 호환되면 바뀐 구성요소의 파일만 pending으로 돌린다(한 트랜잭션). 엔진이 다르거나
    모르는 옛 형식이면 IncompatibleIndex를 내고 색인은 그대로 둔다."""
    components = components or COMPONENTS
    result = VersionCheck()
    db = store.db
    fmt, legacy = store.meta("index_format"), store.meta("vector_source")
    if fmt is None and legacy is None:
        # 버전 기록이 없는데 벡터가 이미 있으면 어떤 조건으로 만든 것인지 알 수 없다: 새 색인으로 보지 않는다
        if db.execute("SELECT 1 FROM segments WHERE vec IS NOT NULL LIMIT 1").fetchone():
            raise IncompatibleIndex(_refusal(store, "no version record, but vectors are present"))
        _write_versions(store, components=components)
        result.created = True
        return result
    if fmt == INDEX_FORMAT:
        engine = store.meta("engine")
        if engine != ENGINE:
            raise IncompatibleIndex(_refusal(store, f"engine {_shown(engine)}"))
        stored = json.loads(store.meta("components") or "{}")
    elif fmt is None and legacy in LEGACY_COMPONENTS and components is COMPONENTS:
        stored = LEGACY_COMPONENTS[legacy]
        result.migrated_from = "stage2-3" if legacy == LEGACY_STAGE2_3 else "stage4"
    else:
        raise IncompatibleIndex(_refusal(store, f"format {_shown(fmt)}, vectors {_shown(legacy)}"))
    result.changed_components = [name for name, version in current_components(components).items()
                                 if stored.get(name) != version]
    try:
        for name in result.changed_components:
            # 다시 읽을 파일만 pending으로. 구간은 지우지 않는다: 다시 읽을 때 새 구간으로 바뀐다(Indexer._index)
            result.requeued += db.execute(
                f"UPDATE files SET state = 'pending' WHERE state != 'pending' AND ({components[name][1]})").rowcount
        _write_versions(store, commit=False, components=components)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return result


def version_problem(store: IndexStore, components: dict[str, tuple[str, str]] | None = None) -> str | None:
    """이 프로그램의 벡터와 섞을 수 없는 색인이면 그 이유, 아니면 None. check_versions와 같은 판정이지만 색인을 읽기만
    한다(검색 서비스가 열 때 쓴다: 엔진이 다른 색인의 벡터를 안내 없이 비교하지 않게, 6단계 최종 점검)."""
    components = components or COMPONENTS
    fmt, legacy = store.meta("index_format"), store.meta("vector_source")
    if fmt is None and legacy is None:
        vectors = store.db.execute("SELECT 1 FROM segments WHERE vec IS NOT NULL LIMIT 1").fetchone()
        return "no version record, but vectors are present" if vectors else None
    if fmt == INDEX_FORMAT:
        engine = store.meta("engine")
        return None if engine == ENGINE else f"engine {_shown(engine)}"
    if fmt is None and legacy in LEGACY_COMPONENTS and components is COMPONENTS:
        return None
    return f"format {_shown(fmt)}, vectors {_shown(legacy)}"


def _shown(version: str | None) -> str:
    """기록에 적을 버전. 색인에서 읽은 글이라 버전처럼 생긴 것만 적는다."""
    return repr(version) if version is None or re.fullmatch(r"[\w.@+/;' -]{1,120}", version) else "unknown"


def _write_versions(store: IndexStore, commit: bool = True, components: dict | None = None) -> None:
    rows = [("index_format", INDEX_FORMAT), ("engine", ENGINE),
            ("components", json.dumps(current_components(components), sort_keys=True)),
            ("vector_source", VECTOR_SOURCE_MARKER)]
    store.db.executemany("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", rows)
    if commit:
        store.db.commit()


def _refusal(store: IndexStore, found: str) -> str:
    return (f"index was made with other vectors ({found}; this program uses {ENGINE!r}). The index at {store.path.name} "
            f"was left unchanged. Make a new index file with another --db path; delete the old one yourself only "
            f"after the new one is ready.")


@dataclass
class SyncReport:
    added: int = 0
    changed: int = 0
    removed: int = 0
    unchanged: int = 0
    skipped: dict[str, str] = field(default_factory=dict)
    results: dict[str, str] = field(default_factory=dict)   # path → done/skipped/failed: 이유
    seconds: float = 0.0
    stopped: bool = False                                     # should_stop으로 중간에 멈춤 (남은 파일은 pending)
    planned: int = 0                                          # 이번에 읽을 파일 수
    estimated: float = 0.0                                    # 그 추정 분석 시간(초)
    plan: list[tuple[str, str, int]] = field(default_factory=list)   # 이번에 읽을 파일 모두: (경로, 종류, 크기)
    left: list[retries.Left] = field(default_factory=list)    # 마쳤는데도 다 읽지 못한 파일 (중지했으면 세지 않는다)


def _plain(text: str, limit: int = 300) -> str:
    """예외 문구를 색인에 적을 수 있게. 짝 없는 서로게이트가 있으면 SQLite가 받지 않아 실패 기록 자체가 실패한다."""
    return text.encode("utf-8", "replace").decode("utf-8")[:limit]


def _budget(kind: str) -> int:
    return SCREENSHOT_BUDGET if kind == "screenshot" else PHOTO_BUDGET


def _letters_of(picture: str | bytes | None) -> tuple[str, str | None]:
    """그림의 글자와, 읽지 못했으면 그 까닭. 글자가 없는 그림은 ("", None)이다."""
    try:
        return ocr.text_of_image(picture), None
    except ocr.NotReady:
        return "", OCR_NOT_READY
    except ocr.Failed:
        log.warning("Windows OCR failed on a picture", exc_info=True)
        return "", OCR_FAILED


def unread_without_tool(db: sqlite3.Connection) -> list[tuple[int, str]]:
    """FFmpeg가 없어 읽지 못한 영상과 녹음 (id, 경로). 버전이 바뀌어 다시 읽으려다 못 읽은 파일(done으로 남는다)도 들어간다."""
    return db.execute("""SELECT id, path FROM files WHERE state IN ('failed', 'done') AND kind IN ('audio', 'video')
                         AND detail LIKE '%' || ?""", (parts.NEEDED,)).fetchall()


def disk_changed(store: IndexStore, path: str, file_id: int) -> bool:
    """같은 드라이브 문자에 지금 다른 디스크가 꽂혀 있는가. 그러면 그 파일이 지워진 것이 아니다: 읽은 내용을 그대로 둔다."""
    if path[1:2] != ":":
        return False
    device = store.db.execute("SELECT device FROM files WHERE id = ?", (file_id,)).fetchone()[0]
    folder = os.path.dirname(path)
    while True:
        try:
            return signed64(os.stat(folder).st_dev) != device
        except OSError:
            if folder == os.path.dirname(folder):
                return True             # 드라이브가 통째로 없다
            folder = os.path.dirname(folder)


Chosen = places.Range       # 사용자가 AI에 읽기를 허락한 범위: 고른 폴더(제외 폴더를 뺀)와 '내용 분석'으로 하나씩 고른 파일


class Indexer:
    def __init__(self, store: IndexStore, embedder: Embedder | Callable[[], Embedder], code: bool = False,
                 release: Callable[[], None] | None = None, note: reading.ReadingNote | None = None,
                 cancelled: Callable[[], bool] | None = None, chosen: Callable[[], "Chosen"] | None = None,
                 job: retries.Job | None = None, settled: Callable[[], int | None] | None = None,
                 still: Callable[[str], bool] | None = None, looking: Callable[[int, int], None] | None = None,
                 hold: Callable[[], bool] | None = None):
        """`code`: 코드 색인(code.sqlite)을 맞춘다. 코드 파일만 걷고(crawler code=True) 줄 묶음으로 읽는다.
        `embedder`가 엔진을 띄우는 함수면 엔진이 죽었을 때 다시 띄운다. `release`: 그 함수가 엔진을 기억해 두는 경우 놓게 한다.
        `cancelled`: 앱을 끄는 중이라 지금 파일도 끝내지 않는다('중지'는 지금 파일을 끝낸다).
        `chosen`: 지금 사용자가 고른 범위. 색인하는 사이 바뀔 수 있어 파일을 읽기 직전마다 묻는다. 없으면 sync에 준 범위를 쓴다.
        `job`: 여러 번 맞추는 것이 한 작업이면 준다. 그때 `embedder`는 떠 있는 엔진을 주거나 job.launch로 띄우고(다른 색인기가 다시 띄울 수 있어 쓸
        때마다 묻는다), 부른 쪽이 마지막에 read_last를 부른다. 없으면 맞출 때마다 하나이고 맨 끝 차례까지 여기서 한다.
        `settled`: 범위를 확정했으면 그 차례(바뀔 때마다 는다), 사용자가 아직 되돌릴 수 있으면 None (_forget).
        `still`: 이 경로가 지금도 고른 범위 안인가. `chosen`과 달리 색인 스레드 밖에서도 부를 수 있다(사진을 미리 읽는 스레드가 묻는다).
        `looking(몇 번째, 모두)`: 읽는 것이 아니라 전에 읽은 영상을 살피는 중이다(_mistimed). 다 살폈으면 (0, 0).
        `hold`: 일시정지를 눌렀는가. 살피던 것을 놓고 checkpoint에서 기다린 뒤 그 영상부터 다시 살핀다."""
        self.store = store
        self._launch = embedder if callable(embedder) and not isinstance(embedder, Embedder) else None
        self._embedder = None if self._launch else embedder     # 떠 있는 엔진
        self._release = release
        self._note = note or reading.ReadingNote()
        self._cancelled = cancelled or (lambda: False)
        self._part = "text"                   # 엔진에 마지막으로 보낸 것의 종류: text | image | audio
        self._used: set[str] = set()          # 지금 파일로 보낸 종류들
        self._chosen = chosen
        self._still = still or (lambda path: not (here := self._scope()) or here.allows(path))
        self._looking, self._hold = looking or (lambda *_: None), hold or (lambda: False)
        self._given: Chosen | None = None     # 지금 sync에 준 범위
        self._settled = settled or (lambda: 0)
        self._turn: int | None = 0            # 지금 sync를 시작할 때의 _settled
        self.code = code
        self.versions = check_versions(store, CODE_COMPONENTS if code else COMPONENTS)
        store.ensure_path_index()
        store.ensure_odd_index()
        self._doubted: set[bytes] = set()     # 이미 적었는데 믿을 수 없게 된 벡터 (engine.doubts)
        store.ensure_erasing()
        self._shared = job
        self.job = job or retries.Job()
        self._start_error: Exception | None = None
        self._should_stop: Callable[[], bool] = lambda: False   # 이번 sync의 중지. ffmpeg처럼 오래 걸리는 단계가 도중에도 본다
        self._room = ahead.Room()
        self._ahead: ahead.Ahead | None = None                  # 다음 사진을 미리 읽는 중이면

    @property
    def embedder(self) -> Embedder:
        if self._launch and (self._embedder is None or self._shared):
            try:
                self._embedder = self._launch() if self._shared else self.job.launch(self._launch)     # 필요할 때만 서버를 띄운다
            except Exception as error:
                if self._should_stop() or self._cancelled():       # 띄우는 중에 멈췄다
                    raise extractors.Stopped from None
                self._start_error = error           # 파일을 읽다가 났어도 파일 탓이 아니다(_index가 구분한다)
                raise
        self._embedder.cancelled = self._cancelled      # 글을 여러 요청으로 나눠 보내는 사이에도 본다(engine.Embedder._ask)
        return self._embedder

    def sync(self, roots: list[str | Path], finish_long: bool = True,
             progress: Callable[[int, int, str, str], None] | None = None,
             should_stop: Callable[[], bool] | None = None,
             checkpoint: Callable[[], None] | None = None,
             exclusions: list[str | Path] | None = None,
             on_plan: Callable[[int, float], None] | None = None) -> SyncReport:
        """`on_plan(파일 수, 추정 초)`은 읽기 전에 한 번 불린다. `progress(처리한 수, 전체 수, 경로, 결과)`는 파일(긴 파일은 단계)마다 불린다. `should_stop()`이 참이면 다음
        파일 앞에서 멈춘다: 파일마다 커밋하므로 이미 읽은 것은 남고, 남은 파일은 pending으로 다음 sync에서 이어진다."""
        started = time.perf_counter()
        exclusions = self._limits(roots, exclusions)
        for root in roots:
            if self._given.lost(root):
                raise ValueError(f"not a folder: {root}")      # 네트워크 드라이브의 주소가 지금 풀리지 않는다
        found = crawler.crawl(roots, exclusions=exclusions, code=self.code, chosen=self._scope().folders)
        at = [pathkey.plain(Path(root).resolve()) for root in roots]
        self._remember({places.key(root): place for root, place in zip(roots, at, strict=True)})
        known: dict[str, tuple[int, int, float, int, str]] = {}
        for place in at:
            for path, row in self.store.files_under(place).items():
                if path not in known or path.startswith(place):
                    known[path] = (*row, place)
        return self._apply(found, known, exclusions, started, finish_long, progress, should_stop, checkpoint, on_plan)

    def _limits(self, roots: list[str | Path], exclusions: list[str | Path] | None) -> list[str]:
        """이번에 맞출 범위를 정하고, 제외한 폴더를 색인에 적힌 꼴로 준다(places.py)."""
        self._turn = self._settled()
        self._given = Chosen(list(roots), exclusions or [], known=places.load(self.store.db))
        return self._given.excluded_surely

    def _remember(self, reached: dict[str, str]) -> None:
        """고른 폴더가 어디를 가리키는지 적어 둔다: 네트워크 드라이브가 끊기면 알 수 없다. 읽을 때의 꼴 그대로 적는다."""
        known = places.load(self.store.db)
        if places.remember(self.store.db, {**self._scope().memory(), **{
                folder: places.added(known.get(folder, []), place) for folder, place in reached.items()}}):
            self.store.commit()

    def sync_files(self, paths: list[str | Path],
                   progress: Callable[[int, int, str, str], None] | None = None,
                   should_stop: Callable[[], bool] | None = None,
                   checkpoint: Callable[[], None] | None = None,
                   on_plan: Callable[[int, float], None] | None = None) -> SyncReport:
        """이름 결과에서 '내용 분석'으로 하나씩 고른 파일만 맞춘다(폴더는 승인하지 않는다). 규칙은 crawler.file_problem.
        없어졌거나 규칙에 맞지 않게 된 파일은 색인에서 지운다. 열 수 없는 파일은 지우지 않는다."""
        started = time.perf_counter()
        self._turn = self._settled()
        self._given = Chosen(files=list(paths))
        self._remember({})
        found = crawler.crawl_files(paths)
        known: dict[str, tuple[int, int, float, int, str]] = {}
        for path in paths:
            path = pathkey.plain(os.path.abspath(path))
            for at, row in self.store.files_at(path).items():
                if at not in known or at == path:
                    known[at] = (*row, path)
        return self._apply(found, known, [], started, True, progress, should_stop, checkpoint, on_plan)

    def sync_paths(self, roots: list[str | Path], targets: list[str | Path],
                   progress: Callable[[int, int, str, str], None] | None = None,
                   should_stop: Callable[[], bool] | None = None,
                   checkpoint: Callable[[], None] | None = None,
                   exclusions: list[str | Path] | None = None,
                   on_plan: Callable[[int, float], None] | None = None) -> SyncReport:
        """감시가 알려 준 경로(파일·폴더)만 sync와 같은 규칙으로 맞춘다(6단계). 새 파일·바뀐 파일은 다시 읽고, 없어진
        경로의 색인만 지운다. 열 수 없는 경로·고른 폴더는 지우지 않는다(crawler.crawl_targets)."""
        started = time.perf_counter()
        exclusions = self._limits(roots, exclusions)
        roots = [root for root in roots if not self._given.lost(root)]
        found, covered = crawler.crawl_targets(roots, targets, exclusions=exclusions, code=self.code)
        known: dict[str, tuple[int, int, float, int, str]] = {}
        for path in covered:
            for at, row in [*self.store.files_under(path).items(), *self.store.files_at(path).items()]:
                if at not in known or at.startswith(path):
                    known[at] = (*row, path)
        return self._apply(found, known, exclusions, started, True, progress, should_stop, checkpoint, on_plan)

    def _apply(self, found: crawler.CrawlResult, known: dict[str, tuple[int, int, float, int, str]],
               exclusions: list[str | Path], started: float, finish_long: bool,
               progress: Callable[[int, int, str, str], None] | None,
               should_stop: Callable[[], bool] | None,
               checkpoint: Callable[[], None] | None,
               on_plan: Callable[[int, float], None] | None = None) -> SyncReport:
        report = SyncReport()
        report.skipped = found.skipped
        self._should_stop = should_stop or (lambda: False)
        disk = spelling.Spelling()
        files, olds = self._match(found.files, known, disk)
        seen = {pathkey.key(f.path) for f in files}
        for f in files:
            old = olds.pop(f.path, None)
            if old and old[1:4] == (f.size, f.mtime, signed64(f.file_id)):
                report.unchanged += 1
                if old[4] != f.path:            # 파일이나 폴더 이름의 대소문자만 바뀌었다: 다시 읽지 않고 적힌 경로만 고친다
                    self.store.respell(old[0], f.path)
                continue
            self.store.upsert_file(f.path, f.kind, f.size, f.mtime, f.file_id, f.device, old and old[0])
            if old:
                report.changed += 1
            else:
                report.added += 1
        # 읽지 못한 폴더(접근 거부 등) 아래의 파일은 지워진 것이 아니므로 색인에 남겨 둔다
        unreadable = {pathkey.key(p) for p in found.unreadable}
        under = tuple(p.rstrip("\\") + "\\" for p in unreadable)
        chosen = self._scope()
        # 이번에 맞추는 폴더의 안에 따로 고른 폴더가 있으면, 여기서 보이지 않아도(건너뛰는 폴더의 안이면 그렇다) 그 폴더를 맞출 때 본다
        given = {places.key(folder) for folder in self._given.folders}
        apart = places.Within(place for folder in chosen.folders if places.key(folder) not in given for place in chosen.forms(folder)
                              if scope.excluded(place, self._given.folder_forms))
        for path, (file_id, *_rest, place) in known.items():       # 찾은 파일과 짝이 없는 것만 남았다
            key = pathkey.key(path)
            if scope.excluded(path, exclusions):        # 제외한 것은 바로 지운다. 하나씩 고른 파일은 제외한 폴더 안이어도 찾을 수 있으므로 남긴다
                gone = not chosen.allows(path) and chosen.verdict(path) == places.ERASE
            elif key in unreadable or key.startswith(under) or chosen.picked(path) and not self._given.picked(path):
                gone = False                            # 하나씩 고른 파일은 바깥 폴더를 걸을 때 안 보여도 sync_files가 본다
            elif not spelling.own(path, place, disk):
                gone = False                            # 표기만 다른 다른 폴더의 것이다(대소문자를 구별하는 폴더). 여기서는 살피지 않았다
            elif apart(key) and os.path.lexists(scope.long_path(path)):
                gone = False
            else:
                gone = not disk_changed(self.store, path, file_id)
            if gone and self._may_forget(path):
                self.store.remove_file(file_id)
                report.removed += 1
        self.store.commit()
        if self._shared is None:
            self.job = retries.Job()
        self.job.parts.append((self, seen, report))
        self._take_note(report)
        if odd := self.store.reread_odd():
            log.warning("%d files have vectors that are not right; reading them again", odd)
        self._tools_came(seen)
        self._ocr_came(seen)
        self._once_more(seen)
        # 이번에 고른 폴더에서 찾은 파일만 읽는다 (다른 폴더의 대기 파일은 그 폴더를 sync할 때)
        now, waiting = time.time(), self.waiting(seen)
        todo = sorted((row for place, row in waiting if place.turn == retries.FIRST), key=lambda row: (priority(*row[2:], now), row[1]))
        planned = todo + [row for place, row in waiting if place.turn == retries.LAST]
        report.planned = len(planned)
        report.estimated = sum(estimated_seconds(kind, size) for _, _, kind, size, _ in planned)
        report.plan = [(path, kind, size) for _, (_, path, kind, size, *_) in waiting]
        if on_plan:
            on_plan(report.planned, report.estimated)

        def more(rows: list[tuple]) -> None:
            """읽을 것이 더 생겼다. 계획을 늘려 다시 알린다."""
            report.plan += [(path, kind, size) for _, path, kind, size, *_ in rows]
            report.planned += len(rows)
            report.estimated += sum(estimated_seconds(kind, size) for _, _, kind, size, *_ in rows)
            if rows and on_plan:
                on_plan(report.planned, report.estimated)

        def came() -> list[tuple]:
            """읽는 사이에 FFmpeg를 받았다."""
            again = self._tools_came(seen)
            more(again)
            return again

        def mistimed() -> bool:
            again, stopped = self._mistimed(seen, checkpoint, more)
            return stopped or self._read_files(again, *options)

        options = (report.results, progress, should_stop, checkpoint)
        report.stopped = (self._read_files(todo, *options)
                          or self._read_files(came(), *options)
                          or finish_long and self._read_files(self._long(seen), *options, to_end=True)
                          or mistimed())
        if self._shared is None:
            read_last(self.job, progress, should_stop, checkpoint, finish_long)
        if self._check_photo_dates(seen, checkpoint):
            report.stopped = True
        report.seconds = time.perf_counter() - started
        return report

    def _match(self, found: list[crawler.Found], known: dict[str, tuple[int, int, float, int, str]], disk: spelling.Spelling) \
            -> tuple[list[crawler.Found], dict[str, tuple[int, int, float, int, str]]]:
        """찾은 파일과 색인의 행을 짝짓는다: (한 번씩만 남긴 파일들, 찾은 경로 → (id, 크기, 고친 때, 번호, 적힌 경로)). 짝이 된 행은 `known`에서 뺀다.
        그대로 적힌 행이 먼저다. 표기만 다른 행은 디스크를 보고 같은 파일일 때만 짝이고(대소문자만 바꾼 이름), 그런 행이 더 있으면 하나로 합친다.
        확실하지 않으면 둘 다 둔다: 한 파일이 두 번 나오는 것보다 다른 파일이 없어지는 것이 나쁘다."""
        alike: dict[str, list[str]] = {}
        for path in known:
            alike.setdefault(pathkey.key(path), []).append(path)
        by_key: dict[str, list[crawler.Found]] = {}
        for f in found:
            by_key.setdefault(pathkey.key(f.path), []).append(f)
        files, olds = [], {}
        for key, several in by_key.items():
            rows = alike.get(key, [])
            if len(several) > 1:            # 한 파일이 두 표기로 알려졌거나, 대소문자를 구별하는 폴더의 다른 파일들이다
                several.sort(key=lambda f: f.path not in rows)
                once = {group[0] for group in spelling.groups([f.path for f in several], disk)}
                several = [f for at, f in enumerate(several) if f.path in once and f.path not in [other.path for other in several[:at]]]
            files += several
            if len(several) == 1 and rows == [several[0].path]:       # 거의 모든 파일
                olds[rows[0]] = (*known.pop(rows[0])[:4], rows[0])
                continue
            own = {f.path for f in several}
            for f in several:
                mine = [path for path in rows if path in known and (path == f.path or path not in own and disk.apart(path, f.path) is False)]
                if not mine:
                    continue
                if len(mine) > 1:
                    file_id = self.store.join([known[path][0] for path in mine], f.path)
                    row = self.store.db.execute("SELECT id, size, mtime, inode, path FROM files WHERE id = ?", (file_id,)).fetchone()
                else:
                    row = (*known[mine[0]][:4], mine[0])
                for path in mine:
                    del known[path]
                olds[f.path] = row
            for path in rows:               # 같은 파일인지 지금은 알 수 없는 행: 지워진 것으로 보지 않는다
                if path in known and any(disk.apart(path, f.path) is None for f in several):
                    del known[path]
        return files, olds
    def _may_forget(self, path: str) -> bool:
        """이번에 찾지 못한 파일을 색인에서 지워도 되는가. 뺀 것을 아직 되돌릴 수 있거나 걷는 사이에 범위가 달라졌으면, 찾지 못한 것이 사용자가 잠깐
        뺐기 때문일 수 있다. 그때는 디스크에서 정말 없어진 것만 지우고, 뺀 것은 범위를 확정한 뒤에 지운다(services.IndexService.narrow)."""
        turn = self._settled()
        return turn is not None and turn == self._turn or not os.path.lexists(scope.long_path(os.path.abspath(path)))

    def _check_photo_dates(self, seen: set[str], checkpoint: Callable[[], None] | None) -> bool:
        """전에는 촬영한 때를 모르면 고친 때를 "taken"에 적었다. 둘을 색인만으로는 가릴 수 없어, 그런 사진은 파일의 머리만 다시 읽고 촬영한 때를
        "shot"에 옮겨 적는다. 그림은 다시 분석하지 않는다(엔진을 부르지 않는다). 지금 읽지 못하는 사진은 그대로 두고 다음 색인 때 본다.
        중지해서 남겼으면 True."""
        old = [row for row in self.store.db.execute(
            """SELECT id, path FROM files WHERE kind IN ('image', 'screenshot') AND state = 'done' AND info LIKE '%"taken"%'""")
            if pathkey.key(row[1]) in seen]
        for at in range(0, len(old), 50):
            if checkpoint:
                checkpoint()
            found = []
            for file_id, path in old[at:at + 50]:
                if self._should_stop():
                    break
                try:
                    with self._find(file_id, path).open() as file:
                        found.append((file_id, extractors.shot_at(file)))
                except Exception as error:  # noqa: BLE001 - 날짜 하나 때문에 색인이 끝나지 못하면 안 된다
                    log.info("photo date not checked: %s", type(error).__name__)
            for file_id, shot in found:
                info = {key: value for key, value in self.store.info(file_id).items() if key != "taken"} | ({"shot": shot} if shot else {})
                self.store.db.execute("UPDATE files SET info = ? WHERE id = ?", (json.dumps(info, ensure_ascii=False), file_id))
            self.store.commit()
            if self._should_stop():
                return True
        return False

    def _mistimed(self, seen: set[str], checkpoint: Callable[[], None] | None, more: Callable[[list[tuple]], None]) -> tuple[list[tuple], bool]:
        """장면의 시각이 어긋나게 적혔을 수 있는 영상과, 중지해서 다 살피지 못했는가. 전에는 그림을 세어 시각을 정해, 중간에 크기나 색 정보가 바뀐 영상은 그 뒤의
        시각이 한두 칸(3~6초, 긴 영상은 더) 늦었다. 색인만 보고는 가려낼 수 없어 영상마다 한 번 키프레임을 살피고(media.changes_midway), 그런 것만 다시
        읽는다. 찾을 때마다 `more`로 알린다. 읽은 내용은 새로 다 읽을 때까지 그대로 쓴다. 나머지는 살폈다고만 적는다("timed"). 장면이 하나뿐인 영상도
        살핀다: 드문 그림과 늦게 시작하는 그림에서는 그 하나도 틀렸다. 도구가 끝까지 살피지 못했으면 다음 색인 때 다시 살피되 REREADS번까지다("checks")."""
        old = [row for row in self.store.db.execute(
            """SELECT id, path, kind, size, mtime FROM files WHERE kind = 'video' AND state = 'done' AND info NOT LIKE '%"timed"%'
               AND EXISTS (SELECT 1 FROM segments WHERE file = files.id AND kind = 'frame')""") if pathkey.key(row[1]) in seen]
        if not old or self._should_stop():
            return [], bool(old)
        if not media.usable():
            return [], False
        again = set()
        try:
            for number, row in enumerate(old, 1):
                wrong = None
                while wrong is None:
                    if checkpoint:
                        checkpoint()
                    self._looking(number, len(old))
                    if self._should_stop():
                        raise extractors.Stopped
                    wrong = self._looks_wrong(row, checkpoint is not None)
                if wrong:
                    again.add(row[0])
                    more([row])
        except extractors.Stopped:
            return [], True
        finally:
            self._looking(0, 0)
        return [row for _, row in self.waiting(seen) if row[0] in again], False

    def _looks_wrong(self, file: tuple, can_hold: bool) -> bool | None:
        """영상 하나를 살펴 색인에 적는다. 다시 읽을 것이면 True. 일시정지를 눌러 그만두었으면 None."""
        file_id, path, *_ = file
        chosen, info = self._scope(), self.store.info(file_id)
        if chosen and not chosen.allows(path):         # 살피는 사이 뺐다
            return False
        try:
            wrong = media.changes_midway(self._find(file_id, path), lambda: self._should_stop() or can_hold and self._hold())
        except extractors.Stopped:
            if self._should_stop() or not can_hold:
                raise
            return None
        except OSError as error:                       # 지금 열 수 없다: 다음 색인 때 다시 본다
            log.info("scene times not checked: %s", type(error).__name__)
            return False
        except extractors.ExtractError as error:       # 안 바뀌는 것으로 치지 않는다
            tries = int(info.get("checks", 0)) + 1
            log.warning("could not check the scene times of a video (%d): %s", tries, type(error).__name__)
            info, wrong = {**info, "checks": tries, **({"timed": "0"} if tries >= REREADS else {})}, False       # 0: 끝내 살피지 못했다
        else:
            info = {**{name: value for name, value in info.items() if name != "checks"}, "timed": "1"}
        self.store.db.execute("UPDATE files SET info = ?, state = ? WHERE id = ?",
                              (json.dumps(info, ensure_ascii=False), "pending" if wrong else "done", file_id))
        self.store.commit()
        return wrong

    def finish_long_files(self, scope: set[str] | None = None,
                          progress: Callable[[int, int, str, str], None] | None = None,
                          should_stop: Callable[[], bool] | None = None,
                          checkpoint: Callable[[], None] | None = None) -> dict[str, str]:
        """긴 PDF·문서의 나머지를 한 단계씩 읽는다 (원본 Indexer.finishLongFiles). 모든 파일의 첫 단계가 끝난 뒤에
        돌아서, 책 한 권의 뒷부분보다 다른 파일들의 앞부분이 먼저 검색된다. 단계마다 커밋하므로 중간에 멈춰도
        다음에 그 자리부터 이어진다. `scope`: pathkey.key로 바꾼 경로들, 이 밖의 파일은 건드리지 않는다."""
        results: dict[str, str] = {}
        self._read_files(self._long(scope), results, progress, should_stop, checkpoint, to_end=True)
        return results

    def waiting(self, seen: set[str] | None) -> list[tuple[retries.Place, tuple]]:
        """끝까지 읽지 못한 파일 가운데 이번에 읽을 것: (차례, (id, 경로, 종류, 크기, mtime))."""
        return [(place, row) for place, row in retries.waiting(self.store, self.job.asked)
                if not place.until and (seen is None or pathkey.key(row[1]) in seen)]

    def _long(self, seen: set[str] | None) -> list[tuple]:
        return sorted((row for place, row in self.waiting(seen) if place.turn == retries.LONG), key=lambda row: (row[2] != "pdf", row[1]))

    def left(self) -> list[retries.Left]:
        """지금 고른 범위에서 다 읽지 못하고 남은 파일. 이번에 살핀 폴더가 아니어도 센다."""
        chosen = self._scope()
        return retries.left(self.store, chosen.allows if chosen else lambda path: True)

    def _read_files(self, files: list[tuple], results: dict[str, str], progress: Callable[[int, int, str, str], None] | None,
                    should_stop: Callable[[], bool] | None, checkpoint: Callable[[], None] | None, to_end: bool = False) -> bool:
        """파일을 차례로 읽는다. 중지해서 남겼으면 True. `to_end`: 긴 파일을 끝까지. 다음 사진들은 미리 읽어 둔다(ahead.py)."""
        self._ahead = ahead.Ahead(self._picture, self._still,
                                  should_stop or (lambda: False), self._cancelled, self._note, self.store.path)
        try:
            for done, file in enumerate(files, 1):
                self._ahead.plan(file[0], files[done:done + ahead.AHEAD])
                if self.read_file(file, done, len(files), results, progress, should_stop, checkpoint, to_end):
                    return True
            return False
        finally:
            self._ahead.close()
            self._ahead = None

    def read_file(self, file: tuple, done: int, total: int, results: dict[str, str],
                  progress: Callable[[int, int, str, str], None] | None, should_stop: Callable[[], bool] | None,
                  checkpoint: Callable[[], None] | None, to_end: bool = False, last: bool = False) -> bool:
        """파일 하나를 읽는다. 중지해서 남겼으면 True. `last`: 맨 끝 차례다."""
        file_id, path, kind, *_ = file
        while True:
            if checkpoint:
                checkpoint()  # 이전 파일 커밋 뒤, 다음 트랜잭션을 열기 전에 기다린다
            if should_stop and should_stop():
                return True
            try:
                result = self._index(file_id, path, kind, last)
                if result is None:
                    return False       # 색인하는 사이 사용자가 제외했거나 뺐다: 읽지 않고 그대로 남긴다
                self.store.commit()
            except extractors.Stopped:
                return True            # 읽다 만 파일은 되돌렸다: 적혀 있던 그대로 남아 다음에 읽는다
            finally:
                self._doubt()
            results[path] = result
            if progress:
                progress(done, total, path, result)
            if not to_end or not result.startswith("partial"):
                return False

    def _doubt(self) -> None:
        """엔진이 다른 입력에도 똑같은 벡터를 냈다: 그 벡터로 이미 적은 파일도 맨 끝에 다시 읽는다."""
        if self._doubted:
            self.store.db.rollback()       # 다 읽은 파일은 이미 커밋했다
        for vector in self._doubted:
            for file_id in self.store.files_with(vector):
                self.store.forget_vector(file_id, vector)
                retries.mark(self.store, file_id)
        self._doubted.clear()

    def _has_content(self, file_id: int) -> bool:
        return self.store.db.execute("SELECT 1 FROM segments WHERE file = ? AND kind != 'name' LIMIT 1",
                                     (file_id,)).fetchone() is not None

    @staticmethod
    def _step(kind: str) -> int:
        return PDF_STEP if kind == "pdf" else DOC_STEP

    def _scope(self) -> "Chosen | None":
        return self._chosen() if self._chosen else self._given

    def _find(self, file_id: int, path: str) -> Original:
        """지금 그 자리에 있는 파일(original.py). 색인의 기록과 달라졌으면 읽지 않는다: 아직 저장하는 중일 수 있고, 계속 쓰이는 긴 파일을 이 색인에서
        처음부터 되풀이하게 된다. 다음 색인이 새 파일로 읽는다."""
        now = original.look(path)
        if (now.size, now.mtime, now.inode) != self.store.db.execute("SELECT size, mtime, inode FROM files WHERE id = ?", (file_id,)).fetchone():
            raise original.Changed("읽는 사이 파일이 바뀌었습니다")
        return now

    def _next_step(self, file_id: int, kind: str) -> tuple[int, int] | None:
        """긴 파일에서 이번에 읽을 (시작, 끝). 처음부터 읽을 것이면 None. 뒷부분에서 끊겨 끝낸 파일은 그 자리부터 잇는다."""
        state, detail = self.store.db.execute("SELECT state, detail FROM files WHERE id = ?", (file_id,)).fetchone()
        info, cut = self.store.info(file_id), re.match(r"read to (\d+), not after: ", detail or "")
        count, most = ("pages", extractors.MAX_PAGES) if kind == "pdf" else ("chunks", extractors.MAX_CHUNKS)
        try:
            if state == "partial":
                start, end = int(info["read_to"]), int(info["read_end"])
            elif state == "done" and cut:
                start, end = int(cut[1]), min(int(info[count]), most)
            else:
                return None
        except (KeyError, TypeError, ValueError):
            return None                # 어디까지 읽었는지 모른다
        return (start, min(start + self._step(kind), end)) if 0 < start < end else None

    def _index(self, file_id: int, path: str, kind: str, last: bool = False) -> str | None:
        """한 파일(긴 파일은 한 단계)을 한 번 읽는다. 지금 고른 범위 밖이면 읽지 않고 None. 사용자 파일은 여기서 찾은 Original로만 연다:
        읽는 함수마다 열 때와 다 읽었을 때, 그리고 색인에 적기 직전에 확인하고, 그 사이 바뀌었으면 이번에 넣은 것을 되돌린다."""
        chosen = self._scope()
        if chosen and not chosen.allows(path):
            return None
        try:
            source = self._find(file_id, path)
        except OSError as error:
            return f"retry later: {error}"
        step = self._next_step(file_id, kind)
        self._used.clear()
        self._note.begin(self.store.path, path, source.size, source.mtime, source.inode)
        try:
            result = self._read(file_id, source, kind, step)
            if self.store.db.execute("SELECT 1 FROM files WHERE id = ? AND state = 'done' AND detail IS NULL", (file_id,)).fetchone():
                self.job.finished(self._used)
            return result
        except (requests.RequestException, InputRejected) as error:
            if error is self._start_error or self._launch is None and not isinstance(error, (InputRejected, requests.HTTPError)):
                raise
            trouble = error
        finally:
            self._note.end()
        return self._engine_trouble(file_id, path, step, trouble, last)

    def _engine_trouble(self, file_id: int, path: str, step: tuple[int, int] | None, error: Exception, last: bool) -> str:
        """읽다가 엔진이 끊겼거나, 답이 없었거나, 오류를 돌려줬다. 무엇이었든 같은 규칙으로 다룬다(retries.py). 이 파일을 여기서 다시 읽지 않는다.
        사용자의 다른 파일은 열지도 보내지도 않는다: 엔진이 멀쩡한지는 앱의 시험 자료로 본다."""
        part, why = self._part, retries.reason(error)
        log.warning("the engine failed on a %s input", part, exc_info=error)
        state = self.store.db.execute("SELECT state FROM files WHERE id = ?", (file_id,)).fetchone()[0]
        retries.mark(self.store, file_id, tries=int(last))
        blamed = state in ("done", "failed")       # 전에 이미 파일 탓으로 적었다
        self.job.cut(part, path, blamed)
        if self._should_stop():
            raise extractors.Stopped
        if blamed:                                 # 엔진을 다시 확인하려고 띄우지 않는다
            if not self._alive(error):
                self._drop_engine()
            return self._give_up(file_id, step, why, again=True)
        if not last and self.job.doubtful():
            self._drop_engine()
            raise EngineUnstable(f"the engine stopped on {ENGINE_DOUBT} files in a row; none of them was marked as failed")
        self._renew_engine(part, error)
        if last:
            results = next(report.results for indexer, _, report in reversed(self.job.parts) if indexer is self)

            def blame() -> None:
                results[path] = self._give_up(file_id, step, why, again=True)
                self.store.commit()

            self.job.cases.append(retries.Case(part, blame))
        return f"put off: {why}"

    @staticmethod
    def _alive(error: Exception) -> bool:
        """오류를 돌려준 서버는 살아 있다."""
        return isinstance(error, (InputRejected, requests.HTTPError))

    def _renew_engine(self, part: str, error: Exception) -> None:
        """엔진을 다시 쓸 수 있게 한다. 이번 작업에서 더 띄울 수 없거나, 새로 띄운 엔진이 시험 자료도 처리하지 못하면 그 오류를 낸다."""
        if self._alive(error):                       # 먼저 그대로 확인한다
            try:
                return self._check_engine(part)
            except (requests.RequestException, EngineUnstable):
                if self._launch is None:
                    raise
        self._drop_engine()
        self._check_engine(part)

    def _drop_engine(self) -> None:
        if self._launch is None:
            return
        if self._release:
            self._release()
        elif hasattr(self._embedder, "close"):
            self._embedder.close()
        self._embedder = None

    def _check_engine(self, part: str) -> None:
        with working_folder("check", self.store.path.parent) as folder:
            try:
                self._send(lambda engine: control(engine, part, folder))
            except InputRejected as error:
                raise EngineUnstable(f"engine refuses an ordinary {part} input: {error}") from error

    def _ask(self, part: str, send: Callable[[Embedder], object]):
        """지금 파일의 내용을 엔진에 보낸다."""
        self._part = part
        self._used.add(part)
        return self._send(send)

    def _send(self, send: Callable[[Embedder], object]):
        """엔진에 무엇이든 보내는 길은 여기뿐이다. 앱을 끄는 중이면 엔진이 이미 닫혔으므로 띄우지도 보내지도 않는다."""
        if self._cancelled():
            raise extractors.Stopped
        engine = self.embedder
        if self._cancelled():              # 띄우는 사이에 끄기 시작했다
            raise extractors.Stopped
        try:
            return send(engine)
        except (requests.RequestException, InputRejected):
            if self._cancelled():          # 기다리는 사이 앱을 끄며 엔진을 닫았다
                raise extractors.Stopped from None
            raise
        finally:
            self._doubted.update(doubts(engine))

    def _tools_came(self, seen: set[str]) -> list[tuple]:
        """FFmpeg가 없어 읽지 못한 영상과 녹음은 FFmpeg가 생기면 처음 보는 파일처럼 읽는다. 이번에 찾은 것만이고, 이미 분석한 파일은 그대로다.
        색인을 시작할 때 보고, 나머지를 읽은 뒤에 또 본다: 그 사이에 받았으면 차례가 지나간 것을 지금 읽는다. 받기가 그보다 뒤에 끝나면 이
        파일들은 이미 색인에 적혀 있어 App._part_ready가 찾는다. 그래서 언제 끝나든 빠지지 않는다. 다시 읽을 파일을 준다."""
        again = {file_id for file_id, path in unread_without_tool(self.store.db) if pathkey.key(path) in seen}
        if not again or not media.usable():
            return []
        self.store.db.executemany("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", [(file_id,) for file_id in again])
        self.store.commit()
        return [row for _, row in self.waiting(seen) if row[0] in again]

    def _ocr_came(self, seen: set[str]) -> None:
        """글자 인식기가 준비되지 않아 글자 없이 적은 스크린샷과 스캔한 PDF를, 준비된 뒤의 첫 색인에서 다시 읽는다. 읽다가 오류가 난 것은 다시 읽지
        않는다: 같은 그림은 또 같은 오류를 낸다."""
        again = [(file_id,) for file_id, path in self.store.db.execute(
            "SELECT id, path FROM files WHERE state = 'done' AND info LIKE ?", (f'%"ocr": "{OCR_NOT_READY}"%',)) if pathkey.key(path) in seen]
        if again and ocr.available():
            self.store.db.executemany("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", again)
            self.store.commit()

    def _once_more(self, seen: set[str]) -> None:
        """바뀌지 않은 파일을 다시 읽다가 안 되어 전의 내용을 둔 것을 다시 해 본다. 그때만의 일(도구, 디스크)일 수 있다. REREADS번까지다.
        그 사이 엔진이나 앱이 끊긴 파일은 세던 것을 잊고 그 규칙만 따른다(retries.mark)."""
        again = [(file_id,) for file_id, path in self.store.db.execute(
            "SELECT id, path FROM files WHERE state = 'done' AND detail LIKE ? || '%' AND json_extract(info, '$.rereads') < ?", (KEPT, REREADS))
            if pathkey.key(path) in seen]
        if again:
            self.store.db.executemany("UPDATE files SET state = 'pending', detail = NULL WHERE id = ?", again)
            self.store.commit()

    def _take_note(self, report: SyncReport) -> None:
        """앞 실행이 파일을 읽다가 통째로 죽었으면 그 파일을 맨 끝에 한 번 더 읽고, 또 죽으면 실패로 적는다(retries.py). 그 뒤 파일이
        바뀌었거나 그 자리에 다른 파일이 왔거나 다 읽은 파일이면 세지 않는다. 그때 미리 풀던 사진들도 같다: 맨 끝에서는 하나씩 읽으므로 앱을
        죽이는 것만 또 죽는다."""
        note = reading.take(self.store.path)
        for one in [note, *note.get("ahead", ())] if note else ():
            # 그 뒤로 이름의 대소문자만 바뀌었어도 그 파일이다. 대소문자를 구별하는 폴더에 나란히 있는 다른 파일은 inode가 가린다.
            # 이전 버전의 쪽지에는 inode가 없다
            path, row = next(((path, row) for path, row in self.store.files_at(one["path"]).items()
                              if row[1:] == (one["size"], one["mtime"], one.get("inode", row[3]))), (None, None))
            if not row or retries.now_at(self.store, row[0]) is None:
                continue
            file_id = row[0]
            kind, = self.store.db.execute("SELECT kind FROM files WHERE id = ?", (file_id,)).fetchone()
            crashes = retries.mark(self.store, file_id, crashes=1)
            log.warning("the app ended while reading a file (%d)", crashes)
            if crashes >= retries.CRASHES:
                report.results[path] = self._give_up(file_id, self._next_step(file_id, kind), retries.APP_CLOSED, again=True)
                self.store.commit()

    def _read(self, file_id: int, source: Original, kind: str, step: tuple[int, int] | None) -> str:
        """실제로 읽는다. 실패하면 이번에 넣은 구간을 되돌린다(검색에 반쪽짜리 파일이 남지 않게). 엔진이 답하는 동안 파일이 바뀌었거나 없어졌으면
        읽은 것도 실패도 적지 않는다: 지금 그 자리에 있는 것의 내용이 아니다. 다음 색인이 다시 읽는다.

        읽기 전에 내용이 있었으면 파일은 그대로인데 앱이 스스로 다시 읽는 것이다(바뀐 파일의 내용은 store.upsert_file이 먼저 지운다). 그때 새로 읽은 것이
        전보다 적은 데까지만 닿으면 전의 것을 둔다(Less)."""
        try:
            before = self._held(file_id)
            result = self._content(file_id, source, kind, step)
            if before:
                self._no_less(file_id, before)
            source.check()
            return result
        except Exception as error:  # noqa: BLE001
            self.store.db.rollback()
            if isinstance(error, extractors.Stopped):
                raise
            if error is self._start_error or isinstance(error, (requests.RequestException, InputRejected, sqlite3.Error)):
                # 엔진과 색인 DB의 문제는 여기서 파일 탓으로 적지 않는다: 되돌리고 _index에 맡긴다. 파일은 pending(긴 파일은 partial)으로
                # 남아 있다. (RequestException은 OSError의 하위 클래스라 아래 OSError보다 먼저 가려야 한다)
                raise
            if isinstance(error, extractors.ExtractError) and str(error).endswith(parts.BUSY_TOOL):
                return f"retry later: {error}"     # 파일 탓이 아니고 곧 풀린다: 잠긴 파일처럼 다시 읽는다
            if not isinstance(error, OSError):
                try:
                    source.check()
                except OSError as changed:
                    error = changed
            if isinstance(error, extractors.ExtractError):
                left_out = isinstance(error, extractors.LeftOut) or str(error).startswith("small image")
                return self._give_up(file_id, step, str(error), "skipped" if left_out else "failed")
            if isinstance(error, OSError):
                # 사라졌거나 바뀌었거나 잠긴 파일: pending(partial)으로 두어 다음 sync에서 다시 시도한다
                return f"retry later: {error}"
            # 예상하지 못한 예외(깨진 파일이 라이브러리 안에서 낸 ValueError 등): 이 파일만 실패로 두고 다음 파일로 간다.
            # 멈추면 다음 색인도 같은 파일에서 멈춰 나머지를 영영 읽지 못한다.
            log.error("unexpected error while indexing a %s file", kind, exc_info=error)
            return self._give_up(file_id, step, f"unexpected {type(error).__name__}: {error}")

    def _held(self, file_id: int) -> dict[str, float]:
        """지금 적혀 있는 내용: 종류 → 마지막 것이 있는 자리("frame"은 시작, 나머지는 끝). "letters"는 단어로 찾는 글자의 수."""
        held = {kind: (start if kind == "frame" else end) or 0.0 for kind, start, end in self.store.db.execute(
            "SELECT kind, MAX(loc), MAX(COALESCE(loc_end, loc)) FROM segments WHERE file = ? AND kind != 'name' GROUP BY kind", (file_id,))}
        if held.keys() & {"ocr", "page_image"}:
            letters, = self.store.db.execute("""SELECT SUM(LENGTH(body)) FROM fts WHERE rowid IN
                                                (SELECT id FROM segments WHERE file = ? AND kind != 'name')""", (file_id,)).fetchone()
            held["letters"] = letters or 0
        return held

    def _no_less(self, file_id: int, before: dict[str, float]) -> None:
        """새로 읽은 것이 전에 읽은 것(`before`)에서 빠뜨린 것이 있으면 Less. 수는 견주지 않는다: 시각을 바로잡으면 장면이 조금 늘거나 준다. 그림이나 소리가
        일찍 그쳤는지는 어디까지 풀었는지 아는 media.keyframes와 media.sound가 본다."""
        now, missed = self._held(file_id), self.store.info(file_id).get("ocr")
        if missed and now.get("letters", 0) < before.get("letters", 0):           # 글자 인식이 되지 않았다
            raise Less(OCR_LATER if missed == OCR_NOT_READY else "fewer letters than before")
        if "frame" in before and "frame" not in now:
            raise Less("no pictures, unlike before")
        if "audio" in before and now.get("audio", -math.inf) + 2 * media.AUDIO_WINDOW < before["audio"]:
            raise Less("less sound than before")
        if not now:
            raise Less("nothing in it, unlike before")

    def _content(self, file_id: int, source: Original, kind: str, step: tuple[int, int] | None) -> str:
        """종류에 맞게 읽어 이번 트랜잭션에 넣는다. 커밋은 하지 않는다."""
        before = self._held(file_id)
        if kind not in ("pdf", "doc"):
            # 버전이 바뀌어 다시 읽는 파일은 이전 구간을 아직 갖고 있다(check_versions가 남겨 둠). 같은 트랜잭션에서
            # 지우고 새로 넣으므로, 실패하면 rollback으로 이전 구간이 그대로 돌아온다. 나눠 읽는 PDF와 문서는 단계마다
            # 읽은 자리만 바꾼다(_replace): 뒷부분을 다시 읽기 전에도 전에 찾던 것이 나온다.
            self.store.clear_content(file_id)
        if kind in ("image", "screenshot"):
            return self._image(file_id, source, kind)
        if kind == "pdf":
            return self._pdf(file_id, source, step)
        if kind == "doc":
            return self._doc(file_id, source, step)
        if kind == "audio":
            return self._audio(file_id, source, before)
        if kind == "video":
            return self._video(file_id, source, before)
        if kind == "code":
            return self._code(file_id, source)
        self.store.finish(file_id, "skipped", f"{kind}: not handled")
        return "skipped"

    def _give_up(self, file_id: int, step: tuple[int, int] | None, reason: str, state: str = "failed", again: bool = False) -> str:
        """이번 읽기를 끝낸다. 이번에 넣은 구간은 이미 되돌린 뒤다. `again`: 끊긴 표시를 남겨 나중에 다시 읽는다(retries.py).
        아니면 파일 자체의 문제다: 바뀔 때까지 다시 읽지 않는다 (원본과 같음)."""
        reason, info = _plain(reason), self.store.info(file_id)
        info = {k: v for k, v in (info if again else retries.without_marks(info)).items() if k not in ("read_to", "read_end")}
        if step is not None:
            # 긴 파일의 뒷부분이 깨졌다: 앞에서 읽은 부분은 검색되게 두고 끝낸다 (원본 stopReading)
            self.store.finish(file_id, "done", f"read to {step[0]}, not after: {reason}", info)
            return f"done: stopped at {step[0]}: {reason}"
        if self._has_content(file_id):
            # 버전 때문에 다시 읽던 파일(파일 자체는 그대로): 되돌린 이전 구간이 여전히 이 파일의 내용이다. 지우지 않는다.
            if reason == OCR_LATER:                                      # 글자 인식기가 준비되면 다시 읽는다 (_ocr_came)
                info["ocr"] = OCR_NOT_READY
            elif not again and not reason.endswith(parts.NEEDED):        # 그때만의 일일 수 있다 (_once_more)
                info["rereads"] = min(REREADS, int(info.get("rereads", 0)) + 1)
            self.store.finish(file_id, "done", f"{KEPT}, re-reading failed: {reason}", info)
            return f"done: kept previous index ({reason})"
        self.store.finish(file_id, state, reason, info)
        return f"{state}: {reason}"

    def _replace(self, file_id: int, start: int, read_to: int, end: int) -> None:
        """이번 단계에서 읽은 `start`+1..`read_to`의 이전 구간을 지운다. 끝까지 읽었으면 그 뒤에 남은 것도."""
        self.store.clear_content(file_id, start + 1 if start else 0, read_to if read_to < end else None)

    def _picture(self, source: Original, kind: str, stopped: Callable[[], bool]) -> ahead.Picture:
        """사진 하나를 열어 줄인다. 제 차례에도, 미리 읽는 스레드에서도 부른다: 색인과 엔진은 쓰지 않는다."""
        return ahead.read(source, _budget(kind), kind == "screenshot", self._room, stopped)

    def _image(self, file_id: int, source: Original, kind: str) -> str:
        picture = self._ahead.take(file_id, source) if self._ahead else None
        picture = picture or self._picture(source, kind, self._cancelled)
        info, vector = picture.info, self._ask("image", lambda e: e.embed_image(picture.small, _budget(kind)))
        self.store.add_segment(file_id, "image", "image", vector=vector)
        details = {"width": str(info.width), "height": str(info.height)}
        if info.taken:
            details["shot"] = info.taken
        if kind == "screenshot":
            # 화면 속 글자는 키워드 검색용(에러 코드, 이름을 그대로 찾게). 뜻은 그림 벡터만 (원본과 같음)
            text, missed = _letters_of(picture.screen)
            if text:
                self.store.add_segment(file_id, "ocr", "text", excerpt=search_text.excerpt(text), text=text)
            details |= {"ocr": missed} if missed else {"ocr_chars": str(len(text))}
            self.store.finish(file_id, "done", info=details)
            return f"done: ocr {missed}" if missed else f"done: ocr {len(text)} chars"
        self.store.finish(file_id, "done", info=details)
        return "done"

    def _pdf(self, file_id: int, source: Original, step: tuple[int, int] | None) -> str:
        """BIG_PDF_PAGES쪽 이하 PDF는 한 번에, 더 긴 PDF는 처음 PDF_STEP쪽을 읽고 partial로 남긴다."""
        with working_folder("pdf", self.store.path.parent) as render_to:
            start, stop = step or (0, PDF_STEP)
            with source.open() as file:
                pages, total, title = extractors.pdf_pages(file, render_to, start, stop, cancelled=self._cancelled)
                if step is None and PDF_STEP < total <= BIG_PDF_PAGES:   # 짧은 PDF: 나머지도 지금
                    pages += extractors.pdf_pages(file, render_to, PDF_STEP, total, cancelled=self._cancelled)[0]
            if not pages and step is None:
                self.store.clear_content(file_id)
                self.store.finish(file_id, "skipped", "no pages")
                return "skipped: no pages"
            end = min(total, extractors.MAX_PAGES)
            read_to = pages[-1].number if pages else end
            title = title or Path(source.path).stem
            text_pages = [p for p in pages if p.image_path is None]
            worded = [p for p in text_pages if search_text.has_words(p.text)]
            short = [p for p in pages if p.own]
            texts = [(p.number, p.text[: extractors.PAGE_TEXT_LIMIT]) for p in worded] + [(p.number, p.own) for p in short]
            vectors = self._embed_texts([prompts.document(text, title) for _, text in texts])
            by_page = {number: v for (number, _), v in zip(texts, vectors)}
            self._replace(file_id, start, read_to, end)
            for page in text_pages:
                self.store.add_segment(file_id, "page", "text", loc=page.number, excerpt=search_text.excerpt(page.text),
                                       text=page.text, vector=by_page.get(page.number))
            image_pages = [p for p in pages if p.image_path is not None]
            read_by_ocr, missed = 0, set()
            for page in image_pages:
                vector = self._ask("image", lambda e: e.embed_image(page.image_path, PAGE_BUDGET))
                # 스캔이나 그림이 대부분인 페이지: 글자는 OCR로 읽어 키워드 검색에만 (원본 macOS와 같음). 글자가 조금 있어도
                # 쪽 번호나 머리글뿐이거나 그림이 쪽의 절반을 넘으면 읽는다
                words = page.text
                if not page.own or page.pictured:
                    seen, why = _letters_of(page.image_path)
                    missed.add(why)
                    read_by_ocr += bool(seen)
                    words = "\n".join(text for text in ((words, seen) if page.own else (seen, words)) if text)      # 발췌는 앞에서 딴다
                excerpt = search_text.excerpt(words) if words else None
                if page.own:                  # 글로도 찾는 쪽. 단어는 글 구간에만 둔다(같은 쪽이 두 번 세어지지 않게)
                    self.store.add_segment(file_id, "page", "text", loc=page.number, excerpt=excerpt, text=words,
                                           vector=by_page[page.number])
                    words = None
                self.store.add_segment(file_id, "page_image", "image", loc=page.number, excerpt=excerpt, text=words,
                                       vector=vector)
            info = self.store.info(file_id) if step else {}
            info["pages"] = str(total)
            info["scanned_pages"] = str(int(info.get("scanned_pages", 0)) + len(image_pages))
            for why in (OCR_FAILED, OCR_NOT_READY):          # 둘 다이면 다시 읽을 까닭을 남긴다
                if why in missed and info.get("ocr") != OCR_NOT_READY:
                    info["ocr"] = why
            return self._finish_step(file_id, info, read_to, end, f"pages {start + 1}-{read_to} of {total}",
                                     f"{len(pages)} pages, {len(image_pages)} as images"
                                     + (f" ({len(short)} also as text)" if short else "")
                                     + (f", {read_by_ocr} read by OCR" if read_by_ocr else ""))

    def _doc(self, file_id: int, source: Original, step: tuple[int, int] | None) -> str:
        """문서는 처음 DOC_STEP 청크를 읽고, 더 길면 partial로 남긴다. 청크는 매번 같은 규칙으로 자르므로
        다음 단계는 멈춘 자리에서 이어진다."""
        note = None
        with source.open() as file:
            if rules.extension(source.path) in rules.HANGUL_EXTENSIONS:
                text, note = hangul.read(file, self._should_stop)
            elif rules.extension(source.path) == "docx":
                text, note = extractors.docx_text(file, self._should_stop)
            else:
                text = extractors.read_text(file)
        pieces = extractors.chunks(text)
        if not pieces and step is None:
            self.store.clear_content(file_id)
            self.store.finish(file_id, "skipped", "no text")
            return "skipped: no text"
        end = min(len(pieces), extractors.MAX_CHUNKS)
        start, stop = step or (0, DOC_STEP)
        stop = min(stop, end)
        title = Path(source.path).stem
        worded = [i for i in range(start, stop) if search_text.has_words(pieces[i])]
        vectors = self._embed_texts([prompts.document(pieces[i], title) for i in worded])
        by_index = dict(zip(worded, vectors))
        self._replace(file_id, start, stop, end)
        for i in range(start, stop):
            self.store.add_segment(file_id, "chunk", "text", loc=i + 1, excerpt=search_text.excerpt(pieces[i]),
                                   text=pieces[i], vector=by_index.get(i))
        info = {"chunks": str(end), "chars": str(len(text))}
        if note:
            info["note"] = note          # 일부만 읽었다: 미리보기가 그 까닭을 보인다
        keyword_only = (stop - start) - len(worded)
        summary = f"{stop - start} chunks" + (f", {keyword_only} keywords only" if keyword_only else "")
        return self._finish_step(file_id, info, stop, end, f"chunks {start + 1}-{stop} of {end}", summary)

    def _audio(self, file_id: int, source: Original, before: dict[str, float]) -> str:
        """30초 창마다 벡터 하나. 검색 결과는 그 창의 시작 초를 가리킨다. `before`: 전에 읽은 내용(_held). 처음 읽는 것이면 비어 있다."""
        with working_folder("audio", self.store.path.parent) as folder:
            duration, has_audio, _ = media.probe(source, self._should_stop)
            count, end = self._sound(file_id, source, folder, duration, before) if has_audio else (0, 0.0)
            if not count:
                self.store.finish(file_id, "skipped", "silent")
                return "skipped: silent"
            duration = duration or end
            self.store.finish(file_id, "done", info={"duration": f"{duration:.1f}"})
            return f"done: {count} windows, {int(duration)} s"

    def _video(self, file_id: int, source: Original, before: dict[str, float]) -> str:
        """장면마다 프레임 하나(70토큰)와 소리 30초 창들. 검색 결과는 그 장면·구간의 시작 초를 가리킨다. `before`: 전에 읽은 내용(_held)."""
        with working_folder("video", self.store.path.parent) as folder:
            frames, duration, has_audio = media.keyframes(source, folder, should_stop=self._should_stop,
                                                          before=before.get("frame", 0.0) if before else None)
            for frame in frames:
                self.store.add_segment(file_id, "frame", "image", loc=frame.start, loc_end=frame.end,
                                       vector=self._ask("image", lambda e: e.embed_image(frame.path, FRAME_BUDGET)))
            sound = self._sound(file_id, source, folder, duration, before)[0] if has_audio else 0
            if not frames and not sound:
                self.store.finish(file_id, "skipped", "no frames or sound")
                return "skipped: no frames or sound"
            self.store.finish(file_id, "done", info={"duration": f"{duration:.1f}", "frames": str(len(frames)),
                                                     "sound_windows": str(sound), "timed": "1",        # timed: _mistimed
                                                     **{"canvas": frame.canvas for frame in frames if frame.canvas}})
            return f"done: {len(frames)} frames, {sound} sound windows, {int(duration)} s"

    def _sound(self, file_id: int, source: Original, folder: Path, duration: float, before: dict[str, float]) -> tuple[int, float]:
        """30초 창을 하나씩 만들어 벡터로 바꾸고 지운다. (창의 수, 마지막 창의 끝)"""
        count, end = 0, 0.0
        for piece in media.audio_windows(source, folder, duration, should_stop=self._should_stop, before=before.get("audio", 0.0) if before else None):
            self.store.add_segment(file_id, "audio", "audio", loc=piece.start, loc_end=piece.end,
                                   vector=self._ask("audio", lambda e: e.embed_audio(piece.path)))
            count, end = count + 1, piece.end
        return count, end

    def _code(self, file_id: int, source: Original) -> str:
        """코드 파일의 줄 묶음(노트북은 셀 묶음)마다 벡터 하나. 제목은 저장소 기준 경로 (원본 Indexer.code).
        loc·loc_end는 묶음의 첫·마지막 줄(셀)이라 결과가 그 줄에서 열린다."""
        with source.open() as file:
            found = code_files.read(file)
        if not found.pieces:
            self.store.finish(file_id, "skipped", "no code")
            return "skipped: no code"
        worded = [i for i, piece in enumerate(found.pieces) if search_text.has_words(piece.text)]
        vectors = self._embed_texts([prompts.document(found.pieces[i].text, found.title) for i in worded])
        by_index = dict(zip(worded, vectors))
        segment = "lines" if found.cells is None else "cells"
        for i, piece in enumerate(found.pieces):
            self.store.add_segment(file_id, segment, "text", loc=piece.first, loc_end=piece.last,
                                   excerpt=code_files.summary(piece.text), text=piece.text, vector=by_index.get(i))
        info = {"lines": str(found.lines)}
        if found.cells is not None:
            info["cells"] = str(found.cells)
        if found.repo:
            info["repo"] = found.repo
        self.store.finish(file_id, "done", info=info)
        keyword_only = len(found.pieces) - len(worded)
        return (f"done: {len(found.pieces)} stretches, "
                + (f"{found.cells} cells" if found.cells is not None else f"{found.lines} lines")
                + (f", {keyword_only} keywords only" if keyword_only else ""))

    def _finish_step(self, file_id: int, info: dict, read_to: int, end: int, span: str, summary: str) -> str:
        info = retries.without_marks(info)
        if read_to < end:
            info.update(read_to=str(read_to), read_end=str(end))
            self.store.finish(file_id, "partial", f"read to {read_to} of {end}", info)
            return f"partial: {span}"
        info.pop("read_to", None)
        info.pop("read_end", None)
        self.store.finish(file_id, "done", None, info)
        return f"done: {summary}"

    def _embed_texts(self, texts: list[str]) -> list:
        out = []
        for start in range(0, len(texts), TEXT_BATCH):
            batch = texts[start:start + TEXT_BATCH]
            vectors = self._ask("text", lambda e: e.embed_texts(batch))
            if len(vectors) != len(batch):
                raise BadAnswer("the engine sent the wrong number of vectors")      # 벡터 없는 글을 다 읽은 것으로 적지 않는다
            out.extend(vectors)
        return out


def read_last(job: retries.Job, progress: Callable[[int, int, str, str], None] | None = None, should_stop: Callable[[], bool] | None = None,
              checkpoint: Callable[[], None] | None = None, finish_long: bool = True) -> None:
    """작업의 맨 끝 차례. 읽다가 끊긴 파일을 작업이 맞춘 모든 폴더와 색인에서 모아 한 번에 읽는다(순서: Job.in_turn): 또 끊기더라도 나머지는 이미 읽었고,
    엔진을 띄울 수 있는 만큼만 읽어도 어느 폴더의 파일이든 차례가 온다. 여기서 멈추는 것은 오류가 아니다: 남은 파일과 다시 읽는 때를 결과에 적는다."""
    groups: dict[int, tuple[Indexer, set[str], SyncReport]] = {}
    for indexer, seen, report in job.parts:          # 한 색인을 여러 번 맞췄으면(폴더와 하나씩 고른 파일) 합친다
        groups[id(indexer)] = (indexer, seen | groups.get(id(indexer), (None, set()))[1], report)
    stopped = any(report.stopped for _, _, report in job.parts)
    files = [] if stopped else [(place, (file[1], key, file)) for key, (indexer, seen, _) in groups.items()
                                for place, file in indexer.waiting(seen) if place.turn == retries.LAST]

    def came() -> Iterator[tuple]:
        """맨 끝 차례에 읽던 영상과 녹음도 그 사이에 FFmpeg를 받았으면 빠뜨리지 않는다(_tools_came). 제 차례에 읽은 것은 여기서 다루지 않는다."""
        for key, (indexer, *_) in groups.items():
            turn = {pathkey.key(file[1]) for _, (_, of, file) in files if of == key}
            yield from (("", key, file) for file in indexer._tools_came(turn))

    for done, (_, key, file) in enumerate(chain(job.in_turn(files), came()), 1):
        indexer, _, report = groups[key]
        try:
            stopped = indexer.read_file(file, done, max(done, len(files)), report.results, progress, should_stop, checkpoint, finish_long, last=True)
        except retries.EnoughLaunches:
            job.gave_up = True
        job.gave_up = job.gave_up or job.doubtful()
        if stopped or job.gave_up:
            break
    if not stopped:
        job.judge()
    for indexer, _, report in groups.values():
        report.stopped = report.stopped or stopped
        report.left = [] if stopped else indexer.left()
