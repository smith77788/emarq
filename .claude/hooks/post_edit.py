"""Claude Code PostToolUse(Edit|Write|MultiEdit): run the fast guard on the edited file; exit 2 feeds errors back."""
import json
import os
import subprocess
import sys

path = json.load(sys.stdin).get("tool_input", {}).get("file_path") or ""
root = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
if not path or not os.path.isfile(path):
    sys.exit(0)

r = subprocess.run([sys.executable, os.path.join(root, "tools", "guard.py"), "--files", path],
                   cwd=root, capture_output=True, text=True)
if r.returncode:
    print(r.stderr.strip() or r.stdout.strip(), file=sys.stderr)
    sys.exit(2)
sys.exit(0)
