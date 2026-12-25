"""Structural checks on the in-repo unnatural-designs-agent-tools Claude Code plugin.

The claude_code role registers unnatural-designs-agent-tools/ as a `directory` marketplace and
enables every plugin its marketplace.json lists, so a malformed manifest or a
skill without frontmatter breaks loading on every host. `claude plugin
validate` isn't available in CI; these checks cover the rules it would."""

import json
import re
from pathlib import Path

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[3]
PLUGIN_ROOT = REPO_ROOT / "unnatural-designs-agent-tools"
SKILL_DIRS = sorted(p for p in (PLUGIN_ROOT / "skills").iterdir() if p.is_dir())


def _load(name: str) -> dict:
    return json.loads((PLUGIN_ROOT / ".claude-plugin" / name).read_text())


def _frontmatter(path: Path) -> dict:
    """A SKILL.md's frontmatter block, parsed as YAML: a block that isn't valid YAML fails."""
    lines = path.read_text().splitlines()
    assert lines and lines[0] == "---", f"{path} has no frontmatter"
    end = lines.index("---", 1)
    meta = yaml.safe_load("\n".join(lines[1:end]))
    assert isinstance(meta, dict), f"{path} frontmatter is not a mapping"
    return meta


def test_every_marketplace_entry_is_a_relative_path_plugin_inside_the_folder() -> None:
    """Relative-path entries load in place from a directory marketplace; any other
    source type would be copied to the plugin cache and stop tracking the checkout."""
    for entry in _load("marketplace.json")["plugins"]:
        assert entry["source"].startswith("./"), entry
        manifest = PLUGIN_ROOT / entry["source"] / ".claude-plugin" / "plugin.json"
        assert manifest.is_file(), entry


def test_marketplace_entry_names_match_manifest_names() -> None:
    """Claude Code keys enabledPlugins by entry name but prefixes skills with the
    manifest name; the two must agree or `/<plugin>:<skill>` won't resolve."""
    for entry in _load("marketplace.json")["plugins"]:
        manifest = PLUGIN_ROOT / entry["source"] / ".claude-plugin" / "plugin.json"
        assert json.loads(manifest.read_text())["name"] == entry["name"]


def test_role_default_points_at_a_marketplace_in_this_repo() -> None:
    defaults_path = REPO_ROOT / "roles" / "claude_code" / "defaults" / "main.yml"
    marketplace_dir = yaml.safe_load(defaults_path.read_text())["claude_code_marketplace_dir"]
    # The value is a Jinja string, so the path under playbook_dir is matched as text.
    match = re.fullmatch(r"\{\{\s*playbook_dir\s*\}\}/(\S+)", marketplace_dir)
    assert match, "claude_code_marketplace_dir should be relative to playbook_dir"
    assert (REPO_ROOT / match.group(1) / ".claude-plugin" / "marketplace.json").is_file()


def test_plugin_has_skills() -> None:
    assert SKILL_DIRS


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda p: p.name)
def test_skill_frontmatter_names_its_directory(skill_dir: Path) -> None:
    meta = _frontmatter(skill_dir / "SKILL.md")
    assert meta.get("name") == skill_dir.name
    assert meta.get("description")


DELETE_ARTIFACT = "mcp__claude-artifacts__delete_artifact"


def _allowed_tools(meta: dict) -> list[str]:
    """`allowed-tools` as a list: Claude Code takes a YAML list, or a string split on commas."""
    value = meta.get("allowed-tools", [])
    return value if isinstance(value, list) else [rule.strip() for rule in value.split(",")]


def _guard_commands(meta: dict) -> list[str]:
    """Commands of the PreToolUse hooks whose matcher is exactly `delete_artifact`."""
    entries = (meta.get("hooks") or {}).get("PreToolUse", [])
    return [hook["command"] for entry in entries if entry.get("matcher") == DELETE_ARTIFACT
            for hook in entry["hooks"] if hook.get("type") == "command"]


@pytest.mark.parametrize("skill_dir", SKILL_DIRS, ids=lambda p: p.name)
def test_wrap_up_never_pre_approves_a_delete_without_the_guard(skill_dir: Path) -> None:
    """`delete_artifact` is permanent, and `allowed-tools` would pre-approve it for every
    artifact; only the guard hook narrows that to the session's own review report. A
    guard that can't run has to block (exit 2), or the grant would stand unchecked."""
    meta = _frontmatter(skill_dir / "SKILL.md")
    commands = _guard_commands(meta)
    if skill_dir.name == "wrap-up":
        assert len(commands) == 1
    if any("delete_artifact" in rule or rule.startswith("mcp__claude-artifacts")
           for rule in _allowed_tools(meta)):
        assert skill_dir.name == "wrap-up"
        assert commands
    for command in commands:
        script = re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/(scripts/\S+\.py)"', command)
        assert script and (PLUGIN_ROOT / script.group(1)).is_file(), command
        assert re.search(r"\|\| \{ .*exit 2; \}$", command), command
