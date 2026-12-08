"""Regression tests for the defects the first interactive run found: clip and media staging,
the brief's settings and scan, music sections, the transcript's joined words, script imports under pyrun, the on-screen
width search, the vertical page size, the logo region, brand icon fringe, phrase onsets, a failed QA marked done and the named review files.
Standard library, except the classes that say which packages they need (skipped with a reason without them)."""
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("", "brief", "audio", "qa", "film"):
    sys.path.insert(0, os.path.join(SKILL, "scripts", d))
import asset_onscreen
import captions
import composition
import layout_onsets
import lyria_realtime
import make_vertical
import narration
import new_film
import preview_media
import promo
import required_assets
import safe_io
import stage_assets
import text_check
import transcript
import packs
sys.path.insert(0, os.path.join(SKILL, "tests"))
import goldens  # noqa: E402
ESTIMATED = '"estimated_by_the_test": true'


PROMO = os.path.join(SKILL, "scripts", "promo.py")
ROOT_OWNED = os.path.join(SKILL, "tests", "root_owned_skill.py")
HAS_FFMPEG = shutil.which("ffmpeg") is not None
MP4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8
MOV = b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 8


def setUpModule():
    projects.isolate()  # reads with no job see no project, as this module's jobs do


def tearDownModule():
    projects.restore()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-learn-"))
        self.out = os.path.join(self.tmp, "out")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        p = os.path.join(self.tmp, rel)
        if isinstance(data, str) and rel.endswith(("user_script.txt", "BRIEF.md")):
            # a script or brief is written in the brand's own spelling, every written join kept as written (SW-11)
            data = packs.written(data, packs.written_joins())
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if isinstance(data, bytes) else "w", encoding=None if isinstance(data, bytes) else "utf-8") as fh:
            fh.write(data)
        plan = os.path.join(os.path.dirname(p), "plan.json")
        if isinstance(data, str) and rel.endswith("user_script.txt") and data.strip() and (
                not os.path.exists(plan) or ESTIMATED in self.read(plan).decode("utf-8")):
            # the script step writes plan.json beside the script, which the words budget reads (SW-12); one this helper
            # wrote is written again for a new script, a test's own plan never
            with open(plan, "w", encoding="utf-8") as fh:
                json.dump(dict(goldens.estimated_plan(data), estimated_by_the_test=True), fh)
        return p

    def read(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def read_json(self, rel):
        with open(os.path.join(self.tmp, rel), encoding="utf-8") as fh:
            return json.load(fh)


# a qa.json check row for a render that is its house-sounds mix (MU-12), which `done qa:<cut>` needs for a new film
MIXED = {"id": "motion-sounds", "rule": "MU-12", "pass": True, "value": "mixed"}

# a plan.json whose taps pass the default brand's feature checks, which `done qa:<cut>` reads
PLAN = json.dumps({"cuts": [0, 20, 40, 60, 66.95], "phrases": [],
                   "taps": [{"shot": 1, "after": 2}, {"shot": 3, "after": 10, "kind": "chime"}]})


def branded(record):
    """A QA record as run_qa.py writes it for the default brand: its brand, and a passing row for each of the brand's
    rules (promo.brand_rule_rows), which `done qa:<cut>` and deliver.py need."""
    rows = [{"id": i, "rule": "brand", "pass": True, "value": "ok"} for i in promo.brand_rule_rows({})]
    return dict(record, brand=packs.load_brand({})["name"], checks=list(record.get("checks") or []) + rows)


class Job(Tmp):
    """A job with every gate but the cut's off, and `promo.py` run as a step runner runs it."""

    def setUp(self):
        super().setUp()
        self.root = projects.job_project(self.tmp)
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out,
                    "title": "Acme Promo", "page": {"name": "acme"}, "cuts": ["horizontal"],
                    "review": {"gates": {"brief": False, "script": False, "voice": False, "voiceover": False, "music": False,
                                         "drafts": False, "cut": True, "publish": False}}}
        self.H = os.path.join(self.out, "videos", "acme-promo")

    def save_job(self):
        self.jp = self.write("job.json", json.dumps(self.job))
        return self.jp

    def state(self, done=(), **extra):
        steps = {s: {"status": "done", "at": "2026-11-27T00:00:00Z", "round": 0, "note": None} for s in done}
        self.write("out/state.json", json.dumps({"created": "2026-11-27T00:00:00Z", "round": 0, "steps": steps, "approved": [], **extra}))

    def run_promo(self, *args, env=None):
        env = {**os.environ, **(env or {})}
        # headless mode needs the root-owned skill folder of a headless host's image
        root = [ROOT_OWNED] if env.get("PROMOSKILL_HEADLESS") == "1" else []
        return subprocess.run([sys.executable, *root, PROMO, *args], capture_output=True, text=True, env=env)

    def spec(self, step, done=(), **extra):
        self.save_job()
        self.state(done, **extra)
        loaded = promo.load_job(self.jp)
        return promo.step_spec(step, loaded, promo.load_state(loaded, self.jp))


# ---------------------------------------------------------------- a clip is known by its bytes, not its URL

class TestClipsAreKnownByTheirBytes(Tmp):
    """A clip is known by its first bytes (preview_media.clip_ext); the brand pack's media adapter stages it by them."""

    def test_the_formats_the_first_bytes_show(self):
        for head, want in ((MP4, ".mp4"), (MOV, ".mov"), (b"\x00\x00\x00\x20ftypM4V " + b"\x00" * 8, ".m4v"),
                           (b"\x00\x00\x00\x08wide\x00\x00\x00\x00mdat", ".mov"), (b"\x1a\x45\xdf\xa3" + b"\x00" * 12, None),
                           (b"\x89PNG\r\n\x1a\n" + b"\x00" * 8, None), (b"ftyp", None), ("ftypisomftypisom", None)):
            with self.subTest(head=head):
                self.assertEqual(preview_media.clip_ext(head), want)

    def test_frames_are_taken_from_a_staged_clip_by_its_bytes(self):
        clip = self.write("out/capture/clips/primary-0a1b2c3d4e", MP4 + b"frames")
        text = self.write("out/capture/clips/notes.mp4", "not a clip at all")
        index = self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": "a", "file": clip, "frames": []},
                                                                                  {"key": "b", "file": text, "frames": []}], "skipped": []}))
        seen = []
        real = preview_media.video
        preview_media.video = lambda f, tmp, codecs=None, deadline=None: seen.append(f) or ("", None)
        self.addCleanup(setattr, preview_media, "video", real)
        with open(os.devnull, "w") as quiet:
            real_out, sys.stdout = sys.stdout, quiet
            try:
                preview_media.clip_frames(index, self.out, os.path.join(self.out, "sources", "previews"))
            finally:
                sys.stdout = real_out
        self.assertEqual(seen, [clip])


# ---------------------------------------------------------------- the brief's settings and its second scan


# ---------------------------------------------------------------- the generated bed is timed to the film

class TestMusicSectionsFollowTheFilm(Job):
    CUTS = [0, 9.4, 18.0, 27.5, 39.0, 50.2, 61.0, 72.8, 85.2, 89.6]

    def test_the_resolve_is_sent_a_few_seconds_before_the_logo_cut_not_at_41_seconds(self):
        cfg = lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, self.CUTS)
        opening, lift, resolve = cfg["sections"]
        self.assertEqual((opening["at"], resolve["at"]), (0.0, 81.2))
        self.assertAlmostEqual(lift["at"], 81.2 * 19 / 41, delta=0.06)
        self.assertEqual([s["prompt"] for s in cfg["sections"]], [s["prompt"] for s in lyria_realtime.DEFAULT_BED["sections"]])
        self.assertEqual(lyria_realtime.DEFAULT_BED["sections"][2]["at"], 41.0, "the approved bed's own record is not changed")

    def test_a_film_as_long_as_the_approved_bed_gets_the_approved_times(self):
        cfg = lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, [0, 20, 45, 49.4])
        self.assertEqual([s["at"] for s in cfg["sections"]], [0.0, 19.0, 41.0])

    def test_the_lift_follows_the_plans_key_moment(self):
        cfg = lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, self.CUTS, key_moment=44.0)
        self.assertEqual(cfg["sections"][1]["at"], 40.0)
        for junk in (None, True, "44", -3, 200):
            self.assertAlmostEqual(lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, self.CUTS, junk)["sections"][1]["at"], 37.6, delta=0.06)

    def test_sections_stay_in_order_on_a_very_short_film(self):
        at = [s["at"] for s in lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, [0, 3, 6, 9], key_moment=1)["sections"]]
        self.assertEqual(at, sorted(at))
        self.assertGreaterEqual(at[2] - at[1], lyria_realtime.MIN_SECTION_S)

    def test_cuts_that_are_not_rising_numbers_are_refused(self):
        for cuts in (None, [], [0, 10], [0, 10, 5, 20], [0, "10", 20], [0, True, 20]):
            with self.subTest(cuts=cuts), self.assertRaises(ValueError):
                lyria_realtime.for_film(lyria_realtime.DEFAULT_BED, cuts)

    def test_the_vibe_line_joins_the_base_prompt_as_plain_words_only(self):
        base = lyria_realtime.DEFAULT_BED["base"]
        self.assertEqual(lyria_realtime.with_vibe(lyria_realtime.DEFAULT_BED, "soft acoustic warmth\n")["base"], base + ", soft acoustic warmth")
        hostile = lyria_realtime.with_vibe(lyria_realtime.DEFAULT_BED, 'warm; $(rm -rf ~) `id` "quoted" <b> {x} \\n | more\nsecond line')["base"]
        added = hostile[len(base) + 2:]
        self.assertRegex(added, r"^[A-Za-z0-9 ,'-]+$")
        self.assertNotIn("second line", added)
        self.assertLessEqual(len(lyria_realtime.with_vibe(lyria_realtime.DEFAULT_BED, "a" * 500)["base"]) - len(base) - 2, lyria_realtime.VIBE_MAX)
        for empty in ("", "\n\n", "!!! ???", " , - "):
            self.assertIs(lyria_realtime.with_vibe(lyria_realtime.DEFAULT_BED, empty), lyria_realtime.DEFAULT_BED)

    def lyria_args(self, spec):
        return [a for a in spec["argv"] if a[-1:] and any(x.endswith("lyria_realtime.py") for x in a)]


    def test_a_plan_lyria_cannot_use_stops_the_run_before_any_request(self):
        film = os.path.join(self.tmp, "film")
        plan = self.write("film/plan.json", json.dumps({"cuts": [0, 10]}))
        base = [sys.executable, os.path.join(SKILL, "scripts", "audio", "lyria_realtime.py"), "--env", "env", "--usage",
                os.path.join(film, "usage.jsonl"), "--out", os.path.join(film, "take.wav"), "--seed", "1", "--total", "12"]
        env = {k: v for k, v in os.environ.items() if k != "GEMINI_API_KEY"}
        r = subprocess.run(base + ["--plan", plan], capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("at least three rising numbers", r.stderr)
        self.write("film/plan.json", json.dumps({"cuts": self.CUTS}))
        self.write("film/vibe.txt", "soft acoustic warmth")
        r = subprocess.run(base + ["--plan", plan, "--vibe", os.path.join(film, "vibe.txt")], capture_output=True, text=True, env=env)
        self.assertIn("no GEMINI_API_KEY", r.stderr, "a usable plan and vibe file are read, then the key is asked for")


# ---------------------------------------------------------------- brand words whisper runs together

FAKE_WHISPER = """#!/bin/sh
# stands in for whisper-cli: writes the transcription in $PROMOSKILL_TEST_HEARD to <-of>.json
while [ $# -gt 0 ]; do [ "$1" = "-of" ] && base="$2"; shift; done
printf '{"transcription": [{"text": "%s", "offsets": {"from": 0, "to": 4000}}]}' "$PROMOSKILL_TEST_HEARD" > "$base.json"
"""


class TestTranscriptJoinedWords(Tmp):
    SCRIPT = "A silver centrepiece. That is a Glow Fan. Join the Fan Talk with the readers.\n\nPowered by Studio 5."

    def words(self, text):
        return [transcript.norm(w) for w in text.replace("-", " ").split() if transcript.norm(w)]

    def test_a_heard_word_that_is_script_words_run_together_is_a_match_and_is_reported(self):
        diffs, joined = transcript.compare(self.words(self.SCRIPT), self.words(
            "A silver centrepiece. That is a glowfan. Join the fantalk with the readers. Powered by Studio 5."))
        self.assertEqual(diffs, [])
        self.assertEqual(joined, [{"script": ["glow", "fan"], "heard": ["glowfan"]}, {"script": ["fan", "talk"], "heard": ["fantalk"]}])

    def test_a_brand_word_run_together_with_its_digit_is_a_match(self):
        diffs, joined = transcript.compare(self.words("Powered by Studio 5."), self.words("Powered by Studio5."))
        self.assertEqual((diffs, joined), ([], [{"script": ["studio", "five"], "heard": ["studio5"]}]))
        self.assertEqual(transcript.compare(self.words("Powered by Studio 5."), self.words("Powered by Studiofive."))[0], [])
        self.assertTrue(transcript.compare(self.words("Powered by Studio 5."), self.words("Powered by Studio9."))[0])
        self.assertTrue(transcript.compare(self.words("Powered by Studio 5."), self.words("Powered by Studio50."))[0])

    def test_the_reverse_is_a_match_too(self):
        diffs, joined = transcript.compare(self.words("Everyone gets the vault"), self.words("Every one gets the vault"))
        self.assertEqual((diffs, [j["script"] for j in joined]), ([], [["everyone"]]))

    def test_a_join_with_a_word_under_three_letters_is_a_real_difference(self):
        for script, heard in (("That is a Glow Fan", "That is aglow fan"), ("Go to day one", "Go today one"),
                              ("We are into it", "We are in to it"), ("An other one", "Another one")):
            with self.subTest(heard=heard):
                diffs, joined = transcript.compare(self.words(script), self.words(heard))
                self.assertTrue(diffs)
                self.assertEqual(joined, [])
        self.assertEqual(transcript.compare(self.words("That is a Glow Fan talk"), self.words("That is a glowfan talk"))[0], [])
        self.assertEqual(transcript.compare(self.words("Join the Fan Talk"), self.words("Join the fantalk"))[0], [])

    def test_a_real_substitution_still_fails_beside_a_joined_word(self):
        diffs, joined = transcript.compare(self.words(self.SCRIPT), self.words(
            "A silver centrepiece. That is a glowfan. Join the fantalk with the leaders. Powered by Studio 5."))
        self.assertEqual(diffs, [{"op": "replace", "script": ["readers"], "heard": ["leaders"], "at": 14}])
        self.assertEqual(len(joined), 2)

    def test_dropped_added_and_near_words_are_not_joins(self):
        for heard in ("That is a glow", "That is a glow fan fan", "That is a glowfab", "That is a glow fat"):
            with self.subTest(heard=heard):
                diffs, _ = transcript.compare(self.words("That is a Glow Fan"), self.words(heard))
                self.assertTrue(diffs)

    def test_no_more_than_three_words_are_ever_joined(self):
        diffs, joined = transcript.compare(self.words("big red ink pen"), self.words("bigredinkpen"))
        self.assertTrue(diffs)
        self.assertEqual(joined, [])

    def test_the_default_model_is_small_unless_only_medium_is_installed(self):
        home = os.path.join(self.tmp, "home")
        models = os.path.join(home, ".cache", "hyperframes", "whisper", "models")
        real = os.environ.get("HOME")
        os.environ["HOME"] = home
        self.addCleanup(lambda: os.environ.update(HOME=real) if real is not None else os.environ.pop("HOME", None))
        small, medium = (os.path.join(models, f"ggml-{n}.en.bin") for n in ("small", "medium"))
        self.assertEqual(transcript.default_model(), small, "nothing installed: the message names the small model")
        self.write(os.path.relpath(medium, self.tmp), b"m")
        self.assertEqual(transcript.default_model(), medium)
        self.write(os.path.relpath(small, self.tmp), b"s")
        self.assertEqual(transcript.default_model(), small, "both installed: small stays the default")

    def run_transcript(self, heard=None, **env):
        film = os.path.join(self.tmp, "film")
        self.write("film/user_script.txt", self.SCRIPT)
        wav = os.path.join(film, "take1.wav")
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)
        fake = self.write("bin/whisper-cli", FAKE_WHISPER)
        os.chmod(fake, 0o755)
        model = self.write("model.bin", b"model")
        e = {**os.environ, "PATH": os.path.dirname(fake) + os.pathsep + os.environ["PATH"], "WHISPER_MODEL": model,
             "PROMOSKILL_TEST_HEARD": heard or "", **env}
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "qa", "transcript.py"), "--film", film, "--wav", wav, "--whole"],
                              capture_output=True, text=True, env=e)

    def test_a_missing_model_prints_the_download_command_and_the_variable(self):
        r = self.run_transcript(WHISPER_MODEL=os.path.join(self.tmp, "nope.bin"))
        self.assertEqual(r.returncode, 1)
        for part in ("ggml-small.en.bin", "curl -L", "WHISPER_MODEL", "ggml-medium.en.bin", "shasum -a 256", transcript.SMALL_EN_SHA256):
            self.assertIn(part, r.stderr)


