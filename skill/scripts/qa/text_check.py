#!/usr/bin/env python3
"""Scripted text checks (standard library only). Exit 1 when any check fails.

  python3 text_check.py brief <BRIEF.md>
      every brief-template section is present, the House taste section is filled, no en or em dash anywhere, the
      Recommended shot list carries a voiceover line for every shot, the last one the brand's close line (SW-7), the
      first one keeping each word-order rule's order when it names both words, the House taste section's Names policy line says
      which names the film says and shows, using three or more real words (names-policy, SW-13), and the brand's rules on
      the shot lines
  python3 text_check.py script <film dir>
      TC-4, PT-9, EL-1 and the brand's script rules on user_script.txt alone (the script step, before any voice
      exists), and SW-12 (words-per-second): the words of every script paragraph but the close, over the seconds on
      plan.json from its first phrase onset to where the name line ends (1.0 s ahead of the logo cut), no higher than the budget,
      the voice reference's max_words_per_s (the active story's first, otherwise the pack's; with --job the job's story);
      a brand with no budget passes with the rate reported, and a missing plan.json, or one narration.py would not place
      as it reads (plan_speech), fails "not measured" while there is one
  python3 text_check.py brief|script|film <BRIEF.md or film dir> --kept-script
      when the job file says the film is older or reuses approved audio, its approved script stays: the row of each
      brand rule marked kept_exempt passes, marked not checked, as do SW-12, SW-13 and spoken-copy (--before-sw8,
      the flag's earlier name, does the same)
  python3 text_check.py film <film dir>
      TC-4  no en or em dash (U+2013, U+2014) anywhere in the script, captions or text on screen
      PT-9  no amount of money anywhere in the script, captions or text on screen
      TC-1  caption words equal the script words, in order; no caption group strands one last word
      EL-1  no call-to-action wording
      and the brand's rules (pack.json "rules"), one row each, by check type:
      required-line           one line says the rule's phrases in that order (brief, script, film)
      required-onscreen-text  the on-screen text carries one of the rule's forms (film)
      closing-sequence        part close: the last script paragraph is the close line, either form of a written
                              join being the same line (script, film); part name: the final sentence ahead of the
                              close is "<lead> <item name>." ("<item name>." with an empty lead) (brief, script,
                              film), with --job the item's name when one is known (packs.item)
      written-form            neither the brief nor the script, the captions as shown or the text on screen writes a
                              written join's spoken form (brief, script, film); with --kept-script a failed row is
                              also listed under "warnings"
      avoided-words           no shot line, script paragraph, on-screen text or caption uses any word or
                              phrase on the list (brief, script, film)
      word-order              an opening line (the first shot line or script paragraph) that names both of
                              the rule's words says its first word first (brief, script, film)
  and, in film mode, spoken-copy (the written-form rule's id): the script portion of every speech input
  (script-spoken.txt in full; prompt.txt below its direction) under voice-work/ equals the script but for the written joins and letter
  case; a film with no TTS input fails it
The brand's close row and then its word-order rows come first and its other rows after them, in the pack's order; a brand with no rules gets
the base rows alone. The rules are read from the skill's pack tree (packs.rules()), never from the output folder.
Every mode also lists under "warnings" (never a failure) each shared beat of the script template (packs.template():
references/script-template.md with the brand's beats and, with --job <job file>, those of the job's active feature
modules, else every module's) that no script paragraph or shot line keeps word for word (SW-9), except the name beat,
which the name rule fails instead; --kept-script lists none. run_qa.py lists them again against the template of the
job's active features. With --job the rules are the job's (packs.rules: its active story's and feature modules'),
else the default story's. Every mode takes --brand <pack>, the job's brand pack (packs.json's default when omitted).
Prints {"checks": [{"id", "rule", "pass", "detail"}], "failed": [...], "warnings": [{"id", "rule", "detail"}]}.
"""
import html
import json
import math
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import packs  # noqa: E402
import safe_io  # noqa: E402

DASH = re.compile("[\u2013\u2014]")
MONEY = re.compile(r"(\$\s?\d|\d[\d,.]*\s?(dollars?|usd|bucks)\b|\b(thousand|million)[- ]dollar|\bdollars?\b|£\s?\d|€\s?\d)", re.I)
CTA = re.compile(r"\b(sign up|visit (us|our)|call us|contact us|learn more|get started|book a demo|download (it|the app) (now|today)|scan to)\b", re.I)
SECTIONS = ["Product map", "Main flows", "Audience and key messages", "Video-worthy moments", "Recommended shot list",
            "Brand inputs", "Asset inventory", "Source tags", "Open questions", "House taste", "Next step"]


def word_order(r, opening):
    """A word-order rule's row: an opening line that names both of the rule's words says `first` before `then`."""
    a, b = r["params"]["first"], r["params"]["then"]
    f, t = (re.search(rf"\b{x}", opening or "", re.I) for x in (a, b))
    ok = not (f and t and t.start() < f.start())
    detail = f"the opening line says {b} before {a}" if not ok else f"{a} before {b}" if f and t else "the opening does not name both"
    return {"id": r["check"], "rule": r["rule"], "pass": ok, "detail": detail}


def word_order_rows(rs, opening):
    return [word_order(r, opening) for r in rs if r["type"] == "word-order"]


def words(text):
    return " ".join(re.findall(r"[a-z0-9']+", (text or "").lower()))


def in_order(phrases, text):
    """Each phrase found after the end of the one before it: one linear search per phrase, never a backtracking
    pattern, since the script is step-agent text."""
    at = 0
    for p in phrases:
        m = p.search(text, at)
        if not m:
            return False
        at = m.end()
    return True


