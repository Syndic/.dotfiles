"""Guard the Galaxy-collection sourcing invariant.

Collections reach an environment from requirements files, never from the
`ansible` package's bundle — two roots on the resolution path produce
duplicate-version warnings. That invariant has three moving parts, each
in a different file and language:

  1. The requirements files themselves (`requirements*.yml` at the repo
     root) — ground truth for what gets installed.
  2. `.devcontainer/post_create.py` — installs both, runtime + dev.
  3. `.github/workflows/tests.yml` — the molecule job installs both.

Plus the scoping asymmetry: `phase2.py` installs the runtime file only,
so a user's machine never downloads molecule's docker-driver collections.

This file also guards the repo-wide pin stance (CLAUDE.md "Dependency
updates") on the dependency surfaces it can read: every
Galaxy collection, every pip requirement and every pyproject.toml
dependency carries an exact version, the tooling installs sync the locked
uv project, and the baseline installs go through `test-requirements.txt`
rather than naming bare packages inline."""

import re
import shlex
import tomllib
from pathlib import Path

import pytest
import yaml
from devcontainer_files import post_create_commands
from repo_yaml import ci_job_runs


REPO_ROOT = Path(__file__).resolve().parents[3]

POST_CREATE = REPO_ROOT / ".devcontainer" / "post_create.py"
TESTS_YML = REPO_ROOT / ".github" / "workflows" / "tests.yml"
PHASE2 = REPO_ROOT / "phase2.py"
PYPROJECT = REPO_ROOT / "pyproject.toml"

# `ansible` as a whole pip requirement, not the `ansible-core` / `ansible-lint`
# prefixes. The negative lookahead is what separates them.
BUNDLE_RE = re.compile(r"(?<![-\w])ansible(?![-\w])")

# `uv sync` flags that choose dependency groups.
_GROUP_FLAGS = ("--group", "--no-group", "--only-group", "--all-groups", "--no-default-groups")


def _requirements_files() -> set:
    """Root-level `requirements*.yml` filenames."""
    return {p.name for p in REPO_ROOT.glob("requirements*.yml")}


def _commands_text(path: Path) -> str:
    """The file's text; for post_create.py, the commands it runs, one per line."""
    if path == POST_CREATE:
        return "\n".join(shlex.join(argv) for argv in post_create_commands())
    return path.read_text()


def _installed_by(path: Path) -> set:
    """Requirements filenames the file passes to `ansible-galaxy ... -r`."""
    return set(
        re.findall(
            r"collection[\"']?,?\s+[\"']?install.*?(requirements[-\w]*\.yml)",
            _commands_text(path),
        )
    )


def _command_lines(path: Path, command: str) -> list:
    """Lines running `command`, minus comments, with backslash continuations folded."""
    text = re.sub(r"\\\n\s*", " ", _commands_text(path))
    return [
        line
        for line in text.splitlines()
        if command in line and not line.lstrip().startswith("#")
    ]


def _pip_install_lines(path: Path) -> list:
    """Lines that install Python packages (pip or uv pip)."""
    return _command_lines(path, "pip install")


def _uv_sync_lines(path: Path) -> list:
    return _command_lines(path, "uv sync")


def _pip_requirements_files() -> list:
    """Root-level pinned pip requirements (`*-requirements.txt`)."""
    return sorted(REPO_ROOT.glob("*-requirements.txt"))


def _requirement(spec: str) -> tuple:
    """(name, exactly pinned) for one requirement string.

    `name` is the requirement up to the first version/extra delimiter, so
    `molecule-plugins[docker]==26.7.15` yields `molecule-plugins`."""
    name = re.split(r"[=<>!~\[;\s]", spec, maxsplit=1)[0].strip()
    return name, bool(re.search(r"(?<![=!<>~])==[^=,;*]+$", spec.strip()))


def _pip_pins(path: Path) -> list:
    """(name, pinned) for each requirement line, comments/blanks dropped."""
    out = []
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            out.append(_requirement(line))
    return out


def _pyproject() -> dict:
    return tomllib.loads(PYPROJECT.read_text())


