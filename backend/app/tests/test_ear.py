"""The ear's state machine with scripted models, plus one real run when the wake
models are already on disk (they are downloaded on first use, so not in CI)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.config import Settings, get_settings
from app.voice.ear import VAD_CHUNK, WAKE_CHUNK, Ear, EarModels

LOUD, QUIET = 8000, 0


class _Session:
    def __init__(self, run):
        self.run = lambda _names, inputs: run(inputs)


class _Models:
    """Loud audio is speech; `wake_at` says at which wake step the score jumps."""

    wake_input = "x"

    def __init__(self, wake_at: int = 0) -> None:
        self.steps = 0
        self.mel = _Session(lambda _i: [np.zeros((1, 1, 8, 32), dtype=np.float32)])
        self.embed = _Session(lambda _i: [np.zeros((1, 1, 1, 96), dtype=np.float32)])

        def wake(_inputs):
            self.steps += 1
            return [np.array([[0.9 if self.steps == wake_at else 0.0]])]

        self.wake = _Session(wake)
        self.vad = _Session(
            lambda i: (
                np.array([[1.0 if np.abs(i["input"]).max() > 0.1 else 0.0]]),
                i["h"],
                i["c"],
            )
        )


def _pcm(level: int, ms: int) -> bytes:
    return np.full(ms * 16, level, dtype="<i2").tobytes()


def _ear(wake_at: int = 0, **settings) -> Ear:
    return Ear(_Models(wake_at), Settings(_env_file=None, **settings))


def _kinds(events) -> list[str]:
    return [e.kind for e in events]


def test_a_request_ends_when_the_speaker_stops():
    ear = _ear()
    assert ear.feed(_pcm(LOUD, 1000)) == []  # not listening: audio is dropped
    ear.listen()
    assert _kinds(ear.feed(_pcm(QUIET, 500) + _pcm(LOUD, 1000))) == ["speech_start"]
    assert ear.feed(_pcm(QUIET, 500)) == []  # a pause, not the end
    (clip,) = ear.feed(_pcm(LOUD, 300) + _pcm(QUIET, 1100))
    assert clip.kind == "clip" and not ear.capturing
    # the speech, its pause, a little lead-in and the closing silence
    assert 2.6 < len(clip.audio) / 16000 < 3.2


def test_silence_closes_the_window_and_long_speech_is_cut():
    ear = _ear(vad_no_speech_ms=2000, ear_max_ms=3000)
    ear.listen()
    assert _kinds(ear.feed(_pcm(QUIET, 2100))) == ["nothing_heard"]
    ear.listen()
    assert _kinds(ear.feed(_pcm(LOUD, 3500))) == ["speech_start", "clip"]


def test_wake_word_opens_the_window_unless_it_is_off():
    frames = [_pcm(LOUD, 80)] * 40
    ear = _ear(wake_at=3)
    heard = [k for f in frames for k in _kinds(ear.feed(f))]
    assert heard[:2] == ["wake", "speech_start"] and ear.capturing
    ear.cancel()
    assert not ear.capturing
    off = _ear(wake_at=3)
    off.wake_enabled = False
    assert [e for f in frames for e in off.feed(f)] == []


def test_frames_of_any_size_work():
    ear = _ear()
    ear.listen()
    audio = _pcm(LOUD, 1000) + _pcm(QUIET, 1100)
    events = [
        e for i in range(0, len(audio), 334) for e in ear.feed(audio[i : i + 334])
    ]
    assert _kinds(events) == ["speech_start", "clip"]
    assert ear.feed(b"\x01") == []
    assert WAKE_CHUNK % VAD_CHUNK  # the two models step differently on purpose


@pytest.mark.skipif(
    not (Path(get_settings().voice_model_dir) / "wake/hey_jarvis_v0.1.onnx").exists(),
    reason="wake models not downloaded",
)
def test_real_models_load_and_stay_quiet_on_noise():
    models = EarModels()
    models.load()
    ear = Ear(models)
    noise = np.random.default_rng(0).normal(0, 600, 16000 * 5).astype("<i2").tobytes()
    assert ear.feed(noise) == []
