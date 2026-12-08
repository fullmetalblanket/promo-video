#!/usr/bin/env python3
"""The music bed under the narration: an operator-supplied track or a generated (Lyria) take.

Usage:
  python3 scripts/pyrun.py numpy music_bed.py file --film <film> --src <track> [--gain -6.0]
  python3 scripts/pyrun.py numpy music_bed.py generated --film <film> --src <lyria take.wav> [--mid -27.8]
  ... --end lift [--lift 12.5]   the ending the first approved beds were made with, before the stinger

Reads <film>/timing.json (DUR, cuts, words; written by narration.py) and the narration
<film>/assets/voice/narration-full.wav. "file" also reads <film>/music-work/edit.json
(musicplan.py snap). Writes <film>/assets/bgm/bed.wav (before ducking) and
<film>/assets/bgm/bed-ducked.wav (the one the film plays: the ducked bed with the end-card stinger in it), and records audio_meta.json "bgm".
Scratch files go to a private temp folder, never inside the film; every film file goes through safe_io. Never re-pitches or time-stretches (MU-2, MU-7).

file (the chain an approved operator-track film was made with):
  1. edit: track S0 -> J1, then J2 -> end, 40 ms equal-power crossfade 5 ms before the downbeat,
     so the track's final downbeat lands on the logo cut; 0.6 s fade-in
  2. tone: high-pass 38 Hz, 2nd-order low-pass 11 kHz, high shelf -1.75 dB from 3.5 kHz,
     -2.5 dB dip at 2.2 kHz (1.8 octaves) (MU-4)
  3. level rider: 3 s window, about 2 s smoothing, -9 to +3 dB toward the 30th percentile level;
     the last bar and the final hit 2 dB down
  4. a synthesised room tail (decay about 0.7 s, low-passed at 2.5 kHz) on the final hit; 1.2 s fade to the end
  5. compressor 2:1 (40 ms / 500 ms), peak cap -8 dBFS, fixed gain (default -6 dB), then ducking
     under the narration: sidechain ratio 1.5, attack 120 ms, release 1.8 s
  6. the ending (MU-5, both chains): the bed fades beneath the logo reveal and the operator's end-card stinger
     (the brand pack's end_card.sound, scripts/stinger.py) is added at the logo cut less 0.05 s, with no gain. The 0.9 s fade
     begins 0.7 s ahead of the stinger, after which the bed makes no sound from 0.2 s into it until the film ends: the last
     downbeat of the track, room tail and end fade stay in bed.wav and are not heard. Samples before
     the fade are untouched. The film must hold 6.95 s past the logo cut, and a sum that reaches full scale is refused.
     --end lift is the earlier ending instead (no stinger, no fade under the logo): from 0.1 s past the final line
     ahead of the logo, +12.5 dB over 1.4 s (raised cosine), -5 dB from 0.15 s ahead of the first word on the logo, soft
     peak cap -4.4 dBFS. It is kept so the first approved beds can still be rebuilt as they were
  7. the house sounds (MU-10, MU-11, both chains, with the stinger ending only): each tap in timing.json "taps" gets the
     operator's sound for its kind (scripts/house_sounds.py), hitting as the touch happens, at unity gain, and each
     "clip_audio" window gets its staged clip's own audio at the level MU-11 fixes. Tap sounds are never made quieter.
     Beneath a loud tap sound (for example one peaking at -0.29 dBFS) the music dips only as far as keeps bed and sound
     together below full scale (eased over 0.25 s inside the sound, as the bed fades under the stinger); a sum that still
     reaches full scale, with the bed or with the narration over it, is refused with the remedy
generated (the chain an approved generated-bed film was made with):
  EQ (sub rumble and the >15 kHz noise band out), mid band (300 Hz - 2 kHz) RMS matched to
  --mid dBFS, 0.9 s fade-in, 2.6 s fade-out, isolated transients over -6.2 dBFS eased with a
  60 ms gain dip (no limiter), ducking ratio 1.8, attack 200 ms, release 1.2 s; then the same ending.
Either chain: when its ducking lifts the music in the speech gaps more than 4 dB over the music under speech
(MU-1, measured as audio_check.py does), gentler ducking is tried in turn (DUCK_STEPS) unless --duck-ratio or
--duck-release is given.
"""
import argparse
import io
import json
import math
import os
import re
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("music_bed.py")

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa"))
import packs  # noqa: E402
import safe_io  # noqa: E402
import audio_check  # noqa: E402
import stinger  # noqa: E402
import house_sounds  # noqa: E402

