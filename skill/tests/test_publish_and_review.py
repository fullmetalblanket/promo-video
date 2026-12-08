"""Approval consumption, idempotent and page-safe publishing, SVG sanitising, manifest containment and UTF-8
sniffing (standard library only; publishing runs against fake site scripts and a fake gcloud)."""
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
import projects  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "scripts", "brief"))
import materials  # noqa: E402
import packs  # noqa: E402
import promo  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
RUN_ADAPTER = os.path.join(SKILL, "scripts", "run_adapter.py")
ROOT_OWNED = os.path.join(SKILL, "tests", "root_owned_skill.py")
NONCE = "test-headless-nonce-0123456789abcdef0123456789"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-r2-")
        self.root = projects.job_project(self.tmp)
        self.out = os.path.join(self.tmp, "out")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out,
                    "title": "Acme Promo", "page": {"name": "acme"},
                    "review": {"gates": {"brief": False, "script": False, "voice": False, "voiceover": False, "music": False, "drafts": False, "cut": True, "publish": False}}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_job(self, job=None):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(job or self.job, fh)
        return p

    def mark(self, *sids):
        st = promo.load_state(self.job, self.write_job())
        for sid in sids:
            st["steps"][sid] = {"status": "done"}
        promo.save_state(self.job, st)

    def resume(self, **rev):
        self.job["revision"] = rev
        return subprocess.run([sys.executable, PROMO, "resume", self.write_job()], capture_output=True, text=True)


class TestApprovalNeedsAPassedQa(Base):
    def at(self, *done, failed=()):
        st = promo.load_state(self.job, self.write_job())
        for sid in done:
            st["steps"][sid] = {"status": "done"}
        for sid in failed:
            st["steps"][sid] = {"status": "failed"}
        promo.save_state(self.job, st)

    def done(self, step):
        if step.startswith("qa:"):
            promo.save_json(os.path.join(promo.paths(self.job)[step.split(":")[1]], "plan.json"),
                            {"cuts": [0, 20, 40, 60, 66.95], "phrases": [],
                             "taps": [{"shot": 1, "after": 2}, {"shot": 3, "after": 10, "kind": "chime"}]})
            promo.save_json(os.path.join(promo.paths(self.job)[step.split(":")[1]], "qa", "qa.json"),
                            {"checks": [{"id": "motion-sounds", "rule": "MU-12", "pass": True}]
                             + [{"id": i, "rule": "brand", "pass": True} for i in promo.brand_rule_rows(self.job)],
                             "brand": promo.packs.brand_pack(self.job)["name"], "failed": [], "warnings": []})
        return subprocess.run([sys.executable, PROMO, "done", self.write_job(), step], capture_output=True, text=True)


    def test_a_script_approval_needs_a_done_script(self):
        self.job["review"]["gates"]["script"] = True
        self.at("brief", "settings", failed=["script"])
        self.resume(approve=["script"])
        self.assertNotIn("script", promo.load_state(self.job, self.write_job()).get("approved", []))


class TestInputContainment(Base):
    def test_reuse_refuses_audio_paths_outside_the_source(self):
        src = os.path.join(self.tmp, "approved")
        os.makedirs(os.path.join(src, "assets", "voice"))
        secret = os.path.join(self.tmp, "outside.wav")
        open(secret, "wb").close()
        promo.save_json(os.path.join(src, "audio_meta.json"), {
            "narration": {"path": "../outside.wav"}, "bgm": {"path": "../outside.wav"},
            "words": [{"line": 1, "text": "Powered", "start": 1.0, "end": 1.4}], "segments": []})
        promo.save_json(os.path.join(src, "timing.json"), {})
        os.makedirs(os.path.join(src, "src"))
        with open(os.path.join(src, "src", "timing.js"), "w", encoding="utf-8") as fh:
            fh.write('export const TIMING = {"DUR": 3, "cuts": [0, 1, 3]};\n')
        film = os.path.join(self.tmp, "film")
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "reuse_audio.py"), "--film", film, "--from", src],
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(film, "assets", "voice", "narration-full.wav")))

    def test_a_deeply_nested_svg_is_skipped_not_crashing(self):
        inputs = os.path.join(self.tmp, "inputs")
        os.makedirs(inputs)
        with open(os.path.join(inputs, "deep.svg"), "w", encoding="utf-8") as fh:
            fh.write('<svg xmlns="http://www.w3.org/2000/svg">' + "<g>" * 5000 + "</g>" * 5000 + "</svg>")
        self.job["sources"] = {"folders": [inputs]}
        _, res = materials.build(self.job)
        row = res["materials"][0]
        self.assertEqual(row["status"], "skipped")
        self.assertIn("nest", row["reason"])


