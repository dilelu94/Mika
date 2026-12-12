#!/usr/bin/env python3
"""Generate atmospheric 16:9 occasion backgrounds in `assets/camera/backgrounds/`."""

from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

W, H = 1280, 720


def _vgrad(top_rgb: tuple[int, int, int], mid_rgb: tuple[int, int, int], bot_rgb: tuple[int, int, int]) -> Image.Image:
    y = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
    t = np.array(top_rgb, dtype=np.float32)
    m = np.array(mid_rgb, dtype=np.float32)
    b = np.array(bot_rgb, dtype=np.float32)
    upper = t * (1.0 - y * 2.0) + m * (y * 2.0)
    lower = m * (1.0 - (y - 0.5) * 2.0) + b * ((y - 0.5) * 2.0)
    arr = np.where(y < 0.5, upper, lower)
    img = np.broadcast_to(arr, (H, W, 3)).clip(0, 255).astype(np.uint8)
    return Image.fromarray(img, mode="RGB")


def _add_bokeh(img: Image.Image, palette: list[tuple[int, int, int, int]], count: int, seed: int) -> Image.Image:
    rng = random.Random(seed)
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    for _ in range(count):
        r = rng.randint(14, 72)
        cx = rng.randint(-r, W + r)
        cy = rng.randint(-r, H + r)
        col = rng.choice(palette)
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=14))
    return Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")


def make_sunset_rooftop(out: Path) -> None:
    img = _vgrad((54, 34, 96), (224, 108, 128), (252, 186, 118))
    img = _add_bokeh(
        img,
        [(255, 220, 160, 75), (255, 145, 165, 65), (190, 120, 220, 55)],
        count=32,
        seed=11,
    )
    # Soft distant skyline silhouette
    draw = ImageDraw.Draw(img)
    rng = random.Random(12)
    x = 0
    while x < W:
        bw = rng.randint(36, 95)
        bh = rng.randint(60, 175)
        draw.rectangle((x, H - bh, x + bw - 4, H), fill=(36, 22, 54))
        x += bw
    img = img.filter(ImageFilter.GaussianBlur(radius=2.5))
    img.save(out, quality=92)


def make_rainy_window(out: Path) -> None:
    img = _vgrad((14, 24, 44), (24, 42, 68), (18, 28, 48))
    img = _add_bokeh(
        img,
        [(90, 190, 255, 70), (255, 195, 110, 65), (140, 130, 255, 55), (255, 115, 155, 50)],
        count=42,
        seed=21,
    )
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    rng = random.Random(22)
    for _ in range(120):
        x = rng.randint(0, W)
        y = rng.randint(0, H)
        length = rng.randint(25, 110)
        draw.line((x, y, x - 6, y + length), fill=(195, 225, 255, 85), width=rng.choice([1, 2]))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=1.2))
    Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB").save(out, quality=92)


def make_cyberpunk_neon(out: Path) -> None:
    img = _vgrad((16, 10, 38), (32, 14, 68), (12, 22, 54))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Perspective neon grid lines on lower half
    horizon = int(H * 0.56)
    for i in range(-10, 11):
        draw.line((W // 2 + i * 35, horizon, W // 2 + i * 165, H), fill=(0, 235, 255, 70), width=2)
    for j in range(1, 9):
        y = horizon + int((H - horizon) * (j / 8.0) ** 1.5)
        draw.line((0, y, W, y), fill=(255, 45, 185, 65), width=2)
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=2.0))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    img = _add_bokeh(
        img,
        [(255, 40, 190, 90), (0, 240, 255, 85), (150, 70, 255, 80)],
        count=36,
        seed=31,
    )
    img.save(out, quality=92)


def make_drama_stage(out: Path) -> None:
    img = _vgrad((24, 12, 42), (62, 24, 68), (22, 12, 32))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Two dramatic golden spotlights from top corners
    draw.polygon([(0, 0), (340, 0), (900, H), (360, H)], fill=(255, 215, 140, 48))
    draw.polygon([(W, 0), (W - 340, 0), (W - 900, H), (W - 360, H)], fill=(255, 160, 210, 44))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=26))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    # Floating sakura petals
    petals = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(petals)
    rng = random.Random(41)
    for _ in range(55):
        cx, cy = rng.randint(0, W), rng.randint(0, H)
        rx, ry = rng.randint(6, 14), rng.randint(3, 7)
        pd.ellipse((cx - rx, cy - ry, cx + rx, cy + ry), fill=(255, 195, 220, 170))
    petals = petals.filter(ImageFilter.GaussianBlur(radius=1.5))
    Image.alpha_composite(img.convert("RGBA"), petals).convert("RGB").save(out, quality=92)


def make_cozy_sleepy(out: Path) -> None:
    img = _vgrad((10, 12, 30), (18, 22, 52), (24, 18, 42))
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    # Soft glowing moon + stars
    draw.ellipse((980, 70, 1110, 200), fill=(245, 240, 210, 180))
    overlay = overlay.filter(ImageFilter.GaussianBlur(radius=8))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    sd = ImageDraw.Draw(img)
    rng = random.Random(51)
    for _ in range(130):
        x, y = rng.randint(0, W - 1), rng.randint(0, int(H * 0.75))
        r = rng.choice([1, 1, 2])
        b = rng.randint(170, 255)
        sd.ellipse((x - r, y - r, x + r, y + r), fill=(b, b, min(255, b + 15)))
    img = _add_bokeh(img, [(130, 140, 255, 45), (255, 210, 150, 35)], count=18, seed=52)
    img.save(out, quality=92)


def main() -> None:
    bg_dir = Path(__file__).resolve().parent.parent / "assets" / "camera" / "backgrounds"
    bg_dir.mkdir(parents=True, exist_ok=True)
    make_sunset_rooftop(bg_dir / "sunset_rooftop.jpg")
    make_rainy_window(bg_dir / "rainy_window.jpg")
    make_cyberpunk_neon(bg_dir / "cyberpunk_neon.jpg")
    make_drama_stage(bg_dir / "drama_stage.jpg")
    make_cozy_sleepy(bg_dir / "cozy_sleepy.jpg")
    print("Generated 5 occasion backgrounds in", bg_dir)


if __name__ == "__main__":
    main()
