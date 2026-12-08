#!/usr/bin/env python3
"""Stages for the film the demo's video clips, its screens and its brand art, out of the export folder (house taste PT-8,
PT-6). Standard library only; nothing is downloaded here.

Usage: python3 stage_assets.py --out <brief output folder> [--brief <out>/BRIEF.md --job <job.json>] [--export-dir <folder>]
       python3 stage_assets.py --out <brief output folder> --clips [--export-dir <folder>]

The export folder is --export-dir (the job's sources.export_dir), else <out>/sources/db. A brand pack's source adapter
(run in the fetch part of the brief, by the host when headless) downloaded the files there, following the contract
for exports: assets.json {skipped, staged: [{always, key, file, role, sha256, url, bytes}]}, each file inside the export
folder, and clips.json {skipped, staged: [{key, file, label, arFace, role, durationSeconds, sha256, bytes}]}. Every file is
copied only when its bytes still have the sha256 the index records, and never through a symlink (write_guard.py).

Without --clips: copies every staged asset the index marks `always`, and, with --brief, every media key the brief's
Signature brand assets table names (read by this script itself: no key is ever passed on the command line), into
<out>/capture/assets/<file name>. A brief cell `file:<asset id>` (an entry of the job's sources.supplemental_manifest) or
`file:<absolute path>` (inside one of the job's read-only sources.folders) names an operator-supplied file, which is
copied from that input with its hash; a path in the output folder (sources/, capture/ or anything an agent can write)
is always refused. Each key must match a strict charset, be a row of media.json and be staged in the export; anything
else stops the run before any copy. Writes <out>/capture/assets/assets.json: [{key, file, role, sha256, url, bytes}],
merged with what is already there. Exit 1 when a key is invalid, unknown or not staged, or a staged file's bytes no
longer match.

--clips copies every clip the export staged into <out>/capture/clips/ and writes <out>/capture/clips/clips.json:
{"staged": [{file, key, label, arFace, role, durationSeconds, sha256, bytes, frames}], "skipped": [{key, reason}]}, each
frames list empty (preview_media.py --clips-index fills it). A clip whose bytes no longer match is listed under skipped
and never fails the run; with no clips.json the index is empty.
"""
import argparse
import hashlib
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("stage_assets.py")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "qa"))
import write_guard  # noqa: E402
from required_assets import brief_rows  # noqa: E402

MAX_BYTES = 60 * 1024 * 1024
KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._/-]{0,200}$")
FILE = re.compile(r"^file:(.{1,400})$")
NAME = re.compile(r"^(assets|clips)/[A-Za-z0-9._-]{1,140}$")


def export_folder(out, export=None):
    return export or os.path.join(out, "sources", "db")


def media_json(out, export=None):
    return os.path.join(export_folder(out, export), "media.json")


