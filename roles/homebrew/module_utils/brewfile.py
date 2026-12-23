"""Brewfile parsing and the `brew` runner the homebrew role's modules share."""
from __future__ import annotations

import re
from typing import Callable, List, NamedTuple, Optional, Tuple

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


def brew_runner(module) -> Callable[..., Tuple[str, str]]:
    """A function that runs one brew command (argv without the `brew`) through the
    AnsibleModule `module` and returns its stdout and stderr. A non-zero exit fails
    the module unless called with `check=False`."""
    def brew(args: List[str], check: bool = True) -> Tuple[str, str]:
        rc, out, err = module.run_command(["brew"] + args)
        if check and rc != 0:
            module.fail_json(msg="brew " + " ".join(args) + " failed", rc=rc, stdout=out, stderr=err)
        return out, err
    return brew
