# BRIEF.md template

Copy this structure. Section order matters less than every section being present (`scripts/qa/text_check.py brief` checks them): the build step reads the brief (also staged as `capture/extracted/visible-text.txt`), and the operator reads it to decide what to make. Write in plain language a marketer can use; keep file paths in citations, not in prose.

Source tags (use exactly these words so the operator can scan them): `code`, `docs`, `roadmap`, `vision`, `deck`, `marketing`, `design`, `drive`, `material`, `site`, `operator`. A citation is `[tag: path]`, e.g. `[code: app/routes/catalog.tsx]`, `[roadmap: docs/plans/phasing.md]`. A claim with several sources lists them all. Tags describe where something came from; they are not a verdict on it.

```markdown
# Promo brief - <Product or company name>

**Video intent:** <product demo | sales / vision | operator's own words>  - <one line on what that means for this video>
**Project:** <absolute path>   **Extra sources:** <folders / Drive folder / URL, or none>
**Generated:** <YYYY-MM-DD> by promo-video (skill commit <settings.json skill_version>)

## 1. Product map
<2-4 sentences: what this is, for whom, in plain language.>

| Product / surface | What it is for (plain language) | Who uses it | Sources |
|---|---|---|---|
| ... | ... | ... | [code: ...] [docs: ...] |

## 2. Main flows
For each flow that matters to the story: numbered steps a viewer could follow, each step cited.

### <Flow name> (<product>)
1. <step> [code: ...]
2. <step> [docs: ...]
Per-client variants or flags that change this flow: <...> [code: ...]

## 3. Audience and key messages
- **Audience:** <who the video speaks to>
- **Pain / desire:** <...>
- **Promise (one line):** <...>
- **Key messages** (3-5), each with its source:
  1. <message> [deck: ...]
- **Proof points:** <metrics, logos, customers, demos, with sources>
- **CTA:** <none unless the operator asked for one (house taste EL-1)>

## 4. Video-worthy moments
Per product (a product-map row, not a single screen), 3-6 moments that would look great on screen. A product with fewer than 3 goes into a related group or a closing "Also worth a shot" line. For each: what the viewer sees, why it lands, source tag, and how it would be shown (reuse asset / recreate in code / live footage or AI video).

### <Product>
1. **<Moment>** - <what is on screen> - <why it lands> [tag: path] - <reuse | recreate | footage>

### Demo coverage
Every section the demo has, by label (read from `sections.json`, found in the job's `sources.export_dir` or else `sources/db/`), and what the film does with it: the shot that shows
it, or the reason it is left out. A promo keeps every beat the demo supports unless the reason says otherwise (house
taste PA-4); `text_check.py brief` fails a section that is not listed.

| Demo section (label) | In the film: shot # | Or left out because |
|---|---|---|

A two-sided item: say what happens on its back (what plays there, or the line about it), or that the back is not shown
(PT-12: no turn-over for its own sake).

### Reference study (CL-3)
The approved films the brand pack names as references (`reference_films`) are the bar. Shot by shot, what each does that this film also does (props
beside the phone, counters, plaques, label lists, floating cards, title cards, camera moves, pair shots between
phone-only runs), and the shot of this film that does it. No shot here is one centred phone for its whole length, and
no phone-only run is longer than about 6-8 s.

| Approved film, shot | What it does | This film: shot # and how |
|---|---|---|

## 5. Recommended shot list
The recommended first promo: length, aspect, arc, then one row per shot. Arc and beat names come from `references/story.md`. The VO / on-screen line column is the finished voiceover script: one line per shot, written here from the sources and sized to the length, the last the brand's close line as the brand writes it; the script step uses it word for word, and text_check.py brief fails a shot with no line. When the brand pack declares a word-order rule, an opening line that names both of its words says them in its order (text_check.py brief rejects the reverse). The brand pack's line rules hold here too (its rules.md; text_check.py brief fails a shot list that breaks one). The lines start from the job's script template (`references/script-template.md`): each shared beat in its template words, only its slots and the free beats written for this film (SW-9; text_check.py brief warns when a shared beat is kept by none of the lines). Right before the end card comes the shot of the item's name line, in the wording the active story's name rule gives (the name used in the opening tap beat), with the story's closing shot as its On screen (see The closing beat in the script-template reference); the line begins once the shot settles, and the shot stays on screen 1.0 s longer than the line. After it: the end card shot, where the bumper fades up while the held shot goes to black, and the brand's close line (SW-10; text_check.py brief fails a shot list when the name line is not the final line ahead of the close). Lines use the brand's own spelling throughout, spoken ones too, so every written join keeps its written form; the spoken form lives only in the speech input.

On screen is the shot's composition: what sits beside or around the phone, named by its real demo art (a media key or a capture file), never the phone alone for the whole shot (CL-3). Events on the words is the shot's event timeline (PA-5, PA-6): each phrase of the line, then what happens on it, e.g. `"Just plug it in": the cable clicks into the base, "* bulb included" in small text under the lamp; "no setup": a settings screen crossed out; "lights the whole desk": the beam sweeps across`. Each spoken idea gets one big visual rather than a thin pointer callout (the words are in the captions); a list line gets a screen or prop for each phrase; a phone that is awake shows its home screen or whichever screen is being talked about (PS-2); only an item's front unless something plays on its back (PT-12); named people each get a large real image on their name (CO-9); a connection line gets its counter (PT-14); a clip is listed only under the line that is about it (PA-7). When the pack's rules ask for an entry beat (PA-9), one shot late in the film, earlier than the close and its name line, shows the item opening a door reader. It is a `security` tap, carries the house sound for that kind of tap, and is never the film's first tap. It is on unless the House taste line below turns it off and gives a reason.

| # | Beat type | On screen (composition) | VO / on-screen line | Events on the words | Asset(s) | Source |
|---|---|---|---|---|---|---|

Optional: 1-2 alternative cuts in one line each (e.g. a 15s vertical teaser).

## 6. Brand inputs
- **Name / tagline:** <...> [source]
- **Colors:** <hex + role, e.g. #0B0F1A canvas, #C9A84C accent> [source]
- **Fonts:** <family + where used; note local font files if present> [source]
- **Logo files:** <best files and which background each suits>
- **Voice and tone:** <from brand guide or copy> [source]
- **Music (one line, MU-1, MU-3):** <the feel of the bed in a short phrase, e.g. soft acoustic warmth; or the operator's track>. The script step copies it to `music-work/vibe.txt` for a generated bed. Never a song, an artist or a riff (MU-7).
- **Voice brief (VO-8):** <the read in a few words, for the music above and the item's audience (whose audience the voice reference names: the active story's reference, else the pack's; if neither, the Audience line), e.g. calm and steady over a light acoustic bed, for people setting up a home office>. Never angry, never lilting. Each sample's speaking rate and pitch are measured at audition and set against the voice reference's (`voice-samples/<voice>.audition.json`).
- **Per-client theming:** <if the product is white-labelled, which client looks exist>
- **Film look (client half, CL-2):** <the client's face, ink, accent and ground colours from settings.json look.client, each with its theme key; the atmosphere in one line with its source>. The brand's half is fixed (the brand pack's look document, `settings.json` `look.fixed.spec`).

## 7. Asset inventory
Three groups, after the signature assets. Every reusable item is also copied into `capture/assets/` and listed in `capture/extracted/asset-descriptions.md` by the same file name.

**Signature brand assets** (required, PT-8): every named brand graphic the film must show as the demo's own file (a
feature's icon, a sponsor or client mark, a badge). Name each by its media key exactly as the export folder's `media.json` has
it, or as `file:<asset id>` (from the job's supplemental_manifest) or `file:<absolute path>` (inside the job's read-only
supplemental input folders) for an operator upload; a path in the output folder (sources/, capture/) is refused. `stage_assets.py --brief` reads this table
itself (no key is ever typed into a command) and copies each (from the export folder, or the named input) into `capture/assets/` with its sha256; QA takes the
list of required assets from this table, not from the builder's plan, and checks that the film loads that file (or a
`prep_brand_icon.py` cut that re-running the tool reproduces) and that the art is visible during the time it is listed for. A named brand graphic is never in the
"Recreate in code" table (PT-6).

| Name | Media key or file | Staging reference | Must appear (shot or seconds) |
|---|---|---|---|
| Glow Fan icon | media:feature-icon | the approved placeBrandIcon staging | from just after the Glow Fan tap |

**Reusable as-is**
The demo's own clips are staged in capture/clips/ and listed with their frames in clips.json.
| File (capture name) | What it shows | Source path | Tag |
|---|---|---|---|

**Live screen captures** (a standard input for a demo promo: every phone screen the film shows, captured from the live
demo at 390x844, device scale factor 3, into a read-only supplemental folder before the brief; SKILL.md Step 1)
| Screen | Capture file | Route or how to reach it | Shot # |
|---|---|---|---|

A real asset a staging script could not fetch (a refused or skipped row, a vault photo, a poster, a clip) is staged as a
supplemental input and listed here with its file; it is never drawn as a stand-in (PT-6).

**Third-party marks** (a store icon or another vendor's mark used as a visual, PA-5): the vendor's own official artwork,
fetched from the vendor's own servers, with the source URL and sha256 recorded in a file beside it; never redrawn.
| Mark | File | Source URL | sha256 |
|---|---|---|---|

**Client marks** (PT-16): the client's own logo, from the job inputs or the source deck, otherwise the official website of the client,
with the source URL and sha256 recorded beside the file; never assembled from type or cut out of an app's interface, and shown
unaltered, without any plate or box behind it. A year changed at the operator's request is a new file beside the original,
with its own row, shown full size for approval. No mark may run into the edge of its own file (PT-17).
| Client mark | File | Source (job input, deck page or official URL) | sha256 | Edited from (year changes only) |
|---|---|---|---|---|

**Impact events** (MU-9): every burst, slam or reveal hit in the shot list, with the designed sound that lands with it;
and none of them lands on the word that follows. **Overlaps** (CO-11): where props overlap in a burst or a fly-off, which is in front.
| Shot # | Event | Sound | In front (when props overlap) |
|---|---|---|---|

**Prize and connection moments** (MO-5): the only places where a pop-in that overshoots, with a burst in client colours, is allowed.
| Shot # | Moment (prize or connection) | Pop-in and burst |
|---|---|---|

**Recreate in code** (UI screens, diagrams, charts, motion that HTML can redraw cleanly)
| Item | Why recreate rather than reuse | Reference file(s) |
|---|---|---|

**Needs live footage or AI video** (physical actions, hardware, real places and people)
| Item | Why | Suggested approach |
|---|---|---|

## 8. Source tags
A table of every source drawn from, so the operator can see at a glance what is shipped code and what is plan, vision or sales material.

| Tag | Sources used | What they contributed |
|---|---|---|

## 9. Open questions for the operator
Only questions whose answer would change the video (audience, which product leads, a missing logo, a website to capture, footage availability). 3-8 items.

## 10. House taste
Required. Which rules bind this promo, drawn from `references/house-taste.md`, from the brand pack's `rules.md` and the `rules.md` of each active feature module, so the build and QA steps build and check against them. A Names policy line is mandatory; without one, `promo.py done <job> brief` and the brief mode of `text_check.py` both fail the brief, as they do or with one that still holds the template's `<...>`.

- **Binding rules by area:** <area: rule id - one line on how it applies here>, e.g. Composition: CO-1 - the item and phone form one centred group in every pair shot
- **Operator-approved deviations:** <rule id - what changes - the operator's reason and date>, or none
- **Client notes that apply:** <from the brand pack's `clients.md`>, or none
- **<label> (<rule id>):** for each active module whose required tap the pack lets a brief turn off (its rule's `opt_out` label, PA-9): on, or off - <the reason in a few words, e.g. the demo has no entry feature; "none", "tbd" and "n/a" do not count as reasons>. An off counts only when the operator approves the brief at its review stop (with that stop off the beat stays on, unless a resume payload approves the brief by name, ideally in the form `{artifact_sha256, target}`): changing it later needs the brief approved again
- **Names policy (SW-13):** <which names the film says aloud and shows (the client, any venue or event, people, sponsors, places, the item), each spelled the way the client's material or the demo data spells it; which it leaves out and why; how a long name is shortened>
- **Item:** <what the item is, in lowercase words, e.g. lamp or art print>. Once the operator approves the brief, this noun and the name the product's name line says (SW-10) are the item's for the rest of the run, unless the job sets `item.noun` or `item.name`
- **Earlier approved promo for this demo (SW-7):** <each approved line kept, changed or dropped, with the reason>, or none
- **Script template (SW-9):** <every way the script departs from the template reference, i.e. a shared beat dropped, added, moved or reworded, with its reason>, or none

## 11. Next step
The settings the build will use, from `settings.json` (voice and direction, music source, length target, cuts, page name and access, builder models) and the job file path. The run stops next at the review gates the job has on (SKILL.md Review gates); if every gate is off, it carries on until there is a render to watch (RP-1).
```
