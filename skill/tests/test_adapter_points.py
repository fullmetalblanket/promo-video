"""The extension points the base offers a pack (plan Interfaces): job keys follow the adapters that claim them, the
defaults are laid base, pack, story, job, the runner maps a run's files to an adapter's declared names, there is a publish
step only for a brand with a publisher and is the host's to run, a pack voice provider in headless mode is the host's
too, and the fetch helper's extras keep to the declared hosts (standard library only)."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import adapter_io  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402
import run_adapter  # noqa: E402
from root_owned_skill import fake_lstat  # noqa: E402
from test_run_adapter import AdapterPack, ENTRY, write  # noqa: E402
from test_stories import TwoStoryPack  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
RUN_ADAPTER = os.path.join(SKILL, "scripts", "run_adapter.py")


def example_job(tmp):
    """The base's example job (the plain pack) with its folders under tmp, and the model_family it leaves to fill in."""
    with open(os.path.join(SKILL, "references", "job.example.json"), encoding="utf-8") as fh:
        job = json.load(fh)
    job["project_root"], job["output_dir"] = projects.job_project(tmp, "project"), os.path.join(tmp, "out")
    job["model_family"] = {"name": "test-family", "top": "test-top-model", "tweak": "test-tweak-model"}
    return job


def default_brand_job(tmp, **extra):
    """A job of the default brand pack with a demo and a page, as a host's job file names them."""
    job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": projects.job_project(tmp, "project"), "output_dir": os.path.join(tmp, "out"),
           "title": "Acme Expo Promo", "page": {"name": "acme"}}
    job.update(extra)
    return job


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-points-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write_job(self, job):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(job, fh)
        return p


