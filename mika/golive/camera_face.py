"""Cara del Indio que habla en la camara (lip-sync por atlas de bocas, en vivo).

Solo numpy + el binario ffmpeg (el venv del userbot no tiene cv2/librosa/scipy).
El atlas lo genera una sola vez ``Wav2Lip/export_camera_atlas.py`` (fuera del repo, no va
en git: ``data/camera/indio_face.npz``) y trae: ``base`` (frame completo a la resolucion
de la camara), ``sprites`` (K bocas ya escaladas a la caja), ``box``, los centroides de
audio ``C/mu/sd``, el filtro mel y el indice del sprite de boca cerrada.

Como funciona (modo "en vivo", el que midio mas rapido que pre-renderizar):

* ``FaceFeeder`` es un hilo que escribe frames BGR crudos a una FIFO a ``fps`` constantes;
  el ``H264VideoPlayer`` de la camara los lee con ffmpeg (``-f rawvideo``) y los encodea.
  En reposo es el frame base (boca cerrada); como ffmpeg no decodifica un PNG por frame,
  gasta menos CPU que la camara de imagen fija.
* Cuando el Indio habla (``speak(wav)``), en un hilo aparte se calcula el mel del audio y el
  sprite de cada frame de video; el feeder indexa esa secuencia con el reloj de pared desde
  el instante en que arranco el audio, asi que audio y boca quedan alineados aunque el
  calculo tarde unas decenas de ms (mientras tanto la boca sigue cerrada).
* ``CAMERA_LIPSYNC_OFFSET_MS`` corrige el desfase audio/video: positivo = la boca llega mas
  tarde, negativo = mas temprano.

* Expresiones (opcional): ``data/camera/indio_expressions.npz`` (lo arma
  ``scripts/build_camera_expressions.py``) trae la cara entera de cada emocion (enojado,
  triste, sassy; neutral es la base del atlas), la mascara elipse de la boca y la zona de
  ojos cerrados. La emocion = esa cara como base del frame + SOLO la elipse de la boca del
  sprite encima; el parpadeo pega los ojos cerrados con un timer. Sin el asset todo sigue
  como antes (siempre neutral, sin parpadeo).

Nada de esto debe romper la conexion de voz: todo error se loguea y se traga.
"""

from __future__ import annotations

import errno
import logging
import os
import random
import select
import subprocess
import threading
import time
from typing import Optional

import numpy as np

log = logging.getLogger("golive.camera_face")

SR, N_FFT, HOP, WIN = 16000, 800, 200, 800
MEL_STEP = 16
MEL_PER_SEC = SR / HOP  # 80 columnas de mel por segundo

DEFAULT_FACE_FPS = 25
_REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DEFAULT_MIKA_ATLAS_PATH = os.path.join(_REPO_ROOT, "data", "camera", "mika.npz")
DEFAULT_GARABATO_ATLAS_PATH = os.path.join(_REPO_ROOT, "data", "camera", "indio_garabato.npz")
DEFAULT_VIDEO_ATLAS_PATH = os.path.join(_REPO_ROOT, "data", "camera", "indio_video.npz")
DEFAULT_STATIC_ATLAS_PATH = DEFAULT_VIDEO_ATLAS_PATH
DEFAULT_ATLAS_PATH = DEFAULT_MIKA_ATLAS_PATH
DEFAULT_EXPRESSIONS_PATH = os.path.join(_REPO_ROOT, "data", "camera", "indio_expressions.npz")

EMOTIONS = ("neutral", "feliz", "enojado", "triste", "sassy", "ahegao")
DEFAULT_EMOTION_HOLD = 25.0
BLINK_INTERVAL = (3.0, 5.0)  # segundos entre parpadeos (con azar)
BLINK_FRAMES = (2, 4)  # duracion del parpadeo en frames de video


def normalize_emotion(value: object) -> str:
    """Emocion valida o ``neutral`` (falta / invalida / basura)."""
    v = str(value or "").strip().lower()
    return v if v in EMOTIONS else "neutral"


def _make_background_bgr(bg_spec: str, width: int, height: int) -> np.ndarray:
    """Build a (H, W, 3) BGR background frame from 'auto', stem/image path, #hex, or 'gradient'."""
    spec = (bg_spec or "").strip()
    if not spec or spec.lower() == "auto" or (not spec.startswith("#") and spec.lower() != "gradient" and not os.path.isfile(spec)):
        try:
            from mika.golive.backgrounds import resolve_background_spec

            spec = resolve_background_spec(spec or "auto")
        except Exception:
            pass

    if spec.startswith("#") and len(spec) in (4, 7):
        hx = spec[1:]
        if len(hx) == 3:
            hx = "".join(c * 2 for c in hx)
        try:
            r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
            out = np.empty((height, width, 3), dtype=np.uint8)
            out[..., 0] = b
            out[..., 1] = g
            out[..., 2] = r
            return out
        except ValueError:
            pass

    # Try resolving image path (absolute, relative to repo, or inside assets/camera/backgrounds/)
    if spec and spec.lower() != "gradient":
        candidates = [
            spec,
            os.path.join(_REPO_ROOT, spec),
            os.path.join(_REPO_ROOT, "assets", "camera", "backgrounds", spec),
        ]
        for cand in candidates:
            if os.path.isfile(cand):
                try:
                    from PIL import Image, ImageOps

                    img = Image.open(cand).convert("RGB")
                    fitted = ImageOps.fit(img, (width, height), method=Image.Resampling.LANCZOS)
                    rgb = np.asarray(fitted, dtype=np.uint8)
                    return np.ascontiguousarray(rgb[..., ::-1])
                except Exception as e:
                    log.warning("Failed to load camera background %s: %s", cand, e)

    # Default cozy dark indigo-purple vertical gradient (BGR)
    yy = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
    top = np.array([42.0, 26.0, 32.0], dtype=np.float32)     # deep plum BGR
    bottom = np.array([28.0, 18.0, 16.0], dtype=np.float32)  # dark navy BGR
    grad = top * (1.0 - yy) + bottom * yy
    return np.ascontiguousarray(np.broadcast_to(grad, (height, width, 3)).astype(np.uint8))


# ── config (env del userbot) ─────────────────────────────────────────────────
def atlas_path(persona_id: Optional[str] = None, model: Optional[str] = None) -> str:
    env = os.environ.get("CAMERA_FACE_ATLAS", "").strip()
    if env and persona_id is None and model is None:
        return env

    pid = (persona_id or os.environ.get("COMPANION_PERSONA", "mika")).strip().lower()
    mdl = (model or os.environ.get("CAMERA_FACE_MODEL", "")).strip().lower()

    # Check extensible character registry first
    try:
        from mika.brain.personas import persona_manager

        cfg = persona_manager.get(pid)
        want_video = mdl in ("video", "realista", "real", "normal", "static", "photo", "wav2lip", "face")
        if want_video and cfg.video_atlas_path and os.path.isfile(cfg.video_atlas_path):
            return cfg.video_atlas_path
        if cfg.garabato_atlas_path and os.path.isfile(cfg.garabato_atlas_path):
            return cfg.garabato_atlas_path
        if cfg.video_atlas_path and os.path.isfile(cfg.video_atlas_path):
            return cfg.video_atlas_path
    except Exception:
        pass

    if pid == "mika":
        return DEFAULT_MIKA_ATLAS_PATH
    if mdl in ("video", "realista", "real", "normal", "static", "photo", "wav2lip", "face"):
        return DEFAULT_VIDEO_ATLAS_PATH
    if os.path.isfile(DEFAULT_GARABATO_ATLAS_PATH):
        return DEFAULT_GARABATO_ATLAS_PATH
    return DEFAULT_VIDEO_ATLAS_PATH


