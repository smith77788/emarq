"""Financial invariants of the trading core, as executable checks.

Three layers use them:
* ``check_plan`` — a pre-order barrier in ``autotrader.open_trade`` (an order that violates it
  is never sent);
* ``check_closed_trade`` / ``check_demo_ledger`` — pure checks over stored rows;
* ``audit_user`` / ``audit_all`` and ``python -m services.invariants`` — a full pass over the
  database (tests, CI, operator runbook). Exit code 1 on any violation.

Every check returns a list of human-readable problems; empty means the invariant holds.
"""
from __future__ import annotations

import asyncio
import sys
from decimal import Decimal

import config
from services import money

# A REAL column round-trips a 1e-8-quantized USD amount (< 1e7) with error << 1e-6; anything
# larger is a real discrepancy, not representation noise.
TOL = Decimal("0.000001")
# Trades closed before services/money.py stored pnl as round(float, 4): recomputation of those
# can differ by up to one 4-dp unit.
LEGACY_TOL = Decimal("0.0001")


def check_plan(side: str, entry: float, tp: float, sl: float, qty: float, notional: float, margin: float,
               leverage: int, risk_usd: float, balance: float, risk_pct_cap: float) -> list[str]:
    p: list[str] = []
    try:
        e, t, s, q = money.D(entry), money.D(tp), money.D(sl), money.D(qty)
        n, m, r, b = money.D(notional), money.D(margin), money.D(risk_usd), money.D(balance)
    except money.MoneyError as exc:
        return [f"нечисловое значение в плане: {exc}"]
    if side not in ("buy", "sell"):
        p.append(f"неизвестная сторона {side!r}")
    if e <= 0 or q <= 0 or n <= 0 or m <= 0:
        p.append("цена, объём, номинал и маржа должны быть > 0")
        return p
    if side == "buy" and not (s < e < t):
        p.append("для BUY требуется SL < entry < TP")
    if side == "sell" and not (t < e < s):
        p.append("для SELL требуется TP < entry < SL")
    if not 1 <= int(leverage) <= config.MAX_LEVERAGE:
        p.append(f"плечо {leverage} вне [1, {config.MAX_LEVERAGE}]")
    rel = Decimal("0.0001")  # relative tolerance for float-derived sizing
    if abs(q * e - n) > n * rel:
        p.append("qty × entry ≠ номинал")
    if abs(m * int(leverage) - n) > n * rel:
        p.append("маржа × плечо ≠ номинал")
    actual_risk = q * abs(e - s)
    if abs(actual_risk - r) > max(r, Decimal(1)) * rel:
        p.append(f"risk_usd {r} не совпадает с qty × |entry − SL| = {money.q_usd(actual_risk)}")
    cap = b * money.D(risk_pct_cap) / 100
    if actual_risk > cap * (1 + rel) + TOL:
        p.append(f"риск {money.q_usd(actual_risk)} превышает лимит {money.q_usd(cap)} "
                 f"({risk_pct_cap:g}% депозита)")
    return p


def check_closed_trade(t: dict, fee_rate: float) -> list[str]:
    """A closed trade's stored pnl must be explainable from its own fill prices."""
    tid = t.get("id")
    if t.get("status") != "closed":
        return []
    p: list[str] = []
    if t.get("pnl") is None or t.get("exit_price") is None:
        return [f"сделка {tid}: закрыта без pnl или цены выхода"]
    pnl = money.D(t["pnl"])
    if abs(money.q_usd(pnl) - pnl) > TOL:
        p.append(f"сделка {tid}: pnl {pnl} не квантован до {money.USD_QUANT}")
    stake = money.D(t.get("stake") or 0)
    if t["mode"] == config.MODE_DEMO:
        # DEMO pnl is produced by our own formula, so it must reproduce exactly.
        if t.get("close_reason") == "liquidation":
            if abs(pnl + money.q_usd(stake)) > TOL:
                p.append(f"сделка {tid}: ликвидация должна стоить ровно маржу {stake}, а pnl = {pnl}")
        else:
            expect = money.pnl_breakdown(t["side"], t["entry"], t["exit_price"], t["qty"], fee_rate)[2]
            if abs(expect - pnl) > LEGACY_TOL:
                p.append(f"сделка {tid}: pnl {pnl} ≠ пересчёт {expect}")
        if stake > 0 and pnl < -money.q_usd(stake) - TOL:
            p.append(f"сделка {tid}: убыток {pnl} больше изолированной маржи {stake}")
    if stake > 0 and t.get("pnl_pct") is not None:
        exp_pct = money.pnl_pct(pnl, stake)
        if abs(exp_pct - float(t["pnl_pct"])) > 0.011:
            p.append(f"сделка {tid}: pnl_pct {t['pnl_pct']} ≠ {exp_pct}")
    return p


