#!/usr/bin/env python3
"""Every scripted QA check on one cut's render, before the operator review stop (QA-1, QA-2).

Usage: python3 scripts/pyrun.py numpy-pillow run_qa.py --film <film dir> --cut horizontal|vertical
         [--no-transcript] [--job <job.json>] [--audio-only]

Reads renders/video.mp4, look.json, timing.json and qa-plan.json (references/qa.md). Writes:
  qa/contact-sheet.jpg              frames at qa-plan contact_times and the name line's middle (SW-10; vertical: safe-zone lines drawn)
  qa/strip-cut-NN-<t>.jpg           a frame per tenth of a second, 0.5 s ahead of to 0.8 s past each cut (MO-1, PS-1)
  qa/strip-tap-NN-<t>.jpg           a frame per tenth of a second, 0.6 s either side of every tap (PT-3)
  qa/qa.json                        {"cut", "brand", "render", "render_sha256", "engine", "checks", "failed", "sheets"}
Checks: render size and duration, text_check film (TC-1, TC-4, PT-9, EL-1 and the brand's text rules; a rule marked
kept_exempt is a warning for older films and reused approved audio; its SW-9 script-template departures, warnings only
and none for those films), the transcript of the render's own audio (VO-4), audio_check (VO-1, MU-1, MU-2, and the
brand's sound rules), the page's audio (film-audio) and the render's audio against the mix that page plays (rendered-audio, MU-10), every
qa-plan motion_events bag landing and key phone move as a sound in the render's house-sounds mix (motion-sounds, MU-12), end-logo centring (EL-3),
subject brightness against the reference (BR-1), settled holds (PA-1), group balance at each layout time and at
each frame of the contact sheet (CO-1), every named object kept away from the others and from the frame edge on those frames (prop-margins
and prop-overlap, CO-7: prop_layout.py on the boxes the trace records for the stage kit's markProp), the
product group's width at each key moment (CO-8), the motion trace (trace.mjs samples every animated
object, the camera and the labels through the film's own seek; motion_trace.py gates spin, turns, shake, wobble and
hard stops on MO-6; the film must expose window.__pvScene and window.__pvCamera), the stage kit's marks in that trace
(stage_checks.py: each declared tap against the kit touches the trace recorded, MU-10; the generic home screen until the first tap and the app open after it, PS-3; the phone never still, MO-7;
no floor that can cover a prop, CO-10), the timing rules in that trace (timing_checks.py: reveals settled and held
once their words end, PA-10; a shared frame for each cause and its effect, MO-9; the opener, PT-19; qa-plan motion_exceptions, QA-9, each
exempting one object in motion_trace.py, listed under "warnings" with what it costs the gate; every inner-fill rule the
brand and its feature modules, packs.rules() with no job, so it binds whatever the feature data says, and "not planned"
fails a film without its key when the job's active modules hold the rule; and each closing-staging rule of the job's
active story, the item next to the opened phone screen halfway through the name line), the static lint of src/film.js
(motion_lint.py: eases, screen cross-fades, nondeterminism), each required brand asset
(required_assets.brand_asset_checks: from the approved brief, pinned at its approval, the texture the staged file or a
reproducible prep_brand_icon.py cut, and visible during its window; an asset a cited operator note removed, qa-plan
removed_assets, is listed under "removed_assets" instead), the tap the required-tap rule of the job's brand or active
feature modules asks for in this cut's plan.json (unless, interactively, the opt-out the brief approval
recorded in state.json, checked again, turns it off; not for an older film or a job with audio.reuse_from), the
feature data (feature-data: it fails when the data cannot be used, and every feature module then counts as active),
the story (story-selected: two stories the data matches and no story key in the job; story-ready: a slot story; the
record then says stories_checked: true),
each plan.json tap a kind the brand or an active feature module declares (tap-kinds; neither feature row for older
films and reused approved audio, and the record says features_checked: true), and, after a scene tweak, scene_tweak.py's
seam and untouched-scene checks (MO-1, RP-2), and the frozen-frame scan (frozen_frames.py: no still run of 0.5 s or
more outside the end card and qa-plan still_windows, QA-7). motion_energy.py, motion_frames.py, a pale fringe on a required
asset's texture (icon_fringe.py, PT-13), an opaque one carrying a flat black or white box (PT-20) and a long run of one small subject alone (composition.py, CL-3; landscape) are
reported under "warnings" (never a failure). A prop that reaches the caption scrim on a mask frame fails either cut
(props-in-caption-zone, CO-10). With --audio-only (a round that changed only the mix, QA-3) only the
transcript, audio (film-audio and rendered-audio among them) and required-tap checks run, the video stream must be the one in renders/last-passed.mp4, and the last full QA's
picture checks are kept in qa.json, passed or failed ("audio_only": true): a picture check that failed stays failed. Checks whose qa-plan input is missing are reported as "not planned"
and fail: an unmeasured check is not a pass (QA-2); `required_assets: []` plans none. The sheets are for
the runner to look at; say which were looked at. Exit 1 when any check fails.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "film"))
sys.path.insert(0, os.path.dirname(HERE))
import packs  # noqa: E402
import safe_io  # noqa: E402
import skill_env  # noqa: E402
import required_assets  # noqa: E402
import captions  # noqa: E402
import composition  # noqa: E402
import timing_checks  # noqa: E402
import prop_layout  # noqa: E402

LOGO_IMBALANCE_PX = 12   # recorded: within about 8 px through the hold (EL-3)
BRIGHT_RATIO = 0.85      # recorded: the lowest genuine reading was near 0.87 of the reference (BR-1)
HOLD_S = {"screen": 2.0, "prop": 1.5, "live": 1.5}  # PA-1
BALANCE_FRAC = 0.05      # outer margins differ by at most 5% of the frame width (CO-1)
KEY_GROUP_FRAC = 0.5     # the product group spans half the frame width or more at a key moment (CO-8; provisional)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def audio_rows(F, mp4, older, no_transcript, chk, kept=False, rs=None, job_argv=()):
    """The checks that listen to the render: its transcript (VO-4) and audio_check.py. Returns the audio warnings. rs:
    the job's rules (packs.rules(job, ...); the default story's with none); job_argv: --job <file> for the two
    scripts, so they read the job's rules too."""
    warns = []
    rs = packs.rules() if rs is None else rs
    if not no_transcript:
        r = subprocess.run([sys.executable, os.path.join(HERE, "transcript.py"), "--film", F, "--wav", mp4, "--house-sounds",
                            *packs.run_argv(), *job_argv], capture_output=True, text=True)
        try:
            tr = json.loads(r.stdout)
            cel = packs.rule_of(rs, "celebration")
            what = f"the {cel['params']['name']} celebration ({cel['rule']})" if cel else "the celebration"
            masked = [dict(d, accepted=f"masked by {what} right after it") for d in tr.get("under_celebration") or []]
            declared = [dict(a, accepted="a spelling the job file declares for it") for a in tr.get("accepted") or []]
            chk("transcript-render", "VO-4", tr["match"], tr["differences"][:5] + masked + declared, "word for word")
            if masked:
                warns.append({"id": "audio:transcript-under-celebration", "rule": "VO-4", "value": masked,
                              "note": f"the transcript passed with these words heard differently under {what} (at most one "
                                      "per reveal): at the review stop, listen to check each is the right word"})
            if declared:
                how = ("the transcript passed, with these words heard as a spelling the job file declares for them" if tr["match"]
                       else "the transcript has other differences; these words were heard as a spelling the job file declares "
                            "for them")
                warns.append({"id": "audio:transcript-heard-spelling", "rule": "VO-4", "value": declared,
                              "note": f"{how} (voice.heard_spellings): at the review stop, listen to check each is the right word"})
        except ValueError:
            chk("transcript-render", "VO-4", False, (r.stderr or r.stdout)[-300:], "word for word")
    r = subprocess.run([sys.executable, os.path.join(HERE, "audio_check.py"), "--film", F, "--mp4", mp4, *packs.run_argv(), *job_argv]
                       + (["--older-film"] if older else []) + (["--kept-script"] if kept else []),
                       capture_output=True, text=True)
    try:
        ac = json.loads(r.stdout)
        for c in ac["checks"]:
            chk("audio:" + c["id"], c["rule"], c["pass"], c["value"], c["target"])
        return warns + [dict(w, id="audio:" + w["id"]) for w in ac.get("warnings") or []]
    except ValueError:
        chk("audio", "QA-2", False, (r.stderr or r.stdout)[-300:], "audio_check.py ran")
        return warns


