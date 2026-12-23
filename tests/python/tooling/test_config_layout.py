import configparser
import json
import os
import pkgutil
import re
import shlex
import shutil
import subprocess
import sys
import sysconfig
import textwrap
import tomllib
from pathlib import Path, PurePosixPath

import pytest
import yaml
from repo_yaml import ci_job_runs, load_yaml, loops_over_group_sets, set_facts
from tests_run import image_lines


REPO_ROOT = Path(__file__).resolve().parents[3]

# Built and published by Syndic/unnatural_designs; this repo only consumes it.
_SHARED_BASE_IMAGE = "ghcr.io/syndic/unnatural_designs-devcontainer-base"


def _strings(node) -> list[str]:
    """Every string in a parsed YAML node, keys included, comments dropped."""
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in _strings(k) + _strings(v)]
    if isinstance(node, list):
        return [s for item in node for s in _strings(item)]
    return [node] if isinstance(node, str) else []


def test_site_targets_all_hosts() -> None:
    plays = load_yaml("site.yml")

    assert plays and all(play["hosts"] == "all" for play in plays)


@pytest.mark.parametrize(("loop", "matches"), [
    ("{{ group_sets }}", True),
    ("{{group_sets}}", True),
    ("{{ group_sets | list }}", False),
    ("{{ other }}", False),
    (["purpose", "os"], False),
    (None, False),
])
def test_loops_over_group_sets(loop, matches: bool) -> None:
    assert loops_over_group_sets({} if loop is None else {"loop": loop}) is matches


def _inventory_groups() -> dict:
    return load_yaml("inventory.yml")["all"]["children"]


def test_inventory_defines_personal_and_work_machine_groups() -> None:
    groups = _inventory_groups()

    assert "hosts" in groups["personal"]
    assert "hosts" in groups["work"]


def test_inventory_defines_macos_and_linux_os_groups() -> None:
    """The `os` group set partitions hosts by OS. macOS hosts (laptop24,
    mini18, mini26) live in `macos`; Linux hosts (devbox) live in `linux`.
    Each host is in exactly one group per set — purpose AND os."""
    groups = _inventory_groups()

    assert "hosts" in groups["macos"]
    assert "hosts" in groups["linux"]


def test_group_sets_declares_both_purpose_and_os() -> None:
    """group_sets is the authoritative list of active group sets, iterated
    by every role's `lookup('vars', 'group_<set>_<thing>')` indirection.
    Order matters for concatenation (purpose contribution before os)."""
    group_sets = load_yaml("group_vars/all.yml")["group_sets"]

    assert "purpose" in group_sets and "os" in group_sets
    assert group_sets.index("purpose") < group_sets.index("os"), (
        "group_sets should list purpose before os"
    )


def test_os_group_vars_define_their_layered_contributions() -> None:
    """The `lookup('vars', name)`-based indirection raises on missing
    vars (intentionally, to catch typos). Each group_vars/<group>.yml
    must declare every layered var that a role running on hosts in that
    group might consume. macos hosts run homebrew + macos_defaults;
    linux hosts run homebrew + apt + flatpak."""
    macos = load_yaml("group_vars/macos.yml")
    linux = load_yaml("group_vars/linux.yml")

    # macos.yml: brewfile (path) + macos_defaults vars (lists).
    assert macos["group_os_brewfile"] == "{{ playbook_dir }}/brewfiles/groups/macos.Brewfile"
    assert macos["group_os_macos_defaults"] == []
    assert macos["group_os_dockitems_persist"] == []
    assert macos["group_os_dockitems_remove"] == []

    # linux.yml: brewfile (empty path — filtered by stat step) + apt/flatpak.
    assert linux["group_os_brewfile"] == ""
    assert linux["group_os_apt"] == []
    assert linux["group_os_flatpak"] == []


def test_macos_brewfile_layer_carries_dockutil() -> None:
    """dockutil is macOS-only at the formula level (depends_on :macos).
    It lives in the os-set's macos Brewfile so it can't accidentally
    leak into a Linuxbrew install path."""
    brewfile = (REPO_ROOT / "brewfiles" / "groups" / "macos.Brewfile").read_text()

    assert 'brew "dockutil"' in brewfile


def test_roles_use_lookup_vars_indirection_over_group_sets() -> None:
    """Each role that consumes layered vars should iterate `group_sets`
    via `lookup('vars', ...)` rather than hardcoding `group_purpose_*`.
    Lock in that the indirection is actually in place — a regression
    that hardcodes `group_purpose_<thing>` would still work today (since
    purpose is in group_sets) but would silently drop contributions from
    any future set. The lookups are Jinja inside set_fact values, so they
    are matched as text within the parsed values."""
    for role, layered_var in (
        ("apt", "apt"),
        ("flatpak", "flatpak"),
        ("homebrew", "brewfile"),
        ("macos_defaults", "macos_defaults"),
    ):
        tasks = load_yaml(f"roles/{role}/tasks/main.yml")
        lookup = f"'group_' ~ item ~ '_{layered_var}'"
        resolves = [
            task for task in tasks
            if loops_over_group_sets(task)
            and any(lookup in value for value in _strings(set_facts(task)))
        ]
        assert resolves, (
            f"{role} has no set_fact looking up group_<set>_{layered_var} over group_sets"
        )
        assert not any(f"group_purpose_{layered_var}" in value for value in _strings(tasks)), (
            f"{role} still hardcodes group_purpose_{layered_var}"
        )


def test_brewfile_layering_is_split_across_common_group_and_host_vars() -> None:
    """All-hosts gets common_brewfile; each purpose group gets its own
    group_purpose_brewfile (the set-qualified name; see group_vars/all.yml
    for the naming convention). Scope is encoded as a prefix so vars at the
    same scope sort together alphabetically."""
    all_vars = load_yaml("group_vars/all.yml")

    assert all_vars["common_brewfile"] == "{{ playbook_dir }}/brewfiles/common.Brewfile"
    for group in ("personal", "work"):
        assert load_yaml(f"group_vars/{group}.yml")["group_purpose_brewfile"] == (
            f"{{{{ playbook_dir }}}}/brewfiles/groups/{group}.Brewfile"
        )


def test_macos_defaults_layering_uses_same_prefix_convention() -> None:
    """The macos_defaults role concatenates common + group_purpose + host
    layers for both osx_defaults entries and Dock items. Lock in that each
    scope is seeded as an empty list at the right scope, so an opt-in
    host can just append without first having to define the layer."""
    all_vars = load_yaml("group_vars/all.yml")

    for name in ("common_macos_defaults", "common_dockitems_persist", "common_dockitems_remove"):
        assert all_vars[name] == [], name
    for group in ("personal", "work"):
        group_vars = load_yaml(f"group_vars/{group}.yml")
        for name in (
            "group_purpose_macos_defaults",
            "group_purpose_dockitems_persist",
            "group_purpose_dockitems_remove",
        ):
            assert group_vars[name] == [], f"{group}: {name}"


def test_macos_defaults_role_wires_layered_lists_and_dock() -> None:
    """The role should: (1) compose the three layered sources (common +
    group-set indirection + host) into macos_defaults_resolved, (2) loop
    osx_defaults over it, (3) import geerlingguy.mac.dock behind
    macos_defaults_configure_dock, and (4) honor the
    macos_defaults_extras_script shell escape hatch."""
    tasks = load_yaml("roles/macos_defaults/tasks/main.yml")

    composed = [set_facts(t)["macos_defaults_resolved"] for t in tasks
                if "macos_defaults_resolved" in set_facts(t)]
    assert len(composed) == 1, "expected one set_fact of macos_defaults_resolved"
    for layer in ("common_macos_defaults", "macos_defaults_group_layer", "host_macos_defaults"):
        assert layer in composed[0], f"macos_defaults_resolved doesn't compose {layer}"

    assert any(
        "community.general.osx_defaults" in t and t.get("loop") == "{{ macos_defaults_resolved }}"
        for t in tasks
    ), "no osx_defaults task loops over macos_defaults_resolved"

    dock = [t for t in tasks
            if (t.get("ansible.builtin.import_role") or {}).get("name") == "geerlingguy.mac.dock"]
    assert len(dock) == 1, "expected one import_role of geerlingguy.mac.dock"
    when = dock[0].get("when", "")
    conditions = when if isinstance(when, list) else [when]
    assert any("macos_defaults_configure_dock" in c for c in conditions), (
        "the dock import isn't gated on macos_defaults_configure_dock"
    )

    assert any(
        (t.get("ansible.builtin.command") or {}).get("cmd") == "{{ macos_defaults_extras_script }}"
        for t in tasks
    ), "no task runs macos_defaults_extras_script"


