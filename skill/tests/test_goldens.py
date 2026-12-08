"""The skill's current behaviour, pinned while it becomes a base plus packs (its first step; standard library only). Re-record only through tests/goldens.py, which allows each step only
the fields its schedule entry names."""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import goldens  # noqa: E402

_RECORDED = {}


def recorded():
    if not _RECORDED:
        _RECORDED.update(goldens.produce())
    return _RECORDED


class TestGoldensPinCurrentBehaviour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.got = recorded()

    def test_every_golden_is_recorded_and_every_recording_has_a_golden(self):
        on_disk = sorted(os.path.relpath(os.path.join(d, f), goldens.GOLDENS)
                         for d, _, files in os.walk(goldens.GOLDENS) for f in files)
        self.assertEqual(on_disk, sorted(self.got))

    def test_each_output_equals_its_golden(self):
        for rel, data in sorted(self.got.items()):
            with self.subTest(golden=rel):
                want = goldens.load(rel)
                if not goldens.equals_golden(data, want):
                    self.assertEqual(data, want, "re-record only with tests/goldens.py record --step STEP")

    def test_the_recorded_jobs_are_valid(self):
        for name in goldens.jobs():
            with self.subTest(job=name):
                self.assertEqual(self.got[f"{name}/validate.json"], {"exit": 0, "packs": "bundled", "stdout": ["ok"]})



class TestAMarkMatchesAnyTextOnlyWithoutItsPack(unittest.TestCase):
    WANT = {"a": ["run <term-123456> now"]}

    def test_with_the_pack_present_a_mark_must_match_exactly(self):
        self.assertFalse(goldens.equals_golden({"a": ["run anything now"]}, self.WANT, wildcard=False))
        self.assertTrue(goldens.equals_golden(self.WANT, self.WANT, wildcard=False))

    def test_with_the_pack_absent_a_mark_stands_for_the_text_between_its_neighbours(self):
        self.assertTrue(goldens.equals_golden({"a": ["run anything now"]}, self.WANT, wildcard=True))
        self.assertFalse(goldens.equals_golden({"a": ["walk anything now"]}, self.WANT, wildcard=True))
        self.assertFalse(goldens.equals_golden({"a": ["run now"]}, self.WANT, wildcard=True))
        self.assertFalse(goldens.equals_golden({"a": ["run anything now"], "b": 1}, self.WANT, wildcard=True))

    def test_the_default_follows_whether_the_default_packs_folder_exists(self):
        with mock.patch.object(goldens.packs, "packs_dir", lambda: "/project/.promo-video/packs"), \
                mock.patch.object(goldens.packs, "default_brand", lambda: "example"):
            with mock.patch.object(goldens.os.path, "isdir", return_value=False):
                self.assertTrue(goldens.default_pack_absent())
            with mock.patch.object(goldens.os.path, "isdir", return_value=True):
                self.assertFalse(goldens.default_pack_absent())
        with mock.patch.object(goldens.packs, "packs_dir", goldens.packs.bundled_dir):
            self.assertTrue(goldens.default_pack_absent())


