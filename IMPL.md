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
PR [#522](https://github.com/ajbarea/techne/pull/522). Elenchus r1-r5 done (ceiling 5); every
Should-fix fixed with tests: stale CLI on lockfile bump (stamp), 460 MB CI cache (split),
error fault decided by redrawing the warm-up diagram (not by message), Mermaid's error SVG
rejected, breaker expires 60 s, real-renderer tests fail-not-skip on CI. r5 Blocking: the
in-template npm ci broke repo walkers -> CLI now installed in RUNNER_TEMP
(MERMAID_SVG_CLI_DIR), ff140ce; locally CI=1 34/34, guards + doctor tests green. Minors
ledgered in the PR body. Sisters keryx/pharos/bioradio feat/mermaid-build-svg synced+pushed.

**Next:** (1) check CI on ff140ce is green; (2) one fresh Opus verify reader over ff140ce
only (skill: fixes after the last round get one verify pass); (3) squash-merge #522; (4) per
sister: rebase feat/mermaid-build-svg on origin/main, sync_shared check, open PR (engine:opus,
assignee ajbarea, closes nothing, links techne#488, before/after table from #522 body),
merge, watch Pages deploy, live-measure first paint + CLS (scratchpad pattern: Playwright
PerformanceObserver layout-shift with sources, 1920+390, both schemes); (5) sisters check 14
drift + scaffold default; (6) phase 2 per the 12-02 brief. Local CLI for real tests: npm ci
of the template lockfile in any out-of-repo dir, then MERMAID_SVG_CLI_DIR=<dir>.

**Verify:** `uv run pytest -q tests/test_mermaid_svg.py tests/test_docs_site_sync.py`;
`make lint`; sister: `MERMAID_SVG_REQUIRED=1 fleet heavy uv run python -m zensical build`
then visual_qa.py (SKILL.md, Visual QA).
