#!/usr/bin/env python3
"""verify-web.py - verification, master.m3u8 and manifest.json for one film.

Called by encode-web.sh:
    python3 -I verify-web.py <source> <out_dir> <slug> <orientation> <tmp_dir>

It measures every output, writes hls/master.m3u8 from the measured numbers, runs the
correctness and quality checks, writes <out_dir>/manifest.json and exits 1 if any check
failed. Standard library only. All temp files go to <tmp_dir>.
"""
import array
import json
import math
import os
import re
import struct
import subprocess
import sys

FFMPEG = os.environ.get("FFMPEG", "/opt/homebrew/bin/ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "/opt/homebrew/bin/ffprobe")
VMAF_TARGETS = {"1080": 93.0, "720": 90.0}
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("verify-web.py")
# Test mode only: CI's apt ffmpeg has no libvmaf, so the encode-to-publish test sets this to run every other check. The
# manifest then says vmafSkipped and promo.py publish-stage refuses it unless the same switch is set; a headless host can never use it.
NO_VMAF = os.environ.get("PROMOSKILL_TEST_NO_VMAF") == "1"
if NO_VMAF and skill_env.headless():
    raise SystemExit("PROMOSKILL_TEST_NO_VMAF is for the test suite only; a headless host always measures VMAF")
DURATION_TOLERANCE = 0.05
AAC_FRAME = 1024 / 48000.0

SRC, OUT, SLUG, ORIENT, TMP = sys.argv[1:6]
HLS = os.path.join(OUT, "hls")
SETTINGS = json.load(open(os.path.join(TMP, "settings.json")))
CHECKS = []


def log(msg):
    print("verify-web: " + msg, file=sys.stderr, flush=True)


def check(name, ok, detail):
    CHECKS.append({"name": name, "pass": bool(ok), "detail": detail})
    log(("PASS " if ok else "FAIL ") + name + " - " + str(detail))


def run(cmd, cwd=None):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")


def ffprobe_json(path, entries, extra=()):
    rc, out, err = run([FFPROBE, "-v", "error", *extra, "-show_entries", entries, "-of", "json", path])
    if rc != 0:
        raise SystemExit("ffprobe failed on %s: %s" % (path, err))
    return json.loads(out)


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def streams_of(path):
    d = ffprobe_json(
        path,
        "stream=index,codec_type,codec_name,profile,level,width,height,pix_fmt,r_frame_rate,"
        "avg_frame_rate,start_time,duration,bit_rate,sample_rate,channels,channel_layout,nb_frames,"
        "color_range,color_space,color_transfer,color_primaries:format=duration,start_time,size,bit_rate",
    )
    return d.get("streams", []), d.get("format", {})


def packets_of(path, sel):
    d = ffprobe_json(path, "packet=pts_time,dts_time,duration_time,size,flags", ("-select_streams", sel))
    res = []
    for p in d.get("packets", []):
        res.append({
            "pts": fnum(p.get("pts_time")),
            "dts": fnum(p.get("dts_time")),
            "dur": fnum(p.get("duration_time")) or 0.0,
            "size": int(p.get("size", 0)),
            "key": "K" in p.get("flags", ""),
            "discard": "D" in p.get("flags", ""),
        })
    return res


def r3(x):
    return None if x is None else round(x, 3)


def r6(x):
    return None if x is None else round(x, 6)


def top_level_atoms(path):
    atoms = []
    size_total = os.path.getsize(path)
    with open(path, "rb") as f:
        pos = 0
        while pos < size_total:
            f.seek(pos)
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            size, typ = struct.unpack(">I4s", hdr)
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
            elif size == 0:
                size = size_total - pos
            atoms.append({"type": typ.decode("latin1"), "offset": pos, "size": size})
            if size < 8:
                break
            pos += size
    return atoms


def avc_codec_string(mp4_path):
    """avc1.PPCCLL from the avcC box (profile_idc, constraint flags, level_idc)."""
    data = open(mp4_path, "rb").read(4 * 1024 * 1024)
    i = data.find(b"avcC")
    if i < 0:
        return None
    return "avc1.%02x%02x%02x" % (data[i + 5], data[i + 6], data[i + 7])


def keyframe_report(pkts, start, duration, interval=2.0):
    keys = sorted(p["pts"] - start for p in pkts if p["key"])
    expected = [i * interval for i in range(int(math.ceil(duration / interval - 1e-6)))]
    max_err = max((abs(a - b) for a, b in zip(keys, expected)), default=None)
    ok = len(keys) == len(expected) and max_err is not None and max_err < 0.002
    return ok, {"keyframes": len(keys), "expected": len(expected), "maxErrorSeconds": r6(max_err)}


def stream_span(pkts):
    """Duration of a stream from its packets: last presentation end minus first pts."""
    vis = [p for p in pkts if p["pts"] is not None]
    first = min(p["pts"] for p in vis)
    last_end = max(p["pts"] + p["dur"] for p in vis)
    return first, last_end - first


def peak_window_bps(pkt_lists, window=1.0):
    buckets = {}
    for pk in pkt_lists:
        for p in pk:
            t = p["dts"] if p["dts"] is not None else p["pts"]
            b = int(math.floor(max(t, 0.0) / window))
            buckets[b] = buckets.get(b, 0) + p["size"]
    if not buckets:
        return None
    last = max(buckets)
    # ignore the final partial window
    vals = [v for k, v in buckets.items() if k < last] or list(buckets.values())
    return int(max(vals) * 8 / window)


def vmaf(dist, name, src_w, src_h, src_frames):
    if NO_VMAF:
        check("vmaf skipped %s" % name, True, "test mode (PROMOSKILL_TEST_NO_VMAF=1): this ffmpeg has no libvmaf")
        return {"vmafMean": None, "skipped": True}
    logp = os.path.join(TMP, "vmaf-%s.json" % name)
    threads = str(max(2, (os.cpu_count() or 4)))
    graph = (
        "[0:v:0]setpts=PTS-STARTPTS,scale=%d:%d:flags=bicubic,format=yuv420p[d];"
        "[1:v:0]setpts=PTS-STARTPTS,format=yuv420p[r];"
        "[d][r]libvmaf=log_fmt=json:log_path=%s:n_threads=%s:feature='name=psnr|name=float_ssim'"
        % (src_w, src_h, os.path.basename(logp), threads)
    )
    rc, _, err = run([FFMPEG, "-hide_banner", "-v", "error", "-i", dist, "-i", SRC, "-lavfi", graph, "-f", "null", "-"], cwd=TMP)
    if rc != 0 or not os.path.exists(logp):
        raise SystemExit("VMAF run failed for %s: %s" % (name, err))
    d = json.load(open(logp))
    frames = d["frames"]
    v = sorted(f["metrics"]["vmaf"] for f in frames)

    def pct(p):
        return v[min(len(v) - 1, max(0, int(math.ceil(p / 100.0 * len(v))) - 1))]

    def mean_of(key):
        xs = [f["metrics"][key] for f in frames if key in f["metrics"]]
        return round(sum(xs) / len(xs), 4) if xs else None

    res = {
        "model": d.get("pooled_metrics") and "vmaf (libvmaf built-in default, vmaf_v0.6.1)",
        "framesCompared": len(frames),
        "sourceFrames": src_frames,
        "vmafMean": round(sum(v) / len(v), 3),
        "vmafHarmonicMean": round(len(v) / sum(1.0 / (x + 1.0) for x in v) - 1.0, 3),
        "vmafP1": round(pct(1), 3),
        "vmafP5": round(pct(5), 3),
        "vmafMin": round(v[0], 3),
        "psnrYMean": mean_of("psnr_y"),
        "ssimMean": mean_of("float_ssim"),
        "upscaledWith": "bicubic to %dx%d" % (src_w, src_h),
    }
    check("vmaf frame pairing %s" % name, len(frames) == src_frames, "%d compared, source has %d" % (len(frames), src_frames))
    return res


def audio_onset(path, maps):
    """Time of the first audible sample on the file's own timeline (None if silent)."""
    # -copyts keeps the file's own timestamps (ffmpeg otherwise rebases the input to 0),
    # and first_pts=0 pads from time 0 to the first audio packet.
    rc, out, err = run([FFMPEG, "-hide_banner", "-v", "error", "-copyts", "-i", path, *maps, "-t", "30",
                        "-af", "aresample=async=0:first_pts=0", "-ac", "1", "-ar", "48000", "-f", "s16le", "-"])
    if rc != 0:
        raise SystemExit("audio decode failed for %s: %s" % (path, err))
    a = array.array("h")
    a.frombytes(out[: len(out) // 2 * 2])
    if sys.byteorder != "little":
        a.byteswap()
    for i, s in enumerate(a):
        if s > 256 or s < -256:
            return i / 48000.0
    return None


def parse_media_playlist(path):
    info = {"map": None, "segments": [], "endlist": False, "vod": False, "target": None, "version": None}
    dur = None
    for line in open(path).read().splitlines():
        line = line.strip()
        if line.startswith("#EXT-X-MAP:"):
            info["map"] = re.search(r'URI="([^"]+)"', line).group(1)
        elif line.startswith("#EXTINF:"):
            dur = float(line[8:].split(",")[0])
        elif line == "#EXT-X-ENDLIST":
            info["endlist"] = True
        elif line.startswith("#EXT-X-PLAYLIST-TYPE:"):
            info["vod"] = line.endswith("VOD")
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            info["target"] = int(line.split(":")[1])
        elif line.startswith("#EXT-X-VERSION:"):
            info["version"] = int(line.split(":")[1])
        elif line and not line.startswith("#"):
            info["segments"].append({"uri": line, "duration": dur})
            dur = None
    return info


def playlist_uris(path):
    uris = []
    for line in open(path).read().splitlines():
        line = line.strip()
        uris += re.findall(r'URI="([^"]+)"', line)
        if line and not line.startswith("#"):
            uris.append(line)
    return uris


# ------------------------------------------------------------------ source
src_streams, src_format = streams_of(SRC)
sv = next(s for s in src_streams if s["codec_type"] == "video")
sa = next((s for s in src_streams if s["codec_type"] == "audio"), None)
src_vpk = packets_of(SRC, "v:0")
src_frames = len(src_vpk)
num, den = sv["r_frame_rate"].split("/")
FPS = float(num) / float(den)
SRC_DUR = fnum(sv.get("duration")) or fnum(src_format.get("duration"))
SRC_W, SRC_H = int(sv["width"]), int(sv["height"])
source = {
    "path": SRC,
    "sizeBytes": os.path.getsize(SRC),
    "containerDurationSeconds": r6(fnum(src_format.get("duration"))),
    "videoDurationSeconds": r6(SRC_DUR),
    "videoFrames": src_frames,
    "width": SRC_W,
    "height": SRC_H,
    "frameRate": sv["r_frame_rate"],
    "avgFrameRate": sv.get("avg_frame_rate"),
    "videoCodec": sv.get("codec_name"),
    "videoProfile": sv.get("profile"),
    "pixFmt": sv.get("pix_fmt"),
    "videoBitRate": int(sv["bit_rate"]) if sv.get("bit_rate") else None,
    "colorSpace": sv.get("color_space"),
    "colorPrimaries": sv.get("color_primaries"),
    "colorTransfer": sv.get("color_transfer"),
    "colorRange": sv.get("color_range"),
    "hasAudio": sa is not None,
    "audioCodec": sa.get("codec_name") if sa else None,
    "audioSampleRate": int(sa["sample_rate"]) if sa else None,
    "audioChannels": sa.get("channels") if sa else None,
    "audioDurationSeconds": r6(fnum(sa.get("duration"))) if sa else None,
    "audioBitRate": int(sa["bit_rate"]) if sa and sa.get("bit_rate") else None,
}
log("source %dx%d %s fps, %d frames, %.6fs" % (SRC_W, SRC_H, sv["r_frame_rate"], src_frames, SRC_DUR))


def video_props_ok(name, v, rung):
    want = SETTINGS["rungs"][rung]
    ok = (
        v.get("codec_name") == "h264" and v.get("profile") == "High" and v.get("pix_fmt") == "yuv420p"
        and int(v["width"]) == want["width"] and int(v["height"]) == want["height"]
        and v.get("color_space") == "bt709" and v.get("color_primaries") == "bt709"
        and v.get("color_transfer") == "bt709" and v.get("color_range") == "tv"
        and v.get("r_frame_rate") == sv["r_frame_rate"]
    )
    check("video format %s" % name, ok, "%s %s %s %sx%s level %s fps %s colour %s/%s/%s/%s" % (
        v.get("codec_name"), v.get("profile"), v.get("pix_fmt"), v.get("width"), v.get("height"), v.get("level"),
        v.get("r_frame_rate"), v.get("color_space"), v.get("color_primaries"), v.get("color_transfer"), v.get("color_range")))


def audio_props_ok(name, a, kbps):
    ok = (a.get("codec_name") == "aac" and a.get("profile") == "LC" and int(a.get("sample_rate", 0)) == 48000
          and int(a.get("channels", 0)) == 2 and abs(kbps - SETTINGS["audioKbps"]) <= SETTINGS["audioKbps"] * 0.1)
    check("audio format %s" % name, ok, "%s %s %s Hz %s ch %.1f kbps (elementary stream)" % (
        a.get("codec_name"), a.get("profile"), a.get("sample_rate"), a.get("channels"), kbps))


def cfr_ok(name, pkts):
    pts = sorted(p["pts"] for p in pkts)
    deltas = [b - a for a, b in zip(pts, pts[1:])]
    worst = max(abs(d - 1.0 / FPS) for d in deltas)
    check("constant frame rate %s" % name, worst < 0.0015 and len(pkts) == src_frames,
          "%d frames (source %d), max frame interval error %.6fs" % (len(pkts), src_frames, worst))


def duration_ok(name, value):
    delta = value - SRC_DUR
    check("duration %s" % name, abs(delta) <= DURATION_TOLERANCE, "%.6fs vs source %.6fs (delta %+.6fs)" % (value, SRC_DUR, delta))
    return r6(delta)


# ------------------------------------------------------------------ progressive files
progressive = {}
onsets = {}
for rung in ("1080", "720"):
    rel = "%s-%s.mp4" % (SLUG, rung)
    path = os.path.join(OUT, rel)
    log("progressive " + rel)
    st, fm = streams_of(path)
    v = next(s for s in st if s["codec_type"] == "video")
    a = next(s for s in st if s["codec_type"] == "audio")
    vpk, apk = packets_of(path, "v:0"), packets_of(path, "a:0")
    size = os.path.getsize(path)
    cdur = fnum(fm["duration"])
    vstart, vspan = stream_span(vpk)
    apk_vis = [p for p in apk if not p["discard"]]
    astart, aspan = stream_span(apk_vis)
    a_kbps = sum(p["size"] for p in apk) * 8 / fnum(a["duration"]) / 1000.0

    atoms = top_level_atoms(path)
    order = [x["type"] for x in atoms]
    fast = "moov" in order and "mdat" in order and order.index("moov") < order.index("mdat")
    check("faststart %s" % rel, fast, "top-level atoms: " + " ".join("%s@%d" % (x["type"], x["offset"]) for x in atoms))

    video_props_ok(rel, v, rung)
    audio_props_ok(rel, a, a_kbps)
    cfr_ok(rel, vpk)
    kok, kdet = keyframe_report(vpk, fnum(v["start_time"]), fnum(v["duration"]))
    check("keyframe cadence %s" % rel, kok, kdet)
    check("stream start offsets %s" % rel, abs(fnum(v["start_time"]) - fnum(a["start_time"])) < 0.0005,
          "video start_time %s, audio start_time %s" % (v["start_time"], a["start_time"]))
    deltas = {
        "container": duration_ok(rel + " container", cdur),
        "video": duration_ok(rel + " video stream", fnum(v["duration"])),
        "audio": duration_ok(rel + " audio stream", fnum(a["duration"])),
    }
    onset = audio_onset(path, ["-map", "0:a:0"])
    onsets[rel] = None if onset is None else onset - fnum(v["start_time"])
    q = vmaf(path, "progressive-" + rung, SRC_W, SRC_H, src_frames)
    if rung in VMAF_TARGETS and q["vmafMean"] is not None:
        check("vmaf target %s" % rel, q["vmafMean"] >= VMAF_TARGETS[rung], "mean %.3f, target >= %.1f" % (q["vmafMean"], VMAF_TARGETS[rung]))
    progressive[rung] = {
        "file": rel,
        "width": int(v["width"]), "height": int(v["height"]),
        "sizeBytes": size,
        "containerDurationSeconds": r6(cdur),
        "videoStreamDurationSeconds": r6(fnum(v["duration"])),
        "audioStreamDurationSeconds": r6(fnum(a["duration"])),
        "videoPacketSpanSeconds": r6(vspan),
        "audioPacketSpanSeconds": r6(aspan),
        "durationDeltaVsSourceSeconds": deltas,
        "videoStartTime": r6(fnum(v["start_time"])), "audioStartTime": r6(fnum(a["start_time"])),
        "avgBitrateBps": int(size * 8 / cdur),
        "peakBitrateBps": peak_window_bps([vpk, apk]),
        "peakBitrateDefinition": "largest 1 second window of video plus audio packet bytes",
        "videoAvgBitrateBps": int(sum(p["size"] for p in vpk) * 8 / fnum(v["duration"])),
        "audioAvgBitrateBps": int(a_kbps * 1000),
        "codecs": "%s,mp4a.40.2" % avc_codec_string(path),
        "videoProfile": v.get("profile"), "videoLevel": v.get("level"), "pixFmt": v.get("pix_fmt"),
        "frameRate": v.get("r_frame_rate"), "videoFrames": len(vpk),
        "audioCodec": "AAC-LC", "audioSampleRate": int(a["sample_rate"]), "audioChannels": a["channels"],
        "faststart": fast, "topLevelAtoms": order,
        "keyframes": kdet,
        "quality": q,
        "encode": SETTINGS["rungs"][rung],
    }

# ------------------------------------------------------------------ HLS renditions
RENDITIONS = [("v1080", "1080"), ("v720", "720"), ("v480", "480"), ("audio", None)]
hls = {}
seg_checked = 0
seg_missing = []
for rname, rung in RENDITIONS:
    rdir = os.path.join(HLS, rname)
    plist = os.path.join(rdir, "index.m3u8")
    log("hls rendition " + rname)
    info = parse_media_playlist(plist)
    is_video = rung is not None
    sel = "v:0" if is_video else "a:0"
    st, fm = streams_of(plist)
    s0 = next(s for s in st if s["codec_type"] == ("video" if is_video else "audio"))
    pk = packets_of(plist, sel)
    start = fnum(s0["start_time"])
    first, span = stream_span(pk)
    total_extinf = sum(s["duration"] for s in info["segments"])

    # existence and size of the init file and every segment
    refs = [info["map"]] + [s["uri"] for s in info["segments"]]
    for u in refs:
        seg_checked += 1
        p = os.path.join(rdir, u)
        if not (os.path.isfile(p) and os.path.getsize(p) > 0):
            seg_missing.append("%s/%s" % (rname, u))
    seg_bytes = [os.path.getsize(os.path.join(rdir, s["uri"])) for s in info["segments"]]
    init_bytes = os.path.getsize(os.path.join(rdir, info["map"]))
    total_bytes = sum(seg_bytes) + init_bytes
    seg_rates = [b * 8 / s["duration"] for b, s in zip(seg_bytes, info["segments"])]
    # the last segment is short, so leave it out of the peak unless it is the only one
    peak = max(seg_rates[:-1]) if len(seg_rates) > 1 else seg_rates[0]
    avg = sum(seg_bytes) * 8 / total_extinf

    check("playlist shape %s" % rname, info["endlist"] and info["vod"] and info["map"] == "init.mp4" and info["target"] == 4,
          "ENDLIST=%s VOD=%s MAP=%s TARGETDURATION=%s VERSION=%s segments=%d" % (
              info["endlist"], info["vod"], info["map"], info["target"], info["version"], len(info["segments"])))
    durs = [s["duration"] for s in info["segments"]]
    tol = 0.0005 if is_video else AAC_FRAME + 0.0005
    body_ok = all(abs(d - 4.0) <= tol for d in durs[:-1]) and 0 < durs[-1] <= 4.0 + tol
    check("segment durations %s" % rname, body_ok, "%d segments, all but the last within %.4fs of 4s (min %.6f max %.6f), last %.6fs" % (
        len(durs), tol, min(durs[:-1]) if len(durs) > 1 else durs[0], max(durs[:-1]) if len(durs) > 1 else durs[0], durs[-1]))
    d_pl = duration_ok("hls/%s playlist (sum of EXTINF)" % rname, total_extinf)
    d_ct = duration_ok("hls/%s container (ffprobe)" % rname, fnum(fm["duration"]))
    d_st = duration_ok("hls/%s stream (packet span)" % rname, span)

    # every segment must start on a keyframe at its playlist start time
    t = 0.0
    bad = []
    for idx, s in enumerate(info["segments"]):
        joined = os.path.join(TMP, "segcheck.mp4")
        with open(joined, "wb") as o:
            o.write(open(os.path.join(rdir, info["map"]), "rb").read())
            o.write(open(os.path.join(rdir, s["uri"]), "rb").read())
        sp = packets_of(joined, sel)
        if not sp:
            bad.append("%s empty" % s["uri"])
        else:
            p0 = sp[0]
            first_pts = min(p["pts"] for p in sp)
            if not p0["key"]:
                bad.append("%s first packet is not a keyframe" % s["uri"])
            if abs((first_pts - start) - t) > (0.002 if is_video else AAC_FRAME + 0.002):
                bad.append("%s starts at %.6f, playlist says %.6f" % (s["uri"], first_pts - start, t))
        t += s["duration"]
    check("segments start on a keyframe %s" % rname, not bad, "%d segments checked" % len(info["segments"]) if not bad else "; ".join(bad[:5]))

    rc, _, err = run([FFMPEG, "-hide_banner", "-v", "error", "-i", plist, "-map", "0", "-f", "null", "-"])
    check("full decode hls/%s/index.m3u8" % rname, rc == 0 and not err.strip(), "exit %d, %d error lines" % (rc, len(err.strip().splitlines())))

    entry = {
        "playlist": "hls/%s/index.m3u8" % rname,
        "init": "hls/%s/%s" % (rname, info["map"]),
        "segmentCount": len(info["segments"]),
        "sizeBytes": total_bytes,
        "initBytes": init_bytes,
        "playlistDurationSeconds": r6(total_extinf),
        "containerDurationSeconds": r6(fnum(fm["duration"])),
        "streamPacketSpanSeconds": r6(span),
        "durationDeltaVsSourceSeconds": {"playlist": d_pl, "container": d_ct, "stream": d_st},
        "startTime": r6(start),
        "avgBitrateBps": int(avg),
        "peakBitrateBps": int(peak),
        "peakBitrateDefinition": "largest full segment, bytes x 8 / EXTINF",
        "segmentDurations": {"first": r6(durs[0]), "last": r6(durs[-1]), "min": r6(min(durs)), "max": r6(max(durs))},
    }
    if is_video:
        video_props_ok("hls/" + rname, s0, rung)
        cfr_ok("hls/" + rname, pk)
        kok, kdet = keyframe_report(pk, start, span)
        check("keyframe cadence hls/%s" % rname, kok, kdet)
        q = vmaf(plist, "hls-" + rung, SRC_W, SRC_H, src_frames)
        if rung in VMAF_TARGETS and q["vmafMean"] is not None:
            check("vmaf target hls/%s" % rname, q["vmafMean"] >= VMAF_TARGETS[rung], "mean %.3f, target >= %.1f" % (q["vmafMean"], VMAF_TARGETS[rung]))
        entry.update({
            "width": int(s0["width"]), "height": int(s0["height"]),
            "codecs": avc_codec_string(os.path.join(rdir, info["map"])),
            "videoProfile": s0.get("profile"), "videoLevel": s0.get("level"), "pixFmt": s0.get("pix_fmt"),
            "frameRate": s0.get("r_frame_rate"), "videoFrames": len(pk),
            "keyframes": kdet, "quality": q, "encode": SETTINGS["rungs"][rung],
        })
    else:
        a_kbps = sum(p["size"] for p in pk) * 8 / span / 1000.0
        audio_props_ok("hls/" + rname, s0, a_kbps)
        entry.update({
            "codecs": "mp4a.40.2", "audioCodec": "AAC-LC", "audioSampleRate": int(s0["sample_rate"]),
            "audioChannels": s0["channels"], "elementaryBitrateBps": int(a_kbps * 1000),
        })
    hls[rname] = entry

check("hls referenced files exist and are non-empty", not seg_missing,
      "%d init and segment files checked, %d missing or empty%s" % (seg_checked, len(seg_missing), (": " + ", ".join(seg_missing[:5])) if seg_missing else ""))

# ------------------------------------------------------------------ master playlist
fps_str = "%.3f" % FPS
aud = hls["audio"]
lines = [
    "#EXTM3U",
    "#EXT-X-VERSION:7",
    "#EXT-X-INDEPENDENT-SEGMENTS",
    '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio",NAME="Main",DEFAULT=YES,AUTOSELECT=YES,CHANNELS="2",URI="audio/index.m3u8"',
]
variants = []
# 720 first: players that start on the first listed variant begin on a safe middle rung.
for rname in ("v720", "v1080", "v480"):
    e = hls[rname]
    bw = int(math.ceil(e["peakBitrateBps"] + aud["peakBitrateBps"]))
    abw = int(math.ceil(e["avgBitrateBps"] + aud["avgBitrateBps"]))
    codecs = "%s,mp4a.40.2" % e["codecs"]
    lines.append('#EXT-X-STREAM-INF:BANDWIDTH=%d,AVERAGE-BANDWIDTH=%d,RESOLUTION=%dx%d,FRAME-RATE=%s,CODECS="%s",AUDIO="audio"' % (
        bw, abw, e["width"], e["height"], fps_str, codecs))
    lines.append("%s/index.m3u8" % rname)
    e["masterBandwidth"] = bw
    e["masterAverageBandwidth"] = abw
    variants.append({"uri": "%s/index.m3u8" % rname, "bandwidth": bw, "averageBandwidth": abw,
                     "resolution": "%dx%d" % (e["width"], e["height"]), "codecs": codecs, "frameRate": fps_str})
master_path = os.path.join(HLS, "master.m3u8")
with open(master_path, "w") as f:
    f.write("\n".join(lines) + "\n")

# relative URIs only, in every playlist
bad_uris = []
all_playlists = [master_path] + [os.path.join(HLS, r, "index.m3u8") for r, _ in RENDITIONS]
uri_count = 0
for p in all_playlists:
    text = open(p).read()
    for u in playlist_uris(p):
        uri_count += 1
        if u.startswith("/") or "://" in u or ".." in u or "\\" in u:
            bad_uris.append("%s: %s" % (os.path.relpath(p, OUT), u))
    if "/Volumes" in text or "/Users" in text or "file:" in text:
        bad_uris.append("%s: contains a local path" % os.path.relpath(p, OUT))
check("playlists use relative URIs only", not bad_uris, "%d URIs in %d playlists, %d not relative%s" % (
    uri_count, len(all_playlists), len(bad_uris), (": " + "; ".join(bad_uris[:5])) if bad_uris else ""))

# master resolves, probes and decodes
missing_master = [u for u in playlist_uris(master_path) if not os.path.isfile(os.path.join(HLS, u))]
mst, mfm = streams_of(master_path)
m_types = [s["codec_type"] for s in mst]
check("master playlist probes", not missing_master and m_types.count("video") == 3 and m_types.count("audio") >= 1,
      "streams seen by ffprobe: %d video, %d audio; container duration %s; %d unresolved URIs" % (
          m_types.count("video"), m_types.count("audio"), mfm.get("duration"), len(missing_master)))
master_delta = duration_ok("hls/master.m3u8 container (ffprobe)", fnum(mfm["duration"]))
# Decode every variant and the shared audio through the master in one run. (Mapping a
# single variant instead makes ffmpeg's HLS demuxer print parser noise for the variants
# it is discarding, which says nothing about the files, so all are mapped together here;
# each media playlist is also decoded on its own above.)
rc, _, err = run([FFMPEG, "-hide_banner", "-v", "error", "-i", master_path, "-map", "0:v", "-map", "0:a", "-f", "null", "-"])
n_err = len(err.strip().splitlines())
decode = {"streamsDecoded": "%d video, %d audio" % (m_types.count("video"), m_types.count("audio")), "exitCode": rc, "errorLines": n_err}
check("full decode master.m3u8 (all variants + audio)", rc == 0 and n_err == 0,
      "%s decoded to null, exit %d, %d error lines" % (decode["streamsDecoded"], rc, n_err))

# ------------------------------------------------------------------ A/V sync
vstarts = [hls[r]["startTime"] for r in ("v1080", "v720", "v480")]
astart = hls["audio"]["startTime"]
gap = vstarts[0] - astart
check("hls stream start offsets", max(vstarts) - min(vstarts) < 0.0005 and abs(gap - AAC_FRAME) < 0.0015,
      "video start_time %s (all three renditions), audio start_time %.6f; video minus audio = %.6fs, expected one AAC priming frame = %.6fs" % (
          vstarts, astart, gap, AAC_FRAME))
hls_onset = audio_onset(os.path.join(HLS, "audio", "index.m3u8"), ["-map", "0:a:0"])
onsets["hls"] = None if hls_onset is None else hls_onset - vstarts[0]
known = {k: v for k, v in onsets.items() if v is not None}
if len(known) == len(onsets):
    spread = max(known.values()) - min(known.values())
    check("audio content alignment across outputs", spread < 0.003,
          "first audible sample relative to first video frame: %s (spread %.6fs)" % (
              ", ".join("%s %+.6fs" % (k, v) for k, v in sorted(known.items())), spread))
else:
    check("audio content alignment across outputs", all(v is None for v in onsets.values()),
          "audio is silent in the first 30s, onset comparison not applicable: %s" % onsets)

# ------------------------------------------------------------------ posters
posters = {}
for ext in ("jpg", "webp"):
    rel = "%s-poster.%s" % (SLUG, ext)
    p = os.path.join(OUT, rel)
    d = ffprobe_json(p, "stream=width,height,codec_name")
    s = d["streams"][0]
    size = os.path.getsize(p)
    check("poster %s" % rel, size < 300000 and int(s["width"]) == SRC_W and int(s["height"]) == SRC_H,
          "%d bytes, %sx%s" % (size, s["width"], s["height"]))
    posters[ext] = {"file": rel, "sizeBytes": size, "width": int(s["width"]), "height": int(s["height"]),
                    "timestampSeconds": SETTINGS["posterTimestampSeconds"]}
posters["jpg"]["qscale"] = SETTINGS["posterJpegQscale"]
posters["webp"]["quality"] = SETTINGS["posterWebpQuality"]
posters["webp"]["tool"] = SETTINGS["posterWebpTool"]

# ------------------------------------------------------------------ file list for upload
LONG = "private, max-age=31536000, immutable"
SHORT = "private, max-age=300"


def upload_meta(rel):
    if rel.endswith(".m3u8"):
        return "application/vnd.apple.mpegurl", SHORT
    if rel.endswith(".m4s"):
        return "video/iso.segment", LONG
    if rel.endswith(".mp4"):
        return "video/mp4", LONG
    if rel.endswith(".jpg"):
        return "image/jpeg", LONG
    if rel.endswith(".webp"):
        return "image/webp", LONG
    if rel.endswith(".json"):
        return "application/json", SHORT
    return "application/octet-stream", SHORT


files = []
for base, dirs, names in os.walk(OUT):
    dirs.sort()
    for n in sorted(names):
        if n.startswith("._") or n == ".DS_Store" or n == "manifest.json":
            continue
        rel = os.path.relpath(os.path.join(base, n), OUT).replace(os.sep, "/")
        ct, cc = upload_meta(rel)
        files.append({"path": rel, "sizeBytes": os.path.getsize(os.path.join(base, n)), "contentType": ct, "cacheControl": cc})
files.sort(key=lambda x: x["path"])
total_bytes = sum(f["sizeBytes"] for f in files)
files.append({"path": "manifest.json", "sizeBytes": None, "contentType": "application/json", "cacheControl": SHORT})

failed = [c for c in CHECKS if not c["pass"]]
manifest = {
    "slug": SLUG,
    "orientation": ORIENT,
    "source": source,
    "encodeSettings": {
        "videoCodec": "H.264 High (libx264), yuv420p, bt709 limited range, constant frame rate",
        "preset": SETTINGS["preset"],
        "gopFrames": SETTINGS["gopFrames"],
        "keyframeIntervalSeconds": SETTINGS["keyframeIntervalSeconds"],
        "closedGop": True,
        "sceneCutKeyframes": False,
        "audio": "AAC-LC %d kbps 48 kHz stereo" % SETTINGS["audioKbps"],
        "audioSource": "source audio stream" if SETTINGS["sourceHasAudio"] else "generated silence (source has no audio stream)",
        "rungs": SETTINGS["rungs"],
    },
    "progressive": progressive,
    "hls": {
        "master": "hls/master.m3u8",
        "segmentFormat": "fMP4 (CMAF style), 4s segments, 2s keyframes, VOD",
        "variants": variants,
        "renditions": hls,
        "masterContainerDurationSeconds": r6(fnum(mfm["duration"])),
        "masterDurationDeltaVsSourceSeconds": master_delta,
        "masterDecode": decode,
    },
    "posters": posters,
    "audioSync": {
        "progressiveStartTimes": {r: {"video": progressive[r]["videoStartTime"], "audio": progressive[r]["audioStartTime"]} for r in progressive},
        "hlsStartTimes": {r: hls[r]["startTime"] for r in hls},
        "firstAudibleSampleRelativeToFirstVideoFrameSeconds": {k: r6(v) for k, v in onsets.items()},
    },
    "checks": CHECKS,
    "checksPassed": len(CHECKS) - len(failed),
    "checksFailed": len(failed),
    "vmafSkipped": NO_VMAF,
    "totalBytesExcludingManifest": total_bytes,
    "files": files,
    "notes": [
        "Each video rung is encoded once. The progressive MP4 and the HLS rendition of the same height are stream copies of that one encode, so their video bitstreams and VMAF scores are identical.",
        "contentType for .m4s is video/iso.segment, the registered type for ISO BMFF media segments. hls.js fetches segments as bytes and Safari does not check the segment type, so video/mp4 would also work; one value is used for video and audio segments alike. Init files and progressive files are video/mp4.",
        "cacheControl: these objects are private and served through signed URLs, so nothing is marked public. Segments, init files, progressive MP4s and posters never change for a given encode, so they get private, max-age=31536000, immutable. Playlists and manifest.json get private, max-age=300 so a re-encode is picked up quickly. A browser cache is keyed on the full URL including the signature, so the long max-age only helps while the same signed URL is reused; re-publish under a new path (or new file names) when a film is re-encoded.",
        "HLS start times: B-frame reordering puts the first video frame at about 0.066s (two frame durations) in the fMP4 timeline, where no edit list is used. All renditions are muxed in one run so audio is shifted by the same amount. The audio rendition starts one AAC frame (1024 samples, 0.021333s) earlier than the video because its first packet is the encoder priming frame, which decodes to silence; the first real audio sample lines up with the first video frame. In the progressive MP4s an edit list hides both, so both streams report start_time 0.",
        "Audio segments are a whole number of AAC frames, so they alternate just under and just over 4s (within one 0.021333s frame) and the audio rendition ends up to two frames later than the video.",
        "BANDWIDTH in master.m3u8 is the measured peak full-segment bitrate of the video rendition plus that of the audio rendition; AVERAGE-BANDWIDTH is measured segment bytes over playlist duration, video plus audio.",
        "master.m3u8 lists the 720 variant first so players that start on the first variant begin on the middle rung, then adapt.",
        "manifest.json cannot record its own size, so its sizeBytes is null.",
    ],
}
with open(os.path.join(OUT, "manifest.json"), "w") as f:
    json.dump(manifest, f, indent=2)
    f.write("\n")

log("%d checks, %d failed" % (len(CHECKS), len(failed)))
for c in failed:
    log("FAILED: %s - %s" % (c["name"], c["detail"]))
sys.exit(1 if failed else 0)
