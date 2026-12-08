#!/usr/bin/env python3
"""Goldens that pin the skill's current behaviour while it becomes a base plus packs
(recorded from the first step of that change). tests/test_goldens.py compares against them.

  python3 tests/goldens.py record --step STEP   (STEP a step number, or one with a letter such as 10a or 15b, or 15c2)

Re-records the goldens for plan step N. A golden file that does not exist yet is written whole. An existing one is
rewritten only when every difference lies in the fields SCHEDULE names for step N; otherwise nothing is written and
the differences are printed. Steps the schedule does not name (9, 10 and any later step but 10a, 11, 12, 12a, 14, 15a, 15b, 15c2, 16 and 17) may change
nothing. From step 10a the goldens record each pack term as a mark (without_terms), so the term ratchet's counts for
these files only fall.

The `example` golden is recorded from the job in references/job.example.json (it is the plain pack's job; VALIDATE_ONLY names a job
recorded by validate alone, none since step 12): `promo.py validate`, the settings.json and plan.json
`promo.py dry-run --skip-sources` writes; once: `promo.py capabilities`. A brand pack records its own jobs and, with
text_cases, `text_check.py script|film` on its approved script, a second script that fails the brand script rules and
two films with captions and on-screen text, each run once plain and once with --kept-script; each script run's film has the plan.json a script step writes beside its script
(estimated_plan, from step 11, for the words budget). Paths, the skill version and timestamps are normalised (a brand pack's folder is <PACK>, so a golden
names no brand). A brand pack pins its own jobs with produce_jobs and record(step, got, root). record refuses a golden that names a path of
this machine, a target that is or sits under a symlink, a job fixture whose name is not [a-z0-9-]+ and one whose
project_root or output_dir is not a <PROJECT> or <VIDEO>/... placeholder. A text_check run is two files: `.rows.json` (exit, each check's id, rule
and pass, failed, each warning's id and rule) and `.details.json` (each check's and warning's detail).
"""
import copy
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
TESTS = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(TESTS)
sys.path.insert(0, TESTS)
import test_base_has_no_pack_terms as term_ratchet  # noqa: E402
GOLDENS = os.path.join(TESTS, "fixtures", "goldens")
PROMO = os.path.join(SKILL, "scripts", "promo.py")
TEXT_CHECK = os.path.join(SKILL, "scripts", "qa", "text_check.py")
SPOKEN_COPY = os.path.join(SKILL, "scripts", "audio", "spoken_copy.py")
JOB_NAME = re.compile(r"^[a-z0-9-]+$")
JOB_OUTPUT_DIR = re.compile(r"^<VIDEO>/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")
MACHINE_PATHS = ("/Users/", "/home/", "/private/", "/var/folders/")
# jobs recorded by validate alone: none since the example pack plain plans (plan QA criterion 27, step 12)
VALIDATE_ONLY = set()
FILM_KEY = "golden01"  # seeded in output_dir so film ids are stable rather than random
PACK_DIR = re.compile(r"<(?:SKILL>/packs|PACKS>|PROJECT>/\.promo-video/packs)/[a-z0-9][a-z0-9-]*(?=/|$)")
packs = term_ratchet.packs
TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")


def check_job(name, job):
    """Refuses a job fixture whose name is not [a-z0-9-]+ or whose project_root or output_dir is not a placeholder."""
    if not JOB_NAME.match(name):
        raise ValueError(f"job fixture name {name!r} must match {JOB_NAME.pattern}")
    out = job.get("output_dir")
    if job.get("project_root") != "<PROJECT>" or not isinstance(out, str) or not JOB_OUTPUT_DIR.match(out) or ".." in out.split("/"):
        raise ValueError(f"job {name}: project_root must be <PROJECT> and output_dir <VIDEO>/..., got {job.get('project_root')!r} and {out!r}")


def jobs(jobs_dir=None):
    """{name: job} for the base example and every job file in jobs_dir; `<PROJECT>` and `<VIDEO>` are filled in per run."""
    with open(os.path.join(SKILL, "references", "job.example.json"), encoding="utf-8") as fh:
        ex = json.load(fh)
    ex["project_root"], ex["output_dir"] = "<PROJECT>", "<VIDEO>/out"
    # the example leaves model_family to fill in (its placeholders are not values); a recorded run fills it first
    ex["model_family"] = {"name": "test-family", "top": "test-top-model", "tweak": "test-tweak-model"}
    out = {"example": ex}
    for f in sorted(os.listdir(jobs_dir)) if jobs_dir else ():
        if f.endswith(".json"):
            with open(os.path.join(jobs_dir, f), encoding="utf-8") as fh:
                out[f[:-5]] = json.load(fh)
    for name, job in out.items():
        check_job(name, job)
    return out


def fill(v, subs):
    if isinstance(v, str):
        for k, x in subs.items():
            v = v.replace(k, x)
        return v
    if isinstance(v, list):
        return [fill(x, subs) for x in v]
    if isinstance(v, dict):
        return {k: fill(x, subs) for k, x in v.items()}
    return v


