# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch vids-upload-names (stacked on #552), 12-08

**Slice:** graphe:vids upload step and the Video 09 v3 friction. `studio_upload.py` writes each
YouTube Studio step (check, upload, comment) for the Playwright MCP's `browser_run_code`
(`filename`), with the channel handle checked after every navigation and refused on a mismatch;
the channel comes from `## vids` in skill-context.md. check_script.py's `Names:` and `Known names:`
lines: every capitalised spoken name is listed, and each coined one is explained in the YouTube
description or an overlay. transcript_gate.py re-hears a failing span with small.en. #537: band.json
carries a band's fps and corner to assemble.py; a crumbling meter's reach counts in the safe-line
check; alimiter's latency option (FFmpeg 5.1) is used only where ffmpeg has it.

**Done:** code, tests, mutants for every new guard; live: transcript_gate on Video 09's real
cut.mkv fails base.en on 'Anthropic' and passes once small.en re-hears the span. Not live: the
Studio steps ran only against stand-in pages (tests/fixtures/vids/studio_harness.js).

**Review:** code-review medium r1 (10 findings: the recheck could erase an invented line or
accept a dropped repeat, Key terms declared names, Keywords: flagged, an empty Shorts list read
as no copies, a comment rerun could post twice) and r2 (shared word across two runs, extra-word
counts, allow_duplicate on check, a title heading read as a YouTube section), each fixed with a
test and a mutant; r3 (segment headings, the Short's link read from the list, a sibling handle,
"Name's" prose) and a verify pass (the link read from whichever dialog says published, Unicode
and dotted handles, a dash before a quote) fixed the same way. Friction lines 553 and 555 deleted.

**Next:** Heph reviews #552 then this PR (base vids-v3-recut until #552 merges, then rebase on
main); a live run of the three Studio steps on the next upload.

**Verify:** `uv run --with pillow --with fonttools --with numpy --with playwright==1.63.0 pytest
-q tests/test_vids_*.py tests/test_skill_context_sections.py`; `make test-hooks-oldest`; `make lint`.
