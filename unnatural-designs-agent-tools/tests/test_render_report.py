"""Tests for scripts/render_report.py. Git runs against real temp repos."""

import copy
import json
import re
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import render_report as rr  # noqa: E402

NOW = datetime(2026, 12, 23, 18, 30, tzinfo=timezone.utc)
HEAD = "0123456789abcdef0123456789abcdef01234567"
STATE = {
    "repo": "o/r",
    "title": "Add a thing",
    "base": "main",
    "reviewers": [{"name": "Correctness", "verdict": "AGREE", "head": HEAD}],
    "ci": {"checked": "2026-12-23T17:05:00+00:00",
           "required": [{"name": "python", "bucket": "pass"}, {"name": "bash", "bucket": "pass"},
                        {"name": "molecule-all", "bucket": "pending"}],
           "notes": ["`e2e` was skipped"]},
    "files": [{"path": "src/app/main.py", "what": "Adds `run()`", "why": "The issue asks",
               "careful": ["the retry loop"]}],
    "findings": [{"reviewer": "cleanup", "finding": "Duplicate helper", "outcome": "fixed",
                  "detail": "abc1234"}],
    "review_notes": ["One open thread of yours"],
    "not_verified": ["macOS"],
    "skipped_rebases": ["a..b onto c"],
}
DIFFS = [rr.FileDiff("README.md", 1, 0), rr.FileDiff("src/app/main.py", 12, 3)]


@pytest.fixture(autouse=True)
def utc():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "UTC")
        time.tzset()
        yield
    time.tzset()


def page(state: dict | None = None, diffs: list | None = None) -> str:
    return rr.render(7, STATE if state is None else state, DIFFS if diffs is None else diffs,
                     HEAD, NOW)


def bare() -> dict:
    return {key: STATE[key] for key in ("repo", "title", "base")}


def test_header_names_the_pr_head_time_verdicts_and_ci() -> None:
    header = page().split("</header>")[0]
    assert '<a href="https://github.com/o/r/pull/7">o/r#7</a>' in header
    assert "<title>r#7 — What changed</title>" in header
    assert "<code>0123456</code>" in header
    assert "23 Dec 2026, 18:30 UTC" in header
    assert "<dt>Correctness</dt><dd>AGREE at <code>0123456</code></dd>" in header
    assert "1 running, 2 passed at 23 Dec 2026, 17:05 UTC" in header


def test_ci_is_never_shown_without_the_time_it_was_checked(tmp_path: Path) -> None:
    html = page()
    assert html.count("2 passed") == html.count("2 passed at 23 Dec 2026, 17:05 UTC") == 2
    state = bare() | {"ci": {"required": []}}
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    with pytest.raises(rr.StateError, match="ci is missing: checked"):
        rr.load_state(path)


def test_no_reported_checks_isnt_shown_as_none_required() -> None:
    """Just after a push, GitHub reports no checks for the new head yet."""
    html = page(bare() | {"ci": {"checked": "2026-12-23T17:05:00Z", "required": []}})
    assert "<dt>Required CI</dt><dd>None reported at 23 Dec 2026, 17:05 UTC</dd>" in html


def test_every_value_is_escaped() -> None:
    evil = '<script>"x"&'

    def poison(value):
        if isinstance(value, dict):
            return {k: v if k in ("repo", "checked") else poison(v)
                    for k, v in value.items()}
        return [poison(v) for v in value] if isinstance(value, list) else evil

    state = poison(copy.deepcopy(STATE))
    html = page(state, [rr.FileDiff(f"{evil}/{evil}", 1, 1, old_path=evil),
                        rr.FileDiff(evil, 1, 1)])
    assert evil not in html
    assert '"x"' not in html
    assert html.count("<script") == 1  # the page's own


def test_backticks_become_code_after_escaping() -> None:
    assert rr.text("use `a<b>` now") == "use <code>a&lt;b&gt;</code> now"


def test_empty_sections_render_cleanly() -> None:
    html = page(bare(), [])
    assert html.count("<p class=dim>None.</p>") == 4  # files, review outcome, CI, not verified
    assert "<ul></ul>" not in html
    assert "Rebases not sent" not in html
    assert "Not checked yet" in html


def test_path_splits_into_folder_and_name() -> None:
    html = page()
    assert "<span class=folder>src/app/</span><span class=name>main.py</span>" in html
    assert "<summary><span class=name>README.md</span>" in html  # no folder line