@unittest.skipUnless(HAS_FFMPEG, "ffmpeg is needed to run the transcript check on a take")
class TestTranscriptHeardSpellings(Tmp):
    """A name whisper hears with the common spelling (Zelinski as Zelinsky): the job file may declare the heard spellings
    to accept for a script word (voice.heard_spellings), and nothing else is loosened."""
    SCRIPT = "A print by Zelinski. Anna Zelinski drew it.\n\nPowered by Studio 5."
    HEARD = "A print by Zelinsky. Anna Zelinsky drew it. Powered by Studio 5."
    WORDS = ("alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mango november oscar papa quebec romeo "
             "sierra tango uniform")  # 21 words made of letters, for the entry limit

    def run_check(self, heard, voice=None, script=None):
        film = os.path.join(self.tmp, "film")
        self.write("film/user_script.txt", script or self.SCRIPT)
        wav = os.path.join(film, "take1.wav")
        with wave.open(wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(b"\x00\x00" * 16000)
        fake = self.write("bin/whisper-cli", FAKE_WHISPER)
        os.chmod(fake, 0o755)
        model = self.write("model.bin", b"model")
        e = {**os.environ, "PATH": os.path.dirname(fake) + os.pathsep + os.environ["PATH"], "WHISPER_MODEL": model,
             "PROMOSKILL_TEST_HEARD": heard}
        argv = [sys.executable, os.path.join(SKILL, "scripts", "qa", "transcript.py"), "--film", film, "--wav", wav, "--whole"]
        if voice is not None:
            argv += ["--job", self.write("job.json", json.dumps({"schema": 1, "voice": voice}))]
        return subprocess.run(argv, capture_output=True, text=True, env=e), film

    def refuse(self, voice, script=None):
        shutil.rmtree(os.path.join(self.tmp, "film", "qa"), ignore_errors=True)  # a report an earlier run wrote is not this one's
        r, film = self.run_check(self.HEARD, voice, script)
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn("voice.heard_spellings", r.stderr)
        self.assertEqual(r.stdout, "", "nothing is printed and no report is written for a refused key")
        self.assertFalse(os.path.exists(os.path.join(film, "qa", "transcript-take1.json")))

    def test_a_declared_heard_spelling_is_a_match_and_is_reported(self):
        r, film = self.run_check(self.HEARD, {"heard_spellings": {"Zelinski": ["Zelinsky"]}})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["match"], out["differences"], out["expected_words"], out["heard_words"]), (True, [], 12, 12))
        self.assertEqual(out["accepted"], [{"script": "zelinski", "heard": "zelinsky", "at": 3},
                                           {"script": "zelinski", "heard": "zelinsky", "at": 5}])
        with open(os.path.join(film, "qa", "transcript-take1.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["accepted"], out["accepted"], "the report file shows it too")

    def test_a_spelling_that_is_never_heard_is_harmless(self):
        r, _ = self.run_check("A print by Zelinski. Anna Zelinski drew it. Powered by Studio five.",
                              {"heard_spellings": {"Zelinski": ["Zelinsky"]}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["accepted"], [])

    def test_letter_case_does_not_matter(self):
        r, _ = self.run_check("A print by zelinsky. Anna ZELINSKY drew it. Powered by Studio 5.",
                              {"heard_spellings": {"ZELINSKI": ["ZELINSKY"]}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["accepted"], [{"script": "zelinski", "heard": "zelinsky", "at": 3},
                                                            {"script": "zelinski", "heard": "zelinsky", "at": 5}])

    def test_a_name_with_an_apostrophe_is_accepted_either_way_round(self):
        cases = (("A print by O'Brien. Anna O'Brien drew it. Powered by Studio 5.",
                  "A print by Obrien. Anna Obrien drew it. Powered by Studio 5.", {"O'Brien": ["Obrien"]}),
                 ("A print by Obrien. Anna Obrien drew it. Powered by Studio 5.",
                  "A print by O'Brien. Anna O'Brien drew it. Powered by Studio 5.", {"Obrien": ["O'Brien"]}))
        for script, heard, declared in cases:
            with self.subTest(declared=declared):
                r, _ = self.run_check(heard, {"heard_spellings": declared}, script)
                self.assertEqual(r.returncode, 0, r.stderr)
                out = json.loads(r.stdout)
                self.assertEqual((out["match"], len(out["accepted"])), (True, 2))
                self.assertEqual({(a["script"], a["heard"]) for a in out["accepted"]},
                                 {(k.lower(), v[0].lower()) for k, v in declared.items()})

    def test_an_apostrophe_that_is_leading_trailing_or_doubled_is_refused(self):
        for value in ({"'Brien": ["Obrien"]}, {"O'Brien'": ["Obrien"]}, {"O''Brien": ["Obrien"]}, {"'": ["Obrien"]},
                      {"O'Brien": ["'Brien"]}, {"O'Brien": ["Obrien'"]}, {"O'Brien": ["O''Brien"]}):
            with self.subTest(value=value):
                self.refuse({"heard_spellings": value},
                            "A print by O'Brien. Anna O'Brien drew it.\n\nPowered by Studio 5.")

    def test_any_other_word_still_fails(self):
        cases = (("A print by Zelinsky. Anna Zelinsky drew it. Powered by Studio 9.",
                  [("replace", ["five"], ["nine"], 11)], 2),
                 ("A print by Zelinskee. Anna Zelinsky drew it. Powered by Studio 5.",
                  [("replace", ["zelinski"], ["zelinskee"], 3)], 1),
                 ("A print by Zelinsky. Anna Zelinskee drew it. Powered by Studio 5.",
                  [("replace", ["zelinski"], ["zelinskee"], 5)], 1),
                 ("A print by Zelinsky. Anna drew it. Powered by Studio 5.",
                  [("delete", ["zelinski"], [], 5)], 1))
        for heard, differences, accepted in cases:
            with self.subTest(heard=heard):
                r, _ = self.run_check(heard, {"heard_spellings": {"Zelinski": ["Zelinsky"]}})
                self.assertEqual(r.returncode, 1)
                out = json.loads(r.stdout)
                self.assertFalse(out["match"])
                self.assertEqual([(d["op"], d["script"], d["heard"], d["at"]) for d in out["differences"]], differences)
                self.assertEqual(len(out["accepted"]), accepted)

    def test_a_job_without_the_key_is_unchanged(self):
        for voice in (None, {"provider": "google-cloud-tts"}, {"heard_spellings": {}}):
            with self.subTest(voice=voice):
                r, _ = self.run_check(self.HEARD, voice)
                self.assertEqual(r.returncode, 1)
                out = json.loads(r.stdout)
                self.assertEqual(out["accepted"], [])
                self.assertEqual([(d["op"], d["script"], d["heard"]) for d in out["differences"]],
                                 [("replace", ["zelinski"], ["zelinsky"])] * 2)

    def test_the_key_is_read_from_the_job_file_only(self):
        # a job-shaped file, or one naming the key, in the film folder (which an agent writes) is not a job file
        self.write("film/job.json", json.dumps({"schema": 1, "voice": {"heard_spellings": {"Zelinski": ["Zelinsky"]}}}))
        self.write("film/heard_spellings.json", json.dumps({"Zelinski": ["Zelinsky"]}))
        r, _ = self.run_check(self.HEARD, {"provider": "google-cloud-tts"})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["accepted"], [])

    def test_a_key_that_is_not_a_script_word_is_refused(self):
        self.refuse({"heard_spellings": {"Zebediah": ["Zebedee"]}})
        self.refuse({"heard_spellings": {"Zelinsky": ["Zelinski"]}})  # a word only the transcript hears, not the script's

    def test_a_malformed_key_is_refused(self):
        for value in (None, [], ["Zelinski"], "Zelinski", {"Zelinski": "Zelinsky"}, {"Zelinski": ["Zelinsky", 7]}, {"Zelinski": {}},
                      {"Zelinski": None}):
            with self.subTest(value=value):
                self.refuse({"heard_spellings": value})

    def test_a_word_or_a_spelling_that_is_not_letters_only_is_refused(self):
        for value in ({"Zelinski": ["Ze-linsky"]}, {"Zelinski": ["Ze linsky"]}, {"Zelinski": ["Zelinsky."]}, {"Zelinski": [""]},
                      {"Zelinski": ["Zelinsky2"]}, {"Zelinski2": ["Zelinsky"]}, {"Ze linski": ["Zelinsky"]}, {"": ["Zelinsky"]}):
            with self.subTest(value=value):
                self.refuse({"heard_spellings": value})

    def test_a_spelling_that_equals_its_word_is_refused(self):
        for value in ({"Zelinski": ["Zelinski"]}, {"Zelinski": ["zelinski"]}, {"Zelinski": ["Zelinsky", "ZELINSKI"]}):
            with self.subTest(value=value):
                self.refuse({"heard_spellings": value})

    def test_two_keys_for_the_same_script_word_are_refused(self):
        r, _ = self.run_check(self.HEARD, {"heard_spellings": {"Zelinski": ["Zelinsky"], "ZELINSKI": ["Zelinskie"]}})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertEqual(r.stdout, "", "nothing is printed and no report is written for a refused key")
        self.assertIn("voice.heard_spellings: the words 'Zelinski' and 'ZELINSKI' are the same word of the script", r.stderr)

    def test_more_than_twenty_words_are_refused(self):
        script = self.WORDS.title()
        r, _ = self.run_check(script, {"heard_spellings": {w: [w + "s"] for w in self.WORDS.split()[:20]}}, script)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.refuse({"heard_spellings": {w: [w + "s"] for w in self.WORDS.split()}}, script)

    def test_more_than_four_spellings_for_a_word_are_refused(self):
        r, _ = self.run_check(self.HEARD, {"heard_spellings": {"Zelinski": ["Zelinsky", "Zelinskie", "Zelinskyx", "Zelinskyy"]}})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.refuse({"heard_spellings": {"Zelinski": ["Zelinsky", "Zelinskie", "Zelinskyx", "Zelinskyy", "Zelinskyz"]}})


class TestRunQaShowsTheToleranceAtTheStop(unittest.TestCase):
    def test_an_accepted_difference_warns_when_run_qa_asks(self):
        import run_qa
        calls = []
        tr = {"match": True, "differences": [], "under_celebration": [{"op": "replace", "script": ["pop"], "heard": ["pot"]}]}

        def fake_run(cmd, **kw):
            calls.append(cmd)
            out = tr if cmd[1].endswith("transcript.py") else {"checks": [], "warnings": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
        rows = []
        with mock.patch.object(run_qa.subprocess, "run", fake_run):
            warns = run_qa.audio_rows("/f", "/f/renders/video.mp4", False, False, lambda *a: rows.append(a))
        self.assertIn("--house-sounds", calls[0])
        self.assertEqual([w["id"] for w in warns], ["audio:transcript-under-celebration"])
        self.assertTrue(rows[0][2])

    def test_a_declared_heard_spelling_is_a_warning_and_is_shown_in_the_row(self):
        import run_qa
        tr = {"match": True, "differences": [], "under_celebration": [],
              "accepted": [{"script": "zelinski", "heard": "zelinsky", "at": 3}]}

        def fake_run(cmd, **kw):
            out = tr if cmd[1].endswith("transcript.py") else {"checks": [], "warnings": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
        rows = []
        with mock.patch.object(run_qa.subprocess, "run", fake_run):
            warns = run_qa.audio_rows("/f", "/f/renders/video.mp4", False, False, lambda *a: rows.append(a))
        self.assertEqual([w["id"] for w in warns], ["audio:transcript-heard-spelling"])
        self.assertIn("the transcript passed, with these words", warns[0]["note"])
        self.assertEqual([(a["script"], a["heard"], a["at"]) for a in warns[0]["value"]], [("zelinski", "zelinsky", 3)])
        self.assertEqual(rows[0][3][-1]["heard"], "zelinsky", "the passing transcript-render row carries it")

    def test_a_declared_heard_spelling_of_a_failing_transcript_says_so(self):
        import run_qa
        tr = {"match": False, "under_celebration": [],
              "differences": [{"op": "replace", "script": ["studio"], "heard": ["studyo"], "at": 7}],
              "accepted": [{"script": "zelinski", "heard": "zelinsky", "at": 3}]}

        def fake_run(cmd, **kw):
            out = tr if cmd[1].endswith("transcript.py") else {"checks": [], "warnings": []}
            return subprocess.CompletedProcess(cmd, 0, json.dumps(out), "")
        rows = []
        with mock.patch.object(run_qa.subprocess, "run", fake_run):
            warns = run_qa.audio_rows("/f", "/f/renders/video.mp4", False, False, lambda *a: rows.append(a))
        self.assertFalse(rows[0][2])
        self.assertEqual([w["id"] for w in warns], ["audio:transcript-heard-spelling"])
        self.assertIn("the transcript has other differences", warns[0]["note"])
        self.assertNotIn("passed", warns[0]["note"])

# ---------------------------------------------------------------- every QA script's imports under pyrun's -I

IMPORT_PROBE = r"""
import ast, importlib.util, os, sys
from unittest import mock
script, third_party = sys.argv[1], sys.argv[2].split(",")
for name in third_party:
    sys.modules[name] = mock.MagicMock()
with open(script, encoding="utf-8") as fh:
    tree = ast.parse(fh.read())
ns = {"__name__": "pv_import_probe", "__file__": script}
for node in tree.body:  # each top-level statement by itself: one that needs a real numpy fails alone
    try:
        exec(compile(ast.Module([node], []), script, "exec"), ns)
    except Exception:
        pass
for node in ast.walk(tree):  # the path a function adds just before its own import
    call = node.value if isinstance(node, ast.Expr) else None
    if isinstance(call, ast.Call) and ast.unparse(call.func) == "sys.path.insert":
        try:
            exec(compile(ast.Expression(call), script, "eval"), ns, {"os": os, "sys": sys})
        except Exception:
            pass
missing = set()
for node in ast.walk(tree):
    names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
    for name in names:
        top = name.split(".")[0]
        if top not in sys.modules and importlib.util.find_spec(top) is None:
            missing.add(top)
print(",".join(sorted(missing)))
"""


class TestQaScriptsImportUnderIsolatedMode(unittest.TestCase):
    """pyrun.py starts python with -I, so a script's own folder is not on sys.path: each QA script must add what it
    imports from. Third-party packages are stood in for; every other import must resolve."""
    THIRD_PARTY = "numpy,PIL,PIL.Image,PIL.ImageDraw,PIL.ImageFont,cv2,scipy,scipy.ndimage"

    def test_every_import_of_every_qa_script_resolves(self):
        qa = os.path.join(SKILL, "scripts", "qa")
        scripts = sorted(f for f in os.listdir(qa) if f.endswith(".py"))
        self.assertIn("engine_check.py", scripts)
        self.assertGreaterEqual(len(scripts), 12)
        env = {k: v for k, v in os.environ.items() if k != "PROMOSKILL_HEADLESS"}
        for name in scripts:
            with self.subTest(script=name):
                r = subprocess.run([sys.executable, "-I", "-B", "-c", IMPORT_PROBE, os.path.join(qa, name), self.THIRD_PARTY],
                                   capture_output=True, text=True, cwd=tempfile.gettempdir(), env=env)
                self.assertEqual(r.returncode, 0, r.stderr[-600:])
                self.assertEqual(r.stdout.strip(), "", f"{name} imports a module it cannot find under python -I")


# ---------------------------------------------------------------- the on-screen width search

class TestOnscreenWidthSearch(unittest.TestCase):
    def peak(self, true_w, at=2.0):
        """A match score that falls off as fast as a real one: 0.72 at the right width, 0.5 seven pixels off."""
        return lambda t, w: (0.72 if t == at else 0.3) - abs(w - true_w) * 0.031

    def test_the_score_is_the_same_for_a_width_on_the_coarse_grid_and_one_between(self):
        times = [1.75, 2.0, 2.25]
        on_grid = asset_onscreen.search(times, self.peak(300))
        between = asset_onscreen.search(times, self.peak(307))
        self.assertEqual((on_grid[1], on_grid[2], between[1], between[2]), (2.0, 300, 2.0, 307))
        self.assertAlmostEqual(on_grid[0], between[0], places=6)
        self.assertGreaterEqual(between[0], asset_onscreen.GATE)

    def test_a_one_percent_size_change_moves_the_score_by_almost_nothing(self):
        scores = [asset_onscreen.search([2.0], self.peak(w))[0] for w in (300, 303, 297, 311, 292)]
        self.assertLess(max(scores) - min(scores), 0.01)

    def test_only_the_best_frames_are_searched_finely(self):
        calls = []

        def score(t, w):
            calls.append((t, w))
            return 0.9 - abs(w - 203) * 0.01 - abs(t - 5) * 0.05
        times = [float(t) for t in range(11)]
        best = asset_onscreen.search(times, score)
        self.assertEqual((best[1], best[2]), (5.0, 203))
        coarse = len(range(asset_onscreen.W_MIN, asset_onscreen.W_MAX, asset_onscreen.COARSE))
        self.assertLessEqual(len(calls), len(times) * coarse + asset_onscreen.KEEP * 2 * asset_onscreen.COARSE)

    def test_no_frame_to_match_scores_below_the_gate(self):
        best = asset_onscreen.search([1.0, 2.0], lambda t, w: None)
        self.assertLess(best[0], asset_onscreen.GATE)


try:
    import cv2  # noqa: F401
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


class TestAPageCaptureIsMatchedByItsFirstScreen(unittest.TestCase):
    def test_a_page_longer_than_the_screen_keeps_one_screens_rows(self):
        self.assertEqual(asset_onscreen.first_screen_rows(3690, 1170), 2532, "a 1170x3690 page: its first 1170x2532 screen")
        self.assertEqual(asset_onscreen.first_screen_rows(2532, 1170), 2532, "one screen is left whole")
        self.assertEqual(asset_onscreen.first_screen_rows(2600, 1170), 2600, "a few rows over is still a screen")
        self.assertEqual(asset_onscreen.first_screen_rows(670, 1206), 670, "a wide poster is left whole")

    def test_a_cut_out_is_never_cropped(self):
        self.assertEqual(asset_onscreen.first_screen_rows(3690, 1170, opaque=False), 3690)

    @unittest.skipUnless(HAS_CV2 and HAS_FFMPEG, "SKIPPED: OpenCV or ffmpeg not found (the on-screen match of a page capture; run with "
                         "scripts/pyrun.py numpy-opencv)")
    def test_the_first_screen_of_a_long_page_is_found_on_the_phone(self):
        import cv2
        import numpy as np
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-page-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        rng = np.random.default_rng(7)
        blocks = rng.integers(0, 255, (41, 13, 3), dtype=np.uint8)
        page = cv2.resize(blocks, (234, 738), interpolation=cv2.INTER_NEAREST)  # the page's aspect, 1170x3690 at a fifth
        cv2.imwrite(os.path.join(tmp, "page.png"), page)
        frame = np.zeros((360, 640, 3), np.uint8)
        screen = cv2.resize(page[:506], (120, 260), interpolation=cv2.INTER_AREA)  # the phone shows the first screen only
        frame[50:310, 400:520] = screen
        cv2.imwrite(os.path.join(tmp, "frame.png"), frame)
        film = os.path.join(tmp, "film.mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-i", os.path.join(tmp, "frame.png"), "-t", "1", "-r", "10",
                        "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", film], check=True)
        got = asset_onscreen.best_score(os.path.join(tmp, "page.png"), film, 0.0, 0.5, 0.5)
        self.assertTrue(got["pass"], got)
        self.assertAlmostEqual(got["width_px"], 120, delta=2)
        with mock.patch.object(asset_onscreen, "first_screen_rows", lambda h, w, opaque=True: h):
            whole = asset_onscreen.best_score(os.path.join(tmp, "page.png"), film, 0.0, 0.5, 0.5)
        self.assertFalse(whole["pass"], f"the whole page is never on the phone: {whole}")


try:
    import cv2  # noqa: F401
    import numpy  # noqa: F401
    HAS_CV2 = True
except ImportError:
    HAS_CV2 = False


@unittest.skipUnless(HAS_CV2 and HAS_FFMPEG, "SKIPPED: opencv, numpy or ffmpeg not found (on-screen match on a real clip; run with "
                                             "scripts/pyrun.py numpy-opencv -m unittest tests.test_run_learnings.TestOnscreenOnAClip)")
class TestOnscreenOnAClip(Tmp):
    def icon(self):
        import numpy as np
        rng = np.random.default_rng(7)
        art = np.kron(rng.integers(40, 255, (12, 12, 3)), np.ones((40, 40, 1))).astype(np.uint8)
        yy, xx = np.ogrid[:480, :480]
        alpha = (((yy - 240) ** 2 + (xx - 240) ** 2) < 230 ** 2).astype(np.uint8) * 255
        return np.dstack([art, alpha])

    def clip(self, name, icon, width):
        import cv2
        import numpy as np
        small = cv2.resize(icon, (width, width), interpolation=cv2.INTER_AREA)
        frame = np.full((1080, 1920, 3), 12, np.uint8)
        a = small[:, :, 3:4].astype(float) / 255
        y, x = 300, 800
        frame[y:y + width, x:x + width] = (small[:, :, :3] * a + frame[y:y + width, x:x + width] * (1 - a)).astype(np.uint8)
        still = os.path.join(self.tmp, name + ".png")
        cv2.imwrite(still, frame)
        mp4 = os.path.join(self.tmp, name + ".mp4")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "image2", "-loop", "1", "-protocol_whitelist", "file", "-i", still, "-t", "1",
                        "-r", "10", "-pix_fmt", "yuv420p", mp4], check=True)
        return mp4

    def test_an_asset_staged_between_two_coarse_widths_scores_like_one_on_the_grid(self):
        import cv2
        icon = self.icon()
        art = os.path.join(self.tmp, "icon.png")
        cv2.imwrite(art, icon)
        on_grid = asset_onscreen.best_score(art, self.clip("on", icon, 300), 0.2, 0.4, 0.2)
        between = asset_onscreen.best_score(art, self.clip("between", icon, 307), 0.2, 0.4, 0.2)
        # the match is on the art inside its alpha (460 of the icon's 480 px): 287.5 and 294.2 px on screen
        self.assertEqual((abs(on_grid["width_px"] - 287.5) <= 1.5, abs(between["width_px"] - 294.2) <= 1.5), (True, True), (on_grid, between))
        self.assertTrue(on_grid["pass"] and between["pass"], (on_grid, between))
        self.assertLess(abs(on_grid["score"] - between["score"]), 0.08, (on_grid, between))


# ---------------------------------------------------------------- the vertical page is 1080x1920 in its CSS too

class TestVerticalPageSize(unittest.TestCase):
    def page(self, cut):
        look = dict(engine_look(), **({"width": 1080, "height": 1920, "scrim_px": 300, "label_x": 90, "label_y": 240, "label_px": 34}
                                      if cut == "vertical" else {}))
        with open(os.path.join(SKILL, "templates", "index.template.html"), encoding="utf-8") as fh:
            return new_film.fill(fh.read(), look, 74.5)

    def test_the_page_root_and_canvas_css_become_portrait(self):
        html = make_vertical.portrait_page(self.page("horizontal"))
        for rule in ("html, body { width: 1080px; height: 1920px;", "#root { position: relative; width: 1080px; height: 1920px;",
                     "#gl { position: absolute; left: 0; top: 0; width: 1080px; height: 1920px;",
                     'content="width=1080, height=1920"', 'data-width="1080" data-height="1920"', '<canvas id="gl" width="1080" height="1920"'):
            self.assertIn(rule, html)
        self.assertNotIn("1920px; height: 1080px", html)

    def test_only_the_size_differs_from_a_page_scaffolded_as_vertical(self):
        made = make_vertical.portrait_page(self.page("horizontal"))
        scaffolded = self.page("vertical")
        differing = [(a, b) for a, b in zip(made.splitlines(), scaffolded.splitlines()) if a != b]
        self.assertTrue(all("#scrim" in a or ".lbl {" in a for a, _ in differing), differing)

    def test_other_pixel_values_are_left_alone(self):
        html = self.page("horizontal").replace("</style>", "  .card { width: 1080px; height: 1920px; }\n    </style>")
        made = make_vertical.portrait_page(html)
        self.assertIn(".card { width: 1080px; height: 1920px; }", made, "a builder's own rule is not resized")
        self.assertIn("height: 200px", made)


def engine_look():
    """The landscape look the engine check's fixture uses (engine_check.LOOK), without importing the engine."""
    return {"cut": "horizontal", "width": 1920, "height": 1080, "ground": "#0b1022", "accent": "#8fa9c4", "ink": "#f9fafb",
            "face": None, "face_file": None, "face_stack": "Georgia, serif", "caption_px": 54, "caption_band_top": 900,
            "caption_band_height": 180, "caption_text_top": 959, "scrim_px": 200, "label_x": 110, "label_y": 92, "label_px": 28}


# ---------------------------------------------------------------- the logo check's region follows the caption band

PORTRAIT = {"width": 1080, "height": 1920, "caption_px": 66, "caption_band_top": 1320, "caption_band_height": 210, "caption_text_top": 1400}
PORTRAIT_GLYPH_TOP = 1392  # where the kit's portrait caption glyphs start, measured on an approved vertical render


class TestLogoRegionFollowsTheCaptionBand(unittest.TestCase):
    def test_the_kits_portrait_caption_glyphs_are_outside_the_region(self):
        floor = captions.logo_floor(PORTRAIT, PORTRAIT["caption_text_top"])
        self.assertLess(floor, PORTRAIT_GLYPH_TOP - 6, "the region must end above the caption glyphs")
        self.assertGreater(floor, PORTRAIT["caption_band_top"], "and still reach into the band, where a logo's glow may sit")

    def test_the_region_moves_with_the_band_and_the_caption_size(self):
        base = captions.logo_floor(PORTRAIT, 1400)
        self.assertEqual(captions.logo_floor(dict(PORTRAIT, caption_band_top=1328), 1400), base + 8)
        self.assertLess(captions.logo_floor(dict(PORTRAIT, caption_px=74), 1400), base)

    def test_the_landscape_region_is_where_it_was_within_two_rows(self):
        look = engine_look()
        floor = captions.logo_floor(look, look["caption_text_top"])
        self.assertLessEqual(floor, 959 - 6)
        self.assertGreaterEqual(floor, 959 - 8)

    def test_the_region_never_passes_the_caption_text_top(self):
        self.assertEqual(captions.logo_floor(dict(PORTRAIT, caption_band_top=1500), 1400), 1394)


try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
try:
    import PIL  # noqa: F401
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


@unittest.skipUnless(HAS_NUMPY and HAS_PIL, "SKIPPED: numpy or Pillow not found (logo centring on a frame; run with scripts/pyrun.py "
                                            "numpy-pillow -m unittest tests.test_run_learnings.TestLogoCentringOnAPortraitFrame)")
class TestLogoCentringOnAPortraitFrame(unittest.TestCase):
    def frame(self):
        import numpy as np
        from PIL import Image
        im = np.zeros((1920, 1080, 3), np.uint8)
        im[319:1301, 340:740] = 230                      # a centred end logo: 99 px under the safe line, 99 px over the text top
        im[PORTRAIT_GLYPH_TOP:1440, 300:780] = 240       # the caption line "Powered by Studio 5."
        return Image.fromarray(im)

    def test_a_centred_logo_reads_as_centred_with_the_caption_on_screen(self):
        import visual
        real = visual.grab
        visual.grab = lambda video, t: self.frame()
        self.addCleanup(setattr, visual, "grab", real)
        old = visual.logo("render.mp4", 1400, 80.0, 220)
        self.assertEqual((old["top_margin"], old["gap_to_caption"]), (99, 7), "the fixed region reads the caption as the logo's bottom")
        got = visual.logo("render.mp4", 1400, 80.0, 220, captions.logo_floor(PORTRAIT, 1400))
        self.assertEqual((got["top_margin"], got["gap_to_caption"]), (99, 100))
        self.assertLessEqual(got["imbalance"], 12)


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (logo centring over a held ticket; run with "
                                "scripts/pyrun.py numpy -m unittest tests.test_run_learnings.TestLogoCentringOverAHeldTicket)")
class TestLogoCentringOverAHeldTicket(Tmp):
    """SW-10 holds the bright ticket under the end card, so EL-3 measures the logo on end-card frames
    (visual.endcard: only the card on black), never on the rendered frame. numpy only, so CI runs it."""
    END = {"from": 80.0, "to": 82.0}

    def film(self, over=True):
        self.write("src/film.js", "const end = makeEndCard(scene, T.logo, { over: true });" if over
                   else "const end = makeEndCard(scene, T.logo);")

    def frames(self, logo_top, ticket=True):
        import numpy as np
        card = np.zeros((1920, 1080, 3), np.uint8)
        card[logo_top:logo_top + 982, 340:740] = 230
        shot = card.copy()
        if ticket:
            shot[180:1380, 200:880] = (236, 184, 72)      # the gold ticket front, held full size under the card
            shot[logo_top:logo_top + 982, 340:740] = 230
        shot[PORTRAIT_GLYPH_TOP:1440, 300:780] = 240      # the caption line "Powered by Studio 5."
        return shot, card

    def measure(self, logo_top, ticket=True, endcard=None):
        import run_qa
        import visual
        shot, card = self.frames(logo_top, ticket)
        made = endcard or (lambda film, times, out: [f"frame-{i:03d}.png" for i, _ in enumerate(times)])
        with mock.patch.object(visual, "grab", lambda video, t: shot), mock.patch.object(visual, "endcard", made), \
                mock.patch.object(visual, "load", lambda path: card):
            raw = visual.logo("render.mp4", 1400, 80.0, 220, captions.logo_floor(PORTRAIT, 1400))
            ok, rows = run_qa.end_logo(self.tmp, "render.mp4", self.tmp, self.END, PORTRAIT, 1400, 220)
        return raw, ok, rows

    def test_a_centred_logo_over_the_ticket_passes(self):
        self.film()
        raw, ok, rows = self.measure(319)
        self.assertGreater(raw["imbalance"], 12, "on the rendered frame the ticket is read as the logo")
        self.assertTrue(ok)
        self.assertEqual(len(rows), 5, "end-card frames only: the card comes up over the shot")
        self.assertTrue(all((r["top_margin"], r["gap_to_caption"]) == (99, 100) for r in rows), rows)

    def test_an_off_centre_logo_over_the_ticket_fails(self):
        self.film()
        raw, ok, rows = self.measure(279)
        self.assertFalse(ok)
        self.assertEqual((rows[0]["top_margin"], rows[0]["gap_to_caption"]), (59, 140))

    def test_a_card_that_takes_over_the_screen_is_also_read_on_the_render(self):
        self.film(over=False)
        _, ok, rows = self.measure(319, ticket=False)
        self.assertTrue(ok)
        self.assertEqual((len(rows), rows[-1]["frame"], rows[-1]["t"]), (6, "render", 82.0))
        _, ok, rows = self.measure(319, ticket=True)
        self.assertFalse(ok, "the render row is the composite: what the viewer sees under a card that should own the screen")

    def test_the_over_card_is_read_from_code_not_comments_and_quickly(self):
        import time
        import run_qa
        for src, want in (("const end = makeEndCard(scene, T.logo, { over: true });", True),
                          ("// makeEndCard(scene, T.logo, { over: true });\nconst end = makeEndCard(scene, T.logo);", False),
                          ("/* makeEndCard(scene, T.logo, { over: true }) */ const end = makeEndCard(scene, T.logo);", False),
                          ("const end = makeEndCard(scene, T.logo); /* unterminated", False),
                          ("makeEndCard(" + "x" * 500 + " over: true)", False)):
            with self.subTest(src=src[:60]):
                self.write("src/film.js", src)
                self.assertEqual(run_qa.card_over_shot(self.tmp), want)
        self.write("src/film.js", "makeEndCard(" * 40000 + "/*" + "//" * 1000)
        t0 = time.monotonic()
        self.assertFalse(run_qa.card_over_shot(self.tmp))
        self.assertLess(time.monotonic() - t0, 2.0, "a 480 KB film.js is read in linear time")
        self.write("src/film.js", "makeEndCard(scene, T.logo, { over: true });" + " " * (2 * 1024 * 1024))
        self.assertFalse(run_qa.card_over_shot(self.tmp), "over safe_io's size cap: not read, so a render row is added")

    def test_missing_or_failed_end_card_frames_fail_the_row(self):
        self.film()
        self.assertFalse(self.measure(319, endcard=lambda film, times, out: [])[1])

        def broken(film, times, out):
            raise RuntimeError("__ENDCARD snapshot failed: no chrome")
        _, ok, rows = self.measure(319, endcard=broken)
        self.assertFalse(ok)
        self.assertIn("no chrome", rows[0]["error"])


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (isolated frames; run with scripts/pyrun.py numpy "
                                "-m unittest tests.test_run_learnings.TestIsolatedFramesStayInTheFilm)")
class TestIsolatedFramesStayInTheFilm(Tmp):
    """visual.isolated deletes the PNGs in its output folder, so that folder must be inside the film and not a link,
    and a copy whose flag could not be set is refused rather than snapshotted unflagged."""

    def setUp(self):
        super().setUp()
        import visual
        self.visual = visual
        self.f = os.path.join(self.tmp, "film")
        for d in ("src", "compositions", "assets", "vendor", "qa"):
            os.makedirs(os.path.join(self.f, d))
        self.write("film/index.html", '<html><script type="module" src="src/film.js"></script></html>')
        self.calls = []

        class Done:
            returncode, stdout, stderr = 0, "{}", ""
        patch = mock.patch.object(visual.subprocess, "run", lambda cmd, **kw: self.calls.append(cmd) or Done())
        patch.start()
        self.addCleanup(patch.stop)
        env = {k: os.environ.pop(k) for k in ("PROMOSKILL_HEADLESS",) if k in os.environ}
        self.addCleanup(os.environ.update, env)

    def test_an_output_folder_outside_the_film_or_behind_a_link_is_refused(self):
        outside = os.path.join(self.tmp, "elsewhere")
        os.makedirs(outside)
        self.write("elsewhere/keep.png", "x")
        os.symlink(outside, os.path.join(self.f, "qa", "link"))
        for out in (outside, os.path.join(self.f, "qa", "link"), self.f, os.path.join(self.f, "qa", "link", "deeper")):
            with self.subTest(out=out), self.assertRaises(ValueError):
                self.visual.endcard(self.f, [1.0], out)
        self.assertTrue(os.path.exists(os.path.join(outside, "keep.png")))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.visual.endcard(self.f, [1.0], os.path.join(self.f, "qa", "endcard")), [])
        self.assertEqual(len(self.calls), 1)

    def test_a_film_without_the_script_tag_is_refused_for_either_flag(self):
        tag = '<script type="module" src="src/film.js"></script>'
        for html in ('<html><script type="module" src="./src/film.js"></script></html>', f"<html><!-- {tag} --></html>",
                     f"<html><!-- open {tag}</html>"):
            self.write("film/index.html", html)
            for make in (self.visual.endcard, self.visual.mask):
                with self.subTest(html=html, make=make.__name__), self.assertRaisesRegex(RuntimeError, "not set"):
                    make(self.f, [1.0], os.path.join(self.f, "qa", "frames"))
        self.assertEqual(self.calls, [])
        html = f"<html><!-- {tag} -->\n    {tag}</html>"
        at = self.visual.tag_outside_comments(html, tag)
        self.assertEqual(at, html.rindex(tag), "the flag goes before the real tag, not the commented one")

    def test_old_frames_are_deleted_through_the_folder_itself(self):
        out = os.path.join(self.f, "qa", "endcard")
        os.makedirs(out)
        self.write("film/qa/endcard/old.png", "x")
        self.write("film/qa/endcard/keep.json", "{}")
        self.visual.clear_frames(out, os.path.realpath(self.f))
        self.assertEqual(os.listdir(out), ["keep.json"])
        outside = os.path.join(self.tmp, "elsewhere")
        os.makedirs(outside)
        self.write("elsewhere/keep.png", "x")
        os.rename(out, out + "-gone")
        os.symlink(outside, out)  # swapped for a link after isolated() checked the path
        with self.assertRaises(OSError):
            self.visual.clear_frames(out, os.path.realpath(self.f))
        self.assertTrue(os.path.exists(os.path.join(outside, "keep.png")))


# ---------------------------------------------------------------- brand icon fringe

class TestOlderCutsAreRepeatedAsTheyWereMade(unittest.TestCase):
    def flag(self, argv, name):
        return argv[argv.index(name) + 1] if name in argv else None

    def test_a_record_from_before_the_defringe_is_repeated_with_it_off(self):
        rec = {"args": {"dark": 0.44, "band": "380:520", "band_dark": 0.24, "min_area": 6000, "close": 22, "hole": 7000, "scale": 2}}
        argv = required_assets.rederive_argv("/staged/icon.png", rec, "/out/cut.png")
        self.assertEqual(self.flag(argv, "--defringe"), "0")
        self.assertEqual((self.flag(argv, "--band"), self.flag(argv, "--scale")), ("380:520", "2"))

    def test_a_new_record_is_repeated_with_its_own_setting(self):
        for n in (0, 1, 2):
            argv = required_assets.rederive_argv("/staged/icon.png", {"args": {"scale": 2, "defringe": n}}, "/out/cut.png")
            self.assertEqual(self.flag(argv, "--defringe"), str(n))


def disc(colour, rim_colour, size=160, outline=None):
    """A solid disc with a soft rim on a transparent ground: RGBA uint8. The rim's colour is `rim_colour`."""
    import numpy as np
    yy, xx = np.ogrid[:size, :size]
    d = np.sqrt((yy - size / 2) ** 2 + (xx - size / 2) ** 2)
    alpha = np.clip((size * 0.4 - d) / 3.0, 0, 1)
    rgb = np.empty((size, size, 3), np.uint8)
    rgb[:] = rim_colour
    rgb[alpha >= 1] = colour
    if outline is not None:
        rgb[(alpha >= 1) & (d > size * 0.4 - 9)] = outline
    return np.dstack([rgb, (alpha * 255).round().astype(np.uint8)])


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (icon fringe measure)")
class TestIconFringeMeasure(unittest.TestCase):
    def test_a_white_rim_on_a_dark_mark_is_a_fringe(self):
        import icon_fringe
        r = icon_fringe.measure(disc((20, 60, 160), (255, 255, 255)))
        self.assertTrue(r["checked"] and r["fringe"], r)
        self.assertGreater(r["light_fraction"], 0.9)

    def test_a_rim_in_the_marks_own_colour_is_clean(self):
        import icon_fringe
        r = icon_fringe.measure(disc((20, 60, 160), (20, 60, 160)))
        self.assertTrue(r["checked"])
        self.assertEqual((r["fringe"], r["light_fraction"]), (False, 0.0))
        self.assertLess(r["halo"], 1.0)

    def test_white_left_under_the_transparent_pixels_is_a_fringe_once_filtered(self):
        import icon_fringe
        mark = disc((20, 60, 160), (20, 60, 160))
        mark[mark[:, :, 3] == 0, :3] = 255
        r = icon_fringe.measure(mark)
        self.assertEqual(r["light_fraction"], 0.0, "no rim pixel is light: only filtering shows it")
        self.assertTrue(r["fringe"] and r["halo"] > icon_fringe.HALO_LIMIT, r)

    def test_an_opaque_mark_on_a_flat_box_is_a_baked_box(self):
        import icon_fringe
        import numpy as np
        for ground in ((0, 0, 0), (255, 255, 255)):
            with self.subTest(ground):
                mark = disc((20, 60, 160), ground)
                mark[:, :, :3][mark[:, :, 3] < 255] = ground
                mark[:, :, 3] = 255
                self.assertTrue(icon_fringe.baked_box(mark)["box"])
        self.assertFalse(icon_fringe.baked_box(disc((20, 60, 160), (20, 60, 160)))["box"], "a transparent cut")
        photo = np.dstack([np.random.default_rng(1).integers(0, 255, (160, 160, 3), dtype=np.uint8), np.full((160, 160), 255, np.uint8)])
        self.assertFalse(icon_fringe.baked_box(photo)["box"], "an opaque picture with no flat ring")
        flat = np.zeros((160, 160, 4), np.uint8)
        flat[:, :, 3] = 255
        self.assertFalse(icon_fringe.baked_box(flat)["box"], "one flat colour has no art in it")

    def test_a_mark_with_its_own_white_outline_is_not_a_fringe(self):
        import icon_fringe
        self.assertFalse(icon_fringe.measure(disc((20, 60, 160), (255, 255, 255), outline=(255, 255, 255)))["fringe"])

    def test_an_opaque_image_is_not_checked(self):
        import icon_fringe
        import numpy as np
        solid = np.full((40, 40, 4), 255, np.uint8)
        self.assertEqual((icon_fringe.measure(solid)["checked"], icon_fringe.measure(solid[:, :, :3])["checked"]), (False, False))


try:
    import scipy  # noqa: F401
    HAS_SCIPY = True
except ImportError:
    HAS_SCIPY = False


@unittest.skipUnless(HAS_NUMPY and HAS_PIL and HAS_SCIPY, "SKIPPED: numpy, scipy or Pillow not found (brand icon cut; run with scripts/pyrun.py "
                                                          "numpy-scipy-pillow -m unittest tests.test_run_learnings.TestBrandIconCutHasNoFringe)")
class TestBrandIconCutHasNoFringe(unittest.TestCase):
    def art(self):
        """A dark blue square with a thin red bar, anti-aliased onto white, as a staged brand graphic is."""
        import numpy as np
        from PIL import Image, ImageDraw
        big = Image.new("RGB", (1600, 1600), (255, 255, 255))
        d = ImageDraw.Draw(big)
        d.rectangle((402, 402, 1198, 1198), fill=(20, 60, 160))
        d.rectangle((402, 760, 1198, 840), fill=(200, 30, 40))
        return np.asarray(big.resize((400, 400), Image.LANCZOS))

    def test_the_default_cut_has_no_pale_fringe_and_the_old_cut_did(self):
        import icon_fringe
        import prep_brand_icon
        rgb = self.art()
        old = prep_brand_icon.cut(rgb, defringe=0)
        new = prep_brand_icon.cut(rgb, defringe=1)
        self.assertTrue(icon_fringe.measure(old)["fringe"], "the cut made before the fix carries the white ground in its rim")
        self.assertFalse(icon_fringe.measure(new)["fringe"], icon_fringe.measure(new))

    def test_only_colour_under_partial_or_no_alpha_changes(self):
        import numpy as np
        import prep_brand_icon
        rgb = self.art()
        old = prep_brand_icon.cut(rgb, defringe=0)
        new = prep_brand_icon.cut(rgb, defringe=1)
        self.assertTrue(np.array_equal(old[:, :, 3], new[:, :, 3]), "the alpha is the same cut")
        inside = old[:, :, 3] == 255
        changed = (old[:, :, :3] != new[:, :, :3]).any(axis=2)
        self.assertLess((changed & inside).sum() / inside.sum(), 0.03, "the art's own pixels are kept")
        self.assertEqual(tuple(new[200, 200, :3]), (200, 30, 40), "the red bar keeps its colour")
        self.assertEqual(tuple(new[120, 200, :3]), (20, 60, 160))

    def test_the_tool_defringes_unless_told_not_to_and_records_it(self):
        import prep_brand_icon
        self.assertEqual(prep_brand_icon.cut.__defaults__[-1], 0, "cut() repeats an old cut unless asked")
        tmp = tempfile.mkdtemp(prefix="pv-icon-")
        self.addCleanup(shutil.rmtree, tmp, True)
        from PIL import Image
        src = os.path.join(tmp, "art.png")
        Image.fromarray(self.art()).save(src)
        out = os.path.join(tmp, "cut.png")
        tool = os.path.join(SKILL, "scripts", "film", "prep_brand_icon.py")
        subprocess.run([sys.executable, tool, src, out], check=True, capture_output=True)
        with open(out + ".prep.json", encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["args"]["defringe"], 1)
        again = os.path.join(tmp, "again.png")
        self.assertEqual(required_assets.rederive_argv(src, {"args": {"defringe": 1}}, again)[-2:], ["--defringe", "1"])
        subprocess.run([sys.executable, tool, src, again, "--defringe", "1"], check=True, capture_output=True)
        with open(out, "rb") as a, open(again, "rb") as b:
            self.assertEqual(a.read(), b.read(), "the same arguments reproduce the cut byte for byte")


# ---------------------------------------------------------------- a long run of one small subject alone

class TestLoneSubjectRuns(unittest.TestCase):
    CUTS = [0, 8, 14, 22, 30, 38, 46, 52]  # seven shots; the last is the end card
    TIMES = [4, 11, 18, 26, 34, 42, 49]

    def rows(self, kinds):
        phone, pair = {"objects": [(770, 1150)]}, {"objects": [(411, 860), (990, 1380)]}
        return {t: (phone if k == "p" else pair) for t, k in zip(self.TIMES, kinds)}

    def test_a_thirty_second_run_of_one_centred_phone_is_reported(self):
        runs = composition.lone_subject_runs(self.CUTS, self.TIMES, self.rows("gpppppg"), 1920)
        self.assertEqual(runs, [{"from": 8, "to": 46, "seconds": 38, "shots": [2, 3, 4, 5, 6]}])

    def test_pair_shots_between_phone_shots_break_the_run(self):
        self.assertEqual(composition.lone_subject_runs(self.CUTS, self.TIMES, self.rows("pgpgpgp"), 1920), [])

    def test_a_run_at_the_limit_is_not_reported_and_the_end_card_is_left_out(self):
        self.assertEqual(composition.lone_subject_runs(self.CUTS, self.TIMES, self.rows("pggggpp"), 1920), [])
        self.assertEqual(len(composition.lone_subject_runs(self.CUTS, self.TIMES, self.rows("ppggggg"), 1920)), 1)

    def test_one_wide_object_or_an_unmeasured_shot_is_not_a_lone_subject(self):
        wide = {t: {"objects": [(300, 1620)]} for t in self.TIMES}
        self.assertEqual(composition.lone_subject_runs(self.CUTS, self.TIMES, wide, 1920), [])
        self.assertEqual(composition.lone_subject_runs(self.CUTS, self.TIMES, {}, 1920), [])
        self.assertEqual(composition.lone_subject_runs(self.CUTS, [], self.rows("ppppppp"), 1920), [])


# ---------------------------------------------------------------- phrase onsets are re-laid from the take

def tone_take(path, parts, rate=24000):
    """A stand-in take: (seconds, voiced) parts, a 220 Hz tone where voiced (True, or its amplitude), silence between."""
    import math
    import struct
    frames = bytearray()
    for seconds, voiced in parts:
        n = int(round(seconds * rate))
        amp = 12000 if voiced is True else int(voiced)
        frames += b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * 220 * i / rate))) for i in range(n))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))


