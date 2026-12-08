"""The timing and motion rules on the trace (scripts/qa/timing_checks.py): a reveal settled and held after its words
(PA-10), cause with effect in one frame (MO-9), the opener (PT-19), the motion exceptions (QA-9) and the generic
inner-fill check a pack's rule names (PT-21's type), and the section-gap check on timing.json and the script's
paragraphs (a pack's pacing rule). Synthetic traces in the trace's own format; standard library (the section-gap rows
audio_check writes need numpy)."""
import array
import base64
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import timing_checks as tc  # noqa: E402

FPS, DUR = 30, 10.0
N = int(DUR * FPS)


def b64(rows):
    a = array.array("f", [x for r in rows for x in r])
    if sys.byteorder != "little":
        a.byteswap()
    return base64.b64encode(a.tobytes()).decode()


def ease(t, t0, t1):
    if t <= t0:
        return 0.0
    if t >= t1:
        return 1.0
    u = (t - t0) / (t1 - t0)
    return 1 - (1 - u) ** 3


def obj(name, x_of_t, shown=lambda t: True, drawn=True):
    """A traced object at x = x_of_t(t), on screen while shown(t)."""
    rows = []
    for i in range(N):
        t = i / FPS
        x = x_of_t(t)
        rows.append([x, 0, 0, 0, 0, 0, 1, 1, 1, 1, 960 + 300 * x, 540, 1.0 if shown(t) else 0.0])
    return {"name": name, "type": "Mesh", "drawn": drawn, "ancestors": [], "data": b64(rows)}


def arrive(t0, t1, start=-3.0):
    """Slides in from `start` to 0 between t0 and t1, then holds."""
    return lambda t: start * (1 - ease(t, t0, t1))


def leave(t0, t1):
    return lambda t: 3.0 * ease(t, t0, t1)


def trace(objects, frames=()):
    return {"fps": FPS, "samples": N, "width": 1920, "height": 1080, "objects": objects, "stage": {"frames": list(frames)}}


def words(*lines):
    """timing.json words: each (line, start, end) one word."""
    return {"words": [{"line": ln, "text": f"w{k}", "start": s, "end": e} for k, (ln, s, e) in enumerate(lines)], "DUR": DUR}


def row(rows, cid):
    hit = [r for r in rows if r["id"] == cid]
    return hit[0] if hit else None


