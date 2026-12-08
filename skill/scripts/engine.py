"""The HyperFrames CLI every script runs: the latest release unless HYPERFRAMES_BIN names one (engine_check.py is the gate).

Interactive runs use the latest release (npx --yes hyperframes@latest) unless HYPERFRAMES_BIN names a binary. A headless host
(PROMOSKILL_HEADLESS=1) never fetches code at run time: it must set HYPERFRAMES_BIN to the CLI its image installed at
build time, and npx is refused.
"""
import os
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skill_env  # noqa: E402
skill_env.check(os.path.basename(sys.argv[0] or "") or "engine.py")


def hf_argv():
    b = os.environ.get("HYPERFRAMES_BIN")
    if b:
        return shlex.split(b)
    if skill_env.headless():
        sys.exit("headless mode (PROMOSKILL_HEADLESS=1): set HYPERFRAMES_BIN to the HyperFrames CLI the image installed; "
                 "npx is not run in headless mode")
    return ["npx", "--yes", "hyperframes@latest"]
