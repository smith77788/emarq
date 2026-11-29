"""Release barrier: every check that must pass before code reaches the `railway` (deploy) branch.

    python tools/release_gate.py          # full gate (CI, pre-push)
    python tools/release_gate.py --fast   # guards + lint + financial invariants only

Prints one line per gate and exits 1 if any gate fails. Never edit a gate to make it pass.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

GATES = [
    # (name, command, fast)
    ("guard: secrets / danger / layers / money-floats", [PY, "tools/guard.py"], True),
    ("deploy config: env documented, railway.json, python pin", [PY, "tools/check_config.py"], True),
    ("lint: bug rules from ruff.toml (ruff)", ["ruff", "check", "."], True),
    ("financial invariants", [PY, "-m", "pytest", "-q", "tests/test_financial_invariants.py",
                              "tests/test_trading_core_money.py", "tests/test_money_invariants.py"], True),
    ("security: bandit high severity + high confidence",
     ["bandit", "-q", "-r", ".", "-x", "./tests,./features/tests,./.venv,./venv", "-lll", "-iii"], False),
    ("full test suite + coverage", [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                                    "--cov=services", "--cov=database", "--cov=webapp", "--cov=features",
                                    "--cov-report=json:coverage.json"], False),
    ("coverage floor (money-critical modules)", [PY, "tools/coverage_floor.py", "coverage.json"], False),
]


def main() -> int:
    fast = "--fast" in sys.argv
    env = {**os.environ, "ALLOW_OFFLINE_FEED": "1"}
    failed = []
    for name, cmd, is_fast in GATES:
        if fast and not is_fast:
            continue
        if shutil.which(cmd[0]) is None and cmd[0] != PY:
            # Locally a missing tool is a loud skip; in CI it is a failure (a skipped gate is not a pass).
            if os.environ.get("CI"):
                print(f"FAIL  {name}: '{cmd[0]}' not installed (pip install -r requirements-ci.txt)")
                failed.append(name)
            else:
                print(f"SKIP  {name}: '{cmd[0]}' not installed (pip install -r requirements-ci.txt) -- UNVERIFIED")
            continue
        if any(a.startswith("--cov") for a in cmd) and importlib.util.find_spec("pytest_cov") is None:
            print(f"FAIL  {name}: pytest-cov not installed (pip install -r requirements-ci.txt)")
            failed.append(name)
            continue
        t = time.monotonic()
        r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
        ok = r.returncode == 0
        print(f"{'PASS' if ok else 'FAIL'}  {name} ({time.monotonic() - t:.1f}s)")
        if not ok:
            failed.append(name)
            tail = (r.stdout + r.stderr).strip().splitlines()[-25:]
            print("      " + "\n      ".join(tail))
    print("RELEASE GATE:", "BLOCKED by " + ", ".join(failed) if failed else "OPEN")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