def required_line(r, lines):
    """A required-line rule: one line says the rule's phrases in order; case and punctuation are free."""
    phrases = [re.compile(rf"\b{re.escape(p)}\b") for p in r["params"]["phrases"]]
    ok = any(in_order(phrases, words(ln)) for ln in lines)
    said = r["params"]["line"]
    return {"id": r["check"], "rule": r["rule"], "pass": ok,
            "detail": f"says '{said}'" if ok else f"no line says '{said}' ({r['rule']})"}


def onscreen_text(r, screen):
    """A required-onscreen-text rule: the on-screen text, its runs of white space made one space, carries one of the
    rule's forms (case-insensitively)."""
    shown = re.sub(r"\s+", " ", screen or "").lower()
    forms = r["params"]["forms"]
    ok = any(f.lower() in shown for f in forms)
    return {"id": r["check"], "rule": r["rule"], "pass": ok,
            "detail": "on screen" if ok else f"no '{forms[0]}' in the on-screen text ({r['rule']})"}


TEMPLATE_LINE = packs.TEMPLATE_LINE


def joins_of(r):
    return (r or {}).get("params", {}).get("joins") or []


def close_row(r, paras):
    """A closing-sequence close part: the last script paragraph is the close line, either form of each written join
    being the same line."""
    last = paras[-1] if paras else ""
    j = joins_of(r)
    return {"id": r["check"], "rule": r["rule"], "pass": packs.written(last, j) == packs.written(r["params"]["line"], j),
            "detail": last}


def named_product(lines, said):
    """The item name an earlier line gives between said["from"] and said["to"] ("this is the <name>. one tap ..."), or
    "" when no line says it or the rule names no such line: the text between the two, so a name with its own dots
    ("U.S. Open") stays whole. One str.find per line."""
    if not said:
        return ""
    frm = said["from"] + " "
    for ln in lines:
        low = ln.lower()
        i = low.find(frm)
        j = low.find(said["to"], i) if i >= 0 else -1
        if j > i:
            name = ln[i + len(frm):j].strip().rstrip(".!?,").strip()
            if name:
                return name
    return ""


def last_sentence(before, lead):
    """The text's last line, or from its last ". <lead> " on when that line starts another sentence: the unit the name
    rule reads, so a name's own dots ("St. Jude", "U.S. Open") never split it."""
    seg = before[before.rfind("\n") + 1:].strip()
    if seg.startswith(lead):
        return seg
    p = max(seg.rfind(f"{c} {lead}") for c in ".!?")
    return seg[p + 2:] if p >= 0 else seg


def lead_of(r):
    return r["params"]["lead"] + " " if r["params"]["lead"] else ""


ARTICLES = ("the", "a", "an")


def starts_with_word(name, word):
    """True when the job's item name starts with `word` (never the name an earlier line says): an
    article that is part of the name ("The Harbor Pass") is the name, not a lead."""
    return bool(name) and name.split()[0].lower() == word.lower()


def bare_sentence(before, expected):
    """The text's last line, or its end from where the expected name starts a sentence ("... story. <name>."): the unit
    an empty-lead name rule reads. With no expected name, or one the line does not end on as its own sentence, the
    whole line."""
    seg = before[before.rfind("\n") + 1:].strip()
    tail = f"{expected}." if expected else ""
    if tail and seg.lower().endswith(tail.lower()):
        head = seg[:len(seg) - len(tail)].rstrip()
        if not head or head[-1] in ".!?":
            return seg[len(seg) - len(tail):]
    return seg


def closing_name(r, lines):
    """(where the close starts or -1, the text before it, its last sentence, the name that sentence gives after the
    lead or "") for a closing-sequence name part. Either form of a written join reads the same."""
    j = joins_of(r)
    close, lead = packs.written(r["params"]["close"], j), lead_of(r)
    text = packs.written("\n".join(lines), j)
    at = text.rfind(close)
    before = text[:at].rstrip() if at >= 0 else ""
    if lead:
        sentence = last_sentence(before, lead)
    else:
        sentence = bare_sentence(before, r["params"].get("item_name") or named_product(lines, r["params"].get("said")))
    name = sentence[len(lead):-1].strip() if sentence.startswith(lead) and sentence.endswith(".") else ""
    return at, before, sentence, name


def name_line(r, lines):
    """A closing-sequence name part: the final sentence ahead of the close is "<lead> <item name>.", the same name the
    rule's earlier line says when it says one, and the item's name when the rule carries one (item_name). Read with find, rfind and str.split only, never a backtracking pattern,
    since the lines are step-agent text."""
    p = r["params"]
    lead = lead_of(r)
    at, before, sentence, name = closing_name(r, lines)
    said = named_product(lines, p.get("said"))
    if at < 0:
        detail = f"no close line '{p['close']}' to name the item before"
    elif not name or len(name.split()) > p["max_words"] or not (name[0].isupper() or name[0].isdigit()):
        detail = (f"the line ahead of the close is {(sentence or before[-80:])!r}, not the item's name line '{lead}"
                  f"<item name>.' ({r['rule']}: the last thing said before the close)")
    elif not lead and name.split()[0].lower() in ARTICLES and not starts_with_word(p.get("item_name"), name.split()[0]):
        detail = (f"the name line is {sentence!r}: this story's name line is the name alone, '<item name>.', with no "
                  f"article before it unless the job's item name starts with one; set item.name for a title that "
                  f"begins with an article ({r['rule']})")
    elif said and words(name) != words(said):
        detail = f"the name line says '{lead}{name}.' but an earlier line names {said!r} ({r['rule']}: the same name again)"
    elif p.get("item_name") and words(name) != words(p["item_name"]):
        detail = f"the name line says '{lead}{name}.' but the item is named {p['item_name']!r} ({r['rule']}: the item's name)"
    else:
        return {"id": r["check"], "rule": r["rule"], "pass": True, "detail": sentence}
    return {"id": r["check"], "rule": r["rule"], "pass": False, "detail": detail}


