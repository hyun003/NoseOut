"""받아쓰기 테스트가 함께 쓰는 가짜 엔진과 만든 녹음 (엔진·ffmpeg 없이)."""

import os
import time
from pathlib import Path

import numpy as np
import pytest
import requests

from noseout import media, speech
from noseout.extractors import ExtractError, Stopped
from noseout.store import IndexStore
from noseout.transcripts import Transcriber
from ranking_data import near, vector

RATE = media.SAMPLE_RATE


class Voices:
    """받아쓰기 엔진과 글 엔진을 대신한다. 소리의 값은 몇 초째인지(1000 + 초)라서 받은 조각이 어디인지 안다."""

    def __init__(self, script, kills=lambda second: False, dead=False):
        self.script, self.kills, self.dead = script, kills, dead     # script: (시작, 끝, 단어)
        self.asked, self.open, self.texts, self.launched = [], 0, [], []
        self.hold = None                 # Event를 주면 켜질 때까지 조각마다 기다린다

    def recognizer(self):
        self.launched.append("speech")
        return _Engine(self, words=self._words)

    def embedder(self):
        self.launched.append("text")
        return _Engine(self, embed_texts=self._embed)

    def _words(self, samples, should_stop=lambda: False):
        if self.dead:
            raise speech.SpeechError("gone")
        if len(np.unique(samples)) > 100:               # 엔진이 멀쩡한지 보는 소리
            return []
        first = int(samples[0]) - 1000
        self.asked.append((first, len(samples) / RATE))
        while self.hold is not None and not self.hold.is_set():
            if should_stop():
                raise Stopped
            time.sleep(0.01)
        if self.kills(first):
            raise speech.SpeechError("gone")
        return [(a - first, b - first, w) for a, b, w in self.script if first <= a < first + len(samples) / RATE]

    def _embed(self, texts):
        self.texts += texts
        return np.stack([meaning_of(text) for text in texts])


class _Engine:
    def __init__(self, owner, **calls):
        self.owner = owner
        owner.open += 1
        self.closed = False
        for name, call in calls.items():
            setattr(self, name, call if name == "words" else self._unless_closed(call))

    def _unless_closed(self, call):
        def send(*args):
            if self.closed:
                raise requests.ConnectionError("closed")
            return call(*args)
        return send

    def close(self):
        self.closed = True
        self.owner.open -= 1


TOPIC = {"얼룩말": vector(1), "예산": vector(2)}


def meaning_of(text: str) -> np.ndarray:
    seed = abs(hash(text)) % 100_000 + 10_000
    return next((near(target, seed, 0.8) for word, target in TOPIC.items() if word in text), vector(seed))


def said(*lines):
    """[(시각, "문장")] → 0.5초에 한 단어"""
    return [(at + n * 0.5, at + n * 0.5 + 0.4, word) for at, text in lines for n, word in enumerate(text.split())]


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """녹음 파일은 길이(초)만 적힌 글이다. media가 그만큼의 소리를 만든다."""
    def probe(source, should_stop=None):
        text = Path(source.path).read_text()
        if text == "broken":
            raise ExtractError("unreadable media")
        return float(text.split()[0]), "silent" not in text, False

    def sound(source, duration, start=0.0, should_stop=None):
        opened.append((Path(source.path).name, start))
        second = np.arange(int(start * RATE), int(duration * RATE)) // RATE
        yield (1000 + second).astype(np.int16) if "quiet" not in Path(source.path).read_text() else np.zeros(len(second), np.int16)

    opened: list = []
    monkeypatch.setattr(media, "probe", probe)
    monkeypatch.setattr(media, "sound", sound)
    with IndexStore(tmp_path / "index.sqlite") as store:
        yield Lab(store, tmp_path / "녹음", opened)


class Lab:
    def __init__(self, store, folder, opened):
        self.store, self.folder, self.opened = store, folder, opened
        folder.mkdir()

    def record(self, name="강의.m4a", content="90", state="done", kind="audio", **info):
        path = self.folder / name
        path.write_text(content)
        now = os.stat(path)
        file = self.store.upsert_file(str(path), kind, now.st_size, now.st_mtime, now.st_ino, now.st_dev)
        self.store.add_segment(file, "audio", "audio", loc=0.0, loc_end=30.0, vector=vector(900 + file))
        self.store.finish(file, state, info={"duration": content.split()[0], **info})
        self.store.commit()
        return file

    def run(self, voices, **options):
        report = Transcriber(self.store, voices.recognizer, voices.embedder, **options).run()
        assert voices.open == 0                     # 엔진을 남기지 않는다
        return report

    def rows(self, table):
        return self.store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
