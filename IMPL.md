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

**Review:** code-review medium r1 to r3 and a verify pass fixed (see git log). Opus review 12-08
(6 Should-fix), each fixed with a test that fails before and a mutant per guard: the avatar menu
and comment author read as whole lines; the channel only from `## vids` (techne's added), .edu
refused; comment checks the video's channel id; PUBLIC needs `approved_sha256` of the file;
`new_channel` split from `allow_duplicate`; Names skips clause starts, acronyms, days, months and
reads quoted words; small.en replaces a run only on an exact hearing of its span.

**Next:** rebase on main once #552 merges, retarget, elenchus (code-review medium + a fresh Opus
reader) to a clean round plus a verify pass, merge; then talks #195. Live Studio run on the next
upload (the owner check reads `ytInitialPlayerResponse`, verified only on stand-in pages).

**Verify:** `uv run --with pillow --with fonttools --with numpy --with playwright==1.63.0 pytest
-q tests/test_vids_*.py tests/test_skill_context_sections.py`; `make test-hooks-oldest`; `make lint`.
