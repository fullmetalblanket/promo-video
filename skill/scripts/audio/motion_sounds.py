#!/usr/bin/env python3
"""The house motion sounds (house taste MU-12, MU-13): swooshes, clicks, card flips, pops, the bag notes and the
brand's celebration, made from code and mixed onto a cut's render after its picture is checked. numpy only.

Usage (each through scripts/pyrun.py numpy):
       motion_sounds.py palette --out <folder> --key <key>
       motion_sounds.py keep --film <film>
       motion_sounds.py mix --film <film> --events <events.json>
         --master <render.mp4> --out <new.mp4> [--bed <film-relative bed wav>] [--kept-script]

palette writes each house sound once as a 48 kHz WAV, for an audition page or a review clip (RP-6, RP-12).
keep copies renders/video.mp4 to renders/before-house-sounds.mp4, the master to mix onto, unless it is already the mix.
mix places every event of the events file on the master's own audio and writes a new MP4 with the picture copied
(the video stream is not re-encoded, so `run_qa.py` with `--audio-only` can prove it unchanged) and the true peak at most
-1 dBTP. The voice and bed it measures against are the film's own `assets/voice/narration-full.wav` and its bed
(`--bed`, default `assets/bgm/bed-ducked.wav`; an older film's may be `assets/bgm/track-mix.wav`), at the gains that
rebuild the master by least squares: a mono narration decodes 3 dB under the level the page plays it at, so a gain of
1 would misread the voice peak. It writes `qa/house-sounds.json` (every
event's placed level, the output's sha256 and the events file's) and refuses a master that is a previous mix's output,
so the sounds are never laid on twice, and an events file holding a list of events it would not play (MU-12) unless
--kept-script (older films and reused approved audio, which promo.py passes from the job file). The output is a fresh file renamed into place (never written in place, RP-10).

Events file: {"key": "E", "<reveals>": [56.07], "events": [{"kind": "swoosh-out", "t": 25.44, "db": 0, "pan": 0}]}.
`t` is the film second of the hit (a swoosh-in's arrival tick, a click's latch, a note's strike), `db` an extra
level change (default 0), `pan` -1 (left) to 1 (right, default 0), `note` 0-2 for a bag event (default: its place
in the bag run). `key` (required) is the music's key (its major tonic): the bag notes are its scale degrees 6, 7 and
8 and the celebration's chord is its tonic chord. When the brand has a celebration rule (packs.rules()), the key its
`reveals` names lists every reveal; each needs an event of the rule's sound within its within_s, and the mix fails (exit 1)
when one is missing or would not be clearly heard (min_under_voice_db). A brand with none reads no reveals.
"""
import argparse
import functools
import hashlib
import json
import math
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402

SR = 48000
# the families this code makes (sound() below); the brand pack picks which of them exist, their levels and which are
# planned motion events (pack.json motion_sounds, read for the run's brand)
SYNTH_KINDS = ("swoosh-out", "swoosh-in", "click-stand", "click-lanyard", "cardflip", "pop", "bag", "fanfare")


def _families(b=None):
    m = packs.need(b or packs.run_brand(), "motion_sounds")
    unknown = sorted(set(m["families"]) - set(SYNTH_KINDS))
    if unknown:
        raise packs.PackError(f"motion_sounds.families names {', '.join(unknown)}, which this skill cannot make "
                              f"(it makes {', '.join(SYNTH_KINDS)})")
    return m


def kinds(b=None):
    """The brand's sound families: {kind: (seconds from the sound's start to its hit, peak in dB under the voice's
    peak)}; a hit of None is the sound's own arrival tick, at 60% of its length."""
    return {k: (f["hit_s"], f["under_voice_db"]) for k, f in _families(b)["families"].items()}


def planned_kinds(b=None):
    """The families the film step lists as planned motion events (MU-12)."""
    return tuple(_families(b).get("planned", ()))


_JOB = {"job": None, "film": None}


def celebration():
    """The run's brand's celebration rule (packs.rules(); the job's, packs.film_rules, when --job names the job file),
    or None: which events-file key lists the reveals, the sound each needs within within_s, the least level it is heard
    at, below the voice peak, and how far over the bed it may go."""
    if _JOB["job"] is not None:
        return packs.rule_of(packs.film_rules(_JOB["job"], _JOB["film"]), "celebration")
    return packs.rule_of(packs.rules(), "celebration")


MAX_EVENTS = 400
MAX_FILM_S = 600.0
PLANNED_TOL_S = 0.1      # a planned bag landing or phone move needs its own event this close (MU-12)
LABEL_MAX = 80
PRE_MIX = "before-house-sounds.mp4"  # in renders/: the checked render the mix is made from
DUCK_DB = -4.5           # under a spoken word, on top of the base level
BED_OVER_DB = 3.0        # never more than this over the bed's own peak around the hit
BED_SILENT_DB = -70.0    # a bed quieter than this around the hit is silence: the sound is placed by the voice alone
REPEAT_DB = -1.5         # each repeat within REPEAT_S of the one before, at most twice
REPEAT_S = 0.45
MERGE_S = 0.10           # two events of one kind closer than this are one sound
BAG_RUN_S = 1.5          # bag events closer than this are one run of notes
PITCH = [1.0, 0.94, 1.08, 0.97, 1.05]   # small per-event pitch and level changes so a run never sounds copied
LEVEL = [0.0, -0.6, 0.5, -0.9, 0.3]
SWOOSH_ORDER = [0, 3, 1, 4, 2]          # the variants in turn: the same one never plays twice in a row
TRUE_PEAK_MAX = -1.0
GAIN_RANGE = (0.25, 4.0)  # a fitted voice or bed gain outside this is not the render made from them (an approved film's voice about 1.4)
NOTE_NAMES = {"C": 0, "C#": 1, "DB": 1, "D": 2, "D#": 3, "EB": 3, "E": 4, "F": 5, "F#": 6, "GB": 6, "G": 7, "G#": 8,
              "AB": 8, "A": 9, "A#": 10, "BB": 10, "B": 11}
