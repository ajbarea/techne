---
description: Audit the linked repos listed in ~/.claude/techne.toml for drift in CI pins, settings, branches and conventions.
---

# `techne:sisters`

Cross-repo drift audit across the sister repos listed in `~/.claude/techne.toml`. Read-only inspection: CI action pins, toolchain pins in `pyproject.toml`, skill-context structural parity, GitHub merge settings + branch protection, Codecov config, `make clean` log-retention, Dependabot config coverage, README header convention, worktree ignore, shared docs-site files and nav coverage, citation metadata against the live Zenodo record, finished-work logs and working-doc budgets, open PRs, and branch, worktree and stash hygiene. A clean mode removes finished branches and worktrees once you approve the list, and an auto mode does it for you.

Part of [techne](../plugins/techne.md): `/plugin install techne@techne`, then `/techne:setup`.

## When to use

- "Audit the sisters." / "Are the sisters in sync?" / "Check cross-repo drift."
- Before a coordinated multi-repo refactor or release.
- Spotting inconsistencies in action version pins, Python version envelopes, or merge settings across repos.
- "Comb the sisters." / "Clean up the branches and worktrees." Leftovers from merged PRs and finished sessions, removed after you approve the list.

## Usage

Invoke by name in Claude Code:

```
/techne:sisters
```

The skill reads the active sister list from `~/.claude/techne.toml`, runs every check in order, and outputs a single audit block grouped by category: merge settings, skill-context parity, action-pin drift, toolchain-pin drift, branch protection, Codecov config, log-retention policy, Dependabot coverage, README header convention, worktree ignore, docs-site shared files, agent instruction file, logging standard, security floor, citation metadata, cleanup, open PRs, branch and worktree hygiene, and local main sync.

The audit report is read-only. It surfaces findings; it does not edit files, push branches, or change GitHub settings. Only clean mode and the opt-in auto mode, below, remove anything.

## Clean mode

Squash merges leave every merged branch "ahead of main", so ahead counts can't tell finished work from unfinished. The hygiene check judges each branch by its PR instead: finished when the PR merged at that tip. Clean mode shows you the finished branches and worktrees, and removes them after you say yes. It never removes:

- a branch with commits nobody merged, or commits added after the merge
- a worktree that is dirty, locked, recently active, in use by a running process (another session's), or holding ignored files that are not build output, such as `COMMITS.md`, `.env` or a nested worktree, or with a submodule, whose own commits its PR never had. The name of a build folder is not enough: every file in it must be proven to be a tool's, by the tool's layout, its marker, the installer's own list, or as a copy of a file in the default branch. The report names the first file with no proof. Folders whose tools leave no proof (`out`, `build`, `site`, `htmlcov`, `mutants`) are held unless they hold such copies only. An environment made by an older uv is held too, and the report then names a script such as `.venv/bin/activate`: `uv venv --clear` and `uv sync` renew it. These kinds pass without proof: a tool's own small files, taken by a fixed name, such as `pyvenv.cfg`, `.astro/*.d.ts`, `.husky/_/h`, `.eslintcache`, `*.pyc`, `*.egg-info/PKG-INFO`, LaTeX's `.blg`, a Lighthouse or Playwright report's data and a split suite's `prelude.sh`; Cargo's own names and hashed folders in `target`; text added to a file that still begins as its tool begins it, such as a dev runner's log, a split test shard, a Playwright report's page or LaTeX's `.log`, `.aux`, `.out`, `.toc` and `.fls`; files added to a built wheel or sdist; an installed Python file over 8 MB with its old size and time; an npm package that is edited within a minute of its install, or is only a `package.json`, once another install follows; another text without a quote or a space where an environment's `activate` holds its own path, and in uv's any without a quote; and files whose times were all renewed together after an edit, by a copy or by `touch`, where the proof is their order (npm's packages, LaTeX's `.bbl` with its log and latexmk's list)
- a branch another worktree still has checked out, is rebasing or is bisecting: it goes only with the last worktree that uses it
- a remote branch with no PR, or someone else's
- a stash

Clean mode also retires a `ROADMAP.md` done-log (a Completed, Shipped or Done section) found by the cleanup check: it prints the section, you harvest its lessons and open follow-ups, then `cleanup.py prune --apply` deletes it in that repo's own PR. It refuses a registered-report repo (`registered_report = true` on its `techne.toml` entry, or `- prune: off` in its `## cleanup` section) and any `ROADMAP.md` that is untracked or modified, so the deleted text always stays in git history.

The report marks a dirty, idle worktree whose `IMPL.md` is unchanged since its branch left the default branch as not resumable: a session that starts there after a restart has only the diff to go on. See [working docs](../conventions.md#implmd-and-roadmapmd-working-docs). It also flags a worktree whose branch ref another checkout moved while its index or files kept the older versions (or changes made on top of them), warning against `git add -A` and naming a step that keeps every local change. When every change is staged, the index equals a commit inside the branch's merged PR and HEAD is inside that PR too (for an orphan, every commit its HEAD reflog names is still reachable), the worktree holds no submodule, its `.git` leads to its own git directory and no rebase, merge or bisect is under way, the report says `stale index: files match commit <sha>, which merged PR #N's head contains` (an orphan: `its files match commit <sha>, which merged PR #N's head contains`) and the worktree counts as finished, since every commit and file in it is still reachable from the PR or another branch. A worktree whose branch ref does not exist is named `orphaned`.

Branch, worktree and stash hygiene, and clean mode, run from `hygiene.py`; the other checks run from the skill's instructions. `hygiene.py --json` prints its survey as JSON. The survey asks origin where its branches are and fetches only when one is new or moved. It never prunes, whatever `fetch.prune` says: a prune deletes the reflog of a branch GitHub deleted, which can be the last record of a commit. So the refs of such branches stay in the clone. The survey does not list them, and they do not count as a name that keeps a commit, since your own `git fetch --prune` may drop them at any time. When one keeps git from storing a new branch (`x` beside `x/y`), the survey lists it as `old-ref`, names the commits only it still has, and gives the command that drops it. `--no-fetch` keeps the survey read-only. Git may still give an object or a shared index it already has a newer date, a clean filter of yours, such as Git LFS, may store a copy of a changed file, and a submodule with a sparse index of its own may store that index's folders. It holds whatever rests on a branch of origin that moved since the last fetch, and it goes with the report only. `--env` prints the shell variables `$SISTERS`, `$TEAM_SISTERS`, `$WORKSPACE` and `$GITHUB_USER` and the functions `sister_path NAME` and `sister_slug NAME`, which give each sister's folder (its `path`, else `$WORKSPACE/NAME`) and GitHub repo (its `repo`, else `$GITHUB_USER/NAME`); it prints one line and exits 1 when the config is missing, invalid or lists no active sister. `--repo NAME`, which may repeat, narrows it to named sisters. One broken repo never stops the others. A repo with a ref that git cannot read, such as a branch whose file a crash left empty, is reported as an error with git's own warning, and nothing in it is offered for cleanup. A sister whose checkout is not the main checkout of its repository, sits inside another sister's checkout, or has an origin other than its repo is reported as refused and never cleaned, and so is one not cloned on this machine, which the SessionStart cleanup passes over without a word. The audit flags open PRs older than 14 days and checks that logs are pruned after 30 days.

Clean mode runs `hygiene.py` in two steps. The first writes the plan, and `--repo NAME` narrows it to one sister:

```
python3 plugins/techne/skills/sisters/scripts/hygiene.py --plan-out PLAN
python3 plugins/techne/skills/sisters/scripts/hygiene.py --apply PLAN
```

Before removing anything it surveys again, and it keeps anything that changed since you approved.

## Auto mode

`hygiene.py --auto` removes, without asking, only what a merged PR finished: its PR merged into the default branch at the branch's tip. git's record of a worktree whose folder is gone is only listed as held, in one line per repo and reason that names three folders at most: the folder may have been moved, or the whole repo renamed. When that record, its reflog included, is the last thing that names some commits, the line gives each and the `git branch` command that keeps it: the worktree's own refs and what a merge or rebase set aside count too. The line also names files staged there and never committed, with the command that writes them out, a submodule's repository, and a rebase or the like in progress, as all of that goes with the record. In a repo that keeps its refs in a reftable, once its branch is deleted too the line only says that git cannot read them all. `git worktree repair NEW_FOLDER` links a moved one again, and `git worktree remove OLD_FOLDER` drops one record alone. git itself drops the record of a folder missing for three months, whatever it held, at a commit or fetch of yours (`gc.worktreePruneExpire`). A worktree reached through a link is held too, and so is one with files under a clean filter of yours, such as nbstripout, since git does not show what the filter takes out. Before a worktree goes, every tracked file in it is compared with git's copy, as `git status` can miss an edit. A branch that is an alias (`git symbolic-ref`), that an alias names, or that lives on is never removed: one that any pull request was opened against, one with two merged pull requests of its own, or one with a name such as `develop`, `staging` or `release/1.2`. A long-lived branch of another name is not known before its second release. `--auto` says nothing of a branch it keeps for that reason alone, nor of later commits on one with such a name while origin has them, so a branch name used for two pull requests stays until you delete it; the survey lists it under **Needs a look**.

Commits that no branch or tag names and the head of no merged or closed pull request holds (GitHub keeps those, while the author of an open one can still force-push it away), after a reset, an amend, a rebase or a fetch from another clone, are saved before their worktree or branch goes: one ref, `refs/techne/removed/REPO/BRANCH/DATE-ID`, holds them. One that holds them already serves again. It is written and read back first; if that fails, the item is held. The report says what was saved and gives the one command that brings it back as a branch, `git branch back-ID/BRANCH` with that ref. Only a name that lasts through your own next `git fetch --prune`, with the settings in your git config, counts (when in doubt it saves or holds too much): a branch or a tag here, and a branch of origin at the tip it has when the survey asks. One that was deleted or moved there does not, nor a branch of another remote, an alias, or a tag or branch here that your fetch settings may move or drop (`pruneTags`, or a refspec such as `+refs/tags/*:refs/tags/*`). Replacements (`git replace`) are not followed. A merged branch on origin is held while a fetch setting ties another ref here to it, such as your own branch under `refs/heads/*:refs/heads/*`: git would drop that ref too. It is also held while an alias here leads to it. What only another remote's own ref (under `refs/remotes/`) for a branch of that name holds is saved instead, since that remote may be the same repository. A commit that a branch of origin still holds is not saved, so it can be lost if somebody deletes that branch later. In a repo that keeps its refs in a reftable, git does not say which reflog an entry's old commit is in, so a removal there saves everything that only reflogs name, of other branches and of stashes too. A ref there that you made beside `HEAD` under a name of your own, such as `WIP`, is not found. Nothing here ever deletes such a ref, and git keeps what it holds; `git update-ref -d` on it lets git drop them again. It is no branch, so no survey offers it and no plain push sends it: only `git push --mirror` would. `git log --all` lists it too. A ref saves commits alone, so a worktree with hidden edits, refs of its own (`refs/worktree/`, `refs/bisect/`), edits a merge set aside (`MERGE_AUTOSTASH`), or a rebase or bisect under way is held. A process that uses the worktree through a second mount, such as a container's, is not seen. A branch that merely sits inside the default branch, such as a fresh `worktree add -b x origin/main`, is left for clean mode. The survey covers the active sisters plus each `--path DIR` (repeatable) whose GitHub owner is your `github_user` or which is a sister. Each removal is logged to `~/.cache/techne/hygiene-auto.log` first, and the report names that file.

A worktree is held while a process has its working directory or an open file inside it, or while anything in it, ignored logs and caches included, changed in the last two hours.

It prints one line per removal, then:

- **Held after merge**: a worktree or branch whose PR merged but which uncommitted changes, ignored files that are not build output, later commits, a different tip, a nested worktree or a lock keep in place.
- **Closed without merging**: a branch or worktree whose PR closed unmerged.

Holds that clear by themselves (a running process, recent activity) are left out, and it prints nothing when there is nothing to say. It never fails: no `gh`, an old python3, or no answer from GitHub or origin (no network, no access) ends it quietly. A repo git cannot read is named under **Not cleaned**, and a worktree git cannot read, such as one with Git LFS set up and no `git-lfs` on `PATH`, is held with git's own words while the rest of its repo goes on. git runs without prompts, and ssh in batch mode unless you chose its command (`GIT_SSH_COMMAND`, `GIT_SSH` or the repo's `core.sshCommand`), which it uses as is. A lock stops two runs at once, it gives up after 240 seconds (a worktree delete it already started may take up to 10 minutes more), and the roster is swept at most once per 30 minutes (`--min-interval SECONDS`); the session's own repo is always processed.

Two kinds are reported and never acted on, here and under **Needs a look** in the normal report, for your own PRs only. An `issue` is an open issue that a merged PR in the same repo was linked to close, where the merge is a day old and nobody has commented or reopened it since; a PR that only mentions an issue does not count. A `pr` is an open PR whose changes the default branch already has (git 2.38 or newer).

To run it at the start of every session, turn on the `clean_finished_work` option of the techne plugin in `/config`. See [the techne plugin page](../plugins/techne.md#options).

## Prerequisites

`~/.claude/techne.toml` must exist and list at least one active sister repo. If the file is missing, cannot be read, is invalid TOML, lacks a required key or has one of the wrong type, has a malformed `[[sisters]]` list, or yields zero active sisters, the skill reports the one-line cause and stops, pointing you at `/techne:setup`.

See [Configuration](../configuration.md) for the `techne.toml` format.

## See also

- [`techne:ci-audit`](ci-audit.md): drill into a specific PR's failing checks after the sisters audit names it.
- [`techne:audit`](audit.md): audit a single repo's local `make` targets.
- [Configuration](../configuration.md): `techne.toml` reference.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/techne/skills/sisters/SKILL.md) holds the full instructions Claude follows for this skill.