def face_fps() -> int:
    try:
        return max(5, min(30, int(os.environ.get("CAMERA_FACE_FPS", DEFAULT_FACE_FPS))))
    except ValueError:
        return DEFAULT_FACE_FPS


def expressions_path() -> str:
    return os.environ.get("CAMERA_FACE_EXPRESSIONS", "").strip() or DEFAULT_EXPRESSIONS_PATH


def emotion_hold_seconds() -> float:
    """Cuanto queda puesta la emocion despues de que termina el audio de la respuesta."""
    try:
        return max(0.0, min(300.0, float(os.environ.get("CAMERA_EMOTION_HOLD_SECONDS", DEFAULT_EMOTION_HOLD))))
    except ValueError:
        return DEFAULT_EMOTION_HOLD


def lipsync_offset_ms() -> float:
    try:
        return float(os.environ.get("CAMERA_LIPSYNC_OFFSET_MS", "0"))
    except ValueError:
        return 0.0


def face_available(path: Optional[str] = None) -> bool:
    return os.path.isfile(path or atlas_path())


# ── atlas ────────────────────────────────────────────────────────────────────
# Banda de la boca dentro de un sprite (fracciones de alto/ancho, medidas sobre el atlas
# de Indio: el sprite es el crop de la cara, con la boca en el tercio inferior).
_MOUTH_ROWS = (0.657, 0.755)
_MOUTH_COLS = (0.33, 0.68)


def mouth_openness(sprite: np.ndarray) -> float:
    """Apertura de la boca de un sprite BGR: fraccion de pixeles muy oscuros (interior de la
    boca) + muy claros (dientes) en la banda de los labios. Menor = mas cerrada."""
    h, w = sprite.shape[:2]
    band = sprite[int(h * _MOUTH_ROWS[0]):max(int(h * _MOUTH_ROWS[1]), int(h * _MOUTH_ROWS[0]) + 1),
                  int(w * _MOUTH_COLS[0]):max(int(w * _MOUTH_COLS[1]), int(w * _MOUTH_COLS[0]) + 1)]
    g = band.astype(np.float32).mean(axis=2)
    return float(((g < 70).mean() + (g > 200).mean()))


# Pausa larga: >= PAUSE_MS por debajo de PAUSE_DB => boca cerrada aunque el clustering
# de audio elija una boca abierta para ruido de fondo / cola del TTS.
PAUSE_MS = 150.0
PAUSE_DB = -38.0


def _discover_video_loops(atlas_path_str: str) -> dict[str, str]:
    """Busca los loops .mp4 junto al atlas .npz para cada emocion."""
    atlas_dir = os.path.dirname(os.path.abspath(atlas_path_str))
    loops: dict[str, str] = {}
    candidates = {"neutral": "indio_video_loop.mp4"}
    for emo in ("feliz", "enojado", "triste", "sassy"):
        candidates[emo] = f"indio_video_loop_{emo}.mp4"
    for emo, fname in candidates.items():
        p = os.path.join(atlas_dir, fname)
        if os.path.isfile(p):
            loops[emo] = p
    return loops


