#!/usr/bin/env python3
"""The timing and motion rules read from the motion trace (trace.mjs), timing.json and qa-plan.json. Standard library.

  reveal-settle      PA-10: each qa-plan `reveals` row {object, line, words?} is settled on screen when its words end
                     (timing.json) and holds there, settled, at least 1.0 s, counted to the moment it leaves, moves or
                     the next word starts. PA-10 asks 1.0 to 1.5 s; holding longer is not a failure, since approved
                     films have held for roughly 1.9 s ahead of the following line (a reviewed reading, recorded in the plan).
  cause-effect       MO-9: each qa-plan `cause_effect` row {label, cause, effect} puts both on the same frame. A side is
                     {object, event, t} or {impact: i} (qa-plan impacts[i], whose sound MU-9 measures). The trace must
                     show a start, show or hide within one frame of t, and a settle at most CONFIRM_S before t and at
                     most one frame after it. Two sides that are the same thing (the same impact, the same object) fail.
  opener             PT-19: qa-plan `opener` {object}: the product arrives (it moves or comes on screen first), is
                     settled by 4 s and before the first word, and a qa-plan impact lands with it (within 0.3 s); a row
                     whose `kind` is ambience, music, a bed, a fade or a hand-off, or whose label starts with one of
                     those words, is not an impact.
  motion-exceptions  QA-9: qa-plan `motion_exceptions` rows {from, to, object, reason}; the valid ones exempt that traced
                     object (or "camera") in motion_trace.py, and the time they cost the motion gate (`excepted`: the
                     declared spans and the ones no measure covers any more because of them) is held to a tenth of the
                     film.
  an inner-fill row  a pack or feature module rule of type inner-fill, read from packs.rules() with no job, so it binds
                     any of the brand's films declaring the rule's windows or shows an overlay the stage kit's
                     frameInItem placed. The caller also names the rules the job's active modules hold (`required`):
                     for those, a film with no plan_key fails "not planned". The plan_key is a list of windows
                     {from, to, border}, or {"none": reason} for a film that shows no such overlay (a passing row and a
                     warning naming the reason), which only a film whose rule is held by no module the job or the
                     feature data turns on may say (`firm`: the rules held for some reason other than silent
                     feature data); a film of such a module with no overlay switches the module off through the job's
                     features.off and gives a reason. In each window, on every sample the overlay is shown (opacity over
                     SHOW_MIN), it covers min_cover or more of the item's face within the border without crossing the
                     item's edge, and outside the opening and closing FADE_S of the window it is at FULL_OPACITY. A
                     border past max_border, a window lacking any framed overlay ("not measured"), more than MAX_ROWS windows,
                     overlapping windows and a framed overlay shown outside every valid window fail.
  a closing-staging  a story rule of type closing-staging (stories whose close is staged item-and-screen; the caller
  row                passes the job's): halfway through the name line (in timing.json, the line ahead of the close) the
                     item's face (stage.faces: an item frameInItem framed or markItemFace marked) and a phone screen
                     open to at least OPEN_MIN (stage.phone_screens) are each wholly in the frame, do not overlap, and
                     each spans min_width or more of the width of the frame, or min_height of its height when the rule
                     gives one; in a landscape cut the phone sits to the item's right (CO-4). Either mark missing fails
                     "not measured".
  a section-gap row  a pack rule of type section-gap, on timing.json and the script's paragraph count (section_gaps;
                     audio_check.py writes the row): each gap between two spoken script paragraphs (timing.json lines,
                     each a section of the film), measured from one line's final word to the first word of the line
                     after it, never exceeds max_s; a gap under min_s is a warning, never a failure. Pauses within a single line
                     fall inside one beat and are not measured, and any line beginning at the logo cut or later (the
                     close on the end card) is exempt. No words, no logo cut, lines that are not the paragraphs 1 to n, or no
                     gap measured in a script of two or more paragraphs fails "not measured"; a line that starts
                     before the line above it ends fails. audio_check.py passes each gap as it is heard in the placed
                     narration (voice_gaps.py), so the row measures the sound, not the placement's own word times.

A traced object a row names must be drawn (the trace's `drawn`: it or something it carries is a mesh, sprite, line or
points) and must move or change visibility in the trace. Settled: visible, inside the frame and moving under SETTLE_V
units/s, SETTLE_W rad/s and SETTLE_W of scale per second (above the gentle float and a hold's drift, which never stop).
A film binds PA-10, MO-9 and PT-19 by declaring their key ([] declares none); without it the rule's row is a warning
that says so. For an older film (the job file's `older_film: true`, passed in by the caller) every row that does not
pass is a warning.
"""
import array
import base64
import math
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SETTLE_V, SETTLE_W, SETTLE_RUN_S = 0.2, 0.25, 0.3
REVEAL_HOLD_MIN_S = 1.0      # PA-10
OPENER_MAX_S = 4.0           # PT-19
LEAD_TOL_S = 0.1             # settled this long after the first word at the latest
LAND_S = 0.3                 # the impact that lands it, this near the settle
EVENT_V, EVENT_W, CONFIRM_S = 0.1, 0.15, 0.2   # MO-9: how far before its declared time a traced settle may come
EDGE_TOL = 0.002             # inner-fill: how far past the item's edge counts as passing it
SHOW_MIN, FULL_OPACITY, FADE_S, WINDOW_MIN_S = 0.05, 0.95, 0.5, 1.0
EXCEPTIONS_MAX, EXCEPTION_MAX_S = 4, 4.0       # QA-9
MAX_ROWS = 40
OBJ_FIELDS, FRAME_FIELDS = 13, 5
NOT_AN_IMPACT_KINDS = ("ambience", "ambient", "music", "bed", "fade", "hand-off", "handoff")
NOT_AN_IMPACT = re.compile(r"\s*(ambien(ce|t)|music|bed|fade[sd]?|hand-?off)\b", re.I)


