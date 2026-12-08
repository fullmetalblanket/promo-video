"""The operator's sound layers (MU-6, MU-15, MU-16): sound effects and one ambience bed that the job names, each its
own element on the film's page, played as the operator gave it. Standard library; the functions that decode sound
import numpy when called.

The job's `sound` block is the only place a layer is named:
  "sound": {"effects": [{"id": "crowd-cheer", "file": "/abs/cheer.wav", "under_voice_db": 8}],
            "ambience": {"file": "/abs/crowd.wav", "under_voice_db": 13, "fade_in_s": 1.5, "fade_out_s": 2,
                         "licence": "<where it came from and its licence>"}}
Each file is a .wav, .mp3 or .m4a outside output_dir, reached through no link; in headless mode only from a folder
passing packs.trusted_input (without staged files a host has no layers). An entry may pin its file's `sha256`
(64 lowercase hex); in headless mode it must, since the job file is the one record the step agent cannot write. Every
check then compares the file, and the film's copy, with that pin. Without a pin each check compares the copy with the
job's file as it is at that check: an interactive run has no record the step agent cannot write. promo.py hashes each
file when it loads the job and lists the hashes in result.json `sounds` (a log, not a pin); the music step's plain
part (scripts/audio/operator_sounds.py) decodes each file's checked bytes, then copies them byte for byte into the
film's assets/sfx/ as op-<id>.<ext> (the ambience is op-ambience) and writes <film>/operator-sounds.json, the elements to
put on the page (a view: no check reads it).

plan.json gives an effect only its place: "effects": [{"id": "crowd-cheer", "event": {"shot": 3, "after": 1.2}}],
the effect's hit at its shot's cut plus `after`, so it rides with its shot as a tap does; every declared effect needs
its row. The ambience needs no plan row. film-audio admits exactly these elements, each checked against the job's
file (its pin, else its bytes at the time of the check) before any decoder reads it: an op- element the job does not
declare, a declared one missing or not placed, other bytes, other attributes than the template's, an effect whose
data-duration is not its file's length or an ambience that does not start at 0 and run the length of its file (each
cut at the end card's silence, within LENGTH_TOL_S), a hit (the element's start plus the file's hit onset, the first sample within
house_sounds.ONSET_BELOW_PEAK_DB of its peak) more than ONSET_TOL_S from its event (MU-15) or closer than TAP_CLEAR_S to a
declared tap (MU-10: a tap has only its own sound), a level off the job's (LEVEL_TOL_DB), or a layer playing past
the point where the bed goes silent for the brand's end card sound, fails. The ambience's fades are tweens of its
volume on the film's timeline, from 0 over fade_in_s and back to 0 over fade_out_s, eased linearly and nothing else:
the page cannot show them, so rendered-audio builds the expected mix with them and hears the render.

Levels. With no under_voice_db an effect plays at data-volume 1, as the operator mixed it; with one, at the volume
that puts its peak that many dB under the narration's peak. The ambience plays at the volume that puts its RMS
under_voice_db under the narration's RMS while a word is spoken. A file too quiet for its level is refused, never
turned up past 1.
"""
import json
import math
import os
import re
import stat

import house_sounds
import packs
import safe_io

PREFIX = "op-"
AMBIENCE = "ambience"
SFX_DIR = "assets/sfx/"
VIEW = "operator-sounds.json"
EXT = tuple(house_sounds.SFX_DEMUXERS)
ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\Z")
ID_MAX = 40
MAX_EFFECTS = 8
EFFECT_MAX_BYTES = 16 * safe_io.MB
AMBIENCE_MAX_BYTES = 256 * safe_io.MB
EFFECT_MAX_S = 10.0
AMBIENCE_MAX_S = 200.0  # over the longest film (promo.MAX_FILM_S plus its tail)
UNDER_VOICE_MAX_DB = 40.0
FADE_MAX_S = 10.0
LICENCE_MAX = 200
ONSET_TOL_S = 0.05
TAP_CLEAR_S = 0.1
LEVEL_TOL_DB = 1.0
LENGTH_TOL_S = 1 / 30  # one frame of the 30 fps film
SPEECH_DBFS = -34.0  # a 0.1 s narration frame above this is speech, as audio_check.py's MU-1 reads it
AUDIO_CODECS = "aac,mp3,mp3float,alac,pcm_s16le,pcm_s24le"
SHA = re.compile(r"^[0-9a-f]{64}\Z")
EFFECT_KEYS = {"file", "id", "sha256", "under_voice_db"}
AMBIENCE_KEYS = {"fade_out_s", "fade_in_s", "file", "licence", "under_voice_db"}


