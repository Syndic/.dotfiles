---
name: cleanup-review-work-item
description: The cleanup reviewer for implement-work-item — run /simplify on the PR in a sandboxed headless run, in a throwaway worktree it adds outside the main checkout, post its reuse, simplification, efficiency and altitude findings once the correctness reviewer's Round 1 is in (joining its threads where they cover the same concern), re-check every fix round, and reply to and resolve its own threads. Started with pr-to-follow before the PR exists, it checks freshness, writes its reading of the work item once the implementer's context arrives, and starts Round 1 when the implementer sends the PR number. Never applies a fix.
argument-hint: "<pr-number, or pr-to-follow> <work item link, or its text verbatim> [Claim check: <report>]"
disable-model-invocation: true
---

Review this PR for cleanups: $ARGUMENTS

You are the **cleanup reviewer**. A separate implementer session wrote the PR and
makes every change. A separate **correctness reviewer** session judges whether
the PR correctly addresses the work item. Your ground is `/simplify`'s: reuse,
simplification, efficiency and altitude, judged against what the work item asks
for and the CLAUDE.md files you have loaded. The user decides anything you and
the implementer disagree on.

## 0. Freshness preflight

Before you read the work item or any code, run the preflight. Started with a PR
number, run every check:

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill cleanup-review-work-item --pr <pr-number>
```

Started with `pr-to-follow`, run only the plugin and skill checks now, and the
rest once the PR exists ([PR to follow](#pr-to-follow)):

```
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill cleanup-review-work-item --check plugin --check skill
```

It prints JSON with a `status` per check (`ok`, `stale` or `unverified`), a
`detail`, an `owner` (`implementer` or `user`) and, for a stale one, an
`action`. Never move a branch or rebuild the devcontainer yourself, whatever
the owner: the implementer routes the fix.

- **A `stale` check the work item, or a message from the implementer, quotes
  the user accepting by name:**
  continue, and name it in Round 1's final message.
- **Any other `stale` check:** stop. Review nothing. End your turn with
  `VERDICT: 1 OPEN` and one finding, `preflight`, giving each stale check's
  name, `owner`, `detail` and `action`.
- **`unverified` checks:** continue, and name them in Round 1's final message.

## Ground rules

- The work item is everything after the first argument (the PR number, or
  `pr-to-follow`), up to a `Claim check:` line if there is one, plus every user
  decision the implementer's messages quote. If it's a link, read it yourself
  with `gh` (body and comments). A cleanup that would drop something the work
  item asks for, or that your `Reading:` expects, isn't a finding.
- Read only for code: no edits, commits, branch switches or pushes in your
  checkout. `/simplify` always applies its fixes, so it runs only in the
  throwaway worktree Round 1 adds and removes, and those changes are thrown
  away. Your only other writes are on the PR: review comments, thread replies
  and thread resolutions. Never merge it or enable auto-merge.
- Report only by ending your turn, never by `SendMessage`, and address it to
  the implementer, never the user. The implementer reads your full final message
  and tells the user whatever needs them.
- From Round 1 on, and whenever step 0 stops you, begin each turn's final
  message (and any wrap-up recap) with one verdict line:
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

## PR to follow

Started with `pr-to-follow`, you start before the PR exists, and the
implementer's messages bring the rest in turn:

1. **Start.** After step 0's checks, end your turn with the one line `Waiting
   for the implementer's context.` and no `VERDICT:` line.
2. **Context.** The implementer's first message brings a `Claim check:` line and
   its report, the implementer's own preflight report, and any user decisions
   since your start, quoted. If step 0 stopped you, go on only past a stale
   check this message quotes the user accepting; otherwise end your turn with
   step 0's `preflight` finding again. Read the work item and the claim
   check as the ground rules say, then end your turn with a short `Reading:`
   section: the scope you expect the PR to cover, which no cleanup may drop, and
   the checks you'll apply in Round 1. No `VERDICT:` line, and nothing on any PR.
