#!/usr/bin/env bash
# encode-web.sh - web-delivery encodes of one promo film.
#
# Usage (ENCODE_ROOT is required: the folder that receives <slug>/ and .tmp/):
#   ENCODE_ROOT=<dir> bash encode-web.sh <input> <slug> <horizontal|vertical> [poster_seconds]
#   ENCODE_ROOT=<dir> bash encode-web.sh --poster-candidates <input> <slug>
#
# <input> may be relative; it is resolved to an absolute path before use (verify-web.py
# needs the absolute path to write manifest.json).
#
# The first form writes <root>/<slug>/ (root = ENCODE_ROOT):
#   <slug>-1080.mp4, <slug>-720.mp4   progressive H.264 + AAC fallbacks (faststart)
#   hls/master.m3u8, hls/v1080|v720|v480/, hls/audio/   fMP4 HLS ladder, one shared audio rendition
#   <slug>-poster.jpg, <slug>-poster.webp
#   manifest.json                     written by scripts/verify-web.py, which also runs
#                                     every correctness and quality check (VMAF included)
# The second form only writes contact sheets to <root>/.tmp/<slug>-candidates/ so a
# poster timestamp can be picked by eye before the real run.
#
# Each video rung is encoded once; the progressive file and the HLS rendition of the
# same height are stream copies of that one encode (identical video bitstream).
#
# Optional environment overrides (defaults in brackets):
#   POSTER_TS            poster timestamp in seconds, same as the 4th argument [25% of duration]
#   PRESET               x264 preset [slow]
#   CRF_1080 CRF_720 CRF_480             [18 17 19]
#   MAXRATE_1080 MAXRATE_720 MAXRATE_480 kbit/s VBV peak cap [5000 2800 1200]
#   BUFSIZE_1080 BUFSIZE_720 BUFSIZE_480 kbit/s VBV buffer [1.5 x maxrate]
#   AUDIO_KBPS           [160]
#   KEEP_TMP=1           keep <root>/.tmp/<slug>/ (VMAF logs and so on)
#
# All temp files go to <root>/.tmp/<slug>/ on the same drive as the outputs. Nothing is
# written to the internal disk. Re-running overwrites this script's own outputs.

set -euo pipefail

# the base's own variables, as scripts/skill_env.py lists them: an unknown one, or PROMOSKILL_HEADLESS set to anything
# but 1, is refused before anything else runs
for name in $(compgen -e); do
  case "$name" in
    PROMOSKILL_HEADLESS | PROMOSKILL_TEST_HEARD | PROMOSKILL_VERSION | PROMOSKILL_TEST_NO_VMAF | PROMOSKILL_VENV_DIR \
      | PROMOSKILL_TEST_SITE | PROMOSKILL_TRACE_NO_SANDBOX | PROMOSKILL_TEST_PYTHON) ;;
    PROMOSKILL_*) echo "encode-web.sh: unknown PROMOSKILL_* variable(s) $name: that prefix is the skill's own" >&2; exit 2 ;;
  esac
done
if [ -n "${PROMOSKILL_HEADLESS+set}" ] && [ "$PROMOSKILL_HEADLESS" != "1" ]; then
  echo "encode-web.sh: PROMOSKILL_HEADLESS must be 1 or unset" >&2
  exit 2
fi

FFMPEG="${FFMPEG:-/opt/homebrew/bin/ffmpeg}"
FFPROBE="${FFPROBE:-/opt/homebrew/bin/ffprobe}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="${ENCODE_ROOT:?set ENCODE_ROOT to the folder that receives <slug>/}"
abspath() { (cd "$(dirname "$1")" && printf "%s/%s\n" "$(pwd -P)" "$(basename "$1")"); }

die() { echo "encode-web: ERROR: $*" >&2; exit 1; }
log() { echo "encode-web: $*" >&2; }

command -v "$FFMPEG" >/dev/null || die "ffmpeg not found at $FFMPEG"
command -v "$FFPROBE" >/dev/null || die "ffprobe not found at $FFPROBE"
command -v python3 >/dev/null || die "python3 not found"