TONAL = ("bag", "fanfare")  # these keep their pitch: they are in the music's key
SEED_OFFSET = {"swoosh-out": 0, "swoosh-in": 1, "click-stand": 2, "click-lanyard": 3, "cardflip": 4, "pop": 5, "bag": 10,
               "fanfare": 19}


def _np():
    import numpy as np
    return np


# ---------------------------------------------------------------- filters (Butterworth, as scipy.signal designs them)

@functools.lru_cache(maxsize=256)
def _butter_ir(order, lo, hi, btype):
    """The impulse response of a digital Butterworth filter (scipy.signal.butter's design: analog prototype,
    band transform, bilinear with prewarping), long enough that its tail is below 1e-9 of its start."""
    np = _np()
    wn = np.array([lo] if hi is None else [lo, hi], dtype=float) / (SR / 2)
    warped = 4.0 * np.tan(np.pi * wn / 2)
    p = -np.exp(1j * np.pi * np.arange(-order + 1, order, 2) / (2 * order))
    z = np.array([], dtype=complex)
    k = 1.0
    if btype == "low":
        p, k = p * warped[0], k * warped[0] ** order
    elif btype == "high":
        k = k * np.real(1.0 / np.prod(-p))
        p, z = warped[0] / p, np.zeros(order, dtype=complex)
    else:
        bw, wo = warped[1] - warped[0], math.sqrt(warped[0] * warped[1])
        plp = p * bw / 2
        p = np.concatenate([plp + np.sqrt(plp ** 2 - wo ** 2), plp - np.sqrt(plp ** 2 - wo ** 2)])
        z, k = np.zeros(order, dtype=complex), k * bw ** order
    fs2 = 4.0
    deg = len(p) - len(z)
    k = k * np.real(np.prod(fs2 - z) / np.prod(fs2 - p))
    zz = np.append((fs2 + z) / (fs2 - z), -np.ones(deg))
    pz = (fs2 + p) / (fs2 - p)
    b, a = np.real(np.poly(zz)) * k, np.real(np.poly(pz))
    n = int(math.ceil(math.log(1e-9) / math.log(max(abs(pz))))) + 64
    h, y = [0.0] * n, [0.0] * len(a)
    xs = [0.0] * len(b)
    for i in range(n):
        xs = [1.0 if i == 0 else 0.0] + xs[:-1]
        v = sum(bi * xi for bi, xi in zip(b, xs)) - sum(a[j] * y[j - 1] for j in range(1, len(a)))
        y = [v] + y[:-1]
        h[i] = v
    return np.array(h)


def _filt(x, ir):
    np = _np()
    n = len(x) + len(ir) - 1
    m = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, m) * np.fft.rfft(ir, m), m)[: len(x)]


def bp(x, lo, hi, order=2):
    return _filt(x, _butter_ir(order, float(lo), float(hi), "band"))


def hp(x, f, order=2):
    return _filt(x, _butter_ir(order, float(f), None, "high"))


def lp(x, f, order=2):
    return _filt(x, _butter_ir(order, float(f), None, "low"))


def resample(x, factor):
    """Pitch and time shift by `factor` (over 1 is higher and shorter), band-limited (FFT)."""
    np = _np()
    n_out = max(1, int(round(len(x) / factor)))
    xp = np.concatenate([x, np.zeros(len(x))])  # zero padding keeps the FFT's wrap-around off the sound's ends
    m = max(1, int(round(len(xp) / factor)))
    spec = np.fft.rfft(xp)
    keep = m // 2 + 1
    spec = spec[:keep] if len(spec) >= keep else np.concatenate([spec, np.zeros(keep - len(spec), dtype=complex)])
    return np.fft.irfft(spec, m)[:n_out] * (m / len(xp))


# ---------------------------------------------------------------- the palette (deterministic: every draw is seeded)

def t_(d):
    np = _np()
    return np.arange(int(d * SR)) / SR


def rng(seed):
    return _np().random.default_rng(seed)


def norm(x, peak=1.0):
    m = _np().max(_np().abs(x))
    return x * (peak / m) if m > 0 else x


def fade(x, a=0.002, b=0.01):
    np = _np()
    x = x.copy()
    na, nb = int(a * SR), int(b * SR)
    x[:na] *= np.linspace(0, 1, na)
    x[-nb:] *= np.linspace(1, 0, nb)
    return x


def dsine(f, tau, dur, phase=0.0, glide=None):
    np = _np()
    t = t_(dur)
    fr = np.full_like(t, f) if glide is None else glide(t)
    return np.sin(2 * np.pi * np.cumsum(fr) / SR + phase) * np.exp(-t / tau)