class CameraAtlas:
    kind = "static"

    def __new__(cls, path: str):
        if cls is CameraAtlas:
            try:
                z = np.load(path)
                if "mouth_box" in z or "mouth_v1_cerrada" in z:
                    return super().__new__(GarabatoAtlas)
            except Exception:
                pass
        return super().__new__(cls)

    @staticmethod
    def default_mel_basis(sr: int = SR, n_fft: int = N_FFT, n_mels: int = 80, fmin: float = 55.0, fmax: float = 7600.0) -> np.ndarray:
        weights = np.zeros((n_mels, int(1 + n_fft // 2)), dtype=np.float32)
        fftfreqs = np.linspace(0, sr / 2, int(1 + n_fft // 2), endpoint=True)

        def hz_to_mel(hz):
            hz = np.asanyarray(hz, dtype=np.float64)
            linear = hz < 1000.0
            mel = np.zeros_like(hz)
            mel[linear] = hz[linear] / (200.0 / 3.0)
            mel[~linear] = 15.0 + np.log(hz[~linear] / 1000.0) / (np.log(6.4) / 27.0)
            return mel

        def mel_to_hz(mel):
            mel = np.asanyarray(mel, dtype=np.float64)
            linear = mel < 15.0
            hz = np.zeros_like(mel)
            hz[linear] = mel[linear] * (200.0 / 3.0)
            hz[~linear] = 1000.0 * np.exp((mel[~linear] - 15.0) * (np.log(6.4) / 27.0))
            return hz

        mels = np.linspace(hz_to_mel(fmin), hz_to_mel(fmax), n_mels + 2)
        mel_f = mel_to_hz(mels)
        fdiff = np.diff(mel_f)
        ramps = np.subtract.outer(mel_f, fftfreqs)
        for i in range(n_mels):
            lower = -ramps[i] / fdiff[i]
            upper = ramps[i + 2] / fdiff[i + 1]
            weights[i] = np.maximum(0, np.minimum(lower, upper))

        enorm = 2.0 / (mel_f[2 : n_mels + 2] - mel_f[:n_mels])
        weights *= enorm[:, np.newaxis]
        return weights

    def __init__(self, path: str):
        z = np.load(path)
        self.path = path
        self.base = np.ascontiguousarray(z["base"])
        self.sprites = np.ascontiguousarray(z["sprites"])
        self.box = tuple(int(v) for v in z["box"])
        self.C, self.mu, self.sd = z["C"], z["mu"], z["sd"]
        if "mel_basis" in z:
            self.mel_basis = z["mel_basis"]
        else:
            self.mel_basis = self.default_mel_basis()
        self.silence = int(z["silence"]) if "silence" in z else 0
        self.H, self.W = self.base.shape[:2]

        if "mouth_mask" in z:
            m = z["mouth_mask"].astype(np.float32)
            if m.ndim == 2:
                m = m[..., None]
            self.mouth_mask = m / 255.0 if m.max() > 1.0 else m
        else:
            self.mouth_mask = None

        # Reposo = la boca MAS CERRADA por apertura medida. El indice "silence" que trae el
        # export es el centroide de audio mas cercano al silencio, que puede ser una boca
        # entreabierta (bug visto en prod). Un atlas nuevo puede traer "rest" ya elegido.
        self.openness = np.array([mouth_openness(s) for s in self.sprites], dtype=np.float32)
        if "rest" in z.files:
            rest = int(z["rest"])
        else:
            rest = int(self.openness.argmin())
            if self.openness[self.silence] <= self.openness[rest] + 1e-6:
                rest = self.silence
        if rest != self.silence or "rest" in z.files:
            x1, y1, x2, y2 = self.box
            self.base[y1:y2, x1:x2] = self.sprites[rest]
        self.silence = rest

        # Multi-emocion nativo desde el atlas (.npz con base_<emo> y sprites_<emo>)
        self.bases: dict[str, np.ndarray] = {}
        self._sprites_by_emotion: dict[str, np.ndarray] = {"neutral": self.sprites}
        for emo in EMOTIONS:
            b_key = f"base_{emo}"
            if b_key in z:
                self.bases[emo] = np.ascontiguousarray(z[b_key])
            s_key = f"sprites_{emo}"
            if s_key in z:
                self._sprites_by_emotion[emo] = np.ascontiguousarray(z[s_key])
        if "neutral" not in self.bases and "base" in z:
            self.bases["neutral"] = self.base

        # Expresiones embebidas (ej: indio_video.npz con expr_names, expr_crops, expr_mask)
        x1, y1, x2, y2 = self.box
        if "expr_names" in z and "expr_crops" in z:
            em_mask = z["expr_mask"].astype(np.float32) if "expr_mask" in z else None
            if em_mask is not None and em_mask.ndim == 2:
                em_mask = em_mask[..., None]
            if em_mask is not None and em_mask.max() > 1.0:
                em_mask = em_mask / 255.0
            for idx, raw_name in enumerate(z["expr_names"]):
                emo = normalize_emotion(raw_name)
                if emo == "neutral" and str(raw_name).strip().lower() != "neutral":
                    continue
                if emo not in self.bases:
                    b = self.base.copy()
                    crop = z["expr_crops"][idx].astype(np.float32)
                    if em_mask is not None:
                        under = b[y1:y2, x1:x2].astype(np.float32)
                        b[y1:y2, x1:x2] = (crop * em_mask + under * (1.0 - em_mask) + 0.5).clip(0, 255).astype(np.uint8)
                    else:
                        b[y1:y2, x1:x2] = crop.astype(np.uint8)
                    if emo in self._sprites_by_emotion and self.mouth_mask is not None:
                        sp_rest = self._sprites_by_emotion[emo][self.silence].astype(np.float32)
                        under_m = b[y1:y2, x1:x2].astype(np.float32)
                        b[y1:y2, x1:x2] = (
                            sp_rest * self.mouth_mask + under_m * (1.0 - self.mouth_mask) + 0.5
                        ).clip(0, 255).astype(np.uint8)
                    self.bases[emo] = np.ascontiguousarray(b)

        # Ojos cerrados embebidos por emocion (ej: eyes_closed_feliz, eyes_closed_enojado, etc.)
        self._embedded_eyes_crops: dict[str, np.ndarray] = {}
        for emo in EMOTIONS:
            ekey = f"eyes_closed_{emo}"
            if ekey in z:
                self._embedded_eyes_crops[emo] = np.ascontiguousarray(z[ekey])
        if "eyes_closed_crop" in z and "neutral" not in self._embedded_eyes_crops:
            self._embedded_eyes_crops["neutral"] = np.ascontiguousarray(z["eyes_closed_crop"])

        self._embedded_eyes_mask: Optional[np.ndarray] = None
        if "eyes_mask" in z:
            em = z["eyes_mask"].astype(np.float32)
            if em.ndim == 2:
                em = em[..., None]
            self._embedded_eyes_mask = em / 255.0 if em.max() > 1.0 else em

        has_embedded = len(self.bases) > 1 or bool(self._embedded_eyes_crops)
        self._expr = None if has_embedded else self._load_expressions()
        if self._expr and "bases" in self._expr:
            for n, b in self._expr["bases"].items():
                if n not in self.bases:
                    self.bases[n] = b

        self._eyes_by_emotion: dict[str, np.ndarray] = {}
        if "eye_box" in z or "eyes_box" in z:
            self.eyes_box = tuple(int(v) for v in (z["eye_box"] if "eye_box" in z else z["eyes_box"]))
        elif self._embedded_eyes_crops:
            self.eyes_box = self.box
        elif self._expr and "eyes_box" in self._expr:
            self.eyes_box = self._expr["eyes_box"]
        else:
            self.eyes_box = None

        # Video-loop atlas metadata (indio_video.npz + indio_video_loop*.mp4)
        self.wl_by_emotion: dict[str, np.ndarray] = {}
        self.loop_paths: dict[str, str] = {}
        self.mouth_mask_2d: Optional[np.ndarray] = (
            self.mouth_mask[..., 0] if self.mouth_mask is not None else None
        )
        self.eyes_mask_2d: Optional[np.ndarray] = (
            self._embedded_eyes_mask[..., 0] if self._embedded_eyes_mask is not None else None
        )
        if "wl" in z or "wl_neutral" in z:
            self.kind = "video"
            for emo in EMOTIONS:
                wkey = f"wl_{emo}"
                if wkey in z:
                    self.wl_by_emotion[emo] = np.ascontiguousarray(z[wkey].astype(np.float32))
            if "neutral" not in self.wl_by_emotion and "wl" in z:
                self.wl_by_emotion["neutral"] = np.ascontiguousarray(z["wl"].astype(np.float32))
            self.loop_fps = float(z["loop_fps"]) if "loop_fps" in z else 30.0
            self.loop_paths = _discover_video_loops(path)

        # hann periodica (igual que librosa)
        self._win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(WIN) / WIN)).astype(np.float32)

    # -- expresiones --
    def _load_expressions(self) -> Optional[dict]:
        path = expressions_path()
        if not os.path.isfile(path):
            return None
        try:
            z = np.load(path)
            names = [str(n) for n in z["names"]]
            bases = z["bases"]
            if bases.shape[1:] != self.base.shape:
                log.warning("[CAMERA-FACE] expressions %s do not match the atlas size; ignored", path)
                return None
            x1, y1, x2, y2 = self.box
            mask = z["mouth_mask"].astype(np.float32)[..., None] / 255.0
            if mask.shape[:2] != (y2 - y1, x2 - x1):
                log.warning("[CAMERA-FACE] expressions mouth mask does not match the box; ignored")
                return None
            expr = {
                "bases": {"neutral": self.base},
                "mouth_mask": mask,
                "eyes_box": tuple(int(v) for v in z["eyes_box"]),
                "eyes_mask": z["eyes_mask"].astype(np.float32)[..., None] / 255.0,
                "eyes_closed": np.ascontiguousarray(z["eyes_closed"]),
            }
            for i, n in enumerate(names):
                if n in EMOTIONS:
                    expr["bases"][n] = np.ascontiguousarray(bases[i])
            return expr
        except Exception:
            log.warning("[CAMERA-FACE] could not load expressions %s", path, exc_info=True)
            return None

    @property
    def has_expressions(self) -> bool:
        return bool(len(self.bases) > 1) or (self._expr is not None)

    @property
    def eyes_box(self) -> Optional[tuple[int, int, int, int]]:
        if getattr(self, "_eyes_box", None) is not None:
            return self._eyes_box
        return self._expr["eyes_box"] if getattr(self, "_expr", None) else None

    @eyes_box.setter
    def eyes_box(self, val: Optional[tuple[int, int, int, int]]) -> None:
        self._eyes_box = val

    def warm(self) -> None:
        """Precalcula bocas y ojos de cada emocion (~1 s en la VM) para no hacerlo en pleno
        tiempo real, cuando el feeder cambia de cara por primera vez."""
        for e in self.emotions():
            self.sprites_for(e)
            self.eyes_for(e)

    def emotions(self) -> tuple[str, ...]:
        if self.bases:
            return tuple(self.bases.keys())
        return tuple(self._expr["bases"]) if self._expr else ("neutral",)

    def has_emotion(self, emotion: str) -> bool:
        return emotion in self.emotions()

    def base_for(self, emotion: str) -> np.ndarray:
        if emotion in self.bases:
            return self.bases[emotion]
        if self._expr is not None:
            return self._expr["bases"].get(emotion, self.base)
        return self.base

    def sprites_for(self, emotion: str) -> np.ndarray:
        """Sprites de boca para ``emotion``: del atlas directo si vienen precalculados,
        o componiendo la boca sobre la base usando la mascara."""
        hit = self._sprites_by_emotion.get(emotion)
        if hit is not None:
            return hit
        m = getattr(self, "mouth_mask", None)
        if m is None and self._expr is not None and "mouth_mask" in self._expr:
            m = self._expr["mouth_mask"]
        if m is not None and (emotion in self.bases or (self._expr and emotion in self._expr["bases"])):
            x1, y1, x2, y2 = self.box
            under = self.base_for(emotion)[y1:y2, x1:x2].astype(np.float32)
            out = (self.sprites.astype(np.float32) * m + under * (1.0 - m) + 0.5).clip(0, 255).astype(np.uint8)
            self._sprites_by_emotion[emotion] = out
            return out
        return self.sprites

    def eyes_for(self, emotion: str) -> Optional[np.ndarray]:
        """Parche de ojos cerrados ya mezclado con la cara de ``emotion`` (None sin asset)."""
        hit = self._eyes_by_emotion.get(emotion)
        if hit is not None:
            return hit
        emb = getattr(self, "_embedded_eyes_crops", None)
        if emb:
            ec = emb[emotion] if emotion in emb else emb.get("neutral")
            if ec is None:
                return None
            ex1, ey1, ex2, ey2 = self.eyes_box or self.box
            m = getattr(self, "_embedded_eyes_mask", None)
            if m is not None:
                under = self.base_for(emotion)[ey1:ey2, ex1:ex2].astype(np.float32)
                out = (ec.astype(np.float32) * m + under * (1.0 - m) + 0.5).clip(0, 255).astype(np.uint8)
            else:
                out = np.ascontiguousarray(ec)
            self._eyes_by_emotion[emotion] = out
            return out
        if self._expr is None:
            return None
        x1, y1, x2, y2 = self._expr["eyes_box"]
        under = self.base_for(emotion)[y1:y2, x1:x2].astype(np.float32)
        m = self._expr["eyes_mask"]
        out = (self._expr["eyes_closed"].astype(np.float32) * m + under * (1.0 - m) + 0.5).clip(0, 255).astype(np.uint8)
        self._eyes_by_emotion[emotion] = out
        return out


    @staticmethod
    def decode_16k(path: str) -> np.ndarray:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"],
            capture_output=True, check=True, timeout=30,
        ).stdout
        return np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0

    def mel(self, wav: np.ndarray) -> np.ndarray:
        y = np.empty_like(wav)
        y[0] = wav[0]
        y[1:] = wav[1:] - 0.97 * wav[:-1]  # preenfasis
        pad = N_FFT // 2
        y = np.pad(y, (pad, pad))
        n = 1 + (len(y) - N_FFT) // HOP
        idx = np.arange(N_FFT)[None, :] + HOP * np.arange(n)[:, None]
        spec = np.abs(np.fft.rfft(y[idx] * self._win, axis=1)).T
        S = self.mel_basis @ spec
        S = 20 * np.log10(np.maximum(1e-5, S)) - 20
        return np.clip(8 * ((S + 100) / 100) - 4, -4, 4).astype(np.float32)

    def indices(self, wav: np.ndarray, fps: float, silence_db: float = -45.0) -> np.ndarray:
        """Indice de sprite por frame de video. Silencio (por energia) -> boca cerrada."""
        n = int(len(wav) / SR * fps)
        if n <= 0 or len(wav) < 2:
            return np.zeros(0, dtype=np.int64)
        mel = self.mel(wav)
        mult = MEL_PER_SEC / fps
        T = mel.shape[1]
        starts = np.minimum((np.arange(n) * mult).astype(int), max(0, T - MEL_STEP))
        chunks = np.stack([mel[:, s:s + MEL_STEP] for s in starts])  # (n, 80, 16)
        f = chunks.reshape(n, 20, 4, 4, 4).mean(axis=(2, 4)).reshape(n, 80)
        fn = (f - self.mu) / self.sd
        k = ((fn[:, None, :] - self.C[None]) ** 2).sum(-1).argmin(1)
        hop = SR / fps
        db = np.empty(n, dtype=np.float32)
        for i in range(n):
            seg = wav[int(i * hop):int((i + 1) * hop)]
            db[i] = -120.0 if seg.size == 0 else 20 * np.log10(np.sqrt((seg ** 2).mean()) + 1e-9)
        k[db < silence_db] = self.silence
        # pausas largas: tramos de >= PAUSE_MS con energia baja => boca cerrada
        need = max(1, int(round(PAUSE_MS / 1000.0 * fps)))
        low = db < PAUSE_DB
        i = 0
        while i < n:
            if low[i]:
                j = i
                while j < n and low[j]:
                    j += 1
                if j - i >= need:
                    k[i:j] = self.silence
                i = j
            else:
                i += 1
        return k


VISEMA_NAMES = (
    "v1_cerrada",
    "v2_dientes",
    "v3_abierta_media",
    "v4_abierta_grande",
    "v5_redonda_o",
    "v6_redondeada_u",
    "v7_labio_dientes_fv",
    "v8_lengua_l",
    "extra_mordiendo_labio",
    "extra_dientes_apretados",
)


class GarabatoAtlas(CameraAtlas):
    """Atlas de visemas dibujados a mano para el Indio Garabato (caricatura).

    Empaqueta en un único archivo .npz: bases de cada emoción, visemas de boca, máscara
    suave de recorte y ojos cerrados de parpadeo procedimental. El cálculo de visemas
    por audio se realiza en numpy puro sin dependencias externas pesadas.
    """
    kind = "garabato"

    def __init__(self, path: str):
        z = np.load(path)
        self.path = path
        self.H = int(z["height"][0]) if "height" in z else int(z["base_neutral"].shape[0])
        self.W = int(z["width"][0]) if "width" in z else int(z["base_neutral"].shape[1])
        self.box = tuple(int(v) for v in z["mouth_box"])
        self.eyes_box: Optional[tuple[int, int, int, int]] = tuple(int(v) for v in z["eye_box"])
        m_mask = z["mouth_mask"].astype(np.float32)
        if m_mask.ndim == 2:
            m_mask = m_mask[..., None]
        self.mouth_mask = m_mask / 255.0 if m_mask.max() > 1.0 else m_mask

        e_mask = z["eye_mask"].astype(np.float32)
        if e_mask.ndim == 2:
            e_mask = e_mask[..., None]
        self.eye_mask = e_mask / 255.0 if e_mask.max() > 1.0 else e_mask

        self.eye_closed = np.ascontiguousarray(z["eye_closed"])
        self.eye_closed_by_emotion: dict[str, np.ndarray] = {}
        for emo in EMOTIONS:
            ek = f"eye_closed_{emo}"
            if ek in z:
                self.eye_closed_by_emotion[emo] = np.ascontiguousarray(z[ek])

        self.bases: dict[str, np.ndarray] = {}
        for emo in EMOTIONS:
            key = f"base_{emo}"
            if key in z:
                self.bases[emo] = np.ascontiguousarray(z[key])
        if "neutral" not in self.bases and "base" in z:
            self.bases["neutral"] = np.ascontiguousarray(z["base"])

        # Optional foreground alpha mask for dynamic background swapping (e.g. Mika)
        self._fg_mask: Optional[np.ndarray] = None
        self._fg_bases: Optional[dict[str, np.ndarray]] = None
        self.current_background: str = ""
        if "fg_mask" in z:
            fm = z["fg_mask"].astype(np.float32)
            if fm.ndim == 2:
                fm = fm[..., None]
            self._fg_mask = fm / 255.0 if fm.max() > 1.0 else fm
            self._fg_bases = {k: v.copy() for k, v in self.bases.items()}

        self.base = self.bases.get("neutral", list(self.bases.values())[0])

        self.visema_names = VISEMA_NAMES
        self.raw_mouths: list[np.ndarray] = []
        for vname in self.visema_names:
            key = f"mouth_{vname}"
            if key in z:
                self.raw_mouths.append(np.ascontiguousarray(z[key]))
            else:
                self.raw_mouths.append(np.zeros((self.box[3] - self.box[1], self.box[2] - self.box[0], 3), dtype=np.uint8))

        self.silence = 0  # v1_cerrada
        self._expr = {"eyes_box": self.eyes_box}
        self._sprites_by_emotion: dict[str, np.ndarray] = {}
        self._eyes_by_emotion: dict[str, np.ndarray] = {}

        if self._fg_mask is not None:
            default_bg = os.environ.get("CAMERA_BACKGROUND", "gradient").strip() or "gradient"
            self.set_background(default_bg)

    @property
    def supports_dynamic_background(self) -> bool:
        return self._fg_mask is not None and self._fg_bases is not None

    def set_background(self, bg_spec: str) -> bool:
        """Composite transparent foreground over a new background (image path, #hex, or 'gradient')."""
        if not self.supports_dynamic_background:
            return False
        bg_bgr = _make_background_bgr(bg_spec, self.W, self.H).astype(np.float32)
        mask = self._fg_mask
        inv = 1.0 - mask
        new_bases: dict[str, np.ndarray] = {}
        for emo, fg in self._fg_bases.items():  # type: ignore[union-attr]
            comp = fg.astype(np.float32) * mask + bg_bgr * inv
            new_bases[emo] = np.ascontiguousarray(np.clip(comp + 0.5, 0, 255).astype(np.uint8))
        self.bases = new_bases
        self.base = self.bases.get("neutral", list(self.bases.values())[0])
        self._sprites_by_emotion.clear()
        self._eyes_by_emotion.clear()
        self.current_background = bg_spec
        return True

    @property
    def has_expressions(self) -> bool:
        return True

    def emotions(self) -> tuple[str, ...]:
        return tuple(self.bases.keys())

    def has_emotion(self, emotion: str) -> bool:
        return emotion in self.bases

    def base_for(self, emotion: str) -> np.ndarray:
        return self.bases.get(emotion, self.base)

    def sprites_for(self, emotion: str) -> np.ndarray:
        hit = self._sprites_by_emotion.get(emotion)
        if hit is not None:
            return hit
        base_img = self.base_for(emotion)
        mx1, my1, mx2, my2 = self.box
        under = base_img[my1:my2, mx1:mx2].astype(np.float32)
        m = self.mouth_mask
        sprites = []
        for idx, raw in enumerate(self.raw_mouths):
            if idx == self.silence and emotion == "ahegao":
                sprites.append(np.ascontiguousarray(base_img[my1:my2, mx1:mx2]))
                continue
            comp = under * (1.0 - m) + raw.astype(np.float32) * m
            sprites.append(np.clip(comp + 0.5, 0, 255).astype(np.uint8))
        out = np.stack(sprites)
        self._sprites_by_emotion[emotion] = out
        return out

    @property
    def sprites(self) -> np.ndarray:
        return self.sprites_for("neutral")

    def eyes_for(self, emotion: str) -> Optional[np.ndarray]:
        hit = self._eyes_by_emotion.get(emotion)
        if hit is not None:
            return hit
        base_img = self.base_for(emotion)
        ex1, ey1, ex2, ey2 = self.eyes_box
        under = base_img[ey1:ey2, ex1:ex2].astype(np.float32)
        m = self.eye_mask
        closed_crop = self.eye_closed_by_emotion.get(emotion, self.eye_closed).astype(np.float32)
        comp = under * (1.0 - m) + closed_crop * m
        out = np.clip(comp + 0.5, 0, 255).astype(np.uint8)
        self._eyes_by_emotion[emotion] = out
        return out

    def warm(self) -> None:
        for e in self.emotions():
            self.sprites_for(e)
            self.eyes_for(e)

    def indices(self, wav: np.ndarray, fps: float, silence_db: float = -45.0) -> np.ndarray:
        sr = SR
        n = int(len(wav) / sr * fps)
        if n <= 0 or len(wav) < 2:
            return np.zeros(0, dtype=np.int64)

        hop = int(sr / fps)
        n_fft = 1024
        pad = n_fft // 2

        # 1. RMS
        yp_refl = np.pad(wav, (pad, pad), mode="reflect")
        n_rms = 1 + (len(yp_refl) - n_fft) // hop
        f_rms = np.lib.stride_tricks.sliding_window_view(yp_refl, n_fft)[::hop][:n_rms]
        rms = np.sqrt(np.mean(f_rms**2, axis=1))
        mean_rms = float(np.mean(rms))
        silence_thresh = max(0.010, float(np.percentile(rms, 15)) * 1.5)
        if mean_rms > 0.020 and silence_thresh >= mean_rms * 0.8:
            silence_thresh = mean_rms * 0.5

        # 2. ZCR
        yp_edge = np.pad(wav, (pad, pad), mode="edge")
        n_zcr = 1 + (len(yp_edge) - n_fft) // hop
        f_zcr = np.lib.stride_tricks.sliding_window_view(yp_edge, n_fft)[::hop][:n_zcr]
        crossings = np.diff(np.signbit(f_zcr), axis=1) != 0
        zcr = np.sum(crossings, axis=1) / n_fft

        # 3. STFT & SC
        yp_zero = np.pad(wav, (pad, pad), mode="constant")
        n_stft = 1 + (len(yp_zero) - n_fft) // hop
        f_stft = np.lib.stride_tricks.sliding_window_view(yp_zero, n_fft)[::hop][:n_stft]
        win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n_fft) / n_fft)).astype(np.float32)
        D = np.abs(np.fft.rfft(f_stft * win, axis=1)).T

        freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
        sc = (freqs[:, None] * (D / (np.sum(D, axis=0, keepdims=True) + 1e-9))).sum(axis=0)

        b_low = (freqs >= 200) & (freqs < 500)
        b_midlow = (freqs >= 500) & (freqs < 850)
        b_mid = (freqs >= 850) & (freqs < 1600)
        b_midhigh = (freqs >= 1600) & (freqs < 2800)
        b_high = (freqs >= 3000) & (freqs < 7500)

        e_low = D[b_low].sum(axis=0)
        e_midlow = D[b_midlow].sum(axis=0)
        e_mid = D[b_mid].sum(axis=0)
        e_midhigh = D[b_midhigh].sum(axis=0)
        e_high = D[b_high].sum(axis=0)
        total_e = e_low + e_midlow + e_mid + e_midhigh + e_high + 1e-6

        mean_rms = float(np.mean(rms))
        ks = np.zeros(n, dtype=np.int64)

        for i in range(n):
            if i >= len(rms) or rms[i] < silence_thresh:
                ks[i] = 0  # v1_cerrada
                continue

            z = zcr[i]
            c = sc[i]
            p_high = e_high[i] / total_e[i]
            p_low = e_low[i] / total_e[i]
            p_midlow = e_midlow[i] / total_e[i]
            p_mid = e_mid[i] / total_e[i]
            p_midhigh = e_midhigh[i] / total_e[i]

            if (p_high > 0.35 and z > 0.12) or c > 3200:
                ks[i] = 1  # v2_dientes
            elif p_high > 0.25 and p_low < 0.20 and rms[i] < mean_rms:
                ks[i] = 6  # v7_labio_dientes_fv
            else:
                if p_midlow > 0.32 and p_mid > 0.25:
                    ks[i] = 3  # v4_abierta_grande
                elif p_midhigh > 0.28:
                    if p_low > p_midlow:
                        ks[i] = 1  # v2_dientes
                    else:
                        ks[i] = 2  # v3_abierta_media
                elif p_mid > p_midhigh and p_midlow > 0.20:
                    ks[i] = 4  # v5_redonda_o
                elif p_low > 0.35:
                    ks[i] = 5  # v6_redondeada_u
                elif p_midhigh > 0.22 and p_mid > 0.22:
                    ks[i] = 7  # v8_lengua_l
                else:
                    ks[i] = 2  # v3_abierta_media

        for i in range(1, len(ks) - 1):
            if ks[i - 1] == ks[i + 1] and ks[i] != ks[i - 1]:
                ks[i] = ks[i - 1]

        return ks


