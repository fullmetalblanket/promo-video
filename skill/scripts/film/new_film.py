#!/usr/bin/env python3
"""Scaffold (or refresh) a film project with the brand pack's fixed look.

Usage: python3 new_film.py --job <job.json> --film <film dir> [--cut horizontal|vertical] [--force-index]

Needs settings.json (promo.py settings) and the audio step's timing.json in the film. Writes:
  hyperframes.json, package.json (hyperframes@latest scripts), meta.json
  look.json            the film's resolved look: size, colours, face, caption and label metrics
  index.html           from templates/index.template.html (kept unless --force-index)
  src/stage-kit.js     always refreshed from templates/stage-kit.js
  src/story-stage.js   always refreshed from the active story's stage.js, when it ships one (its starter layout)
  src/film.js          the starter from templates/film.starter.js, only when absent
  assets/tex/<logo_name>  the brand pack's end-card logo (pack.json end_card.logo, copied as end_card.logo_name)
  assets/fonts/        the client face's font files from the brief's capture/assets/fonts/, when found
  vendor/three, vendor/gsap  three.js and GSAP from npm at the versions in PINS, each tarball checked against its
                       sha512 integrity before it is unpacked (npm pack --ignore-scripts), only when absent
  qa-plan.json         a skeleton for the QA step (shots, cuts, end card), only when absent
Never touches assets/voice, assets/bgm or the timing files.
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.dirname(HERE))
import packs  # noqa: E402
import promo  # noqa: E402
import safe_io  # noqa: E402

# a near-black stage, a muted steel-blue accent and near-white ink, where neither the client theme nor the pack's
# look.fallback gives a colour
FALLBACK = {"ground": "#050608", "accent": "#8fa9c4", "ink": "#f9fafb"}
THREE_ADDONS = ("postprocessing", "shaders", "environments", "geometries", "utils", "math")


def pick_font(face, files):
    """The upright regular file of a face: never an italic, then regular or variable before a named weight."""
    key = face.lower().replace(" ", "")
    cands = [f for f in files if key in os.path.basename(f).lower().replace("-", "").replace("_", "")
             and f.lower().endswith((".woff2", ".woff", ".ttf", ".otf"))]

    def rank(f):
        n = os.path.basename(f).lower()
        return ("italic" in n or "oblique" in n, not any(w in n for w in ("regular", "variable", "[wght]", "vf")),
                not n.endswith(".woff2"), n)
    cands.sort(key=rank)
    return cands[0] if cands and "italic" not in os.path.basename(cands[0]).lower() else None


def first_taps(timing, brand):
    """The film seconds of the taps the QA plan checks the phone's first screen against (PS-3): every tap but those of
    the kinds the brand pack's sounds.not_first_taps names, whatever the story or its active rules."""
    skip = set((brand["pack"].get("sounds") or {}).get("not_first_taps") or [])
    return [x["t"] for x in timing.get("taps") or [] if x.get("kind") not in skip]


def film_look(settings, cut, out_dir, pack_look=None):
    """The film's look; pack_look is the brand pack's look section (its fallback colours and face_stacks)."""
    c = settings["look"]["client"]
    fb = {**FALLBACK, **((pack_look or {}).get("fallback") or {})}
    stacks = (pack_look or {}).get("face_stacks") or {}
    dims = settings["cuts"][cut]
    face = c.get("face")
    font_file = None
    if face:
        font_file = pick_font(face, glob.glob(os.path.join(out_dir, "capture", "assets", "fonts", "*")))
    W, H = dims["width"], dims["height"]
    vertical = H > W
    return {
        "cut": cut, "width": W, "height": H,
        "ground": c.get("ground") or fb["ground"], "accent": c.get("accent") or fb["accent"],
        "ink": c.get("ink") or fb["ink"], "face": face, "face_file": font_file,
        "face_stack": stacks.get(face, f'"{face}", Georgia, serif' if face else 'Georgia, "Times New Roman", serif'),
        "caption_px": dims["caption_px"], "caption_band_top": dims["caption_band_top"], "caption_band_height": dims["caption_band_height"],
        "caption_text_top": 1400 if vertical else 959,
        "caption_weight": 500, "caption_transform": "none", "caption_tracking": "0.01em",
        "scrim_px": 300 if vertical else 200, "label_x": 90 if vertical else 110, "label_y": 240 if vertical else 92,
        "label_px": 34 if vertical else 28,  # the engine's minimum readable text size is 28 px
        "safe": {"right": 140, "top": 220, "bottom": 380} if vertical else None,
    }


def font_face(look):
    if not look.get("face_file"):
        return ""
    ext = os.path.splitext(look["face_file"])[1].lstrip(".")
    fmt = {"ttf": "truetype", "otf": "opentype"}.get(ext, ext)
    return (f'@font-face {{ font-family: "{look["face"]}"; src: url("assets/fonts/{os.path.basename(look["face_file"])}") format("{fmt}"); '
            f'font-weight: 100 900; font-display: block; }}')