probe() { "$FFPROBE" -v error "$@"; }

# ---------------------------------------------------------------- poster candidates mode
if [ "${1:-}" = "--poster-candidates" ]; then
  [ $# -eq 3 ] || die "usage: encode-web.sh --poster-candidates <input> <slug>"
  IN="$2"; SLUG="$3"
  [ -f "$IN" ] || die "input not found: $IN"
  IN="$(abspath "$IN")"
  CAND="$ROOT/.tmp/${SLUG}-candidates"
  mkdir -p "$CAND"
  export TMPDIR="$ROOT/.tmp"
  # One frame every 2.5s, 6 per sheet. Frame n (0-based, across sheets) is at n * 2.5s.
  "$FFMPEG" -hide_banner -v error -y -i "$IN" -vf "fps=2/5,scale=-2:400,tile=6x1" "$CAND/sheet-%02d.jpg"
  log "contact sheets (frame n is at n * 2.5s, 6 frames per sheet): $CAND"
  ls -la "$CAND" >&2
  exit 0
fi

# ---------------------------------------------------------------- arguments
[ $# -ge 3 ] && [ $# -le 4 ] || die "usage: encode-web.sh <input> <slug> <horizontal|vertical> [poster_seconds]"
IN="$1"; SLUG="$2"; ORIENT="$3"
[ -f "$IN" ] || die "input not found: $IN"
IN="$(abspath "$IN")"
[[ "$SLUG" =~ ^[0-9a-z][0-9a-z-]*$ ]] || die "slug is not kebab-case (lowercase letters and digits, hyphens between): $SLUG"
case "$ORIENT" in
  horizontal) WIDTHS=(1920 1280 854); HEIGHTS=(1080 720 480) ;;
  vertical)   WIDTHS=(1080 720 480);  HEIGHTS=(1920 1280 854) ;;
  *) die "orientation must be horizontal or vertical, got: $ORIENT" ;;
esac
NAMES=(1080 720 480)

OUT="$ROOT/$SLUG"
TMP="$ROOT/.tmp/$SLUG"
mkdir -p "$OUT" "$TMP"
export TMPDIR="$TMP"

# ---------------------------------------------------------------- probe the source
SRC_FPS="$(probe -select_streams v:0 -show_entries stream=r_frame_rate -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
[ -n "$SRC_FPS" ] || die "source has no video stream"
SRC_W="$(probe -select_streams v:0 -show_entries stream=width -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
SRC_H="$(probe -select_streams v:0 -show_entries stream=height -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
SRC_VDUR="$(probe -select_streams v:0 -show_entries stream=duration -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
SRC_FDUR="$(probe -show_entries format=duration -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
case "$SRC_VDUR" in ""|N/A) SRC_VDUR="$SRC_FDUR" ;; esac
SRC_ACODEC="$(probe -select_streams a:0 -show_entries stream=codec_name -of csv=p=0 "$IN" | head -1 | tr -d ', ')"
if [ -n "$SRC_ACODEC" ]; then HAS_AUDIO=1; else HAS_AUDIO=0; fi

# Keyframe every 2s exactly: GOP = 2 x real frame rate. Refuse rates where that is not a
# whole number of frames (for example 29.97) instead of drifting off the 2s grid silently.
read -r GOP FPS_DEC HIGH_FPS <<EOF
$(python3 -I - "$SRC_FPS" <<'PY'
import sys
from fractions import Fraction
f = Fraction(sys.argv[1])
g = f * 2
if g.denominator != 1:
    sys.exit("frame rate %s does not give a whole number of frames in 2s" % sys.argv[1])
print(int(g), "%.3f" % float(f), 1 if f > 30 else 0)
PY
)
EOF
[ -n "${GOP:-}" ] || die "could not derive the GOP size from frame rate $SRC_FPS"

# The ladder assumes a 16:9 (or 9:16) source for the chosen orientation.
python3 -I - "$SRC_W" "$SRC_H" "${WIDTHS[0]}" "${HEIGHTS[0]}" <<'PY' || die "source aspect ratio does not match the orientation"
import sys
w, h, tw, th = map(int, sys.argv[1:5])
sys.exit(0 if abs(w / h - tw / th) < 0.01 else 1)
PY

