#!/usr/bin/env python3
"""Brand packs: the skill's base reads everything brand- or feature-specific from packs/<brand>/. Standard library
only.

Each project keeps its packs in a .promo-video/ folder of its own. The project is located by climbing upward, starting at
the job's project_root (or a step script's --project), until a folder contains .promo-video/ or .git; the climb stops short of
the home folder and at any filesystem boundary. With no job and no --project the project is the one the skill folder sits in. A root in no
project (or a relative or empty one) gives no project. The base bundles only the example pack packs/plain/, which an
interactive run uses when the project has no pack of that name. Headless mode runs only the project the skill sits in,
takes a brand from that project's .promo-video/packs/ alone, and only the one pack.brand names. An interactive run refuses
a project pack folder owned by anyone but the running user or root, or reached through a folder others can write.

  .promo-video/packs.json               {"default_brand": "<brand>", "base"?: "<the base's folder in the project>",
                                        "private_corpus"?: ["<folder>", ...]}: the pack an interactive job without
                                        pack.brand uses ("plain" when the project has none); private_corpus names the
                                        project's folders of private text the base repository's checks compare against
  packs/<brand>/pack.json               the brand's manifest (name, written and spoken forms, item noun, look,
                                        end card, sounds, motion sounds, written joins, caption display forms,
                                        rules, terms, private_terms, compat)
  packs/<brand>/assets/<file>           the files pack.json names (the end-card logo and sound, the tap sounds),
                                        each reached only through pack_file()
  packs/<brand>/features/<id>/ holds feature.json
                                        a feature module, switched on by the demo's data (active()): its rules,
                                        script-template beats and tap sounds apply to a film just while it is on
  packs/<brand>/adapters/<name>.py      pack code named by an entry of pack.json's adapters, which only the runner
                                        (run_adapter.py) starts, each in a process of its own; an entry's job_keys are the job
                                        keys it claims (unclaimed_keys refuses a key neither it nor the base claims)
  packs/<brand>/defaults.json           the pack's overlay on references/defaults.json (load_defaults); a job's
                                        defaults are laid base, pack, story, job
  packs/<brand>/stories/<id>/ holds story.json
                                        a story template: the full script of one kind of product, plus the feature
                                        modules it gives a beat to. Each film has a single active story (story()):
                                        the job's story key, failing that the only story the feature data switches
                                        on, failing that default_story. Packs without stories use the base block

A beat line of pack.json or a feature module names the film's item (item()) as {item.noun} and {item.name}, never a
fixed noun. {item.name|<slot>} is the slot while the name is unknown and the noun is the pack's default noun; with any
other noun an unknown name is "<the <noun>'s name>".

The pack tree is the project's or the skill's (root-owned in a headless host's image), never under output_dir. Every
component from the folder holding packs/ down to a file read here must be a real folder or regular file (no symlink),
owned by that folder's owner and not group- or other-writable, so a step agent can neither plant nor rewrite a pack.
"""
import json
import math
import os
import re
import stat
import sys

sys.dont_write_bytecode = True
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SKILL, "scripts"))
import safe_io  # noqa: E402
import skill_env  # noqa: E402
skill_env.check(os.path.basename(sys.argv[0] or "") or "packs.py")

KEBAB = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*\Z")
# a feature id as features.json gives it: the registry's generic id; a retired dotted id is never named by a pack
FEATURE_ID = re.compile(r"^[a-z][a-z0-9_]*\Z")
NOUN = re.compile(r"^[a-z]+([ -][a-z]+)*\Z")
NOUN_MAX = 40
ITEM_NAME_MAX, ITEM_NAME_WORDS = 120, 8
# a name, never a sentence: words of letters, digits and ' & ( ) + -, or an abbreviation, one space between them. A full
# stop may end only single letters in a row (U.S.) or a word from this list, so "Card." and "Do. Not. Buy. It." are refused
ABBREVIATIONS = ("Co.", "Ltd.", "Inc.", "Mt.", "St.", "Dr.", "Sr.", "Jr.")
ABBREVIATION = r"(?:[A-Za-z]\.){2,}|%s" % "|".join(re.escape(a) for a in ABBREVIATIONS)
ITEM_NAME = re.compile(r"^(?:%s|[0-9A-Za-z][0-9A-Za-z'&()+-]*)(?: (?:%s|[0-9A-Za-z'&()+-]+)){0,%d}\Z"
                       % (ABBREVIATION, ABBREVIATION, ITEM_NAME_WORDS - 1))
ITEM_FIELD = re.compile(r"\{item\.(?:noun|name(?:\|(<[^<>{}]+>(?: [A-Za-z0-9]+){0,4}))?)\}")
# the data keys no feature's or story's `when` may test; a pack adds its own source's keys (pack.json label_keys)
LABEL_KEYS = ("slug", "label", "template")
LABEL_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}\Z")
# state.json keys a pack's compat.state_keys may give an earlier name for (read once, then saved under the new name)
COMPAT_STATE_KEYS = ("required_tap_opt_out",)
PACK_KEYS = {"schema", "brand", "item", "look", "end_card", "motion_sounds", "beats", "sounds", "reference_films",
             "rules", "written_joins", "voice_reference", "terms", "adapters",
             "private_terms", "page", "default_story", "display", "compat", "label_keys"}
STORY_KEYS = {"id", "status", "when", "item", "beats", "rules", "modules", "closing", "outline", "defaults",
              "voice_reference", "reference_films"}
SLOT_KEYS = {"id", "status", "when", "item", "outline"}
STORY_BEAT_KEYS = {"id", "line", "after", "free"}
STAGINGS = ("item-and-screen", "item-alone")
# each film fills a free beat from its own data: one <slot>, so no fixed word of it is ever checked
FREE_LINE = re.compile(r"^<[^<>{}]+>\Z")
STORY_DOCS = ("rules.md", "taste.md")
STORY_STAGE = "stage.js"  # starter stage of a story, which new_film.py puts in each film (src/story-stage.js)
OUTLINE_MAX = 20
BRAND_KEYS = {"archive_prefix", "name", "spoken", "written"}
# a file pack.json names: one name directly in the pack's assets/ folder, written relative to the pack
ASSET = re.compile(r"^assets/[a-z0-9][a-z0-9._-]{0,99}\Z")
FILE_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}\Z")
DOC = re.compile(r"^[a-z0-9][a-z0-9-]{0,60}\.md\Z")
SHA256 = re.compile(r"^[0-9a-f]{64}\Z")
HEX = re.compile(r"^#[0-9a-f]{6}\Z")
SOUND_KIND = re.compile(r"^[a-z][a-z0-9_-]{0,39}\Z")
END_CARD_KEYS = {"kit", "line", "logo", "logo_name", "sound"}
SOUND_KEYS = {"hold_s", "lead_s", "file", "sha256"}
KIT_KEYS = {"rays", "glow", "ring", "size", "logoY"}
FEATURE_KEYS = {"id", "when", "default", "requires", "rules", "beats", "qa_rows", "motion_events", "sounds"}
BEAT_KEYS = {"id", "line", "after"}
BEAT_LINE_MAX = 200
# lines of the base template that are the event's own words (script-template reference), never checked word for word
EVENT_BEAT = re.compile(r"^event(-[a-z0-9]+)*\Z")
TEMPLATE_BLOCK = re.compile(r"^## Template\s*$.*?^```[a-z]*\s*$(.*?)^```", re.M | re.S)
TEMPLATE_LINE = re.compile(r"^([a-z][0-9a-z-]*): (.+)$")
BEAT_ID = re.compile(r"^[a-z][a-z0-9]*(-[a-z0-9]+)*\Z")  # an id TEMPLATE_LINE reads back
NOT_A_REASON = {"none", "na", "tbd", "todo", "nil", "null", "nothing", "xx", "xxx"}
TOGGLE_MAX = 20
ADAPTER_KEYS = {"id", "kind", "script", "credentialed", "env", "hosts", "job_keys", "reads", "writes"}
ADAPTER_KINDS = ("source", "publisher", "voice", "music")
ADAPTER_SCRIPT = re.compile(r"^adapters/[a-z0-9][a-z0-9_]{0,60}\.py\Z")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,63}\Z")
JOB_KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*\Z")
# a file an adapter reads from --in or writes into --out, or (ending in /) a folder in --out it writes into
STAGED_NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{0,99}/?\Z")
HOST = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(/[A-Za-z0-9._~-]+)*/?\Z")
# the variables every adapter process gets besides the ones its entry declares
ADAPTER_BASE_ENV = ("PATH", "HOME", "LANG", "TMPDIR")
# the base's own variables: a pack may declare none, and the base refuses one it does not know
RESERVED_PREFIX = skill_env.PREFIX
KNOWN_RESERVED = skill_env.KNOWN
FEATURES_FILE = "features.json"
LOOK_FILE = "look.json"
ASSETS_FILE = "assets.json"
DEFAULTS_FILE = "defaults.json"
# the job keys the base owns: each top-level key here whole, and of a key it shares with adapters the sub-keys listed in
# BASE_SUB_KEYS. A key neither the base nor an adapter of the job's brand claims is refused (unclaimed_keys).
BASE_JOB_KEYS = frozenset({"schema", "pack", "job_id", "project_root", "output_dir", "title", "film_name", "mode", "item",
                           "features", "story", "sound", "answers", "length_s", "voice", "music", "cuts", "review",
                           "builder_model", "model_family", "revision", "audio", "look", "older_film"})
BASE_SUB_KEYS = {"sources": frozenset({"folders", "supplemental_manifest", "website", "export_dir", "prior_promo"}),
                 "credentials": frozenset({"gemini_env", "google_application_credentials"}),
                 "publish": frozenset({"enabled", "encode_root"})}
RULES_DOC = "rules.md"
PROJECT_DIR = ".promo-video"
PROJECT_CONFIG = "packs.json"
BUNDLED_BRAND = "plain"
FEATURE_RULES_LATER = "feature module rules: named once the fetch part finishes"
TEMPLATE = os.path.join(SKILL, "references", "script-template.md")


class PackError(ValueError):
    """An unusable pack: the message says which file and why."""


def bundled_dir():
    """The skill's own packs/, which holds only the example pack."""
    return os.path.join(os.path.realpath(SKILL), "packs")


def _home():
    """The running user's home folder (real path): HOME, else the password database's entry for the running user;
    None when neither names an absolute folder."""
    h = os.environ.get("HOME")
    if not (h and os.path.isabs(h)):
        try:
            import pwd
            h = pwd.getpwuid(os.getuid()).pw_dir
        except (ImportError, KeyError):
            h = None
    return os.path.realpath(h) if h and os.path.isabs(h) else None


def find_project(start):
    """The nearest folder, `start` or above, containing .promo-video/ or .git, or None. The walk never reaches the home
    folder (a .promo-video/ or .git there is no project) and stops at a filesystem boundary (a mount point is the last
    folder it looks at)."""
    d = os.path.realpath(start)
    home = _home()
    while True:
        if d == home:
            return None
        if os.path.lexists(os.path.join(d, PROJECT_DIR)) or os.path.lexists(os.path.join(d, ".git")):
            return d
        if os.path.ismount(d) or os.path.dirname(d) == d:
            return None
        d = os.path.dirname(d)


def skill_project():
    """The project the skill folder sits in (find_project from it), or None."""
    return find_project(SKILL)


def set_project(root):
    """Make the project found from `root` (a job's project_root, or a step script's --project) this run's project.
    A root that is not an absolute path, or is in no project, gives the run no project: its packs are the bundled ones
    (interactive runs only). Headless mode runs only the project the skill sits in: PackError for any other."""
    raw = os.path.expanduser(root) if isinstance(root, str) else ""
    found = find_project(raw) if raw and os.path.isabs(raw) else None
    if headless():
        mine = skill_project()
        if mine is None or found != mine:
            raise PackError(f"headless mode runs only the project the skill sits in ({mine or 'none'}): project_root "
                            f"{root!r} is in {found or 'no project'}")
    _RUN["project"], _RUN["project_from"] = found or "", raw


def use_project(job):
    """set_project() for the job's project_root, when the job names that key (a relative, empty or missing-folder
    value gives no project). A dict without the key (a brand named on its own) leaves the run's project as it is."""
    if isinstance(job, dict) and "project_root" in job:
        set_project(job["project_root"])


def project_root():
    """This run's project folder (set_project), else the one the skill folder sits in; None when there is none."""
    if _RUN.get("project") is None:
        _RUN["project"] = skill_project() or ""
    return _RUN["project"] or None


def _top_problem(top):
    """Why the folder holding a packs/ folder cannot be trusted as a pack source, or None: its owner must be root or
    the user running it, and no folder above it may be group- or other-writable unless it is sticky (as /tmp is), so
    no one else can swap it."""
    st = os.lstat(top)
    if st.st_uid not in (os.getuid(), 0):
        return f"{top} is owned by uid {st.st_uid}, neither the running user nor root"
    a = os.path.dirname(top)
    while True:
        st = os.lstat(a)
        if st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
            return f"{a}, a folder above {top}, is writable by group or others"
        if os.path.dirname(a) == a:
            return None
        a = os.path.dirname(a)


def packs_dir():
    """Where this run's packs are: under the project's .promo-video/ if it has a packs/ folder there, otherwise the bundled packs/."""
    proj = project_root()
    d = os.path.join(proj, PROJECT_DIR, "packs") if proj else None
    return d if d and os.path.lexists(d) else bundled_dir()


def _brand_root(name):
    """The packs folder that holds brand `name`: packs_dir(), else (interactive runs only) the bundled one. Headless
    mode never reads the bundled folder. PackError when neither holds it."""
    root = packs_dir()
    bundled = bundled_dir()
    if os.path.lexists(os.path.join(root, name)):
        if headless() and root == bundled:
            raise PackError(f"headless mode reads a brand only from the project's {PROJECT_DIR}/packs/, and the project "
                            f"has none: the bundled {name!r} pack is never used there")
        why = _top_problem(os.path.dirname(root))
        if why:
            raise PackError(f"refusing the packs in {os.path.dirname(root)}: {why}")
        return root
    if root != bundled and not headless() and os.path.lexists(os.path.join(bundled, name)):
        return bundled
    where = f"{PROJECT_DIR}/packs/" if headless() else f"{PROJECT_DIR}/packs/ or the bundled packs/"
    raise PackError(f"unknown brand {name!r}: there is no {name}/ in the project's {where}")


def brand_dir(name):
    """The folder of brand `name` (_brand_root), not yet checked by the trust test."""
    return os.path.join(_brand_root(name), name)


def skill_owner():
    """The uid that owns the folder holding this run's packs/ (root in a headless host's image)."""
    return os.lstat(os.path.dirname(packs_dir())).st_uid


