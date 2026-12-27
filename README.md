# dotfiles

Joshua Yanchar's dotfiles, managed with Ansible. Supports macOS and
Debian/Ubuntu Linux.

## Install

```bash
curl -fsSL https://install.yanch.ar | bash -s -- --host PROFILE
```

Replace `PROFILE` with one of the host profiles in [`host_vars/`](host_vars).
Works on a fresh machine or one that's been bootstrapped before — re-runs
are idempotent.

If you leave off `--host`, you'll be prompted to pick a profile
interactively (assuming you have a terminal).

## Uninstall

```bash
python3 ~/.dotfiles/uninstall.py
```

By default this removes every symlink under `$HOME` that points into
`~/.dotfiles` and restores the most-recent `<name>.backup-N` sibling for
each path, and unregisters the `unnatural-designs-agent-tools` Claude Code plugin marketplace
from `~/.claude/settings.json`. It does **not** touch packages, Homebrew itself, or the
checkout. The plan is printed first; a single `y/N` covers all actions.

Opt-in flags broaden the teardown:

| Flag | Effect |
|------|--------|
| `--brew-packages` | Uninstall packages listed in the layered Brewfiles. On macOS this includes the Claude desktop app (`cask "claude"`), which is quit first — even a copy you installed yourself, since install adopts it. |
| `--apt-packages` | Uninstall apt packages from the layered apt lists (Linux). |
| `--flatpak-packages` | Uninstall flatpaks from the layered lists (Linux). |
| `--ansible` | `brew uninstall ansible`. |
| `--homebrew` | Run the official Homebrew uninstall script. |
| `--repo` | Print (does not execute) the `rm -rf ~/.dotfiles` command. |
| `--all` | All of the above. |
| `--yes` | Skip the confirmation prompt. |
| `--host PROFILE` | Override the host profile (defaults to the one recorded at install). |

`--host` defaults to the profile recorded in
`~/.dotfiles/.installed-host` at install time, so you usually don't need
to pass it. Without a tty and without `--yes`, the plan is printed and
nothing is done — useful for previewing.

## What it does

The bootstrap shim:

1. Installs platform-specific phase-2 prereqs:
   - **macOS**: Xcode Command Line Tools (needed for `git` and `python3`).
   - **Debian/Ubuntu**: `git`, `python3`, `curl`, `ca-certificates`, plus
     Homebrew's Linux build deps.
2. Clones this repo to `~/.dotfiles`.
3. Hands off to `phase2.py`, which installs Homebrew (Linuxbrew on Linux),
   installs Ansible via brew, and runs the playbook against the selected
   host profile.

The Ansible playbook is what actually configures the machine —
brew/apt/flatpak package installs, dotfile symlinks, macOS preferences,
certs, SSH config. The bash + Python layers are just bootstrap; most
behavior lives in the roles under [`roles/`](roles).

If you're modifying this code, see [CLAUDE.md](CLAUDE.md) for the
invariants that matter (two-language split, sudo flow, output buffering,
package-layering naming convention, etc.) before touching anything
load-bearing.

## Where things live