class TestRevealSettle(unittest.TestCase):
    T = words((0, 1.0, 2.0), (1, 4.0, 4.5))

    def check(self, x_of_t, older=False, **kw):
        plan = {"reveals": [{"object": "card", "line": 0}]}
        return tc.evaluate(trace([obj("card", x_of_t, **kw)]), plan, self.T, older)

    def test_a_reveal_held_after_its_line_passes(self):
        rows, _ = self.check(lambda t: arrive(0.5, 1.6)(t) + leave(3.5, 4.2)(t))
        self.assertTrue(row(rows, "reveal-settle")["pass"], row(rows, "reveal-settle"))

    def test_a_reveal_that_settles_just_0_6_s_late_fails(self):
        rows, _ = self.check(lambda t: arrive(0.5, 1.6)(t) + leave(2.6, 3.4)(t))
        r = row(rows, "reveal-settle")
        self.assertFalse(r["pass"])
        self.assertAlmostEqual(r["value"][0]["hold_s"], 0.6, delta=0.05)

    def test_a_reveal_still_moving_when_its_words_end_fails(self):
        rows, _ = self.check(arrive(1.5, 2.6))
        self.assertIn("not settled", row(rows, "reveal-settle")["value"][0]["problem"])

    def test_the_hold_ends_at_the_next_word(self):
        rows, _ = tc.evaluate(trace([obj("card", arrive(0.5, 1.6))]), {"reveals": [{"object": "card", "line": 0}]},
                              words((0, 1.0, 2.0), (1, 2.5, 3.0)))
        self.assertFalse(row(rows, "reveal-settle")["pass"])

    def test_a_stand_in_that_draws_nothing_or_never_moves_fails(self):
        rows, _ = self.check(arrive(0.5, 1.6), drawn=False)
        self.assertIn("draws nothing", row(rows, "reveal-settle")["value"][0]["problem"])
        rows, _ = self.check(lambda t: 0.0)
        self.assertIn("never moves", row(rows, "reveal-settle")["value"][0]["problem"])

    def test_a_missing_key_warns_for_new_and_older_films_alike(self):
        rows, warns = tc.evaluate(trace([obj("card", arrive(0.5, 1.6))]), {}, self.T)
        self.assertIsNone(row(rows, "reveal-settle"))
        self.assertIn("not declared", [w["value"] for w in warns if w["id"] == "reveal-settle"])
        rows, warns = self.check(lambda t: arrive(0.5, 1.6)(t) + leave(2.6, 3.4)(t), older=True)
        self.assertIsNone(row(rows, "reveal-settle"))
        self.assertTrue(any(w["id"] == "reveal-settle" and "older film" in w["note"] for w in warns))

    def test_an_unknown_object_or_line_fails_and_a_huge_number_is_not_one(self):
        for plan in ({"reveals": [{"object": "nothing", "line": 0}]}, {"reveals": [{"object": "card", "line": 7}]},
                     {"reveals": [{"object": "card", "line": 0, "words": [0, 3]}]}, {"reveals": "card"},
                     {"reveals": [{"object": "card", "line": 10 ** 400}]}):
            with self.subTest(plan=str(plan)[:60]):
                rows, _ = tc.evaluate(trace([obj("card", arrive(0.5, 1.6))]), plan, self.T)
                self.assertFalse(row(rows, "reveal-settle")["pass"])


class TestCauseAndEffect(unittest.TestCase):
    def plan(self, effect_t, cause_t=2.0, event="settle"):
        return {"impacts": [{"t": effect_t, "label": "boom"}],
                "cause_effect": [{"label": "lands, boom", "cause": {"object": "prop", "event": event, "t": cause_t},
                                  "effect": {"impact": 0}}]}

    def check(self, plan, objs=None):
        rows, _ = tc.evaluate(trace(objs or [obj("prop", arrive(1.0, 2.0))]), plan, words((0, 4.0, 5.0)))
        return row(rows, "cause-effect")

    def test_cause_and_effect_on_one_frame_pass(self):
        r = self.check(self.plan(2.0))
        self.assertTrue(r["pass"], r)

    def test_an_effect_a_frame_after_its_cause_fails(self):
        for t in (2.0 + 1 / FPS, 2.0 - 1 / FPS):
            with self.subTest(t):
                r = self.check(self.plan(t))
                self.assertFalse(r["pass"], r)

    def test_a_settle_may_come_early_by_the_ease_tolerance_but_never_late(self):
        traced = self.check(self.plan(2.0))["value"][0]["cause"]
        at = float(traced.split("[")[1].split("]")[0].split(",")[0])
        r = self.check(self.plan(at + 0.15, cause_t=at + 0.15))
        self.assertTrue(r["pass"], "traced 0.15 s before its declared time")
        r = self.check(self.plan(at - 2 / FPS, cause_t=at - 2 / FPS))
        self.assertIn("shows no settle", r["value"][0]["problem"], "traced two frames after its declared time")
        r = self.check(self.plan(at + 0.3, cause_t=at + 0.3))
        self.assertIn("shows no settle", r["value"][0]["problem"], "traced 0.3 s before its declared time")

    def test_a_show_must_match_the_trace_to_the_frame(self):
        objs = [obj("a", lambda t: 0.0, lambda t: t >= 3.0), obj("b", lambda t: 0.0, lambda t: t >= 3.0)]
        plan = {"cause_effect": [{"label": "x", "cause": {"object": "a", "event": "show", "t": 3.0},
                                  "effect": {"object": "b", "event": "show", "t": 3.0}}]}
        self.assertTrue(self.check(plan, objs)["pass"])
        for t in (3.0 + 1 / FPS, 3.0 - 1 / FPS):
            plan["cause_effect"][0]["cause"]["t"] = plan["cause_effect"][0]["effect"]["t"] = t
            self.assertTrue(self.check(plan, objs)["pass"], f"one frame off at {t}")
        for t in (3.0 + 2 / FPS, 3.0 - 2 / FPS):
            plan["cause_effect"][0]["cause"]["t"] = plan["cause_effect"][0]["effect"]["t"] = t
            self.assertIn("shows no show", self.check(plan, objs)["value"][0]["problem"], f"two frames off at {t}")

    def test_an_empty_or_degenerate_pair_is_refused(self):
        imp = {"impacts": [{"t": 2.0}, {"t": 2.0}]}
        for pair in ({"cause": {"impact": 0}, "effect": {"impact": 0}},
                     {"cause": {"object": "prop", "event": "settle", "t": 2.0}, "effect": {"object": "prop", "event": "settle", "t": 2.0}},
                     {"cause": {"object": "prop", "event": "start", "t": 1.0}, "effect": {"object": "prop", "event": "settle", "t": 2.0}},
                     {"cause": {}, "effect": {"impact": 0}}, {"label": "x"}):
            with self.subTest(pair=pair):
                r = self.check(dict(imp, cause_effect=[dict(pair, label="x")]))
                self.assertFalse(r["pass"], r)
        r = self.check(dict(imp, cause_effect=[{"label": "x", "cause": {"impact": 0}, "effect": {"impact": 1}}]))
        self.assertTrue(r["pass"], "two impacts on one frame are two things")

    def test_a_missing_impact_fails(self):
        r = self.check({"cause_effect": [{"label": "x", "cause": {"object": "prop", "event": "settle", "t": 2.0},
                                          "effect": {"impact": 3}}]})
        self.assertFalse(r["pass"])


