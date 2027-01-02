"""화면 캡처로 원본 찾기: 그 장면이 나온 영상의 시각, PDF의 쪽, 원본 사진.

1. 후보: 캡처의 그림 벡터를 이미 있는 색인의 그림·쪽 벡터와 견주고, 캡처에서 읽은 글자(OCR이 있으면)로 PDF 쪽을 찾는다.
2. 확인: 후보의 원본을 다시 읽어 캡처와 겹쳐 견준다(matching.py). 순서, 쪽, 시각, '없음'은 모두 이 값으로 정한다.
색인은 바꾸지 않는다. 색인은 3초마다 한 장만 보고 비슷한 장면을 합쳐 두므로(media.new_scene. 전의 색인은 슬라이드 36장이 장면 5개가 되기도 했다)
영상은 고른 파일을 처음부터 끝까지 다시 훑는다.
캡처와 원본의 그림은 메모리에만 두고, 읽은 글자와 함께 로그에도 남기지 않는다."""

from __future__ import annotations

import heapq
import io
import json
import logging
import os
import zlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import zip_longest
from typing import Callable, Iterator

import numpy as np
from PIL import Image, ImageOps

from . import extractors, matching, media, rules, scope, search_text
from .searcher import Hit, Moment
from .store import ODD, IndexStore

log = logging.getLogger("noseout")

BUDGET = 140              # 캡처의 그림 토큰
SHOWN = 0.50              # 이 이상 같아야 결과로 보인다
SURE = matching.SURE      # 이보다 낮거나 색이 다르면 '비슷한 장면'이라고 알린다
PHOTOS, WORD_PDFS, PDFS, VIDEOS = 10, 2, 3, 5     # 원본을 다시 읽을 파일 수. WORD_PDFS는 글자로, 나머지는 벡터로 고른다
WORDS = 40                # 캡처의 글자 가운데 찾는 데 쓸 단어 수
FIRST_PAGES = 6           # 자리부터 찾아 볼 쪽
MORE_PAGES = 60           # 자리를 찾은 PDF에서 이어서 볼 쪽
HINT = 0.35               # 틀이라도 같은 것을 찾았다고 볼 정도
AROUND = 4                # 영상마다 둘레를 볼 장면 수
CLOSE = 0.06              # 가장 가까운 장면보다 코사인이 이만큼 넘게 낮으면 둘레를 보지 않는다
SCANS = 3                 # 처음부터 끝까지 훑을 영상 수. 아무것도 찾지 못했으면 나머지도 FAR 안에 든 것은 훑는다
FAR = 0.10
STEP = 2.0                # 훑는 간격(초). 긴 영상은 장면이 MOST_FRAMES장이 되게 늘린다
MOST_FRAMES = 1200
SAMPLES = 48              # 자리를 모를 때 전체에서 골라 볼 장면 수
PLACES = 3                # 한 영상에서 견줘 볼 자리 수
SPARSE = 4.0              # 키프레임 사이가 이보다 뜨면 그 사이도 풀어 본다
GAP_SECONDS = 900.0       # 그렇게 풀어 볼 영상 길이의 합
NEAR_SECONDS = 90.0       # 이미 같은 장면을 찾았으면 그 둘레만 풀어 본다
APART = 0.15              # 가장 맞은 결과보다 이만큼 넘게 덜 맞으면 보이지 않는다(확실한 것은 모두 보인다)
TIE = 0.01                # 가장 맞는 장면과 이만큼 안이면 같은 장면으로 본다
WORKERS = max(2, min(6, (os.cpu_count() or 4) // 2))
KINDS = ("frame", "image", "page_image", "page")


NO_FFMPEG = "영상·녹음 읽기 부품이 없어 영상은 찾지 못했습니다."
BUSY_FFMPEG = "다른 프로그램이 영상·녹음 읽기 부품을 쓰고 있어 영상은 찾지 못했습니다. 잠시 뒤에 다시 해 보세요."
MIN_SIDE = 32              # 이보다 작은 그림은 찾을 무늬가 없다


class Stopped(Exception):
    """사용자가 캡처를 지웠거나 다른 것을 찾기 시작했다."""


class Unreadable(Exception):
    """이 캡처로는 찾을 수 없다. 내용은 화면에 그대로 보이는 안내다(경로는 넣지 않는다)."""


def open_picture(source) -> Image.Image:
    """붙여 넣은 그림(경로나 파일 객체)을 RGB로. 투명한 곳은 흰 바탕으로, 아주 큰 그림은 줄인다. 읽을 수 없으면 Unreadable."""
    if isinstance(source, (str, os.PathLike)):
        try:
            if rules.is_placeholder(os.stat(source, follow_symlinks=False)):
                raise Unreadable("클라우드에만 있는 그림입니다. PC에 내려받은 뒤 다시 넣어 주세요.")
        except OSError:
            raise Unreadable("그림 파일을 열지 못했습니다. 옮겼거나 지운 파일인지 확인하세요.") from None
    try:
        with Image.open(source) as image:
            image.draft("RGB", (3000, 3000))
            picture = clean(image)
    except Image.DecompressionBombError:
        raise Unreadable("그림이 너무 커서 열지 못했습니다. 필요한 부분만 잘라 다시 넣어 주세요.") from None
    except (OSError, ValueError, SyntaxError, MemoryError, EOFError):      # Pillow는 손상된 파일에 여러 예외를 낸다
        raise Unreadable("그림을 읽지 못했습니다. 손상되었거나 지원하지 않는 그림입니다.") from None
    return checked(picture)


def checked(image: Image.Image) -> Image.Image:
    if min(image.size) < MIN_SIDE:
        raise Unreadable("그림이 너무 작아 찾을 수 없습니다. 조금 더 넓게 캡처해 주세요.")
    return image


def png(image: Image.Image) -> io.BytesIO:
    """글자 읽기와 그림 분석에 넘길 메모리 안의 PNG. 디스크에 쓰지 않는다."""
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1)
    out.seek(0)
    return out


def clean(image: Image.Image) -> Image.Image:
    image.thumbnail((3000, 3000))
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image)
    return image.convert("RGB")


