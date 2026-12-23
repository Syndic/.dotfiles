"""roles/homebrew/library/uninstall_brewfile_entries.py against a fake `brew`.

See CLAUDE.md "`changed_when` on uninstall tasks".
"""
from typing import Dict, List, Tuple

import homebrew_modules
import pytest

uninstall = homebrew_modules.load_module("uninstall_brewfile_entries")


class FakeBrew:
    """`brew list` and `brew uninstall` over in-memory installs, as (rc, stdout, stderr).

    Like the real one, `uninstall` removes what it can, then fails if any name wasn't
    installed; `aliases` resolve, `stuck` names never go, and removing a key of
    `autoremoves` also removes the formula it maps to."""

    def __init__(self, formulae: Dict[str, List[str]] = None, casks: List[str] = (),
                 aliases: Dict[str, str] = None, stuck: List[str] = (),
                 autoremoves: Dict[str, str] = None, broken: bool = False) -> None:
        self.formulae = dict(formulae or {})
        self.casks = list(casks)
        self.aliases = aliases or {}
        self.stuck = stuck
        self.autoremoves = autoremoves or {}
        self.broken = broken
        self.calls: List[List[str]] = []

    def __call__(self, args: List[str]) -> Tuple[int, str, str]:
        self.calls.append(args)
        if self.broken:
            return 1, "", "boom"
        if args == ["list", "--formula", "--versions"]:
            return 0, "".join(f"{n} {' '.join(v)}\n" for n, v in self.formulae.items()), ""
        if args == ["list", "--cask", "-1"]:
            return 0, "".join(f"{c}\n" for c in self.casks), ""
        assert args[0] == "uninstall" and args[2] == "--ignore-dependencies"
        errors = []
        for entry in args[3:]:
            name = entry.split("/")[-1]
            name = self.aliases.get(name, name)
            if name in self.stuck:
                errors.append(f"Error: {name} is pinned")
            elif args[1] == "--formula" and name in self.formulae:
                self.formulae[name] = self.formulae[name][:-1]
                if not self.formulae[name]:
                    del self.formulae[name]
                self.formulae.pop(self.autoremoves.get(name), None)
            elif args[1] == "--cask" and name in self.casks:
                self.casks.remove(name)
            else:
                errors.append(f"Error: No such keg: {name}")
        return (1 if errors else 0), "", "\n".join(errors)

    def uninstalls(self) -> List[List[str]]:
        return [c for c in self.calls if c[0] == "uninstall"]


@pytest.fixture
def run(monkeypatch, capsys, tmp_path):
    """Runs the module's main() on a Brewfile's text; returns (exit code, result)."""
    # AnsibleModule.warn collects into process-wide state, so capture it per test instead.
    def run_module(text: str, brew: FakeBrew, **kwargs) -> Tuple[int, dict]:
        warnings: List[str] = []
        monkeypatch.setattr(
            homebrew_modules.AnsibleModule, "warn", lambda self, msg: warnings.append(msg))
        code, result = homebrew_modules.run_main(
            uninstall, text, brew, monkeypatch, capsys, tmp_path, **kwargs)
        return code, {**result, "warnings": warnings}
    return run_module


def test_uninstalls_formulae_and_casks_by_kind_and_leaves_the_rest(run):
    brew = FakeBrew({"jq": ["1.7"], "tool": ["2"], "mine": ["1"]}, casks=["app", "other"])
    code, out = run('tap "acme/tap"\nbrew "jq"\nbrew "acme/tap/tool"\ncask "app"\n', brew)
    assert code == 0
    assert brew.uninstalls() == [
        ["uninstall", "--formula", "--ignore-dependencies", "jq", "acme/tap/tool"],
        ["uninstall", "--cask", "--ignore-dependencies", "app"],
    ]
    assert brew.formulae == {"mine": ["1"]} and brew.casks == ["other"]
    assert out["changed"] is True
    assert out["removed"] == [
        {"kind": "cask", "name": "app"},
        {"kind": "formula", "name": "jq"},
        {"kind": "formula", "name": "tool"},
    ]
    assert out["warnings"] == []


def test_a_second_run_is_ok_and_warns_about_nothing(run):
    text = 'brew "jq"\ncask "app"\n'
    brew = FakeBrew({"jq": ["1.7"]}, casks=["app"])
    assert run(text, brew)[1]["changed"] is True
    code, out = run(text, brew)
    assert code == 0
    assert out["changed"] is False
    assert out["removed"] == [] and out["warnings"] == []


def test_an_entry_already_gone_does_not_hide_what_was_removed(run):
    code, out = run('brew "gone"\nbrew "jq"\n', FakeBrew({"jq": ["1.7"]}))
    assert code == 0
    assert out["changed"] is True
    assert out["removed"] == [{"kind": "formula", "name": "jq"}]
    assert out["warnings"] == []


def test_an_alias_is_removed_and_reported_by_its_real_name(run):
    _, out = run('brew "golang"\n', FakeBrew({"go": ["1.26"]}, aliases={"golang": "go"}))
    assert out["changed"] is True
    assert out["removed"] == [{"kind": "formula", "name": "go"}]


def test_a_dependency_homebrew_autoremoves_is_reported(run):
    brew = FakeBrew({"jq": ["1.7"], "oniguruma": ["6"]}, autoremoves={"jq": "oniguruma"})
    _, out = run('brew "jq"\n', brew)
    assert out["removed"] == [
        {"kind": "formula", "name": "jq"}, {"kind": "formula", "name": "oniguruma"}]


def test_an_entry_brew_would_not_remove_is_ok_with_a_warning(run):
    code, out = run('brew "acme/tap/jq"\n', FakeBrew({"jq": ["1.7"]}, stuck=["jq"]))
    assert code == 0
    assert out["changed"] is False
    [warning] = out["warnings"]
    assert "formula still installed: acme/tap/jq" in warning and "jq is pinned" in warning


def test_removing_one_of_several_versions_is_changed_with_a_warning(run):
    _, out = run('brew "jq"\n', FakeBrew({"jq": ["1.6", "1.7"]}))
    assert out["changed"] is True
    assert "formula still installed: jq" in out["warnings"][0]


def test_a_cask_does_not_match_a_formula_of_the_same_name(run):
    brew = FakeBrew({"docker": ["29"]})
    _, out = run('cask "docker"\n', brew)
    assert brew.formulae == {"docker": ["29"]}
    assert out["changed"] is False and out["warnings"] == []


@pytest.mark.parametrize("text", ["", "# only comments\n", 'tap "acme/tap"\n'])
def test_a_brewfile_with_nothing_to_uninstall_calls_no_brew(run, text):
    brew = FakeBrew({"jq": ["1.7"]})
    _, out = run(text, brew)
    assert out["changed"] is False
    assert brew.calls == []


def test_a_machine_without_brew_is_ok_with_a_warning(run):
    brew = FakeBrew()
    code, out = run('brew "jq"\n', brew, brew_found=False)
    assert code == 0
    assert out["changed"] is False and out["removed"] == []
    assert out["warnings"] == ["brew is not on PATH, so nothing was uninstalled"]
    assert brew.calls == []


def test_a_failing_brew_list_fails_the_module(run):
    code, out = run('brew "jq"\n', FakeBrew(broken=True))
    assert code == 1
    assert out["failed"] is True
    assert "brew list --formula --versions" in out["msg"] and out["stderr"] == "boom"