class TestLayoutOnsets(Job):
    LINES = ["A silver centrepiece. Collect it. Keep it.", "Our app, no fee, and the tour loads on your phone.", "Powered by Studio 5."]
    # the take: 'A' starts at 0.2 s, 'Collect' at 2.4, 'One' at 5.18, 'Powered' at 10.16; its last sound ends at 11.84
    TOOK = [0.2, 2.4, 5.18, 10.16]
    TAIL = 1.98
    # the same take as sound: each sentence 0.08 s per unit of narration.py's word weight, pauses between
    PARTS = [(0.2, False), (1.8, True), (0.4, False), (0.96, True), (0.3, False), (0.72, True), (0.8, False), (4.28, True),
             (0.7, False), (1.68, True), (0.2, False)]

    def plan(self, ats, cuts):
        words = (("A", 1), ("Collect", 1), ("Our", 2), ("Powered", 3))
        return {"cuts": cuts, "phrases": [{"line": line, "word": w, "at": at} for (w, line), at in zip(words, ats)]}

    def tight(self):
        return self.plan([0.8, 2.0, 3.5, 12.0], [0, 3.0, 11.0, 15.0])

    def test_an_overlapping_plan_is_moved_later_only_as_far_as_the_take_needs(self):
        out, report = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        at = [p["at"] for p in out["phrases"]]
        self.assertEqual(at[0], 0.8, "the first onset stays")
        self.assertAlmostEqual(at[1] - at[0], 2.2 + 0.05, places=2)   # 'Collect' starts 2.2 s after 'A' in the take
        self.assertAlmostEqual(at[2] - at[1], 2.78 + 0.05, places=2)
        self.assertAlmostEqual(at[3] - at[2], 8.5, places=2, msg="a pause already long enough keeps its length")
        self.assertEqual(report["moved_phrases"], [2, 3, 4])
        self.assertEqual((out["onsets_before_layout"], out["cuts_before_layout"]), ([0.8, 2.0, 3.5, 12.0], [0, 3.0, 11.0, 15.0]))

    def test_every_cut_stays_between_the_same_phrases_and_the_end_keeps_its_hold(self):
        out, _ = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        at, cuts = [p["at"] for p in out["phrases"]], out["cuts"]
        self.assertEqual(cuts[0], 0)
        self.assertEqual(cuts, sorted(cuts))
        self.assertTrue(at[1] < cuts[1] < at[2] < cuts[2] < at[3] < cuts[3], (at, cuts))
        self.assertAlmostEqual(cuts[3] - at[3], 3.0, places=2)

    def test_no_pair_is_closer_in_the_film_than_in_the_take_and_the_last_line_fits(self):
        out, _ = layout_onsets.layout(self.plan([0.5, 0.9, 1.3, 1.7], [0, 1.0, 1.5, 2.5]), self.TOOK, self.TAIL)
        at = [p["at"] for p in out["phrases"]]
        for k in range(1, 4):
            self.assertGreaterEqual(at[k] - at[k - 1], self.TOOK[k] - self.TOOK[k - 1])
        self.assertGreaterEqual(out["cuts"][-1] - at[3], self.TAIL)

    def test_a_first_onset_before_the_takes_first_sound_is_moved_to_it(self):
        out, _ = layout_onsets.layout(self.plan([0.1, 4.0, 8.0, 14.0], [0, 7.0, 13.0, 18.0]), self.TOOK, self.TAIL)
        self.assertEqual(out["phrases"][0]["at"], 0.2)

    def test_a_plan_that_already_fits_is_returned_as_it_is(self):
        plan = self.plan([0.8, 3.2, 8.0, 14.0], [0, 7.0, 13.0, 18.0])
        out, report = layout_onsets.layout(plan, self.TOOK, self.TAIL)
        self.assertIs(out, plan)
        self.assertEqual(report["changed"], False)

    def test_a_phrase_with_no_pause_before_it_moves_with_the_phrase_before(self):
        plan = self.tight()
        plan["phrases"].insert(2, {"line": 1, "word": "Wear", "at": 2.6})
        out, _ = layout_onsets.layout(plan, [0.2, 2.4, None, 5.18, 8.2], self.TAIL)
        at = [p["at"] for p in out["phrases"]]
        self.assertEqual(at, sorted(at))
        self.assertTrue(at[1] < at[2] < at[3])
        self.assertAlmostEqual(at[3] - at[1], 2.78 + 0.05, places=2, msg="the phrases either side are spaced as the take needs")

    def test_laying_out_twice_is_laying_out_once(self):
        once, _ = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        twice, report = layout_onsets.layout(once, self.TOOK, self.TAIL)
        self.assertIs(twice, once)
        self.assertEqual(report["changed"], False)

    def test_a_shorter_second_take_does_not_inherit_the_first_takes_wider_gaps(self):
        long_take = [0.2, 4.4, 9.18, 14.2]
        first, _ = layout_onsets.layout(self.tight(), long_take, self.TAIL)
        second, _ = layout_onsets.layout(first, self.TOOK, self.TAIL)
        fresh, _ = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        self.assertEqual(([p["at"] for p in second["phrases"]], second["cuts"]), ([p["at"] for p in fresh["phrases"]], fresh["cuts"]))
        self.assertLess(second["cuts"][-1], first["cuts"][-1])
        self.assertEqual((second["onsets_before_layout"], second["cuts_before_layout"]), ([0.8, 2.0, 3.5, 12.0], [0, 3.0, 11.0, 15.0]))

    def test_a_take_the_plan_fits_after_all_puts_the_script_steps_plan_back(self):
        first, _ = layout_onsets.layout(self.plan([0.8, 3.2, 8.0, 14.0], [0, 7.0, 13.0, 18.0]), [0.2, 5.4, 10.18, 16.2], self.TAIL)
        back, _ = layout_onsets.layout(first, self.TOOK, self.TAIL)
        self.assertEqual(([p["at"] for p in back["phrases"]], back["cuts"]), ([0.8, 3.2, 8.0, 14.0], [0, 7.0, 13.0, 18.0]))

    def test_an_edit_to_the_cuts_or_the_key_moment_alone_is_kept(self):
        first, _ = layout_onsets.layout(dict(self.tight(), key_moment=3.5), self.TOOK, self.TAIL)
        moved_cut = dict(first, cuts=[first["cuts"][0], round(first["cuts"][1] + 1.0, 2), *first["cuts"][2:]])
        out, report = layout_onsets.layout(moved_cut, self.TOOK, self.TAIL)
        self.assertEqual(out["cuts"][1], moved_cut["cuts"][1], "the same take must not snap an edited cut back")
        self.assertEqual(report["changed"], False)
        moved_key = dict(first, key_moment=round(first["key_moment"] + 0.5, 2))
        out, _ = layout_onsets.layout(moved_key, self.TOOK, self.TAIL)
        self.assertEqual(out["key_moment"], moved_key["key_moment"])
        again, report = layout_onsets.layout(first, self.TOOK, self.TAIL)
        self.assertIs(again, first, "an untouched layout is still laid out from the script step's plan")

    def test_a_plan_the_script_step_rewrote_is_a_new_starting_point(self):
        first, _ = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        rewritten = dict(first, phrases=[dict(p, at=a) for p, a in zip(first["phrases"], [0.8, 3.2, 8.0, 14.0])], cuts=[0, 7.0, 13.0, 18.0])
        out, report = layout_onsets.layout(rewritten, self.TOOK, self.TAIL)
        self.assertIs(out, rewritten, "it fits as written: the stale kept values are not laid over it")
        self.assertEqual(report["changed"], False)

    def test_numbers_that_are_not_finite_are_refused(self):
        for bad in (float("nan"), float("inf"), float("-inf")):
            self.assertFalse(layout_onsets.number(bad))
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                layout_onsets.layout(self.plan([0.8, 2.0, bad, 12.0], [0, 3.0, 11.0, 15.0]), self.TOOK, self.TAIL)
            with self.subTest(cut=bad), self.assertRaises(ValueError):
                layout_onsets.layout(self.plan([0.8, 2.0, 3.5, 12.0], [0, 3.0, 11.0, bad]), self.TOOK, self.TAIL)
        self.assertEqual(json.loads('{"at": NaN}')["at"] != json.loads('{"at": NaN}')["at"], True, "plan.json can carry one")

    def test_the_key_moment_moves_with_its_phrase(self):
        out, _ = layout_onsets.layout(dict(self.tight(), key_moment=3.5), self.TOOK, self.TAIL)
        self.assertEqual(out["key_moment"], out["phrases"][2]["at"])

    def test_past_the_cap_the_long_pauses_give_the_time_back_and_no_pair_goes_under_the_takes_spacing(self):
        free, _ = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL)
        cap = free["cuts"][-1] - 4.0
        out, report = layout_onsets.layout(self.tight(), self.TOOK, self.TAIL, max_s=cap)
        at = [p["at"] for p in out["phrases"]]
        self.assertAlmostEqual(out["cuts"][-1], cap, places=2)
        self.assertEqual(report["squeezed_s"], 4.0)
        self.assertLess(at[3] - at[2], 8.5)
        for k in range(1, 4):
            self.assertGreaterEqual(at[k] - at[k - 1], self.TOOK[k] - self.TOOK[k - 1])

    def test_a_take_longer_than_the_cap_is_refused_and_says_how_long_it_needs(self):
        with self.assertRaises(ValueError) as e:
            layout_onsets.layout(self.tight(), self.TOOK, self.TAIL, max_s=9.0)
        self.assertRegex(str(e.exception), r"the take needs 12\.9 s at its own spacing, past the 9 s cap")

    def test_plans_it_cannot_use_are_refused(self):
        good = self.tight()
        for plan, took in ((dict(good, cuts=[0, 5, 3]), self.TOOK), (dict(good, phrases=[]), []), (good, [None, 2.4, 5.18, 8.2]),
                           (good, self.TOOK[:3]), (self.plan([0.8, 0.7, 3.5, 12.0], [0, 3.0, 11.0, 15.0]), self.TOOK),
                           (self.plan([0.8, 2.0, 3.5, 16.0], [0, 3.0, 11.0, 15.0]), self.TOOK)):
            with self.subTest(plan=plan, took=took), self.assertRaises(ValueError):
                layout_onsets.layout(plan, took, self.TAIL)

    def film(self, plan):
        self.write("out/videos/acme-promo/user_script.txt", "\n\n".join(self.LINES))
        os.makedirs(os.path.join(self.H, "voice-work"), exist_ok=True)
        self.take = os.path.join(self.H, "voice-work", "take1.wav")
        tone_take(self.take, self.PARTS)
        return self.write("out/videos/acme-promo/plan.json", json.dumps(plan))

    def run_layout(self, *extra):
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "layout_onsets.py"), "--film", self.H, "--take", self.take,
                            *extra], capture_output=True, text=True)
        return r, (json.loads(r.stdout.strip().splitlines()[-1]) if r.returncode == 0 else None)


    def test_a_plan_behind_a_link_is_refused(self):
        pj = self.film(self.tight())
        elsewhere = self.write("elsewhere/plan.json", self.read(pj))
        os.remove(pj)
        os.symlink(elsewhere, pj)
        before = self.read(elsewhere)
        self.assertNotEqual(self.run_layout()[0].returncode, 0)
        self.assertEqual(self.read(elsewhere), before, "nothing is written through the link")


