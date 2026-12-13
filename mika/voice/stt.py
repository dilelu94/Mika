"""Cloud STT pipeline: Gemini (default) + configurable OpenAI-compatible audio endpoint."""

from __future__ import annotations

import base64
import io
import logging
import wave
from typing import Optional

import aiohttp

from mika import config
from mika.brain.users import user_directory
from mika.keys import gemini_pool, stt_pool
from mika.voice.wake_text import is_stt_hallucination

log = logging.getLogger("mika.stt")

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

_STT_SYSTEM_PROMPT_ES = (
    "Transcribí exactamente lo que se escucha en el audio en español rioplatense. "
    "Devolvé únicamente la transcripción literal sin comentarios, sin marcas de tiempo ni aclaraciones. "
    "Si no hay voz inteligible o solo hay ruido/silencio, devolvé una cadena vacía."
)

_STT_SYSTEM_PROMPT_EN = (
    "Transcribe verbatim what is spoken in the audio in English. "
    "Return only the exact transcription with no commentary, timestamps, or extra text. "
    "If there is no intelligible speech or only noise/silence, return an empty string."
)


def _get_stt_system_prompt() -> str:
    if config.STT_PROMPT:
        return config.STT_PROMPT
    lang = (config.STT_LANG or "es").lower()
    if lang.startswith("en"):
        return _STT_SYSTEM_PROMPT_EN
    if lang.startswith("es"):
        return _STT_SYSTEM_PROMPT_ES
    return (
        f"Transcribe verbatim what is spoken in the audio (language code: {lang}). "
        "Return only the literal transcription with no commentary or timestamps. "
        "If there is no intelligible speech, return an empty string."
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
    # User turn sends ONLY audio inline_data (never member name lists -> prevents prompt echo)
    body = {
        "system_instruction": {"parts": [{"text": _get_stt_system_prompt()}]},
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


async def _transcribe_openai_compat(wav_bytes: bytes) -> Optional[str]:
    base_url = (config.STT_BASE_URL or config.LLM_BASE_URL or "https://api.openai.com/v1").rstrip("/")
    api_key = stt_pool.get_key() or "local"
    timeout = aiohttp.ClientTimeout(total=20.0)
    form = aiohttp.FormData()
    form.add_field("file", wav_bytes, filename="audio.wav", content_type="audio/wav")
    form.add_field("model", config.STT_MODEL)
    form.add_field("language", config.STT_LANG or "es")
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{base_url}/audio/transcriptions",
                headers={"Authorization": f"Bearer {api_key}"},
                data=form,
            ) as resp:
                if resp.status == 429:
                    stt_pool.mark_rate_limited(api_key)
                    return None
                if resp.status >= 400:
                    log.warning("STT HTTP %s", resp.status)
                    return None
                data = await resp.json()
                return str(data.get("text") or "").strip()
    except Exception as e:
        log.warning("OpenAI-compat STT error: %s", e)
        return None


async def transcribe_pcm(pcm_16k: bytes) -> Optional[str]:
    """Transcribe 16 kHz mono 16-bit PCM using Gemini (default) or any configured STT API."""
    if not pcm_16k:
        return None
    audio_secs = len(pcm_16k) / (16000 * 2)
    if audio_secs < 0.25:
        return None

    pad_samples = int(max(0.0, config.STT_TAIL_PAD_SECONDS) * 16000)
    padded = pcm_16k + (b"\x00\x00" * pad_samples)
    wav_bytes = pcm16_to_wav_bytes(padded, 16000)

    if config.STT_PROVIDER != "gemini" or config.STT_BASE_URL:
        text = await _transcribe_openai_compat(wav_bytes)
    else:
        text = await _transcribe_gemini(wav_bytes)

    if not text:
        return None

    veto = is_stt_hallucination(text, audio_secs)
    if veto:
        log.info("[STT] Vetoed hallucination (%s): %r", veto, text[:80])
        return None

    return user_directory.correct_stt_names(text).strip()