GROUPS_LINE = "var GROUPS = "


def caption_display(captions_html):
    """The caption words as the film shows them: the GROUPS line scripts/film/captions.py writes into
    compositions/captions.html, written joins applied. None when that line is missing, cannot be read or is not the
    only one (a second could be the one the film shows)."""
    i = captions_html.find(GROUPS_LINE)
    if i < 0 or captions_html.find(GROUPS_LINE, i + 1) >= 0:
        return None
    line = captions_html[i + len(GROUPS_LINE):].split("\n", 1)[0].strip().rstrip(";")
    try:
        groups = json.loads(line)
    except ValueError:
        return None
    if not isinstance(groups, list):
        return None
    return " ".join(str(w.get("text", "")) for g in groups if isinstance(g, dict) for w in g.get("words") or []
                    if isinstance(w, dict))


def written_form(r, texts, has_captions=False):
    """A written-form rule: a written join stays a single word everywhere it appears in writing (texts: [(where, text)]: the brief,
    the script, text on screen, the captions as shown). Spoken forms belong only in the speech input, which a plain
    step writes from the script (spoken_copy.py). A film with caption words whose shown captions could not be read or
    hold no words fails: what the viewer reads was not checked."""
    captions = dict(texts).get("captions")
    if has_captions and not (captions or "").strip():
        return {"id": r["check"], "rule": r["rule"], "pass": False,
                "detail": "caption_groups.json has words but compositions/captions.html is missing, its GROUPS line cannot "
                f"be read or is not the only one, or it holds no words: build it with scripts/film/captions.py ({r['rule']})"}
    joins = r["params"]["joins"]
    found = []
    for j in joins:
        spaced = re.compile(r"\b" + r"\s+".join(re.escape(w) for w in j["spoken"].split()), re.I)
        where = [name for name, txt in texts if spaced.search(txt or "")]
        if where:
            found.append(f"'{j['spoken']}' as two words in the {' and '.join(where)} text ({r['rule']}: written, {j['written']} "
                         "is a single word)")
    return {"id": r["check"], "rule": r["rule"], "pass": not found,
            "detail": "; ".join(found) if found else f"{', '.join(j['written'] for j in joins)} written as one word"}


def avoided_words(r, texts):
    """An avoided-words rule: no text (texts: [(where, text)]) uses a word or phrase on the list, as whole words, case,
    punctuation and hyphens free ("tamper-proof" is "tamper proof"). One str.find per word and text."""
    found = []
    for w in r["params"]["words"]:
        want = f" {words(w)} "
        where = [name for name, txt in texts if want in " " + words((txt or "").replace("’", "'")) + " "]
        if where:
            found.append(f"'{w}' in the {' and '.join(where)}")
    return {"id": r["check"], "rule": r["rule"], "pass": not found,
            "detail": f"says {'; '.join(found)} ({r['rule']})" if found else "none said"}


SPOKEN_FILES = ("script-spoken.txt", "prompt.txt")


def spoken_copy(r, film_dir, paras):
    """spoken-copy: each TTS input in voice-work/ (SPOKEN_FILES) holds the script's paragraphs but for the written
    joins and letter case: script-spoken.txt exactly those paragraphs, prompt.txt (Gemini) its last len(paras), the
    voice direction above them. Editing some other word by hand, a dropped or an added paragraph fails, and so does a film
    with no TTS input at all ("not measured": the film always has a voice, written by spoken_copy.py under scripts/audio/).
    Older films and reused approved audio keep the approved voice: its failed row is a warning (kept_script)."""
    joins = joins_of(r)
    found, checked = [], []
    want = [re.sub(r"\s+", " ", p) for p in paras]
    for name in SPOKEN_FILES:
        path = os.path.join(film_dir, "voice-work", name)
        if not safe_io.exists(path, film_dir):
            continue
        checked.append(name)
        got = packs.paragraphs(safe_io.read_text(path, film_dir))
        if name != "script-spoken.txt":
            got = got[len(got) - len(want):] if len(got) >= len(want) else got
        if len(got) != len(want) or not all(packs.same_spoken(a, b, joins) for a, b in zip(got, want)):
            at = next((i for i, (a, b) in enumerate(zip(got, want)) if not packs.same_spoken(a, b, joins)),
                      min(len(got), len(want)))
            found.append(f"voice-work/{name} differs from user_script.txt at script paragraph {at + 1} (only the written "
                         "joins and letter case may differ; spoken_copy.py under scripts/audio/ produces it)")
    if not checked:
        found.append(f"not measured: the film has no TTS input ({' or '.join('voice-work/' + n for n in SPOKEN_FILES)}): "
                     "spoken_copy.py, under scripts/audio/, produces it from user_script.txt")
    return {"id": "spoken-copy", "rule": r["rule"], "pass": not found,
            "detail": "; ".join(found) if found else f"{', '.join(checked)}: the script, its joins spoken"}


def template_beats(text=None):
    """[(id, line, fixed pieces)] for each shared beat of a script template (packs.template(): '<id>: <line>' lines;
    this run's brand with every feature module's beats when text is None): the line split at its <slots>, each piece
    in words() form. Lines whose id starts with 'event' are the event's own and are skipped."""
    text = packs.template() if text is None else text
    beats = []
    for ln in text.splitlines():
        t = TEMPLATE_LINE.match(ln.strip())
        if t and not packs.EVENT_BEAT.match(t.group(1)):
            beats.append((t.group(1), t.group(2), [w for w in map(words, re.split(r"<[^<>]*>", t.group(2))) if w]))
    return beats


