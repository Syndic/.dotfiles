#!/usr/bin/env python3
"""Report whether a work-item session is starting from current code and skills.

Prints a JSON report of four checks (or only those named with `--check`; a reviewer
given no `--pr` skips `branch`), each `ok`, `stale` or `unverified`, with
the action a stale result calls for and who owns that fix (`implementer` or
`user`). It changes nothing: the skill that runs it acts on the report. See the
plugin README ("Freshness preflight") for what each check compares. Standard
library only, because it runs on the host.
"""
import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

OK, STALE, UNVERIFIED = "ok", "stale", "unverified"
IMPLEMENTER, USER = "implementer", "user"
# Who fixes each check's stale result by default; skills route on it. A check can
# override it: `plugin` is `implementer`-owned when the README's fast-forward rule allows
# the pull (see `check_plugin_checkout`).
OWNERS = {"branch": IMPLEMENTER, "plugin": USER, "skill": USER, "devcontainer": IMPLEMENTER}
CHECKS = tuple(OWNERS)
PLUGIN_ROOT = Path(__file__).resolve().parents[1]
SKILL_PREFIX = "Base directory for this skill: "
# What Claude Code substitutes into a skill body when it loads it.
PLACEHOLDER = re.compile(r"\$ARGUMENTS(?:\[\d+\])?|\$\{[A-Z_]+\}|\$\d+")


@dataclass
class Result:
    rc: int
    out: str
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0


Runner = Callable[[Sequence[str]], Result]


def run(argv: Sequence[str], timeout: int = 120) -> Result:
    try:
        proc = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        return Result(127, "", str(exc))
    except subprocess.TimeoutExpired:
        return Result(124, "", f"timed out after {timeout}s: {' '.join(argv)}")
    return Result(proc.returncode, proc.stdout, proc.stderr)


@dataclass
class Check:
    name: str
    status: str
    detail: str
    action: str = ""
    owner: str = ""  # defaults to OWNERS[name]

    def __post_init__(self) -> None:
        self.owner = self.owner or OWNERS[self.name]


# --------------------------------------------------------------------------- #
# Git helpers
# --------------------------------------------------------------------------- #


def git(repo: Path, *args: str, runner: Runner = run) -> Result:
    return runner(["git", "-C", str(repo), *args])


def fetch_default(repo: Path, runner: Runner = run) -> tuple[str | None, str]:
    """Fetch origin; return (`origin/<default>`, "") or (None, why not)."""
    fetched = git(repo, "fetch", "--quiet", "origin", runner=runner)
    if not fetched.ok:
        return None, f"`git fetch origin` failed: {fetched.err.strip() or fetched.rc}"
    symref = git(repo, "ls-remote", "--symref", "origin", "HEAD", runner=runner)
    match = re.search(r"^ref: refs/heads/(\S+)\s+HEAD$", symref.out, re.MULTILINE)
    if not symref.ok or not match:
        return None, "couldn't read origin's default branch"
    return f"origin/{match.group(1)}", ""


def count(repo: Path, revs: str, runner: Runner = run) -> int | None:
    """Commits in `revs`, or None if git can't resolve it."""
    listed = git(repo, "rev-list", "--count", revs, runner=runner)
    return int(listed.out) if listed.ok and listed.out.strip().isdigit() else None


def dirty(repo: Path, *paths: str, runner: Runner = run) -> bool:
    status = git(repo, "status", "--porcelain", "--untracked-files=all", "--", *paths,
                 runner=runner)
    return bool(status.out.strip())


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #


def check_implementer_branch(repo: Path, runner: Runner = run) -> Check:
    base, why = fetch_default(repo, runner)
    if base is None:
        return Check("branch", UNVERIFIED, why)
    own = count(repo, f"{base}..HEAD", runner)
    behind = count(repo, f"HEAD..{base}", runner)
    if own is None or behind is None:
        return Check("branch", UNVERIFIED, f"couldn't compare HEAD with {base}")
    if own or dirty(repo, runner=runner):
        changes = f"{own} commit(s) of its own" if own else "uncommitted changes"
        return Check("branch", STALE, f"the branch has {changes}, so it may not start from {base}",
                     "stop and ask the user", owner=USER)
    if behind:
        return Check("branch", STALE, f"the branch is {behind} commit(s) behind {base}",
                     f"git merge --ff-only {base}")
    return Check("branch", OK, f"the branch is at {base}")


