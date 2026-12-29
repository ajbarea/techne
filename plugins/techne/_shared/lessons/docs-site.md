<!-- budget: 400 words -->
# Lessons for docs sites

Read with `common.md`. `SKILL.md` and `references/polish.md` hold the site rules; these are the lessons they do not carry on their own.

## Reference to beat

- [keryx](https://ajbarea.github.io/keryx/), for a hero that holds at 1920 wide and a clear first page.
- Before calling a site done, open it beside the reference at 1920 wide and name one way it is better and one way it is worse.

### no-text-wall: Accurate is not enough; no page is a wall of text

- **Rule:** Open each page with its point in a sentence or two, show it (a figure, table, card grid or live toy) before explaining it, fold depth into tabs or collapsible blocks, and serve every page as Markdown with an `llms.txt` for agents.
- **Why:** A fully accurate research site still read as walls of prose to its owner and gave agents no plain-text way in.
- **Since:** 2026-12-18
- **Check:** guidance: whether prose or a figure carries a point is a judgement; read the page at 1920 beside the reference.

### figure-explains: A figure explains itself

- **Rule:** Draw each diagram with role shapes and a legend, labels of at least 12 px with no sideways scroll at 390 wide, and at most one motion, which shows the flow, ends inside five seconds and leaves the finished figure under reduced motion.
- **Why:** Hand-coloured diagrams scrolled sideways on phones, and an edge crossed a cluster title.
- **Since:** 2026-12-07
- **Check:** gate: plugins/techne/skills/docs-site/scripts/visual_qa.py#not its finished self under reduced motion, test: test_visual_qa_checks_figures_and_their_pulse

### judge-at-1920: Judge a site at 1920 wide

- **Rule:** Run `visual_qa.py` and look at the wide capture, since a layout that passes at 1280 can break at 1920.
- **Why:** A hero passed at 1280 and 390 wide and broke at 1920.
- **Since:** 2026-10-08
- **Check:** guidance: the script captures 1920 wide; a person reads the capture.


### project-pages-root-link: A project site's root link keeps its base path

- **Rule:** Link the home page with the site's base URL, never a bare `/`, which leaves the project path on a GitHub Pages site.
- **Why:** A bare root link bounces a visitor to the owner's user site.
- **Since:** 2026-05-26
- **Check:** guidance: what a link should resolve to depends on the site's configured root.
- **Reviewed:** 2026-11-20

## Retired