def _untrusted(st, want_dir, owner):
    """Why a component fails the trust test, or None."""
    if stat.S_ISLNK(st.st_mode):
        return "is a symlink"
    if not (stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)):
        return "is not a folder" if want_dir else "is not a regular file"
    if st.st_uid != owner:
        return "has an owner other than the skill folder's"
    if st.st_mode & 0o022:
        return "is writable by group or others"
    return None


def _pack_path(*parts, want_dir=False):
    """<the brand's packs folder>/<parts> (parts[0] is the brand), after every component from the folder holding that
    packs/ down passes the trust test and its realpath is under that packs/. PackError when a component is missing or
    untrusted."""
    root = _brand_root(parts[0])
    top = os.path.dirname(root)
    owner = skill_owner()
    if headless() and owner != 0:
        raise PackError("the packs folder is not owned by root: headless mode loads packs only from root-owned folders")
    chain = [(top, True), (root, True)]
    cur = root
    for i, name in enumerate(parts):
        cur = os.path.join(cur, name)
        chain.append((cur, want_dir or i < len(parts) - 1))
    for p, is_dir in chain:
        try:
            st = os.lstat(p)
        except FileNotFoundError:
            raise PackError(f"{_rel(p)} does not exist") from None
        except OSError as e:
            raise PackError(f"{_rel(p)} cannot be read: {e.strerror}") from None
        why = _untrusted(st, is_dir, owner)
        if why:
            raise PackError(f"{_rel(p)} {why}")
    if os.path.commonpath([os.path.realpath(cur), root]) != root:
        raise PackError(f"{_rel(cur)} resolves outside packs/")
    return cur


def _rel(p):
    """p as a message or a step names it: relative to the folder holding its packs/ (the project's .promo-video/ or
    the skill folder)."""
    for top in (os.path.dirname(packs_dir()), os.path.realpath(SKILL)):
        r = os.path.relpath(p, top)
        if not r.startswith(".."):
            return r
    return p


def _read_json(*parts):
    return _read_json_at(_pack_path(*parts))


def _read_json_at(p):
    try:
        return json.loads(safe_io.read_nofollow(p).decode("utf-8"))
    except (OSError, ValueError) as e:
        raise PackError(f"{_rel(p)} cannot be read as JSON: {e}") from None


def project_config():
    """The project's pack settings, .promo-video/packs.json ({default_brand, base?}), or None when the run's packs are the bundled
    ones or the project has no such file. The file and its folder pass the trust test."""
    root = packs_dir()
    top = os.path.dirname(root)
    p = os.path.join(top, PROJECT_CONFIG)
    if root == bundled_dir() or not os.path.lexists(p):
        return None
    owner = skill_owner()
    if headless() and owner != 0:
        raise PackError(f"{PROJECT_DIR}/ is not owned by root: headless mode loads packs only from root-owned folders")
    why = _top_problem(top)
    if why:
        raise PackError(f"refusing the packs in {top}: {why}")
    for q, is_dir in ((top, True), (p, False)):
        why = _untrusted(os.lstat(q), is_dir, owner)
        if why:
            raise PackError(f"{_rel(q)} {why}")
    cfg = _read_json_at(p)
    base = cfg.get("base") if isinstance(cfg, dict) else None
    corpus = cfg.get("private_corpus") if isinstance(cfg, dict) else None
    if not (isinstance(cfg, dict) and "default_brand" in cfg and set(cfg) <= {"default_brand", "base", "private_corpus"}
            and isinstance(cfg["default_brand"], str) and KEBAB.match(cfg["default_brand"])
            and (base is None or _project_relative(base))
            and (corpus is None or (isinstance(corpus, list) and all(_project_relative(c) for c in corpus)))):
        raise PackError(f"{PROJECT_DIR}/{PROJECT_CONFIG} must be {{\"default_brand\": \"<kebab-case pack name>\"}}, "
                        "with an optional \"base\" (the base's folder, relative to the project) and an optional "
                        "\"private_corpus\" (a list of the project's own folders of private text, relative to it)")
    return cfg


def _project_relative(value):
    """A non-empty path relative to the project that stays inside it."""
    return isinstance(value, str) and bool(value) and not os.path.isabs(value) and ".." not in value.split("/")


def default_brand():
    """The brand an interactive job without pack.brand uses: default_brand from the project's pack settings (.promo-video/packs.json), else
    the bundled example. In headless mode there is no fallback at all: PackError."""
    if headless():
        raise PackError("headless mode never picks a brand for the job: the job must name its pack.brand")
    cfg = project_config()
    return cfg["default_brand"] if cfg else BUNDLED_BRAND


def _brand_name(job):
    name = (job.get("pack") or {}).get("brand") if isinstance(job.get("pack"), dict) else None
    if name is None:
        name = default_brand()
    if not (isinstance(name, str) and KEBAB.match(name)):
        raise PackError("pack.brand must be a pack name under packs/: kebab-case (lowercase letters and digits, single hyphens between)")
    return name


def load_brand(job):
    """{name, dir, pack, features} for the job's pack.brand, else its project's default_brand(), read from the job's
    project (use_project). PackError for a name not
    in kebab-case, a brand with no pack, an untrusted path, a manifest that does not fit, or a feature module that
    names a dotted feature id or a label predicate."""
    use_project(job)
    name = _brand_name(job)
    d = _pack_path(name, want_dir=True)
    pack = _read_json(name, "pack.json")
    errs = manifest_errors(pack, name)
    if errs:
        raise PackError(f"packs/{name}/pack.json: " + "; ".join(errs))
    extra = pack.get("label_keys") or {}
    b = {"name": name, "dir": d, "pack": pack, "features": load_features(name, tuple(extra.get("features", ()))),
         "stories": load_stories(name, tuple(extra.get("stories", ()))),
         "defaults": load_defaults(name, pack)}
    errs = _with_features_errors(b)
    if errs:
        raise PackError(f"packs/{name}/pack.json with its feature modules: " + "; ".join(errs))
    return b


def manifest_errors(pack, name):
    if not isinstance(pack, dict):
        return ["has to be a JSON object"]
    errs = [f"unknown key {k!r}" for k in sorted(set(pack) - PACK_KEYS)]
    if pack.get("schema") != 1:
        errs.append("schema must be 1")
    b = pack.get("brand")
    if not (isinstance(b, dict) and set(b) == BRAND_KEYS and all(isinstance(b[k], str) and b[k] for k in BRAND_KEYS)):
        errs.append(f"brand must be {{{', '.join(sorted(BRAND_KEYS))}}}, each a non-empty string")
    else:
        if b["name"] != name:
            errs.append(f"brand.name must be the folder name {name!r}")
        if not KEBAB.match(b["archive_prefix"]):
            errs.append("brand.archive_prefix must be kebab-case")
    it = pack.get("item")
    if not (isinstance(it, dict) and set(it) == {"default_noun"} and isinstance(it["default_noun"], str)
            and NOUN.match(it["default_noun"])):
        errs.append("item must be {default_noun}: lowercase words, e.g. 'lamp'")
    if "default_story" in pack and not (isinstance(pack["default_story"], str) and KEBAB.match(pack["default_story"])):
        errs.append("default_story must name a story folder under stories/ (kebab-case)")
    terms, private = pack.get("terms"), pack.get("private_terms", [])
    for key, v in (("terms", terms), ("private_terms", private)):
        if not (isinstance(v, list) and (v or key == "private_terms") and all(isinstance(t, str) and t.strip() == t and t for t in v)):
            errs.append(f"{key} has to be a list of non-empty strings")
    if isinstance(terms, list) and isinstance(private, list) and len({str(t).lower() for t in terms + private}) != len(terms + private):
        errs.append("terms and private_terms must be distinct (case-insensitively)")
    for key, check in (("look", _look_errors), ("end_card", _end_card_errors), ("sounds", _sounds_errors),
                       ("motion_sounds", _motion_sounds_errors), ("written_joins", _joins_errors), ("beats", _beats_errors),
                       ("page", _page_errors), ("display", _display_errors), ("compat", _compat_errors), ("voice_reference", _voice_reference_errors),
                       ("label_keys", _label_keys_errors),
                       ("reference_films", _reference_films_errors)):
        if key in pack:
            errs += [f"{key}: {e}" for e in check(pack[key])]
    if "rules" in pack and not errs:
        errs += [f"rules: {e}" for e in _rules_errors(pack["rules"], pack)]
    if "adapters" in pack:
        errs += [f"adapters: {e}" for e in _adapters_errors(pack["adapters"])]
    return errs


def _names(v, rx, cap=20):
    return (isinstance(v, list) and len(v) <= cap and len(set(map(str, v))) == len(v)
            and all(isinstance(x, str) and rx.match(x) for x in v))


def _adapters_errors(v):
    if not (isinstance(v, list) and len(v) <= 20 and all(isinstance(a, dict) for a in v)):
        return ["has to be a list of at most 20 adapter entries"]
    errs, ids = [], set()
    for i, a in enumerate(v):
        at = f"adapter {i + 1}"
        if set(a) != ADAPTER_KEYS:
            errs.append(f"{at}: must be {{{', '.join(sorted(ADAPTER_KEYS))}}}")
            continue
        if not (isinstance(a["id"], str) and KEBAB.match(a["id"])):
            errs.append(f"{at}: id must be kebab-case")
        elif a["id"] in ids:
            errs.append(f"{at}: id {a['id']!r} is named twice")
        else:
            ids.add(a["id"])
        if a["kind"] not in ADAPTER_KINDS:
            errs.append(f"{at}: kind must be one of {', '.join(ADAPTER_KINDS)}")
        if not (isinstance(a["script"], str) and ADAPTER_SCRIPT.match(a["script"])):
            errs.append(f"{at}: script must be adapters/<name>.py")
        if not _names(a["job_keys"], JOB_KEY, 40):
            errs.append(f"{at}: job_keys must list job keys, e.g. demo.slug")
        if not _names(a["env"], ENV_NAME):
            errs.append(f"{at}: env must list variable names (capitals, digits and _)")
        else:
            reserved = [n for n in a["env"] if n.startswith(RESERVED_PREFIX)]
            if reserved:
                errs.append(f"{at}: env names {', '.join(reserved)}: {RESERVED_PREFIX}* is the base's own")
            fixed = [n for n in a["env"] if n in ADAPTER_BASE_ENV]
            if fixed:
                errs.append(f"{at}: env names {', '.join(fixed)}, which every adapter gets")
        for key in ("reads", "writes"):
            if not _names(a[key], STAGED_NAME):
                errs.append(f"{at}: {key} must list file names (lowercase letters, digits, '.', '_' and '-'; a folder "
                            "ends in /)")
        if a["kind"] != "publisher" and isinstance(a["reads"], list) and any(isinstance(x, str) and x.endswith("/")
                                                                             for x in a["reads"]):
            errs.append(f"{at}: reads names files, not folders (only a publisher reads a folder: the approved encodes)")
        if not _names(a["hosts"], HOST):
            errs.append(f"{at}: hosts must list host names, each with an optional path prefix (host/prefix)")
        if not isinstance(a["credentialed"], bool):
            errs.append(f"{at}: credentialed has to be true or false")
    return errs


def _beats_errors(v, story=False):
    """Why a list of beats does not fit, or []. A story's beats may be free ({free: true}: one <slot> written for the
    film, never checked; an id starting with 'event' is free), and each follows the beat listed before it (null for
    the first): they are the story's own line, which the pack's and its modules' beats are placed into."""
    if not (isinstance(v, list) and len(v) <= 20 and all(isinstance(x, dict) for x in v)):
        return ["has to be a list of at most 20 {id, line, after}"]
    errs = []
    for i, x in enumerate(v):
        at = f"beat {i + 1}"
        if not (set(x) == BEAT_KEYS or (story and BEAT_KEYS < set(x) <= STORY_BEAT_KEYS)):
            errs.append(f"{at}: must be {{{', '.join(sorted(STORY_BEAT_KEYS if story else BEAT_KEYS))}}}"
                        + (", free optional" if story else ""))
            continue
        free = x.get("free", False)
        if not isinstance(free, bool):
            errs.append(f"{at}: free has to be true or false")
            continue
        if not (isinstance(x["id"], str) and BEAT_ID.match(x["id"]) and (free or not EVENT_BEAT.match(x["id"]))):
            errs.append(f"{at}: id must be kebab-case starting with a letter and not start with 'event' (the event's own "
                        "lines" + (", which a story marks free)" if story else ", which only a story's free beats are)"))
        if story:
            want = v[i - 1].get("id") if i else None
            if x["after"] != want:
                errs.append(f"{at}: after must be {want!r}, the story beat listed before it (null for the first): a "
                            "story's beats are its films' own line, in film order")
            if free and not (isinstance(x["line"], str) and FREE_LINE.match(x["line"]) and len(x["line"]) <= BEAT_LINE_MAX):
                errs.append(f"{at}: a free beat's line is one <slot> of at most {BEAT_LINE_MAX} characters, written for "
                            "the film")
                continue
        if not _text(x["line"], BEAT_LINE_MAX):
            errs.append(f"{at}: line must be one line of 1 to {BEAT_LINE_MAX} characters, no control character")
        elif re.search(r"[{}]", ITEM_FIELD.sub("", x["line"])):
            errs.append(f"{at}: line may hold braces only as {{item.noun}}, {{item.name}} or {{item.name|<slot>}}")
        if not (x["after"] is None or (isinstance(x["after"], str) and BEAT_ID.match(x["after"]))):
            errs.append(f"{at}: after must be the id of the beat it follows, or null for the first beat")
    return errs


def _num(v, lo, hi):
    try:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi
    except OverflowError:
        raise PackError("pack.json holds a number too large to read") from None


def _asset(v):
    return isinstance(v, str) and ASSET.match(v) is not None


def _sha(v):
    return isinstance(v, str) and SHA256.match(v) is not None


# a line of text pack.json gives (the close line, a palette role, a written join): one line, no control character
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
TEXT_MAX = 80


def _text(v, cap=TEXT_MAX):
    return isinstance(v, str) and v.strip() == v and 0 < len(v) <= cap and not CONTROL.search(v)


def _rgb(v):
    return isinstance(v, list) and len(v) == 3 and all(_num(c, 0, 1) for c in v)


