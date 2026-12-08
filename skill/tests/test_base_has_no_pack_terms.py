"""The base names no pack: no word that a pack lists under `terms` or `private_terms` (packs under packs/) appears in a skill file outside
packs/, beyond the counts its base-term-baseline.json allows. The two lists are treated alike. Standard library
only.

The baseline only shrinks, checked two ways: against the tree (a hit it does not list fails, and so does an entry
whose count no longer matches), and against the base branch (the merge base of HEAD and origin/develop, or PROMO_TERM_BASE):
a raised count, a new file entry, a new legacy entry, or a term dropped from pack.json while the base still names it
fails; the counts of a term the base's pack.json does not list yet are seeded, not raised. When the base cannot be read the second check fails under CI and is skipped with the reason elsewhere.

The files are the skill's tracked files (git ls-files), or every file when there is no git. A term matches
case-insensitively in a file's skill-relative path and in its text; a file that is not UTF-8 is read byte for byte, so
ASCII terms in its metadata count. Its words are the parts between its spaces, and in a term of one word the parts
between its `-` and `_` too (so "harbor-days" has the words harbor and days). The words match joined by whitespace,
`_`, `-`, `.`, `/` or nothing, so "Harbor Days" also matches harbor_days, harbor-days, harbor.days, harbor/days,
harbordays and harborDays. A match starts where no letter or digit comes before it, or where a lower-case letter meets
an upper-case one (fooHarborDays); when the term ends in a letter or digit it ends where no letter follows (a digit
may: harbordays2026), or where a lower-case letter or digit meets an upper-case one (harborDaysFoo), so "Harbor Days"
does not match harbordaysale. A term written in capitals also matches right after other capitals, when no letter
follows it (MYHARBORDAYS, XHARBOR_DAYS2026, but not UQRST for a term QRS); a ticket-id prefix and a term that does not
end in a letter or digit have no such form. A run-on form that goes on in lower-case letters (a domain, a plural) is
not caught: a pack lists each such form it needs as a term of its own.
A term that ends in `-` is a prefix (a ticket id): it also matches with `_` or nothing before a digit (xyz_12, xyz12).
Each baseline `legacy` entry is a name kept for good: its fixed text is removed before terms are counted, while
what a `*` stands for (a run of letters, digits and _) is still counted. A legacy entry that matches nothing is stale."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import packs  # noqa: E402
sys.path.insert(0, os.path.join(SKILL, "tests"))
from root_owned_skill import outside_dir  # noqa: E402

BASELINE = "base-term-baseline.json"
# temp folders outside every git checkout: a test run may keep TMPDIR inside the project it tests
OUTSIDE = outside_dir()
# the files whose CLIP_CODECS line lists ffmpeg's opus audio codec
CODEC_FILES = {os.path.join("scripts", "house_sounds.py"), os.path.join("scripts", "brief", "preview_media.py")}
DEFAULT_BASE = "origin/develop"
SKIP_DIRS = {"__pycache__", ".git"}
SKIP_FILES = {".DS_Store"}


def git(cwd, *args):
    """git's stdout, or None when git is missing or the command fails."""
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def file_list(skill):
    """Skill-relative paths outside packs/: the tracked ones, else every file on disk."""
    listed = git(skill, "ls-files", "-z", "--", ".")
    if listed is not None and git(skill, "rev-parse", "--show-toplevel") is not None:
        rels = [os.path.normpath(r) for r in listed.split("\0") if r]
    else:
        rels = []
        for d, dirs, files in os.walk(skill):
            rel_d = os.path.relpath(d, skill)
            dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS)
            rels += [os.path.normpath(os.path.join(rel_d, f)) for f in files]
    return sorted(r for r in rels if r.split(os.sep)[0] != "packs" and os.path.basename(r) not in SKIP_FILES
                  and not SKIP_DIRS & set(r.split(os.sep)) and os.path.isfile(os.path.join(skill, r)))


def base_files(skill):
    """{skill-relative path: its path and text} for every base file."""
    out = {}
    for rel in file_list(skill):
        with open(os.path.join(skill, rel), "rb") as fh:
            data = fh.read()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
        out[rel] = rel + "\n" + text
    return out


def legacy_pattern(match):
    parts = match.split("*")
    return re.compile("([A-Za-z0-9_]*)".join(re.escape(p) for p in parts))


# a term's words joined by whitespace, _, -, ., / or nothing; a match starts after no letter or digit, or at a
# camelCase join, and (for a term ending in a letter or digit) ends before no letter (a digit may follow), or at a
# camelCase join
WORD_JOIN = r"[\s_./-]*"
TERM_START = r"(?:(?<![A-Za-z0-9])|(?-i:(?<=[a-z])(?=[A-Z])))"
TERM_END = r"(?:(?![A-Za-z])|(?-i:(?<=[a-z0-9])(?=[A-Z])))"