# five subtle variants per direction: length, centre-frequency factor, sweep range, noise colour (-1 brighter to +1
# darker) and attack scale
VARS = {
    "out": [dict(len=1.00, cf=1.00, sweep=1.00, color=0.00, att=1.00), dict(len=1.12, cf=0.88, sweep=1.15, color=0.30, att=1.30),
            dict(len=0.88, cf=1.15, sweep=0.90, color=-0.25, att=0.75), dict(len=1.06, cf=1.08, sweep=1.20, color=0.10, att=1.10),
            dict(len=0.94, cf=0.93, sweep=0.85, color=0.35, att=0.90)],
    "in": [dict(len=1.00, cf=1.00, sweep=1.00, color=0.00, att=1.00), dict(len=0.90, cf=1.12, sweep=0.90, color=-0.20, att=0.80),
           dict(len=1.14, cf=0.90, sweep=1.15, color=0.30, att=1.30), dict(len=0.96, cf=0.85, sweep=1.05, color=0.40, att=1.00),
           dict(len=1.08, cf=1.18, sweep=0.95, color=-0.10, att=1.15)]}


def swoosh(direction="out", seed=11, v=None):
    """Airy band-swept noise. out: the band rises, lingers and falls away (an item leaving the phone, about 0.42 s).
    in: the band sweeps down and ends on a soft low tick of arrival at 60% of its length (an item entering the phone,
    about 0.30 s)."""
    np = _np()
    v = v or VARS[direction][0]
    dur = (0.42 if direction == "out" else 0.30) * v["len"]
    t = t_(dur)
    n = rng(seed).standard_normal(len(t))
    centres = [c * v["cf"] for c in [420, 700, 1100, 1700, 2600, 3900, 5600]]
    out = np.zeros_like(t)
    for i, c in enumerate(centres):
        f = i / (len(centres) - 1)
        mid = (0.22 + 0.5 * f * v["sweep"]) * dur if direction == "out" else (0.62 - 0.45 * f * v["sweep"]) * dur
        g = np.exp(-0.5 * ((t - mid) / (0.09 * dur / 0.42 + 0.02)) ** 2)
        out += bp(n, c / 1.35, min(c * 1.35, 20000), 2) * g * (1.0 - 0.35 * f)
    env = np.minimum(1, t / ((0.05 if direction == "out" else 0.03) * v["att"])) * np.exp(-np.maximum(0, t - 0.55 * dur) / (0.11 * dur / 0.42))
    out = lp(hp(out * env, 250), 9000)
    cl = v["color"]
    if cl > 0:
        out = (1 - cl) * out + cl * lp(out, 2600) * 1.6
    elif cl < 0:
        out = (1 + cl) * out + (-cl) * hp(out, 1800) * 1.6
    if direction == "in":
        k = int(0.60 * dur * SR)
        tick = dsine(240, 0.012, 0.09) * 0.5 + bp(rng(seed + 1).standard_normal(int(0.09 * SR)), 1200, 3500) * np.exp(-t_(0.09) / 0.004) * 0.25
        out[k:k + len(tick)] += (tick * np.max(np.abs(out)) * 0.9)[: len(out) - k]
    return norm(fade(out, 0.004, 0.03))


def click(kind="stand", seed=21):
    """A short seat-and-latch. stand: a plastic block seating on a base (low thock and snap). lanyard: a light metal
    clip closing (a tick, a smaller second tick and a short ring)."""
    np = _np()
    r = rng(seed)
    if kind == "stand":
        d = 0.16
        x = np.zeros(int(d * SR))
        snap = bp(r.standard_normal(len(x)), 2200, 7000) * np.exp(-t_(d) / 0.0016)
        body = dsine(1150, 0.011, d) * 0.75 + dsine(1730, 0.007, d) * 0.35
        thock = dsine(190, 0.022, d) * 0.5 + lp(r.standard_normal(len(x)), 500) * np.exp(-t_(d) / 0.012) * 0.25
        x = snap * 1.3 + body + thock
    else:
        d = 0.20
        x = np.zeros(int(d * SR))

        def tick(a, f):
            return a * (bp(r.standard_normal(len(x)), 3000, 9000) * np.exp(-t_(d) / 0.0011) + dsine(f, 0.006, d) * 0.7
                        + dsine(f * 2.31, 0.004, d) * 0.3)
        x += tick(1.0, 2350)
        k = int(0.052 * SR)
        x[k:] += tick(0.55, 2750)[: len(x) - k]
        x += dsine(4180, 0.024, d) * 0.12 * (t_(d) > 0.052) + dsine(120, 0.012, d) * 0.15
    return norm(fade(x, 0.0005, 0.03))


def cardflip(flaps=4, seed=31):
    """A counter card flipping: a quick run of flap ticks, shortening and falling in pitch, then a soft settle."""
    np = _np()
    r = rng(seed)
    d = 0.26
    x = np.zeros(int(d * SR))
    gaps = [0.0, 0.030, 0.054, 0.074, 0.090][:flaps]
    for i, g in enumerate(gaps):
        k, L = int(g * SR), int(0.03 * SR)
        f = bp(r.standard_normal(L), 2400 - 300 * i, 8200 - 700 * i) * np.exp(-np.arange(L) / SR / (0.0045 - 0.0004 * i)) * (1.0 - 0.14 * i)
        f += dsine(1500 - 120 * i, 0.004, 0.03) * 0.35 * (1.0 - 0.14 * i)
        x[k:k + L] += f
    k = int((gaps[-1] + 0.030) * SR)
    s = dsine(520, 0.016, 0.12) * 0.22 + bp(r.standard_normal(int(0.12 * SR)), 500, 2200) * np.exp(-t_(0.12) / 0.01) * 0.12
    x[k:k + len(s)] += s
    return norm(fade(x, 0.0005, 0.03))


