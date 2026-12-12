"""Dual-mode voice sink (`oww` + `vad_stt`) and rolling audio clip buffer."""

from __future__ import annotations

import asyncio
import audioop
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Coroutine, Optional

import numpy as np

from mika import config
from mika.brain.personas import PersonaManager, persona_manager
from mika.voice import wake_oww

log = logging.getLogger("mika.sinks")

try:
    import soxr  # type: ignore
except Exception:
    soxr = None

try:
    from discord.ext import voice_recv  # type: ignore

    _AudioSinkBase = voice_recv.AudioSink
except Exception:
    _AudioSinkBase = object


def _pcm48_stereo_to_16k_mono(pcm: bytes) -> bytes:
    """Convert Discord 48 kHz stereo 16-bit PCM to 16 kHz mono with headroom attenuation."""
    mono48 = audioop.tomono(pcm, 2, 0.5, 0.5)
    if config.HEADROOM_FACTOR < 0.999:
        mono48 = audioop.mul(mono48, 2, config.HEADROOM_FACTOR)
    if soxr is not None:
        arr = np.frombuffer(mono48, dtype=np.int16).astype(np.float32) / 32768.0
        res = soxr.resample(arr, 48000, 16000)
        return np.clip(res * 32767.0, -32768, 32767).astype(np.int16).tobytes()
    mono16, _ = audioop.ratecv(mono48, 2, 1, 48000, 16000, None)
    return mono16


def capture_has_sufficient_voice(pcm_16k: bytes, rms_threshold: int = 200) -> bool:
    """Require >= 15% of 20 ms frames above `rms_threshold` to avoid silence STT calls."""
    frame_bytes = 640  # 20ms @ 16kHz 16-bit mono
    total = len(pcm_16k) // frame_bytes
    if total == 0:
        return False
    voiced = 0
    for i in range(total):
        chunk = pcm_16k[i * frame_bytes : (i + 1) * frame_bytes]
        if audioop.rms(chunk, 2) >= rms_threshold:
            voiced += 1
    return (voiced / total) >= 0.15


class RollingAudioBuffer:
    """Keeps the last N seconds of mixed 16 kHz PCM for `/clip`."""

    def __init__(self, max_seconds: int = 120) -> None:
        self._max_bytes = max_seconds * 16000 * 2
        self._chunks: deque[tuple[float, bytes]] = deque()
        self._size = 0

    def push(self, pcm_16k: bytes) -> None:
        now = time.monotonic()
        self._chunks.append((now, pcm_16k))
        self._size += len(pcm_16k)
        while self._size > self._max_bytes and self._chunks:
            _, old = self._chunks.popleft()
            self._size -= len(old)

    def get_last(self, seconds: float) -> bytes:
        cutoff = time.monotonic() - max(1.0, seconds)
        return b"".join(data for ts, data in self._chunks if ts >= cutoff)


@dataclass
class _SpeakerState:
    prebuf: deque[bytes] = field(default_factory=lambda: deque(maxlen=75))
    capturing: bool = False
    capture_buf: bytearray = field(default_factory=bytearray)
    capture_started: float = 0.0
    last_voice_ts: float = 0.0
    oww_detector: Optional[Any] = None
    via_oww: bool = False


