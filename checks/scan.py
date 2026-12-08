#!/usr/bin/env python3
"""Privacy and generic checks for this repository. Standard library only (plus gitleaks on PATH).

Usage:
  scan.py staged                      what is staged (hooks/pre-commit)
  scan.py push REMOTE URL             each commit and tag going out, their ref names and the resulting tree
                                      (hooks/pre-push; reads the hook's stdin)
  scan.py tree DIR [options]          the files git would commit from DIR (its file list when DIR is a work tree
                                      root, else every file under it)
  scan.py message FILE [options]      one text, such as a commit message

Options for tree and message:
  --generic          the generic checks only, with no project list (CI)
  --project ROOT     read this project's packs rather than the registry (repeatable)
  --corpus DIR       one more folder of private text for the run check (repeatable)
  --literal TEXT     one more token, matched case-sensitively as written (repeatable)
  --allow-runs FILE  the reviewed generic runs to let through (default: checks/allowed-runs.txt here)
  --media-list F     the media fixture list (default: checks/media-fixtures.txt here)

Private checks (staged, push, and tree or message without --generic). The registry `.local/projects` in the main
checkout holds absolute project folders, one per line. For every pack in those projects the scan collects its
`terms` and `private_terms`, a sha256 per pack file, and its private text: every text file in the pack (whole for
prose, string values for JSON, comments and string literals for code; in tests/ only the fixtures, not test code,
goldens or files identical to the project's copy of the base), together with each folder the project names under
`private_corpus` in its pack settings, all read from a commit of the project (its origin/develop, else HEAD) and
never from its working tree (--project-rev names another commit). A term is a hit as words, split over adjacent short
string literals on one line, or (a one-word, letters-only term) joined inside one identifier in any case and separator
style; a pack file's sha256, or a prefix of 12 or more hex characters standing alone, in a scanned text is a hit. A
push stops while a project's origin/develop is not its remote's develop.
Five consecutive words of that text inside a scanned file count as a hit, unless the run is listed in the allowed-runs file (one `<five words> | <reason>` per line, a
reason on each; listed runs that fire are printed). A run never spans a path-shaped token (one holding a `/` or a
file extension) or the name of a scanned file. The scan refuses a missing or empty registry and a listed
project holding no pack.

Generic checks: gitleaks with this repository's .gitleaks.toml over exactly what would be committed, email
addresses, local machine paths, agent session links, data: URIs and long base64 runs (wrapped lines joined), and any
audio, image, font, video, binary or non-UTF-8 file missing from the media fixture list. A `.gitleaksignore` in a
scanned tree is a hit, and gitleaks never reads one.

A push is refused too when a commit's committer is not the configured identity, or its author is neither that
identity nor a bot listed in checks/bot-identities.txt by its exact name and no-reply address; when the configured email is not GitHub's no-reply form; and
when hooks/, checks/ or .gitleaks.toml in the main checkout differ from HEAD or from a commit going out.

Hits are reported as file, line and check, never with the term, hash or text found. Exit 0 clean, 1 on a hit, 2
when the scan cannot run."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

# every git call (and every program started from here) reads the real objects: a replace ref could otherwise show
# a clean twin of a commit or blob in place of the one being pushed
os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
MEDIA_LIST = os.path.join(HERE, "media-fixtures.txt")
ZERO = "0" * 40
SKIP_WALK = {".git"}
NO_PUSH_ENV = os.path.join(".local", "no-push-env")
ALLOWED_RUNS = os.path.join(HERE, "allowed-runs.txt")
RUN_WORDS = 5
GUARDED = ["hooks", "checks", ".gitleaks.toml"]
NOREPLY = "@users.noreply.github.com"


class Refuse(Exception):
    pass


# ---------------------------------------------------------------- term matching
# Same spelling rules as the term ratchet among the base tests (skill/tests/), kept here so the hooks
# do not import a test module: a term's words joined by whitespace, _, -, ., / or nothing, case-insensitive, starting
# where no letter or digit comes before (or at a camelCase join) and ending where no letter follows (or at a camelCase
# join); in capitals also right after other capitals; a term ending in `-` is a ticket-id prefix.
WORD_JOIN = r"[\s_./-]*"
TERM_START = r"(?:(?<![0-9A-Za-z])|(?-i:(?<=[a-z])(?=[A-Z])))"
TERM_END = r"(?:(?![a-zA-Z])|(?-i:(?<=[a-z0-9])(?=[A-Z])))"


def term_words(term):
    words = term.split()
    if len(words) == 1:
        words = [w for w in re.split(r"[-_]", words[0]) if w] or words
    return words


def term_pattern(term):
    if len(term.split()) == 1 and term.endswith("-") and len(term) > 1:
        body = re.escape(term[:-1]) + r"(?:-|_?(?=[0-9]))"
    else:
        body = WORD_JOIN.join(re.escape(w) for w in term_words(term))
        if term[-1:].isalnum():
            caps = WORD_JOIN.join(re.escape(w.upper()) for w in term_words(term))
            return re.compile(f"(?:{TERM_START}{body}{TERM_END}|(?-i:(?<=[A-Z]){caps}(?![a-zA-Z])))", re.I)
    return re.compile(TERM_START + body, re.I)


# ---------------------------------------------------------------- generic patterns
EMAIL = re.compile(r"(?<![0-9A-Za-z._%+-])[0-9A-Za-z._%+-]+@([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*\.[a-zA-Z]{2,})(?![0-9A-Za-z-])")
# RFC 2606 / 6761 names that can never be a real mailbox
RESERVED_DOMAIN = re.compile(r"(^|\.)(example\.(com|org|net)|example|test|invalid|localhost)$", re.I)
MACHINE_PATH = re.compile(
    r"(?<![A-Za-z0-9_.])(?:/Users/[0-9A-Za-z._-]+|/home/[0-9A-Za-z._-]+|[a-zA-Z]:\\+Users\\+[0-9A-Za-z._-]+"
    # [V] and [f]: this file is scanned too, so the pattern must not match its own text
    r"|/[V]olumes/[0-9A-Za-z._-]+|/private/var/[f]olders/|/var/[f]olders/[0-9A-Za-z_]+/)")
# [C] and [c]: as above
SESSION_LINK = re.compile(r"[C]laude-Session:|[c]laude\.ai/code/session", re.I)
DATA_URI = re.compile(r"\bdata:[a-z]+/[0-9a-z.+-]+;base64,", re.I)
BASE64_MIN = 160
BASE64_RUN = re.compile(r"[0-9A-Za-z+/]{%d,}={0,2}" % BASE64_MIN)
# a line that is only base64 (16 or more characters, so ordinary words and short identifiers do not chain)
BASE64_LINE = re.compile(r"[0-9A-Za-z+/]{16,}={0,2}")
MEDIA_EXT = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".aif", ".aiff", ".caf", ".wma",
             ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".heic", ".heif", ".avif",
             ".svg", ".psd", ".ttf", ".otf", ".woff", ".woff2", ".eot", ".ttc", ".mp4", ".mov", ".m4v", ".webm",
             ".mkv", ".avi"}
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".sh", ".css", ".html"}
PROSE_EXT = {".md", ".txt", ""}


def media_magic(head):
    """True when the first bytes are an audio, image, font or video container."""
    if head.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"ID3", b"fLaC", b"OggS", b"wOFF", b"wOF2", b"OTTO",
                        b"\x00\x01\x00\x00\x00", b"true", b"ttcf", b"BM", b"II*\x00", b"MM\x00*", b"8BPS",
                        b"\x1aE\xdf\xa3", b"FORM", b"caff", b"\x00\x00\x01\x00")):
        return True
    if head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"\xff\xf1", b"\xff\xf9"):
        return True
    if head[:4] == b"RIFF" and head[8:12] in (b"WAVE", b"WEBP", b"AVI "):
        return True
    return head[4:8] == b"ftyp"


# ---------------------------------------------------------------- inputs

def git(cwd, *args, input_bytes=None):
    r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, input=input_bytes, timeout=300)
    if r.returncode != 0:
        raise Refuse(f"git {' '.join(args[:2])} failed: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout


def history_rewrite(cwd):
    """Why a push must stop when replacement refs, a graft list or a shallow marker could make git show stand-ins."""
    common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
    replaced = git(cwd, "for-each-ref", "--format=%(refname)", "refs/replace/").decode().split()
    if replaced or any(os.path.exists(os.path.join(common, f)) for f in ("info/grafts", "shallow")):
        return "the checkout holds replacement refs, a graft list or a shallow marker: delete them before pushing"
    return None


def main_checkout(cwd):
    """The main checkout's root (a linked worktree's common .git dir is the main one's)."""
    common = git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip()
    return os.path.dirname(common)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def read_text(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def is_text(data):
    if b"\x00" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def regular_files(top):
    """Paths of regular files under top, not following links, skipping .git."""
    out = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x != ".git" and not os.path.islink(os.path.join(d, x)))
        for f in sorted(files):
            p = os.path.join(d, f)
            if os.path.isfile(p) and not os.path.islink(p):
                out.append(p)
    return out


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def norm_words(text):
    return [w for w in re.split(r"[^a-z0-9]+", text.lower().replace("'", "").replace("’", "")) if w]


