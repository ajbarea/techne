---
name: paper-review
description: "Run a pre-submission novelty and reviewer pass on a draft research paper, grounding every verdict in prior work retrieved this run: whether its contributions are actually new, what related work it misses, whether its claims hold up, whether its own citations are real, and whether it overlaps a lab or co-author line that must be disclosed. Use when a draft is nearing submission: \"review my paper for novelty\", \"is this contribution novel\", \"novelty check before submitting\", \"what related work am I missing\", \"verify my citations are real\", \"paper-review\" followed by a paper name. Advisory only; never edits the paper."
disable-model-invocation: false
allowed-tools: Bash Glob Grep Read Edit WebSearch WebFetch Agent
---

# Paper Review

`<plugin-root>` is the plugin's root directory, two levels above the directory holding this SKILL.md.

Before starting, read `<plugin-root>/_shared/lessons/common.md` and `<plugin-root>/_shared/lessons/paper.md`: they hold what past papers taught and name the reference to beat.

## Overview

A pre-submission **novelty + reviewer pass** that grounds every judgment in a *retrieved* paper.
Naive LLM review asserts novelty from memory and invents citations; this skill retrieves real
prior work, quotes it, and cross-checks the draft's bibliography — then surfaces (without
adjudicating) any overlap with a lab or co-author line that has to be disclosed.

**Core principle:** a novelty claim is only as good as the paper it is checked against. Every
verdict cites a record retrieved this run with a verbatim snippet, or it is marked
**unverified** — the analogue of `graphe:paper`'s "never hand-type a result number".

## When to use

- A first-author draft is approaching submission and needs a distinctness + related-work check.
- "Review `<name>` for novelty", "what am I missing", "is C2 actually new".
- NOT for copy-editing prose; NOT for a paper with no stated contributions yet (scaffold first
  with `graphe:paper`).

## Inputs

- `<name>` — the paper directory under `papers/` (e.g. `velocity-fl-systems`), or a path to
  a `.tex`.
- `--from <repo>` (optional) — the source code repo; grounds quantitative claims against its
  harvest output.

## Config

Read `## paper-review` from `<repo>/.claude/skill-context.md` (`bash "<plugin-root>/_shared/skill_context.sh" <target>` prints it): `lab_line` (overlap source of
truth, default `LINEAGE.md`), `retrieval` (default OpenAlex + web; Semantic Scholar only if
`S2_API_KEY` is set; save it with `/plugin configure graphe@techne`, or export it in the shell), `mailto` (OpenAlex polite pool, default `git config user.email`; the script reads it from `OPENALEX_MAILTO`), `report`
(default `papers/<name>/novelty-review.md`, or `<stem>.novelty-review.md` beside a `.tex` path). Sensible defaults if absent.

## Procedure

`<name>` may also be a path to a `.tex` outside `papers/` (a course manuscript, say); then
skip the `LINEAGE.md` overlap step unless a lab line is configured. Refuse if neither exists.
Locate the root `.tex` (`main.tex` under `papers/`) and its `\input` files. Then run a
mandatory citation-integrity gate, then OpenNovelty's four-phase pipeline (arXiv 2601.01576):

0. **Citation integrity (MANDATORY — do this first).** Before assessing novelty, verify the
   draft's *own* citations are real. Extract every `\cite` key and its `references.bib` entry (or its
   `\bibitem` in a `thebibliography` block);
   verify each against an authoritative record — arXiv ids via the arXiv API, DOIs / venues via
   OpenAlex or DOI content-negotiation. See [citation-verify](references/citation-verify.md).
   Confirm the id/DOI resolves to the *same* paper (title match), with correct authors and year,
   and read the abstract to check any claim the draft makes *about* that work ("parameter-free",
   "first to"). A fabricated id, a mismatched title, or an unsupported claim-about-a-paper is a
   **stop-ship** finding — fix or flag it before anything else. A single wrong citation sinks the
   paper.

1. **Extract claims.** Parse `main.tex` for the title, abstract, and stated contributions (the
   `% (C1) …` or `\item` list after "Our contributions" / "In this paper"). Collect flag-claims:
   `first`, `novel`, `outperforms`, `state-of-the-art`, and any `N×` / `N%` number. Show the
   extracted contribution list to the user to confirm or edit before retrieving — the claims
   drive everything downstream.

