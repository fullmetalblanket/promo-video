# Promo video skill

An agent skill, usable from any harness, that takes a product promo film from nothing to a finished file. It drafts a brief from the project and its data, applies a set of house taste rules, writes and voices a script, scores it, builds a landscape and a portrait cut with the HyperFrames engine, checks them with scripted QA, renders, encodes for the web and, if the project's brand pack ships a publisher, puts the film on a page. An agent follows `SKILL.md`; this file is for the person installing it.

Two layers make up the skill. The base is every file here except `packs/`, and it mentions no particular project, client or host. A brand pack carries what one project knows about itself: look, end card, sounds, rules, story templates, feature modules, data exports and how it publishes.

## Licence

Apache License 2.0 covers the base; `LICENSE` sits at the root of its public repository. Each project decides the terms for its own brand pack.

## Install

From a checkout that will not be deleted (so not a throwaway worktree), link this folder into the skills folder your harness reads:

```
ln -s <path to this folder> ~/.claude/skills/<skill name>     # Claude Code
ln -s <path to this folder> ~/.agents/skills/<skill name>     # Codex and other harnesses that read ~/.agents/skills
```

## Requirements

- `uv` and Python 3.10 or newer. Audio and QA scripts are launched by `scripts/pyrun.py <set>`, which creates each environment a single time, away from any output folder, from the hash-pinned `requirements/requirements-<set>.txt` via `uv pip install --require-hashes`. Never hand-edit a `.txt`; regenerate it from its `.in` with `cd requirements && uv pip compile --universal --python-version 3.11 --generate-hashes --no-header --no-annotate requirements-<set>.in -o requirements-<set>.txt` (the pin in `tests/requirements-ci.txt` is refreshed the same way). `TestPythonEnvironmentsAreHashPinned` fails when a line has no hash, and `pyrun.py` (`--require-hashes`) fails on a wrong or absent dependency hash, so rerun the command instead of patching hashes.
- Chrome, or whatever binary `CHROME_BIN` points at, for `scripts/qa/trace.mjs` (the motion trace). It runs Chrome headless and installs no npm package.
- npm and Node (22.18 at least), for `npx --yes hyperframes@latest` (or `HYPERFRAMES_BIN`); every film gets its own copy of three.js and GSAP from npm. The trade-off: by default an interactive run fetches and runs whatever HyperFrames release npm resolves that day, so it always renders with the newest engine (`engine_check.py` records the version), but a new release, or a compromised one, runs on your machine unreviewed. Where that matters, install a reviewed HyperFrames version yourself (`npm install --ignore-scripts hyperframes@<version>` into a folder of its own) and set `HYPERFRAMES_BIN` to its CLI; headless runs must do this.
- ffmpeg with ffprobe, plus `cwebp` or an ffmpeg built with libwebp. Speech checks use `whisper-cli` and the model `~/.cache/hyperframes/whisper/models/ggml-small.en.bin` (`WHISPER_MODEL` may name another whisper.cpp model file); when it is absent, `scripts/qa/transcript.py` prints how to download it. The default small model is checked against its pinned sha256 before use; a verified result is kept in `~/.cache/promo-video/model-checks.json`, keyed by the file's real path, size, modification and change times and inode, so the file is hashed again only when it changes. A model named by `WHISPER_MODEL` is used as given, without that check. The checks were tuned on `ggml-small.en`. A `ggml-medium.en.bin` beside it is picked up only if small is missing. Because medium is better with names, when small rejects a take over a single name, repeat the check with `WHISPER_MODEL=<path to ggml-medium.en.bin>` before recording again.
- The default Chirp 3 HD voice needs the JSON key of a service account limited to text-to-speech (see below).
- The hyperframes-core and hyperframes-animation skills from upstream, installed in the harness skills folder; the builder reads them as it works.
- Anything a pack's adapters call (a database client, a storage CLI, a website checkout), as that pack's notes list.

### Voice credentials (Chirp 3 HD, the default)

`scripts/audio/cloud_tts.py` signs in with a service account whose only role is Text-to-Speech. It takes the JSON key named by the job's `credentials.google_application_credentials`, then `GOOGLE_APPLICATION_CREDENTIALS`, then the account attached to the host. A publishing account is never used, and a personal sign-in (an `authorized_user` key, or gcloud's application-default login) is refused. Store the key with mode 600, away from both the project and the output folder; `promo.py validate` rejects one placed in the output folder. Where no such key exists, an interactive run switches its job to `voice.provider: gemini` (the Gemini key below, same voice names) and notes the switch in the brief. The default stays as it is, and headless runs always use Chirp 3 HD.

