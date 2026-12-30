---
description: "phylax:setup proves that each phylax option that is on works, by sending its hook one bad and one good call, and checks what the options need: the Claude Code version for the guard mod, python3, git, gitleaks, and for the restart, tmux or Windows Terminal and its state folder."
---

# `phylax:setup`

Prove that each phylax option that is on works, and check what it needs.

Part of [phylax](../plugins/phylax.md): `/plugin install phylax@techne`, then switch options on in `/config`.

## When to use

After installing or updating phylax, when a guard or a restart does not seem to fire, or to learn how to switch an option on.

## Usage

```text
/phylax:setup
```

The skill runs a doctor script, then follows the [setup runbook](https://github.com/ajbarea/techne/blob/main/plugins/phylax/AGENTS.md). Options are switched in `/config`, not by Claude. After you change one, run `/reload-plugins` and the skill again.

## What it checks

For each option that is on, the doctor starts the hook as Claude Code does and sends it made-up calls: at least one it must act on, and one it must leave alone. The option is `ok` only when every answer is right. Otherwise the line says what was sent, what was expected and what came back, or why it could not be tested. `n/a` is off, by `/config` or by your git config for every repo.

The hooks run in the environment that Claude Code gives them: that of the session's own process, with the `env` of your settings files. A Bash command gets more, from `.bashrc` for example, so the doctor does not test in its own. The other lines below are about that environment too.

The calls are harmless. No command in them is run, the repositories they name are made in a temporary folder that is deleted afterwards, and nothing is added to your denied-calls log. The key in the `block_secrets` call is made up each time and stays on your machine.

If `ggshield` scans your commits, the doctor tests `block_secrets` with gitleaks instead and says that ggshield was not tested. To test it, ask Claude to run the doctor with `test_ggshield=true`, which sends the made-up key to GitGuardian.

For `restart_on_update` the doctor tests only the hook's records: one made when a session starts, and one of a turn, written when the turn ends and dropped when the next one starts or the session ends. It does not move a session.

The other lines check what the options that are on need.

| Check | Matters when |
|---|---|
| `hooks-file` | Any option is on. Compares every file in the plugin's `hooks/` folder with the digest this version ships, so it also covers the guard mod and the hooks the doctor does not run. A line ending is no difference. |
| `hooks-on` | Any option is on. Says whether every start flag, `CLAUDE*` variable and settings key of the session [is known](#what-ready-needs) to leave the hooks alone, and whether the doctor could see what the hooks get. |
| `installed` | Any option is on. Checks that `claude plugin list` shows one enabled phylax, and that its hooks are those the doctor tested. |
| `mod` | A git guard is on (`block_attribution_trailers`, `block_commits_md`, `warn_main_checkout_commit`, `block_secrets`, `block_long_bodies`, `block_skipped_hooks` or `block_piped_gate`). Claude Code 2.1.287 or later runs the guards from a mod, and 2.1.288 fixed that mod breaking Bash in worktree subagents. Older versions run them from the command hook, so this line is optional. It also says when the tested copy has no mod. |
| `fail-closed` | A guard that refuses is on. Claude Code 2.1.295 or later refuses the call when the guard itself crashes; older versions may let it run, so this line is optional. |
| `python3` | Any option is on. 3.9 or newer. |
| `git` | A git guard is on. |
| `gitleaks` | `block_secrets` is on. 8.19 or newer. |
| `ggshield` | `block_secrets` is on. `optional` when ggshield scans your commits and was not tested; the `block_secrets` line then says `tested with gitleaks only`. |
| `proc`, `launcher`, `claude`, `session-file`, `state-dir` | `restart_on_update` is on: `/proc`, tmux or Windows Terminal, the `claude` on PATH, the file Claude Code keeps for this session, whether the hook has followed it from its start and found its turns saved, and a private state folder that the hook can make and write. |
| `email-timezone` | `email_greeting` is on: the time zone it reads the clock in, and whether this system knows it. |
| `budget` | `budget_mode` is on: the level it reads now and the usage file, whether this session is routed by it (background, interactive or opted in), and any running `/phylax:budget off` pause; or the status line step to add when no snapshot exists yet. |
| `denied-calls` | A guard that refuses is on: how many calls it refused in the last 7 days, and the log's path. |

## What `ready` needs

The doctor says `ready` only when it knows every part of your session: its start flags, its `CLAUDE*` variables, each key in its settings and its plugins. [A short list](https://github.com/ajbarea/techne/blob/main/plugins/phylax/skills/setup/scripts/harmless.py) names the parts that leave the hooks alone, each group with the reason. Anything else is `not proven`, with its name and one next step. That does not mean it is harmful: a part that is new to the doctor counts too.

A session started with `claude`, `claude --continue`, `claude --resume ID` or `claude --model NAME` in a Linux or WSL terminal can be `ready`. macOS and Windows do not show the environment of a session's process, so there `hooks-on` is always `not proven`; the lines of the options still say whether each guard works in this command's environment.

The doctor does not work out which setting wins, except for `env`. It asks Claude Code itself which plugins are enabled (`claude plugin list`) and which settings files it cannot use whole (`claude doctor`). It asks the program your session runs, which can differ from the `claude` on PATH.

| What | What the doctor does |
|---|---|
| Start flags | Compares each with the list. |
| `CLAUDE*` variables | Compares each with the list: those the session started with, those in this command and those in `env` settings. |
| Keys in the settings | Compares each with the list, in every place below. `disableAllHooks` and `allowManagedHooksOnly` pass only when they are `false`. |
| `--settings` | Reads the text or the file, and gives it to Claude Code too. Claude Code reads such a file only when the session starts, so one that changed since is `not proven`. So is a relative path. |
| The variables that a hook gets | Puts the `env` of the settings files over the variables the session started with, in Claude Code's order, and runs every call in the result. A project's value that this command does not have is `not proven`, and so are two managed values, or two from `--settings`, that differ. |
| Managed settings files | Reads `managed-settings.json` and the files in `managed-settings.d`. |
| Settings sent from claude.ai | Reads the copy Claude Code saves. |
| macOS configuration profile | Reads the one for the machine and the one for you. |
| Windows settings, also in WSL | Reads the managed file and both registry policies, whether or not WSL inherits them. |
| User settings | Reads `~/.claude/settings.json`, or the one in `CLAUDE_CONFIG_DIR`. |
| Project settings, shared and local | Reads both files in the current folder, in the one the session started in, and in each folder above. |
| The main checkout's settings, in a worktree | Reads both files there, wherever the worktree is. |
| A settings file that is not read whole | Names the file. Claude Code ignores a whole file for one value of a wrong type. |
| A plugin that settings enable and Claude Code does not list | Names it. Such a plugin can still load when a session starts. |
| A phylax from claude.ai | Finds it among the plugins Claude Code copied from your account. |
| More than one phylax | Names them. Claude Code runs the hooks of only one plugin of a name, and the name in the plugin's own manifest counts. |
| A phylax that is off or not installed | Reads `claude plugin list`. |
| A project's own phylax, before you trust the folder | Finds it in `claude plugin list`. |
| An app that starts the session | Finds an editor, the desktop app or an SDK program, which can pass settings of its own. |
| The session's own process | Checks that it is Claude Code, and reads its flags and its variables from `/proc`. |
| Where that process runs | Compares its namespaces (mounts, network, users), root folder, limits and rights with this command's. A sandbox around the command, for one, is `not proven`. |
| `CLAUDE_CODE_SHELL_PREFIX` | Starts each hook through it, as Claude Code does. |

## What it cannot see

The doctor starts the hooks itself. So `ready` does not prove that Claude Code obeys them in your session. It also does not run the guard mod, or see what a folder added with `/add-dir` switches on. It reads the files as they are now, so it misses what the session still holds from before: a variable taken out of a settings file or set by a folder you have left with `/cd`, or hooks loaded before an update without `/reload-plugins`. It tests in the current folder only, and gives the hooks folders of its own for state, configuration and temporary files. It does not compare variables that have no `CLAUDE` in their name with a list: it shows what they do to the hooks, not what they do to Claude Code. The hook for the restart itself and the ones for Antigravity and Copilot CLI are compared with the shipped ones, not run. A few calls also do not prove that a guard catches every form of a command; the plugin's own tests cover more. The `not-seen` line says so each time.

## Output

Each line starts with `ok`, `missing`, `optional` or `n/a`, then the check's name and a detail. A `missing` or `optional` line is followed by one or more `fix:` lines. The last line is `result: ready`, or `result: missing` with the names of the required checks that failed. The doctor exits 0 when nothing required is missing, which includes every option that is on.

## See also

- [phylax plugin](../plugins/phylax.md): options, install and troubleshooting.
- [Configuration](../configuration.md#guards): what each guard reads.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/phylax/skills/setup/SKILL.md) holds the full instructions Claude follows for this skill.
