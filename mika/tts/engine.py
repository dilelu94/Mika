"""Multi-persona TTS engine (Phonon `ptts` + Piper fallback + FFmpeg voice effects)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from mika import config
from mika.brain.personas import PersonaConfig

log = logging.getLogger("mika.tts")

PHONON_MODEL_URI = "hf://gradium/phonon-40m-es@be12356de16e416922b55f5bc3a7b989c254dcc3"

VOICE_EFFECT_FILTERS: dict[str, str] = {
    "normal": "",
    "robot": "afftfilt=real='hypot(re,im)*sin(0)':imag='hypot(re,im)*cos(0)':win_size=512:overlap=0.75",
    "ardilla": "asetrate=24000*1.38,aresample=24000,atempo=0.82",
    "grave": "asetrate=24000*0.76,aresample=24000,atempo=1.18",
    "eco": "aecho=0.8:0.88:180:0.45",
    "telefono": "highpass=f=300,lowpass=f=3200,acrusher=bits=10:mode=log",
    "cueva": "aecho=0.8:0.9:350|700:0.45|0.25",
}

INDIO_MIC_FILTER = "highpass=f=160,lowpass=f=3800,acrusher=bits=14:mode=log,dynaudnorm,volume=1.22"


def split_for_streaming(text: str, threshold: int = 140) -> tuple[str, str]:
    """Split long replies (>= 140 chars) once at a sentence boundary for low-latency TTS."""
    clean = (text or "").strip()
    if len(clean) < threshold:
        return clean, ""
    mid = len(clean) // 2
    best_split = -1
    for m in re.finditer(r"[.!?…]+(?:\s+|$)", clean):
        end = m.end()
        if 35 <= end <= len(clean) - 20:
            if best_split == -1 or abs(end - mid) < abs(best_split - mid):
                best_split = end
    if best_split != -1:
        return clean[:best_split].strip(), clean[best_split:].strip()
    return clean, ""


def _find_ptts_binary() -> Optional[str]:
    local_bin = config.DATA_DIR / "bin" / "ptts"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    return shutil.which("ptts")


def _find_piper_binary() -> Optional[str]:
    return shutil.which("piper")


def _apply_ffmpeg_filter(in_wav: str, out_wav: str, filter_str: str) -> str:
    if not filter_str:
        return in_wav
    cmd = [
        "ffmpeg", "-loglevel", "error", "-y",
        "-i", in_wav,
        "-af", filter_str,
        out_wav,
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=30)
    if res.returncode == 0 and os.path.isfile(out_wav):
        try:
            os.remove(in_wav)
        except OSError:
            pass
        return out_wav
    return in_wav


def _synthesize_phonon_sync(text: str, voice: str, out_wav: str, is_indio: bool) -> bool:
    ptts_bin = _find_ptts_binary()
    if not ptts_bin:
        return False
    voice_arg = config.resolve_path(voice) if voice.endswith(".safetensors") else voice
    cmd = [
        ptts_bin,
        "--model", PHONON_MODEL_URI,
        "--lang", "es",
        "--quant", "q8",
        "--voice", voice_arg,
        "--output", out_wav,
        text,
    ]
    if is_indio:
        cmd.extend(["--temperature", "0.8"])
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=45)
        return res.returncode == 0 and os.path.isfile(out_wav) and os.path.getsize(out_wav) > 100
    except Exception as e:
        log.warning("Phonon TTS failed: %s", e)
        return False


def _synthesize_piper_sync(text: str, model_path: str, out_wav: str) -> bool:
    piper_bin = _find_piper_binary()
    if not model_path or not os.path.isfile(model_path):
        return False

    if piper_bin:
        cmd = [
            piper_bin,
            "--model", model_path,
            "--output_file", out_wav,
            "--noise-scale", "0.75",
            "--noise-w", "0.85",
        ]
        try:
            res = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=30)
            return res.returncode == 0 and os.path.isfile(out_wav) and os.path.getsize(out_wav) > 100
        except Exception as e:
            log.warning("Piper CLI failed: %s", e)

    # Python piper-tts module fallback
    try:
        import wave
        from piper.voice import PiperVoice  # type: ignore

        voice = PiperVoice.load(model_path)
        with wave.open(out_wav, "wb") as wf:
            voice.synthesize(text, wf)
        return os.path.isfile(out_wav) and os.path.getsize(out_wav) > 100
    except Exception as e:
        log.warning("Piper Python fallback failed: %s", e)
        return False


def synthesize_sync(text: str, persona: PersonaConfig, effect: str = "normal") -> Optional[str]:
    """Synchronously generate a WAV file for `persona` with optional FFmpeg voice effect."""
    clean = (text or "").strip()
    if not clean:
        return None
    fd, raw_wav = tempfile.mkstemp(prefix=f"mika_tts_{persona.id}_", suffix=".wav")
    os.close(fd)

    ok = _synthesize_phonon_sync(clean, persona.voice, raw_wav, is_indio=(persona.id == "indio"))
    if not ok:
        ok = _synthesize_piper_sync(clean, persona.piper_voice, raw_wav)
    if not ok:
        try:
            os.remove(raw_wav)
        except OSError:
            pass
        return None

    filters: list[str] = []
    if persona.use_indio_mic_filter:
        filters.append(INDIO_MIC_FILTER)
    eff_f = VOICE_EFFECT_FILTERS.get((effect or "normal").strip().lower(), "")
    if eff_f:
        filters.append(eff_f)

    if filters:
        fd2, filt_wav = tempfile.mkstemp(prefix=f"mika_tts_fx_{persona.id}_", suffix=".wav")
        os.close(fd2)
        return _apply_ffmpeg_filter(raw_wav, filt_wav, ",".join(filters))
    return raw_wav


async def synthesize_tts(text: str, persona: PersonaConfig, effect: str = "normal") -> Optional[str]:
    """Offload sync TTS synthesis and FFmpeg filtering to a worker thread."""
    return await asyncio.to_thread(synthesize_sync, text, persona, effect)
