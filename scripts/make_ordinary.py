"""색인한 것이 적을 때 뜻 점수의 눈금으로 쓰는 평범한 글의 벡터를 만든다 (src/noseout/assets/ordinary.npz, searcher.ordinary).

받아쓰기의 기준 문장(transcripts.BACKGROUND)을 다섯 개씩 이어 문서 한 부분만 한 글 60개로 만든다. 한국어와 영어가 번갈아 나온다.
엔진이나 모델(indexer.ENGINE)을 바꾸면 다시 만든다.

usage: .venv\\Scripts\\python scripts\\make_ordinary.py"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from noseout import engine, indexer, prompts, searcher, transcripts  # noqa: E402


def passages() -> list[str]:
    half = len(transcripts.BACKGROUND) // 2
    languages = transcripts.BACKGROUND[:half], transcripts.BACKGROUND[half:]
    out = []
    for i in range(searcher.ENOUGH):
        sentences = languages[i % 2]
        out.append(" ".join(sentences[(i // 2 * 7 + k * (1 + i // 20)) % half] for k in range(5)))
    return out


if __name__ == "__main__":
    with engine.Embedder() as embedder:
        vectors = np.array(embedder.embed_texts([prompts.document(text) for text in passages()]), np.float16)
    np.savez_compressed(searcher.ORDINARY, vectors=vectors, engine=indexer.ENGINE)
    print(searcher.ORDINARY, vectors.shape)
