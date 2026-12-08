"""The pack loader (scripts/packs.py), the job's pack and item keys and the views (standard library only)."""
import hashlib
import json
import os
import re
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
sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
import packs  # noqa: E402
import promo  # noqa: E402
from root_owned_skill import fake_lstat  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
SHIPPED = packs.default_brand()  # the shipped default pack, read before any test points packs_dir() elsewhere
MANIFEST = {"schema": 1, "brand": {"name": "example", "written": "Example", "spoken": "Example", "archive_prefix": "example"},
            "item": {"default_noun": "card"}, "terms": ["Example Co"]}
AGENT = 10002


FEATURE = {"id": "pair-guests", "when": {"any": [{"feature": "pair_mode"}]}, "default": "data"}


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))


class PackTree(unittest.TestCase):
    """A skill folder in a temp dir with packs/example/, which packs_dir() points at."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-packs-"))
        self.skill = os.path.join(self.tmp, "skill")
        self.packs = os.path.join(self.skill, "packs")
        write(os.path.join(self.skill, "packs.json"), {"default_brand": "example"})
        write(os.path.join(self.packs, "example", "pack.json"), MANIFEST)
        os.makedirs(os.path.join(self.tmp, ".git"))  # a project, the one the skill sits in for headless mode
        for p in (mock.patch.object(packs, "packs_dir", lambda: self.packs), mock.patch.object(packs, "skill_project", lambda: self.tmp)):
            p.start()
            self.addCleanup(p.stop)
        run = mock.patch.dict(packs._RUN, {"brand": None})  # each test is a run of its own
        run.start()
        self.addCleanup(run.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def refused(self, job, *words):
        with self.assertRaises(packs.PackError) as cm:
            packs.load_brand(job)
        for w in words:
            self.assertIn(w, str(cm.exception))
        return str(cm.exception)

    def feature(self, fid, data):
        write(os.path.join(self.packs, "example", "features", fid, "feature.json"), data)


class TestPackLoader(PackTree):
    def test_the_default_brand_and_a_named_brand_load(self):
        self.assertEqual(packs.load_brand({})["name"], "example")
        self.assertEqual(packs.load_brand({"pack": {"brand": "example"}})["pack"]["terms"], ["Example Co"])

    def test_traversal_is_refused(self):
        write(os.path.join(self.tmp, "evil", "pack.json"), dict(MANIFEST, brand=dict(MANIFEST["brand"], name="evil")))
        for name in ("../evil", "..", ".", "example/../example", "example/", "/example", "Example", "example.x", ""):
            with self.subTest(name=name):
                self.refused({"pack": {"brand": name}}, "single hyphens")

    def test_a_pack_default_page_password_is_one_printable_word(self):
        key = "default_" + "password"  # example placeholder values only
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, page={key: "example-word"}))
        self.assertEqual(packs.load_brand({})["pack"]["page"], {key: "example-word"})
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, page={key: "x" * 6}))
        self.assertEqual(packs.load_brand({})["pack"]["page"], {key: "x" * 6}, "six characters is the shortest")
        for bad in ({key: ""}, {key: "two words"}, {key: "x" * 65}, {key: "x" * 5},{key: "caf\u00e9"}, {key: 7}, {key: "ok", "extra": 1}, {}, "word"):
            with self.subTest(page=bad):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, page=bad))
                self.refused({}, "page:")

    def test_an_unknown_brand_is_refused(self):
        self.refused({"pack": {"brand": "other"}}, "unknown brand 'other'")

    def test_a_symlink_anywhere_on_the_path_is_refused(self):
        outside = os.path.join(self.tmp, "outside")
        shutil.copytree(os.path.join(self.packs, "example"), outside)
        os.symlink(outside, os.path.join(self.packs, "linked"))
        self.refused({"pack": {"brand": "linked"}}, "packs/linked is a symlink")
        os.remove(os.path.join(self.packs, "example", "pack.json"))
        os.symlink(os.path.join(outside, "pack.json"), os.path.join(self.packs, "example", "pack.json"))
        self.refused({}, "packs/example/pack.json is a symlink")

    def test_a_linked_packs_folder_or_default_file_is_refused(self):
        real = os.path.join(self.tmp, "real-packs")
        os.rename(self.packs, real)
        os.symlink(real, self.packs)
        self.refused({}, "packs is a symlink")
        os.remove(self.packs)
        os.rename(real, self.packs)
        os.rename(os.path.join(self.skill, "packs.json"), os.path.join(self.tmp, "packs.json"))
        os.symlink(os.path.join(self.tmp, "packs.json"), os.path.join(self.skill, "packs.json"))
        self.refused({}, "packs.json is a symlink")

    def test_a_writable_or_misowned_component_is_refused(self):
        f = os.path.join(self.packs, "example", "pack.json")
        os.chmod(f, 0o664)
        self.refused({}, "writable by group or others")
        os.chmod(f, 0o644)
        os.chmod(os.path.join(self.packs, "example"), 0o777)
        self.refused({}, "packs/example is writable by group or others")
        os.chmod(os.path.join(self.packs, "example"), 0o755)
        real = os.lstat
        me = os.getuid()

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if p == f:
                return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, me + 1, *tuple(st)[5:]))
            return st
        with mock.patch.object(packs.os, "lstat", lstat):
            self.refused({}, "has an owner other than the skill folder's")
        self.assertEqual(packs.load_brand({})["name"], "example")

    def test_headless_mode_loads_packs_only_from_a_root_owned_skill(self):
        named = {"pack": {"brand": "example"}}
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}):
            self.refused(named, "not owned by root")
            self.refused({}, "never picks a brand")
            with mock.patch.object(packs.os, "lstat", fake_lstat()):
                self.assertEqual(packs.load_brand(named)["name"], "example")
        self.assertEqual(packs.load_brand({})["name"], "example")

    def test_a_manifest_that_does_not_fit_is_refused(self):
        for bad, word in ((dict(MANIFEST, brand=dict(MANIFEST["brand"], name="other")), "folder name"),
                          (dict(MANIFEST, schema=2), "schema"), (dict(MANIFEST, extra=1), "unknown key 'extra'"),
                          (dict(MANIFEST, terms=[]), "terms"), (dict(MANIFEST, terms=["A", "a"]), "distinct"),
                          (dict(MANIFEST, private_terms=["Example Co"]), "distinct"), (dict(MANIFEST, private_terms="x"), "private_terms"),
                          (dict(MANIFEST, item={"default_noun": "Card!"}), "default_noun")):
            with self.subTest(word=word):
                write(os.path.join(self.packs, "example", "pack.json"), bad)
                self.refused({}, "packs/example/pack.json", word)

    def test_a_feature_module_loads(self):
        self.feature("pair-guests", FEATURE)
        self.feature("side-gate", {"id": "side-gate", "default": "on"})
        self.assertEqual(sorted(packs.load_brand({})["features"]), ["pair-guests", "side-gate"])

    def test_a_requires_id_that_is_not_a_feature_folder_is_refused(self):
        self.feature("pair-guests", dict(FEATURE, requires=["side-gate"]))
        self.refused({}, "packs/example/features/pair-guests/feature.json", "requires 'side-gate'", "not a feature folder")
        self.feature("side-gate", {"id": "side-gate", "default": "on"})
        self.assertEqual(sorted(packs.load_brand({})["features"]), ["pair-guests", "side-gate"])

    def test_a_dotted_feature_id_is_refused(self):
        self.feature("pair-guests", dict(FEATURE, when={"any": [{"feature": "pair_mode"}, {"feature": "social.glow_fan"}]}))
        self.refused({}, "dotted feature id 'social.glow_fan'")
        shutil.rmtree(os.path.join(self.packs, "example", "features"))
        self.feature("social.pair", dict(FEATURE, id="social.pair"))
        self.refused({}, "dotted id")

    def test_a_label_predicate_is_refused(self):
        for key in packs.LABEL_KEYS:
            for when in ({key: "x"}, {"any": [{"feature": "pair_mode"}, {key: "x"}]}, {"any": [{"feature": "x", key: "y"}]}):
                with self.subTest(key=key, when=when):
                    self.feature("pair-guests", dict(FEATURE, when=when))
                    self.refused({}, f"may not test {key}")

    def test_a_malformed_feature_is_refused(self):
        for bad, word in ((dict(FEATURE, id="other"), "folder name"), (dict(FEATURE, when={"all": []}), "when must be"),
                          (dict(FEATURE, default="off"), "default"), ({"id": "pair-guests"}, "default on"),
                          (dict(FEATURE, extra=1), "unknown key")):
            with self.subTest(word=word):
                self.feature("pair-guests", bad)
                self.refused({}, word)


from root_owned_skill import outside_dir  # noqa: E402
OUTSIDE = outside_dir()


@unittest.skipIf(OUTSIDE is None, "SKIPPED: no temp folder outside every project")
class TestProjectDiscovery(unittest.TestCase):
    """A project's packs are found by climbing upward, starting at the job's project_root, until a folder contains .promo-video/
    or .git, never into the home folder and never past a filesystem boundary. With no project (a folder in none, or a
    relative, empty or missing project_root) an interactive run uses the bundled plain and headless mode refuses.
    Headless mode runs only the project the skill sits in and needs a named brand in that project's .promo-video/packs/.
    An interactive run refuses a project pack folder owned by another user or reached through a folder others can
    write."""

    def setUp(self):
        # outside every project, whatever TMPDIR is: a test run may keep its temp folders inside the project it tests
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-discovery-", dir=OUTSIDE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = os.path.join(self.tmp, "project")
        write(os.path.join(self.project, ".promo-video", "packs.json"), {"default_brand": "example", "base": "vendor/promo-video"})
        write(os.path.join(self.project, ".promo-video", "packs", "example", "pack.json"), MANIFEST)
        self.inner = os.path.join(self.project, "a", "b")
        os.makedirs(self.inner)
        self.bare = os.path.join(self.tmp, "bare")
        os.makedirs(os.path.join(self.bare, ".git"))
        self.loose = os.path.join(self.tmp, "loose", "folder")  # in no project: no .git or .promo-video above it
        os.makedirs(self.loose)
        run = mock.patch.dict(packs._RUN, {"brand": None, "project": None, "project_from": None})
        run.start()
        self.addCleanup(run.stop)

    def load(self, root, brand=None, env=None, skill_project=None):
        job = {"project_root": root, **({"pack": {"brand": brand}} if brand else {})}
        mine = mock.patch.object(packs, "skill_project", lambda: skill_project) if skill_project else mock.patch.dict({})
        with mock.patch.dict(os.environ, env or {}), mine:
            return packs.load_brand(job)

    def refused(self, *args, word, **kw):
        with self.assertRaises(packs.PackError) as cm:
            self.load(*args, **kw)
        self.assertIn(word, str(cm.exception))

    def test_climbing_from_the_project_or_a_subfolder_finds_its_pack(self):
        for root in (self.project, self.inner):
            with self.subTest(root=root):
                b = self.load(root)
                self.assertEqual((b["name"], b["dir"]), ("example", os.path.join(self.project, ".promo-video", "packs", "example")))

    def test_interactive_runs_without_a_project_use_the_bundled_plain(self):
        missing = os.path.join(self.tmp, "no-such-folder")
        for root in (self.bare, self.loose, missing, "relative/project", ""):
            with self.subTest(root=root):
                self.assertEqual(self.load(root)["dir"], os.path.join(packs.bundled_dir(), "plain"))
                self.assertEqual(self.load(root, "plain")["name"], "plain")
                self.refused(root, "example", word="unknown brand 'example'")

    def test_headless_mode_refuses_a_job_with_no_project_or_another_project(self):
        headless = {"PROMOSKILL_HEADLESS": "1"}
        with mock.patch.object(packs.os, "lstat", fake_lstat()):
            for root in (self.loose, "relative/project", os.path.join(self.tmp, "no-such-folder"), self.bare):
                with self.subTest(root=root):
                    self.refused(root, "example", headless, skill_project=self.project,
                                 word="headless mode runs only the project the skill sits in")
            self.assertEqual(self.load(self.inner, "example", headless, skill_project=self.project)["name"], "example")

    def test_headless_mode_loads_a_named_project_pack_and_never_the_bundled_one(self):
        headless = {"PROMOSKILL_HEADLESS": "1"}
        with mock.patch.object(packs.os, "lstat", fake_lstat()):
            for brand, word in ((None, "never picks a brand"), ("plain", "unknown brand 'plain'")):
                with self.subTest(brand=brand):
                    self.refused(self.inner, brand, headless, skill_project=self.project, word=word)
            for brand, word in ((None, "never picks a brand"), ("plain", "the bundled 'plain' pack is never used there")):
                with self.subTest(brand=brand, project="no pack folder"):
                    self.refused(self.bare, brand, headless, skill_project=self.bare, word=word)
        self.refused(self.inner, "example", headless, skill_project=self.project, word="not owned by root")

    def test_the_walk_never_reaches_the_home_folder_or_crosses_a_filesystem_boundary(self):
        home = os.path.join(self.tmp, "home")
        write(os.path.join(home, ".promo-video", "packs", "example", "pack.json"), MANIFEST)
        write(os.path.join(home, ".promo-video", "packs.json"), {"default_brand": "example"})
        below = os.path.join(home, "work", "film")
        os.makedirs(below)
        self.assertEqual(self.load(below)["name"], "example", "with another home the home's .promo-video is a project")
        with mock.patch.dict(os.environ, {"HOME": home}):
            self.assertEqual(self.load(below)["name"], "plain")
            self.assertIsNone(packs.find_project(home))
        env = {k: v for k, v in os.environ.items() if k != "HOME"}
        entry = mock.Mock(pw_dir=home)
        for unset in (env, dict(env, HOME="relative/home")):
            with self.subTest(home=unset.get("HOME")), mock.patch.dict(os.environ, unset, clear=True), \
                    mock.patch("pwd.getpwuid", lambda uid: entry):
                self.assertEqual(self.load(below)["name"], "plain", "with no usable HOME the password database names the home")
        mount = os.path.join(self.project, "a")
        with mock.patch.object(packs.os.path, "ismount", lambda p: p == mount):
            self.assertEqual(self.load(self.inner)["name"], "plain", "the walk stops at the mount point")
            self.assertEqual(self.load(self.project)["name"], "example")

    def test_an_interactive_run_refuses_a_pack_folder_another_user_owns_or_others_can_swap(self):
        top = os.path.join(self.project, ".promo-video")
        with mock.patch.object(packs.os, "lstat", fake_lstat({top: os.getuid() + 1}, under=top)):
            self.refused(self.project, word="neither the running user nor root")
        with mock.patch.object(packs.os, "lstat", fake_lstat(under=top)):
            self.assertEqual(self.load(self.project)["name"], "example", "root's pack folder is trusted")
        os.chmod(self.project, 0o777)
        self.addCleanup(os.chmod, self.project, 0o755)
        self.refused(self.project, word="is writable by group or others")
        os.chmod(self.project, 0o1777)
        self.assertEqual(self.load(self.project)["name"], "example", "a sticky folder (as /tmp is) is no way to swap it")

    def test_a_step_script_reads_the_pack_of_the_jobs_project_as_promo_py_does(self):
        close = {"rule": "EL-2", "check": "close-line", "type": "closing-sequence", "params": {"part": "close", "line": "Made by Example Co."}}
        write(os.path.join(self.project, ".promo-video", "packs", "example", "pack.json"), dict(MANIFEST, rules=[close]))
        job = {"project_root": self.inner, "pack": {"brand": "example"}}
        self.assertEqual(packs.load_brand(job)["dir"], os.path.join(self.project, ".promo-video", "packs", "example"))
        argv = packs.brand_argv(job)
        self.assertEqual(argv, ["--brand", "example", "--project", self.inner])
        film = os.path.join(self.tmp, "film")
        write(os.path.join(film, "user_script.txt"), "A first line about it.\n\nAnother line.\n\nThe end.\n")
        code, out = text_check_run("script", film, *argv)
        self.assertEqual([c["id"] for c in out["checks"] if c["id"] == "close-line"], ["close-line"], out["checks"])
        self.assertIn("close-line", out["failed"])
        # without --project the step reads the packs of the project the skill sits in, where there is no example brand
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "qa", "text_check.py"), "script", film, "--brand", "example"],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown brand 'example'", r.stderr)

    def test_every_step_script_that_takes_brand_takes_project_too(self):
        for d, _, files in os.walk(os.path.join(SKILL, "scripts")):
            for f in files:
                if not f.endswith(".py") or f == "packs.py":
                    continue
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    src = fh.read()
                calls = re.findall(r"packs\.select_cli\(.*", src)
                with self.subTest(script=f):
                    self.assertTrue(all("project" in c for c in calls), calls)
                    if "packs.brand_arg(" in src:
                        self.assertTrue(calls, "a script that takes --brand selects it with its --project")

    def test_the_project_default_file_must_fit(self):
        for bad in ({"default_brand": "Example"}, {"default_brand": "example", "extra": 1}, {"base": "skills/promo-video"},
                    {"default_brand": "example", "base": "../elsewhere"}, {"default_brand": "example", "base": "/abs"},
                    {"default_brand": "example", "private_corpus": "docs"}, {"default_brand": "example", "private_corpus": ["/abs"]},
                    {"default_brand": "example", "private_corpus": ["docs/../../x"]}, {"default_brand": "example", "private_corpus": [""]}):
            with self.subTest(cfg=bad):
                write(os.path.join(self.project, ".promo-video", "packs.json"), bad)
                self.refused(self.project, word="packs.json must be")

    def test_the_project_default_file_may_list_its_private_text_folders(self):
        write(os.path.join(self.project, ".promo-video", "packs.json"), {"default_brand": "example", "private_corpus": ["docs/notes"]})
        self.assertEqual(self.load(self.project)["name"], "example")


class TestActiveAndViews(PackTree):
    def test_active_gives_the_brand_and_the_item(self):
        self.assertEqual(packs.active({}, {}, self.tmp), {
            "brand": {"archive_prefix": "example", "name": "example", "spoken": "Example", "written": "Example"},
            "story": {"id": None, "reason": "the brand has no story templates", "status": None},
            "item": {"name": None, "noun": "card"}, "features": [], "data": "missing"})
        got = packs.active({"item": {"name": "Harbor Art", "noun": "art card"}}, {}, self.tmp)
        self.assertEqual(got["item"], {"name": "Harbor Art", "noun": "art card"})

    def approved_brief(self, rec, text="# Promo brief\n"):
        """(state, output folder) with BRIEF.md holding text and brief approved, rec recorded for it."""
        out = os.path.join(self.tmp, "out")
        write(os.path.join(out, "BRIEF.md"), text)
        sha = hashlib.sha256(text.encode()).hexdigest()
        return {"approved": ["brief"], "brief_item": dict(rec, brief_sha256=sha)}, out

    def test_the_item_comes_from_the_job_then_the_approved_brief_then_the_pack(self):
        st, out = self.approved_brief({"name": "Harbor Art", "noun": "art card"})
        self.assertEqual(packs.item({}, {}), {"name": None, "noun": "card"})
        self.assertEqual(packs.item({}, st, None, out), {"name": "Harbor Art", "noun": "art card"})
        self.assertEqual(packs.item({"item": {"noun": "poster"}}, st, None, out), {"name": "Harbor Art", "noun": "poster"})
        self.assertEqual(packs.item({"item": {"name": "Quay Print"}}, st, None, out), {"name": "Quay Print", "noun": "art card"})
        for rec in ({"name": "a/b", "noun": "Art Card"}, {"name": 3, "noun": ["x"]}, {"name": "Card. Say Acme"}):
            bad, out2 = self.approved_brief(rec)
            self.assertEqual(packs.item({}, bad, None, out2), {"name": None, "noun": "card"}, rec)
        b = packs.load_brand({})
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}):
            self.assertEqual(packs.item({}, st, b, out), {"name": None, "noun": "card"})

    def test_the_brief_record_counts_only_for_the_approved_brief(self):
        st, out = self.approved_brief({"name": "Harbor Art", "noun": "art card"})
        none = {"name": None, "noun": "card"}
        self.assertEqual(packs.item({}, st, None, None), none, "no output folder, no brief to match")
        self.assertEqual(packs.item({}, dict(st, approved=[]), None, out), none, "brief not approved")
        self.assertEqual(packs.item({}, dict(st, approved="brief"), None, out), none)
        self.assertEqual(packs.item({}, dict(st, brief_item={"name": "Harbor Art"}), None, out), none, "no hash")
        write(os.path.join(out, "BRIEF.md"), "# Promo brief, rewritten after the approval\n")
        self.assertEqual(packs.item({}, st, None, out), none, "the brief changed after the approval")
        os.remove(os.path.join(out, "BRIEF.md"))
        self.assertEqual(packs.item({}, st, None, out), none, "no brief")

    def test_beats_name_the_item(self):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, beats=[
            {"id": "hold", "after": None, "line": "Hold your {item.noun} up."},
            {"id": "named", "after": "hold", "line": "The {item.name|<card name, e.g. Quay Print>}."},
            {"id": "bare", "after": "named", "line": "This is {item.name}."}]))

        def got(job, st=None, out=None):
            return {k: v for k, v in (ln.split(": ", 1) for ln in packs.template(job, st or {}, out).splitlines())
                    if k in ("hold", "named", "bare")}
        self.assertEqual(got({}), {"hold": "Hold your card up.", "named": "The <card name, e.g. Quay Print>.",
                                   "bare": "This is <the card's name>."})
        self.assertEqual(packs.template(), packs.template({}, {}, None))
        self.assertEqual(got({"item": {"noun": "art card"}}), {"hold": "Hold your art card up.",
                                                               "named": "The <the art card's name>.",
                                                               "bare": "This is <the art card's name>."})
        self.assertEqual(got({"item": {"name": "Harbor Art", "noun": "art card"}}), {
            "hold": "Hold your art card up.", "named": "The Harbor Art.", "bare": "This is Harbor Art."})
        self.assertEqual(got({}, *self.approved_brief({"name": "Harbor Art"}))["named"], "The Harbor Art.")

    def test_a_beat_with_another_brace_is_refused(self):
        for line in ("Hold your {item.kind} up.", "Hold {it} up.", "Hold {item.noun up.", "The {item.name|name}.",
                     "The {item.noun|<x>}.", "Hold } up."):
            with self.subTest(line=line):
                write(os.path.join(self.packs, "example", "pack.json"),
                      dict(MANIFEST, beats=[{"id": "hold", "after": None, "line": line}]))
                self.refused({}, "braces only as {item.noun}")

    def test_write_views_writes_the_view_files(self):
        out = os.path.join(self.tmp, "out")
        os.makedirs(out)
        packs.write_views({}, {}, out)
        with open(os.path.join(out, "pack.json"), encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), packs.active({}, {}, out))
        with open(os.path.join(out, "script-template.txt"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(text, packs.template({}, {}, out))
        self.assertEqual([ln.split(":")[0] for ln in text.splitlines()], ["event-activities", "event-sold", "event-benefits"])
        self.assertEqual(packs.rules({}, {}, out), [])

    def test_a_view_is_written_by_rename_not_through_a_planted_link(self):
        out = os.path.join(self.tmp, "out")
        os.makedirs(out)
        target = os.path.join(self.tmp, "target.txt")
        write(target, "keep")
        os.symlink(target, os.path.join(out, "pack.json"))
        packs.write_views({}, {}, out)
        self.assertFalse(os.path.islink(os.path.join(out, "pack.json")))
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "keep")


SOURCE = {"id": "features", "kind": "source", "script": "adapters/source.py", "job_keys": ["demo.slug"], "env": ["EXAMPLE_SOURCE_KEY"],
          "reads": ["job.json"], "writes": ["features.json"], "hosts": [], "credentialed": True}
TAP = {"file": "assets/tap.mp3", "sha256": "ee" * 32, "hit_s": 0.5}
REASON = "the demo has no such feature"


def checks(rules):
    return sorted(r["check"] for r in rules if "check" in r)


class FeatureTree(PackTree):
    """packs/example with a source adapter and three feature modules: pair-guests (from the data: a beat, a tap kind and a
    rule), gate (on by default: a beat and the required-tap rule) and album (from the data, on with no data: a beat)."""

    def setUp(self):
        super().setUp()
        self.manifest()
        write(os.path.join(self.packs, "example", "adapters", "source.py"), "")
        self.feature("pair-guests", dict(FEATURE, beats=[{"id": "pair", "after": "event-sold", "line": "Meet another card."}],
                                        sounds={"taps": {"pair": TAP}, "bed_dips_under": ["pair"]},
                                        rules=[{"rule": "XX-1", "check": "pair-line", "type": "required-line",
                                                "params": {"phrases": ["meet another card"], "line": "Meet another card."}}]))
        self.feature("gate", {"id": "gate", "default": "on", "beats": [{"id": "gate", "after": "event-benefits", "line": "A badge opens the gate."}],
                              "rules": [{"rule": "XX-2", "check": "gate-beat", "type": "required-tap",
                                         "params": {"kind": "gate", "skip_first": True, "from_share": [2, 3], "opt_out": "Gate beat"}}],
                              "sounds": {"taps": {"gate": TAP}}})
        self.feature("album", {"id": "album", "when": {"any": [{"feature": "photo_album"}]}, "default": "on",
                               "beats": [{"id": "album", "after": None, "line": "Every moment, kept."}]})
        self.out = os.path.join(self.tmp, "out")
        self.db = os.path.join(self.out, "sources", "db")

    def manifest(self, **extra):
        base = dict(MANIFEST, adapters=[SOURCE], sounds={"taps": {"phone": TAP}}, rules=[{"rule": "XX-3", "type": "fixed-sound"}],
                    beats=[{"id": "name", "after": "gate", "line": "Example. Tap to see it."}])
        write(os.path.join(self.packs, "example", "pack.json"), dict(base, **extra))

    def export(self, folder, features, readable=True):
        write(os.path.join(folder, "features.json"),
              {"readable": readable, "features": [{"id": k, "enabled": v} for k, v in features.items()]})

    def pinned(self, job=None):
        return {"export_pin": packs.export_pin(job or {}, self.out)}

    def states(self, job, state=None):
        a = packs.active(job, state or {}, self.out)
        return a["data"], {f["id"]: f["active"] for f in a["features"]}

    def beat_ids(self, job, state=None):
        return [ln.split(":")[0] for ln in packs.template(job, state or {}, self.out).splitlines()]


class TestFeatureModulesComposeTheTemplate(FeatureTree):
    def test_each_beat_goes_right_after_the_beat_it_names(self):
        self.assertEqual([ln.split(":")[0] for ln in packs.template().splitlines()],
                         ["album", "event-activities", "event-sold", "pair", "event-benefits", "gate", "name"])

    def test_a_beat_that_does_not_fit_is_refused(self):
        for beats, word in (([{"id": "gate", "after": None, "line": "x"}], "named twice"),
                            ([{"id": "event-x", "after": None, "line": "x"}], "not start with 'event'"),
                            ([{"id": "other", "after": "event-sold", "line": "x"}], "two beats follow"),
                            ([{"id": "other", "after": "nowhere", "line": "x"}], "no beat of the template"),
                            ([{"id": "Bad Id", "after": None, "line": "x"}], "beats"),
                            ([{"id": "other", "after": None, "line": "x" * 201}], "beats")):
            with self.subTest(beats=beats):
                self.manifest(beats=beats)
                self.refused({}, word)

    def test_two_feature_modules_declaring_one_tap_kind_are_refused(self):
        self.feature("album", {"id": "album", "default": "on", "sounds": {"taps": {"pair": TAP}}})
        self.refused({}, "declared twice")

    def test_a_feature_module_the_data_turns_off_takes_its_beat_tap_kind_and_rules_with_it(self):
        os.makedirs(self.db)
        self.export(self.db, {"pair_mode": False, "photo_album": True})
        st = self.pinned()
        self.assertEqual(self.states({}, st), ("ok", {"pair-guests": False, "gate": True, "album": True}))
        self.assertNotIn("pair", self.beat_ids({}, st))
        self.assertEqual(packs.tap_kinds({}, st, self.out), {"phone", "gate"})
        self.assertEqual(checks(packs.rules({}, st, self.out)), ["gate-beat"])
        self.export(self.db, {"pair_mode": True, "photo_album": True})
        st = self.pinned()
        self.assertIn("pair", self.beat_ids({}, st))
        self.assertEqual(packs.tap_kinds({}, st, self.out), {"phone", "gate", "pair"})
        self.assertEqual(checks(packs.rules({}, st, self.out)), ["gate-beat", "pair-line"])

    def test_with_no_job_every_feature_modules_rules_and_beats_count(self):
        self.assertEqual(checks(packs.rules()), ["gate-beat", "pair-line"])
        self.assertIn("pair", packs.template())


class TestTheFeatureDataStates(FeatureTree):
    def test_no_source_adapter_or_no_export_is_missing_and_only_default_on_features_count(self):
        self.assertEqual(self.states({}), ("missing", {"pair-guests": False, "gate": True, "album": True}))
        self.manifest(adapters=[])
        self.assertEqual(packs.feature_data({}, {}, self.out)[0], "missing")

    def test_an_export_listing_no_feature_is_missing(self):
        os.makedirs(self.db)
        self.export(self.db, {})
        self.assertEqual(self.states({}, self.pinned())[0], "missing")

    def test_an_export_from_before_features_json_is_legacy_and_every_feature_counts(self):
        write(os.path.join(self.db, "sections.json"), "[]")
        self.assertEqual(self.states({}, self.pinned()), ("legacy-export", {"pair-guests": True, "gate": True, "album": True}))
        job = {"features": {"off": [{"id": "pair-guests", "reason": REASON}]}}
        self.assertEqual(self.states(job, self.pinned())[1]["pair-guests"], False)

    def test_unreadable_data_makes_every_feature_count_and_ignores_the_jobs_toggles(self):
        os.makedirs(self.db)
        self.export(self.db, {"pair_mode": False}, readable=False)
        job = {"features": {"off": [{"id": "gate", "reason": REASON}]}}
        self.assertEqual(self.states(job, self.pinned()), ("unreadable", {"pair-guests": True, "gate": True, "album": True}))
        write(os.path.join(self.db, "features.json"), "{not json")
        self.assertEqual(self.states({}, self.pinned())[0], "unreadable")

    def test_an_interactive_run_reads_the_export_only_while_it_equals_its_pin(self):
        os.makedirs(self.db)
        self.export(self.db, {"pair_mode": True})
        self.assertEqual(self.states({}, {})[0], "unreadable", "features.json that was never pinned")
        st = self.pinned()
        self.assertEqual(self.states({}, st)[0], "ok")
        self.export(self.db, {"pair_mode": False})
        data, why, _ = packs.feature_data({}, st, self.out)
        self.assertEqual(data, "unreadable")
        self.assertIn("features.json changed", why)

    def test_the_job_switches_a_feature_and_says_why(self):
        job = {"features": {"on": [{"id": "pair-guests", "reason": "the operator wants the pair beat"}],
                            "off": [{"id": "gate", "reason": REASON}]}}
        self.assertEqual(packs.job_feature_errors(job, packs.load_brand(job)), [])
        self.assertEqual(self.states(job), ("missing", {"pair-guests": True, "gate": False, "album": True}))
        self.assertEqual(self.beat_ids(job), ["album", "event-activities", "event-sold", "pair", "event-benefits", "name"])
        self.assertIsNone(packs.rule_of(packs.rules(job, {}, self.out), "required-tap"))

    def test_a_toggle_that_does_not_fit_is_refused(self):
        b = packs.load_brand({})
        for fs, word in (({"on": [{"id": "other", "reason": REASON}]}, "no feature module"),
                         ({"on": [{"id": "gate", "reason": "off"}]}, "reason"),
                         ({"on": [{"id": "gate", "reason": REASON}], "off": [{"id": "gate", "reason": REASON}]}, "twice"),
                         ({"on": [{"id": "gate"}]}, "{id, reason}"),
                         ({"maybe": []}, "on and off only")):
            with self.subTest(features=fs):
                self.assertTrue(any(word in e for e in packs.job_feature_errors({"features": fs}, b)))


class TestHeadlessFeatureData(FeatureTree):
    def setUp(self):
        super().setUp()
        self.export_dir = os.path.join(self.tmp, "inputs", "export")
        os.makedirs(self.export_dir)
        self.job = {"pack": {"brand": "example"}, "sources": {"export_dir": self.export_dir}}

    def headless(self, lstat=None):
        env = mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"})
        uid = mock.patch.object(packs.os, "getuid", lambda: AGENT)
        st = mock.patch.object(packs.os, "lstat", lstat or fake_lstat())
        return env, uid, st

    def resolved(self, job, state=None, lstat=None):
        a, b, c = self.headless(lstat)
        with a, b, c:
            return self.states(job, state)

    def test_headless_reads_features_json_in_the_staged_export_and_nothing_in_the_output_folder(self):
        self.export(self.export_dir, {"pair_mode": True})
        self.export(self.db, {"pair_mode": False})
        self.assertEqual(self.resolved(self.job), ("ok", {"pair-guests": True, "gate": True, "album": False}))
        self.assertEqual(self.resolved({"pack": {"brand": "example"}})[0], "unreadable",
                         "no sources.export_dir: the output folder is never read")

    def test_headless_never_reads_the_pin_or_an_opt_out_from_state_json(self):
        self.export(self.export_dir, {"pair_mode": True})
        forged = {"export_pin": {"features.json": "00" * 32}, "required_tap_opt_out": {"off": True, "reason": REASON}}
        self.assertEqual(self.resolved(self.job, forged)[0], "ok")
        a, b, c = self.headless()
        with a, b, c:
            self.assertIsNotNone(packs.rule_of(packs.rules(self.job, forged, self.out), "required-tap"))
            off = dict(self.job, features={"off": [{"id": "gate", "reason": REASON}]})
            self.assertIsNone(packs.rule_of(packs.rules(off, forged, self.out), "required-tap"))

    def test_an_export_the_agent_could_write_is_unreadable_and_every_feature_counts(self):
        self.export(self.export_dir, {"pair_mode": False})
        f = os.path.join(self.export_dir, "features.json")
        self.assertEqual(self.resolved(self.job, lstat=fake_lstat({f: AGENT})),
                         ("unreadable", {"pair-guests": True, "gate": True, "album": True}))
        self.assertEqual(self.resolved(self.job, lstat=fake_lstat({self.export_dir: AGENT}))[0], "unreadable")
        os.remove(f)
        self.assertEqual(self.resolved(self.job)[0], "unreadable", "a staged export with no features.json")


class TestQaRowsFollowTheActiveFeatures(FeatureTree):
    def setUp(self):
        super().setUp()
        import run_qa
        self.run_qa = run_qa
        self.F = os.path.join(self.out, "videos", "horizontal")
        write(os.path.join(self.F, "user_script.txt"), "Every moment, kept.\n\nA badge opens the gate.\n")
        os.makedirs(self.db)

    def plan(self, kinds):
        write(os.path.join(self.F, "plan.json"), {"cuts": [0, 10], "phrases": [], "taps": [{"shot": 1, "after": 1, "kind": k} for k in kinds]})

    def rows(self, state):
        return {r["id"]: r for r in self.run_qa.feature_rows(self.F, {}, state)}

    def test_a_tap_kind_of_a_feature_the_demo_lacks_fails_tap_kinds(self):
        self.export(self.db, {"pair_mode": False, "photo_album": True})
        self.plan(["phone", "pair"])
        rows = self.rows(self.pinned())
        self.assertTrue(rows["feature-data"]["pass"])
        self.assertFalse(rows["tap-kinds"]["pass"])
        self.assertIn("pair", rows["tap-kinds"]["value"])
        self.export(self.db, {"pair_mode": True, "photo_album": True})
        self.assertTrue(self.rows(self.pinned())["tap-kinds"]["pass"])

    def test_unreadable_data_fails_feature_data(self):
        self.export(self.db, {"pair_mode": True}, readable=False)
        self.plan(["pair"])
        rows = self.rows(self.pinned())
        self.assertFalse(rows["feature-data"]["pass"])
        self.assertTrue(rows["tap-kinds"]["pass"], "each feature is treated as active")

    def test_a_brand_with_no_source_adapter_has_no_feature_data_row(self):
        self.manifest(adapters=[])
        self.assertNotIn("feature-data", self.rows({}))

    def test_the_template_warnings_skip_the_beats_of_a_feature_the_demo_lacks(self):
        self.export(self.db, {"pair_mode": False, "photo_album": True})
        ids = [w["id"] for w in self.run_qa.template_rows(self.F, {}, self.pinned())]
        self.assertNotIn("script-template:pair", ids)
        self.assertNotIn("script-template:gate", ids)
        self.export(self.db, {"pair_mode": True, "photo_album": True})
        self.assertIn("script-template:pair", [w["id"] for w in self.run_qa.template_rows(self.F, {}, self.pinned())])


class DriverTree(FeatureTree):
    """FeatureTree with a promo job whose output folder is self.out and a horizontal cut with its own plan.json."""
    CUTS = [0, 20, 40, 60, 66.95]  # logo cut at 60: the last third runs from 40 to 60
    OPEN = {"shot": 1, "after": 2}
    GATE = {"shot": 3, "after": 10, "kind": "gate"}

    def setUp(self):
        super().setUp()
        # headless mode runs only the project the skill sits in: this temp folder holds the skill, so it is the project
        os.makedirs(os.path.join(self.tmp, ".promo-video"))
        mine = mock.patch.object(packs, "skill_project", lambda: self.tmp)
        mine.start()
        self.addCleanup(mine.stop)
        self.job = {"schema": 1, "pack": {"brand": "example"}, "demo": {"slug": "acme-demo"}, "project_root": self.tmp,
                    "output_dir": self.out, "title": "Acme", "page": {"name": "acme"}}
        self.H = promo.paths(self.job)["horizontal"]
        os.makedirs(self.H)
        os.makedirs(self.db, exist_ok=True)

    def plan(self, taps):
        write(os.path.join(self.H, "plan.json"), {"cuts": self.CUTS, "phrases": [], "taps": taps})


class TestTheDriverChecksTheFeatureRows(DriverTree):
    """`done qa:<cut>` and deliver.py work the feature rows out themselves from the cut's plan.json
    (promo.cut_feature_refusal), and require them in qa.json only of a record made with them."""

    def record(self, ids, **extra):
        return dict({"brand": "example", "failed": [], "warnings": [], "checks": [{"id": i, "pass": True} for i in ids]}, **extra)

    def test_a_record_from_before_the_feature_rows_is_not_refused(self):
        old = self.record(["gate-beat", "audio:tap-sounds"])
        self.assertEqual(promo.brand_rule_rows(self.job, q=old), ["gate-beat", "audio:tap-sounds"])
        self.assertIsNone(promo.qa_record_refusal(self.job, old))
        new = dict(old, features_checked=True)
        self.assertEqual(promo.brand_rule_rows(self.job, q=new), ["feature-data", "tap-kinds", "gate-beat", "audio:tap-sounds"])
        self.assertIn("feature-data, tap-kinds", promo.qa_record_refusal(self.job, new))
        self.assertIsNone(promo.qa_record_refusal(self.job, self.record(["feature-data", "tap-kinds", "gate-beat", "audio:tap-sounds"],
                                                                         features_checked=True)))
        for kept in ({"older_film": True}, {"audio": {"reuse_from": "/x"}}):
            with self.subTest(kept=kept):
                self.assertEqual(promo.brand_rule_rows(dict(self.job, **kept), q=new), [])

    def test_the_cut_is_checked_on_its_own_plan_whatever_qa_json_says(self):
        self.plan([self.OPEN, self.GATE])
        self.assertIsNone(promo.cut_feature_refusal(self.job, {}, "horizontal"))
        self.plan([self.OPEN, self.GATE, {"shot": 2, "after": 3, "kind": "pair"}])
        self.assertIn("declares a pair tap", promo.cut_feature_refusal(self.job, {}, "horizontal"))
        self.plan([self.OPEN])
        self.assertIn("no gate tap", promo.cut_feature_refusal(self.job, {}, "horizontal"))
        for kept in ({"older_film": True}, {"audio": {"reuse_from": "/x"}}):
            with self.subTest(kept=kept):
                self.assertIsNone(promo.cut_feature_refusal(dict(self.job, **kept), {}, "horizontal"))

    def test_headless_unreadable_feature_data_refuses_the_cut(self):
        export = os.path.join(self.tmp, "inputs", "export")
        os.makedirs(export)
        self.export(export, {"pair_mode": True})
        job = dict(self.job, sources={"export_dir": export})
        self.plan([self.OPEN, self.GATE])
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "getuid", lambda: AGENT):
            with mock.patch.object(packs.os, "lstat", fake_lstat()):
                packs.select_job(job)  # a headless run's process reads the job's named brand, as promo.py load_job does
                self.assertIsNone(promo.cut_feature_refusal(job, {}, "horizontal"))
            with mock.patch.object(packs.os, "lstat", fake_lstat({os.path.join(export, "features.json"): AGENT})):
                self.assertIn("feature data cannot be used", promo.cut_feature_refusal(job, {}, "horizontal"))

    def test_a_cut_with_no_plan_json_is_refused(self):
        self.assertIn("no plan.json", promo.cut_feature_refusal(self.job, {}, "horizontal"))
        self.plan([self.OPEN, self.GATE])
        self.assertIsNone(promo.cut_feature_refusal(self.job, {}, "horizontal"))

    def test_interactive_unreadable_feature_data_refuses_the_cut(self):
        self.plan([self.OPEN, self.GATE])
        self.export(self.db, {"pair_mode": True})
        pinned = self.pinned()
        self.assertIsNone(promo.cut_feature_refusal(self.job, pinned, "horizontal"))
        self.export(self.db, {"pair_mode": False})
        self.assertIn("feature data cannot be used", promo.cut_feature_refusal(self.job, pinned, "horizontal"))

    def test_a_headless_demo_with_no_product_has_missing_feature_data_and_passes(self):
        export = os.path.join(self.tmp, "inputs", "export")
        os.makedirs(export)
        self.export(export, {})
        job = dict(self.job, sources={"export_dir": export})
        self.plan([self.OPEN, self.GATE])
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "getuid", lambda: AGENT), \
                mock.patch.object(packs.os, "lstat", fake_lstat()):
            self.assertEqual(self.states(job), ("missing", {"pair-guests": False, "gate": True, "album": True}))
            packs.select_job(job)
            self.assertIsNone(promo.cut_feature_refusal(job, {}, "horizontal"))


class TestTheDriverChecksTheStoryRows(unittest.TestCase):
    """`done qa:<cut>` and deliver.py refuse a cut on promo.cut_story_refusal, which they call themselves, whatever
    qa.json says."""
    WHY = "story-ready (SW-9): a slot"

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-story-driver-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def quiet(self, *names):
        return [mock.patch.object(promo, n, mock.Mock(return_value=None)) for n in names]

    def test_done_qa_refuses_the_cut(self):
        a = mock.Mock(job="job.json", step="qa:horizontal", note=None, part=None)
        patches = self.quiet("motion_sounds_refusal", "qa_record_refusal", "cut_feature_refusal", "qa_record") + [
            mock.patch.object(promo, "load_job", lambda p: {}), mock.patch.object(promo, "load_state", lambda j, p: {"steps": {}}),
            mock.patch.object(promo, "step_ids", lambda j: ["qa:horizontal"]),
            mock.patch.object(promo, "cut_story_refusal", mock.Mock(return_value=self.WHY))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(SystemExit) as cm:
            promo._mark(a, "done")
        self.assertEqual(str(cm.exception), f"refusing to finish qa:horizontal: {self.WHY}")

    def test_deliver_refuses_the_cut(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import deliver
        film = os.path.join(self.tmp, "out", "videos", "promo")
        write(os.path.join(film, "renders", "video.mp4"), "x")
        write(os.path.join(film, "qa", "qa.json"), {"checks": [], "failed": []})
        state = os.path.join(self.tmp, "out", "state.json")
        write(state, {"approved": ["horizontal"]})
        patches = self.quiet("motion_sounds_refusal", "qa_record_refusal", "cut_feature_refusal") + [
            mock.patch.object(promo, "load_job", lambda p: {}), mock.patch.object(packs, "select_job", lambda j: None),
            mock.patch.object(promo, "paths", lambda j: {"state": state, "out": os.path.join(self.tmp, "out"), "horizontal": film}),
            mock.patch.object(promo, "cut_story_refusal", mock.Mock(return_value=self.WHY)),
            mock.patch.object(sys, "argv", ["deliver.py", "--job", "job.json"])]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        with self.assertRaises(SystemExit) as cm:
            deliver.main()
        self.assertEqual(str(cm.exception), f"horizontal: {self.WHY}")


class TestHeadlessForgedStateChangesNoRow(DriverTree):
    """Headless mode: forging state.json (required_tap_opt_out, export_pin), rewriting the export's features.json under <out>, and
    rewriting the views change no check row; the job's features.off alone turns the gate module off."""

    def setUp(self):
        super().setUp()
        import run_qa
        self.run_qa = run_qa
        self.export_dir = os.path.join(self.tmp, "inputs", "export")
        os.makedirs(self.export_dir)
        self.export(self.export_dir, {"pair_mode": False})
        self.job = dict(self.job, sources={"export_dir": self.export_dir})
        write(os.path.join(self.H, "user_script.txt"), "Every moment, kept.\n")
        self.plan([self.OPEN])

    def rows(self, job, st):
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "getuid", lambda: AGENT), \
                mock.patch.object(packs.os, "lstat", fake_lstat()):
            return {"required_tap_refusal": promo.required_tap_refusal(job, st), "required_tap_row": self.run_qa.required_tap_row(self.H, job, st),
                    "feature_rows": self.run_qa.feature_rows(self.H, job, st),
                    "template": self.run_qa.template_rows(self.H, job, st),
                    "cut": promo.cut_feature_refusal(job, st, "horizontal")}

    def test_a_forged_state_and_rewritten_views_change_no_row(self):
        before = self.rows(self.job, {})
        self.assertIn("no gate tap", before["required_tap_refusal"])
        self.assertFalse(before["required_tap_row"]["pass"])
        forged = {"export_pin": {"features.json": "00" * 32},
                  "required_tap_opt_out": {"off": True, "reason": "the demo has no entry gate at all"},
                  "features": {"gate": False, "pair-guests": True}}
        write(os.path.join(self.out, "state.json"), forged)
        self.export(self.db, {"pair_mode": True})
        write(os.path.join(self.out, "pack.json"), {"features": [{"id": "gate", "active": False}]})
        write(os.path.join(self.out, "script-template.txt"), "album: Every moment, kept.\n")
        self.assertEqual(self.rows(self.job, forged), before)

    def test_a_forged_state_and_output_folder_change_no_voice_reference_or_budget(self):
        self.manifest(voice_reference={"film": "The approved launch film", "max_words_per_s": 2.5})

        def ref(st):
            with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "getuid", lambda: AGENT), \
                    mock.patch.object(packs.os, "lstat", fake_lstat()), mock.patch.dict(packs._RUN, {"brand": None}):
                return packs.voice_reference(self.job, st, self.out)
        before = ref({})
        self.assertEqual((before["max_words_per_s"], before["from"]["max_words_per_s"]), (2.5, "pack"))
        forged = {"export_pin": {"features.json": "00" * 32}, "job_path": "/elsewhere/job.json",
                  "voice_reference": dict(max_words_per_s=6)}
        write(os.path.join(self.out, "state.json"), forged)
        self.export(self.db, {"pair_mode": True, "photo_album": True})
        write(os.path.join(self.out, "pack.json"), {"voice_reference": dict(max_words_per_s=6)})
        self.assertEqual(ref(forged), before)

    def test_the_gate_module_goes_off_only_through_features_off(self):
        off = dict(self.job, features={"off": [{"id": "gate", "reason": "the demo has no entry gate at all"}]})
        got = self.rows(off, {})
        self.assertIsNone(got["required_tap_refusal"])
        self.assertIsNone(got["required_tap_row"])


