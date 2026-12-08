#!/usr/bin/env python3
"""Reuse an approved promo's audio for a new build (job audio.reuse_from): no new voice, no new music.

Usage: python3 reuse_audio.py --film <film dir> --from <approved film project>

Reads the approved project (both house layouts: one with src/timing.js and audio_meta words in film
time, and one with audio_meta voices whose word times count from each shot's cut) and writes, in the
film: user_script.txt, assets/voice/narration-full.wav, assets/bgm/bed-ducked.wav (the bed the approved film
played) and assets/bgm/bed.wav (its pre-ducking bed when the project has one, else the ducked bed), plan.json
(cuts and the first word of each line), timing.json, src/timing.js, caption_groups.json (copied, else built from
the words) and audio_meta.json with segments, words and "reused_from". Audio files are copied byte for byte.
"""
import argparse
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("reuse_audio.py")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402

SRC = None  # the approved project: every file read from it goes through safe_io (no link, a single-link regular file)


def load(p):
    return safe_io.read_json(p, SRC)


def approved_timing(src, meta):
    tj = os.path.join(src, "src", "timing.js")
    t = {}
    if os.path.isfile(tj):
        body = safe_io.read_text(tj, src).split("export const TIMING = ", 1)[1].rstrip().rstrip(";")
        t = json.loads(body)
    cuts = t.get("cuts") or meta.get("shot_cuts")
    dur = t.get("DUR") or meta.get("total_duration_s") or (cuts[-1] if cuts else None)
    if meta.get("words"):
        words = [{"line": w["line"], "text": w["text"], "start": w["start"], "end": w["end"]} for w in meta["words"]]
    elif meta.get("voices") and cuts:
        words = [{"line": v["frame"], "text": w["text"], "start": round(cuts[v["frame"] - 1] + w["start"], 3),
                  "end": round(cuts[v["frame"] - 1] + w["end"], 3)} for v in meta["voices"] for w in v.get("words", [])]
    else:
        sys.exit("the approved project has no word timings (audio_meta words or voices)")
    if not cuts or not dur:
        sys.exit("the approved project has no shot cuts (src/timing.js cuts or audio_meta shot_cuts)")
    return {"DUR": dur, "cuts": cuts, "words": words}


def inside(src, rel):
    """rel resolved (realpath) inside the approved project, or exit: audio_meta and index.html are data from that project."""
    full = os.path.normpath(os.path.join(src, rel or ""))
    if not (isinstance(rel, str) and full.startswith(src + os.sep) and os.path.lexists(full)):
        sys.exit(f"refusing {rel!r}: not a file inside the approved project {src}")
    safe_io.check_input(full, src)
    return full


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--from", dest="src", required=True)
    a = ap.parse_args()
    global SRC
    F, src = os.path.abspath(a.film), os.path.abspath(a.src)
    SRC = src
    meta = load(os.path.join(src, "audio_meta.json"))
    T = approved_timing(src, meta)
    narration = inside(src, (meta.get("narration") or {}).get("path", "assets/voice/narration-full.wav"))
    bgm = (meta.get("bgm") or {}).get("path")
    if (not bgm or not os.path.isfile(os.path.join(src, bgm))) and os.path.isfile(os.path.join(src, "index.html")):
        m = re.search(r'<audio id="el-bgm" src="([^"]+)"', safe_io.read_text(os.path.join(src, "index.html"), src))
        bgm = m.group(1) if m else None
    if not bgm:
        sys.exit("the approved project's music bed was not found (audio_meta bgm.path, or index.html el-bgm)")
    bed = inside(src, bgm)
    unducked = re.sub(r"(-ducked|-mix)(\.wav)$", r"\2", bgm)
    if unducked == bgm and os.path.basename(bgm) == "track-mix.wav":
        unducked = os.path.join(os.path.dirname(bgm), "track.wav")
    raw = inside(src, unducked) if os.path.isfile(os.path.join(src, unducked)) else bed
    safe_io.copy_into(narration, src, os.path.join(F, "assets", "voice", "narration-full.wav"), F)
    safe_io.copy_into(bed, src, os.path.join(F, "assets", "bgm", "bed-ducked.wav"), F)
    safe_io.copy_into(raw, src, os.path.join(F, "assets", "bgm", "bed.wav"), F)
    lines = {}
    for w in T["words"]:
        lines.setdefault(w["line"], []).append(w)
    script = os.path.join(src, "user_script.txt")
    paras = [" ".join(x["text"] for x in lines[k]) for k in sorted(lines)]
    safe_io.write_bytes(os.path.join(F, "user_script.txt"), "\n\n".join(paras) + "\n", F)
    segs = meta.get("segments") or [{"line": k, "film_start": lines[k][0]["start"]} for k in sorted(lines)]
    plan = {"cuts": T["cuts"], "phrases": [{"line": k, "word": lines[k][0]["text"], "at": lines[k][0]["start"]} for k in sorted(lines)],
            "reused_from": src}
    timing = {"DUR": T["DUR"], "cuts": T["cuts"], "starts": [s["film_start"] for s in segs], "words": T["words"]}
    for name, data in (("plan.json", plan), ("timing.json", timing)):
        safe_io.write_json(os.path.join(F, name), data, F, indent=1)
    safe_io.write_bytes(os.path.join(F, "src", "timing.js"), "// Generated by promo-video scripts/audio/reuse_audio.py - do not edit "
                        "by hand.\nexport const TIMING = " + json.dumps(timing, indent=1) + ";\n", F)
    cg = os.path.join(src, "caption_groups.json")
    if os.path.lexists(cg):
        safe_io.copy_into(cg, src, os.path.join(F, "caption_groups.json"), F)
    else:
        groups = [{"frame": k, "start": lines[k][0]["start"], "end": lines[k][-1]["end"], "text": " ".join(x["text"] for x in lines[k]),
                   "words": [{"text": x["text"], "start": x["start"], "end": x["end"]} for x in lines[k]]} for k in sorted(lines)]
        safe_io.write_json(os.path.join(F, "caption_groups.json"), {"total_duration_s": T["DUR"], "groups": groups}, F)
    out = {k: meta.get(k) for k in ("tts_provider", "tts_model", "voice_id") if meta.get(k)}
    out.update(narration={"path": "assets/voice/narration-full.wav", "loudness_lufs": (meta.get("narration") or {}).get("loudness_lufs", -16)},
               bgm={**(meta.get("bgm") or {}), "path": "assets/bgm/bed-ducked.wav", "reused": True},
               segments=segs, words=T["words"], total_duration_s=T["DUR"], reused_from=src)
    safe_io.write_json(os.path.join(F, "audio_meta.json"), out, F, indent=1)
    print(json.dumps({"film": F, "from": src, "DUR": T["DUR"], "lines": len(lines), "words": len(T["words"]),
                      "existing_user_script": os.path.isfile(script)}))


if __name__ == "__main__":
    main()