class SoundError(ValueError):
    pass


class OtherBytes(ValueError):
    """A layer file whose bytes are not the job's (MU-16), found before any decoder reads it."""


def _num(v, lo, hi):
    return house_sounds.number(v) and lo <= v <= hi


def block(job):
    s = job.get("sound") if isinstance(job, dict) else None
    return s if isinstance(s, dict) else {}


def entries(job):
    """[{id (the element id), kind, file, rel, licence, fade_out_s, fade_in_s, under_voice_db}] for the job's sound
    block, validated by errors(); the effects in job order, then the ambience."""
    out = []
    s = block(job)
    for e in s.get("effects") or []:
        f = os.path.expanduser(e["file"])
        out.append({"id": PREFIX + e["id"], "kind": "effect", "name": e["id"], "file": f, "pin": e.get("sha256"),
                    "rel": SFX_DIR + PREFIX + e["id"] + os.path.splitext(f)[1].lower(), "under_voice_db": e.get("under_voice_db")})
    a = s.get("ambience")
    if a:
        f = os.path.expanduser(a["file"])
        out.append({"id": PREFIX + AMBIENCE, "kind": "ambience", "name": AMBIENCE, "file": f, "pin": a.get("sha256"),
                    "rel": SFX_DIR + PREFIX + AMBIENCE + os.path.splitext(f)[1].lower(), "licence": a["licence"],
                    "fade_out_s": a["fade_out_s"], "fade_in_s": a["fade_in_s"], "under_voice_db": a["under_voice_db"]})
    return out


def source_problem(job, path, cap):
    """Why the job's sound file `path` cannot be used, or None: an absolute .wav, .mp3 or .m4a path outside
    output_dir, reached through no link, a regular file with one link of at most `cap` bytes; in headless mode its
    folder must pass packs.trusted_input."""
    if not (isinstance(path, str) and os.path.isabs(path) and "\x00" not in path):
        return "has to be an absolute path"
    if os.path.splitext(path)[1].lower() not in EXT:
        return f"must be a {', '.join(EXT)} file"
    out = job.get("output_dir")
    if isinstance(out, str):
        real, real_out = os.path.realpath(path), os.path.realpath(os.path.expanduser(out))
        if os.path.commonpath([real, real_out]) == real_out:
            return "must be outside output_dir: step agents write there"
    if os.path.realpath(path) != os.path.abspath(path):
        return "is reached through a symlink"
    try:
        st = os.lstat(path)
    except OSError:
        return "not found"
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        return "must be a regular file with one link"
    if st.st_size > cap:
        return f"is over {cap // safe_io.MB} MB"
    if packs.headless() and not packs.trusted_input(os.path.dirname(path)):
        return ("sits in a folder the running user can write: headless runs read sound files only from a "
                "read-only folder the host staged")
    return None


def _pin_problem(entry):
    """Why an entry's sha256 pin does not fit, or None; in headless mode the pin is required."""
    v = entry.get("sha256")
    if v is None:
        return "needs its file's sha256: headless, the host pins every file it stages" if packs.headless() else None
    return None if isinstance(v, str) and SHA.match(v) else "sha256 is the file's sha256, 64 lowercase hex digits"


