"""The motion trace (house taste MO-6): each object's world transform sampled from the film's own seek, then gated on
the approved motion numbers. Probe films are tiny three.js pages; the approved films are traced when present.
Needs node, Chrome and numpy (CI installs them, and a project's CI wrapper fails when they are missing)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts", "qa"))
sys.path.insert(0, os.path.join(SKILL, "tests"))
from pinned_three import three_build, three_ready  # noqa: E402
TRACE = os.path.join(SKILL, "scripts", "qa", "trace.mjs")

try:
    import numpy  # noqa: F401
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


def chrome():
    for c in (os.environ.get("CHROME_BIN"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium"), shutil.which("chromium-browser")):
        if c and os.path.isfile(c):
            return c
    return None


READY = HAS_NUMPY and shutil.which("node") and three_ready() and chrome()
WHY = "SKIPPED: the motion trace needs numpy, node, Chrome and three.js (a checkout's node_modules, else npm to fetch the pinned one)"

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script type="importmap">{"imports": {"three": "./vendor/three/three.module.js"}}</script></head>
<body><div id="stage" data-width="1920" data-height="1080"></div><div class="lbl" id="l1">LABEL</div>
<script>
let done; window.__film = { ready: new Promise(function (r) { done = r; }), resolve: done, render: null, time: 0 };
</script>
<script type="module" src="src/film.js"></script></body></html>"""

FILM = """import * as THREE from "three";
const PI = Math.PI;
const E = { lin: (x) => x, io: (x) => (x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2), o: (x) => 1 - Math.pow(1 - x, 3),
  ob: (x) => { const c = 1.3; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); } };
function K(t, keys) {
  if (t <= keys[0][0]) return keys[0][1];
  for (let i = 1; i < keys.length; i++) { const [t1, v1, e] = keys[i]; if (t <= t1) { const [t0, v0] = keys[i - 1];
    const u = E[e || "io"]((t - t0) / (t1 - t0)); return v0 + (v1 - v0) * u; } }
  return keys[keys.length - 1][1];
}
const scene = new THREE.Scene();
const cam = new THREE.PerspectiveCamera(32, 1920 / 1080, 0.1, 100);
cam.position.set(0, 0, 5.9); cam.lookAt(0, -0.12, 0);
const box = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 0.1), new THREE.MeshBasicMaterial());
box.name = "box"; scene.add(box);
const lbl = document.getElementById("l1");
window.__pvScene = scene; window.__pvCamera = cam;
__BODY__
window.__film.render = (t) => { move(t); scene.updateMatrixWorld(); cam.updateMatrixWorld(); };
window.__film.resolve();
"""

