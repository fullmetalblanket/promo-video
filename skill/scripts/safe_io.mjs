// The Node half of scripts/safe_io.py (see its docstring): reads and writes for the plain steps, which run with
// credentials on files step agents can write. A path must sit under `root` with no symlink from the output folder down; a read
// opens with O_NOFOLLOW and O_NONBLOCK and needs a regular, singly linked file of at most `cap` bytes; a write creates a
// fresh file beside the target and renames it over the target; an append opens with O_NOFOLLOW and O_NONBLOCK and needs
// a regular, singly linked file.
import { closeSync, constants, existsSync, fstatSync, lstatSync, mkdirSync, openSync, readSync, realpathSync, renameSync, rmSync, writeSync } from "node:fs";
import { randomBytes } from "node:crypto";
import { basename, dirname, join, relative, resolve, sep } from "node:path";

export const DEFAULT_CAP = 64 * 1024 * 1024;

export class UnsafePath extends Error {}

const isLink = (p) => { try { return lstatSync(p).isSymbolicLink(); } catch { return false; } };

// the output folder for root: the folder above videos/ for a film folder, else root itself
export function topOf(root) {
  const r = resolve(root);
  return basename(dirname(r)) === "videos" ? dirname(dirname(r)) : r;
}

// refuse a symlink at start or at any folder from start down to end
function noLinkDown(start, end) {
  if (isLink(start)) throw new UnsafePath(`refusing ${end}: ${start} is a symlink`);
  const rel = relative(start, end);
  let cur = start;
  for (const part of rel ? rel.split(sep) : []) {
    cur = join(cur, part);
    if (isLink(cur)) throw new UnsafePath(`refusing ${end}: ${cur} is a symlink`);
    if (!existsSync(cur)) return;
  }
}

// leaf: check the target too (a read or append); a write only checks its folders, since it renames over the target.
// No component may be a symlink from the output folder (topOf) down.
export function chain(path, root, leaf = true) {
  const p = resolve(path);
  const r = resolve(root);
  if (!p.startsWith(r.replace(/\/+$/, "") + sep)) throw new UnsafePath(`refusing ${path}: outside ${root}`);
  noLinkDown(topOf(r), r);
  noLinkDown(r, leaf ? p : dirname(p));
  const target = leaf ? p : dirname(p);
  const real = existsSync(target) ? realpathSync(target) : target;
  const rootReal = realpathSync(root).replace(/\/+$/, "");
  if (real !== rootReal && !(real + sep).startsWith(rootReal + sep)) throw new UnsafePath(`refusing ${path}: resolves outside ${root}`);
  return p;
}

// O_NOFOLLOW and O_NONBLOCK, so a planted FIFO is refused, never waited on (a write-only open of one with no reader
// fails at once); the fd is closed unless it is a regular file. O_NONBLOCK changes no read or write of a regular file.
function openRegular(p, path, flags, mode = 0o644) {
  let fd;
  try { fd = openSync(p, flags | constants.O_NOFOLLOW | constants.O_NONBLOCK, mode); } catch (e) { throw new UnsafePath(`refusing ${path}: ${e.code}`); }
  let st;
  try { st = fstatSync(fd); } catch (e) { closeSync(fd); throw e; }
  if (!st.isFile()) { closeSync(fd); throw new UnsafePath(`refusing ${path}: not a regular file`); }
  return [fd, st];
}

export function readInput(path, root, cap = DEFAULT_CAP) {
  const p = chain(path, root);
  const [fd, st] = openRegular(p, path, constants.O_RDONLY);
  try {
    if (st.nlink !== 1) throw new UnsafePath(`refusing ${path}: hardlinked (${st.nlink} links)`);
    if (st.size > cap) throw new UnsafePath(`refusing ${path}: over ${cap} bytes`);
    const buf = Buffer.alloc(st.size);
    let n = 0;
    while (n < st.size) { const r = readSync(fd, buf, n, st.size - n, n); if (!r) break; n += r; }
    return buf.subarray(0, n);
  } finally {
    closeSync(fd);
  }
}

export function freshTemp(path, root, suffix = "") {
  const p = chain(path, root, false);
  mkdirSync(dirname(p), { recursive: true });
  chain(p, root, false);
  const tmp = join(dirname(p), `.pv-${randomBytes(8).toString("hex")}${suffix}`);
  closeSync(openRegular(tmp, tmp, constants.O_WRONLY | constants.O_CREAT | constants.O_EXCL)[0]);
  return tmp;
}

export function commit(tmp, path, root) {
  const p = chain(path, root, false);
  renameSync(tmp, p);
  return p;
}

export function writeOutput(path, data, root) {
  const tmp = freshTemp(path, root);
  try {
    const [fd] = openRegular(tmp, tmp, constants.O_WRONLY | constants.O_TRUNC);
    try { writeSync(fd, data); } finally { closeSync(fd); }
    return commit(tmp, path, root);
  } finally {
    rmSync(tmp, { force: true });
  }
}

export function appendLine(path, line, root) {
  const p = chain(path, root);
  mkdirSync(dirname(p), { recursive: true });
  const [fd, st] = openRegular(p, path, constants.O_WRONLY | constants.O_APPEND | constants.O_CREAT);
  try {
    if (st.nlink !== 1) throw new UnsafePath(`refusing ${path}: not a plain, singly linked file`);
    writeSync(fd, line.replace(/\n$/, "") + "\n");
  } finally {
    closeSync(fd);
  }
}