class TestTheSecurityChecksOnFeatureInputs(FeatureTree):
    def test_a_pin_that_is_not_a_record_is_unreadable(self):
        os.makedirs(self.db)
        self.export(self.db, {"pair_mode": True})
        for pin in ([{}], 5, True, "x"):
            with self.subTest(pin=pin):
                self.assertEqual(packs.feature_data({}, {"export_pin": pin}, self.out)[0], "unreadable")

    def test_a_toggle_reason_must_be_stated(self):
        b = packs.load_brand({})
        for reason in ("tbd tbd tbd", "none none none", "<the reason here>", "n/a n/a n/a"):
            with self.subTest(reason=reason):
                errs = packs.job_feature_errors({"features": {"off": [{"id": "gate", "reason": reason}]}}, b)
                self.assertTrue(any("reason" in e for e in errs), errs)

    def test_a_beat_id_with_a_digit_is_checked_and_one_starting_with_a_digit_is_refused(self):
        import text_check
        self.assertEqual([b[0] for b in text_check.template_beats("one-tap2: Tap once.\n")], ["one-tap2"])
        self.manifest(beats=[{"id": "3d-view", "after": "gate", "line": "x"}])
        self.refused({}, "starting with a letter")

    def test_text_check_warns_on_the_jobs_active_template_only(self):
        import text_check
        os.makedirs(self.db)
        self.export(self.db, {"pair_mode": False, "photo_album": True})
        write(os.path.join(self.out, "state.json"), self.pinned())
        film = os.path.join(self.out, "videos", "acme")
        os.makedirs(film)
        ids = lambda tpl: [w["id"] for w in text_check.template_warnings(["Every moment, kept."], tpl)]
        self.assertIn("script-template:pair", ids(None))
        self.assertNotIn("script-template:pair", ids(text_check.job_template({}, "script", film)))
        self.assertNotIn("script-template:pair", ids(text_check.job_template({}, "brief", os.path.join(self.out, "BRIEF.md"))))


