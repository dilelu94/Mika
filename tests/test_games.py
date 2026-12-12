"""Behavioral tests for M.I.K.A. social mini-games (no betting or economy)."""

from __future__ import annotations

from mika.games.engine import GameEngine


def test_trivia_answer_and_score() -> None:
    eng = GameEngine()
    q_msg = eng.play("voice:1", "Alex", "trivia", action="start")
    assert "[Trivia" in q_msg

    # Answer using the stored ground-truth answer on the channel state
    correct = eng._state("voice:1").trivia_answers[0]
    win_msg = eng.play("voice:1", "Alex", "trivia", action="answer", input_text=correct)
    assert "Correcto" in win_msg
    assert "1 punto" in win_msg


def test_ppt_and_dice_and_verdad_o_reto() -> None:
    eng = GameEngine()
    res_ppt = eng.play("text:1", "Alex", "ppt", input_text="piedra")
    assert any(w in res_ppt.lower() for w in ("empate", "ganaste", "gané"))

    dice = eng.play("text:1", "Alex", "dados", input_text="2d6")
    assert "2d6" in dice and "total" in dice

    verdad = eng.play("text:1", "Alex", "verdad_o_reto", input_text="verdad")
    assert verdad.startswith("[Verdad]")

    reto = eng.play("text:1", "Alex", "verdad_o_reto", input_text="reto")
    assert reto.startswith("[Reto]")


def test_hangman_and_decision_roulette() -> None:
    eng = GameEngine()
    start = eng.play("text:2", "Sofi", "ahorcado", action="start")
    assert "Ahorcado iniciado" in start
    word = eng._state("text:2").hangman_word
    assert word is not None
    win = eng.play("text:2", "Sofi", "ahorcado", action="guess", input_text=word)
    assert "Adivinaste" in win

    r = eng.play("voice:2", "Sofi", "ruleta_decision", input_text="pizza, sushi, tacos")
    assert any(opt in r for opt in ("pizza", "sushi", "tacos"))

    r_voice = eng.play("voice:2", "Sofi", "ruleta_decision", voice_members=["Sofi", "Leo"])
    assert "Sofi" in r_voice or "Leo" in r_voice
