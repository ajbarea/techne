# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch vids-upload-names (stacked on #552), 12-08

**Slice:** graphe:vids upload step and the Video 09 v3 friction. `studio_upload.py` writes each
YouTube Studio step (check, upload, comment) for the Playwright MCP's `browser_run_code_unsafe`
(`filename`), with the channel handle checked after every navigation and refused on a mismatch;
the channel comes from `## vids` in skill-context.md. check_script.py's `Names:` and `Known names:`
lines: every capitalised spoken name is listed, and each coined one is explained in the YouTube
description or an overlay. transcript_gate.py re-hears a failing span with small.en. #537: band.json
carries a band's fps and corner to assemble.py; a crumbling meter's reach counts in the safe-line
check; alimiter's latency option (FFmpeg 5.1) is used only where ffmpeg has it.

**Done:** code, tests, mutants for every new guard; live: transcript_gate on Video 09's real
cut.mkv fails base.en on 'Anthropic' and passes once small.en re-hears the span. Not live: the
Studio steps ran only against stand-in pages (tests/fixtures/vids/studio_harness.js).

**Review:** code-review medium r1 to r3 and a verify pass (see git log). Opus review 12-08: 6
Should-fix fixed. Elenchus loop (code-review medium + fresh Opus readers), every finding fixed
with a test and a mutant: r1 Names gates only the upload, frozen PUBLIC copy, paged list; r2
Short-only, --out guard; r3 post-publish errors say "do not upload again", outpath; r4 one
protected list for every step, the script as the one source; r5 Description field only, empty
description refused; r6 frozen names from the resolved video; r7 one version resolver for the
lint, the gate and the upload, Names checked per cut (overlays and section of the cut uploaded);
r8 '## YouTube (cut)' headings through the same resolver, each cut owes only the names it says;
r9 says() reads "Heph's" as Heph, one section parser refuses repeated fields and '###' blocks;
r10 one forms() rule for names, unindented lines under a field refused; r11 a heading names a cut
in any form (says()), bare links under a field refused, plain zip for python 3.9.

**Next:** merged by squash auto-merge once CI passed; a live run of the three Studio steps on
the next upload (the selectors and the `ytInitialPlayerResponse` owner check are verified only on
stand-in pages, the owner field once on the public Video 09 page). Deferred: a name said only at a
clause start gets no Names check.

**Verify:** `uv run --with pillow --with fonttools --with numpy --with playwright==1.63.0 pytest
-q tests/test_vids_*.py tests/test_skill_context_sections.py`; `make test-hooks-oldest`; `make lint`.
