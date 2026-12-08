#!/usr/bin/env bash
# Prepares this checkout for committing and pushing, or links the skill into the harness config folders.
#
#   ./setup.sh --name <name> --email <github no-reply address> --project <absolute project root> [--project ...]
#              [--no-push-env <variable> ...] [--origin <ssh address of a github.com fork>]
#   ./setup.sh --link
#
# The first form runs at the top of the main checkout (a linked worktree is refused). In this repository's own git
# config it records: the hooks folder (this checkout's hooks/, by absolute path, so copies inside a worktree never
# run), the commit identity, and hooks/push-ssh as core.sshCommand. It creates the deploy key in .secrets/ if there
# is none and shows its public key, writes .local/known_hosts, adds every --project root to .local/projects, and
# writes the no-push list: each --no-push-env, a variable that only an unattended agent's environment sets (none by
# default; the list may be empty). origin is set to the public repository's ssh address, or to --origin for a fork
# (a github.com ssh address, the only host whose key .local/known_hosts holds). Running it
# again is harmless. Global git config and ~/.ssh stay untouched.
#
# --link puts a promo-video link to skill/ in the skills folder of ~/.claude and of every ~/.claude-* config folder
# that has one, reporting each. An entry already there is left alone unless it is this checkout's own link.
set -euo pipefail

root=$(cd "$(dirname "$0")" && pwd -P)
die() {
  echo "setup: $1" >&2
  exit 1
}

link() {
  local target="$root/skill" conflicts=0 d dest
  [ -d "$target" ] || die "no skill/ folder in $root"
  for d in "$HOME/.claude" "$HOME"/.claude-*; do
    [ -d "$d/skills" ] || continue
    dest="$d/skills/promo-video"
    if [ -L "$dest" ]; then
      if [ "$(readlink "$dest")" = "$target" ]; then
        echo "linked already: $dest -> $target"
      else
        echo "left alone (a link to somewhere else): $dest" >&2
        conflicts=$((conflicts + 1))
      fi
    elif [ -e "$dest" ]; then
      echo "left alone (not a link): $dest" >&2
      conflicts=$((conflicts + 1))
    else
      ln -s "$target" "$dest"
      echo "linked: $dest -> $target"
    fi
  done
  [ "$conflicts" -eq 0 ] || die "$conflicts skills folder entries were left alone"
}

if [ "${1:-}" = "--link" ]; then
  [ $# -eq 1 ] || die "--link takes no other argument"
  link
  exit 0
fi

name="" email=""
projects=()
no_push=()
gh=github.com
public="git@$gh:fullmetalblanket/promo-video.git"
while [ $# -gt 0 ]; do
  case "$1" in
    --name) name="${2:-}"; shift 2 || die "--name needs a value" ;;
    --email) email="${2:-}"; shift 2 || die "--email needs a value" ;;
    --project) projects+=("${2:-}"); shift 2 || die "--project needs a value" ;;
    --no-push-env) no_push+=("${2:-}"); shift 2 || die "--no-push-env needs a value" ;;
    --origin) public="${2:-}"; shift 2 || die "--origin needs a value" ;;
    *) die "unknown argument: $1" ;;
  esac
done

[ -n "$name" ] || die "--name is required"
case "$email" in
  *@users.noreply.github.com) ;;
  *) die "--email takes the GitHub no-reply form (ending in users.noreply.github.com)" ;;
esac
[ "${#projects[@]}" -gt 0 ] || die "at least one --project is required"
for p in "${projects[@]}"; do
  case "$p" in /*) ;; *) die "--project takes an absolute folder: $p" ;; esac
  [ -d "$p/.promo-video/packs" ] || die "$p has no .promo-video/packs/ folder"
done
[[ "$public" =~ ^git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git$ ]] ||
  die "--origin takes the ssh address of a github.com repository (git at github.com, then OWNER/REPO.git)"
for v in ${no_push[@]+"${no_push[@]}"}; do
  case "$v" in '' | *[!_0-9A-Za-z]* | [0-9]*) die "--no-push-env must be a variable name: $v" ;; esac
done
case "$root" in *"'"*) die "the checkout path holds a single quote, which core.sshCommand cannot carry" ;; esac
[ -d "$root/.git" ] || die "run this at the root of the main checkout (git init first; not in a linked worktree)"
[ "$(git -C "$root" rev-parse --show-toplevel)" = "$root" ] || die "$root is not the top of its git checkout"

git -C "$root" config --local core.hooksPath "$root/hooks"
git -C "$root" config --local user.name "$name"
git -C "$root" config --local user.email "$email"
git -C "$root" config --local core.sshCommand "'$root/hooks/push-ssh'"
# OpenSSH, so git does not first run push-ssh with -G to find out
git -C "$root" config --local ssh.variant ssh
# origin is the public repository (or the --origin fork) over ssh, the push key's own route; another origin is never
# replaced
origin=$(git -C "$root" config --local --get remote.origin.url || true)
if [ -z "$origin" ]; then
  git -C "$root" remote add origin "$public"
elif [ "$origin" != "$public" ]; then
  die "origin is already set to another address; set it to $public by hand, then run this again"
fi
git -C "$root" config --local --get remote.origin.fetch >/dev/null ||
  git -C "$root" config --local remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"

umask 077
mkdir -p "$root/.secrets" "$root/.local"
chmod 700 "$root/.secrets" "$root/.local"

# GitHub's published ed25519 host key (api.github.com/meta, ssh_keys), so the first push needs no trust-on-first-use.
printf '%s\n' "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl" \
  >"$root/.local/known_hosts"

touch "$root/.local/projects"
for p in "${projects[@]}"; do
  grep -qxF "$p" "$root/.local/projects" || printf '%s\n' "$p" >>"$root/.local/projects"
done
# each project's origin address as it is now: the scan reads a project's remote develop only from this address
: >"$root/.local/project-origins"
while IFS= read -r p; do
  [ -n "$p" ] || continue
  printf '%s\t%s\n' "$p" "$(git -C "$p" config --get remote.origin.url || true)" >>"$root/.local/project-origins"
done <"$root/.local/projects"
if [ ${#no_push[@]} -gt 0 ]; then printf '%s\n' "${no_push[@]}"; fi | sort -u >"$root/.local/no-push-env"

key="$root/.secrets/deploy_key"
if [ ! -f "$key" ]; then
  ssh-keygen -q -t ed25519 -N "" -C "promo-video deploy key" -f "$key"
  echo "setup: created a deploy key; add this public half to the repository with write access:"
fi
chmod 600 "$key"
cat "$key.pub"

echo "setup: done; .local/projects lists $(grep -c . "$root/.local/projects") project(s)"
