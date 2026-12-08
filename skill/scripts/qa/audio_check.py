#!/usr/bin/env python3
"""Measured audio checks (VO-1, MU-1, MU-2, MU-11 and the brand's sound rules). No agent has listened: these numbers plus the
operator's audition are the audio QA; never report an audio check as passed "by ear".

Usage: python3 scripts/pyrun.py numpy audio_check.py --film <film dir> [--mp4 <render>]

Reads assets/voice/narration-full.wav, assets/bgm/bed.wav, assets/bgm/bed-ducked.wav and timing.json.
Checks (thresholds; references/qa.md lists them):
  narration-lufs      narration integrated loudness -16 LUFS within 0.5
  narration-peak      narration true peak at most -0.5 dBTP (a clean narration sits near -0.8)
  voice-consistency   per-line level spread at most 2.5 dB; the per-line median pitch spread is reported, not
                      gated (compare a new take against the take the operator turned down, VO-2)
  music-under-voice   voice minus music while speech is present at least 16 dB (recorded 19-20 dB)
  gap-rise            music in the speech gaps at most 4 dB above music under speech, before the bed's end fade
  music-headroom      bed (before ducking) peak at most -6 dBFS (MU-2)
  bed-from-frame-0    the ducked bed starts with the film (MU-14): one of the 0.1 s frames of its first 0.5 s is at
                      least -60 dBFS, so a bed whose own fade-in starts at 0 s passes and one that starts late (silence,
                      then music) fails; a warning for an older film
  no-clipping         zero full-scale samples in the bed, the ducked bed and the narration
  line-pauses         VO-1: inside a line, each pause heard in the placed narration exceeds the pause the take itself has
                      at that point by 0.3 s at most, both measured on the audio (voice_gaps.py: the narration the
                      render plays and the take audio_meta.json names), never from timing.json's word times; a warning
                      for older films and reused approved audio
  The brand's rules (packs.rules(), the job's with --job <job file>) add these, each under the rule's own id, and none when the brand has no such rule:
  end-sound rule:
  end-card-hold       the film ends at least the end card sound's hold beyond the logo cut, so all of the sound plays
  end-stinger         the brand's end card sound is in the ducked bed at the logo cut less its lead, at its own level,
                      with the bed silent beneath it once it is 0.2 s in: the ducked bed less the sound at its
                      place is under -60 dBFS there
  end-mix-clipping    the narration and the ducked bed summed never reach full scale
  end-line-start      the closing line begins 1.75 s past the logo cut, give or take 0.05 s
  closing-sequence name part:
  name-line-hold      the logo cut falls 1.0 s past the final word of the line ahead of the closing line (the item's name),
                      within 0.1 s: the item holds, after which the end card fades up; a warning for older films
                      (--older-film) and reused approved audio (--kept-script) when the rule is kept_exempt
  section-gap rule (its own check id; timing_checks.section_gaps on timing.json and user_script.txt):
  <the check>         no gap between consecutive spoken lines, measured end to start, exceeds the rule's max_s;
                      a gap shorter than min_s only warns; pauses inside a line and the close on the end card do not count;
                      a warning instead of a failure for older films (--older-film) and reused approved audio
                      (--kept-script). Each gap is the silence heard in the placed narration (voice_gaps.py), not the
                      gap between timing.json's word times; with no audio_meta.json segments it is the words'
  fixed-sound rule:
  tap-sounds          every tap in timing.json "taps" has the brand's sound for its kind in the ducked bed, hitting
                      as the touch happens, at its own level: on every channel the bed fits that sound within 1 dB.
                      A sound that is missing, moved, swapped or re-levelled fails. A hit during speech that sits within
                      15 dB of the voice is a warning (MU-8): tap sounds are never made quieter, so move the touch. A brand
                      with no fixed-sound rule takes no taps
  every brand:
  clip-audio         every "clip_audio" window carries its clip's own audio at the level MU-11 fixes (its peak 16.5 dB
                      under the narration's peak, 6 dB lower under words, 0.15 s fades), fitted the same way; a clip
                      with no audio track passes with a note
  The music checks above are measured on the bed less these house sounds, so they measure the music.
  mp4-clipping        with --mp4: zero full-scale samples in the render's audio
Warnings (never a failure): pitch-spread (VO-1), and impact-sound (MU-9): each qa-plan "impacts" time has a sound
that starts no more than 0.1 s from it ("not planned" when the plan has no "impacts"; [] plans none).
Writes <film>/qa/audio.json; exit 1 when a check fails.
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("audio_check.py")

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402
import stinger  # noqa: E402
import house_sounds  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import timing_checks  # noqa: E402
import voice_gaps  # noqa: E402


def load(f, root):
    with wave.open(io.BytesIO(safe_io.read_bytes(f, root, 1024 * safe_io.MB))) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    x = raw.astype(float).reshape(-1, ch) / 32768
    return x.mean(axis=1), sr, int(np.sum(np.abs(raw.astype(int)) >= 32767))


def channels(f, root):
    """(samples as an (n, channels) array in -1..1, sample rate): every channel by itself, never a downmix."""
    with wave.open(io.BytesIO(safe_io.read_bytes(f, root, 1024 * safe_io.MB))) as w:
        sr, ch = w.getframerate(), w.getnchannels()
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    return raw.astype(float).reshape(-1, ch) / 32768, sr


def ebur(f, root):
    e = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", safe_io.check_input(f, root), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
    return float(re.findall(r"I:\s+([-\d.]+) LUFS", e)[-1]), float(re.findall(r"Peak:\s+([-\d.]+) dBFS", e)[-1])


def db(a):
    return float(20 * np.log10(np.sqrt(np.mean(np.square(a))) + 1e-9)) if len(a) else -120.0


UNDER_VOICE_MIN_DB = 16.0
GAP_RISE_MAX_DB = 4.0
# calibrated against 31 ducked beds from the approved, delivered and archived films then on hand: the quietest reads
# -44.3 dBFS in its loudest 0.1 s frame of the first 0.5 s, 15.7 dB clear of this; digital silence reads -180.
# It catches a bed that starts more than 0.5 s late, not a short gap.
BED_FROM_FRAME_0_DBFS = -60.0
BED_FROM_FRAME_0_S = 0.5


def bed_from_frame_0(m, sr):
    """MU-14 on the ducked bed `m` (mono): (pass, value), passing when one 0.1 s frame of its first BED_FROM_FRAME_0_S
    is at least BED_FROM_FRAME_0_DBFS."""
    n = int(0.1 * sr)
    frames = [round(db(m[i:i + n]), 1) for i in range(0, int(BED_FROM_FRAME_0_S * sr), n)]
    loudest = max(frames) if frames else -120.0
    return len(m) >= int(BED_FROM_FRAME_0_S * sr) and loudest >= BED_FROM_FRAME_0_DBFS, {"frames_dbfs": frames, "loudest_dbfs": loudest}


def mu1(v, m, sr, T):
    """MU-1 before the ending, on 0.1 s frames of the narration `v` and the ducked bed `m` (mono): voice minus music
    under speech and music in the speech gaps minus music under speech (dB), plus the bed frames, their times and where
    the measured body ends (0.1 s past the final line ahead of the logo, or the start of the bed's fade under the
    stinger when that comes first)."""
    n = min(len(v), len(m))
    N = int(0.1 * sr)
    fr = lambda x: np.array([np.sqrt(np.mean(x[i:i + N] ** 2)) for i in range(0, n - N, N)])
    V, M = fr(v), fr(m)
    t = np.arange(len(V)) * 0.1
    logo = T["cuts"][-2]
    before = [w["end"] for w in T["words"] if w["start"] < logo]
    lift_from = min((max(before) + 0.1) if before else logo, stinger.place(logo)[1])
    sp = V > 10 ** (-34 / 20)
    body = (t > 1.0) & (t < lift_from)
    under = db(M[sp & body])
    gaps = db(M[~sp & body])
    return round(db(V[sp & body]) - under, 2), round(gaps - under, 2), M, t, lift_from


def pitch_level(x, sr, a, b):
    seg = x[int(a * sr):int(b * sr)]
    N, H = int(0.04 * sr), int(0.01 * sr)
    lo, hi = int(sr / 260), int(sr / 60)
    f0, pw = [], []
    for i in range(0, len(seg) - N, H):
        fr = seg[i:i + N]
        e = np.sqrt((fr ** 2).mean())
        if e < 10 ** (-38 / 20):
            continue
        pw.append(e * e)
        c = np.correlate(fr - fr.mean(), fr - fr.mean(), "full")[N - 1:]
        if c[0] <= 0:
            continue
        c = c / c[0]
        k = lo + int(np.argmax(c[lo:hi]))
        if c[k] > 0.5:
            f0.append(sr / k)
    return (float(np.median(f0)) if f0 else None), (float(10 * np.log10(np.mean(pw))) if pw else None)


STINGER_RESIDUAL_MAX_DB = -60.0


def end_checks(v, m, sr, T, st):
    """MU-5 on the narration `v`, the ducked bed `m` and the decoded stinger `st`, each an (n, channels) array at one
    rate: [(id, pass, value, target)] for the end card's hold, the stinger in position over a silent bed, and the mix.
    Every channel is checked by itself (the worst one is the result), so a swapped, dropped or inverted channel cannot
    cancel out of a downmix; a one-channel narration plays on every channel."""
    logo, dur = T["cuts"][-2], T["DUR"]
    start, _, silent = stinger.place(logo)
    hold = round(dur - logo, 3)
    need = stinger.end_hold_s()
    out = [("end-card-hold", hold >= need - 0.005, hold, f">= {need} s past the logo cut")]
    a0, k0 = int(round(start * sr)), int(round(silent * sr))
    k1 = min(len(m), a0 + len(st))
    if sr != stinger.SR or m.shape[1] != st.shape[1] or a0 < 0 or k1 - k0 < sr:
        why = (f"the bed is {sr} Hz, not {stinger.SR}" if sr != stinger.SR else
               f"the bed has {m.shape[1]} channel(s), the stinger {st.shape[1]}" if m.shape[1] != st.shape[1] else
               "less than 1 s of the stinger fits after the logo cut")
        out.append(("end-stinger", False, {"note": why}, "the stinger in position"))
    else:
        want = st[k0 - a0:k1 - a0]
        per = [round(db(m[k0:k1, c] - want[:, c]), 2) for c in range(st.shape[1])]
        out.append(("end-stinger", max(per) <= STINGER_RESIDUAL_MAX_DB,
                    {"residual_db": max(per), "residual_db_per_channel": per, "stinger_db": round(db(want), 2),
                     "bed_db": round(db(m[k0:k1]), 2), "start_s": round(start, 3),
                     "bed_silent_from_s": round(silent, 3), "seconds_checked": round((k1 - k0) / sr, 2)},
                    f"on every channel, the ducked bed minus the stinger from {start:.2f} s is <= {STINGER_RESIDUAL_MAX_DB:g} dBFS "
                    f"from {silent:.2f} s (the stinger present, at its own level, over a silent bed)"))
    n = min(len(v), len(m))
    mix = np.abs(m[:n] + (v[:n] if v.shape[1] == m.shape[1] else v[:n, :1]))
    per = [int(np.sum(mix[:, c] >= 32767 / 32768)) for c in range(mix.shape[1])]
    out.append(("end-mix-clipping", sum(per) == 0,
                {"full_scale_samples": sum(per), "full_scale_samples_per_channel": per,
                 "peak_dbfs": round(float(20 * np.log10(mix.max() + 1e-9)), 2) if mix.size else None},
                "0 full-scale samples on any channel of narration plus bed"))
    words = [w for w in T.get("words") or [] if isinstance(w, dict) and house_sounds.number(w.get("start"))]
    closing = max(((x.get("line") or 0) for x in words), default=None)
    last = [w["start"] for w in words if w.get("line") == closing]
    want = logo + stinger.END_LINE_AFTER_LOGO_S
    off = round(min(last) - want, 3) if last else None
    out.append(("end-line-start", off is not None and abs(off) <= stinger.END_LINE_TOL_S + 1e-6,
                {"starts_s": min(last) if last else None, "want_s": round(want, 3), "off_s": off},
                f"the closing line starts {stinger.END_LINE_AFTER_LOGO_S} s past the logo cut "
                f"({stinger.END_LINE_AFTER_LOGO_S + stinger.lead_s():.2f} s into the stinger), within {stinger.END_LINE_TOL_S} s"))
    return out


def name_line_check(T):
    """SW-10 on timing.json `T`: (pass, value, target) for the product's name line, the line before the closing one:
    the item holds stinger.NAME_HOLD_S after its last word, then the bumper fades in, so the logo cut is that long
    after it, within stinger.NAME_HOLD_TOL_S."""
    words = [w for w in T.get("words") or [] if isinstance(w, dict) and all(house_sounds.number(w.get(k)) for k in ("line", "end"))]
    cuts = T.get("cuts") if isinstance(T.get("cuts"), list) else []
    lines = sorted({w["line"] for w in words})
    target = (f"the logo cut {stinger.NAME_HOLD_S:g} s after the name line's last word ends, within {stinger.NAME_HOLD_TOL_S:g} s "
              "(the item holds, then the bumper fades in as the shot fades to black)")
    if len(cuts) < 3 or not house_sounds.number(cuts[-2]) or len(lines) < 2:
        return False, {"note": "timing.json needs a logo cut and a line before the closing line"}, target
    logo, name = cuts[-2], lines[-2]
    end = max(w["end"] for w in words if w["line"] == name)
    off = round(logo - end - stinger.NAME_HOLD_S, 3)
    return abs(off) <= stinger.NAME_HOLD_TOL_S + 1e-6, {"line": name, "ends_s": round(end, 3), "logo_cut_s": logo,
                                                         "hold_s": round(logo - end, 3), "off_s": off}, target


def script_paragraphs(F):
    """The number of paragraphs in the film's user_script.txt, or None when it cannot be read."""
    try:
        script = safe_io.read_text(os.path.join(F, "user_script.txt"), F, safe_io.MB)
    except (OSError, ValueError, safe_io.UnsafePath):
        return None
    return len([x for x in script.split("\n\n") if x.strip()])


