# unnatural-designs-agent-tools

A Claude Code plugin that is also its own one-plugin marketplace. It holds machine-scoped
workflow skills. Everything it needs lives in this folder, so it can move to its own repo
unchanged.

| Path | What's there |
|------|--------------|
| `.claude-plugin/` | `marketplace.json` (one entry, `source: "./"`) and `plugin.json`. |
| `skills/` | One directory per skill; each runs as `/unnatural-designs-agent-tools:<name>`. |
| `hooks/` | `hooks.json`: the worktree hooks (see "Worktree location"). |
| `scripts/` | Helpers the skills and hooks run, as `${CLAUDE_PLUGIN_ROOT}/scripts/...`. |
| `tests/` | pytest suites for `scripts/`. |

## Skills

- **`implement-work-item`**: implements a triaged work item. It checks that the plugin and its
  own skill text are current, starts two review sessions, the correctness reviewer and the
  cleanup reviewer, then checks the branch and devcontainer. It has a subagent check the work
  item's claims against the code, and stops to ask about any ambiguity before coding. It opens
  a PR, hands it to both reviewers, and iterates with them until both agree, bringing
  disagreements to the user. Once they agree, it publishes a review report for the merge review
  (see "The review report") and notifies the user. It fixes CI failures the PR causes and
  surfaces unrelated ones to the user rather than fixing them in the PR. It never merges; the
  user does, after their own review. It turns on Auto-fix with `mcp__ccd_pr__set_monitor` and
  publishes the report with `mcp__claude-artifacts__publish_files`; in auto mode, add both
  tools to `permissions.allow` or the calls can be denied.
- **`correctness-review-work-item`**: the **correctness reviewer**. It judges whether the PR
  correctly and completely addresses the work item: it runs `/code-review --comment`, reads
  changed docs as a newcomer would, re-checks each round's fixes, and replies to and resolves
  its own threads.
- **`cleanup-review-work-item`**: the **cleanup reviewer**. In Round 1 it runs `/simplify`
  (reuse, simplification, efficiency, altitude) in a throwaway worktree at the PR head,
  throws the applied changes away, and posts each finding as a summary once the
  correctness reviewer's Round 1 is in. It drops changes that undo what a `CLAUDE.md` marks as
  deliberate, and adds findings against the standards a `CLAUDE.md` sets. Its final message
  carries each finding's diff, which the implementer applies locally. Later rounds re-check the
  fixes.
- **`update-pr-base`**: rebases the current branch onto its PR's base branch (falling back to
  the repo's default branch, or a base you pass), checks that commits are still signed, then
  force-pushes with lease. It never merges, and stops for the user on any conflict it can't
  resolve by keeping both sides' changes.
- **`wrap-up`**: run in a session whose work is done, before archiving it. It checks for loose
  ends: unpushed work, an open PR or issue, sessions it started that are still busy, and
  follow-ups only the conversation knows about. If it finds any, it reports them and leaves the
  session's resources alone. If not, it archives the sessions this one started and removes this
  checkout's devcontainer (with its image and docker-in-docker volumes), its merged branch and
  its review report (see "The review report"). Either way it fast-forwards the repo's main
  worktree and offers to delete review reports that other sessions left behind.
- **`dev-cleanup`**: reaps what archived sessions leave behind, across the whole machine. It
  runs only when asked, with no hook or schedule.

`wrap-up` and `dev-cleanup` split the same job by time. `wrap-up` handles one session that is
still open, so it can use the conversation and the app's session tools. `dev-cleanup` handles
every session already archived, and never touches a worktree that an open session uses. Both
get what is safe to delete from `scripts/dev_cleanup.py` (see "dev-cleanup design").

`implement-work-item`, `wrap-up` and `dev-cleanup` are user-invoked only:
`disable-model-invocation` in their frontmatter makes Claude Code refuse a `Skill` call for
them. The first starts sessions and opens a PR, and the other two delete things, so each runs
only when the user types it.

The two reviewer skills must not carry that flag. `implement-work-item` starts each reviewer with
`start_session`, the Claude desktop app's tool for starting another session. It delivers the
reviewer's command as text inside the new session's first message, not as a typed command, so the
reviewer loads its skill with the `Skill` tool. Each reviewer's `description` limits when it runs
instead.