def term_words(term):
    """A term's words: split at whitespace, and a one-word term also at - and _ (a slug or snake name)."""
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
            # the term in capitals right after other capitals (MYHARBORDAYS), ending where no letter follows
            caps = WORD_JOIN.join(re.escape(w.upper()) for w in term_words(term))
            return re.compile(f"(?:{TERM_START}{body}{TERM_END}|(?-i:(?<=[A-Z]){caps}(?![A-Za-z])))", re.I)
    return re.compile(TERM_START + body, re.I)


def scan(skill, terms, legacy):
    """({file: {term: count}}, {legacy match: total hits}) over the base files."""
    pats = {m: legacy_pattern(m) for m in legacy}
    tpats = {t: term_pattern(t) for t in terms}
    hits, legacy_hits = {}, {m: 0 for m in legacy}
    for rel, text in sorted(base_files(skill).items()):
        for m, p in pats.items():
            text, n = p.subn(lambda x: " " + " ".join(x.groups()) + " ", text)
            legacy_hits[m] += n
        counts = {t: len(p.findall(text)) for t, p in tpats.items()}
        counts = {t: n for t, n in counts.items() if n}
        if counts:
            hits[rel] = counts
    return hits, legacy_hits


def all_terms(pack):
    return list(pack.get("terms") or []) + list(pack.get("private_terms") or [])


def skill_root():
    """The base's own folder: the one holding the bundled packs/."""
    return os.path.dirname(packs.bundled_dir())


def read_baseline(brand):
    p = os.path.join(packs.brand_dir(brand), BASELINE)
    if not os.path.lexists(p):
        return {"legacy": [], "files": {}}
    with open(p, encoding="utf-8") as fh:
        return json.load(fh)


def problems(brand):
    """[problem] for one pack: hits its baseline does not list (added) and entries no longer found (stale)."""
    terms = all_terms(packs.load_brand({"pack": {"brand": brand}})["pack"])
    base = read_baseline(brand)
    legacy = [e["match"] for e in base.get("legacy", [])]
    hits, legacy_hits = scan(skill_root(), terms, legacy)
    listed = base.get("files", {})
    out = []
    for rel in sorted(set(hits) | set(listed)):
        got, want = hits.get(rel, {}), listed.get(rel, {})
        for t in sorted(set(got) | set(want)):
            g, w = got.get(t, 0), want.get(t, 0)
            if g > w:
                out.append(f"added: {rel} names {t!r} {g} times, the baseline allows {w}; move it into packs/{brand}/")
            elif g < w:
                out.append(f"stale: {rel} names {t!r} {g} times, the baseline lists {w}; lower the baseline entry to {g}")
    for t in sorted({t for counts in listed.values() for t in counts} - set(terms)):
        out.append(f"stale: the baseline counts {t!r}, which is not one of packs/{brand}/pack.json's terms or private_terms")
    out += [f"stale: the legacy entry {m!r} matches nothing; remove it" for m, n in legacy_hits.items() if n == 0]
    return out


def brands():
    """The packs of the run's project and the bundled ones."""
    return sorted({x for d in (packs.packs_dir(), packs.bundled_dir()) for x in os.listdir(d)
                   if os.path.isdir(os.path.join(d, x))})


# ---------------------------------------------------------------- one way, against the base branch

def resolve_base(skill, ref=None):
    """((merge-base commit, the skill's path in the repo), None), or (None, why it cannot be read)."""
    ref = ref or os.environ.get("PROMO_TERM_BASE") or DEFAULT_BASE
    if git(skill, "rev-parse", "--show-toplevel") is None:
        return None, f"{skill} is not in a git checkout, so the baseline cannot be compared with {ref}"
    mb = git(skill, "merge-base", "HEAD", ref)
    if not mb or not mb.strip():
        return None, f"no merge base of HEAD and {ref} (fetch it, e.g. git fetch origin develop, or set PROMO_TERM_BASE)"
    return (mb.strip(), (git(skill, "rev-parse", "--show-prefix") or "").strip()), None


def packs_prefixes():
    """The repo-relative folders holding the packs (the project's and the bundled one), as git names them."""
    return sorted({(git(d, "rev-parse", "--show-prefix") or "").strip() for d in (packs.packs_dir(), packs.bundled_dir())})


