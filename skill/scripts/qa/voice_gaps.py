#!/usr/bin/env python3
"""The pauses a listener hears in the placed narration, measured on the audio itself (VO-1, PA-2). Standard library and
ffmpeg.

The word times in timing.json are the placement's own account of the take: when the take was split in the wrong place
they are wrong in the same way, so a check that reads them agrees with the defect. This reads the sound instead:

  speech_runs   the stretches of speech in a 16-bit WAV, found as narration.py finds a take's (its silence level from
                the file's own noise floor), with breaths and noises left out: a run of at most BREATH_MAX_S that is
                at least BREATH_UNDER_DB quieter than the file's longer runs.
  measure       for each place the narration was put together (audio_meta.json `segments`: one per placed phrase, with
                where it starts in the film and where it came from in the take), the silence heard there in
                assets/voice/narration-full.wav, the file the render plays (rendered-audio holds the render to it), and
                the silence the take itself has at that point. Two phrases of one line give an "inside" row, two
                lines a "between" row.
  inside_row    VO-1: inside a line, a pause may be exceeding the take's own by LINE_PAUSE_EXTRA_S at most.

audio_check.py writes the inside row (`line-pauses`) and gives the between rows to a brand's section-gap rule
(timing_checks.section_gaps), in place of the gaps timing.json's words would give.
"""
import math
import os
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "audio"))
import safe_io  # noqa: E402
import narration  # noqa: E402

BREATH_MAX_S = 0.5
BREATH_UNDER_DB = 12.0
ONSET_SLACK_S = 0.1     # a phrase's first sound may be found this far from where it was placed
MAX_SEGMENTS = 400
LINE_PAUSE_EXTRA_S = narration.LINE_PAUSE_EXTRA_S


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def speech_only(runs, pcm, sr=narration.SR):
    """`runs` without breaths and noises: a run of at most BREATH_MAX_S at least BREATH_UNDER_DB under the median level
    of the longer runs."""
    def level(p, q):
        part = pcm[int(p * sr):int(q * sr)]
        return 10 * math.log10(sum(v * v for v in part) / max(len(part), 1) / 32768.0 ** 2 + 1e-12)
    longer = sorted(level(p, q) for p, q in runs if q - p > BREATH_MAX_S)
    if not longer:
        return runs
    floor = longer[len(longer) // 2] - BREATH_UNDER_DB
    return [(p, q) for p, q in runs if q - p > BREATH_MAX_S or level(p, q) >= floor]


def speech_runs(wav, root, threshold=None):
    """[(start, end)] of the speech in `wav` (a file under `root`), in its own seconds, its silences read at
    `threshold` dB (the file's own level, narration.silence_threshold_db, when not given)."""
    with safe_io.private_dir("pv-gaps-") as tmp:
        w48 = os.path.join(tmp, "w48.wav")
        with safe_io.tool_output(w48, tmp) as t:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe_io.check_input(wav, root), "-vn", "-ar", str(narration.SR),
                            "-ac", "1", "-c:a", "pcm_s16le", t], check=True)
        pcm = narration.read_pcm(w48, tmp)
        runs = narration.speech_segments(w48, tmp, len(pcm) / narration.SR, threshold)
    return speech_only(runs, pcm)


def placed_threshold(meta):
    """The level the placed narration's silences are read at: the level the take was split at (audio_meta.json
    silence_threshold_db) moved by the mastering gain, so the take's own noise, copied in with each phrase, is silence
    in both; None (the file's own level) when the placement did not record them."""
    thr, gain = meta.get("silence_threshold_db"), (meta.get("narration") or {}).get("gain_db") if isinstance(meta.get("narration"), dict) else None
    if not (number(thr) and number(gain) and -80 < thr + gain < -6):
        return None
    return round(thr + gain, 1)


