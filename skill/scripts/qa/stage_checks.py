#!/usr/bin/env python3
"""Checks on the stage kit's marks in the motion trace (trace.mjs `stage`). Standard library.

  first-tap-opens-app  PS-3: before the first tap (qa-plan taps) the phone shows the generic home screen, and the app
                       is fully open 0.7 s after it. This is a state check, not a pixel check: it reads the uOpen of
                       the screen made by the stage kit's makePhoneScreen, so it proves the kit's screen was driven
                       that way, not what the frame looks like; the first tap strip is the look. A film with taps
                       whose phone is not that component fails.
  phone-floats         MO-7: while it is on screen the phone is never still for more than 0.5 s.
  stage-floor-depth    CO-10: every floor (a flat mesh lying near level, 8 units or more across) was placed by backdropDepth
                       from the stage kit, is at backdrop depth at every sample outside the scenery spans declared
                       to it, and no declared span holds a tap or a key moment (a prop is at work on screen there).
  tap-touches          MU-10: every tap timing.json declares (so its sound is in the bed) has a touch no more than 0.1 s from it
                       in `stage.touches`, the seconds at which the trace found a prop placed by the stage kit's
                       touchProp nearest its touch place (measured from the prop's traced position, not from the
                       declared times; only a prop that is visible, holds a visible mesh and touches inside the frame
                       counts), and every such touch has a declared tap. A touch drawn without touchProp is not seen,
                       so a film with declared taps and none of them fails. Taps keep 0.8 s or more between them (check-plan).

They bind every film but an older one. One thing makes a film older, in every mode: the job file's `older_film: true`,
which the caller passes in. The page's `stage.kit` is recorded for the reader and decides nothing, and neither does any
file in the film's folder. For an older film evaluate() returns the rows that do not pass as warnings that name what
the film lacks.

Usage: python3 stage_checks.py <trace.json> <qa-plan.json> [--older-film]   prints {"checks", "failed", "warnings"}; exit 1 on a failure.
run_qa.py calls evaluate() on the trace it has just made.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("stage_checks.py")

OPEN_LEAD_S = 0.1    # the app may begin to open this long before the planned tap time
OPENED_BY_S = 0.7    # and is fully open this long after it (the kit's open takes 0.47 s)
STILL_MAX_S = 0.5
SPAN_SLACK_S = 0.05  # a sample at a span's edge


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def floor_row(f, moments):
    """One floor's verdict: marked, at its own depth only inside a declared scenery span, no span over a tap."""
    scenery = [s for s in f.get("scenery") or [] if isinstance(s, list) and len(s) == 2 and all(number(v) for v in s)]
    inside = lambda a, b: any(s[0] - SPAN_SLACK_S <= a and b <= s[1] + SPAN_SLACK_S for s in scenery)
    stray = [s for s in f.get("true_depth_spans") or [] if not inside(s[0], s[1])]
    busy = [t for t in moments if any(s[0] <= t <= s[1] for s in scenery)]
    why = ("did not go through backdropDepth" if not f.get("backdrop") else
           f"keeps its own depth outside a declared scenery span: {stray[:5]}" if stray else
           f"a declared scenery span holds a tap or key moment at {busy[:5]} s" if busy else None)
    return {"name": f.get("name"), "backdrop": bool(f.get("backdrop")), "scenery": scenery,
            "true_depth_frac": f.get("true_depth_frac"), "problem": why}


TOUCH_TOL_S = 0.1
MAX_TOUCHES = 24  # house_sounds.MAX_TAPS