def at_base(skill, base, brand, name):
    """The parsed JSON file `name` of pack `brand` at the base commit, or None when it is not there."""
    for pre in packs_prefixes():
        text = git(skill, "show", f"{base[0]}:{pre}{brand}/{name}")
        if text is not None:
            return json.loads(text)
    return None


def base_brands(skill, base):
    listed = {b for pre in packs_prefixes()
              for b in (git(skill, "ls-tree", "--name-only", f"{base[0]}:{pre.rstrip('/')}") or "").split()}
    return sorted(b for b in listed if at_base(skill, base, b, "pack.json") is not None)


def one_way(brand, old_pack, old_base, new_pack, new_base, count_in_head, count_at_base=lambda rel, t: 0):
    """[problem] where the HEAD baseline or pack.json gives back ground the base had taken: a raised count, a new file
    entry, a new legacy entry, or a term dropped while count_in_head(term) still finds it. A term the base's pack.json
    did not list is being added, so its counts are seeded, each at most count_at_base(file, term), the hits the base
    commit already had: a hit of it written into a base file alongside fails like any other."""
    out = []
    of, nf = old_base.get("files", {}), new_base.get("files", {})
    added = {t.lower() for t in all_terms(new_pack or {})} - {t.lower() for t in all_terms(old_pack)}
    for rel in sorted(nf):
        if rel not in of and any(t.lower() not in added for t in nf[rel]):
            out.append(f"one-way: {rel} is a new baseline entry for packs/{brand}/; move its terms into the pack instead")
            continue
        for t, n in sorted(nf[rel].items()):
            if t.lower() in added:
                had = count_at_base(rel, t)
                if n > had:
                    out.append(f"one-way: {rel} {t!r} is seeded at {n} in packs/{brand}/{BASELINE}, but the base names it "
                               f"{had} times: a term new to the pack seeds only the hits the base already had")
            elif n > of.get(rel, {}).get(t, 0):
                out.append(f"one-way: {rel} {t!r} rose from {of[rel].get(t, 0)} to {n} in packs/{brand}/{BASELINE}")
    old_legacy = {e.get("match") for e in old_base.get("legacy", [])}
    out += [f"one-way: {e.get('match')!r} is a new legacy entry for packs/{brand}/" for e in new_base.get("legacy", [])
            if e.get("match") not in old_legacy]
    kept = {t.lower() for t in all_terms(new_pack or {})}
    for t in all_terms(old_pack):
        if t.lower() not in kept:
            n = count_in_head(t)
            if n:
                out.append(f"one-way: {t!r} was dropped from packs/{brand}/pack.json while the base still names it {n} times")
    return out


def base_problems(skill, base):
    out = []
    head = set(brands())
    for b in sorted(set(base_brands(skill, base)) | head):
        old_pack = at_base(skill, base, b, "pack.json")
        if old_pack is None:
            continue
        old_base = at_base(skill, base, b, BASELINE) or {"legacy": [], "files": {}}
        new_pack = packs.load_brand({"pack": {"brand": b}})["pack"] if b in head else {}
        new_base = read_baseline(b) if b in head else {"legacy": [], "files": {}}
        legacy = [e["match"] for e in new_base.get("legacy", [])]

        def count(t, legacy=legacy):
            return sum(n for counts in scan(skill, [t], legacy)[0].values() for n in counts.values())
        added = [t for t in all_terms(new_pack) if t.lower() not in {x.lower() for x in all_terms(old_pack)}]
        seeds = scan_at_base(skill, base, added, legacy) if added else {}
        out += one_way(b, old_pack, old_base, new_pack, new_base, count,
                       lambda rel, t, seeds=seeds: seeds.get(rel, {}).get(t, 0))
    return out


def scan_at_base(skill, base, terms, legacy):
    """scan() over the skill's files as the base commit has them (git archive into a temp folder)."""
    import tarfile
    tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-termbase-", dir=OUTSIDE))
    try:
        # from the repo's top: run in a subfolder, git archive keeps only that subfolder of the tree it is given
        top = (git(skill, "rev-parse", "--show-toplevel") or "").strip()
        r = subprocess.run(["git", "-C", top, "archive", "--format=tar", f"{base[0]}:{base[1].rstrip('/')}"],
                           capture_output=True, timeout=120)
        if r.returncode != 0:
            raise RuntimeError(f"git archive of the base failed: {r.stderr.decode('utf-8', 'replace')[-200:]}")
        tar_path = os.path.join(tmp, "base.tar")
        with open(tar_path, "wb") as fh:
            fh.write(r.stdout)
        tree = os.path.join(tmp, "tree")
        with tarfile.open(tar_path) as tf:
            tf.extractall(tree, filter="data")
        return scan(tree, terms, legacy)[0]
    finally:
        shutil.rmtree(tmp, True)


