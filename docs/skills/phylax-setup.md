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

For each option that is on, the doctor starts the hook as `hooks.json` does and sends it made-up calls: at least one it must act on, and one it must leave alone. The option is `ok` only when every answer is right and `hooks.json` starts its hooks as this version of phylax ships them. Otherwise the line says what was sent, what was expected and what came back, or why it could not be tested. `n/a` is off, by `/config` or by your git config for every repo.

The calls are harmless. No command in them is run, the repositories they name are made in a temporary folder that is deleted afterwards, and nothing is added to your denied-calls log. The key in the `block_secrets` call is made up each time and stays on your machine.

If `ggshield` scans your commits, the doctor tests `block_secrets` with gitleaks instead and says that ggshield was not tested. To test it, ask Claude to run the doctor with `test_ggshield=true`, which sends the made-up key to GitGuardian.

For `restart_on_update` the doctor tests only the record of a turn: written when the turn ends, dropped when the next one starts or the session ends. It does not move a session.

The other lines check what the options that are on need.

| Check | Matters when |
|---|---|
| `hooks-file` | Any option is on. Compares every file in the plugin's `hooks/` folder with the digest this version ships, so it also covers the guard mod and the hooks the doctor does not run. A line ending is no difference. |
| `hooks-on` | Any option is on. Looks in every place that [can switch the hooks off](#what-can-switch-the-hooks-off). |
| `installed` | Any option is on. Compares the tested plugin folder with each one that `claude plugin list` or this session's flags say sessions here can run. |
| `mod` | A git guard is on (`block_attribution_trailers`, `block_commits_md`, `warn_main_checkout_commit`, `block_secrets` or `block_long_bodies`). Claude Code 2.1.287 or later runs the guards from a mod, and 2.1.288 fixed that mod breaking Bash in worktree subagents. Older versions run them from the command hook, so this line is optional. It also says when the tested copy has no mod. |
| `fail-closed` | A guard that refuses is on. Claude Code 2.1.295 or later refuses the call when the guard itself crashes; older versions may let it run, so this line is optional. |
| `python3` | Any option is on. 3.9 or newer. |
| `git` | A git guard is on. |
| `gitleaks` | `block_secrets` is on. 8.19 or newer. |
| `ggshield` | `block_secrets` is on. `optional` when ggshield scans your commits and was not tested; the `block_secrets` line then says `tested with gitleaks only`. |
| `proc`, `launcher`, `claude`, `state-dir` | `restart_on_update` is on: `/proc`, tmux or Windows Terminal, the `claude` on PATH, and a private state folder. |
| `email-timezone` | `email_greeting` is on: the time zone it reads the clock in, and whether this system knows it. |
| `budget` | `budget_mode` is on: the level it reads now and the usage file, whether this session is routed by it (background, interactive or opted in), and any running `/phylax:budget off` pause; or the status line step to add when no snapshot exists yet. |
| `denied-calls` | A guard that refuses is on: how many calls it refused in the last 7 days, and the log's path. |

## What can switch the hooks off

Each of these can stop phylax's hooks, or the plugin itself. When one does, the doctor names it and is not ready. When it cannot see one, the line says `not proven`, which is not ready either.

| Place or key | What the doctor does |
|---|---|
| `disableAllHooks` | Finds it in every settings file below. A phylax that your organization forces on is spared, except by its own `disableAllHooks`. |
| `allowManagedHooksOnly` | Finds it in your organization's settings, the only ones where it counts. A phylax that they force on is spared. |
| `enabledPlugins` | Finds `false` for phylax in the highest settings file that names it. |
| `env` in a settings file | Finds the two variables below in it. |
| `disableCommandPluginSources` | Says `not proven`: it cannot see how the marketplace fetches phylax. |
| `policyHelper` | Says `not proven`: a program makes these settings. |
| Managed settings files | Reads `managed-settings.json` and the files in `managed-settings.d`. |
| Settings sent from claude.ai | Reads the copy Claude Code saves, and the settings that count without it. |
| macOS configuration profile | Reads the one for the machine and the one for you. |
| Windows registry | Reads the policy for the machine and the one for you. |
| Windows settings inside WSL | Reads them when they say that WSL inherits them. |
| User settings | Reads `~/.claude/settings.json`, or the one in `CLAUDE_CONFIG_DIR`. |
| Shared project settings | Reads `.claude/settings.json` in the current folder, in the one the session started in, and in each folder above. |
| Local project settings | Reads `.claude/settings.local.json` there and at the root of the repository. |
| The main checkout's local settings, in a worktree | Reads them, wherever the worktree is. |
| A settings file that cannot be read | Says `not proven`, and names the file. |
| `--settings` | Reads the file or the text given. |
| `--setting-sources`, `--restricted` | Leaves out the same files, and checks that phylax is still enabled. |
| `--bare`, `--safe-mode` | Finds them in the session's flags. |
| `CLAUDE_CODE_SIMPLE`, `CLAUDE_CODE_SAFE_MODE` | Finds them in the environment. |
| `--plugin-dir`, `CLAUDE_CODE_PLUGIN_DIRS` | Compares a phylax they load with the tested one. A zip file is `not proven`. |
| `--plugin-url` | Says `not proven`. |
| `CLAUDE_CODE_SHELL_PREFIX` | Starts each hook through it, as Claude Code does. |
| A phylax that is off or not installed | Reads `claude plugin list`. Says `not proven` when phylax is not in it. |
| A project's own phylax, before you trust the folder | Says `not proven`. |
| An app that starts the session | Says `not proven` in an editor, the desktop app or an SDK program, which can pass settings of its own. |
| A background session | Says `not proven`: it can take over flags from another session. |
| A run with `-p` | Says `not proven`: it can use organization settings that are saved nowhere. |
| A session whose flags cannot be read | Says `not proven`, also when the doctor runs outside a session. macOS and Windows show no exact values, so there `--settings`, `--setting-sources` and `--plugin-dir` are `not proven`. |

## What it cannot see

The doctor starts the hooks itself. So `ready` does not prove that Claude Code obeys them in your session. It also does not run the guard mod. The hook for the restart itself and the one for Antigravity are compared with the shipped ones, not run. A few calls also do not prove that a guard catches every form of a command; the plugin's own tests cover more. The `not-seen` line says so each time.

## Output

Each line starts with `ok`, `missing`, `optional` or `n/a`, then the check's name and a detail. A `missing` or `optional` line is followed by one or more `fix:` lines. The last line is `result: ready`, or `result: missing` with the names of the required checks that failed. The doctor exits 0 when nothing required is missing, which includes every option that is on.

## See also

- [phylax plugin](../plugins/phylax.md): options, install and troubleshooting.
- [Configuration](../configuration.md#guards): what each guard reads.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/phylax/skills/setup/SKILL.md) holds the full instructions Claude follows for this skill.
