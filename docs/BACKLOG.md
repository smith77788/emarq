# Backlog

Source of truth for open engineering work. Items come from `docs/AUDIT.md` (IDs kept) and `docs/ROADMAP.md`.
Status legend: **open** · **test-covered** (a regression test exists; behaviour not re-audited) · **done**.
Statuses were derived on 2026-11-29 from test names in `tests/`; anything not backed by a test is "open".

## P0 — blockers before real money

| ID | Item | Status | Evidence |
|---|---|---|---|
| P0-1 | Synthetic feed must never drive MAINNET | test-covered (partial) | `tests/test_safety.py`; `ALLOW_OFFLINE_FEED` defaults to `True` (`config.py:77`), Railway value not verified, TESTNET not guarded |
| P0-2 | Double-click races bypass risk limits | test-covered (partial) | `test_same_pair_same_side_refused`, `_user_locks` |
| P0-3 | Order idempotency, orphan positions | test-covered | `tests/test_idempotency.py` |
| P0-4 | Withdraw-permission check fails closed | test-covered | `test_validate_keys_rejects_when_permissions_unreadable` |
| P0-5 | Expiration vs ATR stop drains fees | test-covered (guardrail) | `test_real_expiration_never_below_signal_horizon`; real expiry clamped to `REAL_MIN_EXPIRATION_S` (default 4h). Final threshold / dropping forced expiry pending backtest (P0-12) + owner |
| P0-6 | Encryption key must not live next to DB | test-covered | `test_production_refuses_missing_encryption_key` |
| P0-7 | DB must be on a volume | test-covered | `test_production_refuses_database_off_volume` |
| P0-8 | Backups | test-covered (partial) | `test_backup_is_consistent_and_rotated`; default target is `<db dir>/backups` on the same volume (`database/db.py:361`), no off-site copy or restore drill |
| P0-9 | Global kill switch | test-covered | `test_halt_blocks_new_trades`, `test_halted_platform_refuses_autotrade_start` |
| P0-10 | Copytrading moves DEMO trades onto real accounts | open | — |
| P0-11 | Rate limiting | test-covered | `test_exchange_endpoints_are_rate_limited_per_user` |
| P0-12 | Trading edge not proven (backtest on real data, forward test) | open | — |

## Architecture debt (ARCH, see `docs/ARCHITECTURE.md`)

| ID | Item | Status | Owner | Done when |
|---|---|---|---|---|
| ARCH-4 | Feature guards fail closed in real modes | open | Trading, Security | guard exception in testnet/mainnet = `halt` + alert; regression test |
| ARCH-2 | No blocking I/O on the event loop | open | Backend | feature DB calls via `asyncio.to_thread`/async repo; test with a slow DB does not stall the API |
| ARCH-1 | Money in `Decimal` / minor units | open | Finance, Trading | invariant test "sum of trade PnL = balance change ± fees"; baseline lowered per module |
| ARCH-3 | Autotrade launch and notifications move to `services/` | open | Backend | both `DEP_EXCEPTIONS` entries deleted |
| ARCH-5 | Rendering and pandas off the event loop | open | Backend | `asyncio.to_thread`/process pool for `chart_generator`, `render` |
| ARCH-6 | Locks and rate limits outside process memory | open | Backend, DevOps | DB/Redis-backed; only then `numReplicas > 1` |
| ARCH-7 | Split god modules | open | Backend | after ARCH-3; FastAPI/aiogram routers per domain, autotrader split into risk/execution/monitor/copytrade/gamification |
| ARCH-8 | One migration chain for platform and features | open | Backend | feature schemas under `PRAGMA user_version` migrations |

Order of work: ARCH-4, P0-5, P0-2 (DB index), P0-1 (verify Railway), ARCH-2 step 1 → P0-8 off-site, ARCH-3, ARCH-5 →
ARCH-1, P0-12, P0-10 → MAINNET whitelist → ARCH-6/7/8.

## P1 — before public MAINNET

- Open: P1-1 DEV_MODE guard, P1-7 fire-and-forget tasks, P1-8 kill/daily stop with open positions and deposits,
  P1-9 real fills (`avgPrice`, `cumExecQty`, `cumExecFee`), P1-10 slippage limits, P1-11 isolated margin + IP-bound keys,
  P1-12 dedicated sub-account, P1-13 decrypt errors silently stop the monitor,
  P1-15 graceful shutdown, P1-17 region check, P1-18 legal review, P1-20 `features/` fail-closed + async storage,
  P1-22 indicator caching, P1-23 matplotlib thread safety, P1-25 alerts/metrics, P1-26 money audit log,
  P1-27 runbook and rollback, P1-28 fake-exchange tests for every P0.
- Test-covered: P1-2 initData freshness, P1-3 one Bybit UID per account, P1-4 atomic Orbis economy,
  P1-5 JSON lost updates, P1-6 security headers, P1-16 pinned dependencies, P1-19 schema version + column adds (partial),
  P1-21 client pool, P1-24 health reports components,
  P1-14 TESTNET priced on the testnet ticker, not MAINNET (`test_testnet_real_position_is_priced_on_testnet_not_mainnet`).

## P2 — mature product

P2-1 Postgres readiness · **P2-2 money in Decimal / minor units** (ratchet in `tools/guard.py`) · P2-3 separate
execution process · P2-4 frontend weight · P2-5 external uptime · P2-6 structured logs · P2-7 split
`autotrader.py`/`handlers.py`, add mypy · P2-8 Orbis anti-fraud · P2-9 partial Funding sync · P2-10 doc/UI drift.

## Engineering system (this PR's follow-ups)

- [ ] Balance ledger table: demo refills/resets and the `MAX(0, ...)` clamp in `adjust_demo_balance` change balances
      without a record, so balance conservation cannot be audited (`tools/ledger_audit.py` reports this).
- [ ] Whitelist columns in `database.db.create_trade` (f-string SQL marked `guard: allow`).
- [ ] Replace `webapp -> bot` lazy imports with a notifier interface (ADR-002), then drop the exception.
- [ ] Migrate one financial module to `Decimal` and lower `tools/money_float_baseline.json`.
- [ ] Add `mypy --strict` for `features/risk_of_ruin` and `services/autotrader.py` sizing functions.
- [ ] Fake-exchange contract tests (P1-28) as part of `tools/release_gate.py`.
- [ ] Enable branch protection on `railway`: require the `guards` and `pytest` CI jobs (owner action in GitHub).
- [ ] Binodex withdrawal integration: product decision + design pending; not implemented.
