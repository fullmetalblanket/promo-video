"""The operator's sound layers (MU-6, MU-14, MU-15, MU-16): the job's sound block, plan.json's effect rows, the copy
into the film and the checks that admit them. The standard-library classes run everywhere; TestSoundLayersInTheFilm
needs numpy and ffmpeg (it skips with a reason without them)."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("scripts", "scripts/qa", "scripts/audio", "scripts/film"):
    sys.path.insert(0, os.path.join(SKILL, d))
import house_sounds  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402
import sound_layers  # noqa: E402

HAS_FFMPEG = shutil.which("ffmpeg") is not None
try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False
if HAS_NUMPY:
    import engine_check  # noqa: E402
    import operator_sounds  # noqa: E402
    import rendered_audio as ra  # noqa: E402

SR = 48000
BGM = ('<audio id="el-bgm" src="assets/bgm/bed-ducked.wav" data-start="0" data-duration="8" data-track-index="11" '
       'data-volume="1"></audio>')


def read(rel):
    with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
        return fh.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-layers-"))
        self.root = projects.job_project(self.tmp)
        self.out = os.path.join(self.tmp, "out")
        self.src = os.path.join(self.tmp, "sounds")
        os.makedirs(self.src)
        self.job = {"schema": 1, "demo": {"slug": "example-card"}, "project_root": self.root, "output_dir": self.out,
                    "title": "Example Card Film", "page": {"name": "example"},
                    "review": {"gates": {"brief": False, "script": False, "voice": False, "voiceover": False, "music": False,
                                         "drafts": False, "cut": True, "publish": False}}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def file(self, name, data=b"RIFF\x00\x00\x00\x00WAVEfmt "):
        p = os.path.join(self.src, name)
        with open(p, "wb") as fh:
            fh.write(data)
        return p

    def sound(self, effects=(), ambience=None):
        s = {}
        if effects:
            s["effects"] = list(effects)
        if ambience:
            s["ambience"] = ambience
        return dict(self.job, sound=s)

    def sha(self, path):
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()

    def ambience(self, **change):
        return {"file": self.file("crowd.wav"), "under_voice_db": 13, "fade_in_s": 1, "fade_out_s": 1,
                "licence": "crowd bed from the operator's library, licensed for commercial use", **change}


class TestTheJobsSoundBlock(Base):

    def test_a_block_that_does_not_fit_is_refused(self):
        fx = self.file("cheer.wav")
        bad = (
            ({"effects": [{"id": "cheer", "file": fx, "gain": 1}]}, "{file, id, under_voice_db"),
            ({"effects": [{"id": "Cheer", "file": fx}]}, "kebab-case"),
            ({"effects": [{"id": "ambience", "file": fx}]}, "kebab-case"),
            ({"effects": [{"id": "a", "file": fx}, {"id": "a", "file": fx}]}, "twice"),
            ({"effects": [{"id": "a", "file": fx, "under_voice_db": 99}]}, "under_voice_db"),
            ({"effects": [{"id": "a", "file": "cheer.wav"}]}, "absolute"),
            ({"effects": [{"id": "a", "file": self.file("cheer.ogg")}]}, ".wav"),
            ({"ambience": dict(self.ambience(), licence="none")}, "licence"),
            ({"ambience": {k: v for k, v in self.ambience().items() if k != "licence"}}, "{file, licence"),
            ({"music": {}}, "effects and ambience only"),
            ({"effects": [{"id": "a", "file": fx, "sha256": "ABC"}]}, "64 lowercase hex"),
        )
        for block, why in bad:
            with self.subTest(why=why):
                errs = sound_layers.errors(dict(self.job, sound=block))
                self.assertTrue(any(why in e for e in errs), errs)

    def test_an_id_of_the_wrong_type_is_a_job_file_problem_not_a_crash(self):
        fx = self.file("cheer.wav")
        for eid in ([], {}, 3, None):
            with self.subTest(eid=eid):
                errs = sound_layers.errors(self.sound([{"id": eid, "file": fx}, {"id": eid, "file": fx}]))
                self.assertTrue(any("kebab-case" in e for e in errs), errs)

    def test_a_pin_holds_the_file_to_its_bytes_at_load_and_at_every_check(self):
        fx = self.file("cheer.wav")
        good = self.sound([{"id": "cheer", "file": fx, "sha256": self.sha(fx)}])
        self.assertEqual(sound_layers.record(good)[0]["sha256"], self.sha(fx))
        bad = self.sound([{"id": "cheer", "file": fx, "sha256": "0" * 64}])
        with self.assertRaises(sound_layers.SoundError) as e:
            sound_layers.record(bad)
        self.assertIn("not the file the job pins", str(e.exception))
        H = os.path.join(self.out, "film")
        os.makedirs(H)
        with open(os.path.join(H, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": [0, 3, 5, 8], "effects": [{"id": "cheer", "event": {"shot": 1, "after": 0.5}}]}, fh)
        self.assertEqual(sound_layers.film_layers(good, H)[1], [])
        self.file("cheer.wav", b"RIFF\x01\x00\x00\x00WAVEfmt ")
        self.assertTrue(any("not the file the job pins" in x for x in sound_layers.film_layers(good, H)[1]),
                        "a file changed after the job pinned it")

    def test_a_file_under_output_dir_through_a_link_or_hard_linked_is_refused(self):
        inside = os.path.join(self.out, "sources", "cheer.wav")
        os.makedirs(os.path.dirname(inside))
        with open(inside, "wb") as fh:
            fh.write(b"RIFF")
        link = os.path.join(self.src, "link.wav")
        os.symlink(self.file("real.wav"), link)
        hard = os.path.join(self.src, "hard.wav")
        os.link(self.file("two.wav"), hard)
        for f, why in ((inside, "outside output_dir"), (link, "symlink"), (hard, "one link")):
            with self.subTest(why=why):
                errs = sound_layers.errors(self.sound([{"id": "a", "file": f}]))
                self.assertTrue(any(why in e for e in errs), errs)

    def test_headless_mode_takes_files_only_from_folders_closed_to_the_skill_user(self):
        job = self.sound([{"id": "cheer", "file": self.file("cheer.wav")}])
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}):
            errs = sound_layers.errors(job)
        self.assertTrue(any("read-only folder the host staged" in e for e in errs), errs)
        with mock.patch.object(packs, "headless", return_value=True), mock.patch.object(packs, "trusted_input", return_value=True):
            self.assertTrue(any("needs its file's sha256" in e for e in sound_layers.errors(job)), "headless needs the host's pin")
            job["sound"]["effects"][0]["sha256"] = self.sha(job["sound"]["effects"][0]["file"])
            self.assertEqual(sound_layers.errors(job), [], "a folder passing trusted_input, and a pinned file")
            self.assertEqual(len(sound_layers.record(job)), 1)
            unpinned = sound_layers.entries(job)[0]
            unpinned["pin"] = None
            with self.assertRaises(sound_layers.SoundError) as e:
                sound_layers.source_sha(job, unpinned)
            self.assertIn("no sha256 pin", str(e.exception), "the use site refuses a missing pin too")


class TestPlanJsonPlacesAnEffectOnly(Base):
    def setUp(self):
        super().setUp()
        self.j = self.sound([{"id": "cheer", "file": self.file("cheer.wav")}])
        self.cuts = [0, 3, 5, 8]

    def test_an_effect_row_is_its_id_and_its_event(self):
        got = sound_layers.plan_effects({"cuts": self.cuts, "effects": [{"id": "cheer", "event": {"shot": 2, "after": 0.5}}]}, self.j)
        self.assertEqual(got, {"op-cheer": 3.5})
        self.assertEqual(sound_layers.plan_effects({"cuts": self.cuts}, self.job), {}, "a job with no effects needs no rows")

    def test_a_declared_effect_plan_json_does_not_place_is_a_problem(self):
        with self.assertRaises(ValueError) as e:
            sound_layers.plan_effects({"cuts": self.cuts}, self.j)
        self.assertIn("does not place 'cheer'", str(e.exception))
        H = os.path.join(self.out, "film")
        os.makedirs(H)
        with open(os.path.join(H, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": self.cuts}, fh)
        layers, probs = sound_layers.film_layers(self.j, H)
        self.assertEqual(layers, [])
        self.assertTrue(any("does not place 'cheer'" in x for x in probs), probs)

    def test_a_row_id_of_the_wrong_type_is_a_plan_problem_not_a_crash(self):
        for eid in ([], {}, 3):
            with self.subTest(eid=eid), self.assertRaises(ValueError):
                sound_layers.plan_effects({"cuts": self.cuts, "effects": [{"id": eid, "event": {"shot": 2, "after": 0.5}}]}, self.j)

    def test_a_file_a_level_or_an_effect_the_job_does_not_declare_is_refused(self):
        for row, why in (({"id": "cheer", "event": {"shot": 2, "after": 0.5}, "file": "/tmp/x.wav"}, "{id, event"),
                         ({"id": "cheer", "event": {"shot": 2, "after": 0.5}, "under_voice_db": 3}, "{id, event"),
                         ({"id": "boom", "event": {"shot": 2, "after": 0.5}}, "does not declare"),
                         ({"id": "cheer", "event": {"shot": 3, "after": 0.5}}, "shot")):
            with self.subTest(why=why), self.assertRaises(ValueError) as e:
                sound_layers.plan_effects({"cuts": self.cuts, "effects": [row]}, self.j)
            self.assertIn(why, str(e.exception))
        with self.assertRaises(ValueError):
            sound_layers.plan_effects({"cuts": self.cuts, "effects": [{"id": "cheer", "event": {"shot": 1, "after": 0}}] * 2}, self.j)


class TestFilmAudioAdmitsOnlyTheJobsLayers(unittest.TestCase):
    LAYER = {"id": "op-ambience", "kind": "ambience", "rel": "assets/sfx/op-ambience.wav"}
    TAG = ('<audio id="op-ambience" src="assets/sfx/op-ambience.wav" data-start="0" data-duration="5" data-track-index="20" '
           'data-volume="0.2"></audio>')

    def setUp(self):
        self.page = read("templates/index.template.html").replace("__DUR__", "8").replace(BGM, BGM + self.TAG)
        self.assertIn(BGM, self.page)

    def probs(self, page, layers):
        return house_sounds.film_audio_layers(page, 8, [], [], layers)

    def test_a_declared_layer_is_admitted_and_an_undeclared_one_fails(self):
        imp, placed, probs = self.probs(self.page, [self.LAYER])
        self.assertEqual((imp, [a["id"] for a in placed], probs), ([], ["op-ambience"], []))
        self.assertTrue(any("declares no such layer" in p for p in self.probs(self.page, [])[2]))
        self.assertEqual(house_sounds.film_audio_problems(self.page, 8) != [], True, "film_audio_problems admits no layer")

    def test_a_missing_moved_or_changed_layer_element_fails(self):
        base = read("templates/index.template.html").replace("__DUR__", "8")
        self.assertTrue(any("is not on the page" in p for p in self.probs(base, [self.LAYER])[2]))
        for change in (self.TAG.replace("op-ambience.wav", "op-ambience.mp3"), self.TAG.replace('data-volume="0.2"', 'data-volume="1.5"'),
                       self.TAG.replace('data-track-index="20"', 'data-track-index="11"'), self.TAG.replace("></audio>", " loop></audio>"),
                       self.TAG.replace('data-duration="5"', 'data-duration="9"'), self.TAG + self.TAG):
            with self.subTest(change=change):
                page = base.replace(BGM, BGM + change)
                self.assertTrue(self.probs(page, [self.LAYER])[2])

    def test_an_op_src_cannot_pass_as_an_impact_sound(self):
        hit = self.TAG.replace('id="op-ambience"', 'id="el-hit"').replace('data-duration="5"', 'data-duration="1"')
        base = read("templates/index.template.html").replace("__DUR__", "8").replace(BGM, BGM + hit)
        self.assertTrue(house_sounds.film_audio_problems(base, 8, [0.5]))


if __name__ == "__main__":
    unittest.main()
