"""The pauses heard in the placed narration (voice_gaps.py): measured on the audio, inside lines against the take's own
pause (VO-1) and between lines for a pack's section-gap rule, never from timing.json's word times. Standard library; the
film test needs ffmpeg, and the rows audio_check.py writes need numpy (TestLinePauseRows)."""
import os
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("", "audio", "qa"):
    sys.path.insert(0, os.path.join(SKILL, "scripts", d))
import timing_checks as tc  # noqa: E402
import voice_gaps  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "tests"))
from test_run_learnings import tone_take  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False

seg = lambda line, take_start, take_end, film_start: {"line": line, "take_start": take_start, "take_end": take_end, "film_start": film_start}  # noqa: E731


class TestTheSilenceBeforeAPhrase(unittest.TestCase):
    RUNS = [(2.2, 3.79), (4.6, 9.3), (10.8, 14.8)]

    def test_it_is_the_gap_to_the_speech_before(self):
        self.assertEqual(voice_gaps.silence_before(self.RUNS, 4.6), 0.81)
        self.assertEqual(voice_gaps.silence_before(self.RUNS, 10.83), 1.5, "the speech may be found a little off its onset")

    def test_speech_that_runs_on_has_no_pause_and_no_speech_is_not_measured(self):
        self.assertEqual(voice_gaps.silence_before(self.RUNS, 6.0), 0.0)
        self.assertEqual(voice_gaps.silence_before(self.RUNS, 2.2), 0.0, "the first phrase has no pause before it")
        self.assertIsNone(voice_gaps.silence_before(self.RUNS, 20.0))


class TestGapsAreMeasuredWhereThePhrasesMeet(unittest.TestCase):
    # the take: a 0.12 s stop inside a name at 1.59 s, a real pause at 2.28-2.68 s; the film put the second phrase
    # 0.81 s after the first, at the stop
    SEGMENTS = [seg(1, 0.0, 1.59, 2.2), seg(1, 1.71, 6.43, 4.6), seg(2, 7.06, 11.08, 10.8)]
    FILM = [(2.2, 3.79), (4.6, 9.32), (10.8, 14.82)]
    TAKE = [(0.0, 1.59), (1.71, 2.28), (2.68, 6.43), (7.06, 11.08)]

    def test_inside_a_line_the_film_and_the_take_are_both_heard(self):
        inside, between = voice_gaps.measure(self.FILM, self.TAKE, self.SEGMENTS)
        self.assertEqual(inside, [{"at": 4.6, "film_s": 0.81, "take_s": 0.12, "line": 1}])
        self.assertEqual(between, [{"at": 10.8, "film_s": 1.48, "take_s": 0.63, "from_line": 1, "to_line": 2}])
        ok, value = voice_gaps.inside_row(inside)
        self.assertFalse(ok)
        self.assertEqual(value["long"], inside)

    def test_a_pause_the_takes_own_length_passes(self):
        ok, value = voice_gaps.inside_row([{"at": 4.93, "film_s": 0.45, "take_s": 0.4, "line": 1},
                                           {"at": 9.0, "film_s": 0.7, "take_s": 0.4, "line": 2}])
        self.assertTrue(ok, value)
        self.assertFalse(voice_gaps.inside_row([{"at": 9.0, "film_s": 0.75, "take_s": 0.4, "line": 2}])[0])
        self.assertEqual(voice_gaps.inside_row([]), (True, {"pauses": [], "long": []}), "a film with one phrase a line has none")

    def test_no_take_is_not_measured(self):
        inside, _ = voice_gaps.measure(self.FILM, None, self.SEGMENTS)
        ok, value = voice_gaps.inside_row(inside)
        self.assertFalse(ok)
        self.assertIn("not measured: the take", value["note"])

    def test_segments_that_are_not_the_placements_are_refused(self):
        for bad in (None, [], [{"line": 1}], [seg(1, 0, 1, float("nan"))], [seg(1, 0, 1, 2)] * (voice_gaps.MAX_SEGMENTS + 1)):
            self.assertIsNone(voice_gaps.measure(self.FILM, self.TAKE, bad))

    def test_the_placed_narration_is_read_at_the_takes_level_moved_by_the_gain(self):
        self.assertEqual(voice_gaps.placed_threshold({"silence_threshold_db": -31.2, "narration": {"gain_db": 4.7}}), -26.5)
        for meta in ({}, {"silence_threshold_db": -31.2}, {"silence_threshold_db": "x", "narration": {"gain_db": 4.7}},
                     {"silence_threshold_db": -3.0, "narration": {"gain_db": 4.7}}):
            self.assertIsNone(voice_gaps.placed_threshold(meta))


def timing(lines, logo=60.0):
    words = [{"line": i + 1, "text": "w", "start": a, "end": b} for i, spans in enumerate(lines) for a, b in spans]
    return {"cuts": [0, logo, logo + 7], "words": words}


