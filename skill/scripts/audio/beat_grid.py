#!/usr/bin/env python3
"""Beat grid of a music file: tempo, beat phase, bar phase and the track's final downbeat.

Usage: python3 scripts/pyrun.py numpy beat_grid.py <music file> --out <grid.json> [--bpm <n>]
         [--bar-phase <seconds of a known downbeat>] [--beats-per-bar 4]

Decodes with ffmpeg (MP3, WAV, M4A) to 48 kHz mono in a temp file. Method (an approved film's
beatphase.py, generalised): an onset envelope at 5 ms hops; the tempo from its autocorrelation
between 70 and 180 BPM unless --bpm is given (pass the operator's or the label's BPM when known);
the beat phase by folding onset strength modulo one beat; the bar phase as the beat offset whose
bar lines carry the largest bar-to-bar level changes (section changes fall on bar lines); the final
downbeat as the last bar line at least 0.25 s before the music ends. Prints and writes:
  {"file", "duration", "bpm", "phase", "beats_per_bar", "bar_phase_scores", "bar_phase_margin",
   "final_downbeat", "music_end", "phase_strength", "checks": {...}}
phase is the time of a beat that starts a bar (bar lines are phase + n * bar). When a check is
false, confirm the downbeat by ear on an audition page (RP-6) and pass --bar-phase; a wrong bar
phase moves every cut by whole beats.
"""
import argparse
import io
import json
import os
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("beat_grid.py")

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

SR = 48000
HOP = 240


def decode(path, flt=None):
    with safe_io.private_dir("pv-beat-") as priv:
        tmp = os.path.join(priv, "decoded.wav")
        with safe_io.tool_output(tmp, priv) as t:
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, *(["-af", flt] if flt else []), "-ar", str(SR), "-ac", "1",
                            "-c:a", "pcm_s16le", t], check=True)
        with wave.open(io.BytesIO(safe_io.read_bytes(tmp, priv, 1024 * safe_io.MB))) as w:
            return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768


def frames(x):
    n = len(x) // HOP
    return np.sqrt(np.mean(x[: n * HOP].reshape(n, HOP) ** 2, axis=1))


def onset_env(x, log=False):
    fr = frames(x)
    return np.maximum(0, np.diff(np.log(fr + 1e-4) if log else fr))


def tempo(on):
    o = on - on.mean()
    ac = np.correlate(o, o, "full")[len(o) - 1:]
    fps = SR / HOP
    lags = np.arange(int(fps * 60 / 180), int(fps * 60 / 70) + 1)
    k = lags[np.argmax(ac[lags])]
    # refine with the 2x and 4x lags (a longer span measures the period more precisely)
    best = k
    for mult in (2, 4):
        lo, hi = int(k * mult - 3), int(k * mult + 4)
        if hi < len(ac):
            best = (lo + np.argmax(ac[lo:hi])) / mult
    return 60 * fps / best


def fold(on, per, t0=0.0, t1=None):
    t = np.arange(len(on)) * HOP / SR
    m = (t >= t0) & ((t < t1) if t1 else True)
    bins = np.zeros(120)
    np.add.at(bins, ((t[m] % per) / per * 120).astype(int) % 120, on[m])
    sm = np.convolve(np.r_[bins, bins, bins], np.ones(5), "same")[120:240]
    k = int(np.argmax(sm))
    return k / 120 * per, float(bins.max() / (bins.mean() + 1e-12))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--out", required=True)
    ap.add_argument("--bpm", type=float)
    ap.add_argument("--beats-per-bar", type=int, default=4)
    ap.add_argument("--bar-phase", type=float, help="seconds of a known downbeat (overrides the measured bar phase)")
    a = ap.parse_args()
    # the film folder (--out is <film>/music-work/grid.json); a source inside the output folder (a chosen option file) is
    # checked through safe_io like music_bed's, anything else is the operator's own track
    film = os.path.dirname(os.path.dirname(os.path.abspath(a.out)))
    x = decode(safe_io.src_input(a.file, film))
    dur = len(x) / SR
    on = onset_env(x)
    bpm = a.bpm or round(tempo(onset_env(x, log=True)), 2)
    per = 60 / bpm
    phase, strength = fold(on, per)
    bar = per * a.beats_per_bar
    lv = 20 * np.log10(frames(x) + 1e-9)
    fps = SR / HOP
    # bar phase: section changes (big bar-to-bar level changes) fall on bar lines, so the beat
    # offset whose bar lines carry the largest changes (90th percentile) is the downbeat
    scores = []
    for b in range(a.beats_per_bar):
        p0 = phase + b * per
        ch = []
        n = 0
        while p0 + (n + 1) * bar < dur:
            c, w = int((p0 + n * bar) * fps), int(bar * fps)
            if c - w >= 0:
                ch.append(abs(lv[c:c + w].mean() - lv[c - w:c].mean()))
            n += 1
        scores.append(float(np.percentile(ch, 90)) if ch else 0.0)
    if a.bar_phase is not None:
        bar_phase = a.bar_phase % bar
    else:
        bar_phase = (phase + int(np.argmax(scores)) * per) % bar
    srt = sorted(scores, reverse=True)
    margin = (srt[0] - srt[1]) / srt[0] if len(srt) > 1 and srt[0] > 0 else 1.0
    # final downbeat: the last bar line at least 0.25 s before the music ends (level falls 18 dB
    # under the track's median), so its hit has time to ring
    loud = np.where(lv > np.median(lv) - 18)[0]
    end_t = (loud[-1] + 1) * HOP / SR if len(loud) else dur
    hit = bar_phase + np.floor((end_t - 0.25 - bar_phase) / bar) * bar
    g = {"file": os.path.abspath(a.file), "duration": round(dur, 3), "bpm": float(bpm), "bpm_source": "given" if a.bpm else "measured",
         "phase": round(float(bar_phase), 4), "beats_per_bar": a.beats_per_bar, "bar_phase_scores": [round(s, 4) for s in scores],
         "bar_phase_source": "given" if a.bar_phase is not None else "measured", "bar_phase_margin": round(float(margin), 3),
         "final_downbeat": round(float(hit), 4), "music_end": round(float(end_t), 3), "phase_strength": round(strength, 2),
         "checks": {"phase_strength_ok": bool(strength >= 1.5), "bar_phase_clear": bool(a.bar_phase is not None or margin >= 0.1)}}
    safe_io.write_json(a.out, g, film, indent=1)
    print(json.dumps(g, indent=1))


if __name__ == "__main__":
    sys.exit(main())
