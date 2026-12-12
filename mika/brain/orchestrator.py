"""In-process LLM companion orchestrator for Mika / Indio."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from mika.brain.image_dm import ImageManifest, image_manifest
from mika.brain.memory import MemoryStore, memory_store
from mika.brain.moods import format_datetime_block, get_mood_block, sleep_state
from mika.brain.personas import PersonaManager, persona_manager
from mika.brain.tools import COMPANION_TOOLS
from mika.gemini_client import GeminiClient, gemini_client

log = logging.getLogger("mika.orchestrator")

VALID_EMOTIONS = {"neutral", "feliz", "enojado", "triste", "sassy"}

_EMOTION_RE = re.compile(r"^\s*\[(?:emocion|emoción)\s*:\s*([a-záéíóúñ]+)\]\s*", re.IGNORECASE)
_XML_CALL_RE = re.compile(r"<(?:tool_code|call|function_call)[^>]*>.*?</(?:tool_code|call|function_call)>", re.DOTALL | re.IGNORECASE)
_PY_CALL_RE = re.compile(
    r"\b(?:switch_persona|camera_control|watch_stream|watch_camera|start_stream|stop_stream|"
    r"stream_status|voice_control|save_memory|use_image|set_voice_effect|get_voice_context)\s*\([^)]*\)",
    re.IGNORECASE,
)


@dataclass
class OrchestratorResult:
    text: str
    emotion: str = "neutral"
    voice_effect: str = "normal"
    image_to_send: Optional[Path] = None
    persona_id: str = "mika"
    actions_executed: list[str] = field(default_factory=list)


def extract_emotion(text: str) -> tuple[str, str]:
    """Extract leading `[emocion: X]` tag and return `(emotion, clean_text)`."""
    if not text:
        return "neutral", ""
    m = _EMOTION_RE.match(text)
    if not m:
        return "neutral", text.strip()
    emo = m.group(1).strip().lower()
    if emo not in VALID_EMOTIONS:
        emo = "neutral"
    return emo, text[m.end() :].strip()


def sanitize_reply_text(text: str) -> str:
    """Strip any leaked Python or XML tool-call syntax from model text."""
    if not text:
        return ""
    cleaned = _XML_CALL_RE.sub("", text)
    cleaned = _PY_CALL_RE.sub("", cleaned)
    cleaned = re.sub(r"```[\s\S]*?```", "", cleaned)
    return " ".join(cleaned.split()).strip()


class CompanionOrchestrator:
    """Coordinates persona prompts, memory, tools, vision, and TTS-ready replies."""

    def __init__(
        self,
        *,
        client: Optional[GeminiClient] = None,
        personas: Optional[PersonaManager] = None,
        memory: Optional[MemoryStore] = None,
        images: Optional[ImageManifest] = None,
    ) -> None:
        self.client = client or gemini_client
        self.personas = personas or persona_manager
        self.memory = memory or memory_store
        self.images = images or image_manifest
        self.active_voice_effect: str = "normal"

        # Runtime hooks registered by mika.bot (all optional for unit tests)
        self.on_persona_switched: Optional[Callable[[str, int], Awaitable[None]]] = None
        self.on_camera_control: Optional[Callable[[int, str, str, str], Awaitable[str]]] = None
        self.on_watch_stream: Optional[Callable[[int, str], Awaitable[Optional[bytes]]]] = None
        self.on_watch_camera: Optional[Callable[[int, str], Awaitable[Optional[bytes]]]] = None
        self.on_start_stream: Optional[Callable[[int, str], Awaitable[str]]] = None
        self.on_stop_stream: Optional[Callable[[int], Awaitable[str]]] = None
        self.on_stream_status: Optional[Callable[[int], Awaitable[str]]] = None
        self.on_voice_control: Optional[Callable[[int, str, str], Awaitable[str]]] = None
        self.on_get_voice_context: Optional[Callable[[int], Awaitable[str]]] = None

    async def handle_message(
        self,
        *,
        guild_id: int,
        channel_key: str,
        speaker_name: str,
        text: str,
        is_voice: bool = False,
        voice_members: Optional[list[str]] = None,
        attached_images: Optional[list[tuple[bytes, str]]] = None,
    ) -> Optional[OrchestratorResult]:
        if sleep_state.is_sleeping():
            return None

        persona = self.personas.active
        prefix = "[voz] " if is_voice else ""
        user_turn_text = f"{prefix}{speaker_name}: {text.strip()}"

        # Build volatile context (sent in user turn to preserve Gemini prompt cache)
        voice_ctx = ""
        if self.on_get_voice_context and guild_id:
            try:
                voice_ctx = await self.on_get_voice_context(guild_id)
            except Exception as e:
                log.debug("Voice context hook failed: %s", e)

        from mika.golive.backgrounds import list_backgrounds

        avail_chars = ", ".join(self.personas.list_personas())
        avail_bgs = ", ".join(b["id"] for b in list_backgrounds())

        active_users = list(set(([speaker_name] + (voice_members or []))))
        volatile_parts = [
            format_datetime_block(),
            get_mood_block(),
            f"[PERSONAJES DISPONIBLES: {avail_chars}]",
            f"[FONDOS DISPONIBLES: {avail_bgs}]",
            self.memory.render_for_prompt(persona.id, active_users=active_users),
        ]
        if voice_ctx:
            volatile_parts.append(f"[CONTEXTO DE VOZ: {voice_ctx}]")
        volatile_context = "\n".join(p for p in volatile_parts if p)

        history = self.memory.get_history(persona.id, channel_key)
        contents = history + [{"role": "user", "parts": [{"text": user_turn_text}]}]

        reply = await self.client.generate(
            system_prompt=persona.system_prompt,
            contents=contents,
            volatile_context=volatile_context,
            tools=COMPANION_TOOLS,
            image_parts=attached_images,
        )

        actions_executed: list[str] = []
        image_to_send: Optional[Path] = None
        fallback_frase: str = ""
        vision_images: list[tuple[bytes, str]] = []
        tool_notes: list[str] = []

        for call in reply.tool_calls:
            name = call.name
            args = call.args or {}
            frase = str(args.get("frase") or "").strip()
            if frase and not fallback_frase:
                fallback_frase = frase

            if name == "switch_persona":
                target = str(args.get("persona") or "").strip().lower()
                try:
                    persona = self.personas.switch(target)
                    actions_executed.append(f"switch_persona:{persona.id}")
                    if self.on_persona_switched:
                        await self.on_persona_switched(persona.id, guild_id)
                except ValueError as e:
                    tool_notes.append(str(e))

            elif name == "camera_control":
                action = str(args.get("action") or "status").strip().lower()
                model = str(args.get("model") or "").strip().lower()
                bg = str(args.get("background") or "").strip()
                actions_executed.append(f"camera:{action}")
                if self.on_camera_control:
                    status_msg = await self.on_camera_control(guild_id, action, model, bg)
                    if status_msg:
                        tool_notes.append(f"Cámara: {status_msg}")

            elif name == "watch_stream":
                target = str(args.get("target") or "").strip()
                actions_executed.append("watch_stream")
                if self.on_watch_stream:
                    img = await self.on_watch_stream(guild_id, target)
                    if img:
                        vision_images.append((img, "image/jpeg"))
                        tool_notes.append("Captura del stream obtenida correctamente.")
                    else:
                        tool_notes.append("No se encontró ningún stream activo en el canal de voz.")

            elif name == "watch_camera":
                target = str(args.get("target") or "").strip()
                actions_executed.append("watch_camera")
                if self.on_watch_camera:
                    img = await self.on_watch_camera(guild_id, target)
                    if img:
                        vision_images.append((img, "image/jpeg"))
                        tool_notes.append("Captura de la cámara obtenida correctamente.")
                    else:
                        tool_notes.append("No se encontró ninguna cámara activa en el canal de voz.")

            elif name == "start_stream":
                q = str(args.get("query_or_url") or "").strip()
                actions_executed.append(f"start_stream:{q[:40]}")
                if self.on_start_stream and q:
                    msg = await self.on_start_stream(guild_id, q)
                    tool_notes.append(msg)

            elif name == "stop_stream":
                actions_executed.append("stop_stream")
                if self.on_stop_stream:
                    msg = await self.on_stop_stream(guild_id)
                    tool_notes.append(msg)

            elif name == "stream_status":
                actions_executed.append("stream_status")
                if self.on_stream_status:
                    tool_notes.append(await self.on_stream_status(guild_id))

            elif name == "voice_control":
                action = str(args.get("action") or "").strip().lower()
                track = str(args.get("track") or "").strip()
                actions_executed.append(f"voice:{action}")
                if self.on_voice_control:
                    msg = await self.on_voice_control(guild_id, action, track)
                    if msg:
                        tool_notes.append(msg)

            elif name == "save_memory":
                u = str(args.get("user") or speaker_name).strip()
                fact = str(args.get("fact") or "").strip()
                topic = str(args.get("topic") or "").strip()
                res = self.memory.record_confirmed_fact(persona.id, u, fact, topic=topic)
                actions_executed.append(f"save_memory:{u}")
                if res.get("saved"):
                    tool_notes.append(f"Dato guardado sobre {u}.")

            elif name == "use_image":
                if not attached_images:
                    q = str(args.get("query") or "").strip()
                    found = self.images.search(q)
                    if found:
                        image_to_send = found
                        actions_executed.append(f"use_image:{found.name}")

            elif name == "set_voice_effect":
                eff = str(args.get("effect") or "normal").strip().lower()
                self.active_voice_effect = eff
                actions_executed.append(f"voice_effect:{eff}")

            elif name == "get_voice_context":
                actions_executed.append("get_voice_context")
                if self.on_get_voice_context:
                    tool_notes.append(await self.on_get_voice_context(guild_id))

            elif name == "play_game":
                from mika.games.engine import game_engine

                g = str(args.get("game") or "").strip().lower()
                act = str(args.get("action") or "start").strip().lower()
                inp = str(args.get("input_text") or "").strip()
                actions_executed.append(f"play_game:{g}")
                game_res = game_engine.play(
                    channel_key=channel_key,
                    player_name=speaker_name,
                    game=g,
                    action=act,
                    input_text=inp,
                    voice_members=voice_members,
                )
                tool_notes.append(game_res)

        final_raw_text = reply.text

        # Second synthesis pass when vision images or query tools need commentary
        if vision_images or (not final_raw_text and not fallback_frase and tool_notes):
            synth_note = "\n".join(tool_notes)
            synth_reply = await self.client.generate(
                system_prompt=persona.system_prompt,
                contents=contents
                + [
                    {
                        "role": "user",
                        "parts": [
                            {
                                "text": (
                                    f"[RESULTADO DE HERRAMIENTAS]\n{synth_note}\n"
                                    "Respondé ahora en personaje comentando lo que viste o el resultado."
                                )
                            }
                        ],
                    }
                ],
                image_parts=vision_images or None,
                tools=None,
            )
            final_raw_text = synth_reply.text

        emotion, stripped = extract_emotion(final_raw_text)
        clean_text = sanitize_reply_text(stripped)
        if not clean_text and fallback_frase:
            clean_text = sanitize_reply_text(fallback_frase)
        if not clean_text:
            clean_text = "Dale, ahí va." if persona.id == "mika" else "Listo, papá."

        # Record clean short-term turns
        self.memory.add_turn(persona.id, channel_key, "user", user_turn_text)
        self.memory.add_turn(persona.id, channel_key, "model", clean_text)

        return OrchestratorResult(
            text=clean_text,
            emotion=emotion,
            voice_effect=self.active_voice_effect,
            image_to_send=image_to_send,
            persona_id=persona.id,
            actions_executed=actions_executed,
        )
