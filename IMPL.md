# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/mermaid-p2: figure system (#528, PR #529)

Slice: every Mermaid figure on the docs sites gets role shapes + CVD-safe role colours, a
legend, a phone twin, one pulse; then bioradio-music, pharos, keryx redesigned to it.
- ✅ `mermaid_svg.py` (flowcharts only): roles read from classes (not the author's own
  classDef names), tagged `fig-<role>`, shaped with primitives (model = fr-rect); a turned
  twin only when narrower; pulse per link (`%% motion:`), 4.5 s budget; `slim()`.
- ✅ `figures.css` (tokens, legend, pulse; trigger `entry 50% exit 50% / cover`) +
  `figures.js` (IO fallback), synced to Mermaid sites only; `sync_shared --check` wants them.
- ✅ visual_qa figure checks (scroll, 12 px labels, reduced motion, every pulse starts,
  frame p95); techne docs page example; SKILL.md; lesson figure-explains.
- ✅ PRs: techne#529, bioradio-music#3, pharos#116, keryx#126 (shots in a gist + briefing
  shots/2026-12-07/mermaid-p2-figures); deferred: #530 (drawing cache never pruned).
- ✅ review r1 + r2 (code-review medium + Opus reader each): all Blocking/Should-fix fixed
  with tests: flowchart-only roles, author classDef, narrower twin, header read past front
  matter (structural), subgraph-aware pulse order, author shapes from the drawing,
  per-drawing observer that never plays a hidden figure, starter docs.yml pins (CI red).
- ✅ motion: figures.js drives the pulse in every browser; the CSS trigger only under
  `@media (scripting: none)` (it re-checks on scroll alone, so tab/details reveals waited).
- ✅ r3 fixes: subgraph membership from the drawing (members()), all nine direction tokens
  (differential test vs Mermaid), height-only visibility (clipped drawings), twin-only
  size containers, inline author shapes, no re-render for process roles; five motion
  guards mutation-checked.
- ✅ r4 fixes: observer for enter/exit only, height measured per scroll/resize frame
  (clipped drawings at any width); nested subgraphs by whole box; handDrawn skipped with a
  warning; cycle entry; inline classDef; QA motion guarded per page and timing a live
  pulse; starter Mermaid steps conditional. Eight motion mutants each fail a test.
  Deferred: #530 (cache pruning), #531 (renderer edge cases from #522).
- ✅ r5 clean (reader: mergeable, Minor only). Minor fixes after it: layout move re-checks
  the pulse (observer thresholds), twin swap CSS placed as its own style, top-level selector
  split, one node walk, handDrawn warns once, starter deploys on docs_hooks/** changes,
  table entries in --check, bioradio description points to the table.
- ✅ verify pass: mergeable; minors filed as #532. CI validate hit its 30 min cap (the motion
  matrix took 255 s locally): the matrix now runs every cell at once in lockstep (26 s), the
  nine mutants still each fail it.
- 📋 merge techne (auto-merge set) then sites; live measure (before numbers in hand).
Verify: `uv run pytest tests/test_mermaid_svg.py tests/test_docs_site_sync.py tests/test_lessons.py`;
browser: `fleet heavy env TECHNE_NO_BROWSER=0 uv run --with playwright==1.63.0 --with axe-playwright-python==0.1.8 --with pillow pytest tests/test_visual_qa.py`.