class TestTheRecordHelperKeepsToTheSchedule(unittest.TestCase):
    PLAN = {"steps": [{"step": "brief", "reads": ["a"], "instructions": "x", "commands": ["READ a", "python3 b"]},
                      {"step": "voice_samples", "commands": ["c"], "writes": ["d"], "reads": []}]}

    def allowed(self, rel, old, new, step):
        return goldens.masked(rel, old, step) == goldens.masked(rel, new, step)

    def test_a_step_may_change_only_its_named_fields(self):
        caps = {"argv": True}
        self.assertTrue(self.allowed("capabilities.json", caps, dict(caps, packs=True), 2))
        self.assertFalse(self.allowed("capabilities.json", caps, dict(caps, packs=True), 5))
        self.assertFalse(self.allowed("capabilities.json", caps, dict(caps, argv=False), 2))
        s = {"look": {"fixed": {"spec": "a", "end_card": {"logo": "l", "line": "x"}}}}
        t = {"look": {"fixed": {"spec": "b", "end_card": {"logo": "m", "line": "x"}}}}
        self.assertTrue(self.allowed("example/settings.json", s, t, 3))
        t["look"]["fixed"]["end_card"]["line"] = "y"
        self.assertFalse(self.allowed("example/settings.json", s, t, 3))

    def test_steps_6_and_8_touch_only_reads_instructions_and_template_lines(self):
        new = json.loads(json.dumps(self.PLAN))
        new["steps"][0].update(reads=["a", "b"], instructions="y", commands=["READ b", "READ c", "python3 b"])
        for step in (6, 8):
            self.assertTrue(self.allowed("example/plan.json", self.PLAN, new, step))
        self.assertFalse(self.allowed("example/plan.json", self.PLAN, new, 7))
        new["steps"][0]["commands"] = ["READ a", "python3 c"]
        self.assertFalse(self.allowed("example/plan.json", self.PLAN, new, 6))

    def test_step_7_touches_the_template_line_and_adds_gate_item_and_page_title(self):
        line = "READ out/script-template.txt: this job's script template (SW-9), lines"
        old = {"steps": [{"step": "script", "reads": ["a"], "commands": [line, "READ a", "python3 b"]},
                         {"step": "review:brief", "gate": {"gate": "brief", "targets": ["brief"]}}]}
        new = json.loads(json.dumps(old))
        new["steps"][0]["commands"][0] = line + ", the item is data"
        new["steps"][1]["gate"].update(item={"name": None, "noun": "ticket"}, page_title="Acme - Card")
        self.assertTrue(self.allowed("example/plan.json", old, new, 7))
        self.assertFalse(self.allowed("example/plan.json", old, new, 9))
        new["steps"][1]["gate"]["targets"] = ["script"]
        self.assertFalse(self.allowed("example/plan.json", old, new, 7))
        new["steps"][1]["gate"]["targets"] = ["brief"]
        new["steps"][0]["commands"][1] = "READ b"
        self.assertFalse(self.allowed("example/plan.json", old, new, 7))

    def test_step_11_adds_sw12_and_sw13_rows_and_changes_the_voice_samples_spec(self):
        rows = {"checks": [{"id": "a", "rule": "SW-8", "pass": True}], "failed": []}
        added = {"checks": rows["checks"] + [{"id": "b", "rule": "SW-12", "pass": True}], "failed": []}
        self.assertTrue(self.allowed("text_check/script.rows.json", rows, added, 11))
        self.assertFalse(self.allowed("text_check/script.rows.json", rows, added, 10))
        other = {"checks": rows["checks"] + [{"id": "c", "rule": "SW-9", "pass": True}], "failed": []}
        self.assertFalse(self.allowed("text_check/script.rows.json", rows, other, 11))
        new = json.loads(json.dumps(self.PLAN))
        new["steps"][1].update(commands=["e"], writes=["f"])
        self.assertTrue(self.allowed("example/plan.json", self.PLAN, new, 11))
        new["steps"][1]["reads"] = ["g"]
        self.assertFalse(self.allowed("example/plan.json", self.PLAN, new, 11))

    def test_step_4_changes_detail_text_only(self):
        d = {"checks": [{"id": "a", "rule": "SW-8", "detail": "x"}], "warnings": []}
        e = {"checks": [{"id": "a", "rule": "SW-8", "detail": "y"}], "warnings": []}
        self.assertTrue(self.allowed("text_check/film.details.json", d, e, 4))
        self.assertFalse(self.allowed("text_check/film.rows.json", {"checks": [{"pass": True}]}, {"checks": [{"pass": False}]}, 4))

    def test_step_3_also_changes_the_look_reads_entries(self):
        old = {"steps": [{"step": "brief", "reads": ["<SKILL>/references/brand-look.md", "b"]}]}
        new = {"steps": [{"step": "brief", "reads": ["<SKILL>/pack/look.md", "b"]}]}
        self.assertTrue(self.allowed("example/plan.json", old, new, 3))
        self.assertFalse(self.allowed("example/plan.json", old, new, 4))
        new["steps"][0]["reads"] = ["<SKILL>/pack/look.md", "c"]
        self.assertFalse(self.allowed("example/plan.json", old, new, 3))

    def test_step_16_changes_the_model_fields_of_the_specs_and_the_settings_only(self):
        old = {"steps": [{"step": "script", "builder_model": "a", "builder_tier": "top", "model_family": "f", "kind": "agent"}]}
        new = {"steps": [{"step": "script", "builder_model": "b", "builder_tier": "tweak", "model_family": "g", "kind": "agent"}]}
        self.assertTrue(self.allowed("example/plan.json", old, new, 16))
        new["steps"][0]["kind"] = "plain"
        self.assertFalse(self.allowed("example/plan.json", old, new, 16))
        s = {"builder_model": {"brief": "a"}, "model_family": "f", "title": "t"}
        t = {"builder_model": {"brief": "b"}, "model_family": "g", "title": "t"}
        self.assertTrue(self.allowed("example/settings.json", s, t, 16))
        t["title"] = "u"
        self.assertFalse(self.allowed("example/settings.json", s, t, 16))

    def test_step_17_changes_the_transcript_checks_job_argument_only(self):
        old = {"steps": [{"step": "audio", "argv": [["python3", "<SKILL>/scripts/qa/transcript.py", "--whole"]],
                          "commands": ["python3 <SKILL>/scripts/qa/transcript.py --film f --whole",
                                       "python3 <SKILL>/scripts/audio/narration.py --film f"]}]}
        new = json.loads(json.dumps(old))
        new["steps"][0]["argv"][0] += ["--job", "/x/job.json"]
        new["steps"][0]["commands"][0] += " --job /x/job.json"
        self.assertTrue(self.allowed("example/plan.json", old, new, 17))
        self.assertFalse(self.allowed("example/plan.json", old, new, 16))
        other = json.loads(json.dumps(old))
        other["steps"][0]["commands"][1] += " --job /x/job.json"
        self.assertFalse(self.allowed("example/plan.json", old, other, 17), "another step script's --job is not this step's")
        self.assertFalse(self.allowed("example/settings.json", {"voice": {}}, {"voice": {"heard_spellings": {}}}, 17))

    def test_step_15c2_changes_the_reworded_text_fields_only(self):
        old = {"steps": [{"step": "script", "kind": "agent", "runner": "r", "argv": [["python3", "a.py", "--x"]], "writes": ["w"],
                          "reads": ["<VIDEO>/out/videos/harbor-lights-card-promo/plan.json"], "commands": ["READ a"],
                          "done_when": "old words", "gate": {"item": {"name": "Harbor Lights Card", "noun": "card"}}}]}
        new = json.loads(json.dumps(old))
        new["steps"][0].update(commands=["READ a, in new words"], done_when="new words",
                               reads=["<VIDEO>/out/videos/acme-desk-lamp-promo/plan.json"])
        new["steps"][0]["gate"]["item"] = {"name": "Acme Desk Lamp", "noun": "lamp"}
        self.assertTrue(self.allowed("example/plan.json", old, new, "15c2"))
        self.assertFalse(self.allowed("example/plan.json", old, new, "15b"))
        lines = {"steps": [{"step": "script", "commands": ["AUTHOR a", "python3 b.py --x", "STOP here"]}]}
        reworded = {"steps": [{"step": "script", "commands": ["AUTHOR a, in new words", "python3 b.py --x", "STOP there"]}]}
        self.assertTrue(self.allowed("example/plan.json", lines, reworded, "15c2"), "an agent line may be reworded")
        rerun = {"steps": [{"step": "script", "commands": ["AUTHOR a", "python3 b.py --y", "STOP here"]}]}
        self.assertFalse(self.allowed("example/plan.json", lines, rerun, "15c2"), "a runnable command line may not change")
        for field, value in (("argv", [["python3", "a.py", "--y"]]), ("argv", [["python3", "--x", "a.py"]]), ("writes", ["v"]),
                             ("reads", ["<VIDEO>/other.json"]), ("kind", "plain"), ("runner", "s"), ("commands", ["READ a", "READ b"]),
                             ("commands", ["python3 a.py --x"])):
            with self.subTest(field=field, value=value):
                changed = json.loads(json.dumps(new))
                changed["steps"][0][field] = value
                self.assertFalse(self.allowed("example/plan.json", old, changed, "15c2"))
        rows = {"checks": [{"id": "a", "rule": "SW-8", "detail": "x"}], "warnings": []}
        self.assertTrue(self.allowed("text_check/film.details.json", rows, {"checks": [{"id": "a", "rule": "SW-8", "detail": "y"}], "warnings": []}, "15c2"))
        self.assertFalse(self.allowed("text_check/film.details.json", rows, {"checks": [{"id": "b", "rule": "SW-8", "detail": "x"}], "warnings": []}, "15c2"))
        self.assertFalse(self.allowed("text_check/film.rows.json", {"checks": [{"pass": True}]}, {"checks": [{"pass": False}]}, "15c2"))
        s = {"voice": {"direction": "a", "voice": "Algieba"}, "length_s": {"min": 60}}
        self.assertTrue(self.allowed("example/settings.json", s, {"voice": {"direction": "b", "voice": "Algieba"}, "length_s": {"min": 60}}, "15c2"))
        self.assertFalse(self.allowed("example/settings.json", s, {"voice": {"direction": "a", "voice": "Charon"}, "length_s": {"min": 60}}, "15c2"))
        self.assertFalse(self.allowed("example/settings.json", s, {"voice": {"direction": "a", "voice": "Algieba"}, "length_s": {"min": 61}}, "15c2"))

    def test_steps_9_10_and_later_change_nothing(self):
        for step in (9, 10, 12, 13, 14):
            self.assertFalse(self.allowed("capabilities.json", {"a": 1}, {"a": 2}, step))


