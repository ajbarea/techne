# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done:** rounds 9-28 (git log 5bedb85..82a6a6f; each commit message lists its fixes):
gh's option table, bash's environment as gh gets it, compound lists, remote changes, clones,
export marks; parsers checked by differentials against bash ($'...', braces), env (-S) and
gh (remote URLs). Bench gate +23% fixed (no typing import; lazy table and regexes).

Fail closed (Heph 12-10): unresolved_form names the first shell form a line holds that the
model does not read whole; a gh write with no literal -R on such a line refuses with one fix
(`-R OWNER/REPO`), GH_REPO does not count there, and a gh word never checked refuses too.
Tests: UNRESOLVED_LINES (one row per refused form) and a resolved-lines pass table.

**Next:** one fresh Opus reader round against the fail-closed rule, fix and verify to clean;
then a separate PR for #386 (mutation shards under 60 min); merge both on green.

**Deferred (#306, safe side: refuses a valid command):** a remote on a host gh is not signed in to (a GitLab mirror), any `source` but a plain venv
activate before an implicit-repo write, `if cd X; then gh ...; fi`, `gh api "$EP"` (quoting
is lost in tokenize), a loop or function line with any change and no literal -R,
`declare -x GH_REPO=...`, `-R "$(...)"`, `-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there), a top-level `{ }` with a cd, gh's own `co` alias, `parallel echo ::: gh`,
`bash -c "echo $(gh repo fork)"` (read twice), a gh subcommand in a variable set on the line (`S=create; gh pr $S -R x`). Not modelled (false pass): an unquoted `$X/y` command word whose value holds a blank, `set -k` (a GH_REPO= after the words), an unquoted `$VAR` joined to a quoted blank (`$OPTS" "`), a gh behind a runner
(`uv run gh`, `npx`, `flock`, `chronic`), a gh spelled with quotes, a backslash or a brace (`g\h`, `{g,}h`: the fast path skips it), a git
alias or `$G` git for `remote add`, a `.git/config` written by hand, a `case` pattern's `)`
inside a quoted `$(...)`, an escaped `\$(` or backquote in a double-quoted `bash -c` text, a
substitution in an unquoted heredoc body; a gh
whose command word is a variable the line never sets (the hook's fast path skips a line
naming neither git nor gh).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
