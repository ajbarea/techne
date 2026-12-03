# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch fix/phylax-fork-guard (techne#301, PR #304)

**Slice:** phylax `block_gh_implicit_repo`: refuse a gh write that names no repo when the
clone's remotes name more than one (gh would pick by remote order, set-default and hosts).

**Done:** guard + tests through review round 8 (ledger: `~/.local/state/elenchus/findings.jsonl`,
pr 304); squashed onto main 12-02; mutation/equivalent.toml header restored. Mutation pass
12-02: the 8 `Guards.names_repo` survivors of run 46995957267 settled: two killed by tests (-R or
GH_REPO before an unknown `$WORD`; a spaced word after an option no table lists), two removed
(`words` never has more than two words, so `words[:2]` became `words`), four recorded
equivalent (placeholder strings `"\0"`, `"_"`, `""`, and the hyphen strip before `isalpha`).

**Parked:** gh command table read from gh's own help (#306) on branch
`wip/306-gh-command-table`, out of scope here.

**Next:** CI green on the push; elenchus: `/code-review medium` + an Opus reader, rounds until
clean, one verify pass after the last fix; merge on clean + green.

**Verify:** `uv run pytest -q tests/test_gh_target.py tests/test_mutation.py`; `make lint`;
mutation in CI (`changed` shards).
