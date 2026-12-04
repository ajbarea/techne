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

Round 11 (12-04 pm, new Opus author): ✅ bench reads commands past the marker groups, ✅ a cd
bash may skip (after `||`, a broken `&&` list, an if/`{ }` body) leaves gh checked in the old
folder too (`alt_cwds`), ✅ `( )` restores the and-list's cd state, ✅ ~60 tests for the CI
survivors (run 47331731492). Local targeted mutation: `scripts/mutation.py` via a driver that
limits `changed_functions` to the survivor functions; equivalents go to mutation/equivalent.toml.

**Next:** finish survivors (local run), fold in round-11 code-review medium + Opus reader, push
`HEAD:fix/phylax-fork-guard`, CI green, verify pass, merge. Before merge: `git checkout
origin/main -- IMPL.md` so the squash keeps main's.

**Deferred (#306, safe side: refuses a valid command):** `declare -x GH_REPO=...`, `-R "$(...)"`,
`-R git@...` URL, a first-ranked remote gh drops, an unquoted unknown word before -R (it may
vanish, so reading stops there).

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