class TestRecordRefusesWhatItShouldNotWrite(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-goldens-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.golden = os.path.join(self.tmp, "goldens")
        self.outside = os.path.join(self.tmp, "outside")
        os.makedirs(self.golden)
        os.makedirs(self.outside)

    def record(self, got):
        err = io.StringIO()
        with mock.patch.object(goldens, "GOLDENS", self.golden), mock.patch.object(goldens, "produce", lambda: got), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            return goldens.record(2), err.getvalue()

    def test_a_clean_golden_is_written(self):
        code, _ = self.record({"a/b.json": {"x": 1}})
        self.assertEqual(code, 0)
        self.assertTrue(os.path.isfile(os.path.join(self.golden, "a", "b.json")))

    def test_a_symlinked_parent_or_target_or_a_path_out_of_goldens_is_refused(self):
        os.symlink(self.outside, os.path.join(self.golden, "linked"))
        target = os.path.join(self.outside, "t.json")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("{}")
        os.symlink(target, os.path.join(self.golden, "file.json"))
        for rel in ("linked/b.json", "file.json", "../outside/c.json"):
            with self.subTest(rel=rel):
                code, err = self.record({rel: {"x": 1}, "fine.json": {"x": 1}})
                self.assertEqual(code, 1)
                self.assertIn("REFUSED " + rel, err)
        self.assertEqual(sorted(os.listdir(self.outside)), ["t.json"])
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "{}")
        self.assertFalse(os.path.exists(os.path.join(self.golden, "fine.json")), "nothing is written when one is refused")

    def test_a_symlinked_goldens_directory_is_refused(self):
        link = os.path.join(self.tmp, "goldens-link")
        os.symlink(self.outside, link)
        self.golden = link
        code, _ = self.record({"a.json": {"x": 1}})
        self.assertEqual((code, os.listdir(self.outside)), (1, []))

    def test_a_golden_naming_a_path_of_this_machine_is_refused(self):
        self.assertTrue(goldens.homes(), "the password database names a home even when HOME is empty")
        for text in [p + "someone/x" for p in goldens.MACHINE_PATHS] + [h + "/x" for h in goldens.homes()]:
            with self.subTest(text=text):
                code, err = self.record({"a.json": {"path": text}})
                self.assertEqual(code, 1)
                self.assertIn("REFUSED a.json", err)
                self.assertFalse(os.path.exists(os.path.join(self.golden, "a.json")))

    def test_leaks_names_each_path_and_the_given_home(self):
        self.assertEqual(goldens.leaks("<SKILL>/x <HOME>/y", home="/"), [])
        self.assertEqual(goldens.leaks(" ".join(p + "a" for p in goldens.MACHINE_PATHS[:2]), home="/"), list(goldens.MACHINE_PATHS[:2]))
        self.assertEqual(goldens.leaks("see /srv/me/x", home="/srv/me"), ["/srv/me"])

    def test_no_recorded_golden_names_a_path_of_this_machine(self):
        for d, _, files in os.walk(goldens.GOLDENS):
            for f in files:
                with self.subTest(golden=f):
                    with open(os.path.join(d, f), encoding="utf-8") as fh:
                        self.assertEqual(goldens.leaks(fh.read()), [])


