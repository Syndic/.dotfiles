---
name: wrap-up
description: Wrap up a session whose work is done, before it is archived. Report its loose ends, or, if there are none, archive the sessions it started and remove its devcontainer, merged branch and review report. Also fast-forward the repo's main worktree and offer to delete review reports other sessions left behind.
allowed-tools: mcp__claude-artifacts__delete_artifact
disable-model-invocation: true
# Narrows a pre-approved `delete_artifact` to this session's review report: see the
# plugin README, "Deleting the report without a prompt".
hooks:
  PreToolUse:
    - matcher: "mcp__claude-artifacts__delete_artifact"
      hooks:
        - type: command
          command: >-
            python3 "${CLAUDE_PLUGIN_ROOT}/scripts/report_delete_guard.py"
            || { echo "report_delete_guard.py didn't run, so the delete is blocked" >&2; exit 2; }
---

Wrap up this session. Part A is about this session's work: report its loose ends,
or clean up if there are none. Part B is upkeep that isn't about this session, so
it runs every time, whatever Part A found. Run Part A first.

Invoking this skill is the user's request for every step below except B2, so don't
ask before each one. The app may still show its own prompt for archiving a session.
Deleting this session's review report (A3.3) is pre-approved for the turn this skill
is invoked in; the app asks the user before deleting any other artifact.

Script: `${CLAUDE_PLUGIN_ROOT}/scripts/dev_cleanup.py`, run with `python3` on the
host. Its `--folder` scope finds what belongs to this checkout and decides what is
safe to delete; you present its answer and never delete a branch, container, image or
volume yourself.

**The checkout.** `<checkout>` below is the `cwd` that `get_session` with `"self"`
returns. Without session tools (for example in the CLI), it's the working directory
this session started in. Don't use the shell's current directory: an earlier `cd`
may have moved it to another checkout. So in both parts, run each `git` command
written below as `git -C <checkout>`, and give each `gh` command its repo.
`<owner>/<repo>` is the one `git remote get-url origin` names.

**What can't be checked.** A failed git, `gh` or `list_sessions` read, or a failed
fetch in the script's `notes`, is a loose end: name it, since you can't say the work
is safe. Something this machine doesn't have right now isn't one: no session tools,
no artifact tools, or Docker not running (`summary.docker` is set). Skip only what
needs it, do the rest, and report what wasn't checked.

## Part A: this session

### A1. Look for loose ends

