"""Explain realised strategy performance and stop repeatedly losing automated entries.

Synthetic examples and fast UI training are excluded. No threshold here claims profitability.
"""
from __future__ import annotations

import time

from database import db
from services import money


async def report(user_id: int, mode: str) -> dict:
    rows = await db.fetchall("SELECT pnl, source, opened_at, closed_at, close_reason FROM trades "
        "WHERE user_id = ? AND mode = ? AND status = 'closed' AND source IN ('auto', 'copy') "
        "ORDER BY closed_at DESC, id DESC LIMIT 100", (user_id, mode))
    wins = sum(money.D(r['pnl'] or 0) > 0 for r in rows)
    gain = money.total(r['pnl'] for r in rows if money.D(r['pnl'] or 0) > 0)
    loss = -money.total(r['pnl'] for r in rows if money.D(r['pnl'] or 0) < 0)
    net = gain - loss
    streak = 0
    for row in rows:
        if money.D(row['pnl'] or 0) >= 0:
            break
        streak += 1
    profit_factor = gain / loss if loss else None
    short = sum((r['closed_at'] or 0) - r['opened_at'] < 3600 for r in rows)
    # Cooldown from the last automated close: a fresh losing sequence cannot silently restart.
    recent = bool(rows and time.time() - rows[0]['closed_at'] < 86400)
    blocked = recent and (streak >= 6 or (len(rows) >= 20 and profit_factor is not None and profit_factor < money.D('0.6')))
    return {"trades": len(rows), "winrate": round(wins / len(rows) * 100, 1) if rows else 0,
            "net_pnl": str(net), "profit_factor": str(profit_factor.quantize(money.D('0.001'))) if profit_factor is not None else None,
            "losing_streak": streak, "short_hold_count": short, "blocked": blocked,
            "reason": "Автовходы на паузе: серия убытков или отрицательное ожидание последних сделок" if blocked else None,
            "cooldown_until": rows[0]['closed_at'] + 86400 if blocked else None,
            "excluded_sources": ["synthetic", "training"],
            "note": "Низкий винрейт сам по себе не определяет результат. Оцениваются net PnL, комиссии и profit factor."}
