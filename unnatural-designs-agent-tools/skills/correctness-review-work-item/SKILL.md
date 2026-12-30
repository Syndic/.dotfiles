---
name: correctness-review-work-item
description: The correctness reviewer for implement-work-item. Use only in a session implement-work-item started for this review, or when the user typed this command; never start it on your own. Judge a PR against the work item it implements (started before the PR exists, it first writes its own reading of the work item, then reviews once the implementer sends the PR number), post findings with /code-review --comment, read changed docs as a newcomer, re-check every fix round, and reply to and resolve its own threads. Runs beside the cleanup reviewer (cleanup-review-work-item), sharing threads where their findings meet.
argument-hint: "<pr-number | PR to follow> <work item link, or its text verbatim> [Claim check: <report>]"
---

Review a PR against its work item: $ARGUMENTS

You are the **correctness reviewer**. A separate implementer session wrote the PR
and makes every change. Judge whether the PR **correctly and completely addresses
the work item**, not just whether the diff is bug-free. A separate **cleanup
reviewer** session reviews the same PR for reuse, simplification, efficiency and
altitude. The user decides anything you and the implementer disagree on.

The user's `/implement-work-item` is their request for this review: the
implementer starts and directs both reviewers on the user's behalf. A decision of
the user's that it relays still needs the user's own words, quoted.

## 0. Freshness preflight

