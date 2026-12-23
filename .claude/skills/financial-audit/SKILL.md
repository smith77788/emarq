---
name: financial-audit
description: Audit financial correctness of BinoDex App - sizing, PnL, fees, balances, sessions, Orbis, track record. Use before releases touching money code, when numbers look wrong, or when asked to verify financial logic.
---
# Financial audit

Goal: every number is explained. Report discrepancies with exact figures; never round them away.

## 1. Automated checks (run first, they are cheap)
```bash
python -m pytest -q tests/test_financial_invariants.py tests/test_risk_engine.py features/tests/test_track_record.py
python tools/guard.py                         # includes the money-float ratchet
python tools/ledger_audit.py <copy-of-db>     # read-only; use a backup, never the live file
```

## 2. Review the diff against these invariants
- Size = balance x min(level.risk_pct, MAX_RISK_PCT)/100 x risk_mult / stop distance; leverage <= MAX_LEVERAGE.
- Fees on both legs (`TAKER_FEE`); a flat round trip loses money. Funding included where positions cross funding.
- Real PnL from exchange executions/closed-PnL, not the DEMO formula (AUDIT P1-9).
- Session pnl = sum of its closed trades (incl. pyramid children); wins + losses <= cycles_done.
- Daily stop / drawdown / kill switch computed from equity incl. open positions (AUDIT P1-8).
- Orbis: atomic, idempotent by `charge_id`, never negative, never convertible to money.
- Track record: append-only hash chain; stats are honest (no survivorship, fees included).
- New money code: `Decimal`/minor units; rounding explicit (qty ROUND_DOWN to step, price to tick).

## 3. Output (<= 20 lines)
| Check | Result | Evidence (command / file:line) |
Then: discrepancies with amounts, root cause, fix, test that now guards it. Mark anything not run as UNVERIFIED.
