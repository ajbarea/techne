<div align="center">

<img src="docs/assets/hero.png" width="420" alt="techne Hero Image">

# techne

*A plugin marketplace for AI coding agents: skills for code repos and for documents, bibliography checks, idea triage, Gmail and Brightspace readers, opt-in git guards, and a spoken Claude Code.*

[![Validate](https://github.com/ajbarea/techne/actions/workflows/validate.yml/badge.svg)](https://github.com/ajbarea/techne/actions/workflows/validate.yml)
[![Docs](https://github.com/ajbarea/techne/actions/workflows/docs.yml/badge.svg)](https://github.com/ajbarea/techne/actions/workflows/docs.yml)
[![CodSpeed](https://img.shields.io/endpoint?url=https://codspeed.io/badge.json)](https://codspeed.io/ajbarea/techne)
[![Python](https://img.shields.io/badge/Python-3.12+-3776AB?style=flat-square&logo=python&logoColor=white)](https://python.org)
[![uv](https://img.shields.io/badge/uv-package_manager-DE5FE9?style=flat-square)](https://docs.astral.sh/uv/)
[![Claude Code](https://img.shields.io/badge/Claude_Code-plugin-D97757?style=flat-square)](https://code.claude.com/docs)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat-square)](LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23330765.svg)](https://doi.org/10.5281/zenodo.23330765)

</div>

---

## Plugins

| Plugin | For | Runs in |
| --- | --- | --- |
| `techne` | Work in a code repo: audits, CI review, pre-merge review, commit plans, GitHub catch-up, a cross-repo project board, cross-repo drift, slop and doc drift | Claude Code, Codex, Copilot CLI, Antigravity CLI |
| `graphe` | Documents: LaTeX papers, markdown-to-PDF, talk decks, meeting prep, Google Vids videos, paper scaffolds and novelty review | Claude Code, Codex, Copilot CLI, Antigravity CLI |
| `dokimasia` | Bibliography verification for LaTeX projects: lint a `.bib` or hand-written reference list, verify it against arXiv, Crossref and OpenReview, check every cited key rendered | Claude Code, Codex, Copilot CLI, Antigravity CLI, or a standard-library Python script |
| `heuresis` | Idea triage: capture an idea, search papers, patents, products and your own work for anything like it, and file it with a verdict grounded in checked records | Claude Code (needs `uv` and git; `gh` for GitHub search and the private remote) |
| `phylax` | Opt-in git and PR guards (a mod), a model on every subagent call, restart onto an updated Claude Code, budget mode | Claude Code; the guards also in Antigravity CLI |
| `epistole` | Gmail across accounts: search, read and draft in each configured account, and send a draft only after you approve it ([docs](https://ajbarea.github.io/techne/plugins/epistole/)) | Claude Code (MCP server, needs `uv`) |
| `schole` | Brightspace (D2L) course sites: every assignment with its due date and your state, due-soon reminders, new announcements and content, course files filed into class repos ([docs](https://ajbarea.github.io/techne/plugins/schole/)) | Claude Code (needs `uv` and Chromium) |
| [`keryx`](https://github.com/ajbarea/keryx) | Speaks a short gist of each reply in a local voice (WSL2) | Claude Code |

Install only the ones you use: every enabled plugin's skill list sits in the agent's context on every turn. claude.ai and Cowork can install graphe too, but its build and check steps run shell commands (`uv`, TeX Live, Typst) that need an agent CLI on your machine.

### techne

| Skill | What it does |
| --- | --- |
| `techne:audit` | Runs the repo's `make` targets in dependency order and reconciles terminal output against `logs/dev-*.log` archives. |
| `techne:auto-commit` | Groups working-tree changes into a structured `COMMITS.md` plan for staged review before anything lands. |
| `techne:board` | Keeps one GitHub Projects board of every repo's work by stage (Idea, Issue, In PR, Merged, Live): shows it, syncs recent issues and PRs, adds ideas, marks deploys Live. A hook files each issue or PR a `gh` command opens. |
| `techne:catchup` | Reads every comment, review, and state change on a repo's issues and PRs since you last participated, then reports who is blocked on whom. |
| `techne:ci-audit` | Audits GitHub Actions runs on the current branch/PR: surfaces warnings, failures, and noise; fixes what's fixable in-repo. A report mode judges one run by id, read-only, for unattended callers. |
| `techne:deslop` | Scans comments and docstrings for AI-generated slop and proposes tightened rewrites. |
| `techne:docs-site` | Maintains the Zensical-powered docs site: config, deploy pipeline, theming, link integrity. |
| `techne:docsync` | Verifies documentation claims (CLI commands, paths, config keys, signatures) and the GitHub description, homepage and topics against the actual code. |
| `techne:elenchus` | Adversarial pre-merge review: an independent reviewer sized to the change's risk (plus `/code-review medium` for risky changes) reproduces the load-bearing claim, traces every consumer across the whole repo, and walks a bug-class rubric for reachable destructive ops, unmirrored parallel-path guards, migration crashes, and dead-but-green features. |
| `techne:lessons` | Reads, adds and retires the decided quality lessons that carry forward to the next deck, paper, docs site or app. |
| `techne:logging` | Checks a repo's logging against techne's standard (linter gates, secrets in log calls, uncapped log files, errors on stdout, CI logs lost on failure) and fixes what falls short. |
| `techne:periegesis` | Walks the user through a live app feature by feature in a shared browser to find UX friction, keeps a friction log apart from machine checks, and files one ranked issue per class. |
| `techne:research-grounded` | Flags decisions (technology, data release, study design, access rules, claim wording) in IMPL, ROADMAP and decision records that lack `# research(YYYY-MM):` provenance, then web-searches to ground them. |
| `techne:reslop` | Rewrites docstrings grounded in the implementation rather than deleting them outright. |
| `techne:seele` | Puts a decision (a title, a name, a wording, a design choice, a review) to a blind panel of models: each seat answers alone, the pooled answers are ranked blind, a chair rules, and the report shows the vote and every dissent. |
| `techne:sisters` | Cross-repo drift audit across the sister repos listed in `~/.claude/techne.toml`. |
| `techne:theoros` | Starts an observed live dev session: Claude drives the REPL in a named `tmux` session; you spectate read-only via `tmux attach -r`. |
| `techne:setup` | Checks what the techne skills need on this machine and prints the install command for each gap. |

### graphe

| Skill | What it does |
| --- | --- |
| `graphe:latex` | Builds a LaTeX document and gates it on its log, its PDF, and the assignment it answers; a clean `latexmk` exit is not the signal. |
| `graphe:mentor` | Prepares you for a meeting or talk with one checked local page: what to ask, what to say first, answers to likely questions, each person's news, and every number traced to its source. |
| `graphe:paper` | Scaffolds a new paper dir (LaTeX + results-harvest + shared bib + portfolio row) in a papers-style monorepo so it builds on day one. |
| `graphe:paper-review` | Pre-submission novelty + reviewer pass for a draft paper: grounds every novelty/claim verdict in retrieved prior work, flags related-work gaps, and surfaces lab-overlap for disclosure. |
| `graphe:pdf` | Renders markdown to print-quality PDFs through a Typst template, then verifies fonts and content against the source. |
| `graphe:slides` | Builds and gates a talk deck: an animated web deck on GitHub Pages from a starter, checked for titles, contrast, alt text, missing files and phone fit, then rendered and published. |
| `graphe:vids` | Makes a short video in Google Vids with the user's AI avatar: script and lint, one take per clip checked without playback, a Vids song, animated overlays and word captions, a measured mix gated on its transcript, and a disclosed YouTube upload. |
| `graphe:setup` | Checks the document tools (TeX Live, poppler, Chromium, uv) and prints the install command for each gap. |

### dokimasia

| Skill | What it does |
| --- | --- |
| `dokimasia:check` | Lints any `.bib` or hand-written `thebibliography` offline, resolves its arXiv ids, DOIs and OpenReview papers against arXiv, Crossref and OpenReview and tells a failed lookup from a wrong entry, and checks that every cited key rendered in the built document. Configured per project, standard library only. |

### heuresis

| Skill | What it does |
| --- | --- |
| `heuresis:idea` | Captures an idea in your private ideas repository, searches papers, patents, products and your own work, names the closest existing work, and files the idea as trash, later, do or merged with checked evidence. |
| `heuresis:setup` | Checks uv, git and gh, creates the ideas repository, and lists the search API keys that are set. |

### epistole

A local Gmail MCP server and skills: `epistole:catch-me-up` sweeps every account for mail since the last sweep (and runs schole's course sweep when schole is installed), and `epistole:setup` walks through creating a Google OAuth client and signing each account in. The MCP tools search, read and draft mail in every configured account, new drafts carry the account's Gmail signature, and `send_draft` always asks you first and sends only the text you approved. See the [epistole page](https://ajbarea.github.io/techne/plugins/epistole/), the [epistole README](plugins/epistole/README.md) and its [privacy policy](https://ajbarea.github.io/techne/epistole/#privacy).

### schole

Skills: `schole:courses` reports a Brightspace (D2L) course site's new announcements and content, what is due, and what came due unsubmitted; `schole:setup` signs you in once in a browser window. It reads the site's API with GET requests on a fixed allowlist and never opens a content page, so nothing gets marked read; only `schole-fetch --download` fetches content files, which may count as viewed. See [schole](https://ajbarea.github.io/techne/plugins/schole/).

### phylax

Opt-in guards on `git add`, `git commit`, `git push` and the `gh` commands that write issues and pull requests, run by a [mod](https://code.claude.com/docs/en/plugins/mods/overview) (Claude Code 2.1.288 or later; 2.1.287 runs it but breaks Bash in worktree subagents): block attribution lines, from the text Claude Code composes through to the command Claude runs; block staging `COMMITS.md`; refuse a commit or push that carries a secret (`block_secrets`, needs gitleaks); refuse an issue or PR body past its length budget (`block_long_bodies`); refuse a git command that skips the repo's hooks (`block_skipped_hooks`); refuse a commit, push or merge that a pipe lets run after a failed check (`block_piped_gate`); and warn on commits in the main checkout. While a blocking guard is on, a check that fails refuses the command instead of letting it through. The other options: `block_background_loops` refuses a command that waits in a loop with no time limit, in the background or, when the loop runs `sleep`, in the foreground; `block_pkill_full` refuses `pkill -f` and `pgrep -f`, whose pattern also matches the shell that runs them; `require_subagent_model` refuses an `Agent` call to a built-in agent type that names no model, so a subagent never silently inherits the session's model; `email_greeting` refuses an email draft that does not open with the greeting for the time of day; `check_sent_drafts` refuses a final message that calls an email unsent when Claude has not looked at the drafts; `restart_on_update` moves an idle session onto an updated Claude Code in a new tmux window or Windows Terminal tab and resumes it from its saved transcript; `budget_mode` routes work to Sonnet and Haiku while the usage allowance burns faster than time passes. Each is off until you switch it on in `/config`; `/phylax:setup` shows which are on and checks what they need. See [phylax](https://ajbarea.github.io/techne/plugins/phylax/).

## Install

### Claude Code

From inside Claude Code:

```bash
/plugin marketplace add ajbarea/techne
/plugin install techne@techne
/plugin install graphe@techne
/plugin install dokimasia@techne
/plugin install heuresis@techne
/plugin install phylax@techne
/plugin install epistole@techne  # needs uv
/plugin install schole@techne    # needs uv and Chromium
/plugin install keryx@techne    # WSL2 on Windows only
```

Invoke a skill as `/techne:<name>`, `/graphe:<name>`, `/dokimasia:check`, `/heuresis:idea` or `/<plugin>:setup`, or describe the task and Claude picks the matching skill. Run `/skills` to confirm they loaded. On claude.ai, add `ajbarea/techne` under **Customize > Plugins > Add > Add marketplace**, then add `graphe`.

After installing, run each plugin's setup skill: `/techne:setup`, `/graphe:setup`, `/heuresis:setup`, `/phylax:setup`, `/epistole:setup`, `/schole:setup`. Each checks what the plugin needs and prints the install command for anything missing. The techne skills follow a few conventions (Makefile pattern, dev-runner archive, `.claude/skill-context.md`); [Conventions](docs/conventions.md) lists the minimum each skill needs.

### Antigravity CLI

Antigravity natively converts and installs Claude Code plugins via `agy plugin`:

```bash
# Recommended: install the core techne plugin for code-repo skills
agy plugin install https://github.com/ajbarea/techne/tree/main/plugins/techne

# Or install the entire marketplace at once
agy plugin install https://github.com/ajbarea/techne
```

If you already use Claude Code on this machine, import every plugin installed in `~/.claude` without re-downloading:

```bash
agy plugin import claude
```

Run `agy plugin list` to verify installed plugins. Antigravity loads skills dynamically on demand: call a skill by name (e.g. `audit`, `auto-commit`, `dokimasia:check`) or describe the task. Run `python3 ~/.gemini/config/plugins/techne/skills/setup/scripts/doctor.py` to confirm your local tools (`gh`, `uv`, `tmux`) are ready.

### Codex and Copilot CLI

techne, graphe and dokimasia run in these agent CLIs too. Codex and Copilot CLI read this repo's marketplace:

```bash
codex plugin marketplace add ajbarea/techne
codex plugin add techne@techne

copilot plugin marketplace add ajbarea/techne
copilot plugin install techne@techne
```

Swap `techne` for `graphe` or `dokimasia` to add those. Ask for a skill by name ("use the techne audit skill") or describe the task. graphe's optional OpenAlex and Semantic Scholar keys come from Claude Code's plugin settings; in other CLIs, export `OPENALEX_API_KEY` and `S2_API_KEY` in your shell instead. techne's opt-in cleanup at session start is a Claude Code hook, and several techne skills (elenchus, seele, docs-site, deslop, reslop, docsync, research-grounded) hand part of their work to Claude Code subagents or `/code-review medium`; in other CLIs that step depends on what the agent offers. The other plugins rely on Claude Code's hooks, plugin settings or subagents and run there alone for now.

## Configuration

`techne:sisters` reads `~/.claude/techne.toml` at runtime (user-controlled config that lists the active sister repos to compare against).

```toml
github_user   = "your-github-username"
workspace_root = "/path/to/your/workspace"

[[sisters]]
name   = "repo-one"
status = "active"

[[sisters]]
name   = "repo-two"
status = "active"

[[sisters]]
name   = "repo-three"
status = "active"
```

Set `status = "backburner"` to skip a repo without removing it.


## How it fits together

```
~/.claude/techne.toml      ← user-controlled sister-repo registry
        │
        ▼
techne (marketplace: ajbarea/techne)
├── techne (plugin, plugins/techne)
│   ├── audit             ── verifies build targets vs. logs/
│   ├── auto-commit       ── groups diffs into COMMITS.md
│   ├── board             ── one Projects board of every repo's work by stage
│   ├── catchup           ── who is blocked on whom since you last looked
│   ├── ci-audit          ── reads gh runs, fixes warnings in-repo
│   ├── deslop            ── flags AI-slop prose
│   ├── docs-site         ── manages Zensical site + deploy
│   ├── docsync           ── doc claims ↔ implementation
│   ├── elenchus          ── adversarial pre-merge review (reproduce + trace + rubric)
│   ├── lessons           ── decided quality lessons carried to the next deck, paper or app
│   ├── logging           ── logs that name the cause, locally and in CI
│   ├── periegesis        ── guided live browser tour that logs UX friction
│   ├── research-grounded ── flags un-grounded design decisions
│   ├── reslop            ── rewrites docstrings from code
│   ├── seele             ── a blind panel of models decides; dissents reported
│   ├── sisters           ── cross-repo drift across sisters
│   ├── theoros           ── observed tmux REPL session
│   └── setup             ── checks prerequisites, prints each fix
├── graphe (plugin, plugins/graphe)
│   ├── latex             ── builds LaTeX and gates the PDF on its log
│   ├── mentor            ── one checked page before a meeting or talk
│   ├── paper             ── scaffolds a new paper dir (LaTeX + harvest)
│   ├── paper-review      ── grounded novelty + reviewer pass for a draft
│   ├── pdf               ── markdown to print PDF via Typst, verified
│   ├── slides            ── talk deck gated and rendered, presenter briefed
│   ├── vids              ── Google Vids video with the user's avatar, checked
│   └── setup             ── checks prerequisites, prints each fix
├── dokimasia (plugin, plugins/dokimasia)
│   └── check             ── lints, verifies and render-checks a .bib
├── heuresis (plugin, plugins/heuresis)
│   ├── idea              ── captures an idea, triages it against prior work
│   └── setup             ── checks prerequisites, creates the ideas repo
├── epistole (plugin, plugins/epistole)
│   ├── catch-me-up       ── sweeps every inbox since the last sweep
│   └── setup             ── guides Google OAuth client and account sign-in (plus the Gmail MCP server)
├── schole (plugin, plugins/schole)
│   ├── courses           ── new, due and past-due on a Brightspace course site
│   └── setup             ── one browser sign-in to the course site
├── phylax (plugin, plugins/phylax)
│   ├── budget            ── pause or resume budget mode
│   └── setup             ── shows the options, checks what they need
└── keryx (plugin, ajbarea/keryx)    ── spoken gist of each reply
```

Each skill is self-contained. Invoke one without pulling in the others. Most write a plan or a report for you to review before they change the repo. `ci-audit`, and `docsync` and `logging` in [a repo that is yours alone](docs/conventions.md#solo-and-team-repos), edit the working tree directly and leave the commit to you. There `docsync` also updates the repo's GitHub description, homepage and topics.

techne is one of three repos that work as one agent workflow, with [klepsydra](https://github.com/ajbarea/klepsydra) running the sessions. [The Forge](https://ajbarea.github.io/techne/forge/) shows which tool acts at each step.

## Why "techne"

Greek τέχνη: craft, the practical knowledge of how to make a thing well. The plugins keep the Greek: γραφή (graphe) is writing, φύλαξ (phylax) a guard, κῆρυξ (keryx) a herald, ἐπιστολή (epistole) a letter, σχολή (schole) school, δοκιμασία (dokimasia) the scrutiny of a candidate's credentials before office, εὕρεσις (heuresis) discovery.

## Cite

If you use techne in your research, cite it with the metadata in [CITATION.cff](CITATION.cff). GitHub's **Cite this repository** button, in the repository sidebar, turns it into APA and BibTeX. The DOI resolves to the latest release on Zenodo. The citation covers every plugin listed here, keryx included.

```bibtex
@software{barea_techne,
  author  = {Barea, AJ},
  title   = {techne: a Claude Code plugin marketplace for repositories, documents, and bibliographies},
  url     = {https://github.com/ajbarea/techne},
  doi     = {10.5281/zenodo.23330765},
  license = {MIT},
  version = {1.5.0},
  year    = {2026}
}
```

## License

MIT.

---

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/brand-white.png">
  <img src="docs/assets/brand.png" alt="" height="16" />
</picture>&nbsp;&nbsp;2026 <a href="https://ajbarea.github.io/">AJ Barea</a>

</div>
