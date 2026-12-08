#!/usr/bin/env python3
"""Catch HyperFrames engine-update breakage before a render is trusted (the engine is always
hyperframes@latest, never pinned).

Usage: python3 engine_check.py --film <film dir> [--keep] [--brand <pack>]

1. Resolves the engine version (npx --yes hyperframes@latest --version, or $HYPERFRAMES_BIN) and compares it with
   the version this film last rendered with (<film>/renders/engine.json).
2. Builds a 3-second fixture from this skill's own templates (index shell, stage kit, starter film
   with the brand pack's end card, captions, a voice and a music track), using the film's vendor/ copy
   of three.js and GSAP, in a temp folder.
3. Runs lint, check and a draft render of the fixture with the latest engine, and measures the
   render: size 1920x1080, duration 3.0 s within one frame, an audio stream, a lit stage (not black)
   at 0.5 s, the end logo found and centred at 2.7 s (EL-3), caption text in the caption band, and its audio the
   mix its page plays (fixture-audio: rendered_audio.py passes it).
4. Renders two 6-second 640x360 audio-only pages that both pass the static film-audio check, one clean and one whose
   script adds a copy of the bed from 2 s (fixture-hostile-audio): rendered-audio must pass the clean render and fail
   the hostile one, unless the engine ignored the script (the two renders' audio is the same). This proves on the
   engine that renders the film that a sound a script adds is caught.
Writes <film>/renders/engine.json {"version", "previous", "changed", "pass", "checks"} and exits 1
when a check fails. A failure after a version change means the engine update broke the house
pipeline: stop, report the failing check and the two versions, and do not render the film.
"""
import argparse
import json
import os
import signal
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)  # pyrun.py runs this with -I: the script's own folder is not on sys.path by itself
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "film"))
import new_film  # noqa: E402

sys.path.insert(0, os.path.dirname(HERE))
import engine  # noqa: E402
import packs  # noqa: E402
NPX = engine.hf_argv()  # HYPERFRAMES_BIN, else the latest release; a headless host must set HYPERFRAMES_BIN
LOOK = {"cut": "horizontal", "width": 1920, "height": 1080, "ground": "#0b1022", "accent": "#8fa9c4", "ink": "#f9fafb",
        "face": None, "face_file": None, "face_stack": 'Georgia, "Times New Roman", serif', "caption_px": 54,
        "caption_band_top": 900, "caption_band_height": 180, "caption_text_top": 959, "caption_weight": 500,
        "caption_transform": "none", "caption_tracking": "0.01em", "scrim_px": 200, "label_x": 110, "label_y": 92, "label_px": 28, "safe": None}


def sh(cmd, cwd=None, timeout=600):
    """Run an engine command in its own process group and kill the whole group afterwards, so no hyperframes
    process or headless Chrome it started outlives the check, on success, failure or timeout."""
    # CI=1 stops `check` from leaving a detached warm browser behind for later checks (hyperframes warmCheckClient)
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
                            env={**os.environ, "CI": "1"})
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)


