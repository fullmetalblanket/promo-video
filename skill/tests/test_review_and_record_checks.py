"""The first retrospective's changes: review clips (RP-12), the audio-only QA record (QA-3), the caption-zone check
(CO-10), art cut by its own file edge (PT-17), the overshoot allowance for prize and connection moments (MO-5) and the
impact-sound warning (MU-9). Standard library; numpy and Pillow where a class says so (skipped with a reason)."""
import os
import shutil
import struct
import sys
import tempfile
import unittest
import zlib
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/audio"):
    sys.path.insert(0, os.path.join(SKILL, d))
import art_edge  # noqa: E402
import motion_lint  # noqa: E402
import review_clip  # noqa: E402
import run_qa  # noqa: E402
import safe_io  # noqa: E402

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False
SR = 48000


class TestReviewClip(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-clip-"))
        self.film = os.path.join(self.tmp, "videos", "acme-promo")
        os.makedirs(os.path.join(self.film, "renders"))
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_a_clip_goes_to_the_jobs_review_folder_under_its_topic(self):
        clip, review, src, seconds, mode = review_clip.plan(self.film, "end card", "stinger option A", 30.0, end=37.5)
        self.assertEqual(review, os.path.join(self.tmp, "review"))
        self.assertEqual(clip, os.path.join(self.tmp, "review", "end card", "stinger option A.mp4"))
        self.assertEqual(src, os.path.join(self.film, "renders", "video.mp4"))
        self.assertEqual((seconds, mode), (7.5, "film"))
        self.assertEqual(review_clip.plan(self.film, "open", "a.mp4", 0, duration=4)[0], os.path.join(self.tmp, "review", "open", "a.mp4"))

    def test_a_name_or_topic_that_could_leave_the_review_folder_is_refused(self):
        for topic, name in (("../deliverables", "a"), ("open", "../../x"), ("open", "a/b"), ("", "a"), (".hidden", "a"), ("open", "a..b"),
                            ("/tmp", "a"), ("open", "a\\b")):
            with self.subTest(topic=topic, name=name), self.assertRaises(SystemExit):
                review_clip.plan(self.film, topic, name, 0, duration=1)

    def test_the_range_and_the_sound_options_are_checked(self):
        nan, inf = float("nan"), float("inf")
        for start, kw in ((1.0, {}), (1.0, {"end": 5, "duration": 5}), (1.0, {"end": 1.0}), (1.0, {"duration": 0}), (-1, {"duration": 2}),
                          (1.0, {"duration": 2, "silent": True, "audio": "x.wav"}), (nan, {"duration": 2}), (1.0, {"end": nan}),
                          (1.0, {"duration": inf}), (inf, {"end": inf}), (1.0, {"duration": 2, "audio": "x.m4a"}),
                          (1.0, {"duration": 2, "audio": "concat:x.wav|y"})):
            with self.subTest(start=start, kw=kw), self.assertRaises(SystemExit):
                review_clip.plan(self.film, "open", "a", start, **kw)

    def test_every_ffmpeg_input_has_a_pinned_demuxer_and_only_the_file_protocol(self):
        film = review_clip.argv("in.mp4", "out", 2, 3, "film")
        self.assertEqual(film[film.index("in.mp4") - 5:film.index("in.mp4")], ["-f", "mov", "-protocol_whitelist", "file", "-i"])
        self.assertIn("-nostdin", film)
        self.assertNotIn("-an", film)
        self.assertIn("-an", review_clip.argv("in.mp4", "out", 2, 3, "silent"))
        for name, demuxer in (("hit.wav", "wav"), ("HIT.MP3", "mp3")):
            cand = review_clip.argv("in.mp4", "out", 2, 3, "candidate", name)
            k = cand.index(name)
            self.assertEqual(cand[k - 5:k], ["-f", demuxer, "-protocol_whitelist", "file", "-i"])
            self.assertEqual(cand[k + 1:k + 5], ["-map", "0:v:0", "-map", "1:a:0"])

    def test_a_finished_clip_never_replaces_one_of_the_same_name(self):
        d = os.path.join(self.tmp, "review", "open")
        os.makedirs(d)
        first, second, clip = (os.path.join(d, n) for n in (".a", ".b", "a.mp4"))
        for path, body in ((first, b"first"), (second, b"second")):
            with open(path, "wb") as fh:
                fh.write(body)
        review_clip.place(first, clip)
        with self.assertRaises(SystemExit):
            review_clip.place(second, clip)
        with open(clip, "rb") as fh:
            self.assertEqual(fh.read(), b"first")

    def test_a_review_folder_that_is_a_link_is_never_written_through(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.tmp, "review"))
        clip, review = review_clip.plan(self.film, "open", "a", 0, duration=1)[:2]
        with self.assertRaises(SystemExit):
            safe_io.fresh_temp(clip, review)
        self.assertEqual(os.listdir(outside), [])


