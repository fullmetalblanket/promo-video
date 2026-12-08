#!/usr/bin/env python3
"""The brand assets a film must show, and whether it shows the demo's own files (house taste PT-8, PT-6). Standard library.

What is required comes from the approved brief, never from the builder: brief_rows() reads BRIEF.md's Signature brand
assets table, and plan_problems() fails a qa-plan required_assets list that drops or alters any of its rows (the plan
adds only where the film loads the art, `texture`, and the seconds it must be on screen, `window`). Hashes come only
from the staged capture/assets/assets.json (stage_assets.py), never from the plan. asset_file() passes a texture that
is the staged file itself, or a prep_brand_icon.py cut of it that re-running the tool on the staged file reproduces
byte for byte; the screen match (asset_onscreen.py) then runs against that staged or re-derived art, never against the
film's own texture.
"""
import hashlib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("required_assets.py")

HERE = os.path.dirname(os.path.abspath(__file__))
KEY = re.compile(r"^(file:)?[A-Za-z0-9][A-Za-z0-9:._/-]{0,200}$")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def table_rows(txt, title):
    """The rows of the markdown table under a heading or bold label containing `title` (header row dropped)."""
    m = re.search(r"^(?:#+\s*|\*\*)" + re.escape(title) + r".*?$(.*?)(?=^#|^\*\*|\Z)", txt, re.M | re.S)
    if not m:
        return []
    rows = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if line.startswith("|") and not re.match(r"^\|[\s|:-]+\|$", line):
            rows.append([c.strip().strip("`") for c in line.strip("|").split("|")])
    return rows[1:]


def brief_rows(brief):
    """[{name, key, staging, window}] from the brief's Signature brand assets table (placeholder rows skipped)."""
    with open(brief, encoding="utf-8") as fh:
        txt = fh.read()
    out = []
    for r in table_rows(txt, "Signature brand assets"):
        if len(r) >= 4 and r[0] and not r[0].startswith("<"):
            out.append({"name": r[0], "key": r[1], "staging": r[2], "window": r[3]})
    return out


GENERIC_WORDS = {"icon", "logo", "mark", "badge", "image", "photo", "asset", "brand", "art", "the", "and", "for", "with"}


def name_words(name):
    return re.findall(r"[a-z0-9]+", str(name).lower())


def names_asset(quote, name, all_names):
    """True when the quoted note names the asset: it holds the asset's whole Signature-table name (as words, any case
    or punctuation), or one distinctive word of it. A distinctive word has 4 letters or more, is not a generic one
    (GENERIC_WORDS) and is in no other Signature asset's name. "Item back" is named by "back"; "Compass icon" by
    "compass"; a note about the front names neither."""
    said = name_words(quote)
    words = name_words(name)
    if words and any(said[i:i + len(words)] == words for i in range(len(said) - len(words) + 1)):
        return True
    others = {w for n in all_names if n != name for w in name_words(n)}
    return any(len(w) >= 4 and w not in GENERIC_WORDS and w not in others and w in said for w in words)


def removed_by_note(out, plan, all_names=(), allowed=False):
    """({name: {round, note}} for the removals that stand, [why each other one does not]) from qa-plan
    `removed_assets`: [{"name", "round": N, "note": "<the operator's words>"}]. A removal stands only when the job
    allows removals (`allowed`: run_qa.py's reading of the job, see removals_allowed), the quoted words name the asset
    (names_asset), and <out>/rounds/r<N>/notes.md exists and holds them (at least 12 characters, compared without
    regard to case or spacing): a cut note took the asset out of the film, and cut notes do not reopen the brief.
    A convenience a reviewer can see, not a security control: an agent can write both the plan and the notes."""
    squash = lambda s: re.sub(r"\s+", " ", str(s)).strip().lower()
    ok, bad = {}, []
    if not allowed and plan.get("removed_assets"):
        return ok, ["removed_assets is not open to this run: it needs review.removed_assets true in the job, the cut gate on and "
                    "mode gated, so that a person sees each removal at the cut's review stop"]
    for r in plan.get("removed_assets") or []:
        name = r.get("name") if isinstance(r, dict) else None
        rnd, quote = (r.get("round"), squash(r.get("note") or "")) if isinstance(r, dict) else (None, "")
        notes = os.path.join(out, "rounds", f"r{rnd}", "notes.md") if isinstance(rnd, int) and not isinstance(rnd, bool) and rnd > 0 else None
        if not name or notes is None or len(quote) < 12:
            bad.append(f"{name or '(no name)'}: a removal names the asset, the round (1 or later) and at least 12 characters of the note")
        elif not names_asset(quote, name, all_names):
            bad.append(f"{name}: the quoted note does not name this asset (its name, or a word of it that no other asset shares)")
        elif not os.path.isfile(notes) or os.path.islink(notes):
            bad.append(f"{name}: rounds/r{rnd}/notes.md does not exist")
        else:
            with open(notes, encoding="utf-8") as fh:
                found = quote in squash(fh.read())
            if found:
                ok[name] = {"round": rnd, "note": r["note"]}
            else:
                bad.append(f"{name}: rounds/r{rnd}/notes.md does not hold the quoted words")
    return ok, bad