2. **Retrieve.** Per contribution, build a focused query from its noun phrases and search
   OpenAlex; collect {title, year, DOI, abstract}. Rank by relevance; web-search fills gaps. Log every query. See [retrieval recipes](references/retrieval.md).
   Retrieval script: `<plugin-root>/_shared/scholarly.py`. Run it as
   `OPENALEX_MAILTO=<mailto> uv run --no-project --quiet python <script> ...` with the configured
   mailto (default `git config user.email`).
   **Only derived keyword queries leave the machine — never the paper text** (drafts are private,
   often double-blind).

3. **Compare** — each contribution against its top candidates. Ground every judgment in a
   verbatim snippet from the retrieved abstract. Classify: novel / incremental / overlaps-with
   [cite]. A verdict with no retrieved record + snippet is **unverified**, never a confident
   assertion.

4. **Synthesize** into the configured report from
   [the template](templates/novelty-review.md.tmpl):
   - **§0 Citation integrity** — each cited work → verified (source) / mismatch-fixed /
     **stop-ship**; stop-ship findings first. No fabricated or mischaracterized citations.
   - **§1 Novelty** — per contribution: verdict + closest prior work (cited + snippet) + what is
     distinct.
   - **§2 Related-work gaps** — retrieved papers absent from `references.bib`, or from the
     `thebibliography` block of a bare `.tex` (cross-check DOIs
     and titles per the recipe). The closely-related work the author overlooked.
   - **§3 Claim-support** — each flag-claim → supported / unsupported / overclaim. First-ness
     from retrieval; quantitative claims against the `--from` repo's harvest output (else flag
     "verify against source"). Then the checks in the *Claims* section of
     `<plugin-root>/_shared/plain-prose.md`: every number against the code or data
     that produced it, every method description against the code that runs it, every summary
     of a cited paper against its full text where it is open access (qualifiers are lost in
     abstracts), "consistent with X" only where the setups match, and a proposal's promises
     against what the time allows.
   - **§3c Quality** per `<plugin-root>/_shared/paper-quality.md`:
     every-sentence test (list sentences that help no venue review criterion and no required
     element, and every result stated in more than one place outside the abstract and
     conclusion; propose cut or merge, never apply); length against the budget the source
     declares (the *Length* section of `<plugin-root>/_shared/plain-prose.md`); comparison against `conventions.md` (titles,
     abstract length, RQ phrasing, section order, tense) or, if absent, against the venue's
     accepted papers; integrity guards (ethics or IRB claims with no written determination,
     numbers from data without permission, a "not in a published figure" promise broken
     anywhere); registered-report tense and no results in the abstract; claim sentences that
     read as assistant-written. Run `python <plugin-root>/_shared/cohesion_check.py <main.tex>`
     and report each `cohesion` finding with a rewrite: a section with no opening gets one
     that says what it is for and how its parts connect, and a run of bare heads gets each
     item's reason put first; a `list-profile` line is a stop-ship finding until the flagged
     sections are rewritten. If `CUTS.md` exists, audit it against the call's required
     elements and flag any cut that removed one, or a reason or a link between sentences. Reviewer lenses (a skeptical reviewer, the
     venue's criteria, the advisor) are used to find real weaknesses; report a finding only
     if fixing it makes the paper clearer, more rigorous or more concise.
   - **§3b Structure.** The sections the target venue expects. A manuscript with no Related
     Work or no References is a stop-ship finding, however clean the prose.
   - **§4 Lab-overlap — surface, do not adjudicate.** Parse `lab_line`; list adjacent lab papers
     and which draft claims overlap; emit the COPE disclosure checklist. **Never render a
     too-close / go-no-go verdict** — that boundary is the author's and advisor's to agree.
   - **§ Provenance** — every query and the records it returned, re-runnable.

Report the path + a one-line summary (N contributions, M novel / K overlaps, P uncited gaps,
lab-overlap: needs-discussion). **Never edit the paper** — this pass is advisory.

## Common mistakes

- **Inventing or half-remembering a citation.** A fabricated reference is worse than none. If a
  search did not return it, do not cite it.
- **Eyeballing the bibliography.** §2 gaps come from parsing `references.bib` (DOIs + titles) and
  comparing to the retrieved set — not from guessing what is already cited.
- **Relying on keyless Semantic Scholar.** It returns `429`. OpenAlex is primary; S2 only with a
  key, saved with `/plugin configure graphe@techne` or exported in the shell.

## Why this skill is careful

The output is one advisory artifact — `novelty-review.md` — and it never touches the draft. Its
value is that every line can be checked: a cited paper, a quoted snippet, a logged query. Sibling
of `graphe:paper`, which scaffolds the draft this one reviews.