def pop(seed=41):
    """A soft bubble pop: a sine that drops fast in pitch, a faint overtone and a tiny click on the front."""
    np = _np()
    d = 0.22
    t = t_(d)

    def glide(tt):
        return 480 + 900 * np.exp(-tt / 0.011)
    x = dsine(0, 0.05, d, glide=glide) + 0.18 * dsine(0, 0.03, d, glide=lambda tt: 2 * glide(tt))
    x[: int(0.0008 * SR)] *= np.linspace(0, 1, int(0.0008 * SR))
    c = bp(rng(seed).standard_normal(len(t)), 1800, 6500) * np.exp(-t / 0.0012) * 0.22
    return norm(fade(x + c, 0.0004, 0.05))


def mf(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def tonic(key):
    """The key's tonic as a MIDI note in octave 4 (C4 = 60 to B4 = 71)."""
    k = str(key).strip().upper()
    if k not in NOTE_NAMES:
        raise ValueError(f"key {key!r} is not a note name (C, C#, Db, D, ... B)")
    return 60 + NOTE_NAMES[k]


def bag_note(i, key="E", seed=70):
    """One of the three bag notes on a marimba (a rounded wooden bar, a quiet 4x partial that dies fast, a soft mallet):
    scale degrees 6, 7 and 8 of the key's major scale, climbing a whole tone and then a semitone up to the key note in
    octave 5 (E: C#5, D#5, E5)."""
    np = _np()
    top = tonic(key) + 12
    f = mf(top + (-3, -1, 0)[i])
    d = 0.55
    t = t_(d)
    r = rng(seed + i)
    x = (np.sin(2 * np.pi * f * t) * np.exp(-t / 0.20) + 0.28 * np.sin(2 * np.pi * 3.99 * f * t) * np.exp(-t / 0.035)
         + 0.10 * np.sin(2 * np.pi * 9.9 * f * t) * np.exp(-t / 0.012))
    x += lp(r.standard_normal(len(t)), 1500) * np.exp(-t / 0.006) * 0.05
    x *= np.minimum(1, t / 0.004)
    return norm(fade(x, 0.001, 0.12))


def _horn(f, dur, tau, att=0.018, level=1.0):
    """A warm brass-like note: a small stack of harmonics whose upper partials bloom a touch later, two voices a few
    cents apart."""
    np = _np()
    t = t_(dur)
    x = np.zeros(len(t))
    for det in (-3, 3):
        ff = f * 2 ** (det / 1200)
        for k, a in enumerate([1.0, 0.72, 0.52, 0.36, 0.24, 0.14, 0.08], start=1):
            x += a * np.sin(2 * np.pi * ff * k * t) * (1 - np.exp(-t / (0.010 * k + 0.004)))
    x *= np.minimum(1, t / att) * np.exp(-t / tau)
    return lp(x, 3200) * level * 0.5


def fanfare(key="E", seed=90):
    """The celebration sound, about 2.4 s: a party-popper bang, a confetti and streamer shower that falls and
    fades, a quick rising run of four notes into a held tonic chord on a warm horn, and a soft upward balloon whoop."""
    np = _np()
    d = 2.4
    t = t_(d)
    r = rng(seed)
    x = np.zeros(len(t))
    x += bp(r.standard_normal(len(t)), 900, 7500) * np.exp(-t / 0.008)
    x += np.sin(2 * np.pi * np.cumsum(70 + 80 * np.exp(-t / 0.02)) / SR) * np.exp(-t / 0.05) * 0.8
    x += lp(bp(r.standard_normal(len(t)), 1500, 6000), 6000) * np.exp(-t / 0.07) * 0.35
    rate = 1500 * np.exp(-np.maximum(0, t - 0.03) / 0.75) * (t > 0.03)
    hits = r.random(len(t)) < rate / SR
    imp = np.zeros(len(t))
    imp[hits] = r.uniform(0.2, 1.0, hits.sum()) * np.where(r.random(hits.sum()) < 0.5, -1, 1)
    shower = bp(imp, 2800, 9500) * 6.0
    hiss = (bp(r.standard_normal(len(t)), 3500, 8500) * np.exp(-np.maximum(0, t - 0.05) / 0.8)
            * (1 + 0.25 * np.sin(2 * np.pi * 17 * t)) * 0.06 * (t > 0.03))
    x += (shower + hiss) * np.minimum(1, t / 0.05)
    root = tonic(key)
    for i, m in enumerate([root, root + 4, root + 7, root + 12]):
        n = _horn(mf(m), 0.30, 0.08, 0.012, 0.55)
        j = int((0.11 + 0.06 * i) * SR)
        x[j:j + len(n)] += n[: len(x) - j]
    for m, lv in [(root, 0.8), (root + 12, 0.9), (root + 16, 0.8), (root + 19, 0.8)]:
        n = _horn(mf(m), 2.0, 0.55, 0.02, lv)
        j = int(0.36 * SR)
        x[j:j + len(n)] += n[: len(x) - j]
    w = int(0.42 * SR)
    u = np.arange(w) / SR
    wh = np.sin(2 * np.pi * np.cumsum(380 + 420 * (u / 0.42) ** 1.5) / SR) * np.sin(np.pi * u / 0.42) ** 2 * 0.18
    j = int(0.30 * SR)
    x[j:j + w] += wh
    return norm(fade(x, 0.0005, 0.35))


def sound(kind, seed, key="E", variant=0, note=0):
    """One house sound, peak 1.0 (levels are set at mix time)."""
    if kind in ("swoosh-out", "swoosh-in"):
        d = kind.split("-")[1]
        return swoosh(d, seed, VARS[d][variant])
    if kind in ("click-stand", "click-lanyard"):
        return click(kind.split("-")[1], seed)
    if kind == "cardflip":
        return cardflip(4, seed)
    if kind == "pop":
        return pop(seed)
    if kind == "bag":
        return bag_note(note, key)
    if kind == "fanfare":
        return fanfare(key)
    raise ValueError(f"unknown house sound {kind!r}")


# ---------------------------------------------------------------- the events file

def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def load_events(obj, film_s=MAX_FILM_S):
    """(key, the reveal times under the celebration rule's reveals key, [(kind, t, db, pan, note)] sorted, duplicates within MERGE_S merged); ValueError for
    anything else."""
    if not isinstance(obj, dict):
        raise ValueError("the events file is a JSON object with \"events\"")
    key = obj.get("key")
    if not isinstance(key, str):
        raise ValueError('the events file needs "key", the music\'s key (C, C#, Db, D, ... B)')
    tonic(key)
    rows = obj.get("events")
    if not (isinstance(rows, list) and 0 < len(rows) <= MAX_EVENTS and all(isinstance(x, dict) for x in rows)):
        raise ValueError(f'"events" has to be a list of 1 to {MAX_EVENTS} objects')
    out, known = [], kinds()
    for x in rows:
        kind, t, db, pan, note = x.get("kind"), x.get("t"), x.get("db", 0), x.get("pan", 0), x.get("note")
        if not (isinstance(kind, str) and kind in known):
            raise ValueError(f"an event's kind must be one of {', '.join(known)} (got {kind!r})")
        if not (_num(t) and 0 <= t <= film_s):
            raise ValueError(f"a {kind} event needs \"t\", a film second from 0 to {film_s:g}")
        if not (_num(db) and -24 <= db <= 6 and _num(pan) and -1 <= pan <= 1):
            raise ValueError(f"the {kind} event at {t:g} s: \"db\" must be -24 to 6 and \"pan\" -1 to 1")
        if note is not None and not (kind == "bag" and type(note) is int and note in (0, 1, 2)):
            raise ValueError(f"the {kind} event at {t:g} s: only a bag event takes \"note\", 0, 1 or 2")
        out.append((kind, float(t), float(db), float(pan), note))
    cel = celebration()
    reveals = cel["params"]["reveals"] if cel else None
    gp = obj.get(reveals, []) if reveals else []
    if not (isinstance(gp, list) and len(gp) <= 20 and all(_num(g) for g in gp)):
        raise ValueError(f'"{reveals}" has to be a list of film seconds')
    merged = []
    for e in sorted(out, key=lambda e: e[1]):
        if any(m[0] == e[0] and e[1] - m[1] < MERGE_S for m in merged[-8:]):
            continue
        merged.append(e)
    return key, [float(g) for g in gp], merged


def reveal_problems(reveals, events, cel):
    """Why a reveal the celebration rule `cel` lists has no celebration sound ([] when each has an event of the rule's
    sound within its within_s, and when there is no rule)."""
    if cel is None:
        return []
    p = cel["params"]
    hits = [e[1] for e in events if e[0] == p["sound"]]
    return [f"the {p['name']} reveal at {g:g} s has no {p['sound']} event within {p['within_s']:g} s ({cel['rule']})"
            for g in reveals if not any(abs(f - g) <= p["within_s"] for f in hits)]


def held_back(obj):
    """The keys of an events file, other than "events", that hold a list of events (`silent_on_word`, for instance):
    sounds the mix never plays. A sound on a word goes in "events", where the mix takes it DUCK_DB down (MU-12)."""
    if not isinstance(obj, dict):
        return []
    return sorted(k for k, v in obj.items() if k != "events" and isinstance(v, list)
                  and any(isinstance(x, dict) and "kind" in x for x in v))


def planned_events(plan):
    """The motion_events of qa-plan.json as [(kind, t, label)], or None when the plan has no such key; ValueError for a
    malformed list. The film step lists there each landing in the bag and each key move into the phone or out of it (MU-12)."""
    if not isinstance(plan, dict) or "motion_events" not in plan:
        return None
    rows = plan["motion_events"]
    if not (isinstance(rows, list) and len(rows) <= MAX_EVENTS and all(isinstance(x, dict) for x in rows)):
        raise ValueError(f"qa-plan motion_events has to be a list of at most {MAX_EVENTS} objects")
    out, planned = [], planned_kinds()
    for x in rows:
        kind, t = x.get("kind"), x.get("t")
        if not (isinstance(kind, str) and kind in planned):
            raise ValueError(f"a motion event's kind must be one of {', '.join(planned)} (got {kind!r})")
        if not (_num(t) and 0 <= t <= MAX_FILM_S):
            raise ValueError(f"the {kind} motion event needs \"t\", a film second from 0 to {MAX_FILM_S:g}")
        out.append((kind, float(t), str(x.get("label", ""))[:LABEL_MAX]))
    return sorted(out, key=lambda e: e[1])


def held_back_problem(obj):
    """One line naming the event lists the mix never plays, or None."""
    keys = held_back(obj)
    return (f"house-sounds.json {', '.join(repr(k) for k in keys)} holds events the mix never plays: a new film puts each "
            f"in \"events\", where a sound on a word is ducked {-DUCK_DB:g} dB; older films and reused approved audio mix "
            "with --kept-script") if keys else None


def unmatched(planned, played, where):
    """The planned events with no played (kind, t) of their own kind within PLANNED_TOL_S, one played sound each."""
    free, probs = list(played), []
    for kind, t, label in planned:
        near = [i for i, (k, et) in enumerate(free) if k == kind and abs(et - t) <= PLANNED_TOL_S]
        if near:
            free.pop(min(near, key=lambda i: abs(free[i][1] - t)))
        else:
            probs.append(f"the {kind} at {t:g} s ({label or 'no label'}) has no {kind} sound of its own in {where} within "
                         f"{PLANNED_TOL_S:g} s")
    return probs


def coverage_problems(planned, obj):
    """Why the planned motion events are not all sounds the mix would play from this events file ([] when each has a
    sound of its own kind within PLANNED_TOL_S, after load_events' merge, and nothing is held back)."""
    hb = held_back_problem(obj)
    probs = [hb] if hb else []
    if not planned:
        return probs
    try:
        _, _, events = load_events(obj)
    except ValueError as e:
        return probs + [f"house-sounds.json: {e}"]
    return probs + unmatched(planned, [(e[0], e[1]) for e in events], "house-sounds.json \"events\" as the mix reads them")


# ---------------------------------------------------------------- placing the sounds

def db(v):
    return 20 * math.log10(max(float(v), 1e-9))


class Mix:
    """The film's audio as the page plays it: the master (stereo, the render's own mix), and the bed and voice it
    was made from at the gains they play at."""

    def __init__(self, master, voice, bed):
        np = _np()
        self.m, self.v, self.b = master, voice, bed
        self.voice_pk = db(np.abs(self.v).max())
        w = int(0.02 * SR)
        n = len(self.v) // w
        frames = self.v[: n * w, 0].reshape(n, w)
        self.venv = 10 * np.log10(np.maximum((frames ** 2).mean(axis=1), 1e-18))

    def voice_active(self, t):
        """A word is sounding from 60 ms before to 150 ms after the hit."""
        a, b = max(int((t - 0.06) / 0.02), 0), int((t + 0.15) / 0.02)
        seg = self.venv[a:b]
        return bool(len(seg) and seg.max() > self.voice_pk - 28)

    def bed_peak(self, t):
        """The bed's peak around the hit, or None where the bed is silent (or ended)."""
        a, b = max(int((t - 0.25) * SR), 0), int((t + 0.25) * SR)
        seg = self.b[a:b]
        pk = db(_np().abs(seg).max()) if len(seg) else -180.0
        return pk if pk > BED_SILENT_DB else None


def place(mix, events, key="E"):
    """(the house sounds as a stereo track the master's length, one report row per event). The celebration rule's
    sound is never ducked under a word and may go its own bed_over_db over the bed."""
    np = _np()
    out = np.zeros_like(mix.m)
    rows, last, swooshes, bag_run, families = [], {}, {}, None, kinds()
    cel = (celebration() or {}).get("params")
    for i, (kind, t, xdb, pan, note) in enumerate(events):
        anchor, base = families[kind]
        grp = kind.split("-")[0]
        k = last[grp][1] + 1 if grp in last and t - last[grp][0] < REPEAT_S else 0
        last[grp] = (t, k)
        variant = None
        if grp == "swoosh":
            n = swooshes.get(kind, 0)
            variant, swooshes[kind] = SWOOSH_ORDER[n % len(SWOOSH_ORDER)], n + 1
        if kind == "bag":
            bag_run = (t, bag_run[1] + 1) if bag_run and t - bag_run[0] < BAG_RUN_S else (t, 0)
            note = bag_run[1] % 3 if note is None else note
        x = sound(kind, 100 + 7 * i + SEED_OFFSET[kind], key, variant or 0, note or 0)
        pf = 1.0 if kind in TONAL else PITCH[(i + k) % len(PITCH)]
        if pf != 1.0:
            x = resample(x, pf)
        if cel and kind == cel["sound"]:
            lvl, va, over = mix.voice_pk + base + xdb, False, cel["bed_over_db"]
        else:
            va = mix.voice_active(t)
            lvl = (mix.voice_pk + base + xdb + (0.0 if kind in TONAL else LEVEL[i % len(LEVEL)]) + REPEAT_DB * min(k, 2)
                   + (DUCK_DB if va else 0.0))
            over = BED_OVER_DB
        bed_pk = mix.bed_peak(t)
        capped = bed_pk is not None and lvl > bed_pk + over
        lvl = lvl if bed_pk is None else min(lvl, bed_pk + over)
        x = x * 10 ** (lvl / 20)
        anchor = 0.6 * len(x) / SR if anchor is None else anchor / pf
        th = (pan + 1) * math.pi / 4
        s = int(round((t - anchor) * SR))
        a0, e = max(s, 0), min(s + len(x), len(out))
        if e > a0:
            out[a0:e, 0] += x[a0 - s:e - s] * math.cos(th)
            out[a0:e, 1] += x[a0 - s:e - s] * math.sin(th)
        rows.append(dict(kind=kind, t=round(t, 3), variant=variant, note=note if kind == "bag" else None, pitch=round(pf, 2),
                         peak_dbfs=round(lvl, 1), under_voice_peak=round(lvl - mix.voice_pk, 1), voice_word=va,
                         bed_pk=None if bed_pk is None else round(bed_pk, 1), bed_silent=bed_pk is None,
                         capped_by_bed=bool(capped), repeat=int(k)))
    return out, rows


def audibility_problems(rows, cel):
    """Why a placed celebration sound (the rule `cel`'s) would not be clearly heard ([] when there is no rule)."""
    if cel is None:
        return []
    p = cel["params"]
    return [f"the celebration at {r['t']:g} s would sit {-r['under_voice_peak']:g} dB below the voice peak (capped by a "
            f"quiet bed): it must be clearly heard, at most {-p['min_under_voice_db']:g} dB under ({cel['rule']})"
            for r in rows if r["kind"] == p["sound"] and r["under_voice_peak"] < p["min_under_voice_db"]]


def fit_gains(master, voice, bed):
    """The voice and bed gains that best rebuild the master's left channel (least squares on every 5th sample)."""
    np = _np()
    n = min(len(master), len(voice), len(bed))
    X = np.stack([voice[:n:5, 0], bed[:n:5, 0]], 1)
    return [float(c) for c in np.linalg.lstsq(X, master[:n:5, 0], rcond=None)[0]]


# ---------------------------------------------------------------- files

DEMUXER = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".wav": "wav"}


