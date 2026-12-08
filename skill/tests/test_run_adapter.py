"""The runner for adapters (run_adapter.py in scripts/), the adapter helpers (scripts/adapter_io.py), pack.json adapter entries
and the export folder (standard library only)."""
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
sys.path.insert(0, os.path.join(SKILL, "scripts"))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import adapter_io  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402
import run_adapter  # noqa: E402
from root_owned_skill import fake_lstat  # noqa: E402

MANIFEST = {"schema": 1, "brand": {"name": "example", "written": "Example", "spoken": "Example", "archive_prefix": "example"},
            "item": {"default_noun": "card"}, "terms": ["Example Co"]}
ENTRY = {"id": "env-dump", "kind": "source", "script": "adapters/env_dump.py", "job_keys": ["demo.slug"],
         "env": ["EXAMPLE_SOURCE_KEY"], "reads": ["job.json"], "writes": ["env.json"], "hosts": ["example.com/api"],
         "credentialed": True}
# a test adapter: writes the environment it was started with, its working folder and what it read
ENV_DUMP = '''import json, os, sys
sys.path.insert(0, %r)
import adapter_io
a = adapter_io.args()
job = adapter_io.read_json(a, "job.json")
try:
    with open(f"/proc/{os.getppid()}/environ", "rb") as fh:
        parent = fh.read().decode("utf-8", "replace")
except FileNotFoundError:
    parent = None
except OSError as e:
    parent = f"unreadable: {e.errno}"
adapter_io.write_json(a, "env.json", {"env": dict(os.environ), "cwd": os.getcwd(), "slug": job["demo"]["slug"],
                                       "plan": a.plan, "parent_environ": parent})
''' % os.path.join(SKILL, "scripts")


def write(path, data, mode=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))
    if mode is not None:
        os.chmod(path, mode)


class AdapterPack(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-adapter-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.skill = os.path.join(self.tmp, "skill")
        self.packs = os.path.join(self.skill, "packs")
        write(os.path.join(self.skill, "packs.json"), {"default_brand": "example"})
        write(os.path.join(self.packs, "example", "rules.md"), "# Example rules\n")
        self.manifest(adapters=[ENTRY])
        write(os.path.join(self.packs, "example", "adapters", "env_dump.py"), ENV_DUMP)
        os.makedirs(os.path.join(self.tmp, ".git"))  # a project, the one the skill sits in for headless mode
        for p in (mock.patch.object(packs, "packs_dir", lambda: self.packs), mock.patch.dict(packs._RUN, {"brand": None}),
                  mock.patch.object(packs, "skill_project", lambda: self.tmp)):
            p.start()
            self.addCleanup(p.stop)
        self.out = os.path.join(self.tmp, "out")
        self.job_path = os.path.join(self.tmp, "job.json")
        write(self.job_path, {"demo": {"slug": "acme-demo"}, "output_dir": self.out})

    def manifest(self, **extra):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, **extra))

    def run_main(self, *argv, env=None):
        with mock.patch.dict(os.environ, env or {}):
            return run_adapter.main(["--job", self.job_path, "--adapter", "env-dump", "--out", self.export, *argv])

    @property
    def export(self):
        return os.path.join(self.out, "sources", "db")

    def dumped(self):
        with open(os.path.join(self.export, "env.json"), encoding="utf-8") as fh:
            return json.load(fh)


