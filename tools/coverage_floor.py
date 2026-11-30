"""Coverage ratchet for money-critical modules (release gate).

    python tools/coverage_floor.py coverage.json

Fails if any module listed in FLOORS drops below its floor. Floors only go UP: when coverage
rises, raise the floor in the same PR (never lower one to make a change pass).
"""
from __future__ import annotations

import json
import sys

# module -> minimum line coverage, % (set 2026-11-29 from a measured run, minus ~1 pt noise)
FLOORS = {
    "services/autotrader.py": 55.0,
    "database/db.py": 80.0,
    "webapp/api.py": 56.0,
    "webapp/ratelimit.py": 85.0,
    "features/risk_of_ruin/guard.py": 95.0,
    "features/track_record/ledger.py": 95.0,
}


def main(path: str) -> int:
    files = json.load(open(path))["files"]
    bad = []
    for mod, floor in FLOORS.items():
        got = files.get(mod, {}).get("summary", {}).get("percent_covered")
        if got is None:
            bad.append(f"{mod}: not measured")
            continue
        status = "ok " if got >= floor else "LOW"
        print(f"{status} {mod}: {got:.1f}% (floor {floor:g}%)")
        if got < floor:
            bad.append(f"{mod}: {got:.1f}% < {floor:g}%")
    if bad:
        print("coverage floor broken:\n  " + "\n  ".join(bad))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "coverage.json"))
