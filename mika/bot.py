"""Main Mika standalone Discord companion userbot runtime."""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Optional

from mika import config
from mika.brain.image_dm import image_manifest
from mika.brain.memory import memory_store
from mika.brain.memory_planner import plan_memory_question
from mika.brain.moods import sleep_state
from mika.brain.orchestrator import CompanionOrchestrator
from mika.brain.personas import persona_manager
from mika.brain.users import user_directory
from mika.golive import camera as cam_mod
from mika.golive import camera_face
from mika.golive.streamer import GoLiveStreamer
from mika.proactive import asmr as asmr_mod
from mika.relay import RelayServer
from mika.tts.engine import split_for_streaming, synthesize_tts
from mika.voice.sinks import CompanionVoiceSink, RollingAudioBuffer
from mika.voice.stt import transcribe_pcm
from mika.voice.wake_text import matches_wake_word, trim_to_wake_word

log = logging.getLogger("mika.bot")


class MikaRuntime:
    """Wires Discord userbot voice/chat/DM events, camera, GoLive, TTS, and Orchestrator."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.orchestrator = CompanionOrchestrator()
        self.streamer = GoLiveStreamer(client)
        self.relay = RelayServer(self)
        self.rolling_buffers: dict[int, RollingAudioBuffer] = {}
        self.sinks: dict[int, CompanionVoiceSink] = {}
        self._speech_locks: dict[int, asyncio.Lock] = {}
        self._idle_tasks: dict[int, asyncio.Task[None]] = {}
        self._last_activity_ts: dict[int, float] = {}
        self._asked_memory_topics: dict[str, set[str]] = {}
        self._camera_manual_override: dict[int, Optional[bool]] = {}
        self._proactive_task: Optional[asyncio.Task[None]] = None

        # Register orchestrator runtime hooks
        self.orchestrator.on_persona_switched = self.on_persona_switched
        self.orchestrator.on_camera_control = self.handle_camera_control
        self.orchestrator.on_watch_stream = self.handle_watch_stream
        self.orchestrator.on_watch_camera = self.handle_watch_camera
        self.orchestrator.on_start_stream = self.handle_start_stream
        self.orchestrator.on_stop_stream = self.handle_stop_stream
        self.orchestrator.on_stream_status = self.handle_stream_status
        self.orchestrator.on_voice_control = self.handle_voice_control
        self.orchestrator.on_get_voice_context = self.handle_get_voice_context

    # --- Access Control (100% .env driven) -----------------------------------
    def is_guild_allowed(self, guild_id: Optional[int]) -> bool:
        if guild_id is None:
            return True
        if config.GUILD_ALLOWLIST is None:
            return True
        return guild_id in config.GUILD_ALLOWLIST

    def is_member_allowed(self, author: Any) -> bool:
        uid = int(getattr(author, "id", 0))
        if uid in config.IGNORE_USER_IDS:
            return False
        if config.ALLOWED_USER_IDS is not None and uid in config.ALLOWED_USER_IDS:
            return True
        if config.ALLOWED_ROLE_IDS is None and config.ALLOWED_USER_IDS is None:
            return True
        if config.ALLOWED_ROLE_IDS is not None:
            roles = getattr(author, "roles", None) or []
            if any(int(getattr(r, "id", 0)) in config.ALLOWED_ROLE_IDS for r in roles):
                return True
        return False

    # --- Voice Helpers -------------------------------------------------------
    def _get_vc(self, guild_id: int) -> Any:
        guild = self.client.get_guild(guild_id)
        if guild is None:
            return None
        return guild.voice_client

    def _speech_lock(self, guild_id: int) -> asyncio.Lock:
        lock = self._speech_locks.get(guild_id)
        if lock is None:
            lock = asyncio.Lock()
            self._speech_locks[guild_id] = lock
        return lock

    async def play_audio_file(self, guild_id: int, file_path: str, volume: float = 1.0) -> bool:
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected() or not os.path.isfile(file_path):
            return False
        import discord

        done = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _after(_err: Any) -> None:
            loop.call_soon_threadsafe(done.set)

        src = discord.FFmpegPCMAudio(file_path)
        if abs(volume - 1.0) > 0.02:
            src = discord.PCMVolumeTransformer(src, volume=volume)
        if vc.is_playing():
            vc.stop()
        vc.play(src, after=_after)
        await done.wait()
        return True

    async def speak_in_guild(
        self,
        guild_id: int,
        text: str,
        *,
        emotion: str = "neutral",
        effect: str = "normal",
    ) -> bool:
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return False
        persona = persona_manager.active
        head, tail = split_for_streaming(text, threshold=140)

        async with self._speech_lock(guild_id):
            wav_head = await synthesize_tts(head, persona, effect=effect)
            if not wav_head:
                return False

            tail_task: Optional[asyncio.Task[Optional[str]]] = None
            if tail:
                tail_task = asyncio.create_task(synthesize_tts(tail, persona, effect=effect))

            try:
                cam_mod.speak_on_camera(guild_id, wav_head, emotion=emotion)
                await self.play_audio_file(guild_id, wav_head)
            finally:
                cam_mod.clear_camera_speech(guild_id)
                try:
                    os.remove(wav_head)
                except OSError:
                    pass

            if tail_task is not None:
                wav_tail = await tail_task
                if wav_tail:
                    try:
                        cam_mod.speak_on_camera(guild_id, wav_tail, emotion=None)
                        await self.play_audio_file(guild_id, wav_tail)
                    finally:
                        cam_mod.clear_camera_speech(guild_id)
                        try:
                            os.remove(wav_tail)
                        except OSError:
                            pass
        return True

    # --- Orchestrator Hooks --------------------------------------------------
    async def on_persona_switched(self, persona_id: str, guild_id: int) -> None:
        cfg = persona_manager.get(persona_id)
        if guild_id:
            guild = self.client.get_guild(guild_id)
            if config.SYNC_DISCORD_PROFILE and guild is not None and getattr(guild, "me", None) is not None:
                try:
                    await guild.me.edit(nick=cfg.display_name)
                except Exception as e:
                    log.debug("Could not update nick to %s: %s", cfg.display_name, e)
            if cam_mod.camera_status(guild_id).get("active"):
                vc = self._get_vc(guild_id)
                if vc is not None and vc.is_connected():
                    atlas = camera_face.atlas_path(persona_id=persona_id)
                    if os.path.isfile(atlas):
                        await cam_mod.start_camera(vc, atlas, mode="face", fps=config.CAMERA_FACE_FPS)

        if config.SYNC_DISCORD_PROFILE and getattr(self, "_last_profile_avatar", None) != cfg.id:
            for ext in ("png", "jpg", "jpeg", "webp"):
                av_path = config.ASSETS_DIR / "avatars" / f"{cfg.id}.{ext}"
                if av_path.is_file():
                    try:
                        await self.client.user.edit(avatar=av_path.read_bytes())
                        self._last_profile_avatar = cfg.id
                    except Exception as e:
                        log.debug("Could not update profile avatar for %s: %s", cfg.id, e)
                    break

    async def handle_camera_control(
        self, guild_id: int, action: str, model: str = "", background: str = ""
    ) -> str:
        vc = self._get_vc(guild_id)
        if action == "status":
            st = cam_mod.camera_status(guild_id)
            return "prendida" if st.get("active") else "apagada"
        if action == "stop":
            self._camera_manual_override[guild_id] = False
            stopped = await cam_mod.stop_camera(guild_id)
            return "Cámara apagada." if stopped else "La cámara ya estaba apagada."
        if action == "set_background":
            bg = background or "gradient"
            ok = cam_mod.set_camera_background(guild_id, bg)
            if ok:
                os.environ["CAMERA_BACKGROUND"] = bg
                return f"Fondo de cámara actualizado a {bg}."
            return "Este modelo de cámara no soporta fondo dinámico o la cámara está apagada."
        if action in ("start", "switch_model"):
            if vc is None or not vc.is_connected():
                return "No estoy conectada a ningún canal de voz."
            atlas = camera_face.atlas_path(
                persona_id=persona_manager.active_id,
                model=model or None,
            )
            if not os.path.isfile(atlas):
                return f"No encontré el atlas de cámara en {atlas}."
            self._camera_manual_override[guild_id] = True
            await cam_mod.start_camera(vc, atlas, mode="face", fps=config.CAMERA_FACE_FPS)
            return f"Cámara activada ({Path(atlas).stem})."
        return "Acción de cámara no reconocida."

    async def handle_watch_stream(self, guild_id: int, target: str = "") -> Optional[bytes]:
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return None
        channel = vc.channel
        streamer = None
        for m in channel.members:
            if m.id == self.client.user.id or m.bot:
                continue
            if getattr(m.voice, "self_stream", False):
                if not target or target.lower() in m.display_name.lower():
                    streamer = m
                    break
        if streamer is None:
            return None
        try:
            from mika.golive.watcher import GoLiveWatcherConnection

            watcher = GoLiveWatcherConnection(self.client, guild_id, channel.id, streamer.id)
            await watcher.connect()
            try:
                jpg_path = await watcher.capture_snapshot()
            finally:
                await watcher.disconnect()
            if jpg_path and os.path.isfile(jpg_path):
                return Path(jpg_path).read_bytes()
        except Exception as e:
            log.warning("[WATCH_STREAM] Failed: %s", e)
        return None

    async def handle_watch_camera(self, guild_id: int, target: str = "") -> Optional[bytes]:
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return None
        channel = vc.channel
        cam_user = None
        for m in channel.members:
            if m.id == self.client.user.id or m.bot:
                continue
            if getattr(m.voice, "self_video", False):
                if not target or target.lower() in m.display_name.lower():
                    cam_user = m
                    break
        if cam_user is None:
            return None
        try:
            from mika.golive.watcher import CameraSnapshotWatcher

            watcher = CameraSnapshotWatcher(vc, cam_user.id)
            jpg_path = await watcher.capture_snapshot()
            if jpg_path and os.path.isfile(jpg_path):
                return Path(jpg_path).read_bytes()
        except Exception as e:
            log.warning("[WATCH_CAMERA] Failed: %s", e)
        return None

    async def handle_start_stream(self, guild_id: int, query_or_url: str) -> str:
        vc = self._get_vc(guild_id)
        return await self.streamer.start(guild_id, query_or_url, vc=vc)

    async def handle_stop_stream(self, guild_id: int) -> str:
        vc = self._get_vc(guild_id)
        return await self.streamer.stop(guild_id, vc=vc)

    async def handle_stream_status(self, guild_id: int) -> str:
        st = self.streamer.status(guild_id)
        if not st.get("active"):
            return "No hay ningún stream GoLive activo."
        return f"Stream activo: {st.get('title')} (viewers: {len(st.get('viewer_ids') or [])})"

    async def handle_voice_control(self, guild_id: int, action: str, track: str = "") -> str:
        vc = self._get_vc(guild_id)
        if action == "stop_audio":
            if vc and vc.is_playing():
                vc.stop()
            return "Audio detenido."
        if action == "leave":
            if vc and vc.is_connected():
                await cam_mod.stop_camera(guild_id)
                await self.streamer.stop(guild_id, vc=vc)
                await vc.disconnect(force=True)
                self._camera_manual_override.pop(guild_id, None)
            return "Me desconecté del canal de voz."
        if action == "play_asmr":
            picked = asmr_mod.pick_track(track)
            if not picked:
                return "No hay pistas ASMR en data/asmr/."
            asyncio.create_task(self.play_audio_file(guild_id, str(picked), volume=0.75))
            return f"Reproduciendo ASMR: {picked.stem}"
        return "Listo."

    async def handle_get_voice_context(self, guild_id: int) -> str:
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return "No conectada a voz."
        members = [m for m in vc.channel.members if m.id != self.client.user.id and not m.bot]
        names = [m.display_name for m in members]
        cams = [m.display_name for m in members if getattr(m.voice, "self_video", False)]
        streams = [m.display_name for m in members if getattr(m.voice, "self_stream", False)]
        cam_on = cam_mod.camera_status(guild_id).get("active", False)
        return (
            f"Canal={vc.channel.name}; Personas={names}; ConCámara={cams}; "
            f"Streameando={streams}; MiCámara={'ON' if cam_on else 'OFF'}; "
            f"Persona={persona_manager.active_id}"
        )

    # --- Voice & Chat Ingestion ----------------------------------------------
    async def on_voice_utterance(
        self, guild_id: int, user_id: int, speaker_name: str, pcm_16k: bytes, via_oww: bool
    ) -> None:
        if sleep_state.is_sleeping():
            return
        self._last_activity_ts[guild_id] = time.monotonic()
        user_directory.touch(user_id, speaker_name)

        text = await transcribe_pcm(pcm_16k)
        if not text:
            return

        persona = persona_manager.active
        if not via_oww:
            # In vad_stt mode, require wake word match (also accept switching directly to other persona)
            all_wakes = list(persona.wake_words) + [
                w for pid in persona_manager.list_personas() for w in persona_manager.get(pid).wake_words
            ]
            if not matches_wake_word(text, all_wakes):
                return
            text = trim_to_wake_word(text, all_wakes)

        if config.WAKE_SOUND_PATH and os.path.isfile(config.WAKE_SOUND_PATH):
            asyncio.create_task(
                self.play_audio_file(guild_id, config.WAKE_SOUND_PATH, volume=config.WAKE_SOUND_VOLUME)
            )

        log.info("[VOICE][%s] %s: %s", persona.id, speaker_name, text)
        vc = self._get_vc(guild_id)
        voice_members = (
            [m.display_name for m in vc.channel.members if m.id != self.client.user.id and not m.bot]
            if vc and vc.is_connected()
            else []
        )

        res = await self.orchestrator.handle_message(
            guild_id=guild_id,
            channel_key=f"voice:{guild_id}",
            speaker_name=speaker_name,
            text=text,
            is_voice=True,
            voice_members=voice_members,
        )
        if res is None:
            return
        await self.speak_in_guild(guild_id, res.text, emotion=res.emotion, effect=res.voice_effect)

    async def join_voice_channel(self, channel: Any) -> Any:
        from discord.ext import voice_recv  # type: ignore

        gid = channel.guild.id
        vc = channel.guild.voice_client
        if vc is not None and vc.is_connected():
            if vc.channel.id != channel.id:
                await vc.move_to(channel)
        else:
            vc = await channel.connect(cls=voice_recv.VoiceRecvClient)

        buf = self.rolling_buffers.setdefault(gid, RollingAudioBuffer(max_seconds=120))
        sink = CompanionVoiceSink(
            loop=asyncio.get_running_loop(),
            on_utterance=lambda uid, name, pcm, oww: self.on_voice_utterance(gid, uid, name, pcm, oww),
            rolling_buffer=buf,
        )
        self.sinks[gid] = sink
        try:
            vc.listen(sink)
        except Exception as e:
            log.warning("Failed to attach voice sink: %s", e)

        self._last_activity_ts[gid] = time.monotonic()
        await self._evaluate_auto_camera(gid)
        return vc

    async def _evaluate_auto_camera(self, guild_id: int) -> None:
        if not config.CAMERA_ENABLED or not config.CAMERA_AUTO_ENABLED:
            return
        if self.streamer.is_streaming(guild_id):
            return
        override = self._camera_manual_override.get(guild_id)
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return
        others_cam = sum(
            1
            for m in vc.channel.members
            if m.id != self.client.user.id and not m.bot and getattr(m.voice, "self_video", False)
        )
        is_on = cam_mod.camera_status(guild_id).get("active", False)
        if others_cam >= config.CAMERA_AUTO_MIN_OTHERS and not is_on and override is not False:
            atlas = camera_face.atlas_path(persona_id=persona_manager.active_id)
            if os.path.isfile(atlas):
                await cam_mod.start_camera(vc, atlas, mode="face", fps=config.CAMERA_FACE_FPS)
        elif others_cam < config.CAMERA_AUTO_MIN_OTHERS:
            if override is False:
                self._camera_manual_override[guild_id] = None
            if is_on and override is not True:
                await cam_mod.stop_camera(guild_id)

    async def handle_voice_state_update(self, member: Any, before: Any, after: Any) -> None:
        if member.bot or member.id == self.client.user.id:
            return
        guild = member.guild
        if not self.is_guild_allowed(guild.id):
            return

        # Auto-join when a human enters a voice channel
        if after.channel is not None and (before.channel is None or before.channel.id != after.channel.id):
            task = self._idle_tasks.pop(guild.id, None)
            if task and not task.done():
                task.cancel()
            vc = guild.voice_client
            if vc is None or not vc.is_connected():
                await self.join_voice_channel(after.channel)
                if config.PROACTIVE_GREETINGS:
                    name = member.display_name
                    user_directory.touch(member.id, name, getattr(member, "name", ""))
                    greeting = f"¡Hola {name}!" if persona_manager.active_id == "mika" else f"Buenas {name}, ¿todo bien?"
                    asyncio.create_task(self.speak_in_guild(guild.id, greeting, emotion="feliz"))

        # Check auto-camera and idle leave
        vc = guild.voice_client
        if vc is not None and vc.is_connected():
            await self._evaluate_auto_camera(guild.id)
            humans = [m for m in vc.channel.members if not m.bot and m.id != self.client.user.id]
            if not humans and guild.id not in self._idle_tasks:
                self._idle_tasks[guild.id] = asyncio.create_task(self._idle_disconnect(guild.id))

    async def _idle_disconnect(self, guild_id: int) -> None:
        await asyncio.sleep(max(0, config.IDLE_LEAVE_SECONDS))
        vc = self._get_vc(guild_id)
        if vc is None or not vc.is_connected():
            return
        humans = [m for m in vc.channel.members if not m.bot and m.id != self.client.user.id]
        if not humans:
            await self.handle_voice_control(guild_id, "leave")
        self._idle_tasks.pop(guild_id, None)

    async def handle_text_message(self, message: Any) -> None:
        if message.author.id == self.client.user.id or message.author.bot:
            return
        is_dm = message.guild is None
        if not is_dm and not self.is_guild_allowed(message.guild.id):
            return
        if not self.is_member_allowed(message.author):
            return

        author_name = message.author.display_name
        user_directory.touch(message.author.id, author_name, getattr(message.author, "name", ""))

        # Collect attached images if any
        attached_images: list[tuple[bytes, str]] = []
        for att in getattr(message, "attachments", None) or []:
            ctype = (getattr(att, "content_type", None) or "").lower()
            if ctype.startswith("image/"):
                try:
                    raw = await att.read()
                    attached_images.append((raw, ctype))
                    if is_dm:
                        ext = Path(att.filename).suffix.lstrip(".") or "jpg"
                        image_manifest.add_image(
                            raw,
                            ext,
                            description=message.content or att.filename,
                            tags=(message.content or "").split()[:6],
                            added_by=author_name,
                        )
                except Exception as e:
                    log.debug("Failed reading attachment: %s", e)

        content = (message.content or "").strip()
        if not content and not attached_images:
            return

        # In guild text channels, only trigger on wake-word, mention, or reply to us
        if not is_dm:
            is_reply_to_me = (
                message.reference is not None
                and getattr(message.reference.resolved, "author", None) is not None
                and message.reference.resolved.author.id == self.client.user.id
            )
            mentioned = self.client.user in (message.mentions or [])
            all_wakes = [
                w for pid in persona_manager.list_personas() for w in persona_manager.get(pid).wake_words
            ]
            if not (is_reply_to_me or mentioned or matches_wake_word(content, all_wakes)):
                return

        gid = message.guild.id if message.guild else 0
        res = await self.orchestrator.handle_message(
            guild_id=gid,
            channel_key=f"text:{message.channel.id}",
            speaker_name=author_name,
            text=content or "(envió una imagen)",
            is_voice=False,
            attached_images=attached_images or None,
        )
        if res is None:
            return

        if res.image_to_send and res.image_to_send.is_file():
            import discord

            await message.reply(res.text, file=discord.File(str(res.image_to_send)))
        else:
            await message.reply(res.text)

    async def _proactive_memory_loop(self) -> None:
        while True:
            await asyncio.sleep(120)
            if not config.PROACTIVE_MEMORY_QUESTIONS or sleep_state.is_sleeping():
                continue
            now = time.monotonic()
            for guild in list(self.client.guilds):
                vc = guild.voice_client
                if vc is None or not vc.is_connected():
                    continue
                if now - self._last_activity_ts.get(guild.id, 0.0) < 300:
                    continue
                humans = [m for m in vc.channel.members if not m.bot and m.id != self.client.user.id]
                if len(humans) != 1:
                    continue
                target = humans[0]
                asked = self._asked_memory_topics.setdefault(str(target.id), set())
                planned = plan_memory_question(
                    memory_store, persona_manager.active_id, target.display_name, asked_topics=asked
                )
                if planned:
                    topic_id, question = planned
                    asked.add(topic_id)
                    self._last_activity_ts[guild.id] = now
                    await self.speak_in_guild(guild.id, f"Che {target.display_name}, {question}", emotion="neutral")

    async def start_background_tasks(self) -> None:
        await self.relay.start()
        self._proactive_task = asyncio.create_task(self._proactive_memory_loop())


def run_bot() -> None:
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    if not config.USER_TOKEN:
        raise SystemExit("USER_TOKEN is empty in .env. Copy .env.example to .env and configure it.")

    import discord
    from mika.golive import video_compat
    from mika.voice import dave_patch, davey_compat

    discord.voice_state.davey = davey_compat  # type: ignore[attr-defined]
    discord.gateway.davey = davey_compat  # type: ignore[attr-defined]
    davey_compat.patch_reinit(discord.voice_state)
    video_compat.patch_discord_video()
    try:
        dave_patch.apply_dave_patch()
    except Exception as e:
        log.warning("dave_patch skipped: %s", e)

    client = discord.Client()
    runtime = MikaRuntime(client)

    @client.event
    async def on_ready() -> None:
        log.info(
            "Mika logged in as %s (persona=%s, wake_mode=%s, golive=%s)",
            client.user,
            persona_manager.active_id,
            config.WAKE_MODE,
            config.GOLIVE_MODE,
        )
        await runtime.start_background_tasks()

    @client.event
    async def on_voice_state_update(member: Any, before: Any, after: Any) -> None:
        await runtime.handle_voice_state_update(member, before, after)

    @client.event
    async def on_message(message: Any) -> None:
        await runtime.handle_text_message(message)

    client.run(config.USER_TOKEN)
