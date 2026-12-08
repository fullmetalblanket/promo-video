#!/usr/bin/env python3
"""Is a named brand asset visible for the whole of its window (house taste PT-8, PT-6)?

Usage: python3 scripts/pyrun.py numpy-opencv asset_onscreen.py <asset.png> <film.mp4> <t0> <t1> [step] [--json]

Multi-scale masked template match of the asset (its alpha as the mask, grey) against frames every `step` seconds in
[t0, t1]: every frame at widths W_MIN-W_MAX px in COARSE px steps (at 1920 wide), then the KEEP best frames again at
every FINE px within one coarse step of their best width, so an asset staged between two coarse widths scores what it
would on one (a 1% size change used to move a score from 0.72 to 0.50). Score = 1 - masked RMSE / the template's own
contrast: 1 is identical.
A page capture taller than one phone screen (an opaque image over SCREEN_ASPECT tall for its width, a 1170x3690 page
for example) is matched by its first screen alone (first_screen_rows): the phone shows the top of the page, so the
whole page can never be found in the frame.
Calibration (on the coarse widths alone; the finer pass can only raise a score): one approved film
0.691 and another (its own icon) 0.590; the rejected bake-off cuts 0.28 and 0.40; a wrong asset
against the first film 0.050. The gate is GATE.
"""
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("asset_onscreen.py")

GATE = 0.55
W_MIN, W_MAX, COARSE, FINE, KEEP = 90, 520, 15, 1, 3
NONE = -9.0
SCREEN_ASPECT = 2532 / 1170  # the stage kit's phone screen (makePhoneScreen), height over width
PAGE_OVER = 1.05             # an image this much taller than one screen is a page, not a screen


def first_screen_rows(height, width, opaque=True):
    """How many rows from the top of a `width` x `height` template to match: all of them, or one phone screen's worth
    for an opaque capture of a page longer than the screen. A cut-out (not opaque: an icon, a mark) is never cropped."""
    screen = int(round(width * SCREEN_ASPECT))
    return screen if opaque and width > 0 and height > screen * PAGE_OVER else height


def search(times, score, lo=W_MIN, hi=W_MAX, coarse=COARSE, fine=FINE, keep=KEEP):
    """The best (score, t, width) of score(t, width) -> float, or None where there is nothing to match: every time at
    the coarse widths, then the `keep` best times at every `fine` px within one coarse step of their best width."""
    first = []
    for t in times:
        found = [(v, w) for w in range(lo, hi, coarse) for v in (score(t, w),) if v is not None]
        if found:
            v, w = max(found)
            first.append((v, t, w))
    best = max(first, default=(NONE, 0.0, 0))
    for _, t, w0 in sorted(first, reverse=True)[:keep]:
        for w in range(max(lo, w0 - coarse + 1), min(hi, w0 + coarse)):
            if (w - w0) % fine or w == w0:
                continue
            v = score(t, w)
            if v is not None and v > best[0]:
                best = (v, t, w)
    return best


def grey(png):
    """A frame's PNG bytes as grey, decoded in colour and converted the way the template is. A direct grey decode
    applies the PNG's colour chunks (cICP, cHRM, gAMA) differently: saturated red came out at 132 against 73."""
    import cv2
    import numpy as np
    bgr = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    return None if bgr is None else cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)


def best_score(asset, film, t0, t1, step=0.25):
    import cv2
    import numpy as np
    ref = cv2.imread(asset, cv2.IMREAD_UNCHANGED)
    if ref is None:
        raise ValueError(f"cannot read {asset}")
    if ref.ndim == 2:
        ref = cv2.cvtColor(ref, cv2.COLOR_GRAY2BGR)
    if ref.shape[2] < 4:
        # an opaque staged file: the whole image is the match template
        ref = np.dstack([ref[:, :, :3], np.full(ref.shape[:2], 255, np.uint8)])
    ys, xs = np.where(ref[:, :, 3] > 128)
    ref = ref[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    ref = ref[:first_screen_rows(ref.shape[0], ref.shape[1], bool((ref[:, :, 3] > 128).all()))]
    g = cv2.cvtColor(ref[:, :, :3], cv2.COLOR_BGR2GRAY)
    m = (ref[:, :, 3] > 128).astype(np.uint8) * 255
    held = {}

    def frame(t):
        if t not in held:
            held.clear()  # one frame in memory at a time
            p = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", film, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                               capture_output=True, timeout=120)
            held[t] = grey(p.stdout) if p.stdout else None
        return held[t]

    def score(t, w):
        fr = frame(t)
        h = int(w * g.shape[0] / g.shape[1])
        if fr is None or h < 4 or h >= fr.shape[0] or w >= fr.shape[1]:
            return None
        gg = cv2.resize(g, (w, h), interpolation=cv2.INTER_AREA)
        mm = cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)
        mf = (mm > 0).astype(np.float32)
        n = float(mf.sum())
        if n < 16:
            return None
        mu = (gg * mf).sum() / n
        sd = float(np.sqrt((((gg - mu) ** 2) * mf).sum() / n)) + 1e-6
        r = np.nan_to_num(cv2.matchTemplate(fr, gg, cv2.TM_SQDIFF, mask=mm).astype(np.float64), nan=1e18, posinf=1e18)
        rm = np.sqrt(np.maximum(r, 0) / n) / sd
        return float(1.0 - np.nanmin(rm)) if np.isfinite(rm).any() else NONE

    times, t = [], t0
    while t <= t1 + 1e-6:
        times.append(t)
        t = round(t + step, 6)
    best = search(times, score)
    return {"score": round(best[0], 3), "t": round(best[1], 2), "width_px": best[2], "gate": GATE, "pass": best[0] >= GATE}


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if x != "--json"]
    r = best_score(args[0], args[1], float(args[2]), float(args[3]), float(args[4]) if len(args) > 4 else 0.25)
    print(json.dumps(r) if "--json" in sys.argv else f"best_score={r['score']:.3f} at t={r['t']:.2f}s width={r['width_px']}px")
    sys.exit(0 if r["pass"] else 1)
