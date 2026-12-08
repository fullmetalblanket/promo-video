"""Page ownership anchored in the bucket, the engine and package pins, hash-pinned Python environments, the Gemini key
kept out of the film, the trace sandbox, and the input-hardening fixes (standard library only; the trace case needs
node and Chrome, the decompression case Pillow)."""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "tests"))
import projects  # noqa: E402
for d in ("scripts", "scripts/qa", "scripts/film", "scripts/brief", "scripts/audio", "scripts/publish", "tests"):
    sys.path.insert(0, os.path.join(SKILL, d))
import promo  # noqa: E402

PROMO = os.path.join(SKILL, "scripts", "promo.py")


class TestEngineAndPackagePins(unittest.TestCase):
    def test_headless_mode_refuses_npx_and_needs_hyperframes_bin(self):
        env = {k: v for k, v in os.environ.items() if k != "HYPERFRAMES_BIN"}
        r = subprocess.run([sys.executable, "-c", "import promo; promo.hf()"], cwd=os.path.join(SKILL, "scripts"),
                           env={**env, "PROMOSKILL_HEADLESS": "1"}, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("HYPERFRAMES_BIN", r.stderr)
        r = subprocess.run([sys.executable, "-c", "import promo; print(promo.hf())"], cwd=os.path.join(SKILL, "scripts"),
                           env={**env, "PROMOSKILL_HEADLESS": "1", "HYPERFRAMES_BIN": "/opt/hf/bin/hyperframes"}, capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "/opt/hf/bin/hyperframes")
        for script in (["film", "drafts.py"], ["qa", "engine_check.py"]):
            with self.subTest(script[-1]):
                d = tempfile.mkdtemp(prefix="pv-eng-")
                try:
                    with open(os.path.join(d, "timing.json"), "w", encoding="utf-8") as fh:
                        json.dump({"cuts": [0, 2, 4], "DUR": 4}, fh)
                    r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", *script), "--film", d], capture_output=True, text=True,
                                       env={**env, "PROMOSKILL_HEADLESS": "1"}, timeout=60)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("HYPERFRAMES_BIN", r.stderr)
                finally:
                    shutil.rmtree(d)

    def test_three_and_gsap_are_pinned_and_a_tampered_pack_is_refused(self):
        import new_film
        self.assertEqual(sorted(new_film.PINS), ["gsap", "three"])
        for name, (version, integrity) in new_film.PINS.items():
            self.assertRegex(version, r"^\d+\.\d+\.\d+$", name)
            self.assertTrue(integrity.startswith("sha512-"), name)
        d = tempfile.mkdtemp(prefix="pv-pack-")
        try:
            tgz = os.path.join(d, "three-0.184.0.tgz")
            with open(tgz, "wb") as fh:
                fh.write(b"not the published tarball")
            with self.assertRaises(SystemExit):
                new_film.verify_pack(tgz, new_film.PINS["three"][1])
        finally:
            shutil.rmtree(d)