def _pyproject_requirements() -> dict:
    """{"project" or group name: [requirement string, ...]}."""
    data = _pyproject()
    return {"project": data["project"]["dependencies"], **data["dependency-groups"]}


def _uv_sync_argv(line: str) -> list:
    """The arguments of one `uv sync` command."""
    return shlex.split(line.split("uv sync", 1)[1])


def _group_flags(line: str) -> list:
    """The group-choosing flags of one `uv sync` command."""
    return [arg for arg in _uv_sync_argv(line) if arg.startswith(_GROUP_FLAGS)]


def _collection_entries(path: Path) -> list:
    """(name, pinned) for every entry in a requirements file's `collections:` list.

    A bare-string entry (`- community.general`) names a collection with no version."""
    entries = []
    for entry in yaml.safe_load(path.read_text())["collections"]:
        if isinstance(entry, str):
            entry = {"name": entry}
        entries.append((entry["name"], _exact_version(entry.get("version"))))
    return entries


def _exact_version(version) -> bool:
    """An exact collection version; `*`, a range or no version is not a pin."""
    return re.fullmatch(r"\d+(\.\d+)*", str(version or "")) is not None


def test_repo_declares_a_runtime_and_a_dev_requirements_file() -> None:
    assert _requirements_files() == {"requirements.yml", "requirements-dev.yml"}


def test_every_collection_is_version_pinned() -> None:
    # The repo pins every dependency it can and lets Renovate bump it (see
    # CLAUDE.md "Dependency updates"). An unpinned collection makes a fresh
    # install non-reproducible and can break bootstrap on an upstream release
    # with no repo change — guard against one slipping back in.
    for name in _requirements_files():
        entries = _collection_entries(REPO_ROOT / name)
        assert entries, f"{name}: no collection entries parsed"
        unpinned = [coll for coll, pinned in entries if not pinned]
        assert not unpinned, f"{name}: collections missing a version pin: {unpinned}"


@pytest.mark.parametrize(("version", "exact"), [
    ("14.1.0", True),
    ("5", True),
    ("*", False),
    (">=14.0.0", False),
    ("14.1.*", False),
    ("", False),
    (None, False),
])
def test_exact_version_tells_pins_from_ranges(version, exact: bool) -> None:
    assert _exact_version(version) is exact


def test_every_pip_requirement_is_pinned() -> None:
    # Same stance as the collections above, for the baseline's pip file.
    files = _pip_requirements_files()
    assert files, "no *-requirements.txt files found"
    for path in files:
        pins = _pip_pins(path)
        assert pins, f"{path.name}: no requirements parsed"
        unpinned = [name for name, pinned in pins if not pinned]
        assert not unpinned, f"{path.name}: requirements missing a == pin: {unpinned}"


def test_every_pyproject_dependency_is_an_exact_pin() -> None:
    # uv.lock pins what these pull in; the direct dependencies carry their own
    # `==` so Renovate moves each one in a reviewable PR.
    for section, specs in _pyproject_requirements().items():
        assert specs, f"pyproject.toml {section}: no dependencies"
        loose = [spec for spec in specs if not _requirement(spec)[1]]
        assert not loose, f"pyproject.toml {section}: not an exact == pin: {loose}"


def test_ansible_core_is_an_exact_pin_in_the_default_set() -> None:
    # Every `uv sync` installs [project].dependencies, and an exact pin there
    # stops a lock refresh from moving ansible-core.
    project = [_requirement(spec) for spec in _pyproject()["project"]["dependencies"]]
    assert ("ansible-core", True) in project, "pyproject.toml must declare ansible-core==<version>"


def test_requirement_parse_tells_exact_pins_from_ranges() -> None:
    assert _requirement("ansible-core==2.22.1") == ("ansible-core", True)
    assert _requirement("molecule-plugins[docker]==26.11.0") == ("molecule-plugins", True)
    assert _requirement("pytest>=9") == ("pytest", False)
    assert _requirement("pytest===9.2.0") == ("pytest", False)
    assert _requirement("pytest==9.*,<10") == ("pytest", False)
    assert _requirement("pytest==9.*") == ("pytest", False)