def decode(path, seconds=MAX_FILM_S):
    """A file's first audio stream as 48 kHz stereo float samples, its demuxer pinned by its file ending."""
    np = _np()
    dm = DEMUXER.get(os.path.splitext(path)[1].lower())
    if dm is None:
        raise SystemExit(f"{path}: an MP4, MOV, M4V or WAV file is needed")
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-t", f"{seconds:.3f}", "-f", dm, "-protocol_whitelist", "file",
                        "-i", path, "-map", "0:a:0", "-ac", "2", "-ar", str(SR), "-f", "f32le", "pipe:1"],
                       capture_output=True, timeout=600)
    if r.returncode != 0:
        raise SystemExit(f"{path}: ffmpeg could not decode its audio: {r.stderr.decode('utf-8', 'replace')[-300:]}")
    return np.frombuffer(r.stdout, dtype="<f4").reshape(-1, 2).astype(float)


def wav_bytes(x):
    """16-bit PCM WAV bytes, mono or stereo."""
    import io
    import wave
    np = _np()
    x = x if x.ndim == 2 else x[:, None]
    pcm = np.clip(np.round(x * 32767), -32768, 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(x.shape[1])
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def true_peak(mp4):
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-f", "mov", "-protocol_whitelist", "file", "-i", mp4,
                        "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True, timeout=600)
    try:
        return float(r.stderr.split("True peak:")[1].split("Peak:")[1].split("dBFS")[0])
    except (IndexError, ValueError):
        raise SystemExit(f"{mp4}: could not measure the true peak: {r.stderr[-300:]}") from None


def mux(master, wav, out):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "mov", "-protocol_whitelist", "file", "-i", master,
                    "-f", "wav", "-protocol_whitelist", "file", "-i", wav, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                    "-c:a", "aac", "-b:a", "320k", "-ar", str(SR), "-movflags", "+faststart", "-f", "mp4", out],
                   check=True, timeout=900)


