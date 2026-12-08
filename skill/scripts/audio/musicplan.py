#!/usr/bin/env python3
"""Operator-supplied music: the bar-line edit and the cut snapping (standard library only).

The rule for an operator's track (MU-7): use the track as given, never
re-pitch or time-stretch it; edit it on bar lines so its own final downbeat lands on the logo cut;
keep the opening; join with a 40 ms equal-power crossfade just before a downbeat. This module
computes that edit and then moves each scene cut onto the track's beat grid in film time.

The edit keeps track [S0, J1) then [J2, end): S0 skips less than one bar of lead-in, J1 and J2 are
bar lines, and the final downbeat HIT (track time) lands on the logo cut LOGO (film time):
    (J1 - S0) + (HIT - J2) = LOGO
B, the part after the join, is the last `tail_bars` bars before HIT (about 10 bars holds a break and the
finale). With k = ceil((LOGO - HIT) / bar): J1 - J2 = k * bar and S0 = k * bar - (LOGO - HIT).
k < 0 drops bars from the middle (a long track); k > 0 repeats bars (a short track).

Usage:
  python3 musicplan.py snap --film <film dir> --grid <grid.json> [--tail-bars 10]
reads <film>/plan.json {"cuts": [0, ..., logo cut, end], "phrases": [{"line", "word", "at"}, ...]},
writes <film>/music-work/edit.json (the edit and the film beat grid) and rewrites plan.json with
each interior cut moved to the nearest bar line (else beat) within half a beat; the phrases of a
moved shot move with it. The edit
is anchored on the logo cut, which never moves, and neither does the cut before it: that last shot carries the name line,
which ends exactly stinger.NAME_HOLD_S ahead of the logo cut (SW-10). The previous cuts are kept in plan.json "cuts_before_snap".
  python3 musicplan.py edit --film <film dir> --grid <grid.json> [--tail-bars 10]
writes the same music-work/edit.json and leaves plan.json exactly as it is: no cut and no phrase moves, so the voice
and a built film's picture stay where they are ("without moving the VO"). Use it when a track is put under a film whose
voiceover is approved or whose cuts are built; music_bed.py file reads the same edit.json either way.

Since the end-card stinger (MU-5) the bed fades beneath the logo reveal, so the track's last downbeat, which falls on the logo
cut, is no longer heard. The edit is unchanged: it still ends the track on a bar line at the logo cut, which keeps the
fade inside the track's last bar and the beat grid the cuts snap to.
"""
import argparse
import json
import math
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("musicplan.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402


def edit_plan(bpm, phase, hit, logo, track_dur, beats_per_bar=4, tail_bars=10, xfade=0.040, pre=0.005):
    beat = 60.0 / bpm
    bar = beat * beats_per_bar
    if hit > track_dur + 1e-6:
        raise ValueError("final downbeat is after the end of the track")
    tail = tail_bars
    while tail > 1 and hit - tail * bar < phase:
        tail -= 1
    j2 = hit - tail * bar
    k = math.ceil((logo - hit) / bar - 1e-9)
    s0 = k * bar - (logo - hit)
    j1 = j2 + k * bar
    if k == 0:
        return {"bpm": bpm, "beat": beat, "bar": bar, "phase": phase, "hit": hit, "s0": round(hit - logo, 4),
                "j1": None, "j2": None, "join_film": None, "tail_bars": 0, "bars_moved": 0,
                "downbeat_film": logo, "xfade": xfade, "pre": pre}
    if j1 <= s0 + bar:
        raise ValueError("the edit leaves no opening: the film is too short for this track's ending")
    if j1 > hit:
        raise ValueError("the track is too short for this film: more than its ending would repeat; "
                         "use a longer track or a shorter film")
    join = j1 - s0
    return {"bpm": bpm, "beat": beat, "bar": bar, "phase": phase, "hit": hit, "s0": round(s0, 4),
            "j1": round(j1, 4), "j2": round(j2, 4), "join_film": round(join, 4), "tail_bars": tail,
            "bars_moved": -k, "downbeat_film": round(join + hit - j2, 4), "xfade": xfade, "pre": pre}


def film_to_track(plan, t):
    if plan["join_film"] is None or t < plan["join_film"]:
        return t + plan["s0"]
    return t - plan["join_film"] + plan["j2"]


def film_grid(plan, dur, beats_per_bar=4):
    """Beat and bar-line times in film seconds, from the track's own grid through the edit."""
    beat, phase = plan["beat"], plan["phase"]
    beats, bars = [], []
    segs = [(0.0, plan["join_film"] if plan["join_film"] is not None else dur, plan["s0"])]
    if plan["join_film"] is not None:
        segs.append((plan["join_film"], dur, plan["j2"] - plan["join_film"]))
    for a, b, off in segs:
        k0 = math.ceil((a + off - phase) / beat - 1e-9)
        k = k0
        while True:
            ft = phase + k * beat - off
            if ft > b + 1e-9 or ft > dur + 1e-9:
                break
            if ft >= a - 1e-9:
                beats.append(round(ft, 4))
                if k % beats_per_bar == 0:
                    bars.append(round(ft, 4))
            k += 1
    return sorted(set(beats)), sorted(set(bars))


def snap_cuts(cuts, beats, bars, beat, logo_index=None):
    """Move interior cuts onto the grid. Returns (new cuts, shifts, notes).

    A cut prefers the nearest bar line within half a beat, else the nearest beat within half a beat,
    and keeps every shot at least 1 s long; when no grid point qualifies it stays and the reason is
    noted. The phrases of a shot move with its cut (apply_shifts), so word-to-picture timing (PA-3)
    holds; narration.py refuses a plan whose phrases would then overlap.
    """
    if logo_index is None:
        logo_index = len(cuts) - 2
    new = list(cuts)
    shifts = [0.0] * len(cuts)
    notes = []
    half = beat / 2
    for i in range(1, len(cuts) - 1):
        if i == logo_index:
            continue
        if i == logo_index - 1:
            # the last shot holds the name line, which ends exactly stinger.NAME_HOLD_S before the anchored logo cut (SW-10)
            notes.append(f"cut {i} at {cuts[i]:.3f} s kept: its shot carries the name line and its hold to the logo cut (SW-10)")
            continue
        c = cuts[i]
        lo, hi = new[i - 1] + 1.0 - 1e-6, cuts[i + 1] - 1.0 + 1e-6
        cands = [b for b in bars if abs(b - c) <= half and lo <= b <= hi]
        if not cands:
            cands = [b for b in beats if abs(b - c) <= half and lo <= b <= hi]
        if cands:
            n = min(cands, key=lambda b: abs(b - c))
            new[i] = round(n, 4)
            shifts[i] = round(n - c, 4)
        else:
            notes.append(f"cut {i} at {c:.3f} s kept: no beat within {half:.3f} s that keeps both shots 1 s or longer")
    return new, shifts, notes


def apply_shifts(cuts, shifts, phrases):
    out = []
    for p in phrases:
        i = max(j for j in range(len(cuts) - 1) if cuts[j] <= p["at"])
        out.append({**p, "at": round(p["at"] + shifts[i], 4)})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("snap", "edit"):
        s = sub.add_parser(name)
        s.add_argument("--film", required=True)
        s.add_argument("--grid", required=True)
        s.add_argument("--tail-bars", type=int, default=10)
    a = ap.parse_args()
    film = os.path.abspath(a.film)
    g = safe_io.read_json(a.grid, film)
    pp = os.path.join(film, "plan.json")
    plan = safe_io.read_json(pp, film)
    cuts = plan["cuts"]
    logo, dur = cuts[-2], cuts[-1]
    ed = edit_plan(g["bpm"], g["phase"], g["final_downbeat"], logo, g["duration"], g.get("beats_per_bar", 4), a.tail_bars)
    beats, bars = film_grid(ed, dur, g.get("beats_per_bar", 4))
    if a.cmd == "edit":
        safe_io.write_json(os.path.join(film, "music-work", "edit.json"), {"edit": ed, "film_beats": beats, "film_bars": bars, "grid": g},
                           film, indent=1)
        print(json.dumps({"edit": ed, "cuts": cuts, "plan": "unchanged"}, indent=1))
        return
    src_cuts = plan.get("cuts_before_snap", cuts)
    src_phr = plan.get("phrases_before_snap", plan.get("phrases", []))
    new, shifts, notes = snap_cuts(src_cuts, beats, bars, ed["beat"])
    plan["cuts_before_snap"] = src_cuts
    plan["phrases_before_snap"] = src_phr
    plan["cuts"] = new
    plan["phrases"] = apply_shifts(src_cuts, shifts, src_phr)
    safe_io.write_json(os.path.join(film, "music-work", "edit.json"), {"edit": ed, "film_beats": beats, "film_bars": bars, "grid": g},
                       film, indent=1)
    safe_io.write_json(pp, plan, film, indent=1)
    print(json.dumps({"edit": ed, "cuts": new, "shifts": shifts, "notes": notes}, indent=1))


if __name__ == "__main__":
    main()