def missing_base(test, why):
    """No base to compare with: a failure under CI, a skip with the reason anywhere else."""
    if os.environ.get("CI"):
        test.fail(f"the term baseline must be compared with the base branch in CI: {why}")
    test.skipTest(f"SKIPPED: {why}")


class TestBaseHasNoPackTerms(unittest.TestCase):
    def test_every_pack_has_a_baseline_and_terms(self):
        self.assertTrue(brands())
        for b in brands():
            with self.subTest(brand=b):
                self.assertTrue(os.path.isfile(os.path.join(packs.brand_dir(b), BASELINE)), b)

    def test_no_pack_term_appears_outside_packs_beyond_its_baseline(self):
        for b in brands():
            with self.subTest(brand=b):
                self.assertEqual(problems(b), [])

    def test_the_baseline_lists_files_and_terms_in_order(self):
        for b in brands():
            with self.subTest(brand=b):
                files = read_baseline(b)["files"]
                self.assertEqual(list(files), sorted(files))
                for rel, counts in files.items():
                    self.assertEqual(list(counts), sorted(counts), rel)
                    self.assertTrue(all(isinstance(n, int) and n > 0 for n in counts.values()), rel)

    def test_the_baseline_only_shrinks_against_the_base_branch(self):
        skill = skill_root()
        base, why = resolve_base(skill)
        if why:
            missing_base(self, why)
        self.assertEqual(base_problems(skill, base), [])


class TestBaseNamesNoModel(unittest.TestCase):
    """No model is named in the base: outside packs/ no builder model family appears in a rule, a default, the code or a
    golden. The job's model_family gives the family (references/builder-models.md); a pack's record may name
    the models its films were made on."""
    MODEL = re.compile(r"claude-|fable|sonnet|haiku|(?<![A-Za-z0-9])opus(?![A-Za-z])", re.I)
    # the ffmpeg audio codec in a decoder list: not a model
    CODEC_LINE = re.compile(r"^CLIP_CODECS = ")

    def hits(self, skill):
        found = {}
        for rel in file_list(skill):
            if rel == os.path.join("tests", os.path.basename(__file__)):
                continue  # this file names the families it bans
            with open(os.path.join(skill, rel), "rb") as fh:
                text = fh.read().decode("utf-8", "replace")
            lines = [f"{n}: {line.strip()[:160]}" for n, line in enumerate(text.splitlines(), 1)
                     if self.MODEL.search(line) and not (self.CODEC_LINE.match(line.strip()) and rel in CODEC_FILES)]
            if lines:
                found[rel] = lines
        return found

    def test_no_model_name_appears_outside_packs(self):
        self.assertEqual(self.hits(SKILL), {}, "a model name outside packs/: the base names none. The one allowance is the "
                         "ffmpeg codec line (`CLIP_CODECS = ...`) of the files in CODEC_FILES, which a genuine ffmpeg codec "
                         "reference is added to deliberately; any other hit is a model name and belongs in the job's model_family")

    def test_the_codec_lines_are_the_only_opus_outside_packs(self):
        for rel in sorted(CODEC_FILES):
            with open(os.path.join(SKILL, rel), encoding="utf-8") as fh:
                lines = [line for line in fh.read().splitlines() if self.MODEL.search(line)]
            self.assertEqual([line for line in lines if not self.CODEC_LINE.match(line.strip())], [],
                             f"{rel}: a model name beside the codec line. CODEC_FILES allows exactly its `CLIP_CODECS = ...` "
                             "line, and a new ffmpeg codec reference is added to CODEC_FILES deliberately")

    def test_the_check_finds_a_model_name_and_spares_the_codec_line(self):
        with tempfile.TemporaryDirectory(dir=OUTSIDE) as d:
            with open(os.path.join(d, "rule.md"), "w", encoding="utf-8") as fh:
                fh.write("a new film is made on Fable\ntweaks run on claude-sonnet-5-5 and Opus\n")
            os.makedirs(os.path.join(d, "scripts", "brief"))
            for rel in sorted(CODEC_FILES):
                with open(os.path.join(d, rel), "w", encoding="utf-8") as fh:
                    fh.write('CLIP_CODECS = "aac,opus,pcm_s16le"\nx = "libopus"\n')
            self.assertEqual(self.hits(d), {"rule.md": ["1: a new film is made on Fable", "2: tweaks run on claude-sonnet-5-5 and Opus"]})


