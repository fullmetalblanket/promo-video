#!/usr/bin/env python3
"""Final masters: each approved cut's checked render copied to its deliverable name (RP-4, RP-5, QA-5).

Usage: python3 scripts/pyrun.py numpy deliver.py --job <job.json>

For every cut in state.json "approved": copies <film>/renders/video.mp4 to
<output_dir>/deliverables/<title> - Horizontal.mp4 (or - Vertical.mp4) after checking that the
render is the one QA passed (its sha256 matches <film>/qa/qa.json "render_sha256", and qa.json
has no failed check, and for a new film a passing motion-sounds check with no motion-sounds warning: the render is its
house-sounds mix, MU-12). qa.json is written by the QA step, so the audio is checked again here, in a plain step, on a
private copy of the exact bytes delivered (hashed as they are copied): the film's page (film-audio) and the copy's
audio against the mix that page plays (rendered-audio, with the house-sounds master copied and hashed the same way
when the render is a house-sounds mix), the job's sound layers checked against the job's own files again. A failure refuses the delivery ("<cut>: the audio is not the checked mix: ...");
every cut is checked before any is copied, so a refusal leaves the deliverables as they were. For an older film (the
job file's older_film) an audio problem, an unreadable timing.json or a missing house-sounds master included, is
written to deliverables.json as a warning instead, with the bed its page plays. An earlier deliverable of the same
name is moved first to
<output_dir>/archive/<prefix>-<film name>-<UTC time>/, <prefix> being the brand pack's
brand.archive_prefix (QA-5: keep every earlier render in a
brand-named archive; move that archive to an external volume when the disk is tight).
Writes <output_dir>/deliverables/deliverables.json (path, sha256, duration, engine version, rendered_audio).
"""
import argparse
import contextlib
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SCRIPTS)
sys.path.insert(0, os.path.join(SCRIPTS, "qa"))
import house_sounds  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402
import safe_io  # noqa: E402


def duration(path, root):
    r = subprocess.run(["ffprobe", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", "-codec_whitelist",
                        house_sounds.RENDER_CODECS, "-show_entries", "format=duration", "-of", "csv=p=0",
                        safe_io.check_input(path, root)], capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def audio_problems(film, mine, priv, digest, older, job=None):
    """(problems, the rendered-audio result or None) for the private copy `mine` of a cut's render, its hash `digest`."""
    import rendered_audio  # numpy: imported here, so the module loads without it
    import sound_layers
    try:
        dur, impacts, taps = rendered_audio.inputs(film)
        if not (house_sounds.number(dur) and dur > 0):
            return ["timing.json DUR is not a film length"], None
        layers, probs = sound_layers.film_layers(job, film)
        probs += house_sounds.film_index_problems(film, dur, impacts, taps, layers)
        bed = rendered_audio.page_bed(film) if older else rendered_audio.BED
        if bed is None:
            return probs + ["rendered-audio not checked: the page plays no bed WAV from assets/bgm/ as el-bgm"], None
        extra, rep = None, os.path.join(film, "qa", "house-sounds.json")
        report = safe_io.read_json(rep, film) if safe_io.exists(rep, film) else None
        if isinstance(report, dict) and report.get("out_sha256") == digest:
            pre = os.path.join(priv, "before-house-sounds.mp4")
            if safe_io.copy_hashed(os.path.join(film, rendered_audio.PRE), film, pre, priv, report.get("master_sha256")) != report.get("master_sha256"):
                return probs + [f"{rendered_audio.PRE} is not the master qa/house-sounds.json says the house sounds were mixed onto"], None
            extra = {"pre": pre}
    except (SystemExit, OSError, ValueError) as e:
        return [f"the audio check's inputs could not be read: {e}"[:400]], None
    res = rendered_audio.check(film, mine, float(dur), impacts, taps, bed, extra, layers)
    return probs + res["value"]["problems"], res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--job", required=True)
    a = ap.parse_args()
    job = promo.load_job(a.job)
    packs.select_job(job)
    p = promo.paths(job)
    st = promo.load_json(p["state"]) if os.path.isfile(p["state"]) else {}
    approved = st.get("approved", [])
    if not approved:
        sys.exit("no approved cut in state.json (RP-4: nothing leaves before the operator approves it)")
    out = p["out"]  # every read, copy and move below goes through safe_io under the output folder
    older = promo.older_film(job)
    rows = []
    with contextlib.ExitStack() as held:
        checked = []
        for cut in [c for c in approved if c in promo.CUTS]:
            film = p[cut]
            mp4 = os.path.join(film, "renders", "video.mp4")
            qa = os.path.join(film, "qa", "qa.json")
            if not (safe_io.exists(mp4, out) and safe_io.exists(qa, out)):
                sys.exit(f"{cut}: render or qa.json missing")
            q = promo.load_json(qa)
            if promo.qa_failed(q):
                sys.exit(f"{cut}: qa.json has failed checks: {', '.join(promo.qa_failed(q))}"[:1500])
            if promo.motion_sounds_refusal(job, q):
                sys.exit(f"{cut}: {promo.motion_sounds_refusal(job, q)}")
            if promo.qa_record_refusal(job, q):
                sys.exit(f"{cut}: {promo.qa_record_refusal(job, q)}")
            if promo.cut_feature_refusal(job, st, cut):
                sys.exit(f"{cut}: {promo.cut_feature_refusal(job, st, cut)}")
            if promo.cut_story_refusal(job, st, cut):
                sys.exit(f"{cut}: {promo.cut_story_refusal(job, st, cut)}")
            priv = held.enter_context(safe_io.private_dir())
            mine = os.path.join(priv, "video.mp4")
            digest = safe_io.copy_hashed(mp4, out, mine, priv, q.get("render_sha256"))
            if q.get("render_sha256") != digest:
                sys.exit(f"{cut}: renders/video.mp4 is not the render QA checked; re-run qa/run_qa.py")
            probs, res = audio_problems(film, mine, priv, digest, older, job)
            if probs and not older:
                sys.exit(f"{cut}: the audio is not the checked mix: {'; '.join(probs)}"[:1500])
            checked.append((cut, q, priv, mine, digest, probs, res))
        for cut, q, priv, mine, digest, probs, res in checked:
            name = promo.deliverable_name(job, cut)
            dst = os.path.join(p["deliver"], name)
            if safe_io.exists(dst, out) and safe_io.sha256(dst, out) != digest:
                arch = os.path.join(p["out"], "archive", f"{packs.brand_pack(job)['pack']['brand']['archive_prefix']}-{p['film_name']}-{promo.now().replace(':', '')}")
                safe_io.copy_into(dst, out, os.path.join(arch, name), out)
                safe_io.remove(dst, out)
            safe_io.copy_into(mine, priv, dst, out)
            row = {"cut": cut, "path": dst, "sha256": digest, "duration_s": round(duration(dst, out), 3),
                   "engine": (q.get("engine") or {}).get("version"),
                   "rendered_audio": {"pass": bool(res and res["pass"]), "worst_frame_db": res["value"].get("worst_frame_db") if res else None}}
            if probs:
                row["warnings"] = ["this is an older film, so its audio problems are warnings: " + p_ for p_ in probs][:10]
            rows.append(row)
    promo.save_json(os.path.join(p["deliver"], "deliverables.json"), {"at": promo.now(), "files": rows})
    print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
