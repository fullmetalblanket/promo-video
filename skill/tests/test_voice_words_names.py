"""Voice, words, names, comparison (packs.py voice_reference, reference_films and nearest_reference_film; text_check.py
SW-13 and SW-12; scripts/audio/audition.py, VO-8): on a pack copied from packs/plain into a temp folder, with two stories.
Standard library, except TestTheAuditionArtifact (numpy)."""
import io
import json
import math
import os
import struct
import sys
import tempfile
import unittest
import wave
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
import packs  # noqa: E402
import text_check  # noqa: E402
from test_stories import LONG, SHORT, TwoStoryPack, write  # noqa: E402

try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

PACK_REF = {"film": "The approved launch film", "voice": "Algieba", "words_per_s": 2.4, "pitch_hz": 118.0,
            "max_words_per_s": 2.5}
FILMS = [{"name": "First approved film", "story": "long-form", "note": "the first"},
         {"name": "Second approved film", "story": "long-form", "modules": ["extra-views"]},
         {"name": "Short approved film", "story": "short-form"}]


class VoiceAndFilms(TwoStoryPack):
    """The two-story pack with a voice reference on the pack and the approved films on each story (a ready story names
    its own list), and the long-form story setting its own audience and budget."""

    def setUp(self):
        super().setUp()
        self.pack("voice_reference", PACK_REF)
        self.pack("reference_films", FILMS)
        self.story(dict(SHORT, reference_films=FILMS))
        self.story(dict(LONG, reference_films=FILMS, voice_reference={"audience": "print collectors", "max_words_per_s": 2.0}))


class TestTheReferenceIsTheStorysElseThePacks(VoiceAndFilms):
    def test_the_default_story_takes_every_value_from_the_pack(self):
        ref = packs.voice_reference({}, {}, self.tmp)
        self.assertEqual({k: ref[k] for k in packs.VOICE_REFERENCE_KEYS}, dict(PACK_REF, audience=None))
        self.assertEqual(ref["from"]["max_words_per_s"], "pack")
        self.assertIsNone(ref["from"]["audience"])

    def test_a_story_value_wins_key_by_key(self):
        with self.data(long_form=True):
            ref = packs.voice_reference({}, {}, self.tmp)
        self.assertEqual((ref["max_words_per_s"], ref["audience"], ref["film"], ref["pitch_hz"]),
                         (2.0, "print collectors", PACK_REF["film"], PACK_REF["pitch_hz"]))
        self.assertEqual((ref["from"]["max_words_per_s"], ref["from"]["film"]), ("story long-form", "pack"))

    def test_with_no_job_the_default_story_is_read(self):
        ref = packs.voice_reference()
        self.assertEqual(ref["max_words_per_s"], 2.5)

    def test_a_state_file_cannot_choose_the_reference(self):
        # the story comes from the feature data and the job's own story key, never from state.json: not from the job
        # file state.json names (job_path, which promo.py passes on as --job), nor from an approved-brief record
        named = os.path.join(self.tmp, "forged-job.json")
        write(named, {"story": {"id": "long-form", "reason": "the stricter budget for this film"}})
        write(os.path.join(self.tmp, "BRIEF.md"), "# brief\n")
        forged = {"job_path": named, "approved": ["brief"], "story": "long-form",
                  "brief_item": {"brief_sha256": "00" * 32, "name": "Harbor Card", "noun": "print"},
                  "voice_reference": dict(max_words_per_s=6)}
        ref = packs.voice_reference({}, forged, self.tmp)
        self.assertEqual((ref["max_words_per_s"], ref["from"]["max_words_per_s"]), (2.5, "pack"))
        own = {"story": {"id": "long-form", "reason": "the stricter budget for this film"}}
        self.assertEqual(packs.voice_reference(own, {}, self.tmp)["max_words_per_s"], 2.0, "the job's own key chooses it")

    def test_reference_films_come_from_the_story_then_the_pack(self):
        self.assertEqual(packs.reference_films({}, {}, self.tmp), {"films": FILMS, "from": "story short-form"},
                         "a ready story's list is its own: it never falls to the pack's")
        self.story(dict(LONG, reference_films=[]))
        with self.data(long_form=True):
            self.assertEqual(packs.reference_films({}, {}, self.tmp), {"films": [], "from": "story long-form"})

    def test_the_nearest_film_shares_the_most_active_modules_on_the_same_story(self):
        with self.data(long_form=True):
            film, why = packs.nearest_reference_film({}, {}, self.tmp)
        self.assertEqual(film["name"], "First approved film", "no module is active: the first listed")
        with self.data(long_form=True, extra_views=True):
            film, why = packs.nearest_reference_film({}, {}, self.tmp)
        self.assertEqual(film["name"], "Second approved film")
        self.assertIn("shares extra-views", why)
        film, _ = packs.nearest_reference_film({}, {}, self.tmp)
        self.assertEqual(film["name"], "Short approved film", "the default story's own film")

    def test_a_story_with_no_approved_film_has_no_nearest(self):
        self.story(dict(LONG, reference_films=[]))
        with self.data(long_form=True):
            film, why = packs.nearest_reference_film({}, {}, self.tmp)
        self.assertIsNone(film)
        self.assertIn("no approved reference film for the long-form story yet", why)