def fixture(d, film):
    dur = 3.0
    os.makedirs(os.path.join(d, "src"), exist_ok=True)
    os.makedirs(os.path.join(d, "assets", "tex"), exist_ok=True)
    os.makedirs(os.path.join(d, "assets", "voice"), exist_ok=True)
    os.makedirs(os.path.join(d, "assets", "bgm"), exist_ok=True)
    os.makedirs(os.path.join(d, "compositions"), exist_ok=True)
    # the brand's close line: written in the caption group's text, its words as the voice says them (written joins
    # spoken), over 1.2 to 2.5 s
    line = packs.need(packs.run_brand(), "end_card")["line"]
    said = packs.spoken(line, packs.written_joins()).split()
    step = 1.3 / len(said)
    T = {"DUR": dur, "cuts": [0, 1.0, dur], "starts": [1.2],
         "words": [{"line": 1, "text": t, "start": round(1.2 + k * step, 3), "end": round(1.2 + (k + 1) * step, 3)}
                   for k, t in enumerate(said)]}
    with open(os.path.join(d, "src", "timing.js"), "w", encoding="utf-8") as fh:
        fh.write("export const TIMING = " + json.dumps(T) + ";\n")
    with open(os.path.join(d, "look.json"), "w", encoding="utf-8") as fh:
        json.dump(LOOK, fh)
    with open(os.path.join(d, "caption_groups.json"), "w", encoding="utf-8") as fh:
        json.dump({"total_duration_s": dur, "width": 1920, "height": 1080, "groups": [
            {"frame": 1, "start": 1.2, "end": 2.5, "text": line,
             "words": [{"text": w["text"], "start": w["start"], "end": w["end"]} for w in T["words"]]}]}, fh)
    with open(os.path.join(SKILL, "templates", "index.template.html"), encoding="utf-8") as fh:
        idx = new_film.fill(fh.read(), LOOK, dur)
    with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(idx)
    shutil.copy2(os.path.join(SKILL, "templates", "stage-kit.js"), os.path.join(d, "src", "stage-kit.js"))
    with open(os.path.join(SKILL, "templates", "film.starter.js"), encoding="utf-8") as fh:
        js = new_film.fill(fh.read(), LOOK, dur)
    with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
        fh.write(js)
    new_film.copy_logo(packs.run_brand(), d)
    vend = os.path.join(film, "vendor")
    if os.path.isdir(vend):
        shutil.copytree(vend, os.path.join(d, "vendor"))
        shim = os.path.join(d, "vendor", "three", "three.module.js")
        if not os.path.isfile(shim):
            with open(shim, "w", encoding="utf-8") as fh:
                fh.write('export * from "./three.module.min.js";\n')
    else:
        new_film.vendor(d)
    for f, src in (("assets/voice/narration-full.wav", "sine=frequency=220:duration=3"), ("assets/bgm/bed-ducked.wav", "anoisesrc=d=3:c=pink:a=0.05")):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", src, "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", os.path.join(d, f)], check=True)
    for f, obj in (("hyperframes.json", {"paths": {"blocks": "compositions", "assets": "assets"}, "authoringSkill": "promo-video"}),
                   ("meta.json", {"id": "pv-engine-fixture", "name": "pv-engine-fixture"})):
        with open(os.path.join(d, f), "w", encoding="utf-8") as fh:
            json.dump(obj, fh)
    subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "film", "captions.py"), "--film", d, *packs.run_argv()], check=True,
                   capture_output=True)
    return dur


HOSTILE_S = 6.0
# a page the static check passes whose script mutes the bed (the engine ignores that) and adds a copy of it from 2 s
# (the engine plays that): the case rendered-audio exists for
HOSTILE_SCRIPT = ('var bed = document.getElementById("el-bgm"); bed.volume = 0; var a = document.createElement("audio"); '
                  'a.id = "el-copy"; a.src = "assets/bgm/bed-ducked.wav"; a.setAttribute("data-start", "2"); a.setAttribute("data-duration", "4"); '
                  'a.setAttribute("data-track-index", "12"); a.setAttribute("data-volume", "1"); '
                  'document.getElementById("root").appendChild(a);')