def _look_errors(v):
    if not (isinstance(v, dict) and set(v) <= {"spec", "palette", "fallback", "face_stacks"}):
        return ["must be {spec, palette, fallback, face_stacks}"]
    errs = []
    if "spec" in v and not (isinstance(v["spec"], str) and DOC.match(v["spec"])):
        errs.append("spec must name a .md file at the pack's top, e.g. look.md")
    pal = v.get("palette", [])
    if not (isinstance(pal, list) and all(isinstance(c, dict) and set(c) == {"hex", "role"} and isinstance(c["hex"], str)
                                          and HEX.match(c["hex"]) and _text(c["role"]) for c in pal)):
        errs.append(f'palette has to be a list of {{"hex": "#rrggbb" (lowercase), "role"}}, each role one line of at most '
                    f'{TEXT_MAX} characters with no control character')
    fb = v.get("fallback", {})
    if not (isinstance(fb, dict) and set(fb) <= {"ground", "accent", "ink"}
            and all(isinstance(x, str) and HEX.match(x) for x in fb.values())):
        errs.append('fallback has to be {ground, accent, ink}, each optional and "#rrggbb" (lowercase): the stage colours '
                    'a film uses where the client theme gives none')
    st = v.get("face_stacks", {})
    if not (isinstance(st, dict) and len(st) <= 16 and all(_text(k, 40) and _text(x) for k, x in st.items())):
        errs.append("face_stacks has to map up to 16 font family names to a CSS font-family list (one line each)")
    return errs


def _end_card_errors(v):
    if not (isinstance(v, dict) and {"line", "logo", "sound", "logo_name"} <= set(v) <= END_CARD_KEYS):
        return [f"must be {{{', '.join(sorted(END_CARD_KEYS))}}}, kit optional"]
    errs = []
    if not _asset(v["logo"]):
        errs.append("logo must be assets/<file>")
    if not (isinstance(v["logo_name"], str) and FILE_NAME.match(v["logo_name"])):
        errs.append("logo_name must be a file name (lowercase letters, digits, '.', '_' and '-')")
    if not _text(v["line"]):
        errs.append(f"line must be one line of 1 to {TEXT_MAX} characters, no control character")
    s = v["sound"]
    if not (isinstance(s, dict) and set(s) == SOUND_KEYS and _asset(s["file"]) and _sha(s["sha256"])
            and _num(s["lead_s"], 0, 5) and _num(s["hold_s"], 0.1, 30)):
        errs.append("sound must be {file: assets/<file>, sha256, lead_s (0 to 5), hold_s (0.1 to 30)}")
    kit = v.get("kit", {})
    fits = {"logoY": lambda x: _num(x, -10, 10), "size": lambda x: _num(x, 0.01, 100), "ring": lambda x: isinstance(x, bool),
            "glow": _rgb, "rays": lambda x: isinstance(x, list) and len(x) == 2 and all(_rgb(c) for c in x)}
    if not (isinstance(kit, dict) and set(kit) <= KIT_KEYS and all(fits[k](x) for k, x in kit.items())):
        errs.append(f"kit must be {{{', '.join(sorted(KIT_KEYS))}}}, each optional: logoY and size numbers, ring true or "
                    "false, glow an [r, g, b] of 0 to 1, rays two of them")
    return errs


def _sounds_errors(v):
    if not (isinstance(v, dict) and set(v) <= {"taps", "bed_dips_under", "not_first_taps"} and isinstance(v.get("taps", {}), dict)):
        return ["must be {taps: {<kind>: {file, sha256, hit_s}}, bed_dips_under, not_first_taps}"]
    taps = v.get("taps", {})
    errs = [f"taps.{k}: must be {{file: assets/<file>, sha256, hit_s (0 to 10)}}" for k, t in taps.items()
            if not (isinstance(k, str) and SOUND_KIND.match(k) and isinstance(t, dict) and set(t) == {"file", "sha256", "hit_s"}
                    and _asset(t["file"]) and _sha(t["sha256"]) and _num(t["hit_s"], 0, 10))]
    dips = v.get("bed_dips_under", [])
    if not (isinstance(dips, list) and all(isinstance(d, str) and d in taps for d in dips)):
        errs.append("bed_dips_under must list tap kinds the pack declares")
    nf = v.get("not_first_taps", [])
    if not (isinstance(nf, list) and len(nf) <= 8 and all(isinstance(k, str) and SOUND_KIND.match(k) for k in nf)):
        errs.append("not_first_taps must list at most 8 tap kinds (the taps that never open the app on the phone)")
    return errs


def _motion_sounds_errors(v):
    fam = v.get("families") if isinstance(v, dict) else None
    if not (isinstance(v, dict) and set(v) <= {"families", "planned"} and isinstance(fam, dict) and fam):
        return ["must be {families: {<kind>: {hit_s, under_voice_db}}, planned}"]
    errs = [f"families.{k}: must be {{hit_s (0 to 5, or null for a sound's own arrival tick), under_voice_db (-60 to 0)}}"
            for k, f in fam.items()
            if not (isinstance(k, str) and SOUND_KIND.match(k) and isinstance(f, dict) and set(f) == {"hit_s", "under_voice_db"}
                    and (f["hit_s"] is None or _num(f["hit_s"], 0, 5)) and _num(f["under_voice_db"], -60, 0))]
    planned = v.get("planned", [])
    if not (isinstance(planned, list) and all(isinstance(k, str) and k in fam for k in planned)):
        errs.append("planned must list families the pack declares")
    return errs


def _joins_errors(v):
    if not (isinstance(v, list) and all(isinstance(j, dict) and set(j) == {"spoken", "written"} for j in v)):
        return ["has to be a list of {spoken, written}"]
    if len(v) > 20:
        return ["must list at most 20 joins"]
    return [f"{str(j['spoken'])[:TEXT_MAX]!r}: spoken must be two words, the first starting with a letter or digit, and "
            f"written the same two words with no space between, at most {TEXT_MAX} characters with no control character"
            for j in v if not (_text(j["spoken"]) and _text(j["written"])
                               and re.fullmatch(r"\w\S* \S+", j["spoken"]) and j["written"] == j["spoken"].replace(" ", ""))]


DISPLAY = re.compile(r"^[a-z][a-z0-9]{0,30}=[A-Za-z0-9]{1,31}\Z")


def _display_errors(v):
    """display: ["<word>=<Form>"]: a caption shows each whole word, in any case, in its form (narration.py --display)."""
    if not (isinstance(v, list) and len(v) <= 20 and all(isinstance(d, str) and DISPLAY.match(d) for d in v)):
        return ["has to be a list of at most 20 \"<word>=<Form>\" strings: a lowercase word, then its display form"]
    if any(d.split("=")[0] != d.split("=")[1].lower() for d in v):
        return ["each form must be its word in other letter case"]
    return []


TEMP_PREFIX = re.compile(r"^\.[a-z0-9]{1,16}-\Z")


# the page globals and stage kit marks the motion trace reads (scripts/qa/trace.mjs): a pack's compat.names may give
# each the name an earlier kit used
COMPAT_NAMES = ("__pvScene", "__pvCamera", "__pvKit", "pv", "pvTouch", "pvFrame", "pvFace", "pvBackdrop")
COMPAT_NAME = re.compile(r"^[A-Za-z_$][A-Za-z0-9_$]{0,39}\Z")
# the names every JavaScript object already carries (Object.prototype's own): never an earlier name
OBJECT_NAMES = frozenset({"constructor", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
                          "__lookupSetter__", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toString",
                          "toLocaleString", "valueOf"})


def _compat_errors(v):
    """compat: {temp_prefixes: [".<name>-"], names: {current name: earlier name}}: the temp-file prefixes the brand's
    earlier skill versions wrote, swept as the base's own .pv- files are, and the earlier names of the page globals and
    stage kit marks (COMPAT_NAMES) its earlier films use."""
    if not (isinstance(v, dict) and set(v) <= {"temp_prefixes", "names", "state_keys"}):
        return ["must be {temp_prefixes, names, state_keys}"]
    errs = []
    tp = v.get("temp_prefixes", [])
    if not (isinstance(tp, list) and len(tp) <= 4 and all(isinstance(x, str) and TEMP_PREFIX.match(x) for x in tp)):
        errs.append("temp_prefixes must be at most 4 strings like \".name-\": a dot, 1 to 16 lowercase letters or digits, a hyphen")
    names = v.get("names", {})
    if not (isinstance(names, dict) and all(k in COMPAT_NAMES and isinstance(x, str) and COMPAT_NAME.match(x)
                                            and x not in COMPAT_NAMES and x not in OBJECT_NAMES for k, x in names.items())):
        errs.append(f"names must map some of {', '.join(COMPAT_NAMES)} each to an earlier name (letters, digits, _ or $, "
                    "at most 40, not itself one of them nor a name every JavaScript object carries)")
    sk = v.get("state_keys", {})
    if not (isinstance(sk, dict) and all(k in COMPAT_STATE_KEYS and isinstance(x, str) and FEATURE_ID.match(x)
                                         and x not in COMPAT_STATE_KEYS for k, x in sk.items())):
        errs.append(f"state_keys must map some of {', '.join(COMPAT_STATE_KEYS)} each to an earlier state.json key "
                    "(lowercase letters, digits and _)")
    return errs


def _label_keys_errors(v):
    """label_keys: {features: [key], stories: [key]}, the keys of the pack's own source data that, like LABEL_KEYS,
    no feature module's or story's `when` may test."""
    if not (isinstance(v, dict) and set(v) <= {"features", "stories"}
            and all(isinstance(x, list) and len(x) <= 16 and all(isinstance(k, str) and LABEL_KEY.match(k) for k in x)
                    for x in v.values())):
        return ["must be {features, stories}, each a list of at most 16 data key names"]
    return []


def compat_state_keys(b):
    """{current state.json key: its earlier name} from the pack's compat.state_keys."""
    return dict((b["pack"].get("compat") or {}).get("state_keys") or {})


def compat_temp_prefixes(job=None):
    """The temp-file prefixes the job's brand pack's earlier skill versions wrote (pack.json compat): [] when none."""
    b = run_brand() if job is None else brand_pack(job)
    return list((b["pack"].get("compat") or {}).get("temp_prefixes") or [])


def compat_names(job=None):
    """{current name: earlier name} for the page globals and stage kit marks the job's brand pack's earlier films use
    (pack.json compat.names): {} when none."""
    b = run_brand() if job is None else brand_pack(job)
    return dict((b["pack"].get("compat") or {}).get("names") or {})


PASSWORD_MIN = 6  # the site's own minimum for a chosen page password
PASSWORD_MAX = 64


def _page_errors(v):
    if not (isinstance(v, dict) and v and set(v) <= {"default_password", "product", "title_where"}):
        return ["must be {default_password, product, title_where}, each optional"]
    pw = v.get("default_password", "x" * PASSWORD_MIN)
    if not (_text(pw, PASSWORD_MAX) and len(pw) >= PASSWORD_MIN and pw.isascii() and " " not in pw):
        return [f"default_password must be one word of {PASSWORD_MIN} to {PASSWORD_MAX} printable ASCII characters"]
    if "product" in v and not _text(v["product"], 60):
        return ["product must be one line of at most 60 characters: the product a default page title names"]
    if "title_where" in v and not _text(v["title_where"], 60):
        return ["title_where must be one line of at most 60 characters: where an operator gives a film its title"]
    return []


VOICE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,39}\Z")
VOICE_REFERENCE_KEYS = ("film", "voice", "words_per_s", "pitch_hz", "max_words_per_s", "audience")
REFERENCE_FILM_KEYS = {"name", "story", "modules", "note"}
REFERENCE_FILMS_MAX = 20


def _voice_reference_errors(v):
    """Why a voice_reference (pack.json's or a story's) does not fit, or []: null, or an object of film (the approved
    film whose take is the reference), voice (its voice name), words_per_s and pitch_hz (that take's measures, VO-8;
    null until measured), max_words_per_s (the SW-12 budget: script words per spoken second) and audience (who the
    voice speaks to, VO-8), each optional. A story's value of a key is used before the pack's (voice_reference())."""
    if v is None:
        return []
    if not (isinstance(v, dict) and set(v) <= set(VOICE_REFERENCE_KEYS)):
        return [f"must be null or an object of {', '.join(VOICE_REFERENCE_KEYS)}"]
    errs = []
    if v.get("film") is not None and not _text(v["film"]):
        errs.append("film is the approved film whose take is the reference, one line")
    if v.get("voice") is not None and not (isinstance(v["voice"], str) and VOICE_NAME.match(v["voice"])):
        errs.append("voice is a voice name")
    if v.get("words_per_s") is not None and not _num(v["words_per_s"], 0.5, 6):
        errs.append("words_per_s is the reference take's words per spoken second, 0.5 to 6, or null until measured")
    if v.get("pitch_hz") is not None and not _num(v["pitch_hz"], 40, 400):
        errs.append("pitch_hz is the reference take's median pitch, 40 to 400 Hz, or null until measured")
    if v.get("max_words_per_s") is not None and not _num(v["max_words_per_s"], 0.5, 6):
        errs.append("max_words_per_s is the SW-12 budget, script words per spoken second, 0.5 to 6")
    if v.get("audience") is not None and not _text(v["audience"], BEAT_LINE_MAX):
        errs.append(f"audience is who the voice speaks to, one line of at most {BEAT_LINE_MAX} characters")
    return errs


def _reference_films_errors(v):
    """Why a reference_films list (pack.json's or a story's) does not fit, or []: the approved films a new film is set
    beside (CL-3, CL-4), each {name, story (optional: the story it was made on), modules (optional: the feature modules
    it shows), note (optional)}."""
    if not (isinstance(v, list) and len(v) <= REFERENCE_FILMS_MAX):
        return [f"has to be a list of at most {REFERENCE_FILMS_MAX} films"]
    errs = []
    for i, f in enumerate(v):
        ok = (isinstance(f, dict) and {"name"} <= set(f) <= REFERENCE_FILM_KEYS and _text(f["name"])
              and (f.get("story") is None or (isinstance(f["story"], str) and KEBAB.match(f["story"])))
              and _names(f.get("modules", []), KEBAB) and (f.get("note") is None or _text(f["note"], BEAT_LINE_MAX)))
        if not ok:
            errs.append(f"film {i + 1} must be {{name, story (a story id), modules (feature module ids), note}}, name "
                        "required")
    names = [f["name"] for f in v if isinstance(f, dict) and isinstance(f.get("name"), str)]
    if len(set(names)) != len(names):
        errs.append("each film is listed once: two films have the same name")
    return errs


RULE_ID = re.compile(r"^[A-Z]{2}-\d{1,3}\Z")
WORDS = re.compile(r"^[a-z0-9']+( [a-z0-9']+)*\Z")
LEAD = re.compile(r"^[A-Za-z]{0,20}\Z")  # empty: the name line is the item's name alone
# a word or phrase an avoided-words rule refuses: letters, digits, ' and -, single spaces between words
AVOIDED = re.compile(r"^[a-z0-9'-]+( [a-z0-9'-]+)*\Z")
EVENT_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}\Z")
RULE_KEYS = {"rule", "check", "type", "kept_exempt", "params"}
ORDER_WORD = re.compile(r"^[a-z]{2,30}\Z")
OPT_OUT_MIN = 8
# the check types a pack rule can use. These make rows the base names itself, so their rules carry no "check"; every
# other type makes one row, whose id the rule's "check" gives
OWN_ROWS = ("celebration", "end-sound", "fixed-sound")
RULE_TYPES = ("closing-sequence", "required-line", "written-form", "required-onscreen-text", "required-tap", "inner-fill",
              "avoided-words", "closing-staging", "section-gap", "word-order") + OWN_ROWS
