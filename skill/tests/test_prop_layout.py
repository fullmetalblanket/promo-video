"""Named objects on the contact-sheet frames (prop_layout.py, CO-7 and CO-1): each kept away from the frame edge and from
every other, group balance on every contact frame, and the stage kit's no-app sign placed clear of the phone on both cuts,
measured in a real trace. Standard library; the trace tests need node, Chrome and three.js."""
import array
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for d in ("", "qa"):
    sys.path.insert(0, os.path.join(SKILL, "scripts", d))
import prop_layout  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "tests"))
from test_house_rules import TRACE_FILM, chrome, three_build, three_ready  # noqa: E402


def prop(name, box, over=(), inside=(), bleed=False, n=90, shown=1):
    data = base64.b64encode(array.array("f", [*box, shown] * n).tobytes()).decode("ascii")
    return {"name": name, "over": list(over), "inside": list(inside), "bleed": bleed, "data": data}


def trace(*props, size=(1920, 1080)):
    return {"fps": 30, "width": size[0], "height": size[1], "stage": {"props": list(props)}}


ITEM, PHONE = [240, 70, 800, 840], [1330, 105, 1680, 810]


class TestNamedObjectsStayClearOfTheEdgeAndEachOther(unittest.TestCase):
    def rows(self, *props, times=(1.0, 2.0), size=(1920, 1080)):
        return {r["id"]: r for r in prop_layout.rows(trace(*props, size=size), times)}

    def test_a_centred_group_with_a_sign_in_the_gap_passes(self):
        got = self.rows(prop("item", ITEM), prop("no-app", [905, 300, 1225, 620]), prop("phone", PHONE))
        self.assertTrue(got["prop-margins"]["pass"] and got["prop-overlap"]["pass"], got)
        self.assertEqual(got["prop-margins"]["value"]["objects"], ["item", "no-app", "phone"])

    def test_a_sign_against_the_edge_and_under_the_phone_fails_both(self):
        # the stage's first film: its sign sat 6 px in from the right edge, the phone over 86 px of it
        got = self.rows(prop("item", ITEM), prop("no-app", [1608, 380, 1914, 686]), prop("phone", [1380, 150, 1694, 850]))
        self.assertFalse(got["prop-margins"]["pass"])
        self.assertEqual(got["prop-margins"]["value"][0]["margins_px"], {"right": 6})
        self.assertFalse(got["prop-overlap"]["pass"])
        self.assertEqual((got["prop-overlap"]["value"][0]["objects"], got["prop-overlap"]["value"][0]["overlap_px"]), (["no-app", "phone"], [86, 306]))

    def test_the_margin_is_three_percent_of_each_side(self):
        self.assertTrue(self.rows(prop("item", [58, 33, 800, 840]))["prop-margins"]["pass"])
        self.assertFalse(self.rows(prop("item", [56, 33, 800, 840]))["prop-margins"]["pass"])
        self.assertFalse(self.rows(prop("item", [58, 30, 800, 840]))["prop-margins"]["pass"])
        tall = self.rows(prop("item", [33, 58, 800, 1800]), size=(1080, 1920))
        self.assertTrue(tall["prop-margins"]["pass"], "32 px from the sides and 58 px from the top on a 1080x1920 cut")

    def test_a_declared_overlap_an_object_inside_another_and_a_bleed_are_allowed(self):
        got = self.rows(prop("item", ITEM), prop("chip", [600, 600, 700, 700], inside=["item"]),
                        prop("phone", [700, 200, 1000, 800], over=["item"]), prop("wall", [-200, -50, 2100, 500], bleed=True, over=["item", "phone", "chip"]))
        self.assertTrue(got["prop-overlap"]["pass"] and got["prop-margins"]["pass"], got)
        self.assertFalse(self.rows(prop("item", ITEM), prop("phone", [700, 200, 1000, 800]))["prop-overlap"]["pass"])

    def test_hidden_and_off_frame_objects_are_left_alone(self):
        got = self.rows(prop("item", ITEM), prop("card", [1900, 200, 2300, 600], shown=0), prop("late", [2000, 200, 2400, 600]))
        self.assertTrue(got["prop-margins"]["pass"], got)

    def test_naming_nothing_is_not_measured_but_only_warns_for_an_older_film(self):
        got = prop_layout.rows(trace(), [1.0])
        self.assertEqual([(r["pass"], r["value"][:12]) for r in got], [(False, "not measured")] * 2)
        checks, warnings = prop_layout.evaluate(trace(), [1.0], older=True)
        self.assertEqual((checks, [w["id"] for w in warnings]), ([], ["prop-margins", "prop-overlap"]))

    def test_only_the_named_frames_are_measured(self):
        late = prop("no-app", [1608, 380, 1914, 686])
        late["data"] = base64.b64encode(array.array("f", [0, 0, 0, 0, 0] * 60 + [1608, 380, 1914, 686, 1] * 30).tobytes()).decode("ascii")
        self.assertTrue(prop_layout.rows(trace(prop("item", ITEM), late), [1.0])[0]["pass"])
        self.assertFalse(prop_layout.rows(trace(prop("item", ITEM), late), [1.0, 2.5])[0]["pass"])