_atlas_cache: dict[str, tuple[float, CameraAtlas]] = {}


def load_atlas(path: Optional[str] = None) -> CameraAtlas:
    """Carga el atlas (cacheado por ruta+mtime). Levanta si no existe."""
    path = path or atlas_path()
    mtime = os.path.getmtime(path)
    hit = _atlas_cache.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    atlas = CameraAtlas(path)
    atlas.warm()
    _atlas_cache.clear()
    _atlas_cache[path] = (mtime, atlas)
    return atlas


class Compositor:
    """Un solo buffer de frame; por frame solo reescribe la caja de la boca.

    Con expresiones: ``emotion`` cambia la cara base entera (copia unica al cambiar) y los
    sprites pasan a ser solo la elipse de la boca sobre esa cara; ``blink`` pega los ojos
    cerrados (y los restaura al terminar)."""

    def __init__(self, atlas: CameraAtlas, xfade: Optional[bool] = None):
        self.a = atlas
        self.frame = atlas.base.copy()
        x1, y1, x2, y2 = atlas.box
        self.view = self.frame[y1:y2, x1:x2]
        self.prev = atlas.silence
        if xfade is None:
            env_xf = os.environ.get("CAMERA_MOUTH_XFADE", "").strip().lower()
            if env_xf in ("1", "true", "yes", "on"):
                xfade = True
            elif env_xf in ("0", "false", "no", "off"):
                xfade = False
            else:
                # Crisp frame-by-frame (no fade/smearing) for anime/garabato atlases
                xfade = getattr(atlas, "kind", "") != "garabato"
        self.xfade = bool(xfade)
        self.cur: Optional[tuple] = None
        self.emotion = "neutral"
        self.blinking = False
        self._sprites = atlas.sprites
        self._eyes_view: Optional[np.ndarray] = None
        eyes_box = getattr(atlas, "eyes_box", None)
        if eyes_box is None and getattr(atlas, "_expr", None):
            eyes_box = atlas._expr.get("eyes_box")
        if atlas.has_expressions and eyes_box is not None:
            ex1, ey1, ex2, ey2 = eyes_box
            self._eyes_view = self.frame[ey1:ey2, ex1:ex2]

    def _set_emotion(self, emotion: str) -> None:
        if not self.a.has_emotion(emotion):
            emotion = "neutral"
        if emotion == self.emotion:
            return
        np.copyto(self.frame, self.a.base_for(emotion))
        self.emotion = emotion
        self.blinking = False
        self._sprites = self.a.sprites_for(emotion)
        self.cur = None  # la caja de la boca hay que repintarla sobre la cara nueva

    def _set_blink(self, blink: bool) -> None:
        if self._eyes_view is None or blink == self.blinking:
            return
        eyes_box = getattr(self.a, "eyes_box", None)
        if eyes_box is None and getattr(self.a, "_expr", None):
            eyes_box = self.a._expr.get("eyes_box")
        if eyes_box is None:
            return
        ex1, ey1, ex2, ey2 = eyes_box
        if blink:
            patch = self.a.eyes_for(self.emotion)
            if patch is not None:
                np.copyto(self._eyes_view, patch)
        else:
            np.copyto(self._eyes_view, self.a.base_for(self.emotion)[ey1:ey2, ex1:ex2])
        self.blinking = blink

    def set(
        self, k: int, emotion: str = "neutral", blink: bool = False, is_speech: bool = False
    ) -> memoryview:
        self._set_emotion(emotion)
        self._set_blink(False if self.emotion == "ahegao" else blink)
        S = self._sprites
        if self.xfade and k != self.prev:
            # 0.6 * actual + 0.4 * anterior, en enteros
            mixed = (S[k].astype(np.uint16) * 154 + S[self.prev].astype(np.uint16) * 102) >> 8
            np.copyto(self.view, mixed.astype(np.uint8))
            self.cur = ("x", k, self.prev)
        elif self.cur != ("s", k):
            np.copyto(self.view, S[k])
            self.cur = ("s", k)
        self.prev = k
        return memoryview(self.frame).cast("B")

    def close(self) -> None:
        pass


