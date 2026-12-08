#!/usr/bin/env python3
"""Make media viewable and measurable before deciding reuse / recreate / footage.

For each input file it prints size facts and, where useful, writes a preview the
Read tool can open:
  images  -> pixel size; transparent images are also flattened onto a mid-grey
             card (a white logo is invisible on a white viewer)
  videos  -> duration and size, plus 3 frames (10%, 50%, 90%) as JPGs
  svg/pdf -> a PNG thumbnail via macOS Quick Look when available
Previews go to --out-dir (use <output>/sources/previews), which write_guard.py
keeps outside every input's and --root's project or under its top-level
promo-brief/. Local
only; source files are never modified; an existing preview is kept unless
--overwrite is passed. Uses sips / ffmpeg / ffprobe / qlmanage when present.

Usage: python3 preview_media.py <file> [<file> ...] --out-dir <output>/sources/previews [--root PROJECT] [--overwrite]
       python3 preview_media.py --clips-index <output>/capture/clips/clips.json --out-dir <output>/sources/previews --job <job>

--clips-index takes fresh frames of every clip stage_assets.py --clips staged and writes each clip's frame paths into
its `frames` list in that index. The index must be the job's own <output_dir>/capture/clips/clips.json and the frames
go under the job's output_dir (both compared after resolving links above the output folder; a link below it is
refused), both written through write_guard.py. A staged file is a clip when its first bytes say so (clip_ext), whatever
its name. Clip decoding is limited to CLIP_CODECS and the whole pass to CLIPS_BUDGET_S. A clip that yields no frames keeps an empty list; a missing index is not an error.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("preview_media.py")

sys.dont_write_bytecode = True  # keep the skill folder free of __pycache__
from write_guard import check_out_for, copy_file, makedirs, prepare, write_file  # noqa: E402

IMG = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".heic", ".tif", ".tiff"}
VID = {".mp4", ".mov", ".webm", ".m4v"}


TIMEOUT = 120  # seconds per ffmpeg, ffprobe, sips or qlmanage call: a hostile file cannot hang a run
CLIP_EXT = (".mp4", ".mov", ".m4v")
# what ffmpeg may decode in a demo clip: the video codecs these containers carry in practice, and the audio codecs
# beside them (ffmpeg opens a decoder to probe each stream, so an audio codec left out would fail the whole clip)
CLIP_CODECS = "h264,hevc,mpeg4,vp9,av1,prores,mjpeg,aac,mp3,mp3float,alac,ac3,eac3,opus,pcm_s16le,pcm_s24le"
CLIPS_BUDGET_S = 90  # the whole --clips-index pass: a step agent's shell cuts a command off at 120 s


def clip_ext(head):
    """The clip format a file's first bytes show, as one of CLIP_EXT, or None. A demo's media URL often has no file
    ending (products/<id>/media/video/primary-<id>), so a clip is known by its bytes, never by its name: an ISO
    base media file (an `ftyp` box) is .mov for a QuickTime brand, .m4v for an M4V brand and .mp4 otherwise, and a
    QuickTime file that opens on a moov, mdat, wide, free or skip atom is .mov."""
    if not isinstance(head, (bytes, bytearray)) or len(head) < 12:
        return None
    box, brand = bytes(head[4:8]), bytes(head[8:12])
    if box == b"ftyp":
        return ".mov" if brand == b"qt  " else ".m4v" if brand in (b"M4V ", b"M4VH", b"M4VP") else ".mp4"
    return ".mov" if box in (b"moov", b"mdat", b"wide", b"free", b"skip") else None


def sniffed_clip(path):
    """True when the file at `path` (a regular file, not a link) starts like a clip clip_ext() knows."""
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    with open(path, "rb") as fh:
        return clip_ext(fh.read(16)) is not None


def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT).stdout
    except subprocess.TimeoutExpired:
        return ""


def pinned_demuxer(path):
    """The ffmpeg demuxer for a file's extension, so a file cannot choose its own demuxer or protocol."""
    ext = os.path.splitext(path)[1].lower()
    return {".png": "png_pipe", ".webp": "webp_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe"}.get(ext, "mov")


