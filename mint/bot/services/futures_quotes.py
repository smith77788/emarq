"""Futures prices for the MINT cabinet — Bybit's public market data, category ``linear``.

Broker API («GET /pairs/futures», «Futures»): Binodex does NOT distribute futures quotes; its
futures engine prices on Bybit linear (USDT perpetuals), and the docs say to take the chart and
the live quote from there so the ticket, the chart and Binodex's fills move off one book.

Public REST, no key. One process-wide cache, so the number of leads on screen does not change
the number of calls: the symbol list once an hour, a ticker per symbol every ``TICKER_TTL_S``,
candles per symbol every ``KLINE_TTL_S``. Anything unexpected → None and the screen says the
price is unavailable; nothing is guessed or filled in. ``BYBIT_API_URL`` overrides the host.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

import httpx

from bot.config import settings

logger = logging.getLogger("binodex.futures")

TICKER_TTL_S = 1.5
KLINE_TTL_S = 15.0
SYMBOLS_TTL_S = 3600.0
_TIMEOUT_S = 6.0
_MULT = re.compile(r"(1000000|100000|10000|1000)([A-Z0-9]+)")

_transport: httpx.AsyncBaseTransport | None = None   # test seam
_symbols: tuple[float, frozenset[str]] = (0.0, frozenset())
_tickers: dict[str, tuple[float, dict[str, Any] | None]] = {}
_klines: dict[str, tuple[float, list[list[Any]] | None]] = {}


def _base() -> str:
    return (getattr(settings, "bybit_api_url", "") or "https://api.bybit.com").rstrip("/")


async def _get(path: str, params: dict[str, Any]) -> Any:
    """``result`` of a Bybit v5 call, or None on any failure (HTTP, retCode, shape)."""
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT_S, transport=_transport,
                                     headers={"Accept": "application/json"}) as c:
            resp = await c.get(_base() + path, params=params)
        if resp.status_code != 200:
            logger.warning("bybit %s → HTTP %s", path, resp.status_code)
            return None
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("bybit %s failed: %s", path, exc)
        return None
    if not isinstance(data, dict) or data.get("retCode") != 0 or not isinstance(data.get("result"), dict):
        logger.warning("bybit %s refused: %s", path, (data or {}).get("retMsg") if isinstance(data, dict) else data)
        return None
    return data["result"]


async def _symbol_set() -> frozenset[str]:
    global _symbols
    ts, syms = _symbols
    if syms and time.monotonic() - ts < SYMBOLS_TTL_S:
        return syms
    res = await _get("/v5/market/tickers", {"category": "linear"})
    rows = res.get("list") if isinstance(res, dict) else None
    if isinstance(rows, list):
        got = frozenset(r["symbol"] for r in rows if isinstance(r, dict) and isinstance(r.get("symbol"), str))
        if got:
            _symbols = (time.monotonic(), got)
            return got
    return syms   # keep the last good list (empty on a cold failure)


def candidates(symbol: str) -> list[str]:
    """Docs: ``<symbol>USDT``; a leading 1000… multiplier moves to the end on Bybit."""
    s = str(symbol or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{1,30}", s):
        return []
    out = [s + "USDT"]
    m = _MULT.fullmatch(s)
    if m:
        out.append(m.group(2) + m.group(1) + "USDT")
    return out


async def bybit_symbol(symbol: str) -> str | None:
    syms = await _symbol_set()
    return next((c for c in candidates(symbol) if c in syms), None)


def _ticker_view(row: Any) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    out = {k: row.get(src) for k, src in (("last", "lastPrice"), ("mark", "markPrice"),
                                          ("bid", "bid1Price"), ("ask", "ask1Price"),
                                          ("change_24h", "price24hPcnt"), ("funding_rate", "fundingRate"),
                                          ("next_funding", "nextFundingTime"))}
    return out if out.get("last") not in (None, "") else None


async def ticker(symbol: str) -> dict[str, Any] | None:
    by = await bybit_symbol(symbol)
    if by is None:
        return None
    now = time.monotonic()
    hit = _tickers.get(by)
    if hit and now - hit[0] < TICKER_TTL_S:
        return hit[1]
    res = await _get("/v5/market/tickers", {"category": "linear", "symbol": by})
    rows = res.get("list") if isinstance(res, dict) else None
    view = _ticker_view(rows[0]) if isinstance(rows, list) and rows else None
    if view is not None:
        view["symbol"] = by
    _tickers[by] = (now, view)
    if len(_tickers) > 500:
        _tickers.clear()
    return view


async def candles(symbol: str) -> list[list[Any]] | None:
    """1-minute candles, oldest first, as ``[time, open, high, low, close]`` (the cabinet's shape)."""
    by = await bybit_symbol(symbol)
    if by is None:
        return None
    now = time.monotonic()
    hit = _klines.get(by)
    if hit and now - hit[0] < KLINE_TTL_S:
        return hit[1]
    res = await _get("/v5/market/kline", {"category": "linear", "symbol": by, "interval": "1", "limit": 90})
    rows = res.get("list") if isinstance(res, dict) else None
    out = None
    if isinstance(rows, list):
        try:
            out = [[int(r[0]), r[1], r[2], r[3], r[4]] for r in rows if isinstance(r, list) and len(r) >= 5]
        except (TypeError, ValueError):
            out = None
        if out is not None:
            out.sort(key=lambda r: r[0])   # Bybit returns newest first
    _klines[by] = (now, out)
    if len(_klines) > 500:
        _klines.clear()
    return out
