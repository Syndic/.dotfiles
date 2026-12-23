"""initializeCommand: runs on the host before the container exists, on every `up`.

Presents host state in the shape the base image's plumbing consumes: reads into
.git-plumbing/, host-discovered paths as `.host-*` symlinks devcontainer.json binds.
Standard library only, since it runs on the host's own Python (README "Dev environment"
has the minimum version). See CLAUDE.md "Devcontainer host plumbing".
"""

import os
import shutil
import subprocess
from pathlib import Path

AGENT_SOCKET = Path("/run/host-services/ssh-auth.sock")


def zone_from_link(target: str) -> str:
    """/etc/localtime's symlink target -> IANA zone name, or empty if it isn't a zoneinfo link."""
    _, found, zone = target.rpartition("zoneinfo/")
    return zone if found else ""


def sanitize_zone(zone: str) -> str:
    """Empty for a traversal or absolute path: the container builds /usr/share/zoneinfo/<zone>
    from this."""
    return "" if zone.startswith("/") or ".." in zone else zone


def first_abs_path(listing: str) -> str:
    """First path of an `ssh -G` list value (the one ssh appends to), or empty unless absolute:
    a literal `~` would dangle the bind with a Docker error nowhere near the cause."""
    first = next(iter(listing.split()), "")
    return first if first.startswith("/") else ""


def signers_target(configured: str, fallback: Path) -> Path:
    """The configured allowed-signers file if readable, else the fallback, so the bind can't
    dangle."""
    return Path(configured) if configured and os.access(configured, os.R_OK) else fallback


def _query(*argv: str, cwd: Path | None = None) -> str:
    """The command's stdout, stripped; whatever it printed if it fails, empty if it isn't installed."""
    try:
        done = subprocess.run(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    except OSError:
        return ""
    return done.stdout.strip()


def _host_zone() -> str:
    """The host's IANA zone; empty keeps the container's default."""
    try:
        zone = zone_from_link(os.readlink("/etc/localtime"))
    except OSError:
        zone = ""
    timezone_file = Path("/etc/timezone")
    if not zone and os.access(timezone_file, os.R_OK):
        zone = "".join(timezone_file.read_text().split())
    return sanitize_zone(zone)


def _known_hosts() -> Path:
    """The file ssh appends to, so a host accepted in-container lands on the host."""
    settings = dict(line.partition(" ")[::2] for line in _query("ssh", "-G", "github.com").splitlines())
    return Path(first_abs_path(settings.get("userknownhostsfile", "")) or Path.home() / ".ssh" / "known_hosts")


def _link(link: Path, target: Path | str) -> None:
    link.unlink(missing_ok=True)
    link.symlink_to(target)


def present_host_state(workspace: Path) -> None:
    devcontainer = workspace / ".devcontainer"
    plumbing = devcontainer / ".git-plumbing"
    plumbing.mkdir(exist_ok=True)

    # Fail loud outside a git checkout; the container side is PLUMBING_REQUIRE_GIT_CHECKOUT=1.
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=workspace, check=True, stdout=subprocess.PIPE, text=True,
    ).stdout.strip()
    _link(devcontainer / ".host-git-common", common)
    (plumbing / "host-git-common-path").write_text(f"{common}\n")

    (plumbing / "host-timezone").write_text(f"{_host_zone()}\n")

    # Snapshot for the base image to install at postStart when the Dev Containers extension
    # hasn't already done so. Empty file if absent.
    gitconfig = Path.home() / ".gitconfig"
    snapshot = plumbing / "host-gitconfig"
    if os.access(gitconfig, os.R_OK):
        shutil.copy(gitconfig, snapshot)  # keeps the mode: the file can hold a token
    else:
        snapshot.write_text("")

    known_hosts = _known_hosts()
    # The mode applies only if we create the directory; an existing one keeps the user's.
    known_hosts.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The bind needs a real target; an empty one is what ssh would create on first use.
    known_hosts.touch()
    _link(devcontainer / ".host-known-hosts", known_hosts)

    fallback = plumbing / "empty-allowed-signers"
    configured = _query("git", "config", "--type=path", "--get", "gpg.ssh.allowedSignersFile", cwd=workspace)
    signers = signers_target(configured, fallback)
    if signers == fallback:
        fallback.touch()
    _link(devcontainer / ".host-allowed-signers", signers)


def ensure_agent_socket() -> None:
    """Placeholder for the ssh-agent socket bind where Docker Desktop doesn't intercept its
    path (CI runners, plain Docker on Linux). Without one the bind fails before the container
    starts; agent forwarding doesn't work there either way."""
    if AGENT_SOCKET.exists() or "Docker Desktop" in _query("docker", "info"):
        return
    subprocess.run(["sudo", "mkdir", "-p", str(AGENT_SOCKET.parent)], check=True)
    subprocess.run(["sudo", "touch", str(AGENT_SOCKET)], check=True)


if __name__ == "__main__":
    present_host_state(Path(__file__).resolve().parent.parent)
    ensure_agent_socket()
