#!/usr/bin/env python3
"""The vertical cut as a separate copy of the approved horizontal project (OR-1, OR-2).

Usage: python3 make_vertical.py --from <horizontal film> --to <vertical film> [--refresh]

Copies the project (never renders/, snapshots/, qa/, voice-work/, music-work/ or .env), then sets the
copy to 1080x1920: look.json (vertical caption, label and safe-zone metrics), the size in index.html (the
viewport, data-width and data-height, the canvas, and the html, body, #root and #gl CSS), and captions.html rebuilt by
captions.py. Audio files are copied byte for byte and checked by sha256:
same audio, same timing, same script and rulings (OR-2). The builder then recomposes every shot of
src/film.js for portrait (the phone is the hero, about 42-49% of frame width alone; pairs stack;
16:9 footage is reframed, never letterboxed) and keeps captions, labels and the logo out of the
safe zones (OR-3, in px: right 140, top 220, bottom 380).
--refresh re-copies audio, timing and captions from the horizontal after an audio change there. It also sets the
film length in the vertical's index.html to the new timing (every data-duration that held the old length, and
`var DUR`), and copies in each file under the horizontal's assets/ that the vertical does not have yet (a texture
added since the copy was made). It leaves the vertical's src/film.js alone, changes nothing else in index.html, and
never overwrites an asset the vertical already has: a file that differs between the cuts is listed under
"assets_differ" and left as it is. The output says what was brought ("index_durations", "assets_added").
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import packs  # noqa: E402
import safe_io  # noqa: E402

OUT = None  # the output folder above both films' videos/ folder: every read, write and copy goes through safe_io under it
SKIP = {"renders", "snapshots", "qa", "voice-work", "music-work", ".env", "usage.jsonl", "node_modules", ".hyperframes"}
SIZED_RULE = re.compile(r"(?:html,\s*body|#root|#gl)\s*\{[^}]*\}")
SHARED = ["assets/voice", "assets/bgm", "assets/sfx", "timing.json", "src/timing.js", "audio_meta.json", "caption_groups.json",
          "user_script.txt", "plan.json"]


def audio_files(root):
    out = {}
    for d in ("assets/voice", "assets/bgm", "assets/sfx"):
        base = os.path.join(root, d)
        if os.path.isdir(base):
            for rel in safe_io.walk_files(base, OUT):
                out[os.path.join(d, rel)] = safe_io.sha256(os.path.join(base, rel), OUT)
    return out


def copy_shared(src, dst):
    for rel in SHARED:
        s, d = os.path.join(src, rel), os.path.join(dst, rel)
        if os.path.isdir(s):
            safe_io.copy_tree(s, d, OUT)
        elif safe_io.exists(s, OUT):
            safe_io.copy_into(s, OUT, d, OUT)


def set_duration(html, dur):
    """(index.html with the film length set to `dur`, {"from", "to", "places"}): every data-duration that held the root
    composition's length, and `var DUR`. A clip with its own shorter length is left alone."""
    # index.html is agent-written: the root tag is found by plain search and only that one tag (4 KB at most) is
    # matched, then the places are exact strings, so no input makes this slow
    i = html.find('<div id="root"')
    j = html.find(">", i, i + 4096) if i >= 0 else -1
    m = re.search(r' data-duration="([0-9]{1,6}(?:\.[0-9]{1,6})?)"', html[i:j + 1]) if j >= 0 else None
    if not m:
        return html, {"from": None, "to": dur, "places": 0}
    old, new = m.group(1), f"{dur:g}"
    places = html.count(f' data-duration="{old}"') + html.count(f"var DUR = {old};")
    html = html.replace(f' data-duration="{old}"', f' data-duration="{new}"').replace(f"var DUR = {old};", f"var DUR = {new};")
    return html, {"from": float(old), "to": dur, "places": places}


