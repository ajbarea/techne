# techne — Implementation scratchpad

The work in flight right now: current branch, slice, what is done, what is next, how to verify.
Forward plans live in [ROADMAP.md](./ROADMAP.md); finished work lives in git and GitHub. The
cleanup check holds this file to 50 lines.

## Docs-site figures, phase 2 (#528, PR #529) ✅

Merged and deployed 12-07 with bioradio-music#3, pharos#116, keryx#126. Role shapes and
CVD-safe colours, a legend, a phone twin, one pulse; visual_qa checks figures and their
pulse. Live after deploy, 1920 + 390, both schemes, three loads: each figure draws at or before first paint, shift after 600 ms about 0, pulse p95 16.7-16.8 ms (4x-slowed phone too).
Shots: briefing shots/2026-12-07/mermaid-p2-figures. Follow-ups: #530 (drawing cache
pruning), #531 (renderer edge cases), #532 (layout moves for very wide drawings; two
untested guards).