# the comments and string literals of a code file: its prose
CODE_PROSE_RE = re.compile(
    r'"""[\s\S]*?"""' r"|'''[\s\S]*?'''" r"|/\*[\s\S]*?\*/" r"|<!--[\s\S]*?-->"
    r"|(?<![:\w])//[^\n]*" r"|(?<![\w$&])#(?![!{])[^\n]*"
    r'|"(?:[^"\\\n]|\\.)*"' r"|'(?:[^'\\\n]|\\.)*'" r"|`(?:[^`\\]|\\.)*`")


def json_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from json_strings(v)
    elif isinstance(value, dict):
        for v in value.values():
            yield from json_strings(v)


def prose_of(text, name):
    """The prose of one private text file, as separate passages (a run never spans two)."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".json":
        try:
            return list(json_strings(json.loads(text)))
        except ValueError:
            return [text]
    if ext in CODE_EXT:
        return [m.group(0) for m in CODE_PROSE_RE.finditer(text)]
    return [text]


class Lists:
    """All the private lists of all registered projects, merged."""

    def __init__(self):
        self.terms = set()
        self.hashes = set()
        self.runs = set()
        self.literals = set()
        self.allowed = set()

    def hash_prefix(self, token):
        """True when `token` is a pack file's sha256 or a prefix of one (12 or more hex characters)."""
        if not hasattr(self, "_prefixes") or self._prefix_count != len(self.hashes):
            self._prefixes = {h[:n] for h in self.hashes for n in range(12, 65)}
            self._prefix_count = len(self.hashes)
        return token in self._prefixes

    def add_text(self, text, name):
        for passage in prose_of(text, name):
            words = norm_words(passage)
            for i in range(len(words) - RUN_WORDS + 1):
                self.runs.add(" ".join(words[i:i + RUN_WORDS]))

    def add_corpus_dir(self, d):
        for p in regular_files(d):
            with open(p, "rb") as fh:
                data = fh.read()
            if is_text(data):
                self.add_text(data.decode("utf-8"), p)

    def add_project(self, root):
        """A project's lists, read from a commit (its origin/develop, else HEAD) and never from its working tree: an
        edit that is not committed changes nothing here."""
        if not os.path.isabs(root):
            raise Refuse(f"the registry names a relative path: {root}")
        rev = project_rev(root)
        files = project_files(root, rev, ".promo-video")
        # recorded base output a pack test compares against: byte-identical to a file of the project's copy of the base
        base_blobs = set(project_files(root, rev, "skills/promo-video").values())
        packs = sorted({rel.split("/")[2] for rel in files if rel.count("/") == 3 and rel.endswith("/pack.json")
                        and rel.startswith(".promo-video/packs/")})
        if not packs:
            raise Refuse(f"a registered project has no pack committed under .promo-video/packs/: {root}")
        for name in packs:
            prefix = f".promo-video/packs/{name}/"
            pack = json.loads(project_blob(root, files[prefix + "pack.json"]).decode("utf-8"))
            for t in list(pack.get("terms") or []) + list(pack.get("private_terms") or []):
                if isinstance(t, str) and t.strip():
                    self.terms.add(t)
            for rel, oid in sorted(files.items()):
                if not rel.startswith(prefix):
                    continue
                data = project_blob(root, oid)
                if data:
                    self.hashes.add(sha256_bytes(data))
                # in a pack's tests/, the fixtures count (a client script there is the project's text), but not the
                # test code, which drives the base and quotes its runner, nor goldens or files copied from the base,
                # which are the base's own output
                parts = rel[len(prefix):].split("/")[:-1]
                test_code = os.path.splitext(rel)[1].lower() in CODE_EXT
                recorded = "tests" in parts and ("goldens" in parts or oid in base_blobs or test_code)
                if is_text(data) and not recorded:
                    self.add_text(data.decode("utf-8"), rel)
        cfg_oid = files.get(".promo-video/packs.json")
        cfg = json.loads(project_blob(root, cfg_oid).decode("utf-8")) if cfg_oid else {}
        for rel in (cfg.get("private_corpus") or []) if isinstance(cfg, dict) else []:
            if not isinstance(rel, str) or os.path.isabs(rel) or ".." in rel.split("/"):
                raise Refuse(f"a private_corpus entry must be a folder inside the project: {rel}")
            if not inside(os.path.join(root, rel), root):
                raise Refuse(f"a private_corpus folder lies outside its project: {rel}")
            corpus = project_files(root, rev, rel)
            if not corpus:
                raise Refuse(f"a private_corpus folder is missing from the project's {rev}: {rel}")
            for crel, oid in sorted(corpus.items()):
                data = project_blob(root, oid)
                if is_text(data):
                    self.add_text(data.decode("utf-8"), crel)

    def load_allowed(self, path):
        """Reviewed generic runs: `<five words> | <reason>` per line. A line without a reason or of the wrong length
        refuses, and so does a run holding a registered term: only generic wording may be listed."""
        if not path or not os.path.isfile(path):
            return
        with open(path, encoding="utf-8") as fh:
            for n, ln in enumerate(fh, 1):
                if not ln.strip() or ln.lstrip().startswith("#"):
                    continue
                run, _, reason = ln.partition("|")
                words = norm_words(run)
                if len(words) != RUN_WORDS or not reason.strip():
                    raise Refuse(f"{path}:{n}: an allowed run is five words, a `|` and a reason")
                if any(term_pattern(t).search(run) for t in self.terms):
                    raise Refuse(f"{path}:{n}: an allowed run holds a registered term; fix the text instead")
                self.allowed.add(" ".join(words))


