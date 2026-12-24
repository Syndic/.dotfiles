"""Tests for scripts/worktree_hook.py, run as Claude Code runs it: JSON in, path out.

Everything runs against real temp repos with a bare origin."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
SCRIPT = PLUGIN / "scripts" / "worktree_hook.py"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit(where: Path, name: str, text: str = "x") -> str:
    (where / name).write_text(text)
    git(where, "add", name)
    git(where, "commit", "-qm", name)
    return git(where, "rev-parse", "HEAD")


@pytest.fixture
def home(tmp_path: Path, monkeypatch) -> Path:
    path = Path(os.path.realpath(tmp_path)) / "home"
    path.mkdir()
    monkeypatch.setenv("HOME", str(path))
    return path


@pytest.fixture
def repo(home: Path) -> Path:
    """A clone named `proj` with one commit, pushed to a bare origin."""
    bare, clone = home / "origin.git", home / "proj"
    git(home, "init", "-q", "--bare", str(bare))
    git(home, "clone", "-q", str(bare), str(clone))
    commit(clone, "init")
    git(clone, "push", "-q", "origin", "main")
    git(clone, "remote", "set-head", "origin", "main")
    return clone


def hook(event: str, **payload: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), event], input=json.dumps(payload),
                          capture_output=True, text=True)


def create(cwd: Path, name: str) -> Path:
    res = hook("create", name=name, cwd=str(cwd))
    assert res.returncode == 0, res.stderr
    return Path(res.stdout.splitlines()[-1])


def branches(repo: Path) -> list[str]:
    return git(repo, "branch", "--format=%(refname:short)").splitlines()


def test_plugin_registers_both_events_with_the_script():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text())["hooks"]
    commands = {event: [h["command"] for group in groups for h in group["hooks"]]
                for event, groups in hooks.items()}
    script = 'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/worktree_hook.py"'
    assert commands == {"WorktreeCreate": [f"{script} create"],
                        "WorktreeRemove": [f"{script} remove"]}


def test_create_puts_the_worktree_under_the_root_on_its_own_branch(home, repo):
    path = create(repo, "agent-1")
    assert path == home / "Work/worktrees/proj/agent-1"
    assert git(path, "branch", "--show-current") == "worktree-agent-1"
    assert not (repo / ".claude").exists()


def test_create_flattens_slashes_as_claude_code_does(repo):
    path = create(repo, "feat/one")
    assert path.name == "feat+one"
    assert git(path, "branch", "--show-current") == "worktree-feat+one"


def test_create_uses_the_first_configured_root(home, repo):
    config = home / ".config/unnatural-designs-agent-tools/dev-cleanup.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"worktree_roots": [str(home / "elsewhere"), "~/other"]}))
    assert create(repo, "a") == home / "elsewhere/proj/a"


def test_create_resolves_a_symlinked_root(home, repo):
    (home / "real").mkdir()
    (home / "Work").symlink_to(home / "real")
    assert create(repo, "a") == home / "real/worktrees/proj/a"


def test_create_from_a_subdirectory_or_linked_worktree_uses_the_main_checkout(repo):
    (repo / "sub").mkdir()
    first = create(repo / "sub", "one")
    assert create(first, "two").parent == first.parent


def test_create_starts_from_the_latest_default_branch(home, repo):
    other = home / "other"
    git(home, "clone", "-q", str(home / "origin.git"), str(other))
    latest = commit(other, "newer")
    git(other, "push", "-q", "origin", "main")
    git(repo, "switch", "-qc", "feature")
    commit(repo, "local")
    assert git(create(repo, "a"), "rev-parse", "HEAD") == latest


def test_create_falls_back_to_the_last_fetched_base_when_origin_is_unreachable(home, repo):
    known = git(repo, "rev-parse", "origin/main")
    (home / "origin.git").rename(home / "gone.git")
    assert git(create(repo, "a"), "rev-parse", "HEAD") == known


def test_create_works_without_a_remote(home):
    local = home / "local"
    git(home, "init", "-q", str(local))
    head = commit(local, "init")
    assert git(create(local, "a"), "rev-parse", "HEAD") == head


def test_create_checks_out_a_pr_head(repo):
    git(repo, "switch", "-qc", "theirs")
    head = commit(repo, "pr")
    git(repo, "push", "-q", "origin", "theirs:refs/pull/5/head")
    git(repo, "switch", "-q", "main")
    assert git(create(repo, "pr-5"), "rev-parse", "HEAD") == head


def test_create_refuses_a_pr_origin_does_not_have(repo):
    res = hook("create", name="pr-6", cwd=str(repo))
    assert res.returncode != 0 and "refs/pull/6/head" in res.stderr
    assert not res.stdout


def test_create_reopens_an_existing_worktree_untouched(repo):
    path = create(repo, "a")
    (path / "wip").write_text("x")
    assert create(repo, "a") == path
    assert (path / "wip").exists()


def test_create_refuses_a_folder_that_is_not_this_repos_worktree(home, repo):
    (home / "Work/worktrees/proj/a").mkdir(parents=True)
    res = hook("create", name="a", cwd=str(repo))
    assert res.returncode != 0 and not res.stdout


@pytest.mark.parametrize("name", ["", "..", "a/../b", "/abs", "a b", "a//b"])
def test_create_refuses_a_name_that_could_escape(repo, name):
    res = hook("create", name=name, cwd=str(repo))
    assert res.returncode != 0 and "invalid worktree name" in res.stderr


def test_create_refuses_outside_a_repo(home):
    assert hook("create", name="a", cwd=str(home)).returncode != 0


def test_create_copies_only_ignored_files_worktreeinclude_names(home, repo):
    (repo / ".gitignore").write_text("*.user\nsecrets/*\n!secrets/README\nother\n")
    (repo / ".worktreeinclude").write_text("*.user\nsecrets/*\nloose\n")
    (repo / "secrets").mkdir()
    (repo / "secrets/README").write_text("tracked")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "cfg")
    git(repo, "push", "-q", "origin", "main")
    for name in (".bazelrc.user", "secrets/key", "other", "loose"):
        (repo / name).write_text(name)
    (repo / "secrets/key").chmod(0o600)
    (repo / "link.user").symlink_to(home)
    path = create(repo, "a")
    assert (path / ".bazelrc.user").read_text() == ".bazelrc.user"
    assert (path / "secrets/key").stat().st_mode & 0o777 == 0o600
    assert not any(os.path.lexists(path / n) for n in ("other", "loose", "link.user"))
    assert git(path, "status", "--porcelain") == ""


def test_create_does_not_copy_through_a_symlink_out_of_the_worktree(home, repo):
    """The base tracks `conf` as a symlink; the main checkout has it as a directory."""
    outside = home / "outside"
    outside.mkdir()
    (repo / "conf").symlink_to(outside)
    (repo / ".gitignore").write_text("*.key\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "link")
    git(repo, "push", "-q", "origin", "main")
    (repo / "conf").unlink()
    (repo / "conf").mkdir()
    (repo / "conf/a.key").write_text("x")
    (repo / ".worktreeinclude").write_text("*.key\n")
    create(repo, "a")
    assert not list(outside.iterdir())


def test_remove_deletes_the_worktree_and_the_branch_create_made(repo):
    path = create(repo, "a")
    assert hook("remove", worktree_path=str(path)).returncode == 0
    assert not path.exists()
    assert branches(repo) == ["main"]


@pytest.mark.parametrize("name", ["init", "untracked"])
def test_remove_keeps_a_worktree_with_uncommitted_work(repo, name):
    path = create(repo, "a")
    (path / name).write_text("wip")
    assert hook("remove", worktree_path=str(path)).returncode != 0
    assert (path / name).read_text() == "wip"


def test_remove_keeps_a_branch_with_unpushed_commits(repo):
    path = create(repo, "a")
    commit(path, "work")
    assert hook("remove", worktree_path=str(path)).returncode == 0
    assert not path.exists()
    assert "worktree-a" in branches(repo)


def test_remove_deletes_a_branch_whose_commits_are_pushed(repo):
    path = create(repo, "a")
    commit(path, "work")
    git(path, "push", "-qu", "origin", "worktree-a:feature")
    assert hook("remove", worktree_path=str(path)).returncode == 0
    assert branches(repo) == ["main"]


def test_remove_keeps_a_branch_it_did_not_create(repo):
    path = create(repo, "a")
    git(path, "switch", "-qc", "mine")
    assert hook("remove", worktree_path=str(path)).returncode == 0
    assert "mine" in branches(repo)


def test_remove_keeps_a_detached_worktree_holding_the_only_copy_of_a_commit(repo):
    path = create(repo, "a")
    git(path, "switch", "-q", "--detach")
    commit(path, "work")
    assert hook("remove", worktree_path=str(path)).returncode != 0
    assert path.exists()


def test_remove_refuses_the_main_checkout(repo):
    assert hook("remove", worktree_path=str(repo)).returncode != 0
    assert (repo / "init").exists()


def test_remove_accepts_a_folder_already_gone(home):
    assert hook("remove", worktree_path=str(home / "nope")).returncode == 0