def check_reviewer_branch(repo: Path, pr: int, runner: Runner = run) -> Check:
    view = runner(["gh", "pr", "view", str(pr), "--json", "headRefOid"])
    try:
        head = json.loads(view.out)["headRefOid"] if view.ok else None
    except (ValueError, KeyError):
        head = None
    if not head:
        return Check("branch", UNVERIFIED, f"couldn't read PR #{pr}'s head with `gh`")
    git(repo, "fetch", "--quiet", "origin", runner=runner)
    local = git(repo, "rev-parse", "HEAD", runner=runner).out.strip()
    if local != head:
        return Check("branch", STALE,
                     f"local HEAD {local[:12]} isn't PR #{pr}'s head {head[:12]}",
                     "the implementer pushes its local commits, or explains the difference")
    if dirty(repo, runner=runner):
        return Check("branch", STALE,
                     "the checkout has uncommitted changes on top of the PR head",
                     "stop and tell the user", owner=USER)
    return Check("branch", OK, f"local HEAD is PR #{pr}'s head {head[:12]}")


def plugin_checkout(plugin_root: Path, runner: Runner = run) -> tuple[Path | None, str | None, str]:
    """(checkout, `origin/<default>`, "") after a fetch, or Nones and why not."""
    top = git(plugin_root, "rev-parse", "--show-toplevel", runner=runner)
    if not top.ok:
        return None, None, f"{plugin_root} isn't in a git checkout"
    checkout = Path(top.out.strip())
    base, why = fetch_default(checkout, runner)
    return checkout, base, why


def main_worktree_on(repo: Path, base: str, runner: Runner = run) -> bool:
    """Whether `repo` is its repo's main worktree with `base`'s branch checked out: the
    README's fast-forward rule ("Fast-forwarding a main worktree")."""
    dirs = git(repo, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir",
               runner=runner)
    git_dir, _, common_dir = dirs.out.strip().partition("\n")
    branch = git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", runner=runner)
    return (dirs.ok and git_dir == common_dir and branch.ok
            and f"origin/{branch.out.strip()}" == base)


def check_plugin_checkout(plugin_root: Path, checkout: Path | None, base: str | None, why: str,
                          runner: Runner = run) -> Check:
    if checkout is None or base is None:
        return Check("plugin", UNVERIFIED, why)
    fix = (f"the user runs `git -C {checkout} pull --ff-only`, then `/reload-plugins` "
           "(or starts a new session) and runs the command again")
    behind = count(checkout, f"HEAD..{base}", runner)
    own = count(checkout, f"{base}..HEAD", runner)
    if own is None or behind is None:
        return Check("plugin", UNVERIFIED, f"couldn't compare {checkout}'s HEAD with {base}")
    if own or behind:
        state = f"{behind} behind and {own} ahead of" if own else f"{behind} commit(s) behind"
        detail = f"{checkout} is {state} {base}"
        if (not own and not dirty(checkout, str(plugin_root), runner=runner)
                and main_worktree_on(checkout, base, runner)):
            return Check("plugin", STALE, detail, f"git -C {checkout} pull --ff-only",
                         owner=IMPLEMENTER)
        return Check("plugin", STALE, detail, "stop; " + fix)
    if dirty(checkout, str(plugin_root), runner=runner):
        return Check("plugin", STALE, f"{plugin_root} has uncommitted changes",
                     "stop and tell the user")
    return Check("plugin", OK, f"{checkout} is at {base}")


def skill_body(text: str) -> str:
    """A SKILL.md minus its frontmatter."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            return text[end + 5:]
    return text


def matches_loaded(body: str, loaded: str) -> bool:
    """Whether `loaded` is exactly `body` with its placeholders substituted."""
    chunks = (re.escape(chunk.strip()) for chunk in PLACEHOLDER.split(body.strip()))
    return re.fullmatch(".*?".join(chunks), loaded.strip(), re.DOTALL) is not None


def strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def last_loaded(transcript: Path, skill_dir: Path) -> str | None:
    """The most recent body this session loaded for the skill at `skill_dir`."""
    marker = f"{SKILL_PREFIX}{skill_dir}\n"
    encoded = json.dumps(marker)[1:-1]  # how the marker reads inside a JSONL line
    found = None
    with transcript.open(encoding="utf-8") as lines:
        for line in lines:
            if encoded not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            for text in strings(entry):
                if text.startswith(marker):
                    found = text[len(marker):]
    return found


def find_transcript(session_id: str, config_dir: Path) -> Path | None:
    hits = sorted((config_dir / "projects").glob(f"*/{session_id}.jsonl"))
    return hits[0] if hits else None


def check_loaded_skill(plugin_root: Path, skill: str, transcript: Path | None,
                       checkout: Path | None, base: str | None, runner: Runner = run) -> Check:
    if checkout is None or base is None:
        return Check("skill", UNVERIFIED, "couldn't find the plugin checkout's default branch")
    if transcript is None:
        return Check("skill", UNVERIFIED, "couldn't find this session's transcript")
    skill_dir = plugin_root / "skills" / skill
    loaded = last_loaded(transcript, skill_dir)
    if loaded is None:
        return Check("skill", UNVERIFIED, f"the transcript doesn't show {skill_dir} being loaded")
    rel = (skill_dir / "SKILL.md").relative_to(checkout)
    shown = git(checkout, "show", f"{base}:{rel}", runner=runner)
    if not shown.ok:
        return Check("skill", STALE, f"{rel} isn't on {base}", "stop and tell the user")
    if not matches_loaded(skill_body(shown.out), loaded):
        return Check("skill", STALE, f"the loaded {skill} differs from {rel} on {base}",
                     "stop; the user runs `/reload-plugins` (or starts a new session) and "
                     "runs the command again")
    return Check("skill", OK, f"the loaded {skill} matches {base}")


def devcontainer_files(repo: Path, runner: Runner = run) -> list[Path]:
    """Tracked and untracked devcontainer files; ignored ones (`__pycache__/`) can't be sources."""
    listed = git(repo, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
                 ".devcontainer", ".devcontainer.json", runner=runner)
    paths = (repo / name for name in listed.out.split("\0") if name)
    return [p for p in paths if p.is_file()]


