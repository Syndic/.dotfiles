"""Tests for scripts/report_delete_guard.py.

The hook's contract is its stdin and stdout, so most tests run it as a process."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "report_delete_guard.py"
SLUG = "1f5b95af-febf-4b85-afc2-846caf3684a9"


def state(checkout: Path, number: int, content: object) -> None:
    folder = checkout / ".implement-work-item"
    folder.mkdir(exist_ok=True)
    text = content if isinstance(content, str) else json.dumps(content)
    (folder / f"pr-{number}.json").write_text(text)


def run_hook(stdin: str) -> str:
    proc = subprocess.run([sys.executable, str(SCRIPT)], input=stdin, capture_output=True,
                          text=True, check=True)
    return proc.stdout


def hook(cwd: object, slug: object = SLUG) -> str:
    return run_hook(json.dumps({"tool_name": "mcp__claude-artifacts__delete_artifact",
                                "cwd": str(cwd) if isinstance(cwd, Path) else cwd,
                                "tool_input": {"slug": slug, "artifact_title": "r#7 — What changed"}}))


def assert_asks(stdout: str) -> None:
    answer = json.loads(stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "ask"
    assert answer["permissionDecisionReason"]


def test_this_sessions_report_passes_in_silence(tmp_path: Path) -> None:
    """No output leaves the decision to the skill's `allowed-tools` grant."""
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    assert hook(tmp_path) == ""


def test_the_checkout_is_found_from_a_folder_inside_it(tmp_path: Path) -> None:
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    inner = tmp_path / "a" / "b"
    inner.mkdir(parents=True)
    assert hook(inner) == ""


def test_any_of_the_checkouts_reports_passes(tmp_path: Path) -> None:
    state(tmp_path, 7, {"artifact": {"slug": "another", "version": "v1"}})
    state(tmp_path, 8, {"artifact": {"slug": SLUG, "version": "v1"}})
    assert hook(tmp_path) == ""


def test_another_artifact_asks(tmp_path: Path) -> None:
    state(tmp_path, 7, {"artifact": {"slug": "another", "version": "v1"}})
    assert_asks(hook(tmp_path))


def test_a_checkout_with_no_report_asks(tmp_path: Path) -> None:
    assert_asks(hook(tmp_path))


def test_a_report_that_was_never_published_asks(tmp_path: Path) -> None:
    state(tmp_path, 7, {"pr": 7})
    assert_asks(hook(tmp_path))


@pytest.mark.parametrize("content", ["not json", [], {"artifact": None}, {"artifact": {"slug": 3}},
                                     {"artifact": {"slug": ""}}])
def test_an_unreadable_state_file_asks(tmp_path: Path, content: object) -> None:
    state(tmp_path, 7, content)
    assert_asks(hook(tmp_path))


def test_one_unreadable_state_file_does_not_hide_another(tmp_path: Path) -> None:
    state(tmp_path, 6, "not json")
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    assert hook(tmp_path) == ""


def test_a_nearer_state_folder_wins_over_one_above_it(tmp_path: Path) -> None:
    """A checkout nested in another one's folder doesn't borrow that one's reports."""
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    inner = tmp_path / "inner"
    inner.mkdir()
    state(inner, 8, {"artifact": {"slug": "another", "version": "v1"}})
    assert_asks(hook(inner))


@pytest.mark.parametrize("slug", [None, ["x"], {"a": 1}, ""])
def test_a_slug_that_is_not_a_name_asks(tmp_path: Path, slug: object) -> None:
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    assert_asks(hook(tmp_path, slug=slug))


def test_a_relative_folder_asks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A relative `cwd` would resolve against the hook's own directory, not the session's."""
    state(tmp_path, 7, {"artifact": {"slug": SLUG, "version": "v1"}})
    monkeypatch.chdir(tmp_path)
    assert_asks(hook("."))


@pytest.mark.parametrize("stdin", ["", "not json", "[]", "null", "{}", '{"tool_input": {}}',
                                   '{"tool_input": {"slug": "x"}}', '{"cwd": 3, "tool_input": {"slug": "x"}}'])
def test_a_call_that_cannot_be_read_asks(stdin: str) -> None:
    assert_asks(run_hook(stdin))
