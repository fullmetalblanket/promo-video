#!/usr/bin/env python3
"""Read-only inventory of everything in a project that explains the product.

Walks one or more roots once (the project plus any extra folders the operator
names) and prints JSON grouped the way a promo brief needs it:

  apps / routes / native_screens   - what the code ships and where users go
  feature_flags / client_configs   - toggles and per-client theming/config
  docs                             - readme, product/vision, roadmap, changelog,
                                     help/onboarding, other (with first heading)
  marketing                        - decks, one-pagers, case studies, site copy,
                                     store listings, existing videos
  design                           - brand guides, tokens, logos, icons, mockups,
                                     screenshots, illustrations, figma, lottie/rive
  colors / fonts                   - brand candidates (token/theme files first)
  physical_capabilities            - NFC, camera, AR... (a browser render cannot
                                     show these for real; useful for the shot list)

It never writes inside a scanned root's project except under its top-level
promo-brief/ (write_guard.py), skips HyperFrames video projects (a folder with
hyperframes.json, i.e. a promo build) but keeps other videos/,
never follows dependency/build/hidden/secret paths (native
ios/ and android/ apps are scanned; only their build output is skipped), and
never touches the network.

Usage: python3 scan_sources.py <root> [<extra-root> ...] [--out scan.json] [--max N] [--overwrite]
"""
import argparse
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import skill_env  # noqa: E402
skill_env.check("scan_sources.py")

sys.dont_write_bytecode = True  # keep the skill folder free of __pycache__
from write_guard import check_new, check_out_for, makedirs, prepare, write_file  # noqa: E402

SKIP_DIRS = {
    "node_modules", ".git", ".next", ".turbo", ".expo", "dist", "build", "out",
    "coverage", "vendor", "Pods", "DerivedData", "Carthage", "xcuserdata", ".gradle", "target", "__pycache__",
    ".venv", "venv", ".cache", "cache", "secrets", "credentials", ".vercel",
    "graphify-out", "hf-cache", "lib-cov", ".pnpm-store", "storybook-static",
    "promo-brief", "artifacts", "broadcast", "typechain-types",
}
SECRET_FILE = re.compile(r"(^\.env)|((^|\.)env$)|(\.(pem|key|p12|pfx|p8|jks|keystore|mobileprovision|crt|cert|gpg|asc)$)"
                         r"|rclone\.conf$|^id_(rsa|dsa|ecdsa|ed25519)(\.pub)?$|^\.?(netrc|pgpass|npmrc|pypirc)$", re.I)
SECRET_CONTENT = re.compile(rb'"private_key"|-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----')


def secret_content(path, cap=1024 * 1024):
    """True when the file's first MB holds a private key: a service-account style JSON key ("private_key") or a PEM /
    OpenSSH private key block, whatever the file is named."""
    try:
        with open(path, "rb") as fh:
            return bool(SECRET_CONTENT.search(fh.read(cap)))
    except OSError:
        return True
CODE_EXT = {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte", ".astro", ".py", ".rb", ".go", ".swift", ".kt", ".dart"}
STYLE_EXT = {".css", ".scss", ".sass", ".less"}
DOC_EXT = {".md", ".mdx", ".txt", ".rst", ".adoc"}
OFFICE_EXT = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".key", ".pages", ".odt", ".odp", ".rtf"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".avif", ".heic", ".tif", ".tiff", ".psd", ".ai", ".sketch"}
VID_EXT = {".mp4", ".mov", ".webm", ".m4v"}
FONT_EXT = {".ttf", ".otf", ".woff", ".woff2"}
MAX_TEXT_BYTES = 400_000

