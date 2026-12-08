#!/usr/bin/env bash
# Regression test for the promo-video write guard (scripts/brief/write_guard.py
# and the four scripts that use it). Self-contained: builds throwaway projects in
# its own temp dir and deletes it on exit. Never touches a real project.
#
# Usage: bash tests/guard_test.sh [<scripts-dir>]   (default: this skill's scripts/brief/)
set -u
S="$(cd "${1:-$(dirname "$0")/../scripts/brief}" && pwd)"
unset PYTHONDONTWRITEBYTECODE  # the scripts must keep scripts/ free of __pycache__ themselves
T="$(mktemp -d "${TMPDIR:-/tmp}/pv-guard.XXXXXX")"
T="$(cd "$T" && pwd -P)"
trap 'rm -rf "${T:?}"' EXIT
PASS=0; FAIL=0; FAILED=()

ok()  { PASS=$((PASS+1)); echo "PASS  $1"; }
bad() { FAIL=$((FAIL+1)); FAILED+=("$1"); echo "FAIL  $1${2:+  ($2)}"; }
py()  { python3 "$S/$1" "${@:2}" >/dev/null 2>"$T/.err"; }
# snapshot of a project's files outside promo-brief/ (names + content hashes)
snap() { (cd "$1" && find . -path ./promo-brief -prune -o -print | LC_ALL=C sort | while read -r f; do
          if [ -f "$f" ] && [ ! -L "$f" ]; then echo "$f $(shasum "$f" | cut -c1-40)"; else echo "$f"; fi; done); }
# refuse NAME PROJECT CMD...: must exit non-zero and leave PROJECT (outside promo-brief/) unchanged
refuse() { local n="$1" p="$2"; shift 2; local b; b="$(snap "$p")"
  if py "$@"; then bad "$n" "exit 0, expected refusal"
  elif ! grep -qE "^refusing|^nothing written" "$T/.err"; then bad "$n" "failed for another reason: $(tail -1 "$T/.err")"
  elif [ "$b" != "$(snap "$p")" ]; then bad "$n" "project changed"
  else ok "$n"; fi; }
# allow NAME FILE CMD...: must exit 0 and create FILE
allow() { local n="$1" f="$2"; shift 2
  if ! py "$@"; then bad "$n" "refused"
  elif [ ! -e "$f" ]; then bad "$n" "missing $f"
  else ok "$n"; fi; }

mkproj() {  # a git project (a .git folder is all project_of needs) with a few files
  mkdir -p "$1/.git" "$1/src" "$1/docs"
  echo "source" > "$1/src/a.txt"; echo "# Deck" > "$1/docs/deck.md"
  printf '\x89PNG\r\n\x1a\n' > "$1/docs/logo.png"
}
plan() {  # plan FILE [extra-asset-src ...]
  python3 -c 'import json, sys
a = [{"src": "docs/logo.png", "name": "logo.png", "description": "logo"}] + [{"src": s, "description": "x"} for s in sys.argv[2:]]
json.dump({"title": "Acme", "description": "d", "colors": ["#112233"], "fonts": ["Inter"], "assets": a,
           "visible_text_from": "docs/deck.md"}, open(sys.argv[1], "w"))' "$@"
}

P="$T/Proj"; mkproj "$P"; PL="$T/plan.json"; plan "$PL"
N="$T/NoGit"; mkdir -p "$N/docs"; echo "notes" > "$N/docs/a.txt"

# Case-insensitive volume? (APFS default.) Only then do the case-variant paths name the project.
CI=0; [ -d "$T/proj" ] && CI=1
echo "scripts: $S"; echo "case-insensitive volume: $CI"; echo

echo "-- refuse cases"
if [ $CI = 1 ]; then
  refuse "case-variant: stage_capture --out proj/src"        "$P" stage_capture.py --plan "$PL" --root "$P" --out "$T/proj/src"
  refuse "case-variant: scan_sources --out PROJ/docs/scan.json" "$P" scan_sources.py "$P" --out "$T/PROJ/docs/scan.json"
  refuse "case-variant: extract_text --out-dir proj/docs/x"  "$P" extract_text.py "$P/docs/deck.md" --root "$P" --out-dir "$T/proj/docs/x"