# a brand has at most one rule of these (closing-sequence: one per part)
ONE_PER_BRAND = ("written-form", "required-tap", "inner-fill", "closing-staging", "section-gap") + OWN_ROWS
# the keys of qa-plan.json the base reads (references/qa.md), which an inner-fill rule's plan_key may not take
QA_PLAN_KEYS = frozenset({"contact_times", "cuts", "taps", "end_card", "reference", "subjects", "holds", "layout_times",
                          "key_moments", "required_assets", "removed_assets", "impacts", "motion_events", "still_windows",
                          "overshoot_moments", "reveals", "cause_effect", "opener", "motion_exceptions"})
# the types a rule may mark kept_exempt (closing-sequence: its name part only): script lines that stay as approved when a
# film is older or its approved audio is reused
KEPT_EXEMPT_TYPES = ("avoided-words", "closing-sequence", "required-line", "written-form", "required-onscreen-text")
# keys of the house-sounds report and events file a celebration's reveals list may not take
REPORT_KEYS = frozenset({"master", "master_sha256", "out", "out_sha256", "events_sha256", "key", "bed", "gains",
                         "voice_peak_dbfs", "true_peak_dbtp", "extra_gain_db", "sounds", "events", "silent_on_word"})
BASE_SCRIPTS = ("qa", "audio", "film")
QUOTED_KEBAB = re.compile(r"""["']([0-9a-z]+(?:-[0-9a-z]+)*)["']""")
_BASE_IDS = {}


def base_row_ids():
    """Every kebab-case string the base check scripts quote (scripts/qa, scripts/audio, scripts/film and the top of
    scripts/, packs.py aside): a superset of the row ids the base writes, which no pack rule's check may take."""
    if "ids" not in _BASE_IDS:
        here = os.path.join(SKILL, "scripts")
        files = [os.path.join(here, f) for f in os.listdir(here) if f.endswith(".py") and f != "packs.py"]
        files += [os.path.join(here, d, f) for d in BASE_SCRIPTS for f in os.listdir(os.path.join(here, d)) if f.endswith(".py")]
        _BASE_IDS["ids"] = frozenset(i for f in sorted(files)
                                     for i in QUOTED_KEBAB.findall(safe_io.read_nofollow(f).decode("utf-8")))
    return _BASE_IDS["ids"]


def _phrases(v, cap):
    return isinstance(v, list) and 1 <= len(v) <= cap and all(isinstance(x, str) and len(x) <= TEXT_MAX and WORDS.match(x) for x in v)


def _params_errors(kind, p, pack, staging=None):
    """Why a rule of type `kind` cannot use params `p` in `pack` (within a story staged `staging` at its close), or
    []."""
    if kind == "section-gap":
        ok = (set(p) == {"max_s", "min_s"} and _num(p["max_s"], 0.5, 5) and _num(p["min_s"], 0, 5)
              and p["min_s"] <= p["max_s"])
        return [] if ok else ["params must be {max_s: 0.5 to 5, the longest gap in seconds between one spoken "
                              "line ending and the next one starting; min_s: 0 to max_s, under which a gap is a warning}"]
    if kind == "avoided-words":
        w = p.get("words")
        ok = (set(p) == {"words"} and isinstance(w, list) and 1 <= len(w) <= 20 and len(set(map(str, w))) == len(w)
              and all(isinstance(x, str) and len(x) <= TEXT_MAX and AVOIDED.match(x) for x in w))
        return [] if ok else ["params must be {words: 1 to 20 lowercase words or phrases (letters, digits, ' and -, "
                              "single spaces), none of which a script, a brief's shot line, the on-screen text or the "
                              "captions may say}"]
    if kind == "closing-staging":
        if staging != "item-and-screen":
            return ["a closing-staging rule is only for stories staged item-and-screen at their close"]
        ok = ({"min_width"} <= set(p) <= {"min_width", "min_height"} and _num(p["min_width"], 0.05, 0.5)
              and ("min_height" not in p or _num(p["min_height"], 0.2, 0.95)))
        return [] if ok else ["params must be {min_width: 0.05 to 0.5, the least share of the frame's width the item's "
                              "face and the open phone screen each take halfway through the name line; min_height (optional): "
                              "0.2 to 0.95, the share of the frame's height that counts instead for one too tall to be that "
                              "wide, an upright phone on a wide frame}"]
    if kind == "word-order":
        ok = set(p) == {"first", "then"} and all(isinstance(p[k], str) and ORDER_WORD.match(p[k]) for k in p) and p["first"] != p["then"]
        return [] if ok else ["params must be {first, then}: two different lowercase words (2 to 30 letters), the one an "
                              "opening line that names both says first, and the other"]
    if kind == "required-line":
        ok = set(p) == {"phrases", "line"} and _phrases(p["phrases"], 8) and _text(p["line"])
        return [] if ok else ["params must be {phrases: 1 to 8 lowercase phrases (letters, digits, ' and single spaces), "
                              "said in that order in one line; line: the line as a script says it}"]
    if kind == "required-onscreen-text":
        f = p.get("forms")
        ok = set(p) == {"forms"} and isinstance(f, list) and 1 <= len(f) <= 8 and all(_text(x) for x in f)
        return [] if ok else ["params must be {forms: 1 to 8 lines, any of which the on-screen text carries}"]
    if kind == "written-form":
        return (["takes no params"] if p else []) + ([] if pack.get("written_joins") else
                                                    ["needs written_joins: the spoken forms it keeps out of written text"])
    if kind == "closing-sequence":
        part = p.get("part")
        if part == "close":
            return [] if set(p) == {"part", "line"} and _text(p["line"]) else ["a close part's params are {part, line}"]
        said = p.get("said", {"from": "x", "to": "x"})
        ok = (part == "name" and {"part", "lead", "max_words"} <= set(p) <= {"part", "lead", "max_words", "said"}
              and isinstance(p["lead"], str) and LEAD.match(p["lead"]) and type(p["max_words"]) is int
              and 1 <= p["max_words"] <= 20 and isinstance(said, dict) and set(said) == {"from", "to"}
              and all(isinstance(said[k], str) and WORDS.match(said[k]) for k in said))
        return [] if ok else ["params must be {part: close, line} or {part: name, lead (one word, or empty for a name "
                              "line that is the item's name alone), max_words (1 to 20), "
                              "said: {from, to} (optional: the earlier line that names the item, between those words)}"]
    if kind == "required-tap":
        taps = (pack.get("sounds") or {}).get("taps") or {}
        share = p.get("from_share")
        ok = (set(p) == {"kind", "skip_first", "from_share", "opt_out"} and isinstance(p["kind"], str) and p["kind"] in taps
              and isinstance(p["skip_first"], bool) and isinstance(share, list) and len(share) == 2
              and all(type(x) is int for x in share) and 0 <= share[0] < share[1] <= 12 and _text(p["opt_out"])
              and len(p["opt_out"]) >= OPT_OUT_MIN)
        return [] if ok else ["params must be {kind: a tap kind sounds.taps declares, skip_first (true or false), "
                              "from_share: [a, b] (the tap lands no earlier than fraction a/b of the time before the logo cut), "
                              f"opt_out: at least {OPT_OUT_MIN} characters that start the bold label of the brief's "
                              "House taste line that turns the beat off}"]
    if kind == "inner-fill":
        ok = (set(p) == {"plan_key", "min_cover", "max_border", "name"} and isinstance(p["plan_key"], str)
              and EVENT_KEY.match(p["plan_key"]) and p["plan_key"] not in QA_PLAN_KEYS and _num(p["min_cover"], 0.5, 1)
              and _num(p["max_border"], 0, 0.4) and _text(p["name"]))
        return [] if ok else ["params must be {plan_key: the qa-plan list of its windows {from, to, border} (not one of the "
                              f"base's own keys: {', '.join(sorted(QA_PLAN_KEYS))}), min_cover (0.5 to 1: the least share "
                              "of the item's face inside the border the overlay covers), max_border (0 to 0.4 times the "
                              "shorter side of the item), name}"]
    if kind == "fixed-sound":
        return (["takes no params"] if p else []) + ([] if (pack.get("sounds") or {}).get("taps") else
                                                    ["needs sounds.taps: the sounds it holds each tap to"])
    if kind == "end-sound":
        return (["takes no params"] if p else []) + ([] if pack.get("end_card") else ["needs end_card: its sound"])
    fam = (pack.get("motion_sounds") or {}).get("families") or {}
    m = p.get("masks", {"before": "x", "word": "x", "heard_as": ["x"]})
    ok = ({"reveals", "sound", "within_s", "min_under_voice_db", "bed_over_db", "name"} <= set(p)
          <= {"reveals", "sound", "within_s", "min_under_voice_db", "bed_over_db", "name", "masks"}
          and isinstance(p["reveals"], str) and EVENT_KEY.match(p["reveals"]) and p["reveals"] not in REPORT_KEYS
          and isinstance(p["sound"], str) and p["sound"] in fam and _num(p["within_s"], 0, 2) and _num(p["min_under_voice_db"], -60, 0)
          and _num(p["bed_over_db"], 0, 30) and _text(p["name"]) and isinstance(m, dict)
          and set(m) == {"before", "word", "heard_as"} and all(isinstance(m[k], str) and WORDS.match(m[k]) for k in ("before", "word"))
          and _phrases(m["heard_as"], 8))
    return [] if ok else ["params must be {reveals: the events file's key listing each reveal (not one of the house-sounds "
                          f"report's or events file's own keys: {', '.join(sorted(REPORT_KEYS))}), sound: a motion_sounds "
                          "family, within_s (0 to 2), min_under_voice_db (-60 to 0), bed_over_db (0 to 30), name, masks "
                          "(optional): {before, word, heard_as}, the spoken word the sound may mask and how it is heard}"]


def _rules_errors(v, pack, staging=None):
    if not (isinstance(v, list) and len(v) <= 40 and all(isinstance(r, dict) for r in v)):
        return ["has to be a list of at most 40 rules"]
    errs, checks, once = [], set(), set()
    for i, r in enumerate(v):
        at = f"rule {i + 1}"
        kind = r.get("type")
        if kind not in RULE_TYPES:
            errs.append(f"{at}: type must be one of {', '.join(RULE_TYPES)}")
            continue
        if set(r) - RULE_KEYS or not (isinstance(r.get("rule"), str) and RULE_ID.match(r["rule"])):
            errs.append(f"{at}: must be {{{', '.join(sorted(RULE_KEYS))}}} with rule a rule id such as SW-8")
            continue
        if kind in OWN_ROWS:
            if "check" in r:
                errs.append(f"{at}: a {kind} rule names no check: the base names its rows")
        elif not (isinstance(r.get("check"), str) and KEBAB.match(r["check"])):
            errs.append(f"{at}: check must be the row's id, kebab-case")
        elif r["check"] in checks:
            errs.append(f"{at}: check {r['check']!r} is named twice")
        elif r["check"] in base_row_ids():
            errs.append(f"{at}: check {r['check']!r} is a name the base checks use; a brand rule's row needs its own")
        else:
            checks.add(r["check"])
        if not isinstance(r.get("kept_exempt", False), bool):
            errs.append(f"{at}: kept_exempt has to be true or false")
        p = r.get("params", {})
        if not isinstance(p, dict):
            errs.append(f"{at}: params must be an object")
            continue
        bad = _params_errors(kind, p, pack, staging)
        errs += [f"{at} ({kind}): {e}" for e in bad]
        if bad:
            continue
        if r.get("kept_exempt") is True and not (kind in KEPT_EXEMPT_TYPES and p.get("part") != "close"):
            errs.append(f"{at}: kept_exempt is for a script line an older film keeps (a written-form, "
                        "required-onscreen-text, required-line or closing-sequence name rule), not a "
                        + ("closing-sequence close" if kind == "closing-sequence" else kind) + " rule")
        key = (kind, p.get("part")) if kind == "closing-sequence" else kind if kind in ONE_PER_BRAND else None
        if key in once:
            errs.append(f"{at}: a brand has one {kind} rule" + (f" of part {p.get('part')}" if isinstance(key, tuple) else ""))
        elif key:
            once.add(key)
    if ("closing-sequence", "name") in once and ("closing-sequence", "close") not in once:
        errs.append("a closing-sequence name part needs a close part: the name comes right before the close line")
    if "required-tap" in once and "fixed-sound" not in once:
        errs.append("a required-tap rule needs a fixed-sound rule: the tap's sound is held to the pack's own file")
    return errs


def rules(job=None, state=None, out=None):
    """The brand's rules and those of its active feature modules, each resolved to stand alone: kept_exempt always set,
    a written-form rule's params given the pack's written_joins as "joins" and a closing-sequence name part's the close
    line as "close". With a job: the job's brand (select_job), its active story's rules (story()), the features
    active(job, state, out) finds active, and a name part's "item_name", the item's name when one is known (item()).
    With none: this run's brand, its default story and every feature module that story lists, for a step script that
    is given no job and checks only what a film declares. Read from the skill's pack tree on every call; under
    output_dir only the feature data and the approved brief's hash are read."""
    b = run_brand() if job is None else brand_pack(job)
    if job is None:
        s = default_story(b)
        raw = _all_rules(b, None if s is None else listed_modules(b, s), s)
    else:
        s = _pick_story(b, job, *_data_of(b, job, state, out))[0]
        raw = _all_rules(b, active_ids(job, state, out), s)
    close = next((r["params"]["line"] for r in raw if r["type"] == "closing-sequence" and r["params"]["part"] == "close"), None)
    res = []
    for r in raw:
        r = json.loads(json.dumps(r))
        r["kept_exempt"] = r.get("kept_exempt", False)
        r["params"] = r.get("params", {})
        if r["type"] == "written-form":
            r["params"]["joins"] = b["pack"]["written_joins"]
        if r["type"] == "closing-sequence":
            r["params"]["joins"] = b["pack"].get("written_joins") or []
        if r["type"] == "closing-sequence" and r["params"]["part"] == "name":
            r["params"]["close"] = close
            if job is not None:
                r["params"]["item_name"] = item(job, state, b, out)["name"]
        res.append(r)
    return res


def rule_of(rs, kind, part=None):
    """The one rule of type `kind` (and closing-sequence `part`) among the resolved rules rs, or None."""
    return next((r for r in rs if r["type"] == kind and (part is None or r["params"].get("part") == part)), None)