def parse_created(stamp: str) -> float:
    """Docker's RFC 3339 `Created`, which carries nanoseconds `fromisoformat` rejects."""
    stamp = re.sub(r"(\.\d{6})\d*", r"\1", stamp.strip()).replace("Z", "+00:00")
    return datetime.fromisoformat(stamp).timestamp()


def check_devcontainer(repo: Path, runner: Runner = run) -> Check:
    files = devcontainer_files(repo, runner)
    if not files:
        return Check("devcontainer", OK, "the checkout has no devcontainer")
    ps = runner(["docker", "ps", "--filter", f"label=devcontainer.local_folder={repo}",
                 "--format", "{{.ID}}"])
    if not ps.ok:
        return Check("devcontainer", UNVERIFIED, "couldn't list containers with `docker ps`")
    ids = ps.out.split()
    if not ids:
        return Check("devcontainer", OK, "no devcontainer is running for this checkout")
    newest = max(files, key=lambda p: p.stat().st_mtime)
    for cid in ids:
        created = runner(["docker", "inspect", "--format", "{{.Created}}", cid])
        try:
            started = parse_created(created.out)
        except ValueError:
            return Check("devcontainer", UNVERIFIED, f"couldn't read container {cid}'s creation time")
        if newest.stat().st_mtime > started:
            return Check("devcontainer", STALE,
                         f"{newest.relative_to(repo)} changed after container {cid} was created",
                         f"devcontainer up --workspace-folder {repo} --remove-existing-container")
    return Check("devcontainer", OK, "the running devcontainer postdates every devcontainer file")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def preflight(role: str, skill: str, repo: Path, pr: int | None, transcript: Path | None,
              plugin_root: Path = PLUGIN_ROOT, runner: Runner = run,
              only: Collection[str] = CHECKS) -> dict:
    """Run the checks named in `only`, in `CHECKS` order, minus `branch` for a reviewer
    with no `pr`."""
    checks = []
    if "branch" in only:
        if role == "implementer":
            checks.append(check_implementer_branch(repo, runner))
        elif pr is not None:  # a reviewer with no PR yet has no head to compare
            checks.append(check_reviewer_branch(repo, pr, runner))
    if "plugin" in only or "skill" in only:
        checkout, base, why = plugin_checkout(plugin_root, runner)
        if "plugin" in only:
            checks.append(check_plugin_checkout(plugin_root, checkout, base, why, runner))
        if "skill" in only:
            checks.append(
                check_loaded_skill(plugin_root, skill, transcript, checkout, base, runner))
    if "devcontainer" in only:
        checks.append(check_devcontainer(repo, runner))
    return {
        "fresh": all(c.status != STALE for c in checks),
        "checks": [asdict(c) for c in checks],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role", choices=["implementer", "reviewer"], required=True)
    parser.add_argument("--skill", required=True, help="the running skill's directory name")
    parser.add_argument("--pr", type=int,
                        help="the PR a reviewer reviews; without it a reviewer skips `branch`")
    parser.add_argument("--repo", default=".", help="the checkout the session works in")
    parser.add_argument("--check", action="append", choices=CHECKS, dest="only",
                        help="run only this check (repeatable; default: all)")
    args = parser.parse_args(argv)
    only = args.only or CHECKS
    if args.role == "reviewer" and args.pr is None and args.only and "branch" in args.only:
        parser.error("a reviewer's branch check needs --pr")
    top = run(["git", "-C", args.repo, "rev-parse", "--show-toplevel"])
    if not top.ok:
        parser.error(f"{args.repo} isn't in a git checkout")
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    config_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser()
    transcript = find_transcript(session, config_dir) if session and "skill" in only else None
    report = preflight(args.role, args.skill, Path(top.out.strip()), args.pr, transcript, only=only)
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