def test_diff_link_matches_githubs_anchor() -> None:
    """The digest is the one GitHub's /pull/262/files page uses for this repo's CLAUDE.md."""
    assert rr.diff_link("https://github.com/o/r/pull/7", "CLAUDE.md") == (
        "https://github.com/o/r/pull/7/files"
        "#diff-6ebdb617a8104a7756d0cf36578ab01103dc9f07e4dc6feb751296b9c402faf7")


def test_files_follow_the_states_order_then_the_diffs() -> None:
    html = page()
    assert html.index("main.py") < html.index("README.md")


def test_file_notes_counts_and_careful_parts_are_shown() -> None:
    html = page()
    assert "<b class=add>+12</b> <b class=del>−3</b>" in html
    assert "<b class=add>+13</b> <b class=del>−3</b>" in html  # the total
    assert "<p>Adds <code>run()</code></p><p>The issue asks</p>" in html
    assert "<li>the retry loop</li>" in html


def test_each_file_folds_and_can_be_marked_viewed() -> None:
    html = page(diffs=[rr.FileDiff("a&b.py", 1, 0, blob="f00d"), rr.FileDiff("gone.py", 0, 9)])
    assert html.count("<details open><summary>") == html.count("<input type=checkbox>") == 2
    assert ('<article data-path="a&amp;b.py" data-blob="f00d" data-added="1" data-deleted="0" '
            'data-position="0">' in html)
    assert ('<article data-path="gone.py" data-blob="" data-added="0" data-deleted="9" '
            'data-position="1">' in html)


def test_github_order_puts_folders_before_files_at_each_level() -> None:
    paths = ["CLAUDE.md", "roles/a/x.yml", "tools/README.md", "tools/scripts/b.py",
             "tools/skills/z/SKILL.md", "tools/tests/c.py"]
    ordered = sorted((rr.FileDiff(path, 1, 0) for path in paths), key=rr.github_order)
    assert [diff.path for diff in ordered] == [
        "roles/a/x.yml", "tools/scripts/b.py", "tools/skills/z/SKILL.md", "tools/tests/c.py",
        "tools/README.md", "CLAUDE.md"]


def test_files_start_in_the_suggested_order_and_keep_their_place_in_github() -> None:
    state = bare() | {"files": [{"path": "z.py", "what": "x", "why": "y"}]}
    html = page(state, diffs=[rr.FileDiff(path, 1, 0) for path in ("a.py", "b/c.py", "z.py")])
    assert re.findall(r'data-path="([^"]+)".*?data-position="(\d)"', html) == [
        ("z.py", "2"), ("b/c.py", "0"), ("a.py", "1")]


def test_every_sort_option_has_a_comparison_in_the_script() -> None:
    options = re.findall(r"<option value=(\w+)>", page(diffs=[rr.FileDiff("a.py", 1, 0)]))
    assert options == re.findall(r"^  (\w+): \(.*\) => ", rr.SCRIPT, re.MULTILINE)
    assert options[0] == "suggested"


def test_the_sort_menu_is_in_the_header_that_stays_in_sight() -> None:
    html = page(diffs=[rr.FileDiff("a.py", 1, 0)])
    assert "<select>" in html.split("<div class=progress>")[1].split("</div>")[0]
    assert "<select>" not in page(diffs=[])


def test_progress_starts_with_every_file_and_line_left() -> None:
    html = page(diffs=[rr.FileDiff("a.py", 1, 0), rr.FileDiff("b.py", 2, 9)])
    assert "<span id=count>0</span> of 2 files viewed</span>" in html
    assert ("<b class=add>+<span id=added>3</span></b> "
            "<b class=del>−<span id=deleted>9</span></b> lines left") in html
    assert '<progress max="12" value="0"' in html
    assert "<progress" not in page(diffs=[])


def test_progress_goes_by_files_when_there_are_no_lines_to_count() -> None:
    html = page(diffs=[rr.FileDiff("logo.png", None, None), rr.FileDiff("moved.py", 0, 0)])
    assert '<progress max="2" value="0"' in html


