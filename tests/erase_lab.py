"""지운 것이 파일에 남았는지 바이트로 찾는 도구와, 종류마다 드문 낱말을 하나씩 넣은 문서들 (test_erase.py)."""

import os
import random
import time
import zlib
from pathlib import Path

import numpy as np

from hangul_files import write_hwp, write_hwpx
from test_pdf_pages import write_pdf

LETTERS = "abcdefghijklmnopqrstuvwxyz0123456789"
COMMON = ("회의 자료 계획 정리 보고 검토 사진 여행 영수증 일정 학교 과제 주문 배송 은행 계약 "
          "meeting report plan photo travel receipt school order delivery contract budget review").split()


class Words:
    """다른 데 나올 수 없는 낱말. 우연히 맞은 것과 가리려고, 같은 꼴이지만 넣은 적 없는 낱말로도 함께 찾는다(Trace.control)."""

    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def english(self) -> str:
        return "q" + "".join(self.rng.choice(LETTERS) for _ in range(15))

    def korean(self) -> str:
        return "".join(chr(self.rng.randrange(0xAC00, 0xD7A4)) for _ in range(7))

    def filler(self, count: int) -> str:
        return " ".join(self.rng.choice(COMMON) for _ in range(count))


def pieces(word: str) -> set[str]:
    """낱말 색인은 앞 낱말과 겹치는 앞부분을 빼고 적으므로 조각으로 찾는다. 영문 7글자, 한글 3글자면 우연히 맞지 않는다."""
    size = 7 if word.isascii() else 3
    return {word[i:i + size] for i in range(len(word) - size + 1)}


def contents(folder: Path) -> dict[str, bytes]:
    """데이터 폴더의 모든 파일. 앱이 도는 동안에는 막 지워지는 임시 파일이 열리지 않는다: 그때는 처음부터 다시 읽는다."""
    for left in reversed(range(50)):
        try:
            return {str(path.relative_to(folder)): path.read_bytes() for path in folder.rglob("*") if path.is_file()}
        except OSError:
            if not left:
                raise
            time.sleep(0.1)


def traces(folder: Path, words, vectors=()) -> dict[str, list]:
    """폴더의 파일마다 남은 것. 글은 UTF-8과 UTF-16으로, JSON에 적힌 꼴로도 찾는다. 벡터는 어느 64바이트라도."""
    found: dict[str, list] = {}
    for name, data in contents(folder).items():
        lowered = data.lower()
        for word in words:
            for piece in pieces(word.lower()):
                shapes = {piece.encode(), piece.encode("utf-16-le"), piece.encode("unicode_escape")}
                if any(shape in lowered for shape in shapes):
                    found.setdefault(name, []).append(piece)
        for vector in vectors:
            if any(vector[at:at + 64] in data for at in range(0, len(vector), 64)):
                found.setdefault(name, []).append("vector")
    return found


class Embedder:
    """같은 글에는 늘 같은 벡터. 무엇을 보냈는지 적어 둔다."""

    def __init__(self):
        self.sent: list[str] = []

    def _vector(self, seed: str) -> np.ndarray:
        value = np.random.default_rng(zlib.crc32(seed.encode())).normal(size=768).astype(np.float32)
        return value / np.linalg.norm(value)

    def embed_texts(self, texts):
        self.sent += texts
        return np.stack([self._vector(text) for text in texts])

    def embed_image(self, path, budget=280):
        return self._vector(f"{getattr(path, 'name', path)} {budget}")

    def close(self):
        pass


KINDS = ("txt", "md", "hwpx", "hwp", "pdf", "png")


def write(folder: Path, kind: str, words: Words, long: int = 40) -> tuple[Path, list[str]]:
    """드문 낱말을 이름과 내용에 넣은 문서 하나. (경로, 넣은 낱말들). png의 글자는 파일 이름이 OCR로 읽힌 것으로 한다(read_name)."""
    name, english, korean = words.english(), words.english(), words.korean()
    path = folder / f"{name} {words.korean()}.{kind}"
    rare = [*path.stem.split(), english, korean]
    text = f"{words.filler(long)} {english} {words.filler(5)} {korean} {words.filler(long)}"
    if kind in ("txt", "md"):
        path.write_text(text, encoding="utf-8")
    elif kind in ("hwpx", "hwp"):
        (write_hwpx if kind == "hwpx" else write_hwp)(path, [text])
    elif kind == "pdf":
        write_pdf(path, [{700 - 20 * line: f"{english} lighthouse maintenance report line {line}" for line in range(20)}])
        rare.remove(korean)
    else:
        from PIL import Image

        folder_name = "스크린샷 " + path.name
        path = path.with_name(folder_name)
        Image.effect_noise((640, 400), 60).convert("RGB").save(path)
        rare = path.stem.split()[1:]
    return path, rare


def vectors_of(db, where: str = "1") -> list[bytes]:
    return [row[0] for row in db.execute(f"SELECT vec FROM segments JOIN files f ON f.id = file WHERE vec IS NOT NULL AND {where}")]


def touch_later(path: Path) -> None:
    now = os.stat(path)
    os.utime(path, (now.st_atime, now.st_mtime + 5))
