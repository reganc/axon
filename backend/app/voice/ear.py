"""ear.py — the always-on ear: wake word, end-of-speech, one clip per request.

The browser streams 16 kHz mono PCM; everything that decides *when* to listen
runs here, on this machine. (The first version used the browser's
SpeechRecognition as the wake-word spotter, which in Chrome sends the open
microphone to a Google service.)

- Wake word: openWakeWord's pretrained "hey jarvis", run directly on onnxruntime
  (the openwakeword package pulls in a tflite runtime this image can't install).
  Three small models: mel spectrogram -> speech embedding -> classifier.
- End of speech: the Silero VAD that ships with faster-whisper.

`EarModels` holds the shared, stateless ONNX sessions; an `Ear` is one
connection's state. `Ear.feed` is synchronous (about 2 ms per 80 ms of audio);
callers run it in a threadpool.
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import numpy as np

from ..config import Settings, get_settings

log = logging.getLogger("axon.voice.ear")

SAMPLE_RATE = 16_000
WAKE_CHUNK = 1280  # 80 ms, the step openWakeWord was trained on
VAD_CHUNK = 512  # 32 ms, fixed by Silero at 16 kHz
_VAD_CONTEXT = 64
_MEL_LOOKBACK = 480  # extra samples so each step yields exactly 8 mel frames
_MEL_WINDOW = 76
_FEATURES = 16  # embeddings the classifier looks at (~1.3 s)
_WARMUP_STEPS = 5  # ignore scores until the buffers hold real audio
_PRE_ROLL = 10  # VAD chunks (~320 ms) kept from before speech is detected

_MODELS = ("melspectrogram.onnx", "embedding_model.onnx", "hey_jarvis_v0.1.onnx")


@dataclass(frozen=True)
class EarEvent:
    kind: Literal["wake", "speech_start", "clip", "nothing_heard"]
    audio: np.ndarray | None = None  # float32 mono 16 kHz, for "clip"


class EarModels:
    """Shared ONNX sessions, loaded once (downloaded on first use)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._s = settings or get_settings()
        self._lock = threading.Lock()
        self._loaded = False

    @property
    def ready(self) -> bool:
        return self._loaded

    def load(self) -> None:
        with self._lock:
            if self._loaded:
                return
            import faster_whisper
            import onnxruntime as ort

            folder = Path(self._s.voice_model_dir) / "wake"
            folder.mkdir(parents=True, exist_ok=True)
            for name in _MODELS:
                self._download(folder / name)

            opts = ort.SessionOptions()
            opts.inter_op_num_threads = opts.intra_op_num_threads = 1
            opts.log_severity_level = 3

            def session(path: Path) -> ort.InferenceSession:
                return ort.InferenceSession(
                    str(path), sess_options=opts, providers=["CPUExecutionProvider"]
                )

            self.mel, self.embed, self.wake = (session(folder / n) for n in _MODELS)
            self.wake_input = self.wake.get_inputs()[0].name
            assets = Path(faster_whisper.__file__).parent / "assets"
            self.vad = session(next(assets.glob("silero_vad*.onnx")))
            self._loaded = True
            log.info("ear loaded (wake word + VAD)")

    def _download(self, path: Path) -> None:
        if path.exists() and path.stat().st_size > 0:
            return
        url = f"{self._s.wake_model_base_url.rstrip('/')}/{path.name}"
        log.info("downloading %s", url)
        r = httpx.get(url, follow_redirects=True, timeout=120)
        r.raise_for_status()
        tmp = path.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(path)


class _WakeSpotter:
    def __init__(self, models: EarModels) -> None:
        self._m = models
        self.reset()

    def reset(self) -> None:
        self._raw = np.zeros(_MEL_LOOKBACK, dtype=np.float32)
        self._mel = np.ones((_MEL_WINDOW, 32), dtype=np.float32)
        self._features: deque[np.ndarray] = deque(maxlen=_FEATURES)
        self._steps = 0

    def score(self, chunk: np.ndarray) -> float:
        """Probability that the wake word just ended. `chunk` is int16-scaled."""
        audio = np.concatenate([self._raw, chunk])
        self._raw = audio[-_MEL_LOOKBACK:]
        mel = self._m.mel.run(None, {"input": audio[None, :]})[0].squeeze() / 10 + 2
        self._mel = np.vstack([self._mel, mel])[-_MEL_WINDOW:]
        window = self._mel[None, :, :, None].astype(np.float32)
        embedding = self._m.embed.run(None, {"input_1": window})[0].reshape(-1)
        self._features.append(embedding)
        self._steps += 1
        if len(self._features) < _FEATURES or self._steps < _FEATURES + _WARMUP_STEPS:
            return 0.0
        x = np.stack(self._features)[None, :, :].astype(np.float32)
        return float(self._m.wake.run(None, {self._m.wake_input: x})[0].reshape(-1)[0])