def audio_page(dur, script=""):
    """A 640x360 page with only the template's narration and bed elements, and `script` run on load."""
    D = f"{dur:g}"
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=640, height=360" />
    <script src="vendor/gsap/gsap.min.js"></script>
    <style>html, body {{ width: 640px; height: 360px; margin: 0; background: #000; }} #root {{ position: relative; width: 640px; height: 360px; }}</style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{D}" data-width="640" data-height="360">
      <audio id="el-voice" src="assets/voice/narration-full.wav" data-start="0" data-duration="{D}" data-track-index="10" data-volume="1"></audio>
      <audio id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="{D}" data-track-index="11" data-volume="1"></audio>
    </div>
    <script>
      var tl = gsap.timeline({{ paused: true }});
      tl.to({{ t: 0 }}, {{ t: {D}, duration: {D}, ease: "none" }}, 0);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["main"] = tl;
      {script}
    </script>
  </body>
</html>
"""


def program_audio(dur):
    """(a speech-like mono narration, a music-like stereo bed) as 48 kHz int16 arrays, the same every run: voiced
    syllables on a moving pitch with gaps, and plucked chords that change every half second (pink noise was measured
    too even to show a moved copy reliably)."""
    import numpy as np
    sr, rng = 48000, np.random.default_rng(1907)
    n = int(dur * sr)
    t = np.arange(n) / sr
    f0 = 125 + 20 * np.sin(2 * np.pi * 0.6 * t) + 8 * np.sin(2 * np.pi * 3.3 * t)
    ph = 2 * np.pi * np.cumsum(f0) / sr
    voiced = sum(np.sin(k * ph) * (0.9 ** k) / k for k in range(1, 20))
    env, at = np.zeros(n), 0.2
    while at < dur - 0.3:
        ln = rng.uniform(0.12, 0.3)
        a, b = int(at * sr), int(min(at + ln, dur) * sr)
        env[a:b] = np.sin(np.linspace(0, np.pi, b - a)) * rng.uniform(0.6, 1.0)
        at += ln + rng.uniform(0.03, 0.25)
    voice = 0.3 * env * voiced / np.abs(voiced).max() + 0.01 * env * rng.standard_normal(n)
    bed = np.zeros((n, 2))
    chords = ([220.0, 277.18, 329.63], [196.0, 246.94, 293.66], [174.61, 220.0, 261.63], [164.81, 207.65, 246.94])
    for i in range(int(dur * 2)):
        a = int(i * 0.5 * sr)
        tt = t[: n - a][: int(0.5 * sr)]
        tone = sum(np.sin(2 * np.pi * f * tt) * np.exp(-tt * 5) for f in chords[(i * 3 + i // 4) % 4])
        bed[a:a + len(tt), 0] += tone * (0.6 + 0.4 * (i % 2))
        bed[a:a + len(tt), 1] += tone * (1.0 - 0.4 * (i % 2))
    bed = 0.12 * bed / np.abs(bed).max()
    return (np.round(voice * 32767).astype("<i2"), np.round(bed * 32767).astype("<i2"))


def write_wav(path, pcm, channels):
    import wave
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes(pcm.tobytes())


def hostile_audio(d, vendor):
    """The fixture-hostile-audio row: a clean and a hostile 6 s audio-only page, both passing the static check, rendered
    by the engine. It passes when rendered-audio passes the clean render and fails the hostile one, or when the engine
    ignored the script (the hostile render's audio is the clean render's); it fails when the engine played the
    script's sound and rendered-audio passed it."""
    import house_sounds
    import rendered_audio
    voice, bed = program_audio(HOSTILE_S)
    out = {}
    for name, script in (("clean", ""), ("hostile", HOSTILE_SCRIPT)):
        dd = os.path.join(d, name)
        os.makedirs(os.path.join(dd, "vendor", "gsap"))
        shutil.copy2(os.path.join(vendor, "gsap", "gsap.min.js"), os.path.join(dd, "vendor", "gsap", "gsap.min.js"))
        write_wav(os.path.join(dd, "assets", "voice", "narration-full.wav"), voice, 1)
        write_wav(os.path.join(dd, "assets", "bgm", "bed-ducked.wav"), bed.reshape(-1), 2)
        page = audio_page(HOSTILE_S, script)
        static = house_sounds.film_audio_problems(page, HOSTILE_S)
        if static:
            return {"id": "fixture-hostile-audio", "pass": False, "value": {"page": name, "static_check": static[:3]}}
        with open(os.path.join(dd, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(page)
        for f, obj in (("hyperframes.json", {"paths": {"blocks": "compositions", "assets": "assets"}, "authoringSkill": "promo-video"}),
                       ("meta.json", {"id": f"pv-engine-{name}", "name": f"pv-engine-{name}"})):
            with open(os.path.join(dd, f), "w", encoding="utf-8") as fh:
                json.dump(obj, fh)
        mp4 = os.path.join(dd, "renders", "fixture.mp4")
        rc, log = sh(NPX + ["render", "--quality", "draft", "--skill=promo-video", "--output", mp4], cwd=dd, timeout=900)
        if rc != 0 or not os.path.isfile(mp4):
            return {"id": "fixture-hostile-audio", "pass": False, "value": {"page": name, "render": log.strip()[-400:]}}
        out[name] = (dd, mp4, rendered_audio.check(dd, mp4, HOSTILE_S, [], []))
    clean, hostile = out["clean"][2], out["hostile"][2]
    if not clean["pass"]:
        return {"id": "fixture-hostile-audio", "pass": False, "value": {"clean": clean["value"]}}
    if not hostile["pass"]:
        return {"id": "fixture-hostile-audio", "pass": True, "value": {"flagged": True, "problems": hostile["value"]["problems"],
                                                                       "clean_worst_frame_db": clean["value"].get("worst_frame_db")}}
    same = rendered_audio.compare(rendered_audio.decode(out["hostile"][1], out["hostile"][0], HOSTILE_S),
                                  [("the clean render", 0, rendered_audio.decode(out["clean"][1], out["clean"][0], HOSTILE_S))], (0.0, 0.0))[1]
    if not same:
        return {"id": "fixture-hostile-audio", "pass": True, "value": {"flagged": False, "note": "the engine ignored the page's script"}}
    return {"id": "fixture-hostile-audio", "pass": False,
            "value": {"flagged": False, "note": "the engine played the script's sound and rendered-audio passed it", "differs": same[:3]}}


def measure(mp4, dur):
    import visual  # needs numpy and pillow
    checks = []
    info = visual.probe(mp4)
    checks.append({"id": "size", "pass": (info["width"], info["height"]) == (1920, 1080), "value": [info["width"], info["height"]]})
    checks.append({"id": "duration", "pass": abs(info["duration"] - dur) <= 1 / info["fps"] + 0.02, "value": info["duration"]})
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_name", "-of", "csv=p=0", mp4], capture_output=True, text=True)
    checks.append({"id": "audio-stream", "pass": bool(r.stdout.strip()), "value": r.stdout.strip()})
    stage = visual.luma(mp4, 0.5, [560, 240, 800, 400])
    checks.append({"id": "stage-lit", "pass": stage > 4.0, "value": round(stage, 2)})
    lg = visual.logo(mp4, 959, 2.7)
    checks.append({"id": "end-logo", "pass": bool(lg.get("found")) and lg["imbalance"] <= 12, "value": lg})
    cap = visual.luma(mp4, 2.0, [560, 920, 800, 100])
    checks.append({"id": "captions", "pass": cap > 8.0, "value": round(cap, 2)})
    return checks


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--keep", action="store_true")
    packs.brand_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    film = os.path.abspath(a.film)
    rc, out = sh(NPX + ["--version"], timeout=300)
    version = out.strip().splitlines()[-1] if rc == 0 else None
    rec = os.path.join(film, "renders", "engine.json")
    prev = json.load(open(rec, encoding="utf-8")) if os.path.isfile(rec) else {}
    checks = [{"id": "version", "pass": version is not None, "value": version}]
    d = tempfile.mkdtemp(prefix="pv-engine-")
    try:
        dur = fixture(d, film)
        for step in (["lint"], ["check"]):
            rc, out = sh(NPX + step, cwd=d)
            checks.append({"id": step[0], "pass": rc == 0, "value": out.strip()[-400:]})
        mp4 = os.path.join(d, "renders", "fixture.mp4")
        rc, out = sh(NPX + ["render", "--quality", "draft", "--skill=promo-video", "--output", mp4], cwd=d, timeout=900)
        checks.append({"id": "render", "pass": rc == 0 and os.path.isfile(mp4), "value": out.strip()[-400:]})
        if os.path.isfile(mp4):
            checks += measure(mp4, dur)
            import rendered_audio
            ra = rendered_audio.check(d, mp4, dur, [], [])
            checks.append({"id": "fixture-audio", "pass": ra["pass"], "value": ra["value"]})
        checks.append(hostile_audio(os.path.join(d, "audio-pages"), os.path.join(d, "vendor")))
    finally:
        if a.keep:
            print(f"fixture kept: {d}", file=sys.stderr)
        else:
            shutil.rmtree(d, ignore_errors=True)
    ok = all(c["pass"] for c in checks)
    res = {"version": version, "previous": prev.get("version"), "changed": bool(prev.get("version")) and prev.get("version") != version,
           "pass": ok, "checks": checks}
    os.makedirs(os.path.dirname(rec), exist_ok=True)
    with open(rec, "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1)
    print(json.dumps({k: res[k] for k in ("version", "previous", "changed", "pass")} | {"failed": [c["id"] for c in checks if not c["pass"]]}, indent=1))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
