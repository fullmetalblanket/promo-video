#!/usr/bin/env python3
"""Per-scene tweaks (gate f drafts, gate g after a render): only the scene's code is rebuilt, the film is always
re-rendered whole.

Usage:
  python3 scene_tweak.py prepare --film <film> --scenes 3[,5]    before the builder touches the scene(s)
  python3 scene_tweak.py check --film <film> --stage drafts      after drafts.py re-takes every still
  python3 scene_tweak.py check --film <film> [--stage render]    after the re-render (run_qa.py runs it)
  python3 scene_tweak.py clear --film <film>                     a full rebuild: no tweak is in progress

Scenes are the shots between timing.json cuts, numbered from 1 (scene N runs cuts[N-1] to cuts[N]). A tweak covers
the scene and both of its seams (the cuts at its two ends, except the film's start and end).

seams.json (the builder keeps it, one entry per inner cut, in the film folder) is the hand-off record:
  {"seams": [{"cut": 3, "t": 32.4, "elements": [{"name": "phone", "box": [x, y, w, h], "state": "home screen"}, ...]}]}
  box: pixels of the rendered frame at the cut. A tweak must match each neighbour's hand-off (the entry is
  unchanged) or update the neighbour's entry, and records which in qa/tweak.json "actions": {"<cut>": "matched" |
  "updated_neighbour"}; touching a neighbour this way is part of the tweak and is shown to the operator.

prepare writes qa/tweak.json {scenes, touched_cuts, cuts_before, words_before, seams_before, actions, baseline} and keeps
the baselines untouched scenes are compared with: renders/previous.mp4, a copy of the last render that passed QA
(renders/last-passed.mp4 with its cuts in last-passed.json, written by run_qa.py), and qa/tweak-baseline/scene-NN.png,
a copy of the current draft stills (drafts.json records their cuts). Either counts only when its cuts are the film's
cuts now. A film never rendered (or never drafted) has no baseline for that stage, and its untouched scenes pass as
"nothing to compare". check (exit 1 on any failure):
  seams-record      seams.json is well formed, has an entry for every inner cut, and each entry sits on its cut
  seam-actions      every touched cut has an action, and it is true: a changed entry says updated_neighbour,
                    an unchanged one says matched
  timing-locked     the film does not shift: every cut, and every word outside the tweaked scenes, keeps its time; a
                    length change is absorbed inside the scene (its own animation), so nothing downstream moves
  seam-frames       render only: for each element at each touched cut, its box at -0.5 s and +0.5 s around the cut
                    is compared (normalised correlation, grey 48x48): a jump or pop in the hand-off fails
  untouched-scenes  render: frames at 25/50/75% of every scene not tweaked (away from touched seams) against the
                    last passed render; drafts: every untouched scene's new still against its previous still; mean
                    absolute difference at most TOLERANCE (0-255)
"""
import argparse
import json
import math
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("scene_tweak.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

FILM = None  # the film folder: every file read, written, copied or removed goes through safe_io under it
TOLERANCE = 3.0
SEAM_MIN_CORR = 0.5
SIDE = 48


def load(p, default=None):
    if not safe_io.exists(p, FILM):
        return default
    return safe_io.read_json(p, FILM)


def save(p, data):
    safe_io.write_json(p, data, FILM, indent=1)


def seams_of(cuts, scenes):
    out = set()
    for n in scenes:
        for i in (n - 1, n):
            if 0 < i < len(cuts) - 1:
                out.add(i)
    return sorted(out)


def prepare(film, scenes, stage="render"):
    """stage is where the tweak was asked for (drafts or render); both baselines are kept either way."""
    global FILM
    FILM = film = os.path.abspath(film)
    t = load(os.path.join(film, "timing.json"))
    if not t:
        sys.exit("timing.json is missing")
    cuts = t["cuts"]
    if not scenes or any(n < 1 or n > len(cuts) - 1 for n in scenes):
        sys.exit(f"scenes are 1 to {len(cuts) - 1}")
    base = {"stage": stage, "render": None, "stills": {}}
    passed = os.path.join(film, "renders", "last-passed.mp4")
    prev = os.path.join(film, "renders", "previous.mp4")
    safe_io.remove(prev, film)
    # a baseline counts only when it was made with the timing the film has now (a QA that failed after a timing change
    # leaves the last passed render on the old cuts: its scenes are not these scenes)
    same = lambda rec: rec is not None and [round(c, 3) for c in rec.get("cuts") or []] == [round(c, 3) for c in cuts]
    if os.path.isfile(passed) and same(load(os.path.join(film, "renders", "last-passed.json"))):
        safe_io.copy_into(passed, film, prev, film)
        base["render"] = prev
    bd = os.path.join(film, "qa", "tweak-baseline")
    safe_io.remove_tree(bd, film)
    drafts = load(os.path.join(film, "drafts", "drafts.json"), {}) or {}
    for s in (drafts.get("scenes", []) if same(drafts) else []):
        if s.get("file") and os.path.isfile(s["file"]):
            dst = os.path.join(bd, f"scene-{s['scene']:02d}.png")
            safe_io.copy_into(s["file"], film, dst, film)
            base["stills"][str(s["scene"])] = dst
    rec = {"scenes": sorted(scenes), "touched_cuts": seams_of(cuts, scenes), "cuts_before": cuts, "words_before": t.get("words", []),
           "seams_before": load(os.path.join(film, "seams.json")), "actions": {}, "baseline": base}
    save(os.path.join(film, "qa", "tweak.json"), rec)
    return rec


def validate_seams(seams, cuts):
    probs = []
    if not isinstance(seams, dict) or not isinstance(seams.get("seams"), list):
        return ["seams.json must be {\"seams\": [...]}"]
    have = set()
    for e in seams["seams"]:
        c = e.get("cut")
        if not isinstance(c, int) or not 0 < c < len(cuts) - 1:
            probs.append(f"seam cut {c!r} is not an inner cut")
            continue
        have.add(c)
        if abs(float(e.get("t", -1)) - cuts[c]) > 0.05:
            probs.append(f"seam {c}: t {e.get('t')} is not on its cut ({cuts[c]})")
        if not isinstance(e.get("elements"), list):
            probs.append(f"seam {c}: elements must be a list (empty when nothing is carried across)")
            continue
        for el in e["elements"]:
            b = el.get("box")
            if not (isinstance(el.get("name"), str) and isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b) and b[2] > 0 and b[3] > 0):
                probs.append(f"seam {c}: element {el.get('name')!r} needs a name and a box [x, y, w, h]")
    missing = [c for c in range(1, len(cuts) - 1) if c not in have]
    if missing:
        probs.append(f"no seams.json entry for cut(s) {missing}: every inner cut has one")
    return probs