# ---------------------------------------------------------------- a failed QA still reaches the review stop


# ---------------------------------------------------------------- a word-order rule: its first word first

ORDER_RULE = {"rule": "XX-3", "check": "opening-plug-first", "type": "word-order", "kept_exempt": False,
              "params": {"first": "plug", "then": "switch"}}


class TestAWordOrderRule(Tmp):
    LINE = "Our app, no fee, and the tour loads on your phone."
    SHOTS = """## 5. Recommended shot list

| # | Beat type | On screen | VO / on-screen line | Asset(s) | Source |
|---|---|---|---|---|---|
| 1 | hook | the lamp on its desk, then lit | {opening} | lamp | [code: x] |
| 2 | feature_showcase | the phone | Our app, no fee, and the tour loads on your phone. | phone | [code: x] |
| 3 | branding | the logo | Powered by Studio 5. | logo | [code: x] |
"""

    def test_the_line_itself(self):
        for line, ok, detail in (("A desk lamp. Plug it in. Switch it on. Then tap it with a phone.", True, "plug before switch"),
                                 ("A lamp to plug in and to switch on.", True, "plug before switch"),
                                 ("A desk lamp. Switch it on. Plug it in.", False, "the opening line says switch before plug"),
                                 ("Switching it on or plugging it in, it lights.", False, "the opening line says switch before plug"),
                                 ("A lamp you can switch on and PLUG in.", False, "the opening line says switch before plug"),
                                 ("A lamp you can switch on.", True, "the opening does not name both"),
                                 ("Unplug the old one, then switch.", True, "the opening does not name both"), ("", True, "the opening does not name both")):
            with self.subTest(line=line):
                row = text_check.word_order(ORDER_RULE, line)
                self.assertEqual((row["id"], row["rule"], row["pass"], row["detail"]), ("opening-plug-first", "XX-3", ok, detail))

    def test_a_brand_with_no_word_order_rule_has_no_such_row(self):
        self.assertEqual(text_check.word_order_rows([], "A desk lamp. Switch it on. Plug it in."), [])

    def brief_check(self, opening, rs):
        path = self.write("out/BRIEF.md", self.SHOTS.format(opening=opening))
        return [c for c in text_check.brief(path, rs) if c["id"] == "opening-plug-first"]

    def test_a_brief_whose_first_shot_says_the_second_word_first_fails(self):
        self.assertEqual(self.brief_check("A desk lamp. Switch it on. Plug it in.", []), [], "no rule, no row")
        bad = self.brief_check("A desk lamp. Switch it on. Plug it in.", [ORDER_RULE])
        self.assertEqual([(c["pass"], c["rule"]) for c in bad], [(False, "XX-3")])
        self.assertTrue(self.brief_check("A desk lamp. Plug it in. Switch it on.", [ORDER_RULE])[0]["pass"])

    def test_only_the_opening_line_is_read(self):
        path = self.write("out/BRIEF.md", self.SHOTS.format(opening="A desk lamp.").replace(self.LINE, "Switch it on, then plug it in."))
        self.assertTrue(next(c for c in text_check.brief(path, [ORDER_RULE]) if c["id"] == "opening-plug-first")["pass"])


