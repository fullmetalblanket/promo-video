"""The house sounds besides the end-card stinger: the tap sounds (house taste MU-10) and the audio a playing clip brings
(MU-11). Standard library; the functions that build sound import numpy when called. The motion sounds (MU-12, MU-13)
are not files: they are made from code by audio/motion_sounds.py and mixed onto a checked render.

Tap sounds. The kinds, their files, sha256 and hit times are the brand pack's (pack.json sounds.taps and its feature
modules' sounds.taps, packs.json's default brand), and the pack owner's own originals. A kind a feature module
declares may be used only while that feature is active, which promo.py and run_qa.py check with the job. No agent
may regenerate, edit, re-encode or swap them, and each is read through stinger.py's loader: one read
that follows no link, a pinned sha256, the same bytes piped to ffmpeg, nothing written. A tap has one of the pack's
kinds, "phone" the default; no other tap sound exists.
Each file begins its measured lead ahead of the touch frame, so the hit coincides with the touch: the lead is the first sample
at or above -12 dB of the file's own peak (tests measure it). Each plays at the level it was mixed at: no gain.

Where they are declared. plan.json "taps": [{"shot": 3, "after": 1.4, "kind": "phone"}] (the shot's number from 1
and the seconds after its cut, so a tap rides with its shot when the cuts are re-laid or snapped); narration.py
resolves them into timing.json "taps": [{"t": seconds, "kind"}], which the film reads for its touch frames
(TIMING.taps), music_bed.py mixes and audio_check.py checks. plan.json "clip_audio": [{"shot", "after", "seconds",
"file", "clip_from"}] becomes timing.json "clip_audio": [{"from", "to", "file", "clip_from"}] the same way; "file" is
a clip staged under the output folder, relative to it.

Both files are written by step agents, so every list is validated and capped here before anything is decoded.
"""
import itertools
import math
import os
import re
import shutil
import subprocess
import sys
import threading

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import skill_env  # noqa: E402
skill_env.check("house_sounds.py")

import packs  # noqa: E402
import safe_io  # noqa: E402
import stinger  # noqa: E402

SR = stinger.SR


def taps(b=None):
    """The brand's tap sounds (pack.json sounds.taps and every feature module's; b is a loaded brand, this run's by
    default): {kind: (file as pack.json names it, sha256, the seconds from the file's start to its hit)}."""
    b = b or packs.run_brand()
    packs.need(b, "sounds")
    return {k: (t["file"], t["sha256"], t["hit_s"]) for k, t in packs.sounds(b)["taps"].items()}


def bed_dips_under(b=None):
    """The tap kinds the music makes room for, as it does for the stinger (MU-10)."""
    b = b or packs.run_brand()
    packs.need(b, "sounds")
    return tuple(packs.sounds(b)["bed_dips_under"])


ONSET_BELOW_PEAK_DB = 12.0  # how the leads above were measured: the first sample within this of the file's peak
MAX_TAPS = 24
MIN_TAP_GAP_S = 0.8  # the stage kit's touch takes 0.35 s to arrive and 0.45 s to leave: closer taps would read as one touch
MAX_CLIPS = 6
CLIP_MIN_S, CLIP_MAX_S = 0.5, 60.0
CLIP_MAX_BYTES = 1024 * safe_io.MB
CLIP_TIMEOUT_S = 120
# the decoders ffmpeg may open in a staged clip: the list scripts/brief/preview_media.py decodes clip pictures with
# (an MP3 stream opens ffmpeg's default decoder for it, mp3float)
CLIP_CODECS = "h264,hevc,mpeg4,vp9,av1,prores,mjpeg,aac,mp3,mp3float,alac,ac3,eac3,opus,pcm_s16le,pcm_s24le"
RENDER_CODECS = "h264,aac"  # a film render's: the engine's, and motion_sounds.py's mix of it
# a clip's demuxer by its file ending, anything else mov, as preview_media.py's pinned_demuxer picks it for the picture
CLIP_DEMUXERS = {".png": "png_pipe", ".webp": "webp_pipe", ".jpg": "jpeg_pipe", ".jpeg": "jpeg_pipe"}
CLIP_UNDER_VOICE_PEAK_DB = 16.5  # the clip's peak under the narration's peak (15 to 18 dB works)
CLIP_WORD_DUCK_DB = 6.0
CLIP_DUCK_RAMP_S = 0.1
CLIP_FADE_S = 0.15
MAX_WORDS = 5000
BED_DIP_RAMP_S = 0.25
# the only sounds a film's page plays: the template's two elements (id: src)
FILM_AUDIO = {"el-voice": "assets/voice/narration-full.wav", "el-bgm": "assets/bgm/bed-ducked.wav"}


IMPACT_LEAD_S = 1.0  # an impact sound's element may start this long before its planned impact (its own lead-in)
IMPACT_AFTER_S = 0.1  # or this long after it
# no doc or film states an impact sound's length; the longest one-shot house sound, a tap sound, is 2.93 s
IMPACT_MAX_S = 3.0
TAP_GUARD_BEFORE_S, TAP_GUARD_AFTER_S = 1.0, 0.2  # around a declared tap its own sound plays: no impact sound there
AUDIO_ATTRS = {"id", "src", "data-start", "data-duration", "data-track-index", "data-volume"}  # the template's own
PAGE_MAX_BYTES = 4 * safe_io.MB
MAX_TAGS, MAX_ATTRS = 200, 32
SFX_MAX_BYTES = 16 * safe_io.MB
SFX_DEMUXERS = {".wav": "wav", ".mp3": "mp3", ".m4a": "mov"}
SFX_PADDING_S = 0.05  # a decoder may add a few ms of codec padding to a sound's end
# the renderer opens an sfx file by its content, not its ending: the bytes must start as the pinned demuxer's format
SFX_MAGIC = {".wav": lambda h: h[:4] == b"RIFF" and h[8:12] == b"WAVE",
             ".mp3": lambda h: h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and h[1] & 0xE0 == 0xE0),
             ".m4a": lambda h: h[4:8] == b"ftyp"}