def png_header(w, h):
    """A PNG that claims w x h RGBA pixels and holds almost none."""
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" * 16)) + chunk(b"IEND", b""))


class TestArtCutByItsFileEdge(unittest.TestCase):
    def rows(self, w=12, h=10, fill=0):
        return [[fill] * w for _ in range(h)]

    def test_art_with_clear_space_on_every_side_passes(self):
        a = self.rows()
        for y in range(2, 8):
            a[y][2:10] = [255] * 8
        self.assertEqual(art_edge.touching(a), [])

    def test_each_side_the_art_reaches_is_named(self):
        a = self.rows()
        a[-1][4:7] = [255] * 3
        self.assertEqual(art_edge.touching(a), ["bottom"])
        for y in range(3, 6):
            a[y][-1] = 40
        self.assertEqual(art_edge.touching(a), ["bottom", "right"])

    def test_a_faint_edge_or_a_run_under_three_pixels_is_not_a_cut(self):
        a = self.rows()
        a[0][3:5] = [255] * 2
        a[-1] = [art_edge.ALPHA] * 12
        self.assertEqual(art_edge.touching(a), [])

    def test_the_note_names_the_file_the_side_and_the_admin_slot(self):
        n = art_edge.note("/x/sponsor-logo.png", ["bottom"], "media:page:home:art-logo")
        for part in ("sponsor-logo.png", "bottom", "untrimmed source", "media:page:home:art-logo"):
            self.assertIn(part, n)
        self.assertNotIn("source slot", art_edge.note("/x/a.png", ["left"], "file:logo-1"))

    def test_an_image_that_cannot_be_read_is_skipped_and_never_stops_the_run(self):
        def read(f):
            if f == "gone.png":
                raise safe_io.UnsafePath("refusing gone.png: outside")
            return b"not an image"
        res = art_edge.check([("gone.png", None), ("junk.png", "k")], read) if HAS_PIL else None
        if res is None:
            self.skipTest("SKIPPED: Pillow not installed (run with scripts/pyrun.py pillow)")
        self.assertEqual((res["checked"], res["warnings"]), (0, []))
        self.assertEqual([s["file"] for s in res["skipped"]], ["gone.png", "junk.png"])

    @unittest.skipUnless(HAS_PIL, "SKIPPED: Pillow not installed (run with scripts/pyrun.py pillow)")
    def test_tiny_images_a_full_frame_capture_and_a_decompression_bomb(self):
        out = os.path.realpath(tempfile.mkdtemp(prefix="pv-edge-"))
        self.addCleanup(shutil.rmtree, out)
        d = os.path.join(out, "capture", "assets")
        os.makedirs(d)
        clear, cut, photo, screen, bomb, jpg = (os.path.join(d, n) for n in ("clear.png", "cut.png", "photo.png", "screen.png", "bomb.png", "x.jpg"))
        im = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
        im.paste((200, 30, 30, 255), (3, 3, 13, 13))
        im.save(clear)
        im.paste((200, 30, 30, 255), (3, 3, 13, 16))
        im.save(cut)
        Image.new("RGB", (16, 16), (9, 9, 9)).save(photo)
        Image.new("RGBA", (16, 16), (9, 9, 9, 255)).save(screen)
        Image.new("RGB", (16, 16), (9, 9, 9)).save(jpg)
        with open(bomb, "wb") as fh:
            fh.write(png_header(20000, 20000))
        import json
        with open(os.path.join(d, "assets.json"), "w", encoding="utf-8") as fh:
            json.dump([{"file": f, "key": "media:page:home:art-logo" if f == cut else None}
                       for f in (clear, cut, photo, screen, bomb, jpg, os.path.join(out, "elsewhere.png"))], fh)
        rows, read = art_edge.staged(out)
        res = art_edge.check(rows, read)
        self.assertEqual(res["checked"], 2)   # clear and cut; the photo and the full-frame screen are not marks
        self.assertEqual([(os.path.basename(w["file"]), w["sides"]) for w in res["warnings"]], [("cut.png", ["bottom"])])
        self.assertEqual(sorted(os.path.basename(s["file"]) for s in res["skipped"]), ["bomb.png", "elsewhere.png"])
        self.assertIn("decompression bomb", next(s["why"] for s in res["skipped"] if s["file"] == bomb))
        with mock.patch.object(sys, "argv", ["art_edge.py", "--out", out]), mock.patch("builtins.print"):
            art_edge.main()   # returns: exit 0 with a bomb and a path outside the folder in the index