@dataclass
class _File:
    id: int
    path: str
    kind: str
    info: dict
    places: list[tuple[float, float]] = field(default_factory=list)            # PDF: (순위, 쪽)
    near: list[tuple[float, float, float]] = field(default_factory=list)       # 영상: (코사인, 시작, 끝) 가까운 것부터


@dataclass
class _Video:
    file: _File
    duration: float
    best: float = 0.0
    places: list[tuple[float, matching.Place]] = field(default_factory=list)   # 맞은 정도가 높은 것부터
    seen: list[tuple[float, matching.Match]] = field(default_factory=list)     # 시각 순
    fitted: list[tuple[float, float]] = field(default_factory=list)            # 자리를 모르는 채 견준 (시각, 맞은 정도)
    keys: list[tuple[float, bool]] = field(default_factory=list)               # 훑은 키프레임의 (시각, 앞 장면과 다른지)
    layouts: list[matching.Place] = field(default_factory=list)                # PDF에서 찾은 자리

    def known(self) -> list[matching.Place]:
        return [place for _, place in self.places] + self.layouts


class Finder:
    """캡처 한 장을 찾는다.

    `read`: 캡처의 글자(없으면 빈 글자). `embed`: 캡처의 그림 벡터. 그림 분석 부품이 없으면 None을 주고, 그때는 글자로만 후보를
    고른다. 둘 다 부른 스레드에서 필요할 때 부른다."""

    def __init__(self, store: IndexStore, image: Image.Image, read: Callable[[], str], embed: Callable[[], np.ndarray | None],
                 allowed: Callable[[str], bool] = lambda path: True, kinds: set[str] | None = None,
                 should_stop: Callable[[], bool] = lambda: False):
        self.store, self.image, self.read, self.embed = store, image, read, embed
        self.allowed, self.kinds, self.should_stop = allowed, kinds, should_stop
        self.hits: list[Hit] = []
        self.near: dict[str, float] = {}       # 파일마다 색까지 본 가까운 정도
        self.layouts: list[matching.Place] = []     # PDF에서 확실히 찾은 자리
        self.skipped_videos = False            # 영상을 다루는 부품(FFmpeg)이 없어 영상 후보를 보지 못했다

    def find(self) -> Iterator[tuple[str, list[Hit]]]:
        """(지금 하는 일, 지금까지의 결과)를 단계마다 준다. 결과는 맞는 것부터다. 멈추면 Stopped.

        글자로 찾은 PDF부터 확인한다: 그림 분석 엔진을 켜고 벡터를 내는 동안(그래픽 카드가 없으면 몇 초) 먼저 보여 줄 수 있다."""
        files = {id: _File(id, path, kind, json.loads(info) if info else {})
                 for id, path, kind, info in self.store.db.execute("SELECT id, path, kind, info FROM files")
                 if (self.kinds is None or kind in self.kinds) and self.allowed(path)}
        with matching.one_thread(), ThreadPoolExecutor(WORKERS) as self.pool:
            try:
                yield "캡처의 글자를 읽는 중", []
                preparing = self.pool.submit(matching.Capture, self.image)
                worded = self._by_words(files, self.read())
                self.capture = preparing.result()
                looked = set()
                for file in self._pick([[row for row in worded if row[2] == "pdf"]], files, WORD_PDFS):
                    looked.add(file.id)
                    self._guarded(self._pdf, file)
                yield "캡처의 그림을 살피는 중", self.ordered()
                vector = self.embed()
                near = self._by_vector(files, vector) if vector is not None else {kind: [] for kind in KINDS}
                yield "사진을 확인하는 중", self.ordered()
                photos = self._pick([near["image"], [row for row in worded if row[2] != "pdf"]], files, PHOTOS)
                for file in photos:
                    self._guarded(self._photo, file)
                yield "PDF를 확인하는 중", self.ordered()
                for file in self._pick([near["page_image"], near["page"]], files, PDFS + len(looked)):
                    if file.id not in looked and len(looked) < PDFS + WORD_PDFS:
                        looked.add(file.id)
                        self._guarded(self._pdf, file)
                yield "영상에서 시각을 찾는 중", self.ordered()
                videos = self._pick([near["frame"]], files, VIDEOS)
                if videos and not (media.find("ffmpeg") and media.find("ffprobe")):
                    self.skipped_videos, videos = True, []
                for _ in self._videos(videos):
                    yield "영상에서 시각을 찾는 중", self.ordered()
            except BaseException:          # 멈추라고 했으면 아직 시작하지 않은 견주기는 버린다
                self.pool.shutdown(wait=False, cancel_futures=True)
                raise
        yield "", self.ordered()

    def _guarded(self, work: Callable, subject, *rest):
        """파일 하나를 읽지 못해도 나머지는 찾는다. 멈추라고 했으면 Stopped."""
        if self.should_stop():
            raise Stopped
        if isinstance(subject, _File) and not self._readable(subject):
            return None
        try:
            return work(subject, *rest)
        except (Stopped, extractors.Stopped):
            raise Stopped from None
        except Exception:  # noqa: BLE001
            log.warning("capture: could not read a candidate", exc_info=True)
            return None

    def ordered(self) -> list[Hit]:
        """맞는 것부터. 모양이 거의 같아도 색이 다르면 확실한 것 아래에 둔다. 가장 맞은 것보다 많이 덜 맞으면 틀만 같은 다른 쪽·장면이라 뺀다."""
        hits = sorted((hit for hit in self.hits if hit.score >= SHOWN), key=lambda hit: (not hit.sure, -hit.score))
        for n in range(1, len(hits)):              # 모양이 거의 같으면 사진, 쪽, 장면을 가리지 않고 색이 가까운 것부터
            while n and hits[n].sure == hits[n - 1].sure and hits[n].score >= max(hits[n - 1].score - matching.RECOLORED, matching.COLORED) \
                    and self.near[hits[n].path] > self.near[hits[n - 1].path]:
                hits[n - 1], hits[n], n = hits[n], hits[n - 1], n - 1
        top = max((hit.score for hit in hits), default=0.0)
        return [hit for hit in hits if hit.sure or hit.score >= top - APART]

    @staticmethod
    def _readable(file: _File) -> bool:
        """클라우드에만 있는 파일은 내려받지 않는다."""
        try:
            return not scope.too_long(file.path) and scope.readable_file(file.path) \
                and not rules.is_placeholder(os.stat(file.path, follow_symlinks=False))
        except OSError:
            return False

    # 후보. 줄은 (점수, 파일, 파일 종류, 자리)이고 점수가 높은 것부터다

    def _pick(self, lists: list[list[tuple]], files: dict[int, _File], count: int) -> list[_File]:
        """목록마다 앞에서부터 번갈아 고른 파일. 서로 다른 점수는 견줄 수 없어 순위만 쓴다. 파일마다 볼 자리도 그 순위로 적어 둔다."""
        queues = []
        for rows in lists:
            queues.append(list(dict.fromkeys(row[1] for row in rows)))
            for rank, (score, file, kind, loc, *end) in enumerate(rows):
                if kind == "video":
                    files[file].near.append((score, loc, *end))
                else:
                    files[file].places.append((rank, loc))
        out = [file for turn in zip_longest(*queues) for file in turn if file is not None]
        picked = [files[file] for file in dict.fromkeys(out)][:count]
        for file in picked:
            file.places.sort()
        return picked

    def _by_vector(self, files: dict[int, _File], vector: np.ndarray) -> dict[str, list[tuple]]:
        """종류마다 캡처와 가까운 벡터. 색인의 벡터를 나눠 읽어 메모리에 쌓지 않는다."""
        vector, out = np.asarray(vector, np.float32), {}
        for kind in KINDS:
            top: list[tuple] = []
            rows = self.store.db.execute("SELECT file, coalesce(loc, 0), vec, coalesce(loc_end, loc, 0) FROM segments "
                                         f"WHERE kind = ? AND vec IS NOT NULL AND NOT ({ODD})", (kind,))
            while part := rows.fetchmany(8192):
                if self.should_stop():
                    raise Stopped
                scores = np.frombuffer(b"".join(row[2] for row in part), np.float16).reshape(len(part), -1).astype(np.float32) @ vector
                top = heapq.nlargest(400, top + [(float(score), row[0], files[row[0]].kind, row[1], row[3])
                                                 for score, row in zip(scores, part) if row[0] in files])
            out[kind] = top
        return out

    def _by_words(self, files: dict[int, _File], text: str) -> list[tuple]:
        """캡처에서 읽은 단어가 든 쪽·그림. 잘못 읽은 단어가 섞이므로 하나라도 맞으면 후보로 보고 드문 단어일수록 높게 친다."""
        words = [w for w in dict.fromkeys(search_text.words(text)) if len(w) > 1][:WORDS]
        if not words:
            return []
        rows = self.store.db.execute(
            """WITH m AS MATERIALIZED (SELECT rowid AS id, bm25(fts, 0.0, 1.0) AS r FROM fts WHERE fts MATCH ? ORDER BY r LIMIT 400)
               SELECT -m.r, s.file, f.kind, coalesce(s.loc, 0) FROM m JOIN segments s ON s.id = m.id JOIN files f ON f.id = s.file
               WHERE s.kind != 'name' AND f.kind IN ('pdf', 'image', 'screenshot') ORDER BY m.r""",
            (" OR ".join(f'"{word}"' for word in words),)).fetchall()
        return [row for row in rows if row[1] in files]

    # 확인

    def _add(self, file: _File, match: matching.Match, segment: str, loc: float | None, moments: list[Moment] | None = None) -> None:
        if match.blocks:
            self.near[file.path] = match.near
            self.hits.append(Hit(file.path, file.kind, match.score, None, None, None, segment, 0, loc, None, file.info,
                                 moments=moments or [], sure=match.sure))

    def _photo(self, file: _File) -> None:
        with Image.open(file.path) as image:
            image.draft("RGB", (matching.SIDE * 2, matching.SIDE * 2))
            picture = matching.Picture.of(clean(image))
        self._add(file, self.capture.compare(picture)[0], "image", None)

    def _pdf(self, file: _File) -> None:
        import pypdfium2 as pdfium

        with extractors.PDFIUM:
            pdf = pdfium.PdfDocument(file.path)
            total = len(pdf)
        try:
            def page(number: int) -> matching.Picture:
                if self.should_stop():
                    raise Stopped
                with extractors.PDFIUM:            # 쪽마다 놓는다: 색인과 미리보기도 같은 라이브러리를 쓴다
                    sheet = pdf[number]
                    bitmap = sheet.render(scale=matching.SIDE * 1.25 / max(sheet.get_size()))
                    picture = bitmap.to_pil().copy()
                    bitmap.close()
                    sheet.close()
                return matching.Picture.of(picture)

            order = [n for n in dict.fromkeys(int(loc) - 1 for _, loc in file.places) if 0 <= n < total]
            first = order[:FIRST_PAGES]
            pictures = [page(n) for n in first]
            looked = {n: found for n, found in zip(first, self.pool.map(self.capture.compare, pictures))}
            if not looked:
                return
            top, (best, place) = max(looked.items(), key=lambda item: item[1][0].score)
            matches = {n: match for n, (match, _) in looked.items()}
            if place is not None:
                near = sorted(range(max(0, top - 15), min(total, top + 16)), key=lambda n: abs(n - top))
                rest = [n for n in dict.fromkeys([*near, *order[:MORE_PAGES]]) if n not in looked]
                matches |= {n: matching.compare([place], page(n))[0] for n in rest[:MORE_PAGES]}
                best = matching.closest(matches.values())
                if best.score >= SURE:
                    self.layouts.append(place)
            self._add(file, best, "page", float(next(n for n, match in matches.items() if match is best) + 1))
        finally:
            with extractors.PDFIUM:
                pdf.close()

    def _videos(self, files: list[_File]) -> Iterator[None]:
        """색인이 비슷하다고 한 장면의 둘레부터 보고, 가장 맞은 영상부터 처음부터 끝까지 훑는다."""
        closest = max((file.near[0][0] for file in files if file.near), default=0.0)
        videos = [video for file in files if (video := self._guarded(self._around, file, closest)) is not None]
        videos.sort(key=lambda video: -video.best)
        scanned, original = [], any(hit.sure and hit.kind not in ("pdf", "video") for hit in self.hits)
        for number, video in enumerate(videos):
            if number >= SCANS and (video.file.near[0][0] < closest - FAR or any(hit.sure for hit in self.hits)):
                continue
            # 이 영상의 가까운 장면 둘레에는 비슷한 틀도 없다. 다른 영상에서 이미 찾았으면 그만둔다. 원본 사진만 찾았으면 가장 가까운 영상은 훑는다:
            # 같은 그림이 나오는 장면이 다른 장면과 합쳐져 있을 수 있고, 사진과 영상이 모두 나와야 한다
            if video.best < HINT and (any(hit.sure and hit.kind == "video" for hit in self.hits)
                                      or original and video.file.near[0][0] < closest - CLOSE):
                continue
            if self._guarded(self._scan, video.file, video) is not None:
                scanned.append(video)
                self._place_moments(video)
                yield
        most = max((video.best for video in scanned), default=0.0)
        for video in sorted(scanned, key=lambda video: -video.best):
            near = video.file.near[0][0] >= closest - CLOSE
            likely = video.best >= max(most - APART, HINT) or (most < SURE and not original and near)
            # 원본 사진을 이미 찾았으면 영상은 끝만 풀어 본다: 마지막 몇 초에만 나온 장면은 전에 만든 색인에 없을 수 있다
            if (likely or original and near) and self._guarded(self._between, video.file, video, not likely):
                most = max(most, video.best)
                self.hits = [hit for hit in self.hits if hit.path != video.file.path]
                self._place_moments(video)
                yield

    def _around(self, file: _File, closest: float) -> "_Video | None":
        """움직이는 영상에서는 몇 초만 달라도 다른 그림이다: 가까운 장면의 둘레를 촘촘히 본다."""
        duration = float(file.info.get("duration") or 0) or media.probe(file.path, self.should_stop)[0]
        if duration <= 0:
            return None
        video = _Video(file, duration)
        spans = []
        for score, start, end in file.near[:AROUND]:
            if score < closest - CLOSE:
                break
            step = max(media.FRAME_INTERVAL, duration / media.MAX_FRAMES)
            if end - start <= 2 * step:
                spans.append((max(0.0, start - 0.5), end - start + step, 0.5))
            else:                  # 비슷한 장면을 하나로 합친 긴 구간: 처음부터 끝까지 훑을 때 본다
                spans.append((min(start + step / 2, max(duration - 0.5, 0.0)), 1.0, 1.0))
        frames = [frame for part in self.pool.map(lambda span: list(self._frames(file, *span, False)), spans) for frame in part]
        self._full(video, frames)
        return video

    def _frames(self, file: _File, start: float, length: float, step: float, keys_only: bool) -> Iterator[tuple[float, matching.Picture]]:
        canvas = [file.info["canvas"]] if "canvas" in file.info else []        # 중간에 가로세로가 바뀌는 영상
        for at, gray, colors in media.scan(file.path, start, length, step, matching.SIDE, keys_only, self.should_stop, *canvas):
            yield at, matching.Picture(gray, colors)

    def _full(self, video: "_Video", frames: list[tuple[float, matching.Picture]]) -> list[matching.Place]:
        """자리를 모르는 채 하나씩 견준다. 맞은 자리는 이 영상의 다른 장면을 볼 때 쓴다: 한 영상에서 캡처가 놓이는 자리는 하나이고,
        다른 슬라이드라도 틀이 같으면 그 자리가 나온다. 여기서 찾은, 틀이라도 맞은 자리를 맞은 정도가 높은 것부터 준다."""
        found = []
        for (at, _), (match, place) in zip(frames, self.pool.map(lambda frame: self.capture.compare(frame[1]), frames)):
            if self.should_stop():
                raise Stopped
            video.fitted.append((at, match.score))
            if place is not None:
                video.seen.append((at, match))
                video.places = sorted([*video.places, (match.score, place)], key=lambda p: -p[0])[:PLACES]
                video.best = max(video.best, match.score)
                if match.score >= HINT:
                    found.append((match.score, place))
        return [place for _, place in sorted(found, key=lambda p: -p[0])]

    def _scan(self, file: _File, video: "_Video") -> bool:
        """영상 전체의 키프레임."""
        count = min(WORKERS, max(1, int(video.duration // 60)))
        size = video.duration / count
        step = max(STEP, video.duration / MOST_FRAMES)

        def read(number: int) -> tuple[list[tuple[float, bool]], list[tuple[float, tuple, bytes, np.ndarray]]]:
            keys, out, last, kept = [], [], None, None
            for at, picture in self._frames(file, size * number, size, step, True):
                if last is not None and np.array_equal(picture.gray, last.gray) and np.array_equal(picture.colors, last.colors):
                    continue
                last, new = picture, kept is None or matching.changed(picture, kept)
                keys.append((at, new))
                if new:
                    kept = picture
                    out.append((at, picture.gray.shape, zlib.compress(picture.gray, 1), picture.colors))    # 한 시간이면 수백 MB라 눌러 둔다
            return keys, out

        parts = list(self.pool.map(read, range(count)))
        video.keys = [key for keys, _ in parts for key in keys]
        frames = [frame for _, kept in parts for frame in kept]

        def picture(frame: tuple[float, tuple, bytes, np.ndarray]) -> matching.Picture:
            return matching.Picture(np.frombuffer(zlib.decompress(frame[2]), np.uint8).reshape(frame[1]), frame[3])

        if frames:                 # 같은 슬라이드의 PDF 쪽을 찾았으면 화면을 꽉 채운 영상에서는 그 자리가 그대로 맞는다
            video.layouts = [place for place in self.layouts if place.shape == frames[0][1]]
        # 자리를 아직 모르면 전체에서 고루 골라 찾아 본다
        chosen = [frames[n] for n in dict.fromkeys(np.linspace(0, len(frames) - 1, min(len(frames), SAMPLES)).astype(int).tolist())]
        for turn in range(3):
            if video.best >= HINT:
                break
            self._full(video, [(frame[0], picture(frame)) for frame in chosen[turn::3]])
        if places := video.known():
            self._keep(video, zip((frame[0] for frame in frames),
                                  self.pool.map(lambda frame: matching.compare(places, picture(frame))[0], frames)))
        if video.best < SURE:      # 다른 슬라이드의 글자에 우연히 맞은 자리일 수 있다: 골라 둔 장면을 마저 본다
            seen = {at for at, _ in video.fitted}
            before = video.best
            others = self._full(video, [(frame[0], picture(frame)) for frame in chosen if frame[0] not in seen])
            if video.best > before and video.best < SURE:
                self._keep(video, zip((frame[0] for frame in frames),
                                      self.pool.map(lambda frame: matching.compare(video.known(), picture(frame))[0], frames)))
            # 지금까지의 자리가 모두 한 장면에서 나왔으면 조금씩 어긋나 있을 수 있다. 다른 장면에서 찾은 자리로 가장 맞은 곳만 다시 본다
            if HINT <= video.best < SURE and others:
                near = {at for at, match in video.seen if match.score >= video.best - TIE}
                again = [frame for frame in frames if frame[0] in near]
                self._keep(video, zip((frame[0] for frame in again),
                                      self.pool.map(lambda frame: matching.compare(others[:PLACES], picture(frame))[0], again)))
        return True

    @staticmethod
    def _keep(video: "_Video", looks) -> None:
        video.seen = sorted([*video.seen, *looks], key=lambda look: (look[0], -look[1].score))
        video.best = max((match.score for _, match in video.seen), default=0.0)

    def _between(self, file: _File, video: "_Video", ending: bool = False) -> bool:
        """키프레임 사이가 멀면 그 사이에만 나온 장면이 있을 수 있다. 가장 맞은 곳(모르면 색인에서 가까운 곳)의 둘레부터 풀어 본다. `ending`: 끝만."""
        keys = [*video.keys, (video.duration, True)]
        gaps = [(a, b) for (a, _), (b, new) in zip(keys, keys[1:]) if new and b - a > SPARSE]
        if ending:
            end = video.duration - 2 * media.FRAME_INTERVAL
            gaps = [(max(a, end), b) for a, b in gaps if b == video.duration]
        if not gaps:
            return False
        if video.best >= HINT:
            tops = [max(video.seen, key=lambda look: look[1].score)[0]]
        else:
            tops = [(start + end) / 2 for _, start, end in file.near[:1]]
        gaps.sort(key=lambda gap: min(abs(end - top) for end in gap for top in tops))
        chosen, length = [], 0.0
        for gap in gaps:
            if length < (NEAR_SECONDS if video.best >= SURE else GAP_SECONDS):
                chosen.append(gap)
                length += gap[1] - gap[0]
        places, unsure = video.known(), video.best < SURE
        tries = iter(range(SAMPLES * 2))           # 자리를 모르는 채 견줘 볼 장면 수

        def look(gap: tuple[float, float]) -> list[tuple[float, matching.Match]]:
            out, last = [], None
            for at, picture in self._frames(file, gap[0], gap[1] - gap[0], 1.0, False):
                if last is None or matching.changed(picture, last):
                    last = picture
                    match = matching.compare(places, picture)[0]
                    if unsure and match.score < SURE and next(tries, None) is not None:
                        match = max(match, self.capture.compare(picture)[0], key=lambda match: match.score)
                    out.append((at, match))
            return out

        self._keep(video, [look for part in self.pool.map(look, chosen) for look in part])
        return True

    def _place_moments(self, video: "_Video") -> None:
        """캡처와 같은 장면이 이어진 구간들. 여러 번 나오면 모두 보인다."""
        if not video.seen:
            return
        best: dict[float, matching.Match] = {}         # 같은 시각을 여러 번 견줬으면 가장 맞은 것
        for at, match in video.seen:
            best.setdefault(round(at, 1), match)
        seen, top = list(best.items()), matching.closest(best.values())

        def same(match: matching.Match) -> bool:
            return match is top or (match.score >= top.score - TIE and match.near >= top.near - matching.RECOLORED and match.colors >= top.colors)

        shown, match = max(((at, match) for at, match in seen if same(match)), key=lambda look: look[1].score)     # 같으면 먼저 나온 시각
        runs: list[list[float]] = []          # [시작, 끝, 가장 맞은 정도]
        open_run = False
        for (at, look), after in zip(seen, [*(at for at, _ in seen[1:]), video.duration]):
            if same(look):
                if open_run:
                    runs[-1][1], runs[-1][2] = after, max(runs[-1][2], look.score)
                else:
                    runs.append([at, after, look.score])
                open_run = True
            elif at > (runs[-1][0] if runs else -1):
                open_run = False
        moments = [Moment(round(a, 2), round(b, 2), "capture") for a, b, _ in runs]
        self._add(video.file, match, "capture", shown, moments)