# HyperFrames builds the render's audio from a static parse of the page (collectRenderMedia, parseAudioElements,
# parseMasterFxChain over linkedom). These names change where, whether or how loud an element plays from outside its
# own tag (a hidden ancestor, an audio group, an FX chain or automation, a render-id or start-basis override, a host
# file); a page holds none of them, whatever their case. Matched in the raw text, so no tag reading can miss one.
_RENDER_ONLY = re.compile(r"data-hidden|data-fx-chain|data-automation|data-audio-group|hf-audio-group|data-hf-"
                          r"|data-composition-file", re.I | re.A)
# the template's composition hosts (data-composition-id: data-composition-src); an element's window is cut by every
# host around it, so each must start at 0 and last the film
HOSTS = {"main": None, "captions": "compositions/captions.html"}
HOST_TIMING = ("data-end", "data-media-start", "data-playback-start")
MAX_HOST_MARKS = 16
_HOST_MARK = re.compile(r"data-composition-", re.I | re.A)
_TAG_NAME = re.compile(r"<[A-Za-z][^\t\n\f\r />]*")
_TAG = re.compile(r"<\s*(audio|video|source)\b", re.I | re.A)
_BASE = re.compile(r"<\s*base\b", re.I | re.A)
# the HTML tokenizer's attribute states, with its whitespace only (tab, LF, FF, CR, space); each run stops on the
# characters that end it or that are a parse error there, and the reader refuses those
_HTML_WS = "\t\n\f\r "
_WS = re.compile(r"[\t\n\f\r ]*")
_NAME = re.compile(r"[^\t\n\f\r />=\"'<\x00]+")
_QUOTED = {'"': re.compile(r'[^"<&\x00]*'), "'": re.compile(r"[^'<&\x00]*")}
_UNQUOTED = re.compile(r"[^\t\n\f\r >\"'<=`&\x00]+")
_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")
_NUM = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,17})?")
_TRACK = re.compile(r"[1-9][0-9]{0,2}")
_SFX_SRC = re.compile(r"assets/sfx/[A-Za-z0-9][A-Za-z0-9._-]{0,99}")


def _read_tag(s, i):
    """([(name, value)], the index just past the tag) for the attributes of the tag whose name ends at s[i], read as
    the HTML tokenizer reads them with each name as written, or None when the tag has a parse error, a character reference or a `<` in a value, no
    end, or over MAX_ATTRS attributes: what a parser builds from such a tag cannot be read here exactly."""
    n, found = len(s), []
    if i < n and s[i] not in _HTML_WS + "/>":
        return None
    while True:
        i = _WS.match(s, i).end()
        if i >= n:
            return None
        if s[i] == ">":
            return found, i + 1
        if s[i] == "/":
            if s.startswith("/>", i):
                return found, i + 2
            return None
        m = _NAME.match(s, i)
        if not m:
            return None
        name, i = m.group(), _WS.match(s, m.end()).end()
        value = ""
        if i < n and s[i] == "=":
            i = _WS.match(s, i + 1).end()
            if i < n and s[i] in _QUOTED:
                m = _QUOTED[s[i]].match(s, i + 1)
                if m.end() >= n or s[m.end()] != s[i]:
                    return None
                value, i = m.group(), m.end() + 1
                if i < n and s[i] not in _HTML_WS + "/>":
                    return None
            else:
                m = _UNQUOTED.match(s, i)
                if not m or (m.end() < n and s[m.end()] not in _HTML_WS + ">"):
                    return None
                value, i = m.group(), m.end()
        found.append((name, value))
        if len(found) > MAX_ATTRS:
            return None


def page_audio(html):
    """([(kind, {name: value})], problems) for the audio, video and source tags of a film's page, each read exactly as
    an HTML parser reads it. A tag that cannot be read so, an attribute name with an upper-case ASCII letter (a browser
    lower-cases it, the renderer's linkedom keeps it as written, so the two would read different attributes), a tag
    that repeats an attribute (a parser keeps the first, so no later one may stand in) and a <base> tag (it moves
    every src) are problems; so are tags past the first MAX_TAGS."""
    tags, probs, parsed = [], [], 0
    for m in itertools.islice(_TAG.finditer(html), MAX_TAGS):
        read = _read_tag(html, m.end())
        if read is None:
            continue
        pairs = read[0]
        parsed += 1
        kind = m.group(1).translate(_LOWER)
        upper = [k for k, _ in pairs if k != k.translate(_LOWER)]
        if upper:
            probs.append(f"a {kind} element with an upper-case attribute name ({upper[0][:40]!r}), which a browser and "
                         "the renderer read differently")
        elif len({k for k, _ in pairs}) != len(pairs):
            probs.append(f"a {kind} element that repeats an attribute")
        else:
            tags.append((kind, dict(pairs)))
    opened = sum(1 for _ in itertools.islice(_TAG.finditer(html), 1000))
    if opened != parsed:
        probs.append(f"{opened - parsed} audio, video or source tag(s) that cannot be read exactly as a browser reads them "
                     f"(a parse error, an unclosed quote, a < or & in a value), or over {MAX_TAGS} tags")
    if _BASE.search(html):
        probs.append("a <base> tag, which moves where every src points")
    return tags, probs


def page_text(data):
    """(the page's text, None), or (None, why) when the bytes are not the whole page a browser would read as UTF-8: over
    PAGE_MAX_BYTES, a UTF-16 or UTF-32 byte order mark, a NUL or ESC byte (ESC switches an ISO-2022-JP page's reading
    of later bytes), or not strict UTF-8. A UTF-8 byte order mark is dropped."""
    if len(data) > PAGE_MAX_BYTES:
        return None, f"the page is longer than {PAGE_MAX_BYTES // safe_io.MB} MB and cannot be checked whole"
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")) or b"\x00" in data or b"\x1b" in data:
        return None, "the page is not plain UTF-8"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "the page is not plain UTF-8"
    return text[1:] if text.startswith("﻿") else text, None


