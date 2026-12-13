"""Dynamic camera background discovery and occasion/special-day auto-selection."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from mika import config
from mika.brain.moods import get_active_super_special_day, now_local

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

BACKGROUNDS_DIR = config.ASSETS_DIR / "camera" / "backgrounds"

# Mapping from 1% Super Special Days to background stem
SPECIAL_DAY_BACKGROUNDS: dict[str, str] = {
    "super_dormir": "cozy_sleepy",
    "super_dramatica": "drama_stage",
    "super_competitiva": "cyberpunk_neon",
    "super_inspirada": "sunset_rooftop",
}

# Mapping from weekday (0=Mon .. 6=Sun) evening/special vibe overrides
WEEKDAY_EVENING_BACKGROUNDS: dict[int, str] = {
    4: "cyberpunk_neon",  # Friday night
    5: "cyberpunk_neon",  # Saturday night
    6: "rainy_window",    # Sunday reflective night
}

OCCASION_LABELS: dict[str, str] = {
    "auto": "Automático (según hora y día especial)",
    "bedroom_night": "Cuarto nocturno LED",
    "morning_cafe": "Café soleado de mañana",
    "sunset_rooftop": "Atardecer en terraza",
    "rainy_window": "Ventana lluviosa chill",
    "cyberpunk_neon": "Arcade / Neón Cyberpunk",
    "drama_stage": "Escenario dramático + Sakura",
    "cozy_sleepy": "Noche estrellada / Sueño",
    "gradient": "Degradado oscuro",
}


def list_backgrounds(bg_dir: Optional[Path] = None) -> list[dict[str, str]]:
    """Discover all image files in `assets/camera/backgrounds/` plus built-in dynamic presets."""
    root = bg_dir or BACKGROUNDS_DIR
    items: list[dict[str, str]] = [
        {"id": "auto", "label": OCCASION_LABELS["auto"], "type": "preset", "path": ""},
        {"id": "gradient", "label": OCCASION_LABELS["gradient"], "type": "preset", "path": ""},
    ]
    if root.is_dir():
        for p in sorted(root.iterdir()):
            if p.is_file() and p.suffix.lower() in _IMAGE_EXTS:
                stem = p.stem
                items.append(
                    {
                        "id": stem,
                        "label": OCCASION_LABELS.get(stem, stem.replace("_", " ").title()),
                        "type": "image",
                        "filename": p.name,
                        "path": str(p),
                    }
                )
    return items


def pick_occasion_background(
    dt: Optional[datetime] = None,
    *,
    emotion: Optional[str] = None,
    bg_dir: Optional[Path] = None,
) -> str:
    """Choose the best background file path for the current special day, weekday, and time of day."""
    root = bg_dir or BACKGROUNDS_DIR
    dt = dt or now_local()

    def _find_stem(stem: str) -> Optional[str]:
        if not root.is_dir():
            return None
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            cand = root / f"{stem}{ext}"
            if cand.is_file():
                return str(cand)
        return None

    # 1. Super Special Day takes highest priority
    rare = get_active_super_special_day(dt)
    if rare:
        stem = SPECIAL_DAY_BACKGROUNDS.get(rare[0])
        if stem and (hit := _find_stem(stem)):
            return hit

    # 2. Optional strong emotion override (e.g. rainy window on triste)
    if emotion == "triste":
        if hit := _find_stem("rainy_window"):
            return hit

    hour = dt.hour
    weekday = dt.weekday()

    # 3. Late night / sleepy hours (default 02:00 - 05:59)
    if config.SLEEP_START_HOUR <= hour < config.MORNING_START_HOUR:
        if hit := _find_stem("cozy_sleepy"):
            return hit

    # 4. Morning (default 06:00 - 12:59)
    if config.MORNING_START_HOUR <= hour < 13:
        if hit := _find_stem("morning_cafe"):
            return hit

    # 5. Golden hour sunset (default 17:00 - 20:59)
    if config.SUNSET_START_HOUR <= hour < config.NIGHT_START_HOUR:
        if hit := _find_stem("sunset_rooftop"):
            return hit

    # 6. Evening/Night (default 21:00 - 01:59): weekend party or cozy bedroom
    if hour >= config.NIGHT_START_HOUR or hour < config.SLEEP_START_HOUR:
        wk_stem = WEEKDAY_EVENING_BACKGROUNDS.get(weekday)
        if wk_stem and (hit := _find_stem(wk_stem)):
            return hit
        if hit := _find_stem("bedroom_night"):
            return hit

    # 7. Afternoon default
    for fallback_stem in ("bedroom_night", "morning_cafe", "sunset_rooftop"):
        if hit := _find_stem(fallback_stem):
            return hit
    return "gradient"


def resolve_background_spec(
    spec: str,
    *,
    dt: Optional[datetime] = None,
    emotion: Optional[str] = None,
    bg_dir: Optional[Path] = None,
) -> str:
    """Resolve 'auto', short stem ('cyberpunk_neon'), filename, path, '#hex', or 'gradient'."""
    clean = (spec or "").strip()
    if not clean or clean.lower() == "auto":
        return pick_occasion_background(dt=dt, emotion=emotion, bg_dir=bg_dir)
    if clean.startswith("#") or clean.lower() == "gradient":
        return clean

    root = bg_dir or BACKGROUNDS_DIR
    if Path(clean).is_file():
        return clean
    if root.is_dir():
        direct = root / clean
        if direct.is_file():
            return str(direct)
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            cand = root / f"{clean}{ext}"
            if cand.is_file():
                return str(cand)
    return clean
