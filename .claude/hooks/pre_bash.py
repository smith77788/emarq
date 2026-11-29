"""Claude Code PreToolUse(Bash): block irreversible or out-of-scope commands. Exit 2 = blocked."""
import json
import re
import sys

cmd = json.load(sys.stdin).get("tool_input", {}).get("command", "")

BLOCK = [
    (r"git\s+push\b[^;&|]*\s(--force(?!-with-lease)|-f\b)", "force push rewrites shared history"),
    (r"git\s+push\b[^;&|]*\b(origin\s+)?(main|master)\b", "push to main/master; work goes to `railway` via PR"),
    (r"git\s+(reset\s+--hard|clean\s+-[a-z]*f)", "discards uncommitted work"),
    (r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\.|\*|\$HOME)(\s|$)", "recursive delete of a broad path"),
    (r"\brailway\s+(up|deploy|redeploy|down|delete|variables?\s+(set|delete)|volume)", "production change on Railway"),
    (r"\b(cat|less|more|head|tail|grep|sed|awk|cp|scp|base64|xxd|source|curl)\b[^|;&]*[\s/'\"]\.env(?![\w.])", "reads the real .env (secrets)"),
    (r"\b(DROP\s+TABLE|DELETE\s+FROM\s+(users|trades|sessions|api_keys))\b", "destructive SQL on real tables"),
    (r"(>|\btee\b|\bsed\s+-i|\bcp\b|\bmv\b|\bperl\s+-[a-z]*i)[^;&|]*money_float_baseline\.json", "money-float baseline is changed only by `tools/guard.py --update-baseline`"),
    (r"--no-verify\b", "skips git hooks (release barriers)"),
]

for rx, why in BLOCK:
    if re.search(rx, cmd, re.IGNORECASE):
        print(f"BLOCKED by .claude/hooks/pre_bash.py: {why}. Ask the owner if this is really intended.", file=sys.stderr)
        sys.exit(2)
sys.exit(0)