def brand_pack(job=None):
    """This run's brand, read for the job: select_job(job), so a job naming another brand than the run already read is
    refused; with no job, run_brand() (packs.json's default unless --brand chose one). load_brand() reads a brand
    without making it the run's (validation)."""
    return run_brand() if job is None else select_job(job)


# the one brand a process reads: chosen once by select(), from the job file or from --brand, else packs.json's default
# the first time a brand is read (by brand_pack() or run_brand()); a later read of another brand is refused. Never from
# a film folder or settings.json. In the host a step command is the step agent's to run and is not trusted, so its
# --brand is not either: it can only pick one of the packs installed under the root-owned packs/ (each passes the
# trust walk), never supply pack content, and the driver's own checks (run_qa.py, deliver.py) read the brand from the job
_RUN = {"brand": None, "project": None, "project_from": None}


def select(name=None):
    """Make the brand named `name` (packs.json's default for None) this run's brand and return it. PackError for a
    brand that does not load, or when this run already read or chose another brand: a run reads one brand."""
    b = load_brand({} if name is None else {"pack": {"brand": name}})
    cur = _RUN["brand"]
    if cur is not None and cur["name"] != b["name"]:
        raise PackError(f"this run's brand is already {cur['name']!r}: it cannot also read {b['name']!r}")
    _RUN["brand"] = b
    return b


def select_cli(name, project=None):
    """set_project() for a step script's --project, then select() for its --brand, exiting with the reason when either
    is refused. Without --brand no brand is chosen here: the first brand read takes the project's default (run_brand).
    Without --project the run's project is the one the skill folder sits in."""
    try:
        if project is not None:
            set_project(project)
        return None if name is None else select(name)
    except PackError as e:
        sys.exit(f"brand pack: {e}")


def select_job(job):
    """select() for the job's pack.brand (its project's default when it names none), in the job's project."""
    use_project(job)
    return select(_brand_name(job))


def run_brand():
    """This run's brand: the one select() chose, else packs.json's default, which is then fixed for the run."""
    if _RUN["brand"] is None:
        _RUN["brand"] = load_brand({})
    return _RUN["brand"]


def brand_arg(ap):
    """Add --brand and --project to a step script's argument parser, which the driver fills with the
    project_root and pack.brand of the job. The parser takes no abbreviated option, so no shorter spelling stands in for either."""
    ap.allow_abbrev = False
    ap.add_argument("--brand", default=None, help="the job's brand pack (the project's default when omitted)")
    ap.add_argument("--project", default=None, help="the job's project_root: the step reads that project's packs")


def _project_argv(root):
    return ["--project", os.path.expanduser(root) if isinstance(root, str) else ""]


def brand_argv(job):
    """The --brand and --project a step command passes on for the job: --project always (the job's project_root), so
    the step reads the packs of the job's project; --brand only when the job names pack.brand, so the step reads that
    project's default brand as the job does."""
    p = job.get("pack") if isinstance(job, dict) else None
    name = p.get("brand") if isinstance(p, dict) else None
    out = [] if name is None else ["--brand", _brand_name(job)]
    return out + (_project_argv(job.get("project_root")) if isinstance(job, dict) and "project_root" in job else [])


def run_argv():
    """--brand and --project for a child step this run starts: this run's brand and the root its project came from,
    so the child reads the same pack."""
    out = ["--brand", run_brand()["name"]]
    return out + (_project_argv(_RUN["project_from"]) if _RUN.get("project_from") is not None else [])


def need(b, key):
    """pack.json's `key` for the loaded brand b; PackError naming the key when the pack has none."""
    if key not in b["pack"]:
        raise PackError(f"packs/{b['name']}/pack.json has no {key!r}, which this step needs")
    return b["pack"][key]


def pack_file(b, rel):
    """The path of the file `rel` (written as pack.json names it, e.g. assets/<file>, or a .md at the pack's top) in
    the loaded brand b's pack, after every component passes the trust test."""
    if not (isinstance(rel, str) and (ASSET.match(rel) or DOC.match(rel) or ADAPTER_SCRIPT.match(rel))):
        raise PackError(f"packs/{b['name']}/pack.json names {rel!r}, which is not a pack file")
    return _pack_path(b["name"], *rel.split("/"))


def skill_rel(path):
    """A path under the skill folder as the skill names it in a step's reads (skill-relative)."""
    return _rel(path)


def load_features(brand, labels=()):
    """{id: feature.json} for each packs/<brand>/features/<id>/, each checked by feature_errors (labels: the pack's
    own label keys, beside LABEL_KEYS)."""
    if not os.path.lexists(os.path.join(brand_dir(brand), "features")):
        return {}
    d = _pack_path(brand, "features", want_dir=True)
    out = {}
    for fid in sorted(os.listdir(d)):
        if not KEBAB.match(fid):
            raise PackError(f"packs/{brand}/features/{fid}: a feature module folder is kebab-case (a dotted id is refused)")
        f = _read_json(brand, "features", fid, "feature.json")
        errs = feature_errors(f, fid, labels)
        if errs:
            raise PackError(f"packs/{brand}/features/{fid}/feature.json: " + "; ".join(errs))
        out[fid] = f
    for fid, f in out.items():
        for r in f.get("requires") or []:
            if r not in out:
                raise PackError(f"packs/{brand}/features/{fid}/feature.json: requires {r!r}, which is not a feature folder")
    return out


def _label_keys(v, keys=LABEL_KEYS):
    if isinstance(v, dict):
        return {k for k in v if k in keys} | {x for k in v.values() for x in _label_keys(k, keys)}
    if isinstance(v, list):
        return {x for k in v for x in _label_keys(k, keys)}
    return set()


def feature_errors(f, fid, labels=()):
    if not isinstance(f, dict):
        return ["has to be a JSON object"]
    errs = [f"unknown key {k!r}" for k in sorted(set(f) - FEATURE_KEYS)]
    if f.get("id") != fid:
        errs.append(f"id must be the folder name {fid!r}")
    if f.get("default", "data") not in ("data", "on"):
        errs.append("default must be data or on")
    when = f.get("when")
    found = _label_keys(when, LABEL_KEYS + tuple(labels))
    if found:
        errs.append(f"when may not test {', '.join(sorted(found))}: a feature is active by the demo's data, never by a "
                    "label, a template or a slug")
    elif when is not None:
        preds = when.get("any") if isinstance(when, dict) and set(when) == {"any"} else None
        if not (isinstance(preds, list) and preds and all(isinstance(p, dict) and set(p) == {"feature"} for p in preds)):
            errs.append("when must be {\"any\": [{\"feature\": \"<a features.json id>\"}, ...]}")
        else:
            for p in preds:
                v = p["feature"]
                if isinstance(v, str) and "." in v:
                    errs.append(f"when names the dotted feature id {v!r}: name its generic id")
                elif not (isinstance(v, str) and FEATURE_ID.match(v)):
                    errs.append(f"when names {v!r}, which is not a feature id")
    elif f.get("default") != "on":
        errs.append("a feature with no when must have default on")
    req = f.get("requires", [])
    if not (isinstance(req, list) and all(isinstance(r, str) and KEBAB.match(r) and r != fid for r in req)):
        errs.append("requires has to be a list of other feature module ids")
    if "beats" in f:
        errs += [f"beats: {e}" for e in _beats_errors(f["beats"])]
    if "sounds" in f:
        errs += [f"sounds: {e}" for e in _sounds_errors(f["sounds"])]
    if "rules" in f and not (isinstance(f["rules"], list) and all(isinstance(r, dict) for r in f["rules"])):
        errs.append("rules has to be a list of rules, as pack.json's")
    return errs


def _reference_films_fit(b):
    """Why a reference_films list (pack.json's or a story's) does not fit the brand, or []: each film's story is one of
    the brand's stories and each of its modules one of the brand's feature modules, so a typo cannot quietly leave a
    film no nearest one (nearest_reference_film)."""
    errs = []
    stories, feats = b.get("stories") or {}, b["features"]
    lists = [("pack.json", b["pack"].get("reference_films"))]
    lists += [(f"stories/{sid}", s.get("reference_films")) for sid, s in sorted(stories.items())]
    for where, films in lists:
        for f in films or []:
            if f.get("story") is not None and f["story"] not in stories:
                errs.append(f"{where}: reference film {f['name']!r} names the story {f['story']!r}, which the brand "
                            f"does not have ({', '.join(sorted(stories)) or 'it has none'})")
            unknown = [m for m in f.get("modules") or [] if m not in feats]
            if unknown:
                errs.append(f"{where}: reference film {f['name']!r} names {', '.join(unknown)}, which no feature module "
                            "of the brand is")
    return errs


def _with_features_errors(b):
    """Why the brand's pack.json and its feature modules do not fit together, or []: the tap kinds they declare are
    distinct, their rules fit as one list (pack.json's own checks), and their beats form one script template."""
    pack, feats = b["pack"], b["features"]
    errs, taps = [], dict((pack.get("sounds") or {}).get("taps") or {})
    for fid in sorted(feats):
        for k, t in ((feats[fid].get("sounds") or {}).get("taps") or {}).items():
            if k in taps:
                errs.append(f"features/{fid}: the tap kind {k!r} is declared twice")
            taps[k] = t
    merged = dict(pack, sounds=dict(pack.get("sounds") or {}, taps=taps))
    stories = b.get("stories") or {}
    errs += _reference_films_fit(b)
    if not stories:
        if "default_story" in pack:
            errs.append("default_story names a story, but the pack has no stories/")
        if any(f.get("rules") for f in feats.values()):
            errs += [f"rules: {e}" for e in _rules_errors(_all_rules(b, None), merged)]
        try:
            _beat_order(b)
        except PackError as e:
            errs.append(str(e))
        return errs
    d = pack.get("default_story")
    if d not in stories:
        errs.append(f"default_story must name one of its stories ({', '.join(sorted(stories))})")
    elif stories[d]["status"] != "ready":
        errs.append(f"default_story {d!r} is a slot: the default story is a ready one")
    for sid in sorted(stories):
        s = stories[sid]
        at = f"stories/{sid}"
        unknown = [m["id"] for m in s.get("modules") or [] if m["id"] not in feats]
        if unknown:
            errs.append(f"{at}: modules names {', '.join(unknown)}, which no feature module of the brand is")
            continue
        if s["item"] is False:
            lines = [x["line"] for x in s.get("beats") or []] + [x["line"] for m in s.get("modules") or []
                                                                 for x in feats[m["id"]].get("beats") or []]
            if any("{item.noun}" in ln for ln in lines):
                errs.append(f"{at}: a story with no item (item: false) may not say {{item.noun}} in its beats or its "
                            "modules' beats")
        if s["status"] != "ready":
            continue
        errs += [f"{at}: rules: {e}" for e in _rules_errors(_all_rules(b, listed_modules(b, s), s), merged,
                                                             s["closing"]["staging"])]
        try:
            _beat_order(b, s)
        except PackError as e:
            errs.append(f"{at}: {e}")
    return errs


def _rule_key(r):
    m = re.match(r"^([A-Z]{2})-(\d+)\Z", str(r.get("rule", "")) if isinstance(r, dict) else "")
    return (m.group(1), int(m.group(2))) if m else ("", 0)


def _merge_rules(own, extra):
    """The pack's rules with a story's placed among them in rule-id order within a family: each before the first of
    its family with a higher number, else after the last of its family, else at the end."""
    out = list(own)
    for r in extra:
        fam, num = _rule_key(r)
        at = next((i for i, x in enumerate(out) if _rule_key(x)[0] == fam and _rule_key(x)[1] > num), None)
        if at is None:
            same = [i for i, x in enumerate(out) if _rule_key(x)[0] == fam]
            at = same[-1] + 1 if same else len(out)
        out.insert(at, r)
    return out


def _all_rules(b, on, story=None):
    """pack.json's rules with the story's (_merge_rules), then the rules of each feature module in `on` (every one for
    None), by feature id."""
    own = _merge_rules(b["pack"].get("rules") or [], (story or {}).get("rules") or [])
    return own + [r for fid in sorted(b["features"]) if on is None or fid in on for r in b["features"][fid].get("rules") or []]


# ---------------------------------------------------------------- stories

def load_stories(brand, labels=()):
    """{id: story.json} for each packs/<brand>/stories/<id>/, each checked by story_errors (labels as for features)."""
    if not os.path.lexists(os.path.join(brand_dir(brand), "stories")):
        return {}
    d = _pack_path(brand, "stories", want_dir=True)
    out = {}
    for sid in sorted(os.listdir(d)):
        if not KEBAB.match(sid):
            raise PackError(f"packs/{brand}/stories/{sid}: a story folder is kebab-case")
        s = _read_json(brand, "stories", sid, "story.json")
        errs = story_errors(s, sid, labels)
        if errs:
            raise PackError(f"packs/{brand}/stories/{sid}/story.json: " + "; ".join(errs))
        out[sid] = s
    return out


def _when_errors(when, labels_of):
    """Why a feature's or story's when does not fit, or []: {"any": [{"feature": "<a features.json id>"}, ...]}."""
    labels = labels_of(when)
    if labels:
        return [f"when may not test {', '.join(sorted(labels))}: it is the demo's data, never a label, a template, a "
                "slug or another key the pack names as a label"]
    preds = when.get("any") if isinstance(when, dict) and set(when) == {"any"} else None
    if not (isinstance(preds, list) and preds and all(isinstance(p, dict) and set(p) == {"feature"} for p in preds)):
        return ["when must be {\"any\": [{\"feature\": \"<a features.json id>\"}, ...]}"]
    errs = []
    for p in preds:
        v = p["feature"]
        if isinstance(v, str) and "." in v:
            errs.append(f"when names the dotted feature id {v!r}: name its generic id")
        elif not (isinstance(v, str) and FEATURE_ID.match(v)):
            errs.append(f"when names {v!r}, which is not a feature id")
    return errs


