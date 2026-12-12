"""Social mini-games for M.I.K.A. (voice & chat, zero economy/betting)."""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

_TRIVIA_BANK: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("¿Cómo se llama el protagonista de Chainsaw Man?", ("denji",), "Anime"),
    ("¿Qué estudio animó Spirited Away (El Viaje de Chihiro)?", ("ghibli", "studio ghibli"), "Anime"),
    ("¿Cuál es el nombre completo de L en Death Note?", ("l lawliet", "lawliet"), "Anime"),
    ("¿Qué juego ganó el GOTY 2023?", ("baldur's gate 3", "baldurs gate 3", "bg3"), "Gaming"),
    ("¿Cómo se llama la espada más icónica de Cloud Strife en Final Fantasy VII?", ("buster sword", "espada mortal"), "Gaming"),
    ("¿En qué año salió Minecraft oficialmente (versión 1.0)?", ("2011",), "Gaming"),
    ("¿Quién cantó 'De Música Ligera' con Soda Stereo?", ("gustavo cerati", "cerati"), "Música"),
    ("¿Cuántas copas del mundo ganó la selección argentina de fútbol?", ("3", "tres"), "Argentina"),
    ("¿Cuál es el planeta más grande del sistema solar?", ("jupiter", "júpiter"), "General"),
    ("¿Qué elemento químico tiene el símbolo Au?", ("oro",), "General"),
    ("¿Cómo se llama el protagonista de Cyberpunk: Edgerunners?", ("david", "david martinez", "david martínez"), "Anime"),
    ("¿Qué personaje dice 'It's-a me'?", ("mario", "super mario"), "Gaming"),
)

_HANGMAN_WORDS: tuple[str, ...] = (
    "NEZUKO",
    "SHINIGAMI",
    "CYBERPUNK",
    "VALKYRIE",
    "KATANA",
    "MILANESA",
    "DISCORD",
    "PIKACHU",
    "AKIHABARA",
    "MATES",
    "SAMURAI",
    "ESPORTS",
)

_VERDADES: tuple[str, ...] = (
    "¿Cuál fue el juego en el que más horas quemaste sin arrepentirte?",
    "¿Qué anime viste a escondidas o te da vergüenza admitir que te gustó?",
    "¿Cuál fue tu peor papelón en una call de Discord con el mic abierto?",
    "¿A qué personaje ficticio le tenías crush de chico/a?",
    "¿Cuál es tu opinión más polémica sobre comida?",
)

_RETOS: tuple[str, ...] = (
    "Mandá el último meme o screenshot que sacaste en la PC.",
    "Hablá como narrador de anime épico durante los próximos 30 segundos.",
    "Confesá tu top 3 de bandas o artistas sin pensarlo más de 5 segundos.",
    "Contá un chiste malísimo sin reírte en el canal.",
    "Elegí a alguien del canal para hacerle una pregunta incómoda ahora.",
)


def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", (text or "").strip().lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c))


@dataclass
class _ChannelGames:
    trivia_q: Optional[str] = None
    trivia_answers: tuple[str, ...] = ()
    trivia_cat: str = ""
    hangman_word: Optional[str] = None
    hangman_guessed: set[str] = field(default_factory=set)
    hangman_lives: int = 6
    scores: dict[str, int] = field(default_factory=dict)