else
  echo "SKIP  case-variant cases (case-sensitive volume)"
fi
PA="$T/plan-abs.json"; sed "s#\"docs/#\"$P/docs/#g" "$PL" > "$PA"  # absolute srcs, so only the guard can refuse
refuse "subdir root: stage_capture --root Proj/src --out Proj/docs/w" "$P" stage_capture.py --plan "$PA" --root "$P/src" --out "$P/docs/w"
refuse "subdir root: scan_sources Proj/src --out Proj/docs/scan-subdir.json" "$P" scan_sources.py "$P/src" --out "$P/docs/scan-subdir.json"
refuse "no-git nested promo-brief: scan_sources"  "$N" scan_sources.py "$N" --out "$N/docs/promo-brief/x/scan.json"
refuse "no-git nested promo-brief: extract_text"  "$N" extract_text.py "$N/docs/a.txt" --root "$N" --out-dir "$N/docs/promo-brief/x"
refuse "out == root: stage_capture --out Proj"    "$P" stage_capture.py --plan "$PL" --root "$P" --out "$P"
refuse "root-level file: scan_sources --out Proj/scan.json" "$P" scan_sources.py "$P" --out "$P/scan.json"
refuse "dotdot: stage_capture --out Proj/promo-brief/../src" "$P" stage_capture.py --plan "$PL" --root "$P" --out "$P/promo-brief/../src"
ln -s "$P" "$T/ProjLink"
refuse "symlinked root: --root ProjLink --out ProjLink/src" "$P" stage_capture.py --plan "$PL" --root "$T/ProjLink" --out "$T/ProjLink/src"

mkdir -p "$P/promo-brief/r"; ln -s "$P/src" "$P/promo-brief/r/capture"
refuse "inner symlink: promo-brief/r/capture -> Proj/src" "$P" stage_capture.py --plan "$PL" --root "$P" --out "$P/promo-brief/r"
ln -s "$P/src" "$P/promo-brief/lnk"
refuse "symlinked out folder: promo-brief/lnk -> Proj/src" "$P" stage_capture.py --plan "$PL" --root "$P" --out "$P/promo-brief/lnk"
mkdir -p "$P/promo-brief/s";ln -s "$P/src/a.txt" "$P/promo-brief/s/scan.json"
refuse "symlinked target file (--overwrite)" "$P" scan_sources.py "$P" --out "$P/promo-brief/s/scan.json" --overwrite
echo "elsewhere" > "$T/elsewhere.txt"; ln -s "$T/elsewhere.txt" "$P/promo-brief/s/out.json"
refuse "symlinked target file pointing outside (--overwrite)" "$P" scan_sources.py "$P" --out "$P/promo-brief/s/out.json" --overwrite
if [ "$(cat "$T/elsewhere.txt")" = "elsewhere" ]; then ok "symlink target outside left unchanged"; else bad "symlink target outside left unchanged"; fi
mkdir -p "$P/promo-brief/h"; ln "$P/src/a.txt" "$P/promo-brief/h/scan.json"
refuse "hardlinked target file (--overwrite)" "$P" scan_sources.py "$P" --out "$P/promo-brief/h/scan.json" --overwrite
P3="$T/Proj3"; mkproj "$P3"; ln -s "$P3/src" "$P3/promo-brief"
refuse "promo-brief itself a symlink into the project" "$P3" stage_capture.py --plan "$PL" --root "$P3" --out "$P3/promo-brief/x"

P2="$T/Proj2"; mkproj "$P2"; PM="$T/plan-missing.json"; plan "$PM" "docs/nope.png"
refuse "missing input: stage_capture" "$P2" stage_capture.py --plan "$PM" --root "$P2" --out "$P2/promo-brief/m"
if [ -e "$P2/promo-brief" ]; then bad "missing input writes nothing (not even promo-brief/.gitignore)" "$(cd "$P2" && find promo-brief | tr '\n' ' ')"
else ok "missing input writes nothing (not even promo-brief/.gitignore)"; fi