def entry(seams, c):
    return next((e for e in (seams or {}).get("seams", []) if e.get("cut") == c), None)


def grab(src, t, crop=None, size=(SIDE, SIDE)):
    vf = (f"crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}," if crop else "") + f"scale={size[0]}:{size[1]},format=gray"
    seek = ["-ss", f"{max(0.0, t):.3f}"] if t is not None else []
    r = subprocess.run(["ffmpeg", "-v", "error", *seek, "-i", safe_io.check_input(src, FILM), "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-"],
                       capture_output=True, timeout=120)
    return r.stdout if len(r.stdout) == size[0] * size[1] else None


def corr(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va < 1e-6 or vb < 1e-6:
        return 1.0 if abs(ma - mb) < 8 else 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / math.sqrt(va * vb)


def mad(a, b):
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def timing_locked(rec, timing):
    cuts_b, cuts_a = rec["cuts_before"], timing["cuts"]
    scenes = rec["scenes"]
    probs = []
    if len(cuts_a) != len(cuts_b):
        return ["the number of scenes changed"]
    for i, (a, b) in enumerate(zip(cuts_b, cuts_a)):
        if abs(a - b) > 1e-3:
            probs.append(f"cut {i} moved {a} -> {b}: the tweaked scene absorbs a length change, every cut stays on its voiceover")
    spans = [(cuts_b[n - 1], cuts_b[n]) for n in scenes]
    inside = lambda t: any(s <= t < e for s, e in spans)
    after = {(w["line"], w["text"], round(w["start"], 3)) for w in timing.get("words", [])}
    for w in rec.get("words_before", []):
        if not inside(w["start"]) and (w["line"], w["text"], round(w["start"], 3)) not in after:
            probs.append(f"word '{w['text']}' (line {w['line']}) at {w['start']} moved: the scene must absorb its length change")
            break
    return probs


def untouched_render(film, rec, cuts):
    prev = (rec.get("baseline") or {}).get("render")
    mp4 = os.path.join(film, "renders", "video.mp4")
    if not prev or not os.path.isfile(prev):
        return True, "no render has passed QA yet: nothing to compare the untouched scenes with"
    moved = []
    near = [cuts[c] for c in rec["touched_cuts"]]
    for n in range(1, len(cuts)):
        if n in rec["scenes"]:
            continue
        s, e = cuts[n - 1], cuts[n]
        for t in (s + (e - s) * f for f in (0.25, 0.5, 0.75)):
            if any(abs(t - z) < 0.6 for z in near):
                continue
            a, b = grab(mp4, t, size=(96, 54)), grab(prev, t, size=(96, 54))
            if a is None or b is None:
                moved.append(f"scene {n} at {t:.2f}s could not be read")
            elif mad(a, b) > TOLERANCE:
                moved.append(f"scene {n} at {t:.2f}s differs by {mad(a, b):.1f} from the last passed render")
    return not moved, moved or f"unchanged within {TOLERANCE} of the last passed render"


def untouched_drafts(film, rec):
    stills = (rec.get("baseline") or {}).get("stills") or {}
    now = {str(s["scene"]): s.get("file") for s in (load(os.path.join(film, "drafts", "drafts.json"), {}) or {}).get("scenes", [])}
    moved, compared = [], 0
    for n, f in sorted(now.items(), key=lambda x: int(x[0])):
        if int(n) in rec["scenes"] or n not in stills:
            continue
        a, b = grab(f, None, size=(96, 54)) if f and os.path.isfile(f) else None, grab(stills[n], None, size=(96, 54))
        compared += 1
        if a is None or b is None:
            moved.append(f"scene {n}: still missing or unreadable")
        elif mad(a, b) > TOLERANCE:
            moved.append(f"scene {n} differs by {mad(a, b):.1f} from its previous draft")
    if not compared:
        return True, "no earlier draft stills: nothing to compare the untouched scenes with"
    return not moved, moved or f"{compared} untouched scene(s) unchanged within {TOLERANCE}"


def check(film, stage="render"):
    global FILM
    FILM = film = os.path.abspath(film)
    rec = load(os.path.join(film, "qa", "tweak.json"))
    if not rec:
        return {"tweak": None, "checks": [], "failed": []}
    timing = load(os.path.join(film, "timing.json"), {})
    cuts = timing.get("cuts", rec["cuts_before"])
    seams = load(os.path.join(film, "seams.json"))
    checks = []

    def chk(cid, ok, value):
        checks.append({"id": cid, "rule": "MO-1" if cid.startswith("seam") else "RP-2", "pass": bool(ok), "value": value})

    probs = validate_seams(seams, cuts) if seams is not None else ["seams.json is missing"]
    chk("seams-record", not probs, probs or "ok")
    acts, bad = {}, []
    for c in rec["touched_cuts"]:
        before, now_ = entry(rec.get("seams_before"), c), entry(seams, c)
        changed = json.dumps(before, sort_keys=True) != json.dumps(now_, sort_keys=True)
        a = rec.get("actions", {}).get(str(c))
        acts[str(c)] = {"action": a, "entry_changed": changed}
        if a not in ("matched", "updated_neighbour"):
            bad.append(f"cut {c}: no action recorded")
        elif changed and a == "matched":
            bad.append(f"cut {c}: the hand-off changed but the tweak says matched")
        elif not changed and a == "updated_neighbour":
            bad.append(f"cut {c}: says updated_neighbour but the hand-off entry is unchanged")
    chk("seam-actions", not bad, bad or acts)
    tl = timing_locked(rec, timing) if timing else ["timing.json is missing"]
    chk("timing-locked", not tl, tl or "every cut and word outside the tweak kept its time")
    if stage == "drafts":
        chk("untouched-scenes", *untouched_drafts(film, rec))
    else:
        mp4 = os.path.join(film, "renders", "video.mp4")
        if not os.path.isfile(mp4):
            chk("seam-frames", False, "renders/video.mp4 is missing")
        else:
            rows, low = [], []
            for c in rec["touched_cuts"]:
                for el in (entry(seams, c) or {}).get("elements", []):
                    x, y, w, h = (int(v) for v in el["box"])
                    pad_w, pad_h = int(w * 0.25), int(h * 0.25)
                    box = (max(0, x - pad_w), max(0, y - pad_h), w + 2 * pad_w, h + 2 * pad_h)
                    a, b = grab(mp4, cuts[c] - 0.5, box), grab(mp4, cuts[c] + 0.5, box)
                    r = round(corr(a, b), 3) if a and b else None
                    rows.append({"cut": c, "element": el["name"], "corr": r})
                    if r is None or r < SEAM_MIN_CORR:
                        low.append(f"cut {c} {el['name']}: {r}")
            chk("seam-frames", not low, rows or "no carried elements recorded")
        chk("untouched-scenes", *untouched_render(film, rec, cuts))
    failed = [c["id"] for c in checks if not c["pass"]]
    return {"tweak": {"scenes": rec["scenes"], "touched_cuts": rec["touched_cuts"], "actions": acts, "stage": stage},
            "checks": checks, "failed": failed}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=("prepare", "check", "clear"))
    ap.add_argument("--film", required=True)
    ap.add_argument("--scenes")
    ap.add_argument("--stage", choices=("drafts", "render"), default="render")
    a = ap.parse_args()
    global FILM
    film = FILM = os.path.abspath(a.film)
    if a.cmd == "prepare":
        print(json.dumps(prepare(film, [int(x) for x in (a.scenes or "").split(",") if x.strip()], a.stage), indent=1))
    elif a.cmd == "clear":
        safe_io.remove(os.path.join(film, "qa", "tweak.json"), film)
        print("{}")
    else:
        r = check(film, a.stage)
        print(json.dumps(r, indent=1))
        sys.exit(1 if r["failed"] else 0)


if __name__ == "__main__":
    main()
