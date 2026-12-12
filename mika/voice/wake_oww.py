"""Streaming "che indio" wake-word detector (openWakeWord-style, onnxruntime only).

Pipeline per 80 ms of 16 kHz audio, identical to openWakeWord's streaming path:

1. ``melspectrogram.onnx`` on the new 1280 samples (+480 samples of overlap),
   transformed with ``x / 10 + 2``.
2. ``embedding_model.onnx`` (Google speech_embedding) on the last 76 mel frames,
   giving one 96-dim feature vector every 80 ms.
3. A small custom head (``che_indio.onnx``) scores the last 16 feature vectors
   (~1.3 s of audio) and returns a probability that "che indio" just ended.

The feature models are shared, frozen and generic. Only the head is ours: it is
trained on synthetic Spanish voices plus recordings of the group (see
``docs/wake-word.md``). The ONNX sessions are shared across speakers; each
speaker keeps a ``WakeDetector`` with its own small buffers, so cost scales with
the number of people talking, not with the number of people in the channel.

Unlike the VOSK grammar it replaced, the detector fires as soon as the phrase ends, so a
wake word at the start of a long sentence is not lost, and audio that does not
sound like "che indio" scores near zero instead of being forced onto the
closest grammar entry.
"""
from __future__ import annotations

import os
import threading
from typing import Optional

import numpy as np

CHUNK = 1280  # 80 ms @ 16 kHz, the openWakeWord step
_MEL_OVERLAP = 480  # 3 extra hops so the new chunk yields 8 complete mel frames
_MEL_WINDOW = 76  # mel frames per embedding
_FEATURES = 16  # embeddings per head inference (~1.28 s)
_WARMUP_STEPS = _FEATURES  # steps until the 1.3 s window holds no initial padding
_PRIME_SECONDS = 1.5  # silence a reset starts from (> _WARMUP_STEPS * 80 ms)

_ASSET_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "wakeword")


class WakeModels:
    """The three ONNX sessions, loaded once and shared by every speaker."""

    def __init__(self, head_path: str, asset_dir: str = _ASSET_DIR, threads: int = 1):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        prov = ["CPUExecutionProvider"]
        self.mel = ort.InferenceSession(os.path.join(asset_dir, "melspectrogram.onnx"), opts, providers=prov)
        self.emb = ort.InferenceSession(os.path.join(asset_dir, "embedding_model.onnx"), opts, providers=prov)
        self.head = ort.InferenceSession(head_path, opts, providers=prov)
        self._mel_in = self.mel.get_inputs()[0].name
        self._emb_in = self.emb.get_inputs()[0].name
        self._head_in = self.head.get_inputs()[0].name
        self._silent_state = None

    def silent_state(self):
        """Buffers of a detector that just heard ``_PRIME_SECONDS`` of silence.
        Computed once; every reset copies it instead of paying the warm-up."""
        if self._silent_state is None:
            det = WakeDetector.__new__(WakeDetector)
            det._m = self
            det._blank()
            det.feed(np.zeros(int(16000 * _PRIME_SECONDS), np.int16).tobytes())
            self._silent_state = (det._tail, det._mel, det._feat)
        return self._silent_state

    def melspec(self, samples: np.ndarray) -> np.ndarray:
        out = self.mel.run(None, {self._mel_in: samples.astype(np.float32)[None, :]})[0]
        return np.squeeze(out) / 10.0 + 2.0

    def embed(self, mel_window: np.ndarray) -> np.ndarray:
        x = mel_window.astype(np.float32)[None, :, :, None]
        return self.emb.run(None, {self._emb_in: x})[0].reshape(-1)

    def score(self, features: np.ndarray) -> float:
        return float(self.head.run(None, {self._head_in: features.astype(np.float32)[None]})[0].reshape(-1)[0])


class WakeDetector:
    """Per-speaker streaming state. Feed 16 kHz mono int16 PCM bytes of any size."""

    def __init__(self, models: WakeModels):
        self._m = models
        self.reset()

    best_window: Optional[np.ndarray] = None  # (16, 96) the head scored at ``feed``'s best step

    def reset(self) -> None:
        """Start over as if the speaker had been silent until now.

        Discord sends nothing while someone is quiet, so after a gap the next
        packet is usually the start of the phrase. Starting from blank buffers
        would need a 1.3 s warm-up before scoring and miss a "che indio" said
        right away; starting from the silent state scores from the first step.
        """
        tail, mel, feat = self._m.silent_state()
        self._pending = np.zeros(0, np.int16)
        self._tail, self._mel, self._feat = tail.copy(), mel.copy(), feat.copy()
        self._steps = _WARMUP_STEPS

    def _blank(self) -> None:
        self._pending = np.zeros(0, np.int16)
        self._tail = np.zeros(_MEL_OVERLAP, np.int16)
        self._mel = np.ones((_MEL_WINDOW, 32), np.float32)
        self._feat = np.zeros((_FEATURES, 96), np.float32)
        self._steps = 0

    def feed(self, pcm16: bytes) -> Optional[float]:
        """Return the highest score of the 80 ms steps completed by this chunk,
        or None when no step completed (or the detector is still warming up).
        ``best_window`` holds the embedding window of that best step."""
        x = np.frombuffer(pcm16, dtype=np.int16)
        self._pending = np.concatenate([self._pending, x]) if self._pending.size else x
        best: Optional[float] = None
        self.best_window = None
        while self._pending.size >= CHUNK:
            chunk, self._pending = self._pending[:CHUNK], self._pending[CHUNK:]
            raw = np.concatenate([self._tail, chunk])
            self._tail = raw[-_MEL_OVERLAP:]
            self._mel = np.vstack([self._mel, self._m.melspec(raw.astype(np.float32))])[-(_MEL_WINDOW + 16):]
            emb = self._m.embed(self._mel[-_MEL_WINDOW:])
            self._feat = np.vstack([self._feat[1:], emb])
            self._steps += 1
            if self._steps <= _WARMUP_STEPS:
                continue
            s = self._m.score(self._feat)
            if best is None or s > best:
                best = s
                # `_feat` is rebound (not mutated) every step, so keeping the
                # reference is free: the second-stage verifier reads this.
                self.best_window = self._feat
        return best


_models: Optional[WakeModels] = None
_models_lock = threading.Lock()
_models_failed = False


def get_models(head_path: str) -> Optional[WakeModels]:
    """Lazy, process-wide model load. Returns None (and stays None) if loading
    fails, so the caller can fall back to the TranscriberSink."""
    global _models, _models_failed
    if _models is not None or _models_failed:
        return _models
    with _models_lock:
        if _models is None and not _models_failed:
            try:
                _models = WakeModels(head_path)
            except Exception:
                _models_failed = True
                raise
    return _models
