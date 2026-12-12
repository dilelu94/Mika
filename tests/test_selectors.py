"""Tests for dynamic occasion background selector and extensible character registry."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from mika.brain.personas import PersonaManager
from mika.golive.backgrounds import list_backgrounds, pick_occasion_background, resolve_background_spec
from mika.golive.camera_face import CameraAtlas

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_occasion_background_selector_by_hour_and_special_days() -> None:
    bgs = {b["id"] for b in list_backgrounds()}
    assert {
        "auto",
        "gradient",
        "bedroom_night",
        "morning_cafe",
        "sunset_rooftop",
        "rainy_window",
        "cyberpunk_neon",
        "drama_stage",
        "cozy_sleepy",
    } <= bgs

    # Normal morning -> morning_cafe
    with patch("mika.golive.backgrounds.get_active_super_special_day", return_value=None):
        assert Path(pick_occasion_background(datetime(2026, 6, 10, 9, 30))).stem == "morning_cafe"
        # Golden hour sunset -> sunset_rooftop
        assert Path(pick_occasion_background(datetime(2026, 6, 10, 18, 45))).stem == "sunset_rooftop"
        # Friday night -> cyberpunk_neon
        assert Path(pick_occasion_background(datetime(2026, 6, 12, 22, 30))).stem == "cyberpunk_neon"
        # Late night -> cozy_sleepy
        assert Path(pick_occasion_background(datetime(2026, 6, 10, 3, 15))).stem == "cozy_sleepy"
        # Sad emotion override -> rainy_window
        assert Path(pick_occasion_background(datetime(2026, 6, 10, 15, 0), emotion="triste")).stem == "rainy_window"

    # Special day overrides -> drama_stage / cozy_sleepy
    with patch(
        "mika.golive.backgrounds.get_active_super_special_day",
        return_value=("super_dramatica", "Drama!"),
    ):
        assert Path(pick_occasion_background(datetime(2026, 6, 10, 10, 0))).stem == "drama_stage"

    # Short stem resolution works
    resolved = resolve_background_spec("cyberpunk_neon")
    assert Path(resolved).is_file() and Path(resolved).stem == "cyberpunk_neon"


def test_extensible_character_selector_discovers_custom_characters(tmp_path: Path) -> None:
    chars_dir = tmp_path / "characters"
    chars_dir.mkdir()
    prompt_file = tmp_path / "hana.md"
    prompt_file.write_text("Sos Hana, una streamer gamer re manija.", encoding="utf-8")

    (chars_dir / "hana.json").write_text(
        json.dumps(
            {
                "id": "hana",
                "display_name": "Hana",
                "gender": "female",
                "description": "Streamer gamer personalizada",
                "prompt_file": str(prompt_file),
                "voice": "Rebeca",
                "wake_words": ["hana", "che hana"],
            }
        ),
        encoding="utf-8",
    )

    mgr = PersonaManager(state_path=tmp_path / "state.json", characters_dir=chars_dir)
    assert set(mgr.list_personas()) >= {"mika", "indio", "hana"}

    hana = mgr.switch("hana")
    assert hana.id == "hana"
    assert hana.display_name == "Hana"
    assert hana.voice == "Rebeca"
    assert hana.system_prompt == "Sos Hana, una streamer gamer re manija."


def test_mika_atlas_applies_auto_and_named_occasion_backgrounds() -> None:
    atlas = CameraAtlas(str(REPO_ROOT / "data" / "camera" / "mika_garabato.npz"))
    assert atlas.set_background("morning_cafe") is True
    morning_corner = atlas.base_for("neutral")[5, 5].copy()
    assert atlas.set_background("cozy_sleepy") is True
    night_corner = atlas.base_for("neutral")[5, 5].copy()
    assert not (morning_corner == night_corner).all()
