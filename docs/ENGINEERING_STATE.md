# Engineering State

Persistent memory between sessions. Read before non-trivial work; update at the end (keep it under ~80 lines,
replace stale lines instead of appending history).

## Snapshot (2026-11-29, branch `railway`)

- Tests: 296 passing (`python -m pytest`), incl. 27 in `tests/test_financial_invariants.py`. Release gate: OPEN.
- Money: float everywhere; 355 float usages across 28 financial files (baseline, ratchet only goes down).
- Layers: clean except reviewed exceptions (`features/integration.py`, `webapp/api.py -> bot`).
- Audit verdict (`docs/AUDIT.md`): not ready for real user money. Open P0: P0-5, P0-10, P0-12.
- Production: Railway, single replica, SQLite on `/data`. No production deploys from agents.

## Enforced vs unenforced rules

| Rule | Enforced by | Status |
|---|---|---|
| Risk ceilings / sizing / fees | `tests/test_financial_invariants.py` | enforced (CI) |
| No new float money | `tools/guard.py` ratchet | enforced (CI, hooks) |
| Layer boundaries | `tools/guard.py` | enforced |
| Secrets, dangerous calls | `tools/guard.py`, Claude hooks | enforced |
| Real fills match exchange (P1-9) | — | **unenforced** |
| Stored ledger consistency | `tools/ledger_audit.py` | manual (run on a backup) |
| Ledger reconciles with exchange closed-PnL | — | **unenforced** |
| Demo balance conservation | `tests/test_money_invariants.py` (all exit paths, randomized) | enforced (CI) |
| Exactly-once crediting (close, tier/referral bonus) | `tests/test_money_invariants.py` (concurrent `gather`) | enforced (CI) |
| Coverage of money-critical modules never drops | `tools/coverage_floor.py` ratchet | enforced (CI, release gate) |
| Branch protection on `railway` | GitHub settings | **unenforced** (owner action) |

## Decisions log (latest first)

- 2026-11-29 (QA): stateful money invariants `tests/test_money_invariants.py`, API money paths
  `tests/test_money_paths_api.py`, coverage ratchet `tools/coverage_floor.py` in the release gate and CI.
- 2026-11-29: trading core money (PR #39, `docs/TRADING_CORE.md`): settlement PnL in Decimal, quantized once to
  `config.MONEY_QUANT` (1e-8) and applied identically to trade and balance; append-only `demo_ledger` (exact TEXT,
  migration v3); pre-order invariant barrier `_gate_plan`; live audit `python -m services.invariants`
  (complements read-only `tools/ledger_audit.py`). Trade columns stay REAL (integer micro-units = backlog).

- 2026-11-29: modular instruction architecture: `CLAUDE.md` constitution, `.claude/agents/*`, `.claude/skills/*`,
  executable guards (`tools/guard.py`, `tools/release_gate.py`, `.githooks/`, `.claude/hooks/`). See ADR-001.

## Open questions for the owner

- Binodex: scope of the withdrawal integration (custody model, networks, limits) before any code.
- Should agents ever push directly to `railway`, or always via PR (current hook allows direct push; CI gates it)?

## Last session

- 2026-11-29: added the instruction architecture and guards. Next: items under "Engineering system" in `docs/BACKLOG.md`.
