"""Reads and writes for the plain steps, which run with credentials on files step agents can write. Standard library only.

Every file a plain step reads, writes, copies or appends under the output folder goes through this module:

- the path must sit under `root` (a film folder or the output folder). No component may be a symlink, from the output
  folder itself (the folder above videos/ for a film) down through `root` to the file: a planted link is never
  followed, at any depth;
- a read (read_bytes, read_text, read_json, copy_into's and copy_hashed's source) opens with O_NOFOLLOW and O_NONBLOCK (a
  planted FIFO is refused, never waited on) and needs a regular file with exactly one link (a planted hardlink to a
  key file is refused) and at most `cap` bytes;
- check_input does the same checks for a file an external tool (ffmpeg, whisper-cli, hyperframes) opens by path; the
  host runs one step at a time and has killed every agent process first (references/headless.md), so nothing can
  swap the file between the check and the tool;
- a write (write_bytes, write_json, tool_output, copy_into's and copy_hashed's target) never opens the target: it creates a fresh file in
  the same folder (O_EXCL) and renames it over the target, replacing a planted link or hardlink instead of writing
  through it. A tool writes into tool_output's fresh file, which is committed only when the tool succeeded;
- an append opens with O_NOFOLLOW and O_NONBLOCK (a planted FIFO is refused) and needs a regular, singly linked file.

A refusal raises UnsafePath, a SystemExit, so a script stops with the reason. scripts/safe_io.mjs is the same for the
Node scripts, and promo.py's handout gate (link_problems) refuses a plain part while any link exists under the output
folder or any folder there cannot be listed.
"""
import contextlib
import fcntl
import json
import os
import shutil
import stat
import tempfile

MB = 1024 * 1024
DEFAULT_CAP = 64 * MB


class UnsafePath(SystemExit):
    pass


def top_of(root):
    """The output folder for `root`: the folder above videos/ for a film folder, else `root` itself."""
    r = os.path.abspath(root)
    return os.path.dirname(os.path.dirname(r)) if os.path.basename(os.path.dirname(r)) == "videos" else r


def _no_link_down(start, end):
    """Refuse a symlink at `start` or at any folder from `start` down to `end` (both absolute, `end` under `start`)."""
    cur = start
    if os.path.islink(cur):
        raise UnsafePath(f"refusing {end}: {cur} is a symlink")
    rel = os.path.relpath(end, start)
    for part in ([] if rel == os.curdir else rel.split(os.sep)):
        cur = os.path.join(cur, part)
        if os.path.islink(cur):
            raise UnsafePath(f"refusing {end}: {cur} is a symlink")
        if not os.path.lexists(cur):
            return


def _chain(path, root, leaf=True):
    """The absolute path, after checking it is under root with no symlink from the output folder down: the target too
    when `leaf` (a read), only its folders otherwise (a write renames over the target, so a link there is replaced)."""
    p = os.path.abspath(path)
    r = os.path.abspath(root)
    if not p.startswith(r.rstrip(os.sep) + os.sep):
        raise UnsafePath(f"refusing {path}: outside {root}")
    _no_link_down(top_of(r), r)
    _no_link_down(r, p if leaf else os.path.dirname(p))
    real = os.path.realpath(p if leaf else os.path.dirname(p))
    rr = os.path.realpath(r)
    if real != rr and not real.startswith(rr.rstrip(os.sep) + os.sep):
        raise UnsafePath(f"refusing {path}: resolves outside {root}")
    return p


def _check_fd(fd, path, cap):
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        raise UnsafePath(f"refusing {path}: not a regular file")
    if st.st_nlink != 1:
        raise UnsafePath(f"refusing {path}: hardlinked ({st.st_nlink} links)")
    if cap is not None and st.st_size > cap:
        raise UnsafePath(f"refusing {path}: over {cap} bytes")
    return st


def _open_checked(p, flags, check, mode=0o644):
    """os.open with O_NOFOLLOW and O_NONBLOCK, so a planted FIFO is refused instead of waited on (a write-only open of
    one with no reader fails at once), then check(fd) and the flag cleared for the caller's blocking I/O."""
    fd = os.open(p, flags | os.O_NOFOLLOW | os.O_NONBLOCK, mode)
    try:
        check(fd)
        fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _refusing(path, fn):
    try:
        return fn()
    except OSError as e:
        raise UnsafePath(f"refusing {path}: {e.strerror}") from None


def _open_read(path, root, cap):
    p = _chain(path, root)
    return _refusing(path, lambda: _open_checked(p, os.O_RDONLY, lambda fd: _check_fd(fd, path, cap)))