## Reviewing a work item

`implement-work-item` starts both reviewers in the turn the user's `/implement-work-item`
started, right after its `plugin` and `skill` checks and any pull they call for ("Freshness
preflight" says why those come first). The app allows a `user_asked` session start only in a
turn the user's own message started. A `!` command they type counts, and it doesn't matter how
much has already run in that turn. A later turn may instead start from a background command's
completion notice, a subagent's report or Auto-fix's notice, so everything before the starts
runs in the foreground. When a check needs the user, the reviewers start in the turn their
reply started. Both reviewers get the same handoff, in three parts:

1. **At start,** `PR to follow` and the work item verbatim, with the user's decisions so far,
   including any stale check they accepted. Each reviewer runs its preflight's plugin and skill
   checks and waits.
2. **Once the ambiguity gate passes,** a message with the claim check, the implementer's
   preflight result and the user's later decisions. Each reviewer writes a `Reading:` of the
   work item (its skill says what that holds), which Round 1 checks the PR against.
3. **Once the PR is open,** a message with its number and head SHA. Each reviewer runs its
   branch and devcontainer checks, then Round 1.

These "PR to follow" turns end with no verdict line. A reviewer started with a PR number
instead (the command-line subagent path, which starts reviewers only after the PR, or a manual
start) runs every check and Round 1 straight away. Session names come from the work item,
since no PR exists at start. Both reviewers share the implementer's checkout and only read it.
From Round 1 on, each reviewer ends every turn with a verdict line, `VERDICT: AGREE` or
`VERDICT: <n> OPEN`. A round is the implementer's dispositions going out
and both reviewers' verdicts coming back; Round 1 is the reviewers' first pass.

- **Lockstep rounds.** Every round goes to both reviewers, and the implementer answers no
  finding until both verdicts are in, so each `VERDICT: AGREE` refers to the same head (a
  skipped rebase aside; see **Rebases**). In Round 1, the cleanup reviewer runs `/simplify`
  straight away but posts nothing until the implementer tells it the correctness reviewer's
  Round 1 has ended. `/simplify` runs in Round 1 only.
- **Rebases.** A rebase, whether `update-pr-base` ran for a merge conflict or the user ran
  `/update-pr-base` in the implementer's session, goes to both reviewers as a round, which
  they check with `git range-diff`. The implementer skips that round, and each reviewer's
  last verdict stands for the rebased head, when the rebase left the PR's commits unchanged
  and the base's new commits touch none of the PR's files (the exact checks are under
  `implement-work-item`'s **A rebase**). A rebase usually comes long after the last round,
  by when a reviewer's prompt cache has expired, so a round re-reads its whole context to
  find nothing. The file check still sends a round when the base's new commits touch the
  PR's files: new base content there can duplicate or contradict the PR even when
  range-diff shows the PR unchanged.
- **Isolation.** `/simplify` always applies its fixes, so it runs in a throwaway worktree.
  The cleanup reviewer adds it itself, with `git worktree add --detach` at the PR head, at
  `~/Work/worktrees/<repo>/agent-cleanup-<pr>`, where `<repo>` is the main checkout's base
  name. It doesn't use Claude Code's own worktree isolation, which starts from the default
  branch (see "Worktree location") rather than the PR head, and leaves a branch behind.
  `EnterWorktree` can also enter an outside worktree, but it asks the user to approve every such
  entry, and no permission rule can pre-approve it.

  `/simplify` runs as a headless `claude -p` started in the worktree, under Claude Code's
  sandbox, so its writes are confined to the worktree:
  - **File tools.** Without a permission prompt they can't write outside the run's
    directories, and `--permission-prompts none` denies every prompt. The run has two: the
    worktree and the `CLAUDE.md` copy's directory (below). A `permissions.deny` rule for Edit,
    which also covers Write, closes the second.
  - **Bash.** The sandbox blocks writes outside the run's directories, and `denyWrite` closes
    the copy's directory. `denyWrite` on the repository's git common directory also stops it
    creating branches, refs or commits in the shared repository. `allowUnsandboxedCommands:
    false` removes the escape hatch, and `failIfUnavailable` makes a missing sandbox a failed
    run rather than an unsandboxed one.
  - **Settings.** `--setting-sources ""` loads no user, project or local settings, so neither
    the user's settings nor a `.claude/settings.json` in the reviewed repo can widen where the
    run writes (an `additionalDirectories` entry, say). The run's settings come only from
    `--settings`.
  - **CLAUDE.md.** `--setting-sources ""` also stops Claude Code loading `CLAUDE.md` files,
    which say what a cleanup must leave alone. The run loads them from `--add-dir`
    directories instead, since `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` loads each
    added directory's `CLAUDE.md`. It adds the worktree, for the repo's file, and
    `<worktree>-claude-md`, which holds a copy of `~/.claude/CLAUDE.md`. Adding `~/.claude`
    itself would open it to the run's writes. Files loaded this way reach `/simplify`'s review
    subagents. `--append-system-prompt-file` would reach only the main run, and keeps only the
    last file when repeated.
  - **Subagents** it starts inherit all of this.

  The sandbox guards against accidental edits, which is the risk here; Claude Code doesn't
  offer it as a security boundary. On Linux it needs bubblewrap. `env -i` keeps the run from
  inheriting the reviewer session's environment. The run can't write the worktree's index, so
  the reviewer stages and diffs the result itself. As a backstop, the reviewer compares its own
  checkout's state, the refs that contain the PR head, and the worktree's `HEAD` before and
  after the run, then removes the worktree and the copy. It checks only refs containing the PR
  head because other sessions move the shared repository's refs all the time, and a full
  comparison would report their work as a breach. The worktree path is fixed per PR, so a
  rerun after an interrupted one finds the leftover and removes it before adding the worktree
  again; `/dev-cleanup` wouldn't offer it (see "dev-cleanup design" below).
- **Shared threads.** A reviewer whose finding covers the same concern as the other's thread
  replies there instead of opening a new one, and tracks the thread by id as its own finding.
  It replies `Satisfied` once the fix covers its concern. The opener resolves the thread only
  once it is satisfied and every joiner has replied `Satisfied`. Reviewers prefix their hand-written
  comments with `**Correctness reviewer:**` or `**Cleanup reviewer (<angle>):**`, since every
  comment posts as the user.
- **One channel to the user.** Reviewers report only to the implementer, which relays
  whatever needs the user and sends a push notification whenever it waits on them. The
  reviewer sessions are there to check in on, not to watch for notices.
- **The user's PR comments.** The implementer handles a review thread the user opens on the PR
  like a message typed in its session, before or after it has notified them, and replies on it.
  The sessions post as the user's account, so a comment's author doesn't show who wrote it;
  `implement-work-item`'s **The user's PR review comment** says how the implementer tells. It
  doesn't recognize the user's reply inside a reviewer's thread or a comment in the PR's main
  conversation: say those in its session.
- **Escalation.** The implementer keeps a separate count of `VERDICT: <n> OPEN` rounds per
  reviewer; three in a row from one reviewer goes to the user.

## The review report

A **review report** is a private claude.ai artifact about one PR, titled
`<repo>#<number> — What changed`. It is an artifact so that it can be read in the Claude app
beside GitHub's diff, on a phone too. It holds what changed in each file and why, with a link
to that file in the PR's diff, then the review outcome, CI, and what wasn't verified. Each
file folds and can be marked viewed. A header that stays in sight while scrolling the files
has a count of the files viewed, the lines left to review, a progress bar that goes by lines
(so a large file moves it more than a small one), and a menu that sorts the files in the
implementer's suggested order, in GitHub's, or by lines changed, smallest or largest first.
The marks and the chosen order stay in the browser they were made in, so a republish keeps
them, but a file that changes afterwards becomes unviewed again.

- **Published** by `implement-work-item` when both reviewers agree. The chat message then
  carries only a headline, the link and anything the user has to decide. If it can't
  publish, the report's contents are the chat message instead.
- **Updated in place** whenever the PR or its review state changes, until the PR merges or
  closes. The **Republish?** column of `implement-work-item`'s event table names each point.
  The app doesn't wake the implementer when CI passes, so the report gives the time CI was
  checked.
- **Commented on** by the user: a comment sent to Claude from the report reaches the
  implementer, which handles it like a message typed in its session and replies in the thread.
- **Deleted** by `wrap-up`, in the same session once the PR has merged or closed, or from a
  later session's list of reports left behind.

The implementer keeps the report's data in `.implement-work-item/pr-<number>.json` at the
worktree's root, and `scripts/render_report.py` renders the page beside it from that and
`git diff`. `scripts/render_report.schema.json` is the file's schema, and the script refuses a
file that doesn't match it. The script adds the folder to `.git/info/exclude`, git's ignore
file for one clone, which is never committed. Otherwise the untracked files would make the
worktree look like it holds unsaved work; ignored files are deleted with the worktree.

## Fast-forwarding a main worktree

Any skill in this plugin may rely on this rule. A skill may run
`git pull --ff-only --no-autostash` in a repo's **main worktree** if, and only if, that
worktree is on the repo's default branch. "Main worktree" is git's term (`git help worktree`):
the working tree that holds the repo's git directory, as opposed to a linked worktree. Git
guards the rest: the pull refuses rather than merge when the branch has diverged from its
remote, and refuses when it would overwrite a local change (without `--no-autostash`, a user's
autostash settings can make it stash the change instead). After the pull, the skill checks that
HEAD is at `origin/<default>`. If it isn't, the pull counts as refused even though it exited 0,
as it can when the branch tracks another remote. A pull that fails only on a lock another git
process holds (`cannot lock ref`, `index.lock`) isn't refused yet: the skill runs the same
command once more after a short wait. A skill never stashes, merges or rebases, and never
retries a refused pull another way: a refused pull goes to the user with git's message. A skill
may narrow the rule further; the `plugin` check below does.

## Freshness preflight

`scripts/freshness_preflight.py` runs on the host before any code or work item is read.
`implement-work-item` runs the plugin and skill checks before it starts the reviewers, and the
branch and devcontainer checks right after. Both reviewer skills run it first. A reviewer in
"PR to follow" mode (see "Reviewing a work item") splits it: the plugin and skill checks at
start, and the branch and devcontainer checks once the PR exists (each reviewer skill's step 0
gives the commands). It uses only the standard library. It changes nothing: it prints a JSON
report, one entry per check, each `ok`, `stale` (with the action it calls for) or `unverified`
(it couldn't tell, for example offline), and each with the `owner` of its fix, `implementer` or
`user`. The skills route on the owner:

- **The implementer** runs the action of a stale `implementer`-owned check itself and stops
  for the user on a `user`-owned one.
- **Reviewers** stop on every stale result, reporting each check's owner, and never fix
  anything themselves. The implementer fixes an `implementer`-owned one without involving
  the user and has the reviewer run its preflight again. Anything `user`-owned, or that the
  implementer can't explain or fix, goes to the user. Once the user has dealt with a stale
  `plugin` or `skill`, the implementer replaces that reviewer with a new session.

A session keeps the skill text it loaded. Calling the skill again returns that same text, even
after its `SKILL.md` changes, until the user runs `/reload-plugins` in that session. So a message
can't refresh a stale reviewer, and a new session can.

The implementer's `plugin` and `skill` checks, and the pull of an `implementer`-owned `plugin`,
come before the reviewers because each reviewer loads its skill as it starts: after the pull, it
loads the current text. The `branch` and `devcontainer` checks can wait, and a devcontainer
rebuild would delay the starts.

A stale `skill`, or a `plugin` that is `user`-owned or whose pull is refused, goes to the user
before any reviewer exists. Unless they accept it by name (below):

- **A stale `plugin`** has to be fixed, and then the run continues in the same session if a rerun
  finds neither check stale. A `skill` pass (what it compares is below) means the implementer is
  current, and the reviewers it then starts load current text. If the user doesn't fix it, the
  run ends.
- **A stale `skill`** ends the run, since the session would go on following the old text. The
  user runs `/implement-work-item` again in a new session. The implementer still pulls an
  `implementer`-owned `plugin` first, so that session loads the current skills.

An unverified result is named and the run continues. A stale check the user has accepted by
name, such as while testing an unmerged change to these skills, doesn't stop the run either;
the implementer quotes the user's words to the reviewers.

- **`branch`.** For the implementer, after a fetch: a branch with commits of its own or
  uncommitted changes is `user`-owned, since whether that work belongs is the user's call; one
  that is only behind `origin/<default>` is `implementer`-owned and fast-forwarded. For a
  reviewer with `--pr`: local HEAD must be the PR's head, with no local changes. A HEAD that
  differs is `implementer`-owned, since the implementer pushes that branch. Uncommitted changes
  are `user`-owned: the checkout is shared, and they may be the user's own edits. A reviewer
  without `--pr` skips this check, since there is no PR head to compare yet.
- **`plugin`**. The checkout the running plugin was loaded from must be at its remote's default
  branch after a fetch, with no local changes in the plugin folder. A stale one is
  `implementer`-owned only when "Fast-forwarding a main worktree" allows the pull and nothing
  of the user's is in the way: the checkout is only behind, with a clean plugin folder. The
  action is that pull, run with `git -C <checkout>`. Every other stale case is `user`-owned,
  since the checkout is the user's live install. A fast-forward updates the scripts on disk but
  not the skill text a session already loaded; the `skill` check reports that.
- **`skill`** (`user`-owned). The body this session loaded for the running skill must match
  its `SKILL.md` on that default branch. The script reads the load from the session's
  transcript (`$CLAUDE_CODE_SESSION_ID` under `$CLAUDE_CONFIG_DIR/projects/`, default
  `~/.claude/projects/`), so it catches a checkout pulled after the session loaded its
  skills. Placeholders such as `$ARGUMENTS` are matched as wildcards.
- **`devcontainer`** (`implementer`-owned). A devcontainer running for the checkout (matched
  by its `devcontainer.local_folder` label) is stale if any file under `.devcontainer/`, or a
  root `.devcontainer.json`, changed after the container was created. Gitignored files (such
  as `__pycache__/`) don't count. The action rebuilds it with
  `devcontainer up --remove-existing-container`.

The reviewers share the implementer's checkout and devcontainer, so the implementer's own
edits to devcontainer files would leave both stale for them. The implementer therefore reruns
the devcontainer check alone (`--check devcontainer`; `--check` names one check and can be
repeated) after its last edit and before validating anything it will push, rebuilding if it
is stale. It rebuilds only while no reviewer's turn is running, since the rebuild removes the
container and kills any command in flight there.

The Claude Code version isn't checked: a session can't update the app it runs in, and the
app announces its own updates.

## Worktree location

Claude Code creates its own worktrees under the main checkout's `.claude/worktrees`, where
repo-wide tools see them as part of the main checkout's state. No setting moves them. The
desktop app's **Worktree location** is documented only for the sessions the app starts, not
for `claude --worktree`, a subagent's `isolation: "worktree"` or `EnterWorktree`. So the plugin
registers `scripts/worktree_hook.py` for `WorktreeCreate` and `WorktreeRemove`, which replace
Claude Code's own git commands. Keeping `.claude/worktrees` locked (`root`, mode `000`) catches
anything that gets past the hook.

**Create** makes `<root>/<repo>/<name>`, where `<root>` is the first of `dev-cleanup`'s
`worktree_roots` (`~/Work/worktrees`; see "Config" below) and `<repo>` is the main checkout's
base name. A hook replaces everything Claude Code would do, so it repeats the defaults:
- a branch `worktree-<name>`, with `/` in the name turned into `+`;
- based on a freshly fetched default branch, or the last fetched one when origin can't be
  reached. The hook isn't told about `worktree.baseRef`, so `head` has no effect;
- for `pr-<n>`, which is what `--worktree '#<n>'` passes, the PR's head;
- copies of the gitignored files that `.worktreeinclude` names, without following symlinks;
- an existing worktree of that name is reopened as it is.

**Remove** never forces. It keeps a worktree with uncommitted changes, or with a detached HEAD
holding commits no branch has, even if the user confirmed discarding them: the hook isn't told
about that. It deletes the `worktree-<name>` branch only if its commits are on another branch,
a remote branch or a tag. It doesn't touch devcontainers; `dev-cleanup` picks those up.

**Limits**, all from Claude Code:
- It never runs the remove hook for a subagent's worktree, so those stay until `dev-cleanup`
  offers them.
- `ExitWorktree` can't verify a hook-made worktree, so removing one always asks the user first.
- A plugin's hook doesn't run for `--worktree` with `--tmux`, and no hook runs for a plain
  `git worktree add`.
- The desktop app has a command for running these hooks (`claude worktree-hook`), so its own
  sessions may go through this one too. Their branches would then be named `worktree-<name>`.

The script and `dev_cleanup.py`, which it imports, must also run on Python 3.9: the app may
start a hook with macOS's own `python3`. No test checks that.

## dev-cleanup design

`scripts/dev_cleanup.py` runs **on the host** and uses only the Python standard library, so
nothing needs installing. It refuses to run inside a container: there, the host's other
worktrees look missing and would be unregistered as stale. The script has two
subcommands:

- `inventory` prints JSON items, each tagged `auto` (done without asking), `confirm` (ask
  first) or `report` (shown, never acted on).
- `apply --ids` acts on named ids only.

`apply` first recomputes the inventory and acts only on ids still present at an actionable
tier. Worktree, stale-entry, branch and container ids pin the state they were classified in
(the worktree HEAD and the devcontainers running on it, the branch tip, the container run
state), so a change since the report makes the id disappear and the item is skipped rather than
re-guessed. Image ids are content digests and volume ids are names, so for those the recomputed
tier is the check: an image a container picked up since the report is no longer offered. Folder
ids are report-only.
The actions themselves also fail closed:
- `git worktree remove` runs without `--force`, after `apply` re-reads the worktree's status.
  Both count untracked files whatever `status.showUntrackedFiles` says. Git unregisters a
  worktree before deleting it, so a read-only directory can stop it halfway. Only then, once
  git has approved the removal, does `apply` give the leftovers `u+rwx` (symlinks aren't
  followed) and delete them. A removal git refuses leaves the worktree's files and
  permissions as they were.
- A branch is deleted with `git update-ref -d <ref> <expected-tip>`.
- `docker rm -v` and `docker rmi` run without `-f`.
- An image is skipped while any container still uses it.

**Discovery.** The script scans each worktree root: `~/Work/worktrees`, plus `extra_roots`.
Layouts can be `<root>/<repo>/<worktree>` or `<root>/<worktree>`, and hidden repo directories
such as `.dotfiles` are included. It resolves each folder to its main checkout and adds
`extra_repos`. Folders that git doesn't register are reported, never removed: they may hold
the only copy of some work. Only what sits under a worktree root, or is a worktree git lists,
is ever acted on; a container or image whose folder is missing anywhere else (an unmounted
volume, a moved repo) is reported.

**Branches and worktrees.** These repos squash-merge, so `git cherry` and
`git branch --merged` say nothing useful. The ground truth is `gh pr list` (one bulk call per
repo, falling back to per-branch `--head` queries if the bulk call may have been truncated).
Worktree folder names don't match branch names, so matching goes through each worktree's
checked-out branch. Only these are offered:
- a merged PR whose head contains the local tip;
- a detached, clean worktree whose HEAD is on the default branch;
- a local `pr-NNN` copy of a merged or closed PR.

Dirty worktrees (tracked changes or untracked files) and unpushed commits are never offered.
Gitignored files never count as work: `git worktree remove` deletes them with the worktree.
Removing a worktree also deletes its branch. A devcontainer still running on it is handled in
this order: stop it, re-check the worktree (so files it wrote while running or shutting down
count), `git worktree remove`, then `docker rm -v`. If any step fails, the worktree and the
stopped container both stay. A running container never holds back a worktree that is otherwise
offered, because the `devcontainer` CLI leaves containers running after their session ends; the
reason shows how long each has been up, so one still in use (attached in an editor, running
tests) stands out.

A registered worktree whose folder is missing is unregistered one entry at a time
(`git worktree remove` on the missing path, which needs no `--force`), never with a
repo-wide `git worktree prune`. It is auto-tier under a worktree root and confirm-tier
anywhere else.

**Session guard.** One worktree serves many sessions. It is offered only when every Claude
desktop session whose `cwd` is inside it is archived. The skill passes in the session rows,
plus the current session, which the session list omits; the script also protects its own
cwd. A worktree with no known session is "your call". Without a session list, every
worktree is protected.

**Docker.** A devcontainer follows its worktree, matched through the
`devcontainer.local_folder` label:
- worktree gone and container stopped: auto;
- worktree gone and container running: confirm;
- worktree still there: left alone, because removing the container would destroy its
  anonymous volumes. A running one goes with its worktree when that is removed (above).

A `vsc-<basename>-<hash>` image carries no folder label, but its hash is `sha256(<folder
path>)`. So the script hashes candidate paths to prove the folder, and an image it can't
map is reported only. For `devcontainer-base` images (`base_image_pattern`), it keeps every
digest or tag that any checkout's devcontainer setup mentions (everything under
`.devcontainer/`, a root `.devcontainer.json`, and the Dockerfiles and compose builds those
name), any image a container uses, and the newest in each repository. The rest go to the
confirm tier, or are only reported if some named file couldn't be found. Ownerless
anonymous volumes and unreferenced dangling images are auto.

The `docker-in-docker` feature mounts two named volumes per devcontainer,
`dind-var-lib-{docker,containerd}-<devcontainerId>`, which `docker rm -v` leaves behind. They
are only considered once Docker lists them as dangling (no container mounts them):
- mounted by a container this `apply` removed (read from its `Mounts`): auto;
- traced to a worktree that is gone: confirm (reported outside the worktree roots);
- traced to a worktree that still exists: left alone, since its next `devcontainer up`
  reuses them;
- not traceable: reported.

The trace matches the volume's `devcontainerId` against each known folder, including the
`cwd` of every session passed in, which is often the only record of a removed worktree.

Removing a worktree in `apply` exposes its container and image, and removing a container
exposes its docker-in-docker volumes, so `apply` then reaps what became auto (repeating until
nothing new appears) and returns the rest as `follow_up`. Only items the report didn't already
show count: the user has answered those.

**One checkout (`--folder`).** `wrap-up` passes `--folder <path>` to `inventory` and `apply` to
limit them to the checkout holding that path, which is still in use:
- **Branch:** the one it has checked out, by the same rule as above. `apply` detaches the
  worktree first, onto the default branch rather than the old tip. After a squash merge the old
  tip is on no branch, so a later machine-wide run would take it for unpushed work and never
  offer the worktree. If the delete is then refused, `apply` checks the branch out again. In the
  main worktree the branch is only reported.
- **Devcontainers** labelled with the checkout, running or not: `docker stop`, then
  `docker rm -v`.
- **Their `vsc-*` image,** unless another checkout's container uses it.
- **Their docker-in-docker volumes,** unless another checkout's container mounts them. A
  machine-wide run keeps them while the worktree exists, for its next `devcontainer up`; here
  the work is done, so the space is worth more. No other named volume is touched: checkouts
  share those as caches.

The worktree itself is never offered, since the session asking runs in it. The session guard
isn't consulted, and `--sessions` is refused: the guard keeps a machine-wide sweep away from
live sessions, and here a live session is the one asking. `wrap-up` itself skips `apply` while
another session is busy in the same checkout, or when it can't tell. The tier says only whether
`apply` will act; `wrap-up` doesn't ask again for a `confirm` item, because the user invoked it
for that.

**Never touched:** remote branches, volume contents, `docker system prune` /
`docker builder prune`, image pulls, or sessions. The report still sizes what it leaves
alone: other tools' images and named volumes (docker-in-docker volumes still mounted or
traced to a live worktree among them), the build cache, host caches,
`~/.claude/projects`, Codex worktrees, and `Docker.raw` on disk (measured with `du`, because
the file is sparse).

**Config.** `~/.config/unnatural-designs-agent-tools/dev-cleanup.json` (optional) overrides
any key in `DEFAULT_CONFIG` at the top of the script. The worktree hook reads it too. Unknown keys and wrongly typed values
are rejected.
