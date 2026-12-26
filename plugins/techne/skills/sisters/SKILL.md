---
name: sisters
description: Cross-repo drift audit across the linked repos listed in `~/.claude/techne.toml`. Read-only inspection of CI action and toolchain pins, skill-context parity, GitHub merge settings and branch protection, open PRs, branch/worktree/stash hygiene, and fleet conventions (Codecov, Dependabot, log retention, README header, shared docs-site files, the agent instruction file, the logging standard, cleanup of finished-work logs). A clean mode removes finished branches and worktrees after the user approves the list, and an auto mode does it unasked for work that is provably finished. Use for "audit the sisters", "are the sisters in sync", "check cross-repo drift", "comb the sisters", "clean up branches and worktrees across the repos", or when several sister repos are named together for a consistency check. Not for auditing one repo's own build (techne:audit) or its CI logs (techne:ci-audit).
disable-model-invocation: false
allowed-tools: Bash(gh api repos/*) Bash(gh pr list*) Bash(gh auth status) Bash(git fetch *) Bash(git for-each-ref *) Bash(git rev-list *) Bash(git branch *) Bash(grep *) Bash(awk *) Bash(sed *) Bash(sort *) Bash(uniq *) Bash(wc *) Bash(ls *) Bash(python3 *) Bash(git -C *) Bash(head *) Bash(cut *) Bash(tr *) Bash(printf *) Glob Grep Read
---

# Sisters Audit

`<skill-dir>` is the directory holding this SKILL.md, and `<plugin-root>` is the plugin's root directory, two levels above it.

Audit the active sister repos for cross-repo drift. Report every finding, grouped by category. Leave fixing to follow-up work or the developer: the audit observes, it does not edit. The exceptions are [clean mode](#clean-mode), which removes finished branches and worktrees the user has approved, and [auto mode](#auto-mode), which removes only what clean mode would list as safe.

## Config (load first)

Active sister list, workspace root, and GitHub user are read from `~/.claude/techne.toml` at runtime. Run this preamble before any audit checks below; it sets `$SISTERS`, `$TEAM_SISTERS` (active sisters marked `kind = "team"`), `$WORKSPACE`, and `$GITHUB_USER`, and defines the shell functions `sister_path NAME` and `sister_slug NAME`:

```
env=$(python3 "<skill-dir>/scripts/hygiene.py" --env) && eval "$env"
```

The script prints one line and exits 1 when the file is missing, cannot be read, is not valid TOML, lacks a key or has one of the wrong type, has a malformed `[[sisters]]` list, or lists no active sister. Report that line and stop.

If `~/.claude/techne.toml` is missing or yields zero active sisters, stop and tell the user to run /techne:setup; do not guess. Each sister's local path is `$(sister_path <name>)`: its `path` in techne.toml, else `$WORKSPACE/<name>`. Its GitHub slug is `$(sister_slug <name>)`: its `repo`, else `$GITHUB_USER/<name>`. Both fail for any name that is not an active sister. Clean mode never touches a sister whose checkout is missing, is not the main checkout of its repository, sits inside another sister's checkout, or has an origin other than its slug: the report names it as refused, and the fix is its `[[sisters]]` entry.

## What to check

Run every check, in order, using the commands in [references/checks.md](references/checks.md). Check 8's script is `<skill-dir>/scripts/branch_protection.py`; check 15's is `<skill-dir>/scripts/agents_md.py`; check 16's is `<plugin-root>/skills/logging/scripts/logcheck.py`; check 17's is `<skill-dir>/scripts/security_floor.py`; check 18's is `<skill-dir>/scripts/citation.py`; check 19's is `<plugin-root>/_shared/cleanup.py`.
Each check reports per repo; one broken repo never aborts the others.

| # | Check | Drift means | Recommend |
|---|---|---|---|
| 1 | Action pins | One action pinned to different versions across repos | The newest pin in the set |
| 2 | Skill-context parity | A repo missing a required `##` section, or carrying one the others lack | Surface; extra sections may be deliberate |
| 3 | Merge settings | Anything but squash-only, delete-on-merge, auto-merge on | The canonical settings |
| 4 | Open PRs | Open longer than 14 days, or not mergeable | Name it; `techne:ci-audit` reads failing checks |
| 5 | Branch and worktree hygiene | A branch, worktree or stash left behind: judged by its PR's state, not by ahead counts, which squash merges make meaningless | Offer [clean mode](#clean-mode) for the safe-to-remove items; for a worktree marked not resumable, say its branch needs an `IMPL.md` before a restart; for a stale-index worktree whose branch ref moved elsewhere, warn against `git add -A` and pass on the report's `git stash push -u` step, which keeps every local change |
| 6 | Local `main` sync | Local `main` ahead of or behind `origin/main` | Pull, or investigate unpushed commits |
| 7 | Toolchain pins | `requires-python`, ruff `target-version`, or ruff/ty/pytest specifiers differ | Newest for tools; ask the user for Python envelopes |
| 8 | Branch protection | Default branch has no required checks (classic protection or rulesets), or allows force-push or deletion | Protect it using the suggested `gh api` command (naming its PR CI checks) |
| 9 | Codecov config | `codecov-action` in CI without `codecov.yml` carrying `comment: false` | Add it |
| 10 | Log retention | `logs/` without a 30-day age-based prune in `make clean` | Add the prune |
| 11 | Dependabot coverage | A shipped manifest with no matching ecosystem and no documented deferral | Add the ecosystem |
| 12 | README header | A solo repo with a hero asset whose README does not open Hero → Title → tagline → Badges | Align, or confirm it is intentional |
| 13 | Worktree ignore | `.claude/worktrees/` not ignored by a committed `.gitignore` (unignored, or only in `.git/info/exclude`) | Add `.claude/worktrees/` to `.gitignore` |
| 14 | Docs-site shared files | A site's copy of a shared docs-site file differs from techne's, or a `docs/` page is missing from the nav | Fix techne's copy and sync it; list or move the page |
| 15 | Agent instruction file | No committed `AGENTS.md`; any `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` in the repo (tracked, untracked or ignored, at any depth; check 15 in `references/checks.md` covers ignored folders) or above it; a symlinked `CLAUDE.md` | Move the content into `AGENTS.md` and delete the file; personal notes go to `~/.claude/CLAUDE.md` |
| 16 | Logging standard | A repo whose logging gates are off, or that logs a secret, writes an uncapped log file, prints errors to stdout, loses CI logs on failure or commits a log file (`techne:logging`'s check) | Run `/techne:logging` in that repo |
| 17 | Security floor | Secret scanning or push protection off on a public repo, Dependabot alerts off, no zizmor or actionlint in CI, an action not pinned to a full commit SHA (or the `actions.lock` lockfile), or a workflow without least-privilege `permissions:` | Fix by PR, one per repo; a private repo's secret scanning needs paid GitHub Secret Protection, so name it as the user's call |
| 18 | Citation metadata | A sister with Zenodo on whose `CITATION.cff` is missing, sits beside a `.zenodo.json`, or breaks the [citation convention](https://ajbarea.github.io/techne/conventions/#citation-metadata-and-zenodo) (title, ORCID, affiliation, keywords, license, concept DOI); a live Zenodo record whose title, creators or keywords differ from the file; one ORCID named differently across sisters | Fix the file by PR; fix a released record's metadata in Zenodo's edit form, which keeps its DOI |
| 19 | Cleanup | A `ROADMAP.md` done-log (Completed, Shipped, Done, ...); a working doc or agent instruction file past its budget; a transient file with no `owner` + `expires` or past it; a rule or lesson not reviewed in 90 days; a retried or flaky-marked test without a live quarantine | Harvest and prune a done-log in [clean mode](#clean-mode); review or retire each stale rule; fix or delete a flaky test; trim the rest in the repo's own PR |

## Output format

A single block, no preamble (concrete repo names below are illustrative — substitute the actual entries from `$SISTERS`):

```
## Sisters audit — <UTC timestamp>

### Merge settings
- repo-a: squash-only, delete-on-merge, auto-merge ✓
- repo-b: ...
- repo-c: auto-merge disabled → `gh api -X PATCH "repos/$(sister_slug repo-c)" -f allow_auto_merge=true`

### Skill-context parity
- All sisters have required sections. ✓
  (or list drift: "repo-a missing `## docs_site`")

### Action-pin drift
- `astral-sh/setup-uv`: repo-a@v8.1.0, repo-b@v8.1.0, repo-c@v8.0.0 → bump repo-c
- (else: "No drift — all pins consistent across repos.")

### Toolchain pin drift (`pyproject.toml`)
- `ruff`: repo-a unbounded, repo-b `>=0.8`, repo-c `>=0.9` → bump repo-a + repo-b to `>=0.9`
- `requires-python`: repo-a `>=3.11,<3.14`, repo-b `>=3.9`, repo-c `>=3.12,<3.14` → surfaced for user (support-contract drift, no automatic target)
- (else: "No drift — all toolchain pins consistent.")

### Open PRs
- repo-a: 0 open
- repo-b: 1 open (#12, 3d old, mergeable)
- repo-c: 2 open (#14 mergeable; #15 has failing checks → run /techne:ci-audit)

### Branch and worktree hygiene
- repo-a: clean ✓
- repo-b: safe to remove: worktree `.claude/worktrees/docs` (PR #50 merged), local-branch `fix/x` (PR #41 merged)
- repo-c: needs a look: local-branch `wip` (no PR; 3 commit(s) not in main); info: stash@{0} 12d old
- repo-d: needs a look: worktree `.claude/worktrees/faces` (open branch; 2 uncommitted change(s); not resumable from the branch: its IMPL.md is unchanged since it left origin/main)
- (end with: "N items safe to remove; say "clean them up" to review and remove them.")

### Local main sync
- All sisters: ahead=0 behind=0. ✓

### README header convention
- repo-a: centered masthead, hero before title ✓
- repo-b: no hero asset, convention N/A
- repo-c: hero asset present but header off-convention → align (or confirm intentional)

### Branch protection
- repo-a (main): covered (3 required checks via classic; auto-merge on) ✓
- repo-b (main): covered (5 required checks via ruleset; auto-merge on) ✓
- repo-c (main): not covered: no required checks (auto-merge off; unprotected) → `printf '%s' '...' | gh api -X PUT "repos/$(sister_slug repo-c)/branches/main/protection" --input -`

### Codecov config
- repo-a: codecov-action + codecov.yml with comment: false ✓
- repo-b: no codecov-action, skip
- repo-c: uses codecov-action but missing codecov.yml → add one (sister convention)

### Clean log-retention policy
- repo-a: 30-day age-based log prune ✓
- repo-b: no logs/ dir, skip
- repo-c: logs/ present, no age-based prune → add 30-day prune to clean

### Dependabot coverage
- All sisters: dependabot.yml covers every shipped manifest (deferrals documented) ✓
  (or list drift: "repo-c: has package.json but no npm ecosystem → add it")

### Worktree ignore
- repo-a: ignored by .gitignore ✓
- repo-b: ignored only by .git/info/exclude (machine-local) → add `.claude/worktrees/` to .gitignore
- repo-c: not ignored → add `.claude/worktrees/` to .gitignore

### Docs-site shared files
- repo-a: shared files match ✓
- repo-b: overrides/main.html differs → fix techne's copy, sync, PR
- repo-c: docs/notes.md published but not in the nav → list it or move it out of docs/

### Agent instruction file
- repo-a: AGENTS.md, nothing shadows it ✓
- repo-b: no committed AGENTS.md → add one
- repo-c: CLAUDE.md stops Claude Code reading AGENTS.md directly, and an @AGENTS.md import in it is external for a session started in a subdirectory → move its content into AGENTS.md and delete it

### Logging standard
- repo-a: logging standard ✓
- repo-b: 3 findings (lint-python 1, stderr-for-errors 2) → run /techne:logging there

### Security floor
- repo-a: security floor ✓
- repo-b: 2 security floor gaps: no zizmor in CI; no permissions: in ci.yml

### Citation metadata
- repo-a: citation ✓
- repo-b: 2 citation gaps: Ada Lovelace: no affiliation; Zenodo 123 keywords differ

### Cleanup
- repo-a: cleanup ✓
- repo-b: ROADMAP.md:31 'Completed' keeps a log of finished work (lines 31-132) → harvest its lessons and open follow-ups, then delete it

### Verdict

<"N drift items to address." | "All sisters coherent.">
```

## Clean mode

For "comb the sisters", "clean up the branches", or a yes to the offer at the end of check 5.

1. Survey and write the plan to a file of this run's own, since other sessions may be cleaning too: `PLAN=$(mktemp -t sisters-plan.XXXXXX) && python3 <skill-dir>/scripts/hygiene.py --plan-out "$PLAN"` (add `--repo <name>` to narrow it).
2. Show the user the **Safe to remove** list exactly as printed, and ask for approval. Show **Needs a look** beside it, unchanged: those are the user's calls, never the script's.
3. On approval, run `python3 <skill-dir>/scripts/hygiene.py --apply "$PLAN"` and relay every line it prints.

What the script counts as safe, and what it never touches:

- A branch is finished when its PR merged into the default branch and the tip is the PR's head or inside it, or, for a local branch with no PR, when the tip is already in the default branch. Commits added after the merge, a PR merged into another branch, a closed-unmerged PR, or no PR with unmerged commits all go to **Needs a look**.
- A worktree is removed only when its branch is finished and it is unlocked, idle for two hours, holds no uncommitted or untracked file, no ignored file other than build output that a tool is proven to have written (`scripts/build_output.py`; a folder's name alone proves nothing, and its docstring lists what is taken without proof), and no worktree of its own, and no live process has its working directory inside it (`/proc`, or `lsof` on macOS; when neither can say, the worktree is held). These are checked again just before removal. Another session's worktree fails at least one of them while that session is working.
- A stale index the merged PR proves is not a hold (a worktree holding a submodule, which git will not remove, is never proven). When every change in a worktree is staged, its index equals the tree of a commit in the merged PR's history, and HEAD is in that history too, nothing would be lost: the report says `stale index: files match commit <sha>, which merged PR #N's head contains` (an orphan: `its files match commit <sha>, which merged PR #N's head contains`). Removal detaches its HEAD at that commit first, so `git worktree remove` still runs without `--force` and still refuses a file that landed since; if it refuses, HEAD goes back on the branch unless a session moved it since. A removal git stops part-way (a folder left without its `.git` or its git directory) is reported for a person to finish. No removal starts past the `--auto` deadline, and a delete that started is not cut by it (a 10-minute cap stops a hung one).
- A branch that other worktrees share is deleted only with the last of them. Before deleting a branch, the script checks every worktree, the main checkout included, for one that has it checked out, is rebasing it (or will update it with `--update-refs`) or is bisecting from it, and keeps the branch when one does; `update-ref -d` checks none of this. A local branch held that way is listed under **Needs a look**. A worktree whose branch ref does not exist (deleted under it, or a branch with no commit yet) is named `orphaned`; it is removed only when its index matches a commit in the merged PR's history and every commit its HEAD reflog names is still reachable from the PR head, the default branch, another branch, a tag or a branch origin still has at that tip (removal deletes that reflog, the last record of the deleted branch), and otherwise it is held with the reason.
- A worktree is also held while a rebase, merge, cherry-pick, revert or bisect is under way in it (its git directory keeps state removal would delete), and when its `.git` does not lead to its own git directory, so no git call can reach the main checkout instead.
- A remote branch is deleted only from the user's own PR, merged into the default branch. A remote branch with no PR is never deleted: it may be a long-lived branch or a teammate's.
- A branch that lives on is never removed, whatever merged, and `--auto` does not mention one that is otherwise finished: one that a pull request was opened against, that has two merged pull requests, that an alias names, or whose name says so (`develop`, `release/...`). Commits after the merge are left unmentioned only on one whose name says so, and only while origin has them; on any other they may be stranded, so they are listed.
- A worktree is held while a tracked file differs from git's copy although `git status` is silent, while files stand in the folder of a submodule nobody checked out, while a folder inside it has a `.git` that `git status` does not show (a repository begun in a tracked folder), or while it has refs of its own (`refs/worktree/`, `refs/bisect/`) or edits a merge set aside (`MERGE_AUTOSTASH`).
- The survey fetches without a prune, whatever `fetch.prune` says, and writes to the refs of origin's branches alone, whatever your refspecs say, so it drops no ref and no reflog and moves no tag. A merged branch on origin is held while one of your refspecs ties a branch, a tag or another ref here to it (what another remote's own ref holds is saved instead), or an alias here leads to it, since git would drop or strand that ref with it. The ref of a branch GitHub deleted stays in the clone and is not reported. When one keeps git from fetching a new branch (`x` beside `x/y`), it is listed as `old-ref` with the commands that keep its commits and drop it; never answer git's error with `git remote prune`.
- A repo with one of these is reported as an error, with git's own words where it has any, and nothing in it is offered or removed: a ref git cannot read (a file a crash left empty, a commit that is gone, a folder it may not open), an empty `packed-refs`, a branch that is gone while its log under `.git/logs/refs/` is not (a `packed-refs` that was deleted or lost its line), or a worktree whose `HEAD` is gone, empty, zeros or cut within a branch's name. Git itself passes over these with a warning at most. Relay the line; do not delete the ref file, whose reflog under `.git/logs/` may still name the commit.
- Damage that leaves a sound but shorter list is not detected, and the rest of the repo is judged without what was lost: tags missing from `packed-refs` (a tag has no log), a branch with no log (`core.logAllRefUpdates` off, a bare repo, a deleted log) missing from it, a reftable `tables.list` that lost some of its lines, and a worktree `HEAD` cut so that it names another branch that exists. After a crash or a full disk, compare with origin and the reflogs before you clean.
- A worktree git cannot read (Git LFS set up without `git-lfs` on `PATH`, for one) is held with git's own words, and the rest of its repo is judged as usual.
- Stashes and uncommitted changes are reported, never removed.
- The default branch comes from GitHub, not the clone's `origin/HEAD`, which goes stale.
- `--apply` surveys again and removes only items still safe at the same tip, deleting with compare-and-delete (`update-ref -d <sha>`, `--force-with-lease`), and removes worktrees without `--force`. Anything that moved is kept and named. Commits that only the reflogs of a removed item still name are saved first under `refs/techne/removed/`; the output gives the command that brings them back, so pass it on.

### Done-log harvest

Clean mode also retires a `ROADMAP.md` done-log that check 19 found, one repo at a time, on a branch of that repo with its own PR:

1. `python3 <plugin-root>/_shared/cleanup.py done-log <repo-path>` prints each section with its line span.
2. Harvest before deleting. A lesson (a correction meant to carry forward) goes to `/techne:lessons`; a rule the work still follows moves into the ROADMAP's design rules; an unfinished follow-up becomes an issue unless one is open. A plain record of what shipped is already in git and GitHub and is not copied anywhere.
3. `python3 <plugin-root>/_shared/cleanup.py prune <repo-path>` shows what it would delete; `--apply` deletes it. It refuses a `ROADMAP.md` that is untracked, modified or a link (the text must stay in git history), a repo whose `## cleanup` section says `- prune: off`, and a sister marked `registered_report = true` in `techne.toml` or a roster it cannot read. A registered-report repo's text is never edited: report what would move and stop. It also refuses a span holding a link reference or footnote definition, which links outside the cut may use. Each `note:` line names a kept line that still points at the cut heading, by title or `#anchor`: reword it in the same commit.
4. Commit, open the PR with what was harvested and where, and link the issue.

## Auto mode

`hygiene.py --auto` is clean mode without the plan, for one narrower set. It surveys the active roster plus each `--path DIR` (repeatable; DIR resolves to its repo's main worktree, and counts when its GitHub owner is the configured `github_user` or the repo is a roster repo, under either its old or its current name; a non-git directory is skipped). It removes only an item whose PR merged into the default branch with the tip equal to the merged head, after the same last-moment re-check `--apply` makes. A branch merely inside the default branch (a fresh `worktree add -b x origin/main`) and a worktree detached there stay in the normal report's remove group, for `--apply` after you approve. git's record of a worktree whose folder is gone is never removed, in clean mode either: the folder may have been moved (`git worktree repair NEW_FOLDER`), so a person decides (`git worktree remove OLD_FOLDER` drops that record alone). Before each removal it appends a line (time, repo, kind, name, sha) to `hygiene-auto.log` in the cache directory, and the report names that file.

A worktree is also held while any process has its working directory or any open file inside it, or while anything in it was written in the last two hours: HEAD, the index, and the ignored files and directories too (a log, a build tree). Environments and caches (`.venv`, `node_modules`, `__pycache__`, any `*cache*`) are checked last, by the folder's own time only. A worktree with more than 20000 other ignored files is held for review, since its age cannot be told.

It prints one line per removal and two lists of what a merge left behind that will not clear on its own:

- **Held after merge**: a worktree or branch whose PR merged, held by uncommitted changes, ignored files that are not build output, an orphaned HEAD whose index the merged PR lacks, commits added after the merge, a tip that differs from the PR head, a nested worktree, a lock, or a checkout in the main checkout. A lasting hold is listed even while a session is also working in the worktree.
- **Closed without merging**: a branch or worktree whose PR closed unmerged.

A hold that clears by itself (only a live process, recent activity, or no way to tell if it is busy) is left out; a later run handles it. It prints nothing when it removed nothing and nothing is held.

It never fails. A missing or logged-out `gh`, no network, a python3 older than 3.11 or one broken repo ends it quietly, and one repo's error does not lose the removals before it. It gives up after 240 seconds (a worktree delete it already started may take up to 10 minutes more), limits each call, and runs git without prompts: ssh runs in batch mode unless you chose its command (`GIT_SSH_COMMAND`, `GIT_SSH` or the repo's `core.sshCommand`), which it uses as is. It takes a non-blocking lock in `~/.cache/techne` (a second run exits at once; the lock frees on every exit). The roster sweep runs at most once per 30 minutes (`--min-interval SECONDS` changes that); the session's own `--path` repo is always processed.

Two kinds are reported and never acted on, in this list and in the normal report's **Needs a look**, and only for `github_user`'s PRs:

- `issue`: an open issue that a merged PR in the same repo was linked to close (`closedByPullRequestsReferences`: a closing keyword or a manual link), where the merge is at least 24 hours old and nobody has commented or reopened it since. Close it, or comment what is left. A PR that only mentions an issue does not count.
- `pr`: an open PR in the same repo whose changes are already in the default branch (`git merge-tree --write-tree` gives the default branch's own tree). Needs git 2.38 or newer; older git skips it.

### Session-start hook

The techne plugin ships an off-by-default SessionStart hook, switched on with the `clean_finished_work` option in `/config`. On startup and resume it runs `hygiene.py --auto --hook` in the background (`async`) with the session's working directory added as a `--path`. Claude Code does not stop an async hook at its `timeout`, so the script enforces its own 240 second deadline (a worktree delete it already started may take up to 10 minutes more). The report reaches Claude as context on its next turn; the user does not see it unless Claude relays it. When something is held, the context tells Claude to investigate each held item (what it holds that the default branch lacks: commits by patch-id, uncommitted changes, ignored files that are not build output), report that to the user, and remove an item only when nothing would be lost or the user says to.

## Rules

- Read-only, except clean mode's `--apply` after the user approves the list, its done-log harvest (one PR per repo), and `--auto`, which removes only the safe-to-remove group. Never edit files, push branches, or modify GitHub settings. If the audit surfaces something that needs fixing, say so and stop.
- If one repo is in a broken state (e.g., `.claude/skill-context.md` missing), report it and continue the other checks — don't abort.
- `gh` calls go through the user's authenticated CLI; if auth fails, surface the error and stop that check (don't retry).
- Do not invoke `techne:ci-audit` recursively. If a PR has failing checks, *name* it and tell the user to run `techne:ci-audit` separately.
- The active sister list comes from `~/.claude/techne.toml`. If the file is missing, malformed, or yields zero active sisters, stop and point the user at /techne:setup; do not invent paths.
