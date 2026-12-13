"""Tests for .env-driven configuration and dual persona switching (Mika <-> Indio)."""

from __future__ import annotations

from pathlib import Path

import pytest

from mika.brain.personas import PersonaManager


def test_default_persona_is_mika_and_switches_to_indio(tmp_path: Path) -> None:
    state_file = tmp_path / "active_persona.json"
    mgr = PersonaManager(state_path=state_file)

    assert mgr.active_id == "mika"
    assert mgr.active.gender == "female"
    assert "mika" in mgr.active.wake_words
    assert mgr.active.enable_svea is False

    indio = mgr.switch("indio")
    assert indio.id == "indio"
    assert indio.gender == "male"
    assert mgr.active_id == "indio"
    assert state_file.is_file()

    # Reloading from disk preserves active persona
    mgr2 = PersonaManager(state_path=state_file)
    assert mgr2.active_id == "indio"

    # Switch back to Mika
    mika = mgr2.switch("mika")
    assert mika.id == "mika"


def test_unknown_persona_raises(tmp_path: Path) -> None:
    mgr = PersonaManager(state_path=tmp_path / "p.json")
    with pytest.raises(ValueError):
        mgr.switch("unknown_persona")


def test_persona_prompt_hot_reloads_from_file(tmp_path: Path) -> None:
    from dataclasses import replace

    prompt_file = tmp_path / "custom_mika.md"
    prompt_file.write_text("Sos Mika en modo chill.", encoding="utf-8")

    mgr = PersonaManager(state_path=tmp_path / "p.json")
    custom = replace(mgr.active, prompt_file=str(prompt_file))
    assert custom.system_prompt == "Sos Mika en modo chill."

    # Editing the file updates the prompt immediately without restart
    prompt_file.write_text("Sos Mika en modo sarcástica.", encoding="utf-8")
    assert custom.system_prompt == "Sos Mika en modo sarcástica."


def test_configurable_language_timezone_and_schedule_hours(monkeypatch, tmp_path: Path) -> None:
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from mika import config
    from mika.brain import moods
    from mika.golive import backgrounds
    from mika.voice import stt

    monkeypatch.setattr(config, "LANGUAGE", "en")
    monkeypatch.setattr(config, "TIMEZONE", "UTC")
    monkeypatch.setattr(config, "STT_LANG", "en")
    monkeypatch.setattr(config, "STT_PROMPT", "")

    block = moods.format_datetime_block()
    assert "[CURRENT DATE AND TIME:" in block
    assert "(UTC)" in block
    assert "Always reply in English" in block
    assert "English" in stt._get_stt_system_prompt()

    bg_dir = tmp_path / "bgs"
    bg_dir.mkdir()
    for name in ("cozy_sleepy.jpg", "morning_cafe.jpg", "sunset_rooftop.jpg", "bedroom_night.jpg"):
        (bg_dir / name).write_bytes(b"img")

    monkeypatch.setattr(config, "MORNING_START_HOUR", 8)
    monkeypatch.setattr(config, "SUNSET_START_HOUR", 18)
    monkeypatch.setattr(config, "NIGHT_START_HOUR", 22)
    monkeypatch.setattr(moods, "get_active_super_special_day", lambda _dt=None: None)
    monkeypatch.setattr(backgrounds, "get_active_super_special_day", lambda _dt=None: None)

    dt_morning = datetime(2026, 5, 12, 9, 0, tzinfo=ZoneInfo("UTC"))
    assert backgrounds.pick_occasion_background(dt_morning, bg_dir=bg_dir).endswith("morning_cafe.jpg")
    dt_sunset = datetime(2026, 5, 12, 19, 0, tzinfo=ZoneInfo("UTC"))
    assert backgrounds.pick_occasion_background(dt_sunset, bg_dir=bg_dir).endswith("sunset_rooftop.jpg")


def test_custom_character_auto_includes_avatar_name_in_wake_words(tmp_path: Path) -> None:
    import json
    from mika.voice.wake_text import matches_wake_word

    chars_dir = tmp_path / "chars"
    chars_dir.mkdir()
    (chars_dir / "hana.json").write_text(
        json.dumps({"id": "hana", "display_name": "Hana", "wake_words": []}),
        encoding="utf-8",
    )

    mgr = PersonaManager(state_path=tmp_path / "state.json", characters_dir=chars_dir)
    hana = mgr.get("hana")
    assert "hana" in hana.wake_words
    assert matches_wake_word("Hana, qué hora es?", hana.wake_words)
    assert matches_wake_word("Mika, contá un chiste", mgr.get("mika").wake_words)
    assert matches_wake_word("Indio, contá un chiste", mgr.get("indio").wake_words)


