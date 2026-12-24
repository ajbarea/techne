# AI-slop hate-word glossary

Canonical cross-skill list. Referenced by `/techne:deslop`, `/techne:reslop`, `/techne:docsync`.
The *Modern LLM tells* section is also read by the graphe plugin's `prose_check.py` for the latex, pdf and slides gates.
Update this file, not the individual skills.

Each section is a **candidate generator**, not a verdict — a hit only starts
the conversation. Always filter against the Keep rules of the skill that's
using the list. "Holistic" in a paper about holistic grading is fine; "holistic
solution" in a docstring is slop.

## Field vocabulary (never flag)

Words the maintainer's lab writes, in any paper, draft or thesis. They are normal in
the field, so no section below may match one, and `tests/test_prose_check.py` fails if
one comes back. A lab text that uses a listed word moves that word here.

- `safety`, `safe`, `robust`, `robustly`, `robustness`, `trustworthy`, `trustworthiness`, `trust`
- `secure`, `security`, `reliable`, `reliability`, `resilient`, `resilience`
- `comprehensive`, `state-of-the-art`, `modern`, `up-to-date`, `synergy`
- `crucial`, `paramount`, `delve`, `delves`, `harnessing the power`, `potentially`
- `leverage`, `leverages`, `leveraged`, `leveraging`, `facilitate`, `facilitates`, `facilitated`, `facilitating`
- `utilize`, `utilizes`, `utilized`, `utilizing`, `utilization`, `utilise`, `utilised`
- `vital`, `out-of-the-box`, `out of the box`, `production-ready`, `with ease`, `LLM`

## Marketing / hype padding

- `elegant(ly)?`, `holistic`
- `powerful`, `blazing(ly)?`, `lightning[- ]fast`, `battle[- ]tested`
- `enterprise[- ]grade`, `industry[- ]standard`
- `seamless(ly)?`, `effortlessly`, `painlessly`
- `cutting[- ]edge`, `next[- ]generation`
- `future[- ]proof` (unless the code provably is)
- `game[- ]?chang(er|ing)`, `revolutionary`, `transformative` (as adjectives for your own code)
- `unlock(s|ing)? the (power|potential)`, `unleash(es|ing)?`

## Modern LLM tells

Phrasings that almost never come from a human writing terse code comments —
they're the stylistic fingerprint of a chat assistant having padded the answer.
Easy to grep for, high signal.

- `tapestry`
- `meticulous(ly)?`
- `pivotal` (as hedge emphasis in prose)
- `navigat(e|es|ing) the (complexit(y|ies)|landscape|nuances|intricacies)`
- `in the realm of`, `in the world of`, `in today'?s .* world`
- `it'?s no secret that`, `it goes without saying`, `needless to say`
- `testament to`, `stands as a testament`
- `dive deep`, `deep dive` (as section framing)
- `not just \w+, but \w+`, `it'?s not just about \w+, it'?s about \w+` (antithesis pattern)
- `ever[- ]evolving`, `ever[- ]changing`, `rapidly evolving`
- `nor\b` (any use; recast as two plain clauses)
- `(happy|glad|willing|more than happy) to (walk|talk|explain|go over|step) (\w+ )?(through|over|it|this|them)`, `(happy|glad|willing) to (go|run) (\w+ )?through`, `(happy|glad|willing) to take (you|him|her|them|everyone) through`, `(happy|glad) to (meet|hop on a call|chat|present|demo)` (volunteering the user to explain live what the message itself can say, in any channel: email, chat, DM; "let me know if you have questions" and "feel free to reach out" are fine)

## Unsupported quantitative / comparative claims

Numeric performance or scale claims without measurement backing. The source of
truth is **repo-specific** — the invoking skill injects it via `.claude/skill-context.md`
under `slop_ground_truth`. A grep hit here is a *candidate*: the claim is fine
if it cites a measurement from that source, slop if it floats as marketing
prose.

- `\d+\s*[x×]\s*(faster|speedup|slower|speed[- ]?up)`
- `\d+%\s*(faster|improvement|reduction|less|more|quicker)`
- `sub[- ]?(millisecond|microsecond)`, `near[- ]?zero overhead`, `no overhead`
- `scales? to \d+`, `handles \d+\+?\s*(clients|users|requests|workers)`
- `O\(\s*\d\s*\)` or `linear[- ]time` in narrative prose
- `orders? of magnitude` used as a claim (rather than about a measured log scale)

Resolution for each real hit:

1. Link to the specific measurement from the repo's `slop_ground_truth` (name the file + function if possible).
2. Replace with the measured number, scoped to what was measured.
3. Delete the claim if neither fits.

## Temporal / versioning rot

- `best[- ]practice` (e.g. "based on April 2026 best practice")
- `as of 20\d\d`, `latest version`, `current(ly)? recommended`

## Planning / task-context rot

- `PHASE ?\d`, `Phase [0-9A-Z]`, `Step \d of \d`, `Part [IVX]+`
- `TODO\((?:copilot|gpt|gemini|claude|cursor)`
- `added for (?:issue|ticket|pr) #\d+`, `fix for the .* bug`

## Self-referential AI framing

- `AI (?:assistant|debugger|debug)`
- `for (?:model|AI) consumption`
- `designed so an? (?:AI|assistant|model)`
- `AI-DEBUG`, `AI HINTS?`

## Verbose verbs (replace with simpler)

- `encapsulat(es?|ing)` → hold / wrap (when overused)

## Hedging / filler docstring prose

- `it's important to note`, `it is worth noting`, `please note that`
- `in summary`, `under the hood`, `at a high level`
- `we might want to`, `in some cases this could`
- `needless to say`, `as mentioned earlier`

## Narrative WHAT-comment patterns

Flagged manually — greppable but high false-positive rate:

- `# Now we ...`, `# Then we ...`, `# Finally ...`
- `# This (?:function|method|class) ...` (often restates the signature)
- `# Return the ...` when the return type is already declared
- Bullet lists in docstrings that only repeat argument types
