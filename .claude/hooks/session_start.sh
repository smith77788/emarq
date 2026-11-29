#!/bin/sh
# Enable repository git hooks (release barriers) and point to persistent state. Output is added to context.
cd "${CLAUDE_PROJECT_DIR:-.}" && git config core.hooksPath .githooks 2>/dev/null
echo "Engineering state: docs/ENGINEERING_STATE.md (read before non-trivial work, update at the end)."
