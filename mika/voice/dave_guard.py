"""Keep broken DAVE (E2EE) audio out of the pipeline and recover from it.

Three failure modes seen in prod (``dave_audio_health``, Nov 2026):

- A frame that DAVE did not decrypt still carries ciphertext. Handing it to
  libopus decodes noise, so the wake model, the prebuffer and the STT capture
  all hear bursts of static. :func:`audio_payload` turns it into a lost packet
  instead (``None``), which voice_recv decodes with Opus packet-loss
  concealment: a smooth 20 ms gap.
- After libdave rejects an MLS Welcome/Commit, discord.py-self recovers by
  sending a fresh key package (``reinit_dave_session``). A rate limit meant to
  stop double reinits dropped that call, and the bot sat outside the MLS group
  decrypting nothing for hours. :class:`ReinitPacer` never drops a recovery
  reinit, it only spaces them so a rejection loop cannot spin.
- If decryption stays dead anyway, :class:`DecryptOutageWatch` notices
  (failures and not a single good packet for a while) so the watchdog can
  force a reinit itself.
"""
from __future__ import annotations

from typing import Optional

DAVE_MAGIC_MARKER = b"\xfa\xfa"


def is_dave_frame(raw) -> bool:
    """True if the payload ends with the DAVE trailer, i.e. it is E2EE ciphertext."""
    return bool(raw) and bytes(raw[-2:]) == DAVE_MAGIC_MARKER


def audio_payload(raw, decrypted: Optional[bytes]) -> Optional[bytes]:
    """What the Opus decoder should get for one audio packet.

    ``decrypted`` is DAVE's plaintext, or None when decryption did not happen
    or failed. Plain Opus (no DAVE trailer) passes through untouched; a DAVE
    frame that was not decrypted becomes None (packet loss) instead of noise.
    """
    if decrypted:
        return decrypted
    if is_dave_frame(raw):
        return None
    return raw


class ReinitPacer:
    """Decide when a ``reinit_dave_session`` call may run.

    Ordinary reinits that repeat within ``dedupe_seconds`` on the same, already
    ready channel are dropped: two key packages in a row make Discord build the
    Welcome for the first one, which libdave then rejects. Recovery reinits
    (``forced``) are never dropped; they wait until ``forced_spacing_seconds``
    passed since the previous recovery.
    """

    def __init__(self, dedupe_seconds: float = 2.0, forced_spacing_seconds: float = 3.0):
        self.dedupe_seconds = dedupe_seconds
        self.forced_spacing_seconds = forced_spacing_seconds
        self._last_ts: Optional[float] = None
        self._last_channel = None
        self._last_forced_ts: Optional[float] = None

    def plan(self, *, channel_id, session_ready: bool, forced: bool, now: float) -> Optional[float]:
        """Seconds to wait before running the reinit, or None to drop it.

        Call :meth:`ran` once the reinit actually starts."""
        if forced:
            if self._last_forced_ts is None:
                return 0.0
            return max(0.0, self._last_forced_ts + self.forced_spacing_seconds - now)
        if (
            channel_id is not None
            and channel_id == self._last_channel
            and session_ready
            and self._last_ts is not None
            and now - self._last_ts < self.dedupe_seconds
        ):
            return None
        return 0.0

    def ran(self, *, channel_id, forced: bool, now: float) -> None:
        self._last_ts = now
        self._last_channel = channel_id
        if forced:
            self._last_forced_ts = now


class DecryptOutageWatch:
    """Detect sustained total decrypt failure and rate-limit the self-heal.

    An outage is ``min_failures`` DAVE frames failing with no successful
    decrypt for ``outage_seconds``. Isolated failures (a good packet in
    between) never count. After a heal, the next one waits ``cooldown_seconds``.
    """

    def __init__(self, outage_seconds: float = 15.0, min_failures: int = 100, cooldown_seconds: float = 60.0):
        self.outage_seconds = outage_seconds
        self.min_failures = min_failures
        self.cooldown_seconds = cooldown_seconds
        self._fail_since: Optional[float] = None
        self._failures = 0
        self._last_heal: Optional[float] = None

    def record(self, *, decrypted_ok: bool, failed: bool, now: float) -> None:
        if decrypted_ok:
            self._fail_since = None
            self._failures = 0
        elif failed:
            if self._fail_since is None:
                self._fail_since = now
            self._failures += 1

    def should_heal(self, now: float) -> bool:
        if self._fail_since is None or self._failures < self.min_failures:
            return False
        if now - self._fail_since < self.outage_seconds:
            return False
        if self._last_heal is not None and now - self._last_heal < self.cooldown_seconds:
            return False
        return True

    def healed(self, now: float) -> None:
        """Start the cooldown and a fresh observation window."""
        self._last_heal = now
        self._fail_since = None
        self._failures = 0