def _defaults_errors(d):
    """Why a story's defaults do not fit, or []: nothing beyond holds_s, length_s, music.scale, music.bpm, voice.samples,
    voice.direction and voice.voice."""
    if not (isinstance(d, dict) and set(d) <= {"music", "voice", "holds_s", "length_s"}):
        return ["defaults may set only holds_s, length_s, voice (voice, direction, samples) and music (bpm, scale)"]
    errs = []
    ln = d.get("length_s", {"min": 60, "max": 60})
    if not (isinstance(ln, dict) and set(ln) == {"min", "max"} and _num(ln["min"], 10, 600) and _num(ln["max"], 10, 600)
            and ln["min"] <= ln["max"]):
        errs.append("length_s must be {min, max}, seconds from 10 to 600, min at most max")
    h = d.get("holds_s", {})
    if not (isinstance(h, dict) and set(h) <= {"screen", "prop_min", "prop_max"} and all(_num(x, 0.5, 10) for x in h.values())
            and h.get("prop_min", 0) <= h.get("prop_max", 10)):
        errs.append("holds_s may set screen, prop_min and prop_max, seconds from 0.5 to 10")
    v = d.get("voice", {})
    if not (isinstance(v, dict) and set(v) <= {"voice", "direction", "samples"}
            and (_text(v.get("voice", "x"), 60)) and _text(v.get("direction", "x"), 400)
            and _names(v.get("samples", ["x"]), VOICE_NAME, 8) and v.get("samples", ["x"])):
        errs.append("voice may set voice (a voice name), direction (one line) and samples (1 to 8 voice names)")
    m = d.get("music", {})
    if not (isinstance(m, dict) and set(m) <= {"bpm", "scale"} and (type(m.get("bpm", 80)) is int and 40 <= m.get("bpm", 80) <= 200)
            and isinstance(m.get("scale", "X"), str) and re.fullmatch(r"[A-Z][0-9A-Z_]{0,39}", m.get("scale", "X"))):
        errs.append("music may set bpm (40 to 200) and scale (a scale name such as D_MAJOR_B_MINOR)")
    return errs


def story_errors(s, sid, labels=()):
    """Why story.json does not fit, or []. A slot story (status slot) has nothing but outline, item, when, status and id."""
    if not isinstance(s, dict):
        return ["has to be a JSON object"]
    found = _label_keys(s.get("when"), LABEL_KEYS + tuple(labels))
    if found:
        return [f"when may not test {', '.join(sorted(found))}: a story is picked by the story key in the job or the "
                "demo's data, never by a label, a template, a slug or another key the pack names as a label"]
    status = s.get("status")
    if status not in ("ready", "slot"):
        return ["status must be ready or slot"]
    keys = SLOT_KEYS if status == "slot" else STORY_KEYS
    errs = [f"unknown key {k!r}" + (" (a slot story has nothing but outline, item, when, status and id)" if status == "slot" else "")
            for k in sorted(set(s) - keys)]
    if s.get("id") != sid:
        errs.append(f"id must be the folder name {sid!r}")
    if s.get("when") is not None:
        errs += _when_errors(s["when"], lambda w: _label_keys(w, LABEL_KEYS + tuple(labels)))
    it = s.get("item")
    if not (it is False or (isinstance(it, dict) and set(it) == {"default_noun"} and noun_ok(it["default_noun"]))):
        errs.append("item must be {default_noun} (lowercase words, e.g. artwork) or false (a story with no item)")
    ol = s.get("outline")
    if not (isinstance(ol, list) and 1 <= len(ol) <= OUTLINE_MAX and all(_text(x, BEAT_LINE_MAX) for x in ol)):
        errs.append(f"outline must list 1 to {OUTLINE_MAX} lines: the beats of the story, in order")
    if status == "slot":
        return errs
    for k in ("beats", "closing"):
        if k not in s:
            errs.append(f"a ready story needs {k}")
    if not isinstance(s.get("reference_films"), list):
        errs.append("a ready story needs reference_films: its own approved films, [] when it has none yet (its first film "
                    "is then held for a person's review, CL-4). It never borrows the pack's list by leaving the key out")
    if "beats" in s:
        bad = _beats_errors(s["beats"], story=True)
        errs += [f"beats: {e}" for e in bad]
        if not bad and "name" not in [x["id"] for x in s["beats"]]:
            errs.append("beats: every ready story needs a name beat, the item's name line before the close (SW-10)")
    c = s.get("closing")
    if "closing" in s and not (isinstance(c, dict) and set(c) == {"staging"} and c["staging"] in STAGINGS):
        errs.append(f"closing must be {{staging: {' or '.join(STAGINGS)}}}")
    mods = s.get("modules", [])
    if not (isinstance(mods, list) and len(mods) <= 20 and all(isinstance(m, dict) and {"id"} <= set(m) <= {"id", "after"}
                                                               and isinstance(m["id"], str) and KEBAB.match(m["id"])
                                                               and (m.get("after") is None or (isinstance(m["after"], str) and BEAT_ID.match(m["after"])))
                                                               for m in mods)
            and len({m.get("id") for m in mods if isinstance(m, dict)}) == len(mods)):
        errs.append("modules must list feature modules once each, {id, after (optional: the beat its first beat follows)}")
    if "rules" in s and not (isinstance(s["rules"], list) and len(s["rules"]) <= 20 and all(isinstance(r, dict) for r in s["rules"])):
        errs.append("rules has to be a list of rules, as pack.json's")
    if "defaults" in s:
        errs += [f"defaults: {e}" for e in _defaults_errors(s["defaults"])]
    if s.get("reference_films") is not None:
        errs += [f"reference_films: {e}" for e in _reference_films_errors(s["reference_films"])]
    errs += [f"voice_reference: {e}" for e in _voice_reference_errors(s.get("voice_reference"))]
    return errs


def default_story(b):
    """Brand b's default story (default_story in pack.json), or None when the pack defines no stories."""
    return b["stories"][b["pack"]["default_story"]] if b.get("stories") else None


def listed_modules(b, s):
    """The feature module ids the story s lists (every module of the brand when the pack defines no stories, s None)."""
    return set(b["features"]) if s is None else {m["id"] for m in s.get("modules") or []}


def _named_story(job, b):
    """The job's story key {id, reason} when it names one of the brand's stories with a stated reason, else None."""
    s = job.get("story") if isinstance(job, dict) else None
    if isinstance(s, dict) and isinstance(s.get("id"), str) and s["id"] in (b.get("stories") or {}) \
            and stated_reason(s.get("reason")):
        return s
    return None


def _data_of(b, job, state, out):
    """(data, enabled) of feature_data, for _pick_story."""
    data, _, enabled = feature_data(job, state, out, b)
    return data, enabled


def _matches(b, data, enabled):
    """Ids of the stories the feature data switches on through their when, sorted ([] when the data cannot be used)."""
    if data != "ok":
        return []
    return sorted(sid for sid, s in b["stories"].items()
                  if s.get("when") and any(enabled.get(p["feature"]) is True for p in s["when"]["any"]))


def _pick_story(b, job, data, enabled):
    """(the active story or None, why, the ids of the stories the data matches). Worked out afresh at each call:
    (1) the story key {id, reason} of the job; (2) failing that, the only story the feature data switches on; (3) failing that,
    the pack's default_story (also when two match, or the data cannot be used)."""
    if not b.get("stories"):
        return None, "the brand has no story templates", []
    matches = _matches(b, data, enabled)
    named = _named_story(job, b)
    if named:
        return b["stories"][named["id"]], f"named by the job: {named['reason']}", matches
    d = default_story(b)
    if len(matches) == 1:
        s = b["stories"][matches[0]]
        hit = [p["feature"] for p in s["when"]["any"] if enabled.get(p["feature"]) is True]
        return s, f"{FEATURES_FILE} enables {', '.join(hit)}", matches
    if matches:
        return d, (f"the feature data matches {len(matches)} stories ({', '.join(matches)}) and the job picks none of them: "
                   f"the default story {d['id']} applies until the job's story key names one"), matches
    if data == "ok":
        return d, f"{FEATURES_FILE} enables no other story's features: the default story", matches
    return d, f"no usable feature data ({data}): the default story", matches


def story(job, state, out, b=None):
    """{id, reason, status} of the job's active story (_pick_story); id and status None when the pack defines no stories."""
    b = b or load_brand(job)
    s, why, _ = _pick_story(b, job, *_data_of(b, job, state, out))
    return {"id": s["id"] if s else None, "reason": why, "status": s["status"] if s else None}


def story_rows(job, state, out):
    """The story-selected and story-ready rows (SW-9) for a brand with stories, [] otherwise: two stories the feature
    data matches with no story key in the job fail the first; a slot story, or an item.noun in the job for a story with
    no item (story_noun_error), fails the second."""
    b = load_brand(job)
    if not b.get("stories"):
        return []
    data, enabled = _data_of(b, job, state, out)
    s, why, matches = _pick_story(b, job, data, enabled)
    one = len(matches) <= 1 or _named_story(job, b) is not None
    noun = story_noun_error(job, s)
    if s["status"] != "ready":
        ready = f"{s['id']} is a slot (an outline with no template yet): a film of it needs its story written first"
    else:
        ready = noun or f"{s['id']} is ready"
    return [{"id": "story-selected", "rule": "SW-9", "pass": one, "detail": f"{s['id']}: {why}"},
            {"id": "story-ready", "rule": "SW-9", "pass": s["status"] == "ready" and noun is None, "detail": ready}]


def story_noun_error(job, s):
    """Why the job's item.noun cannot go with the story s, or None: a story with no item (item: false) has no noun,
    whether the job names the story or the feature data selects it."""
    it = job.get("item") if isinstance(job, dict) else None
    if isinstance(s, dict) and s.get("item") is False and isinstance(it, dict) and it.get("noun") is not None:
        return f"item.noun: the story {s['id']!r} has no item, so it has no noun"
    return None


def job_story_errors(job, b):
    """Why the job's story key ({id, reason}) does not fit the brand b, or []."""
    s = job.get("story")
    if s is None:
        return []
    if not (isinstance(s, dict) and set(s) == {"id", "reason"}):
        return ["story takes {id, reason}: a story of the brand pack and why this film is that story"]
    stories = b.get("stories") or {}
    errs = []
    if not isinstance(s["id"], str) or s["id"] not in stories:
        errs.append(f"story.id names {str(s['id'])[:60]!r}, which is no story of the brand {b['name']!r} "
                    f"({', '.join(sorted(stories)) or 'it has none'})")
    elif stories[s["id"]]["status"] != "ready":
        errs.append(f"story.id names {s['id']!r}, a slot story (an outline with no template yet): a film of it needs "
                    "its story written first")
    elif story_noun_error(job, stories[s["id"]]):
        errs.append(story_noun_error(job, stories[s["id"]]))
    if not (_text(s["reason"], BEAT_LINE_MAX) and stated_reason(s["reason"])):
        errs.append("story.reason must explain the choice in three real words or more (no placeholder, tbd, n/a or none; one line)")
    return errs


def base_beats():
    """[(id, line)] for each line of the template block in the script-template reference: the base's own beats."""
    m = TEMPLATE_BLOCK.search(safe_io.read_nofollow(TEMPLATE).decode("utf-8"))
    return [(t.group(1), t.group(2)) for ln in (m.group(1).splitlines() if m else [])
            for t in (TEMPLATE_LINE.match(ln.strip()),) if t]


def _beat_order(b, story=None):
    """[(id, line, feature id or None)] for every beat of the template, in film order: the base template's lines (a
    pack with stories: the story's own beats, the default story's when story is None), with the beats of the brand's
    pack.json and of every feature module (a story's: each module it lists) each placed right after the beat its
    `after` names (null: first; a story's modules entry may name the place of its module's first beat). Ids are
    unique, no two placed beats follow the same one, and every `after` names a beat; PackError otherwise. A slot story
    has no template: []."""
    if b.get("stories"):
        s = story or default_story(b)
        if s["status"] != "ready":
            return []
        order = [(x["id"], x["line"], None) for x in s["beats"]]
        place = {m["id"]: m.get("after") for m in s.get("modules") or [] if "after" in m}
        fids = [fid for fid in sorted(b["features"]) if fid in listed_modules(b, s)]
    else:
        order, place, fids = [(i, line, None) for i, line in base_beats()], {}, sorted(b["features"])
    pending = [(x, None) for x in b["pack"].get("beats") or []]
    pending += [(dict(x, after=place[fid]) if k == 0 and fid in place else x, fid) for fid in fids
                for k, x in enumerate(b["features"][fid].get("beats") or [])]
    seen, anchors = set(), set()
    for i in [i for i, _, _ in order] + [x["id"] for x, _ in pending]:
        if i in seen:
            raise PackError(f"the script template's beat {i!r} is named twice")
        seen.add(i)
    for x, _ in pending:
        if x["after"] in anchors:
            raise PackError(f"two beats follow {x['after'] or 'the start'!r}: each beat names its own place")
        if x["after"] is not None and x["after"] not in seen:
            raise PackError(f"beat {x['id']!r} follows {x['after']!r}, which is no beat of the template")
        anchors.add(x["after"])
    while pending:
        placed = [(x, fid) for x, fid in pending if x["after"] is None or x["after"] in {i for i, _, _ in order}]
        if not placed:
            raise PackError(f"the beats {', '.join(x['id'] for x, _ in pending)} follow each other in a circle")
        for x, fid in placed:
            at = 0 if x["after"] is None else [i for i, _, _ in order].index(x["after"]) + 1
            order.insert(at, (x["id"], x["line"], fid))
        pending = [p for p in pending if p not in placed]
    return order


def sounds(b, on=None):
    """{taps, bed_dips_under}: pack.json's sounds plus the sounds of every feature module in `on` (every one for None)."""
    s = b["pack"].get("sounds") or {}
    taps, dips = dict(s.get("taps") or {}), list(s.get("bed_dips_under") or [])
    for fid in sorted(b["features"]):
        if on is None or fid in on:
            fs = b["features"][fid].get("sounds") or {}
            taps.update(fs.get("taps") or {})
            dips += fs.get("bed_dips_under") or []
    return {"taps": taps, "bed_dips_under": dips}


def _ancestor_problem(p):
    """Why a folder above p could let someone else swap it, or None: each one must be a real folder owned by root and
    not group- or other-writable, unless it is root's and sticky (as /tmp is)."""
    a = os.path.dirname(p)
    while True:
        st = os.lstat(a)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0:
            return f"{a} is not a folder owned by root"
        if st.st_mode & 0o022 and not st.st_mode & stat.S_ISVTX:
            return f"{a} is writable by group or others"
        if os.path.dirname(a) == a:
            return None
        a = os.path.dirname(a)


def trusted_input(path):
    """True when path (a folder or a file) and everything below it is a real folder or regular file (no symlink) that belongs
    to whoever owns the skill folder, with neither a group nor an other write bit set, and path is reached through no symlink.
    A caller other than root never trusts its own files. In headless mode (PROMOSKILL_HEADLESS=1) the skill folder's owner
    must be root and every folder above path must be root's and closed to others, so a root caller trusts root's files
    and refuses the agent's."""
    p = os.path.abspath(path)
    if os.path.realpath(p) != p:
        return False
    try:
        owner, me = skill_owner(), os.getuid()
        if owner == me and me != 0:
            return False
        if headless() and (owner != 0 or _ancestor_problem(p)):
            return False

        def ok(q, st):
            if _untrusted(st, stat.S_ISDIR(st.st_mode), owner):
                return False
            if not stat.S_ISDIR(st.st_mode):
                return True
            with os.scandir(q) as it:
                return all(ok(e.path, os.lstat(e.path)) for e in it)
        return ok(p, os.lstat(p))
    except OSError:
        return False


