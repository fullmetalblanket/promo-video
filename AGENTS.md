# promo-video: rules for changing this repository

This checkout is where the promo-video base gets edited. A project that uses the base keeps its own brand pack in its own repository and either links `skill/` from here or vendors one pinned commit of it.

## Making a change

- Start from any project's session, but edit here, on a branch. Anything beyond a one-line fix happens in a worktree under `.worktrees/` (gitignored), which keeps the linked `main` usable meanwhile.
- Keep every project-specific word out: names, clients, hosts, buckets, emails, local paths, ticket numbers, quotations. Those belong in that project's pack, in its `terms` and `private_terms`, and extra private text folders go in the `private_corpus` list of the project's own pack settings. The hooks read all of it.
- `skill/` stays general. It offers extension points and each project's pack fills them in.

## What has to be true before anything reaches main

- `python3 checks/base-tests.py` passes, with no must-run class skipped (CI runs it the same way).
- The commit and push hooks pass. Do not skip them (`--no-verify`), push from some other clone, or edit on the GitHub website: the hooks alone hold the private lists.
- The diff has had an independent review, and a security review as well whenever it changes `hooks/`, `checks/`, `setup.sh`, `.github/workflows/`, the adapter runner, or any script that touches credentials or writes to disk.

## Pushing

- Pushing is for the maintainer alone. Automated agents that run unattended get no access to this checkout whatsoever, not even to look: changes here come from the maintainer or from an agent working directly for them, and the maintainer pushes them once reviewed. Nobody edits the main working tree casually either, since its `skill/` is what every linked session loads.
- `core.sshCommand` points at `hooks/push-ssh`, and nothing else is supposed to open the deploy key under `.secrets/`. It refuses, and `hooks/pre-push` refuses too, whenever a variable named in the no-push list (`.local/no-push-env`) has been set. git calls `push-ssh` as it connects and calls `pre-push` afterwards, so the pack itself is held back by `pre-push`.
- Every push goes through `hooks/push <remote> <refspec>...`. Before any connection it has `hooks/clean-check` confirm that `hooks/`, `checks/`, `.gitleaks.toml` and `setup.sh` match `HEAD` exactly (nothing staged, edited or new; `pre-push` asks the same first, while `pre-commit` lets through the staged edit it is recording and stops only on edits left unstaged or files not yet added, so a reviewed change to these files goes in with the hooks running), scans the outgoing commits, and records in `.local/` a one-time marker: a hash of a fresh random nonce and a timestamp. It then pushes precisely the commits it scanned, handing the nonce to `push-ssh` through `PROMO_PUSH_NONCE`. `push-ssh` lends the key only when that nonce hashes to the recorded one and the record is younger than ten minutes, and removes the record as it reads it, so `git push --no-verify` finds no key.
- None of this survives someone editing `hooks/` itself: a rewritten wrapper or hook can skip every step above. So whoever pushes first inspects this checkout from outside it, with a checker kept in their own project rather than in here: each file under the guarded paths must hash to the blob `HEAD` records, and `HEAD`'s copies must equal what the published repository's main branch holds (or, before anything is published, the copy the release came from), so any change to them waits for a security review; no stray file may sit anywhere outside `.secrets/`, `.local/` and `.worktrees/` (ignored ones count); replacement refs, grafts and shallow markers must all be absent, and the hooks and scan read objects with replacement switched off; no index entry may be marked to hide an edit; the local git config may hold only what `setup.sh` and a clone put there, with no include; and the two `.local` lists must read as `setup.sh` wrote them. Any failure means no push; after a pass, read the diff about to go out. The hooks start the scan with `python3 -I`, so a module dropped next to `scan.py` is never imported. The public repo's branch protection forbids force pushes and branch deletion.
- Those refusals catch mistakes, not intent: any process can drop its environment, blank the list, or bring its own ssh command. A project that runs unattended agents may add a guard that turns away their requests touching this checkout. Such a guard catches everyday commands and the disguised variants its own tests cover; it is no security boundary, and some command line can always slip past it, as can code an agent hands to a script file, a one-off interpreter, a build tool, `git rebase` exec steps, `git bisect run`, `git submodule foreach` or xargs. It also cannot follow a hard link to a file in here, and it trusts that the environment its hook is shown matches the agent's shell. There is deliberately no confirmation step per push: the key sits unencrypted in `.secrets/` for `push-ssh` to use, so code started on purpose under the maintainer's account is able to read that key and push with it. The maintainer accepts that risk, which is why unattended agents stay out of this checkout entirely and why the outside inspection above comes before each push.
- `hooks/` and `checks/` always run from the main checkout, never from a worktree. `pre-push` stops when `hooks/`, `checks/` or `.gitleaks.toml` there differ from `HEAD` or from a commit on its way out, so a changed check is reviewed and committed before it protects anything.
- Reviewed changes may be pushed under the operator's standing permission.

## Projects that vendor the base

- A project picks up a newer commit through its own reviewed change, with its own tests run over the vendored copy.
- Dependabot opens update branches here. Fetch them, test, merge here, push, then bump each project.
- If something private does get published, fixing it means rewriting public history together with the operator, plus rotating every exposed credential.