def read_bytes(path, root, cap=DEFAULT_CAP):
    with os.fdopen(_open_read(path, root, cap), "rb") as fh:
        data = fh.read(cap + 1)
    if len(data) > cap:
        raise UnsafePath(f"refusing {path}: over {cap} bytes")
    return data


def read_text(path, root, cap=DEFAULT_CAP):
    return read_bytes(path, root, cap).decode("utf-8")


def read_json(path, root, cap=DEFAULT_CAP):
    return json.loads(read_text(path, root, cap))


def exists(path, root):
    """True when `path` is a file this module would read (False when absent; a link still refuses)."""
    p = _chain(path, root)
    return os.path.lexists(p)


def check_input(path, root, cap=None):
    """The absolute path of a file an external tool will open: under root, no link anywhere, regular, one link, and at
    most `cap` bytes when one is given."""
    os.close(_open_read(path, root, cap))
    return os.path.abspath(path)


def src_input(path, film):
    """A source a tool reads for a film: checked with the film as root when inside it, with the output folder as root
    when inside that, and passed through as the operator's own file otherwise."""
    p, f, top = os.path.abspath(path), os.path.abspath(film), top_of(film)
    if p.startswith(f + os.sep):
        return check_input(p, f)
    if p.startswith(top.rstrip(os.sep) + os.sep):
        return check_input(p, top)
    return p


def makedirs(path, root):
    """Create a folder under (or at) root, refusing a symlink from the output folder down to it, before and after."""
    p = os.path.abspath(path)
    check = (lambda: _no_link_down(top_of(p), p)) if p == os.path.abspath(root) else (lambda: _chain(os.path.join(p, "x"), root, leaf=False))
    check()
    os.makedirs(p, exist_ok=True)
    check()
    return p


@contextlib.contextmanager
def private_dir(prefix="pv-"):
    """A fresh folder in the system temp dir (mode 0700, outside every output folder), removed on exit."""
    d = tempfile.mkdtemp(prefix=prefix)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


@contextlib.contextmanager
def private_dir_in(parent, root, prefix=".pv-"):
    """A fresh folder (mkdtemp, mode 0700) inside `parent` under root, for work that must stay on the same drive;
    the parent's chain is checked first, and the folder is removed on exit."""
    makedirs(parent, root)
    d = tempfile.mkdtemp(prefix=prefix, dir=parent)
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def replace_tree(new, target, root):
    """Swap a fully built folder `new` in at `target` (both under root, same parent): the old folder is renamed aside
    and removed, so a reader never sees a half-copied `target` and a failed copy leaves only `new` behind."""
    n = _chain(os.path.join(new, "x"), root, leaf=False)
    t = _chain(target, root, leaf=False)
    old = None
    if os.path.lexists(t):
        old = t + f".old-{os.getpid()}"
        remove_tree(old, root)
        os.rename(t, old)
    os.rename(os.path.dirname(n), t)
    if old:
        remove_tree(old, root)
    return t


def read_nofollow(path):
    """A file outside every output folder (the skill's own files, the job file, an operator's file): opened without
    following a link at the file itself or waiting on a FIFO, refused unless regular."""
    def regular(fd):
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise UnsafePath(f"refusing {path}: not a regular file")
    with os.fdopen(_open_checked(path, os.O_RDONLY, regular), "rb") as fh:
        return fh.read()


