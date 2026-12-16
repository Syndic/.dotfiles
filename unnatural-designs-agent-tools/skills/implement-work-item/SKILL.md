---
name: implement-work-item
description: Implement a triaged work item end to end — start two review sessions, a correctness reviewer (correctness-review-work-item) and a cleanup reviewer (cleanup-review-work-item), run a freshness preflight, check the work item's claims and surface ambiguity before coding, ship it as a PR, then iterate with both reviewers in lockstep until both agree, escalating disagreements to the user, and notify the user with a per-file summary once they agree, fixing CI failures the PR causes and surfacing unrelated ones. Never merges; the user does.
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
`mcp__ccd_session_mgmt__list_events`, `SendMessage` and `PushNotification`. If
session tools aren't available here (for example in the CLI), skip step 0's
reviewer starts and every message to the reviewers before step 3. After the PR,
skip step 3.1: do step 3.2, then stop, tell the user, and ask whether to run both
reviewers, the correctness reviewer and the cleanup reviewer, as subagents instead
(step 3.3).

## 0. Start the reviewers, then check freshness

### Start both reviewers

Start them now, in the turn your command started, before the preflight or any
other step that could end the turn: the app allows these starts only in a turn
the user's own words started (the plugin README's "Reviewing a work item" says
why that means now).

1. In one message, call `start_session` twice, once per reviewer, each with
   `initiation: "user_asked"` (this command is the user's request for them),
   `context: "fresh"`, `use_worktree: false` (both only read this checkout), a
   `title`, and:

   - `name`: `correctness-review-<id>` or `cleanup-review-<id>`, where `<id>` is
     the work item's issue number, or a short slug you choose for a work item
     with no issue.
   - `prompt`: `/unnatural-designs-agent-tools:correctness-review-work-item pr-to-follow <work item>`
     or `/unnatural-designs-agent-tools:cleanup-review-work-item pr-to-follow <work item>`.
     The work item is the link the user gave, or their text verbatim, plus every
     answer or decision the user has given about the work so far, verbatim. Never
     your paraphrase, plan or summary: the reviewers exist to catch a misreading,
     and your words would carry it over. Both reviewers get the same handoff.
   - `background` (80+ characters): the repo's conventions, and that the user
     decides disagreements. Leave out the work and your approach.

   If the app refuses a start, propose that session with
   `initiation: "own_initiative"` and the same `prompt` and `background`, and
   tell the user in one line the app's reason and that they need to start it
   from the card.
2. Each reviewer runs its plugin and skill checks, then waits. Everything else
   reaches both by `SendMessage` (their `local_…` ids): step 1.6's context, then
   step 3.1's PR. A reviewer still waiting as a card gets each message once the
   user starts it. Their turns before Round 1 end with no `VERDICT:` line; when
   one of them continues you, carry on where you were. A `preflight` finding
   from a reviewer's first turn names the same plugin checkout as your own
   preflight: handle it there, not in step 4.

### Freshness preflight

Before you read the work item or any code, run:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role implementer --skill implement-work-item
```

It prints JSON with a `status` per check (`ok`, `stale` or `unverified`), a
`detail`, an `owner` (`implementer` or `user`) and, for a stale one, an
`action`. Act on each stale check by its `owner`:

- **`implementer`**: run its `action` (a fast-forward, or a devcontainer
  rebuild) before any check runs.
- **`user`**: stop, and tell the user the `detail` and the `action`. Never pull
  the plugin's checkout yourself: it's the user's live install.

**A stale `plugin` or `skill` check ends this run**, since this session and both
reviewers loaded the stale skill text:

1. Tell the user each stale check that isn't `implementer`-owned, with its
   `detail`, and its fix: for `plugin`, the pull its `action` names. Leave the
   `implementer`-owned ones to the next run's preflight.
2. Once they say it's done (there's nothing to do if only `skill` is stale),
   confirm a stale `plugin` with `--check plugin`; this session's `skill` check
   stays stale, which is why the run ends. Then tell them to run the command
   again in a new session.
3. `SendMessage` both reviewers that the run has ended, so they stop
   (`dismiss_task` one still waiting as a card). Do no further work here.

An `unverified` check doesn't stop the run: say so in one line, and name it in
the PR body's validation notes.

Go past a stale check only when the user has accepted that named check in this
conversation, for example while testing an unmerged change to these skills from
the plugin's checkout. Quote their words to both reviewers in step 1.6's
message, naming the checks, so the reviewers can go past them too, and record
the override in the PR body's validation notes.

**Devcontainer recheck.** Wherever this skill says to validate, start with
this, after your last edit (the plugin README's "Freshness preflight" says why):

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role implementer --skill implement-work-item --check devcontainer
```

If it's stale, run its `action`, then validate in the rebuilt container. Rebuild
only while no reviewer is running a round (its turns before Round 1 don't use
the container); if one is, wait for its verdict first.

## 1. Understand the work before touching code

1. If the argument names an issue or PR, read it in full with `gh` (body and
   comments). Read the code it touches.
2. Check the work item's claims with a subagent (the `Agent` tool,
   `general-purpose`, `model: "sonnet"`, not a fork), so the check isn't anchored
   on your reading. Its prompt holds the work item as step 0 defines it,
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
3. State, briefly: what you'll change, where, how you'll test it, and what's out
   of scope.