Change nothing in this step. Start with the script, which also fetches:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dev_cleanup.py" inventory --folder "<checkout>"
```

It prints JSON: `items` (each with `id`, `kind`, `tier`, `reason`), `notes` and
`summary`. Keep it for A3. If `summary.folder` isn't `<checkout>` or a folder above
it, stop and tell the user. Its `branch` item gives this branch's PR
(`details.pr`), and its `reason` gives the PR's state.

Each of these is a loose end:

- **Working tree**
  - Uncommitted or untracked changes: `git status --porcelain --untracked-files=all`.
  - Files you wrote into the checkout as scratch (a commit message, a log), even
    where git ignores them and `status` doesn't show them. The review report's own
    files, in `.implement-work-item/`, don't count: they go with the worktree.
  - Commits that aren't on the remote. The `branch` item's reason says
    `unpushed`; or its PR isn't merged and
    `git rev-list --count HEAD --not --remotes` isn't 0. (A merged PR's remote
    branch is often gone, so that count means nothing there.)
- **Stash:** a `git stash list` entry that names this branch. Other worktrees
  share the stash, so only report it: never pop or drop.
- **PR:** it's open, or was closed without merging. Or there is none, and the
  branch has commits that `origin/<default>` doesn't.
- **Issues:** an issue the PR closes is still open. Get them from
  `gh pr view <pr> -R <owner>/<repo> --json closingIssuesReferences`, then each
  one's `state` from `gh issue view <its url> --json state`.
- **Sessions this one started:** one's `state` is `working` or `needs_input`, or
  it has an open PR of its own. See **Which sessions** below.
- **What those sessions left behind:** for example, a cleanup reviewer's
  `agent-cleanup-<pr>` worktree in `git worktree list`, or the
  `agent-cleanup-<pr>-claude-md` folder beside it.
- **Still running or scheduled:** a background task, subagent, monitor, dev
  server, cron job (`CronList`) or wakeup this session started that is still
  live.
- **From the conversation.** Reread it, and quote the sentence each one comes
  from:
  - a follow-up you named that has no issue or session card;
  - anything your last summary listed as not verified or still pending, unless
    it has been settled since. If this session published a review report, that
    list is in the report instead: read `not_verified` and `ci` in
    `.implement-work-item/pr-<number>.json`;
  - a doc, test or tracker update that the repo's `CLAUDE.md` requires and that
    wasn't done.

**Which sessions.** `list_sessions` with `linked: true` returns the whole family,
including the session that started this one and its siblings. Those aren't this
session's. Get this session's id from `get_session` with `"self"`, list with
`include_archived: true` and `limit: 100`, and keep only the rows whose
`startedBy` is this session, or a session already kept. Ignore the archived ones. A
row's PR (`prNumber`) is its own only when it isn't this session's PR: a reviewer
sharing this checkout shows this session's.

### A2. If there are any

List them under the group names above, leaving out the empty groups. Do nothing
from A3. Go to Part B.

### A3. If there are none

Do these in order. If a step's own check fails, skip that step and keep the reason
for the report.

1. **Archive the sessions this one started.** List them again first. Archive each
   with `archive_session` if its `state` is `idle` or `unread` (finished, but the
   user hasn't opened it) and it has no open PR of its own. Skip one whose state
   is `failed` or missing, or that the app refuses to archive. Never archive this
   session: that's the user's last step.
2. **Remove the devcontainer, its image, its docker-in-docker volumes and the
   branch.** First make
   sure no other session is busy in this checkout, since it may be using the
   container or the branch: call `list_sessions` with `limit: 1000`, and look for a
   `cwd` inside the checkout whose `state` is `working` or `needs_input`. If there is
   one, skip this step and name that session. It isn't a loose end, and if this
   session didn't start it, never archive it. Without session tools you can't tell,
   so skip this step too. Otherwise pass every `confirm` item's id from A1, verbatim:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/dev_cleanup.py" apply --folder "<checkout>" --ids <id> ...
   ```

   It re-checks each one, and prints what it did in `done` and what it left, with
   the reason, in `skipped`. Don't run `apply` when there are no `confirm` items,
   and never remove what it skipped some other way. `report` items stay (in the
   main worktree the branch is one). Never touch the remote branch; check whether
   it still exists with `git ls-remote --heads origin <branch>`.
3. **Delete this session's review report** (the plugin README's
   "The review report" says what that is). Call `list_artifacts` with `query` `What changed`, and
   find the user's own (`mine`) artifact titled `<repo>#<number> — What changed`,
   for this repo and this session's PR. Delete it with `delete_artifact`. If there
   is none, say there was nothing to delete. If the call is blocked because
   `report_delete_guard.py` didn't run, leave the report and keep that for the
   report: don't delete it some other way.

## Part B: upkeep

### B1. Fast-forward the main worktree

Read "Fast-forwarding a main worktree" in `${CLAUDE_PLUGIN_ROOT}/README.md` and
apply that rule to this session's repo. The main worktree is the first one
`git worktree list` prints. Where the rule doesn't allow the pull, say why and
leave it; report a refused pull with git's message. Touch no other repo, even if
the plugin's own checkout is in one.

### B2. Find review reports left behind

These are the user's own artifacts titled `<repo>#<number> — What changed` that
other sessions left when they were archived without this skill. List them as in
A3.3. Always leave out this session's own report, even when Part A didn't delete
it.

Look up each one's PR, in the repo its title names, with
`gh pr view <number> -R <its owner>/<its repo> --json state`.
If the title doesn't name the owner and `<repo>` isn't this session's repo, take
the owner from the PR link on the artifact's page (`read_artifact`). Offer only
those whose PR is `MERGED` or `CLOSED`. If you can't find a PR, name the artifact
and say so, but don't offer it.

## Report

End with one message:

- **Part A:** the loose ends; or what was done, and what was skipped and why. In
  that second case also:
  - the remote branch, if it still exists;
  - each `report` item, with its reason;
  - that the session is ready to archive, after anything that is still there
    because it was skipped or couldn't be checked. The worktree stays until then,
    because it is this session's working directory.
- **Part B:** whether the main worktree moved, and the reports left behind, as a
  numbered list. If there are any, end by asking which to delete. Once the user
  answers, delete only the ones they accept, with `delete_artifact`.
