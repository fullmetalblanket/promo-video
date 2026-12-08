"""The end-card stinger: where the file is and where it sits in a film (house taste MU-5). Standard library.

The file, its sha256 and its two numbers are the brand pack's (pack.json end_card.sound: file, hold_s, lead_s,
sha256), read for the run's brand (packs.run_brand()). It is the one sound mark of the shared end card in every promo, the pack owner's
own original, which no agent may regenerate, edit, re-encode or swap. A file whose sha256 is not the pinned one is
refused.

The numbers are locked with the file: it starts lead_s ahead of the logo cut, and the end card holds hold_s past
the logo cut so all of the file plays (references/audio.md records why). The music bed fades beneath the logo reveal:
a BED_FADE_S fade beginning BED_FADE_LEAD_S ahead of the stinger, after which the bed makes no sound once
the stinger is 0.2 s in. The stinger plays at the level it was mixed at: no gain.

The file is read once, without following a link, and those same bytes are hashed and then handed to ffmpeg on its
standard input; the decoded sound comes back on its standard output. Nothing is written anywhere.
"""
import hashlib
import os
import stat
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import packs  # noqa: E402

MAX_BYTES = 4 * 1024 * 1024
BED_FADE_LEAD_S = 0.7
BED_FADE_S = 0.9
# the brand's close line starts this long past the logo cut, which is 1.80 s into the stinger: where the operator
# approved it on an earlier film; audio_check.py fails any line further than END_LINE_TOL_S from that spot, either
# way
END_LINE_AFTER_LOGO_S = 1.75
END_LINE_TOL_S = 0.05
# SW-10: item and background stay this long once the line naming the product (the line
# before the closing one) finishes speaking, then the bumper fades in as they fade to black: the logo cut comes at the name line's end
# plus NAME_HOLD_S. layout_onsets.py places it there; audio_check.py fails one more than NAME_HOLD_TOL_S off
NAME_HOLD_S = 1.0
NAME_HOLD_TOL_S = 0.1
SR = 48000


def sound(b=None):
    """The brand's end-card sound (pack.json end_card.sound; b is a loaded brand, this run's by default):
    {path, rel (as pack.json names it: what a film's records write), hold_s, lead_s, sha256}."""
    b = b or packs.run_brand()
    s = packs.need(b, "end_card")["sound"]
    return {"path": packs.pack_file(b, s["file"]), "rel": s["file"], "sha256": s["sha256"], "lead_s": s["lead_s"],
            "hold_s": s["hold_s"]}


def end_hold_s(b=None):
    """How long the end card stays past the logo cut, so all of the stinger plays."""
    return packs.need(b or packs.run_brand(), "end_card")["sound"]["hold_s"]


def lead_s(b=None):
    """How far ahead of the logo cut the stinger starts."""
    return packs.need(b or packs.run_brand(), "end_card")["sound"]["lead_s"]


def asset_bytes(file=None, sha=None, b=None):
    """A pinned house sound's bytes (the brand's stinger by default); exits when the file is missing, is a link or is
    not the operator's file."""
    if file is None:
        s = sound(b)
        file, sha = s["path"], s["sha256"]
    name = "assets/" + os.path.basename(file)
    try:
        fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        sys.exit(f"{name} cannot be read ({e.strerror}): it is the operator's own file, which nothing regenerates")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        sys.exit(f"refusing: {name} is not a regular file")
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(MAX_BYTES + 1)
    if hashlib.sha256(data).hexdigest() != sha:
        sys.exit(f"refusing: {name} is not the operator's file (sha256 differs); it is never edited or replaced")
    return data


def film_predates(film):
    """True for a film that looks scaffolded before the stinger and the stage kit version 2 rules: it has a src/stage-kit.js and
    that kit carries no KIT_VERSION. Used only by older_hint, for the wording of a message."""
    import safe_io
    kit = os.path.join(film, "src", "stage-kit.js")
    if not safe_io.exists(kit, film):
        return False
    data = safe_io.read_bytes(kit, film, 4 * 1024 * 1024)
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False  # not a kit this skill wrote: no reason to excuse the film from anything
    return b"export const KIT_VERSION = " not in data


OLDER_HINT = ('this looks like a film scaffolded before stage kit version 2 (its src/stage-kit.js has no KIT_VERSION line): '
              'to keep its own ending, the operator can add "older_film": true to the job file')


def older_hint(film):
    """OLDER_HINT for a film whose own stage kit has no version line, else "". Words for a message, nothing more: the
    one thing that makes a film an older film, in every mode, is the job file's `older_film: true`. No check is relaxed
    and no command changes because of anything in the film's folder, which step agents are able to edit."""
    try:
        return OLDER_HINT if film_predates(film) else ""
    except (SystemExit, OSError):
        return ""


END_CARD_OWN_S = 4.2  # the end card's own animation: the part of it every film has always had


def counted_length(cuts, b=None):
    """A film's length as the length cap counts it: its end, less the part of the end card that only holds the logo for
    the stinger (what lies between END_CARD_OWN_S and end_hold_s() past the logo cut). The hold grew from 4.2 s to
    6.95 s for every film, so those 2.75 s of logo count against the cap nowhere: this one function is the rule for
    the script step's allowance, check-plan, layout_onsets.py and the music take's length. An end card longer than the
    hold counts in full past it, and picture never hides in it."""
    if len(cuts) < 3:
        return float(cuts[-1]) if cuts else 0.0
    return float(cuts[-1]) - max(0.0, min(cuts[-1] - cuts[-2], end_hold_s(b)) - END_CARD_OWN_S)


def place(logo_cut, b=None):
    """(the stinger's start, the bed fade's start, the second the bed is silent from), in film seconds."""
    start = logo_cut - lead_s(b)
    fade = start - BED_FADE_LEAD_S
    return start, fade, fade + BED_FADE_S


def pcm(file=None, sha=None, b=None):
    """A pinned house sound (the brand's stinger by default) as 48 kHz stereo signed 16-bit little-endian samples
    (interleaved bytes)."""
    if file is None:
        s = sound(b)
        file, sha = s["path"], s["sha256"]
    r = subprocess.run(["ffmpeg", "-v", "error", "-f", "mp3", "-i", "pipe:0", "-ar", str(SR), "-ac", "2", "-f", "s16le", "pipe:1"],
                       input=asset_bytes(file, sha), capture_output=True)
    if r.returncode != 0 or not r.stdout:
        sys.exit(f"assets/{os.path.basename(file)} could not be decoded: " + r.stderr.decode("utf-8", "replace")[-300:])
    return r.stdout