def headless():
    """True when a host runs the skill unattended (PROMOSKILL_HEADLESS=1); exits on any other value."""
    return skill_env.headless()


def unknown_reserved(env=None):
    """The PROMOSKILL_* names in env (os.environ by default) the base does not know, sorted."""
    return skill_env.unknown(env)


def adapters(b, kind=None):
    """The loaded brand b's adapter entries (of `kind` when given), in pack.json order."""
    return [a for a in b["pack"].get("adapters") or [] if kind is None or a["kind"] == kind]


def adapter(b, aid):
    """The loaded brand b's adapter entry `aid`; PackError when the pack declares none by that id."""
    for a in adapters(b):
        if a["id"] == aid:
            return a
    raise PackError(f"packs/{b['name']}/pack.json declares no adapter {aid!r}")


def job_value(job, key):
    """The job's value at the dotted key, or None."""
    v = job
    for part in key.split("."):
        v = v.get(part) if isinstance(v, dict) else None
    return v


def selected(job, a):
    """Whether the job selects adapter entry a: an entry with no job keys always runs; any other runs when the job sets
    its first job key (the key that names what it works on, e.g. demo.slug)."""
    return not a["job_keys"] or job_value(job, a["job_keys"][0]) not in (None, "", [], {})


def source_adapters(job, b):
    """The source adapters of brand b this job selects, in pack.json order: the brief's fetch part runs them."""
    return [a for a in adapters(b, "source") if selected(job, a)]


def publisher(b):
    """The brand's publisher entry, or None, in which case there is no publish step."""
    found = adapters(b, "publisher")
    return found[0] if found else None


def voice_provider(b):
    """The brand's voice provider entry, or None."""
    found = adapters(b, "voice")
    return found[0] if found else None


def _claimed(claims, key):
    parts = key.split(".")
    return any(".".join(parts[:i]) in claims for i in range(1, len(parts) + 1))


def unclaimed_keys(job, b):
    """The job's keys (dotted) that neither the base (BASE_JOB_KEYS, BASE_SUB_KEYS) nor an adapter of brand b claims,
    sorted. An adapter claims a key it lists in job_keys and every key under it; a key under a claimed key is claimed."""
    claims = {k for a in adapters(b) for k in a["job_keys"]}
    bad = []
    for k, v in job.items():
        if k in BASE_JOB_KEYS or _claimed(claims, k):
            continue
        if isinstance(v, dict) and v:
            own = BASE_SUB_KEYS.get(k, frozenset())
            bad += [f"{k}.{s}" for s in v if s not in own and not _claimed(claims, f"{k}.{s}")]
        elif k not in BASE_SUB_KEYS:
            bad.append(k)
    return sorted(bad)


def key_owner(b, key):
    """The first adapter entry of brand b that claims the dotted key, or None: the adapter that checks its value."""
    return next((a for a in adapters(b) if _claimed(set(a["job_keys"]), key)), None)


def load_defaults(name, pack):
    """packs/<name>/defaults.json, which the pack lays over the base defaults ({} when it has none): an object whose values
    are objects (one level, as the base defaults merge). Each key is one the base defaults set, a base job key, or one
    the pack's adapters claim."""
    if not os.path.lexists(os.path.join(brand_dir(name), DEFAULTS_FILE)):
        return {}
    d = _read_json(name, DEFAULTS_FILE)
    if not (isinstance(d, dict) and all(isinstance(v, dict) for k, v in d.items() if not k.startswith("_"))):
        raise PackError(f"packs/{name}/{DEFAULTS_FILE} must be an object of objects")
    claims = {k for a in pack.get("adapters") or [] if isinstance(a, dict) for k in a.get("job_keys") or []}
    base = json.loads(safe_io.read_nofollow(os.path.join(SKILL, "references", DEFAULTS_FILE)).decode("utf-8"))
    bad = sorted(k for k in d if not k.startswith("_") and k not in BASE_JOB_KEYS and k not in BASE_SUB_KEYS
                 and k not in base and not _claimed(claims, k))
    if bad:
        raise PackError(f"packs/{name}/{DEFAULTS_FILE} sets {', '.join(bad)}, which neither the base nor an adapter of the "
                        "pack claims")
    return d


def named_export_dir(job):
    """sources.export_dir as the job names it, or None."""
    srcs = job.get("sources")
    return srcs.get("export_dir") if isinstance(srcs, dict) else None


def export_dir(job, out):
    """The export folder, holding the export files directly: sources.export_dir if the job sets it, else
    <out>/sources/db. A named folder must be absolute, lie outside output_dir and have no symlink on its path; in
    headless mode it must also pass trusted_input (staged by the host and closed to writes by the user running the steps)."""
    d = named_export_dir(job)
    if d is None:
        return os.path.join(out, "sources", "db")
    if not (isinstance(d, str) and os.path.isabs(d)):
        raise PackError("sources.export_dir must be an absolute folder")
    real, real_out = os.path.realpath(d), os.path.realpath(out)
    if os.path.commonpath([real, real_out]) in (real, real_out):
        raise PackError("sources.export_dir must be outside output_dir: step agents write there")
    if real != os.path.abspath(d):
        raise PackError("sources.export_dir is reached through a symlink")
    if headless():
        if not trusted_input(d):
            raise PackError("sources.export_dir is writable by the user running the steps: in headless mode the "
                            "export is read only from a read-only folder the host staged")
    elif not os.path.isdir(d):
        raise PackError("sources.export_dir must be an existing folder")
    return d


def export_pin(job, out):
    """{file: sha256} for every file in the export folder ({} while there is none). A link, a hardlink or anything but
    a regular file or folder there is refused."""
    d = export_dir(job, out)
    if not os.path.isdir(d):
        return {}
    root = d if named_export_dir(job) is not None else out
    return {rel: safe_io.sha256(os.path.join(d, rel), root) for rel in safe_io.walk_files(d, root)}


def read_features(path, root):
    """features.json under root, by the export contract {features: [{id, enabled}], readable: bool} (other fields are
    ignored). Returns {"features": {id: enabled}, "readable": bool}; PackError for a file that does not fit."""
    try:
        data = json.loads(safe_io.read_text(path, root, 4 * safe_io.MB))
    except ValueError as e:
        raise PackError(f"{FEATURES_FILE} cannot be read as JSON: {e}") from None
    if not (isinstance(data, dict) and isinstance(data.get("readable"), bool) and isinstance(data.get("features"), list)):
        raise PackError(f"{FEATURES_FILE} must be {{readable: true or false, features: [{{id, enabled}}]}}")
    res = {}
    for f in data["features"]:
        if not (isinstance(f, dict) and isinstance(f.get("id"), str) and FEATURE_ID.match(f["id"])
                and isinstance(f.get("enabled"), bool)):
            raise PackError(f"{FEATURES_FILE}: each feature is {{id: a generic feature id, enabled: true or false}}")
        if f["id"] in res:
            raise PackError(f"{FEATURES_FILE} lists {f['id']!r} twice")
        res[f["id"]] = f["enabled"]
    return {"readable": data["readable"], "features": res}


def job_feature_errors(job, b):
    """Why the job's features key ({on, off}: [{id, reason}], each id a feature module of the brand b) does not fit."""
    fs = job.get("features")
    if fs is None:
        return []
    if not (isinstance(fs, dict) and set(fs) <= {"on", "off"}):
        return ["features takes on and off only, each a list of {id, reason}"]
    errs, seen = [], set()
    for key in ("on", "off"):
        v = fs.get(key, [])
        if not (isinstance(v, list) and len(v) <= TOGGLE_MAX and all(isinstance(x, dict) and set(x) == {"id", "reason"} for x in v)):
            errs.append(f"features.{key} is a list of at most {TOGGLE_MAX} {{id, reason}}")
            continue
        for x in v:
            if not (isinstance(x["id"], str) and x["id"] in b["features"]):
                errs.append(f"features.{key} names {str(x['id'])[:60]!r}, which is no feature module of the brand "
                            f"{b['name']!r} ({', '.join(sorted(b['features'])) or 'it has none'})")
            elif x["id"] in seen:
                errs.append(f"features names {x['id']!r} twice")
            else:
                seen.add(x["id"])
            if not (_text(x["reason"], BEAT_LINE_MAX) and stated_reason(x["reason"])):
                errs.append(f"features.{key}: each entry's reason must explain it in three real words or more (not a "
                            f"placeholder, none, n/a or tbd; one line, at most {BEAT_LINE_MAX} characters)")
    return errs


def stated_reason(reason):
    """reason when it is a string of three real words or more (not a <placeholder>, "none", "n/a", "tbd"...),
    else ""."""
    if not isinstance(reason, str):
        return ""
    reason = reason.strip()
    words = [w for w in re.findall(r"[a-z]{2,}", reason.lower()) if w not in NOT_A_REASON]
    return "" if re.fullmatch(r"<.*>", reason) or len(words) < 3 else reason


def _job_toggles(job):
    """{feature id: (on, reason)} from the job's features.on and features.off (validated by job_feature_errors)."""
    fs = job.get("features") if isinstance(job.get("features"), dict) else {}
    return {x["id"]: (key == "on", x["reason"]) for key in ("on", "off") for x in fs.get(key) or []
            if isinstance(x, dict) and isinstance(x.get("id"), str)}


def feature_data(job, state, out, b=None):
    """(data, why, {feature id: enabled} or None): what the brand's feature data says for this job. data is "ok"
    (features follow features.json), "missing" (no data: no source adapter, no export, or an export that lists no
    feature), "legacy-export" (an export from before features.json: every feature active, as before) or "unreadable"
    (unusable data: every feature is treated as active and the feature-data row fails). In headless mode the one source is
    the features.json of a sources.export_dir that passes trusted_input; never <out>/sources/db/, never state.json; a job
    that names none is "unreadable" (even a demo without a product has an export whose features.json lists none: "missing").
    Interactively, the export folder is read only while it equals state.json's export_pin."""
    b = b or load_brand(job)
    if not adapters(b, "source"):
        return "missing", "the brand has no source adapter, hence no feature data", None
    named = named_export_dir(job)
    if headless() and named is None:
        return "unreadable", "headless mode reads the feature data only from sources.export_dir, which the job does not name", None
    if out is None:
        return ("unreadable", "no output folder to hold sources.export_dir apart from", None) if headless() else \
            ("missing", "no output folder, so no export to read", None)
    try:
        d = export_dir(job, out)
        root = d if named is not None else out
        if not headless():
            pin = state.get("export_pin") if isinstance(state, dict) else None
            if pin is not None and not isinstance(pin, dict):
                return "unreadable", "state.json export_pin is not a {file: sha256} record", None
            if pin is not None:
                now = export_pin(job, out)
                if now != pin:
                    changed = sorted(k for k in set(pin) | set(now) if pin.get(k) != now.get(k))
                    return "unreadable", ("the export folder is not the one the brief's fetch part pinned (state.json "
                                          f"export_pin): {', '.join(changed[:5]) or 'the pin'} changed"), None
            elif os.path.lexists(os.path.join(d, FEATURES_FILE)):
                return "unreadable", (f"the export folder holds {FEATURES_FILE} but it was never pinned: finish the brief's "
                                      "fetch part (done brief --part fetch)"), None
        if not os.path.lexists(os.path.join(d, FEATURES_FILE)):
            if os.path.lexists(os.path.join(d, "sections.json")):
                return "legacy-export", (f"the export lacks {FEATURES_FILE} though it has sections.json (made before feature "
                                         "modules); every feature is treated as active"), None
            if headless():
                return "unreadable", f"sources.export_dir holds no {FEATURES_FILE}", None
            return "missing", f"the export holds no {FEATURES_FILE}", None
        fd = read_features(os.path.join(d, FEATURES_FILE), root)
    except (PackError, OSError, ValueError, safe_io.UnsafePath) as e:
        return "unreadable", " ".join(str(e).split())[:300] or type(e).__name__, None
    if not fd["readable"]:
        return "unreadable", f"{FEATURES_FILE} says readable: false (its source could not be read)", None
    if not fd["features"]:
        return "missing", f"{FEATURES_FILE} lists no feature (the demo has no product)", None
    return "ok", f"{FEATURES_FILE} lists {len(fd['features'])} features", fd["features"]


def _feature_states(b, job, state, out):
    """(data, why, [{id, active, reason}], (story, why, matches)) for each of the brand b's feature modules, by id. A
    module missing from the active story's list is inactive, whatever the data or the job's features.on say. A module whose
    `requires` names an inactive module is inactive too (one pass over the first results, so a chain of two needs the
    inner module listed in each `requires`)."""
    data, why, enabled = feature_data(job, state, out, b)
    pick = _pick_story(b, job, data, enabled)
    listed = listed_modules(b, pick[0])
    toggles = _job_toggles(job)
    res = []
    for fid in sorted(b["features"]):
        f, tog = b["features"][fid], toggles.get(fid)
        if fid not in listed:
            on, reason = False, f"not part of the {pick[0]['id']} story"
        elif data == "unreadable":
            on, reason = True, "the feature data cannot be used; every feature is treated as active"
        elif tog:
            on, reason = tog[0], f"turned {'on' if tog[0] else 'off'} by the job: {tog[1]}"
        elif f.get("when") is None:
            on, reason = True, "on by default"
        elif data == "legacy-export":
            on, reason = True, f"the export has no {FEATURES_FILE}; every feature is treated as active"
        elif data == "ok":
            ids = [p["feature"] for p in f["when"]["any"]]
            hit = [i for i in ids if enabled.get(i) is True]
            on = bool(hit)
            reason = f"{FEATURES_FILE} enables {', '.join(hit)}" if hit else f"{FEATURES_FILE} enables none of {', '.join(ids)}"
        else:
            on = f.get("default") == "on"
            reason = "no feature data" + (", and its default is on" if on else "")
        res.append({"id": fid, "active": on, "reason": reason})
    by_id = {r["id"]: r for r in res}
    for r in res:
        off = [m for m in b["features"][r["id"]].get("requires") or [] if m in by_id and not by_id[m]["active"]]
        if r["active"] and off:
            r["active"], r["reason"] = False, f"needs {', '.join(off)}, which is off"
    return data, why, res, pick


def active_ids(job, state, out):
    """The ids of the feature modules active for this job (active())."""
    return {f["id"] for f in _feature_states(load_brand(job), job, state, out)[2] if f["active"]}


