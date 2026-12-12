"""Proactive voice memory-question planner backed by MemoryStore."""

from __future__ import annotations

import random
from typing import Optional

from mika.brain.memory import MemoryStore

MEMORY_QUESTIONS: tuple[tuple[str, str, str], ...] = (
    ("comida_fav", "comida", "¿Cuál es tu comida favorita que nunca te falla?"),
    ("musica", "música", "¿Qué música o banda estás escuchando últimamente?"),
    ("juego_fav", "juego", "¿Cuál es ese juego al que siempre terminás volviendo?"),
    ("anime_serie", "anime o serie", "¿Tenés algún anime o serie favorita que recomendarías sí o sí?"),
    ("mascota", "mascota", "¿Tenés mascota o te gustaría tener alguna?"),
    ("horario", "mañana o noche", "¿Sos más de madrugar o de quedarte hasta las 4 de la mañana?"),
    ("bebida", "bebida", "¿Mate, café, birra o qué tomás siempre mientras estás en la compu?"),
    ("hobby", "hobby", "Además de estar en la compu, ¿qué te gusta hacer en tu tiempo libre?"),
)


def plan_memory_question(
    store: MemoryStore,
    persona_id: str,
    user_name: str,
    asked_topics: Optional[set[str]] = None,
) -> Optional[tuple[str, str]]:
    """Pick an unknown catalog topic for `user_name` not yet covered in memory."""
    facts = store.get_user_facts(persona_id, user_name)
    known_topics = {
        (c.get("topic") or "").strip().lower()
        for c in facts.get("datos_confirmados", [])
        if c.get("topic")
    }
    known_blob = " ".join(
        [c.get("fact", "") for c in facts.get("datos_confirmados", [])]
        + list(facts.get("gustos", []))
        + list(facts.get("notes", []))
    ).lower()

    asked = asked_topics or set()
    candidates: list[tuple[str, str]] = []
    for topic_id, keyword, question in MEMORY_QUESTIONS:
        if topic_id in asked or topic_id in known_topics:
            continue
        if keyword in known_blob:
            continue
        candidates.append((topic_id, question))

    if not candidates:
        return None
    return random.choice(candidates)