def line_pause_rows(inside, note, kept, chk, warnings):
    """The line-pauses row (VO-1): each pause heard inside a line of the placed narration against the take's own
    (voice_gaps.py). A warning instead of a failure for older films and reused approved audio (kept), whose timing is
    approved; `inside` None (nothing to measure with: `note` says why) fails "not measured"."""
    if inside is None:
        ok, value = False, {"note": f"not measured: {note}"}
    else:
        ok, value = voice_gaps.inside_row(inside)
        if note and "note" not in value:
            value["note"] = note
    if not ok and kept:
        warnings.append({"id": "line-pauses", "rule": "VO-1", "value": value,
                         "note": "an older film, or one reusing approved audio, keeps the timing that was approved, so this is a warning, "
                                 f"not a failure: it lacks {voice_gaps.INSIDE_TARGET}"})
    else:
        chk("line-pauses", "VO-1", ok, value, voice_gaps.INSIDE_TARGET)


def section_gap_rows(T, paragraphs, rule, kept, chk, warnings, between=None):
    """The brand's section-gap rule on timing.json `T` and the script's paragraph count (timing_checks.section_gaps): a row
    carrying the rule's own check id, a warning instead of a failure for older films and reused approved audio (kept:
    their timing is approved), and a warning for each gap under the rule's min_s. No rule, no row. `between` is
    voice_gaps.measure's rows for the gaps between lines: with it each gap is the one heard in the narration."""
    if rule is None:
        return
    p = rule["params"]
    heard = None if between is None else {(r["from_line"], r["to_line"]): r["film_s"] for r in between if r["film_s"] is not None}
    ok, value, short = timing_checks.section_gaps(T, p["max_s"], p["min_s"], paragraphs, heard)
    target = timing_checks.section_gap_target(p["max_s"], p["min_s"])
    if not ok and kept:
        warnings.append({"id": rule["check"], "rule": rule["rule"], "value": value,
                         "note": "an older film, or one reusing approved audio, keeps the timing that was approved, so this is a warning, "
                                 f"not a failure: it lacks {target}"})
    else:
        chk(rule["check"], rule["rule"], ok, value, target)
    for g in short:
        warnings.append({"id": rule["check"], "rule": rule["rule"], "value": g,
                         "note": f"the gap from line {g['from_line']} to line {g['to_line']} is {g['gap_s']:g} s, under "
                                 f"{p['min_s']:g} s: check the shot the first line introduces can still be taken in"})


