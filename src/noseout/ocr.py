"""스크린샷·스캔 페이지의 글자 읽기: Windows 내장 OCR(Windows.Media.Ocr, winrt 패키지).

원본은 macOS에서 Apple Vision으로 읽고, Windows·Linux판(Platform/Portable)에는 OCR이 없다. 원본처럼 읽은 글자는
키워드 검색에만 쓴다(뜻은 그림 벡터가 맡는다: 글자 벡터를 넣었더니 스크린샷이 더 맞는 결과를 밀어냈다고 원본에 적혀 있다).

언어: 한국어 인식기를 먼저 쓰고, 읽은 글자에 한글이 거의 없으면 영어 인식기로 다시 읽는다. 한국어 인식기는 영어를
"DownIoad"처럼 잘못 읽고, 영어 인식기는 한국어를 읽지 못한다(합성 스크린샷·스캔으로 확인, 2026-10-13).
읽지 못한 것과 글자가 없는 그림은 다르다: text_of_image()는 인식기가 없거나(winrt 미설치, 언어 없음) 준비하지 못했으면 NotReady, 읽다가 오류가 났으면
Failed를 낸다. 색인은 그대로 되고 키워드만 빠지지만, NotReady인 파일은 적어 두었다가 인식기가 준비되면 다시 읽는다(Indexer._ocr_came).
여러 스레드에서 부른다(색인, 사진 미리 읽기, 캡처로 찾기). 인식기는 두 그림을 함께 읽지 못해(RecognizeAsync가 오류를 낸다) 한 장씩 읽는다.
"""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
from typing import BinaryIO

from PIL import Image, ImageOps

PRIMARY = "ko"
FALLBACK = "en-US"
MIN_HANGUL_SHARE = 0.2
RETRY = 60.0                # 준비하지 못했으면 그림마다 다시 해 보지 않고 이만큼 쉰다

log = logging.getLogger("noseout")
_engines: dict[str, object] | None = None
_failed_at: float | None = None
_preparing = threading.Lock()
_using = threading.Lock()


class NotReady(Exception):
    """인식기가 없거나 아직 준비하지 못했다. 그림 탓이 아니다."""


class Failed(Exception):
    """인식기는 있는데 이 그림을 읽다가 오류가 났다. 글자가 없는 그림이 아니다."""


def _load_engines() -> dict[str, object]:
    """언어마다 인식기 하나. 이 PC에 없으면 빈 것이다. 다 만든 뒤에만 내놓는다: 만드는 중인 것을 다른 스레드가 보면 인식기가 없는 줄 알고
    멀쩡한 스크린샷을 글자 없음으로 적는다. 만들다 난 오류는 없는 것으로 적어 두지 않는다(NotReady)."""
    global _engines, _failed_at
    if _engines is not None:
        return _engines
    with _preparing:
        if _engines is None:
            if _failed_at is not None and time.monotonic() - _failed_at < RETRY:
                raise NotReady
            try:
                _engines = _create_engines()
            except Exception as error:  # noqa: BLE001
                _failed_at = time.monotonic()
                log.warning("Windows OCR could not be prepared", exc_info=True)
                raise NotReady from error
        return _engines


def _create_engines() -> dict[str, object]:
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
    except ImportError:
        return {}
    made = {tag: OcrEngine.try_create_from_language(Language(tag)) for tag in (PRIMARY, FALLBACK) if OcrEngine.is_language_supported(Language(tag))}
    return {tag: engine for tag, engine in made.items() if engine is not None}


def available() -> list[str]:
    try:
        return list(_load_engines())
    except NotReady:
        return []


def readable(source: str | BinaryIO) -> bytes | None:
    """그림(경로 또는 연 파일)을 인식기에 줄 모양으로. 글자를 읽는 동안 원본 파일을 열어 두지 않으려고 따로 뗐다. 인식기가 없으면 None,
    풀 수 없는 그림이면 빈 바이트."""
    if not available():
        return None
    try:
        with Image.open(source) as image:
            return drawn(ImageOps.exif_transpose(image).convert("RGB"))
    except Exception:  # noqa: BLE001 (손상된 그림)
        return b""


def drawn(image: Image.Image) -> bytes | None:
    """readable()의 뒷부분: 이미 풀어 바로 세운 RGB 그림으로. 그림이 너무 크면 그 자리에서 줄이므로 부른 쪽은 그림을 더 쓰지 않는다."""
    if not available():
        return None
    try:
        image.thumbnail((_max_side(), _max_side()))
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
        return buffer.getvalue()
    except Exception:  # noqa: BLE001
        return b""


def text_of_image(source: str | BinaryIO | bytes | None) -> str:
    """그림 파일이나 readable()이 준 것의 글자. 글자가 없는 그림이면 빈 문자열이고, 읽지 못했으면 NotReady나 Failed."""
    picture = source if isinstance(source, bytes) or source is None else readable(source)
    if picture is None:
        raise NotReady
    engines = _load_engines()
    try:
        with _using:
            return asyncio.run(_read(picture, engines))
    except Exception as error:  # noqa: BLE001
        raise Failed from error


def text_or_nothing(source: str | BinaryIO | bytes | None) -> str:
    """text_of_image()와 같지만 읽지 못했어도 빈 문자열. 글자가 없어도 되는 곳(캡처로 찾기)에서 쓴다."""
    try:
        return text_of_image(source)
    except (NotReady, Failed):
        return ""


def _max_side() -> int:
    from winrt.windows.media.ocr import OcrEngine

    return int(OcrEngine.max_image_dimension)


async def _read(png: bytes, engines: dict[str, object]) -> str:
    bitmap = await _bitmap(png)
    text = ""
    if PRIMARY in engines:
        text = await _recognize(engines[PRIMARY], bitmap)
        if hangul_share(text) >= MIN_HANGUL_SHARE:
            return text
    if FALLBACK in engines:
        return await _recognize(engines[FALLBACK], bitmap)
    return text


async def _bitmap(png: bytes):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    return await decoder.get_software_bitmap_async()


async def _recognize(engine, bitmap) -> str:
    result = await engine.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def hangul_share(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if "가" <= c <= "힣") / len(letters)