def _renovate_config() -> dict:
    """renovate.json is consumed only by Mend-hosted Renovate, so nothing
    else in CI would catch a syntax error — the first symptom would be
    silently stalled dependency updates. Parsing it here is the gate."""
    return json.loads((REPO_ROOT / "renovate.json").read_text())


_CATCH_ALL_GROUP = "all non-major dependencies"


def _matches_minor_or_patch(rule: dict) -> bool:
    """No `matchUpdateTypes` means the rule matches every update type."""
    types = rule.get("matchUpdateTypes")
    return types is None or bool({"minor", "patch"} & set(types))


def _catch_all_index(rules: list) -> int:
    """The minor/patch catch-all, keyed on its groupName: the base-image digest
    rule shares that groupName but matches only digests."""
    matches = [
        i
        for i, r in enumerate(rules)
        if r.get("groupName") == _CATCH_ALL_GROUP and _matches_minor_or_patch(r)
    ]
    assert len(matches) == 1, f"expected exactly one minor/patch catch-all, found {len(matches)}"
    return matches[0]


# `uses: owner/repo[/path]@<40-hex sha> # v<major>.<minor>.<patch>`. The version
# comment is what Renovate reads to compute the next update, so all three
# components are required — see the assertion's docstring.
_PINNED_USES_RE = re.compile(
    r"uses:\s+(?P<action>[\w.-]+/[\w./-]+)@(?P<ref>\S+)(?:\s+#\s*(?P<version>\S+))?"
)
_FULL_SEMVER_RE = re.compile(r"^v?\d+\.\d+\.\d+$")

# The one `uses:` that floats by design; renovate.json carries the matching
# `pinDigests: false` carve-out. See CLAUDE.md "Lock regeneration on Renovate PRs".
_UNPINNED_ACTION_ALLOWLIST = {"Syndic/unnatural_designs/.github/actions/commit-file-via-app"}


def test_workflow_actions_are_sha_pinned_to_full_semver() -> None:
    """Every `uses:` must be a 40-hex commit SHA with a full three-component
    version comment.

    The SHA is what Actions resolves — a tag is mutable, a commit is not.
    The comment must carry all three components because a bare-major comment
    (`# v7`) tracks the floating `v7` tag: every `v7.x` release then moves the
    SHA under a fixed version string, which Renovate reports as a `digest`
    update and which renovate.json's catch-all deliberately does not batch.
    Routine upgrades would arrive wearing a supply-chain signal's clothing.

    This can't self-heal — under `helpers:pinGitHubActionDigestsToSemver`'s
    versioning regex, minor and patch are optional, so `v7` and `v7.0.0`
    compare equal and Renovate never offers the rewrite. A hand-written `@v7`
    stays wrong until a human notices, which is why this is a test."""
    workflows = sorted((REPO_ROOT / ".github" / "workflows").glob("*.yml"))
    assert workflows, "no workflows found — did the path move?"

    problems = []
    seen = 0
    for workflow in workflows:
        for lineno, line in enumerate(workflow.read_text().splitlines(), start=1):
            match = _PINNED_USES_RE.search(line)
            if not match:
                continue
            seen += 1
            action, ref, version = match.group("action", "ref", "version")
            if action in _UNPINNED_ACTION_ALLOWLIST:
                continue
            where = f"{workflow.name}:{lineno} {action}"
            if not re.fullmatch(r"[0-9a-f]{40}", ref):
                problems.append(f"{where} is not pinned to a 40-hex SHA (got @{ref})")
            elif version is None:
                problems.append(f"{where} has no `# <version>` comment")
            elif not _FULL_SEMVER_RE.match(version):
                problems.append(f"{where} comment `# {version}` is not full semver (want vX.Y.Z)")

    assert not problems, "\n".join(problems)
    assert seen >= len(workflows), "regex matched suspiciously few `uses:` lines"


def test_renovate_pins_action_digests_to_semver() -> None:
    """The preset is what keeps the version comments accurate through
    updates. Without it the pins are still valid but go stale silently."""
    assert "helpers:pinGitHubActionDigestsToSemver" in _renovate_config()["extends"]


def test_renovate_exempts_the_floating_cross_repo_action() -> None:
    """The allowlisted `@main` action needs a matching carve-out, or the
    preset's `pinDigests: true` would SHA-pin it and quietly reverse a
    documented decision. (Renovate does pin branch refs, not just tags — it
    routes them to the github-digest datasource.)"""
    rules = _renovate_config()["packageRules"]
    carve_outs = [rule for rule in rules if rule.get("pinDigests") is False]

    assert len(carve_outs) == 1, "expected exactly one pinDigests carve-out"
    patterns = set(carve_outs[0]["matchPackageNames"])
    # Renovate's github-actions manager strips the subpath: an action at
    # `owner/repo/some/path@ref` gets packageName `owner/repo`. Match on that.
    for allowed in _UNPINNED_ACTION_ALLOWLIST:
        owner_repo = "/".join(allowed.split("/")[:2])
        assert owner_repo in patterns, f"carve-out {patterns} doesn't cover {owner_repo}"


def test_renovate_batches_non_major_updates_in_one_group() -> None:
    """The catch-all that collapses routine minor/patch bumps into a single
    PR. See CLAUDE.md "Dependency updates" for why the axis is update type, and
    why digest is excluded from the catch-all by default (a moving digest on an
    immutable version tag is a re-tag — a supply-chain signal that deserves
    its own PR)."""
    rules = _renovate_config()["packageRules"]
    catch_all = rules[_catch_all_index(rules)]

    assert sorted(catch_all.get("matchUpdateTypes", [])) == ["minor", "patch"]


def test_renovate_batches_floating_base_image_digests() -> None:
    """The three base images pinned to a floating tag + digest (see CLAUDE.md
    "Base image pins") get their digest updates funneled into the same batch
    as routine bumps — on a floating tag a moving digest IS the update
    mechanism, so a solo PR per digest would be noise. The rule must share the
    catch-all's groupName and be scoped to digest updates on exactly those
    packages, so an immutable-tag image elsewhere still gets the default
    solo-PR treatment."""
    rules = _renovate_config()["packageRules"]
    digest_rules = [
        rule
        for rule in rules
        if rule.get("matchUpdateTypes") == ["digest"]
        and rule.get("groupName") == _CATCH_ALL_GROUP
    ]

    assert len(digest_rules) == 1, "expected exactly one base-image digest-batching rule"
    assert digest_rules[0]["matchDatasources"] == ["docker"]
    assert set(digest_rules[0]["matchPackageNames"]) == {
        "geerlingguy/docker-debian12-ansible",
        _SHARED_BASE_IMAGE,
        "debian",
    }


def test_devcontainer_from_shared_base_image_with_tag_and_digest() -> None:
    """The base image is what brings the container-side plumbing, so the `FROM` is what
    proves it lands. The digest makes the pull reproducible; the tag is what Renovate's
    docker manager compares against — without it the digest is pinned forever."""
    dockerfile = (REPO_ROOT / ".devcontainer" / "Dockerfile").read_text()
    from_lines = [line.strip() for line in dockerfile.splitlines() if line.startswith("FROM ")]

    assert len(from_lines) == 1, f"expected one FROM, got {from_lines}"
    pattern = rf"^FROM {re.escape(_SHARED_BASE_IMAGE)}:\S+@sha256:[0-9a-f]{{64}}$"
    assert re.match(pattern, from_lines[0]), f"needs the shared image with tag and digest: {from_lines[0]}"


def _shell_statements(text: str) -> list[str]:
    """Statements of a shell script with backslash continuations joined, comments,
    blank lines and `set` options dropped."""
    joined = re.sub(r"\\\n\s*", " ", text)
    return [
        line.strip()
        for line in joined.splitlines()
        if line.strip() and not line.strip().startswith(("#", "set "))
    ]