class TestTheRatchetCountsAndRefuses(unittest.TestCase):
    """The same check on a temp skill folder with one pack, so a change to the real tree cannot hide a broken check."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-ratchet-", dir=OUTSIDE))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.packs = os.path.join(self.tmp, "packs")
        self.pack = {"schema": 1, "brand": {"name": "example", "written": "ExampleCo", "spoken": "Example Co", "archive_prefix": "example"},
                     "item": {"default_noun": "card"}, "terms": ["ExampleCo", "pc"], "private_terms": ["Harborfest", "XYZ-"]}
        self.write("packs.json", {"default_brand": "example"})
        self.write("packs/example/pack.json", self.pack)
        self.write("packs/example/notes.md", "ExampleCo ExampleCo inside the pack is fine")
        self.write("scripts/a.py", "# ExampleCo and exampleco, pc-logo, epc, PC_LEGACY_X\n")
        self.write("tests/t.py", "# Harborfest, see XYZ-12\n")
        self.write("scripts/pc-art.bin", b"\xff\xfe")
        self.baseline = {"legacy": [{"match": "PC_LEGACY_*", "why": "kept"}],
                         "files": {"scripts/a.py": {"ExampleCo": 2, "pc": 1}, "scripts/pc-art.bin": {"pc": 1},
                                   "tests/t.py": {"Harborfest": 1, "XYZ-": 1}}}
        self.write("packs/example/" + BASELINE, self.baseline)
        for p in (mock.patch.object(packs, "packs_dir", lambda: self.packs), mock.patch.object(packs, "bundled_dir", lambda: self.packs)):
            p.start()
            self.addCleanup(p.stop)

    def write(self, rel, data):
        p = os.path.join(self.tmp, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if isinstance(data, (dict, list)):
            data = json.dumps(data)
        with open(p, "wb" if isinstance(data, bytes) else "w") as fh:
            fh.write(data)

    def test_a_matching_baseline_passes(self):
        self.assertEqual(problems("example"), [])

    def test_an_added_hit_fails(self):
        self.write("scripts/b.py", "x = 'ExampleCo'\n")
        self.write("scripts/a.py", "# ExampleCo and exampleco, pc-logo, epc, PC_LEGACY_X, PC\n")
        got = problems("example")
        self.assertEqual(len(got), 2, got)
        self.assertTrue(all(g.startswith("added: ") for g in got), got)

    def test_a_stale_entry_fails(self):
        self.write("scripts/a.py", "# ExampleCo, PC_LEGACY_X\n")
        got = problems("example")
        self.assertEqual(got, ["stale: scripts/a.py names 'ExampleCo' 1 times, the baseline lists 2; lower the baseline entry to 1",
                               "stale: scripts/a.py names 'pc' 0 times, the baseline lists 1; lower the baseline entry to 0"])

    def test_a_private_term_counts_like_a_term(self):
        self.write("tests/t.py", "# Harborfest, see XYZ-12 and xyz-13\n")
        self.assertEqual(problems("example"), ["added: tests/t.py names 'XYZ-' 2 times, the baseline allows 1; move it into packs/example/"])
        self.write("tests/t.py", "# see XYZ-12\n")
        self.assertEqual(problems("example"), ["stale: tests/t.py names 'Harborfest' 0 times, the baseline lists 1; lower the baseline entry to 0"])

    def test_a_stale_legacy_entry_or_term_fails(self):
        self.write("scripts/a.py", "# ExampleCo and exampleco, pc-logo, epc\n")
        self.assertEqual(problems("example"), ["stale: the legacy entry 'PC_LEGACY_*' matches nothing; remove it"])
        self.baseline["files"]["scripts/a.py"]["Gone"] = 1
        self.write("packs/example/" + BASELINE, self.baseline)
        self.assertIn("stale: the baseline counts 'Gone', which is not one of packs/example/pack.json's terms or private_terms", problems("example"))

    def test_a_legacy_name_does_not_hide_a_term_inside_it(self):
        self.write("scripts/a.py", "# ExampleCo and exampleco, pc-logo, epc, PC_LEGACY_Harborfest\n")
        self.assertIn("added: scripts/a.py names 'Harborfest' 1 times, the baseline allows 0; move it into packs/example/",
                      problems("example"))

    def test_a_term_of_two_words_matches_across_a_line_break(self):
        self.pack["private_terms"].append("Harbor Days")
        self.write("packs/example/pack.json", self.pack)
        self.write("tests/u.py", "# Harbor\n#Days is not one, but Harbor\n   days is\n")
        self.assertEqual(scan(self.tmp, ["Harbor Days"], [])[0], {"tests/u.py": {"Harbor Days": 1}})

    def test_a_term_matches_every_spelling_of_its_words(self):
        self.write("tests/v.py", "Harbor Days, harbor_days, harbor-days, harbordays, harborDays, fooHarborDays, xharbordays\n")
        self.assertEqual(scan(self.tmp, ["Harbor Days"], [])[0]["tests/v.py"], {"Harbor Days": 6})
        self.write("tests/v.py", "harbor.days, harbor/days, harborDaysFoo, HARBOR DAYS\n")
        self.assertEqual(scan(self.tmp, ["Harbor Days"], [])[0]["tests/v.py"], {"Harbor Days": 4})

    def test_a_one_word_term_with_a_hyphen_or_underscore_matches_its_other_spellings(self):
        self.write("tests/v.py", "harbor-fest, harbor_fest, harborFest, harborfest, harbor.fest, harbor/fest, harbor fest\n")
        self.assertEqual(scan(self.tmp, ["harbor-fest"], [])[0]["tests/v.py"], {"harbor-fest": 7})
        self.assertEqual(scan(self.tmp, ["harbor_fest"], [])[0]["tests/v.py"], {"harbor_fest": 7})

    def test_a_term_ends_at_a_word_boundary(self):
        self.write("tests/v.py", "harbordaysale, harbor days2, harbor-days-x, harbordays.\n")
        self.assertEqual(scan(self.tmp, ["Harbor Days"], [])[0]["tests/v.py"], {"Harbor Days": 3})

    def test_a_term_in_capitals_after_other_capitals_matches(self):
        self.write("tests/v.py", "MYHARBORDAYS, XHARBOR_DAYS2026, ABCHARBOR-DAYS.\n")
        self.assertEqual(scan(self.tmp, ["Harbor Days"], [])[0]["tests/v.py"], {"Harbor Days": 3})
        self.write("tests/v.py", "UQRST, XHARBORDAYSALE, XYZ-12 in AXYZ-12\n")
        got = scan(self.tmp, ["QRS", "Harbor Days"], [])[0]
        self.assertNotIn("tests/v.py", got)
        self.assertEqual(scan(self.tmp, ["XYZ-"], [])[0]["tests/v.py"], {"XYZ-": 1}, "a prefix term has no capitals form")

    def test_a_digit_may_follow_a_term_and_a_lower_case_letter_may_not(self):
        self.write("tests/v.py", "harbordays2026, HarborDays2026, harbor_days_26, acme2, bayfest26\n")
        got = scan(self.tmp, ["Harbor Days", "Acme", "Bay Fest"], [])[0]["tests/v.py"]
        self.assertEqual(got, {"Harbor Days": 3, "Acme": 1, "Bay Fest": 1})
        self.write("tests/v.py", "bayfestival, acmes, harbordaysale, acmecorp\n")
        self.assertNotIn("tests/v.py", scan(self.tmp, ["Harbor Days", "Acme", "Bay Fest"], [])[0])
        self.write("tests/w.py", "/opt/xyz/bin and /opt/xyzz\n")
        self.assertEqual(scan(self.tmp, ["/opt/"], [])[0]["tests/w.py"], {"/opt/": 2}, "a term ending in / has no end check")

    def test_a_prefix_term_matches_its_ticket_ids_in_every_spelling(self):
        self.write("tests/w.py", "XYZ-12, xyz_13, xyz14, the xyzzy word, xyz_ and xyz-\n")
        self.assertEqual(scan(self.tmp, ["XYZ-"], [])[0]["tests/w.py"], {"XYZ-": 4})

    def test_a_binary_files_ascii_metadata_counts(self):
        self.write("scripts/art.bin", b"\x89PNG\xff\x00tEXtAuthor\x00ExampleCo\xfe")
        self.assertEqual(scan(self.tmp, ["ExampleCo"], [])[0]["scripts/art.bin"], {"ExampleCo": 1})

    def test_only_tracked_files_are_scanned_in_a_checkout(self):
        if git(self.tmp, "--version") is None:
            self.skipTest("SKIPPED: no git")
        subprocess.run(["git", "init", "-q", self.tmp], check=True)
        subprocess.run(["git", "-C", self.tmp, "add", "--", "scripts/a.py", "tests/t.py"], check=True)
        self.write("scripts/untracked.py", "ExampleCo\n")
        self.assertEqual(sorted(scan(self.tmp, ["ExampleCo", "Harborfest"], [])[0]), ["scripts/a.py", "tests/t.py"])


class TestTheBaselineOnlyShrinksAgainstTheBase(unittest.TestCase):
    PACK = {"terms": ["ExampleCo"], "private_terms": ["Harborfest"]}
    BASE = {"legacy": [{"match": "PC_*"}], "files": {"a.py": {"ExampleCo": 2}, "b.md": {"Harborfest": 1}}}

    def check(self, new_pack=None, new_base=None, head_counts=None, base_hits=None):
        return one_way("example", self.PACK, self.BASE, self.PACK if new_pack is None else new_pack,
                       self.BASE if new_base is None else new_base, lambda t: (head_counts or {}).get(t, 0),
                       lambda rel, t: (base_hits or {}).get(rel, {}).get(t, 0))

    def test_the_same_or_a_smaller_baseline_passes(self):
        self.assertEqual(self.check(), [])
        self.assertEqual(self.check(new_base={"legacy": [], "files": {"a.py": {"ExampleCo": 1}}}), [])

    def test_a_raised_count_fails(self):
        got = self.check(new_base={**self.BASE, "files": {"a.py": {"ExampleCo": 3}, "b.md": {"Harborfest": 1}}})
        self.assertEqual(got, ["one-way: a.py 'ExampleCo' rose from 2 to 3 in packs/example/base-term-baseline.json"])
        got = self.check(new_base={**self.BASE, "files": {"a.py": {"ExampleCo": 2, "Harborfest": 1}, "b.md": {"Harborfest": 1}}})
        self.assertEqual(got, ["one-way: a.py 'Harborfest' rose from 0 to 1 in packs/example/base-term-baseline.json"])

    def test_a_new_file_entry_fails(self):
        got = self.check(new_base={**self.BASE, "files": {**self.BASE["files"], "c.py": {"ExampleCo": 1}}})
        self.assertEqual(got, ["one-way: c.py is a new baseline entry for packs/example/; move its terms into the pack instead"])

    def test_a_term_new_to_the_pack_seeds_its_counts_and_an_old_one_still_may_not_rise(self):
        grown = {"terms": ["ExampleCo"], "private_terms": ["Harborfest", "Quayside"]}
        seeded = {"legacy": self.BASE["legacy"], "files": {"a.py": {"ExampleCo": 2, "Quayside": 4}, "b.md": {"Harborfest": 1},
                                                           "c.py": {"quayside": 1}}}
        had = {"a.py": {"Quayside": 4}, "b.md": {"Harborfest": 1}, "c.py": {"quayside": 1}}
        self.assertEqual(self.check(new_pack=grown, new_base=seeded, base_hits=had), [])
        seeded["files"]["c.py"]["ExampleCo"] = 1
        seeded["files"]["a.py"]["ExampleCo"] = 3
        self.assertEqual(self.check(new_pack=grown, new_base=seeded, base_hits=had),
                         ["one-way: a.py 'ExampleCo' rose from 2 to 3 in packs/example/base-term-baseline.json",
                          "one-way: c.py is a new baseline entry for packs/example/; move its terms into the pack instead"])

    def test_a_new_term_seeds_only_the_hits_the_base_already_had(self):
        grown = {"terms": ["ExampleCo"], "private_terms": ["Harborfest", "Quayside"]}
        seeded = {"legacy": self.BASE["legacy"], "files": {"a.py": {"ExampleCo": 2, "Quayside": 5}, "d.md": {"Quayside": 1}}}
        self.assertEqual(self.check(new_pack=grown, new_base=seeded, base_hits={"a.py": {"Quayside": 4}}),
                         ["one-way: a.py 'Quayside' is seeded at 5 in packs/example/base-term-baseline.json, but the base names "
                          "it 4 times: a term new to the pack seeds only the hits the base already had",
                          "one-way: d.md 'Quayside' is seeded at 1 in packs/example/base-term-baseline.json, but the base names "
                          "it 0 times: a term new to the pack seeds only the hits the base already had"])

    def test_a_new_legacy_entry_fails(self):
        got = self.check(new_base={**self.BASE, "legacy": [{"match": "PC_*"}, {"match": "Example*"}]})
        self.assertEqual(got, ["one-way: 'Example*' is a new legacy entry for packs/example/"])

    def test_a_term_dropped_while_still_named_fails_and_a_spent_one_passes(self):
        dropped = {"terms": ["ExampleCo"], "private_terms": []}
        self.assertEqual(self.check(new_pack=dropped, head_counts={"Harborfest": 1}),
                         ["one-way: 'Harborfest' was dropped from packs/example/pack.json while the base still names it 1 times"])
        self.assertEqual(self.check(new_pack=dropped, head_counts={}), [])
        self.assertEqual(self.check(new_pack={}, head_counts={"ExampleCo": 2}),
                         ["one-way: 'ExampleCo' was dropped from packs/example/pack.json while the base still names it 2 times"])

    def test_a_missing_base_fails_in_ci_and_is_skipped_elsewhere(self):
        for env, exc in (({"CI": "true"}, AssertionError), ({"CI": ""}, unittest.SkipTest)):
            with self.subTest(env=env), mock.patch.dict(os.environ, env), self.assertRaises(exc):
                missing_base(self, "no merge base")

    def test_an_unreadable_base_is_reported(self):
        tmp = os.path.realpath(tempfile.mkdtemp(prefix="promo-nogit-", dir=OUTSIDE))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNotNone(resolve_base(tmp)[1])
        self.assertIsNotNone(resolve_base(SKILL, "refs/heads/no-such-base-branch-for-this-test")[1])

    def test_the_comparison_reads_the_base_commit(self):
        if git(SKILL, "--version") is None:
            self.skipTest("SKIPPED: no git")
        repo = os.path.realpath(tempfile.mkdtemp(prefix="promo-oneway-", dir=OUTSIDE))
        self.addCleanup(shutil.rmtree, repo, True)
        skill = os.path.join(repo, "skill")
        pack = {"schema": 1, "brand": {"name": "example", "written": "ExampleCo", "spoken": "Example Co", "archive_prefix": "example"},
                "item": {"default_noun": "card"}, "terms": ["ExampleCo"]}

        def put(rel, data):
            os.makedirs(os.path.dirname(os.path.join(skill, rel)), exist_ok=True)
            with open(os.path.join(skill, rel), "w", encoding="utf-8") as fh:
                fh.write(data if isinstance(data, str) else json.dumps(data))

        def commit(msg):
            ident = ["-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]
            subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
            subprocess.run(["git", *ident, "-C", repo, "commit", "-q", "--no-verify", "-m", msg], check=True)
        subprocess.run(["git", "init", "-q", repo], check=True)
        put("packs/example/pack.json", pack)
        put("packs/example/" + BASELINE, {"legacy": [], "files": {"a.py": {"ExampleCo": 1}}})
        put("a.py", "ExampleCo\n")
        commit("base")
        subprocess.run(["git", "-C", repo, "branch", "-q", "the-base"], check=True)
        put("a.py", "ExampleCo ExampleCo\n")
        put("packs/example/" + BASELINE, {"legacy": [], "files": {"a.py": {"ExampleCo": 2}}})
        commit("head")
        with mock.patch.object(packs, "packs_dir", lambda: os.path.join(skill, "packs")), \
                mock.patch.object(packs, "bundled_dir", lambda: os.path.join(skill, "packs")):
            base, why = resolve_base(skill, "the-base")
            self.assertIsNone(why)
            self.assertEqual(problems("example"), [])
            self.assertEqual(base_problems(skill, base),
                             ["one-way: a.py 'ExampleCo' rose from 1 to 2 in packs/example/base-term-baseline.json"])
        # a term new to the pack: the hits the base commit had are seeded, one this change writes is not
        put("a.py", "ExampleCo\n")
        put("b.md", "Harborfest stays\n")
        commit("a base file names a term the pack does not list yet")
        subprocess.run(["git", "-C", repo, "branch", "-q", "-f", "the-base"], check=True)
        put("packs/example/pack.json", dict(pack, private_terms=["Harborfest"]))
        put("packs/example/" + BASELINE, {"legacy": [], "files": {"a.py": {"ExampleCo": 1}, "b.md": {"Harborfest": 1}}})
        commit("the pack lists it")
        with mock.patch.object(packs, "packs_dir", lambda: os.path.join(skill, "packs")), \
                mock.patch.object(packs, "bundled_dir", lambda: os.path.join(skill, "packs")):
            base, _ = resolve_base(skill, "the-base")
            self.assertEqual(problems("example"), [])
            self.assertEqual(base_problems(skill, base), [])
            put("b.md", "Harborfest stays, Harborfest again\n")
            put("c.md", "Harborfest\n")
            put("packs/example/" + BASELINE, {"legacy": [], "files": {"a.py": {"ExampleCo": 1}, "b.md": {"Harborfest": 2},
                                                                    "c.md": {"Harborfest": 1}}})
            commit("and writes it into the base")
            self.assertEqual(problems("example"), [])
            self.assertEqual(base_problems(skill, base),
                             ["one-way: b.md 'Harborfest' is seeded at 2 in packs/example/base-term-baseline.json, but the base "
                              "names it 1 times: a term new to the pack seeds only the hits the base already had",
                              "one-way: c.md 'Harborfest' is seeded at 1 in packs/example/base-term-baseline.json, but the base "
                              "names it 0 times: a term new to the pack seeds only the hits the base already had"])


if __name__ == "__main__":
    unittest.main()
