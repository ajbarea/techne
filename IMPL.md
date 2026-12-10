# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done:** rounds 9-15 (git log 5bedb85..29ba55d and on; each commit message lists its
fixes): gh's option table, bash's environment as gh gets it, unknown folders refuse, shaped
lines need a literal -R (`shape_names`), wrappers read as commands, scope in the module
docstring and docs. CI's `changed` shards are the full mutation check. #512: parse_gh_pr.
Rounds 16-18 (12-09, fourth Opus author; git log 772f38f..28646e0): remote or set-default
changes on the line refuse implicit-repo writes; substitutions placed where bash runs them;
parallel's command at any gh/shell word; a second fork refuses. Bench gate was real (+23%):
`typing`/NamedTuple cost 4.6 ms per import on 3.14, now TYPE_CHECKING = False, slotted
classes, gh's table and line shape loaded only when a write needs them, lazy regexes.

Round 19 (12-09 eve, fifth Opus author): ssh -G inside the hook's time left, once per alias;
gh --help width, `at` and help topics (gh_commands.py --check fails on a gap); compound lists
(`{ }`, function, case arm, if/loop) scope a `&` or pipe (split_subcommands `blocks`), with a
differential against bash for the folder each gh runs in; parallel runs git, --work-dir.

Round 21: unknown folder is a SOMEWHERE marker, not `cd $RUN_DIR`; backquote spans quote
operators; closers after esac or [[ ]]; array words are text. Array GH_REPO (`X[0]=`, `X=(..)`, `declare -a`, `unset 'X[0]'`) reads unknown;
wrapper short options grouped or attached; gh aliases on one line (`gh agent`); a colon-less
remote is a path; mismatched closers fail closed; BODY_*/COMPOUND_* derive from BLOCK_*.

**Next:** round 22 reader (resumed after the limit), round 23; CI `changed` mutation shards time
out at 60 min on this diff (747/4734 mutants ran): needs a fix outside this PR.
Before merge: `git checkout origin/main -- IMPL.md`.

**Deferred (#306, safe side: refuses a valid command):** a remote on a host gh is not signed in to (a GitLab mirror), any `source` but a plain venv
activate before an implicit-repo write, `if cd X; then gh ...; fi`, `gh api "$EP"` (quoting
is lost in tokenize), a loop or function line with any change and no literal -R,
`declare -x GH_REPO=...`, `-R "$(...)"`, `-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there), a top-level `{ }` with a cd, gh's own `co` alias, `parallel echo ::: gh`,
`bash -c "echo $(gh repo fork)"` (read twice), a gh subcommand in a variable set on the line (`S=create; gh pr $S -R x`). Not modelled (false pass): a gh behind a runner
(`uv run gh`, `npx`, `flock`, `chronic`), a gh spelled with quotes or a backslash (`g\h`: the fast path skips it), a git
alias or `$G` git for `remote add`, a `.git/config` written by hand, a `case` pattern's `)`
inside a quoted `$(...)`, an escaped `\$(` or backquote in a double-quoted `bash -c` text, a
substitution in an unquoted heredoc body; a gh
whose command word is a variable the line never sets (the hook's fast path skips a line
naming neither git nor gh).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
