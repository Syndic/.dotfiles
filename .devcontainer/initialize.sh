#!/usr/bin/env bash
# initializeCommand: runs on the host before the container exists, on every `up`.
#
# Presents host state in the shape the base image's plumbing consumes: reads into
# .git-plumbing/, host-discovered paths as `.host-*` symlinks devcontainer.json binds.
# See CLAUDE.md "Devcontainer host plumbing".
#
# Must stay compatible with bash 3.2, which is what macOS ships as /bin/bash.
set -euo pipefail

# A failed or missing `ssh`, `docker`, `readlink` or `git config` falls back: each runs in a
# substitution that is an argument or a `case` word, where `set -e` ignores failure.

# /etc/localtime's symlink target -> IANA zone name, or empty if it isn't a zoneinfo link.
initialize_zone_from_link() {
  case "$1" in
    *zoneinfo/*) printf '%s' "${1##*zoneinfo/}" ;;
  esac
}

# Empty for a traversal or absolute path: the container builds /usr/share/zoneinfo/<zone>
# from this.
initialize_sanitize_zone() {
  case "$1" in
    /* | *..*) ;;
    *) printf '%s' "$1" ;;
  esac
}

# First path of an `ssh -G` list value (the one ssh appends to), or empty unless absolute: a
# literal `~` would dangle the bind with a Docker error nowhere near the cause.
initialize_first_abs_path() {
  local first=""
  read -r first _ <<<"$1" || true
  case "$first" in
    /*) printf '%s' "$first" ;;
  esac
}

# The configured allowed-signers file ($1) if readable, else the fallback ($2), so the bind
# can't dangle.
initialize_signers_target() {
  if [ -n "$1" ] && [ -r "$1" ]; then
    printf '%s' "$1"
  else
    printf '%s' "$2"
  fi
}

# Placeholder for the ssh-agent socket bind ($1) where Docker Desktop doesn't intercept its
# path (CI runners, plain Docker on Linux). Without one the bind fails before the container
# starts; agent forwarding doesn't work there either way.
initialize_ensure_agent_socket() {
  [ ! -e "$1" ] || return 0
  case "$(docker info 2>/dev/null)" in
    *"Docker Desktop"*) return 0 ;;
  esac
  sudo mkdir -p "$(dirname "$1")"
  sudo touch "$1"
}

# Sourcing (the tests) stops here.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

# An exported CDPATH would make `cd` print the directory it found.
unset CDPATH
devcontainer="$(cd "$(dirname "$0")" && pwd -P)"
plumbing="$devcontainer/.git-plumbing"
mkdir -p "$plumbing"
cd "$devcontainer/.."

# Fail loud outside a git checkout; the container side is PLUMBING_REQUIRE_GIT_CHECKOUT=1.
common="$(git rev-parse --path-format=absolute --git-common-dir)"
ln -sfn "$common" "$devcontainer/.host-git-common"
printf '%s\n' "$common" >"$plumbing/host-git-common-path"

# Empty keeps the container's default zone.
zone="$(initialize_zone_from_link "$(readlink /etc/localtime 2>/dev/null)")"
if [ -z "$zone" ] && [ -r /etc/timezone ]; then
  zone="$(tr -d '[:space:]' </etc/timezone)"
fi
printf '%s\n' "$(initialize_sanitize_zone "$zone")" >"$plumbing/host-timezone"

# Snapshot for the base image to install at postStart when the Dev Containers extension
# hasn't already done so. Empty file if absent. The file can hold a token, so the snapshot
# gets its mode (`-p`). Removing the old one first means the content is never in a file with
# the old mode, and a read-only one can be replaced.
rm -f "$plumbing/host-gitconfig"
if [ -r "$HOME/.gitconfig" ]; then
  cp -p "$HOME/.gitconfig" "$plumbing/host-gitconfig"
else
  touch "$plumbing/host-gitconfig"
fi

# The file ssh appends to, so a host accepted in-container lands on the host.
known_hosts="$(initialize_first_abs_path \
  "$(ssh -G github.com 2>/dev/null | sed -n 's/^userknownhostsfile //p')")"
[ -n "$known_hosts" ] || known_hosts="$HOME/.ssh/known_hosts"
# The mode applies only if this creates the directory, and only to the last one, which is what
# SC2174 warns about and what we want: an existing one keeps the user's.
# shellcheck disable=SC2174
mkdir -p -m 700 "$(dirname "$known_hosts")"
# The bind needs a real target; an empty one is what ssh would create on first use.
touch "$known_hosts"
ln -sfn "$known_hosts" "$devcontainer/.host-known-hosts"

signers_fallback="$plumbing/empty-allowed-signers"
signers="$(initialize_signers_target \
  "$(git config --type=path --get gpg.ssh.allowedSignersFile 2>/dev/null)" \
  "$signers_fallback")"
[ "$signers" != "$signers_fallback" ] || touch "$signers_fallback"
ln -sfn "$signers" "$devcontainer/.host-allowed-signers"

initialize_ensure_agent_socket /run/host-services/ssh-auth.sock
