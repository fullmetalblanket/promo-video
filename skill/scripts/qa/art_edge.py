#!/usr/bin/env python3
"""Art cut by its own file edge: a logo or mark with opaque pixels reaching the image border (PT-17). Pillow.

Usage: python3 scripts/pyrun.py pillow art_edge.py --out <brief output folder>
       python3 scripts/pyrun.py pillow art_edge.py <image> [<image> ...]

A mark exported or trimmed too tight is cut along a straight line that no staging can put back: the bottom of its
lettering, or one side of a shield. For every PNG or WebP image with an alpha channel, each side's outermost row or
column is read; a run of RUN or more pixels in a row with alpha over ALPHA there means the art reaches that side. With
--out, reads <out>/capture/assets/assets.json (stage_assets.py) and every staged image through safe_io. A warning,
never a failure: prints {"checked", "skipped": [{"file", "why"}], "warnings": [{"file", "key", "sides", "note"}]} and
exits 0 whatever the images hold. Not checked: an image with no alpha channel (a photo, a screen), and one whose
opaque pixels reach all four sides (a full-frame capture or a background fills its frame on purpose). The images are
demo data: only the PNG and WebP decoders are opened, Pillow's decompression-bomb warning is an error, and an image
that cannot be read safely is listed under "skipped".
"""
import io
import json
import os
import sys
import warnings

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("art_edge.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

ALPHA = 26   # about 10 percent of 255
RUN = 3
FORMATS = ("PNG", "WEBP")
SIDES = ("top", "bottom", "left", "right")


def touching(alpha_rows):
    """The sides whose outermost row or column holds RUN or more neighbouring values over ALPHA. `alpha_rows` is the
    alpha channel as a list of rows."""
    if not alpha_rows or not alpha_rows[0]:
        return []
    lines = dict(zip(SIDES, (alpha_rows[0], alpha_rows[-1], [r[0] for r in alpha_rows], [r[-1] for r in alpha_rows])))
    out = []
    for side, line in lines.items():
        run = 0
        for v in line:
            run = run + 1 if v > ALPHA else 0
            if run >= RUN:
                out.append(side)
                break
    return out


def measure(data):
    """{"checked", "sides"} for an image's bytes, with "why" when it is not checked; ValueError for one that cannot be
    opened safely."""
    from PIL import Image
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=FORMATS) as im:
                if "A" not in im.getbands() and "transparency" not in im.info:
                    return {"checked": False, "why": "no alpha channel", "sides": []}
                a = im.convert("RGBA").getchannel("A")
                w, h = a.size
                px = a.tobytes()
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as e:
        raise ValueError(f"image too large to open safely (decompression bomb guard): {e}")
    sides = touching([px[y * w:(y + 1) * w] for y in range(h)])
    if len(sides) == len(SIDES):
        return {"checked": False, "why": "fills its frame on every side", "sides": []}
    return {"checked": True, "sides": sides}


def note(file, sides, key=None):
    slot = f" and replace the source slot {key} with it" if key and not str(key).startswith("file:") else ""
    return (f"{os.path.basename(file)} is cut by its own file edge on the {', '.join(sides)}: the art reaches the image border "
            f"there, so it will look clipped on screen. Get an untrimmed source with clear space on every side{slot}")


def check(rows, read):
    """The result for [(file, key or None)], `read(file)` giving a file's bytes. An image that cannot be read or
    opened is listed under "skipped" and never stops the run."""
    checked, skipped, found = 0, [], []
    for file, key in rows:
        try:
            r = measure(read(file))
        except (Exception, SystemExit) as e:
            skipped.append({"file": file, "why": " ".join(str(e).split())[:200] or type(e).__name__})
            continue
        checked += r["checked"]
        if r["sides"]:
            found.append({"file": file, "key": key, "sides": r["sides"], "note": note(file, r["sides"], key)})
    return {"checked": checked, "skipped": skipped, "warnings": found}


def read_own(path):
    with open(path, "rb") as fh:
        data = fh.read(safe_io.DEFAULT_CAP + 1)
    if len(data) > safe_io.DEFAULT_CAP:
        raise ValueError("file too large")
    return data


def staged(out):
    """(rows, read) for the images stage_assets.py staged under <out>/capture/assets, read through safe_io."""
    idx = os.path.join(out, "capture", "assets", "assets.json")
    rows = []
    try:
        if safe_io.exists(idx, out):
            rows = [(x["file"], x.get("key")) for x in safe_io.read_json(idx, out)
                    if isinstance(x, dict) and isinstance(x.get("file"), str) and x["file"].lower().endswith((".png", ".webp"))]
    except (Exception, SystemExit):
        rows = []
    return rows, lambda f: safe_io.read_bytes(f, os.path.dirname(idx))


def main():
    args = sys.argv[1:]
    if args[:1] == ["--out"] and len(args) == 2:
        rows, read = staged(os.path.abspath(args[1]))
    elif args and not args[0].startswith("-"):
        rows, read = [(f, None) for f in args], read_own
    else:
        sys.exit(__doc__)
    res = check(rows, read)
    for w in res["warnings"]:
        print(f"WARNING art-edge: {w['note']}", file=sys.stderr)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