def fill(tpl, look, dur, card=None):
    """A template with the film's look filled in, and the brand pack's end card (`card`, pack.json end_card; this
    run's brand's when not given): its logo's file name and its stage-kit params. One pass over the template: a
    filled value is never read for another placeholder."""
    card = card or packs.need(packs.run_brand(), "end_card")
    rep = {"__W__": str(look["width"]), "__H__": str(look["height"]), "__DUR__": str(dur), "__GROUND__": look["ground"],
           "__ACCENT__": look["accent"], "__INK__": look["ink"], "__FACE_STACK__": look["face_stack"], "__FONT_FACE__": font_face(look),
           "__SCRIM__": str(look["scrim_px"]), "__LBL_X__": str(look["label_x"]), "__LBL_Y__": str(look["label_y"]), "__LBL_PX__": str(look["label_px"]),
           "__LOGO__": card["logo_name"], "__END_CARD__": json.dumps(card.get("kit", {}), sort_keys=True)}
    return re.sub("|".join(re.escape(k) for k in sorted(rep, key=len, reverse=True)), lambda m: rep[m.group(0)], tpl)


def copy_logo(b, film):
    """Copies the loaded brand b's end-card logo (pack.json end_card.logo) to <film>/assets/tex/<end_card.logo_name>,
    refusing a link there or on the way to it."""
    card = packs.need(b, "end_card")
    dst = os.path.join(film, "assets", "tex", card["logo_name"])
    if os.path.islink(dst):
        raise safe_io.UnsafePath(f"refusing {dst}: it is a symlink")
    safe_io.write_bytes(dst, safe_io.read_nofollow(packs.pack_file(b, card["logo"])), film)


# exact versions and the npm registry's published integrity: a pack that does not hash to it is refused
PINS = {
    "three": ("0.184.0", "sha512-wtTRjG92pM5eUg/KuUnHsqSAlPM296brTOcLgMRqEeylYTh/CdtvKUvCyyCQTzFuStieWxvZb8mVTMvdPyUpxg=="),
    "gsap": ("3.15.1", "sha512-63yjWRFWj3QRP1UOuD8kcidCcy3nxb1mMRpwHr/xJRvPfm9GtWOXFAYUiL0ro1fgPq2nY53LR+98pAgy9BumBg=="),
}


