# techne

techne is a Claude Code plugin marketplace (`ajbarea/techne`). Each plugin is installed on its own. This file is for an agent that lands on the repository, either to use the plugins for a user or to change them.

Docs for agents: <https://ajbarea.github.io/techne/llms.txt> lists every page with a description, and <https://ajbarea.github.io/techne/llms-full.txt> holds them all in one file. Any docs page has a Markdown copy at the same URL ending in `index.md`.

## Which plugin for which task

| The user wants to | Plugin | Setup skill |
| --- | --- | --- |
| Audit a build, review CI or a change before merge, plan commits, catch up on GitHub threads, check docs against code, keep linked repos in step | `techne` | `/techne:setup` |
| Build LaTeX, render markdown to PDF, make a talk deck or a Google Vids video, prepare for a meeting, scaffold or review a paper | `graphe` | `/graphe:setup` |
| Verify a bibliography against arXiv, Crossref and OpenReview | `dokimasia` | none (needs only uv) |
| Capture an idea and check it against prior work | `heuresis` | `/heuresis:setup` |
| Search, read and draft Gmail across accounts, catch up on mail | `epistole` | `/epistole:setup` |
| Check a Brightspace (D2L) course site for news and due work | `schole` | `/schole:setup` |
| Block attribution lines, guard commits, require a model on subagent calls, restart idle sessions on update, route work to cheaper models while usage burns fast | `phylax` | `/phylax:setup` |
| Hear a gist of each reply (WSL2) | `keryx` (own repo, `ajbarea/keryx`) | `keryx status` |

## Install and set up

From inside Claude Code:

```text
/plugin marketplace add ajbarea/techne
/plugin install <plugin>@techne
```

epistole and schole ship commands in `bin/`, so they install in Claude Code's terminal and desktop app but not on claude.ai or in Cowork ([plugin reference](https://code.claude.com/docs/en/plugins-reference#standard-layout)).

Then run the plugin's setup skill. Each setup guide is the plugin's `AGENTS.md`: `plugins/<plugin>/AGENTS.md` (dokimasia has one too, and keryx's is in its own repository). The doctors only read; a `fix:` line that contains `sudo`, and every sign-in, is the user's to run, after `!` in Claude Code. Never ask for a password, token or API key in chat.

## Changing the repository

```bash
make setup      # uv sync --locked
make validate   # lint, shellcheck, zizmor, actionlint, plugin validate and test, tests, hooks on the oldest python3, strict docs build
make test-changed  # the tests of the files you changed, in one command of at most 240 s; it names what it leaves to CI
make lint       # ruff check, ruff format --check and ty over scripts/, plugins/, tests/ and bench/
make build      # strict Zensical build of the docs site
```

- Work in a git worktree, not the main checkout, and open a pull request; `main` is protected.
- Never commit `site/` (build output) or `COMMITS.md` (a local scratchpad).
- Name a private repo by what it is ("a private plugin installer"), never by its name. `make guards` checks everything a commit or push can carry against the owner's private repo names from `gh`; a name that is also an ordinary word goes in the clone's `.git/info/private-words`, after which it matches only as `owner/name` or `name#N`.
- After a change to a phylax hook, run `make hook-digests`; `make guards` fails until you do.
- A decided quality lesson goes in `plugins/*/_shared/lessons/` through `/techne:lessons`, not in a memory note or a doc.
- A skill's `SKILL.md` frontmatter `description:` is the canonical summary; README rows and `docs/skills/*.md` pages summarize it in their own words. A new skill needs its own page in the nav, titled with the skill's name, and each page's `description:` front matter is what `llms.txt` shows for it (`tests/test_docs_coverage.py` checks both).
- Do not write skill or plugin counts into prose. README's per-skill tables carry the inventory.
- `.claude/skill-context.md` holds the facts the techne skills read for this repo.
- `docs/epistole.md` is the registered privacy-policy URL of the epistole Google OAuth app. Do not move or rename it.
