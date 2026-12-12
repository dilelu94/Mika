"""Parameterized wake-word matching, trimming, and STT hallucination guards."""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional

from mika import config


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").lower())
    no_accents = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9ñ\s]", " ", no_accents)


def _edit_dist_le1(a: str, b: str) -> bool:
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        return sum(1 for x, y in zip(a, b) if x != y) == 1
    short, long_ = (a, b) if la < lb else (b, a)
    i = j = diffs = 0
    while i < len(short) and j < len(long_):
        if short[i] == long_[j]:
            i += 1
            j += 1
        else:
            diffs += 1
            if diffs > 1:
                return False
            j += 1
    return True


def matches_wake_word(text: str, wake_words: Iterable[str]) -> bool:
    """Return True if `text` contains any configured wake phrase (exact or 1-edit single word)."""
    norm_text = " ".join(_norm(text).split())
    if not norm_text:
        return False
    tokens = norm_text.split()
    for raw in wake_words:
        w = " ".join(_norm(raw).split())
        if not w:
            continue
        if " " in w:
            if re.search(rf"(?:^|\s){re.escape(w)}(?:\s|$)", norm_text):
                return True
        else:
            for tok in tokens:
                if tok == w or (len(w) >= 4 and len(tok) >= 4 and _edit_dist_le1(tok, w)):
                    return True
    return False


def trim_to_wake_word(text: str, wake_words: Iterable[str]) -> str:
    """Strip any leading chatter before the wake word while keeping the command after it."""
    if not text:
        return ""
    low = _norm(text)
    best_idx: Optional[int] = None
    for raw in wake_words:
        w = " ".join(_norm(raw).split())
        if not w:
            continue
        m = re.search(rf"\b{re.escape(w)}\b", low)
        if m and (best_idx is None or m.start() < best_idx):
            best_idx = m.start()
    if best_idx is None:
        return text.strip()
    return text[best_idx:].strip()


def is_stt_hallucination(text: str, audio_seconds: float) -> Optional[str]:
    """Return veto reason string if `text` looks like a cloud STT hallucination, else None."""
    clean = (text or "").strip()
    if not clean:
        return "empty"

    # MM:SS timestamp spam
    timestamps = re.findall(r"\b\d{1,2}:\d{2}\b", clean)
    if len(timestamps) >= config.STT_MAX_TIMESTAMPS:
        return f"timestamps({len(timestamps)})"

    words = clean.split()
    if audio_seconds > 0.5 and len(words) >= 8:
        wps = len(words) / audio_seconds
        if wps > config.STT_MAX_WORDS_PER_SECOND:
            return f"wps({wps:.1f})"

    # Consecutive repeated token/phrase hallucination
    low_words = [w.lower() for w in words]
    if len(low_words) >= config.STT_MAX_PHRASE_REPEATS:
        run = 1
        for i in range(1, len(low_words)):
            if low_words[i] == low_words[i - 1]:
                run += 1
                if run >= config.STT_MAX_PHRASE_REPEATS:
                    return f"repeat({low_words[i]}x{run})"
            else:
                run = 1

    return None
