#!/usr/bin/python
"""Uninstall the formulae and casks a Brewfile lists. Taps stay: the user may have
other installs from them.

See CLAUDE.md "`changed_when` on uninstall tasks".
"""
from __future__ import annotations

from typing import Callable, Dict, List, Set, Tuple

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.brewfile import brew_runner, parse_brewfile

DOCUMENTATION = r"""
module: uninstall_brewfile_entries
short_description: Uninstall the formulae and casks a Brewfile lists.
options:
  brewfile:
    description: Path to the Brewfile on the target.
    type: path
    required: true
"""

RETURN = r"""
removed:
  description:
    - What this run uninstalled, as kind (formula or cask) and name.
    - Includes dependencies Homebrew removed because nothing needs them any more.
  type: list
  elements: dict
"""

Brew = Callable[..., Tuple[str, str]]


def installed(brew: Brew) -> Set[Tuple[str, str, str]]:
    """Every installed (kind, name, version); a cask's version is left empty."""
    found = set()
    for line in brew(["list", "--formula", "--versions"])[0].splitlines():
        name, *versions = line.split()
        found |= {("formula", name, version) for version in versions}
    # No --versions: for casks it loads each one's definition, which can fail.
    found |= {("cask", token, "") for token in brew(["list", "--cask", "-1"])[0].split()}
    return found


def uninstall_brewfile(text: str, brew: Brew) -> Tuple[List[Dict[str, str]], List[str]]:
    """Uninstall what `text` (a Brewfile) lists; return what was removed, and a
    warning for each kind with entries that are still installed.

    `brew` runs one brew command (argv without the `brew`) and returns its stdout and
    stderr, raising or exiting on failure unless called with `check=False`."""
    entries = parse_brewfile(text)
    wanted = {kind: [e.name for e in entries if e.kind == kind] for kind in ("formula", "cask")}
    if not any(wanted.values()):
        return [], []

    before = installed(brew)
    # Unchecked: an entry that isn't installed fails the command, after the rest are removed.
    output = {kind: brew(["uninstall", "--" + kind, "--ignore-dependencies"] + names, check=False)
              for kind, names in wanted.items() if names}
    after = installed(brew)
    still_installed = {(kind, name) for kind, name, _ in after}

    warnings = []
    for kind, (out, err) in output.items():
        left = [name for name in wanted[kind]
                if (kind, name.split("/")[-1].lower()) in still_installed]
        if left:
            warnings.append(f"{kind} still installed: {', '.join(left)}. "
                            f"brew uninstall said: {(err or out).strip()}")
    removed = sorted({(kind, name) for kind, name, _ in before - after})
    return [{"kind": kind, "name": name} for kind, name in removed], warnings


def main() -> None:
    module = AnsibleModule(argument_spec={"brewfile": {"type": "path", "required": True}})
    # A re-run after Homebrew is gone; running a missing `brew` would fail the module.
    if not module.get_bin_path("brew"):
        module.warn("brew is not on PATH, so nothing was uninstalled")
        module.exit_json(changed=False, removed=[])
    with open(module.params["brewfile"], encoding="utf-8") as f:
        removed, warnings = uninstall_brewfile(f.read(), brew_runner(module))
    for warning in warnings:
        module.warn(warning)
    module.exit_json(changed=bool(removed), removed=removed)


if __name__ == "__main__":
    main()