class TestOpener(unittest.TestCase):
    def check(self, x_of_t, first_word=3.0, impacts=({"t": 1.9},), **kw):
        plan = {"opener": {"object": "hero"}, "impacts": list(impacts)}
        return row(tc.evaluate(trace([obj("hero", x_of_t, **kw)]), plan, words((0, first_word, first_word + 1)))[0], "opener")

    def test_an_arrival_settled_before_the_first_word_passes(self):
        self.assertTrue(self.check(arrive(0.5, 2.0))["pass"])

    def test_a_product_still_from_the_first_frame_fails(self):
        self.assertFalse(self.check(lambda t: 0.0)["pass"])

    def test_settling_after_4_s_or_after_the_first_word_fails(self):
        self.assertFalse(self.check(arrive(3.0, 4.6), first_word=6.0, impacts=({"t": 4.6},))["pass"])
        self.assertFalse(self.check(arrive(1.0, 3.5), first_word=2.5, impacts=({"t": 3.5},))["pass"])

    def test_no_impact_landing_it_fails(self):
        for t in (0.0, 2.6):
            with self.subTest(t):
                self.assertFalse(self.check(arrive(0.5, 2.0), impacts=({"t": t},))["pass"])

    def test_ambience_music_and_a_hand_off_are_not_an_impact(self):
        for imp in ({"t": 1.9, "label": "ambience slot b takes over"}, {"t": 1.9, "label": "music in"},
                    {"t": 1.9, "label": "hand-off to the bed"}, {"t": 1.9, "kind": "ambience", "label": "crowd"}):
            with self.subTest(imp=imp):
                self.assertFalse(self.check(arrive(0.5, 2.0), impacts=(imp,))["pass"])
        for label in ("ticket at rest, boom", "boom as the logo fades in"):
            with self.subTest(label=label):
                self.assertTrue(self.check(arrive(0.5, 2.0), impacts=({"t": 1.9, "label": label},))["pass"])
        self.assertFalse(self.check(arrive(0.5, 2.0), impacts=({"t": 1.9, "kind": "Fade", "label": "boom"},))["pass"])

    def test_a_stand_in_fails(self):
        self.assertIn("draws nothing", self.check(arrive(0.5, 2.0), drawn=False)["value"])


