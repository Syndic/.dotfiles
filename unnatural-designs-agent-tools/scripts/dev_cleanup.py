#!/usr/bin/env python3
"""Inventory and reap the cruft archived Claude Code sessions leave behind.

`inventory` prints a JSON report of every candidate, each tagged with a tier:
`auto` (safe without asking), `confirm` (ask first), or `report` (shown, never
acted on). `apply --ids` recomputes the inventory and acts only on the named
ids that are still present and actionable; see the plugin README ("dev-cleanup
design") for what an id pins. `--folder` limits either command to one checkout that
is still in use. Standard library only, because it runs on the host.
"""
import argparse
import calendar
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

AUTO, CONFIRM, REPORT = "auto", "confirm", "report"
ACTIONABLE = (AUTO, CONFIRM)
STOPPED = ("exited", "created", "dead")
# apply executes in this order: a worktree must be gone before its branch,
# a container before its image.
KIND_ORDER = ["worktree-stale", "container", "worktree", "branch", "image", "volume"]

DEFAULT_CONFIG: dict[str, object] = {
    "worktree_roots": ["~/Work/worktrees"],
    "extra_roots": [],
    "extra_repos": [],
    "codex_worktrees": "~/.codex/worktrees",
    "claude_projects": "~/.claude/projects",
    "host_caches": ["~/.cache/bazel", "~/go/pkg/mod", "~/.cache/uv"],
    "docker_raw": "~/Library/Containers/com.docker.docker/Data/vms/0/data/Docker.raw",
    "base_image_pattern": r"(^|/)[^/]*devcontainer-base$",
}
DEFAULT_CONFIG_PATH = "~/.config/unnatural-designs-agent-tools/dev-cleanup.json"
ANON_VOLUME_LABEL = "com.docker.volume.anonymous"
FOLDER_LABEL = "devcontainer.local_folder"
CONFIG_LABEL = "devcontainer.config_file"
# Named volumes the devcontainers docker-in-docker feature mounts per devcontainer.
DIND_VOLUME = re.compile(r"dind-var-lib-(?:docker|containerd)-(?P<id>[0-9a-v]{52})")
VSC_IMAGE = re.compile(r"vsc-(?P<base>.+)-(?P<hash>[0-9a-f]{64})")
GITHUB_SLUG = re.compile(r"github\.com[:/](?P<slug>[^/]+/[^/]+?)(?:\.git)?/?$")
PR_COPY = re.compile(r"pr-(?P<number>\d+)")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
FROM_LINE = re.compile(r"^\s*FROM\s+(?:--platform=\S+\s+)?(?P<ref>\S+)",
                       re.IGNORECASE | re.MULTILINE)
# `"image": "x"` in devcontainer.json, `image: x` in compose.
IMAGE_KEY = re.compile(r"""^\s*["']?image["']?\s*:\s*["']?(?P<ref>[^"'\s,]+)""", re.MULTILINE)
# devcontainer.json keys naming further files, relative to the json's folder.
FILE_KEY = re.compile(r'"(?:dockerfile|dockerFile|dockerComposeFile)"\s*:\s*(\[[^\]]*\]|"[^"]*")')
COMPOSE_CONTEXT = re.compile(r"^\s*context:\s*[\"']?(?P<path>[^\"'\s]+)", re.MULTILINE)
COMPOSE_DOCKERFILE = re.compile(r"^\s*dockerfile:\s*[\"']?(?P<path>[^\"'\s]+)", re.MULTILINE)
COMPOSE_BUILD = re.compile(r"^\s*build:[ \t]*[\"']?(?P<path>[^\"'\s#{]*)", re.MULTILINE)
PR_FIELDS = "number,state,headRefName,headRefOid,isCrossRepository,url"
PR_LIMIT = 1000


# --------------------------------------------------------------------------- #
# Process adapter
# --------------------------------------------------------------------------- #


@dataclass
class Result:
    rc: int
    out: str
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0


Runner = Callable[[Sequence[str]], Result]


def run(argv: Sequence[str], timeout: int = 300) -> Result:
    try:
        proc = subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        return Result(127, "", str(exc))
    except subprocess.TimeoutExpired:
        return Result(124, "", f"timed out after {timeout}s: {' '.join(argv)}")
    return Result(proc.returncode, proc.stdout, proc.stderr)


def git(repo: str, *args: str) -> Result:
    return run(["git", "-C", repo, *args])


class GitHub:
    """`gh` behind a seam so tests can fake it."""

    def __init__(self, runner: Runner = run) -> None:
        self._run = runner

    def _prs(self, *args: str) -> list[dict] | None:
        res = self._run(["gh", "pr", "list", *args, "--state", "all", "--json", PR_FIELDS])
        if not res.ok:
            return None
        try:
            return json.loads(res.out)
        except ValueError:
            return None

    def list_prs(self, slug: str) -> list[dict] | None:
        return self._prs("-R", slug, "--limit", str(PR_LIMIT))

    def prs_for_head(self, slug: str, branch: str) -> list[dict] | None:
        return self._prs("-R", slug, "--head", branch)


class Docker:
    """`docker` behind a seam so tests can fake it."""

    def __init__(self, runner: Runner = run) -> None:
        self._run = runner

    def _json_lines(self, *args: str) -> list[dict] | None:
        res = self._run(["docker", *args])
        if not res.ok:
            return None
        return [json.loads(line) for line in res.out.splitlines() if line.strip()]

    def available(self) -> bool:
        return self._run(["docker", "info", "--format", "{{.ServerVersion}}"]).ok

    def containers(self) -> list[dict] | None:
        ids = self._run(["docker", "ps", "-aq", "--no-trunc"])
        if not ids.ok:
            return None
        if not ids.out.split():
            return []
        res = self._run(["docker", "inspect", *ids.out.split()])
        if not res.ok:
            return None
        return [
            {
                "id": c["Id"],
                "name": c["Name"].lstrip("/"),
                "state": c["State"]["Status"],
                "image_id": c["Image"],
                "labels": c["Config"].get("Labels") or {},
                "started_at": c["State"].get("StartedAt", ""),
                "volumes": [m["Name"] for m in c.get("Mounts", []) if m.get("Type") == "volume"],
            }
            for c in json.loads(res.out)
        ]

    def images(self) -> list[dict] | None:
        ids = self._run(["docker", "image", "ls", "-aq", "--no-trunc"])
        if not ids.ok:
            return None
        unique = sorted(set(ids.out.split()))
        if not unique:
            return []
        res = self._run(["docker", "image", "inspect", *unique])
        if not res.ok:
            return None
        return [
            {
                "id": i["Id"],
                "tags": [t for t in i.get("RepoTags") or [] if t != "<none>:<none>"],
                "digests": [d for d in i.get("RepoDigests") or [] if d != "<none>@<none>"],
                "created": i.get("Created", ""),
                "size": int(i.get("Size") or 0),
            }
            for i in json.loads(res.out)
        ]

    def volumes(self) -> list[dict] | None:
        """Every volume, with whether docker considers it dangling (no container refs)."""
        everything = self._json_lines("volume", "ls", "--format", "{{json .}}")
        dangling = self._run(["docker", "volume", "ls", "-q", "-f", "dangling=true"])
        if everything is None or not dangling.ok:
            return None
        loose = set(dangling.out.split())
        return [
            {
                "name": v["Name"],
                "anonymous": ANON_VOLUME_LABEL in parse_labels(v.get("Labels", "")),
                "dangling": v["Name"] in loose,
            }
            for v in everything
        ]

    def sizes(self) -> tuple[dict[str, int], int | None]:
        """(image ids and volume names → bytes, build cache bytes), from one
        `docker system df -v`, which takes seconds."""
        res = self._run(["docker", "system", "df", "-v", "--format", "json"])
        try:
            data = json.loads(res.out) if res.ok else {}
        except ValueError:
            data = {}
        sizes = {v["Name"]: parse_size(v.get("Size", "")) for v in data.get("Volumes") or []}
        sizes.update({i["ID"]: parse_size(i.get("Size", "")) for i in data.get("Images") or []})
        cache = data.get("BuildCache")
        total = None if cache is None else sum(parse_size(r.get("Size", "")) for r in cache)
        return sizes, total

    def command(self, *args: str) -> Result:
        return self._run(["docker", *args])


