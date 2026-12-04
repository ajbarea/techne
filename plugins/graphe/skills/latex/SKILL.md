---
name: latex
description: Build a LaTeX document and gate the result on its log, its PDF, and the assignment it answers. Use when a .tex needs compiling, when a build fails and the log needs triage, when checking a draft is finished before submitting it, or when asked whether a PDF built from LaTeX is clean. Covers the engine choice, the gates that catch a document that compiled but is still wrong, and the log-reading traps. Takes precedence over general PDF skills whenever the source is a .tex. Not for markdown (graphe:pdf) or for editing an existing PDF.
disable-model-invocation: false
allowed-tools: Bash Glob Grep Read Edit
---

# LaTeX

`<skill-dir>` is the directory holding this SKILL.md, and `<plugin-root>` is the plugin's root directory, two levels above it.

Before starting, read `<plugin-root>/_shared/lessons/common.md` and `<plugin-root>/_shared/lessons/paper.md`: they hold what past papers taught and name the reference to beat.

Build and gate in one command. Do not go looking for an engine: the decision is
made below and the runner is in this skill.

## Write it plain first

Before drafting or revising the document's prose, read `<plugin-root>/_shared/plain-prose.md`
and write to it: sections that open with what they are for, paragraphs that
say why before what, one claim per sentence inside them, counts rather than
qualities, no restating lines, and every number and summary checked against
its source. A draft that needs a separate concision pass was written in the
wrong register.

Set the length budget before the first sentence, and declare it on one comment
line of the root `.tex`: `% budget: 4 pages`, `% budget: 3000 words`, or both
joined by a comma. Pages count the whole PDF; when the venue limits the pages before
the references, add body pages (`% budget: 7 pages, 6 body pages` for six plus one of
references, `% budget: 9 body pages` when references are free): the body runs over when
the first references heading falls after the first line of the page past the limit, and
several heading-like lines (a head naming the section, a run-on contents list) ask for a
look. Take it from the prompt or venue; a revision takes the original's. A `budget:` comment is a declaration when its spec
opens with a digit, a number word before `page(s)`/`word(s)` (`four pages`), a qualifier
and number (`max 4 pages`, `~1200 words`), a `_` placeholder (`__BUDGET__`), or
stands alone as `none`, `unlimited` or `no limit`; it must then parse, else the gate blocks. Any other `budget:`
comment is ordinary prose. A document with no limit declares `% budget: none`, and the gate
reports its length without asking for one. The *Length* section of the rubric says how to stay inside it.

## Run it

```
uv run --no-project --quiet python <skill-dir>/scripts/latex.py <path>
```

`<path>` is a `.tex`, or a directory holding exactly one file with
`\documentclass`. The script has no Python dependencies; it needs TeX Live and
poppler. Invoke it through `uv run` rather than `python`, which is absent on a
machine that ships only `python3`.

Read the exit code, not the output's tone:

| Code | Meaning |
|---|---|
| 0 | Built and every gate passed. Any `REVIEW` line still needs your eye. |
| 1 | Did not build. One or more `ERROR` findings; everything downstream is hidden. |
| 2 | Built, and the PDF is wrong. `BLOCK` findings, each visible in the output. |

**Never report a build as fine on `latexmk`'s exit code.** It exits 0 on a
document whose every citation resolved to `[?]`. That is why building and gating
are one command here and not two: a separate verify step is a step that gets
skipped on the run where it mattered.

## The gates

