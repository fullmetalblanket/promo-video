#!/usr/bin/env python3
"""rendered-audio (MU-10): the film's rendered audio is the mix its checked page plays, whatever a script or the engine did.
numpy.

Usage: python3 scripts/pyrun.py numpy scripts/qa/rendered_audio.py --film <film> --mp4 <render> [--bed <film-relative wav>]
Prints {"pass", "value", "target"}; exit 1 when it fails.

film-audio reads the page; the renderer plays what the page's scripts leave in the live DOM, so a script can add, swap,
re-level or move a sound that check never sees. This check listens to the render instead. The expected mix is built
from the film's own files as HyperFrames 0.10.2 mixes them: the narration (assets/voice/narration-full.wav) and the
bed (`--bed`, default assets/bgm/bed-ducked.wav) from 0 s for the film's length at volume 1, a mono file played on
both channels at unity, and each impact sound film-audio admits (decoded with the pinned demuxer and decoders, panned
as the engine pans, started at its data-start in whole milliseconds, cut at its data-duration and scaled by its
data-volume), and each of the job's sound layers film-audio admits (sound_layers.py: decoded the same way, at its
data-volume, the ambience with its linear fades from 0 over fade_in_s and back to 0 over fade_out_s, as the film's
volume tweens make them), summed with no normalising. The render must hold exactly one video and one audio stream, the audio AAC
at 48 kHz in two channels, decoding to the film's length plus at most TAIL_MAX samples. Then:
- one lag for the whole mix, at most MAX_LAG_S (an AAC frame and a little over), by cross-correlation;
- one least-squares gain for the whole mix, within GAIN_TOL_DB of what the engine's true-peak guard can set
  (guard_range: it lowers the whole mix until its AAC true peak is under TP_CEILING_DB, 0.7 dB on an approved film),
  and each track's own gain on each channel within GAIN_TOL_DB of the mix's (a channel quieter than SILENT_DBFS has
  none to fit);
- in FRAME_S frames over the whole stream but EDGE_S at each end (the last frame ends there, overlapping the one
  before it), the band energies of the render R and the expected mix E, both channels (one band under 50 Hz,
  1/3-octave bands from 50 Hz to 16 kHz, one band from there to 24 kHz): d = 10 log10(sum (sqrt R - sqrt E)^2 / sum E).
  A frame fails when d is over REL_DB, or, where E is under QUIET_DBFS, when that distance itself is over FLOOR_DB
  dBFS. A band envelope, not the waveform: an AAC encode leaves a clean render's waveform only about 12 dB from its
  source, its band energies more than 25 dB (references/qa.md has the measurements).
When the film's qa/house-sounds.json names this render as its house-sounds mix (out_sha256), the same is run on the
master it was mixed onto (renders/before-house-sounds.mp4, its sha256 that file's master_sha256), and the render is
compared, by the same rules, with the page's mix at the gain fitted to that master plus the house motion sounds placed
from <film>/house-sounds.json by audio/motion_sounds.py's own code (on voice and bed gains fitted here, never the
report's), so the two stages share one allowance against the page's mix rather than one each. What this cannot see:
a sound added under REL_DB of the mix, and what an admitted impact sound's file holds.
"""
import argparse
import io
import json
import math
import os
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("rendered_audio.py")

import numpy as np

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "audio"))
import house_sounds  # noqa: E402
import motion_sounds  # noqa: E402
import packs  # noqa: E402
import safe_io  # noqa: E402

SR = 48000
FRAME_S = 0.1
EDGE_S = 0.05  # the AAC encode's own priming and padding at the stream's ends
REL_DB = -13.0
FLOOR_DB = -50.0
QUIET_DBFS = -37.0
GAIN_TOL_DB = 1.0
MAX_LAG_S = 0.025
TAIL_MAX = 2048
SILENT_DBFS = -60.0
TP_CEILING_DB = -1.0  # HyperFrames lowers the whole mix until its AAC true peak is under this (enforceAacTruePeak)
GUARD_SLACK_DB = 2.0
BAND_EDGES = np.concatenate(([0.0], 50.0 * 2 ** (np.arange(26) / 3), [SR / 2 + 1]))
VOICE = "assets/voice/narration-full.wav"
BED = "assets/bgm/bed-ducked.wav"
PRE = "renders/before-house-sounds.mp4"
WAV_HEADER_MAX = 65536
PAN = "pan=stereo|FL=FL+FC|FR=FR+FC"  # the engine's own channel filter: a mono source on both channels at unity
TARGET = (f"the render's audio is the page's mix (voice, bed and each admitted impact sound at its time and volume): one "
          f"lag of at most {MAX_LAG_S:g} s, the whole mix within {GAIN_TOL_DB:g} dB of what the engine's true-peak guard can "
          f"set, each track within {GAIN_TOL_DB:g} dB of the mix, and no {FRAME_S:g} s "
          f"frame's band envelope over {REL_DB:g} dB from the mix's (under {FLOOR_DB:g} dBFS where the mix is under "
          f"{QUIET_DBFS:g} dBFS)")


