# Sisters audit: the checks

Run from the shell after the config preamble in `SKILL.md`, which sets `$SISTERS`,
`$TEAM_SISTERS`, `$WORKSPACE` and `$GITHUB_USER` and defines `sister_path NAME` and
`sister_slug NAME`. A sister's folder is always `$(sister_path "$repo")` and its GitHub repo
`$(sister_slug "$repo")`, never `$WORKSPACE/$repo` or `$GITHUB_USER/$repo`: a sister may live
outside the workspace or belong to an organization. Every check is read-only.

## Contents

- [1. Action-pin drift](#1-action-pin-drift)
- [2. Skill-context structural parity](#2-skill-context-structural-parity)
- [3. GitHub merge-setting drift](#3-github-merge-setting-drift)
- [4. Open PRs rollup](#4-open-prs-rollup)
- [5. Branch and worktree hygiene](#5-branch-and-worktree-hygiene)
- [6. Local `main` divergence from `origin/main`](#6-local-main-divergence-from-originmain)
- [7. Toolchain pin drift in `pyproject.toml`](#7-toolchain-pin-drift-in-pyprojecttoml)
- [8. Branch protection on default branch](#8-branch-protection-on-default-branch)
- [9. Codecov config presence + bot-comment silencing](#9-codecov-config-presence--bot-comment-silencing)
- [10. `make clean` log-retention policy](#10-make-clean-log-retention-policy)
- [11. Dependabot config coverage](#11-dependabot-config-coverage)
- [12. README header convention](#12-readme-header-convention)
- [13. Worktree ignore](#13-worktree-ignore)
- [14. Docs-site shared files and nav coverage](#14-docs-site-shared-files-and-nav-coverage)
- [15. Agent instruction file](#15-agent-instruction-file)
- [16. Logging standard](#16-logging-standard)
- [17. Security floor](#17-security-floor)
- [18. Citation metadata](#18-citation-metadata)
- [19. Cleanup](#19-cleanup)

## 1. Action-pin drift

For every workflow file (`.github/workflows/*.yml` and `*.yaml`) across the active sisters, extract `uses: <actor>/<action>@<version>` pins. Most steps are written `- uses: …`, so the pattern must allow the list dash; without it the check sees a fraction of the pins and reports "no drift" over the rest.

```
for repo in $SISTERS; do
  grep -hE '^\s*(-\s+)?uses:' "$(sister_path "$repo")"/.github/workflows/*.y*ml 2>/dev/null \
    | sed -E 's/^\s*(-\s+)?uses:\s*//; s/\s*$//' \
    | awk -v r="$repo" '{print r "\t" $0}'
done | sort
```

Compute drift: any action (the `actor/action` part) pinned to *different* versions across repos. Report the action, each repo's pin, and which is newest. The newest pin in the set is the recommended target; unless the user has said otherwise.

Don't flag per-action when all repos pin the same version, even if that version is behind upstream; that's a separate "upgrade" question, not drift. The skill's job is to catch *inconsistency*, not to evaluate absolute freshness.

## 2. Skill-context structural parity

Each repo has `.claude/skill-context.md`. Required top-level sections across all sisters:

- `## repo`
- `## audit`
- `## ci_audit`
- `## slop_ground_truth`
- `## scan_scope`
- `## docs_site`

Verify by grep:

```
for repo in $SISTERS; do
  echo "--- $repo ---"
  grep -E '^## ' "$(sister_path "$repo")"/.claude/skill-context.md
done
```

Report any repo missing a required section, and any repo that has sections the others lack (not necessarily bad, since it could be a deliberate per-repo addition, but worth surfacing for review).

## 3. GitHub merge-setting drift

Expected uniform settings:

- `allow_squash_merge: true`
- `allow_merge_commit: false`
- `allow_rebase_merge: false`
- `delete_branch_on_merge: true`
- `allow_auto_merge: true`: needed so `gh pr merge --auto` works; without it every PR has to be hand-merged after CI flips green

```
for repo in $SISTERS; do
  echo "--- $repo ---"
  gh api "repos/$(sister_slug "$repo")" --jq '{sq:.allow_squash_merge, mc:.allow_merge_commit, rb:.allow_rebase_merge, del:.delete_branch_on_merge, am:.allow_auto_merge}'
done
```

Report any repo that drifts from the canonical expectation.

## 4. Open PRs rollup

```
for repo in $SISTERS; do
  gh pr list --repo "$(sister_slug "$repo")" --state open --json number,title,headRefName,createdAt,isDraft,mergeable \
    --jq ".[] | [\"$repo\", (.number|tostring), .title, .headRefName, .mergeable, .createdAt] | @tsv"
done
```

For each PR, note age (`createdAt` → days-ago), mergeability, and whether the check rollup is clean. Flag any PR open longer than 14 days; that's a rot signal, not necessarily a bug.

Don't pull full check details for every PR; that's the job of `techne:ci-audit`. Link to the PR URL and let the user drill down.

## 5. Branch and worktree hygiene

```
python3 <hygiene script>   # the hygiene.py path SKILL.md names
```

One run covers every active sister: local branches, remote branches, worktrees, stashes and uncommitted changes in the main checkout. Each item lands in one of three groups:

- **Safe to remove**: its PR merged into the default branch at this tip, or (a local branch with no PR) it is already in the default branch; a worktree on it is clean (or holds only a stale index whose tree is a commit inside the merged PR), unlocked, idle, not in use, and holds nothing ignored but build output. A branch other worktrees still use is kept when one of them is removed.
- **Needs a look**: unmerged commits, commits added after the merge, a PR merged into another branch, a closed-unmerged PR, a worktree that is dirty, busy, recently active, holding ignored work, or holding a stale index (its branch ref moved elsewhere while the index or files kept the older versions, so a commit would undo the move) that no merged PR's history contains, an orphaned worktree (its branch ref does not exist), a worktree where a tracked file differs from git's copy although `git status` is silent, a local branch another worktree is rebasing or bisecting, a finished branch that lives on (a PR was opened against it, it had two merged PRs, an alias names it, or its name is one such as `develop` or `release/1.2`), a remote branch with no PR or someone else's, an `old-ref` (the ref of a branch gone from origin that keeps git from fetching a new one, such as `x` beside `x/y`; the line gives the commands, and `git remote prune` would lose the commits it names).
- **Info**: branches of open PRs, stashes, uncommitted changes in the main checkout.

"Ahead of `origin/main`" is not used: a squash merge leaves every merged branch ahead forever. Report the groups per repo, and if anything is safe to remove, offer clean mode (SKILL.md).

## 6. Local `main` divergence from `origin/main`

Fast check: is any repo's local `main` out of sync with `origin/main`?

```
for repo in $SISTERS; do
  git -C "$(sister_path "$repo")" -c maintenance.auto=false -c gc.auto=0 -c core.logAllRefUpdates=always \
    fetch --quiet --no-prune --no-prune-tags --no-recurse-submodules --no-write-fetch-head \
    --no-tags --refmap= origin +refs/heads/main:refs/remotes/origin/main
  behind=$(git -C "$(sister_path "$repo")" rev-list --count main..origin/main 2>/dev/null)
  ahead=$(git -C "$(sister_path "$repo")" rev-list --count origin/main..main 2>/dev/null)
  echo "$repo: ahead=$ahead behind=$behind"
done
```

These are the options of the survey's own fetch (`FETCH` in `hygiene.py`), and they stay whatever the user's settings say: a prune deletes the reflog of a branch GitHub deleted, git's automatic maintenance the record of a worktree whose folder is gone, and a refspec of the user's may force a tag to where origin has it. Each can be the last record of a commit.

Report any non-zero ahead/behind. Behind = pull to catch up. Ahead = unpushed commits, investigate before continuing work.

## 7. Toolchain pin drift in `pyproject.toml`

Only inspect the *root* `pyproject.toml` of each repo; that's where the shared toolchain decisions live. Do not descend into workspace members (e.g., `<repo>/agents/*/pyproject.toml`); those are package-level, not toolchain-level, and would generate noise.

Extract five pins per repo:

- `requires-python`: the Python version envelope the project accepts.
- `[tool.ruff] target-version`: which Python features ruff assumes when linting / autofixing.
- Dev-dep specifier for `ruff` (in `[project.optional-dependencies.dev]` or `[dependency-groups.dev]`).
- Dev-dep specifier for `ty`.
- Dev-dep specifier for `pytest`.

```
for repo in $SISTERS; do
  f="$(sister_path "$repo")"/pyproject.toml
  [ -f "$f" ] || { echo "--- $repo --- no pyproject.toml, skip"; continue; }
  echo "--- $repo ---"
  grep -E '^requires-python\s*=' "$f"
  awk '/^\[tool\.ruff\]$/{flag=1; next} /^\[/{flag=0} flag && /^target-version/' "$f"
  grep -hE '"(ruff|ty|pytest)[">=<~!]' "$f" | sort -u
done
```

Compute drift the same way as check 1 (action pins):

- **`requires-python` drift**: differing lower bounds or upper caps across the sisters is drift. A repo with `>=3.9` while the others are `>=3.12,<3.14` is running on a looser envelope than its siblings and may regress on features the others use freely.
- **`target-version` drift**: this must be consistent with `requires-python`'s lower bound. Flag both cross-repo drift and intra-repo mismatch (e.g., `requires-python = ">=3.12"` but `target-version = "py39"`).
- **`ruff` / `ty` / `pytest` specifier drift**: any tool with different minimums across repos (`ruff>=0.8` vs `ruff>=0.9`) or that is unbounded in one repo (`"ruff"`) while bounded in another (`"ruff>=0.9"`) is drift.

Unlike action pins, the newest pin is **not** automatically the target. `requires-python` lower bounds often encode a support commitment that's deliberate per repo; raising a repo's lower bound can break users on older Python. Report the drift, then either:

- **Tooling pins (ruff / ty / pytest)** → the newest pin is the default recommendation; these have no support-contract cost.
- **`requires-python` / `target-version`** → surface the drift but do not recommend; ask the user which envelope they want to converge on.

## 8. Branch protection on default branch

Every sister's default branch should require at least one status check (from classic branch protection or a repository ruleset `required_status_checks` rule), block force-pushes, and block branch deletions. Don't require a specific number of contexts; that varies by repo's CI shape; just check that at least one is wired from either source and that force-push/deletion are blocked. Without required status checks, `gh pr merge --auto` merges at once without waiting for CI, even when `allow_auto_merge` is off.

```
python3 <branch_protection script> "$WORKSPACE" $SISTERS   # the branch_protection.py path SKILL.md names
```

Add `--table` for a Markdown table view or `--json` for JSON. The script prints one line per sister (`covered`, `not covered`, or `unknown`), reads `default_branch` and `allow_auto_merge` from `GET /repos/{owner}/{repo}`, checks both `GET /repos/{owner}/{repo}/branches/{branch}/protection` and `GET /repos/{owner}/{repo}/rules/branches/{branch}`, and exits 0 on repo checks. An API error or missing admin permission on an otherwise unprotected branch is reported as `unknown`, never `covered`. When a branch is `not covered`, it inspects recent PR check runs (`GET /repos/{owner}/{repo}/commits/{sha}/check-runs`) and prints the suggested `gh api` command (never run by the audit) to add required checks naming the CI checks the repo already runs on PRs. `enforce_admins` stays optional; leaving admin override on lets audit fixes ship in the same session, so treat it as a deliberate choice rather than drift unless the repo says otherwise.

## 9. Codecov config presence + bot-comment silencing

Any sister whose CI workflows invoke `codecov/codecov-action` should also carry a `codecov.yml` (or `.codecov.yml`) at the repo root with `comment: false`. Without the config, the bot posts an inline PR comment on every push; pure noise once the patch-coverage status check is visible.

```
for repo in $SISTERS; do
  uses_codecov=0
  if grep -rq 'codecov/codecov-action' "$(sister_path "$repo")"/.github/workflows/ 2>/dev/null; then
    uses_codecov=1
  fi
  [ $uses_codecov -eq 0 ] && { echo "$repo: no codecov-action, skip"; continue; }
  cfg=""
  for candidate in codecov.yml .codecov.yml; do
    [ -f "$(sister_path "$repo")/$candidate" ] && { cfg=$candidate; break; }
  done
  if [ -z "$cfg" ]; then
    echo "$repo: uses codecov-action but has no codecov.yml -> add one (sister convention: comment: false + target auto/2% + informational)"
  elif ! grep -q '^comment:[[:space:]]*false' "$(sister_path "$repo")"/$cfg; then
    echo "$repo: $cfg present but missing 'comment: false' -> bot comments will spam PRs"
  else
    echo "$repo: codecov-action + $cfg with comment: false ✓"
  fi
done
```

Report any sister that uses `codecov/codecov-action` but is missing `codecov.yml`, or has the config but doesn't set `comment: false`. Sisters not using codecov-action are silently skipped; this is a conditional check.

## 10. `make clean` log-retention policy

Every sister with a `logs/` directory should implement age-based pruning of `dev-*-*.log` archives instead of wiping `logs/` wholesale (or doing nothing). Canonical threshold: **30 days** (standard hot-tier log retention). The `*-latest.log` active handle must be preserved.

Detection covers both implementation shapes:

- **Python-script-delegated clean**: `LOG_ARCHIVE_MAX_AGE_DAYS = N` constant in `scripts/clean_build.py` or `scripts/dev.py`.
- **Makefile-inline clean**: `find logs … -mtime +N -delete` recipe line.

```
for repo in $SISTERS; do
  [ -d "$(sister_path "$repo")/logs" ] || { echo "$repo: no logs/ dir, skip"; continue; }
  py_thr=$(grep -hE 'LOG_ARCHIVE_MAX_AGE_DAYS[[:space:]]*=[[:space:]]*[0-9]+' \
             "$(sister_path "$repo")"/scripts/*.py 2>/dev/null \
           | grep -oE '[0-9]+' | head -1)
  mf_thr=$(grep -hE '\-mtime[[:space:]]+\+[0-9]+' \
             "$(sister_path "$repo")/Makefile" 2>/dev/null \
           | grep -oE '\+[0-9]+' | tr -d '+' | head -1)
  threshold="${py_thr:-$mf_thr}"
  if [ -z "$threshold" ]; then
    echo "$repo: logs/ present, no age-based prune -> add 30-day prune to clean"
  else
    echo "$repo: ${threshold}-day age-based log prune ✓"
  fi
done
```

Report:

- Any sister with `logs/` but no age-based prune (wholesale-wipe or no-op is drift).
- Any sister whose threshold differs from 30 days (the canonical pin): flag the value and ask whether to converge.
- Sisters with no `logs/` dir are silently skipped; this is a conditional check.

## 11. Dependabot config coverage

Every sister should carry `.github/dependabot.yml` covering each dependency surface it actually ships. The canonical config + per-ecosystem guidance live in `templates/dependabot.yml.example`. This check maps detected manifests to expected `package-ecosystem` entries and flags gaps; except where the config documents a deliberate deferral.

Scope mirrors check 7: inspect primary manifests only. Skip `templates/` (scaffolding emitted to generated projects) and `tools/` (dev experiments); those aren't the repo's shipped dependency surface and only generate noise. `uv` is the canonical Python ecosystem (GA 2025-03-13); `pip` still provides coverage but should be migrated. Docker maps from a literal `Dockerfile` only; Dependabot doesn't auto-detect `*.Dockerfile` custom names (dependabot/feedback#145), so a repo using that convention legitimately omits docker.

```
for repo in $SISTERS; do
  cfg="$(sister_path "$repo")/.github/dependabot.yml"
  [ -f "$cfg" ] || cfg="$(sister_path "$repo")/.github/dependabot.yaml"
  if [ ! -f "$cfg" ]; then
    echo "$repo: NO .github/dependabot.yml -> add one (template: templates/dependabot.yml.example)"
    continue
  fi
  declared=$(grep -oE "package-ecosystem:[[:space:]]*['\"]?[a-z-]+" "$cfg" \
             | grep -oE '[a-z-]+$' | sort -u | tr '\n' ' ')
  manifests=$(git -C "$(sister_path "$repo")" ls-files 2>/dev/null | grep -vE '(^|/)(templates|tools)/')
  expected=""
  echo "$manifests" | grep -qE '(^|/)(pyproject\.toml|uv\.lock)$' && expected="$expected uv"
  echo "$manifests" | grep -qE '(^|/)package\.json$'            && expected="$expected npm"
  echo "$manifests" | grep -qE '(^|/)Cargo\.toml$'              && expected="$expected cargo"
  echo "$manifests" | grep -qE '(^|/)Dockerfile$'               && expected="$expected docker"
  expected="$expected github-actions"
  missing=""
  for eco in $expected; do
    if [ "$eco" = uv ]; then
      echo " $declared " | grep -qE ' (uv|pip) ' && continue
    else
      echo " $declared " | grep -q " $eco " && continue
    fi
    # documented deferral: an in-config comment naming the ecosystem + defer/skip
    grep -iE '^[[:space:]]*#' "$cfg" | grep -i "$eco" | grep -qiE 'defer|skip' && continue
    missing="$missing $eco"
  done
  if [ -n "$missing" ]; then
    echo "$repo: missing ecosystem(s) for present manifests:$missing | declared: $declared"
  else
    echo "$repo: coverage OK | declared: $declared"
  fi
done
```

Report:

- Any sister with no `.github/dependabot.yml`.
- Any sister with a shipped manifest (`pyproject.toml`/`uv.lock`, `package.json`, `Cargo.toml`, literal `Dockerfile`) but no matching `package-ecosystem` entry and no documented deferral.
- Any sister still on the `pip` ecosystem: flag for migration to native `uv`.
- Deferrals (an ecosystem blocked on an open Dependabot issue, say) are recognized via an in-config comment naming the ecosystem + "defer"/"skip", so they don't false-positive.

## 12. README header convention

Solo sisters that ship a hero asset (`docs/assets/*hero*` or `*banner*`) should lead their README with the centered masthead: a `<div align="center">` wrapping, in order, the hero image, the `# Title`, a one-line italic tagline, then the badge rows; **Hero → Title → tagline → Badges**. Repos with no hero asset, and repos marked `kind = "team"` in `~/.claude/techne.toml` (`$TEAM_SISTERS`), are exempt; deliberately product/template-flavored tops (CTA-led, no shields badges, e.g. a fork-template PWA) are legitimate exceptions to *flag*, not auto-fail.

```
for repo in $SISTERS; do
  case " $TEAM_SISTERS " in *" $repo "*) echo "$repo: team repo, header convention N/A"; continue ;; esac
  rdme="$(sister_path "$repo")/README.md"
  [ -f "$rdme" ] || { echo "$repo: no README, skip"; continue; }
  hero=$(ls "$(sister_path "$repo")/docs/assets/" 2>/dev/null | grep -iE '(hero|banner)' | head -1)
  [ -z "$hero" ] && { echo "$repo: no hero asset, convention N/A"; continue; }
  hdr=$(head -25 "$rdme")
  div=$(printf '%s\n' "$hdr" | grep -c '<div align="center">')
  img_ln=$(printf '%s\n' "$hdr" | grep -nE '<img[^>]*docs/assets/|!\[.*\]\(docs/assets/' | head -1 | cut -d: -f1)
  h1_ln=$(printf '%s\n' "$hdr" | grep -nE '^# ' | head -1 | cut -d: -f1)
  if [ "$div" -ge 1 ] && [ -n "$img_ln" ] && [ -n "$h1_ln" ] && [ "$img_ln" -lt "$h1_ln" ]; then
    echo "$repo: centered masthead, hero before title ✓"
  else
    echo "$repo: hero asset ($hero) present but header off-convention (div:$div img:${img_ln:-none} h1:${h1_ln:-none}) → align to Hero→Title→tagline→Badges, or confirm intentional"
  fi
done
```

Report:

- Any solo sister with a hero asset whose README does not lead with the centered masthead (hero image before the `# Title`, inside `<div align="center">`).
- Repos with no hero asset, `kind = "team"`, or an intentional product/template top are exempt; flag as a question, never an auto-fail.

## 13. Worktree ignore

Parallel sessions each work in their own git worktree under `.claude/worktrees/`, so every
sister must ignore that path from a **committed** `.gitignore`. A rule that lives only in
`.git/info/exclude` works on this machine and is gone on the next clone. Either an explicit
`.claude/worktrees/` line or a broader committed rule such as `.claude/*` passes.

```
for repo in $SISTERS; do
  src=$(git -C "$(sister_path "$repo")" check-ignore -v --no-index .claude/worktrees/probe 2>/dev/null | cut -d: -f1)
  case "$src" in
    .gitignore) echo "$repo: ignored by .gitignore ✓" ;;
    .git/info/exclude) echo "$repo: ignored only by .git/info/exclude (machine-local) → add .claude/worktrees/ to .gitignore" ;;
    "") echo "$repo: not ignored → add .claude/worktrees/ to .gitignore" ;;
    *) echo "$repo: ignored by $src (not the repo .gitignore) → add .claude/worktrees/ to .gitignore" ;;
  esac
done
```

Report any sister whose ignore source is not the repo's own `.gitignore`.

## 14. Docs-site shared files and nav coverage

Every sister with a `zensical.toml` carries copies of the shared docs-site files (the
`main.html` and `copyright.html` overrides, `reveal.js`, the nav test), whose canonical
copies are in techne's `docs-site/templates/shared/`. A copy that differs has drifted: the fix
goes into techne and is synced out, never edited in the site. Zensical publishes every file
under `docs/`, so a page missing from the nav is a live page nobody can reach; a site whose
build runs `scripts/prune_site.py` deletes those pages and is exempt.

```
SYNC="$(sister_path techne || printf %s "$WORKSPACE/techne")/plugins/techne/skills/docs-site/scripts/sync_shared.py"
[ -f "$SYNC" ] || echo "techne checkout has no sync_shared.py → pull techne main, then rerun check 14"
for repo in $SISTERS; do
  r="$(sister_path "$repo")"
  [ -f "$r/zensical.toml" ] && [ -f "$SYNC" ] || continue
  out=$(python3 "$SYNC" --check "$r" 2>&1); rc=$?
  case $rc in
    0) echo "$repo: shared files match ✓" ;;
    1) printf '%s\n' "$out" | grep -v '^shared docs-site files match$' ;;
    *) echo "$repo: sync --check failed (exit $rc): $(printf '%s' "$out" | tail -1)" ;;
  esac
  [ -f "$r/scripts/prune_site.py" ] && continue
  python3 - "$r" <<'PY'
import re, sys, tomllib
from pathlib import Path
root = Path(sys.argv[1])
def pages(e):
    if isinstance(e, list): return {p for x in e for p in pages(x)}
    if isinstance(e, dict): return {p for v in e.values() for p in pages(v)}
    return set() if not isinstance(e, str) or re.match(r"https?://", e) else {e}
nav = pages(tomllib.loads((root / "zensical.toml").read_text())["project"].get("nav", []))
src = {p.relative_to(root / "docs").as_posix() for p in (root / "docs").rglob("*.md")}
for page in sorted(src - nav):
    print(f"{root.name}: docs/{page} published but not in the nav → list it or move it out of docs/")
PY
done
```

Report each drifted or missing shared file (fix: edit techne's copy, then
`python3 "$SYNC" <repo>` and open a PR in the site) and each unlisted page.

## 15. Agent instruction file

Each sister keeps its agent instructions in one committed root `AGENTS.md`, which Claude Code
(v2.1.277 and later), Codex and Copilot's coding agent all read, and no CLAUDE-family file.
Claude Code reads `AGENTS.md` only when no `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md`
sits in the working directory or above it. A `CLAUDE.md` that imports `AGENTS.md` still breaks a
session started in a subdirectory: the import is external there, so it loads only after an
approval dialog, and `claude -p` skips it. The script flags every `CLAUDE.md`,
`.claude/CLAUDE.md` and `CLAUDE.local.md` in the repo at any depth, tracked, untracked or ignored,
except below the top level of a wholly ignored folder such as `node_modules` (its own top level
is checked, unless it is a clone of another project), and every one in a directory above
the repo. `.claude/CLAUDE.local.md` is not a file Claude Code reads, so it is not flagged. The
user's `~/.claude/CLAUDE.md` is not flagged. A
symlinked `CLAUDE.md` checks out on Windows as a one-line text file. Sources:
<https://code.claude.com/docs/en/memory#agents-md>, <https://agents.md/>.

```
python3 <agents-md script> "$WORKSPACE" $SISTERS   # the agents_md.py path SKILL.md names
```

The script prints one line per finding and one passing line per clean sister, and always exits
0. Report each sister without a committed `AGENTS.md`, each `CLAUDE.md` or `.claude/CLAUDE.md`
(fix: move the content into `AGENTS.md` and delete the file), each `CLAUDE.local.md` (fix: move
it to `~/.claude/CLAUDE.md`, or set Project instructions to `claude-md-and-agents-md`), each
symlink, a sister that is not cloned, and a `git ls-files failed in <repo>: ...` line (git's own
error).

## 16. Logging standard

Each sister meets techne's logging standard (`techne:logging`'s
`references/standard.md`): its linters reject stray prints and badly formed log calls, no
secret reaches a log call, a copy of the shared logger matches techne's, every log file has a
cap, shell errors go to stderr, a refusal logs what it compared and the test that failed, a CI
job that writes a log file uploads it on failure, and no log file is committed. The script is the one
`/techne:logging` runs, so the rules cannot drift between the two.

```
python3 <logcheck script> --summary $(for r in $SISTERS; do printf '%s ' "$(sister_path "$r")"; done)   # the logcheck.py path SKILL.md names
```

It prints one line per sister, `<repo>: logging standard ✓` or `<repo>: N findings (<rule>
<count>, ...) → run /techne:logging there`, or `<repo>: not a git repository at <path>`, and
always exits 0. Report each line that is not ✓; the fix is a `/techne:logging` run in that
repo, one PR per repo.

## 17. Security floor

Each sister meets the security floor (#241): secret scanning and push protection on (free on
public repos; a private repo needs GitHub Secret Protection, a paid add-on, so it is the user's
call), Dependabot alerts on, zizmor and actionlint run in CI (a `run:` step, or
`zizmorcore/zizmor-action`; `raven-actions/actionlint`, `reviewdog/action-actionlint` or
`docker://rhysd/actionlint`), every action in a workflow or in the repo's own composite actions
(`.github/actions/**/action.yml`) pinned to a full commit SHA, or the workflow named in the
dependency lockfile `.github/workflows/actions.lock` (GitHub onboards workflows one by one; a
reusable workflow call needs a SHA either way; Docker refs and the repo's own `./` and `$/` refs
are out of scope), and least-privilege `permissions:`
in every workflow (at the top or on every job, never `write-all` at either level). Sources: GitHub's
[secure use reference](https://docs.github.com/en/actions/reference/security/secure-use) and
[workflow dependency lockfiles](https://docs.github.com/en/actions/concepts/security/workflow-dependency-lockfiles).

```
python3 <security_floor script> "$WORKSPACE" $SISTERS   # the security_floor.py path SKILL.md names
```

It prints one line per sister, `<repo>: security floor ✓` or `<repo>: N security floor gaps:
<gap>; ...`, with any note in parentheses (settings it could not read, a private repo's paid
scanning), and always exits 0. The GitHub settings need `gh` signed in with admin access to
the repo; without it (a team or collaborator repo) the line says the settings were not read,
never that they are off, and the workflow checks still run. Report each line
that is not ✓; fix each repo by its own PR.

## 18. Citation metadata

Each sister with Zenodo on (a Zenodo webhook on the repo, or, when the webhooks cannot be read,
a Zenodo DOI in its README or `CITATION.cff`) follows the
[citation convention](https://ajbarea.github.io/techne/conventions/#citation-metadata-and-zenodo):
one `CITATION.cff` and no `.zenodo.json`, since Zenodo ignores `CITATION.cff` when both exist.
The file's title is `<name>: <tagline>` (the repo's name or its README title); every author has
given and family names, an ORCID URL with a valid checksum and an affiliation (an entity
author needs only its name); keywords are lowercase strings except acronyms; `license` and
`repository-code` are set; the concept DOI is there once the repo has a published (not draft)
release; a quoted `version` is no older than the latest published release. The DOI must resolve
to a Zenodo record, must be the concept DOI rather than one version's, and that record must
carry the same title, creators (`Family, Given` with ORCID and affiliation) and keywords. One
ORCID must carry the same names and affiliation in every sister. Source:
<https://help.zenodo.org/docs/github/describe-software/citation-file/>.

```
uv run --no-project --quiet --with pyyaml python3 <citation script> "$WORKSPACE" $SISTERS   # the citation.py path SKILL.md names
```

It prints one line per sister, `<repo>: citation ✓`, `<repo>: Zenodo off (skipped)`,
`<repo>: citation not checked (...)` (GitHub could not be read and nothing local names a Zenodo
DOI, or the check itself failed) or `<repo>: N citation gaps: <gap>; ...`, with notes in
parentheses for what it could not read (webhooks or releases with gh's own error, a Zenodo record
it could not fetch, no release yet), then one line per ORCID whose names or affiliation differ
between sisters. It always exits 0, and one sister's failure never stops the others. Report each
gap line, each not-checked line and each ORCID line. Fix the file by PR; a released record that differs is fixed
in Zenodo's edit form, which keeps its DOI, never by a new version.

## 19. Cleanup

Finished work is recorded once, in git and GitHub: merged PRs, closed issues, releases and
`git log`. A file that keeps its own growing list of what shipped costs context in every
session and goes stale. Each sister's `ROADMAP.md` is forward-only (milestones, next-up order,
design rules, backlog) with no done-log section; `IMPL.md` stays the branch's short resume
state; agent instruction files stay under budget; and a transient file (one the repo's
`## cleanup` section names with `- transient: <glob>`) carries `owner` plus `expires` or
`reviewed` frontmatter, its own or a `README.md` above it, and is not past it. Budgets:
agent instruction files 200 lines and 25,000 bytes, from Claude Code's
[memory docs](https://code.claude.com/docs/en/memory) ("target under 200 lines per CLAUDE.md
file"; its every-session load cap is 25KB); `IMPL.md` 50 lines (the
[working-docs convention](https://ajbarea.github.io/techne/conventions/#implmd-and-roadmapmd-working-docs));
`ROADMAP.md` 300 lines; a `reviewed` date counts for 90 days, after Microsoft HVE-core's
[freshness check](https://microsoft.github.io/hve-core/docs/contributing/documentation-maintenance).
A repo changes any of them in its `## cleanup` section.

Rules are pruned as well as added, and a flaky test is fixed or deleted, never retried until it
passes: the Claude Code team "turn misses into rules - and routinely prune them" and delete flaky
tests "so the agent doesn't get trained to just retry until things pass" (Addy Osmani, "How the
Claude Code team thinks about verification", 2026-11). So each `### slug:` entry in a file the
repo names with `- rules: <glob>` (lessons, a bug-class catalog) needs a **Since**, **Reviewed**
or **Incidents** date within 90 days, and a rules file without entries (a `CLAUDE.md`) a
`<!-- reviewed: YYYY-MM-DD -->` line. Every retry or flaky marker in a tracked test file or test
config (pytest-rerunfailures, `@flaky`, a `retries:` or `retry:` key set to anything but 0 or a quoted string,
`retryTimes`, a test runner's `--retries` or `--retry` flag, a retry action, a skip that says
flaky) needs `quarantine: until YYYY-MM-DD #<issue>` on its line or the two above, at most
30 days out ([OneUptime](https://oneuptime.com/blog/post/2026-07-28-quarantine-flaky-tests/view),
[GitLab](https://handbook.gitlab.com/handbook/engineering/testing/quarantine-process/)); past
it, the test is fixed or deleted. Retries kept 4,962 of 5,000 buggy builds green in one
[experiment](https://devops.com/your-ci-retries-are-hiding-real-bugs).

```
python3 <cleanup script> check $(for r in $SISTERS; do printf '%s ' "$(sister_path "$r")"; done)   # the cleanup.py path SKILL.md names
```

It prints one line per finding, `<repo>: <finding> → <fix>`, or `<repo>: cleanup ✓`, and exits 0
(`--ci` exits 1 on a finding, for a repo's own CI). Report each line that is not ✓. A done-log
section is pruned by [clean mode](../SKILL.md#clean-mode)'s harvest step; a budget overrun is
fixed by hand, in the repo's own PR. A registered report gets no `ROADMAP.md` finding, since
its text is never edited: a sister marked `registered_report = true`, or a repo whose
`## cleanup` says `- prune: off (registered report)`, the mark its own CI can read.
`cleanup.py done-log` shows what would move.
