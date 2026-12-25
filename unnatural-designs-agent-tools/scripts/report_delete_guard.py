#!/usr/bin/env python3
"""Keep `wrap-up`'s pre-approved `delete_artifact` to this session's review report.

A PreToolUse hook in `wrap-up`'s frontmatter, where `allowed-tools` pre-approves
`delete_artifact`. It reads the call on stdin and stays silent, which lets that
grant stand, only when the slug is one a `.implement-work-item/pr-<number>.json`
in the session's checkout records as its published report. For any other call it
answers `ask`, so the user confirms it. It never allows or denies a call itself,
and what it can't read or parse it treats as another artifact. See the plugin
README ("The review report"). Standard library only, because it runs on the host.
"""
import json
import sys
from pathlib import Path

STATE_DIR = ".implement-work-item"


def recorded_slugs(cwd: Path) -> set[str]:
    """Slugs of the reports published from the checkout `cwd` is in."""
    for folder in (cwd, *cwd.parents):
        if (folder / STATE_DIR).is_dir():
            break
    else:
        return set()
    slugs = set()
    for path in (folder / STATE_DIR).glob("pr-*.json"):
        try:
            slug = json.loads(path.read_text())["artifact"]["slug"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if isinstance(slug, str) and slug:
            slugs.add(slug)
    return slugs


def reason_to_ask(event: object) -> str | None:
    """Why the user should confirm this call; None when it is this session's report."""
    try:
        slug = event["tool_input"]["slug"]  # type: ignore[index]
        cwd = Path(event["cwd"])  # type: ignore[index]
    except (KeyError, TypeError):
        return "The delete call couldn't be read, so it wasn't matched to a review report."
    if not cwd.is_absolute():
        return "The session's folder couldn't be read, so no review report was looked up."
    if isinstance(slug, str) and slug in recorded_slugs(cwd):
        return None
    return f"This artifact isn't a review report published from {cwd}."


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        event = None
    reason = reason_to_ask(event)
    if reason:
        json.dump({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                          "permissionDecision": "ask",
                                          "permissionDecisionReason": reason}}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