class TestEachReviewStopShowsTheFeatures(DriverTree):
    def test_the_gate_names_the_brand_the_mode_and_each_feature(self):
        self.export(self.db, {"pair_mode": True})
        st = self.pinned()
        g = promo.gate_view(self.job, st, "review:script")
        self.assertEqual((g["brand"], g["headless"]), ("example", False))
        self.assertEqual({f["id"]: f["active"] for f in g["features"]}, {"pair-guests": True, "gate": True, "album": False})
        self.assertTrue(all(f["reason"] for f in g["features"]))
        self.assertRegex(g["export_sha256"], r"^[0-9a-f]{64}$")
        self.assertIsNone(promo.gate_view(dict(self.job, output_dir=os.path.join(self.tmp, "empty")), {}, "review:script")["export_sha256"])


class TestTrustedInputAndExportDir(PackTree):
    def setUp(self):
        super().setUp()
        self.export = os.path.join(self.tmp, "inputs", "export")
        write(os.path.join(self.export, "sources", "db", "product.json"), "{}")

    def as_other_user(self):
        return mock.patch.object(packs.os, "getuid", lambda: os.lstat(self.skill).st_uid + 1)

    def test_a_folder_the_running_user_owns_is_not_trusted(self):
        self.assertFalse(packs.trusted_input(self.export))

    def test_a_clean_folder_owned_by_the_skill_owner_is_trusted(self):
        with self.as_other_user():
            self.assertTrue(packs.trusted_input(self.export))
            self.assertTrue(packs.trusted_input(os.path.join(self.export, "sources", "db", "product.json")))

    def test_a_writable_entry_a_link_or_a_linked_path_is_not_trusted(self):
        f = os.path.join(self.export, "sources", "db", "product.json")
        with self.as_other_user():
            os.chmod(f, 0o646)
            self.assertFalse(packs.trusted_input(self.export))
            os.chmod(f, 0o644)
            os.symlink(f, os.path.join(self.export, "sources", "db", "link.json"))
            self.assertFalse(packs.trusted_input(self.export))
            os.remove(os.path.join(self.export, "sources", "db", "link.json"))
            os.symlink(self.export, os.path.join(self.tmp, "via-link"))
            self.assertFalse(packs.trusted_input(os.path.join(self.tmp, "via-link")))
            self.assertFalse(packs.trusted_input(os.path.join(self.tmp, "missing")))
            self.assertTrue(packs.trusted_input(self.export))

    def test_export_dir(self):
        out = os.path.join(self.tmp, "out")
        self.assertEqual(packs.export_dir({}, out), os.path.join(out, "sources", "db"))
        job = {"sources": {"export_dir": self.export}}
        self.assertEqual(packs.export_dir(job, out), self.export)
        for d in (os.path.join(out, "x"), out, self.tmp, "relative/x"):
            with self.subTest(d=d), self.assertRaises(packs.PackError):
                packs.export_dir({"sources": {"export_dir": d}}, out)
        with mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}):
            with self.assertRaises(packs.PackError):
                packs.export_dir(job, out)
            with mock.patch.object(packs.os, "lstat", fake_lstat()), mock.patch.object(packs.os, "getuid", lambda: AGENT):
                self.assertEqual(packs.export_dir(job, out), self.export)

    def headless(self, uid, lstat):
        return (mock.patch.dict(os.environ, {"PROMOSKILL_HEADLESS": "1"}), mock.patch.object(packs.os, "getuid", lambda: uid),
                mock.patch.object(packs.os, "lstat", lstat))

    def trusted_in_headless_mode(self, uid, lstat, path=None):
        a, b, c = self.headless(uid, lstat)
        with a, b, c:
            return packs.trusted_input(path or self.export)

    def test_headless_mode_needs_a_root_owned_skill(self):
        for uid in (AGENT, 0):
            with self.subTest(caller=uid):
                self.assertFalse(self.trusted_in_headless_mode(uid, fake_lstat({self.skill: AGENT})))

    def test_root_and_the_agent_trust_roots_files_and_refuse_the_agents(self):
        f = os.path.join(self.export, "sources", "db", "product.json")
        for uid in (0, AGENT):
            with self.subTest(caller=uid):
                self.assertTrue(self.trusted_in_headless_mode(uid, fake_lstat()))
                self.assertTrue(self.trusted_in_headless_mode(uid, fake_lstat(), f))
                self.assertFalse(self.trusted_in_headless_mode(uid, fake_lstat({f: AGENT})))
                self.assertFalse(self.trusted_in_headless_mode(uid, fake_lstat({self.export: AGENT})))

    def test_headless_mode_walks_the_folders_above(self):
        above = os.path.dirname(self.export)
        self.assertFalse(self.trusted_in_headless_mode(0, fake_lstat({above: AGENT})))
        self.assertFalse(self.trusted_in_headless_mode(0, fake_lstat({self.tmp: AGENT})))
        self.assertFalse(self.trusted_in_headless_mode(0, fake_lstat(modes={above: 0o777})))
        self.assertTrue(self.trusted_in_headless_mode(0, fake_lstat(modes={above: 0o1777})))
        self.assertFalse(self.trusted_in_headless_mode(0, fake_lstat(modes={above: 0o775})))


class TestJobPackAndItemKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-packkeys-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": os.path.join(self.tmp, "out"),
                    "title": "Acme Promo", "page": {"name": "acme", "title": "Acme - Card"}}


    def test_validate_lists_an_unknown_brand(self):
        p = os.path.join(self.tmp, "job.json")
        write(p, dict(self.job, pack={"brand": "no-such-pack"}))
        r = subprocess.run([sys.executable, PROMO, "validate", p], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown brand 'no-such-pack'", r.stdout)


DUMMY_SHA = "ee" * 32
CARD = {"logo": "assets/logo.png", "logo_name": "example-logo.png", "line": "Made by Example Co.",
        "sound": {"file": "assets/end.mp3", "sha256": DUMMY_SHA, "lead_s": 0.1, "hold_s": 5.0}}


class TestBrandData(PackTree):
    """The pack sections the base reads its brand from: look, end_card, sounds, motion_sounds, written_joins."""

    def manifest(self, **extra):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, **extra))
        return packs.load_brand({})

    def test_a_full_brand_loads_and_names_its_files(self):
        b = self.manifest(look={"spec": "look.md", "palette": [{"hex": "#112233", "role": "house blue"}]}, end_card=CARD,
                          sounds={"taps": {"phone": {"file": "assets/tap.mp3", "sha256": DUMMY_SHA, "hit_s": 0.2}},
                                  "bed_dips_under": ["phone"]},
                          motion_sounds={"families": {"pop": {"hit_s": 0.0, "under_voice_db": -19.0},
                                                      "swoosh-in": {"hit_s": None, "under_voice_db": -18}}, "planned": ["pop"]},
                          written_joins=[{"spoken": "Example Co", "written": "ExampleCo"}])
        for rel in ("assets/logo.png", "look.md"):
            write(os.path.join(self.packs, "example", *rel.split("/")), "x")
            self.assertEqual(packs.pack_file(b, rel), os.path.join(self.packs, "example", *rel.split("/")))
        self.assertEqual(packs.need(b, "end_card")["line"], "Made by Example Co.")
        self.assertEqual(packs.brand_pack()["name"], "example")

    def test_a_section_the_pack_does_not_have_is_named(self):
        with self.assertRaises(packs.PackError) as cm:
            packs.need(packs.load_brand({}), "end_card")
        self.assertIn("packs/example/pack.json has no 'end_card'", str(cm.exception))

    def test_a_section_that_does_not_fit_is_refused(self):
        cases = [("look", {"spec": "../x.md"}, "spec must name"), ("look", {"palette": [{"hex": "#ABCDEF", "role": "x"}]}, "palette"),
                 ("look", {"spec": "look.md", "font": "x"}, "must be"),
                 ("end_card", dict(CARD, logo="../logo.png"), "logo must be"), ("end_card", dict(CARD, logo_name="a/b.png"), "logo_name"),
                 ("end_card", dict(CARD, line=" "), "line must be"),
                 ("end_card", dict(CARD, sound=dict(CARD["sound"], sha256="x")), "sound must be"),
                 ("end_card", dict(CARD, sound=dict(CARD["sound"], lead_s=-1)), "sound must be"),
                 ("end_card", dict(CARD, kit={"glow": [2, 0, 0]}), "kit must be"), ("end_card", dict(CARD, kit={"colour": "red"}), "kit must be"),
                 ("end_card", dict(CARD, kit={"rays": [[1, 1, 1]]}), "kit must be"), ("end_card", {"logo": "assets/a.png"}, "must be"),
                 ("sounds", {"taps": {"phone": {"file": "assets/t.mp3", "sha256": DUMMY_SHA}}}, "taps.phone"),
                 ("sounds", {"taps": {"Phone!": {"file": "assets/t.mp3", "sha256": DUMMY_SHA, "hit_s": 0}}}, "taps.Phone!"),
                 ("sounds", {"taps": {}, "bed_dips_under": ["phone"]}, "bed_dips_under"),
                 ("motion_sounds", {"families": {}}, "must be"),
                 ("motion_sounds", {"families": {"pop": {"hit_s": 0, "under_voice_db": 3}}}, "families.pop"),
                 ("motion_sounds", {"families": {"pop": {"hit_s": 0, "under_voice_db": -3}}, "planned": ["bag"]}, "planned"),
                 ("written_joins", [{"spoken": "Example Co", "written": "Exampleco"}], "no space"),
                 ("written_joins", [{"spoken": "One", "written": "One"}], "two words"), ("written_joins", {"spoken": "a b"}, "list of"),
                 ("display", ["tv"], "<word>=<Form>"), ("display", ["tv=TV x"], "<word>=<Form>"), ("display", ["tv=PC"], "other letter case"),
                 ("compat", {"temp_prefixes": ["tmp-"]}, "temp_prefixes"), ("compat", {"aliases": {}}, "must be"),
                 ("compat", {"names": {"__pvOther": "__oldOther"}}, "names must map"),
                 ("compat", {"names": {"__pvScene": "a b"}}, "names must map"),
                 ("compat", {"names": {"pvTouch": "pvFrame"}}, "names must map"),
                 ("compat", {"names": ["__pvScene"]}, "names must map"),
                 ("compat", {"names": {"__pvScene": "__proto__"}}, "names must map"),
                 ("compat", {"names": {"pvTouch": "constructor"}}, "names must map"),
                 ("compat", {"names": {"__proto__": "__oldScene"}}, "names must map"),
                 ("compat", {"names": {"toString": "oldString"}}, "names must map")]
        for key, v, word in cases:
            with self.subTest(key=key, value=v):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, **{key: v}))
                self.refused({}, f"{key}: ", word)

    def test_the_display_forms_and_compat_prefixes_are_read_from_the_pack(self):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, display=["tv=TV"], compat={"temp_prefixes": [".old-"]}))
        job = {"pack": {"brand": "example"}}
        self.assertEqual((packs.display_forms(job), packs.compat_temp_prefixes(job)), (["tv=TV"], [".old-"]))
        self.assertEqual(packs.compat_names(job), {})

    def test_the_compat_names_are_read_from_the_pack(self):
        names = {"__pvScene": "__oldScene", "pvTouch": "oldTouch"}
        for compat in ({"names": {}}, {"names": names}, {"temp_prefixes": [".old-"], "names": names}):
            with self.subTest(compat=compat):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, compat=compat))
                self.assertEqual(packs.compat_names({"pack": {"brand": "example"}}), compat["names"])

    def test_pack_file_takes_only_a_pack_file_name_and_refuses_a_link(self):
        b = self.manifest()
        for rel in ("../pack.json", "assets/../pack.json", "pack.json", "assets/sub/x.png", "/etc/hosts", "assets/X.png", None):
            with self.subTest(rel=rel), self.assertRaises(packs.PackError):
                packs.pack_file(b, rel)
        write(os.path.join(self.tmp, "outside.png"), "x")
        os.makedirs(os.path.join(self.packs, "example", "assets"))
        os.symlink(os.path.join(self.tmp, "outside.png"), os.path.join(self.packs, "example", "assets", "link.png"))
        with self.assertRaises(packs.PackError) as cm:
            packs.pack_file(b, "assets/link.png")
        self.assertIn("is a symlink", str(cm.exception))
        with self.assertRaises(packs.PackError):
            packs.pack_file(b, "assets/missing.png")


