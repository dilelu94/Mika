#!/usr/bin/env python3
"""Build Mika's transparent RGBA assets and GarabatoAtlas (.npz) with dynamic background support.

Extracts a clean foreground alpha mask (`fg_mask`) from the chroma-key reference,
saves backgroundless RGBA PNGs into `assets/camera/mika_src/`, auto-detects exact
eye and mouth bounding boxes by frame-differencing against `neutral`, and packs
`data/camera/mika_garabato.npz`.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

TARGET_W, TARGET_H = 1280, 720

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


def _load_rgb(path: Path, size: tuple[int, int] = (TARGET_W, TARGET_H)) -> np.ndarray:
    img = Image.open(path).convert("RGB").resize(size, Image.Resampling.LANCZOS)
    return np.asarray(img, dtype=np.uint8)


def _extract_chroma_mask(chroma_rgb: np.ndarray) -> np.ndarray:
    """Compute foreground alpha mask (0.0=bg, 1.0=fg) from a #00FF00 chroma-key frame."""
    r = chroma_rgb[..., 0].astype(np.float32)
    g = chroma_rgb[..., 1].astype(np.float32)
    b = chroma_rgb[..., 2].astype(np.float32)

    # Green dominance metric: high where green screen is present
    rb_max = np.maximum(r, b)
    green_excess = g - rb_max

    # Soft ramp: green_excess <= 35 -> fg (1.0), >= 95 -> bg (0.0)
    alpha = 1.0 - np.clip((green_excess - 35.0) / 60.0, 0.0, 1.0)
    # Also ensure very dark pixels (black hair/hoodie) are solidly foreground
    luma = 0.299 * r + 0.587 * g + 0.114 * b
    alpha = np.where((luma < 55.0) & (green_excess < 60.0), 1.0, alpha)

    # Slight feathering on the silhouette edge via PIL GaussianBlur
    alpha_u8 = np.clip(alpha * 255.0 + 0.5, 0, 255).astype(np.uint8)
    pil_a = Image.fromarray(alpha_u8, mode="L").filter(ImageFilter.GaussianBlur(radius=0.8))
    return np.asarray(pil_a, dtype=np.float32) / 255.0


