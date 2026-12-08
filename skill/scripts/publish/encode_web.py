#!/usr/bin/env python3
"""The driver around encode-web.sh: the operator's script never writes into a folder step agents can write.

Usage: ENCODE_ROOT=<dir> python3 encode_web.py <input> <slug> <horizontal|vertical> [poster_seconds]
       ENCODE_ROOT=<dir> python3 encode_web.py --poster-candidates <input> <slug>

1. The input (the approved deliverable, <output_dir>/deliverables/...) is checked through safe_io: no link from the
   output folder down, a regular, singly linked file.
2. encode-web.sh runs with ENCODE_ROOT set to a fresh private folder (mkdtemp, mode 0700) made in ENCODE_ROOT, so its
   outputs and its .tmp/ never land on a path an agent could have planted.
3. On success every file of the new encode is copied through safe_io into ENCODE_ROOT/<slug>.new, which is then swapped
   in for ENCODE_ROOT/<slug> (the old folder renamed aside and removed): a failed copy leaves at most <slug>.new, never a
   half-written <slug>. --poster-candidates does the same for ENCODE_ROOT/.tmp/<slug>-candidates/. The private folder
   is deleted however the script exits. On failure nothing under ENCODE_ROOT changes, the failing checks are printed, and the
   script's exit status is kept.
The guard root is the output folder when ENCODE_ROOT sits inside it (the default <output_dir>/web), else ENCODE_ROOT.
"""
import json
import os
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("encode_web.py")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import safe_io  # noqa: E402


def swap_in(built, target, guard):
    """Copy `built` into <target>.new through safe_io, then swap it in for `target`."""
    new = target + ".new"
    safe_io.remove_tree(new, guard)
    files = safe_io.copy_tree(built, new, guard)
    safe_io.replace_tree(new, target, guard)
    return files


def main():
    args = sys.argv[1:]
    candidates = bool(args) and args[0] == "--poster-candidates"
    if candidates:
        args = args[1:]
    if (candidates and len(args) != 2) or (not candidates and len(args) not in (3, 4)):
        sys.exit(__doc__)
    src, slug = os.path.abspath(args[0]), args[1]
    root = os.path.abspath(os.environ.get("ENCODE_ROOT") or sys.exit("set ENCODE_ROOT to the folder that receives <slug>/"))
    out = os.path.dirname(os.path.dirname(src))  # <output_dir>/deliverables/<file>
    guard = out if root.startswith(out + os.sep) else root
    if src.startswith(out + os.sep):
        safe_io.check_input(src, out)
    with safe_io.private_dir_in(root, guard) as staging:
        cmd = ["bash", os.path.join(HERE, "encode-web.sh")] + (["--poster-candidates", src, slug] if candidates else [src, slug, *args[2:]])
        r = subprocess.run(cmd, env={**os.environ, "ENCODE_ROOT": staging})
        if r.returncode != 0:
            man = os.path.join(staging, slug, "manifest.json")
            if not candidates and os.path.isfile(man):
                failed = [c for c in safe_io.read_json(man, staging).get("checks", []) if not c.get("pass", True)]
                print(json.dumps({"failed_checks": failed}, indent=1), file=sys.stderr)
            sys.exit(r.returncode)
        if candidates:
            name = os.path.join(".tmp", f"{slug}-candidates")
            files = swap_in(os.path.join(staging, name), os.path.join(root, name), guard)
        else:
            files = swap_in(os.path.join(staging, slug), os.path.join(root, slug), guard)
        print(f"encode_web: {len(files)} files in {os.path.join(root, name if candidates else slug)}")


if __name__ == "__main__":
    main()