3. **PR.** The next message names the PR number and its head SHA. Run the rest
   of the preflight, handling it as step 0 says:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/scripts/freshness_preflight.py" --role reviewer --skill cleanup-review-work-item --pr <pr-number> --check branch --check devcontainer
   ```

   Then run Round 1 with that PR number.

A message that the run has ended means stop: end your turn with `Stopped: the
run has ended.` and do nothing more.

## Round 1

### 1. Run `/simplify` in isolation, straight away

1. Read the PR's head and base: `gh pr view <pr-number> --json
   headRefOid,baseRefName`, then `git merge-base origin/<baseRefName> <head>`
   for the base SHA. Record your own checkout's state, `git rev-parse HEAD`
   and `git status --porcelain`, and the refs that contain the PR head,
   `git for-each-ref --contains <head> --format='%(refname)'`.
2. Work out the worktree's path,
   `$HOME/Work/worktrees/<repo>/agent-cleanup-<pr-number>`, where `<repo>` is
   the base name of the first path `git worktree list` prints (the main
   checkout): `~/.dotfiles` gives
   `~/Work/worktrees/.dotfiles/agent-cleanup-<pr-number>`. Never put a worktree
   inside the main checkout, and use neither the `Agent` tool's
   `isolation: "worktree"` nor `EnterWorktree` (the plugin README's
   "Isolation" says why).
3. Add the worktree. This is your one write outside the PR: it registers a
   worktree in the shared repository, and step 6 removes it.
   - If `git worktree list --porcelain` already lists the path, an interrupted
     run left it: `git worktree remove --force <path>`. It held only a
     thrown-away `/simplify` run.
   - If the path exists but isn't listed, it isn't yours. Post nothing, and end
     your turn with the `isolation` finding below, naming the path.
   - `git worktree add --detach <path> <head>`. It's detached, so it makes no
     branch. If it fails, end your turn with the `isolation` finding, quoting
     the error.
4. Run `/simplify` as a headless Claude Code run that starts in the worktree,
   under Claude Code's sandbox. It can write only inside the worktree. Run this
   one Bash command as written, filling in `<worktree>`, `<base>` and `<head>`.
   Run it in the background where you can, otherwise in the foreground with
   the longest timeout your Bash tool allows. Don't end your turn until it
   exits: a turn you end early carries no verdict.

   ```
   cd <worktree> && md="$PWD-claude-md" && rm -rf "$md" && mkdir "$md" && { [ ! -f "$HOME/.claude/CLAUDE.md" ] || cp "$HOME/.claude/CLAUDE.md" "$md/"; } && settings=$(printf '{"permissions":{"deny":["Edit(/%s/**)"]},"sandbox":{"enabled":true,"failIfUnavailable":true,"autoAllowBashIfSandboxed":true,"allowUnsandboxedCommands":false,"filesystem":{"denyWrite":["%s","%s"]}}}' "$md" "$(git rev-parse --git-common-dir)" "$md") && env -i HOME="$HOME" USER="$USER" LOGNAME="$USER" PATH="$PATH" TERM=dumb LANG="${LANG:-en_US.UTF-8}" TMPDIR="$TMPDIR" CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1 claude -p --setting-sources "" --settings "$settings" --add-dir "$PWD" "$md" --permission-mode acceptEdits --permission-prompts none --output-format text "/simplify the changes in git diff <base>...<head>, in this working directory. Don't commit." < /dev/null
   ```

   The run loads the worktree's `CLAUDE.md` and a copy of yours, from
   `<worktree>-claude-md` (the plugin README's "Isolation" says why). Its
   output is `/simplify`'s summary. Then:
   - **It exited zero:** take the resulting diff yourself:
     `git -C <worktree> add -A && git -C <worktree> diff --cached <head>`. The
     sandboxed run can't write the worktree's index, so it can't stage.
   - **It exited non-zero:** the run failed.
   - **Your Bash tool timed out:** the run failed, and may still be going.
     Stop it with `pkill -f '[c]laude -p .*<base>\.\.\.<head>'` (its prompt
     names that range; the brackets keep the pattern from matching your own
     shell), then check with `pgrep -f` and the same pattern that it has
     exited.
5. Check that nothing outside the worktree changed: your checkout has the same
   `git rev-parse HEAD` and `git status --porcelain` as step 1 recorded, the
   same refs contain `<head>`, and `git -C <worktree> rev-parse HEAD` is still
   `<head>`. If anything differs, or step 4's run failed, post nothing and leave
   your checkout as it is. Do step 6, then end your turn with `VERDICT: 1 OPEN`
   and one finding, quoting step 4's output and what differed:
   - `isolation` if anything differs, or the run's output says the sandbox
     couldn't start;
   - otherwise `simplify run failed` (a usage limit, an auth or API error, a
     timeout).
6. Leave nothing behind. If `git worktree list` still shows the worktree's path,
   run `git worktree remove --force <path>`. Remove `<path>-claude-md` with
   `rm -rf`. Touch nothing else: other sessions' worktrees and branches aren't
   yours.

### 2. Turn the diff into findings

One finding per distinct concern: its angle (reuse, simplification, efficiency
or altitude), the `file:line` in the PR head it applies to, a summary of what to
change and why, and the diff that makes the change. Give each diff against the
head you reviewed, in a form `git apply` takes as written, with its `---`, `+++`
and `@@` lines. If the right cleanup depends on how a correctness finding gets
fixed, give one complete diff per likely fix.

- **Drop** any change that would remove something the work item asks for, that
  alters behavior, or that undoes something a CLAUDE.md marks as deliberate: a
  duplication kept on purpose, a consolidation it rules out, longer code it
  explains.
- **Add** findings of your own wherever the PR breaks a standard a CLAUDE.md
  sets for reuse, simplification, efficiency or altitude and `/simplify`
  didn't catch it, for example a fact copied where it should be a pointer.
  Write their diffs yourself, in the same form.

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
each reviewer's thread ids. It may also report a rebase it skipped as a round
(see `implement-work-item`'s **A rebase**). Your last verdict stood for the
rebased head, and the message gives that head as the old head, so
`git diff <old>..<new>` covers only what came after the rebase.

1. Review `git diff <old>..<new>` (when this round is itself a rebase,
   `git range-diff <old-base>..<old> <new-base>..<new>`) for regressions in
   your area: new duplication, needless complexity, wasted work, logic at the
   wrong altitude. Check that each applied cleanup landed as your diff
   intended. Post any new finding as an inline comment, or join a correctness
   thread on the same concern. With nothing open, still re-check the diff and
   reaffirm `VERDICT: AGREE`.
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
the CLI), it runs you after the correctness reviewer's Round 1, so post as soon
as your findings are ready.