def _mask_tight_bbox(mask_2d: Optional[np.ndarray]) -> Optional[tuple[int, int, int, int]]:
    if mask_2d is None:
        return None
    ys, xs = np.where(mask_2d > 0.005)
    if len(ys) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def _paste_part_roi_numpy(
    dst: np.ndarray,
    crop_u8: np.ndarray,
    mask_f32: np.ndarray,
    M_full: np.ndarray,
    x1: int,
    y1: int,
    color_match: bool = True,
) -> None:
    """Warpea ``crop_u8`` (en coords de base) al ROI correspondiente de ``dst`` usando solo numpy."""
    H, W = dst.shape[:2]
    ch, cw = crop_u8.shape[:2]
    if cw < 2 or ch < 2:
        return

    A = M_full[:, :2]
    t = M_full[:, 2:3]
    corners = np.array([[x1, y1], [x1 + cw, y1], [x1, y1 + ch], [x1 + cw, y1 + ch]], dtype=np.float32)
    dc = (A @ corners.T + t).T

    rx1 = max(0, int(np.floor(dc[:, 0].min())) - 2)
    ry1 = max(0, int(np.floor(dc[:, 1].min())) - 2)
    rx2 = min(W, int(np.ceil(dc[:, 0].max())) + 2)
    ry2 = min(H, int(np.ceil(dc[:, 1].max())) + 2)
    rw, rh = rx2 - rx1, ry2 - ry1
    if rw <= 0 or rh <= 0:
        return

    A_inv = np.linalg.inv(A)
    t_inv = A_inv @ (np.array([[rx1], [ry1]], dtype=np.float32) - t) - np.array([[x1], [y1]], dtype=np.float32)
    gx = np.arange(rw, dtype=np.float32)
    gy = np.arange(rh, dtype=np.float32)
    sx = A_inv[0, 0] * gx[None, :] + A_inv[0, 1] * gy[:, None] + t_inv[0, 0]
    sy = A_inv[1, 0] * gx[None, :] + A_inv[1, 1] * gy[:, None] + t_inv[1, 0]

    valid = (sx >= 0.0) & (sx <= cw - 1.0) & (sy >= 0.0) & (sy <= ch - 1.0)
    sx_c = np.clip(sx, 0.0, cw - 1.001)
    sy_c = np.clip(sy, 0.0, ch - 1.001)
    ix = sx_c.astype(np.int32)
    iy = sy_c.astype(np.int32)
    fx = (sx_c - ix)[..., None]
    fy = (sy_c - iy)[..., None]
    w00 = (1.0 - fx) * (1.0 - fy)
    w10 = fx * (1.0 - fy)
    w01 = (1.0 - fx) * fy
    w11 = fx * fy

    w_src = (
        crop_u8[iy, ix] * w00
        + crop_u8[iy, ix + 1] * w10
        + crop_u8[iy + 1, ix] * w01
        + crop_u8[iy + 1, ix + 1] * w11
    )
    w_msk = (
        mask_f32[iy, ix] * w00[..., 0]
        + mask_f32[iy, ix + 1] * w10[..., 0]
        + mask_f32[iy + 1, ix] * w01[..., 0]
        + mask_f32[iy + 1, ix + 1] * w11[..., 0]
    )
    w_msk *= valid

    roi = dst[ry1:ry2, rx1:rx2].astype(np.float32)
    if color_match:
        ring = (w_msk > 0.05) & (w_msk < 0.75)
        if ring.sum() > 30:
            w_src = np.clip(w_src + (roi[ring].mean(axis=0) - w_src[ring].mean(axis=0)), 0.0, 255.0)
    a = w_msk[..., None]
    dst[ry1:ry2, rx1:rx2] = (roi * (1.0 - a) + w_src * a).clip(0, 255).astype(np.uint8)