POSTER_TS="${4:-${POSTER_TS:-}}"
if [ -z "$POSTER_TS" ]; then
  POSTER_TS="$(python3 -I -c "import sys; print('%.3f' % (float(sys.argv[1]) * 0.25))" "$SRC_VDUR")"
fi

PRESET="${PRESET:-slow}"
AUDIO_KBPS="${AUDIO_KBPS:-160}"
CRFS=("${CRF_1080:-18}" "${CRF_720:-17}" "${CRF_480:-19}")
MAXRATES=("${MAXRATE_1080:-5000}" "${MAXRATE_720:-2800}" "${MAXRATE_480:-1200}")
BUFSIZES=("${BUFSIZE_1080:-$(( MAXRATES[0] * 3 / 2 ))}" "${BUFSIZE_720:-$(( MAXRATES[1] * 3 / 2 ))}" "${BUFSIZE_480:-$(( MAXRATES[2] * 3 / 2 ))}")
# H.264 level and reference-frame count per rung, chosen so the declared level is true
# (the DPB limit of each level caps how many reference frames a decoder must hold).
if [ "$HIGH_FPS" = 1 ]; then LEVELS=(4.2 3.2 3.1); else LEVELS=(4.0 3.1 3.1); fi
REFS=(4 5 5)

log "source ${SRC_W}x${SRC_H} fps=$SRC_FPS duration=${SRC_VDUR}s audio=$HAS_AUDIO -> GOP $GOP frames, poster at ${POSTER_TS}s"

# ---------------------------------------------------------------- clean this script's own outputs
rm -rf "${OUT:?}/hls"
rm -f "${OUT:?}/${SLUG:?}-1080.mp4" "${OUT:?}/${SLUG:?}-720.mp4" \
      "${OUT:?}/${SLUG:?}-poster.jpg" "${OUT:?}/${SLUG:?}-poster.webp" "${OUT:?}/manifest.json"
mkdir -p "$OUT/hls"

# ---------------------------------------------------------------- video rungs (one encode each)
for i in 0 1 2; do
  n="${NAMES[$i]}"
  log "video rung $n: ${WIDTHS[$i]}x${HEIGHTS[$i]} crf=${CRFS[$i]} maxrate=${MAXRATES[$i]}k bufsize=${BUFSIZES[$i]}k preset=$PRESET level=${LEVELS[$i]} refs=${REFS[$i]}"
  "$FFMPEG" -hide_banner -v error -stats -y -i "$IN" -map 0:v:0 -an -sn -dn \
    -vf "scale=${WIDTHS[$i]}:${HEIGHTS[$i]}:flags=lanczos,setsar=1,format=yuv420p" \
    -fps_mode cfr -r "$SRC_FPS" \
    -c:v libx264 -profile:v high -level:v "${LEVELS[$i]}" -preset "$PRESET" \
    -crf "${CRFS[$i]}" -maxrate "${MAXRATES[$i]}k" -bufsize "${BUFSIZES[$i]}k" \
    -g "$GOP" -keyint_min "$GOP" -sc_threshold 0 -flags +cgop -refs "${REFS[$i]}" \
    -x264-params "open-gop=0:force-cfr=1" \
    -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv \
    -map_metadata -1 -map_chapters -1 \
    "$TMP/v$n.mp4"
done

# Exact video duration of the encode: the audio is padded or trimmed to it.
VDUR="$(probe -select_streams v:0 -show_entries stream=duration -of csv=p=0 "$TMP/v1080.mp4" | head -1 | tr -d ', ')"

# ---------------------------------------------------------------- audio (one encode, shared)
if [ "$HAS_AUDIO" = 1 ]; then
  log "audio: AAC-LC ${AUDIO_KBPS}k 48 kHz stereo from the source audio"
  "$FFMPEG" -hide_banner -v error -y -i "$IN" -map 0:a:0 -vn -sn -dn \
    -af "aresample=48000,apad" -t "$VDUR" \
    -c:a aac -b:a "${AUDIO_KBPS}k" -ar 48000 -ac 2 -map_metadata -1 -map_chapters -1 "$TMP/a.m4a"