TAP_SOUNDS = {"taps": {"knock": {"file": "assets/knock.mp3", "sha256": DUMMY_SHA, "hit_s": 0.1}}}
CLOSE = {"rule": "EL-2", "check": "close-line", "type": "closing-sequence", "params": {"part": "close", "line": "Made by Example Co."}}
NAME = {"rule": "SW-10", "check": "name-line", "type": "closing-sequence", "kept_exempt": True,
        "params": {"part": "name", "lead": "The", "max_words": 5}}


class TestCheckRegistry(PackTree):
    """A pack's rules: each a generic check type with its params, refused when it does not fit."""

    def rules(self, rules, **extra):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=rules, **extra))
        return packs.load_brand({})

    def test_rules_load_and_resolve_to_stand_alone(self):
        self.rules([CLOSE, NAME, {"rule": "SW-11", "check": "one-word", "type": "written-form"},
                    {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
                     "params": {"kind": "knock", "skip_first": False, "from_share": [1, 2], "opt_out": "Knock beat"}},
                    {"rule": "MU-10", "type": "fixed-sound"}],
                   written_joins=[{"spoken": "Example Co", "written": "ExampleCo"}], sounds=TAP_SOUNDS)
        got = packs.rules()
        self.assertEqual([r["kept_exempt"] for r in got], [False, True, False, False, False])
        self.assertEqual(packs.rule_of(got, "closing-sequence", "name")["params"]["close"], "Made by Example Co.")
        self.assertEqual(packs.rule_of(got, "written-form")["params"]["joins"], [{"spoken": "Example Co", "written": "ExampleCo"}])
        self.assertIsNone(packs.rule_of(got, "celebration"))
        self.assertNotIn("close", packs.load_brand({})["pack"]["rules"][1]["params"], "resolving copies, never edits the pack")

    def test_a_rule_that_does_not_fit_is_refused(self):
        tap = {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
               "params": {"kind": "knock", "skip_first": True, "from_share": [2, 3], "opt_out": "Knock beat"}}
        cases = [([dict(CLOSE, type="slug-match")], "type must be one of"),
                 ([dict(CLOSE, rule="sw8")], "rule id"), ([dict(CLOSE, extra=1)], "rule id"),
                 ([dict(CLOSE, check="Close Line")], "kebab-case"), ([CLOSE, dict(NAME, check="close-line")], "named twice"),
                 ([{"rule": "MU-5", "type": "end-sound", "check": "x"}], "names no check"),
                 ([dict(CLOSE, kept_exempt="yes")], "kept_exempt"),
                 ([NAME], "needs a close part"), ([CLOSE, dict(CLOSE, check="other")], "one closing-sequence rule of part close"),
                 ([dict(CLOSE, params={"part": "close", "line": "two\nlines"})], "params"),
                 ([dict(NAME, params={"part": "name", "lead": "The", "max_words": 50}), CLOSE], "params"),
                 ([{"rule": "SW-8", "check": "line", "type": "required-line", "params": {"phrases": ["One Tap"], "line": "x"}}], "phrases"),
                 ([{"rule": "SW-8", "check": "shown", "type": "required-onscreen-text", "params": {"forms": []}}], "forms"),
                 ([{"rule": "SW-11", "check": "one-word", "type": "written-form"}], "written_joins"),
                 ([dict(tap, params=dict(tap["params"], kind="phone"))], "tap kind"),
                 ([dict(tap, params=dict(tap["params"], from_share=[3, 2]))], "from_share"),
                 ([{"rule": "MU-10", "type": "fixed-sound", "params": {"x": 1}}], "takes no params"),
                 ([{"rule": "MU-5", "type": "end-sound"}], "end_card"),
                 ([{"rule": "MU-13", "type": "celebration", "params": {"reveals": "events", "sound": "pop", "within_s": 0.2,
                                                                     "min_under_voice_db": -16, "bed_over_db": 12, "name": "x"}}], "params"),
                 ("all", "list of")]
        for rules, word in cases:
            with self.subTest(word=word, rules=rules):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=rules, sounds=TAP_SOUNDS))
                self.refused({}, "rules: ", word)
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[{"rule": "MU-10", "type": "fixed-sound"}]))
        self.refused({}, "rules: ", "sounds.taps")

    def test_a_rule_cannot_take_a_base_rows_id_or_exempt_it(self):
        # TC-1's row: a pack rule named after it and marked kept_exempt would pass a kept script's caption mismatch
        tc1 = {"rule": "SW-8", "check": "captions-match-script", "type": "required-line", "kept_exempt": True,
               "params": {"phrases": ["just plug in"], "line": "Just plug in."}}
        for check in ("captions-match-script", "no-stranded-word", "shot-list-vo", "name-line-hold", "logo-centred", "motion-sounds"):
            with self.subTest(check=check):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[dict(tc1, check=check)]))
                self.refused({}, "rules: ", f"check {check!r} is a name the base checks use")
        import text_check
        rows = [{"id": "captions-match-script", "rule": "TC-1", "pass": False, "detail": "script 9 words, captions 8"}]
        self.assertEqual(text_check.kept_script(rows, [dict(tc1, kept_exempt=True)]), rows, "a base row is never exempt")
        sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
        import run_qa
        with mock.patch.object(packs, "rules", lambda *a, **k: [dict(tc1, kept_exempt=True)]):
            got, warns = run_qa.text_rows(rows, {"older_film": True})
        self.assertEqual(([r["id"] for r in got if not r["pass"]], warns), (["text:captions-match-script"], []))

    def test_kept_exempt_is_only_for_a_kept_script_line(self):
        motion = {"families": {"fanfare": {"hit_s": 0, "under_voice_db": -13}}}
        cel = {"rule": "MU-13", "type": "celebration", "params": {"reveals": "reveal_times", "sound": "fanfare", "within_s": 0.2,
                                                                  "min_under_voice_db": -16, "bed_over_db": 12, "name": "Big reveal"}}
        tap = {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
               "params": {"kind": "knock", "skip_first": True, "from_share": [2, 3], "opt_out": "Knock beat"}}
        fixed = {"rule": "MU-10", "type": "fixed-sound"}
        for rules in ([dict(CLOSE, kept_exempt=True)], [dict(tap, kept_exempt=True), fixed], [dict(fixed, kept_exempt=True)],
                      [dict(cel, kept_exempt=True)], [{"rule": "MU-5", "type": "end-sound", "kept_exempt": True}]):
            with self.subTest(rules=rules):
                write(os.path.join(self.packs, "example", "pack.json"),
                      dict(MANIFEST, rules=rules, sounds=TAP_SOUNDS, motion_sounds=motion, end_card=CARD))
                self.refused({}, "rules: ", "kept_exempt is for a script line")
        self.rules([CLOSE, NAME, tap, fixed, cel], sounds=TAP_SOUNDS, motion_sounds=motion)
        self.assertEqual([r["kept_exempt"] for r in packs.rules()], [False, True, False, False, False])

    def test_params_that_would_not_do_what_they_say_are_refused(self):
        motion = {"families": {"fanfare": {"hit_s": 0, "under_voice_db": -13}}}
        cel = {"rule": "MU-13", "type": "celebration", "params": {"reveals": "reveal_times", "sound": "fanfare", "within_s": 0.2,
                                                                  "min_under_voice_db": -16, "bed_over_db": 12, "name": "Big reveal"}}
        tap = {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
               "params": {"kind": "knock", "skip_first": True, "from_share": [2, 3], "opt_out": "Knock beat"}}
        for key in sorted(packs.REPORT_KEYS):
            with self.subTest(reveals=key):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, motion_sounds=motion,
                      rules=[dict(cel, params=dict(cel["params"], reveals=key))]))
                self.refused({}, "rules: ", "report's or events file's own keys")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, sounds=TAP_SOUNDS, rules=[tap]))
        self.refused({}, "rules: ", "needs a fixed-sound rule")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, sounds=TAP_SOUNDS,
              rules=[dict(tap, params=dict(tap["params"], opt_out="Sound")), {"rule": "MU-10", "type": "fixed-sound"}]))
        self.refused({}, "rules: ", "at least 8 characters")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, written_joins=[{"spoken": "#a b", "written": "#ab"}]))
        self.refused({}, "written_joins: ", "starting with a letter or digit")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, motion_sounds=motion,
              rules=[dict(cel, params=dict(cel["params"], within_s=10 ** 400))]))
        self.refused({}, "too large")

    def test_an_inner_fill_rule_loads_and_one_that_does_not_fit_is_refused(self):
        fill = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
                "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}
        self.rules([fill])
        self.assertEqual(packs.rule_of(packs.rules(), "inner-fill")["params"]["plan_key"], "overlay_windows")
        p = fill["params"]
        for params in (dict(p, plan_key="reveals"), dict(p, plan_key="motion_exceptions"), dict(p, plan_key="Bad Key"),
                       dict(p, min_cover=0.2), dict(p, min_cover=1.5), dict(p, max_border=0.5), dict(p, max_border=True),
                       dict(p, name=""), dict(p, extra=1), {k: v for k, v in p.items() if k != "name"}):
            with self.subTest(params=params):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[dict(fill, params=params)]))
                self.refused({}, "rules: ", "params must be")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[fill, dict(fill, check="other-fill")]))
        self.refused({}, "rules: ")
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[{k: v for k, v in fill.items() if k != "check"}]))
        self.refused({}, "rules: ", "kebab-case")

    def test_the_opt_out_starts_its_label_and_a_short_one_is_refused(self):
        import text_check
        r = {"rule": "PA-9", "params": {"opt_out": "Knock beat"}}
        for label in ("**Knock beat**:", "**Knock beat (PA-9):**", "**Knock beat for this demo:**", "**knock beat**:"):
            with self.subTest(label=label):
                house = f"## 10. House taste\n\n- {label} off - the demo has no gate at all\n"
                self.assertEqual(text_check.opt_out(r, house), (True, "the demo has no gate at all"))
        house = "## 10. House taste\n\n- **Sound design**: off - we like it quiet here today\n"
        self.assertEqual(text_check.opt_out(r, house), (False, ""))
        self.assertEqual(text_check.opt_out(r, house.replace("Sound design", "The Knock beat")), (False, ""),
                         "the label must start with the opt_out text")
        tap = {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
               "params": {"kind": "knock", "skip_first": True, "from_share": [2, 3], "opt_out": "Knock beat"}}
        for short in ("S", "Sound d"):
            with self.subTest(short=short):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, sounds=TAP_SOUNDS,
                      rules=[dict(tap, params=dict(tap["params"], opt_out=short)), {"rule": "MU-10", "type": "fixed-sound"}]))
                self.refused({}, "rules: ", "at least 8 characters")


    def test_a_brand_with_no_rules_has_none(self):
        self.assertEqual(packs.rules(), [])


