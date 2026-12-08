#!/usr/bin/env python3
"""Word-for-word transcription check of the narration against user_script.txt (VO-4, SW-5).

Usage: python3 transcript.py --film <film dir> --wav <narration wav, raw take or the final MP4> [--whole] [--house-sounds]
       [--job <job file>]

Transcribes with whisper-cli (model ggml-small.en at ~/.cache/hyperframes/whisper/models/, or ggml-medium.en there
when small is not installed, unless WHISPER_MODEL names a model file), one window per paragraph from audio_meta.json segments (a whole-file pass can
mishear the first word after a long silence); --whole transcribes the file in one pass (use it for a
raw take, whose clock is not the film's). Compares normalised words, each of the brand's written joins in the script read
in its spoken form (packs.spoken), so both spellings of a line count as one; digits and their spoken forms
are equal ("8" = "eight"), and a heard word that is consecutive script words run together ("harborlights" for "Harbor Lights")
or the reverse is a match, listed under "joined", when each of the words run together has at
least 3 letters ("anew" for "a New" fails). A heard word that is one of the spellings the job file declares for that
script word in voice.heard_spellings is a match too, listed under "accepted"; that key is read from the job file only.
With --house-sounds (run_qa.py, on renders/video.mp4 only) and on
the house-sounds mix's own output (its sha256 is qa/house-sounds.json's out_sha256), a word the brand's celebration
rule masks (its masks: the word after its before word, heard as one of its heard_as words) is accepted, listed under
"under_celebration", when audio_meta.json places that word right before an event of the rule's sound within its
within_s of a reveal: the celebration masks the word's end (QA-8). At most one word per reveal and per sound, and none
when the brand has no such rule or the word times are not in order, overlap or run past MAX_WORD_S. Any other difference fails. Writes <film>/qa/transcript-<name>.json, with "segments" [{text, from_s, to_s}] in the
file's own clock (on the raw take: how long each phrase runs, to lay out plan.json phrase onsets so no phrase overlaps
the next before narration.py runs) and "words" [{text, from_s, to_s}], each heard word's own time (on the raw take:
narration.py and layout_onsets.py hold every split point against them), and exits 1 on any mismatch.
Run on the raw take, on the assembled narration and on the audio pulled from the final MP4.
"""
import argparse
import difflib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402

sys.dont_write_bytecode = True
NUM = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight", "9": "nine"}
MODELS = "~/.cache/hyperframes/whisper/models"
MAX_JOIN = 3  # words whisper may run together into one, or one word it may split into this many
MIN_JOIN_LETTERS = 3  # each of the words run together: "glow" + "fan", never "a" + "new" for "anew"
# Must equal WHISPER_MODEL_SHA256 in a headless host's image (the image checks its download against it);
# tests/test_run_learnings.py keeps the two equal. The whisper.cpp project lists its models' hashes at
# https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md
SMALL_EN_SHA256 = "c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d"
# the model repository at a fixed revision, so the download is the file whose hash is pinned above
SMALL_EN_URL = ("https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
                "ggml-small.en.bin")
# where a verified model hash is remembered, so a 466 MB model is hashed again only when the file changes
MODEL_CHECKS = os.path.join("~", ".cache", "promo-video", "model-checks.json")
CELEBRATION_AFTER_S = 0.6  # a fanfare from the word's start to this long after its end masks the word's end
MAX_WORD_S = 2.0
MAX_HEARD_SPELLINGS = 20  # words the job file may declare heard spellings for
MAX_SPELLINGS_PER_WORD = 4  # spellings it may declare for one word
LETTER = "[A-Za-z]"
LETTERS = re.compile(rf"{LETTER}+(?:['’]{LETTER}+)*")  # a declared word or spelling: letters, an apostrophe only inside


def norm(w):
    w = re.sub(r"[^a-z0-9']", "", w.lower().replace("’", "'"))
    return NUM.get(w, w)


