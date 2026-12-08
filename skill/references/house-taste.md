# House taste

The standing taste for product promos: rules learned from operators' corrections on approved films, each binding a new promo without the operator having to say it again. This file holds the base rules, which bind every brand. A brand pack adds its own rules and notes, and each of its feature modules adds the rules of its feature (below).

## Using this file

- **Who reads it.** Every step of this skill: the brief writer (Step 1), who copies the rules binding this promo into the "House taste" section of the brief; the builder at every build and revision round (Steps 4-5), which obeys it; and the QA step (Step 6), which checks the contact sheet and the render against it before the review stop and before delivery, reporting each check as measured.
- **Where the rules are.** Three places, one rule id each: this file (the base rules); the brand pack's `rules.md` (`packs/<brand>/rules.md`: the rules of that brand, and what it contributes to a base rule, such as its reference films, its spoken forms and its close line); and the `rules.md` of each of the brand's feature modules (`packs/<brand>/features/<id>/rules.md`), which applies to a film only during the time its demo has that module active. A step's `reads` lists the base file and the brand's file always, and each active module's file once the brief's fetch part is done. A rule id this file cites but does not define (such as SW-8 or MU-10) is the brand pack's or a feature module's.
- **Where the rules came from.** Each base rule's origin (the promo and the operator's words) is in the brand pack's ledger, `ledger.md`; the pack's corrections ledger, `corrections.md`, lists every correction in order and where it landed. The client notes (anything that held for a single client or a single stretch of time) are the pack's `clients.md`.
- **Rule ids** (`PT-1`, `CO-2`, ...) are stable; cite them in the brief and in check reports.
- **The item.** Where a rule says "the item" (SW-10, PT-12, MO-7, CO-4 and others) it means the film's item, whatever it is: its noun is the job's `item.noun`, failing that the Item line of the approved brief, failing that the pack's default noun; its name is the job's `item.name`, failing that whatever name the approved brief's line naming the product uses (SW-10). Never a slug, template or label. `<output_dir>/pack.json` shows both, and the script template's beats name the item by them (`{item.noun}`, `{item.name}` in the pack's text).
- **Perceptual rules state the outcome and the visual check first.** The numbers are the recorded reference from the brand pack's approved reference films (1920x1080 landscape unless marked vertical), not the only spec. Scale them to the canvas. "About" means the sources recorded a range or a rounded value.
- **Overrides.** When the operator explicitly overrides a rule for one promo, record it in that promo's BRIEF.md "House taste" section with the reason and date. Do not edit a rules file for a one-promo override.
- **Extending it.** When the operator gives a correction that should hold for every future promo, add a rule in the right area with the next free id and an apply-and-check line: here when it holds for every brand, in the brand pack's `rules.md` when it holds for that brand, in a feature module's `rules.md` when it holds for that feature. Its origin (the promo, with a brief word-for-word quote, or a note that the operator was never quoted) is kept in the brand pack, with one line added to the pack's `corrections.md`. A later correction that reverses an earlier one replaces the rule; the latest round is the taste.
- **Known limitation: no agent has listened to the audio.** The films these rules come from were judged for sound only by measurement and transcription. Audio rules are therefore enforced by the measurements below plus operator audition pages (RP-6); never claim an audio check passed "by ear".

## Staging and product truth

**PT-1 Show the real mechanic, never a convenient one.**
- Apply and check: stage every interaction the way the product actually works, from its flows and data. For a tap-to-read product, a phone touches the item; a hand-over between two people shows one person's phone tapping an item that belongs to someone else, never item against item. Check each tap shot against the product flow in the brief.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-2 Make the physical action visible and say it.**
- Apply and check: when the line tells the viewer to do something physical, the picture shows it happening (a phone visibly meets the item) and the line says what does it and what happens (the phone, and the tap), not an abstract ring animation.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-5 One phone carries every app screen; no finger.**
- Apply and check: a single user's journey is one phone whose screen changes; never a row of phones. No finger and no tap ripple on the phone (tap rings on the item at contact are fine). Check the contact sheet: never more than one phone in frame.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-6 Use the product's real assets; find them before asking; never invent them.**
- Apply and check: icons, logos, item art and screens come from the product's own data and media (DB rows, demo asset folders, storage buckets, the live app) before the repo, and before asking the operator. Prefer SVG or transparent PNG at the highest resolution. If none exists, stop and report what was searched; do not draw a stand-in. Record the source path or row for every hero asset. `stage_assets.py` copies the demo's art and screens from the export folder the brand pack's source adapter filled, each only while its bytes still have the sha256 the export recorded; a canvas-drawn or code-drawn stand-in for a named asset fails, and `run_qa.py` takes the required assets from the brief's Signature brand assets table and checks that each texture is the staged file, or a `prep_brand_icon.py` cut that re-running the tool on the staged file reproduces, then matches the staged art on screen. A crop from a screen image or a mockup is a stand-in, not the asset: look for the row in the demo's own media first.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-7 Build each promo from its own product's features.**
- Apply and check: beats come from what this product or demo actually enables. Which beats a promo has follows this demo's features: a shared beat of the script template (SW-9) is kept, in the template's words, when the demo has its feature and dropped when it does not, and the event's own lines come from this demo's features in its own words (SW-7). A previous promo for a different product or demo is otherwise a reference for structure, pacing and quality, not for its event lines or its look. The brief lists which template beats were dropped and why. An approved promo for this same demo is different: its script is the starting point for the event's own lines (SW-7).
- Origin: the brand pack's ledger (`ledger.md`).

**PT-8 A shared feature is staged the same way in every promo.**
- Apply and check: if approved staging already exists for a feature in an earlier promo (e.g. its logo icon spinning up at the confirmation), reuse that staging with this product's own art. The brief says which earlier promo and which shot it is copying. The brief's section 7 Signature brand assets table is required (name, media key or file, staging reference, must-appear window); a "recreate" line for a named brand graphic is a defect. Feature brand icons are placed with `placeBrandIcon()` from the stage kit, as approved; `run_qa.py` then has to see each icon while its window lasts (via `asset_onscreen.py`, scoring 0.55 or more).
- Origin: the brand pack's ledger (`ledger.md`).

**PT-9 No money figures unless the operator asks.**
- Apply and check: no prize or price amount in narration, captions or anything the video adds (use "grand prize" style wording). Amounts baked into a real app screen may stay; list each one in the report. Check every caption and overlay string.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-10 Open on the human moment the line describes.**
- Apply and check: when an opening line names a real-world moment, show that moment as a concrete human image. Search the supplied material first ("filenames lie": look at each image); generate it only if nothing fits.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-11 Generated people and scenes read as real and generic.**
- Apply and check: the frame is the point of view the line implies (a selfie is the selfie itself, not someone photographing a selfie taker); subjects are lit, not flat silhouettes; crowds vary in build, hair, clothing and age even seen from behind, and still match the audience; no identifiable real people, no logos, trademark lettering or readable text. Inspect every candidate at full size for warped hands, faces, phones and text, and reject failures. Offer a labelled contact sheet of options and allow parts of different options to be combined.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-12 Front only, unless something plays on the back.**
- Apply and check: an item's back is kept out of the film unless a line talks about it or a clip plays there: no turn-over for its own sake, no front-and-back pair, no back as a prop or a card. When nothing happens on the back, every shot stays on the front and the freed time goes to what the line is about. This supersedes PA-4's earlier turn-over sentence and the habit of opening on a front-and-back pair. The brief's Demo coverage table says, for a two-sided item, what plays on the back or that the back is not shown; when a cut note takes a back that is a Signature brand asset out of the film, the qa-plan records it (`removed_assets`, `qa.md`). Check the contact sheet and every strip: any frame showing a back has a clip playing there, or a line that concerns it.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-13 A brand mark on the stage has clean edges.**
- Apply and check: a logo or icon placed on the stage has no white fringe and no white specks around it. Find a clean transparent source first (the demo's own media rows and repo files, the row an approved film used); else cut it with `prep_brand_icon.py`, whose `--defringe` (on by default) gives the soft edge and the transparent pixels around it the art's own edge colour instead of the white ground. Check the mark at 2x zoom on the dark stage in the render, at its largest and while it turns. `run_qa.py` warns when a required asset's texture carries a pale rim (`icon_fringe.py`; its limits are provisional, so the 2x look is the check).
- Origin: the brand pack's ledger (`ledger.md`).

**PT-15 No AI-generated video.**
- Apply and check: no generated video clip goes into a promo: not for a tap shot, not for a cold open, not for a human moment. The skill has no step that offers one, no brief proposes one and nothing is spent on a video model, unless, for that promo, the operator requests generated video afresh and approves the spend first. Generated still images stay under PT-10 and PT-11; an approved reference film's opening clip made before this ruling keeps it. The tests that led here, what they cost and the truth check a take would have to pass are recorded in the brand pack that ran them (its `ai-footage.md`). Check the brief's asset inventory and the film's assets: no generated clip.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-16 Client marks are taken from the client's official source and is used as it is.**
- Apply and check: never build a client's mark from lettering, and never crop it out of app chrome or a screenshot. Look in the job inputs and the source deck first, then on the client's official site, and record the URL and the file's sha256 beside the file. Use the mark as it is: no plate, box or panel behind it, no redrawing, and only the part the operator names. The only permitted edit is one the operator asks for, saved as a new file beside the original and shown full size for approval before it goes into the film. Check the brief's brand-assets table: every client mark has its source URL and sha256, and an edited mark has its own row naming the original.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-17 Art is never cut by its own file edge.**
- Apply and check: a logo or mark exported or trimmed too tight is cut along a straight line (the bottom of its lettering, one side of a shield) and no staging puts that back. The brief step runs `art_edge.py` on every staged PNG or WebP image with an alpha channel (one whose opaque pixels reach all four sides is a full-frame capture, not a mark, and is left alone) and warns, naming the file and the side, when opaque pixels (alpha over about 10 percent, 3 or more in a row) touch the image border; the fix is an untrimmed source with clear space on every side, replacing the source slot the warning names. Then check each screen and logo card in the film for the same clipping (RP-3).
- Origin: the brand pack's ledger (`ledger.md`).

**PT-18 The film may show what the demo does not do yet; keep alternative staging switchable.**
- Apply and check: a film may stage a flow the live demo does not have yet (no "not yet built" caveat, as everywhere). Where the client may choose between two stagings, keep both behind one flag in `src/film.js` (a constant such as `STAGING_B`), so the client's choice is a quick re-render, not a rebuild.
- Origin: the brand pack's ledger (`ledger.md`).

**PT-19 The product lands before the first spoken word.**
- Apply and check: the opening shows what the product answers, not on the product sitting still: the product arrives (it moves or comes on screen), lands with a designed sound, and is settled on screen by 4 s and before the first spoken word. Check: `qa-plan.json` `opener` `{object}` names the traced product; the `opener` row of `run_qa.py` (in `timing_checks.py`) fails any film whose product is still from the first frame, draws nothing or never moves, settles after 4 s or after the first word, or lacks an `impacts` entry no more than 0.3 s from its settle (an entry whose `kind` is ambience, music, a bed, a fade or a hand-off, or whose label starts with one of those words, is not one).
- Origin: the brand pack's ledger (`ledger.md`).

**PT-20 Marks never sit on an opaque box baked into the art.**
- Apply and check: a logo or icon that should sit on the stage is a transparent cut, never the flat black or white box its file was exported on (unless that box is the brand's own, which the brief says). Find a transparent source first, as for PT-13. `run_qa.py` warns (`baked-box`, `icon_fringe.py`) when a required asset's texture is opaque and its outer ring is one flat near-black or near-white while the art inside it is not; it is a warning, never a failure, and the look at the render is the check.
- Origin: the brand pack's ledger (`ledger.md`).

## Composition

**CO-1 One centred group, no empty centre.**
- Apply and check: the elements of a shot form one group centred on the frame: roughly equal outer margins, a clear, comfortable, consistent gap between elements (never touching or nearly touching) and no large empty void in the middle. Scale a prop down rather than push it to an edge. Measure each settled frame (left/right margin, gap, centre offset). Recorded landscape reference: a prop+phone pair at about 411/390 px outer margins with a gap of about 120-130 px; after the full pass, inner gaps 112-185 px.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-2 Side-by-side elements share a vertical centre, and that centre is the middle of the picture band.**
- Apply and check: items side by side (props, phone, title) share a vertical centre, and the group is centred between the top label (or frame top) and the caption top, with clear space above the caption. Recorded reference: group centre about y 480 while caption text starts at roughly y 959.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-3 A phone floating alone sits vertically centred above the captions.**
- Apply and check: the margin from frame top to phone top and the gap from phone bottom to caption top look balanced in every single-phone hold; shrink the phone slightly only if needed, keeping screens legible; props move with it. Reference recorded after the fix: 76-110 px at the top, 92-102 px from the bottom to the captions.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-4 Item to the left of the phone.**
- Apply and check: in an item-plus-phone shot in landscape, the physical item is placed to the left of the phone.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-5 Balance counts on both sides.**
- Apply and check: floating cards or props around a centre subject are balanced in number, size and stagger either side (two and two, not one and two). Perspective can make one side read smaller; check the frame, not the layout values.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-6 The subject of the words holds centre.**
- Apply and check: while a line is about one subject, that subject is centred (with its label); it glides aside only when the narration introduces the next items, ending balanced as a group. A phone that becomes the subject is fully centred by the line that features it.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-7 Nothing collides.**
- Apply and check: props, phone, labels and captions never overlap unintentionally, and nothing is cut off at the frame edge. Check the contact sheet and the transition strips, including mid-motion frames.
- Measured: name each object with the stage kit's `markProp` (the phone, the item, each card and graphic beside them). At each contact-sheet frame `run_qa.py` fails any closer than 3% of the frame to an edge (`prop-margins`) and two that overlap unless the overlap is declared (`prop-overlap`). A graphic added beside the phone goes into whatever clear space `clearSlot` (from the kit) finds; the no-app sign always comes from `makeNoAppSign` in the kit, never laid out by hand.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-8 Prop moments at full size.**
- Apply and check: at every tap and reveal the item and the phone fill the frame as a group; they never shrink to make room for each tap. Every tap and reveal is listed in `key_moments` of `qa-plan.json`, and `run_qa.py` measures the group width on mask frames (half the frame width or more; provisional until calibrated on the next approved film). Open the first tap on a title or label so it reads as an event.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-9 When the narration names people, show them big.**
- Apply and check: as soon as a line names people, the phone slides aside and a large image of each named person arrives, one per name, in spoken order, each on its own name (PA-5). Real demo images only: the person's own poster or thumbnail row, or a clean frame of their own clip (PT-6); no play-button overlay; a card may carry the name as the demo data spells it. A person with no usable real image is left out and reported, never replaced by someone else. Check the frame at each name: that person's card is on screen, larger than their thumbnail on the phone, and the group is balanced (CO-1, CO-5).
- Origin: the brand pack's ledger (`ledger.md`).

**CO-10 Props are never covered by the stage floor or the caption zone.**
- Apply and check: floors, ground glows and haze sheets are backdrops and nothing more: each is placed with `backdropDepth` from the stage kit, which sends its depth to the far plane, so no part of a prop that dips below or behind it is painted over. It keeps its own depth only while scenery stands on it, and goes back after. No prop is clipped or covered by the caption band or its scrim, in either cut; check every shot of the vertical, where the staging sits lower. `run_qa.py` fails a floor that did not go through `backdropDepth` (`stage-floor-depth`, read from the trace) and fails either cut when a prop reaches the caption scrim on a mask frame (`props-in-caption-zone`; the threshold is the scrim's own top edge, not yet calibrated against a film). The look is still the check: frames at every tap and every low prop, set beside the horizontal's.
- Origin: the brand pack's ledger (`ledger.md`).

**CO-11 Overlapping props have a named draw order.**
- Apply and check: when props overlap in a burst or a fly-off, the brief names which is in front, and the film draws them in that order. A prop flying off heads toward the camera and remains in front of all it passes until it has left the frame; it never flies away into the scene or slips behind the phone. Check the strip around each burst and fly-off against the brief's order.
- Origin: the brand pack's ledger (`ledger.md`).

## Length and pacing

**PA-1 Give every screen time to land.**
- Apply and check: every app screen holds settled and legible for about 2 s; every prop moment (counter, plaque, stamps, confirmation) for 1.5-2 s. Measure settled hold durations from the render and flag any under target.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-2 Length is the sum of the holds; drop a beat rather than rush it.**
- Apply and check: make time by inserting silences at phrase boundaries in the narration, never by rushing screens or speeding up the voice. If it still does not fit, drop the weakest screen. The brief's length is an estimate (default 60-75 s landscape); a film of about nine beats usually needs 66-75 s, more than a first plan tends to allow.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-3 A visual arrives on the words describing it.**
- Apply and check: each visual event plays with its line (saved photos fly in during the line about saving them; a prize plaque lands on its name). Check against word timings from the narration.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-4 Keep every beat the demo supports.**
- Apply and check: the brief's Demo coverage table lists each section the demo has (from the export folder's `sections.json`: the job's `sources.export_dir`, else `sources/db/`) with the shot that shows it or the reason it is left out; a beat is dropped only for a stated reason (length, PA-2), never by omission. A two-sided item's back is shown, and the item turned over, only when a clip plays on the back or a line concerns it (PT-12, the later correction, which supersedes the turn-over beat this rule first asked for; the turn-over's motion is MO-6's). `text_check.py brief` fails a section that is not listed.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-5 Each idea gets its own large visual at the moment it is said.**
- Apply and check: a line running through several ideas (a brand's fixed line of short phrases, say) gets one large visual event per idea, each landing on its own words (PA-3): a visual metaphor, not a label. The brand pack names the visuals of its own fixed lines. A thin text callout with a pointer line is not a visual and is not used: the captions carry the words. A label list that is the spoken line itself (a stakeholder's own list, as in the approved films) stays allowed. A third party's mark used this way (a store icon) is the vendor's own official artwork, fetched from the vendor's own servers, with its source URL and sha256 recorded in a file beside it; it is never redrawn. Generic symbols (a prohibition circle) may be drawn in code. The brief's shot list carries an event timeline for every shot: the words, then the visual that lands on them; the build takes each event's time from the word timings in `src/timing.js`. Check each event against its words' start in `timing.json` (within about 0.2 s), and the contact sheet for pointer callouts: none.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-6 A line that lists things gets a screen or prop for every phrase, each on its own words.**
- Apply and check: once a line lists features (two or more phrases in one line), each phrase gets exactly one screen or prop, and it lands on its own words (PA-3). Better to cut a screen than to let it land away from its words. Run the same check on every list line in the film (RP-3).
- Origin: the brand pack's ledger (`ledger.md`).

**PA-7 No unexplained footage.**
- Apply and check: a clip plays only while a spoken line is about it. A clip no line is about is cut; a line is written for it only when the operator asks. Check the storyboard: every clip's window names the line it plays under.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-8 Edit on the music's beat, and keep groups even.**
- Apply and check: cut or add time at a beat or bar boundary, inside a stretch without voice, so the music stays on the beat; when two cuts together make a whole bar, prefer that. Cards in a pop-out group emerge at even spacing. A video thumbnail card in a film is 16:9.
- Origin: the brand pack's ledger (`ledger.md`).

**PA-10 A reveal settles and holds after its line.**
- Apply and check: each content reveal is in place, settled, when the words that name it end, and holds on screen, settled, for roughly 1-1.5 s once they finish, before the next line or the next move. A reveal that moves on sooner is not seen. Check: `qa-plan.json` `reveals` `[{object, line, words?}]` (`words`: the first and last word of that line, 0-based, when the reveal is named mid-line); `run_qa.py` `reveal-settle` (`timing_checks.py`) fails a reveal not settled on screen when its words end or held under 1.0 s (or one naming an object that draws nothing or never moves), counted to the moment it moves, leaves or the next word starts. Holding longer does not fail: approved films hold for as long as roughly 1.9 s.
- Origin: the brand pack's ledger (`ledger.md`).

## Motion

**MO-1 No jumps between scenes.**
- Apply and check: an object seen on either side of a cut glides between its poses (measured near 0.7 s) as the backgrounds cross-fade; no hard cut and no pop. A change of screen is an opaque slide, never a see-through cross-fade. Stagger multi-prop hand-offs so one leaves before the next arrives; labels fade up roughly 0.5 s into the new shot. Check every-frame strips across each cut.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-2 A prop goes once its line is over.**
- Apply and check: a beat's props animate out cleanly as its line finishes so the next subject stands alone. The prop the shot is about is the exception: it stays until its shot ends (MO-8). Check frames after each line end for leftovers.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-3 Motion acts out the line.**
- Apply and check: when the narration says something is kept or saved, show it travelling into the phone (each card shrinks to its matching tile, slight stagger, soft landing pulse). Hold the items readable briefly before they go.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-4 Leave a clip on its best moment, with a freeze and fade.**
- Apply and check: end a live or generated clip while the moment is still candid (before subjects turn back to camera), with a freeze and soft fade rather than a hard cut. Map the frame numbers of the moment and the break; no frame after the break may show.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-5 Premium motion.**
- Apply and check: slow cinematic camera moves, every shot in motion from start to finish, easing out with a long tail; no elastic, bouncing or springing movement. The only overshoot is the "ob" pop-in MO-6 allows (at most twice a film), plus one at each prize or connection moment named below. motion_energy.py warns when a film reads static.
- Prize and connection moments only: winning a prize or making a connection may get a pop-in that overshoots plus a burst in client colours (streamers, confetti or a ring flash). Everything else stays as it is: no elastic motion elsewhere, and no extra emphasis on the burst or entrance belonging to a hero item (a hero item's own burst is already enough). The brief names each such moment, and `qa-plan.json` lists it under `overshoot_moments` (`{"kind": "prize" | "connection", "t": <s>}`). Each listed moment, four at most in a film, allows one more `ob` ease, and only one whose own key time in `src/film.js` is a plain number within 1.5 s of that `t`; `motion_lint.py` counts every other `ob` against the cap of two.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-6 The approved motion vocabulary.**
- Apply and check: build with the stage kit's named helpers (`enter`, `pose`, `hold`, `exit`, `turnOver`, `sway`, `handHeld`, `hungSwing`, `ringAge`, `flash`, `slide`, `label`, `kick`, `placeBrandIcon`, `gentleFloat` and `floatLevel` (MO-7), `makePhoneScreen` (PS-3, PS-4) and `backdropDepth` (CO-10)), which carry these numbers:
  - Eases: io by default; lin, o, ios, o5 (for slams), oe, i and i2 as used; ob at most twice a film, plus one at each prize or connection moment (MO-5).
  - Entrance: 2.5-3.5 units from off-frame, ease o, 0.9-2.2 s. Pose to pose: io, 0.7-1.4 s.
  - Holds: a linear drift of 0.05-0.15 units; camera sine sway of 0.02-0.035 units at 0.23-0.37 rad/s; a hand-held phone at most 0.016 rad and 0.02 units at 0.6-1.7 rad/s.
  - A hung item swings sin(3.7-4.2 rad/s) x 0.02-0.035 rad, easing to zero before the tap.
  - The touch: three additive rings staggered 0.2 s, 1.0 s each; a flash of 0.07-0.13.
  - A screen change is an opaque 0.4 s io slide, never a cross-fade (a state change of the same screen, such as homeIdle to homeDone, may blend).
  - Labels fade in over 0.45-0.6 s and out over 0.3-0.35 s, rising 18-26 px and settling in 0.5-0.8 s with o.
  - The brand icon pops in over 0.75 s with ob and settles its yaw over about 3 s (PT-8).
  - The exit: i2, 0.95 s, 9.5 units with a 0.5 rad yaw. The turn-over: one flip of exactly pi in 1.0 s, io.
  - The end card as approved: the card plays its 4.2 s animation, after which the logo stays until 6.95 s past the logo cut, its slow push coming gently to a stop (MU-5). The beat kick (operator music only): amplitude 0.008.
  - The gentle float: at most 0.007 units and 0.012 rad at 0.5-0.8 rad/s, dropping to 0.3 of that when touched (MO-7).
- Never: an elastic, bounce or spring ease; more than one full turn (2 pi) within 1.5 s, which is the most any item turns in an approved reference film, so anything faster fails; a continuous prop spin over 0.6 rad/s; a shake over 8 rad/s other than the beat kick; a hard stop (a move arriving at full speed into a hold); a screen cross-fade; nondeterministic jitter (Math.random, a clock).
- Check: `run_qa.py` traces the film (`trace.mjs`: every animated object's world transform, the camera and the labels, using the seek the film provides; the starter exposes `window.__pvScene` and `window.__pvCamera`) and `motion_trace.py` gates spin, turns, shake, wobble and hard stops on these numbers, outside each qa-plan `motion_exceptions` window's own object (QA-9). One allowance from the approved films: a single full turn (2 pi) of a prop, which an approved reference film makes with its item, passes; more than one turn in 1.5 s fails. `motion_lint.py` checks only what the code alone decides (K() eases, screen cross-fades, randomness and clocks, on code tokens, never captions or comments). `motion_energy.py` and `motion_frames.py` warn.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-7 A gentle float on phone and item, always.**
- Apply and check: through each shot the item and the phone keep the faintest float or drift (the stage kit's `gentleFloat`), never fully still; it is least at a touch (`floatLevel`: 0.3 of it is left) and comes back after. In an AR shot the phone, the real item and the camera move together as one, and what the phone shows (item plus overlay clip) stays pinned to the item: the overlay never slides against the item art and the on-screen item does not wander inside the screen. `run_qa.py` fails a kit phone that is still for more than 0.5 s while on screen (`phone-floats`, read from the trace); check the item and the AR lock on every-frame strips.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-8 A hero prop stays until its shot is over.**
- Apply and check: the prop a shot is about (the hero item, a mark that has just popped in) remains on screen, moving only with the gentle float, up to the cut that closes its shot; it never leaves while its line or beat is still running. A mark the operator wants kept also stays through the beat of the following line, until that shot ends. This is the exception to MO-2, which is about a beat's other props. Check the last second of every shot on the cut strips: its hero prop is still there; the note-by-note check names the seconds.
- Origin: the brand pack's ledger (`ledger.md`).

**MO-9 One frame holds both the cause and its effect.**
- Apply and check: when one thing makes another happen (a prop lands and the sound hits, a touch opens a screen, one move sets off the next), the effect starts on the cause's own frame, never a frame late or early. Brand packs and feature modules name their own pairs. Check: `qa-plan.json` `cause_effect` `[{label, cause, effect}]`, each side `{object, event, t}` (event `settle`, `start`, `show` or `hide`: the motion trace must show a start, show or hide within one frame of `t`, and a settle at most 0.2 s before `t`, the ease tail, and at most one frame after it; the object draws something and moves or shows in the trace) or `{impact: i}` (that `impacts` entry); `run_qa.py` `cause-effect` (`timing_checks.py`) fails a pair whose two times are not on the same frame, or whose two sides are one thing (one impact or one object twice).
- Origin: the brand pack's ledger (`ledger.md`).

## How bright product art is

**BR-1 Hero props and phone screens at full, consistent brightness.**
- Apply and check: the item, phone screen and any prop that is the subject read at full brightness and contrast in every settled shot. Beams, haze, particles, vignettes and caption scrims go behind them and never over them; never dim the subject to make room for a title; no grade or fade on the hero layer once settled. Measure the mean luminance of the phone-screen and item regions per shot against a bright reference frame and report the lowest; none clearly below the reference. Recorded fixes: emissive (self-lit) item art that stage lights cannot dim, a phone screen fully bright from the first frame it appears in (PS-4, which withdrew the earlier fix of a screen waking to full at the tap), a caption scrim short enough not to reach the props (about 190-215 px landscape); the brand pack records the readings after the fix (its `ledger.md`).
- Origin: the brand pack's ledger (`ledger.md`).

## Phone screens

**PS-1 Real screens, legible, never stale.**
- Apply and check: what the phone shows is the product's real screens at a size readable on the delivered canvas (vertical: on a phone). No wrong or stale screen may flash: check every frame from 2 frames before to 0.8 s after each cut and 0.6 s around each in-shot screen swap. A phone that leaves the frame leaves on its last beat's screen.
- Origin: the brand pack's ledger (`ledger.md`).

**PS-2 An awake phone shows Home, never a splash.**
- Apply and check: when the phone is awake it shows either the app's genuine Home screen or the screen being talked about, and never a blank white, loading or splash screen. The first tap opens the app straight on Home (PS-3); before it the phone shows the generic home screen. Use the live capture of Home (SKILL.md Step 1); a capture taken before the page finished loading is retaken, not used. Check every frame where the phone's screen is lit, the tap strips first: no splash or loading screen.
- Origin: the brand pack's ledger (`ledger.md`).

**PS-3 Until the first tap the phone shows a neutral home screen; that tap opens the app.**
- Apply and check: up to the first tap, the phone displays a neutral home screen built in code (status bar, wallpaper, a dock, and simple glyphs on plain rounded-square icons) that carries no genuine OS or brand mark and imitates no particular OS. The first tap makes the app expand from where the finger touched, as an opaque round-cornered window that fills the screen in roughly 0.45 s, and it settles on Home (PS-2). There is no install or app-store step on screen, since the product needs no app. Later shots that already show the app stay as they are. It is the stage kit's `makePhoneScreen`, the one phone screen every film uses, never a per-film build. `run_qa.py` reads that screen's state from the trace and fails a film whose app shows before the first tap in `qa-plan.json` `taps`, is not fully open 0.7 s after it, or whose phone is not the kit's (`first-tap-opens-app`); look at the first tap strip as well.
- Origin: the brand pack's ledger (`ledger.md`).

**PS-4 No dimmed phone screens.**
- Apply and check: in both cuts and in every shot, phone screens stay fully bright from their first frame to their last: never asleep or dark, never fading up as if waking, and never under a grey, hazy or dimming layer, including while entering. That is why the kit's screen offers no brightness setting; glass reflections sit beside the picture, never as a veil over it. Check every phone entrance on the strips, not only the first, against a later frame of the same screen; BR-1's measurement covers the settled shots.
- Origin: the brand pack's ledger (`ledger.md`).

## Type and captions

**TC-1 Voiceover with captions that match it word for word.**
- Apply and check: narrated promos carry captions; caption text repeats the narration exactly, word for word, rebuilt from word timings after every re-voice with the same styling. On-screen headings use the same wording as the narration. No caption group strands a single last word. Check by comparing caption strings to the transcript.
- Origin: the brand pack's ledger (`ledger.md`).

**TC-2 Captions stay readable on the look.**
- Apply and check: captions sit in no box, with a strong soft shadow; a bottom band with nothing important below it; active-word accent from the brand palette. Recorded reference: 54-60 px landscape, 66-74 px vertical, band top about y 900 of 1080 (vertical about y 1320-1340 of 1920).
- Origin: the brand pack's ledger (`ledger.md`).

**TC-3 Type is sparing and never borrows a client's trademark lettering.**
- Apply and check: one display family, used for one title, short labels and props; a client's logo lettering appears only inside the client's own art and screens, never set as film type.
- Origin: the brand pack's ledger (`ledger.md`).

**TC-4 Plain hyphens only.**
- Apply and check: script, captions and every on-screen string use plain hyphens, never em or en dashes. Check by grepping the script and the caption strings for U+2014 and U+2013; zero hits.
- Origin: the brand pack's ledger (`ledger.md`).

## Look and colour

**CL-1 Premium visual bar.**
- Apply and check: aim for a rich, lit, dimensional look (a real 3D stage, with texture, light and depth), not flat 2D slides. Check the contact sheet: every shot has depth, light and texture, no flat 2D slide.
- Origin: the brand pack's ledger (`ledger.md`).

**CL-2 The look follows the client's vibe and theme.**
- Apply and check: palette, type and atmosphere come from the product or demo theme and the client's own material (deck, brand guide), so each promo feels like its client. Readability (BR-1, TC-2) wins over atmosphere. Check: the brief lists each palette, type and atmosphere choice with its theme or deck source.
- Origin: the brand pack's ledger (`ledger.md`).

**CL-3 The brand pack's approved reference films are the bar.**
- Apply and check: a new promo matches their motion density, layouts, counters, callouts and pacing. No shot is a single centred phone for its whole length, and no phone-only run lasts longer than the approved films' longest: about 6-8 s (provisional until it is measured against approved storyboards). Every beat gets its own composition with real demo art beside or around the phone (the product's own images, marks and media: real media rows only, PT-6); the film adds no text except names taken from the demo data and label lists that are the spoken line, never pointer callouts (PA-5). The brief includes a reference study (what each approved film does, shot by shot, that this film also does: props beside the phone, counters, plaques, label lists, floating cards, title cards, camera moves, pair shots between phone-only runs) and a composition for every shot. `run_qa.py` warns, and never fails, when the landscape cut holds one small subject alone through more than 8 s of consecutive shots (`composition.py`), and when the film reads static (`motion_energy.py`, MO-5).
- Origin: the brand pack's ledger (`ledger.md`).

**CL-4 Set each cut beside its nearest approved reference film.**
- Apply and check: before the review stop, the reviewer sets this cut's contact sheet side by side with the contact sheet of the closest approved reference film and goes through them shot by shot: motion density, layouts, how full the frame is, pacing, the closing shot. Reference films are the `reference_films` of the active story, failing that the brand pack's (`story.json`, else `pack.json`; a story with an empty list has none approved yet). The nearest is the one made on the same story that shares the most of this film's active feature modules, the earlier listed on a tie (`packs.nearest_reference_film`). With none, the brief's reference study (CL-3) is the only comparison, and the reviewer says so. This is guidance, never a scripted check; the Side by side section of the QA reference describes the sheet.
- A story's first film: while the active story's `reference_films` is empty there is nothing to hold the film against, so its layout has never been tuned and the checks are unproven on it. Then someone listens to all of the voiceover before approving it, and reviews the cut's contact sheet frame by frame before approving the cut; a scripted approval with no listen does not count. `promo.py resume` holds this, headless or not (a headless approval also names the person, `revision.reviewed_by`): the voiceover approval names `revision.listened: ["voiceover"]` and comes no sooner after the audio step than the film runs, and a cut's approval names `revision.frames_reviewed: ["<cut>"]`. No `mode` or gate setting turns those two stops off for such a film. The keys are the person's statement, relayed by whoever runs the job: an agent or a script never sets them. A QA failure on such a film is never accepted as a limit of the check without looking at the frames it flags.
- Origin: the brand pack's ledger (`ledger.md`).

## Wording and script

**SW-1 Words match what the product actually holds and does.**
- Apply and check: each noun and verb is true to the product: a word that names only part of what the product holds is wrong, so a store of photos and videos is never called a store of photos. When the operator challenges a line, check it against the product data before cutting it, and report what the data says.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-2 Words come in the order the picture shows things.**
- Apply and check: if a line lists things the animation shows in sequence, the words name them in the same order, and when the operator reorders a list, the visuals reorder to match.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-4 Every beat earns its place.**
- Apply and check: no beat the viewer cannot see the purpose of; no "what's next" or roadmap teaser beat unless the operator asks.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-5 Say product names the way the brand says them.**
- Apply and check: brand words are spoken as words, not spelled out, the way the brand pack says them (send them to TTS in that spoken form). Confirm in the transcription of the final mix.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-6 Offer options for a rejected line.**
- Apply and check: when the operator dislikes a line or asset, give a few numbered alternatives and let them pick. Headless: when a note rejects a line and gives no new words, the best replacement goes in the script and two more numbered alternatives go at the end of the storyboard.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-7 The script names this demo's own things, is written by whoever read the sources, and starts from its approved promo when there is one.**
- Apply and check: the event's own lines (every line that is not a shared beat of the script template, SW-9, and each template slot) use the demo data's own names (its people, pages, prizes, hunts, games, clips), not category words that fit any demo. The brief's writer, who read the sources, writes the finished line for every shot in the shot list, and the script step uses those lines word for word; text_check.py brief fails a shot with no line. A short film keeps the names and groups them; it drops a beat (PA-2) before a line goes generic. When the job carries sources.prior_promo (the script of an earlier promo for the same demo that a person approved), the event's own lines start from it (its shared beats take the script template's current words, SW-9); the operator's notes and answers come first, and otherwise a line changes only where the demo data shows its subject is gone or the length requires it. Each change is listed with its reason. A notes round changes only what the note opens (RP-2).
- Origin: the brand pack's ledger (`ledger.md`).

**SW-9 Every script starts from the script template: shared beats keep their approved words, and only the event's own words change.**
- Apply and check: when the brief's writer drafts the shot list, its lines begin from the script-template reference, i.e. the shared beats taken from the most recent approved films: the base template's beats, the brand pack's, those of every feature module the demo has active, the name line that SW-10 requires and the brand's close. A shared beat keeps its exact words, and only its `<slots>` get filled with the event's words (name, experience, stars, venue); lines that belong to the event alone (its games, hunts, sponsors, where to buy it) come from the demo data (SW-7). Drop a beat only if the demo has no such feature. Each place the script differs from the template (a shared beat removed, added, moved or reworded) appears with its reason under House taste in the brief, and also in STORYBOARD.md once the script step writes a line. The template keeps evolving: whenever the operator fixes how a shared beat is worded, in whichever film, the fixed wording becomes that beat's template line from then on (just as a pack's fixed line has replaced earlier words before). Making that change is its own reviewed edit to the skill, based on what the operator actually wrote; it changes the script-template reference and records the fix in the pack's `corrections.md` at the same time. Step agents never touch the skill folder. An agent uses the corrected wording in its own film and appends a 'Template correction' note (naming the beat and that round's notes file) to the end of STORYBOARD.md or the brief file; the note points at the operator's words and is never itself where new wording comes from, and every correction is a proposal gathered for review (`headless.md`). An earlier approved promo of the same demo (`sources.prior_promo`, SW-7) still supplies the event's own lines, while its shared beats follow the template as it stands now. Run on a brief, a script or a film, `text_check.py` warns (`script-template:<beat>`, never a failure) about each shared beat that no line keeps word for word; the `name` beat is skipped, its only fixed word being "The", because SW-10 already fails a script that lacks it. `run_qa.py` repeats those warnings for a cut. The check looks at a single line at a time (one VO line of a shot, or one script paragraph) and only asks whether any line holds the beat's fixed words in order. So a beat divided across two lines warns even with all its words present, and a beat moved elsewhere in the film does not warn; the writer has to list moves, because the check cannot find them. The approved script stays in place when a job reuses approved audio through `audio.reuse_from`, or marks itself `older_film: true`: `--kept-script` lists no template warning, and none appears in `run_qa.py`.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-10 The product is named once more, on the item by itself, in the line just before the brand's end card.**
- Apply and check: the ending runs in this sequence with nothing in between. (1) The item flies in to full size with its front centred as the hero, and nothing else in frame: no phone, no other prop, front side only (PT-12). (2) The name line, "The <product name>." (say, "The Acme Desk Lamp."), using the same name as the opening tap beat, starts the moment the item hits full size; the build times the fly-in from `src/timing.js` to finish on the line's first word, as every event lands on its words (PA-5). (3) Item and background stay up, still floating (MO-7) and not fading yet, for 1.0 s once the name line's speech is over. (4) The brand's end card (the bumper, at the logo cut, with its stinger: EL-1 through EL-4, MU-5) fades up when the name line has been over for 1.0 s, as the held shot fades down to black in the same moment, so that the bumper, whose logo is partly transparent, finishes on pure black (the starter film calls `makeEndCard` with `{ over: true }`: it brings no camera of its own and, while the logo fades up, veils the entire shot in black from the logo cut until 0.55 s later; themed beams and coloured rays still fade out by EL-4). Last comes the brand pack's close line, said over the end card from 1.75 s past the logo cut (MU-5). The name line is a shared beat of the script template (`name`, SW-9): its own paragraph in `user_script.txt`, its own shot in the brief's shot list, and the final line spoken ahead of the logo cut. The brief's On screen cell for that shot spells all this out, and the reviewer checks it on the contact sheet, where `run_qa.py` always includes a frame from halfway through the name line (taken from timing.json). `layout_onsets.py` sets the logo cut exactly 1.0 s past the end of the name line's speech in the take (`stinger.NAME_HOLD_S`), `musicplan.py snap` leaves that shot's cut where it is, and `audio_check.py` fails the film (`name-line-hold`) when timing.json puts the logo cut anywhere other than 1.0 s (plus or minus 0.1 s) past the name line's final word. Since the plan stores no time for the item's arrival, the name line starting on that arrival is judged by eye, on the shot's strip and the contact sheet, rather than by a script. In brief mode (VO lines of the shot list), script mode and film mode (user_script.txt), `text_check.py` fails (`product-name-close`) when the sentence ahead of the close is not "The <product name>." with a capitalised name of seven words or fewer, or when the product it names differs from the one the opening tap beat introduces; the sentence is the line's text, or its tail from the last ". The ", so dots inside a name ("U.S. Open", "St. Jude") never split it, and the check works by plain string searches. As under SW-8, the approved script is kept when a job is marked `older_film: true` or reuses approved audio via `audio.reuse_from`: `text_check.py --kept-script` (also accepted under its earlier name `--before-sw8`) passes the row as not checked, `audio_check.py` with `--older-film` or `--kept-script` moves an off name-line hold to "warnings", and in `run_qa.py` a failed one is also reported among the "warnings".
- Staging belongs to the story: for a pack with stories, step (1) is whatever closing shot the active story sets in `closing.staging`, either `item-alone` as described above or `item-and-screen`, where the item and the phone with its screen open sit side by side and the brand's `closing-staging` rule takes the measurement. The name line uses the lead and spoken span the story's name rule sets (the wording above assumes the lead "The"; with an empty lead the name stands alone). The script-template reference covers both under Stories and The closing beat.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-12 A script fits its words budget.**
- Apply and check: a script is sized to the read the brand wants, not crammed: at most the budget's words per spoken second. The budget is the voice reference's `max_words_per_s`, the active story's when it sets one, else the brand pack's (`voice_reference` in `story.json`, else `pack.json`). `text_check.py script` measures it before any take exists: the words of every paragraph of `user_script.txt` but the close (spoken on the end card), divided by the seconds given in `plan.json` (written by the script step) from the first phrase onset to where the name line ends, which is 1.0 s ahead of the logo cut (SW-10). The plan is read as `narration.py` places it: phrases in script order on the script's own paragraphs, the first on the first, never going back in the script or in time, none before 0 s, every counted paragraph starting before the logo cut and the close after it, cuts rising within 600 s; a paragraph with no phrase of its own is spoken in the window of the one before. A rate over the budget fails `words-per-second`, and so does a plan that is missing or breaks any of that ("not measured") while there is a budget. When the script step is marked done, `promo.py` works the same row out itself from the job's own story (`words_refusal`), whatever the step ran, and refuses the step on it. Over budget, drop a beat or lengthen the film within its cap (PA-2); never ask the voice to read faster. A brand that sets no budget passes with the rate reported. With `--kept-script`, for reused approved audio or an older film, the approved words stay, and the row is passed as not checked.
- Origin: the brand pack's ledger (`ledger.md`).

**SW-13 The brief states a names policy.**
- Apply and check: under House taste the brief carries a "Names policy (SW-13)" line: which names the film says aloud and shows (people, clients, sponsors, places, the item), each written as the client's material or the demo data writes it, which it leaves out and why (a name the client has not cleared, a person not in the demo), and how a name too long to say is shortened. The script, captions and on-screen text then follow it. In brief mode `text_check.py` rejects briefs that lack this line, with one that still holds a `<...>` slot of the template, or whose line has fewer than three real words of content (`names-policy`), and `promo.py done <job> brief` refuses the step on the same row (`names_refusal`); an older film's brief (`--kept-script`) passes, marked not checked.
- Origin: the brand pack's ledger (`ledger.md`).

## VO

**VO-1 One voice, one take.**
- Apply and check: record all of the script in one unbroken take in a single TTS request with one style prompt; never mix takes or re-voice single lines (except a line the operator names in an approved take, re-voiced by VO-7); never time-stretch the voice; fit timing by slicing in silence at zero crossings and inserting silences; one processing chain and gain for the whole voice. Measure per-line median pitch and level spread (recorded after the fix: pitch spread about 24 Hz, level spread under 2 dB).
- Each line is read in one go: any pause within it is the take's own, lengthened by 0.3 s at most (`narration.py` refuses more; `line-pauses` measures it on the audio).
- Origin: the brand pack's ledger (`ledger.md`).

**VO-2 Warm and natural, with only a touch of the client's character.**
- Apply and check: the default read is warm, conversational and natural, not an ad read, no hype, no sing-song. When a client wants character, add only a little: a character adjective in a direction is usually overshot. Step toward calmer and more grounded when in doubt. Check: report words per minute and median pitch of the new take against the take the operator rejected, and offer RP-6 samples.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-3 Breaths belong to the line that follows.**
- Apply and check: when splitting narration, the order is phrase end, silence, breath, next phrase; keep breaths natural but about 6 dB down; no breath within 150 ms after any phrase's last word; word onsets do not move.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-4 Word-perfect, proven by transcription.**
- Apply and check: transcribe the raw take, the assembled narration and the audio pulled from the final MP4 against the script; reject takes that drop or misread words even if their tone is better.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-5 A new voice take re-times the film by script, never by hand.**
- Apply and check: whenever a finished film receives a new full take, the picture is not re-authored. The film is drawn on the clock it was built on, and each frame's time is mapped onto that clock through the cuts and the same anchor words in both takes, so every event still lands on its own word (PA-3). Each pause is exactly the previous take's pause, so a quicker read does not stretch a hold; each cut keeps its distance before its shot's first word; the film ends the end card's hold after the logo cut (MU-5). Three steps stay judgement: where a take runs two phrases together, whether the second phrase's picture must wait; the times that belong to an opening and do not move with a take; and a look at a frame at every timed beat against the caption word there. `retime.md` is the procedure. Check: frames at every anchor word after the re-time, and every time in `qa-plan.json`, `seams.json` and the notes moved by the same mapping.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-6 Check every voice sample by transcript and length; ask for an accent a couple of notches below the word used.**
- Apply and check: a TTS take is used only after its whole-take transcript matches the script and its length is in line with the other takes of the same lines: Gemini TTS sometimes reads the style prompt aloud, and two takes of the same lines can differ in length by half. An accent or character direction tends to come back as a caricature: begin a couple of notches softer than the adjective, describe a professional, understated read of a brand commercial with at most a faint regional colour, and put a no-accent control among the samples (RP-6). Never name or imitate a real person in a prompt, a file name or a note. Check: each sample's transcript result and seconds are in the audition page's table, and no prompt or file name carries a person's name.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-7 Re-voice a single line with the whole script as context, choose with measures that match the ear, and process it lightly.**
- Apply and check: a line regenerated alone, with only its neighbours as context, sounds like a different voice. Generate it in the full script: the original session's prompt and style text word for word, only the changed line swapped; make 8 to 16 takes and log every TTS call in the film's `usage.jsonl`. Pick against the neighbouring original lines: a calm read (pitch range near the neighbours'; the calmer take when in doubt), speaking rate within about 0.3 syllables/s, brightness as 3-10 kHz against 0.3-1 kHz energy (a 20 ms-frame spectral centroid misses it), and for an accent the vowel pitch glide and length on stressed words (a regional-accent direction exaggerates in a single-line regen: screen every take for drawl). Process with the narration's own chain only (60 Hz high-pass, level match, limiter), about -1 dB, at most a gentle 1.5:1 slow compressor (2 dB of reduction at most) and broad gentle EQ; never a 1/3-octave match EQ. The `regenerate_lines` audio step voices nothing: it splices the picked takes, made first by this method. Splice using the attack and tail the take already has, down to room tone (never a -40 dB tail trim), then redo the music ducking from the new narration. Show labelled A/B/C clips (silent title cards, line before through line after) and trust the operator's ear over the numbers. `audio.md`, Re-voicing one line.
- Origin: the brand pack's ledger (`ledger.md`).

**VO-8 Audition voices against the reference, for the item's audience and its music.**
- Apply and check: the voice brief (the brief's "Voice brief (VO-8)" line, and any direction a voice round writes) names the music the voice sits on (the brief's Music line) and the item's audience (the voice reference's `audience`, the active story's reference first, then the pack's, then the brief's Audience line), and asks for a read that suits both. Every voice avoids two things, whatever character the client wants: a hard, aggressive edge and a sing-song lilt (VO-2; `audition.py` lists them as its anti-goals). Each sample gets one audition artifact, `voice-samples/<voice>.audition.json` (`scripts/audio/audition.py`): its median pitch and speaking rate set against the voice reference's (`voice_reference` in `story.json`, else `pack.json`: the approved film whose take is the reference, its voice, and its measures; a measure not recorded yet is null), the difference of each, the audience and the anti-goals. The choice stays the operator's, made by listening (RP-6); the figures show how far a sample sits from the approved read.
- Origin: the brand pack's ledger (`ledger.md`).

## Sound and music

**MU-1 Music is a small, low-key presence under the voice.**
- Apply and check: the bed supports and never competes for attention: simple, steady, no lead lines, no big builds or drops under speech. Recorded final level while speech plays: around 19-20 dB beneath the voice; gap rise at most about 4 dB (final 2.9 dB), slow-release ducking, peak cap.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-2 Clean audio, no distortion.**
- Apply and check: generate or edit music to length instead of time-stretching (if stretching is unavoidable use a high-quality stretcher); leave headroom (music stem peaks about -6 dBFS before ducking); gentle ducking without pumping; no hard limiting on music; trim excess sub-bass and remove high-frequency noise; zero clipped samples; clean high-bitrate audio encode. Measure every stage (peaks, true peak, loudness range, band energies) and fix at the source.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-3 Keep the client's vibe, suit a wide audience.**
- Apply and check: the genre nods to the client but stays a broad-audience promo bed, never aggressive. Darkness comes from minor harmony, not distortion; verify the key and chords by analysis and reject takes that read major when the brief wants dark.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-4 Soft in-the-room top end, but not dull.**
- Apply and check: roll the highs off gently so the bed sits back. A good start: low-pass about 11 kHz (far lower sounds dull), high shelf about -1.75 dB from 3.5 kHz, a small dip around 2.2 kHz under speech.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-6 Ambience at one steady level, never ducked.**
- Apply and check: a sound bed such as a crowd sits at a single steady level, quiet enough to stay clear of the voice (recorded about 12-14 dB under it, flat within about 1.5 dB), with only its own fade-in and fade-out. Licensed for commercial use, source and licence recorded. It is a sound layer of its own (MU-16): the job's `sound.ambience` names the file, its level (`under_voice_db`, under the narration's level while a word is spoken), its fades and its licence; the music step copies it into the film as `op-ambience` and the film plays it on its own element, never mixed into the bed, so the bed's ducking never touches it. Check: `film-audio` admits that element only when the job declares it and its bytes are the job's file; an ambience the job does not declare fails `film-audio`, and one mixed into the ducked bed fails `music-under-voice`; `rendered-audio` fails a render whose ambience is not at its declared level with its own linear fades (within 1 dB).
- Origin: the brand pack's ledger (`ledger.md`).

**MU-7 Original music, and an operator track is used as given.**
- Apply and check: generated music is original, never imitating a real song or riff. If the operator supplies a track, use it as is: it stays background music (the voice at least 20 dB over it, ducked under the lines, faded in at the start, MU-1), looped or trimmed on a phrase boundary (bar lines) so it reaches the logo cut on a bar line, and there it fades out under the stinger (MU-5: the track's own ending on the logo is no longer heard). It goes under an approved voice or a built film without moving a cut or a word: once the voiceover is approved or either cut is built, the music step runs `musicplan.py edit`, which computes the bar-line edit and leaves `plan.json` alone, and does not place the narration again. `snap`, which also moves the cuts onto the track's beats, runs only when no voiceover has been approved and no cut is built (the voiceover gate off or `mode: auto`, before the first build). Added hits stay only where they fall on its beat grid. The one thing that may change under an approved voice is the film's end: a voice placed while the end card held 4.2 s has its last cut and film end moved out to the logo cut plus 6.95 s for the stinger (`extend_end.py`), with silence appended to the narration and nothing placed again. Check: `audio_check.py` `music-under-voice` reads 20 dB or more for an operator track (its gate stays 16); `plan.json` is left byte-for-byte unchanged by `musicplan.py edit`; and after the music step every word time and every cut but the last are what they were, and the narration's existing samples are bit for bit the same.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-8 A hit the operator wants during speech stays below the voice.**
- Apply and check: when the operator asks for a hit (a pop, a fanfare, a burst) on a word that is being spoken, the hit is mixed around 15 dB beneath the voice at that point, and its swell or tail moves into the pause once the line is over; the whole-film voice margin stays 20 dB or more. A hit in a gap may be fuller. Check: voice minus everything else in the half second around each hit, and `audio_check.py` `music-under-voice` for the film.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-9 A big picture event has its own sound.**
- Apply and check: each impact the brief lists (burst, slam, reveal hit) has a designed sound that lands with it, and the sound never covers the word that comes next: it is over, or down under the voice (MU-8), before that word starts. The brief's shot table lists each impact event with its sound, and `qa-plan.json` lists their times under `impacts`. Check: `audio_check.py` warns (`impact-sound`, never a failure) when nothing starts sounding within a tenth of a second of a listed time, and reports "not planned" when the plan has no `impacts` (`[]` plans none); listen to each one in a review clip (RP-12).
- Origin: the brand pack's ledger (`ledger.md`).

**MU-11 Video on screen brings its own sound, kept quiet.**
- Apply and check: if video plays on the phone or in the AR scene, its own audio plays over its window: its peak 16.5 dB under the voice's peak (anywhere from 15 to 18 dB works), 6 dB lower while a word is spoken, with 0.15 s fades at the window's edges, and so never louder than the voice. Declare the window in `plan.json` `clip_audio` (`{"shot", "after", "seconds", "file", "clip_from"}`, the file a clip staged under the output folder); `music_bed.py` decodes it the guarded way the clip's picture is decoded and adds it to the bed. Check: `audio_check.py` marks `clip-audio` failed for any window where the clip audio and the bed disagree by over 1 dB of that level on every channel (missing or too loud); a clip with no audio track passes with a note. Films marked `older_film: true` keep the audio they have.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-12 House motion sounds: one shared sound per family, heard but never up front.**
- Apply and check: promos use the house motion sounds that `motion_sounds.py` (in `scripts/audio/`) makes, unless its brief says otherwise: the sound families the brand pack names (`pack.json` `motion_sounds`) and those its active feature modules add, each on the moves the pack names for it, heard but never up front. Swooshes come in five subtly different variants per direction and the same variant never plays twice in a row. Level: some 18-19 dB below the voice peak, a further 4.5 dB down under a word, and flips and clicks sit 3 dB higher; never more than 3 dB over the bed's own peak around the hit. Declared in `<film>/house-sounds.json`, mixed onto the checked picture (`audio.md`, The house motion sounds). No house sound is ever left out because it lands on a word: it goes in `events`, where the mix takes it the 4.5 dB down, and each item that drops into the bag has a note of its own, a lone one included. Check: under `motion_events` in `qa-plan.json` the film step lists each landing in the bag and each key move into the phone or out of it (the moves given a swoosh, above) (`[]` when none), and the qa step mixes the house sounds and runs the audio-only round before the cut's stop; the `motion-sounds` row in `run_qa.py` fails a new film when the plan has no `motion_events`, when one is not a sound of its own kind within 0.1 s that the mix plays from `house-sounds.json` (after its merge of one kind's events under 0.1 s apart), when the events file holds a second list of events (`silent_on_word`, for instance), or when the audio-only round's render is not that file's mix (a full round, which comes before the qa step's mix, warns on these, so a revision round's stale events file needs no extra round); `deliver.py` and `done qa:<cut>` refuse a new film's cut unless its QA record holds a passing motion-sounds check and no motion-sounds warning (a missing record included); `motion_sounds.py mix` refuses an events file holding events it would not play unless `--kept-script`. With `older_film: true`, or approved audio reused through `audio.reuse_from`, a film gets a warning and keeps the audio it has.
- Origin: the brand pack's ledger (`ledger.md`).

**MU-14 Music starts on frame 0.**
- Apply and check: the music bed is heard from frame 0, its own fade-in starting at 0 s, and a sound that opens the film (an effect, a hit, a house sound) plays over it, never in a silent lead-in left for it. Check: `audio_check.py` `bed-from-frame-0` fails a new film whose ducked bed has no 0.1 s frame at -60 dBFS or more in its first 0.5 s, a bed that starts late (silence, then music); a normal fade-in from 0 s passes (a warning for an older film).
- Origin: the brand pack's ledger (`ledger.md`).

**MU-15 An effect's hit lands on its event.**
- Apply and check: a sound effect is placed by where its hit is, not where its file starts: the hit is the first sample within 12 dB of the file's own peak, and it lands on the event `plan.json` gives it (`effects`: `{id, event: {shot, after}}`), so a file with a lead-in still hits on the frame. Check: `film-audio` fails an effect whose hit, read from the copy's own bytes, is out from its event by over 0.05 s, and one closer than 0.1 s to a declared tap (tap sounds come only from MU-10).
- Origin: the brand pack's ledger (`ledger.md`).

**MU-16 The operator's sound files are used as given, and only those.**
- Apply and check: an effect or ambience the operator supplies appears nowhere but in the `sound` block of the job (`effects[]`: `{id, file, sha256?, under_voice_db?}`; `ambience`: `{file, licence, fade_out_s, fade_in_s, under_voice_db, sha256?}`), each an absolute path to a regular file outside the output folder, reached through no link (headless runs taking it only from a folder the skill's user has no write access to). Each entry may pin its file's `sha256`, and in headless mode must: the job file is the one record the step agent cannot write, so every check compares the file and the film's copy with that pin. Without a pin (an interactive run, where no record is out of the step agent's reach) each check compares the copy with the job's file as it is at that check. The run hashes each at load and lists every sha256 in `result.json` `sounds` (a log); the music step copies the bytes unchanged into `assets/sfx/` (as `op-<id>.<ext>`) and writes `operator-sounds.json`, the tag and volume tweens the builder puts on the page as written. `plan.json` places each declared effect with `{id, event}` only, never a file or a level, and a declared effect it does not place fails. Effect level: with `under_voice_db` its peak sits that far under the narration's peak, without it the file plays as given; a file too quiet for its level is refused, never turned up. Check: `film-audio` admits exactly the declared layers, each one element with the template's attributes, its own track and its copy's bytes hashing to the job's file (checked before any decoder reads them), an effect playing its file's whole length and the ambience from 0 s for its file's length (each cut where the bed goes silent for the end card, within one frame), and fails any other `op-` element, a missing one, one cut short or moved, or one off its level (within 1 dB); `rendered-audio` mixes them into the page's mix it compares the render with.
- Origin: the brand pack's ledger (`ledger.md`).

## The ending and the logo

**EL-1 No call to action.**
- Apply and check: there is no call-to-action line or card unless the operator requests one.
- Origin: the brand pack's ledger (`ledger.md`).

**EL-2 End on the brand's logo, whatever the audience.**
- Apply and check: the last thing on screen is the brand pack's logo with its close line spoken, never the client's, and the end card carries no client branding.
- Origin: the brand pack's ledger (`ledger.md`).

**EL-3 Centre the closing logo.**
- Apply and check: the logo (glow and sparkles included) sits halfway, vertically, between the frame's upper edge (vertical: the top safe line) and the caption top for the whole hold, and its reveal lands there; scale it down slightly rather than cramp the top. Recorded: top and bottom margins within about 8 px through the hold. Measured on frames that show only the end card, since the item holds under it (SW-10).
- Origin: the brand pack's ledger (`ledger.md`).

**EL-4 A clean logo close.**
- Apply and check: themed effects (coloured rays, stage beams) have faded out by the logo cut (recorded: from about 0.4 s before, gone just after); the logo keeps only its own glow. The held item and its background are not themed effects: they hold untouched until the logo cut, then go to black as the end card fades up (SW-10).
- Origin: the brand pack's ledger (`ledger.md`).

**EL-5 Come full circle when the opening is a human moment.**
- Apply and check: reuse the opening image as a prominent item in the ending (e.g. the first card saved into the vault).
- Origin: the brand pack's ledger (`ledger.md`).

## Orientation variants

**OR-1 Horizontal first; vertical only after the horizontal is approved.**
- Apply and check: build and finish 1920x1080 first; start the 1080x1920 cut only after the operator approves the horizontal.
- Origin: the brand pack's ledger (`ledger.md`).

**OR-2 Recompose the vertical, never crop or letterbox it.**
- Apply and check: make the vertical as a separate copy of the project, changing only the copy; audio byte-identical, same timing, script and rulings. Recompose every shot for portrait: the phone is the hero and large (recorded about 42-49% of frame width alone), pairs stack or overlap in balance, captions larger in the lower third; 16:9 footage is reframed by crop or a soft blurred fill, never letterboxed.
- Origin: the brand pack's ledger (`ledger.md`).

**OR-3 Respect platform safe zones.**
- Apply and check: captions, logo, labels and key UI stay out of about the top 220 px, the bottom 380 px and the right-edge 140 px; props may enter the right column slightly but never crowd an edge. Mark the safe-zone lines on the contact sheet, then check each beat.
- Origin: the brand pack's ledger (`ledger.md`).

**OR-4 Vertical groups are tight and centred.**
- Apply and check: one tight centred group per shot; matching outer margins of roughly 90-110 px (of 1080) or more; gaps inside of around 40-70 px; vertical centres aligned; and the group in the middle of the picture band, between the top label and the caption. Scale props down rather than push them to the edges.
- Origin: the brand pack's ledger (`ledger.md`).

**OR-5 Every clock change in the horizontal is carried into the vertical.**
- Apply and check: an inserted beat, a cut or a re-voiced line changes the horizontal's clock; carry the same change into the vertical (`make_vertical.py --refresh`, then every QA input there, QA-8). A new beat gets its own portrait layout and a centring check (OR-4), never the landscape one squeezed.
- Origin: the brand pack's ledger (`ledger.md`).

## QA and the render

**QA-1 Judge the MP4 as rendered, never the preview.**
- Apply and check: contact sheet of frames at every beat pulled from the render; targeted strips for anything changed (every 0.1 s around taps, every frame across cuts and clip exits, every 0.2 s across a reworked beat). Rebuild stale strips each round and say which were looked at.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-2 Measure and report as measured.**
- Apply and check: each check reports its numbers: margins table per shot, luminance table per shot, hold durations, audio levels and transcription result, before and after when something changed. "Looks fine" is not a check result.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-3 Prove a visual-only round left audio alone, and vice versa.**
- Apply and check: compare decoded-audio md5 with the previous render on visual-only rounds; compare frames at sample times on audio-only rounds.
- Audio-only rounds: when a round changes only the mix, the new audio goes onto the picture that was already checked, with no re-render of frames; `run_qa.py` with `--audio-only` runs the audio checks and proves the video stream is the one the last full QA checked (`frames-unchanged`), and the web encode waits until the operator approves (`qa.md`, Audio-only rounds).
- Origin: the brand pack's ledger (`ledger.md`).

**QA-4 Open the latest render, from the start.**
- Apply and check: close stale player windows, confirm the path and modification time, then open the new file playing from 0. Never overwrite a review file in place: write a new file and rename it into place, and close its QuickTime document before reopening it (a player can keep a stale frame map of an overwritten file).
- Origin: the brand pack's ledger (`ledger.md`).

**QA-5 Keep every earlier render in a brand-named archive.**
- Apply and check: before overwriting, keep the previous render in an archive folder. When the internal disk is tight, move the archive (and scratch and temp files) to the external volume the operator chooses, verifying each copy byte for byte before removing the local one.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-6 Only the current round stays on the main disk.**
- Apply and check: after each round the main disk keeps only the current round's review files and the live build inputs. Older review rounds, `archive/` and old `sources/` snapshots, old render outputs, frame caches and generated-video folders move to the operator's external archive under a matching path: each is copied, every file's size and sha256 are checked against its source, and only then is the source moved to the Trash, never deleted (`scripts/film/offload.py`; without `--apply` it only lists what it would move). A full main disk breaks a bed build in the middle of a write (ENOSPC). Interactive runs only: a headless host's folder is not kept. Check: `offload.py`'s report lists every item moved with its bytes, and `review/` holds one round.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-7 No frozen frames.**
- Apply and check: no still run of 0.5 s or more anywhere in the film outside an intended title card (qa-plan `still_windows`) or the end card. `run_qa.py` `frozen-frames` (`scripts/qa/frozen_frames.py`, ffmpeg freezedetect over the whole render) fails one.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-8 Keep every QA input in step with the edit, and check the final mixed master.**
- Apply and check: after any inserted beat or cut, move every QA input onto the new clock before the next QA run: `user_script.txt`, `audio_meta.json` line starts and word list, the QA timing lists in `qa-plan.json`, the captions and the engine record (`qa.md`, After an edit). Take the baseline QA from the final mixed master, house sounds included, never on an earlier render (a celebration sound right after a word can make the transcript mishear that word, as the brand pack's celebration rule records: a known difference of that master, not fixed; `run_qa.py`'s transcript accepts it on the mix's own output, one word per reveal, and lists it under `under_celebration` and as a warning at the stop). An operator-approved replacement asset (a client's new logo) is registered in the brief's asset list and the `state.json` lock, citing the file and the approval date, instead of leaving its check failing.
- Origin: the brand pack's ledger (`ledger.md`).

**QA-9 Breaking a motion rule on purpose is recorded, kept short, and visible.**
- Apply and check: a move the motion gate would fail but the film means (a speed ramp, a planned whip) is recorded in `qa-plan.json` `motion_exceptions` `[{from, to, object, reason}]`, each window 4 s or less, exempting one traced object (and what it carries) or `camera`, with its reason in a few real words, at most 4 of them. `motion_trace.py` leaves that object's samples inside a valid window out of its measures without ending them, so the same motion on either side, by any other object or anywhere else still fails; `run_qa.py` `motion-exceptions` (`timing_checks.py`) fails a malformed, too long, unreasoned or unknown-object window, and fails the windows when what they cost the gate (their seconds plus the spans no 2 s measure covers any more) passes a tenth of the film; it lists the windows and those spans under "warnings" for the look at the render.
- Origin: the brand pack's ledger (`ledger.md`).

## Reviewing and delivering

**RP-1 Stop only at a review gate; never stop to ask.**
- Apply and check: a run stops only at the review gates its job has on (SKILL.md Review gates: all on by default, none in auto mode) and never to ask a question between them. With the gates off, the first stop is a rendered film the operator can watch. Then open it for them (QA-4).
- Origin: the brand pack's ledger (`ledger.md`).

**RP-2 Touch only what the notes flag.**
- Apply and check: each round applies the operator's changes and nothing else; no unrequested fixes; move a flagged group as a unit without re-arranging its insides. Report anything else noticed instead of changing it.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-3 Fix the class, not the instance.**
- Apply and check: when the operator flags one shot, the same defect in any other shot of the flagged film is in scope and is fixed in the same round (this is the flagged change, so RP-2 still holds). Sibling promos already delivered are checked and the finding reported; they are fixed only when the operator asks.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-4 Approve each orientation before anything leaves.**
- Apply and check: no web encode, upload, publishing or email for a cut until the operator approves that cut. Each orientation is reviewed separately; open both when both are ready.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-5 Name deliverables by orientation.**
- Apply and check: `<Title> - Horizontal.mp4` and `<Title> - Vertical.mp4`.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-6 Choose voice and music by ear from an audition page.**
- Apply and check: if a voice or music direction misses, build a page of labelled samples (about 30 s each; each also mixed under the narration or music at the film's level; named archetypes such as radio announcer or trailer voice) and let the operator pick. If the operator asks to go straight to a full take, do that instead.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-7 Stakeholder requests: only what was asked; mail going out stays a draft unless sending was requested.**
- Apply and check: derive the change list from the stakeholder's message itself, act on only what the linked message asks, and send nothing unrequested. Draft emails for the operator to review unless told to send; mention only what is ready.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-8 Web encodes are separate from the masters.**
- Apply and check: after approval, make network-playback encodes (progressive MP4 with faststart plus an adaptive HLS ladder, a poster from a strong non-transition frame); recorded quality bar VMAF at least 93 at 1080 and 90 at 720, durations within 0.05 s of the master.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-9 Do not idle on a limit.**
- Apply and check: if a quota or rate limit stops a step, schedule the retry and keep other work moving, or tell the operator the cost of removing the wait.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-10 Name every review render by film, round and cut.**
- Apply and check: an interactive run sets `review.label` (a short film label) in its job, and `review.variant` when the film is one of several side by side. Then, at each review stop for a cut, the render of each cut that QA checked is also in `<output_dir>/review/` as `<label> r<round> - <cut>[ - <variant>].mp4` (`Acme teaser r3 - horizontal - close-ups.mp4`). The number is the run's revision round at the stop: the job's one counter, which goes up on every round of notes (script, voice and music notes too), so a first cut is not always r0. The rule covers a suffix the operator names: a round given a letter (r12b, a fix to one cut inside round 12) sets `review.round_suffix` to `{"round": 12, "suffix": "b"}`, which names that one round's files and no later round's, and a name given to a render (`final`) is the variant, giving file names such as `Acme teaser r12b - vertical.mp4` and `Acme teaser r13 - horizontal - final.mp4`. `promo.py` places the file and lists it at the stop (`result.json` `gate.review_files`); open and name that file for the operator (QA-4), never a bare `video.mp4`. It is a copy, never a symlink or hard link. Only the current stop's entry is checked against QA, by a hash of the file's own bytes each time the stop is reported: earlier rounds' files in `review/`, and the round in a name, are not checked again and are not proof of what was reviewed. Earlier rounds' files are never overwritten, so versions can be told apart; after each round they move to the external archive (QA-6). A job with no `review.label` (every headless run) gets no copy.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-11 A client page title is the client or event, then the product, and never says promo.**
- Apply and check: every client page title is `<Client or event> - <Product>`, the product named the way the client knows it, usually the pack's product (`Acme Lighting - Desk Lamp`). The film's working title, its deliverable file names (RP-5) and the skill's own name are not page titles and keep their wording. Check: validation in `promo.py` refuses a `page.title` without the ` - ` separator or containing promo or promos, whatever the letter case, and with no `page.title` the publisher sends the working title minus the word promo and any product at its end, then ` - <product>`; `publish.py --plan` prints the title before anything is uploaded. An item with a name (the job's `item.name`, else in an interactive run with the brief and publish stops on, the approved brief's) gets that name as the product in place of the usual one, with both taken off the working title's end, so a working title that ends in the usual product never repeats it; an item whose noun is not the brand pack's default noun and that has no name needs a `page.title`. If the default title runs past 120 characters it keeps the first words of the client or event that fit, cut at a word; one with no room for a word, or that breaks this form (a part with no letter or digit), needs a `page.title`: `promo.py validate` asks for it from the job, and `promo.py publish-stage` refuses before any upload. The brief stop and the publish stop show the title (`gate.page_title`), and while the publish gate is on, the publisher sends only the title the publish stop's approval recorded.
- Origin: the brand pack's ledger (`ledger.md`).

**RP-12 Notes on a single section get a short clip of that section first.**
- Apply and check: if a note concerns one section (the open, the end card, one shot), render only that time range as a named clip in `review/<topic>/` (made by `review_clip.py` in `scripts/film/`) and get the operator's pick before rebuilding both cuts. For sound, offer two or three labelled option clips, one per candidate (`--audio <file>`, the option in the clip's name). For sound work on the end card, offer a silent reference clip of it (`--silent`) so the operator can match their own sounds. A clip is never overwritten; a new option gets a new name.
- Origin: the brand pack's ledger (`ledger.md`).
