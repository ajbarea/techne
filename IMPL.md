# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/vids-prompt-590, 12-21

**Slice:** graphe:vids spends fewer retakes (closes #590). `check_script.py --prompt` writes out
looks (`- **{desk}:** ...` defined once in the script header), asks for one continuous shot and no
music, and never sends the overlay text, which Vids draws as garbled lettering. The lint refuses a
look that is undefined, unused, repeated, wrapped, misplaced or nested, or that holds a double
quote, a gesture time or a pointer. vids-rules.md gains "Describe the scene" and "Show the
strengths"; playwright.md gains #590's browser traps; lesson `show-strengths`.

**Review:** four rounds fixed (4 Should-fix; 1 Blocking and 2 Should-fix; 2 Should-fix; 1 Should-fix).
The rule is now strict: anything in a segment that `--prompt` would drop (a paragraph in no field, a
sixth or repeated field) is refused; a note needs a blank line above it, so none is guessed at.

**Proof:** 46 mutations of the new code each fail a test; every talks script lints as before.

**Next:** verify pass, merge, then bump techne's pin in talks `.github/workflows/site.yml`.

**Verify:** `uv run pytest -q tests/test_vids_check_script.py tests/test_lessons.py`; `make lint`.
