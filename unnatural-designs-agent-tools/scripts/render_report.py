#!/usr/bin/env python3
"""Render `implement-work-item`'s review report as a page to publish.

    render_report.py <pr number>

Reads `.implement-work-item/pr-<n>.json` at the root of the current worktree and
writes `pr-<n>.html` beside it, taking the files and their line counts from
`git diff` against the PR's base. Saves the commit it diffed from as `pr-<n>.base`,
for rendering after a merge. Adds that folder to the repo's `info/exclude` unless
git already ignores it. Never writes the state file.

Prints JSON: `page` (the path to publish), `title` (the artifact's title) and
`warnings` (files with no note, notes for files no longer in the diff). A state file
it can't use exits 1 with the reason on stderr.

The state file is a JSON object; `SHAPE` below checks it. Text may use `backticks`
for code; every value is escaped.

    repo             "owner/name" (required)
    title            the PR's title (required)
    base             the PR's base branch, e.g. "main" (required)
    reviewers        [{"name", "verdict", "head"}]: each one's latest verdict and
                     the head it was given for
    ci               {"checked", "required", "notes"}: `checked` is when `required`
                     was read (`date -Iseconds`), `required` is the output of
                     `gh pr checks <n> --required --json name,bucket` (`[]` if the
                     repo requires none), `notes` is a list of text
    files            [{"path", "what", "why", "careful"}], in the order to show them;
                     `careful` is a list of the parts worth a careful look
    findings         [{"reviewer", "finding", "outcome", "detail"}]
    review_notes     list of text, e.g. an unresolved thread that isn't a reviewer's
    not_verified     list of text
    skipped_rebases  list of text
    final            "merged" or "closed", once the PR is
    artifact         {"slug", "version"} of the published report; not rendered

Standard library only, because it runs on the host.
"""
import argparse
import hashlib
import html
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

FOLDER = ".implement-work-item"
# What `check_shape` accepts for the state file. A key ending in `!` is required.
SHAPE = {
    "repo!": str,
    "title!": str,
    "base!": str,
    "reviewers": [{"name!": str, "verdict!": str, "head": str}],
    "ci": {"checked!": str, "required!": [{"name!": str, "bucket!": str}], "notes": [str]},
    "files": [{"path!": str, "what!": str, "why": str, "careful": [str]}],
    "findings": [{"reviewer!": str, "finding!": str, "outcome!": str, "detail": str}],
    "review_notes": [str],
    "not_verified": [str],
    "skipped_rebases": [str],
    "final": str,
    "artifact": {"slug!": str, "version!": str},
}
# `gh pr checks` buckets, in the order the summary lists them.
BUCKETS = {"fail": "failed", "cancel": "cancelled", "pending": "running", "pass": "passed",
           "skipping": "skipped"}


class StateError(Exception):
    """The state file can't be rendered; the message says why."""


@dataclass
class FileDiff:
    path: str
    added: int | None  # None for a binary file
    deleted: int | None
    old_path: str = ""  # set for a rename


# --------------------------------------------------------------------------- #
# Git
# --------------------------------------------------------------------------- #


def git(cwd: Path, *args: str) -> str:
    # surrogateescape: git paths are bytes, and GitHub's anchor hashes those bytes.
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True,
                          encoding="utf-8", errors="surrogateescape").stdout


def parse_numstat(out: str) -> list[FileDiff]:
    """Parse `git diff --numstat -z`, where a rename's two paths follow its counts."""
    fields = iter(out.split("\0"))
    files = []
    for field in fields:
        if not field:
            continue
        added, deleted, path = field.split("\t", 2)
        old = "" if path else next(fields)
        counts = [None if n == "-" else int(n) for n in (added, deleted)]
        files.append(FileDiff(path or next(fields), *counts, old_path=old))
    return files


def diff_base(root: Path, base: str, head: str, saved: Path) -> str:
    """The commit the PR's diff starts from, saved to `saved` while it can be computed.

    Once a merge commit or a fast-forward puts `head` on the base branch, their merge
    base is `head` itself and the diff would be empty, so the saved one is used.
    """
    start = git(root, "merge-base", f"origin/{base}", head).strip()
    if start == head and saved.exists():
        return saved.read_text().strip()
    saved.write_text(f"{start}\n")
    return start