# --- classification by path/name keywords (lowercased relative path) ---------
DOC_KINDS = [  # first match wins; order = priority for the brief
    ("readme", re.compile(r"(^|/)readme(\.[a-z]+)?$")),
    ("product", re.compile(r"(?<![a-z])(?:vision|requirement|prd\b|prd[-_.]|product[-_ ]?(spec|brief|overview)|overview|positioning|value[-_ ]?prop|persona|strategy|concept|one[-_ ]?pager|brief|pitch|faq)")),
    ("roadmap", re.compile(r"roadmap|phasing|milestone|release[-_ ]?plan|future|backlog|v\d[-_.]|version[-_ ]?\d|next[-_ ]?steps|ideas?/")),
    ("changelog", re.compile(r"changelog|change[-_ ]?log|release[-_ ]?notes|releases?/|history\.md|whats[-_ ]?new")),
    ("help", re.compile(r"help|onboard|guide|tutorial|getting[-_ ]?started|how[-_ ]?to|manual|user[-_ ]?docs|support")),
]
MARKETING_KINDS = [
    ("deck", re.compile(r"deck|pitch|presentation|slides|keynote|investor|\.pptx?$|\.key$")),
    ("case-study", re.compile(r"case[-_ ]?stud|testimonial|customer[-_ ]?stor|success[-_ ]?stor")),
    ("one-pager", re.compile(r"one[-_ ]?pager|sell[-_ ]?sheet|brochure|flyer|datasheet|fact[-_ ]?sheet")),
    ("store-listing", re.compile(r"fastlane/metadata|app[-_ ]?store|play[-_ ]?store|store[-_ ]?listing|listing\.")),
    ("site-copy", re.compile(r"marketing/|landing|website/|site[-_ ]?copy|homepage|copy\.(md|json|ya?ml)$|messaging")),
    ("promo-video", re.compile(r"promo|trailer|teaser|sizzle|launch[-_ ]?video|demo[-_ ]?video|explainer")),
]
DESIGN_KINDS = [
    ("brand-guide", re.compile(r"brand[-_ ]?(guide|book|guidelines)|style[-_ ]?guide|design[-_ ]?system")),
    ("logo", re.compile(r"logo|wordmark|brandmark|lockup|favicon|app[-_ ]?icon|appicon|monogram")),
    ("figma", re.compile(r"figma|\.fig$|\.sketch$|\.xd$")),
    ("mockup", re.compile(r"mock[-_ ]?up|wireframe|design[s]?/|comp[s]?/|concept|prototype|ui[-_ ]?screens|screens?/|ideas?/")),
    ("screenshot", re.compile(r"screenshot|screen[-_ ]?shot|screen[-_ ]?cap|capture|simulator")),
    ("icon", re.compile(r"icons?/|[-_]icon|^icon|glyph")),
    ("illustration", re.compile(r"illustration|hero|banner|background|artwork|poster|card|cover|og[-_]?image|social")),
]
TOKEN_FILE = re.compile(r"(^|/)(tokens?|design[-_]?tokens|theme|themes|tailwind\.config|globals|variables|colors?|palette|brand)([.-][\w-]+)?\.(json|js|ts|mjs|cjs|css|scss|ya?ml)$", re.I)
TEST_FILE = re.compile(r"\.(test|spec|stories)\.|__tests__/|(^|/)tests?/|e2e/|fixtures?/|mocks?/")
TICKET_DIR = re.compile(r"(^|/)[A-Za-z]{2,8}-\d+[^/]*/")
CFG_NAME = re.compile(r"(config|theme|preset|brand|tenant|client|skin)", re.I)
METHODS = {"has", "get", "set", "some", "filter", "map", "find", "add", "length", "size", "includes", "append",
           "forEach", "keys", "values", "entries", "push", "out", "delete", "clear", "reduce", "join", "concat"}
TOKEN_PATH = re.compile(r"(token|theme|brand|color|palette|tailwind|globals|variables|design)", re.I)
CLIENT_CFG = re.compile(r"(^|/)(themes?|tenants?|clients?|brands?|white[-_]?label|skins?|customers?|demos?|presets?|partners?)(/|[-_.][\w.-]*\.(json|ya?ml|ts|js)$)", re.I)

HEX = re.compile(r"(?<![\w&])#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})(?![0-9a-fA-F\w])")
CSS_VAR = re.compile(r"(--[\w-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\b")
KEYED_HEX = re.compile(r"[\"']?([A-Za-z][\w-]{1,40})[\"']?\s*:\s*[\"'](#[0-9a-fA-F]{6})[\"']")
FONT_FAMILY = re.compile(r"font-?family\s*:\s*([^;}\n]+)", re.I)
NEXT_FONT = re.compile(r"import\s*\{([^}]+)\}\s*from\s*[\"']next/font/google[\"']")
EXPO_FONT = re.compile(r"[\"']([A-Z][\w-]+)[\"']\s*:\s*require\([\"'][^\"']+\.(?:ttf|otf)[\"']\)")
GENERIC_FONTS = {"inherit", "sans-serif", "serif", "monospace", "system-ui", "-apple-system",
                 "blinkmacsystemfont", "ui-sans-serif", "ui-monospace", "ui-serif", "initial",
                 "var", "arial", "helvetica", "segoe ui", "roboto", "helvetica neue", "cursive",
                 "apple color emoji", "segoe ui emoji", "noto color emoji", "menlo", "monaco",
                 "consolas", "courier new", "unset", "times new roman"}