class TestAdapterEntries(AdapterPack):
    def test_a_good_entry_loads(self):
        b = packs.load_brand({})
        self.assertEqual(packs.adapter(b, "env-dump")["env"], ["EXAMPLE_SOURCE_KEY"])
        self.assertEqual([a["id"] for a in packs.adapters(b, "source")], ["env-dump"])
        self.assertEqual(packs.adapters(b, "publisher"), [])

    def refused(self, entry, word):
        self.manifest(adapters=[entry])
        with self.assertRaises(packs.PackError) as cm:
            packs.load_brand({})
        self.assertIn(word, str(cm.exception))

    def test_a_reserved_variable_in_an_entry_is_refused_at_load(self):
        self.refused(dict(ENTRY, env=["PROMOSKILL_HEADLESS"]), "PROMOSKILL_")
        self.refused(dict(ENTRY, env=["PROMOSKILL_ANYTHING"]), "PROMOSKILL_")

    def test_bad_entries_are_refused(self):
        for entry, word in ((dict(ENTRY, kind="shell"), "kind"), (dict(ENTRY, script="../x.py"), "script"),
                            (dict(ENTRY, script="adapters/x.sh"), "script"), (dict(ENTRY, env=["lower"]), "env"),
                            (dict(ENTRY, env=["PATH"]), "every adapter gets"), (dict(ENTRY, reads=["../job.json"]), "reads"),
                            (dict(ENTRY, reads=["dir/"]), "reads names files"), (dict(ENTRY, hosts=["http://x.com"]), "hosts"),
                            (dict(ENTRY, credentialed="yes"), "credentialed"), ({"id": "x"}, "must be"),
                            (dict(ENTRY, id="Bad_Id"), "kebab")):
            with self.subTest(entry=entry):
                self.refused(entry, word)
        self.manifest(adapters=[ENTRY, ENTRY])
        with self.assertRaises(packs.PackError):
            packs.load_brand({})

    def test_an_unknown_adapter_is_refused(self):
        with self.assertRaises(packs.PackError):
            packs.adapter(packs.load_brand({}), "other")


class TestTheRunnerEnvironment(AdapterPack):
    def test_the_adapter_gets_the_fixed_list_plus_its_declared_names(self):
        caller = {"EXAMPLE_SOURCE_KEY": "test-declared-value", "OTHER_SECRET": "test-undeclared-secret",
                  "AWS_SECRET_ACCESS_KEY": "test-aws", "PYTHONPATH": "/nowhere", "LANG": "C.UTF-8"}
        self.assertEqual(self.run_main(env=caller), 0)
        env = self.dumped()["env"]
        allowed = set(packs.ADAPTER_BASE_ENV) | {"EXAMPLE_SOURCE_KEY"}
        self.assertLessEqual(set(env) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"}, allowed)
        self.assertEqual(env["EXAMPLE_SOURCE_KEY"], "test-declared-value")
        for k in ("OTHER_SECRET", "AWS_SECRET_ACCESS_KEY", "PYTHONPATH"):
            self.assertNotIn(k, env)

    def test_the_adapter_cannot_read_an_undeclared_name_from_the_runner(self):
        """The runner as its own process: the adapter (same user) reads /proc/<runner>/environ where there is one."""
        boot = ("import sys; sys.path.insert(0, sys.argv[1]); import packs, run_adapter; "
                "packs.packs_dir = lambda: sys.argv[2]; sys.exit(run_adapter.main(sys.argv[3:]))")
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": self.tmp, "OTHER_SECRET": "test-undeclared-secret",
               "EXAMPLE_SOURCE_KEY": "test-declared-value"}
        r = subprocess.run([sys.executable, "-I", "-c", boot, os.path.join(SKILL, "scripts"), self.packs, "--job", self.job_path,
                            "--adapter", "env-dump", "--out", self.export], env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = self.dumped()
        self.assertNotIn("OTHER_SECRET", d["env"])
        if d["parent_environ"] is not None:
            self.assertNotIn("test-undeclared-secret", d["parent_environ"])
            self.assertTrue(d["parent_environ"].startswith("unreadable"), "the runner is not dumpable on Linux")

    def test_the_runner_drops_undeclared_names_from_its_own_environment(self):
        with mock.patch.dict(os.environ, {"OTHER_SECRET": "test-undeclared-secret", "EXAMPLE_SOURCE_KEY": "v"}):
            with mock.patch.object(run_adapter.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0)):
                run_adapter.main(["--job", self.job_path, "--adapter", "env-dump", "--out", self.export])
            self.assertNotIn("OTHER_SECRET", os.environ)
            self.assertEqual(os.environ.get("EXAMPLE_SOURCE_KEY"), "v")

    def test_an_undeclared_variable_is_neither_passed_nor_an_error(self):
        self.assertEqual(self.run_main(env={"SOMETHING_ELSE": "x"}), 0)
        self.assertNotIn("SOMETHING_ELSE", self.dumped()["env"])

    def test_the_adapter_runs_in_a_fresh_folder_and_reads_its_staged_job(self):
        self.assertEqual(self.run_main("--plan"), 0)
        d = self.dumped()
        self.assertEqual(d["slug"], "acme-demo")
        self.assertTrue(d["plan"])
        self.assertFalse(os.path.exists(d["cwd"]), "the working folder is removed after the run")
        self.assertNotEqual(os.path.dirname(d["cwd"]), self.tmp)

    def test_an_unknown_reserved_variable_is_refused(self):
        with self.assertRaises(SystemExit) as cm:
            self.run_main(env={"PROMOSKILL_NOT_A_THING": "1"})
        self.assertIn("PROMOSKILL_NOT_A_THING", str(cm.exception.code))
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}):
            self.assertEqual(packs.unknown_reserved(), [])


