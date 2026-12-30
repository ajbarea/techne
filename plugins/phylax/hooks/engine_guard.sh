#!/bin/sh
# engine_guard.sh ENGINE [HOOKS_FILE...]: the PreToolUse hook of Antigravity (agy) and Copilot
# CLI (copilot). It runs engine_guard.py, and refuses the call itself when that gives no answer
# (no python3, a stub, a kill): Antigravity lets a call through when its hook fails, so this
# always prints a verdict and exits 0. https://antigravity.google/docs/hooks
#
# Without python3 the options cannot be read properly. A grep of Claude Code's settings files
# then says whether a guard may be on; with none on, and no HOOKS_FILE, the call runs.

here=${0%/*}
if command -v python3 >/dev/null 2>&1; then
	out=$(python3 -I -S "$here/engine_guard.py" "$@") # no site packages, no PYTHON* variable
	rc=$?
	if [ $rc -eq 0 ] && [ -n "$out" ]; then
		printf '%s\n' "$out"
		exit 0
	fi
	# The error again, without the call's input: its last line, in characters JSON takes as they are.
	said=$(python3 -I -S "$here/engine_guard.py" "$@" 2>&1 >/dev/null </dev/null)
	said=$(printf '%s' "${said##*"
"}" | tr -cd '\40\41\43-\133\135-\176' 2>/dev/null)
	why="python3 failed (exit $rc${said:+: $said})"
else
	why="python3 is not on PATH"
fi

on='"(block_[a-z_]+|require_subagent_model|email_greeting)"[[:space:]]*:[[:space:]]*"?true'
if [ $# -lt 2 ] && command -v grep >/dev/null 2>&1; then
	may=
	for file in "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/settings.json" "$HOME/.claude/settings.json"; do
		[ -e "$file" ] || continue
		grep -Eq "$on" "$file"
		[ $? -eq 1 ] || may=1 # found, or the file could not be read
	done
	if [ -z "$may" ]; then
		echo '{}'
		exit 0
	fi
fi
why="phylax: $why, so no guard could check this call; it was not run. Fix that (reinstall phylax when it names one of its files), or turn the phylax options off in Claude Code's /config."
case $1 in
copilot) printf '{"permissionDecision": "deny", "permissionDecisionReason": "%s"}\n' "$why" ;;
*) printf '{"decision": "deny", "reason": "%s"}\n' "$why" ;;
esac