def normalise(v, subs):
    """subs maps a real path to its placeholder; the longest path is replaced first."""
    if isinstance(v, dict):
        return {k: ("<SKILL_VERSION>" if k == "skill_version" else normalise(x, subs)) for k, x in v.items()}
    if isinstance(v, list):
        return [normalise(x, subs) for x in v]
    if isinstance(v, str):
        for real, ph in sorted(subs.items(), key=lambda kv: -len(kv[0])):
            v = v.replace(real, ph)
        return TIME.sub("<TIME>", PACK_DIR.sub("<PACK>", v))
    return v


def gate_brand(v):
    """Each review stop's gate names the job's brand pack, and the brief and publish stops the page title; the golden
    records them as <BRAND> and <PAGE_TITLE>, as it records paths, so the brand's and the client's names stay in the
    pack (the term ratchet). Tests pin the values themselves (settings.json's golden pins the page title)."""
    for st in v.get("steps", []) if isinstance(v, dict) else []:
        g = st.get("gate") if isinstance(st, dict) else None
        for k, mark in (("brand", "<BRAND>"), ("page_title", "<PAGE_TITLE>")):
            if isinstance(g, dict) and isinstance(g.get(k), str):
                g[k] = mark
    return v


def run(argv, env):
    return subprocess.run([sys.executable, *argv], capture_output=True, text=True, env=env, timeout=120)


def produce():
    """{golden path relative to GOLDENS: data}, recorded now, each pack's terms marked (without_terms)."""
    return {rel: without_terms(v) for rel, v in produce_jobs(jobs(), everything=True, validate_only=VALIDATE_ONLY).items()}