def check_demo_ledger(user_id: int, balance: float, rows: list[dict], closed_demo: list[dict]) -> list[str]:
    """Journal continuity, journal == balance, and one exact settlement per closed DEMO trade."""
    p: list[str] = []
    prev: Decimal | None = None
    for r in rows:
        applied, after, req = money.D(r["applied"]), money.D(r["balance_after"]), money.D(r["requested"])
        if prev is not None and abs(prev + applied - after) > TOL:
            p.append(f"журнал {user_id}#{r['id']}: {prev} + {applied} ≠ {after}")
        if after < 0:
            p.append(f"журнал {user_id}#{r['id']}: отрицательный баланс {after}")
        if abs(req - applied) > TOL and after != 0:
            p.append(f"журнал {user_id}#{r['id']}: requested {req} ≠ applied {applied} без упора в 0")
        prev = after
    if prev is not None and abs(prev - money.D(balance)) > TOL:
        p.append(f"пользователь {user_id}: demo_balance {balance} ≠ журнал {prev}")
    by_ref = {r["ref"]: r for r in rows if r.get("ref")}
    for t in closed_demo:
        r = by_ref.get(f"trade:{t['id']}")
        if r is None:
            # trades settled before the journal existed (migration v3) have no row: only flag
            # those closed after the user's first journal entry.
            if rows and (t.get("closed_at") or 0) >= rows[0]["created_at"]:
                p.append(f"сделка {t['id']}: закрыта, но не проведена по балансу")
            continue
        if abs(money.D(r["requested"]) - money.D(t["pnl"])) > TOL:
            p.append(f"сделка {t['id']}: в журнал проведено {r['requested']}, а pnl = {t['pnl']}")
    return p


async def audit_user(db, user_id: int, fee_rate: float) -> list[str]:
    user = await db.get_user(user_id)
    if not user:
        return []
    trades = await db.fetchall("SELECT * FROM trades WHERE user_id = ? AND status = 'closed' ORDER BY id",
                               (user_id,))
    p: list[str] = []
    for t in trades:
        p += check_closed_trade(t, fee_rate)
    p += check_demo_ledger(user_id, user["demo_balance"], await db.demo_ledger(user_id),
                           [t for t in trades if t["mode"] == config.MODE_DEMO])
    return p


async def audit_all(db, fee_rate: float) -> list[str]:
    rows = await db.fetchall("SELECT id FROM users ORDER BY id")
    p: list[str] = []
    for r in rows:
        p += await audit_user(db, r["id"], fee_rate)
    return p


async def _main() -> int:
    from database import db
    from services.autotrader import TAKER_FEE
    await db.init_db()
    try:
        problems = await audit_all(db, TAKER_FEE)
    finally:
        await db.close_db()
    for line in problems:
        print("VIOLATION:", line)
    print(f"financial invariants: {len(problems)} violation(s)")
    return 1 if problems else 0


if __name__ == "__main__":  # python -m services.invariants  (uses DATABASE_PATH)
    sys.exit(asyncio.run(_main()))
