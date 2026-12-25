"""Tests for .devcontainer/initialize.py. See CLAUDE.md "Devcontainer host plumbing"."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".devcontainer"))
import initialize  # noqa: E402


@pytest.mark.parametrize(("target", "zone"), [
    ("/var/db/timezone/zoneinfo/America/Los_Angeles", "America/Los_Angeles"),
    ("/usr/share/zoneinfo/Etc/UTC", "Etc/UTC"),
    ("/etc/somewhere-else", ""),
])
def test_zone_comes_from_a_zoneinfo_symlink_target(target: str, zone: str) -> None:
    assert initialize.zone_from_link(target) == zone


@pytest.mark.parametrize(("zone", "sanitized"), [
    ("/etc/passwd", ""),
    ("../../etc/passwd", ""),
    ("Europe/Berlin", "Europe/Berlin"),
])
def test_absolute_and_traversing_zones_are_rejected(zone: str, sanitized: str) -> None:
    assert initialize.sanitize_zone(zone) == sanitized


@pytest.mark.parametrize(("listing", "path"), [
    ("/home/u/.ssh/known_hosts /home/u/.ssh/known_hosts2", "/home/u/.ssh/known_hosts"),
    ("~/.ssh/known_hosts /etc/x", ""),
    ("", ""),
])
def test_known_hosts_is_the_first_entry_when_absolute(listing: str, path: str) -> None:
    assert initialize.first_abs_path(listing) == path


def test_allowed_signers_is_the_configured_file_only_when_readable(tmp_path: Path) -> None:
    signers, fallback = tmp_path / "signers", tmp_path / "fallback"
    signers.touch()
    assert initialize.signers_target(str(signers), fallback) == signers
    assert initialize.signers_target("", fallback) == fallback
    assert initialize.signers_target(str(tmp_path / "absent"), fallback) == fallback


def test_query_is_empty_when_the_tool_is_not_installed() -> None:
    assert initialize._query("no-such-tool-anywhere") == ""


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, dict[str, str]]:
    """(workspace, home, answers): a workspace that isn't a git checkout yet, an empty home, and
    what `ssh`, `git config` and `docker` print, by command name."""
    workspace, home = tmp_path / "ws", tmp_path / "home"
    (workspace / ".devcontainer").mkdir(parents=True)
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    answers: dict[str, str] = {}
    monkeypatch.setattr(initialize, "_query", lambda *argv, cwd=None: answers.get(argv[0], ""))
    return workspace, home, answers


def _git_init(workspace: Path) -> None:
    subprocess.run(["git", "init", "-q", str(workspace)], check=True)


def test_presents_a_bare_host_with_fallbacks_and_reruns_cleanly(host) -> None:
    workspace, home, _ = host
    _git_init(workspace)
    devcontainer = workspace / ".devcontainer"

    for _ in range(2):  # it runs on every `up`
        initialize.present_host_state(workspace)

    common = devcontainer / ".host-git-common"
    assert common.readlink().samefile(workspace / ".git")
    assert (devcontainer / ".git-plumbing/host-git-common-path").read_text() == f"{common.readlink()}\n"
    assert (devcontainer / ".git-plumbing/host-timezone").read_text().endswith("\n")
    assert (devcontainer / ".git-plumbing/host-gitconfig").read_text() == ""
    assert (devcontainer / ".host-known-hosts").readlink() == home / ".ssh/known_hosts"
    assert (home / ".ssh/known_hosts").read_text() == ""
    assert (home / ".ssh").stat().st_mode & 0o777 == 0o700
    signers = devcontainer / ".host-allowed-signers"
    assert signers.readlink() == devcontainer / ".git-plumbing/empty-allowed-signers"
    assert signers.read_text() == ""


def test_presents_the_files_the_host_configures(host, tmp_path: Path) -> None:
    workspace, home, answers = host
    _git_init(workspace)
    (home / ".gitconfig").write_text("[user]\n")
    (home / ".gitconfig").chmod(0o600)
    ssh_dir = tmp_path / "ssh"
    ssh_dir.mkdir(mode=0o755)
    known_hosts, signers = ssh_dir / "hosts", ssh_dir / "signers"
    known_hosts.write_text("github.com key\n")
    signers.write_text("me key\n")
    answers["ssh"] = f"user git\nuserknownhostsfile {known_hosts} {ssh_dir}/hosts2\nport 22"
    answers["git"] = str(signers)

    initialize.present_host_state(workspace)

    devcontainer = workspace / ".devcontainer"
    snapshot = devcontainer / ".git-plumbing/host-gitconfig"
    assert snapshot.read_text() == "[user]\n"
    assert snapshot.stat().st_mode & 0o777 == 0o600, "a private gitconfig stays private"
    assert (devcontainer / ".host-known-hosts").readlink() == known_hosts
    assert known_hosts.read_text() == "github.com key\n"
    assert ssh_dir.stat().st_mode & 0o777 == 0o755, "an existing directory keeps its mode"
    assert (devcontainer / ".host-allowed-signers").readlink() == signers


def test_a_workspace_that_is_not_a_git_checkout_fails(host) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        initialize.present_host_state(host[0])


@pytest.mark.parametrize(("docker_info", "socket_exists", "creates"), [
    ("Operating System: Docker Desktop", False, False),
    ("Operating System: Ubuntu", True, False),
    ("Operating System: Ubuntu", False, True),
    ("", False, True),
])
def test_agent_socket_placeholder_only_where_nothing_provides_one(
    host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, docker_info: str, socket_exists: bool, creates: bool
) -> None:
    host[2]["docker"] = docker_info
    socket = tmp_path / "run" / "agent.sock"
    if socket_exists:
        socket.parent.mkdir()
        socket.touch()
    monkeypatch.setattr(initialize, "AGENT_SOCKET", socket)
    ran = []
    monkeypatch.setattr(initialize.subprocess, "run", lambda argv, check: ran.append(argv))

    initialize.ensure_agent_socket()

    expected = [["sudo", "mkdir", "-p", str(socket.parent)], ["sudo", "touch", str(socket)]]
    assert ran == (expected if creates else [])
