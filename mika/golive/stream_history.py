"""Rolling JPEG ring-buffer for Go Live stream snapshots (capped at 300 MB)."""

from __future__ import annotations

import logging
import os
import shutil
import time
from typing import Optional

log = logging.getLogger(__name__)

DEFAULT_HISTORY_DIR = os.path.join("data", "stream_history")
MAX_HISTORY_BYTES = 300 * 1024 * 1024  # 300 MB


def _iter_history_files(base_dir: str) -> list[tuple[float, int, str]]:
    """Return all saved .jpg files as (mtime, size_bytes, full_path) sorted oldest-first."""
    entries: list[tuple[float, int, str]] = []
    if not os.path.isdir(base_dir):
        return entries
    for root, _, files in os.walk(base_dir):
        for name in files:
            if not name.endswith(".jpg"):
                continue
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
                entries.append((st.st_mtime, st.st_size, path))
            except OSError:
                continue
    entries.sort(key=lambda item: item[0])
    return entries


def prune_to_budget(base_dir: str = DEFAULT_HISTORY_DIR, max_bytes: int = MAX_HISTORY_BYTES) -> int:
    """Delete oldest snapshots in ``base_dir`` until total size <= ``max_bytes``."""
    entries = _iter_history_files(base_dir)
    total = sum(size for _, size, _ in entries)
    removed = 0
    for _, size, path in entries:
        if total <= max_bytes:
            break
        try:
            os.remove(path)
            total -= size
            removed += 1
        except OSError:
            pass
    return removed


def save_snapshot(
    guild_id: int,
    user_id: int,
    src_jpg_path: str,
    *,
    base_dir: str = DEFAULT_HISTORY_DIR,
    max_bytes: int = MAX_HISTORY_BYTES,
) -> Optional[str]:
    """Copy a captured JPEG into the guild's rolling history and enforce the disk cap."""
    if not src_jpg_path or not os.path.exists(src_jpg_path):
        return None
    guild_dir = os.path.join(base_dir, str(int(guild_id)))
    os.makedirs(guild_dir, exist_ok=True)
    ts_ms = int(time.time() * 1000)
    dst_path = os.path.join(guild_dir, f"{int(user_id)}_{ts_ms}.jpg")
    while os.path.exists(dst_path):
        ts_ms += 1
        dst_path = os.path.join(guild_dir, f"{int(user_id)}_{ts_ms}.jpg")
    try:
        shutil.copy2(src_jpg_path, dst_path)
    except OSError as exc:
        log.warning("[STREAM-HISTORY] Failed to archive snapshot: %s", exc)
        return None
    prune_to_budget(base_dir=base_dir, max_bytes=max_bytes)
    return os.path.abspath(dst_path)


def list_recent(
    guild_id: int,
    user_id: Optional[int] = None,
    *,
    limit: int = 3,
    base_dir: str = DEFAULT_HISTORY_DIR,
) -> list[dict]:
    """Return up to ``limit`` recent snapshots in chronological order (oldest -> newest)."""
    guild_dir = os.path.join(base_dir, str(int(guild_id)))
    if not os.path.isdir(guild_dir):
        return []
    now = time.time()
    prefix = f"{int(user_id)}_" if user_id is not None else None
    items: list[tuple[float, dict]] = []
    for name in os.listdir(guild_dir):
        if not name.endswith(".jpg"):
            continue
        if prefix and not name.startswith(prefix):
            continue
        path = os.path.join(guild_dir, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        uid_part = name.split("_", 1)[0]
        items.append((
            st.st_mtime,
            {
                "path": os.path.abspath(path),
                "user_id": int(uid_part) if uid_part.isdigit() else None,
                "ts": st.st_mtime,
                "age_sec": max(0, int(now - st.st_mtime)),
            },
        ))
    items.sort(key=lambda pair: pair[0])
    return [item for _, item in items[-max(1, limit):]]
