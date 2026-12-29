# Review instructions

## What Important means here

Our reviews use other words. Map them like this:

- **Important** is our Blocking or Should-fix. Blocking: it loses data, opens a security hole, leaks something private, breaks a feature that worked, or the change does not do what it says. Should-fix: a wrong result or a crash on an input that a caller in the repo, or a documented usage, can produce.
- **Nit** is our Minor. Style, naming and refactoring are Nit at most.
- **Pre-existing** is a fault the default branch already has and the change neither worsens nor newly reaches. When the pull request claims to fix exactly that fault, it is Important.

## Evidence

A finding names a `file:line` and shows the fault: a command, a failing test, or the path through the code that leads to it. A guess from a name is not a finding.

## Cap the nits

Report at most five Nits per review, and give the number of the others in the summary.

## Do not report

- Anything CI enforces, such as lint, formatting, types and failing tests
- An input that no caller and no documented usage can produce
- A finding already posted on this pull request

## Ask of every change

- Which exact input reaches each delete, overwrite or force-push, and can it resolve inside the thing being wiped? (class `destructive-op-reachability`)
- Does a path that copies another one also have its guards and their tests? (class `unmirrored-parallel-guard`)
- Does state saved by the last release still load? (class `migration-tolerance`)
- Did the change land on what is registered, shipped or shown, not on an inner copy? (class `unreached-surface`)
- What do empty, missing, zero, first, last and largest inputs do? (class `boundary-input`)
- Does each sentence of the description, each docstring and each `Closes` match the code? (class `claim-code-drift`)
- What makes each new check or test fail? When a test was moved, ported or rewritten, does it still fail on everything the old one caught? (class `vacuous-guard`)
- Can a value that starts with `-` be read as an option? (class `option-injection`)
- When this fails on a user's machine, does the message name the cause? (class `undiagnosable-failure`)
- Do names, addresses, keys or private paths reach a tracked file? (class `ingestion-scrub-not-release-scrub`)

When one of these finds a fault, look for the same fault in the rest of the pull request and name every place in one finding.

## Only in this repo

- Skip `uv.lock`, `quality/results/`, `scripts/mod-types/` and `plugins/graphe/skills/slides/templates/web/vendor/`.
- `plugins/*/skills/**/*.md` is what an agent follows, so read it as code. Two rules that contradict each other, a command that does not run as written, or a step that no role is told to take is Important.
- A phylax hook on `PreToolUse` or `UserPromptSubmit` runs before a tool call or on each prompt: a network call, a walk of a folder or a chain of subprocesses before its trigger is known is Important (class `hot-path-latency`). Every hook has to run on Python 3.9.
- A guard that refuses commands needs a test of harmless commands that look alike (class `over-broad-trigger`).
- A private repository's name anywhere in the change is Important.
- When a skill's behaviour changes, its page under `docs/skills/` says so in the same pull request.