class TestTheRuleFiles(PackTree):
    """The house-taste rule files a step reads fail closed: a brand rules.md or an active module's rules.md that is
    missing (the brand's), writable by others or a symlink stops the spec, so no rule silently leaves the reads."""

    def setUp(self):
        super().setUp()
        self.rules = os.path.join(self.packs, "example", "rules.md")
        write(self.rules, "# Example rules\n")
        self.feature("side-gate", {"id": "side-gate", "default": "on"})
        self.feat_rules = os.path.join(self.packs, "example", "features", "side-gate", "rules.md")
        write(self.feat_rules, "# Feature rules\n")
        self.done = {"steps": {"brief": {"status": "done"}}}

    def reads(self, st=None):
        return promo.rule_reads({}, self.done if st is None else st, {"skill": SKILL})

    def test_a_clean_tree_lists_the_base_brand_and_active_module_rules(self):
        docs = packs.rule_docs({}, {}, None)
        self.assertEqual(docs, [os.path.join(os.path.realpath(SKILL), "references", "house-taste.md"), self.rules, self.feat_rules])
        self.assertEqual(packs.rule_docs({}, {}, None, features=False), docs[:2])

    def test_a_brand_with_no_rules_file_is_refused(self):
        os.remove(self.rules)
        for st in ({}, self.done):
            with self.subTest(st=st), self.assertRaises(packs.PackError):
                self.reads(st)

    def test_a_writable_or_linked_brand_rules_file_is_refused_before_and_after_the_fetch_part(self):
        for st in ({}, self.done):
            with self.subTest(st=st):
                os.chmod(self.rules, 0o664)
                with self.assertRaises(packs.PackError):
                    self.reads(st)
                os.chmod(self.rules, 0o644)
                os.rename(self.rules, self.rules + ".real")
                os.symlink(self.rules + ".real", self.rules)
                with self.assertRaises(packs.PackError):
                    self.reads(st)
                os.remove(self.rules)
                os.rename(self.rules + ".real", self.rules)

    def test_a_writable_or_linked_module_rules_file_is_refused_once_the_modules_are_listed(self):
        os.chmod(self.feat_rules, 0o664)
        with self.assertRaises(packs.PackError):
            self.reads()
        os.chmod(self.feat_rules, 0o644)
        os.rename(self.feat_rules, self.feat_rules + ".real")
        os.symlink(self.feat_rules + ".real", self.feat_rules)
        with self.assertRaises(packs.PackError):
            self.reads()
        os.remove(self.feat_rules)
        with self.assertRaises(packs.PackError):
            os.symlink(os.path.join(self.tmp, "nowhere.md"), self.feat_rules)
            self.reads()


