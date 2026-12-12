"""Async Gemini generateContent client with sticky key pool and prompt caching."""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp

from mika import config
from mika.keys import gemini_pool

log = logging.getLogger("mika.gemini")

_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


@dataclass
class ToolCall:
    name: str
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class GeminiReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    cached_tokens: int = 0
    prompt_tokens: int = 0
    output_tokens: int = 0
    model: str = ""


class GeminiClient:
    """Async REST wrapper around Gemini `generateContent`."""

    def __init__(self, timeout_seconds: float = 45.0) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    async def generate(
        self,
        *,
        system_prompt: str,
        contents: list[dict[str, Any]],
        volatile_context: str = "",
        tools: Optional[list[dict[str, Any]]] = None,
        image_parts: Optional[list[tuple[bytes, str]]] = None,
        model: Optional[str] = None,
        temperature: float = 0.85,
        max_output_tokens: int = 700,
    ) -> GeminiReply:
        model_name = model or config.GEMINI_CHAT_MODEL

        # Clone contents so we never mutate caller's history list
        payload_contents: list[dict[str, Any]] = [
            {"role": c["role"], "parts": list(c["parts"])} for c in contents
        ]

        # Append volatile_context and image_parts to the final user turn so the
        # system_instruction + tools prefix stays byte-stable for prompt caching.
        extra_parts: list[dict[str, Any]] = []
        if volatile_context:
            extra_parts.append({"text": f"\n{volatile_context}"})
        if image_parts:
            for raw_bytes, mime_type in image_parts:
                extra_parts.append(
                    {
                        "inline_data": {
                            "mime_type": mime_type or "image/jpeg",
                            "data": base64.b64encode(raw_bytes).decode("ascii"),
                        }
                    }
                )
        if extra_parts:
            if payload_contents and payload_contents[-1].get("role") == "user":
                payload_contents[-1]["parts"].extend(extra_parts)
            else:
                payload_contents.append({"role": "user", "parts": extra_parts})

        body: dict[str, Any] = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": payload_contents,
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_output_tokens,
            },
        }
        if tools:
            body["tools"] = [{"function_declarations": tools}]

        attempts = max(1, min(gemini_pool.count(), 4))
        last_err: Optional[Exception] = None

        async with aiohttp.ClientSession(timeout=self._timeout) as session:
            for _ in range(attempts):
                api_key = gemini_pool.get_key()
                if not api_key:
                    raise RuntimeError("No GEMINI_API_KEYS configured in .env")
                url = f"{_API_BASE}/{model_name}:generateContent?key={api_key}"
                try:
                    async with session.post(url, json=body) as resp:
                        if resp.status == 429:
                            gemini_pool.mark_rate_limited(api_key)
                            last_err = RuntimeError("Gemini 429 rate limit")
                            continue
                        if resp.status in (401, 403):
                            gemini_pool.mark_invalid(api_key)
                            last_err = RuntimeError(f"Gemini auth error {resp.status}")
                            continue
                        if resp.status >= 400:
                            err_text = await resp.text()
                            last_err = RuntimeError(f"Gemini HTTP {resp.status}: {err_text[:300]}")
                            log.warning("Gemini error %s: %s", resp.status, err_text[:200])
                            continue
                        data = await resp.json()
                        return self._parse_response(data, model_name)
                except Exception as e:
                    last_err = e
                    log.warning("Gemini request failed: %s", e)

        raise last_err or RuntimeError("Gemini generation failed")

    @staticmethod
    def _parse_response(data: dict[str, Any], model_name: str) -> GeminiReply:
        text_chunks: list[str] = []
        calls: list[ToolCall] = []

        candidates = data.get("candidates") or []
        if candidates:
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            for p in parts:
                if "text" in p and p["text"]:
                    text_chunks.append(p["text"])
                if "functionCall" in p:
                    fc = p["functionCall"]
                    calls.append(
                        ToolCall(
                            name=str(fc.get("name") or ""),
                            args=dict(fc.get("args") or {}),
                        )
                    )

        usage = data.get("usageMetadata") or {}
        return GeminiReply(
            text="".join(text_chunks).strip(),
            tool_calls=calls,
            cached_tokens=int(usage.get("cachedContentTokenCount") or 0),
            prompt_tokens=int(usage.get("promptTokenCount") or 0),
            output_tokens=int(usage.get("candidatesTokenCount") or 0),
            model=model_name,
        )


gemini_client = GeminiClient()