class TestOvershootOnPrizeAndConnectionMoments(unittest.TestCase):
    def lint(self, times, moments):
        d = tempfile.mkdtemp(prefix="pv-ob-")
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, "film.js")
        body = "".join(f'const a{i} = K(t, [[{t}, 0], [{t}, 1, "ob"]]); ' for i, t in enumerate(times))
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("function render(t) {\n  const t0 = later();\n  " + body + "\n}\n")
        return motion_lint.verdict(motion_lint.lint(p, moments))

    def test_only_prize_and_connection_rows_with_a_time_count_and_at_most_four(self):
        plan = {"overshoot_moments": [{"kind": "prize", "t": 20.5, "uses": 9}, {"kind": "connection", "t": 44}, {"kind": "hero-entrance", "t": 3},
                                      {"kind": "ticket-burst", "t": 5}, {"kind": "prize"}, {"kind": "prize", "t": True}, "prize"]}
        self.assertEqual(motion_lint.exempt_moments(plan), [20.5, 44])
        self.assertEqual(len(motion_lint.exempt_moments({"overshoot_moments": [{"kind": "prize", "t": i} for i in range(9)]})), 4)
        for plan in ({}, None, {"overshoot_moments": "prize"}):
            self.assertEqual(motion_lint.exempt_moments(plan), [])

    def test_a_moment_exempts_one_overshoot_and_only_one_near_its_time(self):
        self.assertEqual(motion_lint.exempt_ob([20.0], [20.4, 20.6, 21.0]), 1)
        self.assertEqual(motion_lint.exempt_ob([20.0], [22.0, None]), 0)
        self.assertEqual(motion_lint.exempt_ob([20.0, 44.0], [19.0, 45.4, 30.0]), 2)

    def test_the_lint_counts_every_other_overshoot_against_the_cap_of_two(self):
        self.assertEqual(self.lint([1, 2], []), [])
        self.assertTrue(any(f.startswith("EASE obx3") for f in self.lint([1, 2, 20.5], [])))
        self.assertEqual(self.lint([1, 2, 20.5], [20.0]), [])
        self.assertTrue(any(f.startswith("EASE obx4") for f in self.lint([1, 2, 20.5, 20.6], [20.0])), "one use per moment")
        self.assertTrue(any(f.startswith("EASE obx3") for f in self.lint([1, 2, 30], [20.0])), "an ob away from the moment")
        self.assertTrue(any(f.startswith("EASE obx3") for f in self.lint([1, 2, "t0 + 0.5"], [20.0])), "an ob with no readable time")
        many = [1, 2] + [10 * i for i in range(1, 7)]
        self.assertTrue(any(f.startswith("EASE obx8") for f in self.lint(many, motion_lint.exempt_moments(
            {"overshoot_moments": [{"kind": "prize", "t": 10 * i} for i in range(1, 7)]}))), "at most four moments")


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not installed (run with scripts/pyrun.py numpy)")
class TestImpactSound(unittest.TestCase):
    def test_an_impact_with_no_sound_is_a_warning_and_no_plan_is_not_planned(self):
        import audio_check
        x = np.random.default_rng(7).normal(0, 1e-5, 5 * SR)
        x[2 * SR:int(2.2 * SR)] = 0.3 * np.sin(2 * np.pi * 2000 * np.arange(int(2.2 * SR) - 2 * SR) / SR)
        self.assertEqual(audio_check.impact_warnings({"impacts": [{"t": 2.05, "label": "lid closes"}]}, x, SR), [])
        got = audio_check.impact_warnings({"impacts": [{"t": 2.05}, {"t": 4.0, "label": "slam"}, 4.5]}, x, SR)
        self.assertEqual([w["id"] for w in got], ["impact-sound:4", "impact-sound:4.5"])
        self.assertTrue(all(w["rule"] == "MU-9" for w in got))
        self.assertEqual(audio_check.impact_warnings({"impacts": []}, x, SR), [])
        self.assertEqual([w["value"] for w in audio_check.impact_warnings({}, x, SR)], ["not planned"])