FIT_TOL_DB = 1.0
HIT_UNDER_VOICE_MIN_DB = 15.0  # MU-8


def fit_db(m, own, a0, s):
    """Per channel, the gain (dB) at which the sound `s` placed at sample a0 best fits `m`, the ducked bed, once every
    other house sound is taken out of it (`own` is all of them at their places): 0 when the sound is there at its own
    level, far below when it is missing, moved or another sound."""
    k1 = min(len(m), a0 + len(s))
    s = s[:k1 - a0]
    rest = m[a0:k1] - own[a0:k1] + s
    return [round(float(20 * np.log10(max(float(np.dot(rest[:, c], s[:, c])) / (float(np.dot(s[:, c], s[:, c])) + 1e-12), 1e-6))), 2)
            for c in range(s.shape[1])]


def house_checks(v, m, T, taps, tparts, clips, cparts, tap_rule):
    """The brand's fixed tap sounds (its fixed-sound rule, `tap_rule`) and MU-11 on the narration `v` and the ducked bed
    `m` ((n, channels) arrays at 48 kHz): ([(id, rule, pass, value, target)], [warning]). Every channel is fitted by
    itself and the worst one is the result."""
    n = len(m)
    own = house_sounds.track(tparts, n) + house_sounds.track(cparts, n)
    rows, warnings = [], []
    if taps:
        found = []
        for (t, kind), (a0, s) in zip(taps, tparts):
            per = fit_db(m, own, a0, s)
            found.append({"t": t, "kind": kind, "fit_db_per_channel": per, "pass": all(abs(d) <= FIT_TOL_DB for d in per)})
            k0, k1 = max(0, int((t - 0.25) * house_sounds.SR)), int((t + 0.25) * house_sounds.SR)
            spoken = any(w["start"] < t + 0.25 and w["end"] > t - 0.25 for w in T.get("words") or [])
            under = round(db(v[k0:k1]) - db(house_sounds.track([(a0, s)], n)[k0:k1]), 1)
            if spoken and under < HIT_UNDER_VOICE_MIN_DB:
                warnings.append({"id": "tap-under-voice", "rule": "MU-8", "value": {"t": t, "kind": kind, "voice_over_sound_db": under},
                                 "note": f"the {kind} tap at {t:g} s falls on a word being spoken, and its sound is {under} dB under the voice "
                                         f"there (MU-8 asks for about {HIT_UNDER_VOICE_MIN_DB:g}). Tap sounds are never made "
                                         "quieter: move the touch into the gap between lines, or have the operator accept it"})
        rows.append(("tap-sounds", tap_rule, all(f["pass"] for f in found), found,
                     f"on every channel each declared tap's own sound (the brand's sound for its kind) fits the bed within {FIT_TOL_DB:g} dB "
                     "in position: hitting as the touch happens, at the operator's chosen level, and no other sound in its place"))
    if clips:
        found = []
        for (a, b, f, _), (a0, s, note) in zip(clips, cparts):
            per = fit_db(m, own, a0, s) if s is not None else None
            found.append({"from": a, "to": b, "file": f, "note": note, "fit_db_per_channel": per,
                          "peak_under_voice_peak_db": None if s is None else round(float(20 * np.log10(np.abs(v).max() / np.abs(s).max())), 2),
                          "pass": s is None or all(abs(d) <= FIT_TOL_DB for d in per)})
        rows.append(("clip-audio", "MU-11", all(f["pass"] for f in found), found,
                     f"on every channel each clip's own audio fits the bed within {FIT_TOL_DB:g} dB in its window at the level the "
                     f"rule fixes: its peak {house_sounds.CLIP_UNDER_VOICE_PEAK_DB:g} dB under the narration's peak, "
                     f"{house_sounds.CLIP_WORD_DUCK_DB:g} dB lower under words, {house_sounds.CLIP_FADE_S:g} s fades (a clip with no "
                     "audio track passes with a note)"))
    return rows, warnings


