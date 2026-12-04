# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301 + #306 table, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one. Per-command facts come from `hooks/gh_commands.json`
(`scripts/gh_commands.py` reads gh's own help); every decision goes through `pflag_options`.

**Done (12-04, 5bedb85):** rebased on main; #306 WIP folded in; round 9 (code-review medium +
Opus reader) fixed: ✅ GH_REPO for a variable/alias subcommand, ✅ `repo edit -h`, ✅ skill publish
DIR, ✅ api advice GH_REPO=, ✅ api endpoint/method in a variable, ✅ -F placeholders + GraphQL
reads, ✅ raw-argv help/--org/--list, ✅ GIT_DIR/GIT_* to the remote read, ✅ ssh -G advice,
✅ quoted `$` body before -R, ✅ pipeline/&/&&/|| exports, export -n, env -u/-i/-, sudo,
doubtful variables, ✅ implicit_repo cached per folder.

Round 10 code-review medium (64f4672): ✅ unset drops the variable, ✅ if/while/case bodies,
mixed export, declare -x, read, printf -v, source/eval read as unknown, ✅ empty -R defers to
GH_REPO, ✅ first argument from the pflag pass, ✅ gh parse only while the guard is on, ✅ table
check compares content, not version. Rebased on be7212a (main had conflicted: no CI ran).

Round 11 (12-04 pm, new Opus author): ✅ bench past marker groups, ✅ cd bash may skip (alt
folders), ✅ a folder it cannot know (UNKNOWN_DIR: unknown cd target, `cd -`/popd after a
maybe-skipped cd, a sourced file) refuses, ✅ case patterns, function-only `{ }` depth, literal
eval re-parsed, exec -c, `-f`, mapfile/getopts/let, secret/variable --org needs a value, ✅
wrappers parsed once, ✅ ~90 survivor tests + 4 implicit_repo equivalents. parse_gh_pr's own
parser: #512. Local mutation (driver limiting `changed_functions`) times out at 60 min: CI's
`changed` shards are the full check.

**Next:** round 12 (code-review medium + Opus reader) running on 02c5662; fold in, push
`HEAD:fix/phylax-fork-guard`, CI green, verify pass, merge. Before merge: `git checkout
origin/main -- IMPL.md` so the squash keeps main's.

**Deferred (#306, safe side: refuses a valid command):** any `source` but a venv activate
before an implicit-repo write, `if cd X; then gh ...; fi`, `declare -x GH_REPO=...`, `-R "$(...)"`,
`-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