def errors(job):
    """Why the job's sound block does not fit, [] when it fits or there is none."""
    s = job.get("sound")
    if s is None:
        return []
    if not (isinstance(s, dict) and s and set(s) <= {"effects", "ambience"}):
        return ["sound takes effects and ambience only"]
    errs, seen = [], set()
    fx = s.get("effects", [])
    if not (isinstance(fx, list) and len(fx) <= MAX_EFFECTS and all(isinstance(e, dict) for e in fx)):
        errs.append(f"sound.effects is a list of at most {MAX_EFFECTS} {{file, id, under_voice_db}}")
        fx = []
    for e in fx:
        eid = e.get("id")
        if not set(e) <= EFFECT_KEYS or not {"id", "file"} <= set(e):
            errs.append("each sound.effects entry is {file, id, under_voice_db (optional)}")
            continue
        if not (isinstance(eid, str) and ID.match(eid) and len(eid) <= ID_MAX and eid != AMBIENCE):
            errs.append(f"sound.effects id must be kebab-case, at most {ID_MAX} characters and not {AMBIENCE!r}")
        elif eid in seen:
            errs.append(f"sound.effects names {eid!r} twice")
        else:
            seen.add(eid)
        if e.get("under_voice_db") is not None and not _num(e["under_voice_db"], 0, UNDER_VOICE_MAX_DB):
            errs.append(f"sound.effects under_voice_db is the dB its peak sits under the narration's peak (0 to {UNDER_VOICE_MAX_DB:g})")
        why = source_problem(job, os.path.expanduser(e["file"]) if isinstance(e.get("file"), str) else None, EFFECT_MAX_BYTES)
        if why:
            errs.append(f"sound.effects {str(eid)[:40]!r} file {why}")
        why = _pin_problem(e)
        if why:
            errs.append(f"sound.effects {str(eid)[:40]!r} {why}")
    a = s.get("ambience")
    if a is not None:
        if not (isinstance(a, dict) and AMBIENCE_KEYS <= set(a) <= AMBIENCE_KEYS | {"sha256"}):
            errs.append("sound.ambience is {file, licence, fade_out_s, fade_in_s, under_voice_db, sha256 (optional)}")
        else:
            if not _num(a["under_voice_db"], 0, UNDER_VOICE_MAX_DB):
                errs.append(f"sound.ambience under_voice_db is the dB its RMS sits under the spoken narration's (0 to {UNDER_VOICE_MAX_DB:g})")
            for k in ("fade_out_s", "fade_in_s"):
                if not _num(a[k], 0, FADE_MAX_S):
                    errs.append(f"sound.ambience {k} is seconds (0 to {FADE_MAX_S:g})")
            if not (packs._text(a["licence"], LICENCE_MAX) and len(packs.stated_reason(a["licence"]).split()) >= 3):
                errs.append(f"sound.ambience licence records the file's source and its licence for commercial use, in at least "
                            f"three words (one line, at most {LICENCE_MAX} characters)")
            why = source_problem(job, os.path.expanduser(a["file"]) if isinstance(a.get("file"), str) else None, AMBIENCE_MAX_BYTES)
            if why:
                errs.append(f"sound.ambience file {why}")
            why = _pin_problem(a)
            if why:
                errs.append(f"sound.ambience {why}")
    return errs


def max_s(e):
    return EFFECT_MAX_S if e["kind"] == "effect" else AMBIENCE_MAX_S


def _cap(e):
    return EFFECT_MAX_BYTES if e["kind"] == "effect" else AMBIENCE_MAX_BYTES


def source_sha(job, e):
    """The sha256 of the job's file for entry `e`, read now, through no link; SoundError when it cannot be used or
    its bytes are not the entry's pin."""
    why = source_problem(job, e["file"], _cap(e))
    if why:
        raise SoundError(f"the job's {e['kind']} {e['name']!r} file {why}")
    try:
        got = safe_io.sha256(e["file"], os.path.dirname(e["file"]))
    except (safe_io.UnsafePath, OSError) as x:
        raise SoundError(f"the job's {e['kind']} {e['name']!r} file cannot be read: {x}"[:300]) from None
    if packs.headless() and not e.get("pin"):
        raise SoundError(f"the job's {e['kind']} {e['name']!r} file has no sha256 pin: headless, the host pins "
                         "each file it stages")
    if e.get("pin") and got != e["pin"]:
        raise SoundError(f"the job's {e['kind']} {e['name']!r} file is not the file the job pins (sha256 {got[:12]}..., "
                         f"the pin {e['pin'][:12]}...)")
    return got


