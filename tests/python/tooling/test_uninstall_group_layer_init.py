"""Lock in the empty-group_sets safety guarantee on every uninstall role.

`lookup('vars', 'group_<set>_<thing>')` raises on missing names, so each
role's resolve-loop output (`<role>_group_layer`) must be initialized to
`[]` before the loop runs — otherwise an empty `group_sets` (zero loop
iterations) leaves the consuming task referencing an undefined variable.

PR #57 added the `Initialize <role>_group_layer` task on the install side
(roles/<role>/tasks/main.yml). The uninstall siblings need the same
guarantee."""

from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[3]


def _set_facts(task: dict) -> dict:
    return task.get("ansible.builtin.set_fact") or {}


def _assert_init_before_resolve(role: str, layer_var: str) -> None:
    path = REPO_ROOT / "roles" / role / "tasks" / "uninstall.yml"
    rel = path.relative_to(REPO_ROOT)
    tasks = yaml.safe_load(path.read_text())

    # The Initialize task: an unlooped set_fact of `<var>: []`.
    inits = [i for i, t in enumerate(tasks)
             if "loop" not in t and _set_facts(t).get(layer_var) == []]
    # The resolve loop: a set_fact of the same var, looping over group_sets.
    resolves = [i for i, t in enumerate(tasks)
                if layer_var in _set_facts(t) and t.get("loop") == "{{ group_sets }}"]

    assert inits, (
        f"{rel} is missing an Initialize task that sets {layer_var}: [] "
        f"before the resolve loop runs"
    )
    assert resolves, f"{rel} has no set_fact of {layer_var} looping over group_sets"
    assert inits[0] < resolves[0], (
        f"{rel} initializes {layer_var} in task {inits[0]}, after the resolve loop "
        f"(task {resolves[0]})"
    )


def test_apt_uninstall_initializes_group_layer() -> None:
    _assert_init_before_resolve("apt", "apt_group_layer")


def test_flatpak_uninstall_initializes_group_layer() -> None:
    _assert_init_before_resolve("flatpak", "flatpak_group_layer")


def test_homebrew_uninstall_initializes_group_brewfile_layer() -> None:
    _assert_init_before_resolve("homebrew", "homebrew_group_brewfile_layer")
