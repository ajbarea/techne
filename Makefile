##
## techne — Makefile
## Wraps the validate.yml pipeline behind the canonical target vocabulary
## that techne itself documents at docs/conventions.md.
##

.PHONY: help check-env setup manifests citation plugin-validate plugin-test test-hooks-oldest frontmatter fix lint shellcheck guards hook-digests test-unit test-changed test-sandboxed sandbox-warm actionlint zizmor test validate build ci clean docs evals evals-bash quality quality-trial quality-skills install-probe heuresis-gold freshness mod-types bench bench-compare
.DEFAULT_GOAL := help

check-env:              ## Verify required tools are on PATH
	@command -v uv >/dev/null || { echo "uv not on PATH (https://docs.astral.sh/uv/)"; exit 1; }

setup: check-env        ## Install dev dependencies (uv sync --locked)
	@uv sync --locked

manifests:              ## Verify plugin + marketplace manifest JSON (stdlib json.tool)
	@for f in .claude-plugin/marketplace.json plugins/*/.claude-plugin/plugin.json plugins/*/.plugin/plugin.json; do \
		uv run python -m json.tool "$$f" >/dev/null || { echo "FAIL: $$f" >&2; exit 1; }; \
	done

# The Claude Code build plugin-validate and plugin-test run through npx, so local runs and CI
# judge the same output. phylax's mod needs 2.1.288 or later.
export CLAUDE_CODE_VERSION := 2.1.301

plugin-validate:        ## claude plugin validate on each plugin + the marketplace (hooks, userConfig)
	@bash scripts/check_plugin_manifest.sh

export TYPESCRIPT_VERSION := 7.0.2

mod-types:              ## Regenerate scripts/mod-types for the pinned build (interactive session; tmux + your login)
	@bash scripts/refresh_mod_types.sh

plugin-test:            ## claude plugin test + strict tsc on each plugin that ships a hooks module
	@bash scripts/check_hooks_modules.sh

frontmatter:            ## Verify SKILL.md frontmatter + theoros structural checks
	@uv run python scripts/validate_skill_frontmatter.py
	@bash scripts/check_theoros_skill.sh

# Paths must match lint's, or fix cannot repair what lint rejects.
fix:                    ## Auto-fix ruff issues in scripts/ and skill-shipped Python
	@uv run ruff check --fix scripts/ plugins/ tests/ bench/
	@uv run ruff format scripts/ plugins/ tests/ bench/

# Covers scripts/ and any Python a skill ships. The catchup skill's sweep.py sat
# outside scripts/ and so went unlinted entirely until the paths were widened.
lint:                   ## ruff check + format check + ty on scripts/ and skill-shipped Python
	@uv run ruff check scripts/ plugins/ tests/ bench/
	@uv run ruff format --check scripts/ plugins/ tests/ bench/
	@uv run ty check scripts/ plugins/ tests/ bench/

shellcheck:             ## shellcheck on repo and skill-shipped shell scripts (shellcheck-py binary)
	@uv run shellcheck --severity=warning scripts/*.sh $(wildcard plugins/*/_shared/*.sh plugins/*/skills/*/scripts/*.sh plugins/*/hooks/*.sh plugins/*/bin/*)

# Skill names are derived from the directory listing, so a new skill is guarded
# the day it lands rather than when someone remembers to extend the pattern.
SKILL_NAMES := $(shell find plugins/*/skills -mindepth 1 -maxdepth 1 -type d -printf '%f|' 2>/dev/null | sed 's/|$$//')
# Excluded because they name the forbidden patterns in order to document them.
GUARD_SKIP := ':!Makefile' ':!ROADMAP.md' ':!.claude/skill-context.md'

# The SHA-256 of each phylax hook as this version ships it, which /phylax:setup compares with the
# installed ones. Files not yet in git count, so a new hook is not forgotten.
HOOK_DIGESTS := plugins/phylax/skills/setup/scripts/hooks.sha256
hook_digests = cd plugins/phylax/hooks && git ls-files --cached --others --exclude-standard | LC_ALL=C sort -u | while read -r f; do [ ! -f "$$f" ] || sha256sum "$$f" || exit 1; done

hook-digests:           ## Write phylax's hooks.sha256 again, after any change to one of its hooks
	@new="$$($(hook_digests))" && printf '%s\n' "$$new" >$(HOOK_DIGESTS)

