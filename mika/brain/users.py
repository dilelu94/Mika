"""Zero-seeded dynamic user directory (`data/users.json`).

Starts completely empty and learns display names / spoken nicknames dynamically
as users interact with Mika or Indio.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Optional

from mika import config

log = logging.getLogger("mika.users")


class UserDirectory:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = path or (config.DATA_DIR / "users.json")
        self._users: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            self._users = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._users = raw if isinstance(raw, dict) else {}
        except Exception as e:
            log.warning("Failed to load %s: %s", self.path, e)
            self._users = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._users, ensure_ascii=False, indent=2), encoding="utf-8")

    def touch(self, user_id: int | str, display_name: str, username: str = "") -> dict:
        uid = str(user_id)
        entry = self._users.get(uid)
        changed = False
        if entry is None:
            entry = {
                "display_name": display_name,
                "username": username,
                "aliases": [],
            }
            self._users[uid] = entry
            changed = True
        else:
            if display_name and entry.get("display_name") != display_name:
                old = entry.get("display_name")
                if old and old not in entry.setdefault("aliases", []):
                    entry["aliases"].append(old)
                entry["display_name"] = display_name
                changed = True
            if username and entry.get("username") != username:
                entry["username"] = username
                changed = True
        if changed:
            self.save()
        return entry

    def get_name(self, user_id: int | str, fallback: str = "Usuario") -> str:
        entry = self._users.get(str(user_id))
        if not entry:
            return fallback
        return str(entry.get("display_name") or entry.get("username") or fallback)

    def get_spoken_nicknames(self) -> dict[str, str]:
        """Return `{lowercase_alias: canonical_display_name}` for post-STT correction."""
        mapping: dict[str, str] = {}
        for entry in self._users.values():
            canon = str(entry.get("display_name") or "").strip()
            if not canon:
                continue
            for alias in entry.get("aliases") or []:
                a = str(alias).strip().lower()
                if a and len(a) >= 3:
                    mapping[a] = canon
        return mapping

    def correct_stt_names(self, text: str) -> str:
        if not config.STT_NAME_CORRECTION or not text:
            return text
        nicknames = self.get_spoken_nicknames()
        if not nicknames:
            return text
        result = text
        for alias, canon in sorted(nicknames.items(), key=lambda kv: -len(kv[0])):
            pattern = re.compile(rf"\b{re.escape(alias)}\b", re.IGNORECASE)
            result = pattern.sub(canon, result)
        return result


user_directory = UserDirectory()
