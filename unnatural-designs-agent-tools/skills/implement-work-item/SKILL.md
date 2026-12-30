---
name: implement-work-item
description: Implement a triaged work item end to end — check that the plugin and this skill are current, start two review sessions, a correctness reviewer (correctness-review-work-item) and a cleanup reviewer (cleanup-review-work-item), then check the branch and devcontainer, check the work item's claims, surface ambiguity and split work too big for one PR before coding, ship it as a PR, hand the PR to both reviewers, then iterate with them in lockstep until both agree, escalating disagreements to the user, and notify the user with a published per-file review report once they agree, fixing CI failures the PR causes and surfacing unrelated ones. Never merges; the user does.
argument-hint: <issue number or URL, or a description of the work>
disable-model-invocation: true
---

Implement this work item: $ARGUMENTS

You are the **implementer**. Two separate reviewer sessions check your PR:

- the **correctness reviewer** (`correctness-review-work-item`) judges whether the
  PR correctly and completely addresses the work item, starting with
  `/code-review --comment`;
- the **cleanup reviewer** (`cleanup-review-work-item`) runs `/simplify` on the PR
  in a throwaway worktree and reports reuse, simplification, efficiency and
  altitude findings, each with the diff that makes it.

You iterate with both until both agree; the user decides anything you and a
reviewer disagree on.

Never merge the PR, enable auto-merge, or offer to merge it. The user does a
final review and merges it themself.

First, before anything else, load the deferred tools this uses with one
`ToolSearch`: `mcp__ccd_pr__set_monitor`, `mcp__ccd_session__start_session`,
`mcp__ccd_session_mgmt__list_events`, `SendMessage`, `PushNotification`, and the
artifact tools `mcp__claude-artifacts__publish_files`,
`mcp__claude-artifacts__read_comments` and `mcp__claude-artifacts__reply_comment`.
If session tools aren't available here (for example in the CLI), skip step 0.2 and
step 1.6, and at step 3 do step 3.2, then stop, tell the user, and ask whether to
run both reviewers, the correctness reviewer and the cleanup reviewer, as
subagents instead (step 3.3). If `publish_files` isn't available, step 5 says what to
do instead of publishing.

## 0. Check the plugin and skill, then start both reviewers

Do this before you read the work item or any code. Run steps 0.1 and 0.2 in the turn
the user's `/implement-work-item` started, with every command in the foreground, or
the app may refuse the starts (the plugin README's "Reviewing a work item" says
why). Only a check that needs the user moves the starts to a later turn, the one
their reply starts.

1. **Check the plugin and skill:**

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role implementer --skill implement-work-item --check plugin --check skill
   ```

   It prints JSON with a `status` per check (`ok`, `stale` or `unverified`), a
   `detail`, an `owner` (`implementer` or `user`) and, for a stale one, an
   `action`.

   If `plugin` is stale and `implementer`-owned, run its `action`, even when
   `skill` is stale too, then rerun with `--check plugin` alone. If the pull was
   refused (the plugin README's "Fast-forwarding a main worktree" says what
   counts), treat the check as `user`-owned, quoting git's message, or the
   rerun's `detail` if git printed none.

   If a check is still stale and the user hasn't accepted it, go to
   [A stale plugin or skill](#a-stale-plugin-or-skill) and start no reviewer yet.
   Otherwise go on to step 0.2 in this same turn.
2. **Start both reviewers.** In one message, call `start_session` twice, once per
   reviewer, each with `initiation: "user_asked"` (this command is the user's
   request for them), `context: "fresh"`, `use_worktree: false` (both only read
   this checkout), a `title`, and:

   - `name`: `correctness-review-<id>` or `cleanup-review-<id>`, where `<id>` is
     the work item's issue number, or a short slug of it if it has none.
   - `prompt`: `/unnatural-designs-agent-tools:correctness-review-work-item PR to follow <work item>`
     or `/unnatural-designs-agent-tools:cleanup-review-work-item PR to follow <work item>`.
     The work item is the link the user gave, or their text verbatim, plus every
     answer or decision the user has given about the work so far, verbatim. Never
     your paraphrase, plan or summary: the reviewers exist to catch a misreading,
     and your words would carry it over. Both reviewers get the same handoff;
     step 1.6 sends the rest of it, and step 3.1 the PR.
   - `background` (80+ characters): that the user's `/implement-work-item`
     started this session for this review, so it should load the skill its task
     names with the `Skill` tool; the repo's conventions; and that the user
     decides disagreements. Leave out the work and your approach.

   If the app refuses a start, propose that session with
   `initiation: "own_initiative"` and the same `prompt` and `background`, and
   tell the user in one line the app's reason and that they need to start it
   from the card. Once a card-started reviewer's session exists, **catch it
   up**: send it everything the reviewers have been sent so far. That's step
   1.6's message, step 3.1's with the PR's current head SHA, any later round or
   user decision, and, for the cleanup reviewer, that the correctness reviewer's
   Round 1 has ended. Don't wait for the reviewers: each runs its own plugin and
   skill checks, then waits for step 1.6.
3. **Check the branch and devcontainer:**

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role implementer --skill implement-work-item --check branch --check devcontainer
   ```

   - A stale **`implementer`-owned** check: run its `action` (a fast-forward of
     this branch, or a devcontainer rebuild) before any project check runs.
   - A stale **`user`-owned** one: stop, and tell the user the `detail` and the
     `action`. Go on once they've answered.