def data_gap_ids(job, state, out):
    """The ids of the feature modules active only because the feature data is silent: unreadable, or older
    than the module, and the module is neither on by default nor turned on by the job (one the job turns off still counts
    as active while the data is unreadable). Only modules the active story lists."""
    b = load_brand(job)
    data, enabled = _data_of(b, job, state, out)
    if data not in ("unreadable", "legacy-export"):
        return set()
    listed = listed_modules(b, _pick_story(b, job, data, enabled)[0])
    tog = _job_toggles(job)
    return {fid for fid, f in b["features"].items() if fid in listed and f.get("when") is not None
            and not (fid in tog and tog[fid][0])}


def firm_checks(job, state, out):
    """The check ids of the rules the brand, its active story and its active feature modules hold for this job, less
    those of a module data_gap_ids names."""
    b = load_brand(job)
    on = active_ids(job, state, out) - data_gap_ids(job, state, out)
    s = _pick_story(b, job, *_data_of(b, job, state, out))[0]
    return {r["check"] for r in _all_rules(b, on, s) if isinstance(r, dict) and "check" in r}


def rule_docs(job, state, out, features=True):
    """The house-taste rule files for this job (see Using this file in the house taste): the base's, the brand
    pack's rules.md, the active story's rules.md and taste.md (once the feature data that chooses it is fetched, or
    when the job's story key names it), and, with features, the rules.md of each feature module active for the job
    that has one. Every pack path passes the trust test; PackError when the brand has no rules.md or one fails it."""
    b = load_brand(job)
    docs = [os.path.join(os.path.realpath(SKILL), "references", "house-taste.md"), _pack_path(b["name"], RULES_DOC)]
    s = _pick_story(b, job, *_data_of(b, job, state, out))[0] if b.get("stories") else None
    if s is not None and (features or _named_story(job, b)):
        docs += [_pack_path(b["name"], "stories", s["id"], f) for f in STORY_DOCS
                 if os.path.lexists(os.path.join(brand_dir(b["name"]), "stories", s["id"], f))]
    if features:
        for fid in sorted(active_ids(job, state, out)):
            if os.path.lexists(os.path.join(brand_dir(b["name"]), "features", fid, RULES_DOC)):
                docs.append(_pack_path(b["name"], "features", fid, RULES_DOC))
    return docs


def noun_ok(v):
    return isinstance(v, str) and len(v) <= NOUN_MAX and bool(NOUN.match(v))


def name_ok(v):
    return isinstance(v, str) and len(v) <= ITEM_NAME_MAX and bool(ITEM_NAME.match(v))


def review_gates(job, names):
    """{gate: whether it stops the run} for the gates named (promo.gates_for): none in mode auto, else
    references/defaults.json review.gates, with the legacy review.script and then the job's review.gates overriding."""
    d = json.loads(safe_io.read_nofollow(os.path.join(SKILL, "references", "defaults.json")).decode("utf-8"))
    if (job.get("mode") or d.get("mode", "gated")) == "auto":
        return {g: False for g in names}
    out = {g: bool((d.get("review") or {}).get("gates", {}).get(g, True)) for g in names}
    rv = job.get("review") or {}
    if "script" in out and rv.get("script") is not None:
        out["script"] = rv["script"]
    out.update(rv.get("gates") or {})
    return out


def brief_record(state, out, job):
    """state.json brief_item while it still stands for the approved brief: brief is in approved and the record's
    brief_sha256 equals <out>/BRIEF.md now. {} otherwise, always in headless mode, and when a job has its brief
    stop switched off (or runs mode auto): no operator approved a brief there, so any record is one an agent wrote."""
    if headless() or out is None or not isinstance(state, dict) or not isinstance(state.get("approved"), list) \
            or "brief" not in state["approved"] or not review_gates(job, ("brief",))["brief"]:
        return {}
    rec = state.get("brief_item")
    if not (isinstance(rec, dict) and isinstance(rec.get("brief_sha256"), str)):
        return {}
    try:
        now = safe_io.sha256(os.path.join(out, "BRIEF.md"), out)
    except (OSError, ValueError, safe_io.UnsafePath):
        return {}
    return rec if now == rec["brief_sha256"] else {}


def item(job, state=None, b=None, out=None):
    """The film's item {name, noun}: item.noun and item.name from the job, else (interactive runs only) those the approved
    brief gave (brief_record: its product name line and Item line), else no name and the default noun: first the active
    story's, after it the pack's. For a story with no item (item: false) the noun is None. The record's values are
    checked again here, since step agents are able to edit state.json."""
    b = b or load_brand(job)
    it = job.get("item") if isinstance(job.get("item"), dict) else {}
    rec = brief_record(state, out, job)
    s = _pick_story(b, job, *_data_of(b, job, state, out))[0] if b.get("stories") else None
    name = next((v for v in (it.get("name"), rec.get("name")) if name_ok(v)), None)
    if s is not None and s["item"] is False:
        return {"name": name, "noun": None}
    noun = next((v for v in (it.get("noun"), rec.get("noun")) if noun_ok(v)), default_noun(b, s))
    return {"name": name, "noun": noun}


def default_noun(b, s=None):
    """The default noun of the story s (the brand's default story for None), else the pack's; None for a story with
    no item."""
    s = s if s is not None else default_story(b)
    if s is not None:
        return None if s["item"] is False else s["item"]["default_noun"]
    return b["pack"]["item"]["default_noun"]


def render(text, it, default_noun):
    """Pack text with {item.noun}, {item.name} and {item.name|<slot>} filled from the item it (item())."""
    def fill(m):
        if m.group(0) == "{item.noun}":
            return it["noun"] or ""
        if it["name"]:
            return it["name"]
        return m.group(1) if m.group(1) and it["noun"] == default_noun else f"<the {it['noun'] or 'subject'}'s name>"
    return ITEM_FIELD.sub(fill, text)


def _join_pattern(words):
    return re.compile(r"(?<![A-Za-z0-9])" + r"\s+".join(re.escape(w) for w in words) + r"(?![A-Za-z0-9])", re.I)


def written(text, joins):
    """text with each written join's spoken form (its two words, any space between them, any case) in its written
    form."""
    for j in joins or []:
        text = _join_pattern(j["spoken"].split()).sub(j["written"], text)
    return text


def paragraphs(text):
    """The text's paragraphs (split at blank lines), each with its whitespace runs made one space."""
    return [re.sub(r"\s+", " ", p).strip() for p in (text or "").split("\n\n") if p.strip()]


def same_spoken(a, b, joins):
    """True when a and b differ only in the written joins' forms and letter case."""
    return written(a, joins).lower() == written(b, joins).lower()


def spoken(text, joins):
    """text with every written join changed to its spoken form (any case of the written word): what the voice is given."""
    for j in joins or []:
        text = _join_pattern([j["written"]]).sub(j["spoken"], text)
    return text


def story_defaults(job, state, out):
    """The active story's defaults ({} when there is none, or the pack defines no stories): what it sets among holds_s, length_s, music
    and voice; the caller lays them over the base defaults and lays the values the job sets on top."""
    b = load_brand(job)
    if not b.get("stories"):
        return {}
    s = _pick_story(b, job, *_data_of(b, job, state, out))[0]
    return json.loads(json.dumps(s.get("defaults") or {}))


def _active_story(b, job, state, out):
    """The job's active story (_pick_story); with no job the brand's default story; None when the pack defines no stories."""
    if not b.get("stories"):
        return None
    return default_story(b) if job is None else _pick_story(b, job, *_data_of(b, job, state, out))[0]


def voice_reference(job=None, state=None, out=None):
    """The voice reference a film of this job is measured against (VO-8) and its words budget (SW-12): each key of
    VOICE_REFERENCE_KEYS from the active story's voice_reference when the story sets it (not null), else from
    pack.json's, else None, with "from" {key: "story <id>" | "pack" | None}. With no job, this run's brand and its
    default story. Read from the skill's pack tree; under output_dir only the feature data that chooses the story."""
    b = run_brand() if job is None else brand_pack(job)
    s = _active_story(b, job, state, out)
    layers = [(f"story {s['id']}", (s or {}).get("voice_reference") or {})] if s else []
    layers.append(("pack", b["pack"].get("voice_reference") or {}))
    res, src = {}, {}
    for k in VOICE_REFERENCE_KEYS:
        res[k], src[k] = next(((lay[k], name) for name, lay in layers if lay.get(k) is not None), (None, None))
    res["from"] = src
    return res


def reference_films(job=None, state=None, out=None):
    """{films, from}: the approved films a film of this job is set beside (CL-3, CL-4): the active story's
    reference_films when the story sets the key (an empty list is the story's own: none approved yet), else
    pack.json's, else []; from is "story <id>", "pack" or None. With no job, this run's brand and its default story."""
    b = run_brand() if job is None else brand_pack(job)
    s = _active_story(b, job, state, out)
    if s is not None and s.get("reference_films") is not None:
        return {"films": json.loads(json.dumps(s["reference_films"])), "from": f"story {s['id']}"}
    films = b["pack"].get("reference_films")
    return {"films": json.loads(json.dumps(films or [])), "from": "pack" if films is not None else None}


def story_stage(sid, brand=None):
    """The starter stage of the story `sid` (packs/<brand>/stories/<sid>/stage.js: how it lays out both cuts, on top of
    the stage kit), or None when the story ships none. The path passes the trust test."""
    b = brand or run_brand()
    if not sid or not KEBAB.match(str(sid)) or not os.path.isfile(os.path.join(brand_dir(b["name"]), "stories", sid, STORY_STAGE)):
        return None
    return _pack_path(b["name"], "stories", sid, STORY_STAGE)


def nearest_reference_film(job=None, state=None, out=None):
    """(the nearest reference film or None, why) for CL-4's side-by-side sheet: among reference_films() made on the
    active story (an entry naming no story counts for any), the one sharing the most of this film's feature modules
    (active_ids with a job, else every module the story lists), the earlier listed on a tie."""
    b = run_brand() if job is None else brand_pack(job)
    s = _active_story(b, job, state, out)
    refs = reference_films(job, state, out)
    sid = s["id"] if s else None
    fit = [f for f in refs["films"] if f.get("story") in (None, sid)]
    if not fit:
        where = f"the {sid} story" if sid else "the brand"
        return None, (f"no approved reference film for {where} yet ({refs['from'] or 'none listed'}): set the cut beside "
                      "the brief's reference study alone")
    mods = active_ids(job, state, out) if job is not None else listed_modules(b, s)
    best = max(fit, key=lambda f: (len(set(f.get("modules") or []) & mods), -fit.index(f)))
    shared = sorted(set(best.get("modules") or []) & mods)
    return best, (f"{best['name']} ({refs['from']}): " + (f"shares {', '.join(shared)}" if shared else
                                                          "shares no feature module; the first listed"))


def job_arg(ap):
    """Add --job to a step script's argument parser: the job file, so the script reads the job's rules (film_rules)."""
    ap.add_argument("--job", default=None, help="the job file: the rules are the job's (its active story and feature "
                                                "modules); without it the brand's default story's")


def read_job(path):
    """The job file at path, its brand selected (select_job); None for no path. Exits with the reason when it cannot be
    read or its brand does not load."""
    if not path:
        return None
    jf = os.path.abspath(path)
    try:
        job = json.loads(safe_io.read_text(jf, os.path.dirname(jf)))
        if not isinstance(job, dict):
            raise ValueError("not a JSON object")
        select_job(job)
    except (OSError, ValueError, PackError, safe_io.UnsafePath) as e:
        sys.exit(f"--job: {e}")
    return job


def film_inputs(film):
    """(state, output folder) for a film folder (<out>/videos/<film>): the output folder's state.json in an interactive
    run, {} in headless mode, which never reads it."""
    out = os.path.dirname(os.path.dirname(os.path.abspath(film)))
    state = {}
    sj = os.path.join(out, "state.json")
    if not headless() and os.path.isfile(sj):
        try:
            state = json.loads(safe_io.read_text(sj, out))
        except (OSError, ValueError, safe_io.UnsafePath):
            state = {}
    return (state if isinstance(state, dict) else {}), out


def film_rules(job, film):
    """rules() for a step script on a film folder: the job's (rules(job, ...)) with a job, else the default story's."""
    return rules() if job is None else rules(job, *film_inputs(film))


def display_forms(job=None):
    """The job's brand pack's caption display forms ("<word>=<Form>", pack.json display): [] when it has none."""
    b = run_brand() if job is None else brand_pack(job)
    return list(b["pack"].get("display") or [])


def written_joins(job=None):
    """The written joins of the job's brand pack (this run's brand with no job): [] when it has none."""
    b = run_brand() if job is None else brand_pack(job)
    return list(b["pack"].get("written_joins") or [])


def active(job, state, out):
    """The brand, the active story (story()), the item (item()), each feature module with whether it is active and
    why, and what the feature data says (feature_data), worked out afresh at each call from the skill tree, the job and the
    feature data."""
    b = load_brand(job)
    data, _, feats, pick = _feature_states(b, job, state, out)
    s = pick[0]
    return {"brand": {k: b["pack"]["brand"][k] for k in sorted(BRAND_KEYS)},
            "story": {"id": s["id"] if s else None, "reason": pick[1], "status": s["status"] if s else None},
            "item": item(job, state, b, out), "features": feats, "data": data}


def tap_kinds(job, state, out):
    """The tap kinds a film of this job may declare: pack.json's and those of its active feature modules."""
    return set(sounds(load_brand(job), active_ids(job, state, out))["taps"])


def story_tap_kinds(job, state, out):
    """The tap kinds of pack.json and of every feature module the job's active story lists, active or not: the kinds a
    film of this story can have."""
    b = load_brand(job)
    s = _pick_story(b, job, *_data_of(b, job, state, out))[0]
    return set(sounds(b, listed_modules(b, s))["taps"])


def template(job=None, state=None, out=None):
    """The script template, one '<id>: <line>' per beat in film order: the base template's lines (a pack with stories:
    the active story's beats) with the beats of the brand's pack.json and of each feature module active for the job,
    naming the job's item (render). With no job, this run's brand, its default story, the beats of every feature
    module that story lists and its default noun."""
    b = run_brand() if job is None else load_brand(job)
    s = (default_story(b) if job is None else _pick_story(b, job, *_data_of(b, job, state, out))[0]) if b.get("stories") else None
    on = None if job is None else active_ids(job, state, out)
    noun = default_noun(b, s)
    it = {"name": None, "noun": noun} if job is None else item(job, state, b, out)
    return "".join(f"{i}: {render(line, it, noun)}\n" for i, line, fid in _beat_order(b, s)
                   if fid is None or on is None or fid in on)


def write_views(job, state, out):
    """Writes <out>/pack.json (active()) plus <out>/script-template.txt (template()) for a person or agent to read. No
    gate reads either file back."""
    safe_io.write_bytes(os.path.join(out, "pack.json"), json.dumps(active(job, state, out), indent=1) + "\n", out)
    safe_io.write_bytes(os.path.join(out, "script-template.txt"), template(job, state, out), out)
