"""Test helper: the project a test job names (project_root), apart from the temp folder its output goes to (standard
library only).

A base test's job names a temp project holding only a .git marker, so the job reads the bundled packs alone wherever the
skill sits, inside a checkout or not; isolate() keeps a base test module's reads with no job to no project too. A pack's
own test run sets PACK_PROJECT to the project its pack lives in, so the base's helper classes build their jobs in that
project, with the job keys its adapters claim (pack_keys).
"""
import os
import shutil
import sys
from unittest import mock

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import packs  # noqa: E402

PACK_PROJECT = None
_ISOLATED = []


def job_project(tmp, name="repo"):
    """The project_root for a test job whose output is under tmp: PACK_PROJECT in a pack's test run, else tmp/<name>, a
    project with no packs."""
    if PACK_PROJECT:
        return PACK_PROJECT
    return temp_project(os.path.join(tmp, name))


def temp_project(path, packs_from=None):
    """path made a project (a .git marker), holding a copy of the .promo-video folder packs_from when given (its tests
    left out)."""
    os.makedirs(os.path.join(path, ".git"), exist_ok=True)
    if packs_from:
        shutil.copytree(packs_from, os.path.join(path, ".promo-video"), dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("tests", "__pycache__"))
    return path


def pack_keys(**keys):
    """The job keys a pack's adapters claim (each given here with its test value) in a pack's test run, else none: the
    bundled packs claim no adapter key."""
    return dict(keys) if PACK_PROJECT else {}


def isolate():
    """For a base test module's setUpModule: its reads with no job see no project, so they read the bundled packs as its
    jobs do. A pack's test run keeps the project its pack lives in."""
    if PACK_PROJECT:
        return
    p = mock.patch.dict(packs._RUN, {"brand": None, "project": "", "project_from": None})
    p.start()
    _ISOLATED.append(p)


def restore():
    """For tearDownModule: undoes isolate()."""
    while _ISOLATED:
        _ISOLATED.pop().stop()