def number(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, int):
        return abs(v) <= 10 ** 9
    return math.isfinite(v) and abs(v) <= 1e9


def name_of(v):
    return v[:60] if isinstance(v, str) else repr(v)[:60]


def floats(b64, width):
    """Rows of `width` float32s from the trace's base64 field."""
    a = array.array("f")
    a.frombytes(base64.b64decode(b64))
    if sys.byteorder != "little":
        a.byteswap()
    return [a[i:i + width] for i in range(0, len(a) - width + 1, width)]


class Track:
    """One traced object: per sample whether it is on screen (visible and inside the frame) and how fast it moves."""

    def __init__(self, trace, obj):
        self.fps = trace.get("fps") or 30
        rows = floats(obj["data"], OBJ_FIELDS)
        w, h = trace.get("width") or 1920, trace.get("height") or 1080
        self.visible = [r[12] > 0.5 for r in rows]
        self.on = [r[12] > 0.5 and 0 <= r[10] <= w and 0 <= r[11] <= h for r in rows]
        self.speed = [(0.0, 0.0, 0.0)] + [motion(a, b, self.fps) for a, b in zip(rows, rows[1:])]
        self.n = len(rows)

    def settled(self, i):
        v, w, s = self.speed[i]
        return self.on[i] and v <= SETTLE_V and w <= SETTLE_W and s <= SETTLE_W

    def moving(self, i):
        v, w, s = self.speed[i]
        return v > EVENT_V or w > EVENT_W or s > EVENT_W

    def active(self):
        return any(self.moving(i) for i in range(1, self.n)) or len(set(self.visible)) > 1

    def index(self, t):
        return max(0, min(self.n - 1, int(math.ceil(t * self.fps - 1e-6))))


def motion(a, b, fps):
    """(units/s, rad/s, scale change per s) from one sample to the next."""
    v = math.dist(a[0:3], b[0:3]) * fps
    na = math.sqrt(sum(x * x for x in a[3:7])) * math.sqrt(sum(x * x for x in b[3:7])) or 1e-12
    w = 2 * math.acos(min(1.0, abs(sum(x * y for x, y in zip(a[3:7], b[3:7]))) / na)) * fps
    s = max(abs(math.log(max(abs(b[k]), 1e-6)) - math.log(max(abs(a[k]), 1e-6))) for k in (7, 8, 9)) * fps
    return v, w, s


def tracks(trace):
    """{name: traced object} for every traced object; a name given twice is kept once, the first."""
    out = {}
    for o in trace.get("objects") or []:
        if isinstance(o, dict) and isinstance(o.get("name"), str) and o["name"] not in out:
            out[o["name"]] = o
    return out


def track(trace, objs, name):
    """(Track or None, why not). The object must be drawn and must move or show in the trace."""
    if not isinstance(name, str) or not name:
        return None, "the row names no traced object (object: the name the film gives it)"
    if name not in objs:
        return None, f"not measured: the trace has no object named {name_of(name)!r} (name it in src/film.js; the trace keeps only objects that move)"
    if objs[name].get("drawn") is not True:
        return None, f"not measured: {name_of(name)!r} draws nothing (it holds no mesh, sprite, line or points)"
    tr = Track(trace, objs[name])
    if not tr.active():
        return None, f"not measured: {name_of(name)!r} never moves or changes visibility in the trace"
    return tr, None


def words_of(T):
    ws = [w for w in (T.get("words") if isinstance(T, dict) else None) or []
          if isinstance(w, dict) and all(number(w.get(k)) for k in ("line", "start", "end"))]
    return sorted(ws, key=lambda w: w["start"])


def phrase(words, line, span):
    """(the words of `line` in `span` [first, last] (0-based, inclusive; the whole line when None), None) or (None, why)."""
    own = [w for w in words if w["line"] == line]
    if not own:
        return None, f"timing.json has no line {line!r}"
    if span is None:
        return own, None
    if not (isinstance(span, list) and len(span) == 2 and all(type(x) is int for x in span) and 0 <= span[0] <= span[1] < len(own)):
        return None, f"words must be [first, last], word indexes 0 to {len(own) - 1} of line {line}"
    return own[span[0]:span[1] + 1], None


