#!/usr/bin/env python3
"""One TTS take -> the film's narration, word timings, captions groups and timing (VO-1, VO-3, PA-2).

Usage: python3 scripts/pyrun.py numpy narration.py --film <film> --take <take.wav>
         [--provider gemini --model <model> --voice Algieba] [--display tv=TV]
         [--weight 8.=eight --weight X5=exfive] [--lufs -16] [--even-lines]

Reads:
  <film>/user_script.txt  the script, one paragraph per beat (blank line between paragraphs), words as
                          shown on screen
  <film>/plan.json        {"cuts": [0, ..., logo cut, end], "phrases": [{"line": 1, "word": "The", "at": 0.8}, ...]}
                          each phrase starts at the named word (its first occurrence after the previous phrase)
                          and is placed so that word starts at "at" seconds of film time
Writes:
  assets/voice/narration-full.wav  48 kHz mono, -16 LUFS integrated, high-pass 60 Hz, limiter at -1.5 dBFS; a take
                                   whose true peak is still over -0.5 dBTP is limited again at 192 kHz
  audio_meta.json                  tts provider/model/voice, take, narration, segments, words
  timing.json and src/timing.js    {"DUR", "cuts", "starts", "words"} for the film and the music, plus "taps" and
                                   "clip_audio" when plan.json declares them (scripts/house_sounds.py)
  caption_groups.json              word-timed caption groups (break at punctuation or about 34 characters)
  voice-work/breath-table.json     each phrase boundary: breath found, its film position and level

The take is never re-voiced or stretched: only the silences between phrases are re-timed (VO-1).
Each breath in the take belongs to the phrase after it: the cut between phrases is at the quietest
point between the previous phrase's end and the breath, so the film reads phrase - pause - breath -
next phrase, and breaths sit 6 dB down (VO-3). Word onsets do not move. A phrase that has no pause
before it in the take stays with the phrase before (printed as a NOTE). A sound shorter than 0.15 s and
at least 10 dB quieter than the take's speech is a noise, not a speech segment. The take's silences are read at a
level set from the take's own noise floor (silence_threshold_db), never under -36 dB, so a pause that carries the
take's noise is still a pause. With --transcript (the whole-take transcript) the words are laid onto the speech
segments by the transcript's word times (fit_to_transcript; by length without them), each phrase's first word has to land
no more than 0.3 s from where the transcript hears it, and the first word of every other speech segment within 0.75 s. Within a
line, a placed pause can exceed the take's own pause there by 0.3 s at most.
Exits 1 if either fails, if two phrases overlap or if the narration runs past the film end.
"""
import argparse
import array
import io
import json
import math
import os
import re
import subprocess
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402
import house_sounds  # noqa: E402

SR = 48000
MIN_SPEECH_S = 0.15  # a real word spoken by itself runs longer
BLIP_UNDER_DB = 10.0
TRANSCRIPT_TOL_S = 0.3      # a phrase's first word, against where the transcript hears it (it was 1.0: a 0.95 s miss passed)
WORD_TOL_S = 0.75           # the first word of a segment inside a phrase: it moves no audio, only that segment's word times
SILENCE_BASE_DB = -36.0     # the level a clean take's silences are read at, and the lowest any take's are
FLOOR_MARGIN_DB = 8.0       # a take's silence level sits this far over its own noise floor
QUIET_UNDER_SPEECH_DB = 20.0
SPEECH_OVER_SILENCE_DB = 14.0
MIN_QUIET_FRAMES = 20
LINE_PAUSE_EXTRA_S = 0.3    # within a line, a placed pause can exceed the take's own pause by this much
HEARD_IN_GAP = 0.4          # a word under this share of whose heard span is speech was heard in a gap
MIN_HEARD_SHARE = 0.8       # the transcript's word times place the words when they cover this share of the script


TRUE_PEAK_MAX_DBTP = -0.5  # audio_check.py's narration-peak gate
LIMITER = "alimiter=limit=0.84:attack=3:release=60:level=disabled"
# a sample-peak limiter lets peaks between the samples through (a take once came out at +0.2 dBTP), so a take over the
# gate is limited again at four times the rate, where those peaks are samples
TRUE_PEAK_LIMITER = "aresample=192000,alimiter=limit=0.80:attack=2:release=50:level=disabled"


def run(a):
    return subprocess.run(a, capture_output=True, text=True)


def loudness(f, F):
    """(integrated LUFS, true peak dBTP) of a film file."""
    e = run(["ffmpeg", "-hide_banner", "-nostats", "-i", safe_io.check_input(f, F), "-af", "ebur128=peak=true", "-f", "null", "-"]).stderr
    return float(re.findall(r"I:\s+([-\d.]+) LUFS", e)[-1]), float(re.findall(r"Peak:\s+([-\d.]+) dBFS", e)[-1])


