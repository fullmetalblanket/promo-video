"""Test helper: the skill folder as root owns it in a headless host's image, for tests run from a checkout the developer owns
(standard library only).

  python3 tests/root_owned_skill.py <skill script> [args...]
      runs the script with os.lstat reporting root as the owner of the skill folder and everything under it, and of
      the project's pack folder (PROJECT_PACKS) and everything under it, so headless mode (PROMOSKILL_HEADLESS=1) loads
      the packs as it does in the image; ROOT_OWNED_EXPORT=<folder> also reports
      root for that folder, everything under it and every folder above it, as for an export the host staged

fake_lstat() is the in-process form, for patching packs.os.lstat in a test; image_lstat() is the skill folder and the
project's pack folder as the image has them, for a test process of its own.
"""
import os
import runpy
import sys

SKILL = os.path.realpath(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REAL_LSTAT = os.lstat


def project_packs(start=SKILL):
    """The .promo-video folder of the project the skill sits in (the nearest folder, it or above, containing .promo-video
    or .git, as packs.find_project walks), or None."""
    d = start
    while True:
        if os.path.lexists(os.path.join(d, ".promo-video")) or os.path.lexists(os.path.join(d, ".git")):
            return os.path.join(d, ".promo-video") if os.path.isdir(os.path.join(d, ".promo-video")) else None
        if os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)


PROJECT_PACKS = project_packs()


def outside_dir():
    """A temp folder's parent outside every git checkout and project (a test run may keep TMPDIR inside the project it
    tests), or None."""
    for d in ("/tmp", os.environ.get("TMPDIR"), "/var/tmp"):
        start = os.path.realpath(d) if d and os.path.isdir(d) else None
        d = start
        while d:
            if os.path.lexists(os.path.join(d, ".promo-video")) or os.path.lexists(os.path.join(d, ".git")):
                break
            if os.path.dirname(d) == d:
                return start
            d = os.path.dirname(d)
    return None


def fake_lstat(uids=None, modes=None, under=None):
    """os.lstat with root as every owner, or only under the folder `under` when given, except the paths `uids`
    names; `modes` gives any path its own permission bits."""
    def lstat(p, *a, **k):
        st = list(REAL_LSTAT(p, *a, **k))
        path = os.fspath(p)
        if under is None or (os.path.abspath(path) + os.sep).startswith(under.rstrip(os.sep) + os.sep):
            st[4] = (uids or {}).get(path, 0)
        if modes and path in modes:
            st[0] = (st[0] & ~0o7777) | modes[path]
        return os.stat_result(st)
    return lstat


def image_lstat(export=None):
    """os.lstat with root as the owner of the skill folder, the project's pack folder (PROJECT_PACKS) and, when given,
    the folder `export`, everything under it and every folder above it."""
    skill, root = fake_lstat(under=SKILL), fake_lstat()
    project = fake_lstat(under=PROJECT_PACKS) if PROJECT_PACKS else skill

    def lstat(p, *a, **k):
        q = os.path.abspath(os.fspath(p))
        staged = export and (os.path.commonpath([q, export]) in (q, export))
        packed = PROJECT_PACKS and (q + os.sep).startswith(PROJECT_PACKS + os.sep)
        return (root if staged else project if packed else skill)(p, *a, **k)
    return lstat


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    os.lstat = image_lstat(os.environ.get("ROOT_OWNED_EXPORT"))
    sys.argv = sys.argv[1:]
    runpy.run_path(sys.argv[0], run_name="__main__")
