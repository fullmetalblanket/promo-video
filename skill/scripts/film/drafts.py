#!/usr/bin/env python3
"""Per-scene draft stills before any full render (gate f): one HyperFrames snapshot per scene, no render spend.

Usage: python3 drafts.py --film <film> --round <n> [--scenes 2,5]

Scenes are the shots between timing.json cuts, numbered from 1. Each still is taken at 70% through its scene (after
the entrance, before the exit). Writes <film>/drafts/r<n>/scene-NN.png and <film>/drafts/drafts.json
{"round", "cuts", "scenes": [{"id": "scene-N", "scene", "t", "start", "end", "file"}]}; with --scenes only those stills are
re-taken and the rest of drafts.json is kept. Uses HYPERFRAMES_BIN, else npx hyperframes@latest (a headless host must set HYPERFRAMES_BIN). Exit 1 on a
missing still.
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("drafts.py")
import safe_io  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--round", type=int, default=0)
    ap.add_argument("--scenes")
    a = ap.parse_args()
    F = os.path.abspath(a.film)
    cuts = safe_io.read_json(os.path.join(F, "timing.json"), F)["cuts"]
    try:
        want = [int(x) for x in a.scenes.split(",")] if a.scenes else list(range(1, len(cuts)))
    except ValueError:
        sys.exit(f"--scenes takes scene numbers such as 2,5 (got {a.scenes!r})")
    bad = [n for n in want if not 1 <= n <= len(cuts) - 1]
    if bad:
        sys.exit(f"--scenes {','.join(str(n) for n in bad)}: this film has scenes 1 to {len(cuts) - 1}")
    rows = [{"id": f"scene-{n}", "scene": n, "start": cuts[n - 1], "end": cuts[n],
             "t": round(cuts[n - 1] + 0.7 * (cuts[n] - cuts[n - 1]), 3)} for n in want]
    out = os.path.join(F, "drafts", f"r{a.round}")
    safe_io.walk_files(F, F)  # the engine reads the whole project: no link anywhere in it
    with safe_io.private_dir("pv-drafts-") as tmp:
        import engine
        hf = engine.hf_argv()
        r = subprocess.run([*hf, "snapshot", F, "--at", ",".join(f"{x['t']:g}" for x in rows), "--no-end", "-o", tmp, "--json"],
                           capture_output=True, text=True, timeout=1800, env={**os.environ, "CI": "1"})
        if r.returncode != 0:
            sys.exit("snapshot failed: " + (r.stderr or r.stdout)[-400:])
        num = lambda f: [float(x) for x in re.findall(r"\d+(?:\.\d+)?", f)] or [0.0]
        shots = sorted((os.path.join(tmp, f) for f in os.listdir(tmp) if f.endswith(".png")), key=lambda p: num(os.path.basename(p)))
        if len(shots) != len(rows):
            sys.exit(f"expected {len(rows)} stills, got {len(shots)}")
        for x, f in zip(rows, shots):
            x["file"] = os.path.join(out, f"scene-{x['scene']:02d}.png")
            safe_io.copy_into(f, tmp, x["file"], F)
    dj = os.path.join(F, "drafts", "drafts.json")
    keep = []
    if a.scenes and safe_io.exists(dj, F):
        keep = [s for s in safe_io.read_json(dj, F).get("scenes", []) if s["scene"] not in want]
    scenes = sorted(keep + rows, key=lambda s: s["scene"])
    safe_io.write_json(dj, {"round": a.round, "cuts": cuts, "scenes": scenes}, F, indent=1)
    print(json.dumps({"drafts": dj, "stills": len(rows)}))


if __name__ == "__main__":
    main()