def _id_written(value):
    """A pattern for `id` set to exactly `value` on any tag, the name in any case and the value quoted or not."""
    v = re.escape(value)
    return re.compile(rf"""(?<=[\t\n\f\r /"'])(?i:id)[\t\n\f\r ]*=[\t\n\f\r ]*(?:"{v}"|'{v}'|{v}(?=[\t\n\f\r >]|$))""", re.A)


_ID_REF = re.compile(r"""(?<=[\t\n\f\r /"'])(?i:id)[\t\n\f\r ]*=[\t\n\f\r ]*(?:"[^"&]*&|'[^'&]*&|[^\t\n\f\r "'>&]*&)""", re.A)
_CAPTIONS_END = re.compile(r"[\t\n\f\r ]*</div[\t\n\f\r ]*>", re.I | re.A)


def _host_tags(html):
    """([(tag name, [(name, value)], the index just past the tag)] for each tag in `html` holding a data-composition-
    attribute and read exactly, [problems]), or (None, [problems]) past MAX_HOST_MARKS such attributes. Every
    data-composition- in the text must sit on such a tag."""
    marks = list(itertools.islice(_HOST_MARK.finditer(html), MAX_HOST_MARKS + 1))
    if len(marks) > MAX_HOST_MARKS:
        return None, [f"over {MAX_HOST_MARKS} data-composition- attributes"]
    seen, counted = {}, 0
    for m in marks:
        i = html.rfind("<", 0, m.start())
        t = _TAG_NAME.match(html, i) if i >= 0 else None
        if not t or i in seen:
            continue
        read = _read_tag(html, t.end())
        seen[i] = read and (t.group()[1:].translate(_LOWER), *read)
        if read is None:
            continue
        counted += sum(1 for k, _ in read[0] if k.translate(_LOWER).startswith("data-composition-"))
    probs = [] if counted == len(marks) else [
        f"{len(marks) - counted} data-composition- attribute(s) not on a composition tag read exactly"]
    return [h for h in seen.values() if h is not None], probs


def render_window_problems(html, dur, ids):
    """Why the renderer would play a page's audio elements at another time or level than their own tags say, [] when
    it would not. HyperFrames cuts and moves an element's window by every composition host around it, looks a window up
    by the first media element with that id, and drops an element under a data-hidden ancestor; so the page holds no
    _RENDER_ONLY name, its only hosts are the template's (HOSTS: each read exactly, at most once, "main" present,
    data-start "0", a data-duration within 0.01 s of `dur`, none of HOST_TIMING), every data-composition- in its text
    belongs to one of them, and each of `ids` is written as an id exactly once and no id holds a character reference.
    The renderer replaces what the captions host holds with compositions/captions.html, and linkedom reads a `/>` on a
    div as an open tag, so the captions host is a <div> tag not ending in `/>` and closed by `</div>` straight after."""
    probs = []
    bad = _RENDER_ONLY.search(html)
    if bad:
        probs.append(f"{bad.group()!r} on the page: the renderer reads it to move, hide or re-level audio")
    hosts, more = _host_tags(html)
    if hosts is None:
        return probs + more
    probs += more
    found = {}
    for name, pairs, end in hosts:
        a = dict(pairs)
        hid = a.get("data-composition-id")
        if any(k != k.translate(_LOWER) for k, _ in pairs) or len(a) != len(pairs):
            why = "an upper-case or repeated attribute name"
        elif hid not in HOSTS or hid in found or a.get("data-composition-src") != HOSTS[hid]:
            why = "it is not one of the template's hosts (main, and captions from compositions/captions.html)"
        elif a.get("data-start") != "0" or not _NUM.fullmatch(a.get("data-duration") or "") or abs(float(a["data-duration"]) - dur) > 0.01:
            why = f'it must have data-start="0" and data-duration="{dur:g}"'
        elif any(k in a for k in HOST_TIMING):
            why = f"it has {', '.join(k for k in HOST_TIMING if k in a)}, which move what it holds"
        elif hid == "captions" and (name != "div" or html.startswith("/>", end - 2) or not _CAPTIONS_END.match(html, end)):
            why = ("it must be <div ...></div> with nothing inside and no `/>`: the renderer replaces what it holds with "
                   "compositions/captions.html")
        else:
            found[hid] = a
            continue
        probs.append(f"the composition host {str(hid)[:40]!r}: {why}")
    if "main" not in found:
        probs.append('no root composition host (data-composition-id="main") read exactly')
    for eid in ids:
        n = len(_id_written(eid).findall(html))
        if n != 1:
            probs.append(f"the id {eid!r} is written {n} times on the page, not once: the renderer times an element by the "
                         "first element with its id")
    if _ID_REF.search(html):
        probs.append("an id written with a character reference")
    return probs