def write_beside(path, data):
    """A file outside every output folder (the job file `promo.py init` writes): a fresh file beside it, renamed over."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pv-", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(tmp, path)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)
    return path


def fresh_temp(path, root, suffix=""):
    """A new, empty file beside `path` (created with O_EXCL), for a tool such as ffmpeg to write; commit() moves it."""
    p = _chain(path, root, leaf=False)
    makedirs(os.path.dirname(p), root)
    fd, tmp = tempfile.mkstemp(prefix=".pv-", suffix=suffix or os.path.splitext(p)[1], dir=os.path.dirname(p))
    os.close(fd)
    return tmp


def commit(tmp, path, root):
    """Rename `tmp` over `path`: a symlink or hardlink planted at `path` is replaced, never written through."""
    p = _chain(path, root, leaf=False)
    os.replace(tmp, p)
    return p


@contextlib.contextmanager
def tool_output(path, root, suffix=""):
    """A fresh file for a tool to write `path` into; renamed over `path` when the block finishes, removed otherwise."""
    tmp = fresh_temp(path, root, suffix)
    try:
        yield tmp
        commit(tmp, path, root)
    finally:
        if os.path.lexists(tmp):
            os.remove(tmp)


def write_bytes(path, data, root):
    with tool_output(path, root) as tmp:
        with open(tmp, "wb") as fh:
            fh.write(data.encode("utf-8") if isinstance(data, str) else data)
    return os.path.abspath(path)


def write_json(path, obj, root, **kw):
    return write_bytes(path, json.dumps(obj, **kw), root)


def copy_into(src, src_root, dst, dst_root):
    """Copy one file: the source read with O_NOFOLLOW (single link, under src_root), the target renamed into place."""
    fd = _open_read(src, src_root, None)
    with os.fdopen(fd, "rb") as fin, tool_output(dst, dst_root) as tmp:
        with open(tmp, "wb") as fout:
            shutil.copyfileobj(fin, fout, 1 << 20)
    return os.path.abspath(dst)


def copy_hashed(src, src_root, dst, dst_root, expect, cap=None):
    """Copy one file as copy_into does, hashing the bytes as they are read from the one descriptor, and return their
    sha256. The fresh file is renamed over the target only when that hash is `expect`; otherwise it is removed and
    whatever was at the target stays. A source over `cap` bytes is refused, also when it grows while it is read."""
    import hashlib
    h, n = hashlib.sha256(), 0
    with os.fdopen(_open_read(src, src_root, cap), "rb") as fin:
        tmp = fresh_temp(dst, dst_root)
        try:
            with open(tmp, "wb") as fout:
                for b in iter(lambda: fin.read(1 << 20), b""):
                    n += len(b)
                    if cap is not None and n > cap:
                        raise UnsafePath(f"refusing {src}: over {cap} bytes")
                    h.update(b)
                    fout.write(b)
            if h.hexdigest() == expect:
                commit(tmp, dst, dst_root)
        finally:
            if os.path.lexists(tmp):
                os.remove(tmp)
    return h.hexdigest()


def walk_files(top, root, skip_top=()):
    """Every regular file under `top` (relative paths, sorted), refusing a symlink, a multiply linked file, anything
    that is not a file or folder, and any folder that cannot be listed (the walk raises instead of skipping)."""
    _chain(os.path.join(top, "x"), root, leaf=False)
    out = []

    def fail(e):
        raise UnsafePath(f"refusing {top}: {e}")
    for dp, ds, fs in os.walk(top, onerror=fail):
        if dp == top:
            ds[:] = [d for d in ds if d not in skip_top]
            fs = [f for f in fs if f not in skip_top]
        for n in ds + fs:
            st = os.lstat(os.path.join(dp, n))
            if stat.S_ISLNK(st.st_mode):
                raise UnsafePath(f"refusing {os.path.join(dp, n)}: a symlink")
            if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
                raise UnsafePath(f"refusing {os.path.join(dp, n)}: not a regular file or folder")
            if stat.S_ISREG(st.st_mode):
                if st.st_nlink != 1:
                    raise UnsafePath(f"refusing {os.path.join(dp, n)}: hardlinked")
                out.append(os.path.relpath(os.path.join(dp, n), top))
    return sorted(out)


def copy_tree(src, dst, root, skip_top=()):
    """Copy every file under `src` to `dst` (both under root) through copy_into; returns the relative paths copied."""
    files = walk_files(src, root, skip_top)
    for rel in files:
        copy_into(os.path.join(src, rel), root, os.path.join(dst, rel), root)
    return files


def sha256(path, root):
    import hashlib
    h = hashlib.sha256()
    with os.fdopen(_open_read(path, root, None), "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def remove_tree(path, root):
    """Remove a folder under root if it is there: its parents are checked for links, and a link at the folder itself is
    only unlinked (shutil.rmtree never follows links inside the tree)."""
    p = _chain(path, root, leaf=False)
    if os.path.islink(p):
        os.unlink(p)
    elif os.path.isdir(p):
        shutil.rmtree(p)


def remove(path, root):
    """Remove a file under root if it is there (unlink never follows the file itself; its folders are checked)."""
    p = _chain(path, root, leaf=False)
    if os.path.lexists(p):
        os.unlink(p)


def append_line(path, line, root):
    p = _chain(path, root)
    makedirs(os.path.dirname(p), root)

    def plain(fd):
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise UnsafePath(f"refusing {path}: not a plain, singly linked file")
    fd = _refusing(path, lambda: _open_checked(p, os.O_WRONLY | os.O_APPEND | os.O_CREAT, plain))
    with os.fdopen(fd, "a", encoding="utf-8") as fh:
        fh.write(line.rstrip("\n") + "\n")


def guarded(fn, *a, **k):
    """Run fn (kept for callers written before UnsafePath became a SystemExit)."""
    return fn(*a, **k)