class TestTheQaRecordIsBoundToItsBrand(PackTree):
    """`done qa:<cut>` and deliver.py take a QA record only for the job's brand and only with a row for each of its
    rules (promo.qa_record_refusal)."""

    TAP = {"rule": "PA-9", "check": "knock-beat", "type": "required-tap",
           "params": {"kind": "knock", "skip_first": True, "from_share": [2, 3], "opt_out": "Knock beat"}}
    RULES = [CLOSE, NAME, TAP, {"rule": "MU-10", "type": "fixed-sound"}, {"rule": "MU-5", "type": "end-sound"}]

    def record(self, ids, **extra):
        return dict({"brand": "example", "failed": [], "warnings": [], "checks": [{"id": i, "pass": True} for i in ids]}, **extra)

    def test_a_brand_with_no_rules_needs_only_its_name(self):
        for rules in ([], None):
            with self.subTest(rules=rules):
                write(os.path.join(self.packs, "example", "pack.json"), MANIFEST if rules is None else dict(MANIFEST, rules=rules))
                self.assertEqual(promo.brand_rule_rows({}), [])
                self.assertIsNone(promo.qa_record_refusal({}, self.record([])))
                for brand in ("another-brand", None, ["example"]):
                    self.assertIn("not this job's 'example'", promo.qa_record_refusal({}, self.record([], brand=brand)))
                self.assertIsNone(promo.qa_record_refusal({}, None), "a missing record is motion_sounds_refusal's")

    def test_every_rule_needs_its_row(self):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=self.RULES, sounds=TAP_SOUNDS, end_card=CARD))
        need = ["text:close-line", "text:name-line", "knock-beat", "audio:tap-sounds", "audio:end-stinger"]
        self.assertEqual(promo.brand_rule_rows({}), need)
        self.assertIsNone(promo.qa_record_refusal({}, self.record(need)))
        for gone in need:
            with self.subTest(gone=gone):
                got = promo.qa_record_refusal({}, self.record([i for i in need if i != gone]))
                self.assertIn(f"no row for the brand's rules {gone}", got)
                as_warning = dict(self.record([i for i in need if i != gone]), warnings=[{"id": gone}])
                self.assertIn(gone, promo.qa_record_refusal({}, as_warning), "a new film's row is a check, not a warning")
        self.assertIsNone(promo.qa_record_refusal({}, self.record([], failed=["holds"])), "the review stop shows a failed record")
        failing = self.record(need)
        failing["checks"][2]["pass"] = False
        self.assertEqual(promo.qa_failed(failing), ["knock-beat"], "a failing row is a failure whatever `failed` says")
        self.assertEqual(promo.qa_failed(self.record([], failed="no")), ["failed"])
        for job, rec in (({"older_film": True}, self.record(need)), ({}, self.record(need, older_film=True))):
            with self.subTest(older=job):
                self.assertIn("says older_film", promo.qa_record_refusal(job, rec))

    def test_older_films_and_reused_audio_keep_their_rows(self):
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=self.RULES, sounds=TAP_SOUNDS, end_card=CARD))
        # an older film's bed may be its own track mix, which audio_check does not read: no end-sound row then
        self.assertEqual(promo.brand_rule_rows({"older_film": True}), ["text:close-line"])
        older = dict(self.record(["text:close-line"]), older_film=True, warnings=[{"id": "text:name-line"}])
        self.assertIsNone(promo.qa_record_refusal({"older_film": True}, older))
        reused = {"audio": {"reuse_from": "/x"}}
        self.assertEqual(promo.brand_rule_rows(reused), ["text:close-line", "audio:end-stinger"])
        self.assertIsNone(promo.qa_record_refusal(reused, self.record(["audio:end-stinger"], warnings=[{"id": "text:close-line"}])))

    def test_an_inner_fill_rule_needs_its_row_on_a_new_film_only(self):
        fill = {"rule": "XX-1", "check": "overlay-fill", "type": "inner-fill",
                "params": {"plan_key": "overlay_windows", "min_cover": 0.95, "max_border": 0.12, "name": "overlay"}}
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, rules=[fill]))
        for job in ({}, {"audio": {"reuse_from": "/x"}}):
            with self.subTest(job=job):
                self.assertEqual(promo.brand_rule_rows(job), ["overlay-fill"])
                self.assertIn("overlay-fill", promo.qa_record_refusal(job, self.record([])))
                self.assertIsNone(promo.qa_record_refusal(job, self.record(["overlay-fill"])))
        self.assertIn("overlay-fill", promo.qa_record_refusal({}, self.record([], warnings=[{"id": "overlay-fill"}])))
        self.assertEqual(promo.brand_rule_rows({"older_film": True}), [])
        self.assertIsNone(promo.qa_record_refusal({"older_film": True}, self.record([], older_film=True, warnings=[{"id": "overlay-fill"}])))


def text_check_run(mode, path, *args, env=None, wrap=()):
    r = subprocess.run([sys.executable, *wrap, os.path.join(SKILL, "scripts", "qa", "text_check.py"), mode, path, *args],
                       capture_output=True, text=True, env=env)
    return r.returncode, json.loads(r.stdout)


# the film look new_film.fill reads
FILL_LOOK = {"width": 1920, "height": 1080, "ground": "#000000", "accent": "#ffffff", "ink": "#ffffff", "face_stack": "serif",
             "face_file": None, "scrim_px": 200, "label_x": 110, "label_y": 92, "label_px": 28}


class TestTheBaseReadsTheBrandFromThePack(PackTree):
    """The scaffold, the engine fixture and the captions take the brand's logo, end-card params and written joins from
    the pack."""

    def test_the_scaffold_copies_the_packs_logo_and_fills_its_end_card(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import new_film
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, end_card=dict(CARD, kit={"glow": [0.1, 0.2, 0.3]})))
        write(os.path.join(self.packs, "example", "assets", "logo.png"), "example logo bytes")
        b = packs.load_brand({})
        film = os.path.join(self.tmp, "film")
        new_film.copy_logo(b, film)
        with open(os.path.join(film, "assets", "tex", "example-logo.png"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "example logo bytes")
        with open(os.path.join(SKILL, "templates", "film.starter.js"), encoding="utf-8") as fh:
            js = new_film.fill(fh.read(), FILL_LOOK, 10, packs.need(b, "end_card"))
        self.assertIn('loadTextures(renderer, { logo: "assets/tex/example-logo.png" })', js)
        self.assertIn('const END_CARD = {"glow": [0.1, 0.2, 0.3]};', js)
        self.assertNotIn("__LOGO__", js)
        self.assertNotIn("__END_CARD__", js)

    def test_a_written_join_is_the_packs_own(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import captions
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, written_joins=[{"spoken": "Example Co", "written": "ExampleCo"}]))
        words = [{"text": t, "start": i, "end": i + 0.5} for i, t in enumerate(["Meet", "example", "Co.", "today", "Example", "Cox"])]
        got = captions.shown([{"start": 0, "end": 6, "text": "", "words": words}])
        self.assertEqual([w["text"] for w in got[0]["words"]], ["Meet", "exampleCo.", "today", "Example", "Cox"])
        self.assertEqual((got[0]["words"][1]["start"], got[0]["words"][1]["end"]), (1, 2.5))
        write(os.path.join(self.packs, "example", "pack.json"), MANIFEST)
        none = captions.joins(packs.load_brand({}))
        self.assertEqual(len(captions.shown([{"start": 0, "end": 6, "text": "", "words": words}], none)[0]["words"]), 6,
                         "a pack with no written joins joins nothing")

    def test_fill_is_one_pass_so_a_filled_value_never_fills_another_placeholder(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import new_film
        look = dict(FILL_LOOK, ground="__H__", face_stack="__LOGO__")
        got = new_film.fill("__GROUND__|__FACE_STACK__|__LOGO__|__END_CARD__", look, 10, CARD)
        self.assertEqual(got, "__H__|__LOGO__|example-logo.png|{}")

    def test_copy_logo_refuses_a_link_where_the_logo_goes(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import new_film
        import safe_io
        write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, end_card=CARD))
        write(os.path.join(self.packs, "example", "assets", "logo.png"), "example logo bytes")
        b = packs.load_brand({})
        film = os.path.join(self.tmp, "film")
        victim = os.path.join(self.tmp, "victim.txt")
        write(victim, "untouched")
        os.makedirs(os.path.join(film, "assets", "tex"))
        os.symlink(victim, os.path.join(film, "assets", "tex", "example-logo.png"))
        with self.assertRaises(safe_io.UnsafePath):
            new_film.copy_logo(b, film)
        os.remove(os.path.join(film, "assets", "tex", "example-logo.png"))
        shutil.rmtree(os.path.join(film, "assets"))
        os.makedirs(film + "-elsewhere")
        os.symlink(film + "-elsewhere", os.path.join(film, "assets"))
        with self.assertRaises(safe_io.UnsafePath):
            new_film.copy_logo(b, film)
        with open(victim, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "untouched")
        self.assertEqual(os.listdir(film + "-elsewhere"), [])

    def test_a_line_role_or_join_is_one_bounded_line(self):
        long = "x" * (packs.TEXT_MAX + 1)
        cases = [("end_card", dict(CARD, line="Made by\nExample Co."), "line must be"), ("end_card", dict(CARD, line=long), "line must be"),
                 ("end_card", dict(CARD, line="Made by\x1b[2J"), "line must be"), ("end_card", dict(CARD, line="a b"), "line must be"),
                 ("look", {"palette": [{"hex": "#112233", "role": "blue\r"}]}, "palette"),
                 ("look", {"palette": [{"hex": "#112233", "role": long}]}, "palette"),
                 ("written_joins", [{"spoken": "Example\tCo", "written": "ExampleCo"}], "no space"),
                 ("written_joins", [{"spoken": "x " + long, "written": "x" + long}], "no space"),
                 ("written_joins", [{"spoken": "A b", "written": "Ab"}] * 21, "at most 20")]
        for key, v, word in cases:
            with self.subTest(key=key, value=str(v)[:40]):
                write(os.path.join(self.packs, "example", "pack.json"), dict(MANIFEST, **{key: v}))
                self.refused({}, f"{key}: ", word)