PITCH_SPREAD_WARN_HZ = 40.0  # provisional: the approved films recorded about 24 Hz; a take that drifted measured 58


def pitch_warnings(pspread):
    """A warning, never a failure, when the per-line median pitch spreads past PITCH_SPREAD_WARN_HZ (VO-1)."""
    if pspread is None or pspread <= PITCH_SPREAD_WARN_HZ:
        return []
    return [{"id": "pitch-spread", "rule": "VO-1", "value": pspread,
             "note": f"per-line median pitch spreads {pspread} Hz, over the provisional {PITCH_SPREAD_WARN_HZ:g} Hz (approved films: "
                     "about 24): the voice may not sound like one person throughout; audition the take before approving it"}]


IMPACT_WINDOW_S = 0.1   # a designed sound starts this close to its picture event (MU-9)
IMPACT_RISE_DB = 6.0    # the level in the window over the 0.3 s before it


def impact_warnings(plan, x, sr):
    """MU-9 warnings, never failures, on the sound `x` (mono: the render's audio, else the ducked bed): one per qa-plan
    "impacts" time with no sound starting within IMPACT_WINDOW_S of it, or "not planned" when the plan has no
    "impacts" ([] plans none). A word that starts on the event also counts as a sound, so the ear is still the check."""
    if not isinstance(plan, dict) or "impacts" not in plan:
        return [{"id": "impact-sound", "rule": "MU-9", "value": "not planned",
                 "note": "qa-plan impacts is missing: list the time of each impact the brief lists (a burst, a slam, a "
                         "reveal hit), or [] when it names none"}]
    out = []
    for e in plan["impacts"] if isinstance(plan["impacts"], list) else []:
        t = e.get("t") if isinstance(e, dict) else e
        if isinstance(t, bool) or not isinstance(t, (int, float)):
            continue
        at = db(x[max(0, int((t - IMPACT_WINDOW_S) * sr)):int((t + IMPACT_WINDOW_S) * sr)])
        before = db(x[max(0, int((t - IMPACT_WINDOW_S - 0.3) * sr)):max(0, int((t - IMPACT_WINDOW_S) * sr))])
        if at - before < IMPACT_RISE_DB:
            out.append({"id": f"impact-sound:{t:g}", "rule": "MU-9",
                        "value": {"t": t, "label": e.get("label") if isinstance(e, dict) else None, "rise_db": round(at - before, 1)},
                        "note": f"no sound starts within {IMPACT_WINDOW_S:g} s of the impact at {t:g} s (the level rises "
                                f"{at - before:.1f} dB, under {IMPACT_RISE_DB:g}): every big picture event gets a designed sound of its own"})
    return out