def text_of(ws):
    return " ".join(str(w.get("text", "")) for w in ws)[:120]


# ---------------------------------------------------------------- section gaps

def section_gaps(T, max_s, min_s, paragraphs, heard=None):
    """A section-gap rule on timing.json `T` for a script of `paragraphs` paragraphs: (pass, value, short), value {gaps,
    over, under} with one {from_line, to_line, gap_s} per measured gap, and short the gaps under min_s (warnings).
    timing.json's `line` numbers must be the paragraphs, 1 to `paragraphs`, each line's words ending before the next
    line's begin; a line beginning at the logo cut or later (the second-to-last cut) is the end card's and exempt. A
    script of two or more paragraphs with no gap measured fails "not measured", so the row never passes empty.
    `heard` is {(from_line, to_line): seconds}, each gap as it is heard in the placed narration (voice_gaps.measure):
    with it a gap's `gap_s` is the heard one (`measured_on: "audio"`, the words' own gap beside it as `words_gap_s`);
    a gap it lacks (two lines placed as one phrase, their pause the take's own) keeps the words' gap, marked
    `measured_on: "words"`. Without it the gaps are timing.json's words'."""
    bad = lambda why: (False, {"note": f"not measured: {why}"}, [])  # noqa: E731
    words = [w for w in T.get("words") or [] if isinstance(w, dict) and all(number(w.get(k)) for k in ("line", "start", "end"))]
    cuts = T.get("cuts") if isinstance(T.get("cuts"), list) else []
    if len(cuts) < 3 or not number(cuts[-2]) or not words:
        return bad("timing.json needs its words and a logo cut")
    if not (type(paragraphs) is int and paragraphs >= 1):
        return bad("the script's paragraphs could not be counted (user_script.txt)")
    logo, spans = cuts[-2], {}
    for w in words:
        s = spans.setdefault(w["line"], [w["start"], w["end"]])
        s[0], s[1] = min(s[0], w["start"]), max(s[1], w["end"])
    lines = sorted(spans)
    if lines != list(range(1, paragraphs + 1)):
        return bad(f"timing.json's lines are {len(lines)} ({', '.join(f'{x:g}' for x in lines[:12])}), and the script has "
                   f"{paragraphs} paragraphs, numbered 1 to {paragraphs}")
    overlap = [{"from_line": a, "to_line": b, "gap_s": round(spans[b][0] - spans[a][1], 3)}
               for a, b in zip(lines, lines[1:]) if spans[b][0] < spans[a][1]]
    gaps = [{"from_line": a, "to_line": b, "gap_s": round(spans[b][0] - spans[a][1], 3)}
            for a, b in zip(lines, lines[1:]) if spans[b][0] < logo]
    if overlap:
        return False, {"gaps": gaps, "overlap": overlap, "note": "a line starts before the line above it ends"}, []
    if paragraphs >= 2 and not gaps:
        return bad(f"no line but the first starts before the logo cut ({logo:g} s)")
    if heard is not None:
        on_audio = lambda g: number(heard.get((g["from_line"], g["to_line"])))  # noqa: E731
        gaps = [{"from_line": g["from_line"], "to_line": g["to_line"], "gap_s": round(heard[(g["from_line"], g["to_line"])], 3),
                 "words_gap_s": g["gap_s"], "measured_on": "audio"} if on_audio(g) else dict(g, measured_on="words") for g in gaps]
    over = [g for g in gaps if g["gap_s"] > max_s + 1e-6]
    under = [g for g in gaps if g["gap_s"] < min_s - 1e-6]
    return not over, {"gaps": gaps, "over": over, "under": under}, under


def section_gap_target(max_s, min_s):
    return (f"no gap between one spoken line ending and the next beginning longer than {max_s:g} s (under {min_s:g} s "
            "is a warning), heard in the placed narration; pauses within a line (line-pauses holds them) and the close on "
            "the end card do not count")


# ---------------------------------------------------------------- PA-10

def reveal_row(trace, objs, words, r):
    if not (isinstance(r, dict) and number(r.get("line"))):
        return {"problem": "each reveal is {object, line, words?}"}
    obj = name_of(r.get("object"))
    ws, why = phrase(words, r["line"], r.get("words"))
    if why:
        return {"object": obj, "problem": why}
    end = ws[-1]["end"]
    nxt = next((w["start"] for w in words if w["start"] > ws[-1]["start"]), None)
    tr, why = track(trace, objs, r.get("object"))
    out = {"object": obj, "words": text_of(ws), "words_end": round(end, 2), "next_word": None if nxt is None else round(nxt, 2)}
    if why:
        return dict(out, problem=why)
    i = tr.index(end)
    if not tr.settled(i):
        return dict(out, hold_s=0.0, problem="not settled on screen when its words end")
    j = i
    while j < tr.n and tr.settled(j) and (nxt is None or j / tr.fps < nxt):
        j += 1
    hold = round(j / tr.fps - end, 2)
    why = f"holds {hold} s after its words, under {REVEAL_HOLD_MIN_S:g} s" if hold < REVEAL_HOLD_MIN_S - 0.5 / tr.fps else None
    return dict(out, hold_s=hold, problem=why)


