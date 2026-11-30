"""Server-side money for the order form and open positions (the Mini App only displays these strings).

- ``preview``: what an order would be right now. It runs the same sizing as ``autotrader.open_trade``
  (make_plan, custom TP/SL check, risk limits) without placing anything or touching the exchange.
- ``mark``: mark-to-market of an open trade at the last ticker, net of round-trip taker fees.

All amounts are computed in Decimal and returned as strings.
"""
from __future__ import annotations

from dataclasses import replace

import config
from services import autotrader as at
from services import money
from services import market_data as md
from services.market_data import market

PCT_STEP = money.D("0.01")


def _s(x) -> str:
    return str(money.q_usd(x))


def mark(t: dict, last) -> dict:
    """Unrealised net PnL of an open trade at ``last``. Empty dict when there is no price."""
    if not last or not t.get("entry") or not t.get("qty"):
        return {}
    upnl = money.net_pnl(t["side"], t["entry"], last, t["qty"], at.TAKER_FEE)
    out = {"mark": str(money.D(last)), "upnl": _s(upnl), "upnl_pct": str(money.pnl_pct(upnl, t["stake"] or 0))}
    risk = money.D(t.get("risk_usd") or 0)
    out["upnl_r"] = str((upnl / risk).quantize(PCT_STEP)) if risk > 0 else None
    return out


async def preview(user: dict, *, pair: str, side: str, level_id: int, amount=None, amount_pct=None,
                  leverage: int | None = None, tp=None, sl=None) -> dict:
    """Quote an order. Never raises for a business rule: returns {"ok": False, "error": ...} instead."""
    mode = user["mode"]
    balance = money.D(await at.get_balance(user, mode))
    free = balance - money.D(await at.locked_margin(user["id"], mode))
    base = {"ok": False, "available": _s(max(free, money.ZERO))}
    if pair not in market.pairs or side not in ("buy", "sell"):
        return {**base, "error": "Неизвестная пара или направление"}
    if amount_pct is not None:
        stake = money.q_usd(max(free, money.ZERO) * money.D(amount_pct) / 100)
    else:
        stake = money.q_usd(amount or 0)
    base["stake"] = str(stake)
    if stake <= 0:
        return {**base, "error": "Введите сумму сделки"}
    try:
        level = config.get_level(level_id)
        if leverage is not None:
            if not 1 <= leverage <= min(level.leverage, config.MAX_LEVERAGE):
                return {**base, "error": f"Допустимое плечо для уровня: 1–{min(level.leverage, config.MAX_LEVERAGE)}x"}
            level = replace(level, leverage=leverage)
        # sizing inputs exactly as autotrader.open_trade passes them (make_plan's existing signature)
        price = await market.price(pair)
        slip = price * config.SLIPPAGE_BPS / 10000
        price = price + slip if side == "buy" else price - slip
        try:
            atr = (await market.analyze(pair)).atr
        except md.ExchangeError:
            atr = None
        bal = await at.get_balance(user, mode)
        rs = await at.risk_state(user, mode, bal)
        plan = at.make_plan(pair, side, price, bal, level, money.usd(stake), atr, rs["risk_mult"])
        plan = at._custom_protection(plan, tp, sl)
    except (at.TradeError, md.ExchangeError, money.MoneyError) as exc:
        return {**base, "error": str(exc)}
    e, q = money.D(plan.entry), money.D(plan.qty)
    gain = money.net_pnl(side, e, plan.tp, q, at.TAKER_FEE)
    loss = money.net_pnl(side, e, plan.sl, q, at.TAKER_FEE)
    fees = (e + money.D(plan.tp)) * q * money.D(at.TAKER_FEE)
    margin = money.q_usd(plan.margin)
    out = {**base, "ok": True, "stake": str(margin), "entry": str(e), "tp": str(plan.tp), "sl": str(plan.sl),
           "leverage": plan.leverage, "notional": _s(plan.notional), "gain_tp": _s(gain), "loss_sl": _s(loss),
           "fees_tp": _s(fees), "risk_usd": _s(plan.risk_usd)}
    if margin > free:
        out.update(ok=False, error="Недостаточно свободного баланса")
    return out
