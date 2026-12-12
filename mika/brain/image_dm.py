"""Zero-seeded DM image collection and `use_image` manifest (`data/images/manifest.json`)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Optional

from mika import config

log = logging.getLogger("mika.image_dm")


class ImageManifest:
    """Stores companion reaction/meme images saved via DM, starting completely empty."""

    def __init__(self, images_dir: Optional[Path] = None) -> None:
        self.images_dir = images_dir or config.IMAGES_DIR
        self.manifest_path = self.images_dir / "manifest.json"
        self._items: list[dict] = []
        self.load()

    def load(self) -> None:
        if not self.manifest_path.is_file():
            self._items = []
            return
        try:
            raw = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            self._items = raw if isinstance(raw, list) else []
        except Exception as e:
            log.warning("Failed to load %s: %s", self.manifest_path, e)
            self._items = []

    def save(self) -> None:
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_path.write_text(
            json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def add_image(self, image_bytes: bytes, ext: str, description: str, tags: list[str], added_by: str) -> dict:
        self.images_dir.mkdir(parents=True, exist_ok=True)
        safe_ext = (ext or "jpg").lstrip(".").lower()
        if safe_ext not in ("jpg", "jpeg", "png", "webp", "gif"):
            safe_ext = "jpg"
        fname = f"img_{int(time.time() * 1000)}.{safe_ext}"
        fpath = self.images_dir / fname
        fpath.write_bytes(image_bytes)
        entry = {
            "file": fname,
            "description": description.strip(),
            "tags": [t.strip().lower() for t in tags if t.strip()],
            "added_by": added_by,
            "ts": int(time.time()),
        }
        self._items.append(entry)
        self.save()
        return entry

    def search(self, query: str) -> Optional[Path]:
        if not self._items:
            return None
        tokens = [t.strip().lower() for t in (query or "").split() if len(t.strip()) >= 2]
        if not tokens:
            cand = self._items[-1]
            p = self.images_dir / cand["file"]
            return p if p.is_file() else None

        best_score = 0
        best_item: Optional[dict] = None
        for item in self._items:
            haystack = (
                f"{item.get('description', '')} {' '.join(item.get('tags') or [])}".lower()
            )
            score = sum(1 for tok in tokens if tok in haystack)
            if score > best_score:
                best_score = score
                best_item = item
        if best_item:
            p = self.images_dir / best_item["file"]
            return p if p.is_file() else None
        return None

    def count(self) -> int:
        return len(self._items)


image_manifest = ImageManifest()
