"""tools/changed_paths_gate.py: a required check's gate step, against real git history.
See CLAUDE.md "CI"."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[3] / "tools"
sys.path.insert(0, str(TOOLS))
from changed_paths_gate import main  # noqa: E402

ZERO = "0" * 40
PATTERNS = ["roles/", "*.py", "tests/e2e*", "tests/e2e*/**"]


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _commit(repo: Path, files: dict, message: str) -> str:
    for path, content in files.items():
        target = repo / path
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = T\n\temail = t@example.com\n[commit]\n\tgpgsign = false\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    files = {"README.md": "x\n", "roles/a/tasks/main.yml": "[]\n", "tests/lib/x.py": ""}
    _commit(repo, files, "base")
    monkeypatch.chdir(repo)
    return repo


def _environ(tmp_path: Path, event_name: str, event: dict) -> dict:
    """What Actions sets for a run of `event_name`, with an empty $GITHUB_OUTPUT."""
    event_file = tmp_path / "event.json"
    event_file.write_text(json.dumps(event))
    output = tmp_path / "github_output"
    output.write_text("")
    return {"GITHUB_EVENT_NAME": event_name, "GITHUB_EVENT_PATH": str(event_file),
            "GITHUB_OUTPUT": str(output)}


def _run(repo: Path, tmp_path: Path, event_name: str, event: dict, capsys) -> tuple[int, str, str]:
    environ = _environ(tmp_path, event_name, event)
    code = main(["--output", "run", *PATTERNS], environ)
    return code, Path(environ["GITHUB_OUTPUT"]).read_text(), capsys.readouterr().out


def _pr(base: str) -> dict:
    return {"pull_request": {"base": {"sha": base}}}


@pytest.mark.parametrize(("files", "expected"), [
    pytest.param({"roles/a/tasks/main.yml": "- debug:\n"}, "true", id="directory-pattern"),
    pytest.param({"phase2.py": ""}, "true", id="root-glob"),
    pytest.param({"tests/e2e-linux.sh": ""}, "true", id="prefix-glob"),
    pytest.param({"tests/e2e/run.py": ""}, "true", id="prefix-glob-directory"),
    pytest.param({"roles/a/tasks/main.yml": None}, "true", id="deletion"),
    pytest.param({"README.md": "y\n"}, "false", id="no-match"),
    pytest.param({"tests/lib/y.py": ""}, "false", id="root-glob-stops-at-slash"),
])
def test_pull_request_diffs_against_the_base(repo, tmp_path, capsys, files, expected) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, files, "change")
    code, output, out = _run(repo, tmp_path, "pull_request", _pr(base), capsys)
    assert (code, output) == (0, f"run={expected}\n")
    assert f"run={expected}" in out
    for path in files if expected == "true" else ():
        assert f"  {path}" in out


def test_rename_out_of_a_pattern_matches(repo, tmp_path, capsys) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    _git(repo, "mv", "roles/a/tasks/main.yml", "elsewhere.yml")
    _git(repo, "commit", "-q", "-m", "move")
    assert _run(repo, tmp_path, "pull_request", _pr(base), capsys)[:2] == (0, "run=true\n")


def test_diff_is_from_the_merge_base(repo, tmp_path, capsys) -> None:
    """A change on the base branch after the PR forked isn't the PR's."""
    fork = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "-b", "pr")
    _commit(repo, {"README.md": "pr\n"}, "pr change")
    _git(repo, "checkout", "-q", "-")
    base = _commit(repo, {"phase2.py": ""}, "base moves on")
    _git(repo, "checkout", "-q", "pr")
    assert fork != base
    assert _run(repo, tmp_path, "pull_request", _pr(base), capsys)[:2] == (0, "run=false\n")


@pytest.mark.parametrize(("files", "expected"), [
    pytest.param({"phase2.py": ""}, "true", id="match"),
    pytest.param({"README.md": "y\n"}, "false", id="no-match"),
])
def test_push_diffs_against_the_commit_before(repo, tmp_path, capsys, files, expected) -> None:
    before = _git(repo, "rev-parse", "HEAD")
    _commit(repo, files, "change")
    event = {"before": before}
    assert _run(repo, tmp_path, "push", event, capsys)[:2] == (0, f"run={expected}\n")


@pytest.mark.parametrize(("event_name", "event"), [
    pytest.param("push", {"before": ZERO}, id="new-branch-push"),
    pytest.param("pull_request", _pr(ZERO), id="zero-base"),
    pytest.param("workflow_dispatch", {"inputs": {}}, id="manual-run"),
])
def test_no_base_does_the_work(repo, tmp_path, capsys, event_name, event) -> None:
    _commit(repo, {"README.md": "y\n"}, "unmatched change")
    code, output, out = _run(repo, tmp_path, event_name, event, capsys)
    assert (code, output) == (0, "run=true\n")
    assert "no base to diff against" in out


def test_unfetched_base_fails_rather_than_skipping(repo, tmp_path, capsys) -> None:
    environ = _environ(tmp_path, "pull_request", _pr("1" * 40))
    del environ["GITHUB_OUTPUT"]
    assert main(["--output", "run", *PATTERNS], environ) == 1
    captured = capsys.readouterr()
    assert "git diff against" in captured.err and "run=" not in captured.out


def test_without_github_output_it_only_prints(repo, tmp_path, capsys) -> None:
    environ = _environ(tmp_path, "workflow_dispatch", {})
    del environ["GITHUB_OUTPUT"]
    assert main(["--output", "run", "roles/"], environ) == 0
    assert capsys.readouterr().out.endswith("run=true\n")


def test_runs_as_a_script_in_the_checkout(repo, tmp_path) -> None:
    """The workflow calls it by path with the runner's python3 from the checkout's root."""
    base = _git(repo, "rev-parse", "HEAD")
    _commit(repo, {"phase2.py": ""}, "change")
    environ = _environ(tmp_path, "pull_request", _pr(base))
    result = subprocess.run(
        [sys.executable, str(TOOLS / "changed_paths_gate.py"), "--output", "run", *PATTERNS],
        cwd=repo, capture_output=True, text=True, env={**os.environ, **environ},
    )
    assert result.returncode == 0, result.stderr
    assert Path(environ["GITHUB_OUTPUT"]).read_text() == "run=true\n"
