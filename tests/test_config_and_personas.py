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