def test_devcontainer_hooks_run_the_base_image_plumbing_first_and_fail_loud() -> None:
    """Both lifecycle hooks call the base image's dispatcher before any other command —
    everything after it runs git against the worktree, which resolves only once the
    dispatcher has bridged the common dir — and pass PLUMBING_REQUIRE_GIT_CHECKOUT=1 on
    that same command: this repo's policy that a workspace with no git common dir is a
    bootstrap failure. Plain `name="..."` assignments may precede it."""
    dispatcher = "/usr/local/bin/devcontainer-plumbing "
    # A bare word, or a whole quoted command substitution like `here="$(cd … && pwd)"`.
    assignment = re.compile(r'^[A-Za-z_]\w*=(?:\S+|"\$\(.*\)")$')
    for hook, verb in (("post-create.sh", "post-create"), ("post-start.sh", "post-start")):
        statements = _shell_statements((REPO_ROOT / ".devcontainer" / hook).read_text())
        first = next((st for st in statements if not assignment.match(st)), "")
        prefix, found, args = first.partition(dispatcher)

        assert found and args == verb, f"{hook}: first command isn't `devcontainer-plumbing {verb}`: {first!r}"
        assert re.search(r"(?:^|\s)PLUMBING_REQUIRE_GIT_CHECKOUT=1(?:\s|$)", prefix), (
            f"{hook}: the dispatcher call doesn't set PLUMBING_REQUIRE_GIT_CHECKOUT=1"
        )


def test_devcontainer_binds_ssh_files_with_the_intended_writability() -> None:
    """known_hosts is writable so a host accepted in-container writes through to the host;
    allowed_signers is read-only because nothing should write the trust set. Both bind from
    the `.host-*` symlinks initialize.sh writes, so devcontainer.json names no host path."""
    config = (REPO_ROOT / ".devcontainer" / "devcontainer.json").read_text()
    mounts = re.findall(r'"(source=[^"]+)"', config)
    by_target = {
        dict(part.split("=", 1) for part in m.split(",") if "=" in part)["target"]: m for m in mounts
    }

    known_hosts = by_target["/home/vscode/.ssh/known_hosts"]
    signers = by_target["/home/vscode/.ssh/allowed_signers"]
    assert "/.devcontainer/.host-known-hosts," in known_hosts
    assert "readonly" not in known_hosts.split(",")
    assert "/.devcontainer/.host-allowed-signers," in signers
    assert "readonly" in signers.split(",")


_SMOKE_REFUSES_GH = re.compile(r"^( *)if command -v gh >/dev/null; then$.*?^\1fi$", re.MULTILINE | re.DOTALL)


@pytest.mark.parametrize("with_gh", [False, True])
def test_devcontainer_smoke_test_refuses_gh(tmp_path: Path, with_gh: bool) -> None:
    """The smoke test fails when `gh` is on the image's PATH (CLAUDE.md "Use the devcontainer
    for dev tooling"). Run against a PATH this test controls, so the runner's own `gh`
    decides nothing, and found by its code rather than its comment."""
    if with_gh:
        gh = tmp_path / "gh"
        gh.write_text("#!/bin/sh\n")
        gh.chmod(0o755)

    block = _SMOKE_REFUSES_GH.search((REPO_ROOT / ".github" / "workflows" / "devcontainer.yml").read_text())
    assert block is not None, "devcontainer.yml's smoke test no longer refuses gh"
    bash = shutil.which("bash")  # resolved up front: the PATH below doesn't carry it
    assert bash is not None
    done = subprocess.run(
        [bash, "-euo", "pipefail", "-c", textwrap.dedent(block.group(0))],
        capture_output=True,
        text=True,
        env={"PATH": str(tmp_path)},
    )

    if with_gh:
        assert done.returncode != 0
        assert "belongs on the host" in done.stderr
    else:
        assert done.returncode == 0, done.stderr


def test_renovate_custom_manager_tracks_molecule_images() -> None:
    """molecule.yml is parsed by no built-in Renovate manager, so without a
    customManager the pinned digests would never refresh and the scenarios
    would silently rot on a fixed image. Assert the manager exists and its
    matchStrings capture the four groups Renovate needs to resolve and rewrite
    a digest: datasource, depName, currentValue (the tag), currentDigest.

    Also assert versioningTemplate is `docker`. A customManager with no
    versioning capture group and no versioningTemplate defaults to
    `semver-coerced` (per Renovate's regex-manager docs), and the `latest`
    tag can't be coerced to semver — which silently suppresses the digest
    update while the dashboard still lists the dependency as detected. That
    failure shipped in #106 and was caught by the #107 canary; this assertion
    is the regression guard."""
    managers = _renovate_config()["customManagers"]
    molecule_mgrs = [
        m for m in managers if any("molecule" in p for p in m.get("managerFilePatterns", []))
    ]

    assert len(molecule_mgrs) == 1, "expected one molecule.yml customManager"
    manager = molecule_mgrs[0]
    match_string = manager["matchStrings"][0]
    for group in ("?<datasource>", "?<depName>", "?<currentValue>", "?<currentDigest>"):
        assert group in match_string, f"matchStrings missing capture group {group}"
    # No `versioning` capture group in the regex, so the template is the only
    # source — it must be set, and to docker. The customManager default is
    # `semver-coerced`, which is the wrong scheme for a docker image tag (a bare
    # `latest` is not a semver version). See CLAUDE.md "Base image pins".
    assert "?<versioning>" not in match_string, (
        "unexpected versioning capture group — the assertion below assumes the template is authoritative"
    )
    assert manager.get("versioningTemplate") == "docker", (
        "molecule customManager must set versioningTemplate=docker; the customManager "
        "default semver-coerced is the wrong scheme for a docker image tag"
    )


def _molecule_scenario_files() -> list:
    return sorted((REPO_ROOT / "roles").glob("*/molecule/*/molecule.yml"))


def _molecule_image_lines():
    """Yield (relpath, lineno, prev_line, image_ref) for every `image:` line in
    the molecule scenarios, via the parser tests/run's pre-pull also uses."""
    for scenario in _molecule_scenario_files():
        for line in image_lines(scenario):
            yield scenario.relative_to(REPO_ROOT), line.lineno, line.prev, line.ref


def test_molecule_base_images_are_digest_pinned() -> None:
    """Every registry-pulled molecule image must carry a @sha256 digest, and
    every digest-pinned line must sit under a `# renovate:` annotation the
    customManager keys on (an unannotated pin would freeze forever). The
    homebrew scenarios are exempt — they reference a locally-built
    `:local` tag, not a registry image."""
    rows = list(_molecule_image_lines())
    assert rows, "no molecule image lines found — did the layout move?"

    problems = []
    for rel, lineno, prev, image in rows:
        if image.endswith(":local"):
            continue  # locally-built homebrew base, not registry-pulled
        if "@sha256:" not in image:
            problems.append(f"{rel}:{lineno} registry image not digest-pinned: {image}")
        elif "# renovate:" not in prev:
            problems.append(f"{rel}:{lineno} digest pin lacks a preceding `# renovate:` annotation")

    assert not problems, "\n".join(problems)


def test_molecule_platform_names_are_unique_across_scenarios() -> None:
    """tests/run runs scenarios concurrently, and a platform `name:` is the
    docker container name — two scenarios sharing one would collide. See
    CLAUDE.md "Tests"."""
    owners: dict = {}
    for scenario in _molecule_scenario_files():
        rel = scenario.relative_to(REPO_ROOT)
        platforms = yaml.safe_load(scenario.read_text()).get("platforms")
        assert platforms, f"{rel} has no platforms"
        for platform in platforms:
            owners.setdefault(platform["name"], []).append(str(rel))
    dupes = {n: paths for n, paths in owners.items() if len(paths) > 1}
    assert not dupes, f"platform names shared across scenarios: {dupes}"


def _is_builtin_callback(name: str) -> bool:
    # Collections can drop plugins (community.general 12 removed `yaml`);
    # ansible-core's own callbacks are the only ones a bare host always has.
    short = name.removeprefix("ansible.builtin.")
    return "." not in short and short in _ansible_core_callbacks()


def _ansible_core_callbacks() -> set:
    import ansible.plugins.callback as callbacks

    return {m.name for m in pkgutil.iter_modules(callbacks.__path__)}


def _root_ansible_defaults() -> configparser.SectionProxy:
    cfg = configparser.ConfigParser()
    cfg.read(REPO_ROOT / "ansible.cfg")
    return cfg["defaults"]


def _molecule_ansible_defaults():
    for scenario in _molecule_scenario_files():
        data = yaml.safe_load(scenario.read_text())
        options = data.get("provisioner", {}).get("config_options", {})
        yield scenario.relative_to(REPO_ROOT), options.get("defaults", {})


@pytest.mark.parametrize(
    "name, builtin",
    [
        ("default", True),
        ("minimal", True),
        ("ansible.builtin.default", True),
        ("ansible.builtin.minimal", True),
        ("yaml", False),
        ("ansible.builtin.yaml", False),
        ("community.general.yaml", False),
    ],
)
def test_is_builtin_callback(name: str, builtin: bool) -> None:
    assert _is_builtin_callback(name) is builtin


