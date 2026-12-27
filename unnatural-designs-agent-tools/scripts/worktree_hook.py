#!/usr/bin/env python3
"""WorktreeCreate / WorktreeRemove hooks: keep Claude Code's worktrees out of the checkout.

Claude Code runs `create` instead of its own `git worktree add` and uses the path on the last
line of stdout. It runs `remove` to delete such a worktree. Both read the hook's JSON from
stdin and exit non-zero, with the reason on stderr, rather than guess. See the plugin README
("Worktree location"). Standard library only, because it runs on the host.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

import dev_cleanup as dc

NAME = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
FETCH_TIMEOUT = 30


class HookError(Exception):
    """Why the hook refused; shown to the user."""


def must(res: dc.Result, what: str) -> str:
    if not res.ok:
        raise HookError(f"{what}: {res.err.strip() or f'exit {res.rc}'}")
    return res.out.strip()


def folder_name(name: str) -> str:
    """Claude Code's own mapping: `feat/x` becomes `feat+x`."""
    if not NAME.fullmatch(name) or {".", ".."} & set(name.split("/")):
        raise HookError(f"invalid worktree name {name!r}")
    return name.replace("/", "+")


def branch_name(folder: str) -> str:
    return f"worktree-{folder}"


def base_commit(repo: str, name: str) -> str:
    """The PR's head for `pr-<n>` (what `--worktree '#<n>'` passes), else the latest default
    branch, or HEAD in a repo without one."""
    pr = dc.PR_COPY.fullmatch(name)
    if pr:
        ref = f"refs/pull/{pr.group('number')}/head"
        listed = must(dc.run(["git", "-C", repo, "ls-remote", "origin", ref], FETCH_TIMEOUT),
                      f"could not look up {ref}")
        if not listed:
            raise HookError(f"origin has no {ref}")
        must(dc.run(["git", "-C", repo, "fetch", "--quiet", "--no-write-fetch-head", "origin",
                     ref], FETCH_TIMEOUT), f"could not fetch {ref}")
        return listed.split()[0]
    base = dc.default_branch(repo)
    if base is None:
        return "HEAD"
    fetched = dc.run(["git", "-C", repo, "fetch", "--quiet", "--no-write-fetch-head", "origin",
                      base[len("origin/"):]], FETCH_TIMEOUT)
    if not fetched.ok:  # offline: a slightly old base beats no worktree
        print(f"using the last fetched {base}: {fetched.err.strip()}", file=sys.stderr)
    return base


def copy_included(repo: str, dest: str) -> None:
    """Copy the gitignored files `.worktreeinclude` names, as Claude Code does without a hook."""
    include = os.path.join(repo, ".worktreeinclude")
    if not os.path.isfile(include):
        return
    listed = [must(dc.git(repo, "ls-files", "-z", "--others", "--ignored", source),
                   "could not list .worktreeinclude files")
              for source in (f"--exclude-from={include}", "--exclude-standard")]
    named, ignored = (set(out.split("\0")) - {""} for out in listed)
    for rel in sorted(named & ignored):
        src, target = os.path.join(repo, rel), os.path.join(dest, rel)
        # A tracked symlink in the new worktree could lead the copy outside it.
        inside = dc.is_within(os.path.realpath(os.path.dirname(target)), dest)
        if os.path.islink(src) or not os.path.isfile(src) or os.path.lexists(target) or not inside:
            print(f"not copied: {rel}", file=sys.stderr)
            continue
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(src, target)


def create(name: str, cwd: str, root: str) -> str:
    folder = folder_name(name)
    repo = dc.main_checkout(cwd)
    if repo is None:
        raise HookError(f"{cwd} is not in a git checkout this hook can add a worktree to")
    # Claude Code refuses a path with a symlink in it.
    dest = os.path.join(os.path.realpath(root), os.path.basename(repo), folder)
    if os.path.lexists(dest):
        if os.path.isdir(dest) and dc.worktree_registered(repo, dest):
            return dest
        raise HookError(f"{dest} exists but is not a worktree of {repo}")
    base = base_commit(repo, name)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    must(dc.git(repo, "worktree", "add", "--quiet", "--no-track", "-b", branch_name(folder), dest,
                base), "git worktree add failed")
    try:
        copy_included(repo, dest)
    except (HookError, OSError) as exc:  # the worktree itself is good
        print(f"{dest}: {exc}", file=sys.stderr)
    return dest


def only_here(repo: str, commit: str, branch: str | None) -> bool:
    """Whether deleting `branch` (or a detached HEAD) would drop the last ref to a commit."""
    skip = [f"--exclude={branch}"] if branch else []
    return bool(must(dc.git(repo, "rev-list", "-n1", commit, "--not", *skip, "--branches",
                            "--remotes", "--tags"), "could not check for unpushed commits"))


def remove(path: str) -> str:
    if not os.path.lexists(path):
        return f"{path} is already gone"
    repo = dc.main_checkout(path)
    if repo is None:
        raise HookError(f"{path} is not a git worktree")
    head = must(dc.git(path, "rev-parse", "HEAD"), "could not read HEAD")
    on = dc.git(path, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = on.out.strip() if on.ok else None
    unique = only_here(repo, head, branch)
    if branch is None and unique:
        raise HookError(f"kept {path}: its detached HEAD has commits no branch holds")
    ok, msg = dc.remove_worktree(repo, path)
    if not ok:
        raise HookError(f"kept {path}: {msg}")
    # Only the branch `create` made, and only when its commits are safe elsewhere.
    if branch == branch_name(os.path.basename(path)):
        msg += "; " + (f"kept branch {branch}: it has unpushed commits" if unique
                       else dc.delete_branch(repo, branch, head)[1])
    return msg


def main(argv: list[str]) -> int:
    os.environ["GIT_TERMINAL_PROMPT"] = "0"
    try:
        event = json.load(sys.stdin)
        if argv == ["create"]:
            roots = dc.load_config(None)["worktree_roots"]
            if not roots:
                raise HookError("worktree_roots is empty in the dev-cleanup config")
            print(create(event["name"], event["cwd"], dc.expand(roots[0])))
        elif argv == ["remove"]:
            print(remove(event["worktree_path"]), file=sys.stderr)
        else:
            raise HookError(f"usage: {Path(__file__).name} create|remove")
    except (HookError, OSError, KeyError, ValueError) as exc:
        print(f"worktree hook: {exc!r}" if isinstance(exc, KeyError) else f"worktree hook: {exc}",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
