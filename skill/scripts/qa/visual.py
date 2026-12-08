#!/usr/bin/env python3
"""Visual measurements from the rendered MP4 (QA-1, QA-2). Pillow and numpy.

  python3 scripts/pyrun.py numpy-pillow visual.py sheet <mp4> <out.jpg> <t> ... [--safe]
      contact sheet of frames at the given times, each labelled with its time; --safe draws the
      vertical's safe zone (OR-3, on 1080x1920: right 140, top 220, bottom 380)
  ... visual.py strip <mp4> <out.jpg> <centre> [--step 0.1] [--before 0.5] [--after 0.8]
      frames every --step seconds around a cut or a tap (MO-1, PT-3, PS-1)
  ... visual.py logo <mp4> <caption_text_top> <t> ... [--top-line 220] [--film <film dir>]
      the end logo's top margin and its gap to the caption text top (EL-3; on the vertical the measurement starts
      at the top safe line). Caption text tops on the approved films: y 959 of 1080, about y 1400 of 1920.
      --film measures on end-card frames of that film (only the card, see endcard()), as run_qa.py does
  ... visual.py layout <mp4> <caption_top> <t> ...
      objects above the caption band: x ranges, outer margins, gaps, centre offset (CO-1, CO-2)
  ... visual.py luma <mp4> <t> <x> <y> <w> <h>
      mean luminance (0-255) of a box (BR-1)
Each prints JSON. run_qa.py calls these functions directly.
"""
import io
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("visual.py")

import numpy as np


def grab(video, t):
    from PIL import Image
    png = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"],
                         capture_output=True).stdout
    if not png:
        raise RuntimeError(f"no frame at {t}s in {video}")
    return Image.open(io.BytesIO(png)).convert("RGB")


def probe(video):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                        "-of", "json", video], capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    s = d["streams"][0]
    num, den = s["r_frame_rate"].split("/")
    return {"width": s["width"], "height": s["height"], "fps": float(num) / float(den), "duration": float(d["format"]["duration"])}


