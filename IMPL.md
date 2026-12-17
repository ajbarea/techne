# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/slides-title-hierarchy, 12-17

**Slice:** graphe:slides `check` on a .pptx blocks when a line on slide 1 is set larger than the
talk's title (`title_hierarchy`): the lines that read the deck's Title property, else the title
placeholder's lines; REVIEW when the title sits in a text box. `inherited_title_size` reads the layout's
title placeholder before the master. Lessons `title-largest` (gate) and `caption-earns-place`
(guidance); SKILL.md and the starter no longer recommend an "Illustrative example" caption.

**Proof:** on the AWARE-AI midpoint deck (talks#212/#213) the old slide 1 with its Title set
blocks ("AJ Barea" 36pt over the title at 20pt); the new build passes. 5 mutations each fail a test.

**Review:** PR #608. Round 1 (5 Should-fix): body/subtitle sizes now inherited (layout by type or idx, then master), quotes and dashes normalised, a shape must read the Title (whole or a line; a line of 3+ words may begin it), INFO when none does, broken core.xml ignored, absolute rels resolved, hidden shapes skipped; every guard fails a test under a mutation.

Round 2 (6 Should-fix, all from shape-level matching): redesigned to judge line by line; a title line reads the Title whole or a 3+-word run of it, so an event name, a subtitle and a dash or colon split all count as title; footers and wordless lines skipped; layout inheritance by idx first; autofit scale applied; hidden groups skipped. Every guard fails a test under a mutation; redundant branches removed.

Round 3 (1 Blocking: a short head before a colon, e.g. "Pharos: ...", blocked as a name): title lines are now runs of consecutive lines reading the Title; line breaks split lines; the BLOCK quotes the largest title line.

Round 4 (1 Blocking: a Strict-OOXML `fontScale="62.5%"` raised ValueError and stopped `check` on any deck): `_font_scale` reads both forms, a bad value means no scaling, blocks are built on slide 1 only; 3 mutations each fail a test. Lesson now says to set the Title property (without it the gate trusts the placeholder).

Round 5 (2 Blocking, both crashes main did not have): a non-integer `sz` in a layout, master or run (`_points` reads it as unset), and a truncated `_rels/.rels` (`doc_title` reads it inside its try). Every case fails a test under mutation.

Verify pass on round 5: both fixes hold; it found a 400-digit `sz` or `fontScale` raises OverflowError. Both helpers now catch it, with a test case each that fails under mutation (not re-reviewed: past the round ceiling).

**Next:** Heph reviews and merges. Pre-existing on main, out of scope: `box()` int-parses coordinates. Web and PDF decks and the empty-band share are
noted on #604.

**Verify:** `uv run pytest -q tests/test_slides_check.py tests/test_lessons.py`; `make lint`.
