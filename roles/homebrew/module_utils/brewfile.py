"""Brewfile parsing shared by the homebrew role's modules."""
from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

ENTRY_LINE = re.compile(
    r'^\s*(?P<directive>tap|brew|cask)\s+"(?P<name>[^"]+)"(?:\s*,\s*"(?P<remote>[^"]+)")?')
# Named as `brew`'s own flags (`--formula`, `--cask`) name them.
KINDS = {"tap": "tap", "brew": "formula", "cask": "cask"}


class Entry(NamedTuple):
    kind: str  # "tap", "formula" or "cask"
    name: str
    remote: Optional[str] = None  # a tap's URL, when the Brewfile gives one


def parse_brewfile(text: str) -> List[Entry]:
    """The `tap`, `brew` and `cask` lines of a Brewfile, in order; other lines are skipped."""
    matches = (ENTRY_LINE.match(line) for line in text.splitlines())
    return [Entry(KINDS[m["directive"]], m["name"], m["remote"]) for m in matches if m]