echo; echo "-- allow cases"
O="$P/promo-brief/ok"
allow "stage_capture into promo-brief/" "$O/capture/extracted/visible-text.txt" stage_capture.py --plan "$PL" --root "$P" --out "$O"
if grep -qx '\*' "$P/promo-brief/.gitignore" 2>/dev/null; then ok "promo-brief/.gitignore is '*'"; else bad "promo-brief/.gitignore is '*'"; fi
if py stage_capture.py --plan "$PL" --root "$P" --out "$O"; then bad "rerun without --overwrite refuses"; else ok "rerun without --overwrite refuses"; fi
allow "rerun with --overwrite" "$O/capture/assets/logo.png" stage_capture.py --plan "$PL" --root "$P" --out "$O" --overwrite
allow "scan_sources into promo-brief/" "$O/scan.json" scan_sources.py "$P" --out "$O/scan.json"
allow "extract_text into promo-brief/" "$O/sources/text/deck.md.txt" extract_text.py "$P/docs/deck.md" --root "$P" --out-dir "$O/sources/text"
allow "preview_media into promo-brief/" "$O/sources/previews" preview_media.py "$P/docs/logo.png" --root "$P" --out-dir "$O/sources/previews"
allow "scan_sources outside every project" "$T/outside/scan.json" scan_sources.py "$P" --out "$T/outside/scan.json"
if [ -e "$T/outside/.gitignore" ] || [ -e "$T/outside/promo-brief" ]; then bad "outside write adds no .gitignore"; else ok "outside write adds no .gitignore"; fi
allow "symlinked root: --out ProjLink/promo-brief/y" "$P/promo-brief/y/scan.json" scan_sources.py "$T/ProjLink" --out "$T/ProjLink/promo-brief/y/scan.json"
P4="$T/Proj4"; mkproj "$P4"; mkdir -p "$P4/promo-brief"; echo "keep-me" > "$P4/promo-brief/.gitignore"
allow "existing promo-brief/.gitignore" "$P4/promo-brief/z/scan.json" scan_sources.py "$P4" --out "$P4/promo-brief/z/scan.json"
if [ "$(cat "$P4/promo-brief/.gitignore")" = "keep-me" ]; then ok "existing .gitignore not clobbered"; else bad "existing .gitignore not clobbered"; fi
if [ $CI = 1 ]; then
  allow "case-variant: --out proj/promo-brief/cv" "$P/promo-brief/cv/scan.json" scan_sources.py "$P" --out "$T/proj/promo-brief/cv/scan.json"
  P5="$T/Proj5"; mkproj "$P5"
  allow "case-variant first write" "$P5/promo-brief/cv/scan.json" scan_sources.py "$P5" --out "$T/proj5/promo-brief/cv/scan.json"
  if [ -f "$P5/promo-brief/.gitignore" ]; then ok "case-variant first write adds .gitignore"; else bad "case-variant first write adds .gitignore"; fi
fi

echo; echo "-- related regressions"
mkdir -p "$P/videos/acme-promo/renders" "$P/videos/launch"
echo '{}' > "$P/videos/acme-promo/hyperframes.json"; : > "$P/videos/acme-promo/renders/video.mp4"; : > "$P/videos/launch/promo-2025.mp4"
py scan_sources.py "$P" --out "$T/v/scan.json"
if grep -q 'videos/launch/promo-2025.mp4' "$T/v/scan.json" 2>/dev/null; then ok "scan keeps an existing promo video under videos/"; else bad "scan keeps an existing promo video under videos/"; fi
if grep -q 'videos/acme-promo' "$T/v/scan.json" 2>/dev/null; then bad "scan skips a HyperFrames project (hyperframes.json)"; else ok "scan skips a HyperFrames project (hyperframes.json)"; fi
allow "stage_capture --prefix names assets" "$P/promo-brief/pf/capture/assets/proj-logo.png" stage_capture.py --plan "$PL" --root "$P" --out "$P/promo-brief/pf" --prefix proj-
if [ -d "$S/__pycache__" ]; then bad "no __pycache__ written into scripts/"; else ok "no __pycache__ written into scripts/"; fi

echo; echo "passed $PASS, failed $FAIL"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do echo "  failed: $f"; done
[ "$FAIL" = 0 ]