def produce_jobs(job_set, everything=False, validate_only=(), extras=None, text_cases=(), film_inputs=None, approved_script=None,
                 project_packs=None):
    """{<name>/validate.json, settings.json and plan.json: data} for each job in job_set (checked by check_job; the
    names in validate_only get validate.json alone), with everything also the capabilities golden, and with text_cases
    ((golden name prefix, input dir under film_inputs or None for approved_script alone, modes, captions shown with
    the last two words spaced) tuples) the text_check goldens. extras {name: {features, scripts}} gives a job a demo export (features: [{id, enabled}], written into
    the export folder under <out> and pinned in state.json the way the fetch part pins it), and records its
    script template (<name>/template.json) and text_check script rows for each script ({case: text}:
    <name>/text_check/<case>.rows.json). project_packs (a .promo-video folder) is copied into each job's project, so
    the job reads that project's packs; without it the project holds none and the job reads the bundled ones."""
    extras = extras or {}
    for name, job in job_set.items():
        check_job(name, job)
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="pv-golden-"))
    try:
        home = os.path.join(tmp, "home")
        os.makedirs(home)
        env = {"PATH": os.environ.get("PATH", ""), "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"}
        base = {SKILL: "<SKILL>", os.path.realpath(SKILL): "<SKILL>", sys.executable: "<PYTHON>", home: "<HOME>",
                packs.packs_dir(): "<PACKS>"}
        got = {}
        if everything:
            r = run([PROMO, "capabilities"], env)
            if r.returncode:
                raise RuntimeError(f"capabilities exited {r.returncode}: {r.stderr}")
            got["capabilities.json"] = normalise(json.loads(r.stdout), base)
        for name, job in job_set.items():
            project, video = os.path.join(tmp, name, "project"), os.path.join(tmp, name, "video")
            for d in (project, os.path.join(video, "inputs", "supplemental"), os.path.join(video, "job"), os.path.join(video, "out")):
                os.makedirs(d)
            if project_packs:
                shutil.copytree(project_packs, os.path.join(project, ".promo-video"), ignore=shutil.ignore_patterns("tests", "__pycache__"))
            with open(os.path.join(video, "out", "film_key"), "w", encoding="utf-8") as fh:
                fh.write(FILM_KEY + "\n")
            ext = extras.get(name) or {}
            if ext.get("features") is not None:
                db = os.path.join(video, "out", "sources", "db")
                os.makedirs(db)
                body = json.dumps({"readable": True, "features": ext["features"]}, indent=1) + "\n"
                with open(os.path.join(db, "features.json"), "w", encoding="utf-8") as fh:
                    fh.write(body)
                with open(os.path.join(video, "out", "state.json"), "w", encoding="utf-8") as fh:
                    json.dump({"created": "2026-01-01T00:00:00Z", "round": 0, "steps": {}, "approved": [],
                               "export_pin": {"features.json": hashlib.sha256(body.encode("utf-8")).hexdigest()}}, fh)
            jp = os.path.join(video, "job", "job.json")
            with open(jp, "w", encoding="utf-8") as fh:
                json.dump(fill(job, {"<PROJECT>": project, "<VIDEO>": video}), fh, indent=1)
            subs = dict(base, **{project: "<PROJECT>", video: "<VIDEO>"})
            r = run([PROMO, "validate", jp], env)
            # whether this recording ran the job in a project with its own packs or with only the packs the base
            # bundles (project_packs): validate prints the same either way, so the golden says which it was
            packs_read = "project" if project_packs else "bundled"
            got[f"{name}/validate.json"] = normalise({"exit": r.returncode, "packs": packs_read, "stdout": r.stdout.splitlines()}, subs)
            if name in validate_only:
                continue
            r = run([PROMO, "dry-run", jp, "--skip-sources"], env)
            if r.returncode:
                raise RuntimeError(f"{name}: dry-run exited {r.returncode}: {r.stdout}{r.stderr}")
            for f in ("settings", "plan"):
                with open(os.path.join(video, "out", f"{f}.json"), encoding="utf-8") as fh:
                    got[f"{name}/{f}.json"] = gate_brand(normalise(json.load(fh), subs))
            if ext:
                with open(os.path.join(video, "out", "script-template.txt"), encoding="utf-8") as fh:
                    got[f"{name}/template.json"] = {"lines": fh.read().splitlines()}
            for case, text in sorted((ext.get("scripts") or {}).items()):
                film = os.path.join(video, "out", "videos", f"case-{case}")
                os.makedirs(film)
                with open(os.path.join(film, "user_script.txt"), "w", encoding="utf-8") as fh:
                    fh.write(text)
                write_plan(film)  # the script step writes plan.json with the script (SW-12 reads it)
                r = run([TEXT_CHECK, "script", film, "--job", jp], env)
                out = normalise(json.loads(r.stdout), dict(subs, **{film: "<FILM>"}))
                got[f"{name}/text_check/{case}.rows.json"] = {
                    "exit": r.returncode, "checks": [{k: c[k] for k in ("id", "rule", "pass")} for c in out["checks"]],
                    "failed": out["failed"], "warnings": [{k: w[k] for k in ("id", "rule")} for w in out["warnings"]]}
        for prefix, inputs, modes, spaced in text_cases:
            film = os.path.join(tmp, f"film-{prefix}x")
            if inputs:
                shutil.copytree(os.path.join(film_inputs, inputs), film)
            else:
                os.makedirs(film)
            if not os.path.isfile(os.path.join(film, "user_script.txt")):
                shutil.copyfile(approved_script, os.path.join(film, "user_script.txt"))
            if inputs:
                add_captions(film, spaced)
            if "script" in modes:
                write_plan(film)
            if "film" in modes and not os.path.exists(os.path.join(film, "voice-work", "script-spoken.txt")):
                # a film has the TTS input the audio step writes (spoken-copy)
                run([SPOKEN_COPY, "write", "--film", film, "--input", os.path.join(film, "voice-work", "script-spoken.txt")], env)
            subs = dict(base, **{film: "<FILM>"})
            for mode in modes:
                for flags, suffix in (([], ""), (["--kept-script"], "-kept")):
                    r = run([TEXT_CHECK, mode, film, *flags], env)
                    out = normalise(json.loads(r.stdout), subs)
                    key = f"text_check/{prefix}{mode}{suffix}"
                    got[f"{key}.rows.json"] = {
                        "exit": r.returncode, "checks": [{k: c[k] for k in ("id", "rule", "pass")} for c in out["checks"]],
                        "failed": out["failed"], "warnings": [{k: w[k] for k in ("id", "rule")} for w in out["warnings"]]}
                    got[f"{key}.details.json"] = {
                        "checks": [{k: c[k] for k in ("id", "rule", "detail")} for c in out["checks"]],
                        "warnings": [{k: w[k] for k in ("id", "rule", "detail")} for w in out["warnings"]]}
        return got
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def estimated_plan(script, words_per_s=2.0, gap_s=0.8, first_s=1.0):
    """The plan.json a script step writes before any take exists, for text_check script's words budget (SW-12): one
    phrase per paragraph, each paragraph's speech estimated at words_per_s with gap_s before the next; the logo cut 1.0 s
    once the name line (the paragraph ahead of the close) is over, the close 1.75 s past the logo cut, and an end card
    lasting 6.95 s."""
    paras = [p.split() for p in script.split("\n\n") if p.strip()]
    t, phrases = first_s, []
    for i, p in enumerate(paras[:-1], 1):
        phrases.append({"line": i, "word": p[0], "at": round(t, 2)})
        t += len(p) / words_per_s + gap_s
    logo = round(t - gap_s + 1.0, 2)
    phrases.append({"line": len(paras), "word": paras[-1][0], "at": round(logo + 1.75, 2)})
    return {"cuts": [0, logo, round(logo + 6.95, 2)], "phrases": phrases}


def write_plan(film):
    """film/plan.json from its user_script.txt (estimated_plan)."""
    with open(os.path.join(film, "user_script.txt"), encoding="utf-8") as fh:
        plan = estimated_plan(fh.read())
    with open(os.path.join(film, "plan.json"), "w", encoding="utf-8") as fh:
        json.dump(plan, fh, indent=1)