def ensure_ignored(root: Path) -> None:
    """Exclude FOLDER for every worktree of the repo, unless git already ignores it."""
    probe = subprocess.run(["git", "-C", str(root), "check-ignore", "-q", f"{FOLDER}/x"])
    if probe.returncode == 0:
        return
    exclude = Path(git(root, "rev-parse", "--path-format=absolute", "--git-path",
                       "info/exclude").strip())
    exclude.parent.mkdir(exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    exclude.write_text(f"{text}/{FOLDER}/\n")


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #


def check_shape(value: object, shape: object, where: str) -> None:
    """Refuse a value that isn't in `shape`, naming the part that's wrong.

    Without this a misspelled key would drop its text from the page unnoticed, and a
    string where a list belongs would become one bullet per letter.
    """
    if isinstance(shape, dict):
        if not isinstance(value, dict):
            raise StateError(f"{where} should be an object")
        keys = {key.rstrip("!"): sub for key, sub in shape.items()}
        if unknown := sorted(set(value) - set(keys)):
            raise StateError(f"{where} has unknown keys: {', '.join(unknown)}")
        required = [key.rstrip("!") for key in shape if key.endswith("!")]
        if missing := [key for key in required if value.get(key, "") == ""]:
            raise StateError(f"{where} is missing: {', '.join(missing)}")
        for key, part in value.items():
            check_shape(part, keys[key], f"{where}.{key}")
    elif isinstance(shape, list):
        if not isinstance(value, list):
            raise StateError(f"{where} should be a list")
        for index, part in enumerate(value):
            check_shape(part, shape[0], f"{where}[{index}]")
    elif not isinstance(value, shape):
        raise StateError(f"{where} should be text")


def load_state(path: Path) -> dict:
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        raise StateError(f"no state file at {path}") from None
    except json.JSONDecodeError as exc:
        raise StateError(f"{path} isn't valid JSON: {exc}") from None
    check_shape(state, SHAPE, "state")
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", state["repo"]):
        raise StateError(f"state.repo isn't owner/name: {state['repo']}")
    if "ci" in state:
        try:
            datetime.fromisoformat(state["ci"]["checked"])
        except ValueError:
            raise StateError("state.ci.checked isn't an ISO 8601 time") from None
    return state


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #


def text(value: object) -> str:
    """Escape a value, then show its `backticked` parts as code."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(str(value)))


def when(moment: datetime) -> str:
    return moment.astimezone().strftime("%-d %b %Y, %H:%M %Z")


def ul(rows: str) -> str:
    """A list of the given `<li>` rows, or nothing when there are none."""
    return f"<ul>{rows}</ul>" if rows else ""


def bullets(items: Iterable[object]) -> str:
    return ul("".join(f"<li>{text(item)}</li>" for item in items))


def section(title: str, body: str) -> str:
    return f"<section><h2>{title}</h2>{body or '<p class=dim>None.</p>'}</section>"


def diff_link(pr_url: str, path: str) -> str:
    digest = hashlib.sha256(path.encode("utf-8", "surrogateescape")).hexdigest()
    return f"{pr_url}/files#diff-{digest}"


def counts(added: int | None, deleted: int | None) -> str:
    if added is None or deleted is None:
        return "<span class=counts>binary</span>"
    return f"<span class=counts><b class=add>+{added}</b> <b class=del>−{deleted}</b></span>"


def render_file(diff: FileDiff, note: dict, pr_url: str) -> str:
    folder, _, name = diff.path.rpartition("/")
    folder_line = f"<span class=folder>{html.escape(folder)}/</span>" if folder else ""
    parts = [f'<a class=path href="{diff_link(pr_url, diff.path)}">{folder_line}'
             f"<span class=name>{html.escape(name)}</span></a>",
             counts(diff.added, diff.deleted)]
    if diff.old_path:
        parts.append(f"<p class=dim>Renamed from {html.escape(diff.old_path)}</p>")
    parts += [f"<p>{text(note[key])}</p>" for key in ("what", "why") if note.get(key)]
    if note.get("careful"):
        parts.append(f"<div class=careful><b>Look carefully</b>{bullets(note['careful'])}</div>")
    return f"<article>{''.join(parts)}</article>"


def ci_summary(ci: dict) -> str:
    if not ci:
        return "Not checked yet"
    tally = Counter(check["bucket"] for check in ci["required"])
    found = ", ".join(f"{tally[bucket]} {label}" for bucket, label in BUCKETS.items()
                      if tally[bucket])
    return f"{found or 'No required checks'} at {when(datetime.fromisoformat(ci['checked']))}"


def render_ci(ci: dict) -> str:
    if not ci:
        return ""
    rows = "".join(
        f"<li>{text(check['name'])}: {text(BUCKETS.get(check['bucket'], check['bucket']))}</li>"
        for check in ci["required"])
    return f"<p>Required checks: {ci_summary(ci)}.</p>" + ul(rows) + bullets(ci.get("notes", []))


def render_findings(state: dict) -> str:
    rows = "".join(
        f"<li><b>{text(f['outcome'])}</b> ({text(f['reviewer'])}): {text(f['finding'])}"
        + (f"<p class=dim>{text(f['detail'])}</p>" if f.get("detail") else "") + "</li>"
        for f in state.get("findings", []))
    return ul(rows) + bullets(state.get("review_notes", []))


STYLE = """
:root{color-scheme:light dark;--bg:light-dark(#fff,#121212);--ink:light-dark(#151515,#ececec);
--dim:light-dark(#5f5f5f,#a3a3a3);--line:light-dark(#d9d9d9,#383838);
--add:light-dark(#12702f,#5fcf80);--del:light-dark(#b3201b,#ff8a80);
--mark:light-dark(#fff3c9,#3b3210)}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);overflow-x:clip;
font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:auto;padding:20px 16px 48px}
h1{font-size:clamp(24px,5vw,32px);line-height:1.15;margin:4px 0 16px;text-wrap:balance}
h2{font-size:19px;margin:0 0 8px}
section{border-top:2px solid var(--ink);margin-top:28px;padding-top:12px}
a{color:inherit;text-underline-offset:3px}
p{margin:6px 0}ul{margin:6px 0;padding-left:20px}li{margin:4px 0}
p,li,dd,h1,.folder,.name{overflow-wrap:anywhere}
code{font:.9em ui-monospace,Menlo,monospace}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:0}
dt,.dim,.folder{color:var(--dim)}dd{margin:0}
.final{background:var(--mark);padding:8px 12px}
article{display:grid;grid-template-columns:1fr max-content;gap:0 12px;
border-top:1px solid var(--line);padding:12px 0}
article:first-of-type{border-top:0}article>:not(.path,.counts){grid-column:1/-1}
.path{text-decoration:none;padding:2px 0}.path:hover .name{text-decoration:underline}
.folder{display:block;font-size:13px}.name{font-weight:700;font-size:17px}
.counts{align-self:end;font-variant-numeric:tabular-nums}
.add{color:var(--add)}.del{color:var(--del)}
.careful{background:var(--mark);padding:8px 12px;margin-top:6px}
"""


def render(number: int, state: dict, diffs: list[FileDiff], head: str, now: datetime) -> str:
    """The whole page. `head` is the full SHA the diff was taken at."""
    repo, ci = state["repo"], state.get("ci") or {}
    pr_url = f"https://github.com/{repo}/pull/{number}"
    notes = {note["path"]: note for note in state.get("files", [])}
    order = {path: index for index, path in enumerate(notes)}
    diffs = sorted(diffs, key=lambda diff: order.get(diff.path, len(order)))
    verdicts = "".join(
        f"<dt>{text(r['name'])}</dt><dd>{text(r['verdict'])}"
        + (f" at <code>{html.escape(r['head'][:7])}</code>" if r.get("head") else "") + "</dd>"
        for r in state.get("reviewers", []))
    final = (f"<p class=final><b>Final.</b> The PR is {text(state['final'])}; this report won't "
             "change again.</p>" if state.get("final") else "")
    total = counts(sum(d.added or 0 for d in diffs), sum(d.deleted or 0 for d in diffs))
    files = "".join(render_file(diff, notes.get(diff.path, {}), pr_url) for diff in diffs)
    rebases = state.get("skipped_rebases", [])
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(report_title(repo, number))}</title>
<meta name="claude:search" content="A review report for one pull request: what changed in each \
file and why, what the reviewers found, CI, and what wasn't verified. Read it beside the diff.">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>{STYLE}</style></head><body><main>
<header><a href="{pr_url}">{html.escape(repo)}#{number}</a><h1>{text(state['title'])}</h1>{final}
<dl><dt>Head</dt><dd><code>{html.escape(head[:7])}</code></dd>
<dt>Report updated</dt><dd>{when(now)}</dd>{verdicts}
<dt>Required CI</dt><dd>{ci_summary(ci)}</dd></dl></header>
{section(f"Files ({len(diffs)}) {total}", files)}
{section("Review outcome", render_findings(state))}
{section("CI", render_ci(ci))}
{section("Not verified", bullets(state.get("not_verified", [])))}
{section("Rebases not sent for review", bullets(rebases)) if rebases else ""}
</main></body></html>
"""


def report_title(repo: str, number: int) -> str:
    """The artifact's title. `wrap-up` finds the report by it."""
    return f"{repo.split('/')[1]}#{number} — What changed"


def warnings(state: dict, diffs: list[FileDiff]) -> list[str]:
    noted = [note["path"] for note in state.get("files", [])]
    changed = [diff.path for diff in diffs]
    return ([f"no note for {path}" for path in changed if path not in noted]
            + [f"note for a file not in the diff: {path}" for path in noted if path not in changed])


def main() -> int:
    parser = argparse.ArgumentParser(description="Render a PR's review report.")
    parser.add_argument("number", type=int, help="the PR's number")
    number = parser.parse_args().number
    try:
        root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        ensure_ignored(root)
        state_file = root / FOLDER / f"pr-{number}.json"
        state = load_state(state_file)
        head = git(root, "rev-parse", "HEAD").strip()
        start = diff_base(root, state["base"], head, state_file.with_suffix(".base"))
        diffs = parse_numstat(git(root, "diff", "--numstat", "-z", "-M", start, head))
        page = render(number, state, diffs, head, datetime.now())
    except subprocess.CalledProcessError as exc:
        print(f"{' '.join(exc.cmd)} failed: {exc.stderr.strip()}", file=sys.stderr)
        return 1
    except StateError as exc:
        print(exc, file=sys.stderr)
        return 1
    page_file = state_file.with_suffix(".html")
    page_file.write_text(page, encoding="utf-8", errors="replace")
    print(json.dumps({"page": str(page_file), "title": report_title(state["repo"], number),
                      "warnings": warnings(state, diffs)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
