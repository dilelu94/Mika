"""Zero-initialized short-term & long-term memory store for Mika / Indio."""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from mika import config

log = logging.getLogger("mika.memory")

MAX_SHORT_TERM_TURNS = 24
MAX_CONFIRMED_FACTS = 40
MAX_NOTES_PER_USER = 25


class MemoryStore:
    """Manages fresh per-persona (or shared) memory starting from zero."""

    def __init__(self, memory_dir: Optional[Path] = None, shared: Optional[bool] = None) -> None:
        self.memory_dir = memory_dir or config.MEMORY_DIR
        self.shared = config.MEMORY_SHARED if shared is None else shared
        self._short_term: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=MAX_SHORT_TERM_TURNS)
        )
        self._long_term_cache: dict[str, dict[str, Any]] = {}

    def _bucket_key(self, persona_id: str) -> str:
        return "shared" if self.shared else persona_id

    def _file_path(self, persona_id: str) -> Path:
        return self.memory_dir / f"{self._bucket_key(persona_id)}.json"

    def _load_long_term(self, persona_id: str) -> dict[str, Any]:
        bucket = self._bucket_key(persona_id)
        if bucket in self._long_term_cache:
            return self._long_term_cache[bucket]
        path = self._file_path(persona_id)
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "users" in data:
                    self._long_term_cache[bucket] = data
                    return data
            except Exception as e:
                log.warning("Failed to load memory %s: %s", path, e)
        fresh: dict[str, Any] = {"users": {}, "global_notes": []}
        self._long_term_cache[bucket] = fresh
        return fresh

    def _save_long_term(self, persona_id: str) -> None:
        data = self._load_long_term(persona_id)
        path = self._file_path(persona_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    # --- Short-term conversation history -------------------------------------
    def add_turn(self, persona_id: str, channel_key: str, role: str, text: str) -> None:
        key = f"{self._bucket_key(persona_id)}:{channel_key}"
        self._short_term[key].append({"role": role, "parts": [{"text": text}]})

    def get_history(self, persona_id: str, channel_key: str) -> list[dict[str, Any]]:
        key = f"{self._bucket_key(persona_id)}:{channel_key}"
        return list(self._short_term[key])

    def clear_history(self, persona_id: str, channel_key: Optional[str] = None) -> None:
        prefix = f"{self._bucket_key(persona_id)}:"
        if channel_key is not None:
            self._short_term.pop(f"{prefix}{channel_key}", None)
        else:
            for k in [k for k in self._short_term if k.startswith(prefix)]:
                self._short_term.pop(k, None)

    # --- Long-term per-user memory -------------------------------------------
    def _ensure_user(self, persona_id: str, user_name: str) -> dict[str, Any]:
        lt = self._load_long_term(persona_id)
        users = lt.setdefault("users", {})
        canon = user_name.strip()
        if canon not in users:
            users[canon] = {
                "datos_confirmados": [],
                "gustos": [],
                "notes": [],
            }
        return users[canon]

    def record_confirmed_fact(
        self,
        persona_id: str,
        user_name: str,
        fact: str,
        topic: str = "",
    ) -> dict[str, Any]:
        """Store a confirmed fact with priority and drop obviously contradicted dynamic notes."""
        fact_clean = " ".join((fact or "").split()).strip()
        if not fact_clean:
            return {"saved": False, "contradicted": []}

        entry = self._ensure_user(persona_id, user_name)
        confirmed: list[dict[str, str]] = entry.setdefault("datos_confirmados", [])
        notes: list[str] = entry.setdefault("notes", [])

        # Deduplicate case-insensitively
        low = fact_clean.lower()
        for existing in confirmed:
            if existing.get("fact", "").strip().lower() == low:
                return {"saved": False, "duplicate": True, "contradicted": []}

        contradicted = self._drop_contradicted_notes(notes, fact_clean)

        confirmed.append(
            {
                "fact": fact_clean,
                "topic": topic.strip(),
                "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
        )
        if len(confirmed) > MAX_CONFIRMED_FACTS:
            del confirmed[:-MAX_CONFIRMED_FACTS]

        self._save_long_term(persona_id)
        return {"saved": True, "contradicted": contradicted}

    def add_note(self, persona_id: str, user_name: str, note: str) -> bool:
        note_clean = " ".join((note or "").split()).strip()
        if not note_clean:
            return False
        entry = self._ensure_user(persona_id, user_name)
        notes: list[str] = entry.setdefault("notes", [])
        if any(n.lower() == note_clean.lower() for n in notes):
            return False
        notes.append(note_clean)
        if len(notes) > MAX_NOTES_PER_USER:
            del notes[:-MAX_NOTES_PER_USER]
        self._save_long_term(persona_id)
        return True

    def add_gusto(self, persona_id: str, user_name: str, gusto: str) -> bool:
        g_clean = " ".join((gusto or "").split()).strip()
        if not g_clean:
            return False
        entry = self._ensure_user(persona_id, user_name)
        gustos: list[str] = entry.setdefault("gustos", [])
        if any(g.lower() == g_clean.lower() for g in gustos):
            return False
        gustos.append(g_clean)
        if len(gustos) > 20:
            del gustos[:-20]
        self._save_long_term(persona_id)
        return True

    def get_user_facts(self, persona_id: str, user_name: str) -> dict[str, Any]:
        lt = self._load_long_term(persona_id)
        entry = lt.get("users", {}).get(user_name.strip())
        if not entry:
            return {"datos_confirmados": [], "gustos": [], "notes": []}
        return {
            "datos_confirmados": list(entry.get("datos_confirmados") or []),
            "gustos": list(entry.get("gustos") or []),
            "notes": list(entry.get("notes") or []),
        }

    def render_for_prompt(self, persona_id: str, active_users: Optional[list[str]] = None) -> str:
        """Render clean memory block for volatile_context (confirmed facts first)."""
        lt = self._load_long_term(persona_id)
        users_map: dict[str, dict[str, Any]] = lt.get("users") or {}
        if not users_map:
            return "[MEMORIA: todavía no conocés datos personales de nadie; recién empezás de cero.]"

        names = list(users_map.keys())
        if active_users:
            prioritized = [n for n in active_users if n in users_map]
            others = [n for n in names if n not in prioritized]
            names = (prioritized + others)[:12]
        else:
            names = names[:12]

        lines = ["[MEMORIA A LARGO PLAZO]"]
        for name in names:
            entry = users_map[name]
            parts: list[str] = []
            confirmed = [c.get("fact", "") for c in entry.get("datos_confirmados") or [] if c.get("fact")]
            if confirmed:
                parts.append("Confirmado: " + "; ".join(confirmed[-10:]))
            gustos = entry.get("gustos") or []
            if gustos:
                parts.append("Gustos: " + ", ".join(gustos[-8:]))
            notes = entry.get("notes") or []
            if notes:
                parts.append("Notas: " + "; ".join(notes[-8:]))
            if parts:
                lines.append(f"- {name}: " + " | ".join(parts))
        return "\n".join(lines) if len(lines) > 1 else ""

    def reset(self, persona_id: str) -> None:
        bucket = self._bucket_key(persona_id)
        self._long_term_cache[bucket] = {"users": {}, "global_notes": []}
        self.clear_history(persona_id)
        self._save_long_term(persona_id)

    @staticmethod
    def _drop_contradicted_notes(notes: list[str], new_fact: str) -> list[str]:
        """Drop dynamic notes that explicitly negate or clash on the same subject tokens."""
        neg_words = {"no", "nunca", "odia", "detesta", "jamás"}
        fact_tokens = set(re.findall(r"[a-záéíóúñ]{4,}", new_fact.lower()))
        fact_has_neg = bool(set(re.findall(r"[a-záéíóúñ]+", new_fact.lower())) & neg_words)
        if not fact_tokens:
            return []
        dropped: list[str] = []
        kept: list[str] = []
        for note in notes:
            n_tokens = set(re.findall(r"[a-záéíóúñ]{4,}", note.lower()))
            n_has_neg = bool(set(re.findall(r"[a-záéíóúñ]+", note.lower())) & neg_words)
            overlap = fact_tokens & n_tokens
            if len(overlap) >= 2 and (fact_has_neg != n_has_neg):
                dropped.append(note)
            else:
                kept.append(note)
        if dropped:
            notes[:] = kept
        return dropped


memory_store = MemoryStore()