def bring_assets(src, dst):
    """Copy each file under the horizontal's assets/ that the vertical lacks; ([added], [in both but different])."""
    added, differ = [], []
    base = os.path.join(src, "assets")
    if not os.path.isdir(base):
        return added, differ
    for rel in sorted(safe_io.walk_files(base, OUT)):
        s, d = os.path.join(base, rel), os.path.join(dst, "assets", rel)
        if not safe_io.exists(d, OUT):
            safe_io.copy_into(s, OUT, d, OUT)
            added.append(os.path.join("assets", rel))
        elif safe_io.sha256(s, OUT) != safe_io.sha256(d, OUT):
            differ.append(os.path.join("assets", rel))
    return added, differ


def portrait_page(html):
    """index.html at 1080x1920: the bare 1920 and 1080 numbers swapped (the viewport, data-width, data-height and the
    canvas attributes), and the width and height of the page, #root and #gl CSS rules, whose `1920px` and `1080px`
    the bare-number swap does not reach."""
    html = re.sub(r"\b1920\b", "__W__", html)
    html = re.sub(r"\b1080\b", "1920", html).replace("__W__", "1080")

    def rule(m):
        return re.sub(r"\b(width|height):\s*(?:1920|1080)px", lambda p: f"{p.group(1)}: {'1080' if p.group(1) == 'width' else '1920'}px", m.group(0))
    return SIZED_RULE.sub(rule, html)


def read_json(p):
    return safe_io.read_json(p, OUT)


def write(p, text):
    safe_io.write_bytes(p, text, OUT)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--to", dest="dst", required=True)
    ap.add_argument("--refresh", action="store_true")
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    global OUT
    src, dst = os.path.abspath(a.src), os.path.abspath(a.dst)
    OUT = safe_io.top_of(src)
    if safe_io.top_of(dst) != OUT:
        sys.exit("refusing: both cuts must sit in the same output folder's videos/")
    if not a.refresh:
        if os.path.lexists(dst):
            sys.exit(f"{dst} exists; use --refresh to update its audio and captions only")
        safe_io.copy_tree(src, dst, OUT, skip_top=SKIP)
    else:
        copy_shared(src, dst)
        added, differ = bring_assets(src, dst)
        idx = os.path.join(dst, "index.html")
        page, durations = set_duration(safe_io.read_text(idx, OUT, 4 * safe_io.MB), read_json(os.path.join(dst, "timing.json"))["DUR"])
        write(idx, page)
        brought = {"index_durations": durations, "assets_added": added, "assets_differ": differ}
    look = read_json(os.path.join(dst, "look.json"))
    if not a.refresh:
        look.update({"cut": "vertical", "width": 1080, "height": 1920, "caption_px": 66, "caption_band_top": 1320, "caption_text_top": 1400,
                     "caption_band_height": 210, "scrim_px": 300, "label_x": 90, "label_y": 240, "label_px": 34,
                     "safe": {"right": 140, "top": 220, "bottom": 380}})
        write(os.path.join(dst, "look.json"), json.dumps(look, indent=1))
        idx = os.path.join(dst, "index.html")
        write(idx, portrait_page(safe_io.read_text(idx, OUT)))
        fj = os.path.join(dst, "src", "film.js")
        if safe_io.exists(fj, OUT):
            js = safe_io.read_text(fj, OUT)
            js = js.replace('const W = Number("1920"), H = Number("1080")', 'const W = Number("1080"), H = Number("1920")')
            write(fj, js)
        name = os.path.basename(dst)
        for f in ("meta.json", "package.json"):
            p = os.path.join(dst, f)
            if safe_io.exists(p, OUT):
                d = read_json(p)
                for k in ("id", "name"):
                    if k in d:
                        d[k] = name
                write(p, json.dumps(d, indent=2))
    cg = os.path.join(dst, "caption_groups.json")
    g = read_json(cg)
    g["width"], g["height"] = 1080, 1920
    write(cg, json.dumps(g))
    subprocess.run([sys.executable, os.path.join(HERE, "captions.py"), "--film", dst, "--cut", "vertical", *packs.run_argv()], check=True)
    a_src, a_dst = audio_files(src), audio_files(dst)
    same = a_src == a_dst
    print(json.dumps({"vertical": dst, "audio_files": len(a_src), "audio_identical": same, **(brought if a.refresh else {})}, indent=1))
    if not same:
        sys.exit("audio differs between the cuts (OR-2 needs byte-identical audio)")


if __name__ == "__main__":
    main()
