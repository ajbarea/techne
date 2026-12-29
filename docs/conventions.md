---
description: "The conventions techne skills assume: Makefile targets, the dev-runner log archive, skill-context.md sections, COMMITS.md, the docs workflow and SHA-pinned actions."
---

# Conventions

Techne is opinionated. The skills assume a few conventions about how your repo is wired. This guide names them and shows the minimum each skill needs to work.

Each section flags which skill(s) depend on it. A repo can adopt only what it uses.

## The Makefile pattern

Techne's skills invoke your toolchain through `make` targets, not through raw tool commands. Wrap your build, lint, test, and check pipelines behind one-word targets so the same skill works against any stack (uv, npm, cargo, just, raw shell).

### Canonical target vocabulary

`techne:audit` runs whichever targets your `## audit` section lists under `phases`. The skill-context template starts with `setup`, `lint`, `test` and `ci`. Repos that have adopted techne in production share this wider set; lean on these names when they fit so cross-repo audits see one shape:

| Target      | Purpose                                                       |
| ----------- | ------------------------------------------------------------- |
| `setup`     | Install dependencies (uv sync / npm ci / cargo fetch / ...)   |
| `fix`       | Run every auto-fixer; one-way door, no check pass             |
| `lint`      | Format + lint check (no auto-fix)                             |
| `test-unit` | Unit tests only (fast feedback)                               |
| `test`      | Full test suite                                               |
| `build`     | Produce the deployable artifact                               |
| `validate`  | Fast pre-push gate (typically `lint test-unit build`)         |
| `ci`        | Mirror CI end-to-end                                          |
| `audit`     | Security audit (pip-audit / npm audit / cargo audit)          |
| `clean`     | Remove build artifacts and caches                             |
| `docs`      | Serve docs site locally (mark `do_not_run` for `techne:audit`)|
| `dev`       | Start dev server (mark `do_not_run` for `techne:audit`)       |
| `help`      | Show available targets                                        |

### Self-documenting help

Add a `## description` comment after each target name. A single grep+awk help target then renders the list at runtime, so every Makefile is its own README:

```makefile
help:                   ## Show this help
	@grep -hE '^[a-zA-Z][a-zA-Z0-9_-]*:.*?##' $(MAKEFILE_LIST) \
		| sort \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  %-12s %s\n", $$1, $$2}'
```

Set `.DEFAULT_GOAL := help` so a bare `make` invocation surfaces the menu.

### Starter template

Techne ships a polyglot starter at `templates/Makefile.example`. Pull it into a new repo:

```bash
curl -fsSL https://raw.githubusercontent.com/ajbarea/techne/main/templates/Makefile.example \
  -o Makefile
```

Each command target (all but `validate`, `ci` and `help`) is a `TODO` stub that exits 1 until replaced. `validate` and `ci` only depend on other targets. Copy the matching invocation from the inline cheat-sheet (uv / npm / cargo / pnpm) and delete the targets that don't apply.

For archived runs that `techne:audit` reconciles, wrap `make` from outside via `./scripts/dev-runner.sh <target>`. Do not call `dev-runner.sh` from inside a Makefile recipe; it invokes `make` and would recurse.

**Required for:** `techne:audit`.
**Recommended for:** `techne:ci-audit`, `techne:theoros`.

## The dev-runner archive

`techne:audit` doesn't run `make` directly; it diffs your terminal exit code against a per-invocation log archive. Each `make <target>` produces `logs/dev-<UTC-timestamp>-<target>.log` ending with a `SUMMARY` block:

```
==============================================================================
SUMMARY
==============================================================================
total elapsed : 3.96s
steps run     : 1
steps failed  : 0
overall rc    : 0

per-step:
  PASS  rc=0     3.93s  lint
==============================================================================
```

Techne ships `scripts/dev-runner.sh` as a reference implementation. Each run also points `logs/dev-latest.log` at the newest output; the runner truncates it every run, and `techne:audit` never reads it and its glob skips it. Pull the script into your repo:

```bash
mkdir -p scripts
curl -fsSL https://raw.githubusercontent.com/ajbarea/techne/main/scripts/dev-runner.sh \
  -o scripts/dev-runner.sh
chmod +x scripts/dev-runner.sh
```

Then invoke it from the shell, never from a Makefile recipe (it runs `make` itself, so the recipe would recurse):

```bash
./scripts/dev-runner.sh lint
```

