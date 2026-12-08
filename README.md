# promo-video

An agent skill that makes a product promo film end to end: a brief, house taste rules, a scripted voice and music, horizontal and vertical cuts, scripted QA, render and web encode. The skill itself is in `skill/`; its `README.md` covers requirements, brand packs and use, and `skill/SKILL.md` is the workflow an agent follows.

The skill is a general base. Everything one project knows (its look, sounds, rules, stories, data exports and publishing) lives in that project's own brand pack, inside the project's repository and never in this one. The base bundles one example pack, `skill/packs/plain/`.

## Layout

| Path | What it is |
|---|---|
| `skill/` | The skill itself, with its scripts, templates, references, pinned requirements, tests and the `plain` example pack |
| `setup.sh` | Prepares a checkout for committing and pushing; `--link` installs the skill for your harness |
| `hooks/` | `pre-commit`, `pre-push`, `push-ssh` (the program `core.sshCommand` names), `clean-check`, and `push`, the command to push with |
| `checks/` | `scan.py` (the private and generic checks), `base-tests.py` and the lists they read |
| `.github/` | CI (generic checks, actionlint, base tests) and Dependabot |
| `AGENTS.md` | The rules for changing this repository |

## Install

Clone this repository somewhere permanent, then link the skill into your harness:

```
./setup.sh --link
```

That puts a `promo-video` link to `skill/` in the `skills` folder of `~/.claude` and of every `~/.claude-*` config folder that has one. An entry already there is left alone unless it is this checkout's own link. For another harness, link `skill/` into its skills folder yourself. A project that wants a fixed copy can vendor one commit of `skill/` and check it by hash instead.

## Making changes

Read `AGENTS.md` first. A checkout used for commits needs one setup run:

```
./setup.sh --name "<name>" --email <your GitHub no-reply address> --project <absolute path of a project with a pack>
```

That run records the hooks folder, the commit identity and the push command in this repository's own git config, makes a deploy key in the gitignored `.secrets/` folder and shows its public key, and writes two gitignored lists under `.local/`: `projects` (whose packs the hooks read) and `no-push-env` (variables whose presence blocks a push). Global git config and `~/.ssh` are left untouched.

The hooks run the main checkout's `checks/scan.py` on every commit and push. It looks for each registered project's brand terms, private terms and pack file hashes, and for any five consecutive words taken from that project's private text (except runs listed with a reason in `checks/allowed-runs.txt`). It also runs gitleaks over exactly what would be committed and looks for email addresses, local machine paths, agent session links, data URIs, long base64 runs and any media or binary file missing from `checks/media-fixtures.txt`. On a push it also checks each commit's author and committer, ref names and tag text. Hits are reported by file and line, never by content.

Run the base tests the way CI does (with the numpy set from `skill/tests/requirements-ci.txt`, named by `PROMOSKILL_TEST_PYTHON` and `PROMOSKILL_TEST_SITE`); a class listed in `checks/must-run.txt` that skips fails the run:

```
python3 checks/base-tests.py
```

## Licence

Apache License 2.0; see `LICENSE`. A project's own brand pack is that project's, under whatever terms it chooses.