def model_sha256(model, checks=None):
    """The model file's sha256, taken from the cache of verified results (MODEL_CHECKS) when the file's realpath, size,
    modification time, change time and inode are still the ones it was hashed with, else hashed now; only a hash equal to
    SMALL_EN_SHA256 is remembered. A cache that cannot be read or written is ignored."""
    checks = os.path.expanduser(checks or MODEL_CHECKS)
    real = os.path.realpath(model)
    st = os.stat(real)
    key = [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]
    home = os.path.dirname(os.path.dirname(os.path.dirname(checks)))
    try:
        seen = safe_io.read_json(checks, home)
    except (Exception, SystemExit):  # safe_io refuses by exiting
        seen = {}
    seen = seen if isinstance(seen, dict) else {}
    if seen.get(real) == key + [SMALL_EN_SHA256]:
        return SMALL_EN_SHA256
    got = safe_io.sha256(model, os.path.dirname(model))
    if got == SMALL_EN_SHA256:
        try:
            safe_io.makedirs(os.path.dirname(checks), home)
            safe_io.write_json(checks, dict(seen, **{real: key + [got]}), home)
        except (Exception, SystemExit):
            pass
    return got


def default_model():
    """ggml-small.en, the model the checks were calibrated with; ggml-medium.en only when it is installed and small is not."""
    small, medium = (os.path.join(os.path.expanduser(MODELS), f"ggml-{n}.en.bin") for n in ("small", "medium"))
    return medium if os.path.isfile(medium) and not os.path.isfile(small) else small


def spelled(w):
    """A normalised word with each digit as its spoken form, so "x5" is "x" and "five" run together."""
    return "".join(NUM.get(c, c) for c in w)


def rejoin(script, heard):
    """One stretch where the two differ: `heard` re-split to line up with `script` wherever a heard word is up to
    MAX_JOIN consecutive script words run together, or a script word is up to MAX_JOIN heard words run together, each
    of the words run together at least MIN_JOIN_LETTERS letters long (so "anew" is not "a New").
    Returns (the heard words, re-split, [{"script": [...], "heard": [...]}] for each such place)."""
    out, joined, i, j = [], [], 0, 0
    while j < len(heard):
        long_enough = lambda ws: all(len(spelled(w)) >= MIN_JOIN_LETTERS for w in ws)
        many = next((k for k in range(2, MAX_JOIN + 1) if i + k <= len(script) and long_enough(script[i:i + k])
                     and "".join(map(spelled, script[i:i + k])) == spelled(heard[j])), 0)
        split = next((k for k in range(2, MAX_JOIN + 1) if i < len(script) and j + k <= len(heard) and long_enough(heard[j:j + k])
                      and "".join(map(spelled, heard[j:j + k])) == spelled(script[i])), 0)
        if many:
            joined.append({"script": script[i:i + many], "heard": [heard[j]]})
            out += script[i:i + many]
            i, j = i + many, j + 1
        elif split:
            joined.append({"script": [script[i]], "heard": heard[j:j + split]})
            out.append(script[i])
            i, j = i + 1, j + split
        else:
            out.append(heard[j])
            i, j = i + 1, j + 1
    return out, joined


def compare(want, got):
    """(differences, joined) between the script's words and the heard words, both normalised: `joined` lists the places
    where only the word breaks differ, which are a match; `differences` is every other difference."""
    lined, joined = [], []
    for op, a0, a1, b0, b1 in difflib.SequenceMatcher(None, want, got).get_opcodes():
        if op == "equal":
            lined += got[b0:b1]
        else:
            part, js = rejoin(want[a0:a1], got[b0:b1])
            lined += part
            joined += js
    diffs = [{"op": op[0], "script": want[op[1]:op[2]], "heard": lined[op[3]:op[4]], "at": op[1]}
             for op in difflib.SequenceMatcher(None, want, lined).get_opcodes() if op[0] != "equal"]
    return diffs, joined


