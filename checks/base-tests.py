#!/usr/bin/env python3
"""Runs the base tests the way CI and the first-publish gate both run them, and fails on a silent skip.

Usage: base-tests.py [--skill DIR] [--must-run FILE]

Runs `python3 -m unittest discover -v -s tests` in the skill folder, then the numpy classes again with the numpy
environment, then `bash tests/guard_test.sh`. The numpy environment is PROMOSKILL_TEST_PYTHON with
PROMOSKILL_TEST_SITE on PYTHONPATH (a venv built from tests/requirements-ci.txt with `--require-hashes`); it is
required whenever the must-run list names a numpy class. Every class the list names must show at least one passing
test and no skipped one, except the listed may-skip test names. Exit 0 pass, 1 fail, 2 cannot run."""
import argparse
import os
import re
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
STATUS = re.compile(r"(?:^| \.\.\. )(ok|FAIL|ERROR|expected failure|unexpected success|skipped\b.*)$")


def outcomes(log):
    """[(name, dotted id, status)] from a verbose unittest log."""
    out, cur = [], None
    for line in log.split("\n"):
        m = re.match(r"^(\S+) \(([\w.]+)\)", line)
        if m:
            cur = [m.group(1), m.group(2), "?"]
            out.append(cur)
        st = STATUS.search(line) if cur else None
        if st:
            cur[2] = st.group(1)
    return out


def read_list(path):
    lists = {"stdlib": [], "numpy": [], "may-skip": []}
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                kind, name = ln.split(None, 1)
                lists[kind].append(name)
    return lists


def check(log, entries, may_skip, where):
    """[problem] for must-run entries that ran no passing test, or skipped one."""
    problems = []
    results = outcomes(log)
    for e in entries:
        parts = [p for p in e.split(".") if p != "tests"]
        mine = [r for r in results if all(p in r[1].split(".") + [r[0]] for p in parts)]
        if not any(r[2] == "ok" for r in mine):
            problems.append(f"{where}: {e} ran no passing test")
        problems += [f"{where}: {r[0]} ({r[1]}) skipped" for r in mine
                     if r[2].startswith("skipped") and r[0] not in may_skip]
    return problems


def run(cmd, cwd, env):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True, timeout=1800)
    sys.stderr.write(r.stdout[-4000:] + r.stderr[-8000:])
    return r


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", default=os.path.join(os.path.dirname(HERE), "skill"))
    ap.add_argument("--must-run", default=os.path.join(HERE, "must-run.txt"))
    a = ap.parse_args(argv)
    lists = read_list(a.must_run)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    py, site = os.environ.get("PROMOSKILL_TEST_PYTHON"), os.environ.get("PROMOSKILL_TEST_SITE")
    if lists["numpy"] and not (py and site):
        sys.stderr.write("base-tests: PROMOSKILL_TEST_PYTHON and PROMOSKILL_TEST_SITE must name the numpy environment\n")
        return 2
    problems = []
    r = run([sys.executable, "-m", "unittest", "discover", "-v", "-s", "tests"], a.skill, env)
    if r.returncode != 0:
        problems.append("the base suite failed")
    problems += check(r.stderr, lists["stdlib"], lists["may-skip"], "base suite")
    if lists["numpy"]:
        r = run([py, "-m", "unittest", "-v", *lists["numpy"]], a.skill, {**env, "PYTHONPATH": site})
        if r.returncode != 0:
            problems.append("the numpy classes failed")
        problems += check(r.stderr, lists["numpy"], lists["may-skip"], "numpy run")
    if os.path.isfile(os.path.join(a.skill, "tests", "guard_test.sh")):
        if run(["bash", "tests/guard_test.sh"], a.skill, env).returncode != 0:
            problems.append("tests/guard_test.sh failed")
    for p in problems:
        sys.stderr.write(f"base-tests: {p}\n")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