class TestATimedOutTraceLeavesNothingRunning(unittest.TestCase):
    def test_the_whole_process_group_is_stopped(self):
        import signal
        import time
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-group-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        pidfile = os.path.join(tmp, "child.pid")
        # a parent that ignores SIGTERM and starts a child that sleeps: a stand-in for node and the Chrome it started
        script = ("import os, signal, subprocess, sys, time\n"
                  "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                  "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                  f"open({pidfile!r}, 'w').write(str(c.pid))\n"
                  "time.sleep(60)\n")
        code, err = run_group([sys.executable, "-c", script], timeout=2, grace=1)
        self.assertIsNone(code)
        self.assertIn("timed out", err)
        with open(pidfile, encoding="utf-8") as fh:
            child = int(fh.read())
        for _ in range(30):
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(child, signal.SIGKILL)
            self.fail("the child the timed-out process started was left running")

    def test_a_run_that_finishes_gives_its_code_and_stderr(self):
        code, err = run_group([sys.executable, "-c", "import sys; sys.stderr.write('done'); sys.exit(3)"], timeout=20)
        self.assertEqual((code, err), (3, "done"))


class TestGroupBalanceOnEveryContactFrame(unittest.TestCase):
    ROWS = {4.0: {"t": 4.0, "objects": [(400, 1500)], "left_margin": 400, "right_margin": 419},
            6.6: {"t": 6.6, "objects": [(240, 1914)], "left_margin": 240, "right_margin": 5},
            9.0: {"t": 9.0, "objects": []}}

    def test_a_frame_only_on_the_contact_sheet_is_measured_too(self):
        # the frame at 6.6 s appeared on the contact sheet yet was never measured: the layout times alone passed
        self.assertTrue(prop_layout.balance(self.ROWS, [4.0], [], 1920, 0.05)[0])
        ok, value = prop_layout.balance(self.ROWS, [4.0], [6.6, 9.0], 1920, 0.05)
        self.assertFalse(ok)
        self.assertEqual([(r["t"], r.get("from")) for r in value], [(4.0, None), (6.6, "contact"), (9.0, "contact")])

    def test_an_older_film_warns_for_a_frame_only_on_the_contact_sheet(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
        import run_qa
        ok, value = prop_layout.balance(self.ROWS, [4.0], [6.6, 9.0], 1920, 0.05)
        new, warned = run_qa.balance_row(ok, value, 96, older=False)
        self.assertEqual(([r["pass"] for r in new], warned), ([False], []), "a new film fails")
        old, warned = run_qa.balance_row(ok, value, 96, older=True)
        self.assertEqual([(r["id"], r["pass"]) for r in old], [("group-balance", True)], "an approved older film still passes QA")
        self.assertEqual([(w["id"], [x["t"] for x in w["value"]]) for w in warned], [("group-balance", [6.6])])
        self.assertIn("older film", warned[0]["note"])
        # its own layout times still gate, and so does a frame that was never made
        rows = {**self.ROWS, 4.0: {"t": 4.0, "objects": [(100, 1500)], "left_margin": 100, "right_margin": 419}}
        ok, value = prop_layout.balance(rows, [4.0], [6.6], 1920, 0.05)
        self.assertEqual([r["pass"] for r in run_qa.balance_row(ok, value, 96, older=True)[0]], [False])
        self.assertEqual([r["pass"] for r in run_qa.balance_row(False, {"note": "not measured: no mask frame at 7.7 s"}, 96, older=True)[0]], [False])
        # frames that could not all be made: the rows that exist would read as a contact-only failure, and must not
        ok, value = prop_layout.balance(self.ROWS, [4.0], [6.6, 9.0], 1920, 0.05)
        row, warned = run_qa.balance_row(ok, value, 96, older=True, measured=False)
        self.assertEqual(([r["pass"] for r in row], warned), ([False], []), "a missing frame is a failure for an older film too")
        self.assertIn("not measured", row[0]["value"]["note"])
        self.assertEqual([r["pass"] for r in run_qa.balance_row(True, value, 96, older=False, measured=False)[0]], [False])

    def test_no_layout_time_is_not_planned_and_a_missing_frame_is_not_measured(self):
        self.assertEqual(prop_layout.balance(self.ROWS, [], [6.6], 1920, 0.05), (False, "not planned"))
        ok, value = prop_layout.balance(self.ROWS, [4.0], [7.7], 1920, 0.05)
        self.assertEqual((ok, value["note"]), (False, "not measured: no mask frame at 7.7 s"))


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script type="importmap">{"imports": {"three": "./vendor/three/three.module.js"}}</script></head>
<body><div id="stage" data-width="__W__" data-height="__H__"></div>
<script>
let done; window.__film = { ready: new Promise(function (r) { done = r; }), resolve: done, render: null, time: 0 };
</script>
<script type="module" src="src/film.js"></script></body></html>"""

# the stage-kit trace film of test_house_rules (its scene, camera and phone screen), with an item, the phone named, and
# the kit's own no-app sign; the camera is set for the cut
SETUP = """const W = __W__, H = __H__;
cam.fov = W > H ? 32 : 52; cam.aspect = W / H; cam.updateProjectionMatrix();
floor.visible = false; wall.visible = false;
const item = markProp(new THREE.Mesh(new THREE.PlaneGeometry(1.6, 2.2), new THREE.MeshBasicMaterial()), "item");
markProp(phone, "phone");
const glow = new THREE.Mesh(new THREE.PlaneGeometry(9, 9), new THREE.MeshBasicMaterial({ blending: THREE.AdditiveBlending, transparent: true }));
phone.add(glow);
scene.add(item);
const sign = makeNoAppSign([new THREE.Texture(), new THREE.Texture()]); scene.add(sign.group);"""
MOVE = """if (W > H) { item.position.set(-1.6, 0.1, 0); phone.position.set(1.9, 0.1, 0.3); phone.scale.setScalar(0.9); }
  else { item.position.set(0, 1.25, 0); item.scale.setScalar(0.8); phone.position.set(0.45, -0.55, 0.3); phone.scale.setScalar(0.56); }
  cam.updateMatrixWorld(); scene.updateMatrixWorld(true);
  sign.update(t, 0.2, 4.8);
  __PLACE__
  scene.updateMatrixWorld(true);"""
SIGN_FILM = (TRACE_FILM.replace("import { makePhoneScreen,", "import { makePhoneScreen, makeNoAppSign, markProp,")
             .replace("__SETUP__", SETUP).replace("__MOVE__", MOVE))


CHROME_NOT_STARTED = "Chrome did not start"


def run_group(argv, timeout, grace=5):
    """(exit code, stderr) of `argv` run as its own process group. On a timeout the whole group is sent SIGTERM (the
    trace's own handler then stops its Chrome), given `grace` s, then SIGKILL: killing node alone would leave the
    Chrome it started running. Returns code None when it timed out."""
    import signal
    p = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        _, err = p.communicate(timeout=timeout)
        return p.returncode, err
    except subprocess.TimeoutExpired:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(p.pid, sig)
            except ProcessLookupError:
                break
            try:
                p.communicate(timeout=grace)
                break
            except subprocess.TimeoutExpired:
                continue
        return None, f"timed out after {timeout} s; its process group was stopped"


def traced(test, film_js, size, extra=()):
    d = os.path.join(test.tmp, "film")
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "src"))
    os.makedirs(os.path.join(d, "vendor", "three"))
    for f in ("three.module.js", "three.core.js"):
        if os.path.isfile(os.path.join(three_build(), f)):
            shutil.copy(os.path.join(three_build(), f), os.path.join(d, "vendor", "three", f))
    shutil.copy(os.path.join(SKILL, "templates", "stage-kit.js"), os.path.join(d, "src"))
    for src, name in extra:
        shutil.copy(src, os.path.join(d, "src", name))
    with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(PAGE.replace("__W__", str(size[0])).replace("__H__", str(size[1])))
    with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
        fh.write(film_js.replace("__W__", str(size[0])).replace("__H__", str(size[1])))
    out = os.path.join(test.tmp, "trace.json")
    argv = ["node", os.path.join(SKILL, "scripts", "qa", "trace.mjs"), "--film", d, "--duration", "5", "--out", out]
    code, err = run_group(argv, 300)
    if code != 0 and CHROME_NOT_STARTED in (err or ""):
        # Chrome sometimes fails to come up at all on a loaded machine, before the film is read (the motion trace's
        # own tests show the same on the code before these): one more try, for that message only
        code, err = run_group(argv, 300)
    test.assertEqual(code, 0, err[-2000:])
    with open(out, encoding="utf-8") as fh:
        return json.load(fh)


@unittest.skipUnless(shutil.which("node") and three_ready() and chrome(),
                     "SKIPPED: the stage trace needs node, Chrome and three.js (a checkout's node_modules, else npm to fetch the pinned one)")
class TestTheNoAppSignIsPlacedClear(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-props-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def rows(self, place, size):
        tr = traced(self, SIGN_FILM.replace("__PLACE__", place), size)
        self.assertEqual(sorted(p["name"] for p in tr["stage"]["props"]), ["item", "no-app", "phone"])
        return tr, {r["id"]: r for r in prop_layout.rows(tr, [2.0, 3.0])}

    def box(self, tr, name, t=2.0):
        p = next(p for p in prop_layout.props_of(tr) if p["name"] == name)
        return list(p["rows"][int(t * 30)])[:4]

    def test_between_item_and_phone_in_landscape(self):
        tr, got = self.rows('sign.place(cam, W, H, [item, phone], { prefer: "between" });', (1920, 1080))
        self.assertTrue(got["prop-margins"]["pass"] and got["prop-overlap"]["pass"], got)
        item, sign, phone = (self.box(tr, n) for n in ("item", "no-app", "phone"))
        self.assertTrue(item[2] < sign[0] and sign[2] < phone[0], (item, sign, phone))
        self.assertAlmostEqual(sign[0] - item[2], phone[0] - sign[2], delta=8, msg="the middle of the gap")
        self.assertLess(phone[2] - phone[0], 400, "the phone's additive glow is not part of its box")

    def test_beside_the_phone_in_portrait(self):
        tr, got = self.rows('sign.place(cam, W, H, [phone], { prefer: "left", axis: "x", band: phone });', (1080, 1920))
        self.assertTrue(got["prop-margins"]["pass"] and got["prop-overlap"]["pass"], got)
        sign, phone = self.box(tr, "no-app"), self.box(tr, "phone")
        self.assertLess(sign[2], phone[0])
        self.assertGreaterEqual(sign[0], 0.03 * 1080)
        self.assertAlmostEqual((sign[1] + sign[3]) / 2, (phone[1] + phone[3]) / 2, delta=30, msg="level with the phone")

    def test_a_sign_put_by_hand_under_the_phone_at_the_edge_fails(self):
        _, got = self.rows("sign.group.position.set(2.75, 0.5, 0.4); sign.group.scale.setScalar(0.4);", (1920, 1080))
        self.assertFalse(got["prop-margins"]["pass"], got["prop-margins"]["value"])
        self.assertFalse(got["prop-overlap"]["pass"], got["prop-overlap"]["value"])


if __name__ == "__main__":
    unittest.main()