# ---------------------------------------------------------------- MO-9

def event_times(tr, event, t):
    """Frames, as seconds, where the trace shows `event` for a declared time t: a settle from CONFIRM_S before t to
    one frame after it, any other event within one frame of t."""
    one = 1 / tr.fps
    lo, hi = (t - CONFIRM_S, t + one) if event == "settle" else (t - one, t + one)
    run = int(round(SETTLE_RUN_S * tr.fps))
    out = []
    for f in range(max(1, int(math.ceil(lo * tr.fps - 1e-6))), min(tr.n - 1, int(math.floor(hi * tr.fps + 1e-6))) + 1):
        if event == "settle":
            hit = tr.moving(f - 1) and tr.visible[f] and all(not tr.moving(k) for k in range(f, min(tr.n, f + run)))
        elif event == "start":
            hit = tr.visible[f] and not tr.moving(f - 1) and tr.moving(f)
        elif event == "show":
            hit = tr.visible[f] and not tr.visible[f - 1]
        else:
            hit = tr.visible[f - 1] and not tr.visible[f]
        if hit:
            out.append(round(f / tr.fps, 3))
    return out


def side(trace, objs, plan, s):
    """(seconds, what was traced, why not)."""
    if isinstance(s, dict) and set(s) == {"impact"}:
        imps = plan.get("impacts") if isinstance(plan.get("impacts"), list) else []
        i = s["impact"]
        if type(i) is int and 0 <= i < len(imps) and isinstance(imps[i], dict) and number(imps[i].get("t")):
            return imps[i]["t"], f"impact {i} ({str(imps[i].get('label', ''))[:60]})", None
        return None, None, f"impact {name_of(i)} is not a qa-plan impacts row with a time"
    if not (isinstance(s, dict) and set(s) == {"object", "event", "t"} and s["event"] in ("settle", "start", "show", "hide")
            and number(s["t"])):
        return None, None, "a side is {object, event: settle, start, show or hide, t} or {impact: index}"
    tr, why = track(trace, objs, s["object"])
    if why:
        return None, None, why
    seen = event_times(tr, s["event"], s["t"])
    if not seen:
        where = (f"from {CONFIRM_S:g} s before to one frame after {s['t']:g} s" if s["event"] == "settle"
                 else f"within one frame of {s['t']:g} s")
        return None, None, f"{name_of(s['object'])}: the trace shows no {s['event']} {where}"
    return s["t"], f"{name_of(s['object'])} {s['event']} (traced at {seen[:3]})", None


def same_thing(a, b):
    if not (isinstance(a, dict) and isinstance(b, dict)):
        return False
    if "impact" in a and "impact" in b:
        return a.get("impact") == b.get("impact")
    return "object" in a and a.get("object") == b.get("object")


def cause_effect_row(trace, objs, plan, r):
    if not (isinstance(r, dict) and isinstance(r.get("cause"), dict) and isinstance(r.get("effect"), dict)):
        return {"problem": "each row is {label, cause, effect}"}
    fps = trace.get("fps") or 30
    out = {"label": str(r.get("label", ""))[:80]}
    if same_thing(r["cause"], r["effect"]):
        return dict(out, problem="the cause and the effect are the same thing: name two")
    got = {}
    for k in ("cause", "effect"):
        t, what, why = side(trace, objs, plan, r.get(k))
        if why:
            return dict(out, problem=f"{k}: {why}")
        got[k] = t
        out[k] = what
    fc, fe = round(got["cause"] * fps), round(got["effect"] * fps)
    out["frames"] = [fc, fe]
    return dict(out, problem=None if fc == fe else f"{abs(fc - fe)} frame(s) apart")


# ---------------------------------------------------------------- PT-19

def landing(x):
    """A qa-plan impacts row that can land the product: a time, a kind that is not NOT_AN_IMPACT_KINDS and a label whose
    first word is none of those."""
    return (isinstance(x, dict) and number(x.get("t")) and str(x.get("kind", "")).strip().lower() not in NOT_AN_IMPACT_KINDS
            and not NOT_AN_IMPACT.match(str(x.get("label", ""))))