class TestMotionExceptions(unittest.TestCase):
    ROW = {"from": 2.0, "to": 3.0, "object": "prop", "reason": "the planned speed ramp"}

    def test_valid_windows_and_each_malformed_one(self):
        ok, probs = tc.exception_windows({"motion_exceptions": [self.ROW]}, DUR, {"prop"})
        self.assertEqual((len(ok), probs), (1, []))
        for bad in (dict(self.ROW, **{"from": 3.0, "to": 2.0}), dict(self.ROW, reason="ramp"),
                    {k: v for k, v in self.ROW.items() if k != "reason"}, {k: v for k, v in self.ROW.items() if k != "object"},
                    dict(self.ROW, object="nothing"), dict(self.ROW, **{"from": 0.0, "to": 4.5}),
                    dict(self.ROW, **{"from": 9.0, "to": 11.0}), dict(self.ROW, to=10 ** 400)):
            with self.subTest(bad=str(bad)[:80]):
                ok, probs = tc.exception_windows({"motion_exceptions": [bad]}, 60.0 if bad.get("to") == 4.5 else DUR, {"prop"})
                self.assertEqual(ok, [])
                self.assertTrue(probs)
        many = [dict(self.ROW, **{"from": k, "to": k + 0.2}) for k in range(5)]
        ok, probs = tc.exception_windows({"motion_exceptions": many}, 100.0, {"prop"})
        self.assertEqual(len(ok), 4)
        self.assertTrue(probs)
        ok, probs = tc.exception_windows({"motion_exceptions": [dict(self.ROW, **{"from": 0, "to": 1.5})]}, DUR, {"prop"})
        self.assertEqual(ok, [])
        self.assertEqual(len(tc.exception_windows({"motion_exceptions": [dict(self.ROW, object="camera")]}, DUR, {"prop"})[0]), 1)

    def test_the_row_fails_a_malformed_window_and_a_cost_over_the_cap(self):
        rows, _ = tc.evaluate(trace([]), {"motion_exceptions": [{"from": 1, "to": 2}]}, words((0, 4.0, 5.0)), dur=DUR)
        self.assertFalse(row(rows, "motion-exceptions")["pass"])
        plan = {"motion_exceptions": [dict(self.ROW, **{"from": 2.0, "to": 2.1})]}
        objs = [obj("prop", arrive(1.0, 2.0))]
        rows, _ = tc.evaluate(trace(objs), plan, words((0, 4.0, 5.0)), dur=DUR, excepted={"seconds": 0.2, "spans": [[2.0, 2.2]]})
        self.assertTrue(row(rows, "motion-exceptions")["pass"])
        rows, _ = tc.evaluate(trace(objs), plan, words((0, 4.0, 5.0)), dur=DUR, excepted={"seconds": 2.5, "spans": [[0.5, 3.0]]})
        r = row(rows, "motion-exceptions")
        self.assertFalse(r["pass"])
        self.assertIn("cost the motion gate 2.5 s", r["value"]["problems"][0])


FILL = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
        "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}


def frame_mark(rect_of_t, border=0.04, opacity=lambda t: 1.0 if 2.0 <= t <= 6.0 else 0.0, size=(1.0, 1.6)):
    rows = [list(rect_of_t(i / FPS)) + [opacity(i / FPS)] for i in range(N)]
    return {"name": "overlay", "item": "item", "border": border, "size": list(size), "data": b64(rows)}


def inner(border=0.04, size=(1.0, 1.6), pad=0.0):
    s = min(size) * border
    x, y = s / size[0] - pad, s / size[1] - pad
    return (x, y, 1 - x, 1 - y)