class CompanionVoiceSink(_AudioSinkBase):  # type: ignore[misc]
    """Per-speaker voice capture supporting both `oww` (.onnx) and `vad_stt` modes."""

    def __init__(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        on_utterance: Callable[[int, str, bytes, bool], Coroutine[Any, Any, None]],
        personas: Optional[PersonaManager] = None,
        rolling_buffer: Optional[RollingAudioBuffer] = None,
    ) -> None:
        super().__init__()
        self._loop = loop
        self._on_utterance = on_utterance
        self._personas = personas or persona_manager
        self._rolling = rolling_buffer
        self._speakers: dict[int, _SpeakerState] = {}
        self._oww_models_cache: dict[str, Any] = {}
        self.oww_threshold: float = config.WAKE_OWW_THRESHOLD
        self.wake_enabled: bool = True

    def wants_opus(self) -> bool:
        return False

    def _active_wake_mode(self) -> str:
        persona = self._personas.active
        mode = config.WAKE_MODE
        if mode == "oww":
            return "oww" if (persona.wake_onnx_path and os.path.isfile(persona.wake_onnx_path)) else "vad_stt"
        if mode == "vad_stt":
            return "vad_stt"
        # auto: use oww if active persona has an ONNX model, else vad_stt
        if persona.wake_onnx_path and os.path.isfile(persona.wake_onnx_path):
            return "oww"
        return "vad_stt"

    def _get_oww_models(self, onnx_path: str) -> Optional[Any]:
        if onnx_path in self._oww_models_cache:
            return self._oww_models_cache[onnx_path]
        try:
            assets_dir = os.path.dirname(onnx_path)
            models = wake_oww.WakeModels(
                melspec_path=os.path.join(assets_dir, "melspectrogram.onnx"),
                embedding_path=os.path.join(assets_dir, "embedding_model.onnx"),
                wake_path=onnx_path,
            )
            self._oww_models_cache[onnx_path] = models
            return models
        except Exception as e:
            log.warning("Failed to load openWakeWord models from %s: %s", onnx_path, e)
            self._oww_models_cache[onnx_path] = None
            return None

    def write(self, user: Any, data: Any) -> None:
        if user is None or getattr(user, "bot", False):
            return
        uid = int(user.id)
        if uid in config.IGNORE_USER_IDS:
            return
        pcm = getattr(data, "pcm", None)
        if not pcm:
            return

        pcm16 = _pcm48_stereo_to_16k_mono(pcm)
        if self._rolling is not None:
            self._rolling.push(pcm16)

        if not self.wake_enabled:
            return

        st = self._speakers.setdefault(uid, _SpeakerState())
        now = time.monotonic()
        rms = audioop.rms(pcm16, 2)
        is_voiced = rms >= config.SILENCE_RMS_THRESHOLD

        if not st.capturing:
            st.prebuf.append(pcm16)
            mode = self._active_wake_mode()
            if mode == "oww":
                onnx_path = self._personas.active.wake_onnx_path
                models = self._get_oww_models(onnx_path)
                if models is not None:
                    if st.oww_detector is None:
                        st.oww_detector = wake_oww.WakeDetector(models)
                    score = st.oww_detector.feed(np.frombuffer(pcm16, dtype=np.int16))
                    if score >= self.oww_threshold:
                        st.capturing = True
                        st.via_oww = True
                        st.capture_started = now
                        st.last_voice_ts = now
                        st.capture_buf = bytearray(b"".join(st.prebuf))
                        st.oww_detector.reset()
                        return
            else:
                # vad_stt mode: start capturing as soon as user speaks clearly
                if rms >= max(config.SILENCE_RMS_THRESHOLD * 2, 220):
                    st.capturing = True
                    st.via_oww = False
                    st.capture_started = now
                    st.last_voice_ts = now
                    st.capture_buf = bytearray(b"".join(st.prebuf))
                    return
        else:
            st.capture_buf.extend(pcm16)
            if is_voiced:
                st.last_voice_ts = now

            elapsed = now - st.capture_started
            silence_dur = now - st.last_voice_ts
            silence_limit = (
                config.WAKE_WORD_COMMAND_WAIT_SECONDS
                if (st.via_oww and elapsed < 2.2)
                else config.WAKE_WORD_SILENCE_FINAL_SECONDS
            )
            if elapsed >= config.WAKE_WORD_MAX_SECONDS or silence_dur >= silence_limit:
                audio_bytes = bytes(st.capture_buf)
                via_oww = st.via_oww
                st.capturing = False
                st.capture_buf.clear()
                st.prebuf.clear()
                if capture_has_sufficient_voice(audio_bytes):
                    speaker_name = getattr(user, "display_name", str(uid))
                    asyncio.run_coroutine_threadsafe(
                        self._on_utterance(uid, speaker_name, audio_bytes, via_oww),
                        self._loop,
                    )

    def cleanup(self) -> None:
        self._speakers.clear()
