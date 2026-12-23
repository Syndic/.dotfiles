#!/usr/bin/env python3
"""Render `implement-work-item`'s review report as a page to publish.

    render_report.py <pr number>

Reads `.implement-work-item/pr-<n>.json` at the root of the current worktree and
writes `pr-<n>.html` beside it, taking the files and their line counts from
`git diff` against the PR's base. Saves the commit it diffed from as `pr-<n>.base`,
for rendering after a merge. Adds that folder to the repo's `info/exclude` unless
git already ignores it. Never writes the state file.

The plugin README's "The review report" says how the page's folds and "Viewed" marks
behave.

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
                     `gh pr checks <n> --required --json name,bucket` (`[]` if it
                     reports none, as just after a push), `notes` is a list of text
    files            [{"path", "what", "why", "careful"}], in the order to read them;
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
    blob: str = ""  # git's id for the file's content at the head; empty if deleted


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


def add_blobs(diffs: list[FileDiff], tree: str) -> None:
    """Fill in each file's `blob` from `git ls-tree -r -z` output."""
    entries = (entry.split("\t", 1) for entry in tree.split("\0") if entry)
    blobs = {path: info.split()[2] for info, path in entries}
    for diff in diffs:
        diff.blob = blobs.get(diff.path, "")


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


def github_order(diff: FileDiff) -> list[tuple[bool, str]]:
    """Sort key for the order of GitHub's changes view: folders before files at each level.

    Its signed-out `/files` page and git list plain path order instead.
    """
    *folders, name = diff.path.split("/")
    return [*((False, folder) for folder in folders), (True, name)]


def render_file(diff: FileDiff, position: int, note: dict, pr_url: str) -> str:
    """One file. `position` is its place in GitHub's order."""
    folder, _, name = diff.path.rpartition("/")
    folder_line = f"<span class=folder>{html.escape(folder)}/</span>" if folder else ""
    # The box sits outside <summary>, where a tap on it could also toggle the fold.
    head = (f'<article data-path="{html.escape(diff.path)}" data-blob="{diff.blob}" '
            f'data-added="{diff.added or 0}" data-deleted="{diff.deleted or 0}" '
            f'data-position="{position}">'
            "<label class=viewed><input type=checkbox> Viewed</label>"
            f"<details open><summary>{folder_line}<span class=name>{html.escape(name)}</span> "
            f"{counts(diff.added, diff.deleted)}"
            "<span class=changed hidden>Changed since you viewed it</span></summary>")
    parts = [f'<p><a href="{diff_link(pr_url, diff.path)}">Open in the diff</a></p>']
    if diff.old_path:
        parts.append(f"<p class=dim>Renamed from {html.escape(diff.old_path)}</p>")
    parts += [f"<p>{text(note[key])}</p>" for key in ("what", "why") if note.get(key)]
    if note.get("careful"):
        parts.append(f"<div class=careful><b>Look carefully</b>{bullets(note['careful'])}</div>")
    return f"{head}{''.join(parts)}</details></article>"