In both steps 0.1 and 0.3:

- An `unverified` check doesn't stop the run: say so in one line, and name it in
  the PR body's validation notes.
- Go past a stale check only when the user has accepted that named check in this
  conversation, for example while testing an unmerged change to these skills
  from the plugin's checkout. Quote their words to the reviewers, naming the
  checks, so they can go past them too: in step 0.2's `prompt` if they accepted it
  by then, and in step 1.6's handoff. Record the override in the PR body's
  validation notes.

Until step 3.1, a reviewer's turn ending never answers a question you've asked the
user; step 4 says how to handle it.

### A stale plugin or skill

Step 0.1 sends you here with a stale `skill`, or a stale `plugin` that is
`user`-owned or whose pull was refused. Tell the user each one's `detail` and
`action`, and what they can do about it:

- **`plugin`**: fix it, or accept it by name. After a fix this session can go on if
  `skill` is current or accepted. Leave the fix to them (the plugin README's
  "Fast-forwarding a main worktree" says when a skill may pull).
- **`skill`**: accept it by name, or start again in a new session.

Then wait. Act on their reply in the turn it starts, again with every command in the
foreground:

| Their reply | What to do |
|---|---|
| They accept each stale check by name | Go on to step 0.2. |
| They say they fixed `plugin`, and `skill` wasn't stale or they accept it | Run step 0.1 again, both checks, and go where it says. |
| `skill` is stale and they don't accept it | The run ends. |
| They neither fix nor accept a stale `plugin` | The run ends. |

When the run ends, tell the user to run `/implement-work-item` again in a new
session, rather than `/reload-plugins` here, once any stale `plugin` is fixed. Do
nothing else in this session: no reviewers, no claim check, no code, no PR.

### Devcontainer recheck

