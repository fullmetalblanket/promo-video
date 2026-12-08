"""The base's own variables (the PROMOSKILL_ prefix): the one check every entry script runs before it reads them.
Standard library only.

A PROMOSKILL_ variable the base does not know is refused, and so is PROMOSKILL_HEADLESS set to anything but "1": a
host that misspells a name or a value would otherwise run outside headless mode without a word. scripts/qa/trace.mjs
holds the same list (tests/test_promo.py checks the two agree)."""
import os
import sys

PREFIX = "PROMOSKILL_"
HEADLESS = PREFIX + "HEADLESS"
KNOWN = tuple(PREFIX + n for n in ("HEADLESS", "TRACE_NO_SANDBOX", "VENV_DIR", "VERSION", "TEST_SITE", "TEST_PYTHON",
                                   "TEST_NO_VMAF", "TEST_HEARD"))


def unknown(env=None):
    """The PROMOSKILL_ names in env (os.environ by default) the base does not know, sorted."""
    env = os.environ if env is None else env
    return sorted(k for k in env if k.startswith(PREFIX) and k not in KNOWN)


def problem(env=None):
    """Why the environment's PROMOSKILL_ variables are refused, or None."""
    env = os.environ if env is None else env
    bad = unknown(env)
    if bad:
        return f"unknown {PREFIX}* variable(s) {', '.join(bad)}: that prefix is the skill's own"
    if HEADLESS in env and env[HEADLESS] != "1":
        return f"{HEADLESS} must be 1 or unset"
    return None


def check(name):
    """Exits naming the script when the environment's PROMOSKILL_ variables are refused."""
    why = problem()
    if why:
        sys.exit(f"{name}: {why}")


def headless():
    """True when a host runs the skill unattended (PROMOSKILL_HEADLESS=1); exits on any other value."""
    v = os.environ.get(HEADLESS)
    if v is None:
        return False
    if v != "1":
        sys.exit(f"{HEADLESS} must be 1 or unset")
    return True