def slug(path):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", "-".join(path.strip("/").split("/")[-2:]))


def image(path, out):
    facts, prev = "", None
    if shutil.which("sips"):
        o = run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", "-g", "hasAlpha", path])
        w = re.search(r"pixelWidth:\s*(\d+)", o)
        h = re.search(r"pixelHeight:\s*(\d+)", o)
        alpha = "hasAlpha: yes" in o
        facts = f"{w.group(1)}x{h.group(1)}" if w and h else "size unknown"
        if alpha:
            facts += ", transparent"
            if shutil.which("ffmpeg"):
                prev = os.path.join(out, slug(path) + ".on-grey.png")
                subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=0x777777:s=16x16",
                                "-f", pinned_demuxer(path), "-protocol_whitelist", "file", "-i", path, "-filter_complex",
                                "[0][1]scale2ref[bg][im];[bg][im]overlay=format=auto", "-frames:v", "1", prev],
                               capture_output=True, timeout=TIMEOUT)
                if not os.path.exists(prev):
                    prev = None
    return facts, prev


def video(path, out, codecs=None, deadline=None):
    """Duration and size facts plus three frames. `codecs` (clips mode) limits the decoders ffmpeg may open. Each call
    gets TIMEOUT seconds, or what is left before `deadline` (time.monotonic seconds) when that is less; a call that
    times out, or would start after the deadline, is left out."""
    if not shutil.which("ffprobe"):
        return "ffprobe not installed", None
    allow = ["-codec_whitelist", codecs] if codecs else []

    def call(cmd, **kw):
        left = TIMEOUT if deadline is None else min(TIMEOUT, deadline - time.monotonic())
        if left <= 0:
            return None
        try:
            return subprocess.run(cmd, capture_output=True, timeout=left, **kw)
        except subprocess.TimeoutExpired:
            return None

    r = call(["ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", *allow, "-show_entries",
              "format=duration:stream=width,height", "-of", "default=nw=1", path], text=True)
    o = r.stdout if r else ""
    dur = float((re.search(r"duration=([\d.]+)", o) or [0, 0])[1] or 0)
    w = re.search(r"width=(\d+)", o)
    h = re.search(r"height=(\d+)", o)
    facts = f"{dur:.1f}s" + (f", {w.group(1)}x{h.group(1)}" if w and h else "")
    frames = []
    if shutil.which("ffmpeg") and dur:
        for pct in (0.1, 0.5, 0.9):
            f = os.path.join(out, f"{slug(path)}.{int(pct * 100)}pct.jpg")
            done = call(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{dur * pct:.2f}", "-f", "mov", "-protocol_whitelist",
                         "file", *allow, "-i", path, "-frames:v", "1", "-vf", "scale=640:-2", f])
            if done and os.path.exists(f):
                frames.append(f)
    return facts, ", ".join(frames) or None


def thumb(path, out):
    if not shutil.which("qlmanage"):
        return "", None
    subprocess.run(["qlmanage", "-t", "-s", "800", "-o", out, path], capture_output=True, timeout=TIMEOUT)
    p = os.path.join(out, os.path.basename(path) + ".png")
    return "", p if os.path.exists(p) else None