class TestTheRunnerInHeadlessMode(AdapterPack):
    def setUp(self):
        super().setUp()
        self.in_dir = os.path.join(self.tmp, "run", "in")
        self.out_dir = os.path.join(self.tmp, "run", "out")
        os.makedirs(self.out_dir)
        write(os.path.join(self.in_dir, "job.json"), {"pack": {"brand": "example"}, "demo": {"slug": "acme-demo"}, "output_dir": self.out})

    def headless(self, *argv, lstat=None, job=None):
        env = {"PROMOSKILL_HEADLESS": "1"}
        args = ["--job", job or os.path.join(self.in_dir, "job.json"), "--adapter", "env-dump", "--in", self.in_dir,
                "--out", self.out_dir, *argv]
        with mock.patch.dict(os.environ, env), mock.patch.object(packs.os, "lstat", lstat or fake_lstat(under=self.skill)), \
                mock.patch.object(packs.os, "getuid", lambda: 10004):
            return run_adapter.main(args)

    def refused(self, word, **kw):
        with self.assertRaises(SystemExit) as cm:
            self.headless(**kw)
        self.assertIn(word, str(cm.exception.code))
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, "env.json")), "the adapter never ran")

    def test_a_trusted_pack_runs_with_only_its_declared_environment(self):
        caller = {"EXAMPLE_SOURCE_KEY": "test-declared-value", "OTHER_SECRET": "test-undeclared-secret",
                  "PYTHONPATH": "/nowhere", "TMPDIR": self.tmp}
        with mock.patch.object(packs, "_ancestor_problem", lambda p: None), mock.patch.dict(os.environ, caller):
            self.assertEqual(self.headless(), 0)
        with open(os.path.join(self.out_dir, "env.json"), encoding="utf-8") as fh:
            dumped = json.load(fh)
        self.assertEqual(dumped["slug"], "acme-demo")
        env = dumped["env"]
        self.assertLessEqual(set(env) - {"__CF_USER_TEXT_ENCODING", "LC_CTYPE"}, set(packs.ADAPTER_BASE_ENV) | {"EXAMPLE_SOURCE_KEY"})
        self.assertEqual(env["EXAMPLE_SOURCE_KEY"], "test-declared-value")
        for k in ("OTHER_SECRET", "PYTHONPATH", "PROMOSKILL_HEADLESS"):
            self.assertNotIn(k, env)

    def test_needs_in_and_the_staged_job(self):
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), self.assertRaises(SystemExit) as cm:
            run_adapter.main(["--job", self.job_path, "--adapter", "env-dump", "--out", self.out_dir])
        self.assertIn("needs --in", str(cm.exception.code))
        self.refused("<in>/job.json", job=self.job_path)

    def test_an_untrusted_pack_is_refused(self):
        script = os.path.join(self.packs, "example", "adapters", "env_dump.py")
        pack_json = os.path.join(self.packs, "example", "pack.json")
        other = os.path.join(self.packs, "example", "adapters", "helper.py")
        write(other, "")
        with mock.patch.object(packs, "_ancestor_problem", lambda p: None):
            for lstat in (fake_lstat({other: 10004}, under=self.skill), fake_lstat(modes={other: 0o666}, under=self.skill)):
                with self.subTest("another pack file the running user could change"):
                    self.refused("refusing to run pack code", lstat=lstat)
        with mock.patch.object(packs, "_ancestor_problem", lambda p: "/x is not a folder owned by root"):
            self.refused("refusing to run pack code")
        with mock.patch.object(packs, "_ancestor_problem", lambda p: None):
            for what, lstat in (("adapter belonging to the running user", fake_lstat({script: 10004}, under=self.skill)),
                                ("pack.json belonging to the running user", fake_lstat({pack_json: 10004}, under=self.skill)),
                                ("adapter writable by the group", fake_lstat(modes={script: 0o664}, under=self.skill)),
                                ("pack folder writable by others", fake_lstat(modes={os.path.join(self.packs, "example"): 0o757},
                                                                              under=self.skill))):
                with self.subTest(what):
                    self.refused("run_adapter:", lstat=lstat)

    def test_a_symlinked_adapter_is_refused(self):
        script = os.path.join(self.packs, "example", "adapters", "env_dump.py")
        real = os.path.join(self.tmp, "elsewhere.py")
        shutil.move(script, real)
        os.symlink(real, script)
        with mock.patch.object(packs, "_ancestor_problem", lambda p: None):
            with self.assertRaises(SystemExit):
                self.headless()

    def test_a_pack_under_an_input_folder_is_refused(self):
        with mock.patch.object(packs, "_ancestor_problem", lambda p: None):
            for folder in (self.skill, self.packs):
                write(os.path.join(self.in_dir, "job.json"), {"pack": {"brand": "example"}, "demo": {"slug": "acme-demo"},
                                                              "output_dir": self.out, "sources": {"folders": [folder]}})
                with self.subTest(folder=folder):
                    self.refused("the pack lies under")