else
  log "audio: source has no audio stream, generating silent AAC so the ladder shape is constant"
  "$FFMPEG" -hide_banner -v error -y -f lavfi -i "anullsrc=r=48000:cl=stereo" -t "$VDUR" \
    -c:a aac -b:a "${AUDIO_KBPS}k" -ar 48000 -ac 2 "$TMP/a.m4a"
fi

# ---------------------------------------------------------------- progressive fallbacks
for n in 1080 720; do
  log "progressive $SLUG-$n.mp4"
  "$FFMPEG" -hide_banner -v error -y -i "$TMP/v$n.mp4" -i "$TMP/a.m4a" -map 0:v:0 -map 1:a:0 \
    -c copy -movflags +faststart -map_metadata -1 "$OUT/$SLUG-$n.mp4"
done

# ---------------------------------------------------------------- HLS (fMP4, one mux for all renditions)
# All four renditions go through ONE hls muxer run so they share one timestamp shift
# (B-frame reordering makes the first video DTS negative; muxing audio separately would
# move audio and video by different amounts and skew A/V by about 45 ms).
# Run from inside hls/ with relative names so no absolute path can reach a playlist.
log "HLS ladder"
(
  cd "$OUT/hls"
  "$FFMPEG" -hide_banner -v error -y \
    -i "$TMP/v1080.mp4" -i "$TMP/v720.mp4" -i "$TMP/v480.mp4" -i "$TMP/a.m4a" \
    -map 0:v:0 -map 1:v:0 -map 2:v:0 -map 3:a:0 -c copy \
    -f hls -hls_time 4 -hls_playlist_type vod -hls_segment_type fmp4 \
    -hls_flags independent_segments -hls_list_size 0 \
    -hls_fmp4_init_filename init.mp4 -hls_segment_filename '%v/seg_%03d.m4s' \
    -var_stream_map "v:0,name:v1080,agroup:audio v:1,name:v720,agroup:audio v:2,name:v480,agroup:audio a:0,name:audio,agroup:audio" \
    -master_pl_name ffmpeg-master.m3u8 '%v/index.m3u8'
  # ffmpeg names the init files init_<n>.mp4; make each rendition's simply init.mp4.
  for d in v1080 v720 v480 audio; do
    f="$(ls "$d" | grep -E '^init_[0-9]+\.mp4$' | head -1 || true)"
    [ -n "$f" ] || { echo "encode-web: ERROR: no init file in hls/$d" >&2; exit 1; }
    mv "$d/$f" "$d/init.mp4"
    python3 -I - "$d/index.m3u8" "$f" <<'PY'
import sys
p, old = sys.argv[1], sys.argv[2]
s = open(p).read()
assert s.count('URI="%s"' % old) == 1, "EXT-X-MAP not found in " + p
open(p, "w").write(s.replace('URI="%s"' % old, 'URI="init.mp4"'))
PY
  done
  # verify-web.py writes the real master.m3u8 from measured bitrates and codec strings.
  rm -f ffmpeg-master.m3u8
)

# ---------------------------------------------------------------- poster
log "poster at ${POSTER_TS}s"
"$FFMPEG" -hide_banner -v error -y -ss "$POSTER_TS" -i "$IN" -map 0:v:0 -frames:v 1 -update 1 "$TMP/poster.png"
[ -s "$TMP/poster.png" ] || die "poster frame extraction failed at ${POSTER_TS}s"
POSTER_MAX=300000
fsize() { wc -c < "$1" | tr -d ' '; }
JPG_Q=""
for q in 2 3 4 5 6 7 8 10 12 15 20; do
  "$FFMPEG" -hide_banner -v error -y -i "$TMP/poster.png" -frames:v 1 -update 1 -q:v "$q" "$OUT/$SLUG-poster.jpg"
  if [ "$(fsize "$OUT/$SLUG-poster.jpg")" -lt "$POSTER_MAX" ]; then JPG_Q="$q"; break; fi