FLAG_PATTERNS = [
    re.compile(r"\b(?:isFeatureEnabled|featureEnabled|isEnabled|useFeature(?:Flag)?|useFlag|getFlag|flagEnabled|hasFeature)\(\s*[\"'`]([\w.:-]{2,60})[\"'`]"),
    re.compile(r"(?:process\.env\.|import\.meta\.env\.)(?:NEXT_PUBLIC_|EXPO_PUBLIC_|VITE_)?((?:FEATURE|FF|FLAG|ENABLE|DISABLE)_[A-Z0-9_]{2,60})"),
    re.compile(r"\b(?:features|flags|featureFlags|feature_flags|toggles)\s*(?:\.|\[\s*[\"'])([a-zA-Z][a-zA-Z0-9_]{3,60})(?![\w]*\s*\()"),
]
SCREEN_RX = re.compile(r"<\w+\.Screen\s+[^>]*name=[\"']([\w-]+)[\"']")
NATIVE_SCREEN_RX = re.compile(  # SwiftUI views, Android activities/fragments, Compose screens
    r"struct\s+(\w+(?:Screen|View|Page))\s*:\s*View\b|class\s+(\w+)\s*:\s*\w*(?:Activity|Fragment)\b"
    r"|@Composable\s+fun\s+(\w+Screen)\b")

# Native or physical capabilities that a headless-Chrome render cannot show for real.
CAPABILITIES = {
    "nfc": re.compile(r"react-native-nfc-manager|NfcManager|CoreNFC|NFCTagReader|ntag|nfc-pcsc", re.I),
    "camera": re.compile(r"expo-camera|react-native-vision-camera|getUserMedia|AVCaptureSession|CameraView", re.I),
    "ar": re.compile(r"mind-?ar|\.mind\b|ARKit|ViroReact|aframe|model-viewer|8thwall|WebXR", re.I),
    "video-capture": re.compile(r"recordAsync|MediaRecorder|startRecording", re.I),
    "bluetooth": re.compile(r"react-native-ble|BleManager|navigator\.bluetooth", re.I),
    "location-maps": re.compile(r"expo-location|react-native-maps|mapbox|leaflet|google\.maps|@vis\.gl/react-google-maps", re.I),
    "payments": re.compile(r"@stripe/|stripe\.|apple-?pay|google-?pay", re.I),
    "blockchain": re.compile(r"\bviem\b|\bethers\b|wagmi|EIP-?712|@coinbase/|walletconnect", re.I),
    "push-notifications": re.compile(r"expo-notifications|firebase/messaging|PushNotification", re.I),
    "audio": re.compile(r"expo-av|new Audio\(|howler|tone\.js", re.I),
}


def is_vendored(dirpath, d):
    """A nested git checkout or submodule (contracts/lib/openzeppelin...) is not product material,
    and a HyperFrames project (hyperframes.json, e.g. videos/<name>/ from a promo build) is video build output."""
    return any(os.path.exists(os.path.join(dirpath, d, m)) for m in (".git", "hyperframes.json"))


def walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not d.startswith(".") and not is_vendored(dirpath, d)]
        for f in filenames:
            if f.startswith(".") or SECRET_FILE.search(f):
                continue
            yield os.path.join(dirpath, f)


