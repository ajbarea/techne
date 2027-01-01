---
name: docs-site
description: Maintain the Zensical-powered documentation site — nav ordering in zensical.toml, the docs GitHub Pages workflow, CSS and JS assets, and link/anchor integrity across docs/**/*.md. Sibling of /techne:docsync (which only verifies prose claims against code). Use when the user wants the site itself audited — config, deploy pipeline, theming, assets, cross-page links — rather than content accuracy.
disable-model-invocation: false
allowed-tools: Bash Glob Grep Read Edit Agent
---

# Docs-Site

`<skill-dir>` is the directory holding this SKILL.md, and `<plugin-root>` is the plugin's root directory, two levels above it.

Before changing the site's look or copy, read `<plugin-root>/_shared/lessons/common.md` and `<plugin-root>/_shared/lessons/docs-site.md`: they hold what past sites taught and name the site to beat.

Audit and maintain the documentation site as a build/deploy artifact. `/techne:docsync` answers "does this claim match the code?"; `/techne:docs-site` answers "does this site build, deploy, render, and link correctly?"

## Repo context

```!
echo "<!-- skill-context: $(git rev-parse --show-toplevel 2>/dev/null || pwd) -->"; cat "$(git rev-parse --show-toplevel 2>/dev/null || pwd)/.claude/skill-context.md" 2>/dev/null || echo "(no .claude/skill-context.md in this repo)"
```

If the block above appears as a command rather than its output, run it and use what it prints.

No context file: use generic defaults for the CSS/JS stack. The header names the repo it came from, which is the current directory's. When the target is a path in another repo, run `bash "<plugin-root>/_shared/skill_context.sh" <target-path>` and use that output instead.

The injected `## docs_site` section (if present) supplies this repo's CSS file list, JS file list, build command, site URL, and expected action pins. Use those over the generic defaults below when available.

## Surface

- **`zensical.toml`** — nav ordering, palette, theme features, extra css/js, site URL, social links.
- **`.github/workflows/docs.yml`** — trigger paths, `astral-sh/setup-uv` action, build invocation (from injected `docs_site.build_command`), Pages upload/deploy actions and versions.
- **`docs/**/*.md`** — presence matches `nav` (including any nested sub-sections), internal links resolve, anchors exist, no orphan files.
- **CSS files** — every file listed in `zensical.toml` `extra_css` exists on disk, and the selectors reference classes that actually appear in rendered output. The injected `docs_site.css_files` lists what to expect (single file vs. modular stack with components).
- **JS files** — every file listed in `zensical.toml` `extra_javascript` exists on disk, no dead files. The injected `docs_site.js_files` lists what to expect.
- **`docs/assets/`** — every asset is referenced somewhere; no orphan binaries inflating the repo.

## Checks

Run as many in parallel as the scope calls for:

1. **Nav vs filesystem.** Parse `zensical.toml` `nav` (sections may be nested); `Glob` `docs/**/*.md`. Every nav entry must exist as a file; every `.md` under `docs/` must appear in nav, since a page left out of nav is still deployed, unreachable. Zensical can hold pages back (`exclude_docs` and `not_in_nav` from 0.0.70, the `exclude` plugin from 0.0.67), but the shared `test_docs_nav.py` does not read those settings, so working notes (plans, specs, handoffs) belong outside `docs/`. Report missing-in-nav and missing-on-disk separately.

2. **Internal links.** `Grep` markdown link targets (`](foo.md)`, `](foo.md#bar)`) across `docs/**/*.md`. For each: check the file exists, and if an anchor is specified, `Grep` the target file for a heading that would produce that slug (lowercase, spaces → `-`, strip punctuation).

3. **Assets referenced.** For each file under `docs/assets/`, `docs/stylesheets/`, and `docs/javascripts/`, `Grep` the rest of the repo for its basename. Unreferenced assets are candidates for deletion.

