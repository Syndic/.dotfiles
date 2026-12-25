"""Tests for .devcontainer/post_create.py. Its real commands run in devcontainer.yml's smoke
job; these cover their order, failure handling and the core.hooksPath decision."""
import subprocess
import threading
from pathlib import Path

import pytest
from devcontainer_files import post_create, post_create_commands


def test_installs_every_venv_python_before_the_builds() -> None:
    """One `uv python install --no-bin` fetches both venvs' interpreters before either build
    starts. See CLAUDE.md "Python 3.9 pin"."""
    commands = post_create_commands()
    installs = [i for i, argv in enumerate(commands) if argv[:3] == ["uv", "python", "install"]]
    builds = [i for i, argv in enumerate(commands) if argv[:2] in (["uv", "venv"], ["uv", "sync"])]
    assert len(installs) == 1 and len(builds) == 2, commands
    assert installs[0] < min(builds)

    tooling_python = (post_create.WORKSPACE / ".python-version").read_text().strip()
    assert commands[installs[0]][3:] == ["--no-bin", post_create.BASELINE_PYTHON, tooling_python]


def test_builds_the_venvs_in_parallel(monkeypatch: pytest.MonkeyPatch) -> None:
    both_running = threading.Barrier(2, timeout=10)
    for build in ("build_baseline_venv", "build_tooling_venv"):
        monkeypatch.setattr(post_create, build, both_running.wait)

    post_create_commands()  # BrokenBarrierError if one build waits for the other


@pytest.mark.parametrize("failing", ["build_baseline_venv", "build_tooling_venv"])
def test_a_failed_build_fails_the_hook(monkeypatch: pytest.MonkeyPatch, failing: str) -> None:
    def fail() -> None:
        raise subprocess.CalledProcessError(1, failing)

    monkeypatch.setattr(post_create, failing, fail)
    with pytest.raises(subprocess.CalledProcessError, match=failing):
        post_create_commands()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repo that no global or system git config reaches."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    path = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    (path / ".git" / "hooks").mkdir(exist_ok=True)
    return path


def _config(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "config", *args], cwd=repo, capture_output=True, text=True).stdout.strip()


@pytest.mark.parametrize("scope", ["--local", "--worktree"])
def test_hooks_path_naming_the_default_dir_through_a_symlink_is_unset(repo: Path, scope: str) -> None:
    if scope == "--worktree":
        _config(repo, "extensions.worktreeConfig", "true")
    alias = repo.parent / "alias"
    alias.symlink_to(repo / ".git")
    _config(repo, scope, "core.hooksPath", str(alias / "hooks"))

    post_create.unset_redundant_hooks_path(repo)

    assert _config(repo, "--get", "core.hooksPath") == ""


@pytest.mark.parametrize("exists", [True, False])
def test_custom_hooks_path_is_kept_with_a_warning(repo: Path, capsys: pytest.CaptureFixture, exists: bool) -> None:
    custom = repo / "my-hooks"
    if exists:
        custom.mkdir()
    _config(repo, "core.hooksPath", "my-hooks")

    post_create.unset_redundant_hooks_path(repo)

    assert _config(repo, "--get", "core.hooksPath") == "my-hooks"
    assert "leaving it alone" in capsys.readouterr().err


def test_unset_hooks_path_is_a_quiet_no_op(repo: Path, capsys: pytest.CaptureFixture) -> None:
    post_create.unset_redundant_hooks_path(repo)
    assert capsys.readouterr().err == ""
