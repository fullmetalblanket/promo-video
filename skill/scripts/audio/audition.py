#!/usr/bin/env python3
"""The voice audition's measures (VO-8): one artifact per voice sample, its median pitch and speaking rate set
beside the voice reference. Needs numpy (run it through scripts/pyrun.py numpy).

Usage: python3 scripts/pyrun.py numpy audition.py --film <film> --voices Algieba,Charon [--job <job file>] [--brand <pack>]

For each voice it reads <film>/voice-samples/<voice>.wav (16-bit PCM, the file the TTS step wrote) and
voice-samples/line1.txt (the words it reads), each read once and capped, and writes <film>/voice-samples/<voice>.audition.json:

  {"voice", "file" (relative to the film folder), "sha256", "words", "speech_s", "words_per_s", "pitch_hz",
   "reference": {"film", "voice", "words_per_s", "pitch_hz", "max_words_per_s", "audience", "from"},
   "against_reference": {"words_per_s", "pitch_hz", "words_per_s_note"},
   "voice_brief": {"audience", "anti_goals"}}

speech_s runs from the sample's first 20 ms frame at or above -40 dBFS to its last; words_per_s is the line's words
over it; pitch_hz is the median pitch of its voiced frames (audio_check.pitch_level, the method the voiceover checks
use). The reference is packs.voice_reference(): each value from the active story's voice_reference, else the brand
pack's (with --job the job's story, else the brand's default story); a value the pack has not measured yet is null,
and so is its difference. against_reference is sample minus reference; its words_per_s is approximate (the reference
rate covers a whole window, pauses and an assumed 3.5 s lead included, the sample one line), and says so in the note. voice_brief names the audience the voice
speaks to (the same reference) and the reads the voice brief rules out (VO-8). Nothing here passes or fails a voice:
at the voice gate the operator chooses by listening (RP-6); exit 1 only when a sample or its line cannot be read, or a
sample is not 16-bit PCM.
"""
import argparse
import hashlib
import io
import json
import os
import re
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("audition.py")

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "qa"))
import packs  # noqa: E402
import safe_io  # noqa: E402
from audio_check import pitch_level  # noqa: E402

SPEECH_FLOOR_DBFS = -40.0
FRAME_S = 0.02
ANTI_GOALS = ("angry", "lilting")  # VO-8: reads the voice brief rules out, whatever the client's character
SAMPLE_CAP = 64 * safe_io.MB


def speech_span(x, sr):
    """(start, end) seconds of the first and last FRAME_S frame of mono x at or above SPEECH_FLOOR_DBFS, or None."""
    n = max(1, int(FRAME_S * sr))
    frames = len(x) // n
    if not frames:
        return None
    rms = np.sqrt(np.mean(np.square(x[:frames * n].reshape(frames, n)), axis=1))
    loud = np.nonzero(20 * np.log10(rms + 1e-9) >= SPEECH_FLOOR_DBFS)[0]
    if not len(loud):
        return None
    return float(loud[0] * n / sr), float((loud[-1] + 1) * n / sr)


def word_count(text):
    return len(re.findall(r"[A-Za-z0-9']+", text or ""))


class BadSample(ValueError):
    """A sample that is not a 16-bit PCM wav."""


def decode(data):
    """(mono samples in -1..1, sample rate) of 16-bit PCM wav bytes; BadSample for anything else."""
    try:
        with wave.open(io.BytesIO(data)) as w:
            if w.getsampwidth() != 2:
                raise BadSample(f"{8 * w.getsampwidth()}-bit samples: the audition reads 16-bit PCM only")
            sr, ch = w.getframerate(), w.getnchannels()
            raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    except (wave.Error, EOFError) as e:
        raise BadSample(f"not a readable wav ({e or 'empty'})") from None
    if not len(raw) or ch < 1 or len(raw) % ch:
        raise BadSample("no whole sample frames")
    return raw.astype(float).reshape(-1, ch).mean(axis=1) / 32768, sr


def measure(wav, root, words):
    """{file (relative to root), sha256, words, speech_s, words_per_s, pitch_hz} of one sample (16-bit PCM wav under
    root): one read, so the hash and the measures describe the same bytes."""
    data = safe_io.read_bytes(wav, root, SAMPLE_CAP)
    try:
        x, sr = decode(data)
    except BadSample as e:
        raise BadSample(f"{os.path.relpath(wav, root)}: {e}") from None
    span = speech_span(x, sr)
    speech = round(span[1] - span[0], 2) if span else None
    pitch = pitch_level(x, sr, *span)[0] if span else None
    return {"file": os.path.relpath(wav, root), "sha256": hashlib.sha256(data).hexdigest(), "words": words, "speech_s": speech,
            "words_per_s": round(words / speech, 2) if speech else None,
            "pitch_hz": round(pitch, 1) if pitch is not None else None}


WORDS_NOTE = ("approximate: the reference rate covers a whole window, pauses and an assumed 3.5 s lead included, "
              "while the sample is one line")


def against(sample, ref):
    """Sample minus reference for words_per_s and pitch_hz; None where either is unknown."""
    return {k: (round(sample[k] - ref[k], 2) if sample.get(k) is not None and ref.get(k) is not None else None)
            for k in ("words_per_s", "pitch_hz")}


def audition(film, voices, ref):
    """Writes one <voice>.audition.json per voice in film/voice-samples and returns them."""
    d = os.path.join(film, "voice-samples")
    line = safe_io.read_text(os.path.join(d, "line1.txt"), film, 64 * 1024)
    n = word_count(packs.written(line, packs.written_joins()))
    out = []
    for v in voices:
        if not packs.VOICE_NAME.match(v):
            sys.exit(f"--voices: {v!r} is not a voice name")
        m = dict({"voice": v}, **measure(os.path.join(d, f"{v}.wav"), film, n))
        m["reference"] = ref
        m["against_reference"] = against(m, ref)
        m["against_reference"]["words_per_s_note"] = WORDS_NOTE
        m["voice_brief"] = {"audience": ref.get("audience"), "anti_goals": list(ANTI_GOALS)}
        safe_io.write_bytes(os.path.join(d, f"{v}.audition.json"), json.dumps(m, indent=1) + "\n", film)
        out.append(m)
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    packs.brand_arg(ap)
    packs.job_arg(ap)
    ap.add_argument("--film", required=True)
    ap.add_argument("--voices", required=True)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    job = packs.read_job(a.job)
    film = os.path.abspath(a.film)
    try:
        ref = packs.voice_reference() if job is None else packs.voice_reference(job, *packs.film_inputs(film))
    except packs.PackError as e:
        sys.exit(f"brand pack: {e}")
    try:
        rows = audition(film, [v for v in a.voices.split(",") if v], ref)
    except (OSError, ValueError, wave.Error, EOFError, safe_io.UnsafePath) as e:
        sys.exit(f"audition: {e}")
    print(json.dumps([{k: r[k] for k in ("voice", "words_per_s", "pitch_hz", "against_reference")} for r in rows], indent=1))


if __name__ == "__main__":
    main()