def keeps(pieces, text):
    """Each piece found as whole words after the one before it: one str.find per piece, linear in the text."""
    text, at = " " + words(text.replace("’", "'")) + " ", 0
    for p in pieces:
        i = text.find(f" {p} ", at)
        if i < 0:
            return False
        at = i + len(p) + 1
    return True


HARD_CHECKED_BEATS = ("name",)


def template_warnings(lines, text=None):
    """SW-9: a warning for each shared beat of the script template (template_beats(text)) that no line keeps word for
    word (missing or reworded), so the reviewer sees each departure. The name beat's only fixed word is its lead, which
    any line keeps, so it is left out here: the brand's name rule fails a script without it. Either form of each of
    the brand's written joins keeps the same words."""
    try:
        beats = template_beats(text)
        joins = packs.written_joins()
    except (OSError, ValueError, safe_io.UnsafePath, packs.PackError) as e:
        return [{"id": "script-template", "rule": "SW-9", "detail": f"the script template could not be read: {e}"}]
    if not beats:
        return [{"id": "script-template", "rule": "SW-9", "detail": "the script template lists no shared beats"}]
    lines = [packs.written(ln, joins) for ln in lines]
    return [{"id": f"script-template:{bid}", "rule": "SW-9",
             "detail": f"no line keeps the template's '{line}' (missing or reworded: list the departure and its reason)"}
            for bid, line, pieces in beats if bid not in HARD_CHECKED_BEATS
            and not any(keeps([words(packs.written(p, joins)) for p in pieces], ln) for ln in lines)]


HOUSE_TASTE = re.compile(r"^##\s+\d+\.\s+House taste\s*$(.*?)(?=^##\s|\Z)", re.M | re.S)
stated_reason = packs.stated_reason


def opt_out(r, brief_txt):
    """(off, reason) from the House taste section's line whose bold label starts with a required-tap rule's opt_out
    ("**<opt_out> (<rule>):** off - <reason>"; the pack holds opt_out to at least 8 characters): on unless that line
    says off. The reason is "" unless stated_reason accepts it."""
    line = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\*\*" + re.escape(r["params"]["opt_out"]) + r"[^*\n]*\*\*:?[ \t]*(.*)$", re.I | re.M)
    m = HOUSE_TASTE.search(brief_txt or "")
    e = line.search(m.group(1)) if m else None
    v = re.match(r"off\b[\s:-]*(.*)", e.group(1).strip(), re.I) if e else None
    if not v:
        return False, ""
    return True, stated_reason(v.group(1))


NAMES_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\*\*Names policy[^*\n]*\*\*:?[ \t]*(.*)$", re.I | re.M)


def names_policy(brief_txt):
    """SW-13: the House taste section has a "**Names policy (SW-13):**" line saying, in three or more real words
    (not a <placeholder>), which names the film says and shows and which it leaves out."""
    m = HOUSE_TASTE.search(brief_txt or "")
    e = NAMES_LINE.search(m.group(1)) if m else None
    value = e.group(1).strip() if e else ""
    slot = re.search(r"<[^<>\n]*>", value)
    said = "" if slot else stated_reason(value)
    detail = (f"stated: {said[:120]}" if said else
              f"the Names policy line still holds the template's {slot.group(0)[:60]}: write the film's own policy"
              if slot else "the House taste section's Names policy line says nothing yet"
              if e else "the House taste section has no Names policy line")
    return {"id": "names-policy", "rule": "SW-13", "pass": bool(said), "detail": detail}


PLAN_MAX_S = 600  # the longest film length_s allows: a cut past it is not a plan, whatever the row would make of it


def plan_speech(plan, paras, close=True):
    """(words, seconds, why): SW-12's measure, before any take exists. The words are counted from the script itself
    (paras, user_script.txt's paragraphs): every paragraph but the close (with close, the final paragraph, said over the
    end card). The seconds run from the first phrase onset to the name line's end, NAME_HOLD_S ahead of the logo cut
    (SW-10), as the plan.json the script step wrote gives them. The plan is checked as narration.py places it (phrase_groups): phrases in
    script order, each on a line 1..len(paras), the first on line 1, line numbers and onsets never going back, every
    onset at 0 s or later; a paragraph with no phrase of its own is spoken in the window of the one before. Cuts rise,
    the last within PLAN_MAX_S; every phrase of a counted paragraph starts before the logo cut and, with close, the
    close's at or after it. why says what is wrong ("not measured: ..."), else None; the plan never chooses which
    words count."""
    import stinger
    bad = lambda why: (None, None, f"not measured: {why}")  # noqa: E731
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    phrases = plan.get("phrases") if isinstance(plan, dict) else None
    num = lambda x: type(x) in (int, float) and math.isfinite(x)  # noqa: E731
    if not paras:
        return bad("the script has no paragraph")
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(num(c) for c in cuts)):
        return bad("plan.json needs cuts (numbers) with a logo cut before its end")
    if cuts[0] < 0 or any(b <= a for a, b in zip(cuts, cuts[1:])) or cuts[-1] > PLAN_MAX_S:
        return bad(f"plan.json's cuts must rise from 0 s or later and end by {PLAN_MAX_S} s")
    if not (isinstance(phrases, list) and phrases and all(isinstance(p, dict) and type(p.get("line")) is int
                                                         and num(p.get("at")) for p in phrases)):
        return bad("plan.json needs phrases, each {line, at}")
    n_par = len(paras)
    out = [p["line"] for p in phrases if not 1 <= p["line"] <= n_par]
    if out:
        return bad(f"plan.json names line {out[0]}, and the script has {n_par} paragraphs")
    if phrases[0]["line"] != 1:
        return bad("plan.json's first phrase is not on the script's first paragraph")
    if any(p["at"] < 0 for p in phrases):
        return bad("plan.json has a phrase before 0 s")
    if any(b["line"] < a["line"] or b["at"] < a["at"] for a, b in zip(phrases, phrases[1:])):
        return bad("plan.json's phrases go back in the script or in time")
    logo = cuts[-2]
    spoken = n_par - 1 if close else n_par
    if close and n_par < 2:
        return bad("the script has no paragraph before its close")
    late = [p["line"] for p in phrases if p["line"] <= spoken and p["at"] >= logo]
    if late:
        return bad(f"plan.json starts line {late[0]} no earlier than the logo cut ({logo:g} s)")
    if close and not any(p["line"] == n_par for p in phrases):
        return bad("plan.json places no phrase for the close, so it would be spoken before the logo cut")
    if close and any(p["at"] < logo for p in phrases if p["line"] == n_par):
        return bad(f"plan.json starts the close before the logo cut ({logo:g} s)")
    start, end = phrases[0]["at"], logo - stinger.NAME_HOLD_S
    if end - start <= 0:
        return bad(f"plan.json's first phrase onset ({start:g} s) is not before the name line's end ({end:g} s)")
    n = sum(len(words(p).split()) for p in paras[:spoken])
    return n, round(end - start, 2), None


