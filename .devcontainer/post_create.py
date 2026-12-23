"""postCreateCommand: provisions the container's venvs, Galaxy collections and git hooks.

devcontainer.json runs it with `uv run --no-project`, since the image has no Python of its
own; uv takes the version from .python-version.

One venv per interpreter; full rationale in CLAUDE.md "Python 3.9 pin":
  ~/.venv-baseline  frozen 3.9.6, pytest (baseline run); not on PATH, called by path
  ~/.venv-tooling   the uv project (pyproject.toml + uv.lock), every group; the default
                    python3 on PATH
PATH and UV_PROJECT_ENVIRONMENT live in devcontainer.json; keep both in step.
"""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
BASELINE_VENV = Path.home() / ".venv-baseline"
TOOLING_VENV = Path.home() / ".venv-tooling"

# The frozen CLT patch: no renovate annotation, so nothing ever bumps it.
BASELINE_PYTHON = "3.9.6"


def run(*argv: str) -> None:
    subprocess.run(argv, cwd=WORKSPACE, check=True)


def build_baseline_venv() -> None:
    # --no-project: this venv isn't the uv project, whose requires-python it doesn't meet.
    run("uv", "venv", "--no-project", "--python", BASELINE_PYTHON, str(BASELINE_VENV))
    run("uv", "pip", "install", "--python", f"{BASELINE_VENV}/bin/python", "-r", "test-requirements.txt")


def build_tooling_venv() -> None:
    run("uv", "sync", "--locked")
    # Runtime collections (mirrors phase2.install_galaxy_requirements()) plus the
    # test-only ones molecule's docker driver needs.
    for requirements in ("requirements.yml", "requirements-dev.yml"):
        run(f"{TOOLING_VENV}/bin/ansible-galaxy", "collection", "install", "-r", requirements)


def _git(workspace: Path, *args: str) -> str:
    """The git command's stdout, stripped; empty if it fails."""
    return subprocess.run(["git", *args], cwd=workspace, stdout=subprocess.PIPE, text=True).stdout.strip()


def unset_redundant_hooks_path(workspace: Path) -> None:
    """Clear core.hooksPath when it equals git's default, because pre-commit refuses to
    `install` while it's set. Any other value might be a hooks dir the user wants, so it stays,
    with a warning."""
    hooks_path = _git(workspace, "config", "--get", "core.hooksPath")
    if not hooks_path:
        return
    default = Path(_git(workspace, "rev-parse", "--path-format=absolute", "--git-common-dir"), "hooks")
    configured = workspace / hooks_path

    # Same inode, not string equality: the base image's plumbing makes the two paths name one
    # directory through a symlink.
    if configured.exists() and default.exists() and os.path.samefile(configured, default):
        # --worktree when available; never the global config.
        per_worktree = _git(workspace, "config", "--get", "extensions.worktreeConfig") == "true"
        scope = "--worktree" if per_worktree else "--local"
        subprocess.run(["git", "config", scope, "--unset", "core.hooksPath"], cwd=workspace, check=True)
        print(f"post_create: unset redundant core.hooksPath (equalled git's default {default})", file=sys.stderr)
    else:
        print(
            f"post_create: core.hooksPath is set to a non-default path ({hooks_path}) - leaving it alone\n"
            "post_create: 'pre-commit install' may fail; clear it manually if that's not intended",
            file=sys.stderr,
        )


def main() -> None:
    # First: everything below runs git against the worktree, which resolves only once the
    # base image's plumbing has bridged the common dir. Its PLUMBING_* inputs are in
    # devcontainer.json. See CLAUDE.md "Devcontainer host plumbing".
    run("/usr/local/bin/devcontainer-plumbing", "post-create")

    # Before the builds, so neither waits on uv's install lock: CLAUDE.md "Python 3.9 pin".
    tooling_python = (WORKSPACE / ".python-version").read_text().strip()
    run("uv", "python", "install", "--no-bin", BASELINE_PYTHON, tooling_python)

    with ThreadPoolExecutor() as pool:
        builds = [pool.submit(build_baseline_venv), pool.submit(build_tooling_venv)]
    for build in builds:
        build.result()

    unset_redundant_hooks_path(WORKSPACE)
    # Full path: postCreate may not see remoteEnv's PATH yet.
    run(f"{TOOLING_VENV}/bin/pre-commit", "install")


if __name__ == "__main__":
    main()
