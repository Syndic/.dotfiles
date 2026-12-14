"""Run a check that can't fix files: warn locally, fail in CI. See CLAUDE.md "Lint".

Usage: python3 tools/warn_unless_ci.py <tool> [args...]

The tool's output passes straight through. The exit code is the tool's when the `CI`
environment variable is set and non-empty, and 0 otherwise, with a warning line when the
tool failed. A tool that can't be started fails either way: that's a broken setup, not a
finding.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence

USAGE = "usage: warn_unless_ci.py <tool> [args...]"


def in_ci(environ: Mapping[str, str]) -> bool:
    return bool(environ.get("CI"))


def main(argv: Sequence[str], environ: Mapping[str, str] = os.environ) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        returncode = subprocess.call(list(argv))
    except OSError as error:
        print(f"warn_unless_ci: can't run {argv[0]}: {error}", file=sys.stderr)
        return 127
    if returncode == 0 or in_ci(environ):
        return returncode
    print(
        f"warning: {argv[0]} exited {returncode}. Not blocking outside CI; the `pre-commit` job fails on it.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
