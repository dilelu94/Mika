"""Optional dedicated 2nd-account GoLive worker (`GOLIVE_MODE=external`).

Run with: `python -m mika.golive.worker` when `GOLIVE_TOKEN` is configured in `.env`.
"""

from __future__ import annotations

import logging

from aiohttp import web

from mika import config
from mika.golive.streamer import GoLiveStreamer

log = logging.getLogger("mika.golive.worker")


def main() -> None:
    logging.basicConfig(level=getattr(logging, config.LOG_LEVEL, logging.INFO))
    if not config.GOLIVE_TOKEN:
        raise SystemExit("GOLIVE_TOKEN is empty in .env. Set GOLIVE_TOKEN or use GOLIVE_MODE=integrated.")

    import discord
    from mika.golive import video_compat
    from mika.voice import davey_compat

    discord.voice_state.davey = davey_compat  # type: ignore[attr-defined]
    discord.gateway.davey = davey_compat  # type: ignore[attr-defined]
    davey_compat.patch_reinit(discord.voice_state)
    video_compat.patch_discord_video()

    client = discord.Client()
    streamer = GoLiveStreamer(client)

    def _check_secret(request: web.Request) -> bool:
        if not config.GOLIVE_RELAY_SECRET:
            return True
        return request.headers.get("X-API-Secret") == config.GOLIVE_RELAY_SECRET

    async def handle_stream(request: web.Request) -> web.Response:
        if not _check_secret(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        data = await request.json()
        gid = int(data["guild_id"])
        cid = int(data["channel_id"])
        url = str(data["url"])
        guild = client.get_guild(gid)
        if guild is None:
            return web.json_response({"error": "guild_not_found"}, status=404)
        channel = guild.get_channel(cid)
        if channel is None:
            return web.json_response({"error": "channel_not_found"}, status=404)
        vc = guild.voice_client
        if vc is None or not vc.is_connected():
            vc = await channel.connect()
        elif vc.channel.id != cid:
            await vc.move_to(channel)
        msg = await streamer._start_integrated(gid, url, vc)
        return web.json_response({"ok": True, "message": msg})

    async def handle_control(request: web.Request) -> web.Response:
        if not _check_secret(request):
            return web.json_response({"error": "unauthorized"}, status=401)
        data = await request.json()
        gid = int(data["guild_id"])
        action = str(data.get("action", "status")).lower()
        if action == "stop":
            msg = await streamer._stop_integrated(gid, restore_camera=False)
            return web.json_response({"ok": True, "message": msg})
        return web.json_response(streamer.status(gid))

    @client.event
    async def on_ready() -> None:
        log.info("External GoLive worker logged in as %s", client.user)
        app = web.Application()
        app.router.add_post("/stream", handle_stream)
        app.router.add_post("/stream/control", handle_control)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, config.GOLIVE_RELAY_HOST, config.GOLIVE_RELAY_PORT)
        await site.start()
        log.info("GoLive worker HTTP listening on %s:%s", config.GOLIVE_RELAY_HOST, config.GOLIVE_RELAY_PORT)

    client.run(config.GOLIVE_TOKEN)


if __name__ == "__main__":
    main()
