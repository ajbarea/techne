# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## MSR desk rejection -> graphe gates (12-03/04, #494, PR #495)

**Done:** graphe:latex `cohesion` (REVIEW sections, WARN `list-profile` against 15 accepted MSR
papers, INFO `no-sections`; one parser for drafts, macros and the LaTeXML calibration) and
`lessons` (BLOCK a harvested judgment with no `Lesson:`; REVIEW a possible one or a `pending`);
plain-prose "Paragraphs and sections"; 3 lessons. Review: 6 rounds + 2 verify passes, findings in
the elenchus ledger; mutation 293 survivors -> 0 (7 equivalents). claude-prefs#63 merged.
**Next:** after #495 merges, push papers `test/cohesion-section6` (ae12ab5: Section VI fixture,
rewrite, VENUE.md Lesson lines) and merge it. Open: #498 (judgment wordings outside the word
list), #264 (slop-rate gate, venue checklist).
**Verify:** `uv run pytest -q tests/test_cohesion_check.py tests/test_lesson_link.py tests/test_latex_gates.py`.

## Backlog burn-down (12-03): klepsydra + techne, resume state

**Brief:** `~/.local/state/fleet-orchestrator/task-backlog-1203.src`. Then klepsydra#715 (Athena).

**Closed with evidence (11):** klepsydra #490 #578 (dup #266), #30 #162 #227 (superseded);
techne #277 #316 #449 (done), #373 (dup #329), #434 (dup #306), #470 (dup #236).
**Kept open (lead wrong or partial):** klepsydra #150, #237, #349 (open PR #514 links it).
**Idea bucket, no `idea` label in either repo, left open:** klepsydra #157 #163 #272 #419 #435
#436 #452 #584 #657 #691; techne #228 #254 #320 #321 #362 #364 #365 #471.

**Fixed via PR:** merged techne#490 (fa6cc4a, closes #208). Open:

| PR | Closes | Review | Next |
|---|---|---|---|
| techne#489 (`bl-dokimasia`) | #118 | final verify clean; brace pin + main merged (b8a48ca) | CI `validate`, merge |
| klepsydra#716 (`bl-stage`) | #576 | r3 Blocking (SIGPIPE in a piped check) fixed structurally in b7f3cfe | r4 reader running; CI; merge |
| klepsydra `bl-retire` (no PR yet) | #715 | shard green; mutants running | PR (body drafted), reader |

**Open notes:** #490's reader found two more git calls that pass the caller's `GIT_*`
(`catchup/scripts/sweep.py:174`, `dokimasia.py:249`): a repo-wide test that every git
subprocess strips repo overrides would guard the class (unmirrored-parallel-guard, 4th time).
A reviewer asked to `rm` `bl-dokimasia/*`; refused. Reviewers reproduce in /tmp only.

**Verify:** `uv run pytest -q tests/test_dokimasia.py`; `make lint`; `gh pr checks 489`.
