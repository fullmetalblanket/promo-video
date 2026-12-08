#!/usr/bin/env python3
"""Move older rounds off the main disk so only the live one stays there (house taste QA-6). Standard library.

Usage: python3 offload.py --root <output_dir> --archive <external archive folder> [--round N[letter]] [item ...] [--apply]

Moves what a finished round no longer needs from the job's output folder to the operator's external archive, under a
matching path: <archive>/<the output folder's parent name>/<the output folder's name>/<item>. What goes:
  --round 12b every file in <output_dir>/review/ whose name ends `r<k>[letter] - <cut>[ - <variant>].mp4` for a round
              before the current one (r11, and r12 when the current round is r12b; with --round 12 both r12 and r12b
              stay), and everything in <output_dir>/archive/
  item ...    more paths inside <output_dir>, files or folders: old sources/ snapshots, old render outputs, frame
              caches, generated-video folders. Never the output folder itself and never anything under videos/ (the
              live films, however the name is cased): those are refused, as are `.`, an empty path and any `..`.
Each item is copied through safe_io (no symlink or hardlink is followed), every copied file is read back and its size
and sha256 compared with the source, the item is listed again and must be unchanged, and only then is the source moved
to the Trash: its folders are opened one by one without following a link, and the entry is renamed into a new folder
of its own inside the Trash (~/.Trash) through those open folders, so no item can replace another there. Nothing is ever deleted: a mistake is put back from the Trash. A file
the archive already holds with other bytes stops that item, and an item that cannot be read safely is a row in the
report, not a crash. Without --apply it only prints what it would move, after the same link checks. It refuses an
archive on the same disk as the output folder (that frees nothing) and an archive inside the output folder. Not for a
headless host: its output folder is not kept.

Why the rule exists: a full main disk failed music_bed.py in the middle of a write (ENOSPC), and review renders,
archives and frame caches are what fill it.
"""
import argparse
import json
import os
import re
import stat
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import safe_io  # noqa: E402
import skill_env  # noqa: E402

REVIEW_NAME = re.compile(r"^.+ r(\d{1,4})([a-z0-9]{0,8}) - (?:horizontal|vertical)(?: - [A-Za-z0-9 ().-]{1,80})?\.mp4$")
ROUND_ARG = re.compile(r"^(\d{1,4})([a-z0-9]{0,8})$")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def clean_item(item, root=None):
    """The item as a normalised path inside the output folder, or None when it is not one this script may move. The
    live films' folder is known by what it is, not by how it is spelled: an item whose first part is the same entry on
    disk as <root>/videos (a case-insensitive disk opens `Videos` as `videos`) is refused, and so is any spelling
    that differs from `videos` only by case, whether or not the folder exists."""
    if not isinstance(item, str) or not item.strip() or os.path.isabs(item) or "\0" in item:
        return None
    parts = [p for p in item.split(os.sep) if p not in ("", ".")]
    if not parts or ".." in parts or parts[0].casefold() == "videos":
        return None
    if root is not None:
        try:
            if os.path.samestat(os.lstat(os.path.join(root, parts[0])), os.lstat(os.path.join(root, "videos"))):
                return None
        except OSError:
            pass  # one of the two is not there: nothing to be the same as
    return os.path.join(*parts)


def older_rounds(root, current):
    """Items a finished round leaves behind: review files of rounds before `current` (number, letter), and what
    archive/ holds. A link at review/ or archive/ is refused."""
    items = []
    for name in ("review", "archive"):
        if os.path.islink(os.path.join(root, name)):
            sys.exit(f"refusing: {name}/ in the output folder is a symlink")
    rv = os.path.join(root, "review")
    if os.path.isdir(rv):
        for rel in safe_io.walk_files(rv, root):
            m = REVIEW_NAME.match(os.path.basename(rel))
            if m and (int(m.group(1)), m.group(2)) < current:
                items.append(os.path.join("review", rel))
    ar = os.path.join(root, "archive")
    if os.path.isdir(ar):
        items += sorted(os.path.join("archive", n) for n in os.listdir(ar))
    return items


def files_of(root, item):
    """[(path relative to root, size, sha256)] for one item, a file or a folder; a link anywhere exits."""
    p = os.path.join(root, item)
    safe_io.exists(p, root)
    rels = [os.path.join(item, r) for r in safe_io.walk_files(p, root)] if os.path.isdir(p) else [item]
    return [(r, os.path.getsize(safe_io.check_input(os.path.join(root, r), root)), safe_io.sha256(os.path.join(root, r), root)) for r in rels]