def record(job):
    """[{id, kind, file, sha256, copy}] for result.json: each sound file the job names, hashed now."""
    return [{"id": e["name"], "kind": e["kind"], "file": e["file"], "sha256": source_sha(job, e), "copy": e["rel"]}
            for e in entries(job)]


def plan_effects(plan, job):
    """{element id: the film second of its hit} from plan.json "effects": each row {id, event: {shot, after}} only,
    the id an effect the job declares, each at most once. ValueError for anything else."""
    known = {e["name"]: e["id"] for e in entries(job) if e["kind"] == "effect"}
    rows = plan.get("effects") if isinstance(plan, dict) else None
    if rows is None:
        rows = []
    if not (isinstance(rows, list) and len(rows) <= MAX_EFFECTS
            and all(isinstance(x, dict) and set(x) == {"id", "event"} and isinstance(x["id"], str) for x in rows)):
        raise ValueError(f'"effects" is a list of at most {MAX_EFFECTS} {{id, event: {{shot, after}}}}: the job\'s sound '
                         "block names each file and its level")
    if not rows and not known:
        return {}
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(house_sounds.number(c) for c in cuts)):
        raise ValueError("plan.json needs cuts with a logo cut before its end")
    out = {}
    for x in rows:
        if x["id"] not in known:
            raise ValueError(f"plan.json effects names {str(x['id'])[:40]!r}, which the job's sound.effects does not declare "
                             f"({', '.join(sorted(known)) or 'it declares none'})")
        if known[x["id"]] in out:
            raise ValueError(f"plan.json effects places {x['id']!r} twice")
        ev = x["event"]
        if not (isinstance(ev, dict) and set(ev) <= {"shot", "after"}):
            raise ValueError('an effect\'s "event" is {shot, after}')
        out[known[x["id"]]] = house_sounds._shot_start(ev, cuts, f"the effect {x['id']!r}")
    missing = sorted(n for n, eid in known.items() if eid not in out)
    if missing:
        raise ValueError(f"plan.json effects does not place {', '.join(repr(n) for n in missing)}, which the job's "
                         "sound.effects declares: each declared effect needs its {id, event} row")
    return out


def film_layers(job, film):
    """([layer], [problem]) for a film: each layer the page must play, {id, kind, rel, sha256 of the job's file now,
    t (an effect's hit, from the film's plan.json), fade_out_s, fade_in_s, under_voice_db}; only the effects
    plan.json places. A file that cannot be used, or a plan.json that does not fit, is a problem."""
    es = entries(job) if isinstance(job, dict) else []
    if not es:
        return [], []
    probs = []
    try:
        pj = os.path.join(film, "plan.json")
        plan = safe_io.read_json(pj, film) if safe_io.exists(pj, film) else {}
        hits = plan_effects(plan, job)
    except (ValueError, TypeError, OSError, safe_io.UnsafePath) as x:
        return [], [f"sound layers: plan.json: {x}"[:300]]
    out = []
    for e in es:
        try:
            out.append(dict(e, sha256=source_sha(job, e), t=hits.get(e["id"])))
        except SoundError as x:
            probs.append(f"sound layers: {x}")
    return out, probs


# ---------------------------------------------------------------- reading the files (numpy)

