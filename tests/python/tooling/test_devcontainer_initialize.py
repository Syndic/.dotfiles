"""Tests for .devcontainer/initialize.sh. See CLAUDE.md "Devcontainer host plumbing"."""
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from devcontainer_files import DEVCONTAINER, devcontainer_config

SCRIPT = DEVCONTAINER / "initialize.sh"
# Every command the script needs. `ssh` and `docker` are optional, and there's no `python3`.
REQUIRED_TOOLS = ("bash", "cp", "dirname", "git", "ln", "mkdir", "readlink", "rm", "sed", "touch", "tr")


def _call(*call: str, env: dict[str, str] | None = None) -> str:
    """Source the script, which stops before it touches the host, and call one of its functions."""
    argv = ["bash", "-c", 'source "$1"; shift; "$@"', "_", str(SCRIPT), *call]
    return subprocess.run(argv, env=env, check=True, stdout=subprocess.PIPE, text=True).stdout


@pytest.mark.parametrize(("target", "zone"), [
    ("/var/db/timezone/zoneinfo/America/Los_Angeles", "America/Los_Angeles"),
    ("/usr/share/zoneinfo/Etc/UTC", "Etc/UTC"),
    ("/etc/somewhere-else", ""),
])
def test_zone_comes_from_a_zoneinfo_symlink_target(target: str, zone: str) -> None:
    assert _call("initialize_zone_from_link", target) == zone


@pytest.mark.parametrize(("zone", "sanitized"), [
    ("/etc/passwd", ""),
    ("../../etc/passwd", ""),
    ("Europe/Berlin", "Europe/Berlin"),
])
def test_absolute_and_traversing_zones_are_rejected(zone: str, sanitized: str) -> None:
    assert _call("initialize_sanitize_zone", zone) == sanitized


@pytest.mark.parametrize(("listing", "path"), [
    ("/home/u/.ssh/known_hosts /home/u/.ssh/known_hosts2", "/home/u/.ssh/known_hosts"),
    ("~/.ssh/known_hosts /etc/x", ""),
    ("", ""),
])
def test_known_hosts_is_the_first_entry_when_absolute(listing: str, path: str) -> None:
    assert _call("initialize_first_abs_path", listing) == path


def test_allowed_signers_is_the_configured_file_only_when_readable(tmp_path: Path) -> None:
    signers, fallback = tmp_path / "signers", tmp_path / "fallback"
    signers.touch()
    assert _call("initialize_signers_target", str(signers), str(fallback)) == str(signers)
    assert _call("initialize_signers_target", "", str(fallback)) == str(fallback)
    assert _call("initialize_signers_target", str(tmp_path / "absent"), str(fallback)) == str(fallback)


class Host:
    """A workspace that isn't a git checkout yet, an empty home, and a PATH holding only
    REQUIRED_TOOLS and whatever `stub` adds."""

    def __init__(self, root: Path) -> None:
        self.workspace, self.home, self._bin = root / "ws", root / "home", root / "bin"
        self.devcontainer = self.workspace / ".devcontainer"
        self.plumbing = self.devcontainer / ".git-plumbing"
        self._log = root / "calls"
        for directory in (self.devcontainer, self.home, self._bin):
            directory.mkdir(parents=True)
        shutil.copy(SCRIPT, self.devcontainer)
        for tool in REQUIRED_TOOLS:
            found = shutil.which(tool)
            assert found is not None, tool
            (self._bin / tool).symlink_to(found)
        self.env = {"PATH": str(self._bin), "HOME": str(self.home), "GIT_CONFIG_NOSYSTEM": "1"}

    def stub(self, tool: str, prints: str = "") -> None:
        """Put a `tool` on PATH, in place of any real one, that records its call and prints `prints`."""
        stub = self._bin / tool
        stub.unlink(missing_ok=True)  # writing through the link would overwrite the real tool
        stub.write_text(
            f'#!/bin/sh\necho "{tool} $*" >>{shlex.quote(str(self._log))}\necho {shlex.quote(prints)}\n'
        )
        stub.chmod(0o755)

    def calls(self) -> list[str]:
        return self._log.read_text().splitlines() if self._log.exists() else []

    def git_init(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.workspace)], check=True)

    def initialize(self) -> None:
        """Run the hook as the devcontainer CLI does."""
        subprocess.run(
            devcontainer_config()["initializeCommand"], cwd=self.workspace, env=self.env,
            check=True, stderr=subprocess.PIPE, text=True,
        )


