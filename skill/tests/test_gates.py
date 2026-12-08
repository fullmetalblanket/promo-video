"""Review gates (a)-(h), auto mode, going back with a cost estimate, the cost ledger, scene tweaks and their seams,
the motion lint, the brand-asset checks and the top-tier-run fixes (standard library only; ffmpeg for the seam frames)."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import wave

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/brief", "scripts/audio"):
    sys.path.insert(0, os.path.join(SKILL, d))
import motion_lint  # noqa: E402
import options  # noqa: E402
import promo  # noqa: E402
import required_assets  # noqa: E402
import scene_tweak  # noqa: E402
import splice_lines  # noqa: E402
import stage_assets  # noqa: E402
import text_check  # noqa: E402
import write_guard  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")
OFF = {g: False for g in promo.GATES}
HAS_FFMPEG = shutil.which("ffmpeg") is not None


def setUpModule():
    projects.isolate()  # reads with no job see no project, as this module's jobs do


def tearDownModule():
    projects.restore()


def wav(path, seconds=0.5):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    w = wave.open(path, "wb")
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(8000)
    w.writeframes(b"\x01\x00" * int(8000 * seconds))
    w.close()


class Base(unittest.TestCase):
    gates = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-gates-")
        self.root = projects.job_project(self.tmp)
        self.out = os.path.join(self.tmp, "out")
        self.job = {"schema": 1, **projects.pack_keys(demo={"slug": "acme-demo"}, page={"name": "acme"}), "project_root": self.root,
                    "output_dir": self.out, "title": "Acme Promo", "review": {"gates": dict(OFF, cut=True, **self.gates)}}
        self.H = promo.paths(self.job)["horizontal"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_job(self):
        p = os.path.join(self.tmp, "job.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(self.job, fh)
        return p

    def run_promo(self, *args):
        return subprocess.run([sys.executable, PROMO, *args], capture_output=True, text=True)

    def mark(self, *sids):
        st = promo.load_state(self.job, self.write_job())
        for sid in sids:
            st["steps"][sid] = {"status": "done", "at": f"t-{sid}-{len(st['steps'])}"}
        promo.save_state(self.job, st)

    def upto(self, sid):
        """Mark every step before sid done (review stops left to the gates)."""
        ids = promo.step_ids(self.job)
        self.mark(*[s for s in ids[:ids.index(sid)] if not s.startswith("review:")])

    def state(self):
        return promo.load_state(self.job, self.write_job())

    def nxt(self):
        st = self.state()
        return promo.next_step(self.job, st)

    def resume(self, **rev):
        self.job["revision"] = rev
        r = self.run_promo("resume", self.write_job())
        return r, (json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else None)

    def result(self):
        with open(os.path.join(self.out, "result.json"), encoding="utf-8") as fh:
            return json.load(fh)

    def spec(self, sid):
        return promo.step_spec(sid, self.job, self.state())


class TestGateOrderAndModes(Base):

    def test_an_approval_sent_before_its_stop_is_answered_with_the_expired_prefix(self):
        # read by a host worker (its sentBeforeItsStop): it takes such an approval back as nobody's refusal
        r, _ = self.resume(approve=["horizontal"])
        self.assertIn("nothing new to resume with", r.stderr)
        self.assertTrue(self.result()["approvals"]["horizontal"].startswith("expired: sent before its stop"), self.result()["approvals"])

    def test_capabilities_advertise_every_gate(self):
        caps = json.loads(self.run_promo("capabilities").stdout)
        self.assertEqual(sorted(caps["gates"]), sorted(promo.GATES))
        self.assertIn("revision.choose", caps["gates"]["voice"]["payload"])
        self.assertEqual(caps["modes"], ["gated", "auto"])


class TestTheFirstFilmOnAStoryIsHeardAndSeen(Base):
    """CL-4: with no approved film on the story, the voiceover is approved by a listen and a cut by a frame review. A new
    story's first film once had its voiceover "approved" two seconds after the audio existed."""
    FIRST = {"films": [], "from": "story gallery"}

    def setUp(self):
        super().setUp()
        film = promo.paths(self.job)["horizontal"]
        os.makedirs(film, exist_ok=True)
        with open(os.path.join(film, "timing.json"), "w", encoding="utf-8") as fh:
            json.dump({"DUR": 86.0}, fh)
        self.st = {"steps": {"audio": {"status": "done", "at": "2001-01-01T23:22:49Z"}}}

    def refusal(self, target, rev, at="2001-01-01T23:30:00Z", refs=None):
        with mock.patch.object(promo.packs, "reference_films", return_value=self.FIRST if refs is None else refs):
            return promo.first_film_refusal(self.job, self.st, target, rev, at)

    def test_an_approval_with_no_listen_named_is_refused(self):
        why = self.refusal("voiceover", {"approve": ["voiceover"]})
        self.assertIn('revision.listened: ["voiceover"]', why)
        self.assertIn("A scripted approval does not count", why)

    def test_an_approval_sooner_than_the_voiceover_runs_is_refused_even_when_named(self):
        why = self.refusal("voiceover", {"approve": ["voiceover"], "listened": ["voiceover"]}, at="2001-01-01T23:22:51Z")
        self.assertIn("runs 86 s and was made 2 s ago", why)

    def test_a_listen_named_after_the_voiceover_could_be_heard_passes(self):
        self.assertIsNone(self.refusal("voiceover", {"approve": ["voiceover"], "listened": ["voiceover"]}, at="2001-01-01T23:24:20Z"))

    def test_a_cut_needs_its_frame_review_named(self):
        self.assertIn('revision.frames_reviewed: ["horizontal"]', self.refusal("horizontal", {"approve": ["horizontal"]}))
        self.assertIn("vertical", self.refusal("vertical", {"approve": ["vertical"], "frames_reviewed": ["horizontal"]}))
        self.assertIsNone(self.refusal("horizontal", {"approve": ["horizontal"], "frames_reviewed": ["horizontal"]}))

    def test_a_story_with_a_reference_film_a_pack_list_and_other_stops_are_left_alone(self):
        rev = {"approve": ["voiceover"]}
        self.assertIsNone(self.refusal("voiceover", rev, refs={"films": [{"id": "x"}], "from": "story gallery"}))
        self.assertIsNone(self.refusal("voiceover", rev, refs={"films": [], "from": "pack"}), "the pack's own empty list")
        self.assertIsNone(self.refusal("voiceover", rev, refs={"films": [], "from": None}), "no list anywhere")
        for other in ("brief", "script", "music", "publish"):
            self.assertIsNone(self.refusal(other, {"approve": [other]}))

    def test_a_headless_approval_is_held_to_the_same_record_and_names_the_person(self):
        heard = {"approve": ["voiceover"], "listened": ["voiceover"]}
        with mock.patch.object(promo.packs, "headless", return_value=True):
            self.assertIn("revision.listened", self.refusal("voiceover", {"approve": ["voiceover"]}))
            self.assertIn("revision.reviewed_by", self.refusal("voiceover", heard))
            self.assertIn("revision.reviewed_by", self.refusal("horizontal", {"approve": ["horizontal"], "frames_reviewed": ["horizontal"]}))
            self.assertIn("was made 2 s ago", self.refusal("voiceover", dict(heard, reviewed_by="A. Reviewer"), at="2001-01-01T23:22:51Z"))
            self.assertIsNone(self.refusal("voiceover", dict(heard, reviewed_by="A. Reviewer")))
            self.assertIsNone(self.refusal("vertical", {"approve": ["vertical"], "frames_reviewed": ["vertical"], "reviewed_by": "A. Reviewer"}))
            self.assertIsNone(self.refusal("voiceover", {"approve": ["voiceover"]}, refs={"films": [{"id": "x"}], "from": "story gallery"}))

    def test_the_real_example_pack_has_no_story_and_is_never_a_first_film(self):
        # packs.reference_films gives from None for a pack that sets no reference_films anywhere: every approval of
        # the voiceover or a cut once raised AttributeError on it
        # in its own process: a process reads one brand
        job = dict(self.job, pack={"brand": "plain"})
        code = ("import json, sys\n"
                f"sys.path.insert(0, {os.path.join(SKILL, 'scripts')!r})\n"
                "import promo\n"
                "job, st, out = json.loads(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]\n"
                "print(json.dumps({'refs': promo.packs.reference_films(job, {}, out), 'first': promo.first_film_on_story(job, {}),\n"
                "  'refusals': [promo.first_film_refusal(job, st, t, {'approve': [t]}, '2001-01-01T23:30:00Z') for t in ('voiceover', 'horizontal', 'vertical')],\n"
                "  'auto': promo.gates_for(dict(job, mode='auto'))}))\n")
        r = subprocess.run([sys.executable, "-c", code, json.dumps(job), json.dumps(self.st), self.out], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        got = json.loads(r.stdout)
        self.assertEqual(got["refs"], {"films": [], "from": None})
        self.assertEqual((got["first"], got["refusals"]), (False, [None, None, None]))
        self.assertEqual(got["auto"], {g: False for g in promo.GATES})

    def test_a_reference_list_that_cannot_be_read_is_held_as_a_first_film(self):
        with mock.patch.object(promo.packs, "reference_films", side_effect=promo.packs.PackError("the story cannot be chosen")):
            self.assertTrue(promo.first_film_on_story(self.job, {}))
            self.assertIn("revision.listened", promo.first_film_refusal(self.job, self.st, "voiceover", {"approve": ["voiceover"]}))

    def first(self):
        return mock.patch.object(promo.packs, "reference_films", return_value=self.FIRST)

    def test_mode_auto_and_gates_off_still_stop_a_first_film_at_the_voiceover_and_each_cut(self):
        for job in (dict(self.job, mode="auto"), dict(self.job, review={"gates": dict(OFF)})):
            with self.subTest(mode=job.get("mode", "gates off")):
                self.assertFalse(promo.packs.review_gates(job, promo.GATES)["voiceover"], "the job turns the stop off")
                with self.first():
                    g = promo.gates_for(job)
                    self.assertTrue(g["voiceover"] and g["cut"])
                    self.assertFalse(g["brief"] or g["script"] or g["music"], "only the two first-film stops are forced on")
                    ids = promo.step_ids(job)
                    self.assertIn("review:voiceover", ids)
                    for stop in ("review:voiceover", "review:horizontal"):
                        st = {"steps": {s: {"status": "done", "at": "t"} for s in ids[:ids.index(stop)] if not s.startswith("review:") or s != stop},
                              "approved": [t for s in ids[:ids.index(stop)] if s.startswith("review:") for t in promo.review_targets(job, s)],
                              "approval_render": {}}
                        for t in list(st["approved"]):
                            st["approval_render"][t] = promo.approval_mark(job, st, t)
                        # the earlier stops were approved on this story, by a person
                        st["first_film_decided"] = {t: "story gallery" for t in st["approved"]}
                        sid, status = promo.next_step(job, st)
                        self.assertEqual((sid, status), (stop, "awaiting_review"), "no setting approves it by itself")
                        self.assertNotIn(promo.review_targets(job, stop)[0], st["approved"])
                        self.assertNotEqual((st["steps"].get(stop) or {}).get("status"), "done")
                # the same job on a story with an approved film runs straight through, as before
                self.assertFalse(promo.gates_for(job)["voiceover"])

    def test_the_stop_says_it_is_a_first_film_stop_and_what_an_approval_needs(self):
        job = dict(self.job, review={"gates": dict(OFF, voiceover=True, cut=True)})
        with self.first():
            view = promo.gate_view(job, dict(self.st, first_film_refused={"voiceover": "refused: too soon"}), "review:voiceover")
            cut = promo.gate_view(job, self.st, "review:horizontal")
            brief = promo.gate_view(dict(self.job, review={"gates": dict(OFF, brief=True)}), self.st, "review:brief")
        self.assertEqual(view["first_film"]["needs"], {"voiceover": "revision.listened"})
        self.assertEqual(view["first_film"]["refused"], {"voiceover": "refused: too soon"})
        self.assertEqual((view["first_film"]["story"], view["first_film"]["headless"]), ("story gallery", False))
        self.assertNotIn("reviewed_by", view["first_film"], "the flag is named for what it says")
        self.assertEqual(cut["first_film"]["needs"], {"horizontal": "revision.frames_reviewed"})
        self.assertNotIn("first_film", brief)
        self.assertNotIn("first_film", promo.gate_view(job, self.st, "review:voiceover"), "a story with approved films has no such flag")

    def test_a_refused_approval_is_written_to_the_result_before_the_resume_exits(self):
        import argparse
        job = dict(self.job, review={"gates": dict(OFF, voiceover=True, cut=True)}, revision={"approve": ["voiceover"]})
        self.job = job
        with self.first():
            ids = promo.step_ids(job)
            st = promo.load_state(job, self.write_job())
            for sid in ids[:ids.index("review:voiceover")]:
                st["steps"][sid] = {"status": "done", "at": "2001-01-01T23:22:49Z"}
            promo.save_state(job, st)
            with self.assertRaises(SystemExit) as e:
                promo.cmd_resume(argparse.Namespace(job=self.write_job()))
        self.assertIn("nothing new to resume with: voiceover refused:", str(e.exception))
        res = self.result()
        self.assertEqual(res["status"], "awaiting_review")
        self.assertIn("revision.listened", res["approvals"]["voiceover"])
        self.assertIn("revision.listened", (res.get("gate") or {}).get("first_film", {}).get("refused", {}).get("voiceover", ""), res.get("gate"))
        self.assertNotIn("voiceover", promo.load_state(job, self.write_job()).get("approved", []))

    def test_an_approval_given_on_another_story_is_taken_back_when_the_film_becomes_a_first_film(self):
        job = dict(self.job, review={"gates": dict(OFF, voiceover=True, cut=True)})
        with self.first():
            ids = promo.step_ids(job)
            done = {sid: {"status": "done", "at": "t"} for sid in ids[:ids.index("review:voiceover") + 1]}
            # approved while the job was on a story with approved films; the feature data now selects a new story
            st = {"steps": dict(done), "approved": ["voiceover"], "approval_render": {"voiceover": "t"},
                  "first_film_decided": {"voiceover": "story long-form"}}
            self.assertEqual(promo.peek_next(job, st)[0], "review:voiceover", "a peek shows it")
            self.assertEqual(st["first_film_decided"], {"voiceover": "story long-form"}, "and changes nothing")
            self.assertEqual(promo.next_step(job, st), ("review:voiceover", "awaiting_review"))
            self.assertNotIn("voiceover", st["approved"])
            # an approval the stop gave itself while its gate was off, with no story recorded, is undecided
            st = {"steps": dict(done, **{"review:voiceover": {"status": "done", "at": "t", "note": "gate off: approved by its passing QA"}}),
                  "approved": ["voiceover"], "approval_render": {"voiceover": "t"}}
            self.assertEqual(promo.next_step(job, st), ("review:voiceover", "awaiting_review"))
            self.assertNotIn("voiceover", st["approved"])
            # one decided on this story stands
            st = {"steps": dict(done), "approved": ["voiceover"], "approval_render": {"voiceover": "t"},
                  "first_film_decided": {"voiceover": "story gallery"}}
            self.assertEqual(promo.reopen_for_story_change(job, st), [])
            self.assertIn("voiceover", st["approved"])

    def test_a_gate_off_approval_records_the_story_it_was_decided_on(self):
        job = dict(self.job, mode="auto")
        refs = {"films": [{"name": "x"}], "from": "story long-form"}
        with mock.patch.object(promo.packs, "reference_films", return_value=refs):
            ids = promo.step_ids(job)
            self.assertNotIn("review:voiceover", ids, "the stop is off for a story with approved films")
            st = {"steps": {s: {"status": "done", "at": "t"} for s in ids[:ids.index("review:horizontal")]}, "approved": [], "approval_render": {}}
            promo.next_step(job, st)
            self.assertIn("horizontal", st["approved"], "its passing QA approves it")
            self.assertEqual(st["first_film_decided"].get("horizontal"), "story long-form")
        # the feature data now selects a story with no approved film: the cut's approval is taken back, and the run
        # goes back to the voiceover stop it never made
        with self.first():
            self.assertEqual(promo.next_step(job, st), ("review:voiceover", "awaiting_review"))
            self.assertNotIn("horizontal", st["approved"])
            self.assertNotIn("review:horizontal", st["steps"])

    def test_the_approval_record_is_kept_in_the_state_and_the_result(self):
        with self.first():
            rec = promo.first_film_record(self.job, self.st, "voiceover", {"listened": ["voiceover"], "reviewed_by": " A. Reviewer "})
        self.assertEqual({k: rec[k] for k in ("target", "reviewed_by", "marks", "headless")},
                         {"target": "voiceover", "reviewed_by": "A. Reviewer", "marks": ["listened"], "headless": False})
        self.assertRegex(rec["at"], r"^20\d\d-")
        self.assertIn("artifact_sha256", rec)
        st = dict(self.st, first_film_reviews=[rec], job_path=self.write_job())
        promo.write_result(self.job, st, "running")
        self.assertEqual(self.result()["first_film_reviews"], [rec])

    def test_the_marks_are_validated(self):
        self.assertEqual(promo.validate(dict(self.job, revision={"listened": ["voiceover"], "frames_reviewed": ["horizontal", "vertical"]})), [])
        self.assertTrue(any("revision.listened" in e for e in promo.validate(dict(self.job, revision={"listened": "yes"}))))
        self.assertTrue(any("revision.frames_reviewed" in e for e in promo.validate(dict(self.job, revision={"frames_reviewed": ["brief"]}))))
        self.assertEqual(promo.validate(dict(self.job, revision={"reviewed_by": "A. Reviewer"})), [])
        self.assertTrue(any("revision.reviewed_by" in e for e in promo.validate(dict(self.job, revision={"reviewed_by": ["bot"]}))))


class TestVoiceoverGate(Base):
    gates = {"voiceover": True}

    def placed(self):
        os.makedirs(self.H, exist_ok=True)
        with open(os.path.join(self.H, "user_script.txt"), "w", encoding="utf-8") as fh:
            fh.write("The show ends.\n\nTap it.\n\nPowered by Studio 5.\n")
        words = [{"line": 1, "text": "The", "start": 0.5, "end": 0.7}, {"line": 1, "text": "show", "start": 0.7, "end": 0.9},
                 {"line": 2, "text": "Tap", "start": 2.0, "end": 2.2}, {"line": 3, "text": "Powered", "start": 4.0, "end": 4.4}]
        with open(os.path.join(self.H, "audio_meta.json"), "w", encoding="utf-8") as fh:
            json.dump({"take": "voice-work/take1.wav", "words": words,
                       "segments": [{"line": 1, "take_start": 0.1, "take_end": 0.6}, {"line": 2, "take_start": 1.0, "take_end": 1.3}]}, fh)


    def test_splice_texts_rewrites_only_the_named_line(self):
        self.placed()
        rows = splice_lines.texts(self.H, 1, [{"line": 2, "text": "Hold it near your phone."}])
        with open(rows[0]["text_file"], encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "Hold it near your phone.")
        with open(os.path.join(self.H, "user_script.txt"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "The show ends.\n\nHold it near your phone.\n\nPowered by Studio 5.\n")

    def test_the_splice_needs_a_picked_take_for_every_line_it_was_asked_for(self):
        self.placed()
        rows = splice_lines.texts(self.H, 1, [2, 3])
        with open(rows[0]["wav"], "wb") as fh:
            fh.write(b"RIFF")
        with self.assertRaises(SystemExit) as cm:
            splice_lines.splice(self.H, 1, os.path.join(self.H, "voice-work", "take-r1.wav"))
        self.assertIn("no picked take for line 3", str(cm.exception))
        self.assertIn("VO-7", str(cm.exception))


def make_video(path, boxes, dur=6, size="320x180"):
    """A grey clip with white boxes: [(x, y, w, h, t0, t1)], each drawn only between t0 and t1."""
    vf = ",".join(f"drawbox=x={x}:y={y}:w={w}:h={h}:color=white:t=fill:enable='between(t,{a},{b})'" for x, y, w, h, a, b in boxes) or "null"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s={size}:d={dur}:r=10", "-vf", vf,
                    "-c:v", "mpeg4", "-q:v", "2", path], check=True)