def opener_row(trace, objs, plan, words):
    op = plan.get("opener")
    target = (f"the product arrives (it moves or comes on screen first), is settled by {OPENER_MAX_S:g} s and before the "
              f"first word, and a qa-plan impact (its designed sound, MU-9; no ambience, music, bed, fade or hand-off row) "
              f"lands with it, within {LAND_S:g} s of the settle")
    row = {"id": "opener", "rule": "PT-19", "target": target}
    if not isinstance(op, dict):
        return dict(row, pass_=False, value="opener must be {object}")
    tr, why = track(trace, objs, op.get("object"))
    if why:
        return dict(row, pass_=False, value=why)
    first = words[0]["start"] if words else None
    probe = tr.index(first) if first is not None else min(tr.n - 1, int(OPENER_MAX_S * tr.fps))
    i = probe
    while i < tr.n and not tr.settled(i):
        i += 1
    while i > 0 and tr.settled(i - 1):
        i -= 1
    settle = None if i >= tr.n else round(i / tr.fps, 2)
    problems = []
    if settle is None:
        problems.append("never settles on screen")
    elif i == 0:
        problems.append("on screen and still from the first frame: the opening is the product, not what it answers")
    else:
        if settle > OPENER_MAX_S:
            problems.append(f"settles at {settle} s, after {OPENER_MAX_S:g} s")
        if first is not None and settle > first + LEAD_TOL_S:
            problems.append(f"settles at {settle} s, after the first word at {round(first, 2)} s")
        imps = plan.get("impacts") if isinstance(plan.get("impacts"), list) else []
        if not any(landing(x) and abs(x["t"] - settle) <= LAND_S for x in imps):
            problems.append(f"no qa-plan impact within {LAND_S:g} s of its settle")
    return dict(row, pass_=not problems, value={"object": name_of(op.get("object")), "settled_s": settle,
                                               "first_word_s": None if first is None else round(first, 2), "problems": problems})


# ---------------------------------------------------------------- QA-9

def exception_windows(plan, dur, names=None):
    """(the valid qa-plan motion_exceptions rows as {from, to, object, reason}, problems). A row is valid with from < to
    inside the film, at most EXCEPTION_MAX_S long, a traced object (one of `names` when given, or "camera") and a reason
    of three or more real words; at most EXCEPTIONS_MAX rows, a tenth of the film together. Only the valid rows exempt anything
    in the motion gate."""
    import packs
    rows = plan.get("motion_exceptions") if isinstance(plan, dict) else None
    if rows is None:
        return [], []
    if not isinstance(rows, list):
        return [], ["motion_exceptions has to be a list of {from, to, object, reason}"]
    ok, probs, total = [], [], 0.0
    for k, r in enumerate(rows):
        at = f"row {k + 1}"
        if k >= EXCEPTIONS_MAX:
            probs.append(f"{at}: at most {EXCEPTIONS_MAX} rows")
            continue
        if not (isinstance(r, dict) and number(r.get("from")) and number(r.get("to")) and 0 <= r["from"] < r["to"]
                and (dur is None or r["to"] <= dur + 1e-6)):
            probs.append(f"{at}: from and to are seconds inside the film, from before to")
            continue
        if r["to"] - r["from"] > EXCEPTION_MAX_S + 1e-9:
            probs.append(f"{at}: {r['to'] - r['from']:.2f} s, over {EXCEPTION_MAX_S:g} s")
            continue
        obj = r.get("object")
        if not (isinstance(obj, str) and obj and len(obj) <= 80 and (obj == "camera" or names is None or obj in names)):
            probs.append(f"{at}: object names the one traced object it exempts (or \"camera\"); {name_of(obj)!r} is not one")
            continue
        if not packs.stated_reason(r.get("reason")) or len(str(r.get("reason"))) > 200:
            probs.append(f"{at}: the reason must explain itself in three real words or more (one line, at most 200 characters)")
            continue
        if dur is not None and total + r["to"] - r["from"] > dur / 10 + 1e-9:
            probs.append(f"{at}: the windows together pass a tenth of the film")
            continue
        total += r["to"] - r["from"]
        ok.append({"from": r["from"], "to": r["to"], "object": obj, "reason": r["reason"]})
    return ok, probs


def exceptions_row(plan, dur, names, excepted):
    ok, probs = exception_windows(plan, dur, names)
    if excepted is not None and dur:
        cost = excepted.get("seconds") or 0
        if cost > dur / 10 + 1e-9:
            probs.append(f"the windows cost the motion gate {cost:g} s (declared and the spans no 2 s measure covers any "
                         f"more: {excepted.get('spans', [])[:10]}), over a tenth of the film ({dur / 10:.2f} s)")
    return {"id": "motion-exceptions", "rule": "QA-9", "pass": not probs,
            "value": {"windows": ok, "excepted": excepted, "problems": probs},
            "target": f"at most {EXCEPTIONS_MAX} windows of {EXCEPTION_MAX_S:g} s or less, each exempting one traced object "
                      "with its reason; what they cost the motion gate, counted with the spans no measure covers any "
                      "more, is a tenth of the film at most"}


# ---------------------------------------------------------------- inner fill

def frame_marks(trace):
    """[{name, border, size, rows}] for each overlay frameInItem placed (trace stage.frames)."""
    out = []
    for m in ((trace.get("stage") or {}).get("frames") or [])[:20]:
        if isinstance(m, dict) and isinstance(m.get("data"), str):
            out.append({"name": name_of(m.get("name")), "item": name_of(m.get("item")), "border": m.get("border"),
                        "size": m.get("size"), "rows": floats(m["data"], FRAME_FIELDS)})
    return out


