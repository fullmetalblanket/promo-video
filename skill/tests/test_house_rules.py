"""The end-card stinger and the house rules from the first runs: the stinger's place in the bed and its checks (MU-5), the
end card's hold, the true-peak limiter, the bar-line edit that leaves the plan alone, the vertical refresh, the offload
script (QA-6), the stage kit's phone screen, float, floor depth and end card, and the trace checks on them.
Standard library; ffmpeg, numpy, node, Chrome and three.js where a class says so (skipped with a reason)."""
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/audio", "tests"):
    sys.path.insert(0, os.path.join(SKILL, d))
import layout_onsets  # noqa: E402
import make_vertical  # noqa: E402
import narration  # noqa: E402
import offload  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402
import stage_checks  # noqa: E402
import timing_checks  # noqa: E402
import house_sounds  # noqa: E402
import stinger  # noqa: E402
import text_check  # noqa: E402
from pinned_three import three_build, three_ready  # noqa: E402

ROOT_OWNED = os.path.join(SKILL, "tests", "root_owned_skill.py")
HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
SR = 48000


def chrome():
    for c in (os.environ.get("CHROME_BIN"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and os.path.isfile(c):
            return c
    return None


def read(rel):
    with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
        return fh.read()


NAMES_POLICY = "- **Names policy (SW-13):** the client and its event, each named as the demo data names it; nobody else is named"

class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-house-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if isinstance(data, bytes) else "w") as fh:
            fh.write(data)
        return p


# ---------------------------------------------------------------- the stinger file and its locked numbers

class TestTheStingerIsTheOperatorsFile(Tmp):

    def test_a_changed_missing_or_linked_file_is_refused(self):
        real = stinger.sound()
        at = lambda path: mock.patch.object(stinger, "sound", lambda b=None: dict(real, path=path))  # noqa: E731
        with open(real["path"], "rb") as fh:
            changed = self.write("stinger.mp3", fh.read() + b"\0")
        with at(changed), self.assertRaises(SystemExit):
            stinger.asset_bytes()
        gone = os.path.join(self.tmp, "gone.mp3")
        with at(gone), self.assertRaises(SystemExit):
            stinger.asset_bytes()
        os.symlink(real["path"], gone)
        with at(gone), self.assertRaises(SystemExit) as e:
            stinger.asset_bytes()
        self.assertNotIn("sha256", str(e.exception), "the real file behind a link is never read")


    def test_a_film_is_older_only_when_its_own_kit_has_no_version(self):
        film = os.path.join(self.tmp, "out", "videos", "acme")
        self.assertFalse(stinger.film_predates(film), "no kit yet: a new film")
        self.write("out/videos/acme/src/stage-kit.js", "export const PI = Math.PI;\n")
        self.assertTrue(stinger.film_predates(film))
        self.write("out/videos/acme/src/stage-kit.js", read("templates/stage-kit.js"))
        self.assertFalse(stinger.film_predates(film))
        self.write("out/videos/acme/src/stage-kit.js", b"export const PI = Math.PI; // \xff\xfe not utf-8\n")
        self.assertFalse(stinger.film_predates(film), "a kit that is not text is no reason to excuse a film: it is treated as new")
        os.remove(os.path.join(film, "src", "stage-kit.js"))
        os.symlink(os.path.join(SKILL, "templates", "stage-kit.js"), os.path.join(film, "src", "stage-kit.js"))
        with self.assertRaises(SystemExit):
            stinger.film_predates(film)

    def test_a_kit_with_no_version_line_gives_a_hint_and_decides_nothing(self):
        film = os.path.join(self.tmp, "out", "videos", "acme")
        self.assertEqual(stinger.older_hint(film), "")
        self.write("out/videos/acme/src/stage-kit.js", "export const PI = Math.PI;\n")
        hint = stinger.older_hint(film)
        self.assertIn("looks like a film scaffolded before stage kit version 2", hint)
        self.assertIn('the operator can add "older_film": true to the job file', hint)
        self.write("out/videos/acme/src/stage-kit.js", read("templates/stage-kit.js"))
        self.assertEqual(stinger.older_hint(film), "")
        os.remove(os.path.join(film, "src", "stage-kit.js"))
        os.symlink("/etc/hosts", os.path.join(film, "src", "stage-kit.js"))
        self.assertEqual(stinger.older_hint(film), "", "a planted link gives no hint and stops nothing")
        self.assertFalse(hasattr(stinger, "older_film"), "no function decides from the film's folder")
        # the kit file is read in one place, for the hint's wording
        for rel in ("scripts/promo.py", "scripts/qa/audio_check.py", "scripts/qa/run_qa.py", "scripts/qa/stage_checks.py",
                    "scripts/audio/music_bed.py", "scripts/audio/layout_onsets.py"):
            self.assertNotIn("film_predates", read(rel), rel)
        for rel in ("scripts/promo.py", "scripts/qa/stage_checks.py"):
            self.assertNotIn("older_hint", read(rel), rel)


# ---------------------------------------------------------------- the stinger in the bed, and its checks

def tone(path, seconds, hz=220.0, amp=0.25, channels=2):
    n = int(seconds * SR)
    frames = b"".join(struct.pack("<h", int(amp * 32767 * math.sin(2 * math.pi * hz * i / SR))) * channels for i in range(n))
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(frames)


# ---------------------------------------------------------------- the narration's true peak

@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (the narration's true-peak limiter)")
class TestNarrationTruePeak(Tmp):
    def between_samples(self, name, amp, seconds=4):
        """A 12 kHz tone sampled 45 degrees off its peaks: every sample is amp x 0.707, the wave between them reaches amp."""
        p = os.path.join(self.tmp, "film", "voice-work", name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        frames = b"".join(struct.pack("<h", int(amp * 32767 * math.sin(math.pi / 2 * i + math.pi / 4))) for i in range(seconds * SR))
        with wave.open(p, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(frames)
        return p

    def test_a_take_whose_peaks_fall_between_the_samples_is_limited_again(self):
        F = os.path.join(self.tmp, "film")
        src = self.between_samples("assembled.wav", 0.5)
        out = os.path.join(F, "assets", "voice", "narration-full.wav")
        base = narration.loudness(src, F)[0]
        # asked for the loudness this tone has at amplitude 0.97: no sample passes the limiter's 0.84, the wave does
        _, _, _, peak, limited = narration.master(src, out, F, base + 20 * math.log10(0.97 / 0.5))
        self.assertTrue(limited)
        self.assertLessEqual(peak, narration.TRUE_PEAK_MAX_DBTP)
        self.assertLessEqual(narration.loudness(out, F)[1], -0.5)

    def test_a_take_already_under_the_gate_gets_the_chain_it_always_had(self):
        F = os.path.join(self.tmp, "film")
        src = self.between_samples("assembled.wav", 0.5)
        out = os.path.join(F, "assets", "voice", "narration-full.wav")
        base = narration.loudness(src, F)[0]
        _, gain, _, peak, limited = narration.master(src, out, F, base - 6)
        self.assertFalse(limited)
        self.assertLessEqual(peak, -0.5)
        ref = os.path.join(self.tmp, "ref.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-af",
                        f"highpass=f=60,volume={gain}dB,alimiter=limit=0.84:attack=3:release=60:level=disabled",
                        "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", ref], check=True)
        with wave.open(ref) as a, wave.open(out) as b:
            self.assertEqual(a.readframes(a.getnframes()), b.readframes(b.getnframes()))


# ---------------------------------------------------------------- the three tap sounds and a clip's own audio (MU-10, MU-11)

class TestTheTapSoundsAreTheOperatorsFiles(Tmp):


    def test_a_plans_clip_windows_are_validated_and_capped(self):
        plan = {"cuts": [0, 4, 9, 14, 20.95]}
        row = {"shot": 2, "after": 0.5, "seconds": 4, "file": "capture/clips/a.mp4"}
        self.assertEqual(house_sounds.from_plan(dict(plan, clip_audio=[row]))["clip_audio"],
                         [{"from": 4.5, "to": 8.5, "file": "capture/clips/a.mp4", "clip_from": 0}])
        for change in ({"file": "/etc/hosts"}, {"file": "../x.mp4"}, {"file": "a/../../x.mp4"}, {"file": 3}, {"file": ""}, {"seconds": 0.2},
                       {"seconds": 61}, {"seconds": "4"}, {"seconds": 12}, {"clip_from": -1}, {"clip_from": "0"}, {"shot": 4}):
            with self.assertRaises(ValueError, msg=str(change)):
                house_sounds.from_plan(dict(plan, clip_audio=[dict(row, **change)]))
        with self.assertRaises(ValueError):
            house_sounds.from_plan(dict(plan, clip_audio=[row] * (house_sounds.MAX_CLIPS + 1)))
        sys.path.insert(0, os.path.join(SKILL, "scripts", "brief"))
        import preview_media
        self.assertEqual(house_sounds.CLIP_CODECS, preview_media.CLIP_CODECS, "a clip's audio is decoded with its picture's decoder list")
        src = read("scripts/house_sounds.py")
        for name in ("a.mp4", "a.MOV", "a", "a.png", "a.WEBP", "a.jpg", "a.jpeg", "a.gif"):
            self.assertEqual(house_sounds.CLIP_DEMUXERS.get(os.path.splitext(name)[1].lower(), "mov"), preview_media.pinned_demuxer(name), name)
        self.assertIn('guard = ["-f", CLIP_DEMUXERS.get(os.path.splitext(path)[1].lower(), "mov"), "-protocol_whitelist", "file",\n'
                      '             "-codec_whitelist", CLIP_CODECS]', src)
        self.assertEqual(src.count("*guard"), 2, "the probe and the decode both carry the pinned demuxer and whitelists")
        self.assertIn("safe_io.check_input(os.path.join(top, rel), top, CLIP_MAX_BYTES)", src)
        self.assertIn('"-af", f"aresample={SR},atrim=end_sample={n}"', src)
        self.assertNotIn("capture_output", src, "nothing a decoder writes is buffered whole")
        self.assertEqual(src.count("subprocess."), 4, "one Popen, its three DEVNULL and PIPE handles, and no other call")
        self.assertIn('env={"PATH": os.defpath}', src)

    def test_a_decoders_output_is_read_to_a_limit_and_then_it_is_stopped(self):
        import time
        t0 = time.monotonic()
        status, data = house_sounds._capped(["yes"], 100000)
        self.assertEqual((status, len(data)), (0, 100000), "an endless writer is stopped at the limit")
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(house_sounds._capped(["sh", "-c", "echo ok; echo loud 1>&2; exit 3"], 4096), (3, b"ok\n"))
        self.assertEqual(house_sounds._capped(["sh", "-c", "echo $HOME"], 4096), (0, b"\n"), "a bare environment")
        old = house_sounds.CLIP_TIMEOUT_S
        house_sounds.CLIP_TIMEOUT_S = 0.3
        try:
            with self.assertRaises(ValueError):
                house_sounds._capped(["sleep", "30"], 4096)
        finally:
            house_sounds.CLIP_TIMEOUT_S = old

    def test_a_films_page_plays_bed_and_voice_alone(self):
        page = read("templates/index.template.html").replace("__DUR__", "77.35")
        probs = lambda html: house_sounds.film_audio_problems(html, 77.35)
        self.assertEqual(probs(page), [])
        self.assertEqual(probs(page.replace('data-duration="77.35"', 'data-duration="77.354"')), [], "within 0.01 s")
        self.assertEqual(probs(page + '<video muted src="assets/clip.mp4"></video><VIDEO src=a muted>'), [])
        for extra in ('<audio src="assets/sfx/whoosh.wav" data-start="3"></audio>', "<AUDIO SRC=assets/sfx/pop.wav>",
                      '<audio id="el-bgm" src="assets/bgm/bed-ducked.wav"></audio>', '<audio id="el-voice" src="assets/sfx/pop.wav"></audio>',
                      '<video src="assets/clip.mp4"></video>', '<video muted><source src="assets/sfx/pop.wav"></video>',
                      '<video class="muted" src="assets/clip.mp4"></video>', '<video data-x="muted" src=a>', "<video src='a muted'>"):
            self.assertTrue(probs(page + extra), extra)
        self.assertEqual(len(probs("<html></html>")), 3, "the template's two and its root host are required")
        # MU-9: the designed sound of an impact can be an element of its own, one per planned impact, near it and away from every tap
        hit = '<audio id="el-lid" src="assets/sfx/lid.wav" data-start="1.1" data-duration="2" data-track-index="12" data-volume="0.8"></audio>'
        planned = lambda html, impacts, taps=(): house_sounds.film_audio_problems(html, 77.35, impacts, taps)
        self.assertEqual(planned(page + hit, [1.2]), [])
        self.assertTrue(planned(page + hit, []), "no impact is planned")
        self.assertTrue(planned(page + hit, [9.0]), "not at a planned impact")
        self.assertTrue(planned(page + hit + hit.replace("el-lid", "el-two"), [1.2]), "one sound for each planned impact")
        self.assertTrue(planned(page + hit, [1.2], [1.9]), "it would sound where a declared tap's own sound plays: no other tap sound")
        self.assertEqual(planned(page + hit, [1.2], [9.0]), [])
        for change in (("assets/sfx/lid.wav", "assets/bgm/lid.wav"), ("assets/sfx/lid.wav", "assets/sfx/../voice/x.wav"),
                       ('data-start="1.1"', 'data-start="x"'), (' data-start="1.1"', "")):
            self.assertTrue(planned(page + hit.replace(*change), [1.2]), change)
        tag = lambda rest: page.replace('<audio id="el-bgm" src="assets/bgm/bed-ducked.wav"', "<audio " + rest)
        self.assertEqual(probs(tag('id="el-bgm" src="assets/bgm/bed-ducked.wav"')), [])
        for rest, why in (('src="assets/sfx/pop.wav" id="el-bgm" src="assets/bgm/bed-ducked.wav"', "a browser plays the first src"),
                          ('id="el-bgm" src="assets/bgm/bed-ducked.wav" data-volume="0.2"', "a browser uses the first data-volume")):
            self.assertIn("a audio element that repeats an attribute", probs(tag(rest)), why)
        self.assertTrue(probs(tag('id="el-bgm" SRC="assets/sfx/pop.wav" src="assets/bgm/bed-ducked.wav"')), "an upper-case name")
        self.assertTrue(probs(page + '<video muted src=a muted=false>'), "a repeated attribute on a video")
        for hidden in ('<audio src="tap.mp3" autoplay title="<">', "<video src=a title='<'>", "<audio src=tap.mp3 autoplay"):
            self.assertTrue(any("cannot be read" in p for p in probs(page + hidden)), hidden)
        self.assertTrue(probs(page + '<audio src="tap.mp3" autoplay title=">">'), "a > in a quoted value is part of it: still not the template's")
        self.assertTrue(probs(page + "<source src=a>" * 300), "more tags than are parsed")
        bed = 'id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="77.35" data-track-index="11" data-volume="1"'
        self.assertIn(bed, page)
        for change, why in ((("assets/bgm/bed-ducked.wav", "assets/bgm/other.wav"), "another file"), (('data-volume="1"', 'data-volume="0.5"'), "re-levelled"),
                            (('data-start="0"', 'data-start="0.4"'), "moved"), (('data-duration="77.35"', 'data-duration="70"'), "cut short"),
                            (('data-duration="77.35"', 'data-duration="x"'), "no length"), ((' data-volume="1"', ""), "no volume"),
                            (('data-volume="1"', 'data-volume="1" volume="0.2"'), "an attribute the template does not have"),
                            (('data-volume="1"', 'data-volume="1" muted'), "muted"), (('data-volume="1"', 'data-volume="1" data-gain="-6"'), "a gain")):
            self.assertTrue(probs(page.replace(bed, bed.replace(*change))), why)
        voice = bed.replace("el-bgm", "el-voice").replace("bgm/bed-ducked", "voice/narration-full").replace('"11"', '"10"')
        self.assertIn(voice, page)
        self.assertTrue(probs(page.replace(voice, voice.replace('data-volume="1"', 'data-volume="0.5"'))), "the voice re-levelled")
        for limit in ("hyperframes@latest", "in a comment, in raw text or", "rendered_audio.py", "reconcile",
                      "hidden copy can stand in"):
            self.assertIn(limit, read("scripts/house_sounds.py"))
            self.assertIn(limit, read("references/qa.md"))
        qa = read("scripts/qa/run_qa.py")
        self.assertIn("if not (extra and older):\n        chk(*film_audio[:2], not extra, *film_audio[2:])", qa)
        self.assertIn('"audio:end-line-start"', qa, "the older-film hint reaches the closing-line check")
        # an audio-only round (QA-3) changes the mix, and the mix is the page: the check runs before that branch and its
        # row replaces the last full QA's
        self.assertLess(qa.index("house_sounds.film_index_problems("), qa.index("    if a.audio_only:"))
        sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
        import run_qa
        prior = {"failed": [], "checks": [{"id": "film-audio", "pass": True}, {"id": "holds", "pass": True}]}
        rows, _ = run_qa.audio_only(prior, [{"id": "film-audio", "pass": False}], [], True)
        self.assertEqual([(r["id"], r["pass"]) for r in rows], [("holds", True), ("film-audio", False), ("frames-unchanged", True)])

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (an impact sound's file is decoded to measure it)")
    def test_an_impact_sounds_file_is_a_plain_file_at_most_the_bound_long(self):
        def wav(rel, seconds):
            p = os.path.join(self.tmp, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with wave.open(p, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SR)
                w.writeframes(b"\x00\x00" * int(seconds * SR))
        page = read("templates/index.template.html").replace("__DUR__", "77.35") + TestTheFilmPageIsReadAsABrowserReadsIt.HIT
        one = {"id": "el-lid", "src": "assets/sfx/lid.wav"}
        self.assertTrue(house_sounds.sfx_problems(self.tmp, [one]), "no file")
        wav("assets/sfx/lid.wav", 2.0)
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [one]), [])
        self.assertEqual(house_sounds.film_page_problems(self.tmp, page.encode("utf-8"), 77.35, [1.2]), [])
        wav("assets/sfx/long.wav", 4.0)
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/long.wav")]),
                         ["the impact sound assets/sfx/long.wav: the file plays over 3 s"])
        self.assertTrue(house_sounds.film_page_problems(self.tmp, page.replace("lid.wav", "long.wav").encode("utf-8"), 77.35, [1.2]),
                        "a 2 s element over a 4 s file")
        os.symlink(os.path.join(self.tmp, "assets", "sfx", "lid.wav"), os.path.join(self.tmp, "assets", "sfx", "link.wav"))
        self.assertTrue(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/link.wav")]), "a link")
        self.write("assets/sfx/x.ogg", b"OggS")
        self.assertTrue(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/x.ogg")]), "an unpinned format")
        self.write("assets/sfx/junk.wav", b"not a wav")
        self.assertTrue(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/junk.wav")]), "not audio")
        self.write("index.html", page)
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "house_sounds.py"), "--page", os.path.join(self.tmp, "index.html")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([json.loads(x)["id"] for x in r.stdout.splitlines()], ["el-voice", "el-bgm", "el-lid"])
        os.unlink(os.path.join(self.tmp, "index.html"))
        self.write("real.html", page)
        os.symlink(os.path.join(self.tmp, "real.html"), os.path.join(self.tmp, "index.html"))
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "house_sounds.py"), "--page", os.path.join(self.tmp, "index.html")],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(r.stdout.startswith("problem: "), r.stdout)
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("python3 scripts/house_sounds.py --page <film>/index.html", read("references/qa.md"))
        self.assertIn("atrim=duration=<s>", read("references/qa.md"))

    def test_each_declared_tap_needs_a_kit_touch_in_the_trace_and_each_touch_a_declared_tap(self):
        def row(touches, declared, older=False):
            checks, warnings = stage_checks.evaluate({"fps": 30, "stage": {"kit": 2, "touches": touches}}, {"taps": []}, older, "", declared)
            return {c["id"]: c for c in checks}.get("tap-touches"), {w["id"] for w in warnings}
        ok, _ = row([2.0, 9.25], [2.03, 9.2])
        self.assertEqual((ok["pass"], ok["rule"]), (True, "MU-10"))
        self.assertEqual(row([], [])[0], None, "a film with no taps has nothing to check")
        for touches, declared, why in (([], [2.0], "the touch was not drawn with the kit"), ([2.3], [2.0], "the picture touches 0.3 s late"),
                                       ([2.0, 5.0], [2.0], "an undeclared touch makes no sound"), ([2.0], [2.0, 5.0], "a sound with no touch")):
            got, _ = row(touches, declared)
            self.assertFalse(got["pass"], why)
        got, warned = row([], [2.0], older=True)
        self.assertEqual((got, "tap-touches" in warned), (None, True), "an older film: a warning")
        kit = read("templates/stage-kit.js")
        self.assertIn("export const tapTimes = ", kit)
        self.assertIn("obj.userData.pvTouch = { at: [at[0], at[1], at[2]] };", kit)
        self.assertIsNone(re.search(r"__\w*Touches", kit + read("scripts/qa/trace.mjs")), "no touch is recorded from the declared time")
        starter = read("templates/film.starter.js")
        self.assertIn("const TAPS = tapTimes(TIMING);", starter)
        self.assertIn("touchProp(toucher, t, TAPS, ", starter)
        self.assertIn("toucher.add(new THREE.Mesh(", starter, "the group the kit places holds a visible prop")
        self.assertNotIn("tapContact", starter, "the starter's touch is the kit's placement, not a value it can throw away")
        self.assertIn('"taps": first_taps(timing, brand)', read("scripts/film/new_film.py"), "PS-3: a pack's not-first tap never opens the app")


    def test_only_the_job_file_makes_a_film_older_for_the_house_sounds(self):
        for rel in ("scripts/house_sounds.py", "scripts/audio/music_bed.py", "scripts/qa/audio_check.py"):
            self.assertNotIn("environ", read(rel), rel)
        bed = read("scripts/audio/music_bed.py")
        self.assertIn('if a.end == "stinger":\n        meta["stinger"] = end_stinger(ducked, T["cuts"][-2], DUR)\n        house = add_house_sounds(', bed)
        self.assertNotIn("older_film", read("scripts/house_sounds.py"))


class TestTheFilmPageIsReadAsABrowserReadsIt(Tmp):
    """film-audio (MU-10, MU-9): every tag read as an HTML parser reads it, and an impact sound held to every element check."""
    HIT = ('<audio id="el-lid" src="assets/sfx/lid.wav" data-start="1.1" data-duration="2" data-track-index="12" '
           'data-volume="0.8"></audio>')
    BED = 'id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="77.35" data-track-index="11" data-volume="1"'

    def setUp(self):
        super().setUp()
        self.page = read("templates/index.template.html").replace("__DUR__", "77.35")
        self.assertIn(self.BED, self.page)

    def probs(self, html, impacts=(), taps=(), dur=77.35):
        return house_sounds.film_audio_problems(html, dur, list(impacts), list(taps))

    def sound(self, start, length, track="12", **change):
        a = {"id": f"el-sfx{track}", "src": "assets/sfx/lid.wav", "data-start": start, "data-duration": length,
             "data-track-index": track, "data-volume": "0.8", **change}
        return "<audio " + " ".join(f'{k}="{v}"' for k, v in a.items() if v is not None) + "></audio>"

    def test_an_impact_sound_passes_every_element_check(self):
        self.assertEqual(self.probs(self.page + self.HIT, [1.2]), [])
        for change, why in ((("0.8", "8"), "too loud"), (('data-volume="0.8"', 'data-volume="0"'), "silent"),
                            (('data-volume="0.8"', 'data-volume="nan"'), "not a number"), ((' data-volume="0.8"', ""), "no volume"),
                            (('data-duration="2"', 'data-duration="60"'), "a minute long"),
                            (('data-duration="2"', 'data-duration="3.5"'), "over the bound"), ((' data-duration="2"', ""), "no length"),
                            ((' data-volume', ' loop data-volume'), "loops"), ((' data-volume', ' muted data-volume'), "muted"),
                            ((' data-volume', ' data-gain="6" data-volume'), "a gain"), ((' data-track-index="12"', ""), "no track"),
                            (('"12"', '"11"'), "the bed's track"), (('"12"', '"10"'), "the voice's track"), (('"12"', '"012"'), "a padded track"),
                            (('"12"', '"0"'), "track 0"), (('"12"', '"1000"'), "past 999"),
                            (('data-start="1.1"', 'data-start="1_0"'), "a start JS reads as 1")):
            self.assertTrue(self.probs(self.page + self.HIT.replace(*change), [1.2]), why)
        for src in ("assets/sfx/%2e%2e/bgm/bed-ducked.wav", "assets/sfx/a/b.wav", "assets/sfx/x.wav?v=1",
                    "assets/sfx/&#46;&#46;/bgm/bed-ducked.wav", "assets/sfx/.hidden.wav", "assets/sfx/"):
            self.assertTrue(self.probs(self.page + self.HIT.replace("assets/sfx/lid.wav", src), [1.2]), src)
        self.assertEqual(self.probs(self.page + self.sound("1.1", "3"), [1.2]), [], "exactly at the bound")

    def test_an_impact_sound_plays_inside_the_film_and_clear_of_every_tap(self):
        self.assertTrue(self.probs(self.page + self.sound("4.5", "3"), [5.0], [7.0]),
                        "starts far from the tap but plays over it")
        self.assertEqual(self.probs(self.page + self.sound("4.5", "2.4"), [5.0], [8.0]), [], "ends just before the tap's guard")
        self.assertTrue(self.probs(self.page + self.sound("76.5", "2"), [77.0]), "runs past the film's end")
        self.assertTrue(self.probs(self.page + self.sound("1_0", "0.5"), [10.0], [1.5]),
                        "the gate would read 10 s where a browser reads 1 s, on the tap")

    def test_each_impact_admits_one_sound_of_its_own(self):
        self.assertTrue(self.probs(self.page + self.sound("4.5", "1") + self.sound("4.9", "1", track="13"), [5, 30]),
                        "two sounds on one impact")
        self.assertTrue(self.probs(self.page + self.sound("4.5", "1") + self.sound("29.5", "1"), [5, 30]),
                        "two impact sounds on one track")
        self.assertEqual(self.probs(self.page + self.sound("5.08", "0.3") + self.sound("4.2", "0.3", track="13"), [5.0, 5.5]), [],
                         "a real matching, not the nearest impact first")

    def test_a_tag_is_read_whole_as_a_browser_reads_it(self):
        bed = lambda rest: self.page.replace(self.BED, rest)
        hidden = self.BED.replace(' data-track-index="11"', "") + ' data-track-index=">" muted loop'
        self.assertTrue(self.probs(bed(hidden)), "a > inside a quoted value hides muted and loop")
        self.assertEqual(self.probs(self.page + '<video muted title=">" src="assets/clip.mp4"></video>'), [])
        self.assertEqual(self.probs(self.page + '<video title=">" muted src=a>'), [], "the > is part of the title")
        self.assertTrue(self.probs(self.page + '<video src="assets/clip.mp4" a"=" muted ">'), "a quote in a name")
        self.assertTrue(self.probs(bed(self.BED.replace(' data-start="0"', ' data-start="0"'))), "NBSP is not whitespace")
        self.assertTrue(self.probs(self.page + "<video src=a muted>"), "NBSP is part of an unquoted value")
        self.assertTrue(self.probs(self.page + '<video src="a"muted>'), "no whitespace after a quoted value")
        self.assertTrue(self.probs(bed(self.BED.replace("data-track-index", "data-tracK-index"))),
                        "names are lower-cased A-Z only: a Kelvin sign is not a k")
        self.assertTrue(self.probs(self.page + '<base href="other/">'), "a <base> moves every src")
        self.assertTrue(any("cannot be read" in p for p in self.probs(self.page + '<audio id=x src="assets/sfx/a.wav')))
        self.assertTrue(any("cannot be read" in p for p in self.probs(self.page + "<video muted " + "a=b " * 40 + ">")))
        twelve = read("templates/index.template.html").replace("__DUR__", "12")
        bed12 = '<audio id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="12" data-track-index="11" data-volume="1">'
        self.assertIn(bed12, twelve)
        self.assertEqual(self.probs(twelve, dur=12), [])
        for tag in ("<audio src=\"assets/bgm/bed-ducked.wav\" data-start=\"0\" data-duration=\"12\" "
                    "id=el-bgm'data-track-index=\" data-volume=0.05 \" data-volume=\"1\">",
                    "<audio id=el-bgm'data-track-index=\" src=assets/tap.mp3 data-start=3 \" src=\"assets/bgm/bed-ducked.wav\" "
                    "data-start=\"0\" data-duration=\"12\" data-volume=\"1\">"):
            self.assertTrue(self.probs(twelve.replace(bed12, tag), dur=12), tag)

    def test_every_number_means_the_same_to_the_gate_and_to_a_browser(self):
        twelve = read("templates/index.template.html").replace("__DUR__", "12")
        for value, dur in (("1_2", 12), ("７７.３５", 77.35), (" 12", 12), ("1e1", 10)):
            self.assertTrue(self.probs(twelve.replace('data-duration="12"', f'data-duration="{value}"'), dur=dur), value)
        self.assertTrue(self.probs(self.page.replace(self.BED, self.BED.replace('"11"', '"1_1"'))), "a track index JS reads as 1")
        long = read("templates/index.template.html").replace("__DUR__", str(77 + 1 / 3))
        self.assertEqual(self.probs(long, dur=77 + 1 / 3), [], "a str(float) length new_film.py writes")
        self.assertIn('data-duration="77.33333333333333"', long)

    def test_an_undeclared_ambience_element_fails(self):
        amb = ('<audio id="el-amb" src="assets/ambience/crowd.wav" data-start="0" data-duration="77.35" data-track-index="12" '
               'data-volume="0.2"></audio>')
        self.assertTrue(self.probs(self.page + amb))
        self.assertTrue(self.probs(self.page + amb, [1.2]))
        self.assertTrue(self.probs(self.page + amb.replace("assets/ambience/", "assets/sfx/").replace('data-start="0"', 'data-start="0.5"'), [1.2]),
                        "an ambience file in assets/sfx/ for the whole film fails on the length bound")
        self.assertTrue(self.probs(self.page + amb.replace('id="el-amb"', 'id="op-ambience"').replace("assets/ambience/crowd", "assets/sfx/op-ambience")),
                        "an op- layer the job does not declare (test_sound_layers.TestSoundLayersInTheFilm, declared and hashed)")

    def test_the_page_is_read_whole_and_as_utf8(self):
        self.assertEqual(house_sounds.page_text(b"\xef\xbb\xbf<p>x</p>"), ("<p>x</p>", None))
        for data, why in (("<audio>".encode("utf-16"), "UTF-16 with its byte order mark"), (b"\xff\xfe<\x00a\x00", "UTF-16LE"),
                          (b"<p>\x00</p>", "a NUL"), (b"<p>\xc3(</p>", "not UTF-8"), (b"\x1b$B<audio>", "an ISO-2022-JP shift")):
            text, problem = house_sounds.page_text(data)
            self.assertEqual((text, problem), (None, "the page is not plain UTF-8"), why)
        page = self.page.encode("utf-8")
        big = page + b" " * (house_sounds.PAGE_MAX_BYTES + 1 - len(page))
        self.assertEqual(house_sounds.film_page_problems(self.tmp, big, 77.35),
                         ["the page is longer than 4 MB and cannot be checked whole"])
        self.assertEqual(house_sounds.film_page_problems(self.tmp, page, 77.35), [])
        self.assertEqual(house_sounds.film_page_problems(self.tmp, self.page.encode("utf-16"), 77.35), ["the page is not plain UTF-8"])
        qa = read("scripts/qa/run_qa.py")
        self.assertNotIn('open(os.path.join(F, "index.html")', qa)
        self.assertIn("extra = house_sounds.film_index_problems(\n        F, T[\"DUR\"],", qa)

    def test_the_reader_is_linear_on_a_hostile_page(self):
        import time
        for html in ("<audio" + " " * 2_000_000 + '"', "<audio " + "a=b " * 500_000, ("<audio " + " " * 1000) * 2000,
                     "<video title=\"" + ">" * 2_000_000):
            t0 = time.monotonic()
            self.assertTrue(self.probs(html))
            self.assertLess(time.monotonic() - t0, 2.0, html[:20])

    def test_hostile_numbers_never_crash_the_gate(self):
        self.assertFalse(house_sounds.number(10 ** 400))
        self.assertTrue(house_sounds.number(10 ** 6) and house_sounds.number(1.5) and house_sounds.number(0))
        self.assertFalse(house_sounds.number(True) or house_sounds.number(float("inf")) or house_sounds.number("1"))
        self.assertTrue(self.probs(self.page, [10 ** 400], [10 ** 400]) == [])
        self.assertTrue(house_sounds.film_audio_problems(self.page, 10 ** 400))
        sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
        import run_qa
        prior = {"failed": [], "checks": [{"id": "holds", "pass": True}], "warnings": [{"id": "film-audio", "value": ["old"]}]}
        _, warns = run_qa.audio_only(prior, [], [{"id": "film-audio", "value": ["new"]}], True)
        self.assertEqual([w["value"] for w in warns if w["id"] == "film-audio"], [["new"]], "the round's own warning replaces the last")


class TestTheFilmPageIsJudgedAsTheRendererPlacesIt(Tmp):
    """film-audio judged by the model HyperFrames 0.10.0 builds (collectRenderMedia, parseAudioElements,
    parseMasterFxChain over linkedom, which keeps attribute names as written). Each page below that fails was checked
    against that code: it plays a track, a window or a level the page's own audio tags do not admit."""
    HIT = TestTheFilmPageIsReadAsABrowserReadsIt.HIT
    BGM = ('<audio id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="12" data-track-index="11" '
           'data-volume="1"></audio>')
    VOICE = BGM.replace("el-bgm", "el-voice").replace("bgm/bed-ducked", "voice/narration-full").replace('"11"', '"10"')
    ROOT = '<div id="root" data-composition-id="main" data-start="0" data-duration="12"'

    def setUp(self):
        super().setUp()
        self.page = read("templates/index.template.html").replace("__DUR__", "12")
        for part in (self.BGM, self.VOICE, self.ROOT):
            self.assertIn(part, self.page)

    def probs(self, html, impacts=(), taps=()):
        return house_sounds.film_audio_problems(html, 12, list(impacts), list(taps))

    def around_bed(self, before, after="</div>"):
        return self.page.replace(self.BGM, before + self.BGM + after)

    def test_the_template_and_a_checked_impact_pass(self):
        self.assertEqual(self.probs(self.page), [])
        hit = self.HIT.replace('data-start="1.1"', 'data-start="3.5"')
        self.assertEqual(self.probs(self.page.replace(self.BGM, self.BGM + hit), [4.0]), [])
        self.assertEqual(self.probs(self.page.replace("<body>", '<body><div class="lbl" id="lbl-a" data-start="2">')), [],
                         "a label's own timing moves no audio")

    def test_an_upper_case_attribute_name_fails(self):
        video = '<video id="v" src="assets/clip.mp4" data-start="0" data-duration="5" data-has-audio="true" data-volume="4" MUTED>'
        self.assertTrue(self.probs(self.page + video), "the renderer reads no muted and adds track v-audio at volume 4")
        hit = self.HIT.replace('data-start="1.1"', 'DATA-START="3.5"')
        self.assertTrue(self.probs(self.page.replace(self.BGM, self.BGM + hit), [4.0], [0.5]),
                        "the renderer reads no data-start and plays it at 0 s, over the tap")
        self.assertTrue(self.probs(self.page.replace(self.BGM, self.BGM.replace("data-volume", "Data-Volume"))))

    def test_nothing_around_an_element_moves_cuts_drops_or_re_levels_it(self):
        sub = '<div data-composition-id="sub" data-start="5" data-duration="3">'
        for page, why in (
                (self.around_bed(sub), "a: a host moves the bed to 5-8 s"),
                (self.page.replace(self.VOICE, '<div data-composition-id="sub" data-start="6" data-duration="1"><img id="el-bgm" '
                                               'src="x.png"></div>' + self.VOICE), "b: the first el-bgm sets the bed's window"),
                (self.around_bed("<div data-hidden>"), "c: a hidden ancestor drops the bed"),
                (self.around_bed("<div DATA-HIDDEN>"), "c: in any case"),
                (self.page.replace(self.ROOT, self.ROOT + """ data-fx-chain='{"version":1,"nodes":[{"type":"delay"},{"type":"gain"}]}'"""),
                 "d: the root's FX chain is the master bus"),
                (self.page.replace(self.BGM, self.BGM.replace("<audio", "<audio data-automation='{}'")), "automation"),
                (self.page + '<hf-audio-group id="g" data-volume="4"></hf-audio-group>', "an audio group"),
                (self.around_bed('<div data-composition-src="x.html" data-start="5" data-duration="3">'), "a host by its src"),
                (self.around_bed('<div data-composition-file="x.html">'), "a host by its file"),
                (self.page.replace(self.BGM, '<div data-composition-id="s" data-start="6" data-duration="1"><img src="x.png" '
                                             'data-hf-render-id="el-bgm"></div>' + self.BGM), "a render id"),
                (self.page.replace(self.BGM, '<div id="el-bgm"></div>' + self.BGM), "a second element with the bed's id"),
                (self.page.replace(self.BGM, '<p ID=el-voice></p>' + self.BGM), "the voice's id, any case, unquoted"),
                (self.page.replace(self.BGM, '<img src="x.png" id="el&#45;bgm">' + self.BGM), "an id the parser decodes to el-bgm"),
                (self.page.replace('data-composition-src="compositions/captions.html" data-start="0"',
                                   'data-composition-src="compositions/captions.html" data-start="4"'), "the captions host moved"),
                (self.page.replace(self.ROOT, self.ROOT + ' data-media-start="2"'), "a host's in-point shifts what it holds"),
                (self.page.replace(self.ROOT, self.ROOT.replace('"12"', '"6"')), "the root cut short"),
                (self.page.replace(self.ROOT, self.ROOT.replace("data-composition-id", "DATA-COMPOSITION-ID")), "a host name in capitals"),
                (self.page.replace(self.ROOT, self.ROOT.replace(' data-composition-id="main"', "")), "no root host"),
                (self.page.replace("<body>", "<body><!-- data-composition-id -->"), "a host mark the gate cannot place")):
            self.assertTrue(self.probs(page), why)
        hit = self.HIT.replace('data-start="1.1"', 'data-start="3.5"')
        self.assertTrue(self.probs(self.page.replace(self.BGM, self.BGM + hit + '<i id="el-lid"></i>'), [4.0]),
                        "an impact's id twice")

    def test_an_audio_element_is_a_template_one_or_a_checked_impact(self):
        for extra in ('<audio id="el-x" data-start="0" data-duration="12" data-volume="1" data-track-index="1"></audio>',
                      '<audio data-start="0" data-duration="12" data-volume="1"></audio>'):
            self.assertTrue(self.probs(self.page + extra), extra)

    def test_the_new_checks_are_linear_on_a_hostile_page(self):
        import time
        for html in (self.page + "data-composition-" * 500_000, self.page + ' id="' * 500_000, self.page + " id=" + " " * 2_000_000,
                     self.page + ' id="' + "x" * 2_000_000, self.page + " data-composition-id" + "<" * 2_000_000):
            t0 = time.monotonic()
            self.probs(html)
            self.assertLess(time.monotonic() - t0, 2.0, html[-20:])

    def test_a_fifo_or_link_in_place_of_a_read_file_is_refused_without_waiting(self):
        os.makedirs(os.path.join(self.tmp, "assets", "sfx"))
        fifo = os.path.join(self.tmp, "assets", "sfx", "a.wav")
        os.mkfifo(fifo)
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import safe_io\n"
                "try:\n    safe_io.check_input(sys.argv[2], sys.argv[3])\nexcept safe_io.UnsafePath as e:\n    print(e)")
        r = subprocess.run([sys.executable, "-c", code, os.path.join(SKILL, "scripts"), fifo, self.tmp],
                           capture_output=True, text=True, timeout=20)
        self.assertIn("not a regular file", r.stdout, r.stderr)
        self.write("real.html", self.page)
        for make in (lambda p: os.mkfifo(p), lambda p: os.symlink(os.path.join(self.tmp, "real.html"), p),
                     lambda p: os.link(os.path.join(self.tmp, "real.html"), p)):
            idx = os.path.join(self.tmp, "index.html")
            make(idx)
            got = house_sounds.film_index_problems(self.tmp, 12)
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("index.html cannot be read safely: refusing "), got)
            os.unlink(idx)
        self.write("index.html", self.page)
        self.assertEqual(house_sounds.film_index_problems(self.tmp, 12), [])

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (an impact sound's file is probed)")
    def test_an_impact_sounds_file_is_one_audio_stream_in_the_format_its_name_says(self):
        def m4a(name, *streams):
            p = os.path.join(self.tmp, "assets", "sfx", name)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            cmd = ["ffmpeg", "-v", "error", "-y"]
            for f in streams:
                cmd += ["-f", "lavfi", "-i", f"sine=f={f}:d=1"]
            subprocess.run(cmd + [x for i in range(len(streams)) for x in ("-map", str(i))] + ["-c:a", "aac", p], check=True)
            return {"id": "el-lid", "src": "assets/sfx/" + name}
        one = m4a("one.m4a", 440)
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [one]), [])
        p = os.path.join(self.tmp, one["src"])
        with open(p, "rb") as fh:
            data = fh.read()
        self.assertEqual(data[4:8], b"ftyp")
        with open(p, "wb") as fh:
            fh.write(data[:4] + b"free" + data[8:])  # the mov demuxer skips it; a reader by content may not take it as mp4
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [one]), ["the impact sound assets/sfx/one.m4a: its bytes are not a .m4a file"])
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [m4a("two.m4a", 440, 880)]),
                         ["the impact sound assets/sfx/two.m4a: it must hold exactly one audio stream"])
        self.write("assets/sfx/x.wav", b"RIFX" + b"\x00" * 60)
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/x.wav")]),
                         ["the impact sound assets/sfx/x.wav: its bytes are not a .wav file"])
        self.write("assets/sfx/y.wav", b"RIFF\x24\x00\x00\x00WAVE" + b"junk" * 8)
        self.assertEqual(house_sounds.sfx_problems(self.tmp, [dict(one, src="assets/sfx/y.wav")]),
                         ["the impact sound assets/sfx/y.wav: it cannot be read with the pinned demuxer and decoders"])