def decode(path, root, e, expect):
    """(float32 (n, 2) at house_sounds.SR, the bytes' sha256) for the layer `e`'s file at `path`: a regular file
    under root with no link on its path, read once with the layer's byte cap, whose bytes hash to `expect` (OtherBytes
    before any decoder runs) and start as its format does, holding exactly one audio stream; decoded from a private
    copy of exactly those bytes with the demuxer, protocol and audio decoders pinned, a mono file on both channels.
    ValueError when it plays over the layer's length cap or decodes to a sample that is not a finite number."""
    import hashlib
    import numpy as np
    ext = os.path.splitext(path)[1].lower()
    demux = house_sounds.SFX_DEMUXERS.get(ext)
    if not demux:
        raise ValueError(f"must be a {', '.join(EXT)} file")
    data = safe_io.read_bytes(path, root, _cap(e))
    got = hashlib.sha256(data).hexdigest()
    if got != expect:
        raise OtherBytes(f"its bytes are not the job's file (sha256 {got[:12]}..., the job's {str(expect)[:12]}...)")
    if not house_sounds.SFX_MAGIC[ext](data[:12]):
        raise ValueError(f"its bytes are not a {ext} file")
    pinned = ["-f", demux, "-protocol_whitelist", "file", "-codec_whitelist", AUDIO_CODECS]
    limit = (int((max_s(e) + house_sounds.SFX_PADDING_S) * house_sounds.SR) + 1) * 8
    with safe_io.private_dir() as d:
        p = safe_io.write_bytes(os.path.join(d, "layer" + ext), data, d)
        status, streams = house_sounds._capped(["ffprobe", "-v", "error", *pinned, "-select_streams", "a", "-show_entries",
                                                "stream=index", "-of", "csv=p=0", p], 4096)
        if status != 0:
            raise ValueError("it cannot be read with the pinned demuxer and audio decoders")
        if len(streams.split()) != 1:
            raise ValueError("it must hold exactly one audio stream")
        status, pcm = house_sounds._capped(["ffmpeg", "-nostdin", "-v", "error", *pinned, "-i", p, "-map", "0:a:0", "-vn", "-sn",
                                            "-dn", "-af", f"pan=stereo|FL=FL+FC|FR=FR+FC,aresample={house_sounds.SR}", "-ac", "2",
                                            "-f", "f32le", "pipe:1"], limit)
    if status != 0 or not pcm or len(pcm) % 8:
        raise ValueError("it cannot be decoded as audio")
    if len(pcm) >= limit:
        raise ValueError(f"it plays over {max_s(e):g} s")
    x = np.frombuffer(pcm, dtype="<f4").reshape(-1, 2)
    if not np.isfinite(x).all():
        raise ValueError("it decodes to samples that are not finite numbers")
    return x, got


def onset_s(x):
    """The seconds from a sound's start to its hit: its first sample within ONSET_BELOW_PEAK_DB of its own peak."""
    import numpy as np
    a = np.abs(x).max(axis=1)
    peak = float(a.max()) if len(a) else 0.0
    if peak <= 0:
        raise ValueError("it is silent")
    return int(np.argmax(a >= peak * 10 ** (-house_sounds.ONSET_BELOW_PEAK_DB / 20))) / house_sounds.SR


def voice_levels(film):
    """(the narration's peak, its RMS while a word is spoken), linear, from assets/voice/narration-full.wav."""
    import io
    import wave
    import numpy as np
    rel = os.path.join(film, "assets", "voice", "narration-full.wav")
    with wave.open(io.BytesIO(safe_io.read_bytes(rel, film, 1024 * safe_io.MB))) as w:
        ch, width = w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("the narration is not 16-bit")
    v = np.frombuffer(raw, dtype="<i2").astype(float).reshape(-1, ch).mean(axis=1) / 32768
    n = int(0.1 * house_sounds.SR)
    fr = np.array([np.sqrt(np.mean(v[i:i + n] ** 2)) for i in range(0, len(v) - n + 1, n)])
    sp = fr[fr > 10 ** (SPEECH_DBFS / 20)]
    if not len(sp):
        raise ValueError("the narration has no speech to set a level against")
    return float(np.abs(v).max()), float(np.sqrt(np.mean(sp ** 2)))