Wherever this skill says to validate, start with this, after your last edit (the
plugin README's "Freshness preflight" says why):

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role implementer --skill implement-work-item --check devcontainer
```

If it's stale, run its `action`, then validate in the rebuilt container. Rebuild
only while no reviewer's turn is running; if one is, wait for it to end first.

## 1. Understand the work before touching code

1. If the argument names an issue or PR, read it in full with `gh` (body and
   comments). Read the code it touches.
2. Check the work item's claims with a subagent (the `Agent` tool,
   `general-purpose`, `model: "sonnet"`, not a fork), so the check isn't anchored
   on your reading. Its prompt holds the work item as step 0.2 defines it,
   verbatim, and these instructions, with no reading, plan or hypothesis of yours.
   Have it:
   - only read: no edits, commits, pushes or PR comments;
   - list the work item's factual claims: the reproduction, the cause, scope
     claims ("also affects X"), and each "done when" check;
   - mark each **confirmed**, **refuted** or **unverified**, with evidence: a
     `file:line`, or a command and its output. A verdict without evidence counts
     as unverified.

   It runs in the background: keep working on step 1.1 meanwhile, and wait for
   its report before step 1.4, which uses it. Keep the report verbatim; step 1.6
   passes it to both reviewers.
3. State, briefly: what you'll change, where, how you'll test it, what's out of
   scope, and roughly how many lines you'll add. Then decide whether it's one PR
   or several, as [Splitting the work item](#splitting-the-work-item) says.
4. List every ambiguity that would change *what* gets built — conflicting
   requirements, an unstated choice between designs, unclear scope, an acceptance
   criterion you can't check, a refuted claim that changes scope. Answer the ones
   the code or repo docs settle yourself; don't ask about those. Confirmed claims
   need no question. Verify yourself any unverified claim your plan depends on,
   and list it here if you can't.
5. If any remain, or the work item needs splitting, **stop and ask** — end the
   turn with the questions and the proposed slices together, and implement
   nothing. The user's answers become part of the work item. If there's nothing to
   ask, say so in one line and continue.
6. Once the gate passes, send both reviewers the rest of the handoff: one
   `SendMessage` to each (their `local_…` ids), with the same text. It holds a
   line `Claim check:` and step 1.2's report, verbatim; your preflight result,
   each check's name and status, quoting the user's words for any stale check
   they accepted; every answer or decision the user has given since step 0.2,
   verbatim; and, after a split, the `Work item:` line. Each reviewer then writes
   its `Reading:` of the work item and ends its turn. Don't wait for it.

### Splitting the work item

The user reviews every PR by hand, so a work item too big to review comfortably
becomes several **slices**, each a sub-issue with its own run of this skill and
its own PR. This run implements the first.

**When to split.** Propose a split when either holds:

- the work item holds two or more changes that could each merge on their own;
- you expect more than about 400 added lines, tests and docs included, but not
  generated files or moved lines.

Keep it as one PR when you expect fewer than about 150 added lines and nothing
large is deleted or moved, since each slice costs a full run. Keep it as one, too,
when no split meets the rules below; say why in one line, and again in the PR body.

**How to slice.** Use the fewest slices that meet all of these:

- The default branch is correct after each one merges, with its checks passing.
  Each slice carries its own tests and docs; never make a "tests" or "docs" slice
  out of what another slice needs.
- Each slice is one change, which its title can name without "and".
- A large move or rename that the rest builds on is a slice of its own, and comes
  first.
- Where the old and new can coexist, a large removal of the old is a slice of its
  own, and comes last.
- Every requirement and acceptance criterion of the work item is in a slice. One
  that applies to every change, such as "all tests pass", is in each.

**Ask once.** Show the user a table, with one row per slice in the order they'd
merge: its title, what it delivers, the acceptance criteria it takes, its expected
added lines, and the slices that block it. Say why you're proposing the split.
Create nothing until they answer:

| Their reply | What to do |
|---|---|
| They approve the slices | Create them, as below. |
| They change the slices | Create them as changed. Show the table again only if the change leaves something unclear. |
| They want one PR | Go on with the whole work item. Their words go to the reviewers like any other decision. |

**Create the slices** in merge order, following the repo's own issue tracker docs
where it has them:

1. `gh issue create` one issue per slice, with `--parent <issue>` when the work item
   is an issue, `--blocked-by <numbers>` for the slices that block it, and the work
   item's own category and state labels. A blocked slice also gets whatever the repo
   uses to keep agents off blocked work, such as a label.
2. Each body says what to build, its acceptance criteria, and what's out of scope
   because another slice has it. Quote the work item's own words for requirements
   and criteria rather than paraphrasing them, and add the user's answers from step
   1.5 that bear on the slice.
3. If one slice merges after all the others, its body also says that its PR closes
   the parent issue. Otherwise the user closes the parent.
4. Change the parent's state label if it marks the issue ready for an agent, so no
   agent picks up the whole of it: `ready-for-human`, or the repo's equivalent.

Then tell the user each slice's link and which can start now, in a new session with
`/implement-work-item <number>`. Never start those sessions yourself.

**Carry on with the first slice.** From here on it is the work item, wherever this
skill says "work item". Step 1.2's report still stands, so don't run it again. Tell
both reviewers with a line `Work item: <the slice's link>, split from <the original
work item>`, followed by the user's words approving the split, verbatim. It goes in
your next message to them: step 1.6's, or step 3.1's if that one has gone.

## 2. Implement and open the PR

1. Never work on the default branch. If you're on it, create a feature branch
   with a name you choose and say which; invoking this command is the go-ahead,
   so don't stop to ask.
2. Implement, including the docs and tests the change needs. Validate with the
   project's own checks (tests, linters) and fix what fails. Run every check the
   repo's docs say covers the files you changed, including slow or manual ones;
   if you skip one, say which and why in the PR.
3. Commit (signed, per the repo's rules). Before you push, count the lines the
   branch adds (`git diff --numstat -M origin/<default>...HEAD`), leaving out
   generated files. If that's over the limit in
   [Splitting the work item](#splitting-the-work-item), the user hasn't already
   chosen one PR, and part of the work could merge on its own, stop and propose a
   split as that section says, with a part that's already written as the first
   slice. Once they approve, commit the rest to a local branch of its own, and
   name that branch in the slices it belongs to.
4. Push, and open a PR whose body links the work item and says how it was
   validated. Note the PR number.

## 3. Hand the PR to both reviewers, then the CI monitor

1. `SendMessage` both reviewers the PR number, its head SHA, every answer or
   decision the user has given since step 1.6, verbatim, and the `Work item:`
   line if you split the work item since then. Each runs its preflight's branch
   and devcontainer checks against that head, then Round 1.
2. Turn on the app's CI monitor so CI failures and the user's PR comments wake you:
   `mcp__ccd_pr__set_monitor` with `auto_fix: true` and the PR's URL. If the call is
   denied, tell the user in one line that neither will wake you until they turn on
   Auto-fix in the PR bar or allow the call.
3. **Subagent path** (only when the user said yes to it at the top). Run each
   reviewer as a `general-purpose` subagent whose prompt says it runs as a
   subagent, gives its skill file
   (`${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md`) to read and follow, and
   gives as its arguments the PR number, the work item as step 0.2 defines it
   (after a split, the slice's link and the `Work item:` line; with every user
   decision since, and any stale check the user accepted, quoting their words),
   then a line `Claim check:` and step 1.2's report, verbatim. Run the
   correctness reviewer through its Round 1 first, then the cleanup reviewer, which runs `/simplify` itself in a worktree it adds outside
   the main checkout. Later rounds continue each with `SendMessage`; a
   subagent's reply is its final message. Then go to step 4.

Then end your turn. The app continues you when a reviewer finishes, CI fails or a
PR comment arrives; don't poll. If the app stops continuing you (it holds notes
after many in a row), the loop resumes from the held note on the user's next
message.

## 4. Iterate to agreement, in lockstep

Rounds run in **lockstep**: every round goes to both reviewers, and you answer no
finding until both have returned a verdict for it. You then send one combined
round, so both reviewers' next verdicts refer to the same head. A round is your
dispositions going out and both verdicts coming back.

The reviewers address nothing to the user, so whatever of theirs needs the user
reaches them only through you. Whenever this step stops to wait on the user,
send a one-line `PushNotification` first, then give the details in your message.

Each time you're continued, read the full final message of any reviewer whose
turn ended with `list_events` (the notice quotes only the first ~400
characters), handle what woke you by its row in this table, then check step 5's
condition. The last two columns say what each event calls for besides that:

- **A round?** What the reviewers get:
  - **Round**: a round, to both reviewers.
  - **Message**: a message that isn't a round.
  - **Wait**: nothing for now.
- **Republish?** Whether the user's report needs updating:
  - **Yes**: republish it, when or as the cell says.
  - **No**: leave it as it is.

Republishing puts a new version of [the report](#the-report) at the link the user
already has, so it keeps matching the PR while they review. Do it last, once you've
handled the event and pushed any fix, so the report describes the head you leave
behind. There's nothing to republish until step 5 has published the report for the
first time: before that, read every **Yes** as **No**.

| Event | What to do | A round? | Republish? |
|---|---|---|---|
| **The correctness reviewer's Round 1 ended** | Read its review comments (`gh api repos/{owner}/{repo}/pulls/<number>/comments`) and take its thread ids from its final message, not from GraphQL `pullRequest.reviewThreads`, which also returns the user's threads. `SendMessage` the cleanup reviewer that the correctness reviewer's Round 1 has ended, with the PR head SHA and the correctness thread ids. Fix nothing yet. | Message | No |
| **A reviewer's turn ended with no `VERDICT:` line** (before the PR, its preflight or `Reading:` turn; after it, it's waiting on its own subagent) | That isn't a verdict: wait. | Wait | No |
| **The cleanup reviewer's turn ended with `Not posted yet`** | That isn't its Round 1 verdict. If the correctness reviewer's Round 1 has ended, send it the message saying so, even if you already have; otherwise wait. | Message or Wait | No |
| **A reviewer's verdict for the current round came in** | If the other's hasn't, end your turn and wait. Once both are in, answer every finding as [Both verdicts are in](#both-verdicts-are-in) says. | Wait, then Round if there are findings to answer | Yes, once both are in and any fixes are pushed |
| **A reviewer reports `preflight` naming only `implementer`-owned checks** | That finding isn't the PR's, and it's yours to fix without the user: see [A preflight report you fix](#a-preflight-report-you-fix). | Message | No |
| **A reviewer reports `isolation`, `simplify run failed`, `head moved`, or `preflight` naming any `user`-owned check** | That finding isn't the PR's, and the user has to clear it: see [A report the user clears](#a-report-the-user-clears). | Wait, then Message | No |
| **Both verdicts are `AGREE`, but a thread waits on a joiner** | Once the joiner has replied `Satisfied`, message the thread's opener that every joiner on those thread ids is satisfied. Its verdict comes back as usual. | Message | No |
| **CI failed** on the latest commit | Read the failing logs and decide whether this PR caused it: see [A CI failure](#a-ci-failure). | Round if the PR caused it, otherwise Wait | Yes, whether you fixed it or judged it unrelated |
| **A merge conflict** | Rebase, once both reviewers are done with the current round: see [A merge conflict](#a-merge-conflict). | As **A rebase** | As **A rebase** |
| **A rebase**, from a merge conflict or from a `/update-pr-base` the user ran in this session | Decide whether the reviewers need to see it: see [A rebase](#a-rebase). | Round, or Wait when every skip condition holds | Yes, a skipped round included |
| **A review comment a reviewer posted mid-round** | Ignore it and wait for its verdict. | Wait | No |
| **A message from the user** | Act on it, and relay any decision or new requirement in it to both reviewers quoting their words, so neither flags it as a misreading. A `/update-pr-base` they ran here isn't relayed as such: handle it as [A rebase](#a-rebase) says. | Message if there's something to relay, otherwise Wait | Yes, if it changed the PR or a finding's outcome |
| **A review comment from the user on the PR**: its thread is in neither reviewer's list of thread ids | Handle it like a message from the user, and reply on the thread: see [The user's PR review comment](#the-users-pr-review-comment). | As **A message from the user** | As **A message from the user** |
| **A comment the user sent to Claude from the report** | Read its thread (`read_comments`) and handle it like a message from the user, then reply in that thread (`reply_comment`) with what you did. | As **A message from the user** | As **A message from the user** |
| **The PR merged or closed.** The CI monitor doesn't report this: the user says so, or you see it while handling something else | Tell the user the PR's state, and that `/wrap-up` in this session deletes the report. If it merged and other slices were blocked only by this one, take off the label that marked them blocked and tell the user they can start. The loop is over. | Wait | No |

**Escalate to the user** — stop iterating, present both positions side by side
with each session's reasoning, and wait — when, for either reviewer's findings:

- a finding you disputed is still held by that reviewer after its reply (you
  disagree on *whether* to address it), or
- you agree it needs addressing but disagree on *how*, or
- one reviewer returns `VERDICT: <n> OPEN` three rounds in a row with no message
  from the user in between (the loop isn't converging). Keep a separate count
  per reviewer.

Relay the user's decision to both reviewers as above, then continue.

### Both verdicts are in

1. Decide each finding, from either reviewer, on its merits, never by deference:
   **accept** or **dispute** (explain concretely why it's wrong or out of scope).
2. Fix the accepted findings. For a cleanup finding, apply its diff from the
   cleanup reviewer's final message locally (save it to a file, then
   `git apply -3`, since it's against the head that reviewer reviewed) and check
   the result. Commit the fixes as new commits, never by amending existing ones.
   How many is up to you: one commit can fix several findings, and one finding can
   take several commits. Validate, then push.
3. Reply on every reviewer thread with its disposition (the commit or commits that
   fixed it, or why it was dropped). Reviewers resolve threads, not you.
4. `SendMessage` **both** reviewers (their `local_…` ids) the same round: every
   disposition, marked with the reviewer and thread id it answers (a joined
   thread's disposition reaches both), the fix commits, the old and new head
   SHAs, each reviewer's thread ids, and any rebase you skipped since the last
   round ([A rebase](#a-rebase) says what to report).

### A preflight report you fix

No `PushNotification`, no wait for the user. Once no reviewer's turn is running,
fix each check the report names:

- `devcontainer`: run its `action`;
- `plugin`: unless `--check plugin` now comes back `ok` (your fix for the other
  reviewer may have done it), run its `action` and check again as step 0.1 does. If
  the pull is refused, handle it as
  [A report the user clears](#a-report-the-user-clears), quoting what step 0.1
  says to quote;
- `branch` (local HEAD isn't the PR head): push the local commits the PR head
  lacks, once you know why they're there.

Then message that reviewer to run its preflight again and, once it has the PR,
redo Round 1. If you can't explain a `branch` difference, or the same check comes
back stale after your fix, handle it as
[A report the user clears](#a-report-the-user-clears).

### A report the user clears

Tell the user what the reviewer reported and wait. Once they say it's fixed:

- for a stale `plugin` or `skill`, replace the reviewer, since its session can't
  refresh the skill it loaded (the plugin README's "Freshness preflight" says
  why). `SendMessage` it that a new reviewer replaces it and it should stop, then
  start the new one as step 0.2 says, in the turn the user's reply started. Catch
  it up as step 0.2 says for a card-started one, and use its id from then on.
  When only `skill` is stale there's nothing for the user to fix: ask for their
  go-ahead, since the start needs a turn their message began;
- otherwise, message that reviewer to run its preflight again and, once it has
  the PR, redo Round 1.

### A CI failure

- **Unrelated**: the same check also fails on the default branch's latest commit,
  or the logs point at something the PR doesn't touch. Don't fix it in this PR;
  surface it to the user with that evidence (in step 5's report, or a brief
  `PushNotification` and message if you've already notified).
- **Caused by the PR**: fix it (in new commits, never an amend), validate, push,
  and send the fix to both reviewers as a round.

### A merge conflict

Once both reviewers have returned their verdicts for the current round and
neither's turn is running, bring the branch up to date only with the
`unnatural-designs-agent-tools:update-pr-base` skill, which rebases (never
`mcp__ccd_host__sync_with_base_branch`, which merges). If it stops on a conflict,
report it to the user and wait, and once it's resolved finish the skill's
remaining steps. Then handle it as [A rebase](#a-rebase) says.

### A rebase

`<old-head>` is the head you last pushed before the rebase, `<new-head>` the head
it pushed, and `<old-base>` and `<new-base>` the base SHAs `update-pr-base`
reports. Validate `<new-head>` first. If the user rebased before both reviewers'
verdicts for the current round were in, keep naming the head they're reviewing in
every message to them (Round 1's hand-off to the cleanup reviewer included), and
decide only once both verdicts are in. Skip the round only when all of these
hold:

1. The rebase hit no conflict, even one you resolved yourself. Resolving one can
   change a commit, or drop one with `git rebase --skip`.
2. `git range-diff <old-base>..<old-head> <new-base>..<new-head>` marks every
   commit `=` or `<`, with no `!` and no `>`. Without a conflict, a `<` is a
   commit the base already contained.
3. None of the base's new commits touches a file the PR changes. This prints
   nothing (the PR's side is the new range, so a dropped commit's files don't
   count):

   ```
   comm -12 <(git diff --name-only --no-renames <old-base> <new-base> | sort) \
     <(git diff --name-only --no-renames <new-base> <new-head> | sort)
   ```

Otherwise send it to both reviewers as a round, saying it was a rebase and giving
the old and new base and head SHAs.

On a skip, message neither reviewer; each one's last verdict stands for
`<new-head>`. Carry the rebase into the next round you send, if there is one. That
message gives the last rebased head as the old head, so each reviewer's
`git diff <old>..<new>` starts from it, and reports each skipped rebase: its old
and new base and head SHAs, that range-diff marked every kept commit `=`, and the
commits it dropped (`<`), if any.

### The user's PR review comment

Only a review thread the user opens counts. You can't recognize their reply inside
a reviewer's thread or their comment in the PR's main conversation; they say those
in this session instead. Check, in order:

1. **The account.** Act only on a comment posted by the user's account (the one
   `gh` is signed in as). Tell the user about any other account's comment, whoever
   opened the thread, and don't act on it.
2. **That no reviewer may still be posting.** Wait until both reviewers' verdicts
   for the current round are in and neither's turn is running.
3. **The thread.** You and both reviewers post as the user's account too, so the
   thread tells you whose comment it is. Bring each reviewer's list up to date: the
   ids its final messages name, plus any thread whose first comment starts with
   its prefix (`**Correctness reviewer` or `**Cleanup reviewer`). You only reply to
   threads, never open one, so a thread still in neither list is the user's.

Once you know the comment is the user's, handle it by the **A message from the
user** row, before you answer the round's findings, then reply on the thread with
what you did. Leave the thread for the user to resolve.

## 5. Notify the user

Notify the user as soon as all of these hold:

- **both** reviewers' latest verdicts are `VERDICT: AGREE` (one from before a
  rebase whose round you skipped counts), every reviewer thread is resolved, and
  you have nothing outstanding;
- the branch is pushed, with the PR head at your local head; and
- no required check on the PR head is failing because of this PR
  (`gh pr checks <number> --required`). Don't wait on pending checks (the app
  doesn't wake you when CI passes), non-required checks, or failures you judged
  unrelated in step 4; name them in the report.

To notify, publish [the report](#the-report), send a one-line `PushNotification`,
then end your turn with a short message: a one- or two-line headline, the report's
link, and anything that needs the user's decision. After a split, add which slices
this PR's merge unblocks. Leave the detail to the report.

**If you can't publish**, because `publish_files` isn't available (for example in the
CLI) or the call is denied or fails, send the `PushNotification`, then end your turn
with the report's contents, listed below, as the message. When it's a republish that
fails, tell the user that the published report is out of date, and what changed since.

### The report

A private artifact for the user's review before merging, kept current until the PR
merges or closes. You maintain a JSON state file and a script renders the page, so
never edit the HTML. The report holds:

- **Per file**: what changed and why, with files that serve one change next to each
  other. Point at the parts most worth a careful look.
- **Review outcome**: each finding, by reviewer, and whether it was fixed
  (commit) or dropped (why, and who decided). Name any unresolved thread that
  isn't a reviewer's, and any rebase whose round you skipped since the last
  round.
- **CI** on the PR head: required checks passed or still running; any
  non-required failure (and whether you're fixing it); any unrelated failure,
  with the evidence.
- **Not verified**: anything no check covered, including any check the docs
  require that you didn't run (step 2.2) and any `unverified` preflight check.

To publish or republish it:

1. Write or update `.implement-work-item/pr-<number>.json` at the worktree's root.
   Its schema is `${CLAUDE_PLUGIN_ROOT}/scripts/render_report.schema.json`, and step
   2's script refuses a file that doesn't match it. Bring every part up to date with
   the PR head, each reviewer's latest verdict included, and read CI again each time,
   with the commands the schema gives.
2. With the PR head checked out, render the page:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/render_report.py" <number>
   ```

   It keeps git from tracking `.implement-work-item/`, and prints the `page`, its
   `title` and any `warnings`. Fix what a warning names in the state file and
   render again.
3. Call `publish_files` with the page as `index.html`.
   - **The first time**, pass the printed `title` exactly, since `/wrap-up` finds
     the report by it, and `icon: "review"`.
   - **After that**, pass the `slug` and `base_version` from the state file's
     `artifact` instead.

   Then record the returned slug and version in `artifact`.

## 6. After notifying

Step 4's table still applies: handle each event by its row, the user's PR review
comments and their comments on the report included.

A CI failure on the PR head still wakes you (step 3's monitor). If the PR caused
it, send a brief `PushNotification` and message saying you have work left, with a
concise summary of what failed, before you fix it as its row says. Whenever the PR
head has changed since you last notified, notify again with a short update and the
report's link once step 5's conditions hold for the new head.

Leave both reviewer sessions running, since a CI fix needs their review; the user
archives them.