def test_blobs_come_from_the_tree_and_a_deleted_file_has_none() -> None:
    diffs = [rr.FileDiff("src/a b.py", 1, 0), rr.FileDiff("gone.py", 0, 9)]
    rr.add_blobs(diffs, "100644 blob f00d\tsrc/a b.py\x00100644 blob beef\tother.py\0")
    assert [diff.blob for diff in diffs] == ["f00d", ""]


def test_numstat_handles_renames_binaries_and_odd_names() -> None:
    out = "1\t2\tsrc/a b.py\0-\t-\tlogo.png\0" "3\t0\t\0old/x.py\0new/x.py\0"
    assert rr.parse_numstat(out) == [
        rr.FileDiff("src/a b.py", 1, 2),
        rr.FileDiff("logo.png", None, None),
        rr.FileDiff("new/x.py", 3, 0, old_path="old/x.py"),
    ]
    assert "binary" in page(diffs=[rr.FileDiff("logo.png", None, None)])


# --------------------------------------------------------------------------- #
# The state file's schema: the script's own check must agree with jsonschema's
# --------------------------------------------------------------------------- #


SCHEMA = json.loads(rr.SCHEMA.read_text(encoding="utf-8"))
HANDLED = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items"},
    "string": {"minLength", "pattern", "format"},
}


def load(tmp_path: Path, state: object) -> dict:
    path = tmp_path / "state.json"
    path.write_text(json.dumps(state))
    return rr.load_state(path)


def subschemas(schema: dict) -> Iterator[dict]:
    yield schema
    for part in [*schema.get("properties", {}).values(), *filter(None, [schema.get("items")])]:
        yield from subschemas(part)


def test_the_schema_is_valid_json_schema() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_the_schema_uses_only_what_the_script_checks() -> None:
    root = {key: part for key, part in SCHEMA.items() if key not in ("$schema", "title")}
    for part in subschemas(root):
        assert set(part) <= {"type", "description"} | HANDLED[part["type"]]
        if part["type"] == "object":
            assert part["additionalProperties"] is False
            assert set(part.get("required", [])) <= set(part["properties"])
        if part["type"] == "array":
            assert "items" in part
        assert part.get("format", "date-time") == "date-time"
        assert re.fullmatch(r"\^.*\$", part.get("pattern", "^$"))  # the script matches it all


@pytest.mark.parametrize("state", [
    STATE | {"artifact": {"slug": "s", "version": "v"}},
    bare(),
    bare() | {"ci": {"checked": "2026-12-23T17:05:00Z", "required": []}},
])
def test_a_good_state_file_is_accepted(tmp_path: Path, state: dict) -> None:
    assert load(tmp_path, state) == state
    assert Draft202012Validator(SCHEMA).is_valid(state)


@pytest.mark.parametrize("state, message", [
    ([], r"state should be an object"),
    ({"repo": "o/r", "title": "x"}, r"state is missing: base"),
    (STATE | {"not_verifed": []}, r"state has unknown keys: not_verifed"),
    (STATE | {"title": ""}, r"state\.title is empty"),
    (STATE | {"title": 7}, r"state\.title should be text"),
    (STATE | {"title": None}, r"state\.title should be text"),
    (STATE | {"repo": 'o/r" onclick="x'}, r"state\.repo doesn't match"),
    (STATE | {"ci": {"checked": "2026-12-23T17:05:00Z"}}, r"state\.ci is missing: required"),
    (STATE | {"not_verified": "macOS"}, r"state\.not_verified should be a list"),
    (STATE | {"not_verified": [7]}, r"state\.not_verified\[0\] should be text"),
    (STATE | {"files": [{"path": "a.py", "what": "x", "careful": "loop"}]},
     r"state\.files\[0\]\.careful should be a list"),
    (STATE | {"files": [{"path": "a.py", "wat": "x"}]},
     r"state\.files\[0\] has unknown keys: wat"),
    (STATE | {"files": [{"path": "a.py"}]}, r"state\.files\[0\] is missing: what"),
    (STATE | {"reviewers": ["AGREE"]}, r"state\.reviewers\[0\] should be an object"),
])
def test_a_bad_state_file_is_refused(tmp_path: Path, state: object, message: str) -> None:
    with pytest.raises(rr.StateError, match=message):
        load(tmp_path, state)
    assert not Draft202012Validator(SCHEMA).is_valid(state)


