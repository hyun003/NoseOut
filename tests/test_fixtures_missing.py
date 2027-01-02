"""저장소를 새로 받으면 음성 합성으로 만드는 녹음(tests/fixtures/*.wav)이 없다. 그 녹음을 쓰는 시험은 실패하지 않고 까닭을 알리며 건너뛴다."""

import json

import pytest

from test_cross_modal import SPEECH_QUERIES, speech_names


@pytest.mark.parametrize("there", [0, 1])
@pytest.mark.parametrize("listed", [True, False])
def test_a_fresh_clone_says_how_to_make_the_recordings(tmp_path, there, listed):
    if listed:
        (tmp_path / "speech.json").write_text(json.dumps(dict.fromkeys(SPEECH_QUERIES, {})), encoding="utf-8")
    for name in list(SPEECH_QUERIES)[:there]:
        (tmp_path / f"{name}.wav").write_bytes(b"RIFF")
    with pytest.raises(pytest.skip.Exception, match=r"weather_en\.wav.*make_fixtures\.py"):
        speech_names(tmp_path)


def test_the_recordings_that_are_there_are_used(tmp_path):
    (tmp_path / "speech.json").write_text(json.dumps(dict.fromkeys(SPEECH_QUERIES, {})), encoding="utf-8")
    for name in ("weather_en", "train_ko"):
        (tmp_path / f"{name}.wav").write_bytes(b"RIFF")
    assert speech_names(tmp_path) == ["weather_en", "train_ko"]