# ---------------------------------------------------------------- SW-8: the brand's fixed lines


# ---------------------------------------------------------------- SW-9: every script starts from the script template

class TestScriptsStartFromTheScriptTemplate(Tmp):

    def paras(self, script):
        return [p for p in script.split("\n\n") if p.strip()]

    def ids(self, script):
        return [w["id"] for w in text_check.template_warnings(self.paras(script))]


    def test_the_template_has_no_dashes(self):
        with open(packs.TEMPLATE, encoding="utf-8") as fh:
            self.assertEqual(text_check.DASH.findall(fh.read()), [])
        self.assertEqual(text_check.DASH.findall(packs.template()), [])


    def test_an_unreadable_template_is_one_warning(self):
        with mock.patch.object(packs, "template", mock.Mock(side_effect=OSError("missing.md"))):
            w = text_check.template_warnings(["x"])
        self.assertEqual([x["id"] for x in w], ["script-template"])

    def run_check(self, mode, script, *flags):
        self.write("film/user_script.txt", script)
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "qa", "text_check.py"), mode, os.path.join(self.tmp, "film"),
                            *flags], capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)


    def test_run_qa_lists_departures_unless_the_film_is_older_or_reuses_audio(self):
        import run_qa
        tw = [{"id": "script-template:glow-fan", "rule": "SW-9", "detail": "reworded"}]
        self.assertEqual(run_qa.text_rows([], {}, tw)[1], [{"id": "text:script-template:glow-fan", "rule": "SW-9", "value": "reworded"}])
        for job in ({"older_film": True}, {"audio": {"reuse_from": "/approved/film"}}):
            with self.subTest(job=job):
                self.assertEqual(run_qa.text_rows([], job, tw)[1], [])

    def test_a_long_adversarial_line_is_checked_in_linear_time(self):
        for line in ("walk along the river " * 3000, "every small step takes you up the " * 1500 + "mountain", "a " * 20000):
            with self.subTest(size=len(line)):
                self.assertGreater(len(line), 29000)
                t = time.monotonic()
                text_check.template_warnings([line] * 3)
                self.assertLess(time.monotonic() - t, 1.0)