PROBES = {
    "a spin written through a named constant": "const SPIN = 2.0; function move(t) { box.rotation.y = SPIN * t; }",
    "a shake written as t*2*20": "function move(t) { box.position.x = Math.sin(t * 2 * 20) * 0.05; }",
    "a shake through const ph = t*40": "function move(t) { const ph = t * 40; box.position.y = Math.sin(ph) * 0.04; }",
    "a camera shake on a parameter named time": "function move(time) { cam.position.x = Math.sin(time * 40) * 0.03; }",
    "a 96x96 element spinning at 2 rad/s": "box.scale.setScalar(0.3); function move(t) { box.rotation.z = 2 * t; }",
    "a 6 px shake at 40 rad/s": "function move(t) { box.position.x = Math.sin(40 * t) * (6 / 320); }",
    "12.6 rad in 1.15 s": 'function move(t) { box.rotation.y = K(t, [[1, 0], [2.15, 12.6, "io"]]); }',
    "a steady 3.6 rad/s spin": "function move(t) { box.rotation.y = 3.6 * t; }",
    "a move arriving at full speed into a hold": 'function move(t) { box.position.x = K(t, [[1, -1.5], [1.6, 0, "lin"], [5, 0]]); }',
    "a label shaking 8 px at 40 rad/s": 'function move(t) { lbl.style.transform = `translate3d(${(Math.sin(40 * t) * 8).toFixed(2)}px,0,0)`; }',
    "a camera roll shake": "function move(t) { cam.rotation.z = Math.sin(40 * t) * 0.02; }",
    "a camera look shake": "function move(t) { cam.lookAt(Math.sin(40 * t) * 0.06, -0.12, 0); }",
    "a camera move arriving at full speed into a hold": 'function move(t) { cam.position.x = K(t, [[1, -1.5], [1.6, 0, "lin"], [5, 0]]); }',
}
ALLOWED = {
    "the turn-over: pi in 1 s io": 'function move(t) { box.rotation.y = K(t, [[1, 0], [2, PI, "io"]]); }',
    "the icon pop-in and yaw settle": ('function move(t) { box.scale.setScalar(Math.max(K(t, [[1, 0], [1.75, 1, "ob"]]), 1e-4));'
                                       ' box.rotation.y = K(t, [[1, -2.4], [4, 0.06, "o"]]); }'),
    "the 0.008 beat kick": "function move(t) { cam.position.x = Math.sin(t * 71) * 0.008; cam.position.y = Math.cos(t * 83) * 0.008; }",
    "a hung ticket's swing": "function move(t) { box.rotation.z = Math.sin(t * 3.9) * 0.022 * Math.max(0, (4 - t) / 4); }",
    "an entrance then a drift": 'function move(t) { box.position.x = K(t, [[0.5, -3], [1.8, 0, "o"], [6, 0.1, "lin"]]); }',
    "a slow camera sway": "function move(t) { cam.position.set(Math.sin(t * 0.37) * 0.035, Math.sin(t * 0.29 + 1.3) * 0.022, 5.9); }",
    "a label settling in": ('function move(t) { const u = Math.min(1, Math.max(0, (t - 1) / 0.65)); '
                            'lbl.style.transform = `translate3d(0,${(22 * Math.pow(1 - u, 3)).toFixed(2)}px,0)`; }'),
}


