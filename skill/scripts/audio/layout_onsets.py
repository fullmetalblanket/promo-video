#!/usr/bin/env python3
"""Re-lay plan.json's phrase onsets from the take, so no phrase overlaps the one before (VO-1, PA-2). Standard library
and ffmpeg.

Usage: python3 layout_onsets.py --film <film> --take <take.wav> [--max-s <seconds>] [--margin 0.05]

The script step lays out plan.json before any voice exists, from an estimate of how long each phrase runs; narration.py
then refuses a plan whose phrases overlap in the real take. This runs between the two:

1. The take's speech segments and the words on them are found exactly as narration.py finds them (its own
   speech_segments and fit), which gives each plan phrase's start in the take.
2. The take is one read that is never stretched, and narration.py places each phrase whole, so two phrases fit
   whenever their onsets are at least as far apart in the film as in the take. Each onset is moved later, only as far
   as needed, until it is that far (plus --margin) after the onset before it; later onsets keep their planned
   distance from the one moved. The first onset moves only if the take starts later than it. The film ends --end-hold
   seconds after the logo cut (default 6.95: the end card stays up for all of the end-card stinger, MU-5), whatever end the
   script step wrote; the logo cut keeps its distance from the first line that starts on or after it, and the hold is
   never given back to fit --max-s; the brand's close line (the script's last line) is placed 1.75 s past
   the logo cut, i.e. 1.80 s into the stinger (MU-5), wherever the script step put it, and the line ahead of it (the
   line naming the product, SW-10) is placed so the logo cut comes exactly 1.0 s after its speech in the take ends: the
   item holds, then the bumper fades in as the shot fades to black (a plan that put that line after the logo cut is not moved in its place). With --end-hold 0 the film's end keeps
   its distance from the last onset, or the take's own tail, as it did before the stinger, and that line its own place.
3. Every cut (and the plan's "key_moment", when it has one) moves with the phrases around it: the same shots, in the
   same order, each still holding its own words. A phrase with no pause before it in the take stays with the phrase
   before, as in narration.py.
4. With --max-s (the job's length cap), a plan that now runs past it gives the time back from the pauses that
   run past the take's own, each in proportion; when the take's own spacing does not fit, it exits 1 and says how
   long the take needs. It never drops, rewords or speeds up a line.

The report (JSON on the last line of stdout) gives the placed length against --max-s ("end_s", "max_s",
"headroom_s") and a per-shot table ("shots"). With --transcript (the whole-take transcript) the word at every split
point of the take is held against where the transcript hears it (a phrase's first word within 0.3 s), as in
narration.py.
3. Pauses within a line belong to the take: an onset inside a line is also moved earlier, until the pause before it
   exceeds the take's own pause there by 0.3 s at most (narration.py refuses a longer one). A longer hold is a
   gap between two lines, which this never shortens.

A plan that already fits is left as it is ({"changed": false}). Otherwise plan.json is rewritten with the new "at" and
"cuts", the script step's own values kept under "onsets_before_layout" and "cuts_before_layout", and "layout" saying
what moved. A later run (a re-voiced take) lays out from those kept values again, not from the gaps an earlier take
widened: the same take always gives the same plan, and a shorter take a shorter one. A plan edited
since (its onsets, cuts or key moment are no longer what the last layout wrote) is a new starting point. STORYBOARD.md's times are not rewritten: timing.json, which narration.py writes next, is the film's clock.
"""
import argparse
import bisect
import io
import json
import math
import os
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
import packs
import safe_io
import stinger
from narration import LINE_PAUSE_EXTRA_S, SR, WORD_TOL_S, fit, phrase_groups, segment_of, speech_segments, split_points, transcript_disagreement

MARGIN_S = 0.05
TAIL_S = 0.3  # narration.py keeps up to this much of the take after a phrase's last word


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def warp(anchors):
    """Piecewise-linear old time -> new time through (old, new) anchors, both rising."""
    xs = [a[0] for a in anchors]

    def f(t):
        i = min(max(bisect.bisect_right(xs, t) - 1, 0), len(anchors) - 2)
        (x0, y0), (x1, y1) = anchors[i], anchors[i + 1]
        return y0 + (y1 - y0) * (t - x0) / (x1 - x0)
    return f


