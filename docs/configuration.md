---
description: "Configuration reference: the techne.toml schema for sister repos, phylax guard and restart options, and per-skill config."
---

# Configuration

## `~/.claude/techne.toml`

`techne:sisters` and `techne:catchup` read `~/.claude/techne.toml` at runtime. User-controlled config that lists the active sister repos to compare against.

### Schema

```toml
github_user = "your-github-username"
workspace_root = "/path/to/your/workspace"

[[sisters]]
name = "repo-one"
status = "active"

[[sisters]]
name = "repo-two"
status = "active"

[[sisters]]
name = "repo-three"
status = "active"
path = "~/repo-three"      # a checkout outside workspace_root
repo = "some-org/repo-three"  # a repo an organization owns
```

### Fields

| Field | Type | Required | Notes |
|---|---|---|---|
| `github_user` | string | yes | Your GitHub username; used to construct repo URLs. |
| `workspace_root` | string | yes | Path to the parent directory containing your sister repos, absolute or starting with `~`; a relative path is an error. |
| `sisters[].name` | string | yes | The sister's name, unique in the roster in any case: one folder name, its folder under `workspace_root` when it has no `path`, and its GitHub repo name under `github_user` when it has no `repo`. |
| `sisters[].path` | string | no | The checkout's folder when it is not `workspace_root/<name>`, absolute or starting with `~`; a relative path is an error. It must be the main checkout of its repository (not a subfolder or a linked worktree), and not the same as, or inside, another sister's checkout. Sisters clean mode refuses a sister whose checkout breaks any of those, is missing, or whose `origin` is not its GitHub repo, and names why. |
| `sisters[].repo` | string | no | The GitHub repo as `owner/name` when it is not `<github_user>/<name>`, as for a repo an organization owns. |
| `sisters[].status` | string | no | Defaults to `"active"`, in any case. Set to `"backburner"` to skip without removing. |
| `sisters[].kind` | string | no | `"team"` marks a repo other people work in: `techne:sisters` exempts it from solo-only conventions such as the README masthead, and `docsync` and `ci-audit` ask before acting on it. `"solo"` on a fork says the fork is your own line of work, so those skills may act on it ([Solo and team repos](conventions.md#solo-and-team-repos)). Any case. Omitted: no claim either way. |
| `sisters[].registered_report` | boolean | no | `true` marks a repo whose text is a registered report: the cleanup check's `prune` (sisters clean mode) never edits it, from the main checkout, a worktree or another clone, and its check leaves the repo's `ROADMAP.md` alone. Only `true` counts. CI has no `techne.toml`, so the repo also writes `- prune: off (registered report)` in the `## cleanup` section of `.claude/skill-context.md`. |

### `[board]`

```toml
[board]
owner = "your-github-username"
number = 1
```

| Field | Type | Required | Notes |
|---|---|---|---|
| `board.owner` | string | yes | The login that owns the GitHub Projects board. Only issues and PRs in this owner's repos are filed. |
| `board.number` | integer | yes | The project number, from the board's URL or from `/techne:board init`. |

Without the table, `techne:board` and its hook do nothing. With it, a `PostToolUse` hook adds each issue or PR that `gh issue create`, `gh pr create` or a `gh api` POST to `.../issues` or `.../pulls` opens to the board and sets its Status; an item already on the board keeps its Status. The table is read with Python's `tomllib`, so the hook needs python3 3.11 and does nothing below it or when the file cannot be read or is not valid TOML (`/techne:board show` names the error). The board's IDs are cached in `~/.cache/techne/board-<owner>-<number>.json`. See [`techne:board`](skills/board.md).

### Status semantics

- **`active`**: included in cross-repo audits, drift checks, sync sweeps.
- **`backburner`**: skipped but not deleted. Used for repos you want to remember without actively maintaining.

## Guards

phylax's guards run from a [mod](https://code.claude.com/docs/en/plugins/mods/overview): a hooks module, `hooks/register.ts`, that Claude Code 2.1.287 or later loads into the session (2.1.288 or later for Bash in worktree subagents) and that checks the main conversation's commands. A `PreToolUse` command hook checks subagents' commands, commands that name a Claude Code settings file (Claude Code's [built-in guard](https://code.claude.com/docs/en/plugins/mods/admin#know-what-happens-by-default) lets no installed mod pass one to a process), and every command when the module does not load (an older Claude Code, or an organization that allows only its own mods); it stands down for a command the module already checked. That hook can be switched off while the module stays loaded, so while `disableAllHooks` or `allowManagedHooksOnly` is on, or the settings cannot be read, a blocking git guard refuses a main-conversation `git` or `gh` command that names a settings file. Each guard is off until you switch it on in `/config`, under the phylax plugin's options.

| Option | What it does |
|---|---|
| `block_attribution_trailers` | Blanks the commit trailer and pull request footer Claude Code asks Claude to write, so neither is composed. Also refuses `git commit` and `gh pr create`, `gh pr edit` or `gh pr merge` when the message, title or body has a line matching `Claude-Session`, `claude.ai/code/session`, `Co-Authored-By: Claude` or `Generated with Claude Code`. A `gh` command whose subcommand is named through a variable (`gh $R pr edit`) is refused, since which one runs cannot be known. |
| `block_commits_md` | Refuses `git add` when it would stage a file named `COMMITS.md` (exact case, any directory), and `git commit` when the commit would include one. A commit that removes it passes. |
| `warn_main_checkout_commit` | Warns, without blocking, when `git commit` runs in a repo's main checkout while linked worktrees exist. |
| `block_long_bodies` | Refuses `gh pr create`, `gh pr edit`, `gh pr comment`, `gh pr review`, `gh issue create`, `gh issue edit`, `gh issue comment`, and `gh api` writes to an issue, a pull request or their comments, when the body's visible text runs past its budget: about 150 words for a PR or a comment, 300 for an issue (a tenth more passes). Visible means outside `<details>` blocks, HTML comments, code and link targets, counted as graphe counts a markdown page, except that HTML tags and entities do not count and a `## References` section does. The body is read from `--body`, `--body-file`, a heredoc, `-f body=`, `-F body=@file` or `--input`; `gh pr create --fill` without a body is refused, since its body comes from commit messages. A body carrying a `budget:` marker is refused too: GitHub shows the raw text in mail and notifications. Sentences over 25 words are reported without refusing. The fix is a short top (why, what in a small table, status) with the depth folded into `<details>`. |
| `block_skipped_hooks` | Refuses a git command that would skip the repo's own [hooks](https://git-scm.com/docs/githooks). Three things count. First, `--no-verify` in any spelling git accepts, on `commit`, `am`, `merge`, `pull`, `push`, `rebase` and `p4`, and `-n` on `commit` and `am`, also inside a group such as `-anm`. When `--verify` comes after it the hooks run, so that passes. Second, another hooks folder: `-c core.hooksPath=`, `--config-env` or a `GIT_CONFIG_*` variable that makes git read a folder other than the repo's own, which the guard asks git itself (a repo without hooks has none to skip, so it passes there), and `git config core.hooksPath` set to a folder that holds no hook. Reading the setting passes, and so does setting it to a folder with hooks in it. The hooks must be there when the command starts, as a body file must be for `block_long_bodies`; only a `chmod +x` in the same line counts. Third, a hook manager's switch that reaches git: [`HUSKY=0`](https://typicode.github.io/husky/how-to.html) (in version 4 [`HUSKY_SKIP_HOOKS=1`](https://github.com/typicode/husky/tree/v4.3.8#skip-all-hooks-rebase)), [`PREK_SKIP`](https://prek.j178.dev/reference/environment-variables/), `PREK_ALLOW_NO_CONFIG`, [`SKIP`](https://pre-commit.com/#temporarily-disabling-hooks), `PRE_COMMIT_ALLOW_NO_CONFIG`, [`LEFTHOOK=0`](https://lefthook.dev/usage/envs/LEFTHOOK/), `LEFTHOOK_EXCLUDE`, [`SKIP_SIMPLE_GIT_HOOKS`](https://github.com/toplenboren/simple-git-hooks), and [`OVERCOMMIT_DISABLE`](https://github.com/sds/overcommit). `git push -n` is a dry run, `-n` of `merge` and `rebase` hides the diffstat, and `cherry-pick` has no `--no-verify`, so those pass. |
| `block_piped_gate` | Refuses `git commit`, `git push` and `gh pr merge` when a pipe hides the result of a check before them: in `make test \| tail -3 && git commit`, bash gives the pipeline the status of `tail`, so the commit runs although the tests failed ([bash manual](https://www.gnu.org/software/bash/manual/bash.html#Pipelines)). It reads the line as bash does (`&&` and `\|\|` lists, groups, `if`, `case`, loops, functions, `x=$(...)`, `exit`, `return`, `break` and `continue`), follows each way its commands may end, and refuses when a write runs that would not run if the pipe kept the failure. So `make test \| tail -3 \|\| exit 1` before a commit is refused too: the `exit` never runs. It passes with `pipefail` on, with a test of one `PIPESTATUS` element against 0 (`[ ${PIPESTATUS[0]} -eq 0 ]`; printing it is no test, and `$?` after a pipe has the pipe's status), and when only commands that show text stand left of the pipe (`git log \| head -3 && git commit`). A git or gh command counts as showing when it only reads (`git status`, `git branch -a`, `gh pr list`, a `gh api` GET); one that changes something does not, so `git add -A \| tail -1 && git commit` is refused, and neither does one this guard does not know, an alias included. Any other command there may be a check, so it counts as one, also when a `grep` after the pipe looks for a word in its output. A line that takes more than 10 seconds to follow is refused. It reads a test of such a status, or of a variable the line sets (from another one too, as in `n=$((n + $?))`), in `[ ]`, `[[ ]]`, `test`, `(( ))` or `case`. A dry run passes. The refusal names the form that works: write the output to a file, keep the exit code, read the file. |
| `block_secrets` | Refuses `git commit` when the lines it would add hold a secret, and `git push` when a commit it would send does. A commit any remote already holds is not scanned again: it is already on a server (and GitHub's push protection covers public repos). The commit scan stages what the command would commit (an earlier `git add` in the same command, `-a`, pathspecs) into a copy of the index, so your index is untouched. Pushes and, by default, commits are scanned by [gitleaks](https://github.com/gitleaks/gitleaks) 8.19 or newer; with `GITGUARDIAN_API_KEY` set and `ggshield` installed, commits use GitGuardian's detectors, the same as its pull request check. The refusal names the file, line and rule, never the value. Each refusal, and each scan that gave no verdict, is one JSON line in `~/.local/state/phylax/secret-gate.jsonl` (1 MB, then rotated). With no scanner installed it refuses every commit and push until you install one or switch it off. A false positive goes in `.gitleaksignore`. Test fixtures use values the scanners accept as placeholders or make one at runtime (`secrets.token_urlsafe()`), never a real-looking literal. |
| `block_background_loops` | Refuses a background command (Claude Code's `run_in_background`, or any Antigravity command, which goes to the background after 10 s) that holds a `while` or `until` loop no nonzero `timeout` and no `$SECONDS` test bounds, since such a wait can run for hours: a network error reads as pending, and a removed worktree leaves it running. The refusal names the bounded forms, `timeout 1800 bash -c 'until CHECK; do sleep 30; done'` and `timeout 1800 gh run watch RUN_ID --exit-status` (`gh pr checks --watch` can end right after a push, before the test jobs are listed), and for a list the saved form, `LIST > f` then `while read -r x; do ...; done < f`. A loop counts wherever bash runs it: at the top level, in a function, in `$(...)` or a `${x:-...}` default, in a `bash -c`, `flock FILE -c`, `script -c` or `eval` string, or in a heredoc or here-string fed to a shell. A `timeout` around the shell that runs it bounds it (`timeout 0` and `timeout inf` set no limit; a loop an `&` or `setsid -f` inside that shell detaches outlives it, so it does not count), and so does `$SECONDS` in its condition, or in a test whose own consequent is an `exit` or a `break` that leaves this loop: `[ $SECONDS -gt N ] && break`, a `{ ...; exit 1; }` after `&&`, or the `then` branch of an `if` on the test (not an inner loop's `break`, not an `exit` in a `( )` subshell, not a command after a `;` or newline, and `return` is not counted; printing `$SECONDS` bounds nothing). A `while read` loop passes when it reads a file, a heredoc or a here-string; fed by a pipe (`tail -f log | while read`) it may never end and is refused. An arithmetic `for ((;;))` with no condition counts as an endless loop. Any other loop without a bound is refused, a counter loop that would end on its own included: the check cannot tell a finite loop from one that waits, so wrap it in `timeout`. A `timeout` of any nonzero length counts as a bound; the refusal suggests 1800 s. A command with a `&` backgrounds something, so every loop in it counts as background, even in a foreground call (`nohup bash -c 'until ...' &`, `( loop ) | tee log &`, `x=$(loop) &`), and a `timeout` around an enclosing shell does not bound it (it does bound a job the shell waits for with `wait`, which this check does not tell apart). Any other foreground command is refused only for a loop that nothing bounds and that runs `sleep` in its condition or body (`until CHECK; do sleep 5; done`): at the call's timeout Claude Code [moves the command to the background](https://code.claude.com/docs/en/tools-reference#foreground-commands-that-move-to-the-background), where a local session sets [no time limit](https://code.claude.com/docs/en/tools-reference#time-limit-for-background-commands), and asking again adds a second poller. That refusal names `run_in_background` on the job itself, the Monitor tool, and a `timeout` below the call's own. A foreground loop without a `sleep` of its own (one inside `$(...)`, `bash -c` or a function is not seen), a `while read` loop, and a loop with a bound longer than the call's timeout (it moves to the background and still ends) pass. A [Monitor](https://code.claude.com/docs/en/tools-reference#monitor-tool) call ends at its own deadline, so there only a loop that an `&` detaches is refused. |
| `block_pkill_full` | Refuses `pkill -f` and `pgrep -f` (also `--full` and grouped options such as `-af`) wherever bash runs them, including through `sudo`, `xargs` or `$(...)`. The pattern is matched against every full command line, and the shell running the call holds the pattern in its own, so `pkill -f` kills that shell (exit 144) and `pgrep -f` lists it. The refusal names `kill PID` on the PID you started (`$!` after starting the job), or `pkill -x NAME` when no other session runs NAME. |
| `require_subagent_model` | Refuses an `Agent` call to a built-in agent type that runs on the session's model (`general-purpose`, `claude`, `Explore` or `Plan`, or no type) when it names no `model`. Other agent types are left to their own definitions, since a model named in the call would override one the definition pins. A managed, project or user agent that reuses one of those names replaces the built-in, so its own `model` decides: a model it names allows the call, `inherit` refuses it, and none is treated like `general-purpose`'s. Definitions passed with `--agents` or found in an `--add-dir` folder are not visible to the hook. A `CLAUDE_CODE_SUBAGENT_MODEL` that names a model (not `inherit`) satisfies it for `general-purpose` and `claude`; `Explore` and `Plan` pin `inherit`, which wins over that variable. While `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` or `CLAUDE_CODE_COORDINATOR_FORCE_WORKER_INHERIT_MODEL` is set, Claude Code drops or withholds the call's model, so the guard stands down. Runs from the `PreToolUse` command hook, needs `python3` only, and checks the `Agent` tool call only, so agents a Workflow script spawns are not covered. |
| `email_greeting` | Refuses an epistole `create_draft` or `update_draft`, or a Gmail connector `create_draft`, `update_draft`, `send_message` or `reply` (a second Gmail connector too), whose body does not open with `Good morning` before 12:00, `Good afternoon` from 12:00 to 17:00 or `Good evening` after, or opens with `Hi`, `Hello`, `Hey` or `Dear`. A first line in another language passes: one opening with a common Spanish, Portuguese, French, Italian or German greeting (`Hola`, `Bonjour`, `Guten Tag`), or holding a letter outside ASCII. Within 10 minutes of 12:00 or 17:00 either greeting passes. It checks both the plain-text body and the HTML body's visible text; an update that keeps the body passes. `email_timezone` sets the clock (an IANA name such as `America/New_York`; empty is this machine's local time), and a name the system does not know refuses every draft until it is fixed. Needs `python3` only. |
| `check_sent_drafts` | Refuses to end a turn, once, when the final message tells you an email, reply or draft is still waiting to be sent and Claude has not looked at the drafts folder since your last message. See [Check sent drafts](#check-sent-drafts). Needs `python3` only. |

A refusal tells Claude the reason, so it can fix the command and retry. A warning reaches Claude after the command's output and shows as a dim line in the transcript. The guards run before the permission check, so they apply in `bypassPermissions` mode. When a blocking git guard is on and the check itself fails (it errors, git times out, or `python3` cannot start), the command is refused rather than run unchecked. `require_subagent_model` sets a default rather than protecting data, so when the call's input is not an object the call goes ahead and the reason goes to stderr. `email_greeting` enforces a house style, so it does the same. Every refusing PreToolUse hook sets `"onFailure": "block"` (Claude Code 2.1.295 or later; 2.1.294 loads the hooks and ignores the field, and `/phylax:setup` says so on its `fail-closed` line), so a crash, a non-zero exit other than 2, a failure to start or the hook's timeout refuses the call instead of letting it through; so does a broken install missing `hooks/no_python3.sh`, in bash and dash alike. The git checks share a 50 s budget, so a slow repo is refused with phylax's own text before the timeout. A crash, a missing `python3` and a `python3` that fails (such as macOS's stub) print a refusal that names the guard, the error and the phylax option that switches it off (in `/config`; `/phylax:setup` shows the state). Without a working `python3`, a Bash call is refused when its command names `git` or `gh` as a word or holds a `\u` escape while a blocking git guard is on, or holds a shape word while a shape guard is on; a `python3` that fails after reading the call refuses every call while such a guard is on, and without `grep` or a command field the whole hook input is checked. `require_subagent_model` and `email_greeting` refuse their calls; the warning guard alone refuses nothing short of the 75 s hook timeout, and a crash with only it on reaches Claude as a warning. A hook whose options are all off exits 0 at once and refuses nothing. Notification, Stop, UserPromptSubmit, SessionStart and SessionEnd set no `onFailure`: the field has no effect on Stop, and the others refuse nothing. `check_sent_drafts`, the one Stop guard, fails open: input it cannot read lets the message stand, with the reason on stderr and in `~/.local/state/phylax/sent-drafts.jsonl`.

[`/phylax:setup`](skills/phylax-setup.md) sends each guard that is on one bad and one good call, through the command Claude Code starts. It says `ready` only when every answer is right, the hooks are the ones this version ships, and [every start flag, `CLAUDE*` variable and settings key of the session is known](skills/phylax-setup.md#what-ready-needs) to leave them alone. The calls run in the environment that the session gives its hooks. On macOS and Windows the doctor cannot see that environment, so it never says `ready` there. It does not prove that Claude Code obeys the hooks in your session, or that a guard catches every form of a command.

### Other engines

The same guards can check the tool calls of [Antigravity CLI](https://antigravity.google/docs/hooks) and [Copilot CLI](https://docs.github.com/en/copilot/reference/hooks-reference), with the same verdict and the same reason. There is one list of guards, `hooks/guards.json`. Claude Code runs it itself; for another engine, `hooks/engine_guard.sh` turns the call into Claude Code's form, runs the hooks in that list that can refuse, and answers in the engine's own form.

- **One set of options.** They are read at each call from where `/config` saves them, `pluginConfigs` in Claude Code's user `settings.json`, so a change there holds in every engine at once. An option is on when it is on in `~/.claude` or in the folder `CLAUDE_CONFIG_DIR` names. Options set by an organization's managed settings are not read. A project's own settings that turn the plugin on or off are not read for the other engines.
- **What is checked.** Shell commands, text sent to a running shell, subagent calls and, in Antigravity, the drafts epistole writes. Text sent to a running shell is checked as a command, whatever program reads it there, unless it only answers a prompt (yes, no, `q`, a number, Enter or Ctrl-C). Its folder is not known, so while a git guard that can refuse is on, text that names `git` or `gh` is refused: give that command a call of its own. Text with a control key that changes the line, such as Tab or Backspace, or without Enter (a newline) at its end is refused while any guard on commands is on. phylax's log of refusals leaves such text out, since it may be a password. With `"eager": true` on epistole's server there, add `mcp_.*` to the matcher in your own [hooks.json](https://antigravity.google/docs/hooks) for that: `agy plugin install` does not take it from a plugin. Antigravity's `research` agent counts as `Explore`, and its `Model: inherit` as no model.
- **What is not.** Budget mode, the restart and the check for sent drafts act on Claude Code alone.
- **When a check fails.** Both engines let a call through when its hook runs out of time, and Antigravity also when the hook fails. So the check answers within 80 seconds, inside the hook's limit of 90, and refuses the call with the error's name. A call that gives the same field twice with different values is refused as well. Settings that cannot be read refuse too. A tool that no switched-on option guards is not checked.
- **Your own guards.** Name another settings file after the engine in the hook's command (`engine_guard.sh agy FILE`), and its `PreToolUse` hooks check the call too. Shell, write, edit and subagent tools go by their Claude Code names there, and `Task` counts as `Agent`. So do Antigravity's MCP tools: `mcp__<server>__<tool>`, and `mcp__plugin_<plugin>_<server>__<tool>` for a plugin's server. Copilot's tools go by the Claude Code names in its [reference](https://docs.github.com/en/copilot/reference/hooks-reference), such as `Read` for `view`; a command, a file's path and text, a subagent's type and whether a command runs in the background go by Claude Code's names too, and the other arguments keep Copilot's. Every other tool keeps the engine's own name, Copilot's MCP tools and Antigravity's reading and searching tools included, so there a hook on `Read` is not asked and one on `*` is. One that fails, or that asks for what only Claude Code can do, refuses the call, even where Claude Code would let it run.
- **State.** Antigravity 1.6.5's calls were recorded from a live session, except the epistole one. Copilot's follow its reference only and have not been seen live.

To add it to Antigravity, run `agy plugin install https://github.com/ajbarea/techne/tree/main/plugins/phylax`; to Copilot CLI, `copilot plugin marketplace add ajbarea/techne` and `copilot plugin install phylax@techne`. Each keeps a copy: install it again after an update. Both need a POSIX `sh` (macOS, Linux or WSL). Native Windows is not supported here: Antigravity runs its hooks in `cmd.exe` there, and lets a call through when the hook cannot start.

### Limits

`block_background_loops` and `block_pkill_full` read the command as bash reads it: text in quotes, a heredoc body, a commit message or a comment is not a command, and they look at no repo. They catch an honest agent's slip, not a hostile one. A command whose name is built at run time (`P=pkill; $P -f x`, `p''kill` past the hook's word check), a `$SECONDS` test that is always true, a `case` pattern's `)` inside `$(...)` or a subshell, a heredoc inside backticks, wrappers it does not list (`ssh`, `docker exec`, `uv run`, `chrt`, `taskset`, `systemd-run`, `runuser`), code run by `find -exec`, `trap`, `source <(...)` or `parallel`, a `$SECONDS` test that cannot end the loop (the wrong direction, or joined to another test by `&&`), a script file the command runs, and a command piped into a shell (`echo ... | bash`) are not seen. They have no per-repo git config key. When their check fails, the command is refused, as for the blocking git guards: so is a command whose quotes, substitutions or `${...}` never close (bash rejects it too), one nested more than 16 levels deep, and, while `python3` is missing or fails, any call whose command holds `pkill`, `pgrep`, `while`, `until`, `((` or a `\u` escape.

What each guard reads:

- Messages from `-m`, `--message`, `--trailer`, `-F`/`--file`, `--title`, `--body` and `--body-file`, including heredocs and line continuations, the file in a `"$(cat FILE)"` or `"$(< FILE)"` value, and variables set earlier in the command. A message file is read from disk. When the same command may write it (stdin, a redirect or `tee`, or a file that does not exist yet), the arguments of `echo` and `printf` in that command are scanned too. A `grep -v` or `sed` that strips a line is not.
- The repo the command runs in. It follows `cd` (including `cd -`), `pushd`, `popd`, `git -C`, `env -C` and `sudo -D`, expanding variables from the environment or set earlier in the command, and drops a `cd` made inside `( ... )`. It looks through wrappers such as `time`, `sudo`, `nice`, `timeout` and `xargs`, and through `if`, `{ ... }`, `!` and loop keywords. `git stage` counts as `git add`, and `gh pr new` as `gh pr create`.
- For `COMMITS.md`, `git add --dry-run` with your arguments, so `.`, `-A`, globs and directories are covered and exclude pathspecs such as `':!COMMITS.md'` are respected. At commit time it checks the index, plus the working tree for `-a` and pathspec commits.

To turn an enabled git guard off in one repo, set the option's camelCase name in that repo's git config (`require_subagent_model` has no per-repo key):

```bash
git config phylax.blockAttributionTrailers false
git config phylax.blockCommitsMd false
git config phylax.warnMainCheckoutCommit false
git config phylax.blockSecrets false
git config phylax.blockLongBodies false
git config phylax.blockSkippedHooks false
git config phylax.blockPipedGate false
```

These keys were `techne.*` before the guards moved to the phylax plugin; rename any you set.

The mod checks every Bash command that names `git` or `gh` anywhere, so `time git add` and `sudo git commit` are covered. With every option off it registers no Bash hook. Once one is on, it needs `python3` 3.9 or newer on `PATH`, runs read-only git commands in the target repo, and starts one `python3` process for each `git` or `gh` command the module checks. The command hook that backs it up also starts one `python3` per Bash call while a guard is on, and exits at once for a command without `git` or `gh`, so a git or gh command starts two processes and any other Bash command one. Parsing is best effort: a git command inside `$(...)` or `bash -c` is not checked, and neither are paths that `xargs` reads from stdin or that `$(...)` produces. A `COMMITS.md` staged that way in one Bash call is still refused by the next call's `git commit`, but not by a commit later in the same call. A command that creates `COMMITS.md` and then runs a broad `git add` (`.`, `-A`) is refused.

`block_skipped_hooks` and `block_piped_gate` follow the same rule as the other git guards: what is not checked for them is not checked here, except as said below, and a command whose quotes never close is read on a rough split. A hooks folder named through a value the guard cannot know (`core.hooksPath=$DIR`) is refused; name the folder. `$(git rev-parse --show-toplevel)` and `$(pwd)` are known, also in a `-c core.hooksPath=`. A relative folder set in a repo that a `cd` or `-C` reaches by a name the guard cannot know (`for r in a b; do git -C $r config core.hooksPath .githooks; done`) passes. `block_skipped_hooks` reads words as bash does, so text inside a quoted `$(...)` is never an option, and a git command that such a `$(...)` runs is checked. `block_piped_gate` also checks a write in such a `$(...)`, in a function or after `flock FILE`.

## Check sent drafts

`check_sent_drafts` runs when Claude ends a turn. It reads the final message, and when a sentence says an email, reply or draft is still to be sent, it looks for a mail call in the transcript since your last message, at most 15 minutes old. Without one, the stop is refused once and Claude is told which call to make.

| Call since your last message | What it covers |
|---|---|
| A Gmail connector's `list_drafts` without a query | That connector's mailbox, and sentences about a draft it showed. For any other sentence every connector is needed, unless the sentence names the listed mailbox, as in "your Work Gmail" for an address at `work.example.edu` or "your personal Gmail" for one at gmail.com. A sentence that names two mailboxes needs both. |
| epistole's `search` for `in:drafts` alone | The account named, or every account with `all`, unless one of them failed. |
| `list_drafts` or an `in:drafts` search with more words, one page of several, `get_draft`, `create_draft`, `update_draft` | A sentence whose addressee it showed ("send Nadia the reply", "Nadia's draft"), or that names no addressee, unless the sentence names another account it knows of. A search that finds nothing covers nothing. |
| A search of sent mail, one that may return sent mail too (`in:drafts OR in:sent`), or a Gmail connector's `search_threads` | Nothing: a hit need not be a draft. |

Its limits:

- The message is on screen before the hook runs. The refusal makes Claude correct it in the same turn; it hides nothing.
- The wording match is a heuristic for English. It prefers a needless lookup to a missed email, so some sentences about a form, a slide or a chat message trip it.
- A sentence that names another kind of message, such as a pull request, a LinkedIn note or a survey, counts only when it also says email, Gmail or drafts folder.
- It refuses at most once a turn. When another plugin's Stop hook refuses first, the message that follows is not checked.
- With one epistole account only, `account: "all"` is still the call that covers a message that names no mailbox.
- A drafts listing made by a subagent or a script the session ran is not seen, so it asks for one more.
- epistole's `all` counts for every mailbox, even one that only a Gmail connector holds, since its answer does not list the accounts it searched. Listing every Gmail connector counts for every mailbox too, even one that only epistole holds.
- An epistole account is known by its alias, and by its address once `create_draft` has shown it since your last message. A mailbox name that matches no account it knows ("your school Gmail" for `example.edu`) is not read as a different mailbox.
- An addressee is a capitalised name ("send Nadia", "Nadia's reply"), not one all in capitals ("HR"); every one a sentence names needs a look. An everyday word ("Will", "April") is not read as a name, but a place or topic in a name's place is ("the trip to Boston", "School: the reply is ready"), so such a sentence can ask for one lookup too many. A name the draft shows only as an unrelated address ("jqr17@") does not match it.
- A sentence that names nobody, such as a heading over a list of drafts, is covered by any one draft seen. The names in the list are not checked.
- With more than 50 drafts in one mailbox, or more than epistole fits in one answer, no single page counts as the whole folder.
- It reads the last 32 MB of the transcript.

## Restart on update

Claude Code updates itself on disk, but an open session keeps running the old binary until you restart it. With `restart_on_update` switched on in `/config`, phylax restarts an idle session onto the installed version and resumes the conversation from its saved transcript. A session with a turn that is not in its transcript is left running.

It runs on the `idle_prompt` notification, which Claude Code sends about a minute after a turn ends, and only when you appear to be away from that terminal and have not typed since. A session in the tab you are looking at is not restarted, and Claude Code does not send the notification again when you leave later, so that session moves after its next reply. The hook goes ahead only when all of these hold:

- The `claude` on `PATH` is a newer version than the session runs. A session on a newer build is never moved to an older one.
- The session's own `sessions/<pid>.json`, in its `CLAUDE_CONFIG_DIR` or else in `~/.claude`, reads `idle`, the session is interactive, and its pid still belongs to the process that wrote the file.
- The session's last turn, ended in this same process, finished with no background task or subagent running and no session cron (`/loop`, CronCreate) scheduled, as the `Stop` hook reports them. A session cron ends with the process, so a session that has one is not restarted. Submitting a prompt clears that record until the turn ends, so a turn you interrupt with Esc, which skips `Stop`, leaves nothing to go on, and the session waits for its next completed turn.
- Every turn this process ran was seen in the session's [transcript](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored). The hook follows this from the `SessionStart` event on. For each turn it looks for the prompt, by its [`prompt_id`](https://code.claude.com/docs/en/hooks#common-input-fields), and for the text of the last reply. Each message in the file names the one before it, and a compaction names the last message it kept. None may be missing between that reply and the turn before. Claude Code writes the file late, so the hook looks at the next event, again when the session goes idle, and once more right before the restart. A turn that is still missing at an event more than 10 seconds later holds the session until its process ends. So it does not matter why a turn was not saved: [saving switched off](https://code.claude.com/docs/en/errors#transcript-saving-is-off-skip-prompt-history), even for one turn, an [outer session that does not save](https://code.claude.com/docs/en/errors#transcript-saving-is-off-child-session-marker), or a full disk.
- No other running process has the same conversation open, as after `claude --continue` in two terminals. One whose session file cannot be read holds the session too, since it may. And the newest message in the transcript follows from this session's last turn. A resume goes on from the newest message, which could be the other process's.
- `CLAUDE_CONFIG_DIR`, when set, is an absolute path. A relative one names another folder once the session changes directory.

It then opens a new tmux window, when the session runs in tmux, or a new Windows Terminal tab, when it runs in WSL. That window counts down 15 seconds, and any key cancels. A cancel holds until the next update. When the countdown ends, the handoff:

1. Checks again that the `claude` on `PATH` is newer and that the session's directory exists. Last of all, right before the signal, it checks the transcript again, that the session is idle with nothing left running, and that the pid is still the same process. Then it sends SIGTERM to the old process and waits for it to exit. After 10 seconds it keeps waiting and says so, and any key stops the wait. A process that never exits is left running, and the window prints the command to resume it once it does. The handoff never sends SIGKILL.
2. Closes the old shell, or in tmux respawns the old pane in place. Either happens only when the old session was the pane's first process, or the only child of the tab's or pane's top shell. A shell with a job, an editor's terminal or a nested shell is left open, and in tmux the session resumes in the new window instead.
3. Runs `claude --resume <session id>` from the directory the session started in, with its launch flags `--model`, `--effort`, `--permission-mode`, `--agent`, `--agents`, `--settings`, `--setting-sources`, `--plugin-dir`, `--add-dir`, `--mcp-config`, `--strict-mcp-config`, `--allowedTools`, `--disallowedTools`, `--fallback-model`, the system-prompt flags, `--dangerously-skip-permissions`, `--allow-dangerously-skip-permissions`, `--chrome`, `--ide` and `--verbose`. Every other argument is dropped, including a positional prompt and the session flags (`--resume`, `--continue`, `--fork-session`, `--session-id`, `--worktree`, `--name`). Once the old process has exited, the session always resumes: when the old pane or tab cannot take it, or the directory has gone, it resumes in the new window instead.

The resumed session keeps the effort and permission mode its last turn ended with. Unless that turn ended in bypass mode, `--dangerously-skip-permissions` becomes `--allow-dangerously-skip-permissions`, so bypass stays one shift+tab away instead of switching back on. For the model, `/model` saves its choice as your default, so the resume normally starts on the same model and keeps aliases such as `opusplan` and a `[1m]` context window. An `ANTHROPIC_MODEL` set for the old process becomes `--model`, since the new window does not inherit it. The resume also gets the `CLAUDE_CONFIG_DIR` of the old session, or none if that had none, and it saves its messages even when the new window has `CLAUDE_CODE_SKIP_PROMPT_HISTORY` set. Only when the model a resume would start on (the `--model` flag, else your settings) is a different family from the session's latest reply, as happens after another session changes the default, is that reply's exact model id passed.

When Claude exits in the new tab, you are left in a login shell, as before.

When a newer version is installed but something holds the session (a background task, a subagent or a session cron still running, no completed turn recorded, the turn recorded by another process, a turn that is not in the transcript, a conversation that is open in another process, or a process the hook did not see start), the hook writes the reason to its log, `$XDG_RUNTIME_DIR/phylax-restart-<uid>/log`. Each hold is logged once, and again when its reason changes or after it has lifted, so the log answers why a session has not moved. A relative `CLAUDE_CONFIG_DIR` is logged whether or not a newer version is installed.

A launcher that fails (tmux or `wt.exe` exiting non-zero) frees the next idle prompt to try again. A launch that reports success but whose handoff never runs, such as a Windows Terminal tab that timed out, holds that session for 10 minutes before the next attempt.

In any other terminal, the hook tells you once per session that it cannot restart there and does nothing else. Sessions started with `--bg` are never restarted.

### Closing the old Windows Terminal tab

Windows Terminal's default `closeOnExit` closes a tab only when its shell exits with code 0, and a shell ended by a signal exits with 129. To let the old tab close cleanly, add this to `~/.bashrc` (bash 5.1 or newer, which runs every entry of a `PROMPT_COMMAND` array):

```bash
# phylax restart_on_update: close this tab once its Claude session has moved to a new one
__phylax_restart_close() {
  local m="${XDG_RUNTIME_DIR:-/tmp}/phylax-restart-$UID/close-$$"
  if [ -e "$m" ] && [ -z "$(jobs -p)" ]; then rm -f "$m"; exit 0; fi
}
PROMPT_COMMAND+=(__phylax_restart_close)
```

A snippet from before the move to phylax checks `techne-restart-$UID`; replace it with this one.

In zsh, put the same function in `~/.zshrc` and register it with `precmd_functions+=(__phylax_restart_close)` instead of the last line.

Without it, the handoff sends the shell SIGHUP, and the tab stays open showing the exit code until you close it. A shell that has a job by then is left open either way. Tabs the handoff opens close themselves without the snippet.

### Limits

- The session file is undocumented Claude Code state. When a field is missing or changes meaning, the check fails and nothing restarts.
- A session that was already open when you switched the option on, updated phylax with `/reload-plugins`, or switched hooks off and on is not restarted if the hook has no record of its start. Its transcript cannot show what is missing from it. The same goes for a session in which Claude Code stopped the hook at its time limit. Start a new session, or exit and resume it. A conversation forked with `--fork-session` is held too.
- The hook does not notice a turn that ran while hooks were switched off, or a lost message that no later one names, such as one of several tool results that came back together. A restart loses it, and can lose everything before it too, since a resume may stop at the gap.
- A turn ended by Esc or an API error has no last reply to look for. It is checked by its prompt, and by the messages that the next turn follows from.
- A prompt that never reaches Claude, because another hook blocked it or you pressed Esc while hooks checked it, can hold its session: the hook sees it sent and does not find it saved. So does a turn that ends without text.
- It needs Claude Code 2.1.196 or later, the first version whose hooks get a `prompt_id`. The lines of a transcript are undocumented. If they change, the hook finds no turn, and nothing restarts.
- A prompt that you send, or a second process that opens the conversation, in the moment between the last check and the stop signal is not noticed.
- Text typed into the prompt but not sent is lost on restart. The countdown takes focus, so a key pressed in the new tab cancels the restart.
- A session whose directory path contains `;` is not restarted under Windows Terminal, which reads `;` as a separator between its own commands.
- `restart_on_update` works on Linux and WSL only, since it reads `/proc`. It needs `python3` 3.9 or newer, and `tmux`, or `wt.exe` under WSL. It keeps its state and a log in `$XDG_RUNTIME_DIR/phylax-restart-<uid>/`, or under `/tmp` when that is unset, and does nothing unless that directory is yours and private.

## Budget mode

`budget_mode` routes work to cheaper models while the usage allowance burns faster than time passes. Claude Code hands the 5-hour and 7-day `rate_limits` only to the [status line](https://code.claude.com/docs/en/statusline), never to hooks, so the status line saves them and the hooks read the saved copy.

**Set it up.** Switch `budget_mode` on in `/config`, start a new session (its SessionStart hook copies `budget_snapshot.py` to the plugin's data folder, a path that survives plugin updates), and put the copy in front of your status line command in `settings.json`. `/phylax:setup` prints the line with the real path:

```json
"statusLine": {
  "type": "command",
  "command": "{ python3 ~/.claude/plugins/data/phylax-techne/budget_snapshot.py || cat; } | <your status line command>"
}
```

The snapshot passes the status line's input through unchanged, so whatever followed still renders, and `|| cat` keeps it rendering if the copy is ever missing. With no status line of your own, use `python3 <copy> > /dev/null` so the payload is not printed. Every session on the account writes the one file, and an idle session re-renders with the usage of its last response, so a reading of a window that already reset, or of the same window used less, is dropped; a live window with another reset (the next window, or another account after `/login`) replaces the stored one. An unchanged reading under five minutes old is not rewritten. It writes `phylax-budget.json` in the account's Claude config folder (`$CLAUDE_CONFIG_DIR`, or `~/.claude`), so two accounts keep two files. Pass a path argument, and set `budget_state_file` to the same path, to keep it elsewhere.

**Who pays.** The level routes background agents (sessions launched with `PHYLAX_BUDGET_ROLE=background`) and the interactive sessions you opt in with `PHYLAX_BUDGET=on`. Every other session keeps normal routing, so a deliberately heavy session keeps Opus while the background fleet sees the extra burn in the pace and gets leaner.

| Setting | Effect |
|---|---|
| `PHYLAX_BUDGET_ROLE=background` at launch | The session is routed by the level. |
| `PHYLAX_BUDGET=on` at launch | An interactive session opts in. |
| `PHYLAX_BUDGET=normal` at launch | The session keeps normal routing, whatever its role. |
| [`/phylax:budget off [hours]`](skills/phylax-budget.md) | Opted-in interactive sessions keep normal routing until the pause ends (4 hours by default); `on` ends it, `status` shows it. Background agents keep paying. |

**Levels.** Each window gets a level from its pace, the percent used minus the percent of the window already gone, and the higher window decides. A seat that reports only the 5-hour window still gets a level.

| Level | When (defaults) | What sessions are told |
|---|---|---|
| normal | below both lean marks | Opus writes and reviews. Nothing is added. |
| lean | pace 10 points ahead (`budget_lean_pace`), or 80% used (`budget_lean_used`) | Sonnet implements and runs research and the first review rounds; Opus reviews only the final round of a risky diff; Haiku does mechanical edits and digests. |
| frugal | pace 25 points ahead (`budget_frugal_pace`), or 95% used (`budget_frugal_used`) | Lean, plus no parallel Opus subagents, review rounds capped at 2, and Haiku for every digest. An `Agent` call that names Opus, Fable or `best` runs on Sonnet unless its description contains "final review". |

A routed session hears the table at start when the level is lean or frugal and again each time the level changes; when the level falls back to normal, at a prompt, on resume or after a compaction, it hears one line saying so. Frugal moves a call that names a model above Sonnet (`opus`, `fable`, `best`, or a `claude-opus-` or `claude-fable-` ID) to Sonnet through the hook's `updatedInput`, which replaces a tool's arguments before it runs ([hooks docs](https://code.claude.com/docs/en/hooks#pretooluse-decision-control)), and leaves the permission prompt as it was. That `updatedInput` applies with no permission decision was tested on Claude Code 2.1.302.

**Limits.** A hook cannot change the main session's model; start sessions with `claude --model sonnet` from your launcher for that. The snapshot holds the last value the status line saw, so a level is as fresh as the last response in any session on that account; a snapshot over a day old, or a window past its reset, reads normal. `rate_limits` reaches the status line only on claude.ai Pro and Max plans, or through a Claude apps gateway that sets a spend limit, and only after a session's first response ([status line docs](https://code.claude.com/docs/en/statusline)).

## Per-skill configuration

Most skills read additional repo-local config when needed (e.g. `techne:audit` looks for a `Makefile`; `techne:docs-site` looks for `zensical.toml`). See each skill's page for specifics.

## How it fits together

```
~/.claude/techne.toml      ← user-controlled sister-repo registry
~/.claude/plugins/...      ← installed techne, graphe, dokimasia, heuresis, epistole, schole, phylax and keryx plugins
~/.claude/settings.json    ← pluginConfigs: hook options set in /config
<repo>/.claude/...         ← per-repo overrides (skill-context, etc.)
<repo>/Makefile, logs/, zensical.toml, ... ← what individual skills read
```