class _SpeechGate:
    def __init__(self, models: EarModels) -> None:
        self._m = models
        self.reset()

    def reset(self) -> None:
        self._h = np.zeros((1, 1, 128), dtype=np.float32)
        self._c = np.zeros((1, 1, 128), dtype=np.float32)
        self._context = np.zeros(_VAD_CONTEXT, dtype=np.float32)

    def probability(self, chunk: np.ndarray) -> float:
        x = np.concatenate([self._context, chunk])[None, :]
        out, self._h, self._c = self._m.vad.run(
            None, {"input": x, "h": self._h, "c": self._c}
        )
        self._context = chunk[-_VAD_CONTEXT:]
        return float(out.reshape(-1)[0])


class Ear:
    """One connection's listening state.

    Waiting: only the wake word is scored and audio is dropped as it passes.
    Capturing (after the wake word, or `listen()`): audio is kept until the
    speaker stops, then handed back as one clip.
    """

    def __init__(self, models: EarModels, settings: Settings | None = None) -> None:
        self._s = settings or get_settings()
        self._spotter = _WakeSpotter(models)
        self._gate = _SpeechGate(models)
        self._wake_buf = np.empty(0, dtype=np.int16)
        self._vad_buf = np.empty(0, dtype=np.int16)
        self.wake_enabled = True
        self._capturing = False
        self._begin_wait()

    @property
    def capturing(self) -> bool:
        return self._capturing

    def _begin_wait(self) -> None:
        self._capturing = False
        self._clip: list[np.ndarray] = []
        self._spotter.reset()

    def listen(self) -> None:
        """Open the capture window now (mic button, or a follow-up)."""
        self._capturing = True
        self._clip = []
        self._pre: deque[np.ndarray] = deque(maxlen=_PRE_ROLL)
        self._vad_buf = np.empty(0, dtype=np.int16)
        self._gate.reset()
        self._speaking = False
        self._elapsed_ms = self._silence_ms = 0.0

    def cancel(self) -> None:
        self._begin_wait()

    def feed(self, pcm: bytes) -> list[EarEvent]:
        samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2")
        return self._capture(samples) if self._capturing else self._wait(samples)

    def _wait(self, samples: np.ndarray) -> list[EarEvent]:
        if not self.wake_enabled:
            return []
        self._wake_buf = np.concatenate([self._wake_buf, samples])
        while len(self._wake_buf) >= WAKE_CHUNK:
            chunk = self._wake_buf[:WAKE_CHUNK].astype(np.float32)
            self._wake_buf = self._wake_buf[WAKE_CHUNK:]
            if self._spotter.score(chunk) >= self._s.wake_threshold:
                rest, self._wake_buf = self._wake_buf, np.empty(0, dtype=np.int16)
                self.listen()
                # "Hey Jarvis, what's…" in one breath: keep what came right after.
                return [EarEvent("wake"), *self._capture(rest)]
        return []

    def _capture(self, samples: np.ndarray) -> list[EarEvent]:
        events: list[EarEvent] = []
        self._vad_buf = np.concatenate([self._vad_buf, samples])
        step_ms = VAD_CHUNK * 1000 / SAMPLE_RATE
        while len(self._vad_buf) >= VAD_CHUNK:
            chunk = self._vad_buf[:VAD_CHUNK].astype(np.float32) / 32768.0
            self._vad_buf = self._vad_buf[VAD_CHUNK:]
            self._elapsed_ms += step_ms
            voiced = self._gate.probability(chunk) >= self._s.vad_speech_probability
            if not self._speaking:
                self._pre.append(chunk)
                if voiced:
                    self._speaking = True
                    self._clip = list(self._pre)
                    events.append(EarEvent("speech_start"))
                elif self._elapsed_ms >= self._s.vad_no_speech_ms:
                    self._begin_wait()
                    return [*events, EarEvent("nothing_heard")]
                continue
            self._clip.append(chunk)
            self._silence_ms = 0.0 if voiced else self._silence_ms + step_ms
            if (
                self._silence_ms >= self._s.vad_silence_ms
                or len(self._clip) * step_ms >= self._s.ear_max_ms
            ):
                clip = np.concatenate(self._clip)
                self._begin_wait()
                return [*events, EarEvent("clip", clip)]
        return events
