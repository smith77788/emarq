# Trading core: financial audit and invariants

Scope: `services/autotrader.py` (positions, PnL, autotrade cycles), `services/money.py`,
`services/invariants.py`, `database/db.py` (demo balance journal).

## Defects found and fixed

| # | Defect | Effect | Fix |
|---|--------|--------|-----|
| 1 | PnL in binary float; `trades.pnl` stored `round(pnl, 4)` but the balance got the unrounded value | `Σ trades.pnl` drifted from `demo_balance` | `money.pnl_breakdown` (Decimal); one quantized value is stored AND applied |
| 2 | DEMO stop filled exactly at the SL even when the price gapped through it, no slippage | Demo results overstated vs. a real stop-market | `demo_stop_fill`: worse of SL/last, plus slippage; expiry close also pays slippage |
| 3 | No isolated-margin floor in DEMO | After fix 2 a gap could lose more than the margin | Loss capped at `-stake`, close reason `liquidation` |
| 4 | Real position with deleted API keys was closed in the DB with `pnl=0` | Fabricated result; live position stops being tracked | Kept open (exchange TP/SL still protect it), one operator alert |
| 5 | Exchange close labelled `tp` whenever `pnl >= 0` | Every breakeven stop-out counted as a take-profit (stats, shadow, track record) | `exit_reason`: nearest trigger |
| 6 | Manual / expiry close of a real position used our fee estimate | PnL differs from Bybit (real fees, funding) | Prefer Bybit `closedPnl`; estimate only as fallback |
| 7 | `risk_usd` (1R) for real trades stayed on the planned price, not the fill | Wrong `r_multiple`, open-risk | Re-anchored to the actual fill |
| 8 | Pyramid add-on had no `risk_usd` | Missing R-multiple for the add-on | Stored |
| 9 | `demo_balance` changed by direct `UPDATE` (reset, system top-up) with no record | Balance changes impossible to explain | Append-only `demo_ledger` (migration v3), `set_demo_balance` |
| 10 | Exchange close with no `closedPnl` record silently estimated | Unexplained discrepancy | Still estimated, but now raises an operator alert for reconciliation |

## Invariants (executable)

* **Pre-order barrier** (`_gate_plan` in `open_trade`, DEMO and real): SL/TP on the correct side,
  `qty×entry = notional`, `margin×leverage = notional`, `1 ≤ leverage ≤ MAX_LEVERAGE`,
  `risk_usd = qty×|entry−SL|`, risk ≤ the level's % cap. A violating order is never sent.
* **Closed trade**: DEMO pnl reproduces from its own fill prices (±0.0001 for legacy 4-dp rows), loss ≤ margin,
  `pnl_pct` matches.
* **Demo journal**: `balance_after[i] = balance_after[i−1] + applied`; last row = `demo_balance`;
  every closed DEMO trade is settled exactly once (unique `ref`) with `requested = pnl`;
  `requested ≠ applied` only at the 0 floor.
* Run on any database: `python -m services.invariants` (exit 1 on a violation).
* CI / release gate: `tests/test_trading_core_money.py` (with `tests/test_financial_invariants.py`).

## Remaining risks (not fixed here)

* Storage is still SQLite `REAL`. Values are quantized to 1e-8 (Bybit precision) before writing, so the 1e-6
  tolerance holds, but integer micro-units would remove the class of error entirely (needs a
  coordinated migration of `users`, `trades`, `sessions`).
* Prices/qty (`make_plan`, risk engine, `features/*`) are still float. Sizing tolerances are
  relative 1e-4 and the plan barrier catches any breach, but it is not exact arithmetic.
* Real-mode qty uses the requested amount, not `order.filled` (partial fills unhandled).
* Trades settled before migration v3 have no journal row; the audit skips them.
* Real-money paths (mainnet) are covered only by unit tests with stubs; not verified on Bybit.