def picture_md5(mp4):
    """The md5 of the video stream's packets, copied and never decoded: two files with the same value hold the same frames."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", "-i", mp4, "-map", "0:v:0",
                        "-c", "copy", "-f", "md5", "-"], capture_output=True, text=True)
    return r.stdout.strip().partition("=")[2] or None


def caption_zone_row(planned, measured, in_scrim, look):
    """The CO-10 check row, in either cut: fails when a prop or overlay reaches the caption scrim on a mask frame, when
    a mask frame is missing, and ("not planned") when the plan gives no frame to measure."""
    target = (f"on mask frames no prop or overlay reaches the caption scrim (from y {look['height'] - look.get('scrim_px', 0)}): "
              "the captions' dark band would cover it")
    if not planned:
        return {"id": "props-in-caption-zone", "rule": "CO-10", "pass": False, "value": "not planned",
                "target": "qa-plan layout_times or key_moments"}
    return {"id": "props-in-caption-zone", "rule": "CO-10", "pass": bool(measured and not in_scrim), "value": in_scrim, "target": target}


OVER_CARD = re.compile(r"makeEndCard\([^)]{0,400}\bover:\s*true")
FILM_JS_CAP = 2 * safe_io.MB


def strip_js_comments(src):
    """src without /* */ and // comments, in one pass (string literals are not parsed: a "//" inside one cuts the
    rest of its line, which can only hide an over card, never invent one)."""
    out, i, n = [], 0, len(src)
    while i < n:
        a, b = src.find("/*", i), src.find("//", i)
        if a < 0 and b < 0:
            out.append(src[i:])
            break
        if b < 0 or 0 <= a < b:
            out.append(src[i:a])
            e = src.find("*/", a + 2)
            i = n if e < 0 else e + 2
        else:
            out.append(src[i:b])
            e = src.find("\n", b)
            i = n if e < 0 else e
    return "".join(out)


def card_over_shot(F):
    """Whether the end card of the film fades up over its last shot (makeEndCard with { over: true }, SW-10)."""
    try:
        src = safe_io.read_text(os.path.join(F, "src", "film.js"), F, FILM_JS_CAP)
    except (safe_io.UnsafePath, OSError, UnicodeDecodeError):
        return False
    return bool(OVER_CARD.search(strip_js_comments(src)))


def end_logo(F, mp4, qd, ec, look, cap_top, top_line):
    """EL-3 every 0.5 s through the end card, measured on end-card frames (only the card on black, visual.endcard):
    the film's last shot holds under the card (SW-10), so a bright item there is never read as the logo. A film whose
    card does not fade in over its shot also gets one row read on the render itself, at the end of the hold."""
    import visual
    times, t = [], ec["from"]
    while t <= ec["to"] + 1e-9:
        times.append(t)
        t = round(t + 0.5, 3)
    floor = captions.logo_floor(look, cap_top)
    try:
        frames = visual.endcard(F, times, os.path.join(qd, "endcard"))
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
        return False, [{"found": False, "error": f"end-card frames could not be made: {e}"[:400]}]
    rows = [visual.logo(mp4, cap_top, t, top_line, floor, image=visual.load(f)) for t, f in zip(times, frames)]
    if not card_over_shot(F) and times:
        rows.append({**visual.logo(mp4, cap_top, times[-1], top_line, floor), "frame": "render"})
    worst = max((x["imbalance"] for x in rows if x.get("found")), default=None)
    return len(frames) == len(times) and worst is not None and worst <= LOGO_IMBALANCE_PX, rows


def balance_row(ok, value, lim, older, measured=True):
    """([the group-balance row], [warnings]) for CO-1 on every layout time and contact-sheet frame. An older film (the
    job file's older_film: true) was approved when only its layout times were measured: a frame that fails only
    because it is on the contact sheet is a warning for it, as the named-object rows are. Its layout times still gate,
    and `measured` False (a mask frame could not be made) fails every film: the warning never hides a missing measure."""
    target = (f"outer margins within {lim:.0f} px of each other on every layout time and every contact-sheet frame, measured "
              "on mask frames")
    rows = value if isinstance(value, list) else []
    off = lambda x: bool(x.get("objects")) and abs(x["left_margin"] - x["right_margin"]) > lim  # noqa: E731
    sheet_only = [x for x in rows if x.get("from") == "contact" and off(x)]
    planned_bad = [x for x in rows if x.get("from") != "contact" and off(x)]
    if not measured:
        # a mask frame is missing: nothing here was measured whole, so it fails for any film (QA-2)
        return [{"id": "group-balance", "rule": "CO-1", "pass": False,
                 "value": {"note": "not measured: a mask frame is missing", "rows": rows or value}, "target": target}], []
    if older and not ok and rows and sheet_only and not planned_bad:
        return ([{"id": "group-balance", "rule": "CO-1", "pass": True, "value": [x for x in rows if x.get("from") != "contact"], "target": target}],
                [{"id": "group-balance", "rule": "CO-1", "value": sheet_only,
                  "note": "this is an older film, approved when only its layout times were measured, so these contact-sheet "
                          f"frames are a warning, not a failure: they lack {target}"}])
    return [{"id": "group-balance", "rule": "CO-1", "pass": bool(ok), "value": value, "target": target}], []


def contact_times(plan, T, rs=None):
    """qa-plan contact_times plus the midpoint of the line naming the product (SW-10: the line ahead of the closing one, in
    timing.json), so the contact sheet always has the frame the closing shot is checked on, and the middle of each
    inner-fill window of the rules rs (the job's; the default story's with none)."""
    times = list(plan.get("contact_times") or [])
    words = [w for w in (T.get("words") if isinstance(T, dict) else None) or []
             if isinstance(w, dict) and all(isinstance(w.get(k), (int, float)) and not isinstance(w.get(k), bool) for k in ("line", "start", "end"))]
    lines = sorted({w["line"] for w in words})
    if len(lines) >= 2:
        own = [w for w in words if w["line"] == lines[-2]]
        mid = round((min(w["start"] for w in own) + max(w["end"] for w in own)) / 2, 2)
        if not any(abs(t - mid) < 0.05 for t in times if isinstance(t, (int, float))):
            times = sorted(times + [mid])
    for rule in packs.rules() if rs is None else rs:
        rows = plan.get(rule["params"]["plan_key"]) if rule["type"] == "inner-fill" else None
        for w in (rows if isinstance(rows, list) else [])[:timing_checks.MAX_ROWS]:
            if isinstance(w, dict) and all(timing_checks.number(w.get(k)) for k in ("from", "to")):
                mid = round((w["from"] + w["to"]) / 2, 2)
                if not any(abs(t - mid) < 0.05 for t in times if isinstance(t, (int, float))):
                    times = sorted(times + [mid])
    return times


def text_rows(text_checks, job, template=(), rs=None):
    """(rows, warnings) from text_check film's checks and its script-template warnings (SW-9). Older films and reused
    approved audio, which the job file alone says, keeps its approved script and its approved voice: a failed row of a
    brand rule marked kept_exempt (rs, the job's rules; the default story's with none) and a failed spoken-copy row are
    warnings for it, not failures, and its template departures are not listed."""
    import text_check
    job = job if isinstance(job, dict) else {}
    exempt = job.get("older_film") is True or bool((job.get("audio") or {}).get("reuse_from"))
    kept = text_check.kept_exempt(packs.rules() if rs is None else rs) | {"spoken-copy"}
    rows, warns = [], []
    for c in text_checks:
        if exempt and c["id"] in kept:
            if not c["pass"]:
                warns.append({"id": "text:" + c["id"], "rule": c["rule"], "value": c["detail"], "note": "an older film, or one "
                              "reusing approved audio, keeps the approved script, so this is a warning, not a failure"})
        else:
            rows.append({"id": "text:" + c["id"], "rule": c["rule"], "pass": bool(c["pass"]), "value": c["detail"], "target": ""})
    if not exempt:
        warns += [{"id": "text:" + w["id"], "rule": w["rule"], "value": w["detail"]} for w in template]
    return rows, warns


def out_of(F):
    """The output folder a film folder sits in (<out>/videos/<film>)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(F)))