class TestPythonEnvironmentsAreHashPinned(unittest.TestCase):
    def test_every_requirements_file_pins_and_hashes_every_package(self):
        import pyrun
        req = os.path.join(SKILL, "requirements")
        files = sorted(f for f in os.listdir(req) if f.startswith("requirements-") and f.endswith(".txt"))
        self.assertTrue({"requirements-numpy.txt", "requirements-numpy-pillow.txt", "requirements-numpy-opencv.txt",
                         "requirements-google-auth.txt", "requirements-google-genai.txt"} <= set(files), files)
        for f in files:
            with self.subTest(f):
                self.assertEqual(pyrun.unhashed(os.path.join(req, f)), [])

    def test_a_requirements_file_without_hashes_is_refused(self):
        import pyrun
        d = tempfile.mkdtemp(prefix="pv-req-")
        try:
            p = os.path.join(d, "requirements-bad.txt")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("numpy==2.4.6\n")
            self.assertEqual(pyrun.unhashed(p), ["numpy==2.4.6"])
            with self.assertRaises(SystemExit):
                pyrun.ensure(p)
        finally:
            shutil.rmtree(d)

    def _planted(self, d, python_body):
        """A ready-looking environment for the numpy set under d/venvs, as a step could plant it."""
        req = os.path.join(SKILL, "requirements", "requirements-numpy.txt")
        with open(req, "rb") as fh:
            venv = os.path.join(d, "venvs", "numpy-" + hashlib.sha256(fh.read()).hexdigest()[:16])
        os.makedirs(os.path.join(venv, "bin"))
        os.makedirs(os.path.join(venv, "lib"))
        open(os.path.join(venv, ".ok"), "w").close()
        py = os.path.join(venv, "bin", "python")
        if python_body is None:
            os.symlink(sys.executable, py)
        else:
            with open(py, "w", encoding="utf-8") as fh:
                fh.write(python_body)
            os.chmod(py, 0o755)
        return os.path.join(d, "venvs")

    @unittest.skipIf(os.geteuid() == 0, "the planted environment would be root-owned")
    def test_a_headless_never_runs_an_environment_a_step_planted(self):
        d = tempfile.mkdtemp(prefix="pv-venv-")
        try:
            marker = os.path.join(d, "ran")
            venvs = self._planted(d, f"#!/bin/sh\ntouch {marker}\n")
            r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "pyrun.py"), "numpy", "-c", "pass"],
                               capture_output=True, text=True,
                               env={**os.environ, "PROMOSKILL_HEADLESS": "1", "PROMOSKILL_VENV_DIR": venvs})
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("prebuilt", r.stderr)
            self.assertFalse(os.path.exists(marker))
        finally:
            shutil.rmtree(d)

    def test_the_environment_python_ignores_a_planted_user_site(self):
        d = tempfile.mkdtemp(prefix="pv-usersite-")
        try:
            home = os.path.join(d, "home")
            env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}
            env["HOME"] = home
            site_dir = subprocess.run([sys.executable, "-c", "import site; print(site.getusersitepackages())"],
                                      capture_output=True, text=True, env=env, check=True).stdout.strip()
            self.assertTrue(site_dir.startswith(home), site_dir)
            os.makedirs(site_dir)
            marker = os.path.join(d, "pth-ran")
            with open(os.path.join(site_dir, "planted.pth"), "w", encoding="utf-8") as fh:
                fh.write(f"import os; open({marker!r}, 'w').close()\n")
            env["PROMOSKILL_VENV_DIR"] = self._planted(d, None)
            script = os.path.join(SKILL, "scripts", "safe_io.py")
            r = subprocess.run([sys.executable, "-s", os.path.join(SKILL, "scripts", "pyrun.py"), "numpy", script],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertFalse(os.path.exists(marker), "the environment's python loaded the planted user-site .pth")
        finally:
            shutil.rmtree(d)

    def test_no_script_or_doc_installs_unpinned_packages(self):
        hits = []
        for dp, _, fs in os.walk(SKILL):
            if "/tests" in dp or "__pycache__" in dp:
                continue
            for f in fs:
                if f.endswith((".py", ".md", ".mjs", ".sh", ".json")):
                    with open(os.path.join(dp, f), encoding="utf-8", errors="ignore") as fh:
                        for n, line in enumerate(fh, 1):
                            if "uv run" in line and "--with " in line:
                                hits.append(f"{os.path.relpath(os.path.join(dp, f), SKILL)}:{n}")
        self.assertEqual(hits, [])


class TestGeminiKeyStaysOutOfTheFilm(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-key-"))
        self.out = os.path.join(self.tmp, "out")
        self.keyfile = os.path.join(self.tmp, "secrets", "gemini.env")
        os.makedirs(os.path.dirname(self.keyfile))
        with open(self.keyfile, "w", encoding="utf-8") as fh:
            fh.write("GEMINI_API_KEY=test-key-not-real\n")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": self.out, "title": "Acme",
                    "page": {"name": "acme"}, "voice": {"provider": "gemini"}, "credentials": {"gemini_env": self.keyfile},
                    "review": {"gates": {g: False for g in promo.GATES} | {"music": True, "voice": True}}}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


    def test_a_key_file_inside_the_output_folder_is_refused(self):
        self.job["credentials"]["gemini_env"] = os.path.join(self.out, "gemini.env")
        self.assertTrue(any("gemini_env" in e for e in promo.validate(self.job)))


def chrome():
    for c in (os.environ.get("CHROME_BIN"), "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              shutil.which("google-chrome"), shutil.which("google-chrome-stable"), shutil.which("chromium")):
        if c and os.path.isfile(c):
            return c
    return None


@unittest.skipUnless(shutil.which("node") and chrome(), "SKIPPED: the trace sandbox needs node and Chrome")
class TestTraceSandbox(unittest.TestCase):
    def test_dotfiles_and_the_network_are_out_of_reach(self):
        d = tempfile.mkdtemp(prefix="pv-sandbox-")
        try:
            os.makedirs(os.path.join(d, "src"))
            with open(os.path.join(d, ".env"), "w", encoding="utf-8") as fh:
                fh.write("GEMINI_API_KEY=test-key-not-real\n")
            with open(os.path.join(d, "index.html"), "w", encoding="utf-8") as fh:
                fh.write('<!doctype html><html><body><div class="lbl" id="probe"></div><script>let done; window.__film = '
                         '{ ready: new Promise(function (r) { done = r; }), resolve: done, render: null, time: 0 };</script>'
                         '<script type="module" src="src/film.js"></script></body></html>')
            with open(os.path.join(d, "src", "film.js"), "w", encoding="utf-8") as fh:
                fh.write("""const r = async (u, o) => { try { const x = await fetch(u, o); return String(x.status || "opaque"); } catch { return "blocked"; } };
const env = await r("/.env"), dots = await r("/src/../.env"), bad = await r("/%E0%A4%A");
const ext = await r("http://example.com/", { mode: "no-cors" }), ip = await r("http://1.1.1.1/", { mode: "no-cors" });
document.getElementById("probe").id = ["env", env, "dots", dots, "bad", bad, "ext", ext, "ip", ip].join("-");
window.__pvScene = { traverse() {}, updateMatrixWorld() {}, position: { constructor: Object }, quaternion: { constructor: Object } };
window.__pvCamera = { updateMatrixWorld() {}, getWorldPosition() {}, getWorldQuaternion() {} };
window.__film.render = () => {};
window.__film.resolve();
""")
            out = os.path.join(d, "..", os.path.basename(d) + "-trace.json")
            r = subprocess.run(["node", os.path.join(SKILL, "scripts", "qa", "trace.mjs"), "--film", d, "--duration", "0.1", "--out", out],
                               capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr[-1500:])
            with open(out, encoding="utf-8") as fh:
                name = json.load(fh)["labels"][0]["name"]
            os.remove(out)
            got = dict(zip(name.split("-")[::2], name.split("-")[1::2]))
            self.assertEqual(got["env"], "404", got)
            self.assertEqual(got["dots"], "404", got)
            self.assertIn(got["bad"], ("400", "404"), got)
            self.assertEqual(got["ext"], "blocked", got)
            self.assertEqual(got["ip"], "blocked", got)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestInputHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-hard-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_a_decompression_bomb_image_is_skipped(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("SKIPPED: Pillow not installed")
        import materials
        folder = os.path.join(self.tmp, "in")
        os.makedirs(folder)
        Image.new("1", (20000, 20000)).save(os.path.join(folder, "bomb.png"), optimize=True)
        job = {"schema": 1, "demo": {"slug": "a"}, "project_root": self.tmp, "output_dir": os.path.join(self.tmp, "out"), "title": "A",
               "page": {"name": "a"}, "sources": {"folders": [folder]}}
        _, res = materials.build(job)
        row = res["materials"][0]
        self.assertEqual(row["status"], "skipped", row)
        self.assertIn("decompression", row["reason"].lower())

    def test_xlsx_cells_parse_in_linear_time(self):
        import materials
        bad = "<worksheet><sheetData><row>" + "<c r='A1'>" * 20000 + "</row></sheetData></worksheet>"
        p = os.path.join(self.tmp, "slow.xlsx")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook><sheets><sheet name="S" sheetId="1"/></sheets></workbook>')
            z.writestr("xl/worksheets/sheet1.xml", bad)
        t0 = time.time()
        materials.sections(p, "xlsx")
        self.assertLess(time.time() - t0, 3.0)

    def test_extract_text_caps_zip_members(self):
        import extract_text
        p = os.path.join(self.tmp, "big.docx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", "<w:document>" + "a" * (extract_text.MAX_MEMBER + 10) + "</w:document>")
        with self.assertRaises(ValueError):
            extract_text.from_zip(p)


    def test_a_workbook_sheet_list_parses_in_linear_time(self):
        import materials
        p = os.path.join(self.tmp, "sheets.xlsx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/workbook.xml", "<workbook><sheets>" + "<sheet " * 60000 + "</sheets></workbook>")
            z.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData></sheetData></worksheet>")
        t0 = time.time()
        materials.sections(p, "xlsx")
        self.assertLess(time.time() - t0, 3.0)
        q = os.path.join(self.tmp, "named.xlsx")
        with zipfile.ZipFile(q, "w") as z:
            z.writestr("xl/workbook.xml", '<workbook><sheets><sheet name="Prices" sheetId="1" r:id="rId1"/>'
                                          '<sheet sheetId="2" name="Dates"/></sheets></workbook>')
            z.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
            z.writestr("xl/worksheets/sheet2.xml", "<worksheet/>")
        self.assertEqual([w for w, _ in materials.sections(q, "xlsx")], ['sheet "Prices"', 'sheet "Dates"'])

    def test_one_oversized_zip_member_is_refused(self):
        import materials
        p = os.path.join(self.tmp, "big.docx")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("word/document.xml", "<w:document>" + "a" * (20 * 1024 * 1024 + 10) + "</w:document>")
        with self.assertRaises(ValueError):
            materials.safe_zip(p)

    def test_the_trace_browser_has_no_webrtc_leak_and_sandboxes_outside_linux_ci(self):
        with open(os.path.join(SKILL, "scripts", "qa", "trace.mjs"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("--force-webrtc-ip-handling-policy=disable_non_proxied_udp", src)
        self.assertIn('process.platform === "linux"', src[src.index("--no-sandbox") - 200:src.index("--no-sandbox")])
        self.assertIn("O_NOFOLLOW", src)
        self.assertIn("fstatSync", src)

    def test_the_sandbox_is_off_only_in_ci_and_headless_mode_never_traces_as_root(self):
        with open(os.path.join(SKILL, "scripts", "qa", "trace.mjs"), encoding="utf-8") as fh:
            src = fh.read()
        cond = src[src.index("--no-sandbox") - 120:src.index("--no-sandbox")]
        self.assertIn('PROMOSKILL_TRACE_NO_SANDBOX === "1"', cond, "only the CI wrapper's explicit switch turns it off")
        self.assertNotIn("process.env.CI", cond, "a stray CI variable must not turn the sandbox off")
        self.assertNotIn("getuid", cond, "root alone must not turn the sandbox off")
        i = src.index('PROMOSKILL_HEADLESS === "1"')
        self.assertIn("getuid", src[i - 200:i + 200])
        self.assertIn("PROMOSKILL_TRACE_NO_SANDBOX", src[i - 200:i + 400], "a headless host never runs without the sandbox")

    def test_a_gemini_prompt_over_5000_bytes_is_refused(self):
        p = os.path.join(self.tmp, "prompt.txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("a" * 5001)
        r = subprocess.run(["node", os.path.join(SKILL, "scripts", "audio", "gemini_tts.mjs"), "--env", "env", "--usage",
                            os.path.join(self.tmp, "u.jsonl"), "--model", "m", "--voice", "Kore", "--prompt", p, "--out",
                            os.path.join(self.tmp, "o.wav")], capture_output=True, text=True, timeout=60,
                           env={**os.environ, "GEMINI_API_KEY": "test-key-not-real"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("5000", r.stderr)

    def test_regenerate_lines_are_deduplicated_and_capped_at_the_script(self):
        job = {"schema": 1, "demo": {"slug": "a"}, "project_root": self.tmp, "output_dir": os.path.join(self.tmp, "out"),
               "title": "A", "page": {"name": "a"}}
        H = promo.paths(job)["horizontal"]
        os.makedirs(H)
        with open(os.path.join(H, "user_script.txt"), "w", encoding="utf-8") as fh:
            fh.write("One.\n\nTwo.\n\nThree.\n")
        self.assertEqual(promo.regen_lines(job, [2, 2, {"line": 2, "text": "Too."}, 3, 3]), [{"line": 2, "text": "Too."}, 3])
        for bad in ([4], [1, 2, 3, 1, 2, 3, 99]):
            with self.subTest(bad), self.assertRaises(SystemExit):
                promo.regen_lines(job, bad)


class TestDriveConfigAndCapturePlan(unittest.TestCase):
    """A capture plan (written by the brief agent) copies only the project's own non-secret files. (The Drive copy and
    its rclone config are the brand pack's Drive adapter's, tested with it.)"""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-drive-"))
        self.root = os.path.join(self.tmp, "repo")
        self.out = os.path.join(self.tmp, "out")
        self.sec = os.path.join(self.tmp, "secrets")
        for d in (os.path.join(self.root, ".claude"), os.path.join(self.root, "docs"), self.out, self.sec):
            os.makedirs(d)
        self.conf = os.path.join(self.sec, "rclone.conf")
        for f in (self.conf, os.path.join(self.root, ".claude", "rclone.conf"), os.path.join(self.root, ".env"),
                  os.path.join(self.root, "docs", "server.pem"), os.path.join(self.root, "docs", "logo.png"),
                  os.path.join(self.tmp, "outside.png")):
            with open(f, "w", encoding="utf-8") as fh:
                fh.write("x")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out, "title": "Acme",
                    "page": {"name": "acme"}, "sources": {"drive_folder_id": "1AbCdEfGhIjKlMnOp_q-r"},
                    "credentials": {"rclone_config": self.conf, "gcloud_config": os.path.join(self.sec, "gcloud")}}
        self.jp = os.path.join(self.tmp, "job.json")
        self.write_job()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_job(self):
        with open(self.jp, "w", encoding="utf-8") as fh:
            json.dump(self.job, fh)

    def errs(self, headless=False):
        old = os.environ.pop("PROMOSKILL_HEADLESS", None)
        try:
            if headless:
                os.environ["PROMOSKILL_HEADLESS"] = "1"
            return [e for e in promo.validate(self.job) if "rclone_config" in e]
        finally:
            os.environ.pop("PROMOSKILL_HEADLESS", None)
            if old is not None:
                os.environ["PROMOSKILL_HEADLESS"] = old

    def capture(self, **plan):
        p = os.path.join(self.tmp, "plan.json")
        with open(p, "w", encoding="utf-8") as fh:
            json.dump(plan, fh)
        return subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "brief", "stage_capture.py"), "--plan", p, "--root",
                               self.root, "--out", self.out, "--job", self.jp, "--overwrite"], capture_output=True, text=True)

    def test_a_capture_plan_copies_only_the_projects_own_non_secret_files(self):
        r = self.capture(assets=[{"src": "docs/logo.png", "name": "logo.png", "description": "Logo"}])
        self.assertEqual(r.returncode, 0, r.stderr)
        bad = [".claude/rclone.conf", ".env", "docs/server.pem", os.path.join(self.tmp, "outside.png"), self.conf,
               "docs/../../outside.png"]
        for src in bad:
            for plan in ({"assets": [{"src": src, "name": "x.png"}]}, {"font_files": [src]}, {"visible_text_from": src}):
                with self.subTest(src=src, key=next(iter(plan))):
                    r = self.capture(**plan)
                    self.assertNotEqual(r.returncode, 0)
                    self.assertIn("refusing", r.stderr)
        copied = os.listdir(os.path.join(self.out, "capture", "assets"))
        self.assertEqual(copied, ["logo.png"])

    def test_cloud_tts_accepts_only_a_service_account_or_compute_engine_credential(self):
        import cloud_tts

        def fake(module, name="Credentials"):
            return type(name, (), {"__module__": module})()
        for ok in (fake("google.oauth2.service_account"), fake("google.auth.compute_engine.credentials")):
            self.assertIsNone(cloud_tts.credential_kind_refusal(ok))
        for bad in (fake("google.oauth2.credentials"), fake("google.auth.external_account"),
                    fake("google.auth.impersonated_credentials"), fake("somewhere.else")):
            with self.subTest(type(bad).__module__):
                self.assertIsNotNone(cloud_tts.credential_kind_refusal(bad))

    def test_cloud_tts_never_voices_the_credential_file_or_a_headless_plain_folder(self):
        film = os.path.join(self.tmp, "out", "videos", "x-promo")
        key_dir = os.path.join(self.tmp, "plain", "key")
        for d in (os.path.join(film, "voice-work"), key_dir):
            os.makedirs(d)
        sa = os.path.join(film, "sa.json")
        key = os.path.join(key_dir, "tts.json")
        for p in (sa, key):
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"type": "service_account"}, fh)
        tts = [sys.executable, os.path.join(SKILL, "scripts", "audio", "cloud_tts.py"), "--voice", "Algieba"]
        env = {k: v for k, v in os.environ.items() if k != "GOOGLE_APPLICATION_CREDENTIALS"} | {"HOME": self.tmp}
        out = os.path.join(film, "voice-work", "t.wav")
        for args, e, says in ((["--text", sa, "--out", out, "--root", film, "--credentials", sa], env, "TTS credential file"),
                              (["--text", sa, "--out", out, "--root", film], env | {"GOOGLE_APPLICATION_CREDENTIALS": sa}, "TTS credential file"),
                              (["--text", key, "--out", os.path.join(key_dir, "t.wav"), "--root", key_dir], env | {"PROMOSKILL_HEADLESS": "1"},
                               "plain/ folder")):
            with self.subTest(args=args):
                r = subprocess.run(tts + args, capture_output=True, text=True, env=e, timeout=60)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(says, r.stderr)


class TestFilmLengthIsBounded(unittest.TestCase):
    """plan.json is written by the script agent: its last cut never sets how much music Lyria makes."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-len-"))
        self.out = os.path.join(self.tmp, "out")
        self.job = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": self.out, "title": "Acme",
                    "page": {"name": "acme"}, "mode": "auto", "credentials": {"gemini_env": "env"}}
        self.jp = os.path.join(self.tmp, "job.json")
        with open(self.jp, "w", encoding="utf-8") as fh:
            json.dump(self.job, fh)
        H = promo.paths(self.job)["horizontal"]
        os.makedirs(H)
        with open(os.path.join(H, "plan.json"), "w", encoding="utf-8") as fh:
            json.dump({"cuts": [0, 10, 5000]}, fh)
        with open(os.path.join(H, "user_script.txt"), "w", encoding="utf-8") as fh:
            fh.write("A finished line.\n\nThe closing line.\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


    def test_lyria_refuses_an_overlong_total_before_anything_else(self):
        r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "lyria_realtime.py"), "--env", "/nonexistent",
                            "--usage", os.path.join(self.tmp, "u.jsonl"), "--out", os.path.join(self.tmp, "x.wav"), "--seed", "1",
                            "--total", "5000"], capture_output=True, text=True, timeout=60)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--total", r.stderr)


# every variable a pack's adapter declares (pack.json adapters, env): a credential no step agent may see
ADAPTER_VARS = tuple(sorted({n for b in os.listdir(promo.packs.packs_dir()) if os.path.isfile(os.path.join(promo.packs.packs_dir(), b, "pack.json"))
                             for a in promo.packs.load_brand({"pack": {"brand": b}})["pack"].get("adapters") or []
                             for n in a.get("env") or []}))


class TestStepAgentsGetNoCredentials(unittest.TestCase):
    """A step agent (kind: agent) reads untrusted material: no credential, key path or credential flag reaches it in any
    round, mode, gate set or reopened state. TTS, Lyria, the DB export and the Drive copy run only in plain steps the
    host runs."""

    FLAGS = ("--gcloud-config", "--credentials", "--account", "--env", "CLOUDSDK_CONFIG", "GOOGLE_APPLICATION_CREDENTIALS",
             "--config", "rclone.conf", "rclone", *ADAPTER_VARS, "DATABASE_URL", "PGHOST", "PGUSER", "PGPASSWORD",
             "PGDATABASE", "PGSERVICE", "PGPASSFILE", "gcloud", "export_demo.py")

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-agentcred-"))
        self.out = os.path.join(self.tmp, "out")
        sec = os.path.join(self.tmp, "secrets")
        os.makedirs(sec)
        self.keyfile = os.path.join(sec, "gemini.env")
        self.sa = os.path.join(sec, "tts-sa.json")
        self.gcfg = os.path.join(sec, "gcloud")
        os.makedirs(os.path.join(self.tmp, "repo"))
        os.makedirs(self.gcfg)
        with open(self.keyfile, "w", encoding="utf-8") as fh:
            fh.write("GEMINI_API_KEY=test-key-not-real\n")
        with open(self.sa, "w", encoding="utf-8") as fh:
            json.dump({"type": "service_account", "client_email": "tts-only@sa.example.invalid"}, fh)
        self.prior = os.path.join(self.tmp, "inputs", "prior-promo", "earlier-script.txt")
        os.makedirs(os.path.dirname(self.prior))
        with open(self.prior, "w", encoding="utf-8") as fh:
            fh.write("An invented opening line.\n\nPowered by Studio 5.\n")
        os.makedirs(os.path.join(self.out, "sources", "db"))
        for name in ("sections.json", "content.json", "media.json"):
            with open(os.path.join(self.out, "sources", "db", name), "w", encoding="utf-8") as fh:
                fh.write("[]\n")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def job(self, provider, mode, gates=None):
        j = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": os.path.join(self.tmp, "repo"), "output_dir": self.out, "title": "Acme",
             "page": {"name": "acme"}, "voice": {"provider": provider}, "mode": mode,
             "sources": {"drive_folder_id": "1AbCdEfGhIjKlMnOp_q-r", "prior_promo": {"script": self.prior}},
             "credentials": {"gemini_env": self.keyfile, "google_application_credentials": self.sa, "gcloud_config": self.gcfg,
                             "gcloud_account": "publisher@sa.example.invalid"}}
        if gates is not None:
            j["review"] = {"gates": {g: gates for g in promo.GATES}}
        return j

    def states(self, job, rnd):
        """Every state a step spec reads: plain, a regenerate, a scene tweak, the direction and fetch parts done, chosen
        options, and the brief fetch done (what back_to, reopen and revision rounds leave behind)."""
        base = {"steps": {}, "round": rnd, "job_path": os.path.join(self.tmp, "job.json"),
                "notes_for": {str(rnd): ["voice", "voiceover", "music"]}}
        yield base
        if rnd:
            yield dict(base, regenerate={"round": rnd, "lines": [2]})
            yield dict(base, tweak={"round": rnd, "scenes": {"horizontal": [2], "vertical": [1]}, "stage": "render"})
            yield dict(base, directed={s: rnd for s in promo.DIRECTED_STEPS})
            # notes aimed at the script, the brief written in an earlier round: the script step reads the demo data
            # and the prior script itself
            brief_done = {"brief": {"status": "done", "round": 0, "at": "2026-01-01T00:00:00Z"}}
            yield dict(base, notes_for={str(rnd): ["script"]}, steps=brief_done, script_brief_at="2026-01-01T00:00:00Z")
            yield dict(base, notes_for={str(rnd): ["script"]}, steps=brief_done)
            yield dict(base, steps=brief_done, script_brief_at="2026-01-01T00:00:00Z", script_notes=[])
        yield dict(base, steps={"brief": {"status": "fetched", "round": rnd}})

    def specs(self, job, rnd):
        if rnd:
            os.makedirs(os.path.join(self.out, "rounds", f"r{rnd}"), exist_ok=True)
            with open(os.path.join(self.out, "rounds", f"r{rnd}", "notes.md"), "w", encoding="utf-8") as fh:
                fh.write("warmer voice, slower music\n")
        for st in self.states(job, rnd):
            for sid in promo.step_ids(job):
                if not sid.startswith("review:"):
                    yield sid, promo.step_spec(sid, job, json.loads(json.dumps(st)))


    def test_tts_uses_its_own_credential_never_the_publishing_gcloud_config(self):
        job = self.job("google-cloud-tts", "gated")
        argv = promo.tts_argv(job, "Algieba", "t.txt", "o.wav", "audio")
        self.assertEqual(argv[argv.index("--credentials") + 1], self.sa)
        del job["credentials"]["google_application_credentials"]
        argv = promo.tts_argv(job, "Algieba", "t.txt", "o.wav", "audio")
        for bad in ("--gcloud-config", "--account", self.gcfg):
            self.assertNotIn(bad, argv)
        job = self.job("google-cloud-tts", "gated")
        with open(self.sa, "w", encoding="utf-8") as fh:
            json.dump({"type": "service_account", "client_email": "publisher@sa.example.invalid"}, fh)
        self.assertTrue(any("google_application_credentials" in e for e in promo.validate(job)))
        job["credentials"]["google_application_credentials"] = os.path.join(self.out, "sa.json")
        self.assertTrue(any("google_application_credentials" in e for e in promo.validate(job)))

    def test_cloud_tts_refuses_the_gcloud_config_and_a_personal_login(self):
        home = os.path.join(self.tmp, "home")
        os.makedirs(os.path.join(home, ".config", "gcloud"))
        with open(os.path.join(home, ".config", "gcloud", "application_default_credentials.json"), "w", encoding="utf-8") as fh:
            json.dump({"type": "authorized_user", "client_id": "x", "refresh_token": "test-token"}, fh)
        user = os.path.join(self.tmp, "user.json")
        with open(user, "w", encoding="utf-8") as fh:
            json.dump({"type": "authorized_user"}, fh)
        text = os.path.join(self.tmp, "o", "t.txt")
        os.makedirs(os.path.dirname(text))
        with open(text, "w", encoding="utf-8") as fh:
            fh.write("hello")
        base = [sys.executable, os.path.join(SKILL, "scripts", "audio", "cloud_tts.py"), "--voice", "Algieba", "--text", text,
                "--out", os.path.join(self.tmp, "o", "voice-work", "t.wav")]
        env = {k: v for k, v in os.environ.items() if k != "GOOGLE_APPLICATION_CREDENTIALS"} | {"HOME": home}
        for extra, e, says in ((["--gcloud-config", self.gcfg, "--account", "a@sa.example.invalid"], env, "unrecognized arguments"),
                               ([], env, "personal"), (["--credentials", user], env, "service-account"),
                               ([], env | {"GOOGLE_APPLICATION_CREDENTIALS": user}, "service-account")):
            with self.subTest(extra=extra, gac=e.get("GOOGLE_APPLICATION_CREDENTIALS")):
                r = subprocess.run(base + extra, capture_output=True, text=True, env=e, timeout=60)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(says, r.stderr)


SECRET = "GEMINI_API_KEY=test-key-not-real\n"


class TestPlantedLinksInPlainSteps(unittest.TestCase):
    """Plain steps run with credentials on files step agents can write: a symlink or hardlink an agent plants at an
    input is never read, and one planted at an output is replaced, never written through."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-links-"))
        self.out = os.path.join(self.tmp, "out")
        self.H = os.path.join(self.out, "videos", "acme-promo")
        for d in ("voice-work", "voice-samples", "music-work"):
            os.makedirs(os.path.join(self.H, d))
        self.secret = os.path.join(self.tmp, "secrets", "key.env")
        os.makedirs(os.path.dirname(self.secret))
        with open(self.secret, "w", encoding="utf-8") as fh:
            fh.write(SECRET)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def plant(self, path, kind):
        if os.path.lexists(path):
            os.remove(path)
        (os.symlink if kind == "symlink" else os.link)(self.secret, path)

    def secret_intact(self):
        with open(self.secret, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), SECRET, "the planted target was never written")

    def run_refused(self, argv, kind, **env):
        r = subprocess.run(argv, capture_output=True, text=True, timeout=120, env={**os.environ, **env})
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(kind, r.stderr)
        return r

    def test_tts_and_music_inputs_are_never_followed(self):
        A = os.path.join(SKILL, "scripts", "audio")
        cases = [
            ("script-spoken.txt", lambda p: [sys.executable, os.path.join(A, "cloud_tts.py"), "--voice", "Algieba", "--text", p,
                                             "--out", os.path.join(self.H, "voice-work", "take1.wav"), "--root", self.H]),
            ("prompt.txt", lambda p: ["node", os.path.join(A, "gemini_tts.mjs"), "--env", "env", "--usage",
                                      os.path.join(self.H, "usage.jsonl"), "--model", "m", "--voice", "Kore", "--prompt", p,
                                      "--out", os.path.join(self.H, "voice-work", "take1.wav"), "--root", self.H]),
            ("sections.json", lambda p: [sys.executable, os.path.join(A, "lyria_realtime.py"), "--env", "env", "--usage",
                                         os.path.join(self.H, "usage.jsonl"), "--out", os.path.join(self.H, "music-work", "t.wav"),
                                         "--seed", "1", "--total", "10", "--sections", p, "--root", self.H]),
        ]
        for name, argv in cases:
            for kind in ("symlink", "hardlink"):
                with self.subTest(name=name, kind=kind):
                    p = os.path.join(self.H, "voice-work", name)
                    self.plant(p, kind)
                    self.run_refused(argv(p), kind, GEMINI_API_KEY="test-key-not-real", HOME=self.tmp)

    def test_option_texts_are_read_and_written_safely(self):
        script = os.path.join(self.H, "user_script.txt")
        opts = [sys.executable, os.path.join(SKILL, "scripts", "audio", "options.py"), "voice-text", "--film", self.H]
        for kind in ("symlink", "hardlink"):
            with self.subTest(input="user_script.txt", kind=kind):
                self.plant(script, kind)
                self.run_refused(opts, kind)
            with self.subTest(input="direction file", kind=kind):
                with open(script + ".new", "w", encoding="utf-8") as fh:
                    fh.write("The show ends.\n\nPowered by Studio 5.\n")
                os.replace(script + ".new", script)
                d = os.path.join(self.H, "voice-samples", "direction-r1.txt")
                self.plant(d, kind)
                self.run_refused(opts + ["--direction-file", d], kind)
                os.remove(d)
            with self.subTest(output="line1.txt", kind=kind):
                out = os.path.join(self.H, "voice-samples", "line1.txt")
                self.plant(out, kind)
                r = subprocess.run(opts, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertFalse(os.path.islink(out))
                self.assertEqual(os.stat(out).st_nlink, 1)
                self.secret_intact()

    def test_splice_texts_reads_the_script_safely(self):
        script = os.path.join(self.H, "user_script.txt")
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                self.plant(script, kind)
                self.run_refused([sys.executable, os.path.join(SKILL, "scripts", "audio", "splice_lines.py"), "texts", "--film",
                                  self.H, "--round", "1", "--lines", "[1]"], kind)

    def test_tts_and_music_outputs_replace_a_planted_link(self):
        import cloud_tts
        import lyria_realtime
        import wave as _wave
        buf = io.BytesIO()
        with _wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\0\0" * 2400)
        for kind in ("symlink", "hardlink"):
            with self.subTest(output="usage.jsonl", kind=kind):
                u = os.path.join(self.H, "usage.jsonl")
                self.plant(u, kind)
                with self.assertRaises(SystemExit):
                    cloud_tts.log_usage(self.H, {"kind": "tts"})
                self.secret_intact()
                os.remove(u)
            with self.subTest(output="lyria wav", kind=kind):
                t = os.path.join(self.H, "music-work", "seed-1.wav")
                self.plant(t, kind)
                lyria_realtime.save_wav(t, b"\0\0\0\0" * 100, self.H)
                self.assertFalse(os.path.islink(t))
                self.assertEqual(os.stat(t).st_nlink, 1)
                self.secret_intact()
            if shutil.which("ffmpeg"):
                with self.subTest(output="tts take", kind=kind):
                    t = os.path.join(self.H, "voice-work", "take1.wav")
                    self.plant(t, kind)
                    cloud_tts.save_take(buf.getvalue(), t, 24000, self.H)
                    self.assertFalse(os.path.islink(t))
                    self.assertEqual(os.stat(t).st_nlink, 1)
                    self.secret_intact()
                    self.assertFalse([f for f in os.listdir(os.path.dirname(t)) if f.startswith(".pv-") or f.endswith(".raw")])

    def test_the_node_writer_replaces_a_planted_link(self):
        with open(os.path.join(SKILL, "scripts", "audio", "gemini_tts.mjs"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("safe_io.mjs", src)
        for bad in ("writeFileSync(", "appendFileSync(", "readFileSync(args.prompt"):
            self.assertNotIn(bad, src)
        io_mjs = os.path.join(SKILL, "scripts", "safe_io.mjs")
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                w = os.path.join(self.H, "voice-work", "take1.wav")
                u = os.path.join(self.H, "usage.jsonl")
                self.plant(w, kind)
                self.plant(u, kind)
                js = (f"import {{ writeOutput, appendLine, readInput }} from {json.dumps(io_mjs)};"
                      f"writeOutput({json.dumps(w)}, Buffer.from('wav'), {json.dumps(self.H)});"
                      f"let a = 'ok'; try {{ appendLine({json.dumps(u)}, 'x', {json.dumps(self.H)}); a = 'appended'; }} catch (e) {{ a = e.message; }}"
                      f"let b = 'ok'; try {{ readInput({json.dumps(u)}, {json.dumps(self.H)}); b = 'read'; }} catch (e) {{ b = e.message; }}"
                      "console.log(JSON.stringify([a, b]));")
                r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                a, b = json.loads(r.stdout)
                self.assertNotEqual(a, "appended")
                self.assertNotEqual(b, "read")
                self.assertFalse(os.path.islink(w))
                self.secret_intact()
                os.remove(u)


class TestAPlantedFifoIsNeverWaitedOn(unittest.TestCase):
    """A FIFO planted where a plain step reads or appends is refused at once (O_NONBLOCK), in Python and in Node: an open
    of one with no other end would otherwise wait for ever. Each call runs in its own process, bounded."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-fifo-"))
        self.H = os.path.join(self.tmp, "out", "videos", "acme-promo")
        os.makedirs(self.H)
        self.fifo = os.path.join(self.H, "usage.jsonl")
        os.mkfifo(self.fifo)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def refused_quickly(self, argv):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            self.fail(f"{argv[-1][:80]} waited on the FIFO")
        self.assertEqual(r.returncode, 0, r.stderr)
        took, what = json.loads(r.stdout)
        self.assertLess(took, 2.0)
        self.assertIn("refusing", what)

    def test_python_reads_and_appends_refuse_a_fifo(self):
        io_dir = os.path.join(SKILL, "scripts")
        for call in ("safe_io.append_line(p, 'x', h)", "safe_io.read_bytes(p, h)", "safe_io.read_nofollow(p)"):
            with self.subTest(call=call):
                code = ("import json, sys, time; sys.path.insert(0, sys.argv[1]); import safe_io; p, h = sys.argv[2], sys.argv[3]; "
                        f"t = time.monotonic()\ntry:\n    {call}; what = 'done'\nexcept SystemExit as e:\n    what = str(e)\n"
                        "print(json.dumps([time.monotonic() - t, what]))")
                self.refused_quickly([sys.executable, "-c", code, io_dir, self.fifo, self.H])

    def test_node_reads_and_appends_refuse_a_fifo(self):
        io_mjs = os.path.join(SKILL, "scripts", "safe_io.mjs")
        for call in ("appendLine(p, 'x', h)", "readInput(p, h)"):
            with self.subTest(call=call):
                js = (f"import {{ appendLine, readInput }} from {json.dumps(io_mjs)}; const p = {json.dumps(self.fifo)}, h = {json.dumps(self.H)};"
                      f"const t = Date.now(); let what = 'done'; try {{ {call}; }} catch (e) {{ what = e.message; }}"
                      "console.log(JSON.stringify([(Date.now() - t) / 1000, what]));")
                self.refused_quickly(["node", "--input-type=module", "-e", js])


class TestCredentialPathsAndSecretNames(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-cred-"))
        self.root = os.path.join(self.tmp, "repo")
        self.out = os.path.join(self.tmp, "out")
        self.sec = os.path.join(self.tmp, "secrets")
        for d in (self.root, self.out, self.sec, os.path.join(self.sec, "gcloud")):
            os.makedirs(d)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def job(self, **cred):
        return {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.root, "output_dir": self.out, "title": "Acme",
                "page": {"name": "acme"}, "credentials": {"gcloud_config": os.path.join(self.sec, "gcloud"), **cred}}


    def test_secret_names_and_contents_are_refused(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "brief"))
        import scan_sources
        for name in ("gemini.env", ".env", ".env.local", "prod.env", "id_rsa", "id_ed25519", "cert.p12", "server.key", "k.pem",
                     "rclone.conf"):
            with self.subTest(name=name):
                self.assertTrue(scan_sources.SECRET_FILE.search(name), name)
        for name in ("environment.md", "logo.png", "brief.pdf"):
            self.assertFalse(scan_sources.SECRET_FILE.search(name), name)
        docs = os.path.join(self.root, "docs")
        os.makedirs(docs)
        begin = "-----BEGIN"  # the fixture's key markers are assembled here, so no key-shaped literal sits in the repo
        files = {"sa.json": json.dumps({"type": "service_account", "private_key": "placeholder"}),
                 "notes.txt": f"{begin} OPENSSH PRIVATE KEY-----\nplaceholder\n", "gemini.env": SECRET, "id_rsa": "x"}
        for name, body in files.items():
            with open(os.path.join(docs, name), "w", encoding="utf-8") as fh:
                fh.write(body)
        jp = os.path.join(self.tmp, "job.json")
        with open(jp, "w", encoding="utf-8") as fh:
            json.dump(self.job(), fh)
        for name in files:
            with self.subTest(capture=name):
                plan = os.path.join(self.tmp, "plan.json")
                with open(plan, "w", encoding="utf-8") as fh:
                    json.dump({"assets": [{"src": f"docs/{name}", "name": name}]}, fh)
                r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "brief", "stage_capture.py"), "--plan", plan, "--root",
                                    self.root, "--out", self.out, "--job", jp, "--overwrite"], capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn("refusing", r.stderr)

    def test_regenerate_lines_are_capped_at_50_without_a_script(self):
        job = self.job()
        self.assertEqual(len(promo.regen_lines(job, list(range(1, 51)))), 50)
        with self.assertRaises(SystemExit):
            promo.regen_lines(job, list(range(1, 52)))


# Every plain step's script (the steps `promo.py next` hands out as kind: plain and the host runs with credentials).
PLAIN_SCRIPTS = ["scripts/promo.py", "scripts/audio/cloud_tts.py", "scripts/audio/lyria_realtime.py", "scripts/audio/options.py",
                 "scripts/audio/splice_lines.py", "scripts/audio/audition.py", "scripts/qa/transcript.py", "scripts/audio/layout_onsets.py", "scripts/audio/narration.py",
                 "scripts/audio/beat_grid.py",
                 "scripts/audio/musicplan.py", "scripts/audio/music_bed.py", "scripts/qa/audio_check.py", "scripts/film/make_vertical.py",
                 "scripts/audio/reuse_audio.py", "scripts/audio/operator_sounds.py", "scripts/film/drafts.py", "scripts/film/scene_tweak.py", "scripts/film/deliver.py",
                 "scripts/publish/encode_web.py", "scripts/film/captions.py", "scripts/qa/text_check.py", "scripts/audio/extend_end.py",
                 # not in any argv: imported by music_bed.py, audio_check.py, layout_onsets.py and promo.py, so held to the same scan
                 "scripts/stinger.py",
                 # not in any argv: imported by narration.py, music_bed.py, audio_check.py and promo.py
                 "scripts/house_sounds.py",
                 # not in any argv: imported by deliver.py (rendered_audio.py imports motion_sounds.py for the house sounds)
                 "scripts/qa/rendered_audio.py", "scripts/audio/motion_sounds.py", "scripts/audio/spoken_copy.py",
                 # not in any argv: the pack loader, imported by promo.py
                 "scripts/packs.py",
                 # not in any argv: the job's sound layers, imported by promo.py, operator_sounds.py and the film-audio checks
                 "scripts/sound_layers.py",
                 # the brief's fetch part runs it, interactively, to start each source adapter
                 "scripts/run_adapter.py",
                 # not in any argv: imported by every pack adapter
                 "scripts/adapter_io.py"]
# Plain-step scripts that write under output_dir through another guard than safe_io.py, each for a stated reason. Any
# other script in a plain step's argv must be in PLAIN_SCRIPTS (TestEveryPlainStepScriptIsListed).
PLAIN_SCRIPTS_WITH_THEIR_OWN_GUARD = {
    "scripts/audio/gemini_tts.mjs": "node: reads and writes through safe_io.mjs",
}


def plain_argv_scripts():
    """{skill-relative script: the steps that run it} for every script in the argv of every `kind: plain` spec, over
    the jobs and states that change what a plain step runs: every gate on or off, generated or supplied music, either
    voice provider, reused audio, a Drive folder, a line regenerate, a built vertical cut and a film already scaffolded."""
    found = {}
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-plain-"))
    try:
        out = os.path.join(tmp, "out")
        track = os.path.join(tmp, "track.mp3")
        open(track, "wb").close()
        approved = os.path.join(tmp, "approved-film")
        os.makedirs(approved)
        with open(os.path.join(approved, "audio_meta.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        base = {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": projects.job_project(tmp), "output_dir": out, "title": "Acme",
                "page": {"name": "acme"}}
        jobs = []
        for gates in (True, False):
            for extra in ({}, {"music": {"source": "file", "file": track}}, {"voice": {"provider": "gemini", "voice": "Algieba"}},
                          {"audio": {"reuse_from": approved}}, {"sources": {"drive_folder_id": "0A1b2C3d4E5f6G7h8I9j"}},
                          {"review": {"mode": "both"}}, {"publish": {"enabled": False}},
                          {"sound": {"ambience": {"file": track, "under_voice_db": 13, "fade_in_s": 1, "fade_out_s": 1,
                                                  "licence": "library bed, licensed for commercial use"}}}):
                review = {**(extra.get("review") or {}), "gates": {g: gates for g in promo.GATES}}
                jobs.append({**base, **extra, "review": review})
        jp = os.path.join(tmp, "job.json")
        for job in jobs:
            for layout in ("empty", "built", "placed"):
                shutil.rmtree(out, ignore_errors=True)
                H = os.path.join(out, "videos", "acme-promo")
                if layout == "placed":
                    # a job in flight: a voice placed under the 4.2 s end card and a finished bed with no stinger, no cut
                    # built (the music step lengthens the end with extend_end.py and rebuilds the bed)
                    for rel, text in (("plan.json", '{"cuts": [0, 10, 14.2], "phrases": []}'), ("timing.json", '{"DUR": 14.2, "cuts": [0, 10, 14.2], "words": []}'),
                                      ("audio_meta.json", '{"bgm": {"mode": "generate", "lift": "+12.5 dB"}}'), ("music-work/take-a.wav", "RIFF"),
                                      ("user_script.txt", "One.\n\nPowered by Studio 5.")):
                        os.makedirs(os.path.dirname(os.path.join(H, rel)), exist_ok=True)
                        with open(os.path.join(H, rel), "w", encoding="utf-8") as fh:
                            fh.write(text)
                if layout == "built":
                    for rel in ("src/film.js", "index.html", "qa-plan.json", "plan.json", "user_script.txt", "music-work/sections.json"):
                        os.makedirs(os.path.dirname(os.path.join(H, rel)), exist_ok=True)
                        with open(os.path.join(H, rel), "w", encoding="utf-8") as fh:
                            fh.write('{"cuts": [0, 10, 20]}' if rel == "plan.json" else "One.\n\nPowered by Studio 5.")
                    os.makedirs(H + "-vertical")
                    os.makedirs(os.path.join(out, "rounds", "r1"))
                    with open(os.path.join(out, "rounds", "r1", "notes.md"), "w", encoding="utf-8") as fh:
                        fh.write("re-voice line 1")
                with open(jp, "w", encoding="utf-8") as fh:
                    json.dump(job, fh)
                loaded = promo.load_job(jp)
                states = [{"round": 0, "steps": {}}, {"round": 0, "steps": {"brief": {"status": "fetched"}}}]
                if layout == "built":
                    states += [{"round": 1, "steps": {}, "regenerate": {"round": 1, "lines": [1]}},
                               {"round": 1, "steps": {}, "tweak": {"round": 1, "scenes": {"horizontal": [1]}, "stage": "drafts"}}]
                if layout == "placed":
                    states += [{"round": 0, "steps": {}, "stinger_rebuild": True}, {"round": 0, "steps": {}, "approved": ["voiceover"]}]
                for st in states:
                    rebuild = st.get("stinger_rebuild") is True
                    st = {"created": "x", "approved": [], "job_path": jp, **st}
                    for sid in promo.step_ids(loaded):
                        spec = promo.step_spec(sid, loaded, st)
                        if spec["kind"] != "plain":
                            continue
                        for argv in spec.get("argv") or []:
                            for x in argv:
                                if isinstance(x, str) and x.startswith(os.path.join(SKILL, "scripts") + os.sep) and x.endswith((".py", ".mjs", ".sh")):
                                    rel = os.path.relpath(x, SKILL)
                                    if rel != "scripts/pyrun.py":
                                        found.setdefault(rel, set()).add(sid)
                                        if rebuild and sid == "music":
                                            found.setdefault("music step, stinger rebuild", set()).add(rel)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return found


class TestEveryPlainStepScriptIsListed(unittest.TestCase):
    """A script the host runs in a plain step is held to the scan for bare file I/O only if it is in PLAIN_SCRIPTS: a
    script added to a plain step's argv and not to the list would run with credentials unchecked."""


    def test_the_list_names_nothing_that_is_not_a_script(self):
        for rel in [*PLAIN_SCRIPTS, *PLAIN_SCRIPTS_WITH_THEIR_OWN_GUARD]:
            self.assertTrue(os.path.isfile(os.path.join(SKILL, rel)), rel)


# The only bare file calls allowed in a plain script, each a read of the skill's own files or of a file that is not under
# output_dir (script: exact source text of the call's line).
BARE_IO_ALLOWLIST = {
    # the operator's credential files, which validate keeps outside both output_dir and project_root
    "scripts/audio/cloud_tts.py": {'with open(os.path.expanduser(path), encoding="utf-8") as fh:'},
    "scripts/audio/lyria_realtime.py": {'with open(a.env, encoding="utf-8") as fh:'},
    # the skill's own template
    "scripts/film/captions.py": {'with open(os.path.join(SKILL, "templates", "captions.template.html"), encoding="utf-8") as fh:'},
    # the skill's own pinned house sounds (the end-card stinger and the three tap sounds): one read, no link followed,
    # hashed before use
    "scripts/stinger.py": {"fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW)", 'with os.fdopen(fd, "rb") as fh:'},
    # mux writes with -y only into the mix's own safe_io.private_dir, which is outside every output folder
    "scripts/audio/motion_sounds.py": {'subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "mov", "-protocol_whitelist", '
                                       '"file", "-i", master,'},
}


# the base's static scanner (tests/code_scan.py), which a brand pack's tests also run over every adapter
from code_scan import FILE_MODULES, bare_io  # noqa: E402,F401


# The scripts that hold or use a credential, or publish. TestCredentialedScriptsLoadNoPackCode is a tripwire, not the
# control: it catches the plain ways such a script, or a skill module it imports, could run code from packs/. The
# control is the adapter trust check (each dispatcher refuses a linked adapter, not the skill owner's, or
# writable by others, and the host vets packs/ before issuing a credential) that comes with the adapters.
CREDENTIALED_SCRIPTS = ("scripts/promo.py", "scripts/audio/cloud_tts.py", "scripts/audio/lyria_realtime.py",
                        "scripts/audio/gemini_tts.mjs")
# What marks a script as one that reads a credential: a credential variable, a key or token library, or a credentialed
# CLI. Every script under scripts/ that carries one must be in CREDENTIALED_SCRIPTS.
CREDENTIAL_MARKER = re.compile(r"GOOGLE_APPLICATION_CREDENTIALS|GEMINI_API_KEY|[A-Z0-9]+_DB_URL|[A-Z0-9_]+_JOB_NONCE|"
                               r"[A-Z0-9]+_TTS_BEARER|[A-Z0-9_]+_(API_KEY|TOKEN)\b|CLOUDSDK_|google\.auth|service_account|"
                               r"[\"'](rclone|gcloud|gsutil|psql)[\"']")
# Skill files allowed to start an adapter from packs/ (skill file: reason).
ALLOWED_PACK_DISPATCHERS = {
    "scripts/run_adapter.py": "starts one adapter pack.json declares in a process of its own (python3 -I), after the pack's "
                              "trust check in headless mode, with a built environment; imports nothing from packs/",
}
# Skill files that may name the packs folder in a path: they read pack data and run nothing from it.
PACK_DATA_READERS = {"scripts/packs.py": "reads pack JSON files; imports and runs nothing from packs/"}
DYNAMIC_IMPORT_MODULES = {"importlib", "runpy", "imp", "zipimport", "pkgutil"}
DYNAMIC_CALLS = {"__import__", "exec", "eval", "compile", "execfile"}
RUN_CALLS = ("subprocess.", "os.system", "os.exec", "os.spawn", "os.popen", "os.posix_spawn")
PACKS_PATH = re.compile(r"(^|[/\\])packs([/\\]|$)")


def _packs_path_text(s):
    """A string that names a path into packs/: no whitespace, with packs as a path segment beside a separator."""
    return isinstance(s, str) and not re.search(r"\s", s) and ("/" in s or "\\" in s) and PACKS_PATH.search(s) is not None


def pack_code_loads(rel, skill=SKILL, dispatchers=None, readers=None):
    """[(skill file, why)] for every plain way `rel`, or a skill module it imports (followed through every import,
    same-named modules included), could load code from packs/: an import that resolves under packs/, a dynamic import
    or exec, sys.path pointed at packs, a process started on a packs path, or a path into packs/ outside a data reader."""
    import ast
    dispatchers = ALLOWED_PACK_DISPATCHERS if dispatchers is None else dispatchers
    readers = PACK_DATA_READERS if readers is None else readers
    packs_root = os.path.join(skill, "packs")

    def under_packs(p):
        return os.path.relpath(os.path.normpath(p), skill).split(os.sep)[0] == "packs"
    modules, in_packs = {}, set()
    for d, _, files in os.walk(os.path.join(skill, "scripts")):
        for f in files:
            if f.endswith(".py"):
                name = "__init__" if f == "__init__.py" else f[:-3]
                if name == "__init__":
                    modules.setdefault(os.path.basename(d), []).append(os.path.join(d, f))
                else:
                    modules.setdefault(name, []).append(os.path.join(d, f))
    for d, dirs, files in os.walk(packs_root):
        in_packs.update(f.rsplit(".", 1)[0] for f in files if f.endswith((".py", ".mjs", ".js")))
        in_packs.update(dirs)
    loader = os.path.join(skill, "scripts", "packs.py")
    loader_api = set()
    if os.path.isfile(loader):
        with open(loader, encoding="utf-8") as fh:
            loader_api = {n.name for n in ast.parse(fh.read()).body if isinstance(n, (ast.FunctionDef, ast.ClassDef))}
        loader_api |= {"PackError", "NOUN", "KEBAB", "LABEL_KEYS", "SKILL"}
    found, seen, todo = [], set(), [os.path.join(skill, rel)]
    while todo:
        path = todo.pop()
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        name = os.path.relpath(path, skill)
        allowed = name in dispatchers
        if under_packs(path):
            if not allowed:
                found.append((name, "is under packs/"))
            continue
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        if path.endswith((".mjs", ".js")):
            if re.search(r"\bimport\s*\(|\brequire\s*\(", src):
                found.append((name, "dynamic import"))
            specs = re.findall(r"""\b(?:from|import)\s*["']([^"']+)["']""", src)
            for spec in specs:
                target = os.path.normpath(os.path.join(os.path.dirname(path), spec)) if spec.startswith(".") else None
                if (target and under_packs(target)) or PACKS_PATH.search(spec):
                    if not allowed:
                        found.append((name, f"imports {spec}"))
                elif target:
                    todo.append(target)
            if not allowed and name not in readers and re.search(r"""["'`][^"'`\s]*(^|/)packs/""", src):
                found.append((name, "names a path into packs/"))
            continue
        here = os.path.dirname(path)
        for node in ast.walk(ast.parse(src)):
            why = None
            if isinstance(node, ast.Import):
                for a in node.names:
                    parts = a.name.split(".")
                    if parts[0] in DYNAMIC_IMPORT_MODULES:
                        why = f"imports {a.name}"
                    elif parts[0] == "packs" and len(parts) > 1:
                        why = f"imports {a.name}"
                    elif parts[0] in modules:
                        todo += modules[parts[0]]
                    elif parts[0] in in_packs:
                        why = f"imports {parts[0]}, which only packs/ has"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                parts = mod.split(".") if mod else []
                if node.level:
                    base = here
                    for _ in range(node.level - 1):
                        base = os.path.dirname(base)
                    target = os.path.join(base, *parts)
                    cands = [target + ".py", os.path.join(target, "__init__.py")]
                    cands += [os.path.join(target, a.name + ".py") for a in node.names]
                    cands += [os.path.join(target, a.name) for a in node.names]
                    if any(under_packs(c) for c in cands) or under_packs(target):
                        why = f"imports .{mod} from packs/"
                    todo += cands
                elif parts and parts[0] in DYNAMIC_IMPORT_MODULES:
                    why = f"imports from {mod}"
                elif parts and parts[0] == "packs" and (len(parts) > 1 or not {a.name for a in node.names} <= loader_api):
                    why = f"imports from {mod}"
                elif parts and parts[0] in modules:
                    todo += modules[parts[0]]
                elif parts and parts[0] in in_packs:
                    why = f"imports from {mod}, which only packs/ has"
            elif isinstance(node, ast.Call):
                fn = ast.unparse(node.func)
                text = ast.unparse(node)
                if fn in DYNAMIC_CALLS or fn.startswith("importlib.") or fn.split(".")[-1] in (
                        "import_module", "spec_from_file_location", "module_from_spec", "exec_module", "run_path", "run_module"):
                    why = f"calls {fn}"
                elif fn in ("sys.path.insert", "sys.path.append", "sys.path.extend") and "packs" in text:
                    why = "puts packs on sys.path"
                elif fn.startswith(RUN_CALLS) and "packs" in text:
                    why = f"runs {fn} on a packs path"
                elif name not in readers and fn in ("os.path.join", "join") and any(
                        isinstance(x, ast.Constant) and x.value == "packs" for x in node.args):
                    why = "names a path into packs/"
            elif isinstance(node, (ast.AugAssign, ast.Assign)):
                targets = [node.target] if isinstance(node, ast.AugAssign) else node.targets
                if any(ast.unparse(t).startswith("sys.path") for t in targets) and "packs" in ast.unparse(node.value):
                    why = "puts packs on sys.path"
            elif isinstance(node, ast.Constant) and name not in readers and _packs_path_text(node.value):
                why = "names a path into packs/"
            if why and not allowed:
                found.append((name, why))
    return found


class TestCredentialedScriptsLoadNoPackCode(unittest.TestCase):
    """A tripwire: the credentialed scripts load no code from packs/ in any of the plain ways pack_code_loads knows.
    The adapter trust check is the control; see CREDENTIALED_SCRIPTS."""

    def test_no_credentialed_script_loads_code_from_packs(self):
        for rel in CREDENTIALED_SCRIPTS:
            with self.subTest(rel=rel):
                self.assertTrue(os.path.isfile(os.path.join(SKILL, rel)), rel)
                self.assertEqual(pack_code_loads(rel), [])
        self.assertEqual(sorted(ALLOWED_PACK_DISPATCHERS), ["scripts/run_adapter.py"],
                         "the runner is the one way pack code runs")
        for rel in CREDENTIALED_SCRIPTS:
            if rel.endswith(".py"):
                with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
                    self.assertNotRegex(fh.read(), r"^\s*(import|from)\s+run_adapter\b", rel)

    def test_the_runner_loads_no_pack_code_in_process(self):
        self.assertEqual(pack_code_loads("scripts/run_adapter.py", dispatchers={}), [])
        self.assertEqual(pack_code_loads("scripts/adapter_io.py", dispatchers={}), [])

    def test_every_script_that_reads_a_credential_is_listed(self):
        marked = set()
        for d, _, files in os.walk(os.path.join(SKILL, "scripts")):
            for f in files:
                if f.endswith((".py", ".mjs", ".js", ".sh")):
                    with open(os.path.join(d, f), encoding="utf-8") as fh:
                        if CREDENTIAL_MARKER.search(fh.read()):
                            marked.add(os.path.relpath(os.path.join(d, f), SKILL))
        self.assertEqual(sorted(marked - set(CREDENTIALED_SCRIPTS)), [], "a script reads a credential and is not listed")
        self.assertIn("scripts/audio/cloud_tts.py", marked)

    def test_the_check_sees_each_way_to_load_pack_code(self):
        skill = os.path.realpath(tempfile.mkdtemp(prefix="promo-packimport-"))
        self.addCleanup(shutil.rmtree, skill, True)
        bad = {"a.py": "import zz_adapter\n", "b.py": "import importlib\nimportlib.import_module('x')\n",
               "c.py": "import sys\nsys.path.insert(0, 'packs/x')\n", "d.mjs": 'import x from "../packs/plain/a.mjs";\n',
               "e.mjs": 'const m = await import("x");\n', "f.py": "import zz_step\n",
               "g.py": "from importlib import import_module\nimport_module('x')\n",
               "h.py": "import importlib.util as u\nu.spec_from_file_location('x', p)\n", "i.py": "import importlib as il\n",
               "j.py": "import sys\nsys.path.extend(['packs/plain'])\n", "k.py": "import sys\nsys.path += ['packs/plain']\n",
               "l.py": "import subprocess\nsubprocess.run(['python3', 'packs/plain/x.py'])\n",
               "m.py": "exec(compile(open(p).read(), p, 'exec'))\n", "n.py": "from .. import packs\n",
               "o.py": "from packs.plain import adapter\n", "p.mjs": 'import "../packs/plain/side.mjs";\n',
               "q.py": "import twin\n", "r.py": "p = os.path.join(SKILL, 'packs', 'plain', 'x.py')\n",
               "s.py": "import runpy\nrunpy.run_path(p)\n", "t.py": "import os\nos.system('python3 packs/plain/x.py')\n",
               "u.py": "from packs import adapter\n"}
        files = {"packs/plain/adapters/zz_adapter.py": "", "packs/__init__.py": "", "scripts/sub/zz_step.py": "import zz_adapter\n",
                 "scripts/packs.py": "def load_brand(job):\n    return job\n",
                 "scripts/ok.py": "import json; import zz_clean; from packs import load_brand\n", "scripts/zz_clean.py": "import os\n",
                 "scripts/one/twin.py": "import os\n", "scripts/two/twin.py": "import zz_adapter\n",
                 **{f"scripts/{k}": v for k, v in bad.items()}}
        for rel, src in files.items():
            os.makedirs(os.path.dirname(os.path.join(skill, rel)), exist_ok=True)
            with open(os.path.join(skill, rel), "w", encoding="utf-8") as fh:
                fh.write(src)
        for f in bad:
            with self.subTest(f=f):
                self.assertTrue(pack_code_loads(f"scripts/{f}", skill, {}, {}), f)
        self.assertEqual(pack_code_loads("scripts/ok.py", skill, {}, {}), [])
        self.assertEqual(pack_code_loads("scripts/a.py", skill, {"scripts/a.py": "a dispatcher"}, {}), [])
        self.assertTrue(pack_code_loads("scripts/r.py", skill, {}, {}))
        self.assertEqual(pack_code_loads("scripts/r.py", skill, {}, {"scripts/r.py": "a data reader"}), [])


class TestTheLinkClassIsClosed(unittest.TestCase):
    """No plain step reads, writes, copies or appends a file under output_dir except through safe_io, and nothing can
    hide a link from the handout gate or from safe_io's checks."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-class-"))
        self.out = os.path.join(self.tmp, "out")
        self.H = os.path.join(self.out, "videos", "acme-promo")
        os.makedirs(os.path.join(self.H, "voice-work"))
        self.secret = os.path.join(self.tmp, "secrets", "key.env")
        os.makedirs(os.path.dirname(self.secret))
        with open(self.secret, "w", encoding="utf-8") as fh:
            fh.write(SECRET)

    def tearDown(self):
        for dp, ds, _ in os.walk(self.tmp):
            for d in ds:
                if not os.path.islink(os.path.join(dp, d)):
                    os.chmod(os.path.join(dp, d), 0o755)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def job(self, **extra):
        return {"schema": 1, "demo": {"slug": "acme-demo"}, "project_root": self.tmp, "output_dir": self.out, "title": "Acme",
                "page": {"name": "acme"}, "review": {"gates": {g: False for g in promo.GATES}}, **extra}


    def test_a_link_above_the_film_folder_is_refused_in_python_and_node(self):
        import safe_io
        real = os.path.join(self.tmp, "elsewhere", "acme-promo")
        os.makedirs(real)
        with open(os.path.join(real, "plan.json"), "w", encoding="utf-8") as fh:
            fh.write("{}")
        io_mjs = os.path.join(SKILL, "scripts", "safe_io.mjs")
        for link_at in ("videos", "film"):
            with self.subTest(link_at=link_at):
                shutil.rmtree(os.path.join(self.out, "videos"), ignore_errors=True)
                if link_at == "videos":
                    os.symlink(os.path.dirname(real), os.path.join(self.out, "videos"))
                else:
                    os.makedirs(os.path.join(self.out, "videos"))
                    os.symlink(real, self.H)
                with self.assertRaises(SystemExit):
                    safe_io.read_text(os.path.join(self.H, "plan.json"), self.H)
                with self.assertRaises(SystemExit):
                    safe_io.write_bytes(os.path.join(self.H, "x.json"), "{}", self.H)
                js = (f"import {{ readInput }} from {json.dumps(io_mjs)};"
                      f"try {{ readInput({json.dumps(os.path.join(self.H, 'plan.json'))}, {json.dumps(self.H)}); console.log('read'); }}"
                      "catch (e) { console.log(e.message); }")
                r = subprocess.run(["node", "--input-type=module", "-e", js], capture_output=True, text=True)
                self.assertIn("symlink", r.stdout, r.stderr)
                os.remove(os.path.join(self.out, "videos") if link_at == "videos" else self.H)

    def test_no_plain_script_does_bare_file_io(self):
        problems = []
        for rel in PLAIN_SCRIPTS:
            path = os.path.join(SKILL, rel)
            self.assertTrue(os.path.isfile(path), rel)
            with open(path, encoding="utf-8") as fh:
                problems += [f"{rel}:{n}: {line}" for n, line in bare_io(fh.read()) if line not in BARE_IO_ALLOWLIST.get(rel, set())]
        self.assertEqual(problems, [])
        self.assertTrue(os.path.isfile(os.path.join(SKILL, "scripts", "publish", "encode_web.py")))

    def test_the_static_scan_catches_every_bare_form(self):
        bad = {
            "open(p)": 'open(p)', "os.open": 'os.open(p, 0)', "os.makedirs": 'os.makedirs(p)', "os.mkdir": 'os.mkdir(p)',
            "Path.mkdir": 'Path(p).mkdir()', "shutil.rmtree": 'shutil.rmtree(p)', "mkstemp dir=": 'tempfile.mkstemp(dir=p)',
            "mkdtemp dir=": 'tempfile.mkdtemp(dir=p)', "os.fdopen": 'os.fdopen(fd)', "x.open": 'Path(p).open()', "touch": 'Path(p).touch()',
            "write_text": 'Path(p).write_text("x")', "read_bytes": 'Path(p).read_bytes()', "alias open": 'f = open',
            "alias os": 'rm = os.remove', "from os": 'from os import remove', "from shutil": 'from shutil import copy',
            "getattr": 'getattr(os, "remove")(p)', "ffmpeg -y": 'subprocess.run(["ffmpeg", "-y", "-i", a, b])',
            "cp": 'subprocess.run(["cp", a, b])', "mv": 'subprocess.run(["mv", a, b])', "rm": 'subprocess.run(["rm", "-rf", a])',
            "shutil.copy": 'shutil.copy(a, b)', "os.replace": 'os.replace(a, b)', "wave path": 'wave.open(p, "wb")',
        }
        for name, src in bad.items():
            with self.subTest(name):
                self.assertTrue(bare_io(src), src)
        ok = ['safe_io.write_bytes(p, b, r)', 'wave.open(io.BytesIO(data))', 'tempfile.mkdtemp(prefix="x")',
              'with safe_io.tool_output(p, r) as t:\n    subprocess.run(["ffmpeg", "-y", "-i", a, t])', 'subprocess.run(["ffprobe", a])']
        for src in ok:
            with self.subTest(src):
                self.assertEqual(bare_io(src), [], src)

    def test_tool_sources_inside_the_output_folder_are_checked(self):
        import safe_io
        film_src = os.path.join(self.H, "music-work", "options", "seed-1.wav")
        out_src = os.path.join(self.out, "uploads", "track.wav")
        for f in (film_src, out_src):
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "wb") as fh:
                fh.write(b"RIFF")
            self.assertEqual(safe_io.src_input(f, self.H), f)
            os.remove(f)
            os.symlink(self.secret, f)
            with self.subTest(f=f), self.assertRaises(SystemExit):
                safe_io.src_input(f, self.H)
        self.assertEqual(safe_io.src_input(self.secret, self.H), self.secret, "an operator file outside is passed through")
        for rel in ("scripts/audio/beat_grid.py", "scripts/audio/music_bed.py", "scripts/qa/audio_check.py"):
            with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
                self.assertIn("src_input(", fh.read(), rel)

    def test_an_encode_is_swapped_in_whole_or_not_at_all(self):
        sys.path.insert(0, os.path.join(SKILL, "scripts", "publish"))
        import encode_web
        web = os.path.join(self.out, "web")
        target = os.path.join(web, "acme-x-horizontal")
        os.makedirs(os.path.join(target, "hls"))
        with open(os.path.join(target, "manifest.json"), "w", encoding="utf-8") as fh:
            fh.write('{"old": true}')
        built = os.path.join(web, ".pv-build", "acme-x-horizontal")
        os.makedirs(os.path.join(built, "hls"))
        for name in ("manifest.json", "hls/master.m3u8"):
            with open(os.path.join(built, name), "w", encoding="utf-8") as fh:
                fh.write("new")
        os.symlink(self.secret, os.path.join(built, "hls", "planted.m3u8"))
        with self.assertRaises(SystemExit):
            encode_web.swap_in(built, target, self.out)
        with open(os.path.join(target, "manifest.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), '{"old": true}', "a failed copy leaves the old encode whole")
        os.remove(os.path.join(built, "hls", "planted.m3u8"))
        encode_web.swap_in(built, target, self.out)
        with open(os.path.join(target, "manifest.json"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "new")
        self.assertEqual(sorted(os.listdir(web)), [".pv-build", "acme-x-horizontal"], "no .new or .old folder is left")
        with open(os.path.join(SKILL, "scripts", "publish", "encode_web.py"), encoding="utf-8") as fh:
            self.assertIn("--poster-candidates", fh.read())


    def test_reused_audio_is_read_without_following_links(self):
        src = os.path.join(self.tmp, "approved", "videos", "old-promo")
        for d in ("assets/voice", "assets/bgm", "src"):
            os.makedirs(os.path.join(src, d))
        with open(os.path.join(src, "audio_meta.json"), "w", encoding="utf-8") as fh:
            json.dump({"words": [{"line": 1, "text": "Hi.", "start": 0.1, "end": 0.5}], "shot_cuts": [0, 2],
                       "total_duration_s": 2, "bgm": {"path": "assets/bgm/bed-ducked.wav"}}, fh)
        for f in ("assets/voice/narration-full.wav", "assets/bgm/bed.wav"):
            with open(os.path.join(src, f), "wb") as fh:
                fh.write(b"RIFF")
        for kind in ("symlink", "hardlink"):
            with self.subTest(kind=kind):
                p = os.path.join(src, "assets", "bgm", "bed-ducked.wav")
                if os.path.lexists(p):
                    os.remove(p)
                (os.symlink if kind == "symlink" else os.link)(self.secret, p)
                r = subprocess.run([sys.executable, os.path.join(SKILL, "scripts", "audio", "reuse_audio.py"), "--film", self.H, "--from", src],
                                   capture_output=True, text=True)
                self.assertNotEqual(r.returncode, 0, r.stdout)
                self.assertIn(kind, r.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.H, "assets", "bgm", "bed-ducked.wav")))

    def test_the_splice_take_must_be_a_relative_file_inside_the_film(self):
        import splice_lines
        ok = os.path.join(self.H, "voice-work", "take1.wav")
        with open(ok, "wb") as fh:
            fh.write(b"RIFF")
        self.assertEqual(splice_lines.take_path(self.H, "voice-work/take1.wav"), ok)
        os.symlink(self.secret, os.path.join(self.H, "voice-work", "planted.wav"))
        for take in ("../../../secrets/key.env", self.secret, "voice-work/planted.wav", None, 3):
            with self.subTest(take=take), self.assertRaises(SystemExit):
                splice_lines.take_path(self.H, take)


if __name__ == "__main__":
    unittest.main()
