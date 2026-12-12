"""RTCP feedback packets that voice_recv mistakes for RTP.

``voice_recv.rtp.is_rtcp`` only recognises RTCP payload types 200-204. With
the camera on (we send video), Discord also sends RTCP *feedback* to the voice
socket about once a second: RTPFB 205 (NACK / transport-cc), PSFB 206
(PLI / FIR / REMB) and XR 207. Those fall through to ``decode_rtp`` (byte 1 is
read as marker+PT 77/78/79), get "decrypted" as audio with the wrong header
and AAD, and raise ``CryptoError`` -> ``ERROR CryptoError decoding packet
data`` in the journal every second. Nothing consumes them (the player emits an
IDR every second, which already covers PLI), so they are dropped before
voice_recv sees them.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

RTCP_FEEDBACK_TYPES = frozenset({205, 206, 207})


def is_rtcp_feedback(data: bytes) -> bool:
    """True for RTCP RTPFB/PSFB/XR packets (never a legitimate RTP audio/video)."""
    return len(data) >= 8 and data[1] in RTCP_FEEDBACK_TYPES


class FeedbackDropLog:
    """Counts dropped feedback; says when a (rate-limited) log line is due."""

    def __init__(self, interval: float = 300.0, clock: Callable[[], float] = time.monotonic):
        self.interval = interval
        self._clock = clock
        self.dropped = 0
        self._reported = 0
        self._last: Optional[float] = None

    def note(self, data: bytes) -> Optional[str]:
        """Register one drop; return a log message when one is due, else None."""
        self.dropped += 1
        now = self._clock()
        if self._last is not None and now - self._last < self.interval:
            return None
        self._last = now
        n, self._reported = self.dropped - self._reported, self.dropped
        return (
            f"[VOICE-RTCP] dropped {n} RTCP feedback packet(s) (PT={data[1]} "
            f"fmt={data[0] & 0x1F} len={len(data)}); voice_recv can't parse them"
        )


_drop_log = FeedbackDropLog()


def drop_feedback(packet_data: bytes, log, state: Optional[FeedbackDropLog] = None) -> bool:
    """Reader-callback guard: True if ``packet_data`` was RTCP feedback and must
    be skipped (the caller returns without handing it to voice_recv)."""
    if not is_rtcp_feedback(packet_data):
        return False
    msg = (state or _drop_log).note(packet_data)
    if msg:
        log.info(msg)
    return True