def test_ansible_cfg_stdout_callback_is_builtin() -> None:
    """A collection callback can be removed under a bare host's playbook run,
    which then fails before the first task. See CLAUDE.md "Lint"."""
    defaults = _root_ansible_defaults()
    callback = defaults.get("stdout_callback", "default")

    assert _is_builtin_callback(callback), callback
    assert defaults.get("callback_result_format") == "yaml"


_SMOKE_PLAYBOOK = """\
- hosts: localhost
  gather_facts: false
  tasks:
    - ansible.builtin.debug:
        msg: {smoke: [1, 2]}
"""


@pytest.mark.parametrize("bootstrap", [False, True], ids=["repo-cwd", "bootstrap"])
def test_ansible_playbook_runs_under_the_root_config(tmp_path: Path, bootstrap: bool) -> None:
    """Load ansible.cfg the two ways real runs do: by cwd from the repo root,
    and via ANSIBLE_CONFIG from elsewhere (phase2/uninstall). A config that
    ansible-core rejects fails before the first task. See CLAUDE.md "Lint"."""
    playbook = tmp_path / "smoke.yml"
    playbook.write_text(_SMOKE_PLAYBOOK)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANSIBLE_")}
    if bootstrap:
        env["ANSIBLE_CONFIG"] = str(REPO_ROOT / "ansible.cfg")
    binary = Path(sysconfig.get_path("scripts")) / "ansible-playbook"

    result = subprocess.run(
        [str(binary), "-i", "localhost,", "-c", "local", str(playbook)],
        cwd=tmp_path if bootstrap else REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    # callback_result_format=yaml took effect (JSON would print `"msg": {`).
    assert re.search(r"^\s+smoke:$", result.stdout, re.MULTILINE), result.stdout


def test_molecule_scenarios_mirror_the_root_result_format() -> None:
    """Molecule generates its own ansible.cfg, so the root one never reaches a
    scenario; each repeats the result format. See CLAUDE.md "Lint"."""
    want = _root_ansible_defaults().get("callback_result_format")
    rows = list(_molecule_ansible_defaults())
    assert rows, "no molecule scenarios found — did the layout move?"

    problems = []
    for rel, defaults in rows:
        if defaults.get("callback_result_format") != want:
            problems.append(f"{rel}: callback_result_format is not {want!r}")
        callback = defaults.get("stdout_callback", "default")
        if not _is_builtin_callback(callback):
            problems.append(f"{rel}: stdout_callback {callback!r} is not built in")

    assert not problems, "\n".join(problems)


def test_ci_pulls_the_homebrew_image_tag_the_publish_workflow_pushes() -> None:
    """tests/run pulls MOLECULE_HOMEBREW_IMAGE_REPO at image_tag.py's tag, so
    the publish workflow must push that repo under that tag. See CLAUDE.md
    "Homebrew molecule scenarios"."""
    tests_yml = load_yaml(".github/workflows/tests.yml")
    publish = load_yaml(".github/workflows/publish-molecule-images.yml")

    repo = tests_yml["jobs"]["molecule"]["env"].get("MOLECULE_HOMEBREW_IMAGE_REPO")
    assert repo, "tests.yml's molecule job no longer sets MOLECULE_HOMEBREW_IMAGE_REPO"
    # tests/run appends the tag; one here would produce `repo:tag:tag`.
    assert ":" not in repo.rsplit("/", 1)[-1], f"repo carries a tag: {repo}"

    steps = [step for job in publish["jobs"].values() for step in job["steps"]]
    metadata = [s for s in steps if s.get("uses", "").startswith("docker/metadata-action@")]
    assert len(metadata) == 1, "publish workflow needs one docker/metadata-action step"
    owner = repo.split("/")[1]
    images = metadata[0]["with"]["images"]
    assert images.replace("${{ steps.owner.outputs.value }}", owner) == repo

    tags = metadata[0]["with"]["tags"].splitlines()
    assert "type=raw,value=${{ steps.image-tag.outputs.value }}" in tags
    image_tag = [s for s in steps if s.get("id") == "image-tag"]
    assert len(image_tag) == 1
    assert shlex.split(image_tag[0]["run"]) == [
        "python3", "roles/homebrew/molecule/image_tag.py", ">>", "$GITHUB_OUTPUT",
    ]


def test_molecule_ci_prepulls_images_before_the_installs() -> None:
    """The background pull only saves time if it starts before the
    `uv sync` it overlaps. See CLAUDE.md "Tests"."""
    runs = ci_job_runs("molecule")
    pull = "./tests/run pull ${{ matrix.role }}"
    pulls = [i for i, run in enumerate(runs) if run.startswith(pull)]
    installs = [i for i, run in enumerate(runs) if run.startswith("uv sync")]
    assert pulls, "molecule job no longer pre-pulls images"
    assert installs, "molecule job's uv sync step moved"
    assert pulls[0] < installs[0]
    # The trailing `&` is shell, so it's matched as text inside the run: value.
    assert runs[pulls[0]].rstrip().endswith("&"), "pre-pull must run in the background"


# Manifest media types: a multi-platform *index* (manifest list) vs a
# single-arch *child* image manifest.
_INDEX_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
    }
)
_CHILD_MEDIA_TYPES = frozenset(
    {
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    }
)