class TestSceneTweak(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-seam-")
        self.F = os.path.join(self.tmp, "film")
        os.makedirs(os.path.join(self.F, "renders"))
        self.timing = {"DUR": 6, "cuts": [0, 2, 4, 6], "words": [{"line": 1, "text": "a", "start": 0.5, "end": 0.7},
                                                              {"line": 2, "text": "b", "start": 2.5, "end": 2.7},
                                                              {"line": 3, "text": "c", "start": 4.5, "end": 4.7}]}
        self.seams = {"seams": [{"cut": 1, "t": 2, "elements": [{"name": "phone", "box": [40, 40, 60, 60], "state": "home"}]},
                                {"cut": 2, "t": 4, "elements": [{"name": "phone", "box": [40, 40, 60, 60], "state": "home"}]}]}
        self.save("timing.json", self.timing)
        self.save("seams.json", self.seams)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def save(self, name, data):
        with open(os.path.join(self.F, name), "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def act(self, actions):
        p = os.path.join(self.F, "qa", "tweak.json")
        with open(p, encoding="utf-8") as fh:
            rec = json.load(fh)
        rec["actions"] = actions
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(rec, fh)

    def ids(self, r, failed=True):
        return sorted(r["failed"]) if failed else sorted(c["id"] for c in r["checks"])

    def test_the_seam_record(self):
        rec = scene_tweak.prepare(self.F, [2])
        self.assertEqual(rec["touched_cuts"], [1, 2])
        self.assertEqual(scene_tweak.validate_seams(self.seams, self.timing["cuts"]), [])
        bad = {"seams": [{"cut": 1, "t": 2.5, "elements": [{"name": "phone", "box": [1, 2]}]}, {"cut": 3, "t": 6}]}
        probs = scene_tweak.validate_seams(bad, self.timing["cuts"])
        self.assertEqual(len(probs), 4, probs)
        self.assertTrue(any("every inner cut" in x for x in probs), probs)
        self.assertTrue(scene_tweak.validate_seams({"seams": []}, self.timing["cuts"]), "an empty record fails")

    def test_a_matched_seam_and_a_false_match(self):
        scene_tweak.prepare(self.F, [2])
        self.act({"1": "matched", "2": "matched"})
        self.assertNotIn("seam-actions", scene_tweak.check(self.F)["failed"])
        self.seams["seams"][1]["elements"][0]["box"] = [120, 40, 60, 60]
        self.save("seams.json", self.seams)
        self.assertIn("seam-actions", scene_tweak.check(self.F)["failed"], "a changed hand-off cannot claim matched")

    def test_an_updated_neighbour(self):
        scene_tweak.prepare(self.F, [2])
        self.seams["seams"][1]["elements"][0]["box"] = [120, 40, 60, 60]
        self.save("seams.json", self.seams)
        self.act({"1": "matched", "2": "updated_neighbour"})
        r = scene_tweak.check(self.F)
        self.assertNotIn("seam-actions", r["failed"])
        self.assertEqual(r["tweak"]["actions"]["2"], {"action": "updated_neighbour", "entry_changed": True})
        self.act({"1": "updated_neighbour", "2": "updated_neighbour"})
        self.assertIn("seam-actions", scene_tweak.check(self.F)["failed"], "an unchanged entry cannot claim updated_neighbour")

    def test_a_length_change_keeps_later_scenes_locked(self):
        scene_tweak.prepare(self.F, [2])
        self.act({"1": "matched", "2": "matched"})
        t = json.loads(json.dumps(self.timing))
        t["words"][1]["start"] = 2.9  # inside scene 2: the scene absorbs it
        self.save("timing.json", t)
        self.assertNotIn("timing-locked", scene_tweak.check(self.F)["failed"])
        t["cuts"] = [0, 2, 4.4, 6]  # scene 2 grew: scene 3 would shift
        self.save("timing.json", t)
        self.assertIn("timing-locked", scene_tweak.check(self.F)["failed"])
        t["cuts"] = [0, 2, 4, 6]
        t["words"][2]["start"] = 4.9  # a word in an untouched scene moved
        self.save("timing.json", t)
        self.assertIn("timing-locked", scene_tweak.check(self.F)["failed"])

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (seam frame checks)")
    def test_an_untouched_scene_change_is_caught(self):
        steady = [(40, 40, 60, 60, 0, 6)]
        make_video(os.path.join(self.F, "renders", "last-passed.mp4"), steady)
        self.save(os.path.join("renders", "last-passed.json"), {"cuts": self.timing["cuts"]})
        scene_tweak.prepare(self.F, [1])
        self.act({"1": "matched"})
        make_video(os.path.join(self.F, "renders", "video.mp4"), steady + [(150, 20, 150, 140, 0, 2)])  # scene 1 only
        r = scene_tweak.check(self.F)
        self.assertNotIn("untouched-scenes", r["failed"])
        self.assertNotIn("seam-frames", r["failed"])
        make_video(os.path.join(self.F, "renders", "video.mp4"), steady + [(150, 20, 150, 140, 4, 6)])  # scene 3 changed
        self.assertIn("untouched-scenes", scene_tweak.check(self.F)["failed"])

    @unittest.skipUnless(HAS_FFMPEG, "SKIPPED: ffmpeg not found (seam frame checks)")
    def test_a_jump_at_a_touched_seam_is_caught(self):
        make_video(os.path.join(self.F, "renders", "video.mp4"), [(40, 40, 60, 60, 0, 6)])
        scene_tweak.prepare(self.F, [1])
        self.act({"1": "matched"})
        make_video(os.path.join(self.F, "renders", "video.mp4"), [(40, 40, 60, 60, 0, 2), (200, 100, 60, 60, 2, 6)])
        self.assertIn("seam-frames", scene_tweak.check(self.F)["failed"])


APPROVED = '''
const PI = Math.PI;
function render(t) {
  const tk = K(t, [[1.0, [-3.0, 0, 0]], [2.3, [0, 0, 0], "o"], [5.0, [0.1, 0, 0], "lin"]]);
  const ry = K(t, [[1.0, 0.4], [2.3, 0, "o"], [6.0, 0.02, "lin"], [7.0, -PI, "io"], [8.0, -PI + 0.03, "lin"]]);
  place(ticket, tk, [0, ry, Math.sin(t * 0.8) * 0.008]);
  const es = K(t, [[9.0, 0], [9.75, 1, "ob"]]);
  place(eight, [0, 0.2, 0.1], [0, K(t, [[9.0, -2.4], [12.0, 0.06, "o"]]), 0], Math.max(es, 0.0001));
  const ok = K(t, [[13.0, 0], [13.75, 1, "ob"]]);
  const phi = Math.sin(t * 3.9) * 0.022;
  const sh = hitEnv(t, 9) * 0.008 * shakeK;
  cam.position.set(Math.sin(t * 0.37) * 0.035 + Math.sin(t * 71.0) * sh, 0, 5.9);
  setScreen(phone, T.homeIdle, 1, T.homeDone, K(t, [[14.0, 0], [14.5, 1, "io"]]));
  const out = K(t, [[20.0, [0, 0, 0]], [20.95, [-9.5, 0, 0], "i2"]]);
}
'''
NEVER = {
    "elastic": 'const a = K(t, [[1, 0], [2, 1, "elastic"]]);',
    "screen cross-fade": 'setScreen(phone, T.home, 1, T.ticket, K(t, [[1, 0], [1.5, 1, "io"]]));',
    "ob over twice": 'const a = K(t, [[1, 0], [2, 1, "ob"]]); const b = K(t, [[3, 0], [4, 1, "ob"]]); const c = K(t, [[5, 0], [6, 1, "ob"]]);',
    "random jitter": "o.position.x = Math.random() * 0.01;",
}


class TestMotionLint(unittest.TestCase):
    def lint(self, src):
        d = tempfile.mkdtemp(prefix="pv-lint-")
        try:
            p = os.path.join(d, "film.js")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write(src)
            return motion_lint.verdict(motion_lint.lint(p))
        finally:
            shutil.rmtree(d)

    def test_the_approved_patterns_pass(self):
        self.assertEqual(self.lint(APPROVED), [])

    def test_each_never_list_item_fails_for_its_own_reason(self):
        tag = {"elastic": "EASE", "screen cross-fade": "XFADE", "ob over twice": "EASE obx3", "random jitter": "NONDETERMINISM"}
        for name, line in NEVER.items():
            with self.subTest(name):
                fails = self.lint("function render(t) {\n  " + line + "\n}\n")
                self.assertTrue(any(f.startswith(tag[name]) for f in fails), f"{name}: {fails}")


class TestBrandAssets(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-asset-")
        self.F = os.path.join(self.tmp, "film")
        os.makedirs(os.path.join(self.F, "assets", "tex"))
        self.staged = os.path.join(self.tmp, "staged.png")
        with open(self.staged, "wb") as fh:
            fh.write(b"the demo's own glow fan art")
        self.sha = hashlib.sha256(b"the demo's own glow fan art").hexdigest()
        self.row = {"name": "Glow Fan icon", "key": "media:feature-icon",
                    "texture": "assets/tex/glowfan-icon.png", "window": [42, 46]}
        self.staged_idx = {self.row["key"]: {"key": self.row["key"], "file": self.staged, "sha256": self.sha}}
        self.src = 'const T = { featureIcon: "assets/tex/glowfan-icon.png" };'

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def put(self, data):
        with open(os.path.join(self.F, self.row["texture"]), "wb") as fh:
            fh.write(data)

    def test_the_staged_file_passes(self):
        self.put(b"the demo's own glow fan art")
        ok, value, _ = required_assets.asset_file(self.F, self.row, self.staged_idx, self.src)
        self.assertTrue(ok, value)

    def test_a_mislabelled_file_is_caught(self):
        self.put(b"a different picture saved under the icon's name")
        ok, value, _ = required_assets.asset_file(self.F, self.row, self.staged_idx, self.src)
        self.assertFalse(ok)
        self.assertNotEqual(value["sha256"], value["staged_sha256"])

    def test_a_recorded_cut_passes_and_a_forged_record_does_not(self):
        self.put(b"alpha cut of the art")
        got = hashlib.sha256(b"alpha cut of the art").hexdigest()
        side = os.path.join(self.F, self.row["texture"] + ".prep.json")
        with open(side, "w", encoding="utf-8") as fh:
            json.dump({"source_sha256": self.sha, "sha256": got}, fh)
        tex = os.path.join(self.F, self.row["texture"])
        self.assertTrue(required_assets.asset_file(self.F, self.row, self.staged_idx, self.src, rederive=lambda s, r: tex)[0])
        other = os.path.join(self.tmp, "other.png")
        with open(other, "wb") as fh:
            fh.write(b"a different cut")
        self.assertFalse(required_assets.asset_file(self.F, self.row, self.staged_idx, self.src, rederive=lambda s, r: other)[0])

    def test_a_texture_the_film_never_loads_fails(self):
        self.put(b"the demo's own glow fan art")
        self.assertFalse(required_assets.asset_file(self.F, self.row, self.staged_idx, "drawCanvasIcon();")[0])


class TestBriefChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-brief-")
        os.makedirs(os.path.join(self.tmp, "sources", "db"))
        with open(os.path.join(self.tmp, "sources", "db", "sections.json"), "w", encoding="utf-8") as fh:
            json.dump([{"label": "Glow Fan"}, {"label": "Photo Wall"}, {"label": "Admission"}], fh)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def check(self, coverage, sig, recreate=""):
        txt = ("## 4. Video-worthy moments\n\n### Demo coverage\n\n| Demo section (label) | In the film: shot # | Or left out because |\n|---|---|---|\n"
               + coverage + "\n## 7. Asset inventory\n\n**Signature brand assets** (required)\n\n| Name | Media key or file | Staging reference | Must appear |\n"
               "|---|---|---|---|\n" + sig + "\n**Recreate in code**\n| Item | Why | Ref |\n|---|---|---|\n" + recreate + "\n## 8. Source tags\n")
        p = os.path.join(self.tmp, "BRIEF.md")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(txt)
        return {c["id"]: c["pass"] for c in text_check.brief(p)}

    def test_every_demo_section_must_be_listed(self):
        sig = "| Glow Fan icon | media:feature-icon | placeBrandIcon | 42-46 s |\n"
        r = self.check("| Glow Fan | 5 | |\n| Photo Wall | 7 | |\n", sig)
        self.assertFalse(r["demo-coverage"], "Admission is missing")
        r = self.check("| Glow Fan | 5 | |\n| Photo Wall | 7 | |\n| Admission | | length (PA-2) |\n", sig)
        self.assertTrue(r["demo-coverage"])
        self.assertTrue(r["signature-assets"])
        self.assertTrue(r["brand-assets-not-recreated"])

    def test_signature_assets_are_required_and_never_recreated(self):
        cov = "| Glow Fan | 5 | |\n| Photo Wall | 7 | |\n| Admission | 2 | |\n"
        self.assertFalse(self.check(cov, "")["signature-assets"])
        sig = "| Glow Fan icon | media:feature-icon | placeBrandIcon | 42-46 s |\n"
        self.assertFalse(self.check(cov, sig, "| Glow Fan icon | simpler | none |\n")["brand-assets-not-recreated"])


class TestTopTierRunFixes(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-top-tier-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_jobs_output_dir_inside_the_project_is_accepted(self):
        root = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(root, ".git"))
        out = os.path.join(root, ".agentic", "bakeoff", "run")
        job = os.path.join(self.tmp, "job.json")
        with open(job, "w", encoding="utf-8") as fh:
            json.dump({"output_dir": out}, fh)
        self.assertEqual(write_guard.check_out_for(os.path.join(out, "sources", "previews"), [root], job)[0],
                         os.path.join(out, "sources", "previews"))
        self.assertEqual(write_guard.check_out_for(os.path.join(out, "scan.json"), [root], job, is_file=True)[1], [])
        with self.assertRaises(SystemExit):
            write_guard.check_out_for(os.path.join(root, "elsewhere"), [root], job)

    def test_skill_version_is_the_skills_own_last_commit(self):
        repo = os.path.join(self.tmp, "repo")
        sk = os.path.join(repo, "skills", "x")
        os.makedirs(sk)
        g = lambda *a: subprocess.run(["git", "-C", repo, *a], capture_output=True, text=True, check=True).stdout.strip()
        g("init", "-q")
        g("config", "user.email", "test@example.com")
        g("config", "user.name", "test")
        open(os.path.join(sk, "SKILL.md"), "w").close()
        g("add", ".")
        g("commit", "-q", "-m", "skill")
        first = g("rev-parse", "HEAD")
        open(os.path.join(repo, "other.txt"), "w").close()
        g("add", ".")
        g("commit", "-q", "-m", "other")
        old = promo.SKILL
        try:
            promo.SKILL = sk
            self.assertEqual(promo.skill_version(), first)
        finally:
            promo.SKILL = old

    def test_the_starter_dims_the_stage_under_the_end_card(self):
        with open(os.path.join(SKILL, "templates", "film.starter.js"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("bgU.uFade.value = 0.3 + 0.7 * fx.stageFade", src)
        self.assertIn("c * uFade", src)

    def test_no_doc_names_the_deprecated_inspect(self):
        for f in ("SKILL.md", "references/qa.md"):
            with open(os.path.join(SKILL, f), encoding="utf-8") as fh:
                self.assertNotIn("$HF inspect", fh.read(), f)

    def test_the_engine_fixture_labels_are_the_size_a_new_film_uses(self):
        import engine_check
        import new_film
        settings = {"look": {"client": {}}, "cuts": {"horizontal": {"width": 1920, "height": 1080, "caption_px": 54,
                                                                    "caption_band_top": 900, "caption_band_height": 180}}}
        self.assertEqual(engine_check.LOOK["label_px"], new_film.film_look(settings, "horizontal", self.tmp)["label_px"])

    def test_the_default_builders(self):
        bm = promo.load_json(promo.DEFAULTS)["builder_model"]
        self.assertEqual((bm["brief"], bm["build"], bm["revision"]), ("top", "top", "tweak"))


if __name__ == "__main__":
    unittest.main()
