"""Shared write guard for the promo-video brief scripts.

Rule: a script may write outside every protected project, or inside a protected
project's own top-level promo-brief/ folder, never anywhere else in it. The
protected project of a path is the git checkout that holds it, else the path
itself (its folder for a file).

Containment is decided by file identity (st_dev, st_ino), not by comparing path
strings: every existing ancestor of the resolved output path is compared with
each project root and with that root's promo-brief/. That one check handles
case-insensitive volumes (APFS keeps the typed case), symlinked roots or parent
folders, hardlinks and `..`. The output path itself must not be a symlink.

check_out() only validates. Nothing is written until the caller has validated
every input and calls prepare(), which creates <project>/promo-brief/.gitignore
("*", never clobbering an existing one) so gathered material cannot be committed.
Every file is then written with write_file()/copy_file(), which refuse a symlink
anywhere below the output folder or at the target, and a hardlinked target.
"""
import os
import stat
import sys

GITIGNORE = "# written by promo-video: keep gathered material out of git\n*\n"


def project_of(path):
    """The git checkout that holds `path`, else `path` itself (its folder for a file)."""
    p = os.path.realpath(path)
    d = p if os.path.isdir(p) else os.path.dirname(p)
    probe = d
    while True:
        if os.path.exists(os.path.join(probe, ".git")):
            return probe
        parent = os.path.dirname(probe)
        if parent == probe:
            return d
        probe = parent


def _ident(path, follow=True):
    try:
        st = os.stat(path) if follow else os.lstat(path)
    except OSError:
        return None
    return st.st_dev, st.st_ino


def check_out(out, roots):
    """Validate `out` against the projects of `roots`; write nothing. Returns (resolved out, gitignores to create)."""
    head, tail = os.path.split(out.rstrip(os.sep) or os.sep)
    o = os.path.realpath(out) if tail in ("", ".", "..") else os.path.join(os.path.realpath(head or "."), tail)
    if os.path.islink(o):  # resolve the parents, never the target itself
        sys.exit(f"refusing to write through symlink {o}")
    chain = [o]  # o, its parent, ... up to /
    while os.path.dirname(chain[-1]) != chain[-1]:
        chain.append(os.path.dirname(chain[-1]))
    ids = [_ident(a) for a in chain]
    gitignores = []
    for r in sorted({project_of(x) for x in roots}):
        rid = _ident(r)
        if rid is None or rid not in ids:
            continue  # out is outside this project
        i = ids.index(rid)
        pb = os.path.join(r, "promo-brief")
        try:
            pst = os.lstat(pb)
        except OSError:
            pst = None
        if pst is not None and not stat.S_ISDIR(pst.st_mode):
            sys.exit(f"refusing to write to {o}: {pb} is not a real folder (symlink or file)")
        if i == 0:
            inside = False  # out is the project root itself
        elif pst is not None:
            inside = ids[i - 1] == (pst.st_dev, pst.st_ino)
        else:
            inside = os.path.basename(chain[i - 1]) == "promo-brief"  # will be created
        if not inside:
            sys.exit(f"refusing to write to {o}: inside project {r} but not under its top-level promo-brief/ folder")
        if not os.path.lexists(os.path.join(pb, ".gitignore")):
            gitignores.append(os.path.join(pb, ".gitignore"))
    return o, gitignores


def check_out_for(out, roots, job=None, is_file=False):
    """check_out, except that the job file's own output_dir, or a folder inside it (for a file: its folder), is accepted
    wherever it is, as long as the folder itself is not a symlink: a headless host's or a bake-off's output folder may sit inside
    the project."""
    if job:
        import json
        with open(job, encoding="utf-8") as fh:
            job_out = os.path.realpath(os.path.expanduser(json.load(fh)["output_dir"]))
        o = os.path.abspath(out)
        folder = os.path.dirname(o) if is_file else o
        fr = os.path.realpath(folder)
        if fr == job_out or fr.startswith(job_out + os.sep):
            if os.path.islink(folder.rstrip(os.sep)):
                sys.exit(f"refusing to write through symlink {folder}")
            return o, []
    return check_out(out, roots)


def _no_links(path, base):
    """Exit if `path` or any existing folder between `base` and it is a symlink."""
    rel = os.path.relpath(path, base)
    if rel == os.pardir or rel.startswith(os.pardir + os.sep):
        sys.exit(f"refusing to write to {path}: outside the output folder {base}")
    p = base
    for part in ([] if rel == os.curdir else rel.split(os.sep)):
        p = os.path.join(p, part)
        if os.path.islink(p):
            sys.exit(f"refusing to write through symlink {p}")
        if not os.path.lexists(p):
            return


def check_new(paths, overwrite, base):
    """Exit before anything is written if a target has a symlink on its path, is hardlinked,
    or already exists and --overwrite was not passed."""
    existing = []
    for p in paths:
        _no_links(p, base)
        if os.path.lexists(p):
            if os.lstat(p).st_nlink > 1:
                sys.exit(f"refusing to write to {p}: it is hardlinked to another file")
            existing.append(p)
    if existing and not overwrite:
        sys.exit("refusing to overwrite existing files (pass --overwrite to replace them):\n  "
                 + "\n  ".join(existing))


def prepare(gitignores):
    """Call once everything is validated: create each promo-brief/.gitignore, never clobbering one."""
    for gi in gitignores:
        os.makedirs(os.path.dirname(gi), exist_ok=True)
        try:
            fd = os.open(gi, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        except FileExistsError:
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(GITIGNORE)


def makedirs(path, base):
    _no_links(path, base)
    os.makedirs(path, exist_ok=True)
    _no_links(path, base)


def write_file(path, data, base, overwrite):
    """Write bytes or str to `path` without following a symlink or writing through a hardlink."""
    _no_links(path, base)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | (0 if overwrite else os.O_EXCL), 0o644)
    with os.fdopen(fd, "wb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            sys.exit(f"refusing to write to {path}: not a plain, singly linked file")
        fh.truncate(0)
        fh.write(data.encode("utf-8") if isinstance(data, str) else data)


def copy_file(src, dst, base, overwrite):
    with open(src, "rb") as fh:
        write_file(dst, fh.read(), base, overwrite)
    try:
        os.utime(dst, ns=(os.stat(src).st_atime_ns, os.stat(src).st_mtime_ns), follow_symlinks=False)
    except OSError:
        pass
