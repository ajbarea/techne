"""The PreToolUse verdict JSON the guards print, in the one shape Claude Code reads.

Claude Code validates hook output and ignores an object that fails, deny included: its
top-level `decision` takes only "approve" or "block", so a "deny" or "allow" there lets the
call run. engine_guard.py turns this shape into each other engine's own.

Runs on the system python3, so it stays compatible with 3.9 (macOS's).
"""

from __future__ import annotations


def deny(reason: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def warn(text: str) -> dict:
    return {
        "systemMessage": text,
        "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": text},
    }