class Refused(ValueError):
    pass


def _root(path, film):
    """The folder safe_io checks `path` under: the film when the file is in it, else its own folder (a private copy)."""
    p, f = os.path.abspath(path), os.path.abspath(film)
    return f if p.startswith(f + os.sep) else os.path.dirname(p)


def streams(path, root):
    """The render's streams, refused unless exactly one video and one audio stream, the audio AAC, 48 kHz, 2 channels."""
    p = safe_io.check_input(path, root)
    status, out = house_sounds._capped(["ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "file",
                                        "-codec_whitelist", house_sounds.RENDER_CODECS, "-show_entries",
                                        "stream=codec_type,codec_name,sample_rate,channels", "-of", "json", p], 65536)
    try:
        rows = json.loads(out)["streams"] if status == 0 else None
    except (ValueError, KeyError, TypeError):
        rows = None
    if not isinstance(rows, list):
        raise Refused(f"{os.path.basename(path)} cannot be read as an MP4")
    kinds = sorted(str(s.get("codec_type")) for s in rows)
    if kinds != ["audio", "video"]:
        raise Refused(f"{os.path.basename(path)} must hold exactly one video and one audio stream (it has {', '.join(kinds) or 'none'})")
    a = next(s for s in rows if s.get("codec_type") == "audio")
    got = {"codec": a.get("codec_name"), "sample_rate": a.get("sample_rate"), "channels": a.get("channels")}
    if (got["codec"], str(got["sample_rate"]), got["channels"]) != ("aac", str(SR), 2):
        raise Refused(f"{os.path.basename(path)}'s audio must be AAC at {SR} Hz in 2 channels (it is {got})")
    return got


def decode(path, root, dur):
    """The render's whole audio stream as float32 (n, 2), refused unless n is from the film's length to TAIL_MAX over."""
    p = safe_io.check_input(path, root)
    lo = int(round(dur * SR))
    limit = (lo + TAIL_MAX + 1) * 8
    status, pcm = house_sounds._capped(["ffmpeg", "-nostdin", "-v", "error", "-f", "mov", "-protocol_whitelist", "file",
                                        "-codec_whitelist", "aac", "-i", p, "-map", "0:a:0", "-vn", "-sn", "-dn",
                                        "-f", "f32le", "pipe:1"], limit)
    if status != 0 or len(pcm) % 8:
        raise Refused(f"{os.path.basename(path)}'s audio could not be decoded")
    if len(pcm) >= limit:
        raise Refused(f"{os.path.basename(path)}'s audio runs over {TAIL_MAX} samples past the film's {dur:g} s")
    x = np.frombuffer(pcm, dtype="<f4").reshape(-1, 2)
    if len(x) < lo:
        raise Refused(f"{os.path.basename(path)}'s audio is {len(x) / SR:.3f} s, shorter than the film's {dur:g} s")
    return x


def wav_track(film, rel, n):
    """A film WAV as the engine plays it for the film's n samples: 48 kHz 16-bit, mono on both channels at unity. A
    file over a second longer than the film (in 16-bit stereo) is refused unread."""
    data = safe_io.read_bytes(os.path.join(film, rel), film, (n + SR) * 4 + WAV_HEADER_MAX)
    try:
        with wave.open(io.BytesIO(data)) as w:
            sr, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
            raw = w.readframes(min(w.getnframes(), n))
    except (wave.Error, EOFError) as e:
        raise Refused(f"{rel} is not a readable WAV ({e})") from None
    if (sr, width) != (SR, 2) or ch not in (1, 2):
        raise Refused(f"{rel} must be {SR} Hz 16-bit mono or stereo (it is {sr} Hz, {8 * width}-bit, {ch} channels)")
    x = (np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768).reshape(-1, ch)
    return np.repeat(x, 2, axis=1) if ch == 1 else x


