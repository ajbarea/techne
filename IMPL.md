# The paper search asks arXiv for words, not one exact phrase, #705

Branch `fix/arxiv-705`, one PR to techne.

- Done: `arxiv_search` joins the words with `AND`, drops the words arXiv does not index, takes plain words and quoted phrases only (nobody sends operators or field prefixes), names every word it left out, and sends one second request with any one word left out when the first finds nothing. Those papers are marked `relaxed` through to the judge and do not support a `do`. `pool.py` keeps the fullest copy of a paper and marks a paper source `suspect` when it found nothing while another did. A refused query no longer stops the others. Review rounds 1 and 2 are fixed.
- Next: review round 3, then merge. After that, run the recent ideas' paper searches again from the ideas repository (asked for in #705).
- Edit `plugins/techne/_shared/scholarly.py` only, then copy it to graphe and heuresis; `make guards` compares them.
- Verify: `uv run pytest tests/test_scholarly.py tests/test_heuresis_pool.py tests/test_heuresis_cli.py`, then `scholarly.py arxiv "federated poisoning benchmark"` prints papers.

## Branch `fix/small-1226`: #338 and #518, PR #704

- Done: catchup reports what each reviewer last said, whatever `reviewDecision` says, and what a full page or a refused query cut off. It gives facts, never a verdict that a PR is ready: a `ready_to_merge` field was wrong in three review rounds and is gone. schole's DUE and PASTDUE states are tested and documented, `state unknown` included.
- Next: a fresh review round, then merge. Verify: `uv run pytest tests/test_catchup_sweep.py tests/test_schole_d2l.py`.

## Cleanup work, carried over

#687, #693 and #699 are merged (#692, #694, #701), part of klepsydra#621. `--auto`, `--apply` and clean mode stay banned for everyone until the orchestrator says the ban is over, and until then the survey runs on real repos with `--no-fetch` only, from the installed copy (705b5ad7).

## Conditions for turning cleanup on

1. ✅ The head of an open pull request is saved like any other commit (#692).
2. ✅ The survey never prunes (#692).
3. 📋 #693 is closed (#694); the orchestrator has installed that version, compared its survey of the real repos with `survey-705b5ad7-1225.json`, and says so.

## Next, in this order

1. Tell the orchestrator at each merge, before slice 3: he installs it and compares the survey with `survey-705b5ad7-1225.json`.
2. Slice 3 starts on the version installed after #694 (the orchestrator's baseline is now `survey-705b5ad7-1225.json`). Some finished worktrees are kept on purpose: mark them with `git worktree lock --reason`, which techne holds already, and let the report show the reason. The orchestrator locked six on 12-25 (sphragis fa-pilots; klepsydra fleet-tidy, fleet-tidy-2, rev-tidy-1; techne hygiene-local-only, hygiene-nofetch), so those differ from that baseline: review, "locked". klepsydra: move the pin in `scripts/ci-gate-finished.sh` (now 538db60b), then slices 3 and 4 of klepsydra#621 and #1064. Their state is in klepsydra's IMPL.md and in the issue. The mutant there for "origin does not answer" names `origin_moved`, which is now `on_origin_now`.

## For the week of reports

First real run of `fleet tidy report`, 2026-12-25: 0 finished, 68 kept and named. Two questions, and the holds stay as they are until then: 39 worktrees detached at commits not in main, mostly old review copies; and merged worktrees held only by things like `_site/`, `src-tauri/gen/` or `.git-agy-brief.md`.

## Verify

- Tests and mutants of `hygiene.py` run only in a `bwrap` box where `/home`, `/mnt` and the network do not exist: a broken copy once ran the real cleanup from its own test and removed three worktrees. Recipe: `~/.local/state/fleet-orchestrator/sandbox-destructive-tests.md`.
- `~/.local/state/fleet-orchestrator/hygiene-box/` has the mutants (`nfmut.py`, `nfmut2.py`, and `nfmut3.py` to `nfmut10.py` for #692 and #693), `box.sh SRC BOX COMMAND` (copies a checkout into the sandbox, proves it, runs the command), `both_versions.py` (a pytest plugin that asks the released version the same on every planted repo) and `compare.py` (two `--json` surveys). pytest prints no closing line in this repo: read the exit code.
- Then `make lint`, and the `validate` check on the PR.

## Later

- A worktree that is locked and gone reads "locked, its .git does not lead to its own git directory": say it is gone, with slice 3's lock reason.
- The looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- A worktree folder whose name is not UTF-8 makes its whole repo unread.
- A repo that GitHub closed to this login reads as no answer, so `--auto` is silent about it.
- Every built docs site is held. A list written by the docs build would prove it.
