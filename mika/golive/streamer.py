"""Integrated outbound GoLive streaming (screenshare) + optional external worker relay."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp

from mika import config
from mika.golive import camera as cam_mod
from mika.golive import ytdlp as ytdlp_mod

log = logging.getLogger("mika.golive.streamer")


@dataclass
class _ActiveStream:
    guild_id: int
    url: str
    title: str
    conn: Any = None
    player: Any = None
    viewer_ids: set[int] = field(default_factory=set)
    camera_was_active: bool = False
    camera_prev_source: str = ""


class GoLiveStreamer:
    """Streams YouTube / IPTV / direct video via Discord GoLive (op 18/22 + DAVE H.264)."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self._active: dict[int, _ActiveStream] = {}

    def is_streaming(self, guild_id: int) -> bool:
        return guild_id in self._active

    def update_viewers(self, guild_id: int, viewer_ids: list[int]) -> None:
        st = self._active.get(guild_id)
        if st is not None:
            st.viewer_ids = {int(v) for v in viewer_ids}

    def status(self, guild_id: int) -> dict[str, Any]:
        st = self._active.get(guild_id)
        if st is None:
            return {"active": False, "mode": config.GOLIVE_MODE}
        return {
            "active": True,
            "mode": config.GOLIVE_MODE,
            "url": st.url,
            "title": st.title,
            "viewer_ids": sorted(st.viewer_ids),
        }

    async def start(self, guild_id: int, query_or_url: str, vc: Any = None) -> str:
        if config.GOLIVE_MODE == "external" and config.GOLIVE_TOKEN:
            return await self._start_external(guild_id, query_or_url, vc)
        return await self._start_integrated(guild_id, query_or_url, vc)

    async def stop(self, guild_id: int, vc: Any = None) -> str:
        if config.GOLIVE_MODE == "external" and config.GOLIVE_TOKEN:
            return await self._stop_external(guild_id)
        return await self._stop_integrated(guild_id, vc)

    async def _resolve_stream_url(self, query_or_url: str) -> tuple[str, str]:
        raw = query_or_url.strip()
        if raw.startswith(("http://", "https://")) and any(
            ext in raw.lower() for ext in (".m3u8", ".mp4", ".mkv", ".ts", ".webm")
        ):
            return raw, raw
        try:
            resolved = await asyncio.to_thread(ytdlp_mod.resolve_url, raw)
            if isinstance(resolved, dict) and resolved.get("url"):
                return str(resolved["url"]), str(resolved.get("title") or raw)
            if isinstance(resolved, tuple) and len(resolved) >= 2:
                return str(resolved[0]), str(resolved[1] or raw)
            if isinstance(resolved, str) and resolved:
                return resolved, raw
        except Exception as e:
            log.warning("[GOLIVE] yt-dlp resolve failed for %r: %s", raw, e)
        return raw, raw

    async def _start_integrated(self, guild_id: int, query_or_url: str, vc: Any) -> str:
        if vc is None or not vc.is_connected():
            return "No estoy conectada a ningún canal de voz para streamear."

        await self._stop_integrated(guild_id, vc, restore_camera=False)

        # Pause self-camera cleanly while GoLive screenshare is active
        cam_st = cam_mod.camera_status(guild_id)
        cam_was_active = bool(cam_st.get("active"))
        cam_prev_source = str(cam_st.get("source") or "")
        if cam_was_active:
            await cam_mod.stop_camera(guild_id)

        stream_url, title = await self._resolve_stream_url(query_or_url)

        try:
            from mika.golive.slopsoil.golive import GoLiveConnection
            from mika.golive.slopsoil.video_player import H264VideoPlayer

            conn = GoLiveConnection(self.client, vc)
            await conn.connect()
            player = H264VideoPlayer(
                stream_url,
                conn,
                fps=config.STREAM_FPS,
                bitrate=config.STREAM_BITRATE,
            )
            player.start()
            self._active[guild_id] = _ActiveStream(
                guild_id=guild_id,
                url=stream_url,
                title=title,
                conn=conn,
                player=player,
                camera_was_active=cam_was_active,
                camera_prev_source=cam_prev_source,
            )
            log.info("[GOLIVE] Started integrated stream in guild=%s: %s", guild_id, title)
            return f"Transmitiendo GoLive: {title}"
        except Exception as e:
            log.exception("[GOLIVE] Failed to start integrated stream: %s", e)
            if cam_was_active and cam_prev_source:
                try:
                    await cam_mod.start_camera(vc, cam_prev_source)
                except Exception:
                    pass
            return f"No pude iniciar el stream GoLive: {e}"

    async def _stop_integrated(
        self, guild_id: int, vc: Any = None, *, restore_camera: bool = True
    ) -> str:
        st = self._active.pop(guild_id, None)
        if st is None:
            return "No había ningún stream GoLive activo."
        try:
            if st.player is not None:
                st.player.stop()
        except Exception as e:
            log.debug("[GOLIVE] player.stop error: %s", e)
        try:
            if st.conn is not None:
                await st.conn.disconnect()
        except Exception as e:
            log.debug("[GOLIVE] conn.disconnect error: %s", e)

        if restore_camera and st.camera_was_active and st.camera_prev_source and vc is not None:
            try:
                await cam_mod.start_camera(vc, st.camera_prev_source)
            except Exception as e:
                log.warning("[GOLIVE] Failed to restore camera after stream: %s", e)
        return "Stream GoLive detenido."

    async def _start_external(self, guild_id: int, query_or_url: str, vc: Any) -> str:
        channel_id = vc.channel.id if vc and getattr(vc, "channel", None) else 0
        headers = {"X-API-Secret": config.GOLIVE_RELAY_SECRET} if config.GOLIVE_RELAY_SECRET else {}
        payload = {"guild_id": guild_id, "channel_id": channel_id, "url": query_or_url}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as session:
                async with session.post(f"{config.GOLIVE_RELAY_URL}/stream", json=payload, headers=headers) as resp:
                    if resp.status >= 400:
                        return f"Error del worker GoLive ({resp.status})."
                    return f"Stream GoLive iniciado vía worker: {query_or_url}"
        except Exception as e:
            return f"No pude contactar al worker GoLive: {e}"

    async def _stop_external(self, guild_id: int) -> str:
        headers = {"X-API-Secret": config.GOLIVE_RELAY_SECRET} if config.GOLIVE_RELAY_SECRET else {}
        payload = {"guild_id": guild_id, "action": "stop"}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as session:
                async with session.post(
                    f"{config.GOLIVE_RELAY_URL}/stream/control", json=payload, headers=headers
                ) as resp:
                    return "Stream GoLive detenido." if resp.status < 400 else f"Error ({resp.status})"
        except Exception as e:
            return f"Error deteniendo worker GoLive: {e}"
