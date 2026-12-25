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
- Measured read-only on 186 real checkouts: 143 have build folders, 32 are held, 12 of those over results or documents in `out/`. No installed Python environment is held. The slowest look took 19 s.
- Each of 74 guards broken on purpose turns a test red.

## Next

- Independent reviews until one is clean, CI, merge. The `clean_finished_work` option stays off until then, until the plugin is updated on both accounts, and until the planted case is kept live.
- Later: every built docs site is held. A list written by the docs build would prove it.

## Verify

`uv run pytest tests/test_build_output.py tests/test_sisters_hygiene.py -n 2`, then `make lint`.