def words_per_second(f, paras, ref, close=True, plan=None):
    """SW-12: the script's words per spoken second (plan_speech, on the film's plan.json) against the budget, the
    voice reference's max_words_per_s (ref: packs.voice_reference(): the active story's first, otherwise the pack's). A
    brand that sets no budget passes with the rate reported. close: the brand has a close line (the script's last
    paragraph, not counted). plan: the film's parsed plan.json when the caller already has it (it is not read again)."""
    budget, src = ref.get("max_words_per_s"), (ref.get("from") or {}).get("max_words_per_s")
    row = lambda ok, detail: {"id": "words-per-second", "rule": "SW-12", "pass": ok, "detail": detail}  # noqa: E731
    pf = os.path.join(f, "plan.json")
    try:
        if plan is None:
            plan = safe_io.read_json(pf, f) if safe_io.exists(pf, f) else None
    except (OSError, ValueError, safe_io.UnsafePath) as e:
        plan = None
        why = f"not measured: plan.json could not be read: {e}"
    else:
        why = None if plan is not None else "not measured: no plan.json (the script step writes it with the script)"
    n = secs = None
    if why is None:
        n, secs, why = plan_speech(plan, paras, close)
    if why:
        return row(budget is None, f"{why} (budget {budget:g} words per spoken second, {src})" if budget is not None
                   else f"{why}; the brand pack sets no budget")
    rate = round(n / secs, 2)
    said = f"{rate:g} words per spoken second ({n} words over {secs:g} s, plan.json)"
    if budget is None:
        return row(True, f"{said}; the brand pack sets no budget")
    return row(rate <= budget, f"{said}, budget {budget:g} ({src})" + ("" if rate <= budget else
                                                                         ": cut words or lengthen the film (PA-2)"))


BRIEF_ITEM_MAX = 1024 * 1024  # a brief longer than this names no item: the parse stays bounded
ITEM_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?\*\*Item:?\*\*:?[ \t]*(.*)$", re.I | re.M)


def brief_item(rs, brief_txt):
    """{name, noun} the brief gives the item: the name its product name line says (the brand's closing-sequence name
    rule on the shot list's lines, when that row passes) and the noun on its House taste section's "**Item:**" line (up
    to a ".", ";", "(" or " - "); each None when the brief gives none that item.name or item.noun would accept, and both
    for a brief over BRIEF_ITEM_MAX characters."""
    if len(brief_txt or "") > BRIEF_ITEM_MAX:
        return {"name": None, "noun": None}
    r = packs.rule_of(rs, "closing-sequence", "name")
    lines = shot_lines(brief_txt or "")[1]
    name = closing_name(r, lines)[3] if r and name_line(r, lines)["pass"] else None
    m = HOUSE_TASTE.search(brief_txt or "")
    e = ITEM_LINE.search(m.group(1)) if m else None
    noun = re.split(r"[.;(]| - ", e.group(1), maxsplit=1)[0].strip() if e else None
    return {"name": name if packs.name_ok(name) else None, "noun": noun if packs.noun_ok(noun) else None}


def recorded_opt_out(state):
    """(off, reason) of the opt-out the brief approval recorded in state.json, checked again here because step agents
    are able to edit state.json: off only when it is literally true, the reason only when stated_reason accepts it."""
    rec = state.get("required_tap_opt_out") if isinstance(state, dict) else None
    if rec is None and isinstance(state, dict):
        # a state.json an earlier version of the brand's pack wrote, before promo.py load_state moved its key
        old = packs.compat_state_keys(packs.run_brand()).get("required_tap_opt_out")
        rec = state.get(old) if old else None
    rec = rec if isinstance(rec, dict) else {}
    off = rec.get("off") is True
    return off, stated_reason(rec.get("reason")) if off else ""