| Severity | Gate | Catches |
|---|---|---|
| ERROR | `tex-error` | Anything that stopped the run, with `file:line`. |
| ERROR | `no-pdf` | The run claimed success and wrote nothing. |
| BLOCK | `undefined-cite` | `[?]` in the text. Both spellings: classic `Citation undefined`, and biblatex's own "entry could not be found". |
| BLOCK | `bibliography` | Every biber `WARN` in the `.blg` (a biber `ERROR` is reported as `ERROR`). |
| BLOCK | `undefined-ref` | `??` in the text. |
| BLOCK | `duplicate-label` | Two `\label`s with one name; refs silently point at the last. |
| BLOCK | `missing-glyph` | Characters dropped from the PDF because the font lacks them. Nothing on screen marks the hole. |
| BLOCK | `draft-marker` | `FILL`, `TODO`, `XXX`, `CITATION NEEDED` surviving into the PDF. |
| BLOCK | `unsettled` | The log still asks for a rerun, so cross-references are stale. |
| WARN | `overfull`, `font-substitution`, `package` | Largest five overfull boxes, then a count. |
| REVIEW | `coverage` | Problem headers in the prompt with no match in the PDF. |
| BLOCK | `budget` | The PDF is over the declared budget, or the budget line cannot be read. Pages count the whole PDF; words come from the source through `texcount` (needs it on PATH), bibliography left out, as Overleaf counts. The root and the files it loads by `\input` or `\include` have their `\iffalse` and `comment` blocks left out, which Overleaf's count keeps; files that the `import` or `subfiles` packages load are followed by `texcount` itself, which counts their hidden blocks. |
| REVIEW | `budget` | No budget declared in the root `.tex`, or a declared limit cannot be measured (the PDF's pages cannot be counted or `texcount` is missing for a word limit). When the build failed and left an old PDF, the PDF checks (including the budget) are skipped. |
| REVIEW | `prose` | Patterns from the `prose-patterns` block of `_shared/plain-prose.md`, plus sentences over 40 words. `--no-prose` skips it. |
| REVIEW | `cohesion` | Read from the source: a section split into parts whose opening is under two sentences or 40 words (`no-opening`), and three or more headed blocks in a row where fewer than half give a reason in their first sentence (`bare-run`). A headed block opens with `\paragraph`, or, outside a list, a bold, italic or small-caps run of up to eight words ending in `.` or `:` (`\textbf{Context.}`, `{\bf Context.}`, or a heading macro whose body is such a run). Accepted papers have some of each, so each is a look, not a verdict. `--no-prose` skips it. A document where no `\section` was read (sections loaded by `\import` or `\subfile`) gets an INFO line, not a pass. |
| WARN | `cohesion` | `list-profile`: two of three measures (sections with no opening, sentences inside headed blocks, numbers per sentence) above every accepted paper in `_shared/cohesion-calibration.csv`. Rewrite the flagged sections as connected paragraphs before submitting. |
| BLOCK | `lessons` | A heading in `VENUE.md` or `FEEDBACK.md` beside the source that records a decision, feedback, a grade or reviews, with no `Lesson: <slug>` line naming a lesson in `_shared/lessons/`, `Lesson: pending <slug> (owner/repo#N)` naming the issue or PR that adds it, or `Lesson: none (why)`. A `FEEDBACK.md` with no such heading is one judgment. Only a heading that names how judging works and nothing more ("Review process", "Decision dates", "Grading rubric") is skipped; a lesson under a judgment covers its subsections. Record the lesson with `/techne:lessons`, then name it. |
| REVIEW | `lessons` | A `pending` lesson not yet in `_shared/lessons/` (once it ships, the line BLOCKs until `pending` is replaced by the slug), or a heading that may record a judgment ("Outcomes", "Comments from the editor", a document title) with no `Lesson:` line. Write each judgment under a `##` heading that starts with what it is: Decision, Reviews, Grade or Feedback. |

`--markers`, `--overfull-pt` and `--engine` move the thresholds. Read the
`## latex` section of `<repo>/.claude/skill-context.md` (`bash "<plugin-root>/_shared/skill_context.sh" <target>` prints it) for per-repo marker
words before overriding them.

## Coverage and prose are heuristics and never fail the build

It regexes `Problem|Question|Exercise|Task|Bonus` + a number out of the prompt
and out of `pdftotext` output, then reports what it could not find. A document
that renumbers or rewords its headers trips it while being complete. Report the
`REVIEW` line to the user as something to confirm; do not call the homework
incomplete on the strength of it, and do not suppress it either.

The prompt is auto-detected only when exactly one `*.extracted.md` sits beside
the source that is not the document's own sidecar. Two candidates means it asks
for `--prompt`. Pass it too when the prompt lives somewhere else, such as a
read-only course repo cloned beside the solutions. A repo whose prompts always
live elsewhere should say where in its agent instructions (`AGENTS.md` or
`CLAUDE.md`):

```
uv run --no-project --quiet python .../latex.py 03-assignments/hw1 \
  --prompt ../course-hw-repo/"Homework 1"/main.tex
```

## The toolchain, and why

`# research(2026-09)`

- **latexmk driving local TeX Live pdflatex.** latexmk resolves the pass count
  and calls biber itself. It is what these documents already build under.
- **Not tectonic**, though it is installed and is the better story on paper
  (self-contained, fetches its own packages, reproducible bundles). It ships its
  own biblatex against your system biber, and that pairing breaks on version
  skew often enough to be a known issue class, not an accident
  ([#893](https://github.com/tectonic-typesetting/tectonic/issues/893),
  [#1220](https://github.com/tectonic-typesetting/tectonic/issues/1220)).
  `biblatex-chicago` + biber 2.19 is exactly the combination at risk. Reach for
  tectonic only on a machine with no TeX Live, and expect the bibliography to be
  the thing that fails.
- **Not texlogsieve or texfot**, though texlogsieve is installed and is the best
  of the log summarizers. Both produce prose for a human to read; parsing another
  tool's prose to reach a verdict adds a format to track. The wrapping problem
  they solve is solved upstream instead, below.

## Three things that will look like mistakes

- **`max_print_line=10000` in the build environment.** TeX breaks log lines at
  79 columns, mid-word, mid-filename. Every regex over a raw log is wrong at the
  wrap points, which is the entire reason the log-filter tools exist. Setting it
  unwraps the log at the source. Remove it and the gates start missing findings
  rather than failing loudly.
- **Downstream findings are hidden when the build errored.** A run that died
  wrote no `.aux`, so every `\ref` and `\cite` in the document reads as
  undefined. Reporting that cascade buries the one line to fix. The count is
  still printed.
- **The `.blg` regex is unanchored.** biber prefixes each line with its own
  module trace (`[0] Biber.pm:123> WARN - ...`), so anchoring the severity to
  the start of the line silently matches nothing. That bug shipped once and made
  a missing citation read as a clean build.

## Changing a gate

The regexes are covered by `make test-unit` in the techne repo, against fixture
log text. Add the fixture with the change; every defect in this script so far
has been a misclassification a three-line test would have caught.

## Not this skill

- Markdown in, PDF out: `graphe:pdf`.
- Scaffolding a new paper directory: `graphe:paper`.
