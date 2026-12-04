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

**Next:** round 10 (fresh code-review medium + Opus reader) on 5bedb85; changed-lines mutation
on git_checks.py (stale equivalent.toml hashes for changed functions); fix, verify pass, merge
on clean + green. Before merge: `git checkout origin/main -- IMPL.md` so the squash keeps main's.

**Deferred (#306, safe side: refuses a valid command):** `declare -x`, `-R "$(...)"`, item URL
after other args, `-R ''` with GH_REPO, `-R git@...` URL, a first-ranked remote gh drops.

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_body_gate.py`; `make lint`;
`uv run python scripts/gh_commands.py --check`; mutation in CI (`changed` shards).
