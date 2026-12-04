# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done:** rounds 9-10 (git log 5bedb85, 64f4672). Round 11 (12-04 pm, new Opus author): bench
past marker groups; skipped cd leaves alt folders; UNKNOWN_DIR refuses (unknown cd target,
`cd -`/popd after a maybe-skipped cd, source); case patterns; function-only `{ }`; eval
re-parsed; exec -c; `-f`; mapfile/getopts/let; ~90 survivor tests, 4 implicit_repo
equivalents. Round 12: a loop, function or case line with any cd or variable change needs a
literal -R (`shape_names`); case head at command start only; eval after `then` and wrappers;
activate exempt by content; dirstack restored after `( )`; last --org/--user; `export $(...)`;
CDPATH, `cd -P ..`; `gh api $OPTS`; HEAD/OPTIONS read; bare `gh repo delete NAME`. gh table
load 173 µs (kept). parse_gh_pr's own parser: #512. Local mutation times out at 60 min: CI's
`changed` shards are the full check. Round 13: the shape rule counts a change in a body for gh
in a body (any) or after it (bodies before only), checks every folder the cds reach (a clone of
one repo stays quiet); `{ }`/if/time count as bodies; cd reads its own HOME=/OLDPWD=/CDPATH=;
trap (not EXIT)/alias read as setting anything, with their own refusal; bash -c spliced as a
child shell; gh behind find/xargs/parallel/`$GH`/coproc checked; -R after an unknown word
read both ways (gone, or an option awaiting a value). Round 14: bash -c options read as bash
does (`-lc`, `-o pipefail -c`, `-c -e`); an unknown word in a value's place is that value;
cd unknown-test shared (shape_cd_target); read_shape only on lines naming gh; table-key test;
scope written down (module docstring, docs): gh run from other text is not seen. Round 14
reader: `function f {`, find -exec/-execdir and parallel commands spliced as child shells,
trap ERR/DEBUG/RETURN text as a function body (EXIT/INT/TERM quiet), `coproc NAME {`, -euo,
folders the line creates, OLDPWD/DIRSTACK, pushd -n, plain `for` variables before -R,
deduped cd targets (400-loop line stays fast).

**Next:** round 15 (code-review medium + Opus reader); fold in, push
`HEAD:fix/phylax-fork-guard`, CI green, verify pass, merge. Before merge: `git checkout
origin/main -- IMPL.md` so the squash keeps main's.

**Deferred (#306, safe side: refuses a valid command):** any `source` but a plain venv
activate before an implicit-repo write, `if cd X; then gh ...; fi`, `gh api "$EP"` (quoting
is lost in tokenize), a loop or function line with any change and no literal -R,
`declare -x GH_REPO=...`, `-R "$(...)"`, `-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there), a top-level `{ }` with a cd. Not modelled (false pass): a gh
whose command word is a variable the line never sets (the hook's fast path skips a line
naming neither git nor gh).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