def layout(plan, took, take_tail, max_s=None, margin=MARGIN_S, end_hold=None, spoke=None):
    """(the re-laid plan, a report). `took` holds, per plan phrase, its start in the take in seconds, or None for a
    phrase with no pause before it; `take_tail` is how long the take runs on from the last such start. The plan is
    returned unchanged when it already fits. With `end_hold` the film ends exactly that long past the logo cut, so that the
    end card stays up for the whole stinger (MU-5): the logo cut keeps its distance from the first line that starts on
    or after it, and that hold is never given back to fit `max_s`. `spoke` holds, per phrase with a start in `took`,
    how long its speech runs in the take (speaking_times): with it, the logo cut lands stinger.NAME_HOLD_S after the
    speech of the phrase ahead of the closing line, the line naming the product (SW-10), ends."""
    cuts, phrases = plan.get("cuts"), plan.get("phrases")
    if not (isinstance(cuts, list) and len(cuts) >= 2 and all(number(c) for c in cuts) and all(b > a for a, b in zip(cuts, cuts[1:]))):
        raise ValueError("plan.json cuts must be rising numbers")
    if not (isinstance(phrases, list) and phrases and all(isinstance(p, dict) and number(p.get("at")) for p in phrases)):
        raise ValueError("plan.json phrases must each have a number 'at'")
    now_at, now_cuts, key_moment = [float(p["at"]) for p in phrases], list(cuts), plan.get("key_moment")
    laid = plan.get("layout") if isinstance(plan.get("layout"), dict) else {}
    before = (plan.get("onsets_before_layout"), plan.get("cuts_before_layout"))
    untouched = laid.get("laid_onsets") == now_at and laid.get("laid_cuts") == now_cuts and laid.get("laid_key_moment") == key_moment
    if untouched and all(isinstance(x, list) and all(number(v) for v in x) for x in before) \
            and len(before[0]) == len(phrases) and len(before[1]) == len(cuts):
        # this plan is the last layout's own result (onsets, cuts and key moment as it wrote them): lay out again from
        # what the script step wrote, not from the gaps an earlier take widened, so the same take always gives the same
        # plan and a shorter take a shorter one. A plan edited since, in any of the three, is a new starting point
        at, cuts = [float(v) for v in before[0]], list(before[1])
        key_moment = laid.get("key_moment_before", key_moment)
    else:
        at = now_at
    if end_hold is not None:
        if len(cuts) < 3:
            raise ValueError("plan.json needs a logo cut before its end")
        cuts = cuts[:-1] + [round(cuts[-2] + end_hold, 2)]
    closing = None
    if end_hold is not None:
        # MU-5: the closing line (the script's last line) starts END_LINE_AFTER_LOGO_S past the logo cut, wherever the
        # script step put it; no earlier line is moved in its place
        lines = [p.get("line") for p in phrases]
        closing = lines.index(max(lines)) if all(number(n) for n in lines) else None
        if closing is not None:
            d = cuts[-2] + stinger.END_LINE_AFTER_LOGO_S - at[closing]
            at = at[:closing] + [v + d for v in at[closing:]]
    if any(b <= a for a, b in zip(at, at[1:])) or at[0] < 0 or at[-1] >= cuts[-1] or any(b <= a for a, b in zip(cuts, cuts[1:])):
        raise ValueError("plan.json phrase onsets must rise and sit inside the film")
    if len(took) != len(phrases) or took[0] is None:
        raise ValueError("the first phrase must start at the script's first word")
    idx = [i for i, t in enumerate(took) if t is not None]
    old, tk = [at[i] for i in idx], [took[i] for i in idx]
    floor = [max(tk[k] - tk[k - 1], 0.0) + margin for k in range(1, len(tk))]
    held = None
    if closing in idx[1:]:
        # the logo cut sits that long before the closing line, so the line before it starts earlier still
        k = idx.index(closing) - 1
        if old[k] < cuts[-2]:
            floor[k] = max(floor[k], stinger.END_LINE_AFTER_LOGO_S + margin)
            talk = spoke[idx[k]] if spoke is not None and idx[k] < len(spoke) and number(spoke[idx[k]]) else None
            if talk is not None:
                # SW-10: the item holds NAME_HOLD_S after the name line's speech ends, then the bumper fades in: the
                # gap to the closing line is exactly that, never more (a longer pause is not given) and never less
                held = k
                floor[k] = max(floor[k], talk + stinger.NAME_HOLD_S + stinger.END_LINE_AFTER_LOGO_S)
    tail_floor = take_tail + margin
    first = max(old[0], tk[0])
    gaps = [max(old[k] - old[k - 1], floor[k - 1]) for k in range(1, len(old))]
    # pauses within a line belong to the take, at most LINE_PAUSE_EXTRA_S longer: two onsets of the same line are
    # never further apart in the film than in the take plus that (narration.py refuses a longer pause)
    line_of = [phrases[i].get("line") for i in idx]
    for k in range(1, len(old)):
        if number(line_of[k]) and line_of[k] == line_of[k - 1]:
            gaps[k - 1] = max(floor[k - 1], min(gaps[k - 1], tk[k] - tk[k - 1] + LINE_PAUSE_EXTRA_S))
    if held is not None:
        gaps[held] = floor[held]
    tail = max(cuts[-1] - old[-1], tail_floor)
    if end_hold is not None:
        logo = float(cuts[-2])
        j = idx.index(closing) if closing in idx else min(bisect.bisect_left(old, logo), len(old) - 1)
        lead = old[j] - logo
        tail = end_hold - lead - sum(gaps[j:])
        if tail < tail_floor - 1e-9:
            raise ValueError(f"the closing line runs {tail_floor - tail:.2f} s past the end card's {end_hold:g} s hold: "
                             "start it sooner after the logo cut or shorten it")
        floor, tail_floor = floor[:j] + gaps[j:], tail
    squeezed = 0.0
    end = first + sum(gaps) + tail
    # the cap counts a film as stinger.counted_length does (check-plan uses the same function): the seconds the end card
    # only holds for the stinger are not counted, so a plan check-plan admits is never refused or squeezed here for them
    uncounted = max(0.0, min(end_hold, stinger.end_hold_s()) - stinger.END_CARD_OWN_S) if end_hold is not None else 0.0
    if max_s is not None and end - uncounted > max_s + 1e-9:
        spare = sum(g - f for g, f in zip(gaps, floor)) + (tail - tail_floor)
        over = end - uncounted - max_s
        if over > spare + 1e-9:
            raise ValueError(f"the take needs {end - uncounted - spare:.1f} s at its own spacing, past the {max_s:g} s cap: "
                             "shorten the script or raise length_s.max")
        keep = 1 - over / spare
        gaps = [f + (g - f) * keep for g, f in zip(gaps, floor)]
        tail = tail_floor + (tail - tail_floor) * keep
        squeezed = over
    new = [first]
    for g in gaps:
        new.append(new[-1] + g)
    end = round(new[-1] + tail, 2)
    new = [round(v, 2) for v in new]
    anchors = [(o, n) for o, n in zip(old, new)] + [(float(cuts[-1]), end)]
    if end_hold is not None:
        logo_at = round(new[j] - lead, 2)
        end = round(logo_at + end_hold, 2)
        anchors = sorted(set(anchors[:-1] + [(logo, logo_at), (float(cuts[-1]), end)]))
        if any(b[0] <= a[0] or b[1] <= a[1] for a, b in zip(anchors, anchors[1:])):
            raise ValueError("the logo cut cannot keep its place before the closing line: move the line or the cut in plan.json")
    if old[0] > 0:
        anchors.insert(0, (0.0, 0.0))
    f = warp(anchors)
    placed = dict(zip(idx, new))
    new_at = [placed.get(i, round(f(at[i]), 2)) for i in range(len(phrases))]
    new_cuts = [0 if c == 0 else round(f(c), 2) for c in cuts[:-1]] + [end]
    if all(abs(a - b) < 0.005 for a, b in zip(now_at, new_at)) and all(abs(a - b) < 0.005 for a, b in zip(now_cuts, new_cuts)):
        return plan, {"changed": False, "phrases": len(phrases), "end_s": now_cuts[-1]}
    out = dict(plan)
    out["onsets_before_layout"], out["cuts_before_layout"] = at, list(cuts)
    out["phrases"] = [dict(p, at=n) for p, n in zip(phrases, new_at)]
    out["cuts"] = new_cuts
    if number(key_moment):
        out["key_moment"] = round(f(key_moment), 2)
    moved = [i + 1 for i, n in enumerate(new_at) if abs(n - at[i]) >= 0.005]
    report = {"changed": True, "phrases": len(phrases), "moved_phrases": moved, "end_s": end, "was_end_s": now_cuts[-1],
              "squeezed_s": round(squeezed, 2), "margin_s": margin}
    out["layout"] = {"moved_phrases": moved, "planned_end_s": cuts[-1], "squeezed_s": report["squeezed_s"], "margin_s": margin,
                     "laid_onsets": new_at, "laid_cuts": new_cuts, "laid_key_moment": out.get("key_moment"),
                     "key_moment_before": key_moment if number(key_moment) else None}
    return out, report