class TestJobKeysFollowTheirAdapters(Tmp):
    def test_the_example_job_validates_and_a_key_no_one_claims_is_refused(self):
        job = example_job(self.tmp)
        self.assertEqual(promo.validate(job), [])
        for key, value, word in (("demo", {"slug": "acme-demo"}, "demo.slug"), ("page", {"name": "acme"}, "page.name"),
                                 ("credentials", {"gcloud_account": "x@sa.example.invalid"}, "credentials.gcloud_account"),
                                 ("publish", {"bucket": "a-bucket"}, "publish.bucket"), ("anything_else", 1, "anything_else")):
            with self.subTest(key=key):
                errs = promo.validate(dict(job, **{key: value}))
                self.assertTrue([e for e in errs if e.startswith(f"{word} is not a job key")], errs)

    def test_the_bases_own_sub_keys_stay_the_bases(self):
        job = dict(example_job(self.tmp), publish={"enabled": False, "encode_root": os.path.join(self.tmp, "web")},
                   credentials={"gemini_env": "env"}, sources={"folders": [], "website": "https://example.com/"})
        self.assertEqual(promo.validate(job), [])


    def test_the_load_check_refuses_an_unclaimed_key(self):
        jp = self.write_job(dict(example_job(self.tmp), page={"name": "acme"}))
        r = subprocess.run([sys.executable, PROMO, "next", jp], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("page.name is not a job key", r.stderr)


class TestTheDefaultsOrder(TwoStoryPack):
    """Base, then the pack's defaults.json, then the active story's defaults, then the job."""

    def setUp(self):
        super().setUp()
        write(os.path.join(self.packs, "plain", "defaults.json"),
              {"_about": "a note", "length_s": {"min": 30, "max": 35}, "voice": {"voice": "PackVoice"}, "holds_s": {"screen": 2.5}})

    def test_each_layer_wins_over_the_one_before(self):
        base = promo.load_json(promo.DEFAULTS)
        d = promo.job_defaults({})
        self.assertEqual(d["length_s"], {"min": 30, "max": 35}, "the pack over the base")
        self.assertEqual(d["voice"]["voice"], "PackVoice")
        self.assertEqual(d["voice"]["provider"], base["voice"]["provider"], "one level deep: the base's other voice keys stay")
        self.assertEqual(d["holds_s"]["end_card"], base["holds_s"]["end_card"])
        self.assertNotIn("_about", d)
        with self.data(long_form=True):
            self.assertEqual(promo.job_defaults({})["length_s"], {"min": 40, "max": 50}, "the active story over the pack")
            self.assertEqual(promo.job_view({"length_s": {"min": 20, "max": 25}})["length_s"], {"min": 20, "max": 25},
                             "the job over all three")

    def test_a_defaults_key_no_one_claims_is_refused(self):
        write(os.path.join(self.packs, "plain", "defaults.json"), {"page": {"access": "password"}})
        with self.assertRaises(packs.PackError) as cm:
            packs.load_brand({})
        self.assertIn("page", str(cm.exception))
        write(os.path.join(self.packs, "plain", "defaults.json"), {"length_s": 5})
        with self.assertRaises(packs.PackError):
            packs.load_brand({})


class TestThePlainPackPlansAFullRun(Tmp):
    def test_no_source_adapter_no_fetch_command_and_no_publish_step(self):
        job = example_job(self.tmp)
        b = packs.load_brand(job)
        self.assertEqual((packs.adapters(b), packs.source_adapters(job, b), packs.publisher(b)), ([], [], None))
        jp = self.write_job(job)
        r = subprocess.run([sys.executable, PROMO, "dry-run", jp, "--skip-sources"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(os.path.join(job["output_dir"], "plan.json"), encoding="utf-8") as fh:
            steps = json.load(fh)["steps"]
        self.assertEqual([s["step"] for s in steps][-2:], ["render", "encode"])
        self.assertEqual(next(s for s in steps if s.get("part") == "fetch")["commands"], [])
        self.assertFalse([s for s in steps if s.get("runner")])


class TestTheRunnerMapsTheRunsFiles(AdapterPack):
    MAPPER = '''import json, sys
sys.path.insert(0, %r)
import adapter_io
a = adapter_io.args(extra=lambda ap: ap.add_argument("--voice"))
text = adapter_io.read(a, "script.txt").decode()
adapter_io.write(a, "take.wav", ("take of " + text + " in " + str(a.voice)).encode())
adapter_io.write_json(a, "usage.json", {"kind": "tts", "characters": len(text)})
''' % os.path.join(SKILL, "scripts")

    def setUp(self):
        super().setUp()
        entry = dict(ENTRY, id="mapper", kind="voice", script="adapters/mapper.py", env=[], reads=["job.json", "script.txt"],
                     writes=["take.wav", "usage.json"], hosts=[])
        self.manifest(adapters=[ENTRY, entry])
        write(os.path.join(self.packs, "example", "adapters", "mapper.py"), self.MAPPER)
        self.film = os.path.join(self.out, "videos", "f")
        write(os.path.join(self.film, "voice-work", "script.txt"), "Hello there.")

    def run_mapper(self, *extra):
        return run_adapter.main(["--job", self.job_path, "--adapter", "mapper",
                                 "--from", f"script.txt={os.path.join(self.film, 'voice-work', 'script.txt')}",
                                 "--to", f"take.wav={os.path.join(self.film, 'voice-work', 'take1.wav')}",
                                 "--append", f"usage.json={os.path.join(self.film, 'usage.jsonl')}", *extra])

    def test_from_to_and_append_map_the_runs_files_to_the_declared_names(self):
        self.assertEqual(self.run_mapper("--", "--voice", "Algieba"), 0)
        with open(os.path.join(self.film, "voice-work", "take1.wav"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "take of Hello there. in Algieba")
        self.assertEqual(self.run_mapper("--", "--voice", "Charon"), 0)
        with open(os.path.join(self.film, "usage.jsonl"), encoding="utf-8") as fh:
            rows = [json.loads(x) for x in fh.read().splitlines()]
        self.assertEqual(rows, [{"kind": "tts", "characters": 12}] * 2)

    def test_undeclared_names_and_paths_beyond_the_run_are_refused(self):
        for argv in (["--from", f"other.txt={self.film}/x.txt"], ["--to", f"secret.txt={self.film}/x"],
                     ["--from", f"script.txt={self.tmp}/outside.txt"], ["--to", "take.wav=relative/path.wav"]):
            with self.subTest(argv=argv), self.assertRaises(SystemExit):
                run_adapter.main(["--job", self.job_path, "--adapter", "mapper", *argv])

    def test_adapter_flags_are_plain_words(self):
        for extra in (["--voice", "Algieba; rm -rf /"], ["voice"], ["--Voice", "x"], ["--voice", "--x", "$(id)"]):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                self.run_mapper("--", *extra)
        self.assertEqual(run_adapter.adapter_flags(["--skip-upload", "--voice", "Algieba"]), ["--skip-upload", "--voice", "Algieba"])

    def test_headless_mode_takes_no_mapping_the_host_does_it(self):
        in_dir, out_dir = os.path.join(self.tmp, "run", "in"), os.path.join(self.tmp, "run", "out")
        os.makedirs(out_dir)
        write(os.path.join(in_dir, "job.json"), {"output_dir": self.out})
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), self.assertRaises(SystemExit) as cm:
            run_adapter.main(["--job", os.path.join(in_dir, "job.json"), "--adapter", "mapper", "--in", in_dir, "--out", out_dir,
                              "--from", f"script.txt={self.film}/voice-work/script.txt"])
        self.assertIn("no --from, --to or --append", str(cm.exception.code))

    def test_headless_mode_refuses_a_pack_inside_the_output_folder(self):
        in_dir, out_dir = os.path.join(self.tmp, "run", "in"), os.path.join(self.tmp, "run", "out")
        os.makedirs(out_dir)
        write(os.path.join(in_dir, "job.json"), {"pack": {"brand": "example"}, "output_dir": self.skill})
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), \
                mock.patch.object(packs.os, "lstat", fake_lstat(under=self.skill)), \
                mock.patch.object(packs.os, "getuid", lambda: 10004), \
                mock.patch.object(packs, "_ancestor_problem", lambda p: None), self.assertRaises(SystemExit) as cm:
            run_adapter.main(["--job", os.path.join(in_dir, "job.json"), "--adapter", "env-dump", "--in", in_dir,
                              "--out", out_dir])
        self.assertIn("the pack lies under", str(cm.exception.code))


class TestTheFetchHelpersExtras(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-fetch-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        spec = {"id": "t", "reads": [], "writes": [], "hosts": ["example.com/api"]}
        self.a = adapter_io.args(["--in", self.tmp, "--out", self.tmp, "--spec", json.dumps(spec)])

    def test_also_adds_prefixes_on_a_declared_host_and_never_a_host(self):
        hosts = adapter_io.fetch_hosts(self.a, ["example.com/other/", "evil.example/api", "example.com", "example.com/a/../b"])
        self.assertEqual(hosts, ["example.com/api", "example.com/other"])
        self.assertTrue(adapter_io.allowed_url(hosts, "https://example.com/other/x.png"))
        self.assertFalse(adapter_io.allowed_url(hosts, "https://evil.example/api/x.png"))
        with self.assertRaises(SystemExit):
            adapter_io.fetch(self.a, "https://example.com/elsewhere/x", also=["evil.example/elsewhere"])

    def test_no_redirects_refuses_any_redirect(self):
        h = adapter_io._NoRedirects()
        req = adapter_io.urllib.request.Request("https://example.com/api/a")
        with self.assertRaises(adapter_io.urllib.error.HTTPError):
            h.redirect_request(req, None, 302, "Found", {}, "https://example.com/api/b")


class TestARunnerVoiceRequestNeedsItsSpec(unittest.TestCase):
    def test_the_spec_tells_an_adapter_whether_it_runs_headless(self):
        a = adapter_io.args(["--in", "/x", "--out", "/y", "--spec", json.dumps({"id": "t", "reads": [], "writes": [], "hosts": [],
                                                                                    "headless": True})])
        self.assertTrue(a.headless)
        a = adapter_io.args(["--in", "/x", "--out", "/y", "--spec", json.dumps({"id": "t", "reads": [], "writes": [], "hosts": []})])
        self.assertFalse(a.headless)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            adapter_io.args(["--in", "/x", "--out", "/y", "--spec", "{}"])


if __name__ == "__main__":
    unittest.main()