def cmd_palette(a):
    out = safe_io.makedirs(os.path.abspath(a.out), os.path.abspath(a.out))
    names = {"swoosh - out of phone": lambda v: sound("swoosh-out", 11, a.key, v),
             "swoosh - into phone": lambda v: sound("swoosh-in", 12, a.key, v)}
    made = []
    for name, fn in names.items():
        for v in range(len(SWOOSH_ORDER)):
            p = os.path.join(out, f"{name} - variant {v + 1}.wav")
            safe_io.write_bytes(p, wav_bytes(fn(v) * 10 ** (-3 / 20)), out)
            made.append(p)
    np = _np()
    notes = np.zeros(int(1.75 * SR))
    for i in range(3):
        n = bag_note(i, a.key)
        notes[int(0.6 * i * SR):int(0.6 * i * SR) + len(n)] += n
    for name, x in (("click - display stand seats", click("stand", 21)), ("click - lanyard clips on", click("lanyard", 22)),
                    ("card flip - counter changes", cardflip(4, 31)), ("pop - logo pops in", pop(41)),
                    (f"bag - three rising notes - marimba - {a.key}", norm(notes)), (f"celebration - {a.key}", fanfare(a.key))):
        p = os.path.join(out, name + ".wav")
        safe_io.write_bytes(p, wav_bytes(x * 10 ** (-3 / 20)), out)
        made.append(p)
    print(json.dumps({"wrote": made}, indent=1))