def _docker_hub_manifest_media_type(repo: str, digest: str) -> str:
    """Return the manifest media type a Docker Hub digest points at, via an
    anonymous pull token. Raises on any network/registry error — the caller
    turns that into a skip so offline runs don't fail."""
    import json
    import urllib.request

    accept = ", ".join(_INDEX_MEDIA_TYPES | _CHILD_MEDIA_TYPES)
    token_url = (
        "https://auth.docker.io/token"
        f"?service=registry.docker.io&scope=repository:{repo}:pull"
    )
    token = json.load(urllib.request.urlopen(token_url, timeout=10))["token"]
    req = urllib.request.Request(
        f"https://registry-1.docker.io/v2/{repo}/manifests/{digest}",
        headers={"Authorization": f"Bearer {token}", "Accept": accept},
        method="HEAD",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.headers["Content-Type"]


def test_molecule_images_pin_index_not_child_digest() -> None:
    """Each molecule pin must be a multi-platform *index* digest, not a
    single-arch *child*.

    Renovate perpetuates whichever kind the pin already is: its docker
    datasource reads the current digest's architecture, and if it finds one
    (a child) it re-pins the same-arch child on every future bump; if it finds
    none (an index) it tracks the index. So a child pin silently locks the
    scenarios to one architecture forever — an amd64 child fails
    `exec format error` on an arm64 host with no emulation (e.g. a dev's
    Apple-Silicon devcontainer). A plain "is it @sha256-pinned?" check passes
    a child digest, which is exactly how the #107 canary degraded these pins;
    this classifies the digest against the registry to catch it.

    Network-dependent by necessity (the kind can't be told from the digest
    string), so it skips cleanly offline; CI has network and enforces it."""
    import pytest

    checked = 0
    for rel, lineno, _prev, image in _molecule_image_lines():
        if "@sha256:" not in image:
            continue  # :local or unpinned — covered by the digest-pin test
        ref, digest = image.split("@", 1)
        repo = ref.rsplit(":", 1)[0]  # strip the tag, keep owner/name
        try:
            media_type = _docker_hub_manifest_media_type(repo, digest)
        except Exception as err:  # noqa: BLE001 — any failure means "can't verify now"
            pytest.skip(f"registry unreachable ({err!r}); skipping index-digest check")
        assert media_type in _INDEX_MEDIA_TYPES, (
            f"{rel}:{lineno} pins a {'child' if media_type in _CHILD_MEDIA_TYPES else 'non-index'} "
            f"digest ({media_type}); molecule pins must be the multi-platform index digest so "
            f"Renovate keeps tracking the index and each host selects its own arch"
        )
        checked += 1

    assert checked, "no digest-pinned molecule images were checked — did the layout move?"


def _is_carve_out(rule: dict) -> bool:
    """A grouping rule the catch-all would overwrite if it came first."""
    if rule.get("groupName") in (None, _CATCH_ALL_GROUP):
        return False
    return _matches_minor_or_patch(rule)


def _misordered_carve_outs(rules: list) -> list:
    """Carve-outs placed ahead of the catch-all."""
    catch_all = _catch_all_index(rules)
    return [r["groupName"] for r in rules[:catch_all] if _is_carve_out(r)]


def test_renovate_carve_outs_follow_the_catch_all() -> None:
    """Last matching rule wins, so a carve-out ahead of the catch-all is
    overwritten by it and its updates go silently back into the batch. See
    CLAUDE.md "Dependency updates"."""
    misordered = _misordered_carve_outs(_renovate_config()["packageRules"])

    assert misordered == [], (
        f"{misordered} sit ahead of the catch-all, which overrides them for minor/patch "
        "updates. Move a carve-out after it. A rule that should group only majors and "
        "leave minor/patch to the batch says so with `matchUpdateTypes: [\"major\"]`."
    )


def test_renovate_carves_python_minors_out_of_the_batch() -> None:
    """A Python minor can outrun the pinned tooling; see CLAUDE.md
    "Dependency updates"."""
    rules = [
        r
        for r in _renovate_config()["packageRules"]
        if r.get("groupName") == "Python language version"
    ]

    assert len(rules) == 1
    assert rules[0]["matchDepNames"] == ["python"]
    assert rules[0]["matchUpdateTypes"] == ["minor"], "patches stay in the batch"


def test_renovate_carves_pre_1_0_minors_out_of_the_batch() -> None:
    """Under 0.x semver the minor is the breaking bump; see CLAUDE.md
    "Dependency updates". The regex must catch both a bare docker tag (uv)
    and a `v`-prefixed action tag, and nothing at 1.0 or above."""
    rules = [
        r
        for r in _renovate_config()["packageRules"]
        if r.get("groupName") == "pre-1.0 minor updates"
    ]

    assert len(rules) == 1
    assert rules[0]["matchUpdateTypes"] == ["minor"], "patches stay in the batch"
    pattern = rules[0]["matchCurrentVersion"]
    assert pattern.startswith("/") and pattern.endswith("/"), "Renovate regex form is /…/"
    regex = re.compile(pattern[1:-1])
    for version in ("0.13.6", "v0.3.1900000450"):
        assert regex.search(version), f"{pattern} misses {version}"
    for version in ("1.0.0", "v10.2.0", "20.1.0"):
        assert not regex.search(version), f"{pattern} wrongly matches {version}"


def test_renovate_carves_ansible_core_minors_out_of_the_batch() -> None:
    """ansible-core's 2.X.0 is its major release; see CLAUDE.md
    "Dependency updates"."""
    rules = _renovate_config()["packageRules"]
    assert len([r for r in rules if "ansible-core" in r.get("matchPackageNames", [])]) == 1

    dep = {"depName": "ansible-core", "packageName": "ansible-core", "currentValue": "==2.22.1"}
    groups = {"minor": "ansible-core release", "patch": _CATCH_ALL_GROUP, "major": None}
    for update_type, group in groups.items():
        placed = _renovate_group_for(rules, {**dep, "updateType": update_type})
        assert placed == (True, group), f"{update_type}: {placed}"


def test_precommit_hooks_run_the_pinned_venv_tools() -> None:
    """A remote `repo:` + `rev:` hook builds its own env, pinned apart from
    pyproject.toml's groups (and with ansible-core unpinned), so local and CI
    lint drift. Every hook must run as a local `language: system` hook instead,
    and every tool the lint group pins must have one. See CLAUDE.md "Lint"."""
    lint_group = _pyproject()["dependency-groups"]["lint"]
    tools = [re.match(r"[\w.-]+", spec).group(0) for spec in lint_group]
    assert tools, "no pins parsed from pyproject.toml's lint group"

    hooks = _precommit_hook_configs()
    for tool in tools:
        assert tool in hooks, f"no pre-commit hook for {tool}"
    for hook_id, hook in hooks.items():
        assert hook["repo"] == "local", f"{hook_id} hook comes from {hook['repo']}, not the venv"
        assert hook["language"] == "system", f"{hook_id} hook must be `language: system`"


_CATCH_ALL_RULE = {"matchUpdateTypes": ["minor", "patch"], "groupName": _CATCH_ALL_GROUP}
_LATE_MINOR = {"matchUpdateTypes": ["minor"], "groupName": "late"}


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        pytest.param(
            [{"matchUpdateTypes": ["minor"], "groupName": "early"}, _CATCH_ALL_RULE],
            ["early"],
            id="minor-ahead",
        ),
        pytest.param(
            [{"matchDepNames": ["x"], "groupName": "untyped"}, _CATCH_ALL_RULE],
            ["untyped"],
            id="untyped-ahead",
        ),
        pytest.param(
            [{"matchUpdateTypes": ["major"], "groupName": "majors"}, _CATCH_ALL_RULE, _LATE_MINOR],
            [],
            id="major-only-ahead-is-fine",
        ),
        pytest.param(
            [
                {"matchUpdateTypes": ["digest"], "groupName": _CATCH_ALL_GROUP},
                _CATCH_ALL_RULE,
                _LATE_MINOR,
            ],
            [],
            id="joining-the-batch-is-not-a-carve-out",
        ),
        pytest.param(
            [_CATCH_ALL_RULE, {"matchManagers": ["x"], "pinDigests": False}],
            [],
            id="no-carve-out",
        ),
        pytest.param(
            [{"matchUpdateTypes": ["patch", "minor"], "groupName": _CATCH_ALL_GROUP}, _LATE_MINOR],
            [],
            id="catch-all-types-in-any-order",
        ),
        pytest.param(
            [_CATCH_ALL_RULE, {"matchUpdateTypes": ["minor", "patch"], "groupName": "late"}],
            [],
            id="minor-and-patch-carve-out-is-not-a-catch-all",
        ),
    ],
)
def test_misordered_carve_outs(rules: list, expected: list) -> None:
    assert _misordered_carve_outs(rules) == expected


def test_misordered_carve_outs_requires_a_catch_all() -> None:
    with pytest.raises(AssertionError):
        _misordered_carve_outs([_LATE_MINOR])


def test_renovate_catch_all_does_not_group_majors() -> None:
    """Majors must fall through to their own branch so a breaking bump is
    never buried in a batch of routine ones."""
    rules = _renovate_config()["packageRules"]

    for rule in rules:
        assert "major" not in rule.get("matchUpdateTypes", []), (
            f"rule {rule.get('groupName') or rule.get('description')!r} groups major updates"
        )


def test_host_brewfiles_live_under_brewfiles_hosts() -> None:
    for host_name in ("laptop24", "mini18", "mini26"):
        assert load_yaml(f"host_vars/{host_name}.yml")["host_brewfile"] == (
            f"{{{{ playbook_dir }}}}/brewfiles/hosts/{host_name}.Brewfile"
        )


def test_homebrew_image_tag_covers_everything_the_build_reads() -> None:
    """image_tag.py hashes only the Dockerfile, so the build must read
    nothing else from its context — a COPY'd file edited in a PR would
    otherwise keep main's tag and test main's image. Any `--mount` counts:
    a bare one defaults to a bind of the context."""
    dockerfile = REPO_ROOT / "roles" / "homebrew" / "molecule" / "Dockerfile"
    reads = [
        line
        for line in dockerfile.read_text().splitlines()
        if not line.lstrip().startswith("#")
        and (re.match(r"\s*(COPY|ADD)\b", line, re.IGNORECASE) or "--mount" in line)
    ]
    assert not reads, f"extend image_tag.py to hash these inputs too: {reads}"


def test_ci_baseline_python_matches_the_devcontainer() -> None:
    """CI's baseline venv is built on the same frozen 3.9 patch as the
    devcontainer's ~/.venv-baseline. See CLAUDE.md "Python 3.9 pin"."""
    tests_yml = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text()
    post_create = (REPO_ROOT / ".devcontainer" / "post-create.sh").read_text()

    ci = re.findall(r"uv venv --no-project --python (\S+) \S*venv-baseline", tests_yml)
    devcontainer = re.findall(r"^baseline_python='([^']*)'$", post_create, re.MULTILINE)

    assert len(ci) == 1, "expected one baseline `uv venv --python` in tests.yml"
    assert len(devcontainer) == 1, "expected one `baseline_python='…'` assignment in post-create.sh"
    assert re.fullmatch(r"3\.9\.\d+", devcontainer[0])
    assert ci == devcontainer
    assert re.search(r'uv venv --no-project --python "\$baseline_python" \S*venv-baseline', post_create), (
        "post-create.sh's baseline venv isn't built from $baseline_python"
    )