class TestTheLoaderChecksBoth(TwoStoryPack):
    def test_a_bad_voice_reference_is_refused(self):
        for bad in ({"words_per_s": 40}, {"pitch_hz": 5}, {"max_words_per_s": "fast"}, {"tone": "warm"},
                    {"voice": "a voice; rm"}, ["x"]):
            with self.subTest(bad=bad):
                self.pack("voice_reference", bad)
                self.refused("voice_reference")

    def test_a_bad_story_voice_reference_is_refused(self):
        self.story(dict(LONG, voice_reference=dict(max_words_per_s=0)))
        self.refused("long-form", "max_words_per_s")

    def test_bad_reference_films_are_refused(self):
        for bad in ([{"story": "long-form"}], [{"name": "A film", "modules": ["Not Kebab"]}], {"name": "A film"},
                    [{"name": "A film", "path": "/tmp/x"}], [{"name": "A film"}, {"name": "A film", "note": "again"}]):
            with self.subTest(bad=bad):
                self.pack("reference_films", bad)
                self.refused("reference_films")

    def test_a_reference_film_must_name_the_brands_own_story_and_modules(self):
        for bad, words in (([{"name": "A film", "story": "long-from"}], "names the story 'long-from'"),
                           ([{"name": "A film", "modules": ["extra-veiws"]}], "extra-veiws")):
            with self.subTest(words=words):
                self.pack("reference_films", bad)
                self.refused("A film", words)
        self.pack("reference_films", [{"name": "A film", "story": "long-form", "modules": ["extra-views"]}])
        self.story(dict(LONG, reference_films=[{"name": "Its own film", "story": "short-from"}]))
        self.refused("stories/long-form", "short-from")

    def test_null_values_wait_for_a_measure(self):
        self.pack("voice_reference", {"film": "A film", "words_per_s": None, "pitch_hz": None})
        ref = packs.voice_reference()
        self.assertIsNone(ref["words_per_s"])


def film_with(tmp, script, plan):
    f = os.path.join(tmp, "out", "videos", "case")
    os.makedirs(f, exist_ok=True)
    write(os.path.join(f, "user_script.txt"), script)
    if plan is not None:
        write(os.path.join(f, "plan.json"), plan)
    return f, [x.strip() for x in script.split("\n\n") if x.strip()]


with open(os.path.join(SKILL, "packs", "plain", "pack.json"), encoding="utf-8") as _fh:
    CLOSE = next(r["params"]["line"] for r in json.load(_fh)["rules"] if r["type"] == "closing-sequence")
SCRIPT = ("This is the Harbor Card. One tap opens it.\n\nEvery view of it opens with a tap, here and there.\n\n"
          "The Harbor Card.\n\n" + CLOSE)  # 9 + 11 + 3 words before the close


def plan_at(onsets, logo):
    """A plan.json: a phrase per paragraph at the given onsets, the close 1.75 s past the logo cut."""
    phrases = [{"line": i, "word": "x", "at": t} for i, t in enumerate(onsets, 1)]
    phrases.append({"line": len(onsets) + 1, "word": "Made", "at": logo + 1.75})
    return {"cuts": [0, logo, logo + 6.95], "phrases": phrases}


