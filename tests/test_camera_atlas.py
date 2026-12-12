"""Offline tests for Mika and Indio GarabatoAtlas camera assets & dynamic backgrounds."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from mika.golive.camera_face import CameraAtlas, Compositor, GarabatoAtlas

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_mika_atlas_loads_with_dynamic_background_and_lipsync() -> None:
    mika_npz = REPO_ROOT / "data" / "camera" / "mika.npz"
    assert mika_npz.is_file(), "mika.npz should exist"

    atlas = CameraAtlas(str(mika_npz))
    assert isinstance(atlas, GarabatoAtlas)
    assert atlas.supports_dynamic_background is True
    assert set(atlas.emotions()) >= {"neutral", "feliz", "enojado", "triste", "sassy"}

    # Dynamic background swap to solid blue (#0000ff -> BGR [255, 0, 0])
    assert atlas.set_background("#0000ff") is True
    blue_corner = atlas.base_for("neutral")[5, 5].copy()
    assert int(blue_corner[0]) > 240 and int(blue_corner[2]) < 15

    # Swap to solid red (#ff0000 -> BGR [0, 0, 255]) — corner changes, center face stays pale skin
    assert atlas.set_background("#ff0000") is True
    red_corner = atlas.base_for("neutral")[5, 5].copy()
    assert int(red_corner[2]) > 240 and int(red_corner[0]) < 15

    # Center of Mika's face stays opaque foreground (not red background)
    face_px = atlas.base_for("neutral")[atlas.H // 2, atlas.W // 2]
    assert int(face_px[0]) > 120 and int(face_px[1]) > 120 and int(face_px[2]) > 120

    # Lip-sync indices on 1 second of synthetic speech-like signal
    t = np.linspace(0.0, 1.0, 16000, dtype=np.float32)
    wav = (0.25 * np.sin(2 * np.pi * 220 * t) + 0.15 * np.sin(2 * np.pi * 880 * t)).astype(np.float32)
    ks = atlas.indices(wav, fps=25)
    assert len(ks) == 25
    assert int(ks.max()) > 0

    # Compositor renders valid flat BGR buffer (ready for FFmpeg FIFO) with blink + emotion
    atlas.warm()
    assert set(atlas.eye_closed_by_emotion.keys()) >= {"neutral", "feliz", "enojado", "triste", "sassy"}
    comp = Compositor(atlas)
    assert comp.xfade is False
    frame = comp.set(int(ks[5]), "sassy", blink=True)
    assert len(bytes(frame)) == atlas.H * atlas.W * 3

    # Blinking in 'enojado' preserves 'enojado' upper eyebrow region (distinct from neutral blink)
    ex1, ey1, ex2, ey2 = atlas.eyes_box
    eyebrow_slice = slice(0, max(2, (ey2 - ey1) // 5))
    assert not np.array_equal(
        atlas.eyes_for("enojado")[eyebrow_slice],
        atlas.eyes_for("neutral")[eyebrow_slice],
    )


def test_indio_atlas_loads_for_masculine_mode() -> None:
    indio_npz = REPO_ROOT / "data" / "camera" / "indio_garabato.npz"
    assert indio_npz.is_file(), "indio_garabato.npz should exist"

    atlas = CameraAtlas(str(indio_npz))
    assert isinstance(atlas, GarabatoAtlas)
    assert "neutral" in atlas.emotions()
    assert atlas.supports_dynamic_background is False
