"""Quotes, resolution and weekly settlement for the prediction league."""
from __future__ import annotations

import asyncio
import logging
import time
from decimal import Decimal, InvalidOperation
from typing import Any

from bot.league import store

logger = logging.getLogger(__name__)

ROUND_S = 300  # the featured pair changes every 5 minutes: friends compete on the same quote
_CANDLE_S = 5


def pretty_symbol(pair: dict[str, Any]) -> str:
    """Display symbol, same rules as trading_engine.pretty_symbol (kept import-light:
    the engine module needs broker credentials at import time)."""
    sym = str(pair.get("symbol") or pair.get("name") or pair.get("id") or "").upper()
    for junk in ("_OTC", "-OTC", "/OTC", "OTC", "_", "-", "/"):
        sym = sym.replace(junk, "")
    core = f"{sym[:3]}/{sym[3:]}" if len(sym) == 6 and sym.isalpha() else sym.strip()
    if pair.get("is_otc"):
        core = f"{core} OTC"
    return core or str(pair.get("id"))


def _fx_pairs(pairs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ok = [p for p in pairs
          if p.get("id") is not None and p.get("type") == "currency"
          and p.get("scheduled_until", 0) in (0, None)
          and int(p.get("min_timeframe", 0) or 0) <= store.HORIZON_S <= int(p.get("max_timeframe", 10 ** 9) or 10 ** 9)]
    return sorted(ok, key=lambda p: str(p["id"]))


def featured(pairs: list[dict[str, Any]], now: float | None = None) -> dict[str, Any] | None:
    """Deterministic pair of the current 5-minute round (same for every player)."""
    fx = _fx_pairs(pairs)
    if not fx:
        return None
    slot = int((time.time() if now is None else now) // ROUND_S)
    return fx[slot % len(fx)]


def _candles(data: Any) -> list[list[Any]]:
    rows = data if isinstance(data, list) else (data or {}).get("candles", [])
    return [c for c in rows if isinstance(c, (list, tuple)) and len(c) >= 5]


def last_price(data: Any) -> str | None:
    rows = _candles(data)
    return str(rows[-1][4]) if rows else None


def price_at(data: Any, ts: int) -> str | None:
    """Close of the 5s candle that contains ``ts`` (seconds)."""
    ms = ts * 1000
    for c in _candles(data):
        start = int(c[0])
        if start <= ms < start + _CANDLE_S * 1000:
            return str(c[4])
    return None


def outcome(direction: str, entry: str, exit_price: str) -> str:
    try:
        a, b = Decimal(entry), Decimal(exit_price)
    except InvalidOperation:
        return "void"
    if a == b:
        return "draw"
    return "win" if (b > a) == (direction == "up") else "loss"


async def _api():
    from bot.services.broker_api import BrokerApi
    return BrokerApi()


def ai_direction(data: Any) -> str | None:
    """MINT AI's call: the same indicator read the trading engine uses, on closed 5s candles."""
    from bot.services import indicators
    closes = [float(c[4]) for c in _candles(data)][:-1]
    sig = indicators.analyse(closes)
    return sig.direction if sig else None


async def current_round(now: float | None = None) -> tuple[dict[str, Any], str] | None:
    """(pair, current price) of this round, or None when quotes are unavailable.
    The first view of a round also fixes MINT AI's call for it."""
    from bot.services.broker_api import BrokerError
    now = time.time() if now is None else now
    slot = int(now // ROUND_S)
    try:
        async with await _api() as api:
            pair = featured(await api.pairs_binary(), now)
            if pair is None:
                return None
            data = await api.chart(pair["id"], interval="5s", limit=60)
            price = last_price(data)
    except (BrokerError, OSError, ValueError, KeyError) as exc:
        logger.warning("league quote failed: %s", exc)
        return None
    if not price:
        return None
    if await store.ai_call(slot) is None:
        direction = ai_direction(data)
        if direction:
            await store.place_ai(slot, str(pair["id"]), pretty_symbol(pair), direction, price, now=now)
    return pair, price


async def resolve_due(notify=None, now: float | None = None) -> int:
    """Settle every expired call from real quotes. Returns how many were settled."""
    from bot.services.broker_api import BrokerError
    now = time.time() if now is None else now
    rows = [r for r in await store.due(now) if now >= r["resolve_at"] + _CANDLE_S]
    rows += [{**a, "id": None, "ai": True} for a in await store.ai_due(now) if now >= a["resolve_at"] + _CANDLE_S]
    if not rows:
        return 0
    settled = 0
    by_pair: dict[str, list[dict]] = {}
    for r in rows:
        by_pair.setdefault(r["pair_id"], []).append(r)
    for pair_id, calls in by_pair.items():
        data = None
        try:
            async with await _api() as api:
                oldest = min(c["resolve_at"] for c in calls)
                span = int(now - oldest) // _CANDLE_S + 4
                data = await api.chart(pair_id, interval="5s", limit=min(max(span, 6), 300),
                                       start_time=(oldest - _CANDLE_S) * 1000)
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            logger.warning("league resolve quote failed pair=%s: %s", pair_id, exc)
        for c in calls:
            exit_price = price_at(data, c["resolve_at"]) if data is not None else None
            if exit_price is None:
                if now < c["resolve_at"] + store.VOID_AFTER_S:
                    continue
                status = "void"
            else:
                status = outcome(c["direction"], c["entry"], exit_price)
            if c.get("ai"):
                await store.settle_ai(c["slot"], status, exit_price)
                continue
            if await store.settle(c["id"], status, exit_price):
                settled += 1
                if notify is not None:
                    try:
                        await notify({**c, "status": status, "exit": exit_price})
                    except Exception as exc:  # noqa: BLE001 — a closed chat must not stop settlement
                        logger.warning("league notify failed: %s", exc)
    return settled


async def close_previous_week(notify=None, now: float | None = None) -> list[dict]:
    week = store.previous_week(now)
    paid = await store.close_week(week)
    if notify is not None:
        for p in await store.unnotified(week):
            try:
                await notify(p)
                await store.mark_notified(week, p["place"])
            except Exception as exc:  # noqa: BLE001
                logger.warning("league prize notify failed: %s", exc)
    return paid


async def scheduler(bot) -> None:
    from bot.autopilot import core as autopilot
    from bot.league import handlers
    while True:
        autopilot.beat("round")
        try:
            await resolve_due(notify=lambda c: handlers.notify_result(bot, c))
            await close_previous_week(notify=lambda p: handlers.notify_prize(bot, p))
        except Exception:  # noqa: BLE001 — the loop must survive any single failure
            logger.exception("league scheduler tick failed")
        await asyncio.sleep(5)