def ci_summary(ci: dict) -> str:
    if not ci:
        return "Not checked yet"
    tally = Counter(check["bucket"] for check in ci["required"])
    found = ", ".join(f"{tally[bucket]} {label}" for bucket, label in BUCKETS.items()
                      if tally[bucket])
    return f"{found or 'None reported'} at {when(datetime.fromisoformat(ci['checked']))}"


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
select{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--dim);
border-radius:6px;min-height:36px;padding:0 8px}
.progress{position:sticky;top:0;z-index:1;display:flex;flex-wrap:wrap;gap:4px 16px;
align-items:center;justify-content:space-between;background:var(--bg);padding:8px 0;
border-bottom:1px solid var(--line);font-variant-numeric:tabular-nums}
progress{flex:1 0 100%;height:8px;accent-color:var(--add)}
article{position:relative;border-bottom:1px solid var(--line)}
summary{cursor:pointer;list-style:none;padding:10px 104px 10px 22px;min-height:44px}
summary::-webkit-details-marker{display:none}
summary::before{content:"";position:absolute;left:3px;top:20px;width:7px;height:7px;
border:solid var(--dim);border-width:0 2px 2px 0;transform:rotate(-45deg)}
[open]>summary::before{transform:rotate(45deg)}
details>:not(summary){margin-left:22px}details>:last-child:not(summary){margin-bottom:14px}
.viewed{position:absolute;right:0;top:0;z-index:0;display:flex;align-items:center;gap:6px;
min-height:44px;padding-left:12px;font-size:14px;cursor:pointer}
.viewed input{width:18px;height:18px;margin:0;accent-color:var(--add)}
:focus-visible{outline:2px solid var(--ink);outline-offset:2px}
.folder{display:block;font-size:13px}.name{font-weight:700;font-size:17px}
.done .name{font-weight:400;color:var(--dim)}
.changed:not([hidden]){display:block;font-size:13px;color:var(--del)}
.counts{font-variant-numeric:tabular-nums;white-space:nowrap}
.add{color:var(--add)}.del{color:var(--del)}
.careful{background:var(--mark);padding:8px 12px;margin-top:6px}
"""

# Storage can be missing or throw in the artifact viewer; the controls still work without it.
SCRIPT = """
{
const pr = document.querySelector('header a').textContent;
const load = name => {
  try { return JSON.parse(localStorage.getItem(`${name}:${pr}`)); } catch { return null; }
};
const save = (name, value) => {
  try { localStorage.setItem(`${name}:${pr}`, JSON.stringify(value)); } catch {}
};
const articles = [...document.querySelectorAll('article')];
const viewed = load('viewed') || {};
const sum = (list, side) => list.reduce((n, a) => n + Number(a.dataset[side]), 0);
const lines = list => sum(list, 'added') + sum(list, 'deleted');
const show = () => {
  const left = articles.filter(a => !a.querySelector('input').checked);
  const done = articles.length - left.length;
  const total = lines(articles);
  document.querySelector('#count').textContent = done;
  document.querySelector('#added').textContent = sum(left, 'added');
  document.querySelector('#deleted').textContent = sum(left, 'deleted');
  // As render() sets the bar's max: by files when there are no lines to count.
  document.querySelector('progress').value = total ? total - lines(left) : done;
};
for (const article of articles) {
  const { path, blob } = article.dataset;
  const box = article.querySelector('input');
  const fold = article.querySelector('details');
  const changed = article.querySelector('.changed');
  const mark = () => {
    article.classList.toggle('done', box.checked);
    fold.open = !box.checked;
  };
  box.checked = viewed[path] === blob;
  changed.hidden = box.checked || !(path in viewed);
  mark();
  box.addEventListener('change', () => {
    if (box.checked) viewed[path] = blob; else delete viewed[path];
    changed.hidden = true;
    mark();
    show();
    save('viewed', viewed);
  });
}
const compare = {
  suggested: () => 0,
  github: (a, b) => a.dataset.position - b.dataset.position,
  smallest: (a, b) => lines([a]) - lines([b]),
  largest: (a, b) => lines([b]) - lines([a]),
};
if (articles.length) {
  const order = document.querySelector('.sort select');
  const sort = () => articles[0].parentNode.append(...articles.toSorted(compare[order.value]));
  const saved = load('sort');
  order.value = saved in compare ? saved : 'suggested';
  order.addEventListener('change', () => {
    const stuck = document.querySelector('.progress').getBoundingClientRect().top <= 0;
    sort();
    // Partway down the list, go back to where the new order starts.
    if (stuck) articles[0].parentNode.scrollIntoView();
    save('sort', order.value);
  });
  sort();
  show();
}
}
"""


SORT = """<label class=sort>Sort by <select>
<option value=suggested>Suggested order</option><option value=github>GitHub's order</option>
<option value=smallest>Smallest first</option><option value=largest>Largest first</option>
</select></label>"""


def render(number: int, state: dict, diffs: list[FileDiff], head: str, now: datetime) -> str:
    """The whole page. `head` is the full SHA the diff was taken at."""
    repo, ci = state["repo"], state.get("ci") or {}
    pr_url = f"https://github.com/{repo}/pull/{number}"
    notes = {note["path"]: note for note in state.get("files", [])}
    order = {path: index for index, path in enumerate(notes)}
    placed = sorted(enumerate(sorted(diffs, key=github_order)),
                    key=lambda item: order.get(item[1].path, len(order)))
    verdicts = "".join(
        f"<dt>{text(r['name'])}</dt><dd>{text(r['verdict'])}"
        + (f" at <code>{html.escape(r['head'][:7])}</code>" if r.get("head") else "") + "</dd>"
        for r in state.get("reviewers", []))
    final = (f"<p class=final><b>Final.</b> The PR is {text(state['final'])}; this report won't "
             "change again.</p>" if state.get("final") else "")
    added, deleted = sum(d.added or 0 for d in diffs), sum(d.deleted or 0 for d in diffs)
    total = counts(added, deleted)
    files = "".join(render_file(diff, position, notes.get(diff.path, {}), pr_url)
                    for position, diff in placed)
    if diffs:
        files = (f"<div class=progress><span><span id=count>0</span> of {len(diffs)} "
                 f"files viewed</span><span><b class=add>+<span id=added>{added}</span></b> "
                 f"<b class=del>−<span id=deleted>{deleted}</span></b> lines left</span>{SORT}"
                 # Only binary files and pure renames leave no lines to count.
                 f'<progress max="{added + deleted or len(diffs)}" value="0" '
                 f'aria-label="Review progress"></progress></div>{files}')
    rebases = state.get("skipped_rebases", [])
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(report_title(repo, number))}</title>
<meta name="claude:search" content="A review report for one pull request: what changed in each \
file and why, what the reviewers found, CI, and what wasn't verified. Read it beside the diff, \
folding each file as you mark it viewed.">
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
</main><script>{SCRIPT}</script></body></html>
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
        add_blobs(diffs, git(root, "ls-tree", "-r", "-z", head))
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