def sha_of(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


SCRIPTS = os.path.join(SKILL, "scripts")


def script_modules():
    """{module name: path} for every script under scripts/."""
    return {f[:-3]: os.path.join(d, f) for d, _, fs in os.walk(SCRIPTS) for f in fs if f.endswith(".py")}


def brand_reading_scripts():
    """The scripts whose imports (at any depth, function-level ones too) reach a module that reads this run's brand
    when it is given none (one that calls packs.run_brand()): a process running one reads a brand."""
    import ast
    mods = script_modules()
    graph = {}
    for m, p in mods.items():
        names = set()
        with open(p, encoding="utf-8") as fh:
            for n in ast.walk(ast.parse(fh.read())):
                if isinstance(n, ast.Import):
                    names |= {a.name.split(".")[0] for a in n.names}
                elif isinstance(n, ast.ImportFrom) and n.module:
                    names.add(n.module.split(".")[0])
        graph[m] = names & set(mods)
    readers = set()
    for m, p in mods.items():
        with open(p, encoding="utf-8") as fh:
            if m != "packs" and "run_brand()" in fh.read():
                readers.add(m)
    # a script that starts one that reads a brand reads one too: it must have the brand to pass on
    out, todo = set(readers), True
    while todo:
        todo = {m for m in mods if m not in out and (graph[m] & out or launches(mods[m], out))}
        out |= todo
    return out


# what carries the brand in a launch: a call to packs.brand_argv(...) or packs.run_argv(), or the job file (a --job
# flag, or st["job_path"]: the script selects the job's brand when it loads the job). A local name or a call to a
# function of the same file counts when what it is assigned or returns carries one.
CARRIERS = {"brand_argv", "run_argv"}


def _scope(node, parent):
    import ast
    while node in parent and not isinstance(node, (ast.FunctionDef, ast.Module)):
        node = parent[node]
    return node


def _assigns_of(scope):
    """Every assignment statement whose own scope is `scope` (a module or a function): those inside its if, try, with
    or loop blocks count, never one inside a function or class nested in it."""
    import ast
    todo = list(scope.body)
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Assign):
            yield n
        elif not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(n))


def _assigned(name, scope, tree):
    """The values `name` is assigned in `scope`, else at module level (a, b = x, y pairs each name with its value).
    Never another function's local: a name a scope does not assign is a global, and following another function's
    assignment of the same name is what let one function's `brand` hide the one that carries."""
    import ast
    for where in (_assigns_of(scope), _assigns_of(tree) if scope is not tree else ()):
        vals = []
        for n in where:
            for t in n.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    vals.append(n.value)
                elif isinstance(t, ast.Tuple):
                    for i, e in enumerate(t.elts):
                        if isinstance(e, ast.Name) and e.id == name:
                            vals.append(n.value.elts[i] if isinstance(n.value, ast.Tuple) and len(n.value.elts) == len(t.elts) else n.value)
        if vals:
            return vals
    return []


def _text(node):
    import ast
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return None


def _carries(node, parent, tree, seen=None):
    import ast
    seen = set() if seen is None else seen
    funcs = {f.name: f for f in tree.body if isinstance(f, ast.FunctionDef)}
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
            if name in CARRIERS:
                return True
            if isinstance(f, ast.Name) and name in funcs and name not in seen:
                seen.add(name)
                if any(_carries(r.value, parent, tree, seen) for r in ast.walk(funcs[name])
                       if isinstance(r, ast.Return) and r.value is not None):
                    return True
        elif isinstance(n, ast.Subscript) and _text(n.slice) == "job_path":
            return True
        elif _text(n) is not None and re.search(r"(^|\s)--job(\s|$)", _text(n)):
            return True
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            # a name is examined once per scope: one function's local must never hide another's, which carries the brand
            scope = _scope(n, parent)
            if (n.id, id(scope)) in seen:
                continue
            seen.add((n.id, id(scope)))
            if any(_carries(v, parent, tree, seen) for v in _assigned(n.id, scope, tree)):
                return True
    return False


def launches(path, names):
    """[(line, script, carries the brand)] for each place `path` runs one of the scripts `names`: a command string that
    starts with python and names it, or an argv list (python3, sys.executable or the uv runner first) holding its path,
    taken with what it is added to."""
    import ast
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read())
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    out = []
    for n in ast.walk(tree):
        s = _text(n)
        if s is None or id(n) in docs or isinstance(parent.get(n), ast.JoinedStr):
            continue
        hit = next((m for m in names if s == f"{m}.py" or s.endswith(f"/{m}.py") or re.search(rf"/{m}\.py\s", s)), None)
        if not hit:
            continue
        if not s.endswith(".py"):
            if not re.match(r"^(python3|\{\})\s", s):
                continue
            cmd = n  # a whole command string, with what it is joined to: [cmd] + more, " ".join(...)
            while isinstance(parent.get(cmd), ast.BinOp) or (isinstance(parent.get(cmd), ast.List) and len(parent[cmd].elts) == 1) \
                    or (isinstance(parent.get(cmd), ast.Call) and getattr(parent[cmd].func, "attr", "") == "join"):
                cmd = parent[cmd]
            out.append((n.lineno, hit, _carries(cmd, parent, tree)))
            continue
        path = n  # a path in an argv list: f"{SD}/scripts/x.py", P("qa", "x.py"), os.path.join(HERE, "x.py")
        while isinstance(parent.get(path), ast.Call) and getattr(parent[path].func, "attr", getattr(parent[path].func, "id", "")) in ("join", "P"):
            path = parent[path]
        uses = [path]
        a = parent.get(path)
        if isinstance(a, ast.Assign) and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name):
            # held in a local name first: tcs = os.path.join(HERE, "x.py"); [sys.executable, tcs, ...]
            uses = [u for u in ast.walk(_scope(a, parent)) if isinstance(u, ast.Name) and u.id == a.targets[0].id
                    and isinstance(u.ctx, ast.Load)]
        for u in uses:
            if not isinstance(parent.get(u), ast.List):
                continue
            cmd = parent[u]
            first = cmd.elts[0] if cmd.elts else None
            if not (_text(first) == "python3" or isinstance(first, ast.Attribute) and first.attr == "executable"):
                continue
            while isinstance(parent.get(cmd), ast.BinOp):  # argv + packs.brand_argv(job) + (...)
                cmd = parent[cmd]
            out.append((u.lineno, hit, _carries(cmd, parent, tree)))
    return out


class TestEveryBrandReadingLaunchCarriesTheBrand(unittest.TestCase):
    """Found by scanning, not listed: each script a process reads a brand in, wherever the driver's step specs or a
    script start it, is passed the job's brand or this run's (or the job file), so a child never falls back to the
    default brand while its parent reads another."""

    def test_the_scan_finds_the_brand_reading_scripts(self):
        found = brand_reading_scripts()
        for m in ("stinger", "house_sounds", "motion_sounds", "captions", "text_check", "audio_check", "run_qa",
                  "make_vertical"):  # make_vertical reads none itself: it starts captions.py
            self.assertIn(m, found)
        self.assertNotIn("safe_io", found)
        got = launches(PROMO, found)
        self.assertGreater(len(got), 10, got)
        self.assertTrue(any(s == "text_check" for _, s, _ in got))

    def scan(self, src):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "starter.py")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(src)
            return [(s, ok) for _, s, ok in launches(p, {"text_check"})]

    def test_a_path_held_in_a_local_name_is_still_a_launch(self):
        head = "import os, subprocess, sys\nHERE = os.path.dirname(__file__)\n\ndef run(F):\n" \
               "    tcs = os.path.join(HERE, \"text_check.py\")\n"
        self.assertEqual(self.scan(head + "    subprocess.run([sys.executable, tcs, \"film\", F])\n"),
                         [("text_check", False)])
        self.assertEqual(self.scan(head + "    subprocess.run([sys.executable, tcs, \"film\", F, *packs.run_argv()])\n"),
                         [("text_check", True)])

    def test_only_a_brand_call_or_the_job_file_carries_the_brand(self):
        run = "import sys\n\ndef run(F, st, job):\n    {pre}subprocess.run([sys.executable, \"qa/text_check.py\", F{arg}])\n"
        for pre, arg, ok in (("", "", False),
                             ("brand = []\n    ", ", *brand", False),
                             ("J = 'x'\n    ", ", J", False),
                             ("", ", *packs.brand_argv(job)", True),
                             ("b = packs.brand_argv(job)\n    ", ", *b", True),
                             ("", ", st['job_path']", True),
                             ("", ", '--job', F", True)):
            with self.subTest(pre=pre, arg=arg):
                self.assertEqual(self.scan(run.format(pre=pre, arg=arg)), [("text_check", ok)])

    def test_a_local_of_another_function_never_hides_the_one_that_carries(self):
        src = ("import subprocess, sys\n\n"
               "def other(job):\n    brand = None\n    return {'brand': brand}\n\n"
               "def run(F, job):\n    brand = packs.brand_argv(job)\n"
               "    subprocess.run([sys.executable, 'qa/text_check.py', F, *other(job), *brand])\n")
        self.assertEqual(self.scan(src), [("text_check", True)])

    def test_a_global_set_in_a_block_is_followed_and_a_nested_functions_local_is_not(self):
        src = ("import subprocess, sys\n\n"
               "if sys.platform:\n    brand = packs.brand_argv(None)\n\n"
               "def run(F, job):\n    def inner():\n        brand = None\n        return []\n"
               "    subprocess.run([sys.executable, 'qa/text_check.py', F, *inner(), *brand])\n")
        self.assertEqual(self.scan(src), [("text_check", True)])

    def test_every_launch_of_a_brand_reading_script_carries_the_brand(self):
        found = brand_reading_scripts()
        for m, p in sorted(script_modules().items()):
            for line, script, ok in launches(p, found):
                with self.subTest(at=f"{os.path.relpath(p, SKILL)}:{line}", runs=script):
                    self.assertTrue(ok, f"{os.path.relpath(p, SKILL)}:{line} runs {script}.py, which reads a brand, "
                                        "without --brand (packs.brand_argv(job) or packs.run_argv()) or --job")


if __name__ == "__main__":
    unittest.main()
