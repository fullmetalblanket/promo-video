#!/usr/bin/env python3
"""The options a choice gate shows (voice samples, music options) and the files they are made from. Standard library.

Usage:
  python3 options.py voice-text --film <film> [--direction <text> | --direction-file <file>]
      writes <film>/voice-samples/line1.txt (the script's first line, as spoken) and prompt.txt (direction, then the
      line: the Gemini form)
  python3 options.py index --film <film> --gate voice --voices Algieba,Charon [--provider google-cloud-tts]
  python3 options.py index --film <film> --gate music --seeds 1,2 [--upload <operator file>]
      writes the gate's options.json: voice -> <film>/voice-samples/options.json, music ->
      <film>/music-work/options/options.json, {"gate", "options": [{"id", "file", ...}]}; exit 1 when an option's file
      is missing or empty. Option ids are kebab-case: voice-<name>, music-seed-<n>, music-upload.
"""
import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("options.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402


def opts_path(film, gate):
    return os.path.join(film, "voice-samples", "options.json") if gate == "voice" else os.path.join(film, "music-work", "options", "options.json")


def voice_text(film, direction):
    script = safe_io.guarded(safe_io.read_text, os.path.join(film, "user_script.txt"), film, 1024 * 1024)
    first = next(p.strip() for p in script.split("\n\n") if p.strip())
    d = os.path.join(film, "voice-samples")
    safe_io.guarded(safe_io.write_bytes, os.path.join(d, "line1.txt"), first + "\n", film)
    safe_io.guarded(safe_io.write_bytes, os.path.join(d, "prompt.txt"),
                    ((direction or "").strip() + "\n\n" if direction else "") + first + "\n", film)
    return {"line": first}


def index(film, gate, voices=(), provider=None, seeds=(), upload=None):
    rows = []
    if gate == "voice":
        text = safe_io.guarded(safe_io.read_text, os.path.join(film, "voice-samples", "line1.txt"), film, 64 * 1024).strip()
        for v in voices:
            rows.append({"id": "voice-" + re.sub(r"[^a-z0-9]+", "-", v.lower()).strip("-"), "voice": v, "provider": provider,
                         "text": text, "file": os.path.join(film, "voice-samples", f"{v}.wav")})
    else:
        if upload:
            rows.append({"id": "music-upload", "kind": "upload", "file": upload})
        for s in seeds:
            rows.append({"id": f"music-seed-{s}", "kind": "generated", "seed": int(s),
                         "file": os.path.join(film, "music-work", "options", f"seed-{s}.wav")})
    bad = [r["id"] for r in rows if not (os.path.isfile(r["file"]) and os.path.getsize(r["file"]) > 0)]
    if bad:
        sys.exit("missing option files: " + ", ".join(bad))
    if not rows:
        sys.exit("no options")
    out = {"gate": gate, "options": rows}
    safe_io.guarded(safe_io.write_bytes, opts_path(film, gate), json.dumps(out, indent=1), film)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("voice-text", "index"))
    ap.add_argument("--film", required=True)
    ap.add_argument("--direction")
    ap.add_argument("--direction-file", help="the direction a revision's direction part wrote (voice-samples/direction-r<N>.txt)")
    ap.add_argument("--gate", choices=("voice", "music"))
    ap.add_argument("--voices", default="")
    ap.add_argument("--provider")
    ap.add_argument("--seeds", default="")
    ap.add_argument("--upload")
    a = ap.parse_args()
    film = os.path.abspath(a.film)
    if a.cmd == "voice-text":
        direction = a.direction
        if a.direction_file:
            direction = safe_io.guarded(safe_io.read_text, a.direction_file, film, 64 * 1024)
        print(json.dumps(voice_text(film, direction)))
    else:
        if not a.gate:
            sys.exit("--gate voice|music")
        r = index(film, a.gate, [v for v in a.voices.split(",") if v], a.provider, [s for s in a.seeds.split(",") if s],
                  os.path.abspath(a.upload) if a.upload else None)
        print(json.dumps(r, indent=1))


if __name__ == "__main__":
    main()
