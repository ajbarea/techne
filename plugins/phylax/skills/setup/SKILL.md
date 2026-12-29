---
name: setup
description: "Check and set up phylax, the opt-in Claude Code hooks that block attribution lines in commits and PRs, block staging COMMITS.md, warn on main-checkout commits, refuse git commands that skip the repo's hooks or run after a check whose result a pipe hid, refuse subagent calls that would silently inherit the session's model, refuse email drafts that do not open with the greeting for the time of day, check the drafts before a message calls an email unsent, restart idle sessions onto an updated Claude Code, and route work to cheaper models while the usage allowance burns too fast. Tests each option that is on with one bad and one good call, and checks what it needs: python3, git, gitleaks, the Claude Code version, settings that stop hooks, tmux or Windows Terminal for the restart, and the usage file for budget_mode. Use after installing or updating phylax, when a guard or a restart does not seem to fire, or when asked how to switch phylax's options on."
---

# Set up phylax

Read `${CLAUDE_PLUGIN_ROOT}/AGENTS.md` and follow it. It starts by running this doctor, which receives each option's current value and tests each option that is on in a temporary folder:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/setup/scripts/doctor.py" \
  'block_attribution_trailers=${user_config.block_attribution_trailers}' \
  'block_commits_md=${user_config.block_commits_md}' \
  'warn_main_checkout_commit=${user_config.warn_main_checkout_commit}' \
  'block_secrets=${user_config.block_secrets}' \
  'block_long_bodies=${user_config.block_long_bodies}' \
  'block_skipped_hooks=${user_config.block_skipped_hooks}' \
  'block_piped_gate=${user_config.block_piped_gate}' \
  'block_background_loops=${user_config.block_background_loops}' \
  'block_pkill_full=${user_config.block_pkill_full}' \
  'require_subagent_model=${user_config.require_subagent_model}' \
  'email_greeting=${user_config.email_greeting}' \
  'check_sent_drafts=${user_config.check_sent_drafts}' \
  'restart_on_update=${user_config.restart_on_update}' \
  'budget_mode=${user_config.budget_mode}' \
  'budget_lean_pace=${user_config.budget_lean_pace}' \
  'budget_lean_used=${user_config.budget_lean_used}' \
  'budget_frugal_pace=${user_config.budget_frugal_pace}' \
  'budget_frugal_used=${user_config.budget_frugal_used}' \
  'budget_state_file=${user_config.budget_state_file}' \
  'email_timezone=${user_config.email_timezone}' \
  'plugin_data=${CLAUDE_PLUGIN_DATA}' \
  'project=${CLAUDE_PROJECT_DIR}'
```