def rows(trace, plan, declared=None):
    """[{id, rule, pass, value, target}] for one cut's trace and qa-plan, whatever the film's kit. `declared` is the
    film seconds of timing.json "taps" (the taps whose sounds are in the bed), when the caller has them."""
    stage = trace.get("stage") or {}
    fps = trace.get("fps") or 30
    out = []
    taps = [t for t in plan.get("taps") or [] if number(t)]
    moments = taps + [k["t"] for k in plan.get("key_moments") or [] if isinstance(k, dict) and number(k.get("t"))]
    floors = [floor_row(f, moments) for f in stage.get("floors") or []]
    out.append({"id": "stage-floor-depth", "rule": "CO-10", "pass": not any(f["problem"] for f in floors),
                "value": floors or "no floor in the scene",
                "target": "every floor is placed by backdropDepth from the stage kit and sits at backdrop depth (it cannot cover a "
                          "prop) except inside a scenery span declared to it, and no such span holds a tap or key moment"})
    screens = stage.get("phone_screens") or []
    if taps and not screens:
        out.append({"id": "first-tap-opens-app", "rule": "PS-3", "pass": False, "value": "no stage-kit phone screen in the scene",
                    "target": "the phone's screen is the stage kit's makePhoneScreen"})
    elif taps:
        tap, found = min(taps), []
        for sc in screens:
            op = sc.get("open") or []
            before = [v for i, v in enumerate(op) if i / fps <= tap - OPEN_LEAD_S]
            after = [v for i, v in enumerate(op) if i / fps >= tap + OPENED_BY_S]
            found.append({"name": sc.get("name"), "first_tap_s": tap, "most_open_before": max(before, default=0.0),
                          "least_open_after": min(after, default=None)})
        ok = all(r["most_open_before"] <= 0.001 and r["least_open_after"] is not None and r["least_open_after"] >= 0.999 for r in found)
        out.append({"id": "first-tap-opens-app", "rule": "PS-3", "pass": ok, "value": found,
                    "target": f"the kit screen's state (not pixels): the generic home screen until {OPEN_LEAD_S} s before the first "
                              f"tap; the app fully open {OPENED_BY_S} s after it"})
    declared = [t for t in (declared or [])[:MAX_TOUCHES] if number(t)]
    touches = [t for t in (stage.get("touches") or [])[:MAX_TOUCHES] if number(t)]
    if declared or touches:
        near = lambda t, others: any(abs(t - x) <= TOUCH_TOL_S for x in others)
        value = {"declared_taps": declared, "traced_touches": touches,
                 "taps_without_a_touch": [t for t in declared if not near(t, touches)],
                 "touches_without_a_sound": [t for t in touches if not near(t, declared)]}
        out.append({"id": "tap-touches", "rule": "MU-10", "pass": not (value["taps_without_a_touch"] or value["touches_without_a_sound"]),
                    "value": value,
                    "target": f"every tap that plan.json lists under \"taps\" (so its sound is in the bed) has the prop the stage kit's "
                              f"touchProp places arriving at its touch place no more than {TOUCH_TOL_S} s from it in the trace, and every such "
                              "touch has a declared tap"})
    if screens:
        found = [{"name": sc.get("name"), "longest_still_s": round(float(sc.get("longest_still_s") or 0), 2)} for sc in screens]
        out.append({"id": "phone-floats", "rule": "MO-7", "pass": all(r["longest_still_s"] <= STILL_MAX_S for r in found), "value": found,
                    "target": f"on screen, the phone is never still for more than {STILL_MAX_S} s (gentleFloat)"})
    return out


def evaluate(trace, plan, older=False, hint="", declared=None):
    """(checks, warnings): the rows as checks; for an older film (`older`: the job file's `older_film: true`, passed in
    by the caller, never anything the traced page or the film's folder says) no check, and each row that does not pass
    as a warning naming what the film lacks. `hint` is added to each failing check's row as words only."""
    found = rows(trace, plan, declared)
    if not older:
        return [dict(r, hint=hint) if hint and not r["pass"] else r for r in found], []
    return [], [{"id": r["id"], "rule": r["rule"], "value": r["value"],
                 "note": "this is an older film, built before this rule, so this is a warning, not a failure: it lacks "
                         + r["target"]} for r in found if not r["pass"]]


def main():
    older = "--older-film" in sys.argv[1:]
    args = [x for x in sys.argv[1:] if x != "--older-film"]
    if len(args) != 2:
        sys.exit(__doc__)
    with open(args[0], encoding="utf-8") as fh:
        trace = json.load(fh)
    with open(args[1], encoding="utf-8") as fh:
        plan = json.load(fh)
    checks, warnings = evaluate(trace, plan, older)
    failed = [c["id"] for c in checks if not c["pass"]]
    print(json.dumps({"checks": checks, "failed": failed, "warnings": warnings}, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