def to_trash(root, item, trash_dir):
    """Move the item to the Trash by a checked path: every folder from the output folder down is opened without
    following a link, the entry is checked not to be a link, and it is renamed into the Trash folder through those
    open folders. Returns None, or why it was not moved."""
    parts = item.split(os.sep)
    fds = []
    try:
        fds.append(os.open(root, DIR_FLAGS))
        for part in parts[:-1]:
            fds.append(os.open(part, DIR_FLAGS, dir_fd=fds[-1]))
        if stat.S_ISLNK(os.stat(parts[-1], dir_fd=fds[-1], follow_symlinks=False).st_mode):
            return "it became a symlink"
        src_fd = fds[-1]
        fds.append(os.open(trash_dir, DIR_FLAGS))
        # each item gets a folder of its own in the Trash, made exclusively (mkdir never reuses a name), so two items
        # with one leaf name moved in one second can never replace one another
        stamp, n = f"{parts[-1]} {time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}", 0
        while True:
            holder = stamp if n == 0 else f"{stamp}-{n}"
            try:
                os.mkdir(holder, 0o700, dir_fd=fds[-1])
                break
            except FileExistsError:
                n += 1
        fds.append(os.open(holder, DIR_FLAGS, dir_fd=fds[-1]))
        os.rename(parts[-1], parts[-1], src_dir_fd=src_fd, dst_dir_fd=fds[-1])
    except OSError as e:
        return f"{e.strerror or e}"
    finally:
        for fd in fds:
            os.close(fd)
    return None


def move(root, dest, item, trash_dir):
    """Copy one item, verify it, list it again, then move the source to the Trash; a row for the report."""
    try:
        src = os.path.join(root, item)
        if not os.path.lexists(src):
            return {"item": item, "moved": False, "why": "missing"}
        files = files_of(root, item)
        for rel, size, sha in files:
            d = os.path.join(dest, rel)
            if os.path.lexists(d) and safe_io.sha256(d, dest) != sha:
                return {"item": item, "moved": False, "why": f"the archive already holds a different {rel}"}
            if safe_io.copy_hashed(os.path.join(root, rel), root, d, dest, sha) != sha:
                return {"item": item, "moved": False, "why": f"{rel} changed while it was copied"}
            if os.path.getsize(d) != size or safe_io.sha256(d, dest) != sha:
                return {"item": item, "moved": False, "why": f"the copy of {rel} does not match its source"}
        if files_of(root, item) != files:
            return {"item": item, "moved": False, "why": "its files changed after they were copied; nothing was moved to the Trash"}
        why = to_trash(root, item, trash_dir)
    except SystemExit as e:  # safe_io refuses by exiting: one unsafe item must not lose the report of the others
        return {"item": item, "moved": False, "why": " ".join(str(e).split())[:300] or "refused"}
    except OSError as e:
        return {"item": item, "moved": False, "why": e.strerror or str(e)}
    if why:
        return {"item": item, "moved": False, "why": f"copied and verified, but the source was not moved to the Trash ({why}); it is left in place"}
    return {"item": item, "moved": True, "files": len(files), "bytes": sum(s for _, s, _ in files)}


def main():
    skill_env.check("offload.py")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", required=True, help="the job's output folder")
    ap.add_argument("--archive", required=True, help="the operator's external archive folder")
    ap.add_argument("--round", help="the current round, with its letter if it has one (12 or 12b): review files of earlier rounds and archive/ go")
    ap.add_argument("items", nargs="*")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--trash-dir", default=os.path.expanduser("~/.Trash"), help="the Trash folder sources are moved into")
    ap.add_argument("--allow-same-disk", action="store_true", help="tests only: an archive on the output folder's own disk")
    a = ap.parse_args()
    if skill_env.headless():
        sys.exit("refusing: offload.py is for an operator's machine, never a headless host")
    root, archive, trash = os.path.realpath(a.root), os.path.realpath(a.archive), os.path.realpath(a.trash_dir)
    if not os.path.isdir(root) or not os.path.isdir(archive):
        sys.exit("refusing: --root and --archive must both be folders that exist (is the external volume mounted?)")
    if (archive + os.sep).startswith(root + os.sep) or (root + os.sep).startswith(archive + os.sep):
        sys.exit("refusing: the archive and the output folder must not contain one another")
    if (trash + os.sep).startswith(root + os.sep):
        sys.exit("refusing: the Trash folder is inside the output folder")
    if os.stat(root).st_dev == os.stat(archive).st_dev and not a.allow_same_disk:
        sys.exit("refusing: the archive is on the same disk as the output folder, so moving there frees nothing")
    current = None
    if a.round is not None:
        m = ROUND_ARG.match(a.round)
        if not m:
            sys.exit("refusing: --round is the current round's number, with its letter if it has one (12 or 12b)")
        current = (int(m.group(1)), m.group(2))
    items = []
    for it in a.items:
        c = clean_item(it, root)
        if c is None:
            sys.exit(f"refusing {it!r}: an item is a path inside the output folder, never the folder itself, videos/ or a path with ..")
        items.append(c)
    items = list(dict.fromkeys(items + (older_rounds(root, current) if current else [])))
    dest = os.path.join(archive, os.path.basename(os.path.dirname(root)), os.path.basename(root))
    if not a.apply:
        for it in items:
            safe_io.exists(os.path.join(root, it), root)  # the same link refusal a real run gives
        print(json.dumps({"would_move": items, "to": dest, "apply": False}, indent=1))
        return
    safe_io.makedirs(dest, archive)
    rows = [move(root, dest, it, trash) for it in items]
    print(json.dumps({"to": dest, "moved": rows, "bytes": sum(r.get("bytes", 0) for r in rows)}, indent=1))
    sys.exit(0 if all(r["moved"] for r in rows) else 1)


if __name__ == "__main__":
    main()
