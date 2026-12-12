"""ASMR local audio track discovery from `data/asmr/`."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Optional

from mika import config

_AUDIO_EXTS = {".mp3", ".ogg", ".opus", ".wav", ".flac", ".m4a"}


def list_tracks(asmr_dir: Optional[Path] = None) -> list[Path]:
    root = asmr_dir or config.ASMR_DIR
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if p.is_file() and p.suffix.lower() in _AUDIO_EXTS)


def pick_track(query: str = "", asmr_dir: Optional[Path] = None) -> Optional[Path]:
    tracks = list_tracks(asmr_dir)
    if not tracks:
        return None
    q = (query or "").strip().lower()
    if q:
        for t in tracks:
            if q in t.stem.lower():
                return t
    return random.choice(tracks)