def captions_problems(html, ids):
    """Why the film's compositions/captions.html, which the renderer inlines into the captions host before it collects
    the page's audio, could add, replace, move or re-level a sound, [] when it could not: anywhere in its text no
    audio, video, source or <base> tag and no _RENDER_ONLY name; every data-composition- in it on a tag read exactly,
    in lower case, whose only one is data-composition-id="captions", at most two such tags (the template's <template>
    and #captions-root); and none of `ids` (el-voice, el-bgm and the admitted impact sounds) written as an id, nor any
    id with a character reference."""
    probs = []
    tag = _TAG.search(html)
    if tag:
        probs.append(f"a <{tag.group(1).translate(_LOWER)}> tag: the captions play no sound")
    if _BASE.search(html):
        probs.append("a <base> tag, which moves where every src points")
    bad = _RENDER_ONLY.search(html)
    if bad:
        probs.append(f"{bad.group()!r}: the renderer reads it to move, hide or re-level audio")
    hosts, more = _host_tags(html)
    probs += more
    for _, pairs, _ in hosts or []:
        names = [k for k, _ in pairs if k.translate(_LOWER).startswith("data-composition-")]
        if names != ["data-composition-id"] or dict(pairs)["data-composition-id"] != "captions" or len(dict(pairs)) != len(pairs):
            probs.append(f"a composition tag that is not the captions template's own ({', '.join(names)[:80]})")
    if hosts and len(hosts) > 2:
        probs.append(f"{len(hosts)} composition tags, where the captions template has two")
    for eid in ids:
        if _id_written(eid).search(html):
            probs.append(f"the id {eid!r}: the renderer would time or play another element by it")
    if _ID_REF.search(html):
        probs.append("an id written with a character reference")
    return [f"compositions/captions.html: {p}" for p in probs]


def _impact_fault(a, dur, taps, reserved):
    """Why an assets/sfx/ audio element is not a checked impact sound (MU-9), None when it is, before it is tied to a
    planned impact."""
    if set(a) != AUDIO_ATTRS:
        return f"its attributes must be exactly the template's ({', '.join(sorted(AUDIO_ATTRS))})"
    if not _SFX_SRC.fullmatch(a["src"]) or ".." in a["src"]:
        return "its src must name one file directly in assets/sfx/ (letters, digits, '.', '_' and '-')"
    bad = [k for k in ("data-start", "data-duration", "data-volume") if not _NUM.fullmatch(a[k])]
    if bad:
        return f"{bad[0]}={a[bad[0]]!r} is not a plain number"
    at, length, vol = float(a["data-start"]), float(a["data-duration"]), float(a["data-volume"])
    if not 0 < vol <= 1:
        return f"its data-volume must be over 0 and at most 1 (it has {vol:g})"
    if not 0 < length <= IMPACT_MAX_S:
        return f"its data-duration must be over 0 and at most {IMPACT_MAX_S:g} s (it has {length:g})"
    if at + length > dur + 0.01:
        return f"it plays {at:g} to {at + length:g} s, past the film's end at {dur:g} s"
    if not _TRACK.fullmatch(a["data-track-index"]) or int(a["data-track-index"]) in reserved:
        return (f"its data-track-index {a['data-track-index']!r} must be a whole number from 1 to 999 that no other "
                "audio element of the page uses")
    for t in taps:
        if at < t + TAP_GUARD_AFTER_S and at + length > t - TAP_GUARD_BEFORE_S:
            return f"it plays {at:g} to {at + length:g} s, where the declared tap at {t:g} s has its own sound"
    return None


def _matched(starts, impacts):
    """The indexes of `starts` tied to a planned impact each, at most one sound per impact, as many as can be (a
    bipartite matching by augmenting paths)."""
    owner = {}

    def place(i, seen):
        for j, t in enumerate(impacts):
            if j not in seen and t - IMPACT_LEAD_S <= starts[i] <= t + IMPACT_AFTER_S:
                seen.add(j)
                if j not in owner or place(owner[j], seen):
                    owner[j] = i
                    return True
        return False
    for i in range(len(starts)):
        place(i, set())
    return set(owner.values())


def film_audio(html, dur, impacts=(), taps=()):
    """(the admitted impact sounds' attributes, the problems) for film_audio_problems()."""
    impacts_ok, _, probs = film_audio_layers(html, dur, impacts, taps)
    return impacts_ok, probs


LAYER_PREFIX = "op-"  # the operator's sound layers (sound_layers.py): an op- id or an assets/sfx/op- src is one


def _layer_fault(a, dur, layer, reserved):
    """Why an op- audio element is not the job's layer `layer` ({id, rel}) as the template writes an element, None
    when it is (its file is checked by sound_layers.file_problems)."""
    if layer is None:
        return "the job's sound block declares no such layer (an effect also needs its plan.json effects row)"
    if set(a) != AUDIO_ATTRS:
        return f"its attributes must be exactly the template's ({', '.join(sorted(AUDIO_ATTRS))})"
    if a["src"] != layer["rel"]:
        return f"its src must be {layer['rel']}, the music step's copy of the job's file"
    bad = [k for k in ("data-start", "data-duration", "data-volume") if not _NUM.fullmatch(a[k])]
    if bad:
        return f"{bad[0]}={a[bad[0]]!r} is not a plain number"
    at, length, vol = float(a["data-start"]), float(a["data-duration"]), float(a["data-volume"])
    if not 0 < vol <= 1:
        return f"its data-volume must be over 0 and at most 1 (it has {vol:g})"
    if not length > 0 or at + length > dur + 0.01:
        return f"it must play inside the film (it plays {at:g} to {at + length:g} s of {dur:g} s)"
    if not _TRACK.fullmatch(a["data-track-index"]) or int(a["data-track-index"]) in reserved:
        return (f"its data-track-index {a['data-track-index']!r} must be a whole number from 1 to 999 that no other "
                "audio element of the page uses")
    return None