4. **`zensical.toml` sanity.**
   - `extra_css` and `extra_javascript` paths exist on disk (relative to `docs/`).
   - `site_url` matches the repo's expected GitHub Pages URL (per injected `docs_site.site_url`).
   - `repo_url` (and `repo_name`) are set so the header links back to the GitHub repository; flag any site whose `zensical.toml` lacks `repo_url`.
   - Palette entries are valid theme colors (warn on typos), and each carries a `media` query (`(prefers-color-scheme: dark)` / `light`); without one the first entry always wins and the reader's system setting is ignored.
   - Agent access (Zensical 0.0.67+, discovery links 0.0.70+): the `llmstxt` plugin is on, so the build writes `llms.txt`, `llms-full.txt` and a `.md` beside each page, and `features` includes `content.action.copy` (a Copy as Markdown button). Each `llms.txt` entry has a one-line description, and the file stays under 50,000 characters. `site_url` is set, which the plugin requires.
   - With the `social` plugin on, it writes the Open Graph and Twitter tags; the shared `overrides/main.html` writes them only when the plugin is off. visual_qa reports a page that carries them twice.
   - `nav` has no duplicate labels.

5. **Workflow sanity (`docs.yml`).**
   - Trigger `paths` covers `docs/**`, `zensical.toml`, and the workflow itself.
   - Every remote `uses:` is pinned to a full 40-character commit SHA with a trailing `# vX.Y.Z` comment, never a tag or `@main`: tags are mutable. Majors in the comments look current. The injected `docs_site.action_pins` (if present) says where the expected pins live.
   - Build command matches the injected `docs_site.build_command` (typically `uv run zensical build --clean` or `uv tool run zensical build --clean`).
   - `pages: write` permission present; `id-token: write` present for OIDC deploy.

6. **Local build smoke test (optional, on request).** Run the injected `docs_site.build_command` and diff against the committed state. Never commit the resulting `site/` — it's gitignored.

## Shared files

These files are the same on every sister docs site, and techne holds the canonical copies in
`<skill-dir>/templates/shared/`, laid out as they sit in a site:

- `overrides/main.html`: the home tab reads the site name; Open Graph and Twitter card tags. A
  site with card artwork sets `extra.og_image` (a path under `docs/`) in `zensical.toml`. It
  also loads the two files below, so a synced site needs no `extra_css` or
  `extra_javascript` entry for them.