Above the `SUMMARY` block, each output line is tagged `[<time>] [OUT  ] [<target>] <line>`, and a failing run adds `[<time>] [ERROR] [<target>] exit <rc>`. That is the same shape a Python `scripts/dev.py` runner writes, so `techne:audit` reads either.

**Required for:** `techne:audit`.

## `.claude/skill-context.md` (per-repo skill config)

Several skills read a single per-repo file at `.claude/skill-context.md`. They read it from the current directory's git root when they load, headed by that root's path. A skill pointed at a path in another repo re-reads it from that repo with `_shared/skill_context.sh <target>`. `techne:elenchus` reads it as committed on the default branch's commit (`skill_context.sh --base=<id> --head=<id> <target>`, full commit ids from the host only), so a pull request cannot edit the hints that review it. The skeleton ships with the techne plugin as [`skill-context.template.md`](https://github.com/ajbarea/techne/blob/main/plugins/techne/skills/setup/skill-context.template.md). `/techne:setup` offers to copy it into a repo that has none. Keep the sections for the skills you use and delete the rest.

Each `##` section maps to one skill family. Adopt only the sections for the skills you intend to use. A skill whose section is absent either stops and points you to `/techne:setup` (`audit`, `theoros`) or falls back to generic defaults (`docs-site`, `deslop`, `reslop`, `elenchus`, `research-grounded`, `latex`, `paper-review`).

### Section reference

