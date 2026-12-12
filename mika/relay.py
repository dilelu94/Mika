"""Local HTTP Control & Relay API (`RELAY_HOST:RELAY_PORT`, protected by `RELAY_SECRET`)."""

from __future__ import annotations

import logging
import time
from typing import Any

from aiohttp import web

from mika import config
from mika.brain.memory import memory_store
from mika.brain.personas import persona_manager
from mika.golive import camera as cam_mod
from mika.keys import gemini_pool, groq_pool

log = logging.getLogger("mika.relay")


class RelayServer:
    """Local HTTP control and automation API for M.I.K.A."""

    def __init__(self, bot_runtime: Any) -> None:
        self.bot = bot_runtime
        self._started_at = time.monotonic()
        self._runner: web.AppRunner | None = None

    def _authorized(self, request: web.Request) -> bool:
        if not config.RELAY_SECRET:
            return True
        return request.headers.get("X-API-Secret") == config.RELAY_SECRET

    def _auth_guard(self, request: web.Request) -> web.Response | None:
        if not self._authorized(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        return None

    async def handle_health(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        return web.json_response(
            {
                "ok": True,
                "persona": persona_manager.active_id,
                "persona_name": persona_manager.active.display_name,
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "gemini_keys": gemini_pool.count(),
                "groq_keys": groq_pool.count(),
                "golive_mode": config.GOLIVE_MODE,
                "wake_mode": config.WAKE_MODE,
            }
        )

    async def handle_persona(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        if request.method == "GET":
            return web.json_response(
                {
                    "active": persona_manager.active_id,
                    "available": persona_manager.list_personas(),
                }
            )
        data = await request.json()
        target = str(data.get("persona") or "").strip().lower()
        guild_id = int(data.get("guild_id") or 0)
        try:
            cfg = persona_manager.switch(target)
        except ValueError as e:
            return web.json_response({"error": str(e)}, status=400)
        await self.bot.on_persona_switched(cfg.id, guild_id)
        return web.json_response({"ok": True, "active": cfg.id, "display_name": cfg.display_name})

    async def handle_camera(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        data = await request.json()
        gid = int(data.get("guild_id") or 0)
        action = str(data.get("action") or "status").strip().lower()
        model = str(data.get("model") or "").strip().lower()
        bg = str(data.get("background") or "").strip()
        msg = await self.bot.handle_camera_control(gid, action, model, bg)
        return web.json_response({"ok": True, "message": msg, "status": cam_mod.camera_status(gid)})

    async def handle_speak(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        data = await request.json()
        gid = int(data.get("guild_id") or 0)
        text = str(data.get("text") or "").strip()
        emotion = str(data.get("emotion") or "neutral").strip().lower()
        effect = str(data.get("effect") or "normal").strip().lower()
        if not text:
            return web.json_response({"error": "empty_text"}, status=400)
        ok = await self.bot.speak_in_guild(gid, text, emotion=emotion, effect=effect)
        return web.json_response({"ok": ok})

    async def handle_stream(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        data = await request.json()
        gid = int(data.get("guild_id") or 0)
        url = str(data.get("url") or "").strip()
        if not url:
            return web.json_response({"error": "missing_url"}, status=400)
        msg = await self.bot.handle_start_stream(gid, url)
        return web.json_response({"ok": True, "message": msg})

    async def handle_stream_control(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        data = await request.json()
        gid = int(data.get("guild_id") or 0)
        action = str(data.get("action") or "status").strip().lower()
        if action == "stop":
            msg = await self.bot.handle_stop_stream(gid)
            return web.json_response({"ok": True, "message": msg})
        return web.json_response(self.bot.streamer.status(gid))

    async def handle_memory_reset(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        data = await request.json() if request.can_read_body else {}
        pid = str(data.get("persona") or persona_manager.active_id).strip().lower()
        memory_store.reset(pid)
        return web.json_response({"ok": True, "reset": pid})

    async def start(self) -> None:
        app = web.Application()
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/persona", self.handle_persona)
        app.router.add_post("/persona", self.handle_persona)
        app.router.add_post("/camera", self.handle_camera)
        app.router.add_post("/speak", self.handle_speak)
        app.router.add_post("/stream", self.handle_stream)
        app.router.add_post("/stream/control", self.handle_stream_control)
        app.router.add_post("/memory/reset", self.handle_memory_reset)

        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, config.RELAY_HOST, config.RELAY_PORT)
        await site.start()
        log.info("Mika HTTP relay listening on http://%s:%s", config.RELAY_HOST, config.RELAY_PORT)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