def inner_box(mark, b):
    size = mark["size"] if isinstance(mark["size"], list) and len(mark["size"]) == 2 and all(number(x) and x > 0 for x in mark["size"]) else None
    if size is None:
        return None
    side = min(size) * b
    ix0, iy0 = side / size[0], side / size[1]
    return (ix0, iy0, 1 - ix0, 1 - iy0)


def shown(mark, fps, lo=-math.inf, hi=math.inf):
    """[(t, row)] for each sample of `mark` in [lo, hi] where it is shown (opacity over SHOW_MIN)."""
    return [(i / fps, r) for i, r in enumerate(mark["rows"]) if r[4] > SHOW_MIN and lo - 1e-6 <= i / fps <= hi + 1e-6]


def window_problems(marks, w, p, fps):
    """(the overlays measured, the least cover, problems) for one valid window."""
    lo, hi = w["from"], w["to"]
    mine = [m for m in marks if shown(m, fps, lo, hi)]
    if not mine:
        return [], None, ["not measured: no overlay framed by the stage kit's frameInItem is shown in this window"]
    probs, covers = [], []
    for m in mine:
        inner = inner_box(m, w["border"])
        if not (number(m["border"]) and abs(m["border"] - w["border"]) <= 1e-4) or inner is None:
            probs.append(f"{m['name']}: framed with border {name_of(m['border'])}, the plan declares {w['border']:g}")
            continue
        area = max(1e-9, (inner[2] - inner[0]) * (inner[3] - inner[1]))
        low, past = [], []
        for t, r in shown(m, fps, lo, hi):
            cw = max(0.0, min(r[2], inner[2]) - max(r[0], inner[0]))
            ch = max(0.0, min(r[3], inner[3]) - max(r[1], inner[1]))
            c = cw * ch / area
            covers.append(c)
            if c < p["min_cover"]:
                low.append(round(t, 2))
            if r[0] < -EDGE_TOL or r[1] < -EDGE_TOL or r[2] > 1 + EDGE_TOL or r[3] > 1 + EDGE_TOL:
                past.append(round(t, 2))
        if past:
            probs.append(f"{m['name']}: passes the item's edge at {past[:3]} s")
        if low:
            probs.append(f"{m['name']}: covers {min(covers):.1%} of the face within the border (at {low[:3]} s), under {p['min_cover']:.0%}")
    faint = [round(i / fps, 2) for i in range(int(math.ceil((lo + FADE_S) * fps - 1e-6)), int(math.floor((hi - FADE_S) * fps + 1e-6)) + 1)
             if max((m["rows"][i][4] for m in mine if i < len(m["rows"])), default=0) < FULL_OPACITY]
    if faint:
        probs.append(f"not shown at full opacity ({FULL_OPACITY:g}) outside the opening and closing {FADE_S:g} s of the window, at {faint[:3]} s")
    return [m["name"] for m in mine], (round(min(covers), 4) if covers else None), probs


def none_reason(rows):
    import packs
    if isinstance(rows, dict) and set(rows) == {"none"} and packs.stated_reason(rows["none"]) and len(str(rows["none"])) <= 200:
        return rows["none"]
    return None


