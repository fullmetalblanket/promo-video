#!/usr/bin/env python3
"""Frame-based motion energy of a render (house taste MO-5, MO-6): a WARN-only floor, never a gate.

Usage: python3 scripts/pyrun.py numpy motion_energy.py <film.mp4> [--json]

Decodes 10 fps at 480x270 grey; per step the global mean absolute difference (G) and the maximum over a 6x8 tile
grid (T). The approved films measure a G median of 4.32 and 1.68; the two rejected bake-off
cuts measured 0.85 and 0.55 (too still). A G median under FLOOR is reported as WARN.
"""
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("motion_energy.py")

import numpy as np

W, H, FPS = 480, 270, 10
FLOOR = 1.0


def measure(path):
    p = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", f"fps={FPS},scale={W}:{H},format=gray", "-f", "rawvideo", "-"],
                       capture_output=True, timeout=900)
    a = np.frombuffer(p.stdout, np.uint8)
    a = a[: (len(a) // (W * H)) * W * H].reshape(-1, H, W).astype(np.float32)
    if len(a) < 2:
        return None
    d = np.abs(np.diff(a, axis=0))
    G = d.mean(axis=(1, 2))
    th, tw = H // 6, W // 8
    T = d[:, :th * 6, :tw * 8].reshape(-1, 6, th, 8, tw).mean(axis=(2, 4)).reshape(len(d), -1).max(axis=1)
    return {"steps": int(len(G)), "G_p50": round(float(np.percentile(G, 50)), 2), "G_p95": round(float(np.percentile(G, 95)), 2),
            "T_p50": round(float(np.percentile(T, 50)), 1), "T_p95": round(float(np.percentile(T, 95)), 1),
            "floor": FLOOR, "warn": bool(np.percentile(G, 50) < FLOOR)}


if __name__ == "__main__":
    r = measure(sys.argv[1])
    print(json.dumps(r, indent=1))
