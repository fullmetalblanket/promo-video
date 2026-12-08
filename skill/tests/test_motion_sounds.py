"""The house motion sounds (MU-12, MU-13) and the frozen-frame scan (QA-7). numpy for the sounds, ffmpeg for the mix
and the scan (each class skips with a reason without them)."""
import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("scripts", "scripts/qa", "scripts/audio", "scripts/film"):
    sys.path.insert(0, os.path.join(SKILL, d))
import frozen_frames  # noqa: E402
import motion_sounds as ms  # noqa: E402
import stinger  # noqa: E402

# the house-sounds.json key that lists the reveals: the run's brand's celebration rule names it
REVEALS = ((ms.celebration() or {}).get("params") or {}).get("reveals") or "reveals"

HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def peak_db(x):
    return 20 * np.log10(np.abs(x).max())


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (house motion sounds)")
class TestMotionSoundPalette(unittest.TestCase):

    def test_swooshes_come_in_five_distinct_variants_per_direction_and_never_repeat_in_turn(self):
        for d in ("out", "in"):
            xs = [ms.swoosh(d, 11, v) for v in ms.VARS[d]]
            self.assertEqual(len(xs), 5)
            self.assertEqual(len({len(x) for x in xs}), 5, "each variant has its own length")
        order = [ms.SWOOSH_ORDER[i % 5] for i in range(12)]
        self.assertTrue(all(a != b for a, b in zip(order, order[1:])))
        self.assertEqual(sorted(ms.SWOOSH_ORDER), [0, 1, 2, 3, 4])

    def test_the_bag_notes_are_degrees_six_seven_eight_of_the_key(self):
        def pitch(x):
            spec = np.abs(np.fft.rfft(x[: ms.SR // 4], 1 << 16))
            return np.argmax(spec) * ms.SR / (1 << 16)
        for key, top in (("E", 659.25), ("D", 587.33)):
            got = [pitch(ms.bag_note(i, key)) for i in range(3)]
            want = [top * 2 ** (-3 / 12), top * 2 ** (-1 / 12), top]
            for g, w in zip(got, want):
                self.assertLess(abs(g - w), 2.0, (key, got, want))

    def test_filters_have_the_butterworth_gains(self):
        n = ms.SR
        t = np.arange(n) / ms.SR
        tone = lambda f: np.sin(2 * np.pi * f * t)  # noqa: E731
        gain = lambda y: 20 * np.log10(np.abs(y[n // 2:]).max())  # noqa: E731
        self.assertAlmostEqual(gain(ms.lp(tone(1000), 1000)), -3.01, delta=0.1)
        self.assertAlmostEqual(gain(ms.hp(tone(250), 250)), -3.01, delta=0.1)
        self.assertLess(gain(ms.lp(tone(8000), 1000)), -30)
        self.assertAlmostEqual(gain(ms.bp(tone(2000), 1000, 4000)), 0.0, delta=0.2)

    def test_resample_shifts_length_by_the_factor(self):
        x = ms.swoosh("out", 3)
        self.assertEqual(len(ms.resample(x, 1.08)), round(len(x) / 1.08))
        self.assertEqual(len(ms.resample(x, 0.94)), round(len(x) / 0.94))

    def test_the_palette_writes_each_house_sound(self):
        import wave
        out = tempfile.mkdtemp(prefix="pv-palette-")
        try:
            ms.cmd_palette(argparse.Namespace(out=out, key="D"))
            names = sorted(os.listdir(out))
            self.assertEqual(len(names), 16, names)
            self.assertIn("celebration - D.wav", names)
            with wave.open(os.path.join(out, "bag - three rising notes - marimba - D.wav")) as w:
                self.assertEqual((w.getframerate(), w.getnchannels()), (ms.SR, 1))
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_a_key_must_be_a_note_name(self):
        self.assertEqual(ms.tonic("Eb"), 63)
        with self.assertRaises(ValueError):
            ms.tonic("H")


@unittest.skipUnless(HAS_NUMPY and HAS_FFMPEG, "SKIPPED: numpy or ffmpeg not found (house motion sound mix)")
class TestMotionSoundsMix(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-sfx-"))
        self.film = os.path.join(self.tmp, "out", "videos", "acme")
        for d in ("assets/voice", "assets/bgm", "renders", "qa"):
            os.makedirs(os.path.join(self.film, d))
        self.master = os.path.join(self.film, "renders", "video.mp4")
        self.make_film()
        self.events = os.path.join(self.film, "house-sounds.json")
        with open(self.events, "w") as fh:
            json.dump({"key": "E", REVEALS: [2.5], "events": [
                {"kind": "swoosh-out", "t": 0.3}, {"kind": "pop", "t": 1.0}, {"kind": "fanfare", "t": 2.5}]}, fh)

    def make_film(self, mono=False, bed_rel="assets/bgm/bed-ducked.wav"):
        """A 4 s film: a 200 Hz voice at 0.4 peak from 0.5 to 1.5 s and a quiet bed. A mono narration plays at full
        level in both channels of the master, as a render plays it."""
        n = 4 * ms.SR
        t = np.arange(n) / ms.SR
        voice = np.zeros((n, 2))
        voice[(t > 0.5) & (t < 1.5), :] = 0.4
        voice *= np.sin(2 * np.pi * 200 * t)[:, None]
        bed = np.tile((0.03 * np.sin(2 * np.pi * 90 * t))[:, None], (1, 2))
        for rel, x in (("assets/voice/narration-full.wav", voice[:, 0] if mono else voice), (bed_rel, bed), ("mix.wav", voice + bed)):
            with open(os.path.join(self.film if rel != "mix.wav" else self.tmp, rel), "wb") as fh:
                fh.write(ms.wav_bytes(x))
        ff("-f", "lavfi", "-i", "testsrc2=s=160x90:d=4:r=30", "-i", os.path.join(self.tmp, "mix.wav"), "-map", "0:v", "-map", "1:a",
           "-c:v", "mpeg4", "-q:v", "5", "-c:a", "aac", "-b:a", "192k", "-shortest", self.master)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_mix(self, master, out, events=None, bed="assets/bgm/bed-ducked.wav", kept_script=False):
        ms.cmd_mix(argparse.Namespace(film=self.film, events=events or self.events, master=master, out=out, bed=bed,
                                      kept_script=kept_script))

    def report(self):
        with open(os.path.join(self.film, "qa", "house-sounds.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def video_md5(self, mp4):
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "mov", "-protocol_whitelist", "file", "-i", mp4,
                            "-map", "0:v:0", "-c", "copy", "-f", "md5", "-"], capture_output=True, text=True, check=True)
        return r.stdout.strip()


    def test_a_reveal_with_no_celebration_writes_nothing(self):
        bad = os.path.join(self.film, "bad.json")
        with open(bad, "w") as fh:
            json.dump({"key": "E", REVEALS: [2.5], "events": [{"kind": "pop", "t": 1.0}]}, fh)
        out = os.path.join(self.film, "renders", "nope.mp4")
        with self.assertRaises(SystemExit):
            self.run_mix(self.master, out, bad)
        self.assertFalse(os.path.exists(out))


    def test_the_events_are_checked_before_any_audio_is_read(self):
        os.remove(os.path.join(self.film, "assets", "voice", "narration-full.wav"))
        bad = os.path.join(self.film, "nokey.json")
        with open(bad, "w") as fh:
            json.dump({"events": [{"kind": "pop", "t": 1.0}]}, fh)
        with self.assertRaises(SystemExit) as cm:
            self.run_mix(self.master, os.path.join(self.film, "renders", "nope.mp4"), bad)
        self.assertIn("key", str(cm.exception))


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (line splice tails)")
class TestSpliceKeepsTails(unittest.TestCase):
    def test_a_word_tail_under_40_db_is_kept_down_to_room_tone(self):
        import splice_lines
        sr = splice_lines.SR
        t = np.arange(int(1.0 * sr)) / sr
        word = 0.5 * np.sin(2 * np.pi * 180 * t) * np.exp(-np.maximum(0, t - 0.3) / 0.08)
        x = np.concatenate([np.zeros(int(0.3 * sr)), word, np.zeros(int(0.3 * sr))])
        x += np.random.default_rng(1).standard_normal(len(x)) * 10 ** (-75 / 20)
        y = splice_lines.trim(x)
        start = int(0.3 * sr)
        below_40 = start + int(0.3 * sr) + int(0.08 * sr * math.log(0.5 / 10 ** (-40 / 20)))
        self.assertGreater(len(y), below_40 - start + int(0.05 * sr), "the tail goes on past where it falls under -40 dB")
        self.assertIsNone(splice_lines.trim(np.zeros(sr)))


class TestFrozenFrameWindows(unittest.TestCase):
    def test_only_the_parts_outside_the_windows_count(self):
        self.assertEqual(frozen_frames.outside([(2.0, 3.0)], []), [(2.0, 3.0)])
        self.assertEqual(frozen_frames.outside([(2.0, 3.0)], [(1.9, 3.1)]), [])
        self.assertEqual(frozen_frames.outside([(2.0, 3.0)], [(2.0, 2.7)]), [], "0.3 s left is under 0.5 s")
        self.assertEqual(frozen_frames.outside([(1.0, 3.0)], [(1.2, 2.0)]), [(2.0, 3.0)])
        self.assertEqual(frozen_frames.outside([(1.0, 1.4)], []), [])

    def test_the_end_card_and_still_windows_are_exempt(self):
        plan = {"still_windows": [{"from": 0, "to": 2.5, "label": "title"}, {"from": 5, "to": 4}, "x"]}
        self.assertEqual(frozen_frames.exempt_windows(plan, {"cuts": [0, 10, 70.5, 77.45]}, 77.45), [(0.0, 2.5), (70.5, 77.45)])
        self.assertEqual(frozen_frames.exempt_windows({}, {}), [])

    def test_the_end_card_window_is_capped_and_ends_at_the_renders_own_end(self):
        self.assertEqual(frozen_frames.exempt_windows({}, {"cuts": [0, 10, 93.41, 101.36]}, 101.36), [(93.41, 101.36)],
                         "an approved end card (7.95 s) is exempt whole")
        self.assertEqual(frozen_frames.exempt_windows({}, {"cuts": [0, 10, 40.0, 77.45]}, 77.45),
                         [(round(77.45 - frozen_frames.end_card_max_s(), 3), 77.45)], "an early logo cut: only the capped tail")
        self.assertEqual(frozen_frames.exempt_windows({}, {"cuts": [0, 10, 70.5, 500.0]}, 77.45), [(70.5, 77.45)],
                         "timing.json's last cut does not move the end")
        self.assertEqual(frozen_frames.exempt_windows({}, {"cuts": [0, 10, 70.5, 77.45]}), [], "no probed length: no end card")
        self.assertEqual(frozen_frames.exempt_windows({}, {"cuts": [0, 10, 80.0, 90.0]}, 77.45), [], "a logo cut past the end")
        self.assertGreaterEqual(frozen_frames.end_card_max_s(), stinger.end_hold_s() + 1.0)

    def test_a_still_window_needs_a_label_and_stays_within_its_caps(self):
        timing = {"DUR": 60.0}
        win = lambda a, b, label="title": {"from": a, "to": b, "label": label}  # noqa: E731
        self.assertEqual(frozen_frames.exempt_windows({"still_windows": [win(0, 2), win(3, 5, ""), {"from": 6, "to": 7}]}, timing, 60.0),
                         [(0.0, 2.0)])
        self.assertEqual(frozen_frames.exempt_windows({"still_windows": [win(0, 30)]}, timing, 60.0), [], "past STILL_WINDOW_MAX_S")
        self.assertEqual(frozen_frames.exempt_windows({"still_windows": [win(0, 4), win(10, 13), win(20, 23)]}, timing, 60.0),
                         [(0.0, 4.0)], "together at most a tenth of the film")
        self.assertEqual(frozen_frames.exempt_windows({"still_windows": [win(0, 2)]}, {}), [], "no film length: no window")

    def test_the_still_window_cap_is_a_tenth_of_the_render_not_of_timing_json(self):
        win = lambda a, b: {"from": a, "to": b, "label": "title"}  # noqa: E731
        plan = {"still_windows": [win(0, 4), win(10, 13), win(20, 23)]}
        self.assertEqual(frozen_frames.exempt_windows(plan, {"DUR": 600.0}, 60.0), [(0.0, 4.0)])
        self.assertEqual(frozen_frames.exempt_windows(plan, {"DUR": 600.0}), [], "no probed length: no window")

    def test_the_runs_pair_in_order_and_a_stray_end_fails_the_scan(self):
        out = "frame:1 pts:1 pts_time:2\nlavfi.freezedetect.freeze_start=2\nlavfi.freezedetect.freeze_duration=1\nlavfi.freezedetect.freeze_end=3\n"
        self.assertEqual(frozen_frames.parse_runs(out, "out_time_us=5000000\n"), [(2.0, 3.0)])
        self.assertEqual(frozen_frames.parse_runs("lavfi.freezedetect.freeze_start=4\n", "out_time_us=5000000\n"), [(4.0, 5.0)])
        for bad in ("lavfi.freezedetect.freeze_start=2\nlavfi.freezedetect.freeze_end=1\n",
                    "lavfi.freezedetect.freeze_end=1\nlavfi.freezedetect.freeze_start=2\n",
                    "lavfi.freezedetect.freeze_start=1\nlavfi.freezedetect.freeze_start=2\n",
                    "lavfi.freezedetect.freeze_start=1e+02x\n"):
            with self.assertRaises(ValueError, msg=bad):
                frozen_frames.parse_runs(bad, "")


@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (frozen-frame scan)")
class TestFrozenFrameScan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-frozen-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def clip(self, name, still_s, *meta, codec=("-c:v", "libx264", "-pix_fmt", "yuv420p")):
        p = os.path.join(self.tmp, name)
        vf = f"testsrc2=s=320x180:d=2:r=30,tpad=stop_mode=clone:stop_duration={still_s}" if still_s else "testsrc2=s=320x180:d=3:r=30"
        ff("-f", "lavfi", "-i", vf, *meta, *codec, p)
        return p

    def tagged_png_film(self):
        """A 4 s still film of PNG frames, each carrying tEXt chunks named like freezedetect's own keys."""
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        rows = b"".join(b"\x00" + b"".join(bytes((x * 4, y * 4, 128)) for x in range(64)) for y in range(64))
        png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
        for key in ("start", "duration", "end"):
            png += chunk(b"tEXt", b"lavfi.freezedetect.freeze_" + key.encode() + b"\x000")
        png += chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")
        src, p = os.path.join(self.tmp, "tagged.png"), os.path.join(self.tmp, "tagged.mov")
        with open(src, "wb") as fh:
            fh.write(png)
        ff("-loop", "1", "-framerate", "30", "-t", "4", "-f", "image2", "-i", src, "-c:v", "copy", "-f", "mov", p)
        return p

    def test_a_png_text_chunk_cannot_close_a_still_run(self):
        p = self.tagged_png_film()
        runs = frozen_frames.freezes(p)
        self.assertEqual(len(runs), 1, runs)
        self.assertGreaterEqual(runs[0][1] - runs[0][0], 3.0, runs)
        self.assertFalse(frozen_frames.scan(p)["pass"])

    def test_a_render_that_is_not_h264_fails(self):
        r = frozen_frames.scan(self.clip("mpeg4.mp4", 0, codec=("-c:v", "mpeg4", "-q:v", "3")))
        self.assertFalse(r["pass"], r)
        self.assertIn("not h264", r["error"])

    def test_a_metadata_tag_cannot_end_a_still_run(self):
        p = self.clip("tagged.mp4", 1, "-metadata", "title=freeze_end: 0 lavfi.freezedetect.freeze_end: 0",
                      "-metadata", "comment=\nlavfi.freezedetect.freeze_end=0\n[Parsed_freezedetect_0 @ 0x1] lavfi.freezedetect.freeze_end: 0")
        r = frozen_frames.scan(p)
        self.assertFalse(r["pass"], r)
        self.assertEqual(len(r["runs"]), 1, r)
        self.assertAlmostEqual(r["runs"][0][0], 2.0, delta=0.1)

    def test_a_still_run_fails_unless_it_is_an_intended_still(self):
        p = self.clip("frozen.mp4", 1)
        r = frozen_frames.scan(p)
        self.assertFalse(r["pass"], r)
        self.assertEqual(len(r["runs"]), 1)
        self.assertAlmostEqual(r["runs"][0][0], 2.0, delta=0.1)
        self.assertAlmostEqual(r["runs"][0][1], 3.0, delta=0.1)
        self.assertTrue(frozen_frames.scan(p, [(1.9, 3.1)])["pass"])

    def test_moving_pictures_and_short_holds_pass(self):
        self.assertEqual(frozen_frames.scan(self.clip("moving.mp4", 0))["runs"], [])
        self.assertTrue(frozen_frames.scan(self.clip("short.mp4", 0.3))["pass"])

    def av(self, name, video_s, audio_s, *extra):
        p = os.path.join(self.tmp, name)
        ff("-f", "lavfi", "-i", f"testsrc2=s=320x180:d={video_s}:r=30", "-f", "lavfi", "-i", f"sine=f=440:d={audio_s}", *extra,
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", p)
        return p

    def test_a_picture_shorter_than_the_audio_is_a_still_run_to_the_end(self):
        p = self.av("short-picture.mp4", 3, 8)
        r = frozen_frames.scan(p)
        self.assertFalse(r["pass"], r)
        self.assertAlmostEqual(r["runs"][-1][0], 3.0, delta=0.1)
        self.assertAlmostEqual(r["runs"][-1][1], 8.0, delta=0.1)
        self.assertFalse(frozen_frames.scan(p, [(7.0, 8.1)])["pass"], "an end card window does not cover the whole tail")
        self.assertTrue(frozen_frames.scan(self.av("matched.mp4", 3, 3))["pass"], "audio as long as the picture passes")

    def test_a_second_video_stream_fails(self):
        p = os.path.join(self.tmp, "two-video.mp4")
        ff("-f", "lavfi", "-i", "testsrc2=s=320x180:d=3:r=30", "-f", "lavfi", "-i", "testsrc2=s=160x90:d=3:r=30",
           "-map", "0", "-map", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", p)
        r = frozen_frames.scan(p)
        self.assertFalse(r["pass"], r)
        self.assertIn("2 video streams", r["error"])


if __name__ == "__main__":
    unittest.main()