class TestTheCaptionsAreJudgedAsTheRendererInlinesThem(Tmp):
    """film-audio reads compositions/captions.html, which HyperFrames 0.10.0 inlines into the page's captions host
    before it collects the audio, and the host itself: each page below that fails was checked against that code, where
    it plays a sound the page's own tags do not admit or loses the voice or the bed."""
    BGM = TestTheFilmPageIsJudgedAsTheRendererPlacesIt.BGM
    VOICE = TestTheFilmPageIsJudgedAsTheRendererPlacesIt.VOICE
    HOST_END = 'data-track-kind="captions"></div>'
    LAYER = '<div class="caption-layer"'

    def setUp(self):
        super().setUp()
        self.page = read("templates/index.template.html").replace("__DUR__", "12")
        self.captions = re.sub(r"__[A-Z_]+__", "1", read("templates/captions.template.html").replace("__DUR__", "12")
                               .replace("__GROUPS__", "[]"))
        for part in (self.BGM, self.VOICE, self.HOST_END):
            self.assertIn(part, self.page)
        self.assertIn(self.LAYER, self.captions)

    def film(self, page=None, captions=None, impacts=()):
        self.write("index.html", self.page if page is None else page)
        self.write("compositions/captions.html", self.captions if captions is None else captions)
        return house_sounds.film_index_problems(self.tmp, 12, list(impacts))


    def test_the_captions_file_adds_moves_or_hides_no_sound(self):
        evil = '<audio id="el-evil" src="assets/evil.wav" data-start="0" data-duration="12" data-volume="1"></audio>'
        before = lambda s: self.captions.replace(self.LAYER, s + self.LAYER)
        for captions, why in (
                (before(evil), "the renderer plays el-evil"),
                (before(evil.replace("el-evil", "el-voice")), "it takes the voice's id and the real voice is renamed"),
                (before(evil.replace("audio", "AUDIO")), "in any case"),
                (before('<video src="assets/clip.mp4" muted></video>'), "a video"),
                (before('<source src="assets/evil.wav">'), "a source"),
                (before('<base href="x/">'), "a base"),
                (self.captions.replace('<div id="captions-root"', '<div data-hidden><div id="captions-root"')
                 .replace("</template>", "</div></template>"), "a hidden ancestor"),
                (before('<hf-audio-group id="g" data-volume="0"></hf-audio-group>'), "an audio group"),
                (before('<div data-composition-id="x" data-start="6" data-duration="1"><img src="x.png" id="el-bgm"></div>'),
                 "a host and the bed's id cut the bed's window"),
                (before('<div data-composition-id="x" data-start="6" data-duration="1"><img src="x.png" data-hf-render-id="el-bgm"></div>'),
                 "a render id"),
                (before('<div data-composition-id="captions" data-composition-src="compositions/x.html"></div>'), "a host by its src"),
                (before('<div DATA-COMPOSITION-ID="captions"></div>'), "a host name in capitals"),
                (before('<div data-composition-id="captions"></div>'), "a third composition tag"),
                (before('<p id="el&#45;bgm"></p>'), "an id the parser decodes to el-bgm"),
                ("<audio>".encode("utf-16"), "not plain UTF-8")):
            self.assertTrue(self.film(captions=captions), why)
        hit = ('<audio id="el-lid" src="assets/sfx/lid.wav" data-start="3.5" data-duration="2" data-track-index="12" '
               'data-volume="0.8"></audio>')
        page = self.page.replace(self.BGM, self.BGM + hit)
        os.makedirs(os.path.join(self.tmp, "assets", "sfx"))
        with wave.open(os.path.join(self.tmp, "assets", "sfx", "lid.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(b"\x00\x00" * SR)
        if HAS_FFMPEG:
            self.assertEqual(self.film(page, impacts=[4.0]), [])
        self.assertIn("compositions/captions.html: the id 'el-lid': the renderer would time or play another element by it",
                      self.film(page, before('<i id="el-lid"></i>'), [4.0]), "an impact sound's id")

    def test_the_captions_file_is_read_safely(self):
        self.write("real.html", self.captions)
        self.write("index.html", self.page)
        os.makedirs(os.path.join(self.tmp, "compositions"))
        cap = os.path.join(self.tmp, "compositions", "captions.html")
        for make in (lambda p: os.mkfifo(p), lambda p: os.symlink(os.path.join(self.tmp, "real.html"), p),
                     lambda p: os.link(os.path.join(self.tmp, "real.html"), p)):
            make(cap)
            got = house_sounds.film_index_problems(self.tmp, 12)
            self.assertEqual(len(got), 1, got)
            self.assertTrue(got[0].startswith("compositions/captions.html cannot be read safely: refusing "), got)
            os.unlink(cap)
        data = self.captions.encode("utf-8")
        self.assertEqual(self.film(captions=data + b" " * (house_sounds.PAGE_MAX_BYTES + 1 - len(data))),
                         ["compositions/captions.html: the page is longer than 4 MB and cannot be checked whole"])

    def test_the_captions_host_holds_nothing(self):
        self.assertEqual(house_sounds.film_audio_problems(self.page, 12), [])
        self.assertEqual(house_sounds.film_audio_problems(self.page.replace(self.HOST_END, self.HOST_END.replace("></div>", ">\n </DIV >")), 12),
                         [], "whitespace only before its end tag")
        for page, why in (
                (self.page.replace(self.BGM, "").replace(self.HOST_END, self.HOST_END[:-6] + self.BGM + "</div>"),
                 "the bed inside the host is replaced by the captions"),
                (self.page.replace(self.BGM, "").replace(self.VOICE, "").replace(self.HOST_END, self.HOST_END[:-7] + "/>" + self.VOICE
                                                                                   + self.BGM + "</div>"),
                 "a /> on a div leaves it open, so bed and voice go inside it"),
                (self.page.replace(self.HOST_END, self.HOST_END[:-7] + "/></div>"), "a /> at all"),
                (self.page.replace(self.HOST_END, self.HOST_END[:-6] + "<!-- x --></div>"), "anything inside it"),
                (self.page.replace(self.HOST_END, self.HOST_END[:-6] + "</span>").replace('<div id="el-captions"', '<span id="el-captions"'),
                 "not a div")):
            self.assertTrue(house_sounds.film_audio_problems(page, 12), why)


# ---------------------------------------------------------------- the end card's hold in the plan

class TestLayoutKeepsTheEndCardsHold(unittest.TestCase):
    TOOK, TAIL = [0.2, 3.0, 6.0], 1.5

    def plan(self, at=(0.8, 4.5, 10.75), cuts=(0, 4, 9, 13.2)):
        return {"cuts": list(cuts), "phrases": [{"line": i + 1, "word": "w", "at": a} for i, a in enumerate(at)]}

    def test_a_plan_written_with_a_short_end_card_gets_the_whole_hold(self):
        out, report = layout_onsets.layout(self.plan(), self.TOOK, self.TAIL, end_hold=6.95)
        self.assertTrue(report["changed"])
        self.assertAlmostEqual(out["cuts"][-1] - out["cuts"][-2], 6.95, places=2)
        self.assertAlmostEqual(out["phrases"][-1]["at"] - out["cuts"][-2], 1.75, places=2, msg="the closing line keeps its place after the logo cut")

    def test_the_closing_line_is_placed_where_the_operator_approved_it(self):
        """MU-5: "Powered by Studio 5." begins 1.75 s past the logo cut, i.e. 1.80 s into the stinger, wherever
        the script step put it; an older film (--end-hold 0) keeps its own placement."""
        self.assertEqual((stinger.END_LINE_AFTER_LOGO_S, stinger.END_LINE_TOL_S), (1.75, 0.05))
        self.assertAlmostEqual(stinger.END_LINE_AFTER_LOGO_S + stinger.lead_s(), 1.80, places=6)
        for at in (9.4, 9.0, 12.0):
            out, _ = layout_onsets.layout(self.plan(at=(0.8, 4.5, at)), self.TOOK, self.TAIL, end_hold=6.95)
            self.assertAlmostEqual(out["phrases"][-1]["at"] - out["cuts"][-2], 1.75, places=2, msg=str(at))
            self.assertAlmostEqual(out["cuts"][-1] - out["cuts"][-2], 6.95, places=2)
            again, report = layout_onsets.layout(out, self.TOOK, self.TAIL, end_hold=6.95)
            self.assertFalse(report["changed"], "the same take gives the same plan")
        out, _ = layout_onsets.layout(self.plan(at=(0.8, 4.5, 9.4)), self.TOOK, self.TAIL, max_s=12.0, end_hold=6.95)
        self.assertAlmostEqual(out["phrases"][-1]["at"] - out["cuts"][-2], 1.75, places=2, msg="also when the pauses are squeezed to the cap")
        late = {"cuts": [0, 4, 9, 20], "phrases": [{"line": 1, "word": "w", "at": 0.8}, {"line": 2, "word": "w", "at": 9.5}, {"line": 3, "word": "P", "at": 13.0}]}
        out, _ = layout_onsets.layout(late, [0.2, 3.0, 4.0], self.TAIL, end_hold=6.95)
        self.assertAlmostEqual(out["phrases"][2]["at"] - out["cuts"][-2], 1.75, places=2, msg="the script's last line is the closing line")
        self.assertAlmostEqual(out["phrases"][1]["at"], 9.5, places=2, msg="an earlier line that starts after the logo cut is not moved in its place")
        early = self.plan(at=(0.8, 4.5, 8.0))
        out, _ = layout_onsets.layout(early, self.TOOK, self.TAIL, end_hold=6.95)
        self.assertAlmostEqual(out["phrases"][-1]["at"] - out["cuts"][-2], 1.75, places=2, msg="also when the script step wrote it before the logo cut")
        own, _ = layout_onsets.layout(self.plan(at=(0.8, 4.5, 9.4)), self.TOOK, self.TAIL)
        self.assertAlmostEqual(own["phrases"][-1]["at"] - own["cuts"][-2], 0.4, places=2, msg="an older film keeps its own placement")

    def test_the_hold_is_exact_when_earlier_phrases_move(self):
        out, _ = layout_onsets.layout(self.plan(at=(0.8, 2.0, 10.75)), [0.2, 4.0, 9.0], self.TAIL, end_hold=6.95)
        self.assertGreater(out["phrases"][1]["at"], 2.0)
        self.assertAlmostEqual(out["cuts"][-1] - out["cuts"][-2], 6.95, places=2)
        self.assertAlmostEqual(out["phrases"][-1]["at"] - out["cuts"][-2], 1.75, places=2)


    def test_a_plan_already_at_the_hold_is_left_alone_and_laying_out_twice_changes_nothing(self):
        plan = self.plan(cuts=(0, 4, 9, 15.95))
        out, report = layout_onsets.layout(plan, self.TOOK, self.TAIL, end_hold=6.95)
        self.assertFalse(report["changed"])
        once, _ = layout_onsets.layout(self.plan(), self.TOOK, self.TAIL, end_hold=6.95)
        twice, report = layout_onsets.layout(once, self.TOOK, self.TAIL, end_hold=6.95)
        self.assertFalse(report["changed"])
        self.assertEqual(twice["cuts"], once["cuts"])

    def test_a_closing_line_longer_than_the_hold_is_refused(self):
        with self.assertRaises(ValueError) as e:
            layout_onsets.layout(self.plan(), self.TOOK, 7.0, end_hold=6.95)
        self.assertIn("end card", str(e.exception))

    def test_the_bumper_comes_one_second_after_the_name_line(self):
        """SW-10: the ticket holds stinger.NAME_HOLD_S after the name line's speech ends, then the bumper fades in: the
        logo cut is laid out exactly there, never sooner (speaking into the bumper) and never later."""
        self.assertEqual((stinger.NAME_HOLD_S, stinger.NAME_HOLD_TOL_S), (1.0, 0.1))
        plan = {"cuts": [0, 3.0, 4.6, 9.0], "phrases": [{"line": 1, "word": "A", "at": 0.5}, {"line": 2, "word": "The", "at": 3.1},
                                                       {"line": 3, "word": "Powered", "at": 6.35}]}
        took, spoke = [0, 3.0, 4.4], [2.6, 1.4, 0.8]  # the name line speaks its whole 1.4 s before the close in the take
        old, _ = layout_onsets.layout(plan, took, 0.9, max_s=8.9, end_hold=6.95)
        self.assertGreater(old["phrases"][1]["at"] + spoke[1], old["cuts"][-2], "without its speaking time it runs into the bumper")
        long_pause = dict(plan, phrases=plan["phrases"][:2] + [{"line": 3, "word": "Powered", "at": 12.0}], cuts=[0, 3.0, 10.0, 14.0])
        for p, cap in ((plan, 12.0), (plan, None), (long_pause, None)):
            out, _ = layout_onsets.layout(p, took, 0.9, max_s=cap, end_hold=6.95, spoke=spoke)
            logo, at = out["cuts"][-2], [x["at"] for x in out["phrases"]]
            self.assertAlmostEqual(logo - (at[1] + spoke[1]), stinger.NAME_HOLD_S, delta=0.011, msg=(cap, at, logo))
            self.assertAlmostEqual(at[2] - logo, 1.75, places=2, msg="the close keeps its place")
            self.assertAlmostEqual(out["cuts"][-1] - logo, 6.95, places=2)
            again, report = layout_onsets.layout(out, took, 0.9, max_s=cap, end_hold=6.95, spoke=spoke)
            self.assertFalse(report["changed"], "the same take gives the same plan")
        with self.assertRaises(ValueError) as e:
            layout_onsets.layout(plan, took, 0.9, max_s=8.9, end_hold=6.95, spoke=spoke)
        self.assertIn("past the 8.9 s cap", str(e.exception), "a cap too tight for the hold refuses, never shortens it")

    def test_speaking_times_run_to_the_last_segment_before_the_next_phrase(self):
        self.assertEqual(layout_onsets.speaking_times([0.0, None, 3.0, 4.4], [(0.0, 1.0), (1.2, 2.6), (3.0, 4.1), (4.4, 5.2)]),
                         [2.6, None, 1.1, 0.8])
        self.assertEqual(layout_onsets.speaking_times([0.0, 3.0], [(0.0, 1.0)]), [1.0, None])

    def test_without_a_hold_the_end_keeps_its_distance_as_before(self):
        out, report = layout_onsets.layout(self.plan(), self.TOOK, self.TAIL)
        self.assertFalse(report["changed"])
        self.assertEqual(out["cuts"][-1], 13.2)

    def test_the_run_and_the_tool_default_to_the_stingers_hold(self):
        src = read("scripts/audio/layout_onsets.py")
        self.assertIn('"--end-hold", type=float, default=None', src)
        self.assertIn("a.end_hold = stinger.end_hold_s()", src)
        self.assertIn("a.end_hold or None", src)


# ---------------------------------------------------------------- an operator track under an approved voice

class TestMusicplanEditLeavesThePlanAlone(Tmp):
    def film(self):
        F = os.path.join(self.tmp, "out", "videos", "acme-promo")
        os.makedirs(os.path.join(F, "music-work"))
        plan = {"cuts": [0, 16.3, 33.1, 70.4, 77.35], "phrases": [{"line": 1, "word": "The", "at": 0.8}, {"line": 2, "word": "Tap", "at": 16.9}]}
        with open(os.path.join(F, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        with open(os.path.join(F, "music-work", "grid.json"), "w", encoding="utf-8") as fh:
            json.dump({"bpm": 100, "phase": 0.12, "final_downbeat": 110.52, "duration": 112.4}, fh)
        return F

    def run_plan(self, F, cmd):
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "musicplan.py"), cmd, "--film", F,
                            "--grid", os.path.join(F, "music-work", "grid.json")], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        with open(os.path.join(F, "plan.json"), "rb") as fh:
            return fh.read()

    def test_edit_writes_the_same_edit_and_moves_no_cut(self):
        F = self.film()
        with open(os.path.join(F, "plan.json"), "rb") as fh:
            before = fh.read()
        self.assertEqual(self.run_plan(F, "edit"), before)
        with open(os.path.join(F, "music-work", "edit.json"), encoding="utf-8") as fh:
            edit = json.load(fh)
        self.assertEqual(edit["edit"]["downbeat_film"], 70.4)
        self.assertTrue(edit["film_beats"] and edit["film_bars"])
        snapped = json.loads(self.run_plan(F, "snap"))
        self.assertIn("cuts_before_snap", snapped)
        self.assertNotEqual(snapped["cuts"], json.loads(before)["cuts"])
        with open(os.path.join(F, "music-work", "edit.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["edit"], edit["edit"])


class TestMusicStepNeverMovesAnApprovedVoice(Tmp):
    """MU-7: the executed music step agrees with the rule. Under an approved voiceover or a built cut the operator's
    track is edited to the film (musicplan.py edit) and the narration is not placed again; only a run with no approved
    voiceover and no built cut still snaps its cuts onto the beats."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, os.path.join(SKILL, "tests"))
        from root_owned_skill import fake_lstat
        lstat = mock.patch.object(packs.os, "lstat", fake_lstat(under=os.path.realpath(SKILL)))  # headless mode reads the packs
        lstat.start()
        self.addCleanup(lstat.stop)
        self.out = os.path.join(self.tmp, "out")
        track = self.write("track.wav", b"")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": self.out, "title": "Acme",
                    "page": {"name": "acme"}, "music": {"source": "file", "file": track}}
        self.jp = self.write("job.json", json.dumps(self.job))
        self.H = promo.paths(self.job)["horizontal"]

    def music(self, approved=(), gates=True):
        job = {**self.job, "review": {"gates": {g: gates for g in promo.GATES}}}
        st = promo.load_state(job, self.jp)
        st["approved"] = list(approved)
        spec = promo.step_spec("music", job, st)
        return spec["commands"], spec["argv"]


    def old_kit(self):
        os.makedirs(os.path.join(self.H, "src"), exist_ok=True)
        with open(os.path.join(self.H, "src", "stage-kit.js"), "w", encoding="utf-8") as fh:
            fh.write("export const PI = Math.PI;\n")

    def audio_flat(self):
        st = promo.load_state(self.job, self.jp)
        return [x for a in promo.step_spec("audio", {**self.job, "review": {"gates": {g: False for g in promo.GATES}}}, st)["argv"] for x in a]


    def test_an_older_film_is_named_at_the_stop_and_only_the_job_file_puts_it_there(self):
        self.old_kit()
        job = {**self.job, "review": {"gates": {g: True for g in promo.GATES}}}
        st = promo.load_state(job, self.jp)
        for sid in ("review:voiceover", "review:music", "review:horizontal"):
            self.assertNotIn("older_film", promo.gate_view(job, st, sid), "a kit with no version line puts nothing at the stop")
        job["older_film"] = True
        for sid in ("review:voiceover", "review:music", "review:horizontal"):
            view = promo.gate_view(job, st, sid)
            self.assertEqual(view["older_film"]["by"], "the job file (older_film: true)", sid)
            self.assertIn("warnings here, not failed checks", view["older_film"]["means"])

    def test_a_failed_checks_hint_reaches_the_stop(self):
        os.makedirs(os.path.join(self.H, "qa"))
        with open(os.path.join(self.H, "qa", "qa.json"), "w", encoding="utf-8") as fh:
            json.dump({"checks": [{"id": "phone-floats", "rule": "MO-7", "pass": False, "value": 1, "hint": stinger.OLDER_HINT},
                                  {"id": "holds", "rule": "PA-1", "pass": False, "value": 2}], "failed": ["phone-floats", "holds"]}, fh)
        rows = {r["id"]: r for r in promo.qa_failed_checks(self.job, "horizontal")}
        self.assertEqual(rows["phone-floats"]["hint"], stinger.OLDER_HINT)
        self.assertNotIn("hint", rows["holds"])

    def timing(self, hold):
        os.makedirs(self.H, exist_ok=True)
        with open(os.path.join(self.H, "timing.json"), "w", encoding="utf-8") as fh:
            json.dump({"DUR": 60 + hold, "cuts": [0, 20, 60, 60 + hold], "words": []}, fh)


    def test_only_the_films_end_moves(self):
        plan = {"cuts": [0, 20, 60, 64.2], "phrases": [{"line": 1, "word": "A", "at": 0.8}, {"line": 2, "word": "Powered", "at": 60.4}],
                "cuts_before_layout": [0, 19, 58, 62.2], "cuts_before_snap": [0, 20.1, 60, 64.2], "key_moment": 12.0,
                "layout": {"laid_cuts": [0, 20, 60, 64.2], "laid_onsets": [0.8, 60.4]}}
        out, report = layout_onsets.only_end_hold(plan, 6.95)
        self.assertEqual((out["cuts"], out["phrases"], out["key_moment"]), ([0, 20, 60, 66.95], plan["phrases"], 12.0))
        self.assertEqual((out["cuts_before_layout"][-1], out["cuts_before_snap"][-1], out["layout"]["laid_cuts"][-1]), (64.95, 66.95, 66.95))
        self.assertEqual((report["changed"], report["moved_phrases"]), (True, []))
        again, report = layout_onsets.only_end_hold(out, 6.95)
        self.assertEqual((again, report["changed"]), (out, False))
        with self.assertRaises(ValueError):
            layout_onsets.only_end_hold({"cuts": [0, 5]}, 6.95)


    def placed_film(self, hold=4.2, bed=None):
        """A film as the audio step leaves it: plan, timing, captions, meta and a narration as long as the film."""
        cuts = [0, 20, 60, 60 + hold]
        words = [{"line": 1, "text": "A", "start": 0.8, "end": 1.1}, {"line": 2, "text": "Powered", "start": 60.4, "end": 60.9}]
        T = {"DUR": cuts[-1], "cuts": cuts, "starts": [0.8, 60.4], "words": words}
        files = {"plan.json": {"cuts": cuts, "phrases": [{"line": 1, "word": "A", "at": 0.8}, {"line": 2, "word": "Powered", "at": 60.4}]},
                 "timing.json": T, "caption_groups.json": {"total_duration_s": cuts[-1], "width": 1920, "height": 1080, "groups": []},
                 "audio_meta.json": {"voice_id": "Algieba", "total_duration_s": cuts[-1], "words": words, **({"bgm": bed} if bed else {})}}
        os.makedirs(os.path.join(self.H, "assets", "voice"), exist_ok=True)
        os.makedirs(os.path.join(self.H, "src"), exist_ok=True)
        for name, data in files.items():
            with open(os.path.join(self.H, name), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        n = int(cuts[-1] * SR)
        frames = (bytes(range(1, 251)) * (n * 2 // 250 + 1))[:n * 2]  # 48 kHz, one channel, 16 bits: narration.py's format
        self.write_narration(frames)
        return T, frames

    def write_narration(self, frames, rate=SR, channels=1, width=2):
        with wave.open(os.path.join(self.H, "assets", "voice", "narration-full.wav"), "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(frames)

    def extend(self):
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "extend_end.py"), "--film", self.H], capture_output=True, text=True)

    def film_bytes(self):
        names = ("plan.json", "timing.json", "caption_groups.json", "audio_meta.json", "assets/voice/narration-full.wav")
        out = {}
        for name in names:
            with open(os.path.join(self.H, name), "rb") as fh:
                out[name] = fh.read()
        return out


    def narration_frames(self):
        with wave.open(os.path.join(self.H, "assets", "voice", "narration-full.wav")) as w:
            return w.readframes(w.getnframes()), w.getframerate()


    # ---- one length rule: check-plan and the audio step's layout admit exactly the same plans


    # ---- a job in flight: each stage's next step

    def next_of(self, done, approved=(), gates=False, **extra_state):
        job = {**self.job, "review": {"gates": {g: gates for g in promo.GATES}}}
        st = promo.load_state(job, self.jp)
        for sid in promo.step_ids(job):
            if sid == done:
                st["steps"][sid] = {"status": "done"}
                break
            st["steps"][sid] = {"status": "done"}
        st["approved"] = list(approved)
        st.update(extra_state)
        sid, stop = promo.next_step(job, st)
        return job, st, sid


    def test_the_in_flight_stages_are_listed_with_what_the_operator_does(self):
        head = read("references/headless.md")
        section = head[head.index("## A job in flight when the skill changes"):head.index("## Known contradiction")]
        for stage in ("after `audio`, or at `review:voiceover`", "after `music_options`, or at `review:music`", "after `music`, no cut built",
                      "a cut is already built on the old kit"):
            self.assertIn("| " + stage + " |", section)
        self.assertIn("the host sets `older_film` from the operator's choice, after which the operator requests a new round on that cut", section)
        self.assertNotIn("the app", head[head.index("| `older_film` |"):head.index("| `voice.samples` |")])

    def test_the_rule_and_the_reference_say_what_the_step_does(self):
        for rel in ("references/house-taste.md", "references/audio.md"):
            text = read(rel)
            self.assertIn("musicplan.py edit", text, rel)
        self.assertIn("the music step runs `edit`", read("references/audio.md"))


# ---------------------------------------------------------------- the vertical refresh brings the length and new assets

class TestVerticalRefreshBringsLengthAndAssets(Tmp):
    PAGE = ('<div id="root" data-composition-id="main" data-start="0" data-duration="97.61" data-width="1080" data-height="1920">\n'
            '<div id="el-captions" data-start="0" data-duration="97.61"></div>\n'
            '<div class="clip" data-start="3" data-duration="4.8"></div>\n'
            '<audio id="el-voice" data-start="0" data-duration="97.61"></audio>\n<audio id="el-bgm" data-start="0" data-duration="97.61"></audio>\n'
            "<script>var DUR = 97.61;</script>")

    def test_every_place_that_held_the_old_length_gets_the_new_one(self):
        html, rep = make_vertical.set_duration(self.PAGE, 100.36)
        self.assertEqual(rep, {"from": 97.61, "to": 100.36, "places": 5})
        self.assertEqual(html.count('data-duration="100.36"'), 4)
        self.assertIn("var DUR = 100.36;", html)
        self.assertIn('data-duration="4.8"', html, "a clip with its own length is left alone")
        self.assertNotIn("97.61", html)
        again, rep = make_vertical.set_duration(html, 100.36)
        self.assertEqual(again, html)

    def test_a_hostile_page_costs_no_more_than_its_length(self):
        import time
        for page in ('<div id="root"' + " x" * 400000, '<div id="root" ' + 'data-duration="1' * 200000 + ">",
                     "<div " * 300000 + '<div id="root" data-duration="5">', '<div id="root" data-x=">" data-duration="5">'):
            t0 = time.monotonic()
            html, rep = make_vertical.set_duration(page, 9.5)
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertIn(rep["places"], (0, 1))
        self.assertEqual(make_vertical.set_duration('<div id="root" data-x=">" data-duration="5">', 9.5)[1]["places"], 0,
                         "only the root tag itself is read, up to its first >")
        self.assertIn("4 * safe_io.MB", read("scripts/film/make_vertical.py"))

    def test_a_new_horizontal_asset_is_copied_and_a_vertical_one_is_never_overwritten(self):
        out = os.path.join(self.tmp, "out")
        H, V = os.path.join(out, "videos", "acme"), os.path.join(out, "videos", "acme-vertical")
        self.write("out/videos/acme/assets/tex/new-card.png", b"new texture")
        self.write("out/videos/acme/assets/tex/ticket.png", b"horizontal crop")
        self.write("out/videos/acme-vertical/assets/tex/ticket.png", b"portrait crop")
        old = make_vertical.OUT
        try:
            make_vertical.OUT = out
            added, differ = make_vertical.bring_assets(H, V)
        finally:
            make_vertical.OUT = old
        self.assertEqual((added, differ), ([os.path.join("assets", "tex", "new-card.png")], [os.path.join("assets", "tex", "ticket.png")]))
        with open(os.path.join(V, "assets", "tex", "new-card.png"), "rb") as fh:
            self.assertEqual(fh.read(), b"new texture")
        with open(os.path.join(V, "assets", "tex", "ticket.png"), "rb") as fh:
            self.assertEqual(fh.read(), b"portrait crop")

    def test_the_refresh_reports_what_it_brought(self):
        src = read("scripts/film/make_vertical.py")
        for key in ('"index_durations"', '"assets_added"', '"assets_differ"'):
            self.assertIn(key, src)


# ---------------------------------------------------------------- older rounds move off the main disk

class TestOffloadKeepsOnlyTheCurrentRound(Tmp):
    def setUp(self):
        super().setUp()
        self.root = os.path.join(self.tmp, "promo-brief", "acme")
        self.archive = os.path.join(self.tmp, "volume", "studio5-promo-archive")
        self.trash = os.path.join(self.tmp, "trash")
        os.makedirs(self.archive)
        os.makedirs(self.trash)
        for name in ("Acme r1 - horizontal.mp4", "Acme r2 - horizontal.mp4", "Acme r2b - vertical.mp4", "Acme r3 - horizontal - final.mp4"):
            self.write(f"promo-brief/acme/review/{name}", name.encode())
        self.write("promo-brief/acme/archive/studio5-acme-before-r2-abc/video.mp4", b"old render")
        self.write("promo-brief/acme/frame-cache/0001.png", b"frame")
        self.write("promo-brief/acme/videos/acme/renders/video.mp4", b"the live render")

    def run_offload(self, *args, env=None):
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "film", "offload.py"), "--root", self.root, "--archive", self.archive,
                               "--trash-dir", self.trash, *args], capture_output=True, text=True, env=env)

    def kept(self, rel):
        return os.path.lexists(os.path.join(self.root, rel))

    def archived(self, rel):
        p = os.path.join(self.archive, "promo-brief", "acme", rel)
        if not os.path.isfile(p):
            return None
        with open(p, "rb") as fh:
            return fh.read()

    def test_without_apply_nothing_moves(self):
        r = self.run_offload("--round", "3", "--allow-same-disk")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(sorted(plan["would_move"]), ["archive/studio5-acme-before-r2-abc", "review/Acme r1 - horizontal.mp4",
                                                      "review/Acme r2 - horizontal.mp4", "review/Acme r2b - vertical.mp4"])
        self.assertTrue(self.kept("review/Acme r1 - horizontal.mp4"))
        self.assertEqual(os.listdir(self.trash), [])

    def test_older_rounds_are_copied_verified_and_moved_to_the_trash(self):
        r = self.run_offload("--round", "3", "frame-cache", "--allow-same-disk", "--apply")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for rel, data in (("review/Acme r1 - horizontal.mp4", b"Acme r1 - horizontal.mp4"), ("review/Acme r2b - vertical.mp4", b"Acme r2b - vertical.mp4"),
                          ("archive/studio5-acme-before-r2-abc/video.mp4", b"old render"), ("frame-cache/0001.png", b"frame")):
            self.assertEqual(self.archived(rel), data, rel)
            self.assertFalse(self.kept(rel), rel)
        self.assertTrue(self.kept("review/Acme r3 - horizontal - final.mp4"), "the current round stays")
        self.assertTrue(self.kept("videos/acme/renders/video.mp4"), "the live build stays")
        self.assertEqual(len(os.listdir(self.trash)), 5, "every source went to the Trash, none was deleted")

    def test_a_different_file_already_in_the_archive_stops_that_item(self):
        os.makedirs(os.path.join(self.archive, "promo-brief", "acme", "review"))
        with open(os.path.join(self.archive, "promo-brief", "acme", "review", "Acme r1 - horizontal.mp4"), "wb") as fh:
            fh.write(b"an earlier file with this name")
        r = self.run_offload("review/Acme r1 - horizontal.mp4", "--allow-same-disk", "--apply")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.kept("review/Acme r1 - horizontal.mp4"))
        self.assertEqual(self.archived("review/Acme r1 - horizontal.mp4"), b"an earlier file with this name")

    def test_links_paths_outside_and_a_same_disk_archive_are_refused(self):
        os.symlink(os.path.join(self.tmp, "trash"), os.path.join(self.root, "linked"))
        r = self.run_offload("linked", "--allow-same-disk", "--apply")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(os.path.islink(os.path.join(self.root, "linked")))
        os.symlink("/etc/hosts", os.path.join(self.root, "frame-cache", "hosts"))
        r = self.run_offload("frame-cache", "--allow-same-disk", "--apply")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.kept("frame-cache/0001.png"))
        for bad in ("../acme2", "/etc"):
            self.assertNotEqual(self.run_offload(bad, "--allow-same-disk", "--apply").returncode, 0, bad)
        r = self.run_offload("--round", "3", "--apply")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("same disk", r.stderr)
        r = self.run_offload("--round", "3", "--allow-same-disk", "--apply", env={**os.environ, "PROMOSKILL_HEADLESS": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.kept("review/Acme r1 - horizontal.mp4"))

    def test_the_round_is_read_off_the_name_end_and_a_letter_makes_it_later(self):
        for name in ("Tour r1 - live r12 - horizontal.mp4", "Acme r12 - vertical.mp4", "Acme r12b - vertical.mp4", "Acme r12 - notes.mp4",
                     "Acme r2 - horizontal.mp4.part"):
            self.write(f"promo-brief/acme/review/{name}", b"x")
        plan = lambda rnd: sorted(json.loads(self.run_offload("--round", rnd, "--allow-same-disk").stdout)["would_move"])
        got = [i for i in plan("12b") if i.startswith("review/")]
        self.assertIn("review/Acme r12 - vertical.mp4", got, "r12 is older than the current r12b")
        self.assertIn("review/Tour r1 - live r12 - horizontal.mp4", got, "the round is the one at the end of the name: 12, not 1")
        self.assertNotIn("review/Acme r12b - vertical.mp4", got)
        self.assertNotIn("review/Acme r12 - notes.mp4", got, "not a review file's name")
        self.assertNotIn("review/Acme r2 - horizontal.mp4.part", got)
        got = plan("12")
        self.assertNotIn("review/Acme r12 - vertical.mp4", got)
        self.assertNotIn("review/Acme r12b - vertical.mp4", got)
        self.assertNotIn("review/Tour r1 - live r12 - horizontal.mp4", got, "a label holding r1 is not round 1")
        self.assertNotEqual(self.run_offload("--round", "12-b", "--allow-same-disk").returncode, 0)

    def test_the_folder_itself_the_live_films_and_dot_paths_are_never_items(self):
        for bad in (".", "./", "", "review/..", "./.", "videos", "videos/acme", "./videos/acme/renders", "review/../videos", "a/../../b"):
            with self.subTest(bad=bad):
                r = self.run_offload(bad, "--allow-same-disk", "--apply")
                self.assertNotEqual(r.returncode, 0, bad)
                self.assertIn("refusing", r.stderr)
        self.assertTrue(self.kept("videos/acme/renders/video.mp4"))
        self.assertEqual(os.listdir(self.trash), [])
        self.assertEqual(offload.clean_item("./frame-cache/./"), "frame-cache")
        self.assertEqual(offload.clean_item("review/."), "review")

    def test_a_dry_run_refuses_a_planted_link_too(self):
        shutil.rmtree(os.path.join(self.root, "archive"))
        outside = self.write("outside/secret.txt", b"not ours")
        os.symlink(os.path.dirname(outside), os.path.join(self.root, "archive"))
        for args in (("--round", "3"), ("--round", "3", "--apply")):
            r = self.run_offload(*args, "--allow-same-disk")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("symlink", r.stderr)
            self.assertNotIn("secret.txt", r.stdout)
        os.remove(os.path.join(self.root, "archive"))
        os.symlink(os.path.dirname(outside), os.path.join(self.root, "linked-item"))
        r = self.run_offload("linked-item", "--allow-same-disk")
        self.assertNotEqual(r.returncode, 0)

    def test_an_unsafe_item_is_a_row_and_the_others_are_still_moved_and_reported(self):
        os.symlink("/etc/hosts", os.path.join(self.root, "frame-cache", "hosts"))
        r = self.run_offload("frame-cache", "review/Acme r1 - horizontal.mp4", "--allow-same-disk", "--apply")
        self.assertEqual(r.returncode, 1)
        rows = {x["item"]: x for x in json.loads(r.stdout)["moved"]}
        self.assertFalse(rows["frame-cache"]["moved"])
        self.assertIn("symlink", rows["frame-cache"]["why"])
        self.assertTrue(rows["review/Acme r1 - horizontal.mp4"]["moved"])
        self.assertTrue(self.kept("frame-cache/0001.png"))

    def test_an_item_that_changes_after_its_copy_is_not_moved(self):
        real = offload.files_of
        calls = []

        def changing(root, item):
            calls.append(item)
            if len(calls) == 2:  # between the copy and the move, a file appears in the folder
                with open(os.path.join(root, item, "0002.png"), "wb") as fh:
                    fh.write(b"written after the copy")
            return real(root, item)
        dest = os.path.join(self.archive, "promo-brief", "acme")
        os.makedirs(dest)
        try:
            offload.files_of = changing
            row = offload.move(self.root, dest, "frame-cache", self.trash)
        finally:
            offload.files_of = real
        self.assertFalse(row["moved"])
        self.assertIn("changed after", row["why"])
        self.assertTrue(self.kept("frame-cache/0002.png"), "the file that was never copied is still on the main disk")
        self.assertEqual(os.listdir(self.trash), [])

    def test_the_move_to_the_trash_follows_no_link(self):
        elsewhere = os.path.join(self.tmp, "elsewhere", "cache")
        self.write("elsewhere/cache/keep.txt", b"another job's file")
        self.write("promo-brief/acme/caches/cache/0001.png", b"frame")
        self.assertIsNone(offload.to_trash(self.root, "frame-cache", self.trash))
        self.assertFalse(self.kept("frame-cache"))
        # a folder on the item's path is swapped for a link after the checks: the move must not reach through it
        shutil.rmtree(os.path.join(self.root, "caches"))
        os.symlink(os.path.dirname(elsewhere), os.path.join(self.root, "caches"))
        self.assertIsNotNone(offload.to_trash(self.root, "caches/cache", self.trash))
        self.assertTrue(os.path.isfile(os.path.join(elsewhere, "keep.txt")))
        os.symlink(elsewhere, os.path.join(self.root, "leaf-link"))
        self.assertEqual(offload.to_trash(self.root, "leaf-link", self.trash), "it became a symlink")
        self.assertEqual(len(os.listdir(self.trash)), 1)
        src = read("scripts/film/offload.py")
        self.assertIn("src_dir_fd=src_fd, dst_dir_fd=fds[-1]", src)
        self.assertNotIn('"trash"', src, "no path string is handed to another program")

    def test_the_command_never_offloads_the_live_films_under_another_casing(self):
        """Only the command, as an operator runs it: on a disk that ignores case, `Videos/acme` is the live film."""
        for bad in ("Videos/acme", "VIDEOS", "./vIdEoS/acme/renders"):
            with self.subTest(bad=bad):
                r = self.run_offload(bad, "--allow-same-disk", "--apply")
                self.assertTrue(self.kept("videos/acme/renders/video.mp4"), "the live render is still on the main disk")
                self.assertEqual(os.listdir(self.trash), [], "nothing went to the Trash")
                self.assertIsNone(self.archived("videos/acme/renders/video.mp4"))
                self.assertIsNone(self.archived("Videos/acme/renders/video.mp4"))
                self.assertNotEqual(r.returncode, 0)

    def test_the_live_films_folder_is_refused_however_it_is_spelled(self):
        for bad in ("Videos", "VIDEOS/acme", "./Videos/acme/renders", "vIdEoS"):
            with self.subTest(bad=bad):
                self.assertIsNone(offload.clean_item(bad, self.root))
                r = self.run_offload(bad, "--allow-same-disk", "--apply")
                self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.kept("videos/acme/renders/video.mp4"))
        self.assertEqual(os.listdir(self.trash), [])
        # the same entry on disk under another name (what a case-insensitive disk gives `Videos`) is refused by what it is
        real, calls = os.lstat, []
        try:
            os.lstat = lambda p, *a, **k: (calls.append(p), real(os.path.join(self.root, "videos") if os.path.basename(p) == "films" else p, *a, **k))[1]
            self.assertIsNone(offload.clean_item("films/acme", self.root))
        finally:
            os.lstat = real
        self.assertTrue(calls)
        self.assertEqual(offload.clean_item("frame-cache", self.root), "frame-cache")
        shutil.rmtree(os.path.join(self.root, "videos"))
        self.assertIsNone(offload.clean_item("Videos/x", self.root), "refused by its spelling when the folder is not there")

    def test_two_items_with_one_name_moved_in_one_second_both_reach_the_trash(self):
        self.write("promo-brief/acme/a/cache/one.png", b"one")
        self.write("promo-brief/acme/b/cache/two.png", b"two")
        self.assertIsNone(offload.to_trash(self.root, "a/cache", self.trash))
        self.assertIsNone(offload.to_trash(self.root, "b/cache", self.trash))
        found = sorted(os.listdir(os.path.join(self.trash, d, "cache"))[0] for d in os.listdir(self.trash))
        self.assertEqual(found, ["one.png", "two.png"], "the second did not replace the first")

    def test_the_script_never_deletes(self):
        src = read("scripts/film/offload.py")
        code = src.split('"""', 2)[2]
        for word in ("rmtree", "os.remove", "os.unlink", "remove_tree", "safe_io.remove", '"rm"'):
            self.assertNotIn(word, code)


# ---------------------------------------------------------------- review files: a round letter and a named suffix

class TestReviewNamesCarryARoundLetterAndASuffix(unittest.TestCase):
    def name(self, rnd, cut, **review):
        return promo.review_file_name({"title": "Acme", "review": {"label": "Acme teaser", **review}}, rnd, cut)

    def test_the_operators_own_names(self):
        self.assertEqual(self.name(13, "horizontal", variant="final"), "Acme teaser r13 - horizontal - final.mp4")
        self.assertEqual(self.name(12, "vertical", round_suffix={"round": 12, "suffix": "b"}), "Acme teaser r12b - vertical.mp4")

    def test_a_round_letter_names_one_round_and_is_never_carried_into_the_next(self):
        rs = {"round": 12, "suffix": "b"}
        self.assertEqual(self.name(13, "vertical", round_suffix=rs), "Acme teaser r13 - vertical.mp4")
        self.assertEqual(self.name(11, "horizontal", round_suffix=rs), "Acme teaser r11 - horizontal.mp4")

    def test_a_round_suffix_is_one_round_and_letters_and_digits_only(self):
        job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": SKILL, "output_dir": os.path.join(SKILL, "promo-brief", "acme"),
               "title": "Acme", "page": {"name": "acme"}}
        errs = lambda rs: [e for e in promo.validate({**job, "review": {"label": "Acme", "round_suffix": rs}}) if "round_suffix" in e]
        self.assertEqual(errs({"round": 12, "suffix": "b"}), [])
        for bad in ("b", {"round": 12, "suffix": "B"}, {"round": 12, "suffix": "../x"}, {"round": 12, "suffix": ""}, {"round": "12", "suffix": "b"},
                    {"round": True, "suffix": "b"}, {"round": -1, "suffix": "b"}, {"suffix": "b"}, {"round": 12, "suffix": "b", "x": 1},
                    {"round": 12, "suffix": "abcdefghi"}, 2, []):
            with self.subTest(bad=bad):
                self.assertTrue(errs(bad))
                self.assertEqual(self.name(12, "vertical", round_suffix=bad), "Acme teaser r12 - vertical.mp4")

    def test_a_headless_job_may_not_set_it(self):
        job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": SKILL, "output_dir": os.path.join(SKILL, "promo-brief", "acme"),
               "title": "Acme", "page": {"name": "acme"}, "review": {"label": "Acme", "round_suffix": {"round": 12, "suffix": "b"}}}
        old = os.environ.get("PROMOSKILL_HEADLESS")
        try:
            os.environ["PROMOSKILL_HEADLESS"] = "1"
            self.assertTrue([e for e in promo.validate(job) if "round_suffix is for interactive runs" in e])
        finally:
            os.environ.pop("PROMOSKILL_HEADLESS", None) if old is None else os.environ.__setitem__("PROMOSKILL_HEADLESS", old)
        self.assertIn("refused in headless mode", read("references/headless.md"))


# ---------------------------------------------------------------- the stage kit's marks in the trace

class TestStageChecks(unittest.TestCase):
    FPS = 30

    def trace(self, open_from=10.75, floors=(), still=0.0, screens=1, kit=2):
        op = [0.0 if i / self.FPS < open_from + 0.02 else min(1.0, (i / self.FPS - open_from - 0.02) / 0.45) for i in range(20 * self.FPS)]
        return {"fps": self.FPS, "stage": {"kit": kit, "phone_screens": [{"name": "pv-phone-screen", "open": op, "longest_still_s": still}] * screens,
                                           "floors": list(floors)}}

    def result(self, trace, taps=(10.75, 15.87), key_moments=()):
        checks, warnings = stage_checks.evaluate(trace, {"taps": list(taps), "key_moments": [{"t": t} for t in key_moments]})
        self.assertEqual(warnings, [], "a film that is not older gets checks, not warnings")
        return {c["id"]: c for c in checks}

    def test_the_generic_home_until_the_first_tap_then_the_app(self):
        c = self.result(self.trace())
        self.assertTrue(c["first-tap-opens-app"]["pass"], c["first-tap-opens-app"])
        self.assertEqual(c["first-tap-opens-app"]["rule"], "PS-3")

    def test_an_app_already_showing_before_the_tap_fails(self):
        self.assertFalse(self.result(self.trace(open_from=-5))["first-tap-opens-app"]["pass"])
        self.assertFalse(self.result(self.trace(open_from=8.0))["first-tap-opens-app"]["pass"], "opened on an earlier beat, not the tap")

    def test_an_app_that_never_opens_or_opens_late_fails(self):
        self.assertFalse(self.result(self.trace(open_from=30))["first-tap-opens-app"]["pass"])
        self.assertFalse(self.result(self.trace(open_from=11.4))["first-tap-opens-app"]["pass"])

    def test_a_film_with_taps_and_no_kit_phone_fails_and_one_with_no_taps_is_not_checked(self):
        c = self.result(self.trace(screens=0))
        self.assertFalse(c["first-tap-opens-app"]["pass"])
        self.assertNotIn("first-tap-opens-app", self.result(self.trace(screens=0), taps=()))
        self.assertNotIn("phone-floats", self.result(self.trace(screens=0), taps=()))

    def test_a_phone_that_sits_still_fails(self):
        self.assertTrue(self.result(self.trace(still=0.1))["phone-floats"]["pass"])
        c = self.result(self.trace(still=1.2))["phone-floats"]
        self.assertFalse(c["pass"])
        self.assertEqual(c["rule"], "MO-7")

    def test_a_floor_that_keeps_its_own_depth_fails(self):
        self.assertTrue(self.result(self.trace())["stage-floor-depth"]["pass"], "no floor in the scene")
        ok = {"name": "floor", "backdrop": True, "true_depth_frac": 0.0, "true_depth_spans": [], "scenery": []}
        self.assertTrue(self.result(self.trace(floors=[ok]))["stage-floor-depth"]["pass"])
        c = self.result(self.trace(floors=[ok, {"name": "dirt", "backdrop": False, "true_depth_frac": 1.0, "true_depth_spans": [[0, 20]]}]))["stage-floor-depth"]
        self.assertFalse(c["pass"])
        self.assertEqual(c["rule"], "CO-10")

    def test_a_marked_floor_must_be_at_backdrop_depth_outside_its_declared_scenery(self):
        floor = lambda spans, scenery: {"name": "floor", "backdrop": True, "true_depth_frac": 0.1, "true_depth_spans": spans, "scenery": scenery}
        check = lambda f, **k: self.result(self.trace(floors=[f]), **k)["stage-floor-depth"]
        self.assertTrue(check(floor([[0.0, 3.4]], [[0, 3.4]]))["pass"], "its own depth inside the span declared for scenery")
        c = check(floor([[0.0, 20.0]], []))
        self.assertFalse(c["pass"], "the mark alone is not enough: the whole film at its own depth, nothing declared")
        self.assertIn("outside a declared scenery span", c["value"][0]["problem"])
        self.assertFalse(check(floor([[0.0, 3.4], [10.5, 11.0]], [[0, 3.4]]))["pass"], "its own depth again at the tap")
        c = check(floor([[10.0, 11.5]], [[10.0, 11.5]]))
        self.assertFalse(c["pass"], "a scenery span may not hold a tap: the phone is at work there")
        self.assertIn("tap or key moment", c["value"][0]["problem"])
        self.assertFalse(check(floor([[4.0, 6.0]], [[4.0, 6.0]]), key_moments=[5.0])["pass"])
        self.assertTrue(check(floor([], [[0, 3.4]]))["pass"], "declared but never used is still a backdrop")

    def test_an_older_film_is_warned_not_failed_and_the_page_cannot_say_it_is_older(self):
        old = self.trace(screens=0, kit=None, floors=[{"name": "dirt", "backdrop": False, "true_depth_frac": 1.0, "true_depth_spans": [[0, 20]]}])
        checks, warnings = stage_checks.evaluate(old, {"taps": [10.75]}, older=True)
        self.assertEqual(checks, [])
        self.assertEqual(sorted(w["id"] for w in warnings), ["first-tap-opens-app", "stage-floor-depth"])
        for w in warnings:
            self.assertIn("older film", w["note"])
            self.assertIn("it lacks", w["note"])
        # what the traced page says about its own kit decides nothing: without the caller's word the checks fail
        for trace in (old, dict(old, stage=dict(old["stage"], kit=2)), dict(old, stage=dict(old["stage"], kit=1))):
            checks, warnings = stage_checks.evaluate(trace, {"taps": [10.75]})
            self.assertEqual((sorted(c["id"] for c in checks if not c["pass"]), warnings), (["first-tap-opens-app", "stage-floor-depth"], []))
        src = read("scripts/qa/run_qa.py")
        self.assertIn('older = isinstance(job, dict) and job.get("older_film") is True', src)
        self.assertIn("stage_checks.evaluate(motion_trace.load(tr_out), plan, older, older_hint, declared)", src)
        self.assertIn('older_hint = "" if older else stinger.older_hint(F)', src)

    def test_the_hint_is_words_on_a_failing_row_and_changes_no_result(self):
        old = self.trace(screens=0, kit=None, floors=[{"name": "dirt", "backdrop": False, "true_depth_frac": 1.0, "true_depth_spans": [[0, 20]]}])
        plain, _ = stage_checks.evaluate(old, {"taps": [10.75]})
        hinted, warnings = stage_checks.evaluate(old, {"taps": [10.75]}, False, stinger.OLDER_HINT)
        self.assertEqual(warnings, [])
        self.assertEqual([(c["id"], c["pass"]) for c in hinted], [(c["id"], c["pass"]) for c in plain])
        self.assertEqual({c["id"] for c in hinted if c.get("hint")}, {"first-tap-opens-app", "stage-floor-depth"})
        self.assertIn('"older_film": true', hinted[0]["hint"])
        passing, _ = stage_checks.evaluate(self.trace(), {"taps": [10.75]}, False, stinger.OLDER_HINT)
        self.assertFalse(any("hint" in c for c in passing), "a check that passes carries no hint")

    def test_run_qa_runs_them_on_its_own_trace(self):
        src = read("scripts/qa/run_qa.py")
        self.assertIn("stage_checks.evaluate(motion_trace.load(tr_out), plan, older, older_hint, declared)", src)
        self.assertIn("warnings = list(audio_warnings) + stage_warnings", src)

    def test_the_command_fails_a_marked_floor_at_its_own_depth_outside_its_span(self):
        """Only the command and its exit status: a floor that carries the kit's mark and is at its own depth where no
        scenery span was declared can cover a prop, and must fail."""
        d = tempfile.mkdtemp(prefix="pv-stagecli-")
        self.addCleanup(shutil.rmtree, d, True)

        def run(floor):
            with open(os.path.join(d, "trace.json"), "w", encoding="utf-8") as fh:
                json.dump(self.trace(floors=[floor]), fh)
            with open(os.path.join(d, "qa-plan.json"), "w", encoding="utf-8") as fh:
                json.dump({"taps": [10.75]}, fh)
            r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "qa", "stage_checks.py"), os.path.join(d, "trace.json"),
                                os.path.join(d, "qa-plan.json")], capture_output=True, text=True)
            return r.returncode, json.loads(r.stdout)["failed"]
        marked = {"name": "floor", "backdrop": True, "true_depth_frac": 0.2}
        self.assertEqual(run(dict(marked, true_depth_spans=[[0.0, 3.4]], scenery=[[0, 3.4]])), (0, []))
        self.assertEqual(run(dict(marked, true_depth_spans=[], scenery=[])), (0, []))
        self.assertEqual(run(dict(marked, true_depth_spans=[[12.0, 16.0]], scenery=[[0, 3.4]])), (1, ["stage-floor-depth"]))
        self.assertEqual(run(dict(marked, true_depth_frac=1.0, true_depth_spans=[[0.0, 20.0]], scenery=[])), (1, ["stage-floor-depth"]))

    def test_the_tap_check_is_documented_as_a_state_check(self):
        self.assertIn("a state check, not a pixel check", read("references/qa.md"))
        self.assertIn("not pixels", self.result(self.trace())["first-tap-opens-app"]["target"])


