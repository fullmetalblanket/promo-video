# Re-timing a built film to a new voice take (VO-5)

When the operator asks for a new voice, or a re-read, after a cut is built, the picture is not re-authored. The film is re-timed to the new take by script, so every event still lands on its own word (PA-3).

It is a procedure and a pattern, not a pipeline step: the anchor words are the film's own, so the two small files that carry them live in the film (`src/clock.js`, `src/take.js`), beside two film scripts that drive the skill's own tools. What every film shares is already in the skill: `layout_onsets.py` (with `--end-hold`), `narration.py` (with its true-peak limiter), `captions.py` and `make_vertical.py --refresh` (which brings the new length into the vertical's `index.html`). Never run `music_bed.py` or `musicplan.py` from this procedure: the bed is rebuilt separately, after the voice is placed.

## How the film keeps its picture

- **The build clock.** `src/film.js` is drawn on the timing it was built with, kept as `src/timing.old.js`: every event time in the film's code is a second on that clock, written once.
- **The mapping.** `src/clock.js` maps a film second of the current take onto the build clock, piecewise linear through anchors that are the same in both: every cut, and anchor words chosen by the builder (the first word of each phrase and each word an event lands on; that film used 47). `render(t)` maps `t` first and then draws. Exact at the anchors, linear between them.
- **What belongs to a take.** `src/take.js` holds only the settings a take can change: the waits (below) and the length of any opening that plays before the first word.
- **The end card.** It plays at its own pace from the logo cut whatever the film's length, then holds: the film ends the end card's hold after the logo cut (6.95 s, MU-5).

## The hold rule

A take is one read: it is never cut inside a phrase and never stretched (VO-1). So the layout, not the take, keeps the holds:

1. Reset `plan.json` to the script step's own onsets and cuts (`onsets_before_layout`, `cuts_before_layout`), so a re-voice never starts from gaps an earlier take widened.
2. Run `layout_onsets.py` and `narration.py` once to learn where the take's spoken groups really fall.
3. Rewrite the plan:
   - each spoken group starts at the end of the word before it plus exactly the previous take's pause at that place, so a quicker read does not stretch a hold and a slower one does not eat it;
   - where a clip of a fixed length plays under a line, the pause after that line is shortened by however much longer the new take reads it, so the cut stays where the clip ends;
   - every cut keeps its distance before the first word of its shot;
   - the film ends `--end-hold` seconds after the logo cut.
4. Run `layout_onsets.py` again (it moves a phrase later only where the take itself needs the room, and says which) and `narration.py` again, which writes `timing.json`, `src/timing.js`, `audio_meta.json` and the narration (limited again if its true peak goes above -0.5 dBTP).

## Steps

| # | Step | Kind |
|---|---|---|
| 1 | Check the take first: whole-take transcript and length (VO-6). Save the state being replaced (`src/timing.js`, `src/take.js`) so times can be moved afterwards | mechanical |
| 2 | Lay out and place the take by the hold rule | mechanical |
| 3 | Read the result: the film fits its length cap, and whether the true-peak limiter ran | mechanical |
| J1 | Waits. Compare each anchor interval with the previous take's. For each one that got shorter, decide whether a hold broke; if it did, add a wait in `src/take.js`, and remove waits the new take no longer needs | judgement |
| 4 | Give `index.html` the new film length (the root, captions, voice and music elements and `var DUR`); `captions.py` again | mechanical |
| 5 | Move every time in `qa-plan.json`, `seams.json`, the storyboard table and the notes through the same mapping: previous film second, to the build clock, to the new film second | mechanical |
| J2 | The opening and free text. Times inside an opening that plays at its own pace do not move with a take, and a script does not understand a time written in prose: read those by eye | judgement |
| 6 | Lint, check, render; then `make_vertical.py --refresh` for the vertical and render it | mechanical |
| J3 | Frames. Look at a frame at every timed beat against the caption word under it. The mapping is exact at the anchors and linear between them: look, do not assume | judgement |

## The three judgement steps

- **J1, waits.** Where a take runs two phrases together with no pause, the second phrase's picture arrives before the first has had its hold. A wait holds that picture back: land so many seconds after its word, or no sooner than so many seconds after another anchor. A take with a pause at those places needs none, and rows that are shorter only because the read itself is quicker are left alone. One slow take needed three waits; the take that was approved needed none.
- **J2, the opening.** An opening that plays before the first word has its own timing, which does not move with a take. Only where the first word starts is a choice.
- **J3, frames.** Every timed beat, both cuts.

## Numbers to hand to the sound build

After the re-time: the first word, every cut, the logo cut, the film's length, and the start of each word a sound is tied to. The bed is rebuilt from these (`musicplan.py edit`, which leaves the plan alone, then `music_bed.py`), and the stinger lands at the new logo cut less 0.05 s.