def inner_fill_row(trace, plan, rule, required, firm=False):
    """(the row of one inner-fill rule (its check id), a warning or None); (None, None) when the rule is not required
    and the film declares none of its windows and shows no framed overlay. `firm`: the job's modules hold the rule
    for a reason other than silent feature data, so {"none": reason} fails."""
    p = rule["params"]
    fps = trace.get("fps") or 30
    rows, marks = plan.get(p["plan_key"]), frame_marks(trace)
    target = (f"qa-plan {p['plan_key']}: each window the {p['name']} plays in ({{from, to, border}}), or {{\"none\": reason}}; "
              f"on every sample the {p['name']} placed by the stage kit's frameInItem appears within a window it covers at "
              f"least {p['min_cover']:.0%} of the item's face within its border without crossing the item's edge; the "
              f"border is at most {p['max_border']:g} times the item's shorter side; no such overlay is shown outside every window")
    row = {"id": rule["check"], "rule": rule["rule"], "target": target}
    on = sorted({round(t, 2) for m in marks for t, _ in shown(m, fps)})
    if rows is None:
        if not required and not on:
            return None, None
        why = f"not planned: qa-plan has no {p['plan_key']} (its windows, or {{\"none\": reason}})"
        return dict(row, pass_=False, value=why + (f"; a framed overlay is shown from {on[0]} s" if on else "")), None
    reason = none_reason(rows)
    if reason is not None:
        if firm:
            return dict(row, pass_=False, value=(f"declares no {p['name']} ({reason}), but the job's active feature modules "
                                                 f"hold {rule['rule']}: a film with no {p['name']} turns that module off in "
                                                 "the job's features.off, giving a reason")), None
        if on:
            return dict(row, pass_=False, value=f"declares no {p['name']} ({reason}) but a framed overlay is shown from {on[0]} s"), None
        return (dict(row, pass_=True, value={"none": reason}),
                {"id": rule["check"], "rule": rule["rule"], "value": reason,
                 "note": f"this film says it shows no {p['name']}: {reason}. Look at the render to confirm"})
    if not isinstance(rows, list) or not rows:
        return dict(row, pass_=False, value=f"{p['plan_key']} is a non-empty list of {{from, to, border}}, or {{\"none\": reason}}"), None
    if len(rows) > MAX_ROWS:
        return dict(row, pass_=False, value=f"{len(rows)} windows, over {MAX_ROWS}"), None
    found, valid = [], []
    for k, w in enumerate(rows):
        if not (isinstance(w, dict) and set(w) == {"from", "to", "border"} and number(w["from"]) and number(w["to"])
                and 0 <= w["from"] and w["to"] - w["from"] >= WINDOW_MIN_S and number(w["border"]) and 0 <= w["border"] < 0.5):
            found.append({"window": k + 1, "problem": f"each row is {{from, to, border}}, at least {WINDOW_MIN_S:g} s long "
                                                       "(the border as a fraction of the shorter side of the item)"})
            continue
        if w["border"] > p["max_border"] + 1e-9:
            found.append({"window": [w["from"], w["to"]], "border": w["border"],
                          "problem": f"border {w['border']:g} is over {p['max_border']:g}"})
            continue
        valid.append(w)
    spans = sorted((w["from"], w["to"]) for w in valid)
    if any(b[0] < a[1] for a, b in zip(spans, spans[1:])):
        found.append({"problem": "the windows overlap"})
    for w in valid:
        names, least, probs = window_problems(marks, w, p, fps)
        found.append({"window": [w["from"], w["to"]], "border": w["border"], "overlays": names, "least_cover": least,
                      "problem": "; ".join(probs) or None})
    stray = [t for t in on if not any(a - 1e-6 <= t <= b + 1e-6 for a, b in spans)]
    if stray:
        found.append({"problem": f"an overlay framed in an item is shown outside every valid {p['plan_key']} window, from {stray[0]} s"})
    return dict(row, pass_=not any(x.get("problem") for x in found), value=found), None


# ---------------------------------------------------------------- all of them

NOT_DECLARED = {
    "reveals": ("reveal-settle", "PA-10", "qa-plan reveals: each content reveal {object, line, words?}, settled when its "
                                          f"words end and held at least {REVEAL_HOLD_MIN_S:g} s"),
    "cause_effect": ("cause-effect", "MO-9", "qa-plan cause_effect: each cause and its effect {label, cause, effect}, on one frame"),
    "opener": ("opener", "PT-19", "qa-plan opener: {object}, the product the opening reveals"),
}


# ---------------------------------------------------------------- closing staging

OPEN_MIN = 0.99   # a phone screen counts as open from this uOpen on


def name_line_middle(T):
    """The midpoint of the name line (the line ahead of the close, in timing.json), or None."""
    ws = words_of(T)
    lines = sorted({w["line"] for w in ws})
    if len(lines) < 2:
        return None
    own = [w for w in ws if w["line"] == lines[-2]]
    return (min(w["start"] for w in own) + max(w["end"] for w in own)) / 2


def _rects(b64):
    try:
        return floats(b64, FRAME_FIELDS)
    except (TypeError, ValueError):
        return []