def required_tap(r, plan, off=False, reason=""):
    """A required-tap rule: a tap of the rule's kind from fraction from_share of the time before the logo cut, and before the cut (the
    film's first tap not counted when skip_first), unless the approved brief turned the beat off with a reason (off,
    reason: opt_out of that brief)."""
    p = r["params"]
    row = lambda ok, detail: {"id": r["check"], "rule": r["rule"], "pass": ok, "detail": detail}  # noqa: E731
    if off:
        return row(bool(reason), f"turned off in the brief: {reason}" if reason else
                   "the brief turns the beat off with no stated reason (a few words saying why)")
    import house_sounds
    cuts = plan.get("cuts") if isinstance(plan, dict) else None
    if not (isinstance(cuts, list) and len(cuts) >= 3 and all(house_sounds.number(c) for c in cuts)):
        return row(False, "plan.json: needs cuts (numbers) with a logo cut before its end")
    logo = cuts[-2]
    try:
        taps = sorted((x["t"], x["kind"]) for x in house_sounds.from_plan(plan).get("taps", []))
    except (ValueError, KeyError, IndexError, TypeError) as e:
        return row(False, f"plan.json: {e}")
    a, b = p["from_share"]
    kind = p["kind"]
    late = [t for t, k in (taps[1:] if p["skip_first"] else taps) if k == kind and logo * a / b <= t < logo]
    return row(bool(late), f"{kind} tap at {late[0]:g} s" if late else
               f"no {kind} tap between {logo * a / b:.1f} s and the logo cut at {logo:g} s"
               + (" (the first tap does not count)" if p["skip_first"] else ""))


def norm(w):
    return re.sub(r"[^a-z0-9']", "", w.lower().replace("’", "'"))


def visible_text(index_html):
    body = re.sub(r"(?is)<(script|style|template)[^>]*>.*?</\1>", " ", index_html)
    body = re.sub(r"(?s)<!--.*?-->", " ", body)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


def is_close(r):
    return r["type"] == "closing-sequence" and r["params"]["part"] == "close"


def modes(r):
    """The modes a brand rule's row is checked in (none for a rule another script checks)."""
    if r["type"] == "closing-sequence":
        return ("script", "film") if is_close(r) else ("brief", "script", "film")
    return {"required-line": ("brief", "script", "film"), "required-onscreen-text": ("film",),
            "written-form": ("brief", "script", "film"), "avoided-words": ("brief", "script", "film"),
            "word-order": ("brief", "script", "film")}.get(r["type"], ())


def brand_rows(rs, mode, lines, screen="", shown=None, has_captions=False, written=None):
    """The rows of the brand's text rules for `mode`, in the pack's order, the close part's left out (close_row).
    avoided-words reads the lines (and in film mode the captions as shown and the text on screen); written-form reads
    `written`, [(where, text)], when given (the brief's whole text), else the same texts."""
    said = [("brief" if mode == "brief" else "script", "\n\n".join(lines))]
    if mode == "film":
        said += [("on-screen", screen), ("captions", shown)]
    out = []
    for r in rs:
        if mode not in modes(r) or is_close(r) or r["type"] == "word-order":
            continue
        if r["type"] == "required-line":
            out.append(required_line(r, lines))
        elif r["type"] == "required-onscreen-text":
            out.append(onscreen_text(r, screen))
        elif r["type"] == "closing-sequence":
            out.append(name_line(r, lines))
        elif r["type"] == "avoided-words":
            out.append(avoided_words(r, said))
        else:
            out.append(written_form(r, said if written is None else written, has_captions))
    return out


def brief(path, rs=None, export=None):
    return brief_and_lines(path, rs, export)[0]


def brief_and_lines(path, rs=None, export=None):
    """(the brief's checks, its shot-list VO lines, which the script template is checked against). rs: the brand's
    rules (packs.rules() when None)."""
    rs = packs.rules() if rs is None else rs
    out = os.path.dirname(os.path.abspath(path))  # the brief sits at the top of the output folder
    txt = safe_io.read_text(path, out)
    checks = []
    heads = re.findall(r"^##\s+\d+\.\s+(.+)$", txt, re.M)
    for s in SECTIONS:
        ok = any(h.strip().lower().startswith(s.lower()) for h in heads)
        checks.append({"id": f"section:{s}", "rule": "brief-template", "pass": ok, "detail": "present" if ok else "missing"})
    m = HOUSE_TASTE.search(txt)
    filled = bool(m and re.search(r"[A-Z]{2}-\d+", m.group(1)))
    checks.append({"id": "house-taste-filled", "rule": "Step 2", "pass": filled, "detail": "cites rule ids" if filled else "no rule ids cited"})
    checks.append(names_policy(txt))
    d = DASH.findall(txt)
    checks.append({"id": "no-dashes", "rule": "TC-4", "pass": not d, "detail": f"{len(d)} em/en dashes"})
    sig = table_rows(txt, "Signature brand assets")
    names = [r[0] for r in sig if r and r[0] and not r[0].startswith("<")]
    checks.append({"id": "signature-assets", "rule": "PT-8", "pass": bool(names) and all(len(r) >= 4 and r[1] and r[3] for r in sig),
                   "detail": names or "no Signature brand assets rows (name, media key or file, staging, must-appear window)"})
    rec = " ".join(" ".join(r) for r in table_rows(txt, "Recreate in code")).lower()
    redrawn = [n for n in names if n.lower() in rec]
    checks.append({"id": "brand-assets-not-recreated", "rule": "PT-6", "pass": not redrawn,
                   "detail": f"named brand graphics listed to recreate: {redrawn}" if redrawn else "none recreated"})
    eroot = export or out
    sj = os.path.join(export or os.path.join(out, "sources", "db"), "sections.json")
    if safe_io.exists(sj, eroot):
        labels = sorted({(x.get("label") or x.get("key") or "").strip() for x in safe_io.read_json(sj, eroot) or []} - {""})
        cov = " ".join(" ".join(r) for r in table_rows(txt, "Demo coverage")).lower()
        missing = [lb for lb in labels if lb.lower() not in cov]
        checks.append({"id": "demo-coverage", "rule": "PA-4", "pass": not missing,
                       "detail": f"demo sections not in the Demo coverage table: {missing}" if missing else f"{len(labels)} sections listed"})
    col, lines = shot_lines(txt)
    close = packs.rule_of(rs, "closing-sequence", "close")
    checks.append(shot_list_vo(col, lines, close["params"]["line"] if close else None, joins_of(close)))
    checks += word_order_rows(rs, lines[0] if lines else "")
    checks += brand_rows(rs, "brief", lines, written=[("brief", txt)])
    return checks, lines