def read_text(p):
    try:
        if os.path.getsize(p) > MAX_TEXT_BYTES:
            return None
        with open(p, encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return None


def first_heading(txt):
    """A file's first heading, as quoted data: it comes from the scanned file, so it is wrapped in the same
    UNTRUSTED markers as material text (marker runs inside it broken) and is never read as an instruction."""
    for line in txt.splitlines()[:60]:
        s = line.strip()
        h = s.lstrip("#").strip() if s.startswith("#") else (s[6:].strip().strip("'\"") if s.startswith("title:") else None)
        if h is not None:
            h = h[:120].replace("<<<", "< < <").replace(">>>", "> > >")
            return f"<<<UNTRUSTED DATA: first heading of the file>>> {h} <<<END UNTRUSTED DATA>>>"
    return None


def norm_hex(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h.upper()[:6]


def platform_of(pkg):
    deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
    if "expo" in deps or "react-native" in deps:
        return "native-mobile"
    if "electron" in deps:
        return "desktop-electron"
    for k, v in (("next", "web-next"), ("vite", "web-vite"), ("astro", "web-astro"),
                 ("@sveltejs/kit", "web-svelte"), ("nuxt", "web-nuxt"), ("vue", "web-vue"),
                 ("react-scripts", "web-cra"), ("react", "web-react")):
        if k in deps:
            return v
    if any(k in deps for k in ("express", "fastify", "hono", "@nestjs/core", "koa")):
        return "backend"
    return "library-or-other"


NEXT_RESERVED = re.compile(r"(^|/)(layout|error|global-error|loading|not-found|template|route|default|head|providers?|actions?|client-layout)\.[jt]sx?$|(^|/)(_|\+)|components?/|/api/|^api/|(^|/)lib/|hooks?/|utils?/")


def route_of(r):
    """Return (app-dir, route) for Next app-router, pages-router or expo-router files."""
    m = re.search(r"(?:^|/)(?:src/)?app/((?:.*/)?)page\.(?:tsx|ts|jsx|js|mdx)$", r)
    if m:
        seg = "/" + re.sub(r"\([^)]*\)/?", "", m.group(1)).strip("/")
        return (r.split("app/")[0].rstrip("/") or "."), seg.rstrip("/") or "/"
    m = re.search(r"(?:^|/)(?:src/)?pages/(.*)\.(?:tsx|jsx|js)$", r)
    if m and not re.search(r"(^|/)_|(^|/)api/", m.group(1)):
        seg = "/" + re.sub(r"/?index$", "", m.group(1))
        return (r.split("pages/")[0].rstrip("/") or "."), seg
    m = re.search(r"(?:^|/)(?:src/)?app/(.*)\.(?:tsx|jsx)$", r)  # expo-router screens
    if (m and not NEXT_RESERVED.search(m.group(1) + ".tsx") and not m.group(1).endswith("page")
            and re.match(r"[a-z0-9\[(]", os.path.basename(m.group(1)) or "i")):
        seg = "/" + re.sub(r"\([^)]*\)/?", "", re.sub(r"/?index$", "", m.group(1))).strip("/")
        return (r.split("app/")[0].rstrip("/") or "."), (seg.rstrip("/") or "/") + " (screen)"
    return None


def classify(kinds, low):
    for name, rx in kinds:
        if rx.search(low):
            return name
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--out")
    ap.add_argument("--overwrite", action="store_true", help="replace an existing --out file")
    ap.add_argument("--max", type=int, default=40, help="cap per list")
    ap.add_argument("--job", help="the job file: --out inside its output_dir is accepted even inside the project")
    a = ap.parse_args()
    roots = [os.path.abspath(r) for r in a.roots]
    for r in roots:
        if not os.path.isdir(r):
            sys.exit(f"not a directory: {r}")
    if a.out:  # fail fast, before the walk
        out_path, gitignores = check_out_for(a.out, roots, a.job, is_file=True)
        out_base = os.path.dirname(out_path)
        check_new([out_path], a.overwrite, out_base)

    apps, routes, screens = [], defaultdict(set), defaultdict(set)
    flags, flag_files = Counter(), defaultdict(set)
    client_cfg = []
    docs, marketing, design = defaultdict(list), defaultdict(list), defaultdict(list)
    office = []
    color_count, color_files, color_names, token_colors = Counter(), defaultdict(set), defaultdict(set), Counter()
    fonts, font_files, token_files = Counter(), [], []
    caps = defaultdict(set)
    asset_dirs = Counter()

    multi = len(roots) > 1
    for root in roots:
        label = os.path.basename(root) if multi else ""
        for p in walk(root):
            r = os.path.relpath(p, root).replace(os.sep, "/")
            shown = f"{label}:{r}" if multi else r
            low = r.lower()
            ext = os.path.splitext(p)[1].lower()
            base = os.path.basename(p)
            try:
                st = os.stat(p)
            except OSError:
                continue
            entry = {"path": shown, "kb": round(st.st_size / 1024, 1),
                     "modified": time.strftime("%Y-%m-%d", time.localtime(st.st_mtime))}

            if base == "package.json":
                try:
                    pkg = json.load(open(p, encoding="utf-8"))
                except Exception:
                    pkg = None
                if isinstance(pkg, dict):
                    sc = pkg.get("scripts") or {}
                    apps.append({"dir": (label + ":" if multi else "") + (os.path.dirname(r) or "."),
                                 "name": pkg.get("name"), "description": pkg.get("description"),
                                 "platform": platform_of(pkg), "dev": sc.get("dev") or sc.get("start")})
                continue

            is_test = bool(TEST_FILE.search(low))
            if (not is_test and CLIENT_CFG.search(low) and len(client_cfg) < a.max * 3
                    and (ext in {".json", ".yaml", ".yml"} or (ext in {".ts", ".js", ".mjs"} and CFG_NAME.search(base)))):
                client_cfg.append(shown)
            if TOKEN_FILE.search(r) and ext not in IMG_EXT and not is_test:
                token_files.append(shown)
            if ext in IMG_EXT or ext in VID_EXT or ext == ".svg":
                asset_dirs[(label + ":" if multi else "") + (os.path.dirname(r) or ".")] += 1

            # ---- docs / marketing / office files ----
            if ext in DOC_EXT or ext in OFFICE_EXT:
                if is_test:
                    continue
                mk = classify(MARKETING_KINDS, low)
                txt = read_text(p) if ext in DOC_EXT else None
                if txt is not None:
                    entry["title"] = first_heading(txt)
                if ext in OFFICE_EXT:
                    office.append(shown)
                if mk:
                    marketing[mk].append(entry)
                else:
                    dk = "design-doc" if classify(DESIGN_KINDS[:1], low) else classify(DOC_KINDS, low)
                    if dk == "design-doc":
                        design["brand-guide"].append(entry)
                    elif dk:
                        docs[dk].append(entry)
                    elif ext in OFFICE_EXT or low.startswith("docs/") or "/docs/" in low:
                        docs["other"].append(entry)
                continue

            # ---- visual assets ----
            if ext in FONT_EXT:
                font_files.append(shown)
                continue
            if ext in VID_EXT:
                (marketing["promo-video"] if classify(MARKETING_KINDS[-1:], low) else design["video"]).append(entry)
                continue
            if ext in IMG_EXT or ext == ".svg" or ext in {".lottie", ".riv", ".fig", ".xd"}:
                kind = classify(DESIGN_KINDS, low)
                if ext in {".lottie", ".riv"}:
                    kind = "lottie-rive"
                design[kind or ("svg" if ext == ".svg" else "image")].append(entry)
                continue

            if ext not in CODE_EXT and ext not in STYLE_EXT and ext != ".json":
                continue
            txt = read_text(p)
            if txt is None:
                continue
            if ext == ".json":
                head = txt[:4000]
                if '"layers"' in head and '"fr"' in head:
                    design["lottie-rive"].append(entry)
                    continue
                if not TOKEN_FILE.search(r):
                    continue  # lockfiles and data are noise for colors

            rt = None if is_test else route_of(r)
            if rt:
                routes[((label + ":") if multi else "") + rt[0]].add(rt[1])

            is_token = bool(TOKEN_PATH.search(r))
            for m in HEX.finditer(txt):
                h = norm_hex(m.group(0))
                color_count[h] += 1
                if len(color_files[h]) < 4:
                    color_files[h].add(shown)
                if is_token:
                    token_colors[h] += 1
            for m in CSS_VAR.finditer(txt):
                h = norm_hex(m.group(2))
                if len(color_names[h]) < 4:
                    color_names[h].add(m.group(1))
            if is_token:
                for m in KEYED_HEX.finditer(txt):
                    h = norm_hex(m.group(2))
                    if len(color_names[h]) < 4:
                        color_names[h].add(m.group(1))
            for m in FONT_FAMILY.finditer(txt):
                for fam in m.group(1).split(","):
                    f = fam.strip().strip("'\"").strip()
                    if (f and not f.startswith("var(") and f.lower() not in GENERIC_FONTS and len(f) < 40
                            and re.fullmatch(r"[A-Za-z][0-9A-Za-z ]+", f) and not re.fullmatch(r"[0-9A-Z_]+|string|quot", f)):
                        fonts[f] += 1
            for m in NEXT_FONT.finditer(txt):
                for name in m.group(1).split(","):
                    n = name.split(" as ")[0].strip()
                    if n:
                        fonts[n.replace("_", " ") + " (next/font)"] += 1
            for m in EXPO_FONT.finditer(txt):
                fonts[m.group(1) + " (expo-font)"] += 1

            if ext in CODE_EXT:
                top = (label + ":" if multi else "") + r.split("/")[0]
                if not is_test:
                    for cap, rx in CAPABILITIES.items():
                        if len(caps.get((cap, top), ())) < 3 and rx.search(txt):
                            caps[(cap, top)].add(shown)
                    for rx in FLAG_PATTERNS:
                        for m in rx.finditer(txt):
                            if m.group(1) in METHODS:
                                continue
                            flags[m.group(1)] += 1
                            if len(flag_files[m.group(1)]) < 3:
                                flag_files[m.group(1)].add(shown)
                for m in SCREEN_RX.finditer(txt):
                    screens[top].add(m.group(1))
                if ext in {".swift", ".kt"} and not is_test:
                    for m in NATIVE_SCREEN_RX.finditer(txt):
                        screens[top].add(next(g for g in m.groups() if g))

    def cap_list(items, rx=None):
        # name matches first, then shallow non-ticket paths (product docs live near the top; ticket plans
        # are deep), then newest
        items = sorted(items, key=lambda e: e["modified"], reverse=True)
        items.sort(key=lambda e: (bool(TICKET_DIR.search(e["path"])),
                                  not (rx and rx.search(os.path.basename(e["path"]).lower())),
                                  e["path"].count("/")))
        return items[: a.max]

    palette = sorted(color_count, key=lambda h: (-token_colors[h], -color_count[h]))
    out = {
        "roots": roots,
        "apps": sorted(apps, key=lambda x: x["dir"]),
        "routes": {k: sorted(v)[: a.max] for k, v in sorted(routes.items())},
        "native_screens": {k: sorted(v)[: a.max] for k, v in sorted(screens.items())},
        "feature_flags": [{"flag": f, "uses": c, "files": sorted(flag_files[f])} for f, c in flags.most_common(a.max)],
        "client_configs": sorted(client_cfg)[: a.max * 2],
        "docs": {k: cap_list(v, dict(DOC_KINDS).get(k)) for k, v in docs.items()},
        "doc_counts": {k: len(v) for k, v in docs.items()},
        "marketing": {k: cap_list(v, dict(MARKETING_KINDS).get(k)) for k, v in marketing.items()},
        "design": {k: cap_list(v, dict(DESIGN_KINDS).get(k)) for k, v in design.items()},
        "design_counts": {k: len(v) for k, v in design.items()},
        "asset_folders": [{"dir": d, "files": n} for d, n in asset_dirs.most_common(a.max)],
        "office_files": sorted(office)[: a.max * 2],
        "token_files": sorted(token_files)[: a.max],
        "colors": [{"hex": h, "count": color_count[h], "in_token_files": token_colors[h],
                    "names": sorted(color_names[h]), "files": sorted(color_files[h])}
                   for h in palette[: a.max]],
        "fonts": [{"family": f, "count": c} for f, c in fonts.most_common(a.max)],
        "font_files": sorted(font_files)[: a.max],
        "physical_capabilities": [{"capability": c, "area": ar, "evidence": sorted(fs)}
                                  for (c, ar), fs in sorted(caps.items())],
        "notes": ("Skipped dependency/build/hidden/vendored dirs, tests, secrets and .env files. Lists are capped "
                  "(see *_counts for totals); docs are ranked shallow and non-ticket paths first, then newest. "
                  "Classification is by path keywords only: open files before relying on a label."),
    }
    data = json.dumps(out, indent=1)
    if a.out:
        prepare(gitignores)
        makedirs(out_base, out_base)
        write_file(out_path, data, out_base, a.overwrite)
        print(f"wrote {out_path} ({len(data)//1024} KB)")
    else:
        print(data)


if __name__ == "__main__":
    main()
