"""Candles for the inline menu, cached per pair, interval and minute.

Every keystroke in inline mode is a query, so quotes are fetched at most once per
pair/interval/minute and shared by the chart pictures, card text, movers and AI.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from typing import Any

logger = logging.getLogger(__name__)

INTERVALS = ("1m", "5m", "15m", "1h")
LIMIT = 60
_MAX = 512
_cache: OrderedDict[tuple, list] = OrderedDict()
_locks: dict[tuple, asyncio.Lock] = {}


def rows_of(data: Any) -> list[list[Any]]:
    rows = data if isinstance(data, list) else (data or {}).get("candles", [])
    return [list(c) for c in rows if isinstance(c, (list, tuple)) and len(c) >= 5]


def _key(pair_id: str, interval: str, limit: int, now: float) -> tuple:
    return (str(pair_id), interval, limit, int(now // 60))


def peek(pair_id: str, interval: str = "1m", limit: int = LIMIT + 1, now: float | None = None) -> list | None:
    """Cached candles of this minute, without fetching."""
    return _cache.get(_key(pair_id, interval, limit, time.time() if now is None else now))


async def candles(pair_id: str, interval: str = "1m", limit: int = LIMIT + 1,
                  now: float | None = None) -> list[list[Any]]:
    from bot.league.service import _api
    from bot.services.broker_api import BrokerError
    now = time.time() if now is None else now
    key = _key(pair_id, interval, limit, now)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    async with _locks.setdefault(key, asyncio.Lock()):
        if key in _cache:
            return _cache[key]
        try:
            async with await _api() as api:
                rows = rows_of(await api.chart(int(pair_id) if str(pair_id).isdigit() else pair_id,
                                               interval=interval, limit=limit))
        except (BrokerError, OSError, ValueError, KeyError) as exc:
            logger.warning("inline quotes failed pair=%s %s: %s", pair_id, interval, exc)
            _locks.pop(key, None)
            return []
        _cache[key] = rows
        while len(_cache) > _MAX:
            old, _ = _cache.popitem(last=False)
            _locks.pop(old, None)
    _locks.pop(key, None)
    return rows


def change_pct(first: Any, last: Any) -> Decimal | None:
    try:
        a, b = Decimal(str(first)), Decimal(str(last))
    except InvalidOperation:
        return None
    if a == 0:
        return None
    return ((b - a) / a * 100).quantize(Decimal("0.01"))


def snapshot(rows: list[list[Any]] | None) -> dict | None:
    """Last price (as the broker sent it) and the change over the window, or None."""
    if not rows:
        return None
    return {"last": str(rows[-1][4]), "change": change_pct(rows[0][1], rows[-1][4])}


async def snapshots(pair_ids: list[str], interval: str = "1m", parallel: int = 4) -> dict[str, dict]:
    sem = asyncio.Semaphore(parallel)

    async def one(pid: str):
        async with sem:
            return pid, snapshot(await candles(pid, interval))

    out = {}
    for pid, snap in await asyncio.gather(*(one(p) for p in pair_ids)):
        if snap:
            out[pid] = snap
    return out