def silence_before(runs, onset):
    """The silence heard before the speech that starts at about `onset`: from where the run ahead of it ends to its
    start; 0.0 when the speech before runs on through `onset` (no pause there), None when no speech follows."""
    k = next((i for i, (p, q) in enumerate(runs) if q > onset + ONSET_SLACK_S), None)
    if k is None:
        return None
    if k == 0 or runs[k][0] < onset - ONSET_SLACK_S:
        return 0.0
    return round(runs[k][0] - runs[k - 1][1], 3)


def joins(segments):
    """[(the segment before, the segment after)] for each place two placed phrases meet, from audio_meta.json
    `segments`; None when they are not the list narration.py writes."""
    ok = lambda s: isinstance(s, dict) and all(number(s.get(k)) for k in ("line", "take_start", "take_end", "film_start"))  # noqa: E731
    if not (isinstance(segments, list) and segments and len(segments) <= MAX_SEGMENTS and all(ok(s) for s in segments)):
        return None
    return list(zip(segments, segments[1:]))


def measure(film_runs, take_runs, segments):
    """(inside, between) or None when `segments` cannot be read. Each row is {line or from_line/to_line, at, film_s,
    take_s}: the silence heard in the narration before the phrase placed at `at`, and the take's own silence before
    that phrase (None with no take to read: `take_runs` None)."""
    pairs = joins(segments)
    if pairs is None:
        return None
    inside, between = [], []
    for a, b in pairs:
        film = silence_before(film_runs, b["film_start"])
        take = silence_before(take_runs, b["take_start"]) if take_runs is not None else None
        row = {"at": b["film_start"], "film_s": film, "take_s": take}
        if a["line"] == b["line"]:
            inside.append(dict(row, line=a["line"]))
        else:
            between.append(dict(row, from_line=a["line"], to_line=b["line"]))
    return inside, between


def inside_row(inside, extra=LINE_PAUSE_EXTRA_S):
    """(pass, value) for the pauses inside lines: none exceeding the take's own by more than `extra` s. A pause that could
    not be heard, or with no take to hold it against, fails "not measured"."""
    unmeasured = [r for r in inside if r["film_s"] is None or r["take_s"] is None]
    long = [r for r in inside if r not in unmeasured and r["film_s"] - r["take_s"] > extra + 0.02]
    value = {"pauses": inside, "long": long}
    if unmeasured:
        value["note"] = "not measured: " + ("the take (audio_meta.json take) could not be read" if any(r["take_s"] is None for r in unmeasured)
                                            else "no speech was found after a placed phrase's start")
    return not long and not unmeasured, value


INSIDE_TARGET = (f"inside a line, each pause heard in the narration at most {LINE_PAUSE_EXTRA_S:g} s more than the take's own "
                 "pause at that point, both measured on the audio (a longer hold is a gap between two script paragraphs)")


def of_film(F, meta):
    """(inside, between, note) for the film `F` and its audio_meta.json `meta`: measure() on the placed narration and
    the take meta names. (None, None, why) when there is nothing to measure them with."""
    voice = os.path.join(F, "assets", "voice", "narration-full.wav")
    segments = meta.get("segments") if isinstance(meta, dict) else None
    if joins(segments) is None:
        return None, None, "audio_meta.json has no segments (narration.py writes one per placed phrase)"
    took_at = meta.get("silence_threshold_db")
    try:
        film_runs = speech_runs(voice, F, placed_threshold(meta))
    except (OSError, ValueError, EOFError, subprocess.CalledProcessError, safe_io.UnsafePath) as e:
        return None, None, f"the narration could not be read: {' '.join(str(e).split())[:200]}"
    take_runs, note = None, None
    take = meta.get("take")
    try:
        if not isinstance(take, str) or not take:
            raise ValueError("audio_meta.json names no take")
        take_runs = speech_runs(os.path.join(F, take), F, took_at if number(took_at) and -80 < took_at < -6 else None)
    except (OSError, ValueError, EOFError, subprocess.CalledProcessError, safe_io.UnsafePath) as e:
        note = f"the take could not be read: {' '.join(str(e).split())[:200]}"
    inside, between = measure(film_runs, take_runs, segments)
    return inside, between, note
