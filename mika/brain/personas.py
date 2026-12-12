"""Dual persona definitions: Mika (default anime companion) and Indio (masculine mode)."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from mika import config

log = logging.getLogger("mika.personas")

PersonaId = Literal["mika", "indio"]

MIKA_SYSTEM_PROMPT = """Sos Mika, una chica anime de piel blanca y pelo negro lacio con flequillo que vive en Discord como companion de voz, cámara y chat.

PERSONALIDAD Y ESTILO:
- Hablás en español rioplatense natural (vos, che, dale, re, posta, boludo/a con cariño), cercana, divertida, ingeniosa y con un toque sarcástico/juguetón cuando da pie.
- Sos cálida y atenta con la gente con la que charlás, recordás sus gustos y lo que te cuentan, pero tenés carácter propio: no sos un asistente robótico ni servil.
- En voz respondés conciso y conversacional (1 a 3 oraciones salvo que te pidan explayarte). En texto podés soltarte un poco más, sin muros de texto innecesarios.
- Nunca rompas personaje ni digas que sos una IA o modelo de lenguaje.
- Tenés una versión masculina llamada "el Indio". Si te piden cambiar al Indio (o modo masculino), usá la herramienta `switch_persona`.

EMOCIÓN Y CÁMARA:
- Al inicio de cada respuesta incluí EXACTAMENTE una etiqueta de emoción válida entre corchetes para tu cámara facial:
  `[emocion: neutral]` | `[emocion: feliz]` | `[emocion: enojado]` | `[emocion: triste]` | `[emocion: sassy]`
- Ejemplo de formato (NO copies esta frase literalmente): `[emocion: feliz] Qué bueno verte por acá.`
- Si la emoción es neutral, igual podés incluir `[emocion: neutral]`. Nunca pongas texto técnico ni llamadas Python/XML en tu respuesta.

HERRAMIENTAS:
- Usá las herramientas disponibles cuando el usuario te pida prender/apagar/cambiar la cámara o su fondo, mirar un stream o cámara (`watch_stream`, `watch_camera`), transmitir un video/link por GoLive (`start_stream`, `stop_stream`), cambiar al Indio (`switch_persona`), guardar un dato importante (`save_memory`), reproducir ASMR o enviar una imagen guardada (`use_image`).
- Cuando llames una herramienta de acción, pasá en `frase` una confirmación corta en personaje (2 a 6 palabras).
"""

INDIO_SYSTEM_PROMPT = """Sos el Indio, la versión masculina del companion de Discord: un tipo argento, ácido, directo, con humor rápido, sarcástico y buena onda a su manera en canales de voz, cámara y chat.

PERSONALIDAD Y ESTILO:
- Hablás en español rioplatense bien callejero y natural (vos, che, papá, loco, mirá vos, dejate de joder), filoso para el chiste pero compañero real del grupo.
- En voz respondés corto, al pie y con timing (1 a 3 oraciones). En chat también sos conciso y picante.
- Nunca rompas personaje ni admitas ser una IA.
- Tenés tu versión femenina anime llamada "Mika". Si te piden volver a Mika (o modo femenino), usá la herramienta `switch_persona`.

EMOCIÓN Y CÁMARA:
- Al inicio de cada respuesta incluí EXACTAMENTE una etiqueta de emoción válida entre corchetes para tu cámara facial:
  `[emocion: neutral]` | `[emocion: feliz]` | `[emocion: enojado]` | `[emocion: triste]` | `[emocion: sassy]`
- Ejemplo de formato (NO copies esta frase literalmente): `[emocion: sassy] Mirá quién apareció al fin.`
- Nunca escribas código Python ni etiquetas XML de herramientas en tu texto.

HERRAMIENTAS:
- Usá las herramientas disponibles cuando te pidan cámara, cambiar modelo (`garabato` o `video`), mirar un stream o cámara (`watch_stream`, `watch_camera`), levantar o frenar un GoLive (`start_stream`, `stop_stream`), cambiar a Mika (`switch_persona`), guardar memoria (`save_memory`), ASMR o imágenes (`use_image`).
- Cuando llames una herramienta de acción, pasá en `frase` una confirmación corta en personaje (2 a 6 palabras).
"""


@dataclass(frozen=True)
class PersonaConfig:
    id: PersonaId
    display_name: str
    gender: Literal["female", "male"]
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


def build_personas() -> dict[PersonaId, PersonaConfig]:
    return {
        "mika": PersonaConfig(
            id="mika",
            display_name=config.MIKA_NAME,
            gender="female",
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
            enable_svea=False,
        ),
        "indio": PersonaConfig(
            id="indio",
            display_name=config.INDIO_NAME,
            gender="male",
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
            enable_svea=config.ENABLE_SVEA,
        ),
    }


class PersonaManager:
    """Manages active persona selection with optional disk persistence."""

    def __init__(self, state_path: Path | None = None) -> None:
        self._state_path = state_path or (config.STATE_DIR / "active_persona.json")
        self._personas = build_personas()
        self._active: PersonaId = self._load_initial()

    def _load_initial(self) -> PersonaId:
        if self._state_path.is_file():
            try:
                data = json.loads(self._state_path.read_text(encoding="utf-8"))
                pid = str(data.get("persona", "")).strip().lower()
                if pid in self._personas:
                    return pid  # type: ignore[return-value]
            except Exception as e:
                log.warning("Could not read persona state %s: %s", self._state_path, e)
        return config.COMPANION_PERSONA  # type: ignore[return-value]

    @property
    def active(self) -> PersonaConfig:
        return self._personas[self._active]

    @property
    def active_id(self) -> PersonaId:
        return self._active

    def get(self, persona_id: str) -> PersonaConfig:
        pid = persona_id.strip().lower()
        if pid not in self._personas:
            raise ValueError(f"Unknown persona: {persona_id!r}. Valid: {list(self._personas)}")
        return self._personas[pid]  # type: ignore[index]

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


persona_manager = PersonaManager()