def parse_labels(text: str) -> dict[str, str]:
    """`docker volume ls` renders labels as `k=v,k2=v2`."""
    pairs = (part.split("=", 1) for part in text.split(",") if part)
    return {kv[0]: (kv[1] if len(kv) > 1 else "") for kv in pairs}


_UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12, "PB": 10**15}


def parse_size(text: str) -> int:
    """Docker's human sizes are decimal (`2.12GB`, `213.1kB`)."""
    m = re.match(r"\s*([\d.]+)\s*([kKMGTP]?B)", text or "")
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()]) if m else 0


def du_bytes(path: str) -> int | None:
    """Allocated size, so sparse files like Docker.raw report what they really use."""
    if not os.path.exists(path):
        return None
    res = run(["du", "-sk", path], timeout=900)
    try:
        return int(res.out.split()[0]) * 1024
    except (IndexError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Pure classification
# --------------------------------------------------------------------------- #


@dataclass
class Item:
    id: str
    kind: str
    tier: str
    title: str
    reason: str
    path: str | None = None
    size_bytes: int | None = None
    age_days: int | None = None
    details: dict[str, object] = field(default_factory=dict)


@dataclass
class Session:
    cwd: str
    archived: bool
    running: bool


@dataclass
class SessionIndex:
    available: bool
    sessions: list[Session]

    def guard(self, path: str) -> tuple[bool, str]:
        """(reapable, reason): reapable only when every session in `path` is archived."""
        if not self.available:
            return False, "session list unavailable, so every worktree is protected"
        matched = [s for s in self.sessions if is_within(s.cwd, path)]
        if not matched:
            return False, "no known Claude session used this worktree"
        live = [s for s in matched if s.running or not s.archived]
        if live:
            return False, f"{len(live)} of {len(matched)} session(s) here are not archived"
        return True, f"all {len(matched)} session(s) here are archived"


def is_within(child: str, parent: str) -> bool:
    child, parent = os.path.realpath(child), os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def load_sessions(data: object | None, protect: Iterable[str] = ()) -> SessionIndex:
    """Sessions JSON from the skill: `{"available": bool, "sessions": [rows]}` or a bare list.

    `protect` paths are added as live sessions (the caller's own cwd, which the
    session list omits)."""
    if data is None:
        return SessionIndex(False, [])
    if isinstance(data, list):
        data = {"available": True, "sessions": data}
    if not isinstance(data, dict) or not data.get("available", False):
        return SessionIndex(False, [])
    sessions = [
        Session(str(row["cwd"]), bool(row.get("isArchived")), bool(row.get("isRunning")))
        for row in data.get("sessions") or []
        if row.get("cwd")
    ]
    sessions += [Session(p, archived=False, running=True) for p in protect]
    return SessionIndex(True, sessions)


def parse_worktrees(porcelain: str) -> list[dict[str, object]]:
    """`git worktree list --porcelain` blocks → dicts."""
    entries: list[dict[str, object]] = []
    for block in porcelain.strip().split("\n\n"):
        entry: dict[str, object] = {"branch": None, "detached": False, "locked": False,
                                    "prunable": False, "bare": False}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            if key == "worktree":
                entry["path"] = value
            elif key == "HEAD":
                entry["head"] = value
            elif key == "branch":
                entry["branch"] = value[len("refs/heads/"):]
            elif key in ("detached", "locked", "prunable", "bare"):
                entry[key] = True
        if "path" in entry:
            entries.append(entry)
    return entries


def repo_slug(url: str) -> str | None:
    m = GITHUB_SLUG.search(url.strip())
    return m.group("slug") if m else None


def pr_status(prs: list[dict] | None) -> tuple[str, dict | None]:
    """Ground truth for one head branch: any open PR wins, else the newest PR's state."""
    if prs is None:
        return "unknown", None
    prs = [p for p in prs if not p.get("isCrossRepository")]
    if not prs:
        return "none", None
    open_prs = [p for p in prs if p["state"] == "OPEN"]
    newest = max(open_prs or prs, key=lambda p: p["number"])
    return newest["state"].lower(), newest


def classify_branch(status: str, pr: dict | None, contained: bool | None,
                    pr_copy: bool = False) -> tuple[str, str]:
    """Tier for deleting a local branch (or a worktree's branch).

    Offered only when its PR is merged — or, for a local `pr-NNN` copy, merged or
    closed — and the local tip is already inside that PR's head, so nothing
    local-only is lost."""
    if status == "unknown":
        return REPORT, "could not read PRs from GitHub"
    if status == "none" or pr is None:
        return REPORT, "no PR for this branch"
    label = f"PR #{pr['number']}"
    deletable = ("merged", "closed") if pr_copy else ("merged",)
    if status not in deletable:
        return REPORT, f"{label} is {status}"
    if contained is None:
        return REPORT, f"could not verify the local tip is part of {label}"
    if not contained:
        return REPORT, f"local commits not in {label} (unpushed)"
    return CONFIRM, f"{label} is {status}"


def classify_worktree(*, dirty: bool | None, locked: bool, detached: bool,
                      on_default: bool | None, branch_verdict: tuple[str, str],
                      guard: tuple[bool, str],
                      running_containers: Sequence[str] = ()) -> tuple[str, str]:
    if locked:
        return REPORT, "worktree is locked"
    if dirty is None:
        return REPORT, "could not read worktree status"
    if dirty:
        return REPORT, "uncommitted changes"
    if detached:
        if on_default is None:
            return REPORT, "detached HEAD; could not compare with the default branch"
        if not on_default:
            return REPORT, "detached HEAD not on the default branch (unpushed)"
        verdict = "detached, clean, on the default branch"
    else:
        tier, verdict = branch_verdict
        if tier != CONFIRM:
            return REPORT, verdict
    reapable, why = guard
    if not reapable:
        return REPORT, f"{verdict}, but {why}"
    if running_containers:
        names = ", ".join(running_containers)
        return CONFIRM, f"{verdict}; {why}; stops its running devcontainer first: {names}"
    return CONFIRM, f"{verdict}; {why}"


OUT_OF_SCOPE = "outside the worktree roots (an unmounted volume, or a moved repo?)"


def classify_stale(locked: bool, in_scope: bool) -> tuple[str, str]:
    """A worktree entry whose folder is missing; apply unregisters just that entry."""
    if locked:
        return REPORT, "folder is missing, but the worktree is locked"
    if not in_scope:
        return CONFIRM, f"folder is missing, but it is {OUT_OF_SCOPE}"
    return AUTO, "folder is missing"


def classify_container(folder_exists: bool, state: str,
                       in_scope: bool = True) -> tuple[str, str] | None:
    """A devcontainer follows its worktree; None means leave it alone (and its volumes)."""
    if folder_exists:
        return None
    if not in_scope:
        return REPORT, f"folder is missing, but it is {OUT_OF_SCOPE}"
    if state in STOPPED:
        return AUTO, "worktree is gone; container is stopped"
    return CONFIRM, f"worktree is gone; container is {state}"


def classify_dind_volume(reaped: bool, folder: str | None, folder_exists: bool,
                         in_scope: bool) -> tuple[str, str] | None:
    """A docker-in-docker volume no container mounts; None means leave it alone.

    `reaped`: a container this apply removed mounted it. `folder`: the worktree its
    devcontainerId proves it belongs to, if any."""
    if reaped:
        return AUTO, "docker-in-docker volume of a devcontainer this run removed"
    if folder is None:
        return REPORT, "no container mounts it, and it can't be traced to a worktree"
    if folder_exists:
        return None
    if not in_scope:
        return REPORT, f"worktree {folder} is missing, but it is {OUT_OF_SCOPE}"
    return CONFIRM, f"worktree {folder} is gone"


def uptime(container: dict, now: float) -> str:
    """`up 3d` from docker's RFC 3339 StartedAt, so a long-idle container stands out."""
    try:
        started = calendar.timegm(time.strptime(str(container.get("started_at", ""))[:19],
                                                "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return "up for an unknown time"
    hours = max(0, int(now - started) // 3600)
    return f"up {hours // 24}d" if hours >= 24 else f"up {hours}h"


def folder_hash(path: str) -> str:
    """The devcontainer CLI names images `vsc-<basename>-<sha256(folder path)>`."""
    return hashlib.sha256(path.encode()).hexdigest()


def devcontainer_id(folder: str, config_file: str) -> str:
    """The devcontainer CLI's `${devcontainerId}`: sha256 of its id labels as key-sorted
    compact JSON, in base 32, padded to 52 digits."""
    labels = json.dumps({FOLDER_LABEL: folder, CONFIG_LABEL: config_file}, sort_keys=True,
                        separators=(",", ":"), ensure_ascii=False)
    number = int(hashlib.sha256(labels.encode()).hexdigest(), 16)
    digits = ""
    while number:
        number, digit = divmod(number, 32)
        digits = "0123456789abcdefghijklmnopqrstuv"[digit] + digits
    return digits.rjust(52, "0")


def dind_owners(folders: Iterable[str]) -> dict[str, str]:
    """devcontainerId → folder, for each folder's standard config paths (and, while the
    folder exists, `.devcontainer/<name>/devcontainer.json`)."""
    owners: dict[str, str] = {}
    for folder in sorted(folders):
        devc = os.path.join(folder, ".devcontainer")
        configs = [os.path.join(devc, "devcontainer.json"),
                   os.path.join(folder, ".devcontainer.json")]
        configs += [os.path.join(d, "devcontainer.json") for d in subdirs(devc)]
        for config in configs:
            owners.setdefault(devcontainer_id(folder, config), folder)
    return owners


def map_vsc_image(repo: str, candidates: Iterable[str]) -> str | None:
    """The folder a `vsc-*` image was built for, proven by its hash; None if unproven."""
    m = VSC_IMAGE.fullmatch(repo)
    if not m:
        return None
    for path in candidates:
        if folder_hash(path) == m.group("hash"):
            return path
    return None


def with_tag(ref: str) -> str:
    return ref if ":" in ref.rsplit("/", 1)[-1] else f"{ref}:latest"


def image_refs(text: str) -> tuple[set[str], set[str]]:
    """(digests, tag refs) a Dockerfile, devcontainer.json or compose file could pull:
    every sha256 anywhere, plus digest-less FROM and `image` refs. Over-matching only
    keeps more images."""
    refs = [m.group("ref") for m in FROM_LINE.finditer(text)]
    refs += [m.group("ref") for m in IMAGE_KEY.finditer(text)]
    tags = {with_tag(r) for r in refs if "@" not in r and "$" not in r}
    return set(DIGEST.findall(text)), tags


def vsc_tag(image: dict) -> str | None:
    """The image's `vsc-*` tag, if the devcontainer CLI built it."""
    return next((t for t in image["tags"] if VSC_IMAGE.fullmatch(t.rsplit(":", 1)[0])), None)


def image_repos(image: dict) -> set[str]:
    tagged = {t.rsplit(":", 1)[0] for t in image["tags"]}
    return tagged | {d.split("@", 1)[0] for d in image["digests"]}


def classify_base_images(images: list[dict], digests: set[str], tags: set[str],
                         in_use: set[str], pattern: str,
                         unread: Sequence[str] = ()) -> list[tuple[dict, str, str]]:
    """Per devcontainer-base repository: keep every referenced or in-use image and the
    newest; the rest are confirm-tier, or report-tier when some checkout's config names
    a file that couldn't be read (`unread`). Returns (image, tier-or-'keep', reason)."""
    family = re.compile(pattern)
    by_repo: dict[str, list[dict]] = {}
    for image in images:
        for repo in image_repos(image):
            if family.search(repo):
                by_repo.setdefault(repo, []).append(image)
    verdicts: dict[str, tuple[dict, str, str]] = {}
    for repo, members in sorted(by_repo.items()):
        newest = max(members, key=lambda i: i["created"])["id"]
        for image in members:
            image_digests = {d.split("@", 1)[1] for d in image["digests"]} | {image["id"]}
            if image_digests & digests or set(image["tags"]) & tags:
                verdict = ("keep", "referenced by a checkout's devcontainer config")
            elif image["id"] in in_use:
                verdict = ("keep", "used by a container")
            elif image["id"] == newest:
                verdict = ("keep", f"newest {repo}")
            elif unread:
                verdict = (REPORT, f"superseded {repo}, but could not read {', '.join(unread)}")
            else:
                verdict = (CONFIRM, f"superseded {repo}, referenced by no checkout")
            previous = verdicts.get(image["id"])
            if previous is None or previous[1] != "keep":
                verdicts[image["id"]] = (image, *verdict)
    return list(verdicts.values())


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #


def expand(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path))


def subdirs(path: str) -> list[str]:
    try:
        return sorted(e.path for e in os.scandir(path) if e.is_dir(follow_symlinks=False))
    except OSError:
        return []


def candidate_folders(roots: Iterable[str]) -> list[str]:
    """Folders a worktree root holds: `<root>/<repo>/<worktree>` (hidden repos included),
    or `<root>/<worktree>` when the child is itself a checkout."""
    found: list[str] = []
    for root in roots:
        for child in subdirs(root):
            if os.path.lexists(os.path.join(child, ".git")):
                found.append(child)
            else:
                found.extend(subdirs(child))
    return found


def main_checkout(folder: str) -> str | None:
    res = git(folder, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if not res.ok:
        return None
    common = res.out.strip()
    return os.path.dirname(common) if os.path.basename(common) == ".git" else None


def checkout_root(folder: str) -> str | None:
    """The top of the checkout holding `folder`; None unless it belongs to a main worktree."""
    res = git(folder, "rev-parse", "--show-toplevel")
    return res.out.strip() if res.ok and main_checkout(folder) else None


def same_path(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def commit_age_days(repo: str, rev: str, now: float) -> int | None:
    res = git(repo, "log", "-1", "--format=%ct", rev)
    try:
        return int((now - int(res.out.strip())) // 86400)
    except ValueError:
        return None


def contained_in(repo: str, tip: str, head_oid: str) -> bool | None:
    if tip == head_oid:
        return True
    res = git(repo, "merge-base", "--is-ancestor", tip, head_oid)
    return {0: True, 1: False}.get(res.rc)


def worktree_dirty(path: str) -> bool | None:
    """Tracked changes or untracked files; None if git can't tell. Ignored files don't count."""
    # Explicit, so a `status.showUntrackedFiles=no` config can't hide untracked files.
    res = git(path, "status", "--porcelain", "--untracked-files=all")
    return bool(res.out.strip()) if res.ok else None


def worktree_registered(repo: str, path: str) -> bool | None:
    res = git(repo, "worktree", "list", "--porcelain")
    if not res.ok:
        return None
    return os.path.realpath(path) in {os.path.realpath(str(e["path"]))
                                      for e in parse_worktrees(res.out)}


def make_removable(path: str) -> str | None:
    """Give every directory u+rwx; None on success, else the error. Only for leftovers of a
    removal git already approved: it unregisters first, then stops at a read-only directory."""
    def grant(folder: str) -> None:
        os.chmod(folder, stat.S_IMODE(os.lstat(folder).st_mode) | stat.S_IRWXU)

    def fail(err: OSError) -> None:
        raise err

    try:
        grant(path)
        for root, dirs, _ in os.walk(path, onerror=fail):
            for name in dirs:
                folder = os.path.join(root, name)
                if not os.path.islink(folder):  # chmod would follow it out of the worktree
                    grant(folder)
    except OSError as err:
        return str(err)
    return None


def read_text(path: str) -> str | None:
    try:
        with open(path, errors="replace") as fh:
            return fh.read(1_000_000)
    except OSError:
        return None


def devcontainer_sources(checkout: str) -> tuple[list[str], list[str]]:
    """Files a checkout's devcontainer setup builds or pulls from: everything under
    `.devcontainer/`, a root `.devcontainer.json`, and the Dockerfiles and compose files
    they name. Returns (readable files, named files that couldn't be found)."""
    found: list[str] = []
    seen: set[str] = set()
    unread: list[str] = []

    def add(path: str) -> None:
        path = os.path.normpath(path)
        if path not in seen:
            seen.add(path)
            found.append(path)

    root_json = os.path.join(checkout, ".devcontainer.json")
    if os.path.isfile(root_json):
        add(root_json)
    # os.walk doesn't follow links; this repo's .devcontainer links to the git common dir.
    for folder, _, names in os.walk(os.path.join(checkout, ".devcontainer")):
        for name in sorted(names):
            if not os.path.islink(os.path.join(folder, name)):
                add(os.path.join(folder, name))
    for path in found:  # grows as named files are added
        text = read_text(path) or ""
        here = os.path.dirname(path)
        if path.endswith(".json"):
            for m in FILE_KEY.finditer(text):
                for name in re.findall(r'"([^"]*)"', m.group(1)):
                    target = os.path.join(here, name)
                    if os.path.isfile(target):
                        add(target)
                    else:
                        unread.append(os.path.normpath(target))
        build = COMPOSE_BUILD.search(text) if path.endswith((".yml", ".yaml")) else None
        if build:
            contexts = [here] + [os.path.join(here, m.group("path"))
                                 for m in COMPOSE_CONTEXT.finditer(text)]
            if build.group("path"):
                contexts.append(os.path.join(here, build.group("path")))
            names = [m.group("path") for m in COMPOSE_DOCKERFILE.finditer(text)] or ["Dockerfile"]
            for name in names:
                hits = [os.path.join(c, name) for c in contexts
                        if os.path.isfile(os.path.join(c, name))]
                if not hits:
                    unread.append(f"{name} (built by {path})")
                for hit in hits:
                    add(hit)
    return found, unread


def default_branch(repo: str) -> str | None:
    res = git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if res.ok:
        return res.out.strip()
    has_main = git(repo, "rev-parse", "--verify", "-q", "refs/remotes/origin/main").ok
    return "origin/main" if has_main else None


class PrIndex:
    """One bulk `gh pr list` per repo, with per-branch queries if it may be truncated."""

    def __init__(self, github: GitHub, slug: str | None) -> None:
        self._github, self._slug = github, slug
        self._all = github.list_prs(slug) if slug else None
        self._truncated = self._all is not None and len(self._all) >= PR_LIMIT

    def for_head(self, branch: str) -> list[dict] | None:
        if self._slug is None or self._all is None:
            return None
        if self._truncated:
            return self._github.prs_for_head(self._slug, branch)
        return [p for p in self._all if p["headRefName"] == branch]

    def by_number(self, number: int) -> list[dict] | None:
        if self._all is None:
            return None
        hits = [p for p in self._all if p["number"] == number]
        return hits if hits or not self._truncated else None


@dataclass
class Context:
    config: dict[str, object]
    sessions: SessionIndex
    github: GitHub
    docker: Docker
    fetch: bool = True
    folder: str | None = None  # limit everything to this checkout (its root)
    now: float = field(default_factory=time.time)
    du: Callable[[str], int | None] = du_bytes


@dataclass
class Scope:
    """Where discovery looked, and so what the script may act on."""
    roots: list[str]
    registered: set[str] = field(default_factory=set)  # realpaths of every listed worktree
    known: set[str] = field(default_factory=set)  # every folder seen, to prove vsc-* images

    def owns(self, folder: str) -> bool:
        """Under a worktree root, or a worktree git lists (folder present or not)."""
        return (any(is_within(folder, r) for r in self.roots)
                or os.path.realpath(folder) in self.registered)


@dataclass
class DockerState:
    containers: list[dict]
    images: list[dict]
    volumes: list[dict]
    sizes: dict[str, int]
    build_cache: int | None = None

    def running(self) -> list[dict]:
        """Devcontainers not in a stopped state, which pin their worktree's id."""
        return [c for c in self.containers
                if c["labels"].get(FOLDER_LABEL) and c["state"] not in STOPPED]


def read_docker(docker: Docker, sizes: bool = True) -> tuple[DockerState | None, str]:
    if not docker.available():
        return None, "unavailable"
    containers, images, volumes = docker.containers(), docker.images(), docker.volumes()
    if containers is None or images is None or volumes is None:
        return None, "could not list containers, images, or volumes"
    measured, cache = docker.sizes() if sizes else ({}, None)
    for image in images:
        image["size"] = measured.get(image["id"], image["size"])
    return DockerState(containers, images, volumes, measured, cache), "ok"


def branch_verdict(repo: str, prs: PrIndex, name: str, tip: str) -> tuple[str, str, int | None]:
    copy = PR_COPY.fullmatch(name)
    status, pr = pr_status(prs.by_number(int(copy.group("number"))) if copy else prs.for_head(name))
    contained = contained_in(repo, tip, pr["headRefOid"]) if pr else None
    tier, reason = classify_branch(status, pr, contained, pr_copy=bool(copy))
    return tier, reason, pr["number"] if pr else None


def list_worktrees(ctx: Context, repo: str, notes: list[str]) -> list[dict[str, object]] | None:
    """The repo's worktree entries, after a fetch; None if git can't list them."""
    if ctx.fetch:
        res = git(repo, "fetch", "--prune", "--quiet", "origin")
        notes.append(f"git fetch --prune {repo}: {'ok' if res.ok else res.err.strip()}")
    listing = git(repo, "worktree", "list", "--porcelain")
    if not listing.ok:
        notes.append(f"git worktree list failed in {repo}: {listing.err.strip()}")
        return None
    return parse_worktrees(listing.out)


def pr_index(ctx: Context, repo: str) -> PrIndex:
    return PrIndex(ctx.github, repo_slug(git(repo, "config", "--get", "remote.origin.url").out))


def inventory_repo(ctx: Context, repo: str, scope: Scope, running: list[dict], items: list[Item],
                   notes: list[str]) -> None:
    """Worktree + branch items for one main checkout; records its worktrees in `scope`."""
    entries = list_worktrees(ctx, repo, notes)
    if entries is None:
        return
    scope.registered.update(os.path.realpath(str(e["path"])) for e in entries)
    scope.known.update(str(e["path"]) for e in entries)
    prs = pr_index(ctx, repo)
    base = default_branch(repo)
    codex = expand(str(ctx.config["codex_worktrees"]))

    checked_out = {e["branch"] for e in entries if e["branch"] and not e["prunable"]}
    for entry in entries:
        path, head, branch = str(entry["path"]), str(entry.get("head", "")), entry["branch"]
        if entry["bare"] or os.path.realpath(path) == os.path.realpath(repo):
            continue
        under_root = any(is_within(path, r) for r in scope.roots)
        if entry["prunable"]:
            tier, reason = classify_stale(bool(entry["locked"]), under_root)
            items.append(Item(f"worktree-stale:{path}@{head}", "worktree-stale", tier,
                              f"stale entry {path} in {repo}", reason, path=path,
                              details={"repo": repo, "branch": branch, "head": head}))
            continue
        age = commit_age_days(path, "HEAD", ctx.now)
        if not under_root:
            where = "Codex worktree" if is_within(path, codex) else "outside the worktree roots"
            items.append(Item(f"worktree:{path}@{head}", "worktree", REPORT, path,
                              where, path=path, age_days=age))
            continue
        dirty = worktree_dirty(path)
        live = sorted((c for c in running if is_within(c["labels"][FOLDER_LABEL], path)),
                      key=lambda c: c["id"])
        on_default = contained_in(path, head, base) if base else None
        verdict = branch_verdict(repo, prs, str(branch), head)[:2] if branch else (REPORT, "")
        tier, reason = classify_worktree(
            dirty=dirty, locked=bool(entry["locked"]), detached=bool(entry["detached"]),
            on_default=on_default, branch_verdict=verdict, guard=ctx.sessions.guard(path),
            running_containers=[f"{c['name']} ({uptime(c, ctx.now)})" for c in live])
        title = f"{path} ({branch or 'detached'})"
        ids = [c["id"] for c in live]
        item_id = f"worktree:{path}@{head}" + (f"+containers:{','.join(ids)}" if ids else "")
        items.append(Item(item_id, "worktree", tier, title, reason, path=path, age_days=age,
                          details={"repo": repo, "branch": branch, "head": head,
                                   "containers": ids,
                                   "volumes": sorted({v for c in live for v in c["volumes"]})}))

    refs = git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads")
    base_name = base.split("/", 1)[1] if base else None
    for line in refs.out.splitlines():
        name, _, tip = line.partition(" ")
        if name in checked_out or name == base_name:
            continue
        tier, reason, number = branch_verdict(repo, prs, name, tip)
        items.append(Item(f"branch:{repo}:{name}@{tip}", "branch", tier, f"{name} in {repo}",
                          reason, path=repo, age_days=commit_age_days(repo, tip, ctx.now),
                          details={"repo": repo, "branch": name, "tip": tip, "pr": number}))


SourceRefs = tuple[set[str], set[str], list[str]]


def devcontainer_refs(checkout: str) -> SourceRefs:
    """Image digests and tags a checkout's devcontainer setup names, and files it couldn't read."""
    digests: set[str] = set()
    tags: set[str] = set()
    files, missing = devcontainer_sources(checkout)
    for path in files:
        d, t = image_refs(read_text(path) or "")
        digests |= d
        tags |= t
    return digests, tags, missing


def inventory_docker(ctx: Context, state: DockerState, scope: Scope, items: list[Item],
                     summary: dict[str, object], sources: dict[str, SourceRefs],
                     reaped: Iterable[str] = ()) -> None:
    """`sources`: devcontainer_refs per checkout, filled as needed and reused across apply's
    passes. `reaped`: volumes mounted by containers this apply removed."""
    containers, images, volumes, sizes = state.containers, state.images, state.volumes, state.sizes
    claimed_images: set[str] = set()
    claimed_volumes: set[str] = set()
    folders = set(scope.known)

    for c in containers:
        folder = c["labels"].get(FOLDER_LABEL)
        if not folder:
            continue
        folders.add(folder)
        verdict = classify_container(os.path.exists(folder), c["state"], scope.owns(folder))
        if verdict is None:
            continue
        items.append(Item(f"container:{c['id']}:{c['state']}", "container", verdict[0],
                          f"{c['name']} ({folder})", verdict[1], path=folder,
                          details={"container": c["id"], "image": c["image_id"],
                                   "volumes": c["volumes"]}))

    in_use = {c["image_id"] for c in containers}
    # Folders a vsc-* image might have been built for: everything known, its
    # siblings, and the same basename under any parent a worktree could live in.
    parents = {os.path.dirname(p) for p in folders} | set(scope.roots)
    parents.update(d for r in scope.roots for d in subdirs(r))
    guesses = set(folders)
    for parent in parents:
        guesses.update(subdirs(parent))
    mapped: set[str] = set()
    for image in images:
        tag = vsc_tag(image)
        if tag is None:
            continue
        claimed_images.add(image["id"])
        repo = tag.rsplit(":", 1)[0]
        base = VSC_IMAGE.fullmatch(repo).group("base")  # type: ignore[union-attr]
        folder = map_vsc_image(repo, guesses | {os.path.join(p, base) for p in parents})
        if folder is None:
            items.append(Item(f"image:{image['id']}", "image", REPORT, tag,
                              "could not prove which folder this image was built for",
                              size_bytes=image["size"]))
            continue
        mapped.add(folder)
        if not os.path.exists(folder):
            tier, reason = ((CONFIRM, f"worktree {folder} is gone") if scope.owns(folder) else
                            (REPORT, f"{folder} is missing, but it is {OUT_OF_SCOPE}"))
            items.append(Item(f"image:{image['id']}", "image", tier, tag, reason, path=folder,
                              size_bytes=image["size"]))

    digests: set[str] = set()
    tags: set[str] = set()
    unread: set[str] = set()
    for checkout in sorted(p for p in folders if os.path.isdir(p)):
        if checkout not in sources:
            sources[checkout] = devcontainer_refs(checkout)
        d, t, missing = sources[checkout]
        digests |= d
        tags |= t
        unread.update(missing)
    kept = []
    for image, tier, reason in classify_base_images(images, digests, tags, in_use,
                                                    str(ctx.config["base_image_pattern"]),
                                                    sorted(unread)):
        claimed_images.add(image["id"])
        label = (image["tags"] or image["digests"] or [image["id"]])[0]
        if tier == "keep":
            kept.append(f"{label}: {reason}")
            continue
        items.append(Item(f"image:{image['id']}", "image", tier, label, reason,
                          size_bytes=image["size"], details={"created": image["created"]}))
    summary["base_images_kept"] = kept

    for image in images:
        if not image["tags"] and not image["digests"] and image["id"] not in in_use:
            claimed_images.add(image["id"])
            items.append(Item(f"image:{image['id']}", "image", AUTO, image["id"][:19],
                              "dangling image, used by no container", size_bytes=image["size"]))

    for v in volumes:
        if v["anonymous"] and v["dangling"]:
            claimed_volumes.add(v["name"])
            items.append(Item(f"volume:{v['name']}", "volume", AUTO, v["name"][:12],
                              "anonymous volume no container references",
                              size_bytes=sizes.get(v["name"])))

    loose_dind = [(v, m.group("id")) for v in volumes
                  if v["dangling"] and v["name"] not in claimed_volumes
                  for m in [DIND_VOLUME.fullmatch(v["name"])] if m]
    # Archived sessions' cwds name worktrees that are gone and that nothing else remembers.
    session_cwds = {s.cwd for s in ctx.sessions.sessions}
    owners = dind_owners(guesses | mapped | session_cwds) if loose_dind else {}
    reaped = set(reaped)
    for v, dc_id in loose_dind:
        folder = owners.get(dc_id)
        verdict = classify_dind_volume(v["name"] in reaped, folder,
                                       folder is not None and os.path.exists(folder),
                                       folder is not None and scope.owns(folder))
        if verdict is None:
            continue
        claimed_volumes.add(v["name"])
        items.append(Item(f"volume:{v['name']}", "volume", verdict[0], v["name"], verdict[1],
                          path=folder, size_bytes=sizes.get(v["name"])))

    other_images = [i for i in images if i["id"] not in claimed_images]
    other_volumes = [v for v in volumes if v["name"] not in claimed_volumes]
    summary["untouched_docker"] = {
        "images_bytes": sum(i["size"] for i in other_images),
        "images": sorted({(i["tags"] or i["digests"] or [i["id"]])[0] for i in other_images}),
        "volumes_bytes": sum(sizes.get(v["name"], 0) for v in other_volumes),
        "volumes": sorted(v["name"] for v in other_volumes),
    }


@dataclass
class Inventory:
    items: list[Item]
    notes: list[str]
    summary: dict[str, object]
    scope: Scope
    sources: dict[str, SourceRefs] = field(default_factory=dict)


def checkout_branch(ctx: Context, folder: str, notes: list[str]) -> Item | None:
    """The branch `folder` has checked out. Offered only from a linked worktree, which apply
    detaches first."""
    repo = main_checkout(folder)
    entries = list_worktrees(ctx, repo, notes) if repo else None
    entry = next((e for e in entries or [] if same_path(str(e["path"]), folder)), None)
    if repo is None or entry is None:
        notes.append(f"git doesn't list {folder} as a worktree")
        return None
    if not entry["branch"]:
        notes.append(f"{folder} is on a detached HEAD, so there is no branch to delete")
        return None
    name, tip, base = str(entry["branch"]), str(entry["head"]), default_branch(repo)
    tier, reason, number = branch_verdict(repo, pr_index(ctx, repo), name, tip)
    if base == f"origin/{name}":
        tier, reason = REPORT, "the default branch"
    elif same_path(repo, folder):
        tier, reason = REPORT, f"{reason}; kept, because it is checked out in the main worktree"
    return Item(f"branch:{repo}:{name}@{tip}", "branch", tier, f"{name} in {folder}", reason,
                path=repo, age_days=commit_age_days(repo, tip, ctx.now),
                details={"repo": repo, "branch": name, "tip": tip, "pr": number,
                         "worktree": folder, "detach_onto": base})


def checkout_docker(folder: str, state: DockerState) -> list[Item]:
    """The devcontainers on `folder`, their image, and the docker-in-docker volumes that stay
    behind. Named volumes are never offered here: `docker rm -v` takes only anonymous ones."""
    items: list[Item] = []
    own = [c for c in state.containers
           if FOLDER_LABEL in c["labels"] and same_path(c["labels"][FOLDER_LABEL], folder)]
    for c in own:
        items.append(Item(f"container:{c['id']}:{c['state']}", "container", CONFIRM,
                          f"{c['name']} ({folder})", f"this checkout's; container is {c['state']}",
                          path=folder, details={"container": c["id"], "image": c["image_id"],
                                                "volumes": c["volumes"]}))

    folders = {folder} | {c["labels"][FOLDER_LABEL] for c in own}
    others = {c["image_id"] for c in state.containers if c not in own}
    for image in state.images:
        tag = vsc_tag(image)
        if tag is None or map_vsc_image(tag.rsplit(":", 1)[0], folders) is None:
            continue
        tier, reason = ((REPORT, "another checkout's container uses it") if image["id"] in others
                        else (CONFIRM, "built for this checkout"))
        items.append(Item(f"image:{image['id']}", "image", tier, tag, reason, path=folder,
                          size_bytes=image["size"]))

    mounted = {v for c in own for v in c["volumes"]}
    owners = dind_owners(folders)
    for v in state.volumes:
        m = DIND_VOLUME.fullmatch(v["name"])
        if m and (v["name"] in mounted or m.group("id") in owners):
            items.append(Item(f"volume:{v['name']}", "volume", REPORT, v["name"],
                              "docker-in-docker volume; kept until its worktree is gone",
                              path=folder, size_bytes=state.sizes.get(v["name"])))
    return items


def collect_checkout(ctx: Context, folder: str, measure: bool) -> Inventory:
    """Only what belongs to one checkout. The session guard isn't consulted: it protects live
    sessions from a machine-wide sweep, and here a live session is the one asking."""
    notes: list[str] = []
    summary: dict[str, object] = {"folder": folder}
    branch = checkout_branch(ctx, folder, notes)
    items = [branch] if branch else []
    docker, why = read_docker(ctx.docker, sizes=measure)
    if docker is None:
        summary["docker"] = why
    else:
        items += checkout_docker(folder, docker)
    return Inventory(items, notes, summary, Scope([]))


def collect(ctx: Context, measure: bool = True) -> Inventory:
    """Every item. `measure=False` skips sizes, which apply doesn't need."""
    if ctx.folder is not None:
        return collect_checkout(ctx, ctx.folder, measure)
    cfg = ctx.config
    scope = Scope([expand(str(r)) for r in list(cfg["worktree_roots"]) + list(cfg["extra_roots"])])
    items: list[Item] = []
    notes: list[str] = []
    summary: dict[str, object] = {"sessions_available": ctx.sessions.available}
    docker, why = read_docker(ctx.docker, sizes=measure)
    if docker is None:
        summary["docker"] = why
    summary["build_cache_bytes"] = docker.build_cache if docker else None

    owners = {folder: main_checkout(folder) for folder in candidate_folders(scope.roots)}
    loose = [folder for folder, main in owners.items() if main is None]
    repos = sorted({main for main in owners.values() if main is not None}
                   | {expand(str(r)) for r in list(cfg["extra_repos"])})
    scope.known.update(repos)
    running = docker.running() if docker else []
    for repo in repos:
        inventory_repo(ctx, repo, scope, running, items, notes)
    for folder in loose:
        items.append(Item(f"folder:{folder}", "folder", REPORT, folder,
                          "not a registered git worktree; it may hold the only copy of work",
                          path=folder, size_bytes=ctx.du(folder) if measure else None,
                          age_days=int((ctx.now - os.path.getmtime(folder)) // 86400)))
    for folder, main in owners.items():
        if main is not None and os.path.realpath(folder) not in scope.registered:
            items.append(Item(f"folder:{folder}", "folder", REPORT, folder,
                              "git doesn't list this folder as a worktree", path=folder))
    scope.known.update(loose)

    inventory = Inventory(items, notes, summary, scope)
    if docker is not None:
        inventory_docker(ctx, docker, scope, items, summary, inventory.sources)
    return inventory


def disk_usage(ctx: Context, summary: dict[str, object]) -> None:
    """Sizes of what the script never touches; `du` on these can take minutes."""
    cfg = ctx.config
    codex = expand(str(cfg["codex_worktrees"]))
    summary["codex_worktrees"] = {"count": len(candidate_folders([codex])), "bytes": ctx.du(codex)}
    summary["claude_projects_bytes"] = ctx.du(expand(str(cfg["claude_projects"])))
    summary["host_caches"] = {expand(str(p)): ctx.du(expand(str(p)))
                              for p in list(cfg["host_caches"])}
    summary["docker_raw_bytes"] = ctx.du(expand(str(cfg["docker_raw"])))


def build_inventory(ctx: Context) -> dict[str, object]:
    inv = collect(ctx)
    if ctx.folder is None:
        disk_usage(ctx, inv.summary)
    return {"version": 1, "generated_at": int(ctx.now), "items": [asdict(i) for i in inv.items],
            "summary": inv.summary, "notes": inv.notes}


# --------------------------------------------------------------------------- #
# Apply
# --------------------------------------------------------------------------- #


def checked_out_branches(repo: str) -> set[str] | None:
    res = git(repo, "worktree", "list", "--porcelain")
    if not res.ok:
        return None
    return {str(e["branch"]) for e in parse_worktrees(res.out) if e["branch"] and not e["prunable"]}


def delete_branch(repo: str, branch: str, tip: str) -> tuple[bool, str]:
    live = checked_out_branches(repo)
    if live is None or branch in live:
        return False, "branch is checked out in a worktree"
    # Old-value form: refuses if the branch moved since it was classified.
    res = git(repo, "update-ref", "-d", f"refs/heads/{branch}", tip)
    if not res.ok:
        return False, res.err.strip() or "update-ref refused"
    git(repo, "config", "--remove-section", f"branch.{branch}")
    return True, f"deleted branch {branch} (was {tip[:12]})"


def detach_and_delete_branch(worktree: str, onto: str | None, repo: str, branch: str,
                             tip: str) -> tuple[bool, str]:
    """Delete the branch `worktree` has checked out, leaving the worktree on a detached HEAD.

    It detaches onto the default branch (`onto`), not the old tip: after a squash merge the
    tip is on no branch, so a machine-wide run would take it for unpushed work and never offer
    the worktree."""
    dirty = worktree_dirty(worktree)
    if dirty is not False:
        return False, "uncommitted changes" if dirty else "could not read worktree status"
    res = git(worktree, "switch", "--quiet", "--detach", *([onto] if onto else []))
    if not res.ok:
        return False, f"could not detach the worktree: {res.err.strip()}"
    ok, msg = delete_branch(repo, branch, tip)
    if ok:
        return True, f"detached the worktree at {onto or tip[:12]}; {msg}"
    back = git(worktree, "switch", "--quiet", branch)
    return False, msg if back.ok else f"{msg}; the worktree is left detached: {back.err.strip()}"


def apply_item(ctx: Context, item: dict[str, object]) -> tuple[bool, str]:
    kind, details = item["kind"], item["details"]
    assert isinstance(details, dict)
    if kind == "worktree-stale":
        path = str(item["path"])
        if os.path.lexists(path):
            return False, "folder exists again"
        # On a missing folder this unregisters just that entry, with no --force.
        res = git(str(details["repo"]), "worktree", "remove", path)
        return res.ok, "unregistered stale worktree entry" if res.ok else res.err.strip()
    if kind == "worktree":
        path, repo = str(item["path"]), str(details["repo"])
        containers = [str(c) for c in details.get("containers") or []]
        stopped: list[str] = []

        def failed(why: str) -> tuple[bool, str]:
            # Stopped containers are left (with their volumes) whenever removal fails.
            note = f" (stopped, not removed: {', '.join(stopped)})" if stopped else ""
            return False, f"{why}{note}"

        # Stop first, so the re-check below sees everything the container wrote.
        for cid in containers:
            res = ctx.docker.command("stop", cid)
            if not res.ok:
                return failed(f"kept worktree; docker stop {cid} failed: {res.err.strip()}")
            stopped.append(cid)
        dirty = worktree_dirty(path)
        if dirty is None:
            return failed("could not read worktree status")
        if dirty:
            return failed("worktree has uncommitted changes")
        # No --force: git itself refuses a dirty or locked worktree, with untracked files
        # counted whatever the repo's config says.
        res = git(repo, "-c", "status.showUntrackedFiles=all", "worktree", "remove", path)
        parts = ["removed worktree"]
        if not res.ok:
            err = res.err.strip()
            registered = worktree_registered(repo, path)
            if registered is None:
                return failed(f"git worktree remove failed ({err}), and the worktree list "
                              "can't be read to tell whether it was unregistered")
            if registered:
                return failed(err)
            # git checked and unregistered it, then hit something it couldn't delete.
            blocked = make_removable(path)
            if blocked is None:
                try:
                    shutil.rmtree(path)
                except OSError as exc:
                    blocked = str(exc)
            if blocked:
                return failed(f"git unregistered the worktree but left files ({err}); "
                              f"deleting them failed: {blocked}")
            parts = ["removed worktree (deleted files git couldn't)"]
        for cid in containers:
            rm = ctx.docker.command("rm", "-v", cid)
            parts.append(f"removed devcontainer {cid}" if rm.ok
                         else f"kept stopped devcontainer {cid}: {rm.err.strip()}")
        if details.get("branch"):
            ok, msg = delete_branch(repo, str(details["branch"]), str(details["head"]))
            parts.append(msg if ok else "kept branch: " + msg)
        return True, "; ".join(parts)
    if kind == "branch":
        target = str(details["repo"]), str(details["branch"]), str(details["tip"])
        if "worktree" in details:
            onto = details["detach_onto"]
            return detach_and_delete_branch(str(details["worktree"]),
                                            str(onto) if onto else None, *target)
        return delete_branch(*target)
    if kind == "container":
        cid = str(details["container"])
        if item["tier"] == CONFIRM:
            res = ctx.docker.command("stop", cid)
            if not res.ok:
                return False, res.err.strip()
        # -v takes the container's anonymous volumes with it; named volumes stay.
        res = ctx.docker.command("rm", "-v", cid)
        return res.ok, "removed container and its anonymous volumes" if res.ok else res.err.strip()
    if kind == "image":
        image = str(item["id"]).split(":", 1)[1]
        users = ctx.docker.command("ps", "-aq", "--filter", f"ancestor={image}")
        if not users.ok or users.out.strip():
            return False, "a container still uses this image"
        res = ctx.docker.command("rmi", image)
        return res.ok, "removed image" if res.ok else res.err.strip()
    if kind == "volume":
        res = ctx.docker.command("volume", "rm", str(item["id"]).split(":", 1)[1])
        return res.ok, "removed volume" if res.ok else res.err.strip()
    return False, f"unknown kind {kind}"


def record(done: list[dict[str, str]], skipped: list[dict[str, str]], item: dict[str, object],
           ok: bool, msg: str) -> None:
    if ok:
        done.append({"id": str(item["id"]), "result": msg})
    else:
        skipped.append({"id": str(item["id"]), "reason": msg})


def apply(ctx: Context, ids: Sequence[str]) -> dict[str, object]:
    """Recompute, then act on each requested id still present at an actionable tier."""
    inventory = collect(ctx, measure=False)
    fresh = {i.id: asdict(i) for i in inventory.items}
    done: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    queue = []
    for item_id in dict.fromkeys(ids):
        item = fresh.get(item_id)
        if item is None:
            skipped.append({"id": item_id, "reason": "state changed since the report, or gone"})
        elif item["tier"] not in ACTIONABLE:
            skipped.append({"id": item_id, "reason": f"no longer eligible: {item['reason']}"})
        else:
            queue.append(item)
    queue.sort(key=lambda i: KIND_ORDER.index(str(i["kind"])))
    reaped: set[str] = set()

    def act(item: dict[str, object]) -> None:
        ok, msg = apply_item(ctx, item)
        record(done, skipped, item, ok, msg)
        if ok and item["kind"] in ("worktree", "container"):
            reaped.update(item["details"].get("volumes") or [])  # type: ignore[union-attr]

    for item in queue:
        act(item)

    # Removing a worktree orphans its devcontainer, and removing a container orphans its
    # named volumes: reap what is now auto-tier until nothing new appears, and hand back
    # anything that now needs confirming. Only Docker state changed. Items the report already
    # showed are the user's answered question, so only newly exposed ones count. Never for a
    # single checkout: this looks machine-wide, and removes named docker-in-docker volumes.
    follow_up: list[dict[str, object]] = []
    handled = set(fresh) | {d["id"] for d in done} | {s["id"] for s in skipped}
    while ctx.folder is None and (reaped or any(i["kind"] == "worktree" for i in queue)):
        docker = read_docker(ctx.docker, sizes=False)[0]
        if docker is None:
            break
        exposed: list[Item] = []
        inventory_docker(ctx, docker, inventory.scope, exposed, {}, inventory.sources, reaped)
        new = [i for i in map(asdict, exposed) if i["id"] not in handled]
        follow_up = [i for i in new if i["tier"] == CONFIRM]
        auto = [i for i in new if i["tier"] == AUTO]
        if not auto:
            break
        for item in auto:
            handled.add(str(item["id"]))
            act(item)
    return {"done": done, "skipped": skipped, "follow_up": follow_up,
            "docker_raw_bytes_after": ctx.du(expand(str(ctx.config["docker_raw"])))}


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def load_config(path: str | None) -> dict[str, object]:
    config = dict(DEFAULT_CONFIG)
    target = expand(path or DEFAULT_CONFIG_PATH)
    if not os.path.exists(target):
        if path:
            raise SystemExit(f"config file not found: {target}")
        return config
    with open(target) as fh:
        overrides = json.load(fh)
    if not isinstance(overrides, dict):
        raise SystemExit(f"{target}: expected a JSON object")
    for key, value in overrides.items():
        if key not in DEFAULT_CONFIG:
            raise SystemExit(f"{target}: unknown key {key!r}")
        # A bare string where a list belongs would iterate as characters.
        if isinstance(DEFAULT_CONFIG[key], list):
            if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
                raise SystemExit(f"{target}: {key} must be a list of strings")
        elif not isinstance(value, str):
            raise SystemExit(f"{target}: {key} must be a string")
    config.update(overrides)
    return config


def read_json_arg(value: str | None) -> object | None:
    if value is None:
        return None
    if value == "-":
        return json.load(sys.stdin)
    with open(value) as fh:
        return json.load(fh)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("inventory", "apply"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--sessions", help="sessions JSON file from the skill, or - for stdin; "
                                            "omitted means unavailable (all worktrees protected)")
        cmd.add_argument("--folder", help="only the checkout holding this path, with no session "
                                          "guard; not with --sessions")
        cmd.add_argument("--config", help=f"config JSON (default {DEFAULT_CONFIG_PATH})")
        cmd.add_argument("--no-fetch", action="store_true", help="skip git fetch --prune")
        if name == "apply":
            cmd.add_argument("--ids", nargs="+", required=True, help="item ids from inventory")
    args = parser.parse_args(argv)
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        # In a container, host worktrees look missing and would be unregistered as stale.
        parser.error("run this on the host, not inside a container")
    folder = None
    if args.folder is not None:
        if args.sessions is not None:
            parser.error("--folder doesn't use the session guard, so it takes no --sessions")
        folder = checkout_root(expand(args.folder))
        if folder is None:
            parser.error(f"not in a git checkout: {args.folder}")
    ctx = Context(config=load_config(args.config), folder=folder,
                  sessions=load_sessions(read_json_arg(args.sessions), protect=[os.getcwd()]),
                  github=GitHub(), docker=Docker(), fetch=not args.no_fetch)
    result = build_inventory(ctx) if args.command == "inventory" else apply(ctx, args.ids)
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
