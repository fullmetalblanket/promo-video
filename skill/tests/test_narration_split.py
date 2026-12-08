"""Where a take is split (VO-1): the silence level follows the take's own noise floor, the words follow the transcript's
word times, the split guard holds a phrase's first word to 0.3 s, and pauses within a line belong to the take.
Standard library; the take tests need ffmpeg."""
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("", "audio", "qa"):
    sys.path.insert(0, os.path.join(SKILL, "scripts", d))
import layout_onsets  # noqa: E402
import narration  # noqa: E402
import transcript  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "tests"))
from test_run_learnings import tone_take  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None
# a take whose pauses carry noise at about -33 dB: a short stop inside a name (digital silence), then the real pause
NOISY = [(1.5, 12000), (0.12, 0), (0.5, 12000), (0.5, 700), (1.2, 12000), (0.4, 700), (1.0, 12000), (0.3, 700)]
CLEAN = [(0.2, 0), (1.5, 12000), (0.5, 0), (1.2, 12000), (0.4, 0), (1.0, 12000), (0.3, 0)]


@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (a take's speech segments)")
class TestTheSilenceLevelFollowsTheTake(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-split-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def take(self, parts):
        f = os.path.join(self.tmp, "take48.wav")
        tone_take(f, parts, rate=48000)
        return f, sum(s for s, _ in parts)

    def test_a_clean_take_is_read_at_the_base_level(self):
        f, _ = self.take(CLEAN)
        self.assertEqual(narration.silence_threshold_db(narration.read_pcm(f, self.tmp)), narration.SILENCE_BASE_DB)

    def test_a_noisy_takes_level_sits_over_its_floor_and_under_its_speech(self):
        f, _ = self.take(NOISY)
        thr = narration.silence_threshold_db(narration.read_pcm(f, self.tmp))
        self.assertGreater(thr, -33.4 + 5, "over the noise in the pauses (700 of 32768 is -33.4 dB)")
        self.assertLessEqual(thr, -8.7 - narration.SPEECH_OVER_SILENCE_DB + 0.2, "and well under the speech")

    def test_a_pause_that_carries_the_takes_noise_is_still_a_pause(self):
        f, dur = self.take(NOISY)
        fixed = narration.speech_segments(f, self.tmp, dur, narration.SILENCE_BASE_DB)
        self.assertEqual(len(fixed), 2, f"at a fixed -36 dB only the stop inside the name is silent: {fixed}")
        got = narration.speech_segments(f, self.tmp, dur)
        self.assertEqual(len(got), 4, got)
        for (p, _), want in zip(got, (0.0, 1.62, 2.62, 4.22)):
            self.assertAlmostEqual(p, want, delta=0.03)


WORDS = [{"line": 1, "text": t} for t in "This is Harbor Lights Pass. One tap,".split()]
HEARD = [{"text": "This", "from_s": 0.01, "to_s": 0.37}, {"text": "is", "from_s": 0.37, "to_s": 0.55},
         {"text": "Harbor", "from_s": 0.55, "to_s": 1.5}, {"text": "Lights", "from_s": 1.7, "to_s": 2.03},
         {"text": "Pass.", "from_s": 2.31, "to_s": 2.61}, {"text": "One", "from_s": 2.67, "to_s": 3.04},
         {"text": "tap,", "from_s": 3.04, "to_s": 3.42}]
# the take's segments: a stop inside the name at 1.59 s, a breath at 2.38 s, the real pause before 2.68 s
SMALL = [(0.0, 1.59), (1.73, 2.28), (2.38, 2.46), (2.68, 3.21)]


class TestTheWordsFollowTheTranscript(unittest.TestCase):
    def test_each_word_goes_to_the_segment_that_hears_it(self):
        small, cuts = narration.fit_to_transcript(WORDS, SMALL, HEARD)
        self.assertEqual(small, SMALL)
        self.assertEqual(cuts, [0, 3, 5, 5, 7], "'Lights' and 'Pass.' after the stop, the breath empty, 'One tap,' after the pause")
        self.assertEqual(narration.segment_of(cuts, 5), 3, "'One' starts the segment after the breath, not the breath")
        self.assertIsNone(narration.segment_of(cuts, 4), "no pause before 'Pass.'")
        self.assertEqual(narration.split_points(cuts, small), [(0, 0.0), (3, 1.73), (5, 2.68)])

    def test_a_last_word_heard_into_the_pause_stays_with_its_sentence(self):
        # 'Pass.' is heard at 2.31-2.61, after its segment's end (2.16) and nearer the next sentence's start (2.68)
        small, cuts = narration.fit_to_transcript(WORDS, [(0.0, 1.59), (1.73, 2.16), (2.68, 3.21)], HEARD)
        self.assertEqual(cuts, [0, 3, 5, 7])
        # and it never lands on the breath it is heard over
        self.assertEqual(narration.fit_to_transcript(WORDS, [(0.0, 1.59), (1.73, 2.16), (2.38, 2.46), (2.68, 3.21)], HEARD)[1], [0, 3, 5, 5, 7])

    def test_noise_before_the_first_word_is_dropped(self):
        small, cuts = narration.fit_to_transcript(WORDS, [(0.0, 0.1)] + [(p + 0.5, q + 0.5) for p, q in SMALL],
                                                  [dict(h, from_s=h["from_s"] + 0.5, to_s=h["to_s"] + 0.5) for h in HEARD])
        self.assertEqual((small[0][0], cuts[0], len(small)), (0.5, 0, 4))

    def test_a_transcript_that_hears_too_few_of_the_words_is_not_used(self):
        self.assertIsNone(narration.fit_to_transcript(WORDS, SMALL, HEARD[:3]))
        self.assertIsNone(narration.fit_to_transcript(WORDS, SMALL, None))
        words, _, _, cuts, small = narration.fit(["A silver centrepiece. Collect it."], [(0.2, 2.0), (2.6, 3.6)], {}, None)
        self.assertEqual(cuts, [0, 3, 5], "with no word times the words are fitted by length, as before")

    def test_a_take_with_no_pause_between_two_lines_says_which_lines(self):
        with self.assertRaises(SystemExit) as e:
            narration.fit(["This is Harbor Lights Pass.", "One tap,"], [(0.0, 3.21)], {}, HEARD)
        self.assertIn("the take has no pause between line 1 and line 2 (its speech runs on from 0.00 to 3.21 s): voice the "
                      "script again", str(e.exception))

    def test_a_lines_first_word_heard_early_in_the_pause_goes_to_the_speech_after_it(self):
        # the take pauses from 1.6 to 3.1 s; the transcript starts "One" at 2.4 s, inside the pause, so under a third
        # of its span is speech. It was sent back to line 1's segment and the take refused: "no pause between line 1
        # and line 2"
        lines, small = ["This is it.", "One tap."], [(0.0, 1.6), (3.1, 4.0)]
        heard = [{"text": "This", "from_s": 0.0, "to_s": 0.4}, {"text": "is", "from_s": 0.4, "to_s": 0.7}, {"text": "it.", "from_s": 0.7, "to_s": 1.5},
                 {"text": "One", "from_s": 2.4, "to_s": 3.4}, {"text": "tap.", "from_s": 3.4, "to_s": 4.0}]
        words, _, _, cuts, got = narration.fit(lines, small, {}, heard)
        self.assertEqual((cuts, got), ([0, 3, 5], small))
        self.assertEqual(narration.segment_of(cuts, 3), 1, "'One' starts the second segment")
        # heard wholly inside the pause, it still goes forward
        heard[3] = {"text": "One", "from_s": 2.2, "to_s": 3.0}
        self.assertEqual(narration.fit(lines, small, {}, heard)[3], [0, 3, 5])
        # and a sentence's first word inside one line does too
        one = narration.fit(["This is it. One tap."], small, {}, heard)
        self.assertEqual(one[3], [0, 3, 5])

    def test_a_transcript_fit_that_joins_two_lines_falls_back_to_the_length_fit(self):
        # the transcript hears every word of line 2 inside line 1's segment: the words are fitted by length instead
        heard = [{"text": w, "from_s": 0.1 * i, "to_s": 0.1 * i + 0.1} for i, w in enumerate("A silver centrepiece. Collect it.".split())]
        words, _, _, cuts, small = narration.fit(["A silver centrepiece.", "Collect it."], [(0.2, 2.0), (2.6, 3.6)], {}, heard)
        self.assertEqual(cuts, [0, 3, 5])

    def test_a_hyphenated_word_is_timed_by_its_first_part(self):
        words = [{"line": 1, "text": "tamper-evident"}, {"line": 1, "text": "seal."}]
        heard = [{"text": "tamper", "from_s": 0.1, "to_s": 0.5}, {"text": "evident", "from_s": 0.5, "to_s": 1.0},
                 {"text": "seal.", "from_s": 1.4, "to_s": 1.8}]
        self.assertEqual(narration.heard_word_times(words, heard), {0: (0.1, 0.5), 1: (1.4, 1.8)})

    def test_whisper_tokens_become_words_with_their_own_times(self):
        ms = lambda a, b: {"from": a, "to": b}  # noqa: E731
        tokens = [{"text": "[_BEG_]", "offsets": ms(0, 0)}, {"text": " Butter", "offsets": ms(1000, 1500)},
                  {"text": "f", "offsets": ms(1500, 1600)}, {"text": "ly", "offsets": ms(1650, 1750)},
                  {"text": " Go", "offsets": ms(2000, 2300)}, {"text": ".", "offsets": ms(2350, 2350)},
                  {"text": "[_TT_100]", "offsets": ms(2350, 2350)}, {"text": " Now", "offsets": ms(2400, 2700)},
                  {"text": ",", "offsets": ms(3000, 3200)}]
        self.assertEqual(transcript.token_words(tokens), [
            {"text": "Butterfly", "from_s": 1.0, "to_s": 1.75}, {"text": "Go.", "from_s": 2.0, "to_s": 2.3},
            {"text": "Now,", "from_s": 2.4, "to_s": 2.7}])


class TestTheSplitGuard(unittest.TestCase):
    SEGMENTS = [{"text": "This is Harbor Lights Pass.", "from_s": 0.0, "to_s": 2.66}, {"text": "One tap,", "from_s": 2.66, "to_s": 3.3}]

    def test_a_phrase_placed_a_second_early_fails_by_segment_and_by_word(self):
        # the old 1.0 s tolerance let a 0.95 s miss through
        self.assertEqual(narration.TRANSCRIPT_TOL_S, 0.3)
        self.assertIn("'One' (line 1) was placed at 1.71 s", narration.transcript_disagreement(WORDS, [(0, 0.0), (5, 1.71)], self.SEGMENTS))
        why = narration.transcript_disagreement(WORDS, [(0, 0.0), (5, 1.71)], None, heard_words=HEARD)
        self.assertIn("the transcript hears it between 2.67 and 3.04 s", why)

    def test_a_split_where_the_word_is_heard_passes(self):
        self.assertIsNone(narration.transcript_disagreement(WORDS, [(0, 0.0), (3, 1.73), (5, 2.68)], self.SEGMENTS, heard_words=HEARD))
        self.assertIsNone(narration.transcript_disagreement(WORDS, [(0, 0.0), (5, 2.4)], self.SEGMENTS, heard_words=HEARD),
                          "0.27 s before the word is heard is inside the tolerance")
        self.assertIsNotNone(narration.transcript_disagreement(WORDS, [(0, 0.0), (5, 2.3)], self.SEGMENTS, heard_words=HEARD))

    def test_a_word_the_word_times_lack_falls_back_to_its_segment(self):
        heard = [h for h in HEARD if h["text"] != "One"]
        self.assertIsNotNone(narration.transcript_disagreement(WORDS, [(5, 1.71)], self.SEGMENTS, heard_words=heard))


class TestAPauseInsideALineIsTheTakesOwn(unittest.TestCase):
    def test_only_a_pause_over_the_takes_plus_the_allowance_is_long(self):
        pauses = [{"line": 1, "word": "One", "at": 4.6, "film_s": 0.81, "take_s": 0.12},
                  {"line": 2, "word": "and", "at": 9.0, "film_s": 0.7, "take_s": 0.4},
                  {"line": 3, "word": "so", "at": 12.0, "film_s": 0.2, "take_s": 0.5}]
        self.assertEqual([p["word"] for p in narration.stretched_pauses(pauses)], ["One"])

    def plan(self, ats, lines=(1, 1, 2)):
        return {"cuts": [0, 9.0, 14.0], "phrases": [{"line": n, "word": w, "at": at} for n, w, at in zip(lines, ("A", "B", "C"), ats)]}

    def test_the_layout_pulls_an_onset_inside_a_line_in_to_the_takes_pause(self):
        # in the take 'B' starts 2.5 s after 'A'; the plan put it 4.0 s after, a pause 1.5 s beyond the take's own
        out, report = layout_onsets.layout(self.plan([1.0, 5.0, 8.0]), [0.2, 2.7, 5.0], 1.5)
        at = [p["at"] for p in out["phrases"]]
        self.assertAlmostEqual(at[1] - at[0], 2.5 + narration.LINE_PAUSE_EXTRA_S, places=2)
        self.assertAlmostEqual(at[2] - at[1], 3.0, places=2, msg="the gap to the next line keeps its planned length")
        self.assertEqual(report["moved_phrases"], [2, 3])

    def test_a_gap_between_two_lines_is_never_shortened(self):
        plan = self.plan([1.0, 5.0, 8.0], lines=(1, 2, 3))
        out, report = layout_onsets.layout(plan, [0.2, 2.7, 5.0], 1.5)
        self.assertIs(out, plan)
        self.assertEqual(report["changed"], False)

    def test_a_pause_within_the_allowance_is_left_alone(self):
        plan = self.plan([1.0, 3.75, 8.0])
        self.assertIs(layout_onsets.layout(plan, [0.2, 2.7, 5.0], 1.5)[0], plan)


if __name__ == "__main__":
    unittest.main()
