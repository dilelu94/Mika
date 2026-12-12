"""Local HTTP Control, Web Selector UI, and Relay API (`RELAY_HOST:RELAY_PORT`)."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from aiohttp import web

from mika import config
from mika.brain.memory import memory_store
from mika.brain.personas import persona_manager
from mika.golive import camera as cam_mod
from mika.golive.backgrounds import BACKGROUNDS_DIR, list_backgrounds, pick_occasion_background
from mika.keys import gemini_pool, groq_pool

log = logging.getLogger("mika.relay")

_SELECTOR_HTML = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>M.I.K.A. — Selector de Personaje y Fondo</title>
<style>
  :root { --bg:#0f111a; --card:#181b28; --border:#2a2f45; --accent:#8b5cf6; --text:#e6e8f2; --muted:#9aa0b8; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:system-ui,-apple-system,sans-serif; background:var(--bg); color:var(--text); padding:24px; }
  .wrap { max-width:1040px; margin:0 auto; }
  h1 { margin:0 0 4px; font-size:24px; }
  .sub { color:var(--muted); margin:0 0 24px; font-size:14px; }
  .bar { display:flex; gap:12px; flex-wrap:wrap; align-items:center; margin-bottom:24px; }
  input[type=text], input[type=password] { background:var(--card); border:1px solid var(--border); color:var(--text); padding:8px 12px; border-radius:8px; }
  button { background:var(--accent); color:#fff; border:none; padding:8px 14px; border-radius:8px; cursor:pointer; font-weight:600; }
  button.sec { background:#262b40; }
  h2 { font-size:17px; margin:24px 0 12px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:14px; }
  .card { background:var(--card); border:2px solid var(--border); border-radius:12px; padding:14px; cursor:pointer; transition:.15s; }
  .card:hover { border-color:#5b4fc4; transform:translateY(-1px); }
  .card.active { border-color:var(--accent); box-shadow:0 0 0 1px var(--accent); }
  .card .title { font-weight:700; font-size:15px; margin-bottom:4px; }
  .card .desc { font-size:12px; color:var(--muted); line-height:1.4; }
  .thumb { width:100%; aspect-ratio:16/9; object-fit:cover; border-radius:8px; margin-bottom:8px; background:#101320; display:block; }
  .toast { position:fixed; bottom:20px; right:20px; background:#1f2438; border:1px solid var(--accent); padding:10px 16px; border-radius:10px; display:none; }
</style>
</head>
<body>
<div class="wrap">
  <h1>M.I.K.A. — Selector de Personaje y Fondo</h1>
  <p class="sub">Media, Interaction, Knowledge &amp; Avatar · Cambiá personaje y fondo dinámico en vivo.</p>

  <div class="bar">
    <input id="guildId" type="text" placeholder="Guild ID (opcional si hay 1)" />
    <input id="apiSecret" type="password" placeholder="X-API-Secret (si aplica)" />
    <input id="hexColor" type="color" value="#1a1b26" title="Color sólido" />
    <button class="sec" onclick="applyBg(document.getElementById('hexColor').value)">Usar color</button>
    <button class="sec" onclick="loadAll()">Recargar listas</button>
  </div>

  <h2>Personajes (<code>characters/*.json</code>)</h2>
  <div id="chars" class="grid"></div>

  <h2>Fondos Dinámicos (<code>assets/camera/backgrounds/</code>)</h2>
  <div id="bgs" class="grid"></div>
</div>
<div id="toast" class="toast"></div>
<script>
const headers = () => {
  const h = {'Content-Type':'application/json'};
  const s = document.getElementById('apiSecret').value.trim();
  if (s) h['X-API-Secret'] = s;
  return h;
};
const toast = (msg) => {
  const t = document.getElementById('toast');
  t.textContent = msg; t.style.display = 'block';
  clearTimeout(window._tt); window._tt = setTimeout(() => t.style.display = 'none', 2600);
};
async function loadAll() {
  const [cRes, bRes] = await Promise.all([
    fetch('/characters', {headers: headers()}),
    fetch('/backgrounds', {headers: headers()})
  ]);
  const cData = await cRes.json();
  const bData = await bRes.json();
  const cEl = document.getElementById('chars'); cEl.innerHTML = '';
  (cData.characters || []).forEach(c => {
    const d = document.createElement('div');
    d.className = 'card' + (c.id === cData.active ? ' active' : '');
    d.onclick = () => selectPersona(c.id);
    d.innerHTML = `<div class="title">${c.display_name} <small style="color:var(--muted)">(${c.id})</small></div>`
      + `<div class="desc">${c.description || 'Personaje personalizado'}<br/>Voz: ${c.voice}</div>`;
    cEl.appendChild(d);
  });
  const bEl = document.getElementById('bgs'); bEl.innerHTML = '';
  (bData.backgrounds || []).forEach(b => {
    const d = document.createElement('div');
    d.className = 'card' + (b.id === bData.current ? ' active' : '');
    d.onclick = () => applyBg(b.id);
    const img = b.type === 'image' ? `<img class="thumb" src="/backgrounds/file/${encodeURIComponent(b.filename)}" />`
      : `<div class="thumb" style="display:flex;align-items:center;justify-content:center;color:var(--muted);font-size:12px;">${b.id.toUpperCase()}</div>`;
    d.innerHTML = img + `<div class="title">${b.label}</div><div class="desc">${b.id}</div>`;
    bEl.appendChild(d);
  });
}
async function selectPersona(id) {
  const gid = parseInt(document.getElementById('guildId').value.trim() || '0', 10) || 0;
  const r = await fetch('/persona', {method:'POST', headers:headers(), body:JSON.stringify({persona:id, guild_id:gid})});
  const j = await r.json();
  toast(j.ok ? `Personaje activo: ${j.display_name}` : `Error: ${j.error}`);
  loadAll();
}
async function applyBg(bg) {
  const gid = parseInt(document.getElementById('guildId').value.trim() || '0', 10) || 0;
  const r = await fetch('/camera', {method:'POST', headers:headers(), body:JSON.stringify({guild_id:gid, action:'set_background', background:bg})});
  const j = await r.json();
  toast(j.message || `Fondo: ${bg}`);
  loadAll();
}
loadAll();
</script>
</body>
</html>
"""