def volume_for(e, x, voice):
    """The data-volume the job's level asks for the layer `e` with decoded samples `x`, against voice_levels()."""
    import numpy as np
    u = e.get("under_voice_db")
    if e["kind"] == "effect":
        if u is None:
            return 1.0
        return voice[0] * 10 ** (-u / 20) / max(float(np.abs(x).max()), 1e-9)
    return voice[1] * 10 ** (-u / 20) / max(float(np.sqrt(np.mean(x.astype(np.float64) ** 2))), 1e-9)


def ends_by(film):
    """The film second every layer must end by: where the bed goes silent for the brand's end card sound (its
    end-sound rule), else the film's end; None when timing.json cannot be read."""
    import stinger
    T = safe_io.read_json(os.path.join(film, "timing.json"), film)
    if not isinstance(T, dict):
        return None
    cuts, dur = T.get("cuts"), T.get("DUR")
    if not house_sounds.number(dur):
        return None
    if packs.rule_of(packs.rules(), "end-sound") and isinstance(cuts, list) and len(cuts) >= 3 and house_sounds.number(cuts[-2]):
        return min(float(dur), stinger.place(cuts[-2])[2])
    return float(dur)


def expected_span(e, x, start, until):
    """(data-start, data-duration) a layer plays at: an effect from `start` for its file's length, the ambience from 0
    for its file's length; each cut at `until` (ends_by()) when that is known."""
    at = start if e["kind"] == "effect" else 0.0
    length = len(x) / house_sounds.SR
    if until is not None:
        length = min(length, until - at)
    return at, length


def file_problems(film, admitted, layers, taps=()):
    """Why the admitted op- elements (house_sounds.film_audio_layers' second list) do not play the job's layers as the
    rules ask: other bytes than the job's file, a file that cannot be decoded, an effect whose length is not its
    file's or an ambience that does not start at 0 and run its file's length (each cut at ends_by(), within
    LENGTH_TOL_S), an effect's hit off its event (MU-15) or near a declared tap (MU-10), a level off the job's (MU-6,
    MU-16), a layer past ends_by()."""
    import wave
    by = {e["id"]: e for e in layers}
    probs = []
    try:
        voice = voice_levels(film)
        until = ends_by(film)
    except (ValueError, OSError, EOFError, wave.Error, safe_io.UnsafePath) as x:
        return [f"sound layers: {x}"[:300]]
    taps = [float(t) for t in taps if house_sounds.number(t)]
    for a in admitted:
        e = by[a["id"]]
        what = f"the {e['kind']} {a['src']!r}"
        try:
            x, _ = decode(os.path.join(film, a["src"]), film, e, e["sha256"])
        except OtherBytes as err:
            probs.append(f"{what} (MU-16): {err}: the music step copies it as given")
            continue
        except (ValueError, OSError, safe_io.UnsafePath) as err:
            probs.append(f"{what}: {err}"[:300])
            continue
        at, length, vol = float(a["data-start"]), float(a["data-duration"]), float(a["data-volume"])
        want_at, want_len = expected_span(e, x, at, until)
        if abs(at - want_at) > 1e-6:
            probs.append(f"{what} (MU-6): data-start {at:g} s, where the ambience plays from 0 s")
        if abs(length - want_len) > LENGTH_TOL_S:
            probs.append(f"{what} (MU-16): data-duration {length:g} s, where the layer plays {want_len:.3f} s (its file's "
                         f"length{', cut where the bed goes silent for the end card' if until is not None else ''}; within one frame)")
        if until is not None and at + length > until + 0.01:
            probs.append(f"{what} plays to {at + length:g} s, past {until:g} s, where the bed is silent for the end card's sound")
        want = volume_for(e, x, voice)
        if want > 10 ** (LEVEL_TOL_DB / 20):
            probs.append(f"{what} (MU-16): the file is too quiet for its level ({20 * math.log10(want):+.1f} dB over full): "
                         "the operator's file is never turned up; ask for a louder master or a lower under_voice_db")
        elif abs(20 * math.log10(vol / want)) > LEVEL_TOL_DB:
            probs.append(f"{what} ({'MU-6' if e['kind'] == 'ambience' else 'MU-16'}): data-volume {vol:g}, where the job's level "
                         f"asks {want:.4f} (within {LEVEL_TOL_DB:g} dB)")
        if e["kind"] == "effect":
            hit = at + onset_s(x)
            if abs(hit - e["t"]) > ONSET_TOL_S:
                probs.append(f"{what} (MU-15): its hit lands at {hit:.3f} s, {hit - e['t']:+.3f} s from its event at {e['t']:g} s "
                             f"(within {ONSET_TOL_S:g} s: data-start is the event less the file's hit onset)")
            near = [t for t in taps if abs(hit - t) < TAP_CLEAR_S]
            if near:
                probs.append(f"{what} (MU-10): its hit at {hit:.3f} s is within {TAP_CLEAR_S:g} s of the declared tap at "
                             f"{near[0]:g} s, which has only its own sound")
    return probs


