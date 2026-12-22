#!/bin/sh
# Fail-closed launcher for block-dangerous-commands.py.
#
# The stdout-contract CLIs (Antigravity, Copilot) block only when the hook
# prints a deny payload; "no output" means allow. So a hook that cannot even
# start silently disables protection for them -- and Antigravity's delegated
# invocations pass --dangerously-skip-permissions, making the hook its only
# gate. This launcher denies when the interpreter or the hook script is
# unavailable, or when the hook ends abnormally, instead of letting the
# operation through. Claude Code and Codex start it too.
#
# Exit status 0 (allow) and 2 (the hook's own deny) are the hook's results and
# pass through unchanged, with its stdout and stderr. Any other status is an
# abnormal end (a crash, a signal, a syntax error), and Claude Code and Codex
# treat every exit other than 2 as non-blocking. The launcher then discards any
# partial stdout and emits one deny payload, a message on stderr and exit 2, so
# the caller never sees two JSON objects.
#
# POSIX sh only -- macOS CI runs bash 3.2 and this must not depend on bash 4+.

set -u

HOOK_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
HOOK="$HOOK_DIR/block-dangerous-commands.py"

if command -v python3 >/dev/null 2>&1 && [ -r "$HOOK" ]; then
    out=$(python3 "$HOOK")
    code=$?
    case $code in
        0 | 2)
            [ -z "$out" ] || printf '%s\n' "$out"
            exit "$code"
            ;;
    esac
    REASON="the dangerous-command hook failed (exit status $code)"
else
    REASON="the dangerous-command hook could not start (missing python3 or $HOOK)"
fi

MANUAL="Blocked: $REASON. If intentional, ask the user to run it manually."

# Emit every deny contract at once: the caller is unknown at this point.
printf '{"decision":"deny","reason":"%s","permissionDecision":"deny","permissionDecisionReason":"%s"}\n' \
    "$MANUAL" "$MANUAL"
printf 'BLOCKED: %s\n' "$MANUAL" >&2
exit 2
