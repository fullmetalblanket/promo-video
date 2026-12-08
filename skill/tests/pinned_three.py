"""three.js for the trace and stage-kit tests, at the version new_film.py pins (scripts/film/). Inside a git checkout
that holds this skill, the checkout's own node_modules copy of exactly that version is used; anywhere else it is fetched
once per test process with `npm pack --ignore-scripts`, its sha512 checked against the pinned npm integrity before it is
unpacked (tarfile's data filter: Python 3.12, or an earlier release that has the filter), and removed when the process
exits. A fetch that fails is kept: three_ready() is then true, so the classes that need three.js run, and three_build()
raises the failure in each of them instead of skipping them."""
import atexit
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(SKILL))
_FETCHED = {}


def _pin():
    sys.path.insert(0, os.path.join(SKILL, "scripts", "film"))
    import new_film
    return new_film, new_film.PINS["three"]


def _checkout_copy(version):
    """The checkout's own three.js build/ folder at exactly `version`, or None: only when the skill sits at
    <checkout>/skills/<name> in a git checkout (so nothing outside that checkout is lent), at that exact version."""
    r = subprocess.run(["git", "-C", SKILL, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode or os.path.realpath(r.stdout.strip()) != os.path.realpath(ROOT):
        return None
    store = os.path.join(ROOT, "node_modules", ".pnpm")
    pkg = os.path.join(store, f"three@{version}", "node_modules", "three")
    try:
        with open(os.path.join(pkg, "package.json"), encoding="utf-8") as fh:
            if json.load(fh).get("version") != version:
                return None
    except (OSError, ValueError):
        return None
    build = os.path.join(pkg, "build")
    return build if os.path.isfile(os.path.join(build, "three.module.js")) else None


def _fetch(new_film, version, integrity):
    """The build/ folder of the pinned package fetched with npm; raises RuntimeError when that fails."""
    if not hasattr(tarfile, "data_filter"):
        raise RuntimeError("unpacking three.js needs tarfile's extraction filters: Python 3.12, or a release that has them")
    tmp = tempfile.mkdtemp(prefix="pv-three-")
    atexit.register(shutil.rmtree, tmp, True)
    try:
        r = subprocess.run(["npm", "pack", f"three@{version}", "--silent", "--ignore-scripts", "--pack-destination", tmp],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"npm pack three@{version} took longer than 300 s") from None
    if r.returncode or not r.stdout.strip():
        raise RuntimeError(f"npm pack three@{version} failed: {(r.stderr or r.stdout).strip()[-300:]}")
    tgz = os.path.join(tmp, r.stdout.strip().splitlines()[-1])
    try:
        new_film.verify_pack(tgz, integrity)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None
    with tarfile.open(tgz) as tf:
        tf.extractall(os.path.join(tmp, "x"), filter="data")
    build = os.path.join(tmp, "x", "package", "build")
    if not os.path.isfile(os.path.join(build, "three.module.js")):
        raise RuntimeError(f"three@{version} has no build/three.module.js")
    return build


def _resolve():
    if "build" not in _FETCHED:
        new_film, (version, integrity) = _pin()
        build = _checkout_copy(version)
        if build is None and shutil.which("npm"):
            try:
                build = _fetch(new_film, version, integrity)
            except RuntimeError as e:
                _FETCHED["error"] = str(e)
        _FETCHED["build"] = build
    return _FETCHED["build"]


def three_ready():
    """True when the tests that need three.js should run: it is there, or fetching it failed (they then fail)."""
    return bool(_resolve() or _FETCHED.get("error"))


def three_build():
    """three.js's build/ folder (its parent is the package, for node's resolver), or None when npm is missing; raises
    RuntimeError when the fetch failed."""
    build = _resolve()
    if build is None and _FETCHED.get("error"):
        raise RuntimeError(f"three.js could not be fetched: {_FETCHED['error']}")
    return build