# ---------------------------------------------------------------- SW-10: the product's name, then the bumper, then the close


# ---------------------------------------------------------------- SW-11: a written join is one word on screen

class TestAWrittenJoinIsOneWordOnScreen(Tmp):
    SCRIPT = ("A silver centrepiece. Collect it. Keep it.\n\nThis is the Harbor Pass. Our app, no fee, and the city tour loads on "
              "your phone.\n\nThe Harbor Pass.\n\nPowered by Studio 5.")
    LOOK = {"cut": "horizontal", "width": 1920, "height": 1080, "ground": "#111", "accent": "#e0b", "ink": "#fff", "face": "Inter",
            "face_stack": "Georgia, serif", "face_file": None, "caption_px": 54, "caption_weight": 600, "caption_transform": "none",
            "caption_tracking": "0", "caption_band_top": 900, "caption_band_height": 120}

    def groups(self, split=False):
        words = [{"text": t, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, t in enumerate(self.SCRIPT.split())]
        cut = len(words) - 1 if split else len(words)
        out = [{"frame": 1, "start": 0, "end": words[cut - 1]["end"], "text": "", "words": words[:cut]}]
        if split:
            out.append({"frame": 1, "start": words[-1]["start"], "end": words[-1]["end"], "text": "5.", "words": words[cut:]})
        return out


    def test_other_words_are_left_as_they_are(self):
        g = [{"frame": 1, "start": 0, "end": 2, "text": "", "words": [{"text": t, "start": 0, "end": 1} for t in
                                                                        ("Studio", "50.", "The", "studio", "5x", "5.")]}]
        self.assertEqual([w["text"] for w in captions.shown(g)[0]["words"]], ["Studio", "50.", "The", "studio", "5x", "5."])
        self.assertEqual(g[0]["text"], "", "the spoken groups are not changed")

    def film(self):
        self.write("film/user_script.txt", self.SCRIPT)
        joins = packs.written_joins()
        self.write("film/voice-work/script-spoken.txt", packs.spoken(packs.written(self.SCRIPT, joins), joins))
        self.write("film/look.json", json.dumps(self.LOOK))
        self.write("film/caption_groups.json", json.dumps({"total_duration_s": 12.0, "groups": self.groups()}))
        self.write("film/index.html", '<div id="overlay"><div class="lbl">a quiet footnote</div></div>')
        os.makedirs(os.path.join(self.tmp, "film", "compositions"), exist_ok=True)
        return os.path.join(self.tmp, "film")

    def film_check(self, *flags):
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "qa", "text_check.py"), "film", os.path.join(self.tmp, "film"),
                            *flags], capture_output=True, text=True)
        return r.returncode, json.loads(r.stdout)


    def test_an_unreadable_groups_line_reads_as_unreadable(self):
        for html_text, want in (("", None), ("var GROUPS = not json;\n", None), ("var GROUPS = {\"a\": 1};", None),
                                ("var GROUPS = [1, {\"words\": [2]}];", ""), ('var GROUPS = [{"words": [{"text": "Studio5."}]}];', "Studio5.")):
            with self.subTest(html_text=html_text):
                self.assertEqual(text_check.caption_display(html_text), want)


