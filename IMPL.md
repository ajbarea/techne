# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/sister-path-468, 12-21

**Slice:** a sister may live outside `workspace_root` (`path`) or in an org (`repo = "owner/name"`),
closes #468. `techne_config.checkout` and `slug` are the one place a folder and slug come from;
`checkout_refusal` keeps clean mode off any checkout that is missing, not the main checkout, inside
another sister's, or of another origin. `hygiene.py --env` emits `sister_path`/`sister_slug`;
catchup and the read-only sisters scripts look one entry up alone (`entry_named`). Duplicate names
are refused. klepsydra's ci_watch half is branch feat/ci-watch-sister-repo.

**Review:** rounds 1 to 5 fixed (classes in the elenchus ledger); round 6 clean bar one Should-fix, fixed; round 7 verifies.
Deferred: heuresis reads names only (#630); ~0.16 s of git calls per hook run.

**Next:** verify pass, push, PR (`Closes #468`, engine:opus), merge on green; then add hestia
(`path = "~/hestia"`) and `repo = "ldqis/ldqis"` to ~/.claude/techne.toml, run the sweep
read-only on hestia, confirm ci_watch lists it. Never prune hestia.

**Verify:** `uv run pytest -q tests/test_sister_location.py tests/test_sisters_hygiene.py
tests/test_catchup_sweep.py tests/test_techne_config.py`; `make lint`.
