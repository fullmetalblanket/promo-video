#!/usr/bin/env python3
"""Frozen-frame scan over a whole render (house taste QA-7). Standard library and ffmpeg.

Usage: python3 scripts/qa/frozen_frames.py <render.mp4> [--exempt <from>-<to> ...] [--json]

Runs ffmpeg's freezedetect over every frame (noise floor NOISE_DB, runs of MIN_S or more) and fails any still run
that is not inside an intended still window: a title card, or the end card, logo cut onward (at most
end_card_max_s(), counted back from the render's own end), which run_qa.py exempts by itself (qa-plan.json
`still_windows` lists the others). The render must have one video stream, H.264, the house render's codec; any other codec or
a second video stream fails. freezedetect sees only frames that exist, so a picture that ends before the container (the audio
runs on) is a still run from its last frame to the end. A still run in a film is a stalled
render or a seek gone wrong, and phone and item keep floating at all times (MO-7), so the picture is never still.
Prints {"pass", "runs", "outside"}; exit 1 when a run outside the exempt windows is MIN_S or longer.
"""
import argparse
import json
import re
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("frozen_frames.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import stinger  # noqa: E402

NOISE_DB = -60
MIN_S = 0.5
TIMEOUT_S = 1800
STILL_WINDOW_MAX_S = 4.0
STILL_TOTAL_FRAC = 0.10
END_CARD_MARGIN_S = 2.0  # past the stinger's hold: an approved end card ran 7.95 s
CODEC = "h264"
TAIL_SLACK_S = 0.1  # past one frame interval, how far the container may run on after the last frame's start
MAX_FRAME_S = 0.1  # the frame interval counted at most: a low frame rate does not widen the tail slack


def end_card_max_s(b=None):
    """The longest end card exempt from the scan: the brand's stinger hold and END_CARD_MARGIN_S."""
    return stinger.end_hold_s(b) + END_CARD_MARGIN_S


def freezes(mp4, min_s=MIN_S, noise_db=NOISE_DB):
    """[(start, end)] of every still run of min_s or more; a run that lasts to the end ends at the film's end.
    The runs are read from the filter's own frame metadata on stdout, never from the log, which also prints the
    input's tags, and each frame's own metadata is deleted before the filter, so a decoder's tag (a PNG tEXt chunk)
    cannot add a freeze key; ValueError when the starts and ends do not pair in order."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-nostats", "-progress", "pipe:2", "-f", "mov",
                        "-protocol_whitelist", "file", "-i", mp4, "-map", "0:v:0",
                        "-vf", f"metadata=mode=delete,freezedetect=n={noise_db}dB:d={min_s},metadata=mode=print:file=-", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise SystemExit(f"{mp4}: ffmpeg could not scan the picture: {r.stderr[-300:]}")
    return parse_runs(r.stdout, r.stderr, min_s)


def parse_runs(out, err, min_s=MIN_S):
    """The still runs in freezedetect's printed frame metadata (`out`) and -progress lines (`err`)."""
    ends = re.findall(r"^out_time_us=(\d+)$", err, re.M)
    film_end = int(ends[-1]) / 1e6 if ends else None
    runs, open_at = [], None
    for kind, raw in re.findall(r"^lavfi\.freezedetect\.freeze_(start|end)=(.*)$", out, re.M):
        try:
            v = float(raw)
        except ValueError:
            v = float("nan")
        if not (v >= 0 and v != float("inf")):
            raise ValueError(f"freeze_{kind} {raw!r} is not a time")
        if kind == "start":
            if open_at is not None:
                raise ValueError(f"a still run starts at {v:g} s before the one at {open_at:g} s ended")
            open_at = v
        elif open_at is None or v < open_at:
            raise ValueError(f"a still run ends at {v:g} s with no start at or before it")
        else:
            runs.append((round(open_at, 3), round(v, 3)))
            open_at = None
    if open_at is not None:
        runs.append((round(open_at, 3), round(film_end if film_end is not None and film_end >= open_at else open_at + min_s, 3)))
    return runs


def outside(runs, exempt, min_s=MIN_S):
    """The parts of each run outside every exempt window that last min_s or more, as [(start, end)]."""
    bad = []
    for a, b in runs:
        parts = [(a, b)]
        for x, y in sorted(exempt):
            nxt = []
            for p, q in parts:
                if q <= x or p >= y:
                    nxt.append((p, q))
                    continue
                if p < x:
                    nxt.append((p, x))
                if q > y:
                    nxt.append((y, q))
            parts = nxt
        bad += [(round(p, 3), round(q, 3)) for p, q in parts if q - p >= min_s - 1e-9]
    return bad


def probe(mp4):
    """(codec names of the file's video streams, the container's duration or None)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", "-show_entries",
                        "stream=codec_type,codec_name:format=duration", "-of", "json", mp4], capture_output=True, text=True, timeout=120)
    try:
        d = json.loads(r.stdout) if r.returncode == 0 else {}
    except ValueError:
        d = {}
    d = d if isinstance(d, dict) else {}
    fmt = d.get("format") if isinstance(d.get("format"), dict) else {}
    try:
        dur = float(fmt.get("duration"))
    except (ValueError, TypeError):
        dur = None
    streams = d.get("streams") if isinstance(d.get("streams"), list) else []
    vids = [str(x.get("codec_name", "")) for x in streams if isinstance(x, dict) and x.get("codec_type") == "video"]
    return vids, dur if dur is not None and dur == dur and dur != float("inf") else None


def last_frame(mp4):
    """(the last video frame's start, the median interval between frames) from the v:0 packets, or None without any."""
    r = subprocess.run(["ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", "-select_streams", "v:0",
                        "-show_entries", "packet=pts_time", "-of", "csv=p=0", mp4], capture_output=True, text=True, timeout=600)
    ts = []
    for line in r.stdout.split() if r.returncode == 0 else []:
        try:
            t = float(line.strip(","))
        except ValueError:
            continue
        if t == t and t != float("inf"):
            ts.append(t)
    if not ts:
        return None
    ts.sort()
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
    return ts[-1], gaps[len(gaps) // 2] if gaps else 0.0


def exempt_windows(plan, timing, film_end=None):
    """The intended still windows: qa-plan.json `still_windows` ([{"from", "to", "label"}], at most 20, each labelled,
    each at most STILL_WINDOW_MAX_S and together at most STILL_TOTAL_FRAC of `film_end`, the render's probed length; a
    window past either cap is not exempt) and the end card from the logo cut (timing.json's second-to-last cut) to
    film_end: only its last end_card_max_s() when the logo cut is earlier. Neither without film_end."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")  # noqa: E731
    rows = plan.get("still_windows") if isinstance(plan, dict) else None
    cuts = timing.get("cuts") if isinstance(timing, dict) else None
    dur = float(film_end) if num(film_end) and film_end > 0 else 0.0
    out, total = [], 0.0
    for w in (rows if isinstance(rows, list) else [])[:20]:
        if not (isinstance(w, dict) and num(w.get("from")) and num(w.get("to")) and 0 < w["to"] - w["from"] <= STILL_WINDOW_MAX_S
                and isinstance(w.get("label"), str) and w["label"].strip()):
            continue
        if total + (w["to"] - w["from"]) > STILL_TOTAL_FRAC * dur:
            continue
        total += w["to"] - w["from"]
        out.append((float(w["from"]), float(w["to"])))
    if isinstance(cuts, list) and len(cuts) >= 2 and num(cuts[-2]) and num(film_end) and film_end > 0:
        start = max(float(cuts[-2]), film_end - end_card_max_s())
        if start < film_end:
            out.append((round(start, 3), float(film_end)))
    return out


def scan(mp4, exempt=()):
    def fail(error):
        return {"pass": False, "error": error, "runs": [], "outside": [], "exempt": [list(w) for w in exempt],
                "min_s": MIN_S, "noise_db": NOISE_DB}
    vids, film_end = probe(mp4)
    if len(vids) > 1:
        return fail(f"the render has {len(vids)} video streams, not one")
    got = vids[0] if vids else ""
    if got != CODEC:
        return fail(f"the render's video is {got or 'unreadable'}, not {CODEC}")
    last = last_frame(mp4)
    if film_end is None or last is None:
        return fail("the render's length or its last frame could not be read")
    try:
        runs = freezes(mp4)
    except ValueError as e:
        return fail(f"the scan could not be read: {e}")
    at, frame = last
    if film_end - at > min(frame, MAX_FRAME_S) + TAIL_SLACK_S:
        if runs and runs[-1][1] >= at:
            runs[-1] = (runs[-1][0], round(max(runs[-1][1], film_end), 3))
        else:
            runs.append((round(at, 3), round(film_end, 3)))
    bad = outside(runs, list(exempt))
    return {"pass": not bad, "runs": [list(r) for r in runs], "outside": [list(r) for r in bad],
            "exempt": [list(w) for w in exempt], "min_s": MIN_S, "noise_db": NOISE_DB}


def window(text):
    m = re.fullmatch(r"\s*([0-9.]+)\s*-\s*([0-9.]+)\s*", text)
    if not m or float(m.group(2)) <= float(m.group(1)):
        raise argparse.ArgumentTypeError("a window is <from>-<to> in seconds, from before to")
    return (float(m.group(1)), float(m.group(2)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mp4")
    ap.add_argument("--exempt", type=window, action="append", default=[])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    r = scan(a.mp4, a.exempt)
    print(json.dumps(r, indent=None if a.json else 1))
    sys.exit(0 if r["pass"] else 1)


if __name__ == "__main__":
    main()