def clip_frames(index, out, out_dir):
    """Fresh frames for every staged clip in the job's clips index, listed back into it. A frame file left by an
    earlier run (or a link in its place) is removed and made again, never listed as it was. No ffmpeg call starts
    or runs past CLIPS_BUDGET_S from the start of the pass; the clips it did not reach keep an empty frames list."""
    cdir = os.path.dirname(index)
    try:
        with open(index, encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("staged"), list):
        data = {"staged": [], "skipped": data.get("skipped", []) if isinstance(data, dict) else []}
    deadline, made = time.monotonic() + CLIPS_BUDGET_S, 0
    for c in data["staged"]:
        if isinstance(c, dict):
            c["frames"] = []
    for c in data["staged"]:
        if not isinstance(c, dict):
            continue
        f = c.get("file")
        if deadline - time.monotonic() < 1 or not (isinstance(f, str) and os.path.dirname(f) == cdir and sniffed_clip(f)):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            _, prev = video(f, tmp, codecs=CLIP_CODECS, deadline=deadline)
            for p in (prev.split(", ") if prev else []):
                dst = os.path.join(out_dir, os.path.basename(p))
                if os.path.isdir(dst) and not os.path.islink(dst):
                    continue
                makedirs(out_dir, out)
                if os.path.lexists(dst):
                    os.unlink(dst)
                copy_file(p, dst, out, False)
                c["frames"].append(dst)
        made += len(c["frames"])
        # after every clip, so a run that is cut off keeps the frames it listed
        write_file(index, json.dumps(data, indent=1), out, True)
    write_file(index, json.dumps(data, indent=1), out, True)
    print(json.dumps({"clips": index, "staged": len(data["staged"]), "frames": made}))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--clips-index", help="clips.json from stage_assets.py --clips: frames for each staged clip, listed back into it")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--root", action="append", default=[], help="project root to protect (inputs' projects are always protected)")
    ap.add_argument("--job", help="the job file: a folder inside its output_dir is accepted even inside the project")
    ap.add_argument("--overwrite", action="store_true", help="replace previews from an earlier run")
    a = ap.parse_args()
    if a.clips_index:
        if not a.job:
            ap.error("--clips-index needs --job")
        with open(a.job, encoding="utf-8") as fh:
            out = os.path.realpath(os.path.expanduser(json.load(fh)["output_dir"]))
        index = os.path.join(out, "capture", "clips", "clips.json")
        if os.path.realpath(a.clips_index) != index:
            sys.exit(f"refusing {a.clips_index}: --clips-index must be the job's own {index}, reached through no symlink below "
                     "the output folder")
        out_dir = os.path.realpath(a.out_dir)
        if not (out_dir + os.sep).startswith(out + os.sep):
            sys.exit(f"refusing to write to {a.out_dir}: clip frames go under the job's output_dir")
        if not os.path.isfile(index):
            print(f"{index}\tmissing: no clips were staged")
            return
        clip_frames(index, out, out_dir)
        return
    if not a.files:
        ap.error("name at least one file, or pass --clips-index")
    out_dir, gitignores = check_out_for(a.out_dir, a.root + [f for f in a.files if os.path.exists(f)], a.job)
    if any(os.path.isfile(f) for f in a.files):
        prepare(gitignores)
        makedirs(out_dir, out_dir)
    for f in a.files:
        ext = os.path.splitext(f)[1].lower()
        if not os.path.isfile(f):
            print(f"{f}\tmissing")
            continue
        # render into a scratch folder, then move only new (or --overwrite) previews into out_dir
        with tempfile.TemporaryDirectory() as tmp:
            if ext in IMG:
                facts, prev = image(f, tmp)
            elif ext in VID:
                facts, prev = video(f, tmp)
            elif ext in {".svg", ".pdf", ".key", ".pptx", ".docx"}:
                facts, prev = thumb(f, tmp)
            else:
                facts, prev = "", None
            kept = []
            for p in (prev.split(", ") if prev else []):
                dst = os.path.join(out_dir, os.path.basename(p))
                if os.path.lexists(dst) and not a.overwrite:
                    kept.append(dst + " (existing, kept; --overwrite replaces it)")
                    continue
                copy_file(p, dst, out_dir, a.overwrite)
                kept.append(dst)
        kb = round(os.path.getsize(f) / 1024)
        print(f"{f}\t{facts}{', ' if facts else ''}{kb} KB" + (f"\tpreview: {', '.join(kept)}" if kept else ""))


if __name__ == "__main__":
    main()
