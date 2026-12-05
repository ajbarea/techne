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
- 12-05 checks: tests/test_mermaid_svg.py + test_docs_site_sync.py pass (38); keryx strict
  build (`MERMAID_SVG_REQUIRED=1`) clean, architecture page has SVG and no `pre.mermaid`.

**Next:** strict builds of pharos + bioradio-music (cold cache: delete `.cache/mermaid-svg`
once to time a real render); measure first paint + CLS before/after at 1920 and 390, both
schemes (visual_qa.py); web-search citations for the PR (renderer choice, superfences format,
reduced-motion); elenchus (`/code-review medium` + independent Opus reader) to a clean round;
open techne PR (closes #488, label engine:opus, assignee ajbarea), then one PR per sister;
merge, deploy, live-measure. Then sisters check 14 drift + scaffold default. Phase 2 (figure
redesign, motion, figure template) per the 12-02 brief after phase 1 lands.

**Verify:** `uv run pytest -q tests/test_mermaid_svg.py tests/test_docs_site_sync.py`;
`make lint`; sister: `MERMAID_SVG_REQUIRED=1 fleet heavy uv run python -m zensical build`
then visual_qa.py (SKILL.md, Visual QA).
