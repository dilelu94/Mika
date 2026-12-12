#!/usr/bin/env python3
"""Train a custom openWakeWord-compatible `.onnx` head (e.g. `ey mika` / `che mika`).

Pipeline:
1. Synthesizes positive wake-word clips (Piper TTS + speed/pitch/noise augmentation)
   and combines them with any real 16 kHz WAV clips in `data/wake_samples/positive/`.
2. Synthesizes negative Spanish/near-miss clips + loads `data/wake_samples/negative/`.
3. Extracts `(16, 96)` Google Speech Embedding windows using `assets/wakeword/melspectrogram.onnx`
   and `assets/wakeword/embedding_model.onnx`.
4. Trains a lightweight 2-layer neural head in PyTorch and exports `assets/wakeword/che_mika.onnx`
   with the exact `(batch, 16, 96) -> (batch, 1)` signature expected by `mika/voice/wake_oww.py`.

Usage:
    python scripts/train_wakeword.py --phrases "ey mika,che mika,mika" --out assets/wakeword/che_mika.onnx
"""

from __future__ import annotations

import argparse
import glob
import os
import random
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mika.voice.wake_oww import CHUNK, _FEATURES, _MEL_OVERLAP, _MEL_WINDOW

DEFAULT_POSITIVES = [
    "ey mika",
    "hey mika",
    "che mika",
    "mika",
    "oye mika",
    "che mica",
    "ey mica",
]

DEFAULT_NEGATIVES = [
    "hola gente cómo están",
    "che mirá esto",
    "amiga vení un toque",
    "micaela dónde estás",
    "mira qué buena partida",
    "bueno dale arrancamos",
    "no entendí nada boludo",
    "qué hacés perdido",
    "prendé la cámara",
    "poné música",
    "che indio contate algo",
    "me voy a dormir",
    "esperá un segundo",
    "jajaja qué hdp",
    "tengo hambre",
]


def _load_wav_16k_int16(path: Path) -> np.ndarray:
    with wave.open(str(path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
        sr = wf.getframerate()
        ch = wf.getnchannels()
    pcm = np.frombuffer(raw, dtype=np.int16)
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1).astype(np.int16)
    if sr != 16000:
        with tempfile.NamedTemporaryFile(suffix=".wav") as tmp_out:
            subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-y", "-i", str(path), "-ar", "16000", "-ac", "1", tmp_out.name],
                check=True,
            )
            return _load_wav_16k_int16(Path(tmp_out.name))
    return pcm


def _synth_piper(text: str, model_path: Path, out_wav: Path, length_scale: float = 1.0) -> bool:
    piper_bin = shutil.which("piper")
    if piper_bin:
        res = subprocess.run(
            [
                piper_bin,
                "--model", str(model_path),
                "--output_file", str(out_wav),
                "--length_scale", f"{length_scale:.2f}",
                "--noise_scale", "0.75",
            ],
            input=text.encode("utf-8"),
            capture_output=True,
        )
        return res.returncode == 0 and out_wav.is_file()
    try:
        from piper.voice import PiperVoice  # type: ignore

        voice = PiperVoice.load(str(model_path))
        with wave.open(str(out_wav), "wb") as wf:
            voice.synthesize(text, wf)
        return out_wav.is_file()
    except Exception:
        return False


def _augment_pcm(pcm: np.ndarray, rng: random.Random) -> np.ndarray:
    x = pcm.astype(np.float32)
    gain = rng.uniform(0.45, 1.25)
    noise_amp = rng.uniform(5.0, 95.0)
    x = x * gain + np.random.default_rng(rng.randint(0, 99999)).normal(0.0, noise_amp, size=x.shape)
    # Pad with 0.3–0.8s trailing silence so the wake word lands inside the 1.28s window
    pre = np.zeros(rng.randint(800, 4000), dtype=np.float32)
    post = np.zeros(rng.randint(2400, 9600), dtype=np.float32)
    return np.clip(np.concatenate([pre, x, post]), -32768, 32767).astype(np.int16)


def _extract_windows(pcm: np.ndarray, mel_sess, emb_sess, mel_in: str, emb_in: str) -> list[np.ndarray]:
    tail = np.zeros(_MEL_OVERLAP, np.int16)
    mel_buf = np.ones((_MEL_WINDOW, 32), np.float32)
    feat_buf = np.zeros((_FEATURES, 96), np.float32)
    windows: list[np.ndarray] = []

    n_chunks = len(pcm) // CHUNK
    for i in range(n_chunks):
        chunk = pcm[i * CHUNK : (i + 1) * CHUNK]
        inp = np.concatenate([tail, chunk]).astype(np.float32)[None, :]
        tail = chunk[-_MEL_OVERLAP:]
        spec = np.squeeze(mel_sess.run(None, {mel_in: inp})[0]) / 10.0 + 2.0
        mel_buf = np.roll(mel_buf, -len(spec), axis=0)
        mel_buf[-len(spec) :] = spec
        emb = emb_sess.run(None, {emb_in: mel_buf[None, :, :, None]})[0].reshape(-1)
        feat_buf = np.roll(feat_buf, -1, axis=0)
        feat_buf[-1] = emb
        if i >= _FEATURES:
            windows.append(feat_buf.copy())
    return windows