@unittest.skipUnless(READY, WHY)
class TestMotionTrace(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pv-trace-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def film(self, body):
        d = os.path.join(self.tmp, "film")
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(os.path.join(d, "src"))
        os.makedirs(os.path.join(d, "vendor", "three"))
        for f in ("three.module.js", "three.core.js"):
            if os.path.isfile(os.path.join(three_build(), f)):
                shutil.copy(os.path.join(three_build(), f), os.path.join(d, "vendor", "three", f))
        with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(PAGE)
        with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
            fh.write(FILM.replace("__BODY__", body))
        return d

    def trace(self, body, duration=6):
        import motion_trace
        out = os.path.join(self.tmp, "trace.json")
        r = subprocess.run(["node", TRACE, "--film", self.film(body), "--duration", str(duration), "--out", out],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return motion_trace.analyse(motion_trace.load(out))

    def test_every_never_list_probe_fails(self):
        for name, body in PROBES.items():
            with self.subTest(name):
                self.assertTrue(self.trace(body)["fails"], name)

    def test_the_approved_motion_passes(self):
        for name, body in ALLOWED.items():
            with self.subTest(name):
                r = self.trace(body)
                self.assertEqual(r["fails"], [], (name, r["fails"]))

    def traced(self, body, duration):
        import motion_trace
        out = os.path.join(self.tmp, "trace.json")
        r = subprocess.run(["node", TRACE, "--film", self.film(body), "--duration", str(duration), "--out", out],
                           capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return motion_trace.load(out)

    def test_a_recorded_exception_passes_the_gate_inside_it_only(self):
        import motion_trace
        tr = self.traced('function move(t) { box.rotation.y = K(t, [[2, 0], [3, 12.6, "io"]]); }', 6)
        self.assertTrue(motion_trace.analyse(tr)["fails"])
        r = motion_trace.analyse(tr, [(1.9, 3.1, "box")])
        self.assertEqual(r["fails"], [])
        self.assertGreaterEqual(r["excepted"]["seconds"], 1.2)
        self.assertTrue(motion_trace.analyse(tr, [(4.0, 5.0, "box")])["fails"])
        self.assertTrue(motion_trace.analyse(tr, [(1.9, 2.5, "box")])["fails"])
        self.assertTrue(motion_trace.analyse(tr, [(1.9, 3.1, "camera")])["fails"])

    def test_tiny_windows_do_not_hide_a_long_spin(self):
        import motion_trace
        tr = self.traced("function move(t) { box.rotation.y = 3 * Math.min(Math.max(t - 20, 0), 8.1); }", 30)
        windows = [(t, t + 0.07, "box") for t in (21.7, 23.6, 25.5, 27.4)]
        fails = motion_trace.analyse(tr, windows)["fails"]
        self.assertTrue([f for f in fails if f.startswith("SPIN box")], fails)

    def test_a_window_inside_a_longer_spin_leaves_the_spin_on_both_sides_measured(self):
        import motion_trace
        tr = self.traced("function move(t) { box.rotation.y = 1.2 * Math.min(Math.max(t - 2.1, 0), 7.7); }", 10)
        fails = motion_trace.analyse(tr, [(2.0, 6.0, "box")])["fails"]
        self.assertTrue([f for f in fails if f.startswith("SPIN box")], fails)

    def test_an_exception_exempts_only_its_own_object_and_what_it_carries(self):
        import motion_trace
        body = ('const other = new THREE.Mesh(new THREE.BoxGeometry(1, 1, 0.1), new THREE.MeshBasicMaterial()); other.name = "other";'
                ' other.position.x = 1.5; scene.add(other);'
                ' const kid = new THREE.Mesh(new THREE.BoxGeometry(0.2, 0.2, 0.1), new THREE.MeshBasicMaterial()); kid.name = "kid";'
                ' kid.position.y = 0.4; box.add(kid);'
                ' function move(t) { const a = K(t, [[2, 0], [3, 12.6, "io"]]); box.rotation.y = a; other.rotation.y = a; }')
        tr = self.traced(body, 6)
        fails = motion_trace.analyse(tr, [(1.9, 3.1, "box")])["fails"]
        self.assertTrue([f for f in fails if " other:" in f], fails)
        self.assertEqual([f for f in fails if " box:" in f or " kid:" in f], [], fails)

    def test_a_film_that_does_not_expose_its_scene_fails(self):
        d = self.film("function move(t) {}")
        p = os.path.join(d, "src", "film.js")
        with open(p, encoding="utf-8") as fh:
            src = fh.read().replace("window.__pvScene = scene; window.__pvCamera = cam;", "")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(src)
        r = subprocess.run(["node", TRACE, "--film", d, "--duration", "2", "--out", os.path.join(self.tmp, "t.json")],
                           capture_output=True, text=True, timeout=300)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("__pvScene", r.stderr)


class TestStaticLintKeepsOnlyDecidableChecks(unittest.TestCase):
    def lint(self, body):
        import motion_lint
        d = tempfile.mkdtemp(prefix="pv-lint-")
        try:
            p = os.path.join(d, "film.js")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("function render(t) {\n  " + body + "\n}\n")
            return motion_lint.verdict(motion_lint.lint(p))
        finally:
            shutil.rmtree(d)

    def test_captions_and_comments_with_never_list_words_pass(self):
        for body in ('caption.textContent = "Spring tour 2027";', 'title.textContent = "Bounce back stronger";',
                     'note.textContent = "Pay by card or crypto";', "// crypto wallets are not part of this film\nconst a = 1;",
                     "/* Math.random() is never used here */ const b = 2;", "const label = 'new Date() at the door';"):
            with self.subTest(body):
                self.assertEqual(self.lint(body), [], body)

    def test_randomness_and_clocks_fail(self):
        for body in ("o.x = Math.random();", "const n = Date.now();", "const d = new Date();", "const p = performance.now();",
                     "crypto.getRandomValues(buf);", 'o.x = Math["random"]();'):
            with self.subTest(body):
                self.assertTrue(self.lint(body), body)

    def test_eases_must_resolve_to_the_allowlist(self):
        for body in ('K(t, [[1, 0], [2, 1, fast ? "elastic" : "io"]]);', 'K(t, [[1, 0], [2, 1, "elastic"]]);',
                     'K(t, [[1, 0], [2, 1, EASE]]);'):
            with self.subTest(body):
                self.assertTrue(self.lint(body), body)
        self.assertEqual(self.lint('K(t, [[1, 0], [2, 1, "o"]]); K(t, [[3, 0], [4, 1, "io"]]);'), [])


if __name__ == "__main__":
    unittest.main()
