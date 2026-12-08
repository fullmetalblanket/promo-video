#!/usr/bin/env python3
"""Where the named objects of a film sit on each contact-sheet frame (CO-7), from the motion trace. Standard library.

The stage kit's markProp names an object (the phone, the item, a card, an icon group) and trace.mjs records the pixel
box its drawn meshes project to at every sample (`stage.props`). On every frame the caller names (run_qa.py: each
contact-sheet time, layout time and key moment):

  prop-margins  CO-7: each named object that is on screen sits at least EDGE_FRAC of the frame in from every edge
                (its width from the sides, its height from the top and bottom). One marked `bleed` (it is meant to run
                off the frame) is left alone, and so is one wholly off the frame at that time.
  prop-overlap  CO-7: no two named objects overlap by more than OVERLAP_FRAC of the smaller one's box, unless one names
                the other in its `over` list (the phone over the item it taps) or sits inside it (a chip on an item).

A film with no named object on any frame fails both "not measured": name the phone and the item at least. For an older
film (the job file's `older_film: true`, passed in by the caller) a row that does not pass is a warning.
"""
import array
import base64
import math

EDGE_FRAC = 0.03
OVERLAP_FRAC = 0.02
MAX_PROPS = 40
MAX_LISTED = 24
FIELDS = 5


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _rows(b64):
    try:
        a = array.array("f")
        a.frombytes(base64.b64decode(b64))
    except (TypeError, ValueError):
        return []
    return [a[i:i + FIELDS] for i in range(0, len(a) - FIELDS + 1, FIELDS)]


def props_of(trace):
    """[{name, over, bleed, inside, rows}] for the named objects the trace recorded."""
    out = []
    for p in ((trace.get("stage") or {}).get("props") or [])[:MAX_PROPS]:
        if isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("data"), str):
            out.append({"name": p["name"], "over": {str(x) for x in p.get("over") or []} if isinstance(p.get("over"), list) else set(),
                        "inside": {str(x) for x in p.get("inside") or []} if isinstance(p.get("inside"), list) else set(),
                        "bleed": p.get("bleed") is True, "rows": _rows(p["data"])})
    return out


def boxes_at(props, t, fps, w, h):
    """[(prop, [x0, y0, x1, y1])] for the named objects shown at `t` with any part inside the frame."""
    i, out = int(round(t * fps)), []
    for p in props:
        if 0 <= i < len(p["rows"]):
            x0, y0, x1, y1, shown = p["rows"][i]
            if shown > 0.5 and all(number(v) for v in (x0, y0, x1, y1)) and x1 > x0 and y1 > y0 and x1 > 0 and y1 > 0 and x0 < w and y0 < h:
                out.append((p, [x0, y0, x1, y1]))
    return out


def margins(box, w, h):
    return {"left": box[0], "top": box[1], "right": w - box[2], "bottom": h - box[3]}


def allowed(a, b):
    """Two named objects that may overlap: one names the other in `over`, or sits inside it."""
    return b["name"] in a["over"] or a["name"] in b["over"] or b["name"] in a["inside"] or a["name"] in b["inside"] or a["name"] == b["name"]


def rows(trace, times):
    """The prop-margins and prop-overlap rows for the frames at `times` (film seconds)."""
    fps, w, h = trace.get("fps") or 30, trace.get("width") or 1920, trace.get("height") or 1080
    props = props_of(trace)
    times = sorted({round(float(t), 3) for t in times if number(t)})
    need = {"left": EDGE_FRAC * w, "right": EDGE_FRAC * w, "top": EDGE_FRAC * h, "bottom": EDGE_FRAC * h}
    near, over, seen = [], [], 0
    for t in times:
        shown = boxes_at(props, t, fps, w, h)
        seen += len(shown)
        for p, box in shown:
            m = margins(box, w, h)
            short = {k: round(v) for k, v in m.items() if v < need[k] - 0.5}
            if short and not p["bleed"]:
                near.append({"t": t, "object": p["name"], "box": [round(v) for v in box], "margins_px": short})
        for k, (p, a) in enumerate(shown):
            for q, b in shown[k + 1:]:
                ix, iy = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
                if ix <= 0 or iy <= 0 or allowed(p, q):
                    continue
                share = ix * iy / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
                if share > OVERLAP_FRAC:
                    over.append({"t": t, "objects": [p["name"], q["name"]], "overlap_px": [round(ix), round(iy)],
                                 "share_of_smaller": round(share, 3)})
    edge_target = (f"at each frame of the contact sheet, every named object (stage kit markProp) is at least {EDGE_FRAC:.0%} of the frame "
                   f"in from every edge ({need['left']:.0f} px from the sides, {need['top']:.0f} px from the top and bottom at "
                   f"{w}x{h}), unless it is marked bleed")
    over_target = (f"at each frame of the contact sheet, no two named objects overlap by more than {OVERLAP_FRAC:.0%} of the smaller "
                   "one's box, unless one names the other in its markProp `over` list or sits inside it")
    if not props or not times or not seen:
        why = ("not measured: the film names no object with the stage kit's markProp (name the phone, the item and each "
               "graphic beside them)" if not props else "not measured: no frame time was given" if not times
               else "not measured: no named object is on screen at any of the frames")
        return [{"id": "prop-margins", "rule": "CO-7", "pass": False, "value": why, "target": edge_target},
                {"id": "prop-overlap", "rule": "CO-7", "pass": False, "value": why, "target": over_target}]
    count = {"frames": len(times), "objects": sorted({p["name"] for p in props})[:MAX_PROPS]}
    return [{"id": "prop-margins", "rule": "CO-7", "pass": not near, "value": near[:MAX_LISTED] or count, "target": edge_target},
            {"id": "prop-overlap", "rule": "CO-7", "pass": not over, "value": over[:MAX_LISTED] or count, "target": over_target}]


def evaluate(trace, times, older=False):
    """(checks, warnings): rows() as checks, or for an older film the rows that do not pass as warnings."""
    found = rows(trace, times)
    if not older:
        return found, []
    return [r for r in found if r["pass"]], [
        {"id": r["id"], "rule": r["rule"], "value": r["value"],
         "note": "this is an older film, built before this rule, so this is a warning, not a failure: it lacks " + r["target"]}
        for r in found if not r["pass"]]


def balance(rows_by_time, layout_times, sheet_times, width, frac):
    """(pass, value) for CO-1 on mask-frame layout rows (visual.layout): on every frame of `layout_times` and of
    `sheet_times` (the contact sheet's) that holds objects, the outer margins differ by at most `frac` of the width.
    A frame measured only because it is on the contact sheet says so (`from: "contact"`). No layout time planned fails
    "not planned"."""
    lim, lt = frac * width, sorted({t for t in layout_times if number(t)})
    if not lt:
        return False, "not planned"
    out = []
    for t in sorted(set(lt) | {t for t in sheet_times if number(t)}):
        r = rows_by_time.get(t)
        if r is None:
            return False, {"note": f"not measured: no mask frame at {t:g} s"}
        out.append(r if t in lt else dict(r, **{"from": "contact"}))
    bad = [x for x in out if x.get("objects") and abs(x["left_margin"] - x["right_margin"]) > lim]
    return not bad, out
