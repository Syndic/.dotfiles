#!/usr/bin/python
"""Uninstall the formulae and casks a Brewfile lists. Taps stay: the user may have
other installs from them.

See CLAUDE.md "`changed_when` on uninstall tasks".
"""
from __future__ import annotations

from typing import Callable, Dict, List, Set, Tuple

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.brewfile import parse_brewfile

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
    wanted = {kind: [e.name for e in parse_brewfile(text) if e.kind == kind]
              for kind in ("formula", "cask")}
    if not any(wanted.values()):
        return [], []

    before = installed(brew)
    # Unchecked: an entry that isn't installed fails the command, after the rest are removed.
    output = {kind: brew(["uninstall", "--" + kind, "--ignore-dependencies"] + names, check=False)
              for kind, names in wanted.items() if names}
    after = installed(brew)

    warnings = []
    for kind, (out, err) in output.items():
        left = [name for name in wanted[kind]
                if any((kind, name.split("/")[-1].lower()) == item[:2] for item in after)]
        if left:
            warnings.append(f"{kind} still installed: {', '.join(left)}. "
                            f"brew uninstall said: {(err or out).strip()}")
    removed = sorted({item[:2] for item in before - after})
    return [{"kind": kind, "name": name} for kind, name in removed], warnings


def main() -> None:
    module = AnsibleModule(argument_spec={"brewfile": {"type": "path", "required": True}})

    def brew(args: List[str], check: bool = True) -> Tuple[str, str]:
        rc, out, err = module.run_command(["brew"] + args)
        if check and rc != 0:
            module.fail_json(msg="brew " + " ".join(args) + " failed", rc=rc, stdout=out, stderr=err)
        return out, err

    with open(module.params["brewfile"], encoding="utf-8") as f:
        removed, warnings = uninstall_brewfile(f.read(), brew)
    for warning in warnings:
        module.warn(warning)
    module.exit_json(changed=bool(removed), removed=removed)


if __name__ == "__main__":
    main()
