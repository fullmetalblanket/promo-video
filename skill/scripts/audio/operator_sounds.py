#!/usr/bin/env python3
"""The operator's sound layers into a film (MU-16): each file the job's `sound` block names, copied byte for byte.

Usage: python3 scripts/pyrun.py numpy scripts/audio/operator_sounds.py --job <job.json> --film <film>

Run by the music step's plain part. For each effect plan.json places and for the ambience, the job's file is read
through no link (in headless mode only from a folder packs.trusted_input passes), its bytes checked against the job's
pin (else its sha256 now) and decoded from a private copy, and only then copied into the film's assets/sfx/ as
op-<id>.<ext> (op-ambience for the ambience), the copy renamed into place only when its bytes hash to that sha256. Then it writes <film>/operator-sounds.json (sound_layers.view): each layer's page tag, with
an effect's start set by its file's hit onset so the hit lands on its plan.json event (MU-15), the volume the job's
level asks, and the ambience's two volume tweens (MU-6). That file is a view for the builder; film-audio and
rendered-audio check the page and the render against the job's files themselves. Prints the copies; exit 1 when a
file cannot be used.
"""
import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
import packs  # noqa: E402
import promo  # noqa: E402
import safe_io  # noqa: E402
import sound_layers  # noqa: E402


def copy_layers(job, film):
    """[{id, kind, copy, sha256}] for each layer the film plays, each copied into its assets/sfx/ as its job file's bytes."""
    layers, probs = sound_layers.film_layers(job, film)
    if probs:
        raise sound_layers.SoundError("; ".join(probs))
    out = []
    for e in layers:
        try:
            sound_layers.decode(e["file"], os.path.dirname(e["file"]), e, e["sha256"])
        except ValueError as x:
            raise sound_layers.SoundError(f"the job's {e['kind']} {e['name']!r} file: {x}"[:300]) from None
        dst = os.path.join(film, e["rel"])
        safe_io.makedirs(os.path.dirname(dst), film)
        got = safe_io.copy_hashed(e["file"], os.path.dirname(e["file"]), dst, film, e["sha256"], sound_layers._cap(e))
        if got != e["sha256"]:
            raise sound_layers.SoundError(f"the job's {e['kind']} {e['name']!r} file changed while it was copied")
        out.append({"id": e["id"], "kind": e["kind"], "copy": e["rel"], "sha256": got})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--job", required=True)
    ap.add_argument("--film", required=True)
    a = ap.parse_args()
    job = promo.load_job(a.job)
    packs.select_job(job)
    film = os.path.abspath(a.film)
    try:
        copies = copy_layers(job, film)
        view = sound_layers.write_view(job, film) if copies else None
    except (ValueError, OSError, safe_io.UnsafePath) as e:
        sys.exit(f"refusing: {e}"[:1500])
    print(json.dumps({"copies": copies, "view": os.path.join(film, sound_layers.VIEW) if view else None}, indent=1))


if __name__ == "__main__":
    main()