class RelayServer:
    """Local HTTP control, Web Selector UI, and automation API for M.I.K.A."""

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

    async def handle_index(self, _request: web.Request) -> web.Response:
        return web.Response(text=_SELECTOR_HTML, content_type="text/html")

    async def handle_health(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        return web.json_response(
            {
                "ok": True,
                "persona": persona_manager.active_id,
                "persona_name": persona_manager.active.display_name,
                "available_personas": persona_manager.list_personas(),
                "uptime_seconds": round(time.monotonic() - self._started_at, 1),
                "gemini_keys": gemini_pool.count(),
                "groq_keys": groq_pool.count(),
                "golive_mode": config.GOLIVE_MODE,
                "wake_mode": config.WAKE_MODE,
            }
        )

    async def handle_characters(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        persona_manager.reload()
        return web.json_response(
            {
                "active": persona_manager.active_id,
                "characters": [c.to_public_dict() for c in persona_manager.all_configs()],
            }
        )

    async def handle_backgrounds(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        current = os.environ.get("CAMERA_BACKGROUND", config.CAMERA_BACKGROUND)
        return web.json_response(
            {
                "current": current,
                "auto_resolved": Path(pick_occasion_background()).stem,
                "backgrounds": list_backgrounds(),
            }
        )

    async def handle_background_file(self, request: web.Request) -> web.StreamResponse:
        name = Path(request.match_info.get("filename", "")).name
        target = (BACKGROUNDS_DIR / name).resolve()
        if not str(target).startswith(str(BACKGROUNDS_DIR.resolve())) or not target.is_file():
            return web.json_response({"error": "not_found"}, status=404)
        return web.FileResponse(target)

    async def handle_persona(self, request: web.Request) -> web.Response:
        if err := self._auth_guard(request):
            return err
        if request.method == "GET":
            persona_manager.reload()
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
        app.router.add_get("/", self.handle_index)
        app.router.add_get("/health", self.handle_health)
        app.router.add_get("/characters", self.handle_characters)
        app.router.add_get("/backgrounds", self.handle_backgrounds)
        app.router.add_get("/backgrounds/file/{filename}", self.handle_background_file)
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
        log.info("M.I.K.A. Web Selector & HTTP API listening on http://%s:%s", config.RELAY_HOST, config.RELAY_PORT)

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