def test_devcontainer_installs_every_venv_python_before_the_parallel_builds() -> None:
    """post-create.sh fetches every venv's interpreter in one top-level, foreground
    `uv python install --no-bin` before backgrounding the venv builds: each `uv venv
    --python`, and the `uv sync` that builds the project venv on .python-version's.
    See CLAUDE.md "Python 3.9 pin"."""
    text = (REPO_ROOT / ".devcontainer" / "post-create.sh").read_text()
    statements = _shell_statements(text)
    assignments = {
        name: value for name, _, value in re.findall(r"""^([A-Za-z_]\w*)=(['"])(.*)\2$""", text, re.MULTILINE)
    }

    def resolve(arg: str) -> str:
        name = re.fullmatch(r"\$\{?(\w+)\}?", arg)
        if not name:
            return arg
        assert name.group(1) in assignments, f"post-create.sh: ${name.group(1)} isn't a plain quoted assignment"
        value = assignments[name.group(1)]
        # A version read from a repo file, e.g. "$(cat "$repo_root/.python-version")".
        if read := re.fullmatch(r'\$\(cat "\$repo_root/([^"]+)"\)', value):
            return (REPO_ROOT / read.group(1)).read_text().strip()
        return value

    def venv_python(st: str) -> str:
        argv = shlex.split(st)
        for i, arg in enumerate(argv):
            if arg in ("--python", "-p") and i + 1 < len(argv):
                return argv[i + 1]
            if arg.startswith("--python="):
                return arg.partition("=")[2]
        raise AssertionError(f"post-create.sh: can't find the interpreter in {st!r}")

    builders: set[str] = set()
    venv_pythons = set()
    installs = []
    current = None
    for i, st in enumerate(statements):
        if opened := re.fullmatch(r"(\w+)\(\)\s*\{", st):
            current = opened.group(1)
        elif st == "}":
            current = None
        elif st.startswith("uv venv "):
            venv_pythons.add(resolve(venv_python(st)))
            if current:
                builders.add(current)
        elif st.startswith("uv sync "):
            venv_pythons.add(_tooling_python())
            if current:
                builders.add(current)
        elif st.startswith("uv python install "):
            installs.append((i, current, st))
    assert len(venv_pythons) == 2, f"expected the baseline and project venvs' interpreters, got {venv_pythons}"

    assert len(installs) == 1, f"expected one `uv python install` in post-create.sh, found {len(installs)}"
    index, function, install = installs[0]
    assert function is None, f"`uv python install` is inside {function}(), not run before the builds"
    assert not install.endswith("&"), "`uv python install` is backgrounded, so the builds can race it"
    install_args = shlex.split(install)[3:]
    installed = {resolve(arg) for arg in install_args if not arg.startswith("-")}
    assert venv_pythons <= installed, f"`uv python install` misses {sorted(venv_pythons - installed)}"
    assert "--no-bin" in install_args, "`uv python install` would put python3.X ahead of the venvs on PATH"

    backgrounded = [i for i, st in enumerate(statements) if st.endswith("&") and st[:-1].strip() in builders]
    assert backgrounded, "post-create.sh no longer backgrounds a venv build"
    assert index < backgrounded[0], "`uv python install` runs after a venv build has started"


def test_ci_uv_matches_the_devcontainer_and_renovate_tracks_it() -> None:
    """Every workflow's setup-uv `version:` equals the devcontainer's uv tag and
    has exactly one Renovate owner: a docker customManager, with the
    github-actions manager's own extraction of it disabled (two owners can
    bump it at different times). See CLAUDE.md "Dependency updates"."""
    dockerfile = (REPO_ROOT / ".devcontainer" / "Dockerfile").read_text()
    config = _renovate_config()

    devcontainer_uv = re.search(r"ghcr\.io/astral-sh/uv:([^@\s]+)@", dockerfile)
    assert devcontainer_uv, "devcontainer no longer COPYs uv from ghcr.io/astral-sh/uv"

    workflows = sorted((REPO_ROOT / ".github" / "workflows").glob("*.y*ml"))
    setup_uv_steps = 0
    pins = []
    for path in workflows:
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text()
        setup_uv_steps += text.count("uses: astral-sh/setup-uv@")
        for manager in config["customManagers"]:
            if not any(_manager_pattern_matches(p, rel) for p in manager["managerFilePatterns"]):
                continue
            for match_string in manager["matchStrings"]:
                for m in re.finditer(match_string.replace("(?<", "(?P<"), text):
                    if m.group("depName") == "ghcr.io/astral-sh/uv":
                        pins.append((manager, m.groupdict()))

    assert setup_uv_steps, "no workflow uses setup-uv"
    assert len(pins) == setup_uv_steps, "a setup-uv step lacks a tracked `version:` pin"
    for manager, pin in pins:
        assert pin["datasource"] == "docker"
        assert manager.get("versioningTemplate") == "docker"
        assert pin["currentValue"] == devcontainer_uv.group(1)

    assert any(
        rule.get("enabled") is False
        and rule.get("matchManagers") == ["github-actions"]
        and rule.get("matchPackageNames") == ["astral-sh/uv"]
        for rule in config["packageRules"]
    ), "the github-actions manager must not also track setup-uv's version"


def _tooling_python() -> str:
    return (REPO_ROOT / ".python-version").read_text().strip()


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())


