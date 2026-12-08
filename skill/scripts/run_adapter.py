#!/usr/bin/env python3
"""The one entry point for pack code: starts a single adapter, declared in pack.json by the job's brand pack, in a
process of its own. Needs nothing beyond the standard library.

  run_adapter.py --adapter <id> --job <job.json> [--in <folder>] [--out <folder>]
                 [--from <name>=<path>]... [--to <name>=<path>]... [--append <name>=<path>]...
                 [--plan | --check | --validate] [-- <adapter flags>]

- The adapter starts as `python3 -I <pack>/<script>` inside a new, empty working folder; this module never imports it.
- Its environment is PATH, HOME, LANG and TMPDIR from the caller plus exactly the names its entry's env lists that are
  set. A caller variable no adapter declares is not passed on and is not an error. Before the start the runner drops
  every other name from its own environment and, on Linux, makes itself non-dumpable, so the adapter (the same user)
  cannot read the runner's /proc/<pid>/environ or attach to it.
- PROMOSKILL_* is the base's: a caller variable of that prefix the base does not know is refused, and the pack loader
  refuses any pack with an adapter that declares one.
- --in holds the files the entry's reads names, --out receives its writes. In headless mode (PROMOSKILL_HEADLESS=1) the
  host stages --in (the job file as job.json there) and collects --out; --in and --out are required, --job must be
  <in>/job.json, and --from, --to and --append are refused (the host maps the run's files to the entry's names itself,
  reading them from this command line as the step spec gives it). Interactively the runner stages the reads in its
  working folder: job.json from --job, a publisher's from the run (promo.stage_publish: request.json with the page
  title, the earlier publish.json and the approved encodes), each --from <name>=<path> from that path, and any other
  read from --in when given, else from the export folder (a source adapter) or the top of output_dir; a read the run
  does not have is not staged. Without --out the
  writes land in the working folder, from which --to copies a file to a path of the run and --append adds its one JSON
  object as a line to a log of the run; every such path lies under output_dir.
- Adapter flags after `--` are passed on as given: each a --flag (lowercase), alone or followed by one value of letters,
  digits and . _ : -, nothing else.
- A publisher's stdin is passed through (the page password, kept out of argv and logs); every other adapter gets none.
- --validate runs the adapter on the job alone and prints {"errors": [...]}: the problems with the keys it claims.
- Headless, trusted_input has to pass for pack.json, for the adapter file and for each folder from the pack's root down; trusted_input, and
  a pack under output_dir, --in, --out or an input folder the job names is refused.

The adapter's exit status is this script's.
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import packs  # noqa: E402
BASE_SCRIPTS = os.path.join(os.path.realpath(SKILL), "scripts")  # named in --spec, so pack code imports this base
import safe_io  # noqa: E402
import skill_env  # noqa: E402

JOB_CAP = safe_io.MB
READ_CAP = 64 * safe_io.MB
VALIDATE_TIMEOUT_S = 30
FLAG = re.compile(r"^--[a-z][a-z-]{0,30}\Z")
VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}\Z")
MAPPED = re.compile(r"^([a-z0-9][a-z0-9._-]{0,99})=(/.+)\Z")


def fail(msg):
    sys.exit(f"run_adapter: {msg}")


def _under(path, folder):
    p, f = os.path.realpath(path), os.path.realpath(folder)
    return os.path.commonpath([p, f]) == f


def input_folders(job, a):
    """The folders whose contents come from outside the skill: output_dir, --in, --out, and every source folder the job
    names (sources.folders, sources.export_dir)."""
    srcs = job.get("sources") if isinstance(job.get("sources"), dict) else {}
    named = [job.get("output_dir"), a.in_dir, a.out_dir, srcs.get("export_dir"), *(srcs.get("folders") or [])]
    return [os.path.abspath(os.path.expanduser(d)) for d in named if isinstance(d, str) and d]


def pack_problems(b, entry, job, a):
    """Why the pack cannot be run from in headless mode, or []."""
    probs = []
    for p in (b["dir"], os.path.join(b["dir"], "pack.json"), os.path.join(b["dir"], *entry["script"].split("/"))):
        if not packs.trusted_input(p):
            probs.append(f"{packs.skill_rel(p)} fails trusted_input: a symlink, a file of the running user's, writable by group "
                         "or others, or below a folder others can change")
    probs += [f"the pack lies under {d}" for d in input_folders(job, a) if _under(b["dir"], d)]
    return probs


def adapter_env(entry, env=None):
    env = os.environ if env is None else env
    return {k: env[k] for k in (*packs.ADAPTER_BASE_ENV, *entry["env"]) if k in env}


PR_SET_DUMPABLE = 4


def seal(keep):
    """Drops every name but `keep` from this process's environment and, on Linux, clears its dumpable flag (the
    initial environment a /proc/<pid>/environ read returns stays in memory, so only that flag keeps it from another
    process of the same user)."""
    for k in list(os.environ):
        if k not in keep:
            del os.environ[k]
    if sys.platform.startswith("linux"):
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(PR_SET_DUMPABLE, 0, 0, 0, 0) != 0:
            fail(f"cannot make the runner non-dumpable (errno {ctypes.get_errno()})")


def mapped(pairs, entry, key, job):
    """{name: absolute path} from --from, --to or --append pairs: each name one the entry declares (reads for --from,
    writes for the others) and each path under the job's output_dir."""
    out = os.path.abspath(os.path.expanduser(job["output_dir"])) if isinstance(job.get("output_dir"), str) else None
    res = {}
    for p in pairs or []:
        m = MAPPED.match(p)
        if not m:
            fail(f"{p!r} is not <name>=<absolute path>")
        name, path = m.group(1), os.path.abspath(m.group(2))
        if name not in entry[key]:
            fail(f"{name!r} is not one of the adapter's declared {key}")
        if not (out and _under(path, out)):
            fail(f"{path} is not under the job's output_dir")
        res[name] = path
    return res