class TestTheWordsBudget(VoiceAndFilms):
    def row(self, plan, ref=None, script=SCRIPT):
        f, paras = film_with(self.tmp, script, plan)
        return text_check.words_per_second(f, paras, ref if ref is not None else packs.voice_reference({}, {}, self.tmp))

    def test_a_script_within_the_budget_passes_and_reports_its_rate(self):
        r = self.row(plan_at([1.0, 6.0, 12.0], 15.0))  # 23 words over 15.0 - 1.0 - 1.0 = 13 s: 1.77 words/s
        self.assertEqual((r["id"], r["rule"], r["pass"]), ("words-per-second", "SW-12", True))
        self.assertIn("1.77 words per spoken second (23 words over 13 s, plan.json), budget 2.5 (pack)", r["detail"])

    def test_a_script_over_the_budget_fails(self):
        r = self.row(plan_at([1.0, 3.5, 7.0], 9.0))  # 23 words over 7 s: 3.29 words/s
        self.assertFalse(r["pass"])
        self.assertIn("3.29 words per spoken second", r["detail"])
        self.assertIn("cut words or lengthen the film", r["detail"])

    def test_the_active_storys_budget_is_the_one_held(self):
        plan = plan_at([1.0, 5.0, 10.0], 12.0)  # 23 words over 10 s: 2.3 words/s
        self.assertTrue(self.row(plan)["pass"], "the default story holds the pack's 2.5")
        with self.data(long_form=True):
            r = self.row(plan)
        self.assertFalse(r["pass"], "the long-form story's 2.0")
        self.assertIn("budget 2 (story long-form)", r["detail"])

    def test_the_close_and_anything_after_the_logo_cut_is_not_counted(self):
        r = self.row(plan_at([1.0, 6.0, 12.0], 15.0), script=SCRIPT + " And a great many more words said on the card.")
        self.assertIn("23 words", r["detail"])

    def test_a_missing_or_unusable_plan_fails_while_there_is_a_budget(self):
        for plan, words in ((None, "no plan.json"), ({"cuts": [0, 5]}, "cuts"), ({"cuts": [0, 5, 9], "phrases": []}, "phrases"),
                            ({"cuts": [0, 15.0, 21.95], "phrases": [{"line": 1, "word": "x", "at": 14.5},
                                                                     {"line": 4, "word": "x", "at": 16.75}]}, "first phrase onset")):
            with self.subTest(words=words):
                r = self.row(plan)
                self.assertFalse(r["pass"])
                self.assertIn(words, r["detail"])

    # each way an agent-written plan.json once passed a script over its budget (the security audit's finding 1): the
    # words are the script's whatever the plan lists, and a plan narration.py would not place is not measured
    WORDY = ("This is the Harbor Card. One tap opens it.\n\n" + " ".join(["Every view of it opens with a tap."] * 12)
             + "\n\nThe Harbor Card.\n\n" + CLOSE)  # 9 + 96 + 3 words before the close

    def test_a_plan_that_lists_only_some_paragraphs_still_counts_every_word(self):
        plan = {"cuts": [0, 15.0, 21.95], "phrases": [{"line": 1, "word": "x", "at": 1.0}, {"line": 4, "word": "x", "at": 16.75}]}
        r = self.row(plan, script=self.WORDY)
        self.assertFalse(r["pass"], r["detail"])
        self.assertIn("108 words over 13 s", r["detail"], "the paragraphs with no phrase ride on the one before")

    def test_wordy_lines_placed_at_the_logo_cut_are_not_measured(self):
        plan = plan_at([1.0, 15.0, 15.5], 15.0)
        plan["phrases"][-1]["at"] = 16.75
        r = self.row(plan, script=self.WORDY)
        self.assertFalse(r["pass"])
        self.assertIn("not measured: plan.json starts line 2 no earlier than the logo cut", r["detail"])

    def test_a_line_past_the_script_is_not_measured(self):
        plan = plan_at([1.0, 6.0, 12.0], 15.0)
        plan["phrases"].append({"line": 999, "word": "x", "at": 30.0})
        r = self.row(plan, script=self.WORDY)
        self.assertFalse(r["pass"])
        self.assertIn("names line 999", r["detail"])

    def test_a_phrase_before_zero_is_not_measured(self):
        plan = plan_at([1.0, 6.0, 12.0], 15.0)
        plan["phrases"].insert(0, {"line": 1, "word": "x", "at": -100000})
        r = self.row(plan, script=self.WORDY)
        self.assertFalse(r["pass"])
        self.assertIn("not measured", r["detail"])

    def test_a_huge_logo_cut_is_not_measured(self):
        r = self.row(plan_at([1.0, 6.0, 12.0], 1e300), script=self.WORDY)
        self.assertFalse(r["pass"])
        self.assertIn("cuts must rise", r["detail"])

    def test_phrases_out_of_order_or_a_close_before_the_cut_are_not_measured(self):
        cases = (({"cuts": [0, 15.0, 21.95], "phrases": [{"line": 2, "word": "x", "at": 1.0},
                                                          {"line": 1, "word": "x", "at": 2.0}]}, "first phrase"),
                 (plan_at([1.0, 6.0, 5.0], 15.0), "go back"),
                 ({"cuts": [0, 15.0, 21.95], "phrases": [{"line": 1, "word": "x", "at": 1.0}]}, "no phrase for the close"),
                 ({"cuts": [0, 15.0, 9.0], "phrases": plan_at([1.0], 15.0)["phrases"]}, "cuts must rise"))
        for plan, words in cases:
            with self.subTest(words=words):
                r = self.row(plan, script=self.WORDY)
                self.assertFalse(r["pass"])
                self.assertIn(words, r["detail"])

    def test_a_brand_with_no_budget_passes_with_the_rate(self):
        r = self.row(plan_at([1.0, 3.5, 7.0], 9.0), ref={"max_words_per_s": None, "from": {}})
        self.assertTrue(r["pass"])
        self.assertIn("3.29 words per spoken second", r["detail"])
        self.assertIn("sets no budget", r["detail"])
        r = self.row(None, ref={"max_words_per_s": None, "from": {}})
        self.assertTrue(r["pass"])

    def test_a_kept_script_is_exempt(self):
        r = self.row(plan_at([1.0, 3.5, 7.0], 9.0))
        (kept,) = text_check.kept_script([r], [])
        self.assertTrue(kept["pass"])
        self.assertIn("not checked", kept["detail"])