def add_captions(film, spaced):
    """Writes caption_groups.json (the script's words, timed as test_run_learnings.groups does) and the shown
    compositions/captions.html: the script's last two words (a brand's written join, such as a name and a digit) as one
    word as captions.py writes it, or spaced when `spaced`."""
    with open(os.path.join(film, "user_script.txt"), encoding="utf-8") as fh:
        spoken = fh.read().split()
    words = [{"text": t, "start": i * 0.4, "end": i * 0.4 + 0.35} for i, t in enumerate(spoken)]
    groups = [{"frame": 1, "start": 0, "end": words[-1]["end"], "text": "", "words": words}]
    with open(os.path.join(film, "caption_groups.json"), "w", encoding="utf-8") as fh:
        json.dump({"total_duration_s": 12.0, "groups": groups}, fh)
    shown = words if spaced else words[:-2] + [dict(words[-1], start=words[-2]["start"], text=words[-2]["text"] + words[-1]["text"])]
    os.makedirs(os.path.join(film, "compositions"))
    with open(os.path.join(film, "compositions", "captions.html"), "w", encoding="utf-8") as fh:
        fh.write("<script>\n  var GROUPS = " + json.dumps([dict(groups[0], words=shown)]) + ";\n</script>\n")


def homes():
    """This user's home folders: HOME's and the password database's, since HOME may be empty or point elsewhere."""
    found = {os.path.expanduser("~")}
    try:
        import pwd
        found.add(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError):
        pass
    return sorted(h for h in found if len(h.rstrip("/")) > 1)


def leaks(text, home=None):
    """The machine paths `text` names: MACHINE_PATHS and this user's home folders (homes(), else `home`)."""
    found = [p for p in MACHINE_PATHS if p in text]
    for h in homes() if home is None else [home]:
        if len(h.rstrip("/")) > 1 and h in text:
            found.append(h)
    return found


def unsafe_target(rel, root=None):
    """Why a golden at rel may not be written, or None: it is, or sits under, a symlink, or resolves outside the
    goldens folder (root, else GOLDENS)."""
    root = root or GOLDENS
    path = root
    for part in ["", *rel.split("/")]:
        path = os.path.join(path, part) if part else path
        if os.path.islink(path):
            return f"{path} is a symlink"
    top = os.path.realpath(root)
    real = os.path.realpath(os.path.join(root, rel))
    if os.path.commonpath([top, real]) != top or real == top:
        return f"{real} is outside {top}"
    return None