class GameEngine:
    """Manages per-channel social mini-games without betting or economy."""

    def __init__(self) -> None:
        self._channels: dict[str, _ChannelGames] = {}

    def _state(self, channel_key: str) -> _ChannelGames:
        st = self._channels.get(channel_key)
        if st is None:
            st = _ChannelGames()
            self._channels[channel_key] = st
        return st

    def play(
        self,
        channel_key: str,
        player_name: str,
        game: str,
        action: str = "start",
        input_text: str = "",
        voice_members: Optional[list[str]] = None,
    ) -> str:
        g = (game or "").strip().lower()
        act = (action or "start").strip().lower()
        inp = (input_text or "").strip()
        st = self._state(channel_key)

        if g == "trivia":
            return self._play_trivia(st, player_name, act, inp)
        if g == "ppt":
            return self._play_ppt(st, player_name, inp)
        if g == "ahorcado":
            return self._play_ahorcado(st, player_name, act, inp)
        if g == "dados":
            return self._play_dados(inp or "1d6")
        if g == "verdad_o_reto":
            return self._play_verdad_o_reto(inp)
        if g == "ruleta_decision":
            return self._play_ruleta(inp, voice_members or [])
        if g == "puntaje":
            if not st.scores:
                return "Todavía no hay puntos en esta sesión."
            board = ", ".join(f"{k}: {v}" for k, v in sorted(st.scores.items(), key=lambda kv: -kv[1]))
            return f"Puntajes de la sesión: {board}"
        return f"Juego no reconocido: {g}. Disponibles: trivia, ppt, ahorcado, dados, verdad_o_reto, ruleta_decision."

    def _play_trivia(self, st: _ChannelGames, player: str, action: str, inp: str) -> str:
        if action in ("answer", "guess") and st.trivia_q is not None and inp:
            norm_in = _norm(inp)
            if any(_norm(ans) in norm_in or norm_in == _norm(ans) for ans in st.trivia_answers):
                st.scores[player] = st.scores.get(player, 0) + 1
                ans_show = st.trivia_answers[0]
                st.trivia_q = None
                st.trivia_answers = ()
                return f"¡Correcto, {player}! La respuesta era '{ans_show}'. Llevás {st.scores[player]} punto(s)."
            return f"Nope, '{inp}' no es. Seguí intentando con la pregunta: {st.trivia_q}"

        if action == "skip" and st.trivia_q is not None:
            ans_show = st.trivia_answers[0] if st.trivia_answers else "?"
            st.trivia_q = None
            return f"La respuesta era '{ans_show}'."

        q, answers, cat = random.choice(_TRIVIA_BANK)
        st.trivia_q = q
        st.trivia_answers = answers
        st.trivia_cat = cat
        return f"[Trivia · {cat}] {q}"

    def _play_ppt(self, st: _ChannelGames, player: str, inp: str) -> str:
        choices = ("piedra", "papel", "tijera")
        norm_in = _norm(inp)
        user_pick = next((c for c in choices if c in norm_in), None)
        if not user_pick:
            return "Elegí piedra, papel o tijera."
        bot_pick = random.choice(choices)
        if user_pick == bot_pick:
            return f"Empate: los dos sacamos {bot_pick}."
        wins = {("piedra", "tijera"), ("papel", "piedra"), ("tijera", "papel")}
        if (user_pick, bot_pick) in wins:
            st.scores[player] = st.scores.get(player, 0) + 1
            return f"¡Ganaste, {player}! Vos {user_pick}, yo {bot_pick}. (Puntos: {st.scores[player]})"
        return f"¡Te gané! Vos {user_pick}, yo {bot_pick}."

    def _play_ahorcado(self, st: _ChannelGames, player: str, action: str, inp: str) -> str:
        if action == "start" or st.hangman_word is None:
            st.hangman_word = random.choice(_HANGMAN_WORDS)
            st.hangman_guessed = set()
            st.hangman_lives = 6
            masked = " ".join("_" for _ in st.hangman_word)
            return f"Ahorcado iniciado ({len(st.hangman_word)} letras, {st.hangman_lives} vidas): `{masked}`"

        guess = _norm(inp).upper()
        if not guess:
            masked = " ".join(c if c in st.hangman_guessed else "_" for c in st.hangman_word)
            return f"Palabra actual ({st.hangman_lives} vidas): `{masked}`"

        if len(guess) > 1:
            if guess == st.hangman_word:
                word = st.hangman_word
                st.hangman_word = None
                st.scores[player] = st.scores.get(player, 0) + 2
                return f"¡Adivinaste la palabra completa, {player}! Era `{word}` (+2 pts)."
            st.hangman_lives -= 1
        else:
            ch = guess[0]
            if ch in st.hangman_guessed:
                return f"La letra '{ch}' ya la dijeron."
            st.hangman_guessed.add(ch)
            if ch not in st.hangman_word:
                st.hangman_lives -= 1

        if all(c in st.hangman_guessed for c in st.hangman_word):
            word = st.hangman_word
            st.hangman_word = None
            st.scores[player] = st.scores.get(player, 0) + 2
            return f"¡Ganaste, {player}! La palabra era `{word}` (+2 pts)."

        if st.hangman_lives <= 0:
            word = st.hangman_word
            st.hangman_word = None
            return f"Se acabaron las vidas. La palabra era `{word}`."

        masked = " ".join(c if c in st.hangman_guessed else "_" for c in st.hangman_word)
        return f"Palabra: `{masked}` | Vidas: {st.hangman_lives} | Letras: {','.join(sorted(st.hangman_guessed))}"

    @staticmethod
    def _play_dados(spec: str) -> str:
        m = re.match(r"^\s*(\d{0,2})\s*d\s*(\d{1,4})\s*$", spec.lower())
        if not m:
            n, sides = 1, 6
        else:
            n = max(1, min(20, int(m.group(1) or "1")))
            sides = max(2, min(1000, int(m.group(2))))
        rolls = [random.randint(1, sides) for _ in range(n)]
        if n == 1:
            return f"Tirada {n}d{sides}: salió **{rolls[0]}**."
        return f"Tirada {n}d{sides}: {rolls} (total **{sum(rolls)}**)."

    @staticmethod
    def _play_verdad_o_reto(inp: str) -> str:
        low = _norm(inp)
        if "reto" in low or "prenda" in low:
            return f"[Reto] {random.choice(_RETOS)}"
        if "verdad" in low:
            return f"[Verdad] {random.choice(_VERDADES)}"
        if random.random() < 0.5:
            return f"[Verdad] {random.choice(_VERDADES)}"
        return f"[Reto] {random.choice(_RETOS)}"

    @staticmethod
    def _play_ruleta(inp: str, voice_members: list[str]) -> str:
        opts = [o.strip() for o in re.split(r"[,/|;]|(?:\s+o\s+)", inp) if o.strip()]
        if len(opts) >= 2:
            return f"La ruleta eligió: **{random.choice(opts)}**."
        if voice_members:
            return f"La ruleta eligió a **{random.choice(voice_members)}**."
        return "Pasame al menos 2 opciones (o conectate a voz) para girar la ruleta."


game_engine = GameEngine()