BRIEF = """# Promo brief

## 10. House taste
- **Binding rules by area:** Script: SW-10 - the name line
{line}
- **Item:** card
"""


class TestTheNamesPolicy(unittest.TestCase):
    def test_a_stated_policy_passes(self):
        policy = "- **Names policy (SW-13):** the client and its venue by their own names; no person is named"
        r = text_check.names_policy(BRIEF.format(line=policy))
        self.assertEqual((r["id"], r["rule"], r["pass"]), ("names-policy", "SW-13", True))

    def test_a_missing_placeholder_or_empty_policy_fails(self):
        for line, words in (("", "no Names policy"), ("- **Names policy (SW-13):** <which names>", "still holds"),
                            ("- **Names policy (SW-13):** <which names> and then a sentence of real words", "still holds"),
                            ("- **Names policy (SW-13):** none", "says nothing"), ("- **Names policy:** tbd", "says nothing")):
            with self.subTest(line=line):
                r = text_check.names_policy(BRIEF.format(line=line))
                self.assertFalse(r["pass"])
                self.assertIn(words, r["detail"])

    def test_a_policy_outside_the_house_taste_section_does_not_count(self):
        txt = "## 6. Brand inputs\n- **Names policy (SW-13):** the client by its own name only\n" + BRIEF.format(line="")
        self.assertFalse(text_check.names_policy(txt)["pass"])

    def test_the_templates_own_line_copied_unedited_fails(self):
        with open(os.path.join(SKILL, "references", "brief-template.md"), encoding="utf-8") as fh:
            line = next(ln for ln in fh.read().splitlines() if ln.startswith("- **Names policy"))
        r = text_check.names_policy(BRIEF.format(line=line))
        self.assertFalse(r["pass"], r["detail"])
        self.assertIn("still holds the template's <", r["detail"])

    def test_the_brief_template_carries_the_line(self):
        with open(os.path.join(SKILL, "references", "brief-template.md"), encoding="utf-8") as fh:
            tpl = fh.read()
        self.assertIn("**Names policy (SW-13):**", tpl)
        self.assertIn("**Voice brief (VO-8):**", tpl)
        self.assertIn("Never angry, never lilting", tpl)