class TestAdapterIo(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-adapterio-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.in_dir, self.out_dir = os.path.join(self.tmp, "in"), os.path.join(self.tmp, "out")
        os.makedirs(self.in_dir)
        os.makedirs(self.out_dir)
        write(os.path.join(self.in_dir, "job.json"), "{}")
        write(os.path.join(self.in_dir, "secret.txt"), "x")
        spec = {"id": "t", "reads": ["job.json"], "writes": ["features.json", "takes/"], "hosts": ["example.com/api", "cdn.example.org"]}
        self.a = adapter_io.args(["--in", self.in_dir, "--out", self.out_dir, "--spec", json.dumps(spec)])

    def test_reads_and_writes_are_held_to_the_entry(self):
        self.assertEqual(adapter_io.read_json(self.a, "job.json"), {})
        with self.assertRaises(SystemExit):
            adapter_io.read(self.a, "secret.txt")
        adapter_io.write_json(self.a, "features.json", {"x": 1})
        adapter_io.write(self.a, "takes/one.wav", b"x")
        for name in ("other.json", "../escape.json", "takes/", "takes/../features.json", "/abs.json"):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                adapter_io.write(self.a, name, b"x")

    def test_a_write_replaces_a_planted_link_instead_of_writing_through_it(self):
        target = os.path.join(self.tmp, "victim.txt")
        write(target, "keep")
        os.symlink(target, os.path.join(self.out_dir, "features.json"))
        adapter_io.write(self.a, "features.json", "new")
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep")
        self.assertFalse(os.path.islink(os.path.join(self.out_dir, "features.json")))

    def test_the_fetch_helper_takes_only_declared_https_hosts_and_prefixes(self):
        hosts = self.a.spec["hosts"]
        for url in ("https://example.com/api", "https://example.com/api/x?y=1", "https://cdn.example.org/any/path",
                    "https://EXAMPLE.com/api/x"):
            with self.subTest(url=url):
                self.assertTrue(adapter_io.allowed_url(hosts, url))
        for url in ("http://example.com/api/x", "https://example.com/apix", "https://example.com/other",
                    "https://evil.example.com/api/x", "https://example.com.evil.net/api", "https://user:pw@example.com/api/x",
                    "https://example.com:8443/api/x", "https://example.com/api/../admin", "ftp://example.com/api",
                    "https://example.com/api/%2e%2e/admin", "file:///etc/passwd"):
            with self.subTest(url=url):
                self.assertFalse(adapter_io.allowed_url(hosts, url))
        for url in ("https://exam\tple.com/api/x", "https://example.com/api/x\r\nHost: evil.example.net",
                    "https://example.com/api/x y"):
            with self.subTest(url=url):
                self.assertFalse(adapter_io.allowed_url(hosts, url))
        with self.assertRaises(SystemExit):
            adapter_io.fetch(self.a, "http://example.com/api/x")
        with self.assertRaises(SystemExit):
            adapter_io.fetch(self.a, "https://other.example.net/")


class TestFetchRedirects(unittest.TestCase):
    """Every redirect the fetch helper meets is held to the declared hosts and https, as the first URL is."""

    def test_a_redirect_to_an_undeclared_host_or_plain_http_is_refused(self):
        h = adapter_io._Redirects(["example.com/api"])
        req = adapter_io.urllib.request.Request("https://example.com/api/a")
        for newurl in ("https://other.example.net/api/a", "http://example.com/api/a", "https://example.com/admin",
                       "https://example.com:8443/api/a"):
            with self.subTest(newurl=newurl), self.assertRaises(SystemExit):
                h.redirect_request(req, None, 302, "Found", {}, newurl)
        self.assertIsNotNone(h.redirect_request(req, None, 302, "Found", {}, "https://example.com/api/b"))

    def test_fetch_follows_no_redirect_off_the_declared_hosts(self):
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-redirect-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        a = adapter_io.args(["--in", tmp, "--out", tmp, "--spec", json.dumps({"id": "t", "reads": [], "writes": [],
                                                                               "hosts": ["example.com/api"]})])

        class Hop(adapter_io.urllib.request.BaseHandler):
            handler_order = 100

            def https_open(self, req):
                if req.full_url.startswith("https://example.com/api/start"):
                    import email.message
                    hdrs = email.message.Message()
                    hdrs["Location"] = target
                    r = adapter_io.urllib.response.addinfourl(io.BytesIO(b""), hdrs, req.full_url, 302)
                    r.msg = "Found"
                    return r
                raise AssertionError(f"fetched {req.full_url}")
        real = adapter_io.urllib.request.build_opener
        for target in ("https://other.example.net/x", "http://example.com/api/x"):
            with self.subTest(target=target):
                with mock.patch.object(adapter_io.urllib.request, "build_opener", lambda *hs: real(*hs, Hop())), \
                        self.assertRaises(SystemExit) as cm:
                    adapter_io.fetch(a, "https://example.com/api/start")
                self.assertIn("refusing a redirect", str(cm.exception.code))
        adapter_io.urllib.request.install_opener(None)


class TestExportDir(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-exportdir-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "out")
        self.export = os.path.join(self.tmp, "inputs", "export")
        write(os.path.join(self.export, "product.json"), "{}")

    def job(self, d):
        return {"sources": {"export_dir": d}}

    def test_the_named_folder_holds_the_files_directly(self):
        self.assertEqual(packs.export_dir({}, self.out), os.path.join(self.out, "sources", "db"))
        self.assertEqual(packs.export_dir(self.job(self.export), self.out), self.export)

    def test_a_folder_inside_output_dir_relative_missing_or_reached_through_a_link_is_refused(self):
        os.makedirs(os.path.join(self.out, "x"))
        os.symlink(self.export, os.path.join(self.tmp, "via-link"))
        for d in (os.path.join(self.out, "x"), self.out, self.tmp, "relative/x", os.path.join(self.tmp, "missing"),
                  os.path.join(self.tmp, "via-link")):
            with self.subTest(d=d), self.assertRaises(packs.PackError):
                packs.export_dir(self.job(d), self.out)

    def headless(self, lstat, uid=10002):
        return (mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "lstat", lstat),
                mock.patch.object(packs.os, "getuid", lambda: uid))

    def test_headless_mode_refuses_a_folder_the_running_user_owns_or_others_can_write(self):
        f = os.path.join(self.export, "product.json")
        for what, lstat in (("belonging to the running user", fake_lstat({self.export: 10002})),
                            ("a file belonging to the running user", fake_lstat({f: 10002})),
                            ("group-writable", fake_lstat(modes={self.export: 0o775})),
                            ("other-writable file", fake_lstat(modes={f: 0o646}))):
            a, b, c = self.headless(lstat)
            with self.subTest(what), a, b, c, self.assertRaises(packs.PackError):
                packs.export_dir(self.job(self.export), self.out)
        a, b, c = self.headless(fake_lstat())
        with a, b, c:
            self.assertEqual(packs.export_dir(self.job(self.export), self.out), self.export)


    def test_the_pin_hashes_every_file_and_features_follow_the_contract(self):
        job = self.job(self.export)
        write(os.path.join(self.export, "features.json"), {"readable": True, "features": [{"id": "polls", "enabled": False}]})
        pin = packs.export_pin(job, self.out)
        self.assertEqual(sorted(pin), ["features.json", "product.json"])
        self.assertEqual(packs.read_features(os.path.join(self.export, "features.json"), self.export),
                         {"readable": True, "features": {"polls": False}})
        for bad in ({"features": []}, {"readable": True, "features": [{"id": "pop.drops", "enabled": True}]},
                    {"readable": True, "features": [{"id": "x", "enabled": 1}]},
                    {"readable": True, "features": [{"id": "x", "enabled": True}, {"id": "x", "enabled": False}]}):
            write(os.path.join(self.export, "features.json"), bad)
            with self.subTest(bad=bad), self.assertRaises(packs.PackError):
                packs.read_features(os.path.join(self.export, "features.json"), self.export)
        write(os.path.join(self.export, "features.json"), {"readable": True, "features": []})
        job = dict(job, output_dir=self.out, page={"name": "acme"}, project_root=self.tmp)
        self.assertEqual(promo.fetched_export_pin(job), packs.export_pin(job, self.out))
        write(os.path.join(self.export, "features.json"), {"readable": "yes", "features": []})
        with self.assertRaises(SystemExit) as cm:
            promo.fetched_export_pin(job)
        self.assertIn("fetch part", str(cm.exception.code))
        os.symlink(os.path.join(self.export, "product.json"), os.path.join(self.export, "link.json"))
        with self.assertRaises(SystemExit):
            packs.export_pin(job, self.out)