def plan_problems(brief, plan):
    """Every brief row must be in the plan with the same name and key; the plan may not change either."""
    probs = []
    by = {p.get("name"): p for p in plan or []}
    for b in brief:
        p = by.get(b["name"])
        if p is None:
            probs.append(f"{b['name']}: in the brief's Signature brand assets but not in qa-plan required_assets")
        elif p.get("key") != b["key"]:
            probs.append(f"{b['name']}: qa-plan key {p.get('key')!r} is not the brief's {b['key']!r}")
        elif not (isinstance(p.get("texture"), str) and isinstance(p.get("window"), list) and len(p["window"]) == 2):
            probs.append(f"{b['name']}: qa-plan row needs texture and window [t0, t1]")
    return probs


def assets_pin(out):
    """sha256 of capture/assets/assets.json and of every staged file it lists: recorded in state.json when the brief is
    approved (promo.py), so QA can tell the staged art has not changed since."""
    idx = os.path.join(out, "capture", "assets", "assets.json")
    if not os.path.isfile(idx):
        return {"assets_json": None, "files": {}}
    with open(idx, encoding="utf-8") as fh:
        rows = json.load(fh)
    return {"assets_json": sha(idx),
            "files": {x["key"]: (sha(x["file"]) if os.path.isfile(x.get("file", "")) else None) for x in rows}}


def pin_problems(out, pin):
    """Why the staged assets no longer match the approved brief's pin ([] when they do)."""
    if not pin:
        return ["the brief has not been approved since the assets were staged (no pin in state.json): re-approve the brief"]
    now = assets_pin(out)
    probs = []
    if now["assets_json"] != pin.get("assets_json"):
        probs.append("capture/assets/assets.json changed after the brief was approved")
    for k, h in (pin.get("files") or {}).items():
        if now["files"].get(k) != h:
            probs.append(f"staged file for {k} changed or is missing since the brief was approved")
    return probs


def qa_inputs(out, state):
    """What run_qa.py checks brand assets against: the brief's rows, the staged files (only those inside
    capture/assets/, and only while the brief approval's pin still holds) and the pin problems."""
    brief = os.path.join(out, "BRIEF.md")
    need = brief_rows(brief) if os.path.isfile(brief) else None
    probs = pin_problems(out, (state or {}).get("assets_pin"))
    staged = {}
    idx = os.path.join(out, "capture", "assets", "assets.json")
    cap = os.path.realpath(os.path.join(out, "capture", "assets")) + os.sep
    if not probs and os.path.isfile(idx):
        with open(idx, encoding="utf-8") as fh:
            for x in json.load(fh):
                if os.path.realpath(x.get("file", "")).startswith(cap):
                    staged[x["key"]] = x
    return {"need": need, "staged": staged, "pin_problems": probs}


def removals_allowed(job):
    """True only when the job opens qa-plan removed_assets: review.removed_assets is true, mode is not auto and the cut
    gate is not turned off. A headless host never sets review.removed_assets, so a headless run cannot use it; a job
    that cannot be read is a no."""
    if not isinstance(job, dict):
        return False
    rv = job.get("review") if isinstance(job.get("review"), dict) else {}
    gates = rv.get("gates") if isinstance(rv.get("gates"), dict) else {}
    return rv.get("removed_assets") is True and job.get("mode", "gated") == "gated" and gates.get("cut", True) is True