def master(src, out, F, target):
    """`src` at `target` LUFS in `out`: high-pass 60 Hz, gain, limiter at -1.5 dBFS; the gain is trimmed until the
    loudness sits at the target, and a result whose true peak is over TRUE_PEAK_MAX_DBTP is made again with the
    true-peak limiter after the chain. A take already under the gate gets the chain alone, as before.
    Returns (the source's LUFS, the gain, the result's LUFS, its true peak, whether the true-peak limiter ran)."""
    lufs = loudness(src, F)[0]
    gain = round(target - lufs, 2)
    for safe in (False, True):
        for _ in range(3):  # the limiter can take a little off: trim the gain until it sits at the target
            with safe_io.tool_output(out, F) as tmp:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe_io.check_input(src, F), "-af",
                                f"highpass=f=60,volume={gain}dB,{LIMITER}" + ("," + TRUE_PEAK_LIMITER if safe else ""),
                                "-ar", str(SR), "-ac", "1", "-c:a", "pcm_s16le", tmp], check=True)
            got, peak = loudness(out, F)
            if abs(got - target) < 0.15:
                break
            gain = round(gain + (target - got), 2)
        if peak <= TRUE_PEAK_MAX_DBTP:
            break
    return lufs, gain, got, peak, safe


def frame_peaks_db(pcm, sr=SR):
    """The peak level, in dB, of each 10 ms of 16-bit mono samples `pcm` (an array of "h")."""
    n = max(sr // 100, 1)
    out = []
    for i in range(0, len(pcm) - n + 1, n):
        part = pcm[i:i + n]
        out.append(20 * math.log10(max(max(part), -min(part), 1) / 32768.0))
    return out


def silence_threshold_db(pcm, sr=SR):
    """The level, in dB, under which this take is silent: FLOOR_MARGIN_DB (8) over its own noise floor, capped
    SPEECH_OVER_SILENCE_DB (14) under its speech, and never lower than SILENCE_BASE_DB (-36), which is what a clean
    take, and one with too few quiet frames to measure, is read at. So the result is -36 dB or higher. The floor is the
    median peak of the frames at least QUIET_UNDER_SPEECH_DB under the speech (the 90th percentile frame peak),
    digital silence left out. A pause that carries the take's own noise (one sat at -33 to -44 dB, louder than a fixed
    -36 dB threshold, so it was never read as silence) is then still read as a pause."""
    peaks = sorted(frame_peaks_db(pcm, sr))
    if not peaks:
        return SILENCE_BASE_DB
    speech = peaks[min(len(peaks) - 1, int(len(peaks) * 0.9))]
    quiet = [v for v in peaks if -80.0 < v < speech - QUIET_UNDER_SPEECH_DB]
    if len(quiet) < MIN_QUIET_FRAMES:
        return SILENCE_BASE_DB
    floor = quiet[len(quiet) // 2]
    return round(max(SILENCE_BASE_DB, min(floor + FLOOR_MARGIN_DB, speech - SPEECH_OVER_SILENCE_DB)), 1)


def read_pcm(wav48, F):
    with wave.open(io.BytesIO(safe_io.read_bytes(wav48, F, 512 * safe_io.MB))) as w:
        pcm = array.array("h")
        pcm.frombytes(w.readframes(w.getnframes()))
    return pcm


def speech_segments(take48, F, dur, threshold=None):
    """The take's speech between its silences, [(start, end)] in take seconds (ffmpeg silencedetect, 0.1 s, at
    `threshold` dB: the take's own silence_threshold_db when not given)."""
    pcm = read_pcm(take48, F)
    thr = silence_threshold_db(pcm) if threshold is None else threshold
    e = run(["ffmpeg", "-hide_banner", "-nostats", "-i", safe_io.check_input(take48, F), "-af", f"silencedetect=n={thr:g}dB:d=0.1", "-f", "null", "-"]).stderr
    ss = [float(v) for v in re.findall(r"silence_start: ([\d.]+)", e)]
    se = [float(v) for v in re.findall(r"silence_end: ([\d.]+)", e)]
    if len(se) < len(ss):
        se.append(dur)
    small, t = [], 0.0
    for p, q in zip(ss, se):
        if p - t > 0.08:
            small.append((t, p))
        t = q
    if dur - t > 0.08:
        small.append((t, dur))
    if any(q - p < MIN_SPEECH_S for p, q in small):
        def level(p, q):
            part = pcm[int(p * SR):int(q * SR)]
            return 10 * math.log10(sum(v * v for v in part) / max(len(part), 1) / 32768.0 ** 2 + 1e-12)
        small = drop_blips(small, level)
    return small


def drop_blips(small, level):
    """`small` without noise blips: a segment shorter than MIN_SPEECH_S that is at least BLIP_UNDER_DB quieter than the
    take's median longer segment (level(start, end) -> dB). A blip between two phrases counted as speech puts every
    later phrase one segment early. A short segment as loud as the speech is a word and stays."""
    longer = sorted(level(p, q) for p, q in small if q - p >= MIN_SPEECH_S)
    if not longer:
        return small
    floor = longer[len(longer) // 2] - BLIP_UNDER_DB
    return [(p, q) for p, q in small if q - p >= MIN_SPEECH_S or level(p, q) >= floor]


def _said(text):
    return re.sub(r"[^a-z0-9']", "", str(text).lower().replace("\u2019", "'"))


def heard_word_times(words, heard_words):
    """{script word index: (from_s, to_s)}: where the transcript's word list `heard_words` [{text, from_s, to_s}] hears
    each script word, for the words both have in the same order (a word heard differently, or run together, has no
    entry). A hyphenated script word is heard as its parts: its time is its first part's."""
    import difflib
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool)  # noqa: E731
    script = [(i, j == 0, n) for i, wd in enumerate(words)
              for j, n in enumerate([x for x in map(_said, re.split(r"[\s-]+", wd["text"])) if x])]
    heard = [(n, float(h["from_s"]), float(h["to_s"])) for h in heard_words or []
             if isinstance(h, dict) and num(h.get("from_s")) and num(h.get("to_s"))
             for n in [x for x in map(_said, re.split(r"[\s-]+", str(h.get("text", "")))) if x]]
    out = {}
    sm = difflib.SequenceMatcher(None, [x[2] for x in script], [x[0] for x in heard], autojunk=False)
    for op, a0, a1, b0, _ in sm.get_opcodes():
        if op == "equal":
            for d in range(a1 - a0):
                i, first, _ = script[a0 + d]
                if first:
                    out[i] = heard[b0 + d][1:]
    return out


def transcript_disagreement(words, starts, segments, tol=TRANSCRIPT_TOL_S, heard_words=None):
    """Why the word fit and the take's whole-take transcript disagree, or None. `starts` is [(word index, take
    seconds)] for each split point (the first word of a speech segment); `heard_words` the transcript's word times
    [{text, from_s, to_s}] and `segments` its [{text, from_s, to_s}]. A split's word must sit within `tol` s of where
    the transcript hears that word; a word the word times do not hold (or a transcript without them) is checked against
    the transcript segment that hears it. A noise counted as speech, a pause that was missed or a split taken inside a
    name moves the words after it out of their own."""
    wrong = lambda k, t, lo, hi: (  # noqa: E731
        f"the take's speech segments do not line up with its transcript: '{words[k]['text']}' (line {words[k]['line']}) "
        f"was placed at {t:.2f} s of the take, but the transcript hears it between {lo:.2f} and {hi:.2f} s. A noise "
        "between two phrases was probably counted as speech, or a pause was missed: look at the take there")
    at_word = heard_word_times(words, heard_words) if heard_words else {}
    letters = lambda text: len(re.sub(r"[^a-z0-9]", "", str(text).lower()))
    spans, total = [], 0
    for s in segments or []:
        n = letters(s.get("text", "")) if isinstance(s, dict) else 0
        if n and all(isinstance(s.get(k), (int, float)) for k in ("from_s", "to_s")):
            spans.append((total, total + n, float(s["from_s"]), float(s["to_s"])))
            total += n
    before = [0]
    for wd in words:
        before.append(before[-1] + letters(wd["text"]))
    for k, t in starts:
        if k in at_word:
            lo, hi = at_word[k]
        elif spans and before[-1]:
            at = (before[k] + 0.5) * total / before[-1]
            lo, hi = next(((f, e) for c0, c1, f, e in spans if c0 <= at < c1), spans[-1][2:])
        else:
            continue
        if not lo - tol <= t <= hi + tol:
            return wrong(k, t, lo, hi)
    return None


def split_points(cuts, small):
    """[(word index, take seconds)] for each speech segment that holds a word: its first word and where it starts."""
    return [(cuts[i], small[i][0]) for i in range(len(small)) if cuts[i + 1] > cuts[i]]


def stretched_pauses(pauses, extra=LINE_PAUSE_EXTRA_S):
    """The pauses placed inside one line that exceed the take's own pause at that point by more than `extra` s:
    `pauses` is [{line, word, film_s, take_s}], the silence before a phrase in the film and in the take. A line is one
    read: a longer hold belongs between two lines (two script paragraphs), never inside one."""
    return [p for p in pauses if p["film_s"] - p["take_s"] > extra + 0.011]


def fit_to_transcript(words, small, heard_words):
    """(segments, cuts) with the script's words laid onto the take's speech segments `small` by where the whole-take
    transcript hears each word (`heard_words`, [{text, from_s, to_s}]): a word goes to the segment its heard span
    overlaps most, never an earlier one than the word before it. Inside a sentence a word heard mostly in a gap goes to
    the speech before it; a line's or a sentence's first word, heard early in the pause before it, goes to the speech
    after the pause. Segment s holds
    words[cuts[s]:cuts[s + 1]]; one that holds no word (a breath, a noise, a consonant's tail) stays in the list, empty,
    after the words before it, and any before the first word is dropped. None when the transcript's word times cover
    under MIN_HEARD_SHARE of the script's words: the caller then fits by length (fit_words). The pauses are the take's
    own and the transcript says which words stand either side of each, so a short gap inside a name is never taken for
    the pause after a sentence."""
    at = heard_word_times(words, heard_words)
    n = len(words)
    if not small or not n or len(at) < MIN_HEARD_SHARE * n:
        return None
    known = sorted(at)
    spans = []
    for k in range(n):
        if k in at:
            spans.append(at[k])
            continue
        prev = max((j for j in known if j < k), default=None)
        nxt = min((j for j in known if j > k), default=None)
        t = (at[nxt][0] if prev is None else at[prev][1] if nxt is None else
             at[prev][1] + (at[nxt][0] - at[prev][1]) * (k - prev) / (nxt - prev))
        spans.append((t, t))
    seg, last = [], 0
    for k, (lo, hi) in enumerate(spans):
        over = lambda i: min(hi, small[i][1]) - max(lo, small[i][0])  # noqa: E731
        best = max(range(last, len(small)), key=over)
        opens = k == 0 or words[k]["line"] != words[k - 1]["line"] or bool(re.search(r"[.!?:]$", words[k - 1]["text"]))
        if opens:
            # a line's or a sentence's first word: the transcript often starts it early, inside the pause before it. It
            # belongs to the speech that follows the pause, so a real pause is never read as none
            if over(best) <= 0:
                best = next((i for i in range(last, len(small)) if small[i][1] > lo), best)
        elif over(best) < HEARD_IN_GAP * (hi - lo) or over(best) <= 0:
            # inside a sentence, heard mostly in a gap: a sentence's last word is heard late, into the pause after it,
            # and its quiet end is under the silence level, so it belongs to the speech before it, never to a breath
            best = last if seg and small[last][0] <= lo else best
        last = best
        seg.append(last)
    first = seg[0]
    cuts = [next((k for k in range(n) if seg[k] >= i), n) for i in range(first, len(small))] + [n]
    return small[first:], cuts


def segment_of(cuts, k):
    """The speech segment that starts with word k (the last one whose cut is k: an empty segment before it holds no
    word), or None when no segment starts there."""
    hits = [i for i in range(len(cuts) - 1) if cuts[i] == k and cuts[i + 1] > k]
    return hits[-1] if hits else None


def script_words(LINES):
    return [{"line": li + 1, "text": tok} for li, l in enumerate(LINES) for tok in l.split()]


def fit(LINES, small, sub, heard_words=None):
    """(words, W, P, cuts, segments): the script's words on the take's speech segments, by the transcript's word times
    when it has them (fit_to_transcript), else by length (fit_words). When the transcript's fit would put words of two
    script paragraphs in one segment, the words are fitted by length instead, which puts every line break at one of
    the take's pauses; when that fit cannot lay the script out either, the take has no pause between those two lines
    and the exit says so."""
    words = script_words(LINES)
    got = fit_to_transcript(words, small, heard_words) if heard_words else None
    joined = None if got is None else next(
        ((own[0]["line"], own[-1]["line"], got[0][i]) for i in range(len(got[0]))
         for own in (words[got[1][i]:got[1][i + 1]],) if own and own[0]["line"] != own[-1]["line"]), None)
    if joined:
        # the transcript's word times put two lines in one speech segment. The fit by length never does: when it can
        # lay the script out, each line break is at one of the take's own pauses and that fit is used. When it cannot,
        # the take has no pause there, and the message says which lines
        try:
            fitted = fit_words(LINES, small, sub)
        except SystemExit:
            sys.exit(f"the take has no pause between line {joined[0]} and line {joined[1]} (its speech runs on from "
                     f"{joined[2][0]:.2f} to {joined[2][1]:.2f} s): voice the script again, each paragraph ending in a full stop")
        return (*fitted, small)
    if got is None:
        return (*fit_words(LINES, small, sub), small)
    small, cuts = got
    wt = lambda tok: len(re.sub(r"[^A-Za-z]", "", sub.get(tok, tok))) + 1.5  # noqa: E731
    W = [wt(wd["text"]) for wd in words]
    P = [0]
    for v in W:
        P.append(P[-1] + v)
    return words, W, P, cuts, small


def fit_words(LINES, small, sub):
    """The script's words laid onto the take's speech segments by length, for a take with no transcript word times:
    (words, W, P, cuts), where segment s holds words[cuts[s]:cuts[s + 1]] and W, P are each word's timing weight and
    their running sum."""
    words = script_words(LINES)
    wt = lambda tok: len(re.sub(r"[^A-Za-z]", "", sub.get(tok, tok))) + 1.5
    # words onto speech segments (whole take): a segment never spans two paragraphs; breaks prefer punctuation
    W = [wt(wd["text"]) for wd in words]
    n, m = len(W), len(small)
    P = [0]
    for v in W:
        P.append(P[-1] + v)
    rate = sum(q - p for p, q in small) / P[-1]
    punct = [bool(re.search(r"[.,]$", wd["text"])) for wd in words]
    INF = 1e18
    D = [[INF] * (n + 1) for _ in range(m + 1)]
    B = [[0] * (n + 1) for _ in range(m + 1)]
    D[0][0] = 0
    for s_ in range(1, m + 1):
        d = small[s_ - 1][1] - small[s_ - 1][0]
        for j in range(s_, n + 1):
            for i in range(max(s_ - 1, j - 40), j):
                if D[s_ - 1][i] >= INF or words[i]["line"] != words[j - 1]["line"]:
                    continue
                c = D[s_ - 1][i] + (d - rate * (P[j] - P[i])) ** 2 / d + (0 if (j == n or punct[j - 1]) else 1.5)
                if c < D[s_][j]:
                    D[s_][j] = c
                    B[s_][j] = i
    if D[m][n] >= INF:
        sys.exit("could not fit the script's words onto the take's speech segments (missing or extra words? run qa/transcript.py on the take)")
    cuts, j = [n], n
    for s_ in range(m, 0, -1):
        j = B[s_][j]
        cuts.append(j)
    return words, W, P, cuts[::-1]


def phrase_groups(PHRASES, words, cuts):
    """[(word index, onset)] for the plan phrases that start a speech segment; one with no pause before it in the take
    stays with the phrase before (printed as a NOTE)."""
    starts_idx = []
    for line, tok, tgt in PHRASES:
        prev = starts_idx[-1][0] if starts_idx else -1
        k = next((i for i, wd in enumerate(words) if i > prev and wd["line"] == line and wd["text"] == tok), None)
        if k is None:
            sys.exit(f"phrase word not found in the script: line {line} '{tok}'")
        if segment_of(cuts, k) is not None:
            starts_idx.append((k, tgt))
        else:
            print(f"NOTE: no pause before '{tok}' (line {line}) - it stays with the phrase before")
    return starts_idx


def main():
    import numpy as np
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--take", required=True)
    ap.add_argument("--provider", default="gemini")
    ap.add_argument("--model", default="gemini-2.5-flash-preview-tts")
    ap.add_argument("--voice", default="Algieba")
    ap.add_argument("--display", action="append", default=[], help="caption display form, e.g. tv=TV (whole word, any case); promo.py passes the brand pack's display list")
    ap.add_argument("--weight", action="append", default=[], help="spoken form for timing weight, e.g. 8.=eight")
    ap.add_argument("--lufs", type=float, default=-16.0)
    ap.add_argument("--even-lines", action="store_true", help="level each phrase to the take's median, within 3 dB (VO-1)")
    ap.add_argument("--transcript", help="the whole-take transcript (transcript.py --whole): the word fit is checked against it")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    F = os.path.abspath(a.film)
    LINES = [l.strip() for l in safe_io.read_text(os.path.join(F, "user_script.txt"), F).split("\n\n") if l.strip()]
    plan = safe_io.read_json(os.path.join(F, "plan.json"), F)
    CUTS = plan["cuts"]
    try:
        house = house_sounds.from_plan(plan)  # MU-10, MU-11: the plan's taps and clip audio windows, in film seconds
    except ValueError as e:
        sys.exit(f"plan.json: {e}")
    DUR = CUTS[-1]
    PHRASES = [(p["line"], p["word"], float(p["at"])) for p in plan["phrases"]]
    sub = dict(kv.split("=", 1) for kv in a.weight)
    take48 = os.path.join(F, "voice-work", "take48.wav")
    with safe_io.tool_output(take48, F) as tmp48:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", safe_io.check_input(a.take, F), "-ar", str(SR), "-ac", "1", "-c:a",
                        "pcm_s16le", tmp48], check=True)
    with wave.open(io.BytesIO(safe_io.read_bytes(take48, F, 512 * safe_io.MB))) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64) / 32768
    dur = len(x) / SR
    heard = safe_io.read_json(a.transcript, F) if a.transcript and safe_io.exists(a.transcript, F) else None
    heard = heard if isinstance(heard, dict) else {}
    threshold = silence_threshold_db(read_pcm(take48, F))
    words, W, P, cuts, small = fit(LINES, speech_segments(take48, F, dur, threshold), sub, heard.get("words"))
    m = len(small)
    starts_idx = phrase_groups(PHRASES, words, cuts)
    groups = []
    for gi, (k, tgt) in enumerate(starts_idx):
        s0 = segment_of(cuts, k)
        s1 = segment_of(cuts, starts_idx[gi + 1][0]) if gi + 1 < len(starts_idx) else m
        groups.append((s0, s1, tgt))
    if not groups or groups[0][0] != 0:
        sys.exit("the first phrase must start at the script's first word")
    why = (transcript_disagreement(words, [(cuts[s0], small[s0][0]) for s0, _, _ in groups], heard.get("segments"),
                                   heard_words=heard.get("words"))
           or transcript_disagreement(words, split_points(cuts, small), heard.get("segments"), WORD_TOL_S, heard.get("words")))
    if why:
        sys.exit(why)
    # breaths (VO-3)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    X[(f < 1000) | (f > 6000)] = 0
    xb = np.fft.irfft(X, len(x))
    FR = int(0.01 * SR)
    eb = np.array([np.sqrt(np.mean(xb[i:i + FR] ** 2)) for i in range(0, len(xb) - FR, FR)])
    ef = np.array([np.sqrt(np.mean(x[i:i + FR] ** 2)) for i in range(0, len(x) - FR, FR)])
    dbb = 20 * np.log10(eb + 1e-9)
    NF = float(np.percentile(dbb, 5))
    TH = NF + 10

    def find_breath(b, a_):
        i0, i1 = int((b + 0.05) / 0.01), int((a_ - 0.01) / 0.01)
        if i1 - i0 < 8:
            return None
        on = dbb[i0:i1] > TH
        runs, s = [], None
        for k, v in enumerate(list(on) + [False]):
            if v and s is None:
                s = k
            if not v and s is not None:
                runs.append([s, k])
                s = None
        mg = []
        for r in runs:
            if mg and r[0] - mg[-1][1] <= 4:
                mg[-1][1] = r[1]
            else:
                mg.append(r)
        mg = [r for r in mg if r[1] - r[0] >= 7]
        if not mg:
            return None
        r = mg[-1]
        return ((i0 + r[0]) * 0.01 - 0.015, (i0 + r[1]) * 0.01 + 0.015, float(np.max(dbb[i0 + r[0]:i0 + r[1]])))

    def quiet_cut(p, q):
        i0 = int(p / 0.01)
        i1 = max(i0 + 1, int(q / 0.01))
        k = i0 + int(np.argmin(np.convolve(ef[i0:i1 + 1], np.ones(2), "same")))
        c = int(k * 0.01 * SR)
        ww = x[c:c + int(0.01 * SR)]
        z = np.where(np.diff(np.sign(ww)) != 0)[0]
        return (c + (int(z[0]) if len(z) else 0)) / SR

    ef30 = np.array([np.sqrt(np.mean(x[i:i + 1440] ** 2)) for i in range(0, len(x) - 1440, 480)])

    def seg_peak(p, q):
        return 20 * np.log10(ef30[int(p / 0.01):max(int(p / 0.01) + 1, int(q / 0.01))].max() + 1e-9)

    IS_BREATH = [(q - p) <= 0.5 and seg_peak(p, q) < -31.0 for p, q in small]

    def speech_end(s0, s1):
        k = s1 - 1
        while k > s0 and IS_BREATH[k]:
            k -= 1
        return k

    BND, LO, BR = [], [], []
    for gi, (s0, s1, tgt) in enumerate(groups):
        a_ = small[s0][0]
        pb, br = 0.0, None
        if gi > 0:
            ps0, ps1, _ = groups[gi - 1]
            ke = speech_end(ps0, ps1)
            pb = small[ke][1]
            if ke < ps1 - 1:
                br = (small[ke + 1][0] - 0.015, small[ps1 - 1][1] + 0.015,
                      20 * np.log10(eb[int(small[ke + 1][0] / 0.01):int(small[ps1 - 1][1] / 0.01) + 1].max() + 1e-9))
        if br is None and a_ - pb > 0.12:
            br = find_breath(pb, a_)
        cut = quiet_cut(pb + 0.02 if s0 > 0 else 0.0, (br[0] if br else a_) - 0.01) if a_ - pb > 0.06 else (pb + a_) / 2
        lo = max(cut, br[0] - 0.04) if br else max(a_ - 0.22, cut)
        if br and br[0] < lo:
            lo = cut
        LO.append(lo)
        BR.append(br)
        BND.append(cut)
    HI = []
    for gi, (s0, s1, tgt) in enumerate(groups):
        b = small[speech_end(s0, s1)][1]
        HI.append(min(BND[gi + 1], b + 0.3) if gi + 1 < len(groups) else min(dur, b + 0.3))
    pauses = []
    for gi in range(1, len(groups)):
        (ps0, ps1, ptgt), (s0, _, tgt) = groups[gi - 1], groups[gi]
        if words[cuts[ps0]]["line"] != words[cuts[s0]]["line"]:
            continue
        took = small[s0][0] - small[speech_end(ps0, ps1)][1]
        pauses.append({"line": words[cuts[s0]]["line"], "word": words[cuts[s0]]["text"], "at": tgt, "take_s": round(took, 3),
                       "film_s": round(tgt - (ptgt + small[speech_end(ps0, ps1)][1] - small[ps0][0]), 3)})
    long = stretched_pauses(pauses)
    if long:
        p = long[0]
        sys.exit(f"line {p['line']}: the pause before '{p['word']}' is {p['film_s']:.2f} s in the film and {p['take_s']:.2f} s in "
                 f"the take. Within a line, a pause can exceed the take's own by {LINE_PAUSE_EXTRA_S:g} s at most: place "
                 f"'{p['word']}' at {p['at'] - (p['film_s'] - p['take_s'] - LINE_PAUSE_EXTRA_S):.2f} s or earlier in plan.json "
                 "(layout_onsets.py does), or make the hold a gap between two script paragraphs")
    out = np.zeros(int(DUR * SR))
    g6 = 10 ** (-6 / 20)
    # --even-lines: each phrase's speech brought to the take's median level, at most 3 dB either way (a take whose
    # lines drift in level fails voice-consistency; the read itself is never changed)
    lv = [np.sqrt(np.mean(x[int(small[s0][0] * SR):int(small[s1 - 1][1] * SR)] ** 2) + 1e-12) for s0, s1, _ in groups]
    med = float(np.median(lv))
    GAIN = [float(np.clip(med / v, 10 ** (-3 / 20), 10 ** (3 / 20))) if a.even_lines else 1.0 for v in lv]
    segs, table, prev_end = [], [], None
    for gi, (s0, s1, tgt) in enumerate(groups):
        a_ = small[s0][0]
        b = small[s1 - 1][1]
        off = tgt - a_
        lo, hi, br = LO[gi], HI[gi], BR[gi]
        seg = x[int(lo * SR):int(hi * SR)].copy() * GAIN[gi]
        fr_ = int(0.02 * SR)
        seg[:fr_] *= np.linspace(0, 1, fr_)
        seg[-fr_:] *= np.linspace(1, 0, fr_)
        if br:
            tt = lo + np.arange(len(seg)) / SR
            e1 = min(br[1], a_ - 0.02)
            up = (np.clip((tt - br[0]) / 0.015, 0, 1) * np.clip((e1 + 0.015 - tt) / 0.015, 0, 1)) if e1 > br[0] else np.zeros(len(seg))
            seg *= 1 - (1 - g6) * up
        o = int(round((lo + off) * SR))
        if o < 0 or (prev_end is not None and lo + off < prev_end - 1e-6):
            sys.exit(f"phrase {gi + 1} ('{words[cuts[s0]]['text']}' at {tgt}) overlaps the phrase before; move it later in plan.json")
        out[o:o + len(seg)] += seg[:max(0, len(out) - o)]
        prev_end = hi + off
        table.append({"phrase": " ".join(wd["text"] for wd in words[cuts[s0]:cuts[s0] + 3]), "onset": tgt, "breath": bool(br),
                      "breath_film": round(br[0] + off, 3) if br else None, "breath_level_db": round(br[2] - NF, 1) if br else None})
        segs.append({"line": words[cuts[s0]]["line"], "take_start": round(a_, 3), "take_end": round(b, 3), "film_start": tgt})
        for s_ in range(s0, s1):
            i, j2 = cuts[s_], cuts[s_ + 1]
            p, q = small[s_]
            tot = P[j2] - P[i]
            t0 = p
            for k in range(i, j2):
                en = t0 + (q - p) * W[k] / tot
                words[k].update(start=round(t0 + off, 3), end=round(en + off, 3))
                t0 = en
        print(f"{tgt:6.2f}-{b + off:6.2f}", " ".join(wd["text"] for wd in words[cuts[s0]:cuts[s1]]))
    if prev_end > DUR + 1e-6:
        sys.exit(f"the narration ends at {prev_end:.2f} s, after the film end {DUR}")
    safe_io.write_json(os.path.join(F, "voice-work", "breath-table.json"), {"noise_floor_db": NF, "rows": table}, F, indent=1)
    tmp = os.path.join(F, "voice-work", "assembled.wav")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as ww:
        ww.setnchannels(1)
        ww.setsampwidth(2)
        ww.setframerate(SR)
        ww.writeframes((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
    safe_io.write_bytes(tmp, buf.getvalue(), F)
    full = os.path.join(F, "assets", "voice", "narration-full.wav")
    lufs, gain, got, peak, tp_limited = master(tmp, full, F, a.lufs)
    print("take LUFS", lufs, "gain", gain, "-> final", got, "true peak", peak, "dBTP" + (" (true-peak limiter applied)" if tp_limited else ""))
    disp = [(re.compile(r"\b" + re.escape(k) + r"\b", re.I), v) for k, v in (kv.split("=", 1) for kv in a.display)]

    def show(t):
        for rx, v in disp:
            t = rx.sub(v, t)
        return t
    cg, cur = [], None
    for wd in words:
        t = show(wd["text"])
        if cur and (cur["frame"] != wd["line"] or len(cur["text"]) + 1 + len(t) > 34):
            cg.append(cur)
            cur = None
        if not cur:
            cur = {"frame": wd["line"], "start": wd["start"], "text": "", "words": []}
        cur["words"].append({"text": t, "start": wd["start"], "end": wd["end"]})
        cur["text"] = (cur["text"] + " " + t).strip()
        cur["end"] = wd["end"]
        if re.search(r"[.?!,]$", t):
            cg.append(cur)
            cur = None
    if cur:
        cg.append(cur)
    # TC-1: never strand a single last word in its own group
    for gi in range(len(cg) - 1, 0, -1):
        if len(cg[gi]["words"]) == 1 and cg[gi]["frame"] == cg[gi - 1]["frame"] and not re.search(r"[.?!,]$", cg[gi - 1]["text"]):
            cg[gi - 1]["words"] += cg[gi]["words"]
            cg[gi - 1]["text"] += " " + cg[gi]["text"]
            cg[gi - 1]["end"] = cg[gi]["end"]
            del cg[gi]
    for g, gr in enumerate(cg):
        gr["id"] = f"caption-group-{g}"
        for i, wd in enumerate(gr["words"]):
            wd["id"] = f"caption-word-{g}-{i}"
    safe_io.write_json(os.path.join(F, "caption_groups.json"), {"total_duration_s": DUR, "width": a.width, "height": a.height, "groups": cg}, F)
    T = {"DUR": DUR, "cuts": CUTS, "starts": [g_[2] for g_ in groups],
         "words": [{"line": wd["line"], "text": wd["text"], "start": wd["start"], "end": wd["end"]} for wd in words]}
    T.update(house)
    safe_io.write_json(os.path.join(F, "timing.json"), T, F, indent=1)
    safe_io.write_bytes(os.path.join(F, "src", "timing.js"), "// Generated by promo-video scripts/audio/narration.py - do not edit by hand.\n"
                        "export const TIMING = " + json.dumps(T, indent=1) + ";\n", F)
    am = os.path.join(F, "audio_meta.json")
    meta = safe_io.read_json(am, F) if safe_io.exists(am, F) else {}
    meta.update({"tts_provider": a.provider, "tts_model": a.model, "voice_id": a.voice, "take": os.path.relpath(os.path.abspath(a.take), F),
                 "silence_threshold_db": threshold, "line_pauses": pauses,
                 "narration": {"path": "assets/voice/narration-full.wav", "gain_db": gain, "loudness_lufs": a.lufs,
                               "true_peak_dbtp": peak, "true_peak_limiter": tp_limited},
                 "segments": segs, "words": T["words"], "total_duration_s": DUR})
    safe_io.write_json(am, meta, F, indent=1)


if __name__ == "__main__":
    main()