def label(im, text):
    from PIL import ImageDraw, ImageFont
    d = ImageDraw.Draw(im)
    f = ImageFont.load_default(max(14, im.height // 22))
    d.rectangle((0, 0, int(f.getlength(text)) + 16, f.size + 12), fill=(0, 0, 0))
    d.text((8, 6), text, fill=(255, 255, 255), font=f)
    return im


def sheet(video, times, out, h=405, cols=5, safe=False):
    from PIL import Image, ImageDraw
    ims = []
    for t in times:
        im = grab(video, t)
        if safe and im.height > im.width:
            d = ImageDraw.Draw(im)
            W, H = im.size
            for y in (220, H - 380):
                d.line((0, y, W, y), fill=(255, 0, 180), width=4)
            d.line((W - 140, 0, W - 140, H), fill=(255, 0, 180), width=4)
        im = im.resize((round(im.width * h / im.height), h))
        ims.append(label(im, f"{t:.2f}s"))
    rows = [ims[i:i + cols] for i in range(0, len(ims), cols)]
    W = max(sum(i.width for i in r) + 4 * (len(r) - 1) for r in rows)
    out_im = Image.new("RGB", (W, len(rows) * (h + 4)), (40, 40, 40))
    y = 0
    for r in rows:
        x = 0
        for i in r:
            out_im.paste(i, (x, y))
            x += i.width + 4
        y += h + 4
    out_im.save(out, quality=88)
    return {"sheet": out, "frames": len(ims)}


def strip(video, out, centre, step=0.1, before=0.5, after=0.8):
    n0, n1 = int(round(before / step)), int(round(after / step))
    times = [round(centre + k * step, 3) for k in range(-n0, n1 + 1) if centre + k * step >= 0]
    return sheet(video, times, out, h=300, cols=7)


def logo(video, cap, t, top_line=0, floor=None, image=None):
    """EL-3: top margin from the frame top (on the vertical, the top safe line) against the gap to the caption text top.
    The logo is looked for in the rows above `floor` (default: 6 px above `cap`); run_qa.py passes the row where the
    film's caption line starts, so caption glyphs that sit above `cap` are never read as the logo's bottom. `image` is
    an end-card frame (see endcard()); without it the rendered frame at `t` is read, where a bright shot held under
    the card (SW-10) would be measured with the logo."""
    im = np.asarray(image if image is not None else grab(video, t)).astype(float).max(axis=2)
    W = im.shape[1]
    reg = im[:cap - 6 if floor is None else floor, int(W * 0.26):int(W * 0.74)]
    rows = np.where((reg > 150).sum(axis=1) >= 6)[0]
    if not len(rows):
        return {"t": t, "found": False}
    top, bot = int(rows[0]), int(rows[-1])
    return {"t": t, "found": True, "top_margin": top - top_line, "gap_to_caption": cap - bot,
            "imbalance": abs(top - top_line - (cap - bot)), "height": bot - top}


def layout(video, cap, t, image=None, exclude=None):
    """Objects above the caption band. On a mask frame (props and overlay text on black, see mask())
    every lit pixel is a subject; on a rendered frame beams and haze can join objects, so only mask
    frames gate CO-1. `exclude` is a list of [x, y, w, h] boxes to ignore (the section label)."""
    im = np.asarray(image if image is not None else grab(video, t)).astype(float)
    H, W = im.shape[:2]
    m = im.max(axis=2)
    for x, y, w, h in exclude or []:
        m[y:y + h, x:x + w] = 0
    thr = 30 if image is not None else 105
    lum = m[int(H * 0.055):cap - 6]
    cols = (lum > thr).sum(axis=0)
    on = np.convolve((cols > max(2 if image is not None else 8, lum.shape[0] * 0.003)).astype(float), np.ones(9), "same") > 4
    xs = np.where(on)[0]
    runs = []
    if len(xs):
        s = p = xs[0]
        for x in xs[1:]:
            if x - p > 24:
                runs.append((int(s), int(p)))
                s = x
            p = x
        runs.append((int(s), int(p)))
    runs = [r for r in runs if r[1] - r[0] > 30]
    if not runs:
        return {"t": t, "objects": []}
    L, R = runs[0][0], W - 1 - runs[-1][1]
    gaps = [runs[i + 1][0] - runs[i][1] for i in range(len(runs) - 1)]
    return {"t": t, "objects": runs, "left_margin": L, "right_margin": R, "gaps": gaps,
            "centre_offset": round((runs[0][0] + runs[-1][1]) / 2 - W / 2, 1)}


def lowest_lit(image, thr=30, min_px=6):
    """The lowest row of a mask frame holding at least `min_px` lit pixels (a prop or overlay text), or None (CO-10)."""
    m = np.asarray(image).astype(float).max(axis=2)
    rows = np.where((m > thr).sum(axis=1) >= min_px)[0]
    return int(rows[-1]) if len(rows) else None


def mask(film, times, out):
    """Mask frames for layout: a throwaway copy of the film with captions and audio removed and
    window.__MASK set, which every film honours by hiding its backdrop, haze, beams, glow and scrim
    (props and overlay text on black), snapshotted with the latest engine at `times`."""
    return isolated(film, times, out, "__MASK")


def endcard(film, times, out):
    """End-card frames for EL-3: the same throwaway copy with window.__ENDCARD set, which the stage kit's
    makeEndCard honours by rendering only the logo, its rays and its ring on black."""
    return isolated(film, times, out, "__ENDCARD")


def tag_outside_comments(html, tag):
    """The index of the first `tag` not inside an <!-- --> comment, or -1."""
    i = 0
    while True:
        at, c = html.find(tag, i), html.find("<!--", i)
        if at < 0 or c < 0 or at < c:
            return at
        e = html.find("-->", c + 4)
        if e < 0:
            return -1
        i = e + 3


def clear_frames(out, real_film):
    """Delete an earlier run's PNGs (they would be zipped with this run's times) through a descriptor of the folder
    itself, opened without following a link and checked to still be inside the film, so a folder swapped for a link
    after the check cannot point the deletes elsewhere."""
    import os
    import stat
    fd = os.open(out, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        real = os.path.realpath(out)
        st = os.fstat(fd)
        if (not stat.S_ISDIR(st.st_mode) or real == real_film or os.path.commonpath([real, real_film]) != real_film
                or (os.stat(real).st_dev, os.stat(real).st_ino) != (st.st_dev, st.st_ino)):
            raise ValueError(f"frames folder moved outside the film: {out}")
        for name in os.listdir(fd):
            if name.endswith(".png"):
                os.unlink(name, dir_fd=fd)
    finally:
        os.close(fd)


def isolated(film, times, out, flag):
    import os
    import shutil
    import tempfile
    film = os.path.abspath(film)  # the links below must not be relative to the throwaway copy
    real_out, real_film = os.path.realpath(out), os.path.realpath(film)
    if os.path.islink(out) or real_out == real_film or os.path.commonpath([real_out, real_film]) != real_film:
        raise ValueError(f"{flag} frames go in a folder inside the film, not a link: {out}")  # its PNGs are deleted below
    d = tempfile.mkdtemp(prefix="pv-isolated-")
    try:
        for f in ("hyperframes.json", "meta.json", "package.json"):
            if os.path.isfile(os.path.join(film, f)):
                shutil.copy2(os.path.join(film, f), d)
        for f in ("src", "compositions"):
            shutil.copytree(os.path.join(film, f), os.path.join(d, f))
        for f in ("assets", "vendor"):
            os.symlink(os.path.join(film, f), os.path.join(d, f))
        with open(os.path.join(film, "index.html"), encoding="utf-8") as fh:
            s = fh.read()
        import re
        s = re.sub(r'\n\s*<div id="el-captions"[^\n]*', "", s)
        s = re.sub(r"\n\s*<audio [^\n]*", "", s)
        tag = '<script type="module" src="src/film.js"></script>'
        at = tag_outside_comments(s, tag)
        if at < 0:
            raise RuntimeError(f"{flag} not set: index.html has no {tag} outside an HTML comment")
        s = s[:at] + f'<script>window.{flag} = true;</script>\n    ' + s[at:]
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(s)
        os.makedirs(out, exist_ok=True)
        clear_frames(out, real_film)
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import engine
        hfbin = engine.hf_argv()
        r = subprocess.run([*hfbin, "snapshot", d, "--at", ",".join(f"{t:g}" for t in times), "--no-end",
                            "-o", out, "--json"], capture_output=True, text=True, timeout=900)
        if r.returncode != 0:
            raise RuntimeError(f"{flag} snapshot failed: " + (r.stderr or r.stdout)[-400:])
    finally:
        shutil.rmtree(d, ignore_errors=True)
    files = sorted(os.path.join(out, f) for f in os.listdir(out) if f.endswith(".png"))
    return files


def load(path):
    """A snapshot PNG as an RGB image."""
    from PIL import Image
    with Image.open(path) as im:
        return im.convert("RGB")


def luma(video, t, box):
    x, y, w, h = box
    a = np.asarray(grab(video, t).crop((x, y, x + w, y + h))).astype(float)
    return float((0.2126 * a[..., 0] + 0.7152 * a[..., 1] + 0.0722 * a[..., 2]).mean())


def settled(video, start, end, box, step=0.1, thr=4.0):
    """Longest run (seconds) in [start, end] where the box changes by less than thr (mean abs, 0-255) per step."""
    prev, run, best = None, 0.0, 0.0
    t = start
    while t <= end + 1e-9:
        x, y, w, h = box
        a = np.asarray(grab(video, t).crop((x, y, x + w, y + h)).convert("L")).astype(float)
        if prev is not None:
            if np.abs(a - prev).mean() < thr:
                run += step
                best = max(best, run)
            else:
                run = 0.0
        prev = a
        t = round(t + step, 3)
    return round(best, 2)


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    cmd, video = sys.argv[1], sys.argv[2]
    args = sys.argv[3:]
    if cmd == "sheet":
        safe = "--safe" in args
        args = [x for x in args if x != "--safe"]
        print(json.dumps(sheet(video, [float(t) for t in args[1:]], args[0], safe=safe)))
    elif cmd == "strip":
        out, c = args[0], float(args[1])
        kw = {}
        for k in ("step", "before", "after"):
            if f"--{k}" in args:
                kw[k] = float(args[args.index(f"--{k}") + 1])
        print(json.dumps(strip(video, out, c, **kw)))
    elif cmd == "logo":
        top = 0
        if "--top-line" in args:
            i = args.index("--top-line")
            top = int(args[i + 1])
            args = args[:i] + args[i + 2:]
        film = None
        if "--film" in args:
            i = args.index("--film")
            film = args[i + 1]
            args = args[:i] + args[i + 2:]
        cap, times = int(args[0]), [float(t) for t in args[1:]]
        if film:
            import shutil
            import tempfile
            out = tempfile.mkdtemp(prefix="pv-endcard-", dir=film)
            try:
                ims = [load(f) for f in endcard(film, times, out)]
            finally:
                shutil.rmtree(out, ignore_errors=True)
            print(json.dumps([logo(video, cap, t, top, image=im) for t, im in zip(times, ims)], indent=1))
        else:
            print(json.dumps([logo(video, cap, t, top) for t in times], indent=1))
    elif cmd == "layout":
        print(json.dumps([layout(video, int(args[0]), float(t)) for t in args[1:]], indent=1))
    elif cmd == "luma":
        print(json.dumps({"luma": luma(video, float(args[0]), [int(v) for v in args[1:5]])}))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
