# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/docs-hooks-lint-exclude (techne#488 follow-up, PR #525)

**Slice:** sites leave the synced `docs_hooks/` to techne's linter, and a site's restated
Markdown extension list is held to Zensical's defaults.

**Done:** `sync_shared.py --check` reports a ruff config (`.ruff.toml` > `ruff.toml` >
`pyproject.toml`) whose top-level exclude does not name docs_hooks, or that does not parse.
Shared `test_docs_nav.py`: every default extension, setting and fence present (a site's own
values, extras and the list form allowed; `{ object }` formats are Zensical factories, not
the same formatter). Reviewed 5 rounds, last clean; 16 mutants killed. Synced to keryx and
pharos; myo-lever's real config passes.

**#488 overall:** techne#522 merged. bioradio-music#2 merged + deployed, live: source never
shows, diagram at 0.25-0.34 s (was 1.2-1.3 s), diagram shift 0. keryx#122, pharos#115:
config reviewed, merge after this PR.

**Next:** (1) merge this PR, then keryx#122 + pharos#115 on green; (2) watch each Pages
deploy; (3) live after-measure with the scratchpad measure.py method (Playwright, 1920 +
390, light + dark; source-visible window, diagram time, layout shift after 600 ms) and fill
each PR table; shots to the briefing shots/2026-12-05; (4) phase 2 per the 12-02 brief.
Phase 2 lead: D2's dark theme follows `prefers-color-scheme` only, not Zensical's palette
toggle (d2lang.com/blog/dark-mode, terrastruct/d2#1803), so post-process the Mermaid SVG
with each site's `--md-mermaid-*` tokens; motion = stroke-dashoffset on a `view()` timeline
behind `@supports`, final state with no motion under reduced-motion (webkit.org/blog/17101).
bioradio's edge crosses the "Real-time Bridge" cluster title (Mermaid layout): fix in phase 2.

**Verify:** `uv run pytest -q tests/test_docs_nav.py tests/test_docs_site_sync.py
tests/test_techne_config.py`; `make lint`; `sync_shared.py --check <site>`.