def length_report(plan, max_s):
    """The placed length against --max-s (the job's length_s.max plus its 2 s of tail), and each shot's place:
    {"end_s", "max_s", "headroom_s", "shots": [{shot, from_s, to_s, seconds, phrases}]}. Negative headroom cannot happen here (layout() refuses it); little headroom means the next
    longer take will not fit."""
    cuts = plan["cuts"]
    shots = [{"shot": i + 1, "from_s": cuts[i], "to_s": cuts[i + 1], "seconds": round(cuts[i + 1] - cuts[i], 2),
              "phrases": sum(1 for p in plan["phrases"] if cuts[i] <= p["at"] < cuts[i + 1])} for i in range(len(cuts) - 1)]
    counted = round(stinger.counted_length(cuts), 2)
    return {"end_s": cuts[-1], "counted_s": counted, "max_s": max_s, "headroom_s": None if max_s is None else round(max_s - counted, 2),
            "shots": shots}


def take_starts(film, take, lines, phrases, segments=None, heard_words=None):
    """(each plan phrase's start in the take or None, the take's tail after the last start), read from the take the way
    narration.py reads it, and checked against the whole-take transcript's word times (`heard_words`) and `segments`
    when they are given."""
    with safe_io.private_dir("pv-lay-") as tmp:
        take48 = os.path.join(tmp, "take48.wav")
        with safe_io.tool_output(take48, tmp) as t:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe_io.check_input(take, film), "-ar", str(SR), "-ac", "1", "-c:a",
                            "pcm_s16le", t], check=True)
        with wave.open(io.BytesIO(safe_io.read_bytes(take48, tmp, 512 * safe_io.MB))) as w:
            dur = w.getnframes() / SR
        small = speech_segments(take48, tmp, dur)
    words, _, _, cuts, small = fit(lines, small, {}, heard_words)
    groups = dict(phrase_groups([(p.get("line"), p.get("word"), float(p["at"])) for p in phrases], words, cuts))
    by_at = {tgt: small[segment_of(cuts, k)][0] for k, tgt in groups.items()}
    why = (transcript_disagreement(words, [(k, small[segment_of(cuts, k)][0]) for k in groups], segments, heard_words=heard_words)
           or transcript_disagreement(words, split_points(cuts, small), segments, WORD_TOL_S, heard_words))
    if why:
        sys.exit(why)
    took = [by_at.get(float(p["at"])) for p in phrases]
    last = max(t for t in took if t is not None) if any(t is not None for t in took) else 0.0
    return took, min(dur, small[-1][1] + TAIL_S) - last, speaking_times(took, [small[i] for i in range(len(small)) if cuts[i + 1] > cuts[i]])