def read_json(path, default):
    if not os.path.isfile(path) or os.path.islink(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def staged_index(out, export, name):
    """The export's assets.json or clips.json: {staged, skipped}, each staged entry checked to name a file under the
    export folder's own assets/ or clips/."""
    v = read_json(os.path.join(export_folder(out, export), name), {"staged": [], "skipped": []})
    if not (isinstance(v, dict) and isinstance(v.get("staged"), list)):
        sys.exit(f"the export's {name} is not {{staged, skipped}}")
    for e in v["staged"]:
        if not (isinstance(e, dict) and isinstance(e.get("key"), str) and isinstance(e.get("file"), str)
                and NAME.match(e["file"]) and isinstance(e.get("sha256"), str)):
            sys.exit(f"the export's {name} has an entry that is not {{key, file (assets/ or clips/), sha256}}")
    return v


def copy_checked(out, export, entry, dest):
    """Copy the export's file for `entry` to dest; its bytes, None when they no longer have the recorded sha256."""
    src = os.path.join(export_folder(out, export), entry["file"])
    if not os.path.isfile(src) or os.path.islink(src):
        return None
    with open(src, "rb") as fh:
        data = fh.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        return None
    write_guard.write_file(dest, data, out, True)
    return data


def operator_file(ref, job, out):
    """The operator-supplied file a `file:` cell names, or None: a supplemental_manifest asset_id, or an absolute path
    inside one of the job's sources.folders, never inside the output folder."""
    srcs = (job or {}).get("sources") or {}
    hit = next((e.get("path") for e in srcs.get("supplemental_manifest") or [] if e.get("asset_id") == ref), None)
    p = os.path.realpath(os.path.expanduser(hit or ref))
    if not os.path.isabs(hit or ref) or not os.path.isfile(p):
        return None
    if p.startswith(os.path.realpath(out) + os.sep):
        return None
    roots = [os.path.realpath(os.path.expanduser(f)) for f in srcs.get("folders") or []]
    roots = [r for r in roots if not (r + os.sep).startswith(os.path.realpath(out) + os.sep)]
    return p if any(p.startswith(r + os.sep) for r in roots) else None


def file_name(key, path):
    ext = os.path.splitext(path)[1].lower()
    ext = ext if re.match(r"^\.[a-z0-9]{1,5}$", ext) else ""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("_")[:120] + "-" + hashlib.sha256(key.encode()).hexdigest()[:10] + ext


def brief_keys(brief, rows, out, job=None, export=None, staged=()):
    """The brief's Signature brand assets cells, checked: (media keys, operator files)."""
    known = {r.get("key") for r in rows}
    staged = set(staged)
    keys, files, bad = [], [], []
    for b in brief_rows(brief):
        v = b["key"]
        fm = FILE.match(v)
        if fm:
            p = operator_file(fm.group(1), job, out)
            if not p:
                bad.append(f"{b['name']}: {v!r} is not an operator file (a supplemental_manifest asset_id, or a path inside "
                           "the job's sources.folders and outside the output folder)")
            else:
                files.append((v, p))
        elif not KEY.match(v):
            bad.append(f"{b['name']}: {v!r} is not a media key (letters, digits and : . _ / - only)")
        elif v not in known:
            bad.append(f"{b['name']}: no media row {v!r} in {media_json(out, export)}")
        elif v not in staged:
            bad.append(f"{b['name']}: {v!r} was not staged by the brand's source adapter (it has no publicUrl, or its "
                       "download failed: the export's assets.json lists why)")
        else:
            keys.append(v)
    if bad:
        sys.exit("Signature brand assets the brief names cannot be staged:\n- " + "\n- ".join(bad))
    return keys, files


def stage(out, brief=None, job=None, export=None):
    rows = read_json(media_json(out, export), []) or []
    if isinstance(job, str):
        with open(job, encoding="utf-8") as fh:
            job = json.load(fh)
    index = {e["key"]: e for e in staged_index(out, export, "assets.json")["staged"]}
    keys, files = brief_keys(brief, rows, out, job, export, index) if brief else ([], [])
    d = os.path.join(out, "capture", "assets")
    write_guard.makedirs(d, out)
    idx = os.path.join(d, "assets.json")
    have = {x["key"]: x for x in read_json(idx, [])}
    for key in sorted({k for k, e in index.items() if e.get("always")} | set(keys)):
        e = index[key]
        f = os.path.join(d, os.path.basename(e["file"]))
        data = copy_checked(out, export, e, f)
        if data is None:
            sys.exit(f"staging failed: {e['file']} in the export no longer has the sha256 its assets.json records")
        have[key] = {"key": key, "role": e.get("role"), "url": e.get("url"), "file": f,
                     "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    for v, p in files:
        with open(p, "rb") as fh:
            data = fh.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            sys.exit(f"{v} is over {MAX_BYTES} bytes")
        f = os.path.join(d, file_name(v, p))
        write_guard.write_file(f, data, out, True)
        have[v] = {"key": v, "role": "operator_file", "url": None, "source": p, "file": f, "sha256": hashlib.sha256(data).hexdigest(),
                   "bytes": len(data)}
    write_guard.write_file(idx, json.dumps(sorted(have.values(), key=lambda x: x["key"]), indent=1), out, True)
    return {"assets": idx, "count": len(have), "brief_keys": keys + [v for v, _ in files]}


def stage_clips(out, export=None):
    out = os.path.realpath(out)
    d = os.path.join(out, "capture", "clips")
    idx = os.path.join(d, "clips.json")
    write_guard.makedirs(d, out)
    src = staged_index(out, export, "clips.json")
    staged, skipped = [], [x for x in src.get("skipped") or [] if isinstance(x, dict)]
    for e in src["staged"]:
        f = os.path.join(d, os.path.basename(e["file"]))
        data = copy_checked(out, export, e, f)
        if data is None:
            skipped.append({"key": e["key"], "reason": "the export's file no longer matches its sha256"})
            continue
        staged.append({"key": e["key"], "label": e.get("label"), "role": e.get("role"), "arFace": e.get("arFace"),
                       "durationSeconds": e.get("durationSeconds"), "file": f, "sha256": e["sha256"],
                       "bytes": len(data), "frames": []})
    write_guard.write_file(idx, json.dumps({"staged": staged, "skipped": skipped}, indent=1), out, True)
    return {"clips": idx, "staged": len(staged), "skipped": len(skipped)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--clips", action="store_true", help="stage the demo's own video clips into capture/clips/ instead of the art")
    ap.add_argument("--brief")
    ap.add_argument("--job", help="the job file: its sources.folders and supplemental_manifest are where file: rows may point")
    ap.add_argument("--export-dir", help="the export folder holding media.json (default <out>/sources/db)")
    a = ap.parse_args()
    export = os.path.abspath(a.export_dir) if a.export_dir else None
    if a.clips:
        print(json.dumps(stage_clips(os.path.abspath(a.out), export=export)))
        return
    try:
        print(json.dumps(stage(os.path.abspath(a.out), os.path.abspath(a.brief) if a.brief else None,
                               job=os.path.abspath(a.job) if a.job else None, export=export)))
    except (ValueError, OSError) as e:
        sys.exit(f"staging failed: {e}")


if __name__ == "__main__":
    main()
