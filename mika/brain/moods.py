"""Temporal awareness, weekly moods, and deterministic 1% Super Special Days shuffle bag."""

from __future__ import annotations

import hashlib
import json
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from mika import config

WEEKLY_MOODS: dict[int, tuple[str, str]] = {
    0: ("lunes_paja", "Es lunes y estás con un poco de fiaca de arrancar la semana, pero le ponés onda."),
    1: ("martes_tranqui", "Martes tranquilo, buena energía para charlar y boludear."),
    2: ("miercoles_curiosa", "Mitad de semana, estás especialmente curiosa y charlatana."),
    3: ("jueves_manija", "Jueves con vibra pre-finde, más juguetona e irónica."),
    4: ("viernes_arriba", "Viernes a la noche/tarde: arriba, animada y con ganas de ver algo o jugar."),
    5: ("sabado_chill", "Sábado chill, relajada y con humor rápido."),
    6: ("domingo_reflexiva", "Domingo tranqui, un poco melancólica/reflexiva pero cálida."),
}

# Deterministic 1% cyclic shuffle bag — no independent random rolls.
SUPER_SPECIAL_DAYS: tuple[tuple[str, str], ...] = (
    ("super_inspirada", "Hoy estás inusualmente filosófica y tirás reflexiones profundas de la nada."),
    ("super_dramatica", "Hoy todo te parece un capítulo dramático de anime, con exageraciones graciosas."),
    ("super_dormir", "Hoy te agarra sueño temprano: si es madrugada (01:00-02:00) te despedís y te vas a dormir."),
    ("super_competitiva", "Hoy estás súper competitiva y querés ganar cualquier debate o trivia."),
)

_DAYS_ES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_MONTHS_ES = (
    "",
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
)


def now_local() -> datetime:
    try:
        tz = ZoneInfo(config.TIMEZONE)
    except Exception:
        tz = ZoneInfo("America/Argentina/Buenos_Aires")
    return datetime.now(tz)


def format_datetime_block() -> str:
    dt = now_local()
    lang = (config.LANGUAGE or "es").lower()
    if lang.startswith("en"):
        base = f"[CURRENT DATE AND TIME: {dt.strftime('%A, %B %d, %Y, %H:%M')} ({config.TIMEZONE})]"
        return base + "\n[RESPONSE LANGUAGE: Always reply in English unless the user explicitly asks for another language.]"
    day_name = _DAYS_ES[dt.weekday()]
    month_name = _MONTHS_ES[dt.month]
    base = f"[FECHA Y HORA ACTUAL: {day_name} {dt.day} de {month_name} de {dt.year}, {dt.strftime('%H:%M')} ({config.TIMEZONE})]"
    if not lang.startswith("es"):
        return base + f"\n[IDIOMA / LANGUAGE: Respond in language '{config.LANGUAGE}' unless the user asks otherwise.]"
    return base


def get_active_super_special_day(dt: Optional[datetime] = None) -> Optional[tuple[str, str]]:
    """Deterministic 1% rare day using a cyclic shuffle bag (at most 1 per date)."""
    dt = dt or now_local()
    day_ordinal = dt.date().toordinal()
    # 1 in 100 days triggers a rare day deterministically
    digest = hashlib.sha256(f"mika-ssd-{day_ordinal}".encode()).digest()
    if int.from_bytes(digest[:2], "big") % 100 != 0:
        return None
    n = len(SUPER_SPECIAL_DAYS)
    cycle = day_ordinal // (100 * n)
    slot = (day_ordinal // 100) % n
    bag = list(SUPER_SPECIAL_DAYS)
    random.Random(f"mika-bag-{cycle}").shuffle(bag)
    return bag[slot]


def get_mood_block(dt: Optional[datetime] = None) -> str:
    dt = dt or now_local()
    rare = get_active_super_special_day(dt)
    if rare:
        return f"[DÍA ESPECIAL ({rare[0]}): {rare[1]}]"
    mood_id, desc = WEEKLY_MOODS[dt.weekday()]
    return f"[HUMOR DEL DÍA ({mood_id}): {desc}]"


class SleepState:
    """Persists temporary sleep mode (e.g. from `super_dormir`)."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or (config.STATE_DIR / "sleep.json")

    def is_sleeping(self) -> bool:
        if not self.path.is_file():
            return False
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return float(data.get("until", 0.0)) > time.time()
        except Exception:
            return False

    def start_sleep(self, duration_seconds: float = 6 * 3600) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"until": time.time() + duration_seconds}), encoding="utf-8"
        )

    def wake_up(self) -> None:
        if self.path.is_file():
            self.path.unlink(missing_ok=True)


sleep_state = SleepState()