def celebration_times(film, wav, cel):
    """(reveal times, celebration sound event times) of qa/house-sounds.json, by the celebration rule `cel`, when `wav`
    is that mix's own output, else ([], []); ([], []) too when there is no rule."""
    rep = os.path.join(film, "qa", "house-sounds.json")
    if cel is None or not safe_io.exists(rep, film):
        return [], []
    doc = safe_io.read_json(rep, film)
    if not (isinstance(doc, dict) and doc.get("out_sha256") == safe_io.sha256(wav, film)):
        return [], []
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")  # noqa: E731
    key, sound = cel["params"]["reveals"], cel["params"]["sound"]
    listed = doc.get(key) if isinstance(doc.get(key), list) else []
    return ([float(g) for g in listed if num(g)],
            [float(e["t"]) for e in doc.get("events") or [] if isinstance(e, dict) and e.get("kind") == sound and num(e.get("t"))])


def under_celebration(diffs, want, words, listed, hits, cel):
    """(differences left, differences accepted), by the celebration rule `cel`'s masks: its word, after its before word
    in the script, heard as one of its heard_as words, whose word, by audio_meta.json's word list, ends just before a
    celebration sound (CELEBRATION_AFTER_S) that is within the rule's within_s of a reveal, at most one per reveal and
    per sound (reveals within within_s of each other are one reveal). Nothing is accepted when the rule has no masks,
    or that list is not the script's words in order, or its times go backwards, overlap or hold one word longer than
    MAX_WORD_S."""
    num = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")  # noqa: E731
    mask = (cel or {}).get("params", {}).get("masks")
    words = [w for w in words if isinstance(w, dict) and num(w.get("start")) and num(w.get("end"))]
    timed = [(norm(part), w["start"], w["end"]) for w in words for part in re.split(r"[\s-]+", str(w.get("text", ""))) if norm(part)]
    spans = [(w["start"], w["end"]) for w in words]
    sane = all(0 <= s < e <= s + MAX_WORD_S for s, e in spans) and all(b[0] >= a[1] for a, b in zip(spans, spans[1:]))
    if not (mask and listed and hits and sane) or [t[0] for t in timed] != want:
        return diffs, []
    within = cel["params"]["within_s"]
    reveals = []
    for g in sorted(listed):
        if not reveals or g - reveals[-1] > within:
            reveals.append(g)
    left, ok, used, used_f = [], [], set(), set()
    for d in diffs:
        a, b = (d["script"][0], d["heard"][0]) if d["op"] == "replace" and len(d["script"]) == len(d["heard"]) == 1 else ("", "")
        near = a == mask["word"] and b in mask["heard_as"] and d["at"] >= 1 and want[d["at"] - 1] == mask["before"]
        start, end = timed[d["at"]][1:] if near else (0.0, 0.0)
        pair = next(((i, j) for i, g in enumerate(reveals) if i not in used for j, f in enumerate(hits) if j not in used_f
                     and abs(f - g) <= within and start <= f <= end + CELEBRATION_AFTER_S), None) if near else None
        if pair is not None:
            used.add(pair[0])
            used_f.add(pair[1])
            ok.append(dict(d, word_end_s=round(end, 2), reveal_s=reveals[pair[0]]))
        else:
            left.append(d)
    return left, ok


def heard_spellings(job, want):
    """{normalised script word: {normalised heard spellings}} from the job file's voice.heard_spellings, the only place a
    heard spelling is declared: {} when the job names none. Exits with the reason when the key is malformed: not an
    object of at most MAX_HEARD_SPELLINGS script words (letters with an apostrophe only inside, each a word of the
    script) to a list of at most MAX_SPELLINGS_PER_WORD spellings (the same letters, none the word itself)."""
    v = job.get("voice") if isinstance(job, dict) else None
    if not isinstance(v, dict) or "heard_spellings" not in v:
        return {}
    declared = v["heard_spellings"]
    refuse = lambda why: sys.exit(f"voice.heard_spellings: {why}")  # noqa: E731
    if not isinstance(declared, dict):
        refuse("must be an object of a script word to a list of the heard spellings to accept")
    if len(declared) > MAX_HEARD_SPELLINGS:
        refuse(f"declares more than {MAX_HEARD_SPELLINGS} words")
    out, named = {}, {}
    for word, spellings in declared.items():
        if not isinstance(word, str) or not LETTERS.fullmatch(word):
            refuse(f"the word {word!r} must be made of letters only, with an apostrophe only inside it")
        if not isinstance(spellings, list) or not all(isinstance(s, str) and LETTERS.fullmatch(s) for s in spellings):
            refuse(f"the spellings of {word!r} have to be a list of words made of letters only, with an apostrophe only inside")
        if len(spellings) > MAX_SPELLINGS_PER_WORD:
            refuse(f"the word {word!r} lists more than {MAX_SPELLINGS_PER_WORD} spellings")
        if norm(word) not in want:
            refuse(f"the word {word!r} is not a word of the film's script")
        if norm(word) in out:
            refuse(f"the words {named[norm(word)]!r} and {word!r} are the same word of the script")
        if any(norm(s) == norm(word) for s in spellings):
            refuse(f"a spelling of {word!r} is the word itself")
        out[norm(word)] = {norm(s) for s in spellings}
        named[norm(word)] = word
    return out


