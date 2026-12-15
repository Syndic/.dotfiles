"""Decide whether a workflow run changes any of the given paths. See CLAUDE.md "CI".

Usage: python3 tools/changed_paths_gate.py --output NAME PATTERN [PATTERN...]

A step in a required job calls this, and its later steps run only when it outputs `true`, so
the check always reports (a trigger-level `paths:` filter would leave it Pending). PATTERNs are
git glob pathspecs: `*` stops at `/`, and a directory matches everything under it.

The base comes from the event GitHub Actions describes in its environment:
- `pull_request`: the PR's base commit;
- `push`: the commit before the push, unless it's all zeros (a new branch), which counts as
  changed;
- any other event (`workflow_dispatch`, say): changed, so a manual run always does the work.

It diffs `<base>...HEAD`, so the checkout needs the history back to the base. Renames count as
a delete and an add, so moving a file out of a pattern matches it. It prints the decision and
the files that matched, and appends `NAME=true|false` to `$GITHUB_OUTPUT` when that's set. A
diff that fails (the base isn't fetched, say) exits non-zero, which fails the step and the
check rather than skipping the work.

Standard library only: it runs on the runner's own `python3`.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path


def base_sha(event_name: str, event: Mapping) -> str | None:
    """The commit to diff against, or None when the run should do the work regardless."""
    if event_name == "pull_request":
        sha = event["pull_request"]["base"]["sha"]
    elif event_name == "push":
        sha = event["before"]
    else:
        return None
    return None if set(sha) == {"0"} else sha


def changed_matches(base: str, patterns: Sequence[str], cwd: str | None = None) -> list[str]:
    """Files changed between `base...HEAD` that match a pattern."""
    out = subprocess.run(
        ["git", "--glob-pathspecs", "diff", "--name-only", "--no-renames", f"{base}...HEAD",
         "--", *patterns],
        cwd=cwd, check=True, capture_output=True, text=True,
    ).stdout
    return out.splitlines()


def main(
    argv: Sequence[str], environ: Mapping[str, str] = os.environ, cwd: str | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", required=True, help="the step output to set to true or false")
    parser.add_argument("patterns", nargs="+", metavar="PATTERN")
    args = parser.parse_args(argv)
    raise SystemExit("demo: forced gate failure (#156, throwaway)")

    event_name = environ["GITHUB_EVENT_NAME"]
    event_path = environ.get("GITHUB_EVENT_PATH")
    event = json.loads(Path(event_path).read_text()) if event_path else {}
    base = base_sha(event_name, event)
    if base is None:
        run = True
        print(f"{event_name} event with no base to diff against: doing the work.")
    else:
        try:
            matches = changed_matches(base, args.patterns, cwd)
        except subprocess.CalledProcessError as error:
            print(f"changed_paths_gate: git diff against {base} failed:\n{error.stderr}",
                  file=sys.stderr)
            return 1
        run = bool(matches)
        if run:
            print(f"Changed since {base}, matching a pattern:")
        else:
            print(f"Nothing changed since {base} matches a pattern.")
        for path in matches:
            print(f"  {path}")
    line = f"{args.output}={'true' if run else 'false'}"
    print(line)
    if environ.get("GITHUB_OUTPUT"):
        with open(environ["GITHUB_OUTPUT"], "a") as output:
            output.write(line + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
