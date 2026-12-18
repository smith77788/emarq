#!/usr/bin/env bash
# Every fast check in one command. Used by the Stop hook (.claude/hooks/on-stop.sh), by the `check` CI job
# and by people. Runs from a fresh Ubuntu clone, prints a short list of failures, exits 1 if anything failed.
#
# Kept under ~2 minutes on purpose: the full test suite (~3.5 min) stays in CI (`python tools/release_gate.py`).
# Here we run the fast gates plus the tests that belong to what this branch changed.
#
#   bash scripts/check.sh                   # changes vs origin/railway and uncommitted ones
#   CHECK_BASE=origin/main bash scripts/check.sh
set -u
cd "$(dirname "$0")/.." || exit 1
export ALLOW_OFFLINE_FEED=1

failed=()
log=$(mktemp)
trap 'rm -f "$log"' EXIT

step() {  # step "name" cmd args...
  local name=$1; shift
  local t=$SECONDS
  if "$@" >"$log" 2>&1; then
    echo "PASS  $name ($((SECONDS - t))s)"
  else
    echo "FAIL  $name ($((SECONDS - t))s)"
    tail -n 30 "$log" | sed 's/^/      /'
    failed+=("$name")
  fi
}

# ---- dependencies: install only when something is missing (pins come from the requirements files)
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
if ! "$PY" -c "import aiogram, aiohttp, pytest_asyncio, bandit" >/dev/null 2>&1 || ! command -v ruff >/dev/null 2>&1; then
  if [ ! -x .venv/bin/python ] && [ -z "${CI:-}" ] && [ -z "${VIRTUAL_ENV:-}" ]; then
    python3 -m venv .venv >/dev/null 2>&1 && PY=.venv/bin/python
  fi
  echo "....  installing requirements.txt + requirements-ci.txt"
  if ! "$PY" -m pip install -q -r requirements.txt -r requirements-ci.txt >"$log" 2>&1; then
    tail -n 15 "$log"
    echo "FAIL  dependencies could not be installed (is the package index reachable?)"
    exit 1
  fi
fi
[ -x .venv/bin/ruff ] && export PATH="$PWD/.venv/bin:$PATH"

# ---- fast gates (same commands as the release gate and the `guards` CI job)
step "guard: secrets / danger / layers / money-floats" "$PY" tools/guard.py
step "deploy config" "$PY" tools/check_config.py
step "admin Mini App JavaScript syntax" node --check mint/web/admin_ui/admin.js
step "ruff" ruff check .
step "financial invariants" "$PY" -m pytest -q -p no:cacheprovider tests/test_financial_invariants.py \
  tests/test_trading_core_money.py tests/test_money_invariants.py
step "bandit (high severity)" "$PY" -m bandit -q -r . -x ./tests,./features/tests,./.venv,./venv -lll -iii

# ---- tests for what changed: changed test files + tests that import a changed module
base=${CHECK_BASE:-origin/railway}
changed=$( { git diff --name-only "$base"...HEAD 2>/dev/null || git diff --name-only "$base" HEAD 2>/dev/null
             git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
tests=()
for f in $changed; do
  [ -f "$f" ] || continue
  case "$f" in
    tests/test_*.py|features/tests/test_*.py) tests+=("$f") ;;
    *.py)
      stem=$(basename "$f" .py); parent=$(basename "$(dirname "$f")")
      [ "$stem" = "__init__" ] && continue
      while IFS= read -r t; do tests+=("$t"); done < <(
        grep -rlE "${parent}(\.|[[:space:]]+import[[:space:]]+)${stem}\b" tests features/tests 2>/dev/null | grep '/test_.*\.py$')
      ;;
  esac
done
if [ ${#tests[@]} -gt 0 ]; then
  mapfile -t tests < <(printf '%s\n' "${tests[@]}" | sort -u)
  step "tests for changed code (${#tests[@]} files)" "$PY" -m pytest -q -p no:cacheprovider "${tests[@]}"
else
  echo "SKIP  tests for changed code: no changed module has tests (full suite runs in CI)"
fi

if [ ${#failed[@]} -gt 0 ]; then
  echo "CHECK FAILED: ${failed[*]}"
  exit 1
fi
echo "CHECK PASSED"
