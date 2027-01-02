"""원본 DigUp(Sources/LlamaRuntime/ImageSizing.swift)과 같은 방식으로 이미지를 비전 인코더 크기에 맞춘다.

mtmd는 범위를 벗어난 이미지만 다시 줄이지만, 기준 구현(transformers Gemma 4 image processor)은 항상 토큰 예산을
꽉 채운다. 그래서 여기서 미리 크기를 맞추고, llama-server는 `--image-min-tokens 1 --image-max-tokens 1120`으로
받은 크기 그대로 쓰게 한다. 원본의 Swift 리사이저는 Pillow BICUBIC을 비트 단위로 옮긴 것이므로 Pillow를 그대로 쓴다.
"""

from __future__ import annotations

import io
from typing import BinaryIO

from PIL import Image, ImageOps

BUDGETS = (70, 140, 280, 560, 1120)
PATCH = 16
POOLING = 3


def target_size(height: int, width: int, budget: int) -> tuple[int, int] | None:
    """(height, width): `budget`개의 soft token(각 3×3 패치, 16px)을 채우도록 비율을 유지하며 48px 배수로 내림."""
    max_patches = budget * POOLING * POOLING
    factor = ((max_patches * PATCH * PATCH) / (height * width)) ** 0.5
    side = POOLING * PATCH
    target_h = int(factor * height / side) * side
    target_w = int(factor * width / side) * side
    if target_h == 0 and target_w == 0:
        return None
    max_side = (max_patches // (POOLING * POOLING)) * side
    if target_h == 0:
        target_h = side
        target_w = min(width // height * side, max_side)
    elif target_w == 0:
        target_w = side
        target_h = min(height // width * side, max_side)
    return target_h, target_w


class Prepared(bytes):
    """모델에 보낼 크기로 줄인 그림(PNG). 원본 파일은 이미 닫았고 `name`은 어느 파일의 것인지 알리는 데만 쓴다."""
    name: str = ""


def prepare(source: str | BinaryIO | Prepared, budget: int) -> Prepared:
    """이미지(경로 또는 연 파일)를 RGB로 읽어 EXIF 방향을 적용하고 `budget`에 맞게 줄인 뒤 무손실 PNG 바이트로 돌려준다."""
    if isinstance(source, Prepared):
        return source
    with Image.open(source) as image:
        return shrink(ImageOps.exif_transpose(image).convert("RGB"), budget, str(getattr(source, "name", source)))


def shrink(image: Image.Image, budget: int, name: str) -> Prepared:
    """이미 풀어 바로 세운 RGB 그림을 `budget`에 맞게 줄인다. 벡터가 그대로이려면 여기서 나오는 바이트가 그대로여야 한다
    (tests/test_ahead.py): 더 빠른 길(JPEG의 draft, reducing_gap)은 픽셀이 달라져 쓰지 않는다."""
    if budget not in BUDGETS:
        raise ValueError(f"budget must be one of {BUDGETS}")
    size = target_size(image.height, image.width, budget)
    if size is None:
        raise ValueError(f"image too thin to embed: {name}")
    if size != (image.height, image.width):
        image = image.resize((size[1], size[0]), Image.Resampling.BICUBIC)
    out = io.BytesIO()
    image.save(out, format="PNG", compress_level=1)
    picture = Prepared(out.getvalue())
    picture.name = name
    return picture
