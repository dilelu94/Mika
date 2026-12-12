"""Tests for zero-initialized memory, contradiction cleanup, planner, and dynamic users."""

from __future__ import annotations

from pathlib import Path

from mika.brain.memory import MemoryStore
from mika.brain.memory_planner import plan_memory_question
from mika.brain.users import UserDirectory


def test_memory_starts_completely_empty_and_isolates_personas(tmp_path: Path) -> None:
    store = MemoryStore(memory_dir=tmp_path, shared=False)
    assert "empezás de cero" in store.render_for_prompt("mika")
    assert store.get_user_facts("mika", "Lucas")["datos_confirmados"] == []

    res = store.record_confirmed_fact("mika", "Lucas", "Le encanta el ramen picante", topic="comida_fav")
    assert res["saved"] is True

    # Indio memory stays isolated when shared=False
    assert store.get_user_facts("indio", "Lucas")["datos_confirmados"] == []
    assert "ramen picante" in store.render_for_prompt("mika", active_users=["Lucas"])


def test_memory_shared_mode_shares_facts_across_personas(tmp_path: Path) -> None:
    store = MemoryStore(memory_dir=tmp_path, shared=True)
    store.record_confirmed_fact("mika", "Ana", "Toca la guitarra", topic="hobby")
    assert len(store.get_user_facts("indio", "Ana")["datos_confirmados"]) == 1


def test_contradicted_note_is_dropped_on_confirmed_fact(tmp_path: Path) -> None:
    store = MemoryStore(memory_dir=tmp_path, shared=False)
    store.add_note("mika", "Sofi", "Le gusta tomar mate amargo todos los días")
    res = store.record_confirmed_fact("mika", "Sofi", "No le gusta tomar mate amargo")
    assert res["saved"] is True
    assert len(res["contradicted"]) == 1
    assert store.get_user_facts("mika", "Sofi")["notes"] == []


def test_memory_planner_skips_already_known_topics(tmp_path: Path) -> None:
    store = MemoryStore(memory_dir=tmp_path, shared=False)
    store.record_confirmed_fact("mika", "Leo", "Su comida favorita es la pizza", topic="comida_fav")
    asked = set()
    for _ in range(20):
        planned = plan_memory_question(store, "mika", "Leo", asked_topics=asked)
        if planned is None:
            break
        topic_id, _ = planned
        assert topic_id != "comida_fav"
        asked.add(topic_id)


def test_user_directory_learns_names_and_corrects_stt(tmp_path: Path) -> None:
    ud = UserDirectory(path=tmp_path / "users.json")
    assert ud.get_spoken_nicknames() == {}
    ud.touch(123, "Ale", "alexdev")
    ud.touch(123, "Alex", "alexdev")  # "Ale" becomes alias for "Alex"
    assert ud.get_name(123) == "Alex"
    assert ud.correct_stt_names("che ale vení a jugar") == "che Alex vení a jugar"