SR = 48000
# (ratio, release ms), None keeping the chain's own: tried in order when the chain's ducking lifts the music in the
# speech gaps past the MU-1 limit, each only when it holds longer or dips less than the chain, and none that leaves
# the voice less than 16 dB over the music. Release first: on an approved take release 2500 cut the gap rise from 4.0 to
# 2.3 dB and kept the voice over the music, where ratio 1.3 cost 2.8 dB of it.
DUCK_STEPS = ((None, 2500), (None, 3500), (1.5, 3500), (1.3, 3500))
FILM = TMP = None  # the film folder (agent-writable: every file through safe_io) and this run's private work folder


def root_of(f):
    return FILM if os.path.abspath(f).startswith(FILM + os.sep) else TMP


def src_input(f):
    """A source the tools read: checked through safe_io inside the film or the output folder, else the operator's file."""
    return safe_io.src_input(f, FILM)


def ff(out, *a):
    """ffmpeg with `a` as its inputs and filters, writing `out` through a fresh file renamed into place on success."""
    with safe_io.tool_output(out, root_of(out)) as t:
        subprocess.run(["ffmpeg", "-v", "error", "-y", *a, t], check=True)


def read_wav(f):
    return wave.open(io.BytesIO(safe_io.read_bytes(f, root_of(f), 1024 * safe_io.MB)))


def write_wav(f, frames):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(frames)
    safe_io.write_bytes(f, buf.getvalue(), root_of(f))


def load(f):
    with read_wav(f) as w:
        ch = w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768
    return x.reshape(-1, ch)


def save(f, y):
    write_wav(f, (np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())


def timing(film):
    t = safe_io.read_json(os.path.join(film, "timing.json"), film)
    logo = t["cuts"][-2]
    words = t.get("words", [])
    before = [w["end"] for w in words if w["start"] < logo]
    after = [w["start"] for w in words if w["start"] >= logo]
    t["lift_from"] = (max(before) + 0.1) if before else logo - 2.0
    t["powered"] = min(after) if after else logo + 0.5
    return t


def lift(path, start, powered, dur, swell):
    """The ending before the stinger (--end lift): the bed rises after the last line, eases back for the closing line, rings out. Samples before the lift stay bit for bit."""
    with read_wav(path) as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).copy()
    z = raw.astype(float) / 32768
    tt = np.arange(len(z)) / SR
    sm = lambda u: (1 - np.cos(np.clip(u, 0, 1) * np.pi)) / 2
    g = swell * sm((tt - start) / 1.4) - 5.0 * sm((tt - (powered - 0.15)) / 0.3)
    k0 = int(start * SR)
    z[k0:] = np.tanh(z[k0:] * (10 ** (g[k0:] / 20))[:, None] / 0.6) * 0.6
    raw[k0:] = np.round(np.clip(z[k0:], -1, 1) * 32767).astype("<i2")
    write_wav(path, raw[:int(dur * SR)].tobytes())


