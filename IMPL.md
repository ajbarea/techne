# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done:** rounds 9-14 (git log 5bedb85..29ba55d; each commit message lists its fixes):
gh's option table, bash's environment as gh gets it, unknown folders refuse, a loop,
function or case line with a change needs a literal -R (`shape_names`), eval/bash -c/trap/
find/xargs/parallel/coproc read as commands, scope written down in the module docstring
and docs (gh run from other text is not seen). Local mutation times out at 60 min: CI's
`changed` shards are the full check. parse_gh_pr's own parser: #512.
Round 15 (12-04 eve, third Opus author): the predecessor's uncommitted fixes (`gh repo
fork` a write, any trap text, every find -exec, parallel options/--wd, busybox/ash, `-oc`,
`declare -n`, `wait -p`, for/select set NAME) got tests; tokenize keeps a quoted or escaped
operator character a Word (`find -exec a \; -exec gh ...` was one command split in two, for
every phylax guard), with a bash differential test of the splitter.
Rounds 16-17 (12-09, fourth Opus author): the round-15 author's uncommitted fixes committed
(772f38f: a remote or set-default change on the line refuses its implicit-repo writes; gh
project link/unlink, gh issue develop). Bench gate (+23% git-status/gh-view, run
47428121112) was real: `typing` + NamedTuple (annotationlib) cost 4.6 ms per import on 3.14;
now TYPE_CHECKING = False and slotted classes, a test bars those imports. Local 3x30 runs,
git-status instructions vs main: base 1.39x, fix 1.11x (regex compiles, bigger module).

**Next:** push `HEAD:fix/phylax-fork-guard`, round 16 review (code-review medium + Opus
reader, judged against the scope in the module docstring), CI green (bench, changed
mutation shards), verify pass, merge. Before merge: `git checkout origin/main -- IMPL.md`.

**Deferred (#306, safe side: refuses a valid command):** any `source` but a plain venv
activate before an implicit-repo write, `if cd X; then gh ...; fi`, `gh api "$EP"` (quoting
is lost in tokenize), a loop or function line with any change and no literal -R,
`declare -x GH_REPO=...`, `-R "$(...)"`, `-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there), a top-level `{ }` with a cd, gh's own `co` alias, `parallel echo ::: gh`,
`bash -c "echo $(gh repo fork)"` (read twice). Not modelled (false pass): a gh behind a runner
(`uv run gh`, `npx`), a gh spelled with quotes or a backslash (`g\h`: the fast path skips it), a git
alias or `$G` git for `remote add`, a `.git/config` written by hand, a `case` pattern's `)`
inside a quoted `$(...)`, an escaped `\$(` or backquote in a double-quoted `bash -c` text, a
substitution in an unquoted heredoc body; a gh
whose command word is a variable the line never sets (the hook's fast path skips a line
naming neither git nor gh).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
