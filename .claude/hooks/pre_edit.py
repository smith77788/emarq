"""Claude Code PreToolUse(Edit|Write|MultiEdit): protect secrets and release barriers."""
import json
import re
import sys

data = json.load(sys.stdin)
path = (data.get("tool_input", {}).get("file_path") or "").replace("\\", "/")

if re.search(r"(^|/)\.env$|\.db(-\w+)?$|(^|/)data/|money_float_baseline\.json$", path):
    print(f"BLOCKED: {path} holds secrets/data or is changed only by `python tools/guard.py --update-baseline`.",
          file=sys.stderr)
    sys.exit(2)

# Barriers may evolve, but a human confirms every change to them.
BARRIERS = r"(tests/test_financial_invariants\.py|tools/guard\.py|tools/release_gate\.py|\.githooks/|" \
           r"\.github/workflows/|\.claude/hooks/|\.claude/settings\.json|config\.py)$"
if re.search(BARRIERS, path):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": f"{path} is a release barrier / risk config: confirm this change is intended "
                                   "and loosens nothing without owner approval.",
    }}))
sys.exit(0)