Speech synthesis and Lyria only ever run in plain (non-agent) steps. If a revision round carries notes for `voice_samples`, `audio` or `music_options`, that step is split. An agent part (`part: "direction"`) first turns the notes into text and nothing else (`voice-samples/voices-r<N>.txt` and `direction-r<N>.txt`, which only round N reads, `voice-work/prompt.txt` or `script-spoken.txt`, `music-work/sections.json`) and closes with `promo.py done <job> <step> --part direction`. The plain part follows, and only its argv hold the credential. An agent step's spec never contains a key path or credential flag.

### The Gemini key (Gemini TTS and Lyria)

Gemini speech and generated music (Lyria RealTime) share a single key scoped to the project. It is read in place and never copied into a film, because film folders are served to the motion trace and opened by step agents. The job's `credentials.gemini_env` names the file: one line `GEMINI_API_KEY=`, mode 600, and never inside the output folder (a pack's `defaults.json` can supply a default path). `gemini_tts.mjs` and `lyria_realtime.py` receive it as `--env`. A headless host either points that key at its own file or sets it to `"env"` and provides `GEMINI_API_KEY` itself. Only Gemini speech and Lyria need it: a Chirp 3 HD voice over a music track the operator supplies runs without it.

## Use

In an assistant, ask for it in plain words, for example "make a promo for <product>"; at most one question comes back.

From a script:

```
python3 scripts/promo.py init job.json
# fill job.json (references/headless.md), then:
python3 scripts/promo.py validate job.json
python3 scripts/promo.py next job.json      # the next step's commands, as JSON
python3 scripts/promo.py done job.json <step>
python3 scripts/promo.py resume job.json    # after a review stop
```

The current status, outputs, page URL and usage are always in `<output_dir>/result.json`. Running the skill unattended means meeting `references/headless.md`. In short: the host keeps the job folder and every input folder unwritable to the skill's user, has a different user own the skill and pack files, sets the headless variables, runs adapters as yet another user with a staging folder of its own, and reads stops and results in the documented format.

From the section on interactive background runs in `references/headless.md`, two points matter most when you drive the skill by hand:

- builders are waited on in the foreground, on a sentinel file each one writes as its final act; ending a turn with "waiting" kills them;
- move older rounds off the main disk and keep only the live one there (QA-6; `scripts/film/offload.py` does the move), since a disk that fills up breaks a music bed build halfway through (ENOSPC).

## Brand packs

A pack is a kebab-case folder under `.promo-video/packs/` in the project it belongs to, so `<project>/.promo-video/packs/<brand>/`. To find the project, the skill starts at the job's `project_root` and climbs until a folder contains `.promo-video/` or `.git`. The climb stops before the home folder and at a filesystem boundary. A relative `project_root`, or one that sits in no project, means the run has none; step scripts receive the same project from the driver as `--project`. The job picks its pack with `pack.brand`. Without it, an interactive job takes the one in `<project>/.promo-video/packs.json`, `{"default_brand": "<brand>"}`, which may also carry `"base"`, the project-relative folder of the copy of this skill the project uses. Only one pack ships with the skill, `packs/plain/`, as a worked example; interactive runs fall back to it when the project has no pack by the requested name. In headless mode there is no fallback: the job has to set `pack.brand` and that pack has to exist in the project, under `.promo-video/packs/`. `scripts/packs.py` loads every pack file and rejects symlinks, files outside the pack, files whose owner differs from the owner of the folder above `packs/`, and anything group- or other-writable. A new pack usually begins as a copy of `packs/plain/` in `.promo-video/packs/`. Treat a project's packs as code you are about to execute: when the project came from someone else (a cloned repository that brings its own `.promo-video/`), any interactive run, `validate` too, launches that pack's adapters, so look through the pack first.

Inside a pack:

- `pack.json`, the manifest. Its keys: `brand` (`archive_prefix`, `name`, `spoken`, `written`); `item` (`default_noun`); `look` (the document and fixed side of the look); `end_card` (logo, close line, its sound and that sound's sha256, the stage kit's end-card settings); `sounds` and `motion_sounds` (each file paired with a sha256); `rules` (a generic check type each, with params and a row id; `scripts/packs.py` lists the types); `beats` (lines the pack adds to every script template, the close among them); `written_joins`; `reference_films`; `voice_reference`; `default_story`; `page` (`product`, named by the default page title); `display` (caption display forms as `"<word>=<Form>"`, handed on as `narration.py --display`); `compat` (with `temp_prefixes`, prefixes of temp files an older skill version left, cleared along with the base's own; `names`, the older name of each page global and stage kit mark, so the motion trace can still read films built on an older kit); `adapters`; and `terms` with `private_terms`. Those last two hold the pack's own vocabulary, which must never show up in the base in any spelling the ratchet looks for: the words themselves, a one-word term split at `-` or `_` and rejoined with a space, `_`, `-`, `.`, `/` or nothing, or camelCase, in any case. A term that ends in `-` is a ticket-id prefix. The ratchet is the pack-terms test under `tests/`.
- `look.md`; `rules.md`, the pack's rules, each noting where it came from; `ledger.md`, the history behind each base rule as this brand met it; `corrections.md`, the operator's corrections in the order given; `clients.md`, notes on clients; `assets/`, the files the manifest points to.
- `defaults.json`, laid over `references/defaults.json`. The order is base, then pack, then story, then job.
- `features/<id>/feature.json` plus its `rules.md`, a feature module: `{id, default: "data"|"on", when: {any: [{feature: "<a features.json id>"}]}, beats: [{id, line, after}], rules, qa_rows, motion_events, sounds}`. A module counts as active if the active story lists it and either the feature data turns it on or its default is on. A `when` keyed to a slug, label, template or tag is rejected, because modules follow data and never labels.
- `stories/<id>/`, the story templates (next section).
- `adapters/`, the pack's code (further down).
- `tests/`, the pack's own suite, adapter scan included; from the project root, `python3 -m unittest discover --start-directory .promo-video/packs/<brand>/tests`.

### Adding a story

One story template describes the full script of one kind of product. A new story is a folder `packs/<brand>/stories/<id>/` with three files: `story.json`, plus a `taste.md` and a `rules.md`.

- `story.json` has the shape `{id, when: {any: [{feature}]}, status: "ready"|"slot", item: false | {default_noun}, beats: [{id, after, line, free?}], modules: [{id, after?}], rules, defaults, closing: {staging}, voice_reference, reference_films, outline}`, where the closing staging is either `item-alone` or `item-and-screen`. A story still at `slot` (written down, not yet ready to film) needs no more than `outline`, `item`, `when`, `status` and `id`.
- Its `beats` are the complete template for its films. The pack's beats, such as the close, slot in at their `after`. Every story that is ready carries a beat with id `name`. A `free` beat is a single `<slot>` that each film fills from its own data; it is never compared word for word. Lines say `{item.noun}` or `{item.name}` where the item is meant, never a fixed noun.
- `modules` lists, each with an `after`, the feature modules the story has a beat for. A module missing from that list stays off, its reason naming the story, and no job can switch it on.
- `when` refers to feature ids in `features.json`. The story is chosen afresh at each gate call: a `story` key in the job (`{id, reason}`) wins; failing that, the only story the feature data satisfies (by its `when`); failing that, `default_story` from `pack.json`. If the data fits two stories and the job picks none, `story-selected` fails, and a story still at `slot` fails `story-ready`. A `when` on a slug, label, template, tag, family, item class or host is rejected.
- With `item: false` the story has no item: `{item.noun}` is barred from its lines, and a job that sets `item.noun` is rejected.
- `defaults` can only set `length_s`, `holds_s`, `music.bpm`, `music.scale`, `voice.voice`, `voice.direction` and `voice.samples`.
- Every ready story declares its own `reference_films`, as `[]` until one is approved. Leaving the key out never inherits the pack's list. While the list is empty, the story's next film is its first and waits for a person to review it (CL-4).
- A story can include `stage.js`, a starter stage laying out both cuts on top of the stage kit; `new_film.py` puts a copy in each film at `src/story-stage.js`.
- Staging the close as `item-and-screen` adds the `closing-staging` check: halfway through the name line, the face of the item and an opened phone screen must both sit fully inside the frame, apart from each other.
- The story's two rule files (`taste.md`, `rules.md`) appear in each step's `reads`, next to the pack's rules.

### Written joins and the voice

When a brand is spelled one way and pronounced another (for instance one written word spoken as two), the pack lists it under `written_joins` in `pack.json` as `{written, spoken}`. Everything a viewer reads (script, brief, text on screen, captions, the page) uses the written spelling; the `written-form` check holds that line for the brief, the script and the film. The voice has to hear the spoken spelling, so a plain step, not a person, produces the text-to-speech input: the `spoken_copy.py` script under `scripts/audio/` builds its script part from `user_script.txt` with every join swapped for its spoken form. `text_check.py film` then fails (`spoken-copy`) when that part and the script differ in anything beyond those joins or letter case. There is no SSML or lexicon; the input file itself is the alias, so every voice provider handles it. The close, the caption comparison and the transcript all compare through the joins, which lets a script that writes the joined spelling pass against a take that pronounces it as two words.

### Adding adapters

Adapters are a pack's code: Python files in `packs/<brand>/adapters/`, each declared in the `adapters` list of `pack.json` as `{id, script, kind: "music"|"voice"|"publisher"|"source", env, job_keys, hosts, reads, writes, credentialed}`.

- Adapters run only through the runner in `scripts/`, called as `run_adapter.py --adapter <id> --job <job>` plus, as needed, an input folder (`--in`), an output folder (`--out`) and `--plan` or `--check`. The runner never imports it; it launches it as a separate `python3 -I` process in a new, empty working folder whose environment holds `PATH`, `HOME`, `LANG` and `TMPDIR` and exactly the variables named in its `env`. Packs may not declare variables starting `PROMOSKILL_`; that prefix belongs to the base.
- `job_keys` lists the job keys an adapter owns, each with everything beneath it. The base checks its own keys, passes each claimed key to its adapter (`run_adapter.py --validate`), and rejects any key that no one claims.
- `reads` lists the files from the run that the adapter needs, and `writes` the files it returns. Interactively, the runner stages one and copies back the other; a headless host puts the reads in `--in` and picks the writes up from `--out`.
- A **source** adapter writes the export folder during the brief's fetch part. Of everything there, the base reads exactly three files: `features.json` (`{features: [{id, enabled}], readable: bool}`), `look.json` (the client's `face`, `ink`, `accent` and `ground` roles, each saying where it was found) and `assets.json` (the staged files with their sha256). Any other file is background reading for the brief. A `features.json` marked `readable: false` makes every feature count as active, and the `feature-data` row fails.
- A **publisher** only ever receives approved cuts, and only when their deliverable and encode hashes agree with what QA recorded. Its `--plan` and `--check` modes may change nothing, and any secret reaches it on stdin. Without a declared publisher there is no publish step.
- A **voice** or **music** provider gets a script (or, for music, a prompt) and returns one take plus a usage row.
- Write files only with the base's write helper, which keeps to declared folders, and fetch only with its fetch helper (https only, to hosts and path prefixes listed in the entry's `hosts`). Each pack's tests run the base's static scanner over every adapter; it flags sockets, raw HTTP clients, reads of the whole environment and bare file writes, and every allowed exception carries a reason.

## Tests

```
python3 -m unittest discover --start-directory tests   # the base: stdlib only, passes with only packs/plain/
python3 -m unittest discover --start-directory <project>/.promo-video/packs/<brand>/tests   # a pack's own tests
bash tests/guard_test.sh                               # the brief scripts' write guard
```

Run these from this folder. A test that needs more than the standard library skips and says why; those run in the pinned environments: `python3 scripts/pyrun.py numpy-scipy-pillow -m unittest tests.test_run_learnings` (logo region on a frame, the brand icon cut and its fringe), `python3 scripts/pyrun.py numpy-opencv -m unittest tests.test_run_learnings.TestOnscreenOnAClip` (on-screen matching against a real clip) and `python3 scripts/pyrun.py numpy -m unittest tests.test_house_rules` (the house-rules tests that use numpy). The trace and stage-kit tests use a checkout's three.js from node_modules, or else fetch with npm the version pinned in `new_film.py` (under `scripts/film/`) and check its integrity. A pack runs its numpy tests from its `tests` folder: `python3 <skill>/scripts/pyrun.py numpy -m unittest discover -s . -k .<TestClass>`.
