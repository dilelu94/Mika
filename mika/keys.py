"""Sticky rotating API key pools for LLM and STT providers, configured via `.env`."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Optional

from mika import config

log = logging.getLogger("mika.keys")


class KeyPool:
    """Thread-safe sticky key pool with per-key 429 cooldowns.

    Stays on the same key while healthy so Gemini's per-key implicit prompt
    cache keeps hitting the stable system+tools prefix.
    """

    def __init__(
        self,
        name: str,
        env_keys: list[str],
        file_path: str = "",
        cooldown_seconds: float = 65.0,
    ) -> None:
        self.name = name
        self._file_path = file_path
        self._cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        self._keys: list[str] = []
        self._cooldowns: dict[str, float] = {}
        self._sticky_idx: int = 0
        self.reload(env_keys)

    def reload(self, env_keys: Optional[list[str]] = None) -> None:
        loaded: list[str] = []
        for k in (env_keys or []):
            k = k.strip()
            if k and k not in loaded:
                loaded.append(k)
        if self._file_path and os.path.isfile(self._file_path):
            try:
                raw = json.loads(Path(self._file_path).read_text(encoding="utf-8"))
                items = raw.get("keys", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                for item in items:
                    k = (item.get("key") if isinstance(item, dict) else str(item)).strip()
                    if k and k not in loaded:
                        loaded.append(k)
            except Exception as e:
                log.warning("[%s] Failed to load keys from %s: %s", self.name, self._file_path, e)
        with self._lock:
            self._keys = loaded
            if self._sticky_idx >= len(self._keys):
                self._sticky_idx = 0

    def count(self) -> int:
        with self._lock:
            return len(self._keys)

    def add_key(self, key: str) -> bool:
        key = (key or "").strip()
        if not key:
            return False
        with self._lock:
            if key in self._keys:
                return False
            self._keys.append(key)
        return True

    def get_key(self) -> Optional[str]:
        now = time.monotonic()
        with self._lock:
            if not self._keys:
                return None
            n = len(self._keys)
            for offset in range(n):
                idx = (self._sticky_idx + offset) % n
                k = self._keys[idx]
                if self._cooldowns.get(k, 0.0) <= now:
                    self._sticky_idx = idx
                    return k
            # All keys cooling down: pick the one whose cooldown expires earliest
            best_idx = min(range(n), key=lambda i: self._cooldowns.get(self._keys[i], 0.0))
            self._sticky_idx = best_idx
            return self._keys[best_idx]

    def mark_rate_limited(self, key: str, seconds: Optional[float] = None) -> None:
        dur = self._cooldown_seconds if seconds is None else seconds
        with self._lock:
            self._cooldowns[key] = time.monotonic() + dur
            if self._keys and self._keys[self._sticky_idx] == key:
                self._sticky_idx = (self._sticky_idx + 1) % len(self._keys)
        log.warning("[%s] Key rate-limited for %.0fs, rotating.", self.name, dur)

    def mark_invalid(self, key: str) -> None:
        with self._lock:
            if key in self._keys:
                self._keys.remove(key)
                self._cooldowns.pop(key, None)
                if self._keys:
                    self._sticky_idx %= len(self._keys)
                else:
                    self._sticky_idx = 0
        log.warning("[%s] Removed invalid key from active pool.", self.name)


gemini_pool = KeyPool("gemini", config.GEMINI_API_KEYS, config.GEMINI_KEYS_FILE)
llm_pool = KeyPool("llm", config.LLM_API_KEYS or config.GEMINI_API_KEYS, config.GEMINI_KEYS_FILE)
stt_pool = KeyPool("stt", config.STT_API_KEYS or config.LLM_API_KEYS or config.GEMINI_API_KEYS, config.GEMINI_KEYS_FILE)