class TestCaptionZone(unittest.TestCase):
    LOOK = {"height": 1080, "scrim_px": 200}

    def test_a_prop_in_the_scrim_fails_in_either_cut(self):
        for look in (self.LOOK, {"height": 1920, "scrim_px": 420}):
            row = run_qa.caption_zone_row(True, True, [{"t": 3.0, "lowest_lit_y": look["height"] - 5}], look)
            self.assertEqual((row["id"], row["rule"], row["pass"]), ("props-in-caption-zone", "CO-10", False))
            self.assertTrue(run_qa.caption_zone_row(True, True, [], look)["pass"])

    def test_a_missing_mask_frame_fails_and_no_plan_is_not_planned(self):
        self.assertFalse(run_qa.caption_zone_row(True, False, [], self.LOOK)["pass"])
        row = run_qa.caption_zone_row(False, False, [], self.LOOK)
        self.assertEqual((row["pass"], row["value"]), (False, "not planned"))


class TestAudioOnlyRecord(unittest.TestCase):
    PRIOR = {"failed": [], "warnings": [{"id": "audio:pitch-spread"}, {"id": "motion-energy"}],
             "checks": [{"id": "render-size", "pass": True}, {"id": "holds", "pass": True}, {"id": "audio:gap-rise", "pass": True},
                        {"id": "transcript-render", "pass": True}, {"id": "frames-unchanged", "pass": True}]}
    NEW = [{"id": "render-size", "pass": True}, {"id": "audio:gap-rise", "pass": True}]

    def test_the_picture_checks_are_kept_and_the_audio_checks_replaced(self):
        rows, warns = run_qa.audio_only(self.PRIOR, list(self.NEW), [{"id": "audio:impact-sound"}], True)
        self.assertEqual([c["id"] for c in rows], ["holds", "render-size", "audio:gap-rise", "frames-unchanged"])
        self.assertTrue(rows[-1]["pass"])
        self.assertEqual([w["id"] for w in warns], ["motion-energy", "audio:impact-sound"])

    def test_a_changed_picture_or_no_passed_full_qa_fails(self):
        self.assertFalse(run_qa.audio_only(self.PRIOR, list(self.NEW), [], False)[0][-1]["pass"])
        for prior in (None, {"failed": [], "checks": []}):
            rows, _ = run_qa.audio_only(prior, list(self.NEW), [], True)
            self.assertFalse(rows[-1]["pass"])
            self.assertNotIn("holds", [c["id"] for c in rows])

    def test_a_picture_check_that_failed_stays_failed_after_an_audio_only_round(self):
        # a new story's first film: the full QA failed two picture checks, then an audio-only round wrote a record
        # holding only its own failures, and the review stop showed those alone
        failed_full = {"failed": ["holds", "group-balance", "transcript-render"], "warnings": [{"id": "motion-energy"}],
                       "checks": [{"id": "render-size", "pass": True}, {"id": "holds", "pass": False}, {"id": "group-balance", "pass": False},
                                  {"id": "key-moment-size", "pass": True}, {"id": "transcript-render", "pass": False}]}
        rows, warns = run_qa.audio_only(failed_full, [{"id": "render-size", "pass": True}, {"id": "transcript-render", "pass": True}], [], True)
        failed = [c["id"] for c in rows if not c["pass"]]
        self.assertEqual(failed, ["holds", "group-balance", "frames-unchanged"], "the audio check it fixed is gone; the picture's are not")
        self.assertIn("holds, group-balance", rows[-1]["value"])
        self.assertEqual([w["id"] for w in warns], ["motion-energy"])
        # and a second audio-only round, whose prior record is the first one's, keeps them too
        again, _ = run_qa.audio_only({"failed": failed, "checks": rows, "audio_only": True}, [{"id": "render-size", "pass": True}], [], True)
        self.assertEqual([c["id"] for c in again if not c["pass"]], ["holds", "group-balance", "frames-unchanged"])

    def test_the_picture_md5_reads_only_the_video_stream_with_a_pinned_demuxer(self):
        done = mock.Mock(stdout="MD5=0123abcd\n")
        with mock.patch.object(run_qa.subprocess, "run", return_value=done) as run:
            self.assertEqual(run_qa.picture_md5("/x/video.mp4"), "0123abcd")
        cmd = run.call_args[0][0]
        k = cmd.index("/x/video.mp4")
        self.assertEqual(cmd[k - 5:k], ["-f", "mov", "-protocol_whitelist", "file", "-i"])
        self.assertEqual(cmd[k + 1:], ["-map", "0:v:0", "-c", "copy", "-f", "md5", "-"])
        with mock.patch.object(run_qa.subprocess, "run", return_value=mock.Mock(stdout="")):
            self.assertIsNone(run_qa.picture_md5("/x/video.mp4"))


if __name__ == "__main__":
    unittest.main()
