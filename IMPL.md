# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/docs-site-mermaid-svg (techne#488)

**Slice:** draw ```mermaid fences to inline SVG at build time on every Zensical docs site, so
no source flashes and nothing shifts; ship it in the docs-site template; guard it.

**Done (committed + pushed 12-05; 12-02 work plus the one-Chrome renderer):**
- `templates/shared/docs_hooks/`: `mermaid_svg.py` (superfences `format`, content-hash cache in
  `.cache/mermaid-svg/`, role=img + title/desc, `pre.mermaid-pending` browser fallback unless
  `MERMAID_SVG_REQUIRED=1`), `render.mjs` (one Node + one Chrome per build, site text font
  loaded before labels are measured), `mermaid.css` (Zensical themeCSS via `--md-mermaid-*`),
  Mermaid CLI 12.2.0 pinned in package-lock.
- `templates/markdown_extensions.toml`; sync_shared.py ships docs_hooks only to sites with a
  diagram; shared.css hides pending source under JS; shared.js makes wide diagrams focusable
  scroll regions; visual_qa.py fails on visible `pre.mermaid` at first paint and CLS > 0.1.
- Renderer: Mermaid CLI drew all seven fleet diagrams; beautiful-mermaid misdrew the state
  flow, mmdflux failed it.
- Sisters keryx, pharos, bioradio-music: branch `feat/mermaid-build-svg` pushed (worktrees
  `.claude/worktrees/mermaid-svg`), docs_hooks synced byte-equal to this branch.

**12-05 later:** pharos + bioradio strict cold builds clean (pharos 5.6 s for 3 diagrams;
bioradio needs `uv run --no-project --with zensical==0.1.3`, no pyproject). Before/after
measured (PR #522 body; shots in the private briefing repo, shots/2026-12-05): source never shows, diagram
at 0.2 s, diagram shift 0. Remaining ~0.14 CLS on keryx/pharos = web-font swap, #521.
PR [#522](https://github.com/ajbarea/techne/pull/522) open. Elenchus r1: 3 Should-fix (stale
node_modules on a lockfile bump, dead Chrome blamed on the diagram, 460 MB CI cache per docs
edit) + 4 Minor, all fixed in 1 commit with mutation-checked tests; sisters synced + pushed
(bioradio keeps only docs_hooks, not the shared theme). r2: 2 Should-fix (font failure
blamed on the diagram; hanging font host ~194 s per diagram): fixed structurally (only parse
errors blame a diagram, bounded warm-up, per-build breaker), real-Chrome test. r3: message
matching fails both ways (gantt Invalid date / gitGraph semantic errors blamed on the
renderer; pie/packet/radar/... return Mermaid's error SVG, which got cached and published),
breaker outlived a serve session, npm timeout bypassed it. Redesigned: whose fault is decided
by redrawing the known-good warm-up diagram; error SVG = diagram error; breaker expires after
60 s and trips on every fallback error (461a961; 30-case real-Chrome matrix all classed
right, harness scratchpad r3/drive.py + matrix.json). r4: new render.mjs branches untested ->
CI installs the CLI, real-renderer tests fail-not-skip on CI, 3 mutants killed (16208cb). r5 running.

**Next:** round 4 = fresh Opus reader over the redesign (ceiling 5); merge #522; sister PRs
(rebase each feat/mermaid-build-svg on main, re-sync docs_hooks), merge, deploy, live-measure.
Then sisters check 14 drift + scaffold default; phase 2 per the 12-02 brief.

**Verify:** `uv run pytest -q tests/test_mermaid_svg.py tests/test_docs_site_sync.py`;
`make lint`; sister: `MERMAID_SVG_REQUIRED=1 fleet heavy uv run python -m zensical build`
then visual_qa.py (SKILL.md, Visual QA).
