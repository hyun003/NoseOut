"""미리보기에 보일 그림을 화면과 다른 스레드에서 읽는다: 사진, PDF 한 쪽, 영상의 한 장면. 파일은 읽기만 하고 읽자마자 닫는다."""

from __future__ import annotations

import ctypes
import logging
import os
import threading
from dataclasses import dataclass, field
from itertools import chain
from typing import Callable

from PySide6.QtCore import QByteArray, QIODevice, QObject, QRect, QRectF, QSize, Qt, Signal, Slot
from PySide6.QtGui import QColor, QGradient, QImage, QImageIOHandler, QImageReader, QPainter

from . import extractors, look, media, rules, scope, stats, transcripts
from .results import Written, in_turn

log = logging.getLogger("noseout")

# 여기의 함수는 미리보기와 작은 그림의 스레드에서 함께 돈다. PySide는 형식과 열거형을 처음 쓸 때 만들고, 두 스레드가 함께 만들면 앱이 통째로
# 죽는다(6.12.0). 그래서 함수 안에서 Qt가 따로 꺼내 쓰는 형식도 화면 스레드가 이 파일을 불러올 때 만들어 둔다.
# 빠진 것이 없는지는 tests/test_preview.py가 본다.
MADE_EARLY = (QByteArray, QIODevice, QRect, QGradient, QImageIOHandler)

TOO_LONG = "경로가 260자를 넘어 여기서 열 수 없습니다. 탐색기에서 상위 폴더부터 찾아 들어가세요."
GONE = "파일이 더 이상 없습니다. 옮겨졌거나 지워졌습니다."
CLOUD = ("이 파일의 내용은 클라우드에만 있고 이 PC에는 없습니다. 내려받지 않도록 미리보기를 열지 않았습니다. "
         "열기를 누르면 연결된 프로그램이 파일을 내려받아 엽니다.")
UNREADABLE = "이 파일을 읽을 수 없습니다. 손상됐거나 지원하지 않는 형식일 수 있습니다."
MAX_BOXES = 200           # PDF 한 쪽에 칠하는 네모
STILL_SECONDS = 20.0      # 영상의 한 장면을 꺼내는 데 이보다 오래 진행이 없으면 그만둔다


class CannotShow(Exception):
    """미리보기를 보여 줄 수 없는 이유 (사용자용 문구)."""


def problem(path: str) -> str | None:
    """파일을 열기 전에 특성만 본다. 클라우드에만 있는 파일은 여기서 멈춰야 내려받기가 일어나지 않는다."""
    if scope.too_long(path):
        return TOO_LONG
    try:
        if rules.is_placeholder(os.stat(path, follow_symlinks=False)):
            return CLOUD
    except FileNotFoundError:
        return GONE
    except OSError as error:
        return f"파일을 열 수 없습니다: {error.strerror or '알 수 없는 오류'}"
    return None if scope.readable_file(path) else "링크를 거친 파일은 미리보기를 열지 않습니다."


def picture(path: str, size: QSize) -> QImage:
    """size 안에 들어가게 줄인 그림 (회전 정보 적용). Qt가 못 읽는 형식(HEIC, AVIF)은 색인과 같은 Pillow로 읽는다."""
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    full = reader.size()
    if full.isValid():
        turned = reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90     # 줄이는 크기는 돌리기 전 기준이다
        want = full.scaled(size.transposed() if turned else size, Qt.AspectRatioMode.KeepAspectRatio)
        if want.width() < full.width():
            reader.setScaledSize(want)
    image = reader.read()
    if not image.isNull():
        return image
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as source:
            source.draft("RGB", (size.width(), size.height()))
            shown = ImageOps.exif_transpose(source)
            shown.thumbnail((size.width(), size.height()))
            return _qimage(shown)
    except Exception as error:  # noqa: BLE001 - 손상된 그림은 Pillow가 여러 가지 예외를 낸다
        raise CannotShow(UNREADABLE) from error


def _qimage(source) -> QImage:
    data = source.convert("RGBA").tobytes()
    return QImage(data, source.width, source.height, source.width * 4, QImage.Format.Format_RGBA8888).copy()


def _letters(page) -> str:
    """그 쪽의 글. PDFium이 칠할 자리를 셀 때 쓰는 번호와 글자가 하나씩 맞는다: 한 번에 꺼낸 글은 줄 끝의 붙임표 같은 글자가 빠져 어긋난다.
    PDFium에 찾게 하면 낱말의 가운데("start"의 "art")도 나와 목록, 본문과 달라지므로 글만 받아 같은 규칙으로 찾는다."""
    import pypdfium2.raw as raw

    codes = (raw.FPDFText_GetUnicode(page, number) for number in range(page.count_chars()))
    return "".join(chr(code) if code != 2 or raw.FPDFText_IsHyphen(page, number) != 1 else "\u00ad"          # 줄 끝의 붙임표는 없는 것으로 본다
                   for number, code in enumerate(codes))


