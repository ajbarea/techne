# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/docs-site-mermaid-svg (techne#488)

**Slice:** draw ```mermaid fences to inline SVG at build time on every Zensical docs site, so
no source flashes and nothing shifts; ship it in the docs-site template; guard it.

**Done (uncommitted work of the first worker, committed as WIP 12-02):**
- `templates/shared/docs_hooks/`: `mermaid_svg.py` (superfences `format`, Mermaid CLI 12.2.0
  pinned in package-lock, content-hash cache in `.cache/mermaid-svg/`, role=img + title/desc,
  browser fallback `pre.mermaid-pending` unless `MERMAID_SVG_REQUIRED=1`), `mermaid.css`
  (Zensical's own themeCSS, so one SVG follows light/dark through `--md-mermaid-*`).
- `templates/markdown_extensions.toml`; sync_shared.py ships docs_hooks only to sites with a
  diagram and flags a zensical.toml that does not use it; shared.css hides pending source while
  scripts run; shared.js makes wide diagrams focusable scroll regions; visual_qa.py fails on
  visible `pre.mermaid` at first paint and on CLS > 0.1; nav test requires build-time fences.
- Renderer choice: Mermaid CLI drew all seven fleet diagrams; beautiful-mermaid misdrew the
  state flow, mmdflux failed it.
- Sister worktrees (uncommitted → WIP): keryx, pharos, bioradio-music `mermaid-svg`.

**Next:** run tests/test_mermaid_svg.py + test_docs_site_sync.py; build each sister, measure
first paint + CLS before/after; elenchus; PR techne then one PR per sister; deploy; live
measure. Phase 2 (figure redesign) after.

**Verify:** `uv run pytest -q tests/test_mermaid_svg.py tests/test_docs_site_sync.py`;
`make lint`; sister: `python -m zensical build` then visual_qa.py (SKILL.md, Visual QA).