def view(job, film):
    """The elements operator_sounds.py writes to <film>/operator-sounds.json for the builder: each layer's page tag,
    with its start (an effect's event less its hit onset), length, track and volume worked out here, and the
    ambience's two volume tweens."""
    import wave
    layers, probs = film_layers(job, film)
    if probs:
        raise SoundError("; ".join(probs))
    try:
        voice = voice_levels(film)
        until = ends_by(film)
    except (OSError, EOFError, wave.Error, safe_io.UnsafePath) as x:
        raise SoundError(f"sound layers: {x}"[:300]) from None
    rows = []
    for i, e in enumerate(layers):
        x, _ = decode(os.path.join(film, e["rel"]), film, e, e["sha256"])
        start = round(e["t"] - onset_s(x), 3) if e["kind"] == "effect" else 0.0
        if start < 0:
            raise SoundError(f"the effect {e['name']!r} would start before the film: its hit onset is {onset_s(x):.3f} s")
        start, length = expected_span(e, x, start, until)
        vol = volume_for(e, x, voice)
        if vol > 10 ** (LEVEL_TOL_DB / 20):
            raise SoundError(f"the {e['kind']} {e['name']!r} file is too quiet for its level: ask for a louder master")
        vol = min(vol, 1.0)
        fmt = lambda v, d=3: (f"{v:.{d}f}".rstrip("0").rstrip(".") or "0")  # noqa: E731
        tag = (f'<audio id="{e["id"]}" src="{e["rel"]}" data-start="{fmt(start)}" data-duration="{fmt(math.floor(length * 1000) / 1000)}" '
               f'data-track-index="{20 + i}" data-volume="{fmt(vol, 4)}"></audio>')
        row = {"id": e["id"], "kind": e["kind"], "tag": tag}
        if e["kind"] == "effect":
            row["hit_s"], row["event_s"] = round(onset_s(x), 4), e["t"]
        else:
            end = start + math.floor(length * 1000) / 1000
            row["tweens"] = [f'tl.fromTo("#{e["id"]}", {{ volume: 0 }}, {{ volume: {fmt(vol, 4)}, duration: {fmt(e["fade_in_s"])}, ease: "none" }}, {fmt(start)});',
                             f'tl.to("#{e["id"]}", {{ volume: 0, duration: {fmt(e["fade_out_s"])}, ease: "none" }}, {fmt(end - e["fade_out_s"])});']
            row["licence"] = e["licence"]
        rows.append(row)
    return {"layers": rows, "note": "a view for the builder: put each tag on index.html beside el-bgm as written, and each "
                                    "tween on the film's GSAP timeline; no check reads this file"}


def write_view(job, film):
    v = view(job, film)
    safe_io.write_bytes(os.path.join(film, VIEW), (json.dumps(v, indent=1) + "\n").encode("utf-8"), film)
    return v