def pdf_page(path: str, number: int, width: int, words: list[str], found: str, lined: bool = False, several: bool = True) -> tuple[QImage, int, float | None]:
    """(그 쪽의 그림, 전체 쪽 수, 첫 일치의 세로 위치 0~1). 일치한 단어에 노란색을 겹친다. `lined`: 아래에 검은 선도 긋는다(고대비).
    네모는 MAX_BOXES개까지다. `several`: 키워드가 여럿이라 단어마다 나눠 쓴다. 아니면 앞의 단어부터 쓴다."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as raw

    with extractors.PDFIUM:            # 색인 스레드도 같은 라이브러리를 쓴다: 한 번에 한 스레드만
        try:
            pdf = pdfium.PdfDocument(path)
        except pdfium.PdfiumError as error:
            raise CannotShow("이 PDF를 읽을 수 없습니다. 암호가 걸렸거나 손상된 파일일 수 있습니다.") from error
        try:
            total = len(pdf)
            page = pdf[min(max(number, 1), total) - 1]
            page_width, page_height = page.get_size()
            scale = min(width / page_width, 4000 / max(page_width, page_height))
            bitmap = page.render(scale=scale)
            image = _qimage(bitmap.to_pil())
            bitmap.close()
            text = page.get_textpage()
            boxes = []
            written = Written(_letters(text) if words else "")
            marks = written.find(words)
            each = written.each(words, marks)
            for number in in_turn(each) if several else dict.fromkeys(chain.from_iterable(each)):
                if len(boxes) >= MAX_BOXES:
                    break
                for n in range(text.count_rects(*marks[number])):
                    left, bottom, right, top = text.get_rect(n)
                    corners = []
                    for x, y in ((left, top), (right, bottom)):       # 돌아간 쪽도 맞게 PDFium이 바꿔 준다
                        to_x, to_y = ctypes.c_int(), ctypes.c_int()
                        raw.FPDF_PageToDevice(page, 0, 0, image.width(), image.height(), 0, x, y,
                                              ctypes.byref(to_x), ctypes.byref(to_y))
                        corners += [to_x.value, to_y.value]
                    x0, y0, x1, y1 = corners
                    boxes.append(QRectF(min(x0, x1) - 1, min(y0, y1) - 1, abs(x1 - x0) + 2, abs(y1 - y0) + 2))
            text.close()
            page.close()
        except pdfium.PdfiumError as error:
            raise CannotShow("이 쪽을 읽을 수 없습니다. 손상된 파일일 수 있습니다.") from error
        finally:
            pdf.close()
    if boxes:
        painter = QPainter(image)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        for box in boxes:
            painter.fillRect(box, QColor(found))
            if lined:
                painter.fillRect(QRectF(box.x(), box.bottom(), box.width(), max(2.0, box.height() / 10)), Qt.GlobalColor.black)
        painter.end()
    return image, total, min(b.top() for b in boxes) / image.height() if boxes else None


def video_still(path: str, second: float, size: QSize, should_stop: Callable[[], bool]) -> QImage:
    """영상의 한 장면. 목록의 작은 그림에만 쓴다(미리보기는 재생기가 그린다). `second`에 보이는 그림, 곧 그때 나오거나 그 앞에 마지막으로 나온 것이다:
    화면이 바뀔 때만 적는 녹화에서는 몇십 초 앞의 것일 수 있다. 그런 것이 없으면(그림이 늦게 시작하는 영상) 처음 나오는 것이고, 재생기도 그것을 보인다."""
    tool = media.ready("ffmpeg")
    if tool is None:
        raise CannotShow("영상·녹음 읽기 부품이 없습니다.")
    scale = f"scale={size.width()}:{size.height()}:force_original_aspect_ratio=increase"
    # 앞의 것은 그 앞의 키프레임부터 풀며 마지막 것만 쓴다. 푸는 양은 그 자리로 바로 갈 때와 같다. 거의 모든 영상은 바로 앞에 그림이 있으므로 그것만
    # 먼저 줄여 보고(키프레임부터 모두 줄이면 오래 걸린다), 없으면 더 앞을, 그래도 없으면 뒤의 것을 본다
    # setpts: 시각이 겹치는 그림이 있으면 거기서 멈춘다
    back = ["-noaccurate_seek", *(["-ss", f"{second:.2f}"] if second > 0 else [])]      # 0으로 옮기면 첫 그림을 지나치는 AVI가 있다
    at_or_after = [(back[1:], "trim=end_frame=1")] if media.one_behind(path, should_stop) else []
    for seek, picks in (*at_or_after, (back, "select=gte(t\\,-0.25),trim=end=0.01"), (back, "trim=end=0.01"), (back[1:], "trim=end_frame=1")):
        data, received = b"", 0
        with media._Tool([tool, "-v", "error", "-nostdin", "-threads", "2", *seek, *media.unwritten(path), "-i", path, "-an", "-vf",
                          f"{picks},{scale},setpts=N/TB",
                          "-fps_mode", "passthrough", "-f", "image2pipe", "-c:v", "mjpeg", "-"], STILL_SECONDS, should_stop,
                         progress=lambda: received) as run:
            while chunk := run.process.stdout.read(1 << 16):
                received += len(chunk)
                data += chunk
                data = data[max(data.rfind(b"\xff\xd8\xff"), 0):]          # JPEG의 머리. 내용에는 나오지 않는다
            run.finish()
        image = QImage.fromData(data)
        if not image.isNull():
            return image
    raise CannotShow(UNREADABLE)


@dataclass
class Job:
    number: int
    what: str                   # "check"(영상·녹음: 열 수 있는지와 받아쓴 문장) | "picture" | "pdf" | "still" | "why"(내용을 읽지 못한 까닭)
    path: str
    size: QSize = field(default_factory=lambda: QSize(800, 800))
    page: int = 1
    second: float = 0.0
    words: list[str] = field(default_factory=list)
    found: str = look.LIGHT.found
    lined: bool = False         # PDF: 일치한 단어에 밑줄도
    several: bool = True        # PDF: 쉼표로 나눠 찾은 것이라 칠하는 한도를 단어마다 나눠 쓴다
    key: object = None          # 부른 쪽이 돌려받는 표시
    index: object = None        # 받아쓴 문장과 읽지 못한 까닭이 든 색인


@dataclass
class Answer:
    job: Job
    problem: str | None = None
    image: QImage | None = None
    pages: int = 0
    at: float | None = None     # PDF: 첫 일치의 세로 위치
    lines: list = field(default_factory=list)       # 받아쓴 문장 (시작, 끝, 글)
    read_to: float | None = None                    # 아직 받아쓰는 중이면 어디까지 했는지
    why: str | None = None      # 내용을 읽지 못했거나 일부만 읽은 까닭


class Loader(QObject):
    """자기 스레드에서 한 번에 하나씩 읽는다. latest보다 앞선 일은 하지 않고 버린다: 빠르게 고르면 마지막 것만 읽는다."""

    ready = Signal(object)      # Answer

    def __init__(self):
        super().__init__()
        self.latest = 0

    @Slot(object)
    def load(self, job: Job) -> None:
        if job.number < self.latest:
            return
        answer = Answer(job)
        try:
            answer.problem = None if job.what == "why" else problem(job.path)
            if answer.problem is None:
                if job.what == "check":
                    answer.lines, answer.read_to = transcripts.read(job.index, job.path)
                elif job.what == "why":
                    answer.why = stats.unread_reason(job.index, job.path)
                elif job.what == "picture":
                    answer.image = picture(job.path, job.size)
                elif job.what == "pdf":
                    answer.image, answer.pages, answer.at = pdf_page(job.path, job.page, job.size.width(), job.words, job.found, job.lined, job.several)
                elif job.what == "still":
                    answer.image = video_still(job.path, job.second, job.size, lambda: job.number < self.latest)
        except CannotShow as error:
            answer.problem = str(error)
        except extractors.Stopped:
            return
        except extractors.ExtractError:
            answer.problem = UNREADABLE
        except Exception:  # noqa: BLE001 - 파일 하나의 문제로 미리보기 스레드가 멈추지 않게
            log.exception("preview failed")
            answer.problem = UNREADABLE
        if job.number >= self.latest:
            self.ready.emit(answer)


class FrameReader(QObject):
    """재생 중인 영상의 장면을 화면 크기의 그림으로 바꾼다. 밀리면 사이의 장면은 건너뛰고 가장 최근 것만 바꾼다."""

    ready = Signal(int, QImage)       # 그림으로 바꾸지 못하면 빈 그림
    _wake = Signal()

    def __init__(self):
        super().__init__()
        self.latest = 0               # 지금 열린 영상의 번호
        self._next = None
        self._lock = threading.Lock()
        self._wake.connect(self._read)

    def put(self, number: int, frame, size: QSize) -> None:
        """화면 스레드에서 부른다."""
        with self._lock:
            waiting, self._next = self._next is not None, (number, frame, size)
        if not waiting:
            self._wake.emit()

    @Slot()
    def _read(self) -> None:
        with self._lock:
            (number, frame, size), self._next = self._next, None
        if number != self.latest:
            return
        image = frame.toImage()
        if image.width() > size.width() or image.height() > size.height():
            image = image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.ready.emit(number, image)