# plugins/techne/_shared/ is the source for a file several plugins need; another plugin
# carries a copy, since a plugin installs alone and can't read a sibling's files.
guards:                 ## Stale-path + legacy-name + shared-copy + hook-digest + plugin-path + action-pin + private-name + cleanup guards
	@for f in plugins/*/_shared/*; do \
		src="plugins/techne/_shared/$${f##*/}"; \
		[ -f "$$src" ] && [ "$$f" != "$$src" ] || continue; \
		cmp -s "$$f" "$$src" || { echo "FAIL: $$f differs from $$src" >&2; exit 1; }; \
	done
	@new="$$($(hook_digests))" && [ "$$new" = "$$(cat $(HOOK_DIGESTS))" ] || { \
		echo "FAIL: $(HOOK_DIGESTS) does not match plugins/phylax/hooks; to update it, run: make hook-digests" >&2; exit 1; \
	}
	@bash scripts/check_plugin_refs.sh
	@if git grep -n --untracked -E '\.claude/skills/_shared' -- $(GUARD_SKIP); then \
		echo "FAIL: still references the old absolute _shared path" >&2; exit 1; \
	fi
	@if git grep -n --untracked -E '\baj-($(SKILL_NAMES))\b' -- $(GUARD_SKIP); then \
		echo "FAIL: still references aj-* names" >&2; exit 1; \
	fi
	@bash scripts/check_action_pins.sh
	@uv run python scripts/check_private_names.py
	@python3 plugins/techne/_shared/cleanup.py check --ci --no-dates .

# End-to-end cases need TeX Live (latex), the typst wheel (pdf), Playwright's Chromium (web
# slides), poppler (PDF read-back) and PowerPoint or LibreOffice (the editable .pptx render
# comparison). Where one is absent, TECHNE_NO_TEX / TECHNE_NO_TYPST / TECHNE_NO_BROWSER /
# TECHNE_NO_POPPLER / TECHNE_NO_OFFICE declares the opt-out; without the declaration the suite
# fails rather than skipping them unnoticed. The wheels are pulled per-run at the pins the skills use, rather than held as
# dev dependencies.
TEST_WITH := --with 'typst>=0.15,<0.16' --with playwright==1.63.0 --with axe-playwright-python==0.1.8 --with pillow --with python-pptx==1.0.2 --with colorspacious==1.1.2 --with numpy --with fonttools
# The suite runs across pytest-xdist workers, one per CPU the process may use: nproc, with the
# OpenMP limits it honours cleared, or xdist's auto where nproc is missing. PYTEST_WORKERS=N sets
# the count, PYTEST_WORKERS=0 runs one process. worksteal rebalances the uneven browser and
# subprocess cases. Cases marked serial hold a tight wall-clock bound, so they run alone after,
# even when the parallel pass fails.
# $(call pytest_passes,COMMAND,PATHS): the parallel pass, then the serial one (exit 5, nothing
# marked serial in PATHS, passes); fails when either failed. Exit 2 (interrupted, or uv's usage or
# install error the serial pass would repeat) skips the serial pass.
XDIST_WORKERS = $(or $(strip $(PYTEST_WORKERS)),$(shell env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc 2>/dev/null),auto)
# PYTEST_JUNIT_DIR and PYTEST_ARGS pass flags on pytest's command line only (never PYTEST_ADDOPTS,
# which scripts/mutation.py's child pytest runs would inherit).
PYTEST_JUNIT_DIR ?=
PYTEST_ARGS ?=
pytest_passes = p=0; \
	$(if $(strip $(PYTEST_JUNIT_DIR)),mkdir -p $(PYTEST_JUNIT_DIR) && )$(1) -n $(XDIST_WORKERS) --dist worksteal -m "not serial" $(if $(strip $(PYTEST_JUNIT_DIR)),--junitxml=$(PYTEST_JUNIT_DIR)/parallel.xml) $(PYTEST_ARGS) $(2) || p=$$?; \
	[ $$p -eq 2 ] && { echo "parallel pass stopped (exit 2): serial pass skipped" >&2; exit 2; }; \
	$(1) -m serial $(if $(strip $(PYTEST_JUNIT_DIR)),--junitxml=$(PYTEST_JUNIT_DIR)/serial.xml) $(PYTEST_ARGS) $(2); s=$$?; [ $$s -eq 5 ] && s=0; \
	[ $$s -eq 0 ] || echo "serial pass failed (exit $$s)" >&2; \
	[ $$p -eq 0 ] && exit $$s; echo "parallel pass failed (exit $$p)" >&2; exit $$p
