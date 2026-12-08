#!/usr/bin/env python3
"""Per-line voiceover regeneration (gate d): new takes of single lines spliced into the approved take, then
narration.py re-places the timing. The rest of the take is kept sample for sample (VO-1: one voice, one take). The
new takes are made by VO-7 before the splice (full-script context, never a line voiced alone; references/audio.md);
this script voices nothing.

Usage:
  python3 splice_lines.py texts --film <film> --round <n> --lines '[3, {"line": 5, "text": "new words"}]' [--brand <pack>]
      writes <film>/voice-lines/r<n>-line-<N>.txt (the spoken text of each line: the brand's written joins in their
      spoken form, as the TTS input has them) and, for a {line, text} entry, replaces that paragraph of
      user_script.txt first, as written (the script stop's own rules still apply: text_check script), and the same
      paragraph of each TTS input (script-spoken.txt; prompt.txt below its voice direction) under voice-work/, spoken,
      so the TTS input stays the script (spoken-copy)
  python3 scripts/pyrun.py numpy splice_lines.py splice --film <film> --round <n> --out <take.wav>
      reads audio_meta.json (take, segments) and every <film>/voice-lines/r<n>-line-<N>.wav, replaces each line's span
      of the take (its first segment's take_start to its last's take_end, widened by up to 0.12 s into the
      neighbouring silence) with the new line, trimmed only where it is down at its own room tone (its attack and
      tail kept; VO-7), 20 ms fades
Exit 1 when a line written by `texts` has no take, a line has no segment in audio_meta.json or a new take is silent.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import spoken_copy  # noqa: E402
SR = 48000
TTS_INPUTS = (("script-spoken.txt", False), ("prompt.txt", True))  # (file in voice-work/, has a voice direction above)


def paragraphs(film):
    script = safe_io.guarded(safe_io.read_text, os.path.join(film, "user_script.txt"), film, 1024 * 1024)
    return [p.strip() for p in script.split("\n\n") if p.strip()]


def texts(film, rnd, lines):
    paras = paragraphs(film)
    joins = packs.written_joins()
    changed = False
    out = []
    for x in lines:
        n, text = (x, None) if isinstance(x, int) else (x["line"], x.get("text"))
        if not 1 <= n <= len(paras):
            sys.exit(f"line {n}: the script has {len(paras)} lines")
        if text:
            paras[n - 1] = re.sub(r"\s+", " ", text.strip())
            changed = True
        f = os.path.join(film, "voice-lines", f"r{rnd}-line-{n}.txt")
        safe_io.guarded(safe_io.write_bytes, f, packs.spoken(paras[n - 1], joins) + "\n", film)
        out.append({"line": n, "text_file": f, "wav": f[:-4] + ".wav"})
    if changed:
        safe_io.guarded(safe_io.write_bytes, os.path.join(film, "user_script.txt"), "\n\n".join(paras) + "\n", film)
        respoken(film, paras, joins)
    return out


def respoken(film, paras, joins):
    """Each TTS input in voice-work/ (TTS_INPUTS) rewritten for the reworded script: its voice direction (the
    paragraphs above the script's count, prompt.txt only) kept, each script paragraph the old one where that one is
    still the script but for the joins and letter case, else the new one spoken."""
    script = packs.paragraphs("\n\n".join(paras))
    for name, directed in TTS_INPUTS:
        path = os.path.join(film, "voice-work", name)
        if not safe_io.exists(path, film):
            continue
        old = packs.paragraphs(safe_io.guarded(safe_io.read_text, path, film, 1024 * 1024))
        direction = old[:len(old) - len(script)] if directed and len(old) > len(script) else []
        part = spoken_copy.compose(script, old[len(direction):], joins, False)[1]
        safe_io.guarded(safe_io.write_bytes, path, "\n\n".join(direction + part) + "\n", film)


def take_path(film, take):
    """audio_meta.json's take: a relative path to a regular, singly linked file inside the film (audio_meta is agent-
    writable), resolved through safe_io."""
    if not isinstance(take, str) or not take or os.path.isabs(take):
        sys.exit(f"refusing audio_meta take {take!r}: it must be a path relative to the film")
    full = os.path.normpath(os.path.join(film, take))
    if not full.startswith(film + os.sep):
        sys.exit(f"refusing audio_meta take {take!r}: outside the film")
    return safe_io.check_input(full, film)


def read48(path, film):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", safe_io.check_input(path, film), "-ar", str(SR), "-ac", "1", "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768


def trim(x, over_floor_db=6.0, cap_db=-50.0, win=0.01):
    """The take from its attack to its tail, trimmed only where it is down at its own room tone (its quietest tenth of
    10 ms windows plus over_floor_db, never above cap_db): a fixed -40 dB trim clipped the end of a word (VO-7)."""
    import numpy as np
    n = int(win * SR)
    lv = 20 * np.log10(np.array([np.sqrt(np.mean(x[i:i + n] ** 2) + 1e-12) for i in range(0, max(1, len(x) - n), n)]))
    on = np.where(lv > min(cap_db, float(np.percentile(lv, 10)) + over_floor_db))[0]
    if not len(on):
        return None
    return x[max(0, on[0] * n - n):min(len(x), (on[-1] + 2) * n)]


def splice(film, rnd, out):
    names = sorted(os.listdir(os.path.join(film, "voice-lines")))
    pat = re.compile(rf"^r{rnd}-line-(\d+)\.wav$")
    new = {int(m.group(1)): os.path.join(film, "voice-lines", f) for f in names if (m := pat.match(f))}
    asked = sorted(int(m.group(1)) for f in names if (m := re.match(rf"^r{rnd}-line-(\d+)\.txt$", f)))
    missing = [n for n in asked if n not in new]
    if missing or not new:
        sys.exit(f"no picked take for line {', '.join(map(str, missing)) or 'N'}: make it by VO-7 (references/audio.md, "
                 f"Re-voicing one line: full-script context, 8-16 takes in usage.jsonl) and save the picked line as "
                 f"voice-lines/r{rnd}-line-<N>.wav")
    import numpy as np
    meta = json.loads(safe_io.guarded(safe_io.read_text, os.path.join(film, "audio_meta.json"), film, 16 * 1024 * 1024))
    take = read48(take_path(film, meta.get("take")), film)
    segs = sorted(meta.get("segments") or [], key=lambda s: s["take_start"])
    spans = []
    for n, f in sorted(new.items()):
        mine = [s for s in segs if s["line"] == n]
        if not mine:
            sys.exit(f"line {n} has no segment in audio_meta.json")
        lo, hi = mine[0]["take_start"], mine[-1]["take_end"]
        before = max((s["take_end"] for s in segs if s["take_end"] <= lo), default=0.0)
        after = min((s["take_start"] for s in segs if s["take_start"] >= hi), default=len(take) / SR)
        lo, hi = lo - min(0.12, (lo - before) / 2), hi + min(0.12, (after - hi) / 2)
        x = trim(read48(f, film))
        if x is None:
            sys.exit(f"line {n}: the new take is silent")
        fr = int(0.02 * SR)
        x = x.copy()
        x[:fr] *= np.linspace(0, 1, fr)
        x[-fr:] *= np.linspace(1, 0, fr)
        spans.append((int(lo * SR), int(hi * SR), x, n))
    parts, at = [], 0
    for a, b, x, n in spans:
        parts += [take[at:a], np.zeros(int(0.06 * SR)), x, np.zeros(int(0.06 * SR))]
        at = b
    parts.append(take[at:])
    y = np.concatenate(parts)
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype("<i2").tobytes())
    safe_io.guarded(safe_io.write_bytes, out, buf.getvalue(), film)
    return {"take": out, "lines": [n for *_, n in spans], "from": meta["take"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    packs.brand_arg(ap)
    ap.add_argument("cmd", choices=("texts", "splice"))
    ap.add_argument("--film", required=True)
    ap.add_argument("--round", type=int, required=True)
    ap.add_argument("--lines")
    ap.add_argument("--out")
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    film = os.path.abspath(a.film)
    if a.cmd == "texts":
        print(json.dumps(texts(film, a.round, json.loads(a.lines or "[]")), indent=1))
    else:
        print(json.dumps(splice(film, a.round, os.path.abspath(a.out))))


if __name__ == "__main__":
    main()