def adapter_flags(extra):
    """The flags after `--`, checked: each a --flag (lowercase), alone or followed by one value that is a plain word."""
    prev_flag = False
    for i, x in enumerate(extra):
        if FLAG.match(x):
            prev_flag = True
        elif prev_flag and VALUE.match(x):
            prev_flag = False
        else:
            fail(f"refusing the adapter flag word {x!r}: each is a --flag (lowercase), alone or followed by one value of "
                 "letters, digits and . _ : -")
    return list(extra)


def stage_reads(entry, job_path, job, work, b, a, froms):
    """Interactive runs: copy the entry's reads into <work>/in (job.json from --job, a publisher's from the run, each
    --from from its path, any other from --in, else the export folder or output_dir)."""
    d = os.path.join(work, "in")
    safe_io.makedirs(d, work)
    out = os.path.abspath(os.path.expanduser(job["output_dir"])) if isinstance(job.get("output_dir"), str) else None
    if entry["kind"] == "publisher":
        import promo
        promo.stage_publish(job, job_path, d, plan=a.plan or a.check)
        safe_io.write_bytes(os.path.join(d, "job.json"), safe_io.read_nofollow(job_path), d)
        return d
    for name in entry["reads"]:
        if name == "job.json":
            safe_io.write_bytes(os.path.join(d, name), safe_io.read_nofollow(job_path), d)
            continue
        if name in froms:
            src, root = froms[name], out
        elif a.in_dir:
            src, root = os.path.join(a.in_dir, name), a.in_dir
        elif entry["kind"] == "source" and out:
            exp = packs.export_dir(job, out)
            src, root = os.path.join(exp, name), exp if packs.named_export_dir(job) else out
        elif out:
            src, root = os.path.join(out, name), out
        else:
            fail(f"cannot stage {name}: the job names no output_dir")
        if os.path.lexists(src):  # a read the run does not have (yet) is simply not staged
            safe_io.write_bytes(os.path.join(d, name), safe_io.read_bytes(src, root, READ_CAP), d)
    return d


def collect(out_dir, tos, appends, job):
    """Interactive runs, after the adapter succeeded: --to copies, --append log lines (each one JSON object)."""
    out = os.path.abspath(os.path.expanduser(job["output_dir"]))
    for name, path in tos.items():
        safe_io.makedirs(os.path.dirname(path), out)
        safe_io.copy_into(os.path.join(out_dir, name), out_dir, path, out)
    for name, path in appends.items():
        row = json.loads(safe_io.read_text(os.path.join(out_dir, name), out_dir, safe_io.MB))
        if not isinstance(row, dict):
            fail(f"{name} must hold one JSON object")
        safe_io.append_line(path, json.dumps(row), out)


def parse(argv):
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in argv:
        i = argv.index("--")
        argv, extra = argv[:i], argv[i + 1:]
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    ap.add_argument("--job", required=True)
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--in", dest="in_dir")
    ap.add_argument("--out", dest="out_dir")
    ap.add_argument("--from", dest="froms", action="append", default=[])
    ap.add_argument("--to", dest="tos", action="append", default=[])
    ap.add_argument("--append", dest="appends", action="append", default=[])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--validate", action="store_true")
    a = ap.parse_args(argv)
    a.extra = adapter_flags(extra)
    return a


def load(a):
    """(job, brand, entry, script) for the parsed arguments."""
    try:
        raw = safe_io.read_nofollow(a.job)
        job = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError) as e:
        fail(f"cannot read the job {a.job}: {e}")
    if len(raw) > JOB_CAP or not isinstance(job, dict):
        fail(f"the job file has to be a JSON object of at most {JOB_CAP} bytes")
    try:
        b = packs.load_brand(job)
        entry = packs.adapter(b, a.adapter)
        script = packs.pack_file(b, entry["script"])
    except packs.PackError as e:
        fail(str(e))
    return job, b, entry, script


