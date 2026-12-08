#!/usr/bin/env python3
"""Builds the speech input's script portion out of the script (SW-11). Standard library only.

Usage: python3 spoken_copy.py write --film <film> --input <film>/voice-work/<file>  (file: prompt.txt, else script-spoken.txt)
                                    [--direction-first] [--brand <pack>]

Every word in user_script.txt is spelled as written; spoken forms appear only in the speech input, which is how the
voice says them correctly. This plain step writes that input's script part, one paragraph per script paragraph, each of the
brand pack's written joins in its spoken form (packs.spoken). A paragraph the step agent already wrote that differs
from the script only in letter case keeps the agent's letters (a word sent lowercase so the voice says it as a word).
With --direction-first (Gemini) the paragraphs above the script part, the voice direction the agent wrote, are kept
above it: everything before the first paragraph that is one of the script's, else everything but the last as many
paragraphs as the script has, else (a file shorter than the script, none of it the script) its first paragraph.
In film mode text_check.py fails (spoken-copy) a speech input whose script portion strays from the script in anything
beyond those joins or letter case. There is no SSML and no lexicon; this file does the aliasing.
"""
import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402

SCRIPT_CAP = 1024 * 1024


def compose(script_paras, old_paras, joins, direction_first):
    """(direction paragraphs, script part paragraphs) for the TTS input."""
    direction = []
    if direction_first and old_paras:
        first = next((i for i, p in enumerate(old_paras) if any(packs.same_spoken(p, s, joins) for s in script_paras)), None)
        direction = old_paras[:first] if first is not None else (old_paras[:len(old_paras) - len(script_paras)]
                                                                 if len(old_paras) > len(script_paras) else old_paras[:1])
    tail = old_paras[len(direction):]
    part = []
    for i, p in enumerate(script_paras):
        mine = tail[i] if i < len(tail) else None
        part.append(packs.spoken(mine, joins) if mine is not None and packs.same_spoken(mine, p, joins) else packs.spoken(p, joins))
    return direction, part


def write(film, path, direction_first):
    film = os.path.abspath(film)
    path = os.path.abspath(path)
    if os.path.dirname(path) != os.path.join(film, "voice-work"):
        sys.exit("--input must be a file in the film's voice-work folder")
    safe_io.makedirs(os.path.dirname(path), film)
    script = packs.paragraphs(safe_io.read_text(os.path.join(film, "user_script.txt"), film, SCRIPT_CAP))
    if not script:
        sys.exit("user_script.txt has no paragraph to voice")
    old = packs.paragraphs(safe_io.read_text(path, film, SCRIPT_CAP)) if safe_io.exists(path, film) else []
    joins = packs.written_joins()
    direction, part = compose(script, old, joins, direction_first)
    safe_io.write_bytes(path, "\n\n".join(direction + part) + "\n", film)
    return {"input": os.path.relpath(path, film), "direction_paragraphs": len(direction), "script_paragraphs": len(part)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["write"])
    ap.add_argument("--film", required=True)
    ap.add_argument("--input", required=True)
    ap.add_argument("--direction-first", action="store_true")
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    try:
        print(json.dumps(write(a.film, a.input, a.direction_first)))
    except (OSError, ValueError, safe_io.UnsafePath, packs.PackError) as e:
        sys.exit(f"spoken_copy: {e}")


if __name__ == "__main__":
    main()