# The test files to run, all of them when empty. Only make's command line can set it, as
# scripts/changed_tests.py does: one left in the environment would cut a full run short.
TEST_FILES :=
test-unit:              ## pytest over skill-shipped Python
	@$(call pytest_passes,uv run $(TEST_WITH) pytest,$(TEST_FILES))

PART :=
test-changed:           ## Only the tests of the files changed against origin/main, within 240 s
	@uv run python scripts/changed_tests.py $(if $(strip $(PART)),--part $(PART))

# test-unit inside Anthropic's sandbox-runtime (srt, pinned in scripts/srt), settings template in
# scripts/sandbox-test.json, logic in scripts/sandbox-test.sh. Inside: no network; writes only to the
# repo (minus .venv and the Claude config that loads code) and $(SANDBOX_TMP); reads of credentials,
# /tmp, /run/user, /run/WSL, /run/dbus, /mnt and ~/.claude-science denied except $(SANDBOX_TMP);
# a cleaned environment with no tokens; a uv cache and venv of its own. It still reads the rest of
# $$HOME, and Unix sockets stay open because tmux and Chromium need them.
SANDBOX_TMP := /tmp/techne-test-$(shell id -u)
test-sandboxed:         ## test-unit with no network, no credential reads and a cleaned environment (Linux only)
	@bash scripts/sandbox-test.sh $(SANDBOX_TMP)

sandbox-warm:
	@uv run $(TEST_WITH) python -c '' # fetch the wheels while the network is open

# The hooks and the setup doctors run on the user's system python3, not the project venv.
# 3.9 is macOS's.
HOOKS_OLDEST_PYTHON := 3.9
HOOK_TESTS := tests/test_git_guards.py tests/test_engine_guard.py tests/test_command_shapes.py tests/test_command_shapes_golden.py tests/test_phylax_conformance.py tests/test_secret_guard.py tests/test_body_gate.py tests/test_hook_skips.py tests/test_piped_gate.py tests/test_model_guard.py tests/test_email_greeting.py tests/test_sent_drafts.py tests/test_elenchus_ledger.py tests/test_seele.py tests/test_budget.py tests/test_phylax_options.py tests/test_phylax_probes.py tests/test_phylax_reach.py tests/test_board_hook.py tests/test_repo_kind.py tests/test_repo_meta.py tests/test_resume_brief.py tests/test_sisters_hygiene_hook.py tests/test_stale_restart.py tests/test_plugin_keys.py tests/test_plugin_key_manifests.py tests/test_vids_plain_python.py tests/test_applog.py $(wildcard tests/test_*doctor*.py)

test-hooks-oldest:      ## Hook and doctor tests with the code under test run on the oldest python3
	@py="$$(uv python find --no-project $(HOOKS_OLDEST_PYTHON) 2>/dev/null || { uv python install -q $(HOOKS_OLDEST_PYTHON) && uv python find --no-project $(HOOKS_OLDEST_PYTHON); })"; \
	[ -n "$$py" ] || { echo "FAIL: no Python $(HOOKS_OLDEST_PYTHON) from uv" >&2; exit 1; }; \
	export TECHNE_GUARD_PYTHON="$$py"; $(call pytest_passes,uv run --with numpy pytest,$(HOOK_TESTS))

actionlint:             ## actionlint GHA workflow validator (.github/workflows/), pinned in uv.lock
	@uv run actionlint

zizmor:                 ## zizmor GHA security scan (.github/workflows/)
	@uv run zizmor .github/workflows/

# cffconvert pins jsonschema<4, which the dev group cannot hold, so it runs in its own env.
citation:               ## Validate CITATION.cff against the CFF schema (cffconvert)
	@uv run --no-project --quiet --with cffconvert==2.0.0 cffconvert --validate -i CITATION.cff

test: manifests frontmatter guards citation test-unit  ## Structural checks + pytest

# `build` belongs here: a dependency bump can leave lint and tests green and
# still abort the site build, and docs.yml only runs on push to main, so
# nothing else would catch it before it landed.
validate: lint shellcheck zizmor actionlint plugin-validate plugin-test test test-hooks-oldest build  ## Fast pre-push gate

