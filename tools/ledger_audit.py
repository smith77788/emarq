"""Read-only financial consistency audit of a BinoDex App SQLite database.

    python tools/ledger_audit.py path/to/copy-of-mint.db      # run on a COPY or backup, never the live file

ERROR = invariant broken (exit 1). WARN = needs a human look. Opens the DB with mode=ro.
"""
from __future__ import annotations

import sqlite3
import sys
from decimal import Decimal

TAKER_FEE = 0.00055     # keep in sync with services.autotrader.TAKER_FEE (asserted in tests)
MONEY_TOL = 0.01        # USD
LEDGER_TOL = Decimal("0.000001")  # same as services.invariants.TOL


def audit(path: str) -> tuple[list[str], list[str]]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    q = lambda sql, *a: conn.execute(sql, a).fetchall()  # noqa: E731
    errors: list[str] = []
    warns: list[str] = []

    for r in q("SELECT id FROM trades WHERE status='closed' AND (pnl IS NULL OR exit_price IS NULL OR closed_at IS NULL)"):
        errors.append(f"trade {r['id']}: closed without pnl/exit_price/closed_at")
    for r in q("SELECT id, mode FROM trades WHERE status='open' AND sl IS NULL"):
        errors.append(f"trade {r['id']} ({r['mode']}): open position without a stop")
    for r in q("SELECT id FROM trades WHERE qty <= 0 OR entry <= 0 OR stake < 0"):
        errors.append(f"trade {r['id']}: non-positive qty/entry or negative stake")
    for r in q("SELECT id, leverage FROM trades WHERE leverage > 5 OR leverage < 1"):
        errors.append(f"trade {r['id']}: leverage {r['leverage']} outside 1..5")
    for r in q("SELECT id, side, entry, sl FROM trades WHERE init_sl IS NOT NULL AND "
               "((side='buy' AND init_sl >= entry) OR (side='sell' AND init_sl <= entry))"):
        errors.append(f"trade {r['id']}: initial stop on the wrong side of entry")
    for r in q("SELECT id, mints FROM users WHERE mints < 0"):
        errors.append(f"user {r['id']}: negative Orbis balance {r['mints']}")
    for r in q("SELECT id FROM users WHERE demo_balance < 0"):
        errors.append(f"user {r['id']}: negative demo balance")
    for r in q("SELECT id, wins, losses, cycles_done FROM sessions WHERE wins + losses > cycles_done"):
        errors.append(f"session {r['id']}: wins+losses {r['wins'] + r['losses']} > cycles_done {r['cycles_done']}")

    # DEMO fills are simulated, so their PnL must match the engine formula exactly (fees included).
    for r in q("SELECT id, side, entry, exit_price, qty, pnl FROM trades "
               "WHERE mode='demo' AND status='closed' AND close_reason != 'error' AND pnl IS NOT NULL"):
        sign = 1 if r["side"] == "buy" else -1
        expected = (r["exit_price"] - r["entry"]) * r["qty"] * sign - (r["entry"] + r["exit_price"]) * r["qty"] * TAKER_FEE
        if abs(expected - r["pnl"]) > max(MONEY_TOL, abs(expected) * 1e-6):
            warns.append(f"trade {r['id']}: stored pnl {r['pnl']:.4f} != recomputed {expected:.4f}")

    for r in q("SELECT s.id, s.pnl, COALESCE(SUM(t.pnl), 0) AS tp FROM sessions s "
               "LEFT JOIN trades t ON t.session_id = s.id AND t.status='closed' "
               "WHERE s.status IN ('finished','stopped') GROUP BY s.id"):
        if abs(r["pnl"] - r["tp"]) > MONEY_TOL:
            warns.append(f"session {r['id']}: session pnl {r['pnl']:.2f} != sum of its trades {r['tp']:.2f}")

    # DEMO balance conservation via the append-only journal (full check: services/invariants.py).
    if not q("SELECT name FROM sqlite_master WHERE type='table' AND name='demo_ledger'"):
        warns.append("demo_ledger table missing: database predates migration v3, conservation not verifiable")
    else:
        prev: dict[int, Decimal] = {}
        for r in q("SELECT id, user_id, applied, balance_after FROM demo_ledger ORDER BY user_id, id"):
            after, uid = Decimal(r["balance_after"]), r["user_id"]
            if uid in prev and abs(prev[uid] + Decimal(r["applied"]) - after) > LEDGER_TOL:
                errors.append(f"demo_ledger #{r['id']} (user {uid}): {prev[uid]} + {r['applied']} != {after}")
            prev[uid] = after
        for r in q("SELECT id, demo_balance FROM users"):
            if r["id"] in prev and abs(Decimal(str(r["demo_balance"])) - prev[r["id"]]) > LEDGER_TOL:
                errors.append(f"user {r['id']}: demo_balance {r['demo_balance']} != journal {prev[r['id']]}")
    return errors, warns


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    errors, warns = audit(sys.argv[1])
    for w in warns:
        print("WARN ", w)
    for e in errors:
        print("ERROR", e)
    print(f"ledger audit: {len(errors)} errors, {len(warns)} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