KIT_PROBE = """
import * as THREE from "three";
import * as kit from "./stage-kit.js";
const out = {};
const scene = new THREE.Scene(), cam = new THREE.PerspectiveCamera(32, 16 / 9, 0.1, 100);
const end = kit.makeEndCard(scene, new THREE.Texture());
const C = 60, at = (dur, t) => { const fx = end.update(t, C, dur, cam); return [fx.camera.pos[2], end.logo.scale.x]; };
const old = (dur, t) => [5.9 + (5.3 - 5.9) * ((t - C) / (dur - C)), kit.K(t, [[C, 1.3], [C + 0.5, 1.0, "o5"], [dur, 1.035, "lin"]])];
out.before = end.update(C - 1, C, C + 6.95, cam);
out.legacy = [4.2, 4.4].map((h) => [0.3, 1, 2.5, h].map((x) => [at(C + h, C + x), old(C + h, C + x)]));
out.hold = []; for (let x = 0; x <= 6.951; x += 0.05) out.hold.push(at(C + 6.95, Math.min(C + x, C + 6.95)));
out.ownEnd = at(C + 6.95, C + 4.2);
const home = new THREE.Texture(), a = new THREE.Texture(), b = new THREE.Texture();
const s = kit.makePhoneScreen({ width: 0.99, home });
const U = s.uniforms, snap = (t, tap) => { s.update(t, tap, [[0, a], [20, b]]); return { open: U.uOpen.value, slide: U.uSlide.value, a: U.tA.value === a, b: U.tB.value === b }; };
out.screen = { name: s.mesh.name, mark: s.mesh.userData.pv, uniforms: Object.keys(U).sort(), home: U.tH.value === home,
  before: snap(9.9, 10), atTap: snap(10, 10), mid: snap(10.2, 10), opened: snap(10.47, 10), noTap: snap(3, null),
  sliding: snap(20.2, 10), slid: snap(20.5, 10) };
out.float = { full: kit.gentleFloat(1.7, 1), touch: kit.gentleFloat(1.7, 0),
  level: [8, 9.3, 9.65, 10, 10.2, 10.35, 10.75, 11.2, 12].map((t) => kit.floatLevel(t, [10])), none: kit.floatLevel(5, []) };
let still = 0; for (let t = 0; t < 60; t += 1 / 30) { const p = kit.gentleFloat(t, 0), q = kit.gentleFloat(t + 1 / 30, 0);
  if ([0, 1].every((k) => Math.abs(p.pos[k] - q.pos[k]) < 1e-6) && [0, 1].every((k) => Math.abs(p.rot[k] - q.rot[k]) < 1e-6)) still++; }
out.float.stillFrames = still;
const m = new THREE.ShaderMaterial({ vertexShader: "void main(){ gl_Position = vec4(position, 1.0); }", fragmentShader: "void main(){}" });
const back = kit.backdropDepth(m), sh = { uniforms: {}, vertexShader: m.vertexShader };
m.onBeforeCompile(sh);
out.backdrop = { value: back.value, mark: m.userData.pvBackdrop === back, depthWrite: m.depthWrite, uniform: sh.uniforms.uPvBack === back, shader: sh.vertexShader };
const scen = kit.backdropDepth(new THREE.MeshBasicMaterial(), [[1, 2], [5, 6]]);
out.scenery = { declared: scen.scenery, values: [0.5, 1, 1.5, 2, 3, 5.5, 7].map((t) => { scen.at(t); return scen.value; }) };
out.kit = kit.KIT_VERSION;
const DECLARED = { taps: [{ t: 1, kind: "phone" }, { t: 2, kind: "chime" }] };
out.taps = [kit.tapTimes(DECLARED), kit.tapTimes(DECLARED, "chime"), kit.tapTimes({}),
  [0.5, 1, 1.2, 2].map((t) => kit.tapContact(t, 1)), kit.tapContact(5, 2)];
const prop = new THREE.Group();
out.touch = [0, 1, 2, 3].map((t) => [kit.touchProp(prop, t, [1, 3], [1, 0, 0], [0, 0, 0.5]), prop.position.toArray()]);
out.touchMark = prop.userData.pvTouch;
const shot = new THREE.PerspectiveCamera(32, 16 / 9, 0.1, 100), ref = new THREE.PerspectiveCamera(32, 16 / 9, 0.1, 100);
const overCard = kit.makeEndCard(new THREE.Scene(), new THREE.Texture(), { over: true });
const refCard = kit.makeEndCard(new THREE.Scene(), new THREE.Texture());
const view = (card, cam) => {
  const p = card.logo.position.clone().project(cam), r = card.rays.position.clone().project(cam);
  const n = new THREE.Vector3(0, 0, 1).applyQuaternion(card.logo.quaternion);
  return { screen: [p.x, p.y, r.x, r.y], dist: card.logo.position.distanceTo(cam.position),
    facing: n.dot(cam.position.clone().sub(card.logo.position).normalize()) };
};
out.over = [C + 0.4, C + 1, C + 2.5, C + 6.9].map((t) => {
  shot.position.set(0.4, 0.3, 4.2 - 0.05 * (t - C));
  shot.lookAt(0.1, -0.05, 0);
  const fx = overCard.update(t, C, C + 6.95, shot);
  const r = refCard.update(t, C, C + 6.95, ref);
  ref.position.set(...r.camera.pos);
  ref.lookAt(...r.camera.look);
  ref.updateMatrixWorld();
  return { camera: fx.camera, stageFade: fx.stageFade, effectsFade: fx.effectsFade, refFade: r.stageFade, refEffects: r.effectsFade,
    bloom: [fx.bloom, r.bloom], got: view(overCard, shot), want: view(refCard, ref),
    veil: [overCard.veil.visible, overCard.veil.material.uniforms.uK.value] };
});
const veilAt = (t) => { const fx = overCard.update(t, C, C + 6.95, shot); return [overCard.veil.visible, overCard.veil.material.uniforms.uK.value, fx.stageFade]; };
out.veil = { before: veilAt(C - 0.5), cut: veilAt(C), mid: veilAt(C + 0.2), done: veilAt(C + kit.END_CARD_BLACK_S), late: veilAt(C + 6.9),
  inScene: overCard.veil.parent !== null, refInScene: refCard.veil.parent !== null, depthTest: overCard.veil.material.depthTest,
  culled: overCard.veil.frustumCulled, order: [overCard.veil.renderOrder, overCard.logo.renderOrder, overCard.rays.renderOrder],
  shader: overCard.veil.material.fragmentShader, blackS: kit.END_CARD_BLACK_S };
out.overDepth = [overCard.logo.material.depthTest, overCard.rays.material.depthTest, refCard.logo.material.depthTest];
out.overBefore = overCard.update(C - 1, C, C + 6.95, shot);
const isolate = (flag) => {
  if (flag) globalThis.window = { __ENDCARD: true };
  const sc = new THREE.Scene(), ticket = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial());
  sc.add(ticket);
  sc.background = new THREE.Color(1, 0.7, 0.3);
  const card = kit.makeEndCard(sc, new THREE.Texture(), { over: true });
  delete globalThis.window;
  card.update(C + 1, C, C + 6.95, shot);
  ticket.visible = true;
  sc.onBeforeRender();
  return { ticket: ticket.visible, logo: card.logo.visible, rays: card.rays.visible, background: sc.background !== null };
};
out.endcardOnly = [isolate(true), isolate(false)];
const colours = (opts) => {
  const sc = new THREE.Scene(), card = kit.makeEndCard(sc, new THREE.Texture(), opts);
  const ring = sc.children.find((o) => o.geometry && o.geometry.type === "RingGeometry");
  const u = card.rays.material.uniforms;
  return { glow: ring.material.color.toArray(), rays: [u.uIn.value.toArray(), u.uOut.value.toArray()] };
};
out.cardColours = [colours(undefined), colours({ glow: [0.2, 0.4, 0.6], rays: [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]] })];
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node") and three_ready(), "SKIPPED: the stage kit test needs node and three.js (a checkout's node_modules, else npm to fetch the pinned one)")
class TestStageKit(Tmp):
    @classmethod
    def setUpClass(cls):
        d = tempfile.mkdtemp(prefix="pv-kit-")
        try:
            shutil.copy(os.path.join(SKILL, "templates", "stage-kit.js"), d)
            with open(os.path.join(d, "probe.mjs"), "w", encoding="utf-8") as fh:
                fh.write(KIT_PROBE)
            with open(os.path.join(d, "package.json"), "w", encoding="utf-8") as fh:
                fh.write('{"type": "module"}')
            os.makedirs(os.path.join(d, "node_modules"))
            os.symlink(os.path.dirname(three_build()), os.path.join(d, "node_modules", "three"))
            r = subprocess.run(["node", "probe.mjs"], cwd=d, capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                raise AssertionError(r.stderr[-3000:])
            cls.out = json.loads(r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_the_declared_taps_drive_the_touch(self):
        every, security, none, contact, far = self.out["taps"]
        self.assertEqual((every, security, none), ([1, 2], [2], []))
        self.assertEqual((contact[0], contact[1], contact[3], far), (0, 1, 0, 0), "1 on the tap, 0 away from it")
        self.assertTrue(0 < contact[2] < 1)
        self.assertEqual(self.out["touch"], [[0, [1, 0, 0]], [1, [0, 0, 0.5]], [0, [1, 0, 0]], [1, [0, 0, 0.5]]],
                         "touchProp puts the prop on its touch place on each tap and at rest away from them")
        self.assertEqual(self.out["touchMark"], {"at": [0, 0, 0.5]})

    def test_an_end_card_of_its_own_length_plays_as_it_always_did(self):
        self.assertEqual(self.out["before"], {"stageFade": 1, "active": False})
        for rows in self.out["legacy"]:
            for new, old in rows:
                self.assertAlmostEqual(new[0], old[0], places=9)
                self.assertAlmostEqual(new[1], old[1], places=9)

    def test_an_end_card_frame_shows_only_the_card(self):
        """EL-3 is measured on end-card frames (qa/visual.py endcard): with window.__ENDCARD the held ticket and the
        background are hidden just before each render, whatever the film set; without it nothing is hidden."""
        on, off = self.out["endcardOnly"]
        self.assertEqual(on, {"ticket": False, "logo": True, "rays": True, "background": False})
        self.assertEqual(off, {"ticket": True, "logo": True, "rays": True, "background": True})

    def test_the_held_shot_goes_black_as_the_card_comes_up(self):
        """SW-10: the logo has transparency, so as the bumper fades in the held shot fades
        out under it, together, ending on pure black: a full-screen black veil, drawn after the whole shot and under
        the card, from 0 at the logo cut to 1 when the logo's own fade-in ends."""
        v = self.out["veil"]
        self.assertEqual(v["blackS"], 0.55, "the logo is fully opaque 0.55 s past the cut")
        self.assertEqual(v["before"], [False, 0, 1], "the shot holds untouched before the logo cut")
        self.assertEqual(v["cut"][:2], [True, 0])
        self.assertTrue(0 < v["mid"][1] < 1 and abs(v["mid"][2] - (1 - v["mid"][1])) < 1e-9, v["mid"])
        self.assertEqual(v["done"], [True, 1, 0], "black once the fade completes")
        self.assertEqual(v["late"], [True, 1, 0], "and black to the film's end")
        self.assertEqual((v["inScene"], v["refInScene"]), (True, False), "only the over card draws a veil")
        self.assertEqual((v["depthTest"], v["culled"]), (False, False))
        self.assertLess(v["order"][0], min(v["order"][1:]), "under the logo and rays, over everything else")
        self.assertIn("vec4(0.0, 0.0, 0.0, uK)", v["shader"])
        self.assertTrue(0 < self.out["over"][0]["veil"][1] < 1, "still fading at the cut plus 0.4 s")
        for row in self.out["over"][1:]:
            self.assertEqual(row["veil"], [True, 1], row)
            self.assertEqual(row["stageFade"], 0, "the film's own backdrop and dust fade with it")

    def test_the_card_comes_up_over_the_held_shot(self):
        """SW-10: with { over: true } the card keeps the shot's camera and draws the logo where the end-card
        camera of the approved films put it, on top of everything."""
        self.assertEqual(self.out["overBefore"], {"stageFade": 1, "active": False})
        self.assertEqual(self.out["overDepth"], [False, False, True])
        for row in self.out["over"]:
            self.assertIsNone(row["camera"], "the shot keeps its camera")
            self.assertAlmostEqual(row["effectsFade"], row["refEffects"], places=9, msg="themed effects still fade (EL-4)")
            self.assertAlmostEqual(row["refFade"], row["refEffects"], places=9, msg="without over the stage dims as before")
            self.assertAlmostEqual(row["bloom"][0], row["bloom"][1], places=9)
            for a, b in zip(row["got"]["screen"], row["want"]["screen"]):
                self.assertAlmostEqual(a, b, places=6, msg="the logo and rays land where the approved camera showed them")
            self.assertAlmostEqual(row["got"]["dist"], row["want"]["dist"], places=6, msg="at the approved size")
            self.assertAlmostEqual(row["got"]["facing"], row["want"]["facing"], places=6, msg="facing the camera as approved")

    def test_the_starter_film_fades_the_card_in_over_its_last_shot(self):
        src = read("templates/film.starter.js")
        self.assertIn("makeEndCard(scene, T.logo, { ...END_CARD, over: true })", src)
        self.assertIn("const END_CARD = __END_CARD__;", src)
        self.assertLess(src.index("cam.lookAt(0, -0.12, 0);"), src.index("const fx = end.update(t, LOGO_CUT, DUR, cam);"),
                        "the shot sets the camera before the card reads it")


    def test_the_logo_holds_for_the_stinger_with_its_push_easing_to_rest(self):
        z, scale = self.out["ownEnd"]
        self.assertAlmostEqual(z, 5.3, places=6)
        self.assertAlmostEqual(scale, 1.035, places=6)
        zs = [row[0] for row in self.out["hold"]]
        self.assertTrue(all(b <= a + 1e-12 for a, b in zip(zs, zs[1:])), "the push never reverses")
        steps = [a - b for a, b in zip(zs, zs[1:])]
        own = steps[40]
        self.assertAlmostEqual(steps[84], own, delta=own * 0.05, msg="no jump in speed where the card's own animation ends")
        self.assertLess(steps[-2], own * 0.08, "by the end of the film the push has settled: no hard stop (MO-6)")
        self.assertAlmostEqual(zs[-1], 5.3 - (0.6 / 4.2) * 2.75 / 2, places=4)
        scales = [row[1] for row in self.out["hold"][11:]]
        self.assertTrue(all(b >= a - 1e-12 for a, b in zip(scales, scales[1:])))

    def test_the_phone_shows_the_generic_home_until_the_first_tap_then_the_app_opens(self):
        s = self.out["screen"]
        self.assertEqual((s["name"], s["mark"], s["home"]), ("pv-phone-screen", "phone-screen", True))
        self.assertEqual(s["before"]["open"], 0)
        self.assertEqual(s["atTap"]["open"], 0)
        self.assertTrue(0 < s["mid"]["open"] < 1)
        self.assertEqual(s["opened"]["open"], 1)
        self.assertTrue(s["opened"]["a"], "it lands on the first nav row, the app's Home")
        self.assertEqual(s["noTap"]["open"], 1)

    def test_a_screen_change_is_an_opaque_slide(self):
        s = self.out["screen"]
        self.assertTrue(0 < s["sliding"]["slide"] < 1 and s["sliding"]["a"] and s["sliding"]["b"])
        self.assertEqual((s["slid"]["slide"], s["slid"]["b"]), (0, True))

    def test_the_screen_offers_no_brightness_setting(self):
        self.assertEqual(self.out["screen"]["uniforms"], ["tA", "tB", "tH", "uAspect", "uOpen", "uSlide", "uTap"])
        kit = read("templates/stage-kit.js")
        screen = kit[kit.index("export function makePhoneScreen"):kit.index("export function mulberry32")]
        self.assertEqual(len(re.findall(r"\* 0\.9, 1\.0\)", screen)), 2, "one fixed level on both paths, before and after the open")
        for word in ("uDim", "uBright", "uWake", "uSleep", "uBA", "uBB"):
            self.assertNotIn(word, screen)

    def test_the_float_is_least_at_a_touch_and_never_gone(self):
        f = self.out["float"]
        for k in ("pos", "rot"):
            for full, touch in zip(f["full"][k][:2], f["touch"][k][:2]):
                self.assertNotEqual(touch, 0)
                self.assertAlmostEqual(touch / full, 0.3, places=6)
        lv = f["level"]
        self.assertEqual((lv[0], lv[1], lv[3], lv[4], lv[5], lv[-1], f["none"]), (1, 1, 0, 0, 0, 1, 1))
        self.assertTrue(0 < lv[2] < 1 and 0 < lv[6] < 1 and 0 < lv[7] <= 1)
        self.assertEqual(f["stillFrames"], 0, "even at a touch no two frames in a row are the same")

    def test_a_stage_layer_is_sent_to_the_far_plane(self):
        b = self.out["backdrop"]
        self.assertEqual((b["value"], b["mark"], b["depthWrite"], b["uniform"]), (1, True, False, True))
        self.assertIn("uniform float uPvBack;", b["shader"])
        self.assertRegex(b["shader"], r"gl_Position\.z = mix\(gl_Position\.z, gl_Position\.w \* 0\.99999, uPvBack\);\s*\}$")
        starter = read("templates/film.starter.js")
        self.assertIn("backdropDepth(backdrop.material);", starter)

    def test_a_layer_keeps_its_own_depth_only_inside_its_declared_scenery_spans(self):
        s = self.out["scenery"]
        self.assertEqual(s["declared"], [[1, 2], [5, 6]])
        self.assertEqual(s["values"], [1, 0, 0, 0, 1, 0, 1])

    def test_the_kit_carries_its_version(self):
        self.assertEqual(self.out["kit"], 2)
        self.assertIn("window.__pvKit = KIT_VERSION", read("templates/stage-kit.js"))


