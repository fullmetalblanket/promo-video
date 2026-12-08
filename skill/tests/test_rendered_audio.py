"""rendered-audio (MU-10): the render's own audio against the mix its checked page plays, in run_qa.py and again
in deliver.py. numpy and ffmpeg (each class skips with a reason without them). The renders here are made the way the
engine makes one (a mono narration on both channels at unity, the bed, each impact sound at its time and volume, summed,
AAC at 192 kbit/s), then changed the ways a page script or a hand mix could change them."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("scripts", "scripts/qa", "scripts/audio", "scripts/film"):
    sys.path.insert(0, os.path.join(SKILL, d))
import house_sounds  # noqa: E402
import promo  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
if HAS_NUMPY:
    import engine_check  # noqa: E402
    import motion_sounds as ms  # noqa: E402
    import rendered_audio as ra  # noqa: E402

SR = 48000
DUR = 8.0
N = int(DUR * SR)
BGM = ('<audio id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="8" data-track-index="11" '
       'data-volume="1"></audio>')
HIT = ('<audio id="el-hit" src="assets/sfx/hit.wav" data-start="3.5" data-duration="1" data-track-index="12" '
       'data-volume="0.8"></audio>')
IMPACTS = [4.0]
STACKED_TONE_DBFS = -50.0


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


def sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class Film:
    """An 8 s film folder: a speech-like narration (mono), a music-like bed (stereo), one checked impact sound at 3.5 s
    for the planned impact at 4 s, its page from the template, timing.json and qa-plan.json."""

    def __init__(self, film, tmp, hit=True, page_extra="", around_bed=None, voice_gain=1.0):
        self.film, self.tmp = film, tmp
        for d in ("assets/voice", "assets/bgm", "assets/sfx", "renders", "qa"):
            os.makedirs(os.path.join(film, d), exist_ok=True)
        voice, bed = engine_check.program_audio(DUR)
        voice = np.clip(np.round(voice.astype(float) * voice_gain), -32768, 32767).astype("<i2")
        engine_check.write_wav(os.path.join(film, "assets", "voice", "narration-full.wav"), voice, 1)
        engine_check.write_wav(os.path.join(film, "assets", "bgm", "bed-ducked.wav"), bed.reshape(-1), 2)
        t = np.arange(int(0.6 * SR)) / SR
        hit_pcm = (0.5 * np.exp(-t * 9) * np.sin(2 * np.pi * (300 + 900 * t) * t))
        engine_check.write_wav(os.path.join(film, "assets", "sfx", "hit.wav"), np.round(hit_pcm * 32767).astype("<i2"), 1)
        self.v = np.repeat(voice.astype(np.float32)[:, None] / 32768, 2, axis=1)
        self.b = bed.astype(np.float32) / 32768
        self.h = np.repeat(hit_pcm.astype(np.float32)[:, None], 2, axis=1) * np.float32(0.8)
        self.hit_at = int(3.5 * SR) if hit else None
        with open(os.path.join(SKILL, "templates", "index.template.html"), encoding="utf-8") as fh:
            page = fh.read().replace("__DUR__", "8")
        assert BGM in page
        if hit:
            page = page.replace(BGM, BGM + HIT)
        if around_bed:
            page = page.replace(BGM, around_bed + BGM + "</div>")
        page = page.replace("</body>", page_extra + "</body>")
        with open(os.path.join(film, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(page)
        with open(os.path.join(film, "timing.json"), "w", encoding="utf-8") as fh:
            json.dump({"DUR": DUR, "cuts": [0, 4, DUR], "words": []}, fh)
        with open(os.path.join(film, "qa-plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"impacts": [{"t": t_} for t_ in IMPACTS]} if hit else {}, fh)

    def mix(self, bed=None, hit_at="planned", extra=None, n=N):
        """The engine's mix of this film's tracks; `bed` replaces the bed, `hit_at` moves the impact sound (None drops
        it) and `extra` is added."""
        x = np.zeros((n, 2), np.float32)
        x[:N] += self.v[:N]
        b = self.b if bed is None else bed
        x[:min(n, len(b))] += b[:n]
        at = self.hit_at if hit_at == "planned" else hit_at
        if at is not None:
            x[at:at + len(self.h)] += self.h[:max(0, n - at)]
        if extra is not None:
            x[:len(extra)] += extra[:n]
        return x

    def render(self, x, name="video.mp4", bitrate="192k", second=None, video=("libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast")):
        """`x` as the engine's render file: an H.264 picture, and the audio as AAC (a second audio stream when `second`)."""
        raw = os.path.join(self.tmp, "mix.f32")
        x.astype("<f4").tofile(raw)
        out = os.path.join(self.film, "renders", name)
        args = ["-f", "lavfi", "-i", f"testsrc2=s=160x90:d={DUR:g}:r=30", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", raw]
        maps = ["-map", "0:v", "-map", "1:a"]
        if second is not None:
            raw2 = os.path.join(self.tmp, "second.f32")
            second.astype("<f4").tofile(raw2)
            args += ["-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", raw2]
            maps += ["-map", "2:a"]
        ff(*args, *maps, "-c:v", *video, "-c:a", "aac", "-b:a", bitrate, out)
        return out

    def check(self, mp4, extra=None):
        return ra.check(self.film, mp4, DUR, IMPACTS if self.hit_at is not None else [], [], extra=extra)


def shifted(x, s):
    out = np.zeros_like(x)
    out[s:] = x[:len(x) - s]
    return out


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (rendered-audio)")
@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (rendered-audio)")
class TestRenderedAudio(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-ra-"))
        self.dir = os.path.join(self.tmp, "out", "videos", "acme-promo")
        self.f = Film(self.dir, self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def assertPasses(self, res):
        self.assertTrue(res["pass"], json.dumps(res["value"])[:1500])

    def assertFails(self, res, why):
        self.assertFalse(res["pass"], f"{why}: {json.dumps(res['value'])[:800]}")

    def test_a_clean_render_and_its_320k_re_encode_pass_with_room_to_spare(self):
        clean = self.f.render(self.f.mix())
        res = self.f.check(clean)
        self.assertPasses(res)
        v = res["value"]
        self.assertEqual(v["stage"], "page")
        self.assertEqual(set(v["gains_db"]), {"the narration", "the bed (assets/bgm/bed-ducked.wav)",
                                              "the impact sound assets/sfx/hit.wav at 3.5 s"})
        for name, g in v["gains_db"].items():
            self.assertTrue(all(abs(x) <= ra.GAIN_TOL_DB for x in g), (name, g))
        self.assertLessEqual(v["worst_frame_db"], ra.REL_DB - 6, "at least 6 dB of room under the limit")
        again = os.path.join(self.dir, "renders", "320k.mp4")
        ff("-f", "mov", "-protocol_whitelist", "file", "-i", clean, "-map", "0", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", again)
        self.assertPasses(self.f.check(again))

    def test_a_hot_mix_the_engine_turned_down_passes_and_a_quiet_one_turned_down_fails(self):
        self.assertFails(self.f.check(self.f.render(self.f.mix() * np.float32(10 ** (-1.5 / 20)))),
                         "the whole mix 1.5 dB down with its peak far under the engine's ceiling")
        hot = Film(self.dir, self.tmp, voice_gain=3.2)
        x = hot.mix()
        self.assertGreater(20 * np.log10(np.abs(x).max()), -1.5, "the mix reaches the engine's true-peak ceiling")
        self.assertPasses(hot.check(hot.render(x * np.float32(10 ** (-1.2 / 20)))))

    def test_the_documented_hand_mix_makes_a_render_that_passes(self):
        f = Film(self.dir, self.tmp, hit=False)
        with open(os.path.join(SKILL, "references", "qa.md"), encoding="utf-8") as fh:
            graph = re.search(r'-filter_complex "([^"]+)"', fh.read()).group(1)
        picture = f.render(f.mix())
        out = os.path.join(self.dir, "renders", "hand.mp4")
        voice, bed = (os.path.join(self.dir, "assets", *p) for p in (("voice", "narration-full.wav"), ("bgm", "bed-ducked.wav")))
        hand = lambda g: ff("-f", "mov", "-protocol_whitelist", "file", "-i", picture, "-f", "wav", "-protocol_whitelist", "file",  # noqa: E731
                            "-i", voice, "-f", "wav", "-protocol_whitelist", "file", "-i", bed, "-filter_complex", g,
                            "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-f", "mp4", out)
        hand(graph)
        self.assertPasses(f.check(out))
        hand("[1:a][2:a]amix=inputs=2:normalize=0[a]")
        self.assertFails(f.check(out), "the hand mix as it was written before: a mono narration made a mono master")

    def test_a_script_added_copy_of_the_bed_passes_the_page_check_and_fails_on_the_render(self):
        f = Film(self.dir, self.tmp, page_extra=f"<script>{engine_check.HOSTILE_SCRIPT}</script>")
        self.assertEqual(house_sounds.film_index_problems(self.dir, DUR, IMPACTS, []), [], "the page check cannot see the script")
        copy = shifted(f.b, 2 * SR)
        copy[6 * SR:] = 0
        self.assertFails(f.check(f.render(f.mix(extra=copy))), "the engine plays the script's copy of the bed from 2 s")

    def test_a_host_moved_bed_fails_on_the_render(self):
        f = Film(self.dir, self.tmp, around_bed='<div data-composition-id="sub" data-start="2" data-duration="6">')
        self.assertFails(f.check(f.render(f.mix(bed=shifted(f.b, 2 * SR)))), "the host moves the bed to 2 s")

    def test_each_change_to_the_mix_fails(self):
        f = self.f
        dip = f.b.copy()
        dip[3 * SR:5 * SR] *= np.float32(0.5)
        noise = np.zeros((N, 2), np.float32)
        noise[2 * SR:6 * SR] = (np.random.default_rng(3).standard_normal((4 * SR, 2)) * 10 ** (-35 / 20)).astype(np.float32)
        quiet_bed = f.b * np.float32(10 ** (-1.5 / 20))
        burst = int(0.24 * SR)
        first, last = np.zeros((N, 2), np.float32), np.zeros((N, 2), np.float32)
        first[:burst] = (np.random.default_rng(4).standard_normal((burst, 2)) * 0.3).astype(np.float32)
        last[N - burst:] = (np.random.default_rng(5).standard_normal((burst, 2)) * 0.3).astype(np.float32)
        tone = np.repeat((10 ** (-12 / 20) * np.sin(2 * np.pi * 17000 * np.arange(N) / SR)).astype(np.float32)[:, None], 2, axis=1)
        for why, x in (("a loud burst in the first 0.24 s", f.mix(extra=first)),
                       ("a loud burst in the last 0.24 s", f.mix(extra=last)),
                       ("a 17 kHz tone at -12 dBFS", f.mix(extra=tone)),
                       ("the whole mix 0.15 s late", shifted(f.mix(), int(0.15 * SR))),
                       ("the bed 0.1 s late", f.mix(bed=shifted(f.b, SR // 10))),
                       ("the bed 6 dB down for 2 s", f.mix(bed=dip)),
                       ("noise at -35 dBFS", f.mix(extra=noise)),
                       ("the bed 1.5 dB down", f.mix(bed=quiet_bed)),
                       ("the impact sound 0.3 s late", f.mix(hit_at=int(3.8 * SR))),
                       ("the impact sound missing", f.mix(hit_at=None)),
                       ("a tail past TAIL_MAX", f.mix(n=N + ra.TAIL_MAX + 960))):
            with self.subTest(why=why):
                self.assertFails(f.check(f.render(x)), why)
        with self.subTest(why="a second audio stream"):
            self.assertFails(f.check(f.render(f.mix(), second=f.mix())), "a second audio stream")
        with self.subTest(why="a picture that is not H.264"):
            res = f.check(f.render(f.mix(), video=("mpeg4", "-q:v", "8")))
            self.assertFails(res, "an MPEG-4 part 2 picture: ffprobe may open only the render's own decoders")
            self.assertIn("cannot be read as an MP4", res["value"]["problems"][0])

    def test_a_bed_file_over_a_second_longer_than_the_film_is_refused_unread(self):
        _, bed = engine_check.program_audio(DUR + 1.5)
        engine_check.write_wav(os.path.join(self.dir, "assets", "bgm", "bed-ducked.wav"), bed.reshape(-1), 2)
        res = self.f.check(self.f.render(self.f.mix()))
        self.assertFails(res, "a bed WAV 1.5 s longer than the film")
        self.assertTrue(any("bed-ducked.wav" in p and "bytes" in p for p in res["value"]["problems"]), res["value"]["problems"])


if __name__ == "__main__":
    unittest.main()
