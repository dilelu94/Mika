"""Cloud STT pipeline: Gemini 2.5 Flash-Lite primary + Groq Whisper hedged fallback."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import wave
from typing import Optional

import aiohttp

from mika import config
from mika.brain.users import user_directory
from mika.keys import gemini_pool, groq_pool
from mika.voice.wake_text import is_stt_hallucination

log = logging.getLogger("mika.stt")

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
_GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

_STT_SYSTEM_PROMPT = (
    "Transcribí exactamente lo que se escucha en el audio en español rioplatense. "
    "Devolvé únicamente la transcripción literal sin comentarios, sin marcas de tiempo ni aclaraciones. "
    "Si no hay voz inteligible o solo hay ruido/silencio, devolvé una cadena vacía."
)


def pcm16_to_wav_bytes(pcm_16k: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_16k)
    return buf.getvalue()


async def _transcribe_gemini(wav_bytes: bytes) -> Optional[str]:
    api_key = gemini_pool.get_key()
    if not api_key:
        return None
    url = f"{_GEMINI_API_BASE}/{config.GEMINI_STT_MODEL}:generateContent?key={api_key}"
    # Rule: user turn sends ONLY audio inline_data (never member name lists -> prevents prompt echo)
    body = {
        "system_instruction": {"parts": [{"text": _STT_SYSTEM_PROMPT}]},
        "contents": [
            {
                "role": "user",
                "parts": [
                    {
                        "inline_data": {
                            "mime_type": "audio/wav",
                            "data": base64.b64encode(wav_bytes).decode("ascii"),
                        }
                    }
                ],
            }
        ],
        "generationConfig": {"temperature": 0.0, "maxOutputTokens": 256},
    }
    timeout = aiohttp.ClientTimeout(total=15.0)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=body) as resp:
                if resp.status == 429:
                    gemini_pool.mark_rate_limited(api_key)
                    return None
                if resp.status >= 400:
                    log.warning("Gemini STT HTTP %s", resp.status)
                    return None
                data = await resp.json()
                cands = data.get("candidates") or []
                if not cands:
                    return ""
                parts = (cands[0].get("content") or {}).get("parts") or []
                return "".join(p.get("text", "") for p in parts).strip()
    except Exception as e:
        log.warning("Gemini STT error: %s", e)
        return None


async def _transcribe_groq(wav_bytes: bytes) -> Optional[str]:
    api_key = groq_pool.get_key()
    if not api_key:
        return None
    timeout = aiohttp.ClientTimeout(total=15.0)
    form = aiohttp.FormData()
    form.add_field("file", wav_bytes, filename="audio.wav", content_type="audio/wav")
    form.add_field("model", "whisper-large-v3")
    form.add_field("language", "es")
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                _GROQ_TRANSCRIBE_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                data=form,
            ) as resp:
                if resp.status == 429:
                    groq_pool.mark_rate_limited(api_key)
                    return None
                if resp.status >= 400:
                    log.warning("Groq STT HTTP %s", resp.status)
                    return None
                data = await resp.json()
                return str(data.get("text") or "").strip()
    except Exception as e:
        log.warning("Groq STT error: %s", e)
        return None


async def transcribe_pcm(pcm_16k: bytes) -> Optional[str]:
    """Transcribe 16 kHz mono 16-bit PCM using Gemini primary + hedged Groq fallback."""
    if not pcm_16k:
        return None
    audio_secs = len(pcm_16k) / (16000 * 2)
    if audio_secs < 0.25:
        return None

    # Optional tail silence pad so Flash-Lite doesn't clip the final word
    pad_samples = int(max(0.0, config.STT_TAIL_PAD_SECONDS) * 16000)
    padded = pcm_16k + (b"\x00\x00" * pad_samples)
    wav_bytes = pcm16_to_wav_bytes(padded, 16000)

    gem_task = asyncio.create_task(_transcribe_gemini(wav_bytes))
    groq_task: Optional[asyncio.Task[Optional[str]]] = None

    text: Optional[str] = None
    try:
        if groq_pool.count() > 0:
            done, _ = await asyncio.wait({gem_task}, timeout=config.STT_HEDGE_SECONDS)
            if gem_task in done:
                text = gem_task.result()
            if text is None:
                groq_task = asyncio.create_task(_transcribe_groq(wav_bytes))
                pending = {t for t in (gem_task, groq_task) if not t.done()}
                if pending:
                    done2, pending2 = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                    for t in done2:
                        res = t.result()
                        if res is not None:
                            text = res
                            break
                    if text is None and pending2:
                        done3, _ = await asyncio.wait(pending2)
                        for t in done3:
                            res = t.result()
                            if res is not None:
                                text = res
                                break
        else:
            text = await gem_task
    finally:
        for t in (gem_task, groq_task):
            if t is not None and not t.done():
                t.cancel()

    if not text:
        return None

    veto = is_stt_hallucination(text, audio_secs)
    if veto:
        log.info("[STT] Vetoed hallucination (%s): %r", veto, text[:80])
        return None

    return user_directory.correct_stt_names(text).strip()