def film_audio_layers(html, dur, impacts=(), taps=(), layers=()):
    """(the admitted impact sounds' attributes, the admitted operator layers' attributes, the problems): film_audio()
    with the job's sound layers `layers` ([{id, kind, rel}], sound_layers.film_layers): exactly one element for each,
    read as an impact sound is, and no other op- element."""
    if not number(dur):
        return [], [], ["the film's length is not a number"]
    layers = {x["id"]: x for x in layers or ()}
    impacts = [float(t) for t in list(impacts)[:MAX_TAPS] if number(t)]
    taps = [float(t) for t in list(taps)[:MAX_TAPS] if number(t)]
    tags, probs = page_audio(html)
    found, candidates, ops = {}, [], []
    for kind, a in tags:
        if kind == "audio":
            eid, src = a.get("id"), a.get("src")
            if str(eid).startswith(LAYER_PREFIX) or str(src).startswith("assets/sfx/" + LAYER_PREFIX):
                ops.append(a)
                continue
            if eid not in FILM_AUDIO and src is not None and src.startswith("assets/sfx/"):
                candidates.append(a)
                continue
            if eid not in FILM_AUDIO or src != FILM_AUDIO[eid] or eid in found:
                probs.append(f"an audio element that is not the template's (id {eid!r}, src {src!r})")
            elif not (a.get("data-volume") == "1" and a.get("data-start") == "0" and _NUM.fullmatch(a.get("data-duration") or "")
                      and abs(float(a["data-duration"]) - dur) <= 0.01):
                probs.append(f'{eid} must have data-volume="1", data-start="0" and data-duration="{dur:g}" (it has '
                             f"{a.get('data-volume')!r}, {a.get('data-start')!r}, {a.get('data-duration')!r})")
            elif set(a) - AUDIO_ATTRS:
                probs.append(f"{eid} has attributes the template does not: {', '.join(sorted(set(a) - AUDIO_ATTRS))[:200]}")
            elif "data-track-index" in a and not re.fullmatch(r"[0-9]{1,3}", a["data-track-index"]):
                probs.append(f"{eid} has data-track-index {a['data-track-index']!r}, not a whole number")
            found[eid] = a
        elif kind == "source":
            probs.append(f"a source element (src {a.get('src')!r})")
        elif "muted" not in a:
            probs.append(f"a video element that is not muted (src {a.get('src')!r})")
    reserved = {int(a["data-track-index"]) for a in found.values() if re.fullmatch(r"[0-9]{1,3}", a.get("data-track-index") or "")}
    placed = []
    for a in ops:
        why = _layer_fault(a, dur, layers.get(a.get("id")), reserved)
        if not why and any(x["id"] == a["id"] for x in placed):
            why = "the page plays it twice"
        if why:
            probs.append(f"the operator sound {a.get('src')!r} (id {a.get('id')!r}): {why}"[:400])
        else:
            reserved.add(int(a["data-track-index"]))
            placed.append(a)
    probs += [f"the job's {x['kind']} layer {x['id']!r} is not on the page (an <audio> element with src {x['rel']})"
              for x in layers.values() if not any(a["id"] == x["id"] for a in placed)]
    ok = []
    for a in candidates:
        why = _impact_fault(a, dur, taps, reserved)
        if why:
            probs.append(f"the impact sound {a.get('src')!r} (id {a.get('id')!r}): {why}"[:400])
        else:
            reserved.add(int(a["data-track-index"]))
            ok.append(a)
    tied = _matched([float(a["data-start"]) for a in ok], impacts)
    for i, a in enumerate(ok):
        if i not in tied:
            probs.append(f"the impact sound {a['src']!r} (id {a['id']!r}) at {float(a['data-start']):g} s is not tied to a planned "
                         f"impact of its own (it must start {IMPACT_LEAD_S:g} s before to {IMPACT_AFTER_S:g} s after a qa-plan "
                         "impacts time, one sound for each)")
    admitted = [a for i, a in enumerate(ok) if i in tied]
    probs += render_window_problems(html, dur, [eid for eid in FILM_AUDIO if eid in found] + [a["id"] for a in ok + placed])
    return admitted, placed, probs + [f"no {eid} audio element with src {src}" for eid, src in FILM_AUDIO.items() if eid not in found]


def film_audio_problems(html, dur, impacts=(), taps=()):
    """Why a film's index.html would play a sound that is not the template's narration and bed elements, [] when it
    has exactly the template's two audio elements, each from the film's start, for the film's length `dur`, at volume
    1 and with no attribute the template does not have, and nothing else that is an audio element, a source or an unmuted video (MU-10: no
    other tap sound). Every audio, video and source tag is read exactly as an HTML parser reads it, with no upper-case
    attribute name, or it is a problem (page_audio). The page's static text is judged by the model the renderer builds
    from it (render_window_problems), with the captions file film_index_problems reads (captions_problems): in that
    text no host, hidden ancestor, group, FX chain, automation or id clash moves, cuts, drops or re-levels an element
    its tag admits. The one other sound a page may play is an impact event's designed sound (MU-9): an
    audio element with the template's attributes, a src naming one file directly in assets/sfx/, a volume over 0 and
    at most 1, a length over 0 and at most IMPACT_MAX_S, inside the film, on a track no other audio element uses,
    starting IMPACT_LEAD_S before to IMPACT_AFTER_S after a qa-plan `impacts` time of its own (one sound for each),
    and playing nowhere from TAP_GUARD_BEFORE_S before to TAP_GUARD_AFTER_S after a declared tap (`taps`, film
    seconds), where that tap's own sound plays. Every number read is a plain decimal that means the same to a browser.
    What this cannot see: script. The renderer reconciles its list with the live page after scripts run, so a script
    can add audio, swap an admitted element's src (a blob: or data: URL too), re-level, loop or re-time it, and the
    GSAP timeline's volume keyframes are sampled; none of that is checked here: qa/rendered_audio.py
    compares the render's own audio with the mix these elements make, in every QA run and again at delivery. Of
    compositions/ only captions.html is read: the page may host no other file. The renderer is HyperFrames at whatever
    version `hyperframes@latest` fetches (engine_check.py records it in renders/engine.json), and this models the
    static parse of the version it was written against, 0.10.0. A tag hidden in a comment, in raw text or in <template> content,
    which the renderer skips, still counts here, so a hidden copy can stand in for an element the renderer then drops."""
    return film_audio(html, dur, impacts, taps)[1]