def main(argv=None):
    a = parse(argv)
    why = skill_env.problem()
    if why:
        fail(why)
    headless = packs.headless()
    for k in ("in_dir", "out_dir"):
        if getattr(a, k):
            setattr(a, k, os.path.abspath(getattr(a, k)))
    if headless:
        if not (a.in_dir and a.out_dir):
            fail("headless mode needs --in and --out: the host stages the adapter's reads in one and collects its writes "
                 "from the other")
        if os.path.abspath(a.job) != os.path.join(a.in_dir, "job.json"):
            fail("headless mode reads the job only as <in>/job.json, the copy the host staged")
        if not (os.path.isdir(a.in_dir) and os.path.isdir(a.out_dir)):
            fail("headless mode needs --in and --out to be folders the host made")
        if a.froms or a.tos or a.appends:
            fail("headless mode takes no --from, --to or --append: the host stages the reads and collects the writes")
    job, b, entry, script = load(a)
    if headless:
        probs = pack_problems(b, entry, job, a)
        if probs:
            fail("refusing to run pack code: " + "; ".join(probs))
    froms = mapped(a.froms, entry, "reads", job)
    tos, appends = mapped(a.tos, entry, "writes", job), mapped(a.appends, entry, "writes", job)
    spec = json.dumps({**{k: entry[k] for k in ("id", "reads", "writes", "hosts")}, "headless": headless, "base": BASE_SCRIPTS})
    with safe_io.private_dir("promoskill-adapter-") as work:
        if a.validate:
            in_dir = os.path.join(work, "in")
            safe_io.makedirs(in_dir, work)
            safe_io.write_bytes(os.path.join(in_dir, "job.json"), safe_io.read_nofollow(a.job), in_dir)
        else:
            in_dir = a.in_dir if headless else stage_reads(entry, a.job, job, work, b, a, froms)
        out_dir = a.out_dir or os.path.join(work, "out")
        if not headless and not (a.plan or a.check) or not a.out_dir:
            safe_io.makedirs(out_dir, out_dir)  # --plan and --check make nothing in the run
        cwd = os.path.join(work, "run")
        safe_io.makedirs(cwd, work)
        argv = [sys.executable, "-I", script, "--in", in_dir, "--out", out_dir, "--spec", spec]
        argv += ["--plan"] if a.plan else ["--check"] if a.check else ["--validate"] if a.validate else []
        argv += a.extra
        env = adapter_env(entry)
        seal(env)
        stdin = None if entry["kind"] == "publisher" and not a.validate else subprocess.DEVNULL
        code = subprocess.run(argv, env=env, cwd=cwd, stdin=stdin).returncode
        if code == 0 and not (headless or a.plan or a.check or a.validate):
            collect(out_dir, tos, appends, job)
        return code


def job_errors(job):
    """What the adapters of the job's brand report as problems with the keys they claim (interactive runs: each key's first
    claimer, started with --validate on the job alone and no declared variable), or [] in headless mode, where pack code
    runs only as the host's adapter user and each adapter checks its keys when it runs."""
    if packs.headless():
        return []
    try:
        b = packs.load_brand(job)
    except packs.PackError:
        return []
    owners = []
    for key in sorted({k for k in _set_keys(job)}):
        a = packs.key_owner(b, key)
        if a and a not in owners:
            owners.append(a)
    errs = []
    for entry in owners:
        errs += _validate(b, entry, job)
    return errs


def _set_keys(job):
    """Every dotted key the job sets, two levels deep."""
    for k, v in job.items():
        yield k
        if isinstance(v, dict):
            for s in v:
                yield f"{k}.{s}"


def _validate(b, entry, job):
    try:
        script = packs.pack_file(b, entry["script"])
    except packs.PackError as e:
        return [str(e)]
    spec = json.dumps({**{k: entry[k] for k in ("id", "reads", "writes", "hosts")}, "headless": False, "base": BASE_SCRIPTS})
    with safe_io.private_dir("promoskill-validate-") as work:
        in_dir, out_dir, cwd = (os.path.join(work, n) for n in ("in", "out", "run"))
        for d in (in_dir, out_dir, cwd):
            safe_io.makedirs(d, work)
        safe_io.write_bytes(os.path.join(in_dir, "job.json"), json.dumps(job), in_dir)
        env = {k: os.environ[k] for k in packs.ADAPTER_BASE_ENV if k in os.environ}
        try:
            r = subprocess.run([sys.executable, "-I", script, "--in", in_dir, "--out", out_dir, "--spec", spec,
                                "--validate"], env=env, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               timeout=VALIDATE_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            return [f"adapter {entry['id']}: its job key check did not finish in {VALIDATE_TIMEOUT_S} s"]
    try:
        res = json.loads(r.stdout)
        errs = res["errors"]
        if r.returncode == 0 and isinstance(errs, list) and all(isinstance(e, str) for e in errs):
            return [e[:400] for e in errs]
    except (ValueError, KeyError, TypeError):
        pass
    return [f"adapter {entry['id']}: its job key check failed (exit {r.returncode}): {r.stderr.strip()[-300:]}"]


if __name__ == "__main__":
    sys.exit(main())