def cmd_mix(a):
    np = _np()
    film = os.path.abspath(a.film)
    top = safe_io.top_of(film)
    events_bytes = safe_io.read_bytes(a.events, top, cap=4 * safe_io.MB)
    try:
        events_obj = json.loads(events_bytes.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise SystemExit(f"{a.events}: {e}") from None
    master = safe_io.check_input(a.master, top)
    out = os.path.abspath(a.out)
    if os.path.splitext(out)[1].lower() != ".mp4":
        raise SystemExit("--out must be an .mp4 file")
    report = os.path.join(film, "qa", "house-sounds.json")
    if safe_io.exists(report, film):
        prior = safe_io.read_json(report, film)
        if isinstance(prior, dict) and prior.get("out_sha256") == safe_io.sha256(master, top):
            raise SystemExit(f"{a.master} is the output of an earlier house-sounds mix: mix onto the render before it "
                             "(the sounds would be laid on twice)")
    try:
        load_events(events_obj)
    except ValueError as e:
        raise SystemExit(f"{a.events}: {e}") from None
    if held_back(events_obj) and not a.kept_script:
        raise SystemExit(f"{a.events}: {held_back_problem(events_obj)}")
    bed_rel = os.path.normpath(a.bed)
    if os.path.isabs(bed_rel) or bed_rel.split(os.sep)[0] == ".." or os.path.splitext(bed_rel)[1].lower() != ".wav":
        raise SystemExit(f"--bed {a.bed!r}: a .wav file given relative to the film")
    voice = decode(safe_io.check_input(os.path.join(film, "assets", "voice", "narration-full.wav"), film))
    bed = decode(safe_io.check_input(os.path.join(film, bed_rel), film))
    m = decode(master)
    n = len(m)
    pad = lambda x: np.concatenate([x[:n], np.zeros((max(0, n - len(x)), 2))])  # noqa: E731
    voice, bed = pad(voice), pad(bed)
    gains = fit_gains(m, voice, bed)
    if not all(GAIN_RANGE[0] <= g <= GAIN_RANGE[1] for g in gains):
        raise SystemExit(f"the narration or the bed ({bed_rel}) is not in {a.master} (fitted gains {gains}): mix onto the "
                         "render made from them")
    mix = Mix(m, voice * gains[0], bed * gains[1])
    try:
        key, reveals, events = load_events(events_obj, n / SR)
    except ValueError as e:
        raise SystemExit(f"{a.events}: {e}") from None
    cel = celebration()
    problems = reveal_problems(reveals, events, cel)
    sfx, rows = place(mix, events, key)
    problems += audibility_problems(rows, cel)
    if problems:
        raise SystemExit("\n".join(problems))
    total = m + sfx
    with safe_io.private_dir() as tmp:
        wav, enc = os.path.join(tmp, "mix.wav"), os.path.join(tmp, "out.mp4")
        gain = 0.0
        for _ in range(6):
            safe_io.write_bytes(wav, wav_bytes(total * 10 ** (gain / 20)), tmp)
            mux(master, wav, enc)
            tp = true_peak(enc)
            if tp <= TRUE_PEAK_MAX:
                break
            gain -= (tp - TRUE_PEAK_MAX) + 0.1
        else:
            raise SystemExit(f"the mix stays over {TRUE_PEAK_MAX:g} dBTP ({tp:g}) after six tries")
        safe_io.copy_into(enc, tmp, out, top)
    res = {"master": master, "master_sha256": safe_io.sha256(master, top), "out": out, "out_sha256": safe_io.sha256(out, top),
           "events_sha256": hashlib.sha256(events_bytes).hexdigest(),
           "key": key, "bed": bed_rel, "gains": gains, "voice_peak_dbfs": round(mix.voice_pk, 2), "true_peak_dbtp": tp,
           "extra_gain_db": round(gain, 2), **({cel["params"]["reveals"]: reveals} if cel else {}), "sounds": len(rows),
           "events": rows}
    safe_io.write_json(report, res, film, indent=1)
    print(json.dumps({k: res[k] for k in ("out", "sounds", "true_peak_dbtp", "extra_gain_db")}, indent=1))


def cmd_keep(a):
    """Keep the checked render as the master the mix is made from: renders/video.mp4 copied to
    renders/before-house-sounds.mp4 (a fresh file renamed into place, no link followed), unless renders/video.mp4 is
    already the house-sounds mix qa/house-sounds.json names, so running the qa step's tail again never overwrites the
    clean master with a mixed one."""
    film = os.path.abspath(a.film)
    top = safe_io.top_of(film)
    src, dst = os.path.join(film, "renders", "video.mp4"), os.path.join(film, "renders", PRE_MIX)
    report = os.path.join(film, "qa", "house-sounds.json")
    prior = safe_io.read_json(report, film) if safe_io.exists(report, film) else None
    if isinstance(prior, dict) and prior.get("out_sha256") == safe_io.sha256(src, top):
        print(json.dumps({"master": dst, "copied": False, "why": "renders/video.mp4 is already the house-sounds mix"}))
        return
    safe_io.copy_into(src, top, dst, top)
    print(json.dumps({"master": dst, "copied": True}))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("palette")
    p.add_argument("--out", required=True)
    p.add_argument("--key", required=True)
    m = sub.add_parser("mix")
    m.add_argument("--film", required=True)
    m.add_argument("--events", required=True)
    m.add_argument("--master", required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--bed", default=os.path.join("assets", "bgm", "bed-ducked.wav"))
    m.add_argument("--kept-script", action="store_true",
                   help="the job file says the film is older or reuses approved audio: mix an events file that also holds "
                        "a list the mix does not play, as it was approved")
    k = sub.add_parser("keep")
    k.add_argument("--film", required=True)
    packs.brand_arg(m)
    packs.brand_arg(k)
    packs.job_arg(m)
    packs.job_arg(k)
    a = ap.parse_args()
    packs.select_cli(getattr(a, "brand", None), getattr(a, "project", None))
    _JOB.update(job=packs.read_job(getattr(a, "job", None)), film=getattr(a, "film", None))
    try:
        tonic(a.key) if a.cmd == "palette" else None
    except ValueError as e:
        raise SystemExit(str(e)) from None
    {"palette": cmd_palette, "mix": cmd_mix, "keep": cmd_keep}[a.cmd](a)


if __name__ == "__main__":
    main()