def bed_checks(F, T, v, sr, vclip, voice_f, bed_f, duck_f, older, chk, warnings, rs):
    """The music checks (MU-1, MU-2), and on the bed files the brand's fixed tap sounds and end sound when its rules
    `rs` have a fixed-sound and an end-sound rule. For an older film the end-sound checks it cannot meet are warnings
    that name what it lacks."""
    fixed, end = packs.rule_of(rs, "fixed-sound"), packs.rule_of(rs, "end-sound")
    house_rule = fixed["rule"] if fixed else "MU-11"
    m, msr, mclip = load(duck_f, F)
    b, _, bclip = load(bed_f, F) if os.path.isfile(bed_f) else (m, msr, 0)
    ok, value = bed_from_frame_0(m, msr)
    target = (f"a 0.1 s frame of the ducked bed's first {BED_FROM_FRAME_0_S:g} s at {BED_FROM_FRAME_0_DBFS:g} dBFS or more: "
              "the bed starts with the film, and any sound that opens the film plays over it")
    if older and not ok:
        warnings.append({"id": "bed-from-frame-0", "rule": "MU-14", "value": value,
                         "note": "this is an older film, so this is a warning, not a failure: it lacks " + target})
    else:
        chk("bed-from-frame-0", "MU-14", ok, value, target)
    if older:
        if T.get("taps") or T.get("clip_audio"):
            warnings.append({"id": "house-sounds", "rule": house_rule, "value": "not mixed, not checked",
                             "note": "this is an older film (the job file says so), which keeps its own audio: the taps and clip "
                                     "audio timing.json declares are neither mixed into its bed nor checked"})
    else:
        try:
            pj = os.path.join(F, "plan.json")
            planned = house_sounds.from_plan(safe_io.read_json(pj, F)) if safe_io.exists(pj, F) else {}
            if any(planned.get(k) != T.get(k) for k in ("taps", "clip_audio")):
                raise ValueError('timing.json "taps" and "clip_audio" are not what plan.json declares: place the voice again '
                                 "(narration.py writes them from the plan)")
            taps, clips = house_sounds.taps_of(T), house_sounds.clips_of(T)
            if taps and not fixed:
                raise ValueError('timing.json declares "taps", but the brand has no fixed-sound rule to hold them to')
            m2, v2 = channels(duck_f, F)[0], channels(voice_f, F)[0]
            tparts = house_sounds.tap_parts(taps, len(m2), T["cuts"][-2])
            cparts = house_sounds.clip_parts(clips, v2, T.get("words"), F)
            if (taps or clips) and (msr != house_sounds.SR or m2.shape[1] != 2):
                raise ValueError(f"the bed is {msr} Hz with {m2.shape[1]} channel(s), not {house_sounds.SR} Hz stereo")
            rows, warned = house_checks(v2, m2, T, taps, tparts, clips, cparts, house_rule)
            for cid, rule, ok, value, target in rows:
                chk(cid, rule, ok, value, target)
            warnings.extend(warned)
            if rows:
                m = m[:len(m2)] - (house_sounds.track(tparts, len(m2)) + house_sounds.track(cparts, len(m2))).mean(axis=1)
        except (ValueError, KeyError, TypeError, IndexError, safe_io.UnsafePath) as e:
            chk("house-sounds-declared", house_rule, False, " ".join(str(e).split())[:300] or type(e).__name__,
                'timing.json "taps" and "clip_audio" are valid, are what plan.json declares, and each sound fits where it is declared')
    diff, rise = mu1(v, m, sr, T)[:2]
    chk("music-under-voice", "MU-1", diff >= UNDER_VOICE_MIN_DB, diff, ">= 16 dB (recorded 19-20 dB)")
    chk("gap-rise", "MU-1", rise <= GAP_RISE_MAX_DB, rise, "<= 4 dB (recorded 2.9 dB)")
    peak = round(float(20 * np.log10(np.abs(b).max() + 1e-9)), 2)
    chk("music-headroom", "MU-2", peak <= -6.0 + 0.05, peak, "bed peak <= -6 dBFS before ducking")
    chk("no-clipping", "MU-2", vclip + mclip + bclip == 0, {"narration": vclip, "ducked": mclip, "bed": bclip}, "0 full-scale samples")
    if end is None:
        return
    st = np.frombuffer(stinger.pcm(), dtype="<i2").astype(float).reshape(-1, 2) / 32768
    for cid, ok, value, target in end_checks(channels(voice_f, F)[0], channels(duck_f, F)[0], msr, T, st):
        if older and not ok and cid in ("end-card-hold", "end-stinger", "end-line-start"):
            warnings.append({"id": cid, "rule": end["rule"], "value": value,
                             "note": "this is an older film, built before the end-card sound, so this is a warning, not a "
                                     f"failure: it lacks {target}"})
        else:
            chk(cid, end["rule"], ok, value, target)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--mp4")
    ap.add_argument("--older-film", action="store_true",
                    help="the job file says this film was built before the end-card stinger (older_film: true): the "
                         "end-card checks it cannot meet are warnings and it keeps its own audio (no house sound is checked). This flag, which promo.py and run_qa.py set from the "
                         "job file, is the only way; nothing in the film's folder relaxes a check")
    ap.add_argument("--kept-script", action="store_true",
                    help="the job reuses approved audio through audio.reuse_from, which keeps its approved script: a logo cut "
                         "that does not come 1.0 s once the name line ends (SW-10) is a warning. promo.py and run_qa.py set it from the job file")
    packs.brand_arg(ap)
    packs.job_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    job = packs.read_job(a.job)
    F = os.path.abspath(a.film)
    T = safe_io.read_json(os.path.join(F, "timing.json"), F)
    if not isinstance(T.get("words"), list) or len(T["words"]) > house_sounds.MAX_WORDS:
        sys.exit(f"refusing: timing.json needs a words list of at most {house_sounds.MAX_WORDS} words")
    voice_f = os.path.join(F, "assets", "voice", "narration-full.wav")
    bed_f = os.path.join(F, "assets", "bgm", "bed.wav")
    duck_f = os.path.join(F, "assets", "bgm", "bed-ducked.wav")
    checks = []

    def chk(cid, rule, ok, value, target):
        checks.append({"id": cid, "rule": rule, "pass": bool(ok), "value": value, "target": target})

    words = [w for w in T["words"] if isinstance(w, dict) and all(house_sounds.number(w.get(k)) for k in ("line", "start", "end"))]
    if len(words) != len(T["words"]):
        chk("timing-words", "VO-1", False, f"{len(T['words']) - len(words)} word(s) without a numeric line, start and end",
            "every word in timing.json has a numeric line, start and end")
        T["words"] = words
    lufs, tp = ebur(voice_f, F)
    chk("narration-lufs", "VO-1", abs(lufs + 16) <= 0.5, lufs, "-16 +/- 0.5 LUFS")
    chk("narration-peak", "MU-2", tp <= -0.5, tp, "<= -0.5 dBTP")
    v, sr, vclip = load(voice_f, F)
    lines = {}
    for w in T["words"]:
        s = lines.setdefault(w["line"], [w["start"], w["end"]])
        s[0], s[1] = min(s[0], w["start"]), max(s[1], w["end"])
    pl = [pitch_level(v, sr, s, e) for s, e in lines.values()]
    f0s = [p for p, _ in pl if p]
    lvs = [l for _, l in pl if l is not None]
    pspread = round(max(f0s) - min(f0s), 1) if f0s else None
    lspread = round(max(lvs) - min(lvs), 2) if lvs else None
    chk("voice-consistency", "VO-1", lspread is not None and lspread <= 2.5,
        {"pitch_spread_hz": pspread, "level_spread_db": lspread}, "level spread <= 2.5 dB; pitch spread reported")
    warnings = pitch_warnings(pspread)
    rs = packs.film_rules(job, F)
    name = packs.rule_of(rs, "closing-sequence", "name")
    ok, value, target = name_line_check(T) if name else (True, None, None)
    if name and not ok and name["kept_exempt"] and (a.older_film or a.kept_script):
        warnings.append({"id": "name-line-hold", "rule": name["rule"], "value": value,
                         "note": "an older film, or one reusing approved audio, keeps the approved script, so this is a warning, not a "
                                 f"failure: it lacks {target}"})
    elif name:
        chk("name-line-hold", name["rule"], ok, value, target)
    am = os.path.join(F, "audio_meta.json")
    inside, between, gap_note = voice_gaps.of_film(F, safe_io.read_json(am, F) if safe_io.exists(am, F) else None)
    line_pause_rows(inside, gap_note, a.older_film or a.kept_script, chk, warnings)
    section_gap_rows(T, script_paragraphs(F), packs.rule_of(rs, "section-gap"), a.older_film or a.kept_script, chk, warnings, between)
    heard = None
    if os.path.isfile(duck_f):
        try:
            bed_checks(F, T, v, sr, vclip, voice_f, bed_f, duck_f, a.older_film, chk, warnings, rs)
            if not a.older_film and stinger.older_hint(F):
                # words only: the checks above failed or passed without it, and it relaxes none of them
                for c in checks:
                    if c["id"] in ("end-card-hold", "end-stinger", "end-line-start") and not c["pass"]:
                        c["hint"] = stinger.OLDER_HINT
        except (wave.Error, EOFError, ValueError) as e:
            # a bed that is not a readable WAV (a header claiming no channels, a cut-off file) fails a check, not the run
            chk("bed-readable", "MU-2", False, " ".join(str(e).split())[:200] or type(e).__name__, "the bed files are WAV files that can be read")
    if a.mp4:
        with safe_io.private_dir("pv-ac-") as td:
            tmp = os.path.join(td, "mp4.wav")
            with safe_io.tool_output(tmp, td) as t:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe_io.src_input(a.mp4, F), "-vn", "-ac", "2", "-ar", "48000",
                                "-c:a", "pcm_s16le", t], check=True)
            heard, hsr, clip = load(tmp, td)
            l2, tp2 = ebur(tmp, td)
        chk("mp4-clipping", "MU-2", clip == 0, {"full_scale_samples": clip, "lufs": l2, "true_peak": tp2}, "0 full-scale samples")
    pf = os.path.join(F, "qa-plan.json")
    if heard is None and os.path.isfile(duck_f):
        try:
            heard, hsr = load(duck_f, F)[:2]
        except (wave.Error, EOFError, ValueError):
            pass  # bed-readable has already failed
    if heard is not None:
        warnings += impact_warnings(safe_io.read_json(pf, F) if safe_io.exists(pf, F) else None, heard, hsr)
    failed = [c["id"] for c in checks if not c["pass"]]
    safe_io.write_json(os.path.join(F, "qa", "audio.json"), {"checks": checks, "failed": failed, "warnings": warnings}, F, indent=1)
    for w in warnings:
        print(f"WARNING {w['id']}: {w['note']}", file=sys.stderr)
    print(json.dumps({"checks": checks, "failed": failed, "warnings": warnings}, indent=1))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
