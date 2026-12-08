#!/usr/bin/env python3
"""Write the brief's capture package (the asset inventory the build step reads) from a capture plan.

The build step reads `capture/extracted/tokens.json`, `visible-text.txt`,
`asset-descriptions.md` (its canonical asset inventory) and `capture/assets/`
(files are later staged by basename, so names must be unique). This script
builds exactly that, from files already in the project, without touching them:
it only COPIES into <out>/capture/. Every input is checked before anything is
written; --out must be outside the project or under its promo-brief/ folder
(write_guard.py), and existing files are kept unless --overwrite is passed.
--prefix adds a prefix to every asset name, so the assets can be merged into
another capture/assets/ (e.g. a website capture) without basename collisions.

Plan (JSON):
{
  "title": "Product name", "description": "One-line positioning",
  "colors": ["#0B0F1A", {"hex": "#C9A84C", "role": "accent"}],
  "fonts":  ["Inter", {"family": "Playfair Display", "weights": [400, 700]}],
  "font_files": ["packages/brand/fonts/Inter-Regular.woff2"],
  "assets": [{"src": "docs/brand/assets/logo/gold.svg", "name": "logo-gold.svg",
              "description": "Gold wordmark on transparent", "tag": "design"}],
  "visible_text_from": "promo-brief/product-demo/BRIEF.md"
}
`src` paths are relative to --root (or absolute, e.g. the Drive copy in <out>/sources/drive/). Every entry, the
fonts and visible_text_from included, must resolve (links followed) inside --root or --out, with no hidden file or
folder on the way and no secret-looking name (scan_sources.SECRET_FILE: .env, keys, certificates, rclone.conf).
Only assets marked reusable as-is belong here; recreate-in-code and footage items
stay in the brief, because every name listed in asset-descriptions.md must exist.

Usage: python3 stage_capture.py --plan plan.json --root <project> --out <project>/promo-brief/<run> [--prefix proj-] [--overwrite]
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import filecmp
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("stage_capture.py")

sys.dont_write_bytecode = True  # keep the skill folder free of __pycache__
from write_guard import check_new, check_out_for, copy_file, makedirs, prepare, write_file  # noqa: E402
from scan_sources import SECRET_FILE, secret_content  # noqa: E402

IMG = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif"}


def dims(path):
    if os.path.splitext(path)[1].lower() not in IMG or not shutil.which("sips"):
        return ""
    r = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path], capture_output=True, text=True)
    w = re.search(r"pixelWidth:\s*(\d+)", r.stdout)
    h = re.search(r"pixelHeight:\s*(\d+)", r.stdout)
    return f"{w.group(1)}x{h.group(1)}" if w and h else ""


def safe_name(name):
    base, ext = os.path.splitext(name)
    return re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-").lower() + ext.lower()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--root", required=True, help="project root that relative src paths resolve against")
    ap.add_argument("--out", required=True, help="the run's output folder, e.g. <project>/promo-brief/<run>")
    ap.add_argument("--overwrite", action="store_true", help="replace files left by an earlier run")
    ap.add_argument("--prefix", default="", help="prefix for every asset name, e.g. proj-")
    ap.add_argument("--job", help="the job file: its output_dir is accepted as --out even inside the project")
    a = ap.parse_args()
    root = os.path.realpath(a.root)
    out, gitignores = check_out_for(a.out, [root], a.job)  # validates only; nothing is written before the checks below
    plan = json.load(open(a.plan, encoding="utf-8"))

    cap = os.path.join(out, "capture")
    ext_dir, asset_dir = os.path.join(cap, "extracted"), os.path.join(cap, "assets")
    font_dir = os.path.join(asset_dir, "fonts")

    bases = [root, os.path.realpath(out)]

    def resolve(src):
        """The real path of a plan entry, refused unless it is inside the project or the output folder (the Drive copy),
        with no hidden folder or file on the way and no secret-looking name (scan_sources.SECRET_FILE): the plan is
        written by the brief agent."""
        p = os.path.realpath(src if os.path.isabs(src) else os.path.join(root, src))
        base = next((b for b in bases if (p + os.sep).startswith(b + os.sep) and p != b), None)
        if base is None:
            sys.exit(f"nothing written; refusing {src!r}: outside the project and the output folder")
        if any(part.startswith(".") for part in os.path.relpath(p, base).split(os.sep)):
            sys.exit(f"nothing written; refusing {src!r}: a hidden file or folder")
        if SECRET_FILE.search(os.path.basename(p)) or (os.path.isfile(p) and secret_content(p)):
            sys.exit(f"nothing written; refusing {src!r}: a secret-looking file")
        return p

    # --- validate and plan every copy before writing anything ---------------
    missing, copies, lines = [], [], []
    prefix = re.sub(r"[^0-9A-Za-z._-]+", "-", a.prefix).lower()
    used = set()
    for item in plan.get("assets", []):
        src = resolve(item["src"])
        if not os.path.isfile(src):
            missing.append(item["src"])
            continue
        name = safe_name(item.get("name") or os.path.basename(src))
        if name in used:  # basenames must be unique: stage-assets.mjs matches by basename
            name = f"{safe_name(os.path.basename(os.path.dirname(src)))}-{name}"
        stem, ext = os.path.splitext(name)
        n = 2
        while name in used:
            name = f"{stem}-{n}{ext}"
            n += 1
        used.add(name)
        name = prefix + name
        copies.append((src, os.path.join(asset_dir, name)))
        tag = item.get("tag", "")
        desc = item.get("description", "").strip().rstrip(".")
        meta = ", ".join(x for x in (dims(src), f"source: {item['src']}", tag and f"tag: {tag}") if x)
        lines.append(f"- `{name}` - {desc}. ({meta})")

    font_targets = {}  # name -> src; identical files are copied once, different ones get a suffix
    for f in plan.get("font_files", []):
        src = resolve(f)
        if not os.path.isfile(src):
            missing.append(f)
            continue
        stem, ext = os.path.splitext(os.path.basename(src))
        name, n = stem + ext, 2
        while name in font_targets and not filecmp.cmp(font_targets[name], src, shallow=False):
            name = f"{stem}-{n}{ext}"
            n += 1
        if name not in font_targets:
            font_targets[name] = src
            copies.append((src, os.path.join(font_dir, name)))

    vt_src = plan.get("visible_text_from")
    vt = resolve(vt_src) if vt_src else None
    if vt_src and not os.path.isfile(vt):
        missing.append(vt_src)
    if missing:
        sys.exit("nothing written; these plan entries do not exist:\n  " + "\n  ".join(missing))

    outputs = [os.path.join(ext_dir, n) for n in ("tokens.json", "asset-descriptions.md")]
    outputs += [d for _, d in copies] + ([os.path.join(ext_dir, "visible-text.txt")] if vt else [])
    check_new(outputs, a.overwrite, out)

    # --- write ---------------------------------------------------------------
    prepare(gitignores)
    makedirs(ext_dir, out)
    makedirs(asset_dir, out)
    if font_targets:
        makedirs(font_dir, out)

    # tokens.json in the shape build-frame.mjs reads: colors as hex (or {hex}), fonts as name (or {family, weights})
    colors = []
    for c in plan.get("colors", []):
        hx = c if isinstance(c, str) else c.get("hex", "")
        if re.fullmatch(r"#?[0-9a-fA-F]{6}", hx.strip()):
            hx = "#" + hx.strip().lstrip("#").upper()
            colors.append(hx if isinstance(c, str) else {**c, "hex": hx})
    tokens = {"title": plan.get("title", ""), "description": plan.get("description", ""),
              "colors": colors, "fonts": plan.get("fonts", [])}
    write_file(os.path.join(ext_dir, "tokens.json"), json.dumps(tokens, indent=2), out, a.overwrite)

    for src, dst in copies:
        copy_file(src, dst, out, a.overwrite)

    write_file(os.path.join(ext_dir, "asset-descriptions.md"),
               f"# Asset descriptions - {plan.get('title', '')}\n\n"
               "Gathered from the project by promo-video (not a website capture). "
               "Every file below is in capture/assets/. Items to recreate in code or film live are in the brief.\n\n"
               + ("\n".join(lines) + "\n" if lines else "No reusable assets were selected.\n"), out, a.overwrite)

    if vt:
        copy_file(vt, os.path.join(ext_dir, "visible-text.txt"), out, a.overwrite)

    print(json.dumps({"capture": cap, "assets": len(lines), "fonts": len(font_targets),
                      "colors": len(colors)}, indent=1))


if __name__ == "__main__":
    main()
