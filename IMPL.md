# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Next: Mermaid phase 2, talk-deck-quality figures (techne#488 follow-on)

**Phase 1 done 12-05:** build-time SVG renderer (#522), lint-exclude check + extension-list
guard (#525); keryx#122 (+#124), pharos#115, bioradio-music#2 merged and deployed. Live,
1920 + 390, both schemes: source never shows (was up to 1.4 s), diagram at 0.24-0.59 s (was
1.1-1.3 s), diagram layout shift 0 (was up to 0.124). Remaining CLS is the web-font swap,
#521. Shots: briefing shots/2026-12-05. pharos and bioradio-music main IMPL.md still carry
the branch section: rewrite it in each phase-2 PR.

**Phase 2 (AJ 12-02 brief, in the briefing queue line):** per-site visual system from each
site's palette tokens, CVD-safe categorical colours, node shapes by role, labels readable at
390, one explanatory motion per figure (CSS on the inline SVG, `view()` timeline behind
`@supports`, else IntersectionObserver; final state with no motion under reduced-motion),
figure system as a docs-site template + visual-QA checks (reduced-motion final state, frame
time). Load /techne:lessons for the docs-site surface first.
**Leads (researched 12-05):** D2's dark theme follows `prefers-color-scheme` only, not
Zensical's palette toggle (d2lang.com/blog/dark-mode, terrastruct/d2#1803), so post-process
the Mermaid SVG with `--md-mermaid-*` tokens rather than switch languages;
stroke-dashoffset draw on `view()` (webkit.org/blog/17101, MDN scroll-driven timelines).
**Figures to fix:** bioradio's edge crosses the "Real-time Bridge" cluster title; pharos's
disclosure flow is wider than 390 and scrolls sideways (wants a phone-first layout).
**Measure with:** Playwright PerformanceObserver layout-shift with sources, a per-frame
source/diagram visibility log, 1920 + 390, light + dark, three loads per page (one network
outlier seen in 12); the method is in #522's Method section.