def by_heard_spellings(diffs, spellings):
    """(differences left, differences accepted) by the job's declared heard spellings: a replace difference whose script
    words and heard words line up one to one, each heard word a declared spelling of its script word, is a match; every
    other difference is left. An accepted entry names the script word, the heard word and the script word's index."""
    left, ok = [], []
    for d in diffs:
        pairs = list(zip(d["script"], d["heard"])) if d["op"] == "replace" and len(d["script"]) == len(d["heard"]) else []
        if pairs and all(h in spellings.get(s, ()) for s, h in pairs):
            ok += [{"script": s, "heard": h, "at": d["at"] + i} for i, (s, h) in enumerate(pairs)]
        else:
            left.append(d)
    return left, ok


def token_words(tokens):
    """[{text, from_s, to_s}] from one whisper segment's tokens: a token that starts with a space starts a word, the
    next ones join it; a punctuation token joins the word and leaves its time alone (its span is the pause after the
    word), and a marker token ([_BEG_], [_TT_n]) is dropped."""
    out = []
    for t in tokens or []:
        text, off = str(t.get("text", "")), t.get("offsets") or {}
        if text.startswith("[_") or not isinstance(off.get("from"), (int, float)) or not isinstance(off.get("to"), (int, float)):
            continue
        said = bool(re.search(r"[A-Za-z0-9]", text))
        if text.startswith(" ") or not out:
            if said:
                out.append({"text": text.strip(), "from_s": round(off["from"] / 1000, 2), "to_s": round(off["to"] / 1000, 2)})
        else:
            out[-1]["text"] += text
            if said:
                out[-1]["to_s"] = round(off["to"] / 1000, 2)
    return out