@pytest.mark.parametrize("change, message", [
    ({"ci": {"checked": "today", "required": []}}, r"state\.ci\.checked isn't an ISO 8601"),
    ({"ci": {"checked": "2026-12-23T17:05:00", "required": []}}, r"with an offset"),
    ({"repo": "o/r\n"}, r"state\.repo doesn't match"),
])
def test_the_script_refuses_what_jsonschema_lets_through(tmp_path: Path, change: dict,
                                                         message: str) -> None:
    """jsonschema skips `date-time` without an extra package, and uses Python's `$`."""
    with pytest.raises(rr.StateError, match=message):
        load(tmp_path, STATE | change)


# --------------------------------------------------------------------------- #
# The command, in a real worktree
# --------------------------------------------------------------------------- #


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          text=True).stdout.strip()


@pytest.fixture
def worktree(tmp_path: Path, monkeypatch) -> Path:
    """A linked worktree with one commit past origin/main, as the current directory."""
    main, linked = tmp_path / "main", tmp_path / "linked"
    git(tmp_path, "init", "-q", str(main))
    git(main, "commit", "-q", "--allow-empty", "-m", "base")
    git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(main, "worktree", "add", "-q", "-b", "work", str(linked))
    (linked / "sub").mkdir()
    (linked / "sub" / "é.txt").write_text("one\ntwo\n")
    git(linked, "add", ".")
    git(linked, "commit", "-qm", "work")
    monkeypatch.chdir(linked / "sub")
    return linked


def run_script() -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, rr.__file__, "7"], capture_output=True, text=True)


def write_state(worktree: Path, state: dict) -> None:
    folder = worktree / rr.FOLDER
    folder.mkdir(exist_ok=True)
    (folder / "pr-7.json").write_text(json.dumps(state))


def test_command_writes_the_page_and_reports_note_mismatches(worktree: Path) -> None:
    write_state(worktree, STATE)
    done = run_script()
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    html = Path(result["page"]).read_text(encoding="utf-8")
    assert Path(result["page"]) == worktree.resolve() / rr.FOLDER / "pr-7.html"
    assert result["title"] == "r#7 — What changed"
    assert result["warnings"] == ["no note for sub/é.txt",
                                  "note for a file not in the diff: src/app/main.py"]
    assert "<span class=name>é.txt</span>" in html
    assert "<b class=add>+2</b>" in html
    assert f'data-blob="{git(worktree, "rev-parse", "HEAD:sub/é.txt")}"' in html
    assert git(worktree, "rev-parse", "--short=7", "HEAD") in html


def test_command_excludes_its_folder_once(worktree: Path) -> None:
    exclude = worktree.parent / "main" / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_text("*.log")  # no trailing newline
    write_state(worktree, STATE)
    for _ in range(2):
        assert run_script().returncode == 0
    assert exclude.read_text() == f"*.log\n/{rr.FOLDER}/\n"
    assert git(worktree, "status", "--porcelain", "--untracked-files=all") == ""


def test_command_leaves_exclude_alone_when_the_repo_already_ignores_the_folder(
        worktree: Path) -> None:
    (worktree / ".gitignore").write_text(f"{rr.FOLDER}/\n")
    exclude = worktree.parent / "main" / ".git" / "info" / "exclude"
    before = exclude.read_text() if exclude.exists() else None
    write_state(worktree, STATE)
    assert run_script().returncode == 0
    assert (exclude.read_text() if exclude.exists() else None) == before


def test_the_diff_leaves_out_what_the_base_gained(worktree: Path) -> None:
    write_state(worktree, STATE)
    main = worktree.parent / "main"
    (main / "other.txt").write_text("base work\n")
    git(main, "add", ".")
    git(main, "commit", "-qm", "base work")
    git(main, "update-ref", "refs/remotes/origin/main", "HEAD")
    html = Path(json.loads(run_script().stdout)["page"]).read_text(encoding="utf-8")
    assert "<h2>Files (1)" in html


@pytest.mark.parametrize("state, message", [
    (None, "no state file"),
    (STATE | {"files": [{"what": "no path"}]}, "state.files[0] is missing: path"),
    (STATE | {"base": "gone"}, "origin/gone"),
])
def test_command_explains_a_failure(worktree: Path, state: dict | None, message: str) -> None:
    if state is not None:
        write_state(worktree, state)
    done = run_script()
    assert done.returncode == 1
    assert message in done.stderr
    assert "Traceback" not in done.stderr
