# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch vids-v3-recut (issue #549, PR #552), 12-08

**Slice:** graphe:vids `cut.py` joins takes into one cut (trim on the cut's frames, a fixed or
eased punch-in, 10 ms audio fades) and reports each join's tail, lead and gap from the takes'
audio; `transcript_gate.py --words-out` moves word starts out of silence. Built for Video 09 v3
(talks#195), which it cut.

**Done:** code-review medium + an Opus reader (r1), fixes; verify r2 found a late-video desync,
fixed (cut by time after the fps resample); verify r3 found the end check ignored start_time,
fixed; verify r4 found the end check counted from 0, not the file's start, fixed; verify r5 (the ceiling)
confirmed the end check and found a late video cut from 0 pulled onto the audio's start: fixed
(`fps=F:start_time=0`) with a test and a mutant, no sixth reader; real takes cut identical frames. Mutants kill every new guard. Rejected: zoompan `in` is 0-based
(test_a_move_key_lands_on_its_own_frame).

**Round 6 (independent review, 12-08):** a late audio stream played early (asetpts pulled its
first sample to 0). Every reader of a take's audio (cut.py's build and envelope, assemble.py,
transcript_gate's decode) now pads it from 0 through one `cut.LATE_AUDIO_PAD`
(`aresample=first_pts=0`; swresample turns async on with it). `math.sumprod`, `itertools.pairwise`
and a missing `from __future__ import annotations` kept plain python3 3.9 from running cut.py and
check_script.py; `tests/test_vids_plain_python.py` (in `make test-hooks-oldest`) runs them on 3.9.
Bad spec values and shapes, a folder OUT, zoom over 10, a crop over 1% off the output's shape and
an unknown duration get exit-2 messages; the uv commands pin `--python '>=3.10'`. Three
code-review medium rounds on it, each fixed with tests and mutants.

**Next:** verify passes found even-rounding refusing valid crops; `crop_size` now keeps the even crop nearest 1/zoom that holds the output's shape within 1% (480,016 zooms swept, none refused). Independent final review (12-08) CLEAN, four message nits left; merge on green. Residual nits left:
SAR ignored in the shape check; an .mkv take with no stream durations falls back to the format
duration.

**Verify:** `uv run --with pillow --with numpy --with fonttools pytest -q tests/test_vids_cut.py
tests/test_vids_transcript_gate.py tests/test_vids_assemble.py`; `make test-hooks-oldest`; `make lint`.
