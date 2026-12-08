"""Operator-file brand assets, the publish approval, slug changes, the brand-asset QA path and tweak baselines after a
failed QA (standard library only)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/brief", "scripts/publish"):
    sys.path.insert(0, os.path.join(SKILL, d))
import promo  # noqa: E402
import required_assets  # noqa: E402
import scene_tweak  # noqa: E402
import stage_assets  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
KEY = "media:feature-icon"


def brief(cell):
    return ("**Signature brand assets** (required)\n\n| Name | Media key or file | Staging reference | Must appear |\n"
            f"|---|---|---|---|\n| Badge | {cell} | end card | 40-44 s |\n")


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-fix-"))
        self.root = projects.job_project(self.tmp)
        self.out = os.path.join(self.tmp, "out")
        self.inputs = os.path.join(self.tmp, "inputs", "supplemental")
        os.makedirs(self.inputs)
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out,
                    "title": "Acme Promo", "page": {"name": "acme"}, "cuts": ["horizontal"],
                    "sources": {"folders": [self.inputs]},
                    "review": {"gates": {g: False for g in promo.GATES} | {"cut": True}}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb" if isinstance(data, bytes) else "w") as fh:
            fh.write(data)
        return path

    def jp(self):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(self.job, fh)
        return p


class TestFileRowsComeOnlyFromOperatorInputs(Tmp):
    def setUp(self):
        super().setUp()
        self.write(os.path.join(self.out, "sources", "db", "media.json"), "[]")
        self.badge = self.write(os.path.join(self.inputs, "badge.png"), b"the operator's badge art")

    def stage(self, cell):
        self.write(os.path.join(self.out, "BRIEF.md"), brief(cell))
        return stage_assets.stage(self.out, brief=os.path.join(self.out, "BRIEF.md"), job=self.jp())

    def test_an_agent_made_file_in_capture_assets_is_refused(self):
        self.write(os.path.join(self.out, "capture", "assets", "made-up.png"), b"a stand-in the agent drew")
        for cell in ("file:capture/assets/made-up.png", f"file:{self.out}/capture/assets/made-up.png", "file:sources/db/media.json"):
            with self.subTest(cell):
                with self.assertRaises(SystemExit):
                    self.stage(cell)

    def test_an_operator_file_is_copied_from_its_input_with_its_hash(self):
        res = self.stage(f"file:{self.badge}")
        with open(os.path.join(self.out, "capture", "assets", "assets.json"), encoding="utf-8") as fh:
            row = next(x for x in json.load(fh) if x["key"] == f"file:{self.badge}")
        self.assertEqual(row["sha256"], hashlib.sha256(b"the operator's badge art").hexdigest())
        self.assertTrue(row["file"].startswith(os.path.join(self.out, "capture", "assets")))
        self.assertIn(f"file:{self.badge}", res["brief_keys"])

    def test_a_manifest_asset_id_names_an_operator_file(self):
        self.job["sources"]["supplemental_manifest"] = [{"path": self.badge, "original_name": "Badge.png", "kind": "image",
                                                         "asset_id": "asset-17"}]
        self.stage("file:asset-17")
        with open(os.path.join(self.out, "capture", "assets", "assets.json"), encoding="utf-8") as fh:
            self.assertIn("file:asset-17", [x["key"] for x in json.load(fh)])

    def test_a_path_outside_the_input_folders_is_refused(self):
        elsewhere = self.write(os.path.join(self.tmp, "elsewhere.png"), b"x")
        with self.assertRaises(SystemExit):
            self.stage(f"file:{elsewhere}")


class TestBrandAssetChecksRunTheQaPath(Tmp):
    """required_assets.brand_asset_checks is the code run_qa.py runs for brand assets."""

    def setUp(self):
        super().setUp()
        self.F = os.path.join(self.out, "videos", "acme-promo")
        self.art = b"the demo's own art"
        f = self.write(os.path.join(self.out, "capture", "assets", "icon.png"), self.art)
        self.write(os.path.join(self.out, "capture", "assets", "assets.json"),
                   json.dumps([{"key": KEY, "file": f, "sha256": hashlib.sha256(self.art).hexdigest()}]))
        self.write(os.path.join(self.out, "BRIEF.md"), brief(KEY))
        self.write(os.path.join(self.F, "src", "film.js"), 'const T = { icon: "assets/tex/icon.png" };')
        self.write(os.path.join(self.F, "assets", "tex", "icon.png"), self.art)
        self.plan = {"required_assets": [{"name": "Badge", "key": KEY, "texture": "assets/tex/icon.png", "window": [40, 44]}]}
        self.seen = []

    def onscreen(self, art, mp4, window):
        self.seen.append(art)
        return {"score": 0.9, "gate": 0.55, "pass": True}

    def ids(self, state):
        rows = required_assets.brand_asset_checks(self.F, "video.mp4", self.plan, state, onscreen=self.onscreen)
        return {c["id"]: c["pass"] for c in rows}

    def test_the_pinned_staged_art_passes_and_is_matched_on_screen(self):
        pin = {"assets_pin": required_assets.assets_pin(self.out)}
        r = self.ids(pin)
        self.assertTrue(all(r.values()), r)
        self.assertEqual(self.seen, [os.path.join(self.out, "capture", "assets", "icon.png")])

    def test_a_rewritten_index_after_approval_fails_every_brand_check(self):
        pin = {"assets_pin": required_assets.assets_pin(self.out)}
        fake = self.write(os.path.join(self.out, "capture", "assets", "fake.png"), b"stand-in")
        self.write(os.path.join(self.out, "capture", "assets", "assets.json"),
                   json.dumps([{"key": KEY, "file": fake, "sha256": hashlib.sha256(b"stand-in").hexdigest()}]))
        self.write(os.path.join(self.F, "assets", "tex", "icon.png"), b"stand-in")
        r = self.ids(pin)
        self.assertFalse(r["assets-pinned"])
        self.assertFalse(r["asset-file:Badge"])
        self.assertFalse(r["asset-onscreen:Badge"])
        self.assertEqual(self.seen, [], "nothing is matched on screen without trusted art")


class TestPublishNeedsAValidPublishApproval(Tmp):
    def test_an_encode_rerun_invalidates_the_publish_approval(self):
        self.job["review"]["gates"]["publish"] = True
        st = promo.load_state(self.job, self.jp())
        st["steps"]["encode"] = {"status": "done", "at": "first-encode"}
        st["approved"] = ["horizontal", "publish"]
        st["approval_render"] = {"publish": "first-encode"}
        st["approval_page_title"] = "Harbor Gallery - Art Card"
        promo.save_state(self.job, st)
        self.assertIsNone(promo.publish_gate_refusal(self.job, promo.load_state(self.job, self.jp()),
                                                       "Harbor Gallery - Art Card"))
        self.assertIn("is not the one the publish stop showed",
                      promo.publish_gate_refusal(self.job, promo.load_state(self.job, self.jp()), "Rival - Free Gift"))
        st["steps"]["encode"] = {"status": "done", "at": "second-encode"}
        promo.save_state(self.job, st)
        self.assertIn("publish gate", promo.publish_gate_refusal(self.job, promo.load_state(self.job, self.jp()),
                                                                   "Harbor Gallery - Art Card"))


class TestANewSlugIsANewPage(Tmp):
    def test_film_ids_change_with_the_slug_and_old_films_stay_with_their_page(self):
        first = promo.film_ids(self.job)
        os.makedirs(self.out, exist_ok=True)
        with open(os.path.join(self.out, "publish.json"), "w", encoding="utf-8") as fh:
            json.dump({"slug": "acme-abcd1234", "films": first, "uploads": {first["horizontal"]: "sha"}}, fh)
        self.job["page"]["slug"] = "acme-abcd1234"
        self.assertEqual(promo.film_ids(self.job), first, "the page it was published to keeps its films")
        self.job["page"]["slug"] = "acme-new-page"
        second = promo.film_ids(self.job)
        self.assertNotEqual(second["horizontal"], first["horizontal"], "a new page gets new film ids")



class TestTweakBaselineMatchesTheCurrentTiming(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-base-")
        self.F = os.path.join(self.tmp, "film")
        os.makedirs(os.path.join(self.F, "renders"))
        with open(os.path.join(self.F, "renders", "last-passed.mp4"), "wb") as fh:
            fh.write(b"a render made with other cuts")
        with open(os.path.join(self.F, "seams.json"), "w", encoding="utf-8") as fh:
            json.dump({"seams": [{"cut": 1, "t": 2, "elements": []}, {"cut": 2, "t": 4, "elements": []}]}, fh)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def timing(self, cuts):
        with open(os.path.join(self.F, "timing.json"), "w", encoding="utf-8") as fh:
            json.dump({"DUR": cuts[-1], "cuts": cuts, "words": []}, fh)

    def test_a_render_with_other_cuts_is_no_baseline(self):
        with open(os.path.join(self.F, "renders", "last-passed.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": [0, 2.5, 4, 6]}, fh)
        self.timing([0, 2, 4, 6])
        rec = scene_tweak.prepare(self.F, [1])
        self.assertIsNone(rec["baseline"]["render"])
        self.timing([0, 2.5, 4, 6])
        rec = scene_tweak.prepare(self.F, [1])
        self.assertIsNotNone(rec["baseline"]["render"])

    def test_draft_stills_with_other_cuts_are_no_baseline(self):
        self.timing([0, 2, 4, 6])
        still = os.path.join(self.F, "drafts", "r0", "scene-01.png")
        os.makedirs(os.path.dirname(still))
        with open(still, "wb") as fh:
            fh.write(b"png")
        with open(os.path.join(self.F, "drafts", "drafts.json"), "w", encoding="utf-8") as fh:
            json.dump({"round": 0, "cuts": [0, 3, 4, 6], "scenes": [{"scene": 1, "file": still}]}, fh)
        self.assertEqual(scene_tweak.prepare(self.F, [2], stage="drafts")["baseline"]["stills"], {})


if __name__ == "__main__":
    unittest.main()
