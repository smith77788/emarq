#!/usr/bin/env python3
"""Deploy-config invariants (release gate; stdlib only, no network).

1. Every environment variable the code reads is documented in .env.example
   (so a Railway deploy never silently runs on an unknown default).
2. railway.json is valid; its startCommand file exists and its healthcheckPath
   is a real route in webapp/api.py.
3. Runtime Python pin (.python-version) matches the version CI tests with.
(Secrets and forbidden files are checked by tools/guard.py.)

Exit code 0 = all good, 1 = violations (printed one per line).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Injected by the platform or the test runner, not configured by the operator.
PLATFORM_VARS = {"RAILWAY_PUBLIC_DOMAIN", "RAILWAY_VOLUME_MOUNT_PATH", "RAILWAY_ENVIRONMENT",
                 "RAILWAY_SERVICE_NAME", "RAILWAY_GIT_COMMIT_SHA", "RAILWAY_GIT_BRANCH",
                 "RAILWAY_DEPLOYMENT_ID", "PYTEST_CURRENT_TEST", "CI"}
# Dev tooling, not the deployed app.
NON_APP_PREFIXES = ("tests/", "tools/", ".claude/", ".github/", "scripts/")

ENV_READ = re.compile(
    r"""(?:_env|_env_int|_env_bool|_env_float|getenv|environ\.get|environ\[)\(?\s*["']([A-Z][A-Z0-9_]+)["']"""
)
DOC_LINE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]+)=", re.M)


def tracked_files() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return out.stdout.split()


def main() -> int:
    errors: list[str] = []
    files = tracked_files()

    # 1. env vars documented
    used: dict[str, str] = {}
    for f in files:
        if not f.endswith(".py") or f.startswith(NON_APP_PREFIXES) or "/tests/" in f:
            continue
        for m in ENV_READ.finditer((ROOT / f).read_text(encoding="utf-8", errors="replace")):
            used.setdefault(m.group(1), f)
    documented = set(DOC_LINE.findall((ROOT / ".env.example").read_text(encoding="utf-8")))
    for name, where in sorted(used.items()):
        if name not in documented and name not in PLATFORM_VARS:
            errors.append(f"env: {name} is read in {where} but not documented in .env.example")

    # 2. railway.json
    try:
        rw = json.loads((ROOT / "railway.json").read_text(encoding="utf-8"))
        deploy = rw.get("deploy", {})
        start = deploy.get("startCommand", "")
        script = next((p for p in start.split() if p.endswith(".py")), None)
        if script and not (ROOT / script).is_file():
            errors.append(f"railway: startCommand references missing file {script}")
        hc = deploy.get("healthcheckPath")
        if hc:
            api = (ROOT / "webapp" / "api.py").read_text(encoding="utf-8")
            if not re.search(rf"""@app\.get\(\s*["']{re.escape(hc)}["']""", api):
                errors.append(f"railway: healthcheckPath {hc} is not a GET route in webapp/api.py")
        else:
            errors.append("railway: deploy.healthcheckPath is not set")
    except (OSError, json.JSONDecodeError) as e:
        errors.append(f"railway: railway.json unreadable: {e}")

    # 3. python pin consistency with CI
    pin = (ROOT / ".python-version").read_text(encoding="utf-8").strip()
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        for v in re.findall(r"""python-version:\s*["']?([0-9.]+)""", wf.read_text(encoding="utf-8")):
            if v != pin:
                errors.append(f"python: {wf.name} tests {v} but .python-version (Railway) is {pin}")

    for e in errors:
        print(e)
    if not errors:
        print(f"config ok: {len(used)} env vars documented, railway.json valid, python {pin}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