def shot_lines(txt):
    """(the VO column's index or None, the VO line of every shot) from the Recommended shot list.
    Scanned here because table_rows stops at a bold line, which a brief may have between the heading and the table."""
    m = re.search(r"^##\s+(?:\d+\.\s+)?Recommended shot list.*?$(.*?)(?=^##\s|\Z)", txt, re.M | re.S)
    table = []
    for line in (m.group(1).splitlines() if m else []):
        line = line.strip()
        if line.startswith("|"):
            table.append([c.strip() for c in line.strip("|").split("|")])
        elif table:
            break
    head = table[0] if table else []
    col = next((i for i, h in enumerate(head) if h.upper().startswith("VO")), None)
    rows = [r for r in table[1:] if not all(re.match(r"^:?-+:?$", c) for c in r)]
    return col, [r[col] if col is not None and col < len(r) else "" for r in rows]


def shot_list_vo(col, lines, close=None, joins=()):
    """The shot list's VO column is the finished script: at least 3 shots, a line in every one, the last the brand's
    close line when it has one (either form of each written join)."""
    empty = [i + 1 for i, v in enumerate(lines) if not v]
    if col is None:
        detail = "no shot list table with a VO column"
    elif len(lines) < 3:
        detail = f"{len(lines)} shots: a shot list has at least 3"
    elif empty:
        detail = f"shots with no VO line: {empty}"
    elif close is not None and packs.written(close, joins) not in packs.written(lines[-1], joins):
        detail = f"the last shot's line is not the close '{close}'"
    else:
        return {"id": "shot-list-vo", "rule": "SW-7", "pass": True, "detail": f"{len(lines)} shots, each with a line"}
    return {"id": "shot-list-vo", "rule": "SW-7", "pass": False, "detail": detail}


def table_rows(txt, title):
    """The rows of the markdown table under a heading or bold label containing `title`."""
    m = re.search(r"^(?:#+\s*|\*\*)" + re.escape(title) + r".*?$(.*?)(?=^#|^\*\*|\Z)", txt, re.M | re.S)
    if not m:
        return []
    rows = []
    for line in m.group(1).splitlines():
        line = line.strip()
        if line.startswith("|") and not re.match(r"^\|[\s|:-]+\|$", line):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows[1:]


def film(f, rs=None):
    return film_and_lines(f, rs)[0]


def film_and_lines(f, rs=None):
    """(the film's checks, user_script.txt's paragraphs, which the script template is checked against). rs: the
    brand's rules (packs.rules() when None)."""
    rs = packs.rules() if rs is None else rs
    checks = []
    f = os.path.abspath(f)  # the script and audio plain steps run this: every film file is read through safe_io
    script = safe_io.read_text(os.path.join(f, "user_script.txt"), f)
    paras = [p.strip() for p in script.split("\n\n") if p.strip()]
    cg = {"groups": []}
    if safe_io.exists(os.path.join(f, "caption_groups.json"), f):
        cg = safe_io.read_json(os.path.join(f, "caption_groups.json"), f)
    cap_words = [w["text"] for g in cg["groups"] for w in g["words"]]
    screen = ""
    if safe_io.exists(os.path.join(f, "index.html"), f):
        screen = visible_text(safe_io.read_text(os.path.join(f, "index.html"), f))
    shown = None
    if safe_io.exists(os.path.join(f, "compositions", "captions.html"), f):
        shown = caption_display(safe_io.read_text(os.path.join(f, "compositions", "captions.html"), f))
    for name, txt in (("script", script), ("captions", " ".join(cap_words)), ("on-screen", screen)):
        d = DASH.findall(txt)
        checks.append({"id": f"dashes:{name}", "rule": "TC-4", "pass": not d, "detail": f"{len(d)} em/en dashes"})
        mo = [m.group(0) for m in MONEY.finditer(txt)]
        checks.append({"id": f"money:{name}", "rule": "PT-9", "pass": not mo, "detail": ", ".join(mo) or "none"})
        c = [m.group(0) for m in CTA.finditer(txt)]
        checks.append({"id": f"cta:{name}", "rule": "EL-1", "pass": not c, "detail": ", ".join(c) or "none"})
    joins = joins_of(packs.rule_of(rs, "written-form") or packs.rule_of(rs, "closing-sequence", "close"))
    want = [norm(w) for w in packs.written(script, joins).split() if norm(w)]
    got = [norm(w) for w in packs.written(" ".join(cap_words), joins).split() if norm(w)]
    checks.append({"id": "captions-match-script", "rule": "TC-1", "pass": want == got,
                   "detail": "word for word" if want == got else f"script {len(want)} words, captions {len(got)}; first difference at word "
                   + str(next((i for i, (x, y) in enumerate(zip(want, got)) if x != y), min(len(want), len(got))))})
    stranded = [g["text"] for i, g in enumerate(cg["groups"]) if len(g["words"]) == 1 and i > 0
                and cg["groups"][i - 1].get("frame") == g.get("frame") and not re.search(r"[.?!,]$", cg["groups"][i - 1]["text"])]
    checks.append({"id": "no-stranded-word", "rule": "TC-1", "pass": not stranded, "detail": ", ".join(stranded) or "none"})
    close = packs.rule_of(rs, "closing-sequence", "close")
    if close:
        checks.append(close_row(close, paras))
    checks += word_order_rows(rs, paras[0] if paras else "")
    checks += brand_rows(rs, "film", paras, screen, shown, any(norm(w) for w in cap_words))
    wf = packs.rule_of(rs, "written-form")
    if wf:
        checks.append(spoken_copy(wf, f, paras))
    return checks, paras