def closing_staging_row(trace, T, rule):
    """A closing-staging rule (AW-7 and the like): halfway through the name line the face of the item (trace stage.faces) and
    the phone's opened screen (stage.phone_screens, uOpen at least OPEN_MIN) are each fully inside the frame, apart
    from each other, each min_width or more of the width of the frame or, when the rule gives min_height, that share of its height
    (an upright phone 0.25 of a 1920 px frame's width means roughly 1,040 px of height, beyond what the frame has above the
    captions); on a horizontal cut (wider than tall) the phone is to the item's right. Without both marks a film
    fails "not measured"."""
    stage = trace.get("stage") or {}
    fps, w, h = trace.get("fps") or 30, trace.get("width") or 1920, trace.get("height") or 1080
    min_w, min_h = rule["params"]["min_width"], rule["params"].get("min_height")
    target = (f"halfway through the name line, the face of the item and the phone's open screen both wholly in frame, apart, each "
              f"at least {min_w:g} of the frame width" + (f" or {min_h:g} of its height" if min_h is not None else "")
              + (", the item left of the phone" if w > h else ""))
    row = lambda ok, value: {"id": rule["check"], "rule": rule["rule"], "pass": bool(ok), "value": value, "target": target}  # noqa: E731
    t = name_line_middle(T)
    if t is None:
        return row(False, "not measured: timing.json has no name line before the close")
    i = int(round(t * fps))
    whole = lambda r: r[4] > 0.5 and r[0] >= 0 and r[1] >= 0 and r[2] <= w and r[3] <= h  # noqa: E731
    # an upright phone that is min_width of a wide frame would be taller than the frame: with min_height one that tall
    # is big enough, whatever its width
    wide = lambda r: (r[2] - r[0]) / w >= min_w or (min_h is not None and (r[3] - r[1]) / h >= min_h)  # noqa: E731
    faces = [_rects(f.get("data"))[i] for f in (stage.get("faces") or [])[:20]
             if isinstance(f, dict) and isinstance(f.get("data"), str) and i < len(_rects(f.get("data")))]
    screens = [_rects(s.get("rects"))[i] for s in (stage.get("phone_screens") or [])[:20]
               if isinstance(s, dict) and isinstance(s.get("rects"), str) and isinstance(s.get("open"), list)
               and i < len(s["open"]) and number(s["open"][i]) and s["open"][i] >= OPEN_MIN and i < len(_rects(s.get("rects")))]
    faces, screens = [r for r in faces if r[4] > 0.5], [r for r in screens if r[4] > 0.5]
    if not faces or not screens:
        missing = " and ".join(x for x, got in (("the item's face (frameInItem or markItemFace)", faces),
                                                ("an open phone screen (makePhoneScreen)", screens)) if not got)
        return row(False, f"not measured at {t:.2f} s: no {missing} on screen in the trace")
    best = None
    for f in faces:
        for s in screens:
            apart = f[2] <= s[0] or s[2] <= f[0] or f[3] <= s[1] or s[3] <= f[1]
            order = not (w > h) or f[2] <= s[0]
            problems = [p for p, ok in (("the item is not wholly in frame", whole(f)), ("the screen is not wholly in frame", whole(s)),
                                        ("the item and the screen overlap", apart), ("the item is smaller than the share", wide(f)),
                                        ("the screen is smaller than the share", wide(s)), ("the phone is not to the right of the item", order)) if not ok]
            cand = {"t": round(t, 2), "item": [round(x) for x in f[:4]], "screen": [round(x) for x in s[:4]],
                    "item_width_frac": round((f[2] - f[0]) / w, 3), "screen_width_frac": round((s[2] - s[0]) / w, 3),
                    "item_height_frac": round((f[3] - f[1]) / h, 3), "screen_height_frac": round((s[3] - s[1]) / h, 3),
                    "problems": problems}
            if best is None or len(problems) < len(best["problems"]):
                best = cand
    return row(not best["problems"], best)


def _row(cid, rule, items, target):
    bad = [x for x in items if x.get("problem")]
    return {"id": cid, "rule": rule, "pass": not bad, "value": items or "none declared", "target": target}


def evaluate(trace, plan, T, older=False, fill_rules=(), dur=None, required=(), excepted=None, firm=(), staging_rules=()):
    """(checks, warnings) for one cut. `fill_rules` are the inner-fill rules of packs.rules() with no job; `required`
    the check ids of those the job's active modules hold, and `firm` of those held for a reason other than silent
    feature data (packs.firm_checks); `excepted` motion_trace.analyse's account of the exceptions; `staging_rules`
    the closing-staging rules of the job's active story (closing_staging_row)."""
    plan = plan if isinstance(plan, dict) else {}
    objs, words, rows, warns = tracks(trace), words_of(T), [], []
    for rule in staging_rules:
        rows.append(closing_staging_row(trace, T, rule))
    for key, (cid, rule, target) in NOT_DECLARED.items():
        if key not in plan:
            warns.append({"id": cid, "rule": rule, "value": "not declared",
                          "note": f"this rule binds a film that declares it, and this film does not: {target}"})
    if "reveals" in plan:
        rs = plan["reveals"] if isinstance(plan["reveals"], list) else [None]
        rows.append(_row("reveal-settle", "PA-10", [reveal_row(trace, objs, words, r) for r in rs[:MAX_ROWS]],
                         NOT_DECLARED["reveals"][2]))
    if "cause_effect" in plan:
        rs = plan["cause_effect"] if isinstance(plan["cause_effect"], list) else [None]
        rows.append(_row("cause-effect", "MO-9", [cause_effect_row(trace, objs, plan, r) for r in rs[:MAX_ROWS]],
                         NOT_DECLARED["cause_effect"][2] + " (both sides' times round to the same frame)"))
    if "opener" in plan:
        r = opener_row(trace, objs, plan, words)
        rows.append({"id": r["id"], "rule": r["rule"], "pass": r["pass_"], "value": r["value"], "target": r["target"]})
    if "motion_exceptions" in plan:
        rows.append(exceptions_row(plan, dur, set(objs), excepted))
    for rule in fill_rules:
        r, w = inner_fill_row(trace, plan, rule, rule["check"] in set(required), rule["check"] in set(firm))
        if r:
            rows.append({"id": r["id"], "rule": r["rule"], "pass": r["pass_"], "value": r["value"], "target": r["target"]})
        if w:
            warns.append(w)
    if older:
        warns += [{"id": r["id"], "rule": r["rule"], "value": r["value"],
                   "note": "this is an older film, built before this rule, so this is a warning, not a failure: it lacks "
                           + r["target"]} for r in rows if not r["pass"]]
        return [r for r in rows if r["pass"]], warns
    return rows, warns
