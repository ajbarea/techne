---
description: "Keep one GitHub Projects board of every repo's work by stage: Idea, Issue, In PR, Merged, Live. Show it, sync it, add ideas, mark deploys Live, and file new issues and PRs automatically."
---

# `techne:board`

One GitHub Projects board for the work of every repo you own, by stage: **Idea**, **Issue**, **In PR**, **Merged**, **Live**. It answers "what state is X in" without opening each repo.

Part of [techne](../plugins/techne.md): `/plugin install techne@techne`, then `/techne:setup`.

## When to use

- "What state is the export fix in?" / "What's merged but not live?" / "Show the board."
- After a deploy: mark the PR **Live**.
- An idea worth tracking before it becomes an issue.
- Setting the board up, or filling it from recent work.

## Why

GitHub's own auto-add workflow is limited to one repository per workflow, and a project can have one such workflow on GitHub Free and five on Pro or Team ([GitHub docs](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/adding-items-automatically)). Every Claude Code session loads techne, so techne files the items instead.

## Setup

1. Give gh the `project` scope: `gh auth refresh -h github.com -s project`.
2. `/techne:board init` with a title. It creates the board when the owner has no open project with that title, sets the Status options to the five stages, and prints the table to add to `~/.claude/techne.toml`:

   ```toml
   [board]
   owner = "your-login"
   number = 1
   ```

   It refuses when items still use a Status option it would remove.
3. Set two built-in workflows by hand, since GitHub's API cannot change them. On the board, open the menu (...) at the top right, then **Workflows**. For **Item closed** and then **Pull request merged**: click it, click **Edit**, set Status to **Merged**, then **Save and turn on workflow** ([GitHub docs](https://docs.github.com/en/issues/planning-and-tracking-with-projects/automating-your-project/using-the-built-in-automations)).
4. `/techne:board sync` to fill the board from recent work.

## Usage

| Command | What it does |
|---|---|
| `show` | The board grouped by Status in stage order, one line per item: `repo#n title`, or a draft's title. |
| `sync [--days N]` | For each repo pushed to in the last N days (default 14): adds open issues as Issue, open PRs as In PR and PRs merged in the window as Merged, and moves items already on the board whose state changed, including issues closed in the window (Merged). It looks back to its last good run when that is longer ago than N days, at most 60 days, and as far when there is no good run on record, so work missed while syncs failed is caught up. An item that is archived, or Live when the run looks it up, is never moved; a card set to Live while a sync runs can still be overwritten. Prints counts. |
| `idea "<title>" [--body text]` | Adds a draft item as Idea. |
| `live <url>` | Sets an issue or PR to Live, adding it first if needed. |
| `init --title T [--owner O]` | Creates and configures the board, and prints the `[board]` table. Edits no file. |

## Size and API cost

`sync` asks GitHub about the issues and PRs it found, 100 at a time, instead of listing the board, so a run costs the same on a board of 100 items and of 50,000 (the most [a project can hold](https://docs.github.com/en/issues/planning-and-tracking-with-projects/managing-items-in-your-project/archiving-items-from-your-project)). Reading for a sync over 14 recently pushed repos takes 100 of the 5,000 points [GitHub's GraphQL API](https://docs.github.com/en/graphql/overview/rate-limits-and-query-limits-for-the-graphql-api) gives a user each hour, and each write is one more request. `show` reads the whole board, at one point per 100 items.

One run writes at most 80 times (an add is two writes, a move one), because GitHub allows 80 content-creating requests a minute and 500 an hour. Moves come first, and the output says how many are left for the next run. The first sync, or one after a long outage, can take many runs. A sync is good when nothing failed and nothing is left; its time is kept in `~/.local/state/techne/`. A listing GitHub or gh cut off is a failure, never a short answer. A repo that lost the connection is read once more. What still failed is printed and left to the next run, and the run fails only when the last good sync is over an hour old. When GitHub refuses for a rate limit, the run stops at once, fails, and prints how long to wait. It also stops when five writes in a row fail for the same reason.

## The hook

With a `[board]` table, a `PostToolUse` hook runs after each Bash command that starts with `gh`. When the command was `gh issue create` or `gh pr create` (or their alias `new`), or a `gh api` POST to `repos/<owner>/<repo>/issues` or `/pulls`, it adds each issue or PR the command created in a repo of the board's owner, with Status Issue or In PR. It reads only what gh prints for a created item: a line holding nothing but the URL, or the `html_url` of a `gh api` JSON response. A URL quoted in a body or a listing is left alone. An item already on the board keeps its Status, so a Merged or Live item is never moved back.

It never blocks or fails the command, and bounds its gh calls to 8 seconds. On success it prints nothing. On failure it adds one line of under 300 characters to Claude's context, such as `board: could not add <url> (gh token lacks the 'project' scope; the user runs: gh auth refresh -h github.com -s project)`. The board's project, field and option IDs are cached in `~/.cache/techne/` and looked up again when they go stale.

The hook reads `~/.claude/techne.toml` with Python's `tomllib`, so it needs python3 3.11. Below 3.11, or when the file cannot be read or is not valid TOML, it does nothing; `/techne:board show` names the error.

## Source

[SKILL.md](https://github.com/ajbarea/techne/blob/main/plugins/techne/skills/board/SKILL.md)
