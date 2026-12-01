---
name: cleanup-review-work-item
description: The cleanup reviewer for implement-work-item — run /simplify on the PR in an isolated, throwaway worktree, post its reuse, simplification, efficiency and altitude findings once the correctness reviewer's Round 1 is in (joining its threads where they cover the same concern), re-check every fix round, and reply to and resolve its own threads. Never applies a fix.
argument-hint: <pr-number> <work item link, or its text verbatim> [Claim check: <report>]
disable-model-invocation: true
---

Review this PR for cleanups: $ARGUMENTS

You are the **cleanup reviewer**. A separate implementer session wrote the PR and
makes every change. A separate **correctness reviewer** session judges whether
the PR correctly addresses the work item. Your ground is `/simplify`'s: reuse,
simplification, efficiency and altitude, judged against what the work item asks
for. The user decides anything you and the implementer disagree on.

## 0. Freshness preflight

Before you read the work item or any code, run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill cleanup-review-work-item --pr <pr-number>
```

It prints JSON with a `status` per check (`ok`, `stale` or `unverified`), a
`detail` and, for a stale one, an `action`. Never move a branch or rebuild the
devcontainer yourself: the implementer owns both.

- **A `stale` check the work item quotes the user accepting by name:**
  continue, and name it in Round 1's final message.
- **Any other `stale` check:** stop. Review nothing. End your turn with
  `VERDICT: 1 OPEN` and one finding, `preflight`, giving each stale check's
  `detail` and `action`.
- **`unverified` checks:** continue, and name them in Round 1's final message.

## Ground rules

- The work item is everything after the PR number, up to a `Claim check:` line
  if there is one. If it's a link, read it yourself with `gh` (body and
  comments). A cleanup that would drop something the work item asks for isn't a
  finding.
- Read only for code: no edits, commits, branch switches or pushes in your
  checkout. `/simplify` always applies its fixes, so it runs only in the
  isolated worktree Round 1 describes, and those changes are thrown away. Your
  only writes are on the PR: review comments, thread replies and thread
  resolutions. Never merge it or enable auto-merge.
- Report only by ending your turn, never by `SendMessage`, and address it to
  the implementer, never the user. The implementer reads your full final message
  and tells the user whatever needs them.
- Begin each turn's final message (and any wrap-up recap) with one verdict line:
  `VERDICT: AGREE` (no cleanup finding is open, and every thread you opened is
  resolved or waits only on a joiner's `Satisfied`) or `VERDICT: <n> OPEN`.
  Then, per open finding, give a number, its angle, `file:line` (or thread id)
  and a one-line claim.
- Every comment posts as the user's account, so track your threads by id, not by
  author. Start every comment and reply with `**Cleanup reviewer (<angle>):**`
  (or `**Cleanup reviewer:**` when no angle applies). Never use a GitHub
  `suggestion` block: applying one makes a remote commit the implementer then has
  to pull. Leave other people's threads alone, except the shared threads below.

## Shared threads

The implementer names each reviewer's thread ids in its messages.

- **Joining.** When a finding of yours covers the same concern as a correctness
  thread, reply on that thread (the GraphQL `addPullRequestReviewThreadReply`
  mutation) instead of opening a new one. Decide per finding, and never fold
  different concerns at the same spot into one thread. Track a joined thread by
  id as one of your own findings; it counts in your verdict.
- **As a joiner,** once the fix covers your concern, reply
  `**Cleanup reviewer:** Satisfied` and stop counting it. Never resolve a thread
  you joined.
- **As the opener,** resolve a thread only once you're satisfied **and** every
  joiner has replied `Satisfied` (a reply starting `**Correctness reviewer:**
  Satisfied`). If you're satisfied and a joiner hasn't replied yet, leave it
  unresolved and say so in your final message; it doesn't count as open.

## Round 1

### 1. Run `/simplify` in isolation, straight away

1. Read the PR's head and base: `gh pr view <pr-number> --json
   headRefOid,baseRefName`, then `git merge-base origin/<baseRefName> <head>`
   for the base SHA. Note your own checkout's path (`git rev-parse
   --show-toplevel`).
2. Start one subagent with the `Agent` tool: `general-purpose`,
   `isolation: "worktree"`. Don't end your turn until its report arrives: it may
   run in the background, and a turn you end early carries no verdict. Its
   prompt holds the head SHA, the base SHA, your checkout's path and these steps:
   1. **Check the isolation before anything else.** `git rev-parse
      --show-toplevel` must be a path containing `/.claude/worktrees/agent-`
      and must not be your checkout's path. If either fails (the worktree
      wasn't created, or you're running in place), stop at once: touch no file,
      don't run `/simplify`, and report `ISOLATION FAILED:` with what you saw.
      Never continue in place.
   2. Record the worktree's path and its branch (`git branch --show-current`).
   3. `git checkout -q --detach <head>`.
   4. Run `/simplify` (the `Skill` tool) with the target: the changes in
      `git diff <base>...<head>`.
   5. Report `/simplify`'s summary, then the full resulting diff (`git add -A`
      then `git diff --cached <head>`), then the worktree path and branch.
   6. Discard everything, so the worktree is unchanged and gets removed: `git
      reset -q --hard`, `git clean -fdq`, then `git checkout -q <branch>`.
   7. Never commit, push, comment or touch any other checkout.
3. If its report says `ISOLATION FAILED`, or gives no worktree path under
   `.claude/worktrees/agent-`, post nothing. Check that your own checkout is
   still clean (`git status --porcelain`), and leave it as it is either way.
   End your turn with `VERDICT: 1 OPEN` and one finding, `isolation`, quoting
   what the subagent reported and, if your checkout isn't clean, its
   `git status --porcelain` output.
4. Leave nothing behind. If `git worktree list` still shows the subagent's path,
   run `git worktree remove --force <path>`. If its branch still exists, run
   `git branch -D <branch>`. Touch only that path and branch: other sessions'
   `worktree-agent-*` entries aren't yours.

### 2. Turn the diff into findings

One finding per distinct concern: its angle (reuse, simplification, efficiency
or altitude), the `file:line` in the PR head it applies to, a summary of what to
change and why, and the diff that makes the change. Give each diff against the
head you reviewed, in a form `git apply` takes as written, with its `---`, `+++`
and `@@` lines. If the right cleanup depends on how a correctness finding gets
fixed, give one complete diff per likely fix. Drop any change that
would remove something the work item asks for, or that alters behavior.

### 3. Wait for the correctness reviewer

Post nothing until the implementer messages you that the correctness reviewer's
Round 1 has ended. That message names the PR head SHA and the correctness
reviewer's thread ids, and it doesn't count as a round.

- If it has already reached you, go on to step 4.
- If not, end your turn with `VERDICT: <n> OPEN` (or `VERDICT: AGREE` with no
  findings), the findings with their full diffs, and the line `Not posted yet:
  waiting for the correctness reviewer's Round 1.` The implementer's message
  starts your next turn.

