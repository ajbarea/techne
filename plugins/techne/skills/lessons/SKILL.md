---
name: lessons
description: Read, add or retire a decided quality lesson so a correction carries forward to the next deck, paper, video, docs site or app. Use before building or restyling a web app or a project's user-facing surface, when the owner corrects how something looks or reads ("from now on", "that was wrong", "make sure we remember this"), or when asked which lessons apply. Slides, papers, docs sites and videos load their own lessons at the start of the work; this is the way in for an app's UI and the way to record a new lesson.
---

# Lessons

`<plugin-root>` is the plugin's root directory, two levels above the directory holding this SKILL.md.

A lesson is a decision that made the work better, kept so the next piece starts ahead. Lessons live in `_shared/lessons/`, one file per surface, and each skill loads only its own: `common.md` for all, then `slides.md`, `paper.md` or `vids.md` (graphe), `docs-site.md` or `project.md` (techne).

## Read them

For an app or a project's user-facing surface, read `<plugin-root>/_shared/lessons/common.md` and `<plugin-root>/_shared/lessons/project.md` before starting, then open that file's reference to beat and name one way the new work is better and one way it is worse before calling it done.

## Who changes them

The lesson files belong to the techne repository, `ajbarea/techne`, and change only through a pull request there: never edit the installed plugin cache, which an update overwrites. Before adding or retiring a lesson, check that the user maintains it: `gh repo view ajbarea/techne --json viewerPermission` must print `ADMIN`, `MAINTAIN` or `WRITE`.

- If it does not, or `gh` cannot tell, change no lesson file and open no pull request. Write the rule and its why in one or two lines (a lesson that no longer fits the project gets a line saying what to do instead) and, if the user agrees, add them to the instruction files the project's agents load at the start of every session. Here "a `CLAUDE.md`" means any of `CLAUDE.md`, `.claude/CLAUDE.md` and `CLAUDE.local.md` in the project root or a directory above it, other than `~/.claude/CLAUDE.md`, and "an `AGENTS.md`" one from the Git root down to the project directory, the span Codex and Copilot CLI read (one above the Git root counts as none). Codex reads `AGENTS.override.md` instead of `AGENTS.md` when both sit in one directory, so wherever the rule goes into an `AGENTS.md` that has an override beside it, it goes into the override too:
  - Neither an `AGENTS.md` nor a `CLAUDE.md`: create `AGENTS.md` at the Git root, which Claude Code (v2.1.277 and later), Codex and Copilot CLI all read.
  - An `AGENTS.md`, and either no `CLAUDE.md` or one that loads it, by an `@` import whose path resolves to that file (`@AGENTS.md` from the root, `@../AGENTS.md` from `.claude/`) or by a symlink: `AGENTS.md`. A `CLAUDE.md` that only says in words to read `AGENTS.md` does not load it, and an import kept only in a gitignored `CLAUDE.local.md` loads it for that user alone, so for everyone else the next case applies.
  - Otherwise: the `CLAUDE.md` the user keeps for the project (for a lone `CLAUDE.local.md`, that file, or offer it an `@` import that resolves to `AGENTS.md`), which Claude Code reads in place of `AGENTS.md`; and `AGENTS.md` too, created at the Git root when there is none, since Codex reads `AGENTS.md`, not `CLAUDE.md`, unless its config names other fallback files.

  Never create a `CLAUDE.md` where an `AGENTS.md` applies without an `@` import that resolves to it: by default Claude Code then reads the `CLAUDE.md` instead.
- Otherwise use a clone (`gh repo clone ajbarea/techne` if there is none) and a worktree on a new branch; paths below are relative to its root.

## Add one

Do this at the moment of the correction, in the same turn, instead of writing a memory note or a recap.

1. Pick the surface file. A lesson about every surface goes in `common.md`, kept identical in `plugins/graphe/_shared/lessons/` and `plugins/techne/_shared/lessons/`.
2. Add one entry at the top of the file's list, in this shape:

   ```
   ### slug: Short name

   - **Rule:** One line, in the general form, that the next agent can act on.
   - **Why:** One line.
   - **Since:** YYYY-MM-DD
   - **Check:** gate: <path>#<identifier>, test: test_name or guidance: <why it cannot be computed>.
   ```

   A review pass later adds `- **Reviewed:** YYYY-MM-DD` as a fifth field (see [Review the set](#review-the-set)).

3. Prefer a gate. If the rule can be computed, add it to the relevant checker with a test, and name both in **Check**. `tests/test_lessons.py` fails a gate whose named test never mentions it.
4. The file is public. State the general rule: no teammates' names, private incidents, course details or unpublished results. A fact only one repo cares about goes in that repo's `.claude/skill-context.md`.
5. Raise the file's `budget` line only if the words are needed, or merge entries. In the clone, run `make test-unit` before opening the pull request.

The installed copy updates on the next plugin update.

## Review the set

Lessons are pruned as well as added. The cleanup check (`_shared/cleanup.py`, `rules` part, sisters check 19) flags a lesson whose newest **Since** or **Reviewed** date is over 90 days old. For each one: if a gate now enforces it, or the code makes it obvious, retire it (below); if it still catches mistakes, add `- **Reviewed:** YYYY-MM-DD` as its last field. A rule set that only grows trains the next agent to skim it.

## Retire one

When a later decision supersedes a lesson, delete its body and leave one line under `## Retired` in the same file: `- \`old-slug\`, retired YYYY-MM-DD by \`new-slug\`: what changed.` Git keeps the body; the line stops the next agent from reintroducing it. A retired line that names a slug no live lesson has fails the test.

## Not this skill

- Reviewing code for a bug class: `techne:elenchus`, which has its own catalog.