The [template](https://github.com/ajbarea/techne/blob/main/plugins/techne/skills/setup/skill-context.template.md) shows every key with a placeholder.

| Section | Read by | Keys |
|---|---|---|
| `## repo` | `docsync`, `audit`, `research-grounded`, `ci-audit` | One paragraph on what the repo is, its CLI entrypoint and runner module. Optional line `- owner: team`, in exactly that form, to make skills ask before acting (see [Solo and team repos](#solo-and-team-repos)). |
| `## audit` | `audit`, `elenchus` (its test command) | `phases` (targets in dependency order), `fast_subset`, `stop_early`, `log_archive_glob`, `do_not_run`. |
| `## ci_audit` | `ci-audit` | `referenced_configs` (files whose edit changes CI output), `tool_error_markers`. |
| `## slop_ground_truth` | `deslop`, `reslop`, `docsync` | `authoritative_sources`, `test_locations`: what a claim is checked against. |
| `## scan_scope` | `deslop` | `skip` paths, `areas` (how a wide scan is split), `pattern_sources` (files that quote slop on purpose). |
| `## docs_site` | `docs-site`, `sisters` | `config`, `workflow`, `css_files`, `js_files`, `build_command`, `site_url`, `action_pins`. |
| `## theoros` | `theoros`, `elenchus` (its run command) | `repl_command`, `session_name`, optional `ops_command` for a log pane, optional `prerequisites` (`command` and `message` pairs checked before the session starts). |
| `## paper` | `paper` | `author`, `affiliation`, `email`, `bib`, `portfolio`. |
| `## paper-review` | `paper-review` | `lab_line`, `retrieval`, `mailto`, `report`. |
| `## latex` | `latex` | `markers`, `overfull_pt`, `engine`. |
| `## research_grounded` | `research-grounded` | `decision_docs`: files, directories or globs audited in addition to `IMPL.md` and `ROADMAP.md`. |
| `## logging` | `logging`, `sisters` | `ignore` (rules this repo opts out of, each with its reason), `skip` (path prefixes the check leaves out). |
| `## cleanup` | `sisters` (check 19), `_shared/cleanup.py` in CI | `roadmap_lines`, `impl_lines`, `agent_lines`, `agent_bytes`, `review_days`, `quarantine_days` (budgets), `transient` and `keep` (globs), `agent_file` (more instruction files, such as a memory index), `rules` (lesson and rule files reviewed every 90 days), `prune: off` (`prune: off (registered report)` also exempts a registered report's `ROADMAP.md` from the check). Every line in the section is a `- key: value` line (a note goes in an HTML comment), and a line anywhere else that names cleanup or sets prune is a config error, so a setting is read or refused, never dropped. See [working docs](#implmd-and-roadmapmd-working-docs). |
| `## vids` | `vids` (graphe) | `youtube_channel_id`, `youtube_handle`, `google_account`: the channel `studio_upload.py` must find in the avatar menu before it uploads or comments. |
| `## elenchus` | `elenchus` | `test_command`, `run_command`, `destructive_ops`, `load_bearing_surfaces`, `feature_works_means`; each is optional and sharpens one phase. |

**Required for:** `techne:audit`, `techne:theoros`.
**Recommended for:** `techne:sisters` (used for cross-repo skill-context parity checks), `techne:deslop`, `techne:reslop`, `techne:docsync`, `techne:docs-site`, `techne:ci-audit`, `graphe:paper` and `graphe:paper-review` (defaults work; the `## paper` and `## paper-review` blocks set author, bibliography and lab-overlap details), `graphe:latex` (defaults work with no config; the `## latex` block sets per-repo draft markers and thresholds), `techne:elenchus` (tier-0 works with no config; the `## elenchus` block sharpens each phase), `graphe:vids` (the `## vids` block names the YouTube channel its upload steps must find).

## `~/.claude/techne.toml` (user-level sister config)

`techne:sisters` reads a user-level config file at `~/.claude/techne.toml` that lists the repos to audit drift across. See [Configuration](configuration.md) for the schema and a worked example.

**Required for:** `techne:sisters`.

## Solo and team repos

`docsync` and `logging` act on a solo repo and ask on a team repo. `ci-audit` applies clear fixes on both. It asks before a fix that weakens a check, cannot be undone, costs money or reaches outside the repo, and on a team repo also when the fix is a choice between options. A solo repo is yours alone: nobody else can push to it or is invited to. People who send pull requests from their forks do not make it team, since their changes arrive through a PR you review. A fix the evidence settles is applied without a question there. A team repo has other people working in it, so there the skill asks first as described above. `_shared/repo_kind.py` decides, and only GitHub facts about you can make a repo solo: it is not in an organization, you administer it, nobody else can push, and it is not a fork of a live upstream unless its sister entry says `kind = "solo"`. Two signals can only make it team, and are checked first:

1. the line `- owner: team` under the `## repo` heading of the repo's `.claude/skill-context.md`, written exactly that way, in the working copy, the current commit or the default branch on GitHub, so a committed line reaches every collaborator. Any other line that could be an attempt at it also reads as team: `owner`, `owners` or `ownership` and `team` or `teams` on one line in another form or place (`**Owner:** team`, a commented-out marker, a sentence of prose), or an `owner:` key with nothing after it. The reason names the line number: write it as `- owner: team` to mark the repo team, or reword it so it is not taken for the marker;
2. `kind = "team"` (any case) on a `[[sisters]]` entry in `~/.claude/techne.toml` that matches the repo: by its checkout (the entry's `path`, else its folder under `workspace_root`); for another clone, by an origin of the entry's `repo`, else `<github_user>/<name>`; or, when no team entry matched those ways, by a team entry whose checkout has the same origin (a clone whose folder and GitHub names differ).

An `- owner: solo` line is not trusted on its own, since it is true only for its author. Anything unsettled, such as no GitHub origin, `gh` failing, a `techne.toml` that cannot be read or whose `[[sisters]]` list is malformed, or a `skill-context.md` that is not a regular file or is over 1 MiB, is treated as team, so a skill does not mistake someone else's repo for yours. To see the answer and the reason for any repo or file, run `python3 <plugin-root>/_shared/repo_kind.py <path>`, where `<plugin-root>` is the installed techne plugin (`~/.claude/plugins/cache/techne/techne/<version>/`) or `plugins/techne` in a techne checkout. A fork you work on as your own line, never sending its changes upstream, needs `kind = "solo"` on its sister entry to count as solo. `techne:sisters` reads the roster `kind` on its own, for conventions only a solo repo follows (the README masthead); acting without asking always goes through these facts.

## `IMPL.md` and `ROADMAP.md` (working docs)

Both sit at the repo root and are committed. `ROADMAP.md` holds the long view, forward only: milestones, the next-up order, design rules and the backlog. `IMPL.md` holds the work in flight: the current slice, what is done, what is next and how to verify it.

Finished work is recorded once, in git and GitHub: merged PRs, closed issues, releases and `git log`. No file keeps a growing list of what shipped, so `ROADMAP.md` has no Completed, Shipped or Done section. When an item ships, delete its scope block. What it taught becomes a lesson (`/techne:lessons`), a design rule kept in `ROADMAP.md`, or an issue. A file that is meant to be temporary, such as a review draft, carries `owner` and `expires` (or `reviewed`) frontmatter, and is harvested into the repo that owns it and deleted when it expires. research(2026-11): changelogs are generated from history, not kept by hand ([Pollock](https://rufuspollock.com/2026-02-25-changelogs-lightweight-best-practice)); owner and review-date metadata with a threshold check ([HVE-core](https://microsoft.github.io/hve-core/docs/contributing/documentation-maintenance), [Mintlify](https://www.mintlify.com/library/how-to-keep-documentation-up-to-date-with-regular-reviews)).

`_shared/cleanup.py check` enforces it: a done-log section in `ROADMAP.md`, a `ROADMAP.md` over 300 lines, an `IMPL.md` over 50, an agent instruction file over 200 lines or 25,000 bytes ([Claude Code memory docs](https://code.claude.com/docs/en/memory)), a transient file without an owner and a live date, a rule or lesson not reviewed in 90 days, or a retried or flaky-marked test without a live quarantine (fix it or delete it). A repo changes the budgets and names its transient files in the `## cleanup` section of `.claude/skill-context.md`. `techne:sisters` runs it as check 19, and its clean mode harvests and prunes a done-log. In a repo's own CI, run the cleanup action after a checkout, pinned to a techne commit; it runs the script from that same commit:

```yaml
jobs:
  cleanup:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@<commit sha> # vX
        with:
          persist-credentials: false
      - uses: ajbarea/techne/.github/actions/cleanup@<commit sha> # vX
```

That gate checks only what no calendar date decides, so a pull request never turns red because a date passed. Expiry, review age and quarantine ends run weekly: a scheduled workflow runs the same action `with: dates: true`, and `techne:sisters` check 19 runs every part.

On a branch, `IMPL.md` is that branch's resume state. A session that starts in the worktree after a restart, `/clear` or compaction should be able to pick up from `IMPL.md`, `git log` and the working tree alone, without the conversation or Claude's memory, which is one file per project shared by every worktree and kept on one machine. So:

- Rewrite the branch's `IMPL.md` and push after each finished task, not only at the end.
- A session starting in a worktree reads `IMPL.md`, the commits past the default branch and the uncommitted diff before it acts.
- A branch whose `IMPL.md` is unchanged since it left the default branch has not said what it is for. Write it before the work grows.

`IMPL.md` on the default branch describes the last slice merged. research(2026-10): Anthropic, "Effective harnesses for long-running agents" (a progress file and the git log are what a fresh context window resumes from).

**Read by:** the techne plugin's `resume_brief` option, which adds this state as context at session start ([options](plugins/techne.md#options)).
**Audited by:** `techne:sisters`, which marks a dirty, idle worktree whose `IMPL.md` is unchanged since its branch left the default branch as not resumable, and checks both files' budgets and the done-log rule (check 19).

## `COMMITS.md` (local commit draft)

`techne:auto-commit` writes a draft commit plan to `COMMITS.md` in your repo root. Gitignore it:

```
# techne:auto-commit local scratchpad
COMMITS.md
```

The file is intentionally local-only. The skill regenerates it when the tree has changed since the plan and leaves it alone while it is still current, keeps a `## Notes` section, and deletes it after the PR is opened.

**Required for:** `techne:auto-commit`.

## The docs-site workflow

`techne:docs-site` manages a Zensical-built GitHub Pages workflow. Techne ships a reference workflow at `.github-template/workflows/docs.yml`. Pull it into your repo:

```bash
mkdir -p .github/workflows
curl -fsSL https://raw.githubusercontent.com/ajbarea/techne/main/.github-template/workflows/docs.yml \
  -o .github/workflows/docs.yml
```

Then enable Pages in your GitHub repo settings (Settings -> Pages -> Source: GitHub Actions). The workflow runs on pushes to `main` that touch the docs, its config or the workflow itself, and on manual dispatch.

Its actions are pinned to the same commit SHAs as techne's own `docs.yml`, and `make guards` fails if the two drift apart. Dependabot only watches `.github/workflows/`, so after copying, your repo's Dependabot keeps the pins fresh.

**Required for:** `techne:docs-site`.

## Dependabot

Techne ships `templates/dependabot.yml.example`, the canonical Dependabot config that `techne:sisters` checks every repo against (check 11). Copy it to `.github/dependabot.yml` and keep the ecosystems your repo uses.

## Pinning GitHub Actions to commit SHAs

Every remote `uses:` reference in `.github/workflows/` is pinned to a full
40-character commit SHA, with the human-readable tag kept as a trailing comment:

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
```

Git tags are mutable; anyone with write access to an action's repo can repoint a
tag at a malicious commit. The tj-actions/changed-files compromise (2025-03, ~23k
repos) rewrote every tag to exfiltrate CI secrets. A commit SHA is immutable, so a
SHA-pinned workflow runs exactly the code you reviewed.

- **Generate the pins** with [`pinact run`](https://github.com/suzuki-shunsuke/pinact).
  It resolves each tag to its SHA and appends the `# tag` comment.
- **Stay fresh** with Dependabot's `github-actions` *version* updates, which bump
  both the SHA and the comment. GitHub emits Dependabot *security alerts* only for
  semver-pinned actions, so SHA-pinning trades the (rarely-firing) actions-CVE alert
  for tag-mutation immunity (the version-update PRs are GitHub's recommended
  companion). A `cooldown` (e.g. `default-days: 7`) holds a freshly-published release
  before the bump PR lands. research(2026-05): GitHub Docs "Secure use reference";
  CNCF "Securing GitHub Actions CI dependencies" recipe (2026-05-04).
- **Keep it pinned** with `make guards` (`scripts/check_action_pins.sh`), which fails
  the build if any remote `uses:` ref is not a full SHA. Local (`./…`, `$/…`) and
  `docker://…` refs are exempt. A workflow a skill ships as a template (under
  `plugins/*/skills/*/templates/`) must also pin each action at a SHA a live workflow
  uses. Dependabot updates both when the template's folder is listed in
  `.github/dependabot.yml`; the guard fails when the two drift apart. A sister repository can run
  the same check with techne's composite action, after `actions/checkout`
  (`uses: ajbarea/techne/.github/actions/check-action-pins@<SHA>`); it fails when the workspace has no workflows.

**Enforced by:** `make guards` (techne dogfoods this in its own `validate.yml`).
**Audited by:** `techne:sisters` (action-pin consistency across the fleet).

## Citation metadata and Zenodo

A repo that archives its releases on Zenodo describes itself in one `CITATION.cff` at its root. Zenodo reads it at each GitHub release, and GitHub turns it into the **Cite this repository** button. Keep no `.zenodo.json` beside it: Zenodo then ignores `CITATION.cff` entirely.

| Field | Convention |
|---|---|
| `title` | `<name>: <one-line tagline>`, the name spelled as the README title spells it, the tagline in lowercase unless it opens on a proper noun, no closing period. A paper uploaded by hand keeps the paper's exact title. |
| `authors` | `given-names` and `family-names` (Zenodo shows `Family, Given`), an `orcid` URL and an `affiliation`, spelled the same in every repo. |
| `version` | `X.Y.Z`, in step with the release. Zenodo records the tag, `vX.Y.Z`. |
| `keywords` | Lowercase, except acronyms (AI, LLM, LaTeX). |
| `license` | An SPDX id, such as `MIT`. |
| `doi` | The concept DOI, which resolves to the latest version, also listed under `identifiers`. Add it once the first release mints it. |
| `repository-code`, `url` | The GitHub repo and the docs site. |
| `abstract` | What the work does. Zenodo shows it as the description. |

Zenodo reads only the title, version, license, type, abstract, authors and keywords from the file, and links each version to its GitHub tag itself. A related identifier it cannot read from the file, such as the DOI of a paper the code supports, goes in the record's edit form, which keeps the record's DOI. A paper uploaded by hand follows the same creator, keyword and license rules, with version `v1` and a related identifier to its code repository.

**Audited by:** `techne:sisters` check 18, on every sister with Zenodo on. It also compares the live Zenodo record with the file. research(2026-11): Zenodo's [CITATION.cff](https://help.zenodo.org/docs/github/describe-software/citation-file/) and [.zenodo.json](https://help.zenodo.org/docs/github/describe-software/zenodo-json/) pages, the [CFF 1.2.0 schema guide](https://github.com/citation-file-format/citation-file-format/blob/1.2.0/schema-guide.md), and DataCite's [creator property](https://datacite-metadata-schema.readthedocs.io/en/4.5/properties/creator/).

## Adopting incrementally

You don't need all conventions at once. Common starting points:

- **Just want commit drafting?** Adopt the `COMMITS.md` gitignore line. That's it.
- **Want the audit pipeline?** Adopt the Makefile pattern + `scripts/dev-runner.sh` + the `## audit` section of skill-context.md.
- **Want sessions to pick up where the last one stopped?** Keep `IMPL.md` per branch and turn on `resume_brief`.
- **Want cross-repo drift checks?** Adopt `~/.claude/techne.toml`. Sisters works without skill-context.md.
- **Want the full kit?** Adopt all conventions and the docs site workflow.
