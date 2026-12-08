#!/usr/bin/env python3
"""Does a transparent brand texture carry a pale fringe (house taste PT-13)? numpy; Pillow only to read a file.

Usage: python3 scripts/pyrun.py numpy-pillow icon_fringe.py <texture.png> [--json]

A mark cut from a white ground keeps white in the colour of its soft rim and of the transparent pixels around it, and
shows it as white specks and a pale edge on a dark stage. measure() looks for it two ways:

- `light_fraction`: the rim (alpha between RIM_LO and SOLID) against the art's own solid pixels within NEAR px of it. A
  rim pixel is light when its luminance is over the 90th percentile of that solid edge by more than MARGIN (0-255);
  the fraction is weighted by alpha. Over LIMIT is a fringe.
- `halo`: what a renderer's filtering adds. The texture is averaged over BLOCK x BLOCK pixels the way a renderer
  filters straight alpha (colour and alpha apart), set on black, and compared with the same average done on
  premultiplied colour, which no ground colour can leak into. The 95th percentile of the extra luminance over the edge
  blocks, 0-255; over HALO_LIMIT is a fringe.

A mark whose own edge is light (a white outline) has nothing lighter than itself and passes both. An opaque image has
no rim and is not checked. run_qa.py reports a fringe under "warnings"; both limits are provisional until they are
calibrated on the next approved film, and the 2x look in references/qa.md is the check.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("icon_fringe.py")

import numpy as np

SOLID, RIM_LO, NEAR, MARGIN, LIMIT = 0.98, 0.02, 3, 40.0, 0.10
BLOCK, HALO_LIMIT = 4, 10.0
LUMA = np.array([0.2126, 0.7152, 0.0722])


def near(mask, r):
    """`mask` grown by r pixels in every direction (a square)."""
    h, w = mask.shape
    pad = np.zeros((h + 2 * r, w + 2 * r), bool)
    pad[r:r + h, r:r + w] = mask
    out = np.zeros_like(mask)
    for dy in range(2 * r + 1):
        for dx in range(2 * r + 1):
            out |= pad[dy:dy + h, dx:dx + w]
    return out


def halo(rgb, a):
    """The 95th percentile, over the edge blocks, of the luminance straight-alpha filtering adds on black."""
    h, w = (a.shape[0] // BLOCK) * BLOCK, (a.shape[1] // BLOCK) * BLOCK
    if not h or not w:
        return 0.0

    def mean(x):
        return x[:h, :w].reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK, -1).mean(axis=(1, 3))
    lum = rgb.astype(np.float64) @ LUMA
    am = mean(a)[:, :, 0]
    extra = mean(lum)[:, :, 0] * am - mean(lum * a)[:, :, 0]
    edge = (am > RIM_LO) & (am < SOLID)
    return float(np.percentile(extra[edge], 95)) if edge.any() else 0.0


def measure(rgba):
    """{"checked", "rim_px", "edge_luma_p90", "light_fraction", "halo", "fringe"} for an HxWx4 uint8 array."""
    rgba = np.asarray(rgba)
    if rgba.ndim != 3 or rgba.shape[2] < 4:
        return {"checked": False, "why": "no alpha channel", "fringe": False}
    a = rgba[:, :, 3].astype(np.float64) / 255.0
    lum = rgba[:, :, :3].astype(np.float64) @ LUMA
    solid = a >= SOLID
    rim = (a > RIM_LO) & ~solid
    edge = solid & near(rim, NEAR)
    if rim.sum() < 16 or edge.sum() < 16:
        return {"checked": False, "why": "no partly transparent rim beside solid art", "fringe": False}
    ref = float(np.percentile(lum[edge], 90))
    frac = float((a[rim] * (lum[rim] > ref + MARGIN)).sum() / a[rim].sum())
    bleed = halo(rgba[:, :, :3], a)
    return {"checked": True, "rim_px": int(rim.sum()), "edge_luma_p90": round(ref, 1), "light_fraction": round(frac, 3),
            "limit": LIMIT, "halo": round(bleed, 1), "halo_limit": HALO_LIMIT, "fringe": frac > LIMIT or bleed > HALO_LIMIT}


BOX_RING_FRAC, BOX_RING_STD, BOX_DARK, BOX_LIGHT, BOX_CLEAR = 0.02, 8.0, 24.0, 231.0, 0.01


def baked_box(rgba):
    """PT-20: {"box", "ring_luma", "ring_std", "clear_fraction"} for an HxWx4 uint8 array. A box: under BOX_CLEAR of the
    pixels see-through, and the outer ring (BOX_RING_FRAC of the shorter side, 2 px at least) one flat black or white
    while the art inside it is not: a mark that should sit on transparency carries the ground it was cut from."""
    rgba = np.asarray(rgba)
    a = rgba[:, :, 3] if rgba.ndim == 3 and rgba.shape[2] >= 4 else np.full(rgba.shape[:2], 255)
    clear = float((a < 250).mean())
    lum = rgba[:, :, :3].astype(np.float64) @ LUMA
    h, w = lum.shape
    r = max(2, int(round(BOX_RING_FRAC * min(h, w))))
    if h <= 4 * r or w <= 4 * r:
        return {"box": False, "why": "too small to have a ring", "clear_fraction": round(clear, 4)}
    ring = np.concatenate([lum[:r].ravel(), lum[-r:].ravel(), lum[r:-r, :r].ravel(), lum[r:-r, -r:].ravel()])
    inner = lum[2 * r:-2 * r, 2 * r:-2 * r]
    mean, std = float(ring.mean()), float(ring.std())
    flat = std <= BOX_RING_STD and (mean <= BOX_DARK or mean >= BOX_LIGHT)
    art = float(inner.std()) > 12.0 or abs(float(inner.mean()) - mean) > 40.0
    return {"box": bool(clear < BOX_CLEAR and flat and art), "ring_luma": round(mean, 1), "ring_std": round(std, 1),
            "clear_fraction": round(clear, 4)}


def baked_box_file(path):
    from PIL import Image
    with Image.open(path) as im:
        return baked_box(np.asarray(im.convert("RGBA")))


def measure_file(path):
    from PIL import Image
    with Image.open(path) as im:
        if "A" not in im.getbands() and "transparency" not in im.info:
            return {"checked": False, "why": "no alpha channel", "fringe": False}
        return measure(np.asarray(im.convert("RGBA")))


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if x != "--json"]
    if len(args) != 1:
        sys.exit(__doc__)
    r = measure_file(args[0])
    print(json.dumps(r) if "--json" in sys.argv else r)
    sys.exit(1 if r["fringe"] else 0)
