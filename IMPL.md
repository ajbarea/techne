# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/slides-balance-gate, 12-14

**Slice:** graphe:slides `check` measures vertical balance on each web talk slide. `_BALANCE`
(slides.py) reads the title's bottom, the foot (pinned `.footnote`/`.back`, else the canvas bottom
less padding and any reveal.js center lift) and every painting box below the title;
`balance_gaps`/`balance_findings` give `top-heavy` (BLOCK; backups folded into one REVIEW line)
and `sparse` (REVIEW). Opt-out `data-balance="top"`. The starter's deck.js wraps each body in
`.slide-body` and marks `html[data-layout="fit"]`; deck.css centres the wrapper. `_open` waits up
to 5s for that mark on a deck with `.slide-body`. Lesson `balanced-slides`.

**Calibration:** on talks main, makesense blocks 2, 3, 5, 6, 9, 10 and passes 7, 8, 11, 12 (the
owner's must-flag 2, 6, 9, 10; must-pass 7, 8, 11, 12). Whole-body gap alone cannot separate 8
(0.37) from 10 (0.28), so a short column (quarter strips) counts too.

**Review:** PR #580. Elenchus r1: flex section broke stacks and bare images, fixed by the
`.slide-body` wrapper; backups folded. r2: wrapper hid `.r-stretch` (now left unwrapped); body
could run under the pinned footnote; hidden heading. r3: an in-flow footnote broke the print
layout, so the footnote stays pinned and deck.js reserves its measured height (`--foot-room`);
tests pin each starter footnote to its slide's bottom on screen and in print.

**Next:** elenchus r4. Deferred: a pinned footnote above the title leaves the slide unjudged.

**Verify:** `uv run --with playwright==1.63.0 --with axe-playwright-python==0.1.8 pytest -q
tests/test_slides_web.py tests/test_lessons.py`; `make lint`.