def brand_asset_checks(F, mp4, plan, state, onscreen, rederive=None, job=None):
    """The brand-asset checks run_qa.py runs, as check rows: assets-pinned, required-assets, and per asset asset-file
    and asset-onscreen. onscreen(art, video, window) -> {"pass", ...} matches the staged or re-derived art."""
    out = os.path.dirname(os.path.dirname(F))
    rows = []

    def chk(cid, rule, ok, value, target):
        rows.append({"id": cid, "rule": rule, "pass": bool(ok), "value": value, "target": target})
    inp = qa_inputs(out, state)
    chk("assets-pinned", "PT-8", not inp["pin_problems"], inp["pin_problems"] or "the staged art is what the approved brief pinned",
        "capture/assets/assets.json and every staged file unchanged since the brief was approved")
    if inp["need"] is None:
        chk("required-assets", "PT-8", False, "BRIEF.md missing", "the brief's Signature brand assets table")
        return rows
    ra = plan.get("required_assets") or []
    names = [b["name"] for b in inp["need"]]
    removed, bad = removed_by_note(out, plan, names, removals_allowed(job))
    removed = {n: v for n, v in removed.items() if n in names}
    need = [b for b in inp["need"] if b["name"] not in removed]
    probs = plan_problems(need, ra) + bad
    chk("required-assets", "PT-8", not probs, probs or [r["name"] for r in need],
        "every Signature brand asset in the brief, unaltered, but one an operator's note removed (qa-plan removed_assets)")
    for name, why in sorted(removed.items()):
        chk(f"asset-removed:{name}", "RP-2", True, why, "removed from the film by the cited operator note; not required on screen")
    film_js = os.path.join(F, "src", "film.js")
    src = open(film_js, encoding="utf-8").read() if os.path.isfile(film_js) else ""
    names = {b["name"] for b in need}
    for x in [r for r in ra if r.get("name") in names]:
        ok, value, target = asset_file(F, x, inp["staged"], src, rederive=rederive)
        chk(f"asset-file:{x['name']}", "PT-6", ok, value, target)
        art = value.get("match_against") if ok and isinstance(value, dict) else None
        if not art:
            chk(f"asset-onscreen:{x['name']}", "PT-8", False, "no trusted staged or re-derived art to match", "the asset file check passes first")
            continue
        m = onscreen(art, mp4, x["window"])
        chk(f"asset-onscreen:{x['name']}", "PT-8", m.get("pass"), m, f"masked template score >= {m.get('gate', 0.55)} in {x['window']}")
    return rows


def rederive_argv(src, rec, out):
    """The prep_brand_icon.py command that repeats a recorded cut. A record from before the tool removed the fringe
    names no `defringe`: that cut is repeated with it off, as it was made."""
    args = dict(rec.get("args") or {})
    args.setdefault("defringe", 0)
    cmd = ["python3", os.path.join(os.path.dirname(HERE), "pyrun.py"), "numpy-scipy-pillow",
           os.path.join(os.path.dirname(HERE), "film", "prep_brand_icon.py"), src, out]
    for k in ("dark", "band", "band_dark", "min_area", "close", "hole", "scale", "defringe"):
        if args.get(k) is not None:
            cmd += ["--" + k.replace("_", "-"), str(args[k])]
    return cmd


def rederive_cut(src, rec, out_dir):
    """Re-run prep_brand_icon.py on the staged file with the recorded arguments; the path of the fresh cut."""
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, hashlib.sha256(src.encode()).hexdigest()[:12] + ".png")
    r = subprocess.run(rederive_argv(src, rec, out), capture_output=True, text=True)
    return out if r.returncode == 0 and os.path.isfile(out) else None


def asset_file(F, x, staged, film_src, rederive=None):
    """(pass, value, target) for one required asset row. value["match_against"] is the art the screen match uses."""
    target = "the staged file itself, or a prep_brand_icon.py cut that re-running the tool on it reproduces; src/film.js loads it"
    tex = os.path.join(F, x["texture"])
    st = staged.get(x.get("key")) or {}
    want, src = st.get("sha256"), st.get("file")
    if not (want and src and os.path.isfile(src) and sha(src) == want):
        return False, {"texture": x["texture"], "why": f"{x.get('key')} is not staged in capture/assets/assets.json"}, target
    if not os.path.isfile(tex):
        return False, {"texture": x["texture"], "why": "missing"}, target
    got = sha(tex)
    value = {"texture": x["texture"], "sha256": got, "staged_sha256": want, "via_cut": False, "match_against": None,
             "loaded_by_film": x["texture"] in film_src or os.path.basename(x["texture"]) in film_src}
    if got == want:
        value["match_against"] = src
    elif os.path.isfile(tex + ".prep.json"):
        with open(tex + ".prep.json", encoding="utf-8") as fh:
            rec = json.load(fh)
        fresh = (rederive or (lambda s, r: rederive_cut(s, r, os.path.join(F, "qa", "rederived"))))(src, rec)
        if fresh and os.path.isfile(fresh) and sha(fresh) == got:
            value.update(via_cut=True, match_against=fresh)
        else:
            value["why"] = "re-running prep_brand_icon.py on the staged file does not reproduce this texture"
    else:
        value["why"] = "the texture is not the staged file and has no prep_brand_icon.py record"
    return bool(value["match_against"]) and value["loaded_by_film"], value, target


if __name__ == "__main__":
    sys.exit(__doc__)
