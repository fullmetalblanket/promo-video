#!/usr/bin/env python3
"""Keep a cut's render before a revision round's rebuild overwrites it (QA-5). Standard library.

Usage: python3 archive_render.py --film <film dir> --round <N>

Copies <film>/renders/video.mp4 to <output folder>/archive/<prefix>-<film name>-before-r<N>-<first 8 of its sha256>/video.mp4
through safe_io, <prefix> being the brand pack's brand.archive_prefix. The build step of every revision round runs it first. A film with no render yet, or a render already
archived (the same sha256), is left alone; nothing is ever removed.
"""
import argparse
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--round", type=int, required=True)
    packs.brand_arg(ap)
    a = ap.parse_args()
    prefix = (packs.select_cli(a.brand, a.project) or packs.run_brand())["pack"]["brand"]["archive_prefix"]
    film = os.path.abspath(a.film)
    out = safe_io.top_of(film)
    mp4 = os.path.join(film, "renders", "video.mp4")
    if not safe_io.exists(mp4, out):
        print(json.dumps({"archived": None, "why": "no render yet"}))
        return
    digest = safe_io.sha256(mp4, out)
    dst = os.path.join(out, "archive", f"{prefix}-{os.path.basename(film)}-before-r{a.round}-{digest[:8]}", "video.mp4")
    if safe_io.exists(dst, out):
        print(json.dumps({"archived": dst, "why": "already archived"}))
        return
    safe_io.copy_into(mp4, out, dst, out)
    print(json.dumps({"archived": dst, "sha256": digest}))


if __name__ == "__main__":
    main()
