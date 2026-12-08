#!/usr/bin/env python3
"""A warning beside the motion trace (house taste MO-6): shake and fast in-plane spin measured in the render's own frames.

Usage: python3 scripts/pyrun.py numpy motion_frames.py <film.mp4> [--json]

Decodes 30 fps at 256x128 grey, cuts it into 32x32 tiles and finds each textured tile's shift between frames by phase
correlation (optical flow per tile).
  shake  a tile whose motion keeps reversing: per frame, -(d_t . d_t-1) when both shifts exceed 1 px (a glide, a pan
         and a 15 fps clip stepping in a 30 fps film never reverse, so they score 0); the mean over 1 s without its 3
         largest frames, worst tile
  spin   the in-plane rotation the tile shifts imply about the centre of each 3x3 block of tiles (the least-squares
         angle per frame), as rad/s; the median over 2 s, worst block
Cuts, flashes and single-frame pops last one or two frames, which the trimmed mean and the 2 s median never count.
Calibration (256x128): approved renders measure shake 0.67 (one film), 2.52 (its vertical), 7.7
(another, with the 0.008 beat kick and live AR clips) and 3.19 (its vertical), spin 0.22-0.39 rad/s; synthetic clips
measure a 14 px shake at 40 rad/s 27.0, a 2 rad/s spin 1.80, a 0.6 rad/s spin 0.66, a 1.5 px kick at 71 rad/s 1.63, a
pan and a slow drift 0. The limits sit between: shake SHAKE_LIMIT, spin SPIN_LIMIT.
What it does not catch (synthetic frames, tests/test_review_round4.py): a shake under about 20 rad/s or a few
pixels (6 px at 40 rad/s scores 4.4; 10 px at 40 rad/s 13.9 and 6 px at 60 rad/s 24.1 fail), because a slower one
rarely reverses between frames; a detrended-position measure was tried and dropped, since the approved films score
3.5-4.7 px on it, the same as those small synthetic shakes. Yaw spins (a prop turning about its vertical axis) do not
show as in-plane rotation. The motion trace (trace.mjs, motion_trace.py) measures all of these from the film's own transforms
and is the gate; run_qa.py reports this as a warning. Exit 1 on a failure (for running it alone).
"""
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("motion_frames.py")

import numpy as np

W, H, FPS, TS = 256, 128, 30, 32
SHAKE_LIMIT = 12.0  # px^2, 1 s trimmed mean of the reversal score, worst tile
SPIN_LIMIT = 0.6    # rad/s, 2 s median of in-plane rotation, worst block



def frames(path):
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", path, "-vf", f"fps={FPS},scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                         stdout=subprocess.PIPE)
    n = W * H
    try:
        while True:
            b = p.stdout.read(n)
            if len(b) < n:
                break
            yield np.frombuffer(b, np.uint8).reshape(H, W).astype(np.float32)
    finally:
        p.stdout.close()
        p.wait()


def tiles(f):
    return f.reshape(H // TS, TS, W // TS, TS).swapaxes(1, 2).reshape(-1, TS, TS)


WIN = np.outer(np.hanning(TS), np.hanning(TS)).astype(np.float32)


def shifts(a, b):
    """Per-tile (dy, dx) of b relative to a, and a mask of tiles with enough texture to trust."""
    ta, tb = tiles(a), tiles(b)
    ok = (ta.std(axis=(1, 2)) > 4) & (tb.std(axis=(1, 2)) > 4)
    fa = np.fft.fft2((ta - ta.mean(axis=(1, 2), keepdims=True)) * WIN)
    fb = np.fft.fft2((tb - tb.mean(axis=(1, 2), keepdims=True)) * WIN)
    r = fb * np.conj(fa)
    r /= np.abs(r) + 1e-6
    c = np.real(np.fft.ifft2(r))
    idx = c.reshape(len(c), -1).argmax(axis=1)
    dy, dx = np.unravel_index(idx, (TS, TS))
    dy = np.where(dy > TS // 2, dy - TS, dy).astype(np.float32)
    dx = np.where(dx > TS // 2, dx - TS, dx).astype(np.float32)
    return np.stack([dy, dx], axis=1), ok


GY, GX = H // TS, W // TS
CY, CX = np.meshgrid(np.arange(GY) * TS + TS / 2, np.arange(GX) * TS + TS / 2, indexing="ij")
CENTRES = np.stack([CY.ravel(), CX.ravel()], axis=1).astype(np.float32)


def block_rotation(d, ok):
    """Least-squares in-plane angle (rad per frame) about the centre of each 3x3 block of tiles."""
    out = []
    for by in range(GY - 2):
        for bx in range(GX - 2):
            ids = [(by + i) * GX + bx + j for i in range(3) for j in range(3)]
            ids = [k for k in ids if ok[k]]
            if len(ids) < 5:
                out.append(0.0)
                continue
            p = CENTRES[ids] - CENTRES[ids].mean(axis=0)
            v = d[ids] - d[ids].mean(axis=0)
            # rotation by w: (dy, dx) = w * (px, -py) for p = (py, px)
            num = (v[:, 0] * p[:, 1] - v[:, 1] * p[:, 0]).sum()
            den = (p[:, 0] ** 2 + p[:, 1] ** 2).sum()
            out.append(float(num / den) if den else 0.0)
    return out


def rolling_median(rows, n):
    a = np.asarray(rows)
    if len(a) < n:
        return np.zeros((1,) + a.shape[1:])
    return np.array([np.median(a[i:i + n], axis=0) for i in range(0, len(a) - n + 1, max(1, n // 6))])


def trimmed_mean(rows, n, drop=3):
    """Per window of n frames, the mean after dropping the `drop` largest values: a shake reverses on many frames, a cut
    or a pop on one or two, which are dropped."""
    a = np.asarray(rows)
    if len(a) < n:
        return np.zeros((1,) + a.shape[1:])
    return np.array([np.sort(a[i:i + n], axis=0)[:n - drop].mean(axis=0) for i in range(0, len(a) - n + 1, max(1, n // 6))])


def measure(path):
    return measure_frames(frames(path))


def measure_frames(seq):
    """The same measurement over any sequence of 128x256 float32 grey frames at 30 fps (the tests feed synthetic ones)."""
    prev = prev_d = None
    rev, rot = [], []
    for f in seq:
        if prev is not None:
            d, ok = shifts(prev, f)
            mag = np.hypot(d[:, 0], d[:, 1])
            if prev_d is not None:
                dot = -(d * prev_d).sum(axis=1)
                rev.append(np.where(ok & (mag > 1) & (np.hypot(prev_d[:, 0], prev_d[:, 1]) > 1), np.maximum(dot, 0), 0))
            rot.append(block_rotation(d, ok))
            prev_d = d
        prev = f
    if len(rev) < FPS:
        return {"steps": len(rev), "fail": False, "note": "too short to measure"}
    shake = float(np.max(trimmed_mean(rev, FPS)))
    spin = float(np.max(np.abs(rolling_median(rot, 2 * FPS)))) * FPS
    return {"steps": len(rev), "shake": round(shake, 2), "spin_rad_s": round(spin, 3),
            "limits": {"shake": SHAKE_LIMIT, "spin_rad_s": SPIN_LIMIT}, "fail": shake > SHAKE_LIMIT or spin > SPIN_LIMIT}


if __name__ == "__main__":
    r = measure(sys.argv[1])
    print(json.dumps(r, indent=None if "--json" in sys.argv else 1))
    sys.exit(1 if r["fail"] else 0)