- `docs/stylesheets/shared.css`: inline code in a table never wraps (Zensical's
  `word-break: break-word` on code lets a table squeeze a column until identifiers split, and
  `word-break: normal` still breaks at a hyphen), an overflowing table scrolls inside its box
  with edge shadows, the layout widens to 1440px on wide screens, metric-matched fallback
  `@font-face` rules for Inter and JetBrains Mono (placed in `--md-text-font-family` and
  `--md-code-font-family` before the system fonts; regenerate and verify with
  `scripts/font_fallbacks.py`; they fit only those two fonts, so `sync_shared.py --check`
  reports a site whose `theme.font` is anything else, `font = false` included), and the side
  panels toggle's styles. It loads before the site's
  own CSS, so a site can override it, except the
  table-code wrapping rules, which are `!important` so one site rule cannot split
  identifiers again; delete a site's own table-code wrapping rule as redundant.

  research(2026-12): metric-matched local fallback `@font-face` rules (`size-adjust`,
  `ascent-override`, `descent-override`, `line-gap-override`) computed from Google Fonts woff2
  and local system font metrics via `fontTools` keep line boxes aligned until the web font swaps
  in ([Chrome font fallbacks](https://developer.chrome.com/blog/font-fallbacks),
  [Framework tools](https://developer.chrome.com/blog/framework-tools-font-fallback),
  [Fontaine](https://github.com/unjs/fontaine)).
- `docs/javascripts/shared.js`: the header button that hides the navigation and table of
  contents (remembered per reader), and an overflowing table box becomes a labelled,
  keyboard-focusable region.
- `overrides/partials/copyright.html`: the footer, "2026 <brand mark> <copyright>", with the
  GitHub icon from `extra.social` beside it. `shared.css` draws the mark in the footer's text
  color, so a site needs no image. `copyright` names the site owner only, never the team.
- `docs/javascripts/reveal.js`: the `hero-page` class and reveal-on-scroll for
  `.landing-section`. A site's own effects (particles, hero art) go in their own file.
- `tests/test_docs_nav.py`: fails when a `docs/` page is missing from the nav (skipped where
  the build prunes unlisted pages, or there is no pytest suite), and when a ```mermaid
  block is not drawn at build time.
- `docs_hooks/` (only on a site with a ```mermaid block): the build-time Mermaid renderer,
  below.

Change them here, never in a site, then sync each site and open its PR:

```bash
python3 <skill-dir>/scripts/sync_shared.py <repo>          # write
python3 <skill-dir>/scripts/sync_shared.py --check <repo>  # drift only
```

`/techne:sisters` check 14 runs `--check` across the fleet.
`--check` also reports shared files that are present but not loaded: overrides need
`custom_dir = "overrides"` under `[project.theme]`, `reveal.js` needs
`extra_javascript = ["javascripts/reveal.js"]`, and the Mermaid prune script needs a prune
step in the docs workflow. These checks use parsed TOML and ignore commented-out settings.

research(2026-09): Zensical cannot install a shared theme or module yet (both are on its
roadmap, undated), and `custom_dir` takes a local path, so the copies are vendored and kept
identical by the sync rather than referenced.

## Mermaid diagrams

Zensical draws a ```mermaid block in the browser: the reader sees its source until Mermaid
(about 3 MB, from unpkg) loads, then the page jumps. `docs_hooks/mermaid_svg.py` draws it
while the site builds instead, as inline SVG with a title and a text description, with the
Mermaid release and diagram styles Zensical uses in the browser, so it looks the same and
follows the reader's light or dark scheme. Authors keep writing ```mermaid blocks; an
`accTitle:` and `accDescr:` line name a diagram better than the generated text.

A site with a diagram needs, beyond the sync:

- `zensical.toml`: the full default `[project.markdown_extensions]` list, since naming one
  extension replaces them all, with the mermaid fence pointed at the renderer. Copy
  [templates/markdown_extensions.toml](templates/markdown_extensions.toml) whole.
- The build runs as `python -m zensical build` (and `python -m zensical serve`), which puts
  the repo root on the import path; plain `zensical build` cannot import `docs_hooks`.
- `docs.yml`: `actions/setup-node` (Node 22.13+), two `actions/cache` steps,
  `MERMAID_SVG_REQUIRED: "1"` on the build step (so a diagram the runner cannot draw fails the
  build rather than shipping the browser fallback), and a `Prune Mermaid cache` step after the
  build so stale `.svg` files are dropped before `actions/cache` saves `.cache/mermaid-svg`
  (`mermaid_svg.py` records used keys in `.cache/mermaid-svg.used` when the build exits, and
  `prune_cache.py` leaves the cache untouched when that manifest is missing; prune only after a
  `--clean` build, since an incremental one skips unchanged pages and their keys). The runner's own Chrome draws it. Keep
  the caches apart: the drawings are small and keyed on the docs, while `node_modules` (about
  460 MB) is keyed on the lockfile alone with no `restore-keys`, so a docs edit never saves
  another copy of it. keryx's workflow is the reference:

  ```yaml
  - name: Cache Mermaid drawings
    if: hashFiles('docs_hooks/package-lock.json') != ''
    uses: actions/cache@<pinned sha> # v6
    with:
      path: .cache/mermaid-svg
      key: mermaid-svg-${{ hashFiles('docs/**/*.md', 'docs_hooks/*.py', 'docs_hooks/*.mjs', 'docs_hooks/*.css', 'docs_hooks/package-lock.json') }}
      restore-keys: mermaid-svg-
  - name: Cache the Mermaid CLI
    if: hashFiles('docs_hooks/package-lock.json') != ''
    uses: actions/cache@<pinned sha> # v6
    with:
      path: docs_hooks/node_modules
      key: mermaid-cli-${{ runner.os }}-${{ hashFiles('docs_hooks/package-lock.json') }}
  - name: Build Documentation
    env:
      MERMAID_SVG_REQUIRED: "1"
    run: uv run python -m zensical build --clean --strict
  - name: Prune Mermaid cache
    if: hashFiles('docs_hooks/prune_cache.py') != ''
    run: python3 docs_hooks/prune_cache.py
  ```
- `.gitignore`: `docs_hooks/node_modules/`, `.cache/mermaid-svg/`, and `.cache/mermaid-svg.used`.
- Ruff config: `extend-exclude = ["docs_hooks"]`. techne lints the canonical copy, and a site's
  own rules (such as `S`, `N`, `PTH`) would otherwise fail on a file it must not edit.
  `sync_shared.py --check` reports a site that still lints it.

Without Node or Chrome, a local build warns and leaves the diagram to the browser
(`pre.mermaid-pending`, whose source `shared.css` keeps hidden while scripts run). A diagram
Mermaid cannot parse fails the build. Dependabot watches techne's `docs_hooks/package.json`;
sites take the update through the sync.

research(2026-12): build-time SVG removes the runtime library, the flash and the layout
shift, and makes diagram text searchable ([rehype-mermaid](https://github.com/remcohaszing/rehype-mermaid),
[Mermaid accessibility](https://mermaid.js.org/config/accessibility.html)). Of the
browserless renderers tried on the fleet's seven diagrams, beautiful-mermaid misdrew the
state flow and mmdflux failed it; the Mermaid CLI drew all seven as Zensical does.


### Figures

The renderer draws each flowchart as a figure that explains itself (the docs page shows a
live one). Author with these, and keep the rest to Mermaid:

- **Roles.** `A:::device`, `process`, `model`, `data`, `output` (or `class A,B model`) give a
  node its shape (card, rectangle, framed box, cylinder, parallelogram) and, for device, model
  and data, a colour; `good`, `warning`, `critical` mark outcomes in the status colours,
  with a label that names the outcome. A shape the author writes is kept. Only shapes Mermaid
  draws as one small primitive are used (stadium, doc and delay come out as 20 to 40 KB
  paths), and model is a framed box rather than a hexagon, which is 40 px wider and puts two
  models side by side past a phone's column.
- **Legend.** Two or more roles add a key under the figure; the SVG description names a
  device, model, data or output node's role too ("BioRadio (device)"). A flowchart drawn with
  `look: handDrawn` keeps its own drawing, with a build warning.
- **Phones.** A flowchart with a left-to-right part (header or `direction LR`) that would
  shrink its labels below 12 px in a 340 px column is drawn again all top to bottom, and a
  container query shows whichever fits. A figure that is still too wide warns at build;
  draw it top to bottom, shorten its labels, or drop edge labels the next node repeats.
  Join subgraphs with subgraph-to-subgraph links (`capture --> bridge`), so a link ends at
  the box instead of crossing its title, and so each subgraph keeps its own `direction`.
- **Motion.** One pulse runs along the links in flow order, once each time the figure comes
  into view, inside 4.5 s (WCAG 2.2.2), and resets when it leaves; `%% motion: A B C`
  routes it (a subgraph id stands for its subgraph-to-subgraph links), `%% motion: none`
  drops it. With no route, a link into a subgraph runs before the links inside it and a
  link out after them. `figures.js` starts and resets it (IntersectionObserver, each drawing
  watched on its own, so a twin a resize reveals or a figure a tab reveals plays too);
  without scripts, Chrome 145+ starts it with CSS `timeline-trigger` (`@media (scripting:
  none)`). Reduced motion shows the finished figure. It animates `stroke-dashoffset` only,
  so nothing reflows.
- **Size.** The build drops the style rules, markers and `data-points` a drawing does not
  use, which roughly halves each SVG.
- **Files.** `docs/stylesheets/figures.css` (role tokens `--md-figure-*`, legend, pulse) and
  `docs/javascripts/figures.js` sync with `docs_hooks/`; list them in `extra_css` and
  `extra_javascript` (`sync_shared.py --check` reports a site that does not). A site that
  restyles the role colours re-runs the dataviz palette validator in both schemes.

`visual_qa.py` checks every figure: no sideways scroll, labels at least 12 px, the finished
figure under reduced motion, the pulse starting in view, and pulse frames (p95 at most 20 ms
at 1920 and on a 4x CPU-slowed phone).

research(2026-12): role colours are the dataviz categorical slots 1-3, validated all-pairs
per scheme (light aqua darkened to #13906a for 3:1 against white); shapes carry the role as
well (WCAG 1.4.1). Scroll-triggered animations shipped in Chrome 145
([Chrome blog](https://developer.chrome.com/blog/scroll-triggered-animations),
[MDN](https://developer.mozilla.org/en-US/docs/Web/CSS/Guides/Animation_triggers)); a
scroll-scrubbed `view()` timeline was rejected, as it leaves a figure half-drawn above the
fold. The trigger serves only readers without scripts: it re-checks on scroll alone, so a
figure revealed without scrolling (a tab, a details) waited, measured in Chromium 153; its
range is `entry 50% exit 50%`, since `cover 20% cover 80%` never fired for a figure at a
page's ends and `contain` never fired for a tall one under mobile emulation. An auto-playing
motion over five seconds needs a pause control (WCAG 2.2.2), so the pulse ends inside that.

## Visual QA

A site is done when it looks right, not when it builds. Hold it to
[references/polish.md](references/polish.md), the checklist learned across the fleet, and run:

```bash
uv run --quiet --no-project --with playwright==1.63.0 --with axe-playwright-python==0.1.8 --with pillow \
    python <skill-dir>/scripts/visual_qa.py http://127.0.0.1:8000/<repo>/ --out qa/
```

Serve the build under its repo path (`/<repo>/`, as on GitHub Pages; see the checklist). It
captures every sitemap page in light and dark at 1920, 1280 and 390 wide (system Chrome), writes
one contact sheet per page, and reports wrong-scheme surfaces, sideways scroll, AA contrast
failures (axe-core), broken images, page errors, unrendered markup, hidden sections, Mermaid
source visible at first paint, and layout shift (CLS over 0.1; listed for every page with a
diagram). Then
open the home sheet and at least two inner sheets and look: the script cannot see a cramped
hero or a page that does not say what the project is.

## Report format

Group findings by surface area. One line per issue: `file:line` — problem — proposed fix.

```
zensical.toml:22
  nav entry "Specialists" = "agents/specialists.md"; file exists — ok
zensical.toml:28
  nav entry "Infrastructure" → docs/architecture/infrastructure.md:42 missing anchor #hf-buckets referenced from docs/architecture/internals.md:88
    fix: add "## HF Buckets" heading to docs/architecture/infrastructure.md, or retarget the link

docs/assets/unused-diagram.png
  orphan — no references in docs/ or zensical.toml
    fix: delete, or wire into a page

.github/workflows/docs.yml:23
  astral-sh/setup-uv@v8.0.0 — tag, not a SHA
    fix: pin to the commit SHA with a `# v8.0.0` comment (`pinact run`)
.github/workflows/docs.yml:39
  actions/configure-pages@45bfe0192ca1faeb007ade9deae92b16b8254a0d # v6.0.0 — pinned, current
```

End with a one-line verdict and an `apply all / apply selected / skip?` prompt if any fixes are straightforward edits.

## Fan-out pattern

For a full audit (all six checks), dispatch one `Explore` subagent per check so they run in parallel. Each returns its findings grouped by file. Main agent consolidates and presents.

For a narrow request ("just check the nav"), do it inline without subagents.

## Don't touch

- `site/` (generated build output, gitignored).
- Content of `docs/**/*.md` — that's `/techne:docsync` territory. The only content touch allowed here is fixing a broken anchor reference or adding a missing heading when the link is clearly the authoritative side.
- Third-party workflows (anything not under `.github/workflows/docs.yml` unless it also affects docs deploy).

## Hand-offs

- Prose drift or stale commands in docs pages → `/techne:docsync`.
- Slop in doc prose → `/techne:deslop` with `docs/` scope.
- Rewriting unclear prose → `/techne:reslop`.

## Why this skill is quiet

Output is the findings grouped by surface, then the edits on confirmation. No narration of the check process — the grep-and-verify loop is boring; the findings are the product.