# Whole-command timing of each hook beside the python3 floor (bench/README.md). It times this
# machine, so run nothing else heavy meanwhile. BENCH_OUT and BENCH_LABEL name the summary; a
# HYPERFINE already set (a hyperfine 2 the installer has no build for) skips the install.
BENCH_OUT ?= bench/results/latest.json
BENCH_LABEL ?= local
BENCH_BASELINE ?= bench/baseline-ci.json
bench:                  ## hyperfine over each hook and the python3 floor; writes $(BENCH_OUT)
	@hf="$${HYPERFINE:-$$(bash scripts/install_hyperfine.sh)}" && HYPERFINE="$$hf" uv run python bench/run.py --out $(BENCH_OUT) --label $(BENCH_LABEL)

bench-compare:          ## Fail when a hook's ratio to the floor in $(BENCH_OUT) grew past $(BENCH_BASELINE)'s
	@uv run python bench/compare.py $(BENCH_BASELINE) $(BENCH_OUT)

build:                  ## Build docs site (strict; mirrors docs.yml deploy)
	@uv run python -m zensical build --clean --strict

ci: setup validate      ## Mirror CI end-to-end (validate.yml, which includes the docs build)

# Routing evals run real Claude sessions on your own login: they draw on your plan's usage,
# or bill your API key if you use one, so they stay out of validate. Every routing case
# loads every sibling plugin's skills plus stand-ins for the general document skills, so a
# collision shows up as a failed case.
# Behavior cases build a fixture repo with a scaffold script and grade what the skill produced.
EVAL_PLUGINS := $(patsubst %/evals,%,$(wildcard plugins/*/evals))

evals:                  ## Routing + behavior evals (claude plugin eval; runs on your credential)
	@bash scripts/eval-plugin.sh
	@failed=""; for p in $(EVAL_PLUGINS); do \
		(cd "$$p" && claude plugin eval . --tag routing --ablation none --trust-plugin \
			--no-publish -j 2 --threshold 0.9) || failed="$$failed $$p"; \
	done; \
	[ -z "$$failed" ] || { echo "FAIL: routing evals below threshold in:$$failed" >&2; exit 1; }
	@for p in techne graphe; do (cd plugins/$$p && claude plugin eval . --tag behavior \
		--ablation none --trust-plugin --no-publish -j 2 --threshold 0.9 --scaffold) || exit 1; done

# The budget-mode quality trial (quality/PREREGISTRATION.md): the task replays and the skill
# suites run on your login and draw on your plan's usage, so they stay out of validate.
# MODE=normal|budget, REPEATS per task, PHASE=baseline|pilot|confirmatory, and QUALITY_OUT
# names the results folder (required: a stopped set resumes by rerunning the same command);
# SUITE_MODEL is the model the skill suites run on (the judge is always Opus).
MODE ?= normal
REPEATS ?= $(if $(filter pilot,$(PHASE)),1,3)
SUITE_MODEL ?= claude-opus-5-5
QUALITY_JUDGE := claude-opus-5-5
quality:                ## Budget-trial task replays in MODE, then the analysis (uses your plan)
	@test -n "$(QUALITY_OUT)" && test -n "$(PHASE)" || { \
		echo "set QUALITY_OUT=quality/results/<name> and PHASE=baseline|pilot|confirmatory" >&2; \
		exit 2; }
	@uv run python quality/run.py --mode $(MODE) --repeats $(REPEATS) --phase $(PHASE) \
		--out $(QUALITY_OUT)
	@if [ "$(PHASE)" = baseline ]; then \
		uv run python quality/run.py --judge $(QUALITY_OUT) && \
		uv run python quality/analyze.py $(QUALITY_OUT) --out $(QUALITY_OUT)/report.md; \
	else echo "both modes' $(PHASE) folders are judged together: make quality-trial DIRS=..."; fi

# A pilot or confirmatory comparison: one judge pass over both modes' folders (the normal runs
# judged again, so a baseline folder's own report.md is superseded by this one), then the
# analysis. DIRS lists the folders, normal and budget.
quality-trial:          ## Judge both modes' folders in one pass, then analyze (PHASE=pilot|confirmatory)
	@test -n "$(DIRS)" && test -n "$(PHASE)" || { echo "set DIRS and PHASE" >&2; exit 2; }
	@uv run python quality/run.py --judge $(DIRS) --rejudge
	@uv run python quality/analyze.py $(DIRS) $(if $(filter pilot,$(PHASE)),--pilot) \
		--out $(firstword $(DIRS))/report.md

quality-skills:         ## Skill quality suites on SUITE_MODEL, judged by Opus (uses your plan)
	@bash scripts/eval-plugin.sh >/dev/null
	@cd plugins/techne && claude plugin eval . --tag quality-elenchus --ablation none \
		--trust-plugin --no-publish -j 2 --scaffold --model $(SUITE_MODEL) \
		--judge-model $(QUALITY_JUDGE) --threshold 0 \
		--allow-tools 'Bash(git *)' 'Bash(python3 *)' 'Bash(bash *)' \
		--json ../../quality/results/skills-$(SUITE_MODEL)-techne.json
	@cd plugins/graphe && claude plugin eval . --tag quality-writing --ablation none \
		--trust-plugin --no-publish -j 2 --scaffold --model $(SUITE_MODEL) \
		--judge-model $(QUALITY_JUDGE) --threshold 0 --allow-tools Write Edit \
		--json ../../quality/results/skills-$(SUITE_MODEL)-graphe.json
	@for p in epistole schole; do (cd plugins/$$p && claude plugin eval . --tag quality-read \
		--ablation none --trust-plugin --no-publish -j 2 --scaffold --model $(SUITE_MODEL) \
		--judge-model $(QUALITY_JUDGE) --threshold 0 \
		--json ../../quality/results/skills-$(SUITE_MODEL)-$$p.json) || exit 1; done

# The weekly freshness check (.github/workflows/freshness.yml), run here on your own login with
# the same read-only tools, whatever your default permission mode. It prints the issue.
FRESHNESS_TOOLS := Read,Glob,Grep,WebFetch(domain:github.com),WebFetch(domain:raw.githubusercontent.com),WebFetch(domain:code.claude.com),WebFetch(domain:agentskills.io),Bash(gh issue list:*),Bash(gh issue view:*)
freshness:              ## Check upstream Claude Code + skills changes against techne (your credential)
	@claude -p "Follow the instructions in .github/freshness.md for the repository ajbarea/techne. In step 4, print the title, summary and body as your final reply." \
		--permission-mode dontAsk --tools "Read,Glob,Grep,WebFetch,Bash" \
		--allowedTools "$(FRESHNESS_TOOLS)" --disallowedTools "Write,Edit,WebSearch,Read(//proc/**),Read(./.git/**)"

install-probe:          ## Install the marketplace from GitHub in Claude Code, Codex and Copilot CLI in a clean container
	@bash scripts/install-probe.sh

# Cases that need Bash inside the run, including any skill whose context block runs a shell
# command when it loads (a case's own allowed_tools cannot grant that; --allow-tools can). The
# eval sandbox refuses to grant Bash while ~/.docker holds
# a symlink below its root; Docker Desktop's WSL integration links ~/.docker/contexts to Windows.
# Only that `contexts` entry blocks it (features.json and the cli-plugins links do not). WSL uses the
# default context, so a plain copy of that folder in place of the link is enough.
evals-bash:             ## Behavior evals that grant Bash (needs a symlink-free ~/.docker)
	@cd plugins/techne && claude plugin eval . --tag behavior-bash --ablation none \
		--trust-plugin --no-publish -j 2 --threshold 0.9 --scaffold \
		--allow-tools Write 'Bash(git *)' 'Bash(bash *)' 'Bash(echo *)' 'Bash(cat *)'

# The heuresis gold set runs real triages on your own login, so it draws on your plan's usage and
# stays out of validate. GOLD_ARGS passes runner flags, e.g. GOLD_ARGS="--runs 1 --case 'claude-*'".
# The sessions load this checkout's plugin (a later --plugin-dir in GOLD_ARGS overrides it).
# GUARD names your real ideas repository; the runner stops if any run changes it.
GUARD ?=
heuresis-gold:          ## Run the heuresis gold set (real triages; uses your plan; GUARD=<your ideas repository>)
	@test -n "$(GUARD)" || { echo "set GUARD=<your ideas repository> (the runner stops if a run changes it)"; exit 2; }
	@uv run python scripts/heuresis_gold.py run --guard-repo "$(GUARD)" --plugin-dir "$(CURDIR)/plugins/heuresis" $(GOLD_ARGS)

clean:                  ## Remove ruff + build caches
	@rm -rf .ruff_cache .pytest_cache site/

# Interactive — marked do_not_run in .claude/skill-context.md
docs:                   ## Serve docs site locally (do-not-run)
	@uv run python -m zensical serve

help:                   ## Show this help
	@grep -hE '^[a-zA-Z][a-zA-Z0-9_-]*:.*?##' $(MAKEFILE_LIST) \
		| sort \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'