def sfx_problems(film, sounds):
    """Why the files behind admitted impact sounds (film_audio()'s first list) cannot play as checked: each must be a
    regular file inside the film folder with no link on its path, a .wav, .mp3 or .m4a whose bytes start as that format
    does (SFX_MAGIC) and that holds exactly one audio stream (the one measured is the one the renderer plays), decoded
    with the clip decoders pinned, and at most IMPACT_MAX_S long as decoded."""
    out = []
    for a in sounds:
        rel = a["src"]
        ext = os.path.splitext(rel)[1].lower()
        demux = SFX_DEMUXERS.get(ext)
        if not demux:
            out.append(f"the impact sound {rel}: must be a {', '.join(SFX_DEMUXERS)} file")
            continue
        limit = int((IMPACT_MAX_S + SFX_PADDING_S) * SR) * 4
        pinned = ["-f", demux, "-protocol_whitelist", "file", "-codec_whitelist", CLIP_CODECS]
        try:
            path = os.path.abspath(os.path.join(film, rel))
            if not SFX_MAGIC[ext](safe_io.read_bytes(path, film, SFX_MAX_BYTES)[:12]):
                raise ValueError(f"its bytes are not a {ext} file")
            status, streams = _capped(["ffprobe", "-v", "error", *pinned, "-select_streams", "a", "-show_entries", "stream=index",
                                       "-of", "csv=p=0", path], 4096)
            if status != 0:
                raise ValueError("it cannot be read with the pinned demuxer and decoders")
            if len(streams.split()) != 1:
                raise ValueError("it must hold exactly one audio stream")
            status, pcm = _capped(["ffmpeg", "-nostdin", "-v", "error", *pinned, "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn",
                                   "-ar", str(SR), "-ac", "2", "-f", "s16le", "pipe:1"], limit + 4)
        except (safe_io.UnsafePath, ValueError) as e:
            out.append(f"the impact sound {rel}: {e}"[:300])
            continue
        if status != 0 or not pcm:
            out.append(f"the impact sound {rel}: cannot be decoded as audio")
        elif len(pcm) > limit:
            out.append(f"the impact sound {rel}: the file plays over {IMPACT_MAX_S:g} s")
    return out


def film_page_problems(film, data, dur, impacts=(), taps=(), captions=None, layers=()):
    """film_audio_problems() for the bytes of a film's index.html, read whole (page_text), with each admitted impact
    sound's file checked (sfx_problems), the job's sound `layers` admitted and their files checked against the job's
    (sound_layers.file_problems), and `captions`, the bytes of its compositions/captions.html (None if absent),
    read the same way and checked (captions_problems)."""
    text, why = page_text(data)
    if why:
        return [why]
    sounds, placed, probs = film_audio_layers(text, dur, impacts, taps, layers)
    probs += sfx_problems(film, sounds)
    if placed:
        import sound_layers
        probs += sound_layers.file_problems(film, placed, layers, taps)
    if captions is not None:
        ctext, why = page_text(captions)
        probs += [f"{HOSTS['captions']}: {why}"] if why else captions_problems(ctext, [*FILM_AUDIO, *(a["id"] for a in sounds + placed)])
    return probs


def film_index_problems(film, dur, impacts=(), taps=(), layers=()):
    """film_page_problems() for <film>/index.html and its compositions/captions.html, each read through safe_io (no
    link, a regular file with one link): a file that cannot be read so is a problem. A film with no captions file has
    none checked: the renderer skips a host whose file is missing."""
    pages = []
    for rel in ("index.html", HOSTS["captions"]):
        path = os.path.join(film, rel)
        try:
            pages.append(safe_io.read_bytes(path, film, PAGE_MAX_BYTES + 1) if rel == "index.html" or safe_io.exists(path, film)
                         else None)
        except safe_io.UnsafePath as e:
            return [f"{rel} cannot be read safely: {e}"[:300]]
    return film_page_problems(film, pages[0], dur, impacts, taps, pages[1], layers)


def number(v):
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def _rows(v, name, cap):
    if v is None:
        return []
    if not (isinstance(v, list) and len(v) <= cap and all(isinstance(x, dict) for x in v)):
        raise ValueError(f'"{name}" has to be a list of at most {cap} objects')
    return v


def _kind(x):
    k, kinds = x.get("kind", "phone"), taps()
    if not (isinstance(k, str) and k in kinds):
        raise ValueError(f'a tap\'s "kind" must be one of {", ".join(kinds)} (no other tap sound exists)')
    return k


def _clip_file(x):
    f = x.get("file")
    if not (isinstance(f, str) and 0 < len(f) <= 300 and not os.path.isabs(f) and "\x00" not in f
            and ".." not in f.replace("\\", "/").split("/")):
        raise ValueError('a clip_audio "file" must be a path inside the output folder, relative to it')
    return f


def _shot_start(x, cuts, what):
    """The film second a plan row starts at: its shot's cut plus "after", inside that shot and before the logo cut."""
    shot, after = x.get("shot"), x.get("after", 0)
    if not (isinstance(shot, int) and not isinstance(shot, bool) and 1 <= shot <= len(cuts) - 2 and number(after) and after >= 0):
        raise ValueError(f'{what} needs "shot" (1 to {len(cuts) - 2}: a shot before the end card) and "after" (seconds, 0 or more)')
    t = cuts[shot - 1] + after
    if t >= cuts[shot]:
        raise ValueError(f"{what} in shot {shot} starts {after:g} s after its cut, past the shot's end")
    return round(float(t), 3)


def from_plan(plan):
    """{"taps": [...], "clip_audio": [...]} for timing.json from plan.json's own rows (only the keys the plan has)."""
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    out = {}
    if not isinstance(plan, dict) or (plan.get("taps") is None and plan.get("clip_audio") is None):
        return out
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(number(c) for c in cuts)):
        raise ValueError("plan.json needs cuts with a logo cut before its end")
    if plan.get("taps") is not None:
        out["taps"] = [{"t": _shot_start(x, cuts, "a tap"), "kind": _kind(x)} for x in _rows(plan["taps"], "taps", MAX_TAPS)]
        taps_of(out)
    if plan.get("clip_audio") is not None:
        out["clip_audio"] = []
        for x in _rows(plan["clip_audio"], "clip_audio", MAX_CLIPS):
            a, s, off = _shot_start(x, cuts, "a clip_audio window"), x.get("seconds"), x.get("clip_from", 0)
            out["clip_audio"].append({"from": a, "to": round(a + s, 3) if number(s) else None, "file": _clip_file(x), "clip_from": off})
        clips_of(dict(out, cuts=cuts))
    return out


