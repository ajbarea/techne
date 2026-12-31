# skill-context — techne

Repo-specific facts for canonical techne skills. Skills load it at load time
from the current directory's git root, and re-read it through
`_shared/skill_context.sh <target>` when pointed at a path in another repo. This is the meta-repo — the
skills shipped here run against sister repos; running them inside this repo
audits the skill collection itself.

## repo

- name: techne
- package_root: `plugins/<plugin>/` for each plugin this marketplace ships (`techne` code-repo skills, `graphe` document skills, `dokimasia` bibliography checks, `epistole` Gmail MCP server and setup skill, `phylax` hooks, `heuresis` idea triage skills, agents and its `heuresis` Python package, `schole` Brightspace course skills); `plugins/<plugin>/skills/` (one directory per skill, each a `SKILL.md` plus supporting markdown, templates and scripts), `plugins/<plugin>/_shared/` (files shared across that plugin's skills; `plugins/techne/_shared/` is the source for a file several plugins carry), `scripts/` (validation helpers), `tests/` (pytest over skill-shipped Python)
- language: Markdown (skill bodies) + Python (skill-shipped scripts under `plugins/*/skills/*/scripts/`, the frontmatter validator, pytest) + Bash (guard and runner scripts) + TypeScript (phylax's hooks module `plugins/phylax/hooks/register.ts`, a mod, with `plugins/phylax/tests/*.test.ts`)
- cli_entrypoint: none — consumers add the `ajbarea/techne` marketplace, install `techne@techne`, `graphe@techne`, `dokimasia@techne`, `epistole@techne`, `phylax@techne`, `heuresis@techne` and/or `schole@techne`, then invoke `/techne:<skill>`, `/graphe:<skill>`, `/dokimasia:check`, `/epistole:setup`, `/heuresis:<skill>` or `/schole:<skill>`. The repo itself is `package = false` in `pyproject.toml`.
- runner_module: no Python runner; `.github/workflows/validate.yml` calls the Makefile targets.
- default_branch: `main`
- has: a skill per directory under `plugins/*/skills/` (list them rather than trusting any written-down set), a plugin manifest per plugin at `plugins/*/.claude-plugin/plugin.json`, marketplace manifest at `.claude-plugin/marketplace.json` (also lists keryx from `ajbarea/keryx`), Zensical-powered docs site, no docker, no frontend

## audit

Audit drives the wrapper `make` targets, which mirror `.github/workflows/validate.yml` + `docs.yml`:

### Phase 1 — Setup

1. `make check-env` — confirm `uv` is on PATH (the only hard prereq; shellcheck and zizmor arrive as dev dependencies).
2. `make setup` — `uv sync --locked` pulls the `[dependency-groups.dev]` set (pytest, pytest-subprocess, ruff, ty, zensical, shellcheck-py, zizmor).

### Phase 2 — Manifest validation

3. `make manifests` — `python -m json.tool` on `.claude-plugin/marketplace.json` + every `plugins/*/.claude-plugin/plugin.json`.

- `make plugin-validate` — `claude plugin validate` on each plugin and the marketplace (hooks, userConfig), on the pinned Claude Code build; it also fails a mod whose gating hook (one that can refuse an action) has no `.catch`, read from `validate --json` `gatingHooks`.

### Phase 2b — Hooks modules

- `make plugin-test` — `claude plugin test` plus a strict `tsc` (TypeScript pinned in the Makefile) on each plugin whose `hooks/hooks.json` names `modules` (a mod), on the pinned Claude Code build; `scripts/check_hooks_modules.sh` gives `tsc` the declarations kept in `scripts/mod-types/` and fails when their first line names a build other than the pin. Since 2.1.295 the engine writes declarations only in an interactive session that develops the mod, so `make mod-types` regenerates them on your own login (tmux, no prompt sent); rerun it whenever `CLAUDE_CODE_VERSION` moves.

### Phase 3 — Skill structural validation

4. `make frontmatter` — `validate_skill_frontmatter.py` (every `plugins/*/skills/*/SKILL.md` has well-formed `name:` + `description:`, a name of 1-64 lowercase letters, digits and hyphens matching its folder, and a description of at most 1024 characters, per the Agent Skills spec) + `check_theoros_skill.sh` (theoros-specific section + README cross-reference checks).

### Phase 4 — Lint

5. `make lint` — `ruff check` + `ruff format --check` + `ty check` over `scripts/`, `plugins/`, `tests/` and `bench/`.
6. `make shellcheck` — `shellcheck --severity=warning` over `scripts/*.sh` plus the skill-shipped `.sh` files (`plugins/*/_shared/`, `plugins/*/skills/*/scripts/`, `plugins/*/hooks/`). The binary comes from the `shellcheck-py` dev dependency, so no system install is needed.
7. `make guards` — grep guards (no `.claude/skills/_shared` references, no legacy `aj-*` skill names, phylax's `hooks.sha256` in step with its hooks (`make hook-digests` writes it), every `_shared/` copy identical to its `plugins/techne/_shared/` source) plus `check_plugin_refs.sh` (every `${CLAUDE_PLUGIN_ROOT}`, `<plugin-root>` and `<skill-dir>` path resolves inside its plugin, and skill bodies use the placeholders) and `check_action_pins.sh`: every action SHA-pinned, starter workflows under `.github-template/` matching the live pins, and every workflow a skill ships under `plugins/*/skills/*/templates/` pinning only SHAs a live workflow uses. Then `scripts/check_private_names.py` scans everything a commit or push can carry (staged and working-tree files, unpushed commits' files and messages, the branch name, file names) for the owner's private repo names, read from `gh` at run time; it skips, saying why, wherever gh cannot list them, as in CI. It ends with sisters check 19 on this repo (done-logs, and the line budgets of the working docs and agent files).
8. `make test-unit` — pytest over skill-shipped Python, across one pytest-xdist worker per CPU (`PYTEST_WORKERS=N` sets the count, `PYTEST_WORKERS=0` runs one process), then the `serial` cases (hook latency and other wall-clock asserts) alone; a test whose wall-clock bound leaves less than about 2 s over its usual run carries `@pytest.mark.serial`, and a test waits for a started process to be ready instead of sleeping a fixed time (`tests/test_serial_marks.py` enforces both). A passed test that leaves something in the temporary folder fails, and only the last failed run keeps its folder, `/tmp/pytest-<checkout>` (`tests/leftovers.py`). Without TeX Live, the typst compile or tmux, set `TECHNE_NO_TEX=1` / `TECHNE_NO_TYPST=1` / `TECHNE_NO_TMUX=1`, and without Playwright's Chromium (`uv run --no-project --with playwright==1.63.0 playwright install chromium`) set `TECHNE_NO_BROWSER=1`, and without poppler (`pdftotext`, `pdfinfo`) set `TECHNE_NO_POPPLER=1`, and with neither PowerPoint nor LibreOffice set `TECHNE_NO_OFFICE=1`, or the guard tests fail rather than skip silently. With `$CI` set, any skip that `tests/ci-skips.toml` does not name fails the run (`tests/ci_skips.py`; other repos copy the plugin, so edit it here). `make test-sandboxed` runs the same suite under `srt` (pinned in `scripts/srt`) with no network, no reads of credentials, `/tmp` or `/mnt`, writes only to the repo and a private temp folder, and a cleaned environment; it still reads the rest of the home folder (Linux only; needs bubblewrap, socat, ripgrep and npm); it is not part of the audit. `make test-changed` runs only the tests of the files changed against `origin/main`, within 240 s, and names what it leaves to CI.
9. `make test-hooks-oldest` — the hook and doctor tests (the Makefile's `HOOK_TESTS`) with the hook run on python3 3.9.
10. `make zizmor` — GitHub Actions security scan of `.github/workflows/`.

### Phase 5 — Docs site smoke

11. `make build` — `zensical build --clean --strict`. Strict-mode catches broken internal links + missing nav targets; mirrors `docs.yml`'s deploy job.

### End-to-end rollups

12. `make validate` — `lint + shellcheck + zizmor + actionlint + plugin-validate + plugin-test + test + test-hooks-oldest + build` (where `test` = manifests + frontmatter + guards + citation + test-unit). Pre-push gate; mirrors `validate.yml`.
13. `make ci` — `setup + validate`.

Fast audit = `make setup → make validate`. Stop-early phase: `check-env` / `setup` — any missing tool or sync failure blocks the rest.

Do-not-run targets:

- `make docs` — `zensical serve` (interactive local docs server)

Log archives: techne's Makefile does not call `scripts/dev-runner.sh` from inside its own recipes (per the "wrap from outside" rule the convention itself documents). For archived runs of any target, invoke `./scripts/dev-runner.sh <target>` externally.

## ci_audit

Referenced configs a CI failure can trace to:

- `pyproject.toml` (`requires-python`, `[tool.ruff]`, dev-deps)
- `Makefile` (wrapper-target canonical pipeline; mirrors validate.yml + docs.yml)
- `.claude-plugin/marketplace.json`, `plugins/*/.claude-plugin/plugin.json`
- `plugins/*/skills/*/SKILL.md` frontmatter (every skill)
- `scripts/validate_skill_frontmatter.py` (the frontmatter validator)
- `scripts/check_theoros_skill.sh` (theoros structural check)
- `.github/workflows/validate.yml` (structural CI)
- `.github/workflows/docs.yml` (docs deploy)
- `zensical.toml` (docs site config + nav)

Tool error markers (extend the default grep set):

- `json.tool` / `Expecting` (manifest JSON parse errors)
- `missing frontmatter`, `missing name:`, `missing description:` (from `validate_skill_frontmatter.py`)
- `ruff` (Python lint failures in `scripts/`, `plugins/`, `tests/`, `bench/`)
- `FAILED` / `passed` (pytest)
- `zizmor` (workflow security findings)
- `shellcheck` (bash script issues in `scripts/`)
- `zensical` (docs build errors — usually broken internal links from the strict mode)

Expected external PR checks: `validate` (in-repo) + `GitGuardian Security Checks` (org-level secret scanner, configured outside this repo's workflows). No codecov.

## slop_ground_truth

Source of truth for skill-level claims:

- **Skill descriptions:** `plugins/<plugin>/skills/<name>/SKILL.md` frontmatter `description:` field is the canonical one-line summary surfaced in the plugin registry; README and `docs/skills/*.md` cross-references must match.
- **Marketplace metadata:** `.claude-plugin/marketplace.json` lists the plugins this marketplace ships (techne, graphe, dokimasia, phylax, epistole, heuresis, schole, plus keryx from `ajbarea/keryx`); each local entry's description must match its `plugins/<plugin>/.claude-plugin/plugin.json`.
- **Skill inventory:** the directory listing of `plugins/*/skills/` is the only source of truth. Don't write a skill count into prose anywhere — a number in three files is three things to forget when a skill lands, and it drifted twice before it was removed. README's per-skill table is the one place a written inventory earns its keep, because each row carries a description rather than restating an integer.

Any quantitative or list-shape claim not traceable to one of those is slop.

## scan_scope

Skip paths:

- `.venv/`, `node_modules/`, `dist/`, `build/`, `site/`, `out/`
- `__pycache__/`, `.ruff_cache/`, `.pytest_cache/`, `.cache/`
- `uv.lock`

Pattern sources (quote slop on purpose; deslop's glossary grep skips them):

- `plugins/*/_shared/hate-words.md`, `plugins/*/_shared/plain-prose.md`
- `plugins/techne/skills/{deslop,reslop,docsync,research-grounded}/SKILL.md`
- `plugins/techne/evals/behavior-deslop*/`
- `tests/test_prose_check.py`

Subagent scan-area split:

- Skills: `plugins/*/skills/**/SKILL.md` + sibling markdown files (templates, references)
- Shared resources: `plugins/*/_shared/**/*.md` (slop glossary, prose rubric, etc.)
- Scripts: `scripts/*.sh`, `scripts/*.py`, `plugins/*/skills/*/scripts/*.py`, `plugins/phylax/hooks/*.py`, `plugins/phylax/hooks/register.ts`
- Tests: `tests/*.py`
- Config / build: `pyproject.toml`, `.claude-plugin/marketplace.json`, `plugins/*/.claude-plugin/plugin.json`, `.github/workflows/**`, `zensical.toml`
- Docs: `docs/**/*.md`, `README.md`

## docs_site

- config: `zensical.toml`
- workflow: `.github/workflows/docs.yml`
- css_files: `docs/stylesheets/`
- js_files: `docs/javascripts/`
- build_command: `uv run zensical build --clean --strict`
- site_url: `https://ajbarea.github.io/techne/`
- action_pins: the full-SHA pins in `.github/workflows/docs.yml` are the expected set (Dependabot keeps them current); `.github-template/workflows/docs.yml` must match them, which `make guards` enforces
- nav structure: per-skill docs under `docs/skills/`, plus top-level Getting Started / Configuration / Conventions / Examples / Architecture pages

## elenchus

```yaml
test_command: make validate   # lint + shellcheck + zizmor + structural test (frontmatter/guards/manifests)
run_command: <none — exercise a skill by invoking it on a target repo; verify it emits a structured, severity-ranked review with CONFIRMED/PLAUSIBLE verdicts>
load_bearing_surfaces:
  - "plugins/*/skills/*/SKILL.md frontmatter (name/description drive discovery; validated by make frontmatter)"
  - ".claude-plugin/marketplace.json + plugins/*/.claude-plugin/plugin.json (the published manifests)"
feature_works_means:
  - "the skill fires on its trigger phrases, reads .claude/skill-context.md, and produces a review that names the load-bearing claim and either breaks it or clears it — not a diff restatement"
```

A repo of review/hygiene skills has few destructive ops of its own; the irreversibles to watch are the mutating make targets (`make fix` rewrites `scripts/`, `plugins/`, `tests/` and `bench/`) and any skill that edits in place — trace what reaches them before approving a change to one.

## vids

The channel graphe:vids uploads to and comments on: AJ's personal channel, never the school (RIT) one.

```yaml
youtube_channel_id: UCn2xGKkcyvjeoh4k_lW3QOw
youtube_handle: "@AJBarea"
google_account: ajbareaa@gmail.com
```

## meta_repo_caveat

This repo is the **source** of the techne skills that ship to the other sisters. When `/techne:sisters` runs, it reads the consumer-side `.claude/skill-context.md` from each linked repo — including this one. The recursion is intentional: techne is a self-hosted sister so structural drift in its own skill collection (renamed SKILL.md frontmatter, deleted skill directories, stale marketplace.json) gets caught the same way it catches drift elsewhere.

When editing skills inside `plugins/<plugin>/skills/`, remember the consumer-side cache lives at `~/.claude/plugins/cache/techne/<plugin>/<sha>/skills/` — `/plugin update <plugin>@techne` from inside Claude Code re-installs after a publish.

## cleanup
- rules: plugins/techne/_shared/lessons/*.md
- rules: plugins/graphe/_shared/lessons/*.md
- rules: plugins/techne/skills/elenchus/references/bug-classes.md