def end_stinger(path, logo, dur):
    """MU-5: the bed fades beneath the logo reveal and the operator's stinger is added at its place, with no gain.
    Samples before the fade stay bit for bit."""
    snd = stinger.sound()
    hold = snd["hold_s"]
    start, fade, silent = stinger.place(logo)
    if dur - logo < hold - 0.005:
        sys.exit(f"refusing: the film ends {dur - logo:.2f} s past the logo cut and the end-card stinger needs "
                 f"{hold} s: plan.json's last cut is the logo cut plus {hold} (layout_onsets.py sets it)"
                 + (". Or " + stinger.older_hint(FILM) if stinger.older_hint(FILM) else ""))
    if fade < 0:
        sys.exit("refusing: the logo cut is too early for the bed to fade under the stinger")
    with read_wav(path) as w:
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).copy()
    st = np.frombuffer(stinger.pcm(snd["path"], snd["sha256"]), dtype="<i2").reshape(-1, 2).astype(float)
    raw = raw[:int(dur * SR)]
    k0, a0 = int(fade * SR), int(round(start * SR))
    z = raw[k0:].astype(float)
    tt = (np.arange(len(z)) + k0) / SR
    z *= (np.cos(np.clip((tt - fade) / stinger.BED_FADE_S, 0, 1) * np.pi / 2) ** 2)[:, None]
    n = min(len(st), len(raw) - a0)
    z[a0 - k0:a0 - k0 + n] += st[:n]
    peak = float(np.abs(z).max()) if len(z) else 0.0
    if peak >= 32767:
        sys.exit("refusing: the bed's fade and the end-card stinger reach full scale where they overlap; lower the bed "
                 "(--gain, --mid), never the stinger")
    raw[k0:] = np.round(z).astype("<i2")
    write_wav(path, raw.tobytes())
    return {"file": snd["rel"], "sha256": snd["sha256"], "start_s": round(start, 3), "gain_db": 0.0,
            "bed_fade_from_s": round(fade, 3), "bed_silent_from_s": round(silent, 3), "seconds_in_film": round(n / SR, 3),
            "peak_dbfs": round(20 * math.log10(max(peak, 1) / 32768), 2)}


def add_house_sounds(path, T, voice):
    """MU-10, MU-11: the tap sounds and the clips' own audio added to the ducked bed at their places. Returns what was
    added for audio_meta.json, or None when timing.json declares neither."""
    try:
        taps, clips = house_sounds.taps_of(T), house_sounds.clips_of(T)
        if not taps and not clips:
            return None
        with read_wav(path) as w:
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").reshape(-1, 2).astype(float) / 32768
        v = audio_check.channels(voice, FILM)[0]
        cparts = house_sounds.clip_parts(clips, v, T.get("words"), FILM)
        tparts = house_sounds.tap_parts(taps, len(raw), T["cuts"][-2])
        gain, dips = house_sounds.bed_dip(raw, taps, tparts)
    except ValueError as e:
        sys.exit(f"refusing: {e}")
    z = raw * gain[:, None] + house_sounds.track(tparts, len(raw)) + house_sounds.track(cparts, len(raw))
    n = min(len(z), len(v))
    full = 32767 / 32768
    for what, y, remedy in (("the bed", np.abs(z), "lower the bed there (--gain, --mid) or move the touch"),
                            ("the bed and the narration", np.abs(z[:n] + v[:n, :1]),
                             "shift the tap away from the spoken word, or get a quieter master from the operator")):
        if y.size and y.max() >= full:
            sys.exit(f"refusing: a house sound over {what} reaches full scale at {int(np.argmax(y.max(axis=1))) / SR:.2f} s. "
                     f"The operator's tap sounds play at their own level and are never turned down: {remedy}")
    write_wav(path, np.round(z * 32768).astype("<i2").tobytes())
    known = house_sounds.taps()
    return {"taps": [{"t": t, "kind": k, "file": known[k][0], "sha256": known[k][1],
                      "start_s": round(t - known[k][2], 3), "gain_db": 0.0} for t, k in taps],
            "bed_dips": dips,
            "clip_audio": [{"from": a, "to": b, "file": f, "clip_from": off,
                            "peak_under_voice_peak_db": house_sounds.CLIP_UNDER_VOICE_PEAK_DB, "note": part[2]}
                           for (a, b, f, off), part in zip(clips, cparts)]}