def _soft_ellipse_mask(h: int, w: int, margin: float = 0.12) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cy, cx = (h - 1) / 2.0, (w - 1) / 2.0
    ry, rx = max(1.0, h * (0.5 - margin)), max(1.0, w * (0.5 - margin))
    dist = np.sqrt(((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2)
    mask = np.clip((1.0 - dist) / 0.28, 0.0, 1.0)
    return mask.astype(np.float32)


def _detect_diff_box(
    ref_rgb: np.ndarray,
    variants_rgb: list[np.ndarray],
    search_y: tuple[float, float],
    search_x: tuple[float, float],
    pad_x: int,
    pad_y: int,
    thresh: float = 18.0,
) -> tuple[int, int, int, int]:
    h, w = ref_rgb.shape[:2]
    sy1, sy2 = int(h * search_y[0]), int(h * search_y[1])
    sx1, sx2 = int(w * search_x[0]), int(w * search_x[1])

    diff = np.zeros((sy2 - sy1, sx2 - sx1), dtype=np.float32)
    ref_roi = ref_rgb[sy1:sy2, sx1:sx2].astype(np.float32)
    for var in variants_rgb:
        v_roi = var[sy1:sy2, sx1:sx2].astype(np.float32)
        d = np.abs(v_roi - ref_roi).mean(axis=2)
        diff = np.maximum(diff, d)

    ys, xs = np.where(diff > thresh)
    if ys.size < 20:
        # Safe fallback centered in search box
        return (sx1 + pad_x, sy1 + pad_y, sx2 - pad_x, sy2 - pad_y)

    y1 = max(0, sy1 + int(np.percentile(ys, 2)) - pad_y)
    y2 = min(h, sy1 + int(np.percentile(ys, 98)) + pad_y)
    x1 = max(0, sx1 + int(np.percentile(xs, 2)) - pad_x)
    x2 = min(w, sx1 + int(np.percentile(xs, 98)) + pad_x)
    return (x1, y1, x2, y2)


def _save_rgba(rgb: np.ndarray, alpha: np.ndarray, out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Premultiply background out cleanly (zero out transparent RGB so edges stay crisp)
    clean_rgb = np.where(alpha[..., None] > 0.02, rgb, 0).astype(np.uint8)
    a_u8 = np.clip(alpha * 255.0 + 0.5, 0, 255).astype(np.uint8)
    rgba = np.dstack([clean_rgb, a_u8])
    Image.fromarray(rgba, mode="RGBA").save(out_path)


def _rgb_to_bgr(rgb: np.ndarray) -> np.ndarray:
    return np.ascontiguousarray(rgb[..., ::-1])


def _blend(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    return np.clip(a.astype(np.float32) * (1.0 - t) + b.astype(np.float32) * t + 0.5, 0, 255).astype(np.uint8)


def build_atlas(src_dir: Path, repo_root: Path) -> None:
    def _find(prefix: str) -> Path:
        matches = sorted(src_dir.glob(f"{prefix}*"))
        if not matches:
            raise FileNotFoundError(f"Missing image matching {prefix}* in {src_dir}")
        return matches[-1]

    neutral = _load_rgb(_find("mika_base_neutral"))
    feliz = _load_rgb(_find("mika_base_feliz"))
    enojado = _load_rgb(_find("mika_base_enojado"))
    triste = _load_rgb(_find("mika_base_triste"))
    sassy = _load_rgb(_find("mika_base_sassy"))
    blink = _load_rgb(_find("mika_base_blink"))
    chroma = _load_rgb(_find("mika_chroma_mask"))

    m_med = _load_rgb(_find("mika_mouth_med"))
    m_wide = _load_rgb(_find("mika_mouth_wide"))
    m_o = _load_rgb(_find("mika_mouth_o"))
    m_teeth = _load_rgb(_find("mika_mouth_teeth"))

    fg_mask = _extract_chroma_mask(chroma)  # (H, W) float32 in [0, 1]
    fg_mask_u8 = np.clip(fg_mask * 255.0 + 0.5, 0, 255).astype(np.uint8)

    # Save transparent RGBA PNGs (sin fondo!) to assets/camera/mika_src/
    mika_src_out = repo_root / "assets" / "camera" / "mika_src"
    named_frames = {
        "neutral": neutral,
        "feliz": feliz,
        "enojado": enojado,
        "triste": triste,
        "sassy": sassy,
        "blink": blink,
        "mouth_med": m_med,
        "mouth_wide": m_wide,
        "mouth_o": m_o,
        "mouth_teeth": m_teeth,
    }
    for name, frame in named_frames.items():
        _save_rgba(frame, fg_mask, mika_src_out / f"{name}.png")

    # Auto-detect exact eye_box (eyelid region below eyebrows) and mouth_box via frame difference
    eye_box = _detect_diff_box(
        neutral, [blink], search_y=(0.35, 0.50), search_x=(0.36, 0.64), pad_x=14, pad_y=10, thresh=18.0
    )
    mouth_box = _detect_diff_box(
        neutral,
        [m_med, m_wide, m_o, m_teeth],
        search_y=(0.48, 0.65),
        search_x=(0.42, 0.58),
        pad_x=22,
        pad_y=16,
        thresh=14.0,
    )
    print(f"Detected eye_box={eye_box}, mouth_box={mouth_box}")

    ex1, ey1, ex2, ey2 = eye_box
    mx1, my1, mx2, my2 = mouth_box
    mouth_mask = _soft_ellipse_mask(my2 - my1, mx2 - mx1, margin=0.08)

    # Compute a 100% opaque pixel-accurate mask of ONLY the changing eyes (|blink - neutral|),
    # dilated to cover eyelashes/irises completely and feathered only 2px at the outer skin boundary.
    # This avoids semi-transparent ghosting and preserves eyebrows, blush, and tears.
    n_roi = neutral[ey1:ey2, ex1:ex2].astype(np.float32)
    b_roi = blink[ey1:ey2, ex1:ex2].astype(np.float32)
    eye_diff = np.abs(b_roi - n_roi).mean(axis=2)
    raw_bin = (eye_diff > 14.0).astype(np.uint8) * 255
    # Dilate using MaxFilter(9) then feather outer 2px with GaussianBlur(1.5)
    dilated = Image.fromarray(raw_bin, mode="L").filter(ImageFilter.MaxFilter(9))
    feathered = dilated.filter(ImageFilter.GaussianBlur(radius=1.5))
    eye_diff_mask = np.clip(np.asarray(feathered, dtype=np.float32) / 200.0, 0.0, 1.0)
    # Keep top 12% strictly 0 so angled angry/sad eyebrows are never clipped
    eh = ey2 - ey1
    eye_diff_mask[: max(1, int(eh * 0.12)), :] = 0.0
    eye_mask = eye_diff_mask
    eye_alpha_3 = eye_diff_mask[..., None]

    emo_bases = {
        "neutral": neutral,
        "feliz": feliz,
        "enojado": enojado,
        "triste": triste,
        "sassy": sassy,
    }
    eye_closed_by_emo: dict[str, np.ndarray] = {}
    for emo, emo_rgb in emo_bases.items():
        explicit_matches = sorted(src_dir.glob(f"mika_blink_{emo}*"))
        if explicit_matches:
            emo_blink_full = _load_rgb(explicit_matches[-1])
        elif emo == "neutral":
            emo_blink_full = blink
        else:
            emo_blink_full = emo_rgb.copy()
            under = emo_rgb[ey1:ey2, ex1:ex2].astype(np.float32)
            blended = under * (1.0 - eye_alpha_3) + b_roi * eye_alpha_3
            emo_blink_full[ey1:ey2, ex1:ex2] = np.clip(blended + 0.5, 0, 255).astype(np.uint8)
        _save_rgba(emo_blink_full, fg_mask, mika_src_out / f"blink_{emo}.png")
        eye_closed_by_emo[f"eye_closed_{emo}"] = _rgb_to_bgr(emo_blink_full[ey1:ey2, ex1:ex2])

    # Extract BGR mouth crops & map all 10 VISEMA_NAMES
    c_closed = _rgb_to_bgr(neutral[my1:my2, mx1:mx2])
    c_teeth = _rgb_to_bgr(m_teeth[my1:my2, mx1:mx2])
    c_med = _rgb_to_bgr(m_med[my1:my2, mx1:mx2])
    c_wide = _rgb_to_bgr(m_wide[my1:my2, mx1:mx2])
    c_o = _rgb_to_bgr(m_o[my1:my2, mx1:mx2])

    visemas = {
        "mouth_v1_cerrada": c_closed,
        "mouth_v2_dientes": c_teeth,
        "mouth_v3_abierta_media": c_med,
        "mouth_v4_abierta_grande": c_wide,
        "mouth_v5_redonda_o": c_o,
        "mouth_v6_redondeada_u": _blend(c_o, c_closed, 0.35),
        "mouth_v7_labio_dientes_fv": _blend(c_teeth, c_closed, 0.45),
        "mouth_v8_lengua_l": _blend(c_med, c_teeth, 0.35),
        "mouth_extra_mordiendo_labio": _blend(c_closed, c_teeth, 0.30),
        "mouth_extra_dientes_apretados": c_teeth,
    }

    # Zero-out background in base_<emo> so fg_mask composites cleanly onto any dynamic background
    def _clean_fg_bgr(rgb: np.ndarray) -> np.ndarray:
        fg_only = (rgb.astype(np.float32) * fg_mask[..., None] + 0.5).clip(0, 255).astype(np.uint8)
        return _rgb_to_bgr(fg_only)

    out_npz = repo_root / "data" / "camera" / "mika.npz"
    out_npz.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out_npz,
        width=np.array([TARGET_W], dtype=np.int32),
        height=np.array([TARGET_H], dtype=np.int32),
        mouth_box=np.array(mouth_box, dtype=np.int32),
        eye_box=np.array(eye_box, dtype=np.int32),
        mouth_mask=(mouth_mask * 255.0).astype(np.uint8),
        eye_mask=(eye_mask * 255.0).astype(np.uint8),
        eye_closed=eye_closed_by_emo["eye_closed_neutral"],
        **eye_closed_by_emo,
        fg_mask=fg_mask_u8,
        base_neutral=_clean_fg_bgr(neutral),
        base_feliz=_clean_fg_bgr(feliz),
        base_enojado=_clean_fg_bgr(enojado),
        base_triste=_clean_fg_bgr(triste),
        base_sassy=_clean_fg_bgr(sassy),
        **visemas,
    )
    size_mb = os.path.getsize(out_npz) / (1024 * 1024)
    print(f"Built {out_npz} ({size_mb:.2f} MB) + transparent RGBA PNGs in {mika_src_out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", type=Path, required=True, help="Directory with generated mika_*.jpg images")
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()
    build_atlas(args.src, args.repo)
