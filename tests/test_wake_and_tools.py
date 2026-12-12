"""Tests for parameterized wake-word matching, hallucination guards, and orchestrator tools."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest

from mika.brain.image_dm import ImageManifest
from mika.brain.memory import MemoryStore
from mika.brain.orchestrator import CompanionOrchestrator, extract_emotion, sanitize_reply_text
from mika.brain.personas import PersonaManager
from mika.gemini_client import GeminiReply, ToolCall
from mika.voice.wake_text import is_stt_hallucination, matches_wake_word, trim_to_wake_word


def test_wake_word_matching_and_trimming() -> None:
    mika_wakes = ("mika", "che mika", "hey mika", "mica")
    assert matches_wake_word("che mika prendé la cámara", mika_wakes)
    assert matches_wake_word("Hola Mika cómo estás", mika_wakes)
    assert matches_wake_word("ey mica poné un video", mika_wakes)
    assert not matches_wake_word("hola gente todo bien", mika_wakes)

    trimmed = trim_to_wake_word("uh bueno che mika prendé la cámara", mika_wakes)
    assert trimmed.lower().startswith("che mika")

    indio_wakes = ("che indio", "chendio", "cheño")
    assert matches_wake_word("che indio contate algo", indio_wakes)
    assert not matches_wake_word("el indio solari", indio_wakes)


def test_hallucination_guards() -> None:
    assert is_stt_hallucination("00:01 hola 00:02 chau", 3.0) is not None
    assert is_stt_hallucination("si " * 12, 5.0) is not None
    assert is_stt_hallucination("hola mika todo bien", 2.0) is None


def test_emotion_extraction_and_sanitization() -> None:
    emo, text = extract_emotion("[emocion: sassy] Qué hacés perdido")
    assert emo == "sassy"
    assert text == "Qué hacés perdido"

    emo2, text2 = extract_emotion("[emocion: inventada] Hola")
    assert emo2 == "neutral"
    assert text2 == "Hola"

    cleaned = sanitize_reply_text("Dale <tool_code>switch_persona('indio')</tool_code> ahora cambio")
    assert "tool_code" not in cleaned
    assert "switch_persona" not in cleaned
    assert "Dale" in cleaned


class _FakeGeminiClient:
    def __init__(self, replies: list[GeminiReply]) -> None:
        self._replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def generate(self, **kwargs: Any) -> GeminiReply:
        self.calls.append(kwargs)
        return self._replies.pop(0)


@pytest.mark.asyncio
async def test_orchestrator_switches_persona_and_controls_camera_and_stream(tmp_path: Path) -> None:
    personas = PersonaManager(state_path=tmp_path / "p.json")
    memory = MemoryStore(memory_dir=tmp_path / "mem", shared=False)
    images = ImageManifest(images_dir=tmp_path / "img")

    fake_client = _FakeGeminiClient(
        [
            GeminiReply(
                text="",
                tool_calls=[
                    ToolCall("switch_persona", {"persona": "indio", "frase": "Ahí entro yo, papá."}),
                    ToolCall(
                        "camera_control",
                        {"action": "set_background", "background": "#1a1b26", "frase": "Fondo cambiado."},
                    ),
                    ToolCall("start_stream", {"query_or_url": "https://example.com/live.m3u8", "frase": "Va el stream."}),
                    ToolCall("save_memory", {"user": "Lucas", "fact": "Le gusta el rock", "frase": "Anotado."}),
                ],
            )
        ]
    )

    events: list[tuple] = []
    orch = CompanionOrchestrator(client=fake_client, personas=personas, memory=memory, images=images)

    async def _on_switch(pid: str, gid: int) -> None:
        events.append(("switch", pid, gid))

    async def _on_cam(gid: int, action: str, model: str, bg: str) -> str:
        events.append(("cam", gid, action, bg))
        return "ok"

    async def _on_stream(gid: int, url: str) -> str:
        events.append(("stream", gid, url))
        return "Transmitiendo"

    orch.on_persona_switched = _on_switch
    orch.on_camera_control = _on_cam
    orch.on_start_stream = _on_stream

    res = await orch.handle_message(
        guild_id=999,
        channel_key="voice:999",
        speaker_name="Lucas",
        text="Cambiate al indio y poné el stream",
        is_voice=True,
    )
    assert res is not None
    assert res.persona_id == "indio"
    assert personas.active_id == "indio"
    assert res.text == "Ahí entro yo, papá."
    assert ("switch", "indio", 999) in events
    assert ("cam", 999, "set_background", "#1a1b26") in events
    assert ("stream", 999, "https://example.com/live.m3u8") in events
    assert len(memory.get_user_facts("indio", "Lucas")["datos_confirmados"]) == 1


@pytest.mark.asyncio
async def test_orchestrator_watch_stream_runs_vision_synthesis(tmp_path: Path) -> None:
    personas = PersonaManager(state_path=tmp_path / "p.json")
    memory = MemoryStore(memory_dir=tmp_path / "mem", shared=False)
    fake_client = _FakeGeminiClient(
        [
            GeminiReply(text="", tool_calls=[ToolCall("watch_stream", {"target": "Lucas"})]),
            GeminiReply(text="[emocion: feliz] ¡Qué buen gameplay estás metiendo!"),
        ]
    )
    orch = CompanionOrchestrator(client=fake_client, personas=personas, memory=memory)

    async def _watch(_gid: int, _target: str) -> Optional[bytes]:
        return b"\xff\xd8\xff\xe0FAKEJPEG"

    orch.on_watch_stream = _watch
    res = await orch.handle_message(
        guild_id=1, channel_key="voice:1", speaker_name="Lucas", text="Mika mirá mi stream", is_voice=True
    )
    assert res is not None
    assert res.emotion == "feliz"
    assert "gameplay" in res.text
    assert len(fake_client.calls) == 2
    assert fake_client.calls[1]["image_parts"] == [(b"\xff\xd8\xff\xe0FAKEJPEG", "image/jpeg")]


def test_openai_compat_response_parser() -> None:
    from mika.gemini_client import GeminiClient

    payload = {
        "choices": [
            {
                "message": {
                    "content": "[emocion: feliz] Hola!",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "switch_persona",
                                "arguments": '{"persona": "indio", "frase": "Ahí voy."}',
                            }
                        }
                    ],
                }
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
    parsed = GeminiClient._parse_openai_response(payload, "custom-model")
    assert parsed.text == "[emocion: feliz] Hola!"
    assert parsed.tool_calls[0].name == "switch_persona"
    assert parsed.tool_calls[0].args["persona"] == "indio"

