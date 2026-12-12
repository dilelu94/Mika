"""Low-noise DAVE audio health metrics for the userbot.

Every incoming voice packet goes through the DAVE decrypt wrapper in
``bot.py``. Logging per packet floods PostHog, and the old ``[DAVE-STATS]``
INFO line never ships (only WARN+ does), so decrypt failures were invisible:
``DaveSession.decrypt`` returns the ciphertext unchanged on failure, which is
then decoded by libopus into the loud bursts heard in clips.

This module only counts in memory (a dict update per packet) and produces one
compact summary per window. The caller ships that summary as a single
analytics event, so a healthy hour costs ~12 events and zero log lines.

Packet outcomes:

- ``ok``: DAVE decrypted the frame.
- ``plain``: no DAVE trailer, the frame is plain Opus (passthrough).
- ``failed``: the frame carries the DAVE trailer (``0xFAFA``) but was not
  decrypted, so ciphertext reached the Opus decoder. Split by reason:
  ``not_ready`` (no ready session), ``no_uid`` (SSRC not mapped to a user),
  ``decrypt_failed`` (session ready and user known, decrypt still failed).

Failure *streaks* (consecutive failed packets of one user) tell isolated
glitches apart from long broken stretches, which need different fixes.
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

DAVE_MAGIC_MARKER = b"\xfa\xfa"

OK = "ok"
PLAIN = "plain"
FAIL_NOT_READY = "not_ready"
FAIL_NO_UID = "no_uid"
FAIL_DECRYPT = "decrypt_failed"
FAIL_REASONS = (FAIL_NOT_READY, FAIL_NO_UID, FAIL_DECRYPT)

# Detail rows are only kept for users with failures, capped so one event
# stays small even in a crowded channel.
MAX_USER_ROWS = 25

PACKET_SECONDS = 0.02  # one Opus packet = 20 ms


def classify_audio_packet(
    raw: bytes,
    *,
    decrypted_ok: bool,
    dave_ready: bool,
    uid: Optional[int],
) -> str:
    """Return the outcome for one audio packet after the decrypt attempt."""
    if decrypted_ok:
        return OK
    if not raw or not bytes(raw[-2:]) == DAVE_MAGIC_MARKER:
        return PLAIN
    if not dave_ready:
        return FAIL_NOT_READY
    if not uid:
        return FAIL_NO_UID
    return FAIL_DECRYPT


class _UserWindow:
    __slots__ = ("counts", "streak", "streaks", "max_streak")

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}
        self.streak = 0  # current run of consecutive failed packets
        self.streaks = 0  # finished runs in this window
        self.max_streak = 0

    def close_streak(self) -> None:
        if self.streak:
            self.streaks += 1
            self.max_streak = max(self.max_streak, self.streak)
            self.streak = 0


class DaveAudioMetrics:
    """Thread-safe per-user packet counters with a periodic summary."""

    def __init__(
        self,
        interval_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.interval = max(1.0, float(interval_seconds))
        self._clock = clock
        self._lock = threading.Lock()
        self._users: dict[Optional[int], _UserWindow] = {}
        self._window_start = clock()

    def record(self, user_id: Optional[int], outcome: str) -> None:
        with self._lock:
            w = self._users.get(user_id)
            if w is None:
                w = self._users[user_id] = _UserWindow()
            w.counts[outcome] = w.counts.get(outcome, 0) + 1
            if outcome in FAIL_REASONS:
                w.streak += 1
            else:
                w.close_streak()

    def flush_if_due(self) -> Optional[dict]:
        """Return the window summary and start a new window once
        ``interval_seconds`` elapsed; otherwise None. Also None for windows
        without packets, so an empty channel emits nothing."""
        now = self._clock()
        if now - self._window_start < self.interval:
            return None
        with self._lock:
            users, self._users = self._users, {}
            started, self._window_start = self._window_start, now
        if not users:
            return None
        return _summarize(users, now - started)


def _summarize(users: dict, window_seconds: float) -> dict:
    totals = {k: 0 for k in (OK, PLAIN, *FAIL_REASONS)}
    rows = []
    for uid, w in users.items():
        w.close_streak()
        for k, v in w.counts.items():
            totals[k] = totals.get(k, 0) + v
        failed = sum(w.counts.get(r, 0) for r in FAIL_REASONS)
        if not failed:
            continue
        packets = sum(w.counts.values())
        rows.append({
            "user_id": str(uid) if uid else None,
            "packets": packets,
            "failed": failed,
            "fail_rate": round(failed / packets, 4),
            **{f"failed_{r}": w.counts.get(r, 0) for r in FAIL_REASONS},
            "failure_streaks": w.streaks,
            "longest_streak_ms": int(w.max_streak * PACKET_SECONDS * 1000),
        })
    rows.sort(key=lambda r: r["failed"], reverse=True)
    packets = sum(totals.values())
    failed = sum(totals[r] for r in FAIL_REASONS)
    return {
        "window_seconds": round(window_seconds, 1),
        "packets": packets,
        "packets_ok": totals[OK],
        "packets_plain": totals[PLAIN],
        "packets_failed": failed,
        **{f"packets_failed_{r}": totals[r] for r in FAIL_REASONS},
        "fail_rate": round(failed / packets, 4) if packets else 0.0,
        "users_seen": len(users),
        "users_with_failures": len(rows),
        "users": rows[:MAX_USER_ROWS],
    }
