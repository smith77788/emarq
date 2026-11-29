# Architecture

Compact map for agents. Details live in code; read only the module you change.

## Runtime

`run.py` is the composition root: one process runs FastAPI (Mini App + REST, port `$PORT`), the aiogram bot
(long polling), the position monitor, the copytrading worker, backup and digest schedulers.
Deploy: Railway, branch `railway`, **one replica** (long polling + SQLite on volume `/data`).

## Layers and allowed imports (enforced by `tools/guard.py`)

| Layer | Path | May import |
|---|---|---|
| config | `config.py` | stdlib only |
| database | `database/db.py` (SQLite, Fernet key encryption, CRUD) | config |
| services | `services/` (exchange via ccxt, risk engine, autotrader, backtest, charts) | config, database |
| bot | `bot/` (aiogram handlers, keyboards) | config, database, services, features |
| webapp | `webapp/` (FastAPI API, initData auth, rate limit, static SPA) | config, database, services, features |
| features | `features/*` (pure domain: risk-of-ruin, track record, quiet mode, ...) | stdlib + features |
| adapter | `features/integration.py` | config, database, services, features (+ `bot` exception) |
| root | `run.py` | anything |

Reviewed exceptions are point entries `(file, layer)` in `DEP_EXCEPTIONS` (`tools/guard.py`); `features/integration.py` may import config, database, services, features, plus `bot` as an exception. An entry no longer used in code fails the guard (ratchet). Add one only with an ADR below.

## Extension points

- `services.autotrader.pre_order_hooks`: `async (state, order) -> {"action": allow|reduce|halt, ...}` before every order.
- `services.autotrader.trade_closed_listeners`: `async (trade)` after close (`pnl`, `risk_usd`, `r_multiple`).
- `bot.handlers.signal_card_extras`: `(signal, plan_info) -> html`.
See `docs/INTEGRATION.md`.

## Money

- Current state: prices, sizes and PnL are `float`; SQLite columns are `REAL`. This is known debt.
- Rule: new financial code uses `Decimal` (quantized at the exchange's tick/step) or integer minor units.
- Enforcement: `tools/money_float_baseline.json` counts `float()` calls, `float` annotations and `REAL` columns per
  financial module. CI fails if a count grows; after migrating code, lower it with `python tools/guard.py --update-baseline`.
- Deposit-protection ceilings (risk/trade 1%, leverage 5x, open risk 5%, daily stop 3%, kill switch 20%, TP >= 2R)
  are release barriers in `tests/test_financial_invariants.py`.

## Accounts and funds

- Non-custodial: users' Bybit API keys must not have Withdraw rights (checked on save, fail-closed).
- MAINNET never trades on the synthetic offline feed. A global halt (`TRADING_HALTED`, `/halt`) blocks new trades.
- Withdrawals happen only on Bybit. A Binodex withdrawal integration is **not implemented**; any withdrawal code is a
  real-funds operation and needs explicit owner authorization (the guard flags `.withdraw(` calls).

## Enforcement map

| Rule | Mechanism |
|---|---|
| Secrets never committed | `tools/guard.py` (pre-commit, CI), `.claude/hooks/pre_edit.py`, settings `deny` |
| Dangerous code (withdraw, eval, shell, TLS off, f-string SQL) | `tools/guard.py` |
| Layer boundaries | `tools/guard.py` |
| No new float money | money-float ratchet in `tools/guard.py` |
| Risk ceilings, sizing, PnL fees | `tests/test_financial_invariants.py` (property-based) |
| No push to main / force push / prod deploy / `--no-verify` | `.claude/hooks/pre_bash.py` |
| Barrier files change only with human confirmation | `.claude/hooks/pre_edit.py` (`ask`) |
| Stored ledger consistency (closed trades, stops, PnL recompute, sessions, Orbis) | `tools/ledger_audit.py` on a DB copy |
| Release | `tools/release_gate.py` (pre-push to `railway`, CI) |

## ADRs

- ADR-001 (2026-11-29): rules live in executable checks first, text second. A rule without a check is marked
  "unenforced" in `docs/ENGINEERING_STATE.md`.
- ADR-002 (2026-11-29): `webapp/api.py` lazily imports `bot.handlers` helpers (pin update, bot username, autotrade
  launch, admin notify). Accepted for now; target is an event/notifier interface in `services/`.