def taps_of(T):
    """[(film second of the touch, kind)] from timing.json, in time order; ValueError for anything else."""
    out = []
    for x in _rows(T.get("taps"), "taps", MAX_TAPS):
        if not (number(x.get("t")) and x["t"] >= 0):
            raise ValueError('a tap needs "t": the film second of the touch')
        out.append((float(x["t"]), _kind(x)))
    out.sort()
    if any(b[0] - a[0] < MIN_TAP_GAP_S - 1e-9 for a, b in zip(out, out[1:])):
        raise ValueError(f"taps must be at least {MIN_TAP_GAP_S:g} s apart")
    return out


def clips_of(T):
    """[(from, to, file, clip_from)] from timing.json: each window CLIP_MIN_S to CLIP_MAX_S long, before the logo cut."""
    out = []
    logo = T["cuts"][-2]
    for x in _rows(T.get("clip_audio"), "clip_audio", MAX_CLIPS):
        a, b, off = x.get("from"), x.get("to"), x.get("clip_from", 0)
        if not (number(a) and number(b) and number(off) and a >= 0 and 0 <= off <= 36000
                and CLIP_MIN_S <= b - a <= CLIP_MAX_S and b <= logo):
            raise ValueError(f"a clip_audio window must run {CLIP_MIN_S:g} to {CLIP_MAX_S:g} s and end by the logo cut, "
                             'with "clip_from" 0 or more')
        out.append((float(a), float(b), _clip_file(x), float(off)))
    return sorted(out)


def tap_pcm(kind, b=None):
    """One tap sound as 48 kHz stereo signed 16-bit samples (interleaved bytes), from the brand's pinned file."""
    b = b or packs.run_brand()
    rel, sha, _ = taps(b)[kind]
    return stinger.pcm(packs.pack_file(b, rel), sha)


def tap_parts(rows, n, logo, b=None):
    """[(first sample, the sound as an (m, 2) array in -1..1)] for taps_of()'s rows in a film of n samples. A sound that
    would start before the film or run into the end-card stinger's silent bed is a ValueError."""
    import numpy as np
    b = b or packs.run_brand()
    pcm = {k: np.frombuffer(tap_pcm(k, b), dtype="<i2").reshape(-1, 2).astype(float) / 32768 for k in sorted({k for _, k in rows})}
    silent = stinger.place(logo, b)[2]
    hits = taps(b)
    out = []
    for t, k in rows:
        a0 = int(round((t - hits[k][2]) * SR))
        if a0 < 0 or a0 + len(pcm[k]) > min(n, int(silent * SR)):
            raise ValueError(f"the {k} tap at {t:g} s does not fit: its sound runs {a0 / SR:.2f} to {(a0 + len(pcm[k])) / SR:.2f} s "
                             f"and must sit inside the film and end by {silent:.2f} s, where the bed is silent for the stinger")
        out.append((a0, pcm[k]))
    return out