def whisper(wav, model, tmp):
    """(the heard text, its segments [{text, from_s, to_s}], its words [{text, from_s, to_s}]) in the file's clock."""
    base = os.path.join(tmp, "seg")
    subprocess.run(["whisper-cli", "-m", model, "-f", wav, "-ojf", "-of", base], capture_output=True, check=True)
    tr = safe_io.read_json(base + ".json", tmp)["transcription"]
    segs = [{"text": s["text"].strip(), "from_s": round(s["offsets"]["from"] / 1000, 2), "to_s": round(s["offsets"]["to"] / 1000, 2)}
            for s in tr if s.get("offsets")]
    return " ".join(s["text"] for s in tr), segs, [w for s in tr for w in token_words(s.get("tokens"))]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--film", required=True)
    ap.add_argument("--wav", required=True)
    ap.add_argument("--whole", action="store_true")
    ap.add_argument("--house-sounds", action="store_true",
                    help="run_qa.py on renders/video.mp4: the brand's celebration tolerance applies (never on another file)")
    packs.brand_arg(ap)
    packs.job_arg(ap)
    a = ap.parse_args()
    packs.select_cli(a.brand, a.project)
    job = packs.read_job(a.job)
    model = os.environ.get("WHISPER_MODEL", default_model())
    if not os.path.isfile(model):
        sys.exit(f"whisper model not found: {model}\nDownload the default model with:\n"
                 f"  mkdir -p {MODELS} && curl -L --fail -o {MODELS}/ggml-small.en.bin "
                 f"{SMALL_EN_URL}\n"
                 f"then check the file before using it: shasum -a 256 {MODELS}/ggml-small.en.bin must print\n"
                 f"  {SMALL_EN_SHA256}\n"
                 "(the hash a headless host's image pins; the whisper.cpp models README lists the project's own hashes)\n"
                 "or set WHISPER_MODEL to a whisper.cpp ggml model file you already have (ggml-medium.en.bin hears names better).")
    if "WHISPER_MODEL" not in os.environ and os.path.basename(model) == "ggml-small.en.bin":
        got = model_sha256(model)
        if got != SMALL_EN_SHA256:
            sys.exit(f"refusing the whisper model {model}: its sha256 is {got}, not the pinned {SMALL_EN_SHA256}; "
                     f"download it again from {SMALL_EN_URL}")
    film = os.path.abspath(a.film)
    script = safe_io.read_text(os.path.join(film, "user_script.txt"), film)
    wav = safe_io.check_input(a.wav, film)
    # the script carries each written join as written; the voice says its spoken words
    want = [norm(w) for w in re.split(r"[\s-]+", packs.spoken(script, packs.written_joins())) if norm(w)]
    spellings = heard_spellings(job, want)
    with safe_io.private_dir("pv-tr-") as tmp:
        windows = [(None, None)]
        am = os.path.join(film, "audio_meta.json")
        meta = safe_io.read_json(am, film) if safe_io.exists(am, film) else {}
        if not meta.get("segments") and not a.whole:
            print("no audio_meta segments: transcribing the whole file in one pass", file=sys.stderr)
        if not a.whole and meta.get("segments"):
            segs = [s for i, s in enumerate(meta["segments"]) if i == 0 or s["line"] != meta["segments"][i - 1]["line"]]
            dur = meta.get("total_duration_s") or safe_io.read_json(os.path.join(film, "timing.json"), film)["DUR"]
            windows = [(max(0, s["film_start"] - 0.5), (segs[i + 1]["film_start"] - 0.3) if i + 1 < len(segs) else dur) for i, s in enumerate(segs)]
        heard, timed, timed_words = [], [], []
        for lo, hi in windows:
            w16 = os.path.join(tmp, "w16.wav")
            cut = ["-ss", str(lo), "-t", str(hi - lo)] if lo is not None else []
            with safe_io.tool_output(w16, tmp) as t:
                subprocess.run(["ffmpeg", "-v", "error", "-y", *cut, "-i", wav, "-vn", "-ar", "16000", "-ac", "1", t], check=True)
            txt, segs, wds = whisper(w16, model, tmp)
            heard.append(txt)
            timed += [dict(x, from_s=round(x["from_s"] + (lo or 0), 2), to_s=round(x["to_s"] + (lo or 0), 2)) for x in segs]
            timed_words += [dict(x, from_s=round(x["from_s"] + (lo or 0), 2), to_s=round(x["to_s"] + (lo or 0), 2)) for x in wds]
    text = " ".join(heard)
    got = [norm(w) for w in re.split(r"[\s-]+", text) if norm(w)]
    diffs, joined = compare(want, got)
    render = a.house_sounds and os.path.realpath(wav) == os.path.realpath(os.path.join(film, "renders", "video.mp4"))
    if diffs and render:
        cel = packs.rule_of(packs.film_rules(job, film), "celebration")
        diffs, masked = under_celebration(diffs, want, meta.get("words") or [], *celebration_times(film, wav, cel), cel)
    else:
        masked = []
    diffs, accepted = by_heard_spellings(diffs, spellings)
    res = {"wav": os.path.abspath(a.wav), "expected_words": len(want), "heard_words": len(got), "match": not diffs,
           "differences": diffs, "under_celebration": masked, "joined": joined, "accepted": accepted, "heard": text.strip(),
           "segments": timed, "words": timed_words}
    name = os.path.splitext(os.path.basename(a.wav))[0]
    safe_io.write_json(os.path.join(film, "qa", f"transcript-{name}.json"), res, film, indent=1)
    print(json.dumps({k: res[k] for k in ("expected_words", "heard_words", "match", "differences", "under_celebration", "joined",
                                          "accepted")}, indent=1))
    sys.exit(0 if res["match"] else 1)


if __name__ == "__main__":
    main()
