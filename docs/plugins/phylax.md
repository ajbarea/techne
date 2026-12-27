---
description: phylax plugin, opt-in Claude Code hooks. Block attribution lines in commits and PRs, block staging COMMITS.md, refuse commits and pushes that carry a secret, refuse issue and PR bodies past their length budget, warn on main-checkout commits, refuse subagent calls that would silently inherit the session's model, check the drafts before a message calls an email unsent, restart an idle session onto an updated Claude Code, and route work to cheaper models while usage burns too fast.
---

# phylax

phylax adds opt-in Claude Code hooks. Each is off until you switch it on in `/config`.

## Use it when

- A repo or an employer bans attribution lines in commit messages and PR bodies.
- A `COMMITS.md` scratchpad must never be committed.
- A commit or push must never carry a secret.
- Issue and PR bodies should stay short, with the depth folded away.
- You work with several Claude sessions and want a warning before committing in a main checkout that has linked worktrees.
- A subagent should never silently inherit the session's model.
- Claude should look at your drafts before it tells you to send an email you may have sent already.
- You leave sessions open and want them moved onto an updated Claude Code without losing the conversation.

## Install

```text
/plugin marketplace add ajbarea/techne
/plugin install phylax@techne
```

## Needs

Claude Code 2.1.288 or later for the guard mod. On 2.1.287 the mod runs but breaks Bash in worktree subagents, and on an older version the guards run from the command hook instead. Any option that is on needs python3 3.9 or newer; the git guards also need git, and `block_secrets` needs [gitleaks](https://github.com/gitleaks/gitleaks) 8.19 or newer. `restart_on_update` needs Linux or WSL, plus tmux or Windows Terminal, and the `claude` command on PATH.

## Set up

Switch the options you want on in `/config`, under the phylax plugin's options. Then run `/reload-plugins` and `/phylax:setup`. It sends each option that is on bad and good calls, checks every answer, and compares `hooks.json` with the one this version ships. `ok` means on and working; `missing` means on but not working or not proven, with the reason; `n/a` means off. It also checks what the options need, whether a settings file stops hooks, and whether new sessions run the copy it tested. It cannot see whether Claude Code obeys the hooks in your session ([what it cannot see](../skills/phylax-setup.md#what-it-cannot-see)). The last line is `result: ready`, or `result: missing` with the names of the required checks that failed. Claude follows the [setup runbook](https://github.com/ajbarea/techne/blob/main/plugins/phylax/AGENTS.md).

## Skills

| Skill | Use it to |
|---|---|
| [`phylax:budget`](../skills/phylax-budget.md) | Pause or resume budget mode for interactive sessions, or show where it stands. |
| [`phylax:setup`](../skills/phylax-setup.md) | Prove that each option that is on works, and check what it needs. |

## Configuration

| Option | What it does |
|---|---|
| `block_attribution_trailers` | Refuses `git commit` and `gh pr create`, `gh pr edit` or `gh pr merge` when the message, title or body has a `Claude-Session`, `claude.ai/code/session`, `Co-Authored-By: Claude` or `Generated with Claude Code` line, and blanks the trailer and footer Claude Code asks Claude to write. |
| `block_commits_md` | Refuses `git add` of a file named `COMMITS.md`, and `git commit` when the commit would include one. |
| `warn_main_checkout_commit` | Warns, without blocking, when `git commit` runs in a repo's main checkout while linked worktrees exist. |
| `block_secrets` | Refuses `git commit` when what it would add holds a secret, and `git push` when a commit it would send does. gitleaks scans both; with `GITGUARDIAN_API_KEY` set and `ggshield` installed, `ggshield` scans commits. |
| `block_long_bodies` | Refuses a `gh` command that writes an issue, a pull request or a comment when the body's visible text (outside `<details>`) runs past its budget: about 150 words for a PR or a comment, 300 for an issue. |
| `block_background_loops` | Refuses a background command that waits in a `while` or `until` loop with no time limit, and a foreground one when the loop runs `sleep`, and names the bounded forms. |
| `block_pkill_full` | Refuses `pkill -f` and `pgrep -f`, whose pattern also matches the shell that runs them, and names `kill PID` or `pkill -x NAME` instead. |
| `require_subagent_model` | Refuses an `Agent` call to a built-in agent type that runs on the session's model (`general-purpose`, `claude`, `Explore` or `Plan`, or no type) when it names no `model`. Other agent types are left to their own definitions, since a model named in the call would override one the definition pins. A managed, project or user agent that reuses one of those names replaces the built-in, so its own `model` decides: a model it names allows the call, `inherit` refuses it, and none is treated like `general-purpose`'s. Definitions passed with `--agents` or found in an `--add-dir` folder are not visible to the hook. A `CLAUDE_CODE_SUBAGENT_MODEL` that names a model (not `inherit`) satisfies it for `general-purpose` and `claude`; `Explore` and `Plan` pin `inherit`, which wins over that variable. While `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` or `CLAUDE_CODE_COORDINATOR_FORCE_WORKER_INHERIT_MODEL` is set, Claude Code drops or withholds the call's model, so the guard stands down. |
| `email_greeting` | Refuses an epistole `create_draft` or `update_draft`, or a Gmail connector `create_draft`, `update_draft`, `send_message` or `reply` (a second Gmail connector too), whose body does not open with `Good morning` before 12:00, `Good afternoon` from 12:00 to 17:00 or `Good evening` after, or opens with `Hi`, `Hello`, `Hey` or `Dear`. A first line in another language passes: one opening with a common Spanish, Portuguese, French, Italian or German greeting (`Hola`, `Bonjour`, `Guten Tag`), or holding a letter outside ASCII. Within 10 minutes of 12:00 or 17:00 either greeting passes. It checks both the plain-text body and the HTML body's visible text; an update that keeps the body passes. `email_timezone` sets the clock (an IANA name such as `America/New_York`; empty is this machine's local time), and a name the system does not know refuses every draft until it is fixed. Needs `python3` only. |
| `check_sent_drafts` | Refuses to end a turn, once, when the final message tells you an email, reply or draft is still waiting to be sent and Claude has not looked at the drafts folder since your last message. The refusal names the call to make. The message is already on screen when the hook runs, so Claude corrects it in the same turn. [What counts as a look](../configuration.md#check-sent-drafts). |
| `restart_on_update` | Moves an idle session onto an updated Claude Code in a new tmux window or Windows Terminal tab, keeping the conversation. Any key during the 15 second countdown cancels it. |
| `budget_mode` | While the 5-hour or 7-day usage runs ahead of the time gone, tells each routed session to route work to Sonnet and Haiku, and in frugal runs an `Agent` call that names Opus, Fable or `best` on Sonnet unless its description says "final review". Routes background agents (`PHYLAX_BUDGET_ROLE=background`) and opted-in interactive sessions (`PHYLAX_BUDGET=on`); [`/phylax:budget`](../skills/phylax-budget.md) pauses the latter. Reads the usage the status line saves; `budget_lean_pace`, `budget_lean_used`, `budget_frugal_pace`, `budget_frugal_used` and `budget_state_file` tune it. |

[Configuration](../configuration.md#guards) describes what each guard reads and its limits, [Restart on update](../configuration.md#restart-on-update) the restart, and [Budget mode](../configuration.md#budget-mode) its levels and the status line step it needs. To turn a git guard off in one repo, set its camelCase git config key, such as `git config phylax.blockCommitsMd false`.

## Denied-calls log

Each refusal from a guard above is one JSON line in `~/.local/state/phylax/denied-calls.jsonl` (1 MB, then rotated to `.jsonl.1`), mode 0600, never sent anywhere. It has the keys of [the shared log schema](../skills/logging.md) (`level`, `event`, `message`, `version` and the rest). Its `ts` is UTC, and when the session runs under a W3C `TRACEPARENT` (passed in the environment by whatever launched it), the line carries that `trace_id` and `span_id`, so a refusal joins the rest of its unit of work in a merged timeline. The same session's next call that a phylax hook sees (a `Bash` or `run_command`, `Agent` or `Task`, or email-draft call; other tools run no phylax hook) is logged under the same `id`, with `same_action` (a word-overlap guess that it runs the same kind of action: commit after commit, push after push, a draft after a greeting refusal) and `seconds_after`. When Claude Code runs several calls at once, the next call can be one sent in the same batch as the refused one, before the refusal was seen; a small `seconds_after` marks it. Of two calls at once, only one logs. Commands and reasons pass through a redactor for token shapes (GitHub, GitLab, OpenAI, Anthropic, AWS, Slack, Google, Stripe, Hugging Face, PyPI, npm, JWTs), private key blocks, URL credentials, command-line credentials, spaced, attached or quoted and anywhere in the call once it names the command, which also redacts the same flag on another command in the line: for git, a `user:pass@` proxy and `--smtp-pass`/`sendemail.smtpPass`; for curl, `-u`/`-U` (bundled too, as in `-su`), `--proxy-user`, `-x user:pass@proxy`, `-b`/`--cookie`, `--pass`, `-E`/`--cert`, `--proxy-pass`, `--proxy-cert` and `--oauth2-bearer`; for wget, `password =` settings; for gh, `secret set --body`; for uv and twine, `publish`/`upload`/`auth login` `-p` and `-t`; for npm, `set` and `config set` `…_authToken` or `…_password`; for docker, `login -p`; for kubectl, `config set users.….token`, `password` or `client-key-data` and `--from-literal`; for aws, `--value`, the `--sse-c` keys, `aws_secret_access_key` and `ParameterValue=`; for gcloud, `proxy/password`; for az, `-p`, `--value` and the `--account-key` style key flags; for sshpass, `-p`, and for ssh-keygen, `-N` and `-P`; for the mysql tools, `-p`, `password X`, `user:pass@host` and SQL that sets a password, which psql's `-c` and `password=` get too. Then the values of any flag whose name holds token, password, secret or api-key (`--secret-string`, `--client-secret`), credential headers after `-H` or in `http.extraHeader` (`Authorization`, `PRIVATE-TOKEN`, `X-API-Key`, a subscription key, `Cookie`; a scheme word such as `Bearer` stays), a long token as a URL's whole userinfo, `Authorization` values after a scheme word such as `token` or `Bearer`, `Bearer` and `Basic` credentials (16+ characters mixing upper and lower case with a digit, `+`, `/` or `=`), and `KEY=value` and `"key": "value"` secrets (JSON with escaped quotes inside a shell string too) (a name holding secret, token, password or api_key anywhere, or ending in pat, pwd, pass, passphrase, key or auth), then are cut to 1,000 characters. A `KEY=` followed by `None`, `null`, `nil`, `true`, `false`, `undefined`, a space, or a quote and a space (a search pattern) is not a secret. Where prose and a secret look alike, the redactor redacts: a title naming `--token` loses the word after it. Redaction is best effort: a secret in no known shape stays, as it does in Claude Code's own session transcripts, which hold the same commands on the same machine. A call with nothing pending pays one `access()` check. A refusal made because a guard could not run (python3 missing or failing, a crash, a timeout) is not logged; one for a folder that is gone is, under the guard that could not check it. An `Agent` or `Task` refusal logs the call's input (its prompt), and an email refusal logs the draft, recipients included, both redacted and cut the same way. A `check_sent_drafts` refusal logs the sentence that tripped it and has no next call; input that guard cannot read is a line in `sent-drafts.jsonl` beside this log. Within a session, each subagent's records are its own (`agent_id`). `/phylax:setup` prints this week's denials and linked next calls.

## Troubleshooting

- **`this command runs in <folder>, which is not an existing folder`.** The session's folder was removed, usually a worktree deleted while the session stood in it. Run `cd` to an existing folder, alone or as `cd <repo> && git ...`; a command with `git -C <repo>` is checked as usual. A subagent's commands go through the command hook, which Claude Code starts in the session's folder, so they can still fail with `posix_spawn` and `ENOENT` until the session moves.
- **A guard does not fire.** Run `/phylax:setup`. An option shown as `n/a` is off; switch it on in `/config`. One shown as `missing` is on but failed its test, and the line says how. `hooks-on` names a settings file that stops hooks. On Claude Code older than 2.1.287 the guards run from the command hook instead of the mod; 2.1.287 runs the mod but needs 2.1.288 for Bash in worktree subagents. Either way they run `git_guards.py` on the system python3, which `/phylax:setup` checks.
- **The restart never happens.** It needs Linux or WSL, tmux or Windows Terminal, and the `claude` on PATH. The hook's log, `$XDG_RUNTIME_DIR/phylax-restart-<uid>/log`, says why a session has not moved.
- **The new tab shows `Wsl/Service/0x8007274c` and `Could not access starting directory`.** WSL did not answer the new tab in time (Windows Terminal's `wsl.exe` timed out), so the handoff never ran and the old session was never stopped: keep using its tab. The log ends at `handoff launched via wt` with no `stopped` line, and `dmesg` usually shows `UtilAcceptVsock` waits from the same minutes. After 10 minutes the next idle prompt tries again. If it keeps happening, the WSL VM is short of memory or running many sessions.
