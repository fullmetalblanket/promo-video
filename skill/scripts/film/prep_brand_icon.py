#!/usr/bin/env python3
"""Cut a brand graphic from its white background into an RGBA texture, keeping its own pixels (PT-6, PT-8).

Usage: python3 scripts/pyrun.py numpy-scipy-pillow prep_brand_icon.py <staged art> <out.png>
         [--dark 0.44] [--band X0:X1 --band-dark 0.24] [--min-area 6000] [--close 22] [--hole 7000] [--scale 2]
         [--defringe 1]

The feature-icon cut: ink is where 1 - min(r, g, b) > --dark; inside an optional
column band (the art's thin strokes) a lower --band-dark also counts; an opening drops specks, components under
--min-area pixels go, a closing with a disk of radius --close joins the strokes, inner holes under --hole pixels are
filled, one erosion pulls the edge in, a 0.9 px Gaussian softens it, and the result is upscaled --scale x with Lanczos.
The colour channels are the staged file's own pixels: the film shows the demo's art, never a redraw. --defringe N
(default 1; 0 turns it off, as earlier cuts had it) removes the pale fringe a white ground leaves
(PT-13): every pixel outside the art's ink, N - 1 px in from its edge, takes the colour of the nearest ink pixel, so
the soft rim and the transparent pixels around it hold the art's own edge colour instead of white. Only colour under
partial or zero alpha changes; with N over 1 a stroke thinner than about 2N px takes its neighbour's colour. Writes
<out.png>.prep.json {source_sha256, sha256, args}: run_qa.py accepts a texture that is the staged file itself or a cut
that re-running this tool on the staged file with these args reproduces byte for byte (required_assets.py).
"""
import argparse
import hashlib
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("prep_brand_icon.py")

import numpy as np
from PIL import Image
from scipy import ndimage


def disk(r):
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    return x * x + y * y <= r * r


def cut(rgb, dark=0.44, band=None, band_dark=0.24, min_area=6000, close=22, hole=7000, defringe=0):
    a = rgb.astype(np.float64) / 255.0
    ink = (1.0 - a.min(axis=2)) > dark
    if band:
        x0, x1 = band
        ink[:, x0:x1] |= (1.0 - a[:, x0:x1].min(axis=2)) > band_dark
    ink = ndimage.binary_opening(ink, structure=np.ones((3, 3)))
    lab, n = ndimage.label(ink)
    if n:
        sizes = ndimage.sum(ink, lab, range(1, n + 1))
        ink = np.isin(lab, [i + 1 for i, s in enumerate(sizes) if s > min_area])
    ink = ndimage.binary_closing(ink, structure=disk(close))
    holes = ndimage.binary_fill_holes(ink) & ~ink
    lab, n = ndimage.label(holes)
    if n:
        sizes = ndimage.sum(holes, lab, range(1, n + 1))
        ink |= np.isin(lab, [i + 1 for i, s in enumerate(sizes) if s < hole])
    ink = ndimage.binary_erosion(ink, structure=np.ones((3, 3)))
    alpha = np.clip(ndimage.gaussian_filter(ink.astype(np.float64), 0.9), 0, 1)
    core = ndimage.binary_erosion(ink, iterations=defringe - 1) if defringe > 1 else ink
    if defringe and core.any():
        iy, ix = ndimage.distance_transform_edt(~core, return_distances=False, return_indices=True)
        rgb = rgb[iy, ix]
    return np.dstack([rgb, (alpha * 255).round().astype(np.uint8)])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--dark", type=float, default=0.44)
    ap.add_argument("--band")
    ap.add_argument("--band-dark", type=float, default=0.24)
    ap.add_argument("--min-area", type=int, default=6000)
    ap.add_argument("--close", type=int, default=22)
    ap.add_argument("--hole", type=int, default=7000)
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--defringe", type=int, default=1, help="edge colour from the art's own ink, N - 1 px in (0: off)")
    a = ap.parse_args()
    band = tuple(int(x) for x in a.band.split(":")) if a.band else None
    rgb = np.asarray(Image.open(a.src).convert("RGB"))
    im = Image.fromarray(cut(rgb, a.dark, band, a.band_dark, a.min_area, a.close, a.hole, a.defringe), "RGBA")
    if a.scale != 1:
        im = im.resize((im.width * a.scale, im.height * a.scale), Image.LANCZOS)
    im.save(a.out)
    sha = lambda p: hashlib.sha256(open(p, "rb").read()).hexdigest()
    rec = {"out": a.out, "size": [im.width, im.height], "source_sha256": sha(a.src), "sha256": sha(a.out), "tool": "prep_brand_icon.py",
           "args": {"dark": a.dark, "band": a.band, "band_dark": a.band_dark, "min_area": a.min_area, "close": a.close,
                    "hole": a.hole, "scale": a.scale, "defringe": a.defringe}}
    with open(a.out + ".prep.json", "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1)
    print(json.dumps(rec))


if __name__ == "__main__":
    main()