# ---------------------------------------------------------------- SW-10 fix pass: names with dots, the fixed tap line, no empty warning

class TestTheNameLineReadsWholeNames(Tmp):


    def test_the_contact_sheet_always_has_a_frame_on_the_name_line(self):
        import run_qa
        T = {"words": [{"line": 1, "start": 0.5, "end": 2.0}, {"line": 2, "start": 3.0, "end": 3.4}, {"line": 2, "start": 3.5, "end": 4.0},
                       {"line": 3, "start": 6.0, "end": 7.0}]}
        self.assertEqual(run_qa.contact_times({"contact_times": [1.0, 6.5]}, T), [1.0, 3.5, 6.5])
        self.assertEqual(run_qa.contact_times({"contact_times": [1.0, 3.52]}, T), [1.0, 3.52], "a frame already there is kept")
        self.assertEqual(run_qa.contact_times({"contact_times": [1.0]}, {"words": []}), [1.0])


# ---------------------------------------------------------------- a noise between two phrases is not a speech segment

class TestNoiseBlipsAreNotSpeech(Tmp):
    def test_a_short_quiet_sound_is_dropped_and_a_short_loud_word_stays(self):
        small = [(0.2, 2.0), (2.4, 2.49), (2.9, 3.86), (4.2, 4.31), (4.6, 6.0)]
        level = lambda p, q: {2.4: -38.0, 4.2: -19.0}.get(p, -20.0)
        self.assertEqual(narration.drop_blips(small, level), [(0.2, 2.0), (2.9, 3.86), (4.2, 4.31), (4.6, 6.0)])

    def test_a_take_of_only_short_sounds_is_left_alone(self):
        small = [(0.0, 0.1), (0.5, 0.6)]
        self.assertEqual(narration.drop_blips(small, lambda p, q: -30.0), small)

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (speech segments of a take)")
    def test_a_blip_in_a_take_does_not_become_a_segment(self):
        film = os.path.join(self.tmp, "film")
        os.makedirs(film)
        parts = [(0.2, 0), (1.8, 12000), (0.35, 0), (0.09, 1500), (0.35, 0), (0.96, 12000), (0.5, 0), (1.68, 12000), (0.2, 0)]
        take = os.path.join(film, "take48.wav")
        tone_take(take, parts, rate=48000)
        got = narration.speech_segments(take, film, sum(s for s, _ in parts))
        self.assertEqual(len(got), 3, got)
        for (p, q), want in zip(got, (0.2, 2.79, 4.25)):
            self.assertAlmostEqual(p, want, delta=0.03)

    WORDS = [{"line": 1, "text": t} for t in "A silver centrepiece. Collect it.".split()] + [{"line": 2, "text": t} for t in "Shelters for cats.".split()]
    HEARD = [{"text": "A silver centrepiece.", "from_s": 0.0, "to_s": 2.0}, {"text": "Collect it.", "from_s": 2.6, "to_s": 3.6},
             {"text": "Shelters for cats.", "from_s": 6.0, "to_s": 7.4}]

    def test_a_fit_that_agrees_with_the_transcript_passes(self):
        self.assertIsNone(narration.transcript_disagreement(self.WORDS, [(0, 0.2), (3, 2.8), (5, 6.1)], self.HEARD))
        self.assertIsNone(narration.transcript_disagreement(self.WORDS, [(0, 0.2), (3, 2.8), (5, 6.1)], None))
        self.assertIsNone(narration.transcript_disagreement(self.WORDS, [(0, 0.2)], [{"text": "no times"}]))

    def test_a_phrase_mapped_one_segment_early_fails_loudly(self):
        why = narration.transcript_disagreement(self.WORDS, [(0, 0.2), (3, 2.8), (5, 4.1)], self.HEARD)
        self.assertIn("'Shelters' (line 2) was placed at 4.10 s", why)
        self.assertIn("between 6.00 and 7.40 s", why)


# ---------------------------------------------------------------- frames and template go to grey the same way

def red_png_with_gamma():
    """An 8x8 saturated red PNG carrying a gAMA chunk, as a render's frames do."""
    import struct
    import zlib

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + b"\xff\x00\x00" * 8 for _ in range(8))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"gAMA", struct.pack(">I", 45455))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


@unittest.skipUnless(HAS_CV2, "SKIPPED: opencv or numpy not found (frame decode; run with scripts/pyrun.py numpy-opencv -m unittest "
                              "tests.test_run_learnings.TestFramesDecodeLikeTheTemplate)")
class TestFramesDecodeLikeTheTemplate(unittest.TestCase):
    def test_saturated_red_in_a_frame_with_colour_chunks_is_the_grey_the_template_has(self):
        import cv2
        import numpy as np
        png = red_png_with_gamma()
        template = int(cv2.cvtColor(np.full((4, 4, 3), (0, 0, 255), np.uint8), cv2.COLOR_BGR2GRAY)[0, 0])
        direct = int(cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_GRAYSCALE)[4, 4])
        self.assertGreater(abs(direct - template), 40, "this PNG is one a direct grey decode reads differently")
        self.assertEqual(int(asset_onscreen.grey(png)[4, 4]), template)

    def test_bytes_that_are_not_an_image_give_no_frame(self):
        self.assertIsNone(asset_onscreen.grey(b"not a png"))


# ---------------------------------------------------------------- mask frames from a relative film path

@unittest.skipUnless(HAS_NUMPY and HAS_PIL, "SKIPPED: numpy or Pillow not found (mask copy; run with scripts/pyrun.py numpy-pillow "
                                            "-m unittest tests.test_run_learnings.TestMaskFromARelativeFilmPath)")
class TestMaskFromARelativeFilmPath(Tmp):
    def test_the_copys_links_are_absolute_when_the_film_is_given_as_a_dot(self):
        import visual
        film = os.path.join(self.tmp, "film")
        for d in ("src", "compositions", "assets", "vendor"):
            os.makedirs(os.path.join(film, d))
        self.write("film/index.html", '<html><script type="module" src="src/film.js"></script></html>')
        seen = {}

        def fake_run(cmd, **kw):
            copy = cmd[cmd.index("snapshot") + 1]
            for name in ("assets", "vendor"):
                link = os.readlink(os.path.join(copy, name))
                seen[name] = (os.path.isabs(link), os.path.isdir(os.path.join(copy, name)))

            class Done:
                returncode, stdout, stderr = 0, "{}", ""
            return Done()
        real_run, cwd = visual.subprocess.run, os.getcwd()
        visual.subprocess.run = fake_run
        self.addCleanup(setattr, visual.subprocess, "run", real_run)
        self.addCleanup(os.chdir, cwd)
        os.chdir(film)
        env = {k: os.environ.pop(k) for k in ("PROMOSKILL_HEADLESS",) if k in os.environ}
        self.addCleanup(os.environ.update, env)
        visual.mask(".", [1.0], os.path.join("qa", "mask"))
        self.assertEqual(seen, {"assets": (True, True), "vendor": (True, True)})


# ---------------------------------------------------------------- the build spec on a built film, and on a revision round

class TestBuildSpecOnABuiltFilm(Job):
    def build(self, **extra):
        return self.spec("build:horizontal", **extra)["commands"]


    def archive(self, rnd):
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "film", "archive_render.py"), "--film", self.H, "--round", str(rnd),
                            *packs.brand_argv(self.job)],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_archive_copy_keeps_the_render_once_and_never_removes_anything(self):
        os.makedirs(self.H)
        self.assertIsNone(self.archive(1)["archived"])
        render = self.write("out/videos/acme-promo/renders/video.mp4", b"first cut")
        first = self.archive(1)
        self.assertRegex(first["archived"], rf"/out/archive/{packs.load_brand(self.job)['pack']['brand']['archive_prefix']}-acme-promo-before-r1-[0-9a-f]{{8}}/video\.mp4$")
        self.assertEqual(self.read(first["archived"]), b"first cut")
        self.assertEqual(self.archive(1)["why"], "already archived")
        with open(render, "wb") as fh:
            fh.write(b"second cut")
        second = self.archive(2)
        self.assertEqual((self.read(first["archived"]), self.read(second["archived"])), (b"first cut", b"second cut"))
        self.assertEqual(self.read(render), b"second cut")


# ---------------------------------------------------------------- a signature asset an operator's note removed

SIGNATURE_BRIEF = """## 7. Asset inventory

**Signature brand assets**

| Name | Media key or file | Staging reference | Must appear (shot or seconds) |
|---|---|---|---|
| Glow Fan icon | media:feature-icon | placeBrandIcon | after the tap |
| Item back | media:item-back | the turn-over | shot 4 |
"""


class TestAnAssetRemovedByAnOperatorNote(Tmp):
    NOTE = "Leave the item back out, please. Keep just the front side."
    OPEN = {"review": {"removed_assets": True}}

    def setUp(self):
        super().setUp()
        self.F = os.path.join(self.out, "videos", "acme-promo")
        os.makedirs(self.F)
        self.write("out/BRIEF.md", SIGNATURE_BRIEF)
        self.write("out/rounds/r2/notes.md", f"Round 2 notes.\n\n3. {self.NOTE}\n")
        self.icon = {"name": "Glow Fan icon", "key": "media:feature-icon", "texture": "assets/tex/icon.png", "window": [1, 2]}
        self.back = {"name": "Item back", "key": "media:item-back", "texture": "assets/tex/back.png", "window": [1, 2]}

    def checks(self, plan, job=OPEN):
        rows = required_assets.brand_asset_checks(self.F, "render.mp4", plan, {}, onscreen=lambda *a: {"pass": True}, job=job)
        return {r["id"]: r for r in rows}

    def removal(self, name="Item back", note="leave the item back out, please", rnd=2):
        return {"name": name, "round": rnd, "note": note}

    def test_without_the_removal_the_missing_asset_fails_for_good(self):
        row = self.checks({"required_assets": [self.icon]})["required-assets"]
        self.assertFalse(row["pass"])
        self.assertIn("Item back", row["value"][0])

    def test_a_removal_whose_note_names_the_asset_takes_it_off_the_required_list_and_is_recorded(self):
        got = self.checks({"required_assets": [self.icon], "removed_assets": [self.removal()]})
        self.assertTrue(got["required-assets"]["pass"], got["required-assets"])
        self.assertEqual(got["required-assets"]["value"], ["Glow Fan icon"])
        self.assertEqual(got["asset-removed:Item back"]["value"], {"round": 2, "note": "leave the item back out, please"})
        self.assertNotIn("asset-onscreen:Item back", got)
        self.assertIn("asset-file:Glow Fan icon", got, "the assets still in the film are checked as before")

    def test_a_note_about_something_else_cannot_remove_an_asset(self):
        got = self.checks({"required_assets": [self.back], "removed_assets": [self.removal("Glow Fan icon", "Keep just the front side.")]})
        self.assertFalse(got["required-assets"]["pass"], "a real sentence of the notes, but not one about the Glow Fan icon")
        self.assertNotIn("asset-removed:Glow Fan icon", got)
        self.assertTrue(any("does not name this asset" in v for v in got["required-assets"]["value"]))
        other = self.checks({"required_assets": [self.back],
                             "removed_assets": [self.removal("Glow Fan icon", "leave the item back out, please")]})
        self.assertFalse(other["required-assets"]["pass"])

    def test_a_real_sentence_of_the_notes_about_something_else_leaves_the_asset_required(self):
        """Through the check itself, with removals as open as the code under test allows: the check must fail."""
        import inspect
        kw = {"job": self.OPEN} if "job" in inspect.signature(required_assets.brand_asset_checks).parameters else {}
        plan = {"required_assets": [self.back], "removed_assets": [{"name": "Glow Fan icon", "round": 2, "note": "Keep just the front side."}]}
        rows = required_assets.brand_asset_checks(self.F, "render.mp4", plan, {}, onscreen=lambda *a: {"pass": True}, **kw)
        row = next(r for r in rows if r["id"] == "required-assets")
        self.assertFalse(row["pass"], "'Keep just the front side.' is in the notes but is not about the Glow Fan icon")
        self.assertFalse(any(r["id"] == "asset-removed:Glow Fan icon" for r in rows))

    def test_what_names_an_asset(self):
        names = ["Glow Fan icon", "Item back", "Item front", "Sponsor logo"]
        for quote, name, ok in (("drop the Glow Fan icon from shot 5", "Glow Fan icon", True),
                                ("lose the glow-fan ICON, please", "Glow Fan icon", True),
                                ("the glow is too small, remove it", "Glow Fan icon", True),
                                ("keep just the front side", "Glow Fan icon", False),
                                ("remove the icon and the fan", "Glow Fan icon", False),
                                ("leave the item back out, please", "Item back", True),
                                ("the item is too dark", "Item back", False),
                                ("push it back a little", "Item front", False),
                                ("we are in the afterglow of the brief", "Glow Fan icon", False),
                                ("take the sponsor out", "Sponsor logo", True),
                                ("no logo here", "Sponsor logo", False)):
            with self.subTest(quote=quote, name=name):
                self.assertEqual(required_assets.names_asset(quote, name, names), ok)

    def test_a_removal_the_notes_do_not_bear_out_fails(self):
        cases = {"words the note does not hold": self.removal(note="remove the item back from every shot"),
                 "a round with no notes": self.removal(rnd=5), "too few words": self.removal(note="the back"),
                 "no round": {"name": "Item back", "note": "leave the item back out, please"}, "round 0": self.removal(rnd=0)}
        for name, removal in cases.items():
            with self.subTest(case=name):
                got = self.checks({"required_assets": [self.icon], "removed_assets": [removal]})
                self.assertFalse(got["required-assets"]["pass"])
                self.assertNotIn("asset-removed:Item back", got)

    def test_only_a_job_that_opens_removals_with_its_cut_gate_on_can_use_them(self):
        plan = {"required_assets": [self.icon], "removed_assets": [self.removal()]}
        closed = {"no job at all": None, "a job that does not ask": {"review": {}}, "a headless host's job": {"mode": "gated", "review": {"gates": {"cut": True}}},
                  "mode auto": {"mode": "auto", "review": {"removed_assets": True}},
                  "the cut gate off": {"review": {"removed_assets": True, "gates": {"cut": False}}},
                  "a truthy string": {"review": {"removed_assets": "true"}}, "not a job": ["review"],
                  "gates that cannot be read": {"review": {"removed_assets": True, "gates": {"cut": "yes"}}}}
        for name, job in closed.items():
            with self.subTest(case=name):
                got = self.checks(plan, job=job)
                self.assertFalse(got["required-assets"]["pass"])
                self.assertNotIn("asset-removed:Item back", got)
                self.assertTrue(any("not open to this run" in v for v in got["required-assets"]["value"]))
        self.assertTrue(self.checks(plan, job={"mode": "gated", "review": {"removed_assets": True, "gates": {"cut": True}}})["required-assets"]["pass"])

    def test_a_notes_file_behind_a_link_is_not_read(self):
        real = os.path.join(self.out, "rounds", "r2", "notes.md")
        elsewhere = self.write("elsewhere.md", self.read(real))
        os.remove(real)
        os.symlink(elsewhere, real)
        got = self.checks({"required_assets": [self.icon], "removed_assets": [self.removal(note=self.NOTE)]})
        self.assertFalse(got["required-assets"]["pass"])