def project_git(root, *args):
    """git in a registered project with no user or system config and no replacement objects."""
    # a hook's GIT_DIR, GIT_INDEX_FILE and the like point at the checkout, never at the project
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_REPLACE_OBJECTS": "1"})
    r = subprocess.run(["git", "--no-replace-objects", "-C", root, "-c", "core.fsmonitor=false", *args],
                       capture_output=True, env=env, timeout=300)
    if r.returncode != 0:
        raise Refuse(f"git {args[0]} failed in the project {root}: {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    return r.stdout


# --project-rev: the commit every project's lists are read from instead (a test checks a branch against its own text)
PROJECT_REV = None


def project_rev(root):
    """The commit a project's lists are read from: --project-rev when given, else origin/develop, else HEAD."""
    for rev in ([PROJECT_REV] if PROJECT_REV else ["refs/remotes/origin/develop", "HEAD"]):
        try:
            project_git(root, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
            return rev
        except Refuse:
            continue
    raise Refuse(f"a registered project has no pack (no commit to read its lists from): {root}")


def project_files(root, rev, path):
    """{path: blob id} for the regular files under `path` in `rev` (links and submodules left out)."""
    out = {}
    for entry in project_git(root, "ls-tree", "-r", "-z", rev, "--", path).decode("utf-8", "replace").split("\0"):
        m = re.match(r"^(100644|100755) blob ([0-9a-f]+)\t(.+)$", entry, re.S)
        if m:
            out[m.group(3)] = m.group(2)
    return out


def project_blob(root, oid):
    return project_git(root, "cat-file", "blob", oid)


def load_registry(main_root):
    reg = os.path.join(main_root, ".local", "projects")
    if not os.path.isfile(reg):
        raise Refuse("the project registry .local/projects is missing: run setup.sh")
    with open(reg, encoding="utf-8") as fh:
        roots = [ln.strip() for ln in fh if ln.strip() and not ln.lstrip().startswith("#")]
    if not roots:
        raise Refuse("the project registry .local/projects is empty")
    return roots


def build_lists(projects, corpus=(), literals=(), allowed=None):
    lists = Lists()
    for root in projects:
        lists.add_project(root)
    for d in corpus:
        if not os.path.isdir(d):
            raise Refuse(f"no such corpus folder: {d}")
        lists.add_corpus_dir(d)
    lists.literals.update(x for x in literals if x)
    lists.load_allowed(allowed)
    return lists


# ---------------------------------------------------------------- the checks

def load_media_list(path):
    allowed = set()
    if not os.path.isfile(path):
        raise Refuse(f"the media fixture list is missing: {path}")
    with open(path, encoding="utf-8") as fh:
        for ln in fh:
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                digest, rel = ln.split(None, 1)
                allowed.add((rel, digest))
    return allowed


def line_of(text, pos):
    return text.count("\n", 0, pos) + 1


# names of the files being scanned, which break a five-word run like any other path-shaped token
FILE_NAMES = set()


def path_shaped(chunk):
    bare = chunk.strip("`'\"()[]{}<>,;:!?*").rstrip(".")
    return "/" in bare or "\\" in bare or bool(re.search(r"\w\.[^\W\d_]\w{0,5}$", bare)) \
        or bare.lower() in FILE_NAMES


IDENTIFIER = re.compile(r"[0-9A-Za-z]+(?:[_.-][0-9A-Za-z]+)*")
HEX_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{12,64}(?![0-9A-Za-z])")
ADJACENT_LITERALS = re.compile(r"""(["'])([^"'\n]{0,40})\1[ \t]*\+?[ \t]*(["'])([^"'\n]{0,40})\3""")


def join_literals(text):
    """The text with each run of adjacent short string literals on one line merged into one literal."""
    while True:
        merged = ADJACENT_LITERALS.sub(lambda m: m.group(1) + m.group(2) + m.group(4) + m.group(1), text)
        if merged == text:
            return text
        text = merged


def scan_text(label, text, lists, generic):
    """[(label, line, check)] for one text (a file's path is scanned with line 0)."""
    hits = []
    if lists is not None:
        # adjacent short string literals ("ab" + "cd", or "ab" "cd") read as one, line numbers kept
        joined = join_literals(text)
        for t in sorted(lists.terms):
            for m in term_pattern(t).finditer(joined):
                hits.append((label, line_of(joined, m.start()), "private term"))
            # a one-word, letters-only term inside one identifier (getabcdid, AB_CD_X, ab-cd-id), case and separators
            # dropped; terms shorter than four letters would match too much, and a path-shaped or multi-word term
            # keeps the exact rule above (its words alone are ordinary words)
            letters = t.lower()
            if re.fullmatch(r"[a-z]{4,}", letters):
                for m in IDENTIFIER.finditer(joined):
                    if letters in re.sub(r"[^a-z0-9]", "", m.group(0).lower()):
                        hits.append((label, line_of(joined, m.start()), "private term"))
        # a pack file's sha256, whole or as a prefix of 12 or more hex characters standing as its own token
        for m in HEX_TOKEN.finditer(text):
            if lists.hash_prefix(m.group(0).lower()):
                hits.append((label, line_of(text, m.start()), "the sha256 of a registered pack file"))
        for lit in sorted(lists.literals):
            start = text.find(lit)
            while start >= 0:
                hits.append((label, line_of(text, start), "listed token"))
                start = text.find(lit, start + 1)
        if lists.runs:
            words, starts = [], []
            for chunk in re.finditer(r"\S+", text):
                if path_shaped(chunk.group(0)):
                    # a path or file name breaks a run: its words are the base's layout, not prose
                    words.append(None)
                    starts.append(chunk.start())
                    continue
                for m in re.finditer(r"[0-9A-Za-z'’]+", chunk.group(0)):
                    w = re.sub(r"['’]", "", m.group(0)).lower()
                    if w:
                        words.append(w)
                        starts.append(chunk.start() + m.start())
            for i in range(len(words) - RUN_WORDS + 1):
                if None in words[i:i + RUN_WORDS]:
                    continue
                run = " ".join(words[i:i + RUN_WORDS])
                if run in lists.runs:
                    if run in lists.allowed:
                        # an allowed run is generic and listed in a tracked file, so it may be printed
                        sys.stderr.write(f"scan: {label}:{line_of(text, starts[i])}: allowed run: {run}\n")
                    else:
                        hits.append((label, line_of(text, starts[i]), "five-word run from a private text"))
    if generic:
        for m in EMAIL.finditer(text):
            if not RESERVED_DOMAIN.search(m.group(1)):
                hits.append((label, line_of(text, m.start()), "email address"))
        for m in MACHINE_PATH.finditer(text):
            hits.append((label, line_of(text, m.start()), "machine path"))
        for m in SESSION_LINK.finditer(text):
            hits.append((label, line_of(text, m.start()), "agent session link"))
        for m in DATA_URI.finditer(text):
            hits.append((label, line_of(text, m.start()), "data: URI"))
        for line in base64_runs(text):
            hits.append((label, line, "long base64 run"))
    return hits


def base64_runs(text):
    """First lines of base64 runs of BASE64_MIN or more characters, counting lines that hold only base64 (wrapped
    output such as `base64 -b 76`) as one run."""
    out, start, length = [], None, 0
    for n, line in enumerate(text.split("\n"), 1):
        s = line.strip()
        if BASE64_LINE.fullmatch(s) and re.search(r"[0-9+/]", s) and re.search(r"[a-z]", s) and re.search(r"[A-Z]", s):
            if start is None:
                start, length = n, 0
            length += len(s)
            continue
        if start is not None and length >= BASE64_MIN:
            out.append(start)
        start = None
        if BASE64_RUN.search(s):
            out.append(n)
    if start is not None and length >= BASE64_MIN:
        out.append(start)
    return out


def scan_files(top, rels, lists, generic, media_list):
    """Scan the files `rels` under `top`: path, text, hash, media and binary content."""
    FILE_NAMES.update(os.path.basename(r).lower() for r in rels)
    hits = []
    allowed = load_media_list(media_list) if generic else set()
    for rel in rels:
        p = os.path.join(top, rel)
        if os.path.basename(rel) == ".gitleaksignore":
            # gitleaks would skip every finding such a file lists
            hits.append((rel, 0, "a .gitleaksignore file"))
        if os.path.islink(p) or not os.path.isfile(p):
            continue
        with open(p, "rb") as fh:
            data = fh.read()
        hits += [(rel, 0, check) for _, _, check in scan_text(rel, rel, lists, generic)]
        digest = sha256_bytes(data)
        listed = (rel.replace(os.sep, "/"), digest) in allowed
        if lists is not None and data and digest in lists.hashes:
            hits.append((rel, 0, "same bytes as a registered pack file"))
        if generic and not listed:
            if os.path.splitext(rel)[1].lower() in MEDIA_EXT or media_magic(data[:16]):
                hits.append((rel, 0, "audio, image, font or video file not in the media fixture list"))
            elif not is_text(data):
                hits.append((rel, 0, "binary or non-UTF-8 file not in the media fixture list"))
        if not listed:
            hits += scan_text(rel, read_text(data), lists, generic)
    return hits


def gitleaks(top, config):
    exe = shutil.which("gitleaks")
    if not exe:
        raise Refuse("gitleaks is not on PATH; install it before committing or pushing here")
    if not os.path.isfile(config):
        raise Refuse(f"the gitleaks config is missing: {config}")
    with tempfile.TemporaryDirectory() as no_ignores:
        # an empty folder as the ignore path, so no .gitleaksignore (in the tree or the working folder) is read
        r = subprocess.run([exe, "dir", top, "--config", config, "--no-banner", "--redact", "--exit-code", "1",
                            "--ignore-gitleaks-allow", "--gitleaks-ignore-path", no_ignores, "--log-level", "error"],
                           capture_output=True, text=True, timeout=600)
    if r.returncode == 0:
        return []
    if r.returncode == 1:
        sys.stderr.write(r.stdout + r.stderr)
        return [("(tree)", 0, "gitleaks finding (above, redacted)")]
    raise Refuse(f"gitleaks could not run (exit {r.returncode}): {r.stderr.strip()[-400:]}")


def tree_files(top):
    """Relative paths of the files git would commit from top, else every file under it."""
    if os.path.isdir(os.path.join(top, ".git")) or os.path.isfile(os.path.join(top, ".git")):
        out = git(top, "ls-files", "-z", "--cached", "--others", "--exclude-standard").decode("utf-8", "replace")
        return sorted({r for r in out.split("\0") if r})
    rels = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_WALK)
        rels += [os.path.relpath(os.path.join(d, f), top) for f in sorted(files)]
    return rels


def copy_files(top, rels, dest):
    """Copy exactly `rels` from top into dest (regular files only), so gitleaks sees nothing else."""
    for rel in rels:
        src = os.path.join(top, rel)
        if os.path.islink(src) or not os.path.isfile(src):
            continue
        out = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copyfile(src, out)


# ---------------------------------------------------------------- git plumbing for the hooks

def materialise(cwd, entries, dest):
    """Write blobs [(path, blob sha)] under dest; returns the relative paths written."""
    if not entries:
        return []
    batch = git(cwd, "cat-file", "--batch", input_bytes="".join(f"{sha}\n" for _, sha in entries).encode())
    pos, rels = 0, []
    for rel, _sha in entries:
        nl = batch.index(b"\n", pos)
        header = batch[pos:nl].split()
        size = int(header[2])
        data = batch[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
        out = os.path.join(dest, rel)
        if not inside(os.path.join(os.path.dirname(out), "x"), dest):
            raise Refuse(f"a path leaves the scan folder: {rel}")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as fh:
            fh.write(data)
        rels.append(rel)
    return rels


def ls_tree(cwd, rev, paths=None):
    out = git(cwd, "ls-tree", "-r", "-z", rev, *(["--", *paths] if paths else [])).decode("utf-8", "replace")
    entries = []
    for rec in out.split("\0"):
        if not rec:
            continue
        meta, rel = rec.split("\t", 1)
        mode, kind, sha = meta.split()
        if kind == "blob":
            entries.append((rel, sha))
    return entries


def staged_entries(cwd):
    names = git(cwd, "diff", "--cached", "--name-only", "-z", "--diff-filter=ACMRT").decode("utf-8", "replace")
    paths = [p for p in names.split("\0") if p]
    if not paths:
        return []
    out = git(cwd, "ls-files", "-s", "-z", "--", *paths).decode("utf-8", "replace")
    entries = []
    for rec in out.split("\0"):
        if rec:
            meta, rel = rec.split("\t", 1)
            entries.append((rel, meta.split()[1]))
    return entries


def no_push_refusal(main_root, environ):
    """Why a push is refused because a variable from the no-push list has been set, or None."""
    p = os.path.join(main_root, NO_PUSH_ENV)
    if not os.path.isfile(p):
        return f"{NO_PUSH_ENV} is missing: run setup.sh"
    with open(p, encoding="utf-8") as fh:
        for ln in fh:
            name = ln.strip()
            if name and not name.startswith("#") and name in environ:
                return f"{name} is set: only the maintainer pushes from this checkout"
    return None


def guarded_drift(main_root, revs):
    """[reason] when hooks/, checks/ or .gitleaks.toml in the main checkout differ from HEAD or from a pushed commit."""
    out = []
    untracked = git(main_root, "ls-files", "-o", "--exclude-standard", "--", *GUARDED).decode().split()
    if untracked:
        out.append("untracked files under hooks/, checks/ or .gitleaks.toml in the main checkout")
    for rev in ["HEAD", *revs]:
        r = subprocess.run(["git", "-C", main_root, "diff", "--quiet", rev, "--", *GUARDED], capture_output=True)
        if r.returncode != 0:
            out.append(f"hooks/, checks/ or .gitleaks.toml in the main checkout differ from {rev[:12]}: the checks that "
                       "run are not the reviewed ones")
    return out


def identity_problems(cwd, commits):
    """[reason] for pushed commits not made under the checkout's configured no-reply identity."""
    name = git(cwd, "config", "--get", "user.name").decode().strip()
    email = git(cwd, "config", "--get", "user.email").decode().strip()
    if not email.endswith(NOREPLY):
        return ["the checkout's user.email is not in GitHub's no-reply form: run setup.sh"]
    own = f"{name} <{email}>"
    bots = load_bot_identities()
    out = []
    for c in commits:
        an, ae, cn, ce = git(cwd, "log", "-1", "--format=%an%x00%ae%x00%cn%x00%ce", c).decode().strip().split("\0")
        bot = f"{an} <{ae}>" in bots
        # a merged update keeps its bot author; the merge itself is still the checkout's own
        if f"{cn} <{ce}>" != own or (f"{an} <{ae}>" != own and not bot):
            out.append(f"{c[:12]}: author or committer is not the configured identity or a listed bot")
    return out


BOT_LINE = re.compile(r"^[^<>]+ <[0-9]+\+[^<>@\s]+" + re.escape(NOREPLY) + ">$")


def load_bot_identities():
    """`name <no-reply address>` lines from checks/bot-identities.txt: authors a merged update may keep, matched
    exactly. A line in any other form refuses the scan."""
    path = os.path.join(HERE, "bot-identities.txt")
    if not os.path.isfile(path):
        return set()
    out = set()
    with open(path, encoding="utf-8") as fh:
        for n, ln in enumerate(fh, 1):
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            if not BOT_LINE.match(ln):
                raise Refuse(f"{path}:{n}: a bot line is its name and its documented no-reply address in <>")
            out.add(ln)
    return out


# ---------------------------------------------------------------- modes

def report(hits, problems=()):
    for p in problems:
        sys.stderr.write(f"scan: refused: {p}\n")
    for label, line, check in sorted(set(hits)):
        sys.stderr.write(f"scan: {label}:{line}: {check}\n")
    return 1 if hits or problems else 0


def run_on_tree(top, rels, lists, messages=()):
    """Every check over exactly `rels` under top, plus texts such as commit messages."""
    hits = scan_files(top, rels, lists, True, MEDIA_LIST)
    for label, text in messages:
        hits += scan_text(label, text, lists, True)
    with tempfile.TemporaryDirectory() as exact:
        copy_files(top, rels, exact)
        for i, (_label, text) in enumerate(messages):
            with open(os.path.join(exact, f".message-{i}.txt"), "w", encoding="utf-8") as fh:
                fh.write(text)
        hits += gitleaks(exact, os.path.join(REPO, ".gitleaks.toml"))
    return hits


def hook_lists(main_root):
    return build_lists(load_registry(main_root), allowed=ALLOWED_RUNS)


def load_project_origins(main_root):
    """{project root: origin address} as setup.sh recorded them in .local/project-origins."""
    path = os.path.join(main_root, ".local", "project-origins")
    out = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            for ln in fh:
                proj, _, url = ln.rstrip("\n").partition("\t")
                if proj:
                    out[proj] = url
    return out


def same_address(a, b):
    trim = lambda u: u.rstrip("/")[:-4] if u.rstrip("/").endswith(".git") else u.rstrip("/")
    return bool(a) and trim(a) == trim(b)


def stale_origin(root, recorded):
    """Why a push stops when a project's lists come from a tracking ref that may not be its real remote's; else None.
    The remote is read at the address setup.sh recorded, never one the project's config names now."""
    if PROJECT_REV or project_rev(root) != "refs/remotes/origin/develop":
        return None
    if not recorded or not (recorded.startswith("https://") or os.path.isabs(recorded)):
        return f"{root}: no https origin address recorded for it; run setup.sh again"
    configured = project_git(root, "config", "--get", "remote.origin.url").decode().strip()
    if not same_address(configured, recorded):
        return f"{root}: its origin address is not the one setup.sh recorded"
    names = project_git(root, "config", "--local", "--name-only", "--list").decode().lower().split()
    if any(n.startswith("url.") for n in names):
        return f"{root}: its git config rewrites addresses (url.*)"
    if any(n.startswith(("http.", "https.")) for n in names):
        return f"{root}: its git config sets how git reaches remotes (http.*)"
    # the project's own credential helper (its repository may be private), no system config and never a prompt
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_CONFIG_NOSYSTEM": "1"})
    # and no proxy, header, cookie or TLS setting from anywhere else either
    protocols = ["-c", "protocol.allow=never", "-c", "protocol.https.allow=always", "-c", "http.proxy=", "-c", "http.sslVerify=true",
                 "-c", "http.extraHeader=", "-c", "http.cookieFile="]
    if os.path.isabs(recorded):
        protocols += ["-c", "protocol.file.allow=always"]
    r = subprocess.run(["git", "-C", root, *protocols, "ls-remote", "--heads", "--", recorded, "refs/heads/develop"],
                       capture_output=True, env=env, timeout=120)
    if r.returncode != 0:
        return f"{root}: could not read the remote develop"
    remote = r.stdout.decode().split("\t")[0].strip()
    local = project_git(root, "rev-parse", "refs/remotes/origin/develop").decode().strip()
    return None if remote == local else f"{root}: its tracking ref lags the remote develop; run git fetch there, then push"


def mode_staged(cwd):
    main_root = main_checkout(cwd)
    lists = hook_lists(main_root)
    with tempfile.TemporaryDirectory() as tmp:
        rels = materialise(cwd, staged_entries(cwd), tmp)
        return report(run_on_tree(tmp, rels, lists))


def pushed_commits(cwd, local_sha, remote_sha):
    """The commits a ref update sends: those not reachable from the remote's current value of that ref (as the hook's
    stdin reports it), or every commit reachable from local_sha when the ref is new there."""
    if remote_sha == ZERO:
        spec = [local_sha]
    else:
        has = subprocess.run(["git", "-C", cwd, "cat-file", "-e", f"{remote_sha}^{{commit}}"], capture_output=True)
        if has.returncode != 0:
            raise Refuse(f"the remote's {remote_sha[:12]} is not here: fetch first, then push")
        spec = [local_sha, f"^{remote_sha}"]
    return [c for c in git(cwd, "rev-list", *spec).decode().split() if c]


def mode_push(cwd, stdin_text):
    main_root = main_checkout(cwd)
    why = no_push_refusal(main_root, os.environ) or history_rewrite(cwd)
    if why:
        raise Refuse(why)
    origins = load_project_origins(main_root)
    for root in load_registry(main_root):
        why = stale_origin(root, origins.get(root))
        if why:
            raise Refuse(why)
    lists = hook_lists(main_root)
    hits, problems, commits_all, tips = [], [], [], []
    for ln in stdin_text.splitlines():
        parts = ln.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        hits += [(f"ref {i}", line, chk) for i, ref in enumerate({local_ref, remote_ref})
                 for _, line, chk in scan_text("ref", ref, lists, True)]
        if local_sha == ZERO:
            continue
        kind = git(cwd, "cat-file", "-t", local_sha).decode().strip()
        target = local_sha
        if kind == "tag":
            tag = git(cwd, "cat-file", "-p", local_sha).decode("utf-8", "replace")
            # the tagger header carries the checkout's own no-reply address, which is not a leak
            tag = re.sub(r"<[^<>\s]+" + re.escape(NOREPLY) + ">", "<noreply>", tag)
            hits += [(f"tag {local_sha[:12]}", line, chk) for _, line, chk in scan_text("tag", tag, lists, True)]
            target = git(cwd, "rev-parse", f"{local_sha}^{{commit}}").decode().strip()
        commits = pushed_commits(cwd, target, remote_sha if kind != "tag" else ZERO)
        commits_all += commits
        tips.append(target)
        for c in commits:
            msg = git(cwd, "log", "-1", "--format=%B", c).decode("utf-8", "replace")
            changed = git(cwd, "diff-tree", "--root", "-r", "-z", "-m", "--no-commit-id", "--name-only",
                          "--diff-filter=ACMRT", c).decode("utf-8", "replace")
            paths = sorted({p for p in changed.split("\0") if p})
            with tempfile.TemporaryDirectory() as tmp:
                rels = materialise(cwd, ls_tree(cwd, c, paths) if paths else [], tmp)
                hits += [(f"{c[:12]}:{lab}", line, chk) for lab, line, chk in
                         run_on_tree(tmp, rels, lists, [("commit message", msg)])]
        with tempfile.TemporaryDirectory() as tmp:
            rels = materialise(cwd, ls_tree(cwd, target), tmp)
            hits += [(f"tree:{lab}", line, chk) for lab, line, chk in run_on_tree(tmp, rels, lists)]
    problems += identity_problems(cwd, sorted(set(commits_all)))
    problems += guarded_drift(main_root, tips)
    return report(hits, problems)


def mode_tree(top, lists, media_list):
    rels = tree_files(top)
    hits = scan_files(top, rels, lists, True, media_list)
    with tempfile.TemporaryDirectory() as exact:
        copy_files(top, rels, exact)
        hits += gitleaks(exact, os.path.join(REPO, ".gitleaks.toml"))
    return report(hits)


def mode_message(path, lists):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    hits = scan_text(os.path.basename(path), text, lists, True)
    with tempfile.TemporaryDirectory() as mt:
        shutil.copy(path, os.path.join(mt, "message.txt"))
        hits += gitleaks(mt, os.path.join(REPO, ".gitleaks.toml"))
    return report(hits)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=["staged", "push", "tree", "message"])
    ap.add_argument("target", nargs="?")
    ap.add_argument("url", nargs="?")
    ap.add_argument("--generic", action="store_true")
    ap.add_argument("--project", action="append", default=[])
    ap.add_argument("--corpus", action="append", default=[])
    ap.add_argument("--literal", action="append", default=[])
    ap.add_argument("--allow-runs", default=None)
    ap.add_argument("--media-list", default=MEDIA_LIST)
    ap.add_argument("--project-rev", default=None)
    a = ap.parse_args(argv)
    global PROJECT_REV
    if a.project_rev is not None:
        if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_./^~-]*", a.project_rev):
            sys.stderr.write("scan: refused: --project-rev takes a revision name\n")
            return 2
        PROJECT_REV = a.project_rev
    try:
        if a.mode == "staged":
            return mode_staged(os.getcwd())
        if a.mode == "push":
            return mode_push(os.getcwd(), sys.stdin.read())
        if not a.target:
            raise Refuse(f"{a.mode} needs a target")
        if a.generic:
            if a.project or a.corpus or a.literal or a.allow_runs:
                raise Refuse("--generic takes no project, corpus, literal or allowed runs")
            lists = None
        elif a.project:
            lists = build_lists(a.project, a.corpus, a.literal, a.allow_runs)
        else:
            main_root = main_checkout(os.getcwd())
            lists = build_lists(load_registry(main_root), a.corpus, a.literal,
                                a.allow_runs or ALLOWED_RUNS)
        if a.mode == "tree":
            return mode_tree(os.path.abspath(a.target), lists, a.media_list)
        return mode_message(a.target, lists)
    except Refuse as e:
        sys.stderr.write(f"scan: refused: {e}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
