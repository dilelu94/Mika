"""Async LLM client supporting Gemini (default) and any OpenAI-compatible API."""

from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Optional

import aiohttp

from mika import config
from mika.keys import gemini_pool, llm_pool

log = logging.getLogger("mika.llm")

_GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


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
    """Async REST client supporting Gemini `generateContent` and OpenAI-compatible `/chat/completions`."""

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
        if config.LLM_PROVIDER != "gemini" or config.LLM_BASE_URL:
            return await self._generate_openai_compat(
                system_prompt=system_prompt,
                contents=contents,
                volatile_context=volatile_context,
                tools=tools,
                image_parts=image_parts,
                model=model or config.LLM_MODEL,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
        return await self._generate_gemini(
            system_prompt=system_prompt,
            contents=contents,
            volatile_context=volatile_context,
            tools=tools,
            image_parts=image_parts,
            model=model or config.GEMINI_CHAT_MODEL,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    async def _generate_gemini(
        self,
        *,
        system_prompt: str,
        contents: list[dict[str, Any]],
        volatile_context: str,
        tools: Optional[list[dict[str, Any]]],
        image_parts: Optional[list[tuple[bytes, str]]],
        model: str,
        temperature: float,
        max_output_tokens: int,
    ) -> GeminiReply:
        payload_contents: list[dict[str, Any]] = [
            {"role": c["role"], "parts": list(c["parts"])} for c in contents
        ]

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
                url = f"{_GEMINI_API_BASE}/{model}:generateContent?key={api_key}"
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
                        return self._parse_gemini_response(data, model)
                except Exception as e:
                    last_err = e
                    log.warning("Gemini request failed: %s", e)

        raise last_err or RuntimeError("Gemini generation failed")

    async def _generate_openai_compat(
        self,
        *,
        system_prompt: str,
        contents: list[dict[str, Any]],
        volatile_context: str,
        tools: Optional[list[dict[str, Any]]],
        image_parts: Optional[list[tuple[bytes, str]]],
        model: str,
        temperature: float,
        max_output_tokens: int,
    ) -> GeminiReply:
        base_url = (config.LLM_BASE_URL or "https://api.openai.com/v1").rstrip("/")
        url = f"{base_url}/chat/completions"

        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for idx, c in enumerate(contents):
            role = "assistant" if c.get("role") == "model" else "user"
            text_val = "".join(p.get("text", "") for p in c.get("parts") or [])
            is_last_user = idx == len(contents) - 1 and role == "user"
            if is_last_user and volatile_context:
                text_val = f"{text_val}\n{volatile_context}".strip()
            if is_last_user and image_parts:
                parts_list: list[dict[str, Any]] = [{"type": "text", "text": text_val}]
                for raw_bytes, mime_type in image_parts:
                    b64 = base64.b64encode(raw_bytes).decode("ascii")
                    parts_list.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type or 'image/jpeg'};base64,{b64}"},
                        }
                    )
                messages.append({"role": role, "content": parts_list})
            else:
                messages.append({"role": role, "content": text_val})

        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_output_tokens,
        }
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": _lowercase_schema_types(t.get("parameters") or {}),
                    },
                }
                for t in tools
            ]

        api_key = llm_pool.get_key() or "local"
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        async with aiohttp.ClientSession(timeout=self._timeout) as session:
            async with session.post(url, json=body, headers=headers) as resp:
                if resp.status >= 400:
                    err_text = await resp.text()
                    raise RuntimeError(f"LLM HTTP {resp.status}: {err_text[:300]}")
                data = await resp.json()
                return self._parse_openai_response(data, model)

    @staticmethod
    def _parse_gemini_response(data: dict[str, Any], model_name: str) -> GeminiReply:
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

    @staticmethod
    def _parse_openai_response(data: dict[str, Any], model_name: str) -> GeminiReply:
        choices = data.get("choices") or []
        if not choices:
            return GeminiReply(model=model_name)
        msg = choices[0].get("message") or {}
        text = str(msg.get("content") or "").strip()
        calls: list[ToolCall] = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                parsed_args = {}
            calls.append(ToolCall(name=str(fn.get("name") or ""), args=parsed_args))
        usage = data.get("usage") or {}
        return GeminiReply(
            text=text,
            tool_calls=calls,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            model=model_name,
        )


def _lowercase_schema_types(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k == "type" and isinstance(v, str):
                out[k] = v.lower()
            else:
                out[k] = _lowercase_schema_types(v)
        return out
    if isinstance(obj, list):
        return [_lowercase_schema_types(i) for i in obj]
    return obj


gemini_client = GeminiClient()