def train(args: argparse.Namespace) -> None:
    try:
        import onnxruntime as ort
        import torch
        import torch.nn as nn
    except ImportError as e:
        raise SystemExit(
            f"Missing training dependency ({e}). Install torch + onnxruntime (`pip install torch onnx`)."
        )

    asset_dir = REPO_ROOT / "assets" / "wakeword"
    mel_sess = ort.InferenceSession(str(asset_dir / "melspectrogram.onnx"), providers=["CPUExecutionProvider"])
    emb_sess = ort.InferenceSession(str(asset_dir / "embedding_model.onnx"), providers=["CPUExecutionProvider"])
    mel_in = mel_sess.get_inputs()[0].name
    emb_in = emb_sess.get_inputs()[0].name

    piper_models = sorted((REPO_ROOT / "data" / "piper_voices").glob("*.onnx"))
    phrases = [p.strip() for p in args.phrases.split(",") if p.strip()]
    rng = random.Random(42)

    X_list: list[np.ndarray] = []
    y_list: list[float] = []

    # 1. Real user WAV recordings if present
    for label, sub in ((1.0, "positive"), (0.0, "negative")):
        sample_dir = REPO_ROOT / "data" / "wake_samples" / sub
        if sample_dir.is_dir():
            for wav_p in sorted(sample_dir.glob("*.wav")):
                pcm = _load_wav_16k_int16(wav_p)
                wins = _extract_windows(pcm, mel_sess, emb_sess, mel_in, emb_in)
                if label == 1.0 and wins:
                    # Take peak-energy windows near phrase end
                    X_list.extend(wins[-3:])
                    y_list.extend([1.0] * len(wins[-3:]))
                else:
                    X_list.extend(wins)
                    y_list.extend([label] * len(wins))

    # 2. Synthetic Piper samples + augmentation
    if piper_models:
        with tempfile.TemporaryDirectory() as td:
            for model_p in piper_models:
                for phrase in phrases:
                    for ls in (0.88, 1.0, 1.15):
                        wav_out = Path(td) / "pos.wav"
                        if _synth_piper(phrase, model_p, wav_out, length_scale=ls):
                            base_pcm = _load_wav_16k_int16(wav_out)
                            for _ in range(args.aug_per_clip):
                                aug = _augment_pcm(base_pcm, rng)
                                wins = _extract_windows(aug, mel_sess, emb_sess, mel_in, emb_in)
                                if wins:
                                    # End of phrase is where the wake detector fires
                                    pick = wins[max(0, len(wins) - 4) :]
                                    X_list.extend(pick)
                                    y_list.extend([1.0] * len(pick))

                for neg in DEFAULT_NEGATIVES:
                    wav_out = Path(td) / "neg.wav"
                    if _synth_piper(neg, model_p, wav_out, length_scale=1.0):
                        base_pcm = _load_wav_16k_int16(wav_out)
                        for _ in range(max(1, args.aug_per_clip // 2)):
                            aug = _augment_pcm(base_pcm, rng)
                            wins = _extract_windows(aug, mel_sess, emb_sess, mel_in, emb_in)
                            X_list.extend(wins)
                            y_list.extend([0.0] * len(wins))

    # Pure silence / white-noise negatives
    for _ in range(40):
        noise = np.random.default_rng(rng.randint(0, 99999)).normal(0.0, 120.0, size=16000 * 2).astype(np.int16)
        wins = _extract_windows(noise, mel_sess, emb_sess, mel_in, emb_in)
        X_list.extend(wins)
        y_list.extend([0.0] * len(wins))

    if not X_list or sum(1 for y in y_list if y > 0.5) < 5:
        raise SystemExit("Not enough positive samples. Add WAVs to data/wake_samples/positive/ or Piper models.")

    X = torch.tensor(np.stack(X_list), dtype=torch.float32)  # (N, 16, 96)
    y = torch.tensor(y_list, dtype=torch.float32)[:, None]

    class WakeHead(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.net = nn.Sequential(
                nn.Flatten(),
                nn.Linear(_FEATURES * 96, 128),
                nn.LayerNorm(128),
                nn.ReLU(),
                nn.Dropout(0.25),
                nn.Linear(128, 32),
                nn.ReLU(),
                nn.Linear(32, 1),
                nn.Sigmoid(),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.net(x)

    model = WakeHead()
    pos_weight = float((y == 0).sum() / max(1, (y == 1).sum()))
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    bce = nn.BCELoss(reduction="none")

    model.train()
    for epoch in range(1, args.epochs + 1):
        perm = torch.randperm(len(X))
        total_loss = 0.0
        for i in range(0, len(X), 64):
            idx = perm[i : i + 64]
            pred = model(X[idx])
            w = torch.where(y[idx] > 0.5, pos_weight, 1.0)
            loss = (bce(pred, y[idx]) * w).mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            total_loss += float(loss.item())
        if epoch % 5 == 0 or epoch == args.epochs:
            print(f"Epoch {epoch:02d}/{args.epochs} loss={total_loss:.4f}")

    model.eval()
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    dummy = torch.zeros(1, _FEATURES, 96, dtype=torch.float32)
    torch.onnx.export(
        model,
        dummy,
        str(out_path),
        input_names=["input"],
        output_names=["output"],
        dynamic_axes={"input": {0: "batch"}, "output": {0: "batch"}},
        opset_version=14,
    )
    print(f"Exported {out_path} (pos={int((y == 1).sum())}, neg={int((y == 0).sum())})")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--phrases", default=",".join(DEFAULT_POSITIVES))
    p.add_argument("--out", default=str(REPO_ROOT / "assets" / "wakeword" / "che_mika.onnx"))
    p.add_argument("--aug-per-clip", type=int, default=6)
    p.add_argument("--epochs", type=int, default=25)
    train(p.parse_args())