@pytest.fixture
def host(tmp_path: Path) -> Host:
    host = Host(tmp_path)
    host.stub("docker", "Operating System: Docker Desktop")  # so a full run never needs sudo
    return host


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_presents_a_bare_host_with_fallbacks_and_reruns_cleanly(host: Host) -> None:
    """A bare host has no `ssh`, so this also covers falling back without it."""
    host.git_init()

    for _ in range(2):  # it runs on every `up`
        host.initialize()

    common = host.devcontainer / ".host-git-common"
    assert common.readlink().samefile(host.workspace / ".git")
    assert (host.plumbing / "host-git-common-path").read_text() == f"{common.readlink()}\n"
    assert (host.plumbing / "host-gitconfig").read_text() == ""
    assert (host.devcontainer / ".host-known-hosts").readlink() == host.home / ".ssh/known_hosts"
    assert (host.home / ".ssh/known_hosts").read_text() == ""
    assert _mode(host.home / ".ssh") == 0o700
    signers = host.devcontainer / ".host-allowed-signers"
    assert signers.readlink() == host.plumbing / "empty-allowed-signers"
    assert signers.read_text() == ""


def test_replaces_a_link_to_another_git_dir(host: Host, tmp_path: Path) -> None:
    """Following the old link instead would write a link inside the directory it points to."""
    host.git_init()
    other = tmp_path / "other"
    other.mkdir()
    link = host.devcontainer / ".host-git-common"
    link.symlink_to(other)

    host.initialize()

    assert link.readlink().samefile(host.workspace / ".git")
    assert list(other.iterdir()) == []


@pytest.mark.parametrize(("localtime", "zone"), [
    ("/usr/share/zoneinfo/Europe/Berlin", "Europe/Berlin"),
    ("/usr/share/zoneinfo/../../etc/passwd", ""),
])
def test_presents_the_sanitized_host_timezone(host: Host, localtime: str, zone: str) -> None:
    host.git_init()
    host.stub("readlink", localtime)

    host.initialize()

    assert (host.plumbing / "host-timezone").read_text() == f"{zone}\n"


def test_presents_the_files_the_host_configures(host: Host, tmp_path: Path) -> None:
    host.git_init()
    ssh_dir = tmp_path / "ssh"
    ssh_dir.mkdir(mode=0o755)
    known_hosts, signers = ssh_dir / "hosts", ssh_dir / "signers"
    known_hosts.write_text("github.com key\n")
    signers.write_text("me key\n")
    gitconfig = f'[gpg "ssh"]\n\tallowedSignersFile = {signers}\n'
    (host.home / ".gitconfig").write_text(gitconfig)
    host.stub("ssh", f"user git\nuserknownhostsfile {known_hosts} {ssh_dir}/hosts2\nport 22")

    host.initialize()

    assert (host.plumbing / "host-gitconfig").read_text() == gitconfig
    assert (host.devcontainer / ".host-known-hosts").readlink() == known_hosts
    assert known_hosts.read_text() == "github.com key\n"
    assert _mode(ssh_dir) == 0o755, "an existing directory keeps its mode"
    assert (host.devcontainer / ".host-allowed-signers").readlink() == signers


@pytest.mark.parametrize("mode", [0o600, 0o400])
@pytest.mark.parametrize("existing_snapshot", [False, True])
def test_gitconfig_snapshot_always_has_the_source_mode(host: Host, mode: int, existing_snapshot: bool) -> None:
    """Also over an existing snapshot with a wider mode, and on a re-run over a read-only one."""
    host.git_init()
    (host.home / ".gitconfig").write_text("[user]\n")
    (host.home / ".gitconfig").chmod(mode)
    snapshot = host.plumbing / "host-gitconfig"
    if existing_snapshot:
        snapshot.parent.mkdir()
        snapshot.write_text("old\n")
        snapshot.chmod(0o644)

    for _ in range(2):
        host.initialize()

        assert snapshot.read_text() == "[user]\n"
        assert _mode(snapshot) == mode


def test_a_workspace_that_is_not_a_git_checkout_fails(host: Host) -> None:
    with pytest.raises(subprocess.CalledProcessError) as failure:
        host.initialize()
    assert "not a git repository" in failure.value.stderr


@pytest.mark.parametrize(("docker_info", "socket_exists", "creates"), [
    ("Operating System: Docker Desktop", False, False),
    ("Operating System: Ubuntu", True, False),
    ("Operating System: Ubuntu", False, True),
    ("", False, True),
    (None, False, True),  # docker isn't installed
])
def test_agent_socket_placeholder_only_where_nothing_provides_one(
    tmp_path: Path, docker_info: str | None, socket_exists: bool, creates: bool
) -> None:
    host = Host(tmp_path)
    host.stub("sudo")
    if docker_info is not None:
        host.stub("docker", docker_info)
    socket = tmp_path / "run" / "agent.sock"
    if socket_exists:
        socket.parent.mkdir()
        socket.touch()

    _call("initialize_ensure_agent_socket", str(socket), env=host.env)

    calls = host.calls()
    assert ("docker info" in calls) == (docker_info is not None and not socket_exists)
    assert [c for c in calls if c != "docker info"] == (
        [f"sudo mkdir -p {socket.parent}", f"sudo touch {socket}"] if creates else []
    )