class _LoopStream:
    """Decodifica un video loop .mp4 en frames BGR24 via ffmpeg."""

    def __init__(self, path: str, width: int, height: int) -> None:
        self.path = path
        self.frame_bytes = width * height * 3
        self.shape = (height, width, 3)
        self.proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-stream_loop", "-1", "-i", path, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def read_frame(self) -> Optional[np.ndarray]:
        if self.proc.stdout is None:
            return None
        chunks = []
        rem = self.frame_bytes
        while rem > 0:
            b = self.proc.stdout.read(rem)
            if not b:
                return None
            chunks.append(b)
            rem -= len(b)
        raw = b"".join(chunks) if len(chunks) > 1 else chunks[0]
        return np.frombuffer(raw, dtype=np.uint8).reshape(self.shape).copy()

    def close(self) -> None:
        try:
            if self.proc.stdout is not None:
                self.proc.stdout.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=1.0)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


class VideoCompositor:
    """Compositor en vivo sobre video loops (.mp4) con freeze-speech, tracking wl_<emo> y parpadeo por emocion."""

    def __init__(self, atlas: CameraAtlas, xfade: bool = True, freeze_speech: Optional[bool] = None) -> None:
        self.a = atlas
        self.xfade = xfade
        if freeze_speech is None:
            freeze_speech = os.environ.get("CAMERA_VIDEO_FREEZE_SPEECH", "1").strip().lower() not in ("0", "false", "no")
        self.freeze_speech = freeze_speech
        self.decel_frames = 8
        self.frame = atlas.base.copy()
        self.prev = atlas.silence
        self.emotion = "neutral"
        self._stream: Optional[_LoopStream] = None
        self._stream_emo: Optional[str] = None
        self._l_idx = 0
        self._speech_frames = 0
        self._entry_frame: Optional[np.ndarray] = None
        self._entry_M: Optional[np.ndarray] = None
        self._mouth_bbox = _mask_tight_bbox(atlas.mouth_mask_2d)
        self._eyes_bbox = _mask_tight_bbox(atlas.eyes_mask_2d)

    def _loop_for(self, emotion: str) -> tuple[str, Optional[str]]:
        if emotion in self.a.loop_paths:
            return emotion, self.a.loop_paths[emotion]
        if "neutral" in self.a.loop_paths:
            return "neutral", self.a.loop_paths["neutral"]
        if self.a.loop_paths:
            k = next(iter(self.a.loop_paths))
            return k, self.a.loop_paths[k]
        return "neutral", None

    def _ensure_stream(self, emotion: str) -> None:
        target_emo, path = self._loop_for(emotion)
        if path is None:
            return
        if self._stream is not None and self._stream_emo == target_emo:
            return
        self.close()
        self._stream = _LoopStream(path, self.a.W, self.a.H)
        self._stream_emo = target_emo
        self._l_idx = 0

    def _next_loop_frame(self, emotion: str) -> tuple[int, np.ndarray]:
        self._ensure_stream(emotion)
        wl_arr = self.a.wl_by_emotion.get(emotion)
        if wl_arr is None:
            wl_arr = self.a.wl_by_emotion.get("neutral")
        n_loop = len(wl_arr) if wl_arr is not None and len(wl_arr) > 0 else 1
        idx = self._l_idx % n_loop
        frm = self._stream.read_frame() if self._stream is not None else None
        if frm is None:
            return idx, self.a.base_for(emotion).copy()
        self._l_idx = (self._l_idx + 1) % n_loop
        return idx, frm

    def set(
        self, k: int, emotion: str = "neutral", blink: bool = False, is_speech: bool = False
    ) -> memoryview:
        if not self.a.has_emotion(emotion):
            emotion = "neutral"
        if emotion != self.emotion:
            self._entry_frame = None
            self._entry_M = None
        self.emotion = emotion

        wl_arr = self.a.wl_by_emotion.get(emotion)
        if wl_arr is None:
            wl_arr = self.a.wl_by_emotion.get("neutral")
        n_loop = len(wl_arr) if wl_arr is not None and len(wl_arr) > 0 else 1

        if self.freeze_speech and is_speech:
            self._speech_frames += 1
            base_frm = self.a.base_for(emotion)
            M0 = (
                wl_arr[0]
                if (wl_arr is not None and len(wl_arr) > 0)
                else np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
            )

            if self._speech_frames <= self.decel_frames:
                if self._entry_frame is None:
                    cur_idx, cur_frm = self._next_loop_frame(emotion)
                    self._entry_frame = cur_frm
                    self._entry_M = (
                        wl_arr[cur_idx % n_loop]
                        if wl_arr is not None
                        else np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
                    )

                lin_t = self._speech_frames / float(self.decel_frames)
                alpha_ret = lin_t * lin_t * (3.0 - 2.0 * lin_t)
                w2 = int(np.clip(alpha_ret, 0.0, 1.0) * 256)
                w1 = 256 - w2
                frm = (
                    (self._entry_frame.astype(np.uint16) * w1 + base_frm.astype(np.uint16) * w2) >> 8
                ).astype(np.uint8)
                M_cur = (1.0 - alpha_ret) * self._entry_M + alpha_ret * M0
                l_idx = 0
                is_frozen = False
            else:
                frm = base_frm.copy()
                M_cur = M0
                l_idx = 0
                is_frozen = True
        else:
            self._speech_frames = 0
            self._entry_frame = None
            self._entry_M = None
            l_idx, frm = self._next_loop_frame(emotion)
            M_cur = wl_arr[l_idx % n_loop] if wl_arr is not None else np.array([[1, 0, 0], [0, 1, 0]], dtype=np.float32)
            is_frozen = False
        x1, y1, _, _ = self.a.box

        # Parpadeo procedimental solo cuando esta congelado (en movimiento el loop ya parpadea solo)
        if is_frozen and blink and emotion != "ahegao":
            emb_eyes = getattr(self.a, "_embedded_eyes_crops", None) or {}
            ec = emb_eyes[emotion] if emotion in emb_eyes else emb_eyes.get("neutral")
            em_2d = self.a.eyes_mask_2d
            if ec is not None and em_2d is not None:
                if self._eyes_bbox is not None:
                    ex1, ey1, ex2, ey2 = self._eyes_bbox
                    _paste_part_roi_numpy(
                        frm, ec[ey1:ey2, ex1:ex2], em_2d[ey1:ey2, ex1:ex2], M_cur, x1 + ex1, y1 + ey1
                    )
                else:
                    _paste_part_roi_numpy(frm, ec, em_2d, M_cur, x1, y1)

        if is_speech:
            S = self.a.sprites_for(emotion)
            if self.xfade and k != self.prev:
                sp = ((S[k].astype(np.uint16) * 154 + S[self.prev].astype(np.uint16) * 102) >> 8).astype(np.uint8)
            else:
                sp = S[k]
            mm_2d = self.a.mouth_mask_2d
            if mm_2d is not None:
                if self._mouth_bbox is not None:
                    mx1, my1, mx2, my2 = self._mouth_bbox
                    _paste_part_roi_numpy(
                        frm, sp[my1:my2, mx1:mx2], mm_2d[my1:my2, mx1:mx2], M_cur, x1 + mx1, y1 + my1
                    )
                else:
                    _paste_part_roi_numpy(frm, sp, mm_2d, M_cur, x1, y1)
            else:
                _, _, x2, y2 = self.a.box
                frm[y1:y2, x1:x2] = sp
        self.prev = k
        np.copyto(self.frame, frm)
        return memoryview(self.frame).cast("B")

    def close(self) -> None:
        if self._stream is not None:
            self._stream.close()
            self._stream = None
            self._stream_emo = None


