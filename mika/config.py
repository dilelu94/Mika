"""Centralized `.env`-driven configuration for Mika standalone companion."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env", override=False)


def _env_str(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


def _env_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "si", "sí")


def _env_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _env_int_set(key: str) -> Optional[set[int]]:
    raw = _env_str(key)
    if not raw:
        return None
    out: set[int] = set()
    for part in raw.split(","):
        p = part.strip()
        if p.isdigit():
            out.add(int(p))
    return out or None


def _env_str_list(key: str, default: str = "") -> list[str]:
    raw = _env_str(key, default)
    return [p.strip() for p in raw.split(",") if p.strip()]


def resolve_path(path_str: str) -> str:
    """Resolve a path relative to REPO_ROOT if not absolute."""
    if not path_str:
        return ""
    p = Path(path_str)
    if p.is_absolute():
        return str(p)
    return str(REPO_ROOT / p)


# --- Directories -------------------------------------------------------------
DATA_DIR = REPO_ROOT / "data"
ASSETS_DIR = REPO_ROOT / "assets"
MEMORY_DIR = DATA_DIR / "memory"
IMAGES_DIR = DATA_DIR / "images"
STATE_DIR = DATA_DIR / "state"
CAMERA_DIR = DATA_DIR / "camera"
ASMR_DIR = DATA_DIR / "asmr"

# --- Discord & Access Control ------------------------------------------------
USER_TOKEN = _env_str("USER_TOKEN")
GUILD_ALLOWLIST = _env_int_set("GUILD_ALLOWLIST")
ALLOWED_ROLE_IDS = _env_int_set("ALLOWED_ROLE_IDS")
ALLOWED_USER_IDS = _env_int_set("ALLOWED_USER_IDS")
IGNORE_USER_IDS = _env_int_set("IGNORE_USER_IDS") or set()
TRANSCRIPT_CHANNEL_NAME = _env_str("TRANSCRIPT_CHANNEL_NAME")
IDLE_LEAVE_SECONDS = _env_int("IDLE_LEAVE_SECONDS", 60)
TIMEZONE = _env_str("TIMEZONE", "America/Argentina/Buenos_Aires")
LANGUAGE = _env_str("LANGUAGE", "es").lower() or "es"
_BASE_LANG = LANGUAGE.split("-")[0].split("_")[0] or "es"
TTS_LANG = (_env_str("TTS_LANG") or _BASE_LANG).lower()
STT_LANG = (_env_str("STT_LANG") or _BASE_LANG).lower()
STT_PROMPT = _env_str("STT_PROMPT")
PHONON_MODEL_URI = _env_str(
    "PHONON_MODEL_URI",
    "hf://gradium/phonon-40m-es@be12356de16e416922b55f5bc3a7b989c254dcc3",
)
SYNC_DISCORD_PROFILE = _env_bool("SYNC_DISCORD_PROFILE", True)
SLEEP_START_HOUR = _env_int("SLEEP_START_HOUR", 2)
MORNING_START_HOUR = _env_int("MORNING_START_HOUR", 6)
SUNSET_START_HOUR = _env_int("SUNSET_START_HOUR", 17)
NIGHT_START_HOUR = _env_int("NIGHT_START_HOUR", 21)
LOG_LEVEL = _env_str("LOG_LEVEL", "INFO").upper()

# --- LLM & STT API Keys (Gemini default + any OpenAI-compatible API) -----------
LLM_PROVIDER = _env_str("LLM_PROVIDER", "gemini").lower()  # gemini | openai
LLM_BASE_URL = _env_str("LLM_BASE_URL")  # e.g. https://api.openai.com/v1 or http://localhost:11434/v1
LLM_API_KEYS = _env_str_list("LLM_API_KEYS")

GEMINI_API_KEYS = _env_str_list("GEMINI_API_KEYS")
GEMINI_KEYS_FILE = resolve_path(_env_str("GEMINI_KEYS_FILE"))
GEMINI_CHAT_MODEL = _env_str("GEMINI_CHAT_MODEL", "gemini-2.5-flash")
GEMINI_STT_MODEL = _env_str("GEMINI_STT_MODEL", "gemini-2.5-flash-lite")
GEMINI_VISION_MODEL = _env_str("GEMINI_VISION_MODEL", "gemini-2.5-flash")

LLM_MODEL = _env_str("LLM_MODEL") or GEMINI_CHAT_MODEL

STT_PROVIDER = _env_str("STT_PROVIDER", "gemini").lower()  # gemini | openai
STT_BASE_URL = _env_str("STT_BASE_URL")  # e.g. https://api.openai.com/v1
STT_API_KEYS = _env_str_list("STT_API_KEYS")
STT_MODEL = _env_str("STT_MODEL") or GEMINI_STT_MODEL

GRADIUM_API_KEY = _env_str("GRADIUM_API_KEY")
POSTHOG_API_KEY = _env_str("POSTHOG_API_KEY")

# --- Persona & Wake-Word -----------------------------------------------------
COMPANION_PERSONA = _env_str("COMPANION_PERSONA", "mika").lower() or "mika"

WAKE_MODE = _env_str("WAKE_MODE", "auto").lower()  # auto | vad_stt | oww
WAKE_OWW_THRESHOLD = _env_float("WAKE_OWW_THRESHOLD", 0.70)

MIKA_NAME = _env_str("MIKA_NAME", "Mika")
MIKA_PROMPT_FILE = resolve_path(_env_str("MIKA_PROMPT_FILE", "prompts/mika.md"))
MIKA_WAKE_WORDS = _env_str_list("MIKA_WAKE_WORDS", "mika,che mika,hey mika,mica,che mica,oye mika")
MIKA_WAKE_ONNX = resolve_path(_env_str("MIKA_WAKE_ONNX"))
MIKA_VOICE = _env_str("MIKA_VOICE", "Coralie")

INDIO_NAME = _env_str("INDIO_NAME", "Indio")
INDIO_PROMPT_FILE = resolve_path(_env_str("INDIO_PROMPT_FILE", "prompts/indio.md"))
INDIO_WAKE_WORDS = _env_str_list("INDIO_WAKE_WORDS", "che indio,chendio,cheño,che india")
INDIO_WAKE_ONNX = resolve_path(_env_str("INDIO_WAKE_ONNX", "assets/wakeword/che_indio.onnx"))
INDIO_VOICE = _env_str("INDIO_VOICE", "data/indio.safetensors")
ENABLE_SVEA = _env_bool("ENABLE_SVEA", False)

# --- Audio Cues & STT --------------------------------------------------------
WAKE_SOUND_PATH = resolve_path(_env_str("WAKE_SOUND_PATH", "assets/audio/wake.ogg"))
WAKE_DETECT_SOUND_PATH = resolve_path(_env_str("WAKE_DETECT_SOUND_PATH", "assets/audio/wake_detect.ogg"))
WAKE_REJECT_SOUND_PATH = resolve_path(_env_str("WAKE_REJECT_SOUND_PATH", "assets/audio/wake_reject.ogg"))
WAKE_SOUND_VOLUME = _env_float("WAKE_SOUND_VOLUME", 0.6)

STT_TAIL_PAD_SECONDS = _env_float("STT_TAIL_PAD_SECONDS", 0.5)
STT_NAME_CORRECTION = _env_bool("STT_NAME_CORRECTION", True)
STT_MAX_PHRASE_REPEATS = _env_int("STT_MAX_PHRASE_REPEATS", 10)
STT_MAX_WORDS_PER_SECOND = _env_float("STT_MAX_WORDS_PER_SECOND", 7.0)
STT_MAX_TIMESTAMPS = _env_int("STT_MAX_TIMESTAMPS", 2)
SILENCE_RMS_THRESHOLD = _env_int("SILENCE_RMS_THRESHOLD", 100)
HEADROOM_FACTOR = _env_float("HEADROOM_FACTOR", 0.85)
WAKE_WORD_PREBUFFER_SECONDS = _env_float("WAKE_WORD_PREBUFFER_SECONDS", 1.5)
WAKE_WORD_COMMAND_WAIT_SECONDS = _env_float("WAKE_WORD_COMMAND_WAIT_SECONDS", 2.0)
WAKE_WORD_SILENCE_FINAL_SECONDS = _env_float("WAKE_WORD_SILENCE_FINAL_SECONDS", 1.4)
WAKE_WORD_MAX_SECONDS = _env_float("WAKE_WORD_MAX_SECONDS", 12.0)

# --- Camera & Dynamic Background ---------------------------------------------
CAMERA_ENABLED = _env_bool("CAMERA_ENABLED", True)
CAMERA_AUTO_ENABLED = _env_bool("CAMERA_AUTO_ENABLED", True)
CAMERA_AUTO_MIN_OTHERS = _env_int("CAMERA_AUTO_MIN_OTHERS", 2)
CAMERA_FACE_FPS = _env_int("CAMERA_FACE_FPS", 25)
CAMERA_LIPSYNC_OFFSET_MS = _env_float("CAMERA_LIPSYNC_OFFSET_MS", 0.0)
CAMERA_EMOTION_HOLD_SECONDS = _env_float("CAMERA_EMOTION_HOLD_SECONDS", 25.0)

MIKA_CAMERA_MODEL = _env_str("MIKA_CAMERA_MODEL", "garabato").lower()
MIKA_CAMERA_ATLAS = resolve_path(_env_str("MIKA_CAMERA_ATLAS", "data/camera/mika.npz"))
CAMERA_BACKGROUND = _env_str("CAMERA_BACKGROUND", "auto")

INDIO_CAMERA_MODEL = _env_str("INDIO_CAMERA_MODEL", "garabato").lower()
INDIO_CAMERA_ATLAS = resolve_path(_env_str("INDIO_CAMERA_ATLAS", "data/camera/indio_garabato.npz"))
INDIO_CAMERA_VIDEO_ATLAS = resolve_path(_env_str("INDIO_CAMERA_VIDEO_ATLAS", "data/camera/indio_video.npz"))

# --- GoLive Outbound Streaming -----------------------------------------------
GOLIVE_MODE = _env_str("GOLIVE_MODE", "integrated").lower()  # integrated | external
GOLIVE_TOKEN = _env_str("GOLIVE_TOKEN")
GOLIVE_RELAY_HOST = _env_str("GOLIVE_RELAY_HOST", "127.0.0.1")
GOLIVE_RELAY_PORT = _env_int("GOLIVE_RELAY_PORT", 8082)
GOLIVE_RELAY_SECRET = _env_str("GOLIVE_RELAY_SECRET")
GOLIVE_RELAY_URL = f"http://{GOLIVE_RELAY_HOST}:{GOLIVE_RELAY_PORT}"

YT_DLP_POT_BASE_URL = _env_str("YT_DLP_POT_BASE_URL")
STREAM_PACKET_PACE = _env_int("STREAM_PACKET_PACE", 75)
STREAM_FPS = _env_int("STREAM_FPS", 30)
STREAM_BITRATE = _env_str("STREAM_BITRATE", "2500k")

# --- Memory & Proactive ------------------------------------------------------
MEMORY_SHARED = _env_bool("MEMORY_SHARED", True)
PROACTIVE_GREETINGS = _env_bool("PROACTIVE_GREETINGS", True)
PROACTIVE_MEMORY_QUESTIONS = _env_bool("PROACTIVE_MEMORY_QUESTIONS", True)
PROACTIVE_JOKES = _env_bool("PROACTIVE_JOKES", False)
MEMORY_ANSWER_SILENCE_SECONDS = _env_float("MEMORY_ANSWER_SILENCE_SECONDS", 1.8)
MEMORY_ANSWER_MAX_SECONDS = _env_float("MEMORY_ANSWER_MAX_SECONDS", 12.0)
MEMORY_QUESTION_RETRY_SECONDS = _env_int("MEMORY_QUESTION_RETRY_SECONDS", 259200)

# --- Local HTTP Control & Relay API ------------------------------------------
RELAY_HOST = _env_str("RELAY_HOST", "127.0.0.1")
RELAY_PORT = _env_int("RELAY_PORT", 8081)
RELAY_SECRET = _env_str("RELAY_SECRET")

# --- Recording ---------------------------------------------------------------
RECORD_MAX_SECONDS = _env_float("RECORD_MAX_SECONDS", 20.0)
RECORD_RMS_THRESHOLD = _env_int("RECORD_RMS_THRESHOLD", 250)
RECORD_MIN_SECONDS = _env_float("RECORD_MIN_SECONDS", 0.6)
