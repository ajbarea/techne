# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch vids-tooling: Video 09's lessons into graphe:vids (#534)

Slice: every friction item from talks `videos/09-manager-rotation/friction-12-07.md` lands in
the skill (table in #534); rules a script can check are enforced in code.
- ✅ Rules: one take + check + retake (SKILL.md step 2, playwright.md 18); Insert a song at once
  (15); Replace trap (14); clip-relative times via `check_script.py --prompt`; trims/outfit.
- ✅ playwright.md 39-45 (window, song WAV pull, no require, menus in a frame, newest take,
  "Could not play media", screenshot roots) and 46-53 (YouTube Studio).
- ✅ Scripts: `transcript_gate.py` (golden on Video 09's real final-mix transcript, WER
  differential vs a recursive edit distance), `overlay.py` (glyph check, Shorts safe line,
  one lit word, no overlap; Video 09 port: 105/171 frames identical), `assemble.py` (bounded
  inputs, song N LU under measured dialogue, linear gain + limiter). 26 guard mutants killed.
- ✅ references/features.md (menu tour), references/overlay-spec.md; docs page, README, llms.
- ✅ Live: gate on the shipped final passes with `--alias heff=Heph`; it fails take s1-take1
  (because, because). Mix sweep: 18 LU under garbled 'Anthropic', 24 LU clean (default 24).
- ✅ #535 filed (browser-driving crons check the profile is free).
- ✅ PR #536. Review r1 (code-review medium): 10 findings fixed (source fps kept, song measured
  with --no-loudnorm, apostrophe key terms, spoken times verbatim, caption offset, entry-frame +
  horizontal reach, setup errors exit 2, shared segment matcher); 37 guard mutants killed.
- ✅ Opus reader r1: 4 Should-fix + minors fixed (canonical Key terms parser shared with the
  lint, song under a silent or audio-less video, all setup errors exit 2, unlink spares
  non-frames, 0-frame scenes refused, render-grid sampling, empty offset refused, samefile).
- ✅ Opus reader r3: Blocking (Long+Short scripts mixed in the gate) fixed structurally:
  segments keyed by their '## ' version, --version on the gate and --prompt; plus words-out
  guard (shared outpath.py), any pre-judge error exits 2, vertical band fit, near-miss Key
  terms lines flagged, unsaid key terms exit 2, casefold scene names, --band-fps > 0.
- ✅ Opus reader r4: 3 Should-fix fixed as one script grammar the lint enforces: Key terms only
  in the header (near-miss or stray lines refused, each term said by some line), owed per
  version/segment by one helper; numbers 1, 2, 3 per '## ' version, version named once, exact
  name wins; tokenizer shared by lint and gate; overlay shape errors and caption top checked.
- ✅ Opus reader r5: 1 Should-fix (the gate never ran the lint) fixed structurally: one
  check_script.checked() that --prompt and the gate both call, the gate exiting 2 before any
  transcription; minors: unheaded segments beside versions, casefold version names, header
  ends at a '## ', overlay spec shapes, 'ok' line names the WER allowed.
- ✅ verify pass: mergeable; its two Minor message fixes folded in with tests. Deferred: #537.
- 📋 CI green, merge; then talks vid-09.
- 📋 talks vid-09: check_script.py -> wrapper over this one; vids-reference §7 -> pointer;
  delivered.md; merge if CI green.
Verify: `uv run --with pytest --with pillow --with fonttools pytest tests/test_vids_*.py`
(ffmpeg on PATH); mutation script recipe in the PR.