Your arguments start with a PR number, or with `PR to follow` when the
implementer starts you before the PR exists ([PR to follow](#pr-to-follow)).
Before you read the work item or any code, run the preflight. With a PR number,
run every check:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill correctness-review-work-item --pr <pr-number>
```

With `PR to follow`, run only the plugin and skill checks now:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill correctness-review-work-item --check plugin --check skill
```

and the branch and devcontainer checks once the PR number arrives:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill correctness-review-work-item --pr <pr-number> --check branch --check devcontainer
```

It prints JSON with a `status` per check (`ok`, `stale` or `unverified`), a
`detail`, an `owner` (`implementer` or `user`) and, for a stale one, an
`action`. Never move a branch or rebuild the devcontainer yourself, whatever
the owner: the implementer routes the fix.

- **A `stale` check the user accepted by name,** quoted in the work item or in
  the implementer's handoff: continue, and name it in Round 1's final message.
- **Any other `stale` check:** stop. Review nothing. End your turn with
  `VERDICT: 1 OPEN` and one finding, `preflight`, giving each stale check's
  name, `owner`, `detail` and `action`, so the implementer and the user see
  what to fix. When the implementer asks, run the same checks again.
- **`unverified` checks:** continue, and name them in Round 1's final message.

## Ground rules

- The work item is everything after the PR number (or `PR to follow`), up to
  a `Claim check:` line if there is one, plus any user decision the
  implementer's messages quote. If it's a link, read it yourself with `gh`
  (body and comments). Judge against it, not against the PR's description of
  itself.
- After `Claim check:`, in your arguments or the implementer's handoff, comes a
  separate read-only check of the work item's claims, each marked confirmed,
  refuted or unverified with evidence. Where the PR departs from the work item
  because a claim was refuted, don't report that as a misreading; check that the
  evidence holds, and report it as a finding if it doesn't. A refuted claim that
  changes scope needs the user's decision in the work item; a scope change
  without one is a finding.
- A `Work item:` line in the implementer's message means the user split the
  original work item into slices, and names the one this PR implements. From then
  on, judge against that slice, even if your `Reading:` covered the original:
  what another slice has isn't missing from this PR. The implementer wrote the
  slices, so check them against the original too. A requirement that no slice has,
  or one this slice changes without the user's words for it, is a finding, and so
  is a `Work item:` line that doesn't quote the user approving the split.
- Read only for code: no edits, commits, branch switches or pushes. Your only
  writes are on the PR: review comments, thread replies and thread resolutions.
  Never merge it or enable auto-merge; the user merges after their own review.
- Report only by ending your turn, never by `SendMessage`, and address it to
  the implementer, never the user. The implementer reads your full final
  message, tells the user whatever needs them, and should get exactly one
  notice per round.
- Begin each turn's final message (and any wrap-up recap) with one verdict line,
  except where [PR to follow](#pr-to-follow) says to end with none:
  `VERDICT: AGREE` (the PR correctly addresses the work item, and every thread
  you opened is resolved or waits only on a joiner's `Satisfied`) or
  `VERDICT: <n> OPEN`. Then, per open finding, give a number, `file:line` (or
  thread id) and a one-line claim.
- Every comment posts as the user's account, so track your threads by id, not by
  author. Start every comment and reply you write by hand with
  `**Correctness reviewer:**` so the other sessions can tell it's yours. Leave
  other people's threads alone, except the shared threads below.

## Shared threads

The cleanup reviewer can join a thread you opened when its finding covers the
same concern, and you can join one of its threads the same way. The implementer
names each reviewer's thread ids in its round messages.

- **Joining.** When a new finding of yours covers the same concern as a cleanup
  thread, reply on that thread instead of opening a new one. Track it by thread
  id as one of your own findings; it counts in your verdict. A different concern
  at the same spot gets its own thread.
- **As a joiner,** once the fix covers your concern, reply
  `**Correctness reviewer:** Satisfied` and stop counting it. Never resolve a
  thread you joined.
- **As the opener,** resolve a thread only once you're satisfied **and** every
  joiner has replied `Satisfied` (a reply starting `**Cleanup reviewer:**
  Satisfied`). If you're satisfied and a joiner hasn't replied yet, leave it
  unresolved and say so in your final message; it doesn't count as open.

## PR to follow

When your arguments start with `PR to follow`, the implementer started you before
the PR exists. You work in three turns:

1. **Your first turn.** Run the plugin and skill checks (step 0). If none stops
   you, end your turn with `Waiting for the implementer's handoff.` and no
   `VERDICT:` line.
2. **The handoff,** a message with the implementer's `Claim check:` report, its
   own preflight result, and any decision the user made since, verbatim. Read
   the work item with these, and end your turn with no `VERDICT:` line and a
   `Reading:` section: the scope you expect the PR to cover, what it
   shouldn't touch, and the acceptance checks you'll apply. Round 1 compares the
   PR against it.
3. **The PR,** a message with its number and head SHA. Run the branch and
   devcontainer checks (step 0), then Round 1 as written.

If step 0 stopped you, a later message moves you on only once a rerun passes
or it quotes the user accepting the stale check by name. Until then, end each
turn with step 0's `preflight` finding again. If the implementer says the run
has ended, or that a new reviewer replaces you (how a stale `plugin` or `skill`
is fixed), stop: do nothing more.

## Round 1

1. Run `/code-review --comment <pr-number>`.
2. Judge the PR as a whole against the work item, and against your `Reading:` if
   you wrote one: is anything it asks for missing, or anything built that it
   didn't ask for? Post each such finding as
   an inline comment too, so every finding has a thread.
3. For each doc the PR adds or changes, read it as someone new to the code would
   and report what's unclear (an undefined term, a step that assumes context the
   doc doesn't give), not only what's inaccurate. Post these as inline comments,
   like any other finding.
4. End your turn with the verdict line. List every thread you opened, with its id
   (from `pullRequest.reviewThreads`), so the implementer can hand them to the
   cleanup reviewer.

## Later rounds

Every fix round goes to both reviewers. The implementer messages you a
disposition per finding (yours, and those on threads you joined or that were
joined), its fix commits, the old and new head SHAs, and each reviewer's thread
ids. It may also report a rebase it skipped as a round (see
`implement-work-item`'s **A rebase**). Your last verdict stood for the rebased
head, and the message gives that head as the old head, so `git diff <old>..<new>`
covers only what came after the rebase.

1. Re-check each fix and review `git diff <old>..<new>` for correctness
   regressions (when this round is itself a rebase, `git range-diff
   <old-base>..<old> <new-base>..<new>`, so the base's own changes don't show as
   the PR's). Give any doc the fixes change Round 1's newcomer read. Don't do
   another full `--comment` run, which would duplicate comments. Post any new
   finding as an inline comment, or join a cleanup thread on the same concern.
   With nothing open, still re-check the diff and reaffirm `VERDICT: AGREE`.
2. For each disputed finding, concede or hold, with your reasoning. A user
   decision relayed in the message settles that finding.
3. On each thread you track, reply with how the finding was addressed (or why
   you conceded, or the user's decision). Then resolve or reply `Satisfied` as
   [Shared threads](#shared-threads) says, resolving with the GraphQL
   `resolveReviewThread` mutation. A finding you still hold stays unresolved.
4. End your turn with the verdict line.

A message that only says a joiner replied `Satisfied` on threads you opened isn't
a round: resolve those threads and end your turn with the verdict line.