def test_baseline_installs_go_through_requirements_files() -> None:
    # The baseline venv isn't the uv project, so its pip installs must go
    # through the pinned test-requirements.txt (`-r`), never bare package names.
    for path in (POST_CREATE, TESTS_YML):
        lines = _pip_install_lines(path)
        assert lines, f"{path.relative_to(REPO_ROOT)} has no baseline pip install"
        for line in lines:
            assert "-r " in line, (
                f"{path.relative_to(REPO_ROOT)} installs bare packages; move "
                f"them into a pinned *-requirements.txt and use `-r`:\n  "
                f"{line.strip()}"
            )


def test_tooling_installs_sync_the_locked_project() -> None:
    # --locked fails on a stale uv.lock instead of rewriting it. --only-group
    # would drop [project].dependencies, and with them the ansible-core pin.
    for path in (POST_CREATE, TESTS_YML):
        lines = _uv_sync_lines(path)
        assert lines, f"{path.relative_to(REPO_ROOT)} runs no `uv sync`"
        for line in lines:
            argv = _uv_sync_argv(line)
            assert "--locked" in argv, f"{path.relative_to(REPO_ROOT)}: `uv sync` without --locked: {line.strip()}"
            assert "--only-group" not in argv and "--frozen" not in argv, line.strip()


def test_ci_tooling_run_installs_what_the_local_tooling_venv_has() -> None:
    # Locally the tooling run executes in ~/.venv-tooling; the python-tooling
    # job must see the same packages, or a test passes locally and fails in CI.
    venv = _uv_sync_lines(POST_CREATE)
    ci = [line for line in ci_job_runs("python-tooling") if "uv sync" in line]
    assert len(venv) == 1, "expected one `uv sync` in post_create.py"
    assert len(ci) == 1, "expected one `uv sync` in tests.yml's python-tooling job"
    # Both take the default groups, which must be all of them.
    assert _group_flags(ci[0]) == _group_flags(venv[0]) == []
    assert _pyproject()["tool"]["uv"]["default-groups"] == "all"


def test_post_create_installs_every_requirements_file() -> None:
    missing = _requirements_files() - _installed_by(POST_CREATE)
    assert not missing, (
        f".devcontainer/post_create.py does not ansible-galaxy install: "
        f"{sorted(missing)}"
    )


def test_molecule_ci_installs_every_requirements_file() -> None:
    missing = _requirements_files() - _installed_by(TESTS_YML)
    assert not missing, (
        f".github/workflows/tests.yml does not ansible-galaxy install: "
        f"{sorted(missing)}"
    )


def test_phase2_installs_only_the_runtime_requirements_file() -> None:
    # The scoping decision: dev-only collections (molecule's docker driver)
    # must not land on a user's machine during a normal bootstrap.
    # phase2 builds the path from a variable, so match filenames anywhere
    # in the source rather than on the ansible-galaxy invocation.
    named = set(re.findall(r"requirements[-\w]*\.yml", PHASE2.read_text()))
    assert named == {"requirements.yml"}, (
        f"phase2.py should reference only requirements.yml, found: "
        f"{sorted(named)}"
    )


def test_no_consumer_installs_the_full_ansible_bundle() -> None:
    # The regression this whole file exists for: `ansible` ships ~100
    # collections in its own site-packages, which then shadow-or-duplicate
    # whatever ansible-galaxy puts in ~/.ansible/collections. Every place a
    # package can be named is scanned.
    for path in (POST_CREATE, TESTS_YML):
        for line in _pip_install_lines(path):
            assert not BUNDLE_RE.search(line), (
                f"{path.relative_to(REPO_ROOT)} installs the full `ansible` "
                f"bundle; use `ansible-core` and declare collections in a "
                f"requirements file:\n  {line.strip()}"
            )
    for path in _pip_requirements_files():
        bundle = [name for name, _ in _pip_pins(path) if name == "ansible"]
        assert not bundle, f"{path.name} pins the full `ansible` bundle; use `ansible-core`"
    for section, specs in _pyproject_requirements().items():
        bundle = [spec for spec in specs if _requirement(spec)[0] == "ansible"]
        assert not bundle, f"pyproject.toml {section} pins the full `ansible` bundle; use `ansible-core`"
