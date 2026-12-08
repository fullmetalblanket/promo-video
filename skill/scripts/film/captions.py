#!/usr/bin/env python3
"""compositions/captions.html from caption_groups.json and the film's look.json (TC-1, TC-2), with each of the brand
pack's written_joins (two spoken words written as one, SW-11) shown as its one written word.

Usage: python3 captions.py --film <film dir> [--cut horizontal|vertical] [--brand <pack>]

Rebuild after every re-voice (TC-1): the captions always come from the narration's own word timings.
Caption metrics come from look.json (horizontal: 54 px, band starting at y 900 in a 1080 px frame;
vertical: 66 px, band starting at y 1320 in a 1920 px frame); the face, weight, transform and tracking follow the
client look the builder set in look.json (CL-2).
"""
import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from new_film import font_face  # noqa: E402
sys.path.insert(0, os.path.dirname(HERE))
import packs  # noqa: E402
import safe_io  # noqa: E402


LINE_HEIGHT = 1.1  # .caption-line in templates/captions.template.html
PILL_PAD_BOTTOM = 18  # .caption-pill


def line_top(look):
    """The y where a one-line caption's line box starts: the line and the pill's bottom padding, centred in the
    caption band, as templates/captions.template.html lays it out. The glyphs start a few pixels below it."""
    return look["caption_band_top"] + (look["caption_band_height"] - look["caption_px"] * LINE_HEIGHT - PILL_PAD_BOTTOM) / 2


def logo_floor(look, cap_top):
    """The last row (exclusive) run_qa.py looks for the end logo in (EL-3): above the caption text top, and above the
    row where this film's caption line starts, whichever is higher on screen. The kit's portrait caption glyphs start
    about 8 px above the look's caption_text_top of 1400, inside a region fixed at 6 px above that."""
    return min(cap_top - 6, int(line_top(look)))


def joins(b=None):
    """[(first word, second word)] for the brand pack's written_joins (b is a loaded brand, this run's by default)."""
    return [tuple(j["spoken"].split(" ")) for j in (b or packs.run_brand())["pack"].get("written_joins", [])]


def _joined(a, b, pairs):
    """Whether the words a and b are one of `pairs`: a is its first word (any case), and b starts with its second
    word with no letter or digit after it (its punctuation stays)."""
    a, b = str(a), str(b)
    return any(a.lower() == x.lower() and b.startswith(y) and not b[len(y):len(y) + 1].isalnum() for x, y in pairs)


def shown(groups, pairs=None):
    """The caption groups as the film shows them. A written join is one word when written (SW-11), while the script
    and caption_groups.json keep the two spoken words the voice reads and TC-1 compares: its first word and a next
    word that is its second (with its punctuation) become one word, timed from the first's start to the second's end,
    the second taken from the next group when the groups split between them, which then starts on its next word.
    `pairs` is joins() unless given."""
    pairs = joins() if pairs is None else pairs
    out = [dict(g, words=[dict(w) for w in g["words"]]) for g in groups]
    flat = [(g, i) for g in out for i in range(len(g["words"]))]
    drop = set()
    for (g, i), (h, j) in zip(flat, flat[1:]):
        a, b = g["words"][i], h["words"][j]
        if id(a) not in drop and _joined(a["text"], b["text"], pairs):
            a["text"] = str(a["text"]) + str(b["text"])
            if "end" in b:
                a["end"] = b["end"]
                g["end"] = max(g.get("end", b["end"]), b["end"])
            drop.add(id(b))
    for g in out:
        lost_first = bool(g["words"]) and id(g["words"][0]) in drop
        g["words"] = [w for w in g["words"] if id(w) not in drop]
        g["text"] = " ".join(str(w["text"]) for w in g["words"])
        if lost_first and g["words"]:
            g["start"] = g["words"][0].get("start", g.get("start"))
    return [g for g in out if g["words"]]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--cut", choices=("horizontal", "vertical"))
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    film = os.path.abspath(a.film)
    look = safe_io.read_json(os.path.join(film, "look.json"), film)
    cg = safe_io.read_json(os.path.join(film, "caption_groups.json"), film)
    if a.cut and a.cut != look["cut"]:
        sys.exit(f"look.json is for the {look['cut']} cut, not {a.cut}")
    with open(os.path.join(SKILL, "templates", "captions.template.html"), encoding="utf-8") as fh:
        tpl = fh.read()
    rep = {"__W__": str(look["width"]), "__H__": str(look["height"]), "__DUR__": str(cg["total_duration_s"]),
           "__FONT_FACE__": font_face(look), "__FACE_STACK__": look["face_stack"], "__WEIGHT__": str(look["caption_weight"]),
           "__PX__": str(look["caption_px"]), "__TRANSFORM__": look["caption_transform"], "__TRACKING__": look["caption_tracking"],
           "__BAND_TOP__": str(look["caption_band_top"]), "__BAND_H__": str(look["caption_band_height"]),
           "__INK__": look["ink"], "__CANVAS__": look["ground"], "__ACCENT__": look["accent"],
           "__GROUPS__": json.dumps(shown(cg["groups"]), ensure_ascii=False)}
    for k, v in rep.items():
        tpl = tpl.replace(k, v)
    out = os.path.join(film, "compositions", "captions.html")
    safe_io.write_bytes(out, tpl, film)
    print(json.dumps({"captions": out, "groups": len(cg["groups"]), "words": sum(len(g["words"]) for g in cg["groups"])}))


if __name__ == "__main__":
    main()
