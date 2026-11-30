"""Persistent price-triggered entries and position protection.

These are LOCAL conditional market entries, not exchange-resting limit orders.
TP/SL on real fills is always attached at the exchange by the existing execution path.
Ticket status is claimed before I/O; a restart reconciles the deterministic orderLinkId.
"""
from __future__ import annotations

import asyncio
import json
import time

import config
from database import db
from services import money
from services.market_data import market

_ticket_lock = asyncio.Lock()


async def queue_entry(user: dict, payload: dict) -> dict:
    from services import autotrader as at
    if payload["pair"] not in market.pairs:
        raise at.TradeError("Контракт недоступен")
    waiting = await db.fetchone("SELECT COUNT(*) AS n FROM order_tickets WHERE user_id = ? AND status = 'waiting'",
                               (user["id"],))
    if waiting["n"] >= 10:
        raise at.TradeError("Максимум 10 ожидающих заявок")
    trigger = money.D(payload["trigger_price"])
    if trigger <= 0:
        raise at.TradeError("Укажите положительную цену срабатывания")
    now = int(time.time())
    oid = await db.execute("INSERT INTO order_tickets (user_id, mode, pair, side, kind, trigger_price, payload, "
                           "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                           (user["id"], user["mode"], payload["pair"], payload["side"], payload["order_type"],
                            str(trigger), json.dumps(payload, default=str), now, now + 86400))
    return await db.fetchone("SELECT * FROM order_tickets WHERE id = ?", (oid,))


async def process_tickets() -> None:
    from services import autotrader as at
    if _ticket_lock.locked():
        return
    async with _ticket_lock:
        tickets = await db.fetchall("SELECT * FROM order_tickets WHERE status IN ('waiting', 'executing') ORDER BY id")
        if not tickets:
            return
        quotes = await market.tickers()
        for ticket in tickets:
            oid = ticket["id"]
            link = f"ticket-{oid}-{ticket['user_id']}"
            if ticket["status"] == "executing":
                trade = await db.fetchone("SELECT * FROM trades WHERE user_id = ? AND order_link_id = ?",
                                          (ticket["user_id"], link))
                # Never resend an order whose exchange result could be uncertain.
                state = "filled" if trade and trade["status"] in ("open", "closed") else "review"
                await db.execute("UPDATE order_tickets SET status = ?, trade_id = ?, error = ? WHERE id = ?",
                                 (state, trade["id"] if trade else None,
                                  None if state == "filled" else "Требуется сверка после перезапуска", oid))
                continue
            if time.time() >= ticket["expires_at"]:
                await db.execute("UPDATE order_tickets SET status = 'expired' WHERE id = ?", (oid,))
                continue
            quote = quotes.get(ticket["pair"]) or {}
            if not quote.get("last"):
                continue
            if ticket["mode"] != config.MODE_DEMO and quote.get("source") != "bybit":
                continue
            price, trigger = money.D(quote["last"]), money.D(ticket["trigger_price"])
            hit = price <= trigger if ticket["kind"] == "below" else price >= trigger
            if not hit:
                continue
            if not await db.transition_ticket(oid, ticket["user_id"], "waiting", "executing"):
                continue
            try:
                user = await db.get_user(ticket["user_id"])
                if not user or user["mode"] != ticket["mode"]:
                    raise at.TradeError("Счёт изменён: создайте заявку заново")
                p = json.loads(ticket["payload"])
                trade = await at.open_trade(user["id"], pair=ticket["pair"], side=ticket["side"],
                    level_id=p["level"], expiration=p["expiration"], source="manual", mode=ticket["mode"],
                    stake=money.usd(p["amount"]), leverage=p.get("leverage"), tp=p.get("tp"), sl=p.get("sl"),
                    client_order_id=link)
                await db.execute("UPDATE order_tickets SET status = 'filled', trade_id = ? WHERE id = ?", (trade["id"], oid))
                await db.add_notification(user["id"], f"Заявка #{oid} исполнена: {ticket['pair']} {ticket['side']}", "trade")
            except Exception as exc:  # each failed entry is isolated; no blind retries
                await db.execute("UPDATE order_tickets SET status = 'failed', error = ? WHERE id = ?", (str(exc)[:300], oid))
                await db.add_notification(ticket["user_id"], f"Заявка #{oid} не исполнена: {str(exc)[:200]}", "warning")


async def protection(user: dict, trade_id: int, tp, sl) -> dict:
    from services import autotrader as at
    from services import market_data as md
    async with at._user_lock(user["id"], user["mode"]):
        trade = await db.get_trade(trade_id)
        if not trade or trade["user_id"] != user["id"] or trade["mode"] != user["mode"] or trade["status"] != "open":
            raise at.TradeError("Открытая позиция на активном счёте не найдена")
        target, stop, entry = money.D(tp), money.D(sl), money.D(trade["entry"])
        last = await market.price(trade["pair"], require_live=trade["mode"] != config.MODE_DEMO)
        try:
            md.check_tpsl(trade["side"], last, target, stop)
        except md.ExchangeError as exc:
            raise at.TradeError(str(exc)) from exc
        new_risk = abs(entry - stop) * money.D(trade["qty"])
        old_risk = money.D(trade.get("risk_usd") or 0)
        # Moving the stop toward profit is allowed; widening original risk is never allowed.
        worse = stop < money.D(trade["sl"]) if trade["side"] == "buy" else stop > money.D(trade["sl"])
        if worse and new_risk > old_risk:
            raise at.TradeError("Нельзя увеличить первоначальный риск позиции")
        if trade["mode"] != config.MODE_DEMO:
            await at.ensure_key_safe(user["id"], trade["mode"])
            keys = await at.keys_for(user["id"], trade["mode"])
            await md.set_position_protection(trade["mode"], keys, trade["pair"], target, stop)
        await db.update_trade(trade_id, tp=str(target), sl=str(stop))
        await db.audit(user["id"], "trade.protection", {"trade_id": trade_id, "tp": str(target), "sl": str(stop)})
        return await db.get_trade(trade_id)