def verify_pack(tgz, integrity):
    """Exit unless the tarball's sha512 is the recorded npm integrity."""
    import base64
    import hashlib
    h = hashlib.sha512()
    with open(tgz, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    got = "sha512-" + base64.b64encode(h.digest()).decode()
    if got != integrity:
        sys.exit(f"refusing {os.path.basename(tgz)}: its sha512 is not the pinned npm integrity")


def vendor(film):
    vd = os.path.join(film, "vendor")
    if os.path.isdir(os.path.join(vd, "three")) and os.path.isfile(os.path.join(vd, "gsap", "gsap.min.js")):
        return None
    tmp = tempfile.mkdtemp(prefix="pv-vendor-")
    try:
        versions = {}
        for pkg, (version, integrity) in PINS.items():
            r = subprocess.run(["npm", "pack", f"{pkg}@{version}", "--silent", "--ignore-scripts", "--pack-destination", tmp],
                               capture_output=True, text=True, check=True)
            tgz = os.path.join(tmp, r.stdout.strip().splitlines()[-1])
            verify_pack(tgz, integrity)
            versions[pkg] = version
            ex = os.path.join(tmp, pkg)
            with tarfile.open(tgz) as tf:
                tf.extractall(ex, filter="data")
        src = os.path.join(tmp, "three", "package")
        dst = os.path.join(vd, "three")
        os.makedirs(os.path.join(dst, "addons"), exist_ok=True)
        for f in ("three.module.js", "three.core.js", "three.module.min.js", "three.core.min.js"):
            if os.path.isfile(os.path.join(src, "build", f)):
                shutil.copy2(os.path.join(src, "build", f), dst)
        if not os.path.isfile(os.path.join(dst, "three.module.js")):  # the import map names three.module.js
            with open(os.path.join(dst, "three.module.js"), "w", encoding="utf-8") as fh:
                fh.write('export * from "./three.module.min.js";\n')
        shutil.copy2(os.path.join(src, "LICENSE"), dst)
        for d in THREE_ADDONS:
            s = os.path.join(src, "examples", "jsm", d)
            if os.path.isdir(s):
                shutil.copytree(s, os.path.join(dst, "addons", d), dirs_exist_ok=True)
        os.makedirs(os.path.join(vd, "gsap"), exist_ok=True)
        shutil.copy2(os.path.join(tmp, "gsap", "package", "dist", "gsap.min.js"), os.path.join(vd, "gsap"))
        with open(os.path.join(vd, "VERSIONS.json"), "w", encoding="utf-8") as fh:
            json.dump(versions, fh, indent=1)
        return versions
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def story_stage(job, job_path, brand):
    """The active story's starter stage file (packs.story_stage), or None: no stories, no stage, or a story that
    cannot be chosen yet."""
    if not brand.get("stories"):
        return None
    try:
        st = promo.load_state(job, job_path)
        return packs.story_stage(packs.story(job, *promo.feature_inputs(job, st), brand)["id"], brand)
    except (packs.PackError, SystemExit):
        return None


def copy_story_stage(job, job_path, brand, film):
    """Copies the active story's starter stage into the film at src/story-stage.js, replacing an earlier copy (it is
    refreshed like the stage kit); True when the story ships one."""
    stage = story_stage(job, job_path, brand)
    if not stage:
        return False
    copy_into_film(stage, film, "story-stage.js")
    return True


def copy_into_film(src, film, name):
    """Writes the skill's file `src` to <film>/src/<name>, refusing a link there or on the way to it: the film folder
    is agent-written, and a link planted at the target must never be written through (as copy_logo)."""
    dst = os.path.join(film, "src", name)
    if os.path.islink(dst) or os.path.islink(os.path.join(film, "src")):
        raise safe_io.UnsafePath(f"refusing {dst}: it is a symlink")
    safe_io.write_bytes(dst, safe_io.read_nofollow(src), film)


def write_if(path, text, force=False):
    if force or not os.path.exists(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        return True
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--job", required=True)
    ap.add_argument("--film", required=True)
    ap.add_argument("--cut", default="horizontal", choices=promo.CUTS)
    ap.add_argument("--force-index", action="store_true")
    a = ap.parse_args()
    job = promo.load_job(a.job)
    p = promo.paths(job)
    if not os.path.isfile(p["settings"]):
        sys.exit("settings.json is missing: run promo.py settings first")
    settings = promo.load_json(p["settings"])
    film = os.path.abspath(a.film)
    tj = os.path.join(film, "timing.json")
    if not os.path.isfile(tj):
        sys.exit(f"{tj} is missing: run the audio step (narration.py) first")
    timing = promo.load_json(tj)
    dur = timing["DUR"]
    brand = packs.select_job(job)
    look = film_look(settings, a.cut, p["out"], packs.need(brand, "look"))
    name = os.path.basename(film)
    os.makedirs(os.path.join(film, "src"), exist_ok=True)
    promo.save_json(os.path.join(film, "look.json"), look)
    write_if(os.path.join(film, "hyperframes.json"), json.dumps({
        "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
        "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
        "paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"},
        "media": {"autoProxy": True}, "authoringSkill": "promo-video"}, indent=2) + "\n")
    write_if(os.path.join(film, "package.json"), json.dumps({
        "name": name, "private": True, "type": "module",
        "scripts": {"dev": f"{promo.hf()} preview", "check": f"{promo.hf()} check",
                    "render": f"{promo.hf()} render"}}, indent=2) + "\n")
    write_if(os.path.join(film, "meta.json"), json.dumps({"id": name, "name": name, "createdAt": promo.now()}, indent=2) + "\n")
    card = packs.need(brand, "end_card")
    with open(os.path.join(SKILL, "templates", "index.template.html"), encoding="utf-8") as fh:
        wrote_index = write_if(os.path.join(film, "index.html"), fill(fh.read(), look, dur, card), a.force_index)
    copy_into_film(os.path.join(SKILL, "templates", "stage-kit.js"), film, "stage-kit.js")
    copy_story_stage(job, a.job, brand, film)
    with open(os.path.join(SKILL, "templates", "film.starter.js"), encoding="utf-8") as fh:
        wrote_film = write_if(os.path.join(film, "src", "film.js"), fill(fh.read(), look, dur, card))
    copy_logo(brand, film)
    if look.get("face_file"):
        os.makedirs(os.path.join(film, "assets", "fonts"), exist_ok=True)
        shutil.copy2(look["face_file"], os.path.join(film, "assets", "fonts"))
    versions = vendor(film)
    cuts = timing["cuts"]
    write_if(os.path.join(film, "qa-plan.json"), json.dumps({
        "_how": "references/qa.md. Fill subjects (boxes in pixels of the rendered frame), holds, layout_times, key_moments "
                "(each tap and reveal) and add required_assets (the brief's Signature brand assets, [] for none) and motion_events "
                "(each landing in the bag and each key move into the phone or out of it, [] for none, MU-12); times are film seconds.",
        "contact_times": [round((cuts[i] + cuts[i + 1]) / 2, 2) for i in range(len(cuts) - 1)],
        "cuts": cuts[1:-1], "taps": first_taps(timing, brand), "end_card": {"from": round(cuts[-2] + 2.5, 2), "to": round(dur - 0.2, 2)},
        "reference": {"t": None, "box": None},
        "subjects": [], "holds": [], "layout_times": [], "key_moments": []}, indent=1) + "\n")
    print(json.dumps({"film": film, "look": look, "index_written": wrote_index, "film_js_written": wrote_film, "vendor": versions}, indent=1))


if __name__ == "__main__":
    main()