def load(rel, root=None):
    with open(os.path.join(root or GOLDENS, rel), encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- the re-record schedule (plan step 1)
# Each rule masks the part of a golden a step may change, in both the old and the new copy; the step may re-record
# a file only when the two masked copies are equal.

def drop(*path):
    """Removes the value at path ("*" matches every key or list item)."""
    def mask(v, p=path):
        if not p or not isinstance(v, (dict, list)):
            return v
        head, rest = p[0], p[1:]
        if isinstance(v, dict):
            keys = list(v) if head == "*" else [head] if head in v else []
            for k in keys:
                if rest:
                    v[k] = mask(v[k], rest)
                else:
                    del v[k]
        else:
            for i in range(len(v)):
                if head == "*" and rest:
                    v[i] = mask(v[i], rest)
        return v
    return mask


def drop_items(path, test):
    """Removes the list items at path for which test(item) is true."""
    def mask(v):
        def walk(x, p):
            if not p:
                return [i for i in x if not test(i)] if isinstance(x, list) else x
            if isinstance(x, dict):
                keys = list(x) if p[0] == "*" else [p[0]] if p[0] in x else []
                for k in keys:
                    x[k] = walk(x[k], p[1:])
            elif isinstance(x, list) and p[0] == "*":
                return [walk(i, p[1:]) for i in x]
            return x
        return walk(v, path)
    return mask


def in_step(step_id, *fields):
    """Removes fields from the plan's specs for step_id."""
    def mask(v):
        for s in v.get("steps", []):
            if s.get("step") == step_id:
                for f in fields:
                    s.pop(f, None)
        return v
    return mask


def in_part(step_id, part, *fields):
    """Removes fields from the plan's spec for one part of step_id."""
    def mask(v):
        for s in v.get("steps", []):
            if s.get("step") == step_id and s.get("part") == part:
                for f in fields:
                    s.pop(f, None)
        return v
    return mask


def job_arg_of(*scripts):
    """Removes the --job argument from each command and argv list of the named step scripts in the plan's specs."""
    def mask(v):
        for st in v.get("steps", []):
            if isinstance(st.get("commands"), list):
                st["commands"] = [re.sub(r" --job \S+", "", c) if isinstance(c, str) and any(f"/{s} " in c for s in scripts)
                                  else c for c in st["commands"]]
            if isinstance(st.get("argv"), list):
                for a in st["argv"]:
                    if isinstance(a, list) and any(isinstance(x, str) and x.endswith(scripts) for x in a) and "--job" in a:
                        i = a.index("--job")
                        del a[i:i + 2]
        return v
    return mask


text_check_job_arg = job_arg_of("text_check.py")


def project_arg_and_skill_name(v):
    """Removes each --project argument (a brand-reading step names the job's project) from the plan's commands and
    argv lists, and reads the render command's --skill name (an earlier one recorded with a pack term's mark) as the
    base's public name, promo-video."""
    def fix(c):
        return re.sub(r"--skill=\S*promo-video", "--skill=promo-video", re.sub(r" --project \S+", "", c))
    for st in v.get("steps", []) if isinstance(v, dict) else []:
        if isinstance(st.get("commands"), list):
            st["commands"] = [fix(c) if isinstance(c, str) else c for c in st["commands"]]
        for a in st.get("argv") or []:
            while isinstance(a, list) and "--project" in a:
                i = a.index("--project")
                del a[i:i + 2]
            if isinstance(a, list):
                a[:] = [fix(x) if isinstance(x, str) else x for x in a]
        for k in ("after", "before"):
            if isinstance(st.get(k), str):
                st[k] = fix(st[k])
    return v


def without_step_script(script, writes=()):
    """Removes the named step script's command and argv list from each spec, and each of its writes (path endings)."""
    def mask(v):
        for st in v.get("steps", []):
            if isinstance(st.get("commands"), list):
                st["commands"] = [c for c in st["commands"] if not (isinstance(c, str) and f"/{script} " in c)]
            if isinstance(st.get("argv"), list):
                st["argv"] = [a for a in st["argv"] if not (isinstance(a, list) and any(isinstance(x, str) and x.endswith("/" + script) for x in a))]
            if writes and isinstance(st.get("writes"), list):
                st["writes"] = [w for w in st["writes"] if not (isinstance(w, str) and w.endswith(tuple(writes)))]
        return v
    return mask


def is_read_line(x):
    return isinstance(x, str) and x.startswith("READ ")


def is_template_read_line(x):
    """The READ line that points at the job's script template view (promo.py template_read_line)."""
    return is_read_line(x) and "this job's script template (SW-9)" in x


def is_look_doc(x):
    """The look reference as read before step 3 (references/<brand>-look.md) or from the pack it moved to (a look.md)."""
    return isinstance(x, str) and re.search(r"(^|/)([a-z0-9]+-)?look\.md$", x) is not None


def pack_manifests():
    """The pack.json of every pack: the project's and the bundled ones."""
    out = []
    for name in term_ratchet.brands():
        f = os.path.join(packs.brand_dir(name), "pack.json")
        if os.path.isfile(f):
            with open(f, encoding="utf-8") as fh:
                out.append(json.load(fh))
    return out


def modules_turned_on_by(feature):
    """The ids of every pack's feature modules whose `when` names `feature` (features/<id>/feature.json)."""
    out = set()
    for name in term_ratchet.brands():
        fd = os.path.join(packs.brand_dir(name), "features")
        for fid in sorted(os.listdir(fd)) if os.path.isdir(fd) else []:
            f = os.path.join(fd, fid, "feature.json")
            if os.path.isfile(f):
                with open(f, encoding="utf-8") as fh:
                    when = (json.load(fh).get("when") or {}).get("any") or []
                if any(isinstance(c, dict) and c.get("feature") == feature for c in when):
                    out.add(fid)
    return out


def without_display_args(v):
    """A plan with every narration.py --display pair taken out of its commands and argv (the brand pack's caption
    display forms, pack.json display, from step 14)."""
    for st in v.get("steps", []):
        if isinstance(st.get("commands"), list):
            st["commands"] = [re.sub(r" --display \S+", "", c) if isinstance(c, str) and "/narration.py " in c else c
                              for c in st["commands"]]
        for a in st.get("argv") or []:
            if isinstance(a, list) and any(isinstance(x, str) and x.endswith("narration.py") for x in a):
                while "--display" in a:
                    i = a.index("--display")
                    del a[i:i + 2]
    return v


def pack_joins():
    """Every written join of every pack under packs/ ({spoken, written}): what a written-form step changes."""
    return [j for m in pack_manifests() for j in m.get("written_joins") or []]


def joined(v, joins=None):
    """Every string in v with each pack's written joins in their written form: the spoken and written forms of a line
    compare equal."""
    joins = pack_joins() if joins is None else joins
    if isinstance(v, str):
        for j in joins:
            v = re.sub(r"(?<![A-Za-z0-9])" + r"\s+".join(map(re.escape, j["spoken"].split())) + r"(?![A-Za-z0-9])",
                       j["written"], v, flags=re.I).replace(term_mark(j["spoken"]), term_mark(j["written"]))
        return v
    if isinstance(v, list):
        return [joined(x, joins) for x in v]
    if isinstance(v, dict):
        return {k: joined(x, joins) for k, x in v.items()}
    return v


def pack_terms():
    """Every pack's terms and private terms, longest first: the words the term ratchet keeps out of the base."""
    return sorted({t for m in pack_manifests() for t in (m.get("terms") or []) + (m.get("private_terms") or [])},
                  key=lambda t: (-len(t), t))


def term_mark(term):
    """The mark a base golden records in place of a pack term: stable, and no term's letters."""
    return f"<term-{int(hashlib.sha256(term.encode('utf-8')).hexdigest(), 16) % 10 ** 6:06d}>"


def without_terms(v, terms=None):
    """v with each pack term in every string value (dict keys as they are) replaced by its term_mark, matched the way the
    term ratchet matches it (the pack-terms test: no letter or digit before it, any space between its
    words, any case), so a base golden pins the behaviour while the brand's and the clients' words stay in the pack, as
    gate_brand does for the gate's brand. Every term in that form first, then every term in the ratchet's other
    spellings (joined by _, - or nothing, camelCase, a ticket id's digits): a mark recorded before step 14 keeps its
    term."""
    terms = pack_terms() if terms is None else terms
    if isinstance(v, str):
        for t in terms:
            v = re.sub(r"(?<![A-Za-z0-9])" + r"\s+".join(map(re.escape, t.split())), term_mark(t), v, flags=re.I)
        for t in terms:
            v = term_ratchet.term_pattern(t).sub(term_mark(t), v)
        return v
    if isinstance(v, list):
        return [without_terms(x, terms) for x in v]
    if isinstance(v, dict):
        return {k: without_terms(x, terms) for k, x in v.items()}
    return v


TERM_MARK = re.compile(r"<term-\d{6}>")


def default_pack_absent():
    """True when the project has no pack folder for its default brand (a tree with only the bundled example pack)."""
    d = packs.packs_dir()
    return d == packs.bundled_dir() or not os.path.isdir(os.path.join(d, packs.default_brand()))


def equals_golden(got, want, wildcard=None):
    """got == want, except that when the default pack's folder is absent a mark in want stands for any text the pack's
    term was, so a base golden recorded beside that pack still holds without it. With the pack present every mark must
    match exactly (wildcard False)."""
    wildcard = default_pack_absent() if wildcard is None else wildcard
    if isinstance(want, dict):
        return (isinstance(got, dict) and set(got) == set(want)
                and all(equals_golden(got[k], want[k], wildcard) for k in want))
    if isinstance(want, list):
        return isinstance(got, list) and len(got) == len(want) and all(equals_golden(g, w, wildcard) for g, w in zip(got, want))
    if isinstance(want, str) and isinstance(got, str) and got != want:
        if not wildcard or not TERM_MARK.search(want):
            return False
        pattern = re.compile("(.+?)".join(re.escape(p) for p in TERM_MARK.split(want)), re.S)
        return pattern.fullmatch(got) is not None
    return got == want


def without_written_form(v):
    """A text_check golden with the rows and warnings of the brand's written-form rule left out, its failed list and
    exit read again from what is left."""
    rules = {r.get("rule") for m in pack_manifests() for r in m.get("rules") or [] if r.get("type") == "written-form"}
    gone = {c.get("id") for c in v.get("checks", []) if c.get("rule") in rules}
    for k in ("checks", "warnings"):
        if isinstance(v.get(k), list):
            v[k] = [c for c in v[k] if c.get("rule") not in rules]
    if isinstance(v.get("failed"), list):
        v["failed"] = [x for x in v["failed"] if x not in gone]
        v["exit"] = 1 if v["failed"] else 0
    return v


# the plan strings step 15a reworded: the publish step's note named its host "the worker"
HOST_WORDING = (("Run by the worker or", "Run by the host or"), ("stdin the worker pipes", "stdin the host pipes"))


def host_named(v):
    """Every string in v with the phrases step 15a reworded (HOST_WORDING) in their current form."""
    if isinstance(v, str):
        for old, new in HOST_WORDING:
            v = v.replace(old, new)
        return v
    if isinstance(v, list):
        return [host_named(x) for x in v]
    if isinstance(v, dict):
        return {k: host_named(x) for k, x in v.items()}
    return v


# step 15c2 renamed the example job (references/job.example.json): its names, read in their new form on both sides
EXAMPLE_RENAMES = (("Harbor Lights Festival - Card", "Acme Desk Lamp - Launch"), ("harbor-lights-card-promo", "acme-desk-lamp-promo"),
                   ("Harbor Lights Card", "Acme Desk Lamp"), ("the festival's visitors", "people furnishing a home office"))
# the reads entry standing for the feature module files before its rewording (now packs.FEATURE_RULES_LATER)
OLD_FEATURE_READS = re.compile(r"^feature files: \S+ after the fetch part\Z")


def example_renamed(v):
    """Every string in v with the example job's old names (EXAMPLE_RENAMES) in their new form."""
    if isinstance(v, str):
        for old, new in EXAMPLE_RENAMES:
            v = v.replace(old, new)
        return packs.FEATURE_RULES_LATER if OLD_FEATURE_READS.match(v) else v
    if isinstance(v, list):
        return [example_renamed(x) for x in v]
    if isinstance(v, dict):
        return {k: example_renamed(x) for k, x in v.items()}
    return v


def text_at(*path, only=None):
    """Marks the string at path, or each string of the list there, as text that may change ("*" matches every key or
    list item); a value of any other type is left to compare. With `only`, a tuple of prefixes, just the strings that
    start with one of them are marked (the rest still compare)."""
    def mark(x):
        if isinstance(x, str):
            return "<text>" if only is None or x.startswith(only) else x
        return [mark(y) for y in x] if isinstance(x, list) and all(isinstance(y, str) for y in x) else x

    def mask(v, p=path):
        if not isinstance(v, (dict, list)):
            return v
        head, rest = p[0], p[1:]
        keys = (list(v) if head == "*" else [head] if head in v else []) if isinstance(v, dict) else \
            (range(len(v)) if head == "*" else [])
        for k in keys:
            v[k] = mask(v[k], rest) if rest else mark(v[k])
        return v
    return mask


PLAN = re.compile(r"^[^/]+/plan\.json$")
VALIDATE = re.compile(r"^[^/]+/validate\.json$")


def adapter_keys():
    """Every job key that some pack adapter claims (the job_keys of pack.json's adapters)."""
    return sorted({k for m in pack_manifests() for a in m.get("adapters") or [] for k in a.get("job_keys") or []})


def is_adapter_key_message(line):
    """A validate message about a key some pack's adapter claims, or about a key no one claims."""
    return isinstance(line, str) and (" is not a job key" in line or any(
        line.startswith(k + " ") or line.startswith(k + ".") for k in adapter_keys()))
SETTINGS = re.compile(r"^[^/]+/settings\.json$")
TC_ROWS = re.compile(r"^text_check/.+\.rows\.json$")
TC_DETAILS = re.compile(r"^text_check/.+\.details\.json$")
# a brand pack's story goldens (packs/<brand>/tests/goldens): <job>/text_check/<case>.rows.json
JOB_TC_ROWS = re.compile(r"^[^/]+/text_check/.+\.rows\.json$")
CAPS = re.compile(r"^capabilities\.json$")
SPEC_READS = [drop("steps", "*", "reads"), drop("steps", "*", "instructions"), drop_items(("steps", "*", "commands"), is_read_line)]
GATE_FEATURES = [drop("steps", "*", "gate", k) for k in ("features", "export_sha256", "brand", "headless")]
NEW_RULE_ROWS = [drop_items(("checks",), lambda c: c.get("rule") in ("SW-12", "SW-13"))]
SPOKEN_COPY_ROW = drop_items(("checks",), lambda c: c.get("id") == "spoken-copy")
# the feature modules step 12a added, which a pack's own goldens name (modules_turned_on_by its export row); none in the base
STEP_12A_MODULES = set()
STEP_12A_WARNING = drop_items(("warnings",), lambda w: isinstance(w, dict) and w.get("id") in {f"script-template:{i}" for i in STEP_12A_MODULES})
# the agent-facing lines of a step's commands (what to author, read or stop at), as against the runnable ones
AGENT_LINES = ("AUTHOR ", "READ ", "STOP")
SCHEDULE = {
    2: [(CAPS, [drop("packs")])],
    3: [(SETTINGS, [drop("look", "fixed", "end_card", "logo"), drop("look", "fixed", "spec")]),
        (PLAN, [drop_items(("steps", "*", "reads"), is_look_doc)])],
    4: [(TC_DETAILS, [drop("checks", "*", "detail"), drop("warnings", "*", "detail")])],
    5: [(CAPS, [drop("export_dir")]), (PLAN, [in_part("brief", "fetch", "commands", "argv", "writes")])],
    6: [(PLAN, SPEC_READS + GATE_FEATURES + [text_check_job_arg])],
    7: [(PLAN, [drop_items(("steps", "*", "commands"), is_template_read_line)]
         + [drop("steps", "*", "gate", k) for k in ("item", "page_title")])],
    8: [(PLAN, SPEC_READS)],
    # the audio step gains the spoken_copy.py step and its write; audio_check.py and motion_sounds.py gain --job (they
    # read the job's rules); every other field of those steps still compares
    "10a": [(PLAN, SPEC_READS + [drop("steps", "*", "gate", "story"),
                                 without_step_script("spoken_copy.py", (os.path.join("voice-work", "script-spoken.txt"),)),
                                 job_arg_of("audio_check.py", "motion_sounds.py"), joined]),
            # a film's text_check gains the spoken-copy row (its TTS input against the script)
            (SETTINGS, [joined]), (TC_ROWS, [without_written_form, SPOKEN_COPY_ROW]),
            # TC-1 counts the script's words through the joins, so its word counts may change
            (TC_DETAILS, [without_written_form, joined, SPOKEN_COPY_ROW,
                          drop_items(("checks",), lambda c: c.get("id") == "captions-match-script")]),
            # from 10a every base golden records each pack term as its mark: last, after the joins are read
            (re.compile(r"^.+$"), [without_terms])],
    # the voice_samples step gains the audition command (VO-8): its argv is the commands' structured form
    11: [(TC_ROWS, NEW_RULE_ROWS), (TC_DETAILS, NEW_RULE_ROWS), (JOB_TC_ROWS, NEW_RULE_ROWS),
         (PLAN, [in_step("voice_samples", "commands", "argv", "writes")])],
    # the specs of fetch, voice and publish run the brand's adapters through run_adapter.py (argv is the commands'
    # structured form); the client look is read from the export's look.json; a validate message about a key an adapter
    # owns is the adapter's
    12: [(PLAN, [in_part("brief", "fetch", "commands", "argv", "kind", "runner")]
          + [in_step(s, "commands", "argv", "kind", "runner") for s in ("voice_samples", "audio", "publish")]),
         (SETTINGS, [drop("look", "client")]),
         (VALIDATE, [drop_items(("stdout",), is_adapter_key_message)])],
    # the priced-media feature module: each review stop's features gain its entry, and a run without --job warns
    # that a script does not keep its beat (SW-9)
    "12a": [(PLAN, [drop_items(("steps", "*", "gate", "features"), lambda f: isinstance(f, dict) and f.get("id") in STEP_12A_MODULES)]),
            (TC_ROWS, [STEP_12A_WARNING]), (TC_DETAILS, [STEP_12A_WARNING])],
    # SKILL.md's look section no longer names the brand: the settings step's instructions name the new heading; the
    # caption display forms come from the brand pack (a pack with none passes no --display); every base golden records
    # each pack term in the ratchet's other spellings as its mark too (without_terms)
    # and the defaults' _evidence line names the house rule, its dated evidence being the brand pack's
    14: [(PLAN, [in_step("settings", "instructions"), without_display_args]), (SETTINGS, [drop("builder_model", "_evidence")]),
         (re.compile(r"^.+$"), [without_terms])],
    # headless mode is reported by capabilities and by every step spec (false in these interactive runs), and the
    # publish step's note names its host "the host" (HOST_WORDING)
    "15a": [(CAPS, [drop("headless")]), (PLAN, [drop("steps", "*", "headless"), host_named])],
    # the skill names no model: each step spec's builder_model is the id the job's model_family resolved its selector
    # to, beside the new builder_tier and model_family, and settings.json's builder_model and model_family follow
    16: [(PLAN, [drop("steps", "*", "builder_model"), drop("steps", "*", "builder_tier"), drop("steps", "*", "model_family")]),
         (SETTINGS, [drop("builder_model"), drop("model_family")])],
    # the audio step's transcript checks (the take and the narration) gain --job, so they read the heard spellings the
    # job file declares (voice.heard_spellings)
    17: [(PLAN, [job_arg_of("transcript.py")])],
    # every brand-reading step command names the job's project (--project), so it reads the packs promo.py reads, and
    # the render command names the base by its public name
    "15b": [(PLAN, [project_arg_and_skill_name])],
    # the base's wording was rewritten for its public release and its example job renamed (EXAMPLE_RENAMES): only
    # the text fields listed here may change, never an argv, a write, a read, a runner, a kind, a check id or an order;
    # a validate golden also records whether the job read a project's packs or the bundled ones, and the pack terms
    # this step added are recorded as their marks (without_terms)
    "15c2": [(re.compile(r"^.+$"), [example_renamed, without_terms]), (VALIDATE, [drop("packs")]), (CAPS, [text_at("gates", "*", "payload")]),
             (PLAN, [text_at("steps", "*", "commands", only=AGENT_LINES)] + [text_at("steps", "*", k) for k in ("done_when", "note", "instructions")]
              + [text_at("steps", "*", "gate", *k) for k in (("payload",), ("first_film", "means"), ("item", "noun"))]),
             (SETTINGS, [text_at("builder_model", "_evidence"), text_at("look", "fixed", "stage"), text_at("voice", "direction")]),
             (TC_DETAILS, [text_at("checks", "*", "detail"), text_at("warnings", "*", "detail")])],
}
STEP = re.compile(r"^\d+(?:[ab]|c2)?\Z")


def masked(rel, data, step):
    v = copy.deepcopy(data)
    for pattern, masks in SCHEDULE.get(step, []):
        if pattern.match(rel):
            for m in masks:
                v = m(v)
    return v


def record(step, got=None, root=None):
    """Re-records the goldens for plan step `step`: got (else produce()) into root (else GOLDENS)."""
    root = root or GOLDENS
    got, refused, changed = (produce() if got is None else got), [], []

    def refuse(rel, why):
        print(f"REFUSED {rel}: {why}", file=sys.stderr)
        refused.append(rel)

    for rel, new in sorted(got.items()):
        why = unsafe_target(rel, root)
        if why:
            refuse(rel, why)
            continue
        found = leaks(json.dumps(new, ensure_ascii=False))
        if found:
            refuse(rel, f"it names {', '.join(found)}")
            continue
        if os.path.isfile(os.path.join(root, rel)):
            old = load(rel, root)
            if old == new:
                continue
            if masked(rel, old, step) != masked(rel, new, step):
                refuse(rel, f"it changes outside what the schedule allows for step {step}")
                continue
        changed.append(rel)
    if refused:
        print("nothing written", file=sys.stderr)
        return 1
    for rel in changed:
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(got[rel], fh, indent=1, ensure_ascii=False, sort_keys=True)
            fh.write("\n")
        print(f"recorded {rel}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 4 or sys.argv[1] != "record" or sys.argv[2] != "--step" or not STEP.match(sys.argv[3]):
        sys.exit(__doc__)
    sys.exit(record(int(sys.argv[3]) if sys.argv[3].isdigit() else sys.argv[3]))