def _tracked_files() -> list:
    return subprocess.run(
        ["git", "ls-files"], cwd=REPO_ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()


def test_python_version_is_the_one_tooling_python_pin() -> None:
    """.python-version pins the tooling Python. requires-python (as ==X.Y.*) is the
    only other place the version is written, and must agree; tests/run takes PATH's
    python3. See CLAUDE.md "Python 3.9 pin"."""
    version = _tooling_python()
    assert re.fullmatch(r"3\.\d+", version), f".python-version must be MAJOR.MINOR, got {version!r}"

    shebang = (REPO_ROOT / "tests" / "run").read_text().splitlines()[0]
    assert shebang == "#!/usr/bin/env python3", f"tests/run shebang {shebang!r} names a version"

    requires = _pyproject()["project"]["requires-python"]
    assert requires == f"=={version}.*", f"requires-python {requires!r} != =={version}.* (.python-version)"

    post_create = (REPO_ROOT / ".devcontainer" / "post-create.sh").read_text()
    assert 'tooling_python="$(cat "$repo_root/.python-version")"' in post_create

    # No other tracked file carries a Renovate-managed Python pin or installs its own Python.
    tracked = _tracked_files()
    annotated = [
        f
        for f in tracked
        if (REPO_ROOT / f).is_file()
        and re.search(
            r"^\s*#\s*renovate: datasource=\S+ depName=python\s*$",
            (REPO_ROOT / f).read_text(errors="replace"),
            re.MULTILINE,
        )
    ]
    assert annotated == ["pyproject.toml"], f"Renovate-tracked Python pins outside .python-version: {annotated}"
    setup_python = [
        f for f in tracked if f.startswith(".github/") and "actions/setup-python@" in (REPO_ROOT / f).read_text()
    ]
    assert not setup_python, f"setup-python adds a second tooling-Python pin: {setup_python}"


# Rule keys _renovate_group_for models; a rule using any other match* key fails the test,
# so the model can't silently skip a constraint.
_MODELED_MATCHERS = {
    "matchManagers": "manager",
    "matchDepNames": "depName",
    "matchPackageNames": "packageName",
    "matchDatasources": "datasource",
    "matchUpdateTypes": "updateType",
    "matchFileNames": "packageFile",
    "matchDepTypes": "depType",
}


def _renovate_group_for(rules: list, dep: dict) -> tuple:
    """(enabled, groupName) Renovate's packageRules give one update: rules apply in
    order, last writer wins."""
    enabled, group = True, None
    for rule in rules:
        keys = {k for k in rule if k.startswith("match")}
        unknown = keys - set(_MODELED_MATCHERS) - {"matchCurrentVersion"}
        assert not unknown, f"extend _renovate_group_for for {sorted(unknown)}"
        if any(dep.get(field) not in rule[key] for key, field in _MODELED_MATCHERS.items() if key in rule):
            continue
        current = rule.get("matchCurrentVersion")
        if current and not re.search(current.strip("/"), dep["currentValue"]):
            continue
        enabled = rule.get("enabled", enabled)
        group = rule.get("groupName", group)
    return enabled, group


def test_renovate_groups_tooling_python_bumps_with_the_python_minor_carve_out() -> None:
    """A minor bump of .python-version (Renovate's built-in pyenv manager, which reads
    it as docker `python`) and of requires-python (a customManager on the same
    datasource) land in the python-minor PR together; pep621's own requires-python
    extraction, on the python-version datasource, is disabled. See CLAUDE.md
    "Dependency updates"."""
    config = _renovate_config()
    lines = (REPO_ROOT / "pyproject.toml").read_text().splitlines()
    requires = next(i for i, line in enumerate(lines) if line.startswith("requires-python"))
    assert lines[requires - 1] == "# renovate: datasource=docker depName=python", lines[requires - 1]
    managers = [m for m in config["customManagers"] if m["managerFilePatterns"] == ["/^pyproject\\.toml$/"]]
    assert [m.get("versioningTemplate") for m in managers] == ["docker"]
    assert "pyenv" in config.get("enabledManagers", ["pyenv"]), "the pyenv manager is disabled"
    assert not _renovate_ignores(".python-version", _renovate_ignore_paths(config))
    assert _manager_pattern_matches(r"/(^|/)\.python-version$/", ".python-version")  # pyenv's default

    version = _tooling_python()
    bumps = [
        {"manager": "pyenv", "datasource": "docker", "packageFile": ".python-version", "currentValue": version},
        {"manager": "custom.regex", "datasource": "docker", "packageFile": "pyproject.toml", "currentValue": version},
    ]
    for bump in bumps:
        dep = {**bump, "depName": "python", "packageName": "python", "updateType": "minor"}
        assert _renovate_group_for(config["packageRules"], dep) == (True, "Python language version"), bump
    pep621 = {
        "manager": "pep621",
        "datasource": "python-version",
        "depType": "requires-python",
        "packageFile": "pyproject.toml",
        "currentValue": f"=={version}.*",
        "depName": "python",
        "packageName": "python",
        "updateType": "minor",
    }
    assert _renovate_group_for(config["packageRules"], pep621)[0] is False, "pep621 still tracks requires-python"


@pytest.mark.parametrize(
    ("rules", "expected"),
    [
        pytest.param([{"matchDepNames": ["python"], "groupName": "a"}], (True, "a"), id="match"),
        pytest.param([{"matchDepNames": ["other"], "groupName": "a"}], (True, None), id="no-match"),
        pytest.param(
            [{"matchUpdateTypes": ["minor"], "groupName": "a"}, {"matchManagers": ["pyenv"], "groupName": "b"}],
            (True, "b"),
            id="last-writer-wins",
        ),
        pytest.param([{"matchFileNames": ["x"], "enabled": False}], (True, None), id="other-file"),
        pytest.param([{"matchManagers": ["pyenv"], "enabled": False}], (False, None), id="disabled"),
        pytest.param([{"matchCurrentVersion": "/^0\\./", "groupName": "a"}], (True, None), id="current-version"),
    ],
)
def test_renovate_group_model(rules: list, expected: tuple) -> None:
    dep = {
        "manager": "pyenv",
        "depName": "python",
        "packageName": "python",
        "datasource": "docker",
        "updateType": "minor",
        "packageFile": ".python-version",
        "currentValue": "3.15",
    }
    assert _renovate_group_for(rules, dep) == expected


def test_renovate_group_model_refuses_unmodeled_matchers() -> None:
    with pytest.raises(AssertionError, match="matchDepPatterns"):
        _renovate_group_for([{"matchDepPatterns": ["x"]}], {})


def test_devcontainer_points_uv_and_path_at_the_same_tooling_venv() -> None:
    """uv's project venv (containerEnv), the PATH entry (remoteEnv) and VS Code's
    interpreter are one venv. See CLAUDE.md "Python 3.9 pin"."""
    sys.path.insert(0, str(REPO_ROOT / ".devcontainer"))
    from regenerate_devcontainer_lock import _strip_jsonc

    config = json.loads(_strip_jsonc((REPO_ROOT / ".devcontainer" / "devcontainer.json").read_text()))
    venv = config["containerEnv"]["UV_PROJECT_ENVIRONMENT"]
    assert config["remoteEnv"]["PATH"].startswith(f"{venv}/bin:")
    settings = config["customizations"]["vscode"]["settings"]
    assert settings["python.defaultInterpreterPath"] == f"{venv}/bin/python"


def test_precommit_checks_uv_lock() -> None:
    """uv.lock must match pyproject.toml before a commit lands. See CLAUDE.md "Lint"."""
    hook = _precommit_hook_configs()["uv-lock-check"]
    assert hook["repo"] == "local"
    assert hook["entry"] == "python3 tools/warn_unless_ci.py uv lock --check"
    assert re.search(r"pyproject.*uv", hook["files"])


# The whitespace fixers, from pre-commit-hooks. Every other hook is a check that
# can't fix files. See CLAUDE.md "Lint".
_FIXER_HOOKS = {"trailing-whitespace", "end-of-file-fixer", "mixed-line-ending"}
_WARN_UNLESS_CI = "python3 tools/warn_unless_ci.py "


def _precommit_hook_configs() -> dict[str, dict]:
    """{hook id: the hook's mapping, plus its repo under "repo"}, anchors resolved."""
    config = load_yaml(".pre-commit-config.yaml")
    return {
        hook["id"]: {**hook, "repo": repo["repo"]}
        for repo in config["repos"]
        for hook in repo["hooks"]
    }


def _written_by_another_program() -> tuple[str, list[str]]:
    """The list's one home: the `exclude` anchor on the first fixer hook, a verbose
    regex with one path per line. Returns (the regex, its per-path entries)."""
    regex = _precommit_hook_configs()["trailing-whitespace"]["exclude"]
    lines = regex.strip().splitlines()
    assert lines[0].strip() == "(?x)^(" and lines[-1].strip() == ")$", regex
    return regex, [line.strip().removesuffix("|").strip() for line in lines[1:-1]]


def test_precommit_fixers_and_checks_split_as_the_model_says() -> None:
    """Fixers run their tool directly, so a fix stops the commit and fails CI.
    Every other hook goes through the wrapper, which warns locally and fails CI,
    and is verbose so pre-commit shows the warning on a passing hook."""
    hooks = _precommit_hook_configs()
    assert _FIXER_HOOKS <= hooks.keys()
    for hook_id, hook in hooks.items():
        if hook_id in _FIXER_HOOKS:
            assert not hook["entry"].startswith(_WARN_UNLESS_CI), f"fixer {hook_id} must not be wrapped"
        else:
            assert hook["entry"].startswith(_WARN_UNLESS_CI), f"check {hook_id} must run through the wrapper"
            assert hook.get("verbose") is True, f"wrapped check {hook_id} needs verbose: true"


def test_mixed_line_ending_fixes_to_lf() -> None:
    assert _precommit_hook_configs()["mixed-line-ending"]["args"] == ["--fix=lf"]


def test_files_another_program_writes_each_name_a_tracked_file() -> None:
    """No stale entries: each line of the list matches exactly one tracked file."""
    _, entries = _written_by_another_program()
    assert entries
    tracked = _tracked_files()
    for entry in entries:
        matches = [f for f in tracked if re.fullmatch(entry, f)]
        assert len(matches) == 1, f"{entry!r} matches {matches}, not exactly one tracked file"


def test_whitespace_hooks_skip_exactly_the_files_another_program_writes() -> None:
    regex, entries = _written_by_another_program()
    hooks = _precommit_hook_configs()
    for hook_id in _FIXER_HOOKS:
        assert hooks[hook_id].get("exclude") == regex, f"{hook_id} must exclude the shared list (the YAML alias)"
    tracked = _tracked_files()
    listed = {f for f in tracked if any(re.fullmatch(e, f) for e in entries)}
    skipped = {f for f in tracked if re.search(regex, f)}
    assert skipped == listed, f"the fixers skip {skipped ^ listed} beyond or short of the list"


def test_yamllint_ignores_the_yaml_another_program_writes_and_no_other_tracked_file() -> None:
    """.yamllint repeats the list's YAML files, and is yamllint's only skip, in
    pre-commit or an editor. Asked of yamllint itself, so a directory or glob in
    `ignore` that reaches any other tracked YAML file fails here."""
    from yamllint.config import YamlLintConfig

    config = YamlLintConfig(file=str(REPO_ROOT / ".yamllint"))
    _, entries = _written_by_another_program()
    tracked = _tracked_files()
    yaml_files = [f for f in tracked if config.is_yaml_file(f)]
    assert yaml_files
    listed = {f for f in yaml_files if any(re.fullmatch(e, f) for e in entries)}
    ignored = {f for f in yaml_files if config.is_file_ignored(f)}
    assert ignored == listed, f"yamllint skips {ignored - listed} off the list and checks {listed - ignored} on it"
    # A new YAML file in any tracked directory must be checked, so a directory or
    # glob in `ignore` fails even where today's files all happen to be listed.
    probes = {str(PurePosixPath(f).parent / "yamllint-probe.yml") for f in tracked}
    skipped = sorted(p for p in probes if config.is_file_ignored(p))
    assert not skipped, f".yamllint's ignore reaches past the listed files: {skipped}"
    assert "exclude" not in _precommit_hook_configs()["yamllint"], ".yamllint's ignore is yamllint's one skip"


def test_ci_and_tests_run_run_the_same_precommit_command() -> None:
    """The `pre-commit` job (a required check, so the name stays) runs every hook, and
    ./tests/run pre-commit reproduces it, CI mode included. See CLAUDE.md "Lint"."""
    from tests_run import PRECOMMIT_SUITE

    runs = ci_job_runs("pre-commit")
    assert runs[-1] == "pre-commit run --all-files --show-diff-on-failure"
    # CI=true, or the checks that can't fix files only warn.
    assert PRECOMMIT_SUITE.argv == ["env", "CI=true", *shlex.split(runs[-1])]


def test_ci_precommit_job_installs_every_group_the_hooks_need() -> None:
    """The hooks call the lint group's tools and the pre-commit group's fixers;
    the job installs them from the same lock the devcontainer uses."""
    syncs = [shlex.split(run) for run in ci_job_runs("pre-commit") if run.startswith("uv sync")]
    assert len(syncs) == 1
    sync = syncs[0]
    assert "--locked" in sync
    groups = {sync[i + 1] for i, word in enumerate(sync) if word == "--group"}
    assert {"lint", "pre-commit"} <= groups


# config:recommended's ignorePaths (via :ignoreModulesAndTests), which apply while
# renovate.json sets none.
_PRESET_IGNORE_PATHS = [
    "**/node_modules/**",
    "**/bower_components/**",
    "**/vendor/**",
    "**/examples/**",
    "**/__tests__/**",
    "**/test/**",
    "**/tests/**",
    "**/__fixtures__/**",
]


def _renovate_ignore_paths(config: dict) -> list:
    return config.get("ignorePaths", _PRESET_IGNORE_PATHS)


def _renovate_ignores(path: str, ignore_paths: list) -> bool:
    """Renovate's filterIgnoredFiles: substring or minimatch (dot: true)."""
    return any(p in path or PurePosixPath(path).full_match(p) for p in ignore_paths)


_RENOVATE_REGEX_RE = re.compile(r"^(?P<negate>!?)/(?P<body>.*)/(?P<flags>i?)$", re.DOTALL)


def _manager_pattern_matches(pattern: str, path: str) -> bool:
    """Renovate's getRegexOrGlobPredicate: `[!]/regex/[i]`, else a glob (dot, nocase)."""
    m = _RENOVATE_REGEX_RE.match(pattern)
    if m:
        hit = re.search(m["body"], path, re.IGNORECASE if m["flags"] else 0) is not None
        return hit != bool(m["negate"])
    return PurePosixPath(path).full_match(pattern, case_sensitive=False)


def test_renovate_file_patterns_reach_files_ignore_paths_keep() -> None:
    """Every managerFilePatterns entry reaches a tracked file that includePaths and
    the manager's effective ignorePaths leave in. See CLAUDE.md "Dependency updates"."""
    config = _renovate_config()
    ignore_paths = _renovate_ignore_paths(config)

    tracked = _tracked_files()
    include_paths = config.get("includePaths")
    if include_paths:
        tracked = [
            f for f in tracked if any(f == p or PurePosixPath(f).full_match(p) for p in include_paths)
        ]

    custom = config.get("customManagers", [])
    assert not [m for m in custom if "ignorePaths" in m], (
        "Renovate rejects ignorePaths on a customManagers entry; set it on the customType block"
    )
    # A manager block's ignorePaths replaces the repo's (not mergeable); a custom
    # manager inherits the block named for its customType (e.g. `regex`).
    managers = [
        (m, config.get(m["customType"], {}).get("ignorePaths", ignore_paths)) for m in custom
    ]
    managers += [
        (v, v.get("ignorePaths", ignore_paths))
        for v in config.values()
        if isinstance(v, dict) and "managerFilePatterns" in v
    ]
    assert managers, "expected at least one managerFilePatterns entry"

    unreachable = [
        p
        for m, ignores in managers
        for p in m["managerFilePatterns"]
        if not any(_manager_pattern_matches(p, f) and not _renovate_ignores(f, ignores) for f in tracked)
    ]
    assert not unreachable, f"managerFilePatterns matching no file Renovate scans: {unreachable}"


@pytest.mark.parametrize(
    ("path", "ignored"),
    [
        ("tests/run", True),
        ("roles/x/tests/y.yml", True),
        ("node_modules/a/package.json", True),
        ("a/.hidden/vendor/b.txt", True),
        ("tests_run.py", False),
        ("renovate.json", False),
    ],
)
def test_renovate_ignores_mirrors_preset_globs(path: str, ignored: bool) -> None:
    """Pins the glob semantics the reachability test relies on, against the
    preset's own list."""
    assert _renovate_ignores(path, _PRESET_IGNORE_PATHS) is ignored


@pytest.mark.parametrize(
    ("pattern", "path", "matches"),
    [
        ("/^tests/run$/", "tests/run", True),
        ("/^x$/", "tests/run", False),
        ("/DOCKERFILE$/i", "a/Dockerfile", True),
        ("/DOCKERFILE$/", "a/Dockerfile", False),
        ("!/^tests//", "renovate.json", True),
        ("!/^tests//", "tests/run", False),
        ("**/*.YML", "a/.b/c.yml", True),
    ],
)
def test_manager_pattern_matches_mirrors_renovate(pattern: str, path: str, matches: bool) -> None:
    assert _manager_pattern_matches(pattern, path) is matches


def test_lock_workflow_regenerates_only_the_locks_whose_source_changed() -> None:
    """A Renovate PR that changes one lock's source mustn't regenerate the other
    lock. See CLAUDE.md "Lock regeneration on Renovate PRs"."""
    workflow = load_yaml(".github/workflows/renovate-lock-files.yml")
    steps = workflow["jobs"]["regenerate"]["steps"]
    detect = next(step for step in steps if step.get("id") == "changed")
    script = detect["with"]["script"]
    gates = {
        "devcontainer": ("'.devcontainer/devcontainer.json'", ("actions/setup-node@", "@devcontainers/cli", "regenerate_devcontainer_lock.py")),
        "pyproject": ("'pyproject.toml'", ("astral-sh/setup-uv@", "uv lock")),
    }
    for key, (source, markers) in gates.items():
        assert f"{key}: names.has({source})" in script, f"the changed step doesn't report {key}"
        gated = [step for step in steps if any(m in (step.get("uses", "") + step.get("run", "")) for m in markers)]
        assert len(gated) == len(markers), f"expected one step per marker for {key}: {gated}"
        for step in gated:
            assert step.get("if") == f"fromJSON(steps.changed.outputs.result).{key}", step


def test_e2e_roundtrip_always_reports_and_gates_its_work_in_steps() -> None:
    """e2e-roundtrip is a required check: it must report on every PR, and nothing may let it
    pass without running the gate. See CLAUDE.md "CI"."""
    workflow = load_yaml(".github/workflows/e2e-linux.yml")
    triggers = workflow[True]  # PyYAML reads the `on:` key as a boolean
    assert set(triggers) == {"pull_request", "workflow_dispatch"}
    # `types:` too: leaving out, say, `synchronize` means no report for a new push.
    filters = {"paths", "paths-ignore", "branches", "branches-ignore", "types"}
    assert not filters & set(triggers["pull_request"] or {}), "a filtered trigger never reports"
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert "github.event.pull_request.number" in workflow["concurrency"]["group"]

    job = workflow["jobs"]["e2e-roundtrip"]
    # A job-level `if:` skips the job, and a skipped required check counts as passed.
    assert "if" not in job and "continue-on-error" not in job
    steps = job["steps"]
    gate_index = next(i for i, step in enumerate(steps) if step.get("id") == "gate")
    gate = steps[gate_index]
    assert shlex.split(gate["run"])[:4] == ["python3", "tools/changed_paths_gate.py", "--output", "run"]
    assert "continue-on-error" not in gate and "if" not in gate
    checkout = next(step for step in steps[:gate_index] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0, "the gate diffs against the PR base"
    after = steps[gate_index + 1:]
    assert after, "nothing after the gate"
    for step in after:
        assert step.get("if") == "steps.gate.outputs.run == 'true'", step
        assert "continue-on-error" not in step, step


def test_e2e_install_only_job_stays_manual() -> None:
    """The round-trip runs the same install first, so requiring both adds a runner and no
    coverage. See CLAUDE.md "CI"."""
    e2e = load_yaml(".github/workflows/e2e-linux.yml")["jobs"]["e2e"]
    assert e2e["if"] == "github.event_name == 'workflow_dispatch'"