def speaking_times(took, segments):
    """Per phrase with a start in `took`, the seconds from that start to where the final speech segment that starts
    before the next such phrase (its words and any phrase grouped with it); None for the others."""
    starts = sorted(t for t in took if t is not None)
    out = []
    for t in took:
        if t is None:
            out.append(None)
            continue
        nxt = next((s for s in starts if s > t), math.inf)
        ends = [e for s, e in segments if t <= s < nxt]
        out.append(round(max(ends) - t, 3) if ends else None)
    return out


def only_end_hold(plan, hold):
    """(the plan with its film end moved out to the logo cut plus `hold`, a report). Nothing else changes: no onset and
    no other cut. For a voice placed before the end card's hold grew to the stinger's length (extend_end.py, which
    also lengthens the timing files and the narration by the same seconds of silence, with no second placement). The values earlier steps kept
    (the script's own cuts, the last layout's, the cuts before a snap) get the same end, so a later run starts from it.
    A plan that already holds that long is returned unchanged."""
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(number(c) for c in cuts) and all(b > a for a, b in zip(cuts, cuts[1:]))):
        raise ValueError("plan.json needs rising cuts with a logo cut before its end")
    end = round(cuts[-2] + hold, 2)
    if cuts[-1] >= end - 0.005:
        return plan, {"changed": False, "end_s": cuts[-1], "end_hold_s": round(cuts[-1] - cuts[-2], 2)}
    out = dict(plan, cuts=cuts[:-1] + [end])
    for key in ("cuts_before_layout", "cuts_before_snap"):
        if isinstance(out.get(key), list) and len(out[key]) == len(cuts) and number(out[key][-2]):
            out[key] = out[key][:-1] + [round(out[key][-2] + hold, 2)]
    laid = out.get("layout")
    if isinstance(laid, dict) and isinstance(laid.get("laid_cuts"), list) and len(laid["laid_cuts"]) == len(cuts):
        out["layout"] = dict(laid, laid_cuts=laid["laid_cuts"][:-1] + [end])
    return out, {"changed": True, "end_s": end, "was_end_s": cuts[-1], "end_hold_s": hold, "moved_phrases": [], "only": "the film's end"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--take", required=True, help="the raw take the audio step just voiced")
    ap.add_argument("--max-s", type=float, help="the longest the film may run (length_s.max plus its 2 s of tail)")
    ap.add_argument("--transcript", help="the whole-take transcript: the take's phrase starts are checked against it")
    ap.add_argument("--margin", type=float, default=MARGIN_S)
    ap.add_argument("--end-hold", type=float, default=None,
                    help="seconds between the logo cut and the film's end: the end card holds for the whole stinger (MU-5). "
                         "0 keeps the plan's own end (an approved film's plan, made before the stinger); the brand's "
                         "stinger hold when omitted")
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    if a.end_hold is None:
        a.end_hold = stinger.end_hold_s()
    film = os.path.abspath(a.film)
    pj = os.path.join(film, "plan.json")
    plan = safe_io.read_json(pj, film)
    lines = [x.strip() for x in safe_io.read_text(os.path.join(film, "user_script.txt"), film).split("\n\n") if x.strip()]
    phrases = plan.get("phrases") if isinstance(plan, dict) else None
    if not (isinstance(phrases, list) and phrases and all(isinstance(p, dict) and number(p.get("at")) for p in phrases)):
        sys.exit("cannot lay out plan.json from the take: plan.json phrases must each have a number 'at'")
    segments = heard_words = None
    if a.transcript and safe_io.exists(a.transcript, film):
        heard = safe_io.read_json(a.transcript, film)
        segments = heard.get("segments") if isinstance(heard, dict) else None
        heard_words = heard.get("words") if isinstance(heard, dict) else None
    took, tail, spoke = take_starts(film, a.take, lines, phrases, segments, heard_words)
    try:
        out, report = layout(plan, took, tail, a.max_s, a.margin, a.end_hold or None, spoke)
    except ValueError as e:
        sys.exit(f"cannot lay out plan.json from the take: {e}")
    if report["changed"]:
        safe_io.write_json(pj, out, film, indent=1)
    report.update(length_report(out, a.max_s))
    print(json.dumps(report))


if __name__ == "__main__":
    main()
