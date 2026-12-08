#!/usr/bin/env python3
"""One section of a rendered film as a short named clip for the operator to judge (RP-12). Standard library and ffmpeg.

Usage: python3 review_clip.py --film <film dir> --topic <topic> --name <name> --start <s> (--end <s> | --duration <s>)
         [--silent | --audio <file>] [--source <mp4>]

Cuts [start, end) of <film>/renders/video.mp4 (or --source, a render inside the output folder) into
<output folder>/review/<topic>/<name>.mp4, written through safe_io and never outside the job's review folder.
--silent drops the sound (the end-card reference clip for sound work); --audio lays a candidate sound over the
picture from the clip's first frame instead of the film's own audio (a .wav or .mp3; one clip per option, the option in
its name).
An existing clip is never overwritten: a new option gets a new name. Prints {"clip", "start_s", "seconds", "audio"}.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("review_clip.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

PART = re.compile(r"^[0-9A-Za-z][0-9A-Za-z ._-]{0,63}$")
AUDIO_DEMUXER = {".wav": "wav", ".mp3": "mp3"}
TAKEN = "is already there: give this clip a new --name (a review clip is never overwritten)"


def place(tmp, clip):
    """Put the finished `tmp` at `clip` only if nothing is there: a hard link fails on an existing name, so two runs
    with one name cannot overwrite each other."""
    try:
        os.link(tmp, clip)
    except FileExistsError:
        sys.exit(f"{clip} {TAKEN}")


def plan(film, topic, name, start, end=None, duration=None, silent=False, audio=None, source=None):
    """(clip path, review folder, source, seconds, audio mode), or exit with the reason. Opens nothing."""
    for label, v in (("--topic", topic), ("--name", name)):
        if not PART.match(v or "") or ".." in v or v.endswith((".", " ")):
            sys.exit(f"{label} must be 1-64 letters, digits, spaces, dots, hyphens or underscores, starting with a letter or digit")
    if (end is None) == (duration is None):
        sys.exit("give exactly one of --end and --duration")
    if silent and audio:
        sys.exit("give at most one of --silent and --audio")
    if not all(math.isfinite(v) for v in (start, end, duration) if v is not None):
        sys.exit("--start, --end and --duration must be finite numbers of seconds")
    seconds = duration if end is None else end - start
    if start < 0 or seconds <= 0:
        sys.exit("the range must start at 0 or later and be longer than 0 s")
    if audio and os.path.splitext(audio)[1].lower() not in AUDIO_DEMUXER:
        sys.exit("--audio must be a .wav or .mp3 file")
    film = os.path.abspath(film)
    review = os.path.join(safe_io.top_of(film), "review")
    stem = name[:-4] if name.lower().endswith(".mp4") else name
    clip = os.path.join(review, topic, stem + ".mp4")
    return clip, review, source or os.path.join(film, "renders", "video.mp4"), round(seconds, 3), "silent" if silent else "candidate" if audio else "film"


def argv(src, out, start, seconds, mode, audio=None):
    # each input's demuxer and protocol are pinned, so a file cannot choose its own
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-f", "mov",
           "-protocol_whitelist", "file", "-i", src]
    if mode == "candidate":
        cmd += ["-f", AUDIO_DEMUXER[os.path.splitext(audio)[1].lower()], "-protocol_whitelist", "file", "-i", audio,
                "-map", "0:v:0", "-map", "1:a:0", "-shortest"]
    cmd += ["-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p"]
    cmd += ["-an"] if mode == "silent" else ["-c:a", "aac", "-b:a", "192k"]
    return cmd + ["-movflags", "+faststart", "-f", "mp4", out]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--topic", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--start", type=float, required=True)
    ap.add_argument("--end", type=float)
    ap.add_argument("--duration", type=float)
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--audio")
    ap.add_argument("--source")
    a = ap.parse_args()
    clip, review, src, seconds, mode = plan(a.film, a.topic, a.name, a.start, a.end, a.duration, a.silent, a.audio, a.source)
    out = safe_io.top_of(os.path.abspath(a.film))
    if safe_io.exists(clip, review):
        sys.exit(f"{clip} {TAKEN}")
    src = safe_io.check_input(src, out)
    audio = safe_io.src_input(a.audio, a.film) if a.audio else None
    tmp = safe_io.fresh_temp(clip, review)
    try:
        subprocess.run(argv(src, tmp, a.start, seconds, mode, audio), check=True)
        place(tmp, clip)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    print(json.dumps({"clip": clip, "start_s": a.start, "seconds": seconds, "audio": mode}))


if __name__ == "__main__":
    main()