# ---------------------------------------------------------------- the plan's length against the cap

class TestPlanLengthHeadroom(Job):

    def test_the_default_cap_is_what_it_was(self):
        with open(os.path.join(SKILL, "references", "defaults.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh)["length_s"], {"min": 60, "max": 75})

    def test_the_layout_reports_the_placed_length_against_the_cap_shot_by_shot(self):
        plan = {"cuts": [0, 5.5, 9.0, 13.5], "phrases": [{"at": 0.8}, {"at": 3.0}, {"at": 6.0}, {"at": 10.0}]}
        rep = layout_onsets.length_report(plan, 77.0)
        # headroom is against the counted length: this plan's 4.5 s end card counts 4.2 s
        self.assertEqual((rep["end_s"], rep["counted_s"], rep["max_s"], rep["headroom_s"]), (13.5, 13.2, 77.0, 63.8))
        self.assertNotIn("cap_s", rep, "cap_s meant two things: the script spec has length_max_s, the layout report max_s")
        self.assertEqual(rep["shots"], [{"shot": 1, "from_s": 0, "to_s": 5.5, "seconds": 5.5, "phrases": 2},
                                        {"shot": 2, "from_s": 5.5, "to_s": 9.0, "seconds": 3.5, "phrases": 1},
                                        {"shot": 3, "from_s": 9.0, "to_s": 13.5, "seconds": 4.5, "phrases": 1}])
        self.assertIsNone(layout_onsets.length_report(plan, None)["headroom_s"])


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (audio check's pitch warning)")
class TestPitchSpreadWarning(unittest.TestCase):
    def test_a_wide_pitch_spread_warns_and_never_fails(self):
        import audio_check
        self.assertEqual(audio_check.pitch_warnings(16.7), [])
        self.assertEqual(audio_check.pitch_warnings(24.0), [])
        self.assertEqual(audio_check.pitch_warnings(None), [])
        (w,) = audio_check.pitch_warnings(58.2)
        self.assertEqual((w["id"], w["rule"], w["value"]), ("pitch-spread", "VO-1", 58.2))
        self.assertIn("provisional 40 Hz", w["note"])

# ---------------------------------------------------------------- text_check runs in plain steps: no link is followed


# ---------------------------------------------------------------- review renders are named by film, round and cut

class TestReviewFileNames(unittest.TestCase):
    def name(self, rnd=3, cut="horizontal", **job):
        return promo.review_file_name({"title": "Acme Promo", "review": {"label": "Acme sizzle"}, **job}, rnd, cut)

    def test_the_name_carries_the_film_its_round_its_cut_and_variant(self):
        self.assertEqual(self.name(), "Acme sizzle r3 - horizontal.mp4")
        self.assertEqual(self.name(review={"label": "Acme teaser", "variant": "close-ups"}), "Acme teaser r3 - horizontal - close-ups.mp4")
        self.assertEqual(self.name(0, "vertical", review={"label": "Acme teaser"}), "Acme teaser r0 - vertical.mp4")

    def test_job_text_never_adds_a_folder_a_leading_dot_or_a_line_break(self):
        hostile = ["../../etc/passwd", "/abs/path", "..", ".hidden", "a\\b", "line one\nline two", "tab\there", "nul\x00byte",
                   "..\n../x", "caf" + chr(233) + " " + chr(0x2014) + " film", "a" * 500, "$(rm -rf ~)", "-rf", "   ", "x/.env"]
        allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -.()")
        for text in hostile:
            for job in ({"label": text}, {"label": "Acme sizzle", "variant": text}, {"label": text, "variant": text}):
                n = self.name(review=job)
                with self.subTest(text=text, job=job):
                    self.assertEqual(os.path.basename(n), n)
                    self.assertLessEqual(set(n), allowed)
                    self.assertFalse(n.startswith((".", "-", " ")))
                    self.assertTrue(n.endswith(".mp4"))
                    self.assertLess(len(n), 200)
                    self.assertRegex(n, r" r3 - horizontal( - [^/]+)?\.mp4$")
        self.assertEqual(self.name(review={"label": "../../etc/passwd"}), "etc passwd r3 - horizontal.mp4")
        self.assertEqual(self.name(review={"label": "..", "variant": "/"}), "film r3 - horizontal.mp4")


class ReviewJob(Job):
    def setUp(self):
        super().setUp()
        self.job["review"]["label"] = "Acme sizzle"
        self.save_job()
        ids = promo.step_ids(self.job)
        self.state(ids[:ids.index("review:horizontal")])
        self.review = os.path.join(self.out, "review")
        self.name = "Acme sizzle r0 - horizontal.mp4"
        self.want = os.path.join(self.review, self.name)

    def render(self, data, film="acme-promo", cut="horizontal", checked=True):
        mp4 = self.write(f"out/videos/{film}/renders/video.mp4", data)
        digest = hashlib.sha256(data if checked else b"another render").hexdigest()
        self.write(f"out/videos/{film}/qa/qa.json", json.dumps(branded({"cut": cut, "render_sha256": digest, "checks": [MIXED], "failed": [],
                                                                "warnings": []})))
        return mp4

    def next(self):
        r = self.run_promo("next", self.jp)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def films(self):
        return sorted(f for f in os.listdir(self.review) if not f.startswith(".")) if os.path.isdir(self.review) else []

    def place(self):
        loaded = promo.load_job(self.jp)
        return promo.place_review_files(loaded, promo.load_state(loaded, self.jp), ["horizontal"])


# ---------------------------------------------------------------- safe_io.copy_hashed: one read hashes and copies

class TestCopyHashed(Tmp):
    def setUp(self):
        super().setUp()
        self.src = self.write("out/renders/video.mp4", b"the render")
        self.dst = os.path.join(self.out, "review", "named.mp4")
        self.sha = hashlib.sha256(b"the render").hexdigest()

    def temps(self):
        d = os.path.dirname(self.dst)
        return [f for f in os.listdir(d) if f != "named.mp4"] if os.path.isdir(d) else []

    def test_the_expected_bytes_are_copied_and_their_hash_returned(self):
        self.assertEqual(safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha), self.sha)
        self.assertEqual(self.read(self.dst), b"the render")
        self.assertEqual((os.lstat(self.dst).st_nlink, self.temps()), (1, []))
        self.assertNotEqual(os.lstat(self.dst).st_ino, os.lstat(self.src).st_ino)

    def test_other_bytes_are_never_committed_and_the_measured_hash_is_returned(self):
        self.write("out/review/named.mp4", b"what was there")
        self.assertEqual(safe_io.copy_hashed(self.src, self.out, self.dst, self.out, "00" * 32), self.sha)
        self.assertEqual((self.read(self.dst), self.temps()), (b"what was there", []))
        os.remove(self.dst)
        self.assertEqual(safe_io.copy_hashed(self.src, self.out, self.dst, self.out, None), self.sha)
        self.assertEqual((os.path.lexists(self.dst), self.temps()), (False, []))

    def test_the_source_is_opened_once_and_what_is_committed_is_what_was_hashed(self):
        opened, real = [], safe_io._open_read

        def swap_after_open(path, root, cap):
            fd = real(path, root, cap)
            opened.append(path)
            os.rename(self.src, self.src + ".was")  # the name now holds other bytes; the open descriptor does not
            with open(self.src, "wb") as fh:
                fh.write(b"swapped in!")
            return fd
        with mock.patch.object(safe_io, "_open_read", swap_after_open):
            self.assertEqual(safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha), self.sha)
        self.assertEqual((opened, self.read(self.dst)), ([self.src], b"the render"))

    def test_a_link_or_a_hardlink_at_the_source_is_refused(self):
        os.link(self.src, os.path.join(self.tmp, "second-name.mp4"))
        with self.assertRaises(safe_io.UnsafePath):
            safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha)
        link = os.path.join(self.out, "renders", "link.mp4")
        os.symlink(self.write("key.env", b"the render"), link)
        with self.assertRaises(safe_io.UnsafePath):
            safe_io.copy_hashed(link, self.out, self.dst, self.out, self.sha)
        self.assertEqual((os.path.lexists(self.dst), self.temps()), (False, []))

    def test_a_link_or_a_hardlink_at_the_target_is_replaced_not_written_through(self):
        kept = self.write("key.env", b"a key")
        for plant in (os.symlink, os.link):
            with self.subTest(plant=plant.__name__):
                os.makedirs(os.path.dirname(self.dst), exist_ok=True)
                if os.path.lexists(self.dst):
                    os.remove(self.dst)
                plant(kept, self.dst)
                safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha)
                self.assertEqual((self.read(kept), self.read(self.dst)), (b"a key", b"the render"))
                self.assertFalse(os.path.islink(self.dst))
                self.assertEqual(os.lstat(self.dst).st_nlink, 1)

    def test_a_target_folder_that_is_a_link_is_refused(self):
        away = os.path.join(self.tmp, "away")
        os.makedirs(away)
        os.symlink(away, os.path.join(self.out, "review"))
        with self.assertRaises(safe_io.UnsafePath):
            safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha)
        self.assertEqual(os.listdir(away), [])

    def test_a_source_over_the_cap_is_refused_also_when_it_grows_while_read(self):
        with self.assertRaises(safe_io.UnsafePath):
            safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha, cap=4)
        real = safe_io._open_read

        def grow_after_open(path, root, cap):
            fd = real(path, root, cap)
            with open(self.src, "ab") as fh:
                fh.write(b"x" * 64)
            return fd
        with mock.patch.object(safe_io, "_open_read", grow_after_open), self.assertRaises(safe_io.UnsafePath):
            safe_io.copy_hashed(self.src, self.out, self.dst, self.out, self.sha, cap=16)
        self.assertEqual((os.path.lexists(self.dst), self.temps()), (False, []))


class TestTheWhisperModelHashIsRememberedOnlyForTheSameFile(unittest.TestCase):
    """transcript.model_sha256: a verified hash is kept, keyed by the file's realpath, size, mtime and inode, so the model is
    hashed again only when one of them changes; a hash that does not match the pin is never kept."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-model-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.model = os.path.join(self.tmp, "models", "ggml-small.en.bin")
        os.makedirs(os.path.dirname(self.model))
        with open(self.model, "wb") as fh:
            fh.write(b"a small model")
        self.checks = os.path.join(self.tmp, "home", ".cache", "promo-video", "model-checks.json")
        os.makedirs(os.path.join(self.tmp, "home"))
        self.pin = hashlib.sha256(b"a small model").hexdigest()

    def hashed(self, pin):
        real = transcript.safe_io.sha256
        calls = []
        with mock.patch.object(transcript, "SMALL_EN_SHA256", pin), \
                mock.patch.object(transcript.safe_io, "sha256", lambda *a: calls.append(a) or real(*a)):
            got = transcript.model_sha256(self.model, self.checks)
        return got, len(calls)

    def test_a_verified_model_is_hashed_once_until_it_changes(self):
        self.assertEqual(self.hashed(self.pin), (self.pin, 1))
        self.assertEqual(self.hashed(self.pin), (self.pin, 0), "the same file is not hashed again")
        os.utime(self.model, ns=(1, 1))
        self.assertEqual(self.hashed(self.pin), (self.pin, 1), "a changed mtime hashes it again")
        with open(self.model, "ab") as fh:
            fh.write(b"!")
        got, n = self.hashed(self.pin)
        self.assertEqual((got != self.pin, n), (True, 1), "a changed file is hashed and refused")

    def test_an_overwrite_that_keeps_size_and_mtime_is_hashed_again(self):
        self.assertEqual(self.hashed(self.pin), (self.pin, 1))
        st = os.stat(self.model)
        with open(self.model, "r+b") as fh:  # same size, in place: the inode stays, the mtime is set back below
            fh.write(b"A")
        os.utime(self.model, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual((os.stat(self.model).st_size, os.stat(self.model).st_mtime_ns, os.stat(self.model).st_ino),
                         (st.st_size, st.st_mtime_ns, st.st_ino))
        got, n = self.hashed(self.pin)
        self.assertEqual((got != self.pin, n), (True, 1), "the change time moved, so the file is hashed and refused")

    def test_a_hash_that_misses_the_pin_is_never_remembered(self):
        for _ in range(2):
            self.assertEqual(self.hashed("0" * 64), (self.pin, 1))
        self.assertFalse(os.path.exists(self.checks))


if __name__ == "__main__":
    unittest.main()