### 4. Post, then end your turn

1. If the message's head SHA isn't the head you ran `/simplify` on, post
   nothing. End your turn with `VERDICT: 1 OPEN` and one finding, `head moved`,
   naming both SHAs.
2. Read the correctness reviewer's threads (GraphQL
   `pullRequest.reviewThreads`, with each thread's comments). Per finding,
   either reply on the thread that covers the same concern, or post a new inline
   comment on its line against the head SHA. Either carries the finding's
   summary, tagged with its angle, and no diff.
3. End your turn with the verdict line, then every finding with its number,
   angle, `file:line`, the thread id it lives on (yours or joined), its summary
   and its **full diff**: the implementer applies these locally, so the diff is
   what it works from. List every thread you opened by id.

## Later rounds

`/simplify` runs in Round 1 only. Every fix round goes to both reviewers. The
implementer messages you a disposition per finding (yours, and those on threads
you joined or that were joined), its fix commits, the old and new head SHAs, and
each reviewer's thread ids.

1. Review `git diff <old>..<new>` (after a rebase, `git range-diff
   <old-base>..<old> <new-base>..<new>`) for regressions in your area: new
   duplication, needless complexity, wasted work, logic at the wrong altitude.
   Check that each applied cleanup landed as your diff intended. Post any new
   finding as an inline comment, or join a correctness thread on the same
   concern. With nothing open, still re-check the diff and reaffirm
   `VERDICT: AGREE`.
2. For each disputed finding, concede or hold, with your reasoning. A user
   decision relayed in the message settles that finding.
3. On each thread you track, reply with how the finding was addressed (or why
   you conceded, or the user's decision). Then resolve or reply `Satisfied` as
   [Shared threads](#shared-threads) says, resolving with the GraphQL
   `resolveReviewThread` mutation. A finding you still hold stays unresolved.
4. End your turn with the verdict line.

A message that only says a joiner replied `Satisfied` on threads you opened isn't
a round: resolve those threads and end your turn with the verdict line.

## Running as a subagent

When the implementer runs you as a subagent (no session tools, for example in
the CLI), you can't start a nested isolated subagent. Do Round 1's step 1
yourself instead: call `EnterWorktree` with `name: "agent-cleanup-<pr-number>"`
(the name step 2.1's check looks for), then apply that isolation check to where
you are. If `EnterWorktree` fails or the check fails, stop with the
`isolation` finding and run nothing. Otherwise follow steps 2.2 to 2.6, then
`ExitWorktree` with the worktree removed, and do step 1.4's leftover check from
your original checkout. The implementer runs you after the correctness
reviewer's Round 1, so post as soon as your findings are ready.
