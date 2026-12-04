<!-- budget: 600 words -->
# Lessons for papers

Read with `plain-prose.md` and `paper-quality.md`, which hold the sentence-level and genre rules; these are the lessons those files do not carry.

## Reference to beat

- The target venue's accepted papers, recorded in the paper's `conventions.md` (`paper-quality.md`, "Learn the genre from accepted papers").
- Before calling a draft done, compare it to that reference on title, abstract moves, and how the claim is stated, and say where the new draft falls short.

### explain-every-equation: Every equation has a plain-words meaning

- **Rule:** Give every equation, formula and statistical rule its meaning in plain words where it first appears, and before a talk or an advisor reads it, a sheet of each symbol, why it is there, and a small worked number.
- **Why:** An author must be able to explain every line of their own paper aloud.
- **Since:** 2026-11-05
- **Check:** guidance: whether a sentence explains an equation cannot be computed.

### budget-before-drafting: A length budget before the first sentence

- **Rule:** Declare the budget in the source before drafting; a venue's limit is hard, a self-set budget is a target that may be raised with a one-line reason.
- **Why:** Review rounds only add, so drafts grow past what anyone will read.
- **Since:** 2026-10-20
- **Check:** gate: plugins/graphe/skills/latex/scripts/latex.py#def budget_findings, test: test_latex_over_budget_is_not_submittable

### candidate-is-not-a-decision: A candidate reads differently from a decision

- **Rule:** Mark scaffolding as scaffolding, and never take a limit, deadline or structure from a venue a file merely names until you have checked it was chosen.
- **Why:** A scaffolded venue line was read back as settled and produced a page budget against a limit that did not apply.
- **Since:** 2026-08-15
- **Check:** guidance: a file cannot state whether a line is a plan.
- **Reviewed:** 2026-11-20

### reword-do-not-transcribe: Reword a correction, do not paste it

- **Rule:** Fix the claim in as few words as the sentence needs; the author's explanation is context, and every edit is re-read in its paragraph.
- **Why:** A pasted explanation adds length and can land where it reads as someone else's work.
- **Since:** 2026-11-05
- **Check:** guidance: this is a judgment on each edit.


### connected-paragraphs: Statements live inside paragraphs that say why

- **Rule:** Open every section with what it is for and how its parts connect, give each item in a run of checks or steps its reason before what it does, and never cut a reason or a link to fit a page.
- **Why:** A Registered Report was desk-rejected for reading as lists of statements without context, after a tightening pass cut the clauses that said why.
- **Since:** 2026-12-03
- **Check:** gate: plugins/graphe/_shared/cohesion_check.py#def check_section, test: test_section_vi_shape_is_flagged

### harvest-names-a-lesson: Every outside judgment names its lesson

- **Rule:** A decision, review or grade copied into `VENUE.md` or `FEEDBACK.md`, under a `##` heading that starts with what it is, names its lesson (`Lesson: <slug>`), `Lesson: pending <slug> (owner/repo#N)` while it is in review, or `Lesson: none (why)`.
- **Why:** Feedback filed without a lesson is repeated by the next paper.
- **Since:** 2026-12-03
- **Check:** gate: plugins/graphe/_shared/lesson_link.py#def check_text, test: test_a_harvested_decision_without_a_lesson_blocks

### venue-style-before-upload: Check the venue's own style before uploading

- **Rule:** Before an upload, read the venue's style rules that a compile cannot see (title and heading case, anonymity, required sections) against the PDF.
- **Why:** An accepted paper needed a second upload to fix its title case.
- **Since:** 2026-12-03
- **Check:** guidance: each venue's rules differ, and the venue checklist pass that would read them is not built.

## Retired