def template_rows(F, job, state):
    """text_check's SW-9 warnings for user_script.txt against the template of the job's active feature modules
    (packs.template), so a beat of a feature the demo lacks is never listed as missing."""
    import text_check
    job = job if isinstance(job, dict) else {}
    try:
        script = safe_io.read_text(os.path.join(F, "user_script.txt"), F)
    except (OSError, ValueError, safe_io.UnsafePath) as e:
        return [{"id": "script-template", "rule": "SW-9", "detail": f"user_script.txt could not be read: {e}"}]
    paras = [p.strip() for p in script.split("\n\n") if p.strip()]
    try:
        tpl = packs.template(job, state, out_of(F))
    except packs.PackError as e:
        return [{"id": "script-template", "rule": "SW-9", "detail": f"the script template could not be built: {e}"}]
    return text_check.template_warnings(paras, tpl)


def required_tap_row(F, job, state):
    """The row of the required-tap rule among the job's brand and active feature rules (packs.rules(job, ...)) for
    this cut's plan.json; None when no active rule asks for a tap, and for older films and reused approved audio, which
    the job file alone says, as promo.py required_tap_refusal does. Interactively, the opt-out the brief approval
    stored in state.json gets checked a second time (text_check.recorded_opt_out); headless mode never reads it, so the
    job's features.off alone turns the rule's feature module off."""
    job = job if isinstance(job, dict) else {}
    tap = packs.rule_of(packs.rules(job, state, out_of(F)), "required-tap")
    if tap is None or job.get("older_film") is True or (job.get("audio") or {}).get("reuse_from"):
        return None
    import text_check
    p = tap["params"]
    target = (f"a {p['kind']} tap" + (" after the film's first tap" if p["skip_first"] else "")
              + f", from {p['from_share'][0]}/{p['from_share'][1]} of the time before the logo cut, and before the cut, unless "
              + ("the job's features.off turns its feature module off" if packs.headless() else
                 "the approved brief switches it off and says why"))
    try:
        with open(os.path.join(F, "plan.json"), encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as e:
        return {"id": tap["check"], "rule": tap["rule"], "pass": False, "value": f"plan.json: {e}", "target": target}
    c = text_check.required_tap(tap, plan, *((False, "") if packs.headless() else text_check.recorded_opt_out(state)))
    return {"id": c["id"], "rule": c["rule"], "pass": c["pass"], "value": c["detail"], "target": target}


def feature_rows(F, job, state):
    """The feature-data row (QA-2), when the brand declares a source adapter: fails when the feature data cannot be
    used (packs.feature_data), which makes every feature module count as active. The story-selected and story-ready
    rows (SW-9, packs.story_rows), when the brand has stories. And the tap-kinds row (MU-10): each plan.json tap is a
    kind the brand or one of its active feature modules declares (it passes with no taps). None for older films and
    reused approved audio, which keep the plan they have."""
    job = job if isinstance(job, dict) else {}
    out, rows = out_of(F), []
    if job.get("older_film") is True or (job.get("audio") or {}).get("reuse_from"):
        return rows
    b = packs.load_brand(job)
    if packs.adapters(b, "source"):
        data, why, _ = packs.feature_data(job, state, out, b)
        rows.append({"id": "feature-data", "rule": "QA-2", "pass": data != "unreadable", "value": f"{data}: {why}",
                     "target": "the feature data is the export the host staged (headless) or the one the brief's fetch "
                               "part pinned (interactive), or there is none"})
    for r in packs.story_rows(job, state, out):
        rows.append({"id": r["id"], "rule": r["rule"], "pass": r["pass"], "value": r["detail"],
                     "target": "one story the job's story key or the feature data names, and a ready one (not a slot)"})
    try:
        with open(os.path.join(F, "plan.json"), encoding="utf-8") as fh:
            taps = json.load(fh).get("taps")
    except (OSError, ValueError, AttributeError):
        taps = None
    offered = packs.tap_kinds(job, state, out)
    kinds = [str(x.get("kind", "phone")) if isinstance(x, dict) else "not a tap" for x in taps] if isinstance(taps, list) else []
    off = sorted({k for k in kinds if k not in offered})
    rows.append({"id": "tap-kinds", "rule": "MU-10", "pass": not off,
                 "value": f"kinds no active feature module declares: {', '.join(off)}" if off else (sorted(set(kinds)) or "no taps"),
                 "target": f"each plan.json tap is one of {', '.join(sorted(offered))}"})
    return rows


def rendered_audio_row(F, mp4, older, layers=()):
    """(the rendered-audio row, None), or (None, a warning) for an older film: the render's own audio against the mix
    its page plays (rendered_audio.py, MU-10), the job's sound `layers` among it. An older film's bed is its page's own
    el-bgm WAV in assets/bgm/; with no such element its audio is not checked, which the warning says."""
    import rendered_audio  # numpy: only a run needs it, not the record helpers here
    dur, impacts, taps = rendered_audio.inputs(F)
    bed = rendered_audio.page_bed(F) if older else rendered_audio.BED
    if bed is None:
        return None, {"id": "rendered-audio", "rule": "MU-10", "value": "not checked",
                      "note": "this is an older film whose page plays no bed WAV from assets/bgm/ as el-bgm, so its rendered "
                              "audio is not checked against a mix"}
    res = rendered_audio.check(F, mp4, dur, impacts, taps, bed, layers=layers)
    if older and not res["pass"]:
        return None, {"id": "rendered-audio", "rule": "MU-10", "value": res["value"],
                      "note": "this is an older film, so this is a warning, not a failure: its render's audio is not the mix "
                              "its page plays"}
    return {"id": "rendered-audio", "rule": "MU-10", "pass": res["pass"], "value": res["value"], "target": res["target"]}, None


MAX_LISTED = 20       # problems listed in the motion-sounds row; the rest are counted
MAX_PROBLEM_CHARS = 200


def _motion_sound_problems(F, plan, mp4_sha):
    """(problems, before_mix) for motion_sounds_row: problems with the plan, and the problems a full round before the
    house-sounds mix may carry as a warning (no house-sounds.json yet, one written for an earlier round, or a render that
    is not its mix), which the qa step's mix and audio-only round then answer."""
    sys.path.insert(0, os.path.join(os.path.dirname(HERE), "audio"))
    import motion_sounds
    planned = motion_sounds.planned_events(plan)
    if planned is None:
        return ["not planned: qa-plan.json has no motion_events"], []
    hs, rep = os.path.join(F, "house-sounds.json"), os.path.join(F, "qa", "house-sounds.json")
    if not safe_io.exists(hs, F):
        return [], (["no house-sounds.json yet"] if planned else [])
    raw = safe_io.read_bytes(hs, F, cap=4 * safe_io.MB)
    probs = motion_sounds.coverage_problems(planned, json.loads(raw.decode("utf-8")))
    if probs or not planned:
        return [], probs
    report = safe_io.read_json(rep, F, cap=4 * safe_io.MB) if safe_io.exists(rep, F) else None
    report = report if isinstance(report, dict) else {}
    if report.get("out_sha256") != mp4_sha:
        return [], ["renders/video.mp4 is not the house-sounds mix (qa/house-sounds.json out_sha256)"]
    if report.get("events_sha256") != hashlib.sha256(raw).hexdigest():
        return [], ["house-sounds.json is not the events file this render was mixed from (qa/house-sounds.json "
                    "events_sha256): mix again"]
    placed = report.get("events") if isinstance(report.get("events"), list) else []
    placed = [(r.get("kind"), r.get("t")) for r in placed[:motion_sounds.MAX_EVENTS]
              if isinstance(r, dict) and motion_sounds._num(r.get("t"))]
    return [], motion_sounds.unmatched(planned, placed, "qa/house-sounds.json, what the mix placed")


def _listed(probs):
    probs = [p if len(p) <= MAX_PROBLEM_CHARS else p[:MAX_PROBLEM_CHARS - 3] + "..." for p in probs]
    return probs[:MAX_LISTED] + [f"and {len(probs) - MAX_LISTED} more"] if len(probs) > MAX_LISTED else probs


def motion_sounds_row(F, plan, mp4_sha, job, audio_only):
    """(the motion-sounds row, None) or (None, a warning), MU-12: each landing in the bag and each key move into the phone or out
    of it that qa-plan motion_events lists is a sound the mix plays from <film>/house-sounds.json (after its merge, none
    held back), and the render is that file's mix (qa/house-sounds.json: out_sha256 the render, events_sha256 that
    file, each planned event among the events it placed). This is a declaration check: rendered-audio hears the mix.
    On a full round, which comes before the qa step's mix, what the mix answers (house-sounds.json missing, stale or not
    yet mixed) is a warning; on the audio-only round after the mix it fails. A plan with no motion_events fails either
    way. Older films and reused approved audio, which the job file alone says, gets a warning for any problem."""
    job = job if isinstance(job, dict) else {}
    exempt = job.get("older_film") is True or bool((job.get("audio") or {}).get("reuse_from"))
    target = ("qa-plan motion_events lists each landing in the bag and each key move into the phone or out of it ([] when none); "
              "each is a sound of its kind, within 0.1 s, that the mix plays from house-sounds.json, none held back because "
              "it lands on a word; the render is that file's mix")
    try:
        probs, before_mix = _motion_sound_problems(F, plan, mp4_sha)
    except (ValueError, OverflowError, RecursionError, SystemExit) as e:
        probs, before_mix = [" ".join(str(e).split()) or type(e).__name__], []
    if before_mix and not probs and not audio_only and not exempt:
        return None, {"id": "motion-sounds", "rule": "MU-12", "value": _listed(before_mix),
                      "note": "the house sounds go on after the picture passes: the qa step writes house-sounds.json, mixes "
                              "them and its audio-only round must pass this check before the cut can be done or delivered"}
    probs = _listed(probs + before_mix)
    if exempt and probs:
        return None, {"id": "motion-sounds", "rule": "MU-12", "value": probs,
                      "note": "an older film, or one reusing approved audio, keeps the audio it has, so this is a warning, not a failure"}
    return {"id": "motion-sounds", "rule": "MU-12", "pass": not probs,
            "value": probs or "every planned motion event is a sound in this render's house-sounds mix", "target": target}, None


# re-run in an audio-only round, with the brand's required-tap row (audio_ids): the taps' sounds are in the mix, so
# that tap is checked again too
AUDIO_IDS = ("audio", "transcript-render", "render-size", "render-duration", "frames-unchanged", "film-audio", "rendered-audio",
             "motion-sounds", "feature-data", "tap-kinds")


def audio_ids(rs=None):
    tap = packs.rule_of(packs.rules() if rs is None else rs, "required-tap")
    return AUDIO_IDS + ((tap["check"],) if tap else ())


def audio_only(prior, checks, warnings, same_picture, rs=None):
    """The record of an audio-only round (QA-3): the last full QA's picture checks with this round's audio checks in
    place of the old ones. `prior` is the qa.json before this round (None when there is none). Its picture checks are
    kept as they were, passed or failed: a picture check that failed in the full QA is still failed after a round that
    changed only the mix, so the record, and the failed checks the review stop shows from it, never drop one. The
    picture is proven the same (frames-unchanged) only against a full QA that passed."""
    has = isinstance(prior, dict) and bool(prior.get("checks"))
    ids = audio_ids(rs)
    mine = lambda c: c["id"] in ids or c["id"].startswith("audio:")
    kept = [c for c in prior["checks"] if isinstance(c, dict) and "id" in c and not mine(c)] if has else []
    held = [c["id"] for c in kept if not c.get("pass")]
    ok = has and not prior.get("failed")
    rows = kept + checks + [
        {"id": "frames-unchanged", "rule": "QA-3", "pass": bool(ok and same_picture),
         "value": "the same video stream as the last render that passed QA" if ok and same_picture else
                  "no full QA has run on this film: run run_qa.py without --audio-only" if not has else
                  f"the last QA's picture checks did not all pass ({', '.join(held[:12])}): they are kept here as failed; fix them "
                  "and run run_qa.py without --audio-only" if held else
                  "no full QA has passed on this film: run run_qa.py without --audio-only" if not ok else
                  "the picture differs from renders/last-passed.mp4: run run_qa.py without --audio-only",
         "target": "the video stream is byte for byte the one the last full QA checked"}]
    return rows, [w for w in (prior.get("warnings") or [] if has else []) if not mine({"id": str(w.get("id", ""))})] + warnings


def trace_argv(film, out):
    """The motion trace's command for film: with the run's brand pack's earlier names for the page globals and kit marks
    (compat.names), so a film built on an earlier kit is traced too."""
    names = packs.compat_names()
    return ["node", os.path.join(HERE, "trace.mjs"), "--film", film, "--out", out,
            *(["--names", json.dumps(names, sort_keys=True)] if names else [])]


def main():
    skill_env.check("run_qa.py")
    import visual  # numpy and Pillow: only a run needs them, not the record helpers above
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--cut", required=True, choices=("horizontal", "vertical"))
    ap.add_argument("--no-transcript", action="store_true")
    ap.add_argument("--audio-only", action="store_true",
                    help="a round that changed only the mix (QA-3): the audio checks, plus proof that the picture is the one "
                         "the last full QA checked; that QA's picture checks are kept")
    ap.add_argument("--job", help="the job file: whether qa-plan removed_assets is open to this run (review.removed_assets)")
    a = ap.parse_args()
    F = os.path.abspath(a.film)
    mp4 = os.path.join(F, "renders", "video.mp4")
    load = lambda n: json.load(open(os.path.join(F, n), encoding="utf-8"))
    look, T, plan = load("look.json"), load("timing.json"), load("qa-plan.json")
    qd = os.path.join(F, "qa")
    os.makedirs(qd, exist_ok=True)
    checks, sheets = [], []
    job = None
    if a.job and os.path.isfile(a.job):
        try:
            with open(a.job, encoding="utf-8") as fh:
                job = json.load(fh)
        except ValueError:
            job = None
    sys.path.insert(0, os.path.dirname(HERE))
    import stinger
    import house_sounds
    try:
        packs.select_job(job if isinstance(job, dict) else {})
    except packs.PackError as e:
        sys.exit(f"brand pack: {e}")
    # only the job file can say a film is older; no file in the film folder relaxes a check. The hint is words for a
    # failing check's row and changes nothing
    older = isinstance(job, dict) and job.get("older_film") is True
    older_hint = "" if older else stinger.older_hint(F)
    reused = isinstance(job, dict) and bool((job.get("audio") or {}).get("reuse_from"))

    def chk(cid, rule, ok, value, target):
        checks.append({"id": cid, "rule": rule, "pass": bool(ok), "value": value, "target": target})

    info = visual.probe(mp4)
    chk("render-size", "QA-1", (info["width"], info["height"]) == (look["width"], look["height"]),
        [info["width"], info["height"]], [look["width"], look["height"]])
    chk("render-duration", "QA-1", abs(info["duration"] - T["DUR"]) <= 1 / info["fps"] + 0.02, info["duration"], T["DUR"])
    vertical = look["height"] > look["width"]
    # MU-10: the page of the film plays the narration and the bed and, at a planned impact (MU-9), that impact's own sound,
    # and the job's own sound layers (MU-16), and nothing else, so no other tap sound can ride beside them. Run on an
    # audio-only round too: the mix is the page
    import sound_layers
    layers, layer_probs = sound_layers.film_layers(job, F)
    extra = house_sounds.film_index_problems(
        F, T["DUR"],
        [e.get("t") for e in (plan.get("impacts") if isinstance(plan.get("impacts"), list) else []) if isinstance(e, dict)],
        [x.get("t") for x in (T.get("taps") if isinstance(T.get("taps"), list) else []) if isinstance(x, dict)], layers) + layer_probs
    film_audio = ("film-audio", "MU-10", extra or "voice and bed only",
                  "index.html and compositions/captions.html, read whole as UTF-8 with every tag read as a parser reads it and "
                  "judged by the renderer's static parse (in their text no host, hidden ancestor, group, FX chain or id clash moves "
                  "an element; what script changes is checked on the render by rendered-audio), have exactly the template's two audio "
                  "elements (el-voice, el-bgm), each at volume 1 from 0 s for the film's length with no other attribute, and no other "
                  "audio element, source or unmuted video but one checked assets/sfx/ sound for each qa-plan impact (MU-9): the "
                  f"template's attributes, volume over 0 to 1, at most {house_sounds.IMPACT_MAX_S:g} s as written and as its file "
                  "decodes, inside the film, on its own track, and playing clear of every declared tap's sound; and one op- element "
                  "for each sound layer the job declares and plan.json places (MU-16), its bytes the job's file, at the job's "
                  f"level, an effect's hit within {sound_layers.ONSET_TOL_S:g} s of its event (MU-15) and over "
                  f"{sound_layers.TAP_CLEAR_S:g} s from every declared tap")
    if not (extra and older):
        chk(*film_audio[:2], not extra, *film_audio[2:])
    film_audio_warning = [{"id": film_audio[0], "rule": film_audio[1], "value": extra,
                           "note": "this is an older film, so this is a warning, not a failure: it lacks " + film_audio[3]}] if extra and older else []
    # the render's own audio against that page's mix: what a script or the engine changed, which the page cannot show
    ra_row, ra_warning = rendered_audio_row(F, mp4, older, layers)
    if ra_row:
        checks.append(ra_row)
    film_audio_warning += [ra_warning] if ra_warning else []
    ms_row, ms_warning = motion_sounds_row(F, plan, sha(mp4), job, a.audio_only)
    if ms_row:
        checks.append(ms_row)
    film_audio_warning += [ms_warning] if ms_warning else []
    out_dir = os.path.dirname(os.path.dirname(F))
    sj = os.path.join(out_dir, "state.json")
    state = json.load(open(sj, encoding="utf-8")) if os.path.isfile(sj) else {}
    entry = required_tap_row(F, job, state)
    if entry:
        checks.append(entry)
    checks += feature_rows(F, job, state)
    stories = any(c["id"] == "story-selected" for c in checks)
    jd = job if isinstance(job, dict) else {}
    rs = packs.rules(jd, state, out_of(F))
    job_argv = ["--job", os.path.abspath(a.job)] if job is not None else []
    if a.audio_only:
        warns = audio_rows(F, mp4, older, a.no_transcript, chk, reused, rs, job_argv) + film_audio_warning
        pq, base = os.path.join(qd, "qa.json"), os.path.join(F, "renders", "last-passed.mp4")
        try:
            with open(pq, encoding="utf-8") as fh:
                prior = json.load(fh)
        except (OSError, ValueError):
            prior = None
        now = picture_md5(mp4)
        rows, warns = audio_only(prior, checks, warns, os.path.isfile(base) and now is not None and now == picture_md5(base), rs)
        prior = prior if isinstance(prior, dict) else {}
        record(F, qd, mp4, T, {"cut": a.cut, "render": mp4, "render_sha256": sha(mp4), "engine": prior.get("engine"), "checks": rows,
                               "failed": [c["id"] for c in rows if not c["pass"]], "sheets": prior.get("sheets") or [],
                               "warnings": warns, "removed_assets": prior.get("removed_assets") or [], "older_film": older,
                               "audio_only": True, "features_checked": True, "stories_checked": stories})
    sheets.append(visual.sheet(mp4, contact_times(plan, T, rs), os.path.join(qd, "contact-sheet.jpg"), safe=vertical)["sheet"])
    for i, c in enumerate(plan.get("cuts", []), 1):
        sheets.append(visual.strip(mp4, os.path.join(qd, f"strip-cut-{i:02d}-{c}.jpg"), c)["sheet"])
    for i, c in enumerate(plan.get("taps", []), 1):
        sheets.append(visual.strip(mp4, os.path.join(qd, f"strip-tap-{i:02d}-{c}.jpg"), c, before=0.6, after=0.6)["sheet"])

    r = subprocess.run([sys.executable, os.path.join(HERE, "text_check.py"), "film", F, *packs.run_argv(), *job_argv],
                       capture_output=True, text=True)
    tc = json.loads(r.stdout)
    text, text_warnings = text_rows(tc["checks"], job, template_rows(F, job, state), rs)
    checks += text
    audio_warnings = audio_rows(F, mp4, older, a.no_transcript, chk, reused, rs, job_argv)

    ec = plan.get("end_card") or {}
    cap_top = look.get("caption_text_top", 959 if not vertical else 1400)
    top_line = (look.get("safe") or {}).get("top", 0) if vertical else 0
    if ec.get("from") is not None:
        ok, rows = end_logo(F, mp4, qd, ec, look, cap_top, top_line)
        chk("logo-centred", "EL-3", ok, rows, f"top margin and caption gap within {LOGO_IMBALANCE_PX} px")
    ref = plan.get("reference") or {}
    subjects = plan.get("subjects") or []
    if subjects and (ref.get("box") or all((s.get("reference") or {}).get("box") for s in subjects)):
        rows = []
        for s in subjects:
            # each subject against its own bright frame when it has one (a dark item is not compared with a white screen)
            r = s.get("reference") or ref
            base = visual.luma(mp4, r["t"], r["box"])
            rows.append({"t": s["t"], "label": s.get("label"), "reference_t": r["t"],
                         "ratio": round(visual.luma(mp4, s["t"], s["box"]) / max(base, 1e-6), 3)})
        low = min(rows, key=lambda x: x["ratio"])
        chk("subject-brightness", "BR-1", low["ratio"] >= BRIGHT_RATIO, rows, f"every settled subject >= {BRIGHT_RATIO} of its reference")
    else:
        chk("subject-brightness", "BR-1", False, "not planned", "qa-plan subjects and a reference (shared or per subject)")
    if plan.get("holds"):
        rows = []
        for h in plan["holds"]:
            kind = h.get("kind", "screen")
            if kind == "live":
                # a live clip or a spinning prop moves on purpose: only its time on screen is checked
                got = round(h["end"] - h["start"], 2)
            else:
                got = visual.settled(mp4, h["start"], h["end"], h["box"])
            rows.append({"label": h.get("label"), "kind": kind, "measured_s": got, "target_s": HOLD_S[kind]})
        chk("holds", "PA-1", all(x["measured_s"] >= x["target_s"] for x in rows), rows,
            "screens 2 s and props 1.5 s settled (no motion inside the box); live clips and spinning props 1.5 s on screen")
    else:
        chk("holds", "PA-1", False, "not planned", "qa-plan holds")
    keys = plan.get("key_moments") or []
    lone_runs, in_scrim, scrim_frames, balance_warnings = [], [], False, []
    sheet_times = [t for t in contact_times(plan, T, rs) if timing_checks.number(t)]
    if plan.get("layout_times") or keys:
        lt = sorted(plan.get("layout_times") or [])
        shot_times = [] if vertical else list(plan.get("contact_times") or [])  # one frame per shot, for CL-3
        times = sorted(set(lt) | {k["t"] for k in keys} | set(shot_times) | set(sheet_times))
        from PIL import Image
        frames = visual.mask(F, times, os.path.join(qd, "mask"))
        lbl = [[0, look["label_y"] - 40, 900, 140]]
        allrows = {t: visual.layout(mp4, cap_top, t, image=Image.open(f).convert("RGB"), exclude=lbl) for t, f in zip(times, frames)}
        scrim_top = look["height"] - look.get("scrim_px", 0)
        in_scrim = [{"t": t, "lowest_lit_y": y} for t, f in zip(times, frames)
                    for y in (visual.lowest_lit(Image.open(f).convert("RGB")),) if y is not None and y >= scrim_top]
        scrim_frames = len(frames) == len(times)
        if len(frames) == len(times):
            lone_runs =composition.lone_subject_runs(T["cuts"], shot_times, allrows, look["width"])
        if keys:
            kr = []
            for k in keys:
                r = allrows.get(k["t"]) or {}
                objs = r.get("objects") or []
                frac = round((objs[-1][1] - objs[0][0]) / look["width"], 3) if objs else 0.0
                kr.append({"t": k["t"], "label": k.get("label"), "group_width_frac": frac})
            chk("key-moment-size", "CO-8", len(frames) == len(times) and all(x["group_width_frac"] >= KEY_GROUP_FRAC for x in kr), kr,
                f"the item and phone group spans at least {KEY_GROUP_FRAC:.0%} of the frame width at each key moment, measured on mask frames")
        else:
            chk("key-moment-size", "CO-8", False, "not planned", "qa-plan key_moments (each tap and reveal)")
        lim = BALANCE_FRAC * look["width"]
        balanced, value = prop_layout.balance(allrows, lt, sheet_times, look["width"], BALANCE_FRAC)
        row, warned = balance_row(balanced, value, lim, older, measured=len(frames) == len(times))
        checks.extend(row)
        balance_warnings = warned
    else:
        chk("group-balance", "CO-1", False, "not planned", "qa-plan layout_times")
        chk("key-moment-size", "CO-8", False, "not planned", "qa-plan key_moments (each tap and reveal)")
    film_js = os.path.join(F, "src", "film.js")
    r = subprocess.run([sys.executable, os.path.join(HERE, "motion_lint.py"), "--json", "--plan", os.path.join(F, "qa-plan.json"), "film", film_js],
                       capture_output=True, text=True)
    try:
        ml = json.loads(r.stdout)["film"]
        chk("motion-lint", "MO-6", not ml["fails"], ml["fails"] or {"eases": ml["easeUse"]}, "the approved motion vocabulary, no never-list item")
    except (ValueError, KeyError):
        chk("motion-lint", "MO-6", False, (r.stderr or r.stdout)[-300:], "motion_lint.py ran")
    tr_out, stage_warnings = os.path.join(qd, "trace.json"), []
    r = subprocess.run(trace_argv(F, tr_out), capture_output=True, text=True, timeout=1800)
    if r.returncode != 0:
        chk("motion-trace", "MO-6", False, (r.stderr or r.stdout)[-400:], "trace.mjs traced the film (window.__pvScene and window.__pvCamera set)")
    else:
        import motion_trace
        traced = motion_trace.load(tr_out)
        names = {o.get("name") for o in traced.get("objects") or [] if isinstance(o, dict)}
        exceptions = timing_checks.exception_windows(plan, info["duration"], names)[0]
        mt = motion_trace.analyse(traced, [(w["from"], w["to"], w["object"]) for w in exceptions])
        chk("motion-trace", "MO-6", not mt["fails"], mt["fails"] or {"objects": len(mt["objects"]), "camera": mt["camera"]},
            "no spin, over-turn, shake, wobble or hard stop in the traced motion outside each qa-plan motion_exceptions "
            "window's own object")
        if exceptions:
            stage_warnings.append({"id": "motion-exceptions", "rule": "QA-9", "value": {"windows": exceptions, "excepted": mt["excepted"]},
                                   "note": "the motion gate exempted these objects in these windows, and measures nothing "
                                           "in the spans listed under excepted: look at each one in the render"})
        import stage_checks
        declared = [x.get("t") for x in (T.get("taps") or [])[:house_sounds.MAX_TAPS] if isinstance(x, dict)]
        stage_rows, sw = stage_checks.evaluate(motion_trace.load(tr_out), plan, older, older_hint, declared)
        checks.extend(stage_rows)
        fill = [r for r in packs.rules() if r["type"] == "inner-fill"]
        required = {r["check"] for r in rs if r["type"] == "inner-fill"}
        timing_rows, tw = timing_checks.evaluate(traced, plan, T, older, fill, info["duration"], required, mt["excepted"],
                                                 packs.firm_checks(jd, state, out_of(F)) & required,
                                                 [r for r in rs if r["type"] == "closing-staging"])
        checks.extend(timing_rows)
        prop_rows, pw = prop_layout.evaluate(traced, sheet_times + list(plan.get("layout_times") or [])
                                             + [k.get("t") for k in keys if isinstance(k, dict)], older)
        checks.extend(prop_rows)
        stage_warnings += sw + tw + pw
    warnings = list(audio_warnings) + stage_warnings + text_warnings + balance_warnings
    warnings += film_audio_warning
    import motion_frames
    mf = motion_frames.measure(mp4)
    if mf.get("fail"):
        warnings.append({"id": "motion-frames", "rule": "MO-6", "value": mf,
                         "note": "the render's own frames show strong shake or in-plane spin; the motion trace is the gate"})
    for run in lone_runs:
        warnings.append({"id": f"lone-subject:{run['from']:g}-{run['to']:g}", "rule": "CL-3", "value": run,
                         "note": f"one small subject alone for {run['seconds']} s (shots {run['shots']}), over the provisional "
                                 f"{composition.LONE_RUN_S:g} s: give each beat its own composition with real demo art beside the phone"})
    checks.append(caption_zone_row(bool(plan.get("layout_times") or keys), scrim_frames, in_scrim, look))
    import icon_fringe
    for x in plan.get("required_assets") or []:
        tex = os.path.realpath(os.path.join(F, str(x.get("texture"))))
        if tex.startswith(os.path.realpath(F) + os.sep) and os.path.isfile(tex):
            fr = icon_fringe.measure_file(tex)
            if fr["fringe"]:
                warnings.append({"id": f"icon-fringe:{x.get('name')}", "rule": "PT-13", "value": fr,
                                 "note": "the texture's soft edge is much lighter than the art beside it (a white fringe on the "
                                         "dark stage): use a clean source, or cut it using prep_brand_icon.py with --defringe, then look at 2x"})
            bx = icon_fringe.baked_box_file(tex)
            if bx["box"]:
                warnings.append({"id": f"baked-box:{x.get('name')}", "rule": "PT-20", "value": bx,
                                 "note": "the texture is opaque and its edge one flat black or white: the mark carries the "
                                         "box it was cut from; use a transparent source, or say why the box is the brand's own"})
    import motion_energy
    me = motion_energy.measure(mp4)
    if me is None or me["warn"]:
        warnings.append({"id": "motion-energy", "rule": "MO-5", "value": me,
                         "note": f"global motion median under {motion_energy.FLOOR}: the film may read static (the rejected cuts measured 0.85 and 0.55)"})
    import frozen_frames
    fz = frozen_frames.scan(mp4, frozen_frames.exempt_windows(plan, T, info["duration"]))
    if older and not fz["pass"]:
        warnings.append({"id": "frozen-frames", "rule": "QA-7", "value": fz,
                         "note": "this is an older film, so this is a warning, not a failure: a still run outside its title cards"})
    else:
        chk("frozen-frames", "QA-7", fz["pass"], fz,
            f"no still run of {frozen_frames.MIN_S:g} s or more outside the end card and qa-plan still_windows")
    def onscreen(art, video, window):
        r = subprocess.run(["python3", os.path.join(os.path.dirname(HERE), "pyrun.py"), "numpy-opencv",
                            os.path.join(HERE, "asset_onscreen.py"), art, video, str(window[0]), str(window[1]), "--json"],
                           capture_output=True, text=True)
        try:
            return json.loads(r.stdout)
        except ValueError:
            return {"pass": False, "error": (r.stderr or r.stdout)[-300:]}
    checks.extend(required_assets.brand_asset_checks(F, mp4, plan, state, onscreen=onscreen, job=job))
    if os.path.isfile(os.path.join(qd, "tweak.json")):
        sys.path.insert(0, os.path.join(os.path.dirname(HERE), "film"))
        import scene_tweak
        for c in scene_tweak.check(F, stage="render")["checks"]:
            chk("tweak:" + c["id"], c["rule"], c["pass"], c["value"], "scene tweak: seams and untouched scenes")
    eng = os.path.join(F, "renders", "engine.json")
    engine = json.load(open(eng, encoding="utf-8")) if os.path.isfile(eng) else None
    chk("engine-check", "QA-1", bool(engine and engine.get("pass")), engine, "engine_check.py passed before this render")
    for c in checks:
        if older_hint and not c["pass"] and c["id"] in ("audio:end-card-hold", "audio:end-stinger", "audio:end-line-start"):
            c["hint"] = older_hint
    failed = [c["id"] for c in checks if not c["pass"]]
    removed =[dict(c["value"], name=c["id"].split(":", 1)[1]) for c in checks if c["id"].startswith("asset-removed:")]
    out = {"cut": a.cut, "render": mp4, "render_sha256": sha(mp4), "engine": engine, "checks": checks, "failed": failed, "sheets": sheets,
           "warnings": warnings, "removed_assets": removed, "older_film": older, "features_checked": True,
           "stories_checked": stories}
    record(F, qd, mp4, T, out)


def record(F, qd, mp4, T, out):
    """Write qa/qa.json, with the brand the checks ran for, keep a passing render as the baseline, print the result and
    exit (1 when a check failed)."""
    failed = out["failed"]
    out = {"cut": out["cut"], "brand": packs.run_brand()["name"], **out}
    with open(os.path.join(qd, "qa.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    if not failed:
        # the baseline a later scene tweak compares untouched scenes with (scene_tweak.py prepare)
        import shutil
        shutil.copyfile(mp4, os.path.join(F, "renders", "last-passed.mp4"))
        with open(os.path.join(F, "renders", "last-passed.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": T["cuts"], "render_sha256": out["render_sha256"]}, fh)
    print(json.dumps({"failed": failed, "sheets": out["sheets"], "qa": os.path.join(qd, "qa.json")}, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
