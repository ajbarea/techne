# The automatic cleanup keeps hand-written files in build folders (#682)

Branch `fix/build-output-682`, one PR to techne. Closes #682. Asked for by ajbarea/klepsydra#621, whose planted cases found it.

## Done

- `hygiene.py --auto` deleted a merged worktree with a hand-written `build/handmade.rs`: a folder's name alone made its files build output.
- `build_output.py` turns the question round: every file must be proven to be a tool's (layout, marker, installer's list, or a copy of a file in the default branch). No proof, an unreadable folder or
  no answer from git keeps the worktree, and the report names the file. Asked in the survey and again just before a removal.
- `out`, `build`, `htmlcov` and `mutants` have no proof but copies. On this PC `out/` holds experiment results.
- First review (Opus, hostile): 5 blocking and 6 should-fix, each with a file that `--auto` deleted. All fixed with a test each: packages are compared by the hash in RECORD, npm's by the time of
  their own `package.json`, archives by what is in them, LaTeX's by how they begin. A lone `.log` is no longer output. Edits hidden with `skip-worktree` hold, and
  running processes are listed again after the last look.
- Second review: 4 blocking, all where a time decided with room to spare (`install && edit`). No room after a run now: venv's scripts are compared with their templates, uv's must be older than
  `pyvenv.cfg`, npm's files older than its lockfile, a PDF or `.bbl` not later than its log. The rule for docs sites is gone: they are held. Everything but the look is asked again after it.
- Third review: 1 blocking. An `activate` edited in the same tick of the clock passed, so no time decides there now: uv's scripts are compared with those of an environment made on the spot (0.06 s).
  npm's files and package folders may not be moved in after the lockfile either. The slow look runs only when nothing else holds the worktree, and reads the environments last.
- Fourth review: nothing blocking. The docs name the kinds of file that pass without proof.
- Verify pass: 1 blocking, from the last fix. A `.bbl` needs both the checksum latexmk lists and the time of its log: latexmk lists a hand-corrected one too on its next run.
- Measured read-only on 187 real checkouts: 144 have build folders, 39 are held, 12 of those over results or documents in `out/`. 17 have an environment made by an older uv, whose scripts
  have changed since; `uv venv --clear` renews it. Built docs sites are held.
- Each of 88 guards broken on purpose turns a test red.

## Next

- Independent reviews until one is clean, CI, merge. The `clean_finished_work` option stays off until then, until the plugin is updated on both accounts, and until the planted case is kept live.
- Later: the looks of one run could outlast its deadline on a much larger roster (all of techne's checkouts take 115 s of 240 s).
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

`uv run pytest tests/test_build_output.py tests/test_sisters_hygiene.py -n 2`, then `make lint`.
