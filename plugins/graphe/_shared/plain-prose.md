# Plain prose

Canonical cross-skill rubric for documents people read: papers, proposals,
reports, slides and their scripts. Loaded before drafting by `/graphe:latex`,
`/graphe:pdf`, `/graphe:paper` and `/graphe:slides`, and checked by
`/graphe:paper-review`. Update this file, not the skills.

Write the plain version the first time. A draft that needs a separate
"concise pass" was written in the wrong register.

The test for every sentence: does a reader learn something from it that no
other sentence tells them? If not, cut it. Why a step is there, and how it
follows from the last one, is something the reader learns: a clause that says
so passes the test.

## Sentences

- **One claim per sentence, inside a paragraph.** Split a sentence that carries
  two, then check that the pieces still read as one argument: each sentence
  opens with something the reader already has (the last sentence's subject,
  *this*, *so*, *because*). Short claims with nothing linking them read as a
  list of statements, not as prose.
- **Plain verbs.** "describes" not "characterises", "use" not "leverage" or
  "utilize", "helps" not "facilitates".
- **Lead with the fact.** No throat-clearing ("It is worth noting that", "It
  should be emphasized").
- **No closing aphorisms.** A line that restates the paragraph as a maxim adds
  nothing the paragraph did not say.
- **No commentary on your own text** ("the paper's least comfortable
  observation", "the interesting shape of the result", "the honest framing").
  State the observation.
- **Name the count, not a quality.** "Stopped the attack 2 of 5 times", not
  "resisted the attack more often".
- **No em-dashes.** Use a comma, a colon, parentheses, or two sentences.
  Hyphens in compounds and en-dashes in ranges stay.

| Before | After |
| --- | --- |
| That inference holds only if the checker fails loudly whenever it cannot do its job, which is a property it has to be given rather than one it has by construction. | That is safe only if the checker fails loudly whenever it cannot do its job, and a checker behaves that way only if it was built to. |
| The correction was applied everywhere except where the cache was covering, which is to say everywhere it was needed. A cache asserts that an old answer is still valid, and changing the question invalidates it silently. | The fix applied everywhere except where the cache covered, which was exactly where it was needed. |
| The middle group yields to the obvious discipline. | The middle group yields to a simple practice. |
| At equal parameter count, the more expressive encoding resisted the attack more often than the deeper trainable block. | At 28 parameters, more encoding layers stopped the attack 2 of 5 times; more trainable layers, 0 of 5. |

## Paragraphs and sections

Short sentences live inside connected paragraphs, and paragraphs inside
sections that say where they are going. Write these first; the sentence
rules then tighten them.

- **A section opens with what it is for and how its parts connect**, in at
  least two sentences and 40 words, before its first subsection, run-in head
  or list.
- **A paragraph opens with what it is for.** Its first sentence tells the
  reader why the rest follows.
- **In a run of checks, steps or threats, each item says why before what.**
  "A model that cannot learn its own data cannot show transfer, so each model
  must beat the base model" is an item; "Each model must beat the base model"
  is a statement with no context.
- **A list holds short parallel items.** An item that needs two sentences is a
  paragraph; write it as one.
- **Tightening keeps the reason and the link.** A clause that says why or ties
  two sentences together is not padding. When a page limit forces a cut, cut a
  claim, not its reason.

`/graphe:latex` reports sections with no opening and runs of headed blocks
that give no reason (`REVIEW cohesion`), and warns when a whole document reads
as lists compared with accepted papers (`WARN cohesion`, `list-profile`).

| Before | After |
| --- | --- |
| These checks run before the comparison is read. *Positive control:* each model must beat the base model on its own data. *Leakage check:* the near-duplicate rate must lie below 2%. | Before the comparison is read, two checks test the apparatus, so that a result cannot come from a broken pipeline. *Positive control:* a model that cannot learn its own data cannot show transfer, so each must beat the base model on that data. *Leakage check:* a test item that nearly copies a training item rewards memorization, so the near-duplicate rate must lie below 2%. |

## Claims

Style was the smaller half of what went wrong. Check each of these against the
source, not against the draft.

- **Every number traces to its source**: the code, the data file, the run log.
  A parameter count must count what the code counts.
- **A description of a method matches the code that runs it.** "Repeated r
  times, alternating with l layers" and "each followed by l layers" give
  different parameter counts.
- **A summary of a cited paper matches its full text**, not its abstract or
  your memory of it. Qualifiers get lost first ("under an underparameterized
  attacker", "a weak privacy breach").
- **"Consistent with X" only when the setups match.** Otherwise say which way
  the result points and how the setup differs.
- **Promise only what the time allows.** A proposal separates what the report
  will answer from extensions, in order, and states the scope limit.

## Structure

- A manuscript for a venue has the sections that venue expects. An IEEE or ACM
  paper without Related Work or References is incomplete however clean the
  prose is.
- Every section earns its place. A deliverables line the prompt requires stays;
  a biography nobody asked for goes.

## Length

The sentence rules cannot see a document that says each thing three times.

- **Set the budget before drafting**, from the prompt, the venue, or, for a
  revision, the original. Declare it on one comment line of the source:
  `% budget: 4 pages` in LaTeX, `<!-- budget: 1200 words -->` in markdown,
  or both limits joined by a comma; add `6 body pages` when the venue limits the
  pages before the references. A document with no limit declares
  `budget: none`. The latex and pdf gates block a PDF over it and ask for one
  when none is declared.
- **Say each result once.** Other sections point to it. Only the abstract and
  the conclusion restate the main result.
- **A revision cuts as much as it adds.** A point a reviewer says "would help",
  or asks for "briefly", gets a sentence, not a section.
- **A correction edits the sentence it corrects.** A review finding that needs
  a caveat changes the existing sentence instead of adding one.
- **Evidence stays in the repo.** Logs, run tables and diffs stay in the
  evidence files; the document states the claim and names its source.
- **A response letter** opens with a summary of changes, one line each. Each
  answer gives the change and where it is in one to three sentences, with
  reasons only where nothing changed. A point several reviewers raise is
  answered once; the other answers point to it.
- **Every review of a document also lists cuts**: the sentences that repeat
  another or that nothing requires, never the clause that says why or links a
  sentence to the one before. A reviewer that only asks for caveats
  grows the document every round, so a reviewer's brief includes this section.

## Mechanical patterns

Read by `_shared/prose_check.py`, which the latex and pdf gates run, together
with the *Modern LLM tells* section of `_shared/hate-words.md` (reported as
`llm-tell`). Vocabulary belongs in that glossary; this block holds the
document-level patterns. Each line is `name | regex`, matched
case-insensitively. Hits are `REVIEW` findings: a
candidate for the eye, never a verdict. The em-dash pattern skips, case-sensitively,
the ones IEEEtran sets after "Abstract" and "Index Terms". In markdown, `---`
between words counts too, since Typst's smart punctuation sets it as one. A pattern belongs here only when a hit
is almost always a line to rewrite.

```prose-patterns
em-dash | (?-i:(?<!Abstract)(?<!Index Terms))\u2014
throat-clearing | \b(it is|it's) (worth noting|important to note|worth mentioning)\b|\bit should be (noted|emphasi[sz]ed)\b
self-commentary | \b(least|most) comfortable observation\b|\bthe (honest|interesting) (framing|shape)\b|\bthe direction of the error is\b
ornate-verb | \b(leverag|utiliz|utilis|facilitat)(e|es|ed|ing)\b
filler | \bin order to\b|\bthe fact that\b|\bserves to\b|\bplays? an? (key|crucial|vital|pivotal) role\b
stacked-hedge | \b(may|might|could) potentially\b
```

Sentences longer than 40 words are reported too, as `long-sentence`.
