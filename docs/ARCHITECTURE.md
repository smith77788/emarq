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

## Runtime hazards

All background work shares one asyncio loop with the bot and the API: position monitor, reconciliation
(`RECONCILE_INTERVAL_S`, 60 s), copy worker, digest (60 s), funnel, shadow scanner (300 s), backup (`BACKUP_INTERVAL`).
- Any blocking call stalls everything at once. `features/integration.py::_feature_conn` opens a synchronous `sqlite3`
  connection with `busy_timeout=5000` and is called from the async `pre_order_guard` (ARCH-2).
- Per-user locks (`autotrader._user_locks`) and rate limits (`webapp/ratelimit.py`) are in-process memory: a second
  replica would double the polling and the position monitor on the same real accounts (ARCH-6).

## Architectural risks

| ID | Risk | Evidence | Priority |
|---|---|---|---|
| ARCH-1 | Money is `float` / `REAL` end to end; no `Decimal` anywhere in runtime code | ratchet baseline in `tools/money_float_baseline.json` | P0 |
| ARCH-2 | Blocking `sqlite3` on the async order path; two write stacks on one DB file | `features/integration.py::_feature_conn` | P0 |
| ARCH-4 | Feature risk guards fail **open**: an exception returns `allow`, MAINNET included | `features/integration.py` `pre_order_guard`, `news_guard_halt` | P0 |
| ARCH-3 | Business logic in the UI layer (`launch_autotrade` in `bot/handlers.py`), hence `webapp -> bot` | ADR-002 | P1 |
| ARCH-5 | PNG rendering and pandas work run on the event loop next to the position monitor | `services/chart_generator.py`, `render.py` | P1 |
| ARCH-6 | In-memory locks / rate limits block a second replica and zero-downtime deploys | see Runtime hazards | P1 |
| ARCH-7 | God modules: `bot/handlers.py`, `services/autotrader.py`, `webapp/api.py`, `database/db.py` (900-1200 lines) | `wc -l` | P2 |
| ARCH-8 | Two schema systems: `db.py` (`PRAGMA user_version`) and `integration.init_feature_schemas()` | `database/db.py`, `features/integration.py` | P2 |

## Target architecture (incremental, each step keeps the system working)

1. Money: a `Money`/`Decimal` type at the exchange boundary (prices, qty by instrument precision, `closedPnl`), then PnL,
   daily stop, kill switch, sizing, reports. Storage in integer minor units or decimal `TEXT`, migrated with a sum check.
2. Fail-closed guards in `testnet`/`mainnet`: a guard exception halts the order and alerts via `autotrader.on_alert`;
   `demo` may stay fail-open.
3. One data-access stack: feature calls from async code go through `asyncio.to_thread` first, then an async repository
   over the `db.py` connection; one migration chain.
4. A service layer without UI: `services/session.py` (start/stop autotrade) and a notifier port `services/notify.py`
   implemented by the bot. Both `DEP_EXCEPTIONS` entries disappear.
5. When load requires it: a separate `executor` process (monitor, reconciliation, orders), Postgres, DB-level locks
   (conditions in `docs/AUDIT.md` P2-1).

## ADRs

- ADR-001 (2026-11-29): rules live in executable checks first, text second. A rule without a check is marked
  "unenforced" in `docs/ENGINEERING_STATE.md`.
- ADR-002 (2026-11-29): `webapp/api.py` lazily imports `bot.handlers` helpers (pin update, bot username, autotrade
  launch, admin notify). Accepted for now; target is an event/notifier interface in `services/`.