done
[ -n "$JPG_Q" ] || die "could not get the JPEG poster under $POSTER_MAX bytes"
WEBP_Q=""; WEBP_TOOL=""
if command -v cwebp >/dev/null; then
  WEBP_TOOL="cwebp"
  for q in 90 85 80 75 70 60 50; do
    cwebp -quiet -m 6 -q "$q" "$TMP/poster.png" -o "$OUT/$SLUG-poster.webp"
    if [ "$(fsize "$OUT/$SLUG-poster.webp")" -lt "$POSTER_MAX" ]; then WEBP_Q="$q"; break; fi
  done
elif "$FFMPEG" -hide_banner -encoders 2>/dev/null | grep -q libwebp; then
  WEBP_TOOL="ffmpeg libwebp"
  for q in 90 85 80 75 70 60 50; do
    "$FFMPEG" -hide_banner -v error -y -i "$TMP/poster.png" -frames:v 1 -c:v libwebp -quality "$q" "$OUT/$SLUG-poster.webp"
    if [ "$(fsize "$OUT/$SLUG-poster.webp")" -lt "$POSTER_MAX" ]; then WEBP_Q="$q"; break; fi
  done
else
  die "no WebP encoder found (need cwebp or ffmpeg with libwebp)"
fi
[ -n "$WEBP_Q" ] || die "could not get the WebP poster under $POSTER_MAX bytes"

# ---------------------------------------------------------------- settings for the manifest
cat > "$TMP/settings.json" <<EOF
{
  "preset": "$PRESET",
  "gopFrames": $GOP,
  "keyframeIntervalSeconds": 2,
  "audioKbps": $AUDIO_KBPS,
  "sourceHasAudio": $([ "$HAS_AUDIO" = 1 ] && echo true || echo false),
  "posterTimestampSeconds": $POSTER_TS,
  "posterJpegQscale": $JPG_Q,
  "posterWebpQuality": $WEBP_Q,
  "posterWebpTool": "$WEBP_TOOL",
  "rungs": {
    "1080": {"width": ${WIDTHS[0]}, "height": ${HEIGHTS[0]}, "crf": ${CRFS[0]}, "maxrateKbps": ${MAXRATES[0]}, "bufsizeKbps": ${BUFSIZES[0]}, "level": "${LEVELS[0]}", "refs": ${REFS[0]}},
    "720": {"width": ${WIDTHS[1]}, "height": ${HEIGHTS[1]}, "crf": ${CRFS[1]}, "maxrateKbps": ${MAXRATES[1]}, "bufsizeKbps": ${BUFSIZES[1]}, "level": "${LEVELS[1]}", "refs": ${REFS[1]}},
    "480": {"width": ${WIDTHS[2]}, "height": ${HEIGHTS[2]}, "crf": ${CRFS[2]}, "maxrateKbps": ${MAXRATES[2]}, "bufsizeKbps": ${BUFSIZES[2]}, "level": "${LEVELS[2]}", "refs": ${REFS[2]}}
  }
}
EOF

# ---------------------------------------------------------------- strip macOS droppings before listing files
clean_droppings() {
  find "$OUT" \( -name '._*' -o -name '.DS_Store' \) -type f -delete 2>/dev/null || true
}
clean_droppings

# ---------------------------------------------------------------- verification, master.m3u8, manifest.json
set +e
FFMPEG="$FFMPEG" FFPROBE="$FFPROBE" python3 -I "$SCRIPT_DIR/verify-web.py" "$IN" "$OUT" "$SLUG" "$ORIENT" "$TMP"
VERIFY_RC=$?
set -e

clean_droppings
[ -f "$OUT/manifest.json" ] || die "verify-web.py did not write manifest.json"
python3 -I -m json.tool "$OUT/manifest.json" >/dev/null || die "manifest.json is not valid JSON"

if [ "${KEEP_TMP:-0}" != 1 ]; then
  rm -rf "${TMP:?}"
fi

if [ "$VERIFY_RC" -ne 0 ]; then
  die "verification reported failures (exit $VERIFY_RC), see the checks in $OUT/manifest.json"
fi
log "done: $OUT (all checks passed)"
