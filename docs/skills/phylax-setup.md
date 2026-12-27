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

For each option that is on, the doctor starts the hook as `hooks.json` does and sends it two made-up calls: one it must act on, and one it must leave alone. The option is `ok` only when both answers are right. Otherwise the line says what was sent, what was expected and what came back, or why it could not be tested. `n/a` is off, by `/config` or by your git config for every repo.

The calls are harmless. No command in them is run, the repositories they name are made in a temporary folder that is deleted afterwards, and nothing is added to your denied-calls log. The key in the `block_secrets` call is made up each time. If you use `ggshield`, it goes to GitGuardian as a commit's text would.

For `restart_on_update` the doctor tests only that the end and the start of a turn are recorded; it does not move a session.

The other lines check what the options that are on need.

| Check | Matters when |
|---|---|
| `hooks-on` | Any option is on. Finds `disableAllHooks` in the managed, project and user settings files, and `allowManagedHooksOnly` in the managed ones. Either stops phylax's hooks. A phylax that your organization forces on is spared, except by its own `disableAllHooks`. |
| `installed` | Any option is on. Compares the tested plugin folder with the one `claude plugin list` says new sessions run. |
| `mod` | A git guard is on (`block_attribution_trailers`, `block_commits_md`, `warn_main_checkout_commit`, `block_secrets` or `block_long_bodies`). Claude Code 2.1.287 or later runs the guards from a mod, and 2.1.288 fixed that mod breaking Bash in worktree subagents. Older versions run them from the command hook, so this line is optional. It also says when the tested copy has no mod. |
| `fail-closed` | A guard that refuses is on. Claude Code 2.1.295 or later refuses the call when the guard itself crashes; older versions may let it run, so this line is optional. It is `missing` when a hook in `hooks.json` no longer asks for that. |
| `python3` | Any option is on. 3.9 or newer. |
| `git` | A git guard is on. |
| `gitleaks` | `block_secrets` is on. 8.19 or newer. |
| `proc`, `launcher`, `claude`, `state-dir` | `restart_on_update` is on: `/proc`, tmux or Windows Terminal, the `claude` on PATH, and a private state folder. |
| `email-timezone` | `email_greeting` is on: the time zone it reads the clock in, and whether this system knows it. |
| `budget` | `budget_mode` is on: the level it reads now and the usage file, whether this session is routed by it (background, interactive or opted in), and any running `/phylax:budget off` pause; or the status line step to add when no snapshot exists yet. |
| `denied-calls` | A guard that refuses is on: how many calls it refused in the last 7 days, and the log's path. |

## What it cannot see

The doctor starts the hooks itself. So `ready` does not prove that Claude Code obeys them in your session. It also does not run the guard mod, and it cannot see a setting given with `--settings`, by claude.ai or by a device policy. The `not-seen` line says so each time. Two calls also do not prove that a guard catches every form of a command; the plugin's own tests cover more.

## Output

Each line starts with `ok`, `missing`, `optional` or `n/a`, then the check's name and a detail. A `missing` or `optional` line is followed by one or more `fix:` lines. The last line is `result: ready`, or `result: missing` with the names of the required checks that failed. The doctor exits 0 when nothing required is missing, which includes every option that is on.

## See also

- [phylax plugin](../plugins/phylax.md): options, install and troubleshooting.
- [Configuration](../configuration.md#guards): what each guard reads.

## Full instructions

[`SKILL.md` on GitHub](https://github.com/ajbarea/techne/blob/main/plugins/phylax/skills/setup/SKILL.md) holds the full instructions Claude follows for this skill.