def sfx_track(film, a):
    """(first sample, float32 (m, 2)) of an admitted impact sound as the engine plays it."""
    rel = a["src"]
    demux = house_sounds.SFX_DEMUXERS.get(os.path.splitext(rel)[1].lower())
    if not demux:
        raise Refused(f"the impact sound {rel} is not a {', '.join(house_sounds.SFX_DEMUXERS)} file")
    path = safe_io.check_input(os.path.join(film, rel), film, house_sounds.SFX_MAX_BYTES)
    length = float(a["data-duration"])
    m = int(round(length * SR))
    status, pcm = house_sounds._capped(["ffmpeg", "-nostdin", "-v", "error", "-f", demux, "-protocol_whitelist", "file",
                                        "-codec_whitelist", house_sounds.CLIP_CODECS, "-i", path, "-map", "0:a:0", "-vn", "-sn",
                                        "-dn", "-af", f"{PAN},aresample={SR}", "-ac", "2", "-f", "f32le", "pipe:1"],
                                       (int((house_sounds.IMPACT_MAX_S + house_sounds.SFX_PADDING_S) * SR) + 1) * 8)
    if status != 0 or not pcm or len(pcm) % 8:
        raise Refused(f"the impact sound {rel} could not be decoded")
    x = np.frombuffer(pcm, dtype="<f4").reshape(-1, 2)[:m] * np.float32(float(a["data-volume"]))
    return int(round(float(a["data-start"]) * 1000)) * (SR // 1000), x


def page_sounds(film, dur, impacts, taps, layers=()):
    """(the impact sounds, the job's sound layers) film-audio admits on the film's page (their attributes)."""
    data = safe_io.read_bytes(os.path.join(film, "index.html"), film, house_sounds.PAGE_MAX_BYTES + 1)
    text, why = house_sounds.page_text(data)
    if why:
        raise Refused(f"index.html: {why}")
    return house_sounds.film_audio_layers(text, dur, impacts, taps, layers)[:2]


def layer_track(film, a, layer):
    """(first sample, float32 (m, 2)) of an admitted sound layer as the engine plays it: its file decoded with the
    pinned demuxer and audio decoders from a private copy of bytes that hash to the job's file, cut at data-duration, at
    data-volume, the ambience with its linear fades."""
    import sound_layers
    try:
        x, _ = sound_layers.decode(os.path.join(film, a["src"]), film, layer, layer["sha256"])
    except (ValueError, OSError) as e:
        raise Refused(f"the sound layer {a['src']}: {e}") from None
    m = int(round(float(a["data-duration"]) * SR))
    x = x[:m] * np.float32(float(a["data-volume"]))
    if layer["kind"] == "ambience":
        t = np.arange(len(x)) / SR
        fi, fo, length = float(layer["fade_in_s"]), float(layer["fade_out_s"]), m / SR
        g = np.ones(len(x))
        if fi > 0:
            g = np.minimum(g, t / fi)
        if fo > 0:
            g = np.minimum(g, (length - t) / fo)
        x = x * np.clip(g, 0, 1).astype(np.float32)[:, None]
    return int(round(float(a["data-start"]) * 1000)) * (SR // 1000), x


def page_bed(film):
    """An older film's bed: its page's el-bgm src when that is a WAV directly in assets/bgm/, else None."""
    try:
        text, _ = house_sounds.page_text(safe_io.read_bytes(os.path.join(film, "index.html"), film, house_sounds.PAGE_MAX_BYTES + 1))
    except SystemExit:
        return None
    for kind, a in house_sounds.page_audio(text or "")[0]:
        src = a.get("src") or ""
        if kind == "audio" and a.get("id") == "el-bgm" and src.startswith("assets/bgm/") and src.endswith(".wav") \
                and "/" not in src[len("assets/bgm/"):] and ".." not in src:
            return src
    return None


# ---------------------------------------------------------------- comparing

def _placed(tracks, n, lag):
    """[(name, first sample, float32 (m, 2))] shifted by `lag` and cut to [0, n)."""
    out = []
    for name, s, x in tracks:
        s += lag
        a, b = max(s, 0), min(s + len(x), n)
        out.append((name, a, x[a - s:b - s] if b > a else x[:0]))
    return out


def _sum(tracks, n):
    e = np.zeros((n, 2), dtype=np.float32)
    for _, s, x in tracks:
        e[s:s + len(x)] += x
    return e


def _dot(a, b, step=1 << 20):
    return float(sum(np.dot(a[i:i + step].astype(np.float64), b[i:i + step].astype(np.float64)) for i in range(0, len(a), step)))


def _lag(r, e):
    """The shift k (samples, |k| <= MAX_LAG_S) at which the render best matches the mix: r[t] ~ e[t - k]."""
    L = int(MAX_LAG_S * SR)
    a, b = r.sum(axis=1), e.sum(axis=1)
    n, C = len(a), 1 << 17
    acc = np.zeros(2 * L + 1)
    for s in range(0, n, C):
        x = a[s:s + C]
        lo, hi = s - L, s + len(x) + L
        y = np.pad(b[max(lo, 0):min(hi, n)], (max(0, -lo), max(0, hi - n)))
        m = 1 << (len(x) + len(y)).bit_length()
        cc = np.fft.irfft(np.fft.rfft(y, m) * np.conj(np.fft.rfft(x, m)), m)
        acc += cc[2 * L::-1]
    return int(np.argmax(acc)) - L


def _gains(r, tracks, mix_db):
    """({track: [left dB, right dB]}, problems): each track's least-squares gain on each channel over the mix's own gain
    `mix_db`, each within GAIN_TOL_DB of it (None on a channel quieter than SILENT_DBFS: no gain to fit)."""
    k = len(tracks)
    out, probs = {name: [None, None] for name, _, _ in tracks}, []
    for c in range(2):
        G, b = np.zeros((k, k)), np.zeros(k)
        for i, (_, si, xi) in enumerate(tracks):
            b[i] = _dot(xi[:, c], r[si:si + len(xi), c])
            for j in range(i, k):
                sj, xj = tracks[j][1], tracks[j][2]
                a0, a1 = max(si, sj), min(si + len(xi), sj + len(xj))
                G[i, j] = G[j, i] = _dot(xi[a0 - si:a1 - si, c], xj[a0 - sj:a1 - sj, c]) if a1 > a0 else 0.0
        g = np.linalg.lstsq(G, b, rcond=None)[0]
        side = "left" if c == 0 else "right"
        for i, (name, _, x) in enumerate(tracks):
            if not len(x) or 10 * math.log10(max(G[i, i] / len(x), 1e-30)) < SILENT_DBFS:
                continue
            if g[i] <= 0:
                probs.append(f"{name} is not in the render on the {side} channel")
                continue
            out[name][c] = round(20 * math.log10(g[i]) - mix_db, 2)
            if abs(out[name][c]) > GAIN_TOL_DB:
                probs.append(f"{name} plays {out[name][c]:+.2f} dB from the mix on the {side} channel (at most {GAIN_TOL_DB:g} dB)")
    return out, probs


def _bands(n):
    f = np.fft.rfftfreq(n, 1 / SR)
    return ((f[:, None] >= BAND_EDGES[None, :-1]) & (f[:, None] < BAND_EDGES[None, 1:])).astype(np.float64)


def frames(r, e):
    """([(t, frame dB, limit dB)] for every frame, worst first by its margin over the limit), and the loudest relative
    distance of a frame the mix is not quiet in (None when there is none)."""
    F, edge = int(FRAME_S * SR), int(EDGE_S * SR)
    end = len(r) - edge
    if end - edge < F:
        return [], None
    starts = np.arange(edge, end - F + 1, F)
    if starts[-1] + F < end:
        starts = np.append(starts, end - F)
    w = np.hanning(F)
    scale = 2.0 / (F * float(np.sum(w * w)))
    M = _bands(F)
    rows, rel_max = [], None
    for f0 in range(0, len(starts), 256):
        idx = starts[f0:f0 + 256, None] + np.arange(F)[None, :]
        R = (np.abs(np.fft.rfft(r[idx] * w[None, :, None], axis=1)) ** 2 * scale).transpose(0, 2, 1) @ M
        E = (np.abs(np.fft.rfft(e[idx] * w[None, :, None], axis=1)) ** 2 * scale).transpose(0, 2, 1) @ M
        num = ((np.sqrt(R) - np.sqrt(E)) ** 2).sum(axis=(1, 2)) / 2
        den = E.sum(axis=(1, 2)) / 2
        for i in range(len(idx)):
            t = round(int(starts[f0 + i]) / SR, 2)
            e_db = 10 * math.log10(max(den[i], 1e-30))
            if e_db < QUIET_DBFS:
                rows.append((t, round(10 * math.log10(max(num[i], 1e-30)), 1), FLOOR_DB))
            else:
                d = 10 * math.log10(max(num[i] / den[i], 1e-30))
                rel_max = d if rel_max is None else max(rel_max, d)
                rows.append((t, round(d, 1), REL_DB))
    rows.sort(key=lambda x: x[2] - x[1])
    return rows, None if rel_max is None else round(rel_max, 1)


def guard_range(e):
    """(lowest, highest) dB the engine's true-peak guard can set the whole mix to: 0 for a mix whose peak sits clear of
    its -1 dBTP ceiling, down to the ceiling less the peak and GUARD_SLACK_DB (its 0.5 dB headroom and the AAC encode's
    overshoot) for a hot one."""
    peak = 20 * math.log10(max(float(np.abs(e).max()) if len(e) else 0.0, 1e-9))
    return -max(0.0, peak - TP_CEILING_DB + GUARD_SLACK_DB), 0.0


def compare(r, tracks, mix_range=None):
    """(value, problems, the expected mix at its fitted gain, or None when the render lacks it): the render's samples
    `r` against the expected tracks: lag, the mix's gain (within GAIN_TOL_DB of `mix_range`, dB; guard_range() when
    None), each track's gain over it, and the frames against the mix at it."""
    n = len(r)
    lag = _lag(r, _sum(_placed(tracks, n, 0), n))
    placed = _placed(tracks, n, lag)
    e = _sum(placed, n)
    lo, hi = mix_range or guard_range(e)
    g = sum(_dot(r[:, c], e[:, c]) for c in range(2)) / max(sum(_dot(e[:, c], e[:, c]) for c in range(2)), 1e-30)
    probs = []
    if g <= 0:
        return {"lag_s": round(lag / SR, 4)}, ["the mix is not in the render"], None
    mix_db = 20 * math.log10(g)
    if not lo - GAIN_TOL_DB <= mix_db <= hi + GAIN_TOL_DB:
        probs.append(f"the whole mix plays at {mix_db:+.2f} dB, outside {lo:+.2f} to {hi:+.2f} dB within {GAIN_TOL_DB:g} dB")
    gains, more = _gains(r, placed, mix_db)
    e *= np.float32(g)
    rows, rel_max = frames(r, e)
    bad = [x for x in rows if x[1] > x[2]]
    if bad:
        more.append(f"{len(bad)} of {len(rows)} {FRAME_S:g} s frames differ from the mix (worst at {bad[0][0]:g} s: {bad[0][1]:g} dB "
                    f"against {bad[0][2]:g} dB)")
    return {"lag_s": round(lag / SR, 4), "mix_gain_db": round(mix_db, 2), "mix_range_db": [round(lo, 2), round(hi, 2)],
            "gains_db": gains, "worst_frame_db": rel_max,
            "worst": [{"t": t, "frame_db": d, "limit_db": lim} for t, d, lim in rows[:5]]}, probs + more, e


def stage_a(film, mp4, dur, sounds, bed_rel, placed=(), layers=()):
    """(value, problems, decoded render, voice, bed, the page's mix at its fitted gain or None) for the page's mix."""
    root = _root(mp4, film)
    info = streams(mp4, root)
    r = decode(mp4, root, dur)
    n, k = len(r), int(round(dur * SR))
    v, b = (wav_track(film, rel, k) for rel in (VOICE, bed_rel))
    tracks = [("the narration", 0, v), (f"the bed ({bed_rel})", 0, b)]
    for a in sounds:
        s, x = sfx_track(film, a)
        tracks.append((f"the impact sound {a['src']} at {float(a['data-start']):g} s", s, x))
    by = {x["id"]: x for x in layers}
    for a in placed:
        s, x = layer_track(film, a, by[a["id"]])
        tracks.append((f"the {by[a['id']]['kind']} layer {a['src']} at {float(a['data-start']):g} s", s, x))
    value, probs, e = compare(r, tracks)
    pad = lambda x: np.pad(x[:n], ((0, max(0, n - len(x))), (0, 0)))  # noqa: E731
    return dict(value, streams=info), probs, r, pad(v), pad(b), e


def stage_b(film, mp4, dur, pre, v, b, page):
    """(value, problems) for a house-sounds mix: the render against `page`, the page's mix as stage_a fitted it to the
    master `pre`, plus the motion sounds placed again on that master."""
    gains = motion_sounds.fit_gains(pre, v, b)
    if not all(motion_sounds.GAIN_RANGE[0] <= g <= motion_sounds.GAIN_RANGE[1] for g in gains):
        raise Refused(f"the narration or the bed is not in {PRE} (fitted gains {gains})")
    try:
        key, _, events = motion_sounds.load_events(safe_io.read_json(os.path.join(film, "house-sounds.json"), film, 4 * safe_io.MB),
                                                   len(pre) / SR)
    except ValueError as e:
        raise Refused(f"house-sounds.json: {e}") from None
    sfx, _ = motion_sounds.place(motion_sounds.Mix(pre, v * np.float32(gains[0]), b * np.float32(gains[1])), events, key)
    root = _root(mp4, film)
    info = streams(mp4, root)
    r = decode(mp4, root, dur)
    value, probs, _ = compare(r, [("the page's mix", 0, page), ("the house sounds", 0, sfx.astype(np.float32))])
    return dict(value, streams=info, voice_bed_gains=[round(g, 4) for g in gains]), probs


def check(film, mp4, dur, impacts, taps, bed_rel=BED, extra=None, layers=()):
    """{"pass", "value", "target"} for the render `mp4` of `film`. `extra` may name {"pre": <path>}, a copy of the
    house-sounds master to use in place of the film's renders/before-house-sounds.mp4 (deliver.py's private copy).
    `layers` are the job's sound layers (sound_layers.film_layers)."""
    film = os.path.abspath(film)
    value, probs = {"stage": "page"}, []
    if not (house_sounds.number(dur) and 0 < dur <= motion_sounds.MAX_FILM_S):
        return {"pass": False, "value": dict(value, problems=[f"the film's length {dur!r} is not a number from 0 to "
                                                              f"{motion_sounds.MAX_FILM_S:g} s"]), "target": TARGET}
    try:
        sounds, placed = page_sounds(film, dur, impacts, taps, layers)
        rep_path = os.path.join(film, "qa", "house-sounds.json")
        report = safe_io.read_json(rep_path, film, 4 * safe_io.MB) if safe_io.exists(rep_path, film) else None
        if isinstance(report, dict) and report.get("out_sha256") == safe_io.sha256(mp4, _root(mp4, film)):
            pre = (extra or {}).get("pre") or os.path.join(film, PRE)
            if safe_io.sha256(pre, _root(pre, film)) != report.get("master_sha256"):
                raise Refused(f"{PRE} is not the master qa/house-sounds.json says the house sounds were mixed onto")
            a, probs, r_pre, v, b, page = stage_a(film, pre, dur, sounds, bed_rel, placed, layers)
            value = dict(a, stage="page and house sounds")
            if page is not None:
                bv, bp = stage_b(film, mp4, dur, r_pre, v, b, page)
                value["house_sounds"] = bv
                probs += [f"house sounds: {p}" for p in bp]
        else:
            a, probs, _, _, _, _ = stage_a(film, mp4, dur, sounds, bed_rel, placed, layers)
            value.update(a)
    except (Refused, SystemExit, OSError, ValueError) as e:
        probs.append(str(e)[:400])
    return {"pass": not probs, "value": dict(value, problems=probs[:10]), "target": TARGET}


def inputs(film):
    """(the film's length, qa-plan impacts times, timing.json tap times), read through safe_io."""
    T = safe_io.read_json(os.path.join(film, "timing.json"), film)
    T = T if isinstance(T, dict) else {}
    plan = safe_io.read_json(os.path.join(film, "qa-plan.json"), film) if safe_io.exists(os.path.join(film, "qa-plan.json"), film) else {}
    rows = lambda v: [x.get("t") for x in (v if isinstance(v, list) else []) if isinstance(x, dict)]  # noqa: E731
    return T.get("DUR"), rows(plan.get("impacts") if isinstance(plan, dict) else None), rows(T.get("taps"))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--mp4", required=True)
    ap.add_argument("--bed", default=BED)
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    film = os.path.abspath(a.film)
    dur, impacts, taps = inputs(film)
    res = check(film, os.path.abspath(a.mp4), dur, impacts, taps, a.bed)
    print(json.dumps(res, indent=1))
    sys.exit(0 if res["pass"] else 1)


if __name__ == "__main__":
    main()