WINDOW = {"from": 2.0, "to": 6.0, "border": 0.04}


class TestInnerFill(unittest.TestCase):
    def check(self, mark, windows=(WINDOW,), older=False, required=False, plan=None, firm=False):
        plan = {"overlay_windows": list(windows)} if plan is None else plan
        rows, warns = tc.evaluate(trace([], [mark] if mark else []), plan, words((0, 4.0, 5.0)), older, [FILL],
                                  required=["overlay-fill"] if required else [], firm=["overlay-fill"] if firm else [])
        return row(rows, "overlay-fill"), warns

    def test_none_fails_when_an_active_module_holds_the_rule(self):
        r, _ = self.check(None, plan={"overlay_windows": {"none": "this demo shows no overlay at all"}}, required=True, firm=True)
        self.assertFalse(r["pass"], r)
        self.assertIn("features.off", r["value"])

    def test_an_overlay_covering_the_bordered_face_passes(self):
        r, _ = self.check(frame_mark(lambda t: inner()))
        self.assertTrue(r["pass"], r)

    def test_item_art_visible_within_the_border_fails(self):
        x0, y0, x1, y1 = inner()
        r, _ = self.check(frame_mark(lambda t: (x0 + 0.08, y0 + 0.08, x1 - 0.08, y1 - 0.08)))
        self.assertFalse(r["pass"])
        self.assertIn("under 95%", r["value"][0]["problem"])

    def test_an_overlay_past_the_items_edge_fails(self):
        r, _ = self.check(frame_mark(lambda t: (-0.05, -0.05, 1.05, 1.05)))
        self.assertFalse(r["pass"])
        self.assertIn("edge", r["value"][0]["problem"])

    def test_a_border_past_its_cap_fails(self):
        r, _ = self.check(frame_mark(lambda t: inner(0.2), border=0.2), [dict(WINDOW, border=0.2)])
        self.assertFalse(r["pass"])
        self.assertIn("over 0.12", r["value"][0]["problem"])

    def test_a_window_lacking_an_overlay_fails_not_measured(self):
        r, _ = self.check(None)
        self.assertFalse(r["pass"])
        self.assertIn("not measured", r["value"][0]["problem"])

    def test_a_framed_overlay_outside_every_window_fails(self):
        r, _ = self.check(frame_mark(lambda t: inner()), [{"from": 2.0, "to": 4.0, "border": 0.04}])
        self.assertFalse(r["pass"])
        self.assertIn("outside every", r["value"][-1]["problem"])

    def test_a_faint_or_moving_overlay_is_measured_inside_a_window_and_stray_outside_it(self):
        x0, y0, x1, y1 = inner()
        faint = lambda t: 1.0 if 2.0 <= t < 2.1 else (0.94 if 2.1 <= t <= 6.0 else 0.0)  # noqa: E731
        r, _ = self.check(frame_mark(lambda t: inner(), opacity=faint))
        self.assertIn("full opacity", r["value"][0]["problem"])
        drift = lambda t: (x0 + 0.003 * (t * FPS % 50), y0, x0 + 0.01 + 0.003 * (t * FPS % 50), y0 + 0.01) if t > 2.1 else (x0, y0, x1, y1)  # noqa: E731
        r, _ = self.check(frame_mark(drift))
        self.assertIn("under 95%", r["value"][0]["problem"], "a small overlay that never holds still is measured")
        r, _ = self.check(frame_mark(lambda t: (0.4, 0.4, 0.41, 0.41), opacity=lambda t: 0.94), [{"from": 2.0, "to": 3.0, "border": 0.04}])
        self.assertFalse(r["pass"])
        self.assertIn("outside every", r["value"][-1]["problem"])

    def test_a_fade_at_each_end_of_the_window_passes(self):
        fade = lambda t: max(0.0, min(1.0, (t - 2.0) / 0.4, (6.0 - t) / 0.4))  # noqa: E731
        r, _ = self.check(frame_mark(lambda t: inner(), opacity=fade))
        self.assertTrue(r["pass"], r)

    def test_more_than_the_cap_of_windows_overlaps_and_short_windows_are_refused(self):
        many = [{"from": 2.0 + k * 0.01, "to": 6.0, "border": 0.04} for k in range(tc.MAX_ROWS)] + [{"from": 0, "to": 9.9, "border": 0.04}]
        r, _ = self.check(frame_mark(lambda t: (0.4, 0.4, 0.41, 0.41)), many)
        self.assertFalse(r["pass"])
        self.assertIn("over 40", r["value"])
        r, _ = self.check(frame_mark(lambda t: inner()), [WINDOW, {"from": 5.0, "to": 7.0, "border": 0.04}])
        self.assertTrue(any(x.get("problem") == "the windows overlap" for x in r["value"]))
        r, _ = self.check(frame_mark(lambda t: inner()), [WINDOW, {"from": 7.0, "to": 7.5, "border": 0.04}])
        self.assertFalse(r["pass"])

    def test_an_invalid_window_excuses_no_overlay(self):
        r, _ = self.check(frame_mark(lambda t: inner()), [{"from": 2.0, "to": 6.0, "border": 0.04, "x": 1}])
        self.assertIn("outside every", r["value"][-1]["problem"])

    def test_a_framed_overlay_with_no_declared_windows_fails(self):
        r, _ = self.check(frame_mark(lambda t: inner()), plan={})
        self.assertIn("not planned", r["value"])

    def test_a_required_rule_fails_a_film_without_its_key_and_takes_a_stated_none(self):
        r, _ = self.check(None, plan={}, required=True)
        self.assertFalse(r["pass"])
        self.assertIn("not planned", r["value"])
        r, warns = self.check(None, plan={"overlay_windows": {"none": "this demo shows no overlay at all"}}, required=True)
        self.assertTrue(r["pass"], r)
        self.assertTrue(any(w["id"] == "overlay-fill" and "this demo shows no overlay at all" in w["note"] for w in warns))
        for bad in ({"none": "no"}, {"none": "this demo shows nothing", "x": 1}, [], "none"):
            with self.subTest(bad=bad):
                r, _ = self.check(None, plan={"overlay_windows": bad}, required=True)
                self.assertFalse(r["pass"], r)
        r, _ = self.check(frame_mark(lambda t: inner()), plan={"overlay_windows": {"none": "this demo shows no overlay at all"}})
        self.assertFalse(r["pass"], "a film that says none and shows one")

    def test_a_film_with_neither_has_no_row_unless_the_rule_is_required(self):
        r, warns = self.check(None, plan={})
        self.assertIsNone(r)
        self.assertEqual([w for w in warns if w["id"] == "overlay-fill"], [])

    def test_an_older_film_warns_even_when_the_rule_is_required(self):
        for plan in (None, {}):
            with self.subTest(plan=plan):
                r, warns = self.check(None, older=True, required=True, plan=plan)
                self.assertIsNone(r)
                self.assertTrue(any(w["id"] == "overlay-fill" and "older film" in w["note"] for w in warns))