SCRIPT_BASE_IDS = ("dashes:script", "money:script", "cta:script", "words-per-second")
KEPT_SCRIPT_FLAGS = ("--kept-script", "--before-sw8")  # --before-sw8: the flag's earlier name


def kept_exempt(rs):
    """The check ids of the brand rules that older films and reused approved audio are not held to: its approved script is
    older than them. Never a base row's id, whatever the rules say."""
    return {r["check"] for r in rs if r["kept_exempt"] and "check" in r} - packs.base_row_ids()


def kept_script(checks, rs):
    """Older films and reused approved audio keep the approved script: its kept_exempt rows pass, marked not
    checked."""
    exempt = kept_exempt(rs) | {"spoken-copy", "words-per-second", "names-policy"}
    return [dict(c, **{"pass": True, "detail": "not checked (approved script kept: an older film, or audio "
                       f"reuse): {c['detail']}"}) if c["id"] in exempt else c for c in checks]


def job_template(job, mode, path):
    """The script template of the job's active feature modules (packs.template) for a brief (BRIEF.md in the output
    folder) or a film folder (<out>/videos/<film>), or None with no job (every module's beats). Interactively,
    the export pin comes from the output folder's state.json; headless mode never reads it."""
    if job is None:
        return None
    try:
        return packs.template(job, *job_inputs(mode, path))
    except packs.PackError:
        return None


def job_inputs(mode, path):
    """(state, output folder) for a brief (BRIEF.md in the output folder) or a film folder (<out>/videos/<film>): the
    output folder's state.json in an interactive run, {} in headless mode, which never reads it."""
    path = os.path.abspath(path)
    out = os.path.dirname(path) if mode == "brief" else os.path.dirname(os.path.dirname(path))
    state = {}
    sj = os.path.join(out, "state.json")
    if not packs.headless() and os.path.isfile(sj):
        try:
            state = json.loads(safe_io.read_text(sj, out))
        except (OSError, ValueError, safe_io.UnsafePath):
            state = {}
    return (state if isinstance(state, dict) else {}), out


def with_item_name(rs, job, mode, path):
    """rs with the job's item name (packs.item) on the brand's closing-sequence name rule; rs as a job-less run would see it."""
    r = packs.rule_of(rs, "closing-sequence", "name")
    if job is None or r is None:
        return rs
    state, out = job_inputs(mode, path)
    try:
        r["params"]["item_name"] = packs.item(job, state, None, out)["name"]
    except packs.PackError:
        pass
    return rs


def main():
    import argparse
    ap = argparse.ArgumentParser(add_help=False)
    packs.brand_arg(ap)
    ap.add_argument("--export-dir", default=None, help="the export folder holding sections.json (default <out>/sources/db)")
    ap.add_argument("--job", default=None, help="the job file: the script template warnings (SW-9) follow its active "
                                                "feature modules (default: every module's beats)")
    b, rest = ap.parse_known_args(sys.argv[1:])
    packs.select_cli(b.brand, b.project)
    job = None
    if b.job:
        jf = os.path.abspath(b.job)
        try:
            job = json.loads(safe_io.read_text(jf, os.path.dirname(jf)))
            if not isinstance(job, dict):
                raise ValueError("not a JSON object")
            packs.select_job(job)
        except (OSError, ValueError, packs.PackError, safe_io.UnsafePath) as e:
            sys.exit(f"--job: {e}")
    argv = [sys.argv[0], *rest]
    flags = argv[3:]
    if len(argv) < 3 or argv[1] not in ("brief", "film", "script") or flags not in ([], *([f] for f in KEPT_SCRIPT_FLAGS)):
        sys.exit(__doc__)
    try:
        rs = with_item_name(packs.rules() if job is None else packs.rules(job, *job_inputs(argv[1], argv[2])), job,
                            argv[1], argv[2])
    except packs.PackError as e:
        sys.exit(f"brand pack: {e}")
    export = os.path.abspath(b.export_dir) if b.export_dir else None
    checks, lines = brief_and_lines(argv[2], rs, export) if argv[1] == "brief" else film_and_lines(argv[2], rs)
    if argv[1] == "script":  # SW-12: before any take, from the plan.json the script step wrote
        try:
            ref = packs.voice_reference() if job is None else packs.voice_reference(job, *job_inputs("script", argv[2]))
        except packs.PackError as e:
            sys.exit(f"brand pack: {e}")
        checks.append(words_per_second(os.path.abspath(argv[2]), lines, ref,
                                        packs.rule_of(rs, "closing-sequence", "close") is not None))
    warnings = [] if flags else template_warnings(lines, job_template(job, argv[1], argv[2]))
    if flags:
        held = {r["check"] for r in rs if r["type"] == "written-form" and r["kept_exempt"]}
        warnings = [{"id": c["id"], "rule": c["rule"], "detail": f"a kept script: {c['detail']}"} for c in checks
                    if c["id"] in held and not c["pass"]]
        checks = kept_script(checks, rs)
    if argv[1] == "script":  # before any voice or captions exist: the script lines only
        keep = set(SCRIPT_BASE_IDS) | {r["check"] for r in rs if "script" in modes(r)}
        checks = [c for c in checks if c["id"] in keep]
    failed = [c["id"] for c in checks if not c["pass"]]
    print(json.dumps({"checks": checks, "failed": failed, "warnings": warnings}, indent=1, ensure_ascii=False))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