4. List every ambiguity that would change *what* gets built — conflicting
   requirements, an unstated choice between designs, unclear scope, an acceptance
   criterion you can't check, a refuted claim that changes scope. Answer the ones
   the code or repo docs settle yourself; don't ask about those. Confirmed claims
   need no question. Verify yourself any unverified claim your plan depends on,
   and list it here if you can't.
5. If any remain, **stop and ask** — end the turn with the questions and implement
   nothing. The user's answers become part of the work item. If none remain, say
   so in one line and continue.
6. `SendMessage` both reviewers the same context, before any implementation:
   - a line `Claim check:` and step 1.2's report, verbatim;
   - step 0's preflight report, with the user's words accepting any stale check,
     quoted;
   - every answer or decision the user has given since step 0's starts, step
     1.5's answers included, verbatim. Never your paraphrase or plan.

## 2. Implement and open the PR

1. Never work on the default branch. If you're on it, create a feature branch
   with a name you choose and say which; invoking this command is the go-ahead,
   so don't stop to ask.
2. Implement, including the docs and tests the change needs. Validate with the
   project's own checks (tests, linters) and fix what fails. Run every check the
   repo's docs say covers the files you changed, including slow or manual ones;
   if you skip one, say which and why in the PR.
3. Commit (signed, per the repo's rules), push, and open a PR whose body links the
   work item and says how it was validated. Note the PR number.

## 3. Hand the PR to the reviewers, then the CI monitor

1. `SendMessage` both reviewers the PR number and its head SHA, plus any user
   decision since step 1.6's message, verbatim. That starts their Round 1.
2. Turn on the app's CI monitor so failures wake you: `mcp__ccd_pr__set_monitor`
   with `auto_fix: true` and the PR's URL. If the call is denied, tell the user in
   one line that CI failures won't wake you until they turn on Auto-fix in the PR
   bar or allow the call.
3. **Subagent path** (only when the user said yes to it at the top). Run each
   reviewer as a `general-purpose` subagent whose prompt says it runs as a
   subagent, gives its skill file
   (`${CLAUDE_PLUGIN_ROOT}/skills/<name>/SKILL.md`) to read and follow, and
   gives as arguments the PR number, then the work item as step 0 defines it
   (with every user decision since, and the user's words accepting any stale
   check, verbatim), then a line `Claim check:` and step 1.2's report, verbatim.
   Run the correctness reviewer through its Round 1 first, then the cleanup
   reviewer, which runs `/simplify` itself in a worktree it adds outside the
   main checkout. Later rounds continue each with `SendMessage`; a subagent's
   reply is its final message. Then go to step 4.

Then end your turn. The app continues you when a reviewer finishes or CI fails;
don't poll. If the app stops continuing you (it holds notes after many in a row),
the loop resumes from the held note on the user's next message.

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
characters), handle what woke you, then check step 5's condition:

- **The correctness reviewer's Round 1 ended.** Read its review comments
  (`gh api repos/{owner}/{repo}/pulls/<number>/comments`) and its thread ids
  (GraphQL `pullRequest.reviewThreads`). `SendMessage` the cleanup reviewer that
  the correctness reviewer's Round 1 has ended, with the PR head SHA and the
  correctness thread ids. That message isn't a round. Fix nothing yet.
- **A reviewer's turn ended with no `VERDICT:` line** (a turn before its Round 1,
  or it's waiting on its own subagent). That isn't a verdict: wait.
- **The cleanup reviewer's turn ended with `Not posted yet`.** That isn't its
  Round 1 verdict. If you've already sent it the Round 1 message, send it again;
  otherwise wait.
- **A reviewer's verdict for the current round came in.** If the other's hasn't,
  end your turn and wait. Once both are in:
  1. Decide each finding, from either reviewer, on its merits, never by
     deference: **accept** or **dispute** (explain concretely why it's wrong or
     out of scope).
  2. Fix each accepted finding in a new commit, never an amend. For a cleanup
     finding, apply its diff from the cleanup reviewer's final message locally
     (save it to a file, then `git apply -3`, since it's against the head that
     reviewer reviewed), check the result, and commit it. Validate, then push.
  3. Reply on every reviewer thread with its disposition (the fix commit, or why
     it was dropped). Reviewers resolve threads, not you.
  4. `SendMessage` **both** reviewers (their `local_…` ids) the same round:
     every disposition, marked with the reviewer and thread id it answers (a
     joined thread's disposition reaches both), the fix commits, the old and new
     head SHAs, each reviewer's thread ids, and any rebase you skipped since the
     last round (**A rebase** below says what to report).
- **A reviewer reports `preflight` naming only `implementer`-owned checks.**
  That finding isn't the PR's, and it's yours to fix without the user: no
  `PushNotification`, no wait. Once no reviewer's turn is running, fix each:
  - `devcontainer`: run its `action`;
  - `branch` (local HEAD isn't the PR head): push the local commits the PR
    head lacks, once you know why they're there.

  Then message that reviewer to run its preflight again and redo Round 1. That
  message isn't a round. If you can't explain a `branch` difference, or the same
  check comes back stale after your fix, treat it as the next bullet does.
- **A reviewer reports `isolation`, `simplify run failed`, `head moved`, or
  `preflight` naming any `user`-owned check.** That finding isn't the PR's.
  Tell the user what the reviewer reported and wait. Once they say it's fixed:
  - for a stale `plugin` or `skill`, the reviewer's loaded skill refreshes only
    when its command runs again, so ask the user to rerun that command in the
    reviewer's session (or start a new reviewer);
  - otherwise, message that reviewer to run its preflight again and redo
    Round 1.
- **Both verdicts are `AGREE`, but a thread waits on a joiner.** Once the joiner
  has replied `Satisfied`, message the thread's opener that every joiner on those
  thread ids is satisfied. That message isn't a round; its verdict comes back as
  usual.
- **CI failed** on the latest commit. Read the failing logs and decide whether
  this PR caused it.
  - **Unrelated**: the same check also fails on the default branch's latest
    commit, or the logs point at something the PR doesn't touch. Don't fix it in
    this PR; surface it to the user with that evidence (in step 5's summary, or
    a brief `PushNotification` and message if you've already notified).
  - **Caused by the PR**: fix (new commit), validate, push, and send the fix to
    both reviewers as a round.
- **A merge conflict.** Once both reviewers have returned their verdicts for the
  current round and neither's turn is running, bring the branch up to date only
  with the `unnatural-designs-agent-tools:update-pr-base` skill, which rebases
  (never `mcp__ccd_host__sync_with_base_branch`, which merges). It stops on
  conflicts: report them to the user and wait, and once they're resolved finish
  the skill's remaining steps. Then handle it as **A rebase** says.
- **A rebase**, from a merge conflict or from a `/update-pr-base` the user ran in
  this session. `<old-head>` is the head you last pushed before it, `<new-head>`
  the head it pushed, and `<old-base>` and `<new-base>` the base SHAs
  `update-pr-base` reports. Validate `<new-head>` first. If the user rebased
  before both reviewers' verdicts for the current round were in, keep naming the
  head they're reviewing in every message to them (Round 1's hand-off to the
  cleanup reviewer included), and decide only once both verdicts are in. Skip
  the round only when all of these hold:
  1. The rebase finished without stopping on a conflict. Resolving a conflict
     can change a commit, or drop one with `git rebase --skip`.
  2. `git range-diff <old-base>..<old-head> <new-base>..<new-head>` marks every
     commit `=` or `<`, with no `!` and no `>`. Without a conflict stop, a `<` is
     a commit the base already contained.
  3. None of the base's new commits touches a file the PR changes. This prints
     nothing (the PR's side is the new range, so a dropped commit's files don't
     count):

     ```
     comm -12 <(git diff --name-only --no-renames <old-base> <new-base> | sort) \
       <(git diff --name-only --no-renames <new-base> <new-head> | sort)
     ```

  Otherwise send it to both reviewers as a round, saying it was a rebase and
  giving the old and new base and head SHAs.

  On a skip, message neither reviewer; each one's last verdict stands for
  `<new-head>`. Carry the rebase into the next round you send, if there is one.
  That message gives the last rebased head as the old head, so each reviewer's
  `git diff <old>..<new>` starts from it, and reports each skipped rebase: its
  old and new base and head SHAs, that range-diff marked every kept commit `=`,
  and the commits it dropped (`<`), if any.
- **A review comment a reviewer posted mid-round.** Ignore it and wait for its
  verdict.
- **A message from the user.** Act on it, and relay any decision or new
  requirement in it to both reviewers quoting their words, so neither flags it
  as a misreading. A `/update-pr-base` they ran here isn't relayed as such:
  handle it as **A rebase** says.

**Escalate to the user** — stop iterating, present both positions side by side
with each session's reasoning, and wait — when, for either reviewer's findings:

- a finding you disputed is still held by that reviewer after its reply (you
  disagree on *whether* to address it), or
- you agree it needs addressing but disagree on *how*, or
- one reviewer returns `VERDICT: <n> OPEN` three rounds in a row with no message
  from the user in between (the loop isn't converging). Keep a separate count
  per reviewer.

Relay the user's decision to both reviewers as above, then continue.

## 5. Notify the user

Notify the user as soon as all of these hold:

- **both** reviewers' latest verdicts are `VERDICT: AGREE` (one from before a
  rebase whose round you skipped counts), every reviewer thread is resolved, and
  you have nothing outstanding;
- the branch is pushed, with the PR head at your local head; and
- no required check on the PR head is failing because of this PR
  (`gh pr checks <number> --required`). Don't wait on pending checks (the app
  doesn't wake you when CI passes), non-required checks, or failures you judged
  unrelated in step 4; name them in the summary.

To notify, send a one-line `PushNotification`, then end your turn with this
summary for the user's review before merging:

- **Per file** (from `git diff --stat origin/<default>...HEAD`): what changed and
  why, grouped by purpose when several files serve one change. Point at the parts
  most worth a careful look.
- **Review outcome**: each finding, by reviewer, and whether it was fixed
  (commit) or dropped (why, and who decided). Name any unresolved thread that
  isn't a reviewer's, and any rebase whose round you skipped since the last
  round.
- **CI** on the PR head: required checks passed or still running; any
  non-required failure (and whether you're fixing it); any unrelated failure,
  with the evidence.
- **Not verified**: anything no check covered, including any check the docs
  require that you didn't run (step 2.2) and any `unverified` preflight check.

## 6. After notifying

A CI failure on the PR head still wakes you (step 3's monitor). Decide as in
step 4 whether the PR caused it. If it's unrelated, surface it as step 4 says.
If the PR caused it, send a brief `PushNotification` and message saying you have
work left, with a concise summary of what failed, fix it as in step 4, and
notify again with a short update once step 5's conditions hold for the new head.

Leave both reviewer sessions running, since a CI fix needs their review; the user
archives them.