# ---------------------------------------------------------------- section gaps (a pack's section-gap rule)

def timing(lines, logo=20.0):
    """timing.json with one word per (start, end) of each line, lines numbered from 1, the logo cut at `logo`."""
    words = [{"line": i + 1, "text": "w", "start": s, "end": e} for i, spans in enumerate(lines) for s, e in spans]
    return {"DUR": logo + 7, "cuts": [0, 8, logo, logo + 7], "words": words}


class TestSectionGaps(unittest.TestCase):
    MAX, MIN = 2.0, 1.2

    def gaps(self, T, paragraphs=None):
        n = len({w["line"] for w in T.get("words") or []}) if paragraphs is None else paragraphs
        return tc.section_gaps(T, self.MAX, self.MIN, n)

    def test_gaps_between_1_2_and_2_0_s_pass_quietly(self):
        ok, value, short = self.gaps(timing([[(1.0, 3.0)], [(4.5, 6.0)], [(8.0, 9.0)], [(21.75, 22.5)]]))
        self.assertTrue(ok)
        self.assertEqual([g["gap_s"] for g in value["gaps"]], [1.5, 2.0])
        self.assertEqual((value["over"], short), ([], []))

    def test_a_gap_longer_than_2_0_s_fails_naming_its_lines(self):
        ok, value, _ = self.gaps(timing([[(1.0, 3.0)], [(5.1, 6.0)], [(7.5, 9.0)]]))
        self.assertFalse(ok)
        self.assertEqual(value["over"], [{"from_line": 1, "to_line": 2, "gap_s": 2.1}])

    def test_pauses_within_a_line_are_exempt(self):
        ok, value, short = self.gaps(timing([[(1.0, 2.0), (5.0, 6.0)], [(7.5, 9.0)]]))
        self.assertTrue(ok)
        self.assertEqual(value["gaps"], [{"from_line": 1, "to_line": 2, "gap_s": 1.5}])
        self.assertEqual(short, [])

    def test_the_end_card_keeps_its_own_timing(self):
        ok, value, _ = self.gaps(timing([[(1.0, 3.0)], [(4.5, 16.0)], [(21.75, 22.5)]], logo=17.0))
        self.assertTrue(ok, "the close starts 5.75 s after the name line, on the end card")
        self.assertEqual([g["to_line"] for g in value["gaps"]], [2])

    def test_a_gap_shorter_than_1_2_s_only_warns(self):
        ok, value, short = self.gaps(timing([[(1.0, 3.0)], [(3.9, 6.0)], [(7.5, 9.0)]]))
        self.assertTrue(ok)
        self.assertEqual(short, [{"from_line": 1, "to_line": 2, "gap_s": 0.9}])
        self.assertEqual(value["under"], short)

    def test_no_words_or_no_logo_cut_is_not_measured(self):
        for T in ({"cuts": [0, 8, 20, 27], "words": []}, {"cuts": [0, 27], "words": timing([[(1, 2)], [(3, 4)]])["words"]}, {}):
            with self.subTest(T=T):
                ok, value, short = self.gaps(T, 2)
                self.assertFalse(ok)
                self.assertIn("not measured", value["note"])

    def test_no_gap_measured_in_a_script_of_two_or_more_paragraphs_fails(self):
        one_line = {"DUR": 27, "cuts": [0, 8, 20, 27],
                    "words": [{"line": 1, "text": "w", "start": s, "end": s + 1} for s in (1.0, 6.0, 12.0)]}
        logo_at_zero = dict(timing([[(1.0, 3.0)], [(4.5, 6.0)]]), cuts=[0, 0, 27])
        for name, T, n in (("every word on one line", one_line, 3), ("the logo cut at 0 s", logo_at_zero, 2)):
            with self.subTest(name):
                ok, value, _ = self.gaps(T, n)
                self.assertFalse(ok)
                self.assertIn("not measured", value["note"])
        self.assertTrue(self.gaps(one_line, 1)[0], "a one-paragraph script has no gap to measure")

    def test_a_line_that_starts_before_the_line_above_ends_fails(self):
        for name, lines in (("a stray word", [[(1.0, 3.0), (8.5, 8.9)], [(4.5, 6.0)], [(9.5, 11.0)]]),
                            ("overlapping spans", [[(1.0, 3.0)], [(2.5, 6.0)], [(7.5, 9.0)]])):
            with self.subTest(name):
                ok, value, _ = self.gaps(timing(lines))
                self.assertFalse(ok)
                self.assertTrue(value["overlap"])

    def test_the_lines_must_be_the_scripts_paragraphs(self):
        T = timing([[(1.0, 3.0)], [(4.5, 6.0)], [(7.5, 9.0)]])
        for n in (2, 4, None, "3"):
            with self.subTest(paragraphs=n):
                ok, value, _ = tc.section_gaps(T, self.MAX, self.MIN, n)
                self.assertFalse(ok)
                self.assertIn("not measured", value["note"])
        renumbered = dict(T, words=[dict(w, line=w["line"] * 2) for w in T["words"]])
        self.assertFalse(self.gaps(renumbered, 3)[0], "lines 2, 4 and 6 are not paragraphs 1 to 3")

    def test_a_pack_rule_takes_both_numbers_and_one_per_brand(self):
        import packs
        rule = {"rule": "XX-11", "check": "section-pauses", "type": "section-gap", "params": {"max_s": 2.0, "min_s": 1.2}}
        self.assertEqual(packs._rules_errors([rule], {}), [])
        for p in ({"max_s": 2.0}, {"max_s": 2.0, "min_s": 2.5}, {"max_s": 9, "min_s": 1}, {"max_s": 2.0, "min_s": 1.2, "x": 1}):
            with self.subTest(params=p):
                self.assertNotEqual(packs._rules_errors([dict(rule, params=p)], {}), [])
        self.assertTrue(any("one section-gap rule" in e for e in packs._rules_errors([rule, dict(rule, check="other-pauses")], {})))

    def test_the_target_names_both_numbers(self):
        t = tc.section_gap_target(2.0, 1.2)
        self.assertIn("2 s", t)
        self.assertIn("1.2 s", t)


