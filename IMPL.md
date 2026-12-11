# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done:** rounds 9-28 (git log 5bedb85..82a6a6f): gh's option table, bash's environment as
gh gets it, compound lists, remote changes, clones, export marks; differentials against bash,
env and gh. Fail closed (Heph 12-10, 974215a), then rounds 29-30 (fin-304, 12-10):
`unresolved_forms` sorts each form by what it does. Shell-state forms (substitution, loop,
`&`, eval, source, `set -a`, unplaceable cd/export) keep the line from being read whole: a gh
write without -R refuses, GH_REPO does not count. Commands another process runs (wrappers,
`bash -c`, `uv run`, xargs) are read whole. A gh word never read as a command refuses in the
words of an "own" runner (`uv run gh`, `npx`, `su -c`, a git that may run one) or, beside a
"line" form (`$X` command word, `xargs -I`, parallel, a shell reading input or a written
script, `eval $..`), anywhere outside a checked command; matched word for word against the
commands check_gh read, never by count. The repo opt-out turns both off. Quoted text,
comments and `\` escapes are literals (`live_starts`). A row and a hand mutant per branch.

**Next:** round 31: fresh Opus reader + `/code-review medium` on 82a6a6f..HEAD, fix and verify
to clean, CI green, merge. Then the #386 PR (branch fix/mutation-pr-budget-386, worktree
mut-386): per-test budgets from the trace, no survivor confirm on PR runs; measured, then
reviewed and merged.

**Deferred (#306, safe side: refuses a valid command):** a remote on a host gh is not signed
in to, `if cd X; then gh ...; fi`, `gh api "$EP"`, a loop or function line with no literal
-R, `declare -x GH_REPO=...`, `-R "$(...)"`, `-R git@...`, a first-ranked remote gh drops, an
unknown word before -R, gh's own `co` alias, `uv run gh ... -R x` (an own runner), a gh word
beside a line form (`"$X" ls; git commit -m "fix gh"`), `$(echo gh)`-style rows in an
opted-out repo (the command word may be a cd). Not modelled (false pass): gh behind a runner
it does not know (`op run --`, `pnpm exec`, `poetry run`, `python3 -c`), spelled with quotes,
a backslash or a brace, a program that rewrites the remotes or the folder's repo before gh
runs (`ln -s`, a `.git` file, a script), `set -k`, an unquoted `$X/y` command word whose
value holds a blank, a `case` pattern's `)` inside a quoted `$(...)`, a gh whose command
word is a variable the line never sets.

**Verify:** `uv run pytest -q -n 4 tests/test_gh_target.py tests/test_git_guards.py`;
`make lint`; `uv run python scripts/gh_commands.py --check`; mutation in CI (`changed`).
