"""Extensible character/persona registry (`characters/*.json`) with hot-reloading prompts."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from mika import config

log = logging.getLogger("mika.personas")

CHARACTERS_DIR = config.REPO_ROOT / "characters"

MIKA_SYSTEM_PROMPT = """Sos Mika, una chica anime de piel blanca y pelo negro lacio con flequillo que vive en Discord como companion de voz, cámara y chat."""
INDIO_SYSTEM_PROMPT = """Sos el Indio, la versión masculina del companion de Discord: un tipo argento, ácido, directo, con humor rápido, sarcástico y buena onda a su manera."""


@dataclass(frozen=True)
class PersonaConfig:
    id: str
    display_name: str
    gender: str
    description: str
    default_prompt: str
    prompt_file: str
    voice: str
    piper_voice: str
    use_indio_mic_filter: bool
    wake_words: tuple[str, ...]
    wake_onnx_path: str
    default_camera_model: str
    garabato_atlas_path: str
    video_atlas_path: str
    default_background: str
    enable_svea: bool

    @property
    def system_prompt(self) -> str:
        """Read the editable prompt file live on every turn (hot-reload without restart)."""
        if self.prompt_file:
            p = Path(self.prompt_file)
            if p.is_file():
                try:
                    content = p.read_text(encoding="utf-8").strip()
                    if content:
                        return content
                except Exception as e:
                    log.warning("Could not read prompt file %s: %s", p, e)
        return self.default_prompt

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "display_name": self.display_name,
            "gender": self.gender,
            "description": self.description,
            "voice": self.voice,
            "wake_words": list(self.wake_words),
            "default_camera_model": self.default_camera_model,
            "default_background": self.default_background,
            "prompt_file": self.prompt_file,
        }


def _builtin_defaults() -> dict[str, PersonaConfig]:
    return {
        "mika": PersonaConfig(
            id="mika",
            display_name=config.MIKA_NAME,
            gender="female",
            description="Chica anime de piel blanca y pelo negro lacio con flequillo.",
            default_prompt=MIKA_SYSTEM_PROMPT,
            prompt_file=config.MIKA_PROMPT_FILE,
            voice=config.MIKA_VOICE,
            piper_voice=config.MIKA_PIPER_VOICE,
            use_indio_mic_filter=False,
            wake_words=tuple(w.lower() for w in config.MIKA_WAKE_WORDS),
            wake_onnx_path=config.MIKA_WAKE_ONNX,
            default_camera_model=config.MIKA_CAMERA_MODEL,
            garabato_atlas_path=config.MIKA_CAMERA_ATLAS,
            video_atlas_path="",
            default_background=config.CAMERA_BACKGROUND,
            enable_svea=False,
        ),
        "indio": PersonaConfig(
            id="indio",
            display_name=config.INDIO_NAME,
            gender="male",
            description="Versión masculina clásica: humor rápido, directo y argento.",
            default_prompt=INDIO_SYSTEM_PROMPT,
            prompt_file=config.INDIO_PROMPT_FILE,
            voice=config.INDIO_VOICE,
            piper_voice=config.INDIO_PIPER_VOICE,
            use_indio_mic_filter=True,
            wake_words=tuple(w.lower() for w in config.INDIO_WAKE_WORDS),
            wake_onnx_path=config.INDIO_WAKE_ONNX,
            default_camera_model=config.INDIO_CAMERA_MODEL,
            garabato_atlas_path=config.INDIO_CAMERA_ATLAS,
            video_atlas_path=config.INDIO_CAMERA_VIDEO_ATLAS,
            default_background="auto",
            enable_svea=config.ENABLE_SVEA,
        ),
    }


def _load_character_json(path: Path) -> Optional[PersonaConfig]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return None
        cid = str(raw.get("id") or path.stem).strip().lower()
        if not cid:
            return None
        display = str(raw.get("display_name") or cid.title()).strip()
        wakes_raw = raw.get("wake_words") or [cid]
        wakes = tuple(str(w).strip().lower() for w in wakes_raw if str(w).strip())
        prompt_file = config.resolve_path(str(raw.get("prompt_file") or f"prompts/{cid}.md"))
        piper = config.resolve_path(str(raw.get("piper_voice") or config.MIKA_PIPER_VOICE))
        wake_onnx = config.resolve_path(str(raw.get("wake_onnx_path") or ""))
        garabato = config.resolve_path(str(raw.get("garabato_atlas_path") or ""))
        video = config.resolve_path(str(raw.get("video_atlas_path") or ""))
        voice = str(raw.get("voice") or config.MIKA_VOICE).strip()
        return PersonaConfig(
            id=cid,
            display_name=display,
            gender=str(raw.get("gender") or "neutral").strip().lower(),
            description=str(raw.get("description") or "").strip(),
            default_prompt=f"Sos {display}, un companion interactivo en Discord.",
            prompt_file=prompt_file,
            voice=voice,
            piper_voice=piper,
            use_indio_mic_filter=bool(raw.get("use_indio_mic_filter", False)),
            wake_words=wakes,
            wake_onnx_path=wake_onnx,
            default_camera_model=str(raw.get("default_camera_model") or "garabato").strip().lower(),
            garabato_atlas_path=garabato,
            video_atlas_path=video,
            default_background=str(raw.get("default_background") or "auto").strip(),
            enable_svea=bool(raw.get("enable_svea", False)),
        )
    except Exception as e:
        log.warning("Failed to load character manifest %s: %s", path, e)
        return None


def build_personas(characters_dir: Optional[Path] = None) -> dict[str, PersonaConfig]:
    """Load built-in personas + dynamically discover all `characters/*.json` manifests."""
    personas = _builtin_defaults()
    cdir = characters_dir or CHARACTERS_DIR
    if cdir.is_dir():
        for p in sorted(cdir.glob("*.json")):
            loaded = _load_character_json(p)
            if loaded is None:
                continue
            # Preserve explicit .env overrides for built-in mika / indio
            if loaded.id in ("mika", "indio"):
                base = personas[loaded.id]
                personas[loaded.id] = PersonaConfig(
                    id=loaded.id,
                    display_name=base.display_name,
                    gender=loaded.gender or base.gender,
                    description=loaded.description or base.description,
                    default_prompt=base.default_prompt,
                    prompt_file=base.prompt_file or loaded.prompt_file,
                    voice=base.voice or loaded.voice,
                    piper_voice=base.piper_voice or loaded.piper_voice,
                    use_indio_mic_filter=loaded.use_indio_mic_filter,
                    wake_words=base.wake_words or loaded.wake_words,
                    wake_onnx_path=base.wake_onnx_path or loaded.wake_onnx_path,
                    default_camera_model=base.default_camera_model or loaded.default_camera_model,
                    garabato_atlas_path=base.garabato_atlas_path or loaded.garabato_atlas_path,
                    video_atlas_path=base.video_atlas_path or loaded.video_atlas_path,
                    default_background=loaded.default_background or base.default_background,
                    enable_svea=base.enable_svea,
                )
            else:
                personas[loaded.id] = loaded
    return personas


class PersonaManager:
    """Manages extensible character registry and persisted active persona selection."""

    def __init__(
        self,
        state_path: Optional[Path] = None,
        characters_dir: Optional[Path] = None,
    ) -> None:
        self._state_path = state_path or (config.STATE_DIR / "active_persona.json")
        self._characters_dir = characters_dir or CHARACTERS_DIR
        self._personas: dict[str, PersonaConfig] = build_personas(self._characters_dir)
        self._active: str = self._load_initial()

    def reload(self) -> list[str]:
        """Rescan `characters/*.json` so newly added characters are available immediately."""
        self._personas = build_personas(self._characters_dir)
        if self._active not in self._personas:
            self._active = "mika" if "mika" in self._personas else next(iter(self._personas))
        return self.list_personas()

    def _load_initial(self) -> str:
        if self._state_path.is_file():
            try:
                data = json.loads(self._state_path.read_text(encoding="utf-8"))
                pid = str(data.get("persona", "")).strip().lower()
                if pid in self._personas:
                    return pid
            except Exception as e:
                log.warning("Could not read persona state %s: %s", self._state_path, e)
        if config.COMPANION_PERSONA in self._personas:
            return config.COMPANION_PERSONA
        return "mika" if "mika" in self._personas else next(iter(self._personas))

    @property
    def active(self) -> PersonaConfig:
        return self._personas[self._active]

    @property
    def active_id(self) -> str:
        return self._active

    def get(self, persona_id: str) -> PersonaConfig:
        pid = persona_id.strip().lower()
        if pid not in self._personas:
            self.reload()
        if pid not in self._personas:
            raise ValueError(f"Unknown persona: {persona_id!r}. Valid: {list(self._personas)}")
        return self._personas[pid]

    def switch(self, persona_id: str) -> PersonaConfig:
        cfg = self.get(persona_id)
        self._active = cfg.id
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            self._state_path.write_text(
                json.dumps({"persona": cfg.id}, indent=2), encoding="utf-8"
            )
        except Exception as e:
            log.warning("Could not persist active persona: %s", e)
        log.info("Switched active persona to %s (%s)", cfg.id, cfg.display_name)
        return cfg

    def list_personas(self) -> list[str]:
        return list(self._personas.keys())

    def all_configs(self) -> list[PersonaConfig]:
        return list(self._personas.values())


persona_manager = PersonaManager()
