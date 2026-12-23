"""Tests for scripts/freshness_preflight.py.

Git checks run against real temp repos with a bare origin; `gh` and `docker` are
faked behind the runner seam."""

import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import freshness_preflight as fp  # noqa: E402


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(where: Path, name: str, text: str | None = None) -> str:
    path = where / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(name if text is None else text)
    git(where, "add", name)
    git(where, "commit", "-qm", name)
    return git(where, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def isolated_git(tmp_path: Path, monkeypatch) -> None:
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = T\n\temail = t@example.com\n[commit]\n\tgpgsign = false\n"
                      "[init]\n\tdefaultBranch = main\n[gc]\n\tauto = 0\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A bare origin with one commit on main, plus a `seed` clone to push from."""
    tmp = Path(os.path.realpath(tmp_path))
    bare, seed = tmp / "origin.git", tmp / "seed"
    git(tmp, "init", "-q", "--bare", str(bare))
    git(tmp, "clone", "-q", str(bare), str(seed))
    commit(seed, "init")
    git(seed, "push", "-q", "origin", "main")
    return bare


def clone(origin: Path, name: str) -> Path:
    path = origin.parent / name
    git(origin.parent, "clone", "-q", str(origin), str(path))
    return path


def push_upstream(origin: Path, name: str, text: str | None = None) -> str:
    seed = origin.parent / "seed"
    git(seed, "pull", "-q", "--ff-only")
    sha = commit(seed, name, text)
    git(seed, "push", "-q", "origin", "main")
    return sha


# --------------------------------------------------------------------------- #
# Branch (implementer)
# --------------------------------------------------------------------------- #


def test_implementer_branch_at_the_default_branch_is_ok(origin: Path) -> None:
    work = clone(origin, "work")
    git(work, "switch", "-qc", "feature")
    check = fp.check_implementer_branch(work)
    assert (check.status, check.owner) == (fp.OK, fp.IMPLEMENTER)


def test_implementer_branch_behind_with_nothing_of_its_own_fast_forwards(origin: Path) -> None:
    work = clone(origin, "work")
    git(work, "switch", "-qc", "feature")
    push_upstream(origin, "upstream")
    check = fp.check_implementer_branch(work)
    assert (check.status, check.owner) == (fp.STALE, fp.IMPLEMENTER)
    assert check.action == "git merge --ff-only origin/main"


def test_implementer_branch_with_its_own_commit_stops(origin: Path) -> None:
    work = clone(origin, "work")
    git(work, "switch", "-qc", "feature")
    commit(work, "mine")
    check = fp.check_implementer_branch(work)
    assert (check.status, check.owner, check.action) == (fp.STALE, fp.USER, "stop and ask the user")
    assert "1 commit(s) of its own" in check.detail


@pytest.mark.parametrize("tracked", [True, False], ids=["modified", "untracked"])
def test_implementer_branch_with_local_changes_stops(origin: Path, tracked: bool) -> None:
    work = clone(origin, "work")
    (work / ("init" if tracked else "new")).write_text("changed")
    check = fp.check_implementer_branch(work)
    assert (check.status, check.owner, check.action) == (fp.STALE, fp.USER, "stop and ask the user")
    assert "uncommitted changes" in check.detail


def test_implementer_branch_is_unverified_when_the_fetch_fails(origin: Path) -> None:
    work = clone(origin, "work")
    git(work, "remote", "set-url", "origin", str(origin.parent / "gone.git"))
    assert fp.check_implementer_branch(work).status == fp.UNVERIFIED


def test_implementer_branch_is_unverified_when_the_default_branch_does_not_resolve(
        origin: Path, monkeypatch) -> None:
    work = clone(origin, "work")
    monkeypatch.setattr(fp, "fetch_default", lambda repo, runner=fp.run: ("origin/ghost", ""))
    assert fp.check_implementer_branch(work).status == fp.UNVERIFIED


# --------------------------------------------------------------------------- #
# Branch (reviewer)
# --------------------------------------------------------------------------- #


def gh_runner(head: str | None):
    def runner(argv: Sequence[str]) -> fp.Result:
        if argv[0] == "gh":
            if head is None:
                return fp.Result(1, "", "no network")
            return fp.Result(0, json.dumps({"headRefOid": head}))
        return fp.run(argv)
    return runner


def test_reviewer_branch_at_the_pr_head_is_ok(origin: Path) -> None:
    work = clone(origin, "work")
    head = git(work, "rev-parse", "HEAD")
    assert fp.check_reviewer_branch(work, 7, gh_runner(head)).status == fp.OK


def test_reviewer_branch_off_the_pr_head_is_the_implementers_to_fix(origin: Path) -> None:
    work = clone(origin, "work")
    check = fp.check_reviewer_branch(work, 7, gh_runner("f" * 40))
    assert (check.status, check.owner) == (fp.STALE, fp.IMPLEMENTER)
    assert check.action.startswith("the implementer pushes")


def test_reviewer_branch_with_local_changes_is_the_users_to_fix(origin: Path) -> None:
    work = clone(origin, "work")
    (work / "init").write_text("changed")
    check = fp.check_reviewer_branch(work, 7, gh_runner(git(work, "rev-parse", "HEAD")))
    assert (check.status, check.owner, check.action) == (fp.STALE, fp.USER,
                                                         "stop and tell the user")


def test_reviewer_branch_is_unverified_without_gh(origin: Path) -> None:
    work = clone(origin, "work")
    assert fp.check_reviewer_branch(work, 7, gh_runner(None)).status == fp.UNVERIFIED


# --------------------------------------------------------------------------- #
# Plugin checkout
# --------------------------------------------------------------------------- #


def plugin_check(plugin_root: Path) -> fp.Check:
    checkout, base, why = fp.plugin_checkout(plugin_root)
    return fp.check_plugin_checkout(plugin_root, checkout, base, why)


@pytest.fixture
def plugin(origin: Path) -> Path:
    """A clone of origin whose `tools/` folder holds a skill, as a live install would."""
    push_upstream(origin, "tools/skills/demo/SKILL.md", "---\nname: demo\n---\nRun $ARGUMENTS.\n")
    install = clone(origin, "install")
    return install / "tools"


def test_plugin_checkout_at_the_default_branch_is_ok(plugin: Path) -> None:
    assert plugin_check(plugin).status == fp.OK


def assert_the_user_pulls(check: fp.Check) -> None:
    assert (check.status, check.owner) == (fp.STALE, fp.USER)
    assert check.action.startswith("stop; the user runs `git -C ")
    # Nothing after the pull: what follows it is the skills' call, and differs by role.
    assert check.action.endswith(" pull --ff-only --no-autostash`")


def test_plugin_main_worktree_only_behind_is_fast_forwarded_by_the_implementer(
        origin: Path, plugin: Path) -> None:
    push_upstream(origin, "later")
    check = plugin_check(plugin)
    assert (check.status, check.owner) == (fp.STALE, fp.IMPLEMENTER)
    assert "1 commit(s) behind origin/main" in check.detail
    assert check.action == f"git -C {plugin.parent} pull --ff-only --no-autostash"
    subprocess.run(check.action.split(), check=True, capture_output=True)
    assert plugin_check(plugin).status == fp.OK


def test_plugin_behind_with_local_files_outside_the_plugin_is_still_the_implementers(
        origin: Path, plugin: Path) -> None:
    push_upstream(origin, "later")
    (plugin.parent / "notes.md").write_text("mine")
    assert plugin_check(plugin).owner == fp.IMPLEMENTER


@pytest.mark.parametrize("settings", [["merge.autoStash"], ["pull.rebase", "rebase.autoStash"]],
                         ids=["merge-autostash", "rebase-autostash"])
def test_plugin_pull_refuses_to_overwrite_a_local_change_under_autostash(
        origin: Path, plugin: Path, settings: list[str]) -> None:
    for setting in settings:
        git(plugin.parent, "config", setting, "true")
    push_upstream(origin, "init", "upstream")
    (plugin.parent / "init").write_text("mine")
    check = plugin_check(plugin)
    assert check.owner == fp.IMPLEMENTER
    assert subprocess.run(check.action.split(), capture_output=True).returncode != 0
    assert (plugin.parent / "init").read_text() == "mine"
    assert git(plugin.parent, "stash", "list") == ""


def test_plugin_behind_with_local_edits_in_the_plugin_is_the_users(origin: Path,
                                                                   plugin: Path) -> None:
    push_upstream(origin, "later")
    (plugin / "skills" / "demo" / "SKILL.md").write_text("edited")
    assert_the_user_pulls(plugin_check(plugin))


@pytest.mark.parametrize("switch", [["-c", "side"], ["--detach"]],
                         ids=["another-branch", "detached-head"])
def test_plugin_behind_off_the_default_branch_is_the_users(origin: Path, plugin: Path,
                                                           switch: list[str]) -> None:
    git(plugin.parent, "switch", "-q", *switch)
    push_upstream(origin, "later")
    assert_the_user_pulls(plugin_check(plugin))


def test_plugin_behind_in_a_linked_worktree_is_the_users(origin: Path, plugin: Path) -> None:
    # The linked worktree holds the default branch, so only the worktree kind disqualifies it.
    git(plugin.parent, "switch", "-q", "-c", "side")
    linked = origin.parent / "linked"
    git(plugin.parent, "worktree", "add", "-q", str(linked), "main")
    push_upstream(origin, "later")
    check = plugin_check(linked / "tools")
    assert_the_user_pulls(check)
    assert "1 commit(s) behind origin/main" in check.detail


def test_plugin_checkout_ahead_is_the_users(plugin: Path) -> None:
    commit(plugin.parent, "local")
    check = plugin_check(plugin)
    assert_the_user_pulls(check)
    assert "0 behind and 1 ahead of" in check.detail


def test_plugin_checkout_diverged_is_the_users(origin: Path, plugin: Path) -> None:
    commit(plugin.parent, "local")
    push_upstream(origin, "later")
    check = plugin_check(plugin)
    assert_the_user_pulls(check)
    assert "1 behind and 1 ahead of" in check.detail


def test_plugin_checkout_with_local_edits_in_the_plugin_is_stale(plugin: Path) -> None:
    (plugin / "skills" / "demo" / "SKILL.md").write_text("edited")
    check = plugin_check(plugin)
    assert (check.status, check.owner) == (fp.STALE, fp.USER)


def test_plugin_checkout_ignores_local_files_outside_the_plugin(plugin: Path) -> None:
    (plugin.parent / "notes.md").write_text("mine")
    assert plugin_check(plugin).status == fp.OK


def test_plugin_checkout_is_unverified_when_the_fetch_fails(origin: Path, plugin: Path) -> None:
    git(plugin.parent, "remote", "set-url", "origin", str(origin.parent / "gone.git"))
    assert plugin_check(plugin).status == fp.UNVERIFIED


def test_plugin_checkout_is_unverified_when_the_default_branch_does_not_resolve(
        plugin: Path) -> None:
    checkout, _, _ = fp.plugin_checkout(plugin)
    check = fp.check_plugin_checkout(plugin, checkout, "origin/ghost", "")
    assert check.status == fp.UNVERIFIED


def test_plugin_outside_a_git_checkout_is_unverified(tmp_path: Path) -> None:
    assert plugin_check(tmp_path).status == fp.UNVERIFIED


# --------------------------------------------------------------------------- #
# Loaded skill
# --------------------------------------------------------------------------- #


def transcript_with(tmp_path: Path, *loads: tuple[Path, str]) -> Path:
    path = tmp_path / "session.jsonl"
    lines = [json.dumps({"type": "user", "message": {"content": "hi"}})]
    for skill_dir, body in loads:
        text = f"{fp.SKILL_PREFIX}{skill_dir}\n\n{body}"
        lines.append(json.dumps({"type": "user", "message": {"content": [{"text": text}]}}))
    path.write_text("\n".join(lines) + "\n")
    return path


def skill_check(plugin: Path, transcript: Path | None) -> fp.Check:
    checkout, base, _ = fp.plugin_checkout(plugin)
    return fp.check_loaded_skill(plugin, "demo", transcript, checkout, base)


def test_loaded_skill_matching_the_default_branch_is_ok(tmp_path: Path, plugin: Path) -> None:
    transcript = transcript_with(tmp_path, (plugin / "skills" / "demo", "Run 194.\n"))
    assert skill_check(plugin, transcript).status == fp.OK


def test_loaded_skill_older_than_the_default_branch_is_stale(tmp_path: Path, origin: Path,
                                                             plugin: Path) -> None:
    transcript = transcript_with(tmp_path, (plugin / "skills" / "demo", "Run 194.\n"))
    push_upstream(origin, "tools/skills/demo/SKILL.md", "---\nname: demo\n---\nWalk $ARGUMENTS.\n")
    git(plugin.parent, "pull", "-q", "--ff-only")
    check = skill_check(plugin, transcript)
    assert (check.status, check.owner) == (fp.STALE, fp.USER)
    assert "a new session" in check.action


def test_loaded_skill_uses_the_latest_load(tmp_path: Path, plugin: Path) -> None:
    skill_dir = plugin / "skills" / "demo"
    transcript = transcript_with(tmp_path, (skill_dir, "Walk 1.\n"), (skill_dir, "Run 2.\n"))
    assert skill_check(plugin, transcript).status == fp.OK


@pytest.mark.parametrize("transcript", [None, "empty"])
def test_loaded_skill_is_unverified_without_a_record_of_the_load(
        tmp_path: Path, plugin: Path, transcript: str | None) -> None:
    path = transcript_with(tmp_path) if transcript else None
    assert skill_check(plugin, path).status == fp.UNVERIFIED


@pytest.mark.parametrize(("body", "loaded", "expected"), [
    ("Do $ARGUMENTS now.", "Do 194 now.", True),
    ("Run ${CLAUDE_PLUGIN_ROOT}/x with $0.", "Run /p/x with a.", True),
    ("Do $ARGUMENTS now.", "Do 194 later.", False),
    ("\nFirst.\n\nSecond.\n", "First.\n\nSecond.", True),
    ("First. Second.", "Second. First.", False),
    ("A $ARGUMENTS\n\n## Kept\n", "A 1\n\n## Kept\n\n## Removed later\nold\n", False),
    ("A $ARGUMENTS B", "Extra A 1 B", False),
])
def test_matches_loaded(body: str, loaded: str, expected: bool) -> None:
    assert fp.matches_loaded(body, loaded) is expected


def test_skill_body_drops_the_frontmatter() -> None:
    assert fp.skill_body("---\nname: x\n---\nBody\n") == "Body\n"
    assert fp.skill_body("No frontmatter\n") == "No frontmatter\n"


def test_find_transcript_searches_every_project(tmp_path: Path) -> None:
    hit = tmp_path / "projects" / "-some-cwd" / "abc.jsonl"
    hit.parent.mkdir(parents=True)
    hit.write_text("")
    assert fp.find_transcript("abc", tmp_path) == hit
    assert fp.find_transcript("missing", tmp_path) is None


# --------------------------------------------------------------------------- #
# Devcontainer
# --------------------------------------------------------------------------- #


def docker_runner(ids: list[str] | None, created: str = "2026-01-01T00:00:00.123456789Z"):
    def runner(argv: Sequence[str]) -> fp.Result:
        if argv[0] == "git":
            return fp.run(argv)
        if argv[:2] == ["docker", "ps"]:
            return fp.Result(1, "", "no daemon") if ids is None else fp.Result(0, "\n".join(ids))
        if argv[:2] == ["docker", "inspect"]:
            return fp.Result(0, created + "\n")
        raise AssertionError(argv)
    return runner


def devcontainer_repo(tmp_path: Path, mtime: float) -> Path:
    git(tmp_path, "init", "-q")
    config = tmp_path / ".devcontainer" / "devcontainer.json"
    config.parent.mkdir()
    config.write_text("{}")
    os.utime(config, (mtime, mtime))
    return tmp_path


JAN_1 = fp.parse_created("2026-01-01T00:00:00Z")


def test_devcontainer_built_after_its_files_changed_is_ok(tmp_path: Path) -> None:
    repo = devcontainer_repo(tmp_path, JAN_1 - 60)
    assert fp.check_devcontainer(repo, docker_runner(["c1"])).status == fp.OK


def test_devcontainer_older_than_its_files_needs_a_rebuild(tmp_path: Path) -> None:
    repo = devcontainer_repo(tmp_path, JAN_1 + 60)
    check = fp.check_devcontainer(repo, docker_runner(["c1"]))
    assert (check.status, check.owner) == (fp.STALE, fp.IMPLEMENTER)
    assert check.action == f"devcontainer up --workspace-folder {repo} --remove-existing-container"


def test_devcontainer_ignores_gitignored_files(tmp_path: Path) -> None:
    repo = devcontainer_repo(tmp_path, JAN_1 - 60)
    (repo / ".gitignore").write_text("__pycache__/\n")
    cache = repo / ".devcontainer" / "__pycache__" / "x.pyc"
    cache.parent.mkdir()
    cache.write_text("")
    os.utime(cache, (JAN_1 + 60, JAN_1 + 60))
    assert fp.check_devcontainer(repo, docker_runner(["c1"])).status == fp.OK


def test_devcontainer_counts_a_root_devcontainer_json(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    (tmp_path / ".devcontainer.json").write_text("{}")
    os.utime(tmp_path / ".devcontainer.json", (JAN_1 + 60, JAN_1 + 60))
    assert fp.check_devcontainer(tmp_path, docker_runner(["c1"])).status == fp.STALE


def test_devcontainer_none_running_is_ok(tmp_path: Path) -> None:
    repo = devcontainer_repo(tmp_path, JAN_1 + 60)
    assert fp.check_devcontainer(repo, docker_runner([])).status == fp.OK


def test_checkout_without_a_devcontainer_is_ok(tmp_path: Path) -> None:
    git(tmp_path, "init", "-q")
    assert fp.check_devcontainer(tmp_path, docker_runner(None)).status == fp.OK


def test_devcontainer_is_unverified_without_docker(tmp_path: Path) -> None:
    repo = devcontainer_repo(tmp_path, JAN_1)
    assert fp.check_devcontainer(repo, docker_runner(None)).status == fp.UNVERIFIED


def test_parse_created_keeps_sub_second_precision() -> None:
    assert fp.parse_created("2026-01-01T00:00:00.5Z") == JAN_1 + 0.5
    assert fp.parse_created("2026-01-01T00:00:00.123456789Z") == pytest.approx(JAN_1 + 0.123456)


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #


def test_report_is_fresh_unless_a_check_is_stale(tmp_path: Path, origin: Path,
                                                 plugin: Path) -> None:
    work = clone(origin, "work")
    transcript = transcript_with(tmp_path, (plugin / "skills" / "demo", "Run 1.\n"))
    report = fp.preflight("implementer", "demo", work, None, transcript, plugin_root=plugin)
    assert report["fresh"] is True
    assert [c["name"] for c in report["checks"]] == ["branch", "plugin", "skill", "devcontainer"]
    unverified = fp.preflight("implementer", "demo", work, None, None, plugin_root=plugin)
    assert unverified["fresh"] is True
    push_upstream(origin, "later")
    assert fp.preflight("implementer", "demo", work, None, transcript,
                        plugin_root=plugin)["fresh"] is False


@pytest.mark.parametrize(("role", "pr"), [("implementer", None), ("reviewer", 7)])
def test_report_names_an_owner_for_every_check(tmp_path: Path, origin: Path, plugin: Path,
                                               role: str, pr: int | None) -> None:
    work = clone(origin, "work")
    runner = gh_runner(git(work, "rev-parse", "HEAD"))
    report = fp.preflight(role, "demo", work, pr, None, plugin_root=plugin, runner=runner)
    assert [c["owner"] for c in report["checks"]] == [fp.IMPLEMENTER, fp.USER, fp.USER,
                                                      fp.IMPLEMENTER]
    if pr is not None:
        assert f"PR #{pr}" in report["checks"][0]["detail"]


def test_reviewer_with_no_pr_runs_every_check_but_branch(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-q")

    def no_gh(argv: Sequence[str]) -> fp.Result:
        assert argv[0] != "gh", "a reviewer with no PR has no PR head to read"
        return fp.run(argv)

    # A non-git plugin root: the plugin check comes back unverified, with no fetch.
    report = fp.preflight("reviewer", "demo", work, None, None, plugin_root=tmp_path,
                          runner=no_gh)
    assert [c["name"] for c in report["checks"]] == ["plugin", "skill", "devcontainer"]
    assert [c["owner"] for c in report["checks"]] == [fp.USER, fp.USER, fp.IMPLEMENTER]


def test_report_runs_only_the_named_checks(tmp_path: Path, origin: Path, plugin: Path) -> None:
    work = clone(origin, "work")
    commit(work, "mine")  # a stale branch check, which `only` must leave out
    report = fp.preflight("implementer", "demo", work, None, None, plugin_root=plugin,
                          only=["devcontainer"])
    assert [c["name"] for c in report["checks"]] == ["devcontainer"]
    assert report["fresh"] is True


@pytest.mark.parametrize("role", ["implementer", "reviewer"])  # a reviewer here has no --pr
def test_main_runs_only_the_checks_named_with_check(tmp_path: Path, capsys, role: str) -> None:
    git(tmp_path, "init", "-q")
    assert fp.main(["--role", role, "--skill", "x", "--repo", str(tmp_path),
                    "--check", "devcontainer"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert [c["name"] for c in report["checks"]] == ["devcontainer"]


def test_main_refuses_a_reviewer_branch_check_with_no_pr(tmp_path: Path, capsys) -> None:
    git(tmp_path, "init", "-q")
    with pytest.raises(SystemExit):
        fp.main(["--role", "reviewer", "--skill", "x", "--repo", str(tmp_path),
                 "--check", "branch"])
    assert "--pr" in capsys.readouterr().err
