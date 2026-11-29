---
name: release-gate
description: Decide whether a branch can be merged/deployed to the railway branch. Runs all automated gates and produces an evidence-based go/no-go report. Use before merging to railway or when asked "is it ready".
---
# Release gate

Never report "ready" without running this. Never edit a gate to make it pass.

## 1. Run
```bash
git fetch origin railway && git diff origin/railway...HEAD --stat
python tools/release_gate.py          # guard, deploy config, ruff, invariants, bandit, full pytest + coverage floor
```

## 2. Conditional gates (by touched paths)
- `services/autotrader.py`, `services/market_data.py`, risk in `config.py` -> `financial-audit` skill.
- `webapp/api.py`, `database/db.py` (keys/auth), `.env.example` -> `security-audit` skill.
- Schema change -> confirm idempotent column add + `user_version` bump + backup before migration.
- Dependency change -> exact pins; ccxt bump only with a TESTNET note.
- Any exchange order path -> state the TESTNET evidence or mark UNVERIFIED on real exchange.

## 3. Report
```
RELEASE: GO | NO-GO
Gates: <PASS/FAIL per gate from release_gate.py>
Conditional: <skill results or n/a>
Unverified: <list>
Risks remaining: <list>
```
Deploy itself (Railway) is never performed by an agent: hand the GO report to the owner.
Update `docs/ENGINEERING_STATE.md` snapshot after a GO.