TRACE_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script type="importmap">{"imports": {"three": "./vendor/three/three.module.js"}}</script></head>
<body><div id="stage" data-width="1920" data-height="1080"></div>
<script>
let done; window.__film = { ready: new Promise(function (r) { done = r; }), resolve: done, render: null, time: 0 };
</script>
<script type="module" src="src/film.js"></script></body></html>"""

TRACE_FILM = """import * as THREE from "three";
import { makePhoneScreen, gentleFloat, floatLevel, backdropDepth, touchProp } from "./stage-kit.js";
const scene = new THREE.Scene();
const cam = new THREE.PerspectiveCamera(32, 1920 / 1080, 0.1, 100);
cam.position.set(0, 0, 5.9); cam.lookAt(0, -0.12, 0);
const tex = new THREE.Texture();
const screen = makePhoneScreen({ width: 0.99, home: new THREE.Texture() });
const phone = new THREE.Group(); phone.add(screen.mesh); scene.add(phone);
const plane = () => new THREE.Mesh(new THREE.PlaneGeometry(40, 30), new THREE.MeshBasicMaterial({ transparent: true }));
const floor = plane(); floor.name = "floor"; floor.rotation.x = -Math.PI / 2; floor.position.y = -1.8; scene.add(floor);
const wall = plane(); wall.name = "wall"; wall.position.z = -6; scene.add(wall);
__SETUP__
window.__pvScene = scene; window.__pvCamera = cam;
window.__film.render = (t) => { __MOVE__ screen.update(t, 2.0, [[0, tex]]); scene.updateMatrixWorld(); cam.updateMatrixWorld(); };
window.__film.resolve();
"""


# the stage-kit film above with the item's face marked left of the phone, the phone shown (__PHONE__ true) or not
CLOSING_FILM = (TRACE_FILM.replace("touchProp }", "touchProp, markItemFace }")
                .replace("__SETUP__", "const art = markItemFace(new THREE.Mesh(new THREE.PlaneGeometry(1.4, 1.8), "
                                      "new THREE.MeshBasicMaterial())); art.name = 'artwork'; art.position.x = -1.5; scene.add(art); "
                                      "phone.position.x = 1.4; phone.visible = __PHONE__;")
                .replace("__MOVE__", ""))


@unittest.skipUnless(shutil.which("node") and three_ready() and chrome(),
                     "SKIPPED: the stage trace needs node, Chrome and three.js (a checkout's node_modules, else npm to fetch the pinned one)")
class TestTraceRecordsTheStageKitsMarks(Tmp):
    def stage(self, setup, move):
        trace = self.traced(TRACE_FILM.replace("__SETUP__", setup).replace("__MOVE__", move))
        checks, warnings = stage_checks.evaluate(trace, {"taps": [2.0]})
        self.assertEqual((trace["stage"]["kit"], warnings), (2, []))
        return trace, {c["id"]: c for c in checks}

    def traced(self, film_js, kit=lambda text: text, names=None):
        d = os.path.join(self.tmp, "film")
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(os.path.join(d, "src"))
        os.makedirs(os.path.join(d, "vendor", "three"))
        for f in ("three.module.js", "three.core.js"):
            if os.path.isfile(os.path.join(three_build(), f)):
                shutil.copy(os.path.join(three_build(), f), os.path.join(d, "vendor", "three", f))
        with open(os.path.join(SKILL, "templates", "stage-kit.js"), encoding="utf-8") as fh:
            kit_text = kit(fh.read())
        with open(os.path.join(d, "src", "stage-kit.js"), "w", encoding="utf-8") as fh:
            fh.write(kit_text)
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(TRACE_PAGE)
        with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
            fh.write(film_js)
        out = os.path.join(self.tmp, "trace.json")
        r = subprocess.run(["node", os.path.join(SKILL, "scripts", "qa", "trace.mjs"), "--film", d, "--duration", "5", "--out", out,
                            *(["--names", json.dumps(names)] if names is not None else [])],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        with open(out, encoding="utf-8") as fh:
            return json.load(fh)

    # a pack's compat.names in the shape packs.COMPAT_NAMES gives, with stand-in earlier names
    EARLIER = {k: k.replace("pv", "old", 1) if k != "pv" else "old" for k in packs.COMPAT_NAMES}

    def earlier_kit(self, text):
        """The stage kit as an earlier version wrote it: its global and marks under the earlier names."""
        text = text.replace("window.__pvKit", "window." + self.EARLIER["__pvKit"])
        for k in ("pvTouch", "pvFrame", "pvFace", "pvBackdrop"):
            text = text.replace("userData." + k, "userData." + self.EARLIER[k])
        return text.replace('userData.pv = "phone-screen"', f'userData.{self.EARLIER["pv"]} = "phone-screen"')

    def earlier_globals(self, film_js):
        return film_js.replace("window.__pvScene = scene; window.__pvCamera = cam;",
                               f"window.{self.EARLIER['__pvScene']} = scene; window.{self.EARLIER['__pvCamera']} = cam;")

    def test_a_film_on_an_earlier_kit_or_with_earlier_globals_is_traced_through_the_packs_names(self):
        self.assertTrue(all(self.EARLIER[k] != k for k in packs.COMPAT_NAMES))
        setup, move = "backdropDepth(floor.material);", "touchProp(phone, t, [2.0], [0.9, 0.2, 0], [0, 0, 0.3]);"
        film = TRACE_FILM.replace("__SETUP__", setup).replace("__MOVE__", move)
        want = self.traced(film)["stage"]
        for why, kit, js in (("made with the old kit", self.earlier_kit, self.earlier_globals(film)),
                             ("kit refreshed, film.js still on the old globals", lambda t: t, self.earlier_globals(film))):
            with self.subTest(why):
                got = self.traced(js, kit, self.EARLIER)["stage"]
                self.assertEqual((got["kit"], got["floors"], len(got["phone_screens"]), got["touches"]),
                                 (want["kit"], want["floors"], len(want["phone_screens"]), want["touches"]))

    def test_without_the_packs_names_older_names_go_unrecognised(self):
        film = self.earlier_globals(TRACE_FILM.replace("__SETUP__", "").replace("__MOVE__", ""))
        d = os.path.join(self.tmp, "film")
        self.traced(TRACE_FILM.replace("__SETUP__", "").replace("__MOVE__", ""))
        with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
            fh.write(film)
        for names in (None, {}):
            with self.subTest(names=names):
                r = subprocess.run(["node", os.path.join(SKILL, "scripts", "qa", "trace.mjs"), "--film", d, "--duration", "1",
                                    "--out", os.path.join(self.tmp, "t.json"),
                                    *(["--names", json.dumps(names)] if names is not None else [])],
                                   capture_output=True, text=True, timeout=300)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("__pvScene", r.stderr + r.stdout)
        kit = self.traced(TRACE_FILM.replace("__SETUP__", "backdropDepth(floor.material);").replace("__MOVE__", ""),
                          self.earlier_kit)["stage"]
        self.assertEqual((kit["kit"], [f["backdrop"] for f in kit["floors"]], kit["phone_screens"]), (None, [False], []))

    def test_the_closing_pair_is_measured_from_a_real_stage_kit_trace(self):
        # the item's face (markItemFace) left and the phone's open screen halfway through the name line (4 s)
        rule = {"rule": "XX-7", "check": "closing-pair", "type": "closing-staging", "params": {"min_width": 0.15}}
        T = {"words": [{"line": 1, "text": "Hello.", "start": 0.5, "end": 1.0}, {"line": 2, "text": "Pass.", "start": 3.6, "end": 4.4},
                       {"line": 3, "text": "Made", "start": 4.6, "end": 4.9}]}
        side_by_side = self.traced(CLOSING_FILM.replace("__PHONE__", "true"))
        self.assertTrue(side_by_side["stage"]["faces"], "the marked face is in the trace")
        row = timing_checks.closing_staging_row(side_by_side, T, rule)
        self.assertTrue(row["pass"], row["value"])
        alone = timing_checks.closing_staging_row(self.traced(CLOSING_FILM.replace("__PHONE__", "false")), T, rule)
        self.assertFalse(alone["pass"])
        self.assertIn("open phone screen", alone["value"])

    def test_a_film_built_with_the_kit_passes(self):
        trace, c = self.stage("backdropDepth(floor.material);",
                              "const f = gentleFloat(t, floatLevel(t, [2.0])); phone.position.set(f.pos[0], f.pos[1], 0); phone.rotation.set(f.rot[0], f.rot[1], 0);")
        self.assertEqual([f["name"] for f in trace["stage"]["floors"]], ["floor"], "the upright wall is not a floor")
        self.assertEqual(trace["stage"]["floors"][0], {"name": "floor", "backdrop": True, "true_depth_frac": 0, "true_depth_spans": [], "scenery": []})
        self.assertEqual(len(trace["stage"]["phone_screens"][0]["open"]), trace["samples"])
        for cid in ("first-tap-opens-app", "phone-floats", "stage-floor-depth"):
            self.assertTrue(c[cid]["pass"], c[cid])

    def test_the_trace_measures_where_the_touching_prop_lands(self):
        declared = [2.0, 4.0]
        touch = lambda times: f"touchProp(phone, t, {times}, [0.9, 0.2, 0], [0, 0, 0.3]);"
        row = lambda trace: {c["id"]: c for c in stage_checks.evaluate(trace, {"taps": [2.0]}, declared=declared)[0]}["tap-touches"]
        trace, _ = self.stage("backdropDepth(floor.material);", touch("[2.0, 4.0]"))
        self.assertEqual(len(trace["stage"]["touches"]), 2)
        for got, want in zip(trace["stage"]["touches"], declared):
            self.assertAlmostEqual(got, want, delta=0.04, msg="measured from the prop's own traced position")
        self.assertTrue(row(trace)["pass"], row(trace))
        late, _ = self.stage("backdropDepth(floor.material);", touch("[2.0, 5.0]"))
        self.assertAlmostEqual(late["stage"]["touches"][1], 5.0, delta=0.04)
        self.assertFalse(row(late)["pass"], "the second touch is drawn 1 s after its declared tap and its sound")
        self.assertEqual((row(late)["value"]["taps_without_a_touch"], len(row(late)["value"]["touches_without_a_sound"])), ([4.0], 1))
        ignored, _ = self.stage("backdropDepth(floor.material);", touch("[2.0, 4.0]") + " phone.position.set(0.9, 0.2, 0);")
        self.assertEqual(ignored["stage"]["touches"], [], "a film that calls the kit and then draws the prop elsewhere has no touch")
        self.assertFalse(row(ignored)["pass"])
        plain, _ = self.stage("", "")
        self.assertEqual(plain["stage"]["touches"], [])
        self.assertFalse(row(plain)["pass"], "a touch drawn without the kit is not a touch the check can see")
        ghost = "const ghost = new THREE.Group(); scene.add(ghost);"
        slab = " ghost.add(new THREE.Mesh(new THREE.PlaneGeometry(0.5, 1), new THREE.MeshBasicMaterial()));"
        for setup, move, why in (
                (ghost, "touchProp(ghost, t, [2.0, 4.0], [0.9, 0.2, 0], [0, 0, 0.3]);", "an empty group touching at the declared times"),
                (ghost + slab + " ghost.visible = false;", "touchProp(ghost, t, [2.0, 4.0], [0.9, 0.2, 0], [0, 0, 0.3]);", "a hidden prop"),
                (ghost + slab + " ghost.children[0].visible = false;", "touchProp(ghost, t, [2.0, 4.0], [0.9, 0.2, 0], [0, 0, 0.3]);", "a prop whose only mesh is hidden"),
                (ghost + slab, "touchProp(ghost, t, [2.0, 4.0], [60, 0.2, 0], [50, 0, 0.3]);", "a touch outside the frame"),
                ("", "touchProp(phone, t, [], [0, 0, 0.3], [0, 0, 0.31]);", "no taps, with the rest and touch places together")):
            trace, _ = self.stage(setup, move)
            self.assertEqual(trace["stage"]["touches"], [], why)
            self.assertFalse(row(trace)["pass"], why)
        shown, _ = self.stage(ghost + slab, "touchProp(ghost, t, [2.0, 4.0], [0.9, 0.2, 0], [0, 0, 0.3]);")
        self.assertTrue(row(shown)["pass"], "the same group, visible and holding a visible mesh, is a touch")
        near, _ = self.stage("", "touchProp(phone, t, [2.0, 2.8], [0.9, 0.2, 0], [0, 0, 0.3]);")
        self.assertEqual(len(near["stage"]["touches"]), 2, "taps at the least spacing check-plan allows are two touches")

    def test_the_trace_records_an_overlay_framed_in_its_item(self):
        import timing_checks
        rule = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
                "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}
        setup = ('import { frameInItem } from "./stage-kit.js";'
                 ' const item = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.6), new THREE.MeshBasicMaterial()); item.name = "item"; scene.add(item);'
                 ' const clip = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial()); clip.name = "clip";'
                 ' frameInItem(item, clip, { border: 0.04 }); __AFTER__')
        move = "item.rotation.y = 0.2 * Math.sin(t); clip.visible = t >= 2 && t <= 4;"

        def fill(after):
            trace, _ = self.stage(setup.replace("__AFTER__", after), move)
            plan = {"overlay_windows": [{"from": 2.0, "to": 4.0, "border": 0.04}]}
            return trace, {c["id"]: c for c in timing_checks.evaluate(trace, plan, {"words": []}, False, [rule])[0]}["overlay-fill"]

        trace, row = fill("")
        mark = trace["stage"]["frames"][0]
        self.assertEqual((mark["name"], mark["item"], mark["border"]), ("clip", "item", 0.04))
        self.assertTrue(row["pass"], row)
        self.assertGreater(row["value"][0]["least_cover"], 0.99)
        _, small = fill("clip.scale.multiplyScalar(0.85);")
        self.assertFalse(small["pass"], "item art shows inside the border")
        _, big = fill("clip.scale.multiplyScalar(1.2);")
        self.assertFalse(big["pass"], "the overlay crosses the item's edge")
        self.assertIn("edge", big["value"][0]["problem"])

    def test_an_overlay_framed_in_a_second_scene_is_traced_at_its_effective_opacity(self):
        import timing_checks
        rule = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
                "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}
        setup = ('import { frameInItem } from "./stage-kit.js"; const other = new THREE.Scene(); const rr = new THREE.WebGLRenderer();'
                 ' const item = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.6), new THREE.MeshBasicMaterial()); item.name = "item"; other.add(item);'
                 ' const clip = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.ShaderMaterial({ transparent: true, uniforms: { uOpacity: { value: 1 } } }));'
                 ' clip.name = "clip"; frameInItem(item, clip, { border: 0.04 });')

        def fill(opacity, draw="rr.render(other, cam);"):
            move = (f"item.rotation.y = 0.2 * Math.sin(t); clip.visible = t >= 2 && t <= 4; clip.material.uniforms.uOpacity.value = {opacity};"
                    f" {draw}")
            trace, _ = self.stage(setup, move)
            plan = {"overlay_windows": [{"from": 2.0, "to": 4.0, "border": 0.04}]}
            return trace, {c["id"]: c for c in timing_checks.evaluate(trace, plan, {"words": []}, False, [rule])[0]}["overlay-fill"]

        trace, row = fill("1")
        self.assertEqual(trace["stage"]["frames"][0]["name"], "clip")
        self.assertTrue(row["pass"], row)
        _, faint = fill("t < 3 ? 1 : 0.5")
        self.assertIn("full opacity", faint["value"][0]["problem"])
        _, decoy = fill("1", draw="")
        self.assertFalse(decoy["pass"], "an overlay in a scene no renderer is given")
        self.assertIn("not measured", decoy["value"][0]["problem"])

    def test_an_opaque_material_counts_as_shown_whatever_its_opacity(self):
        import timing_checks
        rule = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
                "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}
        setup = ('import { frameInItem } from "./stage-kit.js";'
                 ' const item = new THREE.Mesh(new THREE.PlaneGeometry(1, 1.6), new THREE.MeshBasicMaterial()); item.name = "item"; scene.add(item);'
                 ' const clip = new THREE.Mesh(new THREE.PlaneGeometry(0.1, 0.1), new THREE.MeshBasicMaterial({ opacity: 0.04 })); clip.name = "clip";'
                 ' frameInItem(item, clip, { border: 0.04 }); clip.scale.multiplyScalar(0.1);')
        trace, _ = self.stage(setup, "item.rotation.y = 0.2 * Math.sin(t);")
        plan = {"overlay_windows": {"none": "this film shows no overlay"}}
        row = {c["id"]: c for c in timing_checks.evaluate(trace, plan, {"words": []}, False, [rule])[0]}["overlay-fill"]
        self.assertFalse(row["pass"], row)
        self.assertIn("a framed overlay is shown", row["value"])

    def test_a_plain_floor_and_a_still_phone_fail(self):
        _, c = self.stage("", "")
        self.assertFalse(c["stage-floor-depth"]["pass"], c["stage-floor-depth"])
        self.assertFalse(c["phone-floats"]["pass"], c["phone-floats"])
        self.assertTrue(c["first-tap-opens-app"]["pass"], c["first-tap-opens-app"])

    def test_a_floor_at_its_own_depth_inside_a_declared_scenery_span_passes(self):
        trace, c = self.stage("const back = backdropDepth(floor.material, [[0, 1]]);", "back.at(t); phone.position.x = Math.sin(t) * 0.01;")
        self.assertTrue(c["stage-floor-depth"]["pass"], c["stage-floor-depth"])
        f = trace["stage"]["floors"][0]
        self.assertAlmostEqual(f["true_depth_frac"], 0.2, delta=0.02)
        self.assertEqual((f["scenery"], len(f["true_depth_spans"])), ([[0, 1]], 1))
        self.assertAlmostEqual(f["true_depth_spans"][0][1], 1.0, delta=0.05)

    def test_one_floor_inside_its_span_passes_and_the_same_floor_outside_it_fails(self):
        setup = "const back = backdropDepth(floor.material, [[0, 1]]);"
        move = "phone.position.x = Math.sin(t) * 0.01;"
        trace, c = self.stage(setup, "back.at(t); " + move)
        self.assertTrue(c["stage-floor-depth"]["pass"], c["stage-floor-depth"])
        self.assertIsNone(c["stage-floor-depth"]["value"][0]["problem"])
        # the same film, but the floor is also given its own depth from 3 s to 4 s, where nothing was declared
        trace, c = self.stage(setup, "back.at(t); if (t >= 3 && t <= 4) back.value = 0; " + move)
        row = c["stage-floor-depth"]
        self.assertFalse(row["pass"], row)
        self.assertIn("outside a declared scenery span", row["value"][0]["problem"])
        stray = [s for s in trace["stage"]["floors"][0]["true_depth_spans"] if s[0] > 2]
        self.assertEqual(len(stray), 1)
        self.assertAlmostEqual(stray[0][0], 3.0, delta=0.05)
        self.assertAlmostEqual(stray[0][1], 4.0, delta=0.05)

    def test_a_marked_floor_switched_to_its_own_depth_with_nothing_declared_fails(self):
        _, c = self.stage("const back = backdropDepth(floor.material);", "back.value = 0; phone.position.x = Math.sin(t) * 0.01;")
        self.assertFalse(c["stage-floor-depth"]["pass"], "the mark is there, the floor is not at backdrop depth")
        _, c = self.stage("const back = backdropDepth(floor.material, [[1.5, 2.5]]);", "back.at(t); phone.position.x = Math.sin(t) * 0.01;")
        self.assertFalse(c["stage-floor-depth"]["pass"], "a scenery span over the tap at 2.0 s")


# ---------------------------------------------------------------- the rules are written down where the skill reads them

class TestSecureEntryBeat(Tmp):
    """PA-9: the brand's required tap in the last third of the film ahead of the logo cut; it is skipped only when a brief switches it off and says why."""
    CUTS = [0, 20, 40, 60, 66.95]  # logo cut at 60: the last third runs from 40 to 60
    OPEN = {"shot": 1, "after": 2}

    def setUp(self):
        super().setUp()
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": os.path.join(self.tmp, "out"),
                    "title": "Acme", "page": {"name": "acme"}}
        self.H = promo.paths(self.job)["horizontal"]
        os.makedirs(self.H)

    def brief(self, entry_line):
        self.write("out/BRIEF.md", f"# Promo brief\n\n## 10. House taste\n\n- **Binding rules by area:** PA-9\n{entry_line}\n"
                   f"{NAMES_POLICY}\n\n## 11. Next step\n")

    def a_script(self):
        """The script the script step writes (`done script` refuses a missing one)."""
        with open(os.path.join(self.H, "user_script.txt"), "w", encoding="utf-8") as fh:
            fh.write("A finished line.\n\nThe closing line.\n")

    def refusal(self, taps, entry_line=None, after_approval=None):
        """The brief (with entry_line) is approved, then after_approval, if any, is written into BRIEF.md."""
        with open(os.path.join(self.H, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": self.CUTS, "phrases": [], "taps": taps}, fh)
        if entry_line is not None:
            self.brief(entry_line)
        st = {"steps": {"brief": {"status": "done", "at": "t0"}}}
        promo.pin_assets(self.job, st, approved=True)
        if after_approval is not None:
            self.brief(after_approval)
        return promo.required_tap_refusal(self.job, st)


    def test_reopening_the_brief_clears_the_recorded_opt_out(self):
        st = {"steps": {}, "approved": ["brief"], "required_tap_opt_out": {"off": True, "reason": "the demo has no entry feature"}}
        promo.clear_approvals(st, ["brief"])
        self.assertNotIn("required_tap_opt_out", st)


    def plan(self, taps, where=None):
        with open(os.path.join(where or self.H, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": self.CUTS, "phrases": [], "taps": taps}, fh)


    def gated_job(self, brief_gate):
        job = dict(self.job, cuts=["horizontal"], review={"gates": {g: False for g in promo.GATES} | {"brief": brief_gate, "cut": True}})
        jp = self.write("job.json", json.dumps(job))
        self.brief("- **Door tap (PA-9):** off - the demo has no entry feature")
        self.plan([self.OPEN])
        for extra in (["--part", "fetch"], []):
            r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "promo.py"), "done", jp, "brief", *extra],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        return job, jp


    def qa_row(self, taps, state, job="this job"):
        import run_qa
        self.plan(taps)
        return run_qa.required_tap_row(self.H, self.job if job == "this job" else job, state)


class TestTheRulesAreWrittenDown(unittest.TestCase):
    NEW = ("PT-15", "CO-10", "MO-7", "MO-8", "PS-3", "PS-4", "VO-5", "VO-6", "MU-8", "MU-9", "MU-10", "MU-11", "QA-6", "RP-11",
           "MU-12", "MU-13", "VO-7", "QA-7", "QA-8", "PA-8", "OR-5", "PT-18", "RP-13", "PA-9", "RP-14")


    def test_the_run_notes_carry_the_lane_and_disk_lessons(self):
        text = read("references/headless.md") + read("README.md")
        self.assertIn("sentinel", text)
        self.assertIn("ENOSPC", text)
        head = read("references/headless.md")
        self.assertIn("Open, and not settled in this skill version", head[head.index("## Known contradiction"):][:400])
        self.assertIn("## A job in flight when the skill changes", head)
        self.assertIn("A headless host writes it into the job file from its own record of the operator's choice", head)
        self.assertIn("Those seconds count against the cap nowhere", head)
        for rel in ("references/qa.md", "references/headless.md", "templates/stage-kit.js"):
            text = read(rel)
            self.assertNotIn("a headless host never reads", text, rel)
            self.assertNotIn("In a headless run (`PROMOSKILL_HEADLESS=1`): only", text, rel)
            self.assertNotIn("An interactive run also treats", text, rel)
        self.assertIn("the job file's `older_film: true`, and nothing else", read("references/qa.md"))
        self.assertIn("Films built before the stinger.", read("references/qa.md"))
        self.assertIn("Under headless mode the host offers the operator a way to choose this and writes the choice into the job file", read("references/qa.md"))
        self.assertIn("references/retime.md", read("SKILL.md"))
        retime = read("references/retime.md")
        for must in ("--end-hold", "anchor", "judgement", "previous take's pause"):
            self.assertIn(must, retime)

    def test_nothing_client_specific_and_no_long_dash_went_into_the_skill(self):
        for dp, _, fs in os.walk(SKILL):
            if "__pycache__" in dp:
                continue
            for f in fs:
                if not f.endswith((".md", ".py", ".js", ".mjs", ".json", ".html", ".sh", ".txt", ".in")):
                    continue
                with open(os.path.join(dp, f), encoding="utf-8") as fh:
                    text = fh.read()
                rel = os.path.relpath(os.path.join(dp, f), SKILL)
                self.assertNotIn(chr(0x2014), text, rel)
                if rel != os.path.join("tests", "test_house_rules.py"):
                    self.assertNotIn("bucking", text.lower(), rel)


if __name__ == "__main__":
    unittest.main()
