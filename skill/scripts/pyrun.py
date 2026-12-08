#!/usr/bin/env python3
"""Run a skill script in a Python environment built only from hash-pinned packages. Standard library only.

Usage: python3 pyrun.py <set> <script.py | -m module> [args...]

<set> names requirements/requirements-<set>.txt (numpy, numpy-pillow, numpy-opencv, numpy-scipy-pillow, pillow,
google-auth, google-genai). Each file pins every package, dependencies included, with sha256 hashes for every wheel
(uv pip compile --universal --python-version 3.11 --generate-hashes from requirements-<set>.in). The environment is
built once per file content under $PROMOSKILL_VENV_DIR (default ~/.cache/promo-video/venvs), outside any output
folder, by `uv pip install --require-hashes --only-binary :all:` (a package whose hash does not match is refused), and
reused while the file is unchanged. A requirements line without a hash is refused before anything is installed. Then
this process is replaced by that environment's python with the given arguments, in isolated mode (-I: no user site,
no PYTHON* variables, no script or working folder on sys.path); only an interactive `-m` keeps the working folder.

Headless mode (PROMOSKILL_HEADLESS=1) never builds: it runs only an environment the image built, refusing one where the
environment folder, any folder above it up to $PROMOSKILL_VENV_DIR, or its bin, lib or .ok is not owned by root or is
writable by group or others, so a step cannot plant an environment a later step runs.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skill_env  # noqa: E402

REQ = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements")


def unhashed(path):
    """Every package line (name==version) not followed by at least one --hash."""
    with open(path, encoding="utf-8") as fh:
        text = re.sub(r"\\\n\s*", " ", fh.read())
    bad = []
    for line in text.splitlines():
        line = line.split(" #", 1)[0].strip()
        if not line or line.startswith("#"):
            continue
        pkg = line.split()[0]
        if "==" not in pkg or "--hash=sha256:" not in line:
            bad.append(pkg)
    return bad


def untrusted(root, venv):
    """Why the prebuilt environment is not root's and read-only, or None."""
    paths = [root, venv] + [os.path.join(venv, n) for n in ("bin", "lib", ".ok")]
    for p in paths:
        try:
            st = os.lstat(p)
        except OSError:
            return f"{p} is missing"
        if st.st_uid != 0 or st.st_mode & 0o022 or os.path.islink(p):
            return f"{p} is not root-owned and read-only"
    return None


def ensure(req):
    """The python of a ready environment for this requirements file."""
    bad = unhashed(req)
    if bad:
        sys.exit(f"refusing {os.path.basename(req)}: not pinned with a hash: {', '.join(bad)}")
    with open(req, "rb") as fh:
        digest = hashlib.sha256(fh.read()).hexdigest()[:16]
    root = os.path.expanduser(os.environ.get("PROMOSKILL_VENV_DIR") or "~/.cache/promo-video/venvs")
    name = os.path.basename(req)[len("requirements-"):-len(".txt")]
    venv = os.path.join(root, f"{name}-{digest}")
    py = os.path.join(venv, "bin", "python")
    if skill_env.headless():
        bad = untrusted(root, venv)
        if bad:
            sys.exit(f"headless mode runs only the image's prebuilt environments: {bad}")
        return py
    if os.path.isfile(os.path.join(venv, ".ok")):
        return py
    if not shutil.which("uv"):
        sys.exit("pyrun.py needs uv to build the hash-pinned environment")
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix=f".{name}-", dir=root)
    try:
        subprocess.run(["uv", "venv", "-q", "--python", ">=3.11", tmp], check=True)
        subprocess.run(["uv", "pip", "install", "-q", "--python", os.path.join(tmp, "bin", "python"), "--require-hashes",
                        "--only-binary", ":all:", "-r", req], check=True)
        open(os.path.join(tmp, ".ok"), "w").close()
        try:
            os.rename(tmp, venv)
        except OSError:
            if not os.path.isfile(os.path.join(venv, ".ok")):  # not another run's finished copy: fail loudly
                raise
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return py


def main():
    skill_env.check("pyrun.py")
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    req = os.path.join(REQ, f"requirements-{sys.argv[1]}.txt")
    if not re.fullmatch(r"[a-z0-9-]+", sys.argv[1]) or not os.path.isfile(req):
        sys.exit(f"unknown environment {sys.argv[1]!r}: see {REQ}")
    py = ensure(req)
    args = sys.argv[2:]
    flags = ["-s", "-E", "-B"] if args[0] == "-m" and not skill_env.headless() else ["-I", "-B"]
    os.execv(py, [py, *flags, *args])


if __name__ == "__main__":
    main()
