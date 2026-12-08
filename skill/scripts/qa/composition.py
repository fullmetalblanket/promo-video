#!/usr/bin/env python3
"""How long a film shows one small subject alone (house taste CL-3). Standard library.

lone_subject_runs() reads the layout rows run_qa.py measures on mask frames at each shot's contact time (visual.layout:
the x ranges of the objects above the caption band). A shot is a lone-subject shot when its frame holds exactly one
object narrower than LONE_FRAC of the frame width: a phone, or an item, with no prop, card, counter or callout beside
it. Consecutive lone-subject shots form a run, timed from the film's cuts; a run longer than LONE_RUN_S is reported.
run_qa.py reports it as a warning and never as a failure: one frame per shot cannot see a prop that comes and goes
inside the shot, and LONE_RUN_S is provisional (the approved films' longest phone-only run has not been measured; the
house taste gives about 6-8 s). Landscape only: a portrait shot is one stacked group whatever it holds.
"""
LONE_FRAC = 0.30
LONE_RUN_S = 8.0


def lone(row, width):
    objs = (row or {}).get("objects") or []
    return len(objs) == 1 and (objs[0][1] - objs[0][0]) < LONE_FRAC * width


def lone_subject_runs(cuts, times, rows, width, limit=LONE_RUN_S):
    """[{"from", "to", "seconds", "shots"}] for each run of lone-subject shots longer than `limit`. `cuts` are the
    film's cuts (0, ..., logo cut, end; the end card is left out), `rows` maps a contact time to its layout row."""
    shots = []
    for i in range(max(0, len(cuts) - 2)):
        t = next((t for t in times if cuts[i] <= t < cuts[i + 1]), None)
        shots.append(t is not None and lone(rows.get(t), width))
    out, start = [], None
    for i, alone in enumerate(shots + [False]):
        if alone and start is None:
            start = i
        elif not alone and start is not None:
            seconds = round(cuts[i] - cuts[start], 2)
            if seconds > limit:
                out.append({"from": cuts[start], "to": cuts[i], "seconds": seconds, "shots": list(range(start + 1, i + 1))})
            start = None
    return out