class TestTheSectionGapIsTheOneHeard(unittest.TestCase):
    T = timing([[(1.0, 3.0)], [(4.5, 6.0)], [(7.5, 9.0)]])

    def test_a_gap_heard_longer_than_the_words_say_fails(self):
        # the words say 1.5 s; a phrase split in the wrong place left 2.6 s of silence
        ok, value, _ = tc.section_gaps(self.T, 2.0, 1.2, 3, {(1, 2): 2.6, (2, 3): 1.5})
        self.assertFalse(ok)
        self.assertEqual(value["over"], [{"from_line": 1, "to_line": 2, "gap_s": 2.6, "words_gap_s": 1.5, "measured_on": "audio"}])
        self.assertTrue(tc.section_gaps(self.T, 2.0, 1.2, 3)[0], "the words alone pass it")

    def test_a_gap_the_audio_has_no_join_for_keeps_the_words(self):
        ok, value, _ = tc.section_gaps(self.T, 2.0, 1.2, 3, {(1, 2): 1.4})
        self.assertTrue(ok)
        self.assertEqual([g["measured_on"] for g in value["gaps"]], ["audio", "words"])


@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (the narration's speech runs)")
class TestAFilmsPausesAreHeard(unittest.TestCase):
    def setUp(self):
        self.film = os.path.realpath(tempfile.mkdtemp(prefix="pv-gaps-"))
        os.makedirs(os.path.join(self.film, "assets", "voice"))
        os.makedirs(os.path.join(self.film, "voice-work"))
        # the take: a phrase, its own 0.4 s pause, a second phrase, 0.7 s, a second line
        tone_take(os.path.join(self.film, "voice-work", "take1.wav"),
                  [(0.2, 0), (1.5, 12000), (0.4, 0), (1.5, 12000), (0.7, 0), (1.5, 12000), (0.3, 0)], rate=24000)
        self.meta = {"take": "voice-work/take1.wav", "segments": [seg(1, 0.2, 1.7, 1.0), seg(1, 2.1, 3.6, 3.7), seg(2, 4.3, 5.8, 6.8)]}

    def tearDown(self):
        shutil.rmtree(self.film, ignore_errors=True)

    def narration(self, second_at):
        tone_take(os.path.join(self.film, "assets", "voice", "narration-full.wav"),
                  [(1.0, 0), (1.5, 12000), (second_at - 2.5, 0), (1.5, 12000), (6.8 - second_at - 1.5, 0), (1.5, 12000), (0.5, 0)], rate=48000)
        self.meta["segments"][1]["film_start"] = second_at

    def test_a_stretched_pause_inside_a_line_is_heard_and_fails(self):
        self.narration(3.7)
        inside, between, note = voice_gaps.of_film(self.film, self.meta)
        self.assertIsNone(note)
        self.assertAlmostEqual(inside[0]["film_s"], 1.2, delta=0.03)
        self.assertAlmostEqual(inside[0]["take_s"], 0.4, delta=0.03)
        self.assertFalse(voice_gaps.inside_row(inside)[0])
        self.assertAlmostEqual(between[0]["film_s"], 1.6, delta=0.03)

    def test_the_takes_own_pause_passes(self):
        self.narration(3.1)
        inside, _, _ = voice_gaps.of_film(self.film, self.meta)
        self.assertAlmostEqual(inside[0]["film_s"], 0.6, delta=0.03)
        self.assertTrue(voice_gaps.inside_row(inside)[0])

    def test_a_missing_take_or_no_segments_says_so(self):
        self.narration(3.1)
        inside, _, note = voice_gaps.of_film(self.film, dict(self.meta, take="voice-work/gone.wav"))
        self.assertIn("the take could not be read", note)
        self.assertFalse(voice_gaps.inside_row(inside)[0])
        self.assertEqual(voice_gaps.of_film(self.film, {"take": "voice-work/take1.wav"})[:2], (None, None))


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (audio_check's rows; run with scripts/pyrun.py numpy)")
class TestLinePauseRows(unittest.TestCase):
    LONG = [{"at": 4.6, "film_s": 0.81, "take_s": 0.12, "line": 1}]

    def rows(self, inside, note=None, kept=False):
        import audio_check
        checks, warnings = [], []
        audio_check.line_pause_rows(inside, note, kept, lambda *a: checks.append(a), warnings)
        return checks, warnings

    def test_a_long_pause_fails_the_row_under_its_rule(self):
        checks, warnings = self.rows(self.LONG)
        self.assertEqual([(c[0], c[1], c[2]) for c in checks], [("line-pauses", "VO-1", False)])
        self.assertEqual(warnings, [])
        self.assertEqual([c[2] for c in self.rows([])[0]], [True])

    def test_nothing_to_measure_with_fails_not_measured(self):
        checks, _ = self.rows(None, "audio_meta.json has no segments")
        self.assertEqual((checks[0][2], checks[0][3]), (False, {"note": "not measured: audio_meta.json has no segments"}))

    def test_older_films_and_reused_audio_get_a_warning(self):
        checks, warnings = self.rows(self.LONG, kept=True)
        self.assertEqual(checks, [])
        self.assertIn("older film", warnings[0]["note"])

    def test_the_section_gap_row_uses_the_heard_gaps(self):
        import audio_check
        rule = {"rule": "XX-11", "check": "section-pauses", "type": "section-gap", "params": {"max_s": 2.0, "min_s": 1.2}}
        checks = []
        audio_check.section_gap_rows(timing([[(1.0, 3.0)], [(4.5, 6.0)]]), 2, rule, False, lambda *a: checks.append(a), [],
                                     [{"at": 5.6, "film_s": 2.6, "take_s": 0.6, "from_line": 1, "to_line": 2}])
        self.assertEqual((checks[0][2], checks[0][3]["over"][0]["gap_s"]), (False, 2.6))


if __name__ == "__main__":
    unittest.main()