def sine_wav(path, hz, seconds, lead_s=0.5, tail_s=0.5, sr=24000):
    """A 16-bit mono wav: silence, a sine at hz for seconds, silence."""
    n_lead, n_tone, n_tail = int(lead_s * sr), int(seconds * sr), int(tail_s * sr)
    frames = [0] * n_lead + [int(12000 * math.sin(2 * math.pi * hz * i / sr)) for i in range(n_tone)] + [0] * n_tail
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(struct.pack(f"<{len(frames)}h", *frames))
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (the audition measures each sample with numpy)")
class TestTheAuditionArtifact(VoiceAndFilms):
    def test_each_sample_gets_an_artifact_measured_against_the_reference(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "audio"))
        import audition
        film = os.path.join(self.tmp, "out", "videos", "case")
        d = os.path.join(film, "voice-samples")
        os.makedirs(d)
        write(os.path.join(d, "line1.txt"), "One two three four five six seven eight nine ten.\n")
        sine_wav(os.path.join(d, "Algieba.wav"), 125.0, 4.0)
        sine_wav(os.path.join(d, "Charon.wav"), 200.0, 5.0)
        with self.data(long_form=True):
            ref = packs.voice_reference({}, {}, self.tmp)
        rows = audition.audition(film, ["Algieba", "Charon"], ref)
        self.assertEqual([r["voice"] for r in rows], ["Algieba", "Charon"])
        for voice, hz, secs in (("Algieba", 125.0, 4.0), ("Charon", 200.0, 5.0)):
            with self.subTest(voice=voice):
                with open(os.path.join(d, f"{voice}.audition.json"), encoding="utf-8") as fh:
                    a = json.load(fh)
                self.assertEqual(a["words"], 10)
                self.assertAlmostEqual(a["speech_s"], secs, delta=0.05)
                self.assertAlmostEqual(a["words_per_s"], 10 / secs, delta=0.05)
                self.assertAlmostEqual(a["pitch_hz"], hz, delta=hz * 0.03)
                self.assertEqual(a["reference"]["film"], PACK_REF["film"])
                self.assertAlmostEqual(a["against_reference"]["pitch_hz"], a["pitch_hz"] - PACK_REF["pitch_hz"], delta=0.11)
                self.assertEqual(a["voice_brief"], {"audience": "print collectors", "anti_goals": ["angry", "lilting"]})
                self.assertEqual(len(a["sha256"]), 64)
                self.assertEqual(a["file"], os.path.join("voice-samples", f"{voice}.wav"), "relative to the film folder")

    def sample_film(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "audio"))
        import audition
        film = os.path.join(self.tmp, "out", "videos", "case")
        d = os.path.join(film, "voice-samples")
        os.makedirs(d, exist_ok=True)
        write(os.path.join(d, "line1.txt"), "One two three four five six seven eight nine ten.\n")
        return audition, film, d

    def test_the_hash_and_the_measures_come_from_one_read(self):
        audition, film, d = self.sample_film()
        sine_wav(os.path.join(d, "Algieba.wav"), 125.0, 2.0)
        import safe_io
        real, reads = safe_io.read_bytes, []

        def counted(path, *a, **k):
            reads.append(os.path.basename(path))
            return real(path, *a, **k)
        with mock.patch.object(safe_io, "read_bytes", counted):
            audition.audition(film, ["Algieba"], packs.voice_reference({}, {}, self.tmp))
        self.assertEqual(reads.count("Algieba.wav"), 1)

    def test_a_sample_that_is_not_16_bit_pcm_fails_with_a_clear_reason(self):
        audition, film, d = self.sample_film()
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(1)
            w.setframerate(24000)
            w.writeframes(bytes([128] * 2400))
        for name, data, words in (("Eightbit", buf.getvalue(), "8-bit samples"), ("Notwav", b"not a wave file at all", "not a readable wav"),
                                  ("Empty", b"", "not a readable wav")):
            with self.subTest(name=name):
                with open(os.path.join(d, f"{name}.wav"), "wb") as fh:
                    fh.write(data)
                with self.assertRaises(audition.BadSample) as cm:
                    audition.audition(film, [name], packs.voice_reference({}, {}, self.tmp))
                self.assertIn(words, str(cm.exception))
                self.assertIn(f"voice-samples/{name}.wav", str(cm.exception))

    def test_an_unmeasured_reference_gives_no_difference(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "audio"))
        import audition
        self.assertEqual(audition.against({"words_per_s": 2.0, "pitch_hz": 120.0}, {"words_per_s": None, "pitch_hz": None}),
                         {"words_per_s": None, "pitch_hz": None})


if __name__ == "__main__":
    unittest.main()
