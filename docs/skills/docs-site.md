---
description: "Audit the Zensical docs site: nav, deploy workflow, CSS and JS assets, and link and anchor integrity."
---

# `techne:docs-site`

Audit and maintain the Zensical-powered documentation site as a build and deploy artifact: nav ordering, deploy workflow, CSS and JS assets, and link integrity across `docs/**/*.md`.

Part of [techne](../plugins/techne.md): `/plugin install techne@techne`.

## When to use

- "Does the site build and link correctly?"
- Adding a new docs page and the nav needs updating.
- Deploy workflow drifted (action version pins, build command, Pages permissions).
- Internal links or anchors are broken after a page rename.
- Assets under `docs/stylesheets/` or `docs/javascripts/` need an audit.
- A shared file (the `main.html` and footer overrides, `reveal.js`, the nav test) changed and every site needs the new copy.

## Usage

Invoke by name in Claude Code:

```
/techne:docs-site
```

The skill covers site mechanics, not prose accuracy. For prose drift (stale CLI commands, wrong paths, outdated config keys in docs), use [`techne:docsync`](docsync.md).

## Visual QA

A build that passes can still look wrong. `visual_qa.py` screenshots a served build and reports what a build cannot see:

```
uv run --quiet --no-project --with playwright==1.63.0 --with axe-playwright-python==0.1.8 --with pillow \
    python plugins/techne/skills/docs-site/scripts/visual_qa.py http://127.0.0.1:8000/<repo>/ --out qa/
```

Serve the build under its repo path, as GitHub Pages does. The script captures every sitemap page in light and dark at 1920, 1280 and 390 pixels wide in Playwright's Chromium and writes one contact sheet per page. It reports wrong-scheme surfaces, sideways scroll, AA contrast failures, broken images, page errors, unrendered markup, hidden sections, social tags written twice, code split inside a token in a table, and a table that scrolls at desktop width. It cannot see a cramped hero or a page that does not say what the project is, so open the sheets and look.

It also checks agent access and theme basics in `zensical.toml`: the `llmstxt` plugin and Copy as Markdown, a description per `llms.txt` entry, and a `media` query on each palette.

## Shared files

The files every sister site carries identically live once, in the skill's `templates/shared/`. Edit them there, then copy them into a site:

```
python3 plugins/techne/skills/docs-site/scripts/sync_shared.py <repo>
python3 plugins/techne/skills/docs-site/scripts/sync_shared.py --check <repo>
```

`--check` writes nothing and exits 1 on drift; [`techne:sisters`](sisters.md) runs it across the fleet. A site's own hand-written copy of a shared file is refused unless you pass `--force`. A site sets `extra.og_image` in `zensical.toml` for its card artwork; the footer's brand mark comes from the shared stylesheet, and its GitHub icon from `extra.social`. The shared stylesheet and script give every site the same table rules (code in a table never splits; a wide table scrolls inside its box), a 1440px layout on wide screens, and a header button that hides the side panels.

A site with a ```mermaid diagram also gets `docs_hooks/`, which draws each diagram to inline SVG while the site builds, so the page never shows the diagram's source and nothing moves when it appears. The SVG follows the site's light and dark colours and reads as a named image to a screen reader. Building it needs Node and Chrome; without them a local build leaves the diagram to the browser, and CI refuses to (`MERMAID_SVG_REQUIRED=1`). The skill's page lists the `zensical.toml` and workflow lines a site needs.

## Figures

A diagram is drawn as a figure that explains itself. Give a node a role and it takes that role's shape, and for device, model and data a colour checked for colour-blind readers in both schemes. A legend under the figure names the roles it draws. One motion shows which way the work flows: a pulse runs along the links in order, once each time the figure scrolls into view, and finishes inside five seconds. With reduced motion the finished figure shows and nothing moves.

```mermaid
flowchart LR
    accTitle: From a voice to captions
    accDescr: The microphone feeds a voice detector, which passes speech to the speech-to-text model; the model writes each line to the transcript log and shows it as captions.
    MIC["Microphone"]:::device --> VAD["Voice detector"]:::process
    VAD -->|speech| STT["Speech-to-text"]:::model
    STT --> LOG[("Transcript log")]:::data
    STT --> CAP["Captions"]:::output
```

The source of that figure:

```text
flowchart LR
    accTitle: From a voice to captions
    accDescr: The microphone feeds a voice detector, which passes speech to the speech-to-text model; the model writes each line to the transcript log and shows it as captions.
    MIC["Microphone"]:::device --> VAD["Voice detector"]:::process
    VAD -->|speech| STT["Speech-to-text"]:::model
    STT --> LOG[("Transcript log")]:::data
    STT --> CAP["Captions"]:::output
```

| Role | Write | Shape | Colour |
|------|-------|-------|--------|
| device | `A:::device` | card, corner cut | blue |
| process | `A:::process` | rectangle | the site's node colours |
| model | `A:::model` | framed box (bars at each side) | orange |
| data | `A:::data` | cylinder | green |
| output | `A:::output` | parallelogram | the site's, heavier outline |
| good, warning, critical | `A:::good` | rounded rectangle | status colours; the label names the outcome |

A shape you write yourself (`A[(...)]`, `A@{ shape: ... }`) is kept. A `%% motion: A B C` line sends the pulse along those nodes only, and `%% motion: none` turns it off. A flowchart with a left-to-right part too wide for a phone is drawn a second time top to bottom, and a narrow screen shows that one, so labels stay at least 12 px and nothing scrolls sideways. The colours live in `figures.css` as `--md-figure-*` tokens, so a site can restyle them in its own stylesheet.

## Prerequisites

This skill reads the `## docs_site` section of `.claude/skill-context.md` for repo-specific CSS file list, JS file list, build command, site URL, and expected action pins. Without that section the skill falls back to generic defaults.

See [Conventions](../conventions.md) for the scaffolding template.

## See also

- [`techne:docsync`](docsync.md): verify prose claims (commands, paths, config keys) inside docs pages.
- [`techne:deslop`](deslop.md): clean up slop in doc prose after a site audit.
- [Conventions](../conventions.md): `## docs_site` section reference.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/techne/skills/docs-site/SKILL.md) holds the full instructions Claude follows for this skill.