def _capped(cmd, limit):
    """(exit status, standard output) of `cmd`, reading at most `limit` bytes and then stopping it (status 0): nothing
    it writes is buffered past that, its standard error is dropped, it is given a bare PATH and no other variable, and it is killed
    after CLIP_TIMEOUT_S (a ValueError)."""
    exe = shutil.which(cmd[0])
    if not exe:
        raise ValueError(f"{cmd[0]} not found")
    late = []
    p = subprocess.Popen([exe, *cmd[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env={"PATH": os.defpath})

    def stop():
        late.append(1)
        p.kill()
    timer = threading.Timer(CLIP_TIMEOUT_S, stop)
    timer.start()
    try:
        data = p.stdout.read(limit)
        if len(data) >= limit:
            p.kill()
        status = p.wait()
    finally:
        timer.cancel()
        p.kill()
        p.stdout.close()
    if late:
        raise ValueError(f"took over {CLIP_TIMEOUT_S} s")
    return (0 if len(data) >= limit else status), data


def clip_pcm(film, rel, clip_from, seconds):
    """A staged clip's own audio for one window as 48 kHz stereo s16le bytes, or b"" when it has no audio track. The
    file is checked as every plain-step input is (inside the output folder, no link, regular, singly linked), bounded
    in size, and opened with the demuxer, protocol and decoders pinned as for its picture; the decode is bounded by
    the window's length (on the input and again on the output's sample count), by the bytes read from it and by a
    timeout."""
    top = safe_io.top_of(film)
    path = safe_io.check_input(os.path.join(top, rel), top, CLIP_MAX_BYTES)
    guard = ["-f", CLIP_DEMUXERS.get(os.path.splitext(path)[1].lower(), "mov"), "-protocol_whitelist", "file",
             "-codec_whitelist", CLIP_CODECS]
    n = int(seconds * SR)
    try:
        status, streams = _capped(["ffprobe", "-v", "error", *guard, "-select_streams", "a", "-show_entries", "stream=index",
                                   "-of", "csv=p=0", path], 4096)
        if status != 0:
            raise ValueError("cannot be read as a video clip")
        if not streams.strip():
            return b""
        status, pcm = _capped(["ffmpeg", "-nostdin", "-v", "error", *guard, "-ss", f"{clip_from:.3f}", "-t", f"{seconds:.3f}",
                               "-i", path, "-map", "0:a:0", "-vn", "-sn", "-dn", "-af", f"aresample={SR},atrim=end_sample={n}",
                               "-ar", str(SR), "-ac", "2", "-f", "s16le", "pipe:1"], n * 4)
        if status != 0:
            raise ValueError("its audio could not be decoded")
    except ValueError as e:
        raise ValueError(f"the clip {rel}: {e}") from None
    return pcm


def clip_parts(clips, voice, words, film):
    """[(first sample, the levelled clip audio as an (m, 2) array in -1..1 or None, a note)] for clips_of()'s rows.
    The level is fixed by rule (MU-11), so a check can build the same sound again: the clip's peak sits
    CLIP_UNDER_VOICE_PEAK_DB under the narration's peak, CLIP_WORD_DUCK_DB lower while a word is spoken (eased over
    CLIP_DUCK_RAMP_S), with CLIP_FADE_S fades at the window's edges. `voice` is the narration in -1..1, `words` the
    timing's words. None with a note when the clip has no audio track or its audio is silent in the window."""
    import numpy as np
    vpeak = float(np.abs(voice).max()) if len(voice) else 0.0
    spoken = []  # the spoken spans, merged where they touch, so the ducking's work is bounded by the window
    for s, e in sorted((float(w["start"]), float(w["end"])) for w in (words or [])[:MAX_WORDS]
                       if isinstance(w, dict) and number(w.get("start")) and number(w.get("end"))):
        if spoken and s <= spoken[-1][1]:
            spoken[-1] = (spoken[-1][0], max(spoken[-1][1], e))
        else:
            spoken.append((s, e))
    out = []
    for a, b, rel, off in clips:
        raw = clip_pcm(film, rel, off, b - a)
        x = np.frombuffer(raw[:len(raw) // 4 * 4], dtype="<i2").reshape(-1, 2).astype(float) / 32768
        peak = float(np.abs(x).max()) if len(x) else 0.0
        if not raw or peak < 1e-4 or vpeak <= 0:
            out.append((int(round(a * SR)), None, f"{rel}: " + ("no audio track" if not raw else "no sound in this window")))
            continue
        t = a + np.arange(len(x)) / SR
        duck = np.zeros(len(x))
        for s, e in spoken:
            i0, i1 = max(0, int((s - CLIP_DUCK_RAMP_S - a) * SR)), min(len(x), int((e + CLIP_DUCK_RAMP_S - a) * SR) + 1)
            if i1 > i0:
                tt = t[i0:i1]
                duck[i0:i1] = np.maximum(duck[i0:i1], np.clip((tt - s) / CLIP_DUCK_RAMP_S + 1, 0, 1) * np.clip((e - tt) / CLIP_DUCK_RAMP_S + 1, 0, 1))
        gain = vpeak * 10 ** (-CLIP_UNDER_VOICE_PEAK_DB / 20) / peak * 10 ** (-CLIP_WORD_DUCK_DB * duck / 20)
        gain *= np.clip((t - a) / CLIP_FADE_S, 0, 1) * np.clip((a + len(x) / SR - t) / CLIP_FADE_S, 0, 1)
        out.append((int(round(a * SR)), x * gain[:, None], None))
    return out


def bed_dip(bed, taps, parts):
    """(the per-sample gain for the bed, [{t, kind, dip_db}]): the music, never the operator's sound, dips under each
    bed_dips_under() sound only as deep as keeps bed and sound together below full scale, eased over BED_DIP_RAMP_S inside
    the sound's own start and end. `bed` is the ducked bed in -1..1. A sound the bed cannot make room for (it is at
    full scale by itself, or where the dip is still easing) is a ValueError."""
    import numpy as np
    lim = 32766 / 32768
    gain, dips, dip_kinds = np.ones(len(bed)), [], bed_dips_under()
    for (t, kind), (a0, s) in zip(taps, parts):
        if kind not in dip_kinds:
            continue
        k1 = min(len(bed), a0 + len(s))
        m, s = np.abs(bed[a0:k1]), np.abs(s[:k1 - a0])
        u = np.arange(k1 - a0) / SR
        w = np.clip(u / BED_DIP_RAMP_S, 0, 1) * np.clip(((k1 - a0) / SR - u) / BED_DIP_RAMP_S, 0, 1)
        over = (m + s) > lim
        need = float((((m + s - lim) / (m * w[:, None] + 1e-12))[over]).max()) if over.any() else 0.0
        if need > 1:
            raise ValueError(f"the bed cannot make room for the {kind} sound at {t:g} s: get a quieter master from the operator")
        gain[a0:k1] = np.minimum(gain[a0:k1], 1 - need * w)
        dips.append({"t": t, "kind": kind, "dip_db": round(20 * math.log10(max(1 - need, 1e-6)), 2)})
    return gain, dips


def track(parts, n):
    """The (n, 2) sum of tap_parts() or clip_parts() rows at their places."""
    import numpy as np
    y = np.zeros((n, 2))
    for row in parts:
        a0, s = row[0], row[1]
        if s is not None:
            m = min(len(s), n - a0)
            y[a0:a0 + m] += s[:m]
    return y


def main(argv=None):
    """List a film page's audio elements as a browser reads them, for QA-3's remix by hand: one JSON object per line,
    then any problem reading the page (exit 1)."""
    import argparse
    import json
    ap = argparse.ArgumentParser(description=main.__doc__)
    ap.add_argument("--page", required=True, help="the film's index.html")
    p = os.path.abspath(ap.parse_args(argv).page)
    try:
        text, why = page_text(safe_io.read_bytes(p, os.path.dirname(p), PAGE_MAX_BYTES))
    except safe_io.UnsafePath as e:
        text, why = None, f"{p} cannot be read safely: {e}"
    tags, probs = page_audio(text) if text is not None else ([], [why])
    for kind, a in tags:
        if kind == "audio":
            print(json.dumps(a, sort_keys=True))
    for x in probs:
        print("problem: " + x)
    return 1 if probs else 0


if __name__ == "__main__":
    raise SystemExit(main())
