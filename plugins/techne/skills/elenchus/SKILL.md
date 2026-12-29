---
name: elenchus
description: Adversarial pre-merge code review — drive an independent review sized to the change's risk (a fresh reviewer, plus /code-review medium for risky changes) whose reader runs the three passes diff-reading skips (reproduce the load-bearing claim, trace every consumer, review against the whole repo) and the bug-class rubric that catches reachable destructive ops, unmirrored parallel-path guards, migration crashes, and dead features that still pass CI. Use before merging a substantive change, when asked to "review it like a hostile reviewer", "hunt edge cases", "break this before merge", "is this actually mergeable", or to give a self-authored change an independent pass. Reads optional per-repo hints from the `## elenchus` section of `.claude/skill-context.md`.
disable-model-invocation: false
allowed-tools: Bash Read Grep Glob Agent Skill
---

# Elenchus

`<plugin-root>` is the plugin's root directory, two levels above the directory holding this SKILL.md.

ἔλεγχος — the Socratic cross-examination: you do not confirm what the author meant, you hunt the one input that **refutes the claim the change rests on**. A change is innocent of nothing until you have tried to break it and failed. You are the independent adversary in the chair, never the author defending the diff.

This skill exists because the same model that writes a change is a poor judge of it: the author reviews what they *intended*, under ship-it momentum, against a mental model that hides what the code actually does. The fix is not a smarter model — it is an **independent reader running a fixed adversarial protocol against the whole repo, reproducing as it goes**. That is the entire method. Everything below operationalizes it.

## The cardinal rule: independence is mechanical

If you (or this session) authored the change under review, you are the wrong reviewer **by construction** — you cannot un-know what it was supposed to do. Restore independence with tools, not willpower.