class TestMaterialsHardening(Base):
    def setUp(self):
        super().setUp()
        self.inputs = os.path.join(self.tmp, "inputs")
        os.makedirs(self.inputs)
        self.job["sources"] = {"folders": [self.inputs]}

    def put(self, name, data):
        p = os.path.join(self.inputs, name)
        with open(p, "wb" if isinstance(data, bytes) else "w", encoding=None if isinstance(data, bytes) else "utf-8") as fh:
            fh.write(data)
        return p

    def rows(self):
        _, res = materials.build(self.job)
        return {r["original_name"]: r for r in res["materials"]}

    def test_svg_bypasses_are_removed(self):
        cases = {
            "nested.svg": '<svg xmlns="http://www.w3.org/2000/svg"><scr<script>alert(1)</script>ipt>alert(2)</script><rect width="1" height="1"/></svg>',
            "namespaced.svg": '<svg xmlns="http://www.w3.org/2000/svg" xmlns:s="http://www.w3.org/2000/svg"><s:script>alert(3)</s:script><rect width="1" height="1"/></svg>',
            "slash.svg": '<svg xmlns="http://www.w3.org/2000/svg"><rect/onclick="alert(4)" width="1" height="1"/></svg>',
            "style.svg": '<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(https://evil.test/x.css);</style><rect style="fill:url(https://evil.test/a)" width="1" height="1"/></svg>',
        }
        for name, body in cases.items():
            self.put(name, body)
        rows = self.rows()
        for name in cases:
            row = rows[name]
            if row["status"] != "ok":
                continue  # refusing a malformed file is safe too
            with open(row["path_copy"], encoding="utf-8") as fh:
                out = fh.read().lower()
            for bad in ("script", "alert", "onclick", "style", "@import", "evil.test"):
                self.assertNotIn(bad, out, (name, out))

    def test_manifest_paths_must_be_inside_a_listed_folder(self):
        outside = os.path.join(self.tmp, "elsewhere.txt")
        with open(outside, "w", encoding="utf-8") as fh:
            fh.write("secret")
        self.job["sources"] = {"folders": [], "supplemental_manifest": [{"path": outside, "original_name": "x.txt", "kind": "document"}]}
        row = self.rows()["x.txt"]
        self.assertNotEqual(row["status"], "ok")
        self.job["sources"] = {"folders": [self.inputs], "supplemental_manifest": [{"path": outside, "original_name": "y.txt", "kind": "document"}]}
        self.assertNotEqual(self.rows()["y.txt"]["status"], "ok")

    def test_utf8_text_split_at_the_sniff_boundary_is_text(self):
        self.put("quote.txt", "a" * 4095 + "’ and more")
        self.put("japanese.md", "# 日本語\n" + "これはテストです。" * 400)
        self.put("mentions-svg.md", "How to embed: <svg width=\"10\"></svg> in a page")
        rows = self.rows()
        for n in ("quote.txt", "japanese.md", "mentions-svg.md"):
            self.assertEqual(rows[n]["status"], "ok", (n, rows[n]["reason"]))


class TestHeadlessContract(Base):
    """What a headless host reads: capabilities, step kinds, argv, the resolved poster frame, model ids."""

    def test_capabilities(self):
        r = subprocess.run([sys.executable, PROMO, "capabilities"], capture_output=True, text=True)
        caps = json.loads(r.stdout)
        for k in ("script_review", "reopen_audio", "reopen_after_done", "supplemental_sources", "step_kind", "argv"):
            self.assertIs(caps[k], True)
        self.assertIn("skill_version", caps)


class TestBakeOffFixes(Base):
    def test_the_upright_font_file_is_chosen(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
        import new_film
        files = ["/f/PlayfairDisplay-Italic.woff2", "/f/PlayfairDisplay-Regular.woff2", "/f/PlayfairDisplay-BoldItalic.ttf"]
        self.assertEqual(new_film.pick_font("Playfair Display", files), "/f/PlayfairDisplay-Regular.woff2")
        self.assertIsNone(new_film.pick_font("Playfair Display", ["/f/PlayfairDisplay-Italic.woff2"]))


if __name__ == "__main__":
    unittest.main()
