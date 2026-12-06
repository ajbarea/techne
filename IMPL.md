# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Branch feat/docs-hooks-lint-exclude (techne#488 follow-up)

**Slice:** a site's linter leaves the synced `docs_hooks/` to techne. `sync_shared.py --check`
reports a ruff config (`.ruff.toml` > `ruff.toml` > `pyproject.toml`, ruff's precedence)
that would lint it on a site with a diagram; SKILL.md says to `extend-exclude` it.

**Done:** check + 2 tests (6/6 mutants killed); keryx and pharos already exclude it;
bioradio-music has no ruff config. Shared site test now holds a restated extension list to
the installed Zensical's defaults (sister review Should-fix; 3/3 mutants killed), synced to
keryx + pharos; bioradio: publish rights on the deploy job only, Zensical pinned 0.1.5.

**#488 overall:** techne#522 merged (build-time SVG renderer, template, visual_qa guard).
Sister PRs keryx#122, pharos#115, bioradio-music#2 open: copies byte-equal, config reviewed
by one Opus reader (2 Should-fix, both fixed; verify pass next); pharos took filelock 4.3.3 for new pip-audit advisories; bioradio now
builds docs on PRs. Live before numbers in each PR (diagram shift up to 0.12 today).

**Next:** (1) merge the three sister PRs once the config review is clean and CI is green;
(2) watch each Pages deploy; (3) live after-measure with the scratchpad measure.py method
(Playwright, 1920 + 390, light + dark; source-visible window, diagram time, layout shift
after 600 ms) and replace "pending" in each PR table; first-paint shots to the briefing
shots/2026-12-05; (4) phase 2 per the 12-02 brief. Phase 2 lead: D2's dark theme follows
`prefers-color-scheme` only, not Zensical's palette toggle (d2lang.com/blog/dark-mode,
terrastruct/d2#1803), so post-process the Mermaid SVG (site `--md-mermaid-*` tokens) rather
than switch languages; motion = stroke-dashoffset on a `view()` timeline behind `@supports`,
final state with no motion under reduced-motion (webkit.org/blog/17101).

**Verify:** `uv run pytest -q tests/test_docs_site_sync.py`; `make lint`;
`python3 plugins/techne/skills/docs-site/scripts/sync_shared.py --check <site>`.
