# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/mermaid-p2: figure system (techne#488 phase 2)

Slice: every Mermaid figure on the docs sites gets role shapes + CVD-safe role colours, a
legend, a phone twin, one pulse motion; then bioradio-music, pharos, keryx redesigned to it.
- ✅ `mermaid_svg.py`: roles (`:::device|process|model|data|output`, status good/warning/
  critical) get shapes (primitives only: stadium/doc/delay draw 20-40 KB rough paths);
  LR parts too wide for 350 px get an all-TB twin swapped by a container query; pulse paths
  per link (`%% motion: A B C` / `none`), steps fit 4.5 s (WCAG 2.2.2); `slim()` prunes dead
  style rules, unused markers, data-points (bioradio overview 163 KB -> 48 KB).
- ✅ `figures.css` (tokens validated with the dataviz validator, legend, pulse, reduced
  motion) + `figures.js` (IO fallback; Chrome 145+ uses `timeline-trigger`), synced only to
  Mermaid sites; sync `--check` wants them in extra_css / extra_javascript.
- ✅ tests: 54 Mermaid (8 real-renderer) + sync tests pass.
- ✅ bioradio worktree (`feat/mermaid-p2`): 3 diagrams redone (overview stage rows, chord
  map -> table, state machine), built; 16.7 ms p95 frames at 1920 and 4x-throttled phone.
- 📋 visual_qa.py figure checks (label px at 390, reduced-motion final state, frame time);
  example page on techne's site; SKILL.md + docs page; lesson entry; issue + PR.
- 📋 pharos (phone-first disclosure flow), keryx; BEFORE/AFTER shots 1920+390 both schemes
  to briefing shots/2026-12-07; elenchus review to clean; merge; live measure (#522 method).
Verify: `uv run pytest tests/test_mermaid_svg.py tests/test_docs_site_sync.py`
(`MERMAID_SVG_CLI_DIR=plugins/techne/skills/docs-site/templates/shared/docs_hooks` + `fleet heavy` for the real renderer).
Scratch tools (session scratchpad): shoot.py (figure captures), motion.py (frames), replay.py.