Restoring it means a fresh review subagent (the `Agent` tool, never a fork, which inherits the author's context) runs this protocol. Its cost scales with the change's risk, not with habit; independence comes from a context that never wrote the code, not from how many agents run.

**Your role decides what you run:**

- **Author** (you or this session wrote the change): do not run Phases 2 to 4 yourself. Pick the tier, run Phase 1, which dispatches the review, then relay its report as Phase 4 and carry on with Phase 5. You own the review loop (**When the review loop ends**).
- **Dispatched reader** (an author's session started you with this file): run Phases 0 to 4 once (Phase 1 only takes the findings you were handed) and return the report. State the tier the change deserves, judged in every round on what the whole PR does (its description and file list); if it is higher than the one run, say so first, and the author reruns the round at that tier. Do not dispatch another reviewer, post, or run the loop; the author's session does those.
- **Independent reader** (someone else's change, such as a teammate's PR): run every phase yourself, Phase 1's `/code-review medium` included when the high tier applies, and own the loop.

**Tiers:**

- **High tier** when any of these holds, whatever the size of the diff: a new subsystem; a change that adds a destructive operation, or whose output reaches an existing one (class `destructive-op-reachability`: a path, a glob, a list that feeds an `rm -rf`, an overwrite, a `DROP`); a change to persisted state or its format (class `migration-tolerance`); a security, privacy, access or governance boundary; a change shipping to a sensitive target. Phase 1 runs `/code-review medium <PR number>`, or `/code-review medium <branch>` before a PR exists; always name the level, since a bare call reuses the last one typed. The `high`, `xhigh` and `max` levels are not used: their cost buys little over medium plus the independent reader. `ultra` (a billed multi-agent cloud review) is also worth recommending; it is user-triggered, so name it to the user rather than trying to launch it.
- **Light tier** only when none of those holds: `/code-review medium` is not run; for an author, the dispatched reader alone.
- **Unsure** means high.
- **A failed review is not a clean one.** When the dispatched reader or any finder agent errored (rate limit, API failure, timeout), zero findings means unverified, not clean: rerun that review before reporting it.

**Never hand-read your own diff and call it reviewed.** A clean self-eyeball is not a review; it is the author agreeing with themselves.

## The bug-class catalog

[references/bug-classes.md](references/bug-classes.md) holds every class of bug already paid for once: the nine core rubric classes and the classes learned since, each with its symptom, the question that catches it, the guard that prevents it, and dated incidents. Authors walk it before review, readers walk it during review, and the loop adds to it after merge. A loop that relearns a catalogued class has wasted a round.

## Before you ask for review

The author's pre-flight, before the first round:

1. **Walk the catalog against the diff, recent repeats first.** Run `python3 "<plugin-root>/skills/elenchus/scripts/ledger.py" checklist --catalog "<plugin-root>/skills/elenchus/references/bug-classes.md"`: it lists the classes reviewers found in two or more PRs this week, across every repo on this machine. Ask those questions first, then every core class's question, and each learned class's question wherever the diff touches its trigger. Skip a class marked **Retired**: a mechanical check now catches it. Fix what the walk finds before a reader spends a round on it.
2. **Code that parses another language or format** (bash, a regex, TOML, YAML, paths, a URL, a CLI's argv) gets a differential or property test against the real implementation: generated inputs fed to both your parser and the real one (bash, `tomllib`, `os.path.realpath`, the program itself), failing on any disagreement. A hand-picked example list only proves the cases its author thought of (class `shell-semantics-mismatch`).
3. **Mutation-check the guards** (each run is a probe under the sandbox rule in Phase 2, pass 1). First run the unmutated code through the same harness: it must pass, and a mutant counts as killed only by a test that passes on that base. A base that already fails, from a stale copy or a test that reads the machine's live state, makes every mutant look killed. Then flip each guard condition in turn (invert it, drop a branch, widen an allow-list) and confirm a test goes red; restore it after. mutmut (Python) or Stryker (JS and TS) automate this; a handful of conditions can be flipped by hand. A hand-rolled harness stops each mutant's run at its first failing test and ends the run's whole process group, so a killed mutant costs seconds, not a full suite. A guard no test can fail is unguarded (class `vacuous-guard`).
4. **Start the deferred-findings ledger** in the PR body, or in IMPL.md before a PR exists: one line per finding the author chose not to fix in this change, with its class, why, and the issue that tracks it.

## Repo context

A change must not edit the rules that judge it, so elenchus never loads the working tree's `.claude/skill-context.md`, which a PR can edit. It reads the file as committed on the **default branch's commit**. Both ids come from the host as full commit ids, never a ref name, since a local ref can be the change wearing the base's name; the base is the default branch even for a stacked PR, whose own base is a branch its author controls:
```bash
repo=<owner/name>   # the repo under review, which may not be the current folder's
base=$(gh api "repos/$repo/commits/HEAD" --jq .sha)
head=$(gh pr view <N> -R "$repo" --json headRefOid --jq .headRefOid)
bash "<plugin-root>/_shared/skill_context.sh" --base="$base" --head="$head" <target-path>
```
Before a PR, review the checkout itself: drop `--head` (and pass no head to `own_checks.py`, which then adds the uncommitted and untracked files).
A base that holds the head is refused, since it is the change itself, and so is one whose shared history a shallow clone hides. When the script says a commit is missing, `git fetch origin <id>` (or `git fetch --unshallow`) and run it again: a fetch writes only remote-tracking refs and objects and runs no code from the change, so it is setup, not a probe; when it says the base has no `.claude/skill-context.md`, review without hints and say so in the report. Any other file from the base goes through the same guarded read, such as the catalog when reviewing techne itself: `bash "<plugin-root>/_shared/skill_context.sh" --base="$base" --head="$head" --file=plugins/techne/skills/elenchus/references/bug-classes.md <target-path>`.

No context file: elenchus still runs with no hints; infer the test and run commands from the Makefile or ask. Add an optional `## elenchus` block for repo-specific hints; see Scaffolding below.

Read the `## elenchus` section if present (optional hints — known destructive ops, load-bearing surfaces, reproduce recipes, what "the feature works" means here).

For the commands to actually *run* the code, fall back in order to `## audit` (lint/test targets), `## theoros` (`repl_command`), then the repo `Makefile`. With no hints it needs no config.

## Protocol

Run the phases your role covers (see **The cardinal rule**), in order, on the round's scope: a later round's is narrower (**When the review loop ends**). Do not skip one because the change "looks small" — the highest-value bugs hide in changes that look small.

### Phase 0 — Frame the load-bearing claim
State, in one sentence, the single claim the change rests on ("this fix makes X portable", "this feature lets the model cite summaries", "this refactor is behavior-preserving"). That claim is your hypothesis to break. Everything after is an attempt to find the input, state, or path that falsifies it.

**Edits its own check:** run `python3 "<plugin-root>/skills/elenchus/scripts/own_checks.py" --repo <target-path> --head "$head" "$base"` (the same ids; it prints the head it read, and marks a file only named by a gate file as the weaker signal). It lists the changed files that are part of the change's own checks (CI and hooks, tests, tool config such as `pyproject.toml` and `Makefile` at the repo root, a package folder's config files (`web/tsconfig.json`), any file but prose in a dot-folder, and any dotfile but prose, at any depth (`.cargo/config.toml`, `.prettierrc`), `.claude/`, review rules, the guard plugin, and any file the base's workflows, git hooks or tool config names). Report each (in a later round, each the round changed) under **Edits its own check** and confirm the change weakens none of them: no test deleted or loosened, no gate skipped, no budget widened. The list is found by location (the repo root, dot-folders, a package's folder), name and file shape, so it cannot know every tool's config: a file it leaves out is not cleared, and a reader still judges every changed file that could hold a rule.

### Phase 1 — Drive the engine
- **Author:** in the high tier, run `/code-review medium` on the round's scope first. Then dispatch the reader with `model` set explicitly to the strongest model the session can dispatch: `opus`, or the session's own model when it is stronger, such as `fable` (an unset model falls back to a default, usually the author's session model, which may be a cheaper one; review is the step that most needs the strongest reasoner), this prompt, and that command's findings, if any, and **no authorship narrative**: "You are the dispatched reader for techne:elenchus. Read <path to this SKILL.md>, then its bug-class catalog. Review <PR number or branch> as the dispatched reader. Round <n>. Scope: <the whole change, or <last reviewed head>..<head>>. Tier run: <high or light>. Deferred-findings ledger: <where it is, or none>. Findings so far: <each with its round, class, file:line, and open or fixed in which commit, or none>. Places swept: <for each fixed class, or none>. Run Phases 0 to 4 once and return the report. Do not dispatch another reviewer, post, or run a review loop." Relay its report as Phase 4.
- **Dispatched reader:** read the catalog and the deferred-findings ledger before the diff. Take the findings you were handed as input, not verdict; you still owe the three passes below, which `/code-review medium` does not force.
- **Independent reader:** in the high tier, run `/code-review medium` on the round's scope yourself, then treat its findings the same way.

### Phase 2 — The three passes diff-reading skips
The bugs that pure diff review loses live here. Each one is invisible in the `+/-` and surfaces only by reading or running the code *around* the change.

1. **Reproduce the load-bearing claim.** Run it. Build the input matrix and check the boundary cells: `null` / `undefined` / empty-string / zero-rows / first / last / the `>= N` edge. Re-derive any number, table, or "all green" the change claims rather than trusting it. If you cannot reproduce it, that is a finding: anchor it to the line that makes the claim, with your attempt as its evidence.
   Run every probe in a sandbox, never against the owner's machine state. A probe is any command that runs the code under review or feeds it input: its tests, its CLI, a hook given a crafted command, a mutation run. Reads are exempt, such as `git log`, `git show`, `git diff`, `git status`, `gh pr view`, `gh pr diff`, `grep`, and `gh api` with no `-f`, `-F`, `--input`, `-X` or `--method`.
   - Setup runs nothing from the change, so it alone stays outside the sandbox, with git's global and system config off (`GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1`) so no hook or filter of the owner's runs: `git clone --no-checkout --no-hardlinks --template=` the local checkout (or the remote URL) into a fresh temp dir, fetch the head there from the remote (`git fetch <remote-url> pull/<N>/head`), and `git remote remove origin`; the checkout itself runs inside the sandbox. Before a PR exists, clone the local checkout and copy the working-tree changes in (`git diff | git apply`, plus untracked files). A `git worktree add` shares refs, stash, hooks and config with the owner's checkout, so it is no copy.
   - Everything after setup runs inside an OS sandbox (Claude Code's sandbox, bubblewrap, a container), the dependency install (`uv sync`, `npm ci`) included, since an install runs the change's build hooks and scripts. The sandbox gives a filesystem read-only except the temp dir; `env -i` with only `PATH`, a locale and package caches inside the temp dir; none of the owner's credentials (the `gh` token, git's credential helper, `SSH_AUTH_SOCK`, the real `HOME` and its global git config); the real home masked (an empty tmpfs over it); and network only to the package registries during the install, then none. Where the network cannot be limited to registries (bubblewrap or a container with no proxy), install offline from a cache a step that runs no project code filled outside, or leave the install unrun and mark the claim PLAUSIBLE. `make test` in the clone is a probe.
   - Without an OS sandbox, leave the install and every destructive probe unrun and mark the claim PLAUSIBLE. Another probe may run from `env -i` with cwd and `HOME` in the temp dir, but `env -i` does not stop a path the code hardcodes, a `..` escape, or a home read from the passwd database (`ssh` writes `known_hosts` there whatever `HOME` says).
   - As a last check, refuse a probe whose text writes outside the temp dir, or into the real home or the Windows drive mounts. Text cannot show `~user`, a hardcoded path or inherited config (`GIT_CONFIG_GLOBAL`, `GH_CONFIG_DIR`), so this never replaces the sandbox.
   A probe list for a guard holds exactly the destructive commands the guard exists to stop; one run with the real `HOME` emptied the owner's `~/.gitconfig` (`rebase-arms-live-test`).
2. **Trace every consumer.** `grep`/`glob` every call-site of every symbol the change touched, across the **whole tree**, not the diff. Ask of each: does this caller still hold? Did the change reach the surface that actually matters (the docstring the model reads, the wrapper that gets registered, the path that ships)? *(This is how a feature passes every test and still ships dead: the enriched guidance landed on the inner function, not the wrapper the harness surfaces.)*
3. **Review against `main`, not the diff.** Read the unchanged code the change now interacts with. Old persisted state, sibling code paths, and callers outside the diff are all in scope.

### Phase 3 — The catalog
Walk the [bug-class catalog](references/bug-classes.md): every core class (1 to 9), and each learned class whose trigger the diff touches. For each, either find the falsifying case or clear it by name under **Verified clean**.

### Phase 4 — Report
Emit the structured report (format below). End with an explicit merge verdict and what you are holding on, if anything.

Then record each new Blocking and Should-fix finding in the machine-wide findings ledger, one call per finding, so every later review and author on this machine learns from it:

```bash
python3 "<plugin-root>/skills/elenchus/scripts/ledger.py" append --repo <owner/name> \
  --pr <number, or the branch before a PR exists> --round <n> --severity <Blocking|Should-fix> \
  --class <slug or "new: <short name>"> --line "<the finding in one line>"
```

The ledger stays on this machine (`~/.local/state/elenchus/findings.jsonl`), so a private repo's name is fine there: the daily fold-back does not read a private repo's findings into the catalog. A finding of a repo on `scripts/public-repos.txt` is different. What its line says may be published in the catalog, in ordinary words, so write that line as you would write in the public repo itself.

### Phase 5 — Post the distilled summary
If an open PR exists for the branch under review and its **Author** (defined under **Only on someone else's PR** below) is not the account owner (`Author ≠ account owner`), post the distilled summary (contract in **Posting the summary** below) as a **single** `gh pr comment`. This is default behavior, not opt-in — the review of record belongs on the PR. Skip when there is no PR, when `Author == account owner`, or when the invoker explicitly said to keep it local; the report then stays in-session (Blocking or Should-fix findings still open when the review loop ends go to its linked issue, when one exists; see **When the review loop ends**).

Derive the **Author** before posting — never assume.

## Honesty discipline

- State plainly what you **could not** verify or reproduce — that gap is information, not weakness.
- Correct an earlier finding when reproduction contradicts it.
- Sign off **positively** on the surface you scrutinized and cleared ("the read-only viewer cannot throw — every dereference is guarded", "the engine is byte-identical, this is a pure reframe"). Naming what is safe is what makes the review trustworthy.

## Output format

Severity-ranked, most-actionable first. Header fields:
- **Reviewed head** — the full SHA the review read (`gh pr view <N> --json headRefOid`, or `git rev-parse HEAD` for a local branch), and in a later round the head it started from. A push after it means the verdict no longer applies: a new round reviews the new head.
- **Edits its own check** — `none`, or each file `own_checks.py` listed, with whether any check was weakened

Each finding:

- **Severity** — Blocking / Should-fix / Minor / Informational, or the tag `Pre-existing`
- **Class** — the catalog slug, such as `unmirrored-parallel-guard`, or `new: <short name>` when no class fits; required on every Blocking and Should-fix finding
- **Anchor** — `path/to/file.py:LINE`
- **Evidence** — what shows it: a command with its output, a failing test, or a quoted path through the code, never a name alone. Without an anchor and evidence it is not a finding
- **Verdict** — CONFIRMED (you reproduced it) | PLAUSIBLE (reasoned, not run)
- **Failure scenario** — concrete inputs/state → wrong output/crash, and the reachable path to it
- **Fix** — the deep fix, with a regression test that locks it

Close with: a one-line **merge verdict** (mergeable / hold on finding #N / not mergeable + why), the **Reviewed head**, and a **Verified clean** list of what you checked and cleared.

## When the review loop ends

A change often takes several rounds: review, fix, review again. The author's session (or the independent reader) owns the loop: it re-dispatches, counts the time, decides to stop and writes the stop down. A dispatched reader runs one round and writes only to the findings ledger. Each round dispatches a fresh reader, never a resumed one: a resumed reader re-reads its whole context on every turn, and AI reviewers decline in later rounds of one review ([MCR-Bench](https://arxiv.org/abs/2608.27442)). The PR's owner fixes each finding, with a regression test that runs in CI wherever the finding is testable. On someone else's PR a round ends with the Phase 5 comment, and the next round starts when the owner pushes. When a PR exists, start each round by re-reading its comments and reviews.

- **Round 1 reads the whole change; a later round reads what changed since.** Its scope is `git diff <last reviewed head>..<head>`, the open findings, and whatever that change touches: callers, guards, sibling paths. Commit the fixes first: an empty range reviews nothing. After a merge of the default branch, read `git log -p --remerge-diff <last reviewed head>..<head> --not <default branch>`, which leaves out what came from there; after a rebase, `git range-diff --creation-factor=100 <default branch> <last reviewed head> <head>`, and `git show` each commit it marks `>` (new) or `<` (dropped). It does not go through the untouched rest again: about 59% of what Anthropic's own reviewer kept flagging had been there since its first pass ([source](https://claude.dev/blog/solving-code-review-at-anthropic/)). The claim to break is that each fix works and opens nothing worse. In the high tier the command is `/code-review medium <last reviewed head>..<head>`; it takes the whole change after a merge or rebase, when a round is rerun at the high tier, and in a last whole read.
- **A finding starts a sweep.** Before pushing the fix, the author looks for the same class across the whole PR, fixes every instance and lists the places looked at. The next reader checks that list; a place it missed or wrongly cleared is a new finding of that class. With no list, as on someone else's PR, the reader sweeps.
- **No finding is reported twice.** The reader gives each finding it was handed one line, ending in `: fixed`, `: still open` or `: worse`, and leaves a deferred one out unless the change made it worse or reaches it by a new path. From the third round that has new Blocking or Should-fix findings, the report also says whether the approach itself should change, and to what.
- **A `Pre-existing` finding does not hold the merge.** The tag is for a fault the default branch already has, which the change neither worsens nor newly reaches. The loop's owner files it as an issue (a security hole in a public repo goes to the user instead, as does everything under "keep it local"). It holds the merge, under its ordinary severity, only when the PR claims to fix exactly that.
- **Reproduce before reporting.** The reader makes one attempt to reproduce each Blocking or Should-fix finding not yet reproduced. One that still fails stays PLAUSIBLE and is recorded as open: it holds the merge, but does not by itself keep the loop going. Open means any Blocking or Should-fix finding not yet fixed.
- **Keep going** while the round has a reproduced Blocking or Should-fix finding (see Output format) on a reachable input: one that a caller in the repo, or a documented usage, can produce, unless a pause below applies.
- **Stop** in every other case: what remains is Minor, Informational, `Pre-existing`, unreachable, or recorded as open. One exception: work reviewed until clean (see **Pause when it runs long**) stops only after a round that read the whole change ends this way, since a narrow round cannot see a fault that round 1 missed.
- **Write the stop down.** Open Blocking or Should-fix findings go in the Phase 5 comment when `Author ≠ account owner` (defined under **Only on someone else's PR**). When `Author == account owner`, they go in the PR's linked issue when one exists (the issue its body names with `Closes #N` or `Fixes #N`; with several, the first), under the same contract as the Phase 5 comment (account owner's voice, no provenance); with no linked issue, tell the user the PR waits on them. Minor findings stay in-session, and "keep it local" keeps everything in-session.
- **A class that recurs escalates.** When a Blocking or Should-fix finding's class already had a finding in an earlier round of this loop, do not patch the new instance: make the structural fix (one shared helper every parallel path calls, a canonical format instead of a wider regex, the real parser instead of a model of it), with a differential, property-based or mutation test. The reader names the recurrence and that fix in its report.
- **A heuristic needs a stated limit.** Some code cannot be complete: a list of names or file shapes, a redactor, a model of the shell. Each round then finds one more missed case and one more over-broad one. After a second round in the same class, write the heuristic's limit into its docs and say which error is the safe one (listing too much, redacting too much). Give the next reader a binding ruling: cases inside the limit are Minor, for a follow-up issue, and the round holds only for what it does not cover, such as a crash, quadratic time, a broken guard, or a doc claim the code does not keep. (techne#405's config list took 12 rounds before it had one.)
- **Pause when it runs long.** The budget is the one the user set, in rounds or in the reviewer's own working time (not time spent waiting for the owner). Stop and report when the loop passes it, or when a reader says the approach itself should change; resume only on the user's go-ahead. With no budget set, it follows the stakes. Docs, notes and small edits get three rounds; after the third, report what is open instead of starting a fourth. Substantive code and paper changes stop at the first clean round, with a ceiling of five, then report what is open. Registered study rules, governance and security code, destructive operations, and anything the user asks for are reviewed until clean. When the loop stops with fixes made after its last round, one more fresh reader verifies those fixes.

## After merge

Nothing to do by hand. A daily job (`scripts/foldback.sh`, run by a systemd user timer; see the docs page) reads the ledger and opens one catalog PR to techne: a dated incident (`repo#PR rN (YYYY-MM-DD): what happened`) for each finding of a catalogued class, a full entry for each `new:` class found in two or more PRs, deduplicated against the classes already there. It also runs the escalation ladder: a class found in two or more PRs in a week is on the author's checklist above, and one found in three or more gets a "Mechanical check: <class>" issue for a lint rule, test or hook. When that issue closes, the next fold marks the class **Retired**. On a machine without the timer, the author folds the ledger by hand: run `ledger.py fold --catalog <bug-classes.md>` and add what it lists.

## Posting the summary (Phase 5)

Default: after emitting the in-session report, post a **single** distilled comment to the PR, its visible text about 150 words (phylax's `block_long_bodies` holds comments to that), each finding's detail in a `<details>` section. Write the body to a temp file and post with `gh pr comment <N> --body-file <file>` (a file, not inline `--body`, so multi-line Markdown survives). One comment per run — never inline per-line comments, never a multi-comment dump. Post even on a clean pass; the record that the change was scrutinized is the point.

Guard: only when `gh pr view --json number,url` resolves an **open** PR for the current branch. No PR (local or pre-PR review) → skip posting, keep the report in-session. Honor an explicit "keep it local" from the invoker.

### Only on someone else's PR

The comment publishes under the invoking developer's GitHub account, so the account owner is the one speaking. Derive the **Author** live — no config file, and no assuming from the repo you are standing in:

```bash
gh api user --jq .login                              # the account the comment posts as
gh pr view <N> --json author --jq .author.login      # who opened the PR
```

**Define Author once:** `Author` starts as the PR opener (`author.login`). When the opener is the account owner on a solo repo (`python3 "<plugin-root>/_shared/repo_kind.py" <target-path>` prints `solo:`), an engine that opens PRs under the owner's login (`agy`, or the Copilot CLI; Copilot's cloud agent opens as `copilot-swe-agent` on `copilot/` branches) counts as the `Author` instead **only** when one of these signals holds:

- the invoker explicitly states that the engine authored the PR, or
- the PR carries a fixed marker written by an engine brief: an `agy/` branch prefix or a standalone `Engine: <engine>` line (such as `Engine: agy`) in the PR body.

A passing mention of an engine in the branch name, title, or PR body does **not** count (a human PR that discusses `agy` or fixes an `agy` skill still has `Author == account owner`). On a team repo (or when `repo_kind.py` prints `team:`), an opener matching the account owner stays `Author == account owner` so a comment under the owner's login never reads as self-approval.

**Author == account owner → do not post.** The report stays in-session for the account owner to act on: fix the findings on the branch, and let the squash carry the result. A review comment on your own PR is the author talking to themselves in front of the reviewer, who reads the final diff, not the branch's history; it clutters the thread, and a verdict there pre-empts the human reviewer this entire method depends on.

**Author ≠ account owner** — post the Phase 5 comment (when an engine authored the PR under the owner's login, address the engine by name, since it fixes the findings). The comment is, in order:

1. **Merge verdict** — one line: mergeable / hold on finding #N / not mergeable + why, and the short head SHA it applies to (`at abc1234`).
2. **Findings** — Blocking and Should-fix only, each as: `path:line` — one-line failure scenario — the fix.
3. **Verified clean** — the one-line list of what was scrutinized and cleared.

### Never publish the review's provenance

Publish the **work**, which anyone can check, never how it was run.

- Never write "independent", "adversarial pass", "hostile review", or any variant describing the review itself.
- Never name the machinery: `/techne:elenchus`, the built-in review command, "review agents", "subagent", "effort level". Teammates cannot run it, so it is not evidence to them — it is jargon.
- Say what was done instead: "reproduced on a fresh clone under numpy 2.5.3", "traced every call site of `load_train` across the tree", "exercised CRLF, BOM, empty-file and arbitrary-cwd inputs".

### Every comment

- **Account-owner voice** — write as that person speaking: first person ("I reproduced...", "I'd hold on..."), teammates addressed as peers by name. Never refer to the account owner in third person or as "you" ("the author prefers...", "the preference of you and the reviewer" are both wrong), and no assistant framing ("the review found..." is fine; "I ran this for the account owner" is not). Same rule for any follow-up comment in the same thread.
- **No signature or AI-attribution footer** — post as a plain review comment.
- **Keep it about the code.** No account or personal state (API credit, billing, subscription tier, what a local machine has installed). If it explains a gap, say the gap: "not exercised end to end" rather than why.
- Drop Minor/Informational findings — they stay in-session — unless nothing else remains.

Clean-pass shape: the verdict, the Findings line reading `none blocking`, and the Verified-clean list — a few lines, not a placeholder wall.

## Scaffolding `## elenchus` into a repo (optional)

With no hints it needs nothing. To give the skill repo-specific aim, add to `.claude/skill-context.md`:

````markdown
## elenchus

```yaml
test_command: <how to run the suite, e.g. make test / uv run pytest -q>
run_command: <how to exercise the running thing, if not already in ## theoros>
destructive_ops:
  - <path:line or description of an irreversible op reviewers must trace to its inputs>
load_bearing_surfaces:
  - <the registered wrapper / shipped path / docstring the harness actually surfaces>
feature_works_means:
  - <what "the feature actually works" looks like end-to-end in this repo, beyond green CI>
```
````

All fields optional — each one you add sharpens a phase. `destructive_ops` feeds class `destructive-op-reachability`, `load_bearing_surfaces` feeds Phase 2 pass 2 and class `unreached-surface`, `feature_works_means` feeds class `looks-done-not-done`.

`/code-review medium` also follows the `REVIEW.md` at the root of the default branch. Start one from [references/review-template.md](references/review-template.md).