# ── feeder ───────────────────────────────────────────────────────────────────
class FaceFeeder(threading.Thread):
    """Escribe frames BGR a la FIFO que lee el ffmpeg de la camara, a ``fps`` fijos."""

    def __init__(
        self,
        atlas: CameraAtlas,
        fifo_path: str,
        fps: float = DEFAULT_FACE_FPS,
        offset_ms: float = 0.0,
        clock=time.monotonic,
        emotion_hold: Optional[float] = None,
        rest_emotion: str = "neutral",
        rng: Optional[random.Random] = None,
    ) -> None:
        super().__init__(name="CameraFaceFeeder", daemon=True)
        self.atlas = atlas
        self.fifo_path = fifo_path
        self.fps = float(fps)
        self.offset = float(offset_ms) / 1000.0
        self._clock = clock
        self._lock = threading.Lock()
        self._ks: Optional[np.ndarray] = None
        self._t_audio = 0.0
        self._token = 0
        self._stop_ev = threading.Event()
        self.frames_written = 0
        self.mouth_frames = 0  # frames escritos con una boca distinta de la de reposo
        # expresion: la emocion de la respuesta rige hasta ``_emotion_until`` y despues vuelve
        # al reposo (neutral, o enojado en un dia cruzado).
        self.emotion_hold = emotion_hold_seconds() if emotion_hold is None else float(emotion_hold)
        self._rest_emotion = normalize_emotion(rest_emotion)
        self._emotion = "neutral"
        self._emotion_until = 0.0
        self._rng = rng or random.Random()
        self._next_blink = 0.0
        self._blink_left = 0
        self._last_shown = "neutral"
        self.blinks = 0

    # -- API (cualquier hilo) --
    def speak(
        self, wav_path: str, t_audio: Optional[float] = None, emotion: Optional[str] = None
    ) -> None:
        """El audio ``wav_path`` esta sonando (o arranca ahora): mover la boca con el.

        ``emotion`` (neutral/enojado/triste/sassy; invalida => neutral) se aplica ya y queda
        hasta ``emotion_hold`` s despues de que termine el audio. ``None`` = no tocarla (segunda
        mitad de una respuesta partida): solo se extiende el plazo."""
        t_audio = self._clock() if t_audio is None else t_audio
        with self._lock:
            self._token += 1
            token = self._token
            self._ks = None
            self._t_audio = t_audio
            if emotion is not None:
                self._emotion = normalize_emotion(emotion)
            # hasta que se sepa el largo del audio, la emocion no vence
            self._emotion_until = float("inf")
        threading.Thread(
            target=self._prepare, args=(token, wav_path), name="CameraFacePrep", daemon=True
        ).start()

    def set_rest_emotion(self, emotion: str) -> None:
        """Cara de reposo (cuando no hay emocion vigente): neutral, o enojado en un dia cruzado."""
        with self._lock:
            self._rest_emotion = normalize_emotion(emotion)

    def _shown_emotion(self, now: float) -> str:
        """Emocion que se ve ahora. ``neutral`` pedida por una respuesta = la cara de reposo."""
        with self._lock:
            e = self._emotion if now < self._emotion_until else "neutral"
            if e == "neutral":
                e = self._rest_emotion
            return e if self.atlas.has_emotion(e) else "neutral"

    def _blink_now(self, now: float, changed: bool) -> bool:
        """Parpadeo: cada 3-5 s con azar, 2-4 frames; forzado al cambiar de expresion."""
        if not self.atlas.has_expressions:
            return False
        if changed or (self._blink_left <= 0 and now >= self._next_blink):
            self._blink_left = self._rng.randint(*BLINK_FRAMES)
            self._next_blink = now + self._rng.uniform(*BLINK_INTERVAL)
            self.blinks += 1
        if self._blink_left > 0:
            self._blink_left -= 1
            return True
        return False

    def clear(self) -> None:
        """Cortar el movimiento de boca (el audio termino o lo cortaron)."""
        with self._lock:
            self._token += 1
            self._ks = None
            if self._emotion_until == float("inf"):  # cortaron antes de saber el largo
                self._emotion_until = self._clock() + self.emotion_hold

    def stop(self) -> None:
        self._stop_ev.set()

    # -- internals --
    def _prepare(self, token: int, wav_path: str) -> None:
        try:
            ks = self.atlas.indices(self.atlas.decode_16k(wav_path), self.fps)
        except Exception:
            log.warning("[CAMERA-FACE] could not compute mouth sequence for %s", wav_path, exc_info=True)
            with self._lock:
                if token == self._token:
                    self._emotion_until = self._clock() + self.emotion_hold
            return
        with self._lock:
            if token == self._token:
                self._ks = ks
                self._emotion_until = self._t_audio + len(ks) / self.fps + self.emotion_hold

    def _current_index(self, now: float) -> int:
        with self._lock:
            ks = self._ks
            if ks is None:
                return self.atlas.silence
            i = int((now - self._t_audio - self.offset) * self.fps)
            if i < 0:
                return self.atlas.silence
            if i >= len(ks):
                self._ks = None
                return self.atlas.silence
            return int(ks[i])

    def _open_fifo(self) -> Optional[int]:
        """Abre la FIFO sin bloquear (falla con ENXIO hasta que ffmpeg la abre para leer)."""
        while not self._stop_ev.is_set():
            try:
                fd = os.open(self.fifo_path, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as e:
                if e.errno not in (errno.ENXIO, errno.ENOENT):
                    log.warning("[CAMERA-FACE] open fifo failed: %s", e)
                self._stop_ev.wait(0.05)
                continue
            try:
                import fcntl

                fcntl.fcntl(fd, getattr(fcntl, "F_SETPIPE_SZ", 1031), 1 << 20)
            except Exception:
                pass
            return fd
        return None

    def _write_all(self, fd: int, buf: memoryview) -> bool:
        off, total = 0, len(buf)
        while off < total:
            if self._stop_ev.is_set():
                return False
            try:
                off += os.write(fd, buf[off:])
            except BlockingIOError:
                select.select([], [fd], [], 0.2)
        return True

    def run(self) -> None:
        if getattr(self.atlas, "kind", None) == "video" and getattr(self.atlas, "loop_paths", None):
            comp: Compositor | VideoCompositor = VideoCompositor(self.atlas)
        else:
            comp = Compositor(self.atlas)
        fd: Optional[int] = None
        t0 = self._clock()
        n = 0
        try:
            while not self._stop_ev.is_set():
                delay = t0 + n / self.fps - self._clock()
                if delay > 0:
                    if self._stop_ev.wait(delay):
                        break
                elif delay < -0.5:  # nos atrasamos (ffmpeg no leia): no mandar rafagas
                    t0, n = self._clock(), 0
                if fd is None:
                    fd = self._open_fifo()
                    if fd is None:
                        break
                    t0, n = self._clock(), 0
                now = self._clock()
                k = self._current_index(now)
                with self._lock:
                    is_speech = (self._ks is not None) or (self._emotion_until == float("inf"))
                emotion = self._shown_emotion(now)
                changed = emotion != self._last_shown
                self._last_shown = emotion
                buf = comp.set(k, emotion, self._blink_now(now, changed), is_speech=is_speech)
                try:
                    ok = self._write_all(fd, buf)
                except OSError:  # EPIPE: ffmpeg murio / se reinicio el player
                    ok = False
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    fd = None
                    continue
                if not ok:
                    break
                self.frames_written += 1
                if k != self.atlas.silence:
                    self.mouth_frames += 1
                n += 1
        except Exception:
            log.exception("[CAMERA-FACE] feeder crashed")
        finally:
            try:
                comp.close()
            except Exception:
                pass
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