class TestTheFetchPart(AdapterPack):
    """In the fetch part of the brief come the brand's source adapters after the export interactively, and nothing for a job
    that names sources.export_dir."""

    def setUp(self):
        super().setUp()
        # headless mode runs only the project the skill sits in: this temp folder holds the skill, so it is the project
        os.makedirs(os.path.join(self.tmp, ".promo-video"))
        mine = mock.patch.object(packs, "skill_project", lambda: self.tmp)
        mine.start()
        self.addCleanup(mine.stop)
        self.job = {"schema": 1, "pack": {"brand": "example"}, "demo": {"slug": "acme-demo"}, "project_root": self.tmp,
                    "output_dir": self.out, "title": "Acme Promo", "page": {"name": "acme", "title": "Acme - Card"}}
        self.st = {"steps": {}, "round": 0, "job_path": self.job_path}

    def fetch(self, job, env=None):
        with mock.patch.dict(os.environ, env or {}), mock.patch.object(packs.os, "lstat", fake_lstat(under=self.skill)):
            return promo.step_spec("brief", job, self.st)

    def test_interactive_runs_list_each_source_adapter_after_the_export(self):
        spec = self.fetch(self.job)
        self.assertEqual(spec["part"], "fetch")
        names = [os.path.basename(a[1]) for a in spec["argv"]]
        ids = ["env-dump"]
        self.assertEqual(names, ["run_adapter.py"] * len(ids), "the fetch part runs only the brand's source adapters")
        for argv, aid in zip(spec["argv"], ids):
            self.assertEqual(argv[argv.index("--adapter") + 1], aid)
            self.assertEqual(argv[argv.index("--out") + 1], os.path.join(self.out, "sources", "db"))

    def test_a_named_export_dir_leaves_the_fetch_part_empty(self):
        export = os.path.join(self.tmp, "inputs", "export")
        os.makedirs(export)
        job = dict(self.job, sources={"export_dir": export})
        for env in ({}, {"PROMOSKILL_HEADLESS": "1"}):
            with self.subTest(env=env):
                with mock.patch.object(packs, "export_dir", lambda j, o: export):
                    spec = self.fetch(job, env)
                self.assertEqual(spec["argv"], [])
                self.assertEqual(spec["commands"], [])
                self.assertNotIn(os.path.join(self.out, "sources", "db"), spec["writes"])


if __name__ == "__main__":
    unittest.main()