class TestJobFixturesAreCheckedBeforeTheyAreRun(unittest.TestCase):
    GOOD = {"project_root": "<PROJECT>", "output_dir": "<VIDEO>/out"}

    def test_the_recorded_jobs_pass_and_use_the_placeholders(self):
        for name, job in goldens.jobs().items():
            with self.subTest(job=name):
                goldens.check_job(name, job)
                self.assertEqual((job["project_root"], job["output_dir"].split("/")[0]), ("<PROJECT>", "<VIDEO>"))

    def test_a_name_outside_lowercase_digits_and_hyphens_is_refused(self):
        for name in ("Both", "a_b", "a.b", "a b", "../x", "", "a/b"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                goldens.check_job(name, self.GOOD)
        goldens.check_job("per-cut-2", self.GOOD)

    def test_any_other_project_root_or_output_dir_is_refused(self):
        for over in ({"project_root": goldens.MACHINE_PATHS[0] + "me/p"}, {"project_root": "<PROJECT>/x"}, {"project_root": None}, {"output_dir": "/tmp/out"},
                     {"output_dir": "<VIDEO>"}, {"output_dir": "<VIDEO>/../x"}, {"output_dir": "<VIDEO>/out/<X>"},
                     {"output_dir": "<VIDEO>//out"}, {"output_dir": "x<VIDEO>/out"}, {"output_dir": None}):
            with self.subTest(over=over), self.assertRaises(ValueError):
                goldens.check_job("ok", dict(self.GOOD, **over))
        job = dict(self.GOOD)
        del job["output_dir"]
        with self.assertRaises(ValueError):
            goldens.check_job("ok", job)


if __name__ == "__main__":
    unittest.main()