def bed_from_file(a, film, T, tmp):
    ed = safe_io.read_json(os.path.join(film, "music-work", "edit.json"), film)["edit"]
    DUR, LOGO = T["DUR"], T["cuts"][-2]
    ff(tmp + "src.wav", "-i", src_input(a.src), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le")
    x = load(tmp + "src.wav")
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    S0, J1, J2, HIT = ed["s0"], ed["j1"], ed["j2"], ed["hit"]
    if J1 is None:
        y = x[int(S0 * SR):].copy()
        join = None
    else:
        xf, pre = int(ed["xfade"] * SR), int(ed["pre"] * SR)
        A = x[int(S0 * SR):int(J1 * SR) - pre].copy()
        B = x[int(J2 * SR) - pre - xf:].copy()
        k = np.linspace(0, np.pi / 2, xf)[:, None]
        A[-xf:] = A[-xf:] * np.cos(k) + B[:xf] * np.sin(k)
        y = np.concatenate([A, B[xf:]])
        join = len(A) / SR
    fi = int(0.6 * SR)
    y[:fi] *= np.sin(np.linspace(0, np.pi / 2, fi))[:, None] ** 2
    hit_film = (HIT - J2 + join) if join is not None else HIT - S0
    if len(y) < (DUR + 1) * SR:
        y = np.concatenate([y, np.zeros((int((DUR + 1) * SR) - len(y), 2))])
    save(tmp + "edit.wav", y)
    ff(tmp + "tone.wav", "-i", tmp + "edit.wav", "-af",
       "highpass=f=38:p=2,lowpass=f=11000:p=2,highshelf=f=3500:g=-1.75:t=q:w=0.7,equalizer=f=2200:t=o:w=1.8:g=-2.5")
    y = load(tmp + "tone.wav")
    hop = 4800
    m = y.mean(1)
    e = np.array([np.sqrt(np.mean(m[max(0, i - int(1.5 * SR)):i + int(1.5 * SR)] ** 2)) for i in range(0, len(m), hop)])
    lv = 20 * np.log10(e + 1e-6)
    end = int((hit_film + 0.6) * SR) // hop
    body = lv[int(8 * SR / hop):end]
    target = float(np.percentile(body, 30))
    g = np.clip(target - lv, -9, 3)
    g[lv < -50] = 0
    g[end:] = g[end - 1]
    kern = np.hanning(int(2 * SR / hop) | 1)
    kern /= kern.sum()
    g = np.convolve(np.pad(g, len(kern) // 2, mode="edge"), kern, "valid")
    gs = np.interp(np.arange(len(m)), np.arange(len(g)) * hop, g)
    gs -= 2.0 * np.clip((np.arange(len(m)) / SR - (LOGO - 3.4)) / 1.5, 0, 1)
    y = y * (10 ** (gs / 20))[:, None]
    stop = int((hit_film + 0.63) * SR)
    rng = np.random.default_rng(20)
    n = int(3.0 * SR)
    t = np.arange(n) / SR
    ir = np.stack([rng.normal(0, 1, n), rng.normal(0, 1, n)], 1) * np.exp(-t / 0.7)[:, None]
    IR = np.fft.rfft(ir, axis=0)
    f = np.fft.rfftfreq(n, 1 / SR)
    ir = np.fft.irfft(IR * (1 / (1 + (f / 2500) ** 2))[:, None] * (1 - 1 / (1 + (f / 120) ** 2))[:, None], n, axis=0)
    src = y[stop - int(0.7 * SR):stop].copy()
    src *= np.hanning(2 * len(src))[:len(src), None] ** 0.5
    L = len(src) + n
    wet = np.stack([np.fft.irfft(np.fft.rfft(src[:, c], L) * np.fft.rfft(ir[:, c], L), L) for c in (0, 1)], 1)
    wet *= 1.3 * np.sqrt(np.mean(src ** 2)) / np.sqrt(np.mean(wet[len(src):len(src) + int(0.3 * SR)] ** 2) + 1e-12)
    p = stop - int(0.7 * SR)
    y = y[:int((DUR + 0.5) * SR)]
    q = min(len(y) - p, len(wet))
    y[p:p + q] += wet[:q]
    fo = int(1.2 * SR)
    y = y[:int(DUR * SR)]
    y[-fo:] *= np.cos(np.linspace(0, np.pi / 2, fo))[:, None] ** 2
    save(tmp + "rider.wav", y)
    bed = os.path.join(film, "assets", "bgm", "bed.wav")
    ff(bed, "-i", tmp + "rider.wav", "-af", f"acompressor=threshold=0.1:ratio=2:attack=40:release=500:knee=6:makeup=1,"
       f"alimiter=limit=0.4:attack=5:release=200:level=disabled,volume={a.gain}dB", "-ar", str(SR))
    return bed, {"source": f"{os.path.abspath(a.src)} (operator-supplied)", "mode": "file", "provider": "operator-supplied",
                 "edit": (f"track {S0:.2f}-{J1:.2f} s + {J2:.2f} s-end, 40 ms equal-power crossfade at film {join:.2f} s"
                          if join is not None else f"track from {S0:.2f} s, no join"),
                 "final_downbeat_film": round(hit_film, 3), "gain_db": a.gain, "time_stretch": "none",
                 "duck": "sidechain ratio 1.5, attack 120 ms, release 1.8 s", "fade_in_s": 0.6, "fade_out_s": 1.2}, \
        "sidechaincompress=threshold=0.02:ratio=1.5:attack=120:release=1800:makeup=1:knee=8"


def bed_from_generated(a, film, T, tmp):
    DUR = T["DUR"]
    EQ = ("firequalizer=gain_entry='entry(0,-70);entry(30,-45);entry(45,-24);entry(60,-14);entry(80,-9);entry(120,-5.5);entry(200,-2.5);entry(320,0);"
          "entry(14000,0);entry(15200,-30);entry(16000,-70);entry(24000,-80)':accuracy=4:wfunc=blackman")
    ff(tmp + "eq.wav", "-i", src_input(a.src), "-t", str(DUR), "-af", EQ, "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s24le")
    e = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", tmp + "eq.wav", "-af", "highpass=f=300,lowpass=f=2000,astats=measure_perchannel=none",
                        "-f", "null", "-"], capture_output=True, text=True).stderr
    gain = round(a.mid - float(re.findall(r"RMS level dB: ([-\d.]+)", e)[-1]), 2)
    bed = os.path.join(film, "assets", "bgm", "bed.wav")
    ff(bed, "-i", tmp + "eq.wav", "-af", f"volume={gain}dB,afade=t=in:d=0.9,afade=t=out:st={DUR - 2.6}:d=2.6,apad=whole_dur={DUR}",
       "-t", str(DUR), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le")
    with read_wav(bed) as w:
        nf = w.getnframes()
        pcm = np.frombuffer(w.readframes(nf), dtype="<i2").reshape(-1, 2).astype(float)
    ceil = 32768 * 10 ** (-6.2 / 20)
    fr = np.abs(pcm).max(axis=1)
    half = int(0.03 * SR)
    gainv = np.ones(nf)
    i, fixes = 0, []
    while i < nf:
        if fr[i] > ceil:
            j = i
            while j < nf and (fr[j] > ceil or fr[j:j + 240].max() > ceil):
                j += 1
            c, span = (i + j) // 2, half + (j - i) // 2
            gg = ceil / fr[i:j + 1].max()
            inner = (j - i) / 2 / span
            ks = np.arange(max(0, c - span), min(nf, c + span))
            xx = np.abs(ks - c) / span
            mm = np.where(xx <= inner, gg, gg + (1 - gg) * (0.5 - 0.5 * np.cos(np.pi * (xx - inner) / max(1e-9, 1 - inner))))
            gainv[ks] = np.minimum(gainv[ks], mm)
            fixes.append((round(c / SR, 2), round(20 * math.log10(gg), 1)))
            i = c + span
        else:
            i += 1
    save(bed, pcm / 32768 * gainv[:, None])
    print("eased transients (s, dB):", fixes)
    return bed, {"source": os.path.abspath(a.src), "mode": "generate", "provider": "lyria-realtime-exp", "gain_db": gain,
                 "time_stretch": "none", "duck": "sidechain ratio 1.8, attack 200 ms, release 1.2 s", "fade_in_s": 0.9, "fade_out_s": 2.6}, \
        "sidechaincompress=threshold=0.035:ratio=1.8:attack=200:release=1200:makeup=1:knee=6"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("file", "generated"))
    ap.add_argument("--film", required=True)
    ap.add_argument("--src", required=True)
    ap.add_argument("--gain", type=float, default=-6.0, help="file mode: fixed gain after the peak cap")
    ap.add_argument("--mid", type=float, default=-27.8, help="generated mode: 300 Hz - 2 kHz RMS target, dBFS")
    ap.add_argument("--end", choices=("stinger", "lift"), default="stinger",
                    help="stinger (the house ending, MU-5): the bed fades under the logo reveal and the operator's end-card "
                         "stinger is added; lift: the earlier ending the first approved beds were made with")
    ap.add_argument("--lift", type=float, default=12.5, help="with --end lift: how far the bed rises once the final line ends, in dB (0 = none)")
    ap.add_argument("--duck-ratio", type=float, help="override the chain's ducking ratio (lower = less dip under the voice, "
                                                     "so a smaller gap-rise, MU-1)")
    ap.add_argument("--duck-release", type=int, help="override the ducking release, ms (longer = the music stays down "
                                                     "through short gaps, so a smaller gap-rise)")
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    global FILM, TMP
    film = FILM = os.path.abspath(a.film)
    T = timing(film)
    with safe_io.private_dir("pv-bed-") as TMP:
        mix(a, film, T, TMP + os.sep)


def mix(a, film, T, tmp):
    bed, meta, duck = (bed_from_file if a.mode == "file" else bed_from_generated)(a, film, T, tmp)
    if a.duck_ratio is not None:
        duck = re.sub(r"ratio=[\d.]+", f"ratio={a.duck_ratio:g}", duck)
    if a.duck_release is not None:
        duck = re.sub(r"release=\d+", f"release={a.duck_release}", duck)
    if a.duck_ratio is not None or a.duck_release is not None:
        meta["duck"] += f" (overridden: {duck})"
    voice = os.path.join(film, "assets", "voice", "narration-full.wav")
    ducked = os.path.join(film, "assets", "bgm", "bed-ducked.wav")
    DUR = T["DUR"]

    def duck_into(out, chain):
        ff(out, "-i", safe_io.check_input(bed, film), "-i", safe_io.check_input(voice, film), "-filter_complex",
           f"[0:a][1:a]{chain},apad=whole_dur={DUR}[o]", "-map", "[o]", "-t", str(DUR), "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le")

    def measure(f):
        v, sr, _ = audio_check.load(voice, film)
        return audio_check.mu1(v, audio_check.load(f, root_of(f))[0], sr, T)[:2]

    duck_into(ducked, duck)
    if a.duck_ratio is None and a.duck_release is None:
        rise = measure(ducked)[1]
        first, stepped = rise, False
        ratio = float(re.search(r"ratio=([\d.]+)", duck).group(1))
        release = int(re.search(r"release=(\d+)", duck).group(1))
        for r, rel in DUCK_STEPS:
            if rise <= audio_check.GAP_RISE_MAX_DB:
                break
            if (r is not None and r >= ratio) or rel <= release:
                continue
            chain = re.sub(r"release=\d+", f"release={rel}", re.sub(r"ratio=[\d.]+", f"ratio={(r or ratio):g}", duck))
            duck_into(tmp + "ducked-trial.wav", chain)
            u, g = measure(tmp + "ducked-trial.wav")
            if u < audio_check.UNDER_VOICE_MIN_DB:
                break
            duck, rise, stepped = chain, g, True
        if stepped:
            duck_into(ducked, duck)
            meta["duck"] += f" (gap rise {first} dB over the MU-1 limit: stepped to {duck}, gap rise {rise} dB)"
    meta["end"] = a.end
    if a.end == "stinger":
        meta["stinger"] = end_stinger(ducked, T["cuts"][-2], DUR)
        house = add_house_sounds(ducked, T, voice)
        if house:
            meta["house_sounds"] = house
    elif a.lift:
        lift(ducked, T["lift_from"], T["powered"], DUR, a.lift)
        meta["lift"] = f"+{a.lift} dB over 1.4 s from {T['lift_from']:.2f} s, -5 dB from {T['powered'] - 0.15:.2f} s"
    meta["path"] = "assets/bgm/bed-ducked.wav"
    am = os.path.join(film, "audio_meta.json")
    m = safe_io.read_json(am, film) if safe_io.exists(am, film) else {}
    m["bgm"] = meta
    safe_io.write_json(am, m, film, indent=1)
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    sys.exit(main())