| Path | What's there |
|------|--------------|
| `install.sh`, `phase2.py` | The two-phase bootstrap. |
| `uninstall.py`, `uninstall.yml` | Inverse of the bootstrap. Symlink/backup removal in Python; package teardown delegated to the companion playbook + `roles/{apt,flatpak,homebrew}/tasks/uninstall.yml`. |
| `_dotfiles_common.py` | Output helpers + host-profile resolution shared by `phase2.py` and `uninstall.py`. |
| `site.yml`, `inventory.yml` | Ansible entry point + host inventory. |
| `group_vars/`, `host_vars/` | Variable scopes for the playbook. |
| `roles/` | Roles that do the work: `homebrew`, `apt`, `flatpak`, `dotfiles`, `certs`, `ssh`, `macos_defaults`, `claude_code`. |
| `unnatural-designs-agent-tools/` | Claude Code plugin (and its own marketplace) holding personal skills, e.g. `/unnatural-designs-agent-tools:dev-cleanup`, and hooks that put Claude Code's worktrees under `~/Work/worktrees`. The `claude_code` role registers it in `~/.claude/settings.json`; edits apply at the next Claude Code session. See [`unnatural-designs-agent-tools/README.md`](unnatural-designs-agent-tools/README.md). |
| `brewfiles/` | Layered Homebrew package lists — `common.Brewfile` (cross-platform) + `groups/<group>.Brewfile` (per `purpose` and `os` group sets; macOS-only entries live in `groups/macos.Brewfile`) + `hosts/<host>.Brewfile`. Used on both macOS and Linuxbrew. |
| `requirements.yml` | Ansible Galaxy collections (`community.general`, `geerlingguy.mac`) installed by `phase2.py` before the playbook runs. |
| `home_source/common/`, `home_source/groups/<group>/`, `home_source/hosts/<host>/` | Source tree the `dotfiles` role symlinks into `$HOME`. Layered the same way as the package vars: common → per-group (one per active group set, e.g. `personal`/`macos`) → host; see [Add or change a dotfile](#add-or-change-a-dotfile) for which one wins. |
| `tests/` | bats + pytest unit suites, per-role molecule scenarios, and Linux e2e harnesses (see [`tests/`](tests/)). |
| `.devcontainer/` | Debian devcontainer with ansible / ansible-lint / molecule / pytest / pre-commit pre-installed. |

## Common tasks

### Add or change a dotfile

Drop the file under `home_source/common/<path>` (mirroring its location
under `$HOME`). For group-scoped overrides — e.g. only on `personal`
machines or only on `macos` machines — use
`home_source/groups/<group>/<path>`; for host-specific overrides, use
`home_source/hosts/<host>/<path>`. Then re-run the install command — the
`dotfiles` role builds the effective tree from common, the per-group
directories (one per active group set) and the host's: at the same
relative path the host's file wins over a group's, and a group's over
common's. Two groups may share a directory, but not both supply the
same file (or a file where the other has a directory): the run stops and
names the path, and you move it to one group, to common, or to the host
([ADR 0001](docs/adr/0001-group-scopes-are-unranked-peers.md)). It backs
up any conflicting file in `$HOME` to `<name>.backup-N`, then replaces
it with a symlink into the repo.

### Add a package

| Goal | Where it goes |
|------|---------------|
| Cross-platform tool via Homebrew (works on macOS and Linuxbrew) — formula, or cask with Linux builds | `brewfiles/common.Brewfile` |
| Purpose-scoped (personal vs work) | `brewfiles/groups/<personal\|work>.Brewfile` |
| macOS-only — formula, cask without Linux builds, or anything you only want on Macs | `brewfiles/groups/macos.Brewfile` |
| Host-specific | `brewfiles/hosts/<host>.Brewfile` |
| Linux-only system package | `common_apt` in `group_vars/all.yml`, `group_<set>_apt` in any `group_vars/<group>.yml`, or `host_apt` in `host_vars/<host>.yml` |
| Linux GUI app via Flatpak | `common_flatpak` / `group_<set>_flatpak` / `host_flatpak` — same three-layer shape as apt |

A package from a third-party tap goes in by its full name
(`brew "<user>/<repo>/<name>"`), next to a `tap "<user>/<repo>"` line. The
playbook trusts exactly those packages and their dependencies, which Homebrew
requires before it will load them.

Full variable-naming convention is in [`group_vars/all.yml`](group_vars/all.yml).

### Skip the `brew upgrade` pass on a run

After installing anything new in a Brewfile, the playbook runs `brew
upgrade` once to bring already-installed packages to their latest
versions. Pass `--no-upgrade` to skip that pass for a single run —
useful when you want Brewfile-only changes picked up without the
network cost of refreshing existing packages:

```bash
curl -fsSL https://install.yanch.ar | bash -s -- --host PROFILE --no-upgrade
```

The flag is forwarded through `install.sh` → `phase2.py` →
`ansible-playbook -e homebrew_upgrade_outdated=false`. The underlying
role variable defaults to true in
[`roles/homebrew/defaults/main.yml`](roles/homebrew/defaults/main.yml).

### Add a new host

1. Add `host_vars/<hostname>.yml`. For a macOS host: set `host_brewfile`
   pointing at the host's Brewfile. For a Linux host: also set `host_apt:
   [...]` and `host_flatpak: [...]` if the host needs anything beyond the
   common/group layers.
2. Add `brewfiles/hosts/<hostname>.Brewfile`.
3. List the hostname under one purpose group in `inventory.yml`
   (`personal` or `work`).
4. Run the install command above with `--host <hostname>` on the target
   machine.

Host-specific dotfiles overlays are optional. The `dotfiles` role picks
up `home_source/hosts/<hostname>/` automatically if it exists — drop
files there to override `common/` or `groups/<group>/` on this host
only. Set `host_dotfiles` in `host_vars/<hostname>.yml` if you need the
overlay rooted somewhere other than the default path.

## Tests

Run them from the devcontainer — see [Dev environment](#dev-environment)
below. `.devcontainer/post_create.py` installs bats, pytest, pre-commit,
molecule, yamllint, and ansible-lint, so none of them is needed on the host.

```bash
./tests/run                         # everything (python + bash + pre-commit + molecule)
./tests/run fast                    # python + bash + pre-commit (skip molecule — no docker)
./tests/run python                  # pytest: the 3.9 baseline run + the tooling run, in parallel
./tests/run bash                    # bats only
./tests/run pre-commit              # every pre-commit hook, failing as CI does
./tests/run molecule                # molecule per-role scenarios (needs docker)
pre-commit run --all-files          # run hooks manually (installed by post_create.py)
```

The pre-commit hooks come in two kinds. Fixers (trailing whitespace, final
newline, LF line endings) fix the file and stop the commit: re-stage and commit
again. Checks that can't fix anything (yamllint, ansible-lint, the repo's own
guards) only warn on a local commit, so you can commit unfinished work and
switch branches, but CI's `pre-commit` job fails on them, and so does
`./tests/run pre-commit`. Details are in [CLAUDE.md](CLAUDE.md) under "Lint".

All of it works the same on a **git worktree** as on a full clone: the
devcontainer bridges the host's git common directory in, so `pre-commit` and
anything else that shells out to git resolve normally.

Molecule scenarios live under `roles/<role>/molecule/<scenario>/` and gate every
PR alongside pytest/bats. They cover the dotfiles, apt, flatpak, homebrew, and
claude_code roles.

Two end-to-end Linux harnesses live under `tests/`, both running inside a
fresh Debian container as a non-root sudo user, with a real Homebrew install,
a real `brew install ansible` and the full playbook:

```bash
./tests/e2e-linux.sh                # install only — ~4 min in CI
./tests/e2e-roundtrip-linux.sh      # install ↔ uninstall ↔ install ↔ uninstall --all — ~4 min in CI
```

The round-trip harness catches regressions where `uninstall.py` /
`uninstall.yml` fall out of sync with `install.sh` / `phase2.py` /
`site.yml` — assertion logic lives in
[`tests/lib/e2e_assertions.py`](tests/lib/e2e_assertions.py). The two
scripts share Docker plumbing via
[`tests/lib/e2e-common.sh`](tests/lib/e2e-common.sh).

In CI, [`.github/workflows/e2e-linux.yml`](.github/workflows/e2e-linux.yml)
runs the round-trip as a required check on every pull request, doing the work
only when the PR touches something it exercises; both harnesses also run from
the Actions tab's manual trigger. [CLAUDE.md](CLAUDE.md) "CI" has the
details.

## Dev environment

A Debian-based devcontainer is set up in [`.devcontainer/`](.devcontainer)
with the latest Python as its default (for ansible/ansible-lint/molecule, the
tooling tests, and everyday work), Python 3.9.6 for the baseline test run only,
bats, pytest, and pre-commit pre-installed.
It builds on a shared base image published by
[Syndic/unnatural_designs](https://github.com/Syndic/unnatural_designs), which
carries the host plumbing (worktree git resolution, host timezone, commit signing).

The host needs Docker, git and a `python3` of 3.10 or newer: the hook that runs before
the container exists is a Python script. macOS's own `/usr/bin/python3` is 3.9, so
install a newer one, for example with `brew install python`, and put it ahead on `PATH`.

Open in VS Code with "Reopen in Container", or drive it from the CLI:

```bash
devcontainer up --workspace-folder .
devcontainer exec --workspace-folder . ansible-lint
```

Before adding shell, see CLAUDE.md, "The two-language split is intentional".

## How the short URL works

`https://install.yanch.ar` is a Cloudflare redirect to the raw
`install.sh` on GitHub's `main` branch. `curl -fsSL` follows the redirect
(`-L`) and pipes the final response body to `bash`. Nothing on the
install URL needs to be updated when `install.sh` changes — the redirect
always resolves to whatever is on `main`.

### Cloudflare setup

In the Cloudflare dashboard for `yanch.ar`:

1. **DNS** → add a proxied (orange-cloud) record so the hostname resolves
   through Cloudflare. A `CNAME` for `install` pointing to `yanch.ar` (or
   any placeholder — Cloudflare answers before origin) works; the record
   just needs to exist and be proxied.
2. **Rules → Redirect Rules** → create a single-redirect rule:
   - **When incoming requests match**: `Hostname equals install.yanch.ar`
   - **Then**:
     - Type: **Static**
     - URL: `https://raw.githubusercontent.com/Syndic/.dotfiles/refs/heads/main/install.sh`
     - Status code: 301
     - Preserve query string: off
3. Test:
   ```bash
   curl -sSI https://install.yanch.ar          # should show 301 + Location header
   curl -fsSL https://install.yanch.ar | head  # should show install.sh contents
   ```