try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (audio_check imports it; run with scripts/pyrun.py numpy)")
class TestSectionGapRows(unittest.TestCase):
    RULE = {"rule": "XX-11", "check": "section-pauses", "type": "section-gap", "params": {"max_s": 2.0, "min_s": 1.2}}

    def rows(self, T, rule=RULE, kept=False, paragraphs=None):
        import audio_check
        n = len({w["line"] for w in T["words"]}) if paragraphs is None else paragraphs
        checks, warnings = [], []
        audio_check.section_gap_rows(T, n, rule, kept, lambda *a: checks.append(a), warnings)
        return checks, warnings

    def test_a_script_whose_paragraphs_do_not_match_fails_the_row(self):
        checks, _ = self.rows(timing([[(1.0, 3.0)], [(4.5, 6.0)]]), paragraphs=5)
        self.assertEqual([(c[0], c[2]) for c in checks], [("section-pauses", False)])

    def test_the_paragraphs_are_counted_from_the_films_script(self):
        import audio_check
        film = tempfile.mkdtemp(prefix="gaps-")
        self.addCleanup(shutil.rmtree, film, True)
        self.assertIsNone(audio_check.script_paragraphs(film))
        with open(os.path.join(film, "user_script.txt"), "w", encoding="utf-8") as fh:
            fh.write("One.\n\nTwo.\n\n\nThree.\n")
        self.assertEqual(audio_check.script_paragraphs(film), 3)

    def test_the_row_takes_the_rules_check_id_and_fails_a_long_gap(self):
        checks, warnings = self.rows(timing([[(1.0, 3.0)], [(5.5, 6.0)], [(7.0, 9.0)]]))
        self.assertEqual([(c[0], c[1], c[2]) for c in checks], [("section-pauses", "XX-11", False)])
        self.assertEqual([(w["id"], w["value"]["gap_s"]) for w in warnings], [("section-pauses", 1.0)])

    def test_older_films_and_reused_audio_get_a_warning(self):
        checks, warnings = self.rows(timing([[(1.0, 3.0)], [(5.5, 6.0)]]), kept=True)
        self.assertEqual(checks, [])
        self.assertIn("older film", warnings[0]["note"])

    def test_no_rule_no_row(self):
        self.assertEqual(self.rows(timing([[(1.0, 3.0)], [(9.0, 9.5)]]), rule=None), ([], []))
